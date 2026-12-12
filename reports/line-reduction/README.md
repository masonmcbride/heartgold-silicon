# Source-line reduction

This pass reduces physical compiler/CMake source from **29,855 to 24,523 lines**, removing **5,332 lines (17.9%)**. The requested 8,000-line target has **not** been reached. The compiler remains 12 files and CMake remains 15 files.

The source adapter fell from **6,147 to 1,003 lines (83.7%)**. This is the main architectural change: one checked patch engine replaces many per-source transformation functions and stacked `adapt()` wrappers. Reusable ARM frontend corrections, asset type conversion, native storage emission and source-batch publication remain ordinary Python functions.

## What changed

- Native source edits and SDK edits share one implementation of complete input-hash validation, ordered nonoverlapping line edits and complete output-hash validation. Native records also pin auxiliary original inputs. The three existing cross-file dependencies remain checked and participate in batch receipts.
- All **918 production native inputs** and **11 SDK output modes**, including reference graphics and palette variants, reproduce the baseline implementation byte for byte. `source-equivalence.json` and `sdk-equivalence.json` record independent expected output hashes. The original 882-source audit continues to match its earlier, independently recorded hashes.
- Two checkout-dependent paths use a project-root placeholder in the stored template. Their hashes validate the canonical template before path expansion. Relocation regression coverage checks a different checkout path, and the catalogue contains no absolute workspace path.
- Shared catalogues are decoded once per file identity in each process. The cache observes device, inode, size, modification time and change time. Gzip trailer corruption remains an error. CMake consumes the same decoded data and declares the compressed catalogue as an input, including the generated audio source.
- Eighty-seven Python CTest declarations use a shared CMake helper. All **159 test commands and properties are identical** to the previous declarations (`cmake-test-equivalence.json`).
- Removed 136 lines of helpers with no remaining maintained caller, including the old GameSpy-specific transformation already represented by the unified source rules. `dead-api-candidates.json` records the reviewed candidates.
- Regression tests now validate public adapted outputs and independent object bytes instead of mocking deleted intermediate transformation functions. The original AC allocation-layout proof retains its pre-host source variant as test data, not a production alternative. Allocation, callback-copy and cleanup execution checks remain in place.

## Accounting

Physical source lines use the same definition as the baseline: Python, C, C++, headers, CMake scripts and `CMakeLists.txt`, including comments and blank lines. JSON and compressed metadata are excluded from source-line counts and included in byte counts.

The patch catalogue retains the required C/C++/assembly replacement text as data. This is not elimination of that generated native implementation. Its decoded JSON is **1,051,541 bytes**, stored in **293,629 bytes** of deterministic gzip. The previous catalogue was 613,674 bytes of uncompressed JSON. The combined compiler/CMake footprint, including retained data, fell from **5,550,635 to 4,930,012 bytes**, approximately **11.2%**. `baseline.json` and `after.json` retain exact counters; source-line reduction must not be described as an equivalent reduction in total logic or decoded metadata.

No production implementation was moved into another repository folder, no packed Python execution or minified source was introduced, and no test or supported production target was removed. The complete original source implementations are not stored as replacement snapshots; records contain line edits and input/output hashes.

The remaining largest files implement LLVM lowering/analysis (3,556 lines), image compilation and cache/publication orchestration (3,436), native data parsing/layouts (2,691), the main CMake graph (2,231), provider compilation/completion (2,101), and native image linking/validation (1,572). Reaching 8,000 lines would require a further redesign of those systems; this change does not establish a safe path to that total.

## Inspecting and updating recipes

Display the maintained source catalogue in readable JSON:

```sh
python3 -B cmake/native_image_graph.py --task catalogue | python3 -m json.tool
```

To review a replacement recipe for an existing native source, prepare the edited source body without the generated leading `#line`, then run:

```sh
python3 -B cmake/native_sources.py --task patch --kind native \
  --name src/example.c --original upstream/pokeheartgold/src/example.c \
  --adapted /tmp/edited-example.c
```

The command prints a validated recipe and leaves the catalogue unchanged. Explicit `--write` atomically updates the existing registered entry. SDK entries use `--kind sdk` with the SDK mode as `--name`. Existing auxiliary input pins are preserved; update them explicitly when approving a changed auxiliary original. The registered source lists remain metadata owned by the build.

Whole-source guards now reject any changed original input, including whitespace, before publication. The previous implementation sometimes accepted unrelated changes after checking specific fragments. This stricter rule matches the production requirement for pristine pinned upstream repositories.

## Build constraints and validation

Every production build uses `./build.sh` and the existing canonical `build/game` directory. No alternate production/profiling build tree or historical binary archive was created. Existing logs and measurement records remain available. Runtime inputs in `local-runtime` retain their recorded starting hashes.

Final validation and repeat-build results are recorded beside this report. Timings describe existing-tree builds and must not be presented as controlled cold-build speedups. Desktop gameplay requires `HEARTGOLD_CARTRIDGE`; automated compilation, ABI, object and runtime fixture checks are separate evidence.

Final validation passed **all 159 CTests**, with 121 native images, 19,018 required strong application imports and zero missing bindings. The 836-member frozen ABI file is unchanged. The subsequent unchanged build also freshly passed all 159 tests: **29.2 seconds total**, including **2.1 seconds native** and **20.3 seconds testing**. The preceding pass measured 29.1 seconds total / 1.95 seconds native; these runs do not demonstrate an additional overall build speedup. `validation.json`, `validation-timings.json`, and `repeat-timings.json` retain the results. Gameplay was not exercised because `HEARTGOLD_CARTRIDGE` is absent.
