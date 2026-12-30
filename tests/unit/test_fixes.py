"""`rubrica fix-start`: the start of a task's one fix at gate 4 (fixes.start, rulings.fix_refusal).

A first task_defect on a task's assertion cause asks for one fix of the task.
`rubrica fix-start --run RUN --scenario SID` starts it. It writes
07-fixes/<sid>/: a byte copy of the instance and its challenge verdict under
before/, and fix.json, which records each standing task_defect of the task as
answered. It refuses, at exit 2 with one stderr line and nothing written, a
task whose fix cannot start now (rulings.fix_refusal).

The tests run on the toy trials run (tests/harness_run.py) with test_trials'
three trials imported and scored: scn-plan has the causes `incomplete` (t3
timed out) and `assertion:r-south` (t2 wrote only the north item), and
scn-quiet has none. The fourth trial, measured, has a north, a south and an
east build item, and adds `validity:vocabulary`, `assertion:r-areas` and
`assertion:f-elsewhere`.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import stat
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
    """The fix changes r-south, which a null-cause answer names, and passes. Once the task
    is challenged, calibrated, emitted and scored again, neither answered ruling stands:
    the r-south one is not read as a task_defect after the fix, and the task is not to be
    removed. r-areas is still found, and asks for a ruling since its fix."""
    entries = _ruled_with_south_gone(four, tmp_path, cli)
    _ok(_start(cli, four))
    fix_task(four, PLAN, _weigh_south)
    write_check(four, PLAN, checked(four, PLAN, changed=["r-south"]))
    # fix-check removes the verdict of a passed fix, and rb-challenge judges the task again.
    four.verdict(PLAN).unlink()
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
    checked_refs = cli("check-refs", "--run", four.root)
    assert checked_refs.exit_code == 1, checked_refs
    assert f"the cause {AREAS} of {PLAN} has no ruling since its fix" in checked_refs.stdout
    assert "remove it" not in checked_refs.stdout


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
