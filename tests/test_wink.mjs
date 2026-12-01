// Winks: timing logic, and (if the model is in avatar/) how the real face's shapes are prepared for them.
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { WINK_TIMING, winkCurve, tiltCurve, winkDelay, Winker, eyeBand, keepEyeOnly, closureBy, winkWeights, prepareWinkFace } from '../renderer/wink.js';

let n = 0; const t = (name, fn) => { fn(); n++; console.log('ok -', name); };
const T = WINK_TIMING, TOTAL = T.close + T.hold + T.open;

t('the eye closes quickly, stays shut a moment, opens softly - and never jumps', () => {
  assert.equal(winkCurve(0), 0); assert.equal(winkCurve(TOTAL), 0); assert.equal(winkCurve(T.close + 0.1), 1);
  let prev = 0;
  for (let i = 1; i <= 1000; i++) { const v = winkCurve(i * TOTAL / 1000); assert.ok(Math.abs(v - prev) < 0.02, `jump at ${i}`); prev = v; }   // continuous
  assert.ok(TOTAL > 0.5 && TOTAL < 0.8, `${TOTAL}s: longer than a blink (0.2s), still quick`);
  assert.ok(tiltCurve(TOTAL / 2) > 0.8 && tiltCurve(TOTAL + 0.3) === 0);
});
t('timed to land near the end of her line', () => {
  assert.equal(winkDelay(0), 0.25, 'no audio: right away');
  assert.ok(Math.abs(winkDelay(4) - 3.1) < 1e-9, '4 s line: 0.9 s before the end');
  assert.ok(winkDelay(1) >= 0.35 && winkDelay(1) + TOTAL < 1.2, 'short line: early enough to finish with it');
  for (const d of [0.5, 1, 2, 3, 6, 12]) assert.ok(winkDelay(d) >= 0.35 && winkDelay(d) < d, `${d}s`);
});
t('either eye at random, one wink at a time; a pending wink can be cancelled', () => {
  const sides = new Set(); for (const r of [0.1, 0.9]) { const w = new Winker({ rng: () => r }); w.wink(0); sides.add(w.current.side); }
  assert.deepEqual([...sides].sort(), ['left', 'right'], 'blinkLeft and blinkRight are both used');
  const w = new Winker({ rng: () => 0.2 });
  assert.ok(w.wink(10, { delay: 1, side: 'right' }));
  assert.equal(w.sample(10.5), null, 'waits for its moment');
  const s = w.sample(11 + T.close + 0.05); assert.equal(s.side, 'right'); assert.equal(s.amount, 1);
  assert.equal(w.wink(11.2), false, 'no second wink in the middle of one');
  assert.equal(w.sample(11 + TOTAL + 0.3), null, 'done');
  w.wink(20, { delay: 2 }); w.cancelPending(21); assert.equal(w.current, null);
});
t('ordinary blinks keep out of the way of a wink', () => {
  const w = new Winker(); w.wink(5, { delay: 1 });
  assert.equal(w.blocksBlink(5.5), false); assert.ok(w.blocksBlink(5.8) && w.blocksBlink(6.4) && w.blocksBlink(6 + TOTAL + 0.1));
  assert.equal(w.blocksBlink(6 + TOTAL + 0.3), false);
});
t('the wink adds only the closing that is missing (lid never pushed past shut)', () => {
  assert.deepEqual(winkWeights({ side: 'left', amount: 1 }), { blinkLeft: 1, blinkRight: 0 });
  assert.deepEqual(winkWeights({ side: 'right', amount: 1 }, { left: 0, right: 0.3 }), { blinkLeft: 0, blinkRight: 0.7 });
  assert.deepEqual(winkWeights({ side: 'right', amount: 0.5 }, { right: 1.4 }), { blinkLeft: 0, blinkRight: 0 });
  assert.deepEqual(winkWeights(null), { blinkLeft: 0, blinkRight: 0 });
});

// ---------------------------------------------------------------- the real face (avatar/My_Shorekeeper_2.vrm)
const VRM = new URL('../avatar/My_Shorekeeper_2.vrm', import.meta.url);
if (!existsSync(VRM)) console.log('skip - real-face checks (avatar/My_Shorekeeper_2.vrm not found)');
else {
  const buf = readFileSync(VRM), jl = buf.readUInt32LE(12), J = JSON.parse(buf.subarray(20, 20 + jl).toString());
  const binStart = 20 + jl + 8, f32 = (o, c) => new Float32Array(buf.buffer.slice(buf.byteOffset + binStart + o, buf.byteOffset + binStart + o + c * 4));
  const acc = (i) => {                                   // float VEC3 accessor, dense or sparse
    const a = J.accessors[i], out = new Float32Array(a.count * 3);
    if (a.bufferView !== undefined) { const v = J.bufferViews[a.bufferView]; out.set(f32((v.byteOffset || 0) + (a.byteOffset || 0), a.count * 3)); }
    if (a.sparse) {
      const s = a.sparse, iv = J.bufferViews[s.indices.bufferView], vv = J.bufferViews[s.values.bufferView];
      const io = binStart + (iv.byteOffset || 0) + (s.indices.byteOffset || 0), vo = (vv.byteOffset || 0) + (s.values.byteOffset || 0);
      const vals = f32(vo, s.count * 3), size = { 5121: 1, 5123: 2, 5125: 4 }[s.indices.componentType];
      for (let k = 0; k < s.count; k++) { const idx = size === 1 ? buf[io + k] : size === 2 ? buf.readUInt16LE(io + 2 * k) : buf.readUInt32LE(io + 4 * k); out.set(vals.subarray(k * 3, k * 3 + 3), idx * 3); }
    }
    return out;
  };
  const pos = {};                                        // node -> positions of its mesh (first primitive)
  const shapesOf = (name) => {
    const ex = J.extensions.VRMC_vrm.expressions, e = (ex.preset || {})[name] || (ex.custom || {})[name];
    return (e.morphTargetBinds || []).map((b) => {
      const prim = J.meshes[J.nodes[b.node].mesh].primitives[0];
      pos[b.node] = pos[b.node] || acc(prim.attributes.POSITION);
      return { key: b.node, pos: pos[b.node], delta: acc(prim.targets[b.index].POSITION), weight: b.weight };
    });
  };
  const L = shapesOf('blinkLeft'), R = shapesOf('blinkRight'), band = eyeBand(shapesOf('blink'));
  t('real face: the eye band is found from the blink shape', () => {
    assert.ok(band && band.minY > 1.3 && band.maxY < 1.45 && band.maxY - band.minY < 0.06, JSON.stringify(band));
  });
  t('real face: blinkLeft is left alone; blinkRight loses only its stray teeth/mouth movement', () => {
    const count = (s) => { let k = 0; for (let i = 0; i < s.delta.length / 3; i++) if (Math.hypot(s.delta[i * 3], s.delta[i * 3 + 1], s.delta[i * 3 + 2]) > 1e-4) k++; return k; };
    const eyeVerts = (s) => { let k = 0; for (let i = 0; i < s.delta.length / 3; i++) if (s.pos[i * 3 + 1] > band.minY - 0.01 && Math.hypot(s.delta[i * 3], s.delta[i * 3 + 1], s.delta[i * 3 + 2]) > 1e-4) k++; return k; };
    const beforeL = count(L[0]), beforeR = count(R[0]), eyeR = eyeVerts(R[0]);
    assert.equal(keepEyeOnly(L[0], band), 0, 'nothing to remove from blinkLeft');
    const removed = keepEyeOnly(R[0], band);
    console.log(`    blinkRight: removed ${removed} vertices below the eyes (it slid the teeth ~2.5 cm sideways); ${eyeR} eye vertices kept`);
    assert.ok(removed >= 60 && removed < 200); assert.equal(count(R[0]), eyeR); assert.equal(count(L[0]), beforeL);
    let maxMove = 0; for (let i = 0; i < R[0].delta.length / 3; i++) maxMove = Math.max(maxMove, Math.hypot(R[0].delta[i * 3], R[0].delta[i * 3 + 1], R[0].delta[i * 3 + 2]));
    assert.ok(maxMove < 0.012, `largest remaining move ${maxMove.toFixed(4)} m: an eyelid, not the mouth`);
    assert.ok(beforeR > eyeR);
  });
  t('real face: how far each look already closes the eyes, so a wink on top closes them exactly once', () => {
    const c = (name) => ({ left: closureBy(L, shapesOf(name)), right: closureBy(R, shapesOf(name)) });
    const rows = Object.fromEntries(['blink', 'happy', 'relaxed', 'Seductive', 'Blushing', 'surprised'].map((k) => [k, c(k)]));
    for (const [k, v] of Object.entries(rows)) console.log(`    ${k.padEnd(9)} closes left ${v.left.toFixed(2)}, right ${v.right.toFixed(2)}`);
    for (const v of Object.values(rows)) assert.ok(Math.abs(v.left - v.right) < 0.08, 'both eyes alike (after the fix)');
    assert.ok(rows.blink.left > 0.9, 'blink closes the eye'); assert.ok(Math.abs(rows.happy.left) < 0.05, 'the smile leaves the eyes open');
    assert.ok(rows.Seductive.left > 0.25 && rows.Blushing.left > 0.2 && rows.relaxed.left > 0.3, 'these looks already half-close them');
    for (const [name, strength] of [['Seductive', 0.8], ['Blushing', 1.0], ['relaxed', 0.9]]) {     // strengths used by avatar.js
      for (const side of ['left', 'right']) {
        const already = strength * rows[name][side], w = winkWeights({ side, amount: 1 }, { [side]: already });
        const total = already + (side === 'left' ? w.blinkLeft : w.blinkRight);
        assert.ok(Math.abs(total - 1) < 1e-9, `${name} ${side}: eye closes to ${total}`);
      }
    }
  });
  t('real face, the way the app reads it (three-vrm objects): fixed once, closures and blink rules recorded', () => {
    // the same objects three-vrm builds: expressions with _binds {primitives: [Mesh], index, weight}, Mesh.geometry morph arrays
    const geoms = {}, ex = J.extensions.VRMC_vrm.expressions;
    const geometry = (node) => {
      if (geoms[node]) return geoms[node];
      const prim = J.meshes[J.nodes[node].mesh].primitives[0];
      return (geoms[node] = { uuid: 'mesh' + node, morphTargetsRelative: true, attributes: { position: { array: acc(prim.attributes.POSITION) } },
        morphAttributes: { position: prim.targets.map((tg) => ({ array: acc(tg.POSITION), needsUpdate: false })) } });
    };
    const expressions = Object.entries({ ...(ex.preset || {}), ...(ex.custom || {}) }).map(([name, e]) => ({
      expressionName: name, overrideBlink: e.overrideBlink || 'none',
      _binds: (e.morphTargetBinds || []).map((b) => ({ primitives: [{ geometry: geometry(b.node) }], index: b.index, weight: b.weight })) }));
    const em = { expressions, getExpression: (k) => expressions.find((e) => e.expressionName === k) };
    const face = prepareWinkFace(em);
    assert.ok(face.cleared >= 60 && face.cleared < 200, `cleared ${face.cleared}`);
    assert.equal(face.overrides.happy, 'block', 'the smile blocks blinking (lifted only during a wink)');
    assert.ok(face.closure.Seductive && face.closure.Blushing && face.closure.relaxed && face.closure.blink);
    assert.ok(!face.closure.happy, 'the smile does not close the eyes');
    assert.ok(prepareWinkFace(em).cleared === 0, 'running it again changes nothing');
    assert.equal(prepareWinkFace({ expressions: [], getExpression: () => undefined }), null, 'a model without winks: no winking, no errors');
  });
}
console.log(`\n${n} passed`);
