"""Stress an installed CLI with the six trusted scripts from the NeoBlender repository.

Usage: python3 bench/bpy_batch_check.py /path/to/neoblender
Requires a Python supporting native bpy. Uses disposable output directories.
"""
import csv
import hashlib
import json
import os
import sys
import tempfile
import subprocess
import time
from pathlib import Path

if len(sys.argv) != 2:
    sys.exit(__doc__)
repo = Path(__file__).resolve().parent.parent
root = repo / "docs/benchmarks/2026-12-28"
binary = Path(sys.argv[1]).resolve(strict=True)
source = repo / "docs/benchmarks/2026-12-27/inputs"
expected = json.loads((root / "results.json").read_text(encoding="utf-8"))["glb_sha256"]
environment = dict(os.environ, NEOBLENDER_DAEMON="0", NB_DISABLE_METAL="1", RAYON_NUM_THREADS="4")
writer = csv.writer(sys.stdout, lineterminator="\n")
writer.writerow(["round", "scripts", "outcome", "wall_ms", "glbs", "hash_matches", "staging_left"])


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_pack(folder, count, trial, failure=False):
    scripts = {}
    for i in range(count):
        stem = list(expected)[i % len(expected)]
        name = f"{i:04d}_{stem}"
        path = folder / f"{name}.py"
        scripts[name] = expected[stem]
        if failure and i == count - 1:
            path.write_text("import bpy\nimport unsupported_module\n", encoding="utf-8")
        else:
            path.write_bytes((source / f"{stem}.py").read_bytes())
    dest = "models"
    command = [binary, "bpy", "--batch", dest, *[s + ".py" for s in scripts], "--json"]
    start = time.perf_counter()
    job = subprocess.run(command, env=environment, cwd=folder, capture_output=True, timeout=45)
    elapsed = (time.perf_counter() - start) * 1000
    status = json.loads(job.stdout)
    require((job.returncode == 0) == (not failure) == status["ok"], status.get("error", job.returncode))
    staging = list(folder.glob(".nb-bpy-*"))
    require(not staging, "temporary batch files were left behind")
    files = list((folder / dest).glob("*.glb"))
    matches = sum(hashlib.sha256(p.read_bytes()).hexdigest() == scripts[p.stem] for p in files)
    if failure:
        require(not (folder / dest).exists() and not status["artifacts"], "partial batch published")
        require(f"{count-1:04d}_" in status["error"]["message"], "wrong failing script")
    else:
        require(status["bpy_engine"] == "native", "fallback")
        require(len(status["artifacts"]) == count == len(files) == matches, "mismatched files")
    writer.writerow([trial, count, "rollback" if failure else "success", f"{elapsed:.3f}", len(files), matches, len(staging)])


for trial, sizes in enumerate([(6, 60, 240), (60, 240, 6), (240, 6, 60)], 1):
    for size in sizes:
        with tempfile.TemporaryDirectory(prefix="nb-batch-") as tmp:
            check_pack(Path(tmp), size, trial)
with tempfile.TemporaryDirectory(prefix="nb-batch-reject-") as tmp:
    check_pack(Path(tmp), 240, 1, failure=True)
