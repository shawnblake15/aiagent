// Log in. Only seen from other computers: at the computer Switchboard runs on, the owner is always in.
import { html, useState, useEffect, useRef, api, connect, Field, Key } from "../parts.js";

export default function Login() {
  const [username, setUsername] = useState(""), [password, setPassword] = useState(""), [wrong, setWrong] = useState(""), [busy, setBusy] = useState(false), box = useRef(), start = useRef();
  useEffect(() => { start.current.focus(); }, []);
  const enter = async (e) => {
    e.preventDefault();
    if (busy) return;
    if (!username.trim() || !password) return setWrong("Enter your username and your password.");
    setBusy(true);
    setWrong("");
    try { await api("POST", "/api/login", { username: username.trim(), password }); connect(); }                // the page changes by itself once the connection is there
    catch (error) { setWrong(error.message === "Wrong username or password" ? "That username and password don't belong together. Try again." : error.message); setBusy(false); box.current.select(); }
  };
  return html`<main class="login"><svg class="cord" viewBox="0 0 1440 420" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <path d="M150 96 C 420 440, 1020 440, 1290 96" /><circle cx="150" cy="92" r="17" fill="var(--agent)" /><circle cx="1290" cy="92" r="17" fill="var(--customer)" /></svg>
    <form onSubmit=${enter}><div><h1>Switchboard</h1><p>Log in to take calls and see how the day is going.</p></div>
      <${Field} label="Username" value=${username} onInput=${setUsername} autocomplete="username" autocapitalize="none" spellcheck="false" inputRef=${start} />
      <${Field} label="Password" type="password" value=${password} onInput=${setPassword} inputRef=${box} wrong=${wrong} />
      <${Key} kind="main" type="submit" again aria-busy=${busy ? "true" : null}>Log in<//>
      <p class="help">No account, or forgot the password? Ask whoever runs Switchboard at your company.</p></form></main>`;
}
