# Compiler and CMake consolidation

The subsequent [source-line reduction report](../line-reduction/README.md) records the current 24,523-line implementation. The measurements below describe the earlier 29,855-line stage.

The final source tree contains **12 compiler files and 15 CMake files**, compared with 71 and 92 at the start of this pass. Counts include all maintained source and data files. Regenerable Python bytecode was removed; the bootstrap disables bytecode generation.

| Metric | Before this pass | After |
| --- | ---: | ---: |
| Files in `compiler` | 71 | 12 |
| Files in `cmake` | 92 | 15 |
| Physical compiler source lines | 10,249 | 10,304 |
| Physical CMake source lines | 28,064 | 19,551 |
| Combined physical source lines | 38,313 | 29,855 |
| Combined source and data bytes | 5,951,009 | 5,550,635 |

Source lines count `.py`, `.cpp`, `.c`, `.h`, `.cmake`, and `CMakeLists.txt`, including comments and blank lines. JSON and compressed metadata are counted in bytes, not source lines. Some declarative Python tables became JSON catalogue entries, so the 22.1% source-line reduction does not represent a 22.1% reduction in executable logic. The requested halving of source lines has not been reached. Compiler source lines are essentially unchanged: its file reduction primarily consolidates related components and their public entry points.

`footprint.json` retains the exact counters and complete final file lists. `baseline.json` records the measured starting line counts. Earlier byte reductions are documented separately in [the preceding footprint report](../build-footprint/README.md): removal of 1.42 MB of duplicated source snapshots, deterministic constant-catalogue compression, and linking shared LLVM. The lowerer is now 773,216 bytes, compared with 22,404,688 bytes before that earlier work. Shared LLVM remains a required installed dependency.

## Structure

- `compiler/guest32/lower.cpp` owns lowering, ABI analysis, semantic slots and rule/storage declarations. `codegen.cpp` and `native_object.cpp` retain separate compiler and native-object jobs.
- `compiler/guest32/image.py` owns image planning, guarded source compilation, receipts, caching and transaction publication. `closure.py` owns discovery, provider completion, members, semantic census and asset catalogue planning. Explicit `--task` modes select command-line jobs; default image/closure commands retain their original roles.
- `compiler/guest32/bridges.c` preserves separate archive extraction units through object targets for its bridge variants.
- `compiler/assets/compiler.cpp` owns asset assembly and its host protocol; `tool.c` supplies the three existing small asset tools through target definitions.
- The three CMake graph owners are `heartgold.cmake`, `guest32.cmake` and `native_overlays.cmake`. Python drivers are grouped around assets, source adaptation, native data, image graphs/linking, provider admission, ARM7 wireless, runtime inputs and build observation.
- `compiler/guest32/catalogue.json` and `cmake/data/catalogue.json` hold named metadata sections. Generated headers and output indexes remain in the canonical build directory. There are no old-module compatibility files or dynamically unpacked executable modules.

The JSON source-adaptation records no longer repeat entire replacement fragments. Each record contains source/output SHA-256 guards and explicit line edits. The 131 coordinated recipes use 674 edits. Their serialized data fell from 238,566 to 128,448 bytes before incorporation into the shared catalogue. No runtime implementation was moved outside the two folders to meet the file counts.

## Equivalence and validation

All 882 final native adapted sources match the independently captured pre-refactor output hashes (`adapter-equivalence.json`). All 836 frozen provider ABI members match the original canonical member hash (`abi-equivalence.json`). The explicit ABI regeneration checks verified source/compiler evidence before updating the recipe identities to the consolidated layout.

Production builds use `./build.sh` and only `build/game`. Runtime inputs and saves in `local-runtime` were not deleted. No alternative production or benchmark tree, historical binary archive, or replacement build tree was created. Existing measurement logs and traces remain available.

Final build, test and unchanged-build measurements are recorded in the adjacent validation logs and timing JSON files. Existing-tree timings must not be presented as cold-build speedups. All 159 CTests are freshly executed for the final validation; the full native closure contains 121 images and 19,018 required strong application imports with zero missing bindings.

The final validation build completed in 88.1 seconds, including regeneration after the source changes and a fresh full test run. The subsequent unchanged build took **29.1 seconds total**, with **1.95 seconds in the native stage** and all 159 CTests freshly executed in 20.3 seconds. `repeat-timings.json`, `repeat-testing.log`, and `validation.json` retain the measurements. Earlier unchanged measurements were 25.7 seconds total / 1.4 seconds native; these noisy existing-tree runs do not demonstrate an additional speedup from file consolidation itself. The original pre-optimization existing-tree run was 90.0 seconds total / 45.3 seconds native, as documented in the preceding report. No controlled cold-build comparison was performed.

Gameplay was not exercised because `HEARTGOLD_CARTRIDGE` is absent. Build, ABI/source equivalence and automated tests passed.
