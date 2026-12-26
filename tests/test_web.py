"""The server the way the dashboard, the specialists and the phone provider meet it: run.py with real sockets, routes, database and call
centre. Only the models are replaced, by the players of demo_floor.py at twenty times the speed."""
import asyncio
import base64
import contextlib
import functools
import hashlib
import hmac
import json
import os
import random
import re
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
import websockets

import demo_floor
import run
from app import calls, config, phones, telephony
from app.db import new_id

WORK = Path(__file__).resolve().parent.parent
loop = asyncio.new_event_loop()          # the server lives on it, and runs whenever a test does
TLS = ssl.create_default_context()
TLS.check_hostname, TLS.verify_mode = False, ssl.CERT_NONE


def free_port():
    """A free port, and so is the one after it: the demo takes both. Below 49152 no outgoing connection can grab them meanwhile."""
    while True:
        port = random.randrange(20000, 49000)
        with socket.socket() as a, socket.socket() as b, contextlib.suppress(OSError):
            a.bind(("127.0.0.1", port))
            b.bind(("127.0.0.1", port + 1))
            return port


def live(test):
    """An async test, run on the server's loop."""
    @functools.wraps(test)
    def on_the_loop(*args, **kw):
        loop.run_until_complete(asyncio.wait_for(test(*args, **kw), 40))
    return on_the_loop


async def until(check, seconds=10):
    """Wait for something to become true, and return it."""
    end = time.monotonic() + seconds
    while not (x := check()):
        assert time.monotonic() < end, "waited in vain"
        await asyncio.sleep(0.02)
    return x


class Inbox:
    """A dashboard socket that keeps what it gets."""

    def __init__(self, ws):
        self.ws, self.got, self.code = ws, [], None
        self.task = asyncio.create_task(self._read())

    async def _read(self):
        try:
            async for m in self.ws:
                self.got.append(json.loads(m) if isinstance(m, str) else m)
        except websockets.ConnectionClosed:
            pass
        self.code = self.ws.close_code

    async def send(self, **data):
        await self.ws.send(json.dumps(data))

    async def wait(self, type_, **fields):
        wanted = {"type": type_, **fields}
        return await until(lambda: next((m for m in self.got if isinstance(m, dict) and wanted.items() <= m.items()), None))

    def sound(self):
        return [m for m in self.got if isinstance(m, bytes)]


@contextlib.asynccontextmanager
async def dial_in(client, path, **headers):
    """Open a socket the way the page of this client would."""
    site = str(client.base_url).rstrip("/")
    if cookie := client.cookies.get("cc_session"):
        headers["Cookie"] = f"cc_session={cookie}"
    async with websockets.connect("ws" + site[4:] + path, ssl=TLS if site.startswith("https") else None, origin=headers.pop("Origin", site),
                                  additional_headers=headers, max_queue=None) as ws:
        yield Inbox(ws)


@pytest.fixture(scope="module")
def floor():
    """run.py as it runs for the owner, with a second address for people who log in."""
    config.HTTP_PORT, config.LAN_PORT = free_port(), free_port()
    from app import server
    server.URL = f"http://localhost:{config.HTTP_PORT}"
    before = {k: getattr(calls, k) for k in ("CallSession", "PracticeCustomer", "ANALYSIS_GAP_S")}
    demo_floor.install(server, 20)
    f = SimpleNamespace(server=server, cc=server.cc, db=server.db, lan=f"https://127.0.0.1:{config.LAN_PORT}", pages=[])
    load, asked = server.services.start, asyncio.Event()

    async def load_later():                            # the models take until we have seen what the page does meanwhile
        await asked.wait()
        await load()
    server.services.start = load_later

    async def start():
        f.running = asyncio.create_task(run.main(host="127.0.0.1"))
        f.owner = httpx.AsyncClient(base_url=f"http://127.0.0.1:{config.HTTP_PORT}", timeout=20)
        await until(lambda: server.cc.clients is not None and getattr(server.app.state, "loading", None))
        async def up():
            with contextlib.suppress(httpx.HTTPError):
                return (await f.owner.get("/api/health")).status_code == 200
        while not await up():
            await asyncio.sleep(0.05)
        f.early = [await f.owner.get("/"), await f.owner.get("/api/state"), await f.owner.post("/api/campaigns", json={
            "agent_ids": [f.db.q("SELECT id FROM agents")[0]["id"]], "lead_ids": [lead(f, practice=1)["id"]]})]
        asked.set()
        await until(lambda: server.cc.ready)
        f.agents = f.db.q("SELECT * FROM agents ORDER BY created")
        for name, role in (("Nino", "retention"), ("Giorgi", "retention"), ("Dana", "admin")):
            r = await f.owner.post("/api/users", json={"name": name, "username": name.lower(), "password": "long enough", "role": role})
            assert r.status_code == 200, r.text
    loop.run_until_complete(asyncio.wait_for(start(), 30))
    yield f

    async def stop():
        for c in (f.owner, *f.pages):
            await c.aclose()
        signal.raise_signal(signal.SIGINT)
        assert await f.running is None
    loop.run_until_complete(asyncio.wait_for(stop(), 20))
    for k, v in before.items():
        setattr(calls, k, v)


numbers = iter(range(10_000))


def lead(f, **fields):
    n = next(numbers)
    phone = f"+1303{5550000 + n}" if n < 100 else f"+1720{2000000 + n}"
    return f.db.insert("leads", {"name": f"Lead {n}", "phone": phone, "list": "Tests", **fields})


async def login(f, name, password="long enough"):
    c = httpx.AsyncClient(base_url=f.lan, verify=False, timeout=20)
    f.pages.append(c)
    r = await c.post("/api/login", json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    return c


async def talk(f, script="keen", **more):
    """Somebody picks up, and this script begins. Returns the live call."""
    demo_floor.decks.clear()
    demo_floor.decks[f.agents[0]["name"]].append(demo_floor.SCRIPTS[script])
    who = lead(f, practice=1, **more)
    session = await f.cc.begin(new_id(), f.agents[0], who, demo_floor.DemoCustomer(None, None, who), "practice")
    return f.cc.live[session.call_id]


@pytest.fixture(autouse=True)
def quiet(request):
    """Practice customers always pick up, and no call is left over for the next test."""
    pick = demo_floor.DemoCustomer.__init__
    demo_floor.DemoCustomer.__init__ = lambda self, *a: (pick(self, *a), setattr(self, "persona", "talks"))[0]
    yield
    demo_floor.DemoCustomer.__init__ = pick
    if "floor" in request.fixturenames:
        f = request.getfixturevalue("floor")

        async def hang_up():
            for call_id in [*f.cc.live, *f.cc.pending]:
                await f.owner.post(f"/api/live/{call_id}/hangup")
            await until(lambda: not f.cc.live and not f.cc.pending)
        loop.run_until_complete(asyncio.wait_for(hang_up(), 20))


# ---------------------------------------------------------------------------- starting
def test_page_comes_up_before_the_models(floor):
    page, state, campaign = floor.early
    assert page.status_code == 200 and "<html" in page.text.lower()
    assert state.json()["ready"] is False and state.json()["health"]["ready"] is False
    assert campaign.status_code == 503 and "getting ready" in campaign.json()["detail"]


def command(*args, **env):
    return subprocess.run([sys.executable, *args], cwd=WORK, capture_output=True, text=True, encoding="utf-8", timeout=30,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", **{k: str(v) for k, v in env.items()}})


def test_second_copy_leaves_the_first_alone(floor, tmp_path):
    camp = floor.db.insert("campaigns", {"name": "Running", "agent_ids": [], "line": "phone", "concurrency": 1, "status": "running"})
    r = command("run.py", "--open", AIAGENT_DATA=config.DATA_DIR, HTTP_PORT=free_port())
    assert r.returncode == 0, r.stderr
    assert "already running" in r.stdout and "http://localhost:" in r.stdout
    assert floor.db.get("campaigns", camp["id"])["status"] == "running"          # opening the database would have paused it
    floor.db.delete("campaigns", camp["id"])


def test_port_in_use_is_explained(tmp_path):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        r = command("run.py", AIAGENT_DATA=tmp_path, HTTP_PORT=port, LAN_PORT=0)
    assert r.returncode == 1 and f"Another program is using port {port}" in r.stderr
    assert "Traceback" not in r.stderr


def test_models_that_fail_end_the_app_with_a_sentence(tmp_path):
    code = ("import asyncio, sys; sys.path.insert(0, 'tests'); import demo_floor, run\n"
            "from app import server\n"
            "demo_floor.install(server, 20)\n"
            "def broken(): raise OSError('the file parakeet.onnx is missing')\n"
            "server.Ears = broken\n"
            "sys.exit(asyncio.run(run.main()))")
    r = command("-c", code, AIAGENT_DATA=tmp_path, HTTP_PORT=free_port(), LAN_PORT=0)
    assert r.returncode == 1 and r.stderr.strip() == "The speech models could not be loaded: the file parakeet.onnx is missing"


def test_ctrl_c_ends_it_politely():
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "AIAGENT_DATA": ""}
    p = subprocess.Popen([sys.executable, "tests/demo_floor.py", str(free_port()), "--fast"], cwd=WORK, env=env, text=True, encoding="utf-8",
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    try:
        said = []
        assert any(said.append(line) or "The agents are ready." in line for line in p.stdout), said
        time.sleep(3)                                  # some phones ring, some people talk
        p.send_signal(signal.CTRL_BREAK_EVENT)         # a console sends Ctrl+C to all of its programs, and this one only to this one
        out, _ = p.communicate(timeout=20)
        assert p.returncode == 0 and out.splitlines()[-1] == "Closing the app.", out
    finally:
        p.kill()


# ---------------------------------------------------------------------------- who may do what
@live
async def test_nobody_gets_in_without_a_login(floor):
    async with httpx.AsyncClient(base_url=floor.lan, verify=False) as c:
        assert (await c.get("/")).status_code == 200 and (await c.get("/static/js/store.js")).status_code == 200
        for path in ("/api/state", "/api/leads", "/api/calls", "/api/health"):
            r = await c.get(path)
            assert r.status_code == 401 and r.json() == {"detail": "Log in first"}
        async with dial_in(c, "/ws/events") as ws:
            await until(lambda: ws.code)
            assert ws.code == 4401 and not ws.got
    evil = {"Host": "evil.example", "Origin": "http://evil.example"}
    assert (await floor.owner.get("/api/state", headers={"Host": "evil.example"})).status_code == 403
    assert (await floor.owner.post("/api/leads/practice", json={"count": 1}, headers={"Origin": evil["Origin"]})).status_code == 403
    with pytest.raises(websockets.InvalidStatus):
        async with dial_in(floor.owner, "/ws/events", Origin="http://evil.example"):
            pass


@live
async def test_specialists_only_reach_their_own_things(floor):
    nino = await login(floor, "nino")
    allowed = {"/api/state", "/api/health", "/api/logout", "/api/login", "/api/calls/{call_id}",
               "/api/calls/{call_id}/recording", "/api/calls/{call_id}/disposition"}
    refused = 0
    for route in floor.server.app.routes:
        if getattr(route, "methods", None) and route.path.startswith("/api/") and route.path not in allowed:
            for method in route.methods - {"HEAD"}:
                upload = re.search("import|extract", route.path)
                kw = {"files": {"file": ("a.csv", b"x")}} if upload else {"json": {}} if method in ("POST", "PUT") else {}
                r = await nino.request(method, re.sub(r"\{\w+\}", "x", route.path), **kw)
                assert r.status_code == 403, (method, route.path, r.status_code)
                refused += 1
    assert refused >= 31
    state = (await nino.get("/api/state")).json()
    assert state["me"]["name"] == "Nino" and state["live"] == [] and "settings" not in state and state["my_calls"] == []
    live = await talk(floor)
    for path in (f"/ws/listen/{live.rec['id']}", f"/ws/desk/{live.rec['id']}?take=1", "/ws/talk"):
        with pytest.raises(websockets.InvalidStatus):
            async with dial_in(nino, path):
                pass
    other = floor.db.insert("calls", {"channel": "phone", "started": time.time(), "ended": time.time(), "transferred_to": "Giorgi"})
    assert (await nino.get(f"/api/calls/{other['id']}")).status_code == 403


@live
async def test_burst_of_guesses(floor, monkeypatch):
    threads, check = [], floor.server.check_password
    monkeypatch.setattr(floor.server, "check_password", lambda *a: threads.append(threading.current_thread()) or check(*a))
    async with httpx.AsyncClient(base_url=floor.lan, verify=False, timeout=30) as c:
        guesses = [c.post("/api/login", json={"username": f"x{i}", "password": "guess"}) for i in range(60)]
        codes = [r.status_code for r in await asyncio.gather(*guesses)]
        assert codes.count(401) == 8 and codes.count(429) == 52
        assert len(threads) == 8 and threading.main_thread() not in threads       # checking takes long, and that one carries the calls
        r = await c.post("/api/login", json={"username": "nino", "password": "long enough"})
        assert r.status_code == 429 and "five minutes" in r.json()["detail"]
    floor.server.tries.clear()


@live
async def test_password_is_taken_as_it_was_typed(floor):
    r = await floor.owner.post("/api/users", json={"name": "Spacey", "username": " spacey ", "password": "ends in space ", "role": "admin"})
    assert r.status_code == 200
    await login(floor, "spacey", "ends in space ")
    assert (await floor.owner.post("/api/users", json={"name": "Long", "username": "x" * 41, "password": "long enough"})).status_code == 400
    assert (await floor.owner.post("/api/users", json={"name": "Spacey", "username": "other", "password": "long enough"})).status_code == 400


@live
async def test_sockets_end_with_the_login(floor):
    r = await floor.owner.post("/api/users", json={"name": "Gone", "username": "gone", "password": "long enough", "role": "admin"})
    assert r.status_code == 200
    gone, nino, dana = [await login(floor, n) for n in ("gone", "nino", "dana")]
    async with (dial_in(gone, "/ws/events") as a, dial_in(nino, "/ws/events") as b, dial_in(dana, "/ws/events") as c,
                dial_in(floor.owner, "/ws/events") as o):
        for ws in (a, b, c, o):
            await ws.wait("hello")
        uid = floor.db.one("SELECT id FROM users WHERE username='gone'")["id"]
        await floor.owner.delete(f"/api/users/{uid}")
        await until(lambda: a.code)
        await nino.post("/api/logout")
        await until(lambda: b.code)
        assert (a.code, b.code) == (4401, 4401) and c.code is None and o.code is None
        login_ = floor.server.sessions[dana.cookies["cc_session"]]
        login_[1] = time.time() + 60                   # the page is open, so the login doesn't run out
        floor.server.close_logged_out()
        assert login_[1] > time.time() + 13 * 3600 and c.code is None
        login_[1] = time.time() - 1                    # it did run out, for example while the computer slept
        floor.server.close_logged_out()
        await until(lambda: c.code)
        assert c.code == 4401
    assert (await dana.get("/api/state")).status_code == 401


# ---------------------------------------------------------------------------- live calls
@live
async def test_events_and_state(floor):
    async with dial_in(floor.owner, "/ws/events") as ws:
        hello = await ws.wait("hello")
        await ws.ws.send("not json")
        await ws.ws.send(b"\x00\x01")
        await ws.ws.send("[1]")
        await ws.send(type="ping")
        await ws.wait("pong")
        await ws.send(type="desk", available=True, name="Shono")
        await ws.wait("desks")
        demo_floor.decks[floor.agents[0]["name"]].append(demo_floor.SCRIPTS["keen"])
        r = await floor.owner.post("/api/dial", json={"lead_id": lead(floor, practice=1)["id"], "agent_id": floor.agents[0]["id"]})
        assert (await ws.wait("dialing"))["dial"]["call_id"] == r.json()["call_id"]
        started = await ws.wait("call_started")
        live = floor.cc.live[r.json()["call_id"]]
        assert started["call"]["id"] == live.rec["id"] and started["call"]["line"] == 1
        state = (await floor.owner.get("/api/state")).json()
        assert state["ready"] and state["max_calls"] == config.MAX_CALLS and state["me"]["role"] == "admin"
        assert [c["id"] for c in state["live"]] == [live.rec["id"]] and state["live"][0]["trace"]["step"] == 0.1
        assert {"id": hello["client"], "name": "Shono", "available": True, "on_call": None, "role": "admin"} in state["desks"]
        assert {"transcript", "marks", "lead", "needs", "phone_text"} <= set(state["live"][0])
        assert len(state["voices"]) >= 8 and state["voices"][0]["id"]
        assert set(state["voices"][0]) == {"id", "gender", "accent", "description", "order"}
        assert state["lan"] == {"port": config.LAN_PORT, "urls": floor.server.lan_urls()}
        for kind in ("line", "partial", "state", "metrics", "levels", "live"):
            await ws.wait(kind)
        await ws.wait("transfer_ringing", call_id=live.rec["id"])
        assert (await floor.owner.get("/api/state")).json()["ringing"][0]["id"] == live.rec["id"]
        await ws.send(type="decline", call_id=live.rec["id"])
        await ws.wait("transfer_missed", call_id=live.rec["id"])
        await ws.wait("call_ended", call_id=live.rec["id"])
        done = (await ws.wait("call_summary", call_id=live.rec["id"]))["call"]
        assert done["outcome"] == "callback" and done["transfer_status"] == "missed"


@live
async def test_no_new_calls_while_the_model_restarts(floor, monkeypatch):
    live, up = await talk(floor), {"brain": True, "voice": False}
    monkeypatch.setattr(floor.cc.services, "status", lambda: [{"name": n, "label": n, "up": u, "restarts": 1} for n, u in up.items()])
    assert (await floor.owner.get("/api/state")).json()["ready"]       # there is a second voice, but no second model
    up["brain"] = False
    async with dial_in(floor.owner, "/ws/events") as ws:
        await ws.wait("hello")
        floor.cc.health_changed()
        assert not (await ws.wait("health"))["health"]["ready"]
    for path, body in (("/api/campaigns", {"agent_ids": [floor.agents[0]["id"]], "lead_ids": [lead(floor, practice=1)["id"]]}),
                       ("/api/dial", {"agent_id": floor.agents[0]["id"], "lead_id": lead(floor, practice=1)["id"]})):
        r = await floor.owner.post(path, json=body)
        assert r.status_code == 503 and "starting again" in r.json()["detail"], path
    async with dial_in(floor.owner, f"/ws/talk?agent_id={floor.agents[0]['id']}") as ws:
        assert "starting again" in (await ws.wait("error"))["message"]
    assert not live.session.ended


@live
async def test_play_the_customer(floor):
    async with dial_in(floor.owner, f"/ws/talk?agent_id={floor.agents[0]['id']}&name=Alex") as ws:
        call_id = (await ws.wait("started"))["call_id"]
        for _ in range(20):
            await ws.ws.send((np.random.randn(640) * 3000).astype(np.int16).tobytes())
            await asyncio.sleep(0.005)
        await ws.wait("line", role="user")
        await until(lambda: len(ws.sound()) > 10)
        assert floor.cc.live[call_id].rec["channel"] == "browser"
        await ws.send(type="hangup")
        await until(lambda: ws.code)
        assert call_id not in floor.cc.live
    async with dial_in(floor.owner, "/ws/talk?agent_id=nope") as ws:
        assert "no longer exists" in (await ws.wait("error"))["message"]


@live
async def test_listen_in(floor):
    live = await talk(floor, "dnc")
    async with dial_in(floor.owner, "/ws/events") as events, dial_in(floor.owner, f"/ws/listen/{live.rec['id']}") as ws:
        await until(lambda: {m[0] for m in ws.sound()} == {0, 1})
        assert all(len(m) % 2 == 1 for m in ws.sound())
        await until(lambda: live.snapshot()["listeners"] == ["Owner"])
        await ws.wait("ended")
        await until(lambda: ws.code)
        await events.wait("call_ended", call_id=live.rec["id"])
    async with dial_in(floor.owner, "/ws/listen/nope") as ws:
        await ws.wait("ended")


async def mic(ws, seconds):
    """Somebody talks into a microphone for a while."""
    for _ in range(int(seconds / 0.02)):
        await ws.ws.send((np.random.randn(320) * 3000).astype(np.int16).tobytes())
        await asyncio.sleep(0.02)


@live
async def test_take_a_call_and_give_it_back(floor):
    live = await talk(floor, "talker")
    call_id = live.rec["id"]
    async with dial_in(floor.owner, "/ws/events") as events:
        me = (await events.wait("hello"))["client"]
        async with dial_in(floor.owner, f"/ws/desk/{call_id}?client={me}&take=1") as desk:
            await desk.wait("connected")
            assert live.session.mode == "bridged" and live.snapshot()["person"]
            async with dial_in(floor.owner, f"/ws/desk/{call_id}?client={me}&take=1") as again:       # a double click
                await again.wait("gone")
            await asyncio.sleep(0.1)
            assert live.session.mode == "bridged" and desk.code is None
            await mic(desk, 0.5)
            await until(lambda: any(line["role"] == "human" for line in live.session.transcript))
            await until(lambda: len(desk.sound()) > 3)
            await desk.send(type="back")
            await desk.wait("returned")
            await until(lambda: desk.code)
        assert live.session.mode == "ai" and call_id in floor.cc.live
        kinds = [m["kind"] for m in live.snapshot(True)["marks"]]
        assert "person" in kinds and "back" in kinds


@live
async def test_dropped_connection_does_not_end_the_call(floor, monkeypatch):
    monkeypatch.setattr(floor.server, "GONE_S", 0.5)
    live = await talk(floor, "talker")
    async with dial_in(floor.owner, "/ws/events") as events:
        me = (await events.wait("hello"))["client"]
        async with dial_in(floor.owner, f"/ws/desk/{live.rec['id']}?client={me}&take=1") as desk:
            await desk.wait("connected")
            desk.ws.transport.abort()                  # the network cable, not the Hang up button
        await until(lambda: live.session.mode == "ai")
        assert not live.session.ended
        async with dial_in(floor.owner, f"/ws/desk/{live.rec['id']}?client={me}&take=1") as desk:
            await desk.wait("connected")
            await mic(desk, 1)
            assert live.session.mode == "bridged"
            await until(lambda: live.session.mode == "ai", 2)          # their Wi-Fi is gone: no goodbye, just no more sound
        assert not live.session.ended and "Owner lost the connection, so the agent took over" in [m["text"] for m in live.marks]
        async with dial_in(floor.owner, f"/ws/desk/{live.rec['id']}?client={me}&take=1") as desk:
            await desk.wait("connected")
            await desk.send(type="hangup")
            await events.wait("call_ended", call_id=live.rec["id"])


@live
async def test_specialist_picks_up(floor):
    nino, giorgi = await login(floor, "nino"), await login(floor, "giorgi")
    async with dial_in(nino, "/ws/events") as a, dial_in(giorgi, "/ws/events") as b:
        ids = [(await ws.wait("hello"))["client"] for ws in (a, b)]
        for ws in (a, b):
            await ws.send(type="desk", available=True, name="Somebody else")
        live = await talk(floor, "vans" if floor.agents[0]["name"] == "Marcus" else "keen")
        call_id = live.rec["id"]
        ring = await a.wait("transfer_ringing", call_id=call_id)
        assert ring["call"]["transcript"] and ring["call"]["lead"] is not None
        assert (await nino.get("/api/state")).json()["ringing"][0]["id"] == call_id
        async with dial_in(nino, f"/ws/desk/{call_id}?client={ids[0]}") as desk:
            await desk.wait("connected")
            async with dial_in(giorgi, f"/ws/desk/{call_id}?client={ids[1]}") as late:
                await late.wait("gone")
                await until(lambda: late.code)
            assert live.session.mode == "bridged" and live.snapshot()["person"] == "Nino"
            await b.wait("transfer_accepted", call_id=call_id, by="Nino")
            await mic(desk, 0.4)
            await desk.send(type="hangup")
            await until(lambda: desk.code)
        await until(lambda: floor.db.get("calls", call_id)["outcome"] not in ("live", "pending"))
        state = (await nino.get("/api/state")).json()
        assert state["my_calls"][0]["id"] == call_id and state["my_calls"][0]["transferred_to"] == "Nino"
        assert (await nino.get(f"/api/calls/{call_id}")).json()["transcript"]
        assert (await giorgi.get(f"/api/calls/{call_id}")).status_code == 403
        later = int(time.time()) + 86400
        r = await nino.post(f"/api/calls/{call_id}/disposition", json={"disposition": "follow_up", "note": "Call again", "callback_ts": later})
        assert r.status_code == 200
        assert floor.db.get("leads", live.rec["lead_id"])["callback_ts"] == later
        assert live.rec["lead_id"] in [l["id"] for l in (await nino.get("/api/state")).json()["callbacks"]]


@live
async def test_actions_on_a_call(floor):
    live = await talk(floor, "price")
    base = f"/api/live/{live.rec['id']}"
    assert (await floor.owner.post(base + "/note", json={"text": "  "})).status_code == 400
    assert (await floor.owner.post(base + "/note", json={"text": "Mention the winter offer"})).status_code == 200
    assert (await floor.owner.post(base + "/say", json={"text": "We also have a winter offer."})).status_code == 200
    await until(lambda: any("winter offer" in line["text"] for line in live.session.transcript))
    marks = (await floor.owner.get(base)).json()["marks"]
    assert {"note", "said"} <= {m["kind"] for m in marks}
    r = await floor.owner.post(base + "/cancel")
    assert r.status_code == 409 and r.json()["detail"]                       # nothing rings
    assert (await floor.owner.post(base + "/dance")).status_code == 404
    assert (await floor.owner.post(base + "/hangup")).status_code == 200
    await until(lambda: live.session.ended)
    r = await floor.owner.post(base + "/hangup")
    assert r.status_code == 404 and "over" in r.json()["detail"]


@live
async def test_slow_browser_cannot_hold_up_a_call(floor):
    from app.transports import DeskTransport

    class Stuck:
        def __init__(self):
            self.go, self.sent = asyncio.Event(), []

        async def send_bytes(self, x):
            await self.go.wait()
            self.sent.append(x)
        send_text = send_bytes

        async def close(self):
            self.sent.append("closed")
    ws = Stuck()
    desk = DeskTransport(ws)
    t = time.monotonic()
    for i in range(500):
        desk.send_audio(np.zeros(320, np.int16))
        if i % 100 == 0:
            desk.send_json({"type": "line", "n": i})
    assert time.monotonic() - t < 0.1 and desk.q.qsize() < 40
    desk.close()
    ws.go.set()
    await desk.task
    assert [json.loads(x)["n"] for x in ws.sent if isinstance(x, str) and x != "closed"] == [0, 100, 200, 300, 400] and ws.sent[-1] == "closed"


# ---------------------------------------------------------------------------- leads
@live
async def test_leads_and_search(floor):
    own = floor.owner
    r = await own.post("/api/leads", json={"name": "Maria Lopez", "phone": "(415) 555-0171", "list": "Practice"})
    assert r.json()["added"] == 1, r.text
    assert (await own.post("/api/leads", json={"name": "Again", "phone": "+1 415 555 0171"})).status_code == 400
    assert (await own.post("/api/leads", json={"name": "No number", "phone": "12"})).status_code == 400
    for q in ("415 555 01 71", "+1 (415) 555-0171", "415-555-0171", "maria", "4155550171"):
        found = (await own.get("/api/leads", params={"q": q})).json()
        assert found["total"] == 1, q
    row = found["rows"][0]
    assert row["phone"] == "+14155550171" and row["phone_text"] == phones.text("+14155550171") and re.fullmatch(r"\d\d:\d\d", row["local_time"])
    assert row["list"] == "Practice (uploaded)" and row["practice"] == 0
    assert (await own.get("/api/leads", params={"q": "100%"})).json()["total"] == 0
    full = (await own.get(f"/api/leads/{row['id']}")).json()
    assert full["calls"] == [] and full["blocked"] is False
    change = {"status": "calling", "notes": "Prefers texts", "callback_ts": 1900000000, "callback_at": "in May"}
    r = await own.put(f"/api/leads/{row['id']}", json=change)
    assert r.json()["status"] == "new" and r.json()["notes"] == "Prefers texts" and r.json()["callback_ts"] == 1900000000
    assert row["id"] in [l["id"] for l in (await own.get("/api/callbacks")).json()]
    assert (await own.put(f"/api/leads/{row['id']}", json={"callback_ts": None})).json()["callback_ts"] is None
    names = [l["name"] for l in (await own.get("/api/leads", params={"sort": "-name", "size": 200})).json()["rows"]]
    assert names == sorted(names, key=str.lower, reverse=True)
    assert (await own.delete(f"/api/leads/{row['id']}")).status_code == 200
    assert (await own.get(f"/api/leads/{row['id']}")).status_code == 404


@live
async def test_import_and_export(floor):
    own = floor.owner
    text = "Name,Phone,Email,Notes\nAda West,(312) 555-0144,,\nBo East,9.95555E+11,,\nCy North,+1 312 555 0145,cy@example.com,=1+1\n"
    upload = {"file": ("spring.csv", text.encode())}
    r = (await own.post("/api/leads/import?preview=true", files=upload)).json()
    assert (r["found"], r["new"], r["problem_count"]) == (2, 2, 1) and r["problems"] and r["columns"]["phone"] == "Phone"
    async with dial_in(own, "/ws/events") as ws:
        await ws.wait("hello")
        r = (await own.post("/api/leads/import", files=upload)).json()
        await ws.wait("leads")
    assert (r["added"], r["duplicates"], r["blocked"], r["list"]) == (2, 0, 0, "spring")
    assert (await own.post("/api/leads/import", files=upload)).json()["duplicates"] == 2
    csv = (await own.get("/api/leads/export", params={"list": "spring"})).text.lstrip("\ufeff").splitlines()
    assert len(csv) == 3 and csv[0].startswith("name,phone,email")
    assert csv[1] == f"Ada West,{phones.text('+13125550144')},,,spring,new,,0,,,"                      # empty cells stay empty
    assert csv[2].endswith(",'=1+1")                                                                    # and Excel doesn't calculate
    text = "Name,Phone,Do not call\nAda West,(312) 555-0144,yes\nDi South,(312) 555-0147,yes\nEd Hill,(312) 555-0148,\n"
    upload = {"file": ("never.csv", text.encode())}
    assert (await own.post("/api/leads/import?preview=true", files=upload)).json()["dnc"] == 2
    r = (await own.post("/api/leads/import", files=upload)).json()
    assert (r["added"], r["blocked"]) == (2, 1)
    status = {l["phone"]: l["status"] for l in floor.db.q("SELECT * FROM leads WHERE phone LIKE '+1312555014%'")}
    assert status == {"+13125550144": "do_not_call", "+13125550145": "new", "+13125550147": "do_not_call", "+13125550148": "new"}
    async with dial_in(own, "/ws/events") as ws:
        await ws.wait("hello")
        assert (await own.delete("/api/dnc/+13125550144")).status_code == 200
        await ws.wait("leads")
    assert floor.db.one("SELECT status FROM leads WHERE phone='+13125550144'")["status"] == "new"
    bad = await own.post("/api/leads/import", files={"file": ("a.xlsx", b"not a workbook")})
    assert bad.status_code == 400 and bad.json()["detail"]


@live
async def test_long_lists_do_not_stop_the_calls(floor):
    """20,000 people are uploaded, exported, moved and blocked while the loop keeps its 20 ms rhythm."""
    rows = "\n".join(f"Person {i},+1646{2000000 + i}" for i in range(20000))
    late = []

    async def rhythm():
        while True:
            t = time.monotonic()
            await asyncio.sleep(0.02)
            late.append(time.monotonic() - t - 0.02)
    beat = asyncio.create_task(rhythm())
    own = floor.owner
    r = await own.post("/api/leads/import?list_name=Long", files={"file": ("long.csv", ("name,phone\n" + rows).encode())})
    assert r.json()["added"] == 20000, r.text
    assert len((await own.get("/api/leads/export", params={"list": "Long"})).text.splitlines()) == 20001
    r = await own.post("/api/campaigns", json={"list": "Long", "agent_ids": [floor.agents[0]["id"]], "preview": True})
    assert r.json()["count"] == 20000 and r.json()["line"] == "phone"
    r = await own.post("/api/leads/bulk", json={"filter": {"list": "Long"}, "action": "status", "status": "do_not_call"})
    assert r.json()["changed"] == 20000
    assert (await own.get("/api/dnc", params={"q": "646"})).json()["total"] == 20000
    assert (await own.post("/api/leads/bulk", json={"filter": {"list": "Long"}, "action": "delete"})).json()["changed"] == 20000
    beat.cancel()
    late.sort()
    print(f"loop late: worst {late[-1] * 1000:.0f} ms, 99% {late[int(len(late) * .99)] * 1000:.0f} ms")
    assert late[-1] < 0.15 and late[int(len(late) * 0.99)] < 0.06


@live
async def test_do_not_call_box(floor):
    text = """1. +995 555 12 34 56
17\t+995555123457
Maria (apt 12) +995555123458
+995 555 12 34 59, +995555123460
(303) 555-0190
303-555-0191; 303-555-0192
555 12 34"""
    r = (await floor.owner.post("/api/dnc", json={"phones": text})).json()
    assert r["not_understood"] == ["555 12 34"] and r["added"] == 8
    blocked = {b["phone"] for b in (await floor.owner.get("/api/dnc")).json()["rows"]}
    assert {f"+9955551234{n}" for n in (56, 57, 58, 59, 60)} | {"+13035550190", "+13035550191", "+13035550192"} <= blocked
    r = (await floor.owner.post("/api/leads", json={"name": "Nino", "phone": "+995 555 123 456"})).json()
    assert r["added"] == 1 and r["blocked"] == 1
    assert (await floor.owner.delete("/api/dnc/+995555123456")).status_code == 200
    assert not floor.db.is_dnc("+995555123456")
    assert (await floor.owner.get("/api/dnc", params={"q": "303 555 0190"})).json()["total"] == 1
    assert (await floor.owner.post("/api/dnc", json={"phones": " \n "})).status_code == 400


@live
async def test_bulk_do_not_call_counts_during_a_call(floor):
    live = await talk(floor, "talker")
    floor.db.update("leads", live.rec["lead_id"], {"practice": 0})           # as if it was a real person
    idle = lead(floor)
    ids = [live.rec["lead_id"], idle["id"]]
    r = await floor.owner.post("/api/leads/bulk", json={"ids": ids, "action": "status", "status": "contacted"})
    assert r.json() == {"changed": 1}                                         # who is on the phone keeps the status that locks them
    r = await floor.owner.post("/api/leads/bulk", json={"ids": ids, "action": "status", "status": "do_not_call"})
    assert r.json() == {"changed": 2}
    assert all(floor.db.is_dnc(floor.db.get("leads", i)["phone"]) for i in ids)
    assert (await floor.owner.post("/api/leads/bulk", json={"ids": ids, "action": "status", "status": "calling"})).json() == {"changed": 0}
    assert (await floor.owner.post("/api/leads/bulk", json={"ids": ids, "action": "explode"})).status_code == 400


# ---------------------------------------------------------------------------- campaigns, calls, settings
@live
async def test_campaign_audience(floor):
    own, agent = floor.owner, floor.agents[0]["id"]
    good, blocked, gone, tired = lead(floor), lead(floor), lead(floor, status="wrong_number"), lead(floor)
    floor.db.add_dnc(blocked["phone"], "test")
    for _ in range(3):
        floor.db.insert("calls", {"channel": "phone", "phone": tired["phone"], "started": time.time() - 3600, "ended": time.time(),
                                  "outcome": "no_answer"})
        for other in ({"channel": "practice"}, {"channel": "phone", "outcome": "failed"}):                # these didn't bother anybody
            floor.db.insert("calls", {"phone": good["phone"], "started": time.time() - 3600, "ended": time.time(), "outcome": "contacted", **other})
    body = {"agent_ids": [agent], "lead_ids": [l["id"] for l in (good, blocked, gone, tired)]}
    r = (await own.post("/api/campaigns", json={**body, "preview": True})).json()
    assert r["count"] == 1 and r["skipped"] == {"do_not_call": 1, "no_number": 1, "called_out": 1, "busy": 0} and r["line"] == "phone"
    r = await own.post("/api/campaigns", json={**body, "lead_ids": []})
    assert r.status_code == 400 and "No leads" in r.json()["detail"]          # an empty selection is nobody, not everybody
    r = await own.post("/api/campaigns", json=body)
    assert r.status_code == 400 and "No phone line" in r.json()["detail"]
    assert not floor.db.q("SELECT 1 FROM campaigns WHERE status IN ('running','paused')")


@live
async def test_campaign_from_start_to_stop(floor):
    own, agent = floor.owner, floor.agents[0]["id"]
    people = [lead(floor, practice=1, status="callback" if i else "new") for i in range(8)]
    body = {"name": "Double click", "agent_ids": [agent], "lead_ids": [l["id"] for l in people], "concurrency": 3}
    both = await asyncio.gather(*[own.post("/api/campaigns", json=body) for _ in range(2)])
    assert sorted(r.status_code for r in both) == [200, 409]
    camp = next(r.json() for r in both if r.status_code == 200)
    assert camp["status"] == "running" and camp["total"] == 8 and camp["line"] == "practice"
    rows = floor.db.q("SELECT status0, COUNT(*) n FROM campaign_leads WHERE campaign_id=? GROUP BY 1", (camp["id"],))
    assert {r["status0"]: r["n"] for r in rows} == {"callback": 7, "new": 1}
    await until(lambda: len(floor.cc.live) + len(floor.cc.pending) == 3)
    assert (await own.delete("/api/practice")).status_code == 409
    url = f"/api/campaigns/{camp['id']}/"
    assert (await own.post(url + "lines", json={"concurrency": 99})).json()["concurrency"] == config.MAX_CALLS
    assert (await own.post(url + "lines", json={"concurrency": "many"})).status_code == 400
    assert (await own.post(url + "pause")).json()["status"] == "paused"
    assert (await own.get("/api/state")).json()["campaign"]["id"] == camp["id"]                         # so it can be resumed after a reload
    assert (await own.post(url + "resume")).json()["status"] == "running"
    assert (await own.post(url + "stop")).json()["status"] == "stopped"
    assert (await own.post(url + "resume")).status_code == 409
    await until(lambda: not floor.cc.pending)
    assert (await own.get("/api/campaigns")).json()[0]["id"] == camp["id"]


@live
async def test_cancel_a_ringing_call(floor):
    r = await floor.owner.post("/api/dial", json={"lead_id": lead(floor, practice=1)["id"], "agent_id": floor.agents[0]["id"]})
    call_id = r.json()["call_id"]
    assert call_id in floor.cc.pending
    assert call_id in [d["call_id"] for d in (await floor.owner.get("/api/state")).json()["dialing"]]
    assert (await floor.owner.post(f"/api/live/{call_id}/hangup")).status_code == 200
    await asyncio.sleep(0.5)
    assert call_id not in floor.cc.pending and call_id not in floor.cc.live


@live
async def test_calls_stats_and_recordings(floor):
    own = floor.owner
    now = time.time()
    call = floor.db.insert("calls", {"channel": "phone", "started": now, "ended": now + 60, "duration": 60, "lead_name": "Rosa",
                                     "phone": "+13035550177", "outcome": "interested", "hot": 1, "agent_id": floor.agents[0]["id"],
                                     "agent_name": "Jessica", "transcript": [{"role": "user", "text": "The purple one, please", "t": 3}]})
    for params in ({"q": "purple one"}, {"q": "(303) 555-0177"}, {"q": "rosa", "view": "interested"},
                   {"q": "Rosa", "view": "interesting", "agent": floor.agents[0]["id"]}):
        r = (await own.get("/api/calls", params=params)).json()
        assert r["total"] == 1 and r["rows"][0]["id"] == call["id"], params
        assert "transcript" not in r["rows"][0] and r["rows"][0]["recording"] is False
    assert (await own.get("/api/calls", params={"q": "Rosa", "view": "missed"})).json()["total"] == 0
    full = (await own.get(f"/api/calls/{call['id']}")).json()
    assert full["transcript"][0]["text"] == "The purple one, please" and {"marks", "metrics", "trace", "phone_text"} <= set(full)
    assert (await own.get(f"/api/calls/{call['id']}/recording")).status_code == 404
    config.RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    (config.RECORDINGS_DIR / f"{call['id']}.mp3").write_bytes(bytes(range(256)) * 10)
    floor.db.update("calls", call["id"], {"recording": f"{call['id']}.mp3"})
    r = await own.get(f"/api/calls/{call['id']}/recording", headers={"Range": "bytes=100-199"})
    assert r.status_code == 206 and r.content == bytes(range(100, 200)) and r.headers["content-type"] == "audio/mpeg"
    stats = (await own.get("/api/stats", params={"days": 7})).json()
    assert len(stats["days"]) == 7 and stats["funnel"]["interested"] >= 1 and stats["days"][-1]["dialed"] >= 1
    assert (await own.get("/api/calls/nope")).json() == {"detail": "That call no longer exists"}


@live
async def test_settings(floor):
    own = floor.owner
    r = (await own.put("/api/settings", json={"country": "ge", "transfer_phone": "555 12 34 56", "hours_start": "18:00", "hours_end": "03:00",
                                              "max_per_day": 99, "nonsense": 1})).json()
    assert r["country"] == "GE" and r["transfer_phone"] == "+995555123456" and r["hours_end"] == "03:00"
    assert r["max_per_day"] == 10 and "nonsense" not in r
    for bad in ({"country": "Georgia"}, {"transfer_phone": "12"}, {"hours_start": "25:00"}, {"hours_days": []}, {"max_call_min": "long"}):
        r = await own.put("/api/settings", json=bad)
        assert r.status_code == 400 and r.json()["detail"], bad
    r = await own.put("/api/settings", json={"country": "US", "transfer_phone": "", "hours_start": "09:00", "hours_end": "19:00",
                                             "max_per_day": 3})
    assert r.json()["transfer_phone"] == ""


@live
async def test_agents_and_voices(floor):
    own = floor.owner
    r = (await own.post("/api/agents", json={"name": "Ruby", "voice": "Delia", "speed": 9,
                                             "style": {"tempo": 1.3, "murmurs": 7, "room": "moon"}})).json()
    assert r["speed"] == 1.3 and r["style"] == {"tempo": 1.3, "murmurs": 1.0, "breaths": True, "hesitations": "some", "room": "none"}
    r = (await own.put(f"/api/agents/{r['id']}", json={"voicemail": "Hi, it's Ruby.", "style": {"breaths": False}})).json()
    assert r["voicemail"] == "Hi, it's Ruby." and r["style"]["breaths"] is False and r["style"]["tempo"] == 1.3
    assert (await own.post("/api/agents", json={"name": "", "voice": "Delia"})).status_code == 400
    assert (await own.post("/api/agents", json={"name": "X", "voice": "af_bella"})).status_code == 400
    assert (await own.put(f"/api/agents/{r['id']}", json={"knowledge": "x" * 7000})).status_code == 400
    for kind in ("line", "exchange"):
        wav = await own.post("/api/voice-preview", json={"voice": "Delia", "speed": 1, "style": r["style"], "kind": kind})
        assert wav.status_code == 200 and wav.content[:4] == b"RIFF" and json.loads(wav.headers["x-marks"])
    opening = await own.post("/api/voice-preview", json={
        "voice": "Nora", "name": "Ruby", "kind": "opening",
        "first_message": "Hi {lead_first_name}, it's {agent_name} with Oak Street. Got a minute?"})
    assert json.loads(opening.headers["x-marks"])[0]["text"] == (
        "Hi Maria, it's Ruby, an AI assistant with Oak Street. Got a minute?")
    assert (await own.delete(f"/api/agents/{r['id']}")).status_code == 200
    r = await own.post("/api/extract-text", files={"file": ("facts.txt", "Panels last 25 years.".encode())})
    assert r.json() == {"text": "Panels last 25 years."}


# ---------------------------------------------------------------------------- the phone provider
class FakeTwilio(telephony.TwilioProvider):
    """Takes the place of Twilio's API, not of our side of it."""

    def __init__(self):
        self.dialed, self.broken = [], False

    def configured(self):
        return True

    async def check(self):
        return ""

    async def dial(self, to_number, call_id):
        self.dialed.append((to_number, call_id))
        return "CA" + call_id

    async def hangup(self, ref):
        if self.broken:
            raise RuntimeError("Twilio can't be reached")


@pytest.fixture
def twilio(monkeypatch):
    p = FakeTwilio()
    monkeypatch.setitem(telephony.PROVIDERS, "twilio", p)
    monkeypatch.setattr(config, "TWILIO_AUTH_TOKEN", "token")
    monkeypatch.setattr(config, "PUBLIC_URL", "https://tunnel.example")
    return p


def signed(path, form):
    data = config.PUBLIC_URL + path + "".join(k + form[k] for k in sorted(form))
    return {"X-Twilio-Signature": base64.b64encode(hmac.new(b"token", data.encode(), hashlib.sha1).digest()).decode(), "Host": "tunnel.example"}


async def ring(f, twilio, **fields):
    r = await f.owner.post("/api/dial", json={"lead_id": lead(f, **fields)["id"], "agent_id": f.agents[0]["id"], "force": True})
    assert r.status_code == 200, r.text
    await until(lambda: any(c == r.json()["call_id"] for _, c in twilio.dialed))
    return r.json()["call_id"]


@live
async def test_phone_call_through_twilio(floor, twilio):
    assert (await floor.owner.get("/twilio/ping", headers={"Host": "tunnel.example"})).text == telephony.PING
    call_id = await ring(floor, twilio)
    async with dial_in(floor.owner, "/twilio/stream") as ws:
        await ws.send(event="connected")
        await ws.send(event="start", start={"streamSid": "MZ1", "callSid": "CA1", "customParameters": {"call_id": call_id}})
        live = await until(lambda: floor.cc.live.get(call_id))
        media = {"payload": base64.b64encode(b"\xff" * 160).decode()}
        await ws.send(event="media", media=media)
        twilio.broken = True                           # our request to hang up fails: the stream has to be closed instead
        assert (await floor.owner.post(f"/api/live/{call_id}/hangup")).status_code == 200
        await until(lambda: live.session.ended)
        with contextlib.suppress(websockets.ConnectionClosed):
            await ws.send(event="media", media=media)
        await until(lambda: ws.code)
    async with dial_in(floor.owner, "/twilio/stream") as ws:                    # somebody else's call
        await ws.send(event="start", start={"streamSid": "MZ2", "callSid": "CA2", "customParameters": {"call_id": "nope"}})
        await until(lambda: ws.code)


@live
async def test_twilio_reports(floor, twilio):
    call_id = await ring(floor, twilio)
    path, form = f"/twilio/status?call_id={call_id}", {"CallStatus": "no-answer", "CallSid": "CA1"}
    assert (await floor.owner.post(path, data=form, headers={"Host": "tunnel.example"})).status_code == 403
    assert call_id in floor.cc.pending
    assert (await floor.owner.post(path, data=form, headers=signed(path, form))).status_code == 204
    assert call_id not in floor.cc.pending and floor.db.get("calls", call_id)["outcome"] == "no_answer"
    for status, words in (("completed", "<Response><Hangup/></Response>"), ("no-answer", "call you back")):
        call = floor.db.insert("calls", {"channel": "phone", "started": time.time() - 90, "ended": time.time(), "duration": 60,
                                         "outcome": "transferred", "transfer_status": "phone", "lead_id": lead(floor)["id"]})
        path, form = f"/twilio/dialed?call_id={call['id']}", {"DialCallStatus": status}
        r = await floor.owner.post(path, data=form, headers=signed(path, form))
        assert r.status_code == 200 and words in r.text and r.headers["content-type"].startswith("text/xml")
    assert floor.db.get("calls", call["id"])["transfer_status"] == "missed"


@live
async def test_calling_hours_in_their_time(floor, twilio):
    now = time.time()
    begin, end = [time.strftime("%H:%M", time.gmtime(now + s)) for s in (-3600, 3600)]                   # open where it is UTC now
    hours = {"hours_enabled": True, "hours_local": True, "hours_days": list(range(7)), "hours_start": begin, "hours_end": end}
    before = floor.db.settings()
    assert (await floor.owner.put("/api/settings", json=hours)).status_code == 200
    far, near = lead(floor, phone="+81312345678"), lead(floor, phone="+442079460958")
    if phones.local_time(near["tz"]) != time.strftime("%H:%M", time.gmtime()):
        pytest.skip("it is summer in London")
    r = await floor.owner.post("/api/dial", json={"lead_id": far["id"], "agent_id": floor.agents[0]["id"]})
    assert r.status_code == 409 and phones.local_time(far["tz"])[:2] in r.json()["detail"]
    r = await floor.owner.post("/api/dial", json={"lead_id": near["id"], "agent_id": floor.agents[0]["id"]})
    assert r.status_code == 200, r.text
    r = await floor.owner.post("/api/campaigns", json={"agent_ids": [floor.agents[0]["id"]], "lead_ids": [far["id"], near["id"]],
                                                       "preview": True})
    assert r.json()["count"] == 1 and r.json()["skipped"]["busy"] == 1 and r.json()["open_now"] == 0
    await floor.owner.put("/api/settings", json={k: before[k] for k in hours})
