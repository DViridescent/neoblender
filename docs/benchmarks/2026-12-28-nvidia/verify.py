"""Recompute the published NVIDIA summaries from CSV. No GPU or Python packages required."""

import argparse
import csv
from collections import defaultdict
from hashlib import sha256
from math import isclose, isfinite
from pathlib import Path
from statistics import geometric_mean, median
import sys

ROOT = Path(__file__).resolve().parent


def read(file):
    with (ROOT / (file + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def groups(rows, *keys):
    index = defaultdict(list)
    for r in rows:
        index[tuple(r[k] for k in keys)].append(r)
    return index


def med(rows, key):
    return median(float(r[key]) for r in rows)


def stills():
    table = read("stills")
    assert len(table) == 37
    for h, scenes, caps in [("1080", 9, {"12", "64", "128"}), ("2160", 5, {"16", "64"})]:
        measured = read("stills-" + h)
        assert all(r["device"] == r["denoiser"] == "optix" and r["h"] == h for r in measured)
        assert len({r["scene"] for r in measured}) == scenes
        cells = groups(measured, "scene", "spp")
        assert len(cells) == scenes * len(caps) and {c for _, c in cells} == caps
        summary = groups((r for r in table if r["h"] == h), "scene", "spp")
        assert summary.keys() == cells.keys()
        speedups = []
        for cell, rows in cells.items():
            entry, = summary[cell]
            assert len(rows) == 9
            times = []
            for v, key in [("base", "base_ms"), ("correct", "lighting_ms"), ("final", "final_ms")]:
                samples = [r for r in rows if r["version"] == v]
                assert {r["trial"] for r in samples} == {"0", "1", "2"}
                t = med(samples, "warm_ms")
                assert isfinite(t) and t > 0 and isclose(t, float(entry[key]), abs_tol=1e-6)
                times.append(t)
            a, b, c = times
            assert len({r["sha"] for r in rows if r["version"] != "base"}) == 1
            assert len({r["sha"] for r in rows if r["version"] == "base"}) == 1
            assert int(entry["base_png_changed"]) == (len({r["sha"] for r in rows}) > 1)
            assert entry["lighting_png_changed"] == "0"
            assert isclose(float(entry["speedup"]), a / c, abs_tol=1e-6)
            assert isclose(float(entry["vs_lighting"]), b / c, abs_tol=1e-6)
            assert isclose(float(entry["reduction_pct"]), (1 - c / a) * 100, abs_tol=0.00051)
            speedups.append(a / c)
        print(f"{h}p: {sum(s > 1 for s in speedups)}/{len(cells)} faster, {geometric_mean(speedups):.4f}x geometric mean")


def comparisons():
    cases = groups(read("quality"), "scene", "denoiser", "spp")
    assert len(cases) == 36
    assert {(d, n) for _, d, n in cases} == {(d, str(n)) for d in ("optix", "oidn") for n in (12, 64, 128)}
    png = groups(read("png-timings"), "scene", "denoiser", "spp")
    for (scene, dn, cap), rows in cases.items():
        row, = rows
        candidate, = png[scene, "oidn-cuda" if dn == "oidn" else dn, cap]
        assert candidate["device"] == "optix" and candidate["sha"] == row["nb_sha"]
        assert candidate["warm_with_png_ms"] == row["nb_png_ms"]
        assert isclose(float(row["png_ratio"]), float(row["cycles_png_ms"]) / float(row["nb_png_ms"]))
    pairs = read("optix-pairs")
    assert len(pairs) == 18
    for row in pairs:
        q, = cases[row["scene"], "optix", row["spp"]]
        for key, raw in (("nb_ms", "nb_png_ms"), ("cycles_ms", "cycles_png_ms"), ("ratio", "png_ratio"),
                         ("nb_db", "nb_to_cycles_psnr"), ("cycles_db", "cycles_psnr"),
                         ("nb_ssim", "nb_to_cycles_ssim"), ("cycles_ssim", "cycles_ssim")):
            assert row[key] == q[raw]
    all_caps = groups(read("optix-caps"), "scene")
    matches = read("matched")
    assert len(all_caps) == len(matches) == 6
    for target in matches:
        scene = target["scene"]
        candidate, = cases[scene, "optix", target["target_spp"]]
        assert candidate["cycles_psnr"] == target["target_db"]
        assert candidate["cycles_ssim"] == target["target_ssim"]
        assert candidate["cycles_png_ms"] == target["cycles_ms"]
        rows = all_caps[scene,]
        assert sorted(int(r["spp"]) for r in rows) == [12, 32, 64, 96, 128, 256, 512]
        for r in rows:
            assert isfinite(float(r["ms"])) and float(r["ms"]) > 0
            if r["spp"] in ("12", "64", "128"):
                q, = cases[scene, "optix", r["spp"]]
                assert (q["nb_to_cycles_psnr"], q["nb_to_cycles_ssim"]) == (r["psnr"], r["ssim"])
                assert (q["nb_png_ms"], q["nb_sha"]) == (r["ms"], r["sha256"])
        hits = [r for r in rows if float(r["psnr"]) >= float(target["target_db"])
                and float(r["ssim"]) >= float(target["target_ssim"])]
        if hits:
            best = min(hits, key=lambda r: float(r["ms"]))
            assert (target["nb_spp"], target["nb_ms"]) == (best["spp"], best["ms"])
            assert (target["nb_db"], target["nb_ssim"]) == (best["psnr"], best["ssim"])
            assert isclose(float(target["ratio"]), float(target["cycles_ms"]) / float(best["ms"]))
        else:
            assert not any(target[k] for k in ("nb_spp", "nb_ms", "nb_db", "nb_ssim", "ratio"))
    print(f"Matched both Cycles targets: {sum(bool(t['ratio']) for t in matches)}/{len(matches)}")


def integrity(assets):
    grid = read("geometry")
    assert len(grid) == 10 and len({r["sha256"] for r in grid}) == 1
    for (version,), rows in groups(grid, "version").items():
        assert len(rows) == 5 and all(int(r["triangles"]) == 1324812 for r in rows)
        print(f"Grid {version}: {med(rows, 'first_ms'):.2f} ms first, {med(rows, 'warm_ms'):.2f} ms warm")
    cold = read("startup")
    assert len(cold) == 48 and all(int(r["cache_bytes"]) > 0 for r in cold)
    animations = read("animation")
    assert len(animations) == 32 and all(r["frames"] == "61" for r in animations)
    final = [r for r in animations if r["version"] == "final"]
    assert len(final) == 16 and all(r["denoiser"] == "optix" and r["optix_frames"] == r["frames"]
                                    and r["cpu_frames"] == r["single_frame_gpu_frames"] == "0" for r in final)
    for runs in groups(final, "scene", "temporal").values():
        assert len(runs) == 4
        assert all(len({r[f"png_{i:03}_sha256"] for r in runs}) == 1 for i in range(0, 61, 10))
    memory = read("memory")
    assert len(memory) == 24 and all(int(r["observations"]) >= 5 for r in memory)
    for results in groups(memory, "scene", "h", "denoise").values():
        peak = {r["exe"]: int(r["peak_mib"]) for r in results}
        assert peak["final"] < peak["base"]
    frames = read("images")
    assert len(frames) == len({r["file"] for r in frames}) == 54
    rgb = {(r["scene"], r["role"]): r["rgb_sha256"] for r in frames}
    png = {(r["scene"], r["role"]): r["png_sha256"] for r in frames}
    assert len(rgb) == 54
    for r in read("references"):
        assert (r["nb_sha"], r["cyc_sha"]) == (png[r["scene"], "own"], png[r["scene"], "ref"])
    for r in read("quality"):
        if r["spp"] == "64":
            nb, cy = ("nb", "cy") if r["denoiser"] == "optix" else ("oidn", "cyoidn")
            assert (r["nb_sha"], r["cycles_sha"]) == (png[r["scene"], nb], png[r["scene"], cy])
    for r in read("stills-1080") + read("stills-2160"):
        if r["spp"] == "64" and (r["h"] == "1080" or r["version"] == "final"):
            role = "4k" if r["h"] == "2160" else ("old" if r["version"] == "base" else "nb")
            assert r["sha"] == png[r["scene"], role]
    movies = read("videos")
    assert {r["scene"] for r in movies} == {"arm", "turntable"}
    assert all(r["frames"] == r["optix_frames"] == "61" and r["denoiser"] == "optix"
               and r["cpu_frames"] == r["single_frame_gpu_frames"] == "0" for r in movies)
    repeats = read("ref-repeat")
    assert len(repeats) == 6
    for row in repeats:
        assert row["dither"] == "0.0" and row["adaptive"] == "False" and row["spp"] == "2048"
        assert row["repeat_rgb_sha256"] == rgb[row["scene"], "ref"]
        assert int(row["max_rgb"]) == 1 and int(row["over_one"]) == 0
        assert 120 <= int(row["changed_pixels"]) <= 184
        ref, = [q for q in read("references") if q["scene"] == row["scene"]]
        assert ref["cyc_sha"] == row["repeat_png_sha256"]
    assert len(read("batch")) == 6
    for row in read("batch"):
        runs = {v["exe"]: int(v["peak_mib"]) for v in memory
                if v["h"] == row["h"] and v["scene"] == row["scene"] and v["denoise"] == "1"}
        assert runs["final"] == int(row["default_mib"])
        if row["h"] == "2160":
            assert runs["base"] - runs["final"] == 2634
        assert int(row["small_mib"]) < int(row["default_mib"])
        assert int(row["max_rgb"]) == 1
    print("Verified timing, hashes, animation frame counts and sampled peak memory.")
    if assets:
        for row in read("images"):
            assert sha256((assets / row["file"]).read_bytes()).hexdigest() == row["webp_sha256"]
        for row in read("videos"):
            assert sha256((assets / (row["scene"] + ".mp4")).read_bytes()).hexdigest() == row["sha256"]
        print("Media files match.")


def pixel_scores(assets):
    """Recalculate every published 64 spp comparison from the lossless originals."""
    import numpy as np
    from PIL import Image
    from skimage.metrics import peak_signal_noise_ratio, structural_similarity

    catalog = {}
    for row in read("images"):
        with Image.open(assets / row["file"]) as img:
            assert img.size == ((3840, 2160) if row["role"] == "4k" else (1920, 1080))
            assert sha256(img.convert("RGB").tobytes()).hexdigest() == row["rgb_sha256"], row["file"]
        catalog[row["scene"], row["role"]] = row["file"]

    def pixels(scene, role):
        with Image.open(assets / catalog[scene, role]) as img:
            return np.asarray(img.convert("RGB"), dtype=np.float64) / 255.0

    def compare(scene, a, b, row, prefix=""):
        left, right = pixels(scene, a), pixels(scene, b)
        db = round(float(peak_signal_noise_ratio(right, left, data_range=1.)), 3)
        ssim = round(float(structural_similarity(right, left, channel_axis=2, data_range=1.)), 5)
        assert db == float(row[prefix + "psnr"]), (scene, a, b, db)
        assert ssim == float(row[prefix + "ssim"]), (scene, a, b, ssim)

    for row in read("references"):
        compare(row["scene"], "own", "ref", row)
    for row in read("quality"):
        if row["spp"] != "64":
            continue
        scene = row["scene"]
        if row["denoiser"] == "optix":
            nb, cy = "nb", "cy"
            compare(scene, "old", "ref", row, "base_to_cycles_")
        else:
            nb, cy = "oidn", "cyoidn"
        compare(scene, nb, "ref", row, "nb_to_cycles_")
        compare(scene, nb, "own", row, "nb_to_own_")
        compare(scene, cy, "ref", row, "cycles_")
    roles = {"NB2048": "own", "Cycles2048": "ref", "NB64": "nb", "Cycles64": "cy"}
    for row in read("contact"):
        compare("02_studio_product_turntable", roles[row["image"]], "gap", row)
    print("All decoded RGB hashes and 52 PSNR/SSIM pairs match.")


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without -O for verification")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", nargs="?", type=Path, help="also check media from the offline package")
    parser.add_argument("--pixels", action="store_true", help="recalculate image scores with Pillow, NumPy and scikit-image")
    args = parser.parse_args()
    if args.pixels and not args.assets:
        parser.error("--pixels needs an assets directory")
    stills()
    comparisons()
    integrity(args.assets)
    if args.pixels:
        pixel_scores(args.assets)
