"""Shared helpers for asset scripts. Run scripts via scripts/blender.sh."""
import os
import sys

import bpy

ROOT = os.environ.get("ASSETS_ROOT") or os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..")
)
BLEND_DIR = os.path.join(ROOT, "blend")
EXPORT_DIR = os.path.join(ROOT, "exports")
TEXTURE_DIR = os.path.join(ROOT, "textures")


def reset_scene():
    """Empty the scene (objects + orphan data) for a clean build."""
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_material(name, color=(0.8, 0.8, 0.8, 1.0), metallic=0.0, roughness=0.5):
    mat = bpy.data.materials.new(name)
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = color
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    return mat


def save_blend(name):
    os.makedirs(BLEND_DIR, exist_ok=True)
    path = os.path.join(BLEND_DIR, f"{name}.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    print(f"[saved] {path}")
    return path


def export(name, formats=("glb",)):
    """Export the whole scene to exports/<name>/<name>.<fmt>. fmt: glb, fbx, obj, usd."""
    out_dir = os.path.join(EXPORT_DIR, name)
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for fmt in formats:
        path = os.path.join(out_dir, f"{name}.{fmt}")
        if fmt == "glb":
            bpy.ops.export_scene.gltf(filepath=path, export_format="GLB")
        elif fmt == "fbx":
            bpy.ops.export_scene.fbx(filepath=path)
        elif fmt == "obj":
            bpy.ops.wm.obj_export(filepath=path)
        elif fmt in ("usd", "usdz"):
            bpy.ops.wm.usd_export(filepath=path)
        else:
            raise ValueError(f"unsupported format: {fmt}")
        print(f"[exported] {path}")
        paths.append(path)
    return paths


def hex_color(h, alpha=1.0):
    """'#rrggbb' (sRGB) -> linear RGBA tuple for Blender."""
    h = h.lstrip("#")
    srgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb]
    return (*lin, alpha)


def setup_cycles(samples=128, resolution=1000, transparent=False):
    """Cycles with Metal GPU (falls back to CPU), denoising on, glass-friendly bounces."""
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    cycles = scene.cycles
    cycles.samples = samples
    cycles.use_denoising = True
    cycles.denoiser = "OPENIMAGEDENOISE"
    cycles.max_bounces = 24
    cycles.transmission_bounces = 20
    cycles.glossy_bounces = 8
    cycles.transparent_max_bounces = 16
    cycles.caustics_reflective = False
    cycles.caustics_refractive = False
    cycles.sample_clamp_indirect = 10
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = "METAL"
        prefs.get_devices()
        for d in prefs.devices:
            d.use = d.type != "CPU"
        cycles.device = "GPU"
    except Exception as e:  # noqa: BLE001
        print(f"[gpu unavailable, using CPU] {e}")
        cycles.device = "CPU"
    scene.render.resolution_x = scene.render.resolution_y = resolution
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = transparent
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA" if transparent else "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.view_settings.view_transform = "Standard"


def render_still(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    print(f"[rendered] {path}")


def script_args():
    """Arguments passed after `--` on the command line."""
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
