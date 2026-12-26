// One beat for everything that is drawn on the floor, so that the cords and the tape share a frame: at most 30 times a second, four times
// with reduced motion, and never while the page is hidden. A drawing that fails doesn't stop the others.
//   onBeat((dt, ms) => ...) -> off
export const calm = matchMedia("(prefers-reduced-motion: reduce)");
const jobs = new Set();
let last = 0, going = false;
function beat(ms) {
  if (ms - last < 30) return void requestAnimationFrame(beat);           // not yet: a screen faster than 60 Hz
  const dt = Math.min(0.2, (ms - last) / 1000);
  last = ms;
  for (const job of jobs) try { job(dt, ms); } catch (error) { reportError(error); }
  if ((going = jobs.size > 0)) setTimeout(requestAnimationFrame, Math.max(1, (calm.matches ? 233 : 33) - (performance.now() - ms)), beat);
}
export function onBeat(job) {
  jobs.add(job);
  if (!going) going = !!requestAnimationFrame(beat);
  return () => jobs.delete(job);
}
