"""A task's one fix, end to end on the toy run, and the removal when the fix fails.

Each test runs on the toy trials run (tests/harness_run.py) with test_trials'
three trials imported and scored by `smoke --runs`: scn-plan has the causes
`incomplete` (t3 timed out) and `assertion:r-south` (t2 wrote only the north
item), and scn-quiet has none. A person rules with `rubrica rule`, and the code
commands run as the console and rb-orchestrate run them. No model is called:
fix_task stands in for the rb-instantiate dispatch that makes the fix, a
challenge verdict written as toy_artifact_verdict writes one stands in for
rb-challenge, and a score part written as a dispatch with the task_defect
notice writes one stands in for rb-score.

After each step that has a line of its own, the test holds check-refs' whole
stdout: that is the guidance a person follows from one step to the next.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable

import pytest

from rubrica import cli as rubrica_cli
from rubrica import rulings
from rubrica.artifacts import read_json, write_json
from rubrica.brief import FIXES_HEADER, GATE_4_PASSES
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.refs import check_fixes, check_rulings, gate_4_findings
from tests.harness_run import build_toy_trials_run
from tests.toy_artifact import toy_artifact_answers, toy_artifact_verdict
from tests.toy_fix import fix_task
from tests.unit.test_fixes import (
    INCOMPLETE,
    PLAN,
    QUIET,
    SEED_CHANGED,
    SOUTH,
    Result,
    _after_a_pass,
    _check,
    _compact,
    _drop_south,
    _failed,
    _failed_line,
    _is_the_copy,
    _open_line,
    _passed,
    _rule,
    _ruled,
    _start,
    _started,
    _task,
    _weigh_south,
)
from tests.unit.test_refs_rulings import REMOVE_IT, _fix_it, _on_ruling, _remove_it, _unfinished
from tests.unit.test_refs_task_defect import PLAN_ROWS, _findings
from tests.unit.test_trials import _three_trials

# The keys of an entry `rubrica rule` writes for a task_defect with no --remove: the
# keys every ruling had before --remove was added.
NO_REMOVE_KEYS = {"scenario_id", "cause_id", "ruling", "reason", "recorded_at", "pack_sha256"}
NOT_A_CASE = f"note: 3 stored trial(s) of {PLAN} are left out: it is not a case of 06-dataset\n"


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
def scored(tmp_path, cli) -> RunPaths:
    """The toy trials run with test_trials' three trials imported and scored by smoke --runs."""
    run = build_toy_trials_run(tmp_path / "runs")
    harness = tmp_path / "harness"
    harness.mkdir()
    _three_trials(run, harness)
    smoked = cli("smoke", "--run", run.root, "--runs", harness)
    assert smoked == Result(0, _smoked(run), ""), smoked
    task = _task(run)
    assert [trial["value"] for trial in task["trials"]] == [1.0, 0.666667, 0.0]
    assert [cause["id"] for cause in task["causes"]] == [INCOMPLETE, SOUTH]
    return run


def _smoked(run: RunPaths) -> str:
    """-> what smoke prints: the paths of the three reports it writes."""
    return f"{run.replay_report}\n{run.trials_report}\n{run.failures}\n"


def _check_refs(cli, run: RunPaths) -> Result:
    return cli("check-refs", "--run", run.root)


def _says(*findings: Finding) -> Result:
    """-> check-refs' Result when it prints `findings`, in order, and nothing else."""
    return Result(1, "".join(f"{finding}\n" for finding in findings), "")


CLEAN = Result(0, "", "")


# -- the lines of the dataset between the fix and the re-score ------------------------------
def _calibration_out_of_date(run: RunPaths) -> Finding:
    return Finding(
        run.calibration(PLAN),
        "refs",
        "",
        f"the calibration verdict is out of date: 04-instances/{PLAN}/task.json has changed, "
        "or gone, since it was written; re-run `rubrica calibrate --run`, which writes the "
        "verdict again",
    )


def _emit_again(run: RunPaths) -> str:
    """-> the repair each 06-dataset line names, typed out here so its wording is held too."""
    return f"re-run `rubrica emit --run {run.root} --format aeh`, which writes 06-dataset/ again"


def _case_not_current(run: RunPaths, why: str) -> Finding:
    return Finding(run.dataset_case(PLAN), "refs", "", f"{why}; {_emit_again(run)}")


def _annotations_not_current(run: RunPaths) -> Finding:
    return Finding(
        run.dataset_case(PLAN) / "annotations.yaml",
        "refs",
        "/rubrica/task",
        f"the task in annotations.yaml is not 04-instances/{PLAN}/task.json as it is now; "
        f"{_emit_again(run)}",
    )


def _scored_an_older_dataset(run: RunPaths) -> list[Finding]:
    """-> check-refs' lines once emit has written 06-dataset/ again, before smoke."""
    pointer = "/dataset_index_sha256"
    return [
        Finding(
            run.replay_report,
            "refs",
            pointer,
            "the replay predates the current 06-dataset; run rubrica smoke again",
        ),
        Finding(
            run.trials_report,
            "refs",
            pointer,
            "07-trials.json scored an older 06-dataset; run rubrica smoke again",
        ),
    ]


def _notes(north: str, south: str) -> str:
    """-> calibrate's stderr for scn-plan's fixed task: its two probes that moved."""
    return "".join(
        f"note: calibration of {PLAN} changed: {probe} 0.666667 -> {score}\n"
        for probe, score in (("wrong_r-north", north), ("wrong_r-south", south))
    )


def _fix_and_finish(
    cli, run: RunPaths, edit: Callable[[dict], object], passed: Result, answers: list[dict]
) -> str:
    """Rule scn-plan, fix it with `edit`, and finish the fix up to smoke. -> calibrate's stderr.

    `incomplete` is ruled an agent error (entry 0) and r-south a task defect
    (entry 1), which asks for a fix (rule 6a). fix-start opens it (rule 6b), and
    fix-check passes `edit`'s task with `passed`. The pass removed the old
    verdict, so the record names the challenge first. rb-challenge's verdict,
    with `answers`, is validated; then the record names calibrate, emit and
    smoke until emit has written the case again, and check-refs names the
    replay and the report until smoke has scored it.
    """
    _ruled(cli, run)
    assert _check_refs(cli, run) == _says(_fix_it(run, 1, SOUTH))
    assert _start(cli, run) == _started(PLAN, SOUTH)
    assert _check_refs(cli, run) == _says(_open_line(run))
    fix_task(run, PLAN, edit)
    assert _check(cli, run) == passed
    assert not run.verdict(PLAN).exists()
    assert _check_refs(cli, run) == Result(1, _after_a_pass(run), "")

    write_json(run.verdict(PLAN), toy_artifact_verdict(PLAN, artifact_answers=answers))
    assert cli("validate", "--run", run.root, "--stage", "challenge") == CLEAN
    no_calibration = (
        f"emit would not write the case {PLAN} now: it has no current, passing calibration verdict"
    )
    assert _check_refs(cli, run) == _says(
        _calibration_out_of_date(run),
        _case_not_current(run, no_calibration),
        _annotations_not_current(run),
        _unfinished(run, 2),
    )
    calibrated = cli("calibrate", "--run", run.root)
    assert (calibrated.exit_code, calibrated.stdout) == (0, ""), calibrated
    older = (
        f"the case was emitted from an older calibration of {PLAN} "
        f"(05-calibration/{PLAN}.json changed)"
    )
    assert _check_refs(cli, run) == _says(
        _case_not_current(run, older),
        _annotations_not_current(run),
        _unfinished(run, 2),
    )
    emitted = cli("emit", "--run", run.root, "--format", "aeh")
    assert emitted == Result(0, f"{run.dataset_case(PLAN)}\n{run.dataset_case(QUIET)}\n", "")
    assert _check_refs(cli, run) == _says(*_scored_an_older_dataset(run))
    assert cli("smoke", "--run", run.root) == Result(0, _smoked(run), "")
    return calibrated.stderr


# -- a passed fix ---------------------------------------------------------------------------
def test_the_fix_path_on_the_toy_run(scored, cli):
    """The fix removes r-south. rb-challenge answers for the three assertions the task
    has now. After the re-score t2 scores 1.0, the one cause left is `incomplete`, whose
    agent_error stands, and the r-south ruling the fix answered is history: gate 4 is
    clear."""
    answers = [a for a in toy_artifact_answers(PLAN) if a["assertion_id"] != "r-south"]
    assert [a["assertion_id"] for a in answers] == ["r-north", "r-areas", "f-elsewhere"]
    notes = _fix_and_finish(cli, scored, _drop_south, _passed(removed=["r-south"]), answers)
    assert notes == _notes("0.5", "none")
    task = _task(scored)
    assert [trial["value"] for trial in task["trials"]] == [1.0, 1.0, 0.0]
    assert task["mean"] == 0.666667
    assert [cause["id"] for cause in task["causes"]] == [INCOMPLETE]
    entries = rulings.load(scored)
    assert rulings.standing(scored, entries) == {(PLAN, INCOMPLETE): entries[0]}
    assert rulings.task_defects(scored) == []
    assert gate_4_findings(scored) == []
    assert _check_refs(cli, scored) == CLEAN


def test_a_weight_fix_leaves_the_cause_to_rule_again(scored, cli, tmp_path):
    """A cause can survive the fix that answered it. The fix sets r-south's weight to 0.5:
    t2 scores 0.8 and r-south is still found, so rule 3 asks for a new ruling on it, since
    its fix. The `incomplete`
    agent_error stands. An agent_error on r-south leaves gate 4 clear; a task_defect
    instead is a second one, after the fix, and asks for the task's removal (rule 6d)."""
    passed = _passed(changed=["r-south"])
    notes = _fix_and_finish(cli, scored, _weigh_south, passed, toy_artifact_answers(PLAN))
    assert notes == _notes("0.6", "0.8")
    task = _task(scored)
    assert [trial["value"] for trial in task["trials"]] == [1.0, 0.8, 0.0]
    assert task["mean"] == 0.6
    assert [cause["id"] for cause in task["causes"]] == [INCOMPLETE, SOUTH]
    entries = rulings.load(scored)
    assert rulings.standing(scored, entries) == {(PLAN, INCOMPLETE): entries[0]}
    since = Finding(
        scored.trials_report,
        "refs",
        "/tasks/0/causes/1",
        f"the cause {SOUTH} of {PLAN} has no ruling since its fix (the fix answered "
        f"task_defect: {entries[1]['reason']}); rule it with rubrica rule --run {scored.root} "
        f"--scenario {PLAN} --cause {SOUTH} --ruling {'|'.join(rulings.RULINGS)} --reason TEXT",
    )
    assert _check_refs(cli, scored) == _says(since)

    other = RunPaths(tmp_path / "copy" / scored.root.name)
    shutil.copytree(scored.root, other.root)
    _rule(cli, scored, SOUTH, "agent_error", "south weighs half now, and the agent missed it")
    assert _check_refs(cli, scored) == CLEAN

    _rule(cli, other, SOUTH, "task_defect", "south is still not in the brief")
    assert rulings.task_defect_ids(other) == [PLAN]
    after = _on_ruling(
        other, 2, f"{PLAN} is ruled a task defect ({SOUTH}) after its fix; {REMOVE_IT}"
    )
    assert _check_refs(cli, other) == _says(after)


# -- the removal ---------------------------------------------------------------------------
def _remove(cli, run: RunPaths) -> None:
    """Remove scn-plan by the removal path, then hold the run to its end state.

    rb-score's part is the one a dispatch with the task_defect notice writes:
    scn-plan rejected as `task_defect`, scn-quiet still active, and a
    `task_defect` hole for each row only scn-plan covered. Then propose-seal and
    score-seal. From the seal on, the rejection has its evidence (no
    refs._task_defect_findings line), and check-refs names only the case emit
    would not write now; then emit, which leaves the case out, and smoke. Gate
    4 is then clear, and scn-quiet stays: still active, a case of 06-dataset
    and a task of 07-trials.json.
    """
    holes = [
        {
            "ref": ref,
            "reason": "task_defect",
            "justification": f"{PLAN}, the row's only task, was ruled a task defect at gate 4",
        }
        for ref in PLAN_ROWS
    ]
    write_json(
        run.score_part(1),
        {
            "schema_version": "0.1",
            "round": 1,
            "rulings": [
                {"scenario_id": PLAN, "status": "rejected", "rejected_reason": "task_defect"},
                {"scenario_id": QUIET, "status": "active"},
            ],
            "holes": holes,
            "verdict": "converged",
        },
    )
    assert cli("propose-seal", "--run", run.root) == Result(0, f"{run.scenarios}\n", "")
    sealed = cli("score-seal", "--run", run.root, "--round", 1)
    assert sealed == Result(0, f"{run.coverage_round(1)}\n", ""), sealed
    assert read_json(run.coverage_latest)["holes"] == holes
    assert _findings(run) == []
    not_active = (
        f"emit would not write the case {PLAN} now: it is not an active artifact scenario "
        "with an instance folder"
    )
    assert _check_refs(cli, run) == _says(_case_not_current(run, not_active))
    emitted = cli("emit", "--run", run.root, "--format", "aeh")
    assert emitted == Result(0, f"{run.dataset_case(QUIET)}\n", "")
    assert not run.dataset_case(PLAN).exists()
    assert cli("smoke", "--run", run.root) == Result(0, _smoked(run), NOT_A_CASE)

    scenarios = {s["id"]: s for s in read_json(run.scenarios)["scenarios"]}
    assert (scenarios[PLAN]["status"], scenarios[PLAN]["rejected_reason"]) == (
        "rejected",
        "task_defect",
    )
    assert scenarios[QUIET]["status"] == "active"
    assert run.scenario_ids_with_cases() == [QUIET]
    assert [task["scenario_id"] for task in read_json(run.trials_report)["tasks"]] == [QUIET]
    assert gate_4_findings(run) == []
    assert _check_refs(cli, run) == CLEAN


def test_a_failed_fix_goes_the_removal_path(scored, cli):
    """The fix removes r-south but rewrites seed.json's bytes, so fix-check fails it and
    puts the copy back. The task is then to be removed (rule 6c), by the same steps as a
    removal with no fix."""
    _ruled(cli, scored)
    assert _start(cli, scored) == _started(PLAN, SOUTH)
    fix_task(scored, PLAN, _drop_south)
    _compact(scored.seed(PLAN))
    assert _check(cli, scored) == _failed(SEED_CHANGED)
    _is_the_copy(scored)
    assert rulings.task_defect_ids(scored) == [PLAN]
    assert _check_refs(cli, scored) == _says(_failed_line(scored, SEED_CHANGED))
    _remove(cli, scored)


def test_a_removal_with_remove_on_the_toy_run(scored, cli):
    """A task_defect ruled with --remove asks for the removal with no fix (rule 6d), and
    no fix is ever started."""
    for cause, ruling, reason, flags in (
        (INCOMPLETE, "agent_error", "the agent timed out", ()),
        (SOUTH, "task_defect", "the brief never names south", ("--remove",)),
    ):
        argv = ("--scenario", PLAN, "--cause", cause, "--ruling", ruling, "--reason", reason)
        ruled = cli("rule", "--run", scored.root, *argv, *flags)
        recorded = " ".join(("recorded:", PLAN, cause, ruling, *flags))
        assert ruled == Result(0, f"{recorded}\n", ""), ruled
    assert rulings.task_defect_ids(scored) == [PLAN]
    assert _check_refs(cli, scored) == _says(_remove_it(scored, 1))
    _remove(cli, scored)
    assert not scored.fixes_dir.exists()
    # Read from 07-rulings.json alone: the removed task's causes have left 07-trials.json.
    assert rulings.task_defect_ids(scored) == [PLAN]


# -- a run whose task_defect has no `remove` key ----------------------------------------------
def test_an_older_removal_with_no_remove_key_reads_clean(scored, cli):
    """A removal finished before a first task_defect asked for a fix reads clean. Then
    every task_defect removed its task, a ruling had no `remove` key, and the removal left
    no fix record. Its ruling still stands, so the
    rejection has its evidence: check-refs names no rejection (refs._task_defect_findings)
    and no fix, and the gate-4 brief has no Fixes part."""
    _ruled(cli, scored)
    assert set(rulings.load(scored)[1]) == NO_REMOVE_KEYS
    _remove(cli, scored)
    assert not scored.fixes_dir.exists()
    assert _findings(scored) == []
    assert check_rulings(scored) == []
    assert check_fixes(scored) == []
    shown = cli("gate-brief", "--run", scored.root, "--gate", 4)
    assert (shown.exit_code, shown.stderr) == (0, ""), shown
    lines = shown.stdout.splitlines()
    assert FIXES_HEADER not in lines
    assert GATE_4_PASSES in lines


def test_an_older_task_defect_with_no_remove_key_asks_for_a_fix(scored, cli):
    """A task_defect ruled with no `remove` key before a first one asked for a fix, on a
    task that is still active, now asks for the task's one fix (rule 6a), not for its
    removal."""
    _ruled(cli, scored)
    entries = rulings.load(scored)
    assert set(entries[1]) == NO_REMOVE_KEYS
    assert rulings.task_defects(scored) == [
        rulings.TaskDefect(PLAN, rulings.FIX, ((1, entries[1]),))
    ]
    assert rulings.task_defect_ids(scored) == []
    assert _check_refs(cli, scored) == _says(_fix_it(scored, 1, SOUTH))
