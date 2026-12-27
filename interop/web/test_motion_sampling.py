"""Export a three-frame turn whose endpoints alone would send it backwards."""
import json
import math
from pathlib import Path
import runpy
import struct
import sys
import tempfile

import bpy

here = Path(__file__).parent
sc = bpy.context.scene
sc.frame_start, sc.frame_end = 1, 3
obj = bpy.context.active_object
for frame, degrees in enumerate((0, 120, 240), 1):
    obj.rotation_euler.z = math.radians(degrees)
    obj.keyframe_insert(data_path="rotation_euler", frame=frame)


def read(track):
    accessor = gltf["accessors"][track]
    view = gltf["bufferViews"][accessor["bufferView"]]
    width = {"SCALAR": 1, "VEC4": 4}[accessor["type"]]
    offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    stride = view.get("byteStride", 4 * width)
    return [struct.unpack_from("<" + "f" * width, blob, offset + i * stride) for i in range(accessor["count"])]


with tempfile.TemporaryDirectory() as out:
    sys.argv = ["blender", "--", "--out", out, "--anim", "--frame", "2", "--path-step", "2",
                "--cycles-device", "CPU", "--atlas", "64", "--probe-width", "32", "--probe-samples", "1"]
    runpy.run_path(str(here / "blend_to_web.py"), run_name="__main__")
    from glb_grid import read_glb

    info = json.loads((Path(out) / "scene.json").read_text())
    assert info["path"]["step"] == 2
    gltf, blob = read_glb(Path(out) / "scene.raw.glb")
    anim = gltf["animations"][0]
    track = next(c for c in anim["channels"] if c["target"]["path"] == "rotation")
    sampler = anim["samplers"][track["sampler"]]
    times, rotations = read(sampler["input"]), read(sampler["output"])
    assert len(times) == len(rotations) == 3, "the camera stride must not remove the middle pose"
    assert math.isclose(times[1][0] * 2, times[0][0] + times[2][0], abs_tol=1e-6)
    # The scalar component is cos(half the angle), up to the quaternion sign.
    assert math.isclose(abs(rotations[1][3]), 0.5, abs_tol=1e-5)
print("animation sampling ok")
