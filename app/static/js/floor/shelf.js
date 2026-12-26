// The shelf at the bottom: the call that is open. Who it is and why they matter, what is being said, and the keys to step in.
import { html, S, set, use, api, now, useState, useEffect, useLayoutEffect, useRef, useText, Settle, Key, HoldKey, Menu, Icon, Clock, Ago, MicLevel, href, first, mmss, list, capital, result } from "../parts.js";
import { post, freePeople, handOver, stopRinging, hangUp, listenIn, takeOver, cancelCount } from "./deeds.js";
import { outcome } from "./strips.js";
import { Tape } from "./tape.js";
import { Safely } from "../later.js";

/* ---------- Who ---------- */
function Who({ call, live, over }) {
  const lead = call.lead || {}, mine = use((s) => s.mine?.id === call.id), others = call.listeners.filter((name) => name !== (S.desk.name || S.me.name));
  const about = [lead.company, call.phone_text].filter(Boolean).join(", "), facts = (over?.brief?.facts || call.facts || []).slice(0, 4);
  return html`<section class="who"><h2>${call.lead_name || "Unknown caller"}</h2>
    <p class="quiet-ink">${live ? html`<${Clock} since=${call.started} /> with ${mine ? "you" : call.person || call.agent_name}` : html`${mmss(over.at - call.started)} with ${call.agent_name}, ended <${Ago} ts=${over.at} />`}</p>
    ${about && html`<p class="quiet-ink cut">${about}</p>`}
    ${live && others.length > 0 && html`<p class="quiet-ink">${list(others)} ${others.length > 1 ? "are" : "is"} listening in</p>`}
    ${over ? html`<p class="gist"><b>${outcome(over)}</b>${over.brief?.summary && over.brief.summary !== outcome(over) + "." && html`<span>${over.brief.summary}</span>`}</p>` : call.note && html`<p class="gist">${call.note}</p>`}
    ${facts.length > 0 && html`<ul class="facts">${facts.map((f) => html`<li>${capital(f)}</li>`)}</ul>`}
    ${lead.last_summary && html`<p class="quiet-ink last" data-tip=${lead.last_summary}>Last time: ${lead.last_summary}</p>`}
    ${lead.notes && html`<p class="quiet-ink last" data-tip=${lead.notes}>${lead.notes}</p>`}</section>`;
}

/* ---------- Whispering ---------- */
const READY = ["Slow down a little", "Ask why they hesitate", "Offer a callback"];
function Whisper({ call }) {
  const [text, setText] = useState(""), [done, setDone] = useState(""), field = useRef(), asked = use((s) => s.whisper === call.id), agent = call.agent_name;
  const person = call.person || call.mode === "bridged" || call.mode === "connecting";
  useLayoutEffect(() => { if (asked) { field.current?.focus(); set({ whisper: null }); } }, [asked]);
  useEffect(() => { if (!done) return; const timer = setTimeout(() => setDone(""), 5000); return () => clearTimeout(timer); }, [done]);
  const send = async (words, how = "note") => {
    words = words.trim();
    if (!words) { field.current.focus(); return; }
    await post(call.id, how, { text: words });
    setText((now) => (now.trim() === words ? "" : now));
    setDone(how === "say" ? `${agent} says it next` : `${agent} has your note`);
    field.current?.focus();
  };
  if (person) return html`<p class="no-whisper quiet-ink">${call.person || "A colleague"} has this call, so there is no agent to whisper to.</p>`;
  return html`<form class="whisper" onSubmit=${(e) => e.preventDefault()}>
    <div class="say"><input class="input" ref=${field} value=${text} maxlength="300" autocomplete="off" aria-label=${`Whisper to ${agent}. The customer can't hear it`} placeholder=${done ? "" : `Whisper to ${agent}`}
        onInput=${(e) => { setText(e.target.value); setDone(""); }} onKeyDown=${(e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); if (!e.repeat) e.currentTarget.form.querySelector(".send").click(); } if (e.key === "Escape" && !text) e.target.blur(); }} />
      <span class="done" role="status">${done && html`<${Icon} name="check" />${done}`}</span></div>
    <${Key} class="send" onPress=${() => send(text)} disabled=${!text.trim()} why="Write a note first">Send note<//>
    <${Key} kind="quiet" onPress=${() => send(text, "say")} disabled=${!text.trim()} why=${`Write what ${agent} should say`} tip=${`${agent} says exactly these words to the customer`}>Say this now<//>
    <div class="ready">${READY.map((words) => html`<${Key} small kind="quiet" onPress=${() => send(words)} tip=${`Whisper this to ${agent}`}>${words}<//>`)}</div></form>`;
}

/* ---------- Keys ---------- */
function HandOver({ call }) {
  const people = use((s) => s.desks.filter((d) => d.id !== s.client).sort((a, b) => a.name.localeCompare(b.name))), free = use((s) => freePeople(s).map((d) => d.id));
  const phone = use((s) => (call.channel === "phone" && s.phone?.can_transfer && s.settings.transfer_phone) || ""), names = use((s) => Object.fromEntries(s.desks.map((d) => [d.id, s.live[d.on_call]?.lead_name || ""])));
  if (call.transfer?.status === "ringing") return html`<${Key} class="big two" icon="close" onPress=${() => stopRinging(call.id)} tip=${`${call.agent_name} carries on with the call`}>Stop ringing<//>`;
  const person = !!call.person || call.mode === "bridged" || call.mode === "connecting";
  const items = [{ words: free.length || !phone ? "Whoever is free" : `Call ${phone}`, icon: "people", disabled: !free.length && !phone, onPress: () => handOver(call.id) },
    ...people.map((d) => ({ words: d.name, icon: "person", hint: free.includes(d.id) ? "Free" : d.on_call ? (names[d.id] ? `With ${first(names[d.id])}` : "On a call") : "Being called", disabled: !free.includes(d.id), onPress: () => handOver(call.id, d) }))];
  return html`<${Menu} big up left icon="hand" items=${items} label="Hand over" disabled=${person || (!free.length && !phone)} note=${free.length || phone ? null : "Nobody is free at the desk."}
    why=${person ? `${call.person || "A colleague"} has this call` : people.length ? "Nobody is free at the desk right now" : "Nobody is at the desk. Specialists log in on their own computer"} />`;
}

function Keys({ call }) {
  const mine = use((s) => (s.mine?.id === call.id ? s.mine : null)), count = use((s) => (s.count?.id === call.id ? s.count : null)), hears = use((s) => s.hearing?.id === call.id), busy = use((s) => !!s.mine);
  const them = first(call.lead_name) || "the customer", person = !mine && (call.person || (call.mode === "bridged" && "A colleague"));
  const end = html`<${HoldKey} class="big" onDone=${mine ? mine.hangup : () => hangUp(call.id)} label=${`Hold to hang up on ${call.lead_name}`}>Hold to hang up<//>`;
  if (mine) return html`<section class="keys mine"><div class="line-up"><${Key} class="big" icon=${mine.muted ? "muted" : "mic"} aria-pressed=${mine.muted ? "true" : "false"} onPress=${() => mine.mute(!mine.muted)}>${mine.muted ? "Unmute" : "Mute"}<//>
      ${mine.giveBack && html`<${Key} class="big wide" kind="main" icon="back" disabled=${!mine.connected} why="You can give the call back once you are connected" onPress=${mine.giveBack}>Give back to ${call.agent_name}<//>`}${end}</div>
    <div class="own"><${MicLevel} /><p role="status">${mine.trouble || (mine.muted ? `Muted. ${mine.as === "customer" ? call.agent_name : them} can't hear you` : mine.as === "customer" ? `${call.agent_name} hears you` : mine.connected ? `${them} hears you` : `Connecting you with ${them}`)}</p></div></section>`;
  return html`<section class="keys"><div class="line-up">
      <${Key} class="big" icon="listen" aria-pressed=${hears ? "true" : "false"} onPress=${() => listenIn(call.id)} tip=${hears ? "Stop listening" : "The customer can't notice it. The L key does the same"} disabled=${busy} why="You are on a call yourself">${hears ? "Listening" : "Listen in"}<//>
      <${Key} class="big" icon="whisper" disabled=${!!person} why=${`${person} has this call`} onPress=${() => set({ whisper: call.id })}>Whisper<//>
      ${count ? html`<${Key} class="big tick" icon=${count.left ? null : "mic"} data-left=${count.left} onPress=${cancelCount}>Cancel<//>` : html`<${Key} class="big" icon="mic" disabled=${!!person || busy} why=${person ? `${person} has this call` : "You are on a call yourself"} onPress=${() => takeOver(call.id)}>Take over<//>`}
      <${HandOver} call=${call} />${end}</div>
    <${Whisper} call=${call} /></section>`;
}

/** The call is over: what came out of it, and where to find it. */
const After = ({ over }) => html`<section class="keys after"><p>${over.brief ? over.brief.next_step || "Nothing is left to do." : "The summary is being written."}</p>
  <div class="row"><a class="key" href=${href("calls", over.id)}><${Icon} name="play" /><span>Open the recording</span></a></div></section>`;

/* ---------- Nothing is open ---------- */
function Latest() {
  const mine = use((s) => s.ended.filter((e) => e.brief).slice(0, 12)), [older, setOlder] = useState([]), none = use((s) => !Object.keys(s.live).length);
  useEffect(() => { api("GET", "/api/calls?page=1&size=12").then((r) => setOlder(r.rows), () => {}); }, []);
  const all = [...mine.map((e) => e.brief), ...older.filter((c) => !mine.some((e) => e.id === c.id))].sort((a, b) => (b.ended || b.started) - (a.ended || a.started)).slice(0, 12);
  return html`<section class="latest"><header>${none ? html`<h2>${all.length ? "The last calls" : "No calls yet"}</h2>` : html`<h2>Pick a call to open it here</h2><p class="quiet-ink">The arrow keys move between the calls, and Enter opens one.</p>`}</header>
    ${all.length > 0 && html`<ul>${all.map((c) => html`<li key=${c.id}><a href=${href("calls", c.id)}><b class="cut">${c.lead_name}</b><span class="cut">${result(c)}</span><small>${c.duration ? mmss(c.duration) + " " : ""}with ${c.agent_name}</small></a></li>`)}</ul>`}</section>`;
}

function Dialing({ d }) {
  const words = useText(() => `The phone has been ringing for ${mmss(now() - d.since)}`);
  return html`<section class="who"><h2 class="cut">${d.lead_name}</h2><p class="quiet-ink">${d.phone_text}</p><p class="gist">With ${d.agent_name} when they pick up</p></section>
    <div class="talk waiting"><p ref=${words}></p></div><section class="keys"><div class="line-up"><${HoldKey} class="big" onDone=${() => hangUp(d.call_id)}>Hold to hang up<//></div></section>`;
}

export function Shelf() {
  const id = use((s) => s.open), call = use((s) => s.live[id]), dial = use((s) => s.dialing[id]), over = use((s) => (id && !s.live[id] ? s.ended.find((e) => e.id === id && e.call) : null)), mine = use((s) => s.mine?.id === id);
  const shown = call || over?.call, state = !id || !(shown || dial) ? "closed" : dial ? "dial" : over ? "over" : mine ? "mine" : "live";
  if (state === "closed") return html`<${Settle} of="closed"><section class="shelf closed" aria-label="The open call"><${Latest} /></section><//>`;
  return html`<${Settle} of=${id + state}><section class="shelf" aria-label=${`The call with ${(shown || dial).lead_name}`}>
    ${dial && !shown ? html`<${Dialing} d=${dial} />` : html`<${Who} call=${shown} live=${!!call} over=${over} /><${Safely} key=${id} quiet><${Tape} id=${id} call=${shown} live=${!!call} end=${over?.at} /><//>
      ${call ? html`<${Keys} call=${call} />` : html`<${After} over=${over} />`}`}
    <${Key} small kind="quiet" class="shut" icon="close" tip="Close this call. Escape does the same" onPress=${() => set({ open: null })} /></section><//>`;
}
