"""A task ruled a task defect at gate 4, and its removal.

A task_defect ruling in force on an assertion cause (rulings.names_a_task_defect)
and made with `rubrica rule --remove` removes its task (rulings.task_defect_ids).
The removal is a rejection through rb-score, with `rejected_reason`
`task_defect`, dispatched with `RUBRICA_REJECT` as for a failed calibration.
Then propose-seal and score-seal, `emit --format aeh` and smoke.

check-refs holds the reason to its evidence (refs._task_defect_findings): a
scenario rejected as `task_defect` must be an artifact scenario that
rulings.task_defect_ids names. That set is read from 07-rulings.json alone,
because a removed task's causes leave 07-trials.json. Otherwise the finding is
on 02-scenarios.json, at the scenario's rejected_reason.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import pytest

from rubrica import cli as rubrica_cli
from rubrica import refs, rulings
from rubrica.artifacts import read_json, write_json
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.refs import gate_4_findings
from tests.harness_run import build_toy_trials_run
from tests.toy import SIDS, build_toy_run
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run
from tests.toy_fix import checked, write_fix
from tests.unit.test_trials import _three_trials

PLAN, QUIET = ARTIFACT_SIDS
SOUTH = "assertion:r-south"
# The two rows that scn-plan covers and no other scenario does: its cell, and
# the goal, whose row needs a scenario of hop depth 2.
PLAN_ROWS = ("cell:cap-plan/oc-plan-ok", "goal:goal-plan")
STAMP = "2026-12-28T09:00:00Z"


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


def _entry(sid: str, cause: str, ruling: str, *, remove: bool = False) -> dict:
    return {
        "scenario_id": sid,
        "cause_id": cause,
        "ruling": ruling,
        **({"remove": True} if remove else {}),
        "reason": "ruled by hand",
        "recorded_at": STAMP,
        "pack_sha256": None,
    }


def _write_rulings(run: RunPaths, *entries: dict) -> None:
    """Write 07-rulings.json by hand: task_defect_ids reads this file alone."""
    write_json(
        run.rulings,
        {
            "schema_version": "0.1",
            "run_id": read_json(run.manifest)["run_id"],
            "rulings": list(entries),
        },
    )


def _reject(run: RunPaths, sid: str) -> int:
    """Reject `sid` as task_defect in 02-scenarios.json. -> its index there."""
    doc = read_json(run.scenarios)
    [i] = [i for i, scenario in enumerate(doc["scenarios"]) if scenario["id"] == sid]
    doc["scenarios"][i].update(status="rejected", rejected_reason="task_defect")
    write_json(run.scenarios, doc)
    return i


def _findings(run: RunPaths) -> list[Finding]:
    return refs._task_defect_findings(run, read_json(run.world_model), read_json(run.scenarios))


def _rejected_as_task_defect(run: RunPaths, i: int, sid: str, problem: str) -> Finding:
    return Finding(
        run.scenarios,
        "refs",
        f"/scenarios/{i}/rejected_reason",
        f"scenario {sid} is rejected as task_defect, but {problem}; that reason records a "
        "gate-4 ruling",
    )


# -- the rule -----------------------------------------------------------------------
def test_a_task_defect_rejection_with_a_ruling_is_clean(tmp_path):
    run = build_toy_artifact_run(tmp_path / "runs")
    _write_rulings(
        run,
        _entry(PLAN, "incomplete", "agent_error"),
        _entry(PLAN, SOUTH, "task_defect", remove=True),
    )
    _reject(run, PLAN)
    assert _findings(run) == []


NO_RULING_IN_FORCE = {
    "no rulings file": (),
    "overruled": (
        _entry(PLAN, SOUTH, "task_defect", remove=True),
        _entry(PLAN, SOUTH, "agent_error"),
    ),
    "on a validity cause": (_entry(PLAN, "validity:dangling", "task_defect", remove=True),),
    "on another scenario": (_entry(QUIET, SOUTH, "task_defect", remove=True),),
}


@pytest.mark.parametrize("entries", list(NO_RULING_IN_FORCE.values()), ids=list(NO_RULING_IN_FORCE))
def test_a_task_defect_rejection_with_no_ruling_is_a_finding(tmp_path, entries):
    """No task_defect on an assertion cause of the task stands in 07-rulings.json
    (rulings.standing, rulings.names_a_task_defect): a task_defect on a cause that is
    not an assertion cause names no task defect."""
    run = build_toy_artifact_run(tmp_path / "runs")
    if entries:
        _write_rulings(run, *entries)
    i = _reject(run, PLAN)
    expected = _rejected_as_task_defect(
        run, i, PLAN, "07-rulings.json has no task_defect ruling in force for it"
    )
    assert _findings(run) == [expected]
    # check-refs reaches it: the rule is one of check_calibration's.
    assert expected in refs.check_all(run)


def test_a_removal_ruled_before_a_task_defect_asked_for_a_fix_reads_clean(tmp_path):
    """A task_defect with no `remove` and no fix record, on a task rejected as
    task_defect: a removal finished when every task_defect removed its task. Its ruling
    stands, so the rejection has its evidence, though the ruling would ask for a fix on
    an active task."""
    run = build_toy_artifact_run(tmp_path / "runs")
    _write_rulings(
        run, _entry(PLAN, "incomplete", "agent_error"), _entry(PLAN, SOUTH, "task_defect")
    )
    _reject(run, PLAN)
    assert rulings.task_defect_ids(run) == []
    assert _findings(run) == []


def _scored_and_ruled(tmp_path, cli) -> RunPaths:
    """The toy trials run, scored, with `incomplete` an agent error (entry 0) and r-south
    a task defect (entry 1)."""
    run = build_toy_trials_run(tmp_path / "runs")
    harness = tmp_path / "harness"
    harness.mkdir()
    _three_trials(run, harness)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    rulings.record(run, PLAN, "incomplete", "agent_error", "the agent timed out")
    rulings.record(run, PLAN, SOUTH, "task_defect", "the brief never names south")
    return run


def test_a_rejection_after_a_passed_fix_with_no_new_ruling_is_a_finding(tmp_path, cli):
    """The passed fix spent the task_defect it answered (rulings.standing). Rejecting the
    task as task_defect needs a task_defect ruled after the fix."""
    run = _scored_and_ruled(tmp_path, cli)
    entries = rulings.load(run)
    write_fix(run, PLAN, answered=[(1, entries[1])], check=checked(run, PLAN, changed=["r-south"]))
    i = _reject(run, PLAN)
    assert _findings(run) == [
        _rejected_as_task_defect(
            run, i, PLAN, "07-rulings.json has no task_defect ruling in force for it since its fix"
        )
    ]
    _write_rulings(run, *entries, _entry(PLAN, SOUTH, "task_defect"))
    assert _findings(run) == []


@pytest.mark.parametrize("state", ["open", "failed", "not-a-record"])
def test_a_rejection_after_an_open_or_failed_fix_reads_clean(tmp_path, cli, state):
    """Their task_defects stand. A record that is not one is check_fixes' to name."""
    run = _scored_and_ruled(tmp_path, cli)
    check = checked(run, PLAN, problems=["seed.json changed"]) if state == "failed" else None
    write_fix(run, PLAN, answered=[(1, rulings.load(run)[1])], check=check)
    if state == "not-a-record":
        run.fix(PLAN).write_text("{}", encoding="utf-8")
    _reject(run, PLAN)
    assert _findings(run) == []


def test_a_task_defect_rejection_of_a_tool_scenario_is_a_finding(tmp_path):
    """Only an artifact task has trials to rule on, even with a ruling in force for it."""
    run = build_toy_run(tmp_path / "runs", upto="challenge")
    sid = SIDS[0]
    _write_rulings(run, _entry(sid, SOUTH, "task_defect", remove=True))
    i = _reject(run, sid)
    assert _findings(run) == [
        _rejected_as_task_defect(run, i, sid, "it is not an artifact scenario")
    ]


# -- a rulings file that cannot be read --------------------------------------------
@pytest.mark.parametrize(
    ("text", "why"),
    [("[]", "[] is not of type 'object'"), ("{", None)],
    ids=["a-json-array", "not-json"],
)
def test_a_rulings_file_that_is_not_a_rulings_document_is_exit_2(tmp_path, cli, text, why):
    """Read for the rejection with no 07-trials.json, where gate 4's own rules read
    nothing: a person wrote it, so it is a usage error, not a finding."""
    run = build_toy_artifact_run(tmp_path / "runs")
    _reject(run, PLAN)
    run.rulings.write_text(text, encoding="utf-8")
    result = cli("check-refs", "--run", run.root)
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert result.stderr.startswith(f"error: {run.rulings} is not a rulings document: ")
    if why is not None:
        assert result.stderr == f"error: {run.rulings} is not a rulings document: {why}\n"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_a_rulings_file_that_cannot_be_opened_is_exit_2(tmp_path, cli):
    run = build_toy_artifact_run(tmp_path / "runs")
    _reject(run, PLAN)
    _write_rulings(run, _entry(PLAN, SOUTH, "task_defect"))
    run.rulings.chmod(0o000)
    try:
        result = cli("check-refs", "--run", run.root)
    finally:
        run.rulings.chmod(0o644)
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert str(run.rulings) in result.stderr


def test_the_rulings_file_is_not_read_with_no_task_defect_rejection(tmp_path, cli):
    run = build_toy_artifact_run(tmp_path / "runs")
    run.rulings.write_text("[]", encoding="utf-8")
    assert cli("check-refs", "--run", run.root) == Result(0, "", "")


# -- the removal path ---------------------------------------------------------------
def test_the_removal_path_on_the_toy_run(tmp_path, cli):
    """Rule, reject through score's part, seal, emit and smoke, with no model call.

    The toy trials run with test_trials' three trials imported and scored, and
    scn-plan's two causes ruled: `incomplete` an agent error, and
    `assertion:r-south` a task defect with --remove, which check-refs says to remove
    without a fix. rb-score's part is the one a dispatch with the task_defect notice
    writes: scn-plan rejected as `task_defect`, scn-quiet still active, and a
    `task_defect` hole for each row only scn-plan covered.
    """
    run = build_toy_trials_run(tmp_path / "runs")
    harness = tmp_path / "harness"
    harness.mkdir()
    _three_trials(run, harness)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    for cause, ruling, flags in (
        ("incomplete", "agent_error", ()),
        (SOUTH, "task_defect", ("--remove",)),
    ):
        ruled = cli(
            "rule",
            "--run",
            run.root,
            "--scenario",
            PLAN,
            "--cause",
            cause,
            "--ruling",
            ruling,
            "--reason",
            f"ruled {ruling} by a test",
            *flags,
        )
        recorded = " ".join(("recorded:", PLAN, cause, ruling, *flags))
        assert ruled == Result(0, f"{recorded}\n", ""), ruled
    remove_it = Finding(
        run.rulings,
        "refs",
        "/rulings/1",
        f"{PLAN} is ruled a task defect ({SOUTH}) to remove without a fix; remove it: dispatch "
        f"rb-score with RUBRICA_REJECT={PLAN}, then propose-seal and score-seal, then rubrica "
        "emit --format aeh and rubrica smoke",
    )
    assert cli("check-refs", "--run", run.root) == Result(1, f"{remove_it}\n", "")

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

    # The dataset still holds scn-plan's case, and check-refs names it.
    stale = Finding(
        run.dataset_case(PLAN),
        "refs",
        "",
        f"emit would not write the case {PLAN} now: it is not an active artifact scenario with "
        f"an instance folder; {refs.reemit(run)}",
    )
    assert cli("check-refs", "--run", run.root) == Result(1, f"{stale}\n", "")

    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    assert not run.dataset_case(PLAN).exists()
    assert run.scenario_ids_with_cases() == [QUIET]

    smoked = cli("smoke", "--run", run.root)
    assert smoked == Result(
        0,
        f"{run.replay_report}\n{run.trials_report}\n{run.failures}\n",
        f"note: 3 stored trial(s) of {PLAN} are left out: it is not a case of 06-dataset\n",
    ), smoked
    assert [task["scenario_id"] for task in read_json(run.trials_report)["tasks"]] == [QUIET]

    assert rulings.task_defect_ids(run) == [PLAN]
    assert gate_4_findings(run) == []
    assert cli("check-refs", "--run", run.root) == Result(0, "", "")
