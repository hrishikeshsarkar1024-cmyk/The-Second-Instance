// The window shape while she lies down and gets up, simulated end to end on the real clips and skeleton:
// Animator -> bone positions -> camera rig -> pixels on screen, with the window changing shape like main.js does.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { Clip, Animator, fromEulerXYZ } from '../renderer/clipcore.js';
import { PoseDriver } from '../renderer/posecore.js';
import { CameraRig, toPixels } from '../renderer/framing.js';
import { WindowPlanner, wantedWindow } from '../renderer/winplan.js';

const R = new URL('../renderer/', import.meta.url);
const names = JSON.parse(readFileSync(new URL('clips/index.json', R)));
const clips = Object.fromEntries(names.map((n) => [n, new Clip(n, JSON.parse(readFileSync(new URL(`clips/${n}.json`, R))))]));
const { parent: PARENT, rest: REST } = JSON.parse(readFileSync(new URL('rest_skeleton.json', import.meta.url)));
const FRAME_BONES = ['hips', 'spine', 'chest', 'neck', 'head', 'leftShoulder', 'rightShoulder', 'leftUpperArm', 'rightUpperArm',
  'leftLowerArm', 'rightLowerArm', 'leftHand', 'rightHand', 'leftUpperLeg', 'rightUpperLeg', 'leftLowerLeg', 'rightLowerLeg',
  'leftFoot', 'rightFoot', 'leftToes', 'rightToes'];
let n = 0; const t = (name, fn) => { fn(); n++; console.log('ok -', name); };

// ---- forward kinematics on the normalized rig (rest = identity rotations), like three-vrm does
const qrot = ([x, y, z, w], v) => {             // rotate vector v by quaternion
  const ix = w * v[0] + y * v[2] - z * v[1], iy = w * v[1] + z * v[0] - x * v[2], iz = w * v[2] + x * v[1] - y * v[0], iw = -x * v[0] - y * v[1] - z * v[2];
  return [ix * w + iw * -x + iy * -z - iz * -y, iy * w + iw * -y + iz * -x - ix * -z, iz * w + iw * -z + ix * -y - iy * -x];
};
const qmul = (a, b) => [a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1], a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
  a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3], a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2]];
function fk(pose) {
  const pos = { hips: pose.hips }, rot = { hips: pose.bones.hips || [0, 0, 0, 1] };
  const solve = (b) => {
    if (pos[b]) return; const p = PARENT[b]; solve(p);
    const off = qrot(rot[p], REST[b].map((v, i) => v - REST[p][i]));
    pos[b] = pos[p].map((v, i) => v + off[i]); rot[b] = qmul(rot[p], pose.bones[b] || [0, 0, 0, 1]);
  };
  for (const b of Object.keys(PARENT)) if (REST[b]) solve(b);
  const top = qrot(rot.head, [0, 0.24, 0]);       // top of the hair, as avatar.js adds it
  return [...FRAME_BONES.filter((b) => pos[b]).map((b) => pos[b]), pos.head.map((v, i) => v + top[i])];
}

// ---- the window, as main.js shapes it on a 1920x1080 screen (work area 1920x1040): bottom-right corner kept
const WA_H = 1040, BAR = 70;
const SIZE = { stand: [440, 1040], square: [1040, 1040], sleep: [1040, 480] };
const rectFor = (win, m) => ({ x: win.x + win.w - SIZE[m][0], y: WA_H - SIZE[m][1], w: SIZE[m][0], h: SIZE[m][1] });

function simulate(script, seconds) {
  const an = new Animator(clips, { rng: () => 0.5, fidgets: [] }), pd = new PoseDriver(JSON.parse(readFileSync(new URL('poses.json', R))));
  const rig = new CameraRig({ fovDeg: 30, bottomPx: BAR }), planner = new WindowPlanner();
  let win = { x: 1480, y: 0, w: 440, h: 1040 }, framedFor = null; rig.resize(win.w, win.h);
  const frames = [], changes = [], dt = 1 / 60;
  for (let i = 0; i <= seconds * 60; i++) {
    const now = i * dt;
    for (const [at, posture] of script) if (Math.abs(now - at) < dt / 2) an.setPosture(posture, now);
    const eul = pd.step(now, dt, { yaw: 0, pitch: 0 }), bones = {};
    for (const [b, e] of Object.entries(eul)) bones[b] = fromEulerXYZ(...e);
    const pose = an.evaluate(now, { bones, hips: [0, 0.8625, -0.0084] }), pts = fk(pose);
    const cam = rig.update(pts, dt);
    const screen = pts.map((p) => { const [x, y] = toPixels(p, cam, cam.view); return [x + win.x, y + win.y]; });
    // pixels per metre at her hips: how big she looks
    const f = [cam.target[0] - cam.position[0], cam.target[1] - cam.position[1], cam.target[2] - cam.position[2]];
    const r = [f[1] * cam.up[2] - f[2] * cam.up[1], f[2] * cam.up[0] - f[0] * cam.up[2], f[0] * cam.up[1] - f[1] * cam.up[0]], rl = Math.hypot(...r);
    const a = toPixels(pts[0], cam, cam.view), b = toPixels(pts[0].map((v, k) => v + 0.5 * r[k] / rl), cam, cam.view);
    const [hx, , hz] = pose.bones.hips || [0, 0, 0, 1];
    frames.push({ now, win: { ...win }, screen, ppm: Math.hypot(b[0] - a[0], b[1] - a[1]) / 0.5, upright: 1 - 2 * (hx * hx + hz * hz),
                  posture: an.seq ? 'seq:' + an.seq.chain : an.posture.name });
    // the app's windowStep (synchronous here)
    const settled = rig.settled && framedFor === (planner.prep ? planner.prep.to : null);
    const { frameFor, change } = planner.step(now, wantedWindow(an), settled);
    if (change) {
      const to = rectFor(win, change); rig.holdSize(change !== 'stand'); rig.resize(to.w, to.h, { dx: to.x - win.x, dy: to.y - win.y });
      win = to; framedFor = null; changes.push({ i, now, mode: change, upright: frames.at(-1).upright, posture: frames.at(-1).posture });
    } else if (frameFor !== framedFor) {
      if (frameFor) { const to = rectFor(win, frameFor); rig.frameInto({ x: to.x - win.x, y: to.y - win.y, w: to.w, h: to.h }); } else rig.frameInto(null);
      framedFor = frameFor;
    }
  }
  return { frames, changes };
}

const D = clips.sleep1.duration + clips.sleep2.duration;
const { frames, changes } = simulate([[2, 'sleep'], [2 + D + 8, 'stand']], 2 + D + 8 + D / 1.15 + 9);
const step = (k) => Math.max(...frames[k].screen.map((p, j) => Math.hypot(p[0] - frames[k - 1].screen[j][0], p[1] - frames[k - 1].screen[j][1])));
const standPpm = frames[100].ppm;

t('window: tall -> square -> low (lying down), low -> square -> tall (getting up)', () => {
  assert.deepEqual(changes.map((c) => c.mode), ['square', 'sleep', 'square', 'stand']);
  assert.deepEqual(frames.at(-1).win, { x: 1480, y: 0, w: 440, h: 1040 }, 'back exactly where she started');
});
t('the window is square BEFORE she starts lying down, and loses its height only once she lies still', () => {
  assert.ok(changes[0].upright > 0.95 && Math.abs(changes[0].now - 2) < 0.05, `square at ${changes[0].now}s, upright ${changes[0].upright}`);
  assert.equal(changes[1].posture, 'sleep', 'height reduced only after sleep1 + sleep2 have finished');
  assert.ok(changes[2].upright < 0.5 && changes[2].posture === 'seq:sleep', 'square again as soon as she starts getting up');
  assert.equal(changes[3].posture, 'stand', 'narrow again only once she is standing');
});
t('she never becomes small: her size stays within a few % of standing the whole time', () => {
  const ppm = frames.map((f) => f.ppm), lo = Math.min(...ppm) / standPpm, hi = Math.max(...ppm) / standPpm;
  console.log(`    size vs standing: ${(lo * 100).toFixed(1)}% .. ${(hi * 100).toFixed(1)}%  (standing ${standPpm.toFixed(0)} px/m)`);
  assert.ok(lo > 0.93 && hi < 1.12);
});
t('she is never cut off: every point of her stays inside the window in every frame', () => {
  for (const f of frames) for (const [x, y] of f.screen) {
    assert.ok(x >= f.win.x - 1 && x <= f.win.x + f.win.w + 1 && y >= f.win.y - 1 && y <= f.win.y + f.win.h + 1,
      `${f.now.toFixed(2)}s (${f.posture}): ${x.toFixed(0)},${y.toFixed(0)} outside ${JSON.stringify(f.win)}`);
  }
});
t('no jumps when the window changes: she moves no more in those frames than her own motion does', () => {
  const typical = Math.max(...frames.slice(1).map((_, k) => step(k + 1)));
  for (const c of changes) {
    const jump = Math.max(step(c.i + 1), step(c.i + 2));
    console.log(`    ${c.mode.padEnd(6)} at ${c.now.toFixed(2)}s: moved ${jump.toFixed(1)} px that frame (fastest frame overall ${typical.toFixed(1)} px)`);
    assert.ok(jump < 12, `${c.mode}: ${jump.toFixed(1)} px`);
  }
});
t('the moment the window changes, the picture is identical (same pixels as the frame before)', () => {
  // replay each change with the animation frozen: only the window changes, so nothing may move at all
  const rig = new CameraRig({ fovDeg: 30, bottomPx: BAR });
  const pose = fk(clips.sleep.sample(1, true));
  rig.resize(1040, 1040); for (let i = 0; i < 600; i++) rig.update(pose, 1 / 60);
  rig.frameInto({ x: 0, y: 560, w: 1040, h: 480 }); for (let i = 0; i < 600; i++) rig.update(pose, 1 / 60);
  let c = rig.update(pose, 0); const before = pose.map((p) => { const [x, y] = toPixels(p, c, c.view); return [x, y + 0]; });
  rig.resize(1040, 480, { dx: 0, dy: 560 }); c = rig.update(pose, 1 / 60);
  const after = pose.map((p) => { const [x, y] = toPixels(p, c, c.view); return [x, y + 560]; });
  assert.ok(Math.max(...after.map((p, j) => Math.hypot(p[0] - before[j][0], p[1] - before[j][1]))) < 0.5);
});
console.log(`\n${n} passed`);
