"""Verify the lossless CPU temporal study with Python, NumPy and Pillow."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image


CLIPS = [("relay", 46), ("relay", 16), ("relay", 54), ("zephyr", 20), ("amber", 20)]
AREAS = {
    "relay": {"crest": [346, 225, 455, 242], "flutes": [535, 213, 604, 241]},
    "amber": {"white": [328, 287, 363, 314], "blue": [334, 307, 391, 348]},
    "zephyr": {"inner": [342, 103, 460, 116], "wires": [254, 146, 311, 221]},
}
MODES = ("prev", "center", "auto")
METRICS = ["rmse", "temporal", "temporal_p95", "high_change", "quiet", "bias", "slope", "motion"]


def rms(x):
    return float(np.sqrt(np.mean(x * x))) if x.size else 0.0


def track(camera, part):
    # Sample the actual model-space ridge as the dolly and focal length change.
    # Pixel centres are at (0.5, 0.5). Optical blur stays in the measured film.
    eye = np.array(camera["eye"])
    forward = camera["target"] - eye
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, camera["up"])
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    a = np.deg2rad(np.arange(-50., 51.))
    if part == "silver":
        xyz = np.stack([21.54 * np.sin(a), 21.54 * np.cos(a), np.full_like(a, 28.1)], axis=-1)
        margin = 4
    elif part == "teal":
        xyz = np.stack([67 + 23.74 * np.sin(a), 63 - 23.74 * np.cos(a), np.full_like(a, 18.1)], axis=-1)
        margin = 6
    else:
        raise ValueError(part)
    delta = xyz - eye
    scale = 800 * camera["lens"] / (camera["sensor"] * (delta @ forward))
    x = 400 + (delta @ right) * scale
    y = 300 - (delta @ up) * scale
    return np.broadcast_arrays(x[None, :], y[None, :] + np.arange(-margin, margin + 1)[:, None])


def sample(image, xy):
    x, y = (a - 0.5 for a in xy)
    i, j = x.astype(int), y.astype(int)
    assert x.min() >= 0 and y.min() >= 0 and (i < 799).all() and (j < 599).all()
    dx, dy = x - i, y - j
    a = image[j, i] * (1 - dx) + image[j, i + 1] * dx
    b = image[j + 1, i] * (1 - dx) + image[j + 1, i + 1] * dx
    return a * (1 - dy) + b * dy


def measure(seq, reference):
    d = seq - reference
    change = np.diff(d, axis=0)
    motion = np.diff(reference, axis=0)
    high = np.abs(motion) >= 12.
    ratio = float(np.mean(np.diff(seq, axis=0)[high] * motion[high]) /
                  np.mean(motion[high] ** 2)) if high.any() else 0.
    # A projection of candidate changes onto large reference changes.
    # A value below one may reflect lag, blur or noise in the reference.
    return [rms(d), rms(change), np.percentile(np.abs(change), 95), rms(change[high]),
            rms(change[np.abs(motion) < 2]), d.mean(), ratio, rms(motion)]


def areas(sequence, cameras, scene, start):
    yield "frame", sequence
    for name, (x, y, right, bottom) in AREAS[scene].items():
        yield name, sequence[:, y:bottom, x:right]
    if scene == "relay":
        for name in ("silver", "teal"):
            yield name, np.stack([sample(image, track(cameras[start + i], name))
                                  for i, image in enumerate(sequence)])


def load(path):
    with Image.open(path) as im:
        assert im.size == (800, 600)
        return np.array(im.convert("RGB"))


def luma(buf):
    r, g, b = np.moveaxis(buf, -1, 0)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def frame_name(scene, start, name, i):
    return f"{scene}-{start}-{name}-{start+i}.webp"


def read_clip(root, scene, start, name):
    raw = [load(root / "frames" / frame_name(scene, start, name, i)) for i in range(6)]
    return luma(np.stack(raw)), hashlib.sha256(np.stack(raw).tobytes()).hexdigest()


def compute(root, modes):
    cams = {c["frame"]: c for c in map(json.loads, (root / "track.jsonl").read_text().splitlines())}
    for sc, start in CLIPS:
        ref, ref_hash = read_clip(root, sc, start, "ref")
        gold = dict(areas(ref, cams, sc, start))
        for mode in modes:
            for arm in ("before", "after"):
                seq, sha = read_clip(root, sc, start, f"{mode}-{arm}")
                for name, movie in areas(seq, cams, sc, start):
                    values = measure(movie, gold[name])
                    yield {
                        "scene": sc, "start": start, "mode": mode, "version": arm, "region": name,
                        **{k: f"{v:.7f}" for k, v in zip(METRICS, values)},
                        "rgb_sha256": sha, "reference_sha256": ref_hash,
                    }


def verify(root, check):
    result = root / "temporal.csv"
    modes = json.loads((root / "modes.json").read_text())
    assert modes[:2] == ["prev", "center"] and set(modes) <= set(MODES)
    rows = list(compute(root, modes))
    if check:
        with result.open(newline="") as f:
            actual = list(csv.DictReader(f))
        assert len(rows) == len(actual)
        for a, b in zip(actual, rows):
            for k, v in b.items():
                if k in METRICS:
                    assert abs(float(a[k]) - float(v)) < 2.e-6, (k, a[k], v)
                else:
                    assert a[k] == str(v), (k, a[k], v)
    else:
        with result.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    print(len(rows), "regions tested,", len(modes), "modes", len(CLIPS), "clips")
    for mode in modes:
        for metric in ("rmse", "temporal", "high_change", "quiet", "slope"):
            subset = [r for r in rows if r["mode"] == mode and r["start"] != 46 and r["region"] == "frame"]
            mean = [np.mean([float(r[metric]) for r in subset if r["version"] == arm]) for arm in ("before", "after")]
            print(mode, metric, *(round(x, 5) for x in mean))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=Path("."))
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args()
    verify(options.root, options.check)
