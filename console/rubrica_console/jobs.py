"""Running steps: subprocesses, logs, status, the dispatch cap, and the ledger.

Everything that changes a run goes through a subprocess -- the `rubrica` CLI for
code stages, gates and records, `scripts/dispatch-stage.sh` for prompt stages --
so this module never writes a run artifact itself and every write keeps the
checks its own command already has. What it does write is its own bookkeeping,
under `<lab>/console/<run name>/`, outside the run: job records, logs, findings
files for a repair, and the ledger `pipeline.Ledger` reads.

Rules carried over from `rb-orchestrate`, each enforced here rather than hoped for:

- At most `max_parallel` model dispatches at once, across every run this server
  drives (B3/B6: the shared gateway degrades past three).
- One job at a time per run: a seal starting while a fan-out is still writing
  parts would assemble a document from half of them.
- Exit 1 from a gate is findings: the step fails, its findings are kept verbatim
  in a file, and one repair is offered. Exit 2 is a halt with no repair.
- A finding a human accepted stays accepted: later gates that print the same line
  do not fail on it again, and it still shows in the log, prefixed `[accepted]`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import signal

# bandit B404 -- subprocess is how the console drives a run: every step is either
# the `rubrica` CLI or dispatch-stage.sh, each in a child process it can cancel.
import subprocess  # nosec B404
import sys
import threading
import time
import uuid
from collections.abc import Container, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from rubrica import brief, fixes, rulings, skills
from rubrica.artifacts import write_json
from rubrica.errors import UsageError
from rubrica.paths import RunPaths
from rubrica_console import credentials as credentials_mod
from rubrica_console import dispatch, pipeline
from rubrica_console.credentials import blank, json_type_words

CLEAN, FINDINGS, USAGE = 0, 1, 2
# How many dispatches of one fan-out must all fail, spending nothing, before the
# rest are cancelled. Three is the dispatch cap: one full wave.
_FAIL_FAST_AFTER = 3
# How a member's `error` starts when the console, not the dispatch, failed it.
_CONSOLE_ERROR = "console error: "


def _console_error(exc: BaseException) -> str:
    """The message for a job or member the console, not the stage, failed.

    Built on `_CONSOLE_ERROR` everywhere, because `_dispatch_members` matches that
    prefix to keep the run's one repair attempt: a hand-typed copy could drift from it.
    """
    return f"{_CONSOLE_ERROR}{type(exc).__name__}: {exc}"


def _could_not_save(what: str, exc: BaseException) -> str:
    """The note said when the console could not save `what` (a record)."""
    return f"the console could not save {what}: {type(exc).__name__}: {exc}"


def _with_note(text: str, note: str | None) -> str:
    """`text` with `note` appended in brackets, or `note` alone when `text` is empty."""
    if not note:
        return text
    return f"{text} ({note})" if text else note


# The `skill` line of dispatch-stage.sh's closing summary: the SKILL.md the prompt
# named. Read back so `record-stage --skill` hashes that file rather than one the
# console resolved on its own: the two once disagreed under
# RUBRICA_SKILLS_DIR and the recorded digest described a prompt nobody sent.
_SKILL_LINE = re.compile(r"^skill\s+(/\S.*?)\s*$")

QUEUED, RUNNING, SUCCEEDED, FAILED, HALTED, CANCELLED, INTERRUPTED = (
    "queued",
    "running",
    "succeeded",
    "findings",
    "halted",
    "cancelled",
    "interrupted",
)
_ACTIVE = (QUEUED, RUNNING)

# The directories a fan-out member writes its own slice into, relative to the run
# root: `<dir>/<id>.json`, or `04-instances/<id>/` for instantiate. A repair is
# routed by the slice named here, never by an id found anywhere in the line: every
# finding line starts with the artifact's full path, run folder included, so a lab
# folder called `notes-app` once sent the findings on both 01-claims/notes.json and
# 01-claims/trace.json to `notes`, and `trace` was never repaired.
# 05-calibration/ is not one of them, on purpose. The calibrate code stage writes it,
# never a member, so a finding on a verdict there (malformed, or a stray one) names no
# member. Running calibrate again rewrites an active artifact instance's verdict. It
# never removes a verdict, and it never writes a stray one or a rejected scenario's,
# so a human removes or restores that file. An active artifact scenario with no
# instance folder gets its verdict again once instantiate writes the folder. A failing
# verdict's own findings name the instance file calibrate blamed, under
# 04-instances/<id>/, so they route as usual. One exception, in the instantiate step's
# repair once its recipe calibrates: a verdict still out of date or missing after
# calibrate is one calibrate could not write, because it could not read that instance,
# so its line goes to that instance's member (_unread_instances).
_SLICE_DIR = re.compile(
    r"(?P<dir>00-dispositions|01-claims|01-contradictions|02-scenarios/round-\d+"
    r"|04-instances|05-verdicts)(?:/(?P<slice>[^/#:\s]+))?(?=[/#]|: )"
)
# findings.Finding.__str__: `[waived] ` (optional), then `[<layer>] `, then the path.
_FINDING_HEAD = re.compile(r"^(?:\[waived\] )?\[[^\]\s]*\] ")
# A calibration verdict's path, relative to the run root: 05-calibration/<id>.json.
_VERDICT_PATH = re.compile(r"05-calibration/(?P<id>[^/#:\s]+)\.json(?=#|: )")
# How many finding lines that name no member a stopped repair quotes in its message;
# the rest are counted, and all of them are in repair/<job id>/unrouted.txt.
_UNROUTED_SHOWN = 3


def _named_in(message: str, member: str) -> bool:
    """`member` appears in `message` as a whole id (optionally `<id>.json`), not inside one.

    Ids carry letters, digits, dots, dashes and underscores (paths.is_safe_segment),
    so `orphan` inside `orphan2`, or `notes` inside the claim id `notes-c1`, is not a
    mention. A trailing sentence full stop still is.
    """
    pattern = rf"(?<![\w.\-]){re.escape(member)}(?:\.json)?(?![\w\-]|\.\w)"
    return re.search(pattern, message) is not None


def _finding_owners(line: str, root: Path, members: list[str]) -> list[str]:
    """The members a finding line belongs to, read from the artifact path it names.

    A line whose path is a member's own slice (`01-claims/<id>.json`,
    `04-instances/<id>/seed.json`) belongs to that member alone, whatever ids its
    message mentions: a member must never receive a sibling's material. A line
    whose path is the slice directory itself is how refs reports a *missing* slice
    ("input notes has no claims file on disk"), and there the id lives only in the
    message, so the members it names as whole ids own it. Anything else -- a path
    outside the run, outside the slice directories, or a slice that is no member --
    belongs to nobody, and the caller stops the repair and lists the line rather
    than guessing an owner or dropping it.
    """
    head = _FINDING_HEAD.match(line)
    if head is None:
        return []
    prefix = f"{root}/"
    rest = line[head.end() :]
    if not rest.startswith(prefix):
        return []
    found = _SLICE_DIR.match(rest, len(prefix))
    if found is None:
        return []
    slice_part = found["slice"]
    if slice_part is not None:
        for candidate in (slice_part, slice_part.removesuffix(".json")):
            if candidate in members:
                return [candidate]
        return []
    # The directory itself: the message follows the path (and any pointer).
    _, sep, message = rest[found.end() :].partition(": ")
    if not sep:
        return []
    return [m for m in members if _named_in(message, m)]


def _calibration_verdict_id(line: str, root: Path) -> str | None:
    """The scenario id of the calibration verdict a finding line is on, or None.

    Read from the line's path, as _finding_owners reads a slice: a line on
    `<root>/05-calibration/<id>.json` gives `<id>`, any other line None.
    """
    head = _FINDING_HEAD.match(line)
    if head is None:
        return None
    prefix = f"{root}/"
    rest = line[head.end() :]
    if not rest.startswith(prefix):
        return None
    found = _VERDICT_PATH.match(rest, len(prefix))
    return found["id"] if found else None


class _VerdictLines:
    """A `leave` for _gate: every finding line on the calibration verdict of one of `ids`."""

    def __init__(self, root: Path, ids: frozenset[str]) -> None:
        self._root, self._ids = root, ids

    def __contains__(self, line: object) -> bool:
        return isinstance(line, str) and _calibration_verdict_id(line, self._root) in self._ids


class _AnyOf:
    """A `leave` for _gate: a line any of `parts` holds, asked in order."""

    def __init__(self, *parts: Container[str]) -> None:
        self._parts = parts

    def __contains__(self, line: object) -> bool:
        return any(line in part for part in self._parts)


class _EmitLines:
    """A `leave` for _gate: every finding line on 06-dataset/ or 07-replay.json, or a file in it.

    For a check-refs that emit and smoke follow in the same op: the fix step's,
    once a passed fix's task is challenged and calibrated again. Until emit has
    run, check-refs names the fixed task's case as emitted from an older
    calibration (refs.check_dataset), and until smoke has, the replay as older
    than the dataset (refs.check_replay). Both are what the next commands
    rewrite, and the check-refs after smoke is held to every line.
    """

    def __init__(self, run: RunPaths) -> None:
        self._paths = (str(run.dataset_dir), str(run.replay_report))

    def __contains__(self, line: object) -> bool:
        if not isinstance(line, str):
            return False
        head = _FINDING_HEAD.match(line)
        if head is None:
            return False
        rest = line[head.end() :]
        return any(
            rest.startswith(path) and rest[len(path) : len(path) + 1] in ("/", "#", ":")
            for path in self._paths
        )


def _smoke_paths(run: RunPaths) -> frozenset[str]:
    """The lines smoke prints for the files it writes: each path alone on its line.

    07-report.json for the packages, and 07-replay.json, 07-trials.json and
    07-failures.md for the dataset (cli._smoke, trials.smoke_dataset). On an
    exit 1 they share stdout with the findings, and are none of them.
    """
    paths = (run.report, run.replay_report, run.trials_report, run.failures)
    return frozenset(str(path) for path in paths)


def _with_gate_4_lines(run: RunPaths, command: str, leave: Container[str]) -> Container[str]:
    """`leave`, with the lines gate 4 is held to when `command` is check-refs or smoke.

    Every check-refs and smoke before gate 4 leaves gate 4's lines through
    (pipeline.Gate4Lines): gate 4 shows them, and its Approve refuses while one
    is open. smoke's `leave` also holds the paths it printed (_smoke_paths), so
    a smoke whose only findings are trials with no score is done. Any other
    command's `leave` is as given.
    """
    if command == "check-refs":
        return _AnyOf(leave, pipeline.Gate4Lines(run))
    if command == "smoke":
        return _AnyOf(leave, _smoke_paths(run), pipeline.Gate4Lines(run))
    return leave


def _own_unjudged(run: RunPaths, step: pipeline.Step) -> frozenset[str]:
    """The instantiate step's members with no challenge verdict, as check-refs names them.

    Once 05-verdicts/ exists, check-refs names each instance with no verdict.
    A member this step built has none until challenge, the next step, judges
    it (pipeline.unjudged_lines), so the line does not fail this step, whether
    its check-refs is the plain one or the calibrate op's. Any other step gets
    none.
    """
    if step.stage != "instantiate":
        return frozenset()
    return pipeline.unjudged_lines(run, [*step.members_done, *step.members_todo])


def _unread_instances(run: RunPaths, step: pipeline.Step) -> frozenset[str]:
    """B9a: the instantiate members calibrate could not read, so their verdict lines are theirs.

    Only for the instantiate step, once its recipe has the calibrate op, which
    runs calibrate before check-refs: a verdict out of date or missing after that
    is one calibrate could not write (pipeline.unwritten_calibrations). The line
    goes to that instance's re-dispatch, with the lines on its files. Any other
    step gets none. A stray verdict, for an unknown or a tool scenario's id, is
    never one, so its line still names no member and the repair does not start.
    """
    if step.stage != "instantiate" or not any(op["op"] == "calibrate" for op in step.recipe):
        return frozenset()
    return pipeline.unwritten_calibrations(run) & {*step.members_done, *step.members_todo}


def _skill_from_log(log: Path) -> str | None:
    """The last `skill` summary line in a dispatch log, or None if it has none."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = None
    for line in text.splitlines():
        match = _SKILL_LINE.match(line)
        if match:
            found = match.group(1)
    return found


class ConsoleError(Exception):
    """A request the console refuses: shown to the human, never a crash."""


def _whole_positive(key: str, value: object) -> str:
    """A limit as the digits `rubrica` is given, or a ConsoleError naming it.

    Only an int or a string of digits is a limit. `int()` alone was the check
    before, and it was both too loose and too strict: 2.9 and True passed as 2
    and 1, so decisions.md recorded a number nobody typed, while "abc", NaN or a
    list escaped as a 500 with a traceback instead of a refusal the human reads.
    """
    if isinstance(value, bool):
        number = None
    elif isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        number = int(value.strip())
    else:
        number = None
    if number is None or number < 1:
        raise ConsoleError(f"{key} must be a whole number of at least 1, not {value!r}")
    return str(number)


# Said when a step's checks pass but no dispatch of its stage has a saved model
# and effort (a ledger from before `dispatched`): `used` is left without it.
_UNKNOWN_MODEL = (
    "the model and effort {stage}'s dispatch ran with are unknown, so nothing was "
    "saved for manifest.stages"
)


# The recipe ops of the two follow-up steps: B9's acts on the challenge verdicts
# (`reseed`, `reject`), B9a's on the calibration verdicts (`recalibrate`, `reject`).
_FOLLOWUP_OPS = ("followup", "calibrate-followup")
# The task-defects step's op. It lists no ids: it reads the tasks to remove when
# it runs (pipeline.task_defects_to_remove).
_REMOVE_TASK_DEFECTS = "remove-task-defects"
# The fix step's op, which comes first. It lists no ids either: it reads the tasks
# to fix, and the passed fixes to finish, when it runs (pipeline.task_defects_to_fix,
# pipeline.fixes_unfinished).
_FIX_TASK_DEFECTS = "fix-task-defects"


def _dispatches_nothing(step: pipeline.Step) -> bool:
    """True when every model op of `step` is a fan-out with no member left to send."""
    fanouts = [op for op in step.recipe if op["op"] == "fanout"]
    others = any(op["op"] in ("dispatch", *_FOLLOWUP_OPS) for op in step.recipe)
    return bool(fanouts) and not others and all(not op["ids"] for op in fanouts)


def _followup_ids(step: pipeline.Step, key: str) -> list[str]:
    """The scenario ids a follow-up step's recipe lists under `key`
    (reseed, recalibrate or reject)."""
    return [sid for op in step.recipe if op["op"] in _FOLLOWUP_OPS for sid in op.get(key) or []]


def _held(step: pipeline.Step) -> str:
    """-> the refusal of a Run, a Repair or an Accept of a held step (Step.held)."""
    return f"{step.title} is held: {step.reason}"


def _sends_members(step: pipeline.Step) -> bool:
    """True when `step` will dispatch members: a fan-out with members left, a
    round's score (T-234), a follow-up's re-seed, calibration repair or reject, or
    the removal of a task ruled a task defect. The one test every model-mix check
    uses, so the plain-Run check and the chained-step check cannot drift apart."""
    if any(op["op"] == "fanout" and op["ids"] for op in step.recipe) or _sends_score(step):
        return True
    if _removes_task_defects(step) or _fixes_task_defects(step):
        return True
    return any(_followup_ids(step, key) for key in ("reseed", "recalibrate", "reject"))


def _fixes_task_defects(step: pipeline.Step) -> bool:
    """True when `step` is the fix step with work left: it may dispatch instantiate and challenge.

    Its op lists no ids, and its members are only the tasks to start or check a
    fix for. A passed fix whose task is not challenged again is work too, and
    is no member, so any fix step that is not done counts.
    """
    return not step.done_on_disk and any(op["op"] == _FIX_TASK_DEFECTS for op in step.recipe)


def _removes_task_defects(step: pipeline.Step) -> bool:
    """True when `step` is the task-defects step with a task to remove: it re-dispatches score.

    Its op lists no ids; the step's members are the tasks it removes
    (pipeline.task_defects_to_remove), read when the step was.
    """
    return bool(step.members_todo) and any(op["op"] == _REMOVE_TASK_DEFECTS for op in step.recipe)


def _sends_score(step: pipeline.Step) -> bool:
    """True when `step` is a round's score: a `dispatch` op, not a fan-out (T-234)."""
    return any(op["op"] == "dispatch" and op["stage"] == "score" for op in step.recipe)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _short(digest: str) -> str:
    return digest[:12]


# The way out of a refused resume, said the same way in every refusal.
_FROM_SCRATCH = (
    "To dispatch with something else, run the step from scratch: move its existing "
    "outputs aside (or delete them), then Run it, so every member is dispatched again "
    "with one model, effort and skill."
)


def _keep_earlier(ran: dict | None, whose: str) -> str:
    """The other way on: the values `whose` members used, named when they are known."""
    if ran:
        return (
            f"Otherwise use {ran['model']} at {ran['effort']} effort and the skill file "
            f"{whose} used."
        )
    return f"Otherwise use the model, effort and skill file {whose} used."


def _restart_from_round_one(stage: str, ran: dict | None) -> str:
    """The way out when `stage`'s count holds every round's parts (T-235, T-236).

    `_FROM_SCRATCH` asks to move this step's outputs aside, but a later round's
    propose or score also counts every earlier round's parts, and the followup's
    reject re-scores against every round's score part while writing no outputs of
    its own, so following it brings the same refusal back. Switching means emptying
    every round and starting over.
    """
    return (
        f"{stage} is recorded once for all rounds, so moving only one round's outputs "
        "aside does not help: every round's parts still count. To dispatch with "
        "something else, move every round's propose parts (02-scenarios/round-N/) and "
        "score parts (03-score/round-N.json) aside, then start the loop again from "
        f"scratch at round 1. {_keep_earlier(ran, 'the earlier rounds')}"
    )


# Where each stage the followup re-seeds keeps its members' outputs.
_RESEED_OUTPUTS = {"instantiate": "04-instances/", "challenge": "05-verdicts/"}


def _from_scratch_in(stage: str, step_title: str, ran: dict | None) -> str:
    """The way out when the followup's re-seed is refused for `stage` (T-236).

    The followup writes no outputs of its own, so `_FROM_SCRATCH`'s "run the step
    from scratch" pointed at a step with nothing to move aside: the members that
    count are `stage`'s, written by `stage`'s own step, so that is the step to name.
    """
    return (
        f"The followup step writes no outputs of its own, so running it from scratch "
        f"does not help: the {stage} members on disk were written by the "
        f'"{step_title}" step. To dispatch {stage} with something else, move '
        f"{_RESEED_OUTPUTS[stage]} aside (or delete it), then Run "
        f'"{step_title}" from scratch, so every {stage} member is dispatched again '
        f"with one model, effort and skill. {_keep_earlier(ran, 'the earlier members')}"
    )


class _Stop(Exception):
    """Internal: a recipe op ended the job (findings, halt, or cancel).

    `spent` is False for a repair that stopped before it dispatched anything: the
    step keeps its one repair and its open findings, as if the repair was never asked
    for. Only _split_findings raises one, when a finding line names no member.
    """

    def __init__(self, status: str, message: str, *, spent: bool = True):
        super().__init__(message)
        self.status = status
        self.message = message
        self.spent = spent


def _close_entries(job: Job, status: str) -> bool:
    """Give every entry still queued or running `status`; a finished one keeps its own.

    Entries get their status at the end of the code that added them, so a raise in
    between (`_cli`'s Popen, a chain's `_run_recipe`) or a console restart once left
    them reading "running" forever on a job that had ended. Closing them where the
    job closes covers every raise site at once. Returns whether any entry changed.
    """
    changed = False
    for entry in job.entries:
        if entry.status in _ACTIVE:
            entry.status = status
            changed = True
    return changed


def _close_members(job: Job, status: str) -> bool:
    """`_close_entries` for members: give each one still queued or running `status`.

    Only a started thread gives a member its final status, and `_dispatch_members`
    adds every member before any thread starts, so a raise in between
    (`log.parent.mkdir`, `dispatch.env_for`, `_persist`) once left them "queued" on a
    job that had ended (the page read "0/3 dispatches finished"). Returns whether
    any member changed.
    """
    changed = False
    for member in job.members.values():
        if member.status in _ACTIVE:
            member.status = status
            changed = True
    return changed


def _close_open(job: Job, status: str | None = None) -> bool:
    """Close an ended job's open members and entries; return whether anything changed.

    The one home of the rule three sites once copied by hand, each of which drifted
    once (T-219, T-220, T-227). `status` defaults to the job's own, or HALTED for a
    success, since an open step never recorded its own outcome. Both closers run
    before their results are combined: `a() or b()` would skip the entries whenever
    a member changed.
    """
    if status is None:
        status = HALTED if job.status == SUCCEEDED else job.status
    members = _close_members(job, status)
    entries = _close_entries(job, status)
    return members or entries


@dataclass
class Member:
    id: str
    status: str = QUEUED
    log: str = ""
    cost: float | None = None
    turns: int = 0
    last: str = ""
    exit: int | None = None
    error: str = ""


@dataclass
class Entry:
    label: str
    status: str = RUNNING
    exit: int | None = None
    log: str = ""


@dataclass
class Job:
    id: str
    run: str
    step: str
    title: str
    kind: str
    status: str = QUEUED
    created: float = field(default_factory=time.time)
    started: float | None = None
    ended: float | None = None
    model: str = ""
    effort: str = ""
    repair: bool = False
    chain: bool = False
    message: str = ""
    entries: list[Entry] = field(default_factory=list)
    members: dict[str, Member] = field(default_factory=dict)
    findings_file: str = ""

    @property
    def cost(self) -> float:
        return round(sum(m.cost or 0.0 for m in self.members.values()), 4)

    def as_dict(self) -> dict:
        # Walks `members`, which a fan-out's job thread is adding to: a caller on
        # another thread holds Console._lock (see `Console.view`), or a poll can
        # raise "dictionary changed size during iteration".
        #
        # Never reads the findings file: `findings` is always empty here and only
        # `Console.view` fills it in, after letting go of the lock. `_persist` saves
        # this dict under the lock on every job update, and the finding lines it
        # once wrote into the record were popped back out unread by `from_dict`.
        data = asdict(self)
        data["cost"] = self.cost
        data["members"] = list(data["members"].values())
        data["findings"] = []
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Job:
        data = dict(data)
        _check_job_fields(data)
        # Records saved by older versions still carry the two findings keys.
        for key in ("cost", "findings", "findings_total"):
            data.pop(key, None)
        entries = [_entry(e) for e in data.pop("entries", [])]
        members = {}
        for m in data.pop("members", []):
            member = _member(m)
            members[member.id] = member
        return cls(**data, entries=entries, members=members)


def _add_findings(data: dict) -> dict:
    """Fill in a job view's open findings, read from its findings file.

    The findings themselves, so the page shows them without a log click. Capped:
    a check-refs run can print thousands of lines. Called only from `Console.view`,
    after it lets go of Console._lock: the read touches only the snapshot, and a
    poll should not hold every job thread up on a disk read. Saved job records
    never carry findings; the findings file is their only home.
    """
    if data.get("findings_file"):
        try:
            lines = Path(data["findings_file"]).read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        data["findings"] = lines[:200]
        data["findings_total"] = len(lines)
    return data


_JOB_STATUSES = (QUEUED, RUNNING, SUCCEEDED, FAILED, HALTED, CANCELLED, INTERRUPTED)
_JOB_STRINGS = ("id", "run", "step", "title", "kind")
_JOB_OPTIONAL_STRINGS = ("model", "effort", "message", "findings_file")
_JOB_TIMES = ("started", "ended")
_JOB_FLAGS = ("repair", "chain")
# What `_persist` accepts as a file name. The ids it mints are `uuid4().hex[:12]`,
# so a separator, a dot-only name or any other odd character is never a real one.
_JOB_ID = re.compile(r"[A-Za-z0-9_-]+")


def _is_number(value: object) -> bool:
    # bool is an int to Python, but `true` is never a timestamp.
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        # JSON integers have no size limit; one too big for a float (10**400) is
        # not a timestamp or a cost, and the loader does not catch OverflowError.
        return False


def _check_job_fields(data: dict) -> None:
    """A ValueError naming the first top-level field of the wrong type.

    Checked here, inside the loader's try, rather than where each field is used: a
    list id once raised TypeError (unhashable) where the record was filed, and a
    string `created` or a number `findings_file` loaded fine and then raised in
    `Console.jobs()` or `Job.as_dict()`, so the run page was a 500 and shutdown
    failed before it cancelled anything. A record that loads must file, save and show.
    A field an older record lacks keeps its default.
    """
    for key in _JOB_STRINGS:
        if not isinstance(data.get(key), str):
            raise ValueError(f"its {key} is not a string: {data.get(key)!r}")
    status = data.get("status", QUEUED)
    if not isinstance(status, str) or status not in _JOB_STATUSES:
        raise ValueError(f"its status is not a known status: {status!r}")
    for key in _JOB_OPTIONAL_STRINGS:
        if key in data and not isinstance(data[key], str):
            raise ValueError(f"its {key} is not a string: {data[key]!r}")
    if "created" in data and not _is_number(data["created"]):
        raise ValueError(f"its created is not a number: {data['created']!r}")
    for key in _JOB_TIMES:
        if data.get(key) is not None and not _is_number(data[key]):
            raise ValueError(f"its {key} is not a number: {data[key]!r}")
    for key in _JOB_FLAGS:
        if key in data and not isinstance(data[key], bool):
            raise ValueError(f"its {key} is not true or false: {data[key]!r}")
    for key in ("entries", "members"):
        if key in data and not isinstance(data[key], list):
            raise ValueError(f"its {key} is not a list")
    if any(not isinstance(e, dict) for e in data.get("entries", [])):
        raise ValueError("an entry is not an object")


def _member(data: object) -> Member:
    """One member record, or a ValueError naming what cannot become a Member.

    Checked here rather than where it is used: a string `cost` once loaded fine and
    then raised TypeError in `Job.cost`, inside the startup save, which ended the
    console with a traceback. A member that loads must be one that saves and shows.
    """
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise ValueError("a member is not an object with a string id")
    cost = data.get("cost")
    if cost is not None and not _is_number(cost):
        raise ValueError(f"member {data['id']} has a cost that is not a number: {cost!r}")
    exit_code = data.get("exit")
    if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
        raise ValueError(f"member {data['id']} has an exit that is not an integer: {exit_code!r}")
    # A number `log` once loaded fine and then raised TypeError in `server._log`,
    # so the job's log view was a 500 (T-191).
    status = data.get("status", QUEUED)
    if not isinstance(status, str) or status not in _JOB_STATUSES:
        raise ValueError(f"member {data['id']} has a status that is not known: {status!r}")
    for key in ("log", "last", "error"):
        if key in data and not isinstance(data[key], str):
            raise ValueError(f"member {data['id']} has a {key} that is not a string: {data[key]!r}")
    turns = data.get("turns", 0)
    if isinstance(turns, bool) or not isinstance(turns, int):
        raise ValueError(f"member {data['id']} has turns that are not an integer: {turns!r}")
    return Member(**data)


def _entry(data: dict) -> Entry:
    """One entry record, or a ValueError naming its first wrong-typed field.

    `Entry(**e)` once took any value, so a number `log` loaded and then made
    `server._log` raise (T-191). A non-object entry is refused by `_check_job_fields`.
    """
    if not isinstance(data.get("label"), str):
        raise ValueError(f"an entry has a label that is not a string: {data.get('label')!r}")
    label = data["label"]
    status = data.get("status", RUNNING)
    if not isinstance(status, str) or status not in _JOB_STATUSES:
        raise ValueError(f"entry {label!r} has a status that is not known: {status!r}")
    if "log" in data and not isinstance(data["log"], str):
        raise ValueError(f"entry {label!r} has a log that is not a string: {data['log']!r}")
    exit_code = data.get("exit")
    if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
        raise ValueError(f"entry {label!r} has an exit that is not an integer: {exit_code!r}")
    return Entry(**data)


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _str_map(value: object, ok) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) and ok(v) for k, v in value.items())


def _whole(value: object) -> bool:
    # bool is an int to Python, but `true` is never an attempt count.
    return isinstance(value, int) and not isinstance(value, bool)


def _model_effort(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(value.get(k), str) for k in ("model", "effort")
    )


# The shape each ledger key's default has, which is what every reader assumes.
_LEDGER_SHAPES = {
    "reseeded": _strings,
    "accepted": _strings,
    "accepted_findings": _strings,
    "failed": lambda v: _str_map(v, lambda x: isinstance(x, str)),
    "attempts": lambda v: _str_map(v, _whole),
    "used": lambda v: _str_map(v, _model_effort),
    "skills": lambda v: _str_map(v, lambda x: isinstance(x, str)),
    "dispatched": lambda v: _str_map(v, _model_effort),
    "skill_digests": lambda v: _str_map(v, lambda x: isinstance(x, str)),
}


def _spec_scalar(value: object) -> bool:
    # The form sends limits as strings, a derived spec carries numbers.
    return value is None or isinstance(value, str) or _whole(value)


# The keys of a picker selection, exactly as app.js's pickSelection builds it.
_SELECTION_KEYS = frozenset({"include", "exclude", "dirs"})


def _selection(value: object) -> bool:
    """A picker selection: {include: [path], exclude: [path], dirs: {path: true}}.

    One definition for the save and the load, because the page fills the new-run
    form back in from what was saved: surveyArgs reads `sel.dirs[p]` and
    `sel.include.filter`, so a selection missing `dirs`, or with a string
    `include`, broke the form when a run was started again from it.
    """
    return (
        isinstance(value, dict)
        and set(value) == _SELECTION_KEYS
        and _strings(value["include"])
        and _strings(value["exclude"])
        # The page only ever records a folder as `true`; anything else is not its.
        and _str_map(value["dirs"], lambda v: v is True)
    )


def _spec_text(spec: dict, key: str) -> str:
    """A string field, trimmed; blank is "". Anything else refuses, naming it."""
    value = spec.get(key)
    if blank(value):
        return ""
    if not isinstance(value, str):
        raise ConsoleError(f"{key} is {json_type_words(value)}, not a string")
    return value.strip()


def _spec_paths(spec: dict, key: str) -> list[str]:
    """A list of non-empty strings; blank is []. Anything else refuses, naming it.

    `spec.get(key) or []` walked a string one letter at a time, so `"abc"` became
    `--corpus a --corpus b --corpus c`, and a number item escaped as a 500.
    """
    value = spec.get(key)
    if blank(value):
        return []
    if not isinstance(value, list):
        raise ConsoleError(f"{key} is {json_type_words(value)}, not a list of strings")
    for item in value:
        if not isinstance(item, str) or not item:
            raise ConsoleError(
                f"{key} holds {json_type_words(item)} {item!r}, not a non-empty string"
            )
    return list(value)


# `rubrica survey --objective`'s choices, and catalogue-0.1.json's enum for it.
# Checked here too so a wrong one is a refusal naming the field before anything
# is created, not survey's usage text relayed back as a failed run.
_OBJECTIVES = ("breadth", "depth")


# What a stored spec.json holds and the page reads; a key not listed loads as is.
_SPEC_SHAPES = {
    "mode": lambda v: isinstance(v, str),
    "target_name": lambda v: isinstance(v, str),
    "target_interface": lambda v: isinstance(v, str),
    "objective": lambda v: isinstance(v, str),
    "objective_note": lambda v: isinstance(v, str),
    "scope_note": lambda v: isinstance(v, str),
    "corpus": _strings,
    "exclude": _strings,
    "extra_exclude": _strings,
    "seed_files": _strings,
    "inputs": _strings,
    "max_rounds": _spec_scalar,
    "max_scenarios": _spec_scalar,
    "selection": lambda v: v is None or _selection(v),
}


@dataclass
class Options:
    model: str
    effort: str
    budget: str | None = None
    agents: str | None = None
    # The harness run folders smoke imports as trials, one --runs each.
    runs: tuple[str, ...] = ()


class _RunState:
    """The ledger and job records of one run, persisted under the lab directory."""

    def __init__(self, home: Path):
        self.home = home
        self.jobs_dir = home / "jobs"
        self.logs_dir = home / "logs"
        self.ledger_path = home / "ledger.json"
        for d in (self.jobs_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.data = {
            "reseeded": [],
            "failed": {},
            "accepted": [],
            "accepted_findings": [],
            "attempts": {},
            "used": {},
            # stage -> the SKILL.md path its last dispatch's summary named.
            "skills": {},
            # stage -> the model and effort its last dispatch ran with. A repair's
            # re-check records from this, never from its own request, which may name
            # a model no member ran with.
            "dispatched": {},
            # stage -> the sha256 of the SKILL.md its last dispatch prompted from. With
            # `dispatched`, what a later dispatch of the same fan-out must match (T-228).
            "skill_digests": {},
        }
        # A missing or corrupt ledger reads as empty, as it always has. A key whose
        # value is the wrong shape falls back to its default on its own: a hand-edited
        # `"reseeded": 5` once made `ledger()` raise, so every page of the run was a
        # 500, and `"failed": "x"` silently marked a step named "x" failed.
        loaded = pipeline._quietly(self.ledger_path)
        if isinstance(loaded, dict):
            for key, value in loaded.items():
                if key not in self.data:
                    continue
                if _LEDGER_SHAPES[key](value):
                    self.data[key] = value
                else:
                    print(
                        f"console: ignored {key} in ledger {self.ledger_path}: "
                        f"not the expected shape: {value!r}",
                        file=sys.stderr,
                    )

    def save(self) -> None:
        # Callers hold Console._lock, so one writer at a time.
        write_json(self.ledger_path, self.data)

    def ledger(self) -> pipeline.Ledger:
        return pipeline.Ledger(
            reseeded=set(self.data["reseeded"]),
            failed=set(self.data["failed"]),
            accepted=set(self.data["accepted"]),
        )


class Console:
    def __init__(
        self,
        runs_dir: Path,
        lab: Path,
        *,
        dispatch_script: Path | None = None,
        max_parallel: int = 3,
        model: str = "sonnet",
        effort: str = "medium",
        rubrica_argv: list[str] | None = None,
        credentials: credentials_mod.Store | None = None,
    ):
        self.runs_dir = runs_dir.resolve()
        self.credentials = credentials or credentials_mod.Store()
        self.lab = lab.resolve()
        self.lab.mkdir(parents=True, exist_ok=True)
        self.dispatch_script = (dispatch_script or dispatch.default_script()).resolve()
        self.max_parallel = max_parallel
        self.defaults = Options(model=model, effort=effort)
        self.rubrica_argv = rubrica_argv or [sys.executable, "-m", "rubrica.cli"]
        self.bash = dispatch.find_bash()
        self._sem = threading.BoundedSemaphore(max_parallel)
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._procs: dict[str, set[subprocess.Popen]] = {}
        self._cancel: set[str] = set()
        self._failfast: dict[str, str] = {}
        self._states: dict[str, _RunState] = {}
        self._skills_checked = False
        self._load_jobs()

    # -- runs ----------------------------------------------------------------

    def run_paths(self, name: str) -> RunPaths:
        if not name or "/" in name or name.startswith("."):
            raise ConsoleError(f"not a run name: {name!r}")
        root = self.runs_dir / name
        if not root.is_dir():
            raise ConsoleError(f"no run named {name} in {self.runs_dir}")
        return RunPaths(root)

    def list_runs(self) -> list[str]:
        try:
            children = sorted(self.runs_dir.iterdir(), reverse=True)
        except OSError:
            return []
        return [
            p.name
            for p in children
            if p.is_dir() and ((p / "manifest.json").exists() or (p / "00-catalogue.json").exists())
        ]

    def _state(self, name: str) -> _RunState:
        with self._lock:
            if name not in self._states:
                self._states[name] = _RunState(self.lab / "console" / name)
            return self._states[name]

    def steps(self, name: str) -> list[pipeline.Step]:
        run = self.run_paths(name)
        with self._lock:
            ledger = self._state(name).ledger()
        all_steps = pipeline.steps(run, ledger)
        active = self.active_job(name)
        if active is not None:
            for step in all_steps:
                if step.id == active.step:
                    step.status = "running"
        if not self.prompt_ready():
            for step in all_steps:
                if step.calls_model and step.status == pipeline.READY:
                    step.reason = self.prompt_unavailable_reason()
        return all_steps

    def _creds(self) -> credentials_mod.Credentials:
        try:
            return self.credentials.load()
        except credentials_mod.CredentialError:
            return credentials_mod.Credentials()

    @property
    def skills_dir(self) -> Path:
        """The skill set the dispatch script actually dispatches.

        `dispatch-stage.sh` asks its checkout's package for `skills_dir()`, run
        with the environment the console passes down (which keeps
        `RUBRICA_SKILLS_DIR`): the override when it is set, else that checkout's
        `src/rubrica/skills`, where the checkout is the parent of the script's own
        directory. This mirrors that rule rather than calling `skills.skills_dir()`
        in this process, whose fallback is the *installed* package's folder and
        not necessarily the script's checkout. The check-skills preflight and the
        `_skill_used` fallback both read it, so the set checked and the digest
        recorded are the set the dispatch runs. The script once ignored the
        variable, and the console refused every model step while it was set; that
        refusal went when the script started following it.

        A relative override is taken against `dispatch.repo_root()`, not this
        process's working folder: the script resolves it before its own `cd`, so
        against the folder the console starts it in, which is `repo_root()`. The
        dispatch is then handed this absolute path (in `_dispatch_members`), so the
        two cannot drift apart even if that starting folder ever changes.
        """
        override = os.environ.get("RUBRICA_SKILLS_DIR")
        if override:
            return (dispatch.repo_root() / override).resolve()
        return self.dispatch_script.parent.parent / "src" / "rubrica" / "skills"

    def prompt_ready(self) -> bool:
        return self.dispatch_script.is_file() and self.bash is not None and self._creds().configured

    def prompt_unavailable_reason(self) -> str:
        if not self.dispatch_script.is_file():
            return f"Needs a repository checkout: {self.dispatch_script} does not exist"
        if self.bash is None:
            return "Needs bash 4 or newer (macOS: brew install bash)"
        # `_creds` swaps a refused file for empty credentials, so "set up model
        # access" would send the owner to a form that already shows a secret. The
        # error names the file and header, never a value.
        try:
            self.credentials.load()
        except credentials_mod.CredentialError as exc:
            return f"The credentials file cannot be used: {exc}"
        return "Set up model access in Settings first: the console uses its own credentials"

    def ledger_view(self, name: str) -> dict:
        with self._lock:
            data = json.loads(json.dumps(self._state(name).data))
        return data

    # -- jobs ----------------------------------------------------------------

    def _load_jobs(self) -> None:
        # One damaged record must not stop the console: each one that cannot load is
        # skipped with a line on stderr, so the owner can see it was dropped and why.
        for path in sorted((self.lab / "console").glob("*/jobs/*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("the record is not a JSON object")
                job = Job.from_dict(data)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                print(f"console: skipped job record {path}: {exc}", file=sys.stderr)
                continue
            # `_persist` saves under `job.run`, so a record naming another run (or
            # holding `/` or `..`) would be written back somewhere it was not read from.
            if job.run != path.parent.parent.name:
                reason = f"its run {job.run!r} is not the folder it is in"
                print(f"console: skipped job record {path}: {reason}", file=sys.stderr)
                continue
            # The same for the id: `_persist` saves to `<id>.json`, so an id such as
            # `../../x` would be written outside the jobs folder, and one that is not
            # the file name (a file renamed by hand) would be saved beside it as a copy.
            if job.id != path.stem:
                reason = f"its id {job.id!r} is not its file name"
                print(f"console: skipped job record {path}: {reason}", file=sys.stderr)
                continue
            if job.status in _ACTIVE:
                # The server that ran it is gone. The disk state is what a resume
                # reads, so marking it is all that is needed.
                job.status = INTERRUPTED
                job.message = "the console stopped while this job was running"
                job.ended = job.ended or time.time()
                _close_open(job, INTERRUPTED)
                changed = True
            else:
                # A record saved before entries were closed with their job (T-219) can
                # hold an ended job with a step still "running", and nothing else ever
                # closes it again. `_close_open`'s default is `_save_final`'s rule.
                changed = _close_open(job)
            self._jobs[job.id] = job
            # A record with nothing to close is not re-saved, so it stays byte-identical.
            if not changed:
                continue
            # Best effort: the in-memory INTERRUPTED mark is what the page and a
            # resume read this session, so a failed save must not stop startup.
            try:
                self._persist(job)
            except Exception as exc:
                note = f"{type(exc).__name__}: {exc}"
                print(f"console: could not re-save job record {path}: {note}", file=sys.stderr)

    def _persist(self, job: Job) -> None:
        # Under the lock: fan-out members finish on their own threads, and serialising
        # a members dict another thread is still adding to is unsafe. Two of them once
        # raced on a shared fixed `.tmp` name (measured: FileNotFoundError on the
        # second replace); write_json's unique temp name removes that at the source,
        # and its `.<name>.json.XXXX.tmp` never matches the loader's `*.json` glob.
        # Defence in depth: the loader already skips such records, but no caller may
        # turn a job id into a path outside the jobs folder.
        if not isinstance(job.id, str) or not _JOB_ID.fullmatch(job.id):
            raise ValueError(f"job id {job.id!r} is not a plain file name")
        state = self._state(job.run)
        path = state.jobs_dir / f"{job.id}.json"
        with self._lock:
            write_json(path, job.as_dict())

    def jobs(self, name: str | None = None) -> list[Job]:
        with self._lock:
            out = [j for j in self._jobs.values() if name is None or j.run == name]
        return sorted(out, key=lambda j: j.created, reverse=True)

    def job(self, job_id: str) -> Job:
        with self._lock:
            if job_id not in self._jobs:
                raise ConsoleError(f"no job {job_id}")
            return self._jobs[job_id]

    def active_job(self, name: str) -> Job | None:
        with self._lock:
            return next(
                (j for j in self._jobs.values() if j.run == name and j.status in _ACTIVE),
                None,
            )

    def view(self, job: Job) -> dict:
        """`job.as_dict()` plus its findings, for a caller outside the job's own thread.

        The snapshot is taken under the lock, because the job thread adds members
        under it during a fan-out and an unlocked walk raced it (measured:
        RuntimeError, and the run page froze on the error). The findings file is
        read after the lock is let go; this is the only place findings are added.
        """
        with self._lock:
            data = job.as_dict()
        return _add_findings(data)

    def job_view(self, job_id: str) -> dict:
        return self.view(self.job(job_id))

    def job_views(self, name: str, limit: int | None = None) -> list[dict]:
        return [self.view(j) for j in self.jobs(name)[:limit]]

    def run_cost(self, name: str) -> float:
        # Locked for `view`'s reason: Job.cost walks members too.
        with self._lock:
            return round(sum(j.cost for j in self.jobs(name)), 4)

    def cancel(self, job_id: str) -> Job:
        job = self.job(job_id)
        with self._lock:
            self._cancel.add(job_id)
            procs = list(self._procs.get(job_id, ()))
        for proc in procs:
            # Already gone is fine: the job is ending either way.
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGTERM)
        return job

    def shutdown(self) -> None:
        for job in self.jobs():
            if job.status in _ACTIVE:
                self.cancel(job.id)

    def wait(self, job_id: str, timeout: float = 60.0) -> Job:
        """Block until a job ends. For tests and for the chain runner."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.job(job_id)
            if job.status not in _ACTIVE:
                return job
            time.sleep(0.02)
        raise TimeoutError(job_id)

    # -- starting work -------------------------------------------------------

    def _new_job(self, name: str, step: pipeline.Step, opts: Options, **extra) -> Job:
        job = Job(
            id=uuid.uuid4().hex[:12],
            run=name,
            step=step.id,
            title=step.title,
            kind=step.kind,
            model=opts.model,
            effort=opts.effort,
            **extra,
        )
        with self._lock:
            if self.active_job(name) is not None:
                raise ConsoleError("this run already has a job running; wait or cancel it")
            self._jobs[job.id] = job
        try:
            self._persist(job)
        except Exception as exc:
            # A failed first save once left the job QUEUED in memory with no worker to
            # end it, so it locked its run until restart. It never ran and nothing of it
            # is on disk, so it is taken off the run rather than marked HALTED.
            with self._lock:
                self._jobs.pop(job.id, None)
            raise ConsoleError(_could_not_save("this job's record", exc)) from exc
        return job

    def run_step(self, name: str, step_id: str, opts: Options, *, repair: bool = False) -> Job:
        all_steps = self.steps(name)
        step = pipeline.find(all_steps, step_id)
        if step is None:
            raise ConsoleError(f"no step {step_id} in this run")
        self._check_runnable(name, step, opts, repair=repair)
        job = self._new_job(name, step, opts, repair=repair)
        threading.Thread(
            target=self._execute, args=(job, step, opts), daemon=True, name=f"job-{job.id}"
        ).start()
        return job

    def _smoke_needs_roster(self, name: str, step: pipeline.Step, opts: Options) -> bool:
        """True when `step` is smoke, no roster was given, and the run's 06-suite/ has a package.

        Only the packages run agents. smoke replays 06-dataset/ with no roster, so
        a run whose only output is the dataset is not refused.
        """
        return (
            step.id == "smoke"
            and not opts.agents
            and pipeline.smoke_needs_roster(self.run_paths(name))
        )

    def _smoke_left_undone(self, name: str) -> str | None:
        """Why a chain stops after smoke ran clean, or None when smoke is done.

        A chain runs smoke once, with no --runs when none were given, so the replay
        is written. Running it again would write nothing new, so a smoke step still
        not done stops the chain, and is not failed. With 07-trials.json alone
        missing, the cases need harness runs, which only a human can give.
        """
        run = self.run_paths(name)
        smoke = pipeline.find(pipeline.steps(run, self._state(name).ledger()), "smoke")
        if smoke is None or smoke.status == pipeline.DONE:
            return None
        unwritten = pipeline.smoke_unwritten(run)
        if unwritten == [run.trials_report]:
            return pipeline.RUNS_DUE
        missing = ", ".join(path.name for path in unwritten)
        return f"did not write {missing}" if missing else "is still not done"

    def _check_runnable(self, name: str, step: pipeline.Step, opts: Options, *, repair: bool):
        if self.active_job(name) is not None:
            raise ConsoleError("this run already has a job running; wait or cancel it")
        if step.kind == pipeline.GATE:
            raise ConsoleError("a gate is held by a human: use Approve, with a note")
        if step.held:
            raise ConsoleError(_held(step))
        if step.status not in (pipeline.READY, pipeline.FAILED, pipeline.DONE):
            raise ConsoleError(f"{step.title} is not ready: an earlier step is not done")
        if step.calls_model and not self.prompt_ready():
            raise ConsoleError(self.prompt_unavailable_reason())
        if self._smoke_needs_roster(name, step, opts):
            raise ConsoleError("smoke needs an agents roster file; the console never invents one")
        state = self._state(name)
        if repair:
            if step.id not in state.data["failed"]:
                raise ConsoleError("there is nothing to repair: the step has no open findings")
            if not step.calls_model:
                raise ConsoleError(
                    "a code step's findings name an upstream artifact; repair that stage, "
                    "or accept the findings"
                )
            if state.data["attempts"].get(step.id, 0) >= 2:
                raise ConsoleError(
                    "this step already failed its repair; rb-orchestrate would halt here. "
                    "Accept the findings, or run it again from scratch"
                )
        # A plain Run that sends members is refused here, before a job exists. A
        # repair is checked in `_run_recipe` instead, after its re-check: one whose
        # checks now pass dispatches nothing, so the request's model mixes nothing.
        elif _sends_members(step):
            conflict = self._dispatch_conflict(name, step, opts)
            if conflict:
                raise ConsoleError(conflict)

    def _dispatch_conflict(self, name: str, step: pipeline.Step, opts: Options) -> str | None:
        """Why running `step` with `opts` would mix a stage's members, or None.

        A fan-out step dispatches members of its own stage. The followup step's recipe
        is a single `followup` op, yet a re-seed re-dispatches `instantiate` and
        `challenge` members beside the ones still on disk from those stages' own
        steps, and a later Run of either records one model for all of them (T-232).
        A reject re-dispatches `score`, whose earlier rounds' parts, and the round's
        own part it revises, ran with what `score` was saved with. So the followup is
        held to the same rule, once per stage it re-dispatches. The calibration
        follow-up re-dispatches the same three stages, its `recalibrate` as a
        re-seed does, so it is held to the rule the same way. The task-defects step
        re-dispatches score for its rejections, as a reject does. The fix step
        re-dispatches instantiate for a fix and challenge for a passed one, as a
        re-seed does.
        """
        if any(op["op"] == "fanout" for op in step.recipe) or _sends_score(step):
            title = f"{step.title} (round {step.round})" if step.round else step.title
            done = self._stage_members_on_disk(name, step)
            # A member from another round means moving this round's outputs aside
            # cannot clear the refusal, so it names the restart from round 1 (T-235).
            own = f"round-{step.round}"
            other_round = step.round is not None and any(
                m != own and not m.startswith(own + "/") for m in done
            )
            return self._resume_conflict(
                name, step.stage, title, done, opts, other_round=other_round
            )
        if _followup_ids(step, "reject") or _removes_task_defects(step):
            conflict = self._score_conflict(name, step.title, opts)
            if conflict:
                return conflict
        reseed = set(_followup_ids(step, "reseed")) | set(_followup_ids(step, "recalibrate"))
        if not reseed and not _fixes_task_defects(step):
            return None
        all_steps = self.steps(name)
        for stage in ("instantiate", "challenge"):
            own = pipeline.find(all_steps, stage)
            # Every member on disk counts, the re-seeded ones too. The followup has no
            # `record` op, so `manifest.stages` keeps the earlier dispatch's model even
            # when every member is re-seeded; checking only the members it will not
            # replace let a second model through then, and left the ledger's
            # `dispatched` saying B beside a manifest saying A.
            done = own.members_done if own else []
            # `own` is the step that wrote these members: the way out names it, not
            # the followup, whose own outputs are none (T-236).
            conflict = self._resume_conflict(
                name,
                stage,
                f"{step.title} (re-dispatching {stage})",
                done,
                opts,
                reseed_from=own.title if own else stage,
            )
            if conflict:
                return conflict
        return None

    def _stage_members_on_disk(self, name: str, step: pipeline.Step) -> list[str]:
        """`step.stage`'s members on disk, across every round for propose and score.

        A round's step lists only its own round's members, yet manifest.stages holds
        one model per stage for all rounds: counting round N alone let round 2 pass
        with a second model and overwrite round 1's record (T-234).
        """
        if step.round is None or step.stage not in ("propose", "score"):
            return list(step.members_done)
        run = self.run_paths(name)
        if step.stage == "score":
            # Every round's part, the round's own too, as `_score_conflict` counts.
            return [f"round-{r}" for r in run.score_part_rounds()]
        earlier = [
            f"round-{r}/{b}"
            for r in run.scenario_part_rounds()
            if r != step.round
            for b in run.scenario_part_batch_ids(r)
        ]
        return earlier + [f"round-{step.round}/{b}" for b in step.members_done]

    def _score_conflict(self, name: str, title: str, opts: Options) -> str | None:
        """Why re-scoring for rejects with `opts` would mix `score`'s record, or None."""
        parts = [f"round-{r}" for r in self.run_paths(name).score_part_rounds()]
        # Every round's part counts and the followup writes none of its own, so moving
        # "its outputs" aside cannot clear this: the way out is the restart from round
        # 1, even in a one-round run (T-236). With no part on disk there is no refusal.
        return self._resume_conflict(
            name, "score", f"{title} (re-dispatching score)", parts, opts, other_round=True
        )

    def _resume_conflict(
        self,
        name: str,
        stage: str | None,
        title: str,
        members_done: list[str],
        opts: Options,
        *,
        other_round: bool = False,
        reseed_from: str | None = None,
    ) -> str | None:
        """Why dispatching more of `stage`'s members with `opts` would mix it, or None.

        A Run dispatches only the members whose output is not on disk, and a repair
        only the members its findings name, so either can finish a fan-out whose other
        members ran earlier. `manifest.stages` holds one model, effort and skill digest
        per stage: a second model would be recorded as if every member had used it
        (T-228). The owner's ruling is to prevent the mix, not to record around it.
        `members_done` is the stage's members on disk that the dispatch will not replace.
        """
        if not stage or not members_done:
            return None
        state = self._state(name)
        with self._lock:
            ran = state.data["dispatched"].get(stage)
            saved_digest = state.data["skill_digests"].get(stage)
        earlier = f"{len(members_done)} {stage} member(s) already on disk"
        # `other_round` is True for a later round's propose or score whose count holds
        # another round's parts, and for the followup's reject, which counts every
        # round's score part: there `_FROM_SCRATCH` would loop back here (T-235,
        # T-236). `reseed_from` is the title of the step that wrote `stage`'s members
        # when the followup re-seeds them: the followup has no outputs to move aside.
        if other_round:
            way_out = _restart_from_round_one(stage, ran)
        elif reseed_from is not None:
            way_out = _from_scratch_in(stage, reseed_from, ran)
        else:
            way_out = _FROM_SCRATCH
        if ran is None:
            return (
                f"{title}: {earlier} came from a dispatch whose model and effort are "
                "unknown (this run's console record predates saving them), so dispatching "
                f"the rest with {opts.model} at {opts.effort} effort could mix models in "
                f"one stage. {way_out}"
            )
        differs = [
            f"{key} {getattr(opts, key)} (the earlier members used {ran[key]})"
            for key in ("model", "effort")
            if getattr(opts, key) != ran[key]
        ]
        if differs:
            return (
                f"{title}: this asks for {' and '.join(differs)}; {earlier} ran with "
                f"{ran['model']} at {ran['effort']} effort, and one stage is recorded with "
                f"one model and effort. Choose {ran['model']} and {ran['effort']} to go on. "
                f"{way_out}"
            )
        skill = self._skill_used(name, stage)
        try:
            now = _digest(skill)
        except OSError as exc:
            return (
                f"{title}: cannot read {skill} to compare it with the skill the "
                f"earlier members used: {exc}"
            )
        if saved_digest is None:
            return (
                f"{title}: {earlier} came from a dispatch whose skill file digest is "
                f"unknown, so whether {skill} (now {_short(now)}) is the one they used "
                f"cannot be told. {way_out}"
            )
        if now != saved_digest:
            return (
                f"{title}: {skill} has changed since {earlier} were dispatched "
                f"(digest {_short(saved_digest)} then, {_short(now)} now), and one stage "
                f"is recorded with one skill digest. {way_out}"
            )
        return None

    def run_to_gate(self, name: str, opts: Options) -> Job:
        """Chain steps until a gate, a failure, or the end of the pipeline."""
        all_steps = self.steps(name)
        first = pipeline.next_step(all_steps)
        if first is None:
            raise ConsoleError("every step of this run is done")
        if first.kind == pipeline.GATE:
            raise ConsoleError(f"{first.title} is waiting for you")
        if first.status == pipeline.FAILED:
            raise ConsoleError(f"{first.title} has open findings: repair or accept them first")
        self._check_runnable(name, first, opts, repair=False)
        chain = pipeline.Step("chain", "Run to next gate", pipeline.FOLLOWUP)
        job = self._new_job(name, chain, opts, chain=True)
        threading.Thread(
            target=self._execute_chain, args=(job, opts), daemon=True, name=f"chain-{job.id}"
        ).start()
        return job

    def preview_to_gate(self, name: str) -> list[pipeline.Step]:
        """The steps a chain would run, as far as can be known before running them.

        A round's later steps depend on what the round before it produced, so the
        preview stops where the disk stops knowing; it never under-states the
        first dispatches the human is about to pay for.
        """
        out = []
        started = False
        for step in self.steps(name):
            if step.status in (pipeline.READY, pipeline.FAILED):
                started = True
            if not started or step.status == pipeline.DONE:
                continue
            if step.kind == pipeline.GATE:
                break
            out.append(step)
        return out

    # -- execution -----------------------------------------------------------

    def _execute_chain(self, job: Job, opts: Options) -> None:
        job.status, job.started = RUNNING, time.time()
        try:
            # Inside the try: a failed "now running" save once killed this thread with
            # the job still RUNNING, so the run refused all work until a restart.
            self._persist(job)
            ran = 0
            while True:
                if job.id in self._cancel:
                    raise _Stop(CANCELLED, "cancelled")
                all_steps = pipeline.steps(self.run_paths(job.run), self._state(job.run).ledger())
                step = pipeline.next_step(all_steps)
                if step is None:
                    job.message = f"ran {ran} step(s); the pipeline is complete"
                    break
                if step.kind == pipeline.GATE:
                    job.message = f"ran {ran} step(s); stopped at {step.title}"
                    break
                if step.status == pipeline.FAILED:
                    raise _Stop(FAILED, f"stopped: {step.title} has open findings")
                if self._smoke_needs_roster(job.run, step, opts):
                    job.message = f"ran {ran} step(s); smoke needs an agents roster file"
                    break
                marker = Entry(f"step: {step.title}", status=RUNNING)
                job.entries.append(marker)
                self._persist(job)
                status = self._run_recipe(job, step, opts)
                # The marker, not entries[-1]: the recipe appended its own entries.
                marker.status = status
                if status != SUCCEEDED:
                    # Keep the step's own reason: a fail-fast stop carries the model's
                    # error (a 401, say), and "ended halted" alone hides what to fix.
                    why = f": {job.message}" if job.message else ""
                    raise _Stop(status, f"stopped: {step.title} ended {status}{why}")
                ran += 1
                if step.id == "smoke" and (left := self._smoke_left_undone(job.run)):
                    job.message = f"ran {ran} step(s); smoke {left}"
                    break
            job.status = SUCCEEDED
        except _Stop as stop:
            job.status, job.message = stop.status, stop.message
        except Exception as exc:  # a console bug must not leave a job "running"
            job.status, job.message = HALTED, _console_error(exc)
        finally:
            job.ended = time.time()
            with self._lock:
                self._cancel.discard(job.id)
            self._save_final(job)

    def _execute(self, job: Job, step: pipeline.Step, opts: Options) -> None:
        job.status, job.started = RUNNING, time.time()
        try:
            # Inside the try, for `_execute_chain`'s reason.
            self._persist(job)
            job.status = self._run_recipe(job, step, opts, repair=job.repair)
        except Exception as exc:
            job.status, job.message = HALTED, _console_error(exc)
        finally:
            job.ended = time.time()
            with self._lock:
                self._cancel.discard(job.id)
            self._save_final(job)

    def _run_recipe(
        self, job: Job, step: pipeline.Step, opts: Options, *, repair: bool = False
    ) -> str:
        """Run one step's recipe; return the job status it ends in."""
        state = self._state(job.run)
        run = self.run_paths(job.run)
        if repair and any(op["op"] == "fanout" for op in step.recipe):
            # The saved findings file is the gate's output at the first failure. A
            # human told to fix or waive an unrouted line (_split_findings) does that
            # outside this file, so routing from it would stop on the same line
            # forever. Re-run the step's own checks first, spending nothing.
            done = self._recheck(job, run, step, opts)
            if done is not None:
                return done
        if repair or _sends_members(step):
            # Before the attempt is counted: refused, the repair is still unspent and
            # the step keeps its open findings. A chain's later steps never pass
            # `_check_runnable`, so a plain Run is checked here too -- a chained
            # followup included, before its re-seeds dispatch anything.
            conflict = self._dispatch_conflict(job.run, step, opts)
            if conflict:
                job.message = conflict
                job.findings_file = state.data["failed"].get(step.id, "") if repair else ""
                return HALTED
        if (
            not repair
            and step.stage
            # Fan-outs only, not `_sends_members`: a followup's members are on disk.
            and any(op["op"] == "fanout" and op["ids"] for op in step.recipe)
            # Every round's members, not this round's: round 1's parts are still
            # described by what was saved, so round 2 must not forget it (T-234).
            and not self._stage_members_on_disk(job.run, step)
        ):
            # From scratch: no member of the stage is on disk, so what an earlier
            # dispatch ran with describes nothing that remains. Forgotten here so a
            # stale skill path cannot outlive the members it was saved for.
            with self._lock:
                for key in ("dispatched", "skills", "skill_digests"):
                    state.data[key].pop(step.stage, None)
                state.save()
        with self._lock:
            attempts = state.data["attempts"]
            before = attempts.get(step.id)
            if repair:
                attempts[step.id] = attempts.get(step.id, 0) + 1
            elif not _dispatches_nothing(step) or step.id not in attempts:
                # A Run that sends no member (every slice already on disk) is not a
                # fresh start: resetting here would hand back a repair after a failed
                # one with nothing re-dispatched. With no count yet it still counts as
                # the first attempt, or the next failed repair would read 1 and allow
                # a second one.
                attempts[step.id] = 1
            findings_from = state.data["failed"].get(step.id) if repair else None
            state.save()
        try:
            if step.calls_model:
                self._preflight(job)
            for op in step.recipe:
                if job.id in self._cancel:
                    raise _Stop(CANCELLED, "cancelled")
                self._op(job, run, step, op, opts, findings_from)
        except _Stop as stop:
            job.message = stop.message
            if not stop.spent:
                # The repair stopped before it dispatched anything: give the attempt
                # back and leave the step's open findings as they were, so the repair
                # a human asks for after fixing (or waiving) the cause is still the
                # run's one repair, not a second one.
                with self._lock:
                    if before is None:
                        state.data["attempts"].pop(step.id, None)
                    else:
                        state.data["attempts"][step.id] = before
                    state.save()
                job.findings_file = findings_from or ""
                return stop.status
            if stop.status == FAILED:
                with self._lock:
                    state.data["failed"][step.id] = job.findings_file
                    if state.data["attempts"].get(step.id, 0) >= 2:
                        stop = _Stop(HALTED, stop.message + " (after its one repair)")
                    state.save()
                job.message = stop.message
            return stop.status
        with self._lock:
            state.data["failed"].pop(step.id, None)
            # From the stage's last real dispatch, never the request: a Run that sent
            # no member would otherwise save a model nobody ran with, and gate 0
            # writes `used` into manifest.stages.
            ran = state.data["dispatched"].get(step.stage) if step.stage else None
            if ran is not None:
                state.data["used"][step.stage] = dict(ran)
            state.save()
        if step.calls_model and step.stage and ran is None:
            job.message = _UNKNOWN_MODEL.format(stage=step.stage)
        return SUCCEEDED

    def _recheck(self, job: Job, run: RunPaths, step: pipeline.Step, opts: Options) -> str | None:
        """Before a fan-out repair: run the step's ops except the dispatch, as they are now.

        Returns the job's status when the repair is not needed (the checks pass, so
        the step is done -- its record op included -- with no repair spent) or cannot
        go on (a halt or cancel, also unspent). Returns None when the checks still
        report findings: the fresh findings file replaces the saved one, and the
        repair routes from that, so it acts on what is true now.
        """
        state = self._state(job.run)
        # Nothing is dispatched here, so the request's model and effort describe no
        # member: record-stage and `used` take what the stage's last dispatch ran with.
        # With none saved (a ledger from before this key), record nothing rather than
        # write a model that may never have run.
        with self._lock:
            ran = state.data["dispatched"].get(step.stage) if step.stage else None
        if ran is not None:
            opts = replace(opts, model=ran["model"], effort=ran["effort"])
        # Any step with a stage, record op or not: triage-rule has none, yet gate 0
        # records whatever `used` holds for it.
        unknown = ran is None and step.stage is not None
        unrecordable = unknown and any(op["op"] == "record" for op in step.recipe)
        try:
            for op in step.recipe:
                if op["op"] == "fanout" or (unknown and op["op"] == "record"):
                    continue
                if job.id in self._cancel:
                    raise _Stop(CANCELLED, "cancelled")
                self._op(job, run, step, op, opts, None)
        except _Stop as stop:
            if stop.status != FAILED:
                job.message = stop.message
                return stop.status
            with self._lock:
                state.data["failed"][step.id] = job.findings_file
                state.save()
            # Read back through state.data["failed"]; the repair sets its own.
            job.findings_file = ""
            return None
        if unrecordable:
            job.message = (
                f"{step.title}'s checks now pass, but the stage could not be recorded: "
                "the model and effort its dispatch ran with are unknown, so nothing "
                "was written to manifest.stages and nothing was dispatched"
            )
            return HALTED
        with self._lock:
            state.data["failed"].pop(step.id, None)
            if ran is not None:
                state.data["used"][step.stage] = dict(ran)
            state.save()
        job.message = (
            f"{step.title}'s checks now pass, so nothing was dispatched and the "
            "step's one repair was not spent"
        )
        if unknown:
            job.message += "; " + _UNKNOWN_MODEL.format(stage=step.stage)
        return SUCCEEDED

    def _preflight(self, job: Job) -> None:
        """B0, once per server: a broken skill contract halts before any dispatch."""
        if self._skills_checked:
            return
        # The set the dispatch script runs, named explicitly: with no override,
        # check-skills on its own would check the installed package's set, which
        # need not be the script checkout's.
        code, out = self._cli(
            job, ["check-skills", "--skills-dir", str(self.skills_dir)], "check-skills"
        )
        if code != CLEAN:
            raise _Stop(HALTED, "check-skills reported problems; no stage can be dispatched")
        self._skills_checked = True

    # -- ops -----------------------------------------------------------------

    def _op(self, job, run, step, op, opts, findings_from) -> None:
        kind = op["op"]
        rid = ["--run", str(run.root)]
        if kind == "dispatch":
            findings = Path(findings_from) if findings_from else None
            self._dispatch_members(job, run, op["stage"], [None], opts, findings=findings)
        elif kind == "fanout":
            ids = op["ids"]
            per_member: dict[str, Path] = {}
            if findings_from:
                ids, per_member = self._split_findings(
                    job, Path(findings_from), step, run.root, unread=_unread_instances(run, step)
                )
            self._dispatch_members(job, run, op["stage"], ids, opts, per_member=per_member)
        elif kind == "cli":
            self._gate(job, [*op["args"], *rid], op["args"][0])
        elif kind == "validate":
            self._gate(job, ["validate", "--stage", op["stage"], *rid], f"validate {op['stage']}")
        elif kind == "check-refs":
            unjudged = _own_unjudged(run, step)
            self._gate(job, ["check-refs", *rid], "check-refs", leave=unjudged)
        elif kind == "record":
            # The model and effort the stage's members ran with, never the request's:
            # a Run whose slices were all on disk dispatched nothing with them.
            with self._lock:
                ran = self._state(job.run).data["dispatched"].get(op["stage"])
            if ran is None:
                raise _Stop(
                    HALTED,
                    f"{step.title}'s checks pass, but the stage could not be recorded: "
                    "the model and effort its dispatch ran with are unknown, so nothing "
                    "was written to manifest.stages",
                )
            skill = self._skill_used(job.run, op["stage"])
            self._gate(
                job,
                [
                    "record-stage",
                    *rid,
                    "--stage",
                    op["stage"],
                    "--model",
                    ran["model"],
                    "--effort",
                    ran["effort"],
                    "--skill",
                    str(skill),
                ],
                f"record-stage {op['stage']}",
            )
        elif kind == "synthesise-interfaces":
            out = self._gate(job, ["synthesise-interfaces", *rid], "synthesise-interfaces")
            # B3: nothing printed means no service was declared; validating would
            # accuse a stage that behaved correctly.
            if out.strip():
                self._gate(
                    job,
                    ["validate", "--stage", "synthesise-interfaces", *rid],
                    "validate synthesise-interfaces",
                )
            else:
                self._decide(
                    job,
                    run,
                    "synthesise-interfaces: no service declared, nothing to derive (console)",
                )
            self._gate(job, ["check-refs", *rid], "check-refs")
        elif kind == "propose-batches":
            r = str(op["round"])
            out = self._gate(job, ["propose-batches", *rid, "--round", r], f"propose-batches {r}")
            if out.strip().startswith("no closable holes"):
                # B6.1: no round to run. Not validated -- that would accuse a stage
                # that behaved correctly -- and recorded, which ends the loop.
                self._decide(job, run, f"round {r}: no closable holes; the loop ends (console)")
            else:
                self._gate(
                    job,
                    ["validate", "--stage", "propose-batches", *rid],
                    "validate propose-batches",
                )
        elif kind == "score-seal":
            r = str(op["round"])
            self._gate(job, ["score-seal", *rid, "--round", r], f"score-seal {r}")
            self._gate(job, ["validate", "--stage", "score-seal", *rid], "validate score-seal")
            self._gate(job, ["check-refs", *rid], "check-refs")
            verdict = pipeline._verdict_of(run, int(r)) or "unreadable"
            # B6.7: recorded before anything branches on it.
            self._decide(job, run, f"round {r}: {verdict} (console)")
        elif kind == "followup":
            self._followup(job, run, op, opts)
        elif kind == "calibrate":
            # The calibrate step, and the instantiate and challenge fan-outs once
            # 05-calibration/ exists (pipeline._fanout).
            self._calibrated_check_refs(job, run, always=True, unjudged=_own_unjudged(run, step))
        elif kind == "calibrate-followup":
            self._calibrate_followup(job, run, step, op, opts)
        elif kind == "smoke":
            # --agents only when a roster is due, when 06-suite/ has a package: a run
            # whose only output is 06-dataset/ needs none (_smoke_needs_roster), even
            # when one is given. One --runs for each harness run folder given.
            due = opts.agents and pipeline.smoke_needs_roster(run)
            agents = ["--agents", str(opts.agents)] if due else []
            argv = ["smoke", *rid, *agents, *[a for p in opts.runs for a in ("--runs", p)]]
            self._gate(job, argv, "smoke", repairable=False)
        elif kind == _REMOVE_TASK_DEFECTS:
            self._remove_task_defects(job, run, op, opts)
        elif kind == _FIX_TASK_DEFECTS:
            self._fix_task_defects(job, run, opts)
        else:
            raise _Stop(HALTED, f"unknown recipe op {kind!r}")

    def _followup(self, job, run, op, opts) -> None:
        """B9: re-seed once (re-instantiate, then re-challenge); rejects via score.

        A fixed task judged re-seed is in `reject`, never in `reseed`
        (pipeline._late_steps): the fix was its one change. At gate 4 its case is
        still in 06-dataset/ after the rejection, so check-refs' lines on it are
        left to the task-defects step, which emits and smokes again
        (pipeline.removed_case_lines).
        """
        rid = ["--run", str(run.root)]
        reseed = list(op.get("reseed") or [])
        if reseed:
            self._dispatch_members(job, run, "instantiate", reseed, opts, reseed=True)
            with self._lock:
                state = self._state(job.run)
                state.data["reseeded"] = sorted(set(state.data["reseeded"]) | set(reseed))
                state.save()
            self._dispatch_members(job, run, "challenge", reseed, opts)
            self._gate(job, ["validate", "--stage", "challenge", *rid], "validate challenge")
        # Recomputed after the re-seeds: a second `re-seed` is now a rejection.
        steps_now = pipeline.steps(run, self._state(job.run).ledger())
        follow = pipeline.find(steps_now, "followup")
        reject = _followup_ids(follow, "reject") if follow else []
        if reject:
            # Checked again here, not only up front: a re-seed whose new verdict is
            # `re-seed` again becomes a reject only now, so the up-front check could
            # not know this followup would re-score.
            conflict = self._score_conflict(job.run, "Act on re-seed and reject verdicts", opts)
            if conflict:
                raise _Stop(HALTED, conflict)
            self._reject_via_score(job, run, reject, op, opts)
        # A re-seeded instance is calibrated again before check-refs reads its verdict.
        # The failing instances that challenge did not accept stay this step's findings.
        self._calibrated_check_refs(job, run, own_unaccepted=True, rejected=True)

    def _calibrated_check_refs(
        self,
        job,
        run,
        *,
        always: bool = False,
        own_unaccepted: bool = False,
        unjudged: frozenset[str] = frozenset(),
        emit_follows: bool = False,
        rejected: bool = False,
    ) -> None:
        """check-refs, with calibrate before it once calibrate has run (B9a).

        That is once 05-calibration/ exists on a run with an artifact scenario
        (pipeline.calibration_ran). From then on check-refs holds each calibration
        verdict to its instance's files, so after a re-dispatch of instantiate or
        challenge calibrate runs first, and check-refs never reads a verdict older
        than the instance. With `always`, calibrate runs even before then: the
        calibrate step writes the first verdicts. With no 05-calibration/ and no
        `always`, and on every tool run, even one with a hand-made 05-calibration/,
        this is a plain check-refs.

        A failing verdict is a follow-up's to act on, not a finding of the step
        that runs this. An instance challenge accepted is the calibration
        follow-up's. Any other one, judged re-seed or reject or not judged yet, is
        B9's follow-up's once challenge has judged it: the half _calibrate_followup
        leaves too. So neither half fails the instantiate, challenge or calibrate
        step. In the instantiate and challenge fan-outs, the line as a finding
        would go to that instance's member (_split_findings): a challenge repair
        spent on files challenge cannot change, or a re-instantiation outside the
        B9a budget, with nothing recorded in `reseeded`.

        With `own_unaccepted`, for B9's follow-up itself, only the accepted half
        is left. A failing instance that challenge did not accept, and that is
        still active after B9's follow-up, is one whose rejection did not take:
        that step's own finding, as the accepted half is _calibrate_followup's.

        `unjudged` holds more lines to leave: the instantiate step's members with
        no challenge verdict yet (_own_unjudged). With `emit_follows`, for the
        fix step, whose op emits and smokes next, the lines on 06-dataset/ and
        07-replay.json are left too (_EmitLines). With `rejected`, for B9's
        follow-up, which rules tasks rejected, the lines on the 06-dataset/
        case of a scenario no longer active are left to the task-defects step
        (pipeline.removed_case_lines).

        It spends no re-dispatch and writes no `reseeded`: only the two
        follow-ups do, after it or around it.
        """
        if always or pipeline.calibration_ran(run):
            self._calibrate(job, run, unwritten_to_check_refs=True)
        lines = pipeline.failing_calibration_lines(run, accepted=True) | unjudged
        if not own_unaccepted:
            lines |= pipeline.failing_calibration_lines(run, accepted=False)
        if rejected:
            lines |= pipeline.removed_case_lines(run)
        leave: Container[str] = _AnyOf(lines, _EmitLines(run)) if emit_follows else lines
        self._gate(job, ["check-refs", "--run", str(run.root)], "check-refs", leave=leave)

    def _calibrate_followup(self, job, run, step, op, opts) -> None:
        """B9a: an accepted instance that fails calibration is redone once, then rejected.

        `recalibrate` lists the instances whose one re-dispatch is unspent. calibrate
        runs first, and its own lines for each instance go with that instance's
        instantiate re-dispatch, verbatim, in RUBRICA_FINDINGS_FILE. The spend is
        recorded in the ledger's `reseeded`, the set a re-seed spends too. Then
        challenge, and calibrate again, so that nothing reads a verdict older than
        the new files: dispatch-stage.sh refuses to reject an accepted instance whose
        verdict is out of date. An instance that passes by the time calibrate runs
        has nothing to redo, so it is dropped (_calibration_findings): nothing is
        dispatched for it, and its re-dispatch stays unspent.

        `reject` lists the instances whose re-dispatch was spent already, or
        whose fix passed, and an instance that fails again joins it. score rules
        each one rejected from RUBRICA_REJECT's notice, which quotes the
        verdict's findings and names failed_calibration. Then both seals, and
        calibrate once more before check-refs. At gate 4 a fixed task's case is
        still in 06-dataset/ after the rejection, and check-refs' lines on it
        are the task-defects step's (pipeline.removed_case_lines).
        """
        rid = ["--run", str(run.root)]
        recalibrate = list(op.get("recalibrate") or [])
        if recalibrate:
            out = self._gate(job, ["calibrate", *rid], "calibrate", go_on=True)
            lines = self._calibration_findings(job, out, run, recalibrate)
            passed = [sid for sid in recalibrate if sid not in lines]
            if passed:
                job.message = (
                    f"calibrate now passes {', '.join(passed)}: nothing was re-dispatched "
                    "for it, and no re-dispatch was spent"
                )
            recalibrate = [sid for sid in recalibrate if sid in lines]
        if recalibrate:
            self._dispatch_members(job, run, "instantiate", recalibrate, opts, per_member=lines)
            with self._lock:
                state = self._state(job.run)
                state.data["reseeded"] = sorted(set(state.data["reseeded"]) | set(recalibrate))
                state.save()
            self._dispatch_members(job, run, "challenge", recalibrate, opts)
            self._gate(job, ["validate", "--stage", "challenge", *rid], "validate challenge")
            self._calibrate(job, run)
        # Recomputed after the re-dispatch: a second failure is now a rejection. An
        # instance challenge no longer accepts is B9's follow-up's instead.
        steps_now = pipeline.steps(run, self._state(job.run).ledger())
        follow = pipeline.find(steps_now, "calibrate-followup")
        reject = _followup_ids(follow, "reject") if follow else []
        if reject:
            # Checked again here, for `_followup`'s reason: a rejection that the
            # re-dispatch produced was not known up front.
            conflict = self._score_conflict(job.run, step.title, opts)
            if conflict:
                raise _Stop(HALTED, conflict)
            self._reject_via_score(job, run, reject, op, opts)
            self._calibrate(job, run)
        # Only the lines of instances challenge did not accept are left, to B9's
        # follow-up. A failing accepted instance still here is this step's finding:
        # its rejection did not take, and running the step again would pay for score
        # again with nothing changed.
        leave = pipeline.failing_calibration_lines(run, accepted=False)
        leave |= pipeline.removed_case_lines(run)
        self._gate(job, ["check-refs", *rid], "check-refs", leave=leave)

    def _reject_via_score(self, job, run, reject: list[str], op: dict, opts) -> None:
        """B9: score rules each scenario in `reject` rejected, then both seals publish it.

        The rejection reaches score through RUBRICA_REJECT's notice, never an edit.
        `validate --stage score --rejected` with the same ids holds the part to the
        notice: a part that changes a scenario the notice does not name (a duplicate
        of a named one aside, which may take a new judgment), or does not rule a
        named one rejected, fails the step there, before propose-seal folds it into
        02-scenarios.json. The seals run in this order, for the round being
        re-scored: propose-seal folds the ruling into 02-scenarios.json, then
        score-seal recomputes coverage.
        """
        rid = ["--run", str(run.root)]
        r = str(op.get("round") or 1)
        self._dispatch_members(job, run, "score", [None], opts, reject=reject)
        self._gate(
            job, ["validate", "--stage", "score", *rid, "--rejected", *reject], "validate score"
        )
        self._gate(job, ["propose-seal", *rid], "propose-seal")
        self._gate(job, ["validate", "--stage", "propose-seal", *rid], "validate propose-seal")
        self._gate(job, ["score-seal", *rid, "--round", r], f"score-seal {r}")
        self._gate(job, ["validate", "--stage", "score-seal", *rid], "validate score-seal")

    def _remove_task_defects(self, job, run, op: dict, opts) -> None:
        """Remove each active task ruled a task defect, then emit and smoke again.

        The removal is B9's rejection through score and both seals
        (_reject_via_score): dispatch-stage.sh gives score the task_defect notice
        for the ids in RUBRICA_REJECT. A part that does not rule a task rejected,
        or that changes a scenario the notice does not name (a duplicate of a named
        one aside), fails the step at `validate --stage score --rejected`, before
        the seals. A task still active after the seals halts the job too, since
        emitting and smoking again would remove nothing and running the step again
        pays for score again. Then `emit --format aeh` writes the dataset without the
        task's case, `validate --stage emit`, and smoke, with no --runs and no
        --agents, scores the trials already stored. check-refs comes last: before
        smoke it would read a replay of the dataset as it was before the emit.

        A Run after a job that halted past the seals picks up there: no ruled
        task is active, so nothing goes to score and nothing halts for it, and
        emit and smoke run again (pipeline.removed_but_still_emitted keeps the
        step not done until they have).

        First, `fix-check` for each task to remove whose failed fix's copy is
        not back (pipeline.fixes_to_restore): a fix-check that halted in its
        restore. It puts the copy back, as check-refs' line on each such file
        and rb-orchestrate's B12a say, and the tasks are read again. Score would
        otherwise judge the half-restored task, and dispatch-stage.sh builds the
        rejection notice from the verdict the restore puts back.

        A step that would leave the run with no artifact task
        (pipeline.removal_is_unsupported) is refused before score and emit: the
        job halts with rulings.LAST_TASK_UNSUPPORTED, the step's reason. Either the
        removal would remove every active artifact task, or a follow-up has ruled
        the last one rejected already, and emit would write no 06-dataset/.
        """
        rid = ["--run", str(run.root)]
        try:
            remove = pipeline.task_defects_to_remove(run)
            restore = [sid for sid in pipeline.fixes_to_restore(run) if sid in remove]
        except (UsageError, OSError) as exc:
            raise _Stop(HALTED, f"the tasks ruled task defects cannot be read: {exc}") from exc
        for sid in restore:
            self._gate(job, ["fix-check", *rid, "--scenario", sid], f"fix-check {sid}")
        try:
            if restore:
                remove = pipeline.task_defects_to_remove(run)
            last = pipeline.removal_is_unsupported(run, remove)
        except (UsageError, OSError) as exc:
            raise _Stop(HALTED, f"the tasks ruled task defects cannot be read: {exc}") from exc
        if last:
            raise _Stop(HALTED, rulings.LAST_TASK_UNSUPPORTED)
        if remove:
            self._reject_via_score(job, run, remove, op, opts)
            # Read again, as the step will be: an id the seals did not reject is left.
            still = [sid for sid in pipeline.task_defects_to_remove(run) if sid in remove]
            if still:
                raise _Stop(
                    HALTED,
                    f"score did not rule {', '.join(still)} rejected, so it is still active "
                    "and nothing was emitted or smoked; see the score dispatch's log, then "
                    "run this step again",
                )
        self._gate(job, ["emit", *rid, "--format", "aeh"], "emit")
        self._gate(job, ["validate", "--stage", "emit", *rid], "validate emit")
        self._gate(job, ["smoke", *rid], "smoke", repairable=False)
        self._gate(job, ["check-refs", *rid], "check-refs")

    def _fix_task_defects(self, job, run, opts) -> None:
        """Give each task ruled a task defect its one fix, then score the fixed task again.

        In order, for the tasks the step reads when it runs:

        1. `fix-start` for each task to fix with no fix yet
           (pipeline.task_defects_to_fix, no 07-fixes/<sid>/);
        2. rb-instantiate with RUBRICA_FIX=1 for each open fix whose instance
           is still the copy (fixes.untouched). An open fix whose instance has
           changed, from a job that stopped after its dispatch, is checked as
           it stands. A dispatch that did not finish halts the job before any
           check, so a Run dispatches it again;
        3. `fix-check` for each. A failed check puts the copy back, and needs
           nothing more here: the task's task_defect now asks for its removal
           (rulings.task_defects), which is the next step's;
        4. rb-challenge for each passed fix whose task has no verdict
           (pipeline.fixes_unfinished: fix-check removed it);
        5. `validate --stage challenge`, then calibrate and check-refs
           (_calibrated_check_refs). Its lines on 06-dataset/ and 07-replay.json
           are left, since emit and smoke rewrite them next;
        6. a fixed task that challenge did not accept, or that fails
           calibration, halts the job: the fix was its one change, so the
           follow-up steps reject it (pipeline.fixes_to_reject), and emit
           would leave its case out;
        7. `emit --format aeh`, `validate --stage emit`, smoke with no --runs
           and no --agents, which scores the trials already stored, and
           check-refs last, as in the removal step.

        A Run after a job that stopped picks up where it stopped: a passed fix
        not scored again yet is still the step's work (fixes_unfinished), and
        only its missing commands dispatch anything. The step never writes
        `reseeded`: a fix spends none of the one re-dispatch a re-seed and a
        calibration repair share.
        """
        rid = ["--run", str(run.root)]
        try:
            members = pipeline.task_defects_to_fix(run)
            for sid in members:
                if not run.fix_dir(sid).is_dir():
                    self._gate(job, ["fix-start", *rid, "--scenario", sid], f"fix-start {sid}")
            redo = [sid for sid in members if fixes.untouched(run, sid)]
        except (UsageError, OSError) as exc:
            raise _Stop(HALTED, f"the tasks ruled task defects cannot be read: {exc}") from exc
        sent = self._dispatch_members(job, run, "instantiate", redo, opts, fix=True)
        unfinished = [sid for sid, m in zip(redo, sent, strict=True) if m.status == HALTED]
        if unfinished:
            raise _Stop(
                HALTED,
                f"the fix dispatch of {', '.join(unfinished)} did not finish, so no fix was "
                "checked; see its log, then run this step again",
            )
        for sid in members:
            self._gate(job, ["fix-check", *rid, "--scenario", sid], f"fix-check {sid}")
        try:
            finish = pipeline.fixes_unfinished(run)
        except (UsageError, OSError) as exc:
            raise _Stop(HALTED, f"the passed fixes cannot be read: {exc}") from exc
        if not finish:
            return
        unjudged = [sid for sid in finish if not run.verdict(sid).is_file()]
        self._dispatch_members(job, run, "challenge", unjudged, opts)
        self._gate(job, ["validate", "--stage", "challenge", *rid], "validate challenge")
        self._calibrated_check_refs(job, run, always=True, emit_follows=True)
        try:
            rejects = pipeline.fixes_to_reject(run)
        except (UsageError, OSError) as exc:
            raise _Stop(HALTED, f"the passed fixes cannot be read: {exc}") from exc
        left = {sid: why for sid, why in rejects.items() if sid in finish}
        if left:
            raise _Stop(
                HALTED,
                "; ".join(
                    f"{sid}'s fixed task was not accepted ({why}); the next step rejects it"
                    for sid, why in left.items()
                ),
            )
        self._gate(job, ["emit", *rid, "--format", "aeh"], "emit")
        self._gate(job, ["validate", "--stage", "emit", *rid], "validate emit")
        self._gate(job, ["smoke", *rid], "smoke", repairable=False)
        self._gate(job, ["check-refs", *rid], "check-refs")

    def _calibrate(self, job, run, *, unwritten_to_check_refs: bool = False) -> str:
        """B9a: `rubrica calibrate --run`, then `validate --stage calibrate`. -> calibrate's stdout.

        An exit 1 is not a defect of the step that runs it. Each line names an
        instance file the target's own gate blamed, and a follow-up acts on it, so
        the job goes on and the lines stay in the log. An exit 2 halts, as for any
        command: an unusable pack, say, which no re-dispatch fixes.

        With `unwritten_to_check_refs`, for a check-refs that runs next: validate's
        lines on a verdict calibrate could not write (its instance could not be
        read, pipeline.unwritten_calibrations) do not fail this gate. check-refs
        reports that verdict too, beside the lines on the instance's own files, so
        a repair gets both. That holds only once 05-calibration/ exists, so with
        none no line is left, and validate's lines fail the step.

        05-calibration/ is still missing after calibrate only when it could read
        no instance. Then each line it printed names an instance file it could
        not read: the cause of validate's lines. Those lines go into the findings
        file after validate's (`_gate`'s `cause`), so the step shows the cause,
        not only calibrate's log.
        """
        rid = ["--run", str(run.root)]
        out = self._gate(job, ["calibrate", *rid], "calibrate", go_on=True)
        leave = (
            _VerdictLines(run.root, pipeline.unwritten_calibrations(run))
            if unwritten_to_check_refs
            else frozenset()
        )
        printed = [] if pipeline.calibration_ran(run) else out.splitlines()
        cause = [ln for ln in printed if ln.strip()]
        self._gate(
            job,
            ["validate", "--stage", "calibrate", *rid],
            "validate calibrate",
            leave=leave,
            cause=cause,
        )
        return out

    def _calibration_findings(
        self, job, out: str, run: RunPaths, members: list[str]
    ) -> dict[str, Path]:
        """calibrate's lines for each instance in `members`, each instance in its own file.

        A line belongs to the instance whose file it names (_finding_owners), so an
        instance never receives a sibling's lines. An instance with no line whose
        verdict now passes (pipeline.passing_calibrations) has nothing to redo, so
        it gets no file and the caller drops it. Halting on it left the step failing
        with no next action. Any other instance with no line would be re-dispatched
        as if for the first time, so the job halts first, with nothing dispatched
        and no re-dispatch spent.
        """
        routed: dict[str, list[str]] = {}
        for line in out.splitlines():
            for owner in _finding_owners(line, run.root, members):
                routed.setdefault(owner, []).append(line)
        missing = [m for m in members if m not in routed]
        if missing:
            passing = pipeline.passing_calibrations(run)
            missing = [m for m in missing if m not in passing]
        if missing:
            raise _Stop(
                HALTED,
                f"calibrate printed no line for {', '.join(missing)}, so a re-dispatch "
                "would carry nothing to repair; nothing was dispatched and no "
                "re-dispatch was spent",
            )
        repair_dir = self._state(job.run).home / "repair" / job.id
        repair_dir.mkdir(parents=True, exist_ok=True)
        files: dict[str, Path] = {}
        for member, member_lines in routed.items():
            path = repair_dir / f"{member}.txt"
            path.write_text("\n".join(member_lines) + "\n", encoding="utf-8")
            files[member] = path
        return files

    def _split_findings(
        self, job, findings: Path, step, root: Path, *, unread: frozenset[str] = frozenset()
    ) -> tuple[list[str], dict[str, Path]]:
        """A fan-out repair goes to the members its findings name, each with its own lines.

        A member is named by the artifact path of a finding line -- its own slice in
        the stage's slice directory -- see _finding_owners. If any line that counts
        toward the gate's failure names no member (a manifest.json finding, say, or
        one against 01-world-model.json, which no dispatchable stage writes), the
        repair is not started at all: re-dispatching the members cannot clear that
        line, so the gate would fail on it again and the run's one repair would be
        gone without the line ever being shown. The stop says how many such lines
        there are, quotes the first few, writes all of them to
        repair/<job id>/unrouted.txt, and leaves the repair unspent. A `[waived] `
        line does not count toward the exit code, so it never blocks the repair.
        `findings` is the file _recheck just wrote, not the first failure's, so a fix
        or waiver made after an earlier stop is already reflected in it.

        `unread` names the members whose calibration verdict calibrate could not
        write (_unread_instances): a line on such a verdict goes to that member,
        beside the lines on its own files.
        """
        try:
            lines = findings.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise _Stop(HALTED, f"cannot read the findings to repair from: {exc}") from exc
        members = step.members_done + step.members_todo
        routed: dict[str, list[str]] = {}
        unrouted: list[str] = []
        for line in lines:
            if not line.strip() or line.startswith("[waived] "):
                continue
            owners = _finding_owners(line, root, members)
            if not owners and (verdict := _calibration_verdict_id(line, root)) in unread:
                owners = [verdict]
            if not owners:
                unrouted.append(line)
            for owner in owners:
                routed.setdefault(owner, []).append(line)
        repair_dir = self._state(job.run).home / "repair" / job.id
        if unrouted:
            repair_dir.mkdir(parents=True, exist_ok=True)
            listing = repair_dir / "unrouted.txt"
            listing.write_text("\n".join(unrouted) + "\n", encoding="utf-8")
            shown = "; ".join(unrouted[:_UNROUTED_SHOWN])
            more = len(unrouted) - _UNROUTED_SHOWN
            tail = f"; and {more} more" if more > 0 else ""
            raise _Stop(
                FAILED,
                f"{len(unrouted)} finding line(s) name no member of this fan-out, so no "
                "member can be repaired with them and the repair was not started: the "
                "run's one repair was not spent. Fix the upstream artifact or `waive` "
                "them, then Repair again: it re-runs the step's checks first, so it "
                f"sees the change (all are listed in {listing}): {shown}{tail}",
                spent=False,
            )
        out: dict[str, Path] = {}
        repair_dir.mkdir(parents=True, exist_ok=True)
        for member, member_lines in routed.items():
            path = repair_dir / f"{member}.txt"
            path.write_text("\n".join(member_lines) + "\n", encoding="utf-8")
            out[member] = path
        return sorted(out), out

    def _decide(self, job, run, note: str) -> None:
        self._gate(job, ["decide", "--run", str(run.root), "--note", note], "decide")

    def _cli(self, job: Job, args: list[str], label: str) -> tuple[int, str]:
        state = self._state(job.run)
        log = state.logs_dir / job.id / f"{len(job.entries):03d}-{label.replace(' ', '_')}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        entry = Entry(label, log=str(log))
        job.entries.append(entry)
        self._persist(job)
        # bandit B603 -- argv is a list, never a shell string: rubrica_argv is this
        # interpreter running rubrica.cli, and args are subcommand flags the console built.
        proc = subprocess.Popen(  # nosec B603
            [*self.rubrica_argv, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        self._track(job, proc)
        try:
            out, err = proc.communicate()
        finally:
            self._untrack(job, proc)
        log.write_text(f"$ rubrica {' '.join(args)}\n{out}{err}", encoding="utf-8")
        entry.exit = proc.returncode
        # A default _gate refines; a bare _cli caller (the check-skills preflight)
        # would otherwise leave the entry reading "running" forever.
        entry.status = {CLEAN: SUCCEEDED, FINDINGS: FAILED}.get(proc.returncode, HALTED)
        return proc.returncode, out

    def _gate(
        self,
        job: Job,
        args: list[str],
        label: str,
        *,
        repairable: bool = True,
        leave: Container[str] = frozenset(),
        go_on: bool = False,
        cause: Sequence[str] = (),
    ) -> str:
        """Run one CLI command; turn its exit code into continue / findings / halt.

        `leave` holds finding lines a later step acts on, so they do not fail this
        one (pipeline.failing_calibration_lines), or that a later command reports
        with more context (_VerdictLines). A check-refs or a smoke also leaves the
        lines gate 4 is held to, read once the command has run (_with_gate_4_lines).
        With `go_on`, an exit 1 is no failure at all: calibrate's lines are a
        follow-up's (B9a). Either way the lines stay in the command's log.

        `cause` holds lines an earlier command printed that name why this one
        has findings (_calibrate). On a failure they go into the findings file
        after the open lines, and they are not counted in the message.
        """
        code, out = self._cli(job, args, label)
        entry = job.entries[-1]
        if job.id in self._cancel:
            entry.status = CANCELLED
            raise _Stop(CANCELLED, "cancelled")
        if code == CLEAN or (code == FINDINGS and go_on):
            entry.status = SUCCEEDED
            self._persist(job)
            return out
        if code == FINDINGS:
            lines = [ln for ln in out.splitlines() if ln.strip()]
            accepted = set(self._state(job.run).data["accepted_findings"])
            leave = _with_gate_4_lines(self.run_paths(job.run), args[0], leave)
            open_lines = [
                ln
                for ln in lines
                if ln not in accepted and ln not in leave and not ln.startswith("[waived] ")
            ]
            if not open_lines:
                # Every finding is one a human already accepted (or waived): the gate
                # is as clean as the human ruled it, and the log still shows them.
                entry.status = SUCCEEDED
                self._persist(job)
                return out
            findings = Path(entry.log).with_suffix(".findings.txt")
            findings.write_text("\n".join([*open_lines, *cause]) + "\n", encoding="utf-8")
            job.findings_file = str(findings)
            entry.status = FAILED
            self._persist(job)
            tail = "" if repairable else " (a report, not repairable by re-dispatch)"
            raise _Stop(FAILED, f"{label} reported {len(open_lines)} finding(s){tail}")
        entry.status = HALTED
        self._persist(job)
        raise _Stop(
            HALTED,
            f"{label} exited {code}: the run or harness needs a human, "
            "and a re-dispatch cannot help",
        )

    def _dispatch_members(
        self,
        job: Job,
        run: RunPaths,
        stage: str,
        ids: list[str | None],
        opts: Options,
        *,
        findings: Path | None = None,
        per_member: dict[str, Path] | None = None,
        reseed: bool = False,
        reject: list[str] | None = None,
        fix: bool = False,
    ) -> list[Member]:
        """Dispatch `stage` for each of `ids` at once. -> this dispatch's members, in `ids` order.

        `fix` sets RUBRICA_FIX for each, as `reseed` sets RUBRICA_RESEED: the
        fix step's instantiate (dispatch.env_for). A member that did not finish
        is HALTED; the caller reads which.
        """
        if not ids:
            return []
        state = self._state(job.run)
        # Read once per fan-out, so a fan-out's members all use one set; a change in
        # Settings applies from the next step.
        creds_env = self._creds().env()
        threads = []
        # This fan-out's own members. A chain is one job, so job.members also holds
        # every earlier step's members; fail-fast must judge only this fan-out's, or
        # one earlier success keeps every later fan-out from ever stopping early.
        keys: list[str] = []
        for member_id in ids:
            with self._lock:
                key = self._member_key(job, stage, member_id)
                # "#" becomes "." in the file name so the name stays one plain token.
                name = key.replace(":", "-").replace("#", ".")
                log = state.logs_dir / job.id / f"{name}.log"
                member = Member(id=key, log=str(log))
                job.members[key] = member
            log.parent.mkdir(parents=True, exist_ok=True)
            keys.append(key)
            env = dispatch.env_for(
                credentials=creds_env,
                lab=self.lab,
                model=opts.model,
                effort=opts.effort,
                budget=opts.budget,
                findings_file=(per_member or {}).get(member_id) or findings,
                reseed=reseed,
                reject=reject,
                fix=fix,
            )
            if env.get("RUBRICA_SKILLS_DIR"):
                # Pinned to the folder the preflight checked, as an absolute path,
                # so a relative value cannot mean one folder here and another in
                # the script (a relative value resolves against each process's own
                # working folder).
                env["RUBRICA_SKILLS_DIR"] = str(self.skills_dir)
            argv = [self.bash or "bash", str(self.dispatch_script), stage, str(run.root)]
            if member_id:
                argv.append(member_id)
            t = threading.Thread(
                target=self._member, args=(job, member, argv, env, keys), daemon=True
            )
            threads.append(t)
        self._persist(job)
        # Join every thread that did start even if a later start raises, so no member
        # thread is still writing its status when `_save_final` closes the rest.
        started = []
        try:
            for t in threads:
                t.start()
                started.append(t)
        finally:
            for t in started:
                t.join()
        # Before any stop below: a member that ran may have left output on disk even
        # when the fan-out then halts or is cancelled, and a later Run resuming the
        # rest is held to what this one ran with (T-228). Saved only once a process
        # ran, so a fan-out the console failed before any start leaves no claim.
        if any(job.members[k].exit is not None for k in keys):
            with self._lock:
                state.data["dispatched"][stage] = {"model": opts.model, "effort": opts.effort}
                state.save()
            self._note_skill(job, stage, keys)
        # Before fail-fast and the gates: a member the console itself failed has no
        # output for a gate to judge, and the gates would blame the stage for it --
        # spending the run's one repair on a stage that was never at fault. The job
        # halts here, before any gate runs, and its message names the console error.
        broken = [
            job.members[k]
            for k in keys
            if job.members[k].status == HALTED and job.members[k].error.startswith(_CONSOLE_ERROR)
        ]
        if broken:
            self._failfast.pop(job.id, None)
            raise _Stop(
                HALTED,
                f"{len(broken)} {stage} dispatch(es) did not finish because the console "
                f"failed, not the stage; no gate was run: {broken[0].error}",
            )
        if job.id in self._failfast:
            raise _Stop(HALTED, self._failfast.pop(job.id))
        if job.id in self._cancel:
            raise _Stop(CANCELLED, "cancelled")
        # This dispatch's own members only: an earlier round's halted `score` is
        # still in job.members and says nothing about this one.
        failed = [job.members[k] for k in keys if job.members[k].status == HALTED]
        if any(m.exit == USAGE for m in failed):
            raise _Stop(HALTED, f"{stage}: the dispatch script refused (exit 2); see its log")
        if failed:
            # A member that did not finish leaves its slice missing; the gates below
            # will name it, and running the step again resumes only the missing ones.
            job.message = f"{len(failed)} {stage} dispatch(es) did not finish"
        self._persist(job)
        return [job.members[k] for k in keys]

    def _note_skill(self, job: Job, stage: str, keys: list[str]) -> None:
        """Keep the SKILL.md path this fan-out's dispatches said they prompted from.

        Read off each member's closing summary. Two different paths in one
        fan-out cannot both be described by the one digest `manifest.stages`
        holds per stage, so that halts rather than recording either.
        """
        seen: set[str] = set()
        for key in keys:
            member = job.members.get(key)
            if member is None:
                continue
            path = _skill_from_log(Path(member.log))
            if path:
                seen.add(path)
        if len(seen) > 1:
            raise _Stop(
                HALTED,
                f"{stage}: its dispatches prompted from different skill files "
                f"({', '.join(sorted(seen))}); one recorded digest cannot describe them",
            )
        with self._lock:
            state = self._state(job.run)
            if seen:
                state.data["skills"][stage] = seen.pop()
            # The file record-stage will hash, hashed now: a later dispatch of this
            # stage's members must find the same bytes there (T-228).
            skill = self._skill_used(job.run, stage)
            try:
                state.data["skill_digests"][stage] = _digest(skill)
            except OSError:
                # Unreadable now: a later resume is refused as unknown, never let
                # through on a digest nobody took.
                state.data["skill_digests"].pop(stage, None)
            state.save()

    def _skill_used(self, name: str, stage: str) -> Path:
        """The SKILL.md `record-stage` should hash for `stage` in run `name`.

        The path the dispatch itself reported when there is one. The fallback is
        `skills_dir`, resolved by the script's own rule (`RUBRICA_SKILLS_DIR`, else
        the script checkout's folder), so a dispatch that printed no summary line
        is still hashed against its own skill files and not the installed package's.
        """
        reported = self._state(name).data["skills"].get(stage)
        if reported:
            return Path(reported)
        return self.skills_dir / f"{skills.SKILL_PREFIX}{stage}" / "SKILL.md"

    @staticmethod
    def _member_key(job: Job, stage: str, member_id: str | None) -> str:
        """A key no earlier dispatch in this job holds.

        A chain crossing rounds dispatches `score` (no member id) once a round, and a
        re-seed can dispatch one instance twice. Keyed on the stage and slice alone,
        the later dispatch replaced the earlier's record and overwrote its log, so the
        job showed one dispatch and half the spend. The first dispatch keeps the plain
        key (`score`, `propose:r1-b01`); a repeat gets `#N` on the stage part
        (`score#2`, `instantiate#2:S01`), so the slice id after the colon -- which the
        page matches fan-out squares on -- is unchanged.
        """
        n = 1
        while True:
            head = stage if n == 1 else f"{stage}#{n}"
            key = f"{head}:{member_id}" if member_id else head
            if key not in job.members:
                return key
            n += 1

    def _member(
        self, job: Job, member: Member, argv: list[str], env: dict, keys: list[str]
    ) -> None:
        with self._sem:
            if job.id in self._cancel:
                member.status = CANCELLED
                return
            # This runs on the member's own thread, so nothing above it catches a raise.
            # Unguarded, a failed save, log open or process start killed the thread with
            # the member RUNNING, skipped fail-fast, and `_dispatch_members` -- counting
            # only HALTED members -- let the gates blame the stage's missing output,
            # which could spend the run's one repair on a stage that was never at fault.
            try:
                self._run_member(job, member, argv, env)
            except Exception as exc:
                member.status = HALTED
                member.error = _console_error(exc)
            # Said on the member rather than the job's message, which the job's own
            # thread owns. The status is already set in memory, and the job's next
            # save writes it.
            member.error = _with_note(member.error, self._save(job, "its record"))
            self._maybe_fail_fast(job, keys)

    def _run_member(self, job: Job, member: Member, argv: list[str], env: dict) -> None:
        member.status = RUNNING
        self._persist(job)
        proc: subprocess.Popen | None = None
        try:
            with open(member.log, "w", encoding="utf-8") as fh:
                # bandit B603 -- argv is a list, never a shell string: bash, the
                # dispatch script, and a stage name, run root and slice id, each one
                # argument, so a run path with spaces or metacharacters stays inert.
                proc = subprocess.Popen(  # nosec B603
                    argv,
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    cwd=str(dispatch.repo_root()),
                    env=env,
                    start_new_session=True,
                )
                self._track(job, proc)
                while proc.poll() is None:
                    self._refresh(member)
                    time.sleep(0.5)
        except BaseException:
            # A raise while the dispatch is still going (a log read, say) would leave
            # it running with nobody watching or able to cancel it, so it is stopped.
            if proc is not None and proc.poll() is None:
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGTERM)
            raise
        finally:
            if proc is not None:
                self._untrack(job, proc)
        member.exit = proc.returncode
        self._refresh(member)
        if job.id in self._cancel:
            member.status = CANCELLED
        else:
            member.status = SUCCEEDED if proc.returncode == 0 else HALTED

    def _maybe_fail_fast(self, job: Job, keys: list[str]) -> None:
        """Stop a fan-out whose first dispatches all failed without spending anything.

        Measured: with the gateway refusing every call, a 114-member extract ran 102
        failures at three minutes of retries each before the job ended. Failures
        that cost nothing are failures to *reach* the model -- credentials, gateway,
        model id -- and every remaining member would fail the same way. A member
        that spent money and then failed is a different case and does not count.

        Only `keys`, the current fan-out's members, are judged: inside "Run to next
        gate" an earlier step's successes say nothing about whether this one can
        reach the model.
        """
        with self._lock:
            if job.id in self._cancel:
                return
            mine = [job.members[k] for k in keys if k in job.members]
            ended = [m for m in mine if m.status in (SUCCEEDED, HALTED)]
            if len(ended) < _FAIL_FAST_AFTER or any(m.status == SUCCEEDED for m in ended):
                return
            if any((m.cost or 0) > 0 for m in ended):
                return
            reason = next((m.error for m in ended if m.error), "") or "see a member's log"
            self._failfast[job.id] = (
                f"stopped after the first {len(ended)} dispatches all failed before reaching "
                f"the model: {reason}"
            )
        self.cancel(job.id)

    def _refresh(self, member: Member) -> None:
        progress = dispatch.read_progress(Path(member.log))
        member.turns, member.last = progress.turns, progress.last
        if progress.error:
            member.error = progress.error
        if progress.cost is not None:
            member.cost = progress.cost

    def _track(self, job: Job, proc: subprocess.Popen) -> None:
        # A cancel can land between a caller's unlocked "cancelled?" check and this
        # call: `cancel()` then copies `_procs` before `proc` is in it, so nothing
        # would ever kill it. Measured: such a dispatch ran its full sleep, exited 0
        # and was shown as "cancelled". Adding and re-checking under the same lock
        # `cancel()` sets the flag and copies under closes the gap -- either its copy
        # holds `proc`, or this check sees the flag.
        with self._lock:
            self._procs.setdefault(job.id, set()).add(proc)
            cancelled = job.id in self._cancel
        if cancelled:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGTERM)

    def _untrack(self, job: Job, proc: subprocess.Popen) -> None:
        with self._lock:
            self._procs.get(job.id, set()).discard(proc)

    # -- human actions -------------------------------------------------------

    def _human_job(self, name: str, title: str) -> Job:
        step = pipeline.Step("human", title, pipeline.GATE)
        job = self._new_job(name, step, self.defaults)
        job.status, job.started = RUNNING, time.time()
        return job

    def _finish(self, job: Job, status: str, message: str = "") -> Job:
        # The in-memory status is what unlocks the run (`active_job` reads it), so it
        # is set before the save: a save that raised here once left the job "running"
        # and every later action on the run refused until a console restart. A failed
        # save is said in the message instead; the stale record on disk reads as
        # interrupted after a restart, which is what it then is.
        job.status, job.message, job.ended = status, message, time.time()
        self._save_final(job)
        return job

    def _save(self, job: Job, what: str) -> str | None:
        """Save `job`'s record; return the could-not-save note on a failure, never raise.

        Used where a job or member has already ended: its status is set in memory,
        which is what unlocks the run, and a raise here would kill a worker thread for
        nothing. The caller says the note on the field its own thread owns.
        """
        try:
            self._persist(job)
        except Exception as exc:
            return _could_not_save(what, exc)
        return None

    def _save_final(self, job: Job) -> None:
        """Save an ended job's record; a failure is said in its message, never raised.

        The one closing save for `_finish`, `_execute` and `_execute_chain`. The caller
        has already set the final status and `ended` in memory, which is what unlocks
        the run; a raise here would kill a worker thread for nothing.
        """
        # A job that succeeded but left an entry open ended that entry by some path
        # that never set it (a raise between append and status), so it reads HALTED.
        # Members the same: every thread `_dispatch_members` started has been joined
        # by now, so one still open never started and will never close itself.
        _close_open(job)
        job.message = _with_note(job.message, self._save(job, "this job's record"))

    def _human(self, name: str, title: str, commands: list[list[str]]) -> Job:
        """Run a human's action synchronously: a few quick CLI calls, no model."""
        job = self._human_job(name, title)
        try:
            for args in commands:
                self._gate(job, args, args[0], repairable=False)
        except _Stop as stop:
            return self._finish(job, stop.status, stop.message)
        except Exception as exc:  # a console bug must not leave a job "running"
            # Returned, not re-raised, as `_execute` does: the UI then shows the
            # message on the job instead of a bare 500.
            return self._finish(job, HALTED, _console_error(exc))
        return self._finish(job, SUCCEEDED, title)

    @staticmethod
    def _note(note: str) -> str:
        # server.py's `_text` already refuses a non-string note; checked here too
        # so a caller that skips it gets a refusal, not `.split()`'s AttributeError.
        if note is not None and not isinstance(note, str):
            raise ConsoleError(f"note is {json_type_words(note)}, not a string")
        text = " ".join((note or "").split())
        if not text:
            raise ConsoleError("a note is required: it is what decisions.md records")
        return text

    def approve_gate(self, name: str, gate: int, note: str) -> Job:
        text = self._note(note)
        all_steps = self.steps(name)
        step = pipeline.find(all_steps, f"gate-{gate}")
        if step is None:
            raise ConsoleError(f"this run has no gate {gate}")
        if step.status != pipeline.READY:
            raise ConsoleError(f"gate {gate} is not the next thing to do in this run")
        run = self.run_paths(name)
        # Gate 4 is held to the findings every check-refs and smoke before it
        # left through, and none can be waived: each is ruled, or the run fixed.
        if gate == 4 and pipeline.gate_4_open(run):
            raise ConsoleError("gate 4 has open findings: run rubrica check-refs to list them")
        rid = ["--run", str(run.root)]
        commands: list[list[str]] = []
        skipped: list[str] = []
        if gate == 0:
            # Gate 0's approval is what admits the inputs: intake reads the sealed
            # triage record and mints the manifest. Then the triage passes, which
            # could not be recorded before a manifest existed, are recorded.
            commands.append(["intake", *rid])
            used = self._state(name).data["used"]
            for stage in ("triage-objective", "triage-rule", "triage-audit"):
                if stage not in used:
                    # `used` holds only what a real dispatch ran with; recording a
                    # guess would put a model no member ran with in manifest.stages.
                    skipped.append(stage)
                else:
                    skill = self._skill_used(name, stage)
                    commands.append(
                        [
                            "record-stage",
                            *rid,
                            "--stage",
                            stage,
                            "--model",
                            used[stage]["model"],
                            "--effort",
                            used[stage]["effort"],
                            "--skill",
                            str(skill),
                        ]
                    )
        commands.append(["decide", *rid, "--note", f"human gate {gate} (console): {text}"])
        job = self._human(name, f"Approve gate {gate}", commands)
        if skipped and job.status == SUCCEEDED:
            job.message += "; " + "; ".join(
                f"{stage} was not recorded in manifest.stages: the model and effort its "
                "dispatch ran with are unknown"
                for stage in skipped
            )
            self._save_final(job)
        return job

    def gate_feedback(self, name: str, gate: int, note: str) -> Job:
        """Record a human's comments on a gate without approving it.

        Worded so `pipeline._GATE_LINE` cannot read it as the approval: that
        pattern wants `gate N` straight after the timestamp, and this line starts
        with `console:`. No stage reads decisions.md, so this reaches the record
        and the next human, never a dispatch -- the one channel between stages is
        an artifact, and a reviewer's prose is not one.
        """
        text = self._note(note)
        if gate not in brief.GATES:
            raise ConsoleError("a gate is 0, 1, 2, 3 or 4")
        run = self.run_paths(name)
        return self._human(
            name,
            f"Feedback on gate {gate}",
            [
                [
                    "decide",
                    "--run",
                    str(run.root),
                    "--note",
                    f"console: feedback on gate {gate}, not approved: {text}",
                ]
            ],
        )

    def gate_history(self, name: str, gate: int) -> list[str]:
        """Every decisions.md line about this gate: approvals and feedback alike."""
        run = self.run_paths(name)
        # Through pipeline's reader, so a non-UTF-8 byte in this hand-edited file
        # is replaced here exactly as it is for approved_gates (T-81).
        lines = pipeline.decision_lines(run)
        pattern = re.compile(rf"\bgate {gate}\b", re.IGNORECASE)
        return [ln[2:] if ln.startswith("- ") else ln for ln in lines if pattern.search(ln)]

    def accept(self, name: str, step_id: str, note: str) -> Job:
        text = self._note(note)
        step = pipeline.find(self.steps(name), step_id)
        if step is None:
            raise ConsoleError(f"no step {step_id} in this run")
        # Accepted, a held step would read as done once its reason is cleared,
        # whatever it then has to do.
        if step.held:
            raise ConsoleError(_held(step))
        # An accepted step reads as done, and gate 4 has no later stage to prove it
        # passed: only a human's line does, Approve's after its open-findings guard,
        # or one a person writes with rubrica decide (pipeline.approved_gates).
        if step.kind == pipeline.GATE and step.gate == 4:
            raise ConsoleError(
                "gate 4 passes only through Approve, which checks its open findings, or a "
                '"human gate 4: <note>" line in decisions.md, written with rubrica decide'
            )
        # Accepted, the task-defects step would read as done with a ruled task still in
        # the dataset, and none of gate 4's findings names a case of a rejected task.
        if any(op["op"] == _REMOVE_TASK_DEFECTS for op in step.recipe):
            raise ConsoleError(
                "the task-defects step is done only when its removal, emit and smoke have "
                "run; to keep a task that is still active, rule its cause again with "
                "rubrica rule"
            )
        state = self._state(name)
        lines: list[str] = []
        findings = state.data["failed"].get(step_id)
        if findings:
            try:
                lines = Path(findings).read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
        elif step.done_on_disk:
            raise ConsoleError("this step is done and has no open findings to accept")
        run = self.run_paths(name)
        what = (
            f"{len(lines)} finding(s)"
            if lines
            else f"{len(step.members_todo)} unfinished member(s)"
        )
        job = self._human(
            name,
            f"Accept {step.title} as it stands",
            [
                [
                    "decide",
                    "--run",
                    str(run.root),
                    "--note",
                    f"console: accepted {step_id} with {what} and continued: {text}",
                ]
            ],
        )
        if job.status == SUCCEEDED:
            with self._lock:
                state.data["failed"].pop(step_id, None)
                state.data["accepted_findings"] = sorted(
                    set(state.data["accepted_findings"]) | {ln for ln in lines if ln.strip()}
                )
                if not step.done_on_disk:
                    state.data["accepted"] = sorted(set(state.data["accepted"]) | {step_id})
                state.save()
        return job

    def stop_rounds(self, name: str, note: str) -> Job:
        text = self._note(note)
        all_steps = self.steps(name)
        rounds = [
            s.round
            for s in all_steps
            if s.round and s.id.endswith("/score-seal") and s.status == pipeline.DONE
        ]
        if not rounds:
            raise ConsoleError("no round has finished yet, so there is no round to stop after")
        run = self.run_paths(name)
        return self._human(
            name,
            "Stop the round loop",
            [
                [
                    "decide",
                    "--run",
                    str(run.root),
                    "--note",
                    f"round loop stopped after round {max(rounds)} (console): {text}",
                ]
            ],
        )

    def decide(self, name: str, note: str) -> Job:
        run = self.run_paths(name)
        return self._human(
            name,
            "Record a decision",
            [["decide", "--run", str(run.root), "--note", self._note(note)]],
        )

    def waive(self, name: str, check: str, subject: str, remedy: str, reason: str) -> Job:
        run = self.run_paths(name)
        return self._human(
            name,
            "Waive a finding",
            [
                [
                    "waive",
                    "--run",
                    str(run.root),
                    "--check",
                    check,
                    "--subject",
                    subject,
                    "--remedy",
                    remedy,
                    "--reason",
                    self._note(reason),
                ]
            ],
        )

    def rule(
        self, name: str, scenario: str, cause: str, ruling: str, reason: str, remove: bool = False
    ) -> Job:
        """Gate 4: a human's ruling on one cause of a failed run, through `rubrica rule`.

        rule checks the scenario, the cause and the ruling against 07-trials.json
        and refuses what it cannot record (exit 2), so the job halts and nothing is
        added. The reason ends a decisions.md line, so it is one line here, as a
        waiver's is. With `remove`, rule gets `--remove`: a task_defect that
        removes the task with no fix. rule refuses it on any other ruling.
        """
        run = self.run_paths(name)
        return self._human(
            name,
            f"Rule {scenario} {cause}",
            [
                [
                    "rule",
                    "--run",
                    str(run.root),
                    "--scenario",
                    scenario,
                    "--cause",
                    cause,
                    "--ruling",
                    ruling,
                    "--reason",
                    self._note(reason),
                    *(["--remove"] if remove else []),
                ]
            ],
        )

    def set_limit(self, name: str, limits: dict[str, int], reason: str) -> Job:
        run = self.run_paths(name)
        args = ["set-limit", "--run", str(run.root), "--reason", self._note(reason)]
        flags = {
            "max_rounds": "--max-rounds",
            "max_scenarios": "--max-scenarios",
            "max_scenario_part_bytes": "--max-scenario-part-bytes",
        }
        given: list[str] = []
        for key, value in limits.items():
            if key not in flags:
                raise ConsoleError(f"unknown limit {key}")
            given += [flags[key], _whole_positive(key, value)]
        # Checked on what was given, not on len(args): that test compared against 6
        # while args starts at 5 and grows by 2, so it never fired and an empty form
        # became a halted "needs a human" job in the run's history instead of this.
        if not given:
            raise ConsoleError("no limit given")
        args += given
        return self._human(name, "Change a limit", [args])

    def delete_run(self, name: str, confirm: str) -> None:
        """Remove a run's directory and what this console kept about it.

        Not undoable, and a run holds model output that cost money, so the caller
        must send the run's name back as `confirm` -- a stray POST, or a click on
        the wrong card, deletes nothing. A run with a job still going is refused
        rather than cancelled: deleting the files under a live dispatch would leave
        it writing into a directory that no longer exists.
        """
        run = self.run_paths(name)
        if confirm != name:
            raise ConsoleError("type the run's name to confirm deleting it")
        # run_paths refuses `/` and dot-names; this also refuses a symlinked run,
        # whose rmtree would follow it to wherever it points.
        root = Path(os.path.abspath(run.root))
        if root.is_symlink() or root.parent != self.runs_dir:
            raise ConsoleError(f"{name} is not a run directory inside {self.runs_dir}")
        with self._lock:
            if self.active_job(name) is not None:
                raise ConsoleError("a job is still running on this run; cancel it first")
            shutil.rmtree(root)
            # The console's own records go too, or a new run that reused the name
            # would inherit this one's ledger, failures and spend.
            shutil.rmtree(self.lab / "console" / name, ignore_errors=True)
            self._states.pop(name, None)
            for job_id in [j for j, job in self._jobs.items() if job.run == name]:
                del self._jobs[job_id]

    def create_run(self, spec: dict) -> tuple[str | None, Job | None, str]:
        """Mint a run with `survey`. Returns (run name, job, output).

        One way in: the human names files and folders as a seed, and triage
        chooses among them at gate 0. Each seed is one `--corpus`, which survey
        takes as a folder to walk or a file to catalogue as named. `intake
        --input`, which skips triage and gate 0, is left to the CLI.
        """
        # Every field is checked by type before anything is created. POST /api/runs
        # hands this the raw body, and `x or default` here once turned a number
        # target into a 500, a string corpus into one seed per letter, and a
        # malformed selection into a spec.json that broke the form filled from it.
        mode = _spec_text(spec, "mode") or "survey"
        target = _spec_text(spec, "target_name")
        interface = _spec_text(spec, "target_interface")
        objective = _spec_text(spec, "objective") or "breadth"
        notes = {key: _spec_text(spec, key) for key in ("objective_note", "scope_note")}
        corpus = _spec_paths(spec, "corpus")
        excludes = _spec_paths(spec, "exclude")
        more_paths = {
            key: _spec_paths(spec, key) for key in ("extra_exclude", "seed_files", "inputs")
        }
        selection = spec.get("selection")
        if blank(selection):
            selection = None
        elif not _selection(selection):
            raise ConsoleError(
                f"selection is {json_type_words(selection)} that is not a picker selection: "
                "an object of exactly include and exclude (lists of paths) and "
                "dirs (an object of path to true)"
            )
        limits = {
            key: _whole_positive(key, spec[key])
            for key in ("max_rounds", "max_scenarios")
            if not blank(spec.get(key))
        }
        if not target or not interface:
            raise ConsoleError("a target name and interface are required")
        if mode != "survey":
            raise ConsoleError("the console starts every run with survey; use the CLI for intake")
        if objective not in _OBJECTIVES:
            raise ConsoleError(
                f"objective must be one of {', '.join(_OBJECTIVES)}, not {objective!r}"
            )
        if not corpus:
            raise ConsoleError("pick at least one file or folder")
        # A seed that is the credentials file, or any folder above it (~/.config,
        # ~/.config/rubrica, $HOME, /), would let survey catalogue the file as a
        # candidate that can reach a model dispatch. Refusing is chosen over a
        # silent `--exclude`: an exclude glob is matched by survey against its own
        # relative paths, so its exactness depends on code outside this check, and a
        # human who picked ~/.config should learn why rather than find one file
        # quietly missing. Both sides are resolved, so a symlink to the file or to
        # any of its folders is caught too.
        secret = self.credentials.path.expanduser().resolve()
        for c in corpus:
            seed = Path(c).expanduser().resolve()
            if seed == secret or seed in secret.parents:
                raise ConsoleError(
                    f"{c} is or contains the console's credentials file, which a run "
                    "cannot read; pick a folder that does not contain it"
                )
        args: list[str] = [
            "survey",
            "--runs-dir",
            str(self.runs_dir),
            "--target-name",
            target,
            "--target-interface",
            interface,
            "--objective",
            objective,
        ]
        for c in corpus:
            args += ["--corpus", c]
        for g in excludes:
            args += ["--exclude", g]
        for key, note in notes.items():
            if note:
                args += [f"--{key.replace('_', '-')}", note]
        for key, value in limits.items():
            args += [f"--{key.replace('_', '-')}", value]
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        # bandit B603 -- the same list-form `rubrica` call as _cli; the user's target
        # name and input paths arrive as single arguments, never through a shell.
        proc = subprocess.run(  # nosec B603
            [*self.rubrica_argv, *args], capture_output=True, text=True
        )
        output = proc.stdout + proc.stderr
        if proc.returncode != CLEAN:
            raise ConsoleError(f"{mode} exited {proc.returncode}: {output.strip()}")
        printed = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        name = Path(printed[-1]).name if printed else None
        if name:
            # Kept beside the run's console records, so the same inputs can be run
            # again later without picking them again. Outside the run, like every
            # console record: the run's own contract says nothing of the console.
            # What is saved is the checked values, not the request body: the raw body
            # once stored nulls and untrimmed text, so run_spec warned "ignored" on
            # every read and the form came back with " toy ". Keys are drawn from
            # _SPEC_SHAPES, the shape run_spec checks on load, so a key create_run
            # does not know is never saved, and a blank value is left out.
            checked = {
                "mode": mode,
                "target_name": target,
                "target_interface": interface,
                "objective": objective,
                **notes,
                "corpus": corpus,
                "exclude": excludes,
                **more_paths,
                # A number, as a derived spec carries it; `limits` holds the digits
                # the command line is given.
                **{key: int(value) for key, value in limits.items()},
                "selection": selection,
            }
            keep = {
                key: checked[key]
                for key in _SPEC_SHAPES
                if not blank(checked.get(key)) and checked.get(key) != []
            }
            state = self._state(name)
            # Atomic, so a crash mid-write cannot leave a cut-short file that
            # run_spec would silently pass over for the derived spec.
            write_json(state.home / "spec.json", keep)
        return name, None, output

    def run_spec(self, name: str) -> dict:
        """What a run was made from, so a new run can start from the same inputs.

        The console's own record when it created the run -- which keeps the picker
        selection exactly, exclusions included. Otherwise it is read back from the
        run: a survey run's catalogue names its corpus roots and exclusion globs,
        and a hand-picked run's manifest names each input's source path. That
        derived form has no picker selection, only what the command was given.
        """
        run = self.run_paths(name)
        stored = self._state(name).home / "spec.json"
        stored_spec = pipeline._quietly(stored)
        if isinstance(stored_spec, dict):
            # A wrong-typed value is treated as missing: a number `target_name` once
            # reached the run card as is, and a string `exclude` broke the page's
            # `.join` when it filled the new-run form back in.
            for key, ok in _SPEC_SHAPES.items():
                if key in stored_spec and not ok(stored_spec[key]):
                    print(
                        f"console: ignored {key} in {stored}: "
                        f"not the expected shape: {stored_spec[key]!r}",
                        file=sys.stderr,
                    )
                    del stored_spec[key]
            stored_spec["source"] = "console"
            return stored_spec
        spec: dict = {"source": "derived"}
        catalogue = pipeline._quietly(run.catalogue)
        manifest = pipeline._quietly(run.manifest)
        if isinstance(catalogue, dict):
            request = catalogue.get("request") or {}
            policy = catalogue.get("policy") or {}
            target = request.get("target") or {}
            # A root that is only a named file's folder was never walked whole,
            # so the files stand in for it: one root per distinct parent, the
            # way survey added them.
            seeds = [str(p) for p in request.get("seed_files") or []]
            roots = [str(p) for p in request.get("corpus_roots") or []]
            for parent in dict.fromkeys(str(Path(f).parent) for f in seeds):
                if parent in roots:
                    roots.remove(parent)
            spec.update(
                mode="survey",
                corpus=roots + seeds,
                seed_files=seeds,
                exclude=[str(g) for g in policy.get("operator_globs") or []],
                objective=request.get("objective") or "breadth",
                target_name=target.get("name", ""),
                target_interface=target.get("interface", ""),
                **{k: request.get(k) for k in ("objective_note", "scope_note") if request.get(k)},
                **(request.get("limits") or {}),
            )
        elif isinstance(manifest, dict):
            target = manifest.get("target") or {}
            spec.update(
                mode="intake",
                inputs=[
                    str(i["source_path"])
                    for i in manifest.get("inputs") or []
                    if isinstance(i, dict) and i.get("source_path")
                ],
                target_name=target.get("name", ""),
                target_interface=target.get("interface", ""),
                **(manifest.get("limits") or {}),
            )
        else:
            raise ConsoleError("this run records neither a catalogue nor a manifest")
        return spec
