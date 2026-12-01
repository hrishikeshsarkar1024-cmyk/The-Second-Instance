"""Check poses.json against the real skeleton in the VRM and draw stick figures.
   python tools/pose_check.py path/to/model.vrm out.png"""
import json, sys, pathlib
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from skeleton import load_rest, pose_positions, PARENT

ROOT = pathlib.Path(__file__).resolve().parent.parent
vrm = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "avatar" / "My_Shorekeeper_2.vrm")
out = sys.argv[2] if len(sys.argv) > 2 else "pose_check.png"
P = json.load(open(ROOT / "renderer" / "poses.json"))
rest, _ = load_rest(vrm)
# fingers hang off the hand (use rest offsets from a generic finger chain if the model has them)
FING = [f"{s}{f}{k}" for s in ("left", "right") for f in ("Index", "Middle", "Ring", "Little") for k in ("Proximal", "Intermediate", "Distal")]

def finger_chain():
    import struct
    d = open(vrm, "rb").read(); jl = struct.unpack("<I", d[12:16])[0]; j = json.loads(d[20:20 + jl])
    hb = j["extensions"]["VRMC_vrm"]["humanoid"]["humanBones"]
    from skeleton import _local
    nodes = j["nodes"]; world = {}
    def walk(i, M0):
        M = M0 @ _local(nodes[i]); world[i] = M
        for c in nodes[i].get("children", []): walk(c, M)
    ch = {c for n in nodes for c in n.get("children", [])}
    for i in range(len(nodes)):
        if i not in ch: walk(i, np.eye(4))
    for n, v in hb.items(): rest.setdefault(n, world[v["node"]][:3, 3].copy())
    for s in ("left", "right"):
        for f in ("Index", "Middle", "Ring", "Little"):
            PARENT[f"{s}{f}Proximal"] = f"{s}Hand"; PARENT[f"{s}{f}Intermediate"] = f"{s}{f}Proximal"; PARENT[f"{s}{f}Distal"] = f"{s}{f}Intermediate"
finger_chain()

def eulers_for(posture, gesture=None, key=0):
    e = {k: tuple(v) for k, v in P["base"].items()}
    e.update({k: tuple(v) for k, v in P["fingers_relaxed"].items()})
    e.update({k: tuple(v) for k, v in P["postures"][posture]["bones"].items()})
    if gesture:
        keys = P["gestures"][gesture]["keys"]
        for k, v in keys[min(key, len(keys) - 1)]["bones"].items(): e[k] = tuple(v)
    return e

SHOTS = [("stand", None, 0), ("stand", "wave", 0), ("stand", "hug", 0), ("stand", "hug", 1),
         ("stand", "kiss", 0), ("stand", "kiss", 2), ("sit", None, 0), ("rest", None, 0), ("sit", "wave", 0)]
fig, axes = plt.subplots(len(SHOTS), 2, figsize=(7, 3.2 * len(SHOTS)))
report = []
for r, (post, g, kf) in enumerate(SHOTS):
    eul = eulers_for(post, g, kf)
    hy = P["postures"][post]["hipsY"]
    pos, _ = pose_positions(rest, eul, (0, hy, 0))
    foot_gap = pos["leftFoot"][1] - rest["leftFoot"][1]
    for c, (ix, label) in enumerate(((0, "front (x,y) her left = picture right"), (2, "side (z,y) she faces right"))):
        ax = axes[r][c]
        for b, p in PARENT.items():
            if b in pos and p in pos:
                col = "#d33" if "right" in b else ("#27c" if "left" in b else "#444")
                ax.plot([pos[p][ix], pos[b][ix]], [pos[p][1], pos[b][1]], color=col, lw=2)
        h = pos["head"]; ax.add_patch(plt.Circle((h[ix], h[1] + 0.09), 0.095, fill=False, color="#444"))
        ax.plot([h[ix] + (0 if ix == 0 else 0.1)], [h[1] + 0.04], "k.", ms=4)          # mouth (side view: in front of the face)
        ax.axhline(0, color="#aaa", lw=.8); ax.set_aspect("equal"); ax.set_xlim(-0.9, 0.9); ax.set_ylim(-0.05, 1.6)
        ax.set_title(f"{post}{' + ' + g + ' key' + str(kf) if g else ''}  {label}", fontsize=7); ax.tick_params(labelsize=6)
    hd = pos["head"]; rh = pos["rightHand"]
    report.append(f"{post:5s} {str(g):5s} k{kf} feet-above-floor-change={foot_gap:+.3f} | rightHand={np.round(rh,2)} | dist(rightHand, mouth)={np.linalg.norm(rh - (hd + [0, .06, .11])):.2f}")
plt.tight_layout(); plt.savefig(out, dpi=70)
print("\n".join(report))
