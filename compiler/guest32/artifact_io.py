"""Publish independent compiler artifacts with APFS clones where available."""
import ctypes
import os
from pathlib import Path
import shutil
import stat
import sys
import threading
import time

_clone=None
if sys.platform=='darwin':
    _libc=ctypes.CDLL(None,use_errno=True)
    _clone=getattr(_libc,'clonefile',None)
    if _clone is not None:
        _clone.argtypes=(ctypes.c_char_p,ctypes.c_char_p,ctypes.c_int)
        _clone.restype=ctypes.c_int
_lock=threading.Lock()
_stats=dict(files=0,clones=0,fallback_copies=0,seconds=0.)


def copy_artifact(source,destination):
    source,destination=Path(source),Path(destination)
    started=time.perf_counter()
    # A successful clone creates a complete new file atomically. Fresh cold
    # outputs need no temporary name, failed unlinks or subsequent rename.
    if _clone is not None and not source.is_symlink() and _clone(os.fsencode(source),os.fsencode(destination),0)==0:
        with _lock:
            _stats['files']+=1;_stats['clones']+=1;_stats['seconds']+=time.perf_counter()-started
        return
    temporary=destination.with_name(destination.name+'.artifact-pending')
    temporary.unlink(missing_ok=True)
    cloned=False
    try:
        if _clone is not None and not source.is_symlink():
            cloned=_clone(os.fsencode(source),os.fsencode(temporary),0)==0
        if not cloned:
            temporary.unlink(missing_ok=True)
            shutil.copyfile(source,temporary)
        os.replace(temporary,destination)
    finally:
        temporary.unlink(missing_ok=True)
    with _lock:
        _stats['files']+=1;_stats['clones']+=cloned;_stats['fallback_copies']+=not cloned
        _stats['seconds']+=time.perf_counter()-started


def statistics():
    with _lock:return dict(_stats,scope='Cumulative copy actions in this process; summed seconds may overlap')


def copy_generation(source_root, destination_root, names):
    """Copy an explicitly owned generation; never enumerate source directories.

    Fresh staging paths need no per-file replacement transaction. A failure
    leaves only unpublished staging bytes. Files remain independent APFS clones
    or portable copies; symlinks retain the previous publisher's semantics.
    """
    from concurrent.futures import ThreadPoolExecutor
    source_root,destination_root=Path(source_root),Path(destination_root)
    names=sorted({Path(name) for name in names})
    if any(name.is_absolute() or '..' in name.parts for name in names):
        raise ValueError('Generation file outside declared root')
    directories={parent for name in names for parent in name.parents if parent!=Path('.')}
    for directory in sorted(directories,key=lambda p:(len(p.parts),str(p))):
        (destination_root/directory).mkdir(exist_ok=True)
    def copy(name):
        source,destination=source_root/name,destination_root/name
        try:mode=source.lstat().st_mode
        except FileNotFoundError:return
        if stat.S_ISLNK(mode):
            destination.symlink_to(os.readlink(source))
        elif stat.S_ISREG(mode):
            if _clone is not None and _clone(os.fsencode(source),os.fsencode(destination),0)==0:
                return
            shutil.copy2(source,destination)
        else:
            raise ValueError('Unsupported generation file: '+str(source))
    if names:
        with ThreadPoolExecutor(max_workers=min(4,len(names))) as pool:
            list(pool.map(copy,names))
