"""Expose independently source-guarded storage geometry to native IR rules.

This consumes the production data registry; it neither widens data nor invents
layouts from relocation density. NULL pointer slots remain part of the proof.
Unsupported edits stay visible and cannot authorize a consumer transformation.
"""
import json
from pathlib import Path
import sys


def geometry(symbol, policy):
    if 'kind' in policy:
        from native_data_ir import schema_layout, resolve_policy
        count = policy.get('expected_entries', 1)
        if policy['kind'] == 'native_pointer_array':
            stride, native_stride, fields = 4, 8, [('', 'pointer', 0, 0, 8)]
        elif policy['kind'] == 'native_struct':
            stride, native_stride, fields = schema_layout(policy['type'])
        else:
            raise ValueError('unsupported storage policy')
        return geometry(symbol, resolve_policy(policy, bytes(count*stride), {}))
    if 'source_size' not in policy:
        raise ValueError('no explicit original storage extent')
    if policy.get('member_pointers') or policy.get('native_size'):
        raise ValueError('member-pointer or resized zero-storage ABI requires a separate view proof')
    edits = policy.get('edits', [])
    if any(e['expected'] or any(e['replacement']) for e in edits):
        raise ValueError('non-padding edits require a field correspondence proof')
    pointers = sorted(policy.get('pointers', []))
    padding = {int(o): n for o, n in policy.get('padding', {}).items()}
    def target(offset):
        return (offset + 4*sum(o < offset for o in pointers)
                + sum(n for o, n in padding.items() if o <= offset)
                + sum(len(e['replacement']) for e in edits if e['offset'] <= offset))
    return dict(symbol=symbol, source_size=policy['source_size'],
                native_size=target(policy['source_size']), source_pointers=pointers,
                native_pointers=[target(o) for o in pointers],
                insertions=sorted([dict(offset=o, bytes=n) for o,n in padding.items()]
                    + [dict(offset=e['offset'],bytes=len(e['replacement'])) for e in edits],
                    key=lambda e:e['offset']))


def registered_tables(game, digest):
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root/'cmake'))
    from native_data_layouts import METADATA, validate_inputs
    tables, obligations = [], []
    metadata = json.loads(METADATA.read_text())
    for owner, contract in sorted(metadata.items()):
        policies = contract.get('layouts', {})
        if not policies:
            continue
        try:
            validate_inputs(game, contract, digest)
            if contract.get('blocker'):
                raise ValueError(contract['blocker'])
        except ValueError as error:
            obligations.append(dict(owner=owner, reason=str(error)))
            continue
        for symbol, policy in sorted(policies.items()):
            if not (policy.get('pointers') or policy.get('member_pointers') or policy.get('kind')):
                continue
            try:
                row = geometry(symbol, policy)
                row.update(owner=owner, inputs=contract['inputs'],
                           registry_sha256=digest(METADATA))
                tables.append(row)
            except ValueError as error:
                obligations.append(dict(owner=owner, symbol=symbol, reason=str(error)))
    return tables, obligations
