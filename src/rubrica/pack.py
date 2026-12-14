"""Load a target pack: the one directory of target-specific code that calibrate runs.

A pack is `target.json` and three small Python modules. `parse_output.py`
defines parse(files, seed), files to a record graph; `render_output.py` defines
render(graph, seed), a record graph to files, and new_id(graph, record, seed);
and `render_echo.py`, which is optional, defines echo(seed). `files` maps POSIX
relative paths to text, and a parser never touches the disk.

A pack is code, and it is trusted the way this repository's own code is: a human
reviews it before naming it, and load_pack executes it in-process with the
caller's rights. Nothing here sandboxes it. What the loader does keep apart is
one pack from another. Each module is imported under a name unique to its file's
resolved path, and nothing is added to sys.path, so two packs never share a
module and a pack's modules cannot import each other.

Every refusal is a PackError naming the file at fault. It is a UsageError, so
the CLI exits 2: a pack that does not load is not a defect of the task being
calibrated, and re-running the task cannot repair it.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from rubrica.errors import UsageError
from rubrica.suite import verify_artifacts as va

PACK_FILES = ("target.json", "parse_output.py", "render_output.py")
OPTIONAL_FILES = ("render_echo.py",)

# The functions each module must define, keyed by every module PACK_FILES and
# OPTIONAL_FILES name. A module that imports but lacks one is refused at load,
# not when calibrate first calls it, so a misspelt function name is a pack error
# rather than a finding against whichever probe got there first.
FUNCTIONS = {
    "parse_output.py": ("parse",),
    "render_output.py": ("render", "new_id"),
    "render_echo.py": ("echo",),
}


class PackError(UsageError):
    """A target pack that cannot be loaded or used. The message names the file at fault.

    calibrate raises it too, for a result of a kind that no correct pack
    function returns for any task (docs/reference/artifacts.md, under "The
    target pack", lists the kinds).
    """


@dataclass(frozen=True)
class Pack:
    root: Path
    target: dict
    parse: Callable[[dict[str, str], dict], dict]
    render: Callable[[dict, dict], dict[str, str]]
    new_id: Callable[[dict, dict, dict], str]
    echo: Callable[[dict], dict] | None
    single_valued_edges: frozenset[str]


def load_pack(root: Path) -> Pack:
    """-> the pack at `root`, or a PackError naming the file that stopped it."""
    root = Path(root)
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
    target = _read_target(root / "target.json")
    found = {}
    for name, functions in FUNCTIONS.items():
        if name in present:
            module = _import(root / name)
            found.update({fn: _function(module, root / name, fn) for fn in functions})
    return Pack(
        root=root,
        target=target,
        parse=found["parse"],
        render=found["render"],
        new_id=found["new_id"],
        echo=found.get("echo"),
        single_valued_edges=frozenset(target.get("single_valued_edges", [])),
    )


def _read_regular(path: Path) -> bytes:
    """-> the bytes of the pack file `path`, read without ever blocking on the open or the read.

    The approach of cli._read_task_file: open with O_NONBLOCK, then fstat what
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


def _read_target(path: Path) -> dict:
    """-> target.json, held to the verifier's target_problems and to single_valued_edges.

    A target.json nested too deeply is a PackError too, whether json.loads
    cannot read it or the verifier cannot walk it. Measured on Python 3.13
    through `rubrica calibrate`, before either catch: a document nested
    100,000 deep made json.loads raise RecursionError, and a list nested
    2,000 deep in an enum loaded but made target_problems raise it. Each got
    out of load_pack, and the catch-all printed an [internal] line, exit 1,
    where a pack that does not load is a 2.
    """
    data = _read_regular(path)
    try:
        target = json.loads(data.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise PackError(f"{path} cannot be read: {exc}") from exc
    except (ValueError, RecursionError) as exc:
        # RecursionError alongside ValueError, as in intake._json_or_none: CPython's
        # json decoder raises it, not JSONDecodeError, for a document nested past its
        # limit, and it is no ValueError.
        raise PackError(f"{path} is not parseable JSON: {exc}") from exc
    try:
        problems = va.target_problems(target)
    except RecursionError as exc:
        # The verifier walks each enum's values to find a non-finite number, and
        # json.loads reads a list nested deeper than that walk can go.
        raise PackError(f"{path} is nested too deeply to check: {exc}") from exc
    if problems:
        raise PackError(f"{path}: {'; '.join(problems)}")
    # The verifier ignores this key, since a target's keys are open, so nothing
    # downstream would notice a malformed one: a bare string would be iterated as
    # its characters and declare no real edge kind single-valued.
    single = target.get("single_valued_edges", [])
    if not (isinstance(single, list) and all(isinstance(kind, str) for kind in single)):
        raise PackError(f"{path}: single_valued_edges is not a list of edge kinds")
    return target


def _import(path: Path) -> ModuleType:
    """-> the module at `path`, imported under a name no other file's module can take.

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

    The code run is compiled from the bytes _read_regular returned, not
    loaded by spec.loader, which would open the file again with a blocking
    read. So no bytecode cache is read or written either: the module is
    always the file's text as read here. dont_inherit keeps this file's own
    `from __future__` imports out of the pack's code. compile is inside the
    try, so a module nested too deeply for it is refused the same way.
    Measured on Python 3.13: an attribute chain 100,000 long made compile
    raise RecursionError, and `rubrica calibrate` exited 2 naming the module.
    """
    source = _read_regular(path)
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
        raise PackError(f"{path}: importing it raised {type(exc).__name__}: {exc}") from exc
    return module


def _function(module: ModuleType, path: Path, name: str) -> Callable:
    fn = getattr(module, name, None)
    if not callable(fn):
        raise PackError(f"{path} defines no function {name}()")
    return fn
