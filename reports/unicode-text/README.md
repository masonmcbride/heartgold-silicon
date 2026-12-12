# Multilingual text, naming input, and Wonder Card deletion

The canonical `./build.sh` completed with **161/161 CTests passing**, 121 native
images and 19,018 required application imports, with none missing. Final logs
and timings are retained here. No production build tree or binary was archived.

The existing English font has 509 glyphs. The native font adapters now fall back
to cached CoreText glyphs for missing characters, then use the original game's
two-bit tile decompression and active text palette. Original supported glyphs
continue through the cartridge font. No font assets or third-party font runtime
were added. Both Korean archive titles remain unchanged:

- Shinsegae: `색이 다른 전설의 포켓몬 라이코`
- CGV: `내가 선택한 전설의 포켓몬 라이코`

The codec retains original Generation IV character IDs, corrects reconstruction
errors in the pinned Korean character mapping, and assigns stable unused IDs
for additional BMP characters. Supplementary characters use a reserved surrogate
pair representation. The generated tables remain build artifacts. Their hash
is checked to protect extended names already saved by this port.

On naming screens, **⌘U** opens a native text field with macOS input-method
support; **⌘V** pastes a replacement name. The game still confirms and saves it.
Names use the original storage limits and NFC normalization; excessive input,
invalid UTF-8, control characters and noncharacters are rejected. Pasting clears
the unused name cells, and backspace deletes supplementary characters atomically.
Traditional `鳳王` and simplified `凤王` both encode and render. No Pokémon was
renamed or deleted, and the save file was not edited by this work.

The Wonder Card album previously narrowed callback addresses into 32-bit menu
values. The native adapter now uses small action IDs and resolves full callback
addresses, including Trash and its confirmation. Original pending-gift warnings,
card removal, receipt history and normal saving remain in the game code.

The existing offline save tool also accepts `--event raikou`,
`--event raikou-shinsegae`, `--event raikou-cgv`, or `--event arceus`. With the game
closed, this removes the selected cards, associated pending gifts and receipt
bits from both banks while repairing checksums. Other events and party/PC data
are preserved. Without `--event`, the existing clear-all behavior remains.

Validation covers both real event titles, Korean mapping corrections, the full
printable BMP mapping, CJK and supplementary characters, normalization, input
limits, malformed input and name queue lifecycle. The native fixture compiles
the actual adapted game font routines with the original palette decompressor
and control-code parser. It checks glyph widths, multiline/control handling,
palette use, unchanged original glyph routing, zero-width text, paired-character
backspace, and album actions at real 64-bit addresses. Save tests check selective
removal, idempotence, both CRC layers, CLI options and preservation of all bytes
outside the selected records and necessary checksums.

![Actual cached glyph tiles enlarged three times](glyphs.png)

The preview comes from the actual raster cache, rather than a game screenshot.
Visual inspection caught an initial vertical flip; regression checks now verify
orientation at both supported test heights. One concurrent desktop focus test
failed during an intermediate run, passed alone, and passed in the final full
suite; its isolated recheck log is retained. A live gameplay reception/deletion
or naming session was not automated, to avoid interrupting the user's game.

Coverage depends on installed fonts. Full complex-script shaping, bidirectional
layout and multi-character emoji shaping are not implemented. Stock DS games do
not understand the port's extended character mappings. The pinned upstream tree
was preserved; the five native adaptation changes are reviewable in
[`game-changes.patch`](game-changes.patch), with before/after hashes in
[`adaptations.json`](adaptations.json).
