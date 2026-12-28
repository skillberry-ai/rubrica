"""Load a target pack: the one directory of target-specific code that calibrate runs.

A pack is `target.json` and a few small Python modules. `parse_output.py`
defines parse(files, seed), files to a record graph; `render_output.py` defines
render(graph, seed), a record graph to files, and new_id(graph, record, seed).
Two modules are optional: `render_echo.py` defines echo(seed), and
`render_input.py` defines render_input(seed), a seed to one case's input:
{"fields": {name: text}, "files": {path: text}} (input_problems gives the
rules). `files` maps POSIX relative paths to text, and a parser never
touches the disk. A pack may also hold a `context/` folder of fixed files,
which no pack function reads (CONTEXT_DIR, context_name_problem).

`target.json` is the verifier's target document, with keys the verifier does
not read. An artifact type may have a `role`, `output` or `input`, and it is
`output` when it has none. An output type is what the target writes, and it may
carry `values`: allowed values for grounding only, which change no score. An
input type is what a seed holds: its `records` name each seed collection and
its fields. read_pack_target checks all of this and imports nothing, so a
caller that only needs the target never runs pack code.

A pack is code, and it is trusted the way this repository's own code is: a human
reviews it before naming it, and load_pack executes it in-process with the
caller's rights. Nothing here sandboxes it. What the loader does keep apart is
one pack from another. Each module is imported under a name unique to its file's
resolved path, and nothing is added to sys.path, so two packs never share a
module and a pack's modules cannot import each other.

Every refusal is a PackError naming the file at fault. It is a UsageError, so
the CLI exits 2: a pack that does not load is not a defect of the task being
calibrated, and re-running the task cannot repair it. A module that cannot
import yaml also names the `packs` extra, which installs PyYAML, and so does a
pack function that cannot import it when calibrate calls the function.

load_pack records the sha256 of each file it read (Pack.digests). The bytes it
hashes are the bytes it parsed or ran, so a verdict can record which pack ran.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import json
import math
import os
import re
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from rubrica.errors import UsageError
from rubrica.paths import segment_key
from rubrica.suite import verify_artifacts as va

PACK_FILES = ("target.json", "parse_output.py", "render_output.py")
OPTIONAL_FILES = ("render_echo.py", "render_input.py")

# A pack may also hold a folder of fixed files, for example notes that an agent
# reads. intake copies each file in it and records its sha256 under the name
# `context/<path>` (context_name_problem gives the rule). No pack function reads
# these files, so load_pack neither reads nor hashes them, and a calibration
# verdict does not record them. The limits keep what intake copies small: a
# later stage copies every context file into every case.
CONTEXT_DIR = "context"
CONTEXT_MAX_FILES = 256
CONTEXT_MAX_BYTES = 1_048_576  # per file
# Entries that tools write into a folder by themselves, so intake skips them at
# the top of a pack and at any depth under context/: it does not copy, record
# or hash them, and check-refs does not call them unrecorded. repack skips them
# as intake does. Python writes __pycache__ beside a module it imports, and
# macOS Finder writes .DS_Store into a folder it shows.
SKIPPED_NAMES = ("__pycache__", ".DS_Store")
_CONTEXT_SEGMENT = re.compile(r"[A-Za-z0-9._-]+")
# Segments a context name may not have. `.` and `..` would name another folder,
# and intake skips __pycache__ (SKIPPED_NAMES).
_CONTEXT_RESERVED = (".", "..", "__pycache__")

# What render_input returns for one case: `fields`, which fill the case's
# input.yaml, and `files`, which are written into the case folder at paths
# relative to the agent's workspace root (input_problems gives the rules).
_INPUT_PARTS = ("fields", "files")
# The names the harness reads in a case folder, so no render_input file may
# have one as its first segment, and no context file as its first segment after
# context/ (context_name_problem).
RESERVED_CASE_NAMES = (
    "input.yaml",
    "input.yml",
    "input.json",
    "answers.yaml",
    "annotations.yaml",
)
_RESERVED_KEYS = {segment_key(name): name for name in RESERVED_CASE_NAMES}
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CASE_IGNORED = "when case is ignored, as on macOS"

# The functions each module must define, keyed by every module PACK_FILES and
# OPTIONAL_FILES name. A module that imports but lacks one is refused at load,
# not when calibrate first calls it, so a misspelt function name is a pack error
# rather than a finding against whichever probe got there first.
FUNCTIONS = {
    "parse_output.py": ("parse",),
    "render_output.py": ("render", "new_id"),
    "render_echo.py": ("echo",),
    "render_input.py": ("render_input",),
}

ROLES = ("output", "input")
# The keys that describe a record the target writes. An input type carries none
# of them: its records are in the seed, and no check reads these keys for a seed
# record, so on an input type such a key would check nothing.
OUTPUT_KEYS = ("required_fields", "enums", "vocabulary_fields", "list_fields", "values")
RECORD_KEYS = ("required", "optional")

# The module that the `packs` extra installs, and what a PackError says when a
# pack module cannot import it. PyYAML is an extra and not a dependency, because
# rubrica's own code never imports it (pyproject.toml says why).
PACKS_EXTRA_MODULE = "yaml"
PACKS_EXTRA = "install the packs extra: pip install 'rubrica[packs]'"


class PackError(UsageError):
    """A target pack that cannot be loaded or used. The message names the file at fault.

    calibrate raises it too, for a result of a kind that no correct pack
    function returns for any task, and for a module the pack imports that a
    pack function cannot import as it runs (docs/reference/artifacts.md, under
    "The target pack", lists the kinds).
    """


def packs_extra_advice(exc: BaseException) -> str:
    """-> "; " and PACKS_EXTRA when `exc` is a failed import of yaml, or "" for any other.

    The end of a PackError's message, for a module a pack cannot import. Both
    places that can meet one use it, so they give the same advice: _import, as
    a module runs at load, and calibrate's guard, as a pack function runs.
    """
    if isinstance(exc, ModuleNotFoundError) and exc.name == PACKS_EXTRA_MODULE:
        return f"; {PACKS_EXTRA}"
    return ""


@dataclass(frozen=True)
class Pack:
    root: Path
    target: dict
    parse: Callable[[dict[str, str], dict], dict]
    render: Callable[[dict, dict], dict[str, str]]
    new_id: Callable[[dict, dict, dict], str]
    echo: Callable[[dict], dict] | None
    render_input: Callable[[dict], dict[str, dict[str, str]]] | None
    single_valued_edges: frozenset[str]
    # The sha256 hex of each file load_pack read, by its name: target.json and
    # each module it imported. The bytes hashed are the bytes that were parsed or
    # run, so the pack that ran is the pack these name.
    digests: dict[str, str]
    # Every module an import statement in the pack's modules names, with each of
    # its parent packages (_imported_names). calibrate's guard reads it to tell a
    # library the pack needs from a module a task's data chose.
    imports: frozenset[str] = frozenset()


def read_pack_target(root: Path) -> dict:
    """-> the target.json of the pack at `root`, checked, or a PackError naming the file.

    It checks what load_pack checks before load_pack imports anything: the pack
    has its required files, and its target passes this module's target_problems:
    the verifier's target_problems, the single_valued_edges check and
    target_extension_problems. It imports no module of the pack.
    """
    return _target_and_bytes(Path(root))[0]


def _target_and_bytes(root: Path) -> tuple[dict, bytes]:
    """-> read_pack_target's target, and the bytes of target.json that it was parsed from."""
    _list_pack(root)
    path = root / "target.json"
    data = _read_regular(path)
    return _parse_target(path, data), data


def load_pack(root: Path) -> Pack:
    """-> the pack at `root`, or a PackError naming the file that stopped it."""
    root = Path(root)
    target, data = _target_and_bytes(root)
    digests = {"target.json": _sha256(data)}
    # Listed again, for the optional modules: read_pack_target returns only the
    # target, since that is all a caller that imports nothing needs.
    present = _list_pack(root)
    found = {}
    imports: set[str] = set()
    for name, functions in FUNCTIONS.items():
        if name in present:
            source = _read_regular(root / name)
            module = _import(root / name, source)
            digests[name] = _sha256(source)
            imports |= _imported_names(source)
            found.update({fn: _function(module, root / name, fn) for fn in functions})
    return Pack(
        root=root,
        target=target,
        parse=found["parse"],
        render=found["render"],
        new_id=found["new_id"],
        echo=found.get("echo"),
        render_input=found.get("render_input"),
        single_valued_edges=frozenset(target.get("single_valued_edges", [])),
        digests=digests,
        imports=frozenset(imports),
    )


def _imported_names(source: bytes) -> set[str]:
    """-> every module an import statement in `source` names, and each parent package.

    `source` is a module's bytes, which _import has compiled already, so it
    parses. `import a.b` gives a and a.b. `from a.b import c` gives a, a.b and
    a.b.c, since c may be a submodule. A relative import gives none: a pack's
    modules cannot import each other, nor a module beside them. A name passed to
    importlib.import_module is not a statement's, and is not here: a task's data
    can choose it.
    """
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            dotted = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            dotted = [node.module]
            dotted += [f"{node.module}.{alias.name}" for alias in node.names if alias.name != "*"]
        else:
            continue
        for name in dotted:
            parts = name.split(".")
            names.update(".".join(parts[:i]) for i in range(1, len(parts) + 1))
    return names


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _list_pack(root: Path) -> set[str]:
    """-> the names in the pack directory, or a PackError if it cannot be read or lacks a file."""
    # Listed rather than probed file by file. Measured on Python 3.13 with the
    # directory at mode 000: os.path.isfile() is False for each file in it, so a
    # probe reports an unreadable pack as one missing all three files.
    try:
        present = set(os.listdir(root))
    except OSError as exc:
        raise PackError(f"target pack {root} cannot be read: {exc.strerror or exc}") from exc
    missing = [name for name in PACK_FILES if name not in present]
    if missing:
        raise PackError(f"target pack {root} has no {', '.join(missing)}")
    return present


def _read_regular(path: Path) -> bytes:
    """-> the bytes of the pack file `path`, read without ever blocking on the open or the read.

    The approach of calibrate._read_task_file: open with O_NONBLOCK, then fstat what
    was opened, so a FIFO swapped in after the directory was listed still
    cannot block. A file that is not a regular file (a FIFO, a directory, a
    device) is a PackError, before any of it is read. Measured before this
    check: `rubrica calibrate` waited in the open of a target.json or a module
    that was a FIFO until a writer came, so for good when none did. fstat runs
    on the bare descriptor, before os.fdopen, which refuses a directory with
    its own error.
    """
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise PackError(f"{path} cannot be read: {exc}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PackError(f"{path} is not a regular file, so it is not read")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read()
    except OSError as exc:
        raise PackError(f"{path} cannot be read: {exc}") from exc
    finally:
        os.close(fd)


def read_pack_file(path: Path) -> bytes:
    """-> the bytes of one pack file, read as load_pack reads it, or a PackError naming it.

    For code that reads a pack's files and loads no pack: intake copies a
    pack, and check-refs hashes and reads the run's copy, 00-pack/. Each reads
    through here, so every reader refuses a file that is not a regular file the
    same way, and none of them opens a pack file for a blocking read.
    """
    return _read_regular(Path(path))


def context_name_problem(name: str) -> str | None:
    """-> None when `name` is a valid name for a context file, or what is wrong with it.

    A valid name is `context/` and then one or more segments joined by `/`. A
    segment is made of ASCII letters, digits, `.`, `_` and `-`, and is not `.`,
    `..` or `__pycache__`. So the name is a relative POSIX path that stays
    inside context/, and any system can write it. The first segment after
    context/ is not one of RESERVED_CASE_NAMES, compared with
    paths.segment_key, since each case holds a context file at its name
    without context/. intake refuses a context file whose name breaks the
    rule, and check-refs a manifest that records one.
    """
    prefix = f"{CONTEXT_DIR}/"
    if not name.startswith(prefix):
        return f"it does not start with {prefix}"
    segments = name[len(prefix) :].split("/")
    for segment in segments:
        if not segment:
            return "it has an empty segment"
        if segment in _CONTEXT_RESERVED:
            return (
                f"its segment {segment!r} is not allowed: no segment of a context name "
                "may be '.', '..' or '__pycache__'"
            )
        if not _CONTEXT_SEGMENT.fullmatch(segment):
            return (
                f"its segment {segment!r} holds a character that is not an ASCII letter, "
                "a digit, '.', '_' or '-'"
            )
    reserved = _reserved_name(segments[0])
    return None if reserved is None else f"its segment {segments[0]!r} after {prefix} {reserved}"


def input_type_problem(result: object) -> str | None:
    """-> what is wrong with the type of what render_input returned, or None.

    The contract names one type: a dict with the keys `fields` and `files` and
    no other, each a dict whose keys and values are strings. The problem is
    worded to follow "returned", and it is the first one found. calibrate's
    guard gives it as a PackError, since no correct pack returns such a value
    for any seed. input_problems gives it as its one problem.
    """

    def kind(value: object) -> str:
        return type(value).__name__

    if not isinstance(result, dict):
        return f"a value of type {kind(result)}, not a dict with fields and files"
    for key in result:
        if key not in _INPUT_PARTS:
            return f"the key {key!r}, which is not 'fields' or 'files'"
    for part, key_name in zip(_INPUT_PARTS, ("name", "path"), strict=True):
        if part not in result:
            return f"no {part}"
        entries = result[part]
        if not isinstance(entries, dict):
            return f"{part} of type {kind(entries)}, not a dict of strings"
        for key, text in entries.items():
            if not isinstance(key, str):
                return f"a {key_name} of type {kind(key)} in {part}, not a string"
            if not isinstance(text, str):
                return f"a value of type {kind(text)} for {part}[{key!r}], not a string"
    return None


def input_problems(result: object, context_paths: frozenset[str]) -> list[str]:
    """-> one plain message for each problem with what render_input returned; [] when none.

    `context_paths` are the paths of the pack's context files in a case: each
    manifest name without its leading `context/`. A result of the wrong type
    gets one problem (input_type_problem), and nothing else is checked.
    Otherwise these are the rules:

    - A field name is an ASCII letter or `_`, then ASCII letters, digits and `_`.
    - A file path is POSIX and relative, with no empty, `.` or `..` segment, no
      backslash and no NUL, so it names a file inside the case folder.
    - Its first segment is not one of RESERVED_CASE_NAMES.
    - No two paths collide, among the files or between a file and a context
      file: they are not one path, and neither is a folder of the other.

    Paths are compared segment by segment under paths.segment_key, the
    reserved names too, since macOS takes two names that differ only in case
    as one. A collision names both paths. The problems come in this order:
    field names, file paths, then collisions, each in the result's order. A
    folder that holds more than one context file is named by its first file
    in sorted order, so the messages are the same in every run.

    A file path can be built from a seed's data, so a caller makes each
    problem a finding on the seed, not a pack error.
    """
    wrong = input_type_problem(result)
    if wrong is not None:
        return [f"render_input returned {wrong}"]
    found = [
        f"render_input returned the field name {name!r}, which is not an ASCII letter "
        "or '_' followed by ASCII letters, digits or '_'"
        for name in result["fields"]
        if not _FIELD_NAME.fullmatch(name)
    ]
    paths = []
    for path in result["files"]:
        problem = _file_path_problem(path)
        if problem is None:
            paths.append(path)
        else:
            found.append(f"render_input returned the file path {path!r}: {problem}")
    return found + _collisions(paths, context_paths)


def _file_path_problem(path: str) -> str | None:
    """-> what keeps `path` from naming a file of its own in a case folder, or None."""
    if not path:
        return "it is empty"
    if "\0" in path:
        return "it holds a NUL character"
    if "\\" in path:
        return "it holds a backslash"
    if path.startswith("/"):
        return "it is absolute"
    segments = path.split("/")
    for segment in segments:
        if not segment:
            return "it has an empty segment"
        if segment in (".", ".."):
            return f"it has the segment {segment!r}"
    reserved = _reserved_name(segments[0])
    return None if reserved is None else f"its first segment {segments[0]!r} {reserved}"


def _reserved_name(first: str) -> str | None:
    """-> why `first`, the first segment of a path in a case, is reserved, or None when it is not.

    The reason names the reserved name, and it is worded to follow the
    segment. The names are compared with paths.segment_key, so `Input.yaml`
    is input.yaml.
    """
    reserved = _RESERVED_KEYS.get(segment_key(first))
    if reserved is None:
        return None
    if first == reserved:
        return "is a name the harness reads in each case folder"
    return f"is {reserved!r} {_CASE_IGNORED}, and the harness reads that name in each case folder"


def _collisions(paths: list[str], context_paths: frozenset[str]) -> list[str]:
    """-> one problem for each two paths that one case folder cannot hold.

    `paths` are the file paths that _file_path_problem accepts, in the result's
    order. Each pair is found once: two paths that are one, at the later file,
    and a path inside another, at the deeper one.
    """
    context: dict[tuple[str, ...], str] = {}
    # Each folder that holds a context file, by its key, to its first such file.
    context_folders: dict[tuple[str, ...], str] = {}
    for name in sorted(context_paths):
        key = _path_key(name)
        context.setdefault(key, name)
        for depth in range(1, len(key)):
            context_folders.setdefault(key[:depth], name)
    first_file: dict[tuple[str, ...], str] = {}
    for path in paths:
        first_file.setdefault(_path_key(path), path)
    file_path, context_file = "the file path", "the pack's context file"
    found = []
    for path in paths:
        key = _path_key(path)
        if first_file[key] != path:
            found.append(_collision(path, file_path, first_file[key]))
        if key in context:
            found.append(_collision(path, context_file, context[key]))
        for depth in range(1, len(key)):
            if key[:depth] in first_file:
                found.append(_collision(path, file_path, first_file[key[:depth]]))
            if key[:depth] in context:
                found.append(_collision(path, context_file, context[key[:depth]]))
        if key in context_folders:
            found.append(_collision(path, context_file, context_folders[key]))
    return found


def _path_key(path: str) -> tuple[str, ...]:
    """-> `path` as one segment_key per segment, so two keys are equal when macOS sees one path."""
    return tuple(segment_key(segment) for segment in path.split("/"))


def _collision(path: str, other_kind: str, other: str) -> str:
    """-> the problem of the file `path` and the path `other`, which collide.

    `other_kind` says what `other` is: another file path, or a context file.
    """
    mine, theirs = path.split("/"), other.split("/")
    named = f"{other_kind} {other!r}"
    if len(mine) == len(theirs):
        if path == other:
            return f"render_input returned the file path {path!r}, which is the path of {named} too"
        return (
            f"render_input returned the file path {path!r}, which differs only in case "
            f"from {named}, and a disk that ignores case, as on macOS, makes the two one file"
        )
    if len(mine) < len(theirs):
        relation = f"would have to be a folder to hold {named}"
    else:
        relation = f"would have to be inside {named}, as if that file were a folder"
    exact = mine == theirs[: len(mine)] or theirs == mine[: len(theirs)]
    note = "" if exact else f", {_CASE_IGNORED}"
    return f"render_input returned the file path {path!r}, which {relation}{note}"


def _parse_target(path: Path, data: bytes) -> dict:
    """-> the target in `data`, the bytes of target.json at `path`, held to target_problems.

    target_problems holds it to the verifier, single_valued_edges and the
    pack's own keys.

    A target.json nested too deeply is a PackError too, whether json.loads
    cannot read it or the checks cannot walk it. Measured on Python 3.13
    through `rubrica calibrate`, before either catch: a document nested
    100,000 deep made json.loads raise RecursionError, and a list nested
    2,000 deep in an enum loaded but made the verifier's target_problems raise
    it. Each got out of load_pack, and the catch-all printed an [internal]
    line, exit 1, where a pack that does not load is a 2. The first is caught
    here, around json.loads. The second is the one too_deep problem that
    target_problems gives, since it never raises.
    """
    try:
        target = json.loads(data.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise PackError(f"{path} cannot be read: {exc}") from exc
    except (ValueError, RecursionError) as exc:
        # RecursionError alongside ValueError, as in intake._json_or_none: CPython's
        # json decoder raises it, not JSONDecodeError, for a document nested past its
        # limit, and it is no ValueError.
        raise PackError(f"{path} is not parseable JSON: {exc}") from exc
    problems = target_problems(target)
    if problems:
        raise PackError(f"{path}: {'; '.join(problems)}")
    return target


def too_deep(name: str) -> str:
    """-> the problem for a JSON file that parses but nests too deep for a check to walk."""
    return f"{name} nests deeper than the checks can read"


def target_problems(target: object) -> list[str]:
    """-> the problems read_pack_target finds in a loaded target.json; [] when it has none.

    It makes three checks, in this order, and gives the problems of the first
    check that finds any: the verifier's target_problems, the single_valued_edges
    check and target_extension_problems. The later checks read the target the
    earlier ones accepted. It never raises, so check-refs can hold the run's copy
    of a pack to the same checks that intake made.

    A target that nests deeper than Python's recursion limit gets one problem,
    too_deep("target.json"). json.loads reads a list 3,000 deep, but the
    verifier walks `enums` recursively, so such a target raised RecursionError
    out of check-refs, gate-brief, run-summary and intake. The verifier is not
    changed: it must stay a file that imports nothing of rubrica's, and its own
    main() already turns any exception into an exit 2.
    """
    try:
        return _target_problems(target)
    except RecursionError:
        return [too_deep("target.json")]


def _target_problems(target: object) -> list[str]:
    problems = va.target_problems(target)
    if problems:
        return problems
    # The verifier ignores this key, since a target's keys are open, so nothing
    # downstream would notice a malformed one: a bare string would be iterated as
    # its characters and declare no real edge kind single-valued.
    single = target.get("single_valued_edges", [])
    if not (isinstance(single, list) and all(isinstance(kind, str) for kind in single)):
        return ["single_valued_edges is not a list of edge kinds"]
    return target_extension_problems(target)


def target_extension_problems(target: dict) -> list[str]:
    """-> the problems with the keys the pack adds to a target: role, records and values.

    The verifier does not read these keys, since a target's keys are open, so
    nothing else would notice a malformed one. Each problem names the artifact
    type and the key. A type whose role is unknown gets that one problem, and
    its other keys are not checked, since its role decides which keys it may
    have.

    It reads the target as target_problems accepted it. On a target that
    target_problems refuses it does not raise: it skips what it cannot read.
    """
    if not isinstance(target, dict) or not isinstance(target.get("artifact_types"), dict):
        return []
    types = target["artifact_types"]
    found = []
    declared = {}  # seed collection -> the input type that declares it
    for name, spec in types.items():
        if not isinstance(spec, dict):
            continue
        role = _role(spec)
        if role not in ROLES:
            found.append(f"target artifact type {name!r}: role {role!r} is not 'output' or 'input'")
        elif role == "input":
            found += _input_type_problems(name, spec, declared)
        else:
            found += _output_type_problems(name, spec)
    main_type = target.get("main_type")
    if isinstance(main_type, str) and _role(types.get(main_type)) == "input":
        found.append(
            f"target main_type {main_type!r} is an input type, "
            "and the main type must be an output type"
        )
    return found


def _input_type_problems(name: str, spec: dict, declared: dict[str, str]) -> list[str]:
    where = f"target artifact type {name!r}"
    found = [
        f"{where}: an input type may not have {key}, which only an output type takes"
        for key in OUTPUT_KEYS
        if key in spec
    ]
    records = spec.get("records")
    if not (isinstance(records, dict) and records):
        return [*found, f"{where}: records does not map each seed collection to its fields"]
    for collection, fields in records.items():
        at = f"{where}: records[{collection!r}]"
        if collection in declared:
            found.append(
                f"{at}: input type {declared[collection]!r} declares that collection too, "
                "and a collection belongs to one input type only"
            )
        else:
            declared[collection] = name
        if not isinstance(fields, dict):
            found.append(f"{at} is not an object with required and optional")
            continue
        found += [
            f"{at} has the key {key!r}, which is not 'required' or 'optional'"
            for key in fields
            if key not in RECORD_KEYS
        ]
        if not _strings(fields.get("required")):
            found.append(f"{at}: required is not a list of field names")
        if not _strings(fields.get("optional", [])):
            found.append(f"{at}: optional is not a list of field names")
    return found


def _output_type_problems(name: str, spec: dict) -> list[str]:
    where = f"target artifact type {name!r}"
    found = []
    if "records" in spec:
        found.append(
            f"{where}: an output type may not have records, which only an input type takes"
        )
    values = spec.get("values", {})
    if not isinstance(values, dict):
        return [*found, f"{where}: values does not map each field to its allowed values"]
    enums = spec.get("enums", {})
    for field, allowed in values.items():
        at = f"{where}: values[{field!r}]"
        if isinstance(enums, dict) and field in enums:
            found.append(f"{at}: the field is in enums too, and a field may be in only one of them")
        if not (isinstance(allowed, list) and allowed):
            found.append(f"{at} is not a non-empty list")
            continue
        # Compared with va.same, as the grounding check will compare them: so
        # true and 1 are two values, while 1 and 1.0 are one. NaN is refused, as
        # the verifier refuses it in enums, since it equals nothing.
        seen = []
        for value in allowed:
            if not _is_scalar(value):
                found.append(
                    f"{at} holds {value!r}, which is not a string, number, boolean or null"
                )
            elif isinstance(value, float) and not math.isfinite(value):
                found.append(f"{at} holds {value!r}, a non-finite number, which cannot be compared")
            elif any(va.same(value, other) for other in seen):
                found.append(f"{at} holds {value!r} twice")
            else:
                seen.append(value)
    return found


def _role(spec: object) -> str | None:
    """-> the role of an artifact type: its `role`, or "output" when it has none."""
    return spec.get("role", "output") if isinstance(spec, dict) else None


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _is_scalar(value: object) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def output_types(target: dict) -> frozenset[str]:
    """-> the names of the target's output types: role "output", or no role."""
    return frozenset(
        name for name, spec in target["artifact_types"].items() if _role(spec) == "output"
    )


def input_records(target: dict) -> dict[str, dict]:
    """-> {seed collection: {"required": [...], "optional": [...]}}, over every input type.

    `optional` is [] when the type gives none. The collections come in the
    order of the types, then of each type's records.
    """
    found = {}
    for spec in target["artifact_types"].values():
        if _role(spec) == "input":
            for collection, fields in spec["records"].items():
                found[collection] = {
                    "required": list(fields["required"]),
                    "optional": list(fields.get("optional", [])),
                }
    return found


def allowed_values(target: dict, rtype: str, field: str) -> list:
    """-> the values type `rtype` allows for `field`: its enums, then its values, in that order.

    [] when neither names the field, or when the target has no type `rtype`.
    """
    spec = target["artifact_types"].get(rtype, {})
    return [*spec.get("enums", {}).get(field, []), *spec.get("values", {}).get(field, [])]


def _import(path: Path, source: bytes) -> ModuleType:
    """-> the module at `path`, run from `source`, imported under a name no other module can take.

    `source` is the file's bytes, as load_pack read them with _read_regular.

    The name is registered in sys.modules, as importlib's own recipe for a
    source file does, so tools that look a function's module up by name
    (inspect, dataclasses, pickle) find this file's module and not a namesake's.
    That lookup is what the path's digest protects: two packs both have a
    `render_output.py`, and under one shared name the second would replace the
    first there.

    Every BaseException but KeyboardInterrupt is caught, not only an
    Exception, and is a PackError like any other import failure.
    KeyboardInterrupt goes through, so Ctrl-C still stops the load. Measured
    before SystemExit was caught: a module that called sys.exit(0) as it was
    imported made `rubrica calibrate` exit 0 with no output, and sys.exit(1)
    gave a 1 with empty stdout. Measured before the rest were: a module that
    raised asyncio.CancelledError as it was imported gave exit 1, a
    traceback and an empty stdout.

    The module runs with stdout sent to stderr, as each pack call in
    calibrate does. Measured before: a module that printed a line as it was
    imported put the line on stdout, before the verdict path.

    A module that cannot import yaml is refused with the same PackError, and
    the message adds PACKS_EXTRA (packs_extra_advice), so the reader learns
    what to install. That is a ModuleNotFoundError whose name is "yaml", met
    while the module runs. It is exit 2 and not a finding, since no task file
    is at fault and no re-dispatch installs a library. Any other missing
    module gets no advice: the extra does not hold it. A pack function that
    imports yaml only when it is called loads fine here, and calibrate's
    guard refuses it the same way when the gate calls it.

    The code run is compiled from the bytes _read_regular returned, not
    loaded by spec.loader, which would open the file again with a blocking
    read. So no bytecode cache is read or written either: the module is
    always the file's text as read here. dont_inherit keeps this file's own
    `from __future__` imports out of the pack's code. compile is inside the
    try, so a module nested too deeply for it is refused the same way.
    Measured on Python 3.13: an attribute chain 100,000 long made compile
    raise RecursionError, and `rubrica calibrate` exited 2 naming the module.
    """
    digest = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:12]
    name = f"rubrica_pack_{digest}_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        # What the module prints goes to stderr, so stdout holds only the
        # findings or the verdict path.
        with contextlib.redirect_stdout(sys.stderr):
            # bandit B102 -- running the pack's code in-process is by design; see "The pack's
            # code runs in-process, with the caller's rights" in docs/design/limitations.md.
            exec(compile(source, str(path), "exec", dont_inherit=True), module.__dict__)  # nosec B102
    except KeyboardInterrupt:
        sys.modules.pop(name, None)
        raise
    except BaseException as exc:
        sys.modules.pop(name, None)
        message = f"{path}: importing it raised {type(exc).__name__}: {exc}"
        raise PackError(message + packs_extra_advice(exc)) from exc
    return module


def _function(module: ModuleType, path: Path, name: str) -> Callable:
    fn = getattr(module, name, None)
    if not callable(fn):
        raise PackError(f"{path} defines no function {name}()")
    return fn
