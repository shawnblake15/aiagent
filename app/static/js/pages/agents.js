// Agents: who makes the calls, what they say and know, and how they sound. Address: #/agents/<id>, #/agents/<id>?sound=1, or #/agents/new.
// What is typed is kept in S.agentDrafts until it is saved, so looking at another agent or page loses nothing. How an agent sounds is
// saved by its own panel (js/floor/sound.js).
import { html, S, set, use, api, go, href, say, oops, ask, list, num, count, useState, useEffect, useRef, Key, Icon, Field, Menu, Empty } from "../parts.js";
import { playUrl } from "../audio.js";
import { Later } from "../later.js";

/* ---------- Drafts: only the fields that differ from what is saved ---------- */
const NEW = { id: "new", name: "", voice: "", speed: 1, instructions: "", knowledge: "", voicemail: "", first_message: "Hi, is this {lead_first_name}? This is {agent_name} from {our_company}." };
S.agentDrafts ||= {};
const draft = (id, fields) => { const { [id]: _, ...rest } = S.agentDrafts; set({ agentDrafts: fields && Object.keys(fields).length ? { ...rest, [id]: fields } : rest }); };
addEventListener("beforeunload", (e) => { if (Object.keys(S.agentDrafts).length) e.preventDefault(); });

/* ---------- Placeholders, filled in the way the server does it (app/llm.py, greeting_text) ---------- */
const PLACES = { lead_first_name: "Customer's first name", lead_name: "Customer's full name", company: "Customer's company", agent_name: "Agent's name", our_company: "Your company" };
const WITHOUT = { lead_first_name: "there", lead_name: "there", company: "your company", our_company: "our company", agent_name: "the agent" };
const MARIA = { lead_first_name: "Maria", lead_name: "Maria Lopez", company: "Lopez Bakery" };
const AI = "an AI assistant";

/** What is said, in pieces: [words, why they are there] */
function filled(text, name, company, sayAi) {
  let added = "";
  if (sayAi && !/\b(?:a\.?i\.?|virtual|automated|digital|artificial)\b/i.test(text)) {
    added = text.includes("{agent_name}") ? AI : "Hi, I'm an AI assistant.";
    text = added === AI ? text.replace("{agent_name}", "{agent_name}, " + AI).replace(/(an AI assistant)\s+(?=[a-z]+ing\b|and\b)/, "$1, ") : added + " " + text;
  }
  const values = { ...MARIA, agent_name: name, our_company: company };
  return text.split(/(\{\w+\}|(?:Hi, I'm )?an AI assistant\.?)/).filter(Boolean).map((bit) => {
    const place = bit.slice(1, -1);
    if (bit[0] === "{" && PLACES[place]) return [values[place] || WITHOUT[place], PLACES[place]];
    if (added && bit.startsWith(added)) { added = ""; return [bit, "Added on phone calls, because Settings say that agents tell people they are an AI"]; }
    return [bit, ""];
  });
}
const plain = (bits) => bits.map(([words]) => words).join("");

function Heard({ bits, big }) {
  return html`<p class=${"heard" + (big ? " big" : "")}>“${bits.map(([words, why]) => (why ? html`<span data-tip=${why}>${words}</span>` : words))}”</p>`;
}
const Note = ({ children }) => html`<p class="note"><${Icon} name="warn" /><span>${children}</span></p>`;
const strangers = (text) => [...new Set(text.match(/\{[^{}]*\}/g) || [])].filter((p) => !PLACES[p.slice(1, -1)]);
const Strangers = ({ text }) => { const odd = strangers(text); return odd.length > 0 && html`<${Note}>${list(odd)} ${odd.length > 1 ? "are" : "is"} not something the agent can fill in, so it would be read out loud. Use the keys under the text instead.<//>`; };

/* ---------- Hearing a line in the agent's voice ---------- */
function Hear({ agent, text, children = "Hear it" }) {
  const [on, setOn] = useState(false), ready = use((s) => s.ready), onCall = use((s) => !!s.mine), player = useRef(null), turn = useRef(0);
  const stop = () => { turn.current++; player.current?.stop(); player.current = null; };
  useEffect(() => stop, []);
  const play = async () => {
    if (on) { stop(); return setOn(false); }
    const mine = ++turn.current;
    const line = text ? { kind: "line", text } : { kind: "opening", first_message: agent.first_message };
    const sound = await (await api("POST", "/api/voice-preview", { voice: agent.voice, speed: agent.speed, style: agent.style, name: agent.name, ...line })).blob();
    if (mine !== turn.current) return;
    setOn(true);
    player.current = playUrl(sound, { onEnded(problem) { if (mine === turn.current) setOn(false); if (problem) say(problem, { wrong: true }); } });
  };
  return html`<${Key} small again icon=${on ? "stop" : "play"} disabled=${!ready || onCall || !agent.voice} why=${!agent.voice ? "Choose a voice first" : onCall ? "You are on a call" : "The voices are still getting ready"} onPress=${play}>${on ? "Stop" : children}<//>`;
}

/* ---------- A text with keys that put a placeholder where the cursor is ---------- */
function Spoken({ label, value, onInput, rows }) {
  const box = useRef();
  const put = (place) => { const el = box.current; el.setRangeText(`{${place}}`, el.selectionStart, el.selectionEnd, "end"); el.focus(); onInput(el.value); };
  return html`<${Field} type="area" rows=${rows} aria-label=${label} value=${value} onInput=${onInput} inputRef=${box} />
    <div class="places"><span>Put in</span>${Object.entries(PLACES).map(([id, words]) => html`<button type="button" onClick=${() => put(id)}>${words}</button>`)}</div>`;
}

const Part = ({ title, about, children }) => html`<section class="part"><div><h3>${title}</h3><p>${about}</p></div><div class="stuff">${children}</div></section>`;

/* ---------- One agent ---------- */
const ROOM = { none: "silence", office: "a quiet office", callcentre: "a busy call centre" };
const short = (v) => (v ? `${v.id}, ${v.accent} ${v.gender === "female" ? "woman" : "man"}` : "No voice chosen");

function Sound({ agent }) {
  const voice = use((s) => s.voices.find((v) => v.id === agent.voice));
  return html`<${Part} title="How they sound" about="The voice, the pace, and the small things that make it sound human.">
    <p><b>${short(voice)}</b>${voice?.description && html`<br /><span class="quiet-ink">${voice.description}</span>`}</p>
    <p class="quiet-ink">You hear ${ROOM[agent.style?.room] || ROOM.none} in the background.</p>
    <div class="row"><${Key} small icon="voice" onPress=${() => go("agents", agent.id, { sound: 1 })}>Change how ${agent.name} sounds<//><${Hear} agent=${agent}>Hear the voice<//></div><//>`;
}

function PickVoice({ agent, change }) {
  const voices = use((s) => s.voices), by = (g) => voices.filter((v) => v.gender === g).sort((a, b) => (a.order ?? 99) - (b.order ?? 99)), chosen = voices.find((v) => v.id === agent.voice);
  return html`<${Part} title="Voice" about="The pace, pauses and background can be set after the agent is created.">
    <div class="voicepick"><${Field} type="select" aria-label="Voice" value=${agent.voice} onInput=${(voice) => change({ voice })}
      options=${[["", "Choose a voice"], ...["female", "male"].flatMap((g) => by(g).map((v) => [v.id, short(v)]))]} /><${Hear} agent=${agent}>Hear the voice<//></div>
    ${chosen && html`<p class="quiet-ink">${chosen.description}</p>`}<//>`;
}

function Editor({ saved }) {
  const edits = use((s) => s.agentDrafts[saved.id]), company = use((s) => s.settings.company_name || ""), sayAi = use((s) => s.settings.disclose_ai), max = use((s) => s.knowledge_max), onCall = use((s) => !!s.mine), ready = use((s) => s.ready);
  const calls = use((s) => Object.values(s.live).filter((c) => c.agent_id === saved.id && c.mode === "ai").length), campaign = use((s) => (["running", "paused"].includes(s.campaign?.status) && s.campaign.agent_ids.includes(saved.id) ? s.campaign.name : ""));
  const [wrong, setWrong] = useState(""), [reading, setReading] = useState(false), file = useRef(), nameBox = useRef();
  const fresh = saved.id === "new", agent = { ...saved, ...edits }, name = agent.name.trim() || (fresh ? "" : saved.name), changed = !!edits;
  const change = (fields) => {
    const next = { ...S.agentDrafts[saved.id], ...fields };
    for (const k in next) if (next[k] === saved[k]) delete next[k];
    setWrong("");
    draft(saved.id, next);
  };
  useEffect(() => { if (fresh) nameBox.current?.focus({ preventScroll: true }); }, []);

  const opening = agent.first_message.trim() || "Hi, is this {lead_first_name}? This is {agent_name}.", first = filled(opening, name, company, sayAi), machine = filled(agent.voicemail.trim(), name, company, sayAi);
  const over = agent.knowledge.length - max, hidden = company && !plain(first).toLowerCase().includes(company.toLowerCase());

  async function save() {
    if (!agent.name.trim()) { nameBox.current.focus(); return setWrong("Give the agent a name first."); }
    if (!agent.voice) return setWrong("Choose a voice first.");
    if (over > 0) return setWrong(`The facts are ${count(over, "character")} too long.`);
    const sent = S.agentDrafts[saved.id] || {};
    try {
      if (fresh) {
        const { id: _, ...body } = agent, made = await api("POST", "/api/agents", { ...body, name: agent.name.trim() });
        draft("new");
        set({ agents: [...S.agents, made] });
        say(`${made.name} is ready to make calls`);
        return go("agents", made.id, null, { replace: true });
      }
      const now = await api("PUT", `/api/agents/${encodeURIComponent(saved.id)}`, sent);
      const later = Object.fromEntries(Object.entries(S.agentDrafts[saved.id] || {}).filter(([k, v]) => v !== sent[k]));        // typed while it was being saved
      set({ agents: S.agents.map((a) => (a.id === saved.id ? now : a)) });
      draft(saved.id, later);
      say(`Saved for new calls${calls ? ". Calls going on now stay as they are" : ""}`);
    } catch (error) { setWrong(error.message); }
  }
  async function read(e) {
    const chosen = e.target.files[0];
    e.target.value = "";
    if (!chosen) return;
    setReading(true);
    try {
      const body = new FormData();
      body.append("file", chosen);
      const text = (await api("POST", "/api/extract-text", body)).text.trim(), before = { ...saved, ...S.agentDrafts[saved.id] }.knowledge.trim();
      if (!text) throw new Error(`There is no text in ${chosen.name}. If it is a scan, type the facts in instead.`);
      change({ knowledge: before ? `${before}\n\n${text}` : text });
      say(`The text of ${chosen.name} was added. Read it through, then save`);
    } catch (error) { oops(error); }
    setReading(false);
  }
  async function copy() {
    if (S.agentDrafts.new && !(await ask({ title: "Replace the agent you started?", text: "There is a new agent you haven't created yet. The copy takes its place.", yes: "Replace it" }))) return;
    const { id: _, created: __, name: ___, ...rest } = agent;
    draft("new", rest);
    go("agents", "new");
    say(`This is a copy of ${name}. Give it a name of its own`);
  }
  async function remove() {
    const text = [campaign && `${name} makes calls for the campaign “${campaign}”.`, calls > 0 && `${count(calls, "call")} going on now will be finished.`, "Past calls and results stay. The agent can't be brought back."].filter(Boolean).join(" ");
    if (!(await ask({ title: `Delete ${name}?`, text, yes: `Delete ${name}`, stop: true }))) return;
    await api("DELETE", `/api/agents/${encodeURIComponent(saved.id)}`);
    draft(saved.id);
    set({ agents: S.agents.filter((a) => a.id !== saved.id) });
    go("agents", "", null, { replace: true });
    say(`${name} was deleted`);
  }
  async function talk() {
    if (changed) {
      if (!(await ask({ title: "Save the changes first?", text: `On a call, ${name} says what was saved last.`, yes: "Save and talk" }))) return;
      await save();
      if (S.agentDrafts[saved.id]) return;
    }
    set({ talk: { agentId: saved.id } });
  }

  return html`<div class="editor">
    <div class="who"><div><h2>${name || "New agent"}</h2><p class="quiet-ink">${fresh ? "Write what the agent says and knows. Everything can be changed later." : calls ? `On ${count(calls, "call")} now${campaign ? ` for “${campaign}”` : ""}` : campaign ? `Makes calls for “${campaign}”` : "Not on a call"}</p></div>
      ${!fresh && html`<${Key} icon="mic" disabled=${!ready || onCall} why=${onCall ? "You are on a call" : "The agents are still getting ready"} onPress=${talk}>Talk to ${name}<//>
        <${Menu} kind="quiet" icon="more" tip="Copy or delete" items=${[{ words: "Copy this agent", icon: "copy", onPress: copy }, { words: "Delete this agent", icon: "trash", onPress: remove }]} />`}</div>

    <section class="first"><h3>${fresh || !name ? "What Maria hears first" : `What Maria hears first from ${name}`}</h3>
      <${Heard} big bits=${first} />
      <div class="row"><${Hear} agent=${agent} text=${plain(first)} /><span class="quiet-ink">Maria Lopez is an example. The underlined words are filled in on every call.</span></div></section>

    <${Part} title="Name" about="Customers hear it, so use a first name."><${Field} aria-label="Name" value=${agent.name} maxlength="40" inputRef=${nameBox} onInput=${(v) => change({ name: v })} class="narrow" /><//>
    ${fresh && html`<${PickVoice} agent=${agent} change=${change} />`}
    <${Part} title="Opening line" about="Say who is calling, from where, and why. Short is better: people decide in seconds.">
      <${Spoken} label="Opening line" rows="3" value=${agent.first_message} onInput=${(v) => change({ first_message: v })} />
      ${!agent.first_message.trim() && html`<${Note}>Without an opening line the agent only asks for the customer and says its own name.<//>`}
      <${Strangers} text=${agent.first_message} />
      ${hidden && html`<${Note}>It doesn't say ${company}, the company in <a href=${href("settings", "company")}>Settings</a>. Customers should hear who is calling, so put your company in, or correct the name there.<//>`}
      ${!company && agent.first_message.includes("{our_company}") && html`<${Note}>Your company has no name yet, so the agent says “our company”. <a href=${href("settings", "company")}>Enter the name in Settings</a>.<//>`}
      ${/\{lead_(first_)?name\}/.test(agent.first_message) && html`<p class="hint">When the name isn't known, the agent says “there” in its place.</p>`}<//>
    <${Part} title="Instructions" about="Who the agent works for, why these people are called, what to find out, and what to offer at the end.">
      <${Field} type="area" rows="6" aria-label="Instructions" value=${agent.instructions} onInput=${(v) => change({ instructions: v })} placeholder="You work for … The person asked for … Find out … Then offer …" />
      <p class="hint">The rules for all agents in <a href=${href("settings", "company")}>Settings</a> apply as well.</p><//>
    <${Part} title="Facts" about="Prices, opening hours, answers to common questions. The agent states nothing about your product that isn't here.">
      <${Field} type="area" rows="6" aria-label="Facts" value=${agent.knowledge} onInput=${(v) => change({ knowledge: v })} wrong=${over > 0 ? `${count(over, "character")} too long. Shorten the text so the agent stays fast.` : ""} />
      <div class="row"><${Key} small icon="upload" disabled=${reading} why="The file is being read" onPress=${() => file.current.click()}>${reading ? "Reading the file" : "Add from a file"}<//>
        <input type="file" hidden ref=${file} accept=".pdf,.docx,.txt,.md,.csv" onChange=${read} /><span class="hint">PDF, Word or text</span><span class="hint push">${num(agent.knowledge.length)} of ${num(max)} characters</span></div><//>
    <${Part} title="Voicemail message" about="What the agent leaves when an answering machine picks up.">
      <${Spoken} label="Voicemail message" rows="3" value=${agent.voicemail} onInput=${(v) => change({ voicemail: v })} />
      <${Strangers} text=${agent.voicemail} />
      ${agent.voicemail.trim() ? html`<${Heard} bits=${machine} /><div><${Hear} agent=${agent} text=${plain(machine)} /></div>` : html`<p class="hint">Without a message the agent hangs up when it reaches an answering machine.</p>`}<//>
    ${!fresh && html`<${Sound} agent=${saved} />`}
    ${(changed || fresh) && html`<div class="savebar" role="region" aria-label="Save"><span role="status" class=${wrong ? "wrong" : ""}>${wrong || (fresh ? "This agent isn't created yet" : `Changes to ${name} aren't saved yet`)}</span>
      <${Key} kind="quiet" onPress=${() => { setWrong(""); draft(saved.id); if (fresh) go("agents", "", null, { replace: true }); }}>${fresh ? "Discard" : "Undo changes"}<//>
      <${Key} kind="main" onPress=${save}>${fresh ? "Create agent" : "Save for new calls"}<//></div>`}</div>`;
}

/* ---------- The page ---------- */
function Who({ agent, here }) {
  const calls = use((s) => Object.values(s.live).filter((c) => c.agent_id === agent.id && c.mode === "ai").length), voice = use((s) => s.voices.find((v) => v.id === agent.voice)), unsaved = use((s) => !!s.agentDrafts[agent.id]);
  return html`<a href=${href("agents", agent.id)} aria-current=${here ? "page" : null}><b class="cut">${agent.name}</b><span class="cut">${unsaved ? "Changes not saved" : short(voice)}</span>${calls > 0 && html`<em>${count(calls, "call")}</em>`}</a>`;
}

export default function Agents({ id, q }) {
  const agents = use((s) => s.agents), started = use((s) => !!s.agentDrafts.new), fresh = id === "new", saved = fresh ? NEW : id ? agents.find((a) => a.id === id) : agents[0];
  const tuning = q.sound && saved && !fresh;
  useEffect(() => { scrollTo(0, 0); }, [saved?.id, tuning]);
  if (tuning) return html`<main class="page agents"><header><h1>Agents</h1></header>
    <div class="panel"><${Later} key=${saved.id} from="./floor/sound.js" css="sound" name="SoundPanel" agentId=${saved.id} onClose=${() => go("agents", saved.id, null, { replace: true })} /></div></main>`;
  const add = html`<${Key} icon="plus" kind=${agents.length ? "plain" : "main"} onPress=${() => go("agents", "new")}>New agent<//>`;
  return html`<main class="page agents"><header><h1>Agents</h1><span class="push"></span>${!fresh && agents.length > 0 && add}</header>
    ${!agents.length && !fresh ? html`<div class="plate"><${Empty} title="Nobody makes calls yet"><p>An agent has a name, a voice, an opening line and the facts it may use. The first one takes a few minutes.</p>${add}<//></div>` : html`
    <div class="both"><nav class="crew" aria-label="Agents">${agents.map((a) => html`<${Who} key=${a.id} agent=${a} here=${a === saved} />`)}
      ${(fresh || started) && html`<a href=${href("agents", "new")} aria-current=${fresh ? "page" : null}><b>New agent</b><span>Not created yet</span></a>`}</nav>
      ${saved ? html`<${Editor} key=${saved.id} saved=${saved} />` : html`<div class="plate"><${Empty} title="This agent isn't here any more"><p>It was deleted, maybe by somebody else. Choose another one on the left.</p><//></div>`}</div>`}</main>`;
}
