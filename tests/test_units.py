"""Fast checks that need no GPU: tags, do-not-call, audio plumbing, database rules, and what happens when a helper fails."""
import asyncio
import ctypes
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import httpx
import numpy as np
import pytest

from app import config, importer, voice
from app.db import DB, check_password, hash_password
from app.llm import LLM, Garbage, build_system_prompt
from app.mouth import Speech
from app.pipeline import (Recorder, StreamResampler, _PROMISED, find_cut, is_backchannel, sounds_like_voicemail, split_tags,
                          wants_no_calls)
from app.telephony import TwilioProvider, ulaw_decode, ulaw_encode


def test_docx_text():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", "<w:p><w:t>Price &amp; terms</w:t></w:p><w:p><w:t>Two</w:t></w:p>")
    assert importer.extract_text("a.docx", b.getvalue()) == "Price & terms\nTwo"


def test_tags_are_never_spoken():
    assert split_tags("Stay on the line. [TRANSFER]") == ("Stay on the line.", {"TRANSFER"})
    assert split_tags("Bye now! [END]") == ("Bye now!", {"END"})
    assert split_tags("Sure thing [TRANS")[0] == "Sure thing"
    assert split_tags("[Note: wrap up] Okay.")[0] == "Okay."
    assert find_cut("Perfect [TRANSFER, ", True) is None


@pytest.mark.parametrize("text,want", [
    ("Please stop calling me.", True), ("Take me off your list", True), ("Don't call me again", True), ("do not ever call again", True),
    ("Don’t call this number anymore", True), ("Don't call me before noon", False), ("Can you call me tomorrow?", False),
    ("I'll call you back", False)])
def test_do_not_call(text, want):
    assert wants_no_calls(text) is want


@pytest.mark.parametrize("text,want", [
    ("Please leave a message after the tone", True), ("The person you are calling is not available", True),
    ("Hi, I can't take your call right now", True), ("Yeah I'm available", False), ("I got your message", False)])
def test_voicemail(text, want):
    assert sounds_like_voicemail(text) is want


def test_backchannel():
    assert is_backchannel("Mm-hmm, yeah.") and not is_backchannel("Yeah, but how much is it?")


def test_promised_transfer():
    assert _PROMISED.search("Perfect, stay on the line and I'll connect you now.")
    assert not _PROMISED.search("Our specialist knows the prices.")


@pytest.mark.parametrize("dst", [8000, 24000])
def test_stream_resampler_is_seamless(dst):
    t = np.arange(16000) / 16000
    x = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    rs = StreamResampler(16000, dst)
    y = np.concatenate([rs(x[i:i + 512]) for i in range(0, 15872, 512)])
    assert abs(len(y) - 15872 * dst / 16000) <= 1
    body = y[dst // 20:]
    n = np.arange(len(body)) + dst // 20
    ref = 0.5 * np.sin(2 * np.pi * 440 * (n / dst - StreamResampler.PAD / 16000))
    assert np.abs(body - ref).max() < 0.01        # clicks at chunk borders would show up here


def test_ulaw_round_trip():
    x = np.linspace(-30000, 30000, 2001).astype(np.int16)
    y = ulaw_decode(ulaw_encode(x).tobytes()).astype(int)
    assert np.abs(y - x).max() < 1100


def test_recorder_keeps_sides_aligned(tmp_path):
    import soundfile as sf
    r = Recorder(tmp_path / "x.mp3")
    r.add(0, np.full(8000, 0.1, np.float32))
    r.t0 -= 1.0                                                 # a second later
    r.add(1, np.full(8000, 0.3, np.float32))
    r.close()
    x, rate = sf.read(tmp_path / "x.mp3")
    assert rate == 16000 and abs(np.flatnonzero(x[:, 1] > 0.15)[0] - (16000 - 8000)) < 1200 and np.flatnonzero(x[:, 0] > 0.05)[0] < 1200


def test_passwords():
    h = hash_password("correct horse")
    assert check_password("correct horse", h) and not check_password("wrong", h)


def test_dnc_blocks_every_copy_of_a_number(tmp_path):
    db = DB(tmp_path / "t.db")
    a = db.insert("leads", {"name": "A", "phone": "+15551234567"})
    b = db.insert("leads", {"name": "B", "phone": "15551234567"})
    db.add_dnc("+1 (555) 123-4567")
    assert db.is_dnc("15551234567") and all(db.get("leads", x["id"])["status"] == "do_not_call" for x in (a, b))


def test_calls_allowed_again(tmp_path):
    db = DB(tmp_path / "t.db")
    a, b = db.insert("leads", {"name": "A", "phone": "+15551234567"}), db.insert("leads", {"name": "B", "phone": "+15551234568"})
    db.add_dnc([a["phone"], b["phone"]])
    db.remove_dnc("+1 (555) 123-4567")
    assert [db.get("leads", x["id"])["status"] for x in (a, b)] == ["new", "do_not_call"]


def test_restart_closes_open_calls(tmp_path):
    db = DB(tmp_path / "t.db")
    db.insert("calls", {"id": "c1", "channel": "phone", "started": 1.0})
    db.con.close()
    assert DB(tmp_path / "t.db").get("calls", "c1")["end_reason"] == "app restarted"


def test_twilio_signature(monkeypatch):
    # Example from Twilio's own security documentation.
    monkeypatch.setattr(config, "TWILIO_AUTH_TOKEN", "12345")
    form = {"CallSid": "CA1234567890ABCDE", "Caller": "+14158675310", "Digits": "1234", "From": "+14158675310", "To": "+18005551212"}
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    assert TwilioProvider.signature_ok(url, form, "GvWf1cFY/Q7PnoempGyD5oXAezc=")
    assert not TwilioProvider.signature_ok(url, form, "nope")


# ---------------------------------------------------------------------------- when a helper fails
SENTENCE = "The specialist can go through the whole quote with you, so would Thursday at ten work for you?"


def spoken_by_a_card_that(ends, seconds=(1.0, 1.0)):
    """(seconds heard, what the clear voice was asked for) when the natural voice makes these pieces of a sentence and then `ends`."""
    v, asked, heard = voice.Voice(), [], []

    class Line:
        async def send(self, m):
            if (d := json.loads(m))["op"] == "say":
                for s in seconds:
                    v.jobs[d["id"]].put_nowait((np.full(int(voice.SR * s), 0.1, np.float32), False))
                if ends != "hangs":
                    v.jobs[d["id"]].put_nowait((None, True) if ends == "dies" else (np.zeros(0, np.float32), True))

    async def clear(text, person, speed=1.0):
        asked.append(text)
        yield np.zeros(voice.SR // 10, np.float32)

    async def go():
        v.ws, v.clear = Line(), clear
        async for x in v.say(SENTENCE, "Nora", "a turn"):
            heard.append(len(x) / voice.SR)
    asyncio.run(go())
    return round(sum(heard), 1), asked


def test_clear_voice_says_the_rest(monkeypatch):
    monkeypatch.setattr(voice, "NEXT_SOUND_S", 0.05)
    monkeypatch.setattr(voice, "FIRST_SOUND_S", 0.05)
    assert spoken_by_a_card_that("finishes") == (2.0, [])
    assert spoken_by_a_card_that("dies") == spoken_by_a_card_that("hangs") == (2.1, ["the whole quote with you, so would Thursday at ten work for you?"])
    assert spoken_by_a_card_that("dies", (2.0, 2.0)) == (4.1, ["so would Thursday at ten work for you?"])
    assert spoken_by_a_card_that("dies", ()) == spoken_by_a_card_that("hangs", ()) == (0.1, [SENTENCE])


def test_a_price_takes_longer_to_say_than_a_word():
    s = Speech("The deposit is $1,250.50, and your reference number is 4471-2203.")
    s.add(np.zeros(voice.SR * 3, np.float32))
    s.heard = int(voice.SR * 1.5)
    assert s.heard_words() == "The deposit is"
    s = Speech("We can call you back on Monday or on Tuesday.")
    s.add(np.zeros(voice.SR * 3, np.float32))
    s.heard, s.done = int(voice.SR * 1.5), True
    assert s.heard_words() == "We can call you back"


def test_language_model_that_stops_answering():
    good = 'data: {"choices": [{"delta": {"content": "Hello there."}}]}\n\ndata: [DONE]\n\n'
    for answers, restarts in (([500] * 4, 1), ([500] * 3 + [200] + [500] * 3, 0), ([503] * 9, 0), ([400] * 9, 0), (["late"] * 8, 2)):
        left, restarted = list(answers), []

        def server(request):
            a = left.pop(0)
            if a == "late":
                raise httpx.ReadTimeout("nothing came")
            return httpx.Response(a, text=good if a == 200 else "")

        async def go():
            llm = LLM(lambda: restarted.append(1))
            llm.client = httpx.AsyncClient(transport=httpx.MockTransport(server))
            while left:
                try:
                    async for _ in llm.stream([]):
                        pass
                except httpx.HTTPError:
                    pass
        asyncio.run(go())
        assert len(restarted) == restarts, answers


def test_instructions_are_read_once():
    """All calls of an agent start with the same long instructions. Reading them holds up the other calls, so later calls load a copy."""
    asked, broken, nonsense = [], [], 'data: {"choices": [{"delta": {"content": "?????????"}}]}\n\ndata: [DONE]\n\n'

    def server(request):
        path, d = request.url.raw_path.decode(), json.loads(request.content)
        if d.get("stream"):
            return httpx.Response(200, text=nonsense)
        if path == "/apply-template":
            return httpx.Response(200, json={"prompt": "".join(m["content"] for m in d["messages"])})
        asked.append((path.split("=")[-1] if "action" in path else path.split("/")[-1], d.get("filename") or d.get("id_slot")))
        return httpx.Response(400 if asked[-1][0] in broken else 200, json={})

    async def go():
        llm = LLM()
        llm.client = httpx.AsyncClient(transport=httpx.MockTransport(server))

        async def calls(*who):
            asked.clear()
            await asyncio.gather(*[llm.warm([{"role": "system", "content": build_system_prompt({"name": a}, {"rules": ""}, {"name": lead})}], slot)
                                   for slot, (a, lead) in enumerate(who)])
            return [what for what, _ in asked if what != "completions"], sum(what == "completions" for what, _ in asked)
        assert await calls(("Ann", "Leo"), ("Ann", "Mia"), ("Ann", "Sam")) == (["completion", "save", "restore", "restore"], 3)     # started together
        assert await calls(("Bob", "Leo"), ("Ann", "Kim")) == (["completion", "save", "restore"], 2)
        assert len(set(llm.copies.values())) == 2
        broken.append("restore")
        assert await calls(("Ann", "Leo")) == (["restore"], 1)                 # it reads everything itself this time
        broken.clear()
        assert await calls(("Ann", "Leo"), ("Ann", "Mia")) == (["completion", "save", "restore"], 2)
        with pytest.raises(Garbage):
            async for _ in llm.stream([]):
                pass
        assert await calls(("Ann", "Leo")) == (["completion", "save"], 1)      # a copy made by a broken card must not spread
        for n in range(30):
            await calls((f"Agent {n}", "Leo"))
        assert len(llm.copies) == len(set(llm.copies.values())) == 24
    asyncio.run(go())


def test_skip_callback_when_the_model_picked_the_wrong_day():
    import datetime as dt
    from app.calls import agreed_time

    day = dt.datetime.now() + dt.timedelta(days=2)
    iso = day.strftime("%Y-%m-%dT12:00")
    assert agreed_time(iso, None, day.strftime("%A at noon"))
    wrong = day + dt.timedelta(days=1)
    assert agreed_time(iso, None, wrong.strftime("%A at noon")) is None


def test_brain_presets_follow_the_runtime(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    assert config.model_path("Qwen2B") == tmp_path / config.HUIHUI_2B
    assert config.model_path("qwen4b") == tmp_path / config.HUIHUI_4B
    assert config.model_path("gemma") == tmp_path / config.GEMMA
    custom = tmp_path / "other" / "qwen.gguf"
    assert config.model_path(str(custom)) == custom


@pytest.mark.parametrize("model, layers", [(config.HUIHUI_2B, "99"), (config.HUIHUI_4B, "99"),
                                          (config.GEMMA, "24"), ("custom.gguf", "24")])
def test_voice_chat_gpu_layers(monkeypatch, model, layers):
    from app.services import llm_command

    monkeypatch.setattr(config, "VOICE_TEST", True)
    monkeypatch.setattr(config, "LLM_MODEL", config.MODELS_DIR / model)
    cmd = llm_command()
    assert cmd[cmd.index("-m") + 1] == str(config.LLM_MODEL)
    assert cmd[cmd.index("-ngl") + 1] == layers
    assert cmd[cmd.index("--reasoning") + 1] == "off"
    monkeypatch.setattr(config, "VOICE_TEST", False)
    cmd = llm_command()
    assert cmd[cmd.index("-ngl") + 1] == "99"


def test_voice_test_reads_only_brain_setting(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(config, "ROOT", tmp_path)
    env = {}
    monkeypatch.setattr(config, "os", SimpleNamespace(environ=env))
    (tmp_path / ".env").write_text(f"LLM_MODEL={config.HUIHUI_2B}\nLAN_PORT=1234\nOTHER_SETTING=x\n")
    config._load_dotenv(only={"LLM_MODEL"})
    assert env == {"LLM_MODEL": config.HUIHUI_2B}
    env["LLM_MODEL"] = config.GEMMA
    config._load_dotenv(only={"LLM_MODEL"})
    assert env["LLM_MODEL"] == config.GEMMA


def test_cannot_mistake_another_running_brain_for_qwen(monkeypatch):
    from app.services import Services

    monkeypatch.setattr(config, "LLM_MODEL", config.MODELS_DIR / config.HUIHUI_2B)

    async def check():
        services = Services()
        model = str(config.LLM_MODEL)

        async def models(url):
            return httpx.Response(200, request=httpx.Request("GET", url), json={"data": [{"id": model}]})
        try:
            monkeypatch.setattr(services.http, "get", models)
            await services._check_existing_brain()
            model = config.GEMMA
            with pytest.raises(RuntimeError, match="Another brain"):
                await services._check_existing_brain()
        finally:
            await services.stop()
    asyncio.run(check())


def test_helpers_end_with_the_app():
    """However the app ends, the programs on the graphics card must not stay behind."""
    code = ("import subprocess, sys, time; from app.services import tie; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "tie(p); print(p.pid, flush=True); time.sleep(60)")
    app, windows = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE, cwd=config.ROOT), ctypes.windll.kernel32
    helper = windows.OpenProcess(0x100000, False, int(app.stdout.readline()))
    assert windows.WaitForSingleObject(helper, 200) == 0x102                      # it runs
    app.kill()
    assert windows.WaitForSingleObject(helper, 8000) == 0
