#!/usr/bin/env -S uv run --script
# /// script
# requires-python = "==3.12.12"
# dependencies = []
# ///
"""Clear Wonder Cards, pending gifts and receipt history in the current native save.

Close the game first. Party/PC Pokemon, story progress and Mystery Gift menu
unlock state are preserved. This is for the migrated HeartGold Silicon layout,
not arbitrary downloaded DS saves. With no path, edit the canonical save.
"""
import argparse
import os
from pathlib import Path
import stat
import sys
import struct
import tempfile

from migrate_pokemon_abi_save import BANK_SIZE, FOOTER, MAGIC, SIZES, crc16, make_layout, specs

if sys.implementation.name != 'cpython' or sys.version_info[:3] != (3, 12, 12):
    raise SystemExit('Use uv run tools/clear_mystery_gift.py; CPython 3.12.12 is required.')

ROOT = Path(__file__).resolve().parents[1]
ROWS = make_layout(SIZES)
GIFT = ROWS[27]
SECTORS = specs(ROWS)


def validate(data):
    if len(data) != 2 * BANK_SIZE:
        raise ValueError('Expected a raw 512 KiB save in the migrated native layout')
    for bank in range(2):
        base = bank * BANK_SIZE
        for slot, (offset, size) in enumerate(SECTORS):
            start, footer = base + offset, base + offset + size - FOOTER.size
            _, stored_size, magic, stored_slot, checksum = FOOTER.unpack_from(data, footer)
            if (stored_size, magic, stored_slot) != (size, MAGIC, slot):
                raise ValueError(f'Bank {bank}, sector {slot}: unsupported layout or invalid footer')
            if crc16(data[start:footer]) != checksum:
                raise ValueError(f'Bank {bank}, sector {slot}: checksum mismatch')
        start = base + GIFT['offset']
        end = start + GIFT['size'] - 4
        if crc16(data[start:end]) != struct.unpack_from('<H', data, end)[0]:
            raise ValueError(f'Bank {bank}: Mystery Gift checksum mismatch')


def clear_mystery_gift(data):
    validate(data)
    result = bytearray(data)
    for bank in range(2):
        base = bank * BANK_SIZE
        start = base + GIFT['offset']
        end = start + GIFT['size'] - 4
        # Receipt flag 0x7ff controls menu state rather than an event receipt.
        unlocked = result[start + 255] & 0x80
        result[start:end] = bytes(end - start)
        result[start + 255] = unlocked
        struct.pack_into('<H', result, end, crc16(result[start:end]))
        # Preserve sector counter/size/magic/slot; replace only its checksum.
        offset, size = SECTORS[0]
        footer = base + offset + size - FOOTER.size
        struct.pack_into('<H', result, footer + FOOTER.size - 2,
                         crc16(result[base + offset:footer]))
    validate(result)
    return bytes(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('save', nargs='?', type=Path,
                        default=ROOT / 'local-runtime/source-cartridge.nds.sav')
    args = parser.parse_args()
    temporary = None
    try:
        path = args.save.resolve(strict=True)
        original = path.read_bytes()
        cleared = clear_mystery_gift(original)
        if cleared == original:
            print('Mystery Gift is already clear; save unchanged.')
            return
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.' + path.name + '.', delete=False) as output:
            temporary = Path(output.name)
            output.write(cleared)
            output.flush()
            os.fsync(output.fileno())
        temporary.chmod(stat.S_IMODE(path.stat().st_mode))
        if path.read_bytes() != original:
            raise ValueError('Save changed during editing; close the game and try again')
        os.replace(temporary, path)
        print(f'Cleared Mystery Gift in both banks; checksums valid: {path}')
    except (OSError, ValueError) as error:
        parser.exit(1, f'Error: {error}\n')
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
