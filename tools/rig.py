"""Minimal rig maths for generated transitions, built from the BVH skeleton (identical to the VRM's: offsets match to 0 mm).
Poses are {bone: quat [x,y,z,w]} + hips position, in the app's normalized-bone space (she faces +Z, her left is +X)."""
import math
from pathlib import Path
import numpy as np
from bvh2clip import parse, M, vrm_name

def rest_from_bvh(path):
    joints, *_ = parse(path)
    world, rest, parent = {}, {}, {}
    for j, jt in enumerate(joints):
        if not jt["name"]:
            continue
        world[j] = (world[jt["parent"]] if jt["parent"] is not None else np.zeros(3)) + jt["offset"]
        name = vrm_name(jt["name"]); rest[name] = M @ world[j]
        parent[name] = vrm_name(joints[jt["parent"]]["name"]) if jt["parent"] is not None else None
    order, seen = [], set()
    def go(b):
        if b in seen: return
        if parent[b]: go(parent[b])
        seen.add(b); order.append(b)
    for b in rest: go(b)
    return rest, parent, order

def q2m(q):
    x, y, z, w = q
    return np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)], [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)], [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])

def qmul(a, b):
    ax, ay, az, aw = a; bx, by, bz, bw = b
    return np.array([aw*bx+ax*bw+ay*bz-az*by, aw*by-ax*bz+ay*bw+az*bx, aw*bz+ax*by-ay*bx+az*bw, aw*bw-ax*bx-ay*by-az*bz])

def rotvec(v):
    a = float(np.linalg.norm(v))
    if a < 1e-12: return np.array([0, 0, 0, 1.0])
    s = math.sin(a / 2) / a
    return np.array([v[0]*s, v[1]*s, v[2]*s, math.cos(a / 2)])

def slerp(a, b, t):
    a = np.asarray(a, float); b = np.asarray(b, float); d = float(np.dot(a, b))
    if d < 0: b, d = -b, -d
    if d > 0.9995:
        r = a + (b - a) * t; return r / np.linalg.norm(r)
    th = math.acos(min(1.0, d)); return (math.sin((1-t)*th)*a + math.sin(t*th)*b) / math.sin(th)

def angle_deg(a, b):
    a = np.asarray(a, float) / np.linalg.norm(a); b = np.asarray(b, float) / np.linalg.norm(b)   # clip files are rounded
    return 2 * math.degrees(math.acos(min(1.0, abs(float(np.dot(a, b))))))

def smoother(t):
    t = min(1.0, max(0.0, t)); return t*t*t*(t*(6*t-15)+10)

class Rig:
    def __init__(self, bvh_path):
        self.rest, self.parent, self.order = rest_from_bvh(bvh_path)
    def fk(self, bones, hips):
        pos, rot = {}, {}
        for b in self.order:
            R = q2m(bones[b]) if b in bones else np.eye(3)
            p = self.parent[b]
            if p is None: pos[b] = np.asarray(hips, float); rot[b] = R
            else: pos[b] = pos[p] + rot[p] @ (self.rest[b] - self.rest[p]); rot[b] = rot[p] @ R
        return pos, rot

def clip_pose(clip, f):
    f = clip["frames"] - 1 if f < 0 else f
    return ({b: np.array(a[f*4:f*4+4]) / np.linalg.norm(a[f*4:f*4+4]) for b, a in clip["bones"].items()},
            np.array(clip["hips"][f*3:f*3+3]))

def seg_dist(p1, q1, p2, q2):
    """closest distance between segments p1-q1 and p2-q2"""
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a, e, f = float(d1 @ d1), float(d2 @ d2), float(d2 @ r)
    c, b = float(d1 @ r), float(d1 @ d2); den = a*e - b*b
    s = min(1, max(0, (b*f - c*e) / den)) if den > 1e-12 else 0.0
    t = (b*s + f) / e if e > 1e-12 else 0.0
    if t < 0: t, s = 0.0, min(1, max(0, -c / a))
    elif t > 1: t, s = 1.0, min(1, max(0, (b - c) / a))
    return float(np.linalg.norm((p1 + d1*s) - (p2 + d2*t)))

# body parts checked for passing through each other while she crosses her legs
LIMBS = {
    "L thigh": ("leftUpperLeg", "leftLowerLeg"), "L shin": ("leftLowerLeg", "leftFoot"), "L foot": ("leftFoot", "leftToes"),
    "R thigh": ("rightUpperLeg", "rightLowerLeg"), "R shin": ("rightLowerLeg", "rightFoot"), "R foot": ("rightFoot", "rightToes"),
    "L hand": ("leftHand", "leftMiddleProximal"), "R hand": ("rightHand", "rightMiddleProximal"),
    "L forearm": ("leftLowerArm", "leftHand"), "R forearm": ("rightLowerArm", "rightHand"),
}
PAIRS = [("L thigh", "R thigh"), ("L thigh", "R shin"), ("L shin", "R thigh"), ("L shin", "R shin"), ("L foot", "R shin"),
         ("L shin", "R foot"), ("L foot", "R foot"), ("L thigh", "L hand"), ("L shin", "L hand"), ("L thigh", "R hand"),
         ("L shin", "R hand"), ("R thigh", "R hand"), ("R shin", "R hand"), ("R thigh", "L hand"), ("R shin", "L hand"),
         ("L thigh", "L forearm"), ("L shin", "L forearm"), ("R thigh", "R forearm"), ("L thigh", "R forearm"), ("L shin", "R forearm")]

# Limb thickness (radius around the bone line, m), measured from My_Shorekeeper_2.vrm's mesh: 90th percentile of the
# distance from the bone to the vertices it (or its twist/helper bones) drives.
RADIUS = {"thigh": 0.071, "shin": 0.049, "foot": 0.053, "hand": 0.029, "forearm": 0.027}

def touch_distance(pair):
    """centre-line distance at which the two limbs' surfaces meet"""
    a, b = pair.split(" / ")
    return RADIUS[a.split()[1]] + RADIUS[b.split()[1]]

def _segment(pos, limb):
    a, b = pos[LIMBS[limb][0]], pos[LIMBS[limb][1]]
    if limb.endswith("thigh"):          # thighs always touch at the crotch; only the outer 3/4 (towards the knee) can collide
        a = a + (b - a) * 0.25
    return a, b

def clearances(pos):
    out = {}
    for a, b in PAIRS:
        (p1, q1), (p2, q2) = _segment(pos, a), _segment(pos, b)
        out[f"{a} / {b}"] = seg_dist(p1, q1, p2, q2)
    return out
