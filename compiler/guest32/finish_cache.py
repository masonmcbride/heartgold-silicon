"""Local, filesystem-identity receipt for an unchanged provider generation.

This receipt is deliberately not portable: inode, ctime and nanosecond mtime
must all match. A cache miss retains the full content-validating build. Walk
directories again on every check so additions and removals invalidate too.
"""
import json
import os
from pathlib import Path
import sys
import time


def identity(path):
    try:
        s = os.stat(path)
    except FileNotFoundError:
        return None
    return [s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns]


def tree(root):
    result = {}
    if not root.exists():
        return {str(root): None}
    for directory, dirs, files in os.walk(root, followlinks=True):
        dirs[:] = sorted(d for d in dirs if d not in ('.git', '__pycache__', 'build'))
        for name in sorted(files):
            if name.endswith('.pyc'):
                continue
            path = os.path.join(directory, name)
            result[path] = identity(path)
    return result


class TreeInventory:
    """Discover once; re-enumerate only when directory identities change.

    File identities are always refreshed. Directory ctime/inode/mtime changes
    detect additions, removals, renames and symlink target changes, including
    edits that restore mtime. This cache lasts only for the current transaction.
    """
    def __init__(self, root):
        self.root = str(root)
        self.directories = None
        self.paths = ()

    def snapshot(self):
        if self.directories is not None and all(
                identity(path)==before for path,before in self.directories.items()):
            return {path:identity(path) for path in self.paths}
        directories={};result={};pending=[self.root]
        if not os.path.exists(self.root):
            directories[self.root]=None;result[self.root]=None;pending=[]
        while pending:
            directory=pending.pop()
            # Capture before enumeration so a concurrent addition cannot be
            # hidden by taking a newer directory identity after listing.
            directories[directory]=identity(directory)
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.is_dir():
                        if entry.name not in ('.git','__pycache__','build'):
                            pending.append(entry.path)
                    elif not entry.name.endswith('.pyc'):
                        result[entry.path]=identity(entry.path)
        self.directories=directories;self.paths=tuple(result)
        return result


class FinishCache:
    def __init__(self, args, root):
        self.args, self.root = args, root
        self.path = args.out.with_name(args.out.name + '.finish-receipt.json')
        self.started = time.perf_counter()
        self.before = None
        self.validated = False
        self.input_trees = {}

    def inputs(self):
        a = self.args
        paths = [self.root/'CMakeLists.txt', a.provider_plan, a.lowerer,
                 a.codegen, Path(a.compiler), Path(sys.executable),
                 Path('/usr/bin/otool'), Path('/usr/bin/xcrun')]
        paths += [a.llvm_bin/name for name in ('clang', 'llvm-ar', 'llvm-nm')]
        contract = a.build/'guest32-compiler/codegen-inputs.json'
        paths.append(contract)
        if contract.exists():
            paths.extend(map(Path, json.loads(contract.read_text())['libraries']))
        runtime_inputs=a.build/'guest32-runtime-inputs.txt'
        paths.append(runtime_inputs)
        paths.append(a.build/'guest32-publication-outputs.txt')
        paths.append(a.build/'native-graph/source-records.json')
        if runtime_inputs.exists():
            paths.extend(map(Path,runtime_inputs.read_text().splitlines()))
        registry = a.build/'native-overlays/provider-registry.json'
        paths.append(registry)
        if registry.exists():
            paths.extend(Path(d['artifact']) for d in json.loads(registry.read_text())['definitions']
                         if d['image_owner'] == 'main' and d['abi_representation'] == 'native-arm64')
        result = {str(p): identity(p) for p in paths}
        # Full source/recipe trees are conservative, including new headers and
        # source-selection contracts; stable backend caches are not inputs.
        for directory in (a.game, self.root/'compiler', self.root/'cmake',
                          self.root/'hardware_drivers', a.build/'include',
                          a.build/'generated/files', a.image_root,
                          *(a.build/('guest32-'+n) for n in ('account', 'crc', 'std', 'mi'))):
            inventory=self.input_trees.get(directory)
            if inventory is None:
                inventory=self.input_trees[directory]=TreeInventory(directory)
            result.update(inventory.snapshot())
        return result

    def context(self):
        return dict(arguments={k: str(v) if isinstance(v, Path) else v
                               for k, v in vars(self.args).items()},
                    directory=os.getcwd(), environment={k: os.environ.get(k) for k in (
                        'SDKROOT', 'DEVELOPER_DIR', 'MACOSX_DEPLOYMENT_TARGET',
                        'CPATH', 'C_INCLUDE_PATH', 'CPLUS_INCLUDE_PATH', 'LIBRARY_PATH',
                        'PATH', 'DYLD_LIBRARY_PATH', 'DYLD_FRAMEWORK_PATH')})

    def outputs(self,out):
        owned=out/'publication-files.json'
        if not owned.exists():return tree(out)  # legacy generations / fixtures
        result={str(owned):identity(owned)}
        for name in json.loads(owned.read_text()):
            path=Path(name)
            if path.is_absolute() or '..' in path.parts:
                raise ValueError('Invalid published output owner: '+name)
            result[str(out/path)]=identity(out/path)
        return result

    def reuse(self, out):
        self.validated = False
        self.before = self.inputs()
        try:
            previous = json.loads(self.path.read_text())
        except (OSError, ValueError):
            previous = None
        # User-supplied search paths can add undeclared external headers/libs.
        external = any(os.environ.get(k) for k in (
            'CPATH', 'C_INCLUDE_PATH', 'CPLUS_INCLUDE_PATH', 'LIBRARY_PATH',
            'DYLD_LIBRARY_PATH', 'DYLD_FRAMEWORK_PATH'))
        if (not external and previous and previous.get('version') == 1 and
                previous['context'] == self.context() and
                previous['inputs'] == self.before and
                (out/'complete.stamp').is_file() and previous['outputs'] == self.outputs(out)):
            print(f'Provider finish: unchanged generation verified in {time.perf_counter()-self.started:.3f}s', flush=True)
            return True
        self.path.unlink(missing_ok=True)
        return False

    def record(self):
        # Called under the same publication lock, after the atomic exchange.
        # Production validated the snapshot immediately before publication.
        # Record that same snapshot: a later edit makes the next reuse check
        # miss. Rewalking every input here cannot improve reuse correctness.
        # Standalone callers without a publication validation still check.
        if not self.validated and self.inputs() != self.before:
            # Publication succeeded, but changing inputs cannot earn reuse.
            return
        record = dict(version=1, context=self.context(), inputs=self.before,
                      outputs=self.outputs(self.args.out))
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(record, separators=(',', ':'))+'\n')
        temporary.replace(self.path)

    def validate(self):
        """A persistent reader may accept only an unchanged source tree."""
        if self.before is None or self.inputs()!=self.before:
            raise ValueError('Provider inputs changed during compilation; generation not published')
        self.validated = True
