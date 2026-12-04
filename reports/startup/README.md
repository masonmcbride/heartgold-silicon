# Launch and transition latency

Use `./run_cmd` for a direct launch. `./run_cmd --debug` retains the LLDB
workflow. The launcher enables fast visual transitions and retains the existing
local WFC/save/cartridge/firmware defaults, with environment overrides. It does
not build, migrate, replace or restore any runtime input. Title and Continue
screens remain interactive.

## Changes

- Compile the production Metal shader to a library in `build/game` during
  `./build.sh` and embed its bytes. The renderer loads it without runtime source
  compilation. Fast math remains disabled. Device-specific pipeline creation
  remains a runtime operation. The optional tinygrad source path is unchanged.
- Cache dyld image metadata for resident images during binding checks. Every
  import slot, resolved target and provider ownership check still executes.
- `HEARTGOLD_FAST_TRANSITIONS=1` shortens supported normal screen fades/wipes
  to one visual step and one frame per step. Effects 40/41 need two nonempty
  phases and retain two steps. The policy is applied per screen, so a compound
  effect on one screen does not unnecessarily slow a simple fade on the other.
  Original effect setup, final brightness/windows, queued HBlank/VBlank work,
  completion and cleanup remain in their state machines. Unset/0 retains the
  original durations. The launcher defaults to 1; a direct binary launch does not.

## Measurements

Apple M4 Pro, render scale 4, same copied save/cartridge/firmware, LLDB batch
launch with environment inheritance disabled and no image/audio capture.
Times include debugger startup/stop overhead after issuing `run`, and are not
cold-cache measurements. They do not measure completion of the title movie or
loading the story save. No historical binary or alternate build tree was kept.

| Metric | Before | After, first | After, repeat |
| --- | ---: | ---: | ---: |
| Native binding preparation | 375 ms | 194 ms | 187 ms |
| Entry to desktop initialization | 960 ms | 756 ms | 769 ms |
| First frame reaches desktop presentation | 4553 ms | 2473 ms | 2300 ms |

One before sample and two after samples establish an observed improvement,
not a statistical performance guarantee. Raw timings are in `timings.json`;
LLDB text logs are under `build/game/logs/startup`.

## Validation and limits

The canonical build passes all 145 tests. The new timing regression runs the
original brightness update/cleanup functions under ASan/UBSan, checks retained
original timing and shortened timing, and checks positive phase durations for
the compound effects. Existing Metal raster, resolve and presentation tests run
against the compiled library. Both pinned upstream working trees remain clean.

Fast fades change visual transition timing; they do not accelerate all gameplay.
Scripted delays, camera movement, panel animations, battles and actual resource
loading retain independent timing. Required setup/cleanup can span additional
frames. No claim of instant launch, exhaustive effect/gameplay validation, or
pixel-perfect visual review is made.

The text-only LLDB smoke test continued through the retained title/Continue
flow into the field (overlays 1/2/3/27), recording 12 brightness fade starts.
All had one step and one frame per step; the run completed without an exception.
This smoke test did not exercise every shaped wipe. Original save and firmware
hashes were unchanged after testing; no screenshots were taken.

## Follow-up: smoother transitions

After playtesting, the one-step fades looked like flashes. The fast policy now
caps durations at four visual steps, one frame each (about 67 ms of ramp at DS
frame rate), preserving effects already shorter than four steps. A fade-out and
fade-in each get their own ramp, plus normal setup/cleanup. The startup changes
and launcher stay in place. The earlier one-step measurements and smoke test
above describe the initial version, not the current transition policy.

## Direct launch correction

The active launcher had returned to `lldb -o run`. Normal launch now executes
`build/game/heartgold` directly; `--debug` explicitly selects LLDB. Two sequential
scale-16 launches reached the existing desktop-ready marker in 384/355 ms and
the presentation-ready marker in 443/381 ms. These are log-marker timings, not
physical display measurements or cold-cache guarantees. Both runs used copied
saves/firmware, disabled captures, and were terminated after presentation setup.
Details: `direct-launch.json`. Startup still performs dyld loading, binding
validation, desktop/audio initialization and GPU setup; no required checks were
removed and no instant-launch guarantee is claimed.
