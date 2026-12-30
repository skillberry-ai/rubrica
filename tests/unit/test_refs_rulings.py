"""check-refs' gate-4 rules (refs.check_rulings), and the lines gate 4 is held to.

Once smoke has written 07-trials.json, gate 4 needs an imported trial for each
active artifact task, a score for each trial, and a ruling in force in
07-rulings.json for each cause the report lists. A ruling in force is a finding
while it still asks for work: a task_defect on a cause that is not an assertion
cause, a pack_defect on a cause the report still lists, and a task_defect on a
task that is still active. A ruling on a cause the report no longer lists is
history, and is not read. refs.gate_4_findings is the replay's not-ok rule,
check_trials, check_stored_trials and check_rulings, with no repeats.

The tests run on the toy trials run (tests/harness_run.py) with test_trials'
three trials imported and scored: scn-plan has the causes `incomplete` (its
trial t3 timed out) and `assertion:r-south` (t2 wrote only the north item),
and scn-quiet has none.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from rubrica import cli as rubrica_cli
from rubrica import refs, rulings, trials
from rubrica.artifacts import read_json, write_json
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.refs import (
    check_all,
    check_fixes,
    check_rulings,
    gate_4_findings,
    replay_differences,
)
from tests.harness_run import build_toy_trials_run
from tests.toy_artifact import ARTIFACT_SIDS, toy_artifact_verdict
from tests.toy_fix import checked, fix_task, write_check, write_fix
from tests.unit.test_repack import COMMENT, _new_pack
from tests.unit.test_trials import _reference_a, _three_trials, _write

PLAN, QUIET = ARTIFACT_SIDS
INCOMPLETE, SOUTH = "incomplete", "assertion:r-south"
STAMP = "2026-12-28T09:00:00Z"
# Another active artifact task, made active after its first was rejected: it has
# no instance folder, no case and no trial.
AGAIN = "scn-again"
# What one trial's stored file says once it is edited after the import.
CHANGED = "its stored files changed since import; import it again"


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
    """The folder the harness run folders of a test are written in."""
    folder = tmp_path / "harness"
    folder.mkdir()
    return folder


@pytest.fixture
def scored(tmp_path, harness, cli) -> RunPaths:
    """The toy trials run with the three trials imported and scored, and no ruling."""
    run = build_toy_trials_run(tmp_path / "runs")
    _three_trials(run, harness)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    return run


# -- helpers -----------------------------------------------------------------------------
def _rule(
    run: RunPaths, cause: str, ruling: str = "agent_error", sid: str = PLAN, *, remove: bool = False
) -> None:
    """Rule on one cause, as `rubrica rule` does (with `--remove` when `remove`)."""
    rulings.record(run, sid, cause, ruling, f"ruled {ruling} by a test", remove=remove)


def _rule_every_cause(run: RunPaths) -> None:
    for cause in (INCOMPLETE, SOUTH):
        _rule(run, cause)


def _entry(
    sid: str, cause: str, ruling: str, digest: str | None = None, *, remove: bool = False
) -> dict:
    return {
        "scenario_id": sid,
        "cause_id": cause,
        "ruling": ruling,
        **({"remove": True} if remove else {}),
        "reason": "ruled by hand",
        "recorded_at": STAMP,
        "pack_sha256": digest,
    }


def _write_rulings(run: RunPaths, *entries: dict) -> None:
    """Write 07-rulings.json by hand, for a ruling `rubrica rule` refuses to record."""
    write_json(
        run.rulings,
        {
            "schema_version": "0.1",
            "run_id": read_json(run.manifest)["run_id"],
            "rulings": list(entries),
        },
    )


def _on_trials(run: RunPaths, pointer: str, message: str) -> Finding:
    return Finding(run.trials_report, "refs", pointer, message)


def _on_ruling(run: RunPaths, i: int, message: str) -> Finding:
    return Finding(run.rulings, "refs", f"/rulings/{i}", message)


def _no_ruling(run: RunPaths, j: int, cause: str) -> Finding:
    return _on_trials(
        run,
        f"/tasks/0/causes/{j}",
        f"the cause {cause} of {PLAN} has no ruling; rule it with rubrica rule --run {run.root} "
        f"--scenario {PLAN} --cause {cause} --ruling agent_error|task_defect|pack_defect "
        "--reason TEXT",
    )


def _edit_stored_file(run: RunPaths) -> None:
    (run.trial_files("t1", PLAN) / "out" / "i1.txt").write_text("edited\n", encoding="utf-8")


def _add_scenario(run: RunPaths, sid: str, **over: object) -> None:
    """Add a copy of scn-quiet to 02-scenarios.json, with the id `sid` and `over` set."""
    doc = read_json(run.scenarios)
    quiet = next(s for s in doc["scenarios"] if s["id"] == QUIET)
    doc["scenarios"].append({**quiet, "id": sid, **over})
    write_json(run.scenarios, doc)


def _set_status(run: RunPaths, sid: str, status: str) -> None:
    doc = read_json(run.scenarios)
    next(s for s in doc["scenarios"] if s["id"] == sid)["status"] = status
    write_json(run.scenarios, doc)


def _repack(run: RunPaths, tmp_path: Path, cli) -> None:
    """Repack with a parser edit that moves no score, so calibrate still passes."""
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    result = cli("repack", "--run", run.root, "--pack", pack, "--reason", "a comment")
    assert result.exit_code == 0, result


def _rescore(run: RunPaths, cli, *runs: Path) -> None:
    """calibrate, emit --format aeh and smoke, as a ruling's text says to after a repack."""
    for argv in (
        ("calibrate", "--run", run.root),
        ("emit", "--run", run.root, "--format", "aeh"),
        ("smoke", "--run", run.root, *(a for path in runs for a in ("--runs", path))),
    ):
        result = cli(*argv)
        assert result.exit_code == 0, result


# -- when the rules run --------------------------------------------------------------
def test_no_rule_fires_without_07_trials_json(tmp_path, cli):
    """Each case has no trial and 07-rulings.json does not parse, yet nothing is
    named: the rules wait for real runs to be imported."""
    run = build_toy_trials_run(tmp_path / "runs")
    assert not run.trials_report.exists()
    run.rulings.write_text("{", encoding="utf-8")
    assert check_rulings(run) == []
    assert gate_4_findings(run) == []
    assert cli("check-refs", "--run", run.root) == Result(0, "", "")


@pytest.mark.parametrize("change", ["missing", "not-a-trials-report"])
def test_no_rule_fires_on_a_report_check_trials_names(scored, change):
    """Trials are stored either way: check_trials names the report, and nothing else is read."""
    if change == "missing":
        scored.trials_report.unlink()
    else:
        scored.trials_report.write_text("{not json", encoding="utf-8")
    assert check_rulings(scored) == []


# -- rule 1: an active artifact task with no stored trial ---------------------------------
def _plan_trial_only(run: RunPaths, harness: Path, cli) -> None:
    """Import and score one trial of scn-plan that scores 1.0, and none of scn-quiet."""
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    assert read_json(run.trials_report)["tasks"][1] == {
        "scenario_id": QUIET,
        "trials": [],
        "scored": 0,
        "unscored": 0,
        "mean": None,
        "pass_k": False,
        "causes": [],
    }


def test_an_artifact_task_with_a_case_and_no_trial_is_a_finding(tmp_path, harness, cli):
    run = build_toy_trials_run(tmp_path / "runs")
    _plan_trial_only(run, harness, cli)
    assert check_rulings(run) == [
        _on_trials(
            run,
            "",
            f"the artifact task {QUIET} has no imported trial; run its case with the harness "
            "and import it with rubrica smoke --runs",
        )
    ]


def test_an_artifact_task_with_no_case_and_no_trial_is_a_finding(tmp_path, harness, cli):
    run = build_toy_trials_run(tmp_path / "runs")
    _plan_trial_only(run, harness, cli)
    shutil.rmtree(run.dataset_case(QUIET))
    assert QUIET in run.scenario_ids_with_instances()
    assert check_rulings(run) == [
        _on_trials(
            run,
            "",
            f"the artifact task {QUIET} has no case in 06-dataset and no trial; run rubrica "
            f"emit --run {run.root} --format aeh, then run its case with the harness and "
            "import it",
        )
    ]


def test_an_artifact_task_with_no_instance_is_a_finding(scored):
    """A duplicate made active after the task it duplicates was rejected."""
    _rule_every_cause(scored)
    _add_scenario(scored, AGAIN)
    assert AGAIN not in scored.scenario_ids_with_instances()
    assert check_rulings(scored) == [
        _on_trials(
            scored,
            "",
            f"the artifact task {AGAIN} has no instance, no case in 06-dataset and no trial; "
            "dispatch rb-instantiate and rb-challenge for it, run rubrica calibrate --run "
            f"{scored.root} and rubrica emit --run {scored.root} --format aeh, then run its "
            "case with the harness and import it",
        )
    ]


@pytest.mark.parametrize(
    "over",
    [
        {"status": "rejected"},
        {"status": "proposed"},
        {"capability_refs": [{"capability_id": "cap-ghost", "outcome_class_id": "oc-ghost"}]},
    ],
    ids=["rejected", "proposed", "not-artifact-bound"],
)
def test_a_task_that_is_not_an_active_artifact_task_needs_no_trial(scored, over):
    _rule_every_cause(scored)
    _add_scenario(scored, AGAIN, **over)
    assert check_rulings(scored) == []


# -- rule 2: a trial with no score ----------------------------------------------------------
def test_a_trial_with_no_score_is_the_line_smoke_gives(scored, cli):
    _rule_every_cause(scored)
    _edit_stored_file(scored)
    smoked = cli("smoke", "--run", scored.root)
    assert smoked.exit_code == 1, smoked
    message = f"trial t1 of {PLAN} has no score: {CHANGED}"
    finding = Finding(scored.trial("t1", PLAN), "refs", "", message)
    assert check_rulings(scored) == [finding]
    assert finding == trials.null_trial_finding(scored, "t1", PLAN, CHANGED, layer="refs")
    # The same path, pointer and text as smoke's line: only the layer differs.
    assert f"[smoke] {scored.trial('t1', PLAN)}: {message}" in smoked.stdout.splitlines()


def test_a_stale_trial_a_re_score_gives_no_score_is_one_gate_4_line(scored, cli):
    """Before the re-score the report still scores it, and it is out of date. After, it
    has no score, for the same reason, and that is its one line."""
    _rule_every_cause(scored)
    _edit_stored_file(scored)
    assert gate_4_findings(scored) == [
        Finding(
            scored.trial("t1", PLAN), "refs", "", f"trial t1 of {PLAN} is out of date: {CHANGED}"
        )
    ]
    assert cli("smoke", "--run", scored.root).exit_code == 1
    assert gate_4_findings(scored) == [
        Finding(scored.trial("t1", PLAN), "refs", "", f"trial t1 of {PLAN} has no score: {CHANGED}")
    ]


# -- rule 3: a cause with no ruling in force ------------------------------------------------
def test_each_cause_with_no_ruling_is_a_finding(scored):
    assert check_rulings(scored) == [
        _no_ruling(scored, 0, INCOMPLETE),
        _no_ruling(scored, 1, SOUTH),
    ]
    _rule(scored, INCOMPLETE)
    assert check_rulings(scored) == [_no_ruling(scored, 1, SOUTH)]
    _rule(scored, SOUTH)
    assert check_rulings(scored) == []


def _of_an_earlier_pack(run: RunPaths) -> Finding:
    return _on_trials(run, "/pack_sha256", _scored_an_earlier_pack(run))


def test_a_report_of_an_earlier_pack_is_one_finding_in_place_of_its_causes(scored, tmp_path, cli):
    """The pack the report is pinned to is the run's pack while nothing is repacked, and
    the rules are as before. After a repack, 07-trials.json holds the old pack's scores
    and `rubrica rule` refuses a ruling on it, so check-refs says to score again on its
    pack_sha256, and names no cause as having no ruling. Scored again, the causes are
    back."""
    assert read_json(scored.trials_report)["pack_sha256"] == trials.pack_digest(scored)
    unruled = [_no_ruling(scored, 0, INCOMPLETE), _no_ruling(scored, 1, SOUTH)]
    assert check_rulings(scored) == unruled
    _repack(scored, tmp_path, cli)
    assert read_json(scored.trials_report)["pack_sha256"] != trials.pack_digest(scored)
    assert check_rulings(scored) == [_of_an_earlier_pack(scored)]
    assert _of_an_earlier_pack(scored) in gate_4_findings(scored)
    result = cli("check-refs", "--run", scored.root)
    assert result.exit_code == 1, result
    assert str(_of_an_earlier_pack(scored)) in result.stdout.splitlines()
    _rescore(scored, cli)
    assert check_rulings(scored) == unruled


# -- rule 4: a task_defect on a cause that is not an assertion cause --------------------------
def test_a_task_defect_on_a_cause_that_is_not_an_assertion_cause_is_a_finding(scored):
    """`rubrica rule` refuses it, so the file was written by hand. The ruling is named,
    not the removal it would ask for."""
    _write_rulings(
        scored,
        _entry(PLAN, SOUTH, "agent_error"),
        _entry(PLAN, INCOMPLETE, "task_defect"),
    )
    message = (
        "a task_defect ruling must name an assertion cause; incomplete is not an assertion "
        "cause: it comes from the agent or the pack"
    )
    assert message == rulings.not_an_assertion_cause(INCOMPLETE)
    assert check_rulings(scored) == [_on_ruling(scored, 1, message)]
    # Ruled again: the last ruling for the cause is the one in force.
    _write_rulings(
        scored,
        _entry(PLAN, SOUTH, "agent_error"),
        _entry(PLAN, INCOMPLETE, "task_defect"),
        _entry(PLAN, INCOMPLETE, "agent_error"),
    )
    assert check_rulings(scored) == []


# -- rule 5: a pack_defect on a cause the report lists ------------------------------------------
def _pack_defect(run: RunPaths) -> None:
    _rule(run, INCOMPLETE, "pack_defect")
    _rule(run, SOUTH)


def test_a_pack_defect_on_the_pack_the_trials_scored_says_to_fix_the_pack(scored):
    _pack_defect(scored)
    assert check_rulings(scored) == [
        _on_ruling(
            scored,
            0,
            f"{PLAN} {INCOMPLETE} is ruled a pack defect; fix the pack with rubrica repack, then "
            "run rubrica calibrate, rubrica emit --format aeh and rubrica smoke",
        )
    ]


def _scored_an_earlier_pack(run: RunPaths) -> str:
    return (
        "07-trials.json scored an earlier target pack; run rubrica calibrate, emit and smoke "
        f"--run {run.root} again first"
    )


def _earlier_pack(run: RunPaths) -> Finding:
    return _on_ruling(
        run,
        0,
        f"{PLAN} {INCOMPLETE} is ruled a pack defect, and {_scored_an_earlier_pack(run)}",
    )


def test_a_pack_defect_after_a_repack_not_yet_scored_says_to_score_again(scored, tmp_path, cli):
    _pack_defect(scored)
    _repack(scored, tmp_path, cli)
    assert check_rulings(scored) == [_of_an_earlier_pack(scored), _earlier_pack(scored)]
    # The words `rubrica rule` refuses with on that report.
    with pytest.raises(UsageError) as refused:
        _rule(scored, SOUTH)
    assert str(refused.value) == _scored_an_earlier_pack(scored)


def test_a_pack_defect_still_found_after_the_pack_changed_says_to_rule_it_again(
    scored, tmp_path, cli
):
    _pack_defect(scored)
    _repack(scored, tmp_path, cli)
    _rescore(scored, cli)
    assert read_json(scored.trials_report)["pack_sha256"] == trials.pack_digest(scored)
    assert check_rulings(scored) == [
        _on_ruling(
            scored,
            0,
            f"{PLAN} {INCOMPLETE} was ruled a pack defect, and it is still found after the pack "
            "changed; rule it again",
        )
    ]


def test_a_pack_defect_whose_cause_is_gone_after_a_repack_is_history(scored, tmp_path, cli):
    """After the repack the case is run again, and its new trial is complete."""
    _pack_defect(scored)
    _repack(scored, tmp_path, cli)
    again = tmp_path / "again"
    again.mkdir()
    _write(scored, again, "t3", {PLAN: _reference_a(scored)})
    _rescore(scored, cli, again)
    causes = [cause["id"] for cause in read_json(scored.trials_report)["tasks"][0]["causes"]]
    assert causes == [SOUTH]
    assert check_rulings(scored) == []


def test_a_pack_defect_on_a_manifest_with_no_pack_says_to_score_again(scored, cli):
    """The pack digest is not known, so the report cannot be the current pack's: the
    report's own line and the ruling's both say so. check-refs names the manifest too,
    and goes on to gate 4's rules."""
    _pack_defect(scored)
    manifest = read_json(scored.manifest)
    del manifest["pack"]
    write_json(scored.manifest, manifest)
    expected = [_of_an_earlier_pack(scored), _earlier_pack(scored)]
    assert check_rulings(scored) == expected
    assert gate_4_findings(scored) == expected
    result = cli("check-refs", "--run", scored.root)
    assert result.exit_code == 1, result
    assert {str(finding) for finding in expected} <= set(result.stdout.splitlines())


# -- rule 6: a task_defect on a task that is still active ------------------------------------
def _remove_it(run: RunPaths, i: int) -> Finding:
    return _on_ruling(
        run,
        i,
        f"{PLAN} is ruled a task defect ({SOUTH}) to remove without a fix; remove it: dispatch "
        f"rb-score with RUBRICA_REJECT={PLAN}, then propose-seal and score-seal, then rubrica "
        "emit --format aeh and rubrica smoke",
    )


def _task_defect_on_south(run: RunPaths) -> None:
    _rule(run, INCOMPLETE)
    _rule(run, SOUTH, "task_defect", remove=True)


def test_rule_6a_asks_for_the_fix(scored):
    """A first task_defect, with no --remove: the task gets one fix, through fix-start, the
    fix dispatch and fix-check. Nothing once the task is no longer active."""
    _rule(scored, INCOMPLETE)
    _rule(scored, SOUTH, "task_defect")
    fix_it = _on_ruling(
        scored,
        1,
        f"{PLAN} is ruled a task defect ({SOUTH}); fix it once: run rubrica fix-start --run "
        f"{scored.root} --scenario {PLAN}, dispatch rb-instantiate for {PLAN} with "
        f"RUBRICA_FIX=1, then run rubrica fix-check --run {scored.root} --scenario {PLAN}",
    )
    assert check_rulings(scored) == [fix_it]
    assert gate_4_findings(scored) == [fix_it]
    _set_status(scored, PLAN, "rejected")
    assert check_rulings(scored) == []


def test_rule_6d_names_a_removal_without_a_fix(scored):
    """A task with a task_defect ruled with --remove is to be removed. Each of its
    task_defects in force is named: the one with --remove says it is removed without a
    fix, and another (here on a cause the report does not list) has today's text."""
    north = "assertion:r-north"
    _write_rulings(
        scored,
        _entry(PLAN, INCOMPLETE, "agent_error"),
        _entry(PLAN, SOUTH, "task_defect", remove=True),
        _entry(PLAN, north, "task_defect"),
    )
    assert check_rulings(scored) == [
        _remove_it(scored, 1),
        _on_ruling(
            scored,
            2,
            f"{PLAN} is ruled a task defect ({north}); remove it: dispatch rb-score with "
            f"RUBRICA_REJECT={PLAN}, then propose-seal and score-seal, then rubrica emit "
            "--format aeh and rubrica smoke",
        ),
    ]
    _set_status(scored, PLAN, "rejected")
    assert check_rulings(scored) == []


def _south_gone(run: RunPaths, tmp_path: Path, cli) -> None:
    """Run t2 again with reference_a's files and import it: the re-score no longer finds r-south."""
    again = tmp_path / "again"
    again.mkdir()
    _write(run, again, "t2", {PLAN: _reference_a(run)})
    result = cli("smoke", "--run", run.root, "--runs", again)
    assert result.exit_code == 0, result
    causes = [cause["id"] for cause in read_json(run.trials_report)["tasks"][0]["causes"]]
    assert causes == [INCOMPLETE]


def test_a_task_defect_on_a_task_still_active_says_to_remove_it(scored):
    _task_defect_on_south(scored)
    assert check_rulings(scored) == [_remove_it(scored, 1)]
    _set_status(scored, PLAN, "rejected")
    assert check_rulings(scored) == []


def test_a_task_defect_is_named_while_its_task_is_active_after_a_re_score_lost_the_cause(
    scored, tmp_path, cli
):
    """The removal rests on the ruling, not on the report (rulings.task_defect_ids), so
    gate 4 does not pass while the task is still active."""
    _task_defect_on_south(scored)
    _south_gone(scored, tmp_path, cli)
    assert [defect.action for defect in rulings.task_defects(scored)] == [rulings.REMOVE]
    assert rulings.task_defect_ids(scored) == [PLAN]
    assert check_rulings(scored) == [_remove_it(scored, 1)]
    assert gate_4_findings(scored) == [_remove_it(scored, 1)]


def test_a_task_defect_whose_task_is_removed_is_history_after_a_re_score_lost_the_cause(
    scored, tmp_path, cli
):
    _task_defect_on_south(scored)
    _south_gone(scored, tmp_path, cli)
    _set_status(scored, PLAN, "rejected")
    assert check_rulings(scored) == []
    assert gate_4_findings(scored) == []


def _fix_it(run: RunPaths, i: int, cause: str) -> Finding:
    """-> rule 6a's line for entry `i`, a first task_defect on scn-plan's `cause`."""
    return _on_ruling(
        run,
        i,
        f"{PLAN} is ruled a task defect ({cause}); fix it once: run rubrica fix-start --run "
        f"{run.root} --scenario {PLAN}, dispatch rb-instantiate for {PLAN} with "
        f"RUBRICA_FIX=1, then run rubrica fix-check --run {run.root} --scenario {PLAN}",
    )


def test_a_first_task_defect_whose_cause_is_gone_asks_for_no_fix(scored, tmp_path, cli):
    """A fix answers what the trials show. Once a re-score no longer finds r-south, a
    first task_defect on it, with no fix record, is history: the task asks for nothing,
    and 6a names nothing."""
    _rule(scored, INCOMPLETE)
    _rule(scored, SOUTH, "task_defect")
    assert check_rulings(scored) == [_fix_it(scored, 1, SOUTH)]
    _south_gone(scored, tmp_path, cli)
    assert rulings.task_defects(scored) == []
    assert rulings.task_defect_ids(scored) == []
    assert check_rulings(scored) == []
    assert gate_4_findings(scored) == []


def test_one_listed_cause_keeps_the_fix_of_a_task_whose_other_cause_is_gone(scored):
    """r-north is a cause the report does not list, and r-south one it does: the task
    still asks for its fix, with both entries, and 6a names each."""
    north = "assertion:r-north"
    _write_rulings(
        scored,
        _entry(PLAN, INCOMPLETE, "agent_error"),
        _entry(PLAN, north, "task_defect"),
        _entry(PLAN, SOUTH, "task_defect"),
    )
    entries = rulings.load(scored)
    assert rulings.task_defects(scored) == [
        rulings.TaskDefect(PLAN, rulings.FIX, ((1, entries[1]), (2, entries[2])))
    ]
    assert check_rulings(scored) == [_fix_it(scored, 1, north), _fix_it(scored, 2, SOUTH)]


def test_a_task_defect_on_a_cause_no_report_lists_yet_asks_for_a_fix(scored):
    """While 07-trials.json is not a trials report, no cause is taken as gone, as before
    the report was read: the task asks for its fix. check_trials names the report."""
    _write_rulings(scored, _entry(PLAN, "assertion:r-north", "task_defect"))
    scored.trials_report.write_text("{", encoding="utf-8")
    assert [defect.action for defect in rulings.task_defects(scored)] == [rulings.FIX]


# -- rule 6 after a fix starts ---------------------------------------------------------------
REMOVE_IT = (
    f"remove it: dispatch rb-score with RUBRICA_REJECT={PLAN}, then propose-seal and "
    "score-seal, then rubrica emit --format aeh and rubrica smoke"
)
FAILED = "seed.json changed; a fix keeps the seed byte for byte"


def _fix_south(run: RunPaths, check: dict | None = None) -> None:
    """Rule `incomplete` an agent error (entry 0) and r-south a task defect (entry 1),
    then write the fix record that answers entry 1, as fix-start would."""
    _rule(run, INCOMPLETE)
    _rule(run, SOUTH, "task_defect")
    write_fix(run, PLAN, answered=[(1, rulings.load(run)[1])], check=check)


def _on_fix(run: RunPaths, message: str) -> Finding:
    return Finding(run.fix(PLAN), "refs", "/check", message)


def test_rule_6b_names_an_open_fix(scored):
    """One line for the task, at its record, however many task_defects are in force on
    it (here a second one, written by hand, on a cause the report does not list). The
    removal text is never given while the fix is open."""
    _write_rulings(
        scored,
        _entry(PLAN, INCOMPLETE, "agent_error"),
        _entry(PLAN, SOUTH, "task_defect"),
        _entry(PLAN, "assertion:r-north", "task_defect"),
    )
    write_fix(scored, PLAN, answered=[(1, rulings.load(scored)[1])])
    open_fix = _on_fix(
        scored,
        f"the fix of {PLAN} is open; dispatch rb-instantiate for {PLAN} with RUBRICA_FIX=1 "
        f"if it has not run, then run rubrica fix-check --run {scored.root} --scenario {PLAN}",
    )
    assert [d.action for d in rulings.task_defects(scored)] == [rulings.CHECK]
    assert check_rulings(scored) == [open_fix]
    assert gate_4_findings(scored) == [open_fix]
    _set_status(scored, PLAN, "rejected")
    assert check_rulings(scored) == []


def test_an_open_fix_whose_cause_is_gone_still_asks_for_its_check(scored, tmp_path, cli):
    """A fix under way rests on its record, not on the report: a re-score that no longer
    finds r-south leaves 6b as it was."""
    _fix_south(scored)
    _south_gone(scored, tmp_path, cli)
    assert [d.action for d in rulings.task_defects(scored)] == [rulings.CHECK]
    open_fix = _on_fix(
        scored,
        f"the fix of {PLAN} is open; dispatch rb-instantiate for {PLAN} with RUBRICA_FIX=1 "
        f"if it has not run, then run rubrica fix-check --run {scored.root} --scenario {PLAN}",
    )
    assert check_rulings(scored) == [open_fix]


def test_rule_6c_names_a_failed_fix(scored):
    _fix_south(scored, checked(scored, PLAN, problems=[FAILED, "another problem"]))
    failed = _on_fix(scored, f"the fix of {PLAN} failed its check ({FAILED}); {REMOVE_IT}")
    assert rulings.task_defect_ids(scored) == [PLAN]
    assert check_rulings(scored) == [failed]
    assert gate_4_findings(scored) == [failed]
    _set_status(scored, PLAN, "rejected")
    assert check_rulings(scored) == []


def test_rule_6c_on_the_last_task_says_removal_is_not_supported(scored):
    """With scn-quiet rejected, scn-plan is the run's last artifact task, and no command
    can finish its removal yet."""
    _fix_south(scored, checked(scored, PLAN, problems=[FAILED]))
    _set_status(scored, QUIET, "rejected")
    assert rulings.removal_empties_the_run(scored, rulings.load(scored))
    assert check_rulings(scored) == [
        _on_fix(
            scored,
            f"the fix of {PLAN} failed its check ({FAILED}); removing the last artifact task "
            'is not supported yet; see "The last artifact task cannot be removed" in '
            "docs/design/limitations.md",
        )
    ]


def test_rule_6d_names_a_task_defect_after_a_fix(scored):
    """A passed fix answered entry 1. A task_defect ruled after it is a second time: the
    task is removed, and the line is at the new ruling."""
    _fix_south(scored, checked(scored, PLAN, changed=["r-south"]))
    assert check_rulings(scored) == [_no_ruling_since_its_fix(scored)]
    _rule(scored, SOUTH, "task_defect")
    after = _on_ruling(
        scored, 2, f"{PLAN} is ruled a task defect ({SOUTH}) after its fix; {REMOVE_IT}"
    )
    assert rulings.task_defect_ids(scored) == [PLAN]
    assert check_rulings(scored) == [after]
    assert gate_4_findings(scored) == [after]
    _set_status(scored, PLAN, "rejected")
    assert check_rulings(scored) == []


def test_a_fix_record_that_is_not_one_gives_no_rule_6_line(scored):
    """check_fixes names the record (tests/unit/test_refs_fixes.py), and rule 6 cannot
    tell what the task's task_defects ask for, so it says nothing of them."""
    _fix_south(scored)
    scored.fix(PLAN).write_text("{}", encoding="utf-8")
    assert check_rulings(scored) == []
    [finding] = gate_4_findings(scored)
    assert finding.message.startswith(f"07-fixes/{PLAN} is not a fix record: ")


# -- rule 3 after a passed fix -----------------------------------------------------------------
def _no_ruling_since_its_fix(run: RunPaths) -> Finding:
    return _on_trials(
        run,
        "/tasks/0/causes/1",
        f"the cause {SOUTH} of {PLAN} has no ruling since its fix (the fix answered "
        f"task_defect: ruled task_defect by a test); rule it with rubrica rule --run "
        f"{run.root} --scenario {PLAN} --cause {SOUTH} --ruling "
        "agent_error|task_defect|pack_defect --reason TEXT",
    )


def _weigh_south(task: dict) -> None:
    """The measured weight fix: r-south's weight is 0.5. t2 then scores 0.8, and r-south
    is still a cause."""
    next(a for a in task["required"] if a["id"] == "r-south")["weight"] = 0.5


def _weigh_south_and_pass(run: RunPaths) -> None:
    """Fix r-south's weight in the task, as rb-instantiate would, and record a passed
    check, as fix-check would: it removes the task's challenge verdict."""
    _fix_south(run)
    fix_task(run, PLAN, _weigh_south)
    write_check(run, PLAN, checked(run, PLAN, changed=["r-south"]))
    run.verdict(PLAN).unlink()


def _challenge_calibrate_and_emit(run: RunPaths, cli) -> None:
    """A challenge verdict for the fixed task, as rb-challenge would write it, then
    calibrate and emit."""
    write_json(run.verdict(PLAN), toy_artifact_verdict(PLAN))
    for argv in (("calibrate", "--run", run.root), ("emit", "--run", run.root, "--format", "aeh")):
        result = cli(*argv)
        assert result.exit_code == 0, result


def test_rule_3_waits_for_the_re_score_after_a_passed_fix(scored, cli):
    """Until the fixed task is scored again, the report scores the task as it was
    (refs._trials_current), and `rubrica rule` refuses a ruling on it. So the cause the
    fix answered gets no line: the fix record names the steps."""
    _weigh_south_and_pass(scored)
    assert refs.check_dataset(scored) != []
    assert check_rulings(scored) == []
    assert _no_ruling_since_its_fix(scored) not in check_all(scored)
    _challenge_calibrate_and_emit(scored, cli)
    assert refs.check_dataset(scored) == []
    assert refs.check_trials(scored) != []
    assert check_rulings(scored) == []


def _unfinished(run: RunPaths, step: int) -> Finding:
    """-> the fix record's line for scn-plan's passed fix, with the steps left from `step`:
    1 the challenge, 2 calibrate and emit, 3 smoke."""
    smoke = f"rubrica smoke --run {run.root}"
    rest = (
        f"rubrica calibrate --run {run.root}, rubrica emit --run {run.root} --format aeh "
        f"and {smoke}"
    )
    steps = {1: f"dispatch rb-challenge for {PLAN}, then run {rest}", 2: f"run {rest}"}
    return _on_fix(run, f"the fix of {PLAN} passed; finish it: {steps.get(step, f'run {smoke}')}")


def _finish_the_fix(run: RunPaths, cli) -> None:
    """The weight fix, challenged, calibrated, emitted and smoked: a finished fix."""
    _weigh_south_and_pass(run)
    _challenge_calibrate_and_emit(run, cli)
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 0, result
    assert check_fixes(run) == []


def test_a_passed_fix_names_the_first_step_left_until_its_task_is_scored_again(scored, cli):
    """Right after the passed fix, gate 4's own checks find nothing else, so the fix
    record names the first step left (refs._unfinished_fix): the challenge while the task
    has no verdict, then calibrate and emit while its case is not current. After emit,
    check_trials' line on the whole report leads. Once smoke has scored the fixed task,
    rule 3 asks for the cause the fix answered."""
    _weigh_south_and_pass(scored)
    assert gate_4_findings(scored) == [_unfinished(scored, 1)]
    result = cli("check-refs", "--run", scored.root)
    assert result.exit_code == 1, result
    assert f"{_unfinished(scored, 1)}\n" in result.stdout
    write_json(scored.verdict(PLAN), toy_artifact_verdict(PLAN))
    assert gate_4_findings(scored) == [_unfinished(scored, 2)]
    assert cli("calibrate", "--run", scored.root).exit_code == 0
    assert gate_4_findings(scored) == [_unfinished(scored, 2)]
    assert cli("emit", "--run", scored.root, "--format", "aeh").exit_code == 0
    assert check_fixes(scored) == []
    [older] = gate_4_findings(scored)
    assert (older.artifact, older.pointer) == (scored.trials_report, "/dataset_index_sha256")
    assert cli("smoke", "--run", scored.root).exit_code == 0
    assert gate_4_findings(scored) == [_no_ruling_since_its_fix(scored)]


def test_a_passed_fix_whose_task_is_not_scored_again_says_to_run_smoke(scored, cli):
    """Its case is current, but 07-trials.json does not list one of its stored trials."""
    _finish_the_fix(scored, cli)
    report = read_json(scored.trials_report)
    report["tasks"][0]["trials"].pop()
    write_json(scored.trials_report, report)
    assert check_fixes(scored) == [_unfinished(scored, 3)]


def test_a_finished_fix_is_not_named_when_another_task_goes_stale(scored, cli):
    """scn-quiet is rejected, and its case is still in 06-dataset/, so the run is not
    current (refs._trials_current). That is scn-quiet's: scn-plan's fix is done."""
    _finish_the_fix(scored, cli)
    _set_status(scored, QUIET, "rejected")
    assert not refs._trials_current(scored)
    assert check_fixes(scored) == []


def _rejected(run: RunPaths, why: str) -> Finding:
    """-> the fix record's line for scn-plan's passed fix, when emit leaves it out for good."""
    return _on_fix(
        run,
        f"the fix of {PLAN} passed, but {why}; a fixed task gets no second change: reject it: "
        "dispatch rb-score with the rejection quoted from its verdict, then run rubrica "
        f"propose-seal --run {run.root} and rubrica score-seal --run {run.root} --round N, "
        f"then rubrica emit --run {run.root} --format aeh and rubrica smoke --run {run.root}",
    )


def test_a_passed_fix_whose_case_emit_left_out_says_to_emit_once_emit_would_write_it(scored, cli):
    """emit ran while the fixed task's verdict was a reject, so it left the case out of
    06-dataset/. With its accept verdict back, emit would write the case
    (refs._why_emit_skips_case), and no finding names the missing folder: the fix
    record does."""
    _finish_the_fix(scored, cli)
    accept = toy_artifact_verdict(PLAN)
    write_json(scored.verdict(PLAN), toy_artifact_verdict(PLAN, verdict="reject"))
    assert cli("emit", "--run", scored.root, "--format", "aeh").exit_code == 0
    case = scored.dataset_case(PLAN)
    assert not case.is_dir()
    assert check_fixes(scored) == [_rejected(scored, "its verdict is reject")]
    write_json(scored.verdict(PLAN), accept)
    assert refs.check_dataset(scored) == []
    assert check_fixes(scored) == [_unfinished(scored, 2)]


@pytest.mark.parametrize("verdict", ["reject", "re-seed"])
def test_a_fixed_task_the_re_challenge_does_not_accept_is_to_be_rejected(scored, cli, verdict):
    """A fixed task gets no second change, so a re-challenge that does not accept it
    rejects it (rb-orchestrate's challenge path): the line comes before the steps that
    finish a fix, and once rb-score has rejected the task it is gone."""
    _finish_the_fix(scored, cli)
    write_json(scored.verdict(PLAN), toy_artifact_verdict(PLAN, verdict=verdict))
    rejected = _rejected(scored, f"its verdict is {verdict}")
    assert check_fixes(scored) == [rejected]
    if verdict == "reject":
        # The re-reviewer's probe: running calibrate, emit and smoke again leaves the case
        # out, and the line is the one finding.
        for argv in (
            ("calibrate", "--run", scored.root),
            ("emit", "--run", scored.root, "--format", "aeh"),
            ("smoke", "--run", scored.root),
        ):
            result = cli(*argv)
            assert result.exit_code == 0, result
        assert not scored.dataset_case(PLAN).is_dir()
        assert check_all(scored) == [rejected]
        assert gate_4_findings(scored) == [rejected]
    _set_status(scored, PLAN, "rejected")
    assert check_fixes(scored) == []


def test_a_fixed_task_whose_calibration_does_not_pass_is_to_be_rejected(scored, cli):
    """A current calibration verdict that fails: a fixed task gets no calibration repair."""
    _finish_the_fix(scored, cli)
    verdict = read_json(scored.calibration(PLAN))
    verdict.update(ok=False, findings=[{"file": "task.json", "message": "a probe scores high"}])
    write_json(scored.calibration(PLAN), verdict)
    states = {
        s.scenario_id: s.state
        for s in refs.calibration_states(
            scored, read_json(scored.world_model), read_json(scored.scenarios)
        )
    }
    assert states[PLAN] == refs.CALIBRATION_FAIL
    assert check_fixes(scored) == [_rejected(scored, "its calibration does not pass")]


def test_a_passed_fix_gets_no_line_while_its_case_cannot_be_told_apart(scored, cli):
    """A file of the fixed task's case changed by hand: its case is not current. With an
    index.json that cannot be used, check_dataset no longer compares the case's files,
    and its one finding, on the whole dataset, leads: the fix gets no line."""
    _finish_the_fix(scored, cli)
    path = scored.dataset_case(PLAN) / "input.yaml"
    path.write_bytes(path.read_bytes() + b"\n")
    assert check_fixes(scored) == [_unfinished(scored, 2)]
    scored.dataset_index.write_text("{", encoding="utf-8")
    assert [finding.artifact for finding in refs.check_dataset(scored)] == [scored.dataset_index]
    assert check_fixes(scored) == []


def test_an_unknown_task_defect_action_is_a_bug(scored):
    entry = _entry(PLAN, SOUTH, "task_defect")
    with pytest.raises(ValueError, match="unknown task_defect action 'bogus' for scn-plan"):
        refs._task_defect_finding(scored, 0, entry, "bogus", [entry], {})


def test_rule_3_asks_again_for_a_cause_a_passed_fix_answered(scored, cli):
    """The passed fix spent the ruling it answered (rulings.standing). Once the fixed
    task is scored again, the report still lists the cause, so it needs a ruling again.
    The agent_error on `incomplete` stands."""
    _weigh_south_and_pass(scored)
    _challenge_calibrate_and_emit(scored, cli)
    result = cli("smoke", "--run", scored.root)
    assert result.exit_code == 0, result
    causes = [cause["id"] for cause in read_json(scored.trials_report)["tasks"][0]["causes"]]
    assert causes == [INCOMPLETE, SOUTH]
    assert check_rulings(scored) == [_no_ruling_since_its_fix(scored)]
    assert gate_4_findings(scored) == [_no_ruling_since_its_fix(scored)]
    _rule(scored, SOUTH)
    assert check_rulings(scored) == []


@pytest.mark.parametrize("state", ["open", "failed"])
def test_rule_3_reads_an_open_or_failed_fix_s_answers_as_standing(scored, state):
    """Only a passed fix spends the rulings it answered: no cause is named as unruled."""
    check = None if state == "open" else checked(scored, PLAN, problems=[FAILED])
    _fix_south(scored, check)
    [finding] = check_rulings(scored)
    assert finding.artifact == scored.fix(PLAN)


def test_a_cause_gone_after_a_fix_is_history(scored, tmp_path, cli):
    """After the passed fix, t2 is run again and imported, and the re-score no longer
    finds r-south: its spent ruling asks for nothing, and gate 4 is clean."""
    _fix_south(scored, checked(scored, PLAN, changed=["r-south"]))
    _south_gone(scored, tmp_path, cli)
    assert check_rulings(scored) == []
    assert gate_4_findings(scored) == []


# -- a ruling on a cause the report does not list ---------------------------------------------
@pytest.mark.parametrize(
    "entry",
    [
        _entry(PLAN, "assertion:r-north", "agent_error"),
        _entry(PLAN, "assertion:r-north", "pack_defect", "a" * 64),
        _entry(QUIET, INCOMPLETE, "task_defect"),
        _entry(PLAN, "validity:dangling", "task_defect"),
    ],
    ids=["agent-error", "pack-defect", "task-defect-on-incomplete", "task-defect-on-a-validity"],
)
def test_a_ruling_on_a_cause_the_report_does_not_list_is_history(scored, entry):
    """But a task_defect on an assertion cause of a task still active (rule 6, above). A
    task_defect on another cause removes nothing, and rule 4 needs the report's kind."""
    _write_rulings(
        scored,
        _entry(PLAN, INCOMPLETE, "agent_error"),
        _entry(PLAN, SOUTH, "agent_error"),
        entry,
    )
    assert check_rulings(scored) == []


# -- a rulings file that cannot be read ----------------------------------------------------
@pytest.mark.parametrize(
    ("text", "why"),
    [("[]", "[] is not of type 'object'"), ("{", None)],
    ids=["a-json-array", "not-json"],
)
def test_a_malformed_rulings_file_is_exit_2(scored, cli, text, why):
    """A person wrote it, so it is a usage error, not a finding."""
    scored.rulings.write_text(text, encoding="utf-8")
    result = cli("check-refs", "--run", scored.root)
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert result.stderr.startswith(f"error: {scored.rulings} is not a rulings document: ")
    if why is not None:
        assert result.stderr == f"error: {scored.rulings} is not a rulings document: {why}\n"


# -- gate_4_findings, and check_all ------------------------------------------------------------
def test_gate_4_findings_holds_the_replay_ok_rule(scored):
    _rule_every_cause(scored)
    assert gate_4_findings(scored) == []
    report = read_json(scored.replay_report)
    probe = report["cases"][0]["probes"][0]
    probe["ok"] = False
    report["ok"] = False
    write_json(scored.replay_report, report)
    not_ok = Finding(
        scored.replay_report,
        "refs",
        "/cases/0/probes/0/ok",
        f"the replay of {PLAN}'s probe {probe['name']} is not ok: the shipped judge or the "
        "pack's round trip disagrees with Rubrica's scorer; fix it, then run rubrica smoke again",
    )
    assert replay_differences(scored) == [not_ok]
    assert gate_4_findings(scored) == [not_ok]


def test_gate_4_findings_are_the_five_checks_in_order_with_no_repeats(tmp_path, monkeypatch):
    run = RunPaths(tmp_path)
    a, b, c, d, e = (Finding(tmp_path / name, "refs", "", name) for name in "abcde")
    for name, found in (
        ("replay_differences", [a, b]),
        ("check_trials", [b, c]),
        ("check_stored_trials", [a]),
        ("check_rulings", [d, c, d]),
        ("check_fixes", [e, d]),
    ):
        monkeypatch.setattr(refs, name, lambda _run, found=found: list(found))
    assert gate_4_findings(run) == [a, b, c, d, e]


def test_check_all_includes_the_gate_4_rules(scored, cli):
    expected = [_no_ruling(scored, 0, INCOMPLETE), _no_ruling(scored, 1, SOUTH)]
    assert check_all(scored) == expected
    assert cli("check-refs", "--run", scored.root) == Result(
        1, "".join(f"{finding}\n" for finding in expected), ""
    )
