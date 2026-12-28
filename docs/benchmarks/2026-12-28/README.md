# CPU stills and Python exports on an M4 Pro

[简体中文](README.zh-CN.md) · [NeoBlender](../../../README.md) · **[Interactive comparison](https://gl5fzbtrkuaa4lhr-pg.agentspace.page/#en)** · [Run log](metrics.csv) · [Summary](results.json) · [Verification](verify.py)

A revised CPU light sampler and a clean-guide denoiser brought the three 12-sample renders **21–22% closer to the previous high-sample reference**. The biggest visible change is on the fan grille. [Zoom into the wire crossing](https://gl5fzbtrkuaa4lhr-pg.agentspace.page/#en/zephyr/12/old/6/1). In the same scripts-to-GLB workload, the new batch command exported six files in 58.3 ms, including startup.

## What changed

| Build | Measured work |
| :-- | :-- |
| [`a9b60493`](https://github.com/realDerekNee/neoblender/commit/a9b60493e397225aa682b0b86246660373831f54) | Main before these changes |
| [`75f38f83`](https://github.com/realDerekNee/neoblender/commit/75f38f83d8a037f7345d0d5b2fa4acdd7f698d93) | Matching CPython bytecode, rectangular light selection and CPU still filtering |
| [`ac1d0132`](https://github.com/realDerekNee/neoblender/commit/ac1d0132c0c857592231acd3921adb87376baa73) | Batched native GLBs and the 17-frame follow-up |
| [`0ab667da`](https://github.com/realDerekNee/neoblender/commit/0ab667daf44e66ec441daf485217f9d0565fb045) | CPU denoiser scratch for large frames |

All timings are local. The machine was a Mac mini M4 Pro, 64 GiB RAM, macOS 27.0.1, arm64, CPython 3.12.11 and Blender 5.3.0 build `02f0899d78e3`. We ran release binaries with four CPU render threads and no resident NeoBlender. The measurements started on December 28, 2026 UTC. They do not cover the GPU, browser or an entire animation.

## Inspect the renders

Both renderers used 800 × 600 RGB8 PNG, AgX at 0 EV, a zero-duration shutter, adaptive sampling at 0.01 with automatic minimum and CPU OIDN. NeoBlender used the same local AgX table in both builds. The old 12-sample default used Fast. The new default uses Balanced auxiliary filters and High colour. Cycles used High and Accurate throughout. At 128 we also explicitly selected High and Accurate in NeoBlender.

- **Seconds and MiB** are separate medians. Elapsed time covers launch through exit after the PNG write. Peak process RSS comes from macOS `wait4`. Six runs at 12 cover all six orders of the three programs. Three runs at 128 rotate the ordering. The sample count is a cap. Path counts and material implementations can differ.
- **Fixed** compares every image to the previous NeoBlender 512 reference. This keeps the target still when comparing old and new. **Own** compares to the corresponding engine and version. **Cycles** uses one common 512-sample Cycles reference and therefore also measures differences in scene conversion, colour and shading.
- Each score is the RMSE of display luma on a 0–255 scale with Rec.709 coefficients. Lower is closer. The reference seed is 51043. Both NeoBlender references have a 512 cap with adaptive sampling. Cycles used 512 fixed samples. Some noise remains in each reference.
- The last two columns are local high-frequency outlier rates against each engine's **own** reference. Subtract the reference luma, then subtract a Gaussian blur of that difference (σ = 1 px, radius 3, reflected border). Count the percentage with absolute residual above 10. These regions are unchanged from the [previous comparison](../2026-12-27/README.md). The viewer also lets you use a shared reference for both metrics.

### Amber · F20

[Scene](../../../examples/optics/amber-motion.nb) · [Zoom ×6](https://gl5fzbtrkuaa4lhr-pg.agentspace.page/#en/amber/12/old/6/0) · [Previous 512](../2026-12-27/images/amber-nr.png) · [New 512](images/amber-512.png) · [Cycles 512](../2026-12-27/images/amber-cr.png)

Previous, new and Cycles at a 12 spp cap, left to right.

<p><a href="../2026-12-27/images/amber-neo.png"><img src="../2026-12-27/images/amber-neo.png" width="32%" alt="Amber · previous · 12 spp"></a> <a href="images/amber-12.png"><img src="images/amber-12.png" width="32%" alt="Amber · new · 12 spp"></a> <a href="../2026-12-27/images/amber-cycles.png"><img src="../2026-12-27/images/amber-cycles.png" width="32%" alt="Amber · Cycles · 12 spp"></a></p>

| PNG | s | MiB | Fixed | Own | Cycles | White | Blue |
| :-- | --: | --: | --: | --: | --: | --: | --: |
| [Previous 12](../2026-12-27/images/amber-neo.png) | 1.94 | 225.7 | 3.371 | 3.371 | 3.422 | 4.76% | 1.67% |
| [New 12](images/amber-12.png) | 2.17 | 460.0 | 2.617 | 2.610 | 2.757 | 3.92% | 0.90% |
| [Cycles 12](../2026-12-27/images/amber-cycles.png) | 3.73 | 1082.6 | 2.956 | 2.772 | 2.772 | 6.67% | 2.70% |
| [Previous 128](../2026-12-27/images/amber-n128.png) | 18.53 | 528.2 | 1.633 | 1.633 | 1.873 | 2.33% | 0.51% |
| [New 128](images/amber-128.png) | 18.25 | 526.5 | 1.513 | 1.493 | 1.768 | 2.65% | 0.47% |
| [Cycles 128](../2026-12-27/images/amber-c128.png) | 28.88 | 1082.4 | 1.872 | 1.552 | 1.552 | 2.96% | 0.68% |

### Zephyr · F20

[Scene](../../../examples/optics/zephyr-motion.nb) · [Zoom ×6](https://gl5fzbtrkuaa4lhr-pg.agentspace.page/#en/zephyr/12/old/6/0) · [Previous 512](../2026-12-27/images/zephyr-nr.png) · [New 512](images/zephyr-512.png) · [Cycles 512](../2026-12-27/images/zephyr-cr.png)

Previous, new and Cycles at a 12 spp cap, left to right.

<p><a href="../2026-12-27/images/zephyr-neo.png"><img src="../2026-12-27/images/zephyr-neo.png" width="32%" alt="Zephyr · previous · 12 spp"></a> <a href="images/zephyr-12.png"><img src="images/zephyr-12.png" width="32%" alt="Zephyr · new · 12 spp"></a> <a href="../2026-12-27/images/zephyr-cycles.png"><img src="../2026-12-27/images/zephyr-cycles.png" width="32%" alt="Zephyr · Cycles · 12 spp"></a></p>

| PNG | s | MiB | Fixed | Own | Cycles | Rim | Grille |
| :-- | --: | --: | --: | --: | --: | --: | --: |
| [Previous 12](../2026-12-27/images/zephyr-neo.png) | 1.64 | 227.3 | 3.593 | 3.593 | 3.810 | 17.99% | 10.95% |
| [New 12](images/zephyr-12.png) | 1.86 | 457.9 | 2.824 | 2.767 | 3.058 | 13.17% | 7.16% |
| [Cycles 12](../2026-12-27/images/zephyr-cycles.png) | 3.31 | 1073.7 | 3.143 | 2.918 | 2.918 | 12.58% | 7.79% |
| [Previous 128](../2026-12-27/images/zephyr-n128.png) | 13.32 | 526.6 | 1.968 | 1.968 | 2.251 | 5.08% | 4.75% |
| [New 128](images/zephyr-128.png) | 13.11 | 525.0 | 1.840 | 1.694 | 2.134 | 3.26% | 3.27% |
| [Cycles 128](../2026-12-27/images/zephyr-c128.png) | 21.81 | 1073.2 | 2.274 | 1.872 | 1.872 | 7.17% | 4.58% |

### Relay · F30

[Scene](../../../examples/optics/relay-motion.nb) · [Zoom ×6](https://gl5fzbtrkuaa4lhr-pg.agentspace.page/#en/relay/12/old/6/0) · [Previous 512](../2026-12-27/images/relay-nr.png) · [New 512](images/relay-512.png) · [Cycles 512](../2026-12-27/images/relay-cr.png)

Previous, new and Cycles at a 12 spp cap, left to right.

<p><a href="../2026-12-27/images/relay-neo.png"><img src="../2026-12-27/images/relay-neo.png" width="32%" alt="Relay · previous · 12 spp"></a> <a href="images/relay-12.png"><img src="images/relay-12.png" width="32%" alt="Relay · new · 12 spp"></a> <a href="../2026-12-27/images/relay-cycles.png"><img src="../2026-12-27/images/relay-cycles.png" width="32%" alt="Relay · Cycles · 12 spp"></a></p>

| PNG | s | MiB | Fixed | Own | Cycles | Crest | Grooves |
| :-- | --: | --: | --: | --: | --: | --: | --: |
| [Previous 12](../2026-12-27/images/relay-neo.png) | 1.37 | 230.4 | 2.510 | 2.510 | 2.567 | 0.97% | 0.00% |
| [New 12](images/relay-12.png) | 1.54 | 464.4 | 1.949 | 1.921 | 2.017 | 0.16% | 0.00% |
| [Cycles 12](../2026-12-27/images/relay-cycles.png) | 3.30 | 1080.3 | 2.128 | 2.090 | 2.090 | 0.32% | 0.00% |
| [Previous 128](../2026-12-27/images/relay-n128.png) | 13.25 | 537.0 | 1.074 | 1.074 | 1.157 | 0.16% | 0.00% |
| [New 128](images/relay-128.png) | 13.37 | 533.0 | 0.998 | 0.889 | 1.087 | 0.05% | 0.00% |
| [Cycles 128](../2026-12-27/images/relay-c128.png) | 24.19 | 1079.8 | 1.212 | 1.051 | 1.051 | 0.05% | 0.00% |

### Where the changes help

At 12 the fixed-reference error fell 21.4–22.4%. The same target puts Zephyr’s grille outliers at 10.95% → 7.16% and the gold rim at 17.99% → 13.95%. On these frames the new defaults add 172–235 ms and 231–234 MiB of peak RSS. Set `NB_OIDN_QUALITY=fast` to keep the lighter denoiser. The CPU sampler still applies. The default guide filters are for standalone CPU stills at 12–64 samples with 65,536–2,097,152 pixels when CPU OIDN is available. [Selection rules](../../CPU_RENDERING.md)

Relative to the common Cycles target, the new 12-sample images have lower luma error in Amber and Relay. Zephyr remains 4.8% higher. At 128 the fixed-target error improved 6.5–7.4%, but on the common Cycles target NeoBlender trails by 3.4–14.0%. Some small features also get worse. Amber’s white glint had one more outlier pixel at 128 with the fixed target (2.33% → 2.43%). The percentage alone cannot measure how sharp an edge looks.

[17 more frames](validation.csv) compare both versions at 12 against the same older 256-sample CPU High reference per case, seed 51043. Three are the next frames of these shots at 800 × 600. Another 14 cover examples and gallery scenes at 400 × 300, including glass, an interior and the armillary. Luma error fell 7.3–24.3%, median 17.1%. These are single-image checks without Cycles timings. Some example scenes also informed development.

## Scratch memory on large images

Zephyr F20 at 12 samples. This comparison isolates the scratch limit in CPU OIDN, using `ac1d0132` and `0ab667da`. The 4K default selects Fast on both sides. High uses `NB_DENOISER=quality`. The PNG output is byte-identical within each row across the repeats. A filter gets a scratch budget, and process memory also includes film, geometry and other buffers. [16 runs](memory.csv)

| Resolution · profile | Runs per build | Before → after · MiB | Before → after · seconds |
| :-- | --: | --: | --: |
| 1920 × 1080 · High | 3 | 1,702 → 1,107 | 8.81 → 8.88 |
| 3840 × 2160 · High | 3 | 3,807 → 1,921 | 34.87 → 36.12 |
| 3840 × 2160 · Auto | 2 | 2,090 → 1,540 | 29.02 → 30.17 |

## Six Python scripts to GLB

Each row compares one trusted script. The previous and new native commands both use `bpy --native-only`. Fresh-process figures include launch and export. Resident Blender timings cover Python execution through GLB output inside an existing process. We ran each program four times. For resident Blender, four sessions each ran a warm-up and two measured rounds with reversed script order. The table uses the median of eight measured runs. Different engines can produce different triangles, materials and file sizes. We check byte equality between the native builds only.

| Script · ms | Previous | New | Blender fresh | Blender resident |
| :-- | --: | --: | --: | --: |
| [cube](../2026-12-27/inputs/cube.py) | 50.7 | 30.7 | 672.8 | 22.1 |
| [hs01_plate_holes](../2026-12-27/inputs/hs01_plate_holes.py) | 51.5 | 32.6 | 870.5 | 221.7 |
| [hs02_rounded_block](../2026-12-27/inputs/hs02_rounded_block.py) | 52.1 | 29.1 | 674.3 | 23.8 |
| [ml01_product_shot](../2026-12-27/inputs/ml01_product_shot.py) | 51.0 | 31.3 | 678.3 | 34.7 |
| [sc02_shelf_align](../2026-12-27/inputs/sc02_shelf_align.py) | 54.6 | 30.7 | 676.8 | 26.8 |
| [sc05_snowman](../2026-12-27/inputs/sc05_snowman.py) | 54.0 | 32.5 | 710.4 | 54.9 |

Batch mode uses the same native geometry and GLB readback. On Unix the loader forks one fresh child per script so a change to one script’s Python modules cannot affect the next. On other platforms the CLI starts an interpreter per script. Use a new destination. [Compatibility and failure handling](../../BPY_COMPAT.md)

- Twelve alternating runs of the batch and six individual exports on `ac1d0132` took **58.30 ms and 196.55 ms** respectively, a **3.37×** throughput gain. Both workflows included `--json`. The sum of in-process Blender times per measured six-script round had a median of 384.51 ms. The older and newer native GLBs and every batch entry matched byte for byte across [four Python versions](interpreters.csv).
- **First launch matters.** We retained the initial 3,245.74 ms batch in the median. The CLI reported 70.18 ms of work for it. The remaining 11 batches took 53–71 ms. In a separate [six-copy experiment](startup.csv), medians for the first and second batch per fresh copy were 171 and 57 ms. The delay outside the CLI timer has no confirmed cause. A fresh process can benefit from OS caches.
- [metrics.csv](metrics.csv) contains 247 launched commands and 72 in-process observations including 24 warm-ups. The six-process totals sum the wall times of separate commands within each round. The batch digest list uses the script order in the table. Peak RSS is per process, so it does not sum memory across a process tree.

## Reproduce

Keep the two dated benchmark directories together. Verification by hash uses Python 3. Add NumPy, Pillow and SciPy for the image measurements. The static [comparison](compare.html) works offline if you open its HTML from the local clone. [The previous comparison](../2026-12-27/README.md) includes the earlier sample sweep and the Blender scene preparation commands. All Cycles and previous-build test images reused here matched the archived decoded RGB in fresh runs. The Cycles reference images come from that archive.

Run the following from the repository root with a release build on PATH, CPU OIDN and the same Blender AgX table available. Use different output directories when changing builds. Set `name` to `zephyr` at frame 20 or `relay` at 30 for the other shots.

```bash
suite=docs/benchmarks/2026-12-28
inputs=docs/benchmarks/2026-12-27/inputs
python3 "$suite/verify.py" --pixels
export RAYON_NUM_THREADS=4 OIDN_NUM_THREADS=4 NEOBLENDER_DAEMON=0
export NB_DISABLE_METAL=1 NB_DEVICE=cpu NB_OIDN_DEVICE=cpu
unset NB_DENOISER NB_OIDN_QUALITY NB_OIDN_PREFILTER NB_ADAPTIVE
out="$(mktemp -d)"
name=amber
frame=20
scene="examples/optics/$name-motion.nb"
time neoblender eval "$scene" --device cpu --frame "$frame" -s 12 --pathtrace "$out/default.png" --json
time env NB_DENOISER=quality neoblender eval "$scene" --device cpu --frame "$frame" -s 128 --pathtrace "$out/high.png" --json
NB_DENOISER=quality neoblender eval "$scene" --device cpu --frame "$frame" -s 512 --seed 51043 --pathtrace "$out/reference.png" --json
time neoblender bpy --batch "$out/models" "$inputs"/*.py --json
time env NB_DENOISER=quality neoblender eval examples/optics/zephyr-motion.nb --device cpu --frame 20 -s 12 -W 3840 -H 2160 --pathtrace "$out/uhd.png" --json
```

For Cycles, use the [same control script](../2026-12-27/cycles_control.py) and the commands below with Blender 5.3.0 on PATH. Prepare once, then time fresh launches. The conversion is outside the measured interval.

```bash
tool="$PWD/docs/benchmarks/2026-12-27/cycles_control.py"
export NEOBLENDER_BLENDER="$(command -v blender)"
blend=(blender --background --offline-mode --factory-startup --disable-autoexec --threads 4)
NEOBLENDER_BLENDER_MODE=oneshot neoblender eval "$scene" --device cpu --frame 20 -W 960 -H 600 --out "$out/bridge.blend" --json
"${blend[@]}" --python-exit-code 1 --python "$tool" -- prepare "$name" "$out"
for cap in 12 128 512; do
  time "${blend[@]}" "$out/shot.blend" --python-exit-code 1 --python "$tool" -- render "$name" "$out" "$cap"
done
```
