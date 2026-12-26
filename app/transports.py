"""Browser audio links: someone playing the customer, a person who has a call at their desk, and people listening in."""
import asyncio
import json

import numpy as np

BEHIND = 25                    # pieces of sound (~0.6 s) that may wait for a slow browser before we skip some


class BrowserTransport:
    """The customer side in a browser. Mic: int16 PCM @16 kHz in; agent speech: int16 PCM @24 kHz out."""
    rate = 24000

    def __init__(self, ws):
        self.ws, self.closed = ws, False

    @staticmethod
    def decode_in(data: bytes):
        return np.frombuffer(data[: len(data) // 2 * 2], np.int16).astype(np.float32) / 32768.0

    async def send_audio(self, pcm):
        if not self.closed:
            try:
                await self.ws.send_bytes(pcm.tobytes())
            except Exception:
                self.closed = True

    async def send_json(self, data):
        if not self.closed:
            try:
                await self.ws.send_text(json.dumps(data))
            except Exception:
                self.closed = True

    async def clear(self):
        await self.send_json({"type": "clear"})

    async def on_event(self, data):
        await self.send_json(data)

    async def hangup(self):
        await self.send_json({"type": "hangup"})
        self.closed = True
        try:
            await self.ws.close()
        except Exception:
            pass


class DeskTransport:
    """A person at a browser who hears a call. Everything goes through a queue, so a slow browser can't stall the call."""

    def __init__(self, ws):
        self.ws, self.closed = ws, False
        self.q = asyncio.Queue()
        self.task = asyncio.create_task(self._pump())

    def send_audio(self, pcm):
        """The customer's voice for whoever has the call (int16, 16 kHz)."""
        self._sound(pcm.tobytes())

    def __call__(self, side, x):
        """Both sides for somebody listening in (float32, 16 kHz): one byte that says whose voice it is, then the sound."""
        self._sound(bytes([side]) + (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())

    def _sound(self, data):
        if not self.closed and self.q.qsize() < BEHIND:      # their connection stalls: a short skip beats a growing delay
            self.q.put_nowait(data)

    def send_json(self, data):
        if not self.closed:
            self.q.put_nowait(json.dumps(data))

    def ended(self):
        self.send_json({"type": "ended"})
        self.close()

    def close(self):
        """Send what is waiting, then close the connection."""
        if not self.closed:
            self.closed = True
            self.q.put_nowait(None)

    async def _pump(self):
        try:
            while (data := await self.q.get()) is not None:
                await (self.ws.send_text(data) if isinstance(data, str) else self.ws.send_bytes(data))
            await self.ws.close()
        except Exception:                                    # the browser is gone; whoever reads this socket cleans up
            self.closed = True
