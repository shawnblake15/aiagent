// The whole call at a glance, under the tape: how interested they were from the start until now, and what happened when. The words above
// the line say what was going on until the next words. Click or drag to go to that moment on the tape; the light part is what the tape shows.
import { html, S, now, useRef, useState, useLayoutEffect, useTick, mmss, moment } from "../parts.js";

const ruler = document.createElement("canvas").getContext("2d");
const wide = (text) => { ruler.font = '400 13px "FiraGO", "Segoe UI", sans-serif'; return ruler.measureText(text).width + 2; };

/** The words that fit, the newest first: each at its moment, cut short where the next words begin. */
function label(marks, x, w) {
  const out = [];
  let room = w;
  for (const m of [...marks].reverse()) {
    const need = wide(m.words), at = x(m.t), left = Math.min(at, room - need);
    if (left >= at - (out.length ? 8 : 400) && left >= 0) out.push({ m, left, width: need });
    else if (room - at > 74) out.push({ m, left: at, width: room - at });
    else continue;
    room = out.at(-1).left - 14;
  }
  return out;
}

export function Moments({ call, live, end, frame, seek }) {
  const box = useRef(), view = useRef(), [size, setSize] = useState(null), [, again] = useState(0);
  useTick(() => live && again(Math.floor(now())));
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([e]) => setSize({ w: e.contentRect.width, h: e.contentRect.height }));
    watch.observe(box.current);
    return () => watch.disconnect();
  }, []);
  const lasts = (live ? now() : end) - call.started, long = Math.max(40, lasts), w = (size?.w || 0) - 34, top = 19, h = (size?.h || 0) - top - 5;
  const x = (t) => (Math.min(t, long) / long) * w, y = (v) => top + (1 - v / 100) * h;
  useLayoutEffect(() => {
    frame.current = (from, to) => { const el = view.current; if (el) el.style.transform = `translateX(${x(Math.max(0, from)).toFixed(1)}px) scaleX(${(Math.max(6, x(to) - x(Math.max(0, from))) / 100).toFixed(3)})`; };
  });
  const marks = call.marks.map((m) => ({ ...m, words: moment(m, S.desk.name || S.me.name) })), scores = marks.filter((m) => m.kind === "interest"), score = call.score ?? scores.at(-1)?.value;
  const at = (t) => scores.findLast((m) => m.t <= t)?.value ?? scores[0]?.value ?? 40;          // how interested they were when something happened
  const line = [...scores.map((m) => [x(m.t), y(m.value)]), ...(scores.length ? [[x(lasts), y(score)]] : [])];
  const to = (e) => { const r = box.current.getBoundingClientRect(); seek(Math.max(0, Math.min(long, ((e.clientX - r.left) / w) * long))); };
  const keys = (e) => { const d = { ArrowLeft: -5, ArrowRight: 5, Home: -1e6, End: 1e6 }[e.key]; if (d) { e.preventDefault(); e.stopPropagation(); spot.current = Math.max(0, Math.min(long, (spot.current ?? long) + d)); seek(spot.current); again((n) => n + 0.001); } }, spot = useRef();
  return html`<div class="moments" ref=${box} role="slider" tabindex="0" aria-label="Interest during the call" aria-valuemin="0" aria-valuemax=${Math.round(long)} aria-valuenow=${Math.round(spot.current ?? long)}
      aria-valuetext=${`${mmss(spot.current ?? long)} of ${mmss(long)}${score == null ? "" : `, interest ${score}`}`} onKeyDown=${keys}
      onPointerDown=${(e) => { e.currentTarget.setPointerCapture(e.pointerId); to(e); }} onPointerMove=${(e) => e.currentTarget.hasPointerCapture(e.pointerId) && to(e)}>
    ${scores.length > 0 && html`<i class="view" ref=${view}></i>`}
    ${size && w > 60 && html`${scores.length ? html`<svg width=${size.w} height=${size.h} aria-hidden="true">
        <line x1="0" x2=${w} y1=${y(0)} y2=${y(0)} class="floor-line" />
        <path d=${`M${line.map((p) => p.map((n) => n.toFixed(1)).join(" ")).join("L")}`} class="curve" />
        <circle cx=${x(lasts)} cy=${y(score)} r="4" class="now" /><text x=${x(lasts) + 9} y=${Math.max(12, y(score) + 5)}>${score}</text></svg>` : live && !marks.length && html`<p class="empty-line">The first impression comes after a few words</p>`}
      ${marks.map((m) => html`<i class=${"mark " + m.kind} style=${{ left: x(m.t) + "px", top: y(m.value ?? at(m.t)) + "px" }} data-tip=${`${[m.words, m.value != null && `Interest ${m.value}`].filter(Boolean).join(". ")}, at ${mmss(m.t)}`}></i>`)}
      ${label(marks.filter((m) => m.text), x, w).map(({ m, left, width }) => html`<span class="cut" style=${{ left: left + "px", width: width + "px" }}>${m.words}</span>`)}`}</div>`;
}
