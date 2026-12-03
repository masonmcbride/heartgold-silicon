"""Lower the complete ARM7 WL/WMSP image; never admit unresolved providers.

Uses guest32's code identities, argument proofs and strict assembly data parser.
No native SDK pointer or native OS structure is installed in original storage.
"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'compiler/guest32'), str(ROOT / 'cmake')]
from code_ids import allocate
from image import argument_liveness
from native_data_ir import parse, raw_layout, integer

PREFIX = 'HG_Wl32_'
DATA_MEMBERS = ('sub/asm/wireless_rodata.s', 'sub/lib/asm/wmsp_bss.s',
                'sub/asm/rtc_wvr_bss.s')


def lower_image(game, out, llvm, lowerer, members, *, private_storage=False):
    commands = []

    def run(command):
        command = list(map(str, command))
        result = subprocess.run(command, capture_output=True, text=True)
        commands.append(dict(command=command, exit=result.returncode,
                             stdout=result.stdout, stderr=result.stderr))
        (out / 'image-commands.json').write_text(json.dumps(commands, indent=2) + '\n')
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
        return result.stdout

    # Compiler measurements use the actual original translation units. The WL
    # and WMSP reconstructed headers are intentionally not merged into one TU.
    layouts = {}
    for member_name in ('wl_task.c', 'wmsp_system.c'):
        member = next(r for r in members if r['member'] == member_name)
        command = member['command']
        command = command[:-2]  # omit -o and its path
        command = [arg for arg in command if arg not in ('-S', '-emit-llvm')]
        dump = run([*command, '-Xclang', '-fdump-record-layouts-complete', '-fsyntax-only'])
        (out / (member_name + '.layouts.log')).write_text(dump)
        for block in dump.split('*** Dumping AST Record Layout'):
            name = re.search(r'^\s*0 \| struct (\w+)\s*$', block, re.M)
            size = re.search(r'\[sizeof=(\d+), align=(\d+)\]', block)
            if not name or not size:
                continue
            fields = {}
            for offset, declaration in re.findall(r'^\s*(\d+) \|   (\S[^\n]*)$', block, re.M):
                field = re.search(r'(\w+)$', declaration)
                if field:
                    fields[field[1]] = int(offset)
            layouts[name[1]] = dict(size=int(size[1]), align=int(size[2]), fields=fields)
    for name, size in (('OSContext', 72), ('_OSThread', 164), ('WlWork', 1684),
                       ('WlInitParam', 52), ('WmspWork', 5520), ('WlBssDesc', 64)):
        if layouts[name]['size'] != size:
            raise ValueError('changed original ARM7 layout: ' + name)
    if layouts['_OSThread']['fields']['stackTop'] != 116:
        raise ValueError('changed original ARM7 thread stack offset')
    (out / 'arm32-layouts.json').write_text(json.dumps(layouts, indent=2) + '\n')

    run([llvm / 'llvm-link', *[out / (Path(r['member']).stem + '.ll') for r in members],
         '-S', '-o', out / 'linked.ll'])
    run([lowerer, out / 'linked.ll', out / 'unused.ll',
         '--diagnose', out / 'description.json'])
    description = json.loads((out / 'description.json').read_text())
    functions = {f['key']: f for f in description['functions']}

    # Preserve veneer identities. Only destinations defined by this original
    # guest image can be resolved here. SDK services keep their original types
    # and remain obligations of the ARM7 execution environment.
    aliases = {}
    for member in members:
        for veneer in member['veneers']:
            previous = aliases.setdefault(veneer['veneer'], veneer['target'])
            if previous != veneer['target']:
                raise ValueError('conflicting veneer destinations')
    wrappers = ['target triple = "armv5-apple-darwin"',
                'target datalayout = "e-m:o-p:32:32-i64:64-n32-S64"']
    resolved = []
    for name, target in sorted(aliases.items()):
        source, dest = functions.get(name), functions.get(target)
        if not source or not dest or not dest['definition']:
            continue
        if source['definition'] or source['varargs'] or dest['varargs']:
            raise ValueError('unreviewed veneer definition: ' + name)
        if source['params'] != dest['params']:
            raise ValueError('internal veneer ABI mismatch: ' + name)
        # Original ARM veneers preserve machine lanes, not C return spellings.
        # A void veneer discards r0; a narrow scalar veneer observes its low bits.
        narrow = (source['return'].startswith('i') and dest['return'].startswith('i')
                  and int(source['return'][1:]) < int(dest['return'][1:]) <= 32)
        if source['return'] != dest['return'] and source['return'] != 'void' and not narrow:
            raise ValueError('unproved internal veneer result ABI: ' + name)
        types = source['params']
        if any(not isinstance(t, str) for t in types):
            raise ValueError('aggregate veneer ABI: ' + name)
        args = ', '.join(t + ' %a' + str(i) for i, t in enumerate(types))
        result = source['return']
        wrappers += [f'declare {dest["return"]} @{target}({", ".join(types)})',
                     f'define {result} @{name}({args}) {{',
                     ('  ' if dest['return'] == 'void' else '  %value = ') +
                     f'call {dest["return"]} @{target}({args})']
        if narrow:wrappers.append(f'  %result = trunc {dest["return"]} %value to {result}')
        wrappers += ['  ret void' if result == 'void' else f'  ret {result} '+('%result' if narrow else '%value'), '}']
        resolved.append(dict(veneer=name, target=target, params=types, result=result))
    (out / 'internal-veneers.ll').write_text('\n'.join(wrappers) + '\n')
    run([llvm / 'llvm-link', out / 'linked.ll', out / 'internal-veneers.ll',
         '-S', '-o', out / 'image.ll'])
    run([lowerer, out / 'image.ll', out / 'unused.ll',
         '--diagnose', out / 'description.json'])
    description = json.loads((out / 'description.json').read_text())
    functions = {f['key']: f for f in description['functions']}

    # Anchored data must agree with *every* original address comment, including
    # the gap/alignment before a later label. No sequential packing fallback.
    sections, placements, known, hashes = [], {}, {}, {}
    for relative in DATA_MEMBERS:
        source = game / relative
        blocks = parse(source)
        raw, labels, refs = raw_layout(blocks)
        anchors = {}
        for name, address in re.findall(
                r'^([A-Za-z_.$][\w.$]*):\s*;\s*0x([0-9A-Fa-f]{8})',
                source.read_text(), re.M):
            if name in labels:
                section, offset = labels[name]
                anchors.setdefault(section, set()).add(int(address, 16) - offset)
        for section, data in raw.items():
            bases = anchors.get(section, set())
            if len(bases) != 1:
                raise ValueError('unproved ARM7 section placement: ' + relative + section)
            base = next(iter(bases))
            if not any(begin <= base and base + len(data) <= end for begin, end in
                       ((0x03800000, 0x03810000), (0x06000000, 0x06020000))):
                raise ValueError('ARM7 data outside original WRAM/loaded wireless image')
            if any(base < old['base'] + len(old['data']) and old['base'] < base + len(data)
                   for old in sections):
                raise ValueError('overlapping ARM7 sections')
            sections.append(dict(source=relative, section=section, base=base,
                                 data=bytearray(data), refs=refs))
            for name, (owner, offset) in labels.items():
                if owner != section:
                    continue
                if name in known:
                    raise ValueError('duplicate ARM7 data identity: ' + name)
                known[name] = base + offset
                placements[name] = dict(offset=base + offset, size=len(data) - offset)
        hashes[relative] = hashlib.sha256(source.read_bytes()).hexdigest()

    # Address-taken entries in original task/command tables must participate in
    # the same guest dispatcher as pointers materialized by the original C.
    for section in sections:
        for (owner, _), (expression, _) in section['refs'].items():
            if owner != section['section']:
                continue
            if expression in functions:
                if not functions[expression]['definition']:
                    raise ValueError('table references an undefined original function: ' + expression)
                functions[expression]['address_taken'] = True
    identities = allocate(functions)
    liveness = argument_liveness(functions)
    codes = [dict(f, address=identities[key], native=PREFIX + f['name'],
                  used_flat=liveness[key]) for key, f in sorted(functions.items())]
    (out / 'catalog.json').write_text(json.dumps(dict(codes=codes), indent=2) + '\n')

    # Do not silently reinterpret a C declaration whose original assembly label
    # has a different spelling. Such source reconstruction discrepancies are
    # explicit blockers, never guessed aliases.
    globals_ = {}
    private_cursor = 0x037f8000
    private_records = []
    missing_data = []
    for global_ in description['globals']:
        name = global_['name']
        if private_storage and name not in placements and global_['definition']:
            alignment=global_['alignment']
            private_cursor=(private_cursor+alignment-1)&~(alignment-1)
            placements[name]=dict(offset=private_cursor,size=global_['size'])
            private_records.append(dict(name=name,**placements[name]))
            private_cursor+=global_['size']
            if private_cursor>0x037fc000:raise ValueError('ARM7 private globals exceed reserved shared WRAM')
        if name not in placements:
            missing_data.append(name)
            continue
        place = placements[name]
        if global_['size'] > place['size']:
            raise ValueError('ARM7 original data extent mismatch: ' + name)
        globals_[name] = place
    (out / 'abi.json').write_text(json.dumps(dict(version=1, calls={}, exports={},
                                                globals=globals_)) + '\n')
    if private_storage:
        for f in codes:
            if f['name']=='OS_CreateThread' and f['definition']:
                f.update(return_hook='g32_bind_thread_context',return_arguments=[0,3,4])
        (out / 'catalog.json').write_text(json.dumps(dict(codes=codes),indent=2)+'\n')
        (out / 'private-storage.json').write_text(json.dumps(private_records,indent=2)+'\n')
    (out / 'native-abi.ll').write_text('target datalayout = "e-p:64:64"\n')
    run([lowerer, out / 'image.ll', out / 'lowered.ll', '--guest-externals',
         '--prefix', PREFIX, '--abi', out / 'abi.json', '--native-ir', out / 'native-abi.ll',
         '--image', out / 'catalog.json', *(['--typed-state'] if private_storage else [])])
    run([llvm / 'opt', '-passes=verify', '-disable-output', out / 'lowered.ll'])
    run([llvm / 'clang', '-O2', '-c', out / 'lowered.ll', '-o', out / 'wireless.o'])

    names = dict(known, **{key: identities[key] for key in functions})
    lines = ['#include <stdint.h>', '#include <string.h>',
             'extern void *g32_resolve(void *,uint32_t,uint32_t,uint32_t);']
    defined_globals={g['name'] for g in description['globals'] if g['definition']}
    for name, place in sorted(globals_.items()):
        if name in defined_globals:continue # The lowerer emits these identities.
        # LLVM/Mach-O retain the original $ characters in original identifiers.
        lines.append(f'const uint32_t {PREFIX}address_{name} = {place["offset"]}u;')
    loaders, data_evidence = [], []
    for i, section in enumerate(sections):
        data = section['data']
        relocations = []
        for (owner, offset), (expression, width) in section['refs'].items():
            if owner != section['section']:
                continue
            value = names.get(expression)
            if value is None:
                value = integer(expression, names)
            data[offset:offset + width] = value.to_bytes(width, 'little')
            relocations.append(dict(offset=offset, expression=expression, width=width, value=value))
        name = PREFIX + 'data_' + str(i)
        lines.append(f'static const unsigned char {name}[] = {{' + ','.join(map(str, data)) + '};')
        loaders.append(f'memcpy(g32_resolve(ram,{section["base"]}u,{len(data)}u,0),{name},{len(data)}u);')
        data_evidence.append(dict(source=section['source'], section=section['section'],
                                  address=section['base'], size=len(data),
                                  sha256=hashlib.sha256(data).hexdigest(), relocations=relocations))
    lines.append('void HG_Wl32_LoadOriginalData(void *ram) {\n' + '\n'.join(loaders) + '\n}')
    (out / 'data.c').write_text('\n'.join(lines) + '\n')
    run([llvm / 'clang', '-O2', '-c', out / 'data.c', '-o', out / 'data.o'])
    run([llvm / 'llvm-ar', 'rcsD', out / 'wireless-audit.a', out / 'wireless.o', out / 'data.o'])
    definitions = set()
    imports = set()
    for object_ in ('wireless.o', 'data.o'):
        definitions.update(run([llvm / 'llvm-nm', '--defined-only', '--extern-only',
                                '--just-symbol-name', out / object_]).splitlines())
        imports.update(run([llvm / 'llvm-nm', '--undefined-only', '--just-symbol-name',
                            out / object_]).splitlines())
    unresolved = sorted(imports - definitions)
    evidence = dict(stage='complete ARM7 image lowering and original-data relocation',
                    provider_admitted=False, frontend_members=len(members),
                    original_definitions=sum(f['definition'] for f in functions.values()) - len(resolved),
                    internal_veneers=resolved, assembly_sources=hashes,
                    sections=data_evidence, missing_data=missing_data,
                    unresolved_imports=unresolved,
                    runtime_verified=False)
    evidence['unresolved_provider_contracts'] = [
        dict(name=f['name'], target=aliases.get(f['name'], f['name']),
             params=f['params'], result=f['return'], sign_return=f['sign_return'])
        for f in functions.values()
        if '_' + PREFIX + f['name'] in unresolved
    ]
    (out / 'image-evidence.json').write_text(json.dumps(evidence, indent=2) + '\n')
    print(f'ARM7 image: {evidence["original_definitions"]} original functions lowered; '
          f'{len(resolved)} internal veneers; {len(unresolved)} unresolved imports; NOT ADMITTED')
    return evidence


def check_closure(path):
    """An audit artifact cannot authorize linking an incomplete live backend."""
    evidence = json.loads(Path(path).read_text())
    missing = evidence['unresolved_provider_contracts']
    if missing or evidence['missing_data']:
        print('ARM7 provider closure BLOCKED:', len(missing), 'SDK/provider imports;',
              len(evidence['missing_data']), 'data identities')
        for requirement in missing:
            print('  ' + requirement['name'] + ' -> ' + requirement['target'])
        return 1
    print('ARM7 symbol closure passed; execution/memory/IRQ/lifecycle admission still required')
    return 0


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-closure', type=Path, required=True)
    raise SystemExit(check_closure(parser.parse_args().check_closure))
