"""Convert BVH motion (exported from this VRM's skeleton: Z-up, facing -Y) into compact JSON clips that the app plays on
VRM *normalized* bones.   python tools/bvh2clip.py            (converts avatar/bvh/*.bvh -> renderer/clips/*.json)

Retarget maths: BVH bone frames are world-aligned at rest (T-pose) exactly like three-vrm's normalized bones, so a local
rotation only needs a change of basis  q_vrm = M * q_bvh * M^T  with  M: (x, y, z)_bvh -> (x, z, -y)_vrm.
Then the root is yawed so she faces the camera (+Z) and centred horizontally."""
import json, math, re, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))

ROOT = Path(__file__).resolve().parent.parent
M = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
# The mocap actor faces away from the camera (-Z after the axis change), so each clip's ROOT is turned to face +Z
# (see face_camera below). Limb rotations are used as-is.  (An earlier version mirrored the depth axis instead: that made
# her face away with her arms behind her. tools/clip_check.py now measures facing relative to her body.)
K = M

# BVH (Unity/VRM0 style) -> VRM 1.0 humanoid names. VRM 1.0 renamed the thumb chain.
def vrm_name(bvh: str) -> str:
    n = bvh[0].lower() + bvh[1:]
    n = re.sub(r"Thumb(Proximal)$", "ThumbMetacarpal", n) if "ThumbProximal" in n else n
    n = re.sub(r"ThumbIntermediate$", "ThumbProximal", n)
    return n


def parse(path):
    toks = Path(path).read_text().split()
    i = 0
    joints, stack, chans = [], [], []
    while toks[i] != "MOTION":
        t = toks[i]
        if t in ("ROOT", "JOINT"):
            joints.append({"name": toks[i + 1], "parent": stack[-1] if stack else None}); i += 2
        elif t == "End":
            joints.append({"name": None, "parent": stack[-1]}); i += 2
        elif t == "{":
            stack.append(len(joints) - 1); i += 1
        elif t == "}":
            stack.pop(); i += 1
        elif t == "OFFSET":
            joints[-1]["offset"] = np.array([float(x) for x in toks[i + 1:i + 4]]); i += 4
        elif t == "CHANNELS":
            n = int(toks[i + 1]); joints[-1]["channels"] = toks[i + 2:i + 2 + n]
            chans += [(len(joints) - 1, c) for c in joints[-1]["channels"]]; i += 2 + n
        else:
            i += 1
    nframes = int(toks[i + 2]); ftime = float(toks[i + 5]); i += 6
    data = np.array(toks[i:i + nframes * len(chans)], float).reshape(nframes, len(chans))
    return joints, chans, data, ftime


def axis_rot(axis, deg):
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    return {"X": np.array([[1, 0, 0], [0, c, -s], [0, s, c]]),
            "Y": np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]),
            "Z": np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])}[axis]


def mat2quat(R):
    t = np.trace(R)
    if t > 0:
        s = math.sqrt(t + 1) * 2; w = 0.25 * s
        x = (R[2, 1] - R[1, 2]) / s; y = (R[0, 2] - R[2, 0]) / s; z = (R[1, 0] - R[0, 1]) / s
    elif R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = math.sqrt(1 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        w = (R[2, 1] - R[1, 2]) / s; x = 0.25 * s; y = (R[0, 1] + R[1, 0]) / s; z = (R[0, 2] + R[2, 0]) / s
    elif R[1, 1] > R[2, 2]:
        s = math.sqrt(1 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        w = (R[0, 2] - R[2, 0]) / s; x = (R[0, 1] + R[1, 0]) / s; y = 0.25 * s; z = (R[1, 2] + R[2, 1]) / s
    else:
        s = math.sqrt(1 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
        w = (R[1, 0] - R[0, 1]) / s; x = (R[0, 2] + R[2, 0]) / s; y = (R[1, 2] + R[2, 1]) / s; z = 0.25 * s
    q = np.array([x, y, z, w]); return q / np.linalg.norm(q)


# Clips recorded in one continuous take share world space: they must be turned/centred with the SAME transform as the clip
# they follow (taken from that clip's first frame), otherwise there would be a jump between them.
CHAINS = {"sleep2": "sleep1", "sleep": "sleep1", "sit_relaxed": "standtorelax", "relaxtostand": "standtorelax",
          "sit_end": "sit_start", "sit_cross_leg": "sit_start"}
# Clips from a DIFFERENT take that must sit on the same seat: frame 0 hips (x, z) are moved onto (clip, frame) of the reference.
ALIGN = {"sit_cross_leg": ("sit_start", -1)}
# Keep only these frames (after glitch trimming): drop the idle tail once the motion has settled, so transitions stay brisk.
CROP = {"sit_start": (0, 55), "sit_end": (0, 58)}
# Clips derived from another clip: "turned" = she stays turned away (last frame of "turnaround"), breathing quietly.
DERIVED = {"turned": ("turnaround", -1)}
# Takes that start mid-motion: frames 1..N-1 are re-spaced evenly between frame 0 and frame N, so the motion starts at a steady
# speed instead of jumping (turnaround swings 28 deg between frames 1 and 2). The player then eases it in from rest.
RESPACE_START = {"turnaround": 3}

JUMP_M = 0.1          # a hip move this large in one frame (3 m/s at 30 fps) is a recording glitch, not motion


def trim_glitches(data, chans):
    """Drop frames before a glitch jump near the start (and after one near the end). Returns (start, end)."""
    col = {c: k for k, (j, c) in enumerate(chans) if j == 0 and c.endswith("position")}
    if len(col) < 3:
        return 0, data.shape[0]
    P = data[:, [col["Xposition"], col["Yposition"], col["Zposition"]]]
    step = np.linalg.norm(np.diff(P, axis=0), axis=1)
    n = data.shape[0]; start, end = 0, n
    for i in range(len(step)):
        if step[i] > JUMP_M and i < 0.25 * n: start = i + 1
    for i in range(len(step) - 1, -1, -1):
        if step[i] > JUMP_M and i > 0.75 * n: end = i + 1
    return start, end


def convert(path, transform=None):
    """-> dict(fps, frames, bones{name: [frames x 4 quats]}, hips[frames x 3] position in VRM space).
    transform = (yaw, x0, z0) to reuse another clip's facing fix; None = compute from this clip's first frame."""
    joints, chans, data, ftime = parse(path)
    start, end = trim_glitches(data, chans)
    data = data[start:end]
    crop = CROP.get(Path(path).stem)
    respace = RESPACE_START.get(Path(path).stem, 0)
    if crop:
        data = data[crop[0]:crop[1]]; start += crop[0]
    n = data.shape[0]
    rots = {j: [np.eye(3) for _ in range(n)] for j, jt in enumerate(joints) if jt["name"]}
    pos = np.zeros((n, 3))
    col = 0
    per_joint = {}
    for j, c in chans:
        per_joint.setdefault(j, []).append((c, col)); col += 1
    for j, lst in per_joint.items():
        for f in range(n):
            R = np.eye(3)
            for c, k in lst:
                if c.endswith("rotation"):
                    R = R @ axis_rot(c[0], data[f, k])        # BVH: channels listed outer -> inner
                elif j == 0:
                    pos[f, "XYZ".index(c[0])] = data[f, k]
            rots[j][f] = R
    out = {"fps": round(1 / ftime, 3), "frames": n, "bones": {}, "trim_start": start}
    prev = {}
    for j, jt in enumerate(joints):
        if not jt["name"]:
            continue
        name = vrm_name(jt["name"])
        qs = []
        for f in range(n):
            q = mat2quat(K @ rots[j][f] @ K.T)
            if name in prev and np.dot(prev[name], q) < 0:      # keep the quaternion hemisphere continuous
                q = -q
            prev[name] = q
            qs.append(q)
        qs = despike(np.array(qs), name, out.setdefault("despiked", []))
        if respace:
            for k in range(1, respace):
                qs[k] = _slerp(qs[0], qs[respace], k / respace)
        if np.allclose(qs, [0, 0, 0, 1], atol=1e-4):             # never moves: skip (keeps files small)
            continue
        out["bones"][name] = np.round(qs, 4).reshape(-1).tolist()
    hips = (K @ pos.T).T
    for k in range(1, respace):
        hips[k] = hips[0] + (hips[respace] - hips[0]) * (k / respace)
    out["transform"] = face_camera(out, hips, transform)
    out["hips"] = np.round(hips, 4).reshape(-1).tolist()
    return out


SPIKE_DEG = 20.0      # a single-frame turn above this, and 4x faster than the frames around it, is a mocap pop


def _slerp(a, b, t):
    d = float(np.dot(a, b))
    if d < 0: b, d = -b, -d
    if d > 0.9995:
        r = a + (b - a) * t; return r / np.linalg.norm(r)
    th = math.acos(d); return (math.sin((1 - t) * th) * a + math.sin(t * th) * b) / math.sin(th)


def despike(qs, name, report):
    """qs: (frames, 4). Spread one-frame snaps over ~8 frames (smoothstep slerp). Records what it changed in `report`."""
    n = len(qs)
    if n < 10:
        return qs
    step = np.array([2 * math.degrees(math.acos(min(1.0, abs(float(np.dot(qs[i - 1], qs[i])))))) for i in range(1, n)])
    for i, a in enumerate(step):
        if a < SPIKE_DEG:
            continue
        nb = np.concatenate([step[max(0, i - 6):i], step[i + 1:i + 7]])
        if len(nb) == 0 or a < 4 * max(1.0, float(np.median(nb))):
            continue
        f = i + 1                                     # the snap happens between frame f-1 and f
        lo, hi = max(0, f - 4), min(n - 1, f + 3)
        for k in range(lo + 1, hi):
            t = (k - lo) / (hi - lo); t = t * t * (3 - 2 * t)
            qs[k] = _slerp(qs[lo], qs[hi], t)
        report.append(f"{name} frame {f}: {a:.0f} deg snap spread over frames {lo}-{hi}")
    return qs


def breathing_hold(c, fr, period=8.0, seam=0.6):
    """Frame `fr` of clip `c` held as a loop that breathes: two slow breaths per `period` seconds and a tiny head drift (the same
    amounts as the procedural standing idle). Every term is periodic in `period` and zero at t=0, so frame 0 is exactly the held
    frame, and the file is `seam` seconds longer than `period`, which makes the player's loop seam invisible."""
    fps = c["fps"]; n = int(round((period + seam) * fps)) + 1
    def extra(bone, t):
        b, h = math.sin(4 * math.pi * t / period), math.sin(2 * math.pi * t / period)
        return {"chest": (0.012 * b, 0, 0), "upperChest": (0.008 * b, 0, 0), "leftShoulder": (0, 0, 0.006 * b),
                "rightShoulder": (0, 0, -0.006 * b), "head": (0.008 * h, 0.012 * h, 0)}.get(bone)
    bones = {}
    for name, a in c["bones"].items():
        q0 = np.array(a[fr * 4:fr * 4 + 4], float)
        frames = []
        for f in range(n):
            e = extra(name, f / fps)
            if e is None:
                frames.append(q0); continue
            d = q0
            for axis, ang in zip((0, 1, 2), e):                # XYZ order, applied in the bone's own frame
                if ang:
                    r = np.zeros(4); r[axis] = math.sin(ang / 2); r[3] = math.cos(ang / 2); d = _qmul(d, r)
            frames.append(d / np.linalg.norm(d))
        bones[name] = np.round(np.array(frames), 4).reshape(-1).tolist()
    return {"fps": fps, "frames": n, "derived_from": c.get("name", ""), "bones": bones, "hips": c["hips"][fr * 3:fr * 3 + 3] * n}


def _qmul(a, b):
    ax, ay, az, aw = a; bx, by, bz, bw = b
    return np.array([aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz])


def face_camera(out, hips, transform=None):
    """Yaw the whole clip about the vertical axis so that, on frame 0, she faces +Z (the camera); centre it horizontally.
    For clips where she is upright, the yaw cancels her frame-0 hip direction exactly; for lying clips (sleep) a plain 180°."""
    hq = np.array(out["bones"]["hips"]).reshape(-1, 4)
    x, y, z, w = hq[0]
    fwd = np.array([2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y)])     # hips +Z in world
    up = np.array([2 * (x * y - z * w), 1 - 2 * (x * x + z * z), 2 * (y * z + x * w)])      # hips +Y in world
    if transform is None:
        yaw = -math.atan2(fwd[0], fwd[2]) if abs(up[1]) > 0.7 else math.pi
        x0, z0 = hips[0, 0], hips[0, 2]
    else:
        yaw, x0, z0 = transform
    out["yaw_fix_deg"] = round(math.degrees(yaw), 1)
    qy = np.array([0, math.sin(yaw / 2), 0, math.cos(yaw / 2)])
    hq = np.array([_qmul(qy, q) for q in hq])
    out["bones"]["hips"] = np.round(hq, 4).reshape(-1).tolist()
    c, s_ = math.cos(yaw), math.sin(yaw)
    dx, dz = hips[:, 0] - x0, hips[:, 2] - z0
    hips[:, 0], hips[:, 2] = c * dx + s_ * dz, -s_ * dx + c * dz
    return [yaw, float(x0), float(z0)]


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "avatar" / "bvh"
    dst = ROOT / "renderer" / "clips"; dst.mkdir(exist_ok=True)
    files = {p.stem: p for p in src.glob("*.bvh")}
    order = sorted(files, key=lambda k: (k in CHAINS, k))              # reference clips first
    done = {}
    for name in order:
        p = files[name]
        ref = CHAINS.get(name)
        tf = done[ref]["transform"] if ref in done else None
        if name in ALIGN and tf is not None:
            other, fr = ALIGN[name]
            probe = convert(p, [tf[0], 0.0, 0.0])                          # rotated, not yet moved
            h = np.array(probe["hips"][0:3]); oh = np.array(done[other]["hips"]).reshape(-1, 3)[fr]
            c_, s_ = math.cos(tf[0]), math.sin(tf[0])
            # transformed = R (raw - c0) and probe = R raw  ->  c0 = R^T (probe - target)
            d = np.array([h[0] - oh[0], h[2] - oh[2]])
            tf = [tf[0], c_ * d[0] - s_ * d[1], s_ * d[0] + c_ * d[1]]
        clip = convert(p, tf)
        done[name] = clip
        (dst / f"{p.stem}.json").write_text(json.dumps(clip, separators=(",", ":")))
        print(f"{p.stem:14s} {clip['frames']:4d} frames @ {clip['fps']} fps, {len(clip['bones'])} bones"
              + (f"  | smoothed: {'; '.join(clip['despiked'])}" if clip.get("despiked") else ""))
    for name, (src_name, fr) in DERIVED.items():
        if src_name in done:
            c = done[src_name]; F = c["frames"]; fr = F - 1 if fr < 0 else fr
            held = breathing_hold(c, fr); held["derived_from"] = src_name
            (dst / f"{name}.json").write_text(json.dumps(held, separators=(",", ":")))
            print(f"{name:14s} {held['frames']:4d} frames: holds frame {fr} of {src_name}, breathing")
    # hand-made transitions between a normal sit and sitting cross-legged (need sit_start, sit_cross_leg, sit_end + scipy)
    if all((dst / f"{n}.json").exists() for n in ("sit_start", "sit_cross_leg", "sit_end")):
        try:
            import make_transitions
            if not make_transitions.generate():
                print("!! sit_cross / sit_uncross failed their checks - the previous versions were kept")
        except ImportError as e:
            print(f"(skipped generating sit_cross / sit_uncross: {e})")
    names = sorted(q.stem for q in dst.glob("*.json") if q.stem != "index")
    (dst / "index.json").write_text(json.dumps(names))
    print("index:", names)
