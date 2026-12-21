"""check-refs over 05-calibration/: every verdict current and passing.

`rubrica calibrate --run` writes one verdict per active artifact instance
(calibrate_stage.calibrate_run). check_calibration holds each verdict to the
files on disk, and each finding names the file whose writer can fix it:

- a verdict that is out of date, malformed or missing, or that is about a
  scenario with no artifact instance, is a finding on the verdict's own path.
  Re-running `rubrica calibrate --run` fixes it;
- a current verdict with `ok: false` is one finding per recorded finding, on
  the instance file that calibrate blamed. rb-instantiate repairs that file;
- a `failed_calibration` rejection without a failing verdict is a finding on
  02-scenarios.json, whether or not 05-calibration/ exists.

Each test builds the toy artifact run (tests/toy_artifact.py) up to challenge
and runs the stage over it, so each verdict is the one the code writes.
"""

from __future__ import annotations

import builtins
import contextlib
import dataclasses
import io
import os
import shutil
from pathlib import Path

import pytest

from rubrica import cli
from rubrica.artifacts import read_json, write_json
from rubrica.calibrate_stage import calibrate_run
from rubrica.paths import RunPaths
from rubrica.refs import (
    CalibrationState,
    calibration_states,
    check_all,
    check_calibration,
    check_instances,
    check_readable,
)
from tests.toy import SIDS, build_toy_run
from tests.toy_artifact import (
    ARTIFACT_SIDS,
    RAISED_OVER_TWO_LINES,
    build_toy_artifact_run,
    reference_b_below_1,
    render_raises_over_two_lines,
)

PLAN, QUIET = ARTIFACT_SIDS

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0


def _challenged(tmp_path) -> RunPaths:
    """The toy artifact run up to challenge: no 05-calibration/ yet."""
    return build_toy_artifact_run(tmp_path / "runs", upto="challenge")


def _calibrated(tmp_path) -> RunPaths:
    """The toy artifact run up to challenge, with a passing verdict per instance."""
    run = _challenged(tmp_path)
    assert calibrate_run(run) == []
    return run


def _check(run: RunPaths):
    return check_calibration(run, read_json(run.world_model), read_json(run.scenarios))


def _states(run: RunPaths):
    return calibration_states(run, read_json(run.world_model), read_json(run.scenarios))


def _rel(run: RunPaths, path: Path) -> str:
    return path.relative_to(run.root).as_posix()


def _edit(path: Path, change) -> None:
    document = read_json(path)
    change(document)
    write_json(path, document)


def _scenario_index(run: RunPaths, sid: str) -> int:
    ids = [s["id"] for s in read_json(run.scenarios)["scenarios"]]
    return ids.index(sid)


def _scenario_order(run: RunPaths) -> list[str]:
    return [s["id"] for s in read_json(run.scenarios)["scenarios"]]


def _reject(run: RunPaths, sid: str, reason: str) -> None:
    def change(doc):
        [scenario] = [s for s in doc["scenarios"] if s["id"] == sid]
        scenario.update(status="rejected", rejected_reason=reason)

    _edit(run.scenarios, change)


def _rewrite_seed(run: RunPaths, sid: str) -> None:
    """Change one value in the seed: the run's title, which no assertion reads."""

    def change(seed):
        seed["collections"]["run"][0]["title"] = "Plan a brief with two areas, rewritten"

    _edit(run.seed(sid), change)


def _under(run: RunPaths, path: Path, sid: str) -> bool:
    return path.is_relative_to(run.instance_dir(sid))


@contextlib.contextmanager
def _opened(monkeypatch):
    """-> the list of every path opened in the block, through os.open or io.open."""
    opened: list[Path] = []
    real_os_open, real_io_open = os.open, io.open

    def os_open(path, *args, **kwargs):
        opened.append(Path(os.fsdecode(path)))
        return real_os_open(path, *args, **kwargs)

    def io_open(file, *args, **kwargs):
        if not isinstance(file, int):
            opened.append(Path(os.fsdecode(file)))
        return real_io_open(file, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", os_open)
        patch.setattr(io, "open", io_open)
        patch.setattr(builtins, "open", io_open)
        yield opened


# --- a current run ---------------------------------------------------------------


def test_a_current_passing_run_has_no_finding(tmp_path):
    run = _calibrated(tmp_path)
    assert sorted(p.name for p in run.calibration_dir.iterdir()) == sorted(
        f"{sid}.json" for sid in ARTIFACT_SIDS
    )
    assert check_all(run) == []


def test_no_calibration_dir_no_finding(tmp_path):
    run = _challenged(tmp_path)
    assert not run.calibration_dir.exists()
    assert _check(run) == []
    assert check_all(run) == []


# --- the verdict's own path --------------------------------------------------------


def test_a_missing_verdict_is_a_finding_on_its_path(tmp_path):
    run = _calibrated(tmp_path)
    run.calibration(PLAN).unlink()
    [finding] = check_all(run)
    assert finding.artifact == run.calibration(PLAN)
    assert _rel(run, finding.artifact) == f"05-calibration/{PLAN}.json"
    assert "no calibration verdict" in finding.message
    assert "rubrica calibrate --run" in finding.message


@pytest.mark.parametrize("failing", [False, True], ids=["passing", "failing"])
def test_an_out_of_date_verdict_names_only_the_verdict_file(tmp_path, failing):
    """The verdict an instance had before rb-instantiate was re-dispatched.

    rb-instantiate's own check-refs reads only the findings under its instance
    directory, so a finding there that came from the old verdict would send it
    to repair a file that may now be right.
    """
    run = _challenged(tmp_path)
    if failing:
        reference_b_below_1(run)
    calibrate_run(run)
    assert read_json(run.calibration(PLAN))["ok"] is (not failing)
    _rewrite_seed(run, PLAN)

    findings = _check(run)
    [finding] = findings
    assert finding.artifact == run.calibration(PLAN)
    assert "out of date" in finding.message
    assert f"04-instances/{PLAN}/seed.json" in finding.message
    everything = check_all(run)
    assert finding in everything
    assert not [f for f in everything if _under(run, f.artifact, PLAN)], everything


def test_an_out_of_date_verdict_names_only_the_verdict_file_after_a_pack_change(tmp_path):
    """A pack file edited after intake: check_pack's finding names 00-pack/, and
    each verdict gets its own out-of-date finding. No finding is under 04-instances/."""
    run = _calibrated(tmp_path)
    module = run.pack_dir / "parse_output.py"
    module.write_text(module.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")

    findings = check_all(run)
    on_verdicts = [f for f in findings if f.artifact.parent == run.calibration_dir]
    assert sorted(f.artifact for f in on_verdicts) == sorted(
        run.calibration(sid) for sid in ARTIFACT_SIDS
    )
    for finding in on_verdicts:
        assert "out of date" in finding.message
        assert "00-pack/parse_output.py" in finding.message
    assert any(f.artifact == module for f in findings), findings
    assert not [f for f in findings if f.artifact.is_relative_to(run.instances_dir)], findings


# --- the blamed instance file ------------------------------------------------------


def test_a_failing_verdict_names_the_blamed_instance_file(tmp_path):
    run = _calibrated(tmp_path)

    def fail(verdict):
        verdict.update(ok=False, findings=[{"file": "reference_b.json", "message": "m"}])

    _edit(run.calibration(PLAN), fail)
    [finding] = check_all(run)
    assert finding.artifact == run.reference_b(PLAN)
    assert _rel(run, finding.artifact) == f"04-instances/{PLAN}/reference_b.json"
    assert "calibration" in finding.message
    assert finding.message.endswith(": m")


def test_a_real_failing_verdict_gives_one_finding_per_recorded_finding(tmp_path):
    run = _challenged(tmp_path)
    reference_b_below_1(run)
    calibrate_run(run)
    recorded = read_json(run.calibration(PLAN))["findings"]
    assert recorded

    findings = _check(run)
    assert [f.artifact for f in findings] == [run.reference_b(PLAN)] * len(recorded)
    for finding, entry in zip(findings, recorded, strict=True):
        assert finding.message.endswith(f": {entry['message']}")


# --- a hand-edited verdict ---------------------------------------------------------


def _extra_input(verdict):
    verdict["inputs"]["../../etc/passwd"] = "0" * 64


def _no_task_input(verdict):
    del verdict["inputs"][f"04-instances/{PLAN}/task.json"]


def _ok_with_findings(verdict):
    verdict["findings"] = [{"file": "task.json", "message": "m"}]


def _not_ok_without_findings(verdict):
    verdict["ok"] = False


def _another_scenario_id(verdict):
    verdict["scenario_id"] = QUIET


def _findings_a_string(verdict):
    verdict["findings"] = "x"


HAND_EDITS = {
    "an extra input outside the run": _extra_input,
    "no task.json input": _no_task_input,
    "ok with findings": _ok_with_findings,
    "not ok and no findings": _not_ok_without_findings,
    "another scenario id": _another_scenario_id,
    "findings a string": _findings_a_string,
    "not JSON": "{",
    "a JSON list": "[]",
}


@pytest.mark.parametrize("edit", list(HAND_EDITS.values()), ids=list(HAND_EDITS))
def test_a_hand_edited_verdict_is_one_finding(tmp_path, monkeypatch, edit):
    run = _calibrated(tmp_path)
    path = run.calibration(PLAN)
    if isinstance(edit, str):
        path.write_text(edit, encoding="utf-8")
    else:
        _edit(path, edit)

    root = run.root.resolve()
    with _opened(monkeypatch) as opened:
        own = _check(run)
    assert [f.artifact for f in own] == [path], own
    outside = [p for p in opened if not p.resolve().is_relative_to(root)]
    assert outside == [], f"the check opened a path outside the run: {outside}"
    assert [f.artifact for f in check_all(run)] == [path]


FINDINGS_ENTRIES = {
    "not an object": [5],
    "a file outside the task files": [{"file": "../../../etc/passwd", "message": "m"}],
    "a file that is not a string": [{"file": ["task.json"], "message": "m"}],
    "no message": [{"file": "task.json"}],
    "an empty message": [{"file": "task.json", "message": ""}],
    "a message that is not a string": [{"file": "task.json", "message": 7}],
}


@pytest.mark.parametrize("entries", list(FINDINGS_ENTRIES.values()), ids=list(FINDINGS_ENTRIES))
def test_a_malformed_finding_of_a_failing_verdict_is_one_finding_on_the_verdict(tmp_path, entries):
    """No file name taken from a verdict is joined into a path before it is one of
    calibrate.TASK_FILES."""
    run = _calibrated(tmp_path)

    def fail(verdict):
        verdict.update(ok=False, findings=entries)

    _edit(run.calibration(PLAN), fail)
    findings = check_all(run)
    assert [f.artifact for f in findings] == [run.calibration(PLAN)], findings


@pytest.mark.parametrize("digest", ["nope", 7, None, "A" * 64])
def test_an_input_digest_that_is_not_a_sha256_is_one_finding_on_the_verdict(tmp_path, digest):
    run = _calibrated(tmp_path)

    def change(verdict):
        verdict["inputs"][f"04-instances/{PLAN}/task.json"] = digest

    _edit(run.calibration(PLAN), change)
    findings = check_all(run)
    assert [f.artifact for f in findings] == [run.calibration(PLAN)], findings


def test_a_verdict_with_no_inputs_is_one_finding_on_it(tmp_path):
    """The stage always writes scenario_id, inputs and findings, so check-refs
    requires them on a file under 05-calibration/."""
    for key in ("scenario_id", "inputs", "findings"):
        run = _calibrated(tmp_path / key)
        _edit(run.calibration(PLAN), lambda verdict, key=key: verdict.pop(key))
        findings = check_all(run)
        assert [f.artifact for f in findings] == [run.calibration(PLAN)], (key, findings)


_TRUNCATED = '{"schema_version": "0.1", "ta'
# What the finding on a verdict calibration_states does not read says: when
# calibrate writes a verdict, so the reader knows whether it will write this one.
_WRITES_ONLY = (
    "calibrate writes a verdict only for an active artifact scenario that has an instance folder"
)


def _active_verdict(tmp_path):
    """An active artifact instance's verdict, which calibrate writes again."""
    run = _calibrated(tmp_path)
    path = run.calibration(PLAN)
    return run, path, [(path, "malformed JSON"), (path, "rubrica calibrate --run")]


def _rejected_verdict(tmp_path, reason):
    run = _challenged(tmp_path)
    reference_b_below_1(run)
    calibrate_run(run)
    _reject(run, PLAN, reason)
    return run, run.calibration(PLAN)


def _failed_calibration_verdict(tmp_path):
    """The evidence a failed_calibration rejection cites: that rule names it too."""
    run, path = _rejected_verdict(tmp_path, "failed_calibration")
    return run, path, [(path, "malformed JSON"), (run.scenarios, "does not parse")]


def _otherwise_rejected_verdict(tmp_path):
    """A rejected scenario's last verdict: nothing else reads it."""
    run, path = _rejected_verdict(tmp_path, "ambiguous")
    return run, path, [(path, "malformed JSON"), (path, _WRITES_ONLY)]


def _stray_verdict(tmp_path):
    run = _calibrated(tmp_path)
    path = run.calibration_dir / "foo.json"
    return run, path, [(path, "id of no scenario"), (path, "malformed JSON"), (path, _WRITES_ONLY)]


def _instance_less_verdict(tmp_path):
    """An active artifact scenario's verdict whose instance folder is gone. Moved, not
    removed, so a test can put it back as instantiate would write it."""
    run = _calibrated(tmp_path)
    shutil.move(run.instance_dir(PLAN), tmp_path / "moved-instance")
    path = run.calibration(PLAN)
    return run, path, [(path, "malformed JSON"), (path, _WRITES_ONLY)]


UNPARSEABLE_VERDICTS = {
    "an active instance's": _active_verdict,
    "a failed_calibration rejection's": _failed_calibration_verdict,
    "another rejected scenario's": _otherwise_rejected_verdict,
    "a stray one": _stray_verdict,
    "an active scenario's with no instance folder": _instance_less_verdict,
}


@pytest.mark.parametrize(
    "make", list(UNPARSEABLE_VERDICTS.values()), ids=list(UNPARSEABLE_VERDICTS)
)
def test_a_verdict_that_does_not_parse_is_a_finding_and_blocks_no_other_check(tmp_path, make):
    """check_readable does not list 05-calibration/, so one verdict that does not
    parse never stops every other checker. calibrate writes again only an active
    artifact instance's verdict, so a verdict that does not parse is a finding
    here whichever scenario it is for, or none."""
    run, path, expected = make(tmp_path)
    path.write_text(_TRUNCATED, encoding="utf-8")
    # Another checker's finding, on a file no calibration rule reads.
    run.verdict(QUIET).unlink()
    assert check_readable(run) == []
    calibration = _check(run)
    for artifact, said in expected:
        assert any(f.artifact == artifact and said in f.message for f in calibration), (
            artifact,
            said,
            calibration,
        )
    assert {f.artifact for f in calibration} == {artifact for artifact, _ in expected}
    findings = check_all(run)
    assert all(f in findings for f in calibration), findings
    assert any(
        f.artifact == run.instance_dir(QUIET) and "has no verdict" in f.message for f in findings
    ), findings


@pytest.mark.parametrize(
    ("make", "written"),
    [
        (_instance_less_verdict, True),
        (_failed_calibration_verdict, False),
        (_otherwise_rejected_verdict, False),
        (_stray_verdict, False),
    ],
    ids=[
        "an active scenario's, once its instance folder is back",
        "a failed_calibration rejection's",
        "another rejected scenario's",
        "a stray one",
    ],
)
def test_calibrate_writes_again_only_what_the_finding_says_it_writes(tmp_path, make, written):
    """The finding on a verdict that does not parse says calibrate writes a verdict
    only for an active artifact scenario that has an instance folder. That is true
    both ways: once instantiate writes the missing folder, calibrate writes the
    verdict again, and it leaves a stray one or a rejected scenario's as it is."""
    run, path, _ = make(tmp_path)
    path.write_text(_TRUNCATED, encoding="utf-8")
    moved = tmp_path / "moved-instance"
    if moved.exists():
        shutil.move(moved, run.instance_dir(PLAN))
    calibrate_run(run)
    assert (path.read_text(encoding="utf-8") != _TRUNCATED) == written
    if written:
        assert read_json(path)["ok"] is True
        assert _check(run) == []


def test_an_outcome_class_that_is_no_longer_the_scenarios_is_out_of_date(tmp_path):
    """The outcome class is an input of calibrate() too, though no file holds it.
    A verdict computed for another outcome class is out of date."""
    run = _calibrated(tmp_path)
    _edit(run.calibration(QUIET), lambda verdict: verdict.update(outcome_class="success"))
    [finding] = check_all(run)
    assert finding.artifact == run.calibration(QUIET)
    assert "out of date" in finding.message
    assert "exempt" in finding.message


# --- verdicts for no artifact instance ---------------------------------------------


def test_a_verdict_for_an_unknown_or_tool_scenario_is_a_finding(tmp_path):
    run = _calibrated(tmp_path / "artifact")
    stray = run.calibration_dir / "scn-nobody.json"
    stray.write_bytes(run.calibration(PLAN).read_bytes())
    [finding] = check_all(run)
    assert finding.artifact == stray

    tool = build_toy_run(tmp_path / "tool" / "runs", upto="challenge")
    assert check_all(tool) == [], "the baseline this run is measured against"
    tool.calibration_dir.mkdir()
    verdict = tool.calibration(SIDS[0])
    verdict.write_bytes(run.calibration(PLAN).read_bytes())
    [finding] = check_all(tool)
    assert finding.artifact == verdict


def test_a_rejected_scenarios_verdict_is_not_checked(tmp_path):
    """A rejected scenario keeps its last verdict as evidence, so it is not held
    to being current or passing."""
    run = _challenged(tmp_path)
    reference_b_below_1(run)
    calibrate_run(run)
    assert read_json(run.calibration(PLAN))["ok"] is False
    _reject(run, PLAN, "ambiguous")
    assert _check(run) == []
    _rewrite_seed(run, PLAN)
    assert _check(run) == []


# --- the failed_calibration rejection ------------------------------------------------


def _passing_verdict(tmp_path):
    run = _calibrated(tmp_path)
    return run, PLAN


def _no_verdict_and_no_dir(tmp_path):
    return _challenged(tmp_path), PLAN


def _no_verdict(tmp_path):
    run = _calibrated(tmp_path)
    run.calibration(PLAN).unlink()
    return run, PLAN


def _a_tool_scenario(tmp_path):
    return build_toy_run(tmp_path / "runs", upto="challenge"), SIDS[0]


WITHOUT_A_FAILING_VERDICT = {
    "a passing verdict": _passing_verdict,
    "no verdict and no 05-calibration": _no_verdict_and_no_dir,
    "no verdict": _no_verdict,
    "a tool scenario": _a_tool_scenario,
}


@pytest.mark.parametrize(
    "make", list(WITHOUT_A_FAILING_VERDICT.values()), ids=list(WITHOUT_A_FAILING_VERDICT)
)
def test_failed_calibration_needs_a_failing_verdict(tmp_path, make):
    run, sid = make(tmp_path)
    _reject(run, sid, "failed_calibration")
    [finding] = _check(run)
    assert finding.artifact == run.scenarios
    assert finding.pointer == f"/scenarios/{_scenario_index(run, sid)}/rejected_reason"
    assert "failed_calibration" in finding.message


def test_a_failed_calibration_rejection_with_a_failing_verdict_is_clean(tmp_path):
    run = _challenged(tmp_path)
    reference_b_below_1(run)
    calibrate_run(run)
    _reject(run, PLAN, "failed_calibration")
    assert _check(run) == []


# --- task.json's task_id ----------------------------------------------------------


@pytest.mark.parametrize("task_id", ["scn-other", 7, None, ["scn-plan"]])
def test_task_id_must_be_the_scenario_id(tmp_path, task_id):
    run = build_toy_artifact_run(tmp_path / "runs", upto="instantiate")
    assert check_instances(run) == []
    _edit(run.artifact_task(PLAN), lambda task: task.update(task_id=task_id))

    findings = check_instances(run)
    at_task_id = [f for f in findings if f.pointer == "/task_id"]
    assert [f.artifact for f in at_task_id] == [run.artifact_task(PLAN)], findings
    assert PLAN in at_task_id[0].message
    if isinstance(task_id, str):
        assert findings == at_task_id
    assert all(f.artifact == run.artifact_task(PLAN) for f in findings), findings


def test_a_task_with_no_task_id_is_a_finding_at_task_id(tmp_path):
    run = build_toy_artifact_run(tmp_path / "runs", upto="instantiate")
    _edit(run.artifact_task(PLAN), lambda task: task.pop("task_id"))
    findings = check_instances(run)
    assert [f.artifact for f in findings if f.pointer == "/task_id"] == [run.artifact_task(PLAN)]


# --- calibration_states -----------------------------------------------------------


def _pass(run):
    pass


def _fail(run):
    def fail(verdict):
        verdict.update(ok=False, findings=[{"file": "reference_b.json", "message": "m"}])

    _edit(run.calibration(PLAN), fail)


def _out_of_date(run):
    _rewrite_seed(run, PLAN)


def _missing(run):
    run.calibration(PLAN).unlink()


def _malformed(run):
    _edit(run.calibration(PLAN), _findings_a_string)


STATE_CASES = {
    "pass": _pass,
    "fail": _fail,
    "out_of_date": _out_of_date,
    "missing": _missing,
    "malformed": _malformed,
}


@pytest.mark.parametrize(("state", "make"), list(STATE_CASES.items()), ids=list(STATE_CASES))
def test_calibration_states_match_the_findings(tmp_path, state, make):
    run = _calibrated(tmp_path)
    make(run)
    states = _states(run)
    assert all(isinstance(s, CalibrationState) for s in states)
    want = {PLAN: state, QUIET: "pass"}
    assert [(s.scenario_id, s.state) for s in states] == [
        (sid, want[sid]) for sid in _scenario_order(run)
    ]
    assert [f for s in states for f in s.findings] == _check(run)
    if state == "pass":
        assert all(s.findings == [] for s in states)
    else:
        [plan] = [s for s in states if s.scenario_id == PLAN]
        assert plan.findings


def test_a_calibration_state_is_frozen(tmp_path):
    run = _calibrated(tmp_path)
    state = _states(run)[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        state.state = "fail"


def test_calibration_states_cover_only_active_artifact_instances(tmp_path):
    run = _calibrated(tmp_path)
    _reject(run, PLAN, "ambiguous")
    assert [s.scenario_id for s in _states(run)] == [QUIET]
    tool = build_toy_run(tmp_path / "tool" / "runs", upto="challenge")
    assert calibration_states(tool, read_json(tool.world_model), read_json(tool.scenarios)) == []


@pytest.mark.parametrize("world", [None, [], "x", {}])
def test_calibration_states_never_raise_on_a_malformed_world_or_scenario_list(tmp_path, world):
    run = _calibrated(tmp_path)
    assert calibration_states(run, world, read_json(run.scenarios)) == []
    assert check_calibration(run, world, read_json(run.scenarios)) == []
    for scenarios in (None, [], "x", {}, {"scenarios": "x"}, {"scenarios": [5, {"id": 7}]}):
        assert calibration_states(run, read_json(run.world_model), scenarios) == []


# --- unreadable inputs: exit 2 ------------------------------------------------------


def _check_refs(run, capsys):
    code = cli.main(["check-refs", "--run", str(run.root)])
    return code, capsys.readouterr()


@pytest.mark.skipif(_running_as_root, reason="root reads a chmod 000 file")
@pytest.mark.parametrize("target", ["verdict", "stray verdict", "directory"])
def test_an_unreadable_verdict_or_calibration_dir_is_exit_two(tmp_path, capsys, target):
    """A stray verdict is read too, though calibration_states skips it: it is
    held to parsing, and a file that cannot be read is exit 2 in every checker."""
    run = _calibrated(tmp_path)
    if target == "stray verdict":
        path = run.calibration_dir / "foo.json"
        path.write_bytes(run.calibration(PLAN).read_bytes())
    else:
        path = run.calibration(PLAN) if target == "verdict" else run.calibration_dir
    mode = path.stat().st_mode
    path.chmod(0o000)
    try:
        code, captured = _check_refs(run, capsys)
    finally:
        path.chmod(mode)
    assert code == 2, captured.out
    assert captured.out.strip() == ""
    assert captured.err.startswith("error: ")
    assert "Traceback" not in captured.err


def test_a_read_only_verdict_is_read(tmp_path, capsys):
    run = _calibrated(tmp_path)
    path = run.calibration(PLAN)
    path.chmod(0o444)
    try:
        code, captured = _check_refs(run, capsys)
    finally:
        path.chmod(0o644)
    assert code == 0, captured.out


def test_check_refs_prints_the_calibration_findings(tmp_path, capsys):
    run = _calibrated(tmp_path)
    run.calibration(PLAN).unlink()
    code, captured = _check_refs(run, capsys)
    assert code == 1
    [line] = captured.out.strip().splitlines()
    assert str(run.calibration(PLAN)) in line
    assert "no calibration verdict" in line
    assert "Traceback" not in captured.err


def test_check_refs_prints_a_recorded_message_over_two_lines_on_one_line(tmp_path, capsys):
    """The exit-code contract is one finding per line, each naming its artifact.

    The pack's renderer raises with a newline in its message, and the verdict
    keeps the text as calibrate wrote it. check-refs folds each run of white
    space in the recorded message into one space, as `calibrate --run` prints
    it. Measured before: each finding took two stdout lines, and the second
    named no artifact.
    """
    run = _challenged(tmp_path)
    render_raises_over_two_lines(run)
    calibrate_run(run)
    recorded = [e for sid in ARTIFACT_SIDS for e in read_json(run.calibration(sid))["findings"]]
    assert recorded, "fixture-cannot-reach: no verdict records a finding"
    assert all("\n" in e["message"] for e in recorded), "fixture-cannot-reach: no newline"

    code, captured = _check_refs(run, capsys)
    assert code == 1, captured
    lines = captured.out.splitlines()
    assert len(lines) == len(recorded), lines
    for line in lines:
        assert line.startswith(f"[refs] {run.root / '04-instances'}/"), line
        assert line.endswith(f": {RAISED_OVER_TWO_LINES}"), line
