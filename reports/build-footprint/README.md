# Compiler and build footprint

The subsequent [compiler/CMake consolidation report](../build-restructure/README.md) records the current 12-file compiler and 15-file CMake layout; the measurements below describe earlier stages.

All production work used `./build.sh` and `build/game`. Runtime inputs, cartridge saves, firmware, upstream checkouts, historical measurement reports and traces were preserved. No alternate production build was created. Existing unrelated working-tree edits were preserved.

## Changes

- Consolidated twelve asset recipe fragments into three files (`graphics.cmake`, `scripts.cmake`, `records.cmake`), retaining the original recipe order and directory-relative paths. The messages recipe and shared helpers remain separate.
- Combined the compiler's batch frontend protocol and content-validated frontend sharing in `source_compiler.py`; updated callers, tests and explicit build dependencies. Kept `frontend.py` byte-identical because it participates in the frozen provider ABI contract.
- Linked the lowerer against the same installed shared LLVM used by codegen. LLVM remains a required build dependency; the build no longer embeds another static copy in the lowerer.
- Compressed the generated constant catalogue deterministically. Its decompressed bytes match the original SHA-256 `92442656ccb905b0d229531a8f6ebf969f759e7687576705be2bb9d72b031c56`. The generator supports `.json.gz`; the native consumer checks decompression errors, including incomplete gzip trailers and CRC mismatches. Receipt hashes still cover the stored input bytes. Added corruption regression checks to the existing asset test module.
- Replaced the unconditional ARM7 wireless custom target with a tracked producer. All 85 source files, assembly data, tools, compiler recipes and required image outputs are declared. Per-source temporary depfiles are consolidated into one retained depfile, then deleted. Clang depfiles record transitive headers, including SDK inputs. A successful run publishes its completion stamp only after frontend and image generation succeed; runtime generation now explicitly depends on the produced evidence.
- Removed 35 stale, regenerable Python bytecode cache files from the compiler/CMake source directories (4,437,834 bytes). The bootstrap also exports `PYTHONDONTWRITEBYTECODE=1` so test subprocesses do not recreate source caches.

## Measurements

| Metric | Before | After |
| --- | ---: | ---: |
| Compiler source/data files (excluding bytecode caches) | 72 | 71 |
| CMake source/data files (excluding bytecode caches) | 101 | 92 |
| Compiler source/data bytes | 5,491,425 | 3,842,314 |
| Lowerer executable bytes | 22,404,688 | 790,496 |
| Constant catalogue bytes | 1,881,639 | 231,907 |

These are ten fewer maintained files, about 30% fewer compiler source/data bytes, a 96.5% smaller lowerer executable, and an 87.7% smaller constant catalogue. Consolidation does not remove the underlying recipe logic.

`repository-inventory.json` records tracked-file counts and byte totals by top-level directory. `before.json`, `after.json` and `removed-bytecode-caches.json` retain the detailed footprint counters. The 5.2 GB existing build tree contains substantial diagnostic logs/traces, test fixtures and compiler intermediates. This change preserves those records rather than claiming their removal as a build optimization.

## Validation scope

The initial existing-tree build passed all 159 CTests and took about 90 seconds (45.3 seconds in the native build). The initial timing is retained in `baseline-timings.json`. This was not a cold build. Subsequent rebuilds exercise changed recipes and tools; their times must not be presented as a controlled cold-build comparison.

Full validation and repeat-build results are recorded alongside this report. Native image validation requires 121 application images with zero missing strong bindings. Desktop gameplay was not exercised because `HEARTGOLD_CARTRIDGE` was not set.

## Incremental behavior

The measured unchanged run in `repeat-timings.json` executed the full 159-test suite again: 25.7 seconds total, with 1.4 seconds in the native build, compared with the initial 90-second run and 45.3-second native stage. This is an existing-tree comparison, not a cold-build benchmark, and timings vary with machine load. The improvement does not depend on skipping tests.

`missing-output-probe.json` records deletion and successful regeneration of `wl-arm7-guest32/image-evidence.json`, a newer completion stamp, and 49 transitive headers in the aggregate depfile. The probe's build and all 159 tests completed successfully. Its shell subsequently failed because the bootstrap file had been edited while that shell was running; the stable bootstrap was rerun successfully with the complete suite afterward. The original console log is retained rather than removing that failure from the record.

Final verification: the unchanged ARM7 stamp was preserved (`unchanged-stamp.json`), no ARM7 compilation was scheduled, all 159 CTests passed freshly, no source bytecode caches reappeared, and only the aggregate ARM7 depfile remains. `validation-console.log` records the successful full rebuild after the final source changes; `repeat-console.log` records the subsequent successful unchanged run.

## Second reduction: remove copied source snapshots

The IRQ adaptation records previously embedded complete pre-edit and post-edit source text for nine original files, even though the differences total only 15 small edits. Replaced those snapshots with exact fragment replacements and SHA-256 guards for the original source, intermediate representation and corrected result. This removes redundancy without compressing or hiding executable adaptation logic in another file.

`cmake/native_sources.py` shrank from 1,713,183 to 289,476 bytes: **1,423,707 fewer bytes (83.1%)**. The CMake source/data footprint fell from 3,532,402 to 2,108,695 bytes, another 40.3% reduction from the first pass. Maintained file counts are unchanged in this second reduction.

Before removing the snapshots, captured the complete final adapted-output hashes for all nine files. The replacement produces byte-identical final outputs. Regression coverage in `tests/test_native_sources.py` checks these independent hashes and rejects both original-source drift and changed intermediate representations. `irq-deduplication.json` retains the before/after counters and output hashes; `irq-validation-console.log` records canonical build validation for this change.

Second-pass validation: `./build.sh` exited successfully, all 159 CTests passed, and all 121 native application images retained zero missing strong bindings. The 78-second timing is a rebuild after changing compiler recipes; it is not an unchanged-build or cold-build comparison.
