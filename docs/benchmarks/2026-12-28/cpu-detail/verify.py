"""Recompute the paired measurements from the published RGB frames.

Run with Python 3, NumPy, SciPy and Pillow in the unpacked study directory.
Use --check to verify all files and the shipped table without writing.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter


def read_rgb(path):
    with Image.open(path) as image:
        assert image.size == (800, 600), path
        return np.asarray(image.convert("RGB"), dtype=np.float64)


def luminance(rgb):
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


def rms(a):
    return np.sqrt(np.mean(a * a))


def high(a):
    return a - gaussian_filter(a, sigma=1, mode="reflect", truncate=3)


def inside(quad):
    y, x = np.mgrid[:600, :800] + 0.5
    signs = [(x - a[0]) * (b[1] - a[1]) - (y - a[1]) * (b[0] - a[0])
             for a, b in zip(quad, quad[1:] + quad[:1])]
    return (np.min(signs, axis=0) >= 0) | (np.max(signs, axis=0) <= 0)


def measure(folder, poses):
    for pose in poses:
        f = pose["frame"]
        projected = inside(pose["right"])
        leather = np.zeros_like(projected)
        for y, x0, x1 in pose["visible"]:
            assert 0 <= y < 600 and 0 <= x0 < x1 <= 800
            leather[y, x0:x1] = True
        assert 350 < leather.sum() <= pose["hits"] and not np.any(leather & ~projected)
        panel = inside(pose["panel"])
        ref_path = folder / f"f{f}-ref.png"
        reference = read_rgb(ref_path)
        truth = luminance(reference)
        hp = high(truth)
        for samples in (12, 128):
            for mode in ("default", "pinned"):
                for version in ("before", "after", "cycles"):
                    choice = "cycles" if version == "cycles" else f"{mode}-{version}"
                    path = folder / f"f{f}-{samples}-{choice}.png"
                    rgb = read_rgb(path)
                    light = luminance(rgb)
                    err = light - truth
                    body = err[244:442, 538:656]
                    values = {
                        "full": rms(err),
                        "rgb": rms(rgb - reference),
                        "full_p95": np.percentile(abs(err), 95),
                        "body": rms(body),
                        "body_bias": body.mean(),
                        "panel": rms(err[panel]),
                        "projected": rms(err[projected]),
                        "leather": rms(err[leather]),
                        "bias": err[leather].mean(),
                        "leather_p95": np.percentile(abs(err[leather]), 95),
                        "hp": rms(high(err)[leather]),
                        "detail": rms(high(light)[leather]) / rms(hp[leather]),
                    }
                    yield {
                        "frame": f, "spp": samples, "transport": mode, "engine": version,
                        "holdout": int(f not in (20, 21)), "pixels": int(leather.sum()),
                        **{key: f"{v:.7f}" for key, v in values.items()},
                        "file": path.name,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "reference_sha256": hashlib.sha256(ref_path.read_bytes()).hexdigest(),
                    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path("."))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    root = args.directory
    table = root / "quality.csv"
    poses = json.loads((root / "cameras.json").read_text(encoding="utf-8"))
    assert sorted(p["frame"] for p in poses) == [4, 20, 21, 35, 52, 60]
    rows = list(measure(root / "frames", poses))
    if args.check:
        with table.open(newline="", encoding="utf-8") as file:
            records = list(csv.DictReader(file))
        assert len(records) == len(rows) == 72
        for row, record in zip(rows, records):
            for key, value in row.items():
                equal = (abs(float(record[key]) - float(value)) < 2e-6
                         if key not in {"frame", "spp", "transport", "engine", "holdout", "pixels",
                                        "file", "sha256", "reference_sha256"} else record[key] == str(value))
                if not equal:
                    raise ValueError(f"{row['file']} {key} {value} vs {record[key]}")
        print(f"Checked {len(rows)} rows and {len(set(root.glob('frames/*.png')))} frames")
    else:
        with table.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    for mode in ("default", "pinned"):
        for cap in (12, 128):
            matched = [r for r in rows if r["holdout"] and r["transport"] == mode and r["spp"] == cap]
            for metric in ("full", "leather", "panel", "hp"):
                arms = [np.mean([float(r[metric]) for r in matched if r["engine"] == version])
                        for version in ("before", "after", "cycles")]
                print(mode, cap, metric, *(round(x, 5) for x in arms))


if __name__ == "__main__":
    main()
