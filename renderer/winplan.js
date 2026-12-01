// Which window shape she needs, and in what order to change it, so she never shrinks, jumps or gets cut off.
// Shapes (sizes are decided in main.js; all share the bottom-right corner):
//   stand  - tall and narrow (awake)
//   square - as wide as the screen is tall: lying down and getting up happen in here, at the same size as standing
//   sleep  - the square's width, but low: asleep, lying along the bottom of the screen
// Pure logic, unit-tested in tests/test_winplan.mjs.

/** anim: the clipcore Animator. */
export function wantedWindow(anim) {
  if (!anim) return 'stand';
  if (anim.seq && (anim.seq.chain === 'sleep' || anim.seq.then === 'sleep')) return 'square';   // lying down / getting up
  if (!anim.seq && anim.posture.name === 'sleep') return 'sleep';
  return 'stand';
}

export class WindowPlanner {
  constructor({ minWait = 0.4, maxWait = 3 } = {}) {
    this.mode = 'stand';             // the shape the window has (or has been asked to take)
    this.prep = null;                // {to, since}: moving her into the part of the window that will remain
    this.minWait = minWait; this.maxWait = maxWait;
  }
  /**
   * Call every frame. wanted = wantedWindow(anim); settled = the camera has arrived where it was asked to frame her.
   * Returns {frameFor, change}:
   *   frameFor - frame her inside where this shape will be (null = the whole window)
   *   change   - ask for this window shape now
   * Growing happens at once (the camera keeps her on the same pixels); shrinking only after she has been moved into the
   * part that remains. stand <-> sleep always goes through the square.
   */
  step(now, wanted, settled) {
    if (wanted === this.mode) { this.prep = null; return { frameFor: null, change: null }; }
    const next = this.mode !== 'square' && wanted !== 'square' ? 'square' : wanted;
    if (next === 'square') { this.prep = null; this.mode = 'square'; return { frameFor: null, change: 'square' }; }
    if (!this.prep || this.prep.to !== next) this.prep = { to: next, since: now };
    const waited = now - this.prep.since;
    if ((settled && waited >= this.minWait) || waited >= this.maxWait) {
      this.prep = null; this.mode = next; return { frameFor: null, change: next };
    }
    return { frameFor: next, change: null };
  }
}
