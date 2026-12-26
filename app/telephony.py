"""Phone lines. Everything provider-specific lives in this file.

ADDING YOUR PROVIDER
A provider needs two things:

1. A subclass of PhoneProvider that can place, end and (optionally) transfer a call.
2. A media stream: a WebSocket the provider connects to with the live call audio. Write a transport like
   TwilioTransport that converts the provider's audio format, and a route in server.py like /twilio/stream that
   feeds it. Routes like /twilio/status and /twilio/dialed tell the call centre how a dial or a transfer ended.

Then add it to PROVIDERS at the bottom and set PHONE_PROVIDER in .env. Nothing else in the app has to change:
campaigns, scoring, transcripts and the retention handover all work on top of this interface.
"""
import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import secrets
from xml.sax.saxutils import quoteattr, escape

import httpx
import numpy as np

from . import config
from .resample import StreamResampler


PING = secrets.token_hex(8)            # served at /twilio/ping: whoever gets this answer has reached this very process


class BadNumber(Exception):
    """This number can't be called, now or later. Everything else that goes wrong with a dial may be over in a minute."""


class PhoneProvider:
    id = ""
    label = ""
    setup_hint = ""

    def configured(self) -> bool:
        raise NotImplementedError

    async def check(self) -> str:
        """Why calls would go wrong right now, as a sentence for the user, or "". Asked before a campaign starts and while it runs."""
        return "" if self.configured() else f"{self.label} isn't set up yet. {self.setup_hint}"

    async def dial(self, to_number: str, call_id: str) -> str:
        """Place a call and return the provider's id for it. When it is answered the provider opens the media stream carrying call_id.
        Raises BadNumber if the number is at fault, anything else if we are."""
        raise NotImplementedError

    async def hangup(self, ref: str):
        raise NotImplementedError

    async def transfer(self, ref: str, to_number: str, call_id: str):
        """Move a live call to another phone number. Optional: the browser retention desk works without it."""
        raise NotImplementedError

    @property
    def can_transfer(self):
        return type(self).transfer is not PhoneProvider.transfer


# ---------------------------------------------------------------------------- mu-law
def _ulaw_decode_table():
    u = ~np.arange(256) & 0xFF
    sign, exp, man = u & 0x80, (u >> 4) & 7, u & 0x0F
    mag = (((man << 3) + 0x84) << exp) - 0x84
    return np.where(sign, -mag, mag).astype(np.int16)


_ULAW_DEC = _ulaw_decode_table()


def ulaw_encode(pcm16):
    x = pcm16.astype(np.int32)
    sign = (x < 0).astype(np.int32) << 7
    x = np.minimum(np.abs(x), 32635) + 0x84
    exp = np.clip(np.floor(np.log2(x)).astype(np.int32) - 7, 0, 7)
    man = (x >> (exp + 3)) & 0x0F
    return (~(sign | (exp << 4) | man) & 0xFF).astype(np.uint8)


def ulaw_decode(data: bytes):
    return _ULAW_DEC[np.frombuffer(data, np.uint8)]


# ---------------------------------------------------------------------------- Twilio
# Twilio's error codes for a number that is wrong, blocked or not reachable at all.
BAD_NUMBER = {13223, 13224, 21202, 21211, 21214, 21216, 21217}


class TwilioProvider(PhoneProvider):
    id = "twilio"
    label = "Twilio"
    setup_hint = "Add TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER and PUBLIC_URL to the .env file, then restart."

    def __init__(self):
        self.http = httpx.AsyncClient(timeout=15)      # one for all requests: making one stops every call for 0.2 s

    def configured(self):
        return bool(config.TWILIO_ACCOUNT_SID and config.TWILIO_AUTH_TOKEN and config.TWILIO_FROM_NUMBER and config.PUBLIC_URL)

    async def check(self):
        """People who pick up hear us through our public address, so we look at it from outside, the way Twilio does."""
        if problem := await super().check():
            return problem
        try:
            if (await self.http.get(config.PUBLIC_URL + "/twilio/ping", timeout=8)).text == PING:
                return ""
            fault = "doesn't lead to this app"
        except (httpx.HTTPError, httpx.InvalidURL):
            fault = "can't be reached"
        return (f"The public address {config.PUBLIC_URL} {fault}, so people who pick up would hear nothing. Start the tunnel again. "
                "If its address has changed, put the new one into PUBLIC_URL in the .env file and restart the app.")

    async def _post(self, path, data):
        try:
            r = await self.http.post(f"https://api.twilio.com/2010-04-01/Accounts/{config.TWILIO_ACCOUNT_SID}/{path}",
                                     auth=(config.TWILIO_ACCOUNT_SID, config.TWILIO_AUTH_TOKEN), data=data)
        except httpx.HTTPError as e:
            raise RuntimeError("Twilio can't be reached. Check this computer's internet connection.") from e
        if r.status_code < 400:
            return r.json()
        if r.status_code == 401:
            raise RuntimeError("Twilio doesn't accept the login. Check TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN in the .env file.")
        try:
            error = r.json()
        except ValueError:
            error = {}
        text = error.get("message") or "Twilio has a problem right now and didn't say which."
        raise BadNumber(text) if error.get("code") in BAD_NUMBER else RuntimeError(text)

    async def dial(self, to_number, call_id):
        ws_url = config.PUBLIC_URL.replace("https://", "wss://").replace("http://", "ws://") + "/twilio/stream"
        twiml = (f"<Response><Connect><Stream url={quoteattr(ws_url)}>"
                 f"<Parameter name=\"call_id\" value={quoteattr(call_id)}/></Stream></Connect></Response>")
        d = await self._post("Calls.json", {
            "To": to_number, "From": config.TWILIO_FROM_NUMBER, "Twiml": twiml, "Timeout": "25",
            "StatusCallback": f"{config.PUBLIC_URL}/twilio/status?call_id={call_id}", "StatusCallbackEvent": "completed"})
        return d["sid"]

    async def hangup(self, ref):
        if ref:
            await self._post(f"Calls/{ref}.json", {"Status": "completed"})

    async def transfer(self, ref, to_number, call_id):
        action = f"{config.PUBLIC_URL}/twilio/dialed?call_id={call_id}"        # asked what comes next, and told whether anybody picked up
        await self._post(f"Calls/{ref}.json", {
            "Twiml": f"<Response><Dial timeout=\"25\" callerId={quoteattr(config.TWILIO_FROM_NUMBER)} action={quoteattr(action)}>"
                     f"{escape(to_number)}</Dial></Response>"})

    @staticmethod
    def after_transfer(answered):
        """What the customer hears once the backup phone has hung up, or when nobody picked it up."""
        sorry = "" if answered else "<Say>I'm sorry, everybody is busy right now. We will call you back. Goodbye.</Say>"
        return f"<Response>{sorry}<Hangup/></Response>"

    @staticmethod
    def result(form):
        """How a dial ended, for CallCenter.not_answered. "completed" is a call somebody picked up; if we never got its sound, it is lost."""
        return {"busy": "busy", "no-answer": "no_answer", "canceled": "no_answer", "completed": "lost"}.get(form.get("CallStatus"), "failed")

    @staticmethod
    def signature_ok(url, form, signature):
        data = url + "".join(k + form[k] for k in sorted(form))
        want = base64.b64encode(hmac.new(config.TWILIO_AUTH_TOKEN.encode(), data.encode(), hashlib.sha1).digest()).decode()
        return hmac.compare_digest(want, signature or "")


class TwilioTransport:
    """Twilio Media Streams: mu-law 8 kHz both ways."""
    rate = 8000

    def __init__(self, ws, provider):
        self.ws, self.provider = ws, provider
        self.stream_sid = self.ref = None
        self.closed = False
        self._up = StreamResampler(8000, 16000)

    def decode_in(self, payload_b64):
        return self._up(ulaw_decode(base64.b64decode(payload_b64)).astype(np.float32) / 32768)

    async def _send(self, msg):
        if not self.closed:
            try:
                await self.ws.send_text(json.dumps(msg))
            except Exception:
                self.closed = True

    async def send_audio(self, pcm):
        await self._send({"event": "media", "streamSid": self.stream_sid,
                          "media": {"payload": base64.b64encode(ulaw_encode(pcm).tobytes()).decode()}})

    async def clear(self):
        await self._send({"event": "clear", "streamSid": self.stream_sid})

    async def on_event(self, data):
        pass

    async def hangup(self):
        """Ask Twilio to end the call, but don't rely on it: closing the stream ends the call too, and nobody is left on a silent line."""
        self.closed = True
        try:
            await asyncio.wait_for(self.provider.hangup(self.ref), 3)
        finally:
            with contextlib.suppress(Exception):       # Twilio was quicker
                await asyncio.wait_for(self.ws.close(), 2)


PROVIDERS = {p.id: p for p in (TwilioProvider(),)}


def provider() -> PhoneProvider:
    return PROVIDERS.get(config.PHONE_PROVIDER) or PROVIDERS["twilio"]
