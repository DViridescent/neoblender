"""Render the Amber CPU control. Run under Blender 5.3 after cycles_control.py prepare.

Use a fresh output directory per view. Arguments after -- are the frame
and one or more sample limits. The independent reference uses 512 samples.
"""
import json
import sys
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector


def project(scene, left, right, bottom, top):
    points = []
    for x, z in ((left, bottom), (right, bottom), (right, top), (left, top)):
        uv = world_to_camera_view(scene, scene.camera, Vector((x, -0.45, z)))
        points.append([800 * uv.x, 600 * (1 - uv.y)])
    return points


def render(frame, caps):
    scene = bpy.context.scene
    scene.frame_set(frame)
    r, c, view = scene.render, scene.cycles, scene.view_settings
    assert r.engine == "CYCLES" and view.look == "None" and view.view_transform == "AgX"
    assert abs(view.exposure) < 1e-7
    assert c.device == "CPU" and c.use_denoising and not c.denoising_use_gpu
    assert c.denoiser == "OPENIMAGEDENOISE"
    assert c.denoising_prefilter == "ACCURATE" and c.denoising_quality == "HIGH"
    assert c.use_adaptive_sampling and abs(c.adaptive_threshold - 0.01) < 1e-6
    assert (r.resolution_x, r.resolution_y, r.resolution_percentage) == (800, 600, 100)
    assert not r.use_motion_blur and not r.use_border and not c.use_animated_seed
    layer = bpy.context.view_layer
    layer.cycles.denoising_store_passes = False
    layer.cycles.pass_debug_sample_count = False
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.image_settings.color_depth = "8"
    r.use_stamp_filename = False
    r.use_stamp_note = False
    r.threads_mode = "FIXED"
    r.threads = 4
    r.use_persistent_data = False

    mat = scene.objects["body"].active_material
    surface = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bump = next(n for n in mat.node_tree.nodes if n.type == "BUMP")
    assert mat.cycles.use_bump_map_correction
    assert abs(surface.inputs["Coat Weight"].default_value - 0.19) < 1e-5
    assert abs(bump.inputs["Strength"].default_value - 1) < 1e-5
    assert surface.inputs["Normal"].links[0].from_node == bump
    assert not surface.inputs["Coat Normal"].is_linked
    data = {
        "frame": frame, "version": bpy.app.version_string, "lens": scene.camera.data.lens,
        "right": project(scene, 0.84, 1.14, 0.32, 0.89),
        "panel": project(scene, 0.72, 1.22, 0.24, 1.14),
        "pos": list(scene.camera.matrix_world.translation), "caps": {},
    }
    if not caps or set(caps) - {12, 128, 512} or len(set(caps)) != len(caps):
        raise ValueError("Specify each requested sample limit once (12, 128, 512)")
    targets = {cap: Path.cwd() / f"cycles-{cap}.png" for cap in caps}
    if Path("camera.json").exists() or any(p.exists() for p in targets.values()):
        raise FileExistsError("Use a fresh output directory for each frame")
    default_seed = c.seed
    for cap, target in targets.items():
        c.samples = cap
        c.use_adaptive_sampling = cap < 512
        c.seed = default_seed if cap < 512 else 51043
        data["caps"][cap] = {
            "seed": c.seed, "denoise": c.denoiser, "prefilter": c.denoising_prefilter,
            "quality": c.denoising_quality, "adaptive": c.use_adaptive_sampling,
            "threshold": c.adaptive_threshold,
        }
        r.filepath = str(target)
        bpy.ops.render.render(write_still=True)
    Path("camera.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    frame, *caps = map(int, sys.argv[sys.argv.index("--") + 1:])
    render(frame, caps)
