"""Speak faster or slower without changing pitch: overlap 30 ms pieces where they match best."""
import numpy as np

HALF, SEEK = 360, 200          # 15 ms at 24 kHz, and how far to look for a matching piece
FADE = np.sin(np.linspace(0, np.pi / 2, HALF, dtype=np.float32)) ** 2


class Pace:
    def __init__(self, speed):
        self.speed = speed
        self.buf = np.zeros(0, np.float32)
        self.pos = 0.0                 # where in buf the next piece should come from
        self.over = None               # second half of the last piece, waiting to be blended

    def __call__(self, x):
        if abs(self.speed - 1) < 0.02:
            return x
        self.buf = np.concatenate([self.buf, x])
        out = []
        while int(self.pos) + SEEK + 2 * HALF <= len(self.buf):
            p = int(self.pos)
            if self.over is None:
                out.append(self.buf[p:p + HALF])
            else:
                lo = max(0, p - SEEK)
                near = self.buf[lo:p + SEEK + HALF]
                match = np.correlate(near, self.over, "valid")
                size = np.sqrt(np.convolve(near * near, np.ones(HALF, np.float32), "valid") + 1e-6)
                p = lo + int(np.argmax(match / size))
                out.append(self.over * (1 - FADE) + self.buf[p:p + HALF] * FADE)
            self.over = self.buf[p + HALF:p + 2 * HALF]
            self.pos += HALF * self.speed
            drop = max(0, int(self.pos) - SEEK)
            self.buf, self.pos = self.buf[drop:], self.pos - drop
        return np.concatenate(out) if out else self.buf[:0]

    def rest(self):
        """What is left when the sentence is over."""
        if self.over is None:
            return self.buf
        tail = self.buf[int(self.pos):]
        n = min(HALF, len(tail))
        return np.concatenate([self.over[:n] * (1 - FADE[:n]) + tail[:n] * FADE[:n], tail[n:]])
