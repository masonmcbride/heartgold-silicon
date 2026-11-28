"""Session-local Clang header prefixes shared by both target frontends. MIT.

Prefixes are rebuilt from source in every session. No previous build's AST is
trusted, and client dependency receipts retain the prefix's real source inputs.
"""
from collections import Counter
from dataclasses import dataclass, field
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time

from incremental import InputEpoch, Pending, dependency_paths, prepare, snapshot_tools, verify_tools

TRIVIA = re.compile(r'\A(?:\s+|/\*[\s\S]*?\*/|//[^\n]*(?:\n|\Z)|\#[ \t]*line[^\n]*(?:\n|\Z))*')
INCLUDE = re.compile(r'\#[ \t]*include[ \t]+(?:"([^"\n]+)"|<([^>\n]+)>)')
ENVIRONMENT = ('SDKROOT', 'MACOSX_DEPLOYMENT_TARGET', 'CPATH',
               'C_INCLUDE_PATH', 'CPLUS_INCLUDE_PATH', 'LIBRARY_PATH')


def compiler_workers():
    # Full-corpus probes on Apple Silicon show no native benefit beyond eight
    # workers, while the guest frontend and backend both improve from four.
    return min(8, os.cpu_count() or 1)


def guarded_header(contents):
    # A leading guard alone is insufficient: unguarded declarations after its
    # endif would execute a second time when the source includes the header.
    text = re.sub(r'/\*[\s\S]*?\*/|//[^\n]*', '', contents).strip()
    if re.match(r'\#[ \t]*pragma[ \t]+once\b', text):
        return True
    guard = re.match(r'\#[ \t]*ifndef[ \t]+(\w+)[ \t]*\n\s*'
                     r'\#[ \t]*define[ \t]+(\w+)\b', text)
    if not guard or guard[1] != guard[2]:
        return False
    depth = 0
    for directive in re.finditer(r'^[ \t]*\#[ \t]*(\w+)([^\n]*)', text, re.M):
        kind = directive[1]
        if kind in ('if', 'ifdef', 'ifndef'):
            depth += 1
        elif kind == 'endif':
            depth -= 1
            if depth == 0:
                return not text[directive.end():].strip()
        elif (kind in ('else', 'elif') and depth == 1 or
              kind == 'undef' and directive[2].strip() == guard[1]):
            return False
    return False


def without_forced_includes(flags):
    result, includes, index = [], [], 0
    while index < len(flags):
        value = flags[index]
        if value == '-include':
            includes.append(flags[index+1]); index += 2
        elif value.startswith('-include') and not value.startswith('-include-'):
            includes.append(value[len('-include'):]); index += 1
        else:
            result.append(value); index += 1
    return result, includes


@dataclass
class Prefix:
    flags: tuple
    directory: str
    header: str | None
    language: str
    key: str
    lock: object = field(default_factory=threading.Lock)
    result: object = None


class PrefixSession:
    def __init__(self, root, jobs, *, virtual_files=None, minimum_uses=4, input_epoch=None):
        self.root = Path(root).resolve()
        self.virtual = {str(Path(k).resolve()): str(Path(v).resolve())
                        for k, v in (virtual_files or {}).items()}
        self.environment = {key: os.environ.get(key) for key in ENVIRONMENT}
        self.events, self.tools = [], {}
        self.inputs = InputEpoch() if input_epoch is None else input_epoch
        # Depfiles repeat the same header paths across hundreds of clients.
        # Preserve symlink-aware resolution, once per spelling per session.
        self.resolve = functools.lru_cache(maxsize=None)(
            lambda directory, name: (Path(directory)/name).resolve())
        self.requests, candidates, counts = {}, {}, Counter()
        self.io_lock = threading.Lock()
        for flags, source, directory in jobs:
            flags, source, directory = tuple(map(str, flags)), str(source), str(directory)
            language = 'c++' if Path(source).suffix in ('.cc', '.cpp') else 'c'
            # Explicit language/preamble/module modes need their own contracts.
            if any(v in ('-x', '-imacros', '-include-pch', '-fmodules') for v in flags):
                continue
            _, forced = without_forced_includes(flags)
            header = self.first_header(flags, source, directory)
            choices = []
            for selected in ([header, None] if header else [None]):
                if selected is None and not forced:
                    continue
                data = (flags, directory, selected, language, self.environment)
                key = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
                counts[key] += 1
                candidates.setdefault(key, Prefix(flags, directory, selected, language, key))
                choices.append(key)
            self.requests[(flags, source, directory)] = choices
        self.requests = {job: next((candidates[key] for key in choices
                                    if counts[key] >= minimum_uses), None)
                         for job, choices in self.requests.items()}

    def read(self, path):
        try:
            key = str(self.inputs.resolve(path))
        except FileNotFoundError:
            # A VFS may supply a file absent from the physical source tree.
            key = str(Path(path).resolve())
        effective = self.virtual.get(key, key)
        self.inputs.fingerprint(effective)
        return Path(effective).read_text()

    def first_header(self, flags, source, directory):
        text = self.read(source)
        match = INCLUDE.match(text, TRIVIA.match(text).end())
        if match is None:
            return None
        name = match[1] or match[2]
        directories = [Path(source).parent] if match[1] else []
        quote, ordinary, system = [], [], []
        index = 0
        while index < len(flags):
            value = flags[index]
            if value in ('-I', '-iquote', '-isystem'):
                if value != '-iquote' or match[1]:
                    {'-I': ordinary, '-iquote': quote, '-isystem': system}[value].append(
                        Path(directory)/flags[index+1])
                index += 2
            else:
                if value.startswith('-I') and len(value) > 2:
                    ordinary.append(Path(directory)/value[2:])
                index += 1
        directories += quote + ordinary + system
        for folder in directories:
            path = folder/name
            if str(path) not in self.virtual and not path.is_file():
                continue
            contents = self.read(path)
            if guarded_header(contents):
                return str(path)
            return None
        return None

    def apply(self, flags, source, directory):
        flags = tuple(map(str, flags))
        prefix = self.requests.get((flags, str(source), str(directory)))
        if prefix is None:
            return list(flags), ()
        with prefix.lock:
            if prefix.result is None:
                prefix.result = self.build(prefix)
            return prefix.result

    def build(self, prefix):
        start = time.monotonic_ns()
        work = self.root/prefix.key
        work.mkdir(parents=True, exist_ok=True)
        shim, pending, output, dep = (work/name for name in ('prefix.h', 'pending.pch', 'prefix.pch', 'prefix.d'))
        # This is generated scaffolding, never an input from a prior session.
        shim.write_text('/* Existing command-line and first guarded header prefix. */\n')
        command = list(prefix.flags)
        if prefix.header:
            command += ['-include', prefix.header]
        command += ['-x', prefix.language+'-header', str(shim), '-MD', '-MF', str(dep),
                    '-o', str(pending)]
        # The snapshot is session-local, including compiler and effective VFS
        # contents. Clients never depend on a disposable PCH as a source input.
        with self.io_lock:
            if command[0] not in self.tools:
                self.tools.update(snapshot_tools([command[0]]))
        epoch_start = time.time_ns()
        result = subprocess.run(command, cwd=prefix.directory, capture_output=True, text=True)
        reason, inputs = None, ()
        if result.returncode:
            reason = 'prefix_compilation_failed'
        else:
            paths = [str(self.resolve(prefix.directory, name))
                     for name in dependency_paths(dep.read_text())]
            paths = {self.virtual.get(name, name) for name in paths
                     if not Path(name).is_relative_to(self.root)}
            paths.add(str(Path(__file__).resolve()))
            for index, flag in enumerate(prefix.flags):
                if flag == '-ivfsoverlay':
                    paths.add(str((Path(prefix.directory)/prefix.flags[index+1]).resolve()))
            if any(re.search(r'\b__(?:BASE_FILE|DATE|TIME|TIMESTAMP)__\b', Path(name).read_text())
                   for name in paths if name.endswith(('.h', '.inc'))):
                reason = 'context_dependent_prefix'
            else:
                with self.io_lock:
                    for path, snapshot in snapshot_tools(paths).items():
                        if snapshot[0][-1] > epoch_start:
                            raise ValueError('Header prefix input changed during compilation: '+path)
                        if self.inputs.setdefault(path, snapshot) != snapshot:
                            raise ValueError('Header prefix input changed between workers: '+path)
                pending.replace(output)
                inputs = tuple(sorted(paths))
        (work/'diagnostics.txt').write_text(result.stdout+result.stderr)
        self.events.append(dict(key=prefix.key, header=prefix.header, command=command,
                                start_ns=start, end_ns=time.monotonic_ns(),
                                status=result.returncode, fallback=reason))
        if reason:
            pending.unlink(missing_ok=True)
            return list(prefix.flags), ()
        flags, _ = without_forced_includes(prefix.flags)
        return [*flags, '-include-pch', str(output)], inputs

    def rewrite_dependencies(self, depfile, prefix_inputs, directory):
        """Keep source dependencies, not private generated AST/shim paths."""
        depfile = Path(depfile)
        text = depfile.read_text()
        # Preserve Clang's source path spellings. The receipt owner already
        # performs symlink-aware canonicalization; repeating it here adds work
        # to every header of every TU. Our generated AST/shim arguments always
        # use absolute paths rooted at self.root, so removing them needs no I/O.
        private = str(self.root)+os.sep
        paths = {name for name in dependency_paths(text)
                 if not os.path.join(str(directory), name).startswith(private)}
        paths.update(map(str, prefix_inputs))
        def escape(value):
            return value.replace('\\', '\\\\').replace(' ', '\\ ').replace('#', '\\#').replace('$', '$$')
        paths=sorted(paths)
        depfile.write_text(text.partition(':')[0]+': '+' '.join(map(escape, paths))+'\n')
        return paths

    def prepare(self, command, outputs, *, inputs, depfile, prefix_inputs, **validation):
        # A freshly rebuilt prefix can discover a new dependency (for example
        # an optional header that now exists). Validate that current set on a
        # cache hit, without listing every header twice in cold receipts. The
        # session's verify() guards prefix inputs across the whole transaction.
        first = Path(outputs[0])
        cached = first.with_name(first.name+'.receipt.json').exists()
        current_prefix_inputs = prefix_inputs if cached else ()
        operation = prepare(command, outputs,
                            inputs=[*inputs, *current_prefix_inputs, str(Path(__file__).resolve())],
                            depfile=depfile, **validation)
        if not isinstance(operation, Pending):
            return operation
        directory = Path.cwd()
        def finish(result, seconds):
            if not result.returncode and prefix_inputs:
                self.rewrite_dependencies(depfile, prefix_inputs, directory)
            return operation.finish(result, seconds)
        return Pending(command, finish)

    def run(self, command, outputs, **validation):
        operation = self.prepare(command, outputs, **validation)
        return operation.execute() if isinstance(operation, Pending) else operation

    def verify(self):
        verify_tools(self.tools)
        verify_tools(self.inputs, kind='header prefix input')

    def report(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(dict(
            policy='Fresh, per-session target-specific AST prefixes; no prior build reuse.',
            requested_jobs=len(self.requests), eligible_jobs=sum(p is not None for p in self.requests.values()),
            dependency_path_cache=self.resolve.cache_info()._asdict(),
            prefix_compilations=len(self.events), events=self.events,
            caveat='Prefix intervals overlap and cannot be summed as elapsed time.'), indent=2)+'\n')
