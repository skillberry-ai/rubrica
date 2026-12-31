"""check-refs over the trials: 07-trials.json and 07-failures.md, and each stored trial.

refs.check_trials holds smoke's report to what is on disk, so that gate 4
rules on a sound report: its run, the dataset and judge it scored with, a task
for each case, the stored trials of each, each task's numbers, each trial's
causes, and the failure list rendered from it. refs.check_stored_trials names
each stored trial that no longer matches its case's files or its own stored
files (trials.read_stored, the check smoke scores with), until a report gives
it no score.

The tests run on the toy trials run (tests/harness_run.py) with the three
trials of tests/unit/test_trials.py: scn-plan's t1, t2 and t3, and scn-quiet's
t1, imported and scored by `rubrica smoke --runs`. A test that edits
07-trials.json writes 07-failures.md from it again, so that only the one rule
it breaks gives a finding.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from rubrica import cli as rubrica_cli
from rubrica import rulings
from rubrica.artifacts import read_json, write_json
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.refs import check_all, check_stored_trials, check_trials, gate_4_findings
from rubrica.trials import render_failures
from tests.harness_run import build_toy_trials_run
from tests.toy_artifact import ARTIFACT_SIDS
from tests.unit.test_trials import _import, _reference_a, _three_trials, _write

PLAN, QUIET = ARTIFACT_SIDS
AGAIN = "run rubrica smoke again"

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0
_ROOT_SKIP = "root reads a chmod-000 file, so it is not unreadable"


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
    """The toy trials run with the three trials imported and scored. It is clean."""
    run = build_toy_trials_run(tmp_path / "runs")
    _three_trials(run, harness)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    assert check_trials(run) == []
    assert check_stored_trials(run) == []
    return run


def _edit_report(run: RunPaths, change) -> None:
    """Change 07-trials.json, and write 07-failures.md from it, as smoke would."""
    report = read_json(run.trials_report)
    change(report)
    write_json(run.trials_report, report)
    run.failures.write_text(render_failures(report), encoding="utf-8")


def _plan(report: dict) -> dict:
    return report["tasks"][0]


def _on_report(run: RunPaths, pointer: str, message: str) -> Finding:
    return Finding(run.trials_report, "refs", pointer, f"{message}; {AGAIN}")


def _out_of_date(run: RunPaths, tid: str, sid: str, reason: str) -> Finding:
    return Finding(
        run.trial(tid, sid), "refs", "", f"trial {tid} of {sid} is out of date: {reason}"
    )


def _rule_every_cause(run: RunPaths) -> None:
    """Rule on each cause the report lists, so that gate 4's rules give no finding."""
    for task in read_json(run.trials_report)["tasks"]:
        for cause in task["causes"]:
            rulings.record(run, task["scenario_id"], cause["id"], "agent_error", "a test")


# -- a clean run, and no trials ------------------------------------------------------
def test_a_run_smoke_just_scored_is_clean_once_each_cause_is_ruled(scored):
    """Until then gate 4's rules name each cause (tests/unit/test_refs_rulings.py)."""
    assert [task["scenario_id"] for task in read_json(scored.trials_report)["tasks"]] == [
        PLAN,
        QUIET,
    ]
    _rule_every_cause(scored)
    assert check_all(scored) == []


def test_a_run_with_no_trials_has_no_trials_finding(tmp_path):
    run = build_toy_trials_run(tmp_path / "runs")
    assert not run.trials_report.exists()
    assert run.stored_trials() == []
    assert check_trials(run) == []
    assert check_stored_trials(run) == []


# -- rule 1: a stored trial and no report ----------------------------------------------
def test_stored_trials_with_no_report_are_a_finding(scored):
    scored.trials_report.unlink()
    message = (
        "07-trials/ holds imported trials, but 07-trials.json does not exist; run rubrica "
        f"smoke --run {scored.root}"
    )
    assert check_trials(scored) == [Finding(scored.trials_report, "refs", "", message)]


# -- rule 2: a report that is not a trials report ----------------------------------------
@pytest.mark.parametrize(
    ("text", "what"),
    [
        ("{not json", "07-trials.json is not a trials report: malformed JSON in "),
        ('{"schema_version": "0.1"}', "07-trials.json is not a trials report: "),
        ("[]", "07-trials.json is not a trials report: [] is not of type 'object'"),
    ],
    ids=["not-json", "wrong-shape", "array"],
)
def test_a_report_that_cannot_be_read_is_one_finding(scored, text, what):
    """Nothing else is checked then: 07-failures.md is gone too, and is not named."""
    scored.trials_report.write_text(text, encoding="utf-8")
    scored.failures.unlink()
    [finding] = check_trials(scored)
    assert (finding.artifact, finding.layer, finding.pointer) == (scored.trials_report, "refs", "")
    assert finding.message.startswith(what), finding.message
    assert finding.message.endswith(f"; {AGAIN}")
    assert "\n" not in finding.message


# -- rule 3: the run ---------------------------------------------------------------------
def test_a_report_of_another_run_is_a_finding(scored):
    run_id = read_json(scored.manifest)["run_id"]
    _edit_report(scored, lambda r: r.update(run_id="run-20200101-000000"))
    assert check_trials(scored) == [
        _on_report(
            scored,
            "/run_id",
            f"07-trials.json is filed against run run-20200101-000000, but this run is {run_id}",
        )
    ]


# -- rule 4: what it scored with --------------------------------------------------------
@pytest.mark.parametrize(
    ("key", "value"),
    [("dataset_index_sha256", "0" * 64), ("judge_sha256", {"rubrica_judge.py": "0" * 64})],
)
def test_a_report_of_an_older_dataset_is_a_finding(scored, key, value):
    _edit_report(scored, lambda r: r.update({key: value}))
    assert check_trials(scored) == [
        _on_report(scored, f"/{key}", "07-trials.json scored an older 06-dataset")
    ]


def test_a_dataset_emitted_again_is_one_finding(scored):
    """A judge file that changes changes index.json too: one finding, not two."""
    judge = scored.dataset_judge_dir / "rubrica_judge.py"
    judge.write_text(judge.read_text(encoding="utf-8") + "# again\n", encoding="utf-8")
    index = read_json(scored.dataset_index)
    index["files"]["judge/rubrica_judge.py"] = "f" * 64
    write_json(scored.dataset_index, index)
    assert check_trials(scored) == [
        _on_report(scored, "/dataset_index_sha256", "07-trials.json scored an older 06-dataset")
    ]


# -- rule 5: a task for each case, and no other -------------------------------------------
def test_a_case_with_no_task_is_a_finding(scored):
    _edit_report(scored, lambda r: r["tasks"].pop())
    assert check_trials(scored) == [
        _on_report(
            scored, "/tasks", f"07-trials.json has no task for {QUIET}, a case of 06-dataset"
        )
    ]


def test_a_task_that_is_not_a_case_is_a_finding(scored):
    shutil.rmtree(scored.dataset_case(QUIET))
    assert check_trials(scored) == [
        _on_report(
            scored,
            "/tasks/1/scenario_id",
            f"07-trials.json has a task for {QUIET}, which is not a case of 06-dataset",
        )
    ]


# -- rule 6: each task's trials are its stored trials -------------------------------------
def test_a_listed_trial_that_is_not_stored_is_a_finding(scored):
    shutil.rmtree(scored.trial_dir("t3", PLAN))
    assert check_trials(scored) == [
        _on_report(
            scored,
            "/tasks/0/trials/2",
            f"07-trials.json lists trial t3 of {PLAN}, which is not stored in 07-trials/",
        )
    ]


def test_a_stored_trial_that_is_not_listed_is_a_finding(scored, tmp_path):
    later = tmp_path / "later"
    later.mkdir()
    _write(scored, later, "t4", {PLAN: _reference_a(scored)})
    _import(scored, later)
    assert check_trials(scored) == [
        _on_report(
            scored,
            "/tasks/0/trials",
            f"trial t4 of {PLAN} is stored in 07-trials/, but 07-trials.json does not list it",
        )
    ]


# -- rule 7: each task's numbers ----------------------------------------------------------
@pytest.mark.parametrize(
    ("key", "wrong", "declared", "right"),
    [
        ("scored", 2, "2", "3"),
        ("unscored", 1, "1", "0"),
        ("mean", 0.5, "0.5", "0.555556"),
        ("pass_k", True, "true", "false"),
    ],
)
def test_a_task_number_its_trials_do_not_give_is_a_finding(scored, key, wrong, declared, right):
    _edit_report(scored, lambda r: _plan(r).update({key: wrong}))
    assert check_trials(scored) == [
        _on_report(
            scored,
            f"/tasks/0/{key}",
            f"{PLAN}'s {key} is {declared}, but its trials give {right}",
        )
    ]


# -- rule 8: each trial's causes ----------------------------------------------------------
@pytest.mark.parametrize(
    ("tid", "j", "causes", "declared", "right"),
    [
        ("t2", 1, [], "none", "assertion:r-south"),
        ("t1", 0, ["incomplete"], "incomplete", "none"),
    ],
    ids=["a-cause-lists-it", "no-cause-lists-it"],
)
def test_a_trial_whose_causes_do_not_list_it_is_a_finding(scored, tid, j, causes, declared, right):
    _edit_report(scored, lambda r: _plan(r)["trials"][j].update(causes=causes))
    assert check_trials(scored) == [
        _on_report(
            scored,
            f"/tasks/0/trials/{j}/causes",
            f"trial {tid} of {PLAN} lists the causes {declared}, but the causes that list it "
            f"are {right}",
        )
    ]


# -- rule 9: the failure list ---------------------------------------------------------
@pytest.mark.parametrize("change", ["missing", "edited"])
def test_a_failure_list_that_does_not_match_the_report_is_a_finding(scored, change):
    if change == "missing":
        scored.failures.unlink()
    else:
        scored.failures.write_text(
            scored.failures.read_text(encoding="utf-8") + "an edit\n", encoding="utf-8"
        )
    assert check_trials(scored) == [
        Finding(
            scored.failures, "refs", "", f"07-failures.md does not match 07-trials.json; {AGAIN}"
        )
    ]


# -- check_stored_trials: a trial that no longer matches -------------------------------------
def test_a_trial_of_an_earlier_input_is_out_of_date(scored):
    """The case's input.yaml changed after the import: each trial of the case."""
    path = scored.dataset_case(PLAN) / "input.yaml"
    path.write_bytes(path.read_bytes() + b"# a new brief\n")
    reason = "it answered an earlier input.yaml; run the case again and import it"
    assert check_stored_trials(scored) == [
        _out_of_date(scored, tid, PLAN, reason) for tid in ("t1", "t2", "t3")
    ]


def _answered(record: dict, change: str) -> None:
    """Make `record`'s case_sha256 the files of an earlier case, as `change` says."""
    digests = record["case_sha256"]
    if change in ("changed", "first"):
        digests["brief.md"] = "0" * 64
    if change == "new":
        del digests["notes/area-guide.txt"]
    if change in ("gone", "first"):
        digests["a-note.md"] = "0" * 64
    if change == "unprintable":
        digests["a\tnote.md"] = "0" * 64


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ("changed", "brief.md changed"),
        ("new", "notes/area-guide.txt is new"),
        ("gone", "a-note.md is gone"),
        # Of two files that differ, the first in sorted order is named.
        ("first", "a-note.md is gone"),
        # A path that is not printable is shown as JSON, so the reason stays one line.
        ("unprintable", '"a\\tnote.md" is gone'),
    ],
)
def test_a_trial_of_an_earlier_case_is_out_of_date(scored, change, said):
    """The trial answered a case whose files are not the case's now, as after a re-emit:
    one changed, one was added to the case, or one was taken from it."""
    path = scored.trial("t1", PLAN)
    record = read_json(path)
    _answered(record, change)
    write_json(path, record)
    reason = f"it answered an earlier case ({said}); run the case again and import it"
    assert check_stored_trials(scored) == [_out_of_date(scored, "t1", PLAN, reason)]


def test_an_earlier_input_yaml_is_named_before_the_other_case_files(scored):
    """The input.yaml check comes first, and keeps its text."""
    path = scored.trial("t1", PLAN)
    record = read_json(path)
    _answered(record, "changed")
    write_json(path, record)
    case_input = scored.dataset_case(PLAN) / "input.yaml"
    case_input.write_bytes(case_input.read_bytes() + b"# a new brief\n")
    reason = "it answered an earlier input.yaml; run the case again and import it"
    assert check_stored_trials(scored)[0] == _out_of_date(scored, "t1", PLAN, reason)


@pytest.mark.parametrize("index", ["{not json", "missing"])
def test_an_index_that_cannot_be_used_makes_no_trial_out_of_date(scored, cli, index):
    """check_dataset names the index, and its fix is to emit again. Nothing then tells
    whether a trial answered an earlier case, so no trial is named, by check-refs or
    at gate 4: a line that said to run each case again would give the wrong fix."""
    if index == "missing":
        scored.dataset_index.unlink()
    else:
        scored.dataset_index.write_text(index, encoding="utf-8")
    trial_files = {str(scored.trial(tid, sid)) for tid, sid in scored.stored_trials()}
    assert len(trial_files) == 4
    assert check_stored_trials(scored) == []
    assert [f for f in gate_4_findings(scored) if str(f.artifact) in trial_files] == []
    result = cli("check-refs", "--run", scored.root)
    assert result.exit_code == 1, result
    lines = result.stdout.splitlines()
    assert any(f"{scored.dataset_index}: " in line and "emit" in line for line in lines), lines
    assert [line for line in lines if any(path in line for path in trial_files)] == []


def test_a_trial_whose_stored_files_changed_is_out_of_date(scored):
    (scored.trial_files("t1", PLAN) / "out" / "i1.txt").write_text("edited\n", encoding="utf-8")
    reason = "its stored files changed since import; import it again"
    assert check_stored_trials(scored) == [_out_of_date(scored, "t1", PLAN, reason)]
    # The report still scores it: that is why it is not "has no score".
    assert read_json(scored.trials_report)["tasks"][0]["trials"][0]["value"] == 1.0


def test_stored_trials_of_a_case_not_in_the_dataset_are_not_checked(scored):
    """A removed task's trials stay on disk, and the report leaves them out (P17)."""
    shutil.rmtree(scored.dataset_case(QUIET))
    assert check_stored_trials(scored) == []


def test_a_trial_json_that_is_not_a_trial_record_is_not_out_of_date(scored):
    """validate --stage smoke names it, and smoke scores it as a trial with no score."""
    scored.trial("t1", PLAN).write_text("{not json", encoding="utf-8")
    assert check_stored_trials(scored) == []


@pytest.mark.parametrize("report", ["missing", "not-a-trials-report"])
def test_a_trial_that_no_longer_matches_is_out_of_date_while_no_report_scores_it(scored, report):
    (scored.trial_files("t1", PLAN) / "out" / "i1.txt").write_text("edited\n", encoding="utf-8")
    if report == "missing":
        scored.trials_report.unlink()
    else:
        scored.trials_report.write_text("{not json", encoding="utf-8")
    reason = "its stored files changed since import; import it again"
    assert check_stored_trials(scored) == [_out_of_date(scored, "t1", PLAN, reason)]


def test_a_trial_the_report_gives_no_score_is_not_out_of_date(scored, cli):
    """Once smoke scores again, the report gives it no score, for the same reason, and
    gate 4's null-trial rule names it on the same trial.json: one line, not two."""
    (scored.trial_files("t1", PLAN) / "out" / "i1.txt").write_text("edited\n", encoding="utf-8")
    assert cli("smoke", "--run", scored.root).exit_code == 1
    assert read_json(scored.trials_report)["tasks"][0]["trials"][0]["value"] is None
    assert check_stored_trials(scored) == []


# -- check_all, and what cannot be read --------------------------------------------------
def test_check_refs_gives_the_trials_findings(scored, cli):
    _rule_every_cause(scored)
    scored.failures.unlink()
    (scored.trial_files("t1", PLAN) / "out" / "i1.txt").write_text("edited\n", encoding="utf-8")
    result = cli("check-refs", "--run", scored.root)
    assert result.exit_code == 1, result
    assert result.stdout.splitlines() == [
        f"[refs] {scored.failures}: 07-failures.md does not match 07-trials.json; {AGAIN}",
        f"[refs] {scored.trial('t1', PLAN)}: trial t1 of {PLAN} is out of date: its stored files "
        "changed since import; import it again",
    ]


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
@pytest.mark.parametrize("which", ["report", "failures", "stored-file"])
def test_a_trials_file_that_cannot_be_read_is_exit_2(scored, cli, which):
    path = {
        "report": scored.trials_report,
        "failures": scored.failures,
        "stored-file": scored.trial_files("t1", PLAN) / "out" / "i1.txt",
    }[which]
    path.chmod(0)
    try:
        result = cli("check-refs", "--run", scored.root)
    finally:
        path.chmod(0o644)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert str(path) in result.stderr
