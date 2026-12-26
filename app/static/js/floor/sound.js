// The panel "How Jessica sounds": a real exchange of words on a cord, and every setting tied to the place where it is heard.
//
//   SoundPanel({agentId, onClose})     fills the box it is put in: from 236 px high and 1210 px wide on, better 360 and 1366. Without onClose it
//                                      is a fixed part of a page: no key to close it, and Escape is none of its business
//
// A change is seen at once (guess). Then the server makes the real sound, and the few seconds in which the change is heard are played.
// Nothing changes for calls until "Save for new calls"; closing with changes asks first. The picture is drawn in sound-line.js.
import { html, S, set, use, api, say, oops, ask, go, list, useState, useEffect, useLayoutEffect, useRef, Key, Icon } from "../parts.js";
import { playUrl } from "../audio.js";
import { makeLine } from "./sound-line.js";

/* ---------- The settings, in the order in which they are heard ---------- */
// steps: [value, how the tag says it, how the sentence at the top says it]. pull: px to drag for one step, to the right for more. more: the rest of
// the label, where there is room for it
const SETTINGS = [
  { id: "room", label: "Background", steps: [["none", "Silence", "Nothing is heard"], ["office", "Quiet office", "A quiet office is heard"], ["callcentre", "Call centre", "A busy call centre is heard"]] },
  { id: "murmurs", label: "“Mm-hm”", more: " while listening", pull: 40, steps: [[0, "Never", ""], [0.5, "Now and then", "says “mm\u2011hm” now and then while listening"], [1, "Often", "often says “mm\u2011hm” while listening"]] },
  { id: "tempo", label: "Pause", more: " before answering", pull: 24, steps: [[0.8, "Quick", "answers quickly"], [1, "Natural", "answers after a short pause"], [1.3, "Unhurried", "takes a moment before answering"]] },
  { id: "breaths", label: "Breath", pull: 30, steps: [[false, "Off", ""], [true, "On", "breathes in first"]] },
  { id: "hesitations", label: "“Hmm”", pull: 40, steps: [["none", "None", ""], ["some", "Some", "occasionally pauses to think"], ["many", "Many", "often pauses to think"]] },
  { id: "speed", label: "Pace", pull: -18, steps: [[0.85, "Slow", "slow"], [0.9, "Calm", "calm"], [0.95, "Easy", "easy"], [1, "Natural", "natural"], [1.05, "Lively", "lively"], [1.1, "Brisk", "brisk"], [1.15, "Quick", "quick"], [1.2, "Fast", "fast"]] },
];
const STYLE = { tempo: 1, murmurs: 1, breaths: true, hesitations: "some", room: "none" };
const lookOf = (agent) => ({ voice: agent.voice, speed: agent.speed || 1, style: { ...STYLE, ...agent.style } });
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const put = (look, id, value) => (id in STYLE ? { ...look, style: { ...look.style, [id]: value } } : { ...look, [id]: value });
function stepOf({ id, steps }, look) {                       // the step the value is on, or the nearest
  const value = id in STYLE ? look.style[id] : look[id], far = steps.map(([v]) => (typeof v === "number" ? Math.abs(v - value) : v === value ? 0 : 1));
  return far.indexOf(Math.min(...far));
}

function describe(name, voice, look) {
  const [room, murmurs, tempo, breaths, hesitations, speed] = SETTINGS.map((s) => s.steps[stepOf(s, look)][2]);
  const about = voice?.description.split(/\.\s|\.$/)[0], how = about ? `, ${about[0].toLowerCase()}${about.slice(1)}` : "", accent = voice?.accent || "natural";
  return [`${/^[aeiou]/i.test(accent) ? "An" : "A"} ${accent} voice at ${/^[aeiou]/.test(speed) ? "an" : "a"} ${speed} pace${how}.`, `${name} ${list([tempo, breaths, murmurs, hesitations].filter(Boolean))}. ${room} in the background.`];
}

/* ---------- Sounds from the server ---------- */
const made = new Map();                // what was asked for -> the promise of the sound. The last 16 are kept
function sound(kind, name, { voice, speed, style }, first_message) {
  const wanted = { kind, name, voice, speed, style, first_message };
  const key = JSON.stringify(kind === "opening" ? [wanted, S.settings.company_name, S.settings.disclose_ai] : wanted);
  if (!made.has(key)) {
    const forget = () => { if (made.get(key) === request) made.delete(key); };
    const request = api("POST", "/api/voice-preview", wanted).then(async (answer) => {
      const preview = await unpack(answer);
      if (answer.headers.get("X-Voice-Fallback") === "1") forget();   // next listen should try the selected voice again
      return preview;
    });
    made.set(key, request);
    request.catch(forget);
    if (made.size > 16) made.delete(made.keys().next().value);
  }
  return made.get(key);
}
/** The sound, what is heard when, and how loud it is every 10 ms. */
async function unpack(answer) {
  const blob = await answer.blob(), bytes = await blob.arrayBuffer(), wav = new DataView(bytes);
  let at = 12;                         // a WAV file is a row of chunks; the one called "data" is the sound
  while (wav.getUint32(at) !== 0x64617461) at += 8 + wav.getUint32(at + 4, true);
  const pcm = new Int16Array(bytes, at + 8, wav.getUint32(at + 4, true) >> 1), rate = wav.getUint32(24, true), n = rate / 100, env = new Float32Array(Math.floor(pcm.length / n));
  for (let i = 0; i < env.length; i++) { let sum = 0; for (let k = i * n; k < (i + 1) * n; k++) sum += (pcm[k] / 32768) ** 2; env[i] = Math.sqrt(sum / n); }
  const marks = JSON.parse(answer.headers.get("X-Marks") || "[]"), count = {}, during = (m) => env.slice(Math.round(m.t * 100), Math.round(m.end * 100));
  const top = (theirs) => Math.max(0.01, ...marks.filter((m) => (m.what === "customer") === theirs).map((m) => during(m).reduce((a, b) => Math.max(a, b), 0))), tops = { true: top(true), false: top(false) };
  const parts = marks.map((m) => ({ ...m, key: m.what + (count[m.what] = (count[m.what] ?? -1) + 1), env: m.what === "pause" ? null : during(m).map((e) => (e / tops[m.what === "customer"]) ** 0.75) }));
  return { blob, parts, total: pcm.length / rate };
}

/* ---------- What a change will look like, until the real sound is here ---------- */
const CUSTOMER = ["Well, we've been thinking about it for a while now,", "and the bills keep going up,", "but honestly, I'm not sure what it would even cost."];
const MURMURS = ["Mm-hm", "Yeah"];
const ANSWER = { none: "That depends on the roof.", some: "Well, that depends a bit on the roof.", many: "Hmm, that depends... a bit on the roof." };
const OFFER = "Want me to get someone to work it out with you?";
const wave = (text) => Float32Array.from(text, (c, i) => (/\w/.test(c) ? 0.3 + 0.65 * Math.abs(Math.sin(i * 1.9 + c.charCodeAt(0) * 0.7)) : 0.06));
const breeze = Float32Array.from({ length: 20 }, (_, i) => 0.35 * Math.sin((i / 20) * Math.PI));

function guess(look, last) {
  const parts = [], known = Object.fromEntries((last?.parts || []).map((p) => [p.key, p])), { murmurs, tempo, breaths, hesitations } = look.style, long = (key, or) => (known[key] ? known[key].end - known[key].t : or);
  const add = (key, t, seconds, text = "") => { parts.push({ key, what: key.replace(/\d/, ""), t, end: t + seconds, text, env: key === "pause0" ? null : known[key]?.env || (text ? wave(text) : breeze) }); return t + seconds; };
  const speak = (key, t, text) => add(key, t, known[key] ? ((known[key].end - known[key].t) * last.look.speed * text.length) / (known[key].text.length * look.speed) : (text.length * 0.058) / look.speed, text);
  let t = 0.3;
  MURMURS.forEach((text, i) => {
    t = add("customer" + i, t, long("customer" + i, i ? 1.6 : 2.8), known["customer" + i]?.text || CUSTOMER[i]);
    if (murmurs > 0.5 * i) add("murmur" + i, t + 0.15, 0.4, text);
    t += 0.55;
  });
  t = add("customer2", t, long("customer2", 2.6), CUSTOMER[2]);
  const quiet = 0.49 * tempo, begin = t + quiet + (breaths ? 0.46 : 0.12);
  if (breaths) add("breath0", t + quiet, 0.41);
  add("pause0", t, begin - t);
  t = speak("agent1", speak("agent0", begin, ANSWER[hesitations]) + 0.2, OFFER);
  return { parts: parts.sort((a, b) => a.t - b.t), total: t + 0.5 };
}

/** The seconds of the exchange in which a setting is heard best. */
function excerpt(id, { parts, total }) {
  const theirs = parts.filter((p) => p.what === "customer"), last = theirs.at(-1), answer = parts.find((p) => p.what === "agent");
  return { murmurs: [theirs[0].end - 0.9, last.t + 0.4], tempo: [last.end - 1.2, answer.t + 1.1], breaths: [last.end - 0.9, answer.t + 1.1], hesitations: [answer.t - 0.4, answer.end + 0.15], speed: [answer.t - 0.3, total], room: [last.end - 1.2, answer.end + 0.3] }[id];
}

/* ---------- The parts of the panel ---------- */
function Voices({ voices, look, playing, blocked, onPick, onHear }) {
  const box = useRef(), chosen = voices.findIndex((v) => v.id === look.voice);
  useLayoutEffect(() => { const row = box.current.children[chosen]; if (row) box.current.scrollTop = row.offsetTop - (box.current.clientHeight - row.offsetHeight) / 2; }, []);
  const keys = (e) => {
    const by = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
    if (!by) return;
    e.preventDefault(); e.stopPropagation();
    const next = (Math.max(0, chosen) + by + voices.length) % voices.length;
    box.current.children[next].querySelector("[role=radio]").focus();
    onPick(voices[next].id);
  };
  return html`<ul class="voices" role="radiogroup" aria-label="Voice" ref=${box} onKeyDown=${keys}>${voices.map((v, i) => { const mine = playing?.id === v.id; return html`<li key=${v.id}>
    <button type="button" class="hear" tabindex="-1" aria-label=${mine ? "Stop" : `Hear ${v.id}`} aria-disabled=${blocked ? "true" : null} data-tip=${blocked} onClick=${(e) => e.detail < 2 && onHear(v.id)}>${mine && playing.busy ? html`<span class="busy"></span>` : html`<${Icon} name=${mine ? "stop" : "play"} />`}</button>
    <button type="button" class="voice" role="radio" aria-checked=${v.id === look.voice ? "true" : "false"} tabindex=${i === Math.max(0, chosen) ? 0 : -1} data-tip=${v.description} onClick=${() => onPick(v.id)}>
      <b>${v.id}</b> <span>${v.gender === "female" ? "Female" : "Male"}, ${v.accent}</span><small>${v.description}</small></button></li>`; })}</ul>`;
}

const Metronome = ({ beat }) => html`<svg class="metronome" viewBox="0 0 22 24" aria-hidden="true" style=${{ "--beat": `${beat}s` }}><path d="M7.6 2.5h6.8l4.1 19h-15z" /><path d="M4.8 16.5h12.4" /><g><path d="M11 18V5" /><circle cx="11" cy="8.5" r="1.9" /></g></svg>`;

function Tag({ setting, look, onStep, onPoint }) {
  const { id, label, more = "", steps } = setting, at = stepOf(setting, look), plain = (label + more).replace(/[“”]/g, "");
  const key = (by, icon, words) => html`<button type="button" class="step" aria-label=${`${plain}: ${words}`} aria-disabled=${steps[at + by] ? null : "true"} onClick=${() => onStep(id, by)}><${Icon} name=${icon} /></button>`;
  return html`<div class="tag-plate" data-tag=${id} role="group" aria-label=${plain} onPointerEnter=${() => onPoint(id)} onPointerLeave=${() => onPoint("")} onFocusIn=${() => onPoint(id)} onFocusOut=${() => onPoint("")}>
    <span class="label">${label}<span>${more}</span></span><output>${id === "speed" && html`<${Metronome} beat=${0.62 / look.speed} />`}${steps[at][1]}</output><span class="steps">${key(-1, "minus", "less")}${key(1, "plus", "more")}</span></div>`;
}

const Words = ({ part }) => html`<p class="said" data-key=${part.key}>${part.text.split(/\s+/).map((w) => (/^(um|uh|hmm)\b/i.test(w) ? html`<i class="um" data-grip="hesitations">${w}</i> ` : html`<i>${w}</i> `))}</p>`;

const drafts = new Map();              // agent id -> what somebody had set but not saved when the panel went away, for example to another page
export function SoundPanel(props) {
  const there = use((s) => s.agents.some((a) => a.id === props.agentId));
  useEffect(() => { if (!there) props.onClose?.(); }, [there]);
  return there && html`<${Panel} key=${props.agentId} ...${props} />`;
}

function Panel({ agentId, onClose }) {
  const agent = use((s) => s.agents.find((a) => a.id === agentId)), voices = use((s) => s.voices), ready = use((s) => s.ready), onCall = use((s) => !!s.mine);
  const [look, setLook] = useState(() => drafts.get(agentId) || lookOf(agent)), [take, setTake] = useState(null), [playing, setPlaying] = useState(null), [still, setStill] = useState(null);      // still: where the marker was put with the keyboard
  const root = useRef(), bench = useRef(), line = useRef(), player = useRef(null), turn = useRef(0), wish = useRef(null), latest = useRef(), unsaved = useRef(), spot = useRef(0);       // spot: where the marker is, in seconds
  const name = agent.name, saved = lookOf(agent), changed = !same(look, saved), shown = take && same(take.look, look) ? take : guess(look, take);
  const on = playing?.id === "exchange", blocked = !ready ? "The agents are still getting ready" : onCall ? "You are on a call" : null;           // why nothing can be played
  const tip = (id) => { const s = SETTINGS.find((s) => s.id === id); return `${s.label}${s.more || ""}: ${s.steps[stepOf(s, look)][1].toLowerCase()}. Press or drag to change it`; };

  /* ---------- Playing ---------- */
  function stop() {
    turn.current++;
    wish.current = null;
    player.current?.stop();
    player.current = null;
    line.current?.at(null);
    setPlaying(null);
    setStill(null);
  }
  /** id: "exchange" or a voice. `quiet`: nobody asked for it, so nobody needs to hear that it didn't work. */
  async function hear(id, from = 0, until = Infinity, quiet = false, preview = null) {
    stop();
    if (blocked) return;
    const mine = turn.current, exchange = id === "exchange";
    setPlaying({ id, busy: true });
    try {
      const got = preview ?? (exchange ? await sound("exchange", name, look)
        : await sound("opening", name, { ...look, voice: id }, agent.first_message));
      if (mine !== turn.current) return;
      if (exchange && !preview && got.blob !== take?.blob && same(look, latest.current)) setTake({ ...got, look });
      setPlaying({ id });
      player.current = playUrl(got.blob, { from, onTime(t) { if (mine !== turn.current) return; if (t >= until) stop(); else if (exchange) line.current.at(spot.current = t); },
        onEnded(problem) { if (mine === turn.current) stop(); if (problem) say(problem, { wrong: true }); } });
    } catch (error) { if (mine === turn.current) stop(); if (!quiet) oops(error); }
  }
  useEffect(() => { if (!onCall) return; stop(); if (S.tuning && !changed) set({ tuning: null }); }, [onCall]);       // on the floor, the shelf under it is needed now

  /* ---------- Changing ---------- */
  const change = (id, value) => { wish.current = blocked ? null : { id, on: playing?.id === "exchange" && id !== "voice" }; setLook((l) => put(l, id, value)); };
  function step(id, by) {
    const s = SETTINGS.find((s) => s.id === id), next = s.steps[stepOf(s, latest.current) + by];
    if (next) change(id, next[0]);
  }
  latest.current = look;
  unsaved.current = changed && look;
  const pick = (id) => { if (id !== look.voice) change("voice", id); wish.current = null; hear(id); };
  useEffect(() => {                    // the real sound, once the hand rests
    if (!ready) return;
    if (take && same(take.look, look)) { if (playing?.busy) stop(); return; }
    let gone = false;
    const timer = setTimeout(() => {
      if (wish.current && !player.current && !blocked) setPlaying({ id: "exchange", busy: true });
      sound("exchange", name, look).then((got) => {
        if (gone) return;
        setTake({ ...got, look });
        const w = wish.current;
        if (w) { const [from, until] = excerpt(w.id, got); hear("exchange", from, w.on ? Infinity : until, true, got); }
      }, () => { if (!gone && wish.current) stop(); });
    }, take ? 350 : 0);
    return () => { gone = true; clearTimeout(timer); };
  }, [look, ready]);

  /* ---------- The picture ---------- */
  useLayoutEffect(() => { line.current = makeLine(bench.current); return () => { stop(); line.current.close(); }; }, []);
  useLayoutEffect(() => line.current.show(shown.parts, shown.total, look.style.room), [take, look]);

  /** Dragging a place on the cord changes its setting, a press goes to the next step, and a press on the cord itself plays from there. */
  function grab(e) {
    if (e.button || e.target.closest(".play")) return;
    const id = e.target.closest("[data-grip]")?.dataset.grip, s = SETTINGS.find((s) => s.id === id), x = e.clientX;
    if (!s) return hear("exchange", line.current.time(x));
    const first = stepOf(s, look), last = s.steps.length - 1, box = e.currentTarget;
    let at = first, moved = false;
    const go = (to) => { if (to !== at) { at = to; change(id, s.steps[to][0]); } };
    const move = (e) => { if (Math.abs(e.clientX - x) > 4) moved = true; if (moved) go(Math.max(0, Math.min(last, first + Math.round((e.clientX - x) / s.pull)))); };
    const drop = () => { box.removeEventListener("pointermove", move); line.current.hold(false); if (!moved) go(first === last ? 0 : first + 1); };
    e.preventDefault();
    line.current.hold(true);
    box.setPointerCapture(e.pointerId);
    box.addEventListener("pointermove", move);
    box.addEventListener("lostpointercapture", drop, { once: true });
  }
  /** The same with the keyboard: arrows move the marker, Enter plays from there and stops there. */
  function mark(t) {
    if (playing) stop();
    setStill(spot.current = Math.max(0, Math.min(shown.total, t)));
    line.current.at(spot.current, true);
  }
  function scrub(e) {
    const by = { ArrowRight: 0.5, ArrowUp: 0.5, ArrowLeft: -0.5, ArrowDown: -0.5, Enter: 0, " ": 0 }[e.key];
    if (by == null) return;
    e.preventDefault(); e.stopPropagation();
    if (by || on) mark(spot.current + by); else hear("exchange", spot.current);
  }

  /* ---------- Saving, leaving ---------- */
  async function save() {
    const agent = await api("PUT", `/api/agents/${encodeURIComponent(agentId)}`, look);
    set({ agents: S.agents.map((a) => (a.id === agentId ? agent : a)) });
    setLook(lookOf(agent));            // what the server made of it
    say(`Saved for new calls. ${name} sounds like this from the next call on`);
  }
  async function leave() {
    if (changed && !(await ask({ title: "Close without saving?", text: `The changes to how ${name} sounds are lost then.`, yes: "Close without saving", no: "Keep working on it" }))) return;
    unsaved.current = null;
    onClose();
  }
  useLayoutEffect(() => {              // the cursor comes along, and goes back afterwards
    const before = document.activeElement;
    if (onClose) root.current.focus({ preventScroll: true });
    return () => { if (document.activeElement === document.body || root.current.contains(document.activeElement)) before?.focus?.({ preventScroll: true }); };
  }, []);
  useEffect(() => {
    drafts.delete(agentId);
    return () => {                     // gone without being asked
      if (!unsaved.current) return;
      drafts.set(agentId, unsaved.current);
      say(`The changes to how ${name} sounds are not saved yet`, { action: { label: "Back to them", onPress() { go("floor"); set({ tuning: agentId }); } } });
    };
  }, []);
  useEffect(() => {                    // on the floor we lie over the opened call. Whoever opens a call wants to see it
    if (!S.tuning) return;
    let was;
    const before = () => { was = S.open; }, after = (e) => { if (S.open && (S.open !== was || e.target.closest("[data-call]")?.dataset.call === S.open)) set({ tuning: null }); };
    addEventListener("click", before, true);
    addEventListener("click", after);
    return () => { removeEventListener("click", before, true); removeEventListener("click", after); };
  }, []);
  async function talk() {
    if (changed) {
      if (!(await ask({ title: "Save the changes first?", text: `On a call, ${name} sounds the way it was saved last.`, yes: "Save and talk", no: "Cancel" }))) return;
      await save();
    }
    stop();
    set({ talk: { agentId } });
  }
  useEffect(() => {
    if (!onClose) return;
    const key = (e) => { if (e.key === "Escape" && !e.defaultPrevented && !S.count && !document.querySelector("dialog[open]")) { e.preventDefault(); leave(); } };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  });

  const [first, rest] = describe(name, voices.find((v) => v.id === look.voice), look);
  return html`<section class="sounds" ref=${root} tabindex="-1" aria-label=${`How ${name} sounds`}><div class="in">
    <header><h2>How ${name} sounds</h2><p><span>${first} </span>${rest}</p>
      <div class="deeds">${changed && html`<${Key} kind="quiet" onPress=${() => { stop(); setLook(saved); }}>Undo changes<//>`}
        <${Key} kind=${changed ? "main" : "plain"} disabled=${!changed} why="Nothing has been changed" onPress=${save}>Save for new calls<//>
        <${Key} icon="mic" disabled=${!!blocked} why=${blocked} onPress=${talk}>Talk to ${name}<//>
        ${onClose && html`<${Key} kind="quiet" icon="close" tip="Close. Escape does the same" onPress=${leave} />`}</div></header>
    <div class="bench" ref=${bench}><canvas aria-hidden="true"></canvas>
      <${Voices} voices=${voices} look=${look} playing=${playing} blocked=${blocked} onPick=${pick} onHear=${(id) => (playing?.id === id ? stop() : hear(id))} />
      <div class="work"><div class="tags">${SETTINGS.map((s) => html`<${Tag} key=${s.id} setting=${s} look=${look} onStep=${step} onPoint=${(id) => line.current?.point(id)} />`)}</div>
        <div class="picture" onPointerDown=${grab}>
          <button type="button" class="key main play" aria-disabled=${blocked ? "true" : null} data-tip=${blocked} onClick=${(e) => e.detail < 2 && (on ? stop() : hear("exchange"))}>${on && playing.busy ? html`<span class="busy"></span>` : html`<${Icon} name=${on ? "stop" : "play"} />`}<span>${on ? "Stop" : "Play this exchange"}</span></button>
          <div class="rail" role="slider" tabindex="0" aria-label="Where to play from" aria-valuemin="0" aria-valuemax=${shown.total.toFixed(1)} aria-valuenow=${(still || 0).toFixed(1)} aria-valuetext=${`${(still || 0).toFixed(1)} of ${shown.total.toFixed(1)} seconds`}
            onKeyDown=${scrub} onFocus=${(e) => { if (!playing && e.target.matches(":focus-visible")) mark(spot.current); }} onBlur=${() => { if (still != null) { setStill(null); if (!playing) line.current.at(null); } }}></div>
          ${shown.parts.map((p) => (p.what === "customer" || p.what === "agent" ? html`<${Words} key=${p.key} part=${p} />`
            : p.what === "murmur" ? html`<span key=${p.key} class="hum" data-key=${p.key} data-grip="murmurs" data-tip=${tip("murmurs")}><i>${p.text}</i></span>`
            : p.what === "pause" ? html`<span key=${p.key} class="gap" data-key=${p.key} data-grip="tempo" data-tip=${tip("tempo")}><b>${(p.end - p.t).toFixed(1)} s</b></span>`
            : html`<span key=${p.key} class="air" data-key=${p.key} data-grip="breaths" data-tip=${tip("breaths")}></span>`))}
          <span class="tail" data-grip="speed" data-tip=${tip("speed")}></span></div></div></div></div></section>`;
}
