"""Verify converted clips: (1) FK of the original BVH vs FK of the VRM driven by the JSON clip must coincide;
(2) draw stick figures of several frames per clip.  python tools/clip_check.py model.vrm out.png"""
import json, sys, math
from pathlib import Path
import numpy as np
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
sys.path.insert(0, str(Path(__file__).parent))
from skeleton import load_rest, _local
from bvh2clip import parse, axis_rot, M, vrm_name, convert

ROOT = Path(__file__).resolve().parent.parent
vrm = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "avatar" / "My_Shorekeeper_2.vrm")
out = sys.argv[2] if len(sys.argv) > 2 else "clip_check.png"

def vrm_rest_and_parents(path):
    import struct
    d = open(path, "rb").read(); jl = struct.unpack("<I", d[12:16])[0]; g = json.loads(d[20:20 + jl])
    nodes = g["nodes"]; world = {}; parent = {}
    def walk(i, M0, p):
        Mx = M0 @ _local(nodes[i]); world[i] = Mx; parent[i] = p
        for c in nodes[i].get("children", []): walk(c, Mx, i)
    ch = {c for n in nodes for c in n.get("children", [])}
    for i in range(len(nodes)):
        if i not in ch: walk(i, np.eye(4), None)
    hb = g["extensions"]["VRMC_vrm"]["humanoid"]["humanBones"]
    node2bone = {v["node"]: k for k, v in hb.items()}
    rest = {k: world[v["node"]][:3, 3].copy() for k, v in hb.items()}
    par = {}
    for k, v in hb.items():                      # nearest humanoid ancestor
        p = parent[v["node"]]
        while p is not None and p not in node2bone: p = parent[p]
        par[k] = node2bone.get(p)
    return rest, par

REST, PAR = vrm_rest_and_parents(vrm)
def topo():
    done, out_ = set(), []
    def go(b):
        if b in done: return
        if PAR[b]: go(PAR[b])
        done.add(b); out_.append(b)
    for b in REST: go(b)
    return out_
TOPO = topo()
REST_HIPS = REST["hips"]

def q2m(q):
    x, y, z, w = q
    return np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)], [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)], [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])

def fk_clip(clip, f):
    pos, rot = {}, {}
    for b in TOPO:
        q = clip["bones"].get(b); R = q2m(q[f*4:f*4+4]) if q else np.eye(3)
        if PAR[b] is None:
            pos[b] = np.array(clip["hips"][f*3:f*3+3]); rot[b] = R
        else:
            p = PAR[b]; pos[b] = pos[p] + rot[p] @ (REST[b] - REST[p]); rot[b] = rot[p] @ R
    return pos

def fk_bvh(path, f):
    joints, chans, data, _ = parse(path)
    col = 0; per = {}
    for j, c in chans: per.setdefault(j, []).append((c, col)); col += 1
    W, Rw = {}, {}
    for j, jt in enumerate(joints):
        if not jt["name"]: continue
        R = np.eye(3); t = np.zeros(3)
        for c, k in per.get(j, []):
            if c.endswith("rotation"): R = R @ axis_rot(c[0], data[f, k])
            else: t["XYZ".index(c[0])] = data[f, k]
        if jt["parent"] is None: W[j] = jt["offset"] + t; Rw[j] = R
        else: p = jt["parent"]; W[j] = W[p] + Rw[p] @ jt["offset"]; Rw[j] = Rw[p] @ R
    return {vrm_name(joints[j]["name"]): M @ v for j, v in W.items()}

if __name__ == "__main__":
    clips = {p.stem: json.loads(p.read_text()) for p in sorted((ROOT / "renderer" / "clips").glob("*.json")) if p.stem != "index"}
    worst = 0
    for name, c in clips.items():
        if c.get("generated") or c.get("derived_from"):
            continue                                  # made by make_transitions.py, there is no BVH to compare with
        for f in (0, c["frames"] // 2, c["frames"] - 1):
            a = fk_clip(c, f); b = fk_bvh(ROOT / "avatar" / "bvh" / f"{name}.bvh", f + c.get("trim_start", 0))
            # the clip is the BVH turned by yaw_fix_deg about the vertical axis (and re-centred): compare body shapes
            yaw = math.radians(c.get("yaw_fix_deg", 0)); Ry = np.array([[math.cos(yaw), 0, math.sin(yaw)], [0, 1, 0], [-math.sin(yaw), 0, math.cos(yaw)]])
            e = max(np.linalg.norm((a[k] - a["hips"]) - Ry @ (b[k] - b["hips"])) for k in b if k in a); worst = max(worst, e)
    print(f"max joint-position difference BVH vs retargeted VRM over sampled frames: {worst*1000:.2f} mm")
    LINKS = [(b, PAR[b]) for b in REST if PAR[b]]
    names = list(clips); fr = (0.0, 0.5, 0.9)
    fig, axes = plt.subplots(len(names), 4, figsize=(10, 2.6 * len(names)))
    for r, name in enumerate(names):
        c = clips[name]
        for k, frac in enumerate(fr):
            pos = fk_clip(c, int(frac * (c["frames"] - 1)))
            ax = axes[r][k]
            for b, p in LINKS:
                col = "#d33" if b.startswith("right") else ("#27c" if b.startswith("left") else "#333")
                ax.plot([pos[p][0], pos[b][0]], [pos[p][1], pos[b][1]], color=col, lw=1.5)
            ax.plot(*pos["head"][:2], "ko", ms=5)
            ax.set_aspect("equal"); ax.set_xlim(-1.1, 1.1); ax.set_ylim(-0.1, 1.7); ax.tick_params(labelsize=5)
            ax.set_title(f"{name} {int(frac*100)}% front", fontsize=7)
        pos = fk_clip(c, c["frames"] // 2); ax = axes[r][3]
        for b, p in LINKS:
            col = "#d33" if b.startswith("right") else ("#27c" if b.startswith("left") else "#333")
            ax.plot([pos[p][2], pos[b][2]], [pos[p][1], pos[b][1]], color=col, lw=1.5)
        ax.plot(pos["head"][2], pos["head"][1], "ko", ms=5)
        ax.set_aspect("equal"); ax.set_xlim(-1.6, 1.0); ax.set_ylim(-0.1, 1.7); ax.tick_params(labelsize=5)
        ax.set_title(f"{name} 50% side (faces right)", fontsize=7)
    plt.tight_layout(); plt.savefig(out, dpi=62)
