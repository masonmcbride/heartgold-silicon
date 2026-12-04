# Build the machine

```sh
./build.sh
./build.sh --verbose
```

Use Apple Silicon macOS with Homebrew, Git and Xcode with its Metal compiler
and library linker installed.
The entrypoint selects LLVM 23 for C/C++, Apple's Objective-C++/Metal tools,
Ninja, CMake 3.30+, PNG and ZLIB. It bootstraps uv and managed CPython 3.12.12
under `build/game/bootstrap`; generators need no pip packages.
Repository tools use uv with the pinned, managed CPython 3.12.12. Xcode's Metal
compiler and library linker compile the renderer shaders during the build;
the executable embeds that library and does not compile Metal source at launch.

## Build contract

`./build.sh` configures the complete production graph, builds the native game,
checks image/symbol closure and runs the maintained tests. Partial production
graphs are rejected. Failures retain diagnostics and their exit status.

There is exactly one production directory: `build/game`. Use it for ordinary
builds, cold builds and traces. Keep saves, firmware and cartridge inputs outside
it. Before cleaning, preserve logs, traces, counters and reports needed for
comparison. Do not keep historical executables or alternate build trees.

The final program is `build/game/heartgold`. A passing build establishes the
checked compiler/runtime contracts; it does not establish complete gameplay.
Current runtime limits and observed fixes are in the
[runtime ledger](NATIVE_RUNTIME_PATTERNS.md).

Force every test to execute when measuring the harness:

```sh
HEARTGOLD_FULL_TESTS=1 ./build.sh
```

Tests reuse content-checked compiled fixtures and asset-tool configuration.
Executables, sanitizer checks and expected failures still run. Clearing
`build/game` also clears those fixtures, so report cold and warm runs separately.
An unchanged build may reuse the previous complete test result; its timing is
not a fresh suite measurement.

Tests share a worker budget based on the CPU count, including declared internal
worker pools. Required fixture and producer dependencies still apply.
`CTEST_PARALLEL_LEVEL=0` starts every dependency-ready test at once; a positive
value sets an explicit budget. Total time follows the longest dependency chain
under the available CPU and memory capacity.

`heartgold_test_state`, included in the normal build, prepares shared native
fixtures under `build/game/test-state`. Its input snapshot reuses unchanged
compiler/library/header fingerprints. Consumer tests run assertions and sanitizer
binaries afresh, reject stale positive fixtures, and rerun deliberate compiler
rejections. O0/O2 and sanitizer variants retain separate compiled artifacts.

## Run your story save

From the repository root, launch immediately with your existing local runtime configuration:

```sh
./run_cmd
```

This executes `build/game/heartgold` directly without rebuilding or opening a
debugger. Title and Continue screens remain. `./run_cmd --debug` launches under LLDB and starts the game automatically. Existing environment overrides for save, cartridge, firmware,
and networking are respected. The canonical firmware is
`local-runtime/firmware.bin`, combining virtual radio and local WFC settings.

The launcher enables `HEARTGOLD_FAST_TRANSITIONS=1`: normal palette fades and
screen wipes are capped at four visual steps with one frame per step. This
keeps a short brightness ramp instead of a one-frame flash, and preserves
already shorter effects. Their setup, final state, HBlank/VBlank work and
cleanup still execute; this is not a global game speed change. Restore original durations with:

```sh
HEARTGOLD_FAST_TRANSITIONS=0 ./run_cmd
```

This preference covers `BeginNormalPaletteFade` effects. Scripted pauses,
camera motion, sprite panel slides, battle sequences and resource loading retain
their own timing. Direct executable launches retain original fades unless the
variable is explicitly set to `1`.

Virtual wireless is enabled by default. The original ARM7/ARM9 scan, reception,
distribution decoding and Mystery Gift redemption paths remain in the game.
Select a compatible 856-byte Wonder Card by encoding it into a station directory:

```sh
uv run tools/radio/encode_distribution.py event.pcd local-runtime/distributions/beacons
./run_cmd
```

Use `HEARTGOLD_RADIO_STATION=/path/to/station ./run_cmd` to select another station,
or `HEARTGOLD_RADIO_STATION= ./run_cmd` to disable virtual wireless.
The encoder preserves event contents; it does not convert incompatible events.
No distribution selector interface is included.

Local Wi-Fi Plaza remains opt-in:

```sh
./run_cmd --plaza
# Add --debug to use LLDB with the same local services.
```

This starts missing CaseSignal and Nintendo WFC services, waits for readiness,
and launches the game with the local backend. Existing services are reused; only
services started by the launcher are stopped when the game exits. Service logs
are in `build/game/logs/plaza-*.log`. Keycloak must already be running with the
local Plaza browser client provisioned by `uv run tools/setup_local_plaza_auth.py`.
CaseSignal must be built at `CASESIGNAL_ROOT` (default: `~/w/cs/fun/casesignal`).
The existing private JSON configuration files remain in `local-runtime/`.

Entering Plaza opens employee browser sign-in. Authorization requires the local
HR employee role; it does not bypass the original Nintendo lobby login. Browser
and native admission have automated integration coverage; entering a working
in-game lobby still requires gameplay verification. For services you manage
separately, `HEARTGOLD_WFC_BACKEND=local ./run_cmd` remains available.

`local-runtime/` holds one cartridge (`source-cartridge.nds`), the canonical save
(`source-cartridge.nds.sav`), firmware, distributions, local service configuration
and persistent Plaza state. Only the canonical save and distribution inputs are
tracked; cartridge, firmware and private service configuration remain local.

Validate the corrected native save layout and sector/Mystery Gift checksums:

```sh
uv run tools/migrate_pokemon_abi_save.py local-runtime/source-cartridge.nds.sav
```

For older native saves with the widened Pokémon layout, pass an unused output
path as a second argument to migrate without overwriting the input. This utility
is specific to that legacy layout; authentic DS saves should not be migrated.
Pokémon and Wonder Card sizes now match their DS serialized layouts, but no
independent authentic DS save fixture has been tested here. The bounded audit
found `SysInfo` still occupies 104 native bytes versus 92 with the original ARM32
headers, so complete save compatibility is not established. The canonical save
keeps the checkpoint before Arceus reception, with no Wonder Cards or pending
gifts. The original game automatically saves a successfully received card. To
repeat wireless reception while keeping your current story progress, close the
game and clear Mystery Gift before each attempt:

```sh
uv run tools/clear_mystery_gift.py
./run_cmd
```

The tool edits the canonical save by default; pass another save path to edit that
file instead. It clears all Wonder Cards, pending gifts and event receipt flags
in both banks, repairs checksums, and preserves menu unlock state and all other
save data. Already redeemed Pokemon remain in your party or PC. Invalid saves
are rejected before writing. Only the migrated native save layout is supported.

## DualSense controller

Pair once in macOS **System Settings → Bluetooth**: with the controller off and
USB unplugged, hold **Create + PS** until its light bar flashes, then connect
**DualSense Wireless Controller**. See [Sony's pairing guide](https://www.playstation.com/en-us/support/hardware/pair-dualsense-controller-bluetooth/).

The game detects controllers already connected at launch and controllers connected
later. After pairing, press **PS** to reconnect, then focus the HeartGold window.
Disconnecting or turning the controller off releases its inputs; reconnecting
does not require restarting the game. USB controllers work through the same path.

| DualSense | DS input |
| --- | --- |
| D-pad / left stick | Movement |
| Cross / Circle | A (confirm) / B (back, run) |
| Triangle / Square | X (menu) / Y (registered item) |
| L1 / R1 | L / R |
| Options / Create | Start / Select |

Keyboard and mouse/touch controls remain available. The left stick has a dead
zone; controller inputs are ignored while the game window is unfocused.

## Source ownership

`CMakeLists.txt` records repository URLs and exact revisions. HeartGold stays
pinned. The SDK comes from our `masonmcbride/libntr` fork and is also currently
pinned; automatic tracking of its main branch is not implemented.
SDK implementations and SDK_PORT corrections belong in that fork. HeartGold
integration and native hardware implementations live in this repository.

Managed checkouts are reused at matching revisions. CMake fetches missing commits
and refuses to switch a dirty checkout; it does not reset or stash your edits.
The original image graph drives source membership. Generated source, ABI data,
objects, bindings and receipts belong in the build directory.

## Measure what changed

```sh
HEARTGOLD_TRACE_BUILD=1 ./build.sh
```

This traces the current canonical build. It is cold only if its generated outputs
were cleaned first. Preserve runtime inputs and earlier evidence before cleanup.
Compare cold with cold and traced with traced: instrumentation has a cost.

Full output and stage timings live in `build/game/logs/`, including
`timings.json`. Historical evidence is indexed in the
[data silo](<../data silo/README.md>).

The optimization contract is in
[BUILD_CONTROLLABLE_WORK.md](BUILD_CONTROLLABLE_WORK.md): eliminate repeated
file/path discovery, description parsing, dependency reconstruction, overlapping
hashes and intermediate publication. Prepare one authoritative snapshot and reuse
compact shared data. Compiler time and orchestration time need separate accounting.

The folder reorganization and shared lowering-catalog snapshot pass all 136
maintained tests. Eight SDK adapter variants and all 595 replayed production
lowering outputs match their previous bytes. Runtime gameplay was not exercised
by that build. Measurement details are in the optimization ledger.
