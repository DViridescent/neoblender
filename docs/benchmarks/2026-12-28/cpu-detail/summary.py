"""Recalculate headline statistics from the CSV files in this directory."""
import csv
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

HERE = Path(__file__).resolve().parent


def read(name):
    with (HERE / name).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def group(rows, *fields):
    table = defaultdict(list)
    for row in rows:
        table[tuple(row[key] for key in fields)].append(row)
    return table


def score(rows, key, test, field, aggregate=mean):
    return aggregate(float(r[field]) for r in rows if r[key] == test)


def pair(rows, field, aggregate=mean):
    old, new = (score(rows, "version", side, field, aggregate) for side in ("before", "after"))
    return f"{old:.4f} -> {new:.4f} ({(new / old - 1) * 100:+.2f}%)"


def image_quality():
    rows = read("quality.csv")
    assert len(rows) == 72
    by_camera = group([r for r in rows if r["holdout"] == "1"], "transport", "spp")
    for label, cases in by_camera.items():
        assert len(cases) == 12
        for region in ("leather", "hp", "full"):
            a, b, c = [score(cases, "engine", engine, region) for engine in ("before", "after", "cycles")]
            print(*label, region, f"{a:.4f} -> {b:.4f} ({(b / a - 1) * 100:+.2f}%), Cycles {c:.4f}")
    auto = read("auto-filter.csv")
    assert {r["frame"] for r in auto} == {"4", "20", "21", "35", "52", "60"} and len(auto) == 6
    for r in auto:
        assert r["auto_png"] == r["quality_png"] and r["unequal_pixels"] == "0"
        assert r["automatic"] == r["explicit"] == "oidn-quality"
    print("Identical CPU auto/quality pairs", len(auto))
    controls = read("controls.csv")
    assert len(controls) == 43
    for name, cases in group(controls, "scene", "variant").items():
        if name[1] != "cycles12":
            print(*name, pair(cases, "full"))


def motion():
    rows = read("temporal.csv")
    holdout = [r for r in rows if r["region"] == "frame" and r["start"] != "46"]
    for (mode,), cases in group(holdout, "mode").items():
        assert len(cases) == 8
        for field in ("temporal", "rmse", "quiet", "high_change", "slope"):
            print(mode, field, pair(cases, field))
    for (mode, region), cases in group(rows, "mode", "region").items():
        if region in ("silver", "teal"):
            check = [r for r in cases if r["start"] == "46"]
            verify = [r for r in cases if r["start"] != "46"]
            print(mode, region, "46-51", pair(check, "temporal"), "other shots", pair(verify, "temporal"))
    for fields, cases in group(rows, "scene", "start", "mode", "region").items():
        if score(cases, "version", "after", "temporal") > score(cases, "version", "before", "temporal"):
            print("Temporal regression", *fields, pair(cases, "temporal"))


def replays():
    captures = {(r["scene"], r["start"], r["version"]): r["sha256"] for r in read("recordings.csv")}
    rows = read("clip-time.csv")
    assert len(rows) == 12
    groups = group(rows, "scene", "start", "run")
    assert len(groups) == 6
    for row in rows:
        assert row["mp4_sha256"] == captures[row["scene"], row["start"], "prev-" + row["version"]]
    for field in ("temporal_ms", "wall_ms"):
        costs = []
        for pair_rows in groups.values():
            a, b = [score(pair_rows, "version", v, field) for v in ("before", "after")]
            costs.append((b / a - 1, (b - a) / 6))
        print("Clip", field, "paired", f"{100 * median(c[0] for c in costs):+.2f}%",
              f"{median(c[1] for c in costs):+.3f} ms/frame")


def memory():
    rows = read("memory.csv")
    pairs = group(rows, "scene", "width", "height", "spp", "denoiser", "run")
    assert len(pairs) == 38
    for cases in pairs.values():
        assert len(cases) == 2 and {r["version"] for r in cases} == {"before", "after"}
        assert len({r["png_sha256"] for r in cases}) == 1
    print("Identical PNG pairs", len(pairs))
    for (height,), cases in group([r for r in rows if r["group"] == "bands"], "height").items():
        assert len(cases) == 24
        for field in ("peak_MiB", "denoise_ms", "wall_ms"):
            print(height, field, pair(cases, field, median))
            tests = group(cases, "scene", "run")
            ratios = []
            for sample in tests.values():
                old, new = [score(sample, "version", v, field) for v in ("before", "after")]
                ratios.append((new / old - 1) * 100)
            print("  median paired change", f"{median(ratios):+.2f}%", "increases", sum(v > 0 for v in ratios))


def workers():
    hashes = {}
    for name, repeats, counts in (("node", 6, ("1", "2", "4")), ("chrome", 2, ("1", "4"))):
        for key, rows in group(read(name + ".csv"), "scene", "width", "spp").items():
            assert len(rows) == repeats * len(counts)
            assert {row["rgba_sha256"] for row in rows} == {hashes.setdefault(key, rows[0]["rgba_sha256"])}
            total = [score(rows, "workers", n, "total_ms", median) for n in counts]
            print(name, *key, *(round(n, 1) for n in total), f"ms {total[0]/total[-1]:.3f}x")
            if name == "chrome":
                print("  pool creation", median(float(r["pool_ms"]) for r in rows), "ms")
    for key, rows in group(read("one-shot.csv"), "scene", "width", "spp").items():
        assert len(rows) == 8 and {row["rgba_sha256"] for row in rows} == {hashes[key]}
        assert len(group(rows, "batch", "run", "workers")) == 8
        one, four = [score(rows, "workers", n, "total_ms", median) for n in ("1", "4")]
        print("One-shot", *key, f"{one:.1f} -> {four:.1f} ms {one/four:.2f}x")
    ram = read("worker-memory.csv")
    assert len({r["rgba_sha256"] for r in ram}) == 1
    for key, rows in group(ram, "build", "workers").items():
        assert len(rows) == 3
        print(*key, median(float(r["peak_MiB"]) for r in rows), "MiB")


if __name__ == "__main__":
    image_quality()
    motion()
    replays()
    memory()
    workers()
