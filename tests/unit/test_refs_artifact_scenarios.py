"""A scenario's binding kind, the `exempt` rule, and hop units.

A scenario's binding kind is the kind that every capability it names shares
(`refs.scenario_binding_kind`). Its hop depth counts rules when that kind is
`artifact`, and tool calls otherwise (`refs.scenario_hop_unit`). A goal's
`hop_unit` says what the goal's hop depths count, and `tool_calls` when the key
is absent (`refs.goal_hop_unit`).

check_scenarios holds each scenario to three rules, and each broken rule is one
finding on 02-scenarios.json: the capabilities it names share one binding kind;
it names no `exempt` cell next to a cell that is not exempt; and its hop unit is
its goal's. rounds.goal_matrix counts only the scenarios in a goal's unit
(tests/unit/test_rounds.py), and check_coverage uses the same helper.

The cases edit the toy artifact run (tests/toy_artifact.py) at `propose-seal`:
the scenario list is sealed and no coverage document exists yet, so an edited
scenario can only give check_scenarios' finding.
"""

from __future__ import annotations

import copy

import pytest

from rubrica.artifacts import read_json, write_json
from rubrica.calibrate import OUTCOME_CLASSES
from rubrica.cli import main
from rubrica.paths import RunPaths
from rubrica.refs import (
    HOP_UNITS,
    check_all,
    drivable_cells,
    goal_hop_unit,
    run_output_types,
    scenario_binding_kind,
    scenario_hop_unit,
    scenario_outcome_class,
)
from rubrica.validate import ARTIFACT_SCHEMAS, schema_dir, validate_artifact
from tests.toy_artifact import build_toy_artifact_run

# A tool-bound capability beside the toy's artifact-bound `cap-plan`. It cites a
# claim the toy world model already cites, so no other check fires.
FETCH: dict = {
    "id": "cap-fetch",
    "operation": "planner.fetch",
    "binding": {"tool": "fetch_brief", "fixed_args": {}},
    "params": [],
    "outcome_classes": [
        {
            "id": "oc-fetch-ok",
            "kind": "success",
            "description": "the brief is found and returned",
            "claims": ["clm-plan-001"],
        }
    ],
    "claims": ["clm-plan-001"],
    "confidence": "high",
}

CELL_FETCH = {"capability_id": "cap-fetch", "outcome_class_id": "oc-fetch-ok"}
CELL_QUIET = {"capability_id": "cap-plan", "outcome_class_id": "oc-plan-quiet"}


def _edit(run: RunPaths, edit) -> None:
    """Apply `edit(world, scenarios)` to the run's world model and scenario list.

    The sealed counts are kept true, so only the check under test fires: an
    added capability or goal changes them.
    """
    world = read_json(run.world_model)
    doc = read_json(run.scenarios)
    scenarios = {scenario["id"]: scenario for scenario in doc["scenarios"]}
    edit(world, scenarios)
    world["denominator"]["capability_cells"] = len(
        drivable_cells(world, output_types=run_output_types(run))
    )
    world["denominator"]["goals"] = len(world["goals"])
    write_json(run.world_model, world)
    write_json(run.scenarios, doc)
    # Edited, and still schema-valid: each case is a state layer 1 accepts, so
    # the finding is layer 2's alone.
    assert validate_artifact(run.world_model, "world-model") == []
    assert validate_artifact(run.scenarios, "scenarios") == []


def _mixes_binding_kinds(world, scenarios):
    world["capabilities"].append(copy.deepcopy(FETCH))
    scenarios["scn-plan"]["capability_refs"].append(dict(CELL_FETCH))


def _artifact_next_to_unbound(world, scenarios):
    unbound = copy.deepcopy(FETCH)
    del unbound["binding"]
    world["capabilities"].append(unbound)
    scenarios["scn-plan"]["capability_refs"].append(dict(CELL_FETCH))


def _artifact_next_to_unbound_in_a_tool_calls_goal(world, scenarios):
    """The scenario's unit is then tool_calls, as its goal's is, so only the rule
    on the capabilities it names can name the defect."""
    _artifact_next_to_unbound(world, scenarios)
    _artifact_scenario_in_a_tool_calls_goal(world, scenarios)


def _exempt_next_to_success(world, scenarios):
    scenarios["scn-plan"]["capability_refs"].append(dict(CELL_QUIET))


def _tool_scenario_in_a_rules_goal(world, scenarios):
    world["capabilities"].append(copy.deepcopy(FETCH))
    scenarios["scn-plan"]["capability_refs"] = [dict(CELL_FETCH)]


def _artifact_scenario_in_a_tool_calls_goal(world, scenarios):
    # A second goal with no hop_unit, so its depths count tool calls.
    world["goals"].append(
        {
            "id": "goal-fetch",
            "actor_id": "act-lead",
            "statement": "Fetch a brief",
            "expected_hop_depths": [1],
            "claims": ["clm-plan-007"],
        }
    )
    scenarios["scn-plan"]["goal_id"] = "goal-fetch"


# scn-plan is the first scenario of the sealed list.
@pytest.mark.parametrize(
    "edit,pointer,words",
    [
        (
            _mixes_binding_kinds,
            "/scenarios/0/capability_refs",
            ("scn-plan", "binding kind", "artifact (cap-plan)", "tool (cap-fetch)"),
        ),
        (
            _artifact_next_to_unbound,
            "/scenarios/0/capability_refs",
            ("scn-plan", "artifact-bound capability cap-plan", "cap-fetch", "no binding"),
        ),
        (
            _artifact_next_to_unbound_in_a_tool_calls_goal,
            "/scenarios/0/capability_refs",
            ("scn-plan", "artifact-bound capability cap-plan", "cap-fetch", "no binding"),
        ),
        (
            _exempt_next_to_success,
            "/scenarios/0/capability_refs",
            ("scn-plan", "exempt", "cell:cap-plan/oc-plan-quiet", "cell:cap-plan/oc-plan-ok"),
        ),
        (
            _tool_scenario_in_a_rules_goal,
            "/scenarios/0/goal_id",
            ("scn-plan", "goal-plan", "counts tool_calls", "count rules"),
        ),
        (
            _artifact_scenario_in_a_tool_calls_goal,
            "/scenarios/0/goal_id",
            ("scn-plan", "goal-fetch", "counts rules", "count tool_calls"),
        ),
    ],
    ids=[
        "two-binding-kinds",
        "artifact-next-to-unbound",
        "artifact-next-to-unbound-in-a-tool-calls-goal",
        "exempt-next-to-success",
        "tool-scenario-in-a-rules-goal",
        "artifact-scenario-in-a-tool-calls-goal",
    ],
)
def test_scenario_checks(tmp_path, edit, pointer, words):
    run = build_toy_artifact_run(tmp_path, upto="propose-seal")
    assert check_all(run) == [], "the baseline this case is measured against"
    assert read_json(run.scenarios)["scenarios"][0]["id"] == "scn-plan"

    _edit(run, edit)

    findings = check_all(run)
    assert [(f.artifact, f.pointer) for f in findings] == [(run.scenarios, pointer)], [
        f.message for f in findings
    ]
    for word in words:
        assert word in findings[0].message, findings[0].message
    assert findings[0].layer == "refs"


def _names_a_missing_capability(world, scenarios):
    scenarios["scn-plan"]["capability_refs"].append(
        {"capability_id": "cap-missing", "outcome_class_id": "oc-missing"}
    )


def _names_a_missing_outcome_class(world, scenarios):
    scenarios["scn-quiet"]["capability_refs"].append(
        {"capability_id": "cap-plan", "outcome_class_id": "oc-missing"}
    )


@pytest.mark.parametrize(
    "edit,pointer,words",
    [
        (
            _names_a_missing_capability,
            "/scenarios/0/capability_refs/1/capability_id",
            "no such capability: cap-missing",
        ),
        (
            _names_a_missing_outcome_class,
            "/scenarios/1/capability_refs/1/outcome_class_id",
            "capability cap-plan has no outcome class oc-missing",
        ),
    ],
    ids=["missing-capability", "missing-outcome-class"],
)
def test_a_missing_cell_has_only_its_own_finding(tmp_path, edit, pointer, words):
    """A cell the world model does not declare already has a finding. The new
    rules add none for it: a missing capability gives scn-plan no binding kind,
    and so no hop unit of rules, and a missing class is neither exempt nor not."""
    run = build_toy_artifact_run(tmp_path, upto="propose-seal")
    _edit(run, edit)
    findings = check_all(run)
    assert [(f.artifact, f.pointer) for f in findings] == [(run.scenarios, pointer)], [
        f.message for f in findings
    ]
    assert findings[0].message == words


def test_all_exempt_cells_are_allowed(tmp_path):
    """A scenario is exempt when every cell it names is exempt, and that is not a
    finding: the toy's scn-quiet names one exempt cell, and here it names two."""

    def two_exempt_cells(world, scenarios):
        world["capabilities"][0]["outcome_classes"].append(
            {
                "id": "oc-plan-empty",
                "kind": "exempt",
                "description": "an empty brief gets no plan: one item and a summary with a note",
                "claims": ["clm-plan-005"],
            }
        )
        scenarios["scn-quiet"]["capability_refs"].append(
            {"capability_id": "cap-plan", "outcome_class_id": "oc-plan-empty"}
        )

    run = build_toy_artifact_run(tmp_path, upto="propose-seal")
    _edit(run, two_exempt_cells)
    assert check_all(run) == []


def test_the_toy_goal_counts_both_artifact_scenarios(tmp_path):
    """Both toy scenarios name artifact-bound cells and the goal counts rules, so
    the real seal counts both in the goal's row, at the two depths it expects."""
    run = build_toy_artifact_run(tmp_path, upto="score-seal")
    (row,) = read_json(run.coverage_latest)["goal_matrix"]["rows"]
    assert row == {
        "goal_id": "goal-plan",
        "scenario_ids": ["scn-plan", "scn-quiet"],
        "hop_depths_present": [1, 2],
        "hop_depths_expected": [1, 2],
        "covered": True,
    }


# -- the helpers ----------------------------------------------------------
WORLD: dict = {
    "capabilities": [
        {"id": "cap-tool", "binding": {"tool": "t", "fixed_args": {}}},
        {"id": "cap-tool-2", "binding": {"kind": "tool", "tool": "u", "fixed_args": {}}},
        {"id": "cap-art", "binding": {"kind": "artifact", "artifact_types": ["item"]}},
        {"id": "cap-sys", "binding": {"kind": "system", "name": "POST /api/plans"}},
        {"id": "cap-unbound"},
        {"id": "cap-agent", "binding": {"kind": "agent"}},
    ]
}


def _naming(*capability_ids: str) -> dict:
    return {
        "capability_refs": [
            {"capability_id": cap_id, "outcome_class_id": "oc"} for cap_id in capability_ids
        ]
    }


@pytest.mark.parametrize(
    "scenario,kind,unit",
    [
        (_naming("cap-tool"), "tool", "tool_calls"),
        (_naming("cap-tool", "cap-tool-2"), "tool", "tool_calls"),
        (_naming("cap-art"), "artifact", "rules"),
        (_naming("cap-art", "cap-art"), "artifact", "rules"),
        (_naming("cap-sys"), "system", "tool_calls"),
        # Two known kinds: mixed.
        (_naming("cap-art", "cap-tool"), None, "tool_calls"),
        # A capability with no binding, or with a kind layer 1 rejects.
        (_naming("cap-unbound"), None, "tool_calls"),
        (_naming("cap-art", "cap-unbound"), None, "tool_calls"),
        (_naming("cap-art", "cap-agent"), None, "tool_calls"),
        # A capability the world model does not declare.
        (_naming("cap-missing"), None, "tool_calls"),
        (_naming("cap-art", "cap-missing"), None, "tool_calls"),
        # Shapes layer 1 rejects: no raise, and no kind.
        ({}, None, "tool_calls"),
        ({"capability_refs": []}, None, "tool_calls"),
        ({"capability_refs": "cap-art"}, None, "tool_calls"),
        ({"capability_refs": [None]}, None, "tool_calls"),
        ({"capability_refs": [{"capability_id": ["cap-art"]}]}, None, "tool_calls"),
    ],
    ids=[
        "tool",
        "tool-twice",
        "artifact",
        "artifact-twice",
        "system",
        "mixed",
        "unbound",
        "artifact-and-unbound",
        "artifact-and-unknown-kind",
        "missing",
        "artifact-and-missing",
        "no-refs-key",
        "no-refs",
        "refs-a-string",
        "ref-not-an-object",
        "id-a-list",
    ],
)
def test_scenario_binding_kind_and_hop_unit(scenario, kind, unit):
    assert scenario_binding_kind(WORLD, scenario) == kind
    assert scenario_hop_unit(WORLD, scenario) == unit


def test_a_world_without_usable_capabilities_gives_no_kind():
    for world in ({}, {"capabilities": "cap-art"}, {"capabilities": [None, {"id": ["x"]}]}):
        assert scenario_binding_kind(world, _naming("cap-art")) is None


# -- the outcome class calibrate holds a scenario's task to --------------------------
CELL_OK = {"capability_id": "cap-plan", "outcome_class_id": "oc-plan-ok"}
CELL_VAGUE = {"capability_id": "cap-plan", "outcome_class_id": "oc-plan-vague"}
# Cells that cannot be resolved: a class cap-plan does not have, and a capability
# the world model does not declare.
CELL_UNKNOWN_CLASS = {"capability_id": "cap-plan", "outcome_class_id": "oc-plan-lost"}
CELL_UNKNOWN_CAPABILITY = {"capability_id": "cap-lost", "outcome_class_id": "oc-plan-ok"}


@pytest.fixture(scope="module")
def toy_world(tmp_path_factory):
    """The toy artifact run's sealed world model, with an underspecified cell added.

    The toy has a success cell and an exempt cell, and no underspecified one.
    """
    run = build_toy_artifact_run(tmp_path_factory.mktemp("runs"), upto="reconcile-seal")
    world = read_json(run.world_model)
    world["capabilities"][0]["outcome_classes"].append(
        {
            "id": "oc-plan-vague",
            "kind": "underspecified",
            "description": "a brief that names no area gets a plan that asks which areas",
            "claims": ["clm-plan-004"],
        }
    )
    return world


@pytest.mark.parametrize(
    "refs,outcome",
    [
        ([CELL_QUIET], "exempt"),
        ([CELL_QUIET, CELL_QUIET], "exempt"),
        ([CELL_VAGUE], "underspecified"),
        ([CELL_OK, CELL_VAGUE], "underspecified"),
        ([CELL_QUIET, CELL_VAGUE], "underspecified"),
        ([CELL_OK], "success"),
        # check-refs reports this mix (test_scenario_checks). The class is success.
        ([CELL_OK, CELL_QUIET], "success"),
        # A cell that cannot be resolved counts as success, so it is not exempt.
        ([CELL_QUIET, CELL_UNKNOWN_CLASS], "success"),
        ([CELL_QUIET, CELL_UNKNOWN_CAPABILITY], "success"),
        ([CELL_QUIET, {"capability_id": "cap-plan"}], "success"),
        ([CELL_UNKNOWN_CLASS], "success"),
    ],
    ids=[
        "exempt",
        "exempt-twice",
        "underspecified",
        "success-and-underspecified",
        "exempt-and-underspecified",
        "success",
        "success-and-exempt",
        "exempt-and-unknown-class",
        "exempt-and-unknown-capability",
        "exempt-and-no-class-id",
        "unknown-class",
    ],
)
def test_the_outcome_class_follows_the_cells(toy_world, refs, outcome):
    scenario = {"capability_refs": copy.deepcopy(refs)}
    assert scenario_outcome_class(toy_world, scenario) == outcome
    assert outcome in OUTCOME_CLASSES


# One artifact capability with one exempt cell, so each shape below differs from
# an exempt scenario only by its defect.
QUIET_WORLD: dict = {
    "capabilities": [
        {
            "id": "cap-plan",
            "binding": {"kind": "artifact", "artifact_types": ["item"]},
            "outcome_classes": [{"id": "oc-plan-quiet", "kind": "exempt"}],
        }
    ]
}


@pytest.mark.parametrize(
    "world,scenario",
    [
        ({}, {"capability_refs": [CELL_QUIET]}),
        ({"capabilities": "cap-plan"}, {"capability_refs": [CELL_QUIET]}),
        (
            {"capabilities": [{"id": "cap-plan", "outcome_classes": "oc-plan-quiet"}]},
            {"capability_refs": [CELL_QUIET]},
        ),
        (
            {"capabilities": [{"id": "cap-plan", "outcome_classes": [None, {"id": ["x"]}]}]},
            {"capability_refs": [CELL_QUIET]},
        ),
        (
            {
                "capabilities": [
                    {"id": "cap-plan", "outcome_classes": [{"id": "oc-plan-quiet", "kind": []}]}
                ]
            },
            {"capability_refs": [CELL_QUIET]},
        ),
        (QUIET_WORLD, {}),
        (QUIET_WORLD, {"capability_refs": []}),
        (QUIET_WORLD, {"capability_refs": "cap-plan"}),
        (QUIET_WORLD, {"capability_refs": [None]}),
        (
            QUIET_WORLD,
            {"capability_refs": [{"capability_id": "cap-plan", "outcome_class_id": ["x"]}]},
        ),
    ],
    ids=[
        "no-capabilities",
        "capabilities-a-string",
        "classes-a-string",
        "classes-not-objects",
        "kind-a-list",
        "no-refs-key",
        "no-refs",
        "refs-a-string",
        "ref-not-an-object",
        "class-id-a-list",
    ],
)
def test_a_shape_layer_1_rejects_gives_success_and_never_raises(world, scenario):
    """A scenario that names no cell is success too: no cell is exempt."""
    assert scenario_outcome_class(QUIET_WORLD, {"capability_refs": [CELL_QUIET]}) == "exempt"
    assert scenario_outcome_class(world, scenario) == "success"


def test_goal_hop_unit():
    goal = read_json(schema_dir() / ARTIFACT_SCHEMAS["world-model"])["$defs"]["goal"]
    assert tuple(goal["properties"]["hop_unit"]["enum"]) == HOP_UNITS
    assert goal_hop_unit({"id": "g"}) == "tool_calls"
    assert goal_hop_unit({"id": "g", "hop_unit": "tool_calls"}) == "tool_calls"
    assert goal_hop_unit({"id": "g", "hop_unit": "rules"}) == "rules"
    # A value layer 1 rejects counts as the default, and does not raise.
    assert goal_hop_unit({"id": "g", "hop_unit": ["rules"]}) == "tool_calls"


def test_a_ref_without_an_outcome_class_id_never_matches_a_class_without_an_id(tmp_path, capsys):
    """A ref with no `outcome_class_id` and an outcome class with no `id` both read
    as None. The exempt rule matched the two (None == None) and then indexed the
    class's absent id, so KeyError reached cli.py as one [internal] line against
    the run root. Now the rule matches only a string `outcome_class_id`.

    The class with no id is check_world_model's one finding. With it, the cells
    cannot be counted, so check_scenarios does not resolve the ref's cell: that
    is main's guard, and this test pins that it is the only line."""
    run = build_toy_artifact_run(tmp_path, upto="propose-seal")
    world = read_json(run.world_model)
    del world["capabilities"][0]["outcome_classes"][0]["id"]
    write_json(run.world_model, world)
    doc = read_json(run.scenarios)
    del doc["scenarios"][0]["capability_refs"][0]["outcome_class_id"]
    write_json(run.scenarios, doc)

    code = main(["check-refs", "--run", str(run.root)])

    captured = capsys.readouterr()
    assert code == 1, captured.out + captured.err
    assert "[internal]" not in captured.out, captured.out
    assert "Traceback" not in captured.err
    findings = check_all(run)
    assert [(f.artifact, f.pointer) for f in findings] == [(run.world_model, "/capabilities")], [
        f.message for f in findings
    ]
