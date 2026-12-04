"""Production native LLVM census and compiler launcher for semantic pointer slots.

Nintendo inputs are read only. Every IR input is emitted by the configured production
compiler with its actual production flags, before optimization. Guest32 inputs
never enter this pipeline. A failed census cannot authorize a partial plan.
"""
import hashlib
import fcntl
import functools
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
from incremental import dependency_paths

PRODUCTION_TARGET = r'(?:heartgold_(?:main|overlay_\d+|intro_title)|hg_dwc_status(?:_code)?|hg_dwc_main|hg_ovy0_wifi_code)'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def lifetime_provider_sources(source, build, game):
    """Admit the original provider or its exact source-owned native adaptation."""
    providers = {source.resolve()}
    generated = build / 'native' / source.relative_to(game)
    if generated.exists():
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'cmake'))
        from native_sources import adapt
        expected = ('#line 1 ' + json.dumps(str(source), ensure_ascii=False) + '\n'
                    + adapt(source.relative_to(game).as_posix(), source.read_text(), game))
        if generated.read_text() != expected:
            raise ValueError('lifetime provider adaptation differs from declared source: ' + str(generated))
        providers.add(generated.resolve())
    return providers


def write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text() != content:
        temp = path.with_suffix(path.suffix + '.pending')
        temp.write_text(content)
        temp.replace(path)

def make_escape(path):
    return str(path).replace('\\', '\\\\').replace(' ', '\\ ').replace('#', '\\#').replace('$', '$$')


def approval_text(row):
    """The exact per-object input selected by the mandatory global analysis."""
    fields=('key','source','directory','ir','ir_sha256','transformed','native_ir','native_sha256','codegen_inputs')
    data={k:row[k] for k in fields if k in row}
    if 'command_flags' in row:
        flags,source=row['command_flags'],row['command_source']
    else:
        flags,source,_=canonical(row['command'])
    data.update(native_approval_version=1,command_flags=flags,command_source=source)
    return json.dumps(data,sort_keys=True)+'\n'

def approval_path(registry_path,command):
    _,source,output=canonical(command)
    target=re.search(r'CMakeFiles/('+PRODUCTION_TARGET+r')\.dir/',output or '')
    if not target:return None
    member=hashlib.sha256((target[1]+'|'+os.path.abspath(source)).encode()).hexdigest()
    return registry_path.parent/'members'/member/'codegen.json'

def ensure_approval(registry_path,path=None):
    # Make's missing-output rule restores metadata from the current successful
    # census, never from an object or a historical compilation checkpoint.
    registry=json.loads(registry_path.read_text())
    if path is None:
        for row in registry.values():
            write(Path(row['ir']).with_name('codegen.json'),approval_text(row))
    else:
        matches=[r for r in registry.values() if Path(r['ir']).parent==path.parent]
        if len(matches)!=1:raise RuntimeError('no unique current IR approval: '+str(path))
        write(path,approval_text(matches[0]))

def replace_if_changed(pending,path):
    if path.exists() and path.read_bytes()==pending.read_bytes():pending.unlink()
    else:pending.replace(path)


def publish_approvals(out,rows):
    ownership=out/'approval-outputs.json'
    active_approvals={Path(row['ir']).with_name('codegen.json') for row in rows}
    previous=set(map(Path,json.loads(ownership.read_text()))) if ownership.exists() else set()
    registry=out/'registry.json'
    if registry.exists():
        previous.update(Path(row['ir']).with_name('codegen.json')
                        for row in json.loads(registry.read_text()).values())
    if any(path.parent.parent!=out/'members' or path.name!='codegen.json'
           for path in previous|active_approvals):
        raise ValueError('Approval output outside declared members directory')
    # Journal all possible writes before publishing any of them, so a failed
    # attempt can be cleaned on retry without searching the members directory.
    write(ownership,json.dumps(sorted(map(str,previous|active_approvals)))+'\n')
    invalidated_objects = 0
    for row in rows:
        output=row['command_output'] if 'command_output' in row else canonical(row['command'])[2]
        obj = Path(row['directory']) / output
        depfile = Path(str(obj) + '.d')
        approval=Path(row['ir']).with_name('codegen.json')
        text=approval_text(row)
        row_changed=not approval.exists() or approval.read_text()!=text
        write(approval,text)
        # Ninja imports GCC depfiles into .ninja_deps and may remove the
        # original .d file. Its absence does not invalidate a compiled object.
        # Invalidate only when the approved codegen identity actually changes.
        # The codegen launcher records approval and IR dependencies for Ninja.
        if row_changed:
            if obj.exists():
                invalidated_objects += 1
            obj.unlink(missing_ok=True)
    for stale in previous-active_approvals:
        stale.unlink(missing_ok=True)
    write(ownership,json.dumps(sorted(map(str,active_approvals)))+'\n')
    return invalidated_objects


def canonical(command):
    result = []
    source = None
    output = None
    i = 0
    while i < len(command):
        arg = command[i]
        if arg in ('-o', '-MF', '-MT', '-MQ'):
            if arg == '-o':
                output = command[i + 1]
            i += 2
        elif arg in ('-c', '-MD', '-MMD', '-MP'):
            i += 1
        elif arg.endswith(('.c', '.cpp', '.cc')) and not arg.startswith('-'):
            source = arg
            i += 1
        else:
            result.append(arg)
            i += 1
    if source is None:
        raise ValueError('production compiler command lacks a source input')
    return result, source, output


def identity(command):
    flags, source, _ = canonical(command)
    return hashlib.sha256(json.dumps([flags, source]).encode()).hexdigest()


def codegen(command, ir):
    flags, _, output = canonical(command)
    # Preprocessor and language flags have already been applied to the exact
    # original input. Keep target, optimization and instrumentation for codegen.
    args = [flags[0]]
    i = 1
    while i < len(flags):
        flag = flags[i]
        if flag in ('-arch', '-isysroot', '-target'):
            args += flags[i:i+2]
            i += 2
        elif flag in ('-fPIC', '-fpic', '-fPIE', '-fpie', '-fno-pic', '-fno-pie'):
            args.append(flag)
            i += 1
        elif flag.startswith(('-O', '-g', '-fsanitize=', '-fno-sanitize=',
                              '-mmacosx-version-min=', '-fstack-protector')):
            args.append(flag)
            i += 1
        else:
            i += 1
    return [*args, '-c', str(ir), '-o', output]


def census(build, lowerer):
    # Object launchers also import this module, once per production TU. Load
    # the census scheduler only when running the whole-program pass.
    from concurrent.futures import ThreadPoolExecutor
    started = time.perf_counter()
    phases = {}
    member_profiles = {}
    build = build.resolve()
    out = build / 'semantic-slots'
    out.mkdir(parents=True, exist_ok=True)
    lowerer_hash = digest(lowerer)
    db = json.loads((build / 'compile_commands.json').read_text())
    selected = []
    for entry in db:
        command = entry.get('arguments') or shlex.split(entry['command'])
        if not re.search(r'CMakeFiles/' + PRODUCTION_TARGET + r'\.dir/', ' '.join(command)):
            continue
        if Path(entry['file']).suffix not in ('.c', '.cpp', '.cc'):
            continue
        selected.append((entry, command, canonical(command)))
    if not selected:
        raise ValueError('no participating production translation units')
    from frontend_prefix import PrefixSession, compiler_workers
    from incremental import InputEpoch
    input_epoch = InputEpoch()
    prefixes = PrefixSession(build/'compiler-prefixes/native',
        [(facts[0],facts[1],entry['directory']) for entry,command,facts in selected], input_epoch=input_epoch)
    dependency_hashes = {}
    # Header identity is shared across translation units. Resolve each spelling
    # once per census, while retaining the exact same symlink-aware operation.
    # The cache is process-local; no prior build's filesystem identity is trusted.
    @functools.lru_cache(maxsize=None)
    def resolve_dependency(directory, path):
        return str(input_epoch.resolve(Path(directory) / path))
    # Hashes are shared across TU receipts. Source content, not timestamps alone,
    # determines reuse. Each successful compiler depfile defines its input set.
    def fingerprint(paths):
        result = {}
        for path in paths:
            # Most dependencies are shared headers already fingerprinted by
            # another TU. Do not construct a Path for each cache hit.
            if path not in dependency_hashes:
                dependency_hashes[path] = input_epoch.fingerprint(path)
            result[path] = dependency_hashes[path]
        return result
    frontends = {}
    compiler_inputs = {}
    for _, command, facts in selected:
        compiler = facts[0][0]
        if compiler in frontends:
            continue
        version = subprocess.check_output([compiler, '--version'], text=True)
        installed = re.search(r'^InstalledDir:\s*(.+)$', version, re.M)
        if not installed:
            raise ValueError('configured compiler lacks an InstalledDir identity')
        binary = str((Path(installed[1]) / 'clang').resolve())
        fingerprint([binary])
        frontends[compiler] = dict(version=version, binary=binary,
                                   sha256=dependency_hashes[binary])
        compiler_inputs[compiler]={compiler:digest(compiler),binary:dependency_hashes[binary]}
    launcher=build/'guest32-compiler/native-object-launcher'
    if launcher.is_file():
        launcher_inputs=fingerprint([str(launcher)])
        for inputs in compiler_inputs.values():inputs.update(launcher_inputs)
    from frontend_batch import contract as source_contract, run as run_source_batch, split_trace as split_source_trace
    source_tool=build/'guest32-compiler/guest32-codegen'
    source_declaration,shared_inputs=source_contract(source_tool)
    linked_compiler=source_declaration.get('compiler')
    shared_compilers={compiler for compiler in frontends if linked_compiler
                      and Path(compiler).resolve()==Path(linked_compiler).resolve()}
    if shared_compilers:
        producer_inputs=fingerprint(list(map(str,shared_inputs)))
        for compiler in shared_compilers:frontends[compiler]['producer']=producer_inputs
    def prepare_native(row):
        member_started = time.perf_counter()
        entry, command, (original_flags,source,output) = row
        key=hashlib.sha256(json.dumps([original_flags,source]).encode()).hexdigest()
        target = re.search(r'CMakeFiles/(' + PRODUCTION_TARGET + r')\.dir/', ' '.join(command))[1]
        member = hashlib.sha256((target + '|' + os.path.abspath(entry['file'])).encode()).hexdigest()
        directory = out / 'members' / member
        directory.mkdir(parents=True, exist_ok=True)
        ir = directory / 'original.bc'
        dep = directory / 'original.d'
        receipt = directory / 'receipt.json'
        flags=list(original_flags)
        prefix_started = time.perf_counter()
        flags, prefix_inputs = prefixes.apply(flags, source, entry['directory'])
        prefix_seconds = time.perf_counter()-prefix_started
        pending_ir = directory / 'original.pending.bc'
        # Preserve frontend optimization/debug settings (including predefined
        # macros). Disable LLVM passes, not source-language compilation modes.
        # This bitcode is also the input to ordinary production object codegen.
        cmd = [*flags, '-Xclang', '-disable-O0-optnone',
               '-Xclang', '-disable-llvm-passes', '-c', '-emit-llvm', source,
               '-ftime-trace=' + str(directory / 'frontend-time-trace.json'),
               '-ftime-trace-granularity=1000',
               '-MD', '-MF', str(dep), '-MT', str(ir), '-o', str(pending_ir)]
        env = {k: os.environ.get(k) for k in ('SDKROOT', 'CPATH', 'C_INCLUDE_PATH', 'CPLUS_INCLUDE_PATH', 'MACOSX_DEPLOYMENT_TARGET')}
        old = json.loads(receipt.read_text()) if receipt.exists() else None
        valid = False
        reason = 'missing_receipt_or_ir'
        if old and ir.exists():
            try:
                checks = (
                    ('command', lambda: old['command'] == cmd),
                    ('environment', lambda: old['environment'] == env),
                    ('frontend', lambda: old.get('frontend') == frontends[flags[0]]),
                    ('prefix_inputs', lambda: set(prefix_inputs) <= set(old['inputs'])),
                    ('inputs', lambda: old['inputs'] == fingerprint(old['inputs'])),
                    ('ir_content', lambda: old['ir_sha256'] == digest(ir)),
                )
                valid = True
                for name, check in checks:
                    if not check():
                        valid = False
                        reason = name
                        break
            except FileNotFoundError:
                reason = 'missing_input'
                valid = False
        checked = time.perf_counter()
        def complete(result=None, action_seconds=0.0, pooled=False):
            finish_started=time.perf_counter()
            dependency_seconds=receipt_seconds=0.0
            dependency_count = 0
            if not valid:
                p = result
                if p is None:raise RuntimeError('missing source compilation result: '+source)
                (directory / 'frontend.log').write_text(p.stdout + p.stderr)
                if p.returncode:
                    raise RuntimeError('production IR census failed: ' + source + '\n' + p.stderr[-4000:])
                rewritten_paths=None
                if prefix_inputs:
                    rewritten_paths=prefixes.rewrite_dependencies(dep, prefix_inputs, entry['directory'])
                replace_if_changed(pending_ir,ir)
                dependency_started = time.perf_counter()
                paths = rewritten_paths if rewritten_paths is not None else dependency_paths(dep.read_text())
                paths = [resolve_dependency(entry['directory'], p) for p in paths]
                paths += [resolve_dependency(entry['directory'], flags[0])]
                paths += [frontends[flags[0]]['binary']]
                if pooled:paths += list(map(str,shared_inputs))
                dependency_count = len(paths)
                dependency_seconds = time.perf_counter()-dependency_started
                receipt_started = time.perf_counter()
                receipt_inputs=fingerprint(paths)
                write(receipt, json.dumps(dict(command=cmd, environment=env,
                    frontend=frontends[flags[0]], inputs=receipt_inputs,
                    ir_sha256=digest(ir)), sort_keys=True))
                receipt_seconds = time.perf_counter()-receipt_started
            member_profiles[key] = dict(source=source, reused=valid,
                prefix_preparation_seconds=prefix_seconds,
                miss_reason=None if valid else reason,
                environment_changes={name: dict(previous=old['environment'].get(name), current=value)
                    for name, value in env.items()
                    if old and old.get('environment', {}).get(name) != value},
                frontend_trace=str(directory / 'frontend-time-trace.json'),
                compiler_process_seconds=0.0 if pooled else action_seconds,
                compiler_action_seconds=action_seconds if pooled else 0.0,
                execution_kind="persistent_frontend" if pooled else "compiler_process",
                dependency_resolution_seconds=dependency_seconds,
                dependency_count=dependency_count,
                fingerprint_and_receipt_seconds=receipt_seconds,
                validation_seconds=max(0.0, checked-member_started-prefix_seconds),
                emission_seconds=action_seconds+time.perf_counter()-finish_started,
                wall_seconds=checked-member_started+action_seconds+time.perf_counter()-finish_started,
                timing_scope="Per-member active costs; inclusive cohort/driver time is in frontend-batch-profile.json")
            return dict(key=key, source=source, ir=str(ir), command=command,
                        command_flags=original_flags,command_source=source,command_output=output,
                        directory=entry['directory'], inputs=sorted(old['inputs'] if valid else receipt_inputs),
                        codegen_inputs=compiler_inputs[flags[0]])
        request=dict(flags=[*flags,'-Xclang','-disable-O0-optnone','-Xclang','-disable-llvm-passes'],
            source=source,output=str(pending_ir),depfile=str(dep),dep_target=str(ir),format='bc',
            trace=str(directory/'frontend-time-trace.json'))
        return dict(valid=valid,command=cmd,directory=entry['directory'],
            request=request,pooled=flags[0] in shared_compilers,complete=complete)
    phases['setup_seconds'] = time.perf_counter()-started
    phase_started = time.perf_counter()
    workers=compiler_workers()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        prepared=list(pool.map(prepare_native,selected))
    preparation_seconds=time.perf_counter()-phase_started
    pending=[job for job in prepared if not job['valid'] and job['pooled']]
    records={};batch_profile=dict(jobs=0,compiler_batch_seconds=0.0,driver_expansions=0)
    trace_publication_seconds=0.0
    if pending:
        directories={job['directory'] for job in pending}
        if len(directories)!=1:raise ValueError('source cohort requires one compilation directory')
        records_list,batch_profile=run_source_batch([j['request'] for j in pending],out/'frontend-batch',
            source_tool,workers=workers,directory=next(iter(directories)),trace=True)
        records={r['output']:r for r in records_list}
        trace_started=time.perf_counter()
        split_source_trace(batch_profile['trace'],[j['request'] for j in pending])
        trace_publication_seconds=time.perf_counter()-trace_started
    def finish_native(job):
        if job['valid']:
            trace=Path(job['request']['trace'])
            if not trace.exists():write(trace,json.dumps(dict(traceEvents=[],reused=True,source=job['request']['source'])))
            return job['complete'](pooled=job['pooled'])
        if job['pooled']:
            record=records[job['request']['output']]
            result=subprocess.CompletedProcess(job['command'],0,'',record['stderr'])
            return job['complete'](result,record['seconds'],True)
        started_action=time.perf_counter()
        result=subprocess.run(job['command'],cwd=job['directory'],capture_output=True,text=True)
        return job['complete'](result,time.perf_counter()-started_action)
    publication_started=time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows=list(pool.map(finish_native,prepared))
    publication_seconds=time.perf_counter()-publication_started
    batch_profile.update(compiled=len(pending),reused=sum(j['valid'] for j in prepared),
        external_compiler_actions=sum(not j['valid'] and not j['pooled'] for j in prepared))
    verification_started=time.perf_counter()
    prefixes.verify()
    prefixes.report(out/'prefix-profile.json')
    batch_profile.update(preparation_seconds=preparation_seconds,
        trace_publication_seconds=trace_publication_seconds,
        receipt_publication_seconds=publication_seconds,
        final_verification_seconds=time.perf_counter()-verification_started,
        timing_scope='Sequential components of the inclusive IR census; preparation includes fresh header prefixes.')
    write(out/'frontend-batch-profile.json',json.dumps(batch_profile,indent=2)+'\n')
    phases['ir_census_seconds'] = time.perf_counter()-phase_started
    phase_started = time.perf_counter()
    manifest = out / 'inputs.json'
    contracts = Path(__file__).with_name('semantic_slot_lifetimes.json')
    boundaries = json.loads(contracts.read_text())['boundaries']
    game = Path(__file__).resolve().parents[2] / 'upstream/pokeheartgold'
    census_sources={input_epoch.resolve(row['source']) for row in rows}
    for boundary in boundaries:
        source = game / boundary['owner']
        if boundary['effect'] != 'release' or digest(source) != boundary['source_sha256']:
            raise ValueError('original lifetime boundary requires renewed source proof: ' + str(source))
        if not lifetime_provider_sources(source, build, game).intersection(census_sources):
            raise ValueError('lifetime provider is outside the original production census: ' + str(source))
    from native_tables import registered_tables
    native_tables, table_obligations = registered_tables(game, digest)
    resource_contracts = Path(__file__).with_name('native_resource_contracts.json')
    resources = json.loads(resource_contracts.read_text())
    for relative, expected in resources.get('evidence_inputs',{}).items():
        if digest(game/relative)!=expected:
            raise ValueError('resource service semantics require renewed original proof: '+relative)
    effects = list(resources['observations'])
    resource_owners = []
    for owner in resources['owners']+resources.get('fusion_owners',[]):
        source = game/owner['source']
        if digest(source) != owner['source_sha256']:
            raise ValueError('resource event owner requires renewed source proof: '+str(source))
        providers = lifetime_provider_sources(source, build, game)
        selected = [r for r in rows if input_epoch.resolve(r['source']) in providers]
        if not selected:
            raise ValueError('resource event provider is outside production census: '+str(source))
        resource_owners.append(dict(source=str(source), source_sha256=digest(source),
                                    modules=[r['ir'] for r in selected]))
        effects.extend(owner.get('events',[]))
    write(manifest, json.dumps(dict(modules=[row['ir'] for row in rows], lifetimes=boundaries,
                                   native_tables=native_tables, resource_effects=effects,
                                   resource_fusions=resources.get('fusions',[]),
                                   allocation_contracts=resources.get('allocations',[])), indent=2))
    pending = out / 'plan.pending.json'
    phases['lifetime_validation_seconds'] = time.perf_counter()-phase_started
    phase_started = time.perf_counter()
    ir_hashes = {row['ir']: digest(row['ir']) for row in rows}
    analysis_inputs = dict(compiler_sha256=lowerer_hash,
        manifest_sha256=digest(manifest), ir_sha256=ir_hashes)
    analysis_receipt = out / 'analysis-receipt.json'
    analysis_reused = False
    if analysis_receipt.exists() and pending.exists():
        previous = json.loads(analysis_receipt.read_text())
        analysis_reused = (previous.get('inputs') == analysis_inputs
                           and previous.get('output_sha256') == digest(pending))
    if not analysis_reused:
        subprocess.run([str(lowerer), '--semantic-slots', 'analyze', str(manifest), str(pending)], check=True)
        write(analysis_receipt, json.dumps(dict(inputs=analysis_inputs,
            output_sha256=digest(pending)), sort_keys=True) + '\n')
    phases['whole_program_analysis_seconds'] = time.perf_counter()-phase_started
    phase_started = time.perf_counter()
    if digest(lowerer) != lowerer_hash:
        raise RuntimeError('compiler changed during semantic-slot census; rebuild required')
    plan = json.loads(pending.read_text())
    plan['input_sha256'] = ir_hashes
    plan['compiler_sha256'] = lowerer_hash
    plan['frontends'] = frontends
    plan['translation_units'] = len(rows)
    plan['native_table_obligations'] = table_obligations
    plan['resource_owners'] = resource_owners
    # A source-owned lifecycle summary must be proved in the selected provider,
    # never by a same-named function in an unrelated image.
    for owner, evidence in zip(resources['owners'], resource_owners):
        for effect in owner['events']:
            if 'cancel_before_destroy' not in effect:
                continue
            proofs = [s for s in plan['resource_sites']
                      if s['function']==effect['function'] and s.get('effect')=='cancel-before-destroy'
                      and s['module'] in evidence['modules'] and s['status']=='validated']
            if len(proofs)!=1:
                raise ValueError('resource summary lacks unique selected provider proof: '+effect['function'])
    getter_modules = {m for o in resource_owners[len(resources['owners']):] for m in o['modules']}
    for fusion in resources.get('fusions',[]):
        providers = [r for r in plan['resource_providers'] if r['function']==fusion['get']
                     and r['module'] in getter_modules]
        loader = plan['signatures'].get(fusion['load'])
        expected = [True if i=='output' else loader['pointer_args'][i]
                    for i in fusion['arguments']] if loader else None
        if (len(providers)!=1 or not providers[0]['pointer_return']
                or providers[0]['pointer_args']!=expected):
            raise ValueError('retained getter lacks source-owned native ABI proof: '+fusion['get'])
    eliminated = {(s['module'],s['function'],s['instruction']) for s in plan['native_sites']
                  if s['rule']=='R6' and s['status']=='transformed'}
    for site in plan['resource_sites']:
        if (site['module'],site['function'],site['instruction']) in eliminated:
            site['status']='eliminated'
            site['reason']='raw unpack replaced by admitted retained-native getter; see native_sites proof'
    write(out / 'plan.json', json.dumps(plan, indent=2, sort_keys=True) + '\n')
    affected = set(plan['affected_modules'])
    registry = {}
    for row in rows:
        row['ir_sha256'] = ir_hashes[row['ir']]
        row['transformed'] = row['ir'] in affected
        if row['transformed']:
            native = Path(row['ir']).with_name('promoted.ll')
            pending_native = native.with_name('promoted.pending.ll')
            subprocess.run([str(lowerer), '--semantic-slots', 'apply', str(out / 'plan.json'), row['ir'], str(pending_native)], check=True)
            replace_if_changed(pending_native,native)
            row['native_ir'] = str(native)
            row['native_sha256'] = digest(native)
        registry[row['key']] = row
    if digest(lowerer) != lowerer_hash:
        raise RuntimeError('compiler changed during pointer-slot application; rebuild required')
    registry_text = json.dumps(registry, indent=2, sort_keys=True) + '\n'
    registry_path = out / 'registry.json'
    changed = not registry_path.exists() or registry_path.read_text() != registry_text
    invalidated_objects = publish_approvals(out,rows)
    write(registry_path, registry_text)
    table_dependencies = {str(game/p) for t in native_tables for p in t['inputs']}
    table_dependencies.update(str(game/o['source']) for o in resources['owners']+resources.get('fusion_owners',[]))
    table_dependencies.update(str(game/p) for p in resources.get('evidence_inputs',{}))
    dependencies = sorted({p for row in rows for p in row['inputs']} | {str(contracts)}
                          | table_dependencies
                          | {str(resource_contracts),str(Path(__file__).parents[2]/'cmake/data/native_data_layouts.json')})
    def escape(path):
        return str(path).replace('\\', '\\\\').replace(' ', '\\ ').replace('#', '\\#').replace('$', '$$')
    write(out / 'census.d', escape(out / 'complete.stamp') + ': ' + ' '.join(map(escape, dependencies)) + '\n')
    write(out / 'complete.stamp', digest(out / 'plan.json') + '\n' + digest(out / 'registry.json') + '\n')
    (out / 'complete.stamp').touch()
    phases['application_and_outputs_seconds'] = time.perf_counter()-phase_started
    misses = {}
    for profile in member_profiles.values():
        if not profile['reused']:
            reason = profile['miss_reason']
            misses[reason] = misses.get(reason, 0) + 1
    reused = sum(profile['reused'] for profile in member_profiles.values())
    # Timing data must stay outside registry/receipts: changing measurements
    # must never invalidate otherwise identical production objects.
    write(out / 'profile.json', json.dumps(dict(phases=phases,
        total_seconds=time.perf_counter()-started,
        translation_units=len(rows), reused=reused, compiled=len(rows)-reused,
        miss_reasons=misses, analysis_reused=analysis_reused,
        dependency_path_cache=dict(resolve_dependency.cache_info()._asdict()),
        analyzer_profile=str(pending) + '.profile.json', registry_changed=changed,
        invalidated_objects=invalidated_objects,
        members=sorted(member_profiles.values(), key=lambda p: p['wall_seconds'], reverse=True)),
        indent=2) + '\n')
    print('ABI profile: IR %.1fs (%d reused / %d compiled); analysis %.1fs (%s); outputs %.1fs; %d objects invalidated' %
          (phases['ir_census_seconds'], reused, len(rows)-reused,
           phases['whole_program_analysis_seconds'], 'reused' if analysis_reused else 'computed',
           phases['application_and_outputs_seconds'], invalidated_objects))
    print('semantic pointer slots: %d production TUs, %d transformed, %d admitted fields' %
          (len(rows), sum(r['transformed'] for r in rows), len(plan['slots'])))


def launch(registry_path, command):
    approval=approval_path(registry_path,command)
    if approval is not None:
        if not approval.exists():raise RuntimeError('production IR approval missing; run build.sh: '+str(approval))
        row=json.loads(approval.read_text())
        if row.get('key')!=identity(command):
            raise RuntimeError('changed production command requires a fresh semantic-slot census: '+row['source'])
    else:
        # Non-production compiler fixtures keep the existing registry interface.
        registry = json.loads(registry_path.read_text())
        row = registry.get(identity(command))
    if row is None:
        _, source, _ = canonical(command)
        if any(r['source'] == source for r in registry.values()):
            raise RuntimeError('changed production command requires a fresh semantic-slot census: ' + source)
        return subprocess.call(command)
    ir = row['native_ir'] if row['transformed'] else row['ir']
    expected_hash = row['native_sha256'] if row['transformed'] else row['ir_sha256']
    if digest(ir) != expected_hash:
        raise RuntimeError('production IR receipt changed: ' + ir)
    result = subprocess.call(codegen(command, ir))
    if result == 0 and '-MF' in command:
        # This dependency belongs to this object, not to its shared source.
        # Transformed IR codegen does not emit the original header depfile.
        depfile = Path(command[command.index('-MF') + 1])
        _, _, output = canonical(command)
        def escape(path):
            return str(path).replace('\\', '\\\\').replace(' ', '\\ ').replace('#', '\\#').replace('$', '$$')
        # Header/source changes first refresh the mandatory census. An object
        # consumes only its approved IR; unrelated global facts cannot stale it.
        dependencies = ([approval,Path(ir),*map(Path,row.get('codegen_inputs',{}))] if approval is not None else
                        [registry_path,registry_path.with_name('plan.json'),*row.get('inputs',[])])
        depfile.write_text(escape(output) + ': ' + ' '.join(map(escape, dependencies)) + '\n')
    if result == 0 and row['transformed']:
        _, _, output = canonical(command)
        write(str(output) + '.semantic-slot.json', json.dumps(dict(
            source=row['source'], native_ir=row['native_ir'],
            native_sha256=row['native_sha256'], object_sha256=digest(output),
            **({'approval_sha256':digest(approval)} if approval is not None else
               {'registry_sha256':digest(registry_path)})), sort_keys=True) + '\n')
    return result


if __name__ == '__main__':
    if len(sys.argv) in (3,4) and sys.argv[1]=='ensure':
        ensure_approval(Path(sys.argv[2]),Path(sys.argv[3]) if len(sys.argv)==4 else None);sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == 'launch':
        sys.exit(launch(Path(sys.argv[2]), sys.argv[3:]))
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--lowerer', type=Path, required=True)
    args = parser.parse_args()
    lock = args.build.resolve() / 'semantic-slots/census.lock'
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        census(args.build, args.lowerer)
