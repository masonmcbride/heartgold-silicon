# First launch after a clean build

The measured delay from `./run_cmd` to the first displayed game frame fell from
**11.074 seconds to 0.348 seconds**, a **96.85% reduction**. The final repeated
launches had a **0.339-second median**. The extra first-run penalty relative to
that median fell from 10.586 seconds to approximately 9 milliseconds, within
the variation observed in repeated launches. Absolute startup time remains
about a third of a second.

## Controlled measurements

Apple M4 Pro, default Metal backend, render scale 4. Each primary measurement
followed removal of the canonical `build/game` directory and a successful
`./build.sh`. There was one first launch per clean build, followed by four
baseline repeats or seven final repeats. The first launch began approximately
3 milliseconds after `build.sh` exited. No debugger, capture, automatic input,
or OS-cache purge was used.

| Metric | Clean baseline | Clean final |
| --- | ---: | ---: |
| `build.sh` wall time | 164.349 s | 162.063 s |
| Command to first line of `main` | 10.611 s | 0.029 s |
| Native binding validation and image registration | 203.889 ms | 43.748 ms |
| Command to window creation/activation | 10.891 s | 0.166 s |
| Command to desktop/audio readiness | 10.974 s | 0.263 s |
| Command to actual first presentation | **11.074 s** | **0.348 s** |
| Repeated presentation latency, median | 0.489 s | 0.339 s |
| Repeated presentation latency, range | 0.480–0.504 s | 0.297–0.380 s |
| Build plus first presentation | 175.423 s | 162.411 s |

Build timings are single observations, not a statistical speed guarantee.
Launch data, input hashes, individual stage timestamps, build timings and the
derived comparison are retained in [`baseline.json`](baseline.json),
[`ready.json`](ready.json) and [`comparison.json`](comparison.json).

The endpoint uses Metal's actual `MTLDrawable.presentedTime`, obtained in its
presentation callback, and ignores dropped/unpresented drawables. Parent and
child stage timings use the same monotonic clock; Metal timestamps use the
parent's Mach absolute clock. The harness regression deliberately delays callback
delivery to verify that it reports presentation time rather than receipt of a
log message. This measures the first game-rendered frame, including an initial
blank boot frame, rather than completion of the title movie or loading Continue.
It is not a camera measurement of the display panel. See Apple's
[presentation timestamp documentation](https://developer.apple.com/documentation/metal/mtldrawable/presentedtime).

## Cause and changes

The separate first diagnostic reproduced 11.411 seconds, with 10.936 seconds
before `main`; repeats took 0.431–0.446 seconds. The filtered macOS logs show
normal system image assessment/XProtect scanning of the executable and its
newly linked libraries throughout that delay. See [`system-launch.log`](system-launch.log).
GPU setup was only a few milliseconds after entry, rather than the main cause
of this first-run stall.

The executable now has a headless `--check-startup` path. It lets macOS load
and assess the actual production images, validates all native binding slots,
registers the resident images, and exits before opening cartridge/save/firmware
inputs or creating a window. A tracked build producer runs this check after
linking and icon annotation. It runs alongside shared native fixture preparation.
The final Ninja intervals show the complete **11.986-second** assessment action
overlapping that preparation; its subprocess reported 11.972 seconds. This work
is counted in build time, rather than hidden in interactive launch time.

The icon is now a tracked build artifact operation, so the build performs all
executable annotation before launch validation. The normal `run_cmd` remains a
direct executable launch, with its existing game and wireless settings.

Binding generation groups slots by target/provider. Runtime validation resolves
each target once per validation pass and independently reads/checks every slot.
The production table still validates **19,568 slots**, with **4,669 unique global
target resolutions**. Exact game-provider ownership, addends, system binding
variants and reexport checks remain. The regression counts real lookups and
verifies that a corrupted callback slot is rejected even when its target lookup
was reused.

An unchanged `./build.sh` retained both icon and startup stamp modification
times and executed neither preparation action again. Its native build stage
took 1.5 seconds. All 159 enabled tests ran again and passed; the complete
unchanged build took approximately 29 seconds. See
[`unchanged-build.log`](unchanged-build.log) and the before/after stamp records.

## Validation and runtime preservation

Both primary clean builds passed every enabled test: 158 baseline tests and
159 final tests, including the new actual-game headless startup check. The
final build retained **121 native images, 19,018 required application imports
and zero missing imports**. Three optional Tinygrad tests from the older build
tree are absent from a default clean build because its optional Python
environment is not installed by the normal Metal build.

The startup test supplies invalid runtime input paths and rejects window/save
initialization output, ensuring that the check stays headless and independent
of runtime files. New harness tests verify timestamp selection, isolation of
save writes, and preservation of runtime inputs/logs during cleanup.

The first cold attempt exposed an existing fixture-cache issue: its key included
an output file if that file already existed. The same command therefore appeared
different immediately after its first compilation. Excluding the output argument
fixes cold prepare/consume reuse; changed inputs still invalidate the fixture.
The focused regression and both successful clean builds validate that fix.

An intermediate approach performed first assessment in CTest and hit its
30-second timeout amid concurrent test activity. The final tracked producer
completes assessment during native build preparation; CTest then rechecks the
actual executable successfully. Failed-attempt logs and the intermediate
0.382-second result remain alongside the primary records for transparency.

All production builds used `build/game`; no historical executable, library or
build tree was archived. Existing logs, traces and counters were retained in
the locally preserved `*-previous-build-records` directories. Selected primary
build records are also in `baseline-build-records` and `ready-build-records`.
Pinned upstream sources were preserved.

Launches used identical fixed save/firmware snapshots, and each trial wrote only
to temporary copies. Their hashes are checked in the comparison. The source
cartridge remained read-only. Existing game processes were not stopped or
controlled. The harness terminates only its own trial process after presentation.

## Reproduce

For an existing build:

```sh
python3 -B tools/measure_startup.py --output reports/startup-delay/new-run.json --label new-run
```

For a clean build and immediate first launch using fixed comparison inputs:

```sh
python3 -B tools/measure_startup.py --clean-build --label new-clean \
  --runtime-snapshot local-runtime/startup-measurement-inputs \
  --output reports/startup-delay/new-clean.json --trials 8
```

Use a fresh label/output for each comparison. The clean mode preserves runtime
inputs found inside the disposable tree and retains prior measurement records
before removing only the canonical build directory. The harness requires
Python 3.11 or newer and the normal macOS build tools.
