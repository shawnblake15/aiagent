// Loads a part of the app only when somebody opens it, together with its styles, and keeps a part that breaks from taking the rest with it.
//   Later({from: "./pages/leads.js", css: "leads", name: "default", quiet, ...props})     quiet: say nothing if it can't be shown
import { html, Component, useState, useLayoutEffect, Key } from "./parts.js";

const loaded = {}, sheets = {};
const sheet = (name) => new Promise((done) => {
  document.head.append((sheets[name] = Object.assign(document.createElement("link"), { rel: "stylesheet", href: `/static/css/${name}.css`, onload: done, onerror: done })));
});
export const load = (path, css) => (loaded[path] ||= Promise.all([import(path), css && sheet(css)]).then(([part]) => part, (e) => { delete loaded[path]; throw e; }));

const Sorry = ({ title, children }) => html`<div class="page"><div class="empty"><h2>${title}</h2><p>${children}</p><${Key} kind="main" onPress=${() => location.reload()}>Load it again<//></div></div>`;

export class Safely extends Component {
  constructor(props) { super(props); this.state = { broken: false }; }
  componentDidCatch(error) { console.error(error); this.setState({ broken: true }); }
  render({ children, quiet }) {
    return !this.state.broken ? children : quiet ? null : html`<${Sorry} title="This page could not be shown">Something in it went wrong. The calls are not affected.<//>`;
  }
}

export function Later({ from, css, name = "default", quiet, ...props }) {
  const [part, setPart] = useState(null), [failed, setFailed] = useState(false);
  useLayoutEffect(() => {
    load(from, css).then((m) => setPart(() => m[name]), (e) => { console.error(e); setFailed(true); });
    const link = sheets[css];                                 // parts share class names, so only the styles of what is on the screen may count
    if (link) link.media = "all";
    return () => { if (link) link.media = "not all"; };
  }, []);
  if (failed && !quiet) return html`<${Sorry} title="This page could not be loaded">Check that Switchboard is still running on its computer.<//>`;
  return part && html`<${Safely} quiet=${quiet}><${part} ...${props} /><//>`;
}
