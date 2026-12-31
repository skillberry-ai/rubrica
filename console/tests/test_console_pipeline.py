"""The console's step model: what a run's files on disk say is done and next.

Read-only and pure, so it is tested directly over toy-run checkpoints rather than
through the server.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import pytest
from rubrica_console import pipeline
from rubrica_console.pipeline import DONE, FAILED, READY, WAITING, Ledger

from rubrica import cli as rubrica_cli
from rubrica import refs
from rubrica.artifacts import read_json, write_json
from rubrica.calibrate_stage import calibrate_run
from rubrica.paths import RunPaths
from tests.harness_run import build_toy_trials_run, write_reference_harness_run
from tests.toy import build_toy_run
from tests.toy_artifact import (
    ARTIFACT_SIDS,
    build_toy_artifact_run,
    reference_b_below_1,
    toy_artifact_answers,
    toy_artifact_verdict,
)
from tests.unit.test_trials import _three_trials

# The step a run stopped after each checkpoint should offer next. The toy run's
# own checkpoints, so a stage added to the walk without a checkpoint here is the
# thing the parametrisation below makes visible.
_NEXT = {
    "triage-slices": "triage-objective",
    "triage-objective": "triage-rule",
    "triage-rule": "triage-audit",
    "triage-audit": "triage-seal",
    "triage-seal": "gate-0",
    "intake": "extract",
    "extract": "reconcile-subjects",
    "reconcile-gaps": "reconcile-services",
    "reconcile-services": "synthesise-interfaces",
    "synthesise-interfaces": "reconcile-seal",
    "reconcile-seal": "gate-1",
    "propose": "round-1/propose-seal",
    "propose-seal": "round-1/score",
    "score": "round-1/propose-seal-2",
    "score-seal": "gate-2",
    "instantiate": "challenge",
    "challenge": "gate-3",
}


@pytest.mark.parametrize("upto", sorted(_NEXT))
def test_each_checkpoint_offers_the_next_step_of_the_walk(tmp_path, upto):
    run = build_toy_run(tmp_path, upto=upto)
    if upto == "score":
        # The builder writes 02-scenarios.json and the score part back to back, and
        # on a filesystem with a coarse mtime clock the two tie: measured 18 ties in
        # 20 builds on WSL2 ext4 (4ms ticks), while CI passes. pipeline's `>=` then
        # reads the second seal as done. The `>=` is not the defect: the score-seal
        # checkpoint writes the part, the re-seal and the coverage inside one tick
        # too, and needs all three read as done. A real score dispatch takes
        # minutes, so make the part as strictly newer as it would be.
        later = max(os.stat(p).st_mtime_ns for p in run.root.rglob("*.json")) + 10**9
        os.utime(run.score_part(1), ns=(later, later))
    steps = pipeline.steps(run)
    nxt = pipeline.next_step(steps)
    assert nxt is not None and nxt.id == _NEXT[upto]
    assert nxt.status == READY
    # Everything after the next step that is not done is waiting, never ready.
    after = steps[steps.index(nxt) + 1 :]
    assert all(s.status in (DONE, WAITING) for s in after)


def test_a_complete_run_waits_only_on_gate_3_then_emit(tmp_path):
    run = build_toy_run(tmp_path)
    steps = pipeline.steps(run)
    assert pipeline.next_step(steps).id == "gate-3"


def test_the_survey_path_has_triage_steps_and_the_intake_path_does_not(tmp_path):
    survey = build_toy_run(tmp_path / "a", upto="triage-seal")
    intake = build_toy_run(tmp_path / "b", upto="intake")
    assert pipeline.find(pipeline.steps(survey), "triage-rule") is not None
    assert pipeline.find(pipeline.steps(intake), "triage-rule") is None


def test_every_step_carries_a_one_line_summary(tmp_path):
    # Both paths, so the triage steps and the late steps are all reached, and an
    # artifact run for its calibrate steps; a step added to the walk without a
    # line in SUMMARIES fails here, not in the UI.
    seen = pipeline.steps(build_toy_run(tmp_path / "a", upto="triage-seal"))
    seen += pipeline.steps(build_toy_run(tmp_path / "b"))
    seen += pipeline.steps(build_toy_artifact_run(tmp_path / "c"))
    missing = sorted({s.id for s in seen if not s.summary})
    assert not missing
    assert all("\n" not in s.summary for s in seen)
    # And no line is left over for a step the walk no longer has.
    keys = {s.id.rsplit("/", 1)[-1] for s in seen}
    assert set(pipeline.SUMMARIES) <= keys


def test_fan_out_members_come_from_the_run_files(tmp_path):
    run = build_toy_run(tmp_path, upto="intake")
    extract = pipeline.find(pipeline.steps(run), "extract")
    inputs = [i["artifact_id"] for i in json.loads(run.manifest.read_text())["inputs"]]
    assert sorted(extract.members_todo) == sorted(inputs)
    assert extract.recipe[0] == {"op": "fanout", "stage": "extract", "ids": extract.members_todo}
    # check-refs comes after the fan-out, once, never per member.
    assert [op["op"] for op in extract.recipe] == ["fanout", "validate", "check-refs", "record"]


def test_a_free_text_gate_line_counts_and_a_mid_sentence_mention_does_not(tmp_path):
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.decisions.write_text(
        "- 2026-10-07T19:15:47Z round loop note: Gate 1 passed without review\n",
        encoding="utf-8",
    )
    assert pipeline.find(pipeline.steps(run), "gate-1").status == READY
    with run.decisions.open("a", encoding="utf-8") as fh:
        fh.write("- 2026-10-07T16:29:53Z Gate 1: user approved the world model\n")
    assert pipeline.find(pipeline.steps(run), "gate-1").status == DONE


def test_an_approve_after_a_file_with_no_final_newline_is_found(tmp_path):
    # A reviewer hand-edits decisions.md and saves it without a final newline. The
    # Approve button writes through `decide`; before T-82 that entry was glued onto
    # the hand-written line, so it did not start with `- ` and the gate stayed open.
    from rubrica.manifest import decide

    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.decisions.write_bytes(b"- 2026-11-18T10:00:00Z hand note without newline")
    decide(run, "human gate 1 (console): looks good")
    assert pipeline.approved_gates(run) == {1}


@pytest.mark.parametrize(
    "line",
    [
        "- 2026-11-18T00:00:00Z gate 2 not approved: rework scn-003 first",
        "- 2026-11-18T00:00:00Z Gate 1: changes requested, services grouping is wrong",
        "- 2026-11-18T00:00:00Z gate 3 is still open, waiting on the owner",
        "- 2026-11-18T00:00:00Z human gate 2: not approved, scn-003 is wrong",
        "- 2026-11-18T00:00:00Z Gate 1: NOT PASSED yet",
        "- 2026-11-18T00:00:00Z console: feedback on gate 2, not approved: redo it",
    ],
)
def test_a_gate_line_that_is_not_an_approval_passes_no_gate(tmp_path, line):
    # "Record a decision" writes free text as `- <ts> <text>`, so a reviewer typing
    # "gate 2 not approved" must not open the way for "Run to next gate".
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.decisions.write_text(line + "\n", encoding="utf-8")
    assert pipeline.approved_gates(run) == set()


@pytest.mark.parametrize(
    ("line", "gate"),
    [
        ("- 2026-11-18T00:00:00Z human gate 2 (console): looks good", 2),
        ("- 2026-11-18T00:00:00Z Gate 1: user approved the world model", 1),
        ("- 2026-11-18T00:00:00Z gate 3: verdicts read", 3),
        ("- 2026-11-18T00:00:00Z human gate 0: triage reads right", 0),
        # The `(console)` form is written only by the Approve button, and clicking
        # Approve is the approval, so the note after the colon is never read as a
        # refusal -- "Rejected tests look right" is a natural gate-3 note, since gate 3
        # reviews which tests were redone or rejected. (T-79 had the second case
        # below as a non-approval; that left a clicked Approve with the gate open.)
        ("- 2026-11-18T10:00Z human gate 3 (console): rejected tests look right, approve", 3),
        ("- 2026-11-18T00:00:00Z human gate 2 (console): Rejected, scn-003 is wrong", 2),
    ],
)
def test_a_gate_line_in_a_documented_form_counts(tmp_path, line, gate):
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.decisions.write_text(line + "\n", encoding="utf-8")
    assert pipeline.approved_gates(run) == {gate}


def test_a_non_utf8_byte_in_decisions_md_drops_no_approval(tmp_path):
    # decisions.md is hand-edited, so a line saved as Latin-1 (byte 0xe9 for "e
    # acute") is something a reviewer can produce. Before T-81 that one byte made
    # the whole file read as empty, and every gate approved earlier showed as
    # waiting again. Now only the bad byte is replaced: the other lines still
    # count, and the bad line counts too when it is otherwise an approval.
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.decisions.write_bytes(
        b"- 2026-11-18T09:00Z human gate 1 (console): world model reads right\n"
        b"- 2026-11-18T10:00Z human gate 2 (console): ok caf\xe9\n"
    )
    assert pipeline.approved_gates(run) == {1, 2}
    assert pipeline.find(pipeline.steps(run), "gate-1").status == DONE


def test_a_gate_is_inferred_passed_when_a_later_stage_ran(tmp_path):
    run = build_toy_run(tmp_path, upto="propose")
    gate = pipeline.find(pipeline.steps(run), "gate-1")
    assert gate.status == DONE
    assert "later stage" in gate.reason


def test_blocking_gaps_are_named_on_gate_1(tmp_path):
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    world = json.loads(run.world_model.read_text())
    world.setdefault("gaps", []).append({"id": "gap-x", "blocks": ["instantiate"]})
    run.world_model.write_text(json.dumps(world), encoding="utf-8")
    gate = pipeline.find(pipeline.steps(run), "gate-1")
    assert any("gap-x" in n and "instantiate" in n for n in gate.notes)


def test_a_re_score_makes_both_later_seals_stale(tmp_path):
    """B9's reject path: a rewritten score part means both seals must run again."""
    run = build_toy_run(tmp_path, upto="score-seal")
    later = max(os.stat(p).st_mtime_ns for p in run.root.rglob("*.json")) + 10**9
    os.utime(run.score_part(1), ns=(later, later))
    steps = pipeline.steps(run)
    assert pipeline.find(steps, "round-1/propose-seal-2").status == READY
    assert pipeline.find(steps, "round-1/score-seal").status == WAITING


def test_no_closable_holes_ends_the_loop(tmp_path):
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.decisions.write_text(
        "- 2026-10-12T00:00:00Z human gate 1 (console): ok\n"
        "- 2026-10-12T00:00:01Z round 1: no closable holes; the loop ends (console)\n",
        encoding="utf-8",
    )
    steps = pipeline.steps(run)
    assert pipeline.find(steps, "round-1/propose") is None
    assert pipeline.next_step(steps).id == "gate-2"


def test_a_human_can_stop_the_loop_after_a_round(tmp_path):
    run = build_toy_run(tmp_path, upto="score-seal")
    doc = json.loads(run.coverage_round(1).read_text())
    doc["verdict"] = "continue"
    run.coverage_round(1).write_text(json.dumps(doc), encoding="utf-8")
    # A `continue` under the round cap opens round 2 ...
    manifest = json.loads(run.manifest.read_text())
    manifest["limits"]["max_rounds"] = 3
    run.manifest.write_text(json.dumps(manifest), encoding="utf-8")
    assert pipeline.find(pipeline.steps(run), "round-2/propose-batches") is not None
    # ... and a recorded ruling closes it.
    with run.decisions.open("a", encoding="utf-8") as fh:
        fh.write("- 2026-10-12T00:00:00Z round loop stopped after round 1 (console): enough\n")
    steps = pipeline.steps(run)
    assert pipeline.find(steps, "round-2/propose-batches") is None
    assert pipeline.next_step(steps).id == "gate-2"


def test_the_ledger_overrides_disk_both_ways(tmp_path):
    run = build_toy_run(tmp_path, upto="intake")
    accepted = pipeline.steps(run, Ledger(accepted={"extract"}))
    assert pipeline.find(accepted, "extract").status == DONE
    assert pipeline.next_step(accepted).id == "reconcile-subjects"
    run2 = build_toy_run(tmp_path / "b", upto="extract")
    failed = pipeline.steps(run2, Ledger(failed={"extract"}))
    assert pipeline.find(failed, "extract").status == FAILED
    assert pipeline.next_step(failed).id == "extract"


def test_a_malformed_artifact_reads_as_not_done_rather_than_raising(tmp_path):
    run = build_toy_run(tmp_path, upto="extract")
    run.subjects.write_text("not json", encoding="utf-8")
    steps = pipeline.steps(run)
    contradict = pipeline.find(steps, "reconcile-contradict")
    assert contradict.members_todo == [] and contradict.status != DONE


def test_followup_counts_re_seeds_once_and_rejects(tmp_path):
    run = build_toy_run(tmp_path)
    a, b = run.scenario_ids_with_instances()[:2]
    for sid in (a, b):
        doc = json.loads(run.verdict(sid).read_text())
        doc["verdict"] = "re-seed"
        run.verdict(sid).write_text(json.dumps(doc), encoding="utf-8")
    step = pipeline.find(pipeline.steps(run, Ledger(reseeded={a})), "followup")
    op = step.recipe[0]
    # b gets its one re-seed; a already had it, so its second re-seed is a reject.
    assert op["reseed"] == [b]
    assert op["reject"] == [a]


# -- calibrate, on a run with an artifact scenario (B9a) ---------------------------

# The steps the toy artifact run writes no output for: the builder writes only the
# reconcile parts the seal reads. A human accepts them here, so the steps after
# them can be ready.
_ARTIFACT_RUN_SKIPS = (
    "reconcile-subjects",
    "reconcile-contradict",
    "reconcile-services",
    "synthesise-interfaces",
)
# The suite steps of a run with no artifact scenario, as they were before calibrate.
_TOOL_SUITE = ["gate-2", "instantiate", "challenge", "followup", "gate-3", "emit", "smoke"]


def _artifact_ledger(**kw) -> Ledger:
    return Ledger(accepted=set(_ARTIFACT_RUN_SKIPS), **kw)


def _calibration_followup(run, ledger: Ledger) -> dict:
    return pipeline.find(pipeline.steps(run, ledger), "calibrate-followup").recipe[0]


def _set_verdict(run, sid: str, verdict: str) -> None:
    doc = json.loads(run.verdict(sid).read_text())
    doc["verdict"] = verdict
    run.verdict(sid).write_text(json.dumps(doc), encoding="utf-8")


def test_calibrate_step_follows_challenge_on_an_artifact_run(tmp_path):
    run = build_toy_artifact_run(tmp_path / "artifact", upto="challenge")
    steps = pipeline.steps(run, _artifact_ledger())
    ids = [s.id for s in steps]
    assert ids[ids.index("followup") + 1 : ids.index("gate-3")] == [
        "calibrate",
        "calibrate-followup",
    ]
    calibrate = pipeline.find(steps, "calibrate")
    assert calibrate.kind == pipeline.CODE and not calibrate.calls_model
    assert calibrate.recipe == [{"op": "calibrate"}]
    assert pipeline.next_step(steps) is calibrate
    # Once calibrate has written a passing verdict for each instance, both steps
    # are done and gate 3 is next.
    calibrated = pipeline.steps(build_toy_artifact_run(tmp_path / "calibrated"), _artifact_ledger())
    assert pipeline.find(calibrated, "calibrate").status == DONE
    assert pipeline.find(calibrated, "calibrate-followup").status == DONE
    assert pipeline.next_step(calibrated).id == "gate-3"
    # A tool run has no artifact scenario: no such step, and its steps are the ones
    # it had before.
    tool = pipeline.steps(build_toy_run(tmp_path / "tool"))
    assert [s.id for s in tool if s.phase == "Suite"] == _TOOL_SUITE
    assert not [op for s in tool for op in s.recipe if op["op"].startswith("calibrate")]


def test_a_failing_instance_is_recalibrated_once_then_rejected(tmp_path):
    run = build_toy_artifact_run(tmp_path)
    reference_b_below_1(run)
    assert calibrate_run(run), "fixture-cannot-reach: scn-plan must fail calibrate"
    # Its first failure: its one re-dispatch is not spent.
    first = _calibration_followup(run, _artifact_ledger())
    assert (first["recalibrate"], first["reject"]) == (["scn-plan"], [])
    step = pipeline.find(pipeline.steps(run, _artifact_ledger()), "calibrate-followup")
    assert step.status == READY and step.members_todo == ["scn-plan"]
    assert pipeline.find(pipeline.steps(run, _artifact_ledger()), "calibrate").status == DONE
    # The re-dispatch is spent: in the console's ledger it is the set a re-seed
    # spends too, so a failure after a calibration repair, and a first failure
    # after a re-seed by challenge, are both a rejection.
    spent = _calibration_followup(run, _artifact_ledger(reseeded={"scn-plan"}))
    assert (spent["recalibrate"], spent["reject"]) == ([], ["scn-plan"])


@pytest.mark.parametrize("verdict", ["reject", "re-seed"])
def test_the_challenge_verdict_decides_first(tmp_path, verdict):
    """B9a: an instance whose challenge verdict is not accept is B9's, so the
    challenge follow-up acts on it and the calibration follow-up lists it for nothing."""
    run = build_toy_artifact_run(tmp_path)
    reference_b_below_1(run)
    calibrate_run(run)
    _set_verdict(run, "scn-plan", verdict)
    steps = pipeline.steps(run, _artifact_ledger())
    follow = pipeline.find(steps, "calibrate-followup").recipe[0]
    assert (follow["recalibrate"], follow["reject"]) == ([], [])
    assert "scn-plan" in pipeline.find(steps, "followup").members_todo


def test_a_verdict_calibrate_rewrites_or_never_writes_is_listed_for_no_repair(tmp_path):
    """Only a current, failing verdict is an instance to repair. An out-of-date or
    missing one is fixed by running calibrate again, so the calibrate step is the
    one to run; a stray one (no such scenario) is neither, and no instance is
    re-dispatched or rejected for it."""
    run = build_toy_artifact_run(tmp_path)
    # After calibrate: scn-plan's verdict no longer matches its reference_b.
    reference_b_below_1(run)
    shutil.copyfile(run.calibration("scn-quiet"), run.calibration("scn-stray"))
    run.calibration("scn-quiet").unlink()
    for ledger in (_artifact_ledger(), _artifact_ledger(reseeded={"scn-plan", "scn-quiet"})):
        follow = _calibration_followup(run, ledger)
        assert (follow["recalibrate"], follow["reject"]) == ([], [])
    steps = pipeline.steps(run, _artifact_ledger())
    assert pipeline.find(steps, "calibrate").status == READY
    assert pipeline.find(steps, "calibrate-followup").status == WAITING


def test_emit_is_done_on_a_run_whose_only_output_is_the_dataset(tmp_path):
    """`emit --format aeh` writes 06-dataset/ and no 06-suite/. The emit step reads
    as done from either output, and so does gate 3, which a later stage passed."""
    from rubrica.emit_aeh import emit_dataset

    run = build_toy_artifact_run(tmp_path)
    before = pipeline.steps(run, _artifact_ledger())
    assert pipeline.find(before, "emit").status == WAITING
    assert pipeline.next_step(before).id == "gate-3"
    emit_dataset(run)
    assert run.scenario_ids_with_cases() and not run.scenario_ids_with_tasks()
    after = pipeline.steps(run, _artifact_ledger())
    assert pipeline.find(after, "emit").status == DONE
    gate = pipeline.find(after, "gate-3")
    assert gate.status == DONE
    assert gate.reason == "passed: a later stage already ran (no approval line recorded)"


# -- smoke: the outputs due, and what it needs from a human ------------------------


def _smoke(run, ledger: Ledger | None = None) -> pipeline.Step:
    return pipeline.find(pipeline.steps(run, ledger or _artifact_ledger()), "smoke")


def _smoke_with_runs(run, harness: Path) -> None:
    """`smoke --run RUN --runs FOLDER` with one harness run whose trials all score 1.0."""
    folder = write_reference_harness_run(run, harness, "t1")
    code = rubrica_cli.main(["smoke", "--run", str(run.root), "--runs", str(folder)])
    assert code == 0, "fixture-cannot-reach: smoke --runs must exit 0"


def test_smoke_step_needs_trials_on_a_dataset_run(tmp_path, capsys):
    """On a run whose only output is 06-dataset/, smoke is done once it has written
    07-replay.json and 07-trials.json. After the replay alone it is not: its reason
    asks for harness runs, and for no roster, since only 06-suite/'s packages run
    agents. Once trials are scored the step is done, and its op still takes --runs,
    so more runs can be imported."""
    run = build_toy_trials_run(tmp_path / "runs")
    assert run.replay_report.is_file() and not run.trials_report.exists()
    assert pipeline.smoke_needs_runs(run) and not pipeline.smoke_needs_roster(run)
    smoke = _smoke(run)
    assert (smoke.status, smoke.reason) == (READY, pipeline.RUNS_DUE)
    assert smoke.recipe == [{"op": "smoke", "agents": False, "runs": True}]
    _smoke_with_runs(run, tmp_path / "harness")
    assert not pipeline.smoke_needs_runs(run)
    smoke = _smoke(run)
    assert (smoke.status, smoke.reason) == (DONE, "")
    assert smoke.recipe == [{"op": "smoke", "agents": False, "runs": True}]


@pytest.mark.parametrize("missing", ["07-report.json", "07-replay.json", "07-trials.json"])
def test_a_mixed_run_is_smoked_only_when_each_output_due_exists(tmp_path, capsys, missing):
    """With packages in 06-suite/ and cases in 06-dataset/, all three outputs are due.
    The reason asks for a roster and, until a trial is stored, for harness runs."""
    run = build_toy_trials_run(tmp_path / "runs")
    (run.suite_dir / "scn-tool").mkdir(parents=True)
    smoke = _smoke(run)
    assert smoke.reason == f"{pipeline.ROSTER_DUE}; {pipeline.RUNS_DUE}"
    assert smoke.recipe == [{"op": "smoke", "agents": True, "runs": True}]
    # Without --agents smoke scores the dataset only; the packages' report stands in.
    _smoke_with_runs(run, tmp_path / "harness")
    run.report.write_text("{}\n", encoding="utf-8")
    assert (_smoke(run).status, _smoke(run).reason) == (DONE, pipeline.ROSTER_DUE)
    (run.root / missing).unlink()
    assert (_smoke(run).status, _smoke(run).reason) == (READY, pipeline.ROSTER_DUE)


def test_a_run_with_only_packages_is_smoked_once_07_report_exists(tmp_path):
    run = build_toy_run(tmp_path)
    (run.suite_dir / "scn-tool").mkdir(parents=True)
    smoke = _smoke(run, Ledger())
    assert (smoke.status, smoke.reason) == (READY, pipeline.ROSTER_DUE)
    assert smoke.recipe == [{"op": "smoke", "agents": True, "runs": False}]
    run.report.write_text("{}\n", encoding="utf-8")
    assert _smoke(run, Ledger()).status == DONE


def test_app_js_asks_for_a_roster_only_when_one_is_due():
    """The page asks for what smoke's reason says is due, in pipeline's own words,
    never because the step is smoke: a run whose only output is 06-dataset/ needs
    no roster. The roster and runs inputs follow the op's flags, which an accepted
    step's reason no longer shows."""
    app = (Path(pipeline.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    assert f'const ROSTER_DUE = "{pipeline.ROSTER_DUE}";' in app
    runs = re.search(r'^const RUNS_DUE = "([^"]+)";$', app, re.M)
    assert runs and pipeline.RUNS_DUE.startswith(runs.group(1))
    needs = re.search(r"^  const needs = (.*);\n  const needsInput = needs.length > 0;$", app, re.M)
    assert needs, "needsInput must come from `needs`, which reads the step's reason"
    assert "nxt.reason.includes(ROSTER_DUE)" in needs.group(1)
    assert "nxt.reason.includes(RUNS_DUE)" in needs.group(1)
    assert '.id === "smoke"' not in app
    assert app.count("smoke.agents") >= 2 and app.count("smoke.runs") >= 2


def test_the_instance_fanouts_calibrate_before_check_refs_once_calibrate_has_run(tmp_path):
    """Once 05-calibration/ exists, check-refs holds each verdict to its instance's
    files, so a re-dispatch of instantiate or challenge is calibrated before
    check-refs reads it: the two fan-outs end with the calibrate op, which runs
    calibrate, its layer-1 gate and check-refs. Before that, and on a tool run,
    their recipes are as they were."""

    def recipes(run, ledger):
        steps = pipeline.steps(run, ledger)
        return [pipeline.find(steps, sid).recipe for sid in ("instantiate", "challenge")]

    plain = ["fanout", "validate", "check-refs", "record"]
    tool = recipes(build_toy_run(tmp_path / "tool"), Ledger())
    before = recipes(build_toy_artifact_run(tmp_path / "b", upto="challenge"), _artifact_ledger())
    after = recipes(build_toy_artifact_run(tmp_path / "a"), _artifact_ledger())
    for recipe in tool + before:
        assert [op["op"] for op in recipe] == plain
    for was, now in zip(before, after, strict=True):
        assert now[2] == {"op": "calibrate"}
        assert now[:2] + now[3:] == was[:2] + was[3:]


@pytest.mark.parametrize("verdict", ["out-of-date", "missing"])
def test_only_an_active_artifact_instance_has_an_unwritten_verdict(tmp_path, verdict):
    """After calibrate, scn-plan's verdict is out of date or missing: calibrate could
    not read its instance. A stray verdict sits beside it, and that is no instance's.
    A failing verdict is the calibration follow-up's, so it is not unwritten either."""
    run = build_toy_artifact_run(tmp_path / "run")
    run.reference_b("scn-plan").unlink()
    if verdict == "missing":
        run.calibration("scn-plan").unlink()
    shutil.copyfile(run.calibration("scn-quiet"), run.calibration("scn-stray"))
    assert calibrate_run(run), "fixture-cannot-reach: calibrate must fail to read scn-plan"
    assert pipeline.unwritten_calibrations(run) == {"scn-plan"}
    failing = build_toy_artifact_run(tmp_path / "failing")
    reference_b_below_1(failing)
    calibrate_run(failing)
    assert pipeline.unwritten_calibrations(failing) == frozenset()


def test_no_verdict_is_unwritten_while_there_is_no_calibration_directory(tmp_path):
    """check-refs reports a verdict only once 05-calibration/ exists. A calibrate
    that could read no instance writes no verdict and no directory, so no verdict
    counts as unwritten then: validate's lines on them are the only report."""
    run = build_toy_artifact_run(tmp_path, upto="challenge")
    for sid in ("scn-plan", "scn-quiet"):
        run.reference_b(sid).unlink()
    assert calibrate_run(run), "fixture-cannot-reach: calibrate must fail to read both"
    assert not run.calibration_dir.exists()
    assert pipeline.unwritten_calibrations(run) == frozenset()


def test_calibrate_steps_take_the_late_phase(tmp_path):
    """Carry 39: the calibrate steps sit between B9's follow-up and gate 3, so they
    take the phase _late_steps gives the steps around them, not one of their own."""
    made = pipeline._calibrate_steps(None, Ledger(), [], {}, 1, phase="Late")
    assert [(s.id, s.phase) for s in made] == [
        ("calibrate", "Late"),
        ("calibrate-followup", "Late"),
    ]
    steps = pipeline.steps(build_toy_artifact_run(tmp_path, upto="challenge"), _artifact_ledger())
    ids = [s.id for s in steps]
    assert {s.phase for s in steps[ids.index("followup") : ids.index("gate-3") + 1]} == {"Suite"}


def test_a_hand_made_calibration_folder_on_a_tool_run_adds_no_op(tmp_path):
    """Carry 42: calibrate writes 05-calibration/ only for an artifact instance, so on
    a tool run the folder is hand-made and holds no verdict to keep current. The
    instance fan-outs keep their plain check-refs, and no step runs calibrate. B9's
    follow-up asks calibration_ran too (Jobs._calibrated_check_refs)."""
    run = build_toy_run(tmp_path)
    run.calibration_dir.mkdir()
    steps = pipeline.steps(run)
    assert [s.id for s in steps if s.phase == "Suite"] == _TOOL_SUITE
    assert not [op for s in steps for op in s.recipe if op["op"].startswith("calibrate")]
    assert not pipeline.calibration_ran(run)


def test_every_recipe_op_has_a_line_in_the_ui(tmp_path):
    """app.js shows each op as the commands it runs (OP_TEXT), before anything runs.

    An op with no line there shows only its name, so the page would not say what
    a click executes.
    """
    seen = pipeline.steps(build_toy_run(tmp_path / "a", upto="triage-seal"))
    seen += pipeline.steps(build_toy_run(tmp_path / "b"))
    seen += pipeline.steps(build_toy_artifact_run(tmp_path / "c"))
    ops = {op["op"] for step in seen for op in step.recipe}
    app = Path(pipeline.__file__).parent / "static" / "app.js"
    block = re.search(r"^const OP_TEXT = \{\n(.*?)^\};", app.read_text(), re.M | re.S)
    assert block, "fixture-cannot-reach: no OP_TEXT block in app.js"
    keys = set(re.findall(r'^  "?([\w-]+)"?:', block.group(1), re.M))
    assert ops <= keys, sorted(ops - keys)


# -- gate 4, and the tasks ruled task defects ---------------------------------------

_PLAN, _QUIET = ARTIFACT_SIDS
_SOUTH = "assertion:r-south"


def _trials(tmp_path) -> RunPaths:
    """The toy trials run with test_trials' three trials imported and scored.

    scn-plan's two causes, `incomplete` and `assertion:r-south`, have no ruling
    yet; scn-quiet's one trial scores 1.0 and has no cause.
    """
    run = build_toy_trials_run(tmp_path / "runs")
    harness = tmp_path / "harness"
    harness.mkdir()
    _three_trials(run, harness)
    code = rubrica_cli.main(["smoke", "--run", str(run.root), "--runs", str(harness)])
    assert code == 0, "fixture-cannot-reach: smoke --runs must exit 0"
    return run


def _rule(run, cause: str, ruling: str, *flags: str) -> None:
    argv = ["rule", "--run", str(run.root), "--scenario", _PLAN, "--cause", cause]
    argv += ["--ruling", ruling, "--reason", f"ruled {ruling} by a test", *flags]
    assert rubrica_cli.main(argv) == 0, f"fixture-cannot-reach: rule {cause} {ruling}"


def _step(run, step_id: str) -> pipeline.Step:
    return pipeline.find(pipeline.steps(run, _artifact_ledger()), step_id)


@pytest.mark.parametrize(
    ("line", "passes"),
    [
        # What Approve writes, and what rb-orchestrate records of a human's word.
        ("- 2026-12-29T00:00:00Z human gate 4 (console): every cause is ruled", True),
        ("- 2026-12-29T00:00:00Z human gate 4: the rulings read right", True),
        # Any writer's note: a model's included. Only a human passes gate 4.
        ("- 2026-12-29T00:00:00Z gate 4: rulings read", False),
        ("- 2026-12-29T00:00:00Z Gate 4: the rulings read right", False),
        ("- 2026-12-29T00:00:00Z gate 4 (console): every cause is ruled", False),
    ],
)
def test_only_a_human_gate_4_line_passes_gate_4(tmp_path, line, passes):
    """Gate 4 passes only on a line that starts `human gate 4`. Gates 0 to 3 keep their
    forms: `gate 3: ...` still passes gate 3 beside it."""
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.decisions.write_text(
        f"{line}\n- 2026-12-29T00:00:01Z Gate 5: no such gate\n"
        "- 2026-12-29T00:00:02Z gate 3: verdicts read\n"
    )
    assert pipeline.approved_gates(run) == ({3, 4} if passes else {3})


def test_gate_4_step_only_on_an_artifact_run(tmp_path):
    """P24: a run with an artifact scenario has gate 4, after smoke and the steps that
    fix and remove the tasks ruled task defects. A tool run has none of them."""
    tool = pipeline.steps(build_toy_run(tmp_path / "tool"))
    assert [s.id for s in tool if s.phase == "Suite"] == _TOOL_SUITE
    steps = pipeline.steps(build_toy_artifact_run(tmp_path / "artifact"), _artifact_ledger())
    ids = [s.id for s in steps]
    assert ids[ids.index("smoke") :] == ["smoke", "fix-task-defects", "task-defects", "gate-4"]
    defects, gate = pipeline.find(steps, "task-defects"), pipeline.find(steps, "gate-4")
    assert (defects.kind, defects.title, defects.phase) == (
        pipeline.FOLLOWUP,
        "Remove the tasks ruled task defects",
        "Suite",
    )
    assert defects.recipe == [{"op": "remove-task-defects", "round": 1}]
    assert (gate.kind, gate.gate, gate.phase) == (pipeline.GATE, 4, "Suite")
    assert gate.recipe == [{"op": "approve-gate"}]


def test_gate_4_is_ready_only_with_a_trials_report(tmp_path):
    """C14: smoke is done only once 07-trials.json exists, and gate 4 comes after it,
    so gate 4 is ready only with a trials report. With nothing ruled a task defect,
    the step that removes them has nothing to do."""
    run = build_toy_trials_run(tmp_path / "runs")
    assert run.replay_report.is_file() and not run.trials_report.exists()
    assert _step(run, "smoke").status == READY
    assert _step(run, "task-defects").status == DONE
    assert _step(run, "gate-4").status == WAITING
    _smoke_with_runs(run, tmp_path / "harness")
    steps = pipeline.steps(run, _artifact_ledger())
    assert pipeline.next_step(steps) is pipeline.find(steps, "gate-4")
    assert pipeline.find(steps, "gate-4").status == READY


def test_gate_4_is_never_inferred(tmp_path):
    """C14: only an approval line passes gate 4; no later stage stands in for one, and
    a hand-written refusal does not pass it. P28: once passed, it stays passed when
    a later ruling gives gate 4 a finding again."""
    run = _trials(tmp_path)
    _rule(run, "incomplete", "agent_error")
    _rule(run, _SOUTH, "agent_error")
    assert refs.gate_4_findings(run) == []
    assert (_step(run, "gate-4").status, _step(run, "gate-4").reason) == (READY, "")
    with run.decisions.open("a", encoding="utf-8") as fh:
        fh.write("- 2026-12-29T00:00:00Z Gate 4: changes requested, rule south again\n")
    assert _step(run, "gate-4").status == READY
    with run.decisions.open("a", encoding="utf-8") as fh:
        fh.write("- 2026-12-29T00:00:01Z human gate 4 (console): the agent missed both\n")
    assert (_step(run, "gate-4").status, _step(run, "gate-4").reason) == (DONE, "")
    _rule(run, "incomplete", "pack_defect")
    assert refs.gate_4_findings(run)
    assert _step(run, "gate-4").status == DONE


def test_task_defects_step_is_ready_when_a_ruled_task_is_active(tmp_path):
    """P27: a task_defect in force on an assertion cause of an active task, ruled with
    --remove, makes the step ready, with that task as its member, and gate 4 waits for
    it. Once score has ruled the task rejected the step is still ready while
    06-dataset/ has its case or 07-trials.json lists its task: emit and smoke must run
    again. It is done once neither does. A 07-rulings.json that is not a rulings
    document is not read as nothing to remove, nor as nothing to fix: it holds the
    fix step, which comes first, and this one."""
    run = _trials(tmp_path)
    _rule(run, "incomplete", "agent_error")
    _rule(run, _SOUTH, "task_defect", "--remove")
    steps = pipeline.steps(run, _artifact_ledger())
    assert pipeline.find(steps, "fix-task-defects").status == DONE
    defects = pipeline.find(steps, "task-defects")
    assert (defects.status, defects.members_todo) == (READY, [_PLAN])
    assert defects.notes == ["1 task(s) ruled a task defect, to rule rejected via score"]
    assert defects.recipe == [{"op": "remove-task-defects", "round": 1}]
    assert pipeline.find(steps, "gate-4").status == WAITING
    listed = read_json(run.scenarios)
    for scenario in listed["scenarios"]:
        if scenario["id"] == _PLAN:
            scenario.update(status="rejected", rejected_reason="task_defect")
    write_json(run.scenarios, listed)
    again = "1 scenario(s) not active still have a case in 06-dataset/ or a task in "
    again += "07-trials.json, to emit and smoke again"
    defects = _step(run, "task-defects")
    assert (defects.status, defects.members_todo, defects.notes) == (READY, [], [again])
    assert _step(run, "gate-4").status == WAITING
    shutil.rmtree(run.dataset_case(_PLAN))
    defects = _step(run, "task-defects")
    assert (defects.status, defects.members_todo, defects.notes) == (READY, [], [again])
    report = read_json(run.trials_report)
    report["tasks"] = [task for task in report["tasks"] if task["scenario_id"] != _PLAN]
    write_json(run.trials_report, report)
    defects = _step(run, "task-defects")
    assert (defects.status, defects.members_todo, defects.notes) == (DONE, [], [])
    run.rulings.write_text("[]\n", encoding="utf-8")
    steps = pipeline.steps(run, _artifact_ledger())
    for step_id, status in (("fix-task-defects", READY), ("task-defects", WAITING)):
        step = pipeline.find(steps, step_id)
        assert (step.status, step.done_on_disk, step.members_todo) == (status, False, [])
        assert step.reason == pipeline.RULINGS_UNREAD


# -- the fix step ------------------------------------------------------------------

_FIX_NOTE = "1 task(s) ruled a task defect, to fix once"
_UNFINISHED_NOTE = "1 passed fix(es) whose task is not scored again yet"


def _cli_ok(*argv: object) -> None:
    code = rubrica_cli.main([str(arg) for arg in argv])
    assert code == 0, f"fixture-cannot-reach: rubrica {argv[0]} must exit 0"


def _ruled_for_a_fix(tmp_path) -> RunPaths:
    """The toy trials run with `incomplete` ruled an agent error and r-south a task
    defect, with no --remove: a first task_defect, which asks for the task's one fix."""
    run = _trials(tmp_path)
    _rule(run, "incomplete", "agent_error")
    _rule(run, _SOUTH, "task_defect")
    return run


def _without_south(run) -> None:
    """Remove r-south from scn-plan's task.json, as the fix dispatch's model would."""
    task = read_json(run.artifact_task(_PLAN))
    task["required"] = [a for a in task["required"] if a["id"] != "r-south"]
    write_json(run.artifact_task(_PLAN), task)


def _pass_the_fix(run) -> None:
    """Open scn-plan's fix, remove r-south as the fix dispatch would, and pass the check."""
    _cli_ok("fix-start", "--run", run.root, "--scenario", _PLAN)
    _without_south(run)
    _cli_ok("fix-check", "--run", run.root, "--scenario", _PLAN)


def _finish_the_fix(run) -> None:
    """After _pass_the_fix: judge the fixed task, then calibrate, emit and smoke again."""
    answers = [a for a in toy_artifact_answers(_PLAN) if a["assertion_id"] != "r-south"]
    write_json(run.verdict(_PLAN), toy_artifact_verdict(_PLAN, artifact_answers=answers))
    for command in (("calibrate",), ("emit", "--format", "aeh"), ("smoke",)):
        _cli_ok(command[0], "--run", run.root, *command[1:])


def test_the_fix_step_comes_before_the_removal_step(tmp_path):
    """The fix step comes after smoke and before the step that removes the tasks ruled
    task defects: a first task_defect asks for one fix, and only a task whose fix failed,
    or whose ruling asks for no fix, is removed. It is a follow-up with no stage, and its
    op lists no ids: the tasks are read when it runs."""
    steps = pipeline.steps(build_toy_artifact_run(tmp_path), _artifact_ledger())
    ids = [s.id for s in steps]
    assert ids.index("fix-task-defects") == ids.index("smoke") + 1
    assert ids.index("task-defects") == ids.index("fix-task-defects") + 1
    fixing = pipeline.find(steps, "fix-task-defects")
    assert (fixing.kind, fixing.title, fixing.phase, fixing.stage) == (
        pipeline.FOLLOWUP,
        "Fix the tasks ruled task defects",
        "Suite",
        None,
    )
    assert fixing.recipe == [{"op": "fix-task-defects", "round": 1}]
    assert (fixing.done_on_disk, fixing.members_todo, fixing.notes) == (True, [], [])


def test_the_fix_step_is_ready_when_a_task_defect_asks_for_a_fix(tmp_path):
    """A first task_defect asks for the task's one fix: the fix step is ready with the
    task as its member, the removal step has nothing to remove, and gate 4 waits. Once
    fix-start has opened the fix, the task is still its member: its fix is to check."""
    run = _ruled_for_a_fix(tmp_path)
    steps = pipeline.steps(run, _artifact_ledger())
    fixing = pipeline.find(steps, "fix-task-defects")
    assert (fixing.status, fixing.members_todo, fixing.notes, fixing.reason) == (
        READY,
        [_PLAN],
        [_FIX_NOTE],
        "",
    )
    defects = pipeline.find(steps, "task-defects")
    assert (defects.done_on_disk, defects.members_todo) == (True, [])
    assert pipeline.find(steps, "gate-4").status == WAITING
    _cli_ok("fix-start", "--run", run.root, "--scenario", _PLAN)
    fixing = _step(run, "fix-task-defects")
    assert (fixing.status, fixing.members_todo, fixing.notes) == (READY, [_PLAN], [_FIX_NOTE])


def test_a_fix_under_way_is_left_to_the_fix_step(tmp_path):
    """While a task's fix is open or not finished, the fix step owns its challenge and its
    calibration. An open fix whose instance changed leaves calibrate done, though its
    calibration verdict is out of date. A passed fix, whose verdict fix-check removed,
    leaves challenge done. So the fix step is the next step, and its Run finishes the fix."""
    run = _ruled_for_a_fix(tmp_path)
    _cli_ok("fix-start", "--run", run.root, "--scenario", _PLAN)
    _without_south(run)
    steps = pipeline.steps(run, _artifact_ledger())
    statuses = [pipeline.find(steps, s).status for s in ("challenge", "calibrate")]
    assert statuses == [DONE, DONE]
    assert pipeline.next_step(steps) is pipeline.find(steps, "fix-task-defects")
    _cli_ok("fix-check", "--run", run.root, "--scenario", _PLAN)
    assert not run.verdict(_PLAN).exists()
    steps = pipeline.steps(run, _artifact_ledger())
    statuses = [pipeline.find(steps, s).status for s in ("challenge", "followup", "calibrate")]
    assert statuses == [DONE, DONE, DONE]
    fixing = pipeline.find(steps, "fix-task-defects")
    assert (fixing.status, fixing.members_todo, fixing.notes) == (READY, [], [_UNFINISHED_NOTE])


def test_the_fix_step_is_done_only_after_smoke_ran_again(tmp_path):
    """After a passed fix the step is not done until the task is scored again: not before
    challenge has judged it, nor before calibrate and emit have run, nor after emit and
    before smoke, when check-refs names the report as a whole and not the task. Once
    smoke has run, it is done and gate 4 is ready."""
    run = _ruled_for_a_fix(tmp_path)
    rid = ("--run", run.root)
    _cli_ok("fix-start", *rid, "--scenario", _PLAN)
    _without_south(run)
    _cli_ok("fix-check", *rid, "--scenario", _PLAN)

    def unfinished() -> None:
        assert pipeline.fixes_unfinished(run) == [_PLAN]
        fixing = _step(run, "fix-task-defects")
        assert (fixing.status, fixing.members_todo) == (READY, [])

    unfinished()
    answers = [a for a in toy_artifact_answers(_PLAN) if a["assertion_id"] != "r-south"]
    write_json(run.verdict(_PLAN), toy_artifact_verdict(_PLAN, artifact_answers=answers))
    unfinished()
    _cli_ok("calibrate", *rid)
    unfinished()
    _cli_ok("emit", *rid, "--format", "aeh")
    unfinished()
    _cli_ok("smoke", *rid)
    assert pipeline.fixes_unfinished(run) == []
    assert _step(run, "fix-task-defects").status == DONE
    assert _step(run, "gate-4").status == READY


def test_a_removal_in_progress_keeps_its_own_resume_beside_a_finished_fix(tmp_path):
    """scn-plan's fix is finished. Then scn-quiet is removed, and the job stops after the
    seals and emit, before smoke: 07-trials.json scored an older 06-dataset, which
    check-refs names on the report as a whole. That finding is the removal step's, whose
    smoke scores the fixed task too, so the fix step stays done. The removal step is ready
    and is the next step, and once smoke has run both are done."""
    run = _ruled_for_a_fix(tmp_path)
    _pass_the_fix(run)
    _finish_the_fix(run)
    assert _step(run, "fix-task-defects").status == DONE
    listed = read_json(run.scenarios)
    for scenario in listed["scenarios"]:
        if scenario["id"] == _QUIET:
            scenario.update(status="rejected", rejected_reason="task_defect")
    write_json(run.scenarios, listed)
    _cli_ok("emit", "--run", run.root, "--format", "aeh")
    assert pipeline.removed_but_still_emitted(run) == [_QUIET]
    found = [(f.artifact, f.pointer) for f in refs.check_trials(run)]
    assert (run.trials_report, "/dataset_index_sha256") in found, found
    assert pipeline.fixes_unfinished(run) == []
    steps = pipeline.steps(run, _artifact_ledger())
    fixing, defects = (pipeline.find(steps, s) for s in ("fix-task-defects", "task-defects"))
    assert (fixing.status, fixing.notes) == (DONE, [])
    assert (defects.status, defects.members_todo) == (READY, [])
    assert pipeline.next_step(steps) is defects
    _cli_ok("smoke", "--run", run.root)
    steps = pipeline.steps(run, _artifact_ledger())
    assert [pipeline.find(steps, s).status for s in ("fix-task-defects", "task-defects")] == [
        DONE,
        DONE,
    ]


def test_the_fix_step_counts_the_dispatches_its_run_sends(tmp_path):
    """The Run dialog shows how many model dispatches a Run sends. For the fix step that
    is two (instantiate, then challenge) for a task with no fix yet and for an open fix
    whose instance is still the copy, one (challenge) for an open fix whose instance
    changed, one for a passed fix whose task has no verdict, and none once it has. Other
    steps leave the count to their recipe. app.js reads the step's count."""
    run = _ruled_for_a_fix(tmp_path)
    assert _step(run, "fix-task-defects").dispatches == 2
    _cli_ok("fix-start", "--run", run.root, "--scenario", _PLAN)
    assert _step(run, "fix-task-defects").dispatches == 2
    _without_south(run)
    assert _step(run, "fix-task-defects").dispatches == 1
    _cli_ok("fix-check", "--run", run.root, "--scenario", _PLAN)
    fixing = _step(run, "fix-task-defects")
    assert (fixing.members_todo, fixing.dispatches) == ([], 1)
    assert fixing.as_dict()["dispatches"] == 1
    answers = [a for a in toy_artifact_answers(_PLAN) if a["assertion_id"] != "r-south"]
    write_json(run.verdict(_PLAN), toy_artifact_verdict(_PLAN, artifact_answers=answers))
    assert _step(run, "fix-task-defects").dispatches == 0
    assert _step(run, "task-defects").dispatches is None
    app = (Path(pipeline.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    assert ': op.op === "fix-task-defects" ? (step.dispatches || 0)' in app


def test_a_passed_fix_is_still_read_when_the_rulings_cannot_be_read(tmp_path):
    """Whether a passed fix is finished reads no ruling. A 07-rulings.json that is not a
    rulings document holds the fix step with its reason, and the step still has the
    passed fix's work: its note, and challenge still leaves the task to it."""
    run = _ruled_for_a_fix(tmp_path)
    _pass_the_fix(run)
    run.rulings.write_text("[]\n", encoding="utf-8")
    steps = pipeline.steps(run, _artifact_ledger())
    fixing = pipeline.find(steps, "fix-task-defects")
    assert (fixing.done_on_disk, fixing.members_todo) == (False, [])
    assert (fixing.reason, fixing.notes) == (pipeline.RULINGS_UNREAD, [_UNFINISHED_NOTE])
    assert pipeline.find(steps, "challenge").status == DONE


# -- after a passed fix: no second change -------------------------------------------


def _judge_the_fix(run, verdict: str) -> None:
    """After _pass_the_fix: rb-challenge's `verdict` on the fixed task, then calibrate."""
    answers = [a for a in toy_artifact_answers(_PLAN) if a["assertion_id"] != "r-south"]
    graded = toy_artifact_verdict(_PLAN, artifact_answers=answers, verdict=verdict)
    write_json(run.verdict(_PLAN), graded)
    _cli_ok("calibrate", "--run", run.root)


def _followup_lists(run, reseeded: set[str]) -> tuple[list[str], list[str]]:
    """-> B9's follow-up's (reseed, reject), with `reseeded` as the spent re-dispatches."""
    op = pipeline.find(pipeline.steps(run, _artifact_ledger(reseeded=reseeded)), "followup")
    return op.recipe[0]["reseed"], op.recipe[0]["reject"]


def test_a_fixed_task_with_a_reseed_verdict_is_rejected_not_reseeded(tmp_path):
    """A fixed task gets no second change. When rb-challenge judges the fixed task
    re-seed, B9's follow-up lists it under reject, not re-seed, whether its one
    re-dispatch is spent or not: the fix step never spends it. The fix step has
    nothing left to do, and the follow-up is the next step."""
    run = _ruled_for_a_fix(tmp_path)
    _pass_the_fix(run)
    _judge_the_fix(run, "re-seed")
    assert pipeline.fixes_to_reject(run) == {_PLAN: "re-seed"}
    for reseeded in (set(), {_PLAN}):
        assert _followup_lists(run, reseeded) == ([], [_PLAN])
    steps = pipeline.steps(run, _artifact_ledger())
    follow = pipeline.find(steps, "followup")
    assert follow.notes == ["1 scenario(s) to rule rejected via score"]
    assert pipeline.find(steps, "fix-task-defects").status == DONE
    assert pipeline.next_step(steps) is follow


def test_an_unfixed_task_still_gets_its_reseed(tmp_path):
    """Only a fixed task loses its re-seed. Beside scn-plan's fixed task, judged re-seed,
    scn-quiet has no fix and is judged re-seed too: it gets its one re-seed while that is
    unspent, and is rejected once it is spent, as before."""
    run = _ruled_for_a_fix(tmp_path)
    _pass_the_fix(run)
    _judge_the_fix(run, "re-seed")
    _set_verdict(run, _QUIET, "re-seed")
    assert _followup_lists(run, set()) == ([_QUIET], [_PLAN])
    assert _followup_lists(run, {_QUIET}) == ([], [_PLAN, _QUIET])


def test_a_fixed_task_that_fails_calibration_is_rejected_not_repaired(tmp_path):
    """A fixed task that challenge accepts and that fails calibration gets no calibration
    repair: B9a's follow-up lists it under reject, not recalibrate, whether its one
    re-dispatch is spent or not. check-refs gives calibration's lines on the file it
    blamed beside the line that says to reject the task, and neither makes it a repair."""
    run = _ruled_for_a_fix(tmp_path)
    rid = ("--run", run.root)
    _cli_ok("fix-start", *rid, "--scenario", _PLAN)
    task = read_json(run.artifact_task(_PLAN))
    next(a for a in task["required"] if a["id"] == "r-south")["weight"] = 0.5
    write_json(run.artifact_task(_PLAN), task)
    reference_b_below_1(run)
    _cli_ok("fix-check", *rid, "--scenario", _PLAN)
    write_json(run.verdict(_PLAN), toy_artifact_verdict(_PLAN))
    assert calibrate_run(run), "fixture-cannot-reach: the fixed task must fail calibrate"
    assert pipeline.fixes_to_reject(run) == {_PLAN: "failed_calibration"}
    for reseeded in (set(), {_PLAN}):
        follow = _calibration_followup(run, _artifact_ledger(reseeded=reseeded))
        assert (follow["recalibrate"], follow["reject"]) == ([], [_PLAN])
    steps = pipeline.steps(run, _artifact_ledger())
    follow = pipeline.find(steps, "calibrate-followup")
    assert follow.notes == [
        "1 failed instance(s), re-dispatched or fixed once already, to rule rejected via score"
    ]
    assert pipeline.next_step(steps) is follow
    found = refs.check_all(run)
    blamed = [f.message for f in found if f.artifact == run.reference_b(_PLAN)]
    assert blamed and all(m.startswith("calibration failed on this file") for m in blamed)
    fixed = [f.message for f in found if f.artifact == run.fix(_PLAN)]
    assert [m.split(";")[0] for m in fixed] == [
        f"the fix of {_PLAN} passed, but its calibration does not pass"
    ]
    assert "reject it" in fixed[0]


_UNREADABLE = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")


@_UNREADABLE
def test_the_fix_step_is_held_when_whether_a_fix_is_finished_cannot_be_read(tmp_path):
    """With a passed fix, a 07-trials.json that cannot be read leaves whether its task is
    scored again not known. The fix step is held, not done, and its reason names the two
    files and says to run rubrica check-refs, which names the one."""
    run = _ruled_for_a_fix(tmp_path)
    _pass_the_fix(run)
    run.trials_report.chmod(0)
    try:
        fixing = _step(run, "fix-task-defects")
    finally:
        run.trials_report.chmod(0o644)
    assert (fixing.done_on_disk, fixing.members_todo) == (False, [])
    assert fixing.reason == pipeline.UNFINISHED_UNREAD
    for named in ("06-dataset/", "07-trials.json", "rubrica check-refs"):
        assert named in pipeline.UNFINISHED_UNREAD


@pytest.mark.parametrize(
    "broken",
    [
        "not a record",
        pytest.param("record", marks=_UNREADABLE),
        pytest.param("folder", marks=_UNREADABLE),
    ],
)
def test_the_fix_step_is_held_when_a_fix_record_cannot_be_read(tmp_path, broken):
    """A fix.json that is not a fix record, one that cannot be read, and a 07-fixes/ that
    cannot be listed: whether a task has had its one fix is not known. Both the fix step
    and the removal step are held, not done and with no member, and each reason names
    07-fixes/, not 07-rulings.json. check-refs names the file."""
    run = _ruled_for_a_fix(tmp_path)
    _cli_ok("fix-start", "--run", run.root, "--scenario", _PLAN)
    path = {"record": run.fix(_PLAN), "folder": run.fixes_dir}.get(broken)
    if path is None:
        run.fix(_PLAN).write_text("{}\n", encoding="utf-8")
    else:
        path.chmod(0)
    try:
        steps = pipeline.steps(run, _artifact_ledger())
    finally:
        if path is not None:
            path.chmod(0o755 if path.is_dir() else 0o644)
    for step_id in ("fix-task-defects", "task-defects"):
        step = pipeline.find(steps, step_id)
        assert (step.done_on_disk, step.members_todo) == (False, []), step_id
        assert step.reason == pipeline.FIXES_UNREAD, step_id
    assert pipeline.find(steps, "gate-4").status == WAITING
    assert "07-fixes/" in pipeline.FIXES_UNREAD
    assert "rubrica check-refs" in pipeline.FIXES_UNREAD


def _break_the_fix_record(run) -> list[pipeline.Step]:
    """Make scn-plan's fix.json not a fix record, and -> the steps with it so."""
    run.fix(_PLAN).write_text("{}\n", encoding="utf-8")
    return pipeline.steps(run, _artifact_ledger())


def _assert_held(step: pipeline.Step, **lists: list[str]) -> None:
    """`step` waits with FIXES_UNREAD as its reason, is not done, and lists no task."""
    assert (step.status, step.reason) == (WAITING, pipeline.FIXES_UNREAD), step.id
    assert (step.done_on_disk, step.members_todo, step.notes) == (False, [], []), step.id
    assert step.recipe[0] == {"op": step.id, **lists, "round": step.recipe[0]["round"]}
    assert step.as_dict()["held"] is True


def test_the_followup_is_held_when_a_fix_record_cannot_be_read(tmp_path):
    """Whether scn-plan was fixed is not known while its fix.json is not a fix record, so
    B9's follow-up cannot tell whether its re-seed verdict is on a fixed task: re-seeding
    it would give the fixed task a second change. The follow-up waits with FIXES_UNREAD,
    lists nothing, and holds no later step: the fix step is next, with the same reason.
    With no 07-fixes/ the follow-up is as it was (test_the_challenge_verdict_decides_first
    and test_calibrate_step_follows_challenge_on_an_artifact_run)."""
    run = _ruled_for_a_fix(tmp_path)
    _pass_the_fix(run)
    _judge_the_fix(run, "re-seed")
    assert _followup_lists(run, set()) == ([], [_PLAN]), "fixture-cannot-reach: a reject"
    steps = _break_the_fix_record(run)
    _assert_held(pipeline.find(steps, "followup"), reseed=[], reject=[])
    assert pipeline.next_step(steps) is pipeline.find(steps, "fix-task-defects")
    assert pipeline.next_step(steps).reason == pipeline.FIXES_UNREAD
    # The page says it is held, not that an earlier step is not done.
    app = (Path(pipeline.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    assert 'step.held ? "Held until its reason is cleared."' in app


def test_the_calibration_followup_is_held_when_a_fix_record_cannot_be_read(tmp_path):
    """The same for B9a's follow-up: scn-plan's fixed task fails calibration, and while its
    fix.json is not a fix record a calibration repair cannot be told from a second change.
    The follow-up waits with FIXES_UNREAD and lists nothing; calibrate itself is done.
    With no 07-fixes/ the follow-up is as it was
    (test_a_failing_instance_is_recalibrated_once_then_rejected)."""
    run = _ruled_for_a_fix(tmp_path)
    rid = ("--run", run.root)
    _cli_ok("fix-start", *rid, "--scenario", _PLAN)
    task = read_json(run.artifact_task(_PLAN))
    next(a for a in task["required"] if a["id"] == "r-south")["weight"] = 0.5
    write_json(run.artifact_task(_PLAN), task)
    reference_b_below_1(run)
    _cli_ok("fix-check", *rid, "--scenario", _PLAN)
    write_json(run.verdict(_PLAN), toy_artifact_verdict(_PLAN))
    assert calibrate_run(run), "fixture-cannot-reach: the fixed task must fail calibrate"
    follow = _calibration_followup(run, _artifact_ledger())
    assert (follow["recalibrate"], follow["reject"]) == ([], [_PLAN])
    steps = _break_the_fix_record(run)
    _assert_held(pipeline.find(steps, "calibrate-followup"), recalibrate=[], reject=[])
    assert pipeline.find(steps, "calibrate").status == DONE
    assert pipeline.next_step(steps) is pipeline.find(steps, "fix-task-defects")


def test_app_js_shows_waive_and_limit_only_for_gates_1_to_3():
    """C14: gate 4 has no waive and no limit panel: its findings are rulings to make,
    not checks to waive. Its panel has the rule form, which posts to the rule route."""
    app = (Path(pipeline.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    assert app.count("  if (g >= 1 && g <= 3) {\n") == 1
    assert "if (g >= 1) {" not in app
    assert app.count("  if (g === 4) out.push(ruleForm(busy));\n") == 1
    assert 'h("summary", {}, "Rule a cause (rubrica rule)")' in app
    assert 'postAction("rule", { scenario: ' in app
