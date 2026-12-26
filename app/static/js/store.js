// The one source of truth. Loads /api/state, then follows /ws/events, and connects again by itself when the connection is lost.
//
//   use(s => s.live[id]?.score)        in a component: renders again only when what the function returns has changed
//   S.live[id]                         the same data anywhere else; never change it in place, use set({...})
//   on("levels", fn) -> off            the events themselves (api.md, /ws/events), for drawing and sounds
//   await api("POST", "/api/dial", {...})   throws an Error whose message is a sentence for the user; oops(error) shows it
//   say("Marcus has your note")        a short message at the bottom
//   go("leads", id, {q: "maria"})      another page; href() gives the same as an address, S.route is where we are
import { useLayoutEffect, useReducer, useRef } from "../vendor/preact.js";

const kept = (key, or) => { try { return JSON.parse(localStorage.getItem("switchboard." + key)) ?? or; } catch { return or; } };
export const keep = (key, value) => { try { localStorage.setItem("switchboard." + key, JSON.stringify(value)); } catch { /* private window */ } };

export const S = {
  phase: "starting",                 // "starting" | "login" | "on"
  online: true,                      // false: the connection is lost, so what the page shows is old
  route: null,                       // {page, id, q}
  client: "",                        // our number on /ws/events, needed to pick up a call
  // from /api/state, see api.md
  me: null, ready: false, max_calls: 8, company: "", desks: [], health: null, agents: [], voices: [], settings: {}, lead_statuses: [],
  knowledge_max: 6000, phone: null, lan: null, campaign: null, today: null, my_calls: [], callbacks: [],
  live: {},                          // call id -> LiveFull, plus: partial (what the customer is saying right now), partialAt, murmurs [{t, kind}]
  dialing: {},                       // call id -> Dialing
  ringing: [],                       // ids of the calls whose desk rings, longest first
  ended: [],                         // the last 30 finished calls, newest first: {id, at, name, agent_id, call?, brief?, reason?, status?}
  lists: 0,                          // goes up when leads were changed somewhere else: load them again if you show them
  // this page
  desk: { available: false, name: kept("desk", "") },      // how we take part at the desk, see announce()
  open: undefined,                   // the call on the shelf; null when somebody has closed it
  mine: null,                        // the call our own microphone is on: {id, as: "person"|"customer", since, muted, mute(on), hangup(), giveBack?()}
  hearing: null,                     // the call we listen in on: {id, stop()}
  count: null,                       // before our microphone opens: {id, left: 3|2|1, cancel()}
  talk: null,                        // {agentId, leadId}: the dialog for talking to an agent is open
  tuning: null,                      // the agent whose sound is being set on the floor
  whisper: null,                     // the call whose whisper line wants the cursor
  question: null,                    // see ask() in parts.js
  sound: kept("sound", true),        // the short sound when somebody has waited 40 s
  theme: kept("theme", null),        // "night" | "day" | null: the computer's
  toasts: [],
};

/* ---------- Reading and changing it ---------- */
const watchers = new Set();
let told = true;
export function set(change) {
  Object.assign(S, change);
  if (told) { told = false; queueMicrotask(() => { told = true; for (const look of [...watchers]) look(); }); }
}
const same = (a, b) => {
  if (Object.is(a, b)) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return false;
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every((k) => Object.is(a[k], b[k]));
};
export function use(pick) {
  const [, again] = useReducer((n) => n + 1, 0), last = useRef({});
  const value = pick(S);
  last.current = { pick, value };
  useLayoutEffect(() => {
    const look = () => { if (!same(last.current.pick(S), last.current.value)) again(); };
    watchers.add(look);
    look();
    return () => watchers.delete(look);
  }, []);
  return value;
}

const ears = {};
export function on(type, fn) {
  (ears[type] ||= new Set()).add(fn);
  return () => ears[type].delete(fn);
}
export const emit = (type, data) => { for (const fn of ears[type] || []) fn(data); };

/* ---------- Messages ---------- */
let toastId = 0;
export function say(text, { wrong = false, action = null } = {}) {              // action: {label, onPress}, for example Undo
  const id = ++toastId, stay = wrong || action ? 8000 : 3600;
  set({ toasts: [...S.toasts.filter((t) => t.text !== text), { id, text, wrong, action }].slice(-3) });
  setTimeout(() => forget(id), stay);
}
export const forget = (id) => set({ toasts: S.toasts.filter((t) => t.id !== id) });
export const oops = (error) => say(error?.message || String(error), { wrong: true });

/* ---------- Addresses: #/leads/<id>?q=maria ---------- */
export function href(page = "floor", id = "", q = null) {
  const query = new URLSearchParams(Object.entries(q || {}).filter(([, v]) => v !== "" && v != null)).toString();
  return "#/" + page + (id ? "/" + encodeURIComponent(id) : "") + (query ? "?" + query : "");
}
/** `replace`: the Back button skips this step. Right for typing in a search field. */
export function go(page, id, q, { replace = false } = {}) {
  const to = href(page, id, q);
  if (to === location.hash) return;
  if (replace) { history.replaceState(null, "", to); read(); } else location.hash = to;
}
function read() {
  const [path, query] = location.hash.replace(/^#\/?/, "").split("?"), [page, id] = path.split("/");
  set({ route: { page: page || "", id: id ? decodeURIComponent(id) : "", q: Object.fromEntries(new URLSearchParams(query || "")) } });
}
addEventListener("hashchange", read);
read();

/* ---------- Asking the server ---------- */
/** The answer as data; if it isn't JSON (a sound, a file), the Response itself. `body` is an object or FormData. */
export async function api(method, path, body) {
  const form = body instanceof FormData;
  let r;
  try {
    r = await fetch(path, { method, body: body == null || form ? body : JSON.stringify(body), headers: body == null || form ? {} : { "Content-Type": "application/json" } });
  } catch {
    throw new Error("The connection to Switchboard is gone. Check that the app is still running, then try again.");
  }
  if (r.ok) return (r.headers.get("content-type") || "").includes("json") ? r.json() : r;
  const said = await r.json().catch(() => ({}));
  if (r.status === 401 && S.phase === "on") logout();
  throw new Error(typeof said.detail === "string" ? said.detail : "That didn't work. Try again in a moment.");
}

let ahead = 0;                       // how far the server's clock is ahead of this computer's
export const now = () => Date.now() / 1000 + ahead;

/* ---------- The connection ---------- */
let ws, tries = 0, heard = 0, waiting = null, again, looked = Date.now();

export function connect() {
  clearTimeout(again);
  heard = Date.now();
  const mine = (ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/events`));
  mine.onmessage = (e) => {
    if (mine !== ws) return;
    heard = Date.now();
    const m = JSON.parse(e.data);
    if (m.type === "hello") load(m.client, mine);
    else if (waiting) waiting.push(m);                       // the state isn't here yet: these come after it
    else follow(m);
  };
  mine.onclose = (e) => { if (mine === ws) (e.code === 4401 ? logout() : lost()); };
}

async function load(client, mine) {
  waiting = [];
  try {
    const r = await fetch("/api/state");
    if (r.status === 401) return logout();
    if (!r.ok) throw new Error();
    const date = Date.parse(r.headers.get("date")) / 1000 + 0.5 - Date.now() / 1000;
    ahead = Math.abs(date) > 2 ? date : 0;                   // the header only knows whole seconds; computers in one office rarely differ by less
    const s = await r.json();
    if (mine !== ws) return;
    const live = Object.fromEntries([...s.ringing, ...(s.live || [])].map((c) => [c.id, c]));
    tries = 0;
    set({ ...s, client, live, dialing: Object.fromEntries((s.dialing || []).map((d) => [d.call_id, d])), ringing: s.ringing.map((c) => c.id),
      phase: "on", online: true });
    const late = waiting;
    waiting = null;
    late.forEach(follow);
    if (S.desk.available) announce(true);                    // the server forgets us when the connection goes
    emit("loaded");
  } catch {
    if (mine === ws) mine.close();
  }
}

function lost() {
  waiting = null;
  if (S.phase === "login") return;
  if (S.phase === "on") { set({ online: false }); emit("offline"); }
  again = setTimeout(connect, Math.min(5000, 400 * 2 ** tries++));
}

export function logout() {
  clearTimeout(again);
  waiting = null;
  const old = ws;
  ws = null;
  old?.close();
  S.count?.cancel();
  S.hearing?.stop();
  S.mine?.hangup();                                          // no microphone stays open behind a login page
  set({ phase: "login", me: null, mine: null, live: {}, dialing: {}, ringing: [], ended: [], open: undefined, tuning: null, talk: null, hearing: null, online: true, desk: { ...S.desk, available: false } });
  emit("offline");
}

const tell = (m) => ws?.readyState === 1 && ws.send(JSON.stringify(m));
/** Ready for handed-over calls or not. `name`: what the owner is called at the desk. */
export function announce(available, name = S.desk.name) {
  if (name !== S.desk.name) keep("desk", name);
  set({ desk: { available, name } });
  tell({ type: "desk", available, ...(name && { name }) });
}
export const decline = (call_id) => { set({ ringing: S.ringing.filter((id) => id !== call_id) }); tell({ type: "decline", call_id }); };

// The server says something at least every five seconds. If it doesn't, the connection is dead even if nobody told us.
setInterval(() => {
  const asleep = Date.now() - looked > 12000;                // this computer or this tab was asleep: ask first
  looked = Date.now();
  if (!ws || ws.readyState !== 1 || S.phase !== "on") return;
  if (Date.now() - heard > 14000 && !asleep) { const dead = ws; ws = null; dead.close(); lost(); } else tell({ type: "ping" });
}, 4000);
addEventListener("online", () => { if (!S.online) connect(); });

/* ---------- What happens on the floor ---------- */
const change = (id, fields) => S.live[id] && set({ live: { ...S.live, [id]: { ...S.live[id], ...fields } } });
const without = (all, id) => { const { [id]: _, ...rest } = all; return rest; };
const finished = (entry) => ({ ended: [entry, ...S.ended.filter((e) => e.id !== entry.id)].slice(0, 30) });

const FOLLOW = {
  call_started: ({ call }) => set({ live: { ...S.live, [call.id]: call }, dialing: without(S.dialing, call.id) }),
  state: ({ call_id, state }) => change(call_id, { state }),
  line({ call_id, n, role, text, t, cut }) {
    const c = S.live[call_id];
    if (!c) return;
    const transcript = [...c.transcript], old = transcript[n], line = { role, text, t, ...(cut && { cut }) };
    if (role === "agent") Object.assign(line, { at: now(), had: old && text.startsWith(old.text) ? old.text.length : 0 });      // the words after `had` are being said from now on
    transcript[n] = line;
    change(call_id, { transcript, last_line: line, ...(role === "user" && { partial: "" }) });
  },
  line_cut({ call_id, n, text }) {                           // `unsaid`: the words nobody heard any more
    const c = S.live[call_id], old = c?.transcript[n];
    if (!old) return;
    const said = text.replace(/\s*[—–-]+\s*$/, ""), transcript = [...c.transcript];
    transcript[n] = { ...old, text: said, cut: true, unsaid: old.text.startsWith(said) ? old.text.slice(said.length).trim() : "" };
    change(call_id, { transcript, last_line: transcript.at(-1) });
  },
  partial: ({ call_id, text }) => change(call_id, { partial: text, partialAt: now() }),
  murmur({ call_id, kind }) {
    const c = S.live[call_id];
    if (c) change(call_id, { murmurs: [...(c.murmurs || []), { t: now() - c.started, kind }].slice(-60) });
  },
  live: ({ call_id, type, ...fields }) => change(call_id, fields),
  mark({ call_id, mark }) { const c = S.live[call_id]; if (c) change(call_id, { marks: [...c.marks, mark] }); },
  call_ended({ call_id, reason, bridged }) {
    const c = S.live[call_id];
    set({ live: without(S.live, call_id), ringing: S.ringing.filter((id) => id !== call_id),
      ...(c && finished({ id: call_id, at: now(), name: c.lead_name, agent_id: c.agent_id, call: { ...c, partial: "" }, reason, bridged })) });
  },
  call_summary({ call_id, call }) {
    const mine = S.me?.role !== "admin" && call.transferred_to === S.me?.name;
    set({ ended: S.ended.map((e) => (e.id === call_id ? { ...e, brief: call } : e)),
      ...(mine && { my_calls: [call, ...S.my_calls.filter((c) => c.id !== call_id)] }) });
  },
  dialing: ({ dial }) => set({ dialing: { ...S.dialing, [dial.call_id]: dial } }),
  dial_ended({ call_id, status, lead_name, detail }) {
    const d = S.dialing[call_id];
    set({ dialing: without(S.dialing, call_id), ...finished({ id: call_id, at: now(), name: lead_name, agent_id: d?.agent_id, status, detail }) });
  },
  campaign({ campaign, error }) { set({ campaign }); if (error) oops(error); },
  today: ({ today }) => set({ today }),
  desks: ({ desks }) => set({ desks }),
  health: ({ health }) => set({ health, ready: health.ready }),
  leads: () => set({ lists: S.lists + 1 }),
  transfer_ringing: ({ call_id, call }) => set({ live: { ...S.live, [call_id]: { ...call, ...S.live[call_id], transfer: call.transfer, needs: call.needs } }, ringing: [...S.ringing.filter((id) => id !== call_id), call_id] }),
  transfer_accepted: ({ call_id, by }) => silence(call_id, by),
  transfer_bridged: ({ call_id, by }) => silence(call_id, by),
  transfer_missed: ({ call_id }) => silence(call_id),
  transfer_cancelled: ({ call_id }) => silence(call_id),
};
/** The desk stops ringing for a call. A specialist sees only the calls that ring for them and the one they took. */
function silence(id, by) {
  const gone = S.me?.role !== "admin" && by !== S.me?.name && S.mine?.id !== id;
  set({ ringing: S.ringing.filter((r) => r !== id), ...(gone && { live: without(S.live, id) }) });
}
function follow(m) {
  FOLLOW[m.type]?.(m);
  emit(m.type, m);
}
