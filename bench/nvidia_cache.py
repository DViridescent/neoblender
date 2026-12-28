"""Time the still-scene cache on a resident OptiX process.

Compare two gpu_bench executables built with the same light sampler. The
geometry, frame and seed stay fixed. Each process renders one cold frame
and five warm frames. Check GPU use, the hit count and the output hash.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import tempfile


def scene_text(side):
    positions = [(x - (side - 1) / 2, y - (side - 1) / 2, 0.42)
                 for x in range(side) for y in range(side)]
    return f"""env("studio_softbox", strength=0.9)
floor = plane({side * 2}, {side * 2}) | mat("concrete")
_ball = sphere(0.42, segs=32, rings=24) | mat("gold", roughness=0.32)
inst(_ball, at={positions}, prefix="ball")
cam("c", pos=({side * 0.7}, {-side * 1.2}, {side * 0.9}), target=(0, 0, .42), lens=35)
"""


def run(binary, scene, dest, args):
    env = dict(os.environ, BENCH_DEVICE="gpu", BENCH_REQUIRE_GPU="1", DENOISE="1",
               NB_DENOISER="optix", HB_DEBUG="1", RAYON_NUM_THREADS=str(args.threads),
               NB_ADAPTIVE="0.01", SEED="42", BENCH_PNG_TIMING="0")
    cmd = [binary, "still", scene, "1920", "1080", str(args.spp), "6", dest]
    p = subprocess.run(cmd, env=env, text=True, capture_output=True)
    if p.returncode:
        raise RuntimeError(f"{binary}: {p.stderr[-1500:]}")
    row, = [json.loads(s) for s in p.stdout.splitlines() if s.startswith("{")]
    uploads = re.findall(r"cuda upload\s+([\d.]+) ms \(cache (\w+)\)", p.stderr)
    counts = re.findall(r"cuda AS build\s+[\d.]+ ms \((\d+) tris\)", p.stderr)
    if (row["device"] != "optix" or row["denoiser"] != "optix" or len(counts) != 1 or
            [s for _, s in uploads] != ["miss"] + 5 * ["hit"]):
        raise RuntimeError(f"Expected one OptiX build and five warm hits: {p.stderr[-2000:]}")
    return dict(triangles=int(counts[0]), first_ms=row["first_ms"], warm_ms=row["warm_ms"],
                hit_ms=median(float(t) for t, state in uploads if state == "hit"),
                miss_ms=float(uploads[0][0]), sha256=hashlib.sha256(Path(row["png"]).read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--pairs", type=int, default=4)
    parser.add_argument("--threads", type=int, default=12)
    parser.add_argument("--spp", type=int, default=4)
    parser.add_argument("--side", type=int, default=30)
    args = parser.parse_args()
    if min(args.pairs, args.threads, args.spp, args.side) < 1:
        parser.error("all numeric parameters must be positive")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        scene = root / "grid.nb"
        scene.write_text(scene_text(args.side))
        configs = [("reference", args.reference), ("candidate", args.candidate)]
        previous = None
        for trial in range(args.pairs):
            for label, binary in configs[::(-1 if trial % 2 else 1)]:
                row = run(binary.resolve(), scene, root, args)
                if previous is not None and row["sha256"] != previous:
                    raise RuntimeError("render changed during the cache benchmark")
                previous = row["sha256"]
                print(json.dumps(dict(row, side=args.side, threads=args.threads, spp=args.spp,
                                      trial=trial, version=label)), flush=True)


if __name__ == "__main__":
    main()
