// Pure animation logic (no three.js): BVH-derived clips, posture loops, one-shot actions, a speaking layer and idle fidgets,
// all blended with quaternion slerp. Quaternions are [x, y, z, w] arrays. Unit-tested in Node (tests/test_clipcore.mjs).

export const ID = [0, 0, 0, 1];
const smooth = (x) => { x = Math.min(1, Math.max(0, x)); return x * x * (3 - 2 * x); };
// Time warps for clips that start or stop abruptly (x = 0..1 through the clip). 'in' starts from rest and ends at the clip's
// own speed; 'out' the reverse; 'both' = smoothstep. They act on clip time, so a clip played backwards gets the same treatment.
const EASE = { in: (x) => x * x * (2 - x), out: (x) => x * (1 + x - x * x), both: smooth };

export function slerp(a, b, t) {
  let [bx, by, bz, bw] = b;
  let d = a[0] * bx + a[1] * by + a[2] * bz + a[3] * bw;
  if (d < 0) { d = -d; bx = -bx; by = -by; bz = -bz; bw = -bw; }
  if (d > 0.9995) {                                       // nearly equal: normalized lerp
    const r = [a[0] + (bx - a[0]) * t, a[1] + (by - a[1]) * t, a[2] + (bz - a[2]) * t, a[3] + (bw - a[3]) * t];
    const n = Math.hypot(...r); return r.map((v) => v / n);
  }
  const th = Math.acos(d), s = Math.sin(th), wa = Math.sin((1 - t) * th) / s, wb = Math.sin(t * th) / s;
  return [a[0] * wa + bx * wb, a[1] * wa + by * wb, a[2] * wa + bz * wb, a[3] * wa + bw * wb];
}
export function qmul(a, b) {
  return [a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1], a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
          a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3], a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2]];
}
export function fromEulerXYZ(x, y, z) {                   // same convention as THREE.Euler(x, y, z, 'XYZ')
  const c1 = Math.cos(x / 2), c2 = Math.cos(y / 2), c3 = Math.cos(z / 2), s1 = Math.sin(x / 2), s2 = Math.sin(y / 2), s3 = Math.sin(z / 2);
  return [s1 * c2 * c3 + c1 * s2 * s3, c1 * s2 * c3 - s1 * c2 * s3, c1 * c2 * s3 + s1 * s2 * c3, c1 * c2 * c3 - s1 * s2 * s3];
}
const lerp3 = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];

export class Clip {
  constructor(name, json) {
    this.name = name; this.fps = json.fps; this.frames = json.frames;
    this.duration = (json.frames - 1) / json.fps;
    this.bones = {}; for (const [b, arr] of Object.entries(json.bones)) this.bones[b] = Float32Array.from(arr);
    this.hips = Float32Array.from(json.hips);
  }
  _at(u) {                                                // u in seconds, clamped to the clip
    const f = Math.min(this.frames - 1, Math.max(0, u * this.fps)), i = Math.floor(f), j = Math.min(this.frames - 1, i + 1), t = f - i;
    const bones = {};
    for (const [b, a] of Object.entries(this.bones)) {
      bones[b] = slerp([a[i * 4], a[i * 4 + 1], a[i * 4 + 2], a[i * 4 + 3]], [a[j * 4], a[j * 4 + 1], a[j * 4 + 2], a[j * 4 + 3]], t);
    }
    const h = this.hips;
    return { bones, hips: lerp3([h[i * 3], h[i * 3 + 1], h[i * 3 + 2]], [h[j * 3], h[j * 3 + 1], h[j * 3 + 2]], t) };
  }
  // Time (s) of the frame that looks most like `pose` (fingers ignored). Used to enter a loop where the previous clip left off.
  bestMatchTime(pose, loop = true) {
    const P = loop ? this.duration - Math.min(0.6, this.duration / 3) : this.duration;
    let best = 0, bestD = Infinity;
    for (let f = 0; f / this.fps < P; f++) {
      const fr = this._at(f / this.fps); let d = 0;
      for (const [b, q] of Object.entries(pose.bones)) {
        const r = fr.bones[b]; if (!r || FINGERS.test(b)) continue;
        d += 1 - Math.min(1, Math.abs(q[0] * r[0] + q[1] * r[1] + q[2] * r[2] + q[3] * r[3]));
      }
      if (pose.hips && fr.hips) d += 2 * Math.hypot(pose.hips[0] - fr.hips[0], pose.hips[1] - fr.hips[1], pose.hips[2] - fr.hips[2]);
      if (d < bestD) { bestD = d; best = f / this.fps; }
    }
    return best;
  }
  // loop=true: seamless loop of period (duration - seam); the first `seam` seconds crossfade from the clip's tail.
  sample(t, loop = false, seam = 0.6) {
    if (!loop) return this._at(t);
    seam = Math.min(seam, this.duration / 3);
    const P = this.duration - seam, u = ((t % P) + P) % P;
    if (u >= seam) return this._at(u);
    return blendPose(this._at(u + P), this._at(u), u / seam);
  }
}

// Blend two poses; `mask(bone)` limits which bones change, `hips` toggles root translation.
export function blendPose(a, b, w, mask = null, hips = true) {
  if (w <= 0) return a;
  const out = { bones: { ...a.bones }, hips: a.hips };
  for (const name of new Set([...Object.keys(a.bones), ...Object.keys(b.bones)])) {
    if (mask && !mask(name)) continue;
    out.bones[name] = w >= 1 ? (b.bones[name] || ID) : slerp(a.bones[name] || ID, b.bones[name] || ID, w);
  }
  if (hips && b.hips) out.hips = w >= 1 ? b.hips : lerp3(a.hips, b.hips, w);
  return out;
}

const UPPER = /^(spine|chest|upperChest|neck|head|(left|right)(Shoulder|UpperArm|LowerArm|Hand|Thumb|Index|Middle|Ring|Little).*)$/;
const HEAD = /^(neck|head)$/;
const FINGERS = /(Thumb|Index|Middle|Ring|Little)/;
// Postures reached through a chain of clips. `enter` is played to get into the posture from standing; `exit` to get back up.
// Without an `exit`, the `enter` chain is played backwards (sleep: there is no recorded get-up motion).
export const TRANSITIONS = {
  sleep: { enter: ['sleep1', 'sleep2'] },
  sit_relaxed: { enter: ['standtorelax'], exit: ['relaxtostand'] },
  // sit_start (stand -> normal sit) + sit_cross (generated: crosses the left leg over the right) ... and back:
  // sit_uncross (generated) + sit_end (normal sit -> stand)
  sit_cross_leg: { enter: ['sit_start', 'sit_cross'], exit: ['sit_uncross', 'sit_end'] },
  // turning to face the PC (while she opens an app for you), then holding it; turning back is the same take played backwards.
  // The take starts mid-turn, so it is eased in: she starts from rest, and comes to rest again when she has turned back.
  turned: { enter: ['turnaround'], ease: { turnaround: 'in' } },
};
export const upperBody = (b) => UPPER.test(b);

export class Animator {
  /** clips: {name: Clip}. Postures other than 'stand' and all actions must be clip names. */
  constructor(clips, { rng = Math.random, fidgets = ['lookatfeet', 'lookathands'], idleDelay = 14, transitions = TRANSITIONS } = {}) {
    this.clips = clips; this.rng = rng; this.idleDelay = idleDelay;
    this.fidgets = fidgets.filter((f) => clips[f]);
    this.trans = {};                                      // posture -> {enter: [...], exit: [...] | null}
    for (const [p, t] of Object.entries(transitions)) {
      const enter = Array.isArray(t) ? t : t.enter, exit = Array.isArray(t) ? null : (t.exit || null);
      if (!clips[p] || !enter.every((c) => clips[c])) continue;
      this.trans[p] = { enter, exit: exit && exit.every((c) => clips[c]) ? exit : null, ease: (!Array.isArray(t) && t.ease) || {} };
    }
    this.posture = { name: 'stand', t0: -1e9 };
    this.seq = null;                                      // running chain: {segs:[{clip,a,b,speed,ease}], i, segT0, then, chain, dir, progress}
    this.fade = null;                                     // crossfade from a frozen pose: {from, t0, dur}
    this.lastBase = null;
    this.action = null;                                   // {name, t0, end, fidget}
    this.speak = { on: false, t0: 0, w: 0, offset: 0 };
    this.lastActivity = 0; this.nextFidget = 0; this.lastT = null;
    this.POSTURE_FADE = 1.2; this.IN = 0.35; this.OUT = 0.5;
    this.ENTER_SPEED = 1.0; this.EXIT_SPEED = 1.15;      // getting up is the lying-down motion played backwards, a bit quicker
  }
  has(name) { return !!this.clips[name]; }
  get postureName() { return this.seq ? this.seq.then : this.posture.name; }
  get state() {
    if (this.seq) return 'transition';
    if (this.posture.name === 'sleep') return 'sleep';
    if (this.posture.name === 'turned') return 'turned';           // facing the PC, away from you
    if (this.action) return this.action.fidget ? 'fidget' : 'action';
    return this.speak.on ? 'speaking' : 'idle';
  }
  /** 0 = wide awake ... 1 = asleep. Rises while she lies down (eyes close near the end), falls as she gets up. */
  get sleepiness() {
    if (this.seq && this.seq.chain === 'sleep') return Math.min(1, Math.max(0, (this.seq.progress - 0.55) / 0.4));
    return !this.seq && this.posture.name === 'sleep' ? 1 : 0;
  }
  poke(now) { this.lastActivity = now; this.nextFidget = Math.max(this.nextFidget, now + this.idleDelay); }
  _fadeFrom(now, dur) { if (this.lastBase) this.fade = { from: this.lastBase, t0: now, dur }; }
  _stopActions(now) { if (this.action) this.action.end = Math.min(this.action.end, now + this.OUT); }
  _startSeq(segs, then, chain, dir, now, fade) {
    this.seq = { segs, i: 0, segT0: now, then, chain, dir, progress: dir === 'enter' ? 0 : 1 };
    if (fade) this._fadeFrom(now, fade);
    this._stopActions(now);
  }
  // Play the running chain backwards from exactly where she is now (no pop).
  _reverseFromHere(now) {
    const s = this.seq, g = s.segs[s.i], speed = s.dir === 'enter' ? this.EXIT_SPEED : this.ENTER_SPEED;
    const e = Math.max(0, now - s.segT0), u = g.a + Math.sign(g.b - g.a) * Math.min(Math.abs(g.b - g.a), e * g.speed);
    const segs = [{ clip: g.clip, a: u, b: g.a, speed, ease: g.ease }];
    for (let j = s.i - 1; j >= 0; j--) segs.push({ clip: s.segs[j].clip, a: s.segs[j].b, b: s.segs[j].a, speed, ease: s.segs[j].ease });
    return segs;
  }

  setPosture(name, now) {
    if (name !== 'stand' && !this.clips[name]) return false;
    if (name === this.postureName) return true;
    this.poke(now);
    if (this.seq) {
      const s = this.seq;
      if ((s.dir === 'enter' && name !== s.chain) || (s.dir === 'exit' && name === s.chain)) {
        const dir = s.dir === 'enter' ? 'exit' : 'enter';
        this._startSeq(this._reverseFromHere(now), name, s.chain, dir, now, 0.2);
      } else s.then = name;                               // still getting up; just change where she ends up
      return true;
    }
    const from = this.posture.name;
    if (this.trans[from]) {                               // leaving: its own get-up clip (relaxtostand), or the entry chain backwards.
      const t = this.trans[from];                         // If `name` has an entry chain too, that plays once she is up.
      const segs = t.exit
        ? t.exit.map((c) => ({ clip: c, a: 0, b: this.clips[c].duration, speed: 1, ease: t.ease[c] }))
        : [...t.enter].reverse().map((c) => ({ clip: c, a: this.clips[c].duration, b: 0, speed: this.EXIT_SPEED, ease: t.ease[c] }));
      this._startSeq(segs, name, from, 'exit', now, t.exit ? 0.5 : 0.6);
      return true;
    }
    if (this.trans[name]) {                               // e.g. stand -> sleep: sleep1, sleep2, then the loop
      this._startSeq(this._enterSegs(name), name, name, 'enter', now, from === 'stand' ? 0.6 : this.POSTURE_FADE);
      return true;
    }
    this._fadeFrom(now, this.POSTURE_FADE);
    this.posture = { name, t0: now };
    if (this.action && this.action.fidget) this.action.end = Math.min(this.action.end, now + this.OUT);
    return true;
  }
  _enterSegs(name) {
    const t = this.trans[name];
    return t.enter.map((c) => ({ clip: c, a: 0, b: this.clips[c].duration, speed: this.ENTER_SPEED, ease: t.ease[c] }));
  }
  // clip time shown for linear clip time u of segment g (its ease, if any, warps it; 0 and the clip's end stay put)
  _warp(g, u) {
    const f = EASE[g.ease]; if (!f) return u;
    const D = this.clips[g.clip].duration; return D * f(Math.min(1, Math.max(0, u / D)));
  }
  playAction(name, now, fidget = false) {
    const c = this.clips[name];
    if (!c || this.seq || this.posture.name === 'sleep') return false;
    this.action = { name, t0: now, end: now + c.duration, fidget };
    if (!fidget) this.poke(now);
    return true;
  }
  setSpeaking(on, now) {
    if (on && !this.speak.on) {
      this.speak = { ...this.speak, on: true, t0: now, offset: this.clips.speak ? this.rng() * this.clips.speak.duration : 0 };
      if (this.action && this.action.fidget) this.action.end = Math.min(this.action.end, now + this.OUT);   // stop fidgeting to talk
    } else if (!on) this.speak.on = false;
    this.poke(now);
  }

  _seqPose(now) {
    const s = this.seq, { enter, exit } = this.trans[s.chain];
    const span = (list) => list.reduce((t, c) => t + this.clips[c].duration, 0);
    for (;;) {
      const g = s.segs[s.i], dur = Math.abs(g.b - g.a) / g.speed, e = now - s.segT0;
      if (e < dur) {
        const u = this._warp(g, g.a + Math.sign(g.b - g.a) * e * g.speed);
        // progress = how far "into" the posture she is (0 standing ... 1 settled), whichever clip is playing
        if (enter.includes(g.clip)) s.progress = (span(enter.slice(0, enter.indexOf(g.clip))) + u) / span(enter);
        else if (exit) s.progress = 1 - (span(exit.slice(0, exit.indexOf(g.clip))) + u) / span(exit);
        return this.clips[g.clip].sample(u);
      }
      const end = this.clips[g.clip].sample(this._warp(g, g.b)), tEnd = s.segT0 + dur;
      if (s.i + 1 < s.segs.length) {                      // next clip of the chain, with a short blend over any small mismatch
        s.i++; s.segT0 = tEnd; this.fade = { from: end, t0: tEnd, dur: 0.3 }; continue;
      }
      // chain finished: settle into the posture
      this.seq = null;
      const name = s.then;
      if (name !== s.chain && this.trans[name]) {         // she is up again, and was asked for another chained posture meanwhile
        this._startSeq(this._enterSegs(name), name, name, 'enter', tEnd, 0);   // (e.g. "sit with me" while turning back)
        this.fade = { from: end, t0: tEnd, dur: 0.6 };
        return this._seqPose(now);
      }
      if (name !== 'stand' && this.clips[name]) {
        const c = this.clips[name];
        const off = s.dir === 'enter' ? c.bestMatchTime(end) : 0;   // enter the loop at the frame closest to where she is
        this.posture = { name, t0: tEnd - off };
      } else this.posture = { name: 'stand', t0: tEnd };
      this.fade = { from: end, t0: tEnd, dur: s.dir === 'enter' ? 0.9 : (name === 'stand' ? 0.7 : this.POSTURE_FADE) };
      return null;
    }
  }

  /** proc: procedural standing pose {bones: {name: quat}, hips: [x,y,z]} -> final pose. */
  evaluate(now, proc) {
    const dt = this.lastT === null ? 0 : Math.min(0.1, Math.max(0, now - this.lastT)); this.lastT = now;
    // 1) posture: a running chain, a looping posture clip, or the procedural standing pose; plus any crossfade
    let pose = this.seq ? this._seqPose(now) : null;
    if (!pose) pose = this.posture.name === 'stand' ? proc : this.clips[this.posture.name].sample(now - this.posture.t0, true);
    if (this.fade) {
      const w = smooth((now - this.fade.t0) / this.fade.dur);
      if (w >= 1) this.fade = null; else pose = blendPose(this.fade.from, pose, w);
    }
    this.lastBase = pose;
    const standing = !this.seq && this.posture.name === 'stand';
    const asleep = !!this.seq || this.posture.name === 'sleep';

    // 2) speaking layer (casual talk): full body when standing, head/neck nods when seated, nothing while asleep / lying down
    const target = this.speak.on && !asleep && this.clips.speak ? 1 : 0;
    this.speak.w += (target - this.speak.w) * (1 - Math.exp(-4 * dt));
    if (this.speak.w > 0.01 && this.clips.speak) {
      const s = this.clips.speak.sample(now - this.speak.t0 + this.speak.offset, true);
      pose = standing ? blendPose(pose, s, this.speak.w) : blendPose(pose, s, this.speak.w * 0.6, (b) => HEAD.test(b), false);
    }

    // 3) one-shot action (wave / hug / kiss / idle fidget); upper body only when sitting
    if (this.action) {
      const a = this.action, c = this.clips[a.name], t = now - a.t0;
      if (now >= a.end) this.action = null;
      else {
        const env = smooth(t / this.IN) * smooth((a.end - now) / this.OUT);
        pose = blendPose(pose, c.sample(t), env, standing ? null : upperBody, standing);
      }
    }

    // 4) idle fidgets when she has been left alone for a while
    if (standing && !this.action && !this.speak.on && this.fidgets.length &&
        now - this.lastActivity > this.idleDelay && now >= this.nextFidget) {
      this.playAction(this.fidgets[Math.floor(this.rng() * this.fidgets.length)], now, true);
      this.nextFidget = now + this.clips[this.action.name].duration + 18 + this.rng() * 25;
    }
    return pose;
  }
}
