"""`rubrica fix-start` and `rubrica fix-check`: a task's one fix at gate 4 (fixes.py).

A first task_defect on a task's assertion cause asks for one fix of the task.
`rubrica fix-start --run RUN --scenario SID` starts it. It writes
07-fixes/<sid>/: a byte copy of the instance and its challenge verdict under
before/, and fix.json, which records each standing task_defect of the task as
answered. It refuses, at exit 2 with one stderr line and nothing written, a
task whose fix cannot start now (rulings.fix_refusal).

`rubrica fix-check --run RUN --scenario SID` then holds the fix to its shape
(fixes.check_problems): the seed byte for byte, only the named assertions
changed or removed, nothing added, and no finding of validate or check-refs on
the instance. It records the check in fix.json and exits 0 for a pass and for
a failure. A failure puts the copy back; a pass removes the challenge verdict.
fix_task stands in for the rb-instantiate dispatch that makes the fix.

The tests run on the toy trials run (tests/harness_run.py) with test_trials'
three trials imported and scored: scn-plan has the causes `incomplete` (t3
timed out) and `assertion:r-south` (t2 wrote only the north item), and
scn-quiet has none. The fourth trial, measured, has a north, a south and an
east build item, and adds `validity:vocabulary`, `assertion:r-areas` and
`assertion:f-elsewhere`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from rubrica import cli as rubrica_cli
from rubrica import fixes, refs, rulings, trials
from rubrica.artifacts import read_json, write_json
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.validate import validate_artifact
from tests.harness_run import build_toy_trials_run
from tests.toy_artifact import ARTIFACT_SIDS, toy_artifact_verdict
from tests.toy_fix import checked, fix_task, write_check, write_fix
from tests.unit.test_repack import COMMENT, _new_pack
from tests.unit.test_trials import _import, _item, _reference_a, _summary, _three_trials, _write

PLAN, QUIET = ARTIFACT_SIDS
INCOMPLETE, VOCABULARY = "incomplete", "validity:vocabulary"
SOUTH, AREAS, ELSEWHERE = "assertion:r-south", "assertion:r-areas", "assertion:f-elsewhere"
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
SEED_CHANGED = "seed.json changed; a fix keeps the seed byte for byte"
INSTANCE_FILES = ("seed.json", "task.json", "reference_a.json", "reference_b.json")


@dataclass(frozen=True)
class Result:
    exit_code: int
    stdout: str
    stderr: str


@pytest.fixture
def cli(capsys):
    """-> a function that runs `rubrica` with the given arguments and returns its Result."""

    def invoke(*argv: object) -> Result:
        capsys.readouterr()
        code = rubrica_cli.main([str(arg) for arg in argv])
        out, err = capsys.readouterr()
        return Result(code, out, err)

    return invoke


@pytest.fixture
def harness(tmp_path) -> Path:
    folder = tmp_path / "harness"
    folder.mkdir()
    return folder


@pytest.fixture
def run(tmp_path, harness, cli) -> RunPaths:
    """The toy trials run with the three trials imported and scored."""
    run = build_toy_trials_run(tmp_path / "runs")
    _three_trials(run, harness)
    _ok(cli("smoke", "--run", run.root, "--runs", harness))
    return run


@pytest.fixture
def four(tmp_path, harness, cli) -> RunPaths:
    """The toy trials run with the three trials and the measured fourth imported and scored."""
    run = build_toy_trials_run(tmp_path / "runs")
    _three_trials(run, harness)
    files = {
        "out/i1.txt": _item("north"),
        "out/i2.txt": _item("south"),
        "out/i3.txt": _item("east"),
        "out/summary.txt": _summary(3),
    }
    _write(run, harness, "t4", {PLAN: files})
    _ok(cli("smoke", "--run", run.root, "--runs", harness))
    task = _task(run)
    assert [trial["value"] for trial in task["trials"]] == [1.0, 0.666667, 0.0, 0.0]
    assert [cause["id"] for cause in task["causes"]] == [
        INCOMPLETE,
        VOCABULARY,
        SOUTH,
        AREAS,
        ELSEWHERE,
    ]
    return run


def _ok(result: Result) -> None:
    assert result.exit_code == 0, result


def _rule(cli, run: RunPaths, cause: str, ruling: str, reason: str, *flags: str) -> None:
    """Rule scn-plan's `cause` with `rubrica rule`, which must exit 0."""
    argv = ("--run", run.root, "--scenario", PLAN, "--cause", cause, "--ruling", ruling)
    _ok(cli("rule", *argv, "--reason", reason, *flags))


def _ruled(cli, run: RunPaths) -> None:
    """Rule `incomplete` an agent error (entry 0) and r-south a task defect (entry 1)."""
    _rule(cli, run, INCOMPLETE, "agent_error", "the agent timed out")
    _rule(cli, run, SOUTH, "task_defect", "the brief never names south")


def _start(cli, run: RunPaths, sid: str = PLAN) -> Result:
    return cli("fix-start", "--run", run.root, "--scenario", sid)


def _started(sid: str, *causes: str) -> Result:
    return Result(0, f"started: {sid} answers {', '.join(causes)}\n", "")


def _task(run: RunPaths, sid: str = PLAN) -> dict:
    return next(t for t in read_json(run.trials_report)["tasks"] if t["scenario_id"] == sid)


def _files(folder: Path) -> dict[str, bytes]:
    """-> {name: bytes} of each file directly in `folder`."""
    return {path.name: path.read_bytes() for path in sorted(folder.iterdir())}


def _tree(run: RunPaths) -> dict[str, bytes | None]:
    """-> every path under the run: a file's with its bytes, a folder's with None."""
    return {
        path.relative_to(run.root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in sorted(run.root.rglob("*"))
    }


def _refused(cli, run: RunPaths, message: str, sid: str = PLAN) -> None:
    """fix-start on `sid` is exit 2 with `message` on one stderr line, and the run is as it was."""
    before = _tree(run)
    result = _start(cli, run, sid)
    assert result == Result(2, "", f"error: {message}\n"), result
    assert _tree(run) == before


def _weigh_south(task: dict) -> None:
    """The measured weight fix: r-south's weight is 0.5."""
    next(a for a in task["required"] if a["id"] == "r-south")["weight"] = 0.5


def _weigh_areas(task: dict) -> None:
    """r-areas' weight is 0.5."""
    next(a for a in task["required"] if a["id"] == "r-areas")["weight"] = 0.5


def _check(cli, run: RunPaths, sid: str = PLAN) -> Result:
    return cli("fix-check", "--run", run.root, "--scenario", sid)


def _ids(ids) -> str:
    return ", ".join(ids) or "none"


def _passed(*, changed=(), removed=(), sid: str = PLAN) -> Result:
    return Result(0, f"passed: {sid} changed {_ids(changed)} removed {_ids(removed)}\n", "")


def _failed(problem: str, sid: str = PLAN) -> Result:
    return Result(0, f"failed: {sid}: {problem}\n", "")


def _had_its_fix(sid: str = PLAN) -> str:
    return f"{sid} has had its one fix (07-fixes/{sid}/); a task defect after it removes the task"


def _unruled(cause: str) -> str:
    return (
        f"{PLAN}'s cause {cause} has no ruling; rule every assertion cause of {PLAN} before "
        "its fix, since a task_defect ruled after the fix removes the task"
    )


REMOVE_IT = f"{PLAN} is ruled a task defect to remove (--remove); it gets no fix"


# -- a start -------------------------------------------------------------------------
def test_fix_start_records_the_rulings_and_the_copy(run, cli):
    """The record answers the task_defect (entry 1), with the cause as 07-trials.json
    lists it, and before/ holds a byte copy of each instance file and the verdict. It
    is a code command: decisions.md gets no line."""
    _ruled(cli, run)
    entries = rulings.load(run)
    decisions = run.decisions.read_bytes()
    assert _start(cli, run) == _started(PLAN, SOUTH)
    assert validate_artifact(run.fix(PLAN), "fix") == []
    record = read_json(run.fix(PLAN))
    south = next(cause for cause in _task(run)["causes"] if cause["id"] == SOUTH)
    assert record["answered"] == [
        {
            "index": 1,
            "cause_id": SOUTH,
            "reason": entries[1]["reason"],
            "recorded_at": entries[1]["recorded_at"],
            "cause": south,
        }
    ]
    assert (record["schema_version"], record["scenario_id"]) == ("0.1", PLAN)
    assert STAMP.fullmatch(record["started_at"]), record["started_at"]
    assert record["pack_sha256"] == trials.pack_digest(run)
    assert record["check"] is None
    sources = {name: run.instance_dir(PLAN) / name for name in INSTANCE_FILES}
    sources[fixes.VERDICT] = run.verdict(PLAN)
    assert _files(run.fix_before(PLAN)) == {
        name: source.read_bytes() for name, source in sorted(sources.items())
    }
    assert record["before"] == {
        name: hashlib.sha256(source.read_bytes()).hexdigest() for name, source in sources.items()
    }
    assert [path.name for path in run.fixes_dir.iterdir()] == [PLAN]
    assert run.decisions.read_bytes() == decisions
    assert fixes.state(fixes.load(run, PLAN)) == fixes.OPEN
    assert [defect.action for defect in rulings.task_defects(run)] == [rulings.CHECK]
    assert refs.check_fixes(run) == []


def test_fix_start_copies_a_rationale_the_instance_has(run, cli):
    rationale = run.instance_dir(PLAN) / "rationale.md"
    rationale.write_text("The brief lists north and south.\n", encoding="utf-8")
    _ruled(cli, run)
    assert _start(cli, run) == _started(PLAN, SOUTH)
    copy = run.fix_before(PLAN) / "rationale.md"
    assert copy.read_bytes() == rationale.read_bytes()
    digest = hashlib.sha256(rationale.read_bytes()).hexdigest()
    assert read_json(run.fix(PLAN))["before"]["rationale.md"] == digest
    assert validate_artifact(run.fix(PLAN), "fix") == []


def test_check_refs_asks_for_the_check_after_a_start(run, cli):
    """Before the start, check-refs says to fix the task (rule 6a); after it, that the
    fix is open (rule 6b)."""
    _ruled(cli, run)
    fix_it = Finding(
        run.rulings,
        "refs",
        "/rulings/1",
        f"{PLAN} is ruled a task defect ({SOUTH}); fix it once: run rubrica fix-start --run "
        f"{run.root} --scenario {PLAN}, dispatch rb-instantiate for {PLAN} with RUBRICA_FIX=1, "
        f"then run rubrica fix-check --run {run.root} --scenario {PLAN}",
    )
    assert cli("check-refs", "--run", run.root) == Result(1, f"{fix_it}\n", "")
    _ok(_start(cli, run))
    open_fix = Finding(
        run.fix(PLAN),
        "refs",
        "/check",
        f"the fix of {PLAN} is open; dispatch rb-instantiate for {PLAN} with RUBRICA_FIX=1 if "
        f"it has not run, then run rubrica fix-check --run {run.root} --scenario {PLAN}",
    )
    assert cli("check-refs", "--run", run.root) == Result(1, f"{open_fix}\n", "")


def test_fix_start_writes_what_write_fix_writes(run, cli, tmp_path):
    """tests/toy_fix.write_fix stands for fix-start in check-refs' and rule's tests. On
    two copies of the same run, the two write the same fix.json, less its stamp, and
    the same before/, byte for byte."""
    _ruled(cli, run)
    other = RunPaths(tmp_path / "copy" / run.root.name)
    shutil.copytree(run.root, other.root)
    assert _start(cli, run) == _started(PLAN, SOUTH)
    (defect,) = rulings.task_defects(other)
    write_fix(other, PLAN, answered=defect.rulings)
    started, written = read_json(run.fix(PLAN)), read_json(other.fix(PLAN))
    del started["started_at"], written["started_at"]
    assert started == written
    assert _files(run.fix_before(PLAN)) == _files(other.fix_before(PLAN))


def test_fix_start_does_not_wait_on_an_unruled_validity_cause(four, cli):
    """`incomplete` and a validity cause can never be task defects, so they need no
    ruling first. The one fix answers every standing task_defect of its task, in
    07-rulings.json's order."""
    _rule(cli, four, SOUTH, "task_defect", "the brief never names south")
    _rule(cli, four, ELSEWHERE, "agent_error", "the agent built outside the brief")
    _rule(cli, four, AREAS, "task_defect", "the brief does not say every item has an area")
    assert _start(cli, four) == _started(PLAN, SOUTH, AREAS)
    record = read_json(four.fix(PLAN))
    assert [(answer["index"], answer["cause_id"]) for answer in record["answered"]] == [
        (0, SOUTH),
        (2, AREAS),
    ]
    assert fixes.named_ids(record) == ["r-south", "r-areas"]
    assert validate_artifact(four.fix(PLAN), "fix") == []


# -- the refusals, in their order ----------------------------------------------------
def _unlink_the_report(run: RunPaths, harness: Path) -> None:
    run.trials_report.unlink()


def _import_a_trial_without_scoring_it(run: RunPaths, harness: Path) -> None:
    _write(run, harness, "t4", {QUIET: _reference_a(run, QUIET)})
    _import(run, harness / "t4")


def _edit_the_failure_list(run: RunPaths, harness: Path) -> None:
    with run.failures.open("a", encoding="utf-8") as fh:
        fh.write("an edit\n")


def _edit_the_task(run: RunPaths, harness: Path) -> None:
    """06-dataset/ is then not what emit would write: the fix would copy a task smoke
    did not score."""
    fix_task(run, PLAN, _weigh_south)


@pytest.mark.parametrize(
    "stale",
    [
        _unlink_the_report,
        _import_a_trial_without_scoring_it,
        _edit_the_failure_list,
        _edit_the_task,
    ],
    ids=["missing", "a-trial-not-scored", "failures-edited", "dataset-out-of-date"],
)
def test_fix_start_refuses_a_stale_report(run, harness, cli, stale):
    _ruled(cli, run)
    stale(run, harness)
    _refused(
        cli,
        run,
        f"07-trials.json is missing or out of date; run rubrica smoke --run {run.root} first",
    )


def test_fix_start_refuses_after_a_repack(run, cli, tmp_path):
    """A repack that moves no score leaves the report current, but scored with the old pack."""
    _ruled(cli, run)
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    _ok(cli("repack", "--run", run.root, "--pack", pack, "--reason", "a comment"))
    _refused(
        cli,
        run,
        "07-trials.json scored an earlier target pack; run rubrica calibrate, emit and smoke "
        f"--run {run.root} again first",
    )


def _reject(run: RunPaths) -> None:
    listed = read_json(run.scenarios)
    for scenario in listed["scenarios"]:
        if scenario["id"] == PLAN:
            scenario.update(status="rejected", rejected_reason="task_defect")
    write_json(run.scenarios, listed)


def _unbind(run: RunPaths) -> None:
    """scn-plan names a capability the world model does not declare: no binding kind."""
    listed = read_json(run.scenarios)
    for scenario in listed["scenarios"]:
        if scenario["id"] == PLAN:
            scenario["capability_refs"][0]["capability_id"] = "cap-ghost"
    write_json(run.scenarios, listed)


@pytest.mark.parametrize(
    ("sid", "change", "message"),
    [
        ("scn-ghost", None, "scn-ghost is not a case in 07-trials.json"),
        ("../escape", None, "../escape is not a case in 07-trials.json"),
        (
            PLAN,
            _reject,
            f"{PLAN} is not active in 02-scenarios.json (status rejected); a fix applies to "
            "an active task only",
        ),
        (PLAN, _unbind, f"{PLAN} is not artifact-bound; a fix applies to an artifact task only"),
    ],
    ids=["not-a-case", "not-a-safe-id", "not-active", "not-artifact-bound"],
)
def test_fix_start_refuses_a_task_that_is_not_an_active_artifact_case(
    run, cli, sid, change, message
):
    _ruled(cli, run)
    if change is not None:
        change(run)
    _refused(cli, run, message, sid)


def test_fix_start_refuses_a_removal_in_progress(run, cli):
    """A removal that halted after score wrote its part and before propose-seal: the
    next propose-seal rejects the task, so it gets no fix."""
    _ruled(cli, run)
    round_n = run.score_part_rounds()[-1]
    part = read_json(run.score_part(round_n))
    for ruling in part["rulings"]:
        if ruling["scenario_id"] == PLAN:
            ruling.update(status="rejected", rejected_reason="task_defect")
    write_json(run.score_part(round_n), part)
    _refused(
        cli,
        run,
        f"the removal of {PLAN} has started (03-score/round-{round_n}.json rules it "
        "rejected); finish it with the task-defects step, or propose-seal and score-seal, "
        "before ruling again",
    )


@pytest.mark.parametrize("state", ["open", "open-touched", "failed", "passed"])
def test_fix_start_refuses_a_second_fix(run, cli, state):
    """The folder spends the task's one fix, whatever its state. An open fix that has
    changed the instance, and a passed fix before the task is scored again, make
    06-dataset/ out of date too, and the fix is the refusal named."""
    _ruled(cli, run)
    assert _start(cli, run) == _started(PLAN, SOUTH)
    if state == "open-touched":
        fix_task(run, PLAN, _weigh_south)
    elif state == "failed":
        write_check(run, PLAN, checked(run, PLAN, problems=[SEED_CHANGED]))
    elif state == "passed":
        fix_task(run, PLAN, _weigh_south)
        write_check(run, PLAN, checked(run, PLAN, changed=["r-south"]))
        run.verdict(PLAN).unlink()
    _refused(cli, run, _had_its_fix())


def test_a_record_that_is_not_one_still_spends_the_fix(run, cli):
    """The folder is what spends the fix, so a fix.json that does not parse is refused
    the same way."""
    _ruled(cli, run)
    _ok(_start(cli, run))
    run.fix(PLAN).write_text("{", encoding="utf-8")
    _refused(cli, run, _had_its_fix())


@pytest.mark.parametrize(
    ("sid", "rules"),
    [
        (PLAN, ()),
        (PLAN, ((SOUTH, "agent_error"),)),
        (PLAN, ((SOUTH, "task_defect"), (SOUTH, "agent_error"))),
        (QUIET, ()),
    ],
    ids=["no-ruling", "an-agent-error", "ruled-again", "a-task-with-no-cause"],
)
def test_fix_start_refuses_with_no_task_defect(run, cli, sid, rules):
    for cause, ruling in rules:
        _rule(cli, run, cause, ruling, "a reason")
    _refused(cli, run, f"{sid} has no task_defect ruling to fix", sid)


def test_fix_start_refuses_a_task_ruled_with_remove(run, cli):
    _rule(cli, run, INCOMPLETE, "agent_error", "the agent timed out")
    _rule(cli, run, SOUTH, "task_defect", "the brief never names south", "--remove")
    _refused(cli, run, REMOVE_IT)


def _south_gone(run: RunPaths, tmp_path: Path, cli) -> None:
    """t2 runs again with reference_a's files and is imported: the re-score no longer
    finds r-south."""
    again = tmp_path / "again"
    again.mkdir()
    _write(run, again, "t2", {PLAN: _reference_a(run)})
    _ok(cli("smoke", "--run", run.root, "--runs", again))
    assert SOUTH not in [cause["id"] for cause in _task(run)["causes"]]


def test_a_task_defect_whose_cause_is_gone_asks_for_no_fix(run, cli, tmp_path):
    """A fix answers what the trials show. Once a re-score no longer finds r-south, the
    first task_defect on it is history (rulings.task_defects): check-refs asks for
    nothing, and fix-start finds no task_defect to fix."""
    _ruled(cli, run)
    _south_gone(run, tmp_path, cli)
    assert [cause["id"] for cause in _task(run)["causes"]] == [INCOMPLETE]
    assert cli("check-refs", "--run", run.root) == Result(0, "", "")
    _refused(cli, run, f"{PLAN} has no task_defect ruling to fix")


def _ruled_with_south_gone(run: RunPaths, tmp_path: Path, cli) -> list[dict]:
    """r-south (entry 0) and r-areas (entry 1) ruled task defects and f-elsewhere an agent
    error (entry 2); a re-score that no longer finds r-south; then `incomplete` (entry 3)
    and the vocabulary cause (entry 4) ruled agent errors. -> the entries."""
    _rule(cli, run, SOUTH, "task_defect", "the brief never names south")
    _rule(cli, run, AREAS, "task_defect", "the brief does not say every item has an area")
    _rule(cli, run, ELSEWHERE, "agent_error", "the agent built outside the brief")
    _south_gone(run, tmp_path, cli)
    assert [cause["id"] for cause in _task(run)["causes"]] == [
        INCOMPLETE,
        VOCABULARY,
        AREAS,
        ELSEWHERE,
    ]
    _rule(cli, run, INCOMPLETE, "agent_error", "the agent timed out")
    _rule(cli, run, VOCABULARY, "agent_error", "the agent made up an area")
    return rulings.load(run)


def test_the_fix_answers_a_task_defect_whose_cause_is_gone_while_another_is_listed(
    four, cli, tmp_path
):
    """r-areas, still listed, keeps the task's fix, and the fix answers every standing
    task_defect of the task: r-south too, with a null cause, since the report the fix
    starts from does not list it. check-refs then names the open fix, not the rulings."""
    entries = _ruled_with_south_gone(four, tmp_path, cli)
    assert [defect.action for defect in rulings.task_defects(four)] == [rulings.FIX]
    assert _start(cli, four) == _started(PLAN, SOUTH, AREAS)
    assert validate_artifact(four.fix(PLAN), "fix") == []
    record = read_json(four.fix(PLAN))
    areas = next(cause for cause in _task(four)["causes"] if cause["id"] == AREAS)
    assert record["answered"] == [
        {
            "index": i,
            "cause_id": entries[i]["cause_id"],
            "reason": entries[i]["reason"],
            "recorded_at": entries[i]["recorded_at"],
            "cause": cause,
        }
        for i, cause in ((0, None), (1, areas))
    ]
    assert fixes.named_ids(record) == ["r-south", "r-areas"]
    open_fix = Finding(
        four.fix(PLAN),
        "refs",
        "/check",
        f"the fix of {PLAN} is open; dispatch rb-instantiate for {PLAN} with RUBRICA_FIX=1 if "
        f"it has not run, then run rubrica fix-check --run {four.root} --scenario {PLAN}",
    )
    assert cli("check-refs", "--run", four.root) == Result(1, f"{open_fix}\n", "")


def test_a_passed_fix_spends_the_answer_whose_cause_was_gone(four, cli, tmp_path):
    """The fix changes r-south, which a null-cause answer names, and r-areas, and
    fix-check passes it. Once the task is challenged, calibrated, emitted and scored
    again, neither answered ruling stands: the r-south one is not read as a task_defect
    after the fix, and the task is not to be removed. r-areas is still found, and asks
    for a ruling since its fix: that is check-refs' one line."""
    entries = _ruled_with_south_gone(four, tmp_path, cli)
    _ok(_start(cli, four))
    fix_task(four, PLAN, _weigh_south)
    fix_task(four, PLAN, _weigh_areas)
    assert _check(cli, four) == _passed(changed=["r-south", "r-areas"])
    # fix-check removed the verdict of the passed fix; rb-challenge judges the task again.
    assert not four.verdict(PLAN).exists()
    write_json(four.verdict(PLAN), toy_artifact_verdict(PLAN))
    for argv in (
        ("calibrate", "--run", four.root),
        ("emit", "--run", four.root, "--format", "aeh"),
        ("smoke", "--run", four.root),
    ):
        _ok(cli(*argv))
    assert [cause["id"] for cause in _task(four)["causes"]] == [
        INCOMPLETE,
        VOCABULARY,
        AREAS,
        ELSEWHERE,
    ]
    stand = rulings.standing(four, rulings.load(four))
    assert (PLAN, SOUTH) not in stand
    assert (PLAN, AREAS) not in stand
    assert stand[(PLAN, ELSEWHERE)] == entries[2]
    assert rulings.task_defects(four) == []
    assert rulings.task_defect_ids(four) == []
    tasks = read_json(four.trials_report)["tasks"]
    i = next(k for k, task in enumerate(tasks) if task["scenario_id"] == PLAN)
    j = [cause["id"] for cause in tasks[i]["causes"]].index(AREAS)
    since = Finding(
        four.trials_report,
        "refs",
        f"/tasks/{i}/causes/{j}",
        f"the cause {AREAS} of {PLAN} has no ruling since its fix (the fix answered "
        f"task_defect: {entries[1]['reason']}); rule it with rubrica rule --run {four.root} "
        f"--scenario {PLAN} --cause {AREAS} --ruling {'|'.join(rulings.RULINGS)} --reason TEXT",
    )
    assert cli("check-refs", "--run", four.root) == Result(1, f"{since}\n", "")


def test_fix_start_refuses_while_an_assertion_cause_has_no_ruling(four, cli):
    """A task_defect ruled after the fix is a second one, and removes the task, so each
    assertion cause of the task is ruled before its fix starts. The first one with no
    ruling, in the report's order, is named: r-areas, then f-elsewhere."""
    _rule(cli, four, SOUTH, "task_defect", "the brief never names south")
    _refused(cli, four, _unruled(AREAS))
    _rule(cli, four, AREAS, "agent_error", "the agent built outside the areas")
    _refused(cli, four, _unruled(ELSEWHERE))
    _rule(cli, four, ELSEWHERE, "agent_error", "the agent built outside the brief")
    assert _start(cli, four) == _started(PLAN, SOUTH)


def test_fix_start_refuses_a_standing_pack_defect(run, cli, tmp_path):
    """A pack defect on the pack the trials were scored with is fixed first. Once the
    pack is another one and the trials are scored with it, that ruling no longer holds
    the fix back."""
    _rule(cli, run, INCOMPLETE, "pack_defect", "the pack's timeout is too short")
    _rule(cli, run, SOUTH, "task_defect", "the brief never names south")
    _refused(
        cli,
        run,
        f"{PLAN} {INCOMPLETE} is ruled a pack defect; fix the pack first, with rubrica repack",
    )
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    _ok(cli("repack", "--run", run.root, "--pack", pack, "--reason", "the pack is fixed"))
    for argv in (
        ("calibrate", "--run", run.root),
        ("emit", "--run", run.root, "--format", "aeh"),
        ("smoke", "--run", run.root),
    ):
        _ok(cli(*argv))
    assert _start(cli, run) == _started(PLAN, SOUTH)


def test_fix_start_refuses_an_assertion_cause_to_rule_again(four, cli, tmp_path):
    """r-areas is ruled a pack defect, and still found after the repack and the re-score:
    check-refs asks to rule it again. A task_defect ruled on it after the fix would be a
    second one, and remove the task, so the fix waits for that ruling, as for a cause
    with none. Once it is ruled again, the fix starts."""
    _rule(cli, four, SOUTH, "task_defect", "the brief never names south")
    _rule(cli, four, AREAS, "pack_defect", "the parser drops the area of an item")
    _rule(cli, four, ELSEWHERE, "agent_error", "the agent built outside the brief")
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    _ok(cli("repack", "--run", four.root, "--pack", pack, "--reason", "the parser is fixed"))
    for argv in (
        ("calibrate", "--run", four.root),
        ("emit", "--run", four.root, "--format", "aeh"),
        ("smoke", "--run", four.root),
    ):
        _ok(cli(*argv))
    assert AREAS in [cause["id"] for cause in _task(four)["causes"]]
    again = (
        f"{PLAN} {AREAS} was ruled a pack defect, and it is still found after the pack "
        "changed; rule it again"
    )
    checked_refs = cli("check-refs", "--run", four.root)
    assert checked_refs.exit_code == 1, checked_refs
    assert again in checked_refs.stdout, checked_refs
    _refused(
        cli,
        four,
        f"{again} before its fix, since a task_defect ruled after the fix removes the task",
    )
    _rule(cli, four, AREAS, "agent_error", "the agent left the area out")
    assert _start(cli, four) == _started(PLAN, SOUTH)


def _reseed(run: RunPaths) -> None:
    verdict = read_json(run.verdict(PLAN))
    verdict["verdict"] = "re-seed"
    write_json(run.verdict(PLAN), verdict)


def _no_verdict(run: RunPaths) -> None:
    run.verdict(PLAN).unlink()


def _failing_calibration(run: RunPaths) -> None:
    verdict = read_json(run.calibration(PLAN))
    verdict.update(ok=False, findings=[{"file": "task.json", "message": "a probe scored high"}])
    write_json(run.calibration(PLAN), verdict)


def _out_of_date_calibration(run: RunPaths) -> None:
    fix_task(run, PLAN, _weigh_south)


@pytest.mark.parametrize(
    ("change", "state"),
    [
        (_reseed, "challenge verdict re-seed, calibration pass"),
        (_no_verdict, "challenge verdict none, calibration pass"),
        (_failing_calibration, "challenge verdict accept, calibration fail"),
        (_out_of_date_calibration, "challenge verdict accept, calibration out_of_date"),
    ],
    ids=["re-seed", "no-verdict", "failing-calibration", "out-of-date-calibration"],
)
def test_the_last_refusal_holds_the_instance_to_what_smoke_scored(
    run, cli, monkeypatch, change, state
):
    """While 06-dataset/ is current, each case 07-trials.json lists is accepted with a
    passing calibration (refs.check_dataset's rule 6), so the last refusal guards the
    copy behind the out-of-date one: it is reached here with check_dataset stubbed out."""
    _ruled(cli, run)
    change(run)
    monkeypatch.setattr(refs, "check_dataset", lambda run: [])
    assert rulings.fix_refusal(run, PLAN) == (
        f"{PLAN}'s instance is not accepted with a passing calibration ({state}); a fix "
        "starts from the task smoke scored"
    )


def test_fix_refusal_is_none_for_a_task_whose_fix_may_start(run, cli):
    _ruled(cli, run)
    assert rulings.fix_refusal(run, PLAN) is None
    assert not run.fixes_dir.exists()


# -- writing ---------------------------------------------------------------------------
def test_fix_start_writes_nothing_on_a_refusal(run, cli):
    """The refusals come before any write: no 07-fixes/ folder is made, and a leftover
    temporary folder stays as it was until a start clears it."""
    _rule(cli, run, SOUTH, "task_defect", "the brief never names south", "--remove")
    _refused(cli, run, REMOVE_IT)
    assert not run.fixes_dir.exists()
    leftover = run.fixes_dir / f".{PLAN}.tmp"
    (leftover / "before").mkdir(parents=True)
    (leftover / "fix.json").write_text("{", encoding="utf-8")
    _refused(cli, run, REMOVE_IT)
    assert (leftover / "fix.json").read_text(encoding="utf-8") == "{"


@pytest.mark.parametrize("shape", ["folder", "file"])
def test_fix_start_clears_a_leftover_temporary_folder(run, cli, shape):
    """A start that halted leaves 07-fixes/.<sid>.tmp, which is no record. The next
    start clears it and writes the record afresh."""
    _ruled(cli, run)
    leftover = run.fixes_dir / f".{PLAN}.tmp"
    if shape == "folder":
        (leftover / "before").mkdir(parents=True)
        (leftover / "before" / "stray.txt").write_text("a halted start\n", encoding="utf-8")
        (leftover / "fix.json").write_text("{", encoding="utf-8")
    else:
        run.fixes_dir.mkdir()
        leftover.write_text("a halted start\n", encoding="utf-8")
    assert _start(cli, run) == _started(PLAN, SOUTH)
    assert [path.name for path in run.fixes_dir.iterdir()] == [PLAN]
    assert sorted(_files(run.fix_before(PLAN))) == sorted([*INSTANCE_FILES, fixes.VERDICT])
    assert validate_artifact(run.fix(PLAN), "fix") == []


@pytest.mark.parametrize(
    "target",
    ["07-rulings.json", "07-trials.json", f"04-instances/{PLAN}/task.json", "07-fixes"],
)
def test_fix_start_unreadable_inputs_are_exit_2(run, cli, target):
    """A file or folder fix-start reads that cannot be read (chmod 000) is exit 2 with
    one stderr line, and no record is written."""
    _ruled(cli, run)
    path = run.root / target
    if target == "07-fixes":
        (path / f".{PLAN}.tmp").mkdir(parents=True)
    mode = stat.S_IMODE(path.stat().st_mode)
    path.chmod(0)
    try:
        result = _start(cli, run)
    finally:
        path.chmod(mode)
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert result.stderr.startswith("error: "), result
    assert len(result.stderr.splitlines()) == 1, result
    assert not run.fix_dir(PLAN).exists()


# -- the check ---------------------------------------------------------------------------
UNCHANGED_SOUTH = "assertion r-south is named by the fix's rulings but did not change"


def _fixing(cli, run: RunPaths) -> None:
    """Rule scn-plan (_ruled) and start its fix, which answers r-south's task_defect."""
    _ruled(cli, run)
    assert _start(cli, run) == _started(PLAN, SOUTH)


def _drop_south(task: dict) -> None:
    task["required"] = [a for a in task["required"] if a["id"] != "r-south"]


def _own(run: RunPaths) -> dict[str, str]:
    """-> the sha256 of each own file (fixes.OWN_FILES) of scn-plan's instance that exists."""
    return {
        name: hashlib.sha256(path.read_bytes()).hexdigest()
        for name in fixes.OWN_FILES
        if (path := run.instance_dir(PLAN) / name).is_file()
    }


def _check_of(run: RunPaths) -> dict:
    """-> the check fix-check recorded in scn-plan's record, less its UTC stamp."""
    assert validate_artifact(run.fix(PLAN), "fix") == []
    check = dict(read_json(run.fix(PLAN))["check"])
    assert STAMP.fullmatch(check.pop("checked_at")), check
    return check


def _is_the_copy(run: RunPaths) -> None:
    """scn-plan's instance and its verdict are the copy under before/, byte for byte."""
    copy = _files(run.fix_before(PLAN))
    verdict = copy.pop(fixes.VERDICT)
    assert _files(run.instance_dir(PLAN)) == copy
    assert run.verdict(PLAN).read_bytes() == verdict


def _failed_line(run: RunPaths, problem: str) -> Finding:
    """-> check-refs' rule 6c line for scn-plan's failed fix, at its record."""
    return Finding(
        run.fix(PLAN),
        "refs",
        "/check",
        f"the fix of {PLAN} failed its check ({problem}); remove it: dispatch rb-score with "
        f"RUBRICA_REJECT={PLAN}, then propose-seal and score-seal, then rubrica emit --format "
        "aeh and rubrica smoke",
    )


def _open_line(run: RunPaths) -> Finding:
    """-> check-refs' rule 6b line for scn-plan's open fix, at its record."""
    return Finding(
        run.fix(PLAN),
        "refs",
        "/check",
        f"the fix of {PLAN} is open; dispatch rb-instantiate for {PLAN} with RUBRICA_FIX=1 if "
        f"it has not run, then run rubrica fix-check --run {run.root} --scenario {PLAN}",
    )


def _after_a_pass(run: RunPaths, record: Finding | None = None) -> str:
    """-> check-refs' stdout after scn-plan's fix passed: the task has no verdict, so its
    calibration and its case are out of date, and the record names the first step left.
    No rule-6 line: the passed fix spent the task_defect. `record` is the record's line
    in place of that one."""
    root = run.root
    emit_again = f"re-run `rubrica emit --run {root} --format aeh`, which writes 06-dataset/ again"
    lines = [
        Finding(run.instance_dir(PLAN), "refs", "", f"instance {PLAN} has no verdict"),
        Finding(
            run.calibration(PLAN),
            "refs",
            "",
            f"the calibration verdict is out of date: 04-instances/{PLAN}/task.json has "
            "changed, or gone, since it was written; re-run `rubrica calibrate --run`, which "
            "writes the verdict again",
        ),
        Finding(
            run.dataset_case(PLAN),
            "refs",
            "",
            f"emit would not write the case {PLAN} now: it has no accept challenge verdict; "
            f"{emit_again}",
        ),
        Finding(
            run.dataset_case(PLAN) / "annotations.yaml",
            "refs",
            "/rubrica/task",
            f"the task in annotations.yaml is not 04-instances/{PLAN}/task.json as it is now; "
            f"{emit_again}",
        ),
        record
        or Finding(
            run.fix(PLAN),
            "refs",
            "/check",
            f"the fix of {PLAN} passed; finish it: dispatch rb-challenge for {PLAN}, then run "
            f"rubrica calibrate --run {root}, rubrica emit --run {root} --format aeh and "
            f"rubrica smoke --run {root}",
        ),
    ]
    return "".join(f"{line}\n" for line in lines)


def test_fix_check_passes_a_fix_that_removes_the_named_assertion(run, cli):
    """The challenge verdict is removed, then the pass is recorded: the verdict's answer
    for r-south names an assertion the task no longer has. Its copy stays in before/."""
    _fixing(cli, run)
    verdict = run.verdict(PLAN).read_bytes()
    fix_task(run, PLAN, _drop_south)
    assert _check(cli, run) == _passed(removed=["r-south"])
    assert _check_of(run) == {
        "ok": True,
        "problems": [],
        "changed": [],
        "removed": ["r-south"],
        "after": _own(run),
    }
    assert fixes.state(fixes.load(run, PLAN)) == fixes.PASSED
    assert not run.verdict(PLAN).exists()
    assert (run.fix_before(PLAN) / fixes.VERDICT).read_bytes() == verdict
    assert "r-south" not in [a["id"] for a in read_json(run.artifact_task(PLAN))["required"]]
    assert rulings.task_defects(run) == []
    assert cli("check-refs", "--run", run.root) == Result(1, _after_a_pass(run), "")


def test_fix_check_passes_a_weight_change(run, cli):
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    assert _check(cli, run) == _passed(changed=["r-south"])
    assert _check_of(run) == {
        "ok": True,
        "problems": [],
        "changed": ["r-south"],
        "removed": [],
        "after": _own(run),
    }
    assert not run.verdict(PLAN).exists()
    assert cli("check-refs", "--run", run.root) == Result(1, _after_a_pass(run), "")


def test_fix_check_lets_the_references_and_rationale_change(run, cli):
    """The references and rationale.md are free to change, and a rationale the copy
    lacks may be written. `after` records each own file as it was checked."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    graph = read_json(run.reference_b(PLAN))
    graph["records"][0]["fields"]["name"] = "survey the north site first"
    write_json(run.reference_b(PLAN), graph)
    run.rationale(PLAN).write_text("South weighs half: the brief names it once.\n", "utf-8")
    assert _check(cli, run) == _passed(changed=["r-south"])
    check = _check_of(run)
    assert check["ok"] is True
    assert check["after"] == _own(run)
    assert sorted(check["after"]) == sorted([*INSTANCE_FILES, "rationale.md"])
    assert run.rationale(PLAN).is_file()


def _compact(path: Path) -> None:
    """Rewrite the JSON at `path` with the same value and other bytes."""
    value = json.loads(path.read_bytes())
    path.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
    assert json.loads(path.read_bytes()) == value


def test_fix_check_fails_a_seed_with_equal_json_but_other_bytes(run, cli):
    """Rule 1 is bytes, not meaning. The failure is recorded, then the copy is put back,
    and check-refs then asks for the task's removal (rule 6c)."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    _compact(run.seed(PLAN))
    after = _own(run)
    assert _check(cli, run) == _failed(SEED_CHANGED)
    assert _check_of(run) == {
        "ok": False,
        "problems": [SEED_CHANGED],
        "changed": ["r-south"],
        "removed": [],
        "after": after,
    }
    assert fixes.state(fixes.load(run, PLAN)) == fixes.FAILED
    _is_the_copy(run)
    assert [defect.action for defect in rulings.task_defects(run)] == [rulings.REMOVE]
    expected = f"{_failed_line(run, SEED_CHANGED)}\n"
    assert cli("check-refs", "--run", run.root) == Result(1, expected, "")


def test_fix_check_fails_an_untouched_instance(run, cli):
    """A fix that changes nothing does not answer its ruling (rule 5)."""
    _fixing(cli, run)
    assert _check(cli, run) == _failed(UNCHANGED_SOUTH)
    assert _check_of(run) == {
        "ok": False,
        "problems": [UNCHANGED_SOUTH],
        "changed": [],
        "removed": [],
        "after": _own(run),
    }
    _is_the_copy(run)
    expected = f"{_failed_line(run, UNCHANGED_SOUTH)}\n"
    assert cli("check-refs", "--run", run.root) == Result(1, expected, "")


def test_fix_check_fails_an_added_assertion(run, cli):
    def add(task: dict) -> None:
        _weigh_south(task)
        task["required"].append({**task["required"][0], "id": "r-north-again"})

    _fixing(cli, run)
    fix_task(run, PLAN, add)
    added = "task.json adds assertion r-north-again; a fix adds nothing"
    assert _check(cli, run) == _failed(added)
    assert _check_of(run)["problems"] == [added]
    _is_the_copy(run)


def test_fix_check_fails_an_assertion_moved_to_forbidden(run, cli):
    """An id moved from one list to the other counts as added (rule 3), even a named one."""

    def move(task: dict) -> None:
        south = next(a for a in task["required"] if a["id"] == "r-south")
        task["required"].remove(south)
        task["forbidden"].append(south)

    _fixing(cli, run)
    fix_task(run, PLAN, move)
    added = "task.json adds assertion r-south; a fix adds nothing"
    assert _check(cli, run) == _failed(added)
    check = _check_of(run)
    assert check["problems"][0] == added
    assert check["removed"] == ["r-south"]
    _is_the_copy(run)


def _weigh_north(task: dict) -> None:
    task["required"][0]["weight"] = 0.5


def _drop_north(task: dict) -> None:
    del task["required"][0]


def _reword_elsewhere(task: dict) -> None:
    task["forbidden"][0]["rationale"] = "a build item outside the brief is not asked for"


@pytest.mark.parametrize(
    ("edit", "aid"),
    [(_weigh_north, "r-north"), (_drop_north, "r-north"), (_reword_elsewhere, "f-elsewhere")],
    ids=["a-weight", "a-removal", "a-forbidden-rationale"],
)
def test_fix_check_fails_a_change_to_an_unnamed_assertion(run, cli, edit, aid):
    """Only the named assertions may change or be removed (rule 4)."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    fix_task(run, PLAN, edit)
    unnamed = f"assertion {aid} changed, but no answered ruling names it"
    assert _check(cli, run) == _failed(unnamed)
    assert _check_of(run)["problems"] == [unnamed]
    _is_the_copy(run)


def test_fix_check_fails_a_reordered_list(run, cli):
    """The unnamed assertions keep their order: r-north and r-areas swapped is a change
    to each of them."""

    def swap(task: dict) -> None:
        _weigh_south(task)
        required = task["required"]
        required[0], required[2] = required[2], required[0]

    _fixing(cli, run)
    fix_task(run, PLAN, swap)
    first = "assertion r-north changed, but no answered ruling names it"
    assert _check(cli, run) == _failed(first)
    assert _check_of(run)["problems"] == [
        first,
        "assertion r-areas changed, but no answered ruling names it",
    ]
    _is_the_copy(run)


def _new_contract(task: dict) -> None:
    task["contract"] = "rubrica-artifact/v2"


def _wider_vocabulary(task: dict) -> None:
    task["vocabulary"]["item"]["area"].append("east")


def _a_new_key(task: dict) -> None:
    task["notes"] = "south weighs half"


@pytest.mark.parametrize(
    ("edit", "key"),
    [(_new_contract, "contract"), (_wider_vocabulary, "vocabulary"), (_a_new_key, "notes")],
    ids=["contract", "vocabulary", "an-added-key"],
)
def test_fix_check_fails_a_changed_contract_or_vocabulary(run, cli, edit, key):
    """task.json's keys other than required and forbidden stay as they were (rule 2)."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    fix_task(run, PLAN, edit)
    changed = f"task.json's {key} changed; a fix changes only the named assertions"
    assert _check(cli, run) == _failed(changed)
    assert _check_of(run)["problems"][0] == changed
    _is_the_copy(run)


def _unknown_kind(run: RunPaths) -> str:
    def edit(task: dict) -> None:
        next(a for a in task["required"] if a["id"] == "r-south")["kind"] = "nope"

    fix_task(run, PLAN, edit)
    return (
        f"[refs] 04-instances/{PLAN}/task.json: required[1]: unknown assertion kind 'nope'; "
        "the vocabulary is closed (count, every, reach, differ, distinct_values, all_of)"
    )


def _not_json(run: RunPaths) -> str:
    run.artifact_task(PLAN).write_text("{", encoding="utf-8")
    return (
        "task.json is not JSON: Expecting property name enclosed in double quotes: line 1 "
        "column 2 (char 1)"
    )


def _task_gone(run: RunPaths) -> str:
    run.artifact_task(PLAN).unlink()
    return "task.json is not JSON: it is gone"


@pytest.mark.parametrize(
    "spoil", [_unknown_kind, _not_json, _task_gone], ids=["refs-finding", "not-json", "gone"]
)
def test_fix_check_fails_a_task_that_does_not_validate(run, cli, spoil):
    """A finding of validate or check-refs on the instance is a problem (rule 6), named by
    its path in the run. A task.json that is not JSON is the first problem."""
    _fixing(cli, run)
    problem = spoil(run)
    assert _check(cli, run) == _failed(problem)
    assert _check_of(run)["problems"][0] == problem
    _is_the_copy(run)


def test_a_failed_fix_removes_an_own_file_the_copy_lacks(run, cli):
    """An artifact instance holds no expected.json, so the fix fails; the copy has no
    rationale.md or expected.json, so the restore removes both."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    run.rationale(PLAN).write_text("South weighs half.\n", encoding="utf-8")
    write_json(run.expected(PLAN), {})
    stray = (
        f"[refs] 04-instances/{PLAN}/expected.json: scenario {PLAN} is artifact-bound, so its "
        "instance holds task.json, reference_a.json and reference_b.json beside its seed, not "
        "expected.json"
    )
    assert _check(cli, run) == _failed(stray)
    check = _check_of(run)
    assert check["problems"] == [stray]
    assert sorted(check["after"]) == sorted([*INSTANCE_FILES, "rationale.md", "expected.json"])
    assert not run.rationale(PLAN).exists()
    assert not run.expected(PLAN).exists()
    _is_the_copy(run)


@pytest.mark.parametrize("outcome", ["passed", "failed"])
def test_fix_check_refuses_a_second_check(run, cli, outcome):
    """A fix is checked once. A failed fix whose instance is the copy has nothing to put
    back, so it is refused too."""
    _fixing(cli, run)
    if outcome == "passed":
        fix_task(run, PLAN, _weigh_south)
    _ok(_check(cli, run))
    stamp = read_json(run.fix(PLAN))["check"]["checked_at"]
    before = _tree(run)
    message = f"the fix of {PLAN} was checked at {stamp} ({outcome}); it is checked once"
    assert _check(cli, run) == Result(2, "", f"error: {message}\n")
    assert _tree(run) == before


def _leftover(run: RunPaths) -> None:
    (run.fixes_dir / f".{PLAN}.tmp" / "before").mkdir(parents=True)


@pytest.mark.parametrize(
    ("sid", "change"),
    [(PLAN, None), (PLAN, _leftover), (QUIET, None), ("../escape", None)],
    ids=["not-started", "a-leftover-temporary-folder", "another-task", "not-a-safe-id"],
)
def test_fix_check_refuses_with_no_open_fix(run, cli, sid, change):
    _ruled(cli, run)
    if change is not None:
        change(run)
    before = _tree(run)
    message = f"{sid} has no open fix; run rubrica fix-start first"
    assert _check(cli, run, sid) == Result(2, "", f"error: {message}\n")
    assert _tree(run) == before


def test_fix_check_restores_a_failed_fix_again(run, cli):
    """An instance changed after its fix failed is put back, and the record stays as it
    was: check-refs names each file until then, and only rule 6c after."""
    _fixing(cli, run)
    _ok(_check(cli, run))
    record = run.fix(PLAN).read_bytes()
    fix_task(run, PLAN, _weigh_south)
    run.rationale(PLAN).write_text("a second try\n", encoding="utf-8")
    run.verdict(PLAN).unlink()
    names = cli("check-refs", "--run", run.root).stdout
    for name in ("task.json", "rationale.md"):
        assert f"04-instances/{PLAN}/{name} is not the copy before the fix" in names
    assert _check(cli, run) == Result(0, f"restored: {PLAN}\n", "")
    _is_the_copy(run)
    assert run.fix(PLAN).read_bytes() == record
    expected = f"{_failed_line(run, UNCHANGED_SOUTH)}\n"
    assert cli("check-refs", "--run", run.root) == Result(1, expected, "")


def test_a_failed_check_that_halts_in_the_restore_is_put_back_again(run, cli, monkeypatch):
    """The fix's task is good, its seed is not, and it wrote a rationale.md the copy lacks.
    fix-check writes the failed record before it puts the copy back, so a check that halts
    in the restore, after task.json, leaves a failed fix, never an open one: it is not
    checked again, so the fix's task never passes on the seed's copy, and it is not
    dispatched again, though the instance may look untouched. check-refs names each file
    that is not the copy and asks for the removal (rule 6c); the next fix-check puts the
    copy back."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    _compact(run.seed(PLAN))
    _write_rationale(run)
    copied: list[str] = []
    write = fixes.write_bytes_atomic

    def halt(path, data, **options):
        if "task.json" in copied:
            raise OSError("the disk is full")
        copied.append(Path(path).name)
        return write(path, data, **options)

    monkeypatch.setattr(fixes, "write_bytes_atomic", halt)
    assert _check(cli, run) == Result(2, "", "error: the disk is full\n")
    monkeypatch.undo()
    assert "task.json" in copied
    assert fixes.state(fixes.load(run, PLAN)) == fixes.FAILED
    assert _check_of(run)["problems"] == [SEED_CHANGED]
    assert run.rationale(PLAN).is_file()
    assert fixes.untouched(run, PLAN) is False
    put_back = Finding(
        run.rationale(PLAN),
        "refs",
        "",
        f"04-instances/{PLAN}/rationale.md is not the copy before the fix; run rubrica "
        f"fix-check --run {run.root} --scenario {PLAN} to put it back",
    )
    halted = f"{put_back}\n{_failed_line(run, SEED_CHANGED)}\n"
    assert cli("check-refs", "--run", run.root) == Result(1, halted, "")
    record = run.fix(PLAN).read_bytes()
    assert _check(cli, run) == Result(0, f"restored: {PLAN}\n", "")
    _is_the_copy(run)
    assert run.fix(PLAN).read_bytes() == record
    stamp = read_json(run.fix(PLAN))["check"]["checked_at"]
    once = f"the fix of {PLAN} was checked at {stamp} (failed); it is checked once"
    assert _check(cli, run) == Result(2, "", f"error: {once}\n")
    expected = f"{_failed_line(run, SEED_CHANGED)}\n"
    assert cli("check-refs", "--run", run.root) == Result(1, expected, "")


def test_a_failed_check_that_halts_before_its_verdict_goes_back_is_not_open(run, cli, monkeypatch):
    """Every own file is back when the restore halts, so the instance is untouched. The
    record already says failed, so the fix is not open: it is not dispatched again, and
    check-refs asks for the removal (rule 6c)."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    _compact(run.seed(PLAN))
    write = fixes.write_bytes_atomic

    def halt(path, data, **options):
        if Path(path) == run.verdict(PLAN):
            raise OSError("the disk is full")
        return write(path, data, **options)

    monkeypatch.setattr(fixes, "write_bytes_atomic", halt)
    assert _check(cli, run) == Result(2, "", "error: the disk is full\n")
    monkeypatch.undo()
    assert fixes.untouched(run, PLAN) is True
    assert fixes.state(fixes.load(run, PLAN)) == fixes.FAILED
    expected = f"{_failed_line(run, SEED_CHANGED)}\n"
    assert cli("check-refs", "--run", run.root) == Result(1, expected, "")


def test_a_restore_that_halts_in_a_write_leaves_the_file_whole(run, cli, monkeypatch):
    """restore writes each file of the copy to a temporary file beside its place, then
    moves it over the place (artifacts.write_bytes_atomic). A check that halts in the move
    of task.json leaves the fix's task.json whole and no temporary file, never part of
    one or the other. check-refs names it, and the next fix-check puts the copy back."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    _compact(run.seed(PLAN))
    fixed = run.artifact_task(PLAN).read_bytes()
    replace = os.replace

    def halt(source, target):
        if Path(target) == run.artifact_task(PLAN):
            raise OSError("the disk is full")
        return replace(source, target)

    monkeypatch.setattr(os, "replace", halt)
    assert _check(cli, run) == Result(2, "", "error: the disk is full\n")
    monkeypatch.undo()
    assert fixes.state(fixes.load(run, PLAN)) == fixes.FAILED
    assert run.artifact_task(PLAN).read_bytes() == fixed
    names = sorted(path.name for path in run.instance_dir(PLAN).iterdir())
    assert names == sorted(set(_files(run.fix_before(PLAN))) - {fixes.VERDICT})
    put_back = (
        f"04-instances/{PLAN}/task.json is not the copy before the fix; run rubrica "
        f"fix-check --run {run.root} --scenario {PLAN} to put it back"
    )
    assert put_back in cli("check-refs", "--run", run.root).stdout
    assert _check(cli, run) == Result(0, f"restored: {PLAN}\n", "")
    _is_the_copy(run)


def test_a_pass_that_halts_before_its_record_is_checked_again(run, cli, monkeypatch):
    """The verdict is removed before the record says passed. A check that halts between
    the two leaves an open fix with no verdict: check-refs names the open fix (rule 6b),
    and the next check passes it again, since the instance is as it was, and writes the
    record. The other order would leave a passed fix with its old verdict, and a fix is
    checked once."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    halted: list[Path] = []
    write = fixes.write_json

    def halt(path, payload):
        if Path(path) == run.fix(PLAN) and not halted:
            halted.append(Path(path))
            raise OSError("the disk is full")
        return write(path, payload)

    monkeypatch.setattr(fixes, "write_json", halt)
    assert _check(cli, run) == Result(2, "", "error: the disk is full\n")
    monkeypatch.undo()
    assert halted == [run.fix(PLAN)]
    assert fixes.state(fixes.load(run, PLAN)) == fixes.OPEN
    assert not run.verdict(PLAN).exists()
    halted_refs = Result(1, _after_a_pass(run, _open_line(run)), "")
    assert cli("check-refs", "--run", run.root) == halted_refs
    assert _check(cli, run) == _passed(changed=["r-south"])
    assert fixes.state(fixes.load(run, PLAN)) == fixes.PASSED
    assert not run.verdict(PLAN).exists()
    assert cli("check-refs", "--run", run.root) == Result(1, _after_a_pass(run), "")


def _malformed_task(run: RunPaths) -> list[str]:
    run.artifact_task(PLAN).write_text("{", encoding="utf-8")
    why = "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
    task = f"04-instances/{PLAN}/task.json"
    return [f"task.json is not JSON: {why}", f"[refs] {task}: malformed JSON in {task}: {why}"]


def _no_task(run: RunPaths) -> list[str]:
    run.artifact_task(PLAN).unlink()
    instance = f"04-instances/{PLAN}"
    # validate's line, then check-refs': the order fix-check gathers them in.
    return [
        "task.json is not JSON: it is gone",
        f"[schema] {instance}/expected.json: missing artifact: {instance}/expected.json",
        f"[refs] {instance}/task.json: scenario {PLAN} is artifact-bound, but its instance has "
        "no task.json; an artifact instance holds seed.json, task.json, reference_a.json and "
        "reference_b.json",
    ]


@pytest.mark.parametrize("spoil", [_malformed_task, _no_task], ids=["not-json", "gone"])
def test_a_problem_line_names_no_absolute_path(run, cli, spoil):
    """A line fix-check copies from validate or check-refs names each path from the run
    root, in its message too, so the record does not say where the run sits."""
    _fixing(cli, run)
    problems = spoil(run)
    assert _check(cli, run) == _failed(problems[0])
    assert _check_of(run)["problems"] == problems
    assert str(run.root) not in run.fix(PLAN).read_text(encoding="utf-8")
    _is_the_copy(run)


def _record_not_json(run: RunPaths) -> str:
    run.fix(PLAN).write_text("{", encoding="utf-8")
    return (
        f"{run.fix_dir(PLAN)} is not a fix record: malformed JSON in {run.fix(PLAN)}: "
        "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
    )


def _copy_changed(run: RunPaths) -> str:
    copy = run.fix_before(PLAN) / "seed.json"
    copy.write_bytes(copy.read_bytes() + b"\n")
    return (
        f"07-fixes/{PLAN}/before/seed.json is not the copy fix-start made (its sha256 "
        "changed); the fix cannot be checked against it"
    )


def _copy_gone(run: RunPaths) -> str:
    (run.fix_before(PLAN) / "task.json").unlink()
    return (
        f"07-fixes/{PLAN}/before/task.json is not the copy fix-start made (it is gone); the "
        "fix cannot be checked against it"
    )


def _another_file_not_json(run: RunPaths) -> str:
    """check-refs reads nothing else while a file of the run does not parse, so it could
    not hold the instance to its rules."""
    run.verdict(QUIET).write_text("{", encoding="utf-8")
    unreadable = Finding(
        run.verdict(QUIET),
        "refs",
        "",
        f"malformed JSON in {run.verdict(QUIET)}: Expecting property name enclosed in double "
        "quotes: line 1 column 2 (char 1)",
    )
    return (
        f"the fix of {PLAN} cannot be checked while check-refs names a file it cannot read: "
        f"{unreadable}"
    )


@pytest.mark.parametrize(
    "spoil",
    [_record_not_json, _copy_changed, _copy_gone, _another_file_not_json],
    ids=["record-not-json", "copy-changed", "copy-gone", "another-file-not-json"],
)
def test_fix_check_refuses_an_input_it_cannot_trust(run, cli, spoil):
    """Exit 2, one stderr line, and nothing written."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    message = spoil(run)
    before = _tree(run)
    assert _check(cli, run) == Result(2, "", f"error: {message}\n")
    assert _tree(run) == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
@pytest.mark.parametrize(
    "target",
    [
        f"07-fixes/{PLAN}/fix.json",
        f"07-fixes/{PLAN}/before/seed.json",
        f"04-instances/{PLAN}/task.json",
        f"05-verdicts/{PLAN}.json",
        "07-rulings.json",
    ],
)
def test_fix_check_unreadable_inputs_are_exit_2(run, cli, target):
    """A file fix-check reads that cannot be read (chmod 000) is exit 2 with one stderr
    line, and the fix stays open, with nothing written."""
    _fixing(cli, run)
    fix_task(run, PLAN, _weigh_south)
    path = run.root / target
    mode = stat.S_IMODE(path.stat().st_mode)
    before = _tree(run)
    path.chmod(0)
    try:
        result = _check(cli, run)
    finally:
        path.chmod(mode)
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert result.stderr.startswith("error: "), result
    assert len(result.stderr.splitlines()) == 1, result
    assert _tree(run) == before
    assert fixes.state(fixes.load(run, PLAN)) == fixes.OPEN


def _seed_other_bytes(run: RunPaths) -> None:
    _compact(run.seed(PLAN))


def _task_edited_back(run: RunPaths) -> None:
    task = run.artifact_task(PLAN).read_bytes()
    fix_task(run, PLAN, _weigh_south)
    run.artifact_task(PLAN).write_bytes(task)


def _task_a_link(run: RunPaths) -> None:
    """The same bytes, through a link: not the instance's own file."""
    run.artifact_task(PLAN).unlink()
    run.artifact_task(PLAN).symlink_to(run.fix_before(PLAN) / "task.json")


def _write_rationale(run: RunPaths) -> None:
    run.rationale(PLAN).write_text("why\n", encoding="utf-8")


@pytest.mark.parametrize(
    ("change", "untouched"),
    [
        (None, True),
        (lambda run: fix_task(run, PLAN, _weigh_south), False),
        (_task_edited_back, True),
        (_seed_other_bytes, False),
        (lambda run: run.reference_b(PLAN).unlink(), False),
        (_write_rationale, False),
        (lambda run: write_json(run.expected(PLAN), {}), False),
        (_task_a_link, False),
        (lambda run: run.verdict(PLAN).unlink(), True),
    ],
    ids=[
        "as-started",
        "task-edited",
        "task-edited-back",
        "seed-other-bytes",
        "a-reference-gone",
        "a-rationale-the-copy-lacks",
        "an-expected-json",
        "task-a-link",
        "the-verdict-gone",
    ],
)
def test_untouched_is_true_until_an_own_file_changes(
    run, cli, change: Callable[[RunPaths], None] | None, untouched
):
    """Each own file is the copy's bytes, and none exists that the copy lacks. The
    challenge verdict is not an own file."""
    _fixing(cli, run)
    if change is not None:
        change(run)
    assert fixes.untouched(run, PLAN) is untouched


@pytest.mark.parametrize(
    ("edits", "expected"),
    [
        ((_weigh_areas,), _passed(changed=["r-areas"])),
        ((_weigh_south, _weigh_areas), _passed(changed=["r-south", "r-areas"])),
        (
            (_weigh_south,),
            _failed("assertion r-areas is named by the fix's rulings but did not change"),
        ),
    ],
    ids=["r-south-as-it-was", "r-south-changed", "r-areas-as-it-was"],
)
def test_a_null_cause_answer_need_not_change_its_assertion(four, cli, tmp_path, edits, expected):
    """Rule 5 holds only an answer whose cause is a 07-trials.json entry. r-south's answer
    has a null cause, since the re-score lost it: the fix may leave r-south as it was, or
    change it (rule 4 lets it). r-areas, still listed, must change."""
    _ruled_with_south_gone(four, tmp_path, cli)
    assert _start(cli, four) == _started(PLAN, SOUTH, AREAS)
    for edit in edits:
        fix_task(four, PLAN, edit)
    assert _check(cli, four) == expected
    assert validate_artifact(four.fix(PLAN), "fix") == []
