import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { Clip, Animator, slerp, qmul, fromEulerXYZ, upperBody, ID } from '../renderer/clipcore.js';

const dir = new URL('../renderer/clips/', import.meta.url);
const names = JSON.parse(readFileSync(new URL('index.json', dir)));
const clips = Object.fromEntries(names.map((n) => [n, new Clip(n, JSON.parse(readFileSync(new URL(`${n}.json`, dir))))]));
const ang = (a, b) => 2 * Math.acos(Math.min(1, Math.abs(a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3])));
const maxAng = (p, q) => Math.max(...Object.keys(p.bones).map((b) => ang(p.bones[b], q.bones[b] || ID)));
const proc = { bones: { leftUpperArm: fromEulerXYZ(0, 0, -1.25), rightUpperArm: fromEulerXYZ(0, 0, 1.25) }, hips: [0, 0.863, -0.008] };
let n = 0; const t = (name, fn) => { fn(); n++; console.log('ok -', name); };

t('all 19 clips load (16 recorded + 2 generated + 1 derived hold) with 52 bones at 30 fps', () => {
  assert.deepEqual(names.sort(), ['hug', 'kiss', 'lookatfeet', 'lookathands', 'relaxtostand', 'sit_cross', 'sit_cross_leg', 'sit_end',
    'sit_relaxed', 'sit_start', 'sit_uncross', 'sleep', 'sleep1', 'sleep2', 'speak', 'standtorelax', 'turnaround', 'turned', 'wave']);
  for (const c of Object.values(clips)) { assert.equal(Object.keys(c.bones).length, 52); assert.equal(c.fps, 30); }
});
t('quaternion helpers', () => {
  const q = fromEulerXYZ(0.3, -0.7, 1.1); assert.ok(Math.abs(Math.hypot(...q) - 1) < 1e-9);
  const xyz = qmul(qmul(fromEulerXYZ(0.3, 0, 0), fromEulerXYZ(0, -0.7, 0)), fromEulerXYZ(0, 0, 1.1));   // XYZ = Rx*Ry*Rz
  assert.ok(ang(q, xyz) < 1e-5);
  assert.ok(ang(slerp(ID, q, 0.5), slerp(ID, q, 0.5)) < 1e-5 && ang(slerp(ID, q, 1), q) < 1e-6);
});
t('frame sampling interpolates between frames', () => {
  const c = clips.wave, a = c.sample(0), b = c.sample(1 / 30), m = c.sample(0.5 / 30);
  assert.ok(maxAng(a, m) <= maxAng(a, b) + 1e-6);
});
t('looping has no jump at the wrap point (all looped clips)', () => {
  for (const k of ['sit_relaxed', 'sit_cross_leg', 'sleep', 'speak', 'turned']) {
    const c = clips[k], P = c.duration - Math.min(0.6, c.duration / 3);
    const jump = maxAng(c.sample(P - 0.001, true), c.sample(P + 0.001, true));
    assert.ok(jump < 0.02, `${k} jumps ${jump.toFixed(3)} rad`);
  }
});
t('posture crossfade: starts at the procedural pose, ends on the clip', () => {
  const an = new Animator(clips, { rng: () => 0.5, transitions: {} }); an.evaluate(0, proc);   // no transition chains: plain crossfade
  an.setPosture('sit_cross_leg', 10);
  assert.ok(maxAng(an.evaluate(10, proc), proc) < 1e-4);
  const end = an.evaluate(12, proc); assert.ok(Math.abs(end.hips[1] - clips.sit_cross_leg.sample(2, true).hips[1]) < 1e-6);
});
t('wave while standing moves the arm, then fades out completely', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc);
  assert.ok(an.playAction('wave', 1));
  const mid = an.evaluate(1 + clips.wave.duration / 2, proc);
  assert.ok(ang(mid.bones.rightUpperArm, proc.bones.rightUpperArm) > 0.3);
  an.poke(100); const after = an.evaluate(1 + clips.wave.duration + 0.1, proc);
  assert.equal(an.action, null); assert.ok(maxAng(after, proc) < 1e-4);
});
t('hug while seated only touches the upper body', () => {
  const an = new Animator(clips, { rng: () => 0.5, transitions: {} }); an.setPosture('sit_cross_leg', 0); an.evaluate(5, proc);
  const seated = an.evaluate(5.0, proc); an.playAction('hug', 5);
  const p = an.evaluate(7, proc), ref = clips.sit_cross_leg.sample(7, true);
  for (const b of ['leftUpperLeg', 'rightLowerLeg', 'hips']) assert.ok(ang(p.bones[b], ref.bones[b]) < 1e-4, b);
  assert.ok(ang(p.bones.leftUpperArm, ref.bones.leftUpperArm) > 0.05);
  assert.deepEqual(p.hips, ref.hips);
  assert.ok(upperBody('leftIndexDistal') && !upperBody('leftUpperLeg') && !upperBody('hips'));
});
t('speaking: full-body talk when standing, head-only when seated, none while asleep', () => {
  const an = new Animator(clips, { rng: () => 0 }); an.poke(0);
  an.setSpeaking(true, 0); for (let i = 1; i <= 90; i++) an.evaluate(i / 30, proc);
  assert.ok(an.speak.w > 0.9 && ang(an.evaluate(3, proc).bones.leftUpperArm, proc.bones.leftUpperArm) > 0.05);
  const s2 = new Animator(clips, { rng: () => 0, transitions: {} }); s2.setPosture('sit_cross_leg', 0); s2.evaluate(0, proc); s2.setSpeaking(true, 0);
  for (let i = 1; i <= 120; i++) s2.evaluate(i / 30, proc);
  const p = s2.evaluate(4.1, proc), ref = clips.sit_cross_leg.sample(4.1, true);
  assert.ok(ang(p.bones.leftUpperArm, ref.bones.leftUpperArm) < 1e-4 && ang(p.bones.head, ref.bones.head) > 1e-3);
  const s3 = new Animator(clips); s3.evaluate(0, proc); s3.setPosture('sleep', 0); s3.setSpeaking(true, 0);
  for (let i = 1; i <= 12 * 30; i++) s3.evaluate(i / 30, proc);
  assert.ok(s3.speak.w < 0.01 && s3.state === 'sleep' && s3.playAction('wave', 3) === false);
});
t('idle fidgets: only when standing and left alone; speaking interrupts them', () => {
  const an = new Animator(clips, { rng: () => 0.9, idleDelay: 14 }); an.poke(0);
  for (let i = 0; i < 13 * 30; i++) an.evaluate(i / 30, proc);
  assert.equal(an.action, null);
  for (let i = 13 * 30; i < 16 * 30; i++) an.evaluate(i / 30, proc);
  assert.ok(an.action && an.action.fidget && ['lookatfeet', 'lookathands'].includes(an.action.name)); assert.equal(an.state, 'fidget');
  an.setSpeaking(true, 16); for (let i = 0; i < 30; i++) an.evaluate(16 + i / 30, proc);
  assert.equal(an.action, null);
  const sit = new Animator(clips, { idleDelay: 1 }); sit.setPosture('sit_relaxed', 0);
  for (let i = 0; i < 60 * 30; i++) sit.evaluate(i / 30, proc);
  assert.equal(sit.action, null);
});
// ---------------------------------------------------------------- stand -> sleep1 -> sleep2 -> sleep (and back)
const BODY = (b) => !/(Thumb|Index|Middle|Ring|Little)/.test(b);
const maxStep = (a, b) => Math.max(...Object.keys(a.bones).filter(BODY).map((k) => ang(a.bones[k], b.bones[k] || ID)));
// the fastest a bone ever turns between two frames inside the original recordings = what "natural" looks like
const natural = Math.max(...['sleep1', 'sleep2', 'sleep'].map((n) => { const c = clips[n]; let m = 0;
  for (let f = 1; f < c.frames; f++) m = Math.max(m, maxStep(c._at((f - 1) / 30), c._at(f / 30))); return m; }));
function run(an, from, to, onFrame) {
  let prev = null, worst = 0;
  for (let i = Math.round(from * 30); i <= Math.round(to * 30); i++) {
    const p = an.evaluate(i / 30, proc); if (onFrame) onFrame(i / 30, an);
    if (prev) worst = Math.max(worst, maxStep(prev, p)); prev = p;
  }
  return worst;
}
const D1 = clips.sleep1.duration, D2 = clips.sleep2.duration;
t('falling asleep plays sleep1, then sleep2, then loops sleep - with no pops', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sleep', 1);
  const seen = [];
  const worst = run(an, 1, 1 + D1 + D2 + 4, (t, a) => { const k = a.seq ? a.seq.segs[a.seq.i].clip : a.posture.name; if (seen.at(-1) !== k) seen.push(k); });
  assert.deepEqual(seen, ['sleep1', 'sleep2', 'sleep']);
  assert.equal(an.state, 'sleep'); assert.equal(an.postureName, 'sleep'); assert.equal(an.sleepiness, 1);
  assert.ok(worst <= natural * 1.1 + 0.02, `worst per-frame turn ${worst.toFixed(3)} rad vs recordings ${natural.toFixed(3)}`);
});
t('the sleep loop is entered at the frame that best matches the end of sleep2 (not frame 0)', () => {
  const off = clips.sleep.bestMatchTime(clips.sleep2.sample(D2));
  assert.ok(off > 0.3, `entry at ${off}s`);
});
t('waking plays the chain backwards and ends standing - with no pops', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sleep', 0);
  run(an, 0, D1 + D2 + 5); an.setPosture('stand', D1 + D2 + 5);
  const seen = [];
  const t0 = D1 + D2 + 5, worst = run(an, t0, t0 + (D1 + D2) / 1.15 + 3, (t, a) => { const k = a.seq ? a.seq.segs[a.seq.i].clip : a.posture.name; if (seen.at(-1) !== k) seen.push(k); });
  assert.deepEqual(seen, ['sleep2', 'sleep1', 'stand']);
  assert.equal(an.state, 'idle'); assert.equal(an.sleepiness, 0);
  assert.ok(maxStep(an.evaluate(t0 + 20, proc), proc) < 1e-3, 'back in the procedural standing pose');
  assert.ok(worst <= natural * 1.2 + 0.02, `worst per-frame turn ${worst.toFixed(3)} vs ${natural.toFixed(3)}`);
});
t('talking to her while she lies down reverses from where she is (no snap)', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sleep', 0);
  run(an, 0, D1 + 0.8);                                         // she is in sleep2 (rolling over)
  assert.equal(an.seq.segs[an.seq.i].clip, 'sleep2');
  an.setPosture('stand', D1 + 0.8 + 1 / 30);
  const worst = run(an, D1 + 0.8 + 1 / 30, D1 + 8);
  assert.equal(an.postureName, 'stand'); assert.equal(an.state, 'idle');
  assert.ok(worst <= natural * 1.2 + 0.02, `worst ${worst.toFixed(3)}`);
  an.setPosture('sleep', D1 + 8); run(an, D1 + 8, D1 + 9);      // and changing her mind again works
  assert.equal(an.seq.dir, 'enter');
});
t('eyes: awake while standing up, closing as she lies down, open again as she gets up', () => {
  const an = new Animator(clips); an.evaluate(0, proc); an.setPosture('sleep', 0);
  const s = []; run(an, 0, D1 + D2 + 1, (t, a) => s.push(a.sleepiness));
  assert.equal(s[15], 0); assert.ok(s.at(-1) === 1);
  for (let i = 1; i < s.length; i++) assert.ok(s[i] >= s[i - 1] - 1e-9, 'never reopens while falling asleep');
  assert.equal(an.playAction('wave', D1 + D2 + 1), false, 'no waving while asleep');
});
// ---------------------------------------------------------------- stand <-> relax through standtorelax / relaxtostand
const R1 = clips.standtorelax.duration, R2 = clips.relaxtostand.duration;
const naturalRelax = Math.max(...['standtorelax', 'sit_relaxed', 'relaxtostand'].map((n) => { const c = clips[n]; let m = 0;
  for (let f = 1; f < c.frames; f++) m = Math.max(m, maxStep(c._at((f - 1) / 30), c._at(f / 30))); return m; }));
const trace = (an, a, b) => { const seen = []; const worst = run(an, a, b, (t, x) => { const k = x.seq ? x.seq.segs[x.seq.i].clip : x.posture.name; if (seen.at(-1) !== k) seen.push(k); }); return { seen, worst }; };
t('sitting down to relax plays standtorelax, then the sit_relaxed loop - no pops', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sit_relaxed', 1);
  const { seen, worst } = trace(an, 1, 1 + R1 + 4);
  assert.deepEqual(seen, ['standtorelax', 'sit_relaxed']); assert.equal(an.state, 'idle'); assert.equal(an.postureName, 'sit_relaxed');
  assert.ok(an.evaluate(1 + R1 + 4, proc).hips[1] < 0.2, 'seated on the floor');
  assert.ok(worst <= naturalRelax * 1.1 + 0.02, `worst ${worst.toFixed(3)} vs recordings ${naturalRelax.toFixed(3)}`);
  assert.equal(an.sleepiness, 0, 'eyes stay open');
});
t('standing up plays relaxtostand forwards (not reversed), then stand - no pops', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sit_relaxed', 0);
  run(an, 0, R1 + 6); an.setPosture('stand', R1 + 6);
  const segs = an.seq.segs; assert.deepEqual(segs.map((g) => [g.clip, g.a < g.b]), [['relaxtostand', true]]);
  const { seen, worst } = trace(an, R1 + 6, R1 + 6 + R2 + 3);
  assert.deepEqual(seen, ['relaxtostand', 'stand']); assert.equal(an.state, 'idle');
  assert.ok(maxStep(an.evaluate(R1 + R2 + 30, proc), proc) < 1e-3, 'back in the procedural standing pose');
  assert.ok(worst <= naturalRelax * 1.1 + 0.02, `worst ${worst.toFixed(3)} vs recordings ${naturalRelax.toFixed(3)}`);
});
t('asked to stand while still sitting down: reverses from where she is (no snap)', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sit_relaxed', 0);
  run(an, 0, R1 / 2); an.setPosture('stand', R1 / 2 + 1 / 30);
  assert.deepEqual(an.seq.segs.map((g) => g.clip), ['standtorelax']); assert.ok(an.seq.segs[0].a > an.seq.segs[0].b, 'played backwards');
  const worst = run(an, R1 / 2 + 1 / 30, R1 + 5);
  assert.equal(an.postureName, 'stand'); assert.equal(an.state, 'idle');
  assert.ok(worst <= naturalRelax * 1.2 + 0.02, `worst ${worst.toFixed(3)}`);
});
// ---------------------------------------------------------------- stand <-> cross-legged: sit_start + sit_cross / sit_uncross + sit_end
const C1 = clips.sit_start.duration + clips.sit_cross.duration, C2 = clips.sit_uncross.duration + clips.sit_end.duration;
const naturalSit = Math.max(...['sit_start', 'sit_end', 'sit_cross_leg'].map((n) => { const c = clips[n]; let m = 0;
  for (let f = 1; f < c.frames; f++) m = Math.max(m, maxStep(c._at((f - 1) / 30), c._at(f / 30))); return m; }));
t('sitting cross-legged: sit_start, then the crossing, then the cross-leg loop - no pops', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sit_cross_leg', 1);
  const { seen, worst } = trace(an, 1, 1 + C1 + 4);
  assert.deepEqual(seen, ['sit_start', 'sit_cross', 'sit_cross_leg']); assert.equal(an.state, 'idle');
  assert.ok(worst <= naturalSit * 1.1 + 0.02, `worst ${worst.toFixed(3)} vs recordings ${naturalSit.toFixed(3)}`);
  assert.ok(clips.sit_cross_leg.bestMatchTime(clips.sit_cross.sample(clips.sit_cross.duration)) < 0.2, 'loop picks up where the crossing ends');
});
t('standing up from cross-legged: the uncrossing, then sit_end, then stand - no pops', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sit_cross_leg', 0);
  run(an, 0, C1 + 6); an.setPosture('stand', C1 + 6);
  assert.deepEqual(an.seq.segs.map((g) => [g.clip, g.a < g.b]), [['sit_uncross', true], ['sit_end', true]]);
  const { seen, worst } = trace(an, C1 + 6, C1 + 6 + C2 + 3);
  assert.deepEqual(seen, ['sit_uncross', 'sit_end', 'stand']); assert.equal(an.state, 'idle');
  assert.ok(maxStep(an.evaluate(C1 + C2 + 40, proc), proc) < 1e-3, 'back in the procedural standing pose');
  assert.ok(worst <= naturalSit * 1.1 + 0.02, `worst ${worst.toFixed(3)} vs recordings ${naturalSit.toFixed(3)}`);
});
t('asked to stand mid-crossing: reverses from where she is (no snap)', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sit_cross_leg', 0);
  const mid = clips.sit_start.duration + clips.sit_cross.duration / 2;
  run(an, 0, mid); assert.equal(an.seq.segs[an.seq.i].clip, 'sit_cross');
  an.setPosture('stand', mid + 1 / 30);
  assert.deepEqual(an.seq.segs.map((g) => [g.clip, g.a > g.b]), [['sit_cross', true], ['sit_start', true]]);
  const worst = run(an, mid + 1 / 30, mid + 12);
  assert.equal(an.postureName, 'stand'); assert.equal(an.state, 'idle');
  assert.ok(worst <= naturalSit * 1.2 + 0.02, `worst ${worst.toFixed(3)}`);
});
// ---------------------------------------------------------------- turning to the PC to open an app, and back
const T1 = clips.turnaround.duration;
const naturalTurn = (() => { const c = clips.turnaround; let m = 0;
  for (let f = 1; f < c.frames; f++) m = Math.max(m, maxStep(c._at((f - 1) / 30), c._at(f / 30))); return m; })();
const facing = (p) => { const [x, y, z, w] = p.bones.hips || ID; return Math.atan2(2 * (x * z + y * w), 1 - 2 * (x * x + y * y)) * 180 / Math.PI; };
const turnedFrom = (an, t0) => { an.evaluate(t0, proc); an.setPosture('turned', t0); return run(an, t0, t0 + T1 + 2); };
t('turning to the PC: eased in from rest, no pops, ends facing away and holds it', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('turned', 1);
  const steps = []; let prev = an.evaluate(1, proc);
  for (let i = 31; i <= 30 * (1 + T1 + 2); i++) { const p = an.evaluate(i / 30, proc); steps.push(maxStep(prev, p)); prev = p; }
  assert.ok(Math.max(...steps.slice(0, 3)) < 0.06, `starts gently: ${steps.slice(0, 3).map((v) => v.toFixed(3))}`);
  for (let i = 1; i < 6; i++) assert.ok(steps[i] >= steps[i - 1] - 0.01, 'speeds up smoothly at the start');
  assert.ok(Math.max(...steps) <= naturalTurn * 1.05, `worst ${Math.max(...steps).toFixed(3)} vs recording ${naturalTurn.toFixed(3)}`);
  assert.equal(an.state, 'turned'); assert.equal(an.postureName, 'turned'); assert.equal(an.seq, null);
  assert.ok(Math.abs(facing(an.evaluate(1 + T1 + 5, proc))) > 165, 'facing the PC (away from you)');
  let breath = 0; for (let i = 0; i < 8 * 30; i++) breath = Math.max(breath, maxStep(an.evaluate(1 + T1 + 5, proc), an.evaluate(1 + T1 + 5 + i / 30, proc)));
  assert.ok(breath > 0.005 && breath < 0.03, `stays put while she works, breathing quietly (${breath.toFixed(4)} rad)`);
  assert.equal(an.sleepiness, 0);
});
t('turning back: the same turn backwards, coming to rest facing you, then the standing pose', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); turnedFrom(an, 0);
  const t0 = T1 + 2; an.setPosture('stand', t0);
  assert.deepEqual(an.seq.segs.map((g) => [g.clip, g.a > g.b]), [['turnaround', true]]);
  const steps = []; let prev = an.evaluate(t0, proc);
  for (let i = Math.round(t0 * 30) + 1; i <= Math.round((t0 + T1 + 2) * 30); i++) { const p = an.evaluate(i / 30, proc); steps.push(maxStep(prev, p)); prev = p; }
  assert.ok(Math.max(...steps) <= naturalTurn * 1.05, `worst ${Math.max(...steps).toFixed(3)}`);
  const endOfTurn = Math.round((T1 / 1.15) * 30);                   // last frames of the reversed turn: slowing to a stop
  const tail = steps.slice(endOfTurn - 6, endOfTurn);
  for (let k = 1; k < tail.length; k++) assert.ok(tail[k] <= tail[k - 1] + 0.005, `slows down to a stop: ${tail.map((v) => v.toFixed(3))}`);
  assert.ok(tail.at(-1) < 0.04, `comes to rest, not a sudden stop: ${tail.map((v) => v.toFixed(3))}`);
  assert.equal(an.state, 'idle'); assert.equal(an.postureName, 'stand');
  assert.ok(Math.abs(facing(an.evaluate(t0 + 20, proc))) < 1e-3 && maxStep(an.evaluate(t0 + 20, proc), proc) < 1e-3, 'facing you again');
});
t('called back mid-turn: reverses from where she is (no snap)', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('turned', 0);
  run(an, 0, 0.7); an.setPosture('stand', 0.7 + 1 / 30);
  assert.ok(an.seq.segs[0].a > an.seq.segs[0].b && an.seq.segs[0].ease === 'in');
  const worst = run(an, 0.7 + 1 / 30, 6);
  assert.ok(worst <= naturalTurn * 1.05, `worst ${worst.toFixed(3)}`); assert.equal(an.postureName, 'stand'); assert.equal(an.state, 'idle');
});
t('asked to sit while turned: turns back first, then plays the full sit-down chain (no shortcut)', () => {
  for (const when of ['turned', 'turning back']) {
    const an = new Animator(clips, { rng: () => 0.5 }); turnedFrom(an, 0);
    let t0 = T1 + 2;
    if (when === 'turning back') { an.setPosture('stand', t0); run(an, t0, t0 + 0.5); t0 += 0.5; }
    an.setPosture('sit_relaxed', t0);
    const { seen, worst } = trace(an, t0, t0 + T1 + R1 + 5);
    assert.deepEqual(seen, ['turnaround', 'standtorelax', 'sit_relaxed'], when);
    assert.equal(an.postureName, 'sit_relaxed'); assert.equal(an.state, 'idle');
    assert.ok(worst <= Math.max(naturalTurn, naturalRelax) * 1.1 + 0.02, `${when}: worst ${worst.toFixed(3)}`);
  }
});
t('any chained posture to another goes through standing (e.g. relax -> sleep: relaxtostand, sleep1, sleep2)', () => {
  const an = new Animator(clips, { rng: () => 0.5 }); an.evaluate(0, proc); an.setPosture('sit_relaxed', 0);
  run(an, 0, R1 + 4); an.setPosture('sleep', R1 + 4);
  const { seen } = trace(an, R1 + 4, R1 + 4 + R2 + D1 + D2 + 4);
  assert.deepEqual(seen, ['relaxtostand', 'sleep1', 'sleep2', 'sleep']); assert.equal(an.state, 'sleep');
});
t('unknown clips are refused', () => {
  const an = new Animator(clips); assert.equal(an.setPosture('handstand', 0), false); assert.equal(an.playAction('moonwalk', 0), false);
});
console.log(`\n${n} passed`);
