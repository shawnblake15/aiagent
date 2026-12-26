// The cords: from every agent's plate to the calls, and from a call to whoever holds it at the desk. All of them are drawn on one canvas on
// either side of the strips; one across the whole board would cost four times as much, because the browser copies all of it for every picture.
//
// The customer's voice is a smooth ribbon under the cord, our side's is separate bars above it, and both travel away from whoever speaks.
// A cold call hangs slack and dim; interest pulls its cord straight and brightens it. Cords at rest are painted once on a layer of their
// own, so thirty times a second only the voices are drawn. With reduced motion a still stripe says who is talking.
import { html, S, use, now, useRef, useLayoutEffect } from "../parts.js";
import { voicesOf, loud, soft } from "./voices.js";
import { onBeat, calm } from "./beat.js";

const SPEED = 108, LATE = 0.16, GAP = 5.7;                   // pixels a voice travels in a second; how far behind we draw; pixels from bar to bar
const clamp = (x, a, b) => Math.min(b, Math.max(a, x)), lerp = (a, b, f) => a + (b - a) * f, smooth = (x) => { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); };
const grain = Float32Array.from({ length: 64 }, (_, i) => 0.72 + 0.28 * Math.abs(Math.sin(i * 12.9898) * 43758.5453 % 1));       // no two bars are the same height

/* ---------- Colours, read from the page's theme ---------- */
let C;
const rgb = (c, a = 1) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`, mix = (a, b, f) => a.map((v, i) => lerp(v, b[i], f));
function colours() {
  const s = getComputedStyle(document.documentElement), hex = (name) => { const h = s.getPropertyValue(name).trim(); return [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)); };
  C = { night: document.documentElement.dataset.theme !== "day" };
  for (const k of ["board", "ink", "ink-2", "customer", "agent", "person", "waiting", "cord", "cord-hot", "plug", "metal"]) C[k] = hex("--" + k);
  C.shade = C.night ? [4, 16, 17] : [38, 74, 70];
  C.deep = C.night ? 0.34 : 0.15;
}

/* ---------- A cord as a line of points, with the direction across it ---------- */
const points = (n) => Object.fromEntries([["n", n], ...["x", "y", "nx", "ny", "s", "over", "under"].map((k) => [k, new Float32Array(n + 1)])]);
/** From (x0, y0) to (x1, y1), hanging down by `sag`. `taut` 0: leaves both ends level like a real cord. 1: a straight line. */
function hang(x0, y0, x1, y1, sag, taut) {
  const n = clamp(Math.ceil((Math.abs(x1 - x0) + Math.abs(y1 - y0) / 2) / 4), 6, 300), p = points(n);
  sag *= smooth(Math.abs(x1 - x0) / 170);
  for (let j = 0; j <= n; j++) {
    const u = j / n;
    p.x[j] = lerp(x0, x1, u);
    p.y[j] = lerp(y0, y1, lerp(smooth(u), u, taut)) + sag * Math.sin(Math.PI * u) ** 1.4;
  }
  return across(p);
}
/** To the desk: out of the socket level, then up or down with round bends. `lane` -1 to 1: where it runs, so that cords lie side by side. */
function reach(x0, y0, x1, y1, lane) {
  lane *= Math.min(1, Math.abs(y1 - y0) / 160);
  const w = x1 - x0, n = clamp(Math.ceil((Math.abs(w) + Math.abs(y1 - y0)) / 4), 6, 300), p = points(n), a = x0 + w * (0.9 + 0.3 * lane), b = x1 - w * (0.9 - 0.3 * lane);
  for (let j = 0; j <= n; j++) {
    const t = j / n, u = 1 - t;
    p.x[j] = u * u * u * x0 + 3 * u * u * t * a + 3 * u * t * t * b + t * t * t * x1;
    p.y[j] = lerp(y0, y1, smooth(t));
  }
  return across(p);
}
function across(p) {
  for (let j = 0; j <= p.n; j++) {
    const a = Math.max(0, j - 1), b = Math.min(p.n, j + 1), x = p.x[b] - p.x[a], y = p.y[b] - p.y[a], way = Math.sign(x || 1), l = (Math.hypot(x, y) || 1) * way;
    if (j) p.s[j] = p.s[a] + Math.hypot(p.x[j] - p.x[a], p.y[j] - p.y[a]);
    p.nx[j] = -y / l;                                        // always points down, whichever way the cord was laid
    p.ny[j] = x / l;
    p.over[j] = p.under[j] = 1e3;                            // on the inside of a bend a voice has only so much room
    if (!j || j === p.n) continue;
    const ax = p.x[j] - p.x[a], ay = p.y[j] - p.y[a], bx = p.x[b] - p.x[j], by = p.y[b] - p.y[j], turn = (ax * by - ay * bx) * way;
    p[turn > 0 ? "under" : "over"][j] = (0.6 * ((Math.hypot(ax, ay) + Math.hypot(bx, by)) / 2) ** 3) / Math.max(1e-6, Math.abs(turn));
  }
  return p;
}
function stroke(g, p, w, style, dy = 0) {
  g.beginPath();
  g.moveTo(p.x[0], p.y[0] + dy);
  for (let j = 1; j <= p.n; j++) g.lineTo(p.x[j], p.y[j] + dy);
  g.lineWidth = w;
  g.strokeStyle = style;
  g.stroke();
}
function body(g, p, w, colour, depth) {
  stroke(g, p, w + 6, rgb(C.shade, C.deep * 0.35), 4 + depth);              // a soft shadow without a blur
  stroke(g, p, w + 1, rgb(C.shade, C.deep * 0.7), 3 + depth);
  stroke(g, p, w, rgb(colour));
  if (w > 2.4) stroke(g, p, 1, C.night ? "rgba(255,255,255,.24)" : "rgba(255,255,255,.38)", -w * 0.24);
}
/** A plug whose tip points along dir (1 right, -1 left) and touches x. `out`: it isn't in a socket, so its metal shows. */
function plug(g, x, y, dir, colour, out, big) {
  const box = (a, w, h, r, style) => { g.beginPath(); g.roundRect(dir > 0 ? x - a - w : x + a, y - h / 2, w, h, r); g.fillStyle = style; g.fill(); }, o = out ? 7 : -2;
  if (out) box(0, 8, 3.2, 1.6, rgb(C.metal));
  box(o, 3.5, 7 * big, 1, rgb(C.metal));
  box(o + 3.5, 13 * big + 1, 9 * big + 2, 3, rgb(C.shade, C.deep * 0.8));
  box(o + 3.5, 13 * big, 9 * big, 2.5, rgb(colour));
}
const LENGTH = { in: 13, out: 22 };    // how much of a plug sticks out of its end of the cord

/* ---------- Voices riding a cord ---------- */
const pace = (long) => Math.max(SPEED, long / 2.6);           // a long cord to the desk doesn't make a voice late
/** The customer: a smooth ribbon under the cord. `back`: it travels from the far end to the near one. */
function ribbon(g, p, v, t, back, size, w, colour, glow, fade) {
  const long = p.s[p.n], speed = pace(long), T = t - LATE, h = new Float32Array(p.n + 1);
  let any = false;
  for (let j = 0; j <= p.n; j++) {
    const s = p.s[j], a = soft(v, T - (back ? long - s : s) / speed);
    h[j] = Math.min(p.under[j], a * size * smooth(Math.min(s, long - s) / fade));
    if (h[j] > 0.5) any = true;
  }
  if (!any) return;
  const shape = (more) => {
    g.beginPath();
    for (let j = 0; j <= p.n; j++) { const d = w / 2 + 1; g[j ? "lineTo" : "moveTo"](p.x[j] + p.nx[j] * d, p.y[j] + p.ny[j] * d); }
    for (let j = p.n; j >= 0; j--) { const d = w / 2 + 1 + h[j] + (h[j] > 0.5 ? more : 0); g.lineTo(p.x[j] + p.nx[j] * d, p.y[j] + p.ny[j] * d); }
  };
  if (glow) { shape(4); g.fillStyle = rgb(colour, 0.16); g.fill(); }
  shape(0);
  g.fillStyle = rgb(colour);
  g.fill();
}
/** Our side: a bar for every moment of speech, above the cord. */
function bars(g, p, v, t, back, size, w, colour, glow, fade) {
  const long = p.s[p.n], speed = pace(long), every = GAP / speed, T = t - LATE, last = Math.floor(T / every), d = w / 2 + 2;
  let any = false, j = back ? p.n - 1 : 0;
  g.beginPath();
  for (let k = last; ; k--) {
    const run = (T - k * every) * speed, s = back ? long - run : run;
    if (s < 0 || s > long) break;
    while (back && j > 0 && p.s[j] > s) j--;
    while (!back && j < p.n - 1 && p.s[j + 1] < s) j++;
    const a = loud(v, "a", k * every);
    if (a < 0.03) continue;
    const high = Math.min(p.over[j], a * size * grain[((k % 64) + 64) % 64] * smooth(Math.min(s, long - s) / fade));
    if (high < 0.8) continue;
    const f = (s - p.s[j]) / (p.s[j + 1] - p.s[j] || 1), x = lerp(p.x[j], p.x[j + 1], f), y = lerp(p.y[j], p.y[j + 1], f), nx = p.nx[j], ny = p.ny[j];
    g.moveTo(x - nx * d, y - ny * d);
    g.lineTo(x - nx * (d + high), y - ny * (d + high));
    any = true;
  }
  if (!any) return;
  g.lineCap = "butt";                                        // round ends cost twice the time and can't be seen at this size
  if (glow) { g.lineWidth = 6; g.strokeStyle = rgb(colour, 0.16); g.stroke(); }
  g.lineWidth = 2.7;
  g.strokeStyle = rgb(colour);
  g.stroke();
  g.lineCap = "round";
}

/* ---------- Everything on the canvas ---------- */
function picture(canvases, board) {
  const sheet = (c) => ({ c, g: c.getContext("2d"), x: 0 }), [left, right] = canvases.map((c) => ({ ...sheet(c), rest: sheet(document.createElement("canvas")), shown: "" }));
  const ends = new Map();              // call id -> {left, right, you}: every cord with its plug, moving or at rest
  let dpr = 1, began = now(), seats = new Map(), at = {};

  /** Where the plates, the strips and the people are. */
  function measure(places) {
    const b = board.getBoundingClientRect(), box = (el) => { const r = el.getBoundingClientRect(); return { l: r.left - b.left, r: r.right - b.left, t: r.top - b.top, b: r.bottom - b.top, y: (r.top + r.bottom) / 2 - b.top }; };
    const plates = {}, strips = [...board.querySelectorAll(".rows > .strip")], find = (q) => { const el = board.querySelector(q); return el && box(el); };
    for (const el of board.querySelectorAll(".group")) plates[el.dataset.agent] = box(el.querySelector(".agent"));
    seats = new Map();
    places.forEach((p, i) => { if (p.call && strips[i]) seats.set(p.call, { ...box(strips[i]), agent: (S.live[p.call] || S.dialing[p.call] || S.ended.find((e) => e.id === p.call))?.agent_id }); });
    // Every cord has its own socket in the agent's plate, as level with its strip as there is room. Those that go to a neighbour's strip are at that end.
    for (const [agent, plate] of Object.entries(plates)) {
      const all = [...seats.values()].filter((s) => s.agent === agent), up = all.filter((s) => s.y < plate.t), down = all.filter((s) => s.y > plate.b), mid = (plate.t + plate.b) / 2, half = mid - plate.t - 10;
      const span = Math.max(1, ...all.filter((s) => s.y > plate.t && s.y < plate.b).map((s) => Math.abs(s.y - mid))), a = Math.max(-span * 0.86, up.length * 11 - half), b = Math.min(span * 0.86, half - down.length * 11);
      for (const s of all) s.socket = mid + a + ((b - a) * (s.y - mid + span)) / span / 2;
      up.forEach((s, i) => { s.socket = plate.t + 10 + i * 11; });
      down.forEach((s, i) => { s.socket = plate.b - 10 - (down.length - 1 - i) * 11; });
    }
    const row = strips[0] ? box(strips[0]) : { t: 0, b: 36, l: 0, r: 0 };
    at = { plates, row: row.b - row.t, left: Object.values(plates)[0]?.r ?? 0, sx: row.l, ex: row.r, desk: find(".desk"), bell: find(".desk .bell"), you: find(".desk .you"),
      people: Object.fromEntries([...board.querySelectorAll("[data-desk]")].map((el) => [el.dataset.desk, box(el)])) };
    dpr = Math.min(2, devicePixelRatio || 1);
    for (const [pane, from, to] of [[left, at.left - 4, at.sx + 8], [right, at.ex - 8, (at.desk?.l ?? at.ex) + 8]]) {
      const x = Math.floor(from / 4) * 4, w = Math.round((Math.ceil(to / 4) * 4 - x) * dpr), h = Math.round(Math.ceil(b.height / 4) * 4 * dpr);        // in steps of four, so that the picture stays sharp on a screen at 125 %
      pane.x = pane.rest.x = x;
      if (w !== pane.c.width || h !== pane.c.height) { pane.c.width = pane.rest.c.width = w; pane.c.height = pane.rest.c.height = h; pane.shown = ""; }
      Object.assign(pane.c.style, { left: x + "px", width: w / dpr + "px", height: h / dpr + "px" });
    }
  }

  /* A plug on a spring. It overshoots a little, like something with weight. */
  function pull(p, x, y, a, dt) {
    if (calm.matches || p.x == null) { Object.assign(p, { x, y, a, vx: 0, vy: 0 }); return; }
    for (let left = Math.min(dt, 0.1); left > 0; left -= 0.008) {
      const h = Math.min(left, 0.008);
      p.vx += ((x - p.x) * 130 - p.vx * 17) * h;
      p.vy += ((y - p.y) * 130 - p.vy * 17) * h;
      p.x += p.vx * h;
      p.y += p.vy * h;
    }
    p.a += (a - p.a) * Math.min(1, dt * 7);
    if (Math.abs(x - p.x) + Math.abs(y - p.y) < 0.3 && Math.abs(p.vx) + Math.abs(p.vy) < 3) { p.x = x; p.y = y; p.vx = p.vy = 0; }
    if (Math.abs(a - p.a) < 0.02) p.a = a;
  }

  /** What every cord looks like now. Those that are at rest go on the layer. */
  function lay(t, dt) {
    const list = [], dt2 = Math.min(1, dt * 3.5);
    let i = 0;
    for (const [id, seat] of seats) {
      const c = S.live[id], d = S.dialing[id], k = ends.get(id) || ends.set(id, { left: {}, right: {}, you: {} }).get(id), agent = (c || d)?.agent_id || k.agent, plate = at.plates[agent] || Object.values(at.plates)[0];
      if (!plate || (!c && !d && k.left.x == null)) { ends.delete(id); continue; }
      k.agent = agent;
      const mine = S.mine?.id === id && S.mine.as === "person", ring = c?.transfer?.status, person = !!c && (c.person || mine || ring === "connecting"), open = S.open === id;
      const urgent = c?.needs?.level === 2, strong = !!c && (open || urgent || !!person), heat = c ? (c.score ?? 32) / 100 : 0.15;
      k.heat = calm.matches || k.heat == null ? heat : Math.abs(heat - k.heat) < 0.01 ? heat : k.heat + (heat - k.heat) * dt2;
      k.glow = calm.matches || k.glow == null ? +strong : Math.abs(strong - k.glow) < 0.02 ? +strong : k.glow + (strong - k.glow) * Math.min(1, dt2 * 1.4);
      const aim = clamp(seat.socket ?? seat.y, plate.t + 6, plate.b - 6), ay = (k.ay = calm.matches || k.ay == null || Math.abs(aim - k.ay) < 0.4 ? aim : k.ay + (aim - k.ay) * Math.min(1, dt * 9));
      const warm = smooth((k.heat - 0.32) / 0.5), w = lerp(lerp(2, 3.2, warm), 4.6, k.glow), colour = mix(C.cord, C["cord-hot"], Math.max(k.glow, warm * 0.55));
      const big = clamp(at.row / 38, 0.8, 1.15), body2 = mix(C.plug, C["cord-hot"], Math.max(k.glow, warm * 0.4)), slack = at.row * 0.95 * (1 - k.heat) ** 1.5;
      const dress = { id, c, k, w, colour, plugged: body2, big, strong, open, warm, seat, delay: 0.05 * i++ };

      // From the agent. It lets go when a person has the call, when the call is over, or when they never want to be called again.
      const L = k.left, dial = !c && !!d, hold = dial || (c && !person), leaving = c?.stage === "ending", x0 = plate.r + LENGTH.in * big;
      if (L.x == null) Object.assign(L, calm.matches ? {} : { x: plate.r + 24, y: ay, a: 1, vx: 0, vy: 0 });
      if (t - began >= dress.delay || calm.matches) {
        if (hold) pull(L, dial ? seat.l - 40 + (calm.matches ? 0 : Math.sin(t * 1.7 + ay) * 2.4) : leaving ? seat.l - 8 : seat.l, seat.y + (dial ? 2 : 0), 1, dt);
        else pull(L, plate.r + 34, ay + 34, 0, dt);
      }
      const out = dial || !hold || leaving, loose = clamp((seat.l - L.x) / 160, 0, 1), sag = (dial ? at.row * 0.5 : slack) + loose * 20;
      if (L.a > 0.01) list.push({ ...dress, side: "left", a: L.a, ay, x0: plate.r, end: L, out, moving: dial || ay !== aim || L.vx || L.vy || L.a !== 1 || k.heat !== heat || k.glow !== +strong || L.x !== (leaving ? seat.l - 8 : seat.l),
        voice: !!c && hold, ours: C.agent, sag, line: () => hang(x0, ay, L.x - (out ? LENGTH.out : LENGTH.in) * big, L.y, sag, dial ? 0 : smooth((k.heat - 0.5) / 0.35)) });

      // To a person: whoever has the call, the ringing desk, or just a plug held out while nobody comes.
      const R = k.right, who = person && !mine && S.desks.find((x) => x.on_call === id || x.name === (c.person || c.transfer?.by)), to = mine ? at.you : who ? at.people[who.id] || at.bell : ring === "ringing" ? at.people[S.desks.find((x) => x.name === c.transfer.to)?.id] || at.bell : null;
      if (at.desk && (person || ring === "ringing" || urgent || R.x != null)) {
        if (R.x == null) Object.assign(R, calm.matches ? {} : { x: seat.r + 10, y: seat.y, a: 0, vx: 0, vy: 0 });
        if (to) pull(R, at.desk.l, to.y, 1, dt); else if (urgent) pull(R, seat.r + 42 + (calm.matches ? 0 : Math.sin(t * 2.4) * 3), seat.y + 5, 1, dt); else pull(R, seat.r + 16, seat.y, 0, dt);
        if (R.a > 0.01) list.push({ ...dress, side: "right", a: R.a, end: R, out: !to, moving: !to || R.vx || R.vy || R.a !== 1 || k.glow !== +strong || k.heat !== heat, ringing: ring === "ringing" && !!to, voice: !!person, ours: C.person, strong: true, from: seat.y, to: to?.y,
          line: () => { const x0 = seat.r + LENGTH.in * big, x1 = Math.max(x0 + 4, R.x - (to ? LENGTH.in : LENGTH.out) * big); return to ? reach(x0, seat.y, x1, R.y, k.lane) : hang(x0, seat.y, x1, R.y, 3, 0); } });
        else if (!urgent && !to) R.x = null;
      }

      // To you: listening in, or playing the customer. While you count down it is on its way.
      const Y = k.you, hears = S.hearing?.id === id, plays = S.mine?.id === id && !mine, comes = S.count?.id === id;
      if (at.you && (hears || plays || comes || Y.x != null)) {
        if (Y.x == null) Object.assign(Y, calm.matches ? {} : { x: at.desk.l - 24, y: at.you.y, a: 0, vx: 0, vy: 0 });
        const way = comes ? { 3: 0.25, 2: 0.5, 1: 0.78 }[S.count.left] ?? 0.1 : 1;
        if (hears || plays || comes) pull(Y, lerp(at.desk.l - 30, seat.r, way), lerp(at.you.y, seat.y + (to || urgent ? 8 : 0), way), 1, dt); else pull(Y, at.desk.l - 24, at.you.y, 0, dt);
        if (Y.a > 0.01) list.push({ ...dress, side: "you", a: Y.a, w: hears ? 2.6 : 4.2, colour: C.person, plugged: C.person, strong: plays, end: Y, out: comes, moving: comes || Y.vx || Y.vy || Y.a !== 1, voice: hears || plays, ours: C.agent, from: Y.y, to: at.you.y,
          line: () => reach(at.desk.l - LENGTH.in * big, at.you.y, Y.x + (comes ? LENGTH.out : LENGTH.in) * big, Y.y, -k.lane2) });
        else if (!hears && !plays && !comes) Y.x = null;
      }
    }
    for (const id of ends.keys()) if (!seats.has(id)) ends.delete(id);
    // Cords to the desk run side by side: first those that go up, from the highest strip on, then those that go down, from the lowest.
    const wires = list.filter((o) => o.to != null), rank = (o) => (o.to < o.from ? o.from : 1e5 - o.from);
    wires.sort((a, b) => rank(a) - rank(b)).forEach((o, i) => {
      const name = o.side === "you" ? "lane2" : "lane", aim = wires.length > 1 ? (2 * i) / (wires.length - 1) - 1 : 0;
      if (calm.matches || o.k[name] == null || Math.abs(aim - o.k[name]) < 0.01) o.k[name] = aim; else { o.k[name] += (aim - o.k[name]) * Math.min(1, dt * 5); o.moving = true; }
    });
    return list.sort((a, b) => a.strong - b.strong);
  }

  const clear = ({ c, g, x }) => { g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, c.width, c.height); g.setTransform(dpr, 0, 0, dpr, -x * dpr, 0); g.lineCap = "round"; };
  function paint(g, o) {
    const p = (o.path = o.line());
    g.globalAlpha = o.a;
    if (o.strong && C.night) { stroke(g, p, o.w + 11, rgb(C["cord-hot"], 0.05)); stroke(g, p, o.w + 5, rgb(C["cord-hot"], 0.07)); }
    body(g, p, o.w, o.colour, (o.sag || 0) * 0.12);
    if (o.side === "left") plug(g, o.x0, o.ay, -1, o.plugged, false, o.big);
    if (o.side === "right") plug(g, o.seat.r, o.seat.y, -1, o.plugged, false, o.big);
    if (o.side === "you") { plug(g, at.desk.l, at.you.y, 1, o.plugged, false, o.big); plug(g, o.end.x, o.end.y, -1, o.plugged, o.out, o.big); }
    else plug(g, o.end.x, o.end.y, 1, o.plugged, o.out, o.big);
    g.globalAlpha = 1;
  }

  function sound(g, o, t) {
    const v = voicesOf(o.id), p = o.path;
    if (!o.voice || !v) return;
    const f = o.strong ? 1 : 0.42 + 0.34 * o.warm, tone = (c) => mix(C.board, c, 0.5 + 0.5 * f), size = at.row * lerp(0.36, 0.56, f), glow = o.strong && C.night, inward = o.side === "left";
    if (calm.matches) {
      const who = v.who === "customer" ? [C.customer, 1] : v.who === "us" ? [o.ours, -1] : null;
      if (who) stroke(g, p, 3, rgb(tone(who[0])), who[1] * (o.w / 2 + 3.5));
      return;
    }
    // On the left the customer is at the far end. On the right the person is, unless you are the one who is only listening.
    const small = o.side === "you" ? 0.7 : 1, fade = inward ? 16 : 26;
    ribbon(g, p, v, t, inward || (o.side === "you" && S.hearing?.id === o.id), size * small, o.w, tone(C.customer), glow, fade);
    bars(g, p, v, t, !inward, size * small, o.w, tone(o.side === "right" && C.night ? [255, 255, 255] : o.ours), glow, fade);
  }

  function extras(g, o, t) {
    if (o.side === "left" && !o.c) for (let k = 0; k < 3; k++) {              // a phone that rings
      const p = calm.matches ? 0.3 + k * 0.25 : (t * 0.55 + k / 3) % 1;
      g.beginPath();
      g.arc(o.seat.l - 1, o.seat.y, 4 + p * 16, Math.PI * 0.68, Math.PI * 1.32);
      g.lineWidth = 1.7;
      g.strokeStyle = rgb(C["ink-2"], (1 - p) * 0.8);
      g.stroke();
    }
    if (o.side === "left" && o.voice && voicesOf(o.id)?.who === "thinking") for (let k = 0; k < 3; k++) {
      const j = Math.min(o.path.n, 4 + k * 3), p = calm.matches ? 0.6 : 0.5 + 0.5 * Math.sin(t * 4.4 - k * 1.1);
      g.beginPath();
      g.arc(o.path.x[j], o.path.y[j], 2.6 + p * 1.5, 0, 7);
      g.fillStyle = rgb(C.agent, 0.5 + 0.5 * p);
      g.fill();
    }
    if (o.ringing) {
      g.setLineDash([9, 12]);
      g.lineDashOffset = calm.matches ? 0 : -t * 58;
      stroke(g, o.path, o.w + 1.6, rgb(C.waiting));
      g.setLineDash([]);
      for (let k = 0; k < 2; k++) {
        const p = calm.matches ? 0.4 : (t * 0.8 + k / 2) % 1;
        g.beginPath();
        g.arc(o.end.x, o.end.y, 5 + p * 18, Math.PI * 0.62, Math.PI * 1.38);
        g.lineWidth = 2;
        g.strokeStyle = rgb(C.waiting, 1 - p);
        g.stroke();
      }
    }
  }

  function draw(t, dt) {
    const all = lay(t, dt);
    for (const pane of [left, right]) {
      const mine = all.filter((o) => (o.side === "left") === (pane === left)), still = mine.filter((o) => !o.moving), g = pane.g;
      if (!mine.length && pane.bare) continue;
      pane.bare = !mine.length;
      const looks = still.map((o) => [o.id, o.side, o.end.x, o.end.y, o.ay, o.x0, o.w.toFixed(1), o.colour.map(Math.round), o.sag?.toFixed(1), o.out, o.k.lane, o.k.lane2].join()).join(";");
      if (looks !== pane.shown) {
        pane.shown = looks;
        clear(pane.rest);
        for (const o of still) { paint(pane.rest.g, o); o.end.path = o.path; }
      }
      clear(pane);
      if (still.length) g.drawImage(pane.rest.c, pane.x, 0, pane.c.width / dpr, pane.c.height / dpr);
      for (const o of mine) if (o.moving) paint(g, o); else o.path = o.end.path;
      for (const o of mine) { g.globalAlpha = o.a; sound(g, o, t); extras(g, o, t); g.globalAlpha = 1; }
    }
  }

  const repaint = () => { colours(); left.shown = right.shown = ""; };
  colours();
  addEventListener("themechange", repaint);
  const off = onBeat((dt) => left.c.width > 8 && draw(now(), dt));
  return { measure, stop() { off(); removeEventListener("themechange", repaint); } };
}

export function Cords({ board, places }) {
  const left = useRef(), right = useRef(), drawn = useRef(), seats = useRef(places), desks = use((s) => s.desks);
  seats.current = places;
  useLayoutEffect(() => {
    drawn.current = picture([left.current, right.current], board.current);
    const watch = new ResizeObserver(() => drawn.current.measure(seats.current));
    for (const el of [board.current, ...board.current.querySelectorAll(".groups, .desk")]) watch.observe(el);
    return () => { watch.disconnect(); drawn.current.stop(); };
  }, []);
  useLayoutEffect(() => { const look = requestAnimationFrame(() => drawn.current.measure(seats.current)); return () => cancelAnimationFrame(look); }, [places, desks]);
  return [left, right].map((ref) => html`<canvas class="cords" ref=${ref} aria-hidden="true"></canvas>`);
}
