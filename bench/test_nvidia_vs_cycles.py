"""Offline checks for the NVIDIA timing and quality report. Run from bench/ with unittest."""

import copy
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

import nvidia_vs_cycles as nv
import nvidia_stills as stills


class NvidiaReportTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        # Mock the image scorer. No renderer or GPU is required to check report logic.
        self.grades = {}
        for name, psnr, ssim in [("low", 52., .8), ("soft", 45., .99), ("match", 50., .95),
                                  ("better", 51., .96), ("target", 50., .95)]:
            f = self.out / name
            f.write_text(name)
            self.grades[f] = dict(psnr=psnr, ssim=ssim)
        fixed = dict(scene="scene", w=20, h=12, spp=64, warm_with_png_ms=300.)
        cy = dict(fixed, device="OPTIX", gpus=["GPU"], blender="5.3", persistent=True,
                  adaptive=True, threshold=.01, adaptive_min=0, dither=0, denoise_gpu=True,
                  denoiser="OPTIX", png=self.out / "target")
        ref = dict(cy, adaptive=False, denoise_gpu=False, denoiser="NONE", spp=2048)
        nb = dict(fixed, device="optix", denoiser="optix", denoise=True, glass_samples=0)
        caps = [(12, 20., "low"), (32, 30., "soft"), (64, 120., "better"), (96, 100., "match")]
        self.data = {"ref": ref, "cyc_optix": [cy], "nb_optix_a0.01": [
            dict(nb, spp=n, warm_with_png_ms=ms, png=self.out / name) for n, ms, name in caps
        ]}

    def report(self, data):
        with patch.object(nv, "metrics", side_effect=lambda img, ref: self.grades[img]):
            nv.png_report(self.out, {"scene": data}, ["scene"], 64)
        with (self.out / "matched.csv").open() as f:
            return next(csv.DictReader(f))

    def test_still_sweep_requires_real_optix_and_a_fresh_frame(self):
        row = self.data["nb_optix_a0.01"][2] | {"warm_ms": 14.0}

        def run(cmd, env, **kwargs):
            self.assertEqual(env["BENCH_REQUIRE_GPU"], "1")
            self.assertEqual(env["BENCH_PNG_TIMING"], "0")
            if output:
                (Path(cmd[-1]) / "scene_64spp.png").write_bytes(b"frame")
            return CompletedProcess(cmd, 0, json.dumps(row, default=str))

        args = (Path("gpu_bench"), Path("scene.nb"), 20, 12, (64,), self.out)
        with patch.object(stills.subprocess, "run", side_effect=run):
            output = True
            self.assertEqual(len(stills.measure(*args)[0]["sha"]), 64)
            output = False
            with self.assertRaises(FileNotFoundError):
                stills.measure(*args)
            row["device"] = "cpu"
            with self.assertRaises(ValueError):
                stills.measure(*args)

    def test_fastest_actual_hit_and_blank_miss(self):
        row = self.report(self.data)
        self.assertEqual((row["nb_spp"], row["nb_ms"], row["ratio"]), ("96", "100.0", "3.0"))
        with (self.out / "optix-pairs.csv").open() as f:
            pair, = csv.DictReader(f)
            self.assertEqual((pair["spp"], pair["ratio"]), ("64", "2.5"))
        self.grades[self.out / "target"]["psnr"] = 52.
        row = self.report(self.data)
        self.assertTrue(all(not row[k] for k in ("ratio", "nb_spp", "nb_ms", "nb_db", "nb_ssim")))

    def test_rejects_incompatible_measurements(self):
        for stage, fields in {
            "ref": dict(denoiser="OPTIX", adaptive=True, spp=64, dither=1, gpus=["A", "B"]),
            "cyc_optix": dict(adaptive=False, threshold=.025, adaptive_min=1, persistent=False,
                              denoise_gpu=False, gpus=["another"], blender="4.5", dither=1),
            "nb_optix_a0.01": dict(device="cpu", w=10, glass_samples=1, denoise=False, spp=64,
                                   denoiser="oidn-cuda", warm_with_png_ms=float("nan")),
        }.items():
            for key, value in fields.items():
                with self.subTest(stage=stage, key=key):
                    data = copy.deepcopy(self.data)
                    row = data[stage] if stage == "ref" else data[stage][0]
                    row[key] = value
                    with self.assertRaises(ValueError):
                        self.report(data)

    def test_rejects_a_partial_movie_or_fallback_filter(self):
        cmd = ["gpu_bench", "anim", "scene.nb", 20, 12, 64, self.out]
        row = dict(scene="scene", w=20, h=12, spp=64, denoiser="optix", frames=61,
                   used_gpu=True, cpu_frames=0, single_frame_gpu_frames=0, optix_frames=61)
        with patch.object(nv, "sh", return_value=json.dumps(row)):
            self.assertEqual(nv.nvidia(cmd, {}), [row])
        for key, val in dict(cpu_frames=1, single_frame_gpu_frames=1, optix_frames=60,
                             denoiser="oidn-cuda", w=21, scene="other").items():
            with patch.object(nv, "sh", return_value=json.dumps({**row, key: val})):
                with self.subTest(key=key), self.assertRaises(RuntimeError):
                    nv.nvidia(cmd, {})


if __name__ == "__main__":
    unittest.main()
