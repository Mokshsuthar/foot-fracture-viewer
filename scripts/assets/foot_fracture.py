"""Left foot with three metatarsal fractures: before surgery and after fixation.

An illustrative teaching model of a typical case (not a real patient and not a medical-image
reconstruction): skin from a foot sculpt (mirrored to a left foot and fitted to the skeleton),
bones / muscles / tendons from BodyParts3D, fractures and implants modelled by hand.

Run
    ./scripts/blender.sh scripts/assets/foot_fracture.py                    # build everything
    ./scripts/blender.sh scripts/assets/foot_fracture.py -- work <sculpt.obj>   # once: skin cache
    ./scripts/blender.sh scripts/foot_fracture/solve_fit.py -- cache/foot_fracture/skin_work.blend   # once: fit

Output
    blend/foot_fracture.blend
    exports/foot_fracture/foot_fracture.glb        post-op state (reduced bones + implants + sutures)
    exports/foot_fracture/foot_fracture.json       layers, labels, pre-op transforms, annotations
    renders/foot_fracture/*.png                    check renders

Coordinates while building are millimetres in the foot frame (+X lateral, -Y toes, +Z up, sole at Z=0);
everything is scaled to metres just before export.

Anatomy: BodyParts3D, (c) The Database Center for Life Science, licensed under CC Attribution-Share Alike 2.1 Japan.
"""
import json
import math
import os
import sys

sys.dont_write_bytecode = True      # Blender ignores PYTHONDONTWRITEBYTECODE; keep the repo free of __pycache__
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "foot_fracture"))

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

import anatomy as AN  # noqa: E402
import fit as F  # noqa: E402
from common import EXPORT_DIR, ROOT, reset_scene, save_blend, script_args  # noqa: E402

NAME = "foot_fracture"
REF = os.path.join(ROOT, "references", "bodyparts3d_left_foot")
FIT_DIR = os.path.join(ROOT, "scripts", "foot_fracture")
CACHE = os.path.join(ROOT, "cache", NAME)
WORK_BLEND = os.path.join(CACHE, "skin_work.blend")
RENDER_DIR = os.path.join(ROOT, "renders", NAME)
MM = 0.001

AXIS = np.array([[1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]])       # Blender (x, y, z) -> glTF (x, z, -y)
PARTS = []          # dicts: ob, group, label, desc, preop (4x4 mm, or None), postop_only, preop_only
NOTES = {}          # annotation anchor points (mm)


# =============================================================================== small helpers
def srgb_to_linear(c):
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def smooth01(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def unit(v):
    v = np.asarray(v, dtype=np.float64)
    return v / np.linalg.norm(v)


def mesh_verts(me):
    c = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", c)
    return c.reshape(-1, 3).astype(np.float64)


def set_verts(me, v):
    me.vertices.foreach_set("co", np.asarray(v, dtype=np.float32).ravel())
    me.update()


def mesh_normals(me):
    n = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("normal", n)
    return n.reshape(-1, 3).astype(np.float64)


def mesh_edges(me):
    e = np.empty(len(me.edges) * 2, dtype=np.int32)
    me.edges.foreach_get("vertices", e)
    return e.reshape(-1, 2)


def neighbour_avg(vals, ed, n):
    deg = np.maximum(np.bincount(ed.ravel(), minlength=n), 1).astype(np.float64)
    if vals.ndim == 1:
        acc = np.bincount(ed[:, 0], weights=vals[ed[:, 1]], minlength=n) + np.bincount(ed[:, 1], weights=vals[ed[:, 0]], minlength=n)
        return acc / deg
    return np.stack([neighbour_avg(vals[:, c], ed, n) for c in range(vals.shape[1])], 1)


def cavity(me):
    """> 0 in concavities, < 0 on ridges (roughly in units of edge length)."""
    v, ed, nr = mesh_verts(me), mesh_edges(me), mesh_normals(me)
    if len(ed) == 0:
        return np.zeros(len(v))
    lap = neighbour_avg(v, ed, len(v)) - v
    el = np.linalg.norm(v[ed[:, 0]] - v[ed[:, 1]], axis=1).mean()
    return (lap * nr).sum(1) / max(el, 1e-6)


def value_noise(p, seed, wavelengths=(40.0, 17.0, 7.0), gains=(1.0, 0.6, 0.35)):
    """Cheap smooth pseudo-noise in [-1, 1] from sums of rotated sines."""
    rng = np.random.default_rng(seed)
    out = np.zeros(len(p))
    for wl, g in zip(wavelengths, gains):
        for _ in range(3):
            k = unit(rng.normal(size=3)) * (2 * math.pi / wl)
            out += g * np.sin(p @ k + rng.uniform(0, 6.283)) * np.cos(p @ np.roll(k, 1) * 0.7 + rng.uniform(0, 6.283))
    return out / (3 * sum(gains)) * 2.2


def new_mesh_object(name, verts, faces):
    me = bpy.data.meshes.new(name)
    me.from_pydata(np.asarray(verts, dtype=np.float64).tolist(), [], faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def recalc_normals(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    me.update()


def shade(me, sharp_deg=180.0):
    """Smooth shading with edges sharper than `sharp_deg` kept crisp."""
    bm = bmesh.new()
    bm.from_mesh(me)
    lim = math.radians(sharp_deg)
    for e in bm.edges:
        e.smooth = not (len(e.link_faces) == 2 and e.calc_face_angle(0.0) > lim)
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(me)
    bm.free()
    me.update()


def apply_modifiers(ob):
    dg = bpy.context.evaluated_depsgraph_get()
    new = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    old = ob.data
    ob.modifiers.clear()
    ob.data = new
    new.name = old.name
    bpy.data.meshes.remove(old)


def set_colors(me, rgb_srgb, name="Col"):
    """Per-vertex colour (given in sRGB) stored as a linear float colour attribute."""
    lin = srgb_to_linear(np.clip(rgb_srgb, 0, 1))
    rgba = np.concatenate([lin, np.ones((len(lin), 1))], 1).astype(np.float32)
    attr = me.color_attributes.get(name) or me.color_attributes.new(name, "FLOAT_COLOR", "POINT")
    attr.data.foreach_set("color", rgba.ravel())
    me.color_attributes.active_color = attr
    me.color_attributes.render_color_index = list(me.color_attributes).index(attr)


def get_float_attr(me, name):
    a = me.attributes.get(name)
    if a is None:
        return np.zeros(len(me.vertices))
    out = np.empty(len(me.vertices), dtype=np.float32)
    a.data.foreach_get("value", out)
    return out.astype(np.float64)


def vc_material(name, roughness, metallic=0.0, color=None, attr="Col"):
    mat = bpy.data.materials.new(name)
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if color is None:
        node = mat.node_tree.nodes.new("ShaderNodeVertexColor")
        node.layer_name = attr
        mat.node_tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = (*srgb_to_linear(color), 1.0)
    return mat


def bvh_of(verts, polys):
    return BVHTree.FromPolygons([Vector(p) for p in np.asarray(verts).tolist()], polys)


def mesh_bvh(me):
    return bvh_of(mesh_verts(me), [list(p.vertices) for p in me.polygons])


RAY_DIRS = [Vector((0, 0, 1)), Vector((0.3, 0.2, 0.93)).normalized(), Vector((1, 0.1, 0.2)).normalized()]


def inside(tree, p):
    votes = 0
    for dvec in RAY_DIRS:
        o = Vector(p)
        n = 0
        for _ in range(40):
            loc, _nor, _idx, _dist = tree.ray_cast(o, dvec)
            if loc is None:
                break
            n += 1
            o = loc + dvec * 1e-3
        votes += n % 2
    return votes >= 2


def rot_about(pivot, axis, deg):
    m = np.eye(4)
    r = F.rodrigues(unit(axis), math.radians(deg))
    m[:3, :3] = r
    m[:3, 3] = np.asarray(pivot) - r @ np.asarray(pivot)
    return m


def translate(v):
    m = np.eye(4)
    m[:3, 3] = v
    return m


def bone_frame(v):
    """Centre, distal axis, medial and dorsal unit vectors, axial extent of a long bone."""
    c = v.mean(0)
    a = np.linalg.svd(v - c, full_matrices=False)[2][0]
    if a[1] > 0:
        a = -a
    m = np.array([-1.0, 0, 0])
    m = unit(m - (m @ a) * a)
    d = np.cross(m, a)
    if d[2] < 0:
        d = -d
    t = (v - c) @ a
    return c, a, m, d, float(t.min()), float(t.max())


def tube(path, radius, segs=10, taper_start=0.0, taper_end=0.0):
    """Swept circle along a polyline (parallel-transport frames). Returns verts, faces."""
    path = np.asarray(path, dtype=np.float64)
    n = len(path)
    tang = np.gradient(path, axis=0)
    tang /= np.linalg.norm(tang, axis=1)[:, None]
    ref = np.array([0.0, 0, 1]) if abs(tang[0][2]) < 0.9 else np.array([1.0, 0, 0])
    nrm = unit(np.cross(tang[0], ref))
    seglen = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
    total = seglen[-1]
    rad = np.full(n, radius) if np.isscalar(radius) else np.asarray(radius, dtype=np.float64)
    if taper_start > 0:
        rad = rad * np.clip(seglen / taper_start, 0.04, 1)
    if taper_end > 0:
        rad = rad * np.clip((total - seglen) / taper_end, 0.04, 1)
    verts, faces = [], []
    ang = np.linspace(0, 2 * math.pi, segs, endpoint=False)
    for i in range(n):
        if i:
            nrm = unit(nrm - (nrm @ tang[i]) * tang[i])
        bi = np.cross(tang[i], nrm)
        verts.append(path[i] + rad[i] * (np.cos(ang)[:, None] * nrm + np.sin(ang)[:, None] * bi))
    verts = np.concatenate(verts)
    for i in range(n - 1):
        for j in range(segs):
            a, b = i * segs + j, i * segs + (j + 1) % segs
            faces.append((a, b, b + segs, a + segs))
    faces.append(tuple(range(segs - 1, -1, -1)))
    faces.append(tuple(range((n - 1) * segs, n * segs)))
    return verts, faces


def smooth_path(path, iters, fixed_ends=True):
    p = np.asarray(path, dtype=np.float64).copy()
    for _ in range(iters):
        q = p.copy()
        q[1:-1] = 0.25 * p[:-2] + 0.5 * p[1:-1] + 0.25 * p[2:]
        if not fixed_ends:
            q[0], q[-1] = p[0], p[-1]
        p = q
    return p


def resample(path, step):
    path = np.asarray(path, dtype=np.float64)
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
    t = np.linspace(0, s[-1], max(int(round(s[-1] / step)) + 1, 2))
    return np.stack([np.interp(t, s, path[:, c]) for c in range(3)], 1)


def join_geometry(chunks):
    verts, faces, off = [], [], 0
    for v, f in chunks:
        verts.append(np.asarray(v))
        faces += [tuple(i + off for i in face) for face in f]
        off += len(v)
    return np.concatenate(verts), faces


def register(ob, group, label, desc="", preop=None, postop_only=False):
    PARTS.append({"ob": ob, "group": group, "label": label, "desc": desc, "preop": preop, "postop_only": postop_only})
    return ob


# =============================================================================== stage: work
def stage_work(obj_path):
    """Decimated copy of the 1.9M-vertex sculpt (kept in cache/, the fit and the build both use it)."""
    reset_scene()
    bpy.ops.wm.obj_import(filepath=obj_path, use_split_groups=False, use_split_objects=False)
    ob = bpy.context.selected_objects[0]
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
    mod = ob.modifiers.new("decimate", "DECIMATE")
    mod.ratio = 0.05
    apply_modifiers(ob)
    os.makedirs(CACHE, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=WORK_BLEND)
    print(f"[work] {len(ob.data.vertices)} verts -> {WORK_BLEND}  (now run solve_fit.py)")


# =============================================================================== skin
def build_skin(params):
    with bpy.data.libraries.load(WORK_BLEND) as (src, dst):
        dst.objects = list(src.objects)
    ob = next(o for o in dst.objects if o is not None and o.type == "MESH")
    bpy.context.scene.collection.objects.link(ob)
    ob.matrix_world = Matrix.Identity(4)
    ob.name = ob.data.name = "skin"
    me = ob.data
    npz = np.load(os.path.join(FIT_DIR, "pushout.npz"))
    raw = npz["raw"].astype(np.float64)
    if len(raw) != len(me.vertices):
        raise SystemExit("skin cache and pushout.npz do not match: re-run scripts/foot_fracture/solve_fit.py")
    p = F.warp_skin(raw, params) + npz["push"].astype(np.float64)
    p = F.heel_back_profile(p)                               # smooth heel / Achilles line
    p[:, 2] = np.minimum(p[:, 2], params["cut_z"])          # flat top on the leg stump
    set_verts(me, p)
    while me.uv_layers:
        me.uv_layers.remove(me.uv_layers[0])
    for a in list(me.color_attributes):
        me.color_attributes.remove(a)
    me.materials.clear()
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)       # the mirror flipped the winding
    bm.verts.ensure_lookup_table()
    top = max(bm.faces, key=lambda f: f.calc_center_median().z)
    if top.normal.z < 0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    me.update()
    shade(me)
    return ob


def dist_to_path(v, path, chunk=20000):
    out = np.empty(len(v))
    for i in range(0, len(v), chunk):
        d = np.linalg.norm(v[i:i + chunk, None, :] - path[None, :, :], axis=2)
        out[i:i + chunk] = d.min(1)
    return out


def paint_skin(ob, params, incision_paths, pin_site):
    me = ob.data
    v, nr = mesh_verts(me), mesh_normals(me)
    cav = cavity(me)
    n1 = value_noise(v, 11)
    n2 = value_noise(v, 23, wavelengths=(9.0, 4.0, 2.0))
    base = np.array([0.640, 0.455, 0.345])
    dark = np.array([0.520, 0.350, 0.265])
    sole = np.array([0.860, 0.690, 0.600])
    red = np.array([0.700, 0.420, 0.360])
    col = np.tile(base, (len(v), 1))
    # dorsum is a little darker than the sides; sole and toe pads are paler and pinker
    col += (dark - base) * (0.55 * smooth01((nr[:, 2] - 0.2) / 0.7))[:, None]
    wp = smooth01((-nr[:, 2] + 0.15) / 0.7) * smooth01((20.0 - v[:, 2]) / 16.0)
    wp = np.maximum(wp, smooth01((9.0 - v[:, 2]) / 7.0) * 0.8)
    col += (sole - col) * wp[:, None]
    # heel, ball and toe tips slightly flushed; knuckle / joint creases darker
    flush = wp * (np.exp(-((v[:, 1] + 22) / 26.0) ** 2) + 0.7 * np.exp(-((v[:, 1] + 172) / 22.0) ** 2))
    col += (red - col) * (0.35 * np.clip(flush, 0, 1))[:, None]
    col *= (1.0 - 0.16 * np.clip(cav * 2.2, -0.4, 1.0))[:, None]
    col *= (1.0 + 0.045 * n1 + 0.025 * n2)[:, None]
    col[:, 0] *= 1.0 + 0.02 * n2
    # nails
    w = F.toe_weights(v[:, 0])
    nail_len = [13.0, 7.5, 7.0, 6.5, 5.5]
    nail = np.zeros(len(v))
    edges = [-60.0] + F.TOE_BOUNDS + [45.0]
    for i in range(5):
        tip = params["target_tips"][i]
        along = smooth01((v[:, 1] - tip - 0.8) / 1.5) * smooth01((tip + 1.5 + nail_len[i] - v[:, 1]) / 2.0)
        cx, hw = (edges[i] + edges[i + 1]) / 2, (edges[i + 1] - edges[i]) / 2
        if i == 0:
            cx, hw = -35.5, 9.0
        if i == 4:
            cx, hw = 28.5, 5.0
        across = smooth01((hw * 0.78 - np.abs(v[:, 0] - cx)) / 1.6)
        nail = np.maximum(nail, w[:, i] * along * across * smooth01((nr[:, 2] - 0.45) / 0.3))
    col += (np.array([0.840, 0.690, 0.640]) - col) * (0.5 * nail)[:, None]
    # cut face of the stump
    capw = smooth01((v[:, 2] - params["cut_z"] + 0.4) / 0.35) * smooth01((nr[:, 2] - 0.6) / 0.3)
    col += (np.array([0.300, 0.165, 0.150]) - col) * capw[:, None]

    # ---- before surgery: bruising and swelling tint over the medial forefoot
    pre = col.copy()
    bc = np.array([-20.0, -138.0, 50.0])
    r = np.linalg.norm((v - bc) * np.array([1.0, 0.62, 0.8]), axis=1)
    blot = smooth01((34.0 - r) / 26.0) * np.clip(0.75 + 0.5 * value_noise(v, 5, wavelengths=(22.0, 9.0, 4.0)), 0, 1)
    blot *= smooth01((v[:, 2] - 14.0) / 10.0)
    pre += (np.array([0.44, 0.27, 0.36]) - pre) * (0.5 * blot)[:, None]
    ring = smooth01((46.0 - r) / 12.0) * (1 - smooth01((30.0 - r) / 10.0)) * smooth01((v[:, 2] - 14.0) / 10.0)
    pre += (np.array([0.66, 0.56, 0.30]) - pre) * (0.22 * ring)[:, None]
    pre += (red - pre) * (0.25 * smooth01((60.0 - r) / 40.0) * (1 - capw))[:, None]

    # ---- after surgery: povidone-iodine stain, wound edges
    post = col.copy()
    allpts = np.concatenate(incision_paths)
    dmain = dist_to_path(v, allpts)
    stain = smooth01((34.0 - dmain) / 30.0) * np.clip(0.62 + 0.55 * value_noise(v, 9, wavelengths=(26.0, 11.0, 5.0)), 0, 1)
    stain *= 1 - capw
    post += (np.array([0.730, 0.480, 0.170]) - post) * (0.62 * stain)[:, None]
    post += (np.array([0.560, 0.330, 0.120]) - post) * (0.35 * stain * np.clip(cav * 2.5, 0, 1))[:, None]
    wound = smooth01((3.2 - dmain) / 2.6)
    post += (np.array([0.600, 0.250, 0.220]) - post) * (0.6 * wound)[:, None]
    dp = np.linalg.norm(v - pin_site, axis=1)
    post += (np.array([0.600, 0.260, 0.220]) - post) * (0.6 * smooth01((3.5 - dp) / 3.0))[:, None]
    post += (np.array([0.730, 0.480, 0.170]) - post) * (0.4 * smooth01((16.0 - dp) / 14.0) * (1 - stain))[:, None]

    set_colors(me, post, "Col")
    a = me.attributes.new("_preop_color", "FLOAT_VECTOR", "POINT")
    a.data.foreach_set("vector", srgb_to_linear(np.clip(pre, 0, 1)).astype(np.float32).ravel())
    me.materials.append(vc_material("skin", 0.55))


SKIN_PREOP_OFFSET = None      # (n, 3) mm, foot frame: swelling of the injured foot before surgery


def preop_swelling(skin):
    """Before surgery the forefoot was swollen and the shifted fragments tented the skin.
    Stored on the skin as `_preop_offset` (glTF axes, metres) so the viewer can blend it in."""
    global SKIN_PREOP_OFFSET
    me = skin.data
    v, ed = mesh_verts(me), mesh_edges(me)
    polys = [list(p.vertices) for p in me.polygons]
    nrm = mesh_normals(me)
    for _ in range(60):
        nrm = 0.5 * nrm + 0.5 * neighbour_avg(nrm, ed, len(v))
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1), 1e-9)[:, None]
    pts = []
    for part in PARTS:
        if part["preop"] is not None:
            b = mesh_verts(part["ob"].data)
            pts.append((np.c_[b, np.ones(len(b))] @ part["preop"].T)[:, :3])
    pts = np.concatenate(pts)[::2]
    centre = pts.mean(0)
    d = np.linalg.norm((v - centre) * np.array([1.0, 0.7, 1.0]), axis=1)
    push = 3.0 * np.exp(-(d / 34.0) ** 2) * smooth01((v[:, 2] - 8.0) / 14.0)      # general soft-tissue swelling
    for rnd in range(5):
        tree = bvh_of(v + nrm * push[:, None], polys)
        need = np.zeros(len(v))
        lacking = 0
        for p in pts:
            loc, _n, idx, dist = tree.find_nearest(Vector(p))
            if loc is None or dist > 14.0:
                continue
            depth = dist if inside(tree, p) else -dist
            lack = 2.6 - depth
            if lack > 0:
                lacking += 1
                for vi in polys[idx]:
                    need[vi] = max(need[vi], min(lack, 7.0))
        sm = need.copy()
        for _ in range(9):                      # wide, soft swelling rather than a lump over each fragment
            sm = np.maximum(sm, neighbour_avg(sm, ed, len(v)))
        for _ in range(110):
            sm = 0.3 * sm + 0.7 * neighbour_avg(sm, ed, len(v))
        push = np.minimum(push + 1.7 * sm, 12.0)
        print(f"[swelling] round {rnd}: fragment points lacking cover {lacking}, max push {push.max():.1f} mm")
    off = nrm * push[:, None]
    for _ in range(20):
        off = 0.5 * off + 0.5 * neighbour_avg(off, ed, len(v))
    off[v[:, 2] > NOTES["cut_z"] - 1.0] = 0
    SKIN_PREOP_OFFSET = off
    a = me.attributes.new("_preop_offset", "FLOAT_VECTOR", "POINT")
    a.data.foreach_set("vector", ((off @ AXIS.T) * MM).astype(np.float32).ravel())


# =============================================================================== anatomy import
def import_anatomy(params):
    raw, obs, kinds = {}, {}, {}
    for fid, kind, name in F.read_manifest(REF):
        bpy.ops.wm.stl_import(filepath=os.path.join(REF, f"FMA{fid}.stl"))
        ob = bpy.context.selected_objects[0]
        ob.name = ob.data.name = name
        raw[name] = mesh_verts(ob.data)
        obs[name], kinds[name] = ob, kind
    final = AN.place_anatomy(raw, params)
    for name, ob in obs.items():
        set_verts(ob.data, final[name])
        recalc_normals(ob.data)
    return obs, kinds


def cut_mesh(me, co, no, keep_neg=True, jag=None, poke=True):
    """Bisect in place, keep one side, cap the opening. Cut vertices get the float attribute `frac` = 1."""
    bm = bmesh.new()
    bm.from_mesh(me)
    lay = bm.verts.layers.float.get("frac") or bm.verts.layers.float.new("frac")
    no_v = Vector(unit(no).tolist())
    res = bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-6, plane_co=Vector(np.asarray(co).tolist()),
                                 plane_no=no_v, clear_outer=keep_neg, clear_inner=not keep_neg)
    if not bm.faces:
        bm.free()
        return False
    edges = [g for g in res["geom_cut"] if isinstance(g, bmesh.types.BMEdge)]
    cut_verts = {vv for e in edges for vv in e.verts}
    if edges:
        fill = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=edges)
        faces = [g for g in fill["geom"] if isinstance(g, bmesh.types.BMFace)]
        if poke and faces:
            pk = bmesh.ops.poke(bm, faces=faces)
            cut_verts |= set(pk["verts"])
    for vv in cut_verts:
        vv[lay] = 1.0
        if jag is not None:
            vv.co += no_v * jag(vv.co)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    me.update()
    return True


def make_jag(seed, amp):
    """Position-based roughness so the two sides of a fracture mate exactly."""
    rng = np.random.default_rng(seed)
    ks = rng.normal(size=(5, 3))
    ks = ks / np.linalg.norm(ks, axis=1)[:, None] * (2 * math.pi / np.array([6.0, 3.4, 2.1, 1.4, 0.9]))[:, None]
    ph = rng.uniform(0, 6.283, 5)
    am = np.array([1.0, 0.8, 0.6, 0.45, 0.3])

    def jag(co):
        return float(amp * np.sum(am * np.sin(ks @ np.array(co) + ph)) / 1.6)
    return jag


def split(me, co, no, jag):
    a, b = me.copy(), me.copy()
    return (a if cut_mesh(a, co, no, True, jag) else None), (b if cut_mesh(b, co, no, False, jag) else None)


def merge_meshes(meshes, name):
    bm = bmesh.new()
    for m in meshes:
        bm.from_mesh(m)
    out = bpy.data.meshes.new(name)
    bm.to_mesh(out)
    bm.free()
    out.update()
    return out


def object_from_mesh(me, name):
    me.name = name
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def paint_bone(me, seed):
    v = mesh_verts(me)
    cav = cavity(me)
    frac = get_float_attr(me, "frac")
    col = np.tile(np.array([0.885, 0.835, 0.715]), (len(v), 1))
    col += (np.array([0.700, 0.590, 0.440]) - col) * np.clip(cav * 1.6, 0, 0.75)[:, None]
    col *= (1.0 + 0.05 * value_noise(v, seed, wavelengths=(18.0, 7.0, 2.5)))[:, None]
    marrow = np.array([0.560, 0.200, 0.150]) * (1.0 + 0.25 * value_noise(v, seed + 1, wavelengths=(3.0, 1.6, 0.9)))[:, None]
    col += (marrow - col) * np.clip(frac, 0, 1)[:, None]
    set_colors(me, col)


LONG_TENDONS = ("tibialis_anterior", "extensor_hallucis_longus", "extensor_digitorum_longus", "fibularis_tertius",
                "fibularis_longus", "fibularis_brevis", "flexor_hallucis_longus", "flexor_digitorum_longus",
                "tibialis_posterior", "soleus")
ALL_TENDON = ("calcaneal_tendon", "long_plantar_ligament")


def paint_muscle(me, name, seed):
    v, nr = mesh_verts(me), mesh_normals(me)
    frac = get_float_attr(me, "frac")
    if name in ALL_TENDON:
        tw = np.ones(len(v))
    else:
        tree = mesh_bvh(me)
        thick = np.full(len(v), 30.0)
        for i in range(len(v)):
            o = Vector(v[i] - nr[i] * 0.05)
            loc, _n, _i, dist = tree.ray_cast(o, Vector(-nr[i]))
            if loc is not None:
                thick[i] = dist
        ed = mesh_edges(me)
        for _ in range(4):
            thick = 0.5 * thick + 0.5 * neighbour_avg(thick, ed, len(v))
        lo, hi = (3.2, 6.5) if name in LONG_TENDONS else (0.9, 2.2)
        tw = 1.0 - smooth01((thick - lo) / (hi - lo))
        if name not in LONG_TENDONS:                   # intrinsic muscles: tendinous only toward the toes
            tw *= smooth01((-150.0 - v[:, 1]) / 25.0)
    n1 = value_noise(v, seed, wavelengths=(14.0, 5.0, 1.8))
    belly = np.array([0.570, 0.150, 0.120])[None, :] * (1.0 + 0.16 * n1)[:, None]
    tendon = np.array([0.870, 0.830, 0.740])[None, :] * (1.0 + 0.05 * n1)[:, None]
    col = belly + (tendon - belly) * tw[:, None]
    col += (np.array([0.36, 0.08, 0.07]) - col) * np.clip(frac, 0, 1)[:, None]
    set_colors(me, col)


def tuck_under_skin(me, skin_tree, cover=1.1):
    """Soft tissue that pokes through (or sits right at) the skin is pulled just underneath it."""
    v = mesh_verts(me)
    moved = 0
    disp = np.zeros_like(v)
    for i in range(len(v)):
        loc, nor, _idx, dist = skin_tree.find_nearest(Vector(v[i]))
        if loc is None:
            continue
        if dist < cover or (dist < 14.0 and not inside(skin_tree, v[i])):
            disp[i] = np.array(loc - nor * cover) - v[i]
            moved += 1
    if moved:
        ed = mesh_edges(me)
        sm = disp.copy()
        for _ in range(2):
            sm = 0.5 * sm + 0.5 * neighbour_avg(sm, ed, len(v))
        keep = np.linalg.norm(disp, axis=1) > 0
        sm[keep] = disp[keep]                         # violators land exactly; neighbours follow softly
        set_verts(me, v + sm)
    return moved


LABELS = {
    "tibia": "Tibia (shin bone)", "fibula": "Fibula", "talus": "Talus", "calcaneus": "Calcaneus (heel bone)",
    "navicular": "Navicular", "medial_cuneiform": "Medial cuneiform", "intermediate_cuneiform": "Intermediate cuneiform",
    "lateral_cuneiform": "Lateral cuneiform", "cuboid": "Cuboid", "sesamoids": "Sesamoid bones",
    "calcaneal_tendon": "Achilles tendon",
}
ORD = {"1": "1st", "2": "2nd", "3": "3rd", "4": "4th", "5": "5th"}


def label_of(name):
    if name in LABELS:
        return LABELS[name]
    parts = name.split("_")
    if parts[-1] in ORD and parts[0] in ("metatarsal", "proximal", "middle", "distal"):
        return f"{ORD[parts[-1]]} {' '.join(parts[:-1])}".replace("phalanx", "phalanx (toe bone)")
    return name.replace("_", " ").capitalize()


# =============================================================================== fractures
def build_fractures(obs):
    """Cut metatarsals 1-3. Returns frames used later for the implants."""
    info = {}
    for n in ("metatarsal_1", "metatarsal_2", "metatarsal_3", "medial_cuneiform"):
        ob = obs[n]
        ob.modifiers.new("subsurf", "SUBSURF").levels = 1
        apply_modifiers(ob)
    whole = {n: obs[n].data.copy() for n in ("metatarsal_1", "metatarsal_2", "medial_cuneiform")}

    # ---- 1st metatarsal: long oblique fracture of the proximal shaft with a lateral spike and a chip
    ob = obs.pop("metatarsal_1")
    c, a, m, d, t0, t1 = bone_frame(mesh_verts(ob.data))
    info["mt1"] = (c, a, m, d, t0, t1)
    p1 = c + a * (t0 + 0.345 * (t1 - t0))
    n1 = unit(a * math.cos(math.radians(52)) + m * math.sin(math.radians(52)) + d * 0.12)
    prox, dist = split(ob.data, p1, n1, make_jag(1, 0.55))
    p2 = c + a * (t0 + 0.30 * (t1 - t0)) - m * 1.6 + d * 0.5
    n2 = unit(-m * 0.86 + a * 0.42 + d * 0.28)
    base, lat = split(prox, p2, n2, make_jag(2, 0.45))
    p3 = c + a * (t0 + 0.17 * (t1 - t0))
    lat_prox, spike = split(lat, p3, unit(a + m * 0.25), make_jag(3, 0.35))
    p4 = c + a * (t0 + 0.37 * (t1 - t0))
    spike, chip = split(spike, p4, unit(a - d * 0.5), make_jag(4, 0.3))
    base = merge_meshes([x for x in (base, lat_prox) if x is not None], "mt1_base")
    bpy.data.objects.remove(ob)
    head_c = c + a * (t1 - 9.0)
    lever = float(np.linalg.norm(p1 - head_c))
    ang = math.degrees(math.atan2(9.5, lever))
    r = rot_about(head_c, d, ang)
    if ((r @ np.append(p1, 1))[:3] - p1) @ m < 0:
        r = rot_about(head_c, d, -ang)
    pre_head = translate(-a * 1.8 + d * 0.8) @ r
    o = register(object_from_mesh(base, "mt1_base"), "bone", "1st metatarsal - base fragment",
                 "Proximal piece, still attached to the medial cuneiform at the tarsometatarsal joint.")
    o = register(object_from_mesh(dist, "mt1_head_shaft"), "bone", "1st metatarsal - head and shaft fragment",
                 "Main fragment. Before surgery its broken end had shifted about 9-10 mm toward the inside of the foot "
                 "with slight shortening; the plate holds it back in line.", preop=pre_head)
    if spike is not None:
        sc = mesh_verts(spike).mean(0)
        pre = translate(-m * 2.6 + d * 1.6 - a * 0.8) @ rot_about(sc, a, 14)
        register(object_from_mesh(spike, "mt1_spike"), "bone", "1st metatarsal - lateral spike fragment",
                 "Wedge (butterfly) fragment from the outer side of the base.", preop=pre)
    if chip is not None:
        cc = mesh_verts(chip).mean(0)
        pre = translate(-m * 3.6 - d * 2.2 + a * 2.0) @ rot_about(cc, unit(a + d), 38)
        register(object_from_mesh(chip, "mt1_chip"), "bone", "1st metatarsal - small chip", "Small loose chip.", preop=pre)
    NOTES["mt1"] = p1 + m * 6 + d * 3
    del o

    # ---- 2nd metatarsal: displaced neck fracture
    ob = obs.pop("metatarsal_2")
    c, a, m, d, t0, t1 = bone_frame(mesh_verts(ob.data))
    info["mt2"] = (c, a, m, d, t0, t1)
    pn = c + a * (t1 - 15.5)
    nn = unit(a + m * 0.28 - d * 0.18)
    shaft, head = split(ob.data, pn, nn, make_jag(5, 0.4))
    bpy.data.objects.remove(ob)
    tilt = rot_about(pn, m, 22)
    tip = c + a * t1
    if ((tilt @ np.append(tip, 1))[:3] - tip) @ d > 0:
        tilt = rot_about(pn, m, -22)
    pre = translate(m * 4.0 - d * 3.0 - a * 1.0) @ tilt
    register(object_from_mesh(shaft, "mt2_shaft"), "bone", "2nd metatarsal - shaft",
             "Shaft of the 2nd metatarsal. A K-wire runs down its canal.")
    register(object_from_mesh(head, "mt2_head"), "bone", "2nd metatarsal - head fragment",
             "Broken at the neck, just behind the joint of the 2nd toe. Before surgery the head had slipped about 4 mm "
             "inward and 3 mm toward the sole and was tilted; the K-wire holds it on the shaft.", preop=pre)
    NOTES["mt2"] = pn + d * 6
    info["mt2_neck"] = pn

    # ---- 3rd metatarsal: undisplaced hairline crack at the neck
    ob = obs.pop("metatarsal_3")
    c, a, m, d, t0, t1 = bone_frame(mesh_verts(ob.data))
    ph = c + a * (t1 - 15.0)
    nh = unit(a - m * 0.35 + d * 0.15)
    s3, h3 = split(ob.data, ph, nh, make_jag(6, 0.3))
    bpy.data.objects.remove(ob)
    register(object_from_mesh(merge_meshes([s3, h3], "mt3"), "metatarsal_3"), "bone", "3rd metatarsal (hairline fracture)",
             "Hairline crack at the neck. Not displaced, so it needed no metal: it heals on its own while protected.")
    NOTES["mt3"] = ph + d * 6
    info["whole"] = whole
    return info


# =============================================================================== implants
def surface_hit(tree, axis_pt, out_dir, reach=45.0):
    o = Vector((axis_pt + out_dir * reach).tolist())
    loc, nor, _idx, _dist = tree.ray_cast(o, Vector((-out_dir).tolist()))
    return None if loc is None else np.array(loc)


def build_plate(info, bones_tree):
    c, a, m, d, t0, t1 = info["mt1"]
    cun = mesh_verts(info["whole"]["medial_cuneiform"]).mean(0)
    b1 = c + a * (t0 + 3.5)
    dist_pt = c + a * (t0 + 0.80 * (t1 - t0))
    start = cun + unit(cun - b1) * 5.0
    axis = resample(np.array([start, b1, dist_pt]), 0.5)
    out = unit(m * math.cos(math.radians(28)) + d * math.sin(math.radians(28)))
    hits = []
    for p in axis:
        h = surface_hit(bones_tree, p, out)
        hits.append(np.nan if h is None else float((h - p) @ out))
    hits = np.array(hits)
    idx = np.arange(len(hits))
    ok = ~np.isnan(hits)
    hits = np.interp(idx, idx[ok], hits[ok])
    k = np.ones(31) / 31.0
    sm = hits.copy()
    for _ in range(3):
        sm = np.convolve(np.pad(sm, 15, mode="edge"), k, mode="valid")
    sm += float(np.max(hits - sm)) + 0.25                 # rigid plate: rest on the high spots
    centre = smooth_path(axis + out[None, :] * sm[:, None], 12)
    centre = resample(centre, 0.4)
    tang = np.gradient(centre, axis=0)
    tang /= np.linalg.norm(tang, axis=1)[:, None]
    nrm = out[None, :] - (tang @ out)[:, None] * tang
    nrm /= np.linalg.norm(nrm, axis=1)[:, None]
    bi = np.cross(tang, nrm)
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(centre, axis=0), axis=1))])
    length = s[-1]
    half_w, thick, end_r = 3.7, 1.5, 3.7
    # rounded-rectangle section (u across, w through the thickness; w=0 is the bone side)
    sec = []
    cr = 0.45
    for cx, cy, a0 in ((half_w - cr, cr, -90), (half_w - cr, thick - cr, 0), (-half_w + cr, thick - cr, 90), (-half_w + cr, cr, 180)):
        for q in range(4):
            ang = math.radians(a0 + q * 30)
            sec.append((cx + cr * math.cos(ang), cy + cr * math.sin(ang)))
    sec = np.array(sec)
    pitch = (length - 2 * end_r) / 9.0
    hole_s = end_r + pitch * np.arange(10)
    verts, faces = [], []
    for i in range(len(centre)):
        e = min(s[i], length - s[i])
        wscale = math.sqrt(max(1 - ((end_r - e) / end_r) ** 2, 0.0)) if e < end_r else 1.0
        # slight waist between the holes, like a reconstruction plate
        near = np.min(np.abs(hole_s - s[i]))
        wscale *= 1.0 - 0.13 * smooth01((near - pitch * 0.22) / (pitch * 0.28))
        verts.append(centre[i] + (sec[:, 0] * max(wscale, 0.03))[:, None] * bi[i] + sec[:, 1][:, None] * nrm[i])
    verts = np.concatenate(verts)
    ns = len(sec)
    for i in range(len(centre) - 1):
        for j in range(ns):
            p, q = i * ns + j, i * ns + (j + 1) % ns
            faces.append((p, q, q + ns, p + ns))
    faces.append(tuple(range(ns - 1, -1, -1)))
    faces.append(tuple(range((len(centre) - 1) * ns, len(centre) * ns)))
    plate = new_mesh_object("plate", verts, faces)
    recalc_normals(plate.data)
    # screw holes
    bm = bmesh.new()
    holes = []
    for hs in hole_s:
        i = int(np.argmin(np.abs(s - hs)))
        hc, hn, ht = centre[i] + nrm[i] * thick / 2, nrm[i], tang[i]
        holes.append((hc, hn, ht))
        z = Vector(hn.tolist())
        x = Vector(ht.tolist())
        y = z.cross(x)
        mat = Matrix(((x.x, y.x, z.x, hc[0]), (x.y, y.y, z.y, hc[1]), (x.z, y.z, z.z, hc[2]), (0, 0, 0, 1)))
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=24, radius1=1.75, radius2=1.75, depth=5.0, matrix=mat)
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=24, radius1=1.75, radius2=2.6, depth=0.9,
                              matrix=mat @ Matrix.Translation((0, 0, thick / 2 - 0.25)))
    cm = bpy.data.meshes.new("plate_cutter")
    bm.to_mesh(cm)
    bm.free()
    cutter = bpy.data.objects.new("plate_cutter", cm)
    bpy.context.scene.collection.objects.link(cutter)
    mod = plate.modifiers.new("holes", "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.object = cutter
    mod.solver = "EXACT"
    apply_modifiers(plate)
    bpy.data.objects.remove(cutter)
    shade(plate.data, 32)
    plate.data.materials.append(vc_material("titanium", 0.34, 1.0, color=(0.74, 0.75, 0.78)))
    register(plate, "hardware", "Bridge plate (10-hole, titanium)",
             "Locking plate along the inner side of the 1st ray, from the medial cuneiform to the far shaft of the "
             "1st metatarsal. It bridges the shattered zone: screws at both ends, the four middle holes left empty.",
             postop_only=True)
    NOTES["plate"] = centre[len(centre) // 2] + out * 4
    return holes, thick


def screw_geometry(length, core=1.0, outer=1.4, pitch=1.0, head_r=2.45, head_h=1.25, segs=18):
    """Local frame: shaft runs along -Z from z=0, head sits above z=0."""
    verts, faces, mats = [], [], []
    ang = np.linspace(0, 2 * math.pi, segs, endpoint=False)

    def ring(r, z):
        verts.append(np.stack([r * np.cos(ang), r * np.sin(ang), np.full(segs, z)], 1))
        return len(verts) - 1

    def bridge(i, j, mat=0):
        for q in range(segs):
            p0, p1 = i * segs + q, i * segs + (q + 1) % segs
            faces.append((p0, p1, j * segs + (p1 - i * segs), j * segs + q))
            mats.append(mat)

    # head: recess floor -> recess wall -> top -> rounded rim -> underside
    r0 = ring(0.02, head_h - 0.75)
    r1 = ring(0.95, head_h - 0.75)
    r2 = ring(1.0, head_h)
    r3 = ring(head_r - 0.45, head_h)
    r4 = ring(head_r, head_h - 0.4)
    r5 = ring(head_r, 0.35)
    r6 = ring(core + 0.25, -0.25)
    bridge(r1, r0, 1)
    bridge(r2, r1, 1)
    bridge(r3, r2)
    bridge(r4, r3)
    bridge(r5, r4)
    bridge(r6, r5)
    prev = r6
    # threaded shaft: each ring is a helix-modulated circle
    zs = np.arange(-0.35, -length + 1.6, -0.1)
    for z in zs:
        ph = ((-z / pitch) + ang / (2 * math.pi)) % 1.0
        tri = np.clip(1 - np.abs(2 * ph - 1) * 1.9, 0, 1)
        fade = min((-0.35 - z) / 1.2, 1.0)
        r = core + (outer - core) * tri * fade
        verts.append(np.stack([r * np.cos(ang), r * np.sin(ang), np.full(segs, z)], 1))
        cur = len(verts) - 1
        bridge(cur, prev)
        prev = cur
    for z, r in ((-length + 1.0, core * 0.85), (-length + 0.2, core * 0.45), (-length, 0.03)):
        cur = ring(r, z)
        bridge(cur, prev)
        prev = cur
    return np.concatenate(verts), faces, mats


def build_screws(holes, thick, bones_tree, info):
    c, a, m, d, t0, t1 = info["mt1"]
    used = [0, 1, 2, 7, 8, 9]
    chunks, matidx, tips = [], [], []
    for n, hi in enumerate(used):
        hc, hn, ht = holes[hi]
        direction = -hn
        if hi == 2:                                      # one screw angled across the fracture zone
            direction = unit(-hn * math.cos(math.radians(24)) + ht * math.sin(math.radians(24)))
        # bicortical: find the far cortex
        o = Vector((hc + direction * 0.5).tolist())
        far = 0.0
        dv = Vector(direction.tolist())
        travelled = 0.5
        for _ in range(12):
            loc, _n, _i, dist = bones_tree.ray_cast(o, dv)
            if loc is None or travelled + dist > 30.0:
                break
            travelled += dist
            far = travelled
            o = loc + dv * 1e-3
        length = float(np.clip(2.0 * math.ceil((far + 1.2) / 2.0), 12.0, 24.0))
        v, f, mi = screw_geometry(length)
        z = -direction
        x = unit(np.cross(z, [0.3, 0.5, 0.8]))
        y = np.cross(z, x)
        rot = np.stack([x, y, z], 1)
        origin = hc + hn * (thick / 2 - 0.55) if hi != 2 else hc + hn * (thick / 2 - 0.35)
        chunks.append((v @ rot.T + origin, f))
        matidx += mi
        tips.append((hi, length))
    v, f = join_geometry(chunks)
    ob = new_mesh_object("screws", v, f)
    ob.data.materials.append(bpy.data.materials["titanium"])
    ob.data.materials.append(vc_material("screw_recess", 0.5, 1.0, color=(0.12, 0.12, 0.13)))
    ob.data.polygons.foreach_set("material_index", matidx)
    recalc_normals(ob.data)
    shade(ob.data, 50)
    desc = ("Six bicortical locking screws: three near the joint end (one angled across the break) and three in "
            "the far shaft. Lengths here: " + ", ".join(f"{int(L)} mm" for _h, L in tips) + " (illustrative).")
    register(ob, "hardware", "Plate screws (6)", desc, postop_only=True)
    print("[screws]", tips)


def build_kwire(info, skin_tree):
    c, a, m, d, t0, t1 = info["mt2"]
    tip = c + a * (t1 - 3.0)
    k1 = c + a * (t0 + 0.55 * (t1 - t0))
    k2 = c + a * (t0 + 0.26 * (t1 - t0)) + d * 0.6
    kb = c + a * (t0 + 0.10 * (t1 - t0)) + d * 3.0
    u = unit(-a * math.cos(math.radians(38)) + d * math.sin(math.radians(38)))
    loc, _n, _i, _dist = skin_tree.ray_cast(Vector(kb.tolist()), Vector(u.tolist()))
    exit_pt = np.array(loc) if loc is not None else kb + u * 12
    out_pt = exit_pt + u * 7.5
    inner = smooth_path(resample(np.array([tip, k1, k2, kb, exit_pt, out_pt]), 0.3), 260)
    lateral = unit(np.cross(u, np.cross([0, 0, 1.0], u)) * 0 + np.cross(u, [0, -1.0, 0]))
    if lateral[0] < 0:
        lateral = -lateral
    hook = out_pt + lateral * 7.0 - u * 2.5
    full = np.concatenate([inner, resample(np.array([out_pt, out_pt + lateral * 4.5 + u * 0.8, hook]), 0.3)[1:]])
    n_in = len(inner)
    full[n_in - 12:] = smooth_path(full[n_in - 12:], 14)
    full = smooth_path(full, 3)
    v, f = tube(resample(full, 0.35), 0.8, segs=12, taper_start=2.2)
    ob = new_mesh_object("k_wire", v, f)
    recalc_normals(ob.data)
    shade(ob.data, 60)
    ob.data.materials.append(vc_material("steel", 0.22, 1.0, color=(0.80, 0.81, 0.83)))
    register(ob, "hardware", "K-wire (1.6 mm, 2nd metatarsal)",
             "Smooth stainless-steel pin running down the canal of the 2nd metatarsal into its head, like a skewer, "
             "to hold the neck fracture. Its bent end is left outside the skin on top of the midfoot so it can be "
             "pulled out in clinic once the bone has knit (typically at 4-6 weeks).", postop_only=True)
    NOTES["kwire"] = out_pt
    return exit_pt, u


def skin_project(skin_tree, p):
    loc, nor, _idx, _dist = skin_tree.find_nearest(Vector(np.asarray(p).tolist()))
    return np.array(loc), np.array(nor)


def stitch_geometry(p, tangent, normal, rng, half=2.7):
    side = unit(np.cross(normal, tangent))
    a, b = p - side * half, p + side * half
    t = np.linspace(0, 1, 9)[:, None]
    arc = (1 - t) ** 2 * (a - normal * 0.5) + 2 * (1 - t) * t * (p + normal * 1.05) + t ** 2 * (b - normal * 0.5)
    chunks = [tube(arc, 0.21, segs=6)]
    kp = p + side * (half * 0.55) * rng.choice([-1, 1]) + normal * 0.55
    ico = bmesh.new()
    bmesh.ops.create_icosphere(ico, subdivisions=1, radius=0.5)
    kv = np.array([vv.co[:] for vv in ico.verts]) * np.array([1.0, 1.0, 0.75])
    kf = [tuple(vv.index for vv in fc.verts) for fc in ico.faces]
    ico.free()
    basis = np.stack([side, tangent, normal], 1)
    chunks.append((kv @ basis.T + kp, kf))
    for sgn in (-1, 1):
        dirn = unit(side * rng.uniform(-0.5, 0.5) + tangent * sgn * rng.uniform(0.5, 1.0) + normal * rng.uniform(0.25, 0.8))
        ln = rng.uniform(2.6, 4.2)
        tt = np.linspace(0, 1, 6)[:, None]
        tail = kp + dirn * ln * tt - normal * (0.5 * ln * 0.25) * tt ** 2
        chunks.append(tube(tail, 0.17, segs=5))
    return chunks


def incision_from_axis(skin_tree, axis_pts, out_dir, wobble_seed):
    pts = []
    for p in axis_pts:
        h = surface_hit(skin_tree, p, out_dir, reach=70.0)
        if h is not None:
            pts.append(h)
    pts = smooth_path(np.array(pts), 10)
    rng = np.random.default_rng(wobble_seed)
    s = np.linspace(0, 1, len(pts))
    side = unit(np.cross(out_dir, pts[-1] - pts[0]))
    pts = pts + side[None, :] * (0.9 * np.sin(s * 7.0 + rng.uniform(0, 6)) + 0.5 * np.sin(s * 17.0 + rng.uniform(0, 6)))[:, None]
    return np.array([skin_project(skin_tree, q)[0] for q in pts])


def build_wounds(info, skin_tree, pin_exit, pin_dir):
    c, a, m, d, t0, t1 = info["mt1"]
    cun = mesh_verts(info["whole"]["medial_cuneiform"]).mean(0)
    b1 = c + a * (t0 + 3.5)
    axis = resample(np.array([cun + unit(cun - b1) * 26.0, b1, c + a * (t1 - 2.0)]), 1.0)
    out = unit(m * math.cos(math.radians(52)) + d * math.sin(math.radians(52)))
    main = incision_from_axis(skin_tree, axis, out, 3)
    c2, a2, m2, d2, _t0, t12 = info["mt2"]
    neck = info["mt2_neck"]
    small = incision_from_axis(skin_tree, resample(np.array([neck - a2 * 8.5, neck + a2 * 5.5]), 1.0), unit(d2 - m2 * 0.25), 4)
    rng = np.random.default_rng(7)
    paths = {"main": resample(main, 0.6), "small": resample(small, 0.6)}
    length = {k: float(np.linalg.norm(np.diff(v, axis=0), axis=1).sum()) for k, v in paths.items()}
    print(f"[wounds] main incision {length['main']:.0f} mm, small incision {length['small']:.0f} mm")
    stitches, ribbons = [], []
    for key, count in (("main", 14), ("small", 2)):
        path = paths[key]
        nrm = np.array([skin_project(skin_tree, q)[1] for q in path])
        tang = np.gradient(path, axis=0)
        tang /= np.linalg.norm(tang, axis=1)[:, None]
        side = np.cross(nrm, tang)
        side /= np.linalg.norm(side, axis=1)[:, None]
        # the wound itself: a thin dark line lying on the skin
        n = len(path)
        hw = 0.42 * np.clip(np.minimum(np.arange(n), n - 1 - np.arange(n)) / 6.0, 0.08, 1.0)
        left = path - side * hw[:, None] + nrm * 0.14
        right = path + side * hw[:, None] + nrm * 0.14
        ridge = path + nrm * 0.24
        rv = np.concatenate([left, ridge, right])
        rf = [(i, i + 1, n + i + 1, n + i) for i in range(n - 1)] + [(n + i, n + i + 1, 2 * n + i + 1, 2 * n + i) for i in range(n - 1)]
        ribbons.append((rv, rf))
        for q in range(count):
            f = (q + 0.5 + rng.uniform(-0.12, 0.12)) / count
            i = int(np.clip(round(f * (n - 1)), 1, n - 2))
            stitches += stitch_geometry(path[i] + nrm[i] * 0.1, tang[i], nrm[i], rng, half=2.7 if key == "main" else 2.4)
    # one stitch snugging the skin at the pin site
    pp, pn = skin_project(skin_tree, pin_exit + np.array([0.0, -1.0, 0.0]) * 2.6)
    stitches += stitch_geometry(pp + pn * 0.1, unit(np.cross(pn, [0, 1.0, 0])), pn, rng, half=2.3)
    v, f = join_geometry(stitches)
    ob = new_mesh_object("sutures", v, f)
    recalc_normals(ob.data)
    shade(ob.data, 60)
    ob.data.materials.append(vc_material("suture_nylon", 0.38, 0.0, color=(0.035, 0.035, 0.045)))
    register(ob, "suture", "Skin stitches (black nylon)",
             f"About 14 interrupted stitches closing the {length['main'] / 10:.0f} cm incision over the 1st ray, two on "
             "the short incision over the 2nd metatarsal neck and one at the pin site. Usually removed around two weeks.",
             postop_only=True)
    v, f = join_geometry(ribbons)
    ob = new_mesh_object("incisions", v, f)
    recalc_normals(ob.data)
    shade(ob.data)
    ob.data.materials.append(vc_material("incision", 0.6, 0.0, color=(0.30, 0.07, 0.07)))
    register(ob, "suture", "Surgical incisions",
             "Long dorsomedial incision used to reach the 1st metatarsal and seat the plate, plus a short one over "
             "the 2nd metatarsal neck.", postop_only=True)
    NOTES["incision"] = paths["main"][len(paths["main"]) // 2]
    return [paths["main"], paths["small"]]


# =============================================================================== build
def stage_build():
    if not os.path.exists(WORK_BLEND):
        raise SystemExit(f"missing {WORK_BLEND}: run this script with `-- work <sculpt.obj>` first")
    with open(os.path.join(FIT_DIR, "fit_params.json")) as fh:
        params = json.load(fh)
    reset_scene()
    cut_z = params["cut_z"]

    skin = build_skin(params)
    skin_tree = mesh_bvh(skin.data)
    print("[build] skin", len(skin.data.vertices), "verts")

    obs, kinds = import_anatomy(params)
    cut_co, cut_no = np.array([0, 0, cut_z - 0.6]), np.array([0, 0, 1.0])
    for name in list(obs):
        ob = obs[name]
        if mesh_verts(ob.data)[:, 2].max() > cut_z - 0.6:
            if not cut_mesh(ob.data, cut_co, cut_no, keep_neg=True, poke=False):
                bpy.data.objects.remove(obs.pop(name))
                print("[build] dropped (above the cut):", name)

    # ---- bones
    info = build_fractures(obs)
    whole = info["whole"]
    tv, tp = [], []
    off = 0
    for n in ("metatarsal_1", "medial_cuneiform"):
        v = mesh_verts(whole[n])
        tv.append(v)
        tp += [[i + off for i in p.vertices] for p in whole[n].polygons]
        off += len(v)
    bones_tree = bvh_of(np.concatenate(tv), tp)
    bone_mat = vc_material("bone", 0.62)
    for name in [n for n in obs if kinds[n] == "bone"]:
        register(obs[name], "bone", label_of(name))
    for seed, part in enumerate(p for p in PARTS if p["group"] == "bone"):
        me = part["ob"].data
        shade(me, 62)
        paint_bone(me, 100 + seed)
        me.materials.clear()
        me.materials.append(bone_mat)

    # ---- implants
    holes, thick = build_plate(info, bones_tree)
    build_screws(holes, thick, bones_tree, info)
    pin_exit, pin_dir = build_kwire(info, skin_tree)
    incisions = build_wounds(info, skin_tree, pin_exit, pin_dir)

    # ---- soft tissue
    musc_mat = vc_material("muscle", 0.45)
    total = 0
    for seed, name in enumerate(n for n in obs if kinds[n] == "muscle"):
        ob = obs[name]
        mod = ob.modifiers.new("decimate", "DECIMATE")
        mod.ratio = 0.32
        apply_modifiers(ob)
        moved = tuck_under_skin(ob.data, skin_tree)
        recalc_normals(ob.data)
        shade(ob.data)
        paint_muscle(ob.data, name, 300 + seed)
        ob.data.materials.clear()
        ob.data.materials.append(musc_mat)
        total += len(ob.data.polygons)
        register(ob, "muscle", label_of(name))
        if moved:
            print(f"[build] {name}: tucked {moved} verts under the skin")
    print("[build] soft tissue faces:", total)

    paint_skin(skin, params, incisions, pin_exit)
    register(skin, "skin", "Skin", "Skin surface. Use the layer sliders to look through it.")
    NOTES["cut_z"] = cut_z
    preop_swelling(skin)

    # ---- millimetres -> metres, tidy
    sc = Matrix.Scale(MM, 4)
    for part in PARTS:
        me = part["ob"].data
        me.transform(sc)
        me.update()
        if "frac" in me.attributes:
            me.attributes.remove(me.attributes["frac"])
    for me in list(bpy.data.meshes):
        if me.users == 0:
            bpy.data.meshes.remove(me)
    export_all()
    render_checks()
    save_blend(NAME)
    for junk in (os.path.join(ROOT, "blend", f"{NAME}.blend1"),):
        if os.path.exists(junk):
            os.remove(junk)


# =============================================================================== export
def to_gltf_point(p_mm):
    return (AXIS @ (np.asarray(p_mm) * MM)).round(5).tolist()


def to_gltf_matrix(m_mm):
    m = np.eye(4)
    m[:3, :3] = AXIS @ m_mm[:3, :3] @ AXIS.T
    m[:3, 3] = AXIS @ (m_mm[:3, 3] * MM)
    return m.round(7).ravel().tolist()                           # row-major


def export_all():
    out_dir = os.path.join(EXPORT_DIR, NAME)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{NAME}.glb")
    props = bpy.ops.export_scene.gltf.get_rna_type().properties.keys()
    want = {"export_format": "GLB", "export_apply": True, "export_yup": True, "export_attributes": True,
            "export_texcoords": False, "export_normals": True, "export_cameras": False, "export_lights": False,
            "export_animations": False, "export_skins": False, "export_morph": False,
            "export_vertex_color": "MATERIAL", "export_all_vertex_colors": False}
    bpy.ops.export_scene.gltf(filepath=path, **{k: v for k, v in want.items() if k in props})
    print(f"[exported] {path} ({os.path.getsize(path) / 1e6:.1f} MB)")
    meta = {
        "name": NAME,
        "units": "metres, glTF axes (+Y up, toes toward +Z, +X = outer side of the left foot)",
        "disclaimer": "Illustrative teaching model of a typical case. Not a real patient and not for diagnosis.",
        "attribution": "Bones, muscles and tendons: BodyParts3D, (c) The Database Center for Life Science, "
                       "licensed under CC Attribution-Share Alike 2.1 Japan. Skin: a foot sculpt, mirrored and refitted.",
        "parts": [{"node": p["ob"].name, "group": p["group"], "label": p["label"], "desc": p["desc"],
                   "postop_only": p["postop_only"],
                   "preop_matrix": None if p["preop"] is None else to_gltf_matrix(p["preop"])} for p in PARTS],
        "annotations": [
            {"id": "mt1", "title": "1st metatarsal fracture", "state": "both", "at": to_gltf_point(NOTES["mt1"]),
             "text": "Long slanting break through the base and near shaft, in several pieces (comminuted). The main "
                     "fragment had shifted toward the inside of the foot. Fixed with the plate and six screws."},
            {"id": "mt2", "title": "2nd metatarsal neck fracture", "state": "both", "at": to_gltf_point(NOTES["mt2"]),
             "text": "Break just behind the knuckle of the 2nd toe; the head had slipped and tilted. Held with a K-wire."},
            {"id": "mt3", "title": "3rd metatarsal hairline", "state": "both", "at": to_gltf_point(NOTES["mt3"]),
             "text": "Fine crack at the neck with no shift. Left to heal without metal."},
            {"id": "plate", "title": "Plate and screws", "state": "post", "at": to_gltf_point(NOTES["plate"]),
             "text": "10-hole bridge plate on the inner side of the 1st ray. Screws at both ends; middle holes empty."},
            {"id": "kwire", "title": "K-wire end", "state": "post", "at": to_gltf_point(NOTES["kwire"]),
             "text": "Bent end of the pin, left outside the skin for removal later."},
            {"id": "incision", "title": "Incision and stitches", "state": "post", "at": to_gltf_point(NOTES["incision"]),
             "text": "Dorsomedial incision closed with interrupted black nylon stitches; yellow-brown tint is iodine prep."},
        ],
    }
    with open(os.path.join(out_dir, f"{NAME}.json"), "w") as fh:
        json.dump(meta, fh, indent=1)
    print(f"[exported] {os.path.join(out_dir, NAME + '.json')}")


# =============================================================================== check renders
def render_checks():
    sce = bpy.context.scene
    sce.render.engine = "BLENDER_EEVEE"
    sce.view_settings.view_transform = "Standard"
    world = bpy.data.worlds.new("world")
    sce.world = world
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.045, 0.05, 0.065, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 1.6
    extra = []
    for rot, energy in (((0.75, 0.2, 0.6), 3.2), ((1.2, 0.0, -2.2), 1.6), ((2.4, 0.3, 1.0), 0.8)):
        sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
        sun.data.energy = energy
        sun.rotation_euler = rot
        sce.collection.objects.link(sun)
        extra.append(sun)
    cd = bpy.data.cameras.new("check_cam")
    cd.type = "ORTHO"
    cam = bpy.data.objects.new("check_cam", cd)
    sce.collection.objects.link(cam)
    sce.camera = cam
    extra.append(cam)
    sce.render.resolution_x, sce.render.resolution_y = 1400, 1000

    def aim(direction, centre, scale, up=(0, 0, 1)):
        cd.ortho_scale = scale
        z = Vector(direction).normalized()
        y = Vector(up)
        x = y.cross(z).normalized()
        y = z.cross(x)
        loc = Vector(centre) + z * 1.0
        cam.matrix_world = Matrix(((x.x, y.x, z.x, loc.x), (x.y, y.y, z.y, loc.y), (x.z, y.z, z.z, loc.z), (0, 0, 0, 1)))

    def state(preop, groups):
        for p in PARTS:
            ob = p["ob"]
            ob.hide_render = p["group"] not in groups or (preop and p["postop_only"])
            m = np.eye(4)
            if preop and p["preop"] is not None:
                m = p["preop"].copy()
                m[:3, 3] *= MM
            ob.matrix_world = Matrix(m.tolist())

    skin_mat = bpy.data.materials["skin"]
    node = skin_mat.node_tree.nodes.new("ShaderNodeAttribute")
    node.attribute_name = "_preop_color"
    bsdf = skin_mat.node_tree.nodes["Principled BSDF"]
    post_link_from = bsdf.inputs["Base Color"].links[0].from_socket

    skin_me = bpy.data.objects["skin"].data
    skin_rest = mesh_verts(skin_me)

    def skin_colors(preop):
        skin_mat.node_tree.links.new(node.outputs["Vector"] if preop else post_link_from, bsdf.inputs["Base Color"])
        set_verts(skin_me, skin_rest + SKIN_PREOP_OFFSET * MM if preop else skin_rest)

    fore = (-0.012, -0.150, 0.035)
    whole = (-0.004, -0.118, 0.062)
    shots = [
        ("bones_preop_dorsal", True, ("bone",), (0.05, -0.1, 1), fore, 0.15, (1, 0, 0)),
        ("bones_postop_dorsal", False, ("bone", "hardware"), (0.05, -0.1, 1), fore, 0.15, (1, 0, 0)),
        ("bones_preop_medial", True, ("bone",), (-1, -0.25, 0.45), fore, 0.15, (0, 0, 1)),
        ("bones_postop_medial", False, ("bone", "hardware"), (-1, -0.25, 0.45), fore, 0.15, (0, 0, 1)),
        ("anatomy_postop", False, ("bone", "hardware", "muscle"), (-0.8, -0.6, 0.55), whole, 0.30, (0, 0, 1)),
        ("anatomy_lateral", False, ("bone", "hardware", "muscle"), (1, -0.2, 0.3), whole, 0.30, (0, 0, 1)),
        ("skin_postop", False, ("skin", "hardware", "suture"), (-0.8, -0.6, 0.6), whole, 0.30, (0, 0, 1)),
        ("skin_postop_dorsal", False, ("skin", "hardware", "suture"), (-0.25, -0.2, 1), fore, 0.17, (1, 0, 0)),
        ("skin_preop", True, ("skin", "bone"), (-0.8, -0.6, 0.6), whole, 0.30, (0, 0, 1)),
        ("skin_preop_medial", True, ("skin", "bone"), (-1, -0.1, 0.15), whole, 0.30, (0, 0, 1)),
        ("skin_sole", False, ("skin",), (0.1, 0.1, -1), whole, 0.30, (1, 0, 0)),
    ]
    os.makedirs(RENDER_DIR, exist_ok=True)
    for name, preop, groups, direction, centre, scale, up in shots:
        state(preop, groups)
        skin_colors(preop)
        aim(direction, centre, scale, up)
        sce.render.filepath = os.path.join(RENDER_DIR, f"{name}.png")
        bpy.ops.render.render(write_still=True)
    state(False, ("skin", "bone", "muscle", "hardware", "suture"))
    skin_colors(False)
    skin_mat.node_tree.nodes.remove(node)
    for p in PARTS:
        p["ob"].hide_render = False
    print(f"[rendered] {RENDER_DIR}")


if __name__ == "__main__":
    args = script_args()
    if args and args[0] == "work":
        stage_work(args[1])
    else:
        stage_build()
