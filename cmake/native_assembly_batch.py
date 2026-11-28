"""Render a bounded assembly-data group in one interpreter, validating before publication."""
import argparse
import json
from pathlib import Path
import time
from native_assembly_data import emit


def run(manifest):
    started=time.perf_counter()
    spec=json.loads(Path(manifest).read_text())
    game=Path(spec['game']);root=Path(spec['output_root']).resolve()
    jobs=spec['jobs'];outputs=[Path(job['output']).resolve() for job in jobs]
    if len(outputs)!=len(set(outputs)) or any(not output.is_relative_to(root) for output in outputs):
        raise ValueError('Assembly batch outputs must have unique owners inside output_root')
    # One bad recipe must not publish part of a newly rendered group.
    rendered=[emit(game,job['object']) for job in jobs]
    for output,text in zip(outputs,rendered):
        output.parent.mkdir(parents=True,exist_ok=True)
        if not output.exists() or output.read_text()!=text:
            pending=output.with_suffix(output.suffix+'.pending')
            pending.write_text(text);pending.replace(output)
    print(f'Assembly data: {len(outputs)} verified recipes ({time.perf_counter()-started:.3f}s)')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--manifest',type=Path,required=True)
    run(p.parse_args().manifest)
