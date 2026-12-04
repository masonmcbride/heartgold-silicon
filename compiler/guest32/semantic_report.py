"""Join native semantic sites to current source, approved objects and providers.

Run after the canonical build. A census is coverage evidence, not a gameplay
proof. Preserve supplied scenario/history records and their verification state.
"""
import argparse
from collections import Counter
import functools
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


@functools.lru_cache(None)
def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@functools.lru_cache(None)
def symbols(path):
    rows=[line.split() for line in subprocess.check_output(['nm',str(path)],text=True).splitlines()]
    return ({p[-1] for p in rows if len(p)>=2},
            {p[-1] for p in rows if len(p)>=2 and p[-2]!='U'})


@functools.lru_cache(None)
def direct_outputs(build, node):
    query=subprocess.check_output(['ninja','-C',str(build),'-t','query',node],text=True)
    after=False;outputs=[]
    for line in query.splitlines():
        if line.strip()=='outputs:':
            after=True
            continue
        if after:
            path=Path(line.strip())
            path=path if path.is_absolute() else build/path
            if path.exists() and path.is_relative_to(build):
                outputs.append(path)
    return outputs


@functools.lru_cache(None)
def linked_outputs(build, obj):
    """Follow object membership and direct links; archive ordering isn't membership."""
    candidates=[]
    for path in direct_outputs(build,str(obj.relative_to(build))):
        if path.suffix=='.a':
            candidates.extend(direct_outputs(build,str(path.relative_to(build))))
        else:
            candidates.append(path)
    outputs=set()
    for path in candidates:
        relative=path.relative_to(build)
        if path.name=='heartgold' or (path.suffix=='.dylib' and
                (len(relative.parts)==1 or relative.parts[0]=='native-overlays')):
            outputs.add(path)
    return sorted(outputs)


def report(build, worklist):
    root=Path(__file__).resolve().parents[2]
    game=root/'upstream/pokeheartgold'
    sys.path.insert(0,str(root/'cmake'))
    from native_image_graph import ownership, parse_manifest
    images=parse_manifest(game/'main.lsf')
    owners=ownership(images)
    registry=json.loads((build/'semantic-slots/registry.json').read_text())
    by_ir={r['ir']:r for r in registry.values()}
    plan=json.loads((build/'semantic-slots/plan.json').read_text())
    supplied=json.loads(worklist.read_text())
    def provenance(row):
        source=Path(row['source'])
        original=source
        if source.is_relative_to(build/'native'):
            original=game/source.relative_to(build/'native')
        relative=original.relative_to(game).as_posix() if original.is_relative_to(game) else str(original)
        return original,relative
    receipts=[]
    families=[('native-transformation',s) for s in plan['native_sites']]+[
              ('resource-event',s) for s in plan['resource_sites']]
    for family,site in families:
        row=by_ir[site['module']]
        original,relative=provenance(row)
        obj=Path(row['directory'])/row['command_output']
        target=re.search(r'CMakeFiles/([^/]+)\.dir/',row['command_output'])[1]
        providers=[dict(image=name,id=images[name]['id'])
                   for name in owners.get(str(Path(relative).with_suffix('.o')),[])]
        locator=dict(source=relative,source_sha256=digest(original),
                     function=site['function'],instruction=site['instruction'],
                     ir=site['ir'],rule=site['rule'],version=site['version'])
        receipt=dict(site,site_id=hashlib.sha256(json.dumps(locator,sort_keys=True).encode()).hexdigest(),
                     analysis_family=family,
                     original_source=str(original),original_source_sha256=digest(original),
                     production_source=row['source'],production_source_sha256=digest(row['source']),
                     original_ir_sha256=row['ir_sha256'],
                     selected_ir=row.get('native_ir') if row['transformed'] else row['ir'],
                     selected_ir_sha256=row.get('native_sha256') if row['transformed'] else row['ir_sha256'],
                     compile_command_sha256=hashlib.sha256(json.dumps(row['command']).encode()).hexdigest(),
                     object=str(obj),object_sha256=digest(obj),target=target,original_images=providers)
        receipt['receipt_id']=hashlib.sha256((receipt['site_id']+'|'+family).encode()).hexdigest()
        assert digest(receipt['selected_ir'])==receipt['selected_ir_sha256']
        assert digest(site['module'])==row['ir_sha256']
        if row['transformed']:
            proof_path=Path(str(obj)+'.semantic-slot.json')
            proof=json.loads(proof_path.read_text())
            assert proof['object_sha256']==digest(obj),obj
            assert proof['native_sha256']==row['native_sha256'],obj
            approval=Path(row['ir']).with_name('codegen.json')
            assert proof['approval_sha256']==digest(approval),obj
            receipt['object_approval']=str(proof_path)
        imported_symbol=site.get('getter') or (site.get('callee') if site['rule']=='R4' and site['status']=='transformed' else None)
        if imported_symbol:
            imported=subprocess.check_output(['nm','-u',str(obj)],text=True)
            assert '_'+imported_symbol in imported,(obj,imported_symbol)
            linked=[]
            for artifact in linked_outputs(build,obj):
                all_symbols,defined=symbols(artifact)
                if '_'+site['function'] in defined and '_'+imported_symbol in all_symbols:
                    linked.append(dict(path=str(artifact),sha256=digest(artifact)))
            if site.get('getter'):
                assert linked,(obj,site['function'],imported_symbol)
            receipt['linked_images']=linked
            if not linked:
                receipt['link_obligation']='compiled call proved; consumer body was not found in current linked image symbol tables'
            receipt['tests']=['native_semantic_rules','native_source_pipeline']
        receipts.append(receipt)
    # This is a join to supplied rows, not a second historical classification.
    # Exact source roots for the first five scenarios are source observations;
    # remaining scenarios keep their supplied anchors and unresolved root proof.
    roots={
      'G01':['src/scrcmd_c.c','src/hatch_egg_task.c','src/application/hatch_egg_app.c','src/application/hatch_egg_gfx.c'],
      'G02':['src/evolution_scene.c'],
      'G03':['src/field/encounter_effect.c','src/field/encounter_effect_wild.c','src/battle/battle_command.c'],
      'G04':['src/battle/battle_command.c','src/catching_show.c'],
      'G05':[p for image in images.values() for o in image['objects']
             if o.startswith('src/field/encounter_effect') for p in [o[:-2]+'.c'] if (game/p).exists()]}
    scenarios=[]
    for scenario in supplied['gameplay_queue']:
        sources=[]
        for relative in dict.fromkeys(roots.get(scenario['id'],[])):
            source=game/relative
            assert source.exists(),source
            matched=[r for r in receipts if r['original_source']==str(source)]
            resource_anchors=[dict(line=n,text=line.strip()) for n,line in enumerate(source.read_text().splitlines(),1)
                              if re.search(r'\bNARC_[A-Za-z0-9_]+',line)]
            sources.append(dict(source=relative,source_sha256=digest(source),
                images=owners.get(str(Path(relative).with_suffix('.o')),[]),
                resource_anchors=resource_anchors,
                native_site_counts=dict(Counter(s['status'] for s in matched))))
        scenarios.append(dict(scenario,observed_roots=sources,
            current_gameplay_verification='not exercised; checkbox evidence not imported',
            unresolved='transitive call/callback, resource-selection and runtime scenario evidence still required'))
    return dict(schema=1,worklist=str(worklist),worklist_sha256=digest(worklist),
        production_translation_units=plan['translation_units'],
        validated_table_contracts=len(plan['native_tables']),
        native_site_counts=dict(Counter(s['rule']+':'+s['status'] for s in plan['native_sites'])),
        resource_site_counts=dict(Counter(s['rule']+':'+s['status'] for s in plan['resource_sites'])),
        recovered_production_address_narrowings=sum(bool(s.get('recovers_narrowed_address')) for s in plan['native_sites']),
        manually_reviewed_physical_sites=len({s['site_id'] for s in receipts
            if s['function'] in ['DressUpMon_CreateEx','FreeBgTilemapBuffer','WildEffect_LoadCharData']}),
        reviewed_scope='executable rules evaluated every census module; blocked sites are obligations, not confirmed defects or manual review claims',
        slot_obligations=plan['blocked'],table_obligations=plan['native_table_obligations'],
        receipts=receipts,scenario_queue=scenarios,
        supplied_history=supplied['historical_runtime_records'],
        supplied_law_routing=supplied['laws'],
        linked_closure=json.loads((build/'native-overlays/dynamic-closure.json').read_text()),
        remaining_rule_obligations={
            'R1':'arithmetic domains, cross-call narrowing, serialized/MMIO distinctions and escaping aliases require stronger original frontend facts',
            'R2':'production ARM32 declaration identity/layout extraction, connected allocation/copy/clear resizing, allocator alignment and peak-live bytes remain unproved',
            'R3':'native table consumer checks cover registered geometry; raw enclosing aliases and returned callback owners are blocked',
            'R4':'direct pointer-call arguments require complete agreeing provider types and closed native transports; getter admission and existing bridges retained; aggregate returns, indirect ABI and H17/H18 still need evidence',
            'R5':'cancel-before-destroy and local dominating-destroy schedules checked; cross-function, callback and transition lifetime invariants remain obligations',
            'R6':'closed local loader/unpack pairs fused; other raw unpackers, transitive resource consumers and concrete invalid-asset selections remain obligations',
            'R7':'existing SDK/source corrections retained and tested; no blanket proof of original effects or gameplay algorithms',
            'V':'object approval and linked getter imports verified here; scenario coverage and normal save/reload need isolated gameplay evidence'})


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--build',type=Path,required=True)
    p.add_argument('--worklist',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    evidence=report(a.build.resolve(),a.worklist.resolve())
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(evidence,indent=2,sort_keys=True)+'\n')
    print(json.dumps({k:evidence[k] for k in ['production_translation_units','validated_table_contracts','native_site_counts','resource_site_counts']}))
