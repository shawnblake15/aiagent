"""Change the sample rate of a live stream, piece by piece, without clicks at the seams."""
import numpy as np
from scipy.signal import resample_poly


class StreamResampler:
    PAD = 48                   # samples of delay, so the filter always sees both sides

    def __init__(self, src, dst):
        g = np.gcd(src, dst)
        self.up, self.down = dst // g, src // g
        self.tail = np.zeros(2 * self.PAD, np.float32)
        self.left = self.tail[:0]

    def __call__(self, x):
        if self.up == self.down:
            return x
        x = np.concatenate([self.left, x])
        n = len(x) - len(x) % self.down
        x, self.left = x[:n], x[n:]
        if not n:
            return x
        buf = np.concatenate([self.tail, x])
        y = resample_poly(buf, self.up, self.down)
        self.tail = buf[-2 * self.PAD:]
        a = self.PAD * self.up // self.down
        return y[a: a + n * self.up // self.down].astype(np.float32)
