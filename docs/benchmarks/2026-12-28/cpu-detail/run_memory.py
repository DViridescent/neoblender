"""Paired CPU peak RSS and PNG check on macOS or Linux. Writes CSV to stdout."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[4]
FRAMES = {"relay": 30, "amber": 20, "zephyr": 20}
# Alternate both binary order and resolution. Keep the same frame in each pair.
HD = [
    ("zephyr", 1920, 1080, 12), ("relay", 1280, 720, 12),
    ("amber", 1920, 1080, 12), ("zephyr", 1280, 720, 12),
    ("relay", 1920, 1080, 12), ("amber", 1280, 720, 12),
]
CHECKS = {
    "odd": [
        ("relay", 1365, 757, 12), ("amber", 947, 1631, 12),
        ("zephyr", 1079, 1919, 12), ("relay", 1024, 1024, 12),
        ("zephyr", 1280, 1024, 12), ("relay", 1024, 768, 12),
        ("relay", 1920, 1080, "quality"), ("amber", 1536, 681, 12),
    ],
    "flat": [(scene, 800, 600, cap) for cap in (12, 32) for scene in ("relay", "zephyr")],
    "fast": [(scene, 800, 600, "off") for scene in ("relay", "zephyr")],
}


def render(program, scene, width, height, mode):
    spp = mode if isinstance(mode, int) else 12
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NB_", "HB_", "NEOBLENDER_"))}
    env.update(NB_DISABLE_METAL="1", NB_DEVICE="cpu", NB_OIDN_DEVICE="cpu",
               NEOBLENDER_DAEMON="0", RAYON_NUM_THREADS="4", OIDN_NUM_THREADS="4")
    if isinstance(mode, str):
        env["NB_DENOISER"] = mode
    command = [program, "eval", ROOT / f"examples/optics/{scene}-motion.nb", "--device", "cpu",
               "-s", str(spp), "--frame", str(FRAMES[scene]), "--pathtrace", "still.png",
               "--json", "-W", str(width), "-H", str(height)]
    with tempfile.TemporaryDirectory(prefix="nb-still-") as folder:
        output = Path(folder) / "report.json"
        with output.open("wb") as log:
            start = time.perf_counter()
            with subprocess.Popen(command, stdout=log, cwd=folder, env=env) as proc:
                _, status, usage = os.wait4(proc.pid, 0)
                elapsed = (time.perf_counter() - start) * 1000
                proc.returncode = os.waitstatus_to_exitcode(status)
                if proc.returncode:
                    raise subprocess.CalledProcessError(proc.returncode, command)
        result = json.loads(output.read_bytes())
        info = result["artifacts"][0]["details"]
        if (not result["ok"] or info["device"] != "cpu" or
                (info["width"], info["height"], info["requested_spp"]) != (width, height, spp)):
            raise RuntimeError(info)
        if isinstance(mode, int) and info["denoiser"] != "oidn-still":
            raise RuntimeError(f"Expected CPU OIDN still profile, got {info['denoiser']}")
        digest = hashlib.sha256((Path(folder) / "still.png").read_bytes()).hexdigest()
        return dict(spp=spp, denoiser=info["denoiser"], trace_ms=round(info["trace_ms"], 3),
                    denoise_ms=round(info["denoise_ms"], 3), wall_ms=round(elapsed, 3),
                    peak_MiB=round(usage.ru_maxrss / (1048576 if sys.platform == "darwin" else 1024), 4),
                    png_sha256=digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--checks", action="store_true", help="Also run odd sizes, film limits and other profiles once")
    parser.add_argument("--scene", choices=FRAMES, help="Only render this subject")
    args = parser.parse_args()
    if args.rounds < 1 or sys.platform not in ("darwin", "linux"):
        parser.error("Choose at least one round and use Linux or macOS")
    versions = [("before", args.before.resolve(strict=True)), ("after", args.after.resolve(strict=True))]
    if versions[0][1].samefile(versions[1][1]):
        parser.error("Supply two distinct executables")
    writer = None
    for group, cases in {"bands": HD, **(CHECKS if args.checks else {})}.items():
        for trial in range(args.rounds if group == "bands" else 1):
            for i, (scene, w, h, mode) in enumerate(cases):
                if args.scene and scene != args.scene:
                    continue
                order = versions[::-1] if (i + trial) % 2 else versions
                previous = None
                for pos, (version, binary) in enumerate(order):
                    result = render(binary, scene, w, h, mode)
                    row = dict(group=group, scene=scene, frame=FRAMES[scene], width=w, height=h,
                               spp=result.pop("spp"), denoiser=result.pop("denoiser"),
                               run=trial, version=version, **result, place=pos+1)
                    if writer is None:
                        writer = csv.DictWriter(sys.stdout, fieldnames=list(row), lineterminator="\n")
                        writer.writeheader()
                    writer.writerow(row)
                    sys.stdout.flush()
                    if previous is not None and previous != row["png_sha256"]:
                        raise RuntimeError(f"PNG mismatch at {scene} {w}x{h}, mode {mode}, run {trial}")
                    previous = row["png_sha256"]


if __name__ == "__main__":
    main()
