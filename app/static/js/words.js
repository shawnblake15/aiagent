// How things are said: times, lengths, amounts, and the words for stages, outcomes and statuses. One place, so every page says them the same way.

export const first = (name) => (name || "").trim().split(/\s+/)[0] || "";
export const num = (n) => Math.round(n || 0).toLocaleString("en-US");
export const count = (n, one, many = one + "s") => `${num(n)} ${n === 1 ? one : many}`;                    // "1 call", "1,240 calls"
export const list = (words) => (words.length < 2 ? words.join("") : words.slice(0, -1).join(", ") + " and " + words.at(-1));
export const seconds = (ms) => (ms / 1000).toFixed(2) + " s";                                               // reply times: "0.64 s"
export const capital = (text) => (text ? text[0].toUpperCase() + text.slice(1) : "");

/** A length as a clock: 2:27, or 1:02:27 */
export function mmss(s) {
  s = Math.max(0, Math.floor(s || 0));
  const two = (n) => String(n).padStart(2, "0"), h = Math.floor(s / 3600);
  return h ? `${h}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}` : `${Math.floor(s / 60)}:${two(s % 60)}`;
}

const at = (d) => d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());

/** The time of day: "4:30 PM" */
export const clock = (ts) => at(new Date(ts * 1000));

/** A day: "today", "tomorrow", "Monday", "last Monday", "Dec 12", "Dec 12, 2025" */
export function day(ts) {
  const d = new Date(ts * 1000), today = midnight(new Date()), off = Math.round((midnight(d) - today) / 864e5);
  if (off === 0) return "today";
  if (off === 1) return "tomorrow";
  if (off === -1) return "yesterday";
  if (off > 1 && off < 7) return d.toLocaleDateString("en-US", { weekday: "long" });
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", ...(d.getFullYear() !== today.getFullYear() && { year: "numeric" }) });
}

/** A moment, past or coming: "tomorrow at 4:30 PM", "Dec 12 at 9:05 AM" */
export const when = (ts) => `${day(ts)} at ${clock(ts)}`;

/** How long ago, while that is how people say it; after that, the moment: "2 min ago", "yesterday at 4:30 PM" */
export function ago(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 6 * 3600) return `${Math.round(s / 3600)} h ago`;
  return when(ts);
}

export const STAGE = {
  opening: "Saying hello", discovery: "Asking questions", interested: "Interested", objection: "Has doubts",
  ready_for_specialist: "Ready for a specialist", closing: "Agreeing a next step", ending: "Saying goodbye",
};
export const OUTCOME = {            // what came out of a call
  live: "On the phone", pending: "Summary on its way", transferred: "Handed over", interested: "Interested", callback: "Wants a call back",
  not_interested: "Not interested", do_not_call: "Do not call again", voicemail: "Voicemail", wrong_number: "Wrong number",
  no_response: "Nobody spoke", no_answer: "No answer", busy: "Line was busy", failed: "Could not be called", canceled: "Stopped while ringing", other: "Something else",
};
export const STATUS = {             // where a lead stands
  new: "New", calling: "On a call", interested: "Interested", transferred: "Handed over", callback: "Call back", contacted: "Contacted",
  no_answer: "No answer", busy: "Line was busy", voicemail: "Voicemail", failed: "Could not be called", not_interested: "Not interested",
  won: "Won", lost: "Lost", wrong_number: "Wrong number", do_not_call: "Do not call",
};
export const DISPOSITION = { won: "Won", follow_up: "Follow up", lost: "Lost" };

/** What came out of a call, in a few words, from a CallBrief: "Callback tomorrow at 4:30" */
export function result(call) {
  if (call.disposition) return DISPOSITION[call.disposition] || capital(call.disposition);
  if (call.outcome === "callback" && call.callback_at) return "Callback " + call.callback_at.replace(/^(on|at) /i, "");
  if (call.outcome === "transferred" && call.transferred_to) return "Talked to " + call.transferred_to;
  return OUTCOME[call.outcome] || capital((call.outcome || "").replaceAll("_", " "));
}

/** What happened at a moment of a call, from a Mark (see api.md). `me`: your own name, for "You took over". */
export function moment({ kind, text }, me = "") {
  if (me && (text.startsWith(me + " ") || text.startsWith(me + ":"))) text = "You" + text.slice(me.length);
  if (kind === "note") text = text.replace(/^([^:]*): (.*)$/s, "$1 whispered “$2”");
  if (kind === "said") text = `Asked to say “${text}”`;
  return capital(text);
}
