"""Recompute luma errors for six CPU and Web control scenes against Cycles."""
import argparse
import csv
import hashlib
from pathlib import Path

import numpy as np
from PIL import Image


def pixels(file):
    with Image.open(file) as image:
        assert image.size == (480, 360)
        rgb = np.array(image.convert("RGB"), dtype=np.float64)
    return rgb @ [0.2126, 0.7152, 0.0722]


def rms(x):
    return f"{np.sqrt(np.mean(x ** 2)):.7f}"


def results(folder):
    for i, name in enumerate(("flange", "turntable", "arm", "pavilion", "glass", "caustics")):
        ref = folder / f"{name}-reference.png"
        target = pixels(ref)
        for variant in ("cpu12", "cpu96", "web12", "cycles12"):
            labels = ["cycles"] if variant == "cycles12" else ["before", "after"]
            if variant == "cpu96" and name == "pavilion":
                labels.append("uncapped")
            for label in labels:
                file = folder / f"{name}-{variant}-{label}.png"
                err = pixels(file) - target
                yield {
                    "scene": name, "variant": variant, "version": label, "full": rms(err),
                    "roof": rms(err[65:107, 60:445]) if i == 3 else "",
                    "file": file.name, "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
                    "reference_sha256": hashlib.sha256(ref.read_bytes()).hexdigest(),
                }


def verify(root, check):
    rows = list(results(root / "controls"))
    csv_file = root / "controls.csv"
    if check:
        with csv_file.open(newline="") as f:
            saved = list(csv.DictReader(f))
        assert len(saved) == len(rows) == 43
        for a, b in zip(saved, rows):
            for k, v in b.items():
                if v and k in ("full", "roof"):
                    assert abs(float(a[k]) - float(v)) < 2e-6, (k, a[k], v)
                else:
                    assert a[k] == v, (k, a[k], v)
    else:
        with csv_file.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    print(len(rows), "measurements verified on six scenes")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path, nargs="?", default=Path("."))
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    verify(args.root, args.check)
