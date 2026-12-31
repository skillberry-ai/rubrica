"""The run, as an ordered list of steps a human can see and the console can run.

A pure function of what is on disk, plus the console's own ledger of what it has
already done (which scenarios it re-seeded, which steps a human accepted with
findings). It reads; it never writes, and it never raises on a run's *content*:
an artifact that cannot be read is treated as absent, because a report that
crashes on a broken run is the least useful reading of it, and the stage whose
output is broken is the one this view has to show as not done.

**This is a second copy of `rb-orchestrate`'s walk (B0-B11), in code, and that
is a cost, not a convenience.** The skill is the thing this project tests; a run
driven from here does not exercise it, and nothing mechanical keeps this order
in step with the skill's prose. `docs/design/limitations.md` records both.
Each step below names the section of the walk it follows, so a reader who changes
the skill can find the line here that has to change with it.

A step's *recipe* is data, not code: a list of operations (`dispatch`, `fanout`,
`cli`, `validate`, `check-refs`, `record`, and a few named special cases) that
`jobs.py` interprets. Keeping it data is what lets the UI show, before anything
runs, exactly which commands a click will execute.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from rubrica import fixes, refs, rulings, summary
from rubrica.artifacts import read_json_or_none
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.paths import RunPaths, is_safe_segment

# The five step kinds. `prompt` and `fanout` call a model; `code` runs a rubrica
# subcommand; `gate` waits for a human; `followup` is gate 3's verdict handling,
# which mixes dispatches and seals.
CODE, PROMPT, FANOUT, GATE, FOLLOWUP = "code", "prompt", "fanout", "gate", "followup"
MODEL_KINDS = frozenset({PROMPT, FANOUT, FOLLOWUP})

DONE, READY, WAITING, FAILED = "done", "ready", "waiting", "failed"

# The reconcile band's single-dispatch passes after the contradiction sweep, in
# the order B3 dispatches them.
_RECONCILE_PASSES = (
    "reconcile-capabilities",
    "reconcile-outcomes",
    "reconcile-entities",
    "reconcile-goals",
    "reconcile-gaps",
    "reconcile-services",
)

# decisions.md lines. Only two forms approve a gate, each ending in its colon:
# `human gate N (console):`, which is what this console writes, and `Gate N:`, what
# a human or `rb-orchestrate` has written by hand in real runs ("Gate 1: user
# approved ..."; `human gate N:` is accepted too). Requiring the colon is what keeps
# free text recorded through "Record a decision" -- "gate 2 not approved: ...",
# "gate 3 is still open" -- from passing a gate, and with it "Run to next gate"
# from going on into paid dispatches. Anchored after the timestamp so a gate
# mentioned mid-sentence ("... Gate 2 passed without review ...") is not read as
# that gate's approval -- a later stage having run is what proves that one, and
# `inferred` says so. Gate 4 has no later stage, so only its line passes it, and
# only a line that starts `human gate 4`: only a human passes gate 4, and a
# `gate 4:` or `Gate 4:` line is what an agent could write in passing.
_GATE_LINE = re.compile(
    r"^- \S+ (?P<human>human )?gate (?P<gate>[0-4])(?P<console> \(console\))?:\s*(?P<note>.*)",
    re.IGNORECASE,
)
# A hand-written line in an approving form can still say no: "Gate 1: changes
# requested ...". The text right after the colon starting with one of these means
# the gate is not passed. Kept short on purpose -- it catches the plain refusals a
# reviewer types, and a longer list of guesses would start matching real approvals.
# The `human gate N (console):` form is exempt: only the Approve button writes it,
# and the click is the approval, so its note is never read as a refusal. Checking
# it made Approve with the gate-3 note "Rejected tests look right, approve" report
# success while the gate stayed open (T-80); feedback that does not approve is
# written as `console: feedback on gate N, not approved: ...`, which never matches.
_GATE_REFUSALS = ("not approved", "rejected", "changes requested", "not passed")
_NO_HOLES_LINE = re.compile(r"^- \S+ round (\d+): no closable holes", re.IGNORECASE)
_STOP_LINE = re.compile(r"^- \S+ round loop stopped after round (\d+)", re.IGNORECASE)


# One plain-English line per step, shown under its title in the UI. Keyed by the
# step id with any `round-N/` prefix removed, so every round shares one line.
SUMMARIES = {
    "triage-slices": (
        "Splits the list of candidate files into small groups so each can be judged on its own."
    ),
    "triage-objective": (
        "Checks whether the files on offer can actually support what this run is trying to test."
    ),
    "triage-rule": (
        "Decides, group by group, which candidate files the run should read and which to leave out."
    ),
    "triage-audit": "Looks at the files that were let in and lists what they still cannot tell us.",
    "triage-seal": "Combines the triage decisions into one record for you to review.",
    "gate-0": "You decide which files the run may read; nothing left out here can be read later.",
    "extract": (
        "Reads each input file and writes down the facts (claims) it states about the system."
    ),
    "reconcile-subjects": "Groups the claims from all inputs by what they talk about.",
    "reconcile-contradict": "Checks each group of claims for places where the inputs disagree.",
    "reconcile-capabilities": "Works out what the system can do, from the claims.",
    "reconcile-outcomes": (
        "Works out what each capability should produce when it succeeds or fails."
    ),
    "reconcile-entities": "Works out what kinds of data the system holds and how they relate.",
    "reconcile-goals": "Works out what the system's users are trying to get done.",
    "reconcile-gaps": "Lists what the inputs leave unclear or never say.",
    "reconcile-services": "Groups the system's tools into the services they belong to.",
    "synthesise-interfaces": (
        "Writes one API description (OpenAPI) for each service, from the grouping."
    ),
    "reconcile-seal": (
        "Puts all the pieces together into one description of the system (the world model)."
    ),
    "gate-1": "You check the description of the system before any tests are planned from it.",
    "propose-batches": (
        "Picks the untested areas this round should cover and splits them into batches."
    ),
    "propose": "Writes test scenarios for each batch of untested areas.",
    "propose-seal": "Collects every batch's scenarios into one list.",
    "score": "Rates the scenarios, marks duplicates and weak ones, and judges what they cover.",
    "propose-seal-2": "Updates the scenario list with the scoring decisions.",
    "score-seal": "Works out how much is covered now and whether another round is needed.",
    "gate-2": "You approve the scenarios before paying for each one to be turned into a test.",
    "instantiate": "Turns each approved scenario into a concrete, runnable test.",
    "challenge": "Has a second model look for problems in each test and say keep, redo or reject.",
    "followup": (
        "Redoes the tests marked for another try and drops the rejected ones; a test "
        "that had its one fix is dropped, not redone."
    ),
    "calibrate": (
        "Checks each artifact test with the target's own rules, in code with no model, "
        "and records whether it passes."
    ),
    "calibrate-followup": (
        "Redoes each test that failed that check, once, and drops a test that fails it "
        "after its one redo or its one fix."
    ),
    "gate-3": "You review which tests were redone or rejected before the suite is built.",
    "emit": "Builds the final test suite from the approved tests.",
    "smoke": "Runs the suite against a few agents to make sure it works end to end.",
    "fix-task-defects": (
        "Gives each test you ruled a task defect its one fix and checks it, then has it "
        "judged and calibrated again, builds the dataset and scores the agents' runs again."
    ),
    "task-defects": (
        "Removes each test ruled a task defect that gets no fix (its fix failed, you "
        "ruled it a task defect again after its fix, or you ruled it to remove), then "
        "builds the dataset and scores the agents' runs again."
    ),
    "gate-4": (
        "You rule on each cause of a failed run: the agent's error, a defect in the test, "
        "or a defect in the target's pack."
    ),
}


@dataclass
class Step:
    id: str
    title: str
    kind: str
    stage: str | None = None
    status: str = WAITING
    # Why the step is in its status, in plain English. Empty when obvious.
    reason: str = ""
    phase: str = ""
    round: int | None = None
    gate: int | None = None
    members_done: list[str] = field(default_factory=list)
    members_todo: list[str] = field(default_factory=list)
    recipe: list[dict] = field(default_factory=list)
    # Facts the UI shows beside a step: a gate's blocking gaps, a round's verdict.
    notes: list[str] = field(default_factory=list)
    done_on_disk: bool = False
    # How many model dispatches a Run sends, for a step whose recipe does not say:
    # the fix step's op reads its tasks when it runs (_fix_dispatches). None for
    # every other step, whose count the page reads off its recipe.
    dispatches: int | None = None
    # True when the step cannot tell what it has to do, and `reason` says why: it
    # waits, whatever the ledger says, and a Run, a Repair or an Accept of it is
    # refused. It holds no later step, so the next one not done is ready. Only the
    # two follow-ups are held, while the fix records cannot be read (FIXES_UNREAD).
    held: bool = False

    @property
    def summary(self) -> str:
        return SUMMARIES.get(self.id.rsplit("/", 1)[-1], "")

    @property
    def calls_model(self) -> bool:
        return self.kind in MODEL_KINDS

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "kind": self.kind,
            "stage": self.stage,
            "status": self.status,
            "reason": self.reason,
            "phase": self.phase,
            "round": self.round,
            "gate": self.gate,
            "members_done": self.members_done,
            "members_todo": self.members_todo,
            "members_total": len(self.members_done) + len(self.members_todo),
            "recipe": self.recipe,
            "notes": self.notes,
            "dispatches": self.dispatches,
            "held": self.held,
            "calls_model": self.calls_model,
        }


@dataclass
class Ledger:
    """What the console itself remembers about a run, beyond what is on disk.

    `reseeded`: scenario ids whose one re-dispatch of instantiate is spent: a
    `re-seed` verdict acted on once (B9's once-only budget; nothing in the verdict
    file says which pass it is), or a failed calibration repaired once (B9a).
    Calibration repair shares this set with re-seed, because the two spend one
    budget: an instance re-seeded by challenge that then fails calibration is
    rejected, not rebuilt again. A fix spends none of it, so a fixed task may have
    no entry here; the follow-ups still give it no second change (_FixWork.passed).
    `failed`: step ids whose latest job ended with findings a human has not yet
    accepted -- shown as failed and not counted as done, even though the stage's
    artifact is on disk, because a stage whose gate is red is not finished.
    `accepted`: step ids a human ruled finished as they stand -- a fan-out whose
    remaining members refused, say. Recorded in decisions.md when it is set.
    """

    reseeded: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)
    accepted: set[str] = field(default_factory=set)


def _quietly(path: Path):
    # Any failure reads as absent here: the console is a report, not a gate.
    return read_json_or_none(path, quiet=True)


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _mtime(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return -1


def _ids(document, key: str, field_name: str = "id") -> list[str]:
    """`document[key][*][field_name]`, keeping only safe, string ids."""
    if not isinstance(document, dict) or not isinstance(document.get(key), list):
        return []
    out = []
    for row in document[key]:
        if isinstance(row, dict):
            value = row.get(field_name)
            if isinstance(value, str) and is_safe_segment(value):
                out.append(value)
    return out


def decision_lines(run: RunPaths) -> list[str]:
    """decisions.md as lines, or [] when it is missing or unreadable.

    The one reader of decisions.md in the console, shared with `jobs.gate_history`
    so the two cannot disagree again (T-81). decisions.md is hand-edited (cf. T-62's
    .gitignore fix), so a line saved as Latin-1 is a real input: a byte that is not
    UTF-8 is replaced rather than failing the read. Failing it made one stray byte
    either drop every recorded approval here or answer 500 from the gate panel.
    """
    try:
        return run.decisions.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def approved_gates(run: RunPaths) -> set[int]:
    gates = set()
    for line in decision_lines(run):
        match = _GATE_LINE.match(line)
        if not match:
            continue
        gate = int(match["gate"])
        if gate == 4 and not match["human"]:
            continue
        if match["console"] or not match["note"].lower().startswith(_GATE_REFUSALS):
            gates.add(gate)
    return gates


def _rounds_marked(run: RunPaths, pattern: re.Pattern) -> set[int]:
    return {int(m.group(1)) for line in decision_lines(run) if (m := pattern.match(line))}


def _non_empty_dir(path: Path) -> bool:
    try:
        return path.is_dir() and any(path.iterdir())
    except OSError:
        return False


def _instance_ids(run: RunPaths) -> list[str]:
    try:
        return [s for s in run.scenario_ids_with_instances() if _non_empty_dir(run.instance_dir(s))]
    except Exception:
        return []


def _emitted(run: RunPaths) -> bool:
    """True when emit has written either of its outputs: a Harbor package or a dataset case.

    Each format carries one binding kind, so a run with only artifact scenarios
    has a dataset and no 06-suite/. Each folder is read on its own, so one that
    cannot be listed does not hide the other.
    """
    for listing in (run.scenario_ids_with_tasks, run.scenario_ids_with_cases):
        try:
            if listing():
                return True
        except Exception:  # nosec B112 -- a folder that cannot be listed must not hide the other
            continue
    return False


# What the smoke step needs from a human, as its reason says. app.js reads the
# reason with these same words.
ROSTER_DUE = "needs an agents roster file"
RUNS_DUE = (
    "needs harness runs: run each case of 06-dataset/ with the harness, then give their "
    "folders here"
)


def smoke_needs_roster(run: RunPaths) -> bool:
    """True when 06-suite/ has a Harbor package, the only part of smoke that runs agents.

    smoke's replay of 06-dataset/ and its trials run no agent, so a run whose only
    output is the dataset needs no roster. A 06-suite/ that cannot be listed counts
    as having a package, so the console asks for a roster as it always did.
    """
    try:
        return bool(run.scenario_ids_with_tasks())
    except Exception:
        return True


def _has_a_case(run: RunPaths) -> bool:
    """True when 06-dataset/ has a case, which smoke replays and scores the trials of.

    A 06-dataset/ that cannot be listed counts as having one, as smoke_needs_roster
    counts a 06-suite/ it cannot list: the step is not read as done on a folder
    that could not be read.
    """
    try:
        return bool(run.scenario_ids_with_cases())
    except Exception:
        return True


def smoke_needs_runs(run: RunPaths) -> bool:
    """True when 06-dataset/ has a case and 07-trials/ holds no trial.

    smoke scores only stored trials, and only `smoke --runs` stores them, so until
    the harness has run the cases and its run folders are given, 07-trials.json
    cannot be written. A 07-trials/ that cannot be listed counts as holding none,
    so the console asks for runs, as it asks for a roster on a 06-suite/ it cannot
    list.
    """
    if not _has_a_case(run):
        return False
    try:
        return not run.stored_trials()
    except Exception:
        return True


def smoke_outputs(run: RunPaths) -> list[Path]:
    """The outputs smoke owes for what emit wrote: the smoke step is done when each exists.

    07-report.json when 06-suite/ has a package (smoke_needs_roster), and
    07-replay.json and 07-trials.json when 06-dataset/ has a case. A run with both
    owes all three; a run with neither owes nothing, and its smoke is never done.
    """
    due = [run.report] if smoke_needs_roster(run) else []
    if _has_a_case(run):
        due += [run.replay_report, run.trials_report]
    return due


def smoke_unwritten(run: RunPaths) -> list[Path]:
    """The outputs in smoke_outputs that are not on disk, in the same order."""
    return [path for path in smoke_outputs(run) if not _exists(path)]


def _scenarios_by_status(run: RunPaths) -> dict[str, str]:
    doc = _quietly(run.scenarios)
    out = {}
    if isinstance(doc, dict) and isinstance(doc.get("scenarios"), list):
        for row in doc["scenarios"]:
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                out[row["id"]] = row.get("status")
    return out


def _verdicts(run: RunPaths, ids: list[str]) -> dict[str, str]:
    out = {}
    for sid in ids:
        doc = _quietly(run.verdict(sid))
        if isinstance(doc, dict) and isinstance(doc.get("verdict"), str):
            out[sid] = doc["verdict"]
    return out


def blocking_gaps(run: RunPaths) -> list[dict]:
    """Gaps whose `blocks` names a stage still to come (B4). Read, never ruled on."""
    world = _quietly(run.world_model)
    if not isinstance(world, dict) or not isinstance(world.get("gaps"), list):
        return []
    return [
        gap
        for gap in world["gaps"]
        if isinstance(gap, dict) and isinstance(gap.get("blocks"), list) and gap["blocks"]
    ]


def _has_artifact_scenario(world, listed) -> bool:
    """True when 02-scenarios.json has an artifact scenario, of any status.

    An artifact scenario is one whose capabilities are all artifact-bound
    (refs.scenario_binding_kind). Gate 3 shows its calibration block by the same
    rule (brief._calibration_lines), so the steps and the brief agree on which
    run calibrates. A tool run has none, so its steps stay the ones it always had.
    """
    if not isinstance(world, dict) or not isinstance(listed, dict):
        return False
    rows = listed.get("scenarios")
    return isinstance(rows, list) and any(
        isinstance(row, dict) and refs.scenario_binding_kind(world, row) == "artifact"
        for row in rows
    )


def _calibration_states(run: RunPaths, world, listed) -> list[refs.CalibrationState] | None:
    """refs.calibration_states, or None when a file it reads cannot be read.

    The one reading of which instances owe a verdict and what state each is in,
    shared with check-refs, `validate --stage calibrate` and dispatch-stage.sh.
    `world` and `listed` are 01-world-model.json and 02-scenarios.json as
    `_quietly` reads them. calibration_states raises on a file that exists and
    cannot be read; here that reads as "not known", and check-refs names the file.
    """
    try:
        return refs.calibration_states(run, world, listed)
    except Exception:  # deliberate: the console is a report, not a gate (see `_quietly`)
        return None


def calibration_ran(run: RunPaths) -> bool:
    """True when 05-calibration/ exists on a run with an artifact scenario.

    check-refs holds each verdict from then on. calibrate writes the folder only
    for an artifact instance (_has_artifact_scenario), so on a tool run the folder
    is hand-made and holds no verdict to keep current: no step calibrates there.
    """
    try:
        made = run.calibration_dir.is_dir()
    except OSError:
        return False
    return made and _has_artifact_scenario(_quietly(run.world_model), _quietly(run.scenarios))


def failing_calibration_lines(run: RunPaths, *, accepted: bool) -> frozenset[str]:
    """check-refs' lines for each current, failing calibration verdict, by challenge verdict.

    B9a: a failing verdict's lines name the instance files calibrate blamed. They
    are a follow-up's to act on, not a defect of whichever step's check-refs
    prints them. The challenge verdict decides which follow-up: `accepted=True`
    gives the lines of the instances whose challenge verdict is `accept`, which
    the calibration follow-up repairs; `accepted=False` gives the others, which
    B9's follow-up acts on. Only the "fail" state counts: a verdict that is out
    of date, missing or malformed, and a stray one, stay findings.

    One line per finding, as check-refs prints it: refs folds a recorded message
    that holds a newline onto one line. Empty on a run with no artifact instance,
    and when the states cannot be read.
    """
    states = _calibration_states(run, _quietly(run.world_model), _quietly(run.scenarios)) or []
    verdicts = _verdicts(run, [state.scenario_id for state in states])
    return frozenset(
        str(finding)
        for state in states
        if state.state == refs.CALIBRATION_FAIL
        and (verdicts.get(state.scenario_id) == "accept") == accepted
        for finding in state.findings
    )


def unwritten_calibrations(run: RunPaths) -> frozenset[str]:
    """The active artifact instances whose calibration verdict is out of date, missing or malformed.

    Read after calibrate has run, each one is an instance calibrate could not
    read. It writes a verdict for every instance whose files it can read, even
    over an old verdict that does not parse, and its own lines name the file it
    could not read. So the instance is what needs repair, and a re-dispatch of
    instantiate for it is the fix (B9a). Only an active artifact instance has a
    state (refs.calibration_states), so a stray verdict, for an unknown or a tool
    scenario's id, is never one of these. Empty when the states cannot be read.

    Empty, too, while 05-calibration/ does not exist. check-refs reports a verdict
    only from then on (refs.check_calibration), and both callers lean on that
    report: _VerdictLines leaves validate's line on such a verdict to check-refs,
    and an instantiate repair takes check-refs' line. A calibrate that could read
    no instance writes no verdict and so no directory, and then validate's lines
    are the only report of the verdicts it owes. calibrate's own lines go into
    the findings file beside them (Jobs._calibrate).
    """
    if not calibration_ran(run):
        return frozenset()
    states = _calibration_states(run, _quietly(run.world_model), _quietly(run.scenarios)) or []
    unwritten = (refs.CALIBRATION_OUT_OF_DATE, refs.CALIBRATION_MISSING, refs.CALIBRATION_MALFORMED)
    return frozenset(state.scenario_id for state in states if state.state in unwritten)


def passing_calibrations(run: RunPaths) -> frozenset[str]:
    """The active artifact instances whose calibration verdict is current and passing.

    Read after calibrate has run, by the calibration follow-up: an instance it
    listed under `recalibrate` that is one of these passes now, so it has
    nothing to redo (B9a). Empty when the states cannot be read.
    """
    states = _calibration_states(run, _quietly(run.world_model), _quietly(run.scenarios)) or []
    return frozenset(s.scenario_id for s in states if s.state == refs.CALIBRATION_PASS)


def unjudged_lines(run: RunPaths, ids: list[str]) -> frozenset[str]:
    """check-refs' line for each of `ids` that has an instance and no challenge verdict.

    Once 05-verdicts/ exists, refs.check_verdicts names each such instance, on
    its folder; that is the one line it gives there. A member the instantiate
    step has just built has no verdict until challenge, the step after it,
    judges it, so the line is challenge's, not the instantiate step's. Empty
    when the verdicts cannot be read.
    """
    folders = {run.instance_dir(sid) for sid in ids}
    try:
        found = refs.check_verdicts(run)
    except Exception:  # deliberate: the console is a report, not a gate (see `_quietly`)
        return frozenset()
    return frozenset(str(finding) for finding in found if finding.artifact in folders)


# The reason of both gate-4 follow-ups, the fix step and the task-defects step, when
# 07-fixes/ cannot be listed, or a fix.json in it cannot be read or is not a fix record
# (rulings.fix_records). Whether a task has had its one fix is then not known, so
# neither which task to fix nor which to remove is. Nor can B9's and B9a's
# follow-ups tell a task with its one change left from a fixed one, so both are
# held then too (Step.held). check-refs names the file.
FIXES_UNREAD = (
    "07-fixes/ or a fix record in it cannot be read, so which tasks ruled task defects "
    "have had their one fix is not known; run rubrica check-refs"
)
# The reason of both when 07-rulings.json cannot be read. A Run of either step halts
# with what rulings.load says about the file.
RULINGS_UNREAD = (
    "07-rulings.json cannot be read, so the tasks ruled task defects are not known; "
    "running this step says why"
)
# The fix step's reason when 06-dataset/ or 07-trials.json cannot be read, so whether
# a passed fix's task is scored again is not known. check-refs names the file.
UNFINISHED_UNREAD = (
    "06-dataset/ or 07-trials.json cannot be read, so whether each passed fix is "
    "finished is not known; run rubrica check-refs"
)
# The task-defects step's reason when 06-dataset/cases/ or 07-trials.json cannot be
# read, so whether a scenario that is not active is still in them is not known.
# check-refs names the file.
LEFT_UNREAD = (
    "06-dataset/cases/ or 07-trials.json cannot be read, so whether a scenario that is "
    "not active is still in them is not known; run rubrica check-refs"
)


def _active_ids(run: RunPaths) -> set[str]:
    """-> the ids 02-scenarios.json has active, each a safe path segment."""
    return {
        sid
        for sid, status in _scenarios_by_status(run).items()
        if status == "active" and is_safe_segment(sid)
    }


def task_defects_to_fix(run: RunPaths) -> list[str]:
    """-> the active scenarios whose task_defects ask for a fix, or for an open one's check, sorted.

    rulings.task_defects' FIX and CHECK answers, narrowed to the scenarios that
    02-scenarios.json has active, as task_defects_to_remove narrows its REMOVE
    ones. The fix step's members: its op starts a fix for a task with none
    (FIX: no 07-fixes/<sid>/ yet), then dispatches or checks each open one.
    Raises what rulings.task_defects raises: a UsageError for a 07-rulings.json
    that is not a rulings document or a fix record that is not one, and an
    OSError for a file that cannot be read.
    """
    asked = (rulings.FIX, rulings.CHECK)
    active = _active_ids(run)
    return sorted(
        defect.scenario_id
        for defect in rulings.task_defects(run)
        if defect.action in asked and defect.scenario_id in active
    )


def task_defects_to_remove(run: RunPaths) -> list[str]:
    """-> the active scenarios whose task_defects ask for their removal, sorted.

    rulings.task_defect_ids, the one removal set, which check-refs' gate-4 rule
    and dispatch-stage.sh's notice read too, narrowed to the scenarios that
    02-scenarios.json still has active: the ones score must still rule rejected.
    A task whose task_defect asks for a fix (rulings.task_defects) is not one.
    The task-defects step's op sends these to score; the step is done when this
    and removed_but_still_emitted are both empty. Raises what rulings.task_defects
    raises: a UsageError for a 07-rulings.json that is not a rulings document or
    a fix record that is not one, and an OSError for a file that cannot be read.
    """
    return sorted(set(rulings.task_defect_ids(run)) & _active_ids(run))


def fixes_to_restore(run: RunPaths) -> list[str]:
    """-> the active scenarios whose failed fix's instance or verdict is not the copy, sorted.

    The console side of check-refs' "... is not the copy before the fix; run
    rubrica fix-check ... to put it back" lines (refs.check_fixes' rule 6): a
    fix-check that halted in its restore, or a file changed since. These are
    the failed records fixes.to_check returns, and fix-check puts the copy back.
    The task's task_defect asks for its removal, so the task-defects step runs
    fix-check for each first, as rb-orchestrate's B12a does, and the earlier
    steps leave the task to it: a challenge or a calibrate of the instance would
    judge files the restore replaces. A failed fix that fix-check refuses (a
    copy under before/ that is not the one fix-start made) is not one:
    check-refs names that copy. Raises what fixes.valid_records raises.
    """
    active = _active_ids(run)
    out = []
    for sid, record in fixes.valid_records(run).items():
        if sid not in active or fixes.state(record) != fixes.FAILED:
            continue
        try:
            fixes.to_check(run, sid)
        except UsageError:
            continue
        out.append(sid)
    return sorted(out)


def removal_empties_the_run(run: RunPaths) -> bool:
    """-> whether removing the tasks ruled task defects would remove every active artifact task.

    rulings.removal_empties_the_run over 07-rulings.json as it is: a failed fix
    of the last artifact task asks for that. No command can make the removal
    yet, so the task-defects step shows rulings.LAST_TASK_UNSUPPORTED, the text
    check-refs gives on that fix, and its op refuses to run. Raises what
    rulings.task_defects raises.
    """
    return rulings.removal_empties_the_run(run, rulings.load(run))


def removal_is_unsupported(run: RunPaths, remove: list[str]) -> bool:
    """-> whether the task-defects step would leave the run with no artifact task.

    No command supports that yet, so the step shows rulings.LAST_TASK_UNSUPPORTED
    and its op halts before score and emit. `remove` is task_defects_to_remove's
    list. With tasks to remove, it is removal_empties_the_run: a failed fix of
    the last artifact task asks for that. With none, it is whether the run has
    an artifact scenario and none of them is active, which a follow-up leaves
    when it rules the last one rejected: a fixed task that challenge did not
    accept or that fails calibration (fixes_to_reject), or a task that fails
    calibration after its one re-dispatch. The step's emit would then write no
    06-dataset/, and `validate --stage emit` and smoke exit 1. A world model or
    scenario list that cannot be parsed has no artifact scenario, so it gives
    False there. Raises what removal_empties_the_run raises.
    """
    if remove:
        return removal_empties_the_run(run)
    world, listed = _quietly(run.world_model), _quietly(run.scenarios)
    return refs.has_artifact_scenario(world, listed) and not refs.active_artifact_scenarios(
        world, listed
    )


def _passed_fixes(run: RunPaths) -> list[str]:
    """-> the active scenarios whose fix passed its check (fixes.valid_records), sorted.

    Raises what fixes.valid_records raises for 07-fixes/ or a file in it that
    cannot be read.
    """
    active = _active_ids(run)
    return [
        sid
        for sid, record in fixes.valid_records(run).items()
        if fixes.state(record) == fixes.PASSED and sid in active
    ]


def _left_out(run: RunPaths, passed: list[str]) -> dict[str, str]:
    """-> {scenario id: why} for each of `passed` whose task emit leaves out for good.

    By refs._why_a_fixed_task_is_left_out's two reasons: a challenge verdict
    that is `reject` or `re-seed` (`why` is the verdict), and a calibration
    verdict that is current and fails (`why` is `failed_calibration`, the
    reason score records for it). A verdict or a state that cannot be read
    reads as neither, as in the rest of this module.
    """
    if not passed:
        return {}
    verdicts = _verdicts(run, passed)
    states = _calibration_states(run, _quietly(run.world_model), _quietly(run.scenarios))
    failing = {s.scenario_id for s in states or [] if s.state == refs.CALIBRATION_FAIL}
    out: dict[str, str] = {}
    for sid in passed:
        if verdicts.get(sid) in ("reject", "re-seed"):
            out[sid] = verdicts[sid]
        elif sid in failing:
            out[sid] = "failed_calibration"
    return out


def fixes_to_reject(run: RunPaths) -> dict[str, str]:
    """-> {scenario id: why} for each active task whose passed fix emit leaves out for good.

    The console side of check-refs' "the fix of SID passed, but ...; reject
    it" line (refs.check_fixes): a challenge verdict of `reject` or
    `re-seed`, or a current calibration verdict that fails (_left_out). A
    fixed task gets no second change, no re-seed and no calibration repair, so
    running the fix step's commands again does not finish it: a follow-up step
    rejects it. The fix step halts on one with `why` in its message. In
    scenario id order. Raises what fixes.valid_records raises.
    """
    return _left_out(run, _passed_fixes(run))


def _case_of(finding: Finding, cases: Path) -> str | None:
    """-> the id of the 06-dataset/cases/ case `finding` is on, at its folder or in it, or None."""
    path = finding.artifact
    return path.relative_to(cases).parts[0] if cases in path.parents else None


_TASK_POINTER = re.compile(r"^/tasks/(\d+)(?:/|$)")


def _task_of(finding: Finding, run: RunPaths, tasks: list[str]) -> str | None:
    """-> the scenario id of the 07-trials.json task `finding` is at, or None for one at no task."""
    at = _TASK_POINTER.match(finding.pointer) if finding.artifact == run.trials_report else None
    if at is None or int(at.group(1)) >= len(tasks):
        return None
    return tasks[int(at.group(1))]


def fixes_unfinished(run: RunPaths) -> list[str]:
    """-> the active scenarios whose fix passed and whose task is not scored again yet, sorted.

    The console side of check-refs' "the fix of SID passed; finish it" line
    (refs.check_fixes). A passed fix leaves its task to be challenged,
    calibrated, emitted and smoked again, so it is unfinished while:

    - the task has no challenge verdict, which fix-check removed;
    - its case is not current: check_dataset has a finding on its case or a
      file in it, or 06-dataset/ has no case for it;
    - its trials are not current: check_trials has a finding at its task in
      07-trials.json, or the report has no task for it;
    - a finding is on the whole dataset or the whole report (on no one case
      or task), while no removal is in progress (removed_but_still_emitted is
      empty).

    A finding on another task's case or task does not count, so another
    task's fix or removal does not hold this one.

    Where this differs from check-refs: on the whole-artifact finding of the
    last item, check-refs names no fix, since that finding leads. After emit
    and before smoke, say, the report scored an older 06-dataset, and
    check-refs names only that. The console still keeps the fix step not done
    until smoke has run, so the step that emitted is the step that smokes.
    While a removal is in progress the removal step owns that finding: its
    emit and smoke score the fixed task too, and a Run of that step resumes
    the removal.

    A passed fix whose task emit leaves out for good (fixes_to_reject) is not
    one, since running these steps does not finish it. Raises a UsageError or
    an OSError for a file that cannot be read.
    """
    passed = _passed_fixes(run)
    left = _left_out(run, passed)
    passed = [sid for sid in passed if sid not in left]
    if not passed:
        return []
    dataset = refs.check_dataset(run)
    found = refs.check_trials(run)
    report = refs.trials_report(run)
    tasks = [task["scenario_id"] for task in report["tasks"]] if report is not None else []
    cases = run.dataset_cases_dir
    # None stands for a finding on no one case or task: it holds a fix only while
    # no removal is in progress.
    whole: tuple[None, ...] = () if removed_but_still_emitted(run) else (None,)
    out = []
    for sid in passed:
        unjudged = not run.verdict(sid).is_file()
        case = not run.dataset_case(sid).is_dir() or any(
            _case_of(finding, cases) in (sid, *whole) for finding in dataset
        )
        scored = sid in tasks and not any(
            _task_of(finding, run, tasks) in (sid, *whole) for finding in found
        )
        if unjudged or case or not scored:
            out.append(sid)
    return out


def _fix_dispatches(run: RunPaths, fix: list[str], unfinished: list[str]) -> int:
    """-> how many model dispatches a Run of the fix step sends now, at most.

    Two for each task in `fix` with no fix yet, and for each open fix whose
    instance is still the copy (instantiate, then challenge once the check
    passes). One for an open fix whose instance changed (challenge alone: it
    is checked as it stands), and one for each passed fix in `unfinished`
    whose task has no verdict. An instance that cannot be read counts as the
    copy, so the count is the larger one.
    """
    count = 0
    for sid in fix:
        try:
            touched = run.fix_dir(sid).is_dir() and not fixes.untouched(run, sid)
        except OSError:  # deliberate: the console is a report, not a gate (see `_quietly`)
            touched = False
        count += 1 if touched else 2
    return count + sum(1 for sid in unfinished if not _exists(run.verdict(sid)))


class _FixWork(NamedTuple):
    """What the fix step has to do: task_defects_to_fix and fixes_unfinished.

    Each list is None when it cannot be read, and `reason` says why
    (FIXES_UNREAD, RULINGS_UNREAD or UNFINISHED_UNREAD, or the last two joined
    by "; "); it is empty when both are read. `dispatches` is _fix_dispatches
    over the lists that were read. `passed` holds the active tasks whose fix
    passed (_passed_fixes). Each gets no second change: the follow-ups reject
    it, and never re-seed or repair it. It is empty when the fix records cannot
    be read (`fixes_unread`). Both gate-4 follow-ups are held then, and so are
    B9's and B9a's, which cannot tell a fixed task without them (FIXES_UNREAD).
    `restore` holds the active tasks whose failed fix's copy is not back
    (fixes_to_restore): the task-defects step's, which puts it back first.
    """

    fix: list[str] | None
    unfinished: list[str] | None
    reason: str
    dispatches: int = 0
    passed: frozenset[str] = frozenset()
    restore: frozenset[str] = frozenset()

    @property
    def tasks(self) -> frozenset[str]:
        """The tasks the fix step has work on: the earlier steps leave them to it."""
        return frozenset(self.fix or ()) | frozenset(self.unfinished or ())

    @property
    def fixes_unread(self) -> bool:
        """The fix records cannot be read, so whether a task was fixed is not known."""
        return self.reason == FIXES_UNREAD


def _fix_work(run: RunPaths) -> _FixWork:
    """-> what the fix step has to do, read once for the steps (_late_steps).

    The fix records first, and the passed fixes in them: neither list can be
    told without them. Then each list on its own, since fixes_unfinished reads
    no ruling: a 07-rulings.json that cannot be read still leaves each passed
    fix's task to the fix step.
    """
    try:
        rulings.fix_records(run)
        passed = frozenset(_passed_fixes(run))
        restore = frozenset(fixes_to_restore(run))
    except Exception:  # deliberate: the console is a report, not a gate (see `_quietly`)
        return _FixWork(None, None, FIXES_UNREAD)
    reasons = []
    fix: list[str] | None
    unfinished: list[str] | None
    try:
        fix = task_defects_to_fix(run)
    except Exception:  # deliberate: the console is a report, not a gate (see `_quietly`)
        fix = None
        reasons.append(RULINGS_UNREAD)
    try:
        unfinished = fixes_unfinished(run)
    except Exception:  # deliberate: the console is a report, not a gate (see `_quietly`)
        unfinished = None
        reasons.append(UNFINISHED_UNREAD)
    count = _fix_dispatches(run, fix or [], unfinished or [])
    return _FixWork(fix, unfinished, "; ".join(reasons), count, passed, restore)


def removed_but_still_emitted(run: RunPaths) -> list[str]:
    """-> each scenario that is not active and still has a case or a trials task, sorted.

    Not active by 02-scenarios.json, as task_defects_to_remove reads it: a status
    other than `active`, or no row there. Still emitted: 06-dataset/cases/ has its
    case, or 07-trials.json lists its task. The task-defects step removes a task
    and then emits and smokes again, so it is not done while this is not
    empty. It reads no ruling on purpose: after a halt between the seals and emit,
    the task is rejected for good, and ruling its cause again takes it out of the
    task defects in force while its case is still in the dataset. Any scenario
    rejected for another reason holds the step the same way, since its case is out
    of date too, and none of gate 4's findings names a case of a rejected
    scenario. A 07-trials.json that is absent or not JSON lists nothing (a
    malformed one is check-refs' finding, and keeps gate 4 shut). Raises a
    UsageError for a 06-dataset/cases/ the OS will not list, and an OSError for a
    07-trials.json it will not read.
    """
    statuses = _scenarios_by_status(run)
    report = read_json_or_none(run.trials_report)
    tasks = report.get("tasks") if isinstance(report, dict) else None
    listed = {
        task["scenario_id"]
        for task in (tasks if isinstance(tasks, list) else [])
        if isinstance(task, dict) and isinstance(task.get("scenario_id"), str)
    }
    emitted = set(run.scenario_ids_with_cases()) | listed
    return sorted(sid for sid in emitted if statuses.get(sid) != "active")


def removed_case_lines(run: RunPaths) -> frozenset[str]:
    """check-refs' lines on the 06-dataset/ case of a scenario that is not active, or a file in it.

    A follow-up that rules a task rejected leaves its case in 06-dataset/ when
    emit has run already: at gate 4, a fixed task that challenge did not
    accept, or that fails calibration, is one (fixes_to_reject). refs.check_dataset
    names the case until emit writes the dataset again. That is the
    task-defects step's to finish: it is not done while removed_but_still_emitted
    lists the scenario, and its emit and smoke write the dataset and the trials
    again. So both follow-ups' check-refs leave these lines to it. One line per
    finding, as check-refs prints it. Empty when a file they read cannot be
    read, and when 02-scenarios.json is not a scenario list, which would make
    a case look like one of a scenario that is not active: check-refs names
    the file then. A `scenarios` list with no entry, or with an entry that is
    not an object with a string id, is not one.
    """
    doc = _quietly(run.scenarios)
    rows = doc.get("scenarios") if isinstance(doc, dict) else None
    if not (
        isinstance(rows, list)
        and rows
        and all(isinstance(row, dict) and isinstance(row.get("id"), str) for row in rows)
    ):
        return frozenset()
    try:
        removed = set(removed_but_still_emitted(run))
        found = refs.check_dataset(run) if removed else []
    except Exception:  # deliberate: the console is a report, not a gate (see `_quietly`)
        return frozenset()
    cases = run.dataset_cases_dir
    return frozenset(str(finding) for finding in found if _case_of(finding, cases) in removed)


# findings.Finding.__str__ starts with `[<layer>] `, then the path, any `#pointer`,
# and the message.
_LAYER = re.compile(r"^\[[^\]\s]*\] ")


def _without_layer(line: str) -> str | None:
    """`line` with its `[<layer>] ` cut off, or None for a line with none: no finding."""
    head = _LAYER.match(line)
    return line[head.end() :] if head else None


class Gate4Lines:
    """A `leave` for jobs._gate: each line of a finding gate 4 is held to, which no
    check-refs or smoke before gate 4 halts on, since gate 4 shows it.

    The findings are refs.gate_4_findings, read the first time a line is asked
    about. jobs._gate asks only after its command has run, so they are of the
    files that command just wrote. A line matches on its path, pointer and
    message, whatever its layer: smoke prints a trial with no score as a
    `[smoke]` line and check-refs the same finding as a `[refs]` one
    (trials.null_trial_finding). Findings that cannot be read leave no line, so
    the lines stay the step's findings; the command that could not read them
    exits 2 anyway.
    """

    def __init__(self, run: RunPaths) -> None:
        self._run = run
        self._keys: frozenset[str] | None = None

    def __contains__(self, line: object) -> bool:
        if not isinstance(line, str):
            return False
        if self._keys is None:
            try:
                found = refs.gate_4_findings(self._run)
            except Exception:  # deliberate: the console is a report, not a gate (see `_quietly`)
                found = []
            keys = (_without_layer(str(finding)) for finding in found)
            self._keys = frozenset(key for key in keys if key is not None)
        key = _without_layer(line)
        return key is not None and key in self._keys


def gate_4_open(run: RunPaths) -> bool:
    """True while gate 4 is held to a finding (refs.gate_4_findings), or they cannot be read.

    Approve's guard at gate 4, on the findings whose lines Gate4Lines leaves
    through every check-refs and smoke before it. A file the findings cannot be
    read from keeps the gate shut, and check-refs names it.
    """
    try:
        return bool(refs.gate_4_findings(run))
    except Exception:  # deliberate: a file that cannot be read passes no gate
        return True


# -- recipes -----------------------------------------------------------------


def _single(stage: str, *, refs: bool = True) -> list[dict]:
    recipe: list[dict] = [{"op": "dispatch", "stage": stage}, {"op": "validate", "stage": stage}]
    if refs:
        recipe.append({"op": "check-refs"})
    recipe.append({"op": "record", "stage": stage})
    return recipe


def _fanout(
    stage: str, todo: list[str], *, record: bool = True, calibrate: bool = False
) -> list[dict]:
    """A fan-out's recipe. With `calibrate`, the calibrate op takes check-refs' place.

    The calibrate op runs calibrate, `validate --stage calibrate` and then
    check-refs. instantiate and challenge pass `calibrate` once calibrate has run
    (calibration_ran): from then on check-refs holds each calibration verdict to
    its instance's files, so a re-dispatch is calibrated before check-refs reads it
    (B9a). With no 05-calibration/, and on every tool run, even one with a
    hand-made 05-calibration/, the recipe is as before.
    """
    recipe: list[dict] = [
        {"op": "fanout", "stage": stage, "ids": list(todo)},
        {"op": "validate", "stage": stage},
        # Once, after every member: every fan-out checker reports each missing
        # slice from the moment its directory exists (CLAUDE.md, B2/B3/B8/B9).
        {"op": "calibrate"} if calibrate else {"op": "check-refs"},
    ]
    if record:
        recipe.append({"op": "record", "stage": stage})
    return recipe


def _code(args: list[str], stage: str | None, *, refs: bool = False) -> list[dict]:
    recipe: list[dict] = [{"op": "cli", "args": args}]
    if stage:
        recipe.append({"op": "validate", "stage": stage})
    if refs:
        recipe.append({"op": "check-refs"})
    return recipe


# -- the walk ----------------------------------------------------------------


def _triage_steps(run: RunPaths) -> list[Step]:
    """The survey path, before intake. `rb-orchestrate` never runs these."""
    phase = "Triage"
    slice_plan = _quietly(run.slices)
    slice_ids = _ids(slice_plan, "slices")
    rule_done = [s for s in slice_ids if _exists(run.disposition_part(s))]
    rule_todo = [s for s in slice_ids if s not in rule_done]
    # The triage passes are not recorded here: record-stage writes manifest.json,
    # which does not exist until gate 0 is held and intake mints it. Gate 0's
    # approval records them, with the model and effort the console used.
    steps = [
        Step(
            "triage-slices",
            "Partition the catalogue into slices",
            CODE,
            "triage-slices",
            phase=phase,
            done_on_disk=_exists(run.slices),
            recipe=_code(["triage-slices"], "triage-slices"),
        ),
        Step(
            "triage-objective",
            "Judge the objective against the corpus",
            PROMPT,
            "triage-objective",
            phase=phase,
            done_on_disk=_exists(run.objective),
            recipe=[
                {"op": "dispatch", "stage": "triage-objective"},
                {"op": "validate", "stage": "triage-objective"},
            ],
        ),
        Step(
            "triage-rule",
            "Rule on each slice's candidates",
            FANOUT,
            "triage-rule",
            phase=phase,
            members_done=rule_done,
            members_todo=rule_todo,
            done_on_disk=bool(slice_ids) and not rule_todo,
            recipe=_fanout("triage-rule", rule_todo, record=False),
        ),
        Step(
            "triage-audit",
            "Audit what the admitted set cannot cover",
            PROMPT,
            "triage-audit",
            phase=phase,
            done_on_disk=_exists(run.audit),
            recipe=[
                {"op": "dispatch", "stage": "triage-audit"},
                {"op": "validate", "stage": "triage-audit"},
                {"op": "check-refs"},
            ],
        ),
        Step(
            "triage-seal",
            "Seal the triage record",
            CODE,
            "triage-seal",
            phase=phase,
            done_on_disk=_exists(run.triage),
            recipe=_code(["triage-seal"], "triage-seal", refs=True),
        ),
        Step(
            "gate-0",
            "Gate 0: approve what the run may read",
            GATE,
            phase=phase,
            gate=0,
            # Gate 0 is held exactly when intake has minted the manifest: nothing
            # but this gate's approval runs intake on a survey run.
            done_on_disk=_exists(run.manifest),
            recipe=[{"op": "approve-gate-0"}],
        ),
    ]
    return steps


def _reconcile_steps(run: RunPaths, manifest) -> list[Step]:
    phase = "World model"
    inputs = _ids(manifest, "inputs", "artifact_id")
    extract_done = [a for a in inputs if _exists(run.claims(a))]
    extract_todo = [a for a in inputs if a not in extract_done]
    subjects = _ids(_quietly(run.subjects), "subjects")
    contradict_done = [s for s in subjects if _exists(run.contradiction_part(s))]
    contradict_todo = [s for s in subjects if s not in contradict_done]
    steps = [
        Step(
            "extract",
            "Extract claims from each input",
            FANOUT,
            "extract",
            phase=phase,
            members_done=extract_done,
            members_todo=extract_todo,
            done_on_disk=bool(inputs) and not extract_todo,
            recipe=_fanout("extract", extract_todo),
        ),
        Step(
            "reconcile-subjects",
            "Group claims into subjects",
            PROMPT,
            "reconcile-subjects",
            phase=phase,
            done_on_disk=_exists(run.subjects),
            recipe=_single("reconcile-subjects"),
        ),
        Step(
            "reconcile-contradict",
            "Look for contradictions in each subject",
            FANOUT,
            "reconcile-contradict",
            phase=phase,
            members_done=contradict_done,
            members_todo=contradict_todo,
            done_on_disk=bool(subjects) and not contradict_todo,
            recipe=_fanout("reconcile-contradict", contradict_todo),
        ),
    ]
    part_paths = {
        "reconcile-capabilities": run.capabilities_part,
        "reconcile-outcomes": run.outcomes_part,
        "reconcile-entities": run.entities_part,
        "reconcile-goals": run.goals_part,
        "reconcile-gaps": run.gaps_part,
        "reconcile-services": run.services_part,
    }
    titles = {
        "reconcile-capabilities": "Reconcile capabilities",
        "reconcile-outcomes": "Reconcile outcomes",
        "reconcile-entities": "Reconcile entities",
        "reconcile-goals": "Reconcile goals",
        "reconcile-gaps": "Record gaps",
        "reconcile-services": "Group tools into services",
    }
    for stage in _RECONCILE_PASSES:
        steps.append(
            Step(
                stage,
                titles[stage],
                PROMPT,
                stage,
                phase=phase,
                done_on_disk=_exists(part_paths[stage]),
                recipe=_single(stage),
            )
        )
    steps.append(
        Step(
            "synthesise-interfaces",
            "Derive one interface document per service",
            CODE,
            "synthesise-interfaces",
            phase=phase,
            # Up to date when the directory exists and is no older than the
            # grouping it derives from: re-running reconcile-services makes it stale.
            done_on_disk=_exists(run.interfaces_dir)
            and _mtime(run.interfaces_dir) >= _mtime(run.services_part),
            # A special op, because B3 forbids `validate` when nothing was printed.
            recipe=[{"op": "synthesise-interfaces"}],
        )
    )
    steps.append(
        Step(
            "reconcile-seal",
            "Seal the world model",
            CODE,
            "reconcile-seal",
            phase=phase,
            done_on_disk=_exists(run.world_model),
            recipe=_code(["reconcile-seal"], "reconcile-seal", refs=True),
        )
    )
    gaps = blocking_gaps(run)
    gate = Step(
        "gate-1",
        "Gate 1: approve the world model",
        GATE,
        phase=phase,
        gate=1,
        recipe=[{"op": "approve-gate"}],
    )
    if gaps:
        # B4: a blocking gap is gate 1 arriving early with a question attached.
        # Approving the gate is the human's ruling on it, so the note says which.
        gate.notes.append(
            f"{len(gaps)} gap(s) say they block a later stage; approving this gate is "
            "your ruling that the run may go on regardless:"
        )
        gate.notes += [
            f"{g.get('id', '?')}: blocks {', '.join(map(str, g['blocks']))}" for g in gaps
        ]
    steps.append(gate)
    return steps


def _round_steps(run: RunPaths, r: int) -> list[Step]:
    phase = f"Round {r}"
    batches_path = run.batches(r)
    plan = _quietly(batches_path)
    batch_ids = _ids(plan, "batches")
    parts = [run.scenario_part(r, b) for b in batch_ids]
    done = [b for b, p in zip(batch_ids, parts, strict=True) if _exists(p)]
    todo = [b for b in batch_ids if b not in done]
    newest_part = max((_mtime(p) for p in parts), default=-1)
    score_part = run.score_part(r)
    coverage = run.coverage_round(r)
    no_holes = r in _rounds_marked(run, _NO_HOLES_LINE)
    steps = [
        Step(
            f"round-{r}/propose-batches",
            "Plan this round's batches",
            CODE,
            "propose-batches",
            phase=phase,
            round=r,
            done_on_disk=_exists(batches_path) or no_holes,
            recipe=[{"op": "propose-batches", "round": r}],
        )
    ]
    if no_holes:
        steps[0].notes.append("No closable holes: there was no round to run.")
        return steps
    seal_1_done = _exists(run.scenarios) and _mtime(run.scenarios) >= newest_part
    score_done = _exists(score_part)
    steps += [
        Step(
            f"round-{r}/propose",
            "Propose scenarios for each batch",
            FANOUT,
            "propose",
            phase=phase,
            round=r,
            members_done=done,
            members_todo=todo,
            done_on_disk=bool(batch_ids) and not todo,
            recipe=_fanout("propose", todo),
        ),
        Step(
            f"round-{r}/propose-seal",
            "Assemble the scenario list",
            CODE,
            "propose-seal",
            phase=phase,
            round=r,
            done_on_disk=seal_1_done,
            recipe=_code(["propose-seal"], "propose-seal"),
        ),
        Step(
            f"round-{r}/score",
            "Score the scenarios",
            PROMPT,
            "score",
            phase=phase,
            round=r,
            done_on_disk=score_done,
            recipe=[
                {"op": "dispatch", "stage": "score"},
                {"op": "validate", "stage": "score"},
                {"op": "record", "stage": "score"},
            ],
        ),
        Step(
            f"round-{r}/propose-seal-2",
            "Fold the score's rulings into the scenario list",
            CODE,
            "propose-seal",
            phase=phase,
            round=r,
            # B6.5: the second seal is what folds this round's rulings in, so it is
            # done only once the scenario list is no older than the score part.
            done_on_disk=score_done and _mtime(run.scenarios) >= _mtime(score_part),
            recipe=_code(["propose-seal"], "propose-seal"),
        ),
        Step(
            f"round-{r}/score-seal",
            "Compute coverage for the round",
            CODE,
            "score-seal",
            phase=phase,
            round=r,
            done_on_disk=_exists(coverage) and _mtime(coverage) >= _mtime(score_part),
            recipe=[{"op": "score-seal", "round": r}],
        ),
    ]
    verdict = _verdict_of(run, r)
    if verdict:
        steps[-1].notes.append(f"Coverage verdict: {verdict}")
    return steps


def _verdict_of(run: RunPaths, r: int) -> str | None:
    doc = _quietly(run.coverage_round(r))
    if isinstance(doc, dict) and isinstance(doc.get("verdict"), str):
        return doc["verdict"]
    return None


def _max_rounds(manifest) -> int:
    limits = manifest.get("limits") if isinstance(manifest, dict) else None
    value = limits.get("max_rounds") if isinstance(limits, dict) else None
    return value if isinstance(value, int) and value >= 1 else 1


def _loop_steps(run: RunPaths, manifest) -> tuple[list[Step], bool]:
    """Every round on disk, plus the next one while the loop is open (B6.8).

    Returns the steps and whether the loop has ended. The loop ends on a verdict
    other than `continue`, on the round cap, on a round with no closable holes, on
    a human's "stop rounds" ruling, or -- inferred -- once instantiate has run.
    """
    k = _max_rounds(manifest)
    try:
        on_disk = set(run.batches_rounds()) | set(run.score_part_rounds())
    except Exception:
        on_disk = set()
    stopped = _rounds_marked(run, _STOP_LINE)
    no_holes = _rounds_marked(run, _NO_HOLES_LINE)
    steps: list[Step] = []
    r = 1
    ended = False
    while True:
        steps += _round_steps(run, r)
        if r in no_holes or r in stopped:
            ended = True
            break
        verdict = _verdict_of(run, r)
        if verdict is None:
            # This round is still in progress.
            break
        if verdict != "continue" or r >= k:
            ended = True
            break
        if r + 1 not in on_disk and (_instance_ids(run) or _emitted(run)):
            ended = True
            break
        r += 1
    if not ended and (_instance_ids(run) or _emitted(run)):
        ended = True
    return steps, ended


def _late_steps(run: RunPaths, ledger: Ledger, latest_round: int) -> list[Step]:
    phase = "Suite"
    status = _scenarios_by_status(run)
    active = sorted(s for s, st in status.items() if st == "active" and is_safe_segment(s))
    instances = _instance_ids(run)
    inst_todo = [s for s in active if s not in instances]
    verdicts = _verdicts(run, instances)
    world, listed = _quietly(run.world_model), _quietly(run.scenarios)
    # Gate 4 exists only on a run with an artifact scenario, by the rule
    # `gate-brief --gate 4` uses, and so does the fix step.
    gate_4 = refs.has_artifact_scenario(world, listed)
    work = _fix_work(run) if gate_4 else _FixWork([], [], "")
    # A task the fix step has work on is its alone: its op challenges and
    # calibrates the fixed task again, so the earlier steps leave it out. So is a
    # failed fix's task whose copy is not back: the task-defects step puts it back
    # first, and a challenge or calibrate before would judge the files it replaces.
    fixing = work.tasks | work.restore
    chal_todo = [s for s in instances if s not in verdicts and s not in fixing]
    # The tasks with no change left: one re-dispatch spent (Ledger.reseeded), or a
    # passed fix, whose fix was the task's one change and spent no re-dispatch.
    spent = ledger.reseeded | work.passed
    # With the fix records unread, no task can be told to have a change left, so
    # both follow-ups are held and list nothing (Step.held).
    held = work.fixes_unread
    reseed_todo = sorted(
        s
        for s, v in verdicts.items()
        if v == "re-seed" and status.get(s) == "active" and s not in spent
    )
    # B9: a reject, and a re-seed with no change left, both end as `rejected` in the
    # scenario list -- through one score re-dispatch and both seals, never an edit.
    reject_todo = sorted(
        s
        for s, v in verdicts.items()
        if status.get(s) == "active" and (v == "reject" or (v == "re-seed" and s in spent))
    )
    if held:
        reseed_todo, reject_todo = [], []
    acted = bool(verdicts) and not chal_todo and not reseed_todo and not reject_todo
    follow = Step(
        "followup",
        "Act on re-seed and reject verdicts",
        FOLLOWUP,
        reason=FIXES_UNREAD if held else "",
        phase=phase,
        members_done=[],
        members_todo=reseed_todo + reject_todo,
        done_on_disk=acted and not held,
        recipe=[
            {
                "op": "followup",
                "reseed": reseed_todo,
                "reject": reject_todo,
                "round": latest_round,
            },
        ],
        held=held,
    )
    if reseed_todo:
        follow.notes.append(f"{len(reseed_todo)} re-seed(s) to re-instantiate once")
    if reject_todo:
        follow.notes.append(f"{len(reject_todo)} scenario(s) to rule rejected via score")
    # A re-dispatch of either fan-out is calibrated before its check-refs (B9a),
    # once calibrate has run: never on a tool run, hand-made 05-calibration/ or not.
    calibrated = calibration_ran(run)
    roster, runs = smoke_needs_roster(run), smoke_needs_runs(run)
    smoked = smoke_outputs(run)
    steps = [
        Step(
            "gate-2",
            "Gate 2: approve the scenarios before paying for them",
            GATE,
            phase=phase,
            gate=2,
            recipe=[{"op": "approve-gate"}],
        ),
        Step(
            "instantiate",
            "Build a test instance for each active scenario",
            FANOUT,
            "instantiate",
            phase=phase,
            members_done=[s for s in active if s in instances],
            members_todo=inst_todo,
            done_on_disk=bool(instances) and not inst_todo,
            recipe=_fanout("instantiate", inst_todo, calibrate=calibrated),
        ),
        Step(
            "challenge",
            "Challenge each instance",
            FANOUT,
            "challenge",
            phase=phase,
            members_done=[s for s in instances if s in verdicts],
            members_todo=chal_todo,
            done_on_disk=bool(instances) and not chal_todo,
            recipe=_fanout("challenge", chal_todo, calibrate=calibrated),
        ),
        follow,
    ]
    if _has_artifact_scenario(world, listed):
        states = _calibration_states(run, world, listed)
        steps += _calibrate_steps(
            states,
            ledger,
            instances,
            verdicts,
            latest_round,
            phase=phase,
            fixing=fixing,
            fixed=work.passed,
            held=held,
        )
    steps += [
        Step(
            "gate-3",
            "Gate 3: review rejects and re-seeds",
            GATE,
            phase=phase,
            gate=3,
            recipe=[{"op": "approve-gate"}],
        ),
        Step(
            "emit",
            "Compile the suite",
            PROMPT,
            "emit",
            phase=phase,
            done_on_disk=_emitted(run),
            recipe=_single("emit"),
        ),
        Step(
            "smoke",
            "Smoke-test the suite against agents",
            CODE,
            "smoke",
            phase=phase,
            done_on_disk=bool(smoked) and all(_exists(path) for path in smoked),
            reason="; ".join(why for due, why in ((roster, ROSTER_DUE), (runs, RUNS_DUE)) if due),
            # The flags its command takes, which the page shows and asks for:
            # --agents when 06-suite/ has a package, --runs when 06-dataset/ has a case.
            recipe=[{"op": "smoke", "agents": roster, "runs": _has_a_case(run)}],
        ),
    ]
    if gate_4:
        steps += _gate_4_steps(run, latest_round, work)
    return steps


def _gate_4_steps(run: RunPaths, latest_round: int, work: _FixWork) -> list[Step]:
    """After smoke: fix the tasks ruled task defects, remove the rest, then gate 4.

    Both are follow-ups. The fix step comes first: a task ruled a task defect
    gets its one fix, and only a task with no fix to come is removed. Its
    members are the tasks to start or check a fix for (task_defects_to_fix).
    It is done only when there is none, and no passed fix's task is still to
    be challenged, calibrated, emitted and smoked again (fixes_unfinished):
    `work` is both, read once by _late_steps. A failed fix leaves its task to
    the removal step: rulings.task_defects then asks to remove it. One whose
    copy is not back (fixes_to_restore) is put back first, by the removal's op.

    The removal: score rules each such task rejected, and the dataset is
    emitted and smoked again. Its members are the tasks score must still rule
    rejected (task_defects_to_remove). It is done only when there is none, and
    no scenario that is not active still has a case in 06-dataset/ or a task in
    07-trials.json (removed_but_still_emitted), which reads no ruling. When the
    step would leave the run with no artifact task (removal_is_unsupported), its
    reason is rulings.LAST_TASK_UNSUPPORTED, and its op refuses.

    Neither is done when what it reads cannot be read, and a fix record that
    cannot be read holds both (FIXES_UNREAD). Approve at gate 4 needs both
    done, so holding either holds gate 4. Gate 4 is passed by a human's
    approval line alone (steps). It is ready only once the steps before it are
    done, and smoke is done only once 07-trials.json exists, so gate 4 is never
    ready before real runs are scored.
    """
    phase = "Suite"
    fixing = Step(
        "fix-task-defects",
        "Fix the tasks ruled task defects",
        FOLLOWUP,
        phase=phase,
        members_todo=work.fix or [],
        done_on_disk=work.fix == [] and work.unfinished == [],
        reason=work.reason,
        recipe=[{"op": "fix-task-defects", "round": latest_round}],
        dispatches=work.dispatches,
    )
    if work.fix:
        fixing.notes.append(f"{len(work.fix)} task(s) ruled a task defect, to fix once")
    if work.unfinished:
        fixing.notes.append(
            f"{len(work.unfinished)} passed fix(es) whose task is not scored again yet"
        )
    remove: list[str] | None = None
    stale: list[str] | None = None
    # Which task to remove needs the fix records too: a failed fix's task is one.
    reason = FIXES_UNREAD if work.reason == FIXES_UNREAD else RULINGS_UNREAD
    if reason != FIXES_UNREAD:
        try:
            remove = task_defects_to_remove(run)
            last = removal_is_unsupported(run, remove)
            reason = LEFT_UNREAD
            stale = removed_but_still_emitted(run)
            # A step with nothing to remove and nothing to emit again is done.
            reason = rulings.LAST_TASK_UNSUPPORTED if last and (remove or stale) else ""
        except Exception:  # deliberate: the console is a report, not a gate (see `_quietly`)
            stale = None
    defects = Step(
        "task-defects",
        "Remove the tasks ruled task defects",
        FOLLOWUP,
        phase=phase,
        members_todo=remove or [],
        done_on_disk=remove == [] and stale == [],
        reason=reason,
        recipe=[{"op": "remove-task-defects", "round": latest_round}],
    )
    if remove:
        defects.notes.append(
            f"{len(remove)} task(s) ruled a task defect, to rule rejected via score"
        )
    if work.restore:
        defects.notes.append(
            f"{len(work.restore)} failed fix(es) whose copy is not back, to put back with "
            "rubrica fix-check first"
        )
    if stale:
        defects.notes.append(
            f"{len(stale)} scenario(s) not active still have a case in 06-dataset/ or a "
            "task in 07-trials.json, to emit and smoke again"
        )
    return [
        fixing,
        defects,
        Step(
            "gate-4",
            "Gate 4: rule on each cause of the failed runs",
            GATE,
            phase=phase,
            gate=4,
            recipe=[{"op": "approve-gate"}],
        ),
    ]


def _calibrate_steps(
    states: list[refs.CalibrationState] | None,
    ledger: Ledger,
    instances: list[str],
    verdicts: dict[str, str],
    latest_round: int,
    *,
    phase: str,
    fixing: frozenset[str] = frozenset(),
    fixed: frozenset[str] = frozenset(),
    held: bool = False,
) -> list[Step]:
    """B9a: calibrate, then its repair, between B9's follow-up and gate 3.

    `phase` is the one _late_steps gives the steps around them. `states` is
    `_calibration_states`'s answer. `calibrate` is code. It is done when every
    active artifact instance has a verdict that is current, passing or failing: a
    verdict that is out of date, missing or malformed is fixed by running it
    again. A failure is not its finding; the follow-up acts on it.

    The follow-up lists each instance whose verdict is current and failing and
    whose challenge verdict is `accept`. The challenge verdict decides first, so
    an instance judged `reject` or `re-seed` is B9's follow-up's. An instance
    whose one re-dispatch is unspent is under `recalibrate`: instantiate again
    with calibrate's lines, then challenge and calibrate again. One whose
    re-dispatch is spent (`Ledger.reseeded`, which a re-seed spends too) is under
    `reject`: score rules it rejected. A verdict for no active artifact instance
    (a stray one) is listed nowhere: no re-dispatch or rejection clears it, so
    check-refs shows it as a finding.

    `fixing` are the tasks the fix step has work on (_FixWork.tasks), and the
    failed fixes whose copy is not back (_FixWork.restore). The fix step's op
    calibrates each of its tasks again, and the task-defects step puts each
    copy back before it removes the task, so neither step here waits on one,
    nor lists it.

    `fixed` are the tasks whose fix passed (_FixWork.passed). The fix was the
    task's one change, so one that fails is under `reject`, whatever
    `Ledger.reseeded` says: a fixed task gets no calibration repair.

    `held` when the fix records cannot be read (_FixWork.fixes_unread): which
    tasks are fixed is not known, so the follow-up lists nothing, is not done,
    and waits with FIXES_UNREAD as its reason (Step.held). calibrate is not held.
    """
    current = states is not None and all(
        state.state in (refs.CALIBRATION_PASS, refs.CALIBRATION_FAIL)
        for state in states
        if state.scenario_id not in fixing
    )
    failing = sorted(
        state.scenario_id
        for state in states or []
        if state.state == refs.CALIBRATION_FAIL
        and verdicts.get(state.scenario_id) == "accept"
        and state.scenario_id not in fixing
    )
    spent = ledger.reseeded | fixed
    recalibrate = [] if held else [sid for sid in failing if sid not in spent]
    reject = [] if held else [sid for sid in failing if sid in spent]
    calibrated = bool(instances) and current
    follow = Step(
        "calibrate-followup",
        "Act on failed calibrations",
        FOLLOWUP,
        reason=FIXES_UNREAD if held else "",
        phase=phase,
        members_done=[],
        members_todo=recalibrate + reject,
        done_on_disk=not held and calibrated and not failing,
        recipe=[
            {
                "op": "calibrate-followup",
                "recalibrate": recalibrate,
                "reject": reject,
                "round": latest_round,
            },
        ],
        held=held,
    )
    if recalibrate:
        follow.notes.append(f"{len(recalibrate)} failed instance(s) to re-instantiate once")
    if reject:
        follow.notes.append(
            f"{len(reject)} failed instance(s), re-dispatched or fixed once already, to "
            "rule rejected via score"
        )
    return [
        Step(
            "calibrate",
            "Calibrate each artifact instance",
            CODE,
            "calibrate",
            phase=phase,
            done_on_disk=calibrated,
            # A special op: calibrate's exit 1 is the follow-up's, not this step's.
            recipe=[{"op": "calibrate"}],
        ),
        follow,
    ]


def steps(run: RunPaths, ledger: Ledger | None = None) -> list[Step]:
    """Every step of the run, in order, with its status.

    Statuses: a step is `done` when its output is on disk (and, for a step a gate
    found fault with, a human accepted the findings); the first step that is not
    done is `ready` -- or, for a gate, `ready` meaning "waiting for you"; every
    step after it that is not done is `waiting`. A step after the first not-done
    one can still be `done` -- a seal made stale by a later re-score is exactly
    that shape, and showing it is the point.
    """
    ledger = ledger or Ledger()
    out: list[Step] = []
    survey = _exists(run.catalogue)
    if survey:
        out += _triage_steps(run)
    manifest = _quietly(run.manifest)
    if manifest is not None or not survey:
        out += _reconcile_steps(run, manifest)
        loop, ended = _loop_steps(run, manifest)
        out += loop
        latest = max((s.round for s in loop if s.round), default=1)
        if ended:
            out += _late_steps(run, ledger, latest)

    # Gates 1-3: approved by a decisions.md line, or inferred from a later stage
    # having run. Gate 0's state is the manifest's existence, set above.
    approved = approved_gates(run)
    spine = {row.name: row.produced for row in summary.stage_spine(run)}
    inferred = {
        1: any(spine.get(s) for s in ("propose-batches", "propose", "propose-seal")),
        2: bool(_instance_ids(run)) or _emitted(run),
        3: _emitted(run),
    }
    for step in out:
        if step.kind == GATE and step.gate in (1, 2, 3):
            step.done_on_disk = step.gate in approved or inferred[step.gate]
            if step.gate not in approved and inferred[step.gate]:
                step.reason = "passed: a later stage already ran (no approval line recorded)"
        if step.kind == GATE and step.gate == 0 and step.done_on_disk and 0 not in approved:
            step.reason = "passed: intake has admitted the inputs"
        # Gate 4: a human's approval line alone passes it (approved_gates), since no
        # stage comes after it. Once passed it stays passed, whatever a later import
        # or ruling finds: docs/design/limitations.md says so.
        if step.kind == GATE and step.gate == 4:
            step.done_on_disk = 4 in approved

    first_open = True
    for step in out:
        # Step.held: it waits whatever the ledger says, and leaves the next step ready.
        if step.held:
            step.status = WAITING
            continue
        effective_done = (step.done_on_disk or step.id in ledger.accepted) and (
            step.id not in ledger.failed
        )
        if step.id in ledger.accepted and not step.done_on_disk:
            step.reason = "accepted as it stands by a human ruling"
        if step.id in ledger.failed:
            step.status = FAILED
            first_open = False
        elif effective_done:
            step.status = DONE
        elif first_open:
            step.status = READY
            first_open = False
        else:
            step.status = WAITING
    return out


def find(all_steps: list[Step], step_id: str) -> Step | None:
    return next((s for s in all_steps if s.id == step_id), None)


def next_step(all_steps: list[Step]) -> Step | None:
    return next((s for s in all_steps if s.status in (READY, FAILED)), None)
