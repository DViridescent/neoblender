# NVIDIA GPU backend (OptiX + CUDA)

[Compare six scenes on Blackwell](https://nrf66y55xqjadgzv-pg.agentspace.page/#en/glass/compare) · [Results, image checks and repeatable commands](benchmarks/2026-12-28-nvidia/README.md)

With `--features cuda`, OptiX traces rays on the RT cores and CUDA kernels shade the hits. Supported jobs
can keep denoising, temporal filtering and the display transform on the GPU. The CPU, Metal and NVIDIA
backends use the same scene representation and sample sequences. Agreement depends on the scene and
filter. See [CPU parity checks](benchmarks/2026-12-28-nvidia/validation.txt) for examples.

## Build

Install the CUDA toolkit (tested with 13.4) and OptiX 9.0 headers. For example, clone
[optix-dev](https://github.com/NVIDIA/optix-dev/tree/v9.0.0) at tag `v9.0.0` into `$HOME/optix-dev`.

```bash
export CUDA_PATH=/usr/local/cuda OPTIX_ROOT=$HOME/optix-dev
cargo build --release -p neoblender-cli --features cuda --bin neoblender
```

The build compiles the OptiX programs to PTX and the CUDA kernels to fat binaries. The default
`HB_CUDA_ARCH=compute_75` covers Turing and newer hardware. The build asks `nvcc --list-gpu-code`
which of SM 75, 86, 89 and 120 it can compile. It includes supported targets and PTX so the driver
can compile for other devices. An older toolkit without SM 120 can still build the other targets.
Set `NB_CUDA_SASS=120` for a targeted Blackwell build on a supporting toolkit, or use an empty
`NB_CUDA_SASS` to keep only PTX. The OptiX driver still compiles and caches its own programs.

A build without the toolkit or headers can succeed using a stub. The NVIDIA driver and OptiX are loaded
at run time. Check `neoblender doctor --json` and run the following smoke test on the actual card.
It requires Python 3.10+ and no Python packages. It fails if tracing or filtering leaves OptiX.

```bash
cargo build --release --locked -p neoblender-render --features cuda --example gpu_bench
python3 bench/nvidia_stills.py > quick.csv
python3 bench/nvidia_stills.py --suite all --trials 3 > full.csv
```

The quick test measures glass, the turntable and the arm at 1080p with a 64 spp cap. The full run adds
six scenes, multiple caps and a five-scene 4K subset. It measures a warm process and excludes PNG output.
Keep the Blender path or AgX LUT consistent for comparisons. See the
[three-build procedure](benchmarks/2026-12-28-nvidia/README.md#reproduce) to check for image drift.

## Use

Use `--device gpu` to request the GPU tracer. The default `auto` can select CPU depending on the build,
hardware and scene. Check the actual device in the result. The following variables affect NVIDIA rendering.

| Variable | Effect |
|---|---|
| `HB_DEVICE=cpu` | force the CPU tracer |
| `HB_CUDA_DEVICE=<n>` | CUDA device ordinal |
| `HB_DENOISER=optix` (default) / `oidn` / `atrous` / `none` | GPU OptiX AOV denoiser, OIDN 2.x on the CUDA device (needs its CUDA module, e.g. Blender's `lib/libOpenImageDenoise.so.2`: `HB_OIDN_LIB`, else found next to `NEOBLENDER_BLENDER`), CPU A-Trous, off |
| `NB_ADAPTIVE=off` / `<threshold>` / `auto`, `NB_ADAPTIVE_MIN=<n>` | adaptive sampling (Cycles' criterion, `src/adaptive.rs`; on by default for denoised stills, noise threshold 0.01) |
| `NB_WF_PATHS` / `HB_WF_MAX_PATHS` | Target paths per launch and host-side ceiling, respectively. Both default to 16,777,216. Batches cover at least one whole frame. |
| `HB_OIDN_PREFILTER=1` | OIDN: denoise albedo / normal first (Cycles' "accurate" prefilter) |
| `HB_CUDA_WAVEFRONT=0` | megakernel instead of the wavefront pipeline (diagnostic) |
| `HB_GPU_DISPLAY=0` | display transform on the CPU instead of the GPU |
| `HB_DEBUG=1`, `HB_CUDA_DEBUG=1` | timings (also of the one-time setup: driver, context, OptiX, pipelines, denoiser); OptiX compile log, register and stack statistics |

**On a memory-limited GPU**, try `NB_WF_PATHS=4194304` in a fresh process. On one RTX PRO 6000, three
1080p scenes at 16 spp and OptiX denoising used 1,658–1,662 MiB instead of 3,874–4,128 MiB at the
default setting. The smaller batches cost 13–15% more time. At 4K the target is smaller than a single
frame, so the batch still includes 8,294,400 paths. The largest observed channel difference was 1/255.
The numbers include driver, scene and filter allocations. Treat them as [sampled peaks](benchmarks/2026-12-28-nvidia/batch.csv)
on that configuration. Scene complexity and display memory can change the required headroom.

The AgX display transform uses Blender's `AgX_Base_sRGB.cube` LUT when it can find a Blender install
(`NEOBLENDER_BLENDER`, `HB_AGX_LUT`, or the usual locations), as on the CPU.

## Layout

- `src/cuda/nb_device.h` — shading shared by both CUDA modules: sampler, procedural textures, Principled closure
  (five fixed register-resident lobe slots), lights, world, volumes, `shade_step` (one path segment, NEE shadow rays
  returned as requests).
- `src/cuda/nb_pt.cu` — OptiX programs: `__raygen__wf_intersect` / `__raygen__wf_shadow` (wavefront steps),
  `__raygen__render` (megakernel), `__raygen__guides` (ideal-specular denoiser guides), closest-hit / any-hit / miss.
  Feature switches (alpha transparency, volume, transmission) are bound at module compile time.
- `src/cuda/nb_wf.cu` — CUDA wavefront kernels (`wf_shade`, which starts bounce 0 from the recomputed camera ray,
  `wf_resolve`, warp-aggregated queue compaction), adaptive-sampling check / dilate kernels, resolve, GPU display
  transform; compiled once per feature combination plus once as the extended kernels (variant 8: image maps,
  camera background, three.js source-light replay, depth fog).
- `src/cuda/nb_host.cpp` — host shim: driver / OptiX loading, pipelines, acceleration structures (refit + periodic
  rebuild for animation sessions), launches, OptiX and OIDN denoisers.
- `src/cuda_pt.rs` — Rust side: packs the same records as `metal_pt.rs`, scene cache, animation session.

## Scene features

Supported inputs include DSL, bpy and captured three.js scenes with image maps (base /
roughness / metalness / emission / AO / normal / alpha, cutout and blend), camera background colour or image,
source-light replay (ambient, camera-only emission, direct-only rough surfaces), depth fog and physical `thickness`.
The capture features run in one extended kernel variant so the DSL kernels keep their register budget. The first
render that needs a new OptiX pipeline variant compiles it once (about 0.25 s, plus about 1.3 s for the guide pass of
scenes with glass or mirrors); OptiX caches the result on disk. The CUDA kernels include machine code for the available build targets.

Local volumes and additional volume bounces require another backend. Unsupported visibility settings
also fail the CUDA check. For moving emissive meshes the resident animation session now refreshes
the light sampling tables and the reverse mapping on each relevant pose. In benchmark mode use
`BENCH_REQUIRE_GPU=1` to reject CPU fallback and independent GPU frames. Check `optix_frames`
against `frames` for NVIDIA runs.

## Buffer usage

At full capacity, opaque guided paths with no volume use 200 bytes each, about 3.125 GiB for path
records alone. The shadow queue needs a second slot only with volumes. Only alpha paths store
extra origin and skip information. The hit queue follows compacted path order. After final resolve
the OptiX filter borrows retired wavefront allocations for the input, output and scratch images.
Accumulation, history and persistent filter state remain separate. `HB_WF_STATS=1` reports capacity
and bounce counts and introduces synchronization, so turn it off for timing.

## Earlier profiling notes

- Avoid partial stores into the path records: on the RTX PRO 6000 (ECC on) a 12-byte store into a 16-byte AOV
  record made the first bounces of the shading kernel up to 50% slower. Write whole 16-byte lanes.
- Bounce 0 has no camera-ray pass: the intersect kernel builds the camera ray from the path id and stores only the
  32-byte ray it traced; the shade kernel rebuilds the sampler and state and shades that exact ray (both kernels are
  compiled separately, so recomputing the ray there could round differently).
- 16M paths per batch keep the late bounces' queues full (13-17% faster than 4M at 128 spp; 32M adds ~3%).
- Keep long, rarely run helpers out of `wf_shade` (`NB_COLD`: contact partner lookup, local light selection).
  Inlined together they made the compiler stop overlapping the hit-record loads: the same instruction count with
  twice the memory-latency stalls (glass 140 -> 170 ms at 128 spp). Check with `ncu --metrics
  regex:smsp__average_warps_issue_stalled_.*_per_issue_active.ratio -k wf_shade`, not with the register count.
- Wavefront kernels launch 64-thread blocks: at 160-230 registers a 256-thread block leaves 8 resident warps per SM,
  64-thread blocks reach 10-12 (flange / pavilion 8-11% faster, glass and caustics unchanged).
- One `optixTrace` call site in `closest_hit_raw` (a loop over the opaque and transparent structures): every inlined
  site is a continuation the OptiX compiler saves the live state around. With one site per case the guide pass took
  9 s to compile per variant (first glass render 10.5 s on a fresh machine), now 1.3 s; traced paths also got 2-9%
  faster.
- Tried and dropped: sorting each step's queue by material before shading (3-5% faster on robot / pavilion, 20-30%
  slower on glass: the sort and the scattered path records cost more than the coherence gains); hardware-first
  exact-surface continuation with a retry past the source triangle (turntable 7% slower); register caps.
- A one-shot CLI render spends ~0.45 s outside the path tracer: CUDA driver and context ~160 ms, OptiX context
  ~70 ms, first allocations ~25 ms, first denoise ~45 ms, and ~100 ms of driver teardown at process exit. A
  long-lived process (the MCP server) pays these once.

## Windows

`build.rs` finds the CUDA toolkit (`CUDA_PATH`, else the newest `C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v*`)
and the OptiX SDK (`OPTIX_ROOT`, `%USERPROFILE%\optix-dev`, else the newest `C:\ProgramData\NVIDIA Corporation\OptiX
SDK *`), runs `nvcc` with the MSVC compiler and environment the `cc` crate finds (no Developer Prompt needed) and links
`cfgmgr32` / `advapi32` for the OptiX loader. `NB_CUDA_STUB=1` forces a stub build. Checked: `cargo check --target
x86_64-pc-windows-msvc` of the CLI and renderer with the feature, and the host shim against MinGW's Windows headers.

## Benchmark against Cycles

The [Blackwell test protocol](benchmarks/2026-12-28-nvidia/README.md#reproduce) runs
[`bench/nvidia_vs_cycles.py`](../bench/nvidia_vs_cycles.py) on exported Blender scenes and native scripts.
The `png` stage compares direct wall times through file output with a common, unfiltered Cycles
reference. It reports each matching sample cap and the fastest measured NeoBlender render meeting
both the target PSNR and SSIM. A blank result means no cap passed. Both renderers use a single
visible GPU. GPU OIDN requires its CUDA runtime.

The older `report` stage uses interpolated PSNR curves and estimates Cycles render time by subtracting
a second PNG write. Its ratios are separate from the direct measurements above.
