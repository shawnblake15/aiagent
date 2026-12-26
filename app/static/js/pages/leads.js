// Leads: the list with search and filters, one lead beside it, adding by hand, importing a file, callbacks, and the do-not-call list.
//   #/leads?q=maria&status=callback&list=…&sort=-score&page=2     the list
//   #/leads/<id>?…                                                the same, with one lead open beside it
//   #/leads?view=callbacks | dnc | import                         the other three
// The server searches and sorts and sends one page at a time, so 20,000 leads are as quick as 20.
import { html, useState, useEffect, useRef, useMemo, use, set, api, go, href, on, ask, say, oops, now, num, count, list, day, clock, when, first, mmss, result, capital, STATUS,
  Icon, Key, Settle, Field, Choice, Switch, Table, Pager, Dialog, Menu, Ago, Score, Empty } from "../parts.js";

const SIZE = 50;
const VIEWS = [["", "All leads"], ["callbacks", "Callbacks"], ["dnc", "Do not call"]];
const REACHED = new Set(["won", "wrong_number", "do_not_call"]);                 // the server doesn't call these
const query = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null)).toString();
const their = (time) => { if (!time) return ""; const [h, m] = time.split(":"); return `${h % 12 || 12}:${m} ${h < 12 ? "AM" : "PM"}`; };       // "16:42" as "4:42 PM"

/** Loads again when `path` changes or something changed on the server. What was there stays until the new answer is here. */
function useLoaded(path) {
  const lists = use((s) => s.lists), [got, setGot] = useState({ data: null, error: null, path: "" }), turn = useRef(0), shown = useRef("");
  const load = () => {
    const mine = ++turn.current;
    return api("GET", path).then((data) => mine === turn.current && setGot({ data, error: null, path }), (error) => mine === turn.current && setGot((g) => ({ ...g, error, path })));
  };
  useEffect(() => {
    const wait = shown.current === path ? 400 : 0;                               // many changes in a row load the list once
    shown.current = path;
    const timer = setTimeout(load, wait);
    return () => clearTimeout(timer);
  }, [path, lists]);
  useEffect(() => { let timer; const off = on("call_summary", () => { clearTimeout(timer); timer = setTimeout(load, 1500); }); return () => { clearTimeout(timer); off(); }; }, [path]);
  useEffect(() => () => { turn.current = -1e9; }, []);
  return { ...got, waiting: got.path !== path, load };
}
const Reading = ({ children = "Loading" }) => html`<div class="empty"><span class="busy"></span><p>${children}</p></div>`;
const Failed = ({ error, load }) => html`<${Empty} title="This could not be loaded"><p>${error.message}</p><${Key} onPress=${load}>Try again<//><//>`;

/* ---------- The page ---------- */
export default function Leads({ id, q }) {
  const view = q.view || "", [adding, setAdding] = useState(false);
  const open = (lead) => { document.activeElement?.closest?.(".lead") && document.activeElement.blur(); go("leads", lead, q); };
  useEffect(() => {
    if (!id) return;
    const key = (e) => { if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector("dialog[open]")) open(""); };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  });
  if (view === "import") return html`<${Import} />`;
  return html`<main class=${"page leads" + (id ? " beside" : "")}>
    <header><h1>Leads</h1><${Choice} label="What to show" hideLabel value=${view} options=${VIEWS} onChange=${(v) => go("leads", "", { view: v })} />
      <span class="push"></span><${More} q=${q} /><${Key} icon="upload" onPress=${() => go("leads", "", { view: "import" })}>Import a list<//>
      <${Key} kind="main" icon="plus" onPress=${() => setAdding(true)}>Add a lead<//></header>
    <div class="leads-body"><div class="leads-main">
      ${view === "callbacks" ? html`<${Callbacks} id=${id} open=${open} />` : view === "dnc" ? html`<${DoNotCall} />` : html`<${All} id=${id} q=${q} open=${open} add=${() => setAdding(true)} />`}</div>
      ${id && html`<${Lead} key=${id} id=${id} close=${() => open("")} />`}</div>
    ${adding && html`<${Add} close=${() => setAdding(false)} />`}</main>`;
}

function More({ q }) {
  const few = q.q || q.status || q.list;
  return html`<${Menu} kind="quiet" icon="more" tip="More" items=${[
    { words: few ? "Export these leads" : "Export all leads", icon: "download", href: "/api/leads/export?" + query({ q: q.q, status: q.status, list: q.list }) },
    { words: "Add 20 practice customers", icon: "people", onPress: async () => { const r = await api("POST", "/api/leads/practice", { count: 20 }); say(`Added ${count(r.added, "practice customer")}`); } },
    { words: "Delete all practice customers", icon: "trash", onPress: async () => {
      if (!await ask({ title: "Delete all practice customers?", text: "Their calls and the practice campaigns are deleted too. Your real leads stay.", yes: "Delete them", stop: true })) return;
      const r = await api("DELETE", "/api/practice");
      say(`Deleted ${count(r.leads, "practice customer")}`);
    } }]} />`;
}

/* ---------- The list ---------- */
const Status = ({ l }) => html`<span class=${"pill" + (["interested", "transferred", "callback", "won", "calling"].includes(l.status) ? " strong" : "")}>${STATUS[l.status] || capital(l.status)}${l.status === "callback" && l.callback_ts ? " " + day(l.callback_ts) : ""}</span>`;
const Who = ({ l }) => html`<span class="who cut" title=${[l.name, l.company].filter(Boolean).join(", ")}><b>${l.name}</b>${l.company && html` <span>${l.company}</span>`}</span>`;
const COLUMNS = [
  { id: "name", title: "Name", sort: true, cell: (l) => html`<${Who} l=${l} />` },
  { id: "phone", title: "Phone", cell: (l) => html`<span class="nowrap">${l.phone_text}</span>` },
  { id: "status", title: "Where it stands", sort: true, cell: (l) => html`<${Status} l=${l} />` },
  { id: "score", title: "Interest", sort: true, n: true, cell: (l) => (l.score == null ? html`<span class="unseen">None yet</span>` : html`<${Score} value=${l.score} />`) },
  { id: "last_call_at", title: "Last call", sort: true, cell: (l) => html`<span class="nowrap">${l.last_call_at ? html`<${Ago} ts=${l.last_call_at} />` : html`<span class="none">Not called yet</span>`}</span>` },
  { id: "known", title: "What we know", cell: (l) => html`<span class="known cut">${l.last_summary || l.notes}</span>` },
  { id: "list", title: "List", sort: true, cell: (l) => html`<span class="inlist cut">${l.list}</span>` },
];
const NARROW = COLUMNS.filter((c) => ["name", "phone", "status", "last_call_at"].includes(c.id));

function All({ id, q, open, add }) {
  const page = Math.max(1, +q.page || 1), sort = q.sort || "", [text, setText] = useState(q.q || ""), typed = useRef(0);
  const filter = { q: q.q || "", status: q.status || "", list: q.list || "" }, same = JSON.stringify(filter);
  const { data, error, waiting, load } = useLoaded("/api/leads?" + query({ ...filter, sort, page, size: SIZE }));
  const [picked, setPicked] = useState(new Set()), [every, setEvery] = useState(false);
  useEffect(() => { setPicked(new Set()); setEvery(false); }, [same]);
  useEffect(() => { if ((q.q || "") !== text.trim() && !typed.current) setText(q.q || ""); }, [q.q]);
  useEffect(() => () => clearTimeout(typed.current), []);
  useEffect(() => { if (data && !waiting && !data.rows.length && data.total) go("leads", id, { ...q, page: Math.ceil(data.total / SIZE) }, { replace: true }); }, [data]);
  const change = (some, how) => go("leads", id, { ...q, page: "", ...some }, how);
  const search = (v) => { setText(v); clearTimeout(typed.current); typed.current = setTimeout(() => { typed.current = 0; change({ q: v.trim() }, { replace: true }); }, 180); };
  const pick = (next) => { setEvery(false); setPicked(next); };
  const clear = () => { clearTimeout(typed.current); typed.current = 0; setText(""); go("leads", id, { sort }); };

  if (!data) return error ? html`<${Failed} error=${error} load=${load} />` : html`<${Reading} />`;
  const all = Object.values(data.statuses).reduce((a, b) => a + b, 0), few = filter.q || filter.status || filter.list;
  if (!all) return html`<div class="plate"><${Empty} title="No leads yet"><p>Import a list from Excel or a CSV file, or add people by hand. To try things out first, add practice customers from the menu above.</p>
    <div class="row"><${Key} kind="main" icon="upload" onPress=${() => go("leads", "", { view: "import" })}>Import a list<//><${Key} icon="plus" onPress=${add}>Add a lead<//></div><//></div>`;
  const statuses = Object.keys(STATUS).filter((s) => data.statuses[s] || s === filter.status), hot = (data.statuses.interested || 0) + (data.statuses.transferred || 0);
  return html`<div class="leads-find">
      <${Field} type="search" icon="search" class="wide" value=${text} onInput=${search} placeholder="Name, phone, company, email or note" aria-label="Search leads" />
      <${Field} type="select" value=${filter.status} aria-label="Where it stands" onInput=${(status) => change({ status })}
        options=${[["", "Every status"], ["hot", `Interested or handed over (${num(hot)})`], ...statuses.map((s) => [s, `${STATUS[s]} (${num(data.statuses[s])})`])]} />
      <${Field} type="select" value=${filter.list} aria-label="List" onInput=${(v) => change({ list: v })}
        options=${[["", "Every list"], ...(filter.list && !data.lists.some((l) => l.name === filter.list) ? [filter.list] : []), ...data.lists.map((l) => [l.name, `${l.name || "No list"} (${num(l.n)})`])]} /></div>
    ${error && html`<p class="leads-wrong" role="alert">${error.message}</p>`}
    <div class=${"leads-rows" + (waiting ? " old" : "")} aria-busy=${waiting ? "true" : null}>
      <${Table} label="Leads" columns=${id ? NARROW : COLUMNS} rows=${data.rows} sort=${sort} onSort=${(s) => change({ sort: s })} onOpen=${(l) => open(l.id)} picked=${every ? new Set(data.rows.map((l) => l.id)) : picked} onPick=${pick}
        empty=${html`<div class="plate"><${Empty} title="Nobody matches"><p>${filter.q ? `There is no lead with “${filter.q}”${filter.status || filter.list ? " among the ones you filtered" : ""}.` : "No lead has this status on this list."}</p>${few && html`<${Key} onPress=${clear}>Show all leads<//>`}<//></div>`} /></div>
    <${Pager} page=${page} size=${SIZE} total=${data.total} one="lead" onPage=${(p) => { change({ page: p }); scrollTo({ top: 0 }); }} />
    ${(picked.size > 0 || every) && html`<${Picked} ids=${[...picked]} every=${every} total=${data.total} filter=${filter} lists=${data.lists} all=${() => setEvery(true)} done=${() => { setPicked(new Set()); setEvery(false); }} />`}`;
}

/** What can be done with the chosen leads. */
function Picked({ ids, every, total, filter, lists, all, done }) {
  const [moving, setMoving] = useState(false), n = every ? total : ids.length, them = count(n, "lead");
  const bulk = async (body, words) => {
    const { changed } = await api("POST", "/api/leads/bulk", { ...(every ? { filter } : { ids }), ...body });
    say(`${words} ${count(changed, "lead")}` + (changed < n ? `. ${num(n - changed)} could not be changed, because they are on a call or for practice` : ""));
    done();
  };
  const status = async (to) => {
    if (to === "do_not_call" && !await ask({ title: `Never call ${n === 1 ? "this lead" : `these ${them}`} again?`, text: "Their numbers go on the do-not-call list, and no campaign will call them.", yes: "Don't call them", stop: true })) return;
    await bulk({ action: "status", status: to }, `Set to “${STATUS[to]}”:`);
  };
  const remove = async () => {
    if (await ask({ title: `Delete ${them}?`, text: "Their notes are gone for good. Numbers on the do-not-call list stay there.", yes: `Delete ${them}`, stop: true })) await bulk({ action: "delete" }, "Deleted");
  };
  return html`<div class="leads-picked" role="region" aria-label="Chosen leads"><${Settle} of=${String(n)}><b>${every ? `All ${them} that match` : `${them} chosen`}</b>
    ${!every && total > n && html`<button type="button" class="link" onClick=${all}>Choose all ${num(total)} that match</button>`}<span class="push"></span>
    <${Menu} up small label="Set status" items=${["new", "callback", "interested", "won", "lost", "not_interested", "wrong_number", "do_not_call"].map((s) => ({ words: STATUS[s], onPress: () => status(s) }))} />
    <${Key} small onPress=${() => setMoving(true)}>Move to a list<//><${Key} small icon="trash" onPress=${remove}>Delete<//><${Key} small kind="quiet" icon="close" tip="Choose none" onPress=${done} /><//>
    ${moving && html`<${Move} them=${them} lists=${lists} close=${() => setMoving(false)} move=${async (to) => { await bulk({ action: "list", list: to }, `Moved to “${to}”:`); setMoving(false); }} />`}</div>`;
}
const Lists = ({ id, lists }) => html`<datalist id=${id}>${lists.filter((l) => !l.practice && l.name).map((l) => html`<option value=${l.name} />`)}</datalist>`;
function Move({ them, lists, close, move }) {
  const [to, setTo] = useState("");
  return html`<${Dialog} title=${`Move ${them}`} onClose=${close} footer=${html`<${Key} onPress=${close}>Cancel<//><${Key} kind="main" disabled=${!to.trim()} why="Enter the name of a list" onPress=${() => move(to.trim())}>Move them<//>`}>
    <${Field} label="To which list" value=${to} onInput=${setTo} list="move-lists" maxlength="60" hint="Pick one you have, or type a new name." /><${Lists} id="move-lists" lists=${lists} /><//>`;
}

/* ---------- Adding one by hand ---------- */
function Add({ close }) {
  const [f, setF] = useState({ name: "", phone: "", company: "", email: "", list: "", notes: "" }), [wrong, setWrong] = useState(""), [lists, setLists] = useState([]);
  useEffect(() => { api("GET", "/api/leads?size=1").then((d) => setLists(d.lists), () => {}); }, []);
  const put = (k) => (v) => { setF((f) => ({ ...f, [k]: v })); if (k === "phone") setWrong(""); };
  const save = async () => {
    if (!f.phone.trim()) return setWrong("Enter a phone number");
    let r;
    try { r = await api("POST", "/api/leads", f); } catch (e) { return setWrong(e.message); }
    say(r.blocked ? "Added, but this number is on the do-not-call list and won't be called" : `Added ${f.name.trim() || f.phone.trim()}`);
    close();
  };
  return html`<${Dialog} title="Add a lead" onClose=${close} footer=${html`<${Key} onPress=${close}>Cancel<//><${Key} kind="main" onPress=${save}>Add this lead<//>`}>
    <form class="leads-form" onSubmit=${(e) => { e.preventDefault(); save(); }}>
      <${Field} label="Name" value=${f.name} onInput=${put("name")} maxlength="120" /><${Field} label="Phone" type="tel" value=${f.phone} onInput=${put("phone")} wrong=${wrong} hint=${wrong ? null : "With the country code, like +1 555 123 4567"} />
      <${Field} label="Company" value=${f.company} onInput=${put("company")} /><${Field} label="Email" type="email" value=${f.email} onInput=${put("email")} />
      <${Field} class="both" label="List" value=${f.list} onInput=${put("list")} list="add-lists" maxlength="60" placeholder="Added by hand" /><${Lists} id="add-lists" lists=${lists} />
      <${Field} class="both" label="Notes" type="area" rows="3" value=${f.notes} onInput=${put("notes")} hint="The agent reads these before the call." /><button hidden></button></form><//>`;
}

/* ---------- Calling now ---------- */
async function dial(lead, agent, force) {
  try { await api("POST", "/api/dial", { lead_id: lead.id, agent_id: agent.id, force }); } catch (e) {
    if (force || !/outside your calling hours/.test(e.message)) throw e;
    if (await ask({ title: `Call ${first(lead.name)} anyway?`, text: e.message, yes: "Call anyway" })) await dial(lead, agent, true);
    return;
  }
  say(`${agent.name} is calling ${lead.name}`, { action: { label: "Show it", onPress: () => go("floor") } });
}
function CallNow({ lead, small, kind = "main", left }) {
  const agents = use((s) => s.agents), live = use((s) => Object.values(s.live).find((c) => c.lead_id === lead.id)?.id), dialing = use((s) => Object.values(s.dialing).some((d) => d.lead_id === lead.id));
  if (live || dialing) return html`<${Key} small=${small} kind=${kind} icon="phone" onPress=${() => { if (live) set({ open: live }); go("floor"); }}>${live ? "See the call" : "Dialing"}<//>`;
  const no = lead.blocked || lead.status === "do_not_call" ? "This number is on the do-not-call list" : REACHED.has(lead.status) ? `Change the status first. It is “${STATUS[lead.status]}”` : !agents.length ? "Create an agent first" : "";
  return html`<${Menu} label="Call now" icon="phone" kind=${kind} small=${small} left=${left} disabled=${!!no} why=${no} note="Who should call?" items=${agents.map((a) => ({ words: a.name, icon: "voice", onPress: () => dial(lead, a) }))} />`;
}

/* ---------- One lead ---------- */
const stamp = (ts) => { const d = new Date(ts * 1000 - new Date(ts * 1000).getTimezoneOffset() * 6e4); return d.toISOString().slice(0, 16); };
function Lead({ id, close }) {
  const { data: l, error, load } = useLoaded("/api/leads/" + encodeURIComponent(id));
  const [editing, setEditing] = useState(null), [wrong, setWrong] = useState(""), [notes, setNotes] = useState(null), [time, setTime] = useState(null);
  if (!l) return html`<aside class="lead plate" aria-label="Lead"><div class="lead-top"><span class="push"></span><${Key} kind="quiet" icon="close" tip="Close" onPress=${close} /></div>
    ${error ? html`<${Empty} title="This lead could not be shown"><p>${error.message}</p><//>` : html`<${Reading} />`}</aside>`;
  const save = async (some, words) => { await api("PUT", "/api/leads/" + id, some); await load(); if (words) say(words); };
  const saveNotes = async () => {
    if (notes == null || notes.trim() === (l.notes || "")) return setNotes(null);
    try { await save({ notes }, "Notes saved"); setNotes(null); } catch (e) { oops(e); }
  };
  const status = async (to) => {
    if (to === "do_not_call" && !l.practice && !await ask({ title: `Never call ${l.name} again?`, text: "The number goes on the do-not-call list, and no campaign will call it.", yes: "Don't call again", stop: true })) return load();
    try { await save({ status: to }, `Set to “${STATUS[to]}”`); } catch (e) { oops(e); }
  };
  const allow = async () => {
    if (!await ask({ title: `Allow calls to ${l.name} again?`, text: "Only do this if they asked for it. The number comes off the do-not-call list.", yes: "Allow calls" })) return;
    await api("DELETE", "/api/dnc/" + encodeURIComponent(l.phone));
    await save({ status: "new" }, "Calls are allowed again");
  };
  const remove = async () => {
    if (!await ask({ title: `Delete ${l.name}?`, text: "The notes are gone for good. Finished calls stay on the Calls page.", yes: "Delete lead", stop: true })) return;
    await api("DELETE", "/api/leads/" + id);
    say(`Deleted ${l.name}`);
    close();
  };
  const store = async () => { try { await save(editing, "Saved"); setEditing(null); } catch (e) { setWrong(e.message); } };
  const setBack = async () => {
    const ts = new Date(time).getTime() / 1000;
    if (!ts) return say("Pick a day and a time", { wrong: true });
    await save({ callback_ts: ts, callback_at: "", status: "callback" }, `Call back ${when(ts)}`);
    setTime(null);
  };
  const noBack = async () => { await save({ callback_ts: null, callback_at: "", ...(l.status === "callback" && { status: "contacted" }) }, "Callback removed"); setTime(null); };
  const extra = Object.entries(l.extra || {}).filter(([, v]) => v), put = (k) => (v) => { setEditing((e) => ({ ...e, [k]: v })); setWrong(""); };
  const back = l.callback_ts || l.status === "callback";
  return html`<aside class="lead plate" aria-label=${l.name}>
    <div class="lead-top"><div><h2>${l.name}</h2>${l.company && html`<p class="quiet-ink">${l.company}</p>`}</div><${Key} kind="quiet" icon="close" tip="Close" onPress=${close} /></div>
    ${editing ? html`<form class="lead-edit" onSubmit=${(e) => { e.preventDefault(); store(); }}>
        <${Field} label="Name" value=${editing.name} onInput=${put("name")} maxlength="120" /><${Field} label="Phone" type="tel" value=${editing.phone} onInput=${put("phone")} disabled=${!!l.practice} hint=${l.practice ? "Practice customers have no real number." : null} />
        <${Field} label="Company" value=${editing.company} onInput=${put("company")} /><${Field} label="Email" value=${editing.email} onInput=${put("email")} />
        ${!l.practice && html`<${Field} label="List" value=${editing.list} onInput=${put("list")} maxlength="60" />`}
        ${wrong && html`<p class="leads-wrong" role="alert">${wrong}</p>`}
        <div class="row"><${Key} kind="main" onPress=${store}>Save changes<//><${Key} onPress=${() => { setEditing(null); setWrong(""); }}>Cancel<//></div><button hidden></button></form>`
      : html`<div class="lead-reach"><p><b>${l.phone_text}</b>${l.local_time && html`<span>${their(l.local_time)} there now</span>`}</p>${l.email && html`<p>${l.email}</p>`}
          <p class="quiet-ink">${l.practice ? "A practice customer" : `On the list “${l.list}”`}${l.attempts ? `, called ${l.attempts === 1 ? "once" : count(l.attempts, "time")}` : ", not called yet"}</p></div>
        <div class="row"><${CallNow} lead=${l} left /><${Key} icon="edit" onPress=${() => setEditing({ name: l.name, phone: l.phone_text, company: l.company, email: l.email, list: l.list })}>Edit<//>
          <span class="push"></span><${Key} kind="quiet" icon="trash" tip="Delete this lead" onPress=${remove} /></div>`}
    ${(l.blocked || l.status === "do_not_call") && html`<div class="lead-stop"><${Icon} name="warn" /><span>On the do-not-call list. No agent will call this number.</span><${Key} small onPress=${allow}>Allow calls<//></div>`}
    <div class="lead-state"><${Field} label="Where it stands" type="select" value=${l.status} onInput=${status} options=${Object.entries(STATUS).filter(([s]) => s !== "calling" || l.status === s)} />
      <div class="field"><span class="label">Interest</span><span class="lead-score">${l.score == null ? html`<span class="none">None yet</span>` : html`<${Score} value=${l.score} /> of 100`}</span></div></div>
    <section><h3>Callback</h3>${time != null ? html`<${Field} type="datetime-local" value=${time} onInput=${setTime} aria-label="When to call back" hint="By the clock of this computer." />
        <div class="row"><${Key} small kind="main" onPress=${setBack}>Save the time<//><${Key} small onPress=${() => setTime(null)}>Cancel<//>${back && html`<span class="push"></span><${Key} small kind="quiet" onPress=${noBack}>Remove the callback<//>`}</div>`
      : html`<div class="row"><span>${l.callback_ts ? capital(when(l.callback_ts)) : back ? "Wants a call, no time set" : html`<span class="none">None planned</span>`}${l.callback_at && html`<small class="said">They said “${l.callback_at}”</small>`}</span>
        <span class="push"></span><${Key} small icon="calendar" onPress=${() => setTime(stamp(l.callback_ts || Math.ceil(now() / 3600) * 3600 + 86400))}>${l.callback_ts ? "Change" : "Set a time"}<//></div>`}</section>
    <section><h3><label for="lead-notes">Notes</label></h3><${Field} id="lead-notes" type="area" rows=${3} value=${notes ?? l.notes} onInput=${setNotes} onBlur=${saveNotes} placeholder="Anything the agent should know before the next call" />
      ${notes != null && notes.trim() !== (l.notes || "") && html`<div class="row"><${Key} small kind="main" onPress=${saveNotes}>Save the notes<//></div>`}</section>
    ${extra.length > 0 && html`<section><h3>From the import</h3><dl>${extra.map(([k, v]) => html`<div><dt>${k}</dt><dd>${String(v)}</dd></div>`)}</dl></section>`}
    <section><h3>Calls</h3>${l.calls.length ? html`<ol class="lead-calls">${l.calls.map((c) => html`<li key=${c.id}><a href=${href("calls", c.id)}>
        <span class="row"><b>${capital(result(c))}</b><span class="push">${c.score > 0 && html`<${Score} value=${c.score} />`}</span></span>
        <small><${Ago} ts=${c.started} />${c.duration > 0 ? ` with ${c.agent_name}, ${mmss(c.duration)}` : ` by ${c.agent_name}`}</small>
        ${c.summary && html`<p>${c.summary}</p>`}${c.disposition_note && html`<p>Note after the call: ${c.disposition_note}</p>`}</a></li>`)}</ol>`
      : html`<p class="none">Nobody has called ${first(l.name)} yet.</p>`}</section></aside>`;
}

/* ---------- Callbacks ---------- */
function Callbacks({ id, open }) {
  const { data, error, load } = useLoaded("/api/callbacks");
  if (!data) return error ? html`<${Failed} error=${error} load=${load} />` : html`<${Reading} />`;
  if (!data.length) return html`<div class="plate"><${Empty} title="No callbacks planned"><p>When a customer asks to be called at another time, they appear here with the time they asked for. You can also set a time on any lead.</p><${Key} onPress=${() => go("leads")}>Show all leads<//><//></div>`;
  const t = now(), groups = { Overdue: [], Today: [], Tomorrow: [], Later: [], "No time set": [] };
  for (const l of data) groups[!l.callback_ts ? "No time set" : l.callback_ts < t ? "Overdue" : { today: "Today", tomorrow: "Tomorrow" }[day(l.callback_ts)] || "Later"].push(l);
  return html`${Object.entries(groups).filter(([, rows]) => rows.length).map(([title, rows]) => html`<section class="back" key=${title}><h2>${title} <span>${num(rows.length)}</span></h2>
      <ul>${rows.map((l) => html`<li key=${l.id} class=${l.id === id ? "on" : ""}><button type="button" onClick=${() => open(l.id)} aria-label=${`Open ${l.name}`}>
        <span class="back-when">${!l.callback_ts ? html`<span class="none">Any time</span>` : ["Today", "Tomorrow"].includes(title) ? clock(l.callback_ts) : capital(when(l.callback_ts))}</span>
        <span class="back-who"><${Who} l=${l} /><small>${l.phone_text}</small></span>
        <span class="back-why">${l.callback_at && html`<span>“${l.callback_at}”</span>`}<small>${l.last_summary || l.notes}</small></span></button><${CallNow} lead=${l} small kind="plain" /></li>`)}</ul></section>`)}
    ${data.length >= 200 && html`<p class="quiet-ink">These are the 200 that are due first.</p>`}`;
}

/* ---------- Do not call ---------- */
function DoNotCall() {
  const [q, setQ] = useState(""), [asked, setAsked] = useState(""), [phones, setPhones] = useState(""), [unclear, setUnclear] = useState([]);
  useEffect(() => { const timer = setTimeout(() => setAsked(q.trim()), 180); return () => clearTimeout(timer); }, [q]);
  const { data, error, load } = useLoaded("/api/dnc?" + query({ q: asked }));
  const add = async () => {
    const r = await api("POST", "/api/dnc", { phones });
    setUnclear(r.not_understood);
    setPhones(r.not_understood.join("\n"));
    say(r.added ? `Added ${count(r.added, "number")}` : r.not_understood.length ? "No number was added" : "Already on the list");
    load();
  };
  const remove = async (row) => {
    if (!await ask({ title: `Allow calls to ${row.phone_text} again?`, text: "Only do this if they asked for it.", yes: "Allow calls" })) return;
    await api("DELETE", "/api/dnc/" + encodeURIComponent(row.phone));
    say("Removed from the do-not-call list");
    load();
  };
  return html`<div class="dnc"><div>
      <${Field} type="search" icon="search" value=${q} onInput=${setQ} placeholder="Phone number or reason" aria-label="Search the do-not-call list" />
      ${!data ? (error ? html`<${Failed} error=${error} load=${load} />` : html`<${Reading} />`) : html`<${Table} label="Do not call" keyOf=${(r) => r.phone} rows=${data.rows} columns=${[
        { id: "phone_text", title: "Phone", cell: (r) => html`<b class="nowrap">${r.phone_text}</b>` }, { id: "reason", title: "Why" }, { id: "added", title: "Since", cell: (r) => html`<span class="nowrap"><${Ago} ts=${r.added} /></span>` },
        { id: "act", title: html`<span class="unseen">Allow again</span>`, n: true, cell: (r) => html`<${Key} small kind="quiet" onPress=${() => remove(r)} aria-label=${`Allow calls to ${r.phone_text}`}>Allow calls<//>` }]}
        empty=${html`<div class="plate"><${Empty} title=${asked ? "Not on the list" : "The list is empty"}><p>${asked ? `No number here matches “${asked}”.` : "Whoever asks an agent not to be called again is added here by itself."}</p><//></div>`} />
      ${data.total > 0 && html`<p class="pager">${data.total > data.rows.length ? `The newest ${num(data.rows.length)} of ${count(data.total, "number")}. Search to find the others.` : count(data.total, "number")}</p>`}`}</div>
    <div class="plate"><h2>Add numbers</h2><p class="quiet-ink">Nobody on this list is ever called, whatever list or campaign they are in.</p>
      <${Field} type="area" rows=${7} label="Phone numbers" value=${phones} onInput=${(v) => { setPhones(v); setUnclear([]); }} hint="One in each line. You can paste them from Excel."
        wrong=${unclear.length ? `${unclear.length === 1 ? "This line is not a phone number we can read" : `These ${unclear.length} lines are not phone numbers we can read`}. Correct and add again.` : null} />
      <${Key} kind="main" disabled=${!phones.trim()} why="Enter a phone number first" onPress=${add}>Add to the list<//></div></div>`;
}

/* ---------- Importing a file ---------- */
// The server works out the columns. To correct them we send it the same rows again under the column names it knows, so there is one judge of what a phone number is.
const PARTS = [["phone", "Phone"], ["phone2", "Another phone"], ["name", "Name"], ["first", "First name"], ["last", "Last name"], ["company", "Company"], ["email", "Email"], ["notes", "Notes"], ["extra", "Keep as a detail"], ["", "Leave out"]];
const HEAD = { name: "Name", first: "First name", last: "Last name", company: "Company", email: "Email", notes: "Notes" };
const titleOf = (sheet, head, i) => (head >= 0 && sheet.rows[head][i]) || `Column ${i + 1}`;

/** Which column is what, from the names the server gives back. */
function guess(sheet, columns) {
  const { rows, width } = sheet, said = Object.entries(columns).map(([field, words]) => [field, words, words.split(", ")]), known = said.flatMap((s) => s[2]);
  const named = known.some((w) => !/^Column \d+$/.test(w)), full = (r) => new Set(r.filter(Boolean));
  let head = named ? rows.slice(0, 1000).findIndex((r) => said.every(([, words, some]) => { const has = full(r); return has.has(words) || some.every((w) => has.has(w) || /^Column \d+$/.test(w)); })) : -1;
  if (!known.length && rows[0]?.some(Boolean) && !rows[0].some((v) => /\d{3}/.test(v))) head = 0;
  const map = Array.from({ length: width }, (_, i) => {
    const title = titleOf(sheet, head, i), hit = said.find(([, words, some]) => words === title || some.includes(title));
    return hit ? hit[0] : head >= 0 && rows[head][i] ? "extra" : "";
  });
  map.forEach((f, i) => { if (f === "phone" && map.indexOf("phone") < i) map[i] = "phone2"; });
  if (map.filter((f) => f === "name").length > 1) map.forEach((f, i) => { if (f === "name") map[i] = /last|surname|family|გვარი|фамилия/i.test(titleOf(sheet, head, i)) ? "last" : "first"; });
  return { head, map };
}
const csv = (rows) => new Blob(["\ufeff" + rows.map((r) => r.map((v) => (/[",\n\r;\t|]/.test(v) ? `"${v.replaceAll('"', '""')}"` : v)).join(",")).join("\r\n")], { type: "text/csv" });
function corrected(sheet, { head, map }) {
  const order = ["phone", "phone2"], cols = map.map((f, i) => [f, i]).filter(([f]) => f).sort((a, b) => (order.indexOf(b[0]) >= 0) - (order.indexOf(a[0]) >= 0) || order.indexOf(a[0]) - order.indexOf(b[0]));
  const names = cols.map(([f, i]) => { const t = titleOf(sheet, head, i); return f === "phone" ? "Phone" : f === "phone2" ? (/phone|mobile|cell|tel\b/i.test(t) && t !== "Phone" ? t : `${t} phone`) : HEAD[f] || t; });
  return csv([names, ...sheet.rows.slice(head + 1).map((r) => cols.map(([, i]) => r[i] ?? ""))]);
}

function Import() {
  const [job, setJob] = useState(null), [over, setOver] = useState(false), [name, setName] = useState(""), turn = useRef(0), input = useRef();
  useEffect(() => () => { turn.current = -1e9; }, []);
  /** Asks the server what it would do with the file. Without `fix` it finds the columns itself. */
  const check = async (next, fix) => {
    const mine = ++turn.current, { file, sheets, at } = next, sheet = sheets?.[at === -1 ? 0 : at], whole = !sheets || at === -1 || sheets.length === 1;
    const sent = fix ? corrected(sheet, fix) : whole ? file : csv(sheet.rows), form = new FormData();
    form.append("file", sent, sent === file ? file.name : "list.csv");
    setJob({ ...next, ...fix, sent: null, busy: true, error: null });
    try {
      const got = await api("POST", "/api/leads/import?preview=true", form);
      if (mine !== turn.current) return;
      const fixed = fix || (sheet ? guess(sheet, got.columns) : { head: -1, map: [] });
      const noPhone = fix && !(got.columns.phone || "").startsWith("Phone");      // the server looks elsewhere when the chosen column has no numbers
      setJob({ ...next, ...fixed, busy: false, sent, shift: fix ? fix.head : 0, got: noPhone ? { ...got, found: 0, new: 0 } : got, noPhone, error: null });
    } catch (e) { if (mine === turn.current) setJob({ ...next, ...fix, busy: false, sent: null, error: e.message }); }
  };
  const take = async (file) => {
    if (!file) return;
    setName(file.name.replace(/\.\w+$/, "").slice(0, 60));
    setJob({ file, busy: true });
    let sheets = null;
    try { sheets = (await readSheets(file)).filter((s) => s.width); } catch (e) { console.info("The columns can't be shown:", e.message); }
    check({ file, sheets: sheets?.length ? sheets : null, at: sheets?.length > 1 ? -1 : 0 });
  };
  const save = async () => {
    const form = new FormData();
    form.append("file", job.sent, job.sent === job.file ? job.file.name : "list.csv");
    const r = await api("POST", "/api/leads/import?" + query({ list_name: name.trim() }), form);
    say(`Added ${count(r.added, "lead")} to “${r.list}”` + (r.blocked ? `. ${num(r.blocked)} of them are on the do-not-call list` : ""));
    go("leads", "", r.added ? { list: r.list } : {});
  };
  const pick = html`<input ref=${input} type="file" class="unseen" tabindex="-1" aria-label="Choose a file" accept=".csv,.xlsx,.xlsm,.tsv,.txt" onChange=${(e) => { take(e.target.files[0]); e.target.value = ""; }} />`;
  const drop = { onDragOver: (e) => { e.preventDefault(); setOver(true); }, onDragLeave: (e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOver(false); }, onDrop: (e) => { e.preventDefault(); setOver(false); take(e.dataTransfer.files[0]); } };
  const { got } = job || {}, sheet = job?.sheets?.[Math.max(0, job.at)], fixed = job?.at === -1;
  const set1 = (i, f) => { const map = [...job.map]; if (f === "phone") map.forEach((g, k) => { if (g === "phone") map[k] = "phone2"; }); else if (["name", "first", "last", "company", "email"].includes(f)) map.forEach((g, k) => { if (g === f) map[k] = "extra"; }); map[i] = f; check(job, { head: job.head, map }); };
  const noPick = job?.map && !job.map.includes("phone"), same = got ? got.found - got.new : 0;
  const why = job?.busy ? "The file is still being read" : job?.error || noPick || job?.noPhone ? "Choose the column with the phone numbers first" : "There is nobody new in this file";
  return html`<main class="page leads import" ...${drop}><header><h1>Import a list</h1>${job && html`<span class="quiet-ink file-name cut">${job.file.name}</span>`}<span class="push"></span>
      ${job && html`<${Key} icon="upload" onPress=${() => input.current.click()}>Choose another file<//>`}<${Key} onPress=${() => go("leads")}>Cancel<//></header>${pick}
    ${!job ? html`<button type="button" class=${"drop" + (over ? " over" : "")} onClick=${() => input.current.click()}><${Icon} name="upload" /><b>Drop an Excel or CSV file here, or click to choose one</b>
        <span>It needs a column with phone numbers. Names, companies, emails and notes are found too, with or without column names in the first row.</span><span>You see what will be added before anything is saved.</span></button>`
    : job.error && !got ? html`<div class="plate"><${Empty} title="This file can't be used"><p>${job.error}</p><${Key} kind="main" onPress=${() => input.current.click()}>Choose another file<//><//></div>`
    : !got ? html`<div class="plate"><${Reading}>Reading the file. A long list takes a few seconds.<//></div>`
    : html`<div class="plate import-sum" aria-live="polite" aria-busy=${job.busy ? "true" : null}>
        <p><b>${num(got.new)}</b>${got.new === 1 ? "lead" : "leads"} will be added</p><p><b>${num(same)}</b>already here or twice in the file</p>${got.dnc > 0 && html`<p><b>${num(got.dnc)}</b>marked “do not call” in the file, and will never be called</p>`}<p><b>${num(got.problem_count)}</b>${got.problem_count === 1 ? "row" : "rows"} will be skipped</p>
        <form onSubmit=${(e) => e.preventDefault()}><${Field} label="Name of the list" value=${name} onInput=${setName} maxlength="60" />
        <${Key} kind="main" disabled=${job.busy || !job.sent || noPick || !got.new} why=${why} onPress=${save}>${job.busy ? "Checking" : `Add ${count(got.new, "lead")}`}<//></form></div>
      ${(job.error || noPick || job.noPhone) && html`<p class="leads-wrong" role="alert"><${Icon} name="warn" />${job.error || (noPick ? "Choose the column with the phone numbers below." : "There are no phone numbers in the column you chose. Choose another one below.")}</p>`}
      ${sheet ? html`<section class="cols"><div class="cols-head"><div><h2>Is every column right?</h2><p class="quiet-ink">${fixed ? "All sheets are imported. Choose one sheet to change its columns." : "Change what a column is, and the numbers above follow."}</p></div>
          <span class="push"></span>${job.sheets.length > 1 && html`<${Field} type="select" value=${job.at} aria-label="Sheet" onInput=${(v) => check({ ...job, at: +v })} options=${[[-1, `All ${job.sheets.length} sheets`], ...job.sheets.map((s, i) => [i, s.name])]} />`}
          ${!fixed && html`<${Switch} label="The file has column names" on=${job.head >= 0} onChange=${(yes) => check(job, { head: yes ? Math.max(0, sheet.rows.findIndex((r) => r.some(Boolean))) : -1, map: job.map })} />`}</div>
        <div class="table-box"><table class="table"><thead><tr>${job.map.map((f, i) => html`<th key=${i} class=${f ? "" : "off"}><span class="cut">${titleOf(sheet, job.head, i)}</span>
            <select class="input" aria-label=${`What ${titleOf(sheet, job.head, i)} is`} disabled=${fixed} onChange=${(e) => set1(i, e.target.value)}>${PARTS.map(([v, words]) => html`<option value=${v} selected=${v === f}>${words}</option>`)}</select></th>`)}</tr></thead>
          <tbody>${sheet.rows.slice(job.head + 1).filter((r) => r.some(Boolean)).slice(0, 6).map((r) => html`<tr>${job.map.map((f, i) => html`<td class=${f ? "" : "off"}><span class="cut">${r[i]}</span></td>`)}</tr>`)}</tbody></table></div></section>`
      : html`<section class="cols"><h2>The first people in the file</h2><${Table} label="The first people in the file" keyOf=${(r) => r.phone} rows=${got.sample} columns=${[{ id: "name", title: "Name" }, { id: "phone", title: "Phone" }, { id: "company", title: "Company" }, { id: "email", title: "Email" }]} /></section>`}
      ${got.problem_count > 0 && html`<section class="skips"><h2>What will be skipped, and why</h2><ul>${got.problems.map((p) => html`<${Skip} p=${p} sheet=${fixed ? null : sheet} shift=${job.shift} />`)}</ul>
        ${got.problem_count > got.problems.length && html`<p class="quiet-ink">And ${count(got.problem_count - got.problems.length, "more row")}.</p>`}</section>`}`}</main>`;
}
/** "Row 5: no phone number", with what is written in that row. */
function Skip({ p, sheet, shift }) {
  const m = /^(.*?[Rr]ow )(\d+): (.*)$/s.exec(p);
  if (!m) return html`<li><span class="skip-why">${p}</span></li>`;
  const n = +m[2] + shift, row = sheet?.rows[n - 1]?.filter(Boolean).join(", ");
  return html`<li><b>${m[1]}${num(n)}</b><span class="skip-why">${capital(m[3])}</span>${row && html`<span class="cut">${row}</span>`}</li>`;
}

/* ---------- Reading a file here, only to show its columns ---------- */
async function readSheets(file) {
  const data = new Uint8Array(await file.arrayBuffer());
  const sheets = data[0] === 0x50 && data[1] === 0x4b ? await readExcel(data) : [{ name: "", rows: readText(data) }];
  return sheets.map(({ name, rows }) => ({ name, rows, width: rows.some((r) => r.some(Boolean)) ? rows.reduce((w, r) => Math.max(w, r.length), 0) : 0 }));
}
function decode(data) {
  if (data[0] === 0xff && data[1] === 0xfe) return new TextDecoder("utf-16le").decode(data);
  if (data[0] === 0xfe && data[1] === 0xff) return new TextDecoder("utf-16be").decode(data);
  try { return new TextDecoder("utf-8", { fatal: true }).decode(data); } catch { /* an old Windows file */ }
  const western = new TextDecoder("windows-1252").decode(data);
  return /[À-ÿ]{4}/.test(western) ? new TextDecoder("windows-1251").decode(data) : western;
}
function readText(data) {
  const text = decode(data), top = text.split(/\r\n|\r|\n/).slice(0, 20);
  let mark = ",", best = [0, 0];
  for (const d of ["\t", ";", "|", ","]) {                   // the one that is there equally often in most lines, as on the server
    const often = {};
    for (const line of top) { const n = line.split(d).length - 1; if (n) often[n] = (often[n] || 0) + 1; }
    for (const [n, lines] of Object.entries(often)) if (lines > best[0] || (lines === best[0] && +n > best[1])) { best = [lines, +n]; mark = d; }
  }
  const rows = [];
  let row = [], cell = "", quoted = false, fresh = true;
  const end = () => { row.push(cell.trim()); cell = ""; fresh = true; };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) { if (c !== '"') cell += c; else if (text[i + 1] === '"') { cell += c; i++; } else quoted = false; }
    else if (c === '"' && fresh) { quoted = true; fresh = false; }
    else if (c === mark) end();
    else if (c === "\n" || c === "\r") { if (c === "\r" && text[i + 1] === "\n") i++; end(); rows.push(row); row = []; }
    else { cell += c; fresh = false; }
  }
  if (cell || row.length) { end(); rows.push(row); }
  return rows;
}
async function readExcel(data) {
  const view = new DataView(data.buffer), files = {};
  let at = data.length - 22;
  while (at >= 0 && view.getUint32(at, true) !== 0x06054b50) at--;
  if (at < 0) throw new Error("not a workbook");
  for (let n = view.getUint16(at + 10, true), p = view.getUint32(at + 16, true); n--;) {
    const long = view.getUint16(p + 28, true), from = view.getUint32(p + 42, true);
    files[new TextDecoder().decode(data.subarray(p + 46, p + 46 + long))] = { packed: view.getUint16(p + 10, true) === 8, size: view.getUint32(p + 20, true), from };
    p += 46 + long + view.getUint16(p + 30, true) + view.getUint16(p + 32, true);
  }
  const xml = async (path) => {
    const f = files[path];
    if (!f) return null;
    const start = f.from + 30 + view.getUint16(f.from + 26, true) + view.getUint16(f.from + 28, true), bytes = new Blob([data.subarray(start, start + f.size)]);
    return new DOMParser().parseFromString(await (f.packed ? new Response(bytes.stream().pipeThrough(new DecompressionStream("deflate-raw"))) : bytes).text(), "application/xml");
  };
  const all = (node, tag) => [...(node?.getElementsByTagNameNS("*", tag) || [])], words = (node) => all(node, "t").filter((t) => t.parentNode.localName !== "rPh").map((t) => t.textContent).join("");
  const [book, links, strings, styles] = await Promise.all(["xl/workbook.xml", "xl/_rels/workbook.xml.rels", "xl/sharedStrings.xml", "xl/styles.xml"].map(xml));
  const shared = all(strings, "si").map(words), paths = Object.fromEntries(all(links, "Relationship").map((r) => [r.getAttribute("Id"), r.getAttribute("Target")]));
  const own = Object.fromEntries(all(styles, "numFmt").map((f) => [f.getAttribute("numFmtId"), f.getAttribute("formatCode").replace(/"[^"]*"|\[[^\]]*\]/g, "")]));
  const dates = all(all(styles, "cellXfs")[0], "xf").map((x) => { const f = +x.getAttribute("numFmtId"); return (f >= 14 && f <= 22) || /[dy]/i.test(own[f] || ""); });
  const sheets = [];
  for (const s of all(book, "sheet")) {
    const target = paths[s.getAttributeNS("http://schemas.openxmlformats.org/officeDocument/2006/relationships", "id")] || "", doc = await xml(target[0] === "/" ? target.slice(1) : "xl/" + target), rows = [];
    for (const r of all(doc, "row")) {
      const row = [];
      let col = 0;
      for (const c of r.children) {
        const ref = /^[A-Z]+/.exec(c.getAttribute("r") || "")?.[0];
        if (ref) col = [...ref].reduce((n, l) => n * 26 + l.charCodeAt(0) - 64, 0) - 1;
        const type = c.getAttribute("t")?.replace(/^n$/, ""), v = [...c.children].find((x) => x.localName === "v")?.textContent ?? "";
        row[col++] = (type === "s" ? shared[+v] ?? "" : type === "inlineStr" ? words(c) : type || v === "" ? v
          : dates[+c.getAttribute("s")] ? new Date(Math.round((+v - 25569) * 864e5)).toISOString().slice(0, 16).replace("T", " ").replace(" 00:00", "") : String(+v)).trim();
      }
      rows[(+r.getAttribute("r") || rows.length + 1) - 1] = Array.from(row, (v) => v ?? "");
    }
    sheets.push({ name: s.getAttribute("name"), rows: Array.from(rows, (r) => r ?? []) });
  }
  return sheets;
}
