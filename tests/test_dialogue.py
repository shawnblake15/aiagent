"""Speech, consent and recall at the point where the call hands words to the models."""
import asyncio
import time
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

from app import config
from app.coach import advise, answer_to_offer, requested_speed, wants_person
from app.ear import Ear
from app.llm import ContextFull, LLM
from app.mouth import Speech
from app.pipeline import CallSession, Reply, find_cut
from app.voice import SR, Voice, clean_for_speech
from test_call import Call


def test_short_gpu_reply_only_plays_once_and_a_failed_start_is_not_spoken():
    async def go():
        v, asked = Voice(), []
        v.ws = object()

        async def natural(text, *args):
            asked.append(("natural", text))
            yield np.ones(SR // 12, np.float32)
            if "broken" in text:
                raise ConnectionError()
            yield np.ones(SR // 7, np.float32)

        async def clear(text, *args):
            asked.append(("clear", text))
            yield np.zeros(SR // 2, np.float32)

        v._natural, v.clear = natural, clear
        async def render(text, turn):
            return np.concatenate([x async for x in v.say(text, "Nora", turn)])

        assert (await render("Hi.", "1")).min() == 1
        assert (await render("A broken start.", "2")).max() == 0
        assert (await render("Second sentence.", "2")).max() == 0
        assert (await render("Thanks.", "3")).min() == 1
        assert [a[0] for a in asked] == ["natural", "natural", "clear", "clear", "natural"]
        assert v.fell_back == 1
    asyncio.run(go())


def test_names_and_times_survive_the_streaming_splitter():
    phrase = "Dr. J. Lee can call at 3:30 p.m. tomorrow."
    for i in range(len(phrase)):
        assert find_cut(phrase[:i], True) is None
    assert find_cut(phrase + " Are you free?", True) == len(phrase) + 1
    assert clean_for_speech("At 3.30 p.m. for $4.50") == "At three thirty p.m. for four fifty"
    assert clean_for_speech("[Note: this is private] [END]") == ""


def test_short_phrases_share_prosody_without_running_past_a_question():
    async def go():
        calls = []

        async def speak(r, text, t0):
            calls.append(text)

        session = SimpleNamespace(_say_piece=speak)
        q = CallSession._cut_up("Sure. Is that Dr. Smith? I have your details here.")
        await CallSession._say_pieces(session, Reply("", 0), q)
        assert calls == ["Sure. Is that Dr. Smith?", "I have your details here."]
    asyncio.run(go())


def test_opening_can_be_spoken_in_one_breath_but_first_question_keeps_its_pause():
    intro = "Hi, it's Jessica with Brightside Solar. Do you have a minute?"
    q = CallSession._cut_up(intro, greeting=True)
    assert q.get_nowait() == intro and q.get_nowait() is None
    q = CallSession._cut_up("Is this Devon? Hi, it's Jessica.", greeting=True)
    assert q.get_nowait() == "Is this Devon?" and q.get_nowait() == "Hi, it's Jessica."


def test_pause_after_a_lead_in_and_internal_notes():
    assert clean_for_speech("Oh, sorry. I thought you said Tuesday.") == "Oh, sorry, I thought you said Tuesday."
    assert clean_for_speech("Sure. Would Friday work?") == "Sure, would Friday work?"
    assert clean_for_speech("Okay. Laura can help.") == "Okay. Laura can help."
    assert clean_for_speech("Okay? I'll wait.") == "Okay? I'll wait."
    s = Call([]).s
    r = Reply("I rent.", 0)
    assert s._whats_wrong(r, "I need to find out if they own their home first.")
    assert s._whats_wrong(r, "I will ask the question again.")
    assert not s._whats_wrong(r, "I need to check that with someone.")


def test_pace_is_a_call_preference_and_controlled_by_confirmed_speech():
    assert requested_speed("Can you speak more slowly?", 1.1) == 0.92
    assert requested_speed("You're talking too fast.", 0.85) == 0.8
    assert requested_speed("Can you talk faster?", 1.0) == 1.1
    assert requested_speed("The price went up too fast.", 1.05) == 1.05

    async def go():
        c = Call(["Of course."])
        s = c.s
        r = s._answer("Could you slow down?", 0)
        assert r.speed == 0.9 and s.speed == 1
        s._approve(r)
        await r.task
        assert s.speed == 0.9 and s.agent["speed"] == 1
        assert s._hesitate(r, "Um, it's 4:30.") == "it's 4:30."
        s._withdraw()
        assert s.speed == 1 and requested_speed(s.carried + " and repeat that.", s.speed) == 0.9
        await s.stop()
    asyncio.run(go())


def test_avoid_canned_replies_and_accidental_transfers():
    s = Call([]).s
    assert s._vary("Great, let's start over.", "I'm really frustrated.") == "Let's start over."
    assert s._vary("Got it, when works?", "Tomorrow.") == "Got it, when works?"
    assert s._vary("Got it, will noon work?", "Tomorrow.") == "Will noon work?"
    assert advise("I'm interested, but I need to run.", {})[0] == "later"
    assert advise("Wrong number, I'm busy.", {})[0] == "wrong"
    assert advise("I told you earlier, I'm not interested.", {})[0] == "not_interested"
    assert advise("Actually can we do Friday at noon instead?", {"later": 1})[0] == "later"
    assert advise("How much did I say I paid?", {})[0] == "remember"
    assert answer_to_offer("Sure, but what's the cost first?") == ""
    assert answer_to_offer("Okay, don't transfer me.") == "no"
    assert not wants_person("Please don't transfer me to a specialist.")
    assert answer_to_offer("Is it free?") == ""
    r = Reply("Is it free?", 0)
    r.offer = ""
    assert s._whats_wrong(r, "I'll connect you now.") and "TRANSFER" not in r.tags


def test_greeting_acknowledged_then_interrupted_only_remembers_the_heard_part():
    s = Call([]).s
    s.greet_pending = False
    r = s.greeting = Reply("", 0)
    r.must = True
    r.text = "Is this Daniel? I'm Jessica from Brightside. Is now a good time?"
    s.mouth.next = time.monotonic()
    s._greet(None)

    def play(line):
        speech = Speech(line)
        speech.add(np.zeros(SR, np.float32))
        speech.done = speech.started = True
        speech.heard = speech.size
        r.speeches.append(speech)
        s._line_starts(speech)

    play("Is this Daniel?")
    s.heard_turn("Yes, this is Daniel.")
    play("I'm Jessica from Brightside.")
    s._interrupted()
    assert "Is now a good time" not in str(s.history)
    assert str(s.history[1:]).count("Is this Daniel?") == 1
    assert "Yes, this is Daniel." in str(s.history)
    assert [t["text"] for t in s.transcript] == ["Is this Daniel?", "Yes, this is Daniel.", "I'm Jessica from Brightside.—"]


def test_murmur_only_in_an_unfinished_thought(monkeypatch):
    monkeypatch.setattr("app.ear.random.random", lambda: 0)
    plays = []
    ear = SimpleNamespace(call=SimpleNamespace(speaking=False, heard_gap=lambda: plays.append(True) or 0.48),
                          spelling=False, turn_s=4.0, phrase=100, silent=9, murmurs=1, last_murmur=0)
    for text, done in [("Please stop calling me.", 0.2), ("My bill was $99.", 0.3), ("That was everything.", 0.97),
                       ("The thing about the roof,", 0.2)]:
        ear.pause = {"text": text, "done": done, "at": 1}
        Ear._maybe_murmur(ear)
    assert len(plays) == 1 and ear.pause["at"] > ear.last_murmur + 0.5


def test_overflow_retries_a_smaller_view_and_keeps_the_original_history():
    async def go():
        s = Call([]).s
        s.history += [{"role": "user", "content": f"Question {i} about my contact details."} for i in range(150)]
        before, attempted = list(s.history), []

        async def stream(messages, **kw):
            attempted.append(messages)
            if len(attempted) < 3:
                raise ContextFull()
            yield "Your latest answer is the one I'll use."

        s.llm.stream = stream
        r = Reply("Can you use my new answer?", time.monotonic())
        await s._think(r, asyncio.Queue())
        assert len(attempted[0]) > len(attempted[1]) > len(attempted[2]) == 2
        assert all(p[-1]["content"].endswith(r.user) for p in attempted)
        assert "latest answer" in r.text and s.history == before
    asyncio.run(go())


def test_spare_model_memory_and_context_errors_do_not_restart_the_server():
    assert config.call_context(1) > config.call_context(config.MAX_CALLS)

    async def go():
        llm = LLM()
        await llm.client.aclose()
        error = {"error": {"message": "request exceeds the available context size"}}
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(400, json=error))) as client:
            llm.client = client
            with pytest.raises(ContextFull):
                await anext(llm.stream([]))
        assert not llm.failed and not llm.agents
    asyncio.run(go())


def test_tag_after_final_spoken_sentence_is_still_read():
    async def go():
        text = "I'll let you go now and leave the details with the team so you can get back to the rest of your day."
        s = Call([text + " |[EN|D]"], slow=0).s
        r = Reply("Thanks.", 0)
        await s._think(r, asyncio.Queue())
        assert r.tags == {"END"} and r.text.strip() == text
    asyncio.run(go())
