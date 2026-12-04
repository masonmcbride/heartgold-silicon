"""Manifest-complete original guest compilation; never drops failed members."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from collections import Counter, defaultdict, deque
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys
import time
import os

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'cmake'))
from native_image_graph import parse_manifest,source_record,source_records
from incremental import run as run_incremental, snapshot_tools, verify_tools, InputEpoch
from abi_buffers import image_buffer
from original_layout import anchored_sections,verified_sections,overlay_id_constants,verify_recovery

def compiler_catalog(catalog, *, direct_calls_only=False):
    """Serialize Image::read's inputs without discovery-only proof metadata.

    Keep every code identity and registration edge: this is a representation
    change, not a reachability filter. The complete catalog remains authoritative
    for planning, diagnostics, overlays and publication checks.
    """
    fields = ('address key name source native params return varargs local '
        'sign_return address_taken definition coalesce returns_twice noreturn '
        'executable overlay_owner return_hook return_arguments used_flat'.split())
    if direct_calls_only:
        # Only indirectDispatcher consumes this field. Its compiler guard
        # rejects this view if an indirect call ever reaches lowering.
        fields.remove('executable')
    # Field names are shared by all rows. The presence mask distinguishes an
    # absent optional field from an explicit null (which the reader may reject).
    rows = [[sum(1 << i for i, key in enumerate(fields) if key in code),
             *[code.get(key) for key in fields]] for code in catalog['codes']]
    return json.dumps(dict(code_fields=fields, codes=rows,
        direct_calls_only=direct_calls_only,
        dispatch_owners=catalog.get('dispatch_owners',{}),dispatcher_image=catalog.get('dispatcher_image',''),
        register_edges=catalog.get('register_edges', [])),
        separators=(',', ':')) + '\n'

def dispatch_type(t):
    if t=='ptr':return 'i32'
    if isinstance(t,str):return t
    if 'array' in t:return '['+str(t['array'])+':'+dispatch_type(t['element'])+']'
    if 'struct' in t:return '{'+','.join(map(dispatch_type,t['struct']))+'}'
    raise ValueError('unsupported indirect dispatch type: '+repr(t))

def dispatch_owners(members):
    def flatten(t):
        if isinstance(t,dict) and 'array' in t:
            return [v for _ in range(t['array']) for v in flatten(t['element'])]
        return [dispatch_type(t)]
    owners={}
    for member in members:
        for call in member.get('description',{}).get('calls',[]):
            if call['target'] or not shared_dispatch_call(call):continue
            key='|'.join([dispatch_type(call['return']),'ptr',
                          *[v for t in call['args'] for v in flatten(t)]])
            owners.setdefault(key,call['source'])
    return owners

def shared_dispatch_call(call):
    def scalar(t):
        return isinstance(t,str) or ('array' in t and scalar(t['element']))
    return isinstance(call['return'],str) and all(scalar(t) for t in call['args'])


def build_overlays(game, build, out, llvm_bin, lowerer, catalog, snapshot=None):
    """Compile the two independently owned images within one CPU budget."""
    jobs=min(12,os.cpu_count() or 1)
    large=max(1,min(8,jobs-1))
    small=max(1,jobs-large)
    # One immutable semantic snapshot for both original image consumers.
    manifest=snapshot['manifest'] if snapshot is not None else parse_manifest(Path(game)/'main.lsf')
    shared=snapshot['catalog'] if snapshot is not None else json.loads(Path(catalog).read_text())
    source_model=snapshot.get('source_model') if snapshot is not None else None
    if source_model is None:
        source_model_path=Path(build)/'native-graph/source-records.json'
        if source_model_path.is_file():source_model=json.loads(source_model_path.read_text())
    input_epoch=snapshot['input_epoch'] if snapshot is not None and 'input_epoch' in snapshot else InputEpoch()
    prepared=dict(images=manifest,shared=shared,source_model=source_model,input_epoch=input_epoch,
        backend_root=Path(build)/'provider-compilation/overlay-backends',
        tools=snapshot_tools([Path(lowerer).resolve(),Path(llvm_bin).resolve()/'clang',Path(llvm_bin).resolve()/'clang++'],epoch=input_epoch))
    def compile_image(ident):
        directory=Path(out)/f'OVY_{ident}'
        result=main(list(map(str,[
            '--game',game,'--build',build,'--out',directory,'--llvm-bin',llvm_bin,
            '--lowerer',lowerer,'--shared-catalog',catalog,'--image',f'OVY_{ident}',
            '--jobs',large if ident==0 else small])),prepared=prepared)
        from archive import main as archive_image
        archive_image(list(map(str,[
            '--coverage',directory/'coverage.json','--image-dir',directory,
            '--archive',directory/f'libheartgold_overlay_{ident}.a',
            '--ar',Path(llvm_bin)/'llvm-ar','--image-name',f'OVY_{ident}'])),coverage=result['coverage'])
        return ident,result
    with ThreadPoolExecutor(max_workers=min(2,jobs)) as pool:
        return dict(pool.map(compile_image,(0,38)))

def argument_liveness(functions):
    """Shared catalog argument observability, flattened into guest ABI slots."""
    used={key:[bool(u['observed']) for u in f['argument_uses']] for key,f in functions.items() if f['definition']}
    # Reverse edges allow each argument to become live once. Cycles without
    # an observed/unknown seed remain dead, as in the least fixed point.
    dependents=defaultdict(list)
    for key,f in functions.items():
        if not f['definition']:continue
        for j,u in enumerate(f['argument_uses']):
            for dependency in u['dependencies']:
                target=used.get(dependency['function'])
                if target is None:
                    used[key][j]=True
                elif dependency['argument']<len(target):
                    dependents[(dependency['function'],dependency['argument'])].append((key,j))
    pending=deque((key,j) for key,args in used.items() for j,live in enumerate(args) if live)
    while pending:
        for key,j in dependents.get(pending.popleft(),()):
            if not used[key][j]:
                used[key][j]=True
                pending.append((key,j))
    def flat_used(t,live):
        if isinstance(t,dict) and 'array' in t:
            return flat_used(t['element'],live)*t['array']
        return [live]
    result={}
    for key,f in functions.items():
        slots=[]
        for t,live in zip(f['params'],used.get(key,[True]*len(f['params']))):
            slots.extend(flat_used(t,live))
        result[key]=slots
    return result

def private_inline_plan(members):
    names={f['name'] for r in members for f in r.get('description',{}).get('functions',[])
           if f.get('private_inline_eligible')}
    unsafe={f['name'] for r in members for f in r.get('description',{}).get('functions',[])
            if f['name'] in names and not f.get('private_inline_eligible') and
               ((not f['definition'] and f.get('referenced',True)) or
                (f['definition'] and (not f.get('inline_definition') or f['address_taken'])))}
    # Inline callers from headers must follow their TU-private callees. Select
    # the complete closed inline region, then propagate rejection backwards to
    # every callee reachable from a caller that cannot receive a private body.
    dependents=defaultdict(list)
    for r in members:
        functions={f['name']:f for f in r.get('description',{}).get('functions',[])}
        for call in r.get('description',{}).get('calls',[]):
            target=call['target']
            if target not in names:continue
            caller=functions.get(call['function'],{})
            callee=functions.get(target,{})
            if caller.get('origin')!=callee.get('source'):
                dependents[call['function']].append(target)
                if not caller.get('private_inline_eligible'):unsafe.add(target)
        for ref in r.get('relocations',[]):
            symbol=re.match(r'[A-Za-z_.$][\w.$]*',ref['expression'])
            if symbol and symbol[0] in names:unsafe.add(symbol[0])
    # Each identity is rejected once; visit only its outgoing dependencies.
    # A reverse-ordered chain must not rescan the entire graph per identity.
    pending=deque(unsafe)
    while pending:
        for callee in dependents.get(pending.popleft(),()):
            if callee not in unsafe:
                unsafe.add(callee)
                pending.append(callee)
    return {r['object']:[x for name in sorted(f['name'] for f in r.get('description',{}).get('functions',[])
        if f.get('private_inline_eligible') and f['name'] not in unsafe) for x in ('--private-inline',name)]
        for r in members},unsafe

def main(argv=None, *, prepared=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--game',type=Path,default=ROOT/'upstream/pokeheartgold')
    p.add_argument('--build',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--llvm-bin',type=Path,required=True)
    p.add_argument('--lowerer',type=Path,required=True)
    p.add_argument('--report-only',action='store_true')
    p.add_argument('--plan-only',action='store_true',help='Describe original members and placements without emitting objects')
    catalog_options=p.add_mutually_exclusive_group()
    catalog_options.add_argument('--shared-catalog',type=Path,help='Use a jointly planned storage and code identity catalog')
    catalog_options.add_argument('--base-catalog',type=Path,help='Extend a base catalog from this image census, then compile it once')
    p.add_argument('--image',default='OVY_0',help='Original overlay name from main.lsf')
    p.add_argument('--jobs',type=int,default=min(8,os.cpu_count() or 1))
    a=p.parse_args(argv);a.game=a.game.resolve();a.build=a.build.resolve();a.out=a.out.resolve();a.out.mkdir(parents=True,exist_ok=True)
    if a.base_catalog:
        if a.plan_only:p.error('--base-catalog already includes planning')
        for name in ('plan.json','shared.json'):(a.out/name).unlink(missing_ok=True)
    if a.jobs<1:p.error('--jobs must be positive')
    started=time.perf_counter();phase_started=started;phases={};operations=[]
    def checkpoint(name):
        nonlocal phase_started
        phases[name]=time.perf_counter()-phase_started;phase_started=time.perf_counter()
    def observe(member,stage,result):
        operations.append(dict(member=member,stage=stage,returncode=result.returncode,
            cache_hit=result.cache_hit,wall_seconds=result.wall_seconds,
            execution_seconds=result.execution_seconds,
            validation_seconds=result.validation_seconds,
            shared_frontend_hit=getattr(result,'shared_frontend_hit',False)))
    a.lowerer=a.lowerer.resolve();a.llvm_bin=a.llvm_bin.resolve()
    tools=prepared['tools'] if prepared is not None else snapshot_tools([a.lowerer,a.llvm_bin/'clang',a.llvm_bin/'clang++'])
    input_snapshot=prepared['input_epoch'].fork() if prepared is not None else InputEpoch()
    # All members of this original image share canonical virtual-header paths.
    # The receipt validator rechecks file identities before reusing resolutions.
    resolved_paths={}
    def cached_run(command,*args,**kwargs):
        return run_incremental(command,*args,tool_snapshot=tools[str(command[0])],
            input_snapshot=input_snapshot,resolved_paths=resolved_paths,**kwargs)
    images=prepared['images'] if prepared is not None else parse_manifest(a.game/'main.lsf')
    image=images[a.image]
    constants=overlay_id_constants(a.game,images)
    if image['kind']!='Overlay':p.error('--image must name an original overlay')
    source_model=a.build/'native-graph/source-records.json'
    records=source_records(a.game,image['objects'],source_model,model=prepared['source_model'] if prepared is not None else None)
    from frontend import private_overlay,cxx_flags
    virtual_flags,virtual_files=private_overlay(a.game,a.out,records)
    def member(record):
        r=dict(record);source=a.game/r['source'];r['sha256']=hashlib.sha256(source.read_bytes()).hexdigest()
        work=a.out/r['object'];work.mkdir(parents=True,exist_ok=True)
        if r['kind'] not in ('C','C++'):
            from native_data_ir import parse,raw_layout
            try:
                blocks=parse(source,constants=constants);sections,labels,refs=raw_layout(blocks)
                r.update(parsed=True,labels={k:list(v) for k,v in labels.items()},bytes={k:len(v) for k,v in sections.items()},
                         relocations=[dict(section=k[0],offset=k[1],expression=v[0],width=v[1]) for k,v in refs.items()],
                         represented=False,issues=[dict(kind='guest-data',source=str(source),line=0,llvm='',reason='shared guest image bytes, labels and relocation lowering required')])
            except ValueError as e:r.update(parsed=False,represented=False,issues=[dict(kind='guest-data',reason=str(e),source=str(source),line=0,llvm='')])
            return r
        ir=work/'guest.bc'
        from frontend import flags as frontend_flags
        flags=frontend_flags(a.game,a.build)+virtual_flags
        if r['kind']=='C++':
            # Compile the original C++ ABI, including its real mangled names,
            # vtables and exception operations. Unsupported IR remains fatal.
            flags=[f for f in flags if f not in ('-std=gnu99','-fgnu89-inline')]
            flags+=cxx_flags(a.game,r['object'])
        args=[str(a.llvm_bin/('clang++' if r['kind']=='C++' else 'clang')),*flags,'-c','-emit-llvm','-fno-discard-value-names',str(source),'-o',str(ir),'-MD','-MF',str(work/'guest.ll.d')]
        from frontend_cache import compile_shared
        run=compile_shared(args,ir,a.build,inputs=[source,a.game/'Makefile',a.game/'common.mk'],
            depfile=str(work/'guest.ll.d'),virtual_files=virtual_files,
            tool_snapshot=tools[args[0]],input_snapshot=input_snapshot,resolved_paths=resolved_paths)
        observe(r['object'],'frontend',run)
        (work/'frontend.log').write_text(run.stdout+run.stderr);r.update(frontend=run.returncode==0,command=args)
        if run.returncode:
            r.update(compiled=False,issues=[dict(kind='frontend',source=str(source),line=0,llvm='',reason=run.stderr)]);return r
        diag=work/'operations.json'
        run=cached_run([str(a.lowerer),str(ir),str(work/'native.ll'),'--diagnose',str(diag),'--source-ir',str(work/'guest.ll')], [diag,work/'guest.ll'], inputs=[ir])
        observe(r['object'],'describe',run)
        if run.returncode:raise RuntimeError(run.stderr)
        r['description']=json.loads(diag.read_text())
        r['issues']=r['description']['issues'];r['compiled']=False
        return r
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:members=list(pool.map(member,records))
    # Closed-image identity proof: source-file inlines with only local direct
    # uses may keep their own bodies. Any outside declaration use or nonprivate
    # definition preserves the ownership rejection instead of guessing an ODR.
    identity_args,unsafe=private_inline_plan(members)
    for r in members:
        r['identity_args']=identity_args[r['object']]
        if not r['identity_args']:continue
        work=a.out/r['object'];diag=work/'operations.json'
        run=cached_run([str(a.lowerer),str(work/'guest.bc'),str(work/'native.ll'),'--diagnose',str(diag),*r['identity_args']],
                       [diag],inputs=[work/'guest.bc',a.game/r['source']])
        observe(r['object'],'inline_identity',run)
        if run.returncode:raise RuntimeError(run.stderr)
        r['description']=json.loads(diag.read_text());r['issues']=r['description']['issues']
    (a.out/'inline-identities.json').write_text(json.dumps(dict(unsafe_external_uses=sorted(unsafe),
        members={r['object']:r['identity_args'] for r in members if r['identity_args']}),indent=2)+'\n')
    verify_tools(input_snapshot,kind='input')
    checkpoint('frontend_and_descriptions')
    # Retain a complete original-member census even if code ownership or data
    # placement prevents creating a shared catalog later in this batch.
    (a.out/'frontend-coverage.json').write_text(json.dumps(dict(image=image,
        members=[{k:v for k,v in r.items() if k not in ('description','relocations','labels')} for r in members],
        cpp_total=sum(r['kind']=='C++' for r in members)),indent=2)+'\n')
    from native_data_ir import parse,raw_layout,integer
    position=4096;placements={};original_placements={};sections=[];section_plans=[];functions={};data_names=set()
    historical_layouts=json.loads(Path(__file__).with_name('original_data_layouts.json').read_text())
    for r in members:
        if r['kind']!='assembly' or not r.get('parsed'):continue
        raw,labels,refs=raw_layout(parse(a.game/r['source'],constants=constants))
        original_sections=anchored_sections(raw,labels,image['id'])
        if r['source'] in historical_layouts:
            proof=historical_layouts[r['source']]
            assert r['sha256']==proof['source_sha256'],('original data source changed',r['source'])
            if 'image_id' in proof and proof['image_id']!=image['id']:raise ValueError('historical data image owner mismatch')
            verify_recovery(a.game,a.game/r['source'],(raw,labels,refs),proof,constants)
            original_sections.update(verified_sections(raw,labels,refs,proof))
        for section,data in raw.items():
            position=(position+15)&~15;base=position;position+=len(data)
            for name,(s,off) in labels.items():
                if s==section:
                    if name in placements:raise ValueError('duplicate original data definition: '+name)
                    placements[name]=dict(offset=base+off,size=len(data)-off);data_names.add(name)
                    if section in original_sections:
                        original_placements[name]=dict(offset=original_sections[section]['address']+off,size=len(data)-off)
            section_labels={name:off for name,(s,off) in labels.items() if s==section}
            section_refs=[dict(offset=off,expression=expr,width=width)
                          for (s,off),(expr,width) in refs.items() if s==section]
            section_plans.append(dict(
                object=r['object'],
                source=r['source'],
                source_sha256=r['sha256'],
                section=section,
                offset=base,
                size=len(data),
                labels=section_labels,
                relocation_count=len(section_refs),
                relocations=section_refs,
                bytes_sha256=hashlib.sha256(data).hexdigest(),
                original_placement=original_sections.get(section)))
            sections.append(dict(
                object=r['object'],
                section=section,
                offset=base,
                data=data,
                original_placement=original_sections.get(section),
                references=section_refs))
        r['public_labels']=[b.symbol for b in parse(a.game/r['source'],constants=constants) if b.public]
    definitions={}
    for r in members:
        for f in r.get('description',{}).get('functions',[]):
            if f['definition'] and not f['local']:definitions.setdefault(f['key'],[]).append(f)
            old=functions.get(f['key'])
            if not old or f['definition']:
                functions[f['key']]=dict(f,address_taken=f['address_taken'] or bool(old and old['address_taken']))
            else:old['address_taken'] |= f['address_taken']
    ownership_conflicts=[]
    for key,duplicates in sorted(definitions.items()):
        if len(duplicates)<2:continue
        origins={(f['origin'],f['origin_line'],f['body_hash'],json.dumps(f['params']),json.dumps(f['return'])) for f in duplicates}
        if len(origins)>1:
            ownership_conflicts.append(dict(identity=key,cause='nonidentical-original-definitions',
                definitions=[{k:f[k] for k in ('source','origin','origin_line','body_hash','params','return')} for f in duplicates]))
    (a.out/'ownership-conflicts.json').write_text(json.dumps(ownership_conflicts,indent=2)+'\n')
    if ownership_conflicts:
        raise ValueError('original code ownership conflicts: '+', '.join(r['identity'] for r in ownership_conflicts))
    liveness=argument_liveness(functions)
    codes=[]
    for i,key in enumerate(sorted(functions)):
        f=dict(functions[key],address=0x10000000+i*4)
        duplicates=definitions.get(key,[])
        f['coalesce']=False
        if len(duplicates)>1:
            origins={(str(Path(x['origin']).resolve()),x['origin_line'],x['body_hash'],json.dumps(x['params']),json.dumps(x['return'])) for x in duplicates}
            assert len(origins)==1,('conflicting original function definitions',key,origins)
            origin,line,_,_,_=next(iter(origins))
            if not Path(origin).is_file() or not line:raise ValueError('unproved compiler-generated ODR/ABI helper: '+key)
            text=Path(origin).read_text().splitlines()[line-1]
            assert Path(origin).suffix in ('.h','.hpp') and (re.search(r'\binline\b',text) or
                all(x.get('inline_definition') for x in duplicates)),('unreviewed duplicate definition',key,origin,line)
            f['coalesce']=True
        if f['local']:
            identity=str(Path(f['source']).relative_to(a.game))+'|'+f['name']
            f['native']='guest32_local_'+hashlib.sha256(identity.encode()).hexdigest()[:16]+'_'+f['name']
        else:f['native']='guest32_'+f['name']
        if any(ref['expression']==f['name'] for s in sections for ref in s['references']):f['address_taken']=True
        f['used_flat']=liveness[key]
        codes.append(f)
    def flat_types(t):
        if isinstance(t,dict) and 'array' in t:return flat_types(t['element'])*t['array']
        return ['i32' if t=='ptr' else t]
    def compatible(x,y):
        return x==y or (isinstance(x,str) and isinstance(y,str) and x.startswith('i') and y.startswith('i') and int(x[1:])<=32 and int(y[1:])<=32)
    # Original ARM register contracts are data, not function-name rules in the compiler.
    register_path=Path(__file__).with_name('ovy'+str(image['id'])+'_registers.json')
    register_spec=(json.loads(register_path.read_text()) if register_path.is_file() else
                   dict(source_hashes={},original_functions={},implicit_r0=[],edges=[]))
    if 'owner' in register_spec and register_spec['owner']!=image['name']:
        raise ValueError('original register contract owner mismatch')
    for relative,digest in register_spec['source_hashes'].items():
        assert hashlib.sha256((a.game/relative).read_bytes()).hexdigest()==digest,('register contract source changed',relative)
    from registration_scope import scoped_spec,validate_machine_edges
    register_spec=scoped_spec(image['name'], register_spec)
    validate_machine_edges(a.game,register_spec)
    register_edges=[]
    for edge in register_spec['edges']:
        edge=dict(edge)
        proof=register_spec['original_functions'][edge['function']]
        if edge['mode']=='preserved-argument':
            proof=register_spec['original_functions']['gti2Listen']
            instructions=[x.strip() for x in proof.splitlines() if x.startswith('\t') and not x.startswith('\tarm_func_')]
            assert instructions==['str r1, [r0, #0x20]','bx lr'],instructions
        if edge['mode']=='branch-value':
            assert '\tldr r1, [sb, #0xc]\n\tldr r5, [sb, #4]\n\tstr r1, [sp, #4]' in proof
            wrapper=register_spec['original_functions'][edge['target']]
            assert '\tmov r1, #0\n\tmov r2, r1\n\tbx ip' in wrapper
            assert 'ldr r0,' not in wrapper
        assert edge['evidence'] in proof,('register evidence mismatch',edge)
        edge['source']=str(a.game/edge['source']);register_edges.append(edge)
    for f in codes:
        if f['key'] in register_spec['implicit_r0']:
            assert not f['params'],('implicit register conflicts with explicit formal',f['key'])
            f['params']=['i32'];f['used_flat']=[True];f['implicit_registers']=['r0']
    code_by_key={c['key']:c for c in codes};constraints=[];external_calls=[]
    for r in members:
        r['observed_operations']=r['issues']
        if r['kind'] in ('C','C++'):
            r['issues']=[i for i in r['issues'] if i['kind']=='frontend']
        for call in r.get('description',{}).get('calls',[]):
            target=code_by_key.get(call['target'])
            if not target or not target['definition']:
                if target:external_calls.append(dict(call,kind='external-guest-provider',requirement='guest ABI provider or explicit typed native bridge'))
                continue
            actual=sum((flat_types(t) for t in call['args']),[])
            expected=sum((flat_types(t) for t in target['params']),[])
            reasons=[]
            for i in range(len(actual),len(expected)):
                if target['used_flat'][i]:reasons.append('observable argument '+str(i)+' is absent at callsite')
            for i,(x,y) in enumerate(zip(actual,expected)):
                if not compatible(x,y):reasons.append('argument '+str(i)+' has incompatible ABI classes '+str(x)+' / '+str(y))
            if call['result_used'] and target['return']=='void' and call['return']!='void':reasons.append('caller observes a result from a void implementation')
            contract=next((e for e in register_edges if all(e[k]==call[k] for k in ('source','function','target','line'))),None)
            if contract:reasons=[] # The lowerer must independently validate SSA producer / argument identity.
            for reason in reasons:
                issue=dict(call,kind='call-register-state',reason=reason,requirement='original argument/return register semantics; no invented values',
                    provider_source=target['source'],provider_params=target['params'],provider_return=target['return'])
                constraints.append(issue);r['issues'].append(issue)
    (a.out/'cross-unit-abi.json').write_text(json.dumps(dict(unsupported=constraints,external_providers=external_calls),indent=2)+'\n')
    code_values={f['name']:f['address'] for f in codes if not f['local']}
    own_globals={}
    for r in members:
        for g in r.get('description',{}).get('globals',[]):
            if not g['definition']:continue
            if g['key'] in own_globals:
                if own_globals[g['key']]['size']!=g['size']:raise ValueError('inconsistent global definition: '+g['key'])
                continue
            if g['name'] in data_names:raise ValueError('C/assembly duplicate global: '+g['name'])
            position=(position+g['alignment']-1)&~(g['alignment']-1)
            own_globals[g['key']]=dict(offset=position,size=g['size']);position+=g['size']
    contract=json.loads((ROOT/'compiler/guest32/ovy0_layout.json').read_text())
    for relative,expected in contract['inputs'].items():
        assert hashlib.sha256((a.game/relative).read_bytes()).hexdigest()==expected,relative
    for group in contract['groups'] if image['name']=='OVY_0' else []:
        keys=[str(a.game/m['unit'])+'|'+m['name'] if 'unit' in m else m['name'] for m in group['members']]
        base=min(own_globals[k]['offset'] for k in keys)
        assert sum(own_globals[k]['size'] for k in keys)==group['extent']
        assert max(own_globals[k]['offset']+own_globals[k]['size'] for k in keys)==base+group['extent']
        for k,m in zip(keys,group['members']):own_globals[k]=dict(offset=base+m['offset'],size=m['view_size'])
        for name,off in group['aliases'].items():placements[name]=dict(offset=base+off,size=group['extent']-off)
    record=dict(codes=codes,register_edges=register_edges,static_end=position,
                assembly_globals=placements,c_globals=own_globals,
                original_assembly_globals=original_placements,
                assembly_sections=section_plans)
    record.update(dispatch_owners=dispatch_owners(members),dispatcher_image=image['name'])
    paused_at=time.perf_counter();resumed=False
    def compile_prepared(shared_override=None,shared_path=None):
        nonlocal placements, own_globals, codes, position, code_values, register_edges, started, phase_started, resumed
        if resumed:raise ValueError('Prepared image plan already compiled')
        resumed=True
        waited=time.perf_counter()-paused_at
        started+=waited;phase_started+=waited
        shared=shared_override
        if shared is not None:
            if shared_path is not None:a.shared_catalog=Path(shared_path)
        elif a.base_catalog:
            if image['name']=='OVY_0':
                from ac_config import contract as ac_contract
                record['ac_socket_config']=ac_contract(a.game,placements)
            (a.out/'plan.json').write_text(json.dumps(record,separators=(',',':'))+'\n')
            from shared import extend
            shared=extend(json.loads(a.base_catalog.read_text()),image['name'],record,borrow_base=True)
            a.shared_catalog=a.out/'shared.json'
            a.shared_catalog.write_text(json.dumps(shared,separators=(',',':'))+'\n')
        elif a.shared_catalog:
            shared=prepared['shared'] if prepared is not None else json.loads(a.shared_catalog.read_text())
        if shared is not None:
            plan=shared['images'][image['name']]
            placements=plan['assembly_globals'];own_globals=plan['c_globals']
            codes=shared['codes'];position=shared['static_end']
            # Relocations and every translation unit use the same coordinates,
            # including declarations whose defining member belongs to a peer image.
            code_values={f['name']:f['address'] for f in codes if not f['local']}
            register_edges=shared['register_edges']
            record.update(codes=codes,register_edges=register_edges,static_end=position,
                          assembly_globals=placements,c_globals=own_globals)
        if image['name']=='OVY_0':
            from ac_config import contract as ac_contract
            record['ac_socket_config']=ac_contract(a.game,placements)
        catalog=a.out/'image.json';catalog.write_text(json.dumps(record,separators=(',',':'))+'\n')
        compiler_image=a.out/'compiler-catalog.hgc';compiler_bytes=image_buffer(record);compiler_image.write_bytes(compiler_bytes)
        checkpoint('identity_and_storage_planning')
        native=a.out/'native-abi.ll';native.write_text('target datalayout = "e-p:64:64"\n')
        from original_layout import overlay_id_symbols
        absolute_symbols=overlay_id_symbols(a.game,images)
        shared_placements=dict(placements)
        if a.shared_catalog:shared_placements.update(shared['globals'])
        from abi_buffers import ABIBuffers
        # Preserve the original key-then-public-name fallback for each TU's globals.
        global_views={}
        for r in members:
            for g in r.get('description',{}).get('globals',[]):
                placement=own_globals.get(g['key'],own_globals.get(g['name']))
                if placement is not None:global_views[g['key']]=placement
        abi_buffers=ABIBuffers(shared_placements,absolute_symbols,global_views)
        from discovery import compile_backends,backend_workspace
        backend_root=prepared.get('backend_root') if prepared is not None else None
        with (backend_workspace(backend_root/a.image) if backend_root is not None else nullcontext(a.out)) as cache_root:
            def stable_bytes(path,data):
                if not path.is_file() or path.read_bytes()!=data:path.write_bytes(data)
            cache_image=cache_root/'compiler-catalog.hgc';cache_native=cache_root/'native-abi.ll'
            if cache_root!=a.out:
                stable_bytes(cache_image,compiler_bytes)
                stable_bytes(cache_native,b'target datalayout = "e-p:64:64"\n')
            jobs=[]
            for r in members:
                if not r.get('frontend'):continue
                work=a.out/r['object'];cache=cache_root/r['object'];cache.mkdir(parents=True,exist_ok=True)
                abi=cache/'abi.json';abi_text=abi_buffers.render(r['description']['globals'])
                stable_bytes(abi,abi_text.encode())
                if cache!=work:stable_bytes(cache/'guest.bc',(work/'guest.bc').read_bytes())
                jobs.append(dict(member=r['object'],source_ir=cache/'guest.bc',cache=cache,destination=work,
                                 abi=abi,abi_text=abi_text,image=cache_image,native=cache_native,
                                 extra_args=r.get('identity_args',())))
            if jobs:
                results=compile_backends(jobs,a.out,a.lowerer,a.llvm_bin/'clang',tools,input_snapshot,observe,
                                         codegen=a.build/'guest32-compiler/guest32-codegen',workers=a.jobs)
                members_by_name={r['object']:r for r in members}
                for result in results:
                    r=members_by_name[result['member']];r['compiled']=result['compiled'];r['blocking_diagnostic']=result['reason'] if not result['compiled'] else ''
            else:
                subprocess.run([str(a.lowerer),'--check-image',str(compiler_image)],check=True)
        checkpoint('lowering_verification_and_codegen')
        known={n:v['offset'] for n,v in placements.items()};known.update(code_values);known.update({n:v['offset'] for n,v in own_globals.items() if '|' not in n})
        if a.shared_catalog:known.update({n:v['offset'] for n,v in shared['globals'].items()})

        # Resolve original numeric macros separately from guest address identities.
        # Only constants required by parsed original assembly are admitted.
        import_tokens = set()
        for section in sections:
            for ref in section['references']:
                if ref['width']<4:
                    import_tokens.update(
                        re.findall(r'\b[A-Za-z_]\w*\b',ref['expression'])
                    )

        definitions={}
        header_inventory=a.build/'guest32-header-inputs.txt'
        headers=(Path(path) for path in header_inventory.read_text().splitlines()
                 if Path(path).is_relative_to(a.game/'include')) if import_tokens-set(known) else ()
        for header in headers:
            for number,line in enumerate(header.read_text(errors='replace').splitlines(),1):
                match=re.match(r'^\s*#define\s+([A-Za-z_]\w*)\s+(.+)$',line)
                if not match:
                    continue
                name,expression=match.groups()
                expression=expression.split('//',1)[0].strip()
                if name in definitions:
                    definitions[name].append((expression,str(header),number))
                else:
                    definitions[name]=[(expression,str(header),number)]

        original_constants={}
        visiting=set()

        def resolve_original_constant(name):
            if name in original_constants:
                return original_constants[name]
            if name in visiting:
                raise ValueError('cyclic original constant: '+name)
            if name not in definitions:
                raise ValueError('missing original constant: '+name)
            visiting.add(name)
            try:
                candidates=[]
                for expression,header,number in definitions[name]:
                    dependencies=set(re.findall(r'\\b[A-Za-z_]\\w*\\b',expression))
                    environment=dict(constants)
                    for dependency in sorted(dependencies):
                        if dependency!=name and dependency in definitions:
                            environment[dependency]=resolve_original_constant(dependency)
                    try:
                        value=integer(expression,environment)
                    except ValueError:
                        continue
                    candidates.append((value,header,number))
                if not candidates:
                    raise ValueError('no evaluable definition for '+name)
                values={item[0] for item in candidates}
                if len(values)!=1:
                    raise ValueError('conflicting original definitions for '+name+
                                     ': '+repr(candidates[:8]))
                value=candidates[0][0]
                original_constants[name]=value
                return value
            finally:
                visiting.remove(name)

        for name in sorted(import_tokens):
            if name in known:
                continue
            value=resolve_original_constant(name)
            if name in known and known[name]!=value:
                raise ValueError('constant/address collision: '+name)
            known[name]=value
        data_sources={r['object']:[] for r in members if r['kind']=='assembly'}
        for r in members:
            for name in r.get('public_labels',[]):
                data_sources[r['object']].append('const uint32_t guest32_address_'+name+'='+str(placements[name]['offset'])+';')
        unresolved=set()
        for idx,s in enumerate(sections):
            lines=data_sources[s['object']]
            name=('guest32_data_' if image['id']==0 else 'guest32_image_'+str(image['id'])+'_data_')+str(idx)
            (a.out/s['object']/(s['section'].lstrip('.')+'.bin')).write_bytes(s['data'])
            lines.append('static const unsigned char '+name+'[]={'+','.join(map(str,s['data']))+'};')
            base=s['offset']
            if a.shared_catalog:
                identity=s['object']+'|'+s['section']
                shared_section=plan.get('assembly_sections',{}).get(identity)
                if shared_section is None:
                    raise ValueError('missing shared assembly section: '+identity)
                if shared_section['size']!=len(s['data']):
                    raise ValueError('shared assembly section extent mismatch: '+identity)
                base=shared_section['offset']
                if s['original_placement'] is not None:
                    if base!=s['original_placement']['address']:
                        raise ValueError('original assembly section moved: '+identity)
                else:
                    if not (0x02000000<=base and
                            base+len(s['data'])<=0x02400000):
                        raise ValueError('relocatable assembly outside DS RAM: '+identity)
                labels=shared_section['labels']
                if not labels:
                    raise ValueError('shared assembly section has no labels: '+identity)
                for label,off in labels.items():
                    expected=dict(offset=base+off,size=len(s['data'])-off)
                    if placements.get(label)!=expected:
                        raise ValueError('shared assembly label mismatch: '+label)
                s['offset']=base
            body=['void '+name+'_load(void *ram){unsigned char *p=g32_resolve(ram,'+str(base)+','+str(len(s['data']))+',0);memcpy(p,'+name+','+str(len(s['data']))+');']
            for ref in s['references']:
                width=ref['width']
                if width not in (1,2,4):
                    raise ValueError('unsupported assembly relocation width: '+repr(ref))
                expr=ref['expression']
                try:
                    resolved=integer(expr,known)
                except ValueError as error:
                    if not expr.isidentifier():
                        raise ValueError('unresolved assembly expression: '+expr) from error
                    if width!=4:
                        raise ValueError('unresolved narrow assembly relocation: '+expr) from error
                    symbol='guest32_address_'+expr
                    unresolved.add(expr)
                    lines.append('extern const uint32_t '+symbol+';')
                    value=symbol
                else:
                    minimum=-(1<<(8*width-1))
                    maximum=(1<<(8*width))-1
                    if not minimum<=resolved<=maximum:
                        raise ValueError('assembly relocation overflows '+str(width)+
                                         ' bytes: '+expr+' = '+str(resolved))
                    value=str(resolved&maximum)
                ctype={1:'uint8_t',2:'uint16_t',4:'uint32_t'}[width]
                body.append('{'+ctype+' v='+value+';memcpy(p+'+
                            str(ref['offset'])+',&v,'+str(width)+');}')
            lines.append(''.join(body)+'}')
        def emit_data(r):
            if r['kind']!='assembly' or not r.get('parsed'):return
            work=a.out/r['object'];source=work/'data.c'
            source.write_text('#include <stdint.h>\n#include <string.h>\nextern void *g32_resolve(void*,uint32_t,uint32_t,uint32_t);\n'+'\n'.join(data_sources[r['object']])+'\n')
            run=cached_run([str(a.llvm_bin/'clang'),'-arch','arm64','-O2','-c',str(source),'-o',str(work/'native.o'),'-MD','-MF',str(work/'data.d')],[work/'native.o'],inputs=[source],depfile=work/'data.d')
            observe(r['object'],'data_codegen',run)
            (work/'object.log').write_text(run.stdout+run.stderr);r['represented']=run.returncode==0
            r['issues']=[] if r['represented'] else r['issues']
        with ThreadPoolExecutor(max_workers=min(a.jobs,4)) as pool:list(pool.map(emit_data,members))
        (a.out/'data-relocations.json').write_text(json.dumps(dict(external_guest_coordinates=sorted(unresolved),sections=[{k:v for k,v in s.items() if k!='data'} for s in sections]),indent=2)+'\n')
        summary=dict(c_total=sum(r['kind'] in ('C','C++') for r in members),cpp_total=sum(r['kind']=='C++' for r in members),frontend=sum(r.get('frontend',False) for r in members),
                     compiled=sum(r.get('compiled',False) for r in members),data_total=sum(r['kind']=='assembly' for r in members),
                     data_represented=sum(r.get('represented',False) for r in members),
                     issues=dict(Counter(i['kind'] for r in members for i in r['issues'])))
        summary['complete_compilation']=summary['compiled']==summary['c_total'] and summary['data_represented']==summary['data_total'] and not constraints
        verify_tools(input_snapshot,kind='input')
        coverage=dict(image=image,summary=summary,members=members)
        (a.out/'coverage.json').write_text(json.dumps(coverage,separators=(',',':'))+'\n')
        # Root CMake must observe transitive frontend headers too; receipts only
        # help once this driver has actually been scheduled.
        dependencies = {Path(__file__).resolve(), Path(__file__).with_name('incremental.py').resolve()}
        dependencies.add(Path(__file__).with_name('original_layout.py').resolve())
        if image['name']=='OVY_0':
            from ac_config import INPUTS as ac_inputs
            dependencies.add(Path(__file__).with_name('ac_config.py').resolve())
            dependencies.update(a.game/source for source in ac_inputs)
        dependencies.add(a.game/'lib/include/nitro/fs/overlay.h')
        dependencies.add(header_inventory)
        if source_model.is_file():dependencies.add(source_model)
        dependencies.add(Path(__file__).with_name('registration_scope.py').resolve())
        dependencies.update((a.game/'Makefile',a.game/'common.mk',ROOT/'cmake/native_sources.py'))
        dependencies.update(Path(s) for s in virtual_files)
        dependencies.add(Path(__file__).with_name('frontend.py').resolve())
        dependencies.add(Path(__file__).with_name('frontend_cache.py').resolve())
        dependencies.add(Path(__file__).with_name('original_data_layouts.json').resolve())
        if register_path.is_file():dependencies.add(register_path.resolve())
        if a.shared_catalog:dependencies.add(a.shared_catalog.resolve())
        if a.base_catalog:dependencies.add(a.base_catalog.resolve())
        # The compiler already recorded its complete observed input set. Do not
        # rediscover receipt files and deserialize that same information again.
        dependencies.update(Path(p) for p in input_snapshot if not Path(p).is_relative_to(a.out))
        dependencies.update(Path(p) for p in tools if not Path(p).is_relative_to(a.out))
        def dep_escape(path):
            return str(path).replace('\\', '\\\\').replace(' ', '\\ ').replace('#', '\\#').replace('$', '$$')
        (a.out/'image.d').write_text(dep_escape(a.out/'complete.stamp')+': '+
                                   ' '.join(dep_escape(p) for p in sorted(dependencies))+'\n')
        print(json.dumps(summary))
        checkpoint('data_relocations_and_coverage')
        (a.out/'compile-profile.json').write_text(json.dumps(dict(total_seconds=time.perf_counter()-started,
            phases=phases,operations=sorted(operations,key=lambda row:row['wall_seconds'],reverse=True)),indent=2)+'\n')
        if summary['complete_compilation']:
            verify_tools(tools)
            (a.out/'complete.stamp').write_text('manifest-complete guest compilation\n')
        if not summary['complete_compilation'] and not a.report_only:raise SystemExit(1)
        return dict(coverage=coverage,catalog=record)

    if a.plan_only:
        if image['name']=='OVY_0':
            from ac_config import contract as ac_contract
            record['ac_socket_config']=ac_contract(a.game,placements)
        (a.out/'plan.json').write_text(json.dumps(record,separators=(',',':'))+'\n')
        verify_tools(tools);verify_tools(input_snapshot,kind='input')
        paused_at=time.perf_counter()
        return dict(catalog=record,compile=compile_prepared)
    return compile_prepared()

if __name__=='__main__':main()
