// Everything a person can do to a live call, in one place, so that a strip, the desk and the shelf do exactly the same and say it with
// the same words. Whoever opens a microphone goes through takeOver(): permission first, then 3-2-1 with a way out, then the call.
import { S, set, api, say, oops, on, emit, now, first, countdown } from "../parts.js";
import { micReady, listen, takeCall } from "../audio.js";

const who = (c) => first(c?.lead_name) || "the customer";
export const post = (id, action, body = {}) => api("POST", `/api/live/${id}/${action}`, body);

/** Specialists who could pick up now, in the order of the desk. Somebody whose phone already rings for a call is not free. */
export function freePeople(s = S) {
  const called = new Set(s.ringing.map((id) => s.live[id]?.transfer?.to).filter(Boolean));
  return s.desks.filter((d) => d.available && !d.on_call && !called.has(d.name) && d.id !== s.client).sort((a, b) => a.name.localeCompare(b.name));
}

export async function handOver(id, person = null) {
  await post(id, "transfer", person ? { to: person.id } : {});
  say(`Ringing ${person ? person.name : "the desk"} for ${who(S.live[id])}`);
}
export async function stopRinging(id) {
  const c = S.live[id];
  await post(id, "cancel");
  say(`Stopped ringing. ${c.agent_name} carries on with ${who(c)}`);
}
export async function hangUp(id) {
  const c = S.live[id] || S.dialing[id];
  await post(id, "hangup");
  say(`Hung up with ${who(c)}`);
}

/* ---------- Listening in ---------- */
export function stopListening() {
  S.hearing?.stop();
  set({ hearing: null });
}
export function listenIn(id) {
  const same = S.hearing?.id === id;
  if (S.hearing) stopListening();
  if (same || !S.live[id]) return;
  if (S.mine) return say("You are on a call yourself. Give it back or hang up first, then listen in.", { wrong: true });
  const line = listen(id, { onEnded(problem) { if (S.hearing?.id === id) set({ hearing: null }); if (problem) say(problem, { wrong: true }); } });
  set({ hearing: { id, stop: line.stop } });
}

/* ---------- Taking a call yourself ---------- */
let round = 0, stop = null;            // a press on Cancel makes everything of its round void
export function cancelCount() {
  round++;
  stop?.();
  stop = null;
  set({ count: null });
}
export async function takeOver(id) {
  if (S.mine || S.count || !S.live[id]) return;
  const mine = ++round;
  set({ open: id, count: { id, left: null, cancel: cancelCount } });        // left: null while the browser asks for the microphone
  try {
    await micReady();
  } catch (error) {
    if (mine === round) cancelCount();
    throw error;
  }
  if (mine === round) stop = countdown((left) => set({ count: { id, left, cancel: cancelCount } }), () => goLive(id));
}
async function goLive(id) {
  const c = S.live[id], change = (fields) => { if (S.mine?.id === id) set({ mine: { ...S.mine, ...fields } }); };
  set({ count: null });
  if (!c) return;
  stopListening();
  const line = await takeCall(id, {
    take: true, client: S.client,
    onConnected: () => change({ connected: true, since: now() }),
    onLevel: (own, theirs) => emit("mic", { mine: own, theirs }),
    onTrouble: (trouble) => change({ trouble }),
    onEnded: (reason) => { if (S.mine?.id === id) set({ mine: null }); say(reason || "The call is over"); },
    onReturned: () => { if (S.mine?.id === id) set({ mine: null }); say(`${c.agent_name} has ${who(c)} again`); },
  }).catch(oops);
  if (line) set({ mine: { id, as: "person", since: now(), connected: false, muted: false, trouble: "", hangup: line.hangup, giveBack: line.giveBack,
    mute(on) { line.mute(on); change({ muted: on }); } } });
}

// The call can end, or somebody else can pick it up, while we count.
on("call_ended", ({ call_id }) => { if (S.count?.id === call_id) { cancelCount(); say("The call ended before you were on it"); } });
on("transfer_accepted", ({ call_id, by }) => { if (S.count?.id === call_id) { cancelCount(); say(`${by} was quicker and has the call`); } });
addEventListener("beforeunload", (e) => { if (S.mine) e.preventDefault(); });       // the browser asks before it closes a page you are talking on
