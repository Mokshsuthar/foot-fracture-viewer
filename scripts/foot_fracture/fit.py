"""Fit the BodyParts3D left-foot anatomy inside a (mirrored) skin sculpt.

Everything here works in millimetres in the *foot frame*:
    +X = lateral (patient's left), -X = medial (big-toe side)
    -Y = toward the toes, Y=0 = back of the heel skin
    +Z = up, Z=0 = sole

The skin sculpt is a right foot with bulkier instep and ankle than the scanned
skeleton, so it is mirrored and then gently warped (see `warp_skin`): body and toe
lengths are matched to the bones, the dorsum is lowered over the metatarsals and
the leg stump is re-centred on the tibia and fibula.
The scanned bones keep their true size and shape.
"""
import math
import os

import numpy as np

SKIN_LENGTH_MM = 236.0          # heel-to-toe length the raw sculpt is scaled to before warping
DZ = 15.0                       # sole skin -> BodyParts3D z=0 (plantar pad thickness)
HEEL_PAD = 8.0                  # skin behind the calcaneus

# Measured on the mirrored, 236 mm-scaled sculpt (toe 1 = big toe).
TOE_BOUNDS = [-24.0, -7.5, 8.0, 22.0]          # X boundaries between neighbouring toes
TOE_WEB_Y = [-191.0, -193.5, -195.0, -190.0, -186.0]   # where the toes actually separate
TOE_BLEND = 2.2                                 # mm, cross-fade of toe parameters at a boundary
WEB_FRACTION = [0.52, 0.47, 0.45, 0.45, 0.45]   # web position along the proximal phalanx
TIP_PULP = [4.8, 3.8, 3.6, 3.4, 3.2]            # soft tissue beyond the distal phalanx tip
TIP_KEEP = 0.45                                 # distal share of each toe (nail) left unstretched
TIP_SCALE = 1.0

BONE_NAMES_TOES = [
    ["proximal_phalanx_1", "distal_phalanx_1"],
    ["proximal_phalanx_2", "middle_phalanx_2", "distal_phalanx_2"],
    ["proximal_phalanx_3", "middle_phalanx_3", "distal_phalanx_3"],
    ["proximal_phalanx_4", "middle_phalanx_4", "distal_phalanx_4"],
    ["proximal_phalanx_5", "middle_phalanx_5", "distal_phalanx_5"],
]


# ---------------------------------------------------------------- skin frame
def skin_to_foot_frame(co):
    """Raw OBJ coords (after Blender's Y-up import) -> mirrored left-foot frame, mm."""
    sc = SKIN_LENGTH_MM / (co[:, 0].max() - co[:, 0].min())
    p = np.stack([-co[:, 2], co[:, 0], co[:, 1]], 1).astype(np.float64) * sc
    return p, sc


def skin_frame_offsets(p):
    """Offsets that put the heel at Y=0 and the sole at Z=0 (computed once on the full mesh)."""
    return np.array([0.0, -p[:, 1].max(), -p[:, 2].min()])


def toe_weights(x):
    """Soft membership (n,5) of X positions in the five toe bands."""
    edges = [-1e9] + TOE_BOUNDS + [1e9]
    w = np.zeros((len(x), 5))
    for i in range(5):
        lo = np.clip((x - edges[i]) / TOE_BLEND + 0.5, 0, 1) if i > 0 else 1.0
        hi = np.clip((edges[i + 1] - x) / TOE_BLEND + 0.5, 0, 1) if i < 4 else 1.0
        w[:, i] = lo * hi
    return w / w.sum(1, keepdims=True)


def measure_toe_tips(p):
    """Most distal Y of the raw skin in each toe band."""
    tips = []
    edges = [-1e9] + TOE_BOUNDS + [1e9]
    for i in range(5):
        m = (p[:, 0] > edges[i] + 1.5) & (p[:, 0] < edges[i + 1] - 1.5) & (p[:, 1] < -195)
        tips.append(float(p[m, 1].min()))
    return tips


_YGRID = np.arange(-260.0, 0.01, 0.25)
WEB_SOFT = 9.0      # mm over which the body scale blends into the toe stretch


def _toe_y_map(i, params):
    """Smooth (C1) 1-D map of Y for toe i: body scale behind the web, stretched toe, unstretched nail."""
    sb = params["body_scale"]
    yw, yt, tt = TOE_WEB_Y[i], params["skin_tips"][i], params["target_tips"][i]
    ym = yt + TIP_KEEP * (yw - yt)
    g = _YGRID
    t_web = _smooth((yw + WEB_SOFT / 2 - g) / WEB_SOFT)          # 0 behind the web -> 1 in the toe
    t_tip = _smooth((ym + 3.0 - g) / 6.0)                        # 0 in the shaft -> 1 at the nail
    base = sb * (1 - t_web) + TIP_SCALE * t_tip                  # slope without the shaft stretch
    shaft = t_web * (1 - t_tip)                                  # where the unknown slope a1 applies
    # integrate slope from the heel (y=0) toward the toes and solve a1 so the tip lands on target
    def integ(f):
        c = np.cumsum(f[::-1])[::-1] * 0.25
        return -(c - c[-1])                                       # value at y: -int_y^0 f
    ib, ish = integ(base), integ(shaft)
    k = int(np.argmin(np.abs(g - yt)))
    a1 = (tt - ib[k]) / ish[k]
    return ib + a1 * ish


def warp_skin(p, params):
    """Anatomical proportion warp. p: (n,3) mm in foot frame. Returns a new array."""
    q = p.copy()
    y = p[:, 1]
    w = toe_weights(p[:, 0])
    out = np.zeros(len(p))
    for i in range(5):
        out += w[:, i] * np.interp(y, _YGRID, _toe_y_map(i, params))
    q[:, 1] = out
    # leg stump: per-height affine in X and Y so it wraps the tibia / fibula / Achilles
    leg = params.get("leg")
    if leg:
        z = p[:, 2]
        zs = np.array(leg["z"])
        wz = _smooth((z - 24.0) / 34.0)                 # X: fades in above the heel pad
        wzy = _smooth((z - 34.0) / 30.0)                # Y: full by malleolus height
        wyx = _smooth((q[:, 1] + 122.0) / 30.0)         # both fade out toward the midfoot
        wyy = _smooth((q[:, 1] + 142.0) / 52.0)
        ax, bx = np.interp(z, zs, leg["ax"]), np.interp(z, zs, leg["bx"])
        ay, by = np.interp(z, zs, leg["ay"]), np.interp(z, zs, leg["by"])
        q[:, 0] = p[:, 0] + wz * wyx * ((ax - 1.0) * p[:, 0] + bx)
        q[:, 1] = q[:, 1] + wzy * wyy * ((ay - 1.0) * q[:, 1] + by)
    q[:, 2] = p[:, 2] * params.get("kz", 1.0)
    zp = params.get("zprof")
    if zp:                                        # lower the dorsum over the mid / forefoot
        q[:, 2] *= np.interp(q[:, 1], zp["y"], zp["r"], left=1.0, right=1.0)
    return q


# Back of the heel / Achilles line, seen from the side (Y of the most posterior skin, mm, by height).
# A real heel is roundest low down (fat pad behind the calcaneus) and the line then runs smoothly
# forward up the Achilles tendon. The leg-stump warp pushes the skin back above the heel and leaves a
# second hump at ~55 mm, so the posterior skin is pulled forward onto this curve. It keeps >= 5 mm of
# cover over the BodyParts3D calcaneal tendon.
HEEL_BACK_Z = [32.0, 40.0, 48.0, 56.0, 64.0, 72.0, 80.0, 88.0, 96.0]
HEEL_BACK_Y = [0.0, -0.45, -1.35, -2.55, -3.95, -5.4, -6.85, -8.45, -10.0]
HEEL_BACK_DEPTH = 30.0          # mm in front of the back line over which the correction fades out


def heel_back_profile(p):
    """Pull the posterior heel / Achilles skin forward onto HEEL_BACK_Y. p: (n,3) mm. Returns a new array."""
    q = p.copy()
    zb = np.arange(0.0, 161.0, 1.0)
    back = np.full(len(zb), np.nan)
    for i, z in enumerate(zb):
        m = np.abs(p[:, 2] - z) < 1.0
        if m.any():
            back[i] = p[m, 1].max()
    ok = ~np.isnan(back)
    back = np.interp(zb, zb[ok], back[ok])
    k = np.exp(-0.5 * (np.arange(-6, 7) / 2.5) ** 2)
    k /= k.sum()
    back = np.convolve(np.pad(back, 6, mode="edge"), k, mode="valid")        # smooth current back line
    target = np.interp(zb, HEEL_BACK_Z, HEEL_BACK_Y)
    dy = np.minimum(target - back, 0.0)                                       # only ever pull forward
    dy *= _smooth((zb - 30.0) / 6.0) * _smooth((100.0 - zb) / 10.0)            # leave heel pad and leg alone
    dy = np.convolve(np.pad(dy, 6, mode="edge"), k, mode="valid")
    z = p[:, 2]
    dyv = np.interp(z, zb, dy)
    bv = np.interp(z, zb, back)
    w = _smooth((p[:, 1] - (bv - HEEL_BACK_DEPTH)) / HEEL_BACK_DEPTH)
    q[:, 1] = p[:, 1] + dyv * w
    return q


def _smooth(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------------- anatomy
def rot_z(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])


def anatomy_rigid(v, params):
    """BodyParts3D mm coords -> foot frame (yaw about the heel, then translate)."""
    piv = np.array(params["pivot"])
    return (v - piv) @ rot_z(math.radians(params["yaw_deg"])).T + np.array(params["t"])


def read_manifest(ref_dir):
    rows = []
    with open(os.path.join(ref_dir, "manifest.tsv")) as fh:
        for line in fh:
            fid, kind, name = line.strip().split("\t")
            rows.append((fid, kind, name))
    return rows


def rodrigues(axis, ang):
    axis = axis / np.linalg.norm(axis)
    k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    return np.eye(3) + math.sin(ang) * k + (1 - math.cos(ang)) * (k @ k)


def rot_between(a, b):
    a = a / np.linalg.norm(a)
    b = b / np.linalg.norm(b)
    ax = np.cross(a, b)
    n = np.linalg.norm(ax)
    if n < 1e-9:
        return np.eye(3)
    return rodrigues(ax / n, math.atan2(n, float(a @ b)))


