"""Read a VRM 1.0 file and return rest-pose world positions of the humanoid bones (normalized rig = identity rotations)."""
import json, struct
import numpy as np

PARENT = {
    "spine": "hips", "chest": "spine", "upperChest": "chest", "neck": "upperChest", "head": "neck",
    "leftShoulder": "upperChest", "leftUpperArm": "leftShoulder", "leftLowerArm": "leftUpperArm", "leftHand": "leftLowerArm",
    "rightShoulder": "upperChest", "rightUpperArm": "rightShoulder", "rightLowerArm": "rightUpperArm", "rightHand": "rightLowerArm",
    "leftUpperLeg": "hips", "leftLowerLeg": "leftUpperLeg", "leftFoot": "leftLowerLeg", "leftToes": "leftFoot",
    "rightUpperLeg": "hips", "rightLowerLeg": "rightUpperLeg", "rightFoot": "rightLowerLeg", "rightToes": "rightFoot",
}

def _local(node):
    t = np.array(node.get("translation", [0, 0, 0]), float)
    q = node.get("rotation", [0, 0, 0, 1]); s = node.get("scale", [1, 1, 1])
    x, y, z, w = q
    R = np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                  [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                  [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])
    M = np.eye(4); M[:3, :3] = R * np.array(s); M[:3, 3] = t
    return M

def load_rest(path):
    d = open(path, "rb").read()
    jl = struct.unpack("<I", d[12:16])[0]
    j = json.loads(d[20:20 + jl])
    nodes = j["nodes"]
    world = {}
    def walk(i, parent):
        M = parent @ _local(nodes[i]); world[i] = M
        for c in nodes[i].get("children", []): walk(c, M)
    child = {c for n in nodes for c in n.get("children", [])}
    for i in range(len(nodes)):
        if i not in child: walk(i, np.eye(4))
    hb = j["extensions"]["VRMC_vrm"]["humanoid"]["humanBones"]
    pos = {name: world[v["node"]][:3, 3].copy() for name, v in hb.items()}
    rot_identity = all(np.allclose(world[v["node"]][:3, :3] / np.linalg.norm(world[v["node"]][:3, 0]), np.eye(3), atol=1e-3)
                       for v in hb.values())
    return pos, rot_identity

def euler_xyz(x, y, z):
    """three.js default Euler order 'XYZ': R = Rx @ Ry @ Rz."""
    cx, sx, cy, sy, cz, sz = np.cos(x), np.sin(x), np.cos(y), np.sin(y), np.cos(z), np.sin(z)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return Rx @ Ry @ Rz

def pose_positions(rest, eulers, hips_offset=(0, 0, 0)):
    """Forward kinematics in normalized space. eulers: bone -> (x,y,z) radians."""
    out, rots = {}, {}
    out["hips"] = rest["hips"] + np.array(hips_offset)
    rots["hips"] = euler_xyz(*eulers.get("hips", (0, 0, 0)))
    def solve(b):
        if b in out: return
        p = PARENT[b]; solve(p)
        out[b] = out[p] + rots[p] @ (rest[b] - rest[p])
        rots[b] = rots[p] @ euler_xyz(*eulers.get(b, (0, 0, 0)))
    for b in PARENT:
        if b in rest: solve(b)
    return out, rots
