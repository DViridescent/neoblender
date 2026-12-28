"""Repeat the OptiX still-render sweep using only Python's standard library.

Run after building the gpu_bench example. Defaults to one 1080p pass over
three scenes. Supply two historical executables and --suite all --trials 3
for the rotating before / lighting-only / after measurements. Write trial
records to stdout and per-scene medians to stderr. Times exclude PNG encoding.
"""

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import geometric_mean, median
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
EXE = "gpu_bench.exe" if os.name == "nt" else "gpu_bench"
HD = (
    "bench/scenes/q01_glass_transmission.nb", "bench/scenes/q02_caustics.nb",
    "examples/02_studio_product_turntable.nb", "examples/03_robot_arm_ik.nb",
    "examples/01_precision_flange.nb", "examples/04_architectural_pavilion.nb",
    "examples/07_zephyr.nb", "examples/08_amber.nb", "examples/09_relay.nb",
)
SUITES = {
    "quick": (1920, 1080, (64,), (HD[0], HD[2], HD[3])),
    "1080p": (1920, 1080, (12, 64, 128), HD),
    "4k": (3840, 2160, (16, 64), (HD[0], HD[2], HD[3], HD[4], HD[8])),
}
COLUMNS = "version scene w h spp trial device denoiser warm_ms trace_ms denoise_ms sha".split()


def measure(exe, path, w, h, caps, dest):
    env = dict(os.environ, SEED="42", DENOISE="1", NB_DENOISER="optix", NB_DEVICE="gpu",
               NB_ADAPTIVE="0.01", NB_ADAPTIVE_MIN="0", BENCH_DEVICE="gpu", BENCH_REQUIRE_GPU="1",
               BENCH_PNG_TIMING="0", HB_CUDA_WAVEFRONT="1")
    for key in ("BENCH_FRAME", "NB_BENCH_FRAME", "BENCH_GLASS_SPP", "NB_BENCH_CYCLES", "HB_WF_STATS"):
        env.pop(key, None)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        cmd = [exe, "still", path, str(w), str(h), ",".join(map(str, caps)), "6", tmp]
        p = subprocess.run(cmd, env=env, text=True, capture_output=True)
        if p.returncode:
            raise RuntimeError(f"{exe.name} failed for {path.stem}: {p.stderr[-1000:]}")
        rows = [json.loads(line) for line in p.stdout.splitlines() if line.startswith("{")]
        if tuple(row.get("spp") for row in rows) != caps:
            raise ValueError(f"Incorrect sample caps for {path.stem}")
        for row in rows:
            if ((row["scene"], row["w"], row["h"]) != (path.stem, w, h) or
                    row["device"] != "optix" or row["denoiser"] != "optix" or not row["denoise"] or
                    not math.isfinite(row["warm_ms"]) or row["warm_ms"] <= 0):
                raise ValueError(f"Expected an OptiX render and filter for {path.stem}, got {row}")
            png = Path(tmp) / f"{path.stem}_{row['spp']}spp.png"
            row["sha"] = hashlib.sha256(png.read_bytes()).hexdigest()
    return rows


def sweep(suite, versions, trials, dest, writer):
    w, h, caps, scenes = SUITES[suite]
    measures = {}
    hashes = {}
    for trial in range(trials):
        for i, scene in enumerate(scenes):
            k = (trial + i) % len(versions)
            for version, exe in versions[k:] + versions[:k]:
                for row in measure(exe, ROOT / scene, w, h, caps, dest):
                    key = row["scene"], row["spp"]
                    # Only the old light sampler is allowed a different hash.
                    hash_key = (key, version == "base")
                    if hashes.setdefault(hash_key, row["sha"]) != row["sha"]:
                        raise ValueError(f"Render changed at {key} in {version}")
                    row.update(version=version, trial=trial)
                    writer.writerow({name: row[name] for name in COLUMNS})
                    measures.setdefault(key, {}).setdefault(version, []).append(row["warm_ms"])
            sys.stdout.flush()
    ratios = []
    for (scene, cap), values in measures.items():
        ms = {k: median(v) for k, v in values.items()}
        if "base" in ms:
            ratios.append(ms["base"] / ms["final"])
        summary = "  ".join(f"{v} {ms[v]:.2f} ms" for v, _ in versions)
        print(f"{w}x{h} {scene} {cap} spp  {summary}", file=sys.stderr)
    if ratios:
        print(f"{suite} geometric mean base/final {geometric_mean(ratios):.4f}x", file=sys.stderr)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--candidate", type=Path, default=ROOT / "target" / "release" / "examples" / EXE)
    p.add_argument("--base", type=Path, help="old gpu_bench executable before lighting changes")
    p.add_argument("--lighting", type=Path, help="lighting-only gpu_bench, requires matching PNGs")
    p.add_argument("--suite", choices=[*SUITES, "all"], default="quick")
    p.add_argument("--trials", type=int, default=1)
    args = p.parse_args()
    if args.trials < 1:
        p.error("--trials must be positive")
    versions = [("base", args.base), ("correct", args.lighting), ("final", args.candidate)]
    versions = [(v, path.resolve()) for v, path in versions if path is not None]
    for _, exe in versions:
        if not exe.is_file():
            p.error(f"Missing {exe}. Build neoblender-render --features cuda --example gpu_bench first.")
    writer = csv.DictWriter(sys.stdout, COLUMNS, lineterminator="\n")
    writer.writeheader()
    with tempfile.TemporaryDirectory() as dest:
        for suite in ("1080p", "4k") if args.suite == "all" else (args.suite,):
            sweep(suite, versions, args.trials, dest, writer)


if __name__ == "__main__":
    main()
