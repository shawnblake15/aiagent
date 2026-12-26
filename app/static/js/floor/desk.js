// The desk at the right edge: the specialists and what they are doing, everybody who is waiting for a person, and you.
import { html, set, use, useState, useRef, useLayoutEffect, Key, Clock, Count, MicLevel, first } from "../parts.js";
import { cancelCount, stopListening } from "./deeds.js";

const open = (id) => id && set({ open: id });

function Person({ d }) {
  const call = use((s) => { const c = s.live[d.on_call]; return c ? { id: c.id, name: c.lead_name, since: c.transfer?.since } : null; });
  const ring = use((s) => { const id = s.ringing.find((i) => s.live[i]?.transfer?.to === d.name); return id ? s.live[id].lead_name : null; });
  const doing = call ? html`With ${call.name}` : d.on_call ? "On a call" : ring ? `Ringing for ${first(ring)}` : "Free";
  return html`<li><button type="button" class=${"mate " + (d.on_call ? "taken" : ring ? "called" : "free")} data-desk=${d.id} aria-disabled=${call ? null : "true"} onClick=${() => open(call?.id)}>
    <b class="cut">${d.name}</b><span class="cut">${doing}</span></button></li>`;
}

/** Longest wait first, one line each. What doesn't fit is one press away. */
function Waiting() {
  const all = use((s) => Object.values(s.live).filter((c) => c.needs?.level === 2).sort((a, b) => a.needs.since - b.needs.since).map((c) => c.id));
  const box = useRef(), [fits, setFits] = useState(3), [more, setMore] = useState(false);
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([e]) => setFits(Math.max(1, Math.floor(e.contentRect.height / 30))));
    watch.observe(box.current);
    return () => watch.disconnect();
  }, []);
  const shown = more || all.length <= fits ? all : all.slice(0, fits - 1);
  return html`<section class=${"waits" + (more && all.length > fits ? " all" : "")} aria-label="Waiting for a person"><h3 class="bell">${all.length ? `${all.length} waiting for a person` : "Nobody is waiting"}</h3>
    <ul ref=${box}>${shown.map((id) => html`<${Wait} key=${id} id=${id} />`)}
      ${all.length > fits && html`<li><button type="button" class="waiter more" onClick=${() => setMore(!more)}>${more ? "Show fewer" : `and ${all.length - shown.length} more`}</button></li>`}</ul></section>`;
}
function Wait({ id }) {
  const c = use((s) => { const c = s.live[id]; return c && { name: c.lead_name, text: c.needs?.text, since: c.needs?.since }; });
  return c && html`<li><button type="button" class="waiter" data-tip=${c.text} onClick=${() => open(id)}><span class="cut">${c.name}</span><${Clock} since=${c.since} /></button></li>`;
}

function You() {
  const count = use((s) => s.count), mine = use((s) => s.mine), hears = use((s) => s.hearing?.id), at = use((s) => s.desk.available);
  const them = use((s) => first(s.live[s.count?.id || s.mine?.id || s.hearing?.id]?.lead_name) || "the customer"), agent = use((s) => s.live[s.mine?.id]?.agent_name);
  if (count) return html`<div class="you on"><b>You</b><span>${count.left ? `Your microphone opens for ${them}` : "Allow the microphone in your browser"}</span><${Count} left=${count.left} onCancel=${cancelCount} /></div>`;
  if (mine) return html`<div class=${"you on live" + (mine.muted ? " muted" : "")}><button type="button" onClick=${() => open(mine.id)}><b>You <${Clock} since=${mine.since} /></b><span class="cut">Talking to ${mine.as === "customer" ? agent : them}</span></button>
    <div class="row"><${MicLevel} /><${Key} small icon=${mine.muted ? "muted" : "mic"} tip=${mine.muted ? "Unmute" : "Mute"} aria-pressed=${mine.muted ? "true" : "false"} onPress=${() => mine.mute(!mine.muted)} /></div></div>`;
  if (hears) return html`<div class="you on"><button type="button" onClick=${() => open(hears)}><b>You</b><span class="cut">Listening to ${them}</span></button><${Key} small onPress=${stopListening}>Stop listening<//></div>`;
  return html`<div class="you"><b>You</b><span>${at ? "Ready for calls" : "Not on a call"}</span></div>`;
}

export function Desk() {
  const people = use((s) => s.desks.filter((d) => d.id !== s.client).sort((a, b) => a.name.localeCompare(b.name)));
  return html`<aside class=${"desk" + (people.length > 4 ? " crowded" : "")} aria-label="The specialists' desk"><h2>Specialists</h2>
    ${people.length ? html`<ul class="people">${people.map((d) => html`<${Person} key=${d.id} d=${d} />`)}</ul>` : html`<p class="nobody">Nobody is at the desk. Specialists log in on their own computer and switch on Ready for calls.</p>`}
    <${Waiting} /><${You} /></aside>`;
}
