"""calibrate_stage.calibrate_run: the calibrate stage over every artifact instance of a run.

Each test builds the toy artifact run (tests/toy_artifact.py) up to challenge,
so each of its two active artifact scenarios has its instance, and runs the
stage over it. One test runs it over tests/toy.py's tool run, which has no
artifact scenario.

The split under test is the exit-code contract's. A task that fails the gate,
and an instance file that rb-instantiate could repair, is a finding that names
the instance file. A world model or a scenario list that cannot be read, and a
run's pack that is not usable, raise UsageError: no re-dispatch fixes them.
"""

from __future__ import annotations

import dataclasses
import hashlib
import shutil

import pytest

import rubrica.calibrate_stage
from rubrica import refs
from rubrica.artifacts import read_json, write_json
from rubrica.calibrate import TASK_FILES
from rubrica.calibrate_stage import calibrate_run
from rubrica.errors import UsageError
from rubrica.pack import OPTIONAL_FILES, PACK_FILES
from rubrica.refs import check_instances
from rubrica.validate import validate_artifact, validate_stage
from tests.artifact_graphs import TOY_CONTEXT
from tests.toy import build_toy_run
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run, reference_b_below_1

PLAN, QUIET = ARTIFACT_SIDS


def _run(tmp_path):
    return build_toy_artifact_run(tmp_path / "runs", upto="challenge")


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tree(root):
    """-> every path under `root`, relative to it, sorted."""
    return sorted(p.relative_to(root) for p in root.rglob("*"))


def _set_status(run, sid, status, **fields):
    doc = read_json(run.scenarios)
    [scenario] = [s for s in doc["scenarios"] if s["id"] == sid]
    scenario.update(status=status, **fields)
    write_json(run.scenarios, doc)


# --- the verdicts ----------------------------------------------------------------


def test_it_writes_one_verdict_per_active_artifact_instance(tmp_path):
    run = _run(tmp_path)
    assert calibrate_run(run) == []
    assert sorted(p.name for p in run.calibration_dir.iterdir()) == sorted(
        f"{sid}.json" for sid in ARTIFACT_SIDS
    )
    pack_files = read_json(run.manifest)["pack"]["files"]
    for sid in ARTIFACT_SIDS:
        path = run.calibration(sid)
        assert validate_artifact(path, "calibration") == []
        verdict = read_json(path)
        assert verdict["scenario_id"] == sid
        assert verdict["task_id"] == sid
        assert verdict["ok"] is True
        assert verdict["findings"] == []
        want = [f"04-instances/{sid}/{name}" for name in TASK_FILES]
        # Each pack file the manifest records but a context file: no pack
        # function reads one, so no score depends on it.
        want += [f"00-pack/{name}" for name in pack_files if name in PACK_FILES + OPTIONAL_FILES]
        assert sorted(verdict["inputs"]) == sorted(want)
        for key, digest in verdict["inputs"].items():
            assert digest == _sha256(run.root / key), key


def test_calibration_inputs_name_no_context_file(tmp_path):
    """A verdict records no context file, so a change to one leaves it current."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    assert TOY_CONTEXT in read_json(run.manifest)["pack"]["files"], "the baseline"
    verdict = read_json(run.calibration(ARTIFACT_SIDS[0]))
    assert not [k for k in verdict["inputs"] if k.startswith("00-pack/context/")]


def test_the_pack_inputs_are_the_files_the_manifest_records(tmp_path):
    """The toy pack has all five files, so each of them is an input. Its context
    file is not: no pack function reads it."""
    run = _run(tmp_path)
    calibrate_run(run)
    inputs = read_json(run.calibration(PLAN))["inputs"]
    pack = sorted(key for key in inputs if key.startswith("00-pack/"))
    assert pack == [
        "00-pack/parse_output.py",
        "00-pack/render_echo.py",
        "00-pack/render_input.py",
        "00-pack/render_output.py",
        "00-pack/target.json",
    ]
    recorded = read_json(run.manifest)["pack"]["files"]
    assert TOY_CONTEXT in recorded
    assert {key: inputs[key] for key in pack} == {
        f"00-pack/{name}": digest for name, digest in recorded.items() if name != TOY_CONTEXT
    }


def test_a_second_run_writes_the_same_bytes(tmp_path):
    """The stage is code: the same instances and the same pack give the same verdicts."""
    run = _run(tmp_path)
    calibrate_run(run)
    first = {sid: run.calibration(sid).read_bytes() for sid in ARTIFACT_SIDS}
    calibrate_run(run)
    assert {sid: run.calibration(sid).read_bytes() for sid in ARTIFACT_SIDS} == first


def test_a_failing_instance_gets_a_verdict_and_findings(tmp_path):
    run = _run(tmp_path)
    reference_b_below_1(run)
    found = calibrate_run(run)
    verdict = read_json(run.calibration(PLAN))
    assert validate_artifact(run.calibration(PLAN), "calibration") == []
    assert verdict["ok"] is False
    assert verdict["findings"]
    assert {f["file"] for f in verdict["findings"]} == {"reference_b.json"}
    assert any("below 1.0" in f["message"] for f in verdict["findings"])
    assert [(f.artifact, f.layer, f.pointer, f.message) for f in found] == [
        (run.reference_b(PLAN), "calibrate", "", f["message"]) for f in verdict["findings"]
    ]
    assert found[0].artifact.relative_to(run.root).as_posix() == (
        f"04-instances/{PLAN}/reference_b.json"
    )
    # The other instance is not touched by the failure.
    assert read_json(run.calibration(QUIET))["ok"] is True


def test_an_unreadable_instance_file_is_a_finding_and_others_still_run(tmp_path):
    run = _run(tmp_path)
    run.artifact_task(PLAN).unlink()
    found = calibrate_run(run)
    assert [(f.artifact, f.layer) for f in found] == [(run.artifact_task(PLAN), "calibrate")]
    assert found[0].message == f"missing artifact: {run.artifact_task(PLAN)}"
    assert not run.calibration(PLAN).exists()
    assert read_json(run.calibration(QUIET))["ok"] is True


def test_a_seed_that_fails_its_schema_is_a_finding_and_gets_no_verdict(tmp_path):
    """The reader --task-dir mode uses, so a seed schema finding keeps its layer and pointer."""
    run = _run(tmp_path)
    seed = read_json(run.seed(PLAN))
    seed["collections"]["run"] = "Toy run"
    write_json(run.seed(PLAN), seed)
    found = calibrate_run(run)
    assert [(f.artifact, f.layer, f.pointer) for f in found] == [
        (run.seed(PLAN), "schema", "/collections/run")
    ]
    assert not run.calibration(PLAN).exists()
    assert run.calibration(QUIET).exists()


@pytest.mark.parametrize("gone", [[PLAN], [PLAN, QUIET]], ids=["one", "every"])
def test_an_active_artifact_scenario_with_no_instance_is_not_calibrated(tmp_path, gone):
    """calibrate reads the instances refs.active_artifact_instances names: the ones
    `validate --stage calibrate` and check-refs ask a verdict for. A scenario
    instantiate wrote no folder for owes none, and check-refs reports the missing
    instance itself (check_instances). Measured before: four `missing artifact`
    findings, one per instance file, and exit 1."""
    run = _run(tmp_path)
    for sid in gone:
        shutil.rmtree(run.instance_dir(sid))
    world, listed = read_json(run.world_model), read_json(run.scenarios)
    owed = [sid for sid, _ in refs.active_artifact_instances(run, world, listed)]
    assert owed == [sid for sid in ARTIFACT_SIDS if sid not in gone]
    assert calibrate_run(run) == []
    if owed:
        assert sorted(p.stem for p in run.calibration_dir.iterdir()) == sorted(owed)
    else:
        assert not run.calibration_dir.exists()
    assert validate_stage(run, "calibrate") == []
    assert any(
        f.artifact == run.instances_dir and PLAN in f.message for f in check_instances(run)
    ), "fixture-cannot-reach: check-refs must name the missing instance"


def test_a_rejected_scenario_is_not_calibrated(tmp_path):
    run = _run(tmp_path)
    _set_status(run, QUIET, "rejected", rejected_reason="ambiguous")
    assert calibrate_run(run) == []
    assert not run.calibration(QUIET).exists()
    assert read_json(run.calibration(PLAN))["ok"] is True


def test_an_older_verdict_of_a_rejected_scenario_stays_as_it_was(tmp_path):
    """The stage never removes a verdict: a rejection for failed_calibration cites one."""
    run = _run(tmp_path)
    reference_b_below_1(run)
    calibrate_run(run)
    before = run.calibration(PLAN).read_bytes()
    _set_status(run, PLAN, "rejected", rejected_reason="failed_calibration")
    assert calibrate_run(run) == []
    assert run.calibration(PLAN).read_bytes() == before


def test_the_outcome_class_comes_from_the_cells(tmp_path):
    """scn-quiet names the exempt cell, so its gate skips echo; scn-plan's runs it."""
    run = _run(tmp_path)
    calibrate_run(run)
    quiet = read_json(run.calibration(QUIET))
    assert quiet["outcome_class"] == "exempt"
    echo = next(p for p in quiet["probes"] if p["name"] == "echo")
    assert echo["built"] is False
    assert "exempt" in echo["reason"]
    plan = read_json(run.calibration(PLAN))
    assert plan["outcome_class"] == "success"
    assert next(p for p in plan["probes"] if p["name"] == "echo")["built"] is True


def test_a_run_with_no_artifact_scenario_writes_nothing(tmp_path):
    run = build_toy_run(tmp_path / "runs", upto="challenge")
    before = _tree(run.root)
    assert calibrate_run(run) == []
    assert not run.calibration_dir.exists()
    assert _tree(run.root) == before


# --- what raises: exit 2 ---------------------------------------------------------


def test_an_unusable_pack_is_exit_2(tmp_path):
    run = _run(tmp_path)
    target = read_json(run.pack_target)
    target["note"] = "edited after intake"
    write_json(run.pack_target, target)
    before = _tree(run.root)
    with pytest.raises(UsageError) as raised:
        calibrate_run(run)
    assert str(raised.value) == (
        f"{run.pack_dir}: the run's target pack is not usable, so calibrate cannot score the "
        "tasks of artifact-bound capability cap-plan, and writes nothing; "
        f"`rubrica check-refs --run {run.root}` names why, against the manifest or 00-pack/"
    )
    assert not run.calibration_dir.exists()
    assert _tree(run.root) == before


@pytest.mark.parametrize("upto", ["intake", "reconcile-seal"])
def test_a_missing_world_model_or_scenario_list_is_exit_2(tmp_path, upto):
    """intake has no world model; reconcile-seal has one and no scenario list."""
    run = build_toy_artifact_run(tmp_path / "runs", upto=upto)
    missing = run.world_model if upto == "intake" else run.scenarios
    with pytest.raises(UsageError, match="missing artifact") as raised:
        calibrate_run(run)
    assert str(missing) in str(raised.value)
    assert not run.calibration_dir.exists()


@pytest.mark.parametrize(
    ("which", "text"),
    [
        ("world_model", "{not json"),
        ("world_model", "[]"),
        ("world_model", '{"capabilities": 3}'),
        ("world_model", '{"capabilities": [7]}'),
        ("scenarios", "{not json"),
        ("scenarios", "[]"),
        ("scenarios", '{"scenarios": 3}'),
        ("scenarios", '{"scenarios": [{"status": "active"}]}'),
    ],
)
def test_a_world_model_or_scenario_list_of_the_wrong_shape_is_exit_2(tmp_path, which, text):
    """Both are code output, so a malformed one is no stage's defect to repair.

    Without the shape checks, a world model whose capabilities is not a list of
    objects would select no scenario, and the stage would exit 0 having checked
    nothing.
    """
    run = _run(tmp_path)
    path = getattr(run, which)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(UsageError) as raised:
        calibrate_run(run)
    assert str(path) in str(raised.value)
    assert not run.calibration_dir.exists()


def test_an_unsafe_scenario_id_is_exit_2(tmp_path):
    """02-scenarios.json is code output, and an id that is no safe path segment never
    reaches a path join."""
    run = _run(tmp_path)
    doc = read_json(run.scenarios)
    doc["scenarios"][0]["id"] = "../escape"
    write_json(run.scenarios, doc)
    with pytest.raises(UsageError, match="escape") as raised:
        calibrate_run(run)
    assert str(run.scenarios) in str(raised.value)
    assert not run.calibration_dir.exists()


def test_a_later_refusal_writes_no_verdict(tmp_path, monkeypatch):
    """Every verdict is computed before any is written, so a 2 leaves 05-calibration/ alone.

    scn-plan comes first and passes. The gate then raises for scn-quiet, as it
    does for a pack function that returns what no correct pack returns.
    """
    run = _run(tmp_path)
    real = rubrica.calibrate_stage.calibrate
    seen = []

    def gate(pack, task, *args):
        seen.append(task["task_id"])
        if task["task_id"] == QUIET:
            raise UsageError("a pack error")
        return real(pack, task, *args)

    monkeypatch.setattr(rubrica.calibrate_stage, "calibrate", gate)
    with pytest.raises(UsageError, match="a pack error"):
        calibrate_run(run)
    assert seen == [PLAN, QUIET]
    assert not run.calibration_dir.exists()


def test_the_pack_inputs_are_the_bytes_the_pack_was_loaded_from(tmp_path, monkeypatch):
    """The digests come from load_pack's own read, not from a second read of 00-pack/."""
    run = _run(tmp_path)
    real = rubrica.calibrate_stage.load_pack

    def load(root):
        pack = real(root)
        return dataclasses.replace(pack, digests={**pack.digests, "target.json": "0" * 64})

    monkeypatch.setattr(rubrica.calibrate_stage, "load_pack", load)
    calibrate_run(run)
    assert read_json(run.calibration(PLAN))["inputs"]["00-pack/target.json"] == "0" * 64
