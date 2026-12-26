// The part of the sound that runs next to the sound card, where a busy page can't disturb it.
//   "mic"     the microphone, as 16 kHz pieces of 20 ms for the server
//   "player"  pieces of sound that arrive unevenly, turned into even sound with as little delay as the line allows

const loudness = (power) => Math.max(0, Math.min(100, (10 * Math.log10(power + 1e-12) + 55) / 0.43));   // the server's 0..100

// Sound in at one sample rate, out at another. The filter (a windowed sinc) is worked out for the exact fractions, so
// nothing drifts and the seams between pieces can't be heard.
class Tape {
  constructor(from, to) {
    let a = from, b = to;
    while (b) [a, b] = [b, a % b];
    this.up = to / a;                                    // one sample out = down / up samples in
    this.down = from / a;
    const cut = Math.min(1, to / from), half = this.half = Math.ceil(32 / cut), taps = 2 * half;
    this.fir = new Float32Array(this.up * taps);
    const bessel = (x) => { let s = 1, t = 1; for (let k = 1; k < 30; k++) s += t *= (x / 2 / k) ** 2; return s; };
    for (let p = 0; p < this.up; p++) {
      const row = this.fir.subarray(p * taps, (p + 1) * taps);
      let sum = 0;
      for (let k = 0; k < taps; k++) {
        const t = k - half + 1 - p / this.up, x = Math.PI * t * cut * 0.94;
        sum += row[k] = (x ? Math.sin(x) / x : 1) * bessel(7.9 * Math.sqrt(Math.max(0, 1 - (t / half) ** 2)));
      }
      for (let k = 0; k < taps; k++) row[k] /= sum;
    }
    this.ring = new Float32Array(2 ** 17);               // over 5 s
    this.w = this.r = this.phase = 0;                    // samples written, the one we are at, and how far past it
  }

  push(x, scale = 1) {
    const mask = this.ring.length - 1;
    for (let k = 0; k < x.length; k++) this.ring[this.w++ & mask] = x[k] * scale;
    for (let k = 0; k < 512; k++) this.ring[this.w + k & mask] = 0;      // past the end is silence, not what was here before
  }

  get left() { return this.w - this.r - this.half - 1; }

  at(i) {
    const { ring, fir, half } = this, mask = ring.length - 1;
    let y = 0, f = this.phase * 2 * half;
    for (let k = i - half + 1; k <= i + half; k++) y += ring[k & mask] * fir[f++];
    return y;
  }

  step() {                                               // one sample out; returns how many samples in that was
    this.phase += this.down;
    const n = Math.floor(this.phase / this.up);
    this.phase -= n * this.up;
    this.r += n;
    return n;
  }
}

registerProcessor("mic", class extends AudioWorkletProcessor {
  constructor() {
    super();
    this.tape = new Tape(sampleRate, 16000);
    this.frame = new Int16Array(320);
    this.n = this.power = this.count = 0;
    this.gain = 1;
    this.port.onmessage = ({ data }) => Object.assign(this, data);       // {line: port}, {mute: bool}, {over: true}
  }

  process([[x]]) {
    this.tape.push(x || new Float32Array(128));          // unplugged: silence keeps the line in step
    while (this.tape.left > 0) {
      const y = this.tape.at(this.tape.r);
      this.tape.step();
      this.power += y * y;
      this.gain = Math.max(0, Math.min(1, this.gain + (this.mute ? -0.0125 : 0.0125)));      // 5 ms, so muting doesn't click
      this.frame[this.n++] = Math.round(Math.max(-1, Math.min(1, y * this.gain)) * 32767);
      if (this.n === 320) {
        this.line?.postMessage(this.frame.buffer, [this.frame.buffer]);
        this.frame = new Int16Array(320);
        this.n = 0;
      }
      if (++this.count === 800) {
        this.port.postMessage(this.power ? loudness(this.power / 800) : -1);       // also while muted: "you are talking, but muted"
        this.power = this.count = 0;
      }
    }
    return !this.over;
  }
});

// How the player keeps the delay small without a gap: it watches how much sound is in hand when the next piece arrives. Too
// little: it repeats a few milliseconds where the sound looks the same anyway. More than the line needs: it leaves out a few.
const START = 50;                                        // ms in hand before we start
const SPARE = 20;                                        // ms in hand that a steady line keeps
const FADE = 5;                                          // ms for every change from one place in the sound to another
const DRY = FADE + 1000 * 128 / sampleRate + 0.5;        // with less than this, the next change would run out of sound

registerProcessor("player", class extends AudioWorkletProcessor {
  // rate: of the sound that arrives. ahead: ms the server sends early on purpose, so having that much is no delay.
  constructor({ processorOptions: { rate, ahead = 0 } }) {
    super();
    this.tape = new Tape(rate, sampleRate);
    this.ms = rate / 1000;                               // samples per ms
    this.ahead = ahead;
    this.playing = this.fresh = this.ending = this.over = false;       // fresh: something arrived since we last ran dry
    this.cutAt = this.old = null;                        // "clear" was said at this sample; the place we are leaving
    this.fade = this.loud = this.goal = this.volume = this.wish = 1;   // fade: from old to new. loud: sinks while we fill a hole
    this.start = START;
    this.waited = this.rest = this.clock = 0;            // ms: in silence, until the next correction, of this quarter second
    this.least = Infinity;                               // least sound in hand in this quarter second, and in the last 80
    this.lows = [];
    this.power = this.count = 0;
    this.port.onmessage = ({ data }) => {
      if (data instanceof ArrayBuffer) this.arrive(new Int16Array(data));
      else if (data === "clear") this.cutAt = this.tape.w;
      else if (data === "stop") { this.cutAt = this.tape.w; this.ending = true; }
      else if (data === "end") this.ending = true;       // play what is left, then finish
      else if (data.line) data.line.onmessage = this.port.onmessage;   // the socket's own way in, past the page
      else this.wish = data.volume;
    };
  }

  arrive(x) {
    this.tape.push(x, 1 / 32768);
    this.fresh = true;
    if (this.tape.left > 2000 * this.ms) this.cutAt = this.tape.w - (START + this.ahead) * this.ms;       // the computer slept: skip
  }

  go(to, playing) {                                      // fade over to another place in the sound, or to silence
    this.old = this.playing ? this.tape.r : null;
    this.tape.r = to;
    this.playing = playing;
    this.fade = 0;
  }

  // The place before (-1) or after (1) here where the sound looks most like it does here: [how far, how alike].
  alike(way) {
    const { ring, r } = this.tape, mask = ring.length - 1;
    const n = (way > 0 ? FADE : 4) * this.ms, to = (way > 0 ? 10 : 16) * this.ms;
    let best = 3 * this.ms, top = -1, here = 1e-9;
    for (let k = 0; k < n; k++) here += ring[r + k & mask] ** 2;
    if (way > 0 && here < 1e-4 * n) return [best, -1];  // don't cut across a word beginning just after a pause
    for (let lag = best; lag < to; lag++) {
      let dot = 0, there = 1e-9;
      for (let k = 0; k < n; k++) { const b = ring[r + k + way * lag & mask]; dot += ring[r + k & mask] * b; there += b * b; }
      const like = way > 0 ? 2 * dot / (here + there) : dot / Math.sqrt(here * there);   // match level as well as shape before skipping
      if (like > top) { top = like; best = lag; }
    }
    return [best, top];
  }

  quiet(ms) {                                            // check the whole splice, including the far end of the fade
    const { ring, r } = this.tape, mask = ring.length - 1;
    for (let k = 0; k < (ms + FADE) * this.ms; k++) if (Math.abs(ring[r + k & mask]) > 0.008) return false;
    return true;
  }

  move(samples) {
    this.go(this.tape.r + samples, true);
    const ms = samples / this.ms;
    this.least -= ms;
    this.lows = this.lows.map((x) => x - ms);
    if (ms > 0) this.start = Math.max(START, this.start - ms);
  }

  steer(ms) {
    if (this.fade < 1) return;                           // one change at a time
    if (this.cutAt !== null) {
      this.go(Math.max(this.cutAt, this.tape.r), false);
      this.cutAt = null;
      this.goal = 1;
      this.playing = this.tape.left >= START * this.ms;  // what comes next may be here already
      return;
    }
    const left = this.tape.left / this.ms;
    if (!this.playing) {
      if (this.ending && left < DRY) { this.over = true; return; }
      if ((this.waited += ms) > 500) this.start = START; // that was a pause, not a bad line
      if (left < this.start && !this.ending) return;
      this.go(this.tape.r, true);
      this.loud = this.goal = 1;
      this.least = Infinity;
      return;
    }
    if ((this.clock += ms) >= 250) {
      this.lows = [...this.lows.slice(-79), this.least];
      this.least = Infinity;
      this.clock = 0;
    }
    this.least = Math.min(this.least, left);
    if (left < DRY) {
      if (this.ending) return this.go(this.tape.r, false);
      if (!this.loud) {                                  // a real hole: be silent until there is enough again
        this.playing = false;
        this.tape.r = Math.max(this.tape.r, this.tape.w - this.tape.half);
        this.start = Math.min(200, this.start + 20);     // this line is uneven: keep more in hand
        this.waited = 0;
        return;
      }
      if (!this.fresh) this.goal = 0;                    // nothing new since the last time: sink into silence
      this.fresh = false;
      return this.move(-this.alike(-1)[0]);
    }
    if (this.fresh) this.goal = 1;
    if ((this.rest -= ms) > 0) return;
    const extra = Math.min(this.least, ...this.lows.slice(-2)) - this.ahead - SPARE;
    const behind = extra > 60;
    if (!behind && (this.lows.length < 80 || Math.min(this.least, ...this.lows) < this.ahead + SPARE + 10)) return;
    this.rest = behind ? 25 : 200;
    const trim = behind ? 12 : 8;
    if (this.quiet(trim)) return this.move(trim * this.ms);
    // Prefer pauses. In speech, take at most one matching pitch period per 100 ms.
    this.rest = behind ? 100 : 200;
    const [lag, like] = this.alike(1);
    if (like >= 0.9) this.move(lag);
    else if (extra > 400 && like >= 0) this.move(3 * this.ms);   // even sustained noise must eventually catch up
  }

  process(_, [[out]]) {
    const { tape } = this, perMs = sampleRate / 1000;
    this.steer(out.length / perMs);
    for (let k = 0; k < out.length; k++) {
      let y = this.playing ? tape.at(tape.r) : 0;
      if (this.old !== null) y = y * this.fade + tape.at(this.old) * (1 - this.fade);
      else y *= this.fade;
      this.fade = Math.min(1, this.fade + 1 / (FADE * perMs));
      this.loud = this.goal ? Math.min(1, this.loud + 1 / (FADE * perMs)) : Math.max(0, this.loud - 1 / (40 * perMs));
      this.volume += (this.wish - this.volume) / (10 * perMs);
      out[k] = y *= this.loud * this.volume;
      this.power += y * y;
      const r = tape.r, n = tape.step();
      if (!this.playing) tape.r = r;                     // the next sound starts where it is
      if (this.old !== null) this.old = this.fade < 1 ? this.old + n : null;
    }
    if ((this.count += out.length) >= 50 * perMs) {
      this.port.postMessage(loudness(this.power / this.count));
      this.power = this.count = 0;
    }
    if (this.over) this.port.postMessage("over");
    return !this.over;
  }
});
