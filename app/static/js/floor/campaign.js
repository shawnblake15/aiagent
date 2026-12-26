// The bar above the board: the campaign that is running, how many lines it may use, and what today has brought.
// Idle is what the board says while there is nothing on it: the agents are still loading, calls wait, or no campaign has been started.
import { html, S, set, use, now, api, oops, say, ask, go, useState, useRef, useEffect, Key, Icon, num, count, clock, day, capital, list } from "../parts.js";

const act = (c, action, body = {}) => api("POST", `/api/campaigns/${c.id}/${action}`, body);

const pause = (c) => (c.status === "paused" ? act(c, "resume").then(() => say(`Resumed ${c.name}`)) : act(c, "pause").then(() => say(`Paused ${c.name}. Calls that are on now go on`)));
async function stop(c) {
  const left = c.states.waiting + c.states.retry;
  if (!await ask({ title: `Stop ${c.name}?`, text: `Calls that are on now go on until they end. ${left ? `${count(left, "person", "people")} won't be called any more` : "Nobody is left to call"}, and a stopped campaign can't be started again.`, yes: "Stop campaign", no: "Keep it", stop: true })) return;
  await act(c, "stop");
  say(`Stopped ${c.name}`);
}

/** Nobody will be called for now: it is paused, it is night over there, or everybody left waits for another try, at least `gap` seconds from now. */
export const quiet = (c, gap = 0) => c?.status === "paused" || (c?.status === "running" && (c.waiting_for_hours || (!c.states.waiting && c.next_retry - now() > gap)));

/** What is going on with it, in one line. */
function progress(c) {
  const { waiting, retry, done, skipped } = c.states;
  if (c.problem) return c.problem;
  if (c.waiting_for_hours) return `Goes on ${c.opens_at ? `${day(c.opens_at)} at ${clock(c.opens_at)}` : "when calling hours start"}`;
  if (c.status === "finished") return `Finished. ${count(done, "person", "people")} called`;
  if (c.status === "stopped") return `Stopped. ${count(done, "person", "people")} called`;
  return `${num(done + skipped)} of ${num(c.total)} done${waiting ? `, ${num(waiting)} waiting` : ""}${retry ? `, ${num(retry)} to try again` : ""}`;
}

/** The row of lamps: how many calls may run at once. Click or drag along it, or use minus and plus. */
function Lines({ c }) {
  const max = use((s) => s.max_calls), used = use((s) => [...Object.values(s.live), ...Object.values(s.dialing)].filter((x) => x.campaign_id === c.id).length);
  const [mine, setMine] = useState(null), timer = useRef(), row = useRef(), n = mine ?? c.concurrency;
  useEffect(() => { setMine(null); }, [c.concurrency]);
  useEffect(() => () => clearTimeout(timer.current), []);
  const want = (to, wait = 500) => {
    to = Math.max(1, Math.min(max, to));
    setMine(to);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => (to === c.concurrency ? setMine(null) : act(c, "lines", { concurrency: to }).catch((e) => { setMine(null); oops(e); })), wait);
  };
  const point = (e) => { const r = row.current.getBoundingClientRect(); return Math.ceil(((e.clientX - r.left) / r.width) * max); };
  const step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 };
  return html`<div class="lines"><p><b>${used}</b> of ${n} lines in use</p>
    <${Key} small again class="round" icon="minus" tip="One line less. Calls that are on now go on" disabled=${n <= 1} onPress=${() => want(n - 1)} />
    <div class="lamps" ref=${row} role="slider" tabindex="0" aria-label="Lines this campaign may use" aria-valuemin="1" aria-valuemax=${max} aria-valuenow=${n} data-tip="Click or drag to set how many calls run at once"
      onPointerDown=${(e) => { e.currentTarget.setPointerCapture(e.pointerId); want(point(e), 1e6); }} onPointerMove=${(e) => e.currentTarget.hasPointerCapture(e.pointerId) && want(point(e), 1e6)} onPointerUp=${(e) => want(point(e), 0)}
      onKeyDown=${(e) => { if (step[e.key]) { e.preventDefault(); e.stopPropagation(); want(n + step[e.key]); } }}>
      ${Array.from({ length: max }, (_, i) => html`<i class=${i < n ? (i < used ? "used" : "open") : i < used ? "used late" : ""}></i>`)}</div>
    <${Key} small again class="round" icon="plus" tip="One line more" disabled=${n >= max} onPress=${() => want(n + 1)} /></div>`;
}

function Today() {
  const t = use((s) => s.today) || {};
  const all = [["dialed", t.dialed], ["answered", t.answered], ["talked", t.talked], ["interested", t.interested], ["handed over", t.transferred], ["missed", t.missed], ["won", t.won]];
  return html`<dl class="today" aria-label="Today">${all.map(([words, n]) => html`<div class=${words.replace(" ", "-")}><dt>${words}</dt><dd>${num(n)}</dd></div>`)}</dl>`;
}

export function Campaign({ rest }) {
  const c = use((s) => s.campaign), ready = use((s) => s.ready), on = c?.status === "running", paused = c?.status === "paused";
  if (!c || !(on || paused)) return html`<header class="campaign none"><div class="what"><b>${c ? c.name : "No campaign is running"}</b>${(c || !rest) && html`<p>${c ? progress(c) : "Choose who gets a call, and the agents start dialing"}</p>`}</div>
    ${!rest && html`<${Key} kind="main" icon="plus" onPress=${() => go("campaigns", "", { new: 1 })}>Start a campaign<//>`}<${Today} /></header>`;
  const { done, skipped, calling, retry } = c.states, part = (n) => ({ width: (100 * n) / Math.max(1, c.total) + "%" });
  return html`<header class=${"campaign" + (paused ? " paused" : "")}>
    <${Key} class="go" icon=${paused ? "play" : "pause"} kind=${paused ? "main" : "plain"} disabled=${paused && !ready} why="The agents are still getting ready" tip=${paused ? "Resume calling" : "Pause. Calls that are on now go on"}
      onPress=${() => pause(c)} />
    <${Key} small kind="quiet" icon="stop" class="end" tip="Stop this campaign" onPress=${() => stop(c)} />
    <div class="what"><p class="cut"><b>${c.name}</b>${(paused || c.waiting_for_hours) && html` <span class="pill strong">${paused ? "Paused" : "Outside calling hours"}</span>`}</p>
      ${c.problem ? html`<p class="problem" data-tip=${c.problem}><${Icon} name="warn" />${c.problem}</p>` : html`<p class="cut">${progress(c)}</p>
      <div class="progress" role="img" aria-label=${progress(c)}><i class="done" style=${part(done + skipped)}></i><i class="calling" style=${part(calling)}></i><i class="retry" style=${part(retry)}></i></div>`}</div>
    <${Lines} c=${c} /><${Today} /></header>`;
}

/* ---------- Nothing on the board ---------- */
export function Idle() {
  const ready = use((s) => s.ready), parts = use((s) => s.health?.services) || [], staffed = use((s) => s.agents.length > 0), c = use((s) => s.campaign);
  if (!ready) return html`<div class="idle"><div class="empty"><h2>The agents are getting ready</h2><p>After a start this takes about a minute. You don't have to do anything.</p>
    <ul class="parts">${parts.map((p) => html`<li class=${p.up ? "up" : ""}>${p.up ? html`<${Icon} name="check" />` : html`<span class="busy"></span>`}${p.label}${p.up ? " is ready" : " is loading"}</li>`)}</ul></div></div>`;
  if (quiet(c)) return html`<div class="idle"><div class="empty"><h2>${c.status === "paused" ? "Calls are paused" : c.waiting_for_hours ? "Outside calling hours" : "Everybody has been called"}</h2>
    <p>${c.problem || (c.status === "paused" ? "Nobody is called until you resume." : c.waiting_for_hours ? `${c.name} ${progress(c).replace("Goes", "goes")}, by itself.` : `${count(c.states.retry, "person gets", "people get")} another call, the next one at ${clock(c.next_retry)}. That happens by itself.`)}</p>
    <div class="row">${c.status === "paused" && html`<${Key} kind="main" icon="play" onPress=${() => pause(c)}>Resume calling<//>`}<${Key} icon="mic" onPress=${() => set({ talk: {} })}>Talk to an agent<//></div></div></div>`;
  return html`<div class="idle"><div class="empty"><h2>${staffed ? "All lines are free" : "There is no agent yet"}</h2><p>${staffed ? "Start a campaign and every call appears here, with a cord to the agent who is talking. Or hear for yourself how an agent sounds." : "Create one, choose how it sounds, and it can start calling."}</p>
    <div class="row">${staffed ? html`<${Key} kind="main" icon="phone" onPress=${() => go("campaigns", "", { new: 1 })}>Start a campaign<//><${Key} icon="mic" onPress=${() => set({ talk: {} })}>Talk to an agent<//>` : html`<${Key} kind="main" icon="plus" onPress=${() => go("agents", "new")}>Create an agent<//>`}</div></div></div>`;
}
