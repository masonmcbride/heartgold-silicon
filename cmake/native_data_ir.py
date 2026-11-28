"""Strict data-only assembly IR. Pointer widths require explicit ABI metadata.

Parsing never interprets a symbolic word as a native pointer automatically.
All source offsets and aliases are retained until a reviewed layout is applied.
"""
import ast
from dataclasses import dataclass, field
from pathlib import Path
import re


@dataclass
class Item:
    kind: str
    value: object
    width: int = 0
    line: int = 0


@dataclass
class Block:
    symbol: str
    section: str
    line: int
    items: list = field(default_factory=list)
    public: bool = False
    before_alignment: int = 1


def integer(value, names=None):
    value = value.strip()
    # Literal data dominates original assembly. Avoid constructing an AST for
    # each byte/word; expressions still use the same checked evaluator below.
    if re.fullmatch(r'[+-]?(?:0[xX][0-9a-fA-F]+|[1-9][0-9]*|0+)', value):
        return int(value, 0)
    import operator
    operators = {ast.Add:operator.add, ast.Sub:operator.sub, ast.Mult:operator.mul, ast.BitOr:operator.or_,
                 ast.BitAnd:operator.and_, ast.LShift:operator.lshift, ast.RShift:operator.rshift}
    def visit(node):
        if isinstance(node, ast.Name) and names is not None and node.id in names:
            return names[node.id]
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd, ast.Invert)):
            return {ast.USub:operator.neg, ast.UAdd:operator.pos, ast.Invert:operator.invert}[type(node.op)](visit(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in operators:
            return operators[type(node.op)](visit(node.left), visit(node.right))
        raise ValueError('not an integer constant expression: '+value)
    try:
        return visit(ast.parse(value, mode='eval').body)
    except SyntaxError as error:
        raise ValueError('invalid expression: '+value) from error


def expand_local_data_macros(text):
    """Expand only source-local, positional, data-directive macros.

    No includes, conditionals, recursion, token concatenation or instructions
    are interpreted here. Unsupported assembler languages remain blockers.
    """
    macros, output, current = {}, [], None
    for raw in text.splitlines():
        line=raw.split('//',1)[0].strip()
        match=re.fullmatch(r'\.macro\s+(\w+)(?:\s+(.+))?',line)
        if match:
            if current: raise ValueError('nested local macro definition')
            name,args=match.groups()
            params=[p.strip() for p in args.split(',')] if args else []
            if name in macros or len(params)!=len(set(params)) or any(not re.fullmatch(r'\w+',p) for p in params):
                raise ValueError('unsupported local macro declaration')
            current=(name,params,[])
            output.append('');continue
        if line=='.endm':
            if not current: raise ValueError('unmatched .endm')
            macros[current[0]]=current[1:];current=None
            output.append('');continue
        if current:
            if line and not re.match(r'^\.(?:word|long|byte|short|hword|space|zero|skip|balign|p2align)\b',line):
                raise ValueError('unsupported local macro body: '+line)
            current[2].append(line);output.append('');continue
        # Assembler sources can use tabs between opcode and operands.
        parts=line.split(None,1)
        name=parts[0] if parts else '';args=parts[1] if len(parts)>1 else ''
        if name not in macros:
            output.append(raw);continue
        params,body=macros[name]
        values=[v.strip() for v in args.split(',')] if args else []
        if len(values)!=len(params):raise ValueError('local macro argument count: '+name)
        mapping=dict(zip(params,values))
        def substitute(match):
            if match[1] not in mapping:raise ValueError('unknown local macro parameter')
            return mapping[match[1]]
        expanded=[re.sub(r'\\(\w+)',substitute,entry) for entry in body]
        if any('\\' in entry for entry in expanded):raise ValueError('unsupported local macro substitution')
        output.append('\n'.join(expanded))
    if current:raise ValueError('unterminated local macro')
    return '\n'.join(output)


def parse(source, text=None, constants=None):
    """Includes are declaration-only; reject macros, instructions and unknown ops."""
    source = Path(source)
    blocks, public, section = [], set(), None
    pending_alignment = {}
    widths = {'byte':1, 'short':2, 'hword':2, '2byte':2, 'word':4,
              'long':4, '4byte':4, 'quad':8, '8byte':8}
    text=source.read_text() if text is None else text
    if re.search(r'^\s*\.macro\b',text,re.M):text=expand_local_data_macros(text)
    for number, raw in enumerate(text.splitlines(), 1):
        quoted, escaped, stop = False, False, len(raw)
        for i,char in enumerate(raw):
            if escaped: escaped=False; continue
            if char=='\\' and quoted: escaped=True; continue
            if char=='"': quoted=not quoted
            if not quoted and (char==';' or raw[i:i+2]=='//'):
                stop=i;break
        line=raw[:stop].strip()
        if line.startswith('//') or not line:
            continue
        context = f'{source}:{number}: {blocks[-1].symbol if blocks else "<no label>"}: {line}'
        try:
            # ELF symbol classification is metadata, not a data record.
            # Preserve it as a recognized declaration; the Mach-O data
            # backend determines symbol export and section ownership.
            if line.startswith(".type "):
                match = re.fullmatch(
                    r"\.type\s+([A-Za-z_.$][\w.$]*),\s*"
                    r"[@%](function|object|notype|tls_object)",
                    line
                )
                if not match:
                    raise ValueError(
                        "Unsupported ELF symbol-type declaration: " + line
                    )
                continue
            if line.startswith(('.include ', '#include ')):
                continue
            if line == '.text':
                section = None
                continue
            if line in ('.rodata', '.data', '.bss'):
                section = line
                continue
            if re.fullmatch(r'[A-Za-z_.$][\w.$]*:', line):
                name = line[:-1]
                if any(b.symbol == name for b in blocks):
                    raise ValueError('duplicate label')
                if section is None:
                    raise ValueError('label outside data section; executable assembly requires translation')
                blocks.append(Block(name, section, number, before_alignment=pending_alignment.pop(section,1)))
                continue
            directive = re.fullmatch(r'\.(\w+)\s*(.*)', line)
            if not directive:
                raise ValueError('executable instruction or unsupported macro')
            op, args = directive.groups()
            if op in ('public', 'global', 'globl', 'extern'):
                if not re.fullmatch(r'[A-Za-z_.$][\w.$]*', args):
                    raise ValueError('expected one symbol declaration')
                if op != 'extern': public.add(args)
                continue
            if op in ('balign','align','p2align') and section and (not blocks or blocks[-1].section!=section):
                parts=args.split(',')
                align=integer(parts[0]);align=align if op=='balign' else 1<<align
                if len(parts)>2 or (len(parts)==2 and integer(parts[1])!=0) or align<=0 or align & (align-1):
                    raise ValueError('unsupported alignment/fill')
                pending_alignment[section]=max(pending_alignment.get(section,1),align)
                continue
            if not blocks or blocks[-1].section != section:
                raise ValueError('storage/alignment before data label')
            block = blocks[-1]
            if op == 'size':
                parts = args.split(',')
                if (len(parts)!=2 or parts[0].strip()!=block.symbol or
                        re.sub(r'\s+', '', parts[1])!='.-'+block.symbol):
                    raise ValueError('unsupported symbol size annotation')
                # ELF symbol extent metadata has no Mach-O storage effect. The
                # reviewed source_size contract still guards the original bytes.
                continue
            if op in widths:
                for arg in args.split(','):
                    arg = arg.strip()
                    try:
                        value = constants[arg] if constants and arg in constants else integer(arg)
                    except ValueError:
                        if not re.fullmatch(r'[A-Za-z_.$][\w.$]*(?:\s*[+-]\s*(?:0x[0-9A-Fa-f]+|[0-9]+))?', arg):
                            raise ValueError('unsupported relocation expression: '+arg)
                        block.items.append(Item('symbol', arg, widths[op], number))
                    else:
                        width = widths[op]
                        if not -(1 << (width*8-1)) <= value < (1 << (width*8)):
                            raise ValueError('integer does not fit directive')
                        block.items.append(Item('bytes', (value % (1 << (width*8))).to_bytes(width,'little'), width, number))
            elif op in ('ascii', 'asciz', 'string'):
                value = ast.literal_eval(args)
                if not isinstance(value, str): raise ValueError('expected string literal')
                block.items.append(Item('bytes', value.encode('latin1') + (b'' if op=='ascii' else b'\0'), line=number))
            elif op in ('space', 'skip', 'zero'):
                parts = args.split(',')
                sofar, label_offsets, _ = raw_layout(blocks)
                names = {name:offset for name,(sec,offset) in label_offsets.items() if sec==section}
                names['__location__'] = len(sofar[section])
                expression = re.sub(r'(?<![\w.])\.(?![\w.])', '__location__', parts[0])
                size = integer(expression,names); fill = integer(parts[1]) if len(parts)==2 else 0
                if len(parts)>2 or size<0 or not 0<=fill<=255:
                    raise ValueError('invalid storage extent/fill')
                if section=='.bss' and fill: raise ValueError('initialized BSS')
                block.items.append(Item('space', (size, fill), line=number))
            elif op in ('balign', 'align', 'p2align'):
                parts = args.split(',')
                align = integer(parts[0]); align = align if op=='balign' else 1<<align
                if len(parts)>2 or (len(parts)==2 and integer(parts[1])!=0) or align<=0 or align & (align-1):
                    raise ValueError('unsupported alignment/fill')
                block.items.append(Item('align', align, line=number))
            else:
                raise ValueError('unsupported data directive .'+op)
        except (ValueError, SyntaxError) as error:
            raise ValueError(context+': '+str(error)) from error
    defined = {b.symbol for b in blocks}
    # Original files often declare symbols owned by other data members as public.
    for block in blocks: block.public = block.symbol in public
    return blocks


def raw_layout(blocks):
    """Original bytes/offsets and symbolic fixups; no native ABI decisions."""
    sections, labels, references = {}, {}, {}
    for block in blocks:
        if block.symbol in labels:
            raise ValueError('duplicate original data label: '+block.symbol)
        data = sections.setdefault(block.section, bytearray())
        data.extend(bytes((-len(data)) % block.before_alignment))
        labels[block.symbol] = (block.section, len(data))
        for item in block.items:
            if item.kind == 'align': data.extend(bytes((-len(data)) % item.value))
            elif item.kind == 'space': data.extend(bytes([item.value[1]])*item.value[0])
            elif item.kind == 'bytes': data.extend(item.value)
            else:
                references[(block.section,len(data))] = (item.value,item.width)
                data.extend(bytes(item.width))
    return sections, labels, references


# Ordered source fields. Native offsets/padding follow the ARM64 C ABI; each
# tuple is (consumer member, pointer or fixed-width integer).
ABI_SCHEMAS = {
    'OverlayManagerTemplate': [('init','pointer'),('exec','pointer'),('exit','pointer'),('ovy_id','u32')],
    'PCBoxSubApp': [('start','pointer'),('end','pointer'),('nextState','u32')],
    'PCBoxGridLayout': [('hitboxes','pointer'),('dpadBoxes','pointer'),('callbacks','pointer')],
    'BallCapsuleEditorMenuItem': [('msgId','u32'),('func','pointer')],
}


def schema_layout(name):
    if name not in ABI_SCHEMAS:
        raise ValueError('Unknown native ABI structure: '+name)
    source = native = 0
    fields = []
    for member, kind in ABI_SCHEMAS[name]:
        width = 8 if kind == 'pointer' else 4
        native += (-native) % width
        fields.append((member, kind, source, native, width))
        source += 4
        native += width
    return source, native + (-native) % 8, fields


def abi_assertions(name):
    """Assertions to compile in the actual declaration's translation unit."""
    _, size, fields = schema_layout(name)
    checks = [f'sizeof({name}) == {size}', f'_Alignof({name}) == 8']
    for member, _, _, offset, width in fields:
        checks += [f'__builtin_offsetof({name}, {member}) == {offset}',
                   f'sizeof((({name} *)0)->{member}) == {width}']
    return '\n'.join(f'_Static_assert({check}, "{name} native data ABI");' for check in checks)+'\n'


def resolve_policy(policy, data, relocations):
    """Expand explicitly selected semantic policies; never infer pointer meaning."""
    if 'kind' not in policy:
        return policy
    kind = policy['kind']
    allowed = {'kind','expected_entries','expected_native_size','pointer_addends'}
    if kind == 'native_struct': allowed.add('type')
    if policy.keys() - allowed:
        raise ValueError('Unknown native policy fields')
    count = policy.get('expected_entries',1)
    if type(count) is not int or count <= 0:
        raise ValueError('Invalid native policy entry count')
    if kind == 'native_pointer_array':
        stride, native_stride = 4, 8
        fields = [('', 'pointer', 0, 0, 8)]
    elif kind == 'native_struct':
        stride, native_stride, fields = schema_layout(policy.get('type',''))
    else:
        raise ValueError('Unknown native policy: '+kind)
    if len(data) != count * stride:
        raise ValueError('Native policy source extent changed')
    pointers, padding = [], {}
    for index in range(count):
        cursor = index * native_stride
        for _, field_kind, offset, native_offset, width in fields:
            original = index * stride + offset
            target = index * native_stride + native_offset
            if target > cursor: padding[original] = target - cursor
            if field_kind == 'pointer': pointers.append(original)
            cursor = target + width
        if cursor < (index+1)*native_stride:
            padding[(index+1)*stride] = (index+1)*native_stride-cursor
    if policy.get('expected_native_size', count*native_stride) != count*native_stride:
        raise ValueError('Incorrect expected native size')
    # Zero words are permitted NULL fields; other constants cannot become pointers.
    if any(o not in pointers or w != 4 for o, (_, w) in relocations.items()):
        raise ValueError('Relocation outside native pointer field')
    return dict(source_size=len(data), alignment=8, pointers=pointers,
                padding=padding, pointer_addends=policy.get('pointer_addends',{}))


def native_blocks(source, layouts=None, text=None, constants=None, *, records=None):
    """Apply explicit record fields to parsed bytes, using the shared validator IR.

    A layout lists pointer offsets (including NULL), padding before source offsets,
    and optional zero-storage growth. No symbolic word is widened without a field.
    """
    layouts = layouts or {}
    if records is None:
        records = parse(source, text, constants)
    unknown = layouts.keys() - {r.symbol for r in records}
    if unknown: raise ValueError(f'{source}: layout has unknown labels: {sorted(unknown)}')
    sections, labels, refs = raw_layout(records)
    # Labels in each section follow emission order. Compute extents backwards,
    # then consume relocations forwards, rather than rescanning every suffix
    # and the complete relocation table for every record.
    ends=[0]*len(records)
    next_offset={section:len(data) for section,data in sections.items()}
    for index in range(len(records)-1,-1,-1):
        section,start=labels[records[index].symbol]
        ends[index]=next_offset[section]
        next_offset[section]=start
    section_refs={section:[] for section in sections}
    for (section,offset),value in refs.items():
        section_refs[section].append((offset,value))
    positions={section:0 for section in sections}
    result = []
    for index, record in enumerate(records):
        section, start = labels[record.symbol]
        end=ends[index]
        entries=section_refs[section];position=positions[section]
        relocations={}
        while position<len(entries) and entries[position][0]<end:
            offset,value=entries[position]
            if offset>=start:relocations[offset-start]=value
            position+=1
        positions[section]=position
        data = bytes(sections[section][start:end])
        if section == '.bss' and any(data):
            raise ValueError('Nonzero initializer in BSS: '+record.symbol)
        layout = resolve_policy(layouts.get(record.symbol,{}), data, relocations)
        unknown = layout.keys()-{'source_size','pointers','member_pointers','pointer_addends','padding','native_size','alignment','edits','public','section','label_alignment','segment'}
        align = layout.get('alignment',record.before_alignment)
        if unknown or not isinstance(align,int) or align<=0 or align & (align-1):
            raise ValueError(f'{source}:{record.line}: {record.symbol}: invalid ABI layout metadata')
        if 'source_size' in layout and len(data)!=layout['source_size']:
            raise ValueError(f'{source}:{record.line}: {record.symbol}: source extent changed')
        pointers = set(layout.get('pointers',[]))
        members = set(layout.get('member_pointers',[]))
        if (len(members)!=len(layout.get('member_pointers',[])) or pointers & members or
                any(type(o) is not int or o<0 or o+8>len(data) for o in members)):
            raise ValueError(f'{source}:{record.line}: {record.symbol}: invalid member pointer fields')
        if members and 'alignment' in layout and align<8:
            raise ValueError(f'{source}:{record.line}: {record.symbol}: native member pointer requires eight-byte alignment')
        addends = {int(k): v for k, v in layout.get('pointer_addends', {}).items()}
        if any(o not in pointers or type(v) is not int for o, v in addends.items()):
            raise ValueError(f'{source}:{record.line}: {record.symbol}: invalid pointer addend contract')
        padding = layout.get('padding',{})
        context=f'{source}:{record.line}: {record.symbol}: '
        if len(pointers)!=len(layout.get('pointers',[])):
            raise ValueError(context+'duplicate pointer field')
        pointers |= members
        label_align=layout.get('label_alignment',1)
        if not isinstance(label_align,int) or label_align<=0 or label_align & (label_align-1):
            raise ValueError(context+'invalid label alignment')
        if any(not isinstance(o,int) or not 0<=o<=len(data) or
               not isinstance(n,int) or n<0 or any(p<o<p+(8 if p in members else 4) for p in pointers)
               for o,n in padding.items()):
            raise ValueError(context+'invalid padding offset/extent')
        if layout.get('segment','__DATA') not in ('__TEXT','__DATA'):
            raise ValueError(context+'unsupported native segment')
        edits=layout.get('edits',[])
        previous=-1
        for edit in sorted(edits,key=lambda e:e['offset']):
            begin=edit['offset'];expected=edit['expected'];replacement=edit['replacement']
            if (begin<=previous or begin<0 or begin+len(expected)>len(data) or
                any(type(v) is not int or not 0<=v<=255 for v in expected+replacement)):
                raise ValueError(context+'overlapping or invalid ABI edits')
            previous=max(begin,begin+len(expected)-1)
        if not addends.keys() <= relocations.keys():
            raise ValueError(context+'pointer addend lacks relocation')
        if any(width!=4 or offset not in pointers for offset,(value,width) in relocations.items()):
            raise ValueError(f'{source}:{record.line}: {record.symbol}: symbolic field lacks reviewed pointer/offset ABI')
        if any(offset<0 or offset+4>len(data) for offset in pointers) or any(
                a<b<a+(8 if a in members else 4) for a in pointers for b in pointers):
            raise ValueError(f'{source}:{record.line}: {record.symbol}: invalid/overlapping pointer fields')
        for member in members:
            # Original direct member constants contain a code relocation and a
            # zero this adjustment. Apple ARM64 uses a native code pointer and
            # an eight-byte encoded adjustment. Nonzero/virtual encodings need
            # separate call-ABI lowering and must never be guessed from words.
            if data[member+4:member+8]!=bytes(4) or member+4 in relocations:
                raise ValueError(context+'nonzero/virtual member pointer requires call-ABI lowering')
            if member in relocations and not re.fullmatch(r'[A-Za-z_.$][\w.$]*',relocations[member][0]):
                raise ValueError(context+'member code address requires an unmodified function relocation')
        native, numeric, targets = [], [], []
        offset = 0
        while offset<len(data):
            if offset in padding:
                native.append(('bytes',[0]*padding[offset]))
            if offset in members and sum(8 if k=='pointer' else len(v) for k,v in native)%8:
                raise ValueError(context+'native member pointer field must be eight-byte aligned')
            if offset in pointers:
                if data[offset:offset+4]!=bytes(4):
                    raise ValueError(f'{source}:{record.line}: {record.symbol}: nonzero pointer initializer requires relocation')
                if offset in relocations:
                    target = relocations[offset][0]
                    match = re.fullmatch(r'([A-Za-z_.$][\w.$]*)(?:\s*([+-])\s*(0x[0-9A-Fa-f]+|[0-9]+))?', target)
                    addend = (int(match[3], 0) * (-1 if match[2]=='-' else 1)) if match and match[3] else 0
                    if not match or (match[3] and addends.get(offset) != addend) or (offset in addends and addends[offset] != addend):
                        raise ValueError(f'{source}:{record.line}: {record.symbol}: pointer addend requires ABI review: {target}')
                    native.append(('pointer',target));targets.append(target)
                else: native.append(('bytes',[0]*8))
                if offset in members:
                    native.append(('bytes',[0]*8))
                    offset += 8
                else:
                    offset += 4
            else:
                native.append(('bytes',[data[offset]]));numeric.append(data[offset]);offset+=1
        if len(data) in padding: native.append(('bytes',[0]*padding[len(data)]))
        if 'native_size' in layout:
            size=sum(8 if k=='pointer' else len(v) for k,v in native)
            if any(data) or relocations or pointers or size>layout['native_size']:
                raise ValueError(f'{source}:{record.line}: {record.symbol}: growth only supports verified zero storage')
            native.append(('bytes',[0]*(layout['native_size']-size)))
        if layout.get('edits'):
            # Edits address the original byte layout. Symbolic fields remain typed
            # tokens; an edit may neither split nor remove a relocation.
            # Metadata edits are applied before pointer widening; offsets are
            # represented in original source bytes, not native token indices.
            original_tokens=[]; locations=[]; cursor=0
            for item in record.items:
                if item.kind=='bytes':
                    for value in item.value: locations.append(cursor);original_tokens.append(('byte',value));cursor+=1
                elif item.kind=='symbol':
                    locations.append(cursor);original_tokens.append(('pointer',item.value));cursor+=item.width
                elif item.kind=='space':
                    for value in bytes([item.value[1]])*item.value[0]: locations.append(cursor);original_tokens.append(('byte',value));cursor+=1
                elif item.kind=='align':
                    section_start=labels[record.symbol][1]
                    for _ in range((-(section_start+cursor))%item.value): locations.append(cursor);original_tokens.append(('byte',0));cursor+=1
            locations.append(cursor)
            if members or pointers != {offset for offset in relocations} or padding or 'native_size' in layout:
                raise ValueError(f'{source}:{record.line}: {record.symbol}: edits cannot mix implicit layout operations')
            for edit in sorted(layout['edits'],key=lambda e:e['offset'],reverse=True):
                begin=edit['offset'];stop=begin+len(edit['expected'])
                if begin not in locations or stop not in locations:
                    raise ValueError(f'{source}:{record.line}: {record.symbol}: edit splits a relocation')
                left,right=locations.index(begin),locations.index(stop)
                if original_tokens[left:right]!=[('byte',v) for v in edit['expected']]:
                    raise ValueError(f'{source}:{record.line}: {record.symbol}: ABI edit source bytes changed')
                original_tokens[left:right]=[('byte',v) for v in edit['replacement']]
            native=[('pointer',v) if k=='pointer' else ('bytes',[v]) for k,v in original_tokens]
        # Coalesce adjacent byte fragments to keep generated assembly readable.
        merged=[]
        for kind,value in native:
            if kind=='bytes' and merged and merged[-1][0]=='bytes': merged[-1][1].extend(value)
            else: merged.append((kind,list(value) if kind=='bytes' else value))
        key = {'.rodata':'__const','.data':'__data','.bss':'__bss'}[section]
        result.append(dict(symbol=record.symbol, section=layout.get('section',key), public=layout.get('public',record.public),
                           alignment=max(record.before_alignment,layout.get('alignment',8 if pointers else 4)),
                           native_items=merged, bytes=numeric, pointers=targets,
                           **({'segment':layout['segment']} if 'segment' in layout else {}),
                           **({'explicit_alignment':layout.get('label_alignment',record.before_alignment)} if layout.get('label_alignment',record.before_alignment)>1 else {})))
    return result
