"""Solve the anatomy-in-skin fit. Writes fit_params.json and pushout.npz. Run inside Blender.

    blender -b --python scripts/foot_fracture/solve_fit.py -- <skin_work.blend> [overlay_dir]

<skin_work.blend> holds one decimated copy of the raw sculpt (made by foot_fracture.py `work`).

Steps
  1. rigid placement of the scanned skeleton (yaw + shift) from the skin's mid-line
  2. skin warp parameters: body scale, per-toe lengths, dorsum height profile, leg stump affine
  3. per-toe joint rotations so each phalanx chain runs down the middle of its toe
  4. a smooth push-out field where bones / tendons still lack soft-tissue cover
"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

sys.dont_write_bytecode = True      # Blender ignores PYTHONDONTWRITEBYTECODE; keep the repo free of __pycache__
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import anatomy as AN  # noqa: E402
import fit as F  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
REF = os.path.join(ROOT, "references", "bodyparts3d_left_foot")
argv = sys.argv[sys.argv.index("--") + 1:]
SKIN_BLEND = argv[0]
OVERLAY = argv[1] if len(argv) > 1 else None


def np_verts(me):
    c = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", c)
    return c.reshape(-1, 3).astype(np.float64)


bpy.ops.wm.open_mainfile(filepath=SKIN_BLEND)
skin_ob = [o for o in bpy.data.objects if o.type == "MESH"][0]
P, sc = F.skin_to_foot_frame(np_verts(skin_ob.data))
off = F.skin_frame_offsets(P)
P += off
me = skin_ob.data


def set_skin(pts):
    me.vertices.foreach_set("co", (pts * 0.001).astype(np.float32).ravel())
    me.update()


set_skin(P)
bm = bmesh.new()
bm.from_mesh(me)
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)   # the mirror flips winding; also heals stray patches
bm.to_mesh(me)
bm.free()

A, OBJ = {}, {}
for fid, kind, name in F.read_manifest(REF):
    bpy.ops.wm.stl_import(filepath=os.path.join(REF, f"FMA{fid}.stl"))
    ob = bpy.context.selected_objects[0]
    ob.name = name
    A[name] = (kind, np_verts(ob.data))
    OBJ[name] = ob

params = {"pivot": [79.0, -9.2, 0.0], "yaw_deg": -10.7, "t": [0.0, 0.0, F.DZ], "body_scale": 0.95,
          "kz": 1.0, "skin_scale": sc, "skin_offset": off.tolist()}
foot_bones = [k for k, (kind, _) in A.items() if kind == "bone" and k not in ("tibia", "fibula")]
body_bones = [k for k in foot_bones if "phalanx" not in k]


def mids(pts, ys, zmax=None):
    out = []
    for a in ys:
        s = pts[(pts[:, 1] >= a) & (pts[:, 1] < a + 6)]
        if zmax is not None:
            s = s[s[:, 2] < zmax]
        out.append((s[:, 0].min() + s[:, 0].max()) / 2 if len(s) > 5 else np.nan)
    return np.array(out)


# ---- 1. rigid placement + body scale
for it in range(3):
    sb = params["body_scale"]
    ys = np.arange(-165, -22, 6.0)
    skin_body = P[P[:, 1] > -185].copy()
    skin_body[:, 1] *= sb
    ms = mids(skin_body, ys, zmax=42)
    best = None
    for yaw in np.arange(-18, -4, 0.25):
        params["yaw_deg"] = float(yaw)
        params["t"] = [0.0, 0.0, F.DZ]
        B = np.concatenate([F.anatomy_rigid(A[k][1], params) for k in body_bones])
        ty = -F.HEEL_PAD - B[:, 1].max()
        B[:, 1] += ty
        mb = mids(B, ys)
        ok = ~np.isnan(ms) & ~np.isnan(mb)
        tx = float(np.mean(ms[ok] - mb[ok]))
        err = float(np.mean((ms[ok] - mb[ok] - tx) ** 2))
        if best is None or err < best[0]:
            best = (err, float(yaw), tx, float(ty))
    params["yaw_deg"], params["t"] = best[1], [best[2], best[3], F.DZ]
    T = {k: F.anatomy_rigid(v, params) for k, (kind, v) in A.items()}
    webs = []
    for i, chain in enumerate(F.BONE_NAMES_TOES):
        pp = T[chain[0]]
        webs.append(pp[:, 1].max() - F.WEB_FRACTION[i] * (pp[:, 1].max() - pp[:, 1].min()))
    params["body_scale"] = float(np.mean(np.array(webs) / np.array(F.TOE_WEB_Y)))
    print(f"[fit] iter {it}: yaw {best[1]:.2f} tx {best[2]:.2f} ty {best[3]:.2f} rms {math.sqrt(best[0]):.2f} "
          f"body_scale {params['body_scale']:.4f} webs {np.round(webs, 1).tolist()}")

params["skin_tips"] = F.measure_toe_tips(P)
params["target_tips"] = [float(T[ch[-1]][:, 1].min() - F.TIP_PULP[i]) for i, ch in enumerate(F.BONE_NAMES_TOES)]
print("[fit] skin tips", np.round(params["skin_tips"], 1).tolist(), "targets", np.round(params["target_tips"], 1).tolist())
allp = np.concatenate([v for v in T.values()])

# ---- 2a. leg stump: per-height affine (X and Y) that wraps tibia / fibula / tendons
Py = F.warp_skin(P, params)                    # Y warp only so far
zs, AX, BX, AY, BY = [], [], [], [], []
for z0 in np.arange(45.0, Py[:, 2].max() - 4, 10.0):
    sa = allp[(allp[:, 2] >= z0) & (allp[:, 2] < z0 + 10) & (allp[:, 1] > -100)]
    sk = Py[(Py[:, 2] >= z0) & (Py[:, 2] < z0 + 10) & (Py[:, 1] > -100)]
    a0, a1 = sa[:, 0].min() - 3.5, sa[:, 0].max() + 3.5
    s0, s1 = sk[:, 0].min(), sk[:, 0].max()
    ax = float(np.clip((a1 - a0) / (s1 - s0), 0.88, 1.2))
    bx = (a0 + a1) / 2 - ax * (s0 + s1) / 2
    ay = by = None
    if z0 >= 95:
        sk2 = Py[(Py[:, 2] >= z0) & (Py[:, 2] < z0 + 10)]
        f0, f1 = sa[:, 1].min() - 4.0, sa[:, 1].max() + 5.0
        t0, t1 = sk2[:, 1].min(), sk2[:, 1].max()
        ay = float(np.clip((f1 - f0) / (t1 - t0), 0.7, 1.15))
        by = (f0 + f1) / 2 - ay * (t0 + t1) / 2
    zs.append(z0 + 5)
    AX.append(ax)
    BX.append(bx)
    AY.append(ay)
    BY.append(by)
first = next(i for i, v in enumerate(AY) if v is not None)
AY = [AY[first] if v is None else v for v in AY]
BY = [BY[first] if v is None else v for v in BY]


def smooth_curve(v):
    """Cubic through the per-slab values, held constant below the first slab, then rounded (no kinks)."""
    c = np.polyfit(np.array(zs), np.array(v, dtype=float), 3)
    cur = np.polyval(c, np.clip(ZD, zs[0], zs[-1]))
    k = np.ones(17) / 17.0
    for _ in range(2):
        cur = np.convolve(np.pad(cur, 8, mode="edge"), k, mode="valid")
    return cur.tolist()


ZD = np.arange(20.0, zs[-1] + 6.0, 1.0)
params["leg"] = {"z": ZD.tolist(), "ax": smooth_curve(AX), "bx": smooth_curve(BX), "ay": smooth_curve(AY), "by": smooth_curve(BY)}
for i in range(0, len(ZD), 10):
    print(f"[fit] leg z {ZD[i]:5.1f}: x*{params['leg']['ax'][i]:.3f} {params['leg']['bx'][i]:+.1f}   "
          f"y*{params['leg']['ay'][i]:.3f} {params['leg']['by'][i]:+.1f}")

# ---- 2b. dorsum height profile (Z scale per Y slice) over the mid / forefoot, after the leg warp
Pl = F.warp_skin(P, params)
ys = np.arange(-198.0, -74.0, 6.0)
rr = []
for y0 in ys:
    sa = allp[(allp[:, 1] >= y0) & (allp[:, 1] < y0 + 6) & (allp[:, 2] < 95)]
    sk = Pl[(Pl[:, 1] >= y0) & (Pl[:, 1] < y0 + 6) & (Pl[:, 2] < 110)]
    r = (sa[:, 2].max() + 3.2) / sk[:, 2].max()
    rr.append(float(np.clip(r, 0.72, 1.04)))
rr = np.array(rr)
print("[fit] dorsum raw ratio", " ".join(f"{y + 3:.0f}:{r:.2f}" for y, r in zip(ys, rr)))
fade = F._smooth((ys + 3 + 190) / 24.0) * F._smooth((-92 - (ys + 3)) / 26.0)   # behind the webs .. under the shin
rr = 1 + (rr - 1) * fade
for _ in range(3):
    pad = np.concatenate([[1.0], rr, [1.0]])
    rr = (pad[:-2] + 2 * pad[1:-1] + pad[2:]) / 4
rr = 1 + (rr - 1) * np.sqrt(fade)
yd = np.arange(ys[0] + 3, ys[-1] + 3.01, 1.0)                                   # 1 mm samples, rounded
rd = np.interp(yd, ys + 3, rr)
k = np.ones(7) / 7.0
rd = np.convolve(np.pad(rd, 3, mode="edge"), k, mode="valid")
params["zprof"] = {"y": yd.tolist(), "r": rd.tolist()}
print("[fit] dorsum z-scale ", " ".join(f"{y + 3:.0f}:{r:.2f}" for y, r in zip(ys, rr)))

Pw = F.warp_skin(P, params)
params["cut_z"] = float(Pw[:, 2].max() - 2.5)

# ---- 3. per-toe joint transforms: aim each phalanx chain at the centre of its skin toe
edges = [-1e9] + F.TOE_BOUNDS + [1e9]
toes = []
for i, chain in enumerate(F.BONE_NAMES_TOES):
    pp, dp = T[chain[0]], T[chain[-1]]
    J = pp[pp[:, 1] > pp[:, 1].max() - 4].mean(0)
    Bt = dp[dp[:, 1] < dp[:, 1].min() + 3].mean(0)
    band = (Pw[:, 0] > edges[i] + 0.5) & (Pw[:, 0] < edges[i + 1] - 0.5)
    s = Pw[band & (Pw[:, 1] > Bt[1] - 1) & (Pw[:, 1] < Bt[1] + 9)]
    zb, zt = s[:, 2].min(), s[:, 2].max()
    C = np.array([(s[:, 0].min() + s[:, 0].max()) / 2, Bt[1], zb + 0.56 * (zt - zb)])
    R = F.rot_between(Bt - J, C - J)
    toes.append({"joint": J.tolist(), "rot": R.tolist(), "axis_tip": Bt.tolist(), "target": C.tolist()})
    print(f"[fit] toe {i + 1}: joint {np.round(J, 1).tolist()} tip {np.round(Bt, 1).tolist()} -> {np.round(C, 1).tolist()} "
          f"skin z[{zb:.1f},{zt:.1f}] x[{s[:, 0].min():.1f},{s[:, 0].max():.1f}]")
params["toes"] = toes

with open(os.path.join(HERE, "fit_params.json"), "w") as fh:
    json.dump(params, fh, indent=1)
print("[fit] wrote fit_params.json")

# ---- 4. push-out field
final = AN.place_anatomy({k: v for k, (kind, v) in A.items()}, params)
# Only bones drive the push: tendons and muscle bellies are soft and get tucked under the skin later.
AP = np.concatenate([v[v[:, 2] < params["cut_z"] - 3] for k, v in final.items() if A[k][0] == "bone"])
is_bone_pt = np.ones(len(AP), dtype=bool)

ed = np.empty(len(me.edges) * 2, dtype=np.int32)
me.edges.foreach_get("vertices", ed)
ed = ed.reshape(-1, 2)
deg = np.bincount(ed.ravel(), minlength=len(Pw)).astype(np.float64)
polys = [list(p.vertices) for p in me.polygons]


def nb_avg(s):
    acc = np.bincount(ed[:, 0], weights=s[ed[:, 1]], minlength=len(s)) + np.bincount(ed[:, 1], weights=s[ed[:, 0]], minlength=len(s))
    return acc / np.maximum(deg, 1)


def nb_avg_vec(dv):
    return np.stack([nb_avg(dv[:, c]) for c in range(3)], 1)


DIRS = [Vector((0, 0, 1)), Vector((0.3, 0.2, 0.93)).normalized(), Vector((1, 0.1, 0.2)).normalized()]


def inside_mesh(tree, p):
    votes = 0
    for dvec in DIRS:
        o = Vector(p)
        n = 0
        for _ in range(40):
            loc, nor, idx, dist = tree.ray_cast(o, dvec)
            if loc is None:
                break
            n += 1
            o = loc + dvec * 1e-3
        votes += n % 2
    return votes >= 2


def report(tag, pts_skin):
    tree = BVHTree.FromPolygons([Vector(p) for p in pts_skin.tolist()], polys)
    rng = np.random.default_rng(0)
    for k, v in final.items():
        v = v[v[:, 2] < params["cut_z"] - 3]
        if len(v) == 0:
            continue
        if len(v) > 500:
            v = v[rng.choice(len(v), 500, replace=False)]
        d = np.empty(len(v))
        for i, p in enumerate(v):
            loc, nor, idx, dist = tree.find_nearest(Vector(p))
            d[i] = dist if (dist > 16 or inside_mesh(tree, p)) else -dist
        worst = v[np.argmin(d)]
        flag = " <<<" if d.min() < 0.8 else ""
        print(f"[{tag}] {k:32s} min {d.min():6.1f} p5 {np.percentile(d, 5):6.1f} median {np.median(d):6.1f} "
              f"frac<1mm {(d < 1).mean():.2f} worst@{np.round(worst, 0).tolist()}{flag}")


report("depth0", Pw)
MAX_PUSH = 5.0
set_skin(Pw)
nrm = np.empty(len(me.vertices) * 3, dtype=np.float32)
me.vertices.foreach_get("normal", nrm)
nrm = nrm.reshape(-1, 3).astype(np.float64)
for _ in range(150):                      # low-frequency push direction (no folding in grooves)
    nrm = 0.5 * nrm + 0.5 * nb_avg_vec(nrm)
nrm /= np.maximum(np.linalg.norm(nrm, axis=1), 1e-9)[:, None]
movable = Pw[:, 2] < params["cut_z"] - 1.0   # leave the stump's cut face alone
push = np.zeros(len(Pw))
LIMIT = 2.2 + (MAX_PUSH - 2.2) * F._smooth((Pw[:, 1] + 198.0) / 22.0)
cur = Pw.copy()
for rnd in range(5):
    tree = BVHTree.FromPolygons([Vector(p) for p in cur.tolist()], polys)
    need = np.zeros(len(cur))
    nviol = 0
    for p, isb in zip(AP, is_bone_pt):
        pv = Vector(p)
        loc, nor, idx, dist = tree.find_nearest(pv)
        toe = p[1] < -172
        tmin = (1.5 if toe else 2.6) if isb else (0.5 if toe else 0.8)
        if dist > 16.0:
            continue
        d = dist if inside_mesh(tree, p) else -dist
        if d >= tmin:
            continue
        nviol += 1
        lack = min(tmin - d, 6.0 if isb else 2.5)       # tendons that still poke out get tucked in later
        for vi in polys[idx]:
            if lack > need[vi]:
                need[vi] = lack
    need *= movable
    sm = need.copy()
    for _ in range(5):                     # dilate, then a wide blur: broad soft bulges, no ridges
        sm = np.maximum(sm, nb_avg(sm))
    for _ in range(45):
        sm = 0.3 * sm + 0.7 * nb_avg(sm)
    push = np.minimum(push + 1.5 * sm * movable, LIMIT)
    cur = Pw + nrm * push[:, None]
    print(f"[push] round {rnd}: anatomy points lacking cover {nviol} of {len(AP)}, max lack {need.max():.1f} mm, field max {push.max():.1f}")
disp = nrm * push[:, None]
for _ in range(8):
    disp = 0.5 * disp + 0.5 * nb_avg_vec(disp)
cur = Pw + disp
# relax the pushed patches a little so tight grooves do not pinch
wsm = F._smooth(np.linalg.norm(disp, axis=1) / 1.2)
for _ in range(5):
    wsm = np.maximum(wsm, nb_avg(wsm))
for _ in range(4):
    wsm = 0.5 * wsm + 0.5 * nb_avg(wsm)
for _ in range(7):
    cur = cur + (0.5 * wsm * movable)[:, None] * (nb_avg_vec(cur) - cur)
disp = cur - Pw
np.savez_compressed(os.path.join(HERE, "pushout.npz"), raw=P.astype(np.float32), push=disp.astype(np.float32))
Pw = cur
set_skin(Pw)
report("depth1", Pw)

# ------------------------------------------------------------ overlay renders
if OVERLAY:
    os.makedirs(OVERLAY, exist_ok=True)
    for p in me.polygons:
        p.use_smooth = True
    skin = bpy.data.materials.new("skin")
    b = skin.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.9, 0.45, 0.3, 1)
    b.inputs["Alpha"].default_value = 0.33
    skin.surface_render_method = "BLENDED"
    me.materials.clear()
    me.materials.append(skin)
    mb = bpy.data.materials.new("bone")
    mb.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.9, 0.87, 0.75, 1)
    mm = bpy.data.materials.new("muscle")
    mm.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.55, 0.08, 0.06, 1)
    for k, ob in OBJ.items():
        ob.data.vertices.foreach_set("co", (final[k] * 0.001).astype(np.float32).ravel())
        ob.data.update()
        ob.data.materials.append(mb if A[k][0] == "bone" else mm)
        for p in ob.data.polygons:
            p.use_smooth = True
    sce = bpy.context.scene
    sce.render.engine = "BLENDER_EEVEE"
    sce.view_settings.view_transform = "Standard"
    w = bpy.data.worlds.new("w")
    sce.world = w
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (0.02, 0.02, 0.03, 1)
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 4
    sun.rotation_euler = (0.6, 0.3, 0.5)
    sce.collection.objects.link(sun)
    sce.render.resolution_x, sce.render.resolution_y = 1000, 700
    cd = bpy.data.cameras.new("c")
    cd.type = "ORTHO"
    cd.ortho_scale = 0.29
    cam = bpy.data.objects.new("c", cd)
    sce.collection.objects.link(cam)
    sce.camera = cam
    ctr = Vector((-0.005, -0.118, 0.06))
    views = {"medial": ((-1, 0, 0), (0, 0, 1)), "lateral": ((1, 0, 0), (0, 0, 1)),
             "dorsal": ((0, 0, 1), (1, 0, 0)), "front": ((0, -1, 0), (0, 0, 1))}
    for tag, hide_muscle in (("bones", True), ("muscles", False), ("skin", None)):
        for k, ob in OBJ.items():
            ob.hide_render = True if hide_muscle is None else (hide_muscle and A[k][0] != "bone")
        if hide_muscle is None:
            b.inputs["Alpha"].default_value = 1.0
            b.inputs["Base Color"].default_value = (0.75, 0.5, 0.38, 1)
            skin.surface_render_method = "DITHERED"
        for nme, (dv, up) in views.items():
            z = Vector(dv)
            y = Vector(up)
            x = y.cross(z).normalized()
            y = z.cross(x)
            loc = ctr + z * 0.8
            cam.matrix_world = Matrix(((x.x, y.x, z.x, loc.x), (x.y, y.y, z.y, loc.y), (x.z, y.z, z.z, loc.z), (0, 0, 0, 1)))
            sce.render.filepath = os.path.join(OVERLAY, f"{tag}_{nme}.png")
            bpy.ops.render.render(write_still=True)
