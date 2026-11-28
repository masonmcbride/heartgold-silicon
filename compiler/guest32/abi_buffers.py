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
