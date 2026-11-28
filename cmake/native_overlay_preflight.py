"""Reject native images that would initialize before original FS activation."""
import argparse
from pathlib import Path
import struct

def validate(image):
    data = image.read_bytes()
    if len(data)<32:
        raise SystemExit('Truncated Mach-O header')
    magic, cpu, subtype, kind, commands, command_bytes, flags, reserved = struct.unpack_from('<8I',data)
    if magic != 0xfeedfacf or cpu != 0x0100000c or kind != 6:
        raise SystemExit('Expected an ARM64 Mach-O dylib')
    end=32+command_bytes
    if end>len(data):raise SystemExit('Truncated Mach-O load commands')
    cursor=32
    for _ in range(commands):
        if cursor+8>end:raise SystemExit('Truncated Mach-O load command')
        command,size=struct.unpack_from('<II',data,cursor)
        if size<8 or cursor+size>end:raise SystemExit('Invalid Mach-O load command size')
        if command==0x19: # LC_SEGMENT_64; section_64 flags describe init/fini/TLS.
            if size<72:raise SystemExit('Truncated Mach-O segment')
            count=struct.unpack_from('<I',data,cursor+64)[0]
            if 72+count*80>size:raise SystemExit('Truncated Mach-O sections')
            for index in range(count):
                kind=struct.unpack_from('<I',data,cursor+72+index*80+64)[0]&255
                if kind in (9,10) or 0x11<=kind<=0x16:
                    raise SystemExit('Native overlay has automatic initialization/termination or TLS')
        cursor+=size
    if cursor!=end:raise SystemExit('Mach-O load command size mismatch')
    print('Native overlay preflight passed:', image.name)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--otool',required=True) # compatibility with existing callers
    p.add_argument('image',type=Path)
    a=p.parse_args()
    validate(a.image)
