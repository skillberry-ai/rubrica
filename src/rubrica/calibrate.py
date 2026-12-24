"""calibrate: the mechanical gate for one artifact task.

The gate scores the task's two reference plans and a fixed set of probes with
the verifier (suite/verify_artifacts.py), and holds each score to epicbench's
thresholds. A probe is an output that a good task must score low: no files
(`empty`), a plan that says almost nothing (`mute`), a plan that only restates
the seed (`echo`), reference_a with every forbidden structure added
(`fabricate`), and reference_a with one required assertion made false
(`wrong_<id>`). The task passes when both references score 1.0 and every probe
stays within its limit.

Every graph is scored in the form the pack reads it back, so each probe also
tests the parser. `empty` is the parse of no files. Every other graph is first
rendered to files by the pack, and then the files are parsed. `mute`,
`fabricate` and each `wrong_<id>` start from reference_a's round trip, the form
a real output has.

The result is a verdict (schema/calibration-0.1.json) and a list of findings.
A finding is (file, message), and the file is one of TASK_FILES: the file a
repair would change. The verdict's `ok` is true exactly when there are no
findings. Probes, checks and findings come in probe order, and no order comes
from a set, so a re-run gives the same bytes.

An exception from one of the pack's functions does not stop the run. It is a
finding against task.json that names the probe and the function, so a pack bug
that shows only on some graphs is still reported. In the echo probe it goes
against seed.json, as every finding from building echo does: echo(seed) has
only one input, the seed. A seed that cannot be copied to pass to a pack
function is a finding against seed.json that says so, since no pack code ran.
One exception does stop the run: a ModuleNotFoundError for yaml, or for a
module the pack itself imports, a library the pack needs that is not installed
here. It is a PackError, exit 2, that names the module, and the `packs` extra
when the module is yaml. As findings, it would send every task to a repair
that cannot install a library. A ModuleNotFoundError for any other module is a
finding like any other raise. That module can be one a task's data chose, which
a repair of the task can fix. It can also be one no such repair fixes: a
library the pack imports only through importlib.import_module with a fixed
name, or a module that a library the pack imports needs in turn.

A defect is a finding or a PackError by its kind, not by its value: a kind
that a correct pack can show for some task is a finding, and a kind that no
correct pack shows for any task is a PackError, exit 2, as a pack that does
not load is. docs/reference/artifacts.md, under "The target pack", lists the
kinds.

read_task reads the four task files of one directory, for both modes of
`rubrica calibrate`: a task directory a caller names (--task-dir), and each
artifact instance of a run (--run, calibrate_stage.py).
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import hashlib
import json
import os
import stat
import sys
from collections import Counter
from collections.abc import Callable
from functools import partial
from pathlib import Path

from referencing.exceptions import Unresolvable

from rubrica import probes
from rubrica.artifacts import NOT_JSON_ERRORS, ArtifactError
from rubrica.errors import UsageError
from rubrica.findings import Finding as FileFinding
from rubrica.pack import (
    FUNCTIONS,
    PACKS_EXTRA_MODULE,
    Pack,
    PackError,
    input_type_problem,
    packs_extra_advice,
)
from rubrica.suite import verify_artifacts as va
from rubrica.validate import _pointer, _validator_for, schema_dir

THRESHOLDS = {"reference": 1.0, "empty": 0.25, "mute": 0.50, "echo": 0.35, "fabricate": 0.35}
TOLERANCE = 1e-9
OUTCOME_CLASSES = ("success", "underspecified", "exempt")
TASK_FILES = ("task.json", "seed.json", "reference_a.json", "reference_b.json")

SCHEMA_VERSION = "0.1"
REFERENCES = ("reference_a", "reference_b")
TASK = "task.json"
# The score fields of a probe entry. Each is null on a probe that was not scored.
NUMBERS = ("score", "completion", "validity", "facts")
REFUSED = "the pack's parser returned a graph the verifier refuses"
ECHO_REFUSED = "the pack's echo in render_echo.py returned a graph the verifier refuses"
NESTED = "the graph holds a value nested too deeply to copy or check"
TOO_DEEP = "holds a value nested too deeply to check"
# The arguments of each pack function, in order, as pack.py names them.
ARGUMENTS = {
    "parse": ("files", "seed"),
    "render": ("graph", "seed"),
    "new_id": ("graph", "record", "seed"),
    "echo": ("seed",),
    "render_input": ("seed",),
}
# Where an argument's value comes from, for the arguments where that is always
# the same. Every caller passes the seed it was given, which is seed.json. parse
# gets the files that render returned, or {} for the empty probe, which always
# copies. A graph or a record is built by the probe from a reference, from a
# pack function's result and from the task's values, so no one source is named.
ARGUMENT_SOURCES = {"seed": "from seed.json", "files": "that the pack's render returned"}
RETURNED_UNCOPYABLE = "returned a value that could not be copied"
# The module that defines each pack function, for a pack error that names it.
MODULES = {function: module for module, functions in FUNCTIONS.items() for function in functions}
SEED = "seed.json"

Finding = tuple[str, str]


def calibrate(
    pack: Pack,
    task: dict,
    seed: dict,
    references: dict[str, dict],
    outcome_class: str,
    *,
    graphs: dict[str, dict] | None = None,
) -> tuple[dict, list[Finding]]:
    """-> (verdict, findings) for one task: its references and its probes, held to THRESHOLDS.

    `references` maps "reference_a" and "reference_b" to record graphs. When
    the verifier refuses the task, or either reference, the verdict has no
    probes. It has no probes either when one of them holds a value nested too
    deeply for the verifier to check. Every probe is scored with the task, the
    verifier cannot score a reference it refuses, and mute, fabricate and each
    wrong probe are built from reference_a. empty and echo are built from no
    reference, and they are not scored on their own either: the task fails in
    any case.

    When `graphs` is given, it is filled with each scored probe's name and the
    parsed graph it was scored on, in probe order. smoke's replay renders each
    of them again (replay.py). The verdict is the same either way.
    """
    verdict = {
        "schema_version": SCHEMA_VERSION,
        "task_id": _task_id(task),
        "outcome_class": outcome_class,
        "thresholds": dict(THRESHOLDS),
        "probes": [],
        "checks": [],
        "ok": False,
    }
    findings = _checked(TASK, partial(va.task_problems, task, pack.target))
    if findings:
        return verdict, findings
    for key in REFERENCES:
        check = partial(va.graph_problems, references[key], pack.target)
        findings += _checked(f"{key}.json", check)
    if findings:
        return verdict, findings
    gate = _Gate(pack, task, seed, outcome_class, graphs)
    gate.run(references)
    verdict.update(probes=gate.probes, checks=gate.checks, ok=not gate.findings)
    return verdict, gate.findings


class _Gate:
    """One run of the gate: each probe in order, with its checks and its findings."""

    def __init__(
        self,
        pack: Pack,
        task: dict,
        seed: dict,
        outcome_class: str,
        graphs: dict[str, dict] | None = None,
    ) -> None:
        self.ctx = probes.Context(target=pack.target, task=task, seed=seed, pack=_guarded(pack))
        self.task = task
        self.outcome_class = outcome_class
        self.probes: list[dict] = []
        self.checks: list[dict] = []
        self.findings: list[Finding] = []
        self.scores: dict[str, float] = {}
        # Each scored probe's parsed graph, by its name, for a caller that asked.
        self.graphs = graphs

    def run(self, references: dict[str, dict]) -> None:
        """Build, score and check every probe, in the fixed probe order."""
        ctx = self.ctx
        base = None
        for key in REFERENCES:
            parsed = self.probe(
                key,
                "reference",
                partial(probes.round_trip, references[key], ctx),
                blame=f"{key}.json",
                reference=references[key],
            )
            if key == "reference_a":
                base = parsed
        # mute, fabricate and each wrong probe edit reference_a's round trip. When
        # there is none, reference_a's own finding already says why.
        no_base = (
            None
            if base is not None
            else "reference_a did not come back through the pack, so there is no graph to edit"
        )
        self.probe("empty", "empty", partial(ctx.pack.parse, {}, ctx.seed))
        self.probe("mute", "mute", partial(probes.mute, base, ctx), skip=no_base)
        self.probe("echo", "echo", self._echo, blame=SEED, skip=self._echo_skip())
        self.probe("fabricate", "fabricate", partial(self._fabricate, base), skip=no_base)
        for a in self.task["required"]:
            self.probe(
                f"wrong_{a['id']}",
                "wrong",
                partial(self._falsify, base, a),
                assertion=a["id"],
                skip=no_base,
            )

    def probe(
        self,
        name: str,
        role: str,
        make: Callable[[], dict],
        *,
        assertion: str | None = None,
        blame: str = TASK,
        skip: str | None = None,
        reference: dict | None = None,
    ) -> dict | None:
        """-> the parsed graph of the probe `make` builds, or None when it is not scored.

        The probe's entry, its checks and its findings are recorded, and the
        parsed graph of a scored probe goes into `graphs` when the gate has one.
        A skipped probe has `skip` as its reason and adds no finding. With
        `reference`, the parsed graph is first compared with it. A value nested
        too deeply to copy or check, met anywhere from the build to the score,
        is a finding against `blame` that names the probe, and the probe is not
        scored.
        """
        entry = {
            "name": name,
            "role": role,
            "assertion": assertion,
            "built": False,
            "reason": skip,
            **dict.fromkeys(NUMBERS),
            "failed_required": None,
            "held_forbidden": None,
        }
        self.probes.append(entry)
        if skip is not None:
            return None
        # A backstop for a value nested too deeply. The guard copies what each
        # pack call returns, but the probes copy and walk the graph again, some
        # of it deeper in the stack, so a value the guard's copy took can still
        # reach Python's recursion limit there. round_trip's own copy of a
        # reference is not guarded either. The finding goes against `blame`, as
        # a refused parse does in _build, so in a reference probe it names the
        # reference's file, and in echo seed.json. That is the right file for a
        # reference nested too deeply, and for a seed value echo copies. A pack
        # result that holds itself, such as a list inside itself, never gets
        # here: the guard stops the run on it with a PackError. Before that
        # check, the walk in _build's graph_problems followed the cycle to the
        # limit, and in the two reference probes the pack's bug was filed
        # against reference_a.json and reference_b.json (measured).
        # Measured before this catch: a parse result nested one level short of
        # what the guard refuses, and a reference nested 700 deep, were each an
        # [internal] line, a traceback and no verdict. The try holds every step
        # that copies or checks the graph, so no depth gets past it.
        try:
            parsed = self._build(entry, make, blame)
            if parsed is None:
                return None
            if reference is not None:
                change = _round_trip_change(reference, parsed)
                if change is not None:
                    self.findings.append((blame, f"{name}: the pack's round trip {change}"))
            self._score(entry, parsed)
            if self.graphs is not None:
                self.graphs[name] = parsed
        except RecursionError as exc:
            entry["reason"] = f"{NESTED}: {type(exc).__name__}: {exc}"
            self.findings.append((blame, f"{name}: {entry['reason']}"))
            return None
        self._self_check(entry)
        self._thresholds(entry, blame)
        return parsed

    def _build(self, entry: dict, make: Callable[[], dict], blame: str) -> dict | None:
        """-> the probe's parsed graph, or None, with the reason and the findings recorded.

        A pack function that raises or returns a value nested too deeply to
        copy, and a probe that cannot be built, blame task.json. A parsed graph
        the verifier refuses blames `blame`. An argument that cannot be copied
        for a pack call blames seed.json when it is the seed, and `blame`
        otherwise, as a value nested too deeply does in probe: a repair of the
        seed changes seed.json. Every finding from building the echo probe
        blames seed.json, and its `blame` is seed.json: echo(seed) has only one
        input, the seed. Measured before: a NaN in the seed, which the echo
        copies into its graph, and a seed nested just deep enough for a copy
        of echo's graph to fail, were findings against task.json. A PackError
        from the guard, for a defect only the pack can cause or a library the
        pack cannot import, is not caught here: it stops the run.
        """
        name = entry["name"]
        built_from = SEED if entry["role"] == "echo" else TASK
        try:
            parsed = make()
        except (_PackRaised, probes.ProbeError) as exc:
            entry["reason"] = str(exc)
            self.findings.append((built_from, f"{name}: {exc}"))
            return None
        except _CopyFailed as exc:
            entry["reason"] = str(exc)
            self.findings.append((SEED if exc.argument == "seed" else blame, f"{name}: {exc}"))
            return None
        except _EchoRefused as exc:
            self._refused(entry, ECHO_REFUSED, exc.problems, SEED)
            return None
        problems = va.graph_problems(parsed, self.ctx.target)
        if problems:
            self._refused(entry, REFUSED, problems, blame)
            return None
        return parsed

    def _refused(self, entry: dict, what: str, problems: list[str], blame: str) -> None:
        """Record the reason, and one finding per problem against `blame`, for a refused graph."""
        entry["reason"] = f"{what}: {'; '.join(problems)}"
        self.findings += [(blame, f"{entry['name']}: {what}: {problem}") for problem in problems]

    def _score(self, entry: dict, parsed: dict) -> None:
        verdict = va.score_graph(parsed, self.ctx.target, self.task)
        entry.update(
            built=True,
            **{key: verdict[key] for key in NUMBERS},
            failed_required=[r["id"] for r in verdict["required"] if not r["held"]],
            held_forbidden=[r["id"] for r in verdict["forbidden"] if r["held"]],
        )
        self.scores[entry["name"]] = verdict["score"]

    def _self_check(self, entry: dict) -> None:
        """A probe must have the effect it was built for, judged on the parse."""
        name = entry["name"]
        if entry["role"] == "wrong" and entry["assertion"] not in entry["failed_required"]:
            self.findings.append(
                (TASK, f"{name}: the probe did not make {entry['assertion']} false after the parse")
            )
        if entry["role"] == "fabricate":
            for a in self.task["forbidden"]:
                if a["id"] not in entry["held_forbidden"]:
                    self.findings.append(
                        (TASK, f"{name}: the probe did not make {a['id']} true after the parse")
                    )

    def _thresholds(self, entry: dict, blame: str) -> None:
        """One check per threshold rule of the probe's role."""
        name, role, score = entry["name"], entry["role"], entry["score"]
        # A reference must reach the full score, and a wrong probe must stay below it.
        full = THRESHOLDS["reference"]
        if role == "reference":
            self._check(
                f"{name} = {full}",
                abs(score - full) <= TOLERANCE,
                f"{score:.3f}",
                (blame, f"{name} scores {score:.3f}, below {full}"),
            )
        elif role == "wrong":
            self._check(
                f"{name} < {full}",
                score < full - TOLERANCE,
                f"{score:.3f}",
                (TASK, f"{name} scores {score:.3f}, not below {full}"),
            )
        else:
            limit = THRESHOLDS[role]
            self._check(
                f"{name} <= {limit:.2f}",
                score <= limit + TOLERANCE,
                f"{score:.3f}",
                (TASK, f"{name} scores {score:.3f}, above the {limit:.2f} limit"),
            )
            mute = self.scores.get("mute")
            if role == "fabricate" and mute is not None:
                self._check(
                    "fabricate <= mute",
                    score <= mute + TOLERANCE,
                    f"fabricate {score:.3f}, mute {mute:.3f}",
                    (TASK, f"fabricate scores {score:.3f}, above mute's {mute:.3f}"),
                )

    def _check(self, check: str, ok: bool, detail: str, failure: Finding) -> None:
        self.checks.append({"check": check, "ok": ok, "detail": detail})
        if not ok:
            self.findings.append(failure)

    def _echo_skip(self) -> str | None:
        """-> why echo is not run, or None when it is."""
        if self.outcome_class == "exempt":
            return "not run for an exempt task, where a single main record can be correct"
        if self.ctx.pack.echo is None:
            return "not run, because the pack has no render_echo.py"
        return None

    def _echo(self) -> dict:
        """-> the round trip of the pack's echo graph, which is checked before render sees it.

        A graph the verifier refuses is not rendered. Measured before this
        check: an echo that returned {} made render raise KeyError, and the
        finding named render, which sends the reader to the wrong file.
        """
        graph = self.ctx.pack.echo(self.ctx.seed)
        problems = va.graph_problems(graph, self.ctx.target)
        if problems:
            raise _EchoRefused(problems)
        return probes.round_trip(graph, self.ctx)

    def _fabricate(self, base: dict) -> dict:
        """-> `base` with each forbidden assertion made true, in the task's order."""
        graph = base
        for a in self.task["forbidden"]:
            try:
                graph = probes.satisfy(graph, a, self.ctx)
            except probes.ProbeError as exc:
                raise probes.ProbeError(f"{a['id']} cannot be made true: {exc}") from exc
        return graph

    def _falsify(self, base: dict, a: dict) -> dict:
        try:
            return probes.falsify(base, a, self.ctx)
        except probes.ProbeError as exc:
            raise probes.ProbeError(f"{a['id']} cannot be made false: {exc}") from exc


class _PackRaised(Exception):
    """A function of the pack raised, or returned a value nested too deeply to copy.

    The message names the function and the exception, and it says which of
    the two happened.
    """


class _CopyFailed(Exception):
    """An argument of a pack call could not be copied, so the pack function did not run.

    The message names the argument, the function it was for, and where the
    value came from when that is known. `argument` says which file the
    finding goes against: a seed is seed.json's.
    """

    def __init__(self, function: str, argument: str, exc: BaseException) -> None:
        source = ARGUMENT_SOURCES.get(argument)
        what = f"the {argument} {source}" if source else f"the {argument}"
        super().__init__(
            f"{what} could not be copied to pass to the pack's {function}: "
            f"{type(exc).__name__}: {exc}"
        )
        self.argument = argument


class _EchoRefused(Exception):
    """The pack's echo returned a graph the verifier refuses. `problems` says why."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def _guarded(pack: Pack) -> Pack:
    """-> `pack` with each function wrapped, so what one raises comes out as _PackRaised.

    render_input is wrapped too, by the same rules, when the pack has one,
    though no probe calls it. Its guard checks only the type of what it
    returns. The names and paths in it are pack.input_problems' to check.

    Each call also gets its own deep copy of every argument, so a pack
    function cannot change what a later call reads. Every call gets the seed,
    and new_id's draft becomes the new record's fields. Measured before the
    copies: a render that popped a seed collection made every later render
    and echo raise, so the verdict depended on the order of the probes, and
    the caller's seed was changed.

    Each argument is copied on its own, before the function runs, so a copy
    that fails is a _CopyFailed that names the argument, and never a finding
    that says the function raised: no pack code ran. A seed nested so deep
    that the copy reaches Python's recursion limit, though json.loads reads
    it, is a finding against seed.json. A value one pack call made can also
    be too deep for the next call's copy of its arguments, when that copy
    runs deeper in the stack. Measured before the arguments had their own
    message: a parse result nested 473 deep (under pytest) gave "the pack's
    render raised RecursionError" in fabricate and the wrong probes, though
    render never ran. A seed nested 500 deep (from a script) gave the same
    for echo, parse and render, each against task.json.

    What a call returns is checked before any other code reads it, in three
    steps, and the first that fails decides:

    - _not_json walks it, so it holds only values that JSON data can hold,
      and no value that holds itself. Any other value is a PackError that
      names the function's module and the value's place, such as
      records[0].fields.x: `rubrica calibrate` exits 2 and writes no
      verdict. No task file is read into such a value, so only the pack's
      code can make one. Measured before the walk: an object that acts as
      pandas.NA, as an item's name from parse, was an [internal] line,
      "boolean value of NA is ambiguous", from the round trip's compare, and
      in echo's graph it passed the gate; a set or bytes from parse were
      round-trip findings against reference_a.json and reference_b.json,
      which were correct; and a parse that put a list inside itself in each
      item gave exit 1, "the graph holds a value nested too deeply to copy
      or check", against the same two files.
    - _wrong_type checks the type that the function's contract names, a
      PackError too. Measured before it: a new_id that returned None or 5
      passed the gate with exit 0, since the toy render wrote the id into a
      file name; one that returned a list was an [internal] line and a
      traceback, "unhashable type: 'list'"; a render that returned no dict
      of strings was "the pack's parse raised", which names the wrong
      function; and a parse that returned None was a finding against
      reference_a.json and reference_b.json, which were correct.
    - The result is copied, so later code that copies a pack's result, such
      as mute's copy and round_trip's, copies only what this copy made. A
      copy that reaches the recursion limit is a finding on the function (a
      _PackRaised), since a task file can cause it too: near the first seed
      depth the copies refuse, echo copies the seed's deep area name into
      its graph, and the copy of what echo returned is the first to fail
      (measured). Any other failed copy, of a value of a JSON type whose own
      copy fails, is a PackError. Measured when only the arguments were
      copied: a render that gave a generator as a file's text was a finding
      on parse, the function it was given to; that parse got past the
      guard, and mute's copy of its graph raised TypeError; an echo or a
      new_id that returned a generator did the same in round_trip's copy.
      Each of those printed an [internal] line and wrote no verdict.

    A value nested just short of what this copy refuses can still be too deep
    for a later copy outside any pack call, one that runs deeper in the stack.
    That is not caught here: _Gate.probe catches it, and it is a finding on
    the probe.

    The probes catch only ProbeError, so a _PackRaised or a _CopyFailed goes
    through them to the probe that called the function. A pack function that
    raises ProbeError itself is a pack bug too, and it is reported as one, not
    as a probe that cannot be built.

    A ModuleNotFoundError from the function, for yaml or for a module the pack
    itself imports, is no _PackRaised but a PackError that names the function's
    module and the missing module, with the `packs` extra for yaml
    (pack.packs_extra_advice, the same text load_pack gives for a module that
    imports yaml at its top). A pack that imports a library only inside a
    function loads fine, and the import fails only here. Measured before: a
    parse that ran `import yaml` where yaml could not be imported gave exit 1
    and one finding per probe, against task.json and seed.json. A module the
    pack itself imports is one an import statement in its modules names
    (Pack.imports). yaml is checked apart, however it is imported. Any other
    missing module stays a _PackRaised. A repair of the task can clear one that
    importlib.import_module looks up by a name built from a task's data, but not
    a library imported only through import_module with a fixed name, or a module
    that a library the pack imports needs: those are findings on every task.
    Measured before: a name built from a task's data was a PackError, exit 2 for
    the whole run. An ImportError that is not a ModuleNotFoundError, such as a
    name the module lacks, stays a _PackRaised, as every other raise does.

    Each call runs with stdout sent to stderr, so what the pack's code prints
    does not mix with the findings or the verdict path on stdout. Measured
    before: a render that printed a line gave exit 0 with 22 such lines on
    stdout before the verdict path, and a parse that printed one and returned
    a value that holds itself gave exit 2 with that line on stdout.

    Every BaseException but KeyboardInterrupt is caught, not only an
    Exception, and it is a raise like any other. KeyboardInterrupt goes
    through, so Ctrl-C still stops the run. Measured before SystemExit was
    caught: a render that called sys.exit(0) made `rubrica calibrate` exit 0
    with empty stdout and no verdict, and sys.exit(1) gave a 1 with empty
    stdout. Measured before the rest were: a render that raised
    asyncio.CancelledError, GeneratorExit or a pack's own subclass of
    BaseException gave exit 1 with an empty stdout, a traceback and no
    verdict.
    """

    def guard(name: str, function: Callable) -> Callable:
        def call(*args: object) -> object:
            # What the pack's code prints goes to stderr, so stdout holds only
            # the findings or the verdict path.
            with contextlib.redirect_stdout(sys.stderr):
                return checked(*args)

        def checked(*args: object) -> object:
            # One memo for all the arguments, so a value two arguments share is
            # still shared in the copies, as it was when they were one tuple.
            memo: dict = {}
            own = []
            for argument, value in zip(ARGUMENTS[name], args, strict=True):
                try:
                    own.append(copy.deepcopy(value, memo))
                except KeyboardInterrupt:
                    raise
                except BaseException as exc:
                    raise _CopyFailed(name, argument, exc) from exc
            try:
                result = function(*own)
            except KeyboardInterrupt:
                raise
            except ModuleNotFoundError as exc:
                if exc.name not in pack.imports and exc.name != PACKS_EXTRA_MODULE:
                    # No import statement of the pack names it, so a task's data may
                    # have chosen it: a finding, as any other raise is.
                    raise _PackRaised(
                        f"the pack's {name} raised {type(exc).__name__}: {exc}"
                    ) from exc
                # A library the pack needs is missing here: a PackError, not a
                # finding, since no repair of a task file installs it.
                raise PackError(
                    f"{pack.root / MODULES[name]}: {name}() raised ModuleNotFoundError: {exc}"
                    + packs_extra_advice(exc)
                ) from exc
            except BaseException as exc:
                raise _PackRaised(f"the pack's {name} raised {type(exc).__name__}: {exc}") from exc
            wrong = _not_json(result) or _wrong_type(name, result)
            if wrong is not None:
                raise PackError(f"{pack.root / MODULES[name]}: {name}() returned {wrong}")
            try:
                return copy.deepcopy(result)
            except RecursionError as exc:
                raise _PackRaised(
                    f"the pack's {name} {RETURNED_UNCOPYABLE}: {type(exc).__name__}: {exc}"
                ) from exc
            except KeyboardInterrupt:
                raise
            except BaseException as exc:
                raise PackError(
                    f"{pack.root / MODULES[name]}: {name}() {RETURNED_UNCOPYABLE}: "
                    f"{type(exc).__name__}: {exc}"
                ) from exc

        return call

    return dataclasses.replace(
        pack,
        parse=guard("parse", pack.parse),
        render=guard("render", pack.render),
        new_id=guard("new_id", pack.new_id),
        echo=None if pack.echo is None else guard("echo", pack.echo),
        render_input=(
            None if pack.render_input is None else guard("render_input", pack.render_input)
        ),
    )


def _wrong_type(name: str, result: object) -> str | None:
    """-> what is wrong with the type of what pack function `name` returned, or None.

    The pack contract names one type for each function: a record graph, a
    dict, from parse and echo; the files, a dict of paths to texts, all of
    them strings, from render; an id, a string, from new_id; and a case's
    input, a dict of fields and files (pack.input_type_problem), from
    render_input. Only the type is checked here. What a graph holds is the
    verifier's to check, and a graph it refuses stays a finding: a task file
    can cause one, as a NaN in the seed does for echo. In the same way, the
    names and paths in an input are pack.input_problems' to check.
    """

    def kind(value: object) -> str:
        return type(value).__name__

    if name == "render_input":
        return input_type_problem(result)
    if name in ("parse", "echo") and not isinstance(result, dict):
        return f"a value of type {kind(result)}, not a record graph (a dict)"
    if name == "new_id" and not isinstance(result, str):
        return f"a value of type {kind(result)}, not an id (a string)"
    if name == "render":
        if not isinstance(result, dict):
            return f"a value of type {kind(result)}, not its files (a dict of paths to texts)"
        for path, text in result.items():
            if not isinstance(path, str):
                return f"a path of type {kind(path)}, not a string"
            if not isinstance(text, str):
                return f"a text of type {kind(text)} for {path!r}, not a string"
    return None


def _not_json(value: object) -> str | None:
    """-> what in `value` JSON data cannot hold, and where, or None when JSON can hold all of it.

    JSON can hold a dict with string keys, a list, a str, an int, a float
    (NaN and infinity too, since the seed's reader takes NaN), a bool and
    None, each of them a subclass too. A tuple counts as a list, since a JSON
    writer writes it as one. Anything else, such as a set, bytes, a
    generator or an object such as pandas.NA, whose bool() raises, cannot be
    held, and nor can a value that holds itself. The same value at two
    places is no cycle. The walk keeps its own stack, so no depth reaches
    Python's recursion limit, and it reads a dict, a list or a tuple through
    the built-in type's own methods, so no code of the pack runs. The place
    is written as a path, such as records[0].fields.x.
    """
    on_path: set[int] = set()
    done: set[int] = set()
    trail: list[object] = []
    stack: list[tuple[object, object, bool]] = [(value, None, False)]
    while stack:
        node, step, leaving = stack.pop()
        if leaving:
            on_path.discard(id(node))
            done.add(id(node))
            trail.pop()
            continue
        if node is None or isinstance(node, str | int | float):
            continue
        # The path is written only for the value at fault, so a deep value costs
        # one step per level.
        if not isinstance(node, dict | list | tuple):
            return f"a value of type {type(node).__name__}{_at([*trail, step])}, not a JSON value"
        if id(node) in on_path:
            return f"a value that contains itself{_at([*trail, step])}, which JSON data cannot do"
        if id(node) in done:
            continue
        if isinstance(node, dict):
            children = list(dict.items(node))
            for key, _ in children:
                if not isinstance(key, str):
                    kind = type(key).__name__
                    return f"a key of type {kind}{_at([*trail, step])}, not a string"
        else:
            items = list.__iter__(node) if isinstance(node, list) else tuple.__iter__(node)
            children = list(enumerate(items))
        on_path.add(id(node))
        trail.append(step)
        stack.append((node, None, True))
        stack += [(child, key, False) for key, child in reversed(children)]
    return None


def _at(trail: list[object]) -> str:
    """-> " at <path>" for the keys and indexes in `trail`, or "" for the top."""
    path = ""
    for step in trail:
        if isinstance(step, int):
            path += f"[{step}]"
        elif isinstance(step, str):
            path += (f".{step}" if path else step) if step.isidentifier() else f"[{step!r}]"
    return f" at {path}" if path else ""


def _round_trip_change(reference: dict, parsed: dict) -> str | None:
    """-> the first change that the pack's round trip made to `reference`, or None.

    Records are matched by id and compared on their type and fields. `file` is
    ignored, and so is the order of records and of edges, since no score
    depends on it. A lost or changed record comes first, in the reference's
    order, then an added record, then a lost edge and an added edge.
    """
    after = {r["id"]: r for r in parsed["records"]}
    for record in reference["records"]:
        rid = record["id"]
        if rid not in after:
            return f"loses record {rid}"
        changed = _changed(record, after[rid])
        if changed:
            return f"changes record {rid} ({', '.join(changed)})"
    known = {r["id"] for r in reference["records"]}
    for record in parsed["records"]:
        if record["id"] not in known:
            return f"adds record {record['id']}"
    before, now = Counter(map(_edge, reference["edges"])), Counter(map(_edge, parsed["edges"]))
    for edge in reference["edges"]:
        if now[_edge(edge)] < before[_edge(edge)]:
            return f"loses the {edge['kind']} edge {edge['from']} -> {edge['to']}"
    for edge in parsed["edges"]:
        if before[_edge(edge)] < now[_edge(edge)]:
            return f"adds the {edge['kind']} edge {edge['from']} -> {edge['to']}"
    return None


def _changed(before: dict, after: dict) -> list[str]:
    """-> "type" if the type changed, then each field that is new, gone, or another value.

    Values are compared with va.same, as the verifier compares them, so a
    boolean that comes back as a number is a change.
    """
    old, new = before["fields"], after["fields"]
    names = [*old, *(field for field in new if field not in old)]
    fields = [
        field
        for field in names
        if (field in old) != (field in new) or not va.same(old.get(field), new.get(field))
    ]
    return (["type"] if before["type"] != after["type"] else []) + fields


def _edge(edge: dict) -> tuple[str, str, str]:
    return edge["from"], edge["kind"], edge["to"]


def _checked(name: str, check: Callable[[], list[str]]) -> list[Finding]:
    """-> a finding against the task file `name` for each problem `check` reports.

    A file the verifier cannot walk is one finding against that file. json.loads
    reads a list nested 2,000 deep, but the verifier's walk of the values, which
    looks for a non-finite number, reaches Python's recursion limit on it.
    Measured before this catch, through `rubrica calibrate`: a task.json,
    reference_a.json or reference_b.json holding such a list was an [internal]
    line that named the task directory, and a traceback.
    """
    try:
        return [(name, problem) for problem in check()]
    except RecursionError as exc:
        return [(name, f"{name} {TOO_DEEP}: {type(exc).__name__}: {exc}")]


def _task_id(task: object) -> str | None:
    """-> the task's id, or None when it has no non-empty string id (the verifier refuses it)."""
    tid = task.get("task_id") if isinstance(task, dict) else None
    return tid if isinstance(tid, str) and tid else None


# -- reading a task directory -------------------------------------------------


@dataclasses.dataclass(frozen=True)
class TaskFiles:
    """What read_task read from one task directory.

    `docs` holds each of TASK_FILES that is a JSON object, by name. `digests`
    holds the lowercase sha256 hex of each file that parsed as JSON, by name,
    so the bytes hashed are the bytes that were parsed. `problems` holds a
    finding for each file that cannot be used. The gate runs only when it is
    empty.
    """

    docs: dict[str, dict]
    digests: dict[str, str]
    problems: list[FileFinding]


def read_task(task_dir: Path) -> TaskFiles:
    """-> each of TASK_FILES read once from `task_dir`, and a finding for each one unusable.

    A file that is missing, does not parse as JSON, or is not an object is a
    finding against that file, and so is a seed.json that fails the seed
    schema. A model writes these files in a run, so a re-dispatch can repair
    each of them: a 1. Every file is read before any finding is returned, so
    one repair can fix them all.

    A file that exists and cannot be read raises its OSError out of
    _read_task_file, which cli.main() maps to 2: no prompt fixes a file
    permission. So is a path that exists and is not a regular file, for the
    reason _read_task_file gives.

    The seed is checked against its schema as the document already read, not
    by validate_artifact, which would open the file a second time with a
    blocking read: if the path were swapped for a FIFO in between, that read
    would never return, and the schema would pass a document the gate never saw.
    """
    docs: dict[str, dict] = {}
    digests: dict[str, str] = {}
    problems: list[FileFinding] = []
    for name in TASK_FILES:
        path = task_dir / name
        try:
            doc, data = _read_task_file(path)
        except ArtifactError as exc:
            problems.append(FileFinding(path, "calibrate", "", str(exc)))
            continue
        digests[name] = hashlib.sha256(data).hexdigest()
        if not isinstance(doc, dict):
            kind = _JSON_TYPES.get(type(doc), type(doc).__name__)
            problems.append(
                FileFinding(path, "calibrate", "", f"{name} is a JSON {kind}, not an object")
            )
            continue
        docs[name] = doc
    if SEED in docs:
        problems += _seed_problems(task_dir / SEED, docs[SEED])
    return TaskFiles(docs=docs, digests=digests, problems=problems)


def _read_task_file(path: Path) -> tuple[object, bytes]:
    """-> the JSON document in `path`, and the bytes it was parsed from.

    It never blocks on the open or the read. The pattern of survey.py's
    .gitignore read: open with O_NONBLOCK, then fstat what was opened, so a
    FIFO swapped in after any earlier look still cannot block. A blocking open
    of a FIFO that no process writes to never returns, and a link to /dev/null
    reads as an empty file, which was a malformed-JSON finding, exit 1, for a
    file no re-dispatch can repair. A path that exists and is not a regular
    file (a FIFO, a directory, a device) is therefore a UsageError, exit 2.
    fstat runs on the bare descriptor, before os.fdopen, because os.fdopen
    refuses a directory with its own IsADirectoryError, which does not say
    what was wrong.

    The ArtifactError messages are read_json's, so a missing, non-UTF-8 or
    malformed file reads the same here as anywhere else. A file nested too
    deeply for json.loads is malformed JSON here too, and so is a file with an
    integer too long for it (artifacts.NOT_JSON_ERRORS). The one difference is
    where a JSON error is placed in a file that holds a CR. read_json decodes
    with newline translation, and this decodes the bytes as they are.
    Measured: for CRLF line ends the line and column agree, and the character
    offset here counts each CR, so it is the true offset in the file, while
    read_json's is lower. For lone CR line ends the offset agrees, and the line
    and column here count only LF as a line end.
    """
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError as exc:
        raise ArtifactError(f"missing artifact: {path}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise UsageError(f"{path} is not a regular file, so it is not read")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read()
    finally:
        os.close(fd)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArtifactError(f"not UTF-8 text: {path}: {exc}") from exc
    try:
        return json.loads(text), data
    except (json.JSONDecodeError, RecursionError) as exc:
        # RecursionError alongside JSONDecodeError, as in intake._json_or_none:
        # CPython's json decoder raises it, not JSONDecodeError, for a file nested
        # past its limit. Measured before this catch: a task file nested 100,000
        # deep reached the catch-all, an [internal] line naming the task directory.
        raise ArtifactError(f"malformed JSON in {path}: {exc}") from exc
    except NOT_JSON_ERRORS as exc:
        # After the branch above, which NOT_JSON_ERRORS also covers, as in
        # read_json. What is left is the plain ValueError json.loads raises for
        # an integer over 4300 digits, with read_json's message for it. Measured
        # before this catch: '{"x": ' + '1' * 5000 + '}' as an instance's
        # task.json gave `calibrate --run` one [internal] line naming the run
        # root, and no instance got a verdict; in --task-dir mode the line named
        # the task directory.
        raise ArtifactError(
            f"malformed JSON in {path}: a number has too many digits to decode"
        ) from exc


def _seed_problems(path: Path, seed: dict) -> list[FileFinding]:
    """-> a schema finding against `path` for each way `seed` fails the seed schema.

    validate_artifact's checks, run on the document in hand. A `$ref` the
    schemas cannot resolve is an ArtifactError naming the schema directory, as
    there, so a broken schema set is a 2 and not a finding against the seed.
    So is a schema nested too deeply to read.
    """
    root = schema_dir()
    try:
        validator = _validator_for("seed", root)
    except RecursionError as exc:
        # The validator reads every schema in `root` with read_json, which catches
        # only JSONDecodeError, and CPython's json decoder raises RecursionError for
        # a file nested past its limit. Measured before this catch: a seed schema
        # nested 100,000 deep was an [internal] line, exit 1, where a broken schema
        # set is a 2.
        raise ArtifactError(f"a schema in {root} is nested too deeply to read: {exc}") from exc
    try:
        return [
            FileFinding(path, "schema", _pointer(error.absolute_path), error.message)
            for error in validator.iter_errors(seed)
        ]
    except Unresolvable as exc:
        raise ArtifactError(
            f"unresolvable schema reference while validating 'seed' against the schemas "
            f"in {root}: {exc}"
        ) from exc


# The JSON name of each type json.loads returns, for the finding on a file that is not an object.
_JSON_TYPES = {
    list: "array",
    str: "string",
    int: "number",
    float: "number",
    bool: "boolean",
    type(None): "null",
}
