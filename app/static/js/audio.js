// Sound in the browser: the microphone, live calls, short recordings and the desk's bell.
//
//   micReady() -> Promise                       asks for the microphone; fails with a sentence for the user. It stays open for
//                                               a few seconds, so the call that starts after the 3-2-1 has it at once
//   listen(callId, {onEnded(problem?)}) -> {stop(), volume(0..1)}             customer a little to the left, our side to the right
//   takeCall(callId, {take, client, onConnected, onLevel, onEnded, onReturned, onTrouble})
//                                               -> Promise<{hangup(), giveBack(), mute(on), stop()}>     stop() leaves without hanging up
//   talk({agentId, leadId, name}, {onEvent, onLevel, onEnded, onTrouble}) -> Promise<{hangup(), mute(on)}>      you play the customer
//   playUrl(url or Blob, {from, onTime(s), onEnded(problem?)}) -> {stop()}    for short sounds; a long recording belongs in <audio>
//   alarm(on), chime()                          the desk's ringing, and the short sound for somebody who has waited 40 s
//   canRing() -> bool                           false: nobody has clicked on this page yet, so the browser keeps it silent
//
//   onLevel(mine, theirs)    about 20 times a second, 0..100 like `levels`; mine moves while muted too ("you are muted")
//   onEnded(reason)          once, whatever ended the call, with a sentence. Everything is released by then
//   onTrouble(sentence)      something is wrong with the microphone during the call; "" when it is solved

const file = (name) => new URL(`./worklets/${name}`, import.meta.url);
const nothing = () => {};

// ---------------------------------------------------------------- one sound card for everything, asleep when there is nothing to hear
const SECURE = "only works on a secure page. Open this page at localhost on the computer it runs on, or at its https address on any other computer.";
let context, loading, users = 0, nap;

async function wake() {
  if (!isSecureContext) throw new Error("Sound " + SECURE);
  context ??= new AudioContext({ latencyHint: 0.02 });
  loading ??= context.audioWorklet.addModule(file("sound.js")).catch((e) => { loading = null; throw e; });
  users++;
  clearTimeout(nap);
  context.resume();
  try { await loading; } catch { rest(); throw new Error("The sound could not be loaded. Reload the page, then try again."); }
  return context;
}

function rest() {
  if (!--users) nap = setTimeout(() => context.suspend(), 1000);
}

// A browser stays silent until the first click or key. If something wanted to be heard before that, it starts now.
for (const e of ["pointerdown", "keydown"]) addEventListener(e, () => users && context?.resume(), { capture: true, passive: true });
export const canRing = () => navigator.userActivation?.hasBeenActive !== false;

// ---------------------------------------------------------------- the microphone
const WRONG = {
  NotFoundError: "There is no microphone on this computer. Plug in a headset, then try again.",
  NotReadableError: "The microphone is in use by another program or doesn't answer. Close programs like Teams or Zoom, then try again.",
  NotAllowedError: "The microphone is blocked for this page. Click the icon at the left end of the address bar, allow the microphone, then try again.",
};
let spare;                                               // a microphone that is open for the call that is about to start

async function openMic() {
  if (spare?.stream.active) {
    const { stream, timer } = spare;
    clearTimeout(timer);
    spare = null;
    return stream;
  }
  if (!isSecureContext) throw new Error("The microphone " + SECURE);
  try {
    return await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
  } catch (e) {
    if (/dismissed/i.test(e.message)) throw new Error("The browser asked for the microphone and got no answer. Try again and choose Allow.");
    if (/system/i.test(e.message)) throw new Error("This computer keeps the browser from using the microphone. Allow it in the computer's privacy settings, under Microphone, then try again.");
    throw new Error(WRONG[e.name] || "The microphone did not start. Unplug it, plug it in again, then try again.");
  }
}

const release = (stream) => stream.getTracks().forEach((t) => t.stop());

export async function micReady() {
  const stream = await openMic();
  spare = { stream, timer: setTimeout(() => { release(stream); spare = null; }, 6000) };
}

// ---------------------------------------------------------------- a live line
// `pans`: a voice to hear for each, and from where. `stream`: our microphone, if they hear us too.
async function connect(path, { pans = [null], rate = 16000, ahead, stream, onEvent, onLevel = nothing, onTrouble = nothing }) {
  const ctx = await wake(), worker = new Worker(file("socket.js")), url = new URL(path, location.href);
  url.protocol = url.protocol.replace("http", "ws");
  let theirs = 0, source, closed = false;
  const sound = new GainNode(ctx), away = [], ports = [];
  const wire = (node) => {                               // the worklet and the worker talk directly, not through the page
    const { port1, port2 } = new MessageChannel();
    node.port.postMessage({ line: port1 }, [port1]);
    ports.push(port2);
    return port2;
  };
  sound.connect(ctx.destination);
  const players = pans.map((pan) => {
    const node = new AudioWorkletNode(ctx, "player", { numberOfInputs: 0, outputChannelCount: [1], processorOptions: { rate, ahead } });
    (pan === null ? node : node.connect(new StereoPannerNode(ctx, { pan }))).connect(sound);
    away.push(new Promise((over) => (node.port.onmessage = ({ data }) => (data === "over" ? over() : (theirs = data)))));
    return node;
  });
  const mic = stream && new AudioWorkletNode(ctx, "mic", { numberOfOutputs: 0 });
  let dead = 0;                                          // how often nothing at all has come in since the start, not even noise; -1: it works
  if (mic) mic.port.onmessage = ({ data }) => {
    onLevel(Math.max(0, data), theirs);
    if (dead < 0) return;
    if (data >= 0) { if (dead >= 100) onTrouble(""); dead = -1; }
    else if (++dead === 100) onTrouble("Nothing comes from your microphone. Check that it is switched on, and which one this computer uses.");
  };

  function use(input) {                                  // if the headset is unplugged, carry on with the next microphone there is
    const [track] = (stream = input).getAudioTracks();
    dead = 0;
    source?.disconnect();
    source = ctx.createMediaStreamSource(input);
    source.connect(mic);
    track.onmute = () => onTrouble("Your microphone is switched off. Check the switch on your headset.");
    track.onunmute = () => onTrouble("");
    track.onended = async function look() {
      if (closed) return;
      try {
        const next = await openMic();
        if (closed) return release(next);
        use(next);
        onTrouble("");
      } catch {
        onTrouble("Your microphone is gone, so nobody hears you. Plug in a headset.");
        navigator.mediaDevices.addEventListener("devicechange", look, { once: true });
      }
    };
  }
  if (mic) use(stream);

  const to = players.map(wire), from = mic && wire(mic);
  worker.onmessage = ({ data }) => closed || onEvent(data);
  worker.postMessage({ url: url.href, players: to, mic: from }, ports);
  return {
    send: (event) => worker.postMessage(event),
    mute: (on) => mic.port.postMessage({ mute: on }),
    volume: (volume) => players.forEach((p) => p.port.postMessage({ volume })),
    async close(goodbye, gently) {                       // gently: they hung up, so play what is still on its way
      if (closed) return;
      closed = true;
      if (mic) { mic.port.postMessage({ over: true }); source.disconnect(); release(stream); }
      worker.postMessage(goodbye || { type: "bye" });
      players.forEach((p) => p.port.postMessage(gently ? "end" : "stop"));
      await Promise.race([Promise.all(away), new Promise((r) => setTimeout(r, 1000))]);
      sound.disconnect();
      rest();
    },
  };
}

export function listen(callId, { onEnded = nothing } = {}) {
  let line, stopped = false, timer, loud = 1;
  const stop = (gently) => { stopped = true; clearTimeout(timer); line?.close(null, gently); };
  async function open() {
    try {
      line = await connect(`/ws/listen/${encodeURIComponent(callId)}`, {
        pans: [-0.3, 0.3],
        onEvent({ type, code }) {
          if (type === "ended" || code === 4401) { stop(true); onEnded(); }
          else if (type === "closed") { line.close(null, true); timer = setTimeout(open, 1000); }        // the connection dropped: try again
        },
      });
      if (stopped) return line.close();
      line.volume(loud);
    } catch (e) { stopped = true; onEnded(e.message); }
  }
  open();
  return { stop: () => stop(), volume(v) { loud = v; line?.volume(v); } };
}

// A call we speak on. Resolves once the line is up; afterwards onEnded comes exactly once.
const SILENT = "The server doesn't answer. Check that Switchboard is still running, then try again.";
async function speak(path, options, { onLevel, onTrouble, onEnded = nothing, lost }, onEvent) {
  const stream = await openMic();
  let line, over = false;
  const finish = (reason, goodbye, gently, tell = onEnded) => {
    if (over) return;
    over = true;
    line.close(goodbye, gently);
    tell(reason);
  };
  await new Promise(async (up, down) => {
    let open = false;
    const refuse = (reason) => { if (!over) { over = true; line.close(); down(new Error(reason)); } };
    try {
      line = await connect(path, { ...options, stream, onLevel, onTrouble, onEvent(e) {
        if (e.type === options.starts) { open = true; up(); }
        if (e.type === "open") return;
        if (e.type === "error") return open ? finish(e.message) : refuse(e.message);
        if (e.type !== "closed") return onEvent(e, finish);
        const why = e.code === 4401 ? "You have been logged out. Log in again." : "";
        if (open) finish(why || lost, null, true); else refuse(why || SILENT);
      } });
      setTimeout(() => open || refuse(SILENT), 12000);
    } catch (e) { release(stream); down(e); }
  });
  return { finish, send: line.send, mute: line.mute, hangup: () => finish("You hung up", { type: "hangup" }) };
}

export async function takeCall(callId, { take, client = "", onConnected = nothing, onReturned = nothing, ...on } = {}) {
  const line = await speak(`/ws/desk/${encodeURIComponent(callId)}?client=${encodeURIComponent(client)}${take ? "&take=1" : ""}`, { starts: "open" },
    { ...on, lost: "The connection was lost. The agent has the call again." }, (e, finish) => {
      if (e.type === "connected") onConnected();
      if (e.type === "gone" || e.type === "ended") finish(e.reason === "caller hung up" ? "The customer hung up" : /^[A-Z]/.test(e.reason) ? e.reason : "The call is over", null, true);
      if (e.type === "returned") finish("", null, false, onReturned);
    });
  return {
    hangup: line.hangup, mute: line.mute, stop: () => line.finish("You left the call"),
    giveBack() { line.mute(true); line.send({ type: "back" }); },        // from this moment they don't hear you any more
  };
}

export async function talk({ agentId, leadId = "", name = "" }, { onEvent = nothing, ...on } = {}) {
  // The server sends speech up to 0.2 s early, so that much in hand is no delay.
  const line = await speak(`/ws/talk?${new URLSearchParams({ agent_id: agentId, lead_id: leadId, name })}`, { starts: "started", rate: 24000, ahead: 200 },
    { ...on, lost: "The connection was lost, so the call is over" }, (e, finish) => (e.type === "hangup" ? finish("The agent hung up", null, true) : onEvent(e)));
  return { hangup: line.hangup, mute: line.mute };
}

// ---------------------------------------------------------------- short sounds
export function playUrl(source, { from = 0, onTime = nothing, onEnded = nothing } = {}) {
  let stop = () => { stop = null; };
  (async () => {
    const ctx = await wake();
    try {
      const data = source instanceof Blob ? source : await fetch(source).then((r) => (r.ok ? r.blob() : Promise.reject()));
      const buffer = await ctx.decodeAudioData(await data.arrayBuffer());
      if (!stop) return rest();
      const node = new AudioBufferSourceNode(ctx, { buffer }), gain = new GainNode(ctx), began = ctx.currentTime + 0.02 - from;
      node.connect(gain).connect(ctx.destination);
      node.start(began + from, from);
      let heard = from, frame = requestAnimationFrame(function tick() {
        onTime(heard = Math.max(heard, ctx.currentTime - began - (ctx.outputLatency || 0)));       // what is being heard right now
        frame = requestAnimationFrame(tick);
      });
      const finish = () => { cancelAnimationFrame(frame); gain.disconnect(); rest(); };
      node.onended = () => { finish(); if (stop) onEnded(); stop = null; };
      stop = () => {                                     // fades out in 15 ms instead of clicking
        stop = null;
        cancelAnimationFrame(frame);
        gain.gain.setTargetAtTime(0, ctx.currentTime, 0.005);
        node.stop(ctx.currentTime + 0.03);
      };
    } catch { rest(); if (stop) onEnded("This recording could not be played. Try again in a moment."); }
  })().catch((e) => onEnded(e.message));
  return { stop: () => stop?.() };
}

// A struck bar of wood, like a marimba: a tone, two short overtones, and a soft attack. Seconds, the loudest moment (1 is all there is), then the
// notes: [when, pitch, how loud next to the others]
const CHIME = [0.9, 0.26, [0, 659, 1], [0.14, 988, 0.8]];
const ALARM = [2.6, 0.95, [0, 523, 0.7], [0.13, 659, 0.8], [0.26, 784, 0.9], [0.39, 1047, 1], [0.72, 523, 0.7], [0.85, 659, 0.8], [0.98, 784, 0.9], [1.11, 1047, 1]];

function strike(ctx, [seconds, loudest, ...notes]) {
  const buffer = ctx.createBuffer(1, seconds * ctx.sampleRate, ctx.sampleRate), x = buffer.getChannelData(0);
  for (const [at, hz, loud] of notes) for (const [times, part, fade] of [[1, 1, 0.32], [3.98, 0.22, 0.07], [9.2, 0.07, 0.025]])
    for (let k = 0, i = at * ctx.sampleRate | 0; i < x.length; k++, i++) {
      const t = k / ctx.sampleRate;
      x[i] += loud * part * Math.sin(2 * Math.PI * hz * times * t) * Math.exp(-t / fade) * Math.min(1, t / 0.002) * Math.min(1, (x.length - i) / 2000);
    }
  const top = x.reduce((a, b) => Math.max(a, Math.abs(b)), 0);
  for (let i = 0; i < x.length; i++) x[i] *= loudest / top;
  return buffer;
}

export async function chime() {
  const ctx = await wake().catch(nothing);
  if (!ctx) return;
  const node = new AudioBufferSourceNode(ctx, { buffer: strike(ctx, CHIME) });
  node.connect(ctx.destination);
  node.onended = rest;
  node.start();
}

let bell;
export async function alarm(on) {
  if (!on) { bell?.(); bell = null; return; }
  if (bell) return;
  let quiet = false;
  bell = () => { quiet = true; };
  const ctx = await wake().catch(nothing);
  if (!ctx) return;
  if (quiet) return rest();
  const node = new AudioBufferSourceNode(ctx, { buffer: strike(ctx, ALARM), loop: true }), louder = new GainNode(ctx, { gain: 0.45 }), out = new GainNode(ctx);
  louder.gain.setValueAtTime(0.45, ctx.currentTime);
  louder.gain.linearRampToValueAtTime(1, ctx.currentTime + 6);           // friendly at first, impossible to miss after two rounds
  node.connect(louder).connect(out).connect(ctx.destination);
  node.start();
  node.onended = () => { out.disconnect(); rest(); };
  bell = () => { out.gain.setTargetAtTime(0, ctx.currentTime, 0.02); node.stop(ctx.currentTime + 0.15); };
}
