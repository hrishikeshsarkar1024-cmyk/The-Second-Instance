// VRM avatar: loading, BVH-derived clips (via clipcore), procedural idle (posecore), expressions, blinking,
// lip-sync, gaze modes and an auto-framing camera. three-vrm v3 API.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';
import { PoseDriver } from './posecore.js';
import { Clip, Animator, fromEulerXYZ } from './clipcore.js';
import { CameraRig } from './framing.js';
import { analyzeFrame } from './lipsync.js';
import { Winker, prepareWinkFace, winkWeights } from './wink.js';

const EMOTION_TO_EXPRESSION = {
  happy: 'happy', sad: 'sad', angry: 'angry', surprised: 'surprised', relaxed: 'relaxed',
  blushing: 'Blushing', seductive: 'Seductive', neutral: null,
};
const EMOTION_STRENGTH = { happy: 0.65, sad: 0.9, angry: 0.85, surprised: 0.9, relaxed: 0.9, blushing: 1.0, seductive: 0.8 };
const MOUTH = ['aa', 'ih', 'ou', 'ee', 'oh'];
const EMOTION_HOLD_S = 20;
// names the backend may send -> clip names
const POSTURE_ALIAS = { sit: 'sit_cross_leg', work: 'sit_cross_leg', rest: 'sit_relaxed', relax: 'sit_relaxed' };
const FRAME_BONES = ['hips', 'spine', 'chest', 'neck', 'head', 'leftShoulder', 'rightShoulder', 'leftUpperArm', 'rightUpperArm',
  'leftLowerArm', 'rightLowerArm', 'leftHand', 'rightHand', 'leftUpperLeg', 'rightUpperLeg', 'leftLowerLeg', 'rightLowerLeg',
  'leftFoot', 'rightFoot', 'leftToes', 'rightToes'];

export class Avatar {
  constructor(canvas, { bottomPx = 96 } = {}) {
    this.canvas = canvas; this.bottomPx = bottomPx;
    this.renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, premultipliedAlpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(30, 1, 0.1, 40);
    const key = new THREE.DirectionalLight(0xffffff, Math.PI); key.position.set(0.8, 1.6, 1.5);
    this.scene.add(key, new THREE.AmbientLight(0xffffff, 0.35));
    this.lookTarget = new THREE.Object3D(); this.scene.add(this.lookTarget);

    this.vrm = null; this.driver = null; this.anim = null; this.hipsBase = null;
    this.zoom = 1;                                   // user multiplier on the auto-fit (mouse wheel)
    this.clock = new THREE.Clock(); this.t = 0;
    this.emotion = 'neutral'; this.emotionSince = 0; this.exprWeights = {};
    this.nextBlink = 2; this.blinkT = -1; this.sleepEyes = 0;
    this.winker = new Winker(); this.winkFace = null; this.wk = null;   // winks (flirting): see wink.js
    this.analyser = null; this.timeBuf = null; this.freqBuf = null; this.mouth = Object.fromEntries(MOUTH.map((m) => [m, 0]));
    this.gazeMode = 'camera';                        // 'camera' = looks at you, 'cursor' = follows the mouse
    this.cursor = { x: 0, y: 0 }; this.cursorSmooth = { x: 0, y: 0 };
    this.rig = new CameraRig({ fovDeg: 30, bottomPx });   // auto-framing camera (see framing.js), seamless across window changes
    this.expected = null;                            // a window change the app asked for: {from, to} screen bounds
    this.pendingHit = null; this.onFrame = null;
    this._v = new THREE.Vector3(); this._q = new THREE.Quaternion();
    this.resize();
  }

  async load(url, poses, clipJson, onProgress) {
    this.driver = new PoseDriver(poses);
    const clips = {};
    for (const [name, json] of Object.entries(clipJson || {})) clips[name] = new Clip(name, json);
    this.anim = new Animator(clips);
    const loader = new GLTFLoader();
    loader.register((parser) => new VRMLoaderPlugin(parser));
    const gltf = await loader.loadAsync(url, (e) => onProgress && e.total && onProgress(e.loaded / e.total));
    const vrm = gltf.userData.vrm;
    if (!vrm) throw new Error('This file is not a VRM model.');
    try { VRMUtils.removeUnnecessaryVertices(gltf.scene); } catch (_) {}
    if (vrm.meta && vrm.meta.metaVersion === '0') VRMUtils.rotateVRM0(vrm);
    vrm.scene.traverse((o) => { o.frustumCulled = false; });
    this.scene.add(vrm.scene);
    this.vrm = vrm;
    const em = vrm.expressionManager;     // emotions must not freeze the mouth while she talks
    if (em) for (const e of em.expressions) { if (!MOUTH.includes(e.expressionName)) e.overrideMouth = 'none'; }
    try { this._prepareWinks(vrm); } catch (e) { console.warn('winks unavailable', e); this.winkFace = null; }
    const hips = vrm.humanoid.getNormalizedBoneNode('hips');
    this.hipsBase = hips ? hips.position.clone() : new THREE.Vector3(0, 0.86, 0);
    if (vrm.lookAt) vrm.lookAt.target = this.lookTarget;
    this.anim.poke(this.t);
    this.renderer.setAnimationLoop(() => this.frame());
    return vrm;
  }

  // ------------------------------------------------------------ winks
  // Reads the face once: where the eyes are, a wink shape that moves anything else gets that part removed (this model's
  // blinkRight also slides the teeth sideways), and how far each expression already closes each eye.
  _prepareWinks(vrm) {
    this.winkFace = prepareWinkFace(vrm.expressionManager);
    if (this.winkFace && this.winkFace.cleared) console.info(`winks: removed ${this.winkFace.cleared} non-eye vertices from the wink shapes`);
  }
  /** Wink `delay` seconds from now (side: 'left' | 'right', default either). Not while asleep, lying down or turned away. */
  wink({ delay = 0, side } = {}) {
    if (!this.vrm || !this.winkFace || !this.anim) return false;
    if (['sleep', 'transition', 'turned'].includes(this.anim.state) || this.anim.sleepiness > 0.2) return false;
    return this.winker.wink(this.t, { delay, side });
  }
  cancelWink() { this.winker.cancelPending(this.t); }

  // ------------------------------------------------------------ sizing
  resize() {
    const w = this.canvas.clientWidth || window.innerWidth, h = this.canvas.clientHeight || window.innerHeight;
    this.renderer.setSize(w, h, false);
    // she stays on exactly the same screen pixels; the camera then eases into the new window shape
    const ex = this.expected;
    let shift = null;
    if (ex && Math.abs(ex.to.width - w) <= 2 && Math.abs(ex.to.height - h) <= 2) {
      shift = { dx: ex.to.x - ex.from.x, dy: ex.to.y - ex.from.y }; this.expected = null;
    }
    this.rig.resize(w, h, shift);                    // (no shift known: the bottom-right corner stayed put)
  }
  /** The app is about to change the window from `from` to `to` (screen bounds). */
  expectResize(from, to) { this.expected = from && to ? { from, to } : null; }
  /** Frame her into this rectangle of the window (pixels), e.g. the part that remains after the window shrinks; null = all of it. */
  setViewport(rect) { this.rig.frameInto(rect); }
  /** true: keep her current size (no zooming in when she kneels or lies down); false: fill the window again. */
  holdSize(on) { this.rig.holdSize(on); }
  get cameraSettled() { return this.rig.settled; }
  setZoom(z) { this.zoom = Math.min(1.8, Math.max(0.6, z)); }

  // ------------------------------------------------------------ controls from the app
  setEmotion(name) {
    name = (name || 'neutral').toLowerCase();
    if (!(name in EMOTION_TO_EXPRESSION)) name = 'neutral';
    this.emotion = name; this.emotionSince = this.t;
  }
  playGesture(name) {
    if (!this.anim) return false;
    if (this.anim.has(name)) return this.anim.playAction(name, this.t);
    return this.driver.play(name, this.t);            // procedural fallback (e.g. nod)
  }
  setPosture(name) {
    if (!this.anim) return false;
    const clip = POSTURE_ALIAS[name] || name;
    if (clip === 'stand' || this.anim.has(clip)) { this.driver.setPosture('stand'); return this.anim.setPosture(clip, this.t); }
    this.anim.setPosture('stand', this.t);            // clip missing: procedural sit/rest from poses.json
    return this.driver.setPosture(name);
  }
  get posture() { return this.anim ? this.anim.postureName : 'stand'; }
  // Opening an app for you: she turns to face the PC (turnaround), stays turned, then turns back. Only from standing.
  turnToPc() {
    if (!this.anim || !this.anim.trans.turned || !['stand', 'turned'].includes(this.posture)) return false;
    return this.anim.setPosture('turned', this.t);
  }
  turnBack() { if (this.anim && this.posture === 'turned') this.anim.setPosture('stand', this.t); }
  get facingPc() { return !!this.anim && !this.anim.seq && this.anim.posture.name === 'turned'; }
  setSpeaking(on) { if (this.anim) this.anim.setSpeaking(!!on, this.t); }
  poke() { if (this.anim) this.anim.poke(this.t); }
  setGazeMode(mode) { this.gazeMode = mode === 'cursor' ? 'cursor' : 'camera'; }
  setCursor(x, y) { this.cursor.x = Math.max(-1, Math.min(1, x)); this.cursor.y = Math.max(-1, Math.min(1, y)); }
  attachAudio(analyser) {
    this.analyser = analyser;
    this.timeBuf = analyser ? new Float32Array(analyser.fftSize) : null;
    this.freqBuf = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;
  }
  requestHitTest(clientX, clientY, cb) { this.pendingHit = { x: clientX, y: clientY, cb }; }

  // ------------------------------------------------------------ per-frame
  frame() {
    const dt = Math.min(this.clock.getDelta(), 0.1); this.t += dt;
    if (!this.vrm) return;
    const ease = (k) => 1 - Math.exp(-k * dt);
    const state = this.anim.state;                    // idle | speaking | action | fidget | transition | sleep | turned
    const hum = this.vrm.humanoid;

    // gaze: only follows the cursor when asked; otherwise looks at you (the camera)
    const follow = this.gazeMode === 'cursor' && !['sleep', 'fidget', 'transition', 'turned'].includes(state);
    this.cursorSmooth.x += ((follow ? this.cursor.x : 0) - this.cursorSmooth.x) * ease(6);
    this.cursorSmooth.y += ((follow ? this.cursor.y : 0) - this.cursorSmooth.y) * ease(6);
    const look = { yaw: this.cursorSmooth.x * 0.6, pitch: this.cursorSmooth.y * 0.3 };

    // procedural standing pose (idle breathing, nod, fallback poses) -> quaternions
    const eul = this.driver.step(this.t, dt, look);
    const bones = {};
    for (const [b, e] of Object.entries(eul)) bones[b] = fromEulerXYZ(e[0], e[1], e[2]);
    const proc = { bones, hips: [this.hipsBase.x, this.hipsBase.y + this.driver.hipsY, this.hipsBase.z] };

    // clips on top (posture loops, wave/hug/kiss, speaking, idle fidgets)
    const pose = this.anim.evaluate(this.t, proc);
    this.touched = this.touched || new Set();
    for (const b of this.touched) {                  // bones a finished clip moved but the current pose does not drive
      if (!(b in pose.bones)) { const n = hum.getNormalizedBoneNode(b); if (n) n.quaternion.identity(); this.touched.delete(b); }
    }
    for (const [b, q] of Object.entries(pose.bones)) {
      const node = hum.getNormalizedBoneNode(b);
      if (node) { node.quaternion.set(q[0], q[1], q[2], q[3]); this.touched.add(b); }
    }
    if (follow && this.anim.postureName !== 'stand') {     // seated: still turn the head towards the cursor a little
      const head = hum.getNormalizedBoneNode('head');
      if (head) head.quaternion.multiply(this._q.setFromEuler(new THREE.Euler(look.pitch * 0.35, look.yaw * 0.35, 0)));
    }
    this.wk = ['sleep', 'transition', 'turned'].includes(state) ? null : this.winker.sample(this.t);
    if (this.wk) {                                    // winking: the head tips a little towards that eye (about 4 degrees)
      const head = hum.getNormalizedBoneNode('head');
      if (head) head.quaternion.multiply(this._q.setFromEuler(new THREE.Euler(0.02 * this.wk.tilt, 0, (this.wk.side === 'left' ? -1 : 1) * 0.07 * this.wk.tilt)));
    }
    const hips = hum.getNormalizedBoneNode('hips');
    if (hips) hips.position.set(pose.hips[0], pose.hips[1], pose.hips[2]);

    this.updateEyes(state, follow);
    this.updateExpressions(dt, ease, state);
    this.updateLipSync(dt, ease);
    this.vrm.update(dt);
    this.updateCamera(dt, ease, state);
    this.renderer.render(this.scene, this.camera);

    if (this.pendingHit) {                       // read the pixel under the cursor right after drawing (click-through)
      const { x, y, cb } = this.pendingHit; this.pendingHit = null;
      const gl = this.renderer.getContext(), pr = this.renderer.getPixelRatio(), px = new Uint8Array(4);
      gl.readPixels(Math.floor(x * pr), Math.floor(gl.drawingBufferHeight - y * pr), 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
      cb(px[3] > 16);
    }
    if (this.onFrame) this.onFrame(dt);
  }

  updateEyes(state, follow) {
    const head = this.vrm.humanoid.getNormalizedBoneNode('head');
    if (!head) return;
    const hp = head.getWorldPosition(this._v.set(0, 0, 0)).clone();
    if (['fidget', 'sleep', 'transition', 'turned'].includes(state)) {   // eyes follow the head (feet / hands, lying down, facing the PC)
      const fwd = new THREE.Vector3(0, 0, 1).applyQuaternion(head.getWorldQuaternion(this._q));
      this.lookTarget.position.copy(hp.addScaledVector(fwd, 2));
    } else if (follow) {
      this.lookTarget.position.set(this.cursorSmooth.x * 1.6, hp.y - this.cursorSmooth.y * 0.9, hp.z + 1.5);
    } else {
      this.lookTarget.position.copy(this.camera.position);   // eye contact
    }
  }

  updateCamera(dt, ease, state) {
    const hum = this.vrm.humanoid, pts = [];
    for (const b of FRAME_BONES) {
      const n = hum.getNormalizedBoneNode(b);
      if (n) { const p = n.getWorldPosition(new THREE.Vector3()); pts.push([p.x, p.y, p.z]); }
    }
    const head = hum.getNormalizedBoneNode('head');
    if (head) {                                     // top of the head / hair is ~22 cm above the head bone
      const up = new THREE.Vector3(0, 1, 0).applyQuaternion(head.getWorldQuaternion(this._q));
      const p = head.getWorldPosition(new THREE.Vector3()).addScaledVector(up, 0.24); pts.push([p.x, p.y, p.z]);
    }
    // The view is never rolled: while sleeping she lies horizontally, framed to fit the window's width.
    // Calm camera (eases at 2.5/s): follows her without bobbing on every motion, and glides through window changes.
    this.rig.zoom = this.zoom;
    const c = this.rig.update(pts, dt), v = c.view;
    this.camera.position.set(...c.position); this.camera.up.set(...c.up); this.camera.lookAt(...c.target);
    this.camera.aspect = v.fullWidth / v.fullHeight;
    this.camera.setViewOffset(v.fullWidth, v.fullHeight, v.x, v.y, v.width, v.height);   // also updates the projection
  }

  updateExpressions(dt, ease, state) {
    const em = this.vrm.expressionManager; if (!em) return;
    const sleepy = this.anim.sleepiness;              // 0..1: rises while she lies down, falls while she gets up
    const asleep = sleepy > 0.5;
    if (this.emotion !== 'neutral' && this.t - this.emotionSince > EMOTION_HOLD_S) this.emotion = 'neutral';
    const wanted = asleep ? 'relaxed' : EMOTION_TO_EXPRESSION[this.emotion];
    for (const name of ['happy', 'sad', 'angry', 'surprised', 'relaxed', 'Blushing', 'Seductive']) {
      const target = name === wanted ? (asleep ? 0.5 : (EMOTION_STRENGTH[this.emotion] ?? 0.9)) : 0;
      const w = this.exprWeights[name] = (this.exprWeights[name] || 0) + (target - (this.exprWeights[name] || 0)) * ease(7);
      em.setValue(name, w < 0.001 ? 0 : w);
    }
    this.sleepEyes += (sleepy - this.sleepEyes) * ease(4);
    this.nextBlink -= dt;
    if (this.nextBlink <= 0 && this.blinkT < 0 && !this.winker.blocksBlink(this.t)) {
      this.blinkT = 0; this.nextBlink = 2 + Math.random() * 4.5; if (Math.random() < 0.15) this.nextBlink = 0.35;
    }
    let blink = 0;
    if (this.blinkT >= 0) { this.blinkT += dt; const p = this.blinkT / 0.2; blink = p < 1 ? Math.sin(p * Math.PI) : 0; if (p >= 1) this.blinkT = -1; }
    em.setValue('blink', Math.max(blink, this.sleepEyes));
    this.updateWink(em);
  }

  // One eye closes. The model blocks blinking while she smiles (and dims it with some other looks); during a wink that rule
  // is lifted, and the wink only adds the closing the current look has not already done, so the lid closes exactly once.
  updateWink(em) {
    const f = this.winkFace; if (!f) return;
    const wk = this.wk && this.wk.amount > 0 ? this.wk : null;
    for (const e of em.expressions) {
      const orig = f.overrides[e.expressionName];
      if (orig !== undefined) e.overrideBlink = wk ? 'none' : orig;
    }
    const closed = { left: 0, right: 0 };
    if (wk) for (const [name, c] of Object.entries(f.closure)) {
      const w = em.getValue(name) || 0; closed.left += w * c.left; closed.right += w * c.right;
    }
    const w = winkWeights(wk, closed);
    em.setValue('blinkLeft', w.blinkLeft); em.setValue('blinkRight', w.blinkRight);
  }

  updateLipSync(dt, ease) {
    const em = this.vrm.expressionManager; if (!em) return;
    let tgt = { aa: 0, ih: 0, ou: 0, ee: 0, oh: 0 };
    if (this.analyser) {
      this.analyser.getFloatTimeDomainData(this.timeBuf);
      this.analyser.getByteFrequencyData(this.freqBuf);
      tgt = analyzeFrame(this.timeBuf, this.freqBuf, this.analyser.context.sampleRate);
    }
    for (const m of MOUTH) {
      this.mouth[m] += (tgt[m] - this.mouth[m]) * ease(tgt[m] > this.mouth[m] ? 28 : 14);
      em.setValue(m, this.mouth[m] < 0.01 ? 0 : this.mouth[m]);
    }
  }
}
