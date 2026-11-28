"""Complete rule/child ledger with explicit coverage and unobserved intervals."""
import argparse
from collections import defaultdict
import csv
import gzip
import json
from pathlib import Path
import shlex
import shutil
import statistics
import subprocess
import xml.etree.ElementTree as ET


def union(intervals):
    total=0.;end=float('-inf')
    for lo,hi in sorted(intervals):
        if hi>lo:
            total+=max(0.,hi-max(lo,end));end=max(end,hi)
    return total


def snapshot(build,trace):
    """Freeze the graph and log before CTest can modify canonical artifacts."""
    build=Path(build);out=Path(trace)/'inventory-inputs';out.mkdir(exist_ok=True)
    result=subprocess.run(['ninja','-C',str(build),'-t','compdb'],text=True,capture_output=True,check=True)
    (out/'graph.json').write_text(result.stdout)
    shutil.copyfile(build/'.ninja_log',out/'ninja.log')
    if (build/'logs/bootstrap.log').exists():shutil.copyfile(build/'logs/bootstrap.log',out/'bootstrap.log')
    profiles={}
    for pattern in ('asset-plans/*-profile.json','semantic-slots/*profile.json',
                    'provider-closure170/*profile.json','provider-compilation/*report.json',
                    'semantic-slots/frontend-batch/*report.json',
                    'native-source-batch/*profile.json','native-overlays/*profile.json'):
        for path in sorted(build.glob(pattern)):
            profiles[str(path.relative_to(build))]=json.loads(path.read_text())
    (out/'component-profiles.json').write_text(json.dumps(profiles,indent=2)+'\n')


def operation(command):
    if not command:return 'empty command','unclassified'
    name=Path(command[0]).name
    if name=='time' or any(Path(x).name=='trace_build.py' for x in command):
        return name+' instrumentation wrapper','instrumentation'
    scripts=[Path(x).name for x in command if x.endswith('.py')]
    if scripts:
        script=scripts[0]
        position=next(i for i,x in enumerate(command) if Path(x).name==script)
        mode=command[position+1] if position+1<len(command) and command[position+1] in ('launch','ensure') else ''
        return script+(' '+mode if mode else ''),'orchestration/generation/validation'
    if name in ('clang','clang++','cc','c++') or name.startswith('clang-'):
        if '-emit-llvm' in command:return name+' frontend IR','compiler'
        if '-c' in command:return name+' object compilation','compiler'
        return name+' link/driver','linker'
    if name in ('guest32-lower','guest32-codegen','native-object-launcher'):
        mode=next((x for x in command[1:] if x.startswith('--')), 'backend')
        return name+' '+mode,('orchestration/generation/validation' if name=='native-object-launcher' else 'compiler/analysis')
    if name in ('ar','llvm-ar','ranlib','llvm-ranlib'):return name,'archive'
    if name in ('nm','llvm-nm','otool','dyld_info','lipo','xcrun'):return name,'inspection/tool startup'
    if name=='hg_asset_compiler':return name,'asset compiler'
    return name,'other tool (inspect command)'


def band(seconds):
    if seconds<=.01:return '<=10 ms'
    if seconds<=.1:return '10–100 ms'
    if seconds<=1:return '100–1000 ms'
    if seconds<=5:return '1–5 seconds'
    return '>5 seconds'


def profile_metrics(profiles):
    result=[]
    def visit(source,value,path=()):
        if isinstance(value,dict):
            if 'start_ns' in value and 'end_ns' in value:
                seconds=(value['end_ns']-value['start_ns'])/1e9
                result.append(dict(source=source,path='/'.join((*path,'event_seconds')),seconds=seconds,band=band(seconds)))
            for key,item in value.items():
                if isinstance(item,(int,float)) and not isinstance(item,bool) and (key=='seconds' or key.endswith('_seconds') or (path and path[-1]=='phases')):
                    result.append(dict(source=source,path='/'.join((*path,key)),seconds=item,band=band(item)))
                else:visit(source,item,(*path,key))
        elif isinstance(value,list):
            for index,item in enumerate(value):visit(source,item,(*path,str(index)))
    for source,profile in profiles.items():visit(source,profile)
    return result


def configure_inventory(trace):
    trace=Path(trace)
    source=trace/'configure.json'
    compressed=trace/'configure.json.gz'
    if not source.exists() and not compressed.exists():return None
    with (source.open() if source.exists() else gzip.open(compressed,'rt')) as f:
        events=json.load(f)
    stacks=defaultdict(list);groups={};count=0;unmatched=0
    fields=['name','location','arguments','inclusive_seconds','outside_nested_commands_seconds']
    with gzip.open(trace/'inventory-configure.csv.gz','wt',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for event in events:
            key=(event.get('pid'),event.get('tid'))
            if event['ph']=='B':stacks[key].append([event,0.])
            elif event['ph']=='E':
                if not stacks[key]:unmatched+=1;continue
                begin,child=stacks[key].pop();seconds=(event['ts']-begin['ts'])/1e6
                outside=max(0.,seconds-child)
                if stacks[key]:stacks[key][-1][1]+=seconds
                args=begin.get('args',{});name=begin.get('name','unknown');location=args.get('location','native CMake scope')
                writer.writerow(dict(name=name,location=location,arguments=args.get('functionArgs',''),inclusive_seconds=seconds,outside_nested_commands_seconds=outside))
                group=groups.setdefault((name,location),dict(name=name,location=location,count=0,inclusive_seconds=0.,outside_nested_commands_seconds=0.,max_seconds=0.))
                group['count']+=1;group['inclusive_seconds']+=seconds;group['outside_nested_commands_seconds']+=outside;group['max_seconds']=max(group['max_seconds'],seconds)
                count+=1
    result=dict(commands=count,unmatched_events=unmatched+sum(len(s) for s in stacks.values()),
        groups=sorted(groups.values(),key=lambda x:-x['outside_nested_commands_seconds']),
        caveat='CMake commands/scopes only. Outside nested commands includes native work and waits, not CPU attribution; inclusive scopes overlap.')
    (trace/'inventory-configure-summary.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def generate(trace,bootstrap_seconds=None):
    trace=Path(trace)
    if bootstrap_seconds is None:
        prior=trace/'inventory.json'
        bootstrap_seconds=json.loads(prior.read_text()).get('bootstrap_seconds',0) if prior.exists() else 0
    stages=json.loads((trace/'stages.json').read_text())
    rules=[dict(json.loads(p.read_text()),record=p.name) for p in sorted((trace/'rules').glob('*.json')) if p.name!='summary.json']
    children=[dict(json.loads(p.read_text()),record=p.name) for p in sorted((trace/'subprocesses').glob('*.json'))]
    ledger=[];by_parent=defaultdict(list)
    for row in children:by_parent[row['parent_pid']].append(row)
    for kind,rows in [('rule',rules),('child',children)]:
        for row in rows:
            op,category=operation(row['command']);wall=row['end']-row['start']
            direct=by_parent.get(row.get('pid'),[]) if kind=='child' else []
            observed=union((max(row['start'],x['start']),min(row['end'],x['end'])) for x in direct)
            ledger.append(dict(kind=kind,record=row['record'],phase=row.get('phase','Native build'),
                operation=op,category=category,seconds=wall,band=band(wall),
                outside_observed_children_seconds=max(0.,wall-observed) if kind=='child' else None,
                command=row['command'],status=row.get('status'),start=row['start'],end=row['end']))
    groups=defaultdict(list)
    for row in ledger:groups[(row['kind'],row['phase'],row['operation'],row['category'])].append(row)
    summaries=[]
    for (kind,phase,op,category),rows in groups.items():
        times=sorted(x['seconds'] for x in rows)
        summaries.append(dict(kind=kind,phase=phase,operation=op,category=category,count=len(rows),
            summed_seconds=sum(times),median_seconds=statistics.median(times),max_seconds=max(times),
            p95_seconds=times[min(len(times)-1,int(.95*len(times)))],
            outside_children_sum_seconds=sum(x['outside_observed_children_seconds'] or 0 for x in rows),
            bands={b:sum(x['band']==b for x in rows) for b in map(band,(0,.02,.2,2,6))},
            example_command=rows[0]['command']))
    summaries.sort(key=lambda x:-x['summed_seconds'])
    stage_coverage=[]
    for stage in stages:
        start,end=stage['start'],stage['end']
        observed=[x for x in rules if x['end']>start and x['start']<end] if stage['name']=='Native build' else [x for x in children if x.get('phase')==stage['name']]
        active=union((max(start,x['start']),min(end,x['end'])) for x in observed)
        stage_coverage.append(dict(name=stage['name'],seconds=end-start,observed_union_seconds=active,
            outside_observed_seconds=max(0.,end-start-active),records=len(observed)))
    inputs=trace/'inventory-inputs';graph=json.loads((inputs/'graph.json').read_text())
    def normalize(output):
        root=Path(graph[0]['directory']) if graph else Path('.')
        p=Path(output)
        return str(p.relative_to(root)) if p.is_absolute() and p.is_relative_to(root) else str(p)
    actions={}
    for line in (inputs/'ninja.log').read_text().splitlines():
        if line.startswith('#'):continue
        fields=line.split('\t')
        if len(fields)!=5:raise ValueError('Unexpected Ninja log record')
        lo,hi,mtime,output,signature=fields
        actions.setdefault((int(lo),int(hi),signature),[]).append(normalize(output))
    output_actions={output:key for key,outputs in actions.items() for output in outputs}
    graph_ledger=[];matched=set()
    for edge in graph:
        key=output_actions.get(normalize(edge['output']))
        if key:matched.add(key)
        graph_ledger.append(dict(edge,observed=key is not None,
            ninja_seconds=(key[1]-key[0])/1000 if key else None,
            status='executed (log snapshot)' if key else 'not executed / phony / outside default target'))
    unmatched=[dict(start_ms=key[0],end_ms=key[1],seconds=(key[1]-key[0])/1000,outputs=outputs)
               for key,outputs in actions.items() if key not in matched]
    graph_coverage=dict(declared_edges=len(graph),declared_command_edges=sum(bool(x['command']) for x in graph),
        ninja_logged_actions=len(actions),mapped_actions=len(matched),unmapped_actions=unmatched,
        matched_percent=100*len(matched)/len(actions) if actions else 100)
    tests=[]
    if (trace/'tests.xml').exists():
        xml=ET.parse(trace/'tests.xml')
        tests=[dict(name=x.attrib['name'],seconds=float(x.attrib.get('time',0)),
                    status=x.attrib.get('status',''),failed=x.find('failure') is not None) for x in xml.iter('testcase')]
    envelope_start=min(x['start'] for x in stages);envelope_end=max(x['end'] for x in stages)
    envelope_gap=envelope_end-envelope_start-union((x['start'],x['end']) for x in stages)
    configure=configure_inventory(trace)
    profile_path=inputs/'component-profiles.json'
    metrics=profile_metrics(json.loads(profile_path.read_text()) if profile_path.exists() else {})
    with (trace/'inventory-profile-metrics.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['source','path','seconds','band']);writer.writeheader();writer.writerows(metrics)
    result=dict(configure=configure,profile_metrics=metrics,scope='All recorded stages, all declared Ninja edges, every logged action, every traced rule and Python child, all CTest cases. Opaque internal work remains explicitly identified.',
        graph_coverage=graph_coverage,stages=stage_coverage,bootstrap_seconds=bootstrap_seconds,
        between_stages_seconds=envelope_gap,wall_envelope_seconds=envelope_end-envelope_start,
        ledger=ledger,operations=summaries,graph=graph_ledger,tests=tests,
        limitations=['Snapshot covers Native build and configure log actions; CTest mutations occur afterward.',
          'Nested/inclusive process seconds are not additive savings or critical-path time.',
          'Outside observed children is parent work, I/O, waits and opaque native descendants, not Python CPU time.',
          '100% ledger accounting is not instruction-level coverage. Native compiler internals and scheduler gaps remain opaque.',
          'Bootstrap duration has one-second shell precision; bootstrap subprocesses are not individually traced.',
          'Unexecuted graph edges have no runtime claim. Runtime diagnostics require cartridge configuration.'])
    (trace/'inventory.json').write_text(json.dumps(result,indent=2)+'\n')
    with (trace/'inventory.csv').open('w',newline='') as f:
        fields=['kind','record','phase','operation','category','seconds','band','outside_observed_children_seconds','status','command']
        writer=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');writer.writeheader()
        for row in ledger:writer.writerow(dict(row,command=shlex.join(row['command'])))
    lines=['# Complete build work inventory','',result['scope'],'',
        '## Coverage','',f"Ninja actions mapped to graph edges: {len(matched)}/{len(actions)} ({graph_coverage['matched_percent']:.2f}%).",
        f"Declared edges: {len(graph)}; trace rule records: {len(rules)}; child records: {len(children)}; CTest cases: {len(tests)}.",
        f'Bootstrap: {bootstrap_seconds:.3f} s; between-stage runner/reporting work: {envelope_gap:.3f} s.','',
        '| Stage | Wall seconds | Observed interval union | Outside observed intervals |','| --- | ---: | ---: | ---: |']
    lines += [f"| {x['name']} | {x['seconds']:.3f} | {x['observed_union_seconds']:.3f} | {x['outside_observed_seconds']:.3f} |" for x in stage_coverage]
    if unmatched:
        lines+=['','Unmapped actions (retained, never silently dropped):','']+[f"- {x['seconds']:.3f} s: {', '.join(x['outputs'])}" for x in unmatched]
    lines+=['','## All observed operation families','',
        'Inclusive rows overlap. Band is based on each invocation, not the sum. Every individual command is in inventory.csv; every declared edge is in inventory.json.','',
        '| Layer / stage | Operation | Kind | Calls | Sum seconds | Median ms | Max ms | Calls >100 ms |',
        '| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |']
    lines += [f"| {x['kind']} / {x['phase']} | {x['operation']} | {x['category']} | {x['count']} | {x['summed_seconds']:.3f} | {1000*x['median_seconds']:.1f} | {1000*x['max_seconds']:.1f} | {sum(v for k,v in x['bands'].items() if k not in ('<=10 ms','10–100 ms'))} |" for x in summaries]
    lines+=['','## Internal component timing metrics','',f'{len(metrics)} durations retained in inventory-profile-metrics.csv, including per-member preparation, receipts and publication. Metrics overlap; CPU seconds are not wall seconds.','', '| Profile | Metric | Seconds |','| --- | --- | ---: |']
    lines += [f"| {x['source']} | {x['path']} | {x['seconds']:.3f} |" for x in sorted(metrics,key=lambda x:-x['seconds']) if x['seconds']>=1 and not any(part.isdigit() for part in x['path'].split('/'))]
    if configure:
        lines+=['','## CMake configure commands','',f"{configure['commands']} commands/scopes recorded; {configure['unmatched_events']} unmatched events. Full ledger: inventory-configure.csv.gz.",'', '| Command | Location | Calls | Outside nested commands, seconds | Max inclusive seconds |','| --- | --- | ---: | ---: | ---: |']
        lines += [f"| {x['name']} | {x['location']} | {x['count']} | {x['outside_nested_commands_seconds']:.3f} | {x['max_seconds']:.3f} |" for x in configure['groups'][:30]]
    lines+=['','## Limits','']+['- '+x for x in result['limitations']]
    (trace/'inventory.md').write_text('\n'.join(lines)+'\n')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('trace',type=Path)
    p.add_argument('--build',type=Path);p.add_argument('--bootstrap-seconds',type=float)
    a=p.parse_args()
    if a.build:snapshot(a.build,a.trace)
    result=generate(a.trace,a.bootstrap_seconds)
    print(json.dumps(result['graph_coverage'],indent=2))
    print(a.trace/'inventory.md')
