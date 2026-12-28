"""Check the published tables against the individual measurements and original PNGs."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parent
SCENES = ("amber", "zephyr", "relay")
SCRIPTS = ("cube", "hs01_plate_holes", "hs02_rounded_block", "ml01_product_shot", "sc02_shelf_align", "sc05_snowman")


def check(test, label):
    if not test:
        raise ValueError(label)


def load_records():
    with (ROOT / "metrics.csv").open(encoding="utf-8", newline="") as src:
        rows = list(csv.DictReader(src))
    records = {r["task"]: r for r in rows}
    check(len(rows) == len(records), "duplicate measurement")
    return records


def summarize(records):
    used = set()

    def group(prefix, count):
        rows = []
        for i in range(count):
            name = f"{prefix}/{i}"
            used.add(name)
            rows.append(records[name])
        return rows

    def metric(rows, key):
        values = [float(r[key]) for r in rows]
        check(all(math.isfinite(x) and x > 0 for x in values), key)
        return round(median(values), 6)

    def timing(rows):
        times = [float(r["wall_ms"]) for r in rows]
        return dict(n=len(rows), ms=metric(rows, "wall_ms"), mib=metric(rows, "peak_mib"),
                    range_ms=[round(x, 6) for x in (min(times), max(times))])

    stills = {}
    for scene in SCENES:
        stills[scene] = {}
        for cap, count in ((12, 6), (128, 3)):
            engines = {}
            for engine in ("old", "neo", "cycles"):
                rows = group(f"still/{scene}/{cap}/{engine}", count)
                entry = timing(rows)
                check(len({r["profile"] for r in rows}) == 1, (scene, cap, engine, "filter"))
                entry["profile"] = rows[0]["profile"]
                if engine != "cycles":
                    entry.update(trace_ms=metric(rows, "trace_ms"), denoise_ms=metric(rows, "denoise_ms"))
                engines[engine] = entry
            stills[scene][str(cap)] = engines

    warm = {name: [] for name in SCRIPTS}
    six = []
    group("resident/start", 4)
    for i in range(4):
        for rep in range(3):
            ms = []
            for name in SCRIPTS:
                key = f"resident/{i}/{rep}/{name}"
                used.add(key)
                value = float(records[key]["in_process_ms"])
                if rep:
                    warm[name].append(value)
                    ms.append(value)
            if rep:
                six.append(sum(ms))

    scripts = {}
    for name in SCRIPTS:
        scripts[name] = {engine: timing(group(f"bpy/{name}/{engine}", 4)) for engine in ("old", "neo", "blender")}
        scripts[name]["warm_ms"] = round(median(warm[name]), 6)

    singles = {name: group(f"individual/{name}", 12) for name in SCRIPTS}
    totals = [sum(float(singles[name][i]["wall_ms"]) for name in SCRIPTS) for i in range(12)]
    batch = timing(group("pack", 12))
    batch.update(separate_ms=round(median(totals), 6), resident_ms=round(median(six), 6))
    fhd = {engine: timing(group(f"1080p/{engine}", 3)) for engine in ("old", "neo")}
    check(set(records) == used, "unknown metrics")
    return dict(stills=stills, scripts=scripts, batch=batch, fhd=fhd)


def pixels(scene, info, records):
    import numpy as np
    from PIL import Image
    from scipy.ndimage import gaussian_filter

    def luma(rgb):
        return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722

    def rmse(delta):
        return float(np.mean(delta * delta, dtype=np.float64) ** 0.5)

    def near(value, expected):
        check(abs(value - expected) < 1e-5, (scene, value, expected))

    images = {}
    for name, row in info["images"].items():
        with Image.open(ROOT / row["path"]) as src:
            check(src.size == (800, 600), name)
            rgb = np.asarray(src.convert("RGB"))
        digest = hashlib.sha256(rgb.tobytes()).hexdigest()
        check(row["rgb_sha256"] == digest, name)
        engine, cap = name.split("-")
        if cap != "512":
            prefix = f"still/{scene}/{cap}/{engine}/"
            for key, item in records.items():
                if key.startswith(prefix):
                    check(item["rgb_sha256"] == digest, (key, "unstable pixels"))
        images[name] = luma(rgb.astype(np.float32))

    for name, img in images.items():
        engine, cap = name.split("-")
        if cap == "512":
            continue
        row = info["images"][name]
        for ref, target in (("own", engine), ("fixed", "old"), ("common", "cycles")):
            delta = img - images[target + "-512"]
            near(rmse(delta), row[ref])
            high = np.abs(delta - gaussian_filter(delta, 1, mode="reflect", truncate=3))
            details = row["details" if ref == "own" else ref + "_details"]
            for region, (x, y, end_x, end_y) in info["regions"].items():
                near(float(100 * np.mean(high[y:end_y, x:end_x] > 10)), details[region])


def extras(report, records):
    def table(name):
        with (ROOT / name).open(encoding="utf-8", newline="") as src:
            return list(csv.DictReader(src))

    holdouts = table("validation.csv")
    check(len(holdouts) == 17, "validation frames")
    for row in holdouts:
        check((ROOT.parents[2] / row["source"]).is_file(), row["source"])
        change = 100 * (1 - float(row["neo_rmse"]) / float(row["old_rmse"]))
        check(change > 0 and abs(change - float(row["error_reduction_pct"])) < 1e-5, row["source"])
    boots = table("startup.csv")
    for index, expected in enumerate((171, 57)):
        elapsed = [float(r["wall_ms"]) for r in boots if int(r["trial"]) == index]
        check(len(elapsed) == 6 and round(median(elapsed)) == expected, "startup reproductions")
    runs = table("interpreters.csv")
    check(len(runs) == 24 and len({r["python"] for r in runs}) == 4, "Python versions")
    check(all(r["match_count"] == "6" for r in runs), "interpreter output mismatch")
    for row in runs:
        if row["python"] == "Python 3.12.11":
            check(row["batch_ms"] == records["pack/" + row["run"]]["wall_ms"], "batch time")
    large = table("memory.csv")
    check(len(large) == 16, "memory measurements")
    for width, mode, count in (("1920", "oidn-quality", 3), ("3840", "oidn-quality", 3), ("3840", "oidn", 2)):
        cases = [r for r in large if r["width"] == width and r["denoiser"] == mode]
        check(len({r["file_sha256"] for r in cases}) == 1, (width, mode, "different PNGs"))
        for version in ("before", "after"):
            check(sum(r["version"] == version for r in cases) == count, (width, mode, version))

    page = (ROOT / "compare.html").read_text(encoding="utf-8")
    data = json.loads(page.split("const report = ", 1)[1].split(";\n", 1)[0])
    check(data["timings"] == report["timings"], "comparison timings")
    for name, info in report["frames"].items():
        subset = data["frames"][name]
        check(subset["regions"] == info["regions"], name)
        for key, entry in info["images"].items():
            check({k: v for k, v in entry.items() if not k.endswith("sha256")} == subset["images"][key], key)
            check(f'href="{entry["path"]}"' in page, key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pixels", action="store_true", help="Also check luminance errors with NumPy, Pillow and SciPy")
    args = parser.parse_args()
    report = json.loads((ROOT / "results.json").read_text(encoding="utf-8"))
    records = load_records()
    check(report["timings"] == summarize(records), "timing summary mismatch")
    extras(report, records)
    for scene in SCENES:
        data = report["frames"][scene]
        check(set(data["images"]) == {f"{e}-{s}" for e in ("old", "neo", "cycles") for s in (12, 128, 512)}, scene)
        for row in data["images"].values():
            check(hashlib.sha256((ROOT / row["path"]).read_bytes()).hexdigest() == row["sha256"], row["path"])
        if args.pixels:
            pixels(scene, data, records)
    check(set(report["glb_sha256"]) == set(SCRIPTS), "script names")
    for name, expected in report["glb_sha256"].items():
        for prefix in (f"bpy/{name}/old/", f"bpy/{name}/neo/", f"individual/{name}/"):
            check(all(row["file_sha256"] == expected for k, row in records.items() if k.startswith(prefix)), prefix)
    for i in range(12):
        digests = records[f"pack/{i}"]["file_sha256"].split("|")
        check(digests == [report["glb_sha256"][s] for s in SCRIPTS], "batch output")
    print(f"Verified {len(records)} rows, 27 PNGs and six native GLB digests" + (" including pixel metrics" if args.pixels else ""))


if __name__ == "__main__":
    main()
