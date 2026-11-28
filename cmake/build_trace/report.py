"""Summarize observed work without claiming overlap is removable time. MIT."""
from collections import defaultdict
import json
from pathlib import Path
import re


def timeline(root, stages, rules, processes):
    """Chrome/Perfetto events in microseconds; input timestamps retain ns."""
    events=[]
    for pid,(label,rows) in enumerate((('Stages',stages),('Native rules',rules),('Python children',processes)),1):
        events.append(dict(ph='M',name='process_name',pid=pid,tid=0,args=dict(name=label)))
        for tid,row in enumerate(rows,1):
            start=row.get('start_ns',int(row['start']*1e9))
            end=row.get('end_ns',int(row['end']*1e9))
            command=row.get('command',[])
            events.append(dict(ph='X',pid=pid,tid=tid,ts=start/1000,dur=max(0,end-start)/1000,
                name=row.get('name') or row.get('group') or (Path(command[0]).name if command else 'unknown'),
                args=dict(command=command,status=row.get('status'),resources=row.get('resources'))))
    (root/'timeline.json').write_text(json.dumps(dict(traceEvents=events,displayTimeUnit='ms'))+'\n')


def union(intervals):
    total, end = 0.0, float('-inf')
    for lo, hi in sorted(intervals):
        total += max(0.0, hi-max(lo, end))
        end = max(end, hi)
    return total


def compiler_key(command, directory):
    """Candidate matches only: header/environment equivalence is not proven."""
    if not command or not re.fullmatch(r'clang(?:\+\+)?(?:-\d+)?|cc|c\+\+|guest32-lower', Path(command[0]).name):
        return None
    if not any(arg in ('-c', '-emit-llvm') or arg.startswith('--describe') for arg in command):
        return None
    result, skip = [], False
    for arg in command:
        if skip:
            skip = False
            continue
        if arg in ('-o', '-MF', '-MT', '-MQ'):
            skip = True
            continue
        result.append(arg)
    return directory, tuple(result)


def report(root, stages):
    root = Path(root)
    records = [json.loads(p.read_text()) for p in (root/'subprocesses').glob('*.json')]
    rules=[json.loads(p.read_text()) for p in (root/'rules').glob('*.json') if p.name!='summary.json']
    tools, candidates, phases = defaultdict(list), defaultdict(list), {}
    by_parent = defaultdict(list)
    for row in records:
        by_parent[row['parent_pid']].append(row)
    for row in records:
        command = row['command']
        tools[Path(command[0]).name if command else '<empty>'].append(row)
        key = compiler_key(command, row['directory'])
        if key:
            candidates[key].append(row)
    for stage in stages:
        rows = [r for r in records if r['phase'] == stage['name']]
        phases[stage['name']] = dict(wall_seconds=stage['end']-stage['start'], status=stage['status'],
            observed_subprocesses=len(rows),
            subprocess_active_wall_seconds=union([(max(stage['start'],r['start']), min(stage['end'],r['end']))
                for r in rows if r['end']>stage['start'] and r['start']<stage['end']]))
    duplicates = [dict(command=list(key[1]), directory=key[0], invocations=len(rows),
        accumulated_seconds=sum(r['end']-r['start'] for r in rows),
        phases=sorted(set(r['phase'] or '<unknown>' for r in rows)))
        for key,rows in candidates.items() if len(rows)>1]
    duplicates.sort(key=lambda row:-row['accumulated_seconds'])
    ranked = sorted([dict(tool=name, invocations=len(rows),
        accumulated_seconds=sum(r['end']-r['start'] for r in rows))
        for name,rows in tools.items()], key=lambda row:-row['accumulated_seconds'])
    parents = []
    for row in records:
        children = by_parent.get(row['pid'], [])
        if children:
            child_wall = union([(max(row['start'],child['start']), min(row['end'],child['end']))
                for child in children if child['end']>row['start'] and child['start']<row['end']])
            parents.append(dict(command=row['command'], phase=row['phase'],
                observed_wall_seconds=row['end']-row['start'],
                direct_children_active_wall_seconds=child_wall,
                outside_observed_children_seconds=max(0.0,row['end']-row['start']-child_wall)))
    parents.sort(key=lambda row:-row['outside_observed_children_seconds'])
    resource_rows=[]
    for source,rows in [('stage',stages),('rule',rules)]:
        for row in rows:
            resources=row.get('resources',{})
            if resources.get('available'):
                resource_rows.append(dict(scope=source,name=row.get('name') or row.get('group'),
                    command=row.get('command'),**resources['values']))
    memory=sorted(resource_rows,key=lambda r:-r.get('peak_rss_bytes',0))
    result = dict(stages=phases, tools=ranked, repeated_command_candidates=duplicates,
        resource_records=resource_rows,memory_hotspots=memory[:100],
        parent_child_attribution=parents,
        limitations=[
            'Nested process intervals overlap: accumulated seconds are not elapsed savings.',
            'Completion times are when Python observes exit, not kernel exit timestamps.',
            'Native rule records cover build-system rules; subprocess records cover Python-launched children.',
            'Native tools spawning further native children are not traced individually.',
            'Outside observed children includes parent work, I/O, waits and unobserved work; it is not Python CPU time.',
            'Explicit isolated Python startup or a replaced child environment can bypass the observer.',
            'Identical command candidates do not prove identical transitive inputs or environments.',
            'Test start/finish observations and rule overlap are not a reconstructed dependency critical path.',
            'Instrumentation adds Python launcher and record I/O overhead; bootstrap precedes this observer.',
            'Resource peaks from nested or parallel commands cannot be summed into a process-tree peak.',
            'Instruction/cycle counters can exclude descendant processes; stage counters are not whole-build totals and summing rule counters does not establish full coverage.',
            'OS resource counters are not allocation-event history; Instruments allocation captures are separate.',
            'Nanosecond timestamp units do not imply nanosecond timing accuracy.',
            'Instrumented timings are not an uninstrumented performance baseline.'])
    timeline(root,stages,rules,records)
    (root/'summary.json').write_text(json.dumps(result, indent=2)+'\n')
    lines = ['Build diagnostic: observed stage wall times']
    lines += [f'{row["wall_seconds"]:9.3f}s  {name}' for name,row in
        sorted(phases.items(),key=lambda item:-item[1]['wall_seconds'])]
    lines += ['', 'Repeated compiler command candidates (overlapping accumulated seconds; not savings)']
    lines += [f'{r["accumulated_seconds"]:9.3f}s  {r["invocations"]} calls  {" ".join(r["command"])[:220]}' for r in duplicates[:20]]
    lines += ['', *result['limitations']]
    (root/'summary.txt').write_text('\n'.join(lines)+'\n')
    return result


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace',type=Path)
    parser.add_argument('--compare',type=Path)
    args=parser.parse_args()
    current=report(args.trace,json.loads((args.trace/'stages.json').read_text()))
    if args.compare:
        before=json.loads((args.compare/'summary.json').read_text())['stages']
        differences={name:dict(before_seconds=before[name]['wall_seconds'],
            after_seconds=row['wall_seconds'],change_seconds=row['wall_seconds']-before[name]['wall_seconds'])
            for name,row in current['stages'].items() if name in before}
        (args.trace/'comparison.json').write_text(json.dumps(dict(stages=differences,
            caveat='Compare matching cache states and profiling settings; one run is not a statistical speedup proof.'),indent=2)+'\n')
    print(args.trace/'summary.txt')
    print(args.trace/'timeline.json')
