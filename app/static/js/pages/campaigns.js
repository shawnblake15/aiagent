// Campaigns. Three views of one address: all of them (#/campaigns), one of them (#/campaigns/<id>), and starting a new one (#/campaigns?new=1).
// Other pages can open the new one filled in: ?new=1&list=Renewals, &status=new,no_answer or &leads=<id>,<id>
// The running campaign arrives with the events (S.campaign), the others are asked for when something about them can have changed.
import { html, S, set, use, on, api, go, href, say, ask, useState, useEffect, useRef, useMemo, Key, Icon, Field, Choice, Table, Pager, Empty, Clock, Ago, Settle,
  num, count, list, capital, when, day, clock, mmss, first, result, OUTCOME, STATUS } from "../parts.js";

const people = (n) => count(n, "person", "people");
const open = (c) => c.status === "running" || c.status === "paused";
const called = (c) => c.total - c.states.waiting - c.states.skipped;            // at least once
const sum = (o) => Object.values(o).reduce((a, b) => a + b, 0);
const ORDER = ["transferred", "interested", "callback", "not_interested", "do_not_call", "voicemail", "no_answer", "busy", "wrong_number", "no_response", "failed", "canceled", "other"];
const STATE = { running: "Calling", paused: "Paused", stopped: "Stopped", finished: "Finished" };

/* ---------- The data ---------- */
/** All campaigns, newest first: null while loading. The one with events is always up to date. */
function useCampaigns() {
  const [all, setAll] = useState(null), [wrong, setWrong] = useState("");
  const now = use((s) => s.campaign), key = now ? now.id + now.status : "";
  const load = () => api("GET", "/api/campaigns").then((rows) => { setAll(rows); setWrong(""); }, (e) => setWrong(e.message));
  useEffect(() => { load(); }, [key]);
  useEffect(() => on("loaded", load), []);
  const rows = useMemo(() => all?.map((c) => (c.id === now?.id && open(c) ? now : c)), [all, now]);
  const ending = rows?.some((c) => c.id !== now?.id && c.states.calling);                    // its last calls are still on, and no events tell us about it
  useEffect(() => { if (!ending) return; const soon = setTimeout(load, 4000); return () => clearTimeout(soon); }, [ending, all]);
  const act = async (c, action, body = {}) => {
    const after = await api("POST", `/api/campaigns/${c.id}/${action}`, body);
    setAll((rows) => rows.map((r) => (r.id === after.id ? after : r)));
    if (S.campaign?.id === after.id && open(after)) set({ campaign: after });
  };
  return { rows, wrong, load, act };
}

async function stop(c, act) {
  const left = c.states.waiting + c.states.retry;
  if (!await ask({ title: `Stop ${c.name}?`, text: `Calls that are on now go on until they end. ${left ? `${people(left)} won't be called any more` : "Nobody is left to call"}, and a stopped campaign can't be started again.`, yes: "Stop campaign", no: "Keep it", stop: true })) return;
  await act(c, "stop");
  say(`Stopped ${c.name}`);
}

/** What happens next, in one sentence. */
function next(c) {
  const { waiting, retry, calling } = c.states;
  if (c.problem) return c.problem;
  if (c.status === "finished") return `Everybody had their turn${c.ended ? `. It finished ${when(c.ended)}` : ""}.`;
  if (c.status === "stopped") return `Stopped${c.ended ? " " + when(c.ended) : ""}. ${waiting + retry ? `${people(waiting + retry)} were not called any more` : "Nobody was left to call"}.`;
  if (c.status === "paused") return `No new calls until you resume. ${waiting + retry ? `${people(waiting + retry)} ${waiting + retry === 1 ? "is" : "are"} still to be called` : "Nobody is left to call"}.`;
  if (c.waiting_for_hours) return `Waiting for calling hours. It goes on by itself ${c.opens_at ? when(c.opens_at) : "when they start"}.`;
  if (waiting) return `${people(waiting)} ${waiting === 1 ? "hasn't" : "haven't"} been called yet.`;
  if (retry) return `Everybody was called once. ${people(retry)} will be tried again${c.next_retry ? `, the next ${when(c.next_retry)}` : ""}.`;
  return calling ? "The last calls are on." : "Finishing.";
}

/* ---------- Small parts ---------- */
const Badge = ({ c }) => html`<span class=${"pill cp-badge " + (open(c) ? "strong" : "")}>${open(c) && html`<i class=${c.status}></i>`}${c.waiting_for_hours && c.status === "running" ? "Waiting for calling hours" : STATE[c.status]}</span>`;

const PARTS = [["done", "Done"], ["calling", "On a call or ringing"], ["retry", "To try again"], ["waiting", "Not called yet"], ["skipped", "Left out"]];
function Bar({ c, legend }) {
  const shown = PARTS.filter(([k]) => c.states[k] || k === "done" || (open(c) && (k === "calling" || k === "waiting"))).map(([k, words]) => [k, open(c) ? words : { waiting: "Not called any more", retry: "Not tried again" }[k] || words]);
  return html`<div class="cp-bar" role="img" aria-label=${shown.map(([k, words]) => `${words}: ${num(c.states[k])}`).join(", ")}>
      ${PARTS.map(([k, words]) => c.states[k] > 0 && html`<i key=${k} class=${k} style=${{ flexGrow: c.states[k] }} data-tip=${`${words}: ${num(c.states[k])}`}></i>`)}</div>
    ${legend && html`<dl class="cp-legend">${shown.map(([k, words]) => html`<div data-tip=${k === "skipped" ? "On the do-not-call list, without a working number, or deleted since" : null}><dt><i class=${k}></i>${words}</dt><dd>${num(c.states[k])}</dd></div>`)}</dl>`}`;
}

function Acts({ c, act, small }) {
  const ready = use((s) => s.ready), other = use((s) => (s.campaign?.status === "running" && s.campaign.id !== c.id ? s.campaign.name : "")), paused = c.status === "paused";
  if (!open(c)) return null;
  return html`<${Key} small=${small} kind=${paused ? "main" : "plain"} icon=${paused ? "play" : "pause"} disabled=${paused && (!ready || !!other)} why=${other ? `${other} is calling. Pause it first` : "The agents are still getting ready"}
      onPress=${() => act(c, paused ? "resume" : "pause").then(() => say(paused ? `Resumed ${c.name}` : `Paused ${c.name}. Calls that are on now go on`))}>${paused ? "Resume" : "Pause"}<//>
    <${Key} small=${small} kind="quiet" icon="stop" onPress=${() => stop(c, act)}>Stop<//>`;
}

function Lines({ value, onChange, label }) {
  const max = use((s) => s.max_calls);
  return html`<div class="cp-lines" role="group" aria-label=${label}>
    <${Key} small again icon="minus" tip="One line less" disabled=${value <= 1} onPress=${() => { onChange(value - 1); }} /><b aria-live="polite">${value}</b>
    <${Key} small again icon="plus" tip="One line more" disabled=${value >= max} onPress=${() => { onChange(value + 1); }} />
    <span class="cp-lamps" aria-hidden="true">${Array.from({ length: max }, (_, i) => html`<i class=${i < value ? "on" : ""} onClick=${() => onChange(i + 1)}></i>`)}</span></div>`;
}

/** What was worth it, in a few words: "33 handed over, 74 want a call back" */
function gains(c) {
  const o = c.outcomes, words = [[o.transferred, "handed over"], [o.interested, "interested"], [o.callback, o.callback === 1 ? "wants a call back" : "want a call back"]].filter(([n]) => n).map(([n, w]) => `${num(n)} ${w}`);
  return words.length ? words.join(", ") : (sum(o) ? "Nobody interested" : "No finished calls") + (open(c) ? " yet" : "");
}

const Failed = ({ title, text, again }) => html`<div class="plate"><${Empty} title=${title}><p>${text}</p><${Key} kind="main" onPress=${again}>Try again<//><//></div>`;
const Loading = () => html`<div class="empty"><span class="busy"></span><p>Loading</p></div>`;

/* ---------- All campaigns ---------- */
function All({ rows, wrong, load, act }) {
  const current = rows?.filter(open) || [], past = rows?.filter((c) => !open(c)) || [];
  current.sort((a, b) => (b.status === "running") - (a.status === "running"));
  const start = () => go("campaigns", "", { new: 1 });
  return html`<main class="page campaigns"><header><h1>Campaigns</h1><span class="push"></span>${rows?.length > 0 && html`<${Key} kind="main" icon="plus" onPress=${start}>New campaign<//>`}</header>
    ${!rows ? (wrong ? html`<${Failed} title="The campaigns could not be loaded" text=${wrong} again=${load} />` : html`<${Loading} />`)
      : !rows.length ? html`<div class="plate"><${Empty} title="No campaigns yet"><p>Choose who gets a call and which agent calls. You see exactly who will be called before the first phone rings.</p><${Key} kind="main" icon="plus" onPress=${start}>New campaign<//><//></div>`
      : html`${current.map((c) => html`<section class="plate cp-now" key=${c.id}>
          <div class="cp-head"><h2><a href=${href("campaigns", c.id)}>${c.name}</a></h2><${Badge} c=${c} /><span class="push"></span><${Acts} c=${c} act=${act} small /></div>
          <p class=${c.problem ? "cp-problem" : "quiet-ink"}>${c.problem && html`<${Icon} name="warn" />`}${next(c)}</p>
          <${Bar} c=${c} legend />
          <footer><span>${gains(c)}</span><a href=${href("campaigns", c.id)}>See the whole campaign</a></footer></section>`)}
        ${!current.length && html`<div class="plate cp-idle"><p>Nobody is being called right now.</p></div>`}
        ${past.length > 0 && html`<h2 class="cp-title">Earlier campaigns</h2><${Table} label="Earlier campaigns" rows=${past} onOpen=${(c) => go("campaigns", c.id)} columns=${[
          { id: "name", title: "Name", cell: (c) => html`<a class="cp-name" href=${href("campaigns", c.id)}>${c.name}</a>` },
          { id: "status", title: "State", cell: (c) => html`<${Badge} c=${c} />` },
          { id: "called", title: "People called", n: true, cell: (c) => `${num(called(c))} of ${num(c.total)}` },
          { id: "calls", title: "Calls", n: true, cell: (c) => num(sum(c.outcomes)) },
          { id: "gains", title: "What came out of it", cell: gains },
          { id: "ended", title: "Ended", cell: (c) => (c.ended ? capital(day(c.ended)) : "") }]} />`}`}</main>`;
}

/* ---------- One campaign ---------- */
function One({ c, act }) {
  const agents = use((s) => s.agents), [view, setView] = useState("");
  const [lines, setLines] = useState(null), timer = useRef(), n = lines ?? c.concurrency;
  useEffect(() => () => clearTimeout(timer.current), []);
  const want = (to) => {                                     // several quick presses are one change
    setLines(to);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => act(c, "lines", { concurrency: to }).catch((e) => say(e.message, { wrong: true })).finally(() => setLines(null)), 500);
  };
  const names = c.agent_ids.map((id) => agents.find((a) => a.id === id)?.name).filter(Boolean), total = sum(c.outcomes);
  const outcomes = Object.entries(c.outcomes).filter(([, k]) => k).sort(([a], [b]) => (ORDER.indexOf(a) + 99) % 99 - (ORDER.indexOf(b) + 99) % 99), most = Math.max(1, ...outcomes.map(([, k]) => k));
  const over = c.states.done + c.states.skipped;
  return html`<main class="page campaigns"><a class="cp-back" href=${href("campaigns")}><${Icon} name="left" />All campaigns</a>
    <header><h1>${c.name}</h1><${Badge} c=${c} /><span class="push"></span><div class="row"><${Acts} c=${c} act=${act} /></div></header>
    <section class="plate cp-far">
      <div class="cp-head"><p class="cp-big"><b>${num(open(c) ? over : called(c))}</b> of ${people(c.total)} ${open(c) ? "done" : "called"}</p>
        ${open(c) && html`<div class="push cp-atonce"><span>Calls at once</span><${Lines} value=${n} onChange=${want} label="Calls at once" /></div>`}</div>
      <${Bar} c=${c} legend />
      <p class=${c.problem ? "cp-problem" : "quiet-ink"}>${c.problem && html`<${Icon} name="warn" />`}${next(c)}${!c.problem && c.status === "running" && c.states.waiting > 0 && c.states.retry > 0 && c.next_retry ? ` ${people(c.states.retry)} will be tried again, the next ${when(c.next_retry)}.` : ""}</p></section>
    <div class="cp-two">
      <section class="plate"><h2>What came out of it</h2>${!total ? html`<p class="quiet-ink">${open(c) ? "The first results appear here when a call has ended." : "No call ended with a result."}</p>`
        : html`<p class="quiet-ink">${count(total, "finished call")}. Choose a line to see only those calls.</p><ul class="cp-out">${outcomes.map(([k, m]) => html`<li key=${k}><button type="button" aria-pressed=${view === k ? "true" : "false"} onClick=${() => setView(view === k ? "" : k)}>
          <span>${OUTCOME[k] || capital(k.replaceAll("_", " "))}</span><span class="line"><i style=${{ width: (100 * m) / most + "%" }}></i></span><b>${num(m)}</b><small>${m / total < 0.01 ? "under 1" : Math.round((100 * m) / total)}%</small></button></li>`)}</ul>`}</section>
      ${open(c) ? html`<${OnNow} c=${c} />` : null}
      <section class="plate cp-setup"><h2>${open(c) ? "How it calls" : "How it called"}</h2><dl>
        <div><dt>${names.length > 1 ? "Agents, taking turns" : "Agent"}</dt><dd>${list(names) || "Deleted since"}</dd></div>
        <div><dt>Line</dt><dd>${c.line === "practice" ? "Practice, no real phones" : "Your phone line"}</dd></div>
        <div><dt>Tries per person</dt><dd>${c.max_attempts === 1 ? "One" : `Up to ${c.max_attempts}, ${gap(c.retry_min)} apart`}</dd></div>
        <div><dt>Started</dt><dd>${capital(when(c.created))}</dd></div>
        ${c.ended && html`<div><dt>${c.status === "stopped" ? "Stopped" : "Finished"}</dt><dd>${capital(when(c.ended))}</dd></div>`}</dl></section></div>
    <${Calls} c=${c} view=${view} setView=${setView} total=${total} /></main>`;
}
const gap = (min) => (min >= 1440 && min % 1440 === 0 ? count(min / 1440, "day") : min >= 60 && min % 60 === 0 ? count(min / 60, "hour") : count(min, "minute"));

function OnNow({ c }) {
  const live = use((s) => Object.values(s.live).filter((l) => l.campaign_id === c.id).map((l) => l.id).join()), ringing = use((s) => Object.values(s.dialing).filter((d) => d.campaign_id === c.id).length);
  const ids = live ? live.split(",").sort((a, b) => S.live[a].started - S.live[b].started) : [];
  return html`<section class="plate cp-live"><h2>On the phone now</h2>
    <p class="quiet-ink">${ids.length || ringing ? [ids.length && `${num(ids.length)} talking`, ringing && `${num(ringing)} dialing`].filter(Boolean).join(", ") : c.status === "paused" ? "No calls while it is paused." : "Nobody at the moment."}</p>
    ${ids.length > 0 && html`<${Settle} of=${live}><ul>${ids.map((id) => html`<${LiveRow} key=${id} id=${id} />`)}</ul><//>`}</section>`;
}
function LiveRow({ id }) {
  const l = use((s) => { const v = s.live[id]; return v && { name: v.lead_name, agent: v.person || v.agent_name, note: v.needs?.text || v.note, started: v.started }; });
  return l && html`<li><a href=${href("floor")} onClick=${() => set({ open: id })} data-tip="Open this call on the floor"><b class="cut">${l.name || "No name"}</b><span class="cut quiet-ink">${l.note || `with ${l.agent}`}</span><${Clock} since=${l.started} /></a></li>`;
}

function Calls({ c, view, setView, total }) {
  const [page, setPage] = useState(1), [got, setGot] = useState(null), [wrong, setWrong] = useState(""), size = 25, turn = useRef(0);
  const load = () => {
    const mine = ++turn.current;
    return api("GET", `/api/calls?${new URLSearchParams({ campaign: c.id, view, page, size })}`).then((r) => { if (mine === turn.current) { setGot(r); setWrong(""); } }, (e) => mine === turn.current && setWrong(e.message));
  };
  useEffect(() => { setPage(1); }, [view]);
  useEffect(() => { load(); return () => { turn.current++; }; }, [c.id, view, page]);
  const late = useRef(), fresh = useRef();
  fresh.current = () => page === 1 && load();
  useEffect(() => { late.current ||= setTimeout(() => { late.current = null; fresh.current(); }, 2500); }, [total]);          // new results, but not a new list for each of them
  useEffect(() => () => clearTimeout(late.current), []);
  const words = OUTCOME[view] || capital(view.replaceAll("_", " "));
  return html`<section class="cp-calls"><div class="cp-head"><h2 class="cp-title">${view ? `Calls with the result “${words}”` : "Calls"}</h2>${view && html`<${Key} small kind="quiet" icon="close" onPress=${() => setView("")}>Show all calls<//>`}</div>
    ${wrong && !got ? html`<${Failed} title="The calls could not be loaded" text=${wrong} again=${load} />` : !got ? html`<${Loading} />`
      : html`<${Settle} of=${got.rows.map((r) => r.id).join()}><${Table} label="Calls of this campaign" rows=${got.rows} onOpen=${(r) => go("calls", r.id)} empty=${html`<div class="plate"><${Empty} title="No calls yet"><p>${open(c) ? "Calls appear here as soon as they have ended." : "This campaign ended before anybody was called."}</p><//></div>`} columns=${[
          { id: "lead", title: "Who", width: "21%", cell: (r) => html`<a class="cp-name" href=${href("calls", r.id)}>${r.lead_name || r.phone_text || "No name"}</a>` },
          { id: "result", title: "What came out of it", width: "21%", cell: result },
          { id: "summary", title: "In short", cell: (r) => html`<span class="cp-short" title=${r.summary}>${r.summary}</span>` },
          { id: "agent", title: "Agent", cell: (r) => r.agent_name },
          { id: "length", title: "Length", n: true, cell: (r) => (r.duration ? mmss(r.duration) : "") },
          { id: "when", title: "When", width: "150px", cell: (r) => html`<${Ago} ts=${r.started} />` }]} /><//>
        <${Pager} page=${page} size=${size} total=${got.total} onPage=${setPage} one="call" />`}</section>`;
}

/* ---------- A new one ---------- */
const WHICH = ["new", "no_answer", "busy", "voicemail", "failed", "callback", "contacted", "interested", "transferred", "not_interested", "lost"];         // the server never calls the others
const TIMES = [[30, "30 minutes"], [60, "1 hour"], [180, "3 hours"], [1440, "1 day"]];
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const hour = (t) => { const [h, m] = t.split(":"); return `${h % 12 || 12}:${m} ${h < 12 ? "AM" : "PM"}`; };
const daysOf = (d) => (d.length === 7 ? "every day" : d.length > 2 && d.at(-1) - d[0] === d.length - 1 ? `${DAYS[d[0]]} to ${DAYS[d.at(-1)]}` : list(d.map((x) => DAYS[x])));

function New({ q, rows, act }) {
  const agents = use((s) => s.agents), voices = use((s) => s.voices), max = use((s) => s.max_calls), changed = use((s) => s.lists);
  const [lists, setLists] = useState(null), [wrong, setWrong] = useState("");
  const [by, setBy] = useState(q.leads ? "leads" : "list"), [from, setFrom] = useState(q.list ?? null), [statuses, setStatuses] = useState(new Set(q.status ? q.status.split(",") : ["new"]));
  const [leads, setLeads] = useState(() => (q.leads ? q.leads.split(",").filter(Boolean).map((id) => ({ id })) : []));
  const [who, setWho] = useState(null), [lines, setLinesTo] = useState(Math.min(5, max)), [tries, setTries] = useState(2), [wait, setWait] = useState(60), [typed, setTyped] = useState(null);
  const load = () => api("GET", "/api/leads?size=1").then((r) => { setLists(r.lists); setWrong(""); setFrom((f) => f ?? (r.lists.find((l) => !l.practice) || r.lists[0])?.name ?? ""); }, (e) => setWrong(e.message));
  useEffect(() => { load(); }, [changed]);
  const chosen = (who ?? [rows?.[0]?.agent_ids.find((id) => agents.some((a) => a.id === id)) || agents[0]?.id]).filter((id) => agents.some((a) => a.id === id));
  const suggested = by === "leads" ? "Chosen people" : from || "All lists", taken = rows?.some((c) => c.name === suggested);
  const name = typed ?? (taken ? `${suggested}, ${new Date().toLocaleDateString("en-US", { month: "short", day: "numeric" })}` : suggested);
  const audience = by === "leads" ? { lead_ids: leads.map((l) => l.id) } : { list: from, statuses: [...statuses] };
  const nobody = by === "leads" ? !leads.length : !statuses.size;         // the server would take "no status" for "new"
  const look = usePreview(audience, nobody, by === "list" && from == null, changed);

  if (!agents.length) return html`<${Frame}><div class="plate"><${Empty} title="First you need an agent"><p>An agent is the voice that calls. Create one, then come back to choose who gets a call.</p><${Key} kind="main" icon="plus" onPress=${() => go("agents", "new")}>Create an agent<//><//></div><//>`;
  if (!lists) return html`<${Frame}>${wrong ? html`<${Failed} title="Your leads could not be loaded" text=${wrong} again=${load} />` : html`<${Loading} />`}<//>`;
  if (!lists.length) return html`<${Frame}><div class="plate"><${Empty} title="There is nobody to call yet"><p>Bring in your leads from a file, or try everything out with practice customers. They are played by the computer, so no real phone rings.</p>
    <div class="row"><${Key} kind="main" icon="upload" onPress=${() => go("leads")}>Go to leads<//><${Key} icon="people" onPress=${() => api("POST", "/api/leads/practice", { count: 50 }).then(load)}>Add 50 practice customers<//></div><//></div><//>`;

  const start = async () => {
    const c = await api("POST", "/api/campaigns", { name: name.trim() || suggested, agent_ids: chosen, ...audience, concurrency: lines, max_attempts: tries, retry_min: wait });
    if (!S.campaign || !open(S.campaign) || S.campaign.status === "paused") set({ campaign: c });
    say(`Started ${c.name}`, { action: { label: "Watch the calls", onPress: () => go("floor") } });
    go("campaigns", c.id, null, { replace: true });
  };
  return html`<${Frame}><div class="cp-new"><form class="cp-form" onSubmit=${(e) => e.preventDefault()}>
      <section class="plate"><div class="cp-head"><h2>Who gets a call</h2><span class="push"></span><${Choice} hideLabel label="How to choose" value=${by} onChange=${setBy} options=${[["list", "From a list"], ["leads", "People I choose"]]} /></div>
        ${by === "list" ? html`<${FromList} lists=${lists} from=${from} setFrom=${setFrom} statuses=${statuses} setStatuses=${setStatuses} changed=${changed} />` : html`<${Chosen} leads=${leads} setLeads=${setLeads} />`}</section>
      <section class="plate"><h2>Who calls</h2>${agents.length > 1 && html`<p class="quiet-ink">Choose more than one and they take turns.</p>`}
        <div class="cp-agents">${agents.map((a) => { const v = voices.find((x) => x.id === a.voice), yes = chosen.includes(a.id); return html`<label key=${a.id} class="cp-pick"><input type="checkbox" checked=${yes} onChange=${() => setWho(yes ? chosen.filter((x) => x !== a.id) : [...chosen, a.id])} />
          <span><b>${a.name}</b>${v && html`<small>${capital([v.accent, v.gender].filter(Boolean).join(" "))} voice</small>`}</span></label>`; })}</div></section>
      <section class="plate cp-how"><h2>How they call</h2>
        <div class="field"><span class="label">Calls at once</span><${Lines} value=${lines} onChange=${setLinesTo} label="Calls at once" /><span class="hint">You can change this while it runs.</span></div>
        <div class="cp-pair"><${Choice} label="Tries per person" value=${tries} onChange=${setTries} options=${[1, 2, 3, 4, 5, 6].map((n) => [n, String(n)])} />
          ${tries > 1 && html`<${Choice} label="Time between tries" value=${wait} onChange=${setWait} options=${TIMES} />`}</div>
        <${Field} label="Name of the campaign" value=${name} maxlength="60" onInput=${setTyped} class="cp-called" /></section></form>
    <${Look} ...${look} nobody=${nobody} by=${by} asked=${leads.length} agents=${chosen.map((id) => agents.find((a) => a.id === id).name)} lines=${lines} tries=${tries} wait=${wait} callback=${by === "leads" || statuses.has("callback")} start=${start} rows=${rows} act=${act} /></div><//>`;
}
const Frame = ({ children }) => html`<main class="page campaigns"><a class="cp-back" href=${href("campaigns")}><${Icon} name="left" />All campaigns</a><header><h1>New campaign</h1></header>${children}</main>`;

/** Asks the server who would be called, a moment after the last change. `fits`: the answer belongs to what is chosen now. */
function usePreview(audience, nobody, wait, changed) {
  const key = JSON.stringify(audience) + changed, [got, setGot] = useState({}), [again, setAgain] = useState(0);
  useEffect(() => {
    if (nobody || wait) return;
    let mine = true;
    const ask = () => api("POST", "/api/campaigns", { ...audience, preview: true }).then((data) => mine && setGot({ key, data }), (e) => mine && setGot({ key, wrong: e.message }));
    const soon = setTimeout(ask, 180), often = setInterval(ask, 60000);               // calling hours begin and end while the page is open
    return () => { mine = false; clearTimeout(soon); clearInterval(often); };
  }, [key, nobody, wait, again]);
  return { data: got.data, fits: got.key === key, wrong: got.key === key ? got.wrong : "", retry: () => setAgain(again + 1) };
}

function FromList({ lists, from, setFrom, statuses, setStatuses, changed }) {
  const [counts, setCounts] = useState({}), real = lists.filter((l) => !l.practice);
  useEffect(() => {                                          // the server counts statuses over all lists only, so each is asked for by itself
    let mine = true;
    setCounts({});
    if (!from) return;
    Promise.all([...WHICH, "do_not_call"].map((s) => api("GET", `/api/leads?${new URLSearchParams({ list: from, status: s, size: 1 })}`).then((r) => [s, r.total]))).then((all) => mine && setCounts(Object.fromEntries(all)), () => {});
    return () => { mine = false; };
  }, [from, changed]);
  const flip = (s) => { const n = new Set(statuses); n.delete(s) || n.add(s); setStatuses(n); };
  const known = Object.keys(counts).length > 0, shown = WHICH.filter((s) => !known || counts[s] || statuses.has(s));
  const Row = ({ name, words, n, hint }) => html`<label class="cp-pick"><input type="radio" name="cp-list" checked=${from === name} onChange=${() => setFrom(name)} /><span><b>${words}</b>${hint && html`<small>${hint}</small>`}</span><span class="n">${num(n)}</span></label>`;
  return html`<div class="cp-lists" role="radiogroup" aria-label="List">${lists.map((l) => html`<${Row} key=${l.name} name=${l.name} words=${l.name || "Without a list"} n=${l.n} hint=${l.practice ? "Played by the computer, no real phone rings" : ""} />`)}
      ${real.length > 1 && html`<${Row} name="" words="All lists" n=${real.reduce((a, l) => a + l.n, 0)} hint=${real.length < lists.length ? "Without the practice customers" : ""} />`}</div>
    <div class="field"><span class="label" id="cp-which">Which of them</span><div class="cp-which" role="group" aria-labelledby="cp-which">${shown.map((s) => html`<button key=${s} type="button" role="checkbox" aria-checked=${statuses.has(s) ? "true" : "false"} onClick=${() => flip(s)}>
      <span class="tick">${statuses.has(s) && html`<${Icon} name="check" />`}</span>${s === "new" ? "Never called" : STATUS[s]}${known && html`<small>${num(counts[s])}</small>`}</button>`)}</div>
      ${counts.do_not_call > 0 && html`<span class="hint">${people(counts.do_not_call)} on this list asked not to be called and can't be chosen.</span>`}</div>`;
}

function Chosen({ leads, setLeads }) {
  const [text, setText] = useState(""), [found, setFound] = useState(null), shown = leads.slice(0, 40), has = new Set(leads.map((l) => l.id));
  useEffect(() => {                                          // people who came with the address have no names yet
    let mine = true;
    const bare = shown.filter((l) => l.name == null);
    if (bare.length) Promise.all(bare.map((l) => api("GET", "/api/leads/" + encodeURIComponent(l.id)).catch(() => ({ id: l.id, name: "Deleted" })))).then((all) => mine && setLeads((now) => now.map((l) => all.find((a) => a.id === l.id) || l)));
    return () => { mine = false; };
  }, []);
  useEffect(() => {
    if (!text.trim()) { setFound(null); return; }
    let mine = true;
    const soon = setTimeout(() => api("GET", `/api/leads?${new URLSearchParams({ q: text.trim(), size: 6 })}`).then((r) => mine && setFound(r), (e) => mine && setFound({ rows: [], wrong: e.message })), 200);
    return () => { mine = false; clearTimeout(soon); };
  }, [text]);
  const add = (l) => setLeads(has.has(l.id) ? leads.filter((x) => x.id !== l.id) : [...leads, l]);
  return html`<${Field} label="Find people" type="search" icon="search" value=${text} onInput=${setText} placeholder="Name, company or number" />
    ${found && (found.wrong ? html`<p class="quiet-ink">${found.wrong}</p>` : !found.rows.length ? html`<p class="quiet-ink">Nobody matches “${text.trim()}”.</p>`
      : html`<div class="cp-found">${found.rows.map((l) => html`<label key=${l.id} class="cp-pick"><input type="checkbox" checked=${has.has(l.id)} onChange=${() => add(l)} /><span><b>${l.name || "No name"}</b><small>${[l.company, l.phone_text].filter(Boolean).join(", ")}</small></span><span class="n">${STATUS[l.status] || ""}</span></label>`)}</div>
        ${found.total > found.rows.length && html`<p class="cp-note">${num(found.total - found.rows.length)} more match. Type more of the name to find them.</p>`}`)}
    ${leads.length ? html`<div class="field"><div class="row"><span class="label">${people(leads.length)} chosen</span><${Key} small kind="quiet" onPress=${() => setLeads([])}>Remove all<//></div>
      <div class="cp-chips">${shown.map((l) => html`<span key=${l.id} class="pill"><span class="cut">${l.name ?? "Loading"}</span><button type="button" aria-label=${`Remove ${l.name || "this person"}`} onClick=${() => setLeads(leads.filter((x) => x.id !== l.id))}><${Icon} name="close" /></button></span>`)}${leads.length > shown.length && html`<span class="cp-note">and ${num(leads.length - shown.length)} more</span>`}</div></div>`
      : !found && html`<p class="quiet-ink">Search for somebody and tick their name. You can choose as many as you like.</p>`}`;
}

/* What will happen, before it happens */
const WHY = { do_not_call: (n) => `${num(n)} on the do-not-call list or won already`, no_number: (n) => `${num(n)} without a working number`, called_out: (n) => `${num(n)} called often enough in the last 24 hours`, busy: (n) => `${num(n)} on the phone right now` };
function Look({ data, fits, wrong, retry, nobody, by, asked, agents, lines, tries, wait, callback, start, rows, act }) {
  const s = use((s) => s.settings), phone = use((s) => s.phone), ready = use((s) => s.ready), runs = use((s) => (s.campaign?.status === "running" ? s.campaign : null));
  const n = nobody ? 0 : data?.count ?? 0, practice = data?.line === "practice", skipped = nobody || !data ? [] : Object.entries(data.skipped).filter(([, k]) => k), out = skipped.reduce((a, [, k]) => a + k, 0);
  const mixed = by === "leads" && data && fits ? asked - n - out : 0, later = n - (data?.open_now ?? 0), noLine = data && !practice && !phone?.configured;
  const why = nobody || !n ? "Choose somebody to call first" : !agents.length ? "Choose an agent first" : !ready ? "The agents are still getting ready" : noLine ? "Connect a phone line first" : runs ? `${runs.name} is calling. Pause it first` : !fits ? "Counting" : "";
  const hours = s.hours_enabled && s.hours_days?.length ? `${capital(daysOf([...s.hours_days].sort()))}, ${hour(s.hours_start)} to ${hour(s.hours_end)}${s.hours_local ? " where each person lives" : ""}` : "";
  if (wrong) return html`<aside class="plate cp-look"><h2>What will happen</h2><p>${wrong}</p><${Key} onPress=${retry}>Try again<//></aside>`;
  if (!data && !nobody) return html`<aside class="plate cp-look"><${Loading} /></aside>`;
  return html`<aside class=${"plate cp-look" + (fits || nobody ? "" : " old")} aria-label="What will happen">
    <div role="status"><p class="cp-count"><b>${num(n)}</b> ${n === 1 ? "person" : "people"} will be called</p>
      ${n > 0 && practice && html`<p class="quiet-ink">Practice customers, played by the computer. No real phone rings.</p>`}
      ${!n && html`<p class="quiet-ink">${nobody ? (by === "leads" ? "Choose the people who should get a call." : "Tick at least one group under “Which of them”.") : out ? "Everybody you chose is left out." : "Nobody on this list fits. Choose another group or another list."}</p>`}</div>
    <dl>
      ${(out > 0 || mixed > 0) && html`<div><dt>${people(out + mixed)} won't be called</dt><dd><ul>${skipped.map(([k, m]) => html`<li>${WHY[k]?.(m) || num(m)}</li>`)}${mixed > 0 && html`<li>${num(mixed)} practice or deleted</li>`}</ul></dd></div>`}
      ${n > 0 && html`<div><dt>When</dt><dd>${practice ? "Right away, at any time of day." : !hours ? "Right away. No calling hours are set, so phones may ring at night." : html`${later <= 0 ? "Right away for everybody." : later >= n ? "Nobody right now, it is outside calling hours. The calls start by themselves when they begin." : `${num(n - later)} right away, ${num(later)} when their calling hours begin.`}<small>${hours}</small>`}
        ${callback && !practice && html`<small>Whoever asked for a certain time is called then.</small>`}</dd></div>
      <div><dt>Who calls</dt><dd>${agents.length ? `${list(agents)}${agents.length > 1 ? ", taking turns" : ""}, up to ${count(lines, "call")} at once` : "Nobody yet. Choose an agent."}</dd></div>
      <div><dt>If nobody answers</dt><dd>${tries === 1 ? "No second try." : `Tried again after ${gap(wait)}, ${tries === 2 ? "once" : `up to ${tries - 1} times`}.`}</dd></div>`}</dl>
    ${n > 0 && noLine && html`<div class="cp-stopper"><${Icon} name="warn" /><p>No phone line is connected yet, so real people can't be called. <a href=${href("settings", "phone")}>Connect one in Settings</a>, or choose the practice customers.</p></div>`}
    ${n > 0 && !noLine && runs && html`<div class="cp-stopper"><${Icon} name="pause" /><div><p>${runs.name} is calling now, and only one campaign can call at a time.</p><${Key} small onPress=${() => act(runs, "pause").then(() => say(`Paused ${runs.name}. Calls that are on now go on`))}>Pause ${runs.name}<//></div></div>`}
    <${Key} kind="main" icon="phone" class="cp-start" disabled=${!!why} why=${why} onPress=${start}>${n ? `Start calling ${people(n)}` : "Start calling"}<//>
    <p class="cp-note">${n > 0 ? "You can pause or stop at any time." : ""}</p></aside>`;
}

/* ---------- Which of the three ---------- */
export default function Campaigns({ id, q }) {
  const all = useCampaigns(), c = id && all.rows?.find((r) => r.id === id);
  if (q.new || id === "new") return html`<${New} key=${JSON.stringify(q)} q=${q} rows=${all.rows} act=${all.act} />`;
  if (!id) return html`<${All} ...${all} />`;
  if (c) return html`<${One} key=${id} c=${c} act=${all.act} />`;
  if (!all.rows || (S.campaign?.id === id)) return html`<main class="page campaigns">${all.wrong ? html`<${Failed} title="The campaign could not be loaded" text=${all.wrong} again=${all.load} />` : html`<${Loading} />`}</main>`;
  return html`<main class="page campaigns"><div class="plate"><${Empty} title="This campaign isn't here"><p>It may be an old link.</p><${Key} kind="main" onPress=${() => go("campaigns")}>See all campaigns<//><//></div></main>`;
}
