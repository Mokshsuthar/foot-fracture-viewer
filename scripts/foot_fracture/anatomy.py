"""Place BodyParts3D bones and muscles in the foot frame (mm) using fit_params.json."""
import numpy as np

import fit as F


def _toe_apply(v, tf):
    j = np.array(tf["joint"])
    r = np.array(tf["rot"])
    return (v - j) @ r.T + j


def place_anatomy(raw, params):
    """raw: {name: (n,3) BodyParts3D mm}. Returns {name: (n,3) foot-frame mm}."""
    out = {k: F.anatomy_rigid(v, params) for k, v in raw.items()}
    toes = params.get("toes")
    if not toes:
        return out
    toe_bones = {}
    for i, chain in enumerate(F.BONE_NAMES_TOES):
        for n in chain:
            toe_bones[n] = i
    joints = np.array([t["joint"] for t in toes])
    tips = np.array([t["axis_tip"] for t in toes])
    for k, v in out.items():
        if k in toe_bones:
            out[k] = _toe_apply(v, toes[toe_bones[k]])
            continue
        if k in ("tibia", "fibula", "talus", "calcaneus") or k.startswith(("metatarsal", "sesamoid")):
            continue
        if "cuneiform" in k or k in ("navicular", "cuboid"):
            continue
        # soft tissue: vertices that run into a toe follow that toe's joint transform
        res = v.copy()
        best_w = np.zeros(len(v))
        for i, tf in enumerate(toes):
            a, b = joints[i], tips[i]
            ab = b - a
            t = ((v - a) @ ab) / (ab @ ab)                    # 0 at the MTP joint, 1 at the tip
            closest = a + np.clip(t, 0, 1.3)[:, None] * ab
            dist = np.linalg.norm(v - closest, axis=1)
            near = np.clip(1.0 - (dist - 9.0) / 4.0, 0, 1)   # within ~9-13 mm of the toe axis
            w = np.clip((t + 0.10) / 0.25, 0, 1) * near
            w = w * w * (3 - 2 * w)
            moved = _toe_apply(v, tf)
            take = w > best_w
            res[take] = v[take] + (moved[take] - v[take]) * w[take, None]
            best_w[take] = w[take]
        out[k] = res
    return out
