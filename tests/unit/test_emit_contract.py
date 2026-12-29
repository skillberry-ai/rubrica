"""Translating an oracle into the scoring contract verify.py consumes."""

from __future__ import annotations

import json

import pytest

from rubrica.artifacts import write_json
from rubrica.emit_harbor import bindings, call_spec, emit_run, to_contract
from rubrica.paths import RunPaths
from rubrica.suite.verify import CONTRACT
from tests.builders import (
    minimal_expected,
    minimal_manifest,
    minimal_scenarios,
    minimal_seed,
    minimal_services_part,
    minimal_verdict,
    minimal_world_model,
)
from tests.toy import SIDS, build_toy_run


def _parts(**over):
    world = over.get("world", minimal_world_model())
    scenario = over.get("scenario", minimal_scenarios()["scenarios"][0])
    expected = over.get("expected", minimal_expected())
    return world, scenario, expected


def test_bindings_are_indexed_by_capability_id():
    assert bindings(minimal_world_model()) == {
        "cap-find-jobs": {"tool": "query_aap2", "fixed_args": {"action": "find_jobs"}}
    }


def test_a_capability_without_a_binding_is_absent_from_the_index():
    world = minimal_world_model()
    del world["capabilities"][0]["binding"]
    assert bindings(world) == {}


def test_call_spec_merges_fixed_args_under_the_operations_own_args():
    spec = call_spec(
        {"tool": "query_aap2", "fixed_args": {"action": "find_jobs"}},
        {"controller": "prod0"},
    )
    assert spec == {"tool": "query_aap2", "args": {"action": "find_jobs", "controller": "prod0"}}


def test_an_operation_arg_overrides_a_fixed_arg():
    """A collision means the oracle is overriding the call's identity; make it visible."""
    spec = call_spec({"tool": "t", "fixed_args": {"action": "a"}}, {"action": "b"})
    assert spec["args"]["action"] == "b"


def test_a_clean_oracle_translates_with_no_problems():
    contract, problems = to_contract(*_parts())
    assert problems == []
    assert contract["contract"] == CONTRACT
    assert contract["scenario_id"] == "scn-001"
    assert contract["completion"] == {"status": "ok", "nonempty_answer": True}
    assert contract["weights"] == {"assertions": 0.8, "trajectory": 0.2}


def test_a_data_assertion_keeps_its_kind_value_and_rationale_and_drops_its_grounding():
    """seed_pointer grounds the label at authoring time; the container cannot use it."""
    contract, _ = to_contract(*_parts())
    first = contract["assertions"][0]
    assert first == {
        "id": "a0",
        "kind": "answer_contains",
        "target": "answer",
        "value": "90420",
        "rationale": "the failing job id must appear in the answer",
    }


def test_a_trajectory_assertion_becomes_a_tool_and_args_pair():
    contract, _ = to_contract(*_parts())
    second = contract["assertions"][1]
    assert second["id"] == "a1"
    assert second["kind"] == "tool_called"
    assert second["tool"] == "query_aap2"
    assert second["args"] == {"action": "find_jobs"}
    assert "capability_id" not in second


def test_the_trajectory_operations_are_translated_and_the_match_mode_kept():
    contract, _ = to_contract(*_parts())
    assert contract["trajectory"]["match"] == "subset"
    assert contract["trajectory"]["operations"] == [
        {"tool": "query_aap2", "args": {"action": "find_jobs", "controller": "prod0"}}
    ]


def test_a_decisive_operation_keeps_its_mark_and_an_unmarked_one_gets_none():
    """verify.py caps a judged package on an unmatched decisive operation, so emit
    carries the oracle's mark; an operation without one keeps the bytes it had."""
    world, scenario, expected = _parts()
    expected["trajectory"]["operations"][0]["decisive"] = True
    contract, problems = to_contract(world, scenario, expected)
    assert problems == []
    assert contract["trajectory"]["operations"] == [
        {
            "tool": "query_aap2",
            "args": {"action": "find_jobs", "controller": "prod0"},
            "decisive": True,
        }
    ]
    contract, _ = to_contract(*_parts())
    assert "decisive" not in contract["trajectory"]["operations"][0]


def test_the_golden_calls_carry_no_decisive_mark():
    from rubrica.emit_harbor import _golden

    golden = _golden({"answer_reference": "x"}, [{"tool": "t", "args": {"a": 1}, "decisive": True}])
    assert golden["tool_calls"] == [{"tool": "t", "args": {"a": 1}}]


def test_assertion_ids_follow_the_source_index():
    expected = minimal_expected()
    expected["assertions"].append(
        {
            "kind": "answer_excludes",
            "target": "answer",
            "value": "DNS",
            "rationale": "nothing in the seed supports a network cause",
            "grounded_in": {"seed_pointer": "/collections/jobs/0/dns_error"},
        }
    )
    contract, _ = to_contract(*_parts(expected=expected))
    assert [a["id"] for a in contract["assertions"]] == ["a0", "a1", "a2"]


def test_an_unbound_capability_in_an_assertion_is_a_problem_and_blocks_the_contract():
    world = minimal_world_model()
    del world["capabilities"][0]["binding"]
    contract, problems = to_contract(*_parts(world=world))
    assert contract is None
    pointers = [p for p, _ in problems]
    assert "/assertions/1/capability_id" in pointers
    assert any("declares no binding" in message for _, message in problems)


def test_an_unbound_capability_in_the_trajectory_is_a_problem():
    world = minimal_world_model()
    del world["capabilities"][0]["binding"]
    _, problems = to_contract(*_parts(world=world))
    assert "/trajectory/operations/0/capability_id" in [p for p, _ in problems]


def test_every_problem_is_reported_not_just_the_first():
    """emit gets one bounded repair attempt, so it must report the whole list."""
    world = minimal_world_model()
    del world["capabilities"][0]["binding"]
    _, problems = to_contract(*_parts(world=world))
    assert len(problems) >= 2


@pytest.mark.parametrize("match", ["subset", "exact-set", "exact-sequence"])
def test_each_match_mode_survives_translation(match):
    expected = minimal_expected()
    expected["trajectory"] = dict(expected["trajectory"], match=match)
    contract, problems = to_contract(*_parts(expected=expected))
    assert problems == []
    assert contract["trajectory"]["match"] == match


# --- a binding whose tool is not one the agent has ---------------


def _world_with_a_route_bound_capability():
    """The minimal world plus `services` naming query_aap2, and a second
    capability bound to an HTTP route that is not a tool there."""
    world = minimal_world_model()
    world["services"] = minimal_services_part()["services"]
    world["capabilities"].append(
        {
            "id": "cap-route",
            "operation": "GET /x",
            "params": [],
            "outcome_classes": [{"id": "oc-route", "kind": "success", "description": "x"}],
            "claims": ["clm-001"],
            "confidence": "high",
            "binding": {"tool": "GET /x", "fixed_args": {}},
        }
    )
    return world


def _emit(tmp_path, world, expected):
    run = RunPaths(tmp_path)
    run.root.mkdir(parents=True, exist_ok=True)
    write_json(run.manifest, minimal_manifest())
    write_json(run.world_model, world)
    write_json(run.scenarios, minimal_scenarios())
    write_json(run.seed("scn-001"), minimal_seed())
    write_json(run.expected("scn-001"), expected)
    write_json(run.verdict("scn-001"), minimal_verdict())
    emitted, findings = emit_run(run)
    return run, emitted, findings


def test_tool_called_on_a_capability_bound_to_a_non_tool_is_one_finding_and_no_package(
    tmp_path,
):
    expected = minimal_expected()
    assert expected["assertions"][1]["kind"] == "tool_called"
    expected["assertions"][1]["capability_id"] = "cap-route"
    run, emitted, findings = _emit(tmp_path, _world_with_a_route_bound_capability(), expected)
    assert emitted == []
    assert len(findings) == 1
    (finding,) = findings
    assert finding.artifact == run.expected("scn-001")
    assert finding.pointer == "/assertions/1/capability_id"
    assert "bound to a tool the agent does not have" in finding.message
    assert "declares no binding" not in finding.message
    assert not run.task_dir("scn-001").exists()


def test_a_trajectory_operation_on_a_non_tool_binding_is_one_finding_and_no_package(tmp_path):
    expected = minimal_expected()
    expected["trajectory"]["operations"][0]["capability_id"] = "cap-route"
    run, emitted, findings = _emit(tmp_path, _world_with_a_route_bound_capability(), expected)
    assert emitted == []
    assert len(findings) == 1
    (finding,) = findings
    assert finding.artifact == run.expected("scn-001")
    assert finding.pointer == "/trajectory/operations/0/capability_id"
    assert "bound to a tool the agent does not have" in finding.message
    assert not run.task_dir("scn-001").exists()


def test_tool_not_called_on_a_non_tool_binding_is_still_allowed():
    """Asserting the agent never calls a tool it does not have is trivially true,
    not wrong, so it is left alone (recorded for the owner to rule on later)."""
    expected = minimal_expected()
    expected["assertions"][1]["kind"] = "tool_not_called"
    expected["assertions"][1]["capability_id"] = "cap-route"
    contract, problems = to_contract(
        *_parts(world=_world_with_a_route_bound_capability(), expected=expected)
    )
    assert problems == []
    assert contract["assertions"][1]["tool"] == "GET /x"


def test_a_route_binding_with_no_services_key_still_translates():
    """No `services` key: nothing to hold the name against, so behaviour is unchanged."""
    world = _world_with_a_route_bound_capability()
    del world["services"]
    expected = minimal_expected()
    expected["assertions"][1]["capability_id"] = "cap-route"
    expected["trajectory"]["operations"][0]["capability_id"] = "cap-route"
    contract, problems = to_contract(*_parts(world=world, expected=expected))
    assert problems == []
    assert contract["trajectory"]["operations"][0]["tool"] == "GET /x"


def test_a_world_whose_services_name_its_tool_translates_cleanly():
    world = _world_with_a_route_bound_capability()
    contract, problems = to_contract(*_parts(world=world))
    assert problems == []
    assert contract["assertions"][1]["tool"] == "query_aap2"


def _suite_bytes(run):
    suite = run.root / "06-suite"
    return {
        str(p.relative_to(suite)): p.read_bytes() for p in sorted(suite.rglob("*")) if p.is_file()
    }


def test_the_toy_suite_emits_byte_identically_with_the_services_rule_live(tmp_path):
    """The golden world carries `services`, so the new rule runs over every toy
    binding. Removing the key takes the pre-rule path (`tools is None`), so the two
    suites being byte-identical is the toy suite being unchanged by the rule.
    Also measured once against the pre-change emit_harbor.py: same sha256 over 06-suite."""
    run = build_toy_run(tmp_path / "runs")
    world = json.loads(run.world_model.read_text())
    assert "services" in world, "fixture-cannot-reach: the rule would not run"
    emitted, findings = emit_run(run)
    assert findings == []
    assert emitted == sorted(SIDS)
    with_rule = _suite_bytes(run)

    del world["services"]
    write_json(run.world_model, world)
    emitted, findings = emit_run(run)
    assert findings == []
    assert _suite_bytes(run) == with_rule


def test_an_artifact_capability_beside_the_toy_tools_changes_no_tool_test(tmp_path):
    """emit's Harbor format leaves out only a scenario that names an
    artifact-bound capability. One that no toy scenario names leaves every toy
    package byte for byte as it was, and gives no finding."""
    run = build_toy_run(tmp_path / "runs")
    emitted, findings = emit_run(run)
    assert findings == []
    before = _suite_bytes(run)

    world = json.loads(run.world_model.read_text())
    world["capabilities"].append(
        {
            "id": "cap-plan",
            "operation": "planner.plan",
            "binding": {"kind": "artifact", "artifact_types": ["item"]},
            "outcome_classes": [{"id": "oc-plan-ok", "kind": "success"}],
        }
    )
    write_json(run.world_model, world)
    emitted_after, findings = emit_run(run)
    assert findings == []
    assert emitted_after == emitted == sorted(SIDS)
    assert _suite_bytes(run) == before


# -- a capability bound to another kind ---------------------------------------
# emit drives tool bindings only. A capability bound to an artifact type or to a
# system has no `tool`, so every place an oracle names one -- any trajectory
# assertion kind, any trajectory operation -- is one finding on expected.json
# that names the kind, never a KeyError. check-refs lets tool_not_called name any
# declared capability, so this input reaches emit on a run check-refs accepts.

_OTHER_BINDINGS = {
    "artifact": (
        {"kind": "artifact", "artifact_types": ["item"]},
        "bound to an artifact type",
    ),
    "system": ({"kind": "system", "name": "POST /api/plans"}, "bound to a system"),
}


def _world_with_other_kind(kind: str, *, services: bool):
    world = minimal_world_model()
    if services:
        world["services"] = minimal_services_part()["services"]
    world["capabilities"].append(
        {
            "id": "cap-other",
            "operation": "plan",
            "params": [],
            "outcome_classes": [{"id": "oc-other", "kind": "success", "description": "x"}],
            "claims": ["clm-001"],
            "confidence": "high",
            "binding": _OTHER_BINDINGS[kind][0],
        }
    )
    return world


def _naming_cap_other(where: str):
    expected = minimal_expected()
    if where == "trajectory":
        expected["trajectory"]["operations"][0]["capability_id"] = "cap-other"
        return expected, "/trajectory/operations/0/capability_id"
    assert expected["assertions"][1]["kind"] == "tool_called"
    expected["assertions"][1]["kind"] = where
    expected["assertions"][1]["capability_id"] = "cap-other"
    return expected, "/assertions/1/capability_id"


@pytest.mark.parametrize("services", [True, False], ids=["services", "no-services"])
@pytest.mark.parametrize("kind", sorted(_OTHER_BINDINGS))
@pytest.mark.parametrize("where", ["tool_called", "tool_not_called", "trajectory"])
def test_a_capability_bound_to_another_kind_is_one_finding_on_expected(
    tmp_path, where, kind, services
):
    expected, pointer = _naming_cap_other(where)
    world = _world_with_other_kind(kind, services=services)
    run, emitted, findings = _emit(tmp_path, world, expected)
    assert emitted == []
    assert [(f.artifact, f.layer, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "emit", pointer)
    ]
    (finding,) = findings
    assert f"capability 'cap-other' is {_OTHER_BINDINGS[kind][1]}" in finding.message
    assert "emit drives only tool bindings" in finding.message
    assert "declares no binding" not in finding.message
    assert not run.task_dir("scn-001").exists()


# A binding that is empty, null or absent declares nothing. binding_kind reads a
# binding with no `kind` as a tool binding, so `{}` reads as one, but it has no
# `tool` for call_spec to read: emit gives it the no-binding finding instead.


def _world_with_no_binding(spelling: str, *, services: bool):
    world = _world_with_other_kind("artifact", services=services)
    cap = world["capabilities"][-1]
    if spelling == "absent":
        del cap["binding"]
    else:
        cap["binding"] = {"empty": {}, "null": None}[spelling]
    return world


@pytest.mark.parametrize("services", [True, False], ids=["services", "no-services"])
@pytest.mark.parametrize("spelling", ["empty", "null", "absent"])
@pytest.mark.parametrize("where", ["tool_called", "tool_not_called", "trajectory"])
def test_a_capability_with_an_empty_or_absent_binding_declares_no_binding(
    tmp_path, where, spelling, services
):
    expected, pointer = _naming_cap_other(where)
    world = _world_with_no_binding(spelling, services=services)
    run, emitted, findings = _emit(tmp_path, world, expected)
    assert emitted == []
    assert [(f.artifact, f.layer, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "emit", pointer)
    ]
    (finding,) = findings
    assert "capability 'cap-other' declares no binding" in finding.message
    assert "add binding.tool" in finding.message
    assert not run.task_dir("scn-001").exists()
    assert "cap-other" not in bindings(world)


def test_bindings_index_tool_bindings_only():
    """A binding of another kind has no `tool`, so call_spec could not read it."""
    world = _world_with_other_kind("artifact", services=False)
    world["capabilities"].append({**world["capabilities"][-1], "id": "cap-sys"})
    world["capabilities"][-1]["binding"] = _OTHER_BINDINGS["system"][0]
    assert bindings(world) == {
        "cap-find-jobs": {"tool": "query_aap2", "fixed_args": {"action": "find_jobs"}}
    }


def test_the_cli_gives_a_finding_not_an_internal_line_for_another_kind(tmp_path, capsys):
    from rubrica.cli import main

    expected, _ = _naming_cap_other("tool_not_called")
    run, _, _ = _emit(tmp_path, _world_with_other_kind("system", services=False), expected)
    capsys.readouterr()
    assert main(["emit", "--run", str(run.root)]) == 1
    out = capsys.readouterr().out
    assert "[internal]" not in out
    assert str(run.expected("scn-001")) in out
    assert "bound to a system" in out


def test_no_format_carries_a_scenario_that_mixes_a_tool_and_an_artifact_capability(
    tmp_path, capsys
):
    """Any artifact-bound capability ref leaves a scenario out of the Harbor format,
    and only a scenario whose capabilities are all artifact-bound is the aeh
    format's, so a scenario that names one beside a tool capability is carried by
    neither. emit gives it no package and no finding, reads none of its instance
    files, and says so in one note on stderr, exit 0, whichever format is asked
    for."""
    from rubrica.cli import main

    world = _world_with_other_kind("artifact", services=True)
    run = RunPaths(tmp_path)
    run.root.mkdir(parents=True, exist_ok=True)
    scenarios = minimal_scenarios()
    scenarios["scenarios"][0]["capability_refs"].append(
        {"capability_id": "cap-other", "outcome_class_id": "oc-other"}
    )
    write_json(run.manifest, minimal_manifest())
    write_json(run.world_model, world)
    write_json(run.scenarios, scenarios)
    write_json(run.seed("scn-001"), minimal_seed())
    # Not an oracle at all: emit never reads it.
    run.expected("scn-001").write_text("not json", encoding="utf-8")
    write_json(run.verdict("scn-001"), minimal_verdict())
    assert emit_run(run) == ([], [])
    assert not run.suite_dir.exists()

    note = "note: no format carries 1 scenario(s) that mix binding kinds: scn-001\n"
    for fmt in ("harbor", "aeh"):
        capsys.readouterr()
        assert main(["emit", "--run", str(run.root), "--format", fmt]) == 0
        captured = capsys.readouterr()
        assert (captured.out, captured.err) == ("", note)
    assert not run.suite_dir.exists() and not run.dataset_dir.exists()


# -- llm_judge ----------------------------------------------------------------


def _judged_expected():
    expected = minimal_expected()
    expected["assertions"].append(
        {
            "kind": "llm_judge",
            "target": "answer",
            "value": "the answer names job 90420 as the failing job",
            "rationale": "the job id has several natural renderings",
            "grounded_in": {"seed_pointer": "/collections/jobs/0/job_id"},
        }
    )
    return expected


def test_a_judge_assertion_reaches_the_contract_without_its_grounding():
    contract, problems = to_contract(*_parts(expected=_judged_expected()))
    assert problems == []
    assert contract["assertions"][2] == {
        "id": "a2",
        "kind": "llm_judge",
        "target": "answer",
        "value": "the answer names job 90420 as the failing job",
        "rationale": "the job id has several natural renderings",
    }


def test_a_judge_contract_carries_the_question_verbatim():
    world, scenario, expected = _parts(expected=_judged_expected())
    scenario = {**scenario, "user_intent": "Which job failed on prod0?\n\n"}
    contract, _ = to_contract(world, scenario, expected)
    assert contract["question"] == "Which job failed on prod0?"


def test_a_contract_without_judges_has_no_question_key():
    contract, _ = to_contract(*_parts())
    assert "question" not in contract
