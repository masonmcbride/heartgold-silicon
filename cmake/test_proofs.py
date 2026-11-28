#!/usr/bin/env python3
"""Fail-closed local reuse of a *previous* full CTest result.

This is an incremental evidence check, NOT a fresh test execution. The full
regression remains the authority whenever tracked inputs change, and can be
forced with HEARTGOLD_FULL_TESTS=1. Runtime or external observations not
represented by local inputs are not independently retested on a reuse hit.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ('CMakeLists.txt', 'build.sh', 'cmake', 'compiler', 'docs',
           'hardware_drivers', 'tests')
EXCLUDED_BUILD_DIRS = {'logs', 'Testing', 'bootstrap', '__pycache__'}
EXCLUDED_FILES = {'.ninja_log', '.ninja_deps', '.DS_Store'}
# Presentation/bootstrap counters do not affect compiler or CTest behavior.
EPHEMERAL_ENV = {'HEARTGOLD_BOOTSTRAP_SECONDS', 'SHLVL', 'OLDPWD', '_',
                 'TERM', 'COLUMNS', 'LINES', 'HEARTGOLD_FULL_TESTS'}


def file_hash(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def stat_identity(s):
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]


def file_entries(build, *, identities=True):
    # Preserve directory-entry metadata through hashing instead of discarding
    # it in os.walk and then repeating is_file/is_symlink/stat for each input.
    def walk(root, excluded, production=False):
        directories=[]
        with os.scandir(root) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in excluded and not (
                            production and Path(root)==build and entry.name.startswith('provider-closure170.previous-')):
                        directories.append(entry.path)
                elif entry.name not in EXCLUDED_FILES and entry.is_file(follow_symlinks=False):
                    yield Path(entry.path),stat_identity(entry.stat(follow_symlinks=False)) if identities else None
        for directory in directories:
            yield from walk(directory,excluded,production)
    for name in SOURCES:
        item=ROOT/name
        if item.is_file():yield item,identity(item) if identities else None
        elif item.is_dir():yield from walk(item,{'__pycache__','.git'})
    yield from walk(build,EXCLUDED_BUILD_DIRS,True)


def files(build):
    for path,_ in file_entries(build):yield path


def identity(path):
    return stat_identity(path.stat())


def measure(path, previous=None, *, before=None):
    if before is None:before = identity(path)
    if previous and before == previous['identity']:
        return previous
    sha = file_hash(path)
    if identity(path) != before:
        raise ValueError(f'Input modified during test evidence check: {path}')
    return dict(identity=before, sha256=sha)


def context(build):
    # The repository's pinned upstream trees are separately checked as pristine
    # by the production driver. Their commit hashes still enter this receipt.
    upstream = {}
    for name in ('pokeheartgold', 'libntr'):
        path = ROOT/'upstream'/name
        result = subprocess.run(['git','-C',str(path),'rev-parse','HEAD'],
                                text=True,capture_output=True)
        if result.returncode:
            raise ValueError('Missing exact upstream checkout: '+str(path))
        upstream[name] = result.stdout.strip()
    tests = subprocess.check_output(['ctest','--test-dir',str(build),'--show-only=json-v1'],text=True)
    definitions = json.loads(tests)['tests']
    if not definitions:
        raise ValueError('Refusing empty CTest suite')
    return dict(root=str(ROOT),build=str(build),upstream=upstream,
                tests_hash=hashlib.sha256(json.dumps(definitions,sort_keys=True).encode()).hexdigest(),
                tests=len(definitions),platform=platform.platform(),
                python=sys.version,environment=dict(sorted((k,v) for k,v in os.environ.items()
                                        if k not in EPHEMERAL_ENV)))


def receipt_path(build):
    return build/'logs'/'complete-ctest-proof.json'


def perform(build, check):
    build=build.resolve()
    path=receipt_path(build)
    previous=None
    if check and os.environ.get('HEARTGOLD_FULL_TESTS') == '1':
        print('Full testing explicitly requested')
        return False
    # File digests remain reusable after fresh tests, even when the overall
    # suite context changed. Reusing a digest does not reuse a test result.
    try:
        previous=json.loads(path.read_text())
        if not isinstance(previous,dict) or not isinstance(previous.get('files'),dict):
            raise ValueError('Invalid CTest receipt')
    except (FileNotFoundError,ValueError):
        previous=None
        if check:
            print('No prior complete CTest receipt')
            return False
    if check and previous.get('full_suite_passed') is not True:
        print('No prior successful full CTest execution')
        return False
    metadata=context(build)
    if check and previous.get('context')!=metadata:
        print('CTest inputs/environment changed; rerunning full suite')
        return False
    previous_files=previous.get('files',{}) if previous else {}
    current={}
    snapshot_started=time.perf_counter();profile={}
    native=build/'guest32-compiler/native-object-launcher'
    if not check and native.is_file():
        paths=[str(f) for f,_ in file_entries(build,identities=False)]
        (build/'logs').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build/'logs',prefix='proof-inputs-') as temporary:
            request=Path(temporary)/'request.json';report=Path(temporary)/'report.json'
            request.write_text(json.dumps(dict(files=paths,previous=previous_files,workers=min(8,os.cpu_count() or 1)),separators=(',',':')))
            subprocess.run([str(native),'--fingerprint-files',str(request),str(report)],check=True)
            result=json.loads(report.read_text());current=result.pop('files')
            if set(current)!=set(paths):raise ValueError('Incomplete native proof input inventory')
            profile.update(native=result)
    else:
        for f,before in file_entries(build):
            name=str(f)
            current[name]=measure(f,previous_files.get(name),before=before)
            if check and (name not in previous_files or current[name]['sha256']!=previous_files[name]['sha256']):
                print('Changed CTest input:',name)
                return False
    profile.update(snapshot_seconds=time.perf_counter()-snapshot_started,files=len(current))
    if check and set(current)!=set(previous_files):
        print('CTest input inventory changed; rerunning full suite')
        return False
    serialization_started=time.perf_counter()
    record=dict(context=metadata,files=current,full_suite_passed=True)
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.ctest-proof-',dir=path.parent)
    try:
        with os.fdopen(fd,'w') as stream:
            # dumps uses the native encoder and one buffered write rather than
            # yielding/writing a Python fragment for every field of every file.
            stream.write(json.dumps(record,separators=(',',':'),sort_keys=True))
            stream.write('\n')
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    profile['serialization_seconds']=time.perf_counter()-serialization_started
    (build/'logs/test-proof-profile.json').write_text(json.dumps(profile,indent=2)+'\n')
    if check:
        print(f'{metadata["tests"]} previously passed CTests: input snapshot unchanged; '
              '0 tests executed (reused evidence, not fresh verification)')
    else:
        print(f'Recorded successful full execution of {metadata["tests"]} CTests')
    return True


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--build',required=True,type=Path)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--check',action='store_true')
    g.add_argument('--record',action='store_true')
    args=p.parse_args()
    try:
        success=perform(args.build,args.check)
    except (ValueError,OSError,subprocess.CalledProcessError) as exc:
        print('Full CTest required:',exc,file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(0 if success else 1)
