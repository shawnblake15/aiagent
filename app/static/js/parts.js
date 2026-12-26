// Shared parts, so that every page looks and behaves the same. Import everything a page needs from here:
//   import { html, useState, use, api, Key, Field, Table } from "../parts.js";     (Preact, the store and the words come along)
//
//   Icon({name})                                        see ICONS below
//   Key({kind, icon, onPress, small, disabled, why, tip, again})   a button. kind: "plain" | "main" | "quiet" | "stop". It ignores presses for 0.7 s
//                                                       after its words changed, never acts twice on a double click (unless it has `again`, for minus
//                                                       and plus), waits while onPress's promise runs, and shows its error. `why` explains a key that
//                                                       can't be pressed.
//   HoldKey({onDone, icon, children})                   acts only when held for a second
//   Settle({of, children})                              every Key inside also waits after `of` (a string: what the list shows) has changed
//   Field({label, value, onInput(value), type, options, rows, hint, wrong, icon})    type: text, area, select, number, time, date, search, password, tel, email
//   Choice({label, value, options: [[value, words, tip?]], onChange})     one of a few      Switch({on, onChange, label, hint})    on or off
//   Table({columns: [{id, title, cell(row), n, sort, width}], rows, sort: "-score", onSort, onOpen(row), picked: Set, onPick(Set), empty, label})
//   Pager({page, size, total, onPage, one: "lead"})
//   Dialog({title, onClose, wide, footer, children})    await ask({title, text, yes: "Delete list", no, stop: true}) -> true or false
//   Menu({label, icon, kind, items: [{words, hint, icon, disabled, onPress}], up, left, note})
//   Clock({since, until})  a running time, 2:27         Ago({ts})  "2 min ago", kept up to date
//   Score({value, trend})  84 with an arrow             Spark({values, width, height, max, label})  a tiny line
//   Count({left, onCancel})  the 3-2-1 before a microphone opens; left is null while the browser asks for it        countdown(onTick, onDone) -> cancel
//   MicLevel()  how loud your own microphone is, while S.mine is set. Whoever has the microphone sends emit("mic", {mine, theirs}), 0..100
//   Empty({title, children})                            what a place without content says
//   Tips: put data-tip="words" on anything. Messages: say("Saved"), oops(error).
import { html, render, Component, createContext, useState, useReducer, useEffect, useLayoutEffect, useRef, useMemo, useCallback, useContext } from "../vendor/preact.js";
import { S, set, use, now, on, forget, say, oops } from "./store.js";
import { mmss, ago, num, count } from "./words.js";
export { html, render, Component, createContext, useState, useReducer, useEffect, useLayoutEffect, useRef, useMemo, useCallback, useContext };
export * from "./store.js";
export * from "./words.js";

/* ---------- Icons, drawn on a 20 by 20 grid ---------- */
const ICONS = {
  listen: '<path d="M3.6 12.4v-1.9a6.4 6.4 0 0 1 12.8 0v1.9"/><rect x="2.4" y="11.6" width="3.8" height="5.6" rx="1.5"/><rect x="13.8" y="11.6" width="3.8" height="5.6" rx="1.5"/>',
  whisper: '<path d="M4.2 3.6h11.6c1 0 1.7.7 1.7 1.7v6.4c0 1-.7 1.7-1.7 1.7H9.4L5.6 16.6v-3.2H4.2c-1 0-1.7-.7-1.7-1.7V5.3c0-1 .7-1.7 1.7-1.7z"/><path d="M6.9 8.5h.01M10 8.5h.01M13.1 8.5h.01" stroke-width="2.1"/>',
  mic: '<rect x="7.2" y="2.4" width="5.6" height="9.6" rx="2.8"/><path d="M4 9.6a6 6 0 0 0 12 0M10 15.6v2.2"/>',
  muted: '<path d="M12.8 9.2v-4a2.8 2.8 0 0 0-5.5-.8M7.2 7.4v1.8a2.8 2.8 0 0 0 4.3 2.4M4 9.6a6 6 0 0 0 9.4 4.9M16 9.6a6 6 0 0 1-.8 3M10 15.6v2.2M3 2.6l14 14.6"/>',
  hand: '<path d="M1.8 10h3.7"/><rect x="5.5" y="6.4" width="6" height="7.2" rx="1.7"/><path d="M11.5 10h3.2M17.6 4.4v11.2"/>',
  hang: '<path d="M2 11.4c4.7-4.2 11.3-4.2 16 0 .5.5.5 1.2.1 1.7l-1.2 1.5c-.4.5-1.1.6-1.6.2l-2-1.3c-.5-.3-.7-.8-.6-1.3l.2-1.3c-1.9-.5-3.9-.5-5.8 0l.2 1.3c.1.5-.1 1-.6 1.3l-2 1.3c-.5.4-1.2.3-1.6-.2l-1.2-1.5c-.4-.5-.4-1.2.1-1.7z"/>',
  phone: '<path d="M4.6 2.9l2-.6c.6-.2 1.2.1 1.4.7l.9 2.4c.2.5 0 1-.4 1.3L7.3 7.8a9.6 9.6 0 0 0 4.9 4.9l1.1-1.2c.3-.4.8-.6 1.3-.4l2.4.9c.6.2.9.8.7 1.4l-.6 2c-.2.6-.8 1.1-1.5 1.1A12.9 12.9 0 0 1 3.5 4.4c0-.7.5-1.3 1.1-1.5z"/>',
  back: '<path d="M7.5 4.5L3.5 8.5l4 4"/><path d="M3.8 8.5h8a4.2 4.2 0 0 1 0 8.4H8.5"/>',
  pause: '<path d="M7 5v10M13 5v10" stroke-width="2.6"/>', play: '<path d="M7 4.6v10.8L15.6 10z" fill="currentColor"/>', stop: '<rect x="5.2" y="5.2" width="9.6" height="9.6" rx="1.2" fill="currentColor"/>',
  sun: '<circle cx="10" cy="10" r="3.4"/><path d="M10 2.4v1.8M10 15.8v1.8M2.4 10h1.8M15.8 10h1.8M4.6 4.6l1.3 1.3M14.1 14.1l1.3 1.3M15.4 4.6l-1.3 1.3M5.9 14.1l-1.3 1.3"/>',
  moon: '<path d="M16.4 12.2A7 7 0 0 1 7.8 3.6a7 7 0 1 0 8.6 8.6z"/>',
  voice: '<path d="M2.5 10h1.6M6.4 6.4v7.2M9.6 3.8v12.4M12.8 6.8v6.4M16 9v2"/>',
  sound: '<path d="M3 7.8v4.4h2.7L9.6 15.5v-11L5.7 7.8z"/><path d="M12.6 7.2a4 4 0 0 1 0 5.6M15 4.8a7.4 7.4 0 0 1 0 10.4"/>', silent: '<path d="M3 7.8v4.4h2.7L9.6 15.5v-11L5.7 7.8z"/><path d="M13 8l4 4M17 8l-4 4"/>',
  close: '<path d="M5 5l10 10M15 5L5 15"/>', check: '<path d="M4 10.5l4 4 8-9"/>', plus: '<path d="M10 4v12M4 10h12"/>', minus: '<path d="M4 10h12"/>', more: '<path d="M4.5 10h.01M10 10h.01M15.5 10h.01" stroke-width="2.6"/>',
  up: '<path d="M10 16V4.5M5 9.5l5-5 5 5"/>', down: '<path d="M10 4v11.5M5 10.5l5 5 5-5"/>', left: '<path d="M12.5 4.5L7 10l5.5 5.5"/>', right: '<path d="M7.5 4.5L13 10l-5.5 5.5"/>', open: '<path d="M4.5 7.5L10 13l5.5-5.5"/>',
  search: '<circle cx="8.6" cy="8.6" r="5.4"/><path d="M12.7 12.7l4.3 4.3"/>', filter: '<path d="M3 5h14M5.6 10h8.8M8.2 15h3.6"/>', edit: '<path d="M3.5 16.5l.8-3.5L13.5 3.8a1.6 1.6 0 0 1 2.3 0l.4.4a1.6 1.6 0 0 1 0 2.3L7 15.7z"/>',
  trash: '<path d="M3.5 5.5h13M8 5.5V3.5h4v2M5 5.5l.8 11h8.4l.8-11M8.3 8.5v5M11.7 8.5v5"/>', copy: '<rect x="7" y="7" width="9.5" height="9.5" rx="1.5"/><path d="M13 7V5a1.5 1.5 0 0 0-1.5-1.5H5A1.5 1.5 0 0 0 3.5 5v6.5A1.5 1.5 0 0 0 5 13h2"/>',
  download: '<path d="M10 3v9.5M6 9l4 4 4-4M3.5 16.5h13"/>', upload: '<path d="M10 13V3.5M6 7l4-4 4 4M3.5 16.5h13"/>', calendar: '<rect x="3" y="4.5" width="14" height="12.5" rx="1.5"/><path d="M3 8.5h14M6.8 2.8v3M13.2 2.8v3"/>',
  time: '<circle cx="10" cy="10" r="7"/><path d="M10 6v4.3l2.8 1.7"/>', person: '<circle cx="10" cy="6.5" r="3.3"/><path d="M3.5 17c.6-3.6 3.2-5.3 6.5-5.3s5.9 1.7 6.5 5.3"/>', people: '<circle cx="7.5" cy="7" r="2.9"/><path d="M2 16.5c.5-3.2 2.7-4.7 5.5-4.7s5 1.5 5.5 4.7M12.5 4.3a2.9 2.9 0 0 1 0 5.4M15 12.2c1.6.7 2.7 2.1 3 4.3"/>',
  desk: '<path d="M10 3.2a5 5 0 0 0-5 5c0 4.5-1.6 5.8-1.6 5.8h13.2S15 12.7 15 8.2a5 5 0 0 0-5-5zM8.4 16.6a1.7 1.7 0 0 0 3.2 0"/>', note: '<path d="M4 3.5h12v9.5l-3.5 3.5H4z"/><path d="M12.5 16.5V13H16M7 7.5h6M7 10.5h3.5"/>',
  warn: '<path d="M10 3.3l7.3 12.9H2.7z"/><path d="M10 8.3v3.6M10 14h.01"/>', gear: '<circle cx="10" cy="10" r="2.6"/><path d="M10 2.5v2.2M10 15.3v2.2M2.5 10h2.2M15.3 10h2.2M4.7 4.7l1.6 1.6M13.7 13.7l1.6 1.6M15.3 4.7l-1.6 1.6M6.3 13.7l-1.6 1.6"/>',
};
export const Icon = ({ name }) => html`<svg class="i" viewBox="0 0 20 20" aria-hidden="true" dangerouslySetInnerHTML=${{ __html: ICONS[name] || "" }} />`;

/* ---------- Keys ---------- */
const SETTLE = 700;                  // ms. Long enough to notice that something else is under the pointer now
const Around = createContext(null);
/** Remembers when `what` last changed. The first look doesn't count. */
function useChanged(what) {
  const seen = useRef({ what, at: -SETTLE }).current;
  if (seen.what !== what) { seen.what = what; seen.at = performance.now(); }
  return seen;
}
export function Settle({ of, children }) {
  const above = useContext(Around), mine = useChanged(of);
  mine.above = above;
  return html`<${Around.Provider} value=${mine}>${children}<//>`;
}
/** A function that says whether a press counts now: not right after `what`, or a list around it, has changed. */
export function useSettled(what) {
  const around = useContext(Around), own = useChanged(what);
  return useCallback(() => {
    let at = own.at;
    for (let a = around; a; a = a.above) at = Math.max(at, a.at);
    if (performance.now() - at >= SETTLE) return true;
    say("That just changed. Press again if you still mean it.");
    return false;
  }, [around]);
}

const wordsOf = (kids) => [kids].flat(9).map((k) => (typeof k === "string" || typeof k === "number" ? k : k?.props ? wordsOf(k.props.children) : "")).join("");

export function Key({ kind = "plain", icon, onPress, small, disabled = false, why, tip, again, class: cls = "", children, keyRef, type = "button", ...rest }) {
  const [busy, setBusy] = useState(false), pressed = useRef(-1000), settled = useSettled(wordsOf(children) + icon), here = useRef(true);
  useEffect(() => () => { here.current = false; }, []);
  const press = async (e) => {
    if (type !== "submit") e.preventDefault();
    if (disabled || busy) { e.preventDefault(); return; }
    if (!again && (e.detail > 1 || performance.now() - pressed.current < 400)) return;        // the second half of a double click, even if the first was on another key
    if (!settled()) return;
    pressed.current = performance.now();
    const going = onPress?.(e);
    if (typeof going?.then !== "function") return;
    setBusy(true);
    try { await going; } catch (error) { oops(error); }
    if (here.current) setBusy(false);
  };
  const square = icon && children == null;
  return html`<button type=${type} ref=${keyRef} class=${`key ${kind} ${small ? "small" : ""} ${square ? "square" : ""} ${cls}`} onClick=${press}
    aria-disabled=${disabled ? "true" : null} aria-busy=${busy ? "true" : null} data-tip=${(disabled && why) || tip} aria-label=${square ? tip : null} ...${rest}>
    ${icon && html`<${Icon} name=${icon} />`}${children != null && html`<span>${children}</span>`}</button>`;
}

export function HoldKey({ onDone, icon = "hang", disabled = false, small, why, class: cls = "", children = "Hold to hang up", label, ...rest }) {
  const [state, setState] = useState(""), fill = useRef(), run = useRef(null), back = useRef(0);
  const settled = useSettled(wordsOf(children));
  useEffect(() => () => { clearTimeout(back.current); run.current?.cancel(); }, []);
  const start = () => {
    if (disabled || run.current || !settled()) return;
    clearTimeout(back.current);
    setState("held");
    run.current = fill.current.animate([{ transform: "scaleX(0)" }, { transform: "scaleX(1)" }], { duration: 950, fill: "forwards" });
    run.current.onfinish = async () => {
      run.current.cancel();
      run.current = null;
      setState("");
      try { await onDone(); } catch (error) { oops(error); }
    };
  };
  const stop = () => {
    if (!run.current) return;
    run.current.onfinish = null;
    run.current.cancel();
    run.current = null;
    setState("early");
    back.current = setTimeout(() => setState(""), 1700);
  };
  const key = (e) => { if ((e.key === "Enter" || e.key === " ") && !e.repeat) { e.preventDefault(); start(); } else if (e.key === "Escape" && run.current) { e.stopPropagation(); stop(); } };
  return html`<button type="button" class=${`key hold ${small ? "small" : ""} ${state} ${cls}`} aria-disabled=${disabled ? "true" : null} data-tip=${disabled ? why : null} aria-label=${label}
    onPointerDown=${(e) => { if (e.button === 0) { e.target.setPointerCapture?.(e.pointerId); start(); } }} onPointerUp=${stop} onPointerCancel=${stop} onBlur=${stop} onKeyDown=${key} onKeyUp=${stop}
    onClick=${(e) => e.preventDefault()} onContextMenu=${(e) => e.preventDefault()} ...${rest}>
    <span class="fill" ref=${fill}></span><${Icon} name=${icon} /><span role="status">${state === "early" ? "Keep holding" : children}</span></button>`;
}

/* ---------- Fields ---------- */
let ids = 0;
export const useId = (given) => useMemo(() => given || "f" + ++ids, [given]);

export function Field({ label, value, onInput, type = "text", options = [], rows = 4, hint, wrong, icon, id, class: cls = "", inputRef, ...rest }) {
  const at = useId(id), about = [hint && at + "-hint", wrong && at + "-wrong"].filter(Boolean).join(" ") || null;
  const same = { id: at, ref: inputRef, class: "input", value: value ?? "", "aria-describedby": about, "aria-invalid": wrong ? "true" : null, onInput: (e) => onInput?.(e.target.value, e), ...rest };
  const input = type === "area" ? html`<textarea rows=${rows} ...${same}></textarea>`
    : type === "select" ? html`<select ...${same}>${options.map((o) => { const [v, words] = Array.isArray(o) ? o : [o, o]; return html`<option value=${v} selected=${String(v) === String(value ?? "")}>${words}</option>`; })}</select>`
    : html`<input type=${type} autocomplete=${type === "password" ? "current-password" : "off"} ...${same} />`;
  return html`<div class=${"field " + cls}>
    ${label && html`<label for=${at}>${label}</label>`}
    ${icon ? html`<span class="input-wrap"><${Icon} name=${icon} />${input}</span>` : input}
    ${hint && html`<span class="hint" id=${at + "-hint"}>${hint}</span>`}${wrong && html`<span class="wrong" id=${at + "-wrong"} role="alert">${wrong}</span>`}</div>`;
}

export function Choice({ label, hideLabel, value, options, onChange, disabled }) {
  const box = useRef(), at = options.findIndex(([v]) => v === value);
  const move = (e) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    e.stopPropagation();
    const next = (Math.max(0, at) + step + options.length) % options.length;
    onChange(options[next][0]);
    box.current.children[next].focus();
  };
  return html`<div class="field">${label && !hideLabel && html`<span class="label">${label}</span>`}
    <div class="choice" role="radiogroup" aria-label=${label} ref=${box} onKeyDown=${move}>${options.map(([v, words, tip], i) => html`
      <button type="button" role="radio" aria-checked=${v === value ? "true" : "false"} tabindex=${i === Math.max(0, at) ? 0 : -1} disabled=${disabled} data-tip=${tip} onClick=${() => v !== value && onChange(v)}>${words}</button>`)}</div></div>`;
}

export const Switch = ({ on: is, onChange, label, hint, disabled }) => html`<button type="button" class="switch" role="switch" aria-checked=${is ? "true" : "false"} disabled=${disabled} onClick=${() => onChange(!is)}>
  <span class="slot"></span><span><b>${label}</b>${hint && html`<small>${hint}</small>`}</span></button>`;

/* ---------- Tables ---------- */
export function Table({ columns, rows, keyOf = (r) => r.id, sort = "", onSort, onOpen, picked, onPick, empty, label }) {
  const all = picked && rows.length > 0 && rows.every((r) => picked.has(keyOf(r)));
  const last = useRef(null);
  const toggle = (row, e) => {                                // Shift chooses everything in between
    const next = new Set(picked), k = keyOf(row), yes = !next.has(k), from = rows.findIndex((r) => keyOf(r) === last.current), to = rows.indexOf(row);
    const range = e.shiftKey && from >= 0 ? rows.slice(Math.min(from, to), Math.max(from, to) + 1) : [row];
    for (const r of range) yes ? next.add(keyOf(r)) : next.delete(keyOf(r));
    last.current = k;
    onPick(next);
  };
  const pickAll = () => { const next = new Set(picked); for (const r of rows) all ? next.delete(keyOf(r)) : next.add(keyOf(r)); onPick(next); };
  if (!rows.length && empty) return empty;
  return html`<div class="table-box"><table class="table" aria-label=${label}><thead><tr>
    ${picked && html`<th class="pick"><input type="checkbox" checked=${all} aria-label="Choose everything on this page" onChange=${pickAll} /></th>`}
    ${columns.map((c) => { const mine = sort.replace("-", "") === c.id, falling = sort[0] === "-"; return html`<th class=${c.n ? "n" : ""} style=${c.width ? { width: c.width } : null} aria-sort=${mine ? (falling ? "descending" : "ascending") : null}>
      ${c.sort && onSort ? html`<button type="button" onClick=${() => onSort(mine ? (falling ? c.id : "-" + c.id) : (c.n ? "-" : "") + c.id)}>${c.title}${mine && html`<${Icon} name=${falling ? "down" : "up"} />`}</button>` : c.title}</th>`; })}</tr></thead>
    <tbody>${rows.map((row) => html`<tr key=${keyOf(row)} class=${onOpen ? "can" : ""} tabindex=${onOpen ? 0 : null} aria-selected=${picked?.has(keyOf(row)) ? "true" : null}
      onClick=${(e) => { if (onOpen && !e.target.closest("button, a, input, select, .pick")) onOpen(row); }} onKeyDown=${(e) => { if (onOpen && e.key === "Enter" && e.target === e.currentTarget) onOpen(row); }}>
      ${picked && html`<td class="pick"><input type="checkbox" checked=${picked.has(keyOf(row))} aria-label="Choose this one" onClick=${(e) => toggle(row, e)} /></td>`}
      ${columns.map((c) => html`<td class=${c.n ? "n" : ""}>${c.cell ? c.cell(row) : row[c.id]}</td>`)}</tr>`)}</tbody></table></div>`;
}

export function Pager({ page, size, total, onPage, one = "row", many }) {
  if (!total) return null;
  const from = (page - 1) * size + 1, to = Math.min(total, page * size);
  return html`<nav class="pager" aria-label="Pages"><span>${total <= size ? count(total, one, many) : `${num(from)} to ${num(to)} of ${count(total, one, many)}`}</span>
    ${total > size && html`<span class="push"></span><${Key} small kind="quiet" icon="left" tip="Previous page" disabled=${page <= 1} onPress=${() => onPage(page - 1)} />
      <span>Page ${num(page)} of ${num(Math.ceil(total / size))}</span><${Key} small kind="quiet" icon="right" tip="Next page" disabled=${to >= total} onPress=${() => onPage(page + 1)} />`}</nav>`;
}

/* ---------- Dialogs and menus ---------- */
export function Dialog({ title, onClose, wide, footer, children }) {
  const box = useRef();
  useLayoutEffect(() => {
    const d = box.current, before = document.activeElement;
    d.showModal();
    d.querySelector("[autofocus], .inside input, .inside textarea, .inside select, footer .main, footer .key")?.focus();
    return () => { d.close(); before?.focus?.({ preventScroll: true }); };
  }, []);
  const id = useId();
  return html`<dialog class=${"box" + (wide ? " wide" : "")} ref=${box} aria-labelledby=${id} onCancel=${(e) => { e.preventDefault(); onClose(); }}>
    <header><h2 id=${id}>${title}</h2><${Key} kind="quiet" icon="close" tip="Close" onPress=${onClose} /></header>
    <div class="inside">${children}</div>${footer && html`<footer>${footer}</footer>`}</dialog>`;
}

/** Asks before something that can't be undone. Resolves to true or false. */
export const ask = (question) => new Promise((answer) => { set({ question: { ...question, answer: (yes) => { set({ question: null }); answer(yes); } } }); });
export function Question() {
  const q = use((s) => s.question);
  return q ? html`<${Dialog} title=${q.title} onClose=${() => q.answer(false)} footer=${html`<${Key} onPress=${() => q.answer(false)}>${q.no || "Cancel"}<//>
    <${Key} kind=${q.stop ? "stop" : "main"} onPress=${() => q.answer(true)}>${q.yes}<//>`}><p class="quiet-ink">${q.text}</p><//>` : null;
}

export function Menu({ label, icon, kind = "plain", items, up, left, note, small, big, disabled, why, tip, class: cls = "", children }) {
  const [open, setOpen] = useState(false), box = useRef(), key = useRef();
  const shut = (focus) => { setOpen(false); if (focus) key.current?.focus({ preventScroll: true }); };
  useEffect(() => {
    if (!open) return;
    box.current.querySelector(".menu-list button:not([aria-disabled]), .menu-list a")?.focus();
    const away = (e) => { if (!box.current?.contains(e.target)) shut(); };
    document.addEventListener("pointerdown", away, true);
    return () => document.removeEventListener("pointerdown", away, true);
  }, [open]);
  const keys = (e) => {
    if (!open) return;
    if (e.key === "Escape") { e.stopPropagation(); shut(true); }
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    e.stopPropagation();
    const all = [...box.current.querySelectorAll(".menu-list button, .menu-list a")];
    all[(all.indexOf(document.activeElement) + step + all.length) % all.length]?.focus();
  };
  const settled = useSettled(open ? items.map((i) => i.words + (i.disabled ? "-" : "")).join() : "");
  const pick = async (item) => {
    if (item.disabled || !settled()) return;
    shut(true);
    try { await item.onPress(); } catch (error) { oops(error); }
  };
  return html`<div class=${"menu " + cls} ref=${box} onKeyDown=${keys} onFocusOut=${(e) => { if (open && e.relatedTarget && !box.current.contains(e.relatedTarget)) shut(); }}>
    <${Key} kind=${kind} icon=${icon} small=${small} class=${big ? "big" : ""} disabled=${disabled} why=${why} tip=${open ? null : tip} keyRef=${key} aria-haspopup="menu" aria-expanded=${open ? "true" : "false"} onPress=${() => setOpen(!open)}>${children ?? label}<//>
    ${open && html`<div class=${`menu-list ${up ? "up" : ""} ${left ? "left" : ""}`} role="menu" aria-label=${label || tip}>${note && html`<p>${note}</p>`}
      ${items.map((i) => (i.href ? html`<a role="menuitem" href=${i.href} onClick=${() => shut()}>${i.icon && html`<${Icon} name=${i.icon} />`}${i.words}</a>`
        : html`<button type="button" role="menuitem" aria-disabled=${i.disabled ? "true" : null} onClick=${() => pick(i)}>${i.icon && html`<${Icon} name=${i.icon} />`}${i.words}${i.hint && html`<small>${i.hint}</small>`}</button>`))}</div>`}</div>`;
}

/* ---------- Things that keep themselves up to date ---------- */
// One timer for every running time on the page. It writes only when the words change, and nothing at all while the tab is hidden or the connection is lost.
const ticking = new Set();
const tick = () => { if (S.online && !document.hidden) for (const fn of ticking) fn(); };
setInterval(tick, 250);
document.addEventListener("visibilitychange", tick);
/** Calls fn four times a second while the component is there. */
export function useTick(fn) {
  const latest = useRef();
  latest.current = fn;
  useLayoutEffect(() => { const f = () => latest.current(); ticking.add(f); return () => ticking.delete(f); }, []);
}
/** Keeps the text of one element up to date without rendering anything: put the returned ref on it. */
export const useText = (words) => {
  const at = useRef(), shown = useRef();
  const write = () => { const t = words(), el = at.current; if (t === shown.current || !el) return; shown.current = t; if (el.firstChild) el.firstChild.data = t; else el.textContent = t; };
  useTick(write);
  useLayoutEffect(write);
  return at;
};
export function Clock({ since, until, class: cls }) {
  return html`<span class=${cls} ref=${useText(() => mmss((until ?? now()) - since))}></span>`;
}
export const Ago = ({ ts }) => html`<span ref=${useText(() => ago(ts))} data-tip=${new Date(ts * 1000).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" })}></span>`;

/* ---------- Small pictures ---------- */
export const Score = ({ value, trend = 0, class: cls = "" }) => (value == null ? null : html`<span class=${"score " + cls} aria-label=${`Interest ${value}${trend > 0 ? ", rising" : trend < 0 ? ", falling" : ""}`}>${value}${trend !== 0 && html`<${Icon} name=${trend > 0 ? "up" : "down"} />`}</span>`);

export function Spark({ values, width = 92, height = 26, max, label }) {
  if (values.length < 2) return null;
  const top = max ?? Math.max(1, ...values), x = (i) => 2 + (i / (values.length - 1)) * (width - 6), y = (v) => height - 3 - (v / top) * (height - 6);
  return html`<svg class="spark" width=${width} height=${height} role="img" aria-label=${label}><polyline points=${values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ")} fill="none" stroke="var(--ink-2)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
    <circle cx=${x(values.length - 1)} cy=${y(values.at(-1))} r="3" fill="var(--ink)" /></svg>`;
}

/* ---------- Before a microphone opens ---------- */
/** 3, 2, 1. Calls onTick(3), onTick(2), onTick(1), then onDone(). Returns a function that calls it off. */
export function countdown(onTick, onDone) {
  let left = 3;
  onTick(left);
  const timer = setInterval(() => { left--; if (left > 0) return onTick(left); clearInterval(timer); onDone(); }, 800);
  return () => clearInterval(timer);
}
export const Count = ({ left, onCancel, small = true, children }) => html`<span class="count321" role="timer" aria-live="assertive"><span class="n" key=${left}>${left ?? html`<${Icon} name="mic" />`}</span>${children}<${Key} small=${small} onPress=${onCancel}>Cancel<//></span>`;

export function MicLevel() {
  const bar = useRef();
  useEffect(() => on("mic", ({ mine }) => { if (bar.current) bar.current.style.transform = `scaleX(${Math.max(0.02, (mine / 100) ** 1.4)})`; }), []);
  return html`<span class="miclevel" role="img" aria-label="How loud your microphone is"><i ref=${bar}></i></span>`;
}

/* ---------- Messages, tips, and places without content ---------- */
export const Toasts = () => html`<div class="toasts" aria-live="polite">${use((s) => s.toasts).map((t) => html`<div key=${t.id} class=${"toast" + (t.wrong ? " wrong" : "")} role=${t.wrong ? "alert" : "status"}>
  <span>${t.text}</span>${t.action && html`<button type="button" onClick=${() => { forget(t.id); t.action.onPress(); }}>${t.action.label}</button>`}</div>`)}</div>`;

export const Empty = ({ title, children }) => html`<div class="empty"><h2>${title}</h2>${children}</div>`;

/** One tip for the whole page, for anything with data-tip. main.js starts it. */
export function startTips() {
  const box = document.body.appendChild(Object.assign(document.createElement("div"), { id: "tip", role: "tooltip" }));
  let timer, at = null;
  const hide = () => { clearTimeout(timer); at = null; box.className = ""; };
  const show = (el) => {
    box.textContent = el.dataset.tip;
    const r = el.getBoundingClientRect(), w = box.offsetWidth, h = box.offsetHeight, above = r.top - h - 8;
    box.style.transform = `translate(${Math.round(Math.max(6, Math.min(innerWidth - w - 6, r.left + r.width / 2 - w / 2)))}px, ${Math.round(above > 4 ? above : r.bottom + 8)}px)`;
    box.className = "on";
  };
  const look = (e, wait) => {
    const el = e.target.closest?.("[data-tip]");
    if (el === at) return;
    const quick = box.className === "on";
    hide();
    const tip = el?.dataset.tip, words = el?.lastElementChild;
    if (!tip || (words?.textContent === tip && words.offsetWidth > 1)) return;         // it already says so itself
    at = el;
    timer = setTimeout(() => el.isConnected && el.dataset.tip && show(el), quick ? 0 : wait);
  };
  document.addEventListener("pointerover", (e) => e.pointerType !== "touch" && look(e, 380));
  document.addEventListener("focusin", (e) => e.target.matches?.(":focus-visible") && look(e, 380));
  for (const ev of ["pointerdown", "keydown", "scroll", "focusout"]) document.addEventListener(ev, hide, true);
}
