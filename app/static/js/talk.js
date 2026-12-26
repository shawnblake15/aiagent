// Talk to an agent yourself: you play the customer, and the call runs like any other. It is on the floor, and the shelf shows it.
//
//   openTalk({agentId, leadId})     from anywhere: the top bar, an agent's page, "Talk to Jessica". The same as set({talk: {...}})
//   Talk()                          the dialog; main.js shows it while S.talk is set. Its styles are in css/talk.css
//
// First the microphone's permission, then 3-2-1 with a way out, then the call. While you talk, S.mine holds the call (see store.js), and
// emit("mic", {mine, theirs}) tells how loud both sides are, the same as when you take over a call.
import { html, S, set, use, api, say, emit, go, now, first, useState, useEffect, useRef, useSettled, Key, Icon, Dialog, Field, Choice, Count, countdown } from "./parts.js";
import { micReady, talk } from "./audio.js";

export const openTalk = ({ agentId = "", leadId = "" } = {}) => set({ talk: { agentId, leadId } });

/** Starts the call. It opens on the floor as soon as the agent picks up. `gone()`: somebody pressed Cancel while it was connecting. */
async function call(agent, lead, name, gone) {
  S.hearing?.stop();
  set({ hearing: null });
  let id, up = false;
  const change = (fields) => { if (S.mine?.id === id) set({ mine: { ...S.mine, ...fields } }); };
  const line = await talk({ agentId: agent.id, leadId: lead?.id, name }, {
    onEvent: (e) => { if (e.type === "started") id = e.call_id; },
    onLevel: (mine, theirs) => emit("mic", { mine, theirs }),
    onTrouble: (trouble) => change({ trouble }),
    onEnded(reason) {
      if (!up) return;
      set({ mine: null });
      say(reason.replace("The agent", agent.name), { action: { label: `Talk to ${agent.name} again`, onPress: () => openTalk({ agentId: agent.id, leadId: lead?.id }) } });
    },
  });
  if (gone()) return line.hangup();
  up = true;
  set({ open: id, talk: null, mine: { id, as: "customer", since: now(), connected: true, muted: false, trouble: "", hangup: line.hangup,
    mute(on) { line.mute(on); change({ muted: on }); } } });
  go("floor");
}

/** One of your leads, by name, number or company. */
function Leads({ lead, onPick }) {
  const [q, setQ] = useState(""), [rows, setRows] = useState(null), settled = useSettled((rows || []).map((r) => r.id).join());
  useEffect(() => {
    let gone = false;
    const timer = setTimeout(() => api("GET", `/api/leads?${new URLSearchParams({ q, size: 5 })}`).then((r) => gone || setRows(r.rows), () => {}), q ? 200 : 0);
    return () => { gone = true; clearTimeout(timer); };
  }, [q]);
  const all = lead && !rows?.some((r) => r.id === lead.id) && !q ? [lead, ...(rows || []).slice(0, 4)] : rows || [];
  return html`<div class="talk-leads"><${Field} label="Which lead" type="search" icon="search" placeholder="Name, number or company" value=${q} onInput=${setQ} />
    ${rows && !all.length ? html`<p class="quiet-ink">No lead matches “${q}”.</p>` : html`<ul aria-label="Leads">${all.map((r) => html`<li key=${r.id}>
      <button type="button" aria-pressed=${lead?.id === r.id ? "true" : "false"} onClick=${() => settled() && onPick(r)}><b class="cut">${r.name || r.phone_text}</b><span class="cut">${r.company || r.notes || r.phone_text}</span></button></li>`)}</ul>`}</div>`;
}

/** A campaign fills every line again at once, so without this nobody would ever get in. taken: a line was free, but the campaign was faster than our count. */
function Full({ max, camp, taken, onDone }) {
  const less = async () => { await api("POST", `/api/campaigns/${camp.id}/lines`, { concurrency: max - 1 }); onDone(); say("One line stays free now. You can start as soon as a call ends"); };
  return html`<p class="talk-note calm" role=${taken ? "alert" : null}><${Icon} name="phone" /><span>${taken ? "The next call took the free line before the count was over." : `All ${max} lines are in use.`}${camp ? "" : " Wait until one of the calls ends."}</span>${camp && html`<${Key} small class="push" onPress=${less}>Keep one line free<//>`}</p>`;
}

export function Talk() {
  const [wish] = useState(S.talk), agents = use((s) => s.agents), voices = use((s) => s.voices), ready = use((s) => s.ready);
  const max = use((s) => s.max_calls), full = use((s) => Object.keys(s.live).length + Object.keys(s.dialing).length >= s.max_calls), camp = use((s) => (s.campaign?.status === "running" && s.campaign.concurrency >= s.max_calls ? s.campaign : null)), busy = use((s) => !!s.mine);
  const [agentId, setAgent] = useState(wish.agentId), [lead, setLead] = useState(null), [as, setAs] = useState(wish.leadId ? "lead" : "new"), [name, setName] = useState("");
  const [step, setStep] = useState("choose"), [left, setLeft] = useState(3), [wrong, setWrong] = useState("");       // step: choose, allow (the browser asks), count, connect
  const off = useRef(null), agent = agents.find((a) => a.id === agentId) || agents[0], me = as === "lead" && lead ? first(lead.name) : name.trim(), taken = wrong === "All lines are busy";
  useEffect(() => { if (wish.leadId) api("GET", `/api/leads/${encodeURIComponent(wish.leadId)}`).then(setLead, () => setAs("new")); return () => off.current?.(); }, []);

  const back = (problem = "") => { off.current?.(); off.current = null; setStep("choose"); setWrong(problem); };
  const close = () => { off.current?.(); set({ talk: null }); };
  async function start() {
    let mine = true;                   // false once somebody has pressed Cancel
    off.current = () => { mine = false; };
    setWrong("");
    setStep("allow");
    try { await micReady(); } catch (error) { if (mine) back(error.message); return; }
    if (!mine) return;
    setStep("count");
    const stop = countdown(setLeft, () => {
      setStep("connect");
      call(agent, as === "lead" ? lead : null, name.trim(), () => !mine).then(() => { off.current = null; }, (error) => mine && back(error.message));
    });
    off.current = () => { mine = false; stop(); };
  }

  if (!agent) return html`<${Dialog} title="Talk to an agent" onClose=${close} footer=${html`<${Key} onPress=${close}>Cancel<//><${Key} kind="main" onPress=${() => { close(); go("agents"); }}>Create an agent<//>`}>
    <p class="quiet-ink">There is no agent yet. Create one, then you can hear it for yourself.</p><//>`;
  if (step !== "choose") return html`<${Dialog} title=${`Talking to ${agent.name}`} onClose=${() => back()}>
    <div class=${"talk-plug " + step} style=${{ "--gap": step === "count" ? left : step === "allow" ? 4 : 0 }}>
      <div class="ends"><b>${agent.name}</b><b>${me ? `You, as ${me}` : "You"}</b></div>
      <svg viewBox="0 0 440 70" aria-hidden="true"><path class="ours" pathLength="100" d="M14 14 C 110 78, 330 78, 426 14" /><circle class="a" cx="14" cy="14" r="8" /><circle class="b" cx="426" cy="14" r="8" /></svg>
      <p role="status">${step === "allow" ? "The browser asks whether this page may use the microphone. Choose Allow." : step === "count" ? "Your microphone opens in" : `Connecting you with ${agent.name}`}</p>
      ${step === "count" ? html`<${Count} left=${left} small=${false} onCancel=${() => back()} />` : html`<${Key} onPress=${() => back()}>Cancel<//>`}</div><//>`;

  const footer = html`<${Key} onPress=${close}>Cancel<//><${Key} kind="main" icon="mic" disabled=${!ready || full || busy || (as === "lead" && !lead)}
    why=${!ready ? "The agents are still getting ready" : busy ? "You are on a call already" : full ? "All lines are in use" : "Choose a lead first"} onPress=${start}>${wrong ? "Try again" : "Start talking"}<//>`;
  return html`<${Dialog} title="Talk to an agent" onClose=${close} footer=${footer}>
    ${(taken || (full && !wrong)) && html`<${Full} max=${max} camp=${camp} taken=${taken} onDone=${() => setWrong("")} />`}
    ${wrong && !taken && html`<p class="talk-note" role="alert"><${Icon} name="warn" />${wrong}</p>`}
    <p class="quiet-ink">You play the customer. The call is a real one: it shows on the floor, and ${agent.name} hears you as soon as the count is over.</p>
    <div class="field"><span class="label">Who calls you</span><div class="talk-who" role="group" aria-label="Who calls you">${agents.map((a) => { const v = voices.find((v) => v.id === a.voice); return html`<button type="button" key=${a.id} aria-pressed=${a === agent ? "true" : "false"} onClick=${() => setAgent(a.id)}>
      <b>${a.name}</b><span>${v ? `${v.gender === "female" ? "Female" : "Male"}, ${v.accent}` : ""}</span></button>`; })}</div></div>
    <${Choice} label="Whom do you play" value=${as} onChange=${setAs} options=${[["new", "Somebody new"], ["lead", "One of your leads"]]} />
    ${as === "new" ? html`<${Field} label="Your name in this call" placeholder="Alex" value=${name} onInput=${setName} maxlength="60" />` : html`<${Leads} lead=${lead} onPick=${setLead} />`}
    ${as === "lead" && html`<p class="quiet-ink">${agent.name} knows what is on this lead's record. Nothing you say changes it.</p>`}
    <p class="talk-phones"><${Icon} name="listen" />Use headphones, so that the microphone hears only you.</p><//>`;
}
