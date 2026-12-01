// Pure pose logic (no three.js): base pose + posture + keyframed gestures + idle motion, smoothed. Unit-tested in Node.
const smooth = (x) => { x = Math.min(1, Math.max(0, x)); return x * x * (3 - 2 * x); };
const lerp3 = (a, b, f) => [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];

export class PoseDriver {
  constructor(poses) {
    this.P = poses;
    this.posture = 'stand';
    this.gesture = null;          // { name, t0 }
    this.cur = {};                // bone -> smoothed [x,y,z]
    this.hipsY = 0;
    this.rate = 12;               // smoothing speed (1/s)
    this.bones = new Set([...Object.keys(poses.base), ...Object.keys(poses.fingers_relaxed),
      ...Object.values(poses.postures).flatMap((p) => Object.keys(p.bones)),
      ...Object.values(poses.gestures).flatMap((g) => [...g.keys.flatMap((k) => Object.keys(k.bones)), ...g.osc.map((o) => o.bone)]),
      'hips', 'spine', 'chest', 'upperChest', 'neck', 'head', 'leftShoulder', 'rightShoulder']);
  }
  setPosture(name) { if (this.P.postures[name]) this.posture = name; return !!this.P.postures[name]; }
  play(name, now) { if (this.P.gestures[name]) { this.gesture = { name, t0: now }; return true; } return false; }
  get gestureName() { return this.gesture ? this.gesture.name : null; }

  _keyPose(g, p, bone, fallback) {
    const ks = g.keys; const val = (k) => k.bones[bone] || fallback;
    if (p <= ks[0].t) return val(ks[0]);
    for (let i = 0; i < ks.length - 1; i++) {
      if (p <= ks[i + 1].t) return lerp3(val(ks[i]), val(ks[i + 1]), smooth((p - ks[i].t) / (ks[i + 1].t - ks[i].t)));
    }
    return val(ks[ks.length - 1]);
  }

  // Un-smoothed target for time `now` (seconds). `look` = {yaw, pitch} radians added to head/neck.
  targets(now, look = { yaw: 0, pitch: 0 }) {
    const eul = {};
    const P = this.P, post = P.postures[this.posture];
    for (const b of this.bones) eul[b] = [...(P.base[b] || P.fingers_relaxed[b] || [0, 0, 0])];
    for (const [b, v] of Object.entries(post.bones)) eul[b] = [...v];

    const g = this.gesture && P.gestures[this.gesture.name];
    if (g) {
      const t = now - this.gesture.t0;
      if (t > g.duration) this.gesture = null;
      else {
        const env = smooth(t / g.in) * smooth((g.duration - t) / g.out);
        if (g.keys.length) {
          const names = new Set(g.keys.flatMap((k) => Object.keys(k.bones)));
          for (const b of names) eul[b] = lerp3(eul[b] || [0, 0, 0], this._keyPose(g, t / g.duration, b, eul[b] || [0, 0, 0]), env);
        }
        for (const o of g.osc) {
          const e = eul[o.bone] || (eul[o.bone] = [0, 0, 0]);
          e[o.axis] += env * ((o.amp || 0) * Math.sin(2 * Math.PI * o.hz * t) + (o.bias || 0));
        }
      }
    }
    // idle: breathing, a slow sway, tiny head drift
    const add = (b, x, y, z) => { const e = eul[b] || (eul[b] = [0, 0, 0]); e[0] += x; e[1] += y; e[2] += z; };
    add('chest', Math.sin(now * 1.55) * 0.012, 0, 0);
    add('upperChest', Math.sin(now * 1.55 + 0.4) * 0.008, 0, 0);
    add('spine', 0, Math.sin(now * 0.37) * 0.015, Math.sin(now * 0.29) * 0.012);
    add('head', Math.sin(now * 0.61) * 0.012, Math.sin(now * 0.43) * 0.02, Math.sin(now * 0.33) * 0.015);
    add('leftShoulder', 0, 0, Math.sin(now * 1.55) * 0.006);
    add('rightShoulder', 0, 0, -Math.sin(now * 1.55) * 0.006);
    // gaze: head follows the target, neck a little
    add('head', look.pitch * 0.35, look.yaw * 0.35, 0);
    add('neck', look.pitch * 0.15, look.yaw * 0.15, 0);
    return { eul, hipsY: post.hipsY || 0 };
  }

  step(now, dt, look) {
    const { eul, hipsY } = this.targets(now, look);
    const f = 1 - Math.exp(-this.rate * Math.min(dt, 0.1));
    for (const [b, t] of Object.entries(eul)) {
      const c = this.cur[b] || (this.cur[b] = [...t]);
      c[0] += (t[0] - c[0]) * f; c[1] += (t[1] - c[1]) * f; c[2] += (t[2] - c[2]) * f;
    }
    this.hipsY += (hipsY - this.hipsY) * f;
    return this.cur;
  }
}
