// The shell: the bar at the top, the page that belongs to the address, messages, and the way in.
//
// A page is js/pages/<name>.js with css/<name>.css. Its default export is a component that gets {id, q} from the address #/<name>/<id>?q=… .
// Both files are loaded when the page is opened for the first time.
// The dialog for talking to an agent (js/talk.js) opens from anywhere with set({talk: {agentId, leadId}}).
// Whoever opens a microphone puts the call in S.mine (see store.js), so that every page shows it and can end it.
import { html, render, useEffect, S, set, use, api, href, connect, logout, keep, oops, first, seconds, count, Icon, Key, HoldKey, Menu, Clock, Toasts, Question, startTips } from "./parts.js";
import { Later } from "./later.js";
import "./floor/voices.js";           // follows the voices from the start, whatever page is open

const PAGES = { floor: "Floor", campaigns: "Campaigns", leads: "Leads", calls: "Calls", agents: "Agents", desk: "Desk", results: "Results", settings: "Settings" };

/* ---------- The bar at the top ---------- */
/** What is wrong with the machine, in words, or "" when all is well. */
function trouble(h) {
  if (!h) return "";
  const down = h.services.find((s) => !s.up);
  if (h.ready && down) return `${down.label} is starting again`;
  if (h.voice === "clear") return "Using the backup voice";
  if (h.gpu?.temp_c >= 84) return `Graphics card is at ${h.gpu.temp_c} °C`;
  if (h.gpu && h.gpu.used_mb > h.gpu.total_mb * 0.92) return "Graphics memory is nearly full";
  return "";
}
function Machine() {
  const h = use((s) => s.health), ready = use((s) => s.ready), wrong = trouble(h), r = h?.replies;
  return html`<div class="machine push">
    ${r?.n > 0 && html`<span class="replies" data-tip=${`The last ${count(r.n, "answer")}: ${seconds(r.listen)} to hear that the customer is done, ${seconds(r.think)} to think, ${seconds(r.speak)} to speak`}>
      Replies in <b>${seconds(r.p50)}</b><span class="most">, most under <b>${seconds(r.p95)}</b></span></span>`}
    <a class=${"well" + (wrong ? " bad" : "")} href=${href("settings", "machine")} data-tip=${h?.gpu ? `Graphics memory ${(h.gpu.used_mb / 1024).toFixed(1)} of ${Math.round(h.gpu.total_mb / 1024)} GB, ${h.gpu.temp_c} °C` : "State of the machine"}>
      ${wrong ? html`<${Icon} name="warn" />${wrong}` : ready ? "Ready" : html`<span class="busy"></span> Getting ready`}</a></div>`;
}

/** The call your own microphone is on, wherever you are in the app. */
function OnCall() {
  const mine = use((s) => s.mine), call = use((s) => s.live[s.mine?.id]);
  if (!mine) return null;
  return html`<div class="oncall"><a href=${href("floor")} onClick=${() => set({ open: mine.id })}>${mine.as === "customer" ? `Playing ${first(call?.lead_name) || "the customer"}` : `Talking to ${first(call?.lead_name)}`}</a>
    <${Clock} since=${mine.since} />
    <${Key} small kind="quiet" icon=${mine.muted ? "muted" : "mic"} tip=${mine.muted ? "Unmute" : "Mute"} onPress=${() => mine.mute(!mine.muted)} aria-pressed=${mine.muted ? "true" : "false"} />
    <${HoldKey} small onDone=${mine.hangup}>Hold to end<//></div>`;
}

function Top() {
  const me = use((s) => s.me), page = use((s) => pageOf(s)), theme = use((s) => s.theme || document.documentElement.dataset.theme), mine = use((s) => !!s.mine), ready = use((s) => s.ready);
  const boss = me.role === "admin", night = theme === "night";
  return html`<header class="top">
    <a class="brand" href=${href(boss ? "floor" : "desk")} aria-label="Switchboard"><svg viewBox="0 0 34 18" fill="none" aria-hidden="true"><path d="M5 5 C 10 18, 24 18, 29 5" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/><circle cx="5" cy="4.5" r="4" fill="var(--agent)"/><circle cx="29" cy="4.5" r="4" fill="var(--customer)"/></svg><span>Switchboard</span></a>
    <nav class="nav" aria-label="Pages">${Object.entries(PAGES).filter(([id]) => boss || id === "desk").map(([id, words]) => html`<a href=${href(id)} data-text=${words} aria-current=${id === page ? "page" : null}>${words}</a>`)}</nav>
    ${boss ? html`<${Machine} />` : html`<span class="push"></span>`}
    <div class="acts">${mine ? html`<${OnCall} />` : boss && html`<${Key} kind="main" icon="mic" disabled=${!ready} why="The agents are still getting ready" onPress=${() => set({ talk: {} })}>Talk to an agent<//>`}
      <${Key} kind="quiet" icon=${night ? "sun" : "moon"} tip=${night ? "Day colours" : "Night colours"} onPress=${() => paint(night ? "day" : "night", true)} />
      <${Menu} kind="quiet" icon="person" tip=${me.name} items=${me.id === "owner" ? [{ words: "Settings", icon: "gear", href: href("settings") }] : [...(boss ? [{ words: "Settings", icon: "gear", href: href("settings") }] : []),
        { words: "Log out", icon: "person", disabled: mine, hint: mine && "End your call first", onPress: () => api("POST", "/api/logout").finally(logout) }]} note=${me.id === "owner" ? "You are the owner, at the computer Switchboard runs on." : `${me.name}, ${boss ? "supervisor" : "specialist"}`} /></div></header>`;
}

/* ---------- Which page ---------- */
const pageOf = (s) => (s.me?.role !== "admin" ? "desk" : PAGES[s.route.page] ? s.route.page : "floor");
function App() {
  const phase = use((s) => s.phase), online = use((s) => s.online), page = use(pageOf), route = use((s) => s.route), talk = use((s) => s.talk);
  const waiting = use((s) => Object.values(s.live).filter((c) => c.needs?.level === 2).length);
  useEffect(() => { document.title = (waiting ? `${count(waiting, "call")} waiting, ` : "") + (phase === "on" && page !== "floor" ? PAGES[page] + ", " : "") + "Switchboard"; }, [waiting, page, phase]);
  if (phase === "starting") return html`<div class="page"><div class="empty"><span class="busy"></span><p>Connecting to Switchboard</p></div></div>`;
  if (phase === "login") return html`<${Later} from="./pages/login.js" css="login" /><${Toasts} />`;
  return html`<${Top} />
    ${!online && html`<div class="band" role="alert"><span class="busy"></span>The connection to Switchboard is lost. Calls go on without this page. Connecting again.</div>`}
    ${page === "floor" ? html`<${Later} key="floor" from="./floor/board.js" css="floor" />` : html`<${Later} key=${page} from=${`./pages/${page}.js`} css=${page} id=${route.id} q=${route.q} />`}
    ${talk && html`<${Later} key="talk" quiet from="./talk.js" css="talk" name="Talk" />`}
    <${Question} /><${Toasts} />`;
}

/* ---------- Colours ---------- */
function paint(theme, remember) {
  document.documentElement.dataset.theme = theme;
  if (remember) { keep("theme", theme); set({ theme }); } else set({ theme: S.theme });
  dispatchEvent(new Event("themechange"));                   // for what is drawn on a canvas
}
matchMedia("(prefers-color-scheme: light)").addEventListener("change", (e) => { if (!S.theme) paint(e.matches ? "day" : "night"); });

addEventListener("unhandledrejection", (e) => { console.error(e.reason); if (e.reason instanceof Error && !(e.reason instanceof TypeError)) oops(e.reason); });
startTips();
connect();
render(html`<${App} />`, document.getElementById("app"));
