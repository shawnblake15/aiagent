"""Call centre server: the dashboard, its API, and the sockets that carry live calls (browser, desk, phone provider)."""
import asyncio
import contextlib
import csv
import gc
import io
import ipaddress
import json
import msvcrt
import re
import secrets
import socket
import sys
import time
import weakref
from collections import defaultdict, deque

from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from phonenumbers import SUPPORTED_REGIONS

from . import config, importer, phones, telephony
from .calls import NOT_DIALABLE, CallCenter, Client, brief
from .db import DB, check_password, hash_password, new_id
from .engines import Ears
from .llm import KNOWLEDGE_MAX, LLM, greeting_text
from .practice import make_leads
from .services import Services
from .telephony import TwilioProvider, TwilioTransport, provider
from .transports import BrowserTransport, DeskTransport
from .voice import PreviewUnavailable, Voice, pack

URL = f"http://localhost:{config.HTTP_PORT}"


def only_copy():
    """A second copy on the same data would take the first one's live calls for leftovers of a crash, and dial them again."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    f = open(config.DATA_DIR / "app.lock", "a+b", buffering=0)
    f.seek(1000)                       # lock a byte past the end: the address at the start stays readable
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.seek(0)
        print(f"The app is already running: {f.read().decode() or URL}", flush=True)
        if config.VOICE_TEST and "--open" in sys.argv:
            import webbrowser
            webbrowser.open(URL)
        sys.exit(0)
    f.truncate(0)
    f.write(URL.encode())
    return f                           # held for as long as this process lives


lock = only_copy()
db = DB()
services = Services(lambda: cc.health_changed())
llm = LLM(services.llm_is_broken)
cc = CallCenter(db, llm, services)

OWNER = {"id": "owner", "name": "Owner", "username": "", "role": "admin"}
LEAD_STATUSES = ("new", "calling", "interested", "transferred", "callback", "contacted", "no_answer", "busy", "voicemail", "failed",
                 "not_interested", "won", "lost", "wrong_number", "do_not_call")
LEAD_TEXTS = ("name", "email", "company", "notes", "list", "callback_at")
AGENT_TEXTS = ("name", "voice", "first_message", "instructions", "knowledge", "voicemail")
STYLES = {"tempo": (0.8, 1, 1.3), "breaths": (True, False), "hesitations": ("none", "some", "many"), "room": ("none", "office", "callcentre")}
HEAVY = {"transcript", "metrics", "marks", "trace"}
BRIEF = ", ".join(c["name"] for c in db.q("PRAGMA table_info(calls)") if c["name"] not in HEAVY)      # what a list of calls needs


async def load():
    """The models take half a minute. The page doesn't wait for them, only calls do."""
    what = "The language model and the voice could not be started"
    try:
        await services.start()
        what = "The speech models could not be loaded"
        cc.ears = await asyncio.to_thread(Ears)
        voice = Voice()
        await asyncio.to_thread(voice.load)
    except Exception as e:
        raise RuntimeError(f"{what}: {e}") from e
    gc.collect()
    gc.freeze()                        # what is loaded stays: looking through all of it for garbage stops every call for 0.1 s
    cc.voice = voice
    cc.spawn(voice.run())
    cc.health_changed()
    started = time.monotonic()
    while not cc.ready:                # the language model may take longer still
        if config.VOICE_ENGINE == "drama3" and time.monotonic() - started > 210:
            raise RuntimeError(f"Model startup timed out. See brain.log and voice.log in {config.LOG_DIR}.")
        await asyncio.sleep(0.5)
    cc.health_changed()
    print("The agents are ready.", flush=True)
    await cc.finish_open_calls()


async def close(hurry=False):
    """End the calls, then everything that carried them. run.py does this first, while the sockets are still open."""
    global closing
    closing = closing or asyncio.create_task(_close(hurry))
    await closing


async def _close(hurry):
    app.state.loading.cancel()
    try:
        await cc.stop(hurry)
    finally:
        await services.stop()


closing = None


@contextlib.asynccontextmanager
async def lifespan(app):
    app.state.loading = asyncio.create_task(load())
    cc.start()
    cc.spawn(watch_logins())
    yield
    await close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")

# ---------------------------------------------------------------------------- who is asking
SESSION_S = 14 * 3600                             # a login ends this long after its last page was closed
TRIES = 8
sessions = {}                                     # cookie token -> [user id, when it ends]
sockets = weakref.WeakSet()                       # every open socket of a dashboard
tries = defaultdict(lambda: deque(maxlen=TRIES))  # client ip -> when it last tried to log in
NOBODY = hash_password("nobody")                  # checked for names that don't exist, so guessing names tells nothing


def on_lan(conn):
    return bool(config.LAN_PORT) and (conn.scope.get("server") or ("", 0))[1] == config.LAN_PORT


def whoami(conn):
    """Localhost (typed as such, from this computer) is the owner. The HTTPS port needs a login. Anything else,
    like the public tunnel the phone provider uses, gets nothing."""
    if on_lan(conn):
        login = sessions.get(conn.cookies.get("cc_session", ""))
        user = login and login[1] > time.time() and db.get("users", login[0])
        if not user:
            return None
        login[1] = time.time() + SESSION_S
        return {k: user[k] for k in ("id", "name", "username", "role")}
    host = (conn.headers.get("host") or "").rsplit(":", 1)[0]
    if host in ("localhost", "127.0.0.1") and conn.client and conn.client.host in ("127.0.0.1", "::1"):
        return OWNER
    return None


def same_origin(conn):
    """Other websites open in the same browser must not be able to drive this app."""
    origin = conn.headers.get("origin")
    return not origin or origin.split("://", 1)[-1] == conn.headers.get("host")


@app.middleware("http")
async def gate(request: Request, call_next):
    path = request.url.path
    if path.startswith("/twilio/"):
        return await call_next(request)
    lan, user = on_lan(request), whoami(request)
    if not user and not (lan and (path in ("/", "/api/login") or path.startswith("/static/"))):
        return JSONResponse({"detail": "Log in first" if lan else "forbidden"}, status_code=401 if lan else 403)
    if request.method not in ("GET", "HEAD") and not same_origin(request):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    request.state.user = user
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if path == "/" or path.startswith("/static/") and path.endswith((".js", ".css")):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(RequestValidationError)
async def not_understood(request, error):
    return JSONResponse({"detail": "Something in that request is missing or has the wrong form. Reload the page and try again."}, 400)


@app.exception_handler(Exception)
async def went_wrong(request, error):
    return JSONResponse({"detail": "Something went wrong here. Try again. If it keeps happening, the app's window shows the reason."}, 500)


def admin(request: Request):
    if request.state.user["role"] != "admin":
        raise HTTPException(403, "Only an admin can do that")


def found(row, what="That record"):
    if not row:
        raise HTTPException(404, f"{what} no longer exists")
    return row


def number(value, low, high):
    try:
        return max(low, min(int(value), high))
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, f"Enter a whole number from {low} to {high}") from None


@contextlib.contextmanager
def refusals(status=400):
    """The call centre and the importer say no with a ValueError that is meant for the user."""
    try:
        yield
    except ValueError as e:
        raise HTTPException(status, str(e)) from None


def must_be_ready():
    if not cc.ready:
        if config.VOICE_ENGINE == "drama3" and cc.voice and not cc.voice.natural:
            raise HTTPException(503, "Drama 3 P95 is still starting. Check This machine in Settings.")
        raise HTTPException(503, "The language model is starting again. Try once more in a moment." if cc.ears and cc.voice else
                            "The agents are still getting ready. Try again in about half a minute.")


@app.get("/")
async def index():
    return FileResponse(config.STATIC_DIR / ("try-voices.html" if config.VOICE_TEST else "index.html"))


if config.VOICE_TEST:
    @app.post("/api/stop-voice-test", dependencies=[Depends(admin)])
    async def stop_voice_test(body: dict):
        if cc.live or cc.pending:
            raise HTTPException(409, "End the chat first.")
        app.state.stop_test.set()
        return {"stopping": True}


@app.post("/api/login")
async def login(request: Request, body: dict):
    recent, now = tries[request.client.host], time.time()
    if len(recent) == TRIES and now - recent[0] < 300:
        raise HTTPException(429, "Too many tries. Wait five minutes, then try again.")
    recent.append(now)                 # counted while it is still being checked, or a burst of guesses would all get through
    user = db.one("SELECT * FROM users WHERE username=?", (str(body.get("username", "")).strip(),))
    ok = await asyncio.to_thread(check_password, str(body.get("password", "")), user["pw"] if user else NOBODY)
    if not user or not ok:
        raise HTTPException(401, "Wrong username or password")
    recent.remove(now)
    token = secrets.token_urlsafe(32)
    sessions[token] = [user["id"], now + SESSION_S]
    r = JSONResponse({"ok": True})
    r.set_cookie("cc_session", token, max_age=30 * 86400, httponly=True, secure=True, samesite="strict")
    return r


@app.post("/api/logout")
async def logout(request: Request):
    sessions.pop(request.cookies.get("cc_session", ""), None)
    close_logged_out()
    r = JSONResponse({"ok": True})
    r.delete_cookie("cc_session")
    return r


# ---------------------------------------------------------------------------- sockets
async def enter(ws, admins=True):
    """The user behind a new socket, or None if it was turned away. Close code 4401 tells the page to show the login."""
    user = whoami(ws)
    if not same_origin(ws) or (user and admins and user["role"] != "admin") or (not user and not on_lan(ws)):
        await ws.close()
        return None
    await ws.accept()
    if not user:
        await ws.close(4401)
        return None
    sockets.add(ws)
    return user


async def incoming(ws, patience=None):
    """What the browser sends: sound as bytes, messages as dicts. Ends when the connection does, or after `patience` seconds of nothing."""
    with contextlib.suppress(RuntimeError, TimeoutError):        # RuntimeError: we have closed it ourselves
        while (m := await asyncio.wait_for(ws.receive(), patience))["type"] == "websocket.receive":
            if m.get("bytes"):
                yield m["bytes"]
                continue
            try:
                data = json.loads(m.get("text") or "null")
            except ValueError:
                continue
            if isinstance(data, dict):
                yield data


async def shut(ws, code=1000):
    with contextlib.suppress(Exception):           # it may be gone already
        await ws.close(code)


def close_logged_out():
    for ws in [ws for ws in sockets if not whoami(ws)]:
        cc.spawn(shut(ws, 4401))


async def watch_logins():
    while True:
        await asyncio.sleep(30)
        close_logged_out()


@app.websocket("/ws/events")
async def ws_events(ws: WebSocket):
    user = await enter(ws, admins=False)
    if not user:
        return
    client = Client(ws, user)
    cc.clients.add(client)
    client.send({"type": "hello", "client": client.id})
    cc.desks_changed()
    try:
        async for m in incoming(ws):
            if not isinstance(m, dict):
                continue
            if m.get("type") == "desk":
                if user is OWNER and str(m.get("name") or "").strip():
                    client.desk_name = str(m["name"]).strip()[:40]
                client.available = bool(m.get("available"))
                cc.desks_changed()
            elif m.get("type") == "decline":
                cc.decline(client, m.get("call_id"))
            elif m.get("type") == "ping":
                client.send({"type": "pong"})
    finally:
        cc.clients.discard(client)
        client.task.cancel()
        cc.desks_changed()


@app.websocket("/ws/talk")
async def ws_talk(ws: WebSocket, agent_id: str = "", lead_id: str = "", name: str = ""):
    """Talk to an agent yourself, playing the customer."""
    if not await enter(ws):
        return
    tx = BrowserTransport(ws)
    agent, lead = db.get("agents", agent_id), db.get("leads", lead_id) or {"name": name.strip()[:60] or "Alex"}
    if config.VOICE_TEST:
        lead = {}
    lead = {k: v for k, v in lead.items() if k != "id"}     # a rehearsal must not change the lead's record
    try:
        must_be_ready()
        if config.VOICE_TEST and not cc.voice.natural:
            raise HTTPException(503, f"{config.VOICE_LABELS[config.VOICE_ENGINE]} is still starting. Try again in a moment.")
        session = await cc.begin(new_id(), found(agent, "That agent"), lead, tx, "browser")
    except (HTTPException, RuntimeError, ValueError) as e:
        await tx.send_json({"type": "error", "message": getattr(e, "detail", str(e))})
        return await shut(ws)
    await tx.send_json({"type": "started", "call_id": session.call_id})
    try:
        async for m in incoming(ws):
            if isinstance(m, bytes):
                session.feed(tx.decode_in(m))
            elif m.get("type") == "hangup":
                break
    finally:
        tx.closed = True
        await session.stop("caller hung up")
        await shut(ws)


@app.websocket("/ws/listen/{call_id}")
async def ws_listen(ws: WebSocket, call_id: str):
    """Hear a call without anybody on it noticing."""
    user = await enter(ws)
    if not user:
        return
    ear = DeskTransport(ws)
    if call_id in cc.live:
        cc.listen(call_id, user["name"], ear)
    else:
        ear.ended()
    try:
        async for _ in incoming(ws):
            pass
    finally:
        ear.close()
        cc.unlisten(call_id, ear)


GONE_S = 5           # a desk sends sound all the time, muted or not. Without any for this long, its network or computer is gone


@app.websocket("/ws/desk/{call_id}")
async def ws_desk(ws: WebSocket, call_id: str, client: str = "", take: bool = False):
    """A person takes a call: a specialist picks up a handover, or (`take`) a supervisor takes it from the agent. Their
    microphone in, the customer's voice out, both 16 kHz."""
    user = await enter(ws, admins=take)
    if not user:
        return
    me = next((c for c in cc.clients if c.id == client and c.user["id"] == user["id"]), None)
    live = cc.live.get(call_id)
    desk, refused, hung_up = DeskTransport(ws), False, False

    async def join():
        nonlocal refused
        if me and live and await (cc.take_over if take else cc.accept)(me, call_id, desk):
            desk.send_json({"type": "connected"})
        else:
            refused = True
            desk.send_json({"type": "gone", "reason": "Somebody else has this call, or it is over"})
            desk.close()

    joining = cc.spawn(join())
    try:
        async for m in incoming(ws, GONE_S):       # nobody tells us about a dead network, and the customer is alone until we know
            if isinstance(m, bytes):
                if live:
                    live.session.feed_rep(BrowserTransport.decode_in(m))
            elif m.get("type") == "back" and joining.done():
                if await cc.give_back(me, call_id):
                    desk.send_json({"type": "returned"})
                    desk.close()
            elif m.get("type") == "hangup":
                hung_up = True
                break
    finally:
        desk.close()
        if not refused:
            await cc.desk_left(me, call_id, hung_up)


# ---------------------------------------------------------------------------- phone calls (Twilio)
@app.websocket("/twilio/stream")
async def ws_twilio(ws: WebSocket):
    await ws.accept()
    tx, session = TwilioTransport(ws, provider()), None
    try:
        async for m in incoming(ws):
            if m["event"] == "media" and session:
                if session.ended:                  # our request to hang up may have failed; closing the stream ends the call too
                    break
                session.feed(tx.decode_in(m["media"]["payload"]))
            elif m["event"] == "start" and not session:
                tx.stream_sid, tx.ref = m["start"]["streamSid"], m["start"]["callSid"]
                call_id = m["start"]["customParameters"]["call_id"]
                info = cc.answered(call_id)
                if not info:                       # not a call we placed
                    break
                session = await cc.begin(call_id, info["agent"], info["lead"], tx, "phone", info["campaign_id"])
            elif m["event"] == "stop":
                break
    except (KeyError, TypeError, ValueError, RuntimeError):
        pass
    finally:
        tx.closed = True
        if session:
            await session.stop("caller hung up")
        await shut(ws)


async def from_twilio(request, call_id):
    """The form Twilio sent, if it really was Twilio."""
    form = {k: str(v) for k, v in (await request.form()).items()}
    url = f"{config.PUBLIC_URL}{request.url.path}?call_id={call_id}"
    if not TwilioProvider.signature_ok(url, form, request.headers.get("x-twilio-signature")):
        raise HTTPException(403)
    return form


@app.post("/twilio/status")
async def twilio_status(request: Request, call_id: str = ""):
    cc.not_answered(call_id, TwilioProvider.result(await from_twilio(request, call_id)))     # does nothing if the call was answered
    return Response(status_code=204)


@app.post("/twilio/dialed")
async def twilio_dialed(request: Request, call_id: str = ""):
    """How the handover to the backup phone ended. The answer tells Twilio what the customer hears next."""
    ok = (await from_twilio(request, call_id)).get("DialCallStatus") in ("completed", "answered")
    cc.phone_transfer_ended(call_id, ok)
    return Response(TwilioProvider.after_transfer(ok), media_type="text/xml")


@app.get("/twilio/ping")
async def twilio_ping():
    """How we find out whether the public address still leads to this app."""
    return Response(telephony.PING, media_type="text/plain")


# ---------------------------------------------------------------------------- overview
def lan_ips():
    try:
        ips = {i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:                    # no network at all
        return []
    return sorted(i for i in ips if ipaddress.ip_address(i).is_private and not i.startswith("127."))


def lan_urls():
    return [f"https://{ip}:{config.LAN_PORT}" for ip in lan_ips()] if config.LAN_PORT else []


def show_lead(l):
    return {**l, "phone_text": phones.text(l["phone"]), "local_time": phones.local_time(l["tz"])}


async def due_callbacks():
    return [show_lead(l) for l in await db.read("""
        SELECT * FROM leads WHERE (callback_ts IS NOT NULL OR status='callback') AND status NOT IN ('won','lost','not_interested','wrong_number',
        'do_not_call') ORDER BY callback_ts NULLS LAST, updated DESC LIMIT 200""")]


@app.get("/api/state")
async def state(request: Request):
    user, s, p = request.state.user, db.settings(), provider()
    if user["role"] == "admin":
        urls, camp = await asyncio.gather(asyncio.to_thread(lan_urls), asyncio.to_thread(cc.current_campaign))
        out = {"agents": db.q("SELECT * FROM agents ORDER BY created"),
               "voices": [{"id": k, **{f: v.get(f) for f in ("gender", "accent", "description", "order")}} for k, v in pack.about().items()],
               "settings": s, "lead_statuses": LEAD_STATUSES, "knowledge_max": KNOWLEDGE_MAX,
               "phone": {"provider": p.label, "configured": p.configured(), "hint": p.setup_hint, "can_transfer": p.can_transfer,
                         "open_now": cc.open_now()},
               "lan": {"port": config.LAN_PORT, "urls": urls},
               "campaign": camp, "today": cc.today(),
               "live": [l.snapshot(True) for l in cc.live.values()], "dialing": cc.dialing()}
    else:
        mine = await db.read(f"SELECT {BRIEF} FROM calls WHERE transferred_to=? AND transfer_status='bridged' ORDER BY started DESC LIMIT 30",
                             (user["name"],))
        out = {"my_calls": [brief(c) for c in mine], "callbacks": await due_callbacks(), "live": cc.call_of(user)}
    # Last, and without waiting for anything: the page goes on from here with the events that follow.
    return JSONResponse({**out, "me": user, "ready": cc.ready, "max_calls": config.MAX_CALLS, "company": s["company_name"],
                         "desks": cc.desks(), "ringing": cc.ringing(user), "health": cc.health()})


@app.get("/api/health")
async def health():
    return cc.health()


@app.get("/api/stats", dependencies=[Depends(admin)])
async def stats(days: int = 30, agent: str = "", campaign: str = "", practice: bool = False):
    return JSONResponse(await asyncio.to_thread(db.stats, max(1, min(days, 90)), agent, campaign, practice))


# ---------------------------------------------------------------------------- live call controls
@app.get("/api/live/{call_id}", dependencies=[Depends(admin)])
async def live_call(call_id: str):
    return JSONResponse(found(cc.live.get(call_id), "That call").snapshot(True))


@app.post("/api/live/{call_id}/{action}", dependencies=[Depends(admin)])
async def live_action(request: Request, call_id: str, action: str, body: dict | None = None):
    if not (call_id in cc.live or action == "hangup" and call_id in cc.pending):
        raise HTTPException(404, "That call is already over")
    who, text = request.state.user["name"], str((body or {}).get("text") or "").strip()[:400]
    if action in ("note", "say") and not text:
        raise HTTPException(400, "Write something first")
    with refusals(409):
        if action == "hangup":
            await cc.hang_up(call_id, who)
        elif action == "transfer":
            await cc.transfer(call_id, (body or {}).get("to"))
        elif action == "cancel":
            await cc.cancel_ring(call_id, who)
        elif action == "note":
            cc.note(call_id, text, who)
        elif action == "say":
            await cc.say(call_id, text, who)
        else:
            raise HTTPException(404)
    return {"ok": True}


# ---------------------------------------------------------------------------- settings, users
@app.put("/api/settings", dependencies=[Depends(admin)])
async def put_settings(body: dict):
    limits = {"interest_threshold": (1, 100), "transfer_ring_s": (10, 120), "max_call_min": (1, 60), "max_per_day": (1, 10)}
    out = {}
    if "country" in body:
        out["country"] = str(body["country"]).strip().upper()
        if out["country"] not in SUPPORTED_REGIONS:
            raise HTTPException(400, "Enter the country as its two letters, like US")
    for k, v in body.items():
        if k in limits:
            v = number(v, *limits[k])
        elif k in ("record_calls", "disclose_ai", "hours_enabled", "hours_local"):
            v = bool(v)
        elif k in ("hours_start", "hours_end"):
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(v)):
                raise HTTPException(400, "Enter calling hours as HH:MM")
        elif k == "hours_days":
            v = [d for d in range(7) if d in v] if isinstance(v, list) else []
            if not v:
                raise HTTPException(400, "Pick at least one day for calls")
        elif k == "transfer_phone":
            v = str(v or "").strip()
            if v and not (v := phones.normalize(v, out.get("country") or db.settings()["country"])):
                raise HTTPException(400, "That transfer number isn't a valid phone number")
        elif k in ("rules", "company_name"):
            v = str(v)[:6000]
        else:
            continue
        out[k] = v
    db.save_settings(out)
    cc.campaign_changed()              # calling hours may have opened or closed
    return db.settings()


@app.get("/api/users", dependencies=[Depends(admin)])
async def list_users():
    return db.q("SELECT id, name, username, role, created FROM users ORDER BY created")


@app.post("/api/users", dependencies=[Depends(admin)])
async def add_user(body: dict):
    name, username, pw = str(body.get("name") or "").strip()[:40], str(body.get("username") or "").strip(), str(body.get("password") or "")
    if not name or not username or len(username) > 40:
        raise HTTPException(400, "Enter a name, and a username of up to 40 characters")
    if len(pw) < 8:
        raise HTTPException(400, "The password needs at least 8 characters")
    hashed = await asyncio.to_thread(hash_password, pw)
    if db.one("SELECT 1 y FROM users WHERE username=? OR name=?", (username, name)):
        raise HTTPException(400, "That name or username is already taken")
    db.insert("users", {"name": name, "username": username, "pw": hashed, "role": "admin" if body.get("role") == "admin" else "retention"})
    return {"ok": True}


@app.delete("/api/users/{uid}", dependencies=[Depends(admin)])
async def delete_user(uid: str):
    db.delete("users", uid)
    close_logged_out()
    return {"ok": True}


# ---------------------------------------------------------------------------- agents
def agent_fields(body, old=None):
    f = {k: str(body[k] or "") for k in AGENT_TEXTS if k in body}
    if "name" in f and not f["name"].strip():
        raise HTTPException(400, "Give the agent a name")
    if "voice" in f and f["voice"] not in pack.about():
        raise HTTPException(400, "Pick a voice")
    if len(f.get("knowledge", "")) > KNOWLEDGE_MAX:
        raise HTTPException(400, f"Product facts can be up to {KNOWLEDGE_MAX} characters. Shorten them so the agent stays fast.")
    if "speed" in body:
        f["speed"] = number(round(float(body["speed"] or 1) * 100), 80, 130) / 100
    if isinstance(style := body.get("style"), dict):
        f["style"] = {**(old or {}).get("style", {}), **{k: style[k] for k, allowed in STYLES.items() if style.get(k) in allowed}}
        if "murmurs" in style:
            f["style"]["murmurs"] = max(0.0, min(float(style["murmurs"]), 1.0))
    return f


@app.post("/api/agents", dependencies=[Depends(admin)])
async def create_agent(body: dict):
    return db.insert("agents", agent_fields({"name": "", "voice": "", **body}))


@app.put("/api/agents/{agent_id}", dependencies=[Depends(admin)])
async def update_agent(agent_id: str, body: dict):
    return db.update("agents", agent_id, agent_fields(body, found(db.get("agents", agent_id), "That agent")))


@app.delete("/api/agents/{agent_id}", dependencies=[Depends(admin)])
async def delete_agent(agent_id: str):
    db.delete("agents", agent_id)
    return {"ok": True}


@app.post("/api/voice-preview", dependencies=[Depends(admin)])
async def voice_preview(body: dict):
    from .voice import preview
    if not cc.voice:
        raise HTTPException(503, "The voices are still loading. Try again in a moment.")
    fields = agent_fields({k: body[k] for k in ("voice", "speed", "style") if k in body}) | {"name": str(body.get("name") or "")[:60]}
    kind, text = body.get("kind") or "line", str(body.get("text") or "")
    if kind == "opening":
        # Audition the draft with the same example customer as the agent editor.
        settings = db.settings()
        draft = {"name": fields["name"] or fields.get("voice") or "the agent",
                 "first_message": str(body.get("first_message") or "").strip()[:400]}
        text = greeting_text(draft, {"name": "Maria Lopez", "company": "Lopez Bakery"},
                             settings, settings["disclose_ai"])
    try:
        wav, marks = await preview.render(cc.voice, fields, kind, text[:400])
    except PreviewUnavailable as error:
        raise HTTPException(503, str(error)) from error
    return Response(wav, media_type="audio/wav", headers={"X-Marks": json.dumps(marks)})


async def read_upload(file, limit_mb=20):
    data = await file.read(limit_mb * 1024 * 1024 + 1)
    if len(data) > limit_mb * 1024 * 1024:
        raise HTTPException(400, f"That file is over {limit_mb} MB. Split it and upload the parts.")
    return data


@app.post("/api/extract-text", dependencies=[Depends(admin)])
async def extract_text(file: UploadFile):
    data = await read_upload(file)
    with refusals():
        return {"text": await asyncio.to_thread(importer.extract_text, file.filename or "", data)}


# ---------------------------------------------------------------------------- leads
def like(text):
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def like_phone(q):
    """People write numbers with spaces, brackets and leading zeros; they are stored without."""
    digits = re.sub(r"[\s().-]", "", q).lstrip("0")
    return like(digits if re.fullmatch(r"\+?\d+", digits) else q)


def search(q, *columns):
    """SQL for "one of these columns contains it", and what goes into the question marks."""
    if not (q := q.strip()):
        return "1=1", []
    return ("(" + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in columns) + ")", [like_phone(q) if c == "phone" else like(q) for c in columns])


def lead_filter(q="", status="", list_=""):
    where, args = search(q, "name", "phone", "email", "company", "notes")
    where = [where]
    if status == "hot":
        where.append("status IN ('interested','transferred')")
    elif status:
        where.append("status=?")
        args.append(status)
    if list_:
        where.append("list=?")
        args.append(list_)
    return " AND ".join(where), args


async def walk(where, args, columns):
    """Many leads, 500 at a time, so that the calls in progress never have to wait for a long list."""
    last = 0
    while rows := await db.read(f"SELECT rowid AS n, {columns} FROM leads WHERE {where} AND rowid>? ORDER BY rowid LIMIT 500", (*args, last)):
        yield rows
        last = rows[-1]["n"]


@app.get("/api/leads", dependencies=[Depends(admin)])
async def get_leads(q: str = "", status: str = "", list: str = "", page: int = 1, size: int = 50, sort: str = ""):
    where, args = lead_filter(q, status, list)
    size, key = max(1, min(size, 200)), sort.lstrip("-")
    order = "COALESCE(last_call_at, 0) DESC, created DESC"
    if key in ("name", "company", "list", "status", "score", "attempts", "last_call_at", "callback_ts", "created"):
        order = f"{key}{' COLLATE NOCASE' if key in ('name', 'company', 'list') else ''} {'DESC' if sort[0] == '-' else ''} NULLS LAST"
    total, rows, lists, statuses = await asyncio.gather(
        db.read(f"SELECT COUNT(*) n FROM leads WHERE {where}", args),
        db.read(f"SELECT * FROM leads WHERE {where} ORDER BY {order}, rowid LIMIT ? OFFSET ?", (*args, size, (max(1, page) - 1) * size)),
        db.read("SELECT list AS name, COUNT(*) n, MAX(practice) practice FROM leads GROUP BY list ORDER BY MAX(created) DESC"),
        db.read("SELECT status, COUNT(*) n FROM leads GROUP BY status"))
    return JSONResponse({"total": total[0]["n"], "rows": [show_lead(l) for l in rows], "lists": lists,
                         "statuses": {r["status"]: r["n"] for r in statuses}})


def real_list(name, default):
    """Only practice leads belong on the practice list."""
    name = str(name or "").strip()[:60] or default
    return "Practice (uploaded)" if name == "Practice" else name


def phone_of(body):
    phone = phones.normalize(body.get("phone"), db.settings()["country"])
    if not phone:
        raise HTTPException(400, "Enter a phone number with its country code, like +1 555 123 4567")
    return phone


@app.post("/api/leads", dependencies=[Depends(admin)])
async def create_lead(body: dict):
    phone = phone_of(body)
    row = {k: str(body.get(k) or "").strip() for k in ("name", "email", "company", "notes")} | {"phone": phone}
    row["name"] = row["name"][:120] or phones.text(phone)
    r = await asyncio.to_thread(db.add_leads, [row], real_list(body.get("list"), "Added by hand"))
    if not r["added"]:
        raise HTTPException(400, "A lead with that phone number already exists")
    cc.broadcast({"type": "leads"})
    return r


@app.post("/api/leads/import", dependencies=[Depends(admin)])
async def import_leads(file: UploadFile, list_name: str = "", preview: bool = False):
    data = await read_upload(file)
    with refusals():
        leads, problems, columns = await asyncio.to_thread(importer.load, file.filename or "leads.csv", data, db.settings()["country"])
    if preview:
        new = await asyncio.to_thread(db.fresh, leads)
        return JSONResponse({"found": len(leads), "new": len(new), "sample": leads[:5], "columns": columns, "problems": problems[:50],
                             "problem_count": len(problems), "dnc": sum("dnc" in l for l in leads)})
    if not leads:
        raise HTTPException(400, problems[0] if problems else "There is nobody in that file")
    name = real_list(list_name, re.sub(r"\.\w+$", "", file.filename or "")[:60] or "Import")
    if never := [l["phone"] for l in leads if "dnc" in l]:
        await asyncio.to_thread(db.add_dnc, never, "Marked in an imported list")
    r = await asyncio.to_thread(db.add_leads, leads, name)
    cc.broadcast({"type": "leads"})
    return r | {"problem_count": len(problems), "list": name}


@app.post("/api/leads/practice", dependencies=[Depends(admin)])
async def practice_leads(body: dict):
    r = await asyncio.to_thread(db.add_leads, make_leads(number(body.get("count", 20), 1, 200)), "Practice")
    cc.broadcast({"type": "leads"})
    return r


@app.delete("/api/practice", dependencies=[Depends(admin)])
async def clear_practice():
    camp = cc.running_campaign()
    if camp and camp["line"] == "practice" or any(l.rec["channel"] == "practice" for l in cc.live.values()) \
            or any(p["line"] == "practice" for p in cc.pending.values()):
        raise HTTPException(409, "Practice calls are still running. Stop the campaign first.")

    def work():
        n, m = db.x("DELETE FROM calls WHERE channel='practice'"), db.x("DELETE FROM leads WHERE practice=1")
        db.x("DELETE FROM campaign_leads WHERE campaign_id IN (SELECT id FROM campaigns WHERE line='practice')")
        db.x("DELETE FROM campaigns WHERE line='practice'")
        return {"calls": n, "leads": m}
    r = await asyncio.to_thread(work)
    cc.campaign_changed()
    cc.broadcast({"type": "leads"})
    return r


@app.post("/api/leads/bulk", dependencies=[Depends(admin)])
async def bulk_leads(body: dict):
    """One change to many leads. Whoever is on the phone right now is left out, except for "do not call": that always counts."""
    action, status, changed = body.get("action"), body.get("status"), 0
    if action not in ("status", "delete", "list") or action == "status" and status not in LEAD_STATUSES:
        raise HTTPException(400, "Pick what to change")
    if (f := body.get("filter")) is not None:
        where, args = lead_filter(*(str(f.get(k) or "") for k in ("q", "status", "list")))
        ids = [l["id"] async for rows in walk(where, args, "id") for l in rows]      # all of them first: the change may alter who matches
    else:
        ids = body.get("ids") or []
    who, to = "id IN (SELECT value FROM json_each(?)) AND id NOT IN (SELECT value FROM json_each(?))", real_list(body.get("list"), "Moved")

    def change(*part):
        if action == "delete":
            return db.x(f"DELETE FROM leads WHERE {who}", part)
        if action == "list":
            return db.x(f"UPDATE leads SET list=?, updated=? WHERE {who} AND practice=0", (to, time.time(), *part))
        if status == "calling":                    # that one is ours to set
            return 0
        n = db.x(f"UPDATE leads SET status=?, updated=? WHERE {who}", (status, time.time(), *part))
        if status == "do_not_call":
            db.add_dnc([l["phone"] for l in db.q(f"SELECT phone FROM leads WHERE {who} AND practice=0", part)], "Set by hand")
        return n
    for i in range(0, len(ids), 200):
        skip = () if status == "do_not_call" else on_the_phone()
        changed += await asyncio.to_thread(change, json.dumps(ids[i:i + 200]), json.dumps([*skip]))
    cc.broadcast({"type": "leads"})
    return {"changed": changed}


def on_the_phone():
    """Leads whose phone is ringing, who are talking to us, or whose call is still being written up."""
    calls = [*(l.rec for l in cc.live.values()), *cc.wrapping.values()]
    return {c["lead_id"] for c in calls} | {p["lead"]["id"] for p in cc.pending.values()}


@app.get("/api/leads/export", dependencies=[Depends(admin)])
async def export_leads(q: str = "", status: str = "", list: str = ""):
    columns = ["name", "phone", "email", "company", "list", "status", "score", "attempts", "callback_at", "last_summary", "notes"]

    def text(rows):
        out = io.StringIO()
        csv.writer(out).writerows(rows)
        return out.getvalue()

    def cell(name, value):
        """Excel would run a text that starts with = + - @ as a formula, and shorten a phone number without spaces to 9.9E+11."""
        value = "" if value is None else phones.text(value) if name == "phone" else str(value)
        return "'" + value if name != "phone" and value.startswith(("=", "+", "-", "@")) else value

    async def pieces():
        yield "\ufeff" + text([columns])
        async for rows in walk(*lead_filter(q, status, list), ", ".join(columns)):
            yield text([cell(c, r[c]) for c in columns] for r in rows)
    return StreamingResponse(pieces(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=leads.csv"})


@app.get("/api/leads/{lead_id}", dependencies=[Depends(admin)])
async def get_lead(lead_id: str):
    lead = found(db.get("leads", lead_id), "That lead")
    calls = await db.read(f"SELECT {BRIEF} FROM calls WHERE lead_id=? ORDER BY started DESC LIMIT 50", (lead_id,))
    return {**show_lead(lead), "calls": [brief(c) for c in calls], "blocked": db.is_dnc(lead["phone"])}


@app.put("/api/leads/{lead_id}", dependencies=[Depends(admin)])
async def update_lead(lead_id: str, body: dict):
    lead = found(db.get("leads", lead_id), "That lead")
    f = {k: str(body[k] or "").strip() for k in LEAD_TEXTS if k in body}
    if "phone" in body and not lead["practice"]:
        f["phone"] = phone_of(body)
    if "list" in f:
        f["list"] = lead["list"] if lead["practice"] else real_list(f["list"], lead["list"])
    if "callback_ts" in body:
        f["callback_ts"] = moment(body["callback_ts"])
    if (status := body.get("status")) in LEAD_STATUSES and status != "calling":      # that one is ours, and a card opened during a call has it
        f["status"] = status
    lead = db.update("leads", lead_id, f)
    if f.get("status") == "do_not_call" and not lead["practice"]:
        await asyncio.to_thread(db.add_dnc, lead["phone"], "Set by hand")
    cc.broadcast({"type": "leads"})
    return show_lead(lead)


def moment(value):
    """A point in time from the page, or None."""
    return None if value in (None, "") else number(value, 0, 2 ** 40)


@app.delete("/api/leads/{lead_id}", dependencies=[Depends(admin)])
async def delete_lead(lead_id: str):
    db.delete("leads", lead_id)
    cc.broadcast({"type": "leads"})
    return {"ok": True}


@app.get("/api/callbacks", dependencies=[Depends(admin)])
async def callbacks():
    return await due_callbacks()


# ---------------------------------------------------------------------------- do not call
@app.get("/api/dnc", dependencies=[Depends(admin)])
async def get_dnc(q: str = ""):
    where, args = search(q, "phone", "reason")
    total, rows = await asyncio.gather(db.read(f"SELECT COUNT(*) n FROM dnc WHERE {where}", args),
                                       db.read(f"SELECT * FROM dnc WHERE {where} ORDER BY added DESC LIMIT 500", args))
    return {"total": total[0]["n"], "rows": [{**r, "phone_text": phones.text(r["phone"])} for r in rows]}


def numbers_in(text, country):
    """The phone numbers in what somebody pasted: list entries like "1. +995 555 12 34 56", rows from Excel, two numbers in one line.
    And what can't be read, because a request that is lost here means that somebody is called again."""
    good, unclear = [], []
    for line in filter(str.strip, text.splitlines()):
        cells = re.split(r"[,;\t|]", re.sub(r"^\s*\d{1,4}[.)]\s", "", line))
        cells = [c for cell in cells for c in re.split(r"(?=\+)", cell) if re.search(r"\d", c)]
        if any("+" in c for c in cells):           # then those are the numbers, and the rest are dates, ids and the like
            cells = [c for c in cells if "+" in c]
        read = {c.strip(): phones.normalize(c, country) for c in cells}
        good += filter(None, read.values())
        if not any(read.values()):
            unclear.append(line.strip())
        else:
            unclear += [c for c, n in read.items() if not n and "+" in c]
    return good, unclear


@app.post("/api/dnc", dependencies=[Depends(admin)])
async def add_dnc(body: dict):
    good, unclear = await asyncio.to_thread(numbers_in, str(body.get("phones") or ""), db.settings()["country"])
    if not good and not unclear:
        raise HTTPException(400, "Enter at least one phone number")
    added = await asyncio.to_thread(db.add_dnc, good, "Added by hand")
    cc.broadcast({"type": "leads"})
    return {"added": added, "not_understood": unclear}


@app.delete("/api/dnc/{phone}", dependencies=[Depends(admin)])
async def remove_dnc(phone: str):
    db.remove_dnc(phone)
    cc.broadcast({"type": "leads"})
    return {"ok": True}


# ---------------------------------------------------------------------------- calls
@app.get("/api/calls", dependencies=[Depends(admin)])
async def get_calls(q: str = "", view: str = "", agent: str = "", campaign: str = "", page: int = 1, size: int = 40):
    where, args = search(q, "lead_name", "phone", "summary", "transcript")
    where = ["ended IS NOT NULL", where]
    views = {"interesting": "hot=1", "transferred": "transfer_status IN ('bridged','phone')", "missed": "transfer_status='missed'"}
    if view in views:
        where.append(views[view])
    for column, value in (("outcome", "" if view in views else view), ("agent_id", agent), ("campaign_id", campaign)):
        if value:
            where.append(f"{column}=?")
            args.append(value)
    w, size = " AND ".join(where), max(1, min(size, 200))
    total, rows = await asyncio.gather(
        db.read(f"SELECT COUNT(*) n FROM calls WHERE {w}", args),
        db.read(f"SELECT {BRIEF} FROM calls WHERE {w} ORDER BY started DESC LIMIT ? OFFSET ?", (*args, size, (max(1, page) - 1) * size)))
    return JSONResponse({"total": total[0]["n"], "rows": [brief(c) for c in rows]})


def visible_call(request, call_id):
    c = found(db.get("calls", call_id), "That call")
    u = request.state.user
    if u["role"] != "admin" and c["transferred_to"] != u["name"]:
        raise HTTPException(403, "That call isn't yours")
    return c


@app.get("/api/calls/{call_id}")
async def get_call(request: Request, call_id: str):
    c = visible_call(request, call_id)
    return JSONResponse({**brief(c), **{k: c[k] for k in HEAVY}})


@app.get("/api/calls/{call_id}/recording")
async def get_recording(request: Request, call_id: str):
    c = visible_call(request, call_id)
    path = config.RECORDINGS_DIR / f"{c['id']}.mp3"
    if not c["recording"] or not path.exists():
        raise HTTPException(404, "This call has no recording")
    return FileResponse(path, media_type="audio/mpeg")


@app.post("/api/calls/{call_id}/disposition")
async def disposition(request: Request, call_id: str, body: dict):
    """How it ended, in the specialist's own words. This is the final word on the lead."""
    c, d = visible_call(request, call_id), body.get("disposition")
    if d not in ("won", "follow_up", "lost"):
        raise HTTPException(400, "Pick a result")
    db.update("calls", call_id, {"disposition": d, "disposition_note": str(body.get("note") or "")[:2000]})
    if lead := db.get("leads", c["lead_id"]):
        f = {"status": {"won": "won", "lost": "lost", "follow_up": "callback"}[d]}
        if d != "follow_up" or body.get("callback_ts"):
            f.update(callback_ts=moment(body.get("callback_ts")) if d == "follow_up" else None, callback_at="")
        db.update("leads", lead["id"], f)
    cc.broadcast({"type": "call_summary", "call_id": call_id, "call": brief(db.get("calls", call_id))})
    return {"ok": True}


# ---------------------------------------------------------------------------- dialing and campaigns
def provider_connected():
    if not provider().configured():
        raise HTTPException(400, "No phone line is connected yet, so real numbers can't be called. Settings, Phone line, says what is missing.")


@app.post("/api/dial", dependencies=[Depends(admin)])
async def api_dial(body: dict):
    lead = found(db.get("leads", body.get("lead_id")), "That lead")
    agent = found(db.get("agents", body.get("agent_id")), "That agent")
    line = "practice" if lead["practice"] else "phone"
    if line == "phone":
        provider_connected()
        if not body.get("force") and not cc.open_now(lead):
            there = phones.local_time(lead["tz"]) if db.settings()["hours_local"] else ""
            raise HTTPException(409, f"It is {there} where {lead['name']} lives, outside your calling hours." if there else
                                f"It is {time.strftime('%H:%M')}, outside your calling hours.")
    must_be_ready()
    with refusals():
        return {"call_id": await cc.dial(lead, agent, line)}


@app.get("/api/campaigns", dependencies=[Depends(admin)])
async def campaigns():
    return await asyncio.to_thread(lambda: [cc.campaign_stats(c) for c in db.q("SELECT * FROM campaigns ORDER BY created DESC LIMIT 50")])


async def audience(body):
    """Who a new campaign would call: (line, [(lead id, status)], how many are left out and why, how many could be called right now)."""
    if body.get("lead_ids") is not None:           # an empty selection means nobody, not everybody
        where, args = "id IN (SELECT value FROM json_each(?))", [json.dumps(body["lead_ids"])]
    else:
        where, args = lead_filter(list_=body.get("list") or "")
        where, args = where + " AND status IN (SELECT value FROM json_each(?))", [*args, json.dumps(body.get("statuses") or ["new"])]
    practice = (await db.read(f"SELECT MIN(practice) p FROM leads WHERE {where}", args))[0]["p"]
    called = await db.read("SELECT phone FROM calls WHERE started>? AND phone<>'' AND channel='phone' AND outcome<>'failed' GROUP BY phone HAVING COUNT(*)>=?",
                           (time.time() - 86400, db.settings()["max_per_day"]))
    called, busy, hours = {c["phone"] for c in called}, on_the_phone(), {}
    leads, skipped, open_now = [], dict.fromkeys(("do_not_call", "no_number", "called_out", "busy"), 0), 0
    async for rows in walk(where + " AND practice=?", (*args, practice), "id, phone, status, practice, tz"):
        blocked = set() if practice else db.blocked([l["phone"] for l in rows])
        for l in rows:
            why = ("no_number" if not l["phone"] or l["status"] in ("wrong_number", "invalid_number") else
                   "do_not_call" if l["status"] in NOT_DIALABLE or l["phone"] in blocked else
                   "busy" if l["id"] in busy else "called_out" if not practice and l["phone"] in called else None)
            if why:
                skipped[why] += 1
                continue
            leads.append((l["id"], l["status"]))
            if l["tz"] not in hours:
                hours[l["tz"]] = bool(practice) or cc.open_now(l)
            open_now += hours[l["tz"]]
    return "practice" if practice else "phone", leads, skipped, open_now


@app.post("/api/campaigns", dependencies=[Depends(admin)])
async def create_campaign(body: dict):
    line, leads, skipped, open_now = await audience(body)
    if body.get("preview"):
        return {"count": len(leads), "skipped": skipped, "line": line, "open_now": open_now}
    agent_ids = [a for a in body.get("agent_ids") or [] if db.get("agents", a)]
    if not agent_ids:
        raise HTTPException(400, "Pick at least one agent")
    if not leads:
        raise HTTPException(400, "No leads to call with that choice")
    row = {"name": str(body.get("name") or body.get("list") or "Campaign")[:60], "agent_ids": agent_ids, "line": line, "status": "paused",
           "concurrency": number(body.get("concurrency") or 5, 1, config.MAX_CALLS),
           "max_attempts": number(body.get("max_attempts") or 2, 1, 6), "retry_min": number(body.get("retry_min") or 60, 1, 1440)}
    async with starting:
        await may_start(line)
        camp = db.insert("campaigns", row)
        await asyncio.to_thread(db.many, "INSERT OR IGNORE INTO campaign_leads(campaign_id,lead_id,pos,status0) VALUES(?,?,?,?)",
                                [(camp["id"], id_, i, status) for i, (id_, status) in enumerate(leads)])
        camp = db.update("campaigns", camp["id"], {"status": "running"})
    cc.campaign_changed()
    return await asyncio.to_thread(cc.campaign_stats, camp)


starting = asyncio.Lock()              # a double click on Start must not call everybody twice


async def may_start(line):
    """Everything a campaign needs before it rings anybody."""
    if cc.running_campaign():
        raise HTTPException(409, "Another campaign is running. Pause it first.")
    if line == "phone":
        provider_connected()
    must_be_ready()
    if problem := await cc.line_problem(line):
        raise HTTPException(409, problem)


@app.post("/api/campaigns/{cid}/{action}", dependencies=[Depends(admin)])
async def campaign_action(cid: str, action: str, body: dict | None = None):
    camp = found(db.get("campaigns", cid), "That campaign")
    if action == "pause" and camp["status"] == "running":
        db.update("campaigns", cid, {"status": "paused"})
    elif action == "resume" and camp["status"] == "paused":
        async with starting:
            await may_start(camp["line"])
            db.update("campaigns", cid, {"status": "running", "problem": ""})
    elif action == "stop" and camp["status"] in ("running", "paused"):
        await cc.stop_campaign(cid)
    elif action == "lines":
        db.update("campaigns", cid, {"concurrency": number((body or {}).get("concurrency"), 1, config.MAX_CALLS)})
    else:
        raise HTTPException(409, "The campaign has already changed. Reload the page.")
    cc.campaign_changed()
    return await asyncio.to_thread(cc.campaign_stats, db.get("campaigns", cid))
