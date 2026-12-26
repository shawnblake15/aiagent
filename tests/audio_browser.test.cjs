// Offline checks. Run with node --test tests/audio_browser.test.cjs
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");

const source = (path) => readFileSync(join(__dirname, "../app/static/js", path), "utf8");
let Player;
runInNewContext(source("worklets/sound.js"), {
  sampleRate: 48000,
  AudioWorkletProcessor: class { constructor() { this.port = { postMessage() {} }; } },
  registerProcessor(name, cls) { if (name === "player") Player = cls; },
});

// A steady line after twenty seconds. The server sends active speech 200 ms early on purpose.
function buffered(ms, sample, rate = 24000, ahead = 200) {
  const p = new Player({ processorOptions: { rate, ahead } });
  p.arrive(Int16Array.from({ length: ms * p.ms }, (_, i) => sample(i / p.ms)));
  p.playing = true;
  p.lows = Array(80).fill(ms);
  return p;
}

const tone = (t) => 3000 * Math.sin(2 * Math.PI * t / 6);
test("intentional speech lead does not trigger catch-up", () => {
  const p = buffered(210, tone);
  p.steer(2.67);
  assert.equal(p.tape.r, 0);
});

test("catch-up checks for a word starting anywhere in the splice", () => {
  for (const begin of [5, 8, 12, 15]) {
    const p = buffered(360, (t) => t < begin ? 0 : tone(t));
    p.steer(2.67);
    assert.equal(p.tape.r, 0);
  }
});

test("catch-up favors pauses and takes one matching cycle in sustained speech", () => {
  for (const [rate, ahead] of [[16000, 0], [24000, 200]]) {
    const pause = buffered(160 + ahead, () => 0, rate, ahead);
    const voice = buffered(160 + ahead, tone, rate, ahead);
    pause.steer(2.67);
    voice.steer(2.67);
    assert.equal(voice.tape.r, 6 * voice.ms);
    assert.ok(pause.tape.r > voice.tape.r);
    assert.ok(voice.rest >= 100);
    voice.port.onmessage({ data: "clear" });
    voice.fade = 1;
    voice.steer(2.67);
    assert.equal(voice.tape.r, voice.tape.w);
  }
});

test("an unmatched consonant survives normal backlog, extreme backlog remains bounded", () => {
  const noise = (t) => 5000 * Math.sin(t * t * 6);
  const p = buffered(360, noise);
  p.steer(2.67);
  assert.equal(p.tape.r, 0);
  const behind = buffered(800, noise);
  behind.steer(2.67);
  assert.ok(behind.tape.r > 0 && behind.tape.r < 10 * behind.ms);
});

test("concurrent previews share a request, fallback audio is retried, recovered audio is reused", async () => {
  const js = source("floor/sound.js");
  let calls = 0;
  const sound = runInNewContext(js.slice(js.indexOf("const made ="), js.indexOf("async function unpack(")) + "\nsound", {
    S: { settings: {} },
    async api() {
      const id = ++calls;
      return { id, headers: { get: (key) => key === "X-Voice-Fallback" && id === 1 ? "1" : null } };
    },
    unpack: async (answer) => answer.id,
  });
  const listen = () => sound("opening", "Alex", { voice: "Juniper", speed: 1 });
  assert.deepEqual(await Promise.all([listen(), listen()]), [1, 1]);
  assert.equal(await listen(), 2);
  assert.equal(await listen(), 2);
  assert.equal(calls, 2);
});
