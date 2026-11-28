# Build the machine

```sh
./build.sh
./build.sh --verbose
```

Use Apple Silicon macOS with Homebrew, Git and Xcode Command Line Tools installed.
The entrypoint selects LLVM 23 for C/C++, Apple's Objective-C++/Metal tools,
Ninja, CMake 3.30+, PNG and ZLIB. It bootstraps uv and managed CPython 3.12.12
under `build/game/bootstrap`; generators need no pip packages.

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

## Run your story save

From the repository root:

```sh
HEARTGOLD_SAVE="$PWD/local-runtime/source-cartridge.nds.sav" \
HEARTGOLD_CARTRIDGE="$PWD/local-runtime/source-cartridge.nds" \
HEARTGOLD_FIRMWARE="$PWD/local-runtime/runtime-firmware.bin" \
./build/game/heartgold
```

Replace the last line with `lldb ./build/game/heartgold` to debug, then enter `run`.
The story save is separate from the local plaza save. For local network testing,
use `tools/run_local_plaza.sh` and the
[network guide](GLOBAL_TERMINAL_NATIVE.md).

`local-runtime/` contains active launch inputs and persistent plaza state.
`recovery.tar.gz` holds deduplicated save/firmware snapshots; its `manifest.json`
maps old paths to content-addressed members. Extract a snapshot to a temporary
location before deliberately replacing a live save. Close the game first.
Older captures and debug output are in `data silo/runtime-evidence.tar.gz`.

## Source ownership

`CMakeLists.txt` records repository URLs and exact revisions. HeartGold stays
pinned. The SDK comes from our `masonmcbride/libntr` fork and is also currently
pinned; automatic tracking of its main branch is not implemented.
General SDK fixes belong in that fork. Local native adaptations currently live
in `cmake/sdk/` and `hardware_drivers/`.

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

The latest folder reorganization has matching outputs for eight SDK adapter
variants. A complete build rerun remains pending; the earlier 136-test pass
predates that reorganization.
