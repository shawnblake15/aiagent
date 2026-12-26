// Settings: one topic at a time, #/settings/<topic>. The list on the left also says how each one is set now.
// What is changed is kept in S.settingsDraft until it is saved, whichever topic or page is looked at in between. People are saved at once.
import { html, S, set, use, api, href, say, ask, list, num, count, seconds, capital, useState, useEffect, useId, Key, Icon, Field, Choice, Switch, Dialog, Table, Ago } from "../parts.js";

S.settingsDraft ||= {};
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
function change(fields) {
  const next = { ...S.settingsDraft, ...fields };
  for (const k in next) if (same(next[k], S.settings[k])) delete next[k];
  set({ settingsDraft: next });
}
addEventListener("beforeunload", (e) => { if (Object.keys(S.settingsDraft).length) e.preventDefault(); });

/* ---------- Small parts ---------- */
const Part = ({ title, about, children }) => html`<section class="part">${title && html`<div><h3>${title}</h3>${about && html`<p>${about}</p>`}</div>`}${children}</section>`;
const Note = ({ children }) => html`<p class="note"><${Icon} name="warn" /><span>${children}</span></p>`;

/** A number with minus and plus. It may be typed, too; what is out of range is put right when the field is left. */
function Amount({ label, hint, value, min, max, step = 1, unit, onChange }) {
  const [typed, setTyped] = useState(null), id = useId(), fit = (n) => Math.max(min, Math.min(max, n));
  const leave = () => { if (typed != null) { const n = Math.round(Number(typed)); if (typed.trim() && !Number.isNaN(n)) onChange(fit(n)); setTyped(null); } };
  const by = (d) => () => { setTyped(null); onChange(fit(d > 0 ? Math.floor(value / step) * step + step : Math.ceil(value / step) * step - step)); };
  return html`<div class="field amount"><label for=${id}>${label}</label>
    <div class="row"><${Key} small again icon="minus" tip="Less" disabled=${value <= min} onPress=${by(-1)} /><input id=${id} class="input" inputmode="numeric" value=${typed ?? value} aria-describedby=${id + "-hint"}
      onInput=${(e) => { const t = e.target.value, n = Number(t); setTyped(t); if (t.trim() && Number.isInteger(n) && n >= min && n <= max) onChange(n); }} onBlur=${leave} /><${Key} small again icon="plus" tip="More" disabled=${value >= max} onPress=${by(1)} /><span>${unit}</span></div>
    ${hint && html`<span class="hint" id=${id + "-hint"}>${hint}</span>`}</div>`;
}

/* ---------- Company ---------- */
const REGIONS = "AC AD AE AF AG AI AL AM AO AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GT GU GW GY HK HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TA TC TD TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG US UY UZ VA VC VE VG VI VN VU WF WS XK YE YT ZA ZM ZW";
const names = new Intl.DisplayNames(["en"], { type: "region" });
const COUNTRIES = REGIONS.split(" ").map((c) => [c, names.of(c)]).sort((a, b) => a[1].localeCompare(b[1]));

const Company = ({ s }) => html`
  <${Part}><${Field} label="Company name" class="narrow" value=${s.company_name} onInput=${(v) => change({ company_name: v })} maxlength="80" hint="Agents say it where the opening line has “your company”." />
    ${!s.company_name.trim() && html`<${Note}>Without a name, agents say “our company”.<//>`}<//>
  <${Part}><${Field} label="Country" class="narrow" type="select" options=${COUNTRIES} value=${s.country} onInput=${(v) => change({ country: v })} hint="Phone numbers in your lists that have no country code are taken to be from here." /><//>
  <${Part}><${Field} label="Rules for all agents" type="area" rows="7" maxlength="6000" value=${s.rules} onInput=${(v) => change({ rules: v })} hint="How agents behave on every call, whatever they are calling about. What to say and to offer belongs to each agent." /><//>`;

/* ---------- Calling hours ---------- */
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const hour = (t) => { const [h, m] = t.split(":").map(Number); return h + m / 60; };
const saidHour = (t) => { const [h, m] = t.split(":").map(Number); return `${h % 12 || 12}${m ? ":" + String(m).padStart(2, "0") : ""} ${h < 12 ? "AM" : "PM"}`; };
function saidDays(days) {                // "Monday to Saturday", "Monday, Wednesday and Friday"
  if (days.length === 7) return "every day";
  const runs = [];
  for (const d of days) { const last = runs.at(-1); if (last && last.at(-1) === d - 1) last.push(d); else runs.push([d]); }
  return list(runs.flatMap((r) => (r.length > 2 ? [`${DAYS[r[0]]} to ${DAYS[r.at(-1)]}`] : r.map((d) => DAYS[d]))));
}
/** From when to when calls go out on a day, in hours. Calling hours over midnight reach into the next day. */
function spans(s, d) {
  const from = hour(s.hours_start), to = hour(s.hours_end), over = to <= from, out = [];
  if (over && s.hours_days.includes((d + 6) % 7) && to) out.push([0, to]);
  if (s.hours_days.includes(d)) out.push([from, over ? 24 : to]);
  return out;
}
const Hours = ({ s }) => html`
  <${Part}><${Switch} on=${s.hours_enabled} onChange=${(v) => change({ hours_enabled: v })} label="Call only at certain hours" hint="Outside of them a campaign waits by itself and goes on when they begin." />
    ${!s.hours_enabled && html`<${Note}>Campaigns call at any hour, also at night. In many countries that is against the law.<//>`}<//>
  ${s.hours_enabled && html`<${Part}>
    <div class="week" role="group" aria-label="Days">${DAYS.map((name, d) => { const on = s.hours_days.includes(d), last = on && s.hours_days.length === 1; return html`<button type="button" role="checkbox" aria-checked=${on ? "true" : "false"} aria-disabled=${last ? "true" : null} data-tip=${last ? "At least one day is needed" : null}
        onClick=${() => !last && change({ hours_days: on ? s.hours_days.filter((x) => x !== d) : [...s.hours_days, d].sort() })}><i>${on && html`<${Icon} name="check" />`}</i><span>${name}</span>
        <span class="day">${spans(s, d).map(([a, b]) => html`<b style=${{ left: `${(a / 24) * 100}%`, width: `${((b - a) / 24) * 100}%` }}></b>`)}</span></button>`; })}
      <div class="scale" aria-hidden="true">${["Midnight", "6 AM", "Noon", "6 PM", "Midnight"].map((t) => html`<span>${t}</span>`)}</div></div>
    <div class="row times"><${Field} label="From" type="time" value=${s.hours_start} onInput=${(v) => v && change({ hours_start: v })} /><${Field} label="Until" type="time" value=${s.hours_end} onInput=${(v) => v && change({ hours_end: v })} /></div>
    <p>Calls go out ${saidDays(s.hours_days)}, from ${saidHour(s.hours_start)} to ${saidHour(s.hours_end)}${hour(s.hours_end) <= hour(s.hours_start) ? " the next day" : ""}, by the clock ${s.hours_local ? "where the customer lives" : "of this computer"}.</p><//>
  <${Part}><${Switch} on=${s.hours_local} onChange=${(v) => change({ hours_local: v })} label="Use the customer's own time" hint="The phone number tells where somebody lives. Turned off, the clock of this computer counts for everybody." /><//>`}
  <${Part}><${Amount} label="Calls to one number per day" value=${s.max_per_day} min=${1} max=${10} unit=${s.max_per_day === 1 ? "call in 24 hours" : "calls in 24 hours"} onChange=${(v) => change({ max_per_day: v })} hint="Counted over all campaigns, so nobody is called again and again." /><//>`;

/* ---------- Handing over ---------- */
function Handing({ s }) {
  const phone = use((x) => x.phone), ready = use((x) => x.desks.filter((d) => d.available).length);
  return html`
  <${Part}><${Amount} label="Interested from a score of" value=${s.interest_threshold} min=${1} max=${100} step=${5} unit="of 100" onChange=${(v) => change({ interest_threshold: v })} hint="Every call gets a score for how interested the customer sounds. From here on it lights up on the floor. Lower means more calls to look at, higher means fewer." /><//>
  <${Part}><${Amount} label="Ring the desk for" value=${s.transfer_ring_s} min=${10} max=${120} step=${5} unit="seconds" onChange=${(v) => change({ transfer_ring_s: v })} hint="The customer waits on the line meanwhile. If nobody picks up, the agent comes back and agrees on a time to call again." />
    <p class="quiet-ink">${ready ? `${count(ready, "person is", "people are")} at the desk now.` : "Nobody is at the desk now."}</p><//>
  <${Part}><${Field} label="Phone number when nobody is at the desk" class="narrow" type="tel" value=${s.transfer_phone} onInput=${(v) => change({ transfer_phone: v })} disabled=${!phone.can_transfer} placeholder="None"
    hint=${phone.can_transfer ? "Customers who are ready are then put through to this phone. Leave it empty to agree on a call back instead." : `${phone.provider} can't put calls through to another phone.`} /><//>`;
}

/* ---------- On the call ---------- */
const OnCall = ({ s }) => html`
  <${Part}><${Switch} on=${s.disclose_ai} onChange=${(v) => change({ disclose_ai: v })} label="Agents say that they are an AI" hint="On phone calls, “an AI assistant” is added to the opening line after the agent's name." />
    ${!s.disclose_ai && html`<${Note}>In many places the law says that people must be told when an AI calls them. Check what applies to you.<//>`}<//>
  <${Part}><${Switch} on=${s.record_calls} onChange=${(v) => change({ record_calls: v })} label="Record calls" hint="You can play them back on the Calls page. They stay on this computer." />
    ${s.record_calls && html`<${Note}>Agents don't mention the recording by themselves. Where people must be told, put it in the opening line of each agent.<//>`}<//>
  <${Part}><${Amount} label="Longest call" value=${s.max_call_min} min=${1} max=${60} unit=${s.max_call_min === 1 ? "minute" : "minutes"} onChange=${(v) => change({ max_call_min: v })} hint="After that, the agent says goodbye." /><//>`;

/* ---------- Phone line and other computers ---------- */
async function copy(text) {
  try { await navigator.clipboard.writeText(text); } catch { throw new Error("The browser didn't allow copying. Select the address and copy it by hand."); }
  say("Address copied");
}
function Lines() {
  const phone = use((x) => x.phone), lan = use((x) => x.lan), saved = use((x) => x.settings);
  useEffect(() => {                                           // calling hours begin and end while this is open
    const look = () => api("GET", "/api/state").then((x) => set({ phone: x.phone }), () => {}), timer = setInterval(look, 60000);
    look();
    return () => clearInterval(timer);
  }, [saved]);
  return html`
  <${Part} title="Phone line">${phone.configured ? html`<p class="state"><${Icon} name="check" />Connected through ${phone.provider}. ${phone.open_now ? "Calls can go out now." : "It is outside calling hours now, so campaigns wait."}</p>`
    : html`<p class="state"><${Icon} name="phone" />No phone line is connected yet, so real numbers can't be called.</p><p class="quiet-ink">Practice campaigns and talking to an agent in the browser work without one.</p>
      ${phone.hint && html`<div class="todo"><b>For the person who set up Switchboard</b><p>${phone.hint}</p></div>`}`}<//>
  <${Part} title="Use from other computers" about="Specialists and supervisors open one of these addresses in the same network, and log in with their own username.">
    ${lan?.urls.length ? html`<ul class="urls">${lan.urls.map((u) => html`<li><code>${u}</code><${Key} small icon="copy" onPress=${() => copy(u)}>Copy<//></li>`)}</ul>
      <p class="hint">${lan.urls.length > 1 ? "If one doesn't open, try the other. " : ""}The browser shows a warning the first time, because the address belongs to this computer and not to a public website. Choose Advanced, then continue.</p>`
    : html`<p class="state"><${Icon} name="warn" />This computer isn't in a network, or access from other computers is turned off.</p>`}
    <p><a href=${href("settings", "people")}>Add people who can log in</a></p><//>`;
}

/* ---------- People ---------- */
const ROLE = { admin: "Supervisor", retention: "Specialist" };
function AddPerson({ onClose, onDone }) {
  const [p, setP] = useState({ name: "", username: "", password: "", role: "retention" }), [wrong, setWrong] = useState(""), put = (k) => (v) => { setP({ ...p, [k]: v }); setWrong(""); };
  const add = async () => {
    if (!p.name.trim() || !p.username.trim()) return setWrong("Enter a name and a username.");
    if (p.password.length < 8) return setWrong("The password needs at least 8 characters.");
    try { await api("POST", "/api/users", { ...p, name: p.name.trim(), username: p.username.trim() }); } catch (error) { return setWrong(error.message); }
    say(`${p.name.trim()} can log in now`);
    onDone();
  };
  return html`<${Dialog} title="Add a person" onClose=${onClose} footer=${html`<${Key} onPress=${onClose}>Cancel<//><${Key} kind="main" onPress=${add}>Add person<//>`}>
    <form class="person" onSubmit=${(e) => { e.preventDefault(); add(); }}>
    <${Field} label="Name" value=${p.name} maxlength="40" onInput=${put("name")} hint="Shown at the desk and in the history of their calls." />
    <div class="two"><${Field} label="Username" value=${p.username} maxlength="40" autocapitalize="none" spellcheck="false" onInput=${put("username")} /><${Field} label="Password" value=${p.password} spellcheck="false" onInput=${put("password")} hint="At least 8 characters" /></div>
    <${Choice} label="What they do" value=${p.role} onChange=${put("role")} options=${[["retention", "Specialist"], ["admin", "Supervisor"]]} />
    <p class="quiet-ink">${p.role === "admin" ? "Sees and changes everything, listens in, and can take over any call." : "Picks up calls that are handed over, and sees only the Desk page."}</p>
    ${wrong && html`<p class="wrong" role="alert">${wrong}</p>`}<button type="submit" hidden></button></form><//>`;
}
function People() {
  const [users, setUsers] = useState(null), [problem, setProblem] = useState(""), [adding, setAdding] = useState(false), me = use((x) => x.me);
  const load = () => api("GET", "/api/users").then((u) => { setUsers(u); setProblem(""); }, (e) => setProblem(e.message));
  useEffect(() => { load(); }, []);
  const remove = async (u) => {
    if (!(await ask({ title: `Remove ${u.name}?`, text: `${u.name} is logged out at once and can't log in any more. Past calls stay.`, yes: `Remove ${u.name}`, stop: true }))) return;
    await api("DELETE", `/api/users/${encodeURIComponent(u.id)}`);
    say(`${u.name} was removed`);
    await load();
  };
  const add = html`<${Key} icon="plus" onPress=${() => setAdding(true)}>Add a person<//>`;
  return html`<${Part}>
    ${problem ? html`<div class="empty"><h2>The people could not be loaded</h2><p>${problem}</p><${Key} onPress=${load}>Try again<//></div>` : !users ? html`<div class="empty"><span class="busy"></span><p>Loading the people</p></div>`
    : html`<${Table} label="People" rows=${users} empty=${html`<div class="empty"><h2>Only you so far</h2><p>Specialists pick up the calls that agents hand over, from their own computers. Add the first one.</p>${add}</div>`} columns=${[
      { id: "name", title: "Name", cell: (u) => html`<b>${u.name}</b>${u.id === me.id ? " (you)" : ""}` }, { id: "username", title: "Username" }, { id: "role", title: "Role", cell: (u) => ROLE[u.role] },
      { id: "created", title: "Added", cell: (u) => html`<${Ago} ts=${u.created} />` },
      { id: "remove", title: "", n: true, cell: (u) => u.id !== me.id && html`<${Key} small kind="quiet" icon="trash" onPress=${() => remove(u)} aria-label=${`Remove ${u.name}`}>Remove<//>` }]} />
      ${users.length > 0 && html`<div class="row">${add}</div><p class="hint">Specialists see only the Desk page. Supervisors see everything. If somebody forgets their password, remove them and add them again; their calls stay.</p>`}`}
    <//>${adding && html`<${AddPerson} onClose=${() => setAdding(false)} onDone=${() => { setAdding(false); load(); }} />`}`;
}

/* ---------- This machine ---------- */
const DOES = { brain: "Decides what agents say", voice: "Gives the agents their voices" };
const Meter = ({ part, label }) => html`<span class="meter" role="meter" aria-label=${label} aria-valuenow=${Math.round(part * 100)} aria-valuemin="0" aria-valuemax="100"><i style=${{ width: `${Math.min(100, part * 100)}%` }}></i></span>`;
function Machine() {
  const h = use((x) => x.health);
  if (!h) return html`<${Part}><div class="empty"><span class="busy"></span><p>Asking the machine how it is</p></div><//>`;
  const { gpu, replies: r, lines } = h, gb = (mb) => (mb / 1024).toFixed(1), parts = [["Hearing that the customer is done", r.listen], ["Thinking", r.think], ["Starting to speak", r.speak]];
  return html`
  <${Part} title="What has to run"><dl class="facts">
    ${h.services.map((s) => html`<dt>${s.label}<small>${DOES[s.name]}</small></dt><dd class="state"><${Icon} name=${s.up ? "check" : "warn"} />${s.up ? "Running" : "Starting again"}${s.restarts > 0 ? `, restarted ${count(s.restarts, "time")}` : ""}</dd>`)}
    ${h.recognition && html`<dt>${h.recognition}<small>Speech recognition on the CPU</small></dt><dd>${h.hearing ? "Running" : "Loading"}</dd>`}
    <dt>Voices in use</dt><dd>${h.voice === "clear" ? "The backup voice. It sounds plainer, until the natural voice is back" : "Natural"}</dd>
    ${h.voice_engine === "drama3" && html`<dt>Built with Fish Audio</dt><dd>Backup sentences used this session · ${h.voice_fallbacks}</dd>`}
    <dt>Lines</dt><dd>${num(lines.live + lines.dialing)} of ${num(lines.max)} in use</dd></dl><//>
  <${Part} title="How fast agents answer" about="From the moment a customer stops talking until the agent starts.">${r.n > 0 ? html`
    <p class="fast"><b>${seconds(r.p50)}</b> is typical, and most answers take less than <b>${seconds(r.p95)}</b></p>
    <dl class="facts">${parts.map(([label, ms]) => html`<dt>${label}</dt><dd>${seconds(ms)}</dd>`)}</dl><p class="hint">Measured over the last ${count(r.n, "answer")}.</p>` : html`<p class="quiet-ink">There is nothing to measure until the first call.</p>`}<//>
  <${Part} title="Graphics card">${gpu ? html`<dl class="facts"><dt>Model</dt><dd>${gpu.name}</dd>
      <dt>Memory</dt><dd><${Meter} part=${gpu.used_mb / gpu.total_mb} label="Graphics memory in use" />${gb(gpu.used_mb)} of ${gb(gpu.total_mb)} GB in use${gpu.used_mb > gpu.total_mb * 0.92 ? ". Answers get slower when it is nearly full. Close other programs that use the graphics card" : ""}</dd>
      <dt>Temperature</dt><dd>${gpu.temp_c} °C${gpu.temp_c >= 84 ? ", too hot. Check that air gets to the computer" : ""}</dd></dl>` : html`<p class="quiet-ink">The graphics card doesn't report how it is doing. Calls can still work.</p>`}<//>`;
}

/* ---------- The page ---------- */
const TOPICS = [
  ["company", "Company and rules", Company, (s) => s.company_name.trim() || "No name yet"],
  ["hours", "Calling hours", Hours, (s) => (s.hours_enabled ? `${capital(saidDays(s.hours_days))}, ${saidHour(s.hours_start)} to ${saidHour(s.hours_end)}` : "At any hour")],
  ["handover", "Handing over", Handing, (s) => `From ${s.interest_threshold} of 100, rings for ${s.transfer_ring_s} s`],
  ["calls", "On the call", OnCall, (s) => `${s.disclose_ai ? "Says it is an AI" : "Doesn't say it is an AI"}, ${s.record_calls ? "recorded" : "not recorded"}`],
  ["lines", "Phone line and computers", Lines, (s, x) => (x.phone.configured ? `Connected through ${x.phone.provider}` : "No phone line yet")],
  ["people", "People", People, () => "Who can log in"],
  ["machine", "This machine", Machine, (s, x) => (!x.ready ? "Getting ready" : x.health?.services.some((v) => !v.up) ? "Something is starting again" : "All is well")],
];
const OWNER = { company_name: "company", rules: "company", country: "company", hours_enabled: "hours", hours_start: "hours", hours_end: "hours", hours_days: "hours", hours_local: "hours", max_per_day: "hours", interest_threshold: "handover", transfer_ring_s: "handover", transfer_phone: "handover", record_calls: "calls", disclose_ai: "calls", max_call_min: "calls" };

export default function Settings({ id }) {
  const saved = use((x) => x.settings), edits = use((x) => x.settingsDraft), state = use((x) => ({ phone: x.phone, health: x.health, ready: x.ready })), [wrong, setWrong] = useState("");
  const s = { ...saved, ...edits }, [here, title, Topic] = TOPICS.find(([t]) => t === id) || TOPICS[0], touched = new Set(Object.keys(edits).map((k) => OWNER[k]));
  useEffect(() => setWrong(""), [edits]);
  useEffect(() => { scrollTo(0, 0); }, [here]);
  const save = async () => {
    const sent = S.settingsDraft;
    try {
      const now = await api("PUT", "/api/settings", sent);
      set({ settings: now, company: now.company_name, settingsDraft: Object.fromEntries(Object.entries(S.settingsDraft).filter(([k, v]) => !same(v, sent[k]))) });      // the rest was typed meanwhile
      say("Settings saved");
    } catch (error) { setWrong(error.message); }
  };
  const elsewhere = TOPICS.filter(([t]) => touched.has(t) && t !== here).map(([, words]) => words);
  return html`<main class="page settings"><header><h1>Settings</h1></header><div class="both">
    <nav class="topics" aria-label="Settings">${TOPICS.map(([t, words, , now]) => html`<a key=${t} href=${href("settings", t)} aria-current=${t === here ? "page" : null}><b>${words}</b><span>${touched.has(t) ? "Changes not saved" : now(saved, state)}</span></a>`)}</nav>
    <div class="sheet"><h2>${title}</h2><${Topic} key=${here} s=${s} />
      ${touched.size > 0 && html`<div class="savebar" role="region" aria-label="Save"><span role="status" class=${wrong ? "wrong" : ""}>${wrong || (elsewhere.length ? `Not saved yet, also in ${list(elsewhere)}` : "Your changes aren't saved yet")}</span>
        <${Key} kind="quiet" onPress=${() => set({ settingsDraft: {} })}>Undo changes<//><${Key} kind="main" onPress=${save}>Save settings<//></div>`}</div></div></main>`;
}
