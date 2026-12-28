"""Exercise OptiX wavefront layouts on a real GPU against a known-good gpu_bench.

Use the same source-level integrator on both sides. The old environment and
finite light samplers deliberately give different images. See docs/NVIDIA.md.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def scene_text(mask):
    alpha = 0.65 if mask & 1 else 1.0
    fog = 0.045 if mask & 2 else 0.0
    glass = "clear_glass" if mask & 4 else "gold"
    return f"""env("studio_softbox", strength=0.9, fog={fog})
floor = plane(8, 8) | mat("checker", scale=2.0)
left = sphere(.42, segs=32, rings=20) | move(-.35, 0, .44) | mat("{glass}", roughness=.035, alpha=1)
right = sphere(.36, segs=24, rings=16) | move(.28, -.28, .4) | mat("ceramic", alpha={alpha})
light_area("key", pos=(3, -2, 4), target=(0, 0, .44), size=(2.2, 2.2), energy=180)
cam("c", pos=(0, -2.8, 1.35), target=(0, 0, .44), lens=50)
"""


def render(binary, scene, dest, mask, denoise, sanitize):
    # An odd film, a short last batch and, with denoising, a shrinking
    # adaptive queue stress indexing by live count rather than capacity.
    env = dict(os.environ, BENCH_DEVICE="gpu", BENCH_REQUIRE_GPU="1", HB_DEBUG="1",
               NB_DENOISER="optix", NB_GPU_DISPLAY="1", HB_CUDA_WAVEFRONT="1",
               NB_WF_PATHS=str(157 * 109 * 3), HB_WF_MAX_PATHS=str(157 * 109 * 3),
               DENOISE=str(int(denoise)), NB_ADAPTIVE="0.08" if denoise else "0", NB_ADAPTIVE_MIN="8")
    cmd = [str(binary), "still", str(scene), "157", "109", "113" if denoise else "17", "1", str(dest)]
    if sanitize:
        cmd = ["compute-sanitizer", "--tool", "memcheck", "--error-exitcode", "86", *cmd]
    p = subprocess.run(cmd, env=env, text=True, capture_output=True, check=False)
    if p.returncode:
        raise RuntimeError(f"{cmd}: {p.stdout[-1000:]} {p.stderr[-3000:]}")
    rows = [json.loads(line) for line in p.stdout.splitlines() if line.startswith("{")]
    if len(rows) != 1 or rows[0]["device"] != "optix" or rows[0]["denoiser"] != ("optix" if denoise else "none"):
        raise RuntimeError(f"unexpected backend or filter: {rows}")
    variants = re.findall(r"cuda pipeline\s+(\d+)\s+", p.stderr)
    if str(mask) not in variants:
        raise RuntimeError(f"expected OptiX variant {mask}, got {variants}: {p.stderr[-1400:]}")
    if denoise and not re.search(r"[1-9]\d* checks,", p.stderr):
        raise RuntimeError(f"adaptive sampling was inactive: {p.stderr[-1400:]}")
    return hashlib.sha256(Path(rows[0]["png"]).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--sanitize", action="store_true", help="also run candidate under compute-sanitizer")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for mask in range(8):
            scene = root / f"layout_{mask}.nb"
            scene.write_text(scene_text(mask))
            for denoise in (False, True):
                ref = render(args.reference.resolve(), scene, root / "reference", mask, denoise, False)
                test = render(args.candidate.resolve(), scene, root / "candidate", mask, denoise, args.sanitize)
                if test != ref:
                    raise RuntimeError(f"variant {mask}, denoise={denoise}: {test} != {ref}")
                print(f"variant={mask} denoise={denoise} sha256={test}", flush=True)


if __name__ == "__main__":
    main()
