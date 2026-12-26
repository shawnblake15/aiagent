// Calls: everything that was said, to look through and to listen to again.
//   #/calls?q=&view=&agent=&campaign=&page=      the history, with views and a search over names, numbers, summaries and what was said
//   #/calls/<id>?…                               one call as a tape: both voices, what happened when, the words following the sound.
//                                                It keeps the filters in its address, so the way back leads to the same list
// The tape is drawn once. While it plays, only the needle, the clock and (when somebody else talks) the chosen line change.
import { html, S, set, use, on, say, api, go, href, ask, useState, useEffect, useLayoutEffect, useRef, useMemo, Icon, Key, Field, Choice, Table, Pager, Ago, Score, Empty,
  first, mmss, seconds, when, capital, result, moment, OUTCOME, DISPOSITION } from "../parts.js";

export default ({ id, q }) => (id ? html`<${Call} key=${id} id=${id} q=${q} />` : html`<${History} q=${q} />`);

/* ---------- The history ---------- */
const SIZE = 40;
const VIEWS = [["", "All calls"], ["interesting", "Interesting"], ["transferred", "Handed over"], ["missed", "Missed handovers", "They wanted a person, and nobody picked up"], ["callback", "Wants a call back"]];
const REST = ["interested", "not_interested", "do_not_call", "voicemail", "no_answer", "busy", "wrong_number", "no_response", "failed", "canceled", "other"];
let before = { key: null, data: null };                      // the last list, so that coming back to it takes no time

function History({ q }) {
  const page = Math.max(1, +q.page || 1), key = new URLSearchParams({ q: q.q || "", view: q.view || "", agent: q.agent || "", campaign: q.campaign || "", page, size: SIZE }).toString();
  const [data, setData] = useState(before.key === key ? before.data : null), [wrong, setWrong] = useState(""), [busy, setBusy] = useState(false), [fresh, setFresh] = useState(0), [round, again] = useState(0);
  const [words, setWords] = useState(q.q || ""), [campaigns, setCampaigns] = useState([]), agents = use((s) => s.agents), typing = useRef(), top = useRef();
  useEffect(() => { api("GET", "/api/campaigns").then(setCampaigns, () => {}); return () => clearTimeout(typing.current); }, []);
  useEffect(() => { if ((q.q || "") !== words.trim()) setWords(q.q || ""); }, [q.q]);
  useEffect(() => {
    let mine = true;
    setBusy(true);
    api("GET", "/api/calls?" + key).then((d) => { if (mine) { before = { key, data: d }; setData(d); setWrong(""); setFresh(0); } }, (e) => mine && setWrong(e.message)).finally(() => mine && setBusy(false));
    return () => { mine = false; };
  }, [key, round]);
  useEffect(() => {                                          // new calls wait behind a key: rows must not move under the pointer
    const more = () => setFresh((n) => n + 1);
    const offs = [on("call_ended", more), on("dial_ended", more), on("loaded", () => again((n) => n + 1)),
      on("call_summary", ({ call_id, call }) => setData((d) => d && d.rows.some((r) => r.id === call_id) ? { ...d, rows: d.rows.map((r) => (r.id === call_id ? call : r)) } : d))];
    return () => offs.forEach((off) => off());
  }, []);
  const turn = (change, how) => go("calls", "", { ...q, page: "", ...change }, how);
  const type = (text) => { setWords(text); clearTimeout(typing.current); typing.current = setTimeout(() => turn({ q: text.trim() }, { replace: true }), 220); };
  const clear = () => { setWords(""); clearTimeout(typing.current); go("calls", "", {}); };
  const filtered = q.q || q.view || q.agent || q.campaign;
  const columns = [
    { id: "who", title: "Who", width: "19%", cell: (c) => html`<a class="who" href=${href("calls", c.id, q)}><b class="cut">${c.lead_name || "Unknown caller"}</b><small>${c.phone_text || c.phone || "In the browser"}</small></a>` },
    { id: "what", title: "What came out", cell: (c) => html`<div class="what"><span class="cut">${c.hot ? html`<b>${result(c)}</b>` : result(c)}</span>${(c.disposition_note || c.summary) && html`<small class="cut" data-tip=${c.disposition_note || c.summary}>${c.disposition_note || c.summary}</small>`}</div>` },
    { id: "score", title: "Interest", n: true, width: "78px", cell: (c) => html`<${Score} value=${c.score} />` },
    { id: "duration", title: "Length", n: true, width: "78px", cell: (c) => (c.duration ? mmss(c.duration) : "") },
    { id: "agent", title: "Agent", width: "110px", cell: (c) => html`<span class="cut">${c.agent_name}</span>` },
    { id: "started", title: "When", width: "184px", cell: (c) => html`<${Ago} ts=${c.started} />` },
    { id: "play", title: html`<span class="unseen">Recording</span>`, width: "62px", cell: (c) => c.recording && html`<${Key} small kind="quiet" icon="play" tip="Play this call" onPress=${() => go("calls", c.id, { ...q, play: 1 })} />` },
  ];
  return html`<main class="page calls" ref=${top}>
    <header><h1>Calls</h1>${fresh > 0 && page === 1 && html`<${Key} small icon="down" onPress=${() => again((n) => n + 1)}>Show new calls<//>`}<span class="push"></span>
      <${Field} type="search" icon="search" class="find" value=${words} onInput=${type} placeholder="Name, number or something that was said" aria-label="Search the calls" /></header>
    <div class="filters">
      <${Choice} label="Which calls" hideLabel value=${q.view || ""} options=${VIEWS} onChange=${(view) => turn({ view })} />
      <${Field} type="select" aria-label="Another result" value=${REST.includes(q.view) ? q.view : ""} options=${[["", "Other results"], ...REST.map((o) => [o, OUTCOME[o]])]} onInput=${(view) => turn({ view })} />
      <span class="push"></span>
      ${agents.length > 1 && html`<${Field} type="select" aria-label="Agent" value=${q.agent || ""} options=${[["", "All agents"], ...agents.map((a) => [a.id, a.name])]} onInput=${(agent) => turn({ agent })} />`}
      ${campaigns.length > 0 && html`<${Field} type="select" aria-label="Campaign" value=${q.campaign || ""} options=${[["", "All campaigns"], ...campaigns.map((c) => [c.id, c.name])]} onInput=${(campaign) => turn({ campaign })} />`}</div>
    ${wrong && html`<div class="sorry" role="alert"><${Icon} name="warn" /><span>${wrong}</span><${Key} small onPress=${() => again((n) => n + 1)}>Try again<//></div>`}
    ${data ? html`<div class=${"list" + (busy ? " old" : "")} aria-busy=${busy ? "true" : null}>
        <${Table} label="Calls" columns=${columns} rows=${data.rows} onOpen=${(c) => go("calls", c.id, q)} empty=${filtered
          ? html`<div class="plate"><${Empty} title="No call matches"><p>Try fewer words, or look through all calls.</p><${Key} onPress=${clear}>Show all calls<//><//></div>`
          : html`<div class="plate"><${Empty} title="No calls yet"><p>Every call appears here when it is over, with a summary and everything that was said.</p><${Key} kind="main" onPress=${() => go("campaigns")}>Start a campaign<//><//></div>`} />
        <${Pager} page=${page} size=${SIZE} total=${data.total} one="call" onPage=${(n) => { go("calls", "", { ...q, page: n > 1 ? n : "" }); scrollTo(0, 0); }} /></div>`
      : !wrong && html`<div class="plate"><div class="empty"><span class="busy"></span><p>Fetching the calls</p></div></div>`}</main>`;
}

/* ---------- What the tape knows ---------- */
const LETTERS = 15.5;                                        // spoken in a second, where nothing better is known
const AMP = Float32Array.from({ length: 101 }, (_, v) => (v < 20 ? 0 : Math.min(1, 1.25 * (v / 100) ** 3.4)));       // as on the floor: decibels back to a voice

/** Every line with the moment its first word is heard. The agent's lines carry it; for the others it is the time they were written down, and the sound knows better. */
function timed(call) {
  const { step = 0.25, c = [], a = [] } = call.trace || {};
  let low = 0, last = 0;
  return call.transcript.map((line, n) => {
    const row = line.role === "user" ? c : a, at = (t) => Math.max(0, Math.min(row.length - 1, Math.round(t / step))), loud = (i) => row[i] > 45;
    let from = line.t;
    if (line.role !== "agent" && !(line.role === "human" && loud(at(line.t) + 1) && loud(at(line.t) + 2))) {
      let i = at(line.t + step), stop = at(low);
      while (i > stop && !loud(i)) i--;
      if (row.length && i > stop) {
        let start = i;
        for (let quiet = 0; i > stop && quiet < 2.4 / step; i--) if (loud(i)) { quiet = 0; start = i; } else quiet++;
        from = start * step;
      } else from = Math.max(low, line.t - line.text.length / LETTERS);
    }
    from = Math.max(from, last);
    last = from + 0.05;
    low = line.role === "agent" ? from : line.t;
    return { ...line, n, from };
  });
}
const lasts = (call) => Math.max(call.duration || 0, (call.trace?.c?.length || 0) * (call.trace?.step || 0.25), (call.transcript.at(-1)?.t || 0) + 1);
/** Who the person on our side was at a moment: "Nino picked up", "Owner took over" */
const personAt = (call, t) => call.marks.findLast((m) => m.kind === "person" && m.t <= t + 1)?.text.replace(/ (picked up|took over).*$/, "") || call.transferred_to || "Specialist";

/* ---------- The sound ---------- */
let pace = 1;
/** One recording. `at()` is where the needle stands, with or without a sound; `onMove` is told whenever it moves. */
function usePlayer(id, recorded) {
  const [playing, setPlaying] = useState(false), [problem, setProblem] = useState(""), [speed, setSpeed] = useState(pace);
  const p = useMemo(() => {
    const audio = recorded ? new Audio() : null;
    if (audio) { audio.preload = "auto"; audio.src = `/api/calls/${id}/recording`; audio.defaultPlaybackRate = audio.playbackRate = pace; }
    let still = 0;
    const me = {
      audio, listeners: new Set(), at: () => (audio ? audio.currentTime : still), moved: () => me.listeners.forEach((fn) => fn(me.at())),
      seek(t, thenPlay) { t = Math.max(0, t); if (audio) { audio.currentTime = t; if (thenPlay) me.play(); } else still = t; me.moved(); },
      play: () => audio?.play().catch((e) => { if (e.name !== "AbortError") setProblem("This recording could not be played. Load the page again, then try once more."); }),
      toggle: () => (audio.paused ? me.play() : audio.pause()),
      speed(n) { pace = n; audio.playbackRate = audio.defaultPlaybackRate = n; setSpeed(n); },
    };
    return me;
  }, []);
  useEffect(() => {
    const { audio } = p;
    if (!audio) return;
    let frame = 0;
    const run = () => { p.moved(); frame = requestAnimationFrame(run); };
    audio.onplay = () => { setPlaying(true); setProblem(""); cancelAnimationFrame(frame); run(); };
    audio.onpause = () => { setPlaying(false); cancelAnimationFrame(frame); p.moved(); };
    audio.onerror = () => { setPlaying(false); setProblem("The recording of this call could not be loaded."); };
    return () => { cancelAnimationFrame(frame); audio.onplay = audio.onpause = audio.onerror = null; audio.pause(); audio.removeAttribute("src"); audio.load(); };
  }, []);
  return Object.assign(p, { playing, problem, pace: speed });
}

/* ---------- The tape ---------- */
const VOICE = 46, GUTTER = 112, END = 38;                    // px: the height of a voice, room for the names, room for the last score
const ruler = document.createElement("canvas").getContext("2d");
const wide = (text) => { ruler.font = '400 13px "FiraGO", "Segoe UI", sans-serif'; return ruler.measureText(text).width + 4; };

/** Words at their moments, in one or two rows: each as long as it needs, a little earlier or cut where the next one begins, left out where it would say nothing. */
function row(marks, x, w, rows = 1) {
  const out = [], room = Array(rows).fill(w);
  for (const m of [...marks].reverse()) {
    const at = x(m.t), need = wide(m.words), high = room.indexOf(Math.max(...room)), free = room[high], left = Math.min(at, free - need);
    if (left >= 0 && left >= at - (rows > 1 ? (free === w ? 400 : 0) : 260)) out.push({ m, left, width: need, high });
    else if (free - at > 60) out.push({ m, left: at, width: free - at, high });
    else continue;
    room[high] = out.at(-1).left - 16;
  }
  return out;
}

function draw(canvas, call, lines, long, w) {
  const dpr = Math.min(2, devicePixelRatio || 1), g = canvas.getContext("2d"), style = getComputedStyle(canvas), colour = (n) => style.getPropertyValue(n).trim();
  const { step = 0.25, c = [], a = [] } = call.trace || {}, mid = VOICE + 3, high = VOICE - 2;
  canvas.width = Math.round(w * dpr);
  canvas.height = (VOICE * 2 + 6) * dpr;
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const top = (list, x0, x1) => {                            // the loudest between two places, or what lies between two levels
    const i = (x0 / w) * long / step, j = (x1 / w) * long / step;
    if (j - i < 1) { const k = Math.floor(i), f = i - k, p = AMP[list[k] || 0], q = AMP[list[k + 1] || 0]; return p + (q - p) * f * f * (3 - 2 * f); }
    let most = 0;
    for (let k = Math.floor(i); k < j; k++) most = Math.max(most, AMP[list[k] || 0]);
    return most;
  };
  g.beginPath();
  g.moveTo(0, mid + 2);
  for (let x = 0; x <= w; x += 2.5) g.lineTo(x, mid + 2 + ((top(c, x - 2.5, x) + 2 * top(c, x, x + 2.5) + top(c, x + 2.5, x + 5)) / 4) * high);
  g.lineTo(w, mid + 2);
  g.fillStyle = colour("--customer");
  g.fill();
  const ours = lines.filter((l) => l.role !== "user"), bars = { agent: new Path2D(), human: new Path2D() };
  for (let k = 0; k * 5.2 < w; k++) {
    const x = k * 5.2 + 1.3, h = top(a, x - 1, x + 4.2) * high * (0.74 + 0.26 * Math.abs(Math.sin(k * 12.9898))), who = ours.findLast((l) => l.from <= (x / w) * long + 0.3)?.role || "agent";
    if (h > 0.8) { bars[who].moveTo(x, mid - 3); bars[who].lineTo(x, mid - 3 - h); }
  }
  g.lineWidth = 2.6;
  g.lineCap = "round";
  for (const [who, name] of [["agent", "--agent"], ["human", "--person"]]) { g.strokeStyle = colour(name); g.stroke(bars[who]); }
  g.fillStyle = colour("--ink-3");
  g.fillRect(0, mid - 0.75, w, 1.5);
}

function Tape({ call, lines, player }) {
  const box = useRef(), canvas = useRef(), needle = useRef(), ghost = useRef(), [w, setW] = useState(0), long = lasts(call);
  const x = (t) => (Math.min(t, long) / long) * w;
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([e]) => setW(Math.max(0, Math.floor(e.contentRect.width))));
    watch.observe(box.current);
    return () => watch.disconnect();
  }, []);
  useLayoutEffect(() => {
    if (!w) return;
    const paint = () => draw(canvas.current, call, lines, long, w);
    paint();
    addEventListener("themechange", paint);
    return () => removeEventListener("themechange", paint);
  }, [w, lines]);
  useLayoutEffect(() => {
    const put = (t) => {
      if (needle.current) needle.current.style.transform = `translateX(${x(t)}px)`;
      const s = Math.floor(t);
      if (box.current && box.current.at !== s) { box.current.at = s; box.current.setAttribute("aria-valuenow", s); box.current.setAttribute("aria-valuetext", `${mmss(t)} of ${mmss(long)}`); }
    };
    put(player.at());
    player.listeners.add(put);
    return () => player.listeners.delete(put);
  }, [w, long]);
  const spot = (e) => Math.max(0, Math.min(long, ((e.clientX - box.current.getBoundingClientRect().left) / w) * long));
  const over = (e) => {
    const t = spot(e);
    if (e.currentTarget.hasPointerCapture(e.pointerId)) player.seek(t);
    ghost.current.style.transform = `translateX(${x(t)}px)`;
    ghost.current.firstChild.textContent = mmss(t);
  };
  const keys = (e) => {
    const to = { ArrowLeft: player.at() - 5, ArrowRight: player.at() + 5, Home: 0, End: long }[e.key];
    if (to != null) { e.preventDefault(); player.seek(Math.min(long, to)); }
  };
  const marks = call.marks.map((m) => ({ ...m, words: moment(m, S.desk.name || S.me.name) })), notes = marks.filter((m) => m.kind === "interest"), deeds = marks.filter((m) => m.kind !== "interest");
  const y = (v) => 44 + (1 - v / 100) * 42, curve = notes.map((m) => [x(m.t), y(m.value)]);
  if (curve.length) curve.push([w, curve.at(-1)[1]]);
  const every = [5, 10, 15, 30, 60, 120, 300, 600].find((s) => x(s) >= 70) || 900, times = Array.from({ length: Math.floor(long / every) + 1 }, (_, i) => i * every).filter((t) => x(t) < w - 30);
  const people = [...new Set(lines.filter((l) => l.role === "human").map((l) => personAt(call, l.from)))];
  const word = ({ m, left, width, high }) => html`<button type="button" class="cut" tabindex="-1" style=${{ left: left + "px", top: high * 19 + "px", width: width + "px" }} data-tip=${`${m.words}, at ${mmss(m.t)}`}
    onPointerDown=${(e) => e.stopPropagation()} onClick=${() => player.seek(m.t)}>${m.words}</button>`;
  return html`<div class="reel">
    <div class="names" aria-hidden="true"><span class="a"><i class="agent"></i><span class="cut">${call.agent_name}</span></span>${people.map((p, i) => html`<span class="a" style=${{ top: 52 + i * 20 + "px" }}><i class="person"></i><span class="cut">${first(p)}</span></span>`)}
      <span class="c"><i class="customer"></i><span class="cut">${first(call.lead_name) || "Customer"}</span></span>${notes.length > 0 && html`<span class="v">Interest</span>`}</div>
    <div class="band-of-time" ref=${box} role="slider" tabindex="0" aria-label="Where you are in the call" aria-valuemin="0" aria-valuemax=${Math.round(long)}
        onPointerDown=${(e) => { if (e.button) return; e.currentTarget.setPointerCapture(e.pointerId); player.seek(spot(e)); }} onPointerMove=${over} onKeyDown=${keys}>
      ${w > 0 && html`<div class="deeds">${row(deeds, x, w).map(word)}</div>${deeds.map((m) => html`<i class=${"pin " + m.kind} style=${{ left: x(m.t) + "px" }}></i>`)}`}
      <canvas ref=${canvas} style=${{ width: w + "px", height: VOICE * 2 + 6 + "px" }} aria-hidden="true"></canvas>
      ${w > 0 && notes.length > 0 && html`<div class="interest"><svg width=${w + END} height="90" aria-hidden="true"><line x1="0" x2=${w} y1=${y(0)} y2=${y(0)} /><path d=${"M" + curve.map((p) => p.map((n) => n.toFixed(1)).join(" ")).join("L")} />
        ${notes.map((m) => html`<circle cx=${x(m.t)} cy=${y(m.value)} r="3.5" />`)}<text x=${w + 9} y=${curve.at(-1)[1] + 5}>${notes.at(-1).value}</text></svg>${row(notes.filter((m) => m.text), x, w, 2).map(word)}</div>`}
      <div class="times" aria-hidden="true">${times.map((t) => html`<span style=${{ left: x(t) + "px" }}>${mmss(t)}</span>`)}</div>
      <div class="ghost" ref=${ghost}><span></span></div><div class="needle" ref=${needle}></div></div></div>`;
}

/** Play, where we are, and how fast. */
function Transport({ player, long }) {
  const at = useRef(), records = use((s) => s.settings.record_calls);
  useLayoutEffect(() => {
    let shown;
    const put = (t) => { const s = mmss(t); if (s !== shown) at.current.textContent = shown = s; };
    put(player.at());
    player.listeners.add(put);
    return () => player.listeners.delete(put);
  }, []);
  const place = html`<span class="place"><b ref=${at}></b> of ${mmss(long)}</span>`;
  if (!player.audio) return html`<div class="transport">${place}<span class="quiet-ink">This call was not recorded. You can still go through it line by line.${!records && html` <a href=${href("settings")}>Record calls from now on</a>`}</span></div>`;
  return html`<div class="transport"><button type="button" class="key main round go" aria-label=${player.playing ? "Pause" : "Play"} onClick=${player.toggle}><${Icon} name=${player.playing ? "pause" : "play"} /></button>${place}
    <${Key} again small kind="quiet" icon="back" tip="Back 5 seconds" onPress=${() => player.seek(player.at() - 5)} />
    ${player.problem && html`<span class="problem" role="alert">${player.problem}</span>`}<span class="push"></span>
    <${Choice} label="Speed" hideLabel value=${player.pace} options=${[[1, "Normal speed"], [1.25, "1.25"], [1.5, "1.5"], [2, "2"]]} onChange=${player.speed} /></div>`;
}

/* ---------- What was said ---------- */
function Found({ text, find }) {                             // the words somebody searched for
  const low = text.toLowerCase(), want = (find || "").trim().toLowerCase(), out = [];
  if (!want || low.length !== text.length) return text;
  let from = 0;
  for (let i; (i = low.indexOf(want, from)) >= 0; from = i + want.length) out.push(text.slice(from, i), html`<mark>${text.slice(i, i + want.length)}</mark>`);
  return [...out, text.slice(from)];
}

function Words({ call, lines, player, find }) {
  const box = useRef(), [here, setHere] = useState(-1), [away, setAway] = useState(false), free = useRef(false);
  useLayoutEffect(() => {
    let shown = -1;
    const put = (t) => { const n = lines.findLastIndex((l) => l.from <= t + 0.05); if (n !== shown) setHere((shown = n)); };
    if (player.at() > 0) put(player.at());
    player.listeners.add(put);
    return () => player.listeners.delete(put);
  }, [lines]);
  const show = (el, how = "smooth") => { const b = box.current; if (el) b.scrollTo({ top: el.offsetTop - b.clientHeight * 0.36, behavior: how }); };
  useEffect(() => { show(box.current.querySelector("mark")?.closest("button"), "instant"); }, []);
  useEffect(() => { if (here >= 0 && !free.current) show(box.current.querySelector('[aria-current="true"]')); }, [here]);
  const off = () => { if (box.current.scrollHeight > box.current.clientHeight + 4 && player.playing) { free.current = true; setAway(true); } };
  const back = () => { free.current = false; setAway(false); show(box.current.querySelector('[aria-current="true"]')); };
  const press = (l) => { free.current = false; setAway(false); player.seek(l.from, true); };
  // What happened, between the lines it happened between. The interest stays on the tape.
  const events = call.marks.filter((m) => m.kind !== "interest"), all = [];
  let e = 0;
  for (const l of lines) { while (e < events.length && events[e].t <= l.from) all.push(events[e++]); all.push(l); }
  all.push(...events.slice(e));
  const who = (l) => (l.role === "user" ? first(call.lead_name) || "Customer" : l.role === "human" ? first(personAt(call, l.from)) : call.agent_name);
  return html`<section class="plate words-plate"><h2>What was said</h2><div class="said" ref=${box} onWheel=${off} onTouchMove=${off}>
    ${all.map((l, i) => (l.kind ? html`<p class="event"><span>${moment(l, S.desk.name || S.me.name)}</span></p>`
      : html`<button type="button" class=${`line ${l.role} ${all[i - 1]?.role === l.role ? "more" : ""}`} aria-current=${l.n === here ? "true" : null} onClick=${() => press(l)}>
        <span class="t">${mmss(l.from)}</span><span class=${all[i - 1]?.role === l.role ? "unseen" : "by"}>${who(l)}</span><span class="text"><${Found} text=${l.cut ? l.text.replace(/\s*[—–-]+\s*$/, "") : l.text} find=${find} />${l.cut && html`<small> (interrupted)</small>`}</span></button>`))}</div>
    ${away && html`<${Key} small class="follow" icon="down" onPress=${back}>Follow the sound<//>`}</section>`;
}

/* ---------- What came of it ---------- */
const local = (ts) => { const d = new Date(ts * 1000), two = (n) => String(n).padStart(2, "0"); return [`${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`, `${two(d.getHours())}:${two(d.getMinutes())}`]; };
const minutes = (hhmm) => { const [h, m] = hhmm.split(":"); return h * 60 + +m; };

function Outcome({ call, lead, onSaved }) {
  const [edit, setEdit] = useState(null), put = (f) => setEdit((e) => ({ ...e, ...f, wrong: "" }));
  const open = () => { const [date, time] = lead?.callback_ts ? local(lead.callback_ts) : ["", "10:00"]; setEdit({ disposition: call.disposition || "", note: call.disposition_note || "", date, time }); };
  const save = async () => {
    if (!edit.disposition) return put0("Choose how it ended.");
    const due = edit.disposition === "follow_up" && edit.date ? new Date(`${edit.date}T${edit.time || "10:00"}`).getTime() / 1000 : null;
    if (due && due < Date.now() / 1000 && due !== lead?.callback_ts) return put0("That time has passed. Choose a later one.");
    await api("POST", `/api/calls/${call.id}/disposition`, { disposition: edit.disposition, note: edit.note.trim(), ...(due && { callback_ts: due }) });
    onSaved({ disposition: edit.disposition, disposition_note: edit.note.trim() });
    setEdit(null);
    say("Outcome saved");
  };
  const put0 = (wrong) => setEdit((e) => ({ ...e, wrong }));
  if (edit) return html`<section class="outcome"><h2>How did it end?</h2><${Choice} label="Outcome" hideLabel value=${edit.disposition} options=${Object.entries(DISPOSITION)} onChange=${(disposition) => put({ disposition })} />
    ${edit.disposition === "follow_up" && html`<div class="due"><${Field} type="date" label="Call back on" value=${edit.date} onInput=${(date) => put({ date })} /><${Field} type="time" label="At" value=${edit.time} onInput=${(time) => put({ time })} /></div>`}
    <${Field} type="area" rows="2" label="Note" value=${edit.note} onInput=${(note) => put({ note })} placeholder="What should the next person know?" maxlength="2000" />
    ${edit.wrong && html`<p class="problem" role="alert">${edit.wrong}</p>`}
    <div class="row"><${Key} kind="main" onPress=${save}>Save outcome<//><${Key} kind="quiet" onPress=${() => setEdit(null)}>Cancel<//></div></section>`;
  const theirs = result({ ...call, disposition: "" });
  return html`<section class="outcome"><div class="row"><h2>${result(call)}</h2><span class="push"></span><${Key} small icon="edit" onPress=${open}>Correct<//></div>
    ${call.disposition_note && html`<p>${call.disposition_note}</p>`}${call.disposition && html`<p class="quiet-ink">At the end of the call: ${theirs}</p>`}</section>`;
}

const ENDED = { "agent ended call": (c) => `${c.agent_name} said goodbye`, "caller hung up": (c) => `${first(c.lead_name) || "The customer"} hung up`, voicemail: () => "The voicemail picked up", no_answer: () => "Nobody picked up", busy: () => "The line was busy" };

function Aside({ call, lead, onSaved }) {
  const name = first(call.lead_name) || "the customer", others = (lead?.calls || []).filter((c) => c.id !== call.id), agents = use((s) => s.agents), agent = agents.find((a) => a.id === call.agent_id) || agents[0];
  const again = async () => {
    if (!await ask({ title: `Call ${name} again?`, text: `${agent.name} rings ${call.phone_text || call.phone || name} right away.`, yes: `Call ${name}` })) return;
    await api("POST", "/api/dial", { lead_id: lead.id, agent_id: agent.id });
    say(`Calling ${name}`, { action: { label: "Show on the floor", onPress: () => go("floor") } });
  };
  const abroad = lead?.local_time && Math.abs(minutes(lead.local_time) - minutes(local(Date.now() / 1000)[1])) > 5;       // they live by another clock
  const next = call.next_step || lead?.callback_ts;
  return html`<aside class="plate about">
    <${Outcome} call=${call} lead=${lead} onSaved=${onSaved} />
    ${(call.summary || call.outcome === "pending") && html`<section><h3>Summary</h3><p>${call.summary || "The summary is being written."}</p></section>`}
    ${(next || lead) && html`<section><h3>What to do next</h3>${call.next_step && html`<p>${call.next_step}</p>`}${lead?.callback_ts && html`<p>Call back ${when(lead.callback_ts)}${abroad ? " by your clock" : ""}</p>`}
      ${lead && html`<div class="row acts-row">${agent && html`<${Key} small icon="phone" disabled=${lead.blocked} why=${`${name} asked not to be called again`} onPress=${again}>Call again<//>`}<a class="key small" href=${href("leads", lead.id)}><${Icon} name="person" /><span>Open lead</span></a></div>`}</section>`}
    ${call.facts?.length > 0 && html`<section><h3>What ${name} said</h3><ul>${call.facts.map((f) => html`<li>${f}</li>`)}</ul></section>`}
    ${call.objections?.length > 0 && html`<section><h3>Doubts</h3><ul>${call.objections.map((f) => html`<li>${f}</li>`)}</ul></section>`}
    ${call.transcript.length > 0 && html`<section class="quiet-ink"><p>${(ENDED[call.end_reason] || (() => capital((call.end_reason || "").replaceAll("_", " "))))(call)}</p>${call.avg_response_ms && html`<p>${call.agent_name} answered in ${seconds(call.avg_response_ms)} on average</p>`}</section>`}
    ${others.length > 0 && html`<section><h3>Other calls with ${name}</h3><ul class="others">${others.slice(0, 5).map((c) => html`<li><a href=${href("calls", c.id)}>${capital(when(c.started))}</a><span class="cut">${result(c)}</span></li>`)}</ul></section>`}</aside>`;
}

/* ---------- One call ---------- */
function Call({ id, q }) {
  const [call, setCall] = useState(null), [lead, setLead] = useState(null), [wrong, setWrong] = useState(""), [round, again] = useState(0);
  const { play, ...list } = q, back = html`<a class="back" href=${href("calls", "", list)}><${Icon} name="left" />${Object.keys(list).length ? "Back to the list" : "All calls"}</a>`;
  useEffect(() => {
    let mine = true;
    api("GET", "/api/calls/" + encodeURIComponent(id)).then((c) => {
      if (!mine) return;
      setCall({ ...c, transcript: c.transcript || [], marks: c.marks || [] });
      setWrong("");
      if (c.lead_id) api("GET", "/api/leads/" + encodeURIComponent(c.lead_id)).then((l) => mine && setLead(l), () => mine && setLead(null));
    }, (e) => mine && setWrong(e.message));
    return () => { mine = false; };
  }, [round]);
  useEffect(() => on("call_summary", (m) => { if (m.call_id === id) again((n) => n + 1); }), []);
  if (wrong && !call) return html`<main class="page call">${back}<div class="plate"><${Empty} title="This call can't be shown"><p>${wrong}</p><${Key} onPress=${() => again((n) => n + 1)}>Try again<//><//></div></main>`;
  if (!call) return html`<main class="page call">${back}<div class="plate"><div class="empty"><span class="busy"></span><p>Fetching the call</p></div></div></main>`;
  return html`<main class="page call">${back}
    <header><div class="title"><h1>${call.lead_name || "Unknown caller"}</h1>${lead?.company && html`<span class="quiet-ink cut">${lead.company}</span>`}</div>
      <p class="quiet-ink">${call.phone_text || call.phone ? html`<span>${call.phone_text || call.phone}</span>` : ""}<span>${call.agent_name} called ${when(call.started)}</span>${call.duration > 0 && html`<span>${mmss(call.duration)} long</span>`}</p>
      ${call.score != null && html`<div class="mark-of push"><${Score} value=${call.score} /><span>interest after the call</span></div>`}</header>
    ${!call.ended ? html`<div class="plate"><${Empty} title="This call is still going on"><p>You can follow it on the floor. The recording and the summary come when it is over.</p><${Key} kind="main" onPress=${() => { set({ open: id }); go("floor"); }}>Show on the floor<//><//></div>`
      : html`<${Heard} key=${call.recording} call=${call} lead=${lead} play=${play} find=${q.q} onSaved=${(f) => { setCall((c) => ({ ...c, ...f })); again((n) => n + 1); }} />`}</main>`;
}

function Heard({ call, lead, play, find, onSaved }) {
  const player = usePlayer(call.id, call.recording), lines = useMemo(() => timed(call), [call.transcript, call.trace]), said = lines.length > 0;
  useEffect(() => { if (play && player.audio) player.play(); }, []);
  useEffect(() => {                                          // the space bar plays, unless something else has the focus
    const key = (e) => { if (e.key === " " && player.audio && (e.target === document.body || e.target.closest?.(".band-of-time"))) { e.preventDefault(); if (!e.repeat) player.toggle(); } };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  }, []);
  return html`${said && html`<section class="plate tape-plate" aria-label="The call as a tape"><${Transport} player=${player} long=${lasts(call)} /><${Tape} call=${call} lines=${lines} player=${player} /></section>`}
    <div class="below">${said ? html`<${Words} call=${call} lines=${lines} player=${player} find=${find} />`
      : html`<section class="plate"><${Empty} title=${{ no_answer: "Nobody picked up", busy: "The line was busy", failed: "The call didn't get through", canceled: "Stopped while ringing" }[call.outcome] || "Nothing was said"}><p>There is nothing to play or to read.</p><//></section>`}
      <${Aside} call=${call} lead=${lead} onSaved=${onSaved} /></div>`;
}
