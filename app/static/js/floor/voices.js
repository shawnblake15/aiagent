// How loud both sides of every call are, and who is talking. The levels arrive ten times a second and never go through the store:
// the cords and the tape read them with loud(), and the words on a strip change only when somebody else starts to talk.
import { S, on, now, useReducer, useEffect } from "../parts.js";

export const STEP = 0.1;
const all = new Map(), gone = [];     // call id -> its voices
export const voicesOf = (id) => all.get(id);

/* ---------- Levels ---------- */
// The server says how loud it seems to an ear (decibels). Raised to a power it moves like a voice again.
const AMP = Float32Array.from({ length: 101 }, (_, v) => (v < 20 ? 0 : Math.min(1, 1.25 * (v / 100) ** 3.4)));

function put(v, i, c, a) {
  if (i >= v.c.length) for (const side of ["c", "a"]) { const more = new Uint8Array(i * 2); more.set(v[side]); v[side] = more; }
  v.c[i] = c;
  v.a[i] = a;
  v.n = Math.max(v.n, i + 1);
}

/** A call comes with the last minute and a half of its levels. They end now. */
function take(call) {
  const { c = [], a = [] } = call.trace || {}, t = now();
  const v = all.get(call.id) || { began: t - c.length * STEP, n: 0, c: new Uint8Array(1200), a: new Uint8Array(1200), who: "quiet", since: t, next: "", nextAt: t, turnAt: null };
  const from = Math.max(0, Math.round((t - v.began) / STEP) - c.length);
  c.forEach((_, i) => put(v, from + i, c[i], a[i]));
  if (!all.has(call.id) && c.length) {                       // who had the word before we came
    let i = c.length - 1;
    while (i > 0 && a[i] < 50) i--;
    v.turnAt = v.began + i * STEP;
  }
  all.set(call.id, v);
  return v;
}
on("loaded", () => Object.values(S.live).forEach(take));

on("levels", ({ calls }) => {
  const t = now();
  for (const id in calls) {
    const call = S.live[id];
    if (!call) continue;
    const v = all.get(id) || take(call), [c, a] = calls[id], late = (t - v.began) / STEP - v.n;
    if (late > 15) put(v, Math.round((t - v.began) / STEP), c, a);         // the connection had a gap: silence in between
    else if (late > -2) { put(v, v.n, c, a); if (late > 2) put(v, v.n, c, a); }        // and never let the two clocks drift apart
    listen(call, v, c, a, t);
  }
});
on("call_ended", ({ call_id }) => { gone.push(call_id); if (gone.length > 30) all.delete(gone.shift()); });

/** How loud one side ("c" customer, "a" us) was at a moment on the server's clock: 0 to 1, smooth between two levels. */
export function loud(v, side, t) {
  const x = (t - v.began) / STEP, i = Math.floor(x), row = v[side], f = x - i;
  if (i < 0 || i >= v.n) return 0;
  const here = AMP[row[i]];
  return i + 1 < v.n ? here + (AMP[row[i + 1]] - here) * f * f * (3 - 2 * f) : here;
}
/** The same without its sharp corners, for the customer's ribbon. */
export const soft = (v, t) => (loud(v, "c", t - 0.08) + 2 * loud(v, "c", t) + loud(v, "c", t + 0.08)) / 4;

/* ---------- Who is talking: "customer", "us", "thinking" or "quiet" ---------- */
const PATIENCE = { customer: 0.3, us: 0.3, thinking: 0.7, quiet: 1.4 };      // seconds before it counts, so that a short "mm-hm" changes nothing
const watching = new Map();

function listen(call, v, c, a, t) {
  let who;
  if (call.mode === "bridged" || call.mode === "connecting") {               // two people: only their voices tell
    v.ec = Math.max(c, (v.ec || 0) * 0.82);
    v.ea = Math.max(a, (v.ea || 0) * 0.82);
    who = Math.max(v.ec, v.ea) < 42 ? "quiet" : v.ec > v.ea ? "customer" : "us";
  } else who = { hearing: "customer", speaking: "us", thinking: "thinking" }[call.state] || "quiet";
  if (who !== v.next) { v.next = who; v.nextAt = t; }
  if (who === v.who || t - v.nextAt < PATIENCE[who] || t - v.since < 0.6) return;
  if (who === "us") v.turnAt = null;
  if (who === "customer") v.turnAt ??= v.nextAt;             // they have the word since then, pauses included
  v.who = who;
  v.since = v.nextAt;
  watching.get(call.id)?.forEach((fn) => fn());
}
/** {who, since, turnAt} of a call. The component renders again when somebody else starts to talk. */
export function useSpeaker(id) {
  const [, again] = useReducer((n) => n + 1, 0);
  useEffect(() => {
    const mine = watching.get(id) || watching.set(id, new Set()).get(id);
    mine.add(again);
    return () => { mine.delete(again); if (!mine.size) watching.delete(id); };
  }, [id]);
  return all.get(id) || { who: "quiet", since: now(), turnAt: null };
}
