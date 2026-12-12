# Serialized NitroSystem resource ABI audit

This change fixes the shared serialized-resource boundary. The failing overlay
120 call site and graphics transfers are left intact. All pinned source and
cartridge files remain unchanged.

## Implemented boundary

`hardware_drivers/g2d/resource_wire.h` documents the original fixed-width DS
records with compile-time size/offset assertions. `resource_native.c` reuses the
existing NCGR/NCLR, NANR and NCER decoders, constructs aligned native descriptors,
and retains borrowed pixel/OAM/palette/animation payloads in the original file.
No relocation writes are made to the original resource.

The public `NNS_G2dGetUnpacked*` entry points now return these views, including
direct callers that bypass the higher-level `GfGfxLoader` adaptations. The
existing higher-level owner-tail and sprite extra-data decoders remain in use;
they reuse the same maintained parsers. This does not replace the original
resource manager or change resource contents.

A view cache belongs to its original `Heap_Alloc`/`Heap_AllocAtEnd` allocation,
not to an overlay or a single global scratch descriptor. Repeated requests return
the same view. `Heap_Free`, `Heap_FreeExplicit`, and `Heap_Destroy` release its
native allocations. Shrinking an unused tail retains valid views; truncating
retained resource bytes is diagnosed before the allocation is shortened. Borrowed
payloads remain valid until the original owner is freed. This preserves the
original asynchronous ownership contract; it does not make use after owner
release valid. Calls from outside the game Heap API must call
`HG_ResourceRelease` before freeing their file, as the tests do. Static resources
may retain their view for process lifetime.

Void in-place unpack APIs cannot expand a 24-byte serialized record to a 32-byte
native record safely. Their remaining supported use is idempotent unpacking of
an already decoded native descriptor. Internal callers now use the allocating
GetUnpacked boundary. Passing an undecoded wire descriptor to a void unpack API
fails explicitly instead of corrupting the resource. Source search found no
external game callers of these void unpackers.

The generated common headers serve the executable and all overlays. In
particular `UserExCellAttrBank.pCellAttrArray` now declares a table of native
pointers, matching the maintained TACU decoder. No overlay-local alternate types
or call-site pointer repairs are introduced. The animation decoder is a separate
shared translation unit instead of being defined inside `sprite.c`.

## Per-format matrix

Offsets below refer to payload starts unless stated otherwise. `u32` fields stay
four bytes even on ARM64. Counts refer to the audited pinned `files/` tree after
NARC extraction and LZ10 decompression, not to independently played scenarios.

| Format | Serialized layout and offset origins | Native representation / verified correction | Consumers and lifetime | Validation and remaining uncertainty |
|---|---|---|---|---|
| NCGR (6,229) | CHAR 24 bytes; data offset u32 at +20, relative to CHAR payload; original pixels can start at +24. | Native 32 bytes, pointer +24. Direct GetUnpackedCharacterData and GetUnpackedBGCharacterData previously cast the wire bytes and relocated using u32/native pointer fields. Both construct an immutable view now. | G2d image loaders, SpriteResource, GfGfxLoader, WildEffect_LoadCharData and overlay-120 VBlank task; raw owner survives deferred task. | Six authentic files, both direct entry points, exact raw-offset resolution, both failing VBlank assets (0x3000/0x1800), repeated decode, simultaneous resources and deferred consumption. Gameplay not validated. |
| NCLR (3,780) | PLTT 16 bytes; data u32 at +12 relative to PLTT payload. PCMP has count u16, index-table offset u32 at +4 relative to PCMP payload. | Native PLTT 24 bytes, pointer +16; PCMP table pointer +8. Fix direct palette/compression getters using existing parser. Compressed physical palette size is distinguished from declared capacity. | Palette proxies, GfGfxLoader and SpriteResource; original allocation owns borrowed colors/index data. | Four authentic files in new test plus existing palette-owner/partial-palette regressions. Not every PCMP variant is represented by those four files. |
| NSCR (1,506) | Four u16 fields and u32 size; inline rawData starts +12. No serialized pointer. | Existing native layout already matches the wire. Retain inline data; validate block and payload bounds. No pointer widening or relocation is applied. | BG tilemaps, GfGfxLoader, LoadRectToBgTilemapRect; caller retains raw owner until copying is complete. | Four authentic files and immutable-byte tests. This format is not the NCGR pointer-layout defect. |
| NCER (978) | Bank 24; cells 8 (standard) / 16 (bounds); bank-relative cells/VRAM/extended offsets. OAM offsets relative to end of cell records. VRAM transfer records 8. TACU pointer entries 4. | Native bank 48; cells 16 / 24; OAM records remain 6. Direct getter reuses maintained NCER parser. Shared indexer now uses native strides for both cell types. TACU pointer table uses full-width pointers and a corrected shared declaration. | G2d cell animation/transfer, SpriteResource, GfGfxLoader and Easy Chat; view follows raw owner; existing extra-data views retain their original cleanup. | Four authentic files plus existing name-entry standard/bounded banks and VRAM/TACU tests. The maintained decoder rejects nonzero string-bank offsets; none are covered by authentic fixtures. |
| NANR (962) | Bank 24; sequence 16; frame 8. Bank-relative arrays/contents; sequence frames relative to frame-array base; frame contents relative to content base. TAAU nested attributes use extension-relative offsets. | Native bank 48; sequence 24; frame 16; native nested sequence/frame attribute tables. Direct getter now reuses existing bounded NANR decoder, removing in-place truncating relocation. | SpriteList, GfGfxLoader, SpriteResource and G2d anim controllers. Shared parser implementation is linked independently. | Four authentic files; repeated decode, every sequence/frame content pointer and unchanged bytes; existing decoder covers nested TAAU. Unknown extension signatures remain unsupported. |
| NMCR (0) | Bank 20; cells 8; hierarchy 8. Outer offsets bank-relative; cell hierarchy offsets relative to hierarchy-array base. Optional TACU uses extension-relative pointer tables. | Native bank 40; cells 16; hierarchy remains 8; construct native cell and TACU pointer tables. Fix verified u32/in-place relocator and stride assumptions. | MultiCell SpriteResource/GetUnpackedMultiCellBank; native view follows original raw owner. | Constructed two-cell hierarchy/TACU test, nested repeated unpack, >4GiB. No authentic NMCR exists in scanned cartridge tree; no gameplay claim. |
| NMAR (0) | Same ABNK bank/sequence/frame encoding and offset origins as NANR; multi-cell animation contents are type-specific scalar payloads. | Shared GetUnpackedMCAnimBank path uses the existing NANR parser and native records. | Multi-cell animation controllers and SpriteResource; owner lifetime as NANR. | Constructed NMAR container using authentic ABNK bytes. No authentic NMAR or full multi-cell animation playback tested. |
| NSBTX (1,157) | 16-byte file header; file-relative u32 block table. TEX0 contains fixed-width u32 texture/compressed/index/palette offsets and u16 dictionary offsets; GPU allocation keys remain u32. | Wire/native resource records already match. No NCGR-style pointer field exists. Existing byte-pointer accessors resolve TEX0-relative offsets without narrowing. | NNS_G3dGetTex, G3d texture loader, GX_LoadTex / GX_LoadTexPltt. Raw file retained through upload; VRAM keys do not own file memory. | Four authentic files, exact block pointer and texture/palette ranges above 4GiB, unchanged bytes. Fixed header/TEX0/dictionary assertions. Does not validate all VRAM bank configurations. |
| NSBMD (1,542) | File-relative block table; model-set dictionary contains set-relative model offsets; models contain model-relative SBC/material/shape/envelope offsets. Dictionary entry header is dict-relative; entries have fixed-unit stride. | Existing material/dictionary/Patricia accessors already adapted to full-width arithmetic. No new widening of serialized model records. | G3d model/material accessors, MapProp/character rendering, GX texture upload; raw model retained while render objects use it. | Four authentic files plus existing real intro-model dictionary/alpha mutation test (both Patricia lookup paths). Exact model/texture pointers checked. Not every model command stream replayed. |
| NSBCA (287) | File-relative animation block; block-relative dictionary animation offset; animation-relative joint offset/data tables and compressed frame scalar arrays. All resource fields fixed-width. | Existing native accessors retain wire layouts and use byte-pointer arithmetic. No additional pointer-width defect verified. | NNS_G3dGetAnmByIdx, NNSi_G3dAnmObjInitNsBca and joint evaluators; original file must outlive animation object. | Four authentic files; every top-level animation dictionary entry resolves to exact offset above 4GiB. Existing initializer relocation tests. New test does not evaluate every joint/frame. |
| NSBTA (185) | Same file/block dictionary origins; texture-SRT records contain scalar flags and animation-relative data offsets, not native pointers. | No additional pointer-width defect verified; preserve fixed record layout. | NNSi_G3dAnmObjInitNsBta and texture-matrix evaluators; resource borrowed by animation object. | Four authentic files; all animation dictionary entries checked. Full frame evaluation not added. |
| NSBTP (189) | Same outer origins; animation-relative u16 texture/palette-name and frame-value offsets; fixed-size dictionary records. | Existing accessor uses full-width base + fixed-width offsets; preserve wire records. | NNSi_G3dAnmObjInitNsBtp, GetTexPatAnmData/Name/FV and texture-pattern evaluator. | Four authentic files; all animation dictionary entries checked. Nested frame/name consumers source-audited, not all frames executed by new test. |
| NSBMA (58) | Same outer origins; material-color dictionary records and animation-relative scalar key arrays. | Verified leftover `(u32)pDict` null guard changed to uintptr_t. It was an integer null test, not NCGR-style descriptor relocation. Other wire records stay fixed-width. | NNSi_G3dAnmObjInitNsBma/material-color evaluator; resource borrowed while object lives. | Four authentic files; all animation dictionary entries checked; existing initializer relocations. No claim that null-guard truncation caused a historical crash. |
| NSBVA (4) | Same outer origins; animation header followed by fixed-width visibility bit data. | No pointer-bearing wire descriptor to widen; existing full-width block/animation accessors retained. | NNSi_G3dAnmObjInitNsBva and visibility evaluator; file retained through use. | All four authentic files; every dictionary entry checked. Per-frame visibility output not newly replayed. |
| NFTR (0; additionally discovered) | FINF 20 (three file-relative u32 pointers at +8/+12/+16); CWDH widths +8, next u32 +4; CMAP mapInfo +12, next u32 +8. CGLP fixed bytes. | Native FINF 32; width table +16; mapInfo +16. Verified old font relocator wrote/added through native pointer fields at DS offsets. New aligned FINF/glyph/width/map copies resolve file-relative linked blocks; detect dangling links/cycles. Pre-1.1 rotation adjustment applies only to native glyph copy. | NNSi_G2dGetUnpackedFont/NNS_G2dFontInit and font code mapping/measurement; raw owner plus native copies released together. Game's custom font binaries are not NFTR. | Constructed old-version FINF/CGLP/CWDH/CMAP test above 4GiB, repeated decode, unused-tail shrink, byte preservation. No authentic NFTR in scan. |

## Previous crash sites: evidence kept separate

* **WildEffectBgLoader_VBlankTask:** the supplied live register recovery is
  direct evidence of the NCGR defect. The new regression extracts this exact
  function from pinned `src/field/encounter_effect_wild.c`, runs its three states,
  and checks original pixels from NARC `a/1/0/9` members 161 and 164. The callback
  executes unchanged; both owners survive until completion.
* **EasyChatAppView_LoadSpriteGraphics:** pinned source loads NCGR member 9,
  palette member 10, NCER member 7 and NANR member 8. Existing focused character
  and palette tests cover the retained loader boundary. The historical evidence
  also mentions a NARC member overflow with an unresolved producer. A common
  loading path is established; identity of the historical crash cause is not.
* **GX_LoadTex:** NSBTX/NSBMD TEX0 offsets are fixed-width and already resolved
  with byte pointers. libntr's SDK_PORT branch uses full-width mapped VRAM bases.
  Historical evidence H05 reports null **destination** during intro texture DMA,
  which does not establish an NCGR source-pointer defect. Authentic TEX0 pointer
  tests pass; historical bank-mapping failure remains unproven by this work.
* **GXS_LoadBG0Scr:** NSCR contains inline bytes, not an NCGR-style pointer.
  `LoadBgVramScr` passes the caller's tilemap directly; SDK_PORT uses a u64 BG
  base. Existing BG teardown lifetime adaptation cancels a pending transfer when
  its tilemap buffer is freed. Moving the Python script entry point to the end
  makes this previously appended adaptation effective for normal CLI generation.
  This is a distinct deferred-lifetime mechanism. No supplied trace is sufficient
  to attribute every prior BG0 failure to it.
* **BlitBitmapRect4Bit:** the pinned blitter works on runtime Bitmap.pixels, not
  a Nitro descriptor; its macro adds scalar tile offsets to the existing native
  pointer. Its producer could hand it a bad resource pointer or a freed buffer,
  but the supplied history does not establish which. No speculative blitter
  change was made, and this report does not mark the historical failure fixed.

## Reproducing verification

```sh
./build.sh
ctest --test-dir build/game --output-on-failure -R 'resource_abi|native_g3_dictionary|native_nnsys_data|native_adaptations'
```

The resource test is compiled with AddressSanitizer and UndefinedBehaviorSanitizer
and fails on sanitizer errors. It asserts all file allocations exceed 4 GiB,
checks whole-file bytes before/after repeated loads, native sizes/offsets/strides,
multiple live owners, exact resource pointer resolution, owner and heap cleanup,
and the original deferred callback. Constructed cases are explicitly labeled;
they are not authentic cartridge files. A fixture manifest records provenance,
compression state and SHA-256 for each authentic sample. The scanner inventories
16,877 files, but the new C regression exercises 50 selected samples, not all
16,877 assets.

Final evidence is recorded in `validation.json`, `save-validation.json`,
`manifest.json`, and `consumer-index.json`. Build logs remain in
`build/game/logs`. Gameplay validation was omitted at the user's request. A
separate disposable-save process was launched and later exited normally, but no
fishing, battle, Bag, summary or overworld completion is claimed.

The production save was already modified relative to Git before this task.
This work does not revert it. Before/after hashes record protection during the
validation session; the disposable path was `/tmp/heartgold-resource-abi/disposable.nds.sav`.

## Normal launch, preserving local Plaza configuration

```sh
./run_cmd --plaza --debug
```

This uses the existing launcher and its local service/auth settings, plus the
normal production save. `--plaza` starts/reuses the configured local services;
`--debug` launches LLDB. Use `./run_cmd --debug` when local Plaza services are
already running or are not needed. No resource-specific environment override or
LLDB register patch is required. This change does not alter the auth file,
firmware, cartridge or launcher configuration.
