"""Shared source compiler protocol for native and ARM32 frontend actions. MIT."""
import json
import os
from bisect import bisect_left, bisect_right
from pathlib import Path
import subprocess
import time


def contract(tool):
    tool=Path(tool).resolve();path=tool.with_name('codegen-inputs.json')
    data=json.loads(path.read_text())
    if data.get('version')!=1 or len(data.get('libraries',[]))!=2:
        raise ValueError('Invalid declared source compiler library inputs')
    return data,[tool,path,*map(Path,data['libraries'])]


def run(jobs, workspace, tool, *, workers, directory=None, trace=False):
    """No input/output reuse here: every requested action really compiles."""
    workspace=Path(workspace);workspace.mkdir(parents=True,exist_ok=True)
    request,report=workspace/'frontend-jobs.json',workspace/'frontend-report.json'
    payload=dict(workers=workers,jobs=jobs)
    trace_path=workspace/'frontend-time-trace.json'
    if trace:payload.update(trace=str(trace_path),trace_granularity=1000)
    request.write_text(json.dumps(payload)+'\n');report.unlink(missing_ok=True)
    started=time.perf_counter()
    command=[str(tool),'--frontend',str(request),str(report)]
    resources=workspace/'frontend-resources.txt'
    if os.environ.get('HEARTGOLD_RUN_TRACE'):
        command=['/usr/bin/time','-l','-o',str(resources),*command]
    result=subprocess.run(command,
                          cwd=directory,capture_output=True,text=True)
    elapsed=time.perf_counter()-started
    (workspace/'frontend-batch.log').write_text(result.stdout+result.stderr)
    if result.returncode:
        raise ValueError('Source frontend batch failed:\n'+result.stdout+result.stderr)
    data=json.loads(report.read_text());rows=data['jobs']
    if len(rows)!=len(jobs) or any(r['output']!=j['output'] for r,j in zip(rows,jobs)):
        raise ValueError('Incomplete source frontend batch report')
    return rows,dict(compiler_batch_seconds=elapsed,
        driver_expansions=data['driver_expansions'],jobs=len(jobs),
        resources=str(resources) if os.environ.get('HEARTGOLD_RUN_TRACE') else None,
        trace=str(trace_path) if trace else None)


def split_trace(path, jobs):
    """Keep actual per-TU events; aggregate totals belong to the full trace."""
    data=json.loads(Path(path).read_text());by_thread={};spans={}
    for event in data['traceEvents']:
        if event.get('ph')=='X' and not event.get('name','').startswith('Total '):
            by_thread.setdefault(event.get('tid'),[]).append(event)
        if event.get('name')=='Source frontend':
            spans[event.get('args',{}).get('detail')]=event
    # Compiler events arrive in completion order. Index each thread once,
    # rather than scanning its complete build trace for every source file.
    timelines={}
    for tid,events in by_thread.items():
        events.sort(key=lambda event:event['ts'])
        timelines[tid]=([event['ts'] for event in events],events)
    for job in jobs:
        span=spans.get(job['output']);events=[]
        if span:
            start,end=span['ts'],span['ts']+span['dur']
            timestamps,thread_events=timelines[span['tid']]
            events=[e for e in thread_events[bisect_left(timestamps,start):bisect_right(timestamps,end)]
                    if e['ts']+e.get('dur',0)<=end]
        output=Path(job['trace']);output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(dict(traceEvents=events,source=job['source'],
            scope='Actual events within this TU; events below 1 ms may be omitted.',
            full_trace=str(path)))+'\n')
