"""Task 17: the suite size a world model implies.

`sizing.implied_size` has two witnesses.
`test_the_parsec_world_model_implies_the_cap_that_was_set_by_hand` is the real
one -- it is the whole reason to believe the formula, because its numbers were
measured on a real target and agreed with a human's instinct before this
module existed. It **skips** on a fresh clone, because `runs/` is gitignored:
that skip is not evidence the formula holds, only evidence nobody has yet
proven it doesn't. `test_the_formula_is_pinned_on_synthetic_numbers` is the
fixture-based companion the brief asks for precisely because the real test
cannot run everywhere -- it guards the arithmetic even when the measurement
can't.
"""

from __future__ import annotations

import math
import shutil
import tempfile
from pathlib import Path

import pytest

from rubrica import sizing
from rubrica.artifacts import read_json, write_json
from rubrica.paths import RunPaths
from tests.toy import build_toy_run

REAL_RUN = RunPaths("runs/run-20260813-204203")


def _world_model_only_copy(run: RunPaths) -> Path:
    """A fresh directory holding only `run`'s manifest and world model.

    No `tmp_path` parameter, deliberately -- this helper mirrors the brief's
    own call shape, `RunPaths(_world_model_only_copy(run))`, so it mints its
    own scratch directory rather than depending on a fixture the brief's
    snippet does not thread through. The manifest is copied alongside the
    world model because `implied_size` reads `limits.max_scenarios` off it
    for `ceiling`; without it, this would be testing a different function.
    Coverage is deliberately absent: this is gate 1's state, before score's
    round 1 exists to say which cells are blocked_by_gap.
    """
    root = Path(tempfile.mkdtemp(prefix="rubrica-sizing-gate1-"))
    copy = RunPaths(root)
    shutil.copy(run.manifest, copy.manifest)
    shutil.copy(run.world_model, copy.world_model)
    return root


def test_the_parsec_world_model_implies_the_cap_that_was_set_by_hand():
    """Measured, not reasoned. From run-20260813-204203:

    28 capability cells + 23 hop-depth slots = 51, against a ~50 floor ruled by
    instinct; 51/0.75 = 68 against the 64 set by hand. Five blocked cells are
    known only after round 1, giving 46 and 62 at gate 2.

    Skips when the reference run is absent (`runs/` is gitignored, so a fresh
    clone never has it) -- a green suite here is then not evidence for the
    claim above; see test_the_formula_is_pinned_on_synthetic_numbers for the
    arithmetic guard that still runs.
    """
    if not REAL_RUN.world_model.is_file():
        pytest.skip(
            "runs/run-20260813-204203 is not present on this machine (runs/ is "
            "gitignored); a green suite without it is not evidence this formula "
            "reproduces the parsec measurement -- only the synthetic companion "
            "test guards the arithmetic here"
        )

    at_gate_1 = sizing.implied_size(RunPaths(_world_model_only_copy(REAL_RUN)))
    assert at_gate_1["capability_cells"] == 28
    assert at_gate_1["hop_slots"] == 23
    assert at_gate_1["denominator"] == 51
    assert at_gate_1["implied"] == 68
    assert at_gate_1["basis"] == "world_model"

    at_gate_2 = sizing.implied_size(REAL_RUN)
    assert at_gate_2["blocked_cells"] == 5
    assert at_gate_2["denominator"] == 46
    assert at_gate_2["implied"] == 62
    assert at_gate_2["basis"] == "world_model+coverage"


def test_the_formula_is_pinned_on_synthetic_numbers(tmp_path):
    """Guards ceil((capability_cells + hop_slots [- blocked_cells]) / 0.75) on
    numbers this test controls, so the formula stays checked even where the
    real run above cannot reach.

    10 capability cells + 3 hop-depth slots (two goals, [1, 2] and [1]) = 13;
    ceil(13 / 0.75) = 18, above a 16-scenario ceiling -- ceiling_binding true,
    the "target wants splitting" diagnostic. Two distinct blocked_by_gap refs
    (a duplicate ref in holes[] must count once) drop the denominator to 11;
    ceil(11 / 0.75) = 15, now under the same ceiling -- ceiling_binding false,
    exercising both directions of that flag from one fixture.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal", max_scenarios=16)
    world = {
        "schema_version": "0.1",
        "target": {"name": "synthetic", "interface": "mcp"},
        "capabilities": [],
        "entities": [],
        "actors": [],
        "goals": [
            {
                "id": "goal-a",
                "actor_id": "act-a",
                "statement": "a",
                "expected_hop_depths": [1, 2],
                "claims": [],
            },
            {
                "id": "goal-b",
                "actor_id": "act-a",
                "statement": "b",
                "expected_hop_depths": [1],
                "claims": [],
            },
        ],
        "contradictions": [],
        "gaps": [],
        "denominator": {"version": 1, "capability_cells": 10, "goals": 2},
    }
    write_json(run.world_model, world)

    at_gate_1 = sizing.implied_size(run)
    assert at_gate_1["capability_cells"] == 10
    assert at_gate_1["hop_slots"] == 3
    assert at_gate_1["denominator"] == 13
    assert at_gate_1["implied"] == math.ceil(13 / 0.75) == 18
    assert at_gate_1["basis"] == "world_model"
    assert at_gate_1["ceiling"] == 16
    assert at_gate_1["ceiling_binding"] is True

    coverage = {
        "schema_version": "0.1",
        "round": 1,
        "denominator_version": 1,
        "capability_matrix": {"cells": [], "covered": 0, "total": 10, "pct": 0.0},
        "goal_matrix": {"rows": [], "covered": 0, "total": 2, "pct": 0.0},
        "holes": [
            {
                "ref": "cell:cap-a/oc-a",
                "reason": "blocked_by_gap",
                "justification": "no admitted input describes this outcome",
                "gap_id": "gap-a",
            },
            {
                # Same ref twice: a repeated report of the same blocked cell
                # must not be double-counted.
                "ref": "cell:cap-a/oc-a",
                "reason": "blocked_by_gap",
                "justification": "no admitted input describes this outcome",
                "gap_id": "gap-a",
            },
            {
                "ref": "cell:cap-b/oc-b",
                "reason": "blocked_by_gap",
                "justification": "no admitted input describes this outcome",
                "gap_id": "gap-b",
            },
            {
                "ref": "cell:cap-c/oc-c",
                "reason": "not_yet_attempted",
                "justification": "no scenario has targeted this cell yet",
            },
        ],
        "progress": {"new_cells_this_round": 0, "rounds_without_progress": 1},
        "verdict": "continue",
    }
    write_json(run.coverage_latest, coverage)

    at_gate_2 = sizing.implied_size(run)
    assert at_gate_2["blocked_cells"] == 2
    assert at_gate_2["denominator"] == 11
    assert at_gate_2["implied"] == math.ceil(11 / 0.75) == 15
    assert at_gate_2["basis"] == "world_model+coverage"
    assert at_gate_2["ceiling"] == 16
    assert at_gate_2["ceiling_binding"] is False


def test_implied_size_does_not_subtract_unreachable_holes(tmp_path):
    """The one arithmetic trap the narrowed denominator opens. `implied_size`
    subtracts `blocked_by_gap` holes from the denominator, and score-seal now
    writes an `unreachable` hole for every undrivable cell -- but those cells are
    ALREADY outside `denominator.capability_cells`, so subtracting them here too
    would under-report the implied size twice over.

    Pinned on numbers this test controls, the way
    test_the_formula_is_pinned_on_synthetic_numbers above is, and built the same
    way rather than through a second builder.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal", max_scenarios=16)
    write_json(
        run.world_model,
        {
            "schema_version": "0.1",
            "target": {"name": "synthetic", "interface": "mcp"},
            "capabilities": [],
            "entities": [],
            "actors": [],
            "goals": [
                {
                    "id": "goal-a",
                    "actor_id": "act-a",
                    "statement": "a",
                    "expected_hop_depths": [1, 2],
                    "claims": [],
                },
            ],
            "contradictions": [],
            "gaps": [],
            # Already narrowed to the drivable cells by the seal, which is exactly
            # why the unreachable hole below must not be subtracted again.
            "denominator": {"version": 1, "capability_cells": 10, "goals": 1},
        },
    )
    write_json(
        run.coverage_latest,
        {
            "schema_version": "0.1",
            "round": 1,
            "denominator_version": 1,
            "capability_matrix": {"cells": [], "covered": 0, "total": 10, "pct": 0.0},
            "goal_matrix": {"rows": [], "covered": 0, "total": 1, "pct": 0.0},
            "holes": [
                {
                    "ref": "cell:cap-unbound/oc-ok",
                    "reason": "unreachable",
                    "justification": "no binding.tool",
                },
                {
                    "ref": "cell:cap-bound/oc-gap",
                    "reason": "blocked_by_gap",
                    "justification": "world model lacks it",
                    "gap_id": "gap-1",
                },
            ],
            "progress": {"new_cells_this_round": 0, "rounds_without_progress": 1},
            "verdict": "continue",
        },
    )

    size = sizing.implied_size(run)

    # One blocked cell subtracted, the unreachable one ignored: 10 + 2 - 1 = 11.
    assert size["blocked_cells"] == 1
    assert size["denominator"] == 11


def test_implied_size_still_double_subtracts_a_blocked_hole_on_an_undrivable_cell(tmp_path):
    """The half of the trap above that is NOT closed, pinned as an acknowledgement
    rather than as an aspiration -- read the assertions as "this is the number
    today", not "this is the right number".

    `implied_size` subtracts on `reason == "blocked_by_gap"` and nothing else, so
    the sibling test above holds only while an undrivable cell is holed
    `unreachable`. Nothing forces that. `seal_score` copies a score part's reason
    through untouched and only injects `unreachable` for cells score did not hole
    at all, and `blocked_by_gap` on an undrivable cell is schema-valid and a
    reading a prompt can defensibly reach -- the world model genuinely does lack
    the binding. Such a cell is already outside `denominator.capability_cells`, so
    subtracting it again under-reports the implied size by one, exactly as if it
    had been counted twice.

    Measured on this fixture: cells 10, blocked 1, denominator 9 -- one lower than
    the same fixture with the hole spelled `unreachable`.

    Left alone on purpose, and this is the ruling, not an oversight. `implied_size`
    is a diagnostic nothing acts on, and correcting it means teaching `sizing` the
    drivable-cell set -- a behaviour change to the one module in this area that is
    only ever *read*, made for a hole no observed run has produced. What steers a
    run away from it is prompt-level rather than mechanical: rb-score's Method step
    4 and step 7 both name `unreachable` as the reason that fits the mechanical
    fact of an absent `binding.tool`, and step 7 names `not_yet_attempted` as the
    one wrong answer there. Neither says `blocked_by_gap` is wrong, which is why
    this exposure is real and is written down here rather than asserted away.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal", max_scenarios=16)
    write_json(
        run.world_model,
        {
            "schema_version": "0.1",
            "target": {"name": "synthetic", "interface": "mcp"},
            "capabilities": [],
            "entities": [],
            "actors": [],
            "goals": [],
            "contradictions": [],
            "gaps": [],
            # Narrow already, as the seal writes it: cap-unbound's cell is NOT
            # among these 10, which is what makes the subtraction below a second one.
            "denominator": {"version": 1, "capability_cells": 10, "goals": 0},
        },
    )
    write_json(
        run.coverage_latest,
        {
            "schema_version": "0.1",
            "round": 1,
            "denominator_version": 1,
            "capability_matrix": {"cells": [], "covered": 0, "total": 10, "pct": 0.0},
            "goal_matrix": {"rows": [], "covered": 0, "total": 0, "pct": 0.0},
            "holes": [
                {
                    # The same undrivable cell the sibling test holes `unreachable`,
                    # holed `blocked_by_gap` instead -- score's word, kept by
                    # seal_score, and schema-valid.
                    "ref": "cell:cap-unbound/oc-ok",
                    "reason": "blocked_by_gap",
                    "justification": "the world model declares no binding for this capability",
                    "gap_id": "gap-1",
                },
            ],
            "progress": {"new_cells_this_round": 0, "rounds_without_progress": 1},
            "verdict": "continue",
        },
    )

    size = sizing.implied_size(run)

    assert size["blocked_cells"] == 1
    # 10 - 1 = 9, where 10 is already the narrowed count. The honest number is 10.
    assert size["denominator"] == 9


def test_implied_size_is_none_before_a_world_model_exists(tmp_path):
    """A run stopped at extract legitimately has no world model yet; this is
    the same absence-is-not-a-defect ruling claim_utilisation already makes,
    and `gate-brief` depends on this returning cleanly rather than raising."""
    run = build_toy_run(tmp_path / "runs", upto="extract")
    assert sizing.implied_size(run) is None


def test_implied_size_is_none_on_a_present_but_malformed_world_model(tmp_path):
    """A world model that exists but is not valid JSON is a repairable stage
    defect (validate's finding to raise, not this diagnostic's) -- guards the
    review finding that `read_json`'s ArtifactError reached gate-brief
    unguarded and turned a report into exit 2."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    run.world_model.write_text("{not valid json", encoding="utf-8")
    assert sizing.implied_size(run) is None


def test_implied_size_is_none_when_denominator_is_missing(tmp_path):
    """A schema-shaped document with no `denominator` key at all raises
    KeyError out of `world["denominator"]["capability_cells"]` -- a malformed
    artifact, not this function's to surface as an exception."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    world = read_json(run.world_model)
    del world["denominator"]
    write_json(run.world_model, world)
    assert sizing.implied_size(run) is None


@pytest.mark.parametrize("ceiling", [None, "8", True], ids=["null", "string", "bool"])
def test_implied_size_is_none_when_max_scenarios_is_not_an_integer(tmp_path, ceiling):
    """T-156: the ceiling was read inside the guard but compared outside it, so
    a `null` or `"8"` max_scenarios escaped as TypeError from `implied > ceiling`
    and gate-brief exited 1 at gates 1 and 2. `true` is here because `bool` is a
    subclass of `int` in Python: without the explicit check it would be read as
    a ceiling of 1 rather than as a malformed manifest."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    manifest = read_json(run.manifest)
    manifest["limits"]["max_scenarios"] = ceiling
    write_json(run.manifest, manifest)
    assert sizing.implied_size(run) is None


def test_implied_size_or_reason_names_no_world_model_when_none_exists(tmp_path):
    """T-272: the genuinely-absent case keeps its own reason."""
    run = build_toy_run(tmp_path / "runs", upto="extract")
    assert sizing.implied_size_or_reason(run) == sizing.REASON_NO_WORLD_MODEL


def test_implied_size_or_reason_names_the_world_model_when_it_is_malformed(tmp_path):
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    world = read_json(run.world_model)
    del world["denominator"]
    write_json(run.world_model, world)
    reason = sizing.implied_size_or_reason(run)
    assert reason == sizing.REASON_WORLD_MODEL
    assert "01-world-model.json" in reason


def test_implied_size_or_reason_names_coverage_when_it_is_malformed(tmp_path):
    """T-272: a readable world model and a bad 03-coverage/latest.json used to
    share the world model's reason; the reason must name the coverage file."""
    run = build_toy_run(tmp_path / "runs")
    run.coverage_latest.write_text("{not valid json", encoding="utf-8")
    reason = sizing.implied_size_or_reason(run)
    assert reason == sizing.REASON_COVERAGE
    assert "03-coverage/latest.json" in reason


@pytest.mark.parametrize("ceiling", [None, "8", True], ids=["null", "string", "bool"])
def test_implied_size_or_reason_names_the_manifest_for_a_bad_ceiling(tmp_path, ceiling):
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    manifest = read_json(run.manifest)
    manifest["limits"]["max_scenarios"] = ceiling
    write_json(run.manifest, manifest)
    reason = sizing.implied_size_or_reason(run)
    assert reason == sizing.REASON_MANIFEST
    assert "manifest.json" in reason


def test_implied_size_or_reason_returns_the_same_dict_as_implied_size(tmp_path):
    run = build_toy_run(tmp_path / "runs")
    assert sizing.implied_size_or_reason(run) == sizing.implied_size(run)
    assert isinstance(sizing.implied_size(run), dict)
