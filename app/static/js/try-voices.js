import { talk } from "./audio.js";

const byId = (id) => document.getElementById(id);
const choices = [...document.querySelectorAll(".voice")];
const pick = byId("pick"), chat = byId("chat"), title = byId("title"), hint = byId("hint");
const status = byId("status"), notice = byId("notice"), mute = byId("mute"), end = byId("end");
const other = byId("other"), self = byId("self"), stop = byId("stop"), confirm = byId("confirm");
const cancel = byId("cancel"), stopNow = byId("stopNow"), defaultHint = hint.textContent;
let phase = "idle", line, muted = false, selected, timer, poll = 0;
let available = false, idle = false, agents = [];

// Each voice has a distinct silhouette. In the chat the heights follow the actual audio.
const shapes = [
  [6,11,18,34,17,46,79,62,40,26,52,98,69,84,41,20,31,18,45,59,38,19,11,6],
  [6,17,10,29,51,66,33,21,31,18,39,54,83,66,100,52,28,53,38,22,15,26,11,6],
];
function bars(el, shape) {
  const wave = el.querySelector(".wave");
  wave.replaceChildren(...shape.map((height) => {
    const bar = document.createElement("i");
    bar.style.setProperty("--amp", height + "%");
    return bar;
  }));
}
choices.forEach((button, i) => bars(button, shapes[i]));
bars(self, shapes[0].slice().reverse());

function deepLink() {
  selected = choices.find((b) => b.dataset.name.toLowerCase() === location.hash.slice(1).toLowerCase()) || choices[0];
  if (phase === "idle") selected.focus();
}
deepLink();
addEventListener("hashchange", deepLink);

function badge(message, good = false) {
  if (status.textContent !== message) status.textContent = message;
  status.classList.toggle("ok", good);
}
function agentFor(button) {
  const name = button.dataset.name;
  return agents.find((a) => a.name === name && a.voice === name);
}
function buttons() {
  for (const button of choices) button.disabled = phase !== "idle" || !available || !agentFor(button);
  stop.disabled = phase !== "idle" || !idle;
  stopNow.disabled = phase !== "confirm" || !idle;
  if (phase === "idle" && document.activeElement === document.body && available) {
    (choices.find((b) => b === selected && !b.disabled) || choices.find((b) => !b.disabled))?.focus();
  }
}
async function refresh() {
  clearTimeout(timer);
  const request = ++poll;
  try {
    const response = await fetch("/api/state", { cache: "no-store" });
    if (!response.ok) throw new Error();
    const state = await response.json();
    if (request !== poll) return;
    agents = state.agents || [];
    const health = state.health || {};
    idle = !(state.live?.length || state.dialing?.length || health.lines?.live || health.lines?.dialing);
    const voice = health.services?.find((s) => s.name === "voice");
    const brain = health.services?.find((s) => s.name === "brain");
    byId("voiceEngine").textContent = voice ? " · " + voice.label : "";
    byId("brain").textContent = brain?.up ? " · " + brain.label : "";
    byId("attribution").textContent = health.voice_engine === "drama3" ? "Built with Fish Audio" : "";
    const natural = health.voice === "natural" && voice?.up;
    available = idle && state.ready && natural && choices.some(agentFor);
    if (!idle) badge("Another chat is active");
    else if (!state.ready) badge("Loading models…");
    else if (!natural) badge("Waiting for " + (voice?.label || "the voice model") + "…");
    else if (!available) badge("No test voices found");
    else badge("Ready", true);
  } catch {
    if (request !== poll) return;
    idle = available = false;
    badge("Server unavailable · retrying…");
  }
  buttons();
  timer = setTimeout(refresh, available ? 2500 : 1000);
}
function pauseCheck() {
  clearTimeout(timer);
  poll++;
  idle = available = false;
  buttons();
}
function home(message = "") {
  phase = "idle";
  line = null;
  pick.hidden = stop.hidden = false;
  chat.hidden = confirm.hidden = true;
  title.textContent = "Choose a voice";
  hint.textContent = defaultHint;
  notice.textContent = message;
  badge("Checking availability…");
  pauseCheck();
  refresh();
}

function meter(side, level, silent) {
  const now = performance.now();
  if (level > 20) side.lastSound = now;
  const speaking = !silent && now - side.lastSound < 210;
  side.style.setProperty("--level", Math.max(.12, level / 80));
  side.classList.toggle("speaking", speaking);
  const label = side.querySelector("span");
  const words = silent ? "Muted" : speaking ? "Speaking" : "Listening";
  if (label.textContent !== words) label.textContent = words;
}
function levels(mine, theirs) {
  meter(self, muted ? 0 : mine, muted);
  meter(other, theirs, false);
}
function setMute(on) {
  muted = on;
  mute.textContent = muted ? "Unmute" : "Mute";
  mute.setAttribute("aria-pressed", String(muted));
  line?.mute(on);
}
async function start(button) {
  if (phase !== "idle" || button.disabled) return;
  selected = button;
  const agent = agentFor(button);
  phase = "starting";
  pauseCheck();
  stop.hidden = pick.hidden = true;
  title.textContent = "Connecting to " + agent.name;
  hint.textContent = "Choose Allow if the browser asks to use your microphone.";
  notice.textContent = "";
  badge("Connecting…");
  other.className = "side " + agent.voice.toLowerCase();
  other.querySelector("b").textContent = agent.name;
  bars(other, shapes[choices.indexOf(button)]);
  self.lastSound = other.lastSound = -Infinity;
  setMute(false);
  levels(0, 0);
  try {
    line = await talk({ agentId: agent.id }, {
      onLevel: levels,
      onTrouble: (message) => { notice.textContent = message; },
      onEnded: (reason) => home(reason === "You hung up" ? "" : reason?.replace("The agent", agent.name)),
    });
    phase = "chat";
    title.textContent = "Talking to " + agent.name;
    hint.textContent = "Speak normally. You can interrupt at any time.";
    badge("Live", true);
    chat.hidden = false;
    mute.focus();
  } catch (error) {
    home(error.message || "Couldn’t start the chat. Check your microphone and try again.");
  }
}
for (const button of choices) button.onclick = () => start(button);
mute.onclick = () => setMute(!muted);
end.onclick = () => line?.hangup();
addEventListener("pagehide", () => line?.hangup());

stop.onclick = () => {
  if (phase !== "idle" || !idle) return;
  phase = "confirm";
  pick.hidden = stop.hidden = true;
  confirm.hidden = false;
  notice.textContent = "";
  title.textContent = "Stop the local server?";
  hint.textContent = "This unloads the models. You’ll need to restart the test to talk again.";
  buttons();
  cancel.focus();
  refresh();
};
cancel.onclick = () => home();
stopNow.onclick = async () => {
  if (phase !== "confirm" || !idle) return;
  phase = "stopping";
  pauseCheck();
  confirm.hidden = true;
  badge("Stopping…");
  try {
    const response = await fetch("/api/stop-voice-test", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
    });
    if (!response.ok) throw new Error();
    phase = "stopped";
    badge("Offline");
    title.textContent = "Test finished";
    hint.textContent = "The local server is shutting down. You can close this tab.";
  } catch {
    home("Couldn’t confirm shutdown. Check for an active chat before trying again.");
  }
};

// Native buttons handle Enter, Space and the remote’s OK key. Move between rows with up and down.
addEventListener("keydown", (event) => {
  if (event.altKey || event.ctrlKey || event.metaKey) return;
  const key = event.key;
  if (event.repeat && (key === "Enter" || key === " ")) return event.preventDefault();
  if (key === "Escape") {
    if (phase === "confirm") home();
    else if (phase === "chat") line.hangup();
    return;
  }
  if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(key)) return;
  const row = phase === "idle" ? choices : phase === "chat" ? [mute, end] : phase === "confirm" ? [cancel, stopNow] : [];
  const enabled = row.filter((b) => !b.disabled);
  if (!row.length) return;
  event.preventDefault();
  const current = document.activeElement;
  const index = enabled.indexOf(current);
  const step = key === "ArrowLeft" || key === "ArrowUp" ? -1 : 1;
  if (phase === "idle" && current === stop) (enabled.includes(selected) ? selected : enabled[0])?.focus();
  else if (phase === "idle" && key === "ArrowDown" && !stop.disabled &&
           (getComputedStyle(pick).flexDirection === "row" || index === enabled.length - 1)) stop.focus();
  else if (enabled.length) enabled[(index + step + enabled.length) % enabled.length].focus();
});
choices.forEach((button) => button.onfocus = () => { selected = button; });
refresh();
