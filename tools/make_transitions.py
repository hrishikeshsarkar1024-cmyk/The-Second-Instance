"""Generate the hand-made transitions between a normal sit and sitting cross-legged (left leg over right):
    sit_cross   : end of sit_start (normal sit)  -> sit_cross_leg loop
    sit_uncross : sit_cross_leg loop             -> start of sit_end (normal sit)
Left leg follows a smooth spline path (lift on its own side -> high over the right knee -> settle), solved with leg IK on the
real skeleton; arms move out of the way first (crossing) or last (uncrossing). Every frame is checked: no limb passes through
another, toes stay above the floor, thighs stay above the seat, and no bone turns faster than in the mocap.
Run by tools/bvh2clip.py; or directly:  python tools/make_transitions.py"""
import json, math, sys
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
sys.path.insert(0, str(Path(__file__).parent))
from rig import Rig, clip_pose, slerp, qmul, rotvec, smoother, angle_deg, clearances, touch_distance

ROOT = Path(__file__).resolve().parent.parent
CLIPS = ROOT / "renderer" / "clips"
FPS = 30
LEFT_LEG = ("leftUpperLeg", "leftLowerLeg", "leftFoot", "leftToes")
RIGHT_LEG = ("rightUpperLeg", "rightLowerLeg", "rightFoot", "rightToes")
TORSO = ("hips", "spine", "chest", "upperChest", "neck", "head")
FINGERS = ("Thumb", "Index", "Middle", "Ring", "Little")

def phase(t, a, b):                      # 0 before a, 1 after b, smooth in between (t, a, b in 0..1 of the clip)
    return smoother((t - a) / (b - a))

def hermite(keys, s):
    """Smooth path through (s_i, point_i) keys; Catmull-Rom tangents for uneven spacing, zero speed at both ends."""
    ss = [k[0] for k in keys]; ps = [np.asarray(k[1], float) for k in keys]
    i = max(0, min(len(ss) - 2, int(np.searchsorted(ss, s, side="right")) - 1))
    s0, s1 = ss[i], ss[i + 1]; u = (s - s0) / (s1 - s0); h = s1 - s0
    def tangent(j):
        if j == 0 or j == len(ss) - 1: return np.zeros(len(ps[0]))
        return (ps[j + 1] - ps[j - 1]) / (ss[j + 1] - ss[j - 1])
    m0, m1 = tangent(i) * h, tangent(i + 1) * h
    h00, h10, h01, h11 = 2*u**3 - 3*u**2 + 1, u**3 - 2*u**2 + u, -2*u**3 + 3*u**2, u**3 - u**2
    return h00 * ps[i] + h10 * m0 + h01 * ps[i + 1] + h11 * m1

def leg_angles(rel, side):
    """(elevation, azimuth, shin forward, shin sideways) in degrees, her frame (+x = her left, +z = in front of her)."""
    hj, kn, an = rel[f"{side}UpperLeg"], rel[f"{side}LowerLeg"], rel[f"{side}Foot"]
    th, sh = kn - hj, an - kn
    return np.array([math.degrees(math.asin(th[1] / np.linalg.norm(th))), math.degrees(math.atan2(th[0], th[2])),
                     math.degrees(math.atan2(sh[2], -sh[1])), math.degrees(math.atan2(sh[0], -sh[1]))])

def leg_points(hip_joint, ang, thigh, shin):
    """knee and ankle positions (relative to the hips) for the given angles and the real bone lengths: always reachable."""
    el, az, fw, sd = np.radians(ang)
    d = np.array([math.cos(el) * math.sin(az), math.sin(el), math.cos(el) * math.cos(az)])
    knee = hip_joint + d * thigh
    v = np.array([math.tan(sd), -1.0, math.tan(fw)]); v /= np.linalg.norm(v)
    return knee, knee + v * shin

class Maker:
    def __init__(self):
        self.rig = Rig(ROOT / "avatar" / "bvh" / "sit_start.bvh")
        self.c = {n: json.loads((CLIPS / f"{n}.json").read_text()) for n in ("sit_start", "sit_cross_leg", "sit_end")}

    def rel(self, bones, hips):
        p, _ = self.rig.fk(bones, hips); return {k: v - p["hips"] for k, v in p.items()}, p

    def make(self, A, B, duration, left_keys, t_left, t_right, t_arms, t_torso=(0.0, 1.0)):
        """A, B: (bones, hips). left_keys: [(s, (elev, azim, shin_fwd, shin_side))] waypoints for the LEFT leg in degrees;
        the endpoints come from A and B. The path is interpolated in angle space and turned into reachable knee/ankle targets."""
        (Ab, Ah), (Bb, Bh) = A, B
        ra, _ = self.rel(Ab, Ah); rb, _ = self.rel(Bb, Bh)
        keys = [(0.0, leg_angles(ra, "left"))] + [(s, np.array(a, float)) for s, a in left_keys] + [(1.0, leg_angles(rb, "left"))]
        thigh = float(np.linalg.norm(ra["leftLowerLeg"] - ra["leftUpperLeg"])); shin = float(np.linalg.norm(ra["leftFoot"] - ra["leftLowerLeg"]))
        n = int(round(duration * FPS)) + 1
        frames, prev = [], np.zeros(4)
        for f in range(n):
            t = f / (n - 1)
            u_torso = phase(t, *t_torso); u_arms = phase(t, *t_arms); u_right = phase(t, *t_right); s = phase(t, *t_left)
            bones = {}
            for b in set(Ab) | set(Bb):
                qa, qb = Ab.get(b, np.array([0, 0, 0, 1.0])), Bb.get(b, np.array([0, 0, 0, 1.0]))
                if b in LEFT_LEG: w = s
                elif b in RIGHT_LEG: w = u_right
                elif b in TORSO: w = u_torso
                else: w = u_arms                                  # shoulders, arms, hands, fingers
                bones[b] = slerp(qa, qb, w)
            hips = Ah + (Bh - Ah) * u_torso
            # leg IK: small corrections on top of the blended rotations so knee/ankle follow the designed path
            rr, _ = self.rel(bones, hips)
            kt, at = leg_points(rr["leftUpperLeg"], hermite(keys, s), thigh, shin)
            base_ul, base_ll = bones["leftUpperLeg"].copy(), bones["leftLowerLeg"].copy()
            def pose_with(x):
                bb = dict(bones); bb["leftUpperLeg"] = qmul(base_ul, rotvec(x[:3])); bb["leftLowerLeg"] = qmul(base_ll, rotvec([x[3], 0, 0]))
                return bb
            def cost(x):
                r, _ = self.rel(pose_with(x), hips)
                return (np.sum((r["leftLowerLeg"] - kt) ** 2) + np.sum((r["leftFoot"] - at) ** 2)
                        + 0.002 * float(x @ x) + 0.02 * float((x - prev) @ (x - prev)))
            x = np.zeros(4) if f in (0, n - 1) else minimize(cost, prev, method="BFGS", options={"gtol": 1e-9}).x
            prev = x
            final = pose_with(x)
            frames.append((final, hips))
        return frames

    def check(self, name, frames, A, B, recorded_max_deg):
        """Collision rule, per pair of limbs: their measured surfaces must stay >= 1 cm apart - except while they are still
        in (or already in) the contact they have at rest in the mocap (knees side by side; left leg lying over the right).
        That contact lasts from the start until the pair first separates, and from the last separation until the end;
        during it they may not get closer than at rest (-1 cm)."""
        rep, ok = [], True
        ra, pa = self.rel(*A); rb, pb = self.rel(*B)
        ca, cb = clearances(pa), clearances(pb)
        worst = {k: 9.0 for k in ca}; worst_margin = {k: 9.0 for k in ca}; floor = min(pa["leftToes"][1], pa["rightToes"][1], pb["leftToes"][1], pb["rightToes"][1]) - 0.01
        low_toes, low_knee, max_turn, worst_jerk = 9.0, 9.0, 0.0, 0.0
        n = len(frames)
        series = {k: [] for k in ca}
        for i, (bones, hips) in enumerate(frames):
            r, p = self.rel(bones, hips)
            for k, d in clearances(p).items(): series[k].append(d)
            low_toes = min(low_toes, p["leftToes"][1], p["rightToes"][1])
            low_knee = min(low_knee, r["leftLowerLeg"][1], r["rightLowerLeg"][1])
            if i:
                turns = [angle_deg(frames[i - 1][0][b], bones[b]) for b in bones if not any(x in b for x in FINGERS)]
                max_turn = max(max_turn, max(turns))
        where = {}
        for k, ds in series.items():
            touch = touch_distance(k)
            apart = [i for i, d in enumerate(ds) if d >= touch + 0.01]      # properly apart: >= 1 cm of air
            first_apart = apart[0] if apart else n           # contact like pose A until here
            last_apart = apart[-1] if apart else -1          # contact like pose B after here
            for i, d in enumerate(ds):
                in_a, in_b = i < first_apart, i > last_apart
                if in_a and in_b: allowed = min(ca[k], cb[k]) - 0.01 if min(ca[k], cb[k]) < touch else touch + 0.01
                elif in_a: allowed = min(touch + 0.01, ca[k] - 0.01)
                elif in_b: allowed = min(touch + 0.01, cb[k] - 0.01)
                else: allowed = touch + 0.01
                worst[k] = min(worst[k], d)
                if d - allowed < worst_margin[k]:
                    worst_margin[k] = d - allowed
                    where[k] = (i / (n - 1), d, allowed, "touching as in the start pose" if in_a else "touching as in the end pose" if in_b else "apart")
        self.last_min_spare = min(worst_margin.values())
        self.last_other_ok = None
        margin = worst_margin
        SPARE = 0.003                 # 3 mm to spare beyond every limit: limbs that are apart keep >= 1.3 cm of air
        for k in worst:
            if margin[k] < SPARE:
                t, d, al, ph = where[k]
                ok = False; rep.append(f"  FAIL {name}: {k} at {t:.0%} ({ph}): {d*100:.1f} cm, limit {al*100:.1f} (surfaces touch at {touch_distance(k)*100:.1f})")
        if ok:
            tight = min(margin, key=margin.get)
            t, d, al, ph = where[tight]
            rep.append(f"  {name}: nothing passes through - closest call '{tight}' at {t:.0%} ({ph}): {d*100:.1f} cm, "
                       f"{margin[tight]*100:.1f} cm to spare")
        if low_toes < floor: ok = False; rep.append(f"  FAIL {name}: toes go {(floor-low_toes)*100:.1f} cm into the floor")
        else: rep.append(f"  {name}: toes stay above the floor (lowest {low_toes:.3f} m, floor ~{floor+0.01:.3f})")
        if low_knee < -0.06: ok = False; rep.append(f"  FAIL {name}: a knee drops {low_knee:.3f} m below the hips (into the seat)")
        else: rep.append(f"  {name}: knees never below the seat (lowest {low_knee:+.3f} m vs hips)")
        if max_turn > recorded_max_deg: ok = False; rep.append(f"  FAIL {name}: a bone turns {max_turn:.1f} deg in one frame (mocap max {recorded_max_deg:.1f})")
        else: rep.append(f"  {name}: fastest bone turn {max_turn:.1f} deg/frame (mocap of these clips up to {recorded_max_deg:.1f})")
        e0 = max(angle_deg(frames[0][0][b], A[0][b]) for b in A[0]); e1 = max(angle_deg(frames[-1][0][b], B[0][b]) for b in B[0])
        if e0 > 0.01 or e1 > 0.01: ok = False; rep.append(f"  FAIL {name}: endpoints off by {e0:.2f} / {e1:.2f} deg")
        else: rep.append(f"  {name}: starts and ends exactly on the neighbouring clips")
        return ok, rep

    def recorded_max(self):
        m = 0.0
        for n in ("sit_start", "sit_end"):
            c = self.c[n]
            for f in range(1, c["frames"]):
                a, _ = clip_pose(c, f - 1); b, _ = clip_pose(c, f)
                m = max(m, max(angle_deg(a[k], b[k]) for k in a if not any(x in k for x in FINGERS)))
        return m

def timeline(mk, frames, pairs, step=4):
    """per-time clearance of the given pairs (cm) - to see WHEN two limbs get close"""
    rows = []
    for i in range(0, len(frames), step):
        _, p = mk.rel(*frames[i]); c = clearances(p)
        rows.append(f"    t={i / (len(frames) - 1):.2f} " + " | ".join(f"{k} {c[k]*100:5.1f}" for k in pairs))
    return "\n".join(rows)

def save(name, frames):
    bones = {b: np.round(np.array([fr[0][b] for fr in frames]), 5).reshape(-1).tolist() for b in frames[0][0]}
    hips = np.round(np.array([fr[1] for fr in frames]), 5).reshape(-1).tolist()
    (CLIPS / f"{name}.json").write_text(json.dumps({"fps": FPS, "frames": len(frames), "bones": bones, "hips": hips, "generated": True},
                                                   separators=(",", ":")))

def generate():
    mk = Maker()
    A = clip_pose(mk.c["sit_start"], -1); B = clip_pose(mk.c["sit_cross_leg"], 0); A2 = clip_pose(mk.c["sit_end"], 0)
    # LEFT-leg waypoints: (thigh elevation, thigh azimuth (+ = to her left), shin forward, shin sideways), degrees.
    # At rest (sit_cross_leg) the left thigh lies over the right thigh and the left shin hangs down on the OUTER side of the
    # right leg, while the right foot reaches forward to her left. Done the way people do it: lift the left leg with the knee
    # straightened (foot high and forward), swing it across while the right knee is still low, let the right leg come up
    # underneath (lifting the left thigh with it), and only then bend the left knee to drop the shin outside the right leg.
    # Angles and timings below were tuned with tools/tune_transitions.py for the largest worst-case clearance.
    LIFT_EXTENDED = (27.07, 0.17, 35.0, 2.53)   # left knee up in front, shin reaching forward (foot raised), on her left side
    OVER_LOW = (32.03, -28.45, 47.97, -2)       # swung across above the (still low) right knee
    OVER_HIGH = (41, -31, 33.39, -2)          # lifted by the right leg rising underneath; then the shin drops outside it
    cross = mk.make(A, B, 2.8, [(0.27, LIFT_EXTENDED), (0.51, OVER_LOW), (0.84, OVER_HIGH)],
                    t_left=(0.08, 1.0), t_right=(0.51, 0.76), t_arms=(0.0, 0.35), t_torso=(0.41, 0.95))
    # Uncrossing: the left thigh lifts off, the right leg returns to the floor while her pelvis straightens (so the right
    # knee is really low), then the left leg swings back over it, a little higher than on the way in, and lands on her left;
    # her hands return to her lap last.
    LIFT_OFF = (38.0, -31, 38.36, -2)
    BACK_OVER = (30.57, -29.77, 45.13, -2)
    BACK_OWN_SIDE = (28.05, 0.0, 48.67, 2)
    uncross = mk.make(B, A2, 2.6, [(0.16, LIFT_OFF), (0.50, BACK_OVER), (0.75, BACK_OWN_SIDE)],
                      t_left=(0.0, 0.92), t_right=(0.20, 0.49), t_arms=(0.78, 1.0), t_torso=(0.06, 0.70))
    rec = mk.recorded_max()
    ok1, r1 = mk.check("sit_cross", cross, A, B, rec)
    ok2, r2 = mk.check("sit_uncross", uncross, B, A2, rec)
    print("\n".join(r1 + r2))
    if ok1 and ok2:
        save("sit_cross", cross); save("sit_uncross", uncross)
        print("  wrote sit_cross.json and sit_uncross.json")
    return ok1 and ok2

if __name__ == "__main__":
    sys.exit(0 if generate() else 1)
