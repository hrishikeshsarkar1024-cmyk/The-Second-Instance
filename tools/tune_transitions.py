"""Search the waypoint angles/timings of tools/make_transitions.py for the largest worst-case clearance.
Prints the best settings; they are then written into make_transitions.py (the build itself stays deterministic)."""
import sys, json, random
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
import make_transitions as T
from rig import clip_pose

mk = T.Maker()
A = clip_pose(mk.c["sit_start"], -1); B = clip_pose(mk.c["sit_cross_leg"], 0); A2 = clip_pose(mk.c["sit_end"], 0)
rec = mk.recorded_max()

def score(which, x):
    if which == "cross":
        lift, over, high_fwd, r0, r1, tor0 = (x[0], x[1], x[2], x[3]), (x[4], x[5], x[6], -2), x[7], x[8], x[9], x[10]
        fr = mk.make(A, B, 2.8, [(0.27, lift), (0.51, over), (0.84, (41, -31, high_fwd, -2))],
                     t_left=(0.08, 1.0), t_right=(r0, r1), t_arms=(0.0, 0.35), t_torso=(tor0, 0.95))
        ok, _ = mk.check("x", fr, A, B, rec)
    else:
        lift, back, own, r0, r1, tor0, tor1 = (x[0], -31, x[1], -2), (x[2], x[3], x[4], -2), (x[5], x[6], x[7], 2), x[8], x[9], x[10], x[11]
        fr = mk.make(B, A2, 2.6, [(0.16, lift), (0.50, back), (0.75, own)],
                     t_left=(0.0, 0.92), t_right=(r0, r1), t_arms=(0.78, 1.0), t_torso=(tor0, tor1))
        ok, _ = mk.check("x", fr, B, A2, rec)
    return mk.last_min_spare, fr

SPACES = {
    #          lift elev,az,fwd,side | over elev,az,fwd | high fwd | right start,end | torso start
    "cross": ([25, 10, 45, 3, 31, -28, 48, 45, 0.52, 0.80, 0.38],
              [(18, 34), (0, 18), (35, 58), (0, 6), (26, 40), (-34, -20), (38, 60), (30, 55), (0.42, 0.62), (0.72, 0.92), (0.25, 0.5)]),
    #            lift elev,fwd | back elev,az,fwd | own elev,az,fwd | right start,end | torso start,end
    "uncross": ([41, 45, 34, -26, 50, 28, 6, 48, 0.20, 0.50, 0.12, 0.62],
                [(38, 48), (30, 55), (28, 42), (-32, -18), (38, 60), (20, 36), (0, 15), (38, 58), (0.12, 0.32), (0.4, 0.62), (0.0, 0.3), (0.5, 0.8)]),
}

def tune(which, iters, seed=1):
    rnd = random.Random(seed)
    x0, bounds = SPACES[which]
    clamp = lambda v, b: min(b[1], max(b[0], v))
    best_x = list(x0); best = score(which, best_x)[0]
    print(f"{which}: start spare {best*100:+.2f} cm", flush=True)
    step = 0.35
    for it in range(iters):
        cand = [clamp(v + rnd.gauss(0, step) * (b[1] - b[0]) * 0.5, b) if rnd.random() < 0.5 else v for v, b in zip(best_x, bounds)]
        # keep the timing windows ordered
        sp = score(which, cand)[0]
        if sp > best:
            best, best_x = sp, cand
            print(f"  it {it:3d}: spare {best*100:+.2f} cm  {[round(v, 2) for v in best_x]}", flush=True)
        if it % 25 == 24: step *= 0.7
    return best, best_x

if __name__ == "__main__":
    which = sys.argv[1]; iters = int(sys.argv[2]) if len(sys.argv) > 2 else 60
    b, x = tune(which, iters)
    print(f"BEST {which}: spare {b*100:+.2f} cm  {[round(v, 2) for v in x]}")
