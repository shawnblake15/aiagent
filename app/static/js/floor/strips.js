// One strip per place on the board: a call, a phone that is still ringing out, what came out of the last call, or a free line.
import { html, S, set, use, now, useState, useTick, useText, useSettled, useRef, Settle, Key, Clock, Count, Score, Icon, first, clock, mmss, STAGE, STATUS, capital, result } from "../parts.js";
import { useSpeaker } from "./voices.js";
import { quiet } from "./campaign.js";
import { freePeople, handOver, takeOver, listenIn, cancelCount } from "./deeds.js";

/* ---------- Words ---------- */
/** What is going on right now, with the time where the time says something. */
export function saying(c, v, t) {
  const them = first(c.lead_name) || "The customer", ring = c.transfer, for_ = (since) => Math.max(0, Math.floor(t - since));
  if (S.mine?.id === c.id) return S.mine.as === "customer" ? `You are talking to ${c.agent_name}` : S.mine.connected ? `You are talking to ${them}` : `Connecting you with ${them}`;
  if (ring?.status === "ringing") return `Ringing ${ring.to || "the desk"}, ${mmss(t - ring.since)}`;
  if (ring?.status === "connecting") return `${ring.by || "Somebody"} is picking up`;
  if (c.state === "connecting") return "Connecting";
  if (v.who === "customer") return v.turnAt && for_(v.turnAt) >= 20 ? `${them} has talked for ${for_(v.turnAt)} s` : `${them} is talking`;
  if (v.who === "us") return `${c.person || c.agent_name} is talking`;
  if (v.who === "thinking") return `${c.agent_name} is thinking`;
  return for_(v.since) >= 5 ? `${for_(v.since)} s of silence` : "Both are quiet";
}

/** The second line: why a person is needed and since when, or how far the call has come. */
function Stage({ c }) {
  const n = c.needs, waits = n?.level === 2 && n.why !== "ringing", mine = use((s) => s.mine?.id === c.id);
  if (c.person) return mine ? "You took over" : html`<span class="cut">With ${c.person}</span>${c.transfer?.status === "bridged" && html`<${Clock} since=${c.transfer.since} />`}`;
  if (waits) return html`<span class="cut">${n.text}</span><b><${Clock} since=${n.since} /></b>`;
  return n?.why === "trouble" ? n.text : STAGE[c.stage] || "";
}

/* ---------- The one thing to do now, always at the right end ---------- */
export function Act({ c, small = true }) {
  const count = use((s) => (s.count?.id === c.id ? s.count : null)), busy = use((s) => !!s.mine || (!!s.count && s.count.id !== c.id));
  const free = use((s) => freePeople(s)[0]), n = c.needs;
  if (count) return html`<${Count} left=${count.left} onCancel=${cancelCount} small=${small} />`;
  if (!n || c.person) return null;
  if (free && n.why !== "ringing") return html`<${Key} small=${small} kind=${n.level === 2 ? "give" : "maybe"} onPress=${() => handOver(c.id, free)} tip=${`Ring ${free.name} for this call`} aria-label=${`Give to ${free.name}, the call with ${c.lead_name}`}>Give to ${free.name}<//>`;
  if (n.level === 2) return html`<${Key} small=${small} kind="self" icon="mic" disabled=${busy} why="You are on a call already" onPress=${() => takeOver(c.id)}
    tip=${n.why === "ringing" ? "Don't wait for the desk" : "Nobody is free at the desk"} aria-label=${`Take it yourself, the call with ${c.lead_name}`}>Take it yourself<//>`;
  return null;
}

/** 0 at first, 1 when they have waited 20 seconds, 2 from 40 seconds on. */
function useLouder(since) {
  const [step, setStep] = useState(0);
  useTick(() => { const w = since ? now() - since : 0, s = w >= 40 ? 2 : w >= 20 ? 1 : 0; if (s !== step) setStep(s); });
  return since ? step : 0;
}

/* ---------- Strips ---------- */
const FIELDS = ["id", "agent_id", "agent_name", "lead_name", "started", "mode", "state", "person", "score", "trend", "stage", "note", "needs", "transfer", "lead"];
const pick = (c) => c && Object.fromEntries(FIELDS.map((k) => [k, c[k]]));

export function Strip({ place }) {
  const id = place.call, kind = use((s) => (!id ? "free" : s.live[id] ? "live" : s.dialing[id] ? "dial" : "over")), open = use((s) => !!id && s.open === id);
  const Kind = { free: Free, live: Live, dial: Dial, over: Over }[kind];
  return html`<${Settle} of=${id}><${Kind} id=${id} open=${open} /><//>`;
}

/** The whole strip is one key that opens the call; what can be done to it lies on top. */
function Face({ id, open, label, children }) {
  const settled = useSettled(id);
  return html`<button type="button" class="face" data-call=${id} tabindex=${open ? 0 : -1} aria-current=${open ? "true" : null} aria-label=${label}
    onClick=${() => settled() && set({ open: id })}>${children}</button>`;
}
const Name = ({ name, company }) => html`<span class="name cut"><b>${name || "Unknown caller"}</b>${company && html` <small>${company}</small>`}</span>`;

function Live({ id, open }) {
  const c = use((s) => pick(s.live[id])), v = useSpeaker(id), mine = use((s) => (s.mine?.id === id ? s.mine.as : "")), hears = use((s) => s.hearing?.id === id);
  const lit = c.needs?.level === 2, louder = useLouder(lit ? c.needs.since : null), over = c.stage === "ending", person = mine === "person" || !!c.person;
  const ring = c.transfer?.status, side = ring === "ringing" || ring === "connecting" ? "rings" : v.who === "customer" ? "them" : v.who === "us" ? (person ? "human" : "us") : v.who === "thinking" ? "think" : "none";
  const words = useText(() => saying(S.live[id] || c, v, now()));
  const label = `${c.lead_name}. ${c.person ? "With " + (mine ? "you" : c.person) : "With " + c.agent_name}. ${c.needs?.text || STAGE[c.stage] || ""}. ${c.score == null ? "" : "Interest " + c.score + ". "}${c.note}`;
  return html`<li class=${`strip live ${lit ? "lit" : ""} ${louder ? "louder" : ""} ${louder > 1 ? "loudest" : ""} ${person ? "held" : ""} ${open ? "open" : ""} ${over ? "leaving" : ""}`} style=${{ "--heat": c.score == null ? 0.2 : c.score / 100 }}>
    <${Face} id=${id} open=${open} label=${label}>
      <${Name} name=${c.lead_name} company=${c.lead?.company} />
      <span class="time"><${Clock} since=${c.started} /></span>
      <span class="note cut">${c.note || c.lead?.notes || "Just picked up"}</span>
      <span class=${"state " + side}><span class="cut" ref=${words}></span><span class="stage"><${Stage} c=${c} /></span></span>
      <${Score} value=${c.score} trend=${c.trend} />
    <//>
    ${!mine && html`<div class="quick"><${Key} icon="listen" kind=${hears ? "main" : "plain"} tip=${hears ? "Stop listening" : "Listen in"} onPress=${() => listenIn(id)}>${hears ? "Stop listening" : "Listen in"}<//>
      <${Key} icon="whisper" tip="Whisper" disabled=${!!c.person} why=${`${c.person} has this call, so there is no agent to whisper to`} onPress=${() => set({ open: id, whisper: id })}>Whisper<//>
      <${Key} icon="mic" tip="Take over" disabled=${!!c.person} why=${`${c.person} has this call`} onPress=${() => takeOver(id)}>Take over<//></div>`}
    <div class="act"><${Act} c=${c} /></div></li>`;
}

function Dial({ id, open }) {
  const d = use((s) => s.dialing[id]);
  const words = useText(() => `Dialing, ${mmss(now() - d.since)}`);
  return html`<li class=${"strip dial" + (open ? " open" : "")}><${Face} id=${id} open=${open} label=${`${d.lead_name}. ${d.agent_name} is calling`}>
    <${Name} name=${d.lead_name} /><span class="time"></span><span class="note cut">With ${d.agent_name} when they pick up</span>
    <span class="state none"><span class="cut" ref=${words}></span><span class="stage cut">No answer yet</span></span><//></li>`;
}

/** What came out of a call, in a few words, until the next one takes the place. */
export function outcome(e) {
  if (!e) return "Call ended";
  if (e.brief) return result(e.brief);
  return e.status ? { cancelled: "Stopped before anybody picked up" }[e.status] || STATUS[e.status] || capital(e.status) : "Call ended";
}
function Over({ id, open }) {
  const e = use((s) => s.ended.find((x) => x.id === id)), c = e?.call;
  if (!e) return html`<${Free} />`;
  return html`<li class=${"strip over" + (open ? " open" : "")}><${Face} id=${c ? id : null} open=${open} label=${`${e.name}. ${outcome(e)}`}>
    <${Name} name=${e.name} company=${c?.lead?.company} /><span class="time">${c ? mmss(e.at - c.started) : ""}</span><span class="note cut">${e.brief || e.status ? outcome(e) : c.note}</span>
    <span class="state none"><span class="cut">${c ? "Call ended" : "Nobody on the line"}</span><span class="stage cut">${c && e.reason ? capital(e.reason) : ""}</span></span>
    <${Score} value=${e.brief?.score ?? c?.score} /><//></li>`;
}

function Free() {
  const words = use(({ campaign: c }) => (c?.status === "paused" ? "Calls are paused" : c?.status !== "running" ? "" : c.waiting_for_hours ? "Waiting for calling hours" : quiet(c) ? `The next call is at ${clock(c.next_retry)}` : "The next lead is dialed here"));
  return html`<li class="strip free"><span class="face"><span class="name">Free line</span>${words && html`<span class="note cut">${words}</span>`}</span></li>`;
}
