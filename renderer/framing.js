// Pure camera maths: keep her whole body in view, as large as the window (or a part of it) allows.
const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const mul = (a, k) => [a[0] * k, a[1] * k, a[2] * k];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (a) => mul(a, 1 / Math.hypot(...a));
const lerp = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];

// dir: from her towards the camera (default: in front of her). upHint: which world direction is "up" on screen.
export function frameCamera(points, { dir = [0, 0, 1], upHint = [0, 1, 0], aspect = 0.4, fovDeg = 30, bottomFrac = 0.12, topFrac = 0.02,
                                      margin = 1.06, zoom = 1, maxPpm = 0, heightPx = 0 } = {}) {
  dir = norm(dir);
  let uh = add(upHint, mul(dir, -dot(upHint, dir)));          // keep "up" perpendicular to the view direction
  if (Math.hypot(...uh) < 1e-6) uh = [0, 1, 0];
  upHint = norm(uh);
  const right = norm(cross(mul(dir, -1), upHint));
  const up = cross(right, mul(dir, -1));
  let r0 = Infinity, r1 = -Infinity, u0 = Infinity, u1 = -Infinity, d0 = Infinity, d1 = -Infinity;
  for (const p of points) {
    const r = dot(p, right), u = dot(p, up), d = dot(p, dir);
    r0 = Math.min(r0, r); r1 = Math.max(r1, r); u0 = Math.min(u0, u); u1 = Math.max(u1, u); d0 = Math.min(d0, d); d1 = Math.max(d1, d);
  }
  const usable = 1 - bottomFrac - topFrac;                   // part of the window height not covered by the input bar
  // the bar only covers the bottom, so it limits how tall she may be, not how wide (lying down she fills the width)
  const tan = Math.tan((fovDeg * Math.PI / 180) / 2), cd = (d0 + d1) / 2;
  let V = Math.max((u1 - u0) / usable, (r1 - r0) / aspect) * margin / zoom;   // visible world height at the nearest plane
  // maxPpm: never bigger than that many pixels per metre (measured in the middle of her depth, over heightPx pixels)
  if (maxPpm && heightPx) V = Math.max(V, heightPx / maxPpm - 2 * (d1 - cd) * tan);
  const cu = (u0 + u1) / 2 - V * (bottomFrac - topFrac) / 2; // push the subject up, above the bar
  const target = add(add(mul(right, (r0 + r1) / 2), mul(up, cu)), mul(dir, cd));
  const dist = (V / 2) / tan + (d1 - cd);
  // centreHeight: visible height at the depth of `target` (her middle) - what decides how big she looks
  return { position: add(target, mul(dir, dist)), target, up, visibleHeight: V, centreHeight: 2 * dist * tan };
}

// The camera the avatar actually uses: frames her into a "viewport" (a rectangle of the window, normally all of it) and eases
// towards that framing. The viewport is drawn with a lens shift (three.js setViewOffset), so it can sit anywhere in the window -
// which makes window changes seamless:
//  * the window grows: the viewport stays exactly where she was on screen (same pixels), then eases out to the whole window;
//  * the window will shrink: the viewport first eases into the part of the window that will remain; when the window then
//    shrinks to exactly that part, nothing on screen changes.
export class CameraRig {
  constructor({ fovDeg = 30, bottomPx = 96, rate = 2.5 } = {}) {
    Object.assign(this, { fovDeg, bottomPx, rate, zoom: 1, size: null, vp: null, goal: null, cam: null, settled: false,
                          ppm: 0, maxPpm: 0 });
  }
  /** Keep her at her current size (pixels per metre) from now on - she only gets smaller if she would not fit - or (false) let
   *  the framing fill the window again. Used while lying down / asleep / getting up, so kneeling does not zoom in on her. */
  holdSize(on) {
    if (on && !this.maxPpm) { this.maxPpm = this.ppm; this.holdZoom = this.zoom; }
    if (!on) this.maxPpm = 0;
  }
  /** The window is now W x H. shift = how far its top-left corner moved on screen (default: bottom-right corner kept). */
  resize(W, H, shift = null) {
    const prev = this.size; this.size = { w: W, h: H };
    if (prev && this.vp) {                                   // same place on screen, in the new window's pixels
      const dx = shift ? shift.dx : prev.w - W, dy = shift ? shift.dy : prev.h - H;
      this.vp = { ...this.vp, x: this.vp.x - dx, y: this.vp.y - dy };
    }
    this.goal = null;                                         // then: the whole (new) window
  }
  /** Frame her into this rectangle of the window ({x, y, w, h} in pixels), or the whole window (null). */
  frameInto(rect) { this.goal = rect ? { ...rect } : null; }
  /** -> {position, target, up, view}; view = arguments for camera.setViewOffset(fullWidth, fullHeight, x, y, width, height). */
  update(points, dt) {
    const { w: W, h: H } = this.size, goal = this.goal || { x: 0, y: 0, w: W, h: H };
    const k = 1 - Math.exp(-this.rate * Math.min(dt, 0.1));
    // the viewport glides like a critically damped spring: it starts gently and arrives gently (about 1.2 s)
    const KEYS = ['x', 'y', 'w', 'h'], w0 = 4.5, h = Math.min(dt, 0.1);
    if (!this.vp) { this.vp = { ...goal }; this.vpVel = { x: 0, y: 0, w: 0, h: 0 }; }
    else for (const key of KEYS) {
      this.vpVel[key] += (w0 * w0 * (goal[key] - this.vp[key]) - 2 * w0 * this.vpVel[key]) * h;
      this.vp[key] += this.vpVel[key] * h;
    }
    const vp = this.vp;
    const fit = frameCamera(points, { aspect: vp.w / vp.h, fovDeg: this.fovDeg, bottomFrac: Math.min(0.4, this.bottomPx / vp.h),
                                      zoom: this.zoom, maxPpm: this.maxPpm * this.zoom / (this.holdZoom || 1), heightPx: vp.h });   // (mouse-wheel zoom still works)
    // What is smoothed is her size on screen (pixels per metre), not the camera distance: then a viewport that changes size
    // (window changes) can never make her bigger or smaller by itself.
    const want = { target: fit.target, up: fit.up, dir: norm(add(fit.position, mul(fit.target, -1))), ppm: vp.h / fit.centreHeight };
    const tan = Math.tan((this.fovDeg * Math.PI / 180) / 2);
    const place = (c) => {
      const position = add(c.target, mul(c.dir, vp.h / (2 * c.ppm * tan)));
      return { position, target: [...c.target], up: [...c.up], view: { fullWidth: vp.w, fullHeight: vp.h, x: -vp.x, y: -vp.y, width: W, height: H } };
    };
    const ease = (c, f) => ({ target: lerp(c.target, want.target, f), up: norm(lerp(c.up, want.up, f)), dir: norm(lerp(c.dir, want.dir, f)),
                              ppm: c.ppm + (want.ppm - c.ppm) * f });
    let cam = this.cam ? ease(this.cam, k) : { ...want }, out = place(cam);
    // fast moves (dropping down to lie, springing up): if any part of her would leave the frame, catch up quicker
    const outside = (o) => points.some((p) => { const [x, y] = toPixels(p, o, o.view, this.fovDeg);
      return x < vp.x + 1 || x > vp.x + vp.w - 1 || y < vp.y + 1 || y > vp.y + vp.h - 1; });
    for (const rate of [10, 30]) {
      if (!this.cam || !outside(out)) break;
      cam = ease(this.cam, 1 - Math.exp(-rate * Math.min(dt, 0.1))); out = place(cam);
    }
    this.cam = cam; this.ppm = cam.ppm;
    const off = Math.max(...KEYS.map((key) => Math.abs(goal[key] - vp[key]) + Math.abs(this.vpVel[key]) * 0.2));
    const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
    this.settled = off < 1 && dist(this.cam.target, want.target) < 0.01 && Math.abs(this.cam.ppm / want.ppm - 1) < 0.01;
    return out;
  }
}

// Pixel position of a world point, exactly as three.js draws it with setViewOffset(view...) (for tests). -> [x, y], y down
export function toPixels(p, cam, view, fovDeg = 30) {
  const f = norm(add(cam.target, mul(cam.position, -1))), right = norm(cross(f, cam.up)), up = cross(right, f);
  const v = add(p, mul(cam.position, -1)), z = dot(v, f), t = Math.tan((fovDeg * Math.PI / 180) / 2);
  // normalised coordinates of the full (virtual) view, then into the window: the same steps as PerspectiveCamera.updateProjectionMatrix
  const fx = dot(v, right) / (z * t * (view.fullWidth / view.fullHeight)), fy = dot(v, up) / (z * t);
  const px = (fx + 1) / 2 * view.fullWidth, py = (1 - fy) / 2 * view.fullHeight;     // pixels of the full view
  return [px - view.x, py - view.y];
}

// Project a point with the returned camera (for tests): -> [x, y] in NDC (-1..1)
export function project(p, cam, { aspect = 0.4, fovDeg = 30 } = {}) {
  const f = norm(add(cam.target, mul(cam.position, -1))), right = norm(cross(f, cam.up)), up = cross(right, f);
  const v = add(p, mul(cam.position, -1)), z = dot(v, f), t = Math.tan((fovDeg * Math.PI / 180) / 2);
  return [dot(v, right) / (z * t * aspect), dot(v, up) / (z * t)];
}
