# Tinygrad runtime, tiling and unified-memory validation

2026-11-29; Apple M4 Pro, 24 GB unified memory. All production builds use
`./build.sh` and `build/game`. Tinygrad 0.11.0 and managed CPython 3.12.12 are
optional dependencies under that same canonical directory. Default Metal loads
neither Python nor tinygrad. No game was launched against the active story save;
all measurements use offscreen fixtures.

## What runs in tinygrad

`HEARTGOLD_GRAPHICS_BACKEND=tinygrad` runs enhanced fog/edge resolve through a
texture-capable extension of tinygrad's MetalProgram and MetalCompiler. It
compiles the actual shared 16×8 tiled shader, retaining its halo cache and exact
integer depth/ID representation. Geometry, native DS readback and composition
remain native Metal. Python encodes into the caller-owned command buffer using
existing textures/register storage. There are no tensor uploads, texture/buffer
staging copies, CPU frame reads, extra queue submissions or GPU completion waits.
This is runtime integration, not an automatic tensor rewrite of Nintendo code.

## Corrected frame-time measurement

Earlier reports summed scene and composition command durations. Those intervals
can overlap, so the old figures overstated GPU frame latency. GPU frame time now
uses the earliest participating GPU start to the latest end. A frame that reuses
an already-rendered scene does not include stale scene timestamps. The span can
include scheduling gaps; it is not a hardware busy-time measurement. Individual
command intervals remain available in the statistics API. Historical raw sums
are retained in `benchmark-command-sums.log`.

CPU below measures submission/encoding through GPU completion, not CPU-active
execution or game simulation. These are offscreen microbenchmarks, not game FPS.

## Active fog and edge benchmark

Median of three 20-frame means per backend/scale, run sequentially after the
final canonical build completed. All runs use the same triangle, per-scanline
routing/windows/blending/brightness changes and 1024×1536 presentation. Both fog
and edge marking are enabled, so tinygrad actually executes (25 total enhanced
resolve dispatches per scale>1 test process). No-effect frames correctly skip
identity resolve in either backend; scale 1 always keeps native DS resolve.

| Scale | Metal GPU ms | Tinygrad GPU ms | Metal CPU ms | Tinygrad CPU ms |
| --- | ---: | ---: | ---: | ---: |
| 1 | 0.140 | 0.315 | 0.367 | 0.618 |
| 2 | 0.404 | 0.322 | 0.744 | 0.606 |
| 3 | 0.562 | 0.443 | 0.926 | 0.733 |
| 4 | 0.740 | 0.598 | 1.074 | 0.841 |
| 8 | 0.930 | 0.910 | 1.129 | 1.103 |
| 16 | 2.214 | 2.209 | 2.407 | 2.383 |

These short runs do not establish a framework speedup: at scales 8 and 16 the
GPU differences are about 2% and 0.2%, respectively, within normal variation.
Both backends execute the same GPU algorithm; Python adds host encoding work.
Higher-resolution
native improvements came from avoiding work/storage and reducing memory traffic,
not from changing framework names. Tinygrad remains an explicit alternative for
further experiments; `metal` remains the default. Short samples, GPU frequency
and scheduler variation limit small differences. Raw results include all runs,
including outliers, in `benchmark.log`.

## Resource and process memory

Memoryless packed depth/ID attachments eliminate the persistent enhanced
attribute allocation on eligible no-effect frames. Persistent effect attachments
and resolved color allocate on demand and remain cached after first use. Shared
CPU geometry, VRAM and decoded-layer views remain zero-copy. GPU-only scene
textures keep private tiled layouts within unified physical memory.

The allocation column is the no-effect checkpoint before diagnostic reference
allocation. It excludes borrowed SDK storage, destination textures and driver
pipeline overhead. It is the same for both backends. Peak RSS/footprint below
come from `/usr/bin/time -l` for the **entire test process**, including Python,
compilation/import, reference buffers, CPU test images and GPU resources; they
are not production game's memory measurements.

| Scale | No-effect Metal allocations MiB | Metal peak RSS MiB | Tinygrad peak RSS MiB | Metal peak footprint MiB | Tinygrad peak footprint MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 2.66 | 104.36 | 134.11 | 265.58 | 291.33 |
| 2 | 4.91 | 97.50 | 132.14 | 267.13 | 293.06 |
| 3 | 7.72 | 98.22 | 133.41 | 269.88 | 295.59 |
| 4 | 5.66 | 103.33 | 134.53 | 278.98 | 301.83 |
| 8 | 14.66 | 99.91 | 135.81 | 326.59 | 354.66 |
| 16 | 50.66 | 99.83 | 137.80 | 551.36 | 581.27 |

Once effects have been used, production caches can retain roughly the previous
51 MiB (scale 8) / 195 MiB (scale 16) scene-resource footprint. Test effect-stage
allocation counters are larger because tests deliberately allocate the complete
materialized reference as well. Memoryless benefits must not be represented as
a permanent reduction in every gameplay scene. No DRAM bandwidth or cache hit
rate was measured; zero-copy ownership and memoryless residency are code/API
properties, separate from hardware memory-controller counters.

## Validation and launch

Final `./build.sh`: all 143 tests passed. Logs are in `build.log` and `tests.log`.
Both compilers pass an independent integer oracle covering 786432 edge/fog
samples, including zero-step/alpha-only fog and tile/screen boundaries.
Presentation bytes match the materialized reference at four destination sizes;
all 36 benchmark runs also retain the pre-optimization image hashes. Tests
confirm memoryless use, stable cached allocations and actual tinygrad dispatch.
Existing sanitizer fixtures passed; full-game sanitizer coverage is unverified.

Install with `hardware_drivers/metal/setup_tinygrad.sh` after a canonical build,
then run `./build.sh` again to include optional tests. To launch the real game
with the complete save/cartridge/firmware environment and scale 16:

```sh
hardware_drivers/metal/run_tinygrad.sh
```

Use `HEARTGOLD_RENDER_SCALE=8 hardware_drivers/metal/run_tinygrad.sh` for scale 8.
Startup logs identify backend, configured raster, actual first nonempty geometry
submission and window/drawable dimensions. Enlarging the window helps expose
3D edge detail; original sprites/text/texture assets retain their native detail.
The DS simulation/frame pacing remains about 59.8 Hz.

The existing DS capture-transfer gap and Metal-versus-DS integer rasterization
limitations remain. See ../../hardware_drivers/metal/ARCHITECTURE.md for ownership,
backend scope, dependencies and synchronization details.
