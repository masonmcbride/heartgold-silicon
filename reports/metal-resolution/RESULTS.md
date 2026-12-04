# Resolution validation and optimization — 2026-11-29

Apple M4 Pro (12 CPU cores), 24 GB unified memory. Canonical `./build.sh`
only; no alternate build tree or historical binaries. Offscreen fixture: one
white triangle on blue, checkerboard UI, 1024 × 1536 presentation. Internal
3D raster remains 256s × 192s per display at scale s, including 2048 × 1536
at scale 8 and 4096 × 3072 at scale 16.

## Timing correction

The historical GPU values below sum scene and composition command intervals.
Those intervals can overlap, so these numbers overstate elapsed GPU frame time.
They remain here as historical counters, not corrected latency measurements.
The latest implementation measures the participating interval span and excludes
reused-scene timestamps; see ../metal-tinygrad/RESULTS.md for current results.

## Measurements


Before: original 20-frame means from `benchmark.log`. After: median of five
20-frame means, run sequentially after the final build/tests completed, in
`benchmark-optimized.log`. CPU includes submission, composition and GPU wait;
it does not measure active CPU execution or gameplay. Allocations exclude
borrowed SDK storage, destination textures and driver/pipeline overhead, and
are recorded before the test-only materialized reference is allocated.

| Scale | Before GPU ms | After GPU ms | After CPU ms | Before MiB | After MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 0.350 | 0.132 | 0.263 | 3.78 | 2.66 |
| 2 | 0.340 | 0.170 | 0.310 | 18.78 | 7.16 |
| 3 | 0.459 | 0.385 | 0.528 | 37.53 | 12.78 |
| 4 | 0.750 | 0.553 | 0.716 | 63.78 | 14.66 |
| 8 | 3.164 | 0.734 | 0.726 | 243.78 | 50.66 |
| 16 | 16.451 | 1.319 | 1.016 | 963.78 | 194.66 |

GPU measurements sum Metal command timestamps. CPU uses a steady wall clock;
the clock domains/command intervals are not directly comparable. These small
synthetic scenes and short samples do not establish full-game frame rates.
The single-run baseline is noisier than the repeated optimized measurements;
particularly at native resolution, small timings are sensitive to scheduling
and GPU frequency. Raw before/after command-level profiles are retained in
`profile-before.log`, `profile-after.log` and `profile-final.log`; intermediate
profiles were collected while build activity could still interfere.

## Changes responsible for the reduction

- Compose directly at destination samples while reading the full physical 3D
  raster. Magnifying a small internal image uses a materialized composite to
  avoid repeating blend calculations for every window pixel.
- Reuse completed native UI pixels where the screen has no 3D contribution.
- Pack exact 24-bit depth, polygon IDs and flags into RG32Uint rather than
  RGBA32Uint; no depth precision or ID sentinel is lost.
- Share one enhanced attachment set across CPU snapshot slots. One GPU queue
  and tracked texture hazards serialize consumers without additional CPU waits.
- Skip identity enhanced resolves when neither fog nor edge marking is enabled,
  and discard final tile-local attributes instead of writing them to memory.
  Native readback and effect-enabled resolve retain their original operations.

## Validation

Final canonical build: all 140 tests passed. Logs are retained in
`build-optimized.log` and `tests-optimized.log`. Existing sanitizer-enabled
fixtures reported no failures; no separate full-game sanitizer run was made.

All 30 benchmark processes passed. Presentation image hashes match those
recorded before optimization at every tested scale. Each process also compares
every byte with the complete, unoptimized blend at four destinations, including
noninteger scaling/letterboxing, and exercises routing, windows, blending,
brightness, scroll, active fog/edge effects and identity resolve bypass.
The reference deliberately bypasses logical UI reuse. Independent integer
resolve and native raster-rule tests cover packed attributes, depth and IDs.

The first architecture build had a transient guest32_image_execution failure
(`input changed during declared compilation`); subsequent canonical runs,
including the final optimized build, passed the entire suite. Initial validation
logs remain in `build.log` and `tests.log`.

Remaining correctness limits: original Metal versus DS integer rasterization
differences, one-physical-pixel enhanced edge marking, and the pre-existing
missing DISPCAPCNT capture transfer emulation. Gameplay, networking, audio,
upstream pins, guest32 transformations and runtime saves were not changed by
this optimization. See ../../hardware_drivers/metal/ARCHITECTURE.md.
