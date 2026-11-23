# HeartGold Silicon: native save editing and CRC validation

**Status:** Verified working on 2026-11-20: a modified native save passed the game's save validation and loaded successfully. The user confirmed that the CRC-corrected file worked. Access to the Wi-Fi Plaza itself was **not separately confirmed** in the recorded exchange.

## The problem

A conventional completed Pokémon HeartGold `.sav` (512 KiB) could not simply replace the save produced by the current ARM64 `heartgold-silicon` executable. The native build lays out serialized game data differently because chunk-size functions depend on native `sizeof(...)` and alignment. Attempts to transplant whole sectors, append padding, or modify progression bytes without valid checksums resulted in **“This save file will be erased due to corruption or damage.”**

**Working solution:** Patch *only the necessary progression bits* in a **copy of the known-working native save**, retain its layout and other data, and compute **both affected main-sector CRC16s with the actual running native executable**. The PC-storage sectors need no changes if their bytes are untouched.

## Preserve the baseline

- Verified original native save (user-provided backup): `heartgold_original_backup.sav` — 524,288 bytes; SHA-256 `d0bbc705ca2a4090e4a2a7ddca81491ebb411c9b2ddfa4b01d61f9b918c67472`.
- Standard completed save: `completed.nds.sav` — 524,288 bytes; SHA-256 `6f70eb0ee066b6a108de7c0d586f844f59bf81ec2cf8a580c9bdfc1bf8008eaf` (not directly readable by native runtime).
- Successfully loaded patch filename: `heartgold_wifi_unlock_native_crc_fixed.nds.sav`.
- **Do not assume a file merely named `source-cartridge.nds.sav` is the baseline:** an uploaded copy with that name was an *experimental modified* file, not the verified original. Confirm its SHA-256 before use.
- Do **not** overwrite the original native save; always edit a distinct copy. Do not accept the game's erase prompt for a rejected experimental file.

## Native save layout observed with LLDB

`SaveData_InitSubstructs()` calculates per-chunk offsets using `GetSaveChunkSizePlusCRC(i)`:

```c
size = hdr[i].sizeFunc();
size = ((size + 3) & ~3) + 4;
```

`SaveArrayHeader` is 16 bytes. Native `SaveChunkHeader` stride in compiled disassembly is 24 bytes. There are **42 save chunks**: indices 0–40 in main save (slot 0), index 41 in PC storage (slot 1). Main slot and PC slot are each duplicated in the other 256 KiB half of the cartridge save.

| Value | Native working save | Standard completed DS save |
|---|---:|---:|
| Main sector size | `0xF714` | `0xF628` |
| Main footer offset (copy 1) | `0xF704` | `0xF618` |
| PC storage start | `0xF800` | `0xF700` |
| PC sector size | `0x12314` | `0x12310` |
| PC footer offset (copy 1) | `0x21B04` | `0x21A00` |
| Second half offset | `0x40000` | `0x40000` |
| Footer magic | `0x20060623` | `0x20060623` |

The native main-sector size is **236 bytes** greater; the native PC sector size is **4 bytes** greater. The 256-byte difference between PC-storage start positions includes 0x100-alignment of block starts: **do not confuse the 236-byte chunk-size difference with a 256-byte offset shift**.

The observed full native chunk layout (`offset size`, hex; slot 0 except last):

```text
00 00000 0006C    01 0006C 00030    02 0009C 005CC
03 00668 007A0    04 00E08 00450    05 01258 00084
06 012DC 00344    07 01620 001EC    08 0180C 00884
09 02090 002E4    10 02374 01404    11 03778 00024
12 0379C 00838    13 03FD4 00464    14 04438 0010C
15 04544 00624    16 04B68 001C4    17 04D2C 00174
18 04EA0 003F0    19 05290 0162C    20 068BC 00014
21 068D0 0006C    22 0693C 000FC    23 06A38 00BCC
24 07604 00EA4    25 084A8 008C4    26 08D6C 00FFC
27 09D68 01724    28 0B48C 006A4    29 0BB30 0002C
30 0BB5C 0000C    31 0BB68 00044    32 0BBAC 0000C
33 0BBB8 0000C    34 0BBC4 0065C    35 0C220 00604
36 0C824 01298    37 0DABC 00B84    38 0E640 00084
39 0E6C4 0013C    40 0E800 00F04    41 0F800 12304 (slot 1)
```

These values are **specific to the executable inspected on 2026-11-20**. Re-extract them if `sizeof` logic or the compiled binary changes.

## Progression patch

Original game source:

- `upstream/pokeheartgold/include/player_data.h`: `PlayerProfile.johtoBadges` is a `u8`.
- `upstream/pokeheartgold/src/player_data.c`: `PlayerProfile_SetBadgeFlag(profile, badge_no)` sets `johtoBadges |= 1 << badge_no` for badge numbers 0–7. **Zephyr Badge: OR with `0x01`**.
- `upstream/pokeheartgold/include/constants/flags.h`: `FLAG_HIDE_WIFI_CLUB_CLOSED_LADY = 0x193`.
- `upstream/pokeheartgold/files/fielddata/script/scr_seq/scr_seq_0859_T22GYM0101.s`: the Falkner Gym script sets this flag upon victory.
- `upstream/pokeheartgold/include/save_vars_flags.h`: `SaveVarsFlags` comprises `u16 vars[NUM_VARS]` then `u8 flags[NUM_FLAGS / 8]`.
- `upstream/pokeheartgold/src/save_vars_flags.c`: `Save_VarsFlags_SetFlagInArray` does `flags[flagId / 8] |= 1 << (flagId % 8)` after locating the flag-array base.
- Native `SAVE_FLAGS` is **chunk 04**, starting at `0xE08` (not necessarily the start of the bitfield; vars precede flags).

For flag `0x193`, the byte index *within the flags array* is `0x32` (50 decimal), and the bit is `0x08`. Its absolute file offset requires the actual `NUM_VARS` and the layout of that chunk; **do not guess the absolute address**. Similarly, derive the actual PlayerProfile offset from source/LLDB rather than guessing the badge file address. The previously successful patch changed the badge and flag byte in **both main-sector copies** (four data bytes total).

Setting this flag strongly suggests removal of the Wi-Fi Club closed attendant; the observed success verifies **loading the patched save**, not every remaining prerequisite for the Plaza.

## Footer format and CRCs

Footer defined in `upstream/pokeheartgold/include/save.h`:

```c
struct SaveChunkFooter {
    u32 count;
    u32 size;
    u32 magic;
    u16 slot;
    u16 crc;
}; // 16 bytes
```

The footer's CRC is the **last two bytes** (`+0xE`). For this native save:

- First main footer: `0xF704`, CRC at **`0xF712`**.
- First PC footer: `0x21B04`, CRC at `0x21B12`.
- Second main footer: `0x4F704`, CRC at **`0x4F712`**.
- Second PC footer: `0x61B04`, CRC at `0x61B12`.

Do not overwrite the footer's `count`, `size`, `magic`, or `slot` values.

The source's `ValidateSaveSectorFooter()` checks size, magic, slot, and finally calls `SaveArray_CalcCRC16MinusFooter()` to compare against the stored CRC at footer `+0xE`. The live compiled implementation used a CRC that **did not match our assumed `binascii.crc_hqx(..., 0xffff)` result**; therefore **get the CRC from the running native implementation** (or first prove a reproducing independent algorithm) rather than relying on a guessed CRC variant.

### Proven debugger method

In the inspected binary, `ValidateSaveSectorFooter + 240` (`+0xF0`) is the instruction:

```asm
ldrh w8, [x8, #0xe]    ; stored footer CRC (preceding instruction)
subs w8, w0, w8       ; compare native-calculated CRC in w0 with stored CRC in w8
```

The following command uses a function-entry breakpoint, then dynamically sets a breakpoint at `current PC + 240`. **Do not use `breakpoint set -n ... -o 240`** (`-o` means one-shot), `--name` together with `--address`, or `thread until --offset` (unsupported on the user's LLDB). Avoid absolute load addresses because of ASLR. macOS does not necessarily have `timeout` installed.

```bash
cd ~/w/cs/fun/heartgold-silicon && (
  HEARTGOLD_SAVE="$PWD/local-runtime/heartgold_wifi_unlock_preserve_native_crc.nds.sav" \
  HEARTGOLD_CARTRIDGE="$PWD/local-runtime/source-cartridge.nds" \
  HEARTGOLD_FIRMWARE="$PWD/local-runtime/runtime-firmware.bin" \
  lldb -b \
    -o 'breakpoint set -n ValidateSaveSectorFooter' \
    -o run \
    -o 'script f=lldb.frame; t=f.GetThread().GetProcess().GetTarget(); b=t.BreakpointCreateByAddress(f.GetPC()+240); print("CRC BREAKPOINT:",b.GetNumLocations())' \
    -o 'breakpoint disable 1' \
    -o continue -o 'register read w0 w8' \
    -o continue -o 'register read w0 w8' \
    -o continue -o 'register read w0 w8' \
    -o continue -o 'register read w0 w8' \
    -o quit \
    -- ./build/game/heartgold 2>&1 |
    grep -E 'CRC BREAKPOINT|stop reason|w0 =|w8 =|error:' | tail -24
) | tee >(pbcopy)
```

At `+240`, **`w0` is the calculated CRC and `w8` the saved CRC**. The four invocations observed were main 1, PC 1, main 2, PC 2.

Observed values **before fixing** (specific to the exact progression-patched save discussed):

| Sector | Calculated (`w0`) | Stored (`w8`) | Result |
|---|---|---|---|
| Main copy 1 | `0x1581` | `0xD701` | Fail |
| PC copy 1 | `0xE401` | `0xE401` | Pass |
| Main copy 2 | `0x00C1` | `0xC241` | Fail |
| PC copy 2 | `0xE401` | `0xE401` | Pass |

On the **untouched working original**, first main sector read `w0 = w8 = 0xD701`. That proves the native calculation works for the original and that changing bytes without updating footer CRC invalidates it.

**Successful fix:** write `0x1581` (little-endian bytes `81 15`) at file offset `0xF712` and `0x00C1` (little-endian bytes `C1 00`) at `0x4F712`, *in the specific `heartgold_wifi_unlock_preserve_native_crc.nds.sav` file whose calculated CRCs were just observed*. These numbers **are not general-purpose checksums** and must be recalculated if any bytes differ. PC-sector checksums remained unchanged because PC data wasn't touched.

A bounded patcher for this **exact previously measured candidate** (makes a new copy; does not modify input) is:

```bash
cd ~/w/cs/fun/heartgold-silicon && python3 - <<'PY'
from pathlib import Path
import struct
src = Path('local-runtime/heartgold_wifi_unlock_preserve_native_crc.nds.sav')
out = Path('local-runtime/heartgold_wifi_unlock_native_crc_fixed.nds.sav')
b = bytearray(src.read_bytes())
assert len(b) == 0x80000, 'Unexpected save length'
assert struct.unpack_from('<H', b, 0xF712)[0] == 0xD701
assert struct.unpack_from('<H', b, 0x4F712)[0] == 0xC241
struct.pack_into('<H', b, 0xF712, 0x1581)
struct.pack_into('<H', b, 0x4F712, 0x00C1)
assert not out.exists(), f'Refusing to overwrite {out}'
out.write_bytes(b)
print(f'Wrote {out} ({len(b)} bytes)')
PY
```

For any new edits, first compute their native CRC values under LLDB and use *those* numbers, not the constants above.

## Common failure modes established

1. **Padding the 236 bytes arbitrarily:** breaks internal chunk boundaries. Native layout differs across the save; PC block begins at a differently aligned address.
2. **Using the completed DS save as the base:** sector sizes/offsets differ, so metadata validation can fail before story progression is considered.
3. **Setting flags/badges but leaving CRCs untouched:** rejected; LLDB proved calculated/stored mismatch.
4. **Using an assumed CRC16-CCITT initialization:** rejected for this native build; independently verify exact runtime CRC first.
5. **Only fixing one redundant main copy:** both main sectors' bytes changed, so calculate and update both CRCs separately.
6. **Blind LLDB breakpoint flags:** `-o` is one-shot; `--name` with `--address` is invalid; ASLR means fixed absolute PC addresses are brittle.
7. **Output filters masking errors:** if a command seems to do nothing, re-run without `grep` or inspect raw LLDB output; do not assume it succeeded.

## Verification and next work

- **Verified:** the user reported that `heartgold_wifi_unlock_native_crc_fixed.nds.sav` worked after the main-sector CRCs were repaired.
- **Not verified in the recorded exchange:** whether the blocking Wi-Fi Club NPC disappeared or whether the Wi-Fi Plaza itself was entered. The two progression changes came from original source references, but other conditions may exist.
- **Engineering debt:** native serialization should not depend on host `sizeof` if compatibility with actual Nintendo DS saves is desired. Document explicit guest/DS layouts and investigate cross-ABI field padding separately. That is **not required** for a narrow progression edit to a known-good native save.
