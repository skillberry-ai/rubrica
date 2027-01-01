"""refs.check_readable: name the artifact that is broken, not its neighbours.

Every checker in refs treats an unreadable document as an absent one, because
_load swallows ArtifactError. That is right for absence -- a stage that has not
run yet is not a finding -- and wrong for a truncated file: four checkers each
concluded something from the silence, none of them named the file, and the
repair prompt rewrote an artifact that was fine.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from rubrica.paths import RunPaths
from rubrica.refs import check_all, check_readable
from tests.artifact_graphs import copy_toy_pack
from tests.builders import minimal_subjects
from tests.unit.test_refs_states import build_state


def test_a_complete_run_has_nothing_unreadable(tmp_path):
    assert check_readable(build_state(tmp_path, "smoke")) == []


def test_an_empty_run_has_nothing_unreadable(tmp_path):
    """Absence is not unreadability. Reporting it would fire before intake."""
    run = RunPaths(tmp_path)
    run.root.mkdir(parents=True, exist_ok=True)
    assert check_readable(run) == []


def test_a_truncated_scenarios_file_is_named(tmp_path):
    run = build_state(tmp_path, "smoke")
    run.scenarios.write_text('{"schema_version": "0.1", "scen', encoding="utf-8")
    findings = check_readable(run)
    assert [f.artifact for f in findings] == [run.scenarios]
    assert "malformed JSON" in findings[0].message


def test_check_all_names_only_the_broken_file(tmp_path):
    """The defect this check exists to remove.

    Before it, check_all returned four findings against 03-coverage/latest.json
    and 04-instances/ and never mentioned 02-scenarios.json at all.
    """
    run = build_state(tmp_path, "smoke")
    assert check_all(run) == [], "the baseline this state is measured against"
    run.scenarios.write_text("not json at all", encoding="utf-8")

    findings = check_all(run)
    assert [f.artifact for f in findings] == [run.scenarios]


def test_every_artifact_kind_layer_two_reads_is_covered(tmp_path):
    """Guards the target list itself.

    A check that names the broken file is only as good as its enumeration: an
    artifact missing from _readable_targets is one whose truncation still
    misdirects the repair. Breaking each in turn is the only way to prove the
    list is complete.
    """
    run = build_state(tmp_path, "smoke")
    # build_state writes no target pack, so the copy is put in by hand. Only
    # target.json is JSON; the copy's modules are hashed, not parsed.
    copy_toy_pack(run.pack_dir)
    task = run.task_dir("scn-001")
    for path in (
        run.manifest,
        run.pack_target,
        run.claims("aap2-api"),
        # The seven reconcile partials, each proved covered individually. Three of
        # them -- entities, goals, gaps -- have no layer-2 checker reading them at
        # all; they are listed in _readable_targets because they are the seal's
        # inputs, and a truncated one left unnamed is a check-refs that came back
        # clean over a run the seal is about to choke on.
        run.subjects,
        run.contradiction_part(minimal_subjects()["subjects"][0]["id"]),
        run.capabilities_part,
        run.outcomes_part,
        run.entities_part,
        run.goals_part,
        run.gaps_part,
        run.world_model,
        run.scenarios,
        run.coverage_latest,
        run.seed("scn-001"),
        run.expected("scn-001"),
        run.verdict("scn-001"),
        task / "seed.json",
        task / "golden.json",
        task / "tests" / "expected.json",
        run.report,
    ):
        original = path.read_text(encoding="utf-8")
        path.write_text("{", encoding="utf-8")
        assert [f.artifact for f in check_readable(run)] == [path], f"not covered: {path}"
        path.write_text(original, encoding="utf-8")
    assert check_readable(run) == []


def test_the_services_part_and_every_synthesised_document_are_covered(tmp_path):
    """The same enumeration guard for the two artifacts of the 01 band's tail, and
    it needs a different fixture to reach either.

    `build_state` deliberately writes no `01-services.json` -- the seal folds it
    only when it exists, and a state that always wrote it could not show that -- so
    `01-interfaces/` is absent there too, one step further on. Both are the
    fixture-cannot-reach weakness in the test above, and `build_toy_run` goes
    through `reconcile-services` and the real `synthesise-interfaces`, so it can
    reach both.

    Each has a layer-2 reader of its own now: `check_services` resolves the
    grouping's claim ids against `01-claims/`, and `check_interfaces` holds each
    document's `operationId` set to its service's tool names. Both treat an
    unreadable document as absent, so one left out of `_readable_targets` is a
    check-refs that came back clean over a run nothing can stand a simulator up
    from.
    """
    from tests.toy import build_toy_run

    run = build_toy_run(tmp_path / "runs", upto="synthesise-interfaces")
    assert check_readable(run) == [], "the baseline this state is measured against"
    for path in (run.services_part, run.interface("svc-tickets")):
        original = path.read_text(encoding="utf-8")
        path.write_text("{", encoding="utf-8")
        assert [f.artifact for f in check_readable(run)] == [path], f"not covered: {path}"
        path.write_text(original, encoding="utf-8")
    assert check_readable(run) == []


def test_every_per_round_loop_artifact_is_covered(tmp_path):
    """The same enumeration guard for the loop's three per-round documents, and it
    needs a different fixture to reach them at all.

    `build_state` writes `02-scenarios.json` and the coverage documents directly
    rather than through the parts, so a `02-batches/round-N.json` left out of
    `_readable_targets` sails through the test above -- the fixture-cannot-reach
    weakness, exactly as an empty `05-verdicts/` once hid a real deny in
    test_dispatch_harness. `build_toy_run` goes through `propose-batches`, the
    propose part and the score part, so it can reach all three.

    Each one is read by a layer-2 checker of its own -- `check_batches`,
    `check_scenario_parts`, `check_score_parts` -- and `check_scenario_parts` reads
    the *plan* beside the parts as well, so a truncated plan left unnamed here is a
    checker reporting a missing batch for every correct part in the round while
    naming the wrong artifact.
    """
    from tests.toy import TOY_BATCH_ID, build_toy_run

    run = build_toy_run(tmp_path / "runs")
    assert check_readable(run) == [], "the baseline this state is measured against"
    for path in (
        run.batches(1),
        run.scenario_part(1, TOY_BATCH_ID),
        run.score_part(1),
    ):
        original = path.read_text(encoding="utf-8")
        path.write_text("{", encoding="utf-8")
        assert [f.artifact for f in check_readable(run)] == [path], f"not covered: {path}"
        path.write_text(original, encoding="utf-8")
    assert check_readable(run) == []


def test_every_artifact_instance_file_is_covered(tmp_path):
    """The same enumeration guard for an artifact instance's three files beside
    its seed. The golden fixture has no artifact instance, so the toy artifact
    run at `instantiate` is the one that reaches them. check_instances reads each
    one, and treats an unreadable one as absent: a truncated reference_b.json
    left unnamed here would be reported as a missing file instead."""
    from tests.toy_artifact import build_toy_artifact_run

    run = build_toy_artifact_run(tmp_path, upto="instantiate")
    assert check_readable(run) == [], "the baseline this state is measured against"
    for path in (
        run.seed("scn-plan"),
        run.artifact_task("scn-plan"),
        run.reference_a("scn-plan"),
        run.reference_b("scn-plan"),
    ):
        original = path.read_text(encoding="utf-8")
        path.write_text("{", encoding="utf-8")
        assert [f.artifact for f in check_readable(run)] == [path], f"not covered: {path}"
        path.write_text(original, encoding="utf-8")
    assert check_readable(run) == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo")
@pytest.mark.parametrize("name", ["01-world-model.json", "01-goals.json"])
def test_check_refs_exits_two_naming_a_fifo_instead_of_hanging(tmp_path, name):
    """Measured before the fix: check-refs waited for good in read_text's open of
    the FIFO (rc=124 under `timeout 15`). A subprocess with a timeout, so a
    regression fails here instead of hanging the suite. Exit 2, as a mode-000
    file gives: no stage re-dispatch turns a FIFO back into an artifact."""
    run = build_state(tmp_path, "smoke")
    path = run.root / name
    path.unlink(missing_ok=True)
    os.mkfifo(path)
    done = subprocess.run(
        [sys.executable, "-c", _CLI, "check-refs", "--run", str(run.root)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 2, done.stdout + done.stderr
    assert f"not a regular file: {path}" in done.stderr


_CLI = "import sys; from rubrica.cli import main; sys.exit(main(sys.argv[1:]))"
