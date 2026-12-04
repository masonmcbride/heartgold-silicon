"""Immutable ABI buffers, shared by members with identical overrides."""
import json


class ABIBuffers:
    def __init__(self, placements, absolute_symbols, c_globals):
        self.placements = placements
        self.absolute_symbols = absolute_symbols
        self.c_globals = c_globals
        self.buffers = {}

    def render(self, globals_):
        # Last declaration wins, exactly as in the previous per-member dict.
        overrides = {g['name']: self.c_globals[g['key']] for g in globals_
                     if g['key'] in self.c_globals}
        key = tuple(sorted((name, value['offset'], value['size'])
                           for name, value in overrides.items()))
        if key not in self.buffers:
            placements = dict(self.placements)
            placements.update(overrides)
            self.buffers[key] = json.dumps(dict(version=1, calls={}, exports={},
                globals=placements, absolute_symbols=self.absolute_symbols),
                separators=(',', ':'))
        return self.buffers[key]


def pack_request(header, buffers):
    """Length-delimited UTF-8 buffers; no escaping or outer payload parsing."""
    buffers = [text.encode('utf-8') for text in buffers]
    header = json.dumps(dict(header, abi_lengths=list(map(len, buffers))),
                        separators=(',', ':')).encode('utf-8')
    return b''.join([b'HGABI1\n', str(len(header)).encode('ascii'), b'\n', header, *buffers])


def lower_request(workers, pending):
    """Embed existing buffers once; jobs reference the table through ABI paths."""
    buffers = []
    indices = {}
    paths = {}
    for job, _ in pending:
        text = job.get('abi_text')
        if text is None:
            text = job['abi'].read_text()
        if text not in indices:
            indices[text] = len(buffers)
            buffers.append(text)
        path = str(job['abi'])
        index = indices[text]
        if path in paths and paths[path] != index:
            raise ValueError('Conflicting ABI buffers for '+path)
        paths[path] = index
    return pack_request(dict(workers=workers, jobs=[op.command for _, op in pending],
                             abi_paths=paths), buffers)


def image_buffer(catalog, *, direct_calls_only=False):
    """Typed HGCAT1 tables: shared strings/types/signatures and fixed code rows."""
    import struct
    strings=[];string_ids={};lists=[];list_ids={};types=[];type_ids={};signatures=[];signature_ids={}
    def string(value):
        if not isinstance(value,str):raise ValueError('Image string required')
        if value not in string_ids:string_ids[value]=len(strings);strings.append(value.encode('utf-8'))
        return string_ids[value]
    def sequence(values):
        values=tuple(values)
        if values not in list_ids:list_ids[values]=len(lists);lists.append(values)
        return list_ids[values]
    def type_id(value):
        if isinstance(value,str):
            if value in ('void','ptr','float','double'):row=(('void','ptr','float','double').index(value),0,sequence(()))
            elif value.startswith('i') and value[1:].isdigit() and 0<int(value[1:])<=8388608:row=(4,int(value[1:]),sequence(()))
            else:raise ValueError('Unsupported image type: '+value)
        elif 'array' in value:
            if value['array']<0:raise ValueError('Negative image array extent')
            row=(5,value['array'],sequence([type_id(value['element'])]))
        else:row=(6,0,sequence(type_id(t) for t in value['struct']))
        if row not in type_ids:type_ids[row]=len(types);types.append(row)
        return type_ids[row]
    def boolean(code,key,default=False):
        value=code.get(key)
        return value if isinstance(value,bool) else default
    rows=[]
    flag_names='local sign_return address_taken definition coalesce returns_twice noreturn executable'.split()
    for code in catalog['codes']:
        if type(code['address']) is not int or not 0<=code['address']<=0xffffffff:raise ValueError('Invalid guest code address')
        returns=code.get('return_arguments',[])
        returns=returns if isinstance(returns,list) else []
        if any(type(i) is not int or i<0 for i in returns):raise ValueError('Invalid return argument index')
        uses=code.get('used_flat',[])
        uses=uses if isinstance(uses,list) else []
        sig=(type_id(code['return']),sequence(type_id(t) for t in code['params']),int(boolean(code,'varargs')))
        if sig not in signature_ids:signature_ids[sig]=len(signatures);signatures.append(sig)
        flags=sum(int(boolean(code,k,k=='executable')) << i for i,k in enumerate(flag_names))
        if direct_calls_only:flags |= 1<<7
        owner=code.get('overlay_owner',-1)
        if 'overlay_owner' in code and (not isinstance(owner,int) or isinstance(owner,bool) or not 0<=owner<=0xffffffff):raise ValueError('Invalid overlay owner')
        rows.append((code['address'],*[string(code[k]) for k in ('key','name','source','native')],signature_ids[sig],flags,
                     string(code.get('return_hook') if isinstance(code.get('return_hook'),str) else ''),
                     sequence([1,*[int(v) if isinstance(v,bool) else 1 for v in uses]]),
                     sequence(returns),owner))
    edges=[]
    for e in catalog.get('register_edges',[]):
        edges.append(tuple(string(e.get(k,'') or '') for k in ('source','function','target','previous','mode','global'))+
                     tuple(e.get(k,0) for k in ('line','argument','offset','result_bytes')))
    dispatcher=string(catalog.get('dispatcher_image',''))
    owners=[(string(k),string(v)) for k,v in catalog.get('dispatch_owners',{}).items()]
    parts=[b'HGCAT1\n',struct.pack('<III',int(direct_calls_only),dispatcher,len(strings))]
    for s in strings:parts.extend((struct.pack('<I',len(s)),s))
    parts.append(struct.pack('<I',len(lists)))
    for seq in lists:parts.append(struct.pack('<I',len(seq)));parts.append(struct.pack('<'+'I'*len(seq),*seq))
    for table,fmt in ((types,'<IQI'),(signatures,'<III'),(rows,'<10Iq'),(edges,'<10I'),(owners,'<II')):
        parts.append(struct.pack('<I',len(table)))
        parts.extend(struct.pack(fmt,*row) for row in table)
    return b''.join(parts)
