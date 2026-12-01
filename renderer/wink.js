// Winks: one eye closes for a moment (VRM expressions blinkLeft / blinkRight), with a slight head tilt to that side.
// Pure logic (no three.js), unit-tested in tests/test_wink.mjs; avatar.js applies it to the model.

export const WINK_TIMING = { close: 0.11, hold: 0.32, open: 0.24 };      // seconds: quick to close, held, softer to open
const smooth = (x) => { x = Math.min(1, Math.max(0, x)); return x * x * (3 - 2 * x); };

/** How closed the winking eye is, t seconds after the wink started (0..1). */
export function winkCurve(t, T = WINK_TIMING) {
  if (t <= 0 || t >= T.close + T.hold + T.open) return 0;
  if (t < T.close) return smooth(t / T.close);
  if (t < T.close + T.hold) return 1;
  return 1 - smooth((t - T.close - T.hold) / T.open);
}
/** Head tilt towards the winking eye (0..1): starts with the wink, eases back a little later. */
export function tiltCurve(t, T = WINK_TIMING) {
  const end = T.close + T.hold + T.open + 0.25;
  if (t <= 0 || t >= end) return 0;
  return Math.sin(Math.PI * smooth(t / end));
}

/** When during a line of `duration` seconds she winks: as the line lands, just before it ends (no audio: right away). */
export function winkDelay(duration) {
  if (!(duration > 0)) return 0.25;
  return Math.max(0.35, Math.min(duration * 0.8, duration - 0.9));
}

export class Winker {
  constructor({ rng = Math.random } = {}) { this.rng = rng; this.current = null; this.last = null; }
  /** Schedule a wink `delay` seconds from `now`; side 'left' | 'right' (default: either, at random). Replaces a pending one. */
  wink(now, { delay = 0, side } = {}) {
    if (this.current && now >= this.current.start && now < this.current.end) return false;   // one at a time
    side = side === 'left' || side === 'right' ? side : (this.rng() < 0.5 ? 'left' : 'right');
    const T = WINK_TIMING, start = now + Math.max(0, delay);
    this.current = { side, start, end: start + T.close + T.hold + T.open, tiltEnd: start + T.close + T.hold + T.open + 0.25 };
    return true;
  }
  cancelPending(now) { if (this.current && now < this.current.start) this.current = null; }
  /** -> {side, amount, tilt} while a wink is under way, else null. */
  sample(now) {
    const c = this.current;
    if (!c) return null;
    if (now >= c.tiltEnd) { this.last = c; this.current = null; return null; }
    if (now < c.start) return null;
    return { side: c.side, amount: winkCurve(now - c.start), tilt: tiltCurve(now - c.start) };
  }
  /** Ordinary blinks wait while a wink is near (so the two never overlap). */
  blocksBlink(now) { const c = this.current; return !!c && now > c.start - 0.35 && now < c.end + 0.15; }
}

// ---------------------------------------------------------------- reading the face's shapes
// A "shape" = one morph target as used by an expression: {key (which mesh), pos (vertex positions), delta (offsets), weight}.

const moved = (delta, i, eps = 1e-4) => Math.abs(delta[i * 3]) + Math.abs(delta[i * 3 + 1]) + Math.abs(delta[i * 3 + 2]) > eps;

/** Height band of the eyes: the vertices that the both-eyes 'blink' shape moves. -> {minY, maxY} | null */
export function eyeBand(blinkShapes) {
  let minY = Infinity, maxY = -Infinity;
  for (const s of blinkShapes) {
    for (let i = 0; i < s.pos.length / 3; i++) if (moved(s.delta, i)) { minY = Math.min(minY, s.pos[i * 3 + 1]); maxY = Math.max(maxY, s.pos[i * 3 + 1]); }
  }
  return minY < maxY ? { minY, maxY } : null;
}

/** A wink should only move the eye: drop whatever the shape moves outside the eye band (in place). -> vertices cleared */
export function keepEyeOnly(shape, band, { below = 0.01, above = 0.02 } = {}) {
  let n = 0;
  for (let i = 0; i < shape.pos.length / 3; i++) {
    const y = shape.pos[i * 3 + 1];
    if ((y < band.minY - below || y > band.maxY + above) && moved(shape.delta, i, 0)) {
      if (moved(shape.delta, i)) n++;                         // (count real moves, not float dust)
      shape.delta[i * 3] = shape.delta[i * 3 + 1] = shape.delta[i * 3 + 2] = 0;
    }
  }
  return n;
}

/** How far an expression (its shapes at full weight) already closes the eye that `winkShapes` closes: 1 = fully, 0 = not. */
export function closureBy(winkShapes, exprShapes) {
  let num = 0, den = 0;
  for (const w of winkShapes) {
    const d = w.delta;
    for (let i = 0; i < d.length; i++) den += d[i] * d[i];
    for (const e of exprShapes) {
      if (e.key !== w.key) continue;
      let dot = 0;
      for (let i = 0; i < d.length; i++) dot += d[i] * e.delta[i];
      num += (e.weight ?? 1) * dot;
    }
  }
  return den > 0 ? num / den : 0;
}

/**
 * blinkLeft / blinkRight weights for this frame. closedAlready = {left, right}: how far the other expressions (smile,
 * half-lidded looks, the ordinary blink) already close each eye; the wink only adds what is missing, so the eyelid closes
 * exactly once instead of pushing through.
 */
export function winkWeights(wink, closedAlready = { left: 0, right: 0 }) {
  const out = { blinkLeft: 0, blinkRight: 0 };
  if (!wink || wink.amount <= 0) return out;
  const room = Math.max(0, Math.min(1, 1 - (closedAlready[wink.side] || 0)));
  out[wink.side === 'left' ? 'blinkLeft' : 'blinkRight'] = wink.amount * room;
  return out;
}

// ---------------------------------------------------------------- the model (three-vrm expression manager)
/** Shapes of a three-vrm expression: its morph-target binds, with the geometry arrays they act on. */
export function shapesOf(expression) {
  const out = [];
  for (const b of (expression && (expression.binds || expression._binds)) || []) {
    if (!b || !Array.isArray(b.primitives) || typeof b.index !== 'number') continue;          // morph-target binds only
    for (const mesh of b.primitives) {
      const g = mesh.geometry, d = g && g.morphAttributes && g.morphAttributes.position && g.morphAttributes.position[b.index];
      if (d && g.morphTargetsRelative !== false) out.push({ key: g.uuid, pos: g.attributes.position.array, delta: d.array, weight: b.weight ?? 1, attr: d });
    }
  }
  return out;
}

/**
 * Read the face once, right after loading (before the first frame is drawn):
 *  - the wink shapes keep only their eye part (this model's blinkRight also slides the teeth sideways);
 *  - how far each other expression already closes each eye;
 *  - each expression's own blink rule (the model blocks blinking while smiling), restored after every wink.
 * -> {closure: {name: {left, right}}, overrides: {name: 'none'|'block'|'blend'}, cleared} | null if the model cannot wink.
 */
export function prepareWinkFace(em) {
  if (!em || !em.getExpression('blinkLeft') || !em.getExpression('blinkRight')) return null;
  const L = shapesOf(em.getExpression('blinkLeft')), R = shapesOf(em.getExpression('blinkRight'));
  if (!L.length || !R.length) return null;
  const band = eyeBand(shapesOf(em.getExpression('blink')));
  let cleared = 0;
  if (band) for (const s of [...L, ...R]) { const k = keepEyeOnly(s, band); if (k) { cleared += k; s.attr.needsUpdate = true; } }
  const closure = {}, overrides = {};
  for (const e of em.expressions) {
    overrides[e.expressionName] = e.overrideBlink;
    if (e.expressionName === 'blinkLeft' || e.expressionName === 'blinkRight') continue;
    const sh = shapesOf(e); if (!sh.length) continue;
    const c = { left: closureBy(L, sh), right: closureBy(R, sh) };
    if (Math.abs(c.left) > 0.02 || Math.abs(c.right) > 0.02) closure[e.expressionName] = c;
  }
  return { closure, overrides, cleared };
}
