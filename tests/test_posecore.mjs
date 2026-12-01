import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PoseDriver } from '../renderer/posecore.js';
import { analyzeFrame } from '../renderer/lipsync.js';

const poses = JSON.parse(readFileSync(new URL('../renderer/poses.json', import.meta.url)));
const near = (a, b, e = 0.06) => a.forEach((v, i) => assert.ok(Math.abs(v - b[i]) < e, `${a} vs ${b}`));
let n = 0; const t = (name, fn) => { fn(); n++; console.log('ok -', name); };

t('standing base: arms down, no gesture', () => {
  const d = new PoseDriver(poses); const { eul } = d.targets(0);
  near(eul.leftUpperArm, [0, 0, -1.25]); near(eul.rightUpperArm, [0, 0, 1.25]);
});
t('wave: envelope starts at base, holds the keyed pose, then ends', () => {
  const d = new PoseDriver(poses); d.play('wave', 10);
  near(d.targets(10.0).eul.rightUpperArm, [0, 0, 1.25], 0.01);                 // t=0 -> base
  const mid = d.targets(11.7).eul;                                              // mid-gesture
  near(mid.rightUpperArm, [0, 0, -0.5], 0.02);
  assert.ok(mid.rightLowerArm[2] !== -1.2);                                     // oscillating
  d.targets(10 + 3.5); assert.equal(d.gestureName, null);                       // finished
});
t('kiss: hand at lips, then thrown outward', () => {
  const d = new PoseDriver(poses); d.play('kiss', 0);
  near(d.targets(0.4 * 3.2 - 0.01).eul.rightLowerArm, [0, 1.92, -0.25], 0.05);
  near(d.targets(0.8 * 3.2).eul.rightLowerArm, [0, 0.41, -0.12], 0.05);
});
t('hug: both arms swing forward (y) and close', () => {
  const d = new PoseDriver(poses); d.play('hug', 0);
  const e = d.targets(2.0).eul;
  assert.ok(e.leftUpperArm[1] < -0.9 && e.rightUpperArm[1] > 0.9);
});
t('sit: legs bend and hips settle at -0.314', () => {
  const d = new PoseDriver(poses); d.setPosture('sit');
  for (let i = 0; i < 120; i++) d.step(i / 60, 1 / 60);
  assert.ok(Math.abs(d.hipsY + 0.314) < 0.01); near(d.cur.leftUpperLeg, [-1.45, 0, -0.06], 0.05);
  d.setPosture('stand'); for (let i = 120; i < 300; i++) d.step(i / 60, 1 / 60);
  assert.ok(Math.abs(d.hipsY) < 0.01);
});
t('unknown names are ignored', () => {
  const d = new PoseDriver(poses); assert.equal(d.play('moonwalk', 0), false); assert.equal(d.setPosture('fly'), false);
});
t('nod moves the head only', () => {
  const d = new PoseDriver(poses); d.play('nod', 0);
  const base = d.targets(-5).eul.head[0]; const s = d.targets(0.15).eul.head[0];
  assert.ok(Math.abs(s - base) > 0.05);
});
t('gaze turns the head toward the target', () => {
  const d = new PoseDriver(poses);
  assert.ok(d.targets(0, { yaw: 0.5, pitch: 0 }).eul.head[1] - d.targets(0).eul.head[1] > 0.1);
});
t('every bone in poses.json is a real VRM humanoid name (sanity)', () => {
  const ok = /^(hips|spine|chest|upperChest|neck|head|(left|right)(Shoulder|UpperArm|LowerArm|Hand|UpperLeg|LowerLeg|Foot|Toes|(Index|Middle|Ring|Little)(Proximal|Intermediate|Distal)))$/;
  for (const b of new PoseDriver(poses).bones) assert.ok(ok.test(b), b);
});

t('lipsync: silence closes the mouth', () => {
  const r = analyzeFrame(new Float32Array(1024), new Uint8Array(512), 48000); assert.equal(r.open, 0);
});
t('lipsync: loud low tone -> round vowels, loud high hiss -> ee/ih', () => {
  const td = new Float32Array(1024).map((_, i) => 0.3 * Math.sin(i * 0.1));
  const lo = new Uint8Array(512); for (let i = 1; i < 12; i++) lo[i] = 200;
  const hi = new Uint8Array(512); for (let i = 30; i < 90; i++) hi[i] = 200;
  const a = analyzeFrame(td, lo, 48000), b = analyzeFrame(td, hi, 48000);
  assert.ok(a.open > 0.5 && a.oh + a.ou > a.ee, JSON.stringify(a)); assert.ok(b.ee + b.ih > b.oh + b.ou, JSON.stringify(b));
});
console.log(`\n${n} passed`);
