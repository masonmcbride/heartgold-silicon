# Korean shiny Raikou over virtual wireless

The two archived Korean Raikou cards are installed as separate, selectable virtual-radio stations. HeartGold was launched with the Shinsegae station selected. Card reception and Pokémon collection remain normal in-game actions; setup did not inject gifts or Pokémon into the save.

| Event | OT trainer ID | Card ID | Station distribution checksum |
| --- | ---: | ---: | --- |
| Shinsegae | 09180 | 28 | `9900` |
| CGV movie theaters | 12160 | 30 | `1acc` |

Both contain shiny level-30 Rash Raikou, Korean language, fixed OT 크라운시티, Pressure, Micle Berry, and Zap Cannon / Aura Sphere / ExtremeSpeed / Weather Ball. The gift Pokémon and all Wonder Card metadata retain their archived values. The existing `0x1d80` recipient mask already includes HeartGold and SoulSilver; no compatibility edits were needed.

## Receive them

```sh
./run_cmd --gift raikou-shinsegae
```

At the title menu choose **Mystery Gift → Receive Gift → Get via Wireless**, confirm reception and allow the game to finish saving. Continue the game and speak to the deliveryman in a Poké Mart with an open party slot. Save normally, quit, then receive the other event:

```sh
./run_cmd --gift raikou-cgv
```

`./run_cmd --gift arceus` selects the original Arceus broadcast. Plain `./run_cmd` keeps the previous Arceus default. Run one game instance at a time. Explicit `HEARTGOLD_RADIO_STATION` overrides still work when `--gift` is omitted.

Before launch, both save banks contained the existing card 19 and had no receipt flag for cards 28 or 30. Two card slots were available, so no cards or receipt flags were cleared. The save matched its initial hash after installation and the full test run. `save-before.json` records that hash and the preserved pre-reception save backup. Subsequent user reception is expected to change the save normally.

The cards retain Korean text. This build uses English game assets, whose fonts may not display all Korean characters. The named launcher options distinguish the stations without translating the archived cards or Pokémon.

## Provenance and representation

Source: Project Pokémon's [Shinsegae event page](https://projectpokemon.org/home/files/file/232-movie-2011-crown-raikou-shinsegae/) and [CGV event page](https://projectpokemon.org/home/files/file/3755-movie-2011-crown-raikou-cgv/), with data from its [EventsGallery Korean Generation IV archive](https://github.com/projectpokemon/EventsGallery/tree/master/Released/Gen%204/Wondercards/KOR).

The exact source filenames, Git blob identities, immutable blob API URLs, decoded archive SHA-256 values and resulting PCD SHA-256 values are in `archive-sources.json`. Downloaded bytes were checked against the archive's Git blob hashes before conversion.

EventsGallery stores these cards as decoded `.wc4` files. As explained in the [gallery documentation](https://github.com/projectpokemon/EventsGallery#where-are-the-gen-4-pcd-files), their embedded Pokémon is decoded rather than stored in its on-cartridge encrypted form. The radio encoder now accepts `.wc4` inputs: it verifies the decoded Pokémon checksum, shuffles the four data blocks according to the personality value and encrypts the boxed and party segments with the Generation IV cipher. This changes only the representation of bytes 8–243. Decrypting the PCDs with the original game's code reproduces every byte of the downloaded archive cards.

The resulting 856-byte PCDs are inputs to the same 936-byte extended payload, RC4, Nintendo vendor-information elements, ten beacon frames, channel 7 and station MAC used by the existing Arceus process. `beacons-raikou-shinsegae` and `beacons-raikou-cgv` are under `local-runtime/distributions`. Arceus's original card and frames remain unchanged.

## Verification

- `tests/test_radio_distribution.py` uses the pinned game's actual `GetSubstruct`, `_MonDecryptSegment`, `_MonEncryptSegment` and `MonEncryptionLCRNG` functions in an ASan/UBSan native decoder. Both complete decoded cards match the external archive SHA-256 values. The test also checks all 32 personality block selectors, corruption rejection, Raikou identities/shininess/moves, exact beacon reassembly and byte-identical Arceus encoding.
- `tests/wireless/test_original_beacon.py` now runs the original Nintendo information-element parser and scan-descriptor construction over all ten frames from each of the three stations. All 30 frames preserve their game-information bytes and the expected distribution IDs. `original-parser.log` retains the standalone result.
- `./build.sh` passed **all 160 CTests** in the sole canonical `build/game` directory. Native binding validation retained **121 images, 19,018 required strong imports and zero missing bindings**. `build.log`, `testing.log` and `timings.json` retain the results.
- `runtime-shinsegae.log` records the real cartridge/save launch, desktop readiness and original ARM7 initialization with `errors=0x0`, `WM_callback_ready=1`. No live in-game reception or Poké Mart redemption is claimed by these automated checks.
