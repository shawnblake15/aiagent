// The desk: where people pick up the calls the agents hand over. For a specialist this page is the whole app; the owner also sees who is
// ready, which handovers nobody picked up, and every call back that is due.
//
// The upper half (Stage) shows the one thing that matters now: a call that rings, the call you are on, how the last call went, or whether you are ready.
// The bell and what happens to a call we picked up live outside the components, so they go on when the owner looks at another page.
import { html, S, set, use, on, emit, api, say, oops, now, announce, decline, go, href, ask, useState, useEffect, useLayoutEffect, useRef, Icon, Key, HoldKey, Settle, Field, Choice,
  Table, Pager, Dialog, Menu, Empty, Clock, Ago, Score, MicLevel, first, mmss, when, day, count, num, result, OUTCOME, DISPOSITION } from "../parts.js";
import { micReady, takeCall, alarm, canRing } from "../audio.js";

const who = (c) => first(c?.lead_name) || "the customer";
const boss = (s = S) => s.me?.role === "admin";

/* ---------- The bell ---------- */
// S.picking: the call we are picking up right now. S.after: the call that just ended, waiting for its outcome.
const names = new Map();              // who rings here, so that we can say what became of them
let note = null;                      // the computer's own notification, for when this page is behind other windows

function ring() {
  const id = S.desk.available && S.online && !S.mine && !S.picking && S.ringing[0];
  alarm(!!id);
  if (note && note.tag !== id) { note.close(); note = null; }
  if (id && !note && document.hidden && window.Notification?.permission === "granted") {
    const c = S.live[id];
    note = new Notification(`${c.lead_name} wants to talk to a person`, { body: c.note || "", tag: id, requireInteraction: true });
    note.onclick = () => { window.focus(); if (boss()) go("desk"); };
  }
}
function useBell() { use((s) => [s.desk.available, s.online, !!s.mine, s.picking, s.ringing[0]].join()); useEffect(ring); }
for (const type of ["loaded", "offline", "transfer_ringing", "transfer_accepted", "transfer_bridged", "transfer_missed", "transfer_cancelled", "call_ended"]) on(type, () => queueMicrotask(ring));
document.addEventListener("visibilitychange", ring);

on("transfer_ringing", ({ call_id, call }) => names.set(call_id, call.lead_name));
const gone = (id, words) => {
  const name = names.get(id);
  names.delete(id);
  if (name && S.desk.available && S.picking !== id && S.mine?.id !== id && words) say(words(name));
};
on("transfer_accepted", ({ call_id, by }) => gone(call_id, (name) => by !== S.me?.name && by !== S.desk.name && `${by} picked up ${name}`));
on("transfer_cancelled", ({ call_id, why }) => gone(call_id, (name) => `${name} is no longer waiting. ${why}.`));
on("transfer_missed", ({ call_id }) => {
  const name = names.get(call_id);
  if (name && S.desk.available && S.mine?.id !== call_id) set({ missed: { name, at: now() } });
  gone(call_id, (name) => `${name} stopped ringing. The agent is agreeing on a callback.`);
});

/* ---------- Picking up ---------- */
let held = null;                      // the call we are on, as last seen: after a lost connection the server no longer lists it
on("loaded", () => { if (held && S.mine?.id === held.id && !S.live[held.id]) set({ live: { ...S.live, [held.id]: held } }); });
on("call_ended", ({ call_id }) => { if (S.picking === call_id) set({ picking: null }); });
addEventListener("beforeunload", (e) => { if (S.mine) e.preventDefault(); });

async function pickUp(id) {
  if (S.mine || S.picking || S.count) return;
  const c = (held = S.live[id]), change = (fields) => { if (S.mine?.id === id) set({ mine: { ...S.mine, ...fields } }); };
  if (!c) return;
  set({ picking: id });
  ring();
  let connected = false, over = false;
  const leave = (words, wrong) => {
    over = true;
    const last = S.live[id] || held, { [id]: _, ...rest } = S.live;
    set({ mine: S.mine?.id === id ? null : S.mine, picking: null, ...(!boss() && { live: rest }) });      // a specialist hears nothing more about this call
    held = null;
    if (words) say(words, { wrong });
    return last;
  };
  try {
    const line = await takeCall(id, {
      client: S.client,
      onConnected() { connected = true; change({ connected, since: now() }); },
      onLevel: (mine, theirs) => emit("mic", { mine, theirs }),
      onTrouble: (trouble) => change({ trouble }),
      onEnded(reason) {
        const since = S.mine?.since, lost = /connection was lost/.test(reason), last = leave(reason || "The call is over", lost);
        if (connected && !lost) set({ after: { ...last, duration: now() - since } });
      },
      onReturned() { leave(`${c.agent_name} has ${who(c)} again`); },
    });
    if (over) return;
    set({ picking: null, mine: { id, as: "person", since: now(), connected, muted: false, trouble: "", hangup: line.hangup, giveBack: line.giveBack,
      mute(is) { line.mute(is); change({ muted: is }); } } });
  } catch (error) { if (!over) leave(); throw error; }
}

/* ---------- Ready or not ---------- */
/** Whether the microphone really hears something. Calls onHear("listening" | "good" | "nothing") and moves the level; returns a function that stops it. */
function tryMic(onHear) {
  let over = false, stream, ctx, timer;
  const stop = () => { over = true; clearInterval(timer); stream?.getTracks().forEach((t) => t.stop()); ctx?.close(); ctx = null; };
  (async () => {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    if (over) return stream.getTracks().forEach((t) => t.stop());
    ctx = new AudioContext();
    const ear = new AnalyserNode(ctx, { fftSize: 1024 }), x = new Float32Array(1024), began = Date.now();
    ctx.createMediaStreamSource(stream).connect(ear);
    let loud = 0;
    timer = setInterval(() => {
      ear.getFloatTimeDomainData(x);
      const db = 20 * Math.log10(Math.hypot(...x) / 32 + 1e-6), level = Math.max(0, Math.min(100, (db + 62) * 2));
      emit("mic", { mine: level, theirs: 0 });
      if (level > 45) loud++;
      if (loud > 8 && Date.now() - began > 2500) { stop(); onHear("good"); } else if (Date.now() - began > 12000) { stop(); onHear("nothing"); }
    }, 50);
  })().catch(() => { stop(); onHear("nothing"); });
  onHear("listening");
  return stop;
}

const HEARD = {
  listening: "Say a few words. The bar should move.",
  good: "Your microphone works.",
  nothing: "We don't hear anything. Check that your headset is plugged in and switched on, then try again.",
};
function Checks() {
  const [heard, setHeard] = useState(""), [bell, setBell] = useState(false), stop = useRef(), timer = useRef();
  const ready = use((s) => s.desk.available);
  const check = async () => { stop.current?.(); await micReady(); stop.current = tryMic(setHeard); };
  useEffect(() => { if (ready && !heard) check().catch(oops); }, [ready]);
  useEffect(() => () => { stop.current?.(); clearTimeout(timer.current); ring(); }, []);
  const listen = () => { setBell(true); alarm(true); clearTimeout(timer.current); timer.current = setTimeout(() => { setBell(false); ring(); }, 2600); };
  return html`<div class="dk-checks">
    <div class="dk-heard" role="status">${heard === "listening" ? html`<${MicLevel} />` : heard && html`<${Icon} name=${heard === "good" ? "check" : "warn"} />`}<span>${HEARD[heard] || "Try your headset before the first call."}</span></div>
    <div class="row"><${Key} icon="mic" disabled=${heard === "listening"} why="Listening to your microphone now" onPress=${check}>Check my microphone<//>
      <${Key} icon="sound" disabled=${bell} why="Playing" onPress=${listen}>Hear how it rings<//></div></div>`;
}

function Ready() {
  const at = use((s) => s.desk.available), admin = use((s) => boss(s)), kept = use((s) => s.desk.name), online = use((s) => s.online), missed = use((s) => s.missed);
  const waits = use((s) => (s.desk.available ? 0 : s.ringing.filter((r) => s.live[r]).length));
  const others = use((s) => s.desks.filter((d) => d.id !== s.client && d.available && !d.on_call).map((d) => d.name).join("\n")).split("\n").filter(Boolean);
  const [name, setName] = useState(kept || ""), [wrong, setWrong] = useState(""), [busy, setBusy] = useState(false);
  const flip = async () => {
    if (busy) return;
    if (at) { announce(false); return say("You are away. Calls no longer ring here."); }
    if (admin && !name.trim()) return setWrong("Type the name customers should hear when an agent hands them to you.");
    setBusy(true);
    try {
      await micReady();
      window.Notification?.permission === "default" && Notification.requestPermission();
      set({ missed: null });
      announce(true, admin ? name.trim() : undefined);
    } catch (error) { oops(error); }
    setBusy(false);
  };
  return html`<section class=${"dk-ready" + (at ? " on" : "")}>
    <button type="button" class="dk-lever" role="switch" aria-checked=${at ? "true" : "false"} aria-busy=${busy ? "true" : null} disabled=${!online} onClick=${flip}>
      <span class="slot"></span><span><b>Ready for calls</b><span>${busy ? "Allow the microphone in your browser" : at ? "On. The next customer who wants a person rings here." : "Off. No calls ring here until you switch it on."}</span></span></button>
    ${admin && !at ? html`<div class="dk-name"><${Field} label="Your name at the desk" value=${name} maxlength="40" placeholder="For example Dana" wrong=${wrong} hint="Agents say it when they hand a call to you." onInput=${(v) => { setName(v); setWrong(""); }} /></div>` : html`<${Checks} />`}
    ${(missed || waits > 0 || !admin) && html`<p class="dk-with">${waits > 0 && html`<b>${waits === 1 ? "A customer is" : `${waits} customers are`} waiting for a person right now. Switch on to pick up.</b> `}${missed ? html`You missed ${missed.name}, <${Ago} ts=${missed.at} />. ` : ""}${admin ? "" : others.length ? `${others.length > 3 ? num(others.length) + " others" : others.join(" and ")} ${others.length > 1 ? "are" : "is"} ready too.` : "Nobody else is ready right now."}</p>`}</section>`;
}

/* ---------- A call: what was said, and what we know ---------- */
function Talk({ c, live }) {
  const box = useRef(), low = useRef(!!live), me = use((s) => (s.mine?.id === c.id ? s.mine : null)), lines = c.transcript || [];
  useLayoutEffect(() => { if (low.current && box.current) box.current.scrollTop = box.current.scrollHeight; });
  const name = { user: who(c), agent: c.agent_name, human: me ? "You" : c.person || c.transferred_to || "Specialist" };
  return html`<div class="dk-talk" ref=${box} tabindex="0" role="log" aria-label="What was said" onScroll=${(e) => { const b = e.currentTarget; low.current = b.scrollHeight - b.scrollTop - b.clientHeight < 50; }}>
    ${lines.length ? html`<ol>${lines.map((l, i) => l && html`<li key=${i} class=${l.role}>${lines[i - 1]?.role !== l.role && html`<b>${name[l.role]}</b>`}<p>${l.text}${l.unsaid && html` <s>${l.unsaid}</s>`}</p></li>`)}
      ${live && c.partial && html`<li key="now" class="user now">${lines.at(-1)?.role !== "user" && html`<b>${name.user}</b>`}<p>${c.partial}</p></li>`}</ol>` : html`<p class="quiet-ink">Nothing has been said yet.</p>`}</div>`;
}

function Known({ c }) {
  const lead = c.lead || {}, extra = Object.entries(lead.extra || {}).filter(([, v]) => v !== "" && v != null).slice(0, 8);
  return html`<div class="dk-known" tabindex="0" role="region" aria-label=${`About ${c.lead_name}`}>
    <h3>What ${who(c)} told us</h3>${c.facts?.length ? html`<ul class="dk-facts">${c.facts.map((f) => html`<li>${f}</li>`)}</ul>` : html`<p class="quiet-ink">Nothing about themselves yet.</p>`}
    ${lead.last_summary && html`<h3>Last time</h3><p>${lead.last_summary}</p>`}
    ${lead.notes && html`<h3>Notes</h3><p>${lead.notes}</p>`}
    <dl>${[["Phone", c.phone_text || c.phone], ["Company", lead.company], ["Email", lead.email], ["List", lead.list], ...extra].filter(([, v]) => v).map(([k, v]) => html`<div><dt>${k}</dt><dd>${String(v)}</dd></div>`)}</dl></div>`;
}

const Both = ({ c }) => html`<div class="dk-both"><${Known} c=${c} /><${Talk} c=${c} live /></div>`;
const Company = ({ c }) => (c.lead?.company ? html`<span class="dk-company cut">${c.lead.company}</span>` : null);

function Rings({ id }) {
  const c = use((s) => s.live[id]), picking = use((s) => s.picking === id), busy = use((s) => !!(s.mine || s.count)), more = use((s) => s.ringing.filter((r) => r !== id && s.live[r])), key = useRef();
  useEffect(() => { if (document.activeElement === document.body) key.current?.focus({ preventScroll: true }); }, [id]);
  if (!c) return null;
  const since = c.transfer?.since ?? c.needs?.since ?? now();
  return html`<section class="dk-call rings" aria-label="A call rings">
    <header role="alert"><span class="dk-bell"><${Icon} name="phone" /></span>
      <div class="dk-who"><h1 class="cut">${c.lead_name || "Unknown customer"}</h1><${Company} c=${c} /><p class="dk-why">${c.note || "Wants to talk to a specialist"}</p>
        <p class="dk-how">${picking ? "Connecting you now" : html`<span>Waiting <${Clock} since=${since} /> while ${c.agent_name} keeps ${who(c)} company</span>`}${c.score != null && html`<span>Interest <${Score} value=${c.score} trend=${c.trend} /> of 100</span>`}</p></div>
      <div class="dk-keys"><${Key} class="dk-pick" kind="main" icon="phone" keyRef=${key} disabled=${picking || busy} why=${busy ? "You are on a call yourself" : null} onPress=${() => pickUp(id)}>${picking ? "Picking up" : "Pick up"}<//>
        ${!picking && html`<${Key} kind="quiet" onPress=${() => { const name = who(c); names.delete(id); decline(id); ring(); say(`You passed on ${name}. The call goes to somebody else, or the agent agrees on a callback.`); }}>I can't take this one<//>`}</div></header>
    ${!canRing() && html`<p class="dk-line">Your browser keeps this page silent until you click anywhere on it.</p>`}
    ${more.length > 0 && html`<${More} ids=${more} />`}
    <${Both} c=${c} /></section>`;
}
function More({ ids }) {
  const all = use((s) => ids.map((id) => s.live[id]?.lead_name).join("\n")).split("\n");
  return html`<p class="dk-line">${all.length > 3 ? `${all.slice(0, 2).join(", ")} and ${all.length - 2} more are` : all.join(" and ") + (all.length > 1 ? " are" : " is")} waiting too.</p>`;
}

function Talking() {
  const mine = use((s) => s.mine), c = use((s) => s.live[s.mine?.id]) || held, more = use((s) => s.ringing.filter((r) => s.live[r] && r !== s.mine?.id));
  useEffect(() => { if (c && c.id === held?.id) held = c; });
  if (!c || !mine) return null;
  return html`<section class=${"dk-call talks" + (mine.muted ? " muted" : "")} aria-label="Your call">
    <header><div class="dk-who"><h1 class="cut">${c.lead_name || "Unknown customer"}</h1><${Company} c=${c} />
        <p class="dk-why" role="status">${!mine.connected ? `${c.agent_name} is introducing you. ${who(c)} hears you in a moment.` : mine.muted ? `You are muted. ${who(c)} can't hear you.` : html`You are talking to ${who(c)}, <${Clock} since=${mine.since} />`}</p>
        ${mine.connected && html`<p class="dk-how"><${MicLevel} /><span>${mine.muted ? "Your microphone is off for the customer" : "Your microphone"}</span></p>`}</div>
      <div class="dk-keys row"><${Key} class="dk-tall" icon=${mine.muted ? "muted" : "mic"} aria-pressed=${mine.muted ? "true" : "false"} onPress=${() => mine.mute(!mine.muted)}>${mine.muted ? "Unmute" : "Mute"}<//>
        <${Key} class="dk-tall" icon="back" disabled=${!mine.connected || !mine.giveBack} why="You can give the call back once you are connected" onPress=${mine.giveBack}>Give back to ${c.agent_name}<//>
        <${HoldKey} class="dk-tall" onDone=${mine.hangup}>Hold to hang up<//></div></header>
    ${mine.trouble && html`<p class="dk-line wrong" role="alert"><${Icon} name="warn" />${mine.trouble}</p>`}
    ${more.length > 0 && html`<${More} ids=${more} />`}
    <${Both} c=${c} /></section>`;
}

/* ---------- How it went ---------- */
const drafts = new Map();             // call id -> what was typed, so that the next call can't wipe it out
const pad = (n) => String(n).padStart(2, "0");
const parts = (d) => ({ date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`, time: `${pad(d.getHours())}:${pad(d.getMinutes())}` });
const HOW = [["won", html`<b>Won</b><small>They said yes</small>`], ["follow_up", html`<b>Follow up</b><small>Call them again</small>`], ["lost", html`<b>Lost</b><small>They don't want it</small>`]];

function Outcome({ call, onDone, later }) {
  const [d, setD] = useState(() => {
    const t = new Date();
    t.setDate(t.getDate() + 1);
    t.setHours(10, 0, 0, 0);
    return drafts.get(call.id) || { how: call.disposition || "", note: call.disposition_note || "", ...parts(t) };
  });
  const change = (fields) => setD((old) => { const next = { ...old, ...fields }; drafts.set(call.id, next); return next; });
  const ts = new Date(`${d.date}T${d.time}`).getTime() / 1000, good = ts > now();
  const save = async () => {
    await api("POST", `/api/calls/${encodeURIComponent(call.id)}/disposition`, { disposition: d.how, note: d.note.trim(), ...(d.how === "follow_up" && { callback_ts: ts }) });
    drafts.delete(call.id);
    say(d.how === "follow_up" ? `Outcome saved. Call ${who(call)} ${when(ts)}.` : "Outcome saved");
    refresh();
    onDone({ disposition: d.how, disposition_note: d.note.trim() });
  };
  const wrong = d.how === "follow_up" && !good;
  return html`<form class="dk-outcome" onSubmit=${(e) => e.preventDefault()}>
    <div class="dk-hows"><${Choice} label="How did it go" hideLabel value=${d.how} options=${HOW} onChange=${(how) => change({ how })} /></div>
    ${d.how === "follow_up" && html`<div class="dk-when"><${Field} type="date" label="Call again on" value=${d.date} min=${parts(new Date()).date} onInput=${(date) => change({ date })} /><${Field} type="time" label="At" value=${d.time} onInput=${(time) => change({ time })} />
      <span class=${good ? "quiet-ink" : "wrong"} role="status">${good ? `That is ${when(ts)}, your time.` : ts ? "That time has already passed. Pick a later one." : "Pick a day and a time."}</span></div>`}
    <${Field} type="area" rows="3" label="Note" value=${d.note} maxlength="2000" placeholder="What did you agree on?" onInput=${(note) => change({ note })} />
    <div class="row"><${Key} kind="main" icon="check" disabled=${!d.how || wrong} why=${wrong ? "Pick a time that is still to come" : "Choose won, follow up or lost first"} onPress=${save}>Save the outcome<//>
      ${later && html`<${Key} kind="quiet" onPress=${later}>Do it later<//>`}</div></form>`;
}

function After() {
  const c = use((s) => s.after);
  return html`<section class="dk-after" aria-label="After the call"><div><h1>How did it go with ${who(c)}?</h1><p class="quiet-ink">You talked for ${mmss(c.duration)}. ${c.note ? c.note + "." : ""}</p>
      <${Outcome} key=${c.id} call=${c} onDone=${() => set({ after: null })} later=${() => { set({ after: null }); say(boss() ? "You find the call on the Calls page when you are ready" : "You find it under Your calls when you are ready"); }} /></div>
    <${Talk} c=${c} live /></section>`;
}

/* ---------- The upper half ---------- */
function Stage() {
  useBell();
  const what = use((s) => {
    if (s.mine?.as === "person") return "talk";
    const id = s.picking || (s.desk.available ? s.ringing.find((r) => s.live[r]) : null);
    return id && s.live[id] ? "ring " + id : s.after ? "after" : "ready";
  });
  const [kind, id] = what.split(" ");
  return html`<${Settle} of=${what}>${kind === "talk" ? html`<${Talking} />` : kind === "ring" ? html`<${Rings} key=${id} id=${id} />` : kind === "after" ? html`<${After} />` : html`<${Ready} />`}<//>`;
}

/* ---------- Callbacks ---------- */
/** "9:12 PM" from the server's "21:12" */
const spoken = (t) => { const [h, m] = t.split(":").map(Number); return `${h % 12 || 12}:${pad(m)} ${h < 12 ? "AM" : "PM"}`; };
const groups = (rows) => {
  const t = now(), out = { "Overdue": [], "Today": [], "Coming up": [], "No time agreed": [] };
  for (const l of rows) out[!l.callback_ts ? "No time agreed" : l.callback_ts < t ? "Overdue" : day(l.callback_ts) === "today" ? "Today" : "Coming up"].push(l);
  return Object.entries(out).filter(([, r]) => r.length);
};
function Callbacks({ rows, failed }) {
  const [open, setOpen] = useState(null), [all, setAll] = useState(false), [, again] = useState(0), FEW = 8;
  useEffect(() => { const t = setInterval(() => again((n) => n + 1), 30000); return () => clearInterval(t); }, []);       // what is overdue changes by itself
  let left = all ? Infinity : FEW;
  return html`<section class="dk-list" aria-label="Callbacks"><h2>Callbacks${rows?.length ? html` <span>${rows.length >= 200 ? "200 or more" : num(rows.length)}</span>` : ""}</h2>
    ${!rows ? html`<div class="plate">${failed ? html`<p>The callbacks could not be loaded. ${failed}</p>` : html`<span class="busy"></span> Loading`}</div>`
    : !rows.length ? html`<div class="plate dk-none"><h3>No callbacks due</h3><p>When a customer asks to be called again, they appear here with the time they asked for.</p></div>`
    : html`<div class="dk-backs">${groups(rows).map(([title, some]) => {
      const shown = some.slice(0, Math.max(0, left));
      left -= shown.length;
      return shown.length > 0 && html`<h3 key=${title}>${title}</h3>${shown.map((l) => html`<${Back} key=${l.id} l=${l} open=${open === l.id} onOpen=${() => setOpen(open === l.id ? null : l.id)} />`)}`;
    })}${rows.length > FEW && html`<${Key} small kind="quiet" onPress=${() => setAll(!all)}>${all ? "Show fewer" : `Show all ${num(rows.length)}`}<//>`}</div>`}</section>`;
}
function Back({ l, open, onOpen }) {
  const admin = use((s) => boss(s)), agents = use((s) => s.agents);
  const dial = async (agent_id, force = false) => {
    try { await api("POST", "/api/dial", { lead_id: l.id, agent_id, force }); say(`Calling ${l.name}`); } catch (error) {
      if (force || !/calling hours/.test(error.message)) throw error;
      if (await ask({ title: `Call ${first(l.name)} anyway?`, text: error.message, yes: "Call anyway" })) await dial(agent_id, true);
    }
  };
  return html`<article class=${"dk-back" + (open ? " open" : "")}><button type="button" aria-expanded=${open ? "true" : "false"} onClick=${onOpen}>
      <span><b class="cut">${l.name || l.phone_text}</b><small class="cut">${l.last_summary || l.notes || l.company || "No notes"}</small></span>
      <span class="at">${l.callback_ts ? when(l.callback_ts) : l.callback_at || "Any time"}</span><${Icon} name="open" /></button>
    ${open && html`<div class="more">${l.last_summary && html`<p>${l.last_summary}</p>`}${l.notes && html`<p>${l.notes}</p>`}
      ${l.callback_at && html`<p>Asked for: ${l.callback_at}</p>`}
      <p><a href=${"tel:" + l.phone}>${l.phone_text}</a>${l.company ? `, ${l.company}` : ""}${l.local_time ? `. It is ${spoken(l.local_time)} there.` : ""}</p>
      ${admin && html`<div class="row"><${Menu} small left icon="phone" label="Call now" note="Which agent should call?" items=${agents.map((a) => ({ words: a.name, onPress: () => dial(a.id) }))} />
        <a class="key small" href=${href("leads", l.id)}>Open the lead</a></div>`}</div>`}</article>`;
}

/** Specialists get fresh lists with the state; nothing else tells them that a callback was added. */
async function refresh() {
  if (boss() || !S.online) return;
  const s = await api("GET", "/api/state").catch(() => null);
  if (s && !boss()) set({ my_calls: s.my_calls, callbacks: s.callbacks });
}

/* ---------- One finished call ---------- */
function CallBox({ call, onClose }) {
  const [full, setFull] = useState(null), [wrong, setWrong] = useState("");
  useEffect(() => { api("GET", "/api/calls/" + encodeURIComponent(call.id)).then(setFull, (e) => setWrong(e.message)); }, []);
  const c = { ...call, ...full };
  return html`<${Dialog} wide title=${call.lead_name || call.phone_text} onClose=${onClose}>
    <p class="quiet-ink">${call.phone_text}. ${capitalWhen(call.started)}, ${mmss(call.duration)} with ${call.agent_name}${call.transferred_to ? ` and ${call.transferred_to}` : ""}.</p>
    ${c.outcome !== "pending" && c.summary ? html`<p class="dk-sum">${c.summary}</p>` : html`<p class="quiet-ink">The summary is on its way.</p>`}
    ${c.next_step && html`<p><b>Next step</b><br />${c.next_step}</p>`}
    ${c.recording && html`<audio controls preload="none" src=${`/api/calls/${encodeURIComponent(call.id)}/recording`} aria-label="Recording"></audio>`}
    <h3>How it went</h3><${Outcome} call=${call} onDone=${onClose} />
    ${wrong ? html`<p class="wrong">${wrong}</p>` : full && html`<h3>What was said</h3><${Talk} c=${full} />`}<//>`;
}
const capitalWhen = (ts) => { const t = when(ts); return t[0].toUpperCase() + t.slice(1); };

function MyCalls() {
  const rows = use((s) => s.my_calls), [all, setAll] = useState(false), [open, setOpen] = useState(null), few = all ? rows : rows.slice(0, 8);
  return html`<section class="dk-list" aria-label="Your calls"><h2>Your calls${rows.length > 0 && html` <span>${rows.length >= 30 ? "the last 30" : num(rows.length)}</span>`}</h2>
    <${Table} label="Your calls" rows=${few} onOpen=${setOpen} empty=${html`<div class="plate dk-none"><h3>No calls yet</h3><p>Switch on Ready for calls. Every customer you talk to is kept here, with what they said and how it went.</p></div>`} columns=${[
      { id: "lead_name", title: "Customer", cell: (c) => html`<div class="dk-cell"><b class="cut">${c.lead_name || c.phone_text}</b><small class="cut">${c.disposition_note || (c.outcome === "pending" ? "The summary is on its way" : c.summary)}</small></div>` },
      { id: "started", title: "When", width: "172px", cell: (c) => html`<${Ago} ts=${c.ended || c.started} />` },
      { id: "duration", title: "Length", n: true, width: "70px", cell: (c) => mmss(c.duration) },
      { id: "disposition", title: "How it went", width: "158px", cell: (c) => (c.disposition ? html`<span class="pill strong">${DISPOSITION[c.disposition]}</span>` : html`<${Key} small onPress=${() => setOpen(c)}>Add the outcome<//>`) }]} />
    ${rows.length > 8 && html`<${Key} small kind="quiet" onPress=${() => setAll(!all)}>${all ? "Show fewer" : `Show all ${rows.length}`}<//>`}
    ${open && html`<${CallBox} key=${open.id} call=${open} onClose=${() => setOpen(null)} />`}</section>`;
}

/* ---------- For the owner ---------- */
function Person({ d }) {
  const call = use((s) => { const c = s.live[d.on_call]; return c && { id: c.id, name: c.lead_name, since: c.transfer?.since ?? c.started }; });
  const ring = use((s) => { const id = d.available && !d.on_call && s.ringing.find((i) => ["", d.name].includes(s.live[i]?.transfer?.to)); return id ? s.live[id].lead_name : null; });
  return html`<li class=${d.on_call ? "taken" : d.available ? "free" : "away"}><span class="jack"></span><b class="cut">${d.name}</b>
    <span class="cut">${call ? html`With ${call.name}, <${Clock} since=${call.since} />` : d.on_call ? "On a call" : ring ? `Ringing for ${ring}` : d.available ? "Ready for calls" : d.out ? "Not logged in" : "Logged in, not ready"}</span></li>`;
}
function People() {
  const desks = use((s) => s.desks.filter((d) => d.role !== "admin" || d.available || d.on_call)), [users, setUsers] = useState([]);
  useEffect(() => { api("GET", "/api/users").then(setUsers, () => {}); }, []);
  const best = new Map();                                    // somebody with two windows open is still one person
  for (const d of desks) { const old = best.get(d.name); if (!old || (d.on_call ? 2 : +d.available) > (old.on_call ? 2 : +old.available)) best.set(d.name, d); }
  const out = users.filter((u) => u.role !== "admin" && !best.has(u.name)).map((u) => ({ id: "u" + u.id, name: u.name, out: true }));
  const all = [...best.values(), ...out], rank = (d) => (d.on_call ? 1 : d.available ? 0 : d.out ? 3 : 2), free = all.filter((d) => rank(d) === 0).length;
  all.sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
  return html`<section class="dk-people"><header><h2>${!all.length ? "No specialists yet" : free ? `${count(free, "person", "people")} ready for calls` : all.some((d) => d.on_call) ? "Nobody is free right now" : "Nobody is ready for calls"}</h2><a href=${href("settings")}>Add people in Settings</a></header>
    ${all.length ? html`<ul>${all.map((d) => html`<${Person} key=${d.id} d=${d} />`)}</ul>` : html`<p>Give each specialist a login. They open Switchboard on their own computer and switch on Ready for calls.</p>`}</section>`;
}
function Missed() {
  const [page, setPage] = useState(1), [data, setData] = useState(null), [wrong, setWrong] = useState(""), missed = use((s) => s.today?.missed), size = 8, turn = useRef(0);
  const fetchIt = () => { const mine = ++turn.current; api("GET", `/api/calls?view=missed&page=${page}&size=${size}`).then((d) => { if (mine === turn.current) { setData(d); setWrong(""); } }, (e) => setWrong(e.message)); };
  useEffect(fetchIt, [page, missed]);
  useEffect(() => on("call_summary", ({ call }) => call.transfer_status === "missed" && fetchIt()), [page]);
  return html`<section class="dk-list" aria-label="Missed handovers"><h2>Missed handovers${missed > 0 ? html` <span>${num(missed)} today</span>` : ""}</h2>
    ${!data ? html`<div class="plate">${wrong || html`<span class="busy"></span> Loading`}</div>` : html`<${Table} label="Missed handovers" rows=${data.rows} onOpen=${(c) => go("calls", c.id)}
      empty=${html`<div class="plate dk-none"><h3>No missed handovers</h3><p>When a customer wants a person and nobody picks up, the call is listed here.</p></div>`} columns=${[
        { id: "lead_name", title: "Customer", cell: (c) => html`<div class="dk-cell"><b class="cut">${c.lead_name || c.phone_text}</b><small class="cut">${c.outcome === "pending" ? "The summary is on its way" : c.next_step || c.summary}</small></div>` },
        { id: "started", title: "When", width: "172px", cell: (c) => html`<${Ago} ts=${c.ended || c.started} />` },
        { id: "outcome", title: "What came out", width: "226px", cell: (c) => result(c) || OUTCOME[c.outcome] }]} />
      <${Pager} page=${page} size=${size} total=${data.total} onPage=${setPage} one="missed handover" />`}</section>`;
}

function Owner() {
  const lists = use((s) => s.lists), due = use((s) => s.today?.callbacks_due), [rows, setRows] = useState(null), [failed, setFailed] = useState("");
  useEffect(() => { const t = setTimeout(() => api("GET", "/api/callbacks").then((r) => { setRows(r); setFailed(""); }, (e) => setFailed(e.message)), rows ? 800 : 0); return () => clearTimeout(t); }, [lists, due]);
  return html`<main class="page dk"><${People} /><${Stage} /><div class="dk-lists"><${Missed} /><${Callbacks} rows=${rows} failed=${failed} /></div></main>`;
}
function Specialist() {
  const rows = use((s) => s.callbacks);
  useEffect(() => { const t = setInterval(refresh, 60000), off = on("call_summary", refresh); return () => { clearInterval(t); off(); }; }, []);
  return html`<main class="page dk"><${Stage} /><div class="dk-lists"><${MyCalls} /><${Callbacks} rows=${rows} /></div></main>`;
}
export default function Desk() {
  return use((s) => boss(s)) ? html`<${Owner} />` : html`<${Specialist} />`;
}
