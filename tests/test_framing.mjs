import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { frameCamera, project, CameraRig, toPixels } from '../renderer/framing.js';
// stand-in skeletons: a standing body and the sleeping one (lying along +X, ~1.1 m above the floor? no: hips at 0.48)
const standing = [[0, 0, 0.05], [0, 1.58, 0], [-0.25, 0.85, 0], [0.25, 0.85, 0], [0, 0.86, 0], [0.1, 0, -0.05]];
const lying = [[-0.68, 0.31, 1.0], [0.72, 0.82, 1.28], [0.55, 0.6, 1.1], [-0.6, 0.4, 1.2], [0.0, 0.5, 1.07]];
let n = 0; const t = (name, fn) => { fn(); n++; console.log('ok -', name); };
const opts = { aspect: 460 / 1040, fovDeg: 30, bottomFrac: 0.12 };
const inView = (pts, cam) => pts.map((p) => project(p, cam, opts));
t('standing: every point visible, she fills most of the height, nothing under the input bar', () => {
  const cam = frameCamera(standing, opts); const ys = inView(standing, cam).map((q) => q[1]);
  for (const [x, y] of inView(standing, cam)) assert.ok(Math.abs(x) <= 1 && Math.abs(y) <= 1);
  assert.ok(Math.min(...ys) >= -1 + 2 * 0.12 - 0.02, 'feet above the bar');
  assert.ok(Math.max(...ys) - Math.min(...ys) > 1.5, 'fills the window top to bottom');
  assert.ok(Math.max(...ys) > 0.85);                                         // head near the top
});
t('sleeping (view rolled 90°): body vertical, head at the top', () => {
  const cam = frameCamera(lying, { ...opts, upHint: [1, 0, 0] });
  const q = inView(lying, cam); for (const [x, y] of q) assert.ok(Math.abs(x) <= 1 && Math.abs(y) <= 1);
  const head = project([0.72, 0.82, 1.28], cam, opts), feet = project([-0.68, 0.31, 1.0], cam, opts);
  assert.ok(head[1] > feet[1] + 1.2, `head ${head} above feet ${feet}`);
  assert.ok(cam.position[2] > 2, 'camera stays in front of her (sees her face)');
});
t('halfway through the flip the subject stays in view', () => {
  const pts = [...standing, ...lying]; const cam = frameCamera(pts, { ...opts, upHint: [0.5, 0.5, 0] });
  for (const [x, y] of inView(pts, cam)) assert.ok(Math.abs(x) <= 1.001 && Math.abs(y) <= 1.001);
});
t('zoom > 1 crops closer', () => {
  assert.ok(frameCamera(standing, { ...opts, zoom: 1.5 }).visibleHeight < frameCamera(standing, opts).visibleHeight);
});
// pixel position of a point for a canvas W x H (x right, y down)
const px = (p, cam, W, H) => { const [x, y] = project(p, cam, { aspect: W / H, fovDeg: 30 }); return [(x + 1) / 2 * W, (1 - y) / 2 * H]; };
const flat = [[-0.85, 0.12, 0.15], [0.85, 0.3, 0.15], [0.0, 0.45, 0.15], [0.5, 0.2, 0.15]];   // lying along x, ~1.7 m
t('lying in a wide low window fills its width (the input bar does not shrink her sideways)', () => {
  const cam = frameCamera(flat, { aspect: 1040 / 480, fovDeg: 30, bottomFrac: 70 / 480 });
  const xs = flat.map((p) => px(p, cam, 1040, 480)[0]);
  assert.ok(Math.max(...xs) - Math.min(...xs) > 1040 / 1.07, `spans ${Math.max(...xs) - Math.min(...xs)} px`);
  for (const p of flat) { const [x, y] = px(p, cam, 1040, 480); assert.ok(x >= 0 && x <= 1040 && y >= 0 && y <= 480 - 70, `${x},${y}`); }
});
// ---- CameraRig: window changes keep every pixel in place
const deep = [...standing, [0.2, 1.0, 0.25], [-0.2, 0.5, -0.3]];              // with some depth, so parallax would show
const shot = (rig, pts) => { const c = rig.update(pts, 0);          // dt 0: the very frame after a change, before any easing
 return pts.map((p) => toPixels(p, c, c.view)); };
const settle = (rig, pts, s = 8) => { for (let i = 0; i < s * 60; i++) rig.update(pts, 1 / 60); };
const near = (a, b, tol, msg) => a.forEach((q, i) => assert.ok(Math.abs(q[0] - b[i][0]) < tol && Math.abs(q[1] - b[i][1]) < tol, `${msg}: ${q} vs ${b[i]}`));
t('rig: with the whole window as viewport it draws exactly like the plain framing', () => {
  const rig = new CameraRig({ bottomPx: 70 }); rig.resize(440, 1040); settle(rig, deep);
  const plain = frameCamera(deep, { aspect: 440 / 1040, fovDeg: 30, bottomFrac: 70 / 1040 });
  near(shot(rig, deep), deep.map((p) => px(p, plain, 440, 1040)), 0.5, 'same pixels');
});
t('rig: the window grows to the left and up -> she stays on the same screen pixels, then eases to the middle', () => {
  const rig = new CameraRig({ bottomPx: 70 }); rig.resize(440, 1040); settle(rig, deep);
  const before = shot(rig, deep);
  rig.resize(1040, 1040);                                                        // bottom-right corner kept: 600 px wider
  near(shot(rig, deep), before.map(([x, y]) => [x + 600, y]), 0.5, 'right after growing');
  settle(rig, deep); const xs = shot(rig, deep).map((q) => q[0]);
  assert.ok(Math.abs((Math.min(...xs) + Math.max(...xs)) / 2 - 520) < 30, 'then centred in the square');
});
t('rig: before the window shrinks she moves into the part that stays, so the shrink itself changes nothing', () => {
  const rig = new CameraRig({ bottomPx: 70 }); rig.resize(1040, 1040); settle(rig, flat);
  rig.frameInto({ x: 0, y: 1040 - 480, w: 1040, h: 480 }); settle(rig, flat);
  assert.ok(rig.settled);
  const before = shot(rig, flat);
  for (const [x, y] of before) assert.ok(y > 560 && y < 1040 - 70 && x > 0 && x < 1040, 'inside the strip that stays, above the bar');
  rig.resize(1040, 480, { dx: 0, dy: 560 });
  near(shot(rig, flat), before.map(([x, y]) => [x, y - 560]), 0.5, 'right after shrinking');
  const later = (settle(rig, flat, 3), shot(rig, flat));
  near(later, before.map(([x, y]) => [x, y - 560]), 1, 'and nothing drifts afterwards');
});
t('rig: getting up - from the low window to the square, then into the right-hand strip and the tall window', () => {
  const rig = new CameraRig({ bottomPx: 70 }); rig.resize(1040, 480); settle(rig, flat);
  const low = shot(rig, flat); rig.resize(1040, 1040);
  near(shot(rig, flat), low.map(([x, y]) => [x, y + 560]), 0.5, 'growing upwards');
  settle(rig, standing); rig.frameInto({ x: 600, y: 0, w: 440, h: 1040 }); settle(rig, standing);
  const sq = shot(rig, standing); rig.resize(440, 1040);
  near(shot(rig, standing), sq.map(([x, y]) => [x - 600, y]), 0.5, 'narrowing to the tall window');
});
console.log(`\n${n} passed`);