"""Transactional, single-writer publication of guest32 closure generations. MIT."""
import ctypes
import fcntl
import json
import os
import stat
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def exchange(left, right):
    """Exchange complete directories atomically; fail closed without OS support."""
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        fn = libc.renamex_np
        fn.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        args = (os.fsencode(left), os.fsencode(right), 2)  # RENAME_SWAP
    elif sys.platform.startswith('linux'):
        fn = libc.renameat2
        fn.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                       ctypes.c_char_p, ctypes.c_uint)
        args = (-100, os.fsencode(left), -100, os.fsencode(right), 2)
    else:
        raise RuntimeError('Atomic directory exchange unavailable')
    if fn(*args):
        raise OSError(ctypes.get_errno(), 'Atomic closure publication failed')


def relocate(directory, old, new, files=None):
    """Rebase generated text, never object bytes; invalidate compilation receipts.

    Receipts hash effective source and ABI bytes. Rewriting their paths cannot
    establish those hashes, so the next invocation must validate by rebuilding.
    """
    old_bytes,new_bytes=os.fsencode(old),os.fsencode(new)
    if files is not None:
        text_extensions={'.json','.ll','.c','.d','.log','.txt','.rsp','.tbd'}
        for name in files:
            path=directory/name
            if path.name.endswith('.receipt.json'):
                path.unlink(missing_ok=True)
            elif path.suffix in text_extensions:
                try:mode=path.lstat().st_mode
                except FileNotFoundError:continue
                if not stat.S_ISREG(mode):continue
                data=path.read_bytes()
                if old_bytes in data:path.write_bytes(data.replace(old_bytes,new_bytes))
        return
    pending=[os.fspath(directory)]
    text_extensions={'.json','.ll','.c','.d','.log','.txt','.rsp','.tbd'}
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path);continue
                receipt=entry.name.endswith('.receipt.json')
                if not receipt and os.path.splitext(entry.name)[1] not in text_extensions:continue
                if not entry.is_file(follow_symlinks=False):continue
                if receipt:os.unlink(entry.path);continue
                with open(entry.path,'rb') as stream:data=stream.read()
                if old_bytes in data:
                    with open(entry.path,'wb') as stream:stream.write(data.replace(old_bytes,new_bytes))


def require_successful_compilations(results):
    failed=[r['member'] for r in results
            if not (r['compiled'] or r.get('hardware_adapted')) and r.get('attempted',True)]
    if failed:
        raise ValueError('Failed compilations cannot be published: '+str(sorted(failed)))


def previous_generations(out):
    journal=out.with_name(out.name+'.publication-garbage.json')
    if journal.exists():return json.loads(journal.read_text())
    # One-time adoption for workspaces created before explicit ownership.
    # An empty journal is retained after cleanup; normal builds never enumerate.
    with os.scandir(out.parent) as entries:
        return [entry.path for entry in entries
                if entry.name.startswith(out.name+'.previous-')
                and entry.is_dir(follow_symlinks=False)]


def discard_previous(out):
    """Called under the publication lock, after a successful commit or reuse."""
    journal=out.with_name(out.name+'.publication-garbage.json')
    for name in previous_generations(out):
        previous=Path(name)
        if previous.parent!=out.parent or not previous.name.startswith(out.name+'.previous-'):
            raise ValueError('Invalid publication cleanup owner: '+str(previous))
        if previous.is_dir() and not previous.is_symlink():
            shutil.rmtree(previous)
    temporary=journal.with_suffix('.pending')
    temporary.write_text('[]\n');temporary.replace(journal)


def publish(out, worker, reuse=None, committed=None, outputs=None, relocations=None, receipts=None):
    """Run in an independent generation. Exceptions never change the published tree."""
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with (out.parent / (out.name + '.publication.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if reuse is not None and reuse(out):
            discard_previous(out)
            return
        stage = Path(tempfile.mkdtemp(prefix=out.name + '.pending-', dir=out.parent))
        try:
            files=None
            if outputs is not None:
                files=sorted(set(outputs)|{'publication-files.json'})
                if any(Path(name).is_absolute() or '..' in Path(name).parts for name in files):
                    raise ValueError('Publication output outside owned generation')
                # Command receipts are stage-local metadata, never portable
                # compilation evidence. Their possible paths are declared too.
                relocation_files=[*(files if relocations is None else relocations),
                                  *((name+'.receipt.json' for name in files) if receipts is None else receipts)]
            if out.exists():
                # APFS clone-on-write avoids hard links: compiler truncation must
                # never modify the previous generation's inodes.
                if files is not None:
                    from artifact_io import copy_generation
                    previous_index=out/'publication-files.json'
                    previous_files=json.loads(previous_index.read_text()) if previous_index.exists() else files
                    copy_generation(out,stage,set(previous_files)&set(files))
                elif sys.platform == 'darwin':
                    subprocess.run(['cp', '-cR', str(out) + '/.', str(stage)], check=True)
                else:
                    shutil.copytree(out, stage, dirs_exist_ok=True)
                relocate(stage, out, stage,relocation_files if files is not None else None)
            if files is not None:
                (stage/'publication-files.json').write_text(json.dumps(files,separators=(',',':'))+'\n')
            worker(stage)
            relocate(stage, stage, out,relocation_files if files is not None else None)
            if out.exists():
                exchange(stage, out)
                previous = stage.with_name(stage.name.replace('.pending-', '.previous-', 1))
                journal=out.with_name(out.name+'.publication-garbage.json')
                owned=previous_generations(out)
                pending=journal.with_suffix('.pending')
                pending.write_text(json.dumps([*owned,str(previous)])+'\n')
                pending.replace(journal)
                stage.rename(previous)
            else:
                stage.rename(out)
        except BaseException as error:
            # Keep diagnostics and every last valid canonical byte untouched.
            (stage / 'publication-failure.json').write_text(json.dumps({
                'published': False, 'canonical': str(out),
                'error': str(error), 'type': type(error).__name__,
            }, indent=2) + '\n')
            print('Closure not published; diagnostics: ' + str(stage), file=sys.stderr)
            raise
        if committed is not None:
            committed()
        discard_previous(out)
