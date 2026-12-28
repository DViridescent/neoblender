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
        if cap != "512" and engine != "fast":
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
        for ref, target in (("own", "neo" if engine == "fast" else engine), ("fixed", "old"), ("common", "cycles")):
            delta = img - images[target + "-512"]
            near(rmse(delta), row[ref])
            high = np.abs(delta - gaussian_filter(delta, 1, mode="reflect", truncate=3))
            details = row["details" if ref == "own" else ref + "_details"]
            for region, (x, y, end_x, end_y) in info["regions"].items():
                near(float(100 * np.mean(high[y:end_y, x:end_x] > 10)), details[region])


def verify_web_pixels(folder, preview, report):
    """The Web viewer links lossless captures and original CPU references."""
    import numpy as np
    from PIL import Image
    from scipy.ndimage import gaussian_filter

    def luma(rgba):
        rgb = rgba.astype(np.float32)
        return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]

    def read(path):
        with Image.open(path) as image:
            check(image.size == (800, 600), path)
            return np.asarray(image.convert("RGBA"))

    refs = {}
    for r in preview:
        scene = r["scene"]
        prefix = f"{scene}-{r['frame']}"
        if prefix not in refs:
            ref = folder / f"{prefix}-ref.png"
            check(hashlib.sha256(ref.read_bytes()).hexdigest() == r["ref_sha"], ref)
            refs[prefix] = luma(read(ref))
        path = folder / f"{prefix}-{r['version']}-{r['mode']}.png"
        rgba = read(path)
        check(hashlib.sha256(rgba.tobytes()).hexdigest() == r["rgba_sha"], path)
        delta = luma(rgba) - refs[prefix]
        high = np.abs(delta - gaussian_filter(delta, 1, mode="reflect", truncate=3))
        values = {
            "luma": np.mean(delta * delta, dtype=np.float64) ** 0.5,
            "hf": np.mean(high * high, dtype=np.float64) ** 0.5,
            "abs_error_p95": np.percentile(np.abs(delta), 95),
        }
        windows = report["frames"][scene]["regions"].values()
        for index, (x, y, right, bottom) in enumerate(windows, 1):
            values[f"local_{index}"] = 100 * np.mean(high[y:bottom, x:right] > 10)
        for field, value in values.items():
            check(abs(float(value) - float(r[field])) < 1e-4, (path, field, value))


def check_preview_runs(log, trials, preview):
    check(len(trials) == 24, log)
    labels = {"a9b60493": "before", "7df3726b": "after"} if log == "wasm-time.csv" else {
        "before": "before", "after": "after"
    }
    for scene in SCENES:
        frame = "30" if scene == "relay" else "20"
        for repeat in range(4):
            pair = [r for r in trials if r["scene"] == scene and int(r["round"]) == repeat]
            check(sorted(int(r["place"]) for r in pair) == [0, 1], (log, scene, repeat))
        for name, version in labels.items():
            rows = [r for r in trials if r["scene"] == scene and r["version"] == name]
            expected = {r["mode"]: r["rgba_sha"] for r in preview if r["scene"] == scene
                        and r["version"] == version and r["frame"] == frame}
            check(sorted(int(r["round"]) for r in rows) == list(range(4)), (log, scene))
            check(sorted(r["place"] for r in rows) == ["0", "0", "1", "1"], (log, "order"))
            for row in rows:
                check(row["frame"] == frame and row["samples"] == "12", (log, "settings"))
                check(row["rgba_sha256"] == expected["guided"], (log, scene, version, "guided"))
                if log != "wasm-time.csv":
                    check(row["raw_sha256"] == expected["raw"], (log, scene, version, "raw"))
                for field in ("trace_ms", "display_ms"):
                    ms = float(row[field])
                    check(math.isfinite(ms) and ms > 0, (log, field))


def follow_up(report, table, motion_dir, web_dir):
    """Cross-check the additional runs independently of the original timing table."""
    low = table("low-memory.csv")
    films = table("animation.csv")
    frames = table("animation-frames.csv")
    preview = table("wasm.csv")
    check([len(t) for t in (low, films, frames, preview)] == [54, 8, 48, 24], "follow-up count")

    def number(v):
        x = float(v)
        check(math.isfinite(x) and x > 0, v)
        return x

    def close(a, b):
        check(abs(float(a) - float(b)) < 1e-5, (a, b))

    def pooled(values):
        return math.sqrt(sum(number(x) ** 2 for x in values) / len(values))

    adjacent = {Path(r["source"]).stem.split("-")[0]: r["reference_sha256"]
                for r in table("validation.csv") if r["group"] == "adjacent"}
    for scene in SCENES:
        images = report["frames"][scene]["images"]
        for mode, name in (("old", "old-12"), ("fast", "fast-12"), ("auto", "neo-12")):
            runs = [r for r in low if r["scene"] == scene and r["mode"] == mode]
            check(sorted(int(r["trial"]) for r in runs) == list(range(1, 7)), (scene, mode))
            check(len({r["sha256"] for r in runs}) == 1, "repeated still")
            check(runs[0]["sha256"] == images[name]["sha256"], name)
            close(runs[0]["fixed_rmse"], images[name]["fixed"])
            if mode != "old":
                summary = report["profiles"][scene]["fast" if mode == "fast" else "neo"]
                close(median(float(r["wall_ms"]) for r in runs), summary["ms"])
                close(median(float(r["peak_mib"]) for r in runs), summary["mib"])
            for field in ("wall_ms", "peak_mib", "fixed_rmse"):
                for row in runs:
                    number(row[field])
        frame = 30 if scene == "relay" else 20
        for source in ("before", "after"):
            for i, key in enumerate((images["old-512"]["sha256"], adjacent[scene])):
                pair = [r for r in preview if r["scene"] == scene and r["version"] == source
                        and int(r["frame"]) == frame + i]
                check(sorted(r["mode"] for r in pair) == ["guided", "raw"], (scene, source, i))
                check(all(r["ref_sha"] == key and r["samples"] == "12" for r in pair), "Web reference")
                for r in pair:
                    number(r["luma"])

    if web_dir:
        verify_web_pixels(web_dir, preview, report)
    for log in ("wasm-time.csv", "wasm-chrome.csv", "wasm-chrome-paired.csv", "wasm-paired.csv"):
        check_preview_runs(log, table(log), preview)

    check({r["clip"] for r in films} == {"shutter", "dolly", "focus", "temporal"}, "clips")
    check({r["version"] for r in films} == {"before", "after"}, "versions")
    check(len({(r["clip"], r["version"]) for r in films}) == len(films), "duplicate clip")
    refs = {}
    for film in films:
        kind, version = film["clip"], film["version"]
        sequence = sorted([r for r in frames if r["clip"] == kind and r["version"] == version],
                          key=lambda r: int(r["frame"]))
        check(len(sequence) == 6 and not sequence[0]["change_from_previous"], (kind, version))
        check([int(r["frame"]) for r in sequence] == list(range(int(film["first"]), int(film["last"]) + 1)), kind)
        close(pooled([r["luma_rmse"] for r in sequence]), film["luma"])
        close(pooled([r["change_from_previous"] for r in sequence[1:]]), film["change_rmse"])
        for i, row in enumerate(sequence):
            check(refs.setdefault((kind, i), row["reference_sha"]) == row["reference_sha"], "changed reference")
        if motion_dir:
            verify_sequence(sequence, motion_dir)


def verify_sequence(sequence, folder):
    import numpy as np
    from PIL import Image

    def luma(path, digest):
        check(hashlib.sha256(path.read_bytes()).hexdigest() == digest, path)
        with Image.open(path) as png:
            check(png.size == (800, 600), path)
            rgb = np.asarray(png.convert("RGB"), dtype=np.float32)
        return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]

    def verify_error(errors, recorded):
        check(abs(np.sqrt(np.mean(errors ** 2, dtype=np.float64)) - float(recorded)) < 1e-5, recorded)

    previous = None
    for index, row in enumerate(sequence):
        clip = row["clip"]
        version = {"before": "base", "after": "bounded"}[row["version"]]
        error = (luma(folder / f"{clip}-{version}-{index}.png", row["png_sha"])
                 - luma(folder / f"{clip}-ref-{index}.png", row["reference_sha"]))
        verify_error(error, row["luma_rmse"])
        if previous is not None:
            verify_error(error - previous, row["change_from_previous"])
        previous = error


def extras(report, records, motion_dir, web_dir):
    def table(name):
        with (ROOT / name).open(encoding="utf-8", newline="") as src:
            return list(csv.DictReader(src))

    follow_up(report, table, motion_dir, web_dir)
    holdouts = table("validation.csv")
    check(len(holdouts) == 17, "validation frames")
    for row in holdouts:
        check((ROOT.parents[2] / row["source"]).is_file(), row["source"])
        change = 100 * (1 - float(row["neo_rmse"]) / float(row["old_rmse"]))
        check(change > 0 and abs(change - float(row["error_reduction_pct"])) < 1e-5, row["source"])
    packs = table("batch-scale.csv")
    check(len(packs) == 10 and all(r["staging_left"] == "0" for r in packs), "batch cleanup")
    for count, ms in [(6, 58.8), (60, 300.0), (240, 1108.9)]:
        rows = [r for r in packs if int(r["scripts"]) == count and r["outcome"] == "success"]
        check(sorted(int(r["round"]) for r in rows) == [1, 2, 3], "pack size")
        check(all(int(r["glbs"]) == int(r["hash_matches"]) == count for r in rows), "pack hashes")
        check(round(median(float(r["wall_ms"]) for r in rows), 1) == ms, "pack median")
    check(any(r["outcome"] == "rollback" and r["scripts"] == "240"
              and r["glbs"] == r["hash_matches"] == "0" for r in packs), "last script rejection")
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
    check(data["profiles"] == report["profiles"], "Fast timings")
    for name, info in report["frames"].items():
        subset = data["frames"][name]
        check(subset["regions"] == info["regions"], name)
        for key, entry in info["images"].items():
            check({k: v for k, v in entry.items() if not k.endswith("sha256")} == subset["images"][key], key)
            check(f'href="{entry["path"]}"' in page, key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pixels", action="store_true", help="Also check luminance errors with NumPy, Pillow and SciPy")
    parser.add_argument("--motion-dir", type=Path, help="Recompute the 72-frame comparison from its PNG directory")
    parser.add_argument("--web-dir", type=Path, help="Verify 24 WebAssembly captures and six reference PNGs")
    args = parser.parse_args()
    report = json.loads((ROOT / "results.json").read_text(encoding="utf-8"))
    records = load_records()
    check(report["timings"] == summarize(records), "timing summary mismatch")
    extras(report, records, args.motion_dir, args.web_dir)
    for scene in SCENES:
        data = report["frames"][scene]
        expected = {f"{e}-{s}" for e in ("old", "neo", "cycles") for s in (12, 128, 512)}
        check(set(data["images"]) == expected | {"fast-12"}, scene)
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
    parts = [f"{len(records)} primary rows", "30 PNGs", "six GLB digests", "follow-up tables"]
    if args.pixels:
        parts.append("still-image metrics")
    if args.motion_dir:
        parts.append("72 motion PNGs with frame and transition metrics")
    if args.web_dir:
        parts.append("30 Web preview PNGs with RGBA and error checks")
    print("Verified " + ", ".join(parts))


if __name__ == "__main__":
    main()
