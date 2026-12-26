// The floor: the campaign on top, a strip for every call with its cord to the agent and to the people at the desk, and the opened call below.
// Here is what belongs to all of it: which call sits where, which one is open, the keyboard, and the sound for somebody who has waited long.
import { html, S, set, use, keep, now, useState, useEffect, useLayoutEffect, useRef, useTick, Key, Clock, count } from "../parts.js";
import { chime } from "../audio.js";
import { arrange, alike } from "./places.js";
import { Strip } from "./strips.js";
import { Cords } from "./cords.js";
import { calm } from "./beat.js";
import { Campaign, Idle, quiet } from "./campaign.js";
import { Desk } from "./desk.js";
import { Shelf } from "./shelf.js";
import { Later } from "../later.js";
import { listenIn, cancelCount } from "./deeds.js";

const calls = (s) => Object.values(s.live), waiting = (s) => calls(s).filter((c) => c.needs?.level === 2).sort((a, b) => a.needs.since - b.needs.since);

/* ---------- Which call sits where ---------- */
let kept = [];                         // survives a visit to another page
function usePlaces(rows) {
  const [places, setPlaces] = useState(kept), left = useRef(0);
  useLayoutEffect(() => {
    const look = () => {
      const t = now(), over = rows.current?.matches(":hover, :focus-within");
      if (over) left.current = t;
      const all = [...calls(S).sort((a, b) => a.line - b.line).map((c) => ({ id: c.id, agent: c.agent_id, live: true })), ...Object.values(S.dialing).map((d) => ({ id: d.call_id, agent: d.agent_id, since: d.since }))];
      const camp = S.campaign, on = camp && ["running", "paused"].includes(camp.status), busy = new Set(all.map((c) => c.agent));
      const rest = quiet(camp, kept.length ? 120 : 0) && !all.length && kept.every((p) => p.free != null && t - p.free > 20);      // nothing will come soon
      const next = arrange(kept, {
        calls: all, t, lines: on && !rest ? camp.concurrency : 0, away: t - left.current > 3,
        order: S.agents.map((a) => a.id).filter((id) => busy.has(id) || (on && camp.agent_ids.includes(id)) || kept.some((p) => p.home === id)),
        // A result can be read for four seconds. The words for it come a moment after the call.
        seen: (p) => { const e = S.ended.find((x) => x.id === p.call), known = !e || e.brief || e.status; return t - p.free > (known ? 4 : 9); },
      });
      if (!alike(kept, next)) setPlaces((kept = next));
    };
    look();
    const timer = setInterval(look, 400);
    return () => clearInterval(timer);
  }, []);
  return places;
}

/* ---------- Which call is open ---------- */
/** Whoever has waited longest, or else whoever is most interested. */
export const best = (s = S) => waiting(s)[0] || calls(s).sort((a, b) => (b.score ?? -1) - (a.score ?? -1) || a.started - b.started)[0];
function useOpening(shelf) {
  const gone = use((s) => !!s.open && !s.live[s.open] && !s.dialing[s.open]), none = use((s) => s.open === undefined && calls(s).length > 0);
  useEffect(() => { if (none) set({ open: best()?.id }); }, [none]);
  useEffect(() => {                                           // the call is over: after a while the next one, unless somebody is still busy with this one
    if (!gone) return;
    const timer = setInterval(() => { if (!shelf.current?.matches(":hover, :focus-within") && best()) set({ open: best().id }); }, 8000);
    return () => clearInterval(timer);
  }, [gone]);
}

/* ---------- Keyboard: arrows move between the calls, Enter opens, Escape closes, L listens ---------- */
function keys(e) {
  if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return;
  const at = e.target.matches?.("body, html") ? null : e.target, typing = at?.matches("input, textarea, select");
  if (e.key === "Escape") {
    if (S.count) cancelCount(); else if (S.open && !S.tuning && !typing) set({ open: null });
    return;
  }
  if (typing) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    if (at?.closest(".tape, [role=menu], [role=radiogroup], [role=slider]")) return;
    const faces = [...document.querySelectorAll(".strip button.face")], i = faces.indexOf(at), open = faces.findIndex((f) => f.dataset.call === S.open);
    const to = i >= 0 ? i + (e.key === "ArrowDown" ? 1 : -1) : Math.max(0, open);
    faces[Math.max(0, Math.min(faces.length - 1, to))]?.focus();
    e.preventDefault();
  }
  if (e.key.toLowerCase() === "l" && !e.repeat) {
    const id = at?.closest(".strip")?.querySelector(".face")?.dataset.call || S.open;
    if (S.live[id]) listenIn(id);
  }
}

/* ---------- The short sound for everybody who has waited 40 seconds ---------- */
const rung = new Map();                // call id -> since when it waits, once the sound was played
function useChime() {
  useEffect(() => {
    for (const c of waiting(S)) if (now() - c.needs.since > 40) rung.set(c.id, c.needs.since);        // not for those who waited before the page was opened
    let last = 0;
    const timer = setInterval(() => {
      const late = waiting(S).filter((c) => now() - c.needs.since > 40 && rung.get(c.id) !== c.needs.since);
      late.forEach((c) => rung.set(c.id, c.needs.since));
      for (const id of rung.keys()) if (!S.live[id]) rung.delete(id);
      if (late.length && S.sound && !S.mine && S.online && now() - last > 5) { last = now(); chime().catch(() => {}); }
    }, 1000);
    return () => clearInterval(timer);
  }, []);
}

function Heading() {
  const need = use((s) => { const w = waiting(s); return { n: w.length, id: w[0]?.id, since: w[0]?.needs.since }; }), on = use((s) => calls(s).length), dialing = use((s) => Object.keys(s.dialing).length), sound = use((s) => s.sound);
  return html`<div class="board-head">
    <p class="legend"><span><i class="a"></i>Agent</span><span><i class="c"></i>Customer</span></p>
    <h1>${need.n ? html`<button type="button" class="need" onClick=${() => set({ open: need.id })}><b>${count(need.n, "call needs", "calls need")} a person</b>, ${need.n > 1 ? "longest" : "waiting"} <${Clock} since=${need.since} /></button>`
      : html`${on ? `${on} on the phone` : "Nobody on the phone"}${dialing ? `, ${dialing} dialing` : ""}`}</h1>
    ${need.n > 0 && html`<span class="also">${on} on the phone${dialing ? `, ${dialing} dialing` : ""}</span>`}
    <${Key} small kind="quiet" icon=${sound ? "sound" : "silent"} aria-pressed=${sound ? "false" : "true"} tip=${sound ? "A short sound plays when somebody has waited 40 seconds. Turn it off" : "The sound for long waits is off. Turn it on"}
      onPress=${() => { keep("sound", !sound); set({ sound: !sound }); if (!sound) chime().catch(() => {}); }} /></div>`;
}

/** While nobody is on the phone an agent's cords hang from the plate. */
const HANG = [[26, "C66 26 102 40 102 104V186", 102, 186], [50, "C50 50 71 62 71 112V150", 71, 150], [74, "C32 74 42 82 42 108V116", 42, 116]];
const Resting = () => html`<svg class="resting" viewBox="0 0 120 212" preserveAspectRatio="xMinYMid" aria-hidden="true">${HANG.map(([y, way, x, end]) => html`
  <path class="shade" d=${`M13 ${y}${way}`} /><path d=${`M13 ${y}${way}`} /><rect class="metal" x="-2" y=${y - 3.5} width="4" height="7" rx="1" /><rect x="1.5" y=${y - 4.5} width="13" height="9" rx="2.5" />
  <g transform=${`translate(${x} ${end})`}><rect class="metal" x="-1.6" y="14" width="3.2" height="11" rx="1.6" /><rect class="metal" x="-3.5" y="12" width="7" height="4.5" rx="1" /><rect x="-4.5" width="9" height="13" rx="2.5" /></g>`)}</svg>`;

function Agent({ id, places }) {
  const agent = use((s) => s.agents.find((a) => a.id === id)), on = use((s) => calls(s).filter((c) => c.agent_id === id).length), dialing = use((s) => Object.values(s.dialing).filter((d) => d.agent_id === id).length), tuning = use((s) => s.tuning === id);
  const name = agent?.name || "Agent", ready = use((s) => s.ready), rest = !places.length;
  return html`<section class="group" data-agent=${id} style=${{ "--n": places.length || 1 }}>
    <button type="button" class="agent" aria-pressed=${tuning ? "true" : "false"} aria-label=${`How ${name} sounds`} onClick=${() => set({ tuning: tuning ? null : id })}>
      <span class="who cut" style=${{ "--chars": name.length }}>${name}</span><span class="load"><span>${on ? `${on} on the phone` : !rest ? "Not on the phone" : ready ? "Ready" : "Getting ready"}</span>${dialing > 0 && html`<span>${dialing} dialing</span>`}</span><span class="how">How ${name} sounds</span></button>
    ${rest ? html`<${Resting} />` : html`<ol class="rows">${places.map((p) => html`<${Strip} key=${p.key} place=${p} />`)}</ol>`}</section>`;
}

export default function Floor() {
  const floor = useRef(), rows = useRef(), shelf = useRef(), board = useRef();
  const places = usePlaces(rows), rest = !places.length, agents = use((s) => s.agents.slice(0, 4).map((a) => a.id)), homes = rest ? agents : [...new Set(places.map((p) => p.home))], tuning = use((s) => s.tuning);
  useOpening(shelf);
  useChime();
  useTick(() => floor.current.classList.toggle("blink", calm.matches || now() % 1 < 0.5));       // for the time of whoever has waited 40 seconds
  useEffect(() => { document.addEventListener("keydown", keys); return () => document.removeEventListener("keydown", keys); }, []);
  useLayoutEffect(() => {                                     // one line per strip when two would not fit, and less on the plate of an agent with few calls
    const box = rows.current, look = () => {
      const row = box.querySelector(".strip")?.offsetHeight, plates = [...box.querySelectorAll(".agent")].map((el) => [el, el.offsetHeight]);
      box.classList.toggle("tight", row < 30);
      box.classList.toggle("roomy", row > 43);
      for (const [el, h] of plates) { el.classList.toggle("low", h < 124); el.classList.toggle("flat", h < 72); }
    };
    const watch = new ResizeObserver(look);
    watch.observe(box);
    look();
    return () => watch.disconnect();
  }, [places]);
  return html`<main class="floor" ref=${floor} style=${{ "--n": Math.max(places.length, 5), "--groups": homes.length }}>
    <${Campaign} rest=${rest} />
    <div class=${"board" + (rest ? " rest" : "")} ref=${board}>${rest ? html`<${Idle} />` : html`<${Cords} board=${board} places=${places} /><${Heading} />`}
      <div class="groups" ref=${rows}>${homes.map((id) => html`<${Agent} key=${id} id=${id} places=${places.filter((p) => p.home === id)} />`)}</div><${Desk} /></div>
    <div class="under" ref=${shelf}><${Shelf} />
      ${tuning && html`<div class="tuning"><${Later} quiet key=${tuning} from="./floor/sound.js" css="sound" name="SoundPanel" agentId=${tuning} onClose=${() => set({ tuning: null })} /></div>`}</div></main>`;
}
