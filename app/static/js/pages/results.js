// Results: what the days brought. Every panel answers one question with a sentence first and a chart (or the same numbers as a table) below it.
// Differences are only called better or worse when they are too big to be chance; see `clear`.
import { html, useState, useEffect, useRef, use, api, go, on, oops, href, Key, Field, Choice, Table, Empty, num, count, list, seconds, OUTCOME, capital } from "../parts.js";

const SPANS = [["7", "7 days"], ["30", "30 days"], ["90", "90 days"]];
const LONGER = { 7: 30, 30: 90 };                             // also asked for, to know the same number of days before
const MEASURES = [                                            // id, name, one, many, what it means
  ["dialed", "Calls made", "call", "calls", "Every number that was dialed"],
  ["talked", "People talked to", "conversation", "conversations", "A person picked up and spoke, so no voicemail and no silence"],
  ["interested", "Interested", "interested person", "interested people", "People who showed clear interest during the call"],
  ["transferred", "Handed over", "handover", "handovers", "Calls that one of your specialists took over"],
  ["won", "Won", "sale won", "sales won", "Calls a specialist marked as won"],
];
const STEPS = [["dialed", "Called"], ["answered", "Picked up"], ["talked", "Talked with us"], ["interested", "Interested"], ["transferred", "Handed over"], ["won", "Won"]];
const NOBODY = ["no_answer", "busy", "voicemail", "no_response", "failed", "canceled"];      // calls in which nobody spoke
const WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const FEW = 5;                                                // an hour with fewer calls than this says nothing

/* ---------- Numbers in words ---------- */
const sum = (rows, k) => rows.reduce((n, r) => n + (r[k] || 0), 0);
const share = (a, b) => (b ? a / b : 0);
/** "35 of every 100", or "3 of 8" while there are too few to speak of a hundred. */
const of100 = (a, b) => { const p = 100 * share(a, b); return b < 20 ? `${num(a)} of ${num(b)}` : `${a && p < 0.5 ? "fewer than 1" : num(p)} of every 100`; };
/** How sure a difference between a of n and b of m is, in standard errors. */
const gap = (a, n, b, m) => { const p = share(a + b, n + m), e = Math.sqrt(p * (1 - p) * (1 / n + 1 / m)); return n && m && e ? (a / n - b / m) / e : 0; };
const clear = (z, bar = 1.64) => Math.abs(z) >= bar;
const middle = (values) => [...values].sort((a, b) => a - b)[values.length >> 1];
const dateOf = (text) => { const [y, m, d] = text.split("-"); return new Date(y, m - 1, d); };
const short = (text) => dateOf(text).toLocaleDateString("en-US", { month: "short", day: "numeric" });
const full = (text) => dateOf(text).toLocaleDateString("en-US", { weekday: "long", month: "short", day: "numeric" });
const hourName = (h) => `${h % 12 || 12} ${h % 24 < 12 ? "AM" : "PM"}`;
/** Round steps for an axis from 0: [0, 50, 100, 150] */
function ticks(max, least = 1) {
  const raw = Math.max(least, max / 3), ten = 10 ** Math.floor(Math.log10(raw)), step = Math.max(least, [1, 2, 5, 10].find((s) => s * ten >= raw) * ten);
  return Array.from({ length: Math.max(1, Math.ceil(max / step)) + 1 }, (_, i) => i * step);
}

/* ---------- What the charts share ---------- */
/** Marks inside carry data-v (the value) and data-l (what it is). Shows them under the pointer, or with the arrow keys. `across`: marks in a row. */
function Marks({ label, across = 0, class: cls = "", children }) {
  const box = useRef(), tip = useRef(), at = useRef(null);
  const show = (el) => {
    if (el === at.current) return;
    at.current?.classList.remove("on");
    at.current = el;
    tip.current.classList.toggle("on", !!el);
    if (!el) return;
    el.classList.add("on");
    tip.current.firstChild.textContent = el.dataset.v;
    tip.current.lastChild.textContent = el.dataset.l;
    const r = (el.querySelector("[data-at]") || el).getBoundingClientRect(), w = tip.current.offsetWidth, h = tip.current.offsetHeight;
    tip.current.style.transform = `translate(${Math.round(Math.max(8, Math.min(innerWidth - w - 8, r.left + r.width / 2 - w / 2)))}px, ${Math.round(r.top - h - 9 > 52 ? r.top - h - 9 : r.bottom + 9)}px)`;
  };
  const keys = (e) => {
    if (e.key === "Escape") return show(null);
    const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: across || 1, ArrowUp: -(across || 1) }[e.key];
    if (!step) return;
    e.preventDefault();
    const all = [...box.current.querySelectorAll("[data-v]")], i = all.indexOf(at.current), next = i < 0 ? 0 : i + step;
    if (all[next]) show(all[next]);
  };
  useEffect(() => { const off = () => show(null); addEventListener("scroll", off, true); return () => removeEventListener("scroll", off, true); }, []);
  return html`<div class=${"marks " + cls} ref=${box} tabindex="0" role="group" aria-label=${label + ". Use the arrow keys to read the values."}
    onPointerMove=${(e) => show(e.target.closest("[data-v]"))} onPointerDown=${(e) => show(e.target.closest("[data-v]"))} onPointerLeave=${() => show(null)} onKeyDown=${keys} onBlur=${() => show(null)}>
    ${children}<div class="marktip" ref=${tip} role="status"><b></b><span></span></div></div>`;
}

/** A question, its answer, and the chart. `table`: the same numbers as {columns, rows}. */
function Panel({ title, says, table, class: cls = "", children }) {
  const [asTable, setAsTable] = useState(false);
  return html`<section class=${"plate panel " + cls} aria-label=${title}>
    <header><h2>${title}</h2>${table && html`<${Key} small kind="quiet" onPress=${() => setAsTable(!asTable)}>${asTable ? "Show the chart" : "Show the numbers"}<//>`}</header>
    ${says && html`<p class="says">${says}</p>`}
    ${asTable ? html`<div class="numbers"><${Table} label=${title} ...${table} /></div>` : children}</section>`;
}
const Lines = ({ at, words = num }) => { const top = at.at(-1); return at.map((v) => html`<i class="line" style=${{ bottom: `${(100 * v) / top}%` }}><span>${words(v)}</span></i>`); };

/* ---------- Are we doing better ---------- */
/** The days the headline compares: this period and the one before it. Without enough before it, the two halves of this period since the first call. */
function twoSpans(days, now, longer) {
  const before = longer?.days.slice(-2 * days, -days) || [];
  if (sum(before, "talked") >= 20) return { n: days, late: now.days, early: before };
  const n = Math.floor((days - Math.max(0, now.days.findIndex((d) => d.dialed))) / 2);
  return { n, late: now.days.slice(days - n), early: now.days.slice(days - 2 * n, days - n), half: true };
}
function Headline({ days, now, longer }) {
  const { n, late, early, half } = twoSpans(days, now, longer), [t, i, t0, i0] = [sum(late, "talked"), sum(late, "interested"), sum(early, "talked"), sum(early, "interested")];
  const part = half ? `In the last ${n} days, ` : "", rate = html`<b>${of100(i, t)}</b> people we talked to were interested`, f = now.funnel;
  if (!f.talked) return html`<p class="headline">Nobody has talked with an agent in the last ${days} days.</p>`;
  if (t < 20 || t0 < 20) return html`<p class="headline"><b>${of100(f.interested, f.talked)}</b> people we talked to were interested.<small>There are too few conversations yet to say whether things are getting better.</small></p>`;
  const z = gap(i, t, i0, t0), was = html`<b>${num(100 * share(i0, t0))}</b> in the ${n} days before`, same = num(100 * share(i, t)) === num(100 * share(i0, t0));
  return html`<p class="headline">${clear(z) ? html`${z > 0 ? "We are doing better." : "We are doing less well."} ${part}${rate}, ${z > 0 ? "up" : "down"} from ${was}.`
    : html`We are doing about as well as before. ${part}${rate}, ${same ? `the same as in the ${n} days before` : html`against ${was}`}.`}
    ${!same && html`<small>${clear(z) ? "The difference is too big to be just chance." : "A difference this small can be chance."}</small>`}</p>`;
}
/** The line under a total: how it compares with the days before, or its share of all calls when there is nothing to compare with. */
function change(measure, days, now, longer) {
  const { early, half } = twoSpans(days, now, longer), is = now.funnel[measure], calling = now.days.filter((d) => d.dialed).length;
  if (half) return measure === "dialed" ? `on ${count(calling, "day")}` : `${of100(is, now.funnel.dialed).replace("every ", "")} calls`;
  const was = sum(early, measure), p = Math.round(100 * (is / was - 1));
  return was < 20 ? `${num(was)} in the ${days} days before` : p === 0 ? "The same as before" : `${num(Math.abs(p))}% ${p > 0 ? "more" : "fewer"} than before`;
}
/** Days, or weeks of seven days when there are many. */
function columnsOf(days) {
  if (days.length <= 30) return days.map((d) => ({ ...d, name: full(d.day), tick: days.length <= 7 ? dateOf(d.day).toLocaleDateString("en-US", { weekday: "short" }) : short(d.day) }));
  const weeks = [];
  for (let end = days.length; end > 0; end -= 7) {
    const part = days.slice(Math.max(0, end - 7), end);
    weeks.unshift({ name: `${short(part[0].day)} to ${short(part.at(-1).day)}`, tick: short(part[0].day), ...Object.fromEntries(MEASURES.map(([k]) => [k, sum(part, k)])) });
  }
  return weeks;
}
function Better({ days, now, longer }) {
  const [measure, setMeasure] = useState("talked"), [asTable, setAsTable] = useState(false);
  const [, title, one, many] = MEASURES.find(([k]) => k === measure), cols = columnsOf(now.days), weekly = cols.length < now.days.length;
  const best = cols.reduce((a, b) => (b[measure] > a[measure] ? b : a)), at = ticks(best[measure]), top = at.at(-1), every = Math.ceil(cols.length / 10), used = cols.filter((c) => c.dialed), usual = Math.round(sum(cols, measure) / used.length);
  const says = best[measure] ? `${usual ? count(usual, one, many) : "Less than one " + one} ${weekly ? "in a usual week" : "on a usual calling day"}. The best ${weekly ? "week was" : "day was"} ${best.name}, with ${num(best[measure])}.` : `No ${many} in this time.`;
  return html`<section class="plate panel better" aria-label="Day by day">
    <div class="tiles" role="group" aria-label="What the chart shows">${MEASURES.map(([k, name, , , means]) => html`<button type="button" aria-pressed=${k === measure ? "true" : "false"} data-tip=${means} onClick=${() => setMeasure(k)}>
      <span>${name}</span><b>${num(now.funnel[k])}</b><small>${change(k, days, now, longer)}</small></button>`)}</div>
    <header><h2>${title}, ${weekly ? "week by week" : "day by day"}</h2><${Key} small kind="quiet" onPress=${() => setAsTable(!asTable)}>${asTable ? "Show the chart" : "Show the numbers"}<//></header>
    <p class="says">${says}</p>
    ${asTable ? html`<div class="numbers"><${Table} label="Day by day" keyOf=${(r) => r.name} rows=${[...cols].reverse()} columns=${[{ id: "name", title: weekly ? "Week" : "Day" }, ...MEASURES.map(([id, t]) => ({ id, title: t, n: true, cell: (r) => num(r[id]) }))]} /></div>`
    : html`<${Marks} label=${title} class="plot columns"><${Lines} at=${at} />
      ${cols.map((c, i) => html`<div class="col" data-v=${count(c[measure], one, many)} data-l=${c.name + (i === cols.length - 1 ? ", so far" : "")}>
        <div class="bar" data-at style=${{ height: `${(100 * c[measure]) / top}%` }}>${c === best && best[measure] > 0 && html`<span>${num(best[measure])}</span>`}</div>
        ${(cols.length - 1 - i) % every === 0 && html`<em>${c.tick}</em>`}</div>`)}<//>`}</section>`;
}

/* ---------- When to call ---------- */
function bestTimes(hours) {
  const all = sum(hours, "dialed"), up = sum(hours, "answered"), usual = `${of100(up, all)} calls`;
  if (all < 50) return "There are too few calls yet to say when people pick up. After about 50 calls this fills in.";
  const against = (rows) => { const n = sum(rows, "dialed"), a = sum(rows, "answered"); return { n, a, z: n >= 30 && n < all ? gap(a, n, up - a, all - n) : 0 }; };
  const top = (options) => options.reduce((a, b) => (b.z > a.z ? b : a));
  const from = Math.min(...hours.map((h) => h.hour)), to = Math.max(...hours.map((h) => h.hour));
  const time = top(Array.from({ length: Math.max(1, to - from) }, (_, i) => ({ h: from + i, ...against(hours.filter((x) => x.hour === from + i || x.hour === from + i + 1)) })));
  const day = top(WEEK.map((name, i) => ({ name, ...against(hours.filter((x) => x.weekday === i)) })));
  const said = [clear(time.z, 2) && `between ${hourName(time.h)} and ${hourName(time.h + 2)} (${of100(time.a, time.n)} calls)`, clear(day.z, 2) && `on ${day.name}s (${of100(day.a, day.n)})`].filter(Boolean);
  return said.length ? `People pick up most ${list(said)}. Over the whole week it is ${usual}.` : `No time stands out: people pick up ${usual}, much the same all week.`;
}
function When({ hours }) {
  const from = Math.min(...hours.map((h) => h.hour)), to = Math.max(...hours.map((h) => h.hour)), span = Array.from({ length: to - from + 1 }, (_, i) => from + i);
  const rows = WEEK.map((name, d) => ({ name, d })).filter(({ d }) => hours.some((h) => h.weekday === d)), find = Object.fromEntries(hours.map((h) => [h.weekday + "-" + h.hour, h]));
  const rates = hours.filter((h) => h.dialed >= FEW).map((h) => 100 * share(h.answered, h.dialed)).sort((a, b) => a - b);
  const cuts = [];                                            // three limits, in fives, so that each shade holds about a quarter of the hours
  for (const q of [0.25, 0.5, 0.75]) cuts.push(Math.max((cuts.at(-1) ?? 0) + 5, 5 * Math.round((rates[Math.floor(q * rates.length)] || 0) / 5)));
  const shade = (h) => (!h || h.dialed < FEW ? "few" : "s" + cuts.filter((c) => 100 * share(h.answered, h.dialed) >= c).length);
  const total = (rows) => { const n = sum(rows, "dialed"); return n < FEW ? "" : Math.round(100 * share(sum(rows, "answered"), n)); };
  const tick = (h, i) => (i === 0 || h === 12 ? hourName(h) : h % 12 || 12);
  return html`<${Panel} title="When should we call?" says=${bestTimes(hours)} class="when" table=${{ keyOf: (r) => r.weekday + "-" + r.hour, rows: hours,
    columns: [{ id: "weekday", title: "Day", cell: (r) => WEEK[r.weekday] }, { id: "hour", title: "Hour", cell: (r) => `${hourName(r.hour)} to ${hourName(r.hour + 1)}` }, { id: "dialed", title: "Calls", n: true, cell: (r) => num(r.dialed) },
      { id: "answered", title: "Picked up", n: true, cell: (r) => num(r.answered) }, { id: "rate", title: "Of 100 calls", n: true, cell: (r) => num(100 * share(r.answered, r.dialed)) }] }}>
    <${Marks} label="How many people pick up, by weekday and hour" across=${span.length} class="heat"><div class="grid" style=${{ gridTemplateColumns: `max-content repeat(${span.length}, minmax(0, 1fr)) max-content` }}>
      <span></span>${span.map((h, i) => html`<span class="hour">${tick(h, i)}</span>`)}<span class="sum">All day</span>
      ${rows.map(({ name, d }) => html`<span class="day">${name}</span>${span.map((h) => { const c = find[d + "-" + h]; return html`<i class=${"cell " + shade(c)} data-v=${c ? `${of100(c.answered, c.dialed)} calls picked up` : "No calls"}
        data-l=${`${name}, ${hourName(h)} to ${hourName(h + 1)}${c ? `, ${count(c.dialed, "call")}` : ""}`}></i>`; })}<span class="sum">${total(hours.filter((h) => h.weekday === d))}</span>`)}
      <span class="day total">All days</span>${span.map((h) => html`<span class="hour total">${total(hours.filter((x) => x.hour === h))}</span>`)}<span class="sum total">${total(hours)}</span></div><//>
    <div class="scale"><span>Of 100 calls, picked up</span>${[`under ${cuts[0]}`, `${cuts[0]} to ${cuts[1] - 1}`, `${cuts[1]} to ${cuts[2] - 1}`, `${cuts[2]} or more`].map((w, i) => html`<span><i class=${"cell s" + i}></i>${w}</span>`)}<span><i class="cell few"></i>too few calls to say</span></div>
    <p class="aside">Hours are by the clock of this computer, not the customer's.</p><//>`;
}

/* ---------- Where we lose people ---------- */
function Funnel({ funnel: f }) {
  const rows = STEPS.map(([k, name], i) => ({ id: k, name, n: f[k], before: i ? f[STEPS[i - 1][0]] : null, prior: i ? STEPS[i - 1][1].toLowerCase() : "" }));
  const says = !f.answered ? "Nobody has picked up yet." : `${of100(f.dialed - f.answered, f.dialed)} calls are not picked up. ${f.talked ? `Once we talk, ${of100(Math.max(0, f.talked - f.interested), f.talked)} people show no clear interest.` : "Nobody has talked with an agent yet."}`;
  const on = (r) => (r.before == null || !r.before || r.n > r.before ? "" : r.before < 20 ? `${num(r.n)} of ${num(r.before)}` : `${num(100 * share(r.n, r.before))} of 100`);
  return html`<${Panel} title="Where do we lose people?" says=${says} class="funnel" table=${{ rows, columns: [{ id: "name", title: "Step" }, { id: "n", title: "People", n: true, cell: (r) => num(r.n) }, { id: "on", title: "Of the step before", n: true, cell: on },
    { id: "all", title: "Of 100 calls", n: true, cell: (r) => (100 * share(r.n, f.dialed)).toFixed(1) }] }}>
    <${Marks} label="How far the calls get" class="bars"><div class="head"><span></span><span></span><span>Of the step before</span></div>
      ${rows.map((r) => html`<div class="rowbar" data-v=${num(r.n)} data-l=${r.before == null ? "calls made" : `${r.name.toLowerCase()}, ${of100(r.n, f.dialed)} calls made`}><span class="name">${r.name}</span>
        <span class="track"><i class="fill" data-at style=${{ width: `${100 * share(r.n, f.dialed)}%` }}></i><b>${num(r.n)}</b></span><span class="next">${on(r)}</span></div>`)}<//><//>`;
}

/* ---------- Which agent does well ---------- */
function Agents({ agents, picked }) {
  const [sort, setSort] = useState("-rate"), rows = agents.map((a) => ({ ...a, name: a.name || "A deleted agent", rate: share(a.interested, a.talked) })), key = sort.replace("-", ""), dir = sort[0] === "-" ? -1 : 1;
  rows.sort((a, b) => dir * (key === "name" ? a.name.localeCompare(b.name) : (a[key] ?? 0) - (b[key] ?? 0)));
  const known = rows.filter((r) => r.talked >= 20).sort((a, b) => b.rate - a.rate), [best, ...rest] = known, top = Math.max(0.01, ...rows.map((r) => r.rate));
  const [i, t] = [sum(rest, "interested"), sum(rest, "talked")], other = rest.length === 1 ? rest[0].name : "the others";
  const says = picked ? `${rows[0]?.name || "This agent"} interests ${of100(sum(rows, "interested"), sum(rows, "talked"))} people. Choose all agents above to compare.`
    : rows.length < 2 ? "Only one agent has made calls in this time, so there is nobody to compare with." : known.length < 2 ? "There are too few conversations to compare the agents. It takes at least 20 for each."
    : clear(gap(best.interested, best.talked, i, t)) ? `${best.name} interests the most people: ${of100(best.interested, best.talked)}, against ${num(100 * share(i, t))} for ${other}.`
    : `No agent is clearly ahead. ${best.name} interests ${of100(best.interested, best.talked)} people and ${other} ${num(100 * share(i, t))}, which can be chance.`;
  const n = (id, title, cell = (r) => num(r[id])) => ({ id, title, n: true, sort: true, cell });
  return html`<${Panel} title="Which agent does well?" says=${says} class="agents">${rows.length > 0 && html`<${Table} label="Agents compared" sort=${sort} onSort=${setSort} onOpen=${(r) => go("agents", r.id)} rows=${rows} columns=${[
    { id: "name", title: "Agent", sort: true, cell: (r) => html`<b class="cut who">${r.name}</b>` },
    { id: "rate", title: "Interested, of 100 people talked to", sort: true, width: "32%", cell: (r) => html`<span class="track"><i class="fill" style=${{ width: `${(100 * r.rate) / top}%` }}></i><b>${r.talked < 20 ? `${r.interested} of ${r.talked}` : num(100 * r.rate)}</b></span>` },
    n("calls", "Calls"), n("talked", "People talked to"), n("transferred", "Handed over"), n("won", "Won"), n("talk_min", "Time talking", (r) => (r.talk_min < 60 ? `${r.talk_min} min` : `${Math.floor(r.talk_min / 60)} h ${r.talk_min % 60} min`)),
    n("reply_p50", "Answers after", (r) => (r.reply_p50 ? seconds(r.reply_p50) : ""))]} />`}<//>`;
}

/* ---------- How calls end ---------- */
function Outcomes({ outcomes, q }) {
  const rows = Object.entries(outcomes).filter(([, n]) => n).sort((a, b) => b[1] - a[1]).map(([id, n]) => ({ id, n, name: OUTCOME[id] || capital(id.replaceAll("_", " ")) })), all = sum(rows, "n"), talks = rows.filter((r) => !NOBODY.includes(r.id));
  const says = !rows.length ? "No call has ended yet." : `The most common end is “${rows[0].name}”, ${of100(rows[0].n, all)} calls.${talks.length && talks[0] !== rows[0] ? ` When somebody does talk with us, it is “${talks[0].name}”, ${of100(talks[0].n, sum(talks, "n"))}.` : ""}`;
  return html`<${Panel} title="How do calls end?" says=${says} class="outcomes" table=${rows.length ? { rows, columns: [{ id: "name", title: "How it ended" }, { id: "n", title: "Calls", n: true, cell: (r) => num(r.n) }, { id: "p", title: "Of 100 calls", n: true, cell: (r) => (100 * share(r.n, all)).toFixed(1) }] } : null}>
    <${Marks} label="How calls end" class="bars">${rows.map((r) => html`<a class="rowbar" href=${href("calls", "", { view: r.id, agent: q.agent, campaign: q.campaign })} data-v=${count(r.n, "call")} data-l=${`${r.name}, ${of100(r.n, all)}. Click to see them.`}>
      <span class="name">${r.name}</span><span class="track"><i class="fill" data-at style=${{ width: `${(100 * r.n) / rows[0].n}%` }}></i><b>${num(r.n)}</b></span></a>`)}<//><//>`;
}

/* ---------- How fast the agents answer ---------- */
function Replies({ days }) {
  const known = days.map((d, i) => ({ ...d, x: (100 * (i + 0.5)) / days.length })).filter((d) => d.reply_p50 != null), last = known.at(-1);
  if (!last) return html`<${Panel} title="How fast do the agents answer?" says="There are no answers to measure in this time." />`;
  const usual = middle(known.map((d) => d.reply_p50)), most = middle(known.map((d) => d.reply_p95)), at = ticks(Math.max(1000, ...known.map((d) => d.reply_p95)), 250), top = at.at(-1);
  const y = (ms) => 100 - (100 * ms) / top, path = (k) => known.map((d) => `${d.x},${y(d[k])}`).join(" "), every = Math.ceil(days.length / 6);
  const ends = [y(last.reply_p95), y(last.reply_p50)], push = Math.max(0, 13 - (ends[1] - ends[0])) / 2;      // the two names never sit on each other
  return html`<${Panel} title="How fast do the agents answer?" says=${`On a usual day half of the answers start within ${seconds(usual)}, and nearly all within ${seconds(most)}. ${most <= 1000 ? "Up to about a second feels natural." : "Over a second starts to feel slow."}`} class="replies-panel"
    table=${{ keyOf: (r) => r.day, rows: [...known].reverse(), columns: [{ id: "day", title: "Day", cell: (r) => full(r.day) }, { id: "a", title: "Half within", n: true, cell: (r) => seconds(r.reply_p50) }, { id: "b", title: "Nearly all within", n: true, cell: (r) => seconds(r.reply_p95) }] }}>
    <${Marks} label="Time until an agent answers, by day" class="plot lines"><${Lines} at=${at} words=${(ms) => (ms ? ms / 1000 + " s" : "0")} />
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><polyline class="most" points=${path("reply_p95")} /><polyline class="usual" points=${path("reply_p50")} /></svg>
      <div class="hits">${days.map((d, i) => html`<div class="hit" ...${d.reply_p50 == null ? {} : { "data-v": seconds(d.reply_p50), "data-l": `for half of the answers, nearly all within ${seconds(d.reply_p95)}. ${full(d.day)}` }}>
        ${d.reply_p50 != null && html`<u class="dot most" data-at style=${{ top: `${y(d.reply_p95)}%` }}></u><u class=${"dot usual" + (d.day === last.day ? " last" : "")} style=${{ top: `${y(d.reply_p50)}%` }}></u>`}
        ${(days.length - 1 - i) % every === 0 && html`<em>${days.length <= 7 ? dateOf(d.day).toLocaleDateString("en-US", { weekday: "short" }) : short(d.day)}</em>`}</div>`)}</div>
      <span class="end" style=${{ top: `${ends[0] - push}%` }}><i class="most"></i>Nearly all</span><span class="end" style=${{ top: `${ends[1] + push}%` }}><i class="usual"></i>Half</span><//><//>`;
}

/* ---------- The page ---------- */
export default function Results({ q }) {
  const agents = use((s) => s.agents), [campaigns, setCampaigns] = useState([]), [got, setGot] = useState(null), [wrong, setWrong] = useState(""), [busy, setBusy] = useState(true);
  const days = LONGER[q.days] || q.days === "90" ? +q.days : 30, practice = q.practice === "1", asked = useRef(0), stale = useRef(false);
  const filter = { days: String(days), agent: q.agent || "", campaign: q.campaign || "", practice: practice ? "1" : "" };
  const turn = (to) => go("results", "", { ...filter, ...to }, { replace: true });
  const load = async (quiet) => {
    const mine = ++asked.current, ask = (n) => api("GET", "/api/stats?" + new URLSearchParams({ days: n, agent: filter.agent, campaign: filter.campaign, practice: practice ? 1 : 0 }));
    stale.current = false;
    if (!quiet) setBusy(true);
    try {
      const [now, longer] = await Promise.all([ask(days), LONGER[days] && ask(LONGER[days])]);
      if (mine === asked.current) { setGot({ days, now, longer, q: filter }); setWrong(""); }
    } catch (error) { if (mine === asked.current && !quiet) { setWrong(error.message); if (got) oops(error); } }
    if (mine === asked.current) setBusy(false);
  };
  const latest = useRef();
  latest.current = load;
  useEffect(() => { load(); }, [days, filter.agent, filter.campaign, practice]);
  useEffect(() => {                                           // new results come in at most once a minute, and only while somebody looks
    api("GET", "/api/campaigns").then(setCampaigns).catch(oops);
    const off = [on("call_summary", () => { stale.current = true; }), on("dial_ended", () => { stale.current = true; }), on("loaded", () => latest.current(true))];
    const timer = setInterval(() => { if (stale.current && !document.hidden) latest.current(true); }, 60000);
    return () => { asked.current++; clearInterval(timer); off.forEach((f) => f()); };
  }, []);
  const line = practice ? "practice" : "phone", some = campaigns.filter((c) => c.line === line), narrowed = filter.agent || filter.campaign, d = got?.now;
  return html`<main class="page results"><header><h1>Results</h1><div class="filters">
      <${Choice} label="How far back" hideLabel value=${String(days)} options=${SPANS} onChange=${(v) => turn({ days: v })} />
      <${Field} type="select" aria-label="Agent" value=${filter.agent} onInput=${(v) => turn({ agent: v })} options=${[["", "All agents"], ...agents.map((a) => [a.id, a.name])]} />
      <${Field} type="select" aria-label="Campaign" value=${filter.campaign} onInput=${(v) => turn({ campaign: v })} options=${[["", "All campaigns"], ...some.map((c) => [c.id, c.name])]} />
      <${Choice} label="Which calls" hideLabel value=${practice} options=${[[false, "Customers"], [true, "Practice", "Calls with practice customers are counted apart"]]} onChange=${(v) => turn({ practice: v ? "1" : "", campaign: "" })} /></div></header>
    ${!got ? (wrong ? html`<${Empty} title="The results could not be loaded"><p>${wrong}</p><${Key} kind="main" onPress=${() => load()}>Try again<//><//>` : html`<div class="empty" role="status"><span class="busy"></span><p>Adding up the calls</p></div>`)
    : html`<div class=${"shown" + (busy ? " old" : "")} aria-busy=${busy ? "true" : null}>${!d.funnel.dialed ? html`<${Empty} title=${`No ${got.q.practice ? "practice calls" : "calls to customers"} in the last ${got.days} days`}>
        <p>${narrowed ? "Nothing matches the agent and campaign you chose." : got.days < 90 ? "Look further back, or start a campaign and the results appear here by themselves." : "Start a campaign and the results appear here by themselves."}</p>
        <div class="row">${narrowed ? html`<${Key} kind="main" onPress=${() => turn({ agent: "", campaign: "" })}>Show all agents and campaigns<//>` : html`${got.days < 90 && html`<${Key} onPress=${() => turn({ days: "90" })}>Show 90 days<//>`}<${Key} kind="main" onPress=${() => go("campaigns")}>Go to campaigns<//>`}</div><//>`
      : html`<${Headline} days=${got.days} now=${d} longer=${got.longer} /><${Better} days=${got.days} now=${d} longer=${got.longer} />
        <div class="pair"><${When} hours=${d.hours} /><${Funnel} funnel=${d.funnel} /></div>
        <${Agents} agents=${d.agents} picked=${!!got.q.agent} />
        <div class="pair"><${Replies} days=${d.days} /><${Outcomes} outcomes=${d.outcomes} q=${got.q} /></div>`}</div>`}</main>`;
}
