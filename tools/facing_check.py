"""Body-relative sanity checks for the converted clips (catches "she turned around" and "arms behind her back").
   python tools/facing_check.py [model.vrm]   -> prints a table, exits 1 on failure"""
import json, sys, math
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
import clip_check as cc

ROOT = Path(__file__).resolve().parent.parent

def world_rot(c, bone, f):
    chain, x = [], bone
    while x: chain.append(x); x = cc.PAR[x]
    R = np.eye(3)
    for x in reversed(chain):
        q = c["bones"].get(x); R = R @ (cc.q2m(q[f * 4:f * 4 + 4]) if q else np.eye(3))
    return R

def measure(c, f):
    pos = cc.fk_clip(c, f)
    Rh = world_rot(c, "hips", f)
    head_fwd = world_rot(c, "head", f) @ [0, 0, 1]
    body = lambda b: Rh.T @ (pos[b] - pos["hips"])          # position in her own hip frame: +z = in front of her
    return {"head_yaw": math.degrees(math.atan2(head_fwd[0], head_fwd[2])), "hips_up": (Rh @ [0, 1, 0])[1],
            "hands_front": max(body("leftHand")[2], body("rightHand")[2]), "hands_min_front": min(body("leftHand")[2], body("rightHand")[2]),
            "knee_front": (body("leftLowerLeg")[2] + body("rightLowerLeg")[2]) / 2, "pos": pos, "head_fwd": head_fwd}

# what each clip must look like at its middle frame (body-relative)
RULES = {
    "wave":          lambda m: abs(m["head_yaw"]) < 35,
    "hug":           lambda m: abs(m["head_yaw"]) < 35 and m["hands_min_front"] > 0.1,
    "kiss":          lambda m: abs(m["head_yaw"]) < 35 and m["hands_front"] > 0.05,       # blown kiss; see kiss_reaches_face
    "lookathands":   lambda m: abs(m["head_yaw"]) < 45 and m["hands_front"] > 0.1,
    "lookatfeet":    lambda m: abs(m["head_yaw"]) < 45,
    "speak":         lambda m: abs(m["head_yaw"]) < 40,
    "sit_cross_leg": lambda m: abs(m["head_yaw"]) < 35 and m["knee_front"] > 0.15,
    "sit_relaxed":   lambda m: abs(m["head_yaw"]) < 35 and m["knee_front"] > 0.15,
    "sleep":         lambda m: abs(m["hips_up"]) < 0.5 and m["head_fwd"][2] > 0.3,      # lying down, face turned to the camera
    "sleep1":        lambda m: m["knee_front"] > 0.15 or abs(m["hips_up"]) < 0.5,         # going down: sitting, then lying back
    "sleep2":        lambda m: abs(m["hips_up"]) < 0.5,                                   # lying, rolling over
    "sit_start":     lambda m: abs(m["head_yaw"]) < 35 and m["knee_front"] > 0.15,       # sitting down / seated
    "sit_end":       lambda m: abs(m["head_yaw"]) < 35,                                   # getting up
    "sit_cross":     lambda m: abs(m["head_yaw"]) < 35 and m["knee_front"] > 0.15,
    "sit_uncross":   lambda m: abs(m["head_yaw"]) < 35 and m["knee_front"] > 0.15,
}
FACES_AWAY_AT_END = {"turnaround", "turned"}      # she turns her back to you (to open an app on the screen behind her)
STARTS_STANDING = {"sleep1"}           # chained clips: only these must face the camera on their first frame

if __name__ == "__main__":
    bad = 0
    for n in json.loads((ROOT / "renderer/clips/index.json").read_text()):
        c = json.loads((ROOT / f"renderer/clips/{n}.json").read_text())
        for frac in (0.0, 0.5, 0.95):
            m = measure(c, int(frac * (c["frames"] - 1)))
            if n == "turned": ok = abs(m["head_yaw"]) > 120
            elif n == "turnaround": ok = abs(m["head_yaw"]) < 40 if frac == 0.0 else (abs(m["head_yaw"]) > 120 if frac == 0.95 else True)
            elif frac == 0.5: ok = RULES.get(n, lambda m: True)(m)
            elif n.startswith("sleep"): ok = abs(m["head_yaw"]) < 60 if (frac == 0.0 and n in STARTS_STANDING) else True
            else: ok = abs(m["head_yaw"]) < 60
            bad += not ok
            print(f"{'ok  ' if ok else 'FAIL'} {n:13s} {int(frac*100):3d}%  head yaw {m['head_yaw']:+6.1f}°  hands in front {m['hands_min_front']:+.2f}/{m['hands_front']:+.2f} m"
                  f"  knees in front {m['knee_front']:+.2f} m  hips-up {m['hips_up']:+.2f}")
    sys.exit(1 if bad else 0)
