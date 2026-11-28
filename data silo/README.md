# Data silo

Compressed material for future investigations. The source archive and this index
are trackable in Git; the large build-history archive remains local and ignored.
The production build does not read these archives.

- `source-history.tar.xz`: historical docs, semantic-law corpus, architecture
  research, museum notes, old source snapshots and profiling backup. Original
  repository-relative paths are retained. Previous silo source snapshots are
  under `legacy/`; stale Python bytecode was discarded.
- `build-history.tar.gz`: historical cold-build traces, counters, logs, reports
  and probe source/IR. Compiled probes and caches were discarded. Members retain
  their original `build/game/logs/…` paths.

Both archives contain `__silo_manifest__.json` with member sizes and SHA-256s.
List or selectively restore evidence from the repository root:

```sh
tar -tJf "data silo/source-history.tar.xz"
tar -xJf "data silo/source-history.tar.xz" docs/semantic-law-corpus/README.md
tar -tzf "data silo/build-history.tar.gz"
# Restore one trace, using its exact recorded directory name:
# tar -xzf "data silo/build-history.tar.gz" build/game/logs/run-trace-…
```

Review historical code before restoring it over active files. The current build
contract and architecture are in `docs/BUILD.md`; current build optimization work
is in `docs/BUILD_CONTROLLABLE_WORK.md`. Required provider-test inputs are in
`tests/fixtures/`. Saves, cartridges and firmware remain outside the disposable
build tree in `local-runtime/`; the existing root save and default firmware were
also retained to preserve existing launch behavior.

`runtime-evidence.tar.gz` holds historical screenshots, audio, debug state and
runtime reports at their original `local-runtime/…` paths. It is local and ignored,
as is build history. Unlike the source/build archives, it has no hash manifest.
Distinct save and firmware snapshots are in `local-runtime/recovery.tar.gz`, with
a separate `manifest.json`; active launch inputs and plaza state remain unpacked.
The long build guide before condensation is preserved in `source-history.tar.xz`
under `before-runtime-docs-refresh/docs/BUILD.md`.
