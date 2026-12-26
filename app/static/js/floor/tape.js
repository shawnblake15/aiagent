// The conversation as one picture that runs to the right: the agent above the line, the customer below it, and every voice with its words.
//
// The words need more room than the sound, so time isn't evenly spread: each turn is as wide as its words, and its voice is stretched to fit.
// The last turn is larger. Its words are set in columns, so a word stays where it first appeared; once somebody else talks it is set smaller.
import { html, S, use, now, useRef, useState, useEffect, useLayoutEffect, useMemo, Key, clock, moment, first } from "../parts.js";
import { voicesOf, loud, soft, STEP } from "./voices.js";
import { onBeat, calm } from "./beat.js";
import { Moments } from "./moments.js";

const LATE = 0.16, LETTERS = 15.5;     // seconds we draw behind; letters spoken in a second, where nothing better is known
const FONT = '"FiraGO", "Segoe UI", system-ui, sans-serif';
const clamp = (x, a, b) => Math.min(b, Math.max(a, x)), smooth = (x) => { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); };

/* ---------- Setting words in rows ---------- */
const ruler = document.createElement("canvas").getContext("2d"), widths = new Map();
document.fonts.addEventListener("loadingdone", () => widths.clear());
function wide(text, px) {
  const key = px + text;
  if (!widths.has(key)) { if (widths.size > 6000) widths.clear(); ruler.font = `400 ${px}px ${FONT}`; widths.set(key, ruler.measureText(text).width); }
  return widths.get(key);
}
/** Rows no wider than `max`: [{text, from: where it starts in the whole text, w}] */
function rows(text, px, max) {
  const out = [], gap = wide(" ", px);
  let row = null, at = 0;
  for (const word of text.split(" ")) {
    const w = wide(word, px);
    if (row && row.w + gap + w <= max) { row.text += " " + word; row.w += gap + w; } else out.push((row = { text: word, from: at, w }));
    at += word.length + 1;
  }
  return out;
}
/** Words that are complete: as narrow as they can be in `high` rows, in more than one column if the rows would get too long to read. */
function block(text, px, high, max = 460) {
  const long = rows(text, px, 1e9)[0].w, cols = Math.ceil(long / high / max);
  let w = Math.max(long / high / cols, 40);
  while (rows(text, px, w).length > high * cols) w *= 1.04;
  return columns(text, px, high, w);
}
/** Words that are still coming: columns of a fixed width, so none of them moves again. */
function columns(text, px, high, width) {
  const all = rows(text, px, width), out = [];
  for (let i = 0; i < all.length; i += high) out.push({ x: out.length * (width + 22), rows: all.slice(i, i + high), w: Math.max(...all.slice(i, i + high).map((r) => r.w)) });
  return out;
}

/* ---------- When a turn began and ended ---------- */
// The agent's lines carry the time they began, everybody else's the time they were written down. The voices know better.
function span(line, before, until, v, zero) {
  if (line.role === "open") return { from: before, to: until };
  const agent = line.role === "agent", row = v?.[line.role === "user" ? "c" : "a"], guess = line.text.length / LETTERS;
  const at = (t) => Math.round((zero + t - v.began) / STEP), sounds = (i) => row[i] > 45;
  let from = agent ? line.t : Math.max(before, line.t - guess), to = line.now ? until : agent ? Math.min(until, line.t + guess) : line.t;
  if (!row || at(from) < 0) return { from, to: Math.max(to, from + 0.3) };
  let i = Math.min(v.n - 1, at(line.now ? until : agent ? Math.min(until, line.t + guess * 1.5 + 1) : line.t + 0.4));
  const low = Math.max(0, at(agent ? line.t : before));
  if (!line.now) { while (i > low && !sounds(i)) i--; if (i > low) to = v.began + i * STEP - zero; }
  if (!agent) {
    let quiet = 0, start = i;
    for (; i > low && quiet < 2.4 / STEP; i--) if (sounds(i)) { quiet = 0; start = i; } else quiet++;
    from = v.began + start * STEP - zero;
  }
  return { from, to: Math.max(to, from + 0.3) };
}

/* ---------- Where everything goes ---------- */
const HOLDER = { person: "person", back: "agent" };          // after these moments our side of the call is this voice
const TAGS = { note: "whisper", said: "whisper", missed: "bad", trouble: "bad", refused: "bad" };
function lay(call, v, size, old, live, end) {
  const { px, high, big, pace } = size, items = [], t = end - call.started, talking = live && call.partial && (call.state === "hearing" || call.state === "thinking" || now() - (call.partialAt || 0) < 2);
  let lines = talking ? [...call.transcript, { role: "user", text: call.partial, t, now: true }] : call.transcript;
  // Two people are heard before their words are written down.
  if (live && call.mode === "bridged" && !talking) lines = [...lines, { role: "open", text: "", t, now: true }];
  const marks = call.marks.filter((m) => m.kind !== "interest");
  let x = 4, up = 0, down = 0, before = 0, by = "agent";
  const tag = (text, kind, t) => {
    const b = block(text, 13, text.length > 44 ? 3 : text.length > 20 ? 2 : 1, 230);
    x = Math.max(x, up, down) + 16;
    items.push({ tag: true, key: "m" + t + text, x0: x, x1: x + b[0].w + 20, block: b, kind, t });
    x = up = down = x + b[0].w + 26;
  };
  tag(`Picked up at ${clock(call.started)}`, "start", 0);
  lines.forEach((line, i) => {
    const last = i === lines.length - 1, under = line.role === "user", sign = line.text.length + (line.unsaid || "").length + (line.cut ? "c" : "") + size.sign;
    let s = old.get(i);
    if (last || i === lines.length - 2 || s?.sign !== sign) {
      const next = lines.slice(i + 1).find((l) => l.role === "agent")?.t ?? t, text = line.text + (line.unsaid ? " " + line.unsaid : "");
      s = { sign: last ? "" : sign, ...span(line, before, line.role === "agent" ? next : t, v, call.started), block: last && live ? columns(text, big.px, big.high, big.width) : block(text, px, high) };
      old.set(i, s);
    }
    if (line.role === "open" && marks.length) s.from = Math.max(s.from, marks.at(-1).t);
    while (marks[0] && marks[0].t < s.from + 0.6) { const m = marks.shift(); by = HOLDER[m.kind] || by; tag(moment(m, me()), TAGS[m.kind] || "", m.t); }
    const grow = last && live, words = grow ? s.block.length * (big.width + 22) - 22 : s.block.at(-1).x + s.block.at(-1).w, pause = clamp((s.from - before) * pace, 10, 46), prev = items.at(-1);
    const x0 = Math.max(x + pause, (under ? down : up) + 22), sound = (s.to - s.from) * (grow ? big.pace : pace);
    if (!prev.tag && x0 - prev.x1 > pause) prev.x1 = x0 - pause;             // the words above or below needed the room, so the voice before takes it
    const x1 = x0 + Math.max(26, Math.min(Math.max(sound, words * 0.72), sound * 1.8));
    items.push({ key: i, x0, x1: grow ? x0 + sound : x1, from: s.from, to: s.to, grow, under, role: line.role, by: line.role === "human" ? "person" : line.role === "agent" ? "agent" : by, block: s.block, text: line.text, cut: line.unsaid ? line.text.length : null, line });
    x = items.at(-1).x1;
    if (under) down = x0 + words; else up = x0 + words;
    before = s.to;
  });
  for (const m of marks) tag(moment(m, me()), TAGS[m.kind] || "", m.t);
  if (!live) tag("The call ended", "start", t);
  return { items, width: Math.max(x, up, down) + 30 };
}

/* ---------- The voices ---------- */
function paint(g, plan, v, size, zero, t, left, w, C) {
  const mid = size.voice + 3, high = size.voice - 2;
  let head = 0;
  for (const o of plan.items) {
    if (o.tag) { head = o.x1; continue; }
    const to = o.grow && o.live ? t : o.to, x1 = o.grow ? o.x0 + (to - o.from) * size.big.pace : o.x1, when = (x) => zero + o.from + ((x - o.x0) / (x1 - o.x0 || 1)) * (to - o.from);
    head = o.x1 = x1;
    const a = Math.max(o.x0, left - 6), b = Math.min(x1, left + w + 6), ease = (x) => smooth(Math.min(x - o.x0, o.grow ? 99 : x1 - x) / 9), known = v ? o.x0 + ((v.began - zero - o.from) / (to - o.from || 1)) * (x1 - o.x0) : 1e9;
    if (b <= a) continue;
    if (known > a + 12) {                                    // from before this page was opened: only who it was
      g.fillStyle = o.under ? C.customer : C[o.by];
      g.globalAlpha = 0.55;
      g.fillRect(a - left, mid + (o.under ? 3 : -6), Math.min(b, known) - a, 3);
      g.globalAlpha = 1;
      if (known >= b) continue;
    }
    g.beginPath();
    g.moveTo(a - left, mid + 2);
    for (let x = a; x <= b; x += 2.5) g.lineTo(x - left, mid + 2 + soft(v, when(x)) * high * ease(x));
    g.lineTo(b - left, mid + 2);
    g.fillStyle = C.customer;
    g.fill();
    g.beginPath();
    for (let k = Math.ceil((a - o.x0) / 5.2); o.x0 + k * 5.2 <= b; k++) {
      const x = o.x0 + k * 5.2, h = loud(v, "a", when(x)) * high * ease(x) * (0.74 + 0.26 * Math.abs(Math.sin(k * 12.9898)));
      if (h > 0.8) { g.moveTo(x - left, mid - 3); g.lineTo(x - left, mid - 3 - h); }
    }
    g.lineWidth = 2.6;
    g.lineCap = "round";
    g.strokeStyle = C[o.by];
    g.stroke();
  }
  g.fillStyle = C.line;
  g.fillRect(-left, mid - 0.75, head, 1.5);
  return head;
}

/* ---------- The part on the page ---------- */
function sizes(h) {                    // for a strip of this height: letters, rows, and how fast it runs
  const voice = clamp(Math.round(h * 0.135), 12, 32), side = (h - 2 * voice) / 2 - 2, px = h > 250 ? 15 : h > 120 ? 14 : 13.5, row = px * 1.29, high = clamp(Math.floor(side / row), 2, 4);
  const bigPx = clamp(Math.floor((side / 2 / 1.25) * 2) / 2, px + 1, 21);
  return { h, voice, px, row, high, side, pace: (LETTERS * px * 0.52) / high, big: { px: bigPx, high: 2, row: Math.min(side / 2, bigPx * 1.3), width: Math.round(bigPx * 15.5), pace: (LETTERS * bigPx * 0.52) / 2 }, sign: `/${h}` };
}

const me = () => S.desk.name || S.me.name;
const WHO = (call, o) => (o.under ? first(call.lead_name) : o.role === "human" ? call.person || "Specialist" : call.agent_name);

/** The end of the word that is being said after so many letters. */
const whole = (text, n) => { const i = text.indexOf(" ", n); return i < 0 ? 1e9 : i; };
/** One row: what has been said, what is still to come, and what nobody heard any more. */
function Row({ r, said, cut }) {
  const to = r.from + r.text.length, a = clamp(said - r.from, 0, r.text.length), b = cut == null ? r.text.length : clamp(cut - r.from, 0, r.text.length);
  if (cut != null && b < to - r.from) return html`<span>${r.text.slice(0, b)}<s>${r.text.slice(b).trimStart()}</s></span>`;
  return html`<span>${r.text.slice(0, a)}${a < r.text.length && html`<span class="coming">${r.text.slice(a)}</span>`}</span>`;
}

export function Tape({ id, call, live, end }) {
  const box = useRef(), paper = useRef(), canvas = useRef(), frame = useRef(), held = useRef(true), plan = useRef(), old = useRef(new Map()), size = useRef(), room = useRef(0), goal = useRef(0);
  const [h, setH] = useState(0), [away, setAway] = useState(false), [, again] = useState(0);
  size.current = useMemo(() => (h ? sizes(h) : size.current), [h]);
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([e]) => { room.current = Math.round(e.contentRect.width); setH(Math.round(e.contentRect.height)); });
    watch.observe(box.current);
    document.fonts.ready.then(() => again(1));
    return () => watch.disconnect();
  }, []);

  if (size.current) {
    plan.current = lay(call, voicesOf(id), size.current, old.current, live, live ? now() : end);
    const tail = plan.current.items.findLast((o) => !o.tag);
    if (tail) tail.live = live && (tail.line.now || (tail.role === "agent" && call.state === "speaking") || (call.mode === "bridged" && now() - call.started - tail.to < 0.8));
  }

  /* The loop: the voice grows, the tape glides after it, and the frame on the chart shows what part of the call this is. */
  const seek = (t) => {
    const at = plan.current.items.find((o) => !o.tag && o.to >= t) || plan.current.items.at(-1), x = at.tag ? at.x0 : at.x0 + clamp((t - at.from) / (at.to - at.from), 0, 1) * (at.x1 - at.x0), el = box.current;
    el.scrollLeft = x - el.clientWidth / 2;
    held.current = el.scrollLeft >= goal.current - 4;
    setAway(!held.current);
  };
  useEffect(() => {
    if (!h) return;
    const el = box.current, c = canvas.current, g = c.getContext("2d");
    let C, drawn = "", laid = 0, at = held.current ? 1e9 : el.scrollLeft, put = -1;
    const colours = () => { const s = getComputedStyle(document.documentElement), v = (n) => s.getPropertyValue(n).trim(); C = { customer: v("--customer"), agent: v("--agent"), person: v("--person"), line: v("--ink-3") }; drawn = ""; };
    colours();
    const off = onBeat((dt, ms) => {
      const W = room.current, dpr = Math.min(2, devicePixelRatio || 1), s = size.current;
      const t = now() - call.started - LATE, tail = plan.current.items.findLast((o) => !o.tag), growing = live && tail?.live;
      const head = growing ? tail.x0 + (t - tail.from) * s.big.pace : 0;
      const long = Math.max(plan.current.width, head + 30), paperWide = Math.ceil(long / 160) * 160;      // it grows in steps, because every step is a new layout
      if (paperWide !== laid) paper.current.style.width = (laid = paperWide) + "px";
      // The end of the tape, unless the last turn is longer than what we see of it: then from its first word on, and after the voice.
      const right = goal.current = Math.max(0, Math.min(long - W, growing ? Math.max(tail.x0 - 26, head + 130 - W) : 1e9));
      if (held.current) {
        at = calm.matches || Math.abs(right - at) > 900 || Math.abs(right - at) < 1 ? right : at + (right - at) * (1 - Math.exp(-dt * 9));
        if (Math.abs(put - at) >= 0.5) { el.scrollLeft = at; put = el.scrollLeft; }
      } else put = at = el.scrollLeft;
      const key = [put, W, dpr, s.h, plan.current.width, growing ? ms : 0].join();
      if (key === drawn) return;
      drawn = key;
      if (c.width !== Math.round(W * dpr) || c.height !== Math.round((s.voice * 2 + 6) * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round((s.voice * 2 + 6) * dpr); }
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, W, c.height);
      paint(g, plan.current, voicesOf(id), s, call.started, t, put, W, C);
      const seen = plan.current.items.filter((o) => !o.tag && o.x1 > put && o.x0 < put + W);
      if (seen[0]) frame.current?.(seen[0].from, held.current ? t + LATE : seen.at(-1).to);
    });
    addEventListener("themechange", colours);
    const wheel = (e) => { if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) { e.preventDefault(); el.scrollLeft += e.deltaY; } moved(); };
    const moved = () => requestAnimationFrame(() => { const now = el.scrollLeft >= goal.current - 6; held.current = now; setAway(!now); });
    el.addEventListener("wheel", wheel, { passive: false });
    for (const e of ["keydown", "pointerup", "touchmove"]) el.addEventListener(e, moved);
    return () => { off(); removeEventListener("themechange", colours); el.removeEventListener("wheel", wheel); for (const e of ["keydown", "pointerup", "touchmove"]) el.removeEventListener(e, moved); };
  }, [h > 0, live]);

  /* Which words of the agent's have been heard: where the voice is, as far as it can be told. */
  const talks = live && call.state === "speaking", tail = call.transcript.at(-1), said = talks && tail?.role === "agent" && tail.at ? whole(tail.text, tail.had + (now() - tail.at) * LETTERS) : 1e9;
  useEffect(() => { if (!talks) return; const timer = setInterval(() => again((n) => n + 1), 260); return () => clearInterval(timer); }, [talks]);

  const s = size.current;
  return html`<div class="talk"><div class="tape" ref=${box} tabindex="0" role="region" aria-label="What has been said. Arrow keys scroll it">
      <canvas ref=${canvas} style=${s && { height: s.voice * 2 + 6 + "px", top: `calc(50% - ${s.voice + 3}px)` }} aria-hidden="true"></canvas>
      <div class="paper" ref=${paper}>${plan.current?.items.map((o) => (o.tag
        ? html`<span key=${o.key} class=${"tag " + o.kind} style=${{ left: o.x0 + "px", width: Math.ceil(o.x1 - o.x0) + "px" }}>${o.block[0].rows.map((r) => html`<span>${r.text}</span>`)}</span>`
        : html`<p key=${o.key} class=${`words ${o.under ? "under" : "over"} ${o.grow ? "big" : ""}`} style=${{ left: o.x0 + "px", fontSize: (o.grow ? s.big.px : s.px) + "px", lineHeight: (o.grow ? s.big.row : s.row) + "px", [o.under ? "top" : "bottom"]: `calc(50% + ${s.voice + 3}px)` }}>
          <span class="unseen">${WHO(call, o)}: </span>${o.block.map((b) => html`<span class="col" style=${{ left: b.x + "px" }}>${b.rows.map((r) => html`<${Row} r=${r} said=${o.grow && o.role === "agent" ? said : 1e9} cut=${o.cut} />`)}</span>`)}</p>`))}</div></div>
    ${away && html`<${Key} small class="tonow" icon="right" onPress=${() => { held.current = true; setAway(false); }}>${live ? "Back to now" : "To the end"}<//>`}
    <${Moments} call=${call} live=${live} end=${end} frame=${frame} seek=${seek} /></div>`;
}
