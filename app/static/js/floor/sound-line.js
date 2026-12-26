// The picture in the panel "How Jessica sounds": the cord from the chosen voice, the exchange on it exactly as long as it takes to say, and
// a thread from every setting to the place where it is heard. One canvas lies under the page's own elements and reads from them where to draw.
//
//   const line = makeLine(bench)       bench: the element with the canvas, the voices, the tags and the .picture (see sound.js)
//   line.show(parts, total)            parts: [{key, what, t, end, text, env}], env: how loud it is, every 10 ms, 0..1. Moves there smoothly
//   line.at(t, still)                  the marker; null takes it away. still: nothing is playing, it only shows a place
//   line.point(id), line.hold(on)      lights a setting's thread; keeps the scale while something is dragged
//   line.time(clientX), line.close()
const GLIDE = 280;                     // ms from one picture to the next
const THEIRS = 0.85;                   // the customer's part is drawn a little closer together: the panel is about the answer
const BAR = 5;                         // px from one bar of the agent's voice to the next
const mix = (a, b, k) => a + (b - a) * k;
const chance = (i) => { const x = Math.sin(i * 127.1) * 43758.5453; return x - Math.floor(x); };          // the same grain every time

export function makeLine(bench) {
  const canvas = bench.querySelector("canvas"), g = canvas.getContext("2d"), picture = bench.querySelector(".picture"), $ = (q) => bench.querySelector(q);
  let from = null, to = null, began = 0, frame = 0, marker = null, still = false, hot = "", held = 0, words = [], heard = "", C, X = null, moved = true;
  const find = (parts, what, n = 0) => parts.filter((p) => p.what === what).at(n), element = (p) => picture.querySelector(`[data-key="${p.key}"]`), talks = (p) => p.what === "customer" || p.what === "agent";

  /* ---------- Where things are ---------- */
  function measure() {
    const b = bench.getBoundingClientRect(), box = (el) => { const r = el.getBoundingClientRect(); return { l: r.left - b.left, r: r.right - b.left, t: r.top - b.top, b: r.bottom - b.top, x: (r.left + r.right) / 2 - b.left }; };
    const p = box(picture), tall = p.b - p.t, row = $(".voices [aria-checked=true]")?.parentElement;
    moved = false;
    X = { w: b.width, h: b.height, p, x0: box($(".play")).r + 16, right: p.r - 11, key: box($(".play")), list: box($(".voices")), row: row && box(row),
      tags: Object.fromEntries([...bench.querySelectorAll("[data-tag]")].map((el) => [el.dataset.tag, box(el)])) };
    // from top to bottom: the threads, the agent's words, the agent's voice, the cord, the customer's voice, the customer's words
    fit(to);
    const lines = (what) => Math.max(0, ...to.parts.filter((p) => p.what === what).map((p) => element(p).offsetHeight)) + 8, above = lines("agent"), below = lines("customer");
    const turn = Math.max(14, Math.min(46, (tall - above - below) * 0.26)), room = Math.max(30, Math.min(tall - above - below - turn, 200)), up = room * 0.57;
    Object.assign(X, { turn: p.t + turn, up, down: room - up, mid: p.t + turn + above + (tall - above - below - turn - room) / 2 + up });
    picture.style.setProperty("--mid", `${X.mid - p.t}px`);
    if (canvas.width !== Math.round(b.width * devicePixelRatio) || canvas.height !== Math.round(b.height * devicePixelRatio)) {
      canvas.width = Math.round(b.width * devicePixelRatio);
      canvas.height = Math.round(b.height * devicePixelRatio);
    }
  }
  /** Where a moment is on the cord. */
  const turnOf = (parts) => find(parts, "customer", -1).end, place = (t, { scale, turn }) => X.x0 + scale * (t < turn ? t * THEIRS : turn * THEIRS + t - turn);
  const scaleFor = ({ parts, total }) => (X.right - X.x0) / (total - turnOf(parts) * (1 - THEIRS));
  const colours = () => { const s = getComputedStyle(bench); C = Object.fromEntries(["ink", "ink-2", "ink-3", "person", "agent", "customer", "shelf", "groove", "main", "on-main"].map((k) => [k, s.getPropertyValue("--" + k).trim()])); ask(); };

  /* ---------- What is shown right now: on the way from one picture to the next ---------- */
  function now() {
    const k = Math.min(1, (performance.now() - began) / GLIDE), e = 1 - (1 - k) ** 3;
    if (k < 1) ask(); else from = to;
    const scale = held || mix(from.scale || scaleFor(from), scaleFor(to), e);
    const parts = to.parts.map((p) => { const o = from.parts.find((q) => q.key === p.key) || { t: p.t, end: p.t }; return { ...p, t: mix(o.t, p.t, e), end: mix(o.end, p.end, e) }; });
    return { parts, total: mix(from.total, to.total, e), scale, turn: turnOf(parts) };
  }

  /* ---------- Drawing ---------- */
  function draw() {
    frame = 0;
    if (!to || !bench.isConnected) return;
    if (moved) measure();
    const v = now(), { mid, up, down } = X, x = (t) => place(t, v), breath = find(v.parts, "breath");
    const hump = breath ? Math.min(13, up * 0.32) : 0, xb = breath ? x((breath.t + breath.end) / 2) : 0, wb = breath ? (breath.end - breath.t) * v.scale * 0.72 : 1;
    const cord = (px) => { const d = Math.abs(px - xb) / wb; return mid - (d < 1 ? hump * Math.cos(d * Math.PI / 2) ** 2 : 0); };
    arrange(v, x, hump);
    g.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
    g.clearRect(0, 0, X.w, X.h);
    g.lineCap = g.lineJoin = "round";
    const playing = marker != null && !still, seen = (px) => (!playing || px <= x(marker) ? 1 : 0.42);
    threads(v, x, hump);
    grain(v, x, seen);
    // the cord: from the voice, through the key, along the exchange
    const path = (a, b) => { g.beginPath(); g.moveTo(a, cord(a)); for (let px = a + 3; px < b; px += 3) g.lineTo(px, cord(px)); g.lineTo(b, cord(b)); };
    const end = x(v.total);
    if (X.row) {
      const y = Math.max(X.list.t + 14, Math.min(X.list.b - 14, (X.row.t + X.row.b) / 2)), a = X.list.r, b = X.key.l, bend = Math.max(26, (b - a) * 0.6);
      const lead = () => { g.beginPath(); g.moveTo(a + 9, y); g.bezierCurveTo(a + bend, y, b - bend, mid, b - 4, mid); };
      stroke(lead, 9, C.shelf); stroke(lead, 5.5, C.person);
      g.fillStyle = C.person; g.beginPath(); g.roundRect(a - 3, y - 6, 15, 12, 3); g.fill();
      g.fillStyle = C["ink-3"]; g.fillRect(a + 3, y - 6, 1.5, 12);
    }
    stroke(() => path(X.key.r - 4, end), 9, C.shelf);
    if (playing) g.globalAlpha = 0.42;
    stroke(() => path(X.key.r - 4, end), 5.5, C.person);
    g.globalAlpha = 1;
    if (playing) stroke(() => path(X.key.r - 4, Math.min(end, x(marker))), 5.5, C.person);
    for (const p of v.parts) if (p.env) (p.what === "customer" ? ribbon : bars)(p, x, cord, p.what === "murmur" ? up * 0.45 : up, down, seen);         // a murmur stays under its word
    plug(end, mid, 8, hot === "speed");
    if (marker != null) {
      const px = x(marker);
      g.strokeStyle = C.ink; g.lineWidth = 1.5;
      g.beginPath(); g.moveTo(px, mid - up - 2); g.lineTo(px, marker < v.turn ? mid + down + 2 : mid); g.stroke();
      plug(px, cord(px), 6.5, true);
    }
  }
  const stroke = (path, width, colour) => { path(); g.lineWidth = width; g.strokeStyle = colour; g.stroke(); };
  function plug(px, y, r, full) {
    g.beginPath(); g.arc(px, y, r, 0, 7); g.fillStyle = full ? C.ink : C.person; g.fill();
    g.beginPath(); g.arc(px, y, r * 0.42, 0, 7); g.fillStyle = C.shelf; g.fill();
  }

  /** The agent: separate bars above the cord. */
  function bars(p, x, cord, up, down, seen) {
    const a = x(p.t), b = x(p.end), n = Math.max(1, Math.floor((b - a) / BAR));
    g.strokeStyle = C.agent; g.lineWidth = 3;
    for (let i = 0; i < n; i++) {
      const px = a + (i + 0.5) * BAR, h = level(p.env, i / n, (i + 1) / n) * (up - 6);
      if (h < 1.2) continue;
      g.globalAlpha = seen(px);
      g.beginPath(); g.moveTo(px, cord(px) - 6); g.lineTo(px, cord(px) - 6 - h); g.stroke();
    }
    g.globalAlpha = 1;
  }
  /** The customer: a smooth ribbon under it. */
  function ribbon(p, x, cord, up, down, seen) {
    const a = x(p.t), b = x(p.end), n = Math.max(4, Math.round((b - a) / 7)), at = (i) => [mix(a, b, i / n), X.mid + 5 + (i && i < n ? level(p.env, (i - 0.5) / n, (i + 0.5) / n) * (down - 6) : 0)];
    const shape = (l, r) => {
      g.save(); g.beginPath(); g.rect(l, X.mid, r - l, down + 8); g.clip();
      g.beginPath(); g.moveTo(...at(0));
      for (let i = 0; i < n; i++) { const [x1, y1] = at(i), [x2, y2] = at(i + 1); g.quadraticCurveTo(x1, y1, (x1 + x2) / 2, (y1 + y2) / 2); }
      g.lineTo(...at(n)); g.closePath(); g.fillStyle = C.customer; g.fill(); g.restore();
    };
    const cut = seen(b) < 1 ? Math.max(a, Math.min(b, x(marker))) : b;
    shape(a, cut);
    if (cut < b) { g.globalAlpha = 0.42; shape(cut, b); g.globalAlpha = 1; }
  }
  const level = (env, a, b) => { let top = 0; for (let i = Math.floor(a * env.length); i <= Math.min(env.length - 1, b * env.length); i++) top = Math.max(top, env[i]); return top; };

  /** The room: a grain along the whole cord, because it is there before, between and after the words. */
  function grain(v, x, seen) {
    const loud = { none: 0, office: 4.5, callcentre: 10 }[to.room] || 0;
    if (!loud) return;
    g.strokeStyle = C["ink-3"]; g.lineWidth = 1.2;
    for (let px = X.x0, i = 0; px < x(v.total) - 8; px += 4, i++) {
      const h = 3 + loud * chance(i) ** 1.6;
      g.globalAlpha = 0.75 * seen(px);
      g.beginPath(); g.moveTo(px, X.mid - h); g.lineTo(px, X.mid + h); g.stroke();
    }
    g.globalAlpha = 1;
  }

  /** From every setting to its place: first across, close under the tags, then straight down. An open ring: here it would be heard. */
  function threads(v, x, hump) {
    const { mid, up } = X, b = bench.getBoundingClientRect(), top = (el) => { const r = el.getBoundingClientRect(); return [r.left + r.width / 2 - b.left, r.top - b.top]; };
    const pause = find(v.parts, "pause"), breath = find(v.parts, "breath"), hums = [...picture.querySelectorAll(".hum")], um = $(".picture .um");
    const ends = [["room", x(0.12), mid - 7], ["tempo", x(pause.t) + 7, mid + 13], ["speed", x(v.total), mid - 9],
      ...(hums.length ? hums.map((el) => ["murmurs", ...top(el)]) : [["murmurs", x(find(v.parts, "customer").end + 0.5), mid - up * 0.4, true]]),
      breath ? ["breaths", x((breath.t + breath.end) / 2), mid - hump - 7 - up * 0.2] : ["breaths", x(mix(pause.t, pause.end, 0.7)), mid - up * 0.4, true],
      um ? ["hesitations", ...top(um)] : ["hesitations", x(pause.end) + 5, mid - up - 8, true]];
    for (const [id, px, py, open] of ends) {
      const tag = X.tags[id], y = tag.b, turn = Math.min(X.turn, py - 4), lit = hot === id || heard === id;
      g.beginPath(); g.moveTo(tag.x, y);
      g.bezierCurveTo(tag.x, mix(y, turn, 0.8), px, mix(y, turn, 0.2), px, turn); g.lineTo(px, open ? py - 5 : py);
      g.lineWidth = lit ? 2.6 : 1.6; g.strokeStyle = lit ? C.ink : C["ink-3"]; g.globalAlpha = lit ? 1 : 0.7; g.stroke(); g.globalAlpha = 1;
      if (open) { g.beginPath(); g.arc(px, py, 5, 0, 7); g.lineWidth = 1.8; g.strokeStyle = lit ? C.ink : C["ink-3"]; g.stroke(); }
      g.beginPath(); g.arc(tag.x, y, 4.5, 0, 7); g.fillStyle = lit ? C.ink : C["ink-3"]; g.fill();
    }
  }

  /** The words and the grips are part of the page; they get their places here. Words stay beside the voice that says them, as wide as there is room until its next words. */
  function fit(v) {
    const scale = v.scale || scaleFor(v), turn = turnOf(v.parts), x = (t) => place(t, { scale, turn }), last = { customer: x(find(v.parts, "pause").end) - 4, agent: x(v.total) - 9 };
    v.parts.forEach((part, i) => {
      if (!talks(part)) return;
      const next = v.parts.slice(i + 1).find((q) => q.what === part.what), end = next ? x(next.t) - 10 : last[part.what];
      Object.assign(element(part).style, { left: `${x(part.t) - X.p.l}px`, maxWidth: `${Math.max(90, end - x(part.t))}px` });
    });
  }
  function arrange(v, x, hump) {
    const { p, mid, up, down } = X, left = (t) => x(t) - p.l, tall = p.b - p.t;
    fit(v);
    v.parts.forEach((part) => {
      const s = element(part).style, a = left(part.t), b = left(part.end);
      if (part.what === "agent") s.bottom = `${tall - (mid - p.t) + up + 7}px`;
      else if (part.what === "customer") s.top = `${mid - p.t + down + 7}px`;
      else if (part.what === "murmur") { s.left = `${(a + b) / 2}px`; s.bottom = `${tall - (mid - p.t) + 12 + up * 0.45}px`; }
      else if (part.what === "pause") { s.left = `${a}px`; s.width = `${b - a}px`; s.top = `${mid - p.t + 11}px`; }
      else if (part.what === "breath") { s.left = `${a}px`; s.width = `${b - a}px`; s.top = `${mid - p.t - hump - up * 0.4}px`; s.height = `${hump + up * 0.4 + 4}px`; }
    });
    $(".picture .tail").style.left = `${left(v.total)}px`;
    const rail = $(".picture .rail").style;
    rail.left = `${left(0)}px`; rail.width = `${left(v.total) - left(0)}px`;
  }

  /* ---------- Following the sound: which words were said, and which setting is heard ---------- */
  function follow() {
    const t = still ? null : marker;
    for (const w of words) { w.el.classList.toggle("past", t != null && t >= w.from); w.el.classList.toggle("now", t != null && t >= w.from && t < w.to); }
    picture.classList.toggle("on", t != null);
    const on = (what) => to.parts.some((p) => p.what === what && t >= p.t && t < p.end), um = words.some((w) => w.um && t >= w.from && t < w.to);
    const what = t == null ? "" : on("murmur") ? "murmurs" : on("breath") ? "breaths" : um ? "hesitations" : on("agent") ? "speed" : on("customer") ? "" : on("pause") ? "tempo" : "room";
    if (what === heard) return;
    heard = what;
    for (const el of bench.querySelectorAll("[data-tag]")) el.classList.toggle("heard", el.dataset.tag === what);
  }

  const ask = () => { frame ||= requestAnimationFrame(draw); }, again = () => { moved = true; ask(); };
  const watch = new ResizeObserver(again);
  watch.observe(bench);
  watch.observe(picture);
  bench.querySelector(".voices").addEventListener("scroll", again, { passive: true });
  addEventListener("themechange", colours);
  colours();
  return {
    show(parts, total, room) {
      const quiet = !X || matchMedia("(prefers-reduced-motion: reduce)").matches;
      from = quiet ? { parts, total } : { ...now(), room: to.room };
      to = { parts, total, room };
      began = quiet ? -GLIDE : performance.now();
      words = parts.flatMap((p) => { const all = [...picture.querySelectorAll(`[data-key="${p.key}"] i`)], at = moments(p); return all.map((el, i) => ({ el, um: el.classList.contains("um"), from: at[i], to: at[i + 1] ?? p.end })); });
      follow();
      again();
    },
    at(t, isStill = false) { marker = t; still = isStill; follow(); ask(); },
    point(id) { hot = id; ask(); },
    hold(on) { if (on) held = now().scale; else if (held) { from = now(); held = 0; began = performance.now(); ask(); } },
    time(clientX) {                    // which moment is there
      const { scale, turn, total } = now(), t = (clientX - bench.getBoundingClientRect().left - X.x0) / scale;
      return Math.max(0, Math.min(total, t < turn * THEIRS ? t / THEIRS : t + turn * (1 - THEIRS)));
    },
    close() { cancelAnimationFrame(frame); watch.disconnect(); removeEventListener("themechange", colours); },
  };
}

/** When each word of a part begins. Nobody tells us, but the voice is only loud while it speaks: words are shared out over those moments by their length. */
function moments({ t, end, text, env }) {
  const words = text.split(/\s+/).filter(Boolean), long = words.map((w) => w.replace(/\W/g, "").length + 1.5), all = long.reduce((a, b) => a + b, 0);
  const loud = env ? Array.from(env, (e) => (e > 0.12 ? 1 : 0.05)) : [1], sum = loud.reduce((a, b) => a + b, 0), out = [];
  let i = 0, gone = 0, said = 0;
  for (const l of long) {
    while (i < loud.length - 1 && gone < (said / all) * sum) gone += loud[i++];
    out.push(t + ((end - t) * i) / loud.length);
    said += l;
  }
  return out;
}
