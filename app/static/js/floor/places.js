// Where every call sits. A call keeps its place until it ends. Then the place shows what came out of it, until the next call takes it.
// Nothing moves that somebody could be pointing at. A call that finds no free place beside its agent's other calls waits a moment while it
// is still dialing, then borrows one from a neighbour; only a free place at the border between two agents changes sides.
let keys = 0;

/** places: [{key, home: agent id, call: call id or null, free: since when it is free, or null}], in the order they are shown.
 *  calls: [{id, agent, live, since}], order: agent ids from top to bottom, seen(place): its result has been shown long enough, away: nobody points at the rows. */
export function arrange(places, { calls, lines, order, seen, away, t }) {
  const here = new Set(calls.map((c) => c.id)), all = places.map((p) => ({ ...p })), want = Math.max(lines, calls.length);
  for (const p of all) if (p.free == null && !here.has(p.call)) p.free = t;
  for (const p of all) if (p.free != null && p.call && t - p.free > 240) p.call = null;          // old news
  const seated = new Set(all.filter((p) => p.free == null).map((p) => p.call));
  const range = (home) => [all.findIndex((p) => p.home === home), all.findLastIndex((p) => p.home === home)];
  const add = (home) => {
    const [, last] = range(home), rank = order.indexOf(home), after = all.findLastIndex((p) => order.indexOf(p.home) < rank);
    const p = { key: ++keys, home, call: null, free: t };
    all.splice((last < 0 ? after : last) + 1, 0, p);
    return p;
  };
  const borrow = (home, open) => {
    const [first, last] = range(home);
    if (first < 0) return null;
    const edge = open.find((p) => (p === all[first - 1] || p === all[last + 1]) && all.filter((q) => q.home === p.home).length > 1);
    if (edge) { edge.home = home; return edge; }
    const far = (p) => { const i = all.indexOf(p); return i < first ? first - i : i - last; };
    return open.sort((a, b) => far(a) - far(b))[0];
  };
  for (const c of calls) {
    if (seated.has(c.id)) continue;
    const open = all.filter((p) => p.free != null && (c.live || !p.call || seen(p)));
    const p = open.filter((p) => p.home === c.agent).sort((a, b) => a.free - b.free)[0] || (all.length < want && add(c.agent))
      || ((c.live || t - c.since > 10) && borrow(c.agent, open)) || (c.live && add(c.agent));
    if (p) { p.call = c.id; p.free = null; }                  // otherwise it waits: it is still dialing, and the last results want to be read
  }
  while (all.length < want && order.length) add(order.map((id) => [id, all.filter((p) => p.home === id).length]).sort((a, b) => a[1] - b[1])[0][0]);
  if (away) for (let i = all.length - 1; i >= 0 && all.length > want; i--) if (all[i].free != null && (!all[i].call || seen(all[i]))) all.splice(i, 1);
  return all;
}

/** Whether two arrangements look the same. */
export const alike = (a, b) => a.length === b.length && a.every((p, i) => p.key === b[i].key && p.home === b[i].home && p.call === b[i].call && p.free === b[i].free);
