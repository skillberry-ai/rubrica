"""Drivable, for artifact and system bindings, in every consumer.

An artifact binding is drivable when it names at least one artifact type and
every type it names is an output type of the run's target pack. A system
binding never is: it names an endpoint or a function, which the agent cannot
call. A tool binding (or a binding with no `kind`) is drivable as before.

The rule is `refs.binding_is_drivable`, and a consumer that holds only a world
model gets the pack's output types as the keyword `output_types`, whose default
is empty. So a consumer that is not told them counts an artifact cell as not
drivable, with no error. That is why every consumer has its own case below, on
the toy artifact run (tests/toy_artifact.py), whose one capability `cap-plan`
is bound to the pack's two output types.
"""

from __future__ import annotations

import os

import pytest

from rubrica import brief, cli, emit_harbor, pack, reconcile, refs, rounds, summary
from rubrica.artifacts import read_json, sha256_of, write_json
from rubrica.errors import UsageError
from rubrica.paths import RunPaths
from tests.artifact_graphs import TOY_PACK
from tests.toy import build_toy_run
from tests.toy_artifact import build_toy_artifact_run

# The toy pack's output types: `item` and `summary`. `brief` is its input type.
OUTPUTS = pack.output_types(read_json(TOY_PACK / "target.json"))
ARTIFACT_CELLS = {("cap-plan", "oc-plan-ok"), ("cap-plan", "oc-plan-quiet")}
ARTIFACT_REFS = [f"cell:{cap_id}/{oc_id}" for cap_id, oc_id in sorted(ARTIFACT_CELLS)]
SYSTEM = {"kind": "system", "name": "POST /api/plans"}


def _world(run: RunPaths) -> dict:
    return read_json(run.world_model)


def _rebind(run: RunPaths, binding: dict) -> None:
    """Give `cap-plan` another binding, and keep the sealed count true."""
    world = _world(run)
    world["capabilities"][0]["binding"] = binding
    world["denominator"]["capability_cells"] = len(
        refs.drivable_cells(world, output_types=refs.run_output_types(run))
    )
    write_json(run.world_model, world)


# -- the rule -----------------------------------------------------------
def _cap(binding) -> dict:
    return {"id": "cap-x", "binding": binding, "outcome_classes": [{"id": "oc-x"}]}


TOOL = {"tool": "t", "fixed_args": {}}


@pytest.mark.parametrize(
    "binding,tools,output_types,drivable",
    [
        # Tool bindings: the rule as before, whatever output_types holds.
        (TOOL, None, frozenset(), True),
        (TOOL, {"t"}, frozenset(), True),
        (TOOL, {"u"}, frozenset(), False),
        (TOOL, {"u"}, OUTPUTS, False),
        ({"kind": "tool", **TOOL}, {"t"}, OUTPUTS, True),
        ({"fixed_args": {}}, None, OUTPUTS, False),
        # Artifact bindings.
        ({"kind": "artifact", "artifact_types": ["item", "summary"]}, None, OUTPUTS, True),
        ({"kind": "artifact", "artifact_types": ["summary"]}, set(), OUTPUTS, True),
        ({"kind": "artifact", "artifact_types": ["item", "brief"]}, None, OUTPUTS, False),
        ({"kind": "artifact", "artifact_types": ["item", "epic"]}, None, OUTPUTS, False),
        ({"kind": "artifact", "artifact_types": ["item"]}, None, frozenset(), False),
        ({"kind": "artifact", "artifact_types": []}, None, OUTPUTS, False),
        ({"kind": "artifact", "artifact_types": "item"}, None, OUTPUTS, False),
        ({"kind": "artifact", "artifact_types": [["item"]]}, None, OUTPUTS, False),
        ({"kind": "artifact"}, None, OUTPUTS, False),
        # System bindings, never, even with a `tool` key a hand-edit added.
        (SYSTEM, None, OUTPUTS, False),
        ({**SYSTEM, "tool": "t"}, {"t"}, OUTPUTS, False),
        # A binding of no known kind is not counted as any kind.
        ({"kind": "agent", **TOOL}, {"t"}, OUTPUTS, False),
        (None, None, OUTPUTS, False),
    ],
    ids=[
        "tool-no-services",
        "tool-listed",
        "tool-not-listed",
        "tool-not-listed-with-outputs",
        "tool-with-kind",
        "tool-without-tool",
        "artifact-all-outputs",
        "artifact-one-output",
        "artifact-an-input-type",
        "artifact-an-unknown-type",
        "artifact-no-output-types",
        "artifact-no-types",
        "artifact-types-a-string",
        "artifact-types-not-strings",
        "artifact-types-absent",
        "system",
        "system-with-a-tool-key",
        "unknown-kind",
        "binding-null",
    ],
)
def test_binding_is_drivable_by_kind(binding, tools, output_types, drivable):
    cap = _cap(binding)
    assert refs.binding_is_drivable(cap, tools, output_types=output_types) is drivable
    if refs.binding_kind(cap) != "artifact":
        # The keyword changes nothing for a binding that is not artifact-bound.
        assert refs.binding_is_drivable(cap, tools) is drivable


# -- every consumer -----------------------------------------------------
# Each case takes the tmp path and asserts that the artifact cells count as
# drivable. The world-only consumers are given `output_types`; the ones that
# hold a RunPaths compute it themselves, which is what their case tests.
def _with_a_route(run: RunPaths) -> dict:
    """The toy artifact world with a `services` key and one route-bound
    capability, sealed under the older rule: so narrowing has something to
    narrow, and the sealed count is the older rule's (2 artifact cells and the
    route cell)."""
    world = _world(run)
    world["services"] = [{"id": "svc", "tools": [{"name": "plan_tool"}]}]
    world["capabilities"].append(
        {
            "id": "cap-route",
            "binding": {"tool": "GET /x", "fixed_args": {}},
            "outcome_classes": [{"id": "oc-route"}],
        }
    )
    world["denominator"]["capability_cells"] = 3
    return world


def _binding_is_drivable(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    world = _world(run)
    cap = world["capabilities"][0]
    tools = refs.service_tool_names(world)
    assert refs.binding_is_drivable(cap, tools, output_types=refs.run_output_types(run))


def _drivable_cells(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    output_types = refs.run_output_types(run)
    assert refs.drivable_cells(_world(run), output_types=output_types) == ARTIFACT_CELLS


def _narrowed_cells(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    world = _with_a_route(run)
    output_types = refs.run_output_types(run)
    assert refs.narrowed_cells(world, output_types=output_types) == {("cap-route", "oc-route")}


def _sealed_before_narrowing(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    world = _with_a_route(run)
    output_types = refs.run_output_types(run)
    assert refs.sealed_before_narrowing(world, output_types=output_types)
    # Without the pack's output types the artifact cells drop out of the count,
    # and the older rule's number no longer matches it.
    assert not refs.sealed_before_narrowing(world)


def _capability_matrix(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="score-seal")
    scenarios = read_json(run.scenarios)["scenarios"]
    matrix = rounds.capability_matrix(
        _world(run), scenarios, output_types=refs.run_output_types(run)
    )
    cells = {(c["capability_id"], c["outcome_class_id"]) for c in matrix["cells"]}
    assert cells == ARTIFACT_CELLS
    assert matrix["covered"] == matrix["total"] == 2


def _cell_counts(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    assert brief._cell_counts(_world(run), output_types=refs.run_output_types(run)) == (2, 2)


def _drivability_counts(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    counts = brief.drivability_counts(_world(run), output_types=refs.run_output_types(run))
    assert (brief.ARTIFACT, 1, 2) in counts


def _drivability_lines(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    lines = brief.drivability_lines(_world(run), output_types=refs.run_output_types(run))
    assert f"  {brief.ARTIFACT}: 1 capability, 2 cells" in lines


def _drivability_class(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    world = _world(run)
    klass = brief._drivability_class(
        world["capabilities"][0],
        refs.service_tool_names(world),
        output_types=refs.run_output_types(run),
    )
    assert klass == brief.ARTIFACT


def _predates_rule_lines(tmp_path):
    """Only the route cell is stale: an artifact cell is drivable under both
    rules, so it is never one the narrowing took away."""
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    world = _with_a_route(run)
    matrix = {
        "cells": [
            {"capability_id": cap_id, "outcome_class_id": oc_id}
            for cap_id, oc_id in sorted(ARTIFACT_CELLS | {("cap-route", "oc-route")})
        ]
    }
    lines = brief._predates_rule_lines(matrix, world, output_types=refs.run_output_types(run))
    assert len(lines) == 1
    assert "scores 1 cell(s)" in lines[0]


def _reconcile_seal(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    path, findings = reconcile.seal(run)
    assert findings == []
    assert read_json(path)["denominator"]["capability_cells"] == 2


def _check_world_model(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    world = _world(run)
    world["denominator"]["capability_cells"] = 2
    write_json(run.world_model, world)
    assert refs.check_world_model(run) == []


def _check_coverage(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="score-seal")
    cells = read_json(run.coverage_latest)["capability_matrix"]["cells"]
    assert {(c["capability_id"], c["outcome_class_id"]) for c in cells} == ARTIFACT_CELLS
    assert refs.check_coverage(run) == []


def _closable_holes(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    assert rounds.closable_holes(run) == [*ARTIFACT_REFS, "goal:goal-plan"]


def _seal_score(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="score")
    _, findings = rounds.seal_scenarios(run)
    assert findings == []
    path, findings = rounds.seal_score(run, round_n=1)
    assert findings == []
    doc = read_json(path)
    cells = {(c["capability_id"], c["outcome_class_id"]) for c in doc["capability_matrix"]["cells"]}
    assert cells == ARTIFACT_CELLS
    assert doc["holes"] == []


def _excluded_lines(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    lines = brief._excluded_lines(run, _world(run))
    assert "  all 1 capabilities are drivable" in lines
    assert "  2 of 2 capability x outcome-class cells count toward the denominator" in lines


def _gate_2(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="score-seal")
    assert f"  {brief.ARTIFACT}: 1 capability, 2 cells" in brief._gate_2(run).splitlines()


def _summary_coverage(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="score-seal")
    assert (brief.ARTIFACT, 1, 2) in summary.coverage(run).drivability


@pytest.mark.parametrize(
    "consumer",
    [
        _binding_is_drivable,
        _drivable_cells,
        _narrowed_cells,
        _sealed_before_narrowing,
        _capability_matrix,
        _cell_counts,
        _drivability_counts,
        _drivability_lines,
        _drivability_class,
        _predates_rule_lines,
        _reconcile_seal,
        _check_world_model,
        _check_coverage,
        _closable_holes,
        _seal_score,
        _excluded_lines,
        _gate_2,
        _summary_coverage,
    ],
    ids=lambda consumer: consumer.__name__.lstrip("_"),
)
def test_every_drivable_consumer_counts_the_artifact_cell(tmp_path, consumer):
    consumer(tmp_path)


# -- the run's output types ---------------------------------------------
def _drop_the_pack_field(run: RunPaths) -> None:
    manifest = read_json(run.manifest)
    del manifest["pack"]
    write_json(run.manifest, manifest)


def _bad_role(run: RunPaths) -> None:
    target = read_json(run.pack_target)
    target["artifact_types"]["summary"]["role"] = "middle"
    write_json(run.pack_target, target)
    manifest = read_json(run.manifest)
    manifest["pack"]["files"]["target.json"] = sha256_of(run.pack_target)
    write_json(run.manifest, manifest)


def _not_json(run: RunPaths) -> None:
    run.pack_target.write_text("{not json", encoding="utf-8")


def _not_an_object(run: RunPaths) -> None:
    run.pack_target.write_text("[]", encoding="utf-8")


def _no_target(run: RunPaths) -> None:
    run.pack_target.unlink()


def _unreadable(run: RunPaths) -> None:
    run.pack_target.chmod(0o000)


@pytest.mark.parametrize(
    "spoil",
    [_drop_the_pack_field, _bad_role, _not_json, _not_an_object, _no_target, _unreadable],
    ids=lambda spoil: spoil.__name__.lstrip("_").replace("_", "-"),
)
def test_run_output_types_is_empty_for_a_malformed_pack_target(tmp_path, spoil):
    """No usable pack, no output types, and nothing raises. check-refs reports the
    pack itself. The brief and the summary do not call the capability off-pack:
    they say that the pack is not usable, and count no artifact capability."""
    if spoil is _unreadable and os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = build_toy_artifact_run(tmp_path, upto="score-seal")
    assert refs.run_output_types(run) == OUTPUTS, "the baseline this case is measured against"
    spoil(run)
    try:
        assert refs.run_output_types(run) == frozenset()
        assert refs.pack_state(run).status == refs.PACK_UNUSABLE
        text = brief.gate_brief(run, 2)
        assert brief.OFF_PACK not in text
        assert f"  {brief.PACK_NOT_USABLE_LINE}" in text
        got = summary.coverage(run)
        assert brief.OFF_PACK not in [klass for klass, _, _ in got.drivability]
        assert got.drivability_note == brief.PACK_NOT_USABLE_LINE
    finally:
        if run.pack_target.exists():
            run.pack_target.chmod(0o644)


def test_run_output_types_is_empty_for_a_run_with_no_pack(tmp_path):
    assert refs.run_output_types(build_toy_run(tmp_path, upto="intake")) == frozenset()


# -- the brief's classes ------------------------------------------------
def _section(text: str, header: str) -> list[str]:
    """The lines of one block of a brief: its header, then its indented lines."""
    lines = text.split(header, 1)[1].splitlines()[1:]
    body = []
    for line in lines:
        if not line.startswith(" "):
            break
        body.append(line)
    return body


def test_brief_classes_on_an_artifact_run(tmp_path):
    run = build_toy_artifact_run(tmp_path / "artifact", upto="score-seal")
    drivability = _section(brief.gate_brief(run, 2), "Drivability (from 01-world-model.json)")
    assert f"  {brief.ARTIFACT}: 1 capability, 2 cells" in drivability
    assert f"  {brief.DRIVABLE}: 0 capabilities, 0 cells" in drivability
    excluded = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)
    assert "  all 1 capabilities are drivable" in excluded

    run = build_toy_artifact_run(tmp_path / "system", upto="score-seal")
    _rebind(run, SYSTEM)
    drivability = _section(brief.gate_brief(run, 2), "Drivability (from 01-world-model.json)")
    assert f"  {brief.SYSTEM}: 1 capability, 2 cells" in drivability
    assert f"  {brief.ARTIFACT}: 1 capability, 2 cells" not in drivability
    excluded = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)
    assert "    a system binding to 'POST /api/plans', which the agent cannot call" in excluded
    # Nothing is drivable, and the banner names the class rather than saying
    # that no capability declares binding.tool, which is a tool-run sentence.
    banner = [line for line in excluded if line.strip().startswith("***")]
    assert "NOTHING IS DRIVABLE" in banner[0]
    assert f"  ***   {brief.SYSTEM}: 1 ***" in banner
    assert not any("binding.tool" in line for line in banner)
    for line in banner:
        assert len(line) <= 100, line

    run = build_toy_artifact_run(tmp_path / "input-type", upto="score-seal")
    _rebind(run, {"kind": "artifact", "artifact_types": ["item", "brief"]})
    drivability = _section(brief.gate_brief(run, 2), "Drivability (from 01-world-model.json)")
    assert f"  {brief.OFF_PACK}: 1 capability, 2 cells" in drivability
    excluded = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)
    assert (
        "    bound to artifact types 'item', 'brief'; not every one is an output type of "
        "the run's target pack" in excluded
    )
    assert f"  ***   {brief.OFF_PACK}: 1 ***" in excluded


def test_excluded_lines_counts_each_class_never_by_subtraction(tmp_path):
    """One capability in each of the six classes. The old block said `excluded -
    unbound` were off-tool, which would count the off-pack and the system
    capability as off-tool too."""
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    plan = _world(run)["capabilities"][0]

    def cap(cap_id, binding):
        return {**plan, "id": cap_id, "binding": binding}

    world = {
        "capabilities": [
            cap("cap-tool", {"tool": "plan_tool", "fixed_args": {}}),
            plan,
            cap("cap-route", {"tool": "GET /x", "fixed_args": {}}),
            cap("cap-input", {"kind": "artifact", "artifact_types": ["brief"]}),
            cap("cap-system", SYSTEM),
            {k: v for k, v in plan.items() if k != "binding"} | {"id": "cap-none"},
        ],
        "services": [{"id": "svc", "tools": [{"name": "plan_tool"}]}],
    }
    classes = [
        brief._drivability_class(c, {"plan_tool"}, output_types=OUTPUTS)
        for c in world["capabilities"]
    ]
    assert classes == [
        brief.DRIVABLE,
        brief.ARTIFACT,
        brief.OFF_TOOL,
        brief.OFF_PACK,
        brief.SYSTEM,
        brief.UNBOUND,
    ]
    assert tuple(classes) == brief.DRIVABILITY_CLASSES

    lines = brief._excluded_lines(run, world)
    assert "  2 of 6 capabilities are drivable; 4 are excluded below" in lines
    assert "  (1 of them are bound, but not to any tool in services)" in lines
    assert (
        "  (1 of them are bound to artifact types the target pack does not write as output)"
        in lines
    )
    assert (
        "  (1 of them are system bindings: an endpoint or function the agent cannot call)" in lines
    )
    assert "  4 of 12 capability x outcome-class cells count toward the denominator" in lines
    rows = [line.split()[0] for line in lines if line.startswith("  cap-")]
    assert rows == ["cap-route", "cap-input", "cap-system", "cap-none"]


def test_tool_only_run_prints_only_the_three_old_classes(tmp_path):
    """Decision 11: the three old classes print as before, and a new class only
    when its count is not zero. So a tool-only run's text does not change."""
    run = build_toy_run(tmp_path, upto="score-seal")
    drivability = _section(brief.gate_brief(run, 2), "Drivability (from 01-world-model.json)")
    assert [line.split(":")[0].strip() for line in drivability] == [
        brief.DRIVABLE,
        brief.OFF_TOOL,
        brief.UNBOUND,
    ]
    got = summary.coverage(run).drivability
    assert [klass for klass, _, _ in got] == [brief.DRIVABLE, brief.OFF_TOOL, brief.UNBOUND]
    texts = (brief.gate_brief(run, 1), brief.gate_brief(run, 2), summary.run_summary(run))
    for new in (brief.ARTIFACT, brief.OFF_PACK, brief.SYSTEM):
        for text in texts:
            assert new not in text
    assert brief.DRIVABLE_CLASSES == (brief.DRIVABLE, brief.ARTIFACT)


# -- a pack that is not usable -----------------------------------------
# One comment line added to a module of 00-pack/ after intake, as the review's
# probe did. target.json is not touched, so the pack's types are the same, but
# the copy is not what intake recorded, so the pack is not usable. Measured
# before: reconcile-seal wrote capability_cells 0 (2 with the pack intact),
# score-seal wrote a matrix with no cell and two unreachable holes ("bound to
# artifact types the target pack does not write as output") and the verdict
# converged, gate 1 printed "NOTHING IS DRIVABLE" and "Acting on this means
# editing 01-world-model.json", and gate 2 and the run summary called cap-plan
# off-pack.
def _edit_a_module(run: RunPaths) -> None:
    path = run.pack_dir / "render_echo.py"
    path.write_text(path.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")


def _assert_refused(capsys, code: int, run: RunPaths) -> None:
    captured = capsys.readouterr()
    assert code == 2, captured.out + captured.err
    assert captured.out == ""
    assert captured.err.startswith(f"error: {run.pack_dir}: the run's target pack is not usable")
    assert "cap-plan" in captured.err
    assert f"rubrica check-refs --run {run.root}" in captured.err
    assert captured.err.count("\n") == 1, captured.err


def test_reconcile_seal_refuses_an_artifact_run_whose_pack_is_not_usable(tmp_path, capsys):
    run = build_toy_artifact_run(tmp_path / "runs", upto="reconcile-seal")
    run.world_model.unlink()
    _edit_a_module(run)

    code = cli.main(["reconcile-seal", "--run", str(run.root)])

    _assert_refused(capsys, code, run)
    assert not run.world_model.exists()


@pytest.mark.parametrize(
    "upto, round_n", [("reconcile-seal", 1), ("score-seal", 2)], ids=["round-1", "round-2"]
)
def test_propose_batches_refuses_an_artifact_run_whose_pack_is_not_usable(
    tmp_path, capsys, upto, round_n
):
    """Round 1 lists the drivable cells from the world model, and round 2 takes
    the coverage document's holes less the undrivable cells: both read the pack."""
    run = build_toy_artifact_run(tmp_path / "runs", upto=upto)
    _edit_a_module(run)

    code = cli.main(["propose-batches", "--run", str(run.root), "--round", str(round_n)])

    _assert_refused(capsys, code, run)
    assert not run.batches(round_n).exists()


def test_score_seal_refuses_an_artifact_run_whose_pack_is_not_usable(tmp_path, capsys):
    run = build_toy_artifact_run(tmp_path / "runs", upto="score")
    sealed, findings = rounds.seal_scenarios(run)
    assert not findings
    _edit_a_module(run)

    code = cli.main(["score-seal", "--run", str(run.root), "--round", "1"])

    _assert_refused(capsys, code, run)
    assert not run.coverage_round(1).exists()
    assert not run.coverage_latest.exists()


_WORLD_MODEL_ACTION = "Acting on this means editing 01-world-model.json"


def test_gate_1_says_the_pack_is_not_usable_and_gives_no_world_model_action(tmp_path):
    run = build_toy_artifact_run(tmp_path / "runs", upto="reconcile-seal")
    _edit_a_module(run)

    text = brief.gate_brief(run, 1)

    assert _section(text, brief.EXCLUDED_HEADER) == [f"  {brief.PACK_NOT_USABLE_LINE}"]
    assert brief.OFF_PACK not in text
    assert "NOTHING IS DRIVABLE" not in text
    assert "not every one is an output type" not in text
    assert _WORLD_MODEL_ACTION not in text


def _add_fetch(run: RunPaths, binding: dict | None) -> None:
    """Add a capability `cap-fetch` beside cap-plan, with `binding` (or none)."""
    world = _world(run)
    fetch = {
        "id": "cap-fetch",
        "operation": "planner.fetch",
        "params": [],
        "outcome_classes": [{"id": "oc-fetch-ok", "kind": "success", "claims": []}],
        "claims": [],
        "confidence": "high",
    }
    if binding is not None:
        fetch["binding"] = binding
    world["capabilities"].append(fetch)
    write_json(run.world_model, world)


def test_gate_1_still_reports_a_tool_capability_beside_them(tmp_path):
    """Only the artifact-bound capabilities are left out. An unbound capability
    beside them is excluded with its own action, as on a tool run. The counts
    say that they are of the capabilities that are not artifact-bound, and no
    banner says that nothing is drivable: whether cap-plan is drivable is not
    known while the pack is not usable. Measured before: "*** NOTHING IS
    DRIVABLE: 0 of 1 capabilities declare binding.tool. ***" and "the suite it
    leads to has no capability coverage", on a world model of 2 capabilities."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="reconcile-seal")
    _add_fetch(run, None)
    _edit_a_module(run)

    block = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    assert block[0] == f"  {brief.PACK_NOT_USABLE_LINE}"
    assert not any("***" in line for line in block), block
    assert (
        "  0 of the 1 capabilities that are not artifact-bound are drivable; "
        "1 are excluded below" in block
    )
    assert (
        "  0 of 1 capability x outcome-class cells of those capabilities count toward "
        "the denominator" in block
    )
    assert any(line.startswith("  cap-fetch  1 cell") for line in block)
    assert not any("cap-plan" in line for line in block)
    assert any(line.startswith(f"  {_WORLD_MODEL_ACTION}: add binding.tool") for line in block)
    for line in block[1:3]:
        assert len(line) <= 100, line


def test_gate_1_counts_a_drivable_tool_capability_beside_them_as_one_of_the_others(tmp_path):
    """Measured before: "all 1 capabilities are drivable", of a world model of 2."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="reconcile-seal")
    assert "services" not in _world(run), "so any binding.tool is drivable"
    _add_fetch(run, {"tool": "fetch", "fixed_args": {}})
    _edit_a_module(run)

    block = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    assert block == [
        f"  {brief.PACK_NOT_USABLE_LINE}",
        "  all 1 capabilities that are not artifact-bound are drivable",
        "  1 of 1 capability x outcome-class cells of those capabilities count toward "
        "the denominator",
    ]


def test_gate_1_still_prints_the_banner_when_nothing_is_drivable_for_a_known_reason(tmp_path):
    """The same world model with a usable pack, and cap-plan bound to an input
    type: it is known not to be drivable, so the banner is as it was."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="reconcile-seal")
    _rebind(run, {"kind": "artifact", "artifact_types": ["item", "brief"]})
    _add_fetch(run, None)
    assert refs.pack_state(run).status == refs.PACK_USABLE

    block = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    assert f"  {brief.PACK_NOT_USABLE_LINE}" not in block
    banner = [line for line in block if line.startswith("  ***")]
    assert banner == [
        "  *** NOTHING IS DRIVABLE: 0 of 2 capabilities are drivable, by class: ***",
        f"  ***   {brief.OFF_PACK}: 1 ***",
        f"  ***   {brief.UNBOUND}: 1 ***",
        "  *** No cell is drivable, so no scenario can exercise a capability against the "
        "target. ***",
        '  *** If nothing else is closable either, propose-batches exits 0 with "no '
        'closable holes". ***',
        "  *** That is NOT a converged run: the suite it leads to has no capability coverage. ***",
    ]
    assert "  0 of 3 capability x outcome-class cells count toward the denominator" in block


def test_gate_2_says_the_pack_is_not_usable_and_counts_no_artifact_capability(tmp_path):
    run = build_toy_artifact_run(tmp_path / "runs", upto="score-seal")
    _edit_a_module(run)

    text = brief.gate_brief(run, 2)

    assert _section(text, "Drivability (from 01-world-model.json)") == [
        f"  {brief.DRIVABLE}: 0 capabilities, 0 cells",
        f"  {brief.OFF_TOOL}: 0 capabilities, 0 cells",
        f"  {brief.UNBOUND}: 0 capabilities, 0 cells",
        f"  {brief.PACK_NOT_USABLE_LINE}",
    ]
    assert brief.OFF_PACK not in text
    assert _WORLD_MODEL_ACTION not in text


def test_the_run_summary_says_the_pack_is_not_usable_and_counts_no_artifact_capability(tmp_path):
    run = build_toy_artifact_run(tmp_path / "runs", upto="score-seal")
    _edit_a_module(run)

    got = summary.coverage(run)
    page = summary.run_summary(run)

    assert got.drivability == [
        (brief.DRIVABLE, 0, 0),
        (brief.OFF_TOOL, 0, 0),
        (brief.UNBOUND, 0, 0),
    ]
    assert got.drivability_note == brief.PACK_NOT_USABLE_LINE
    assert "The run&#x27;s target pack is not usable (check-refs names why" in page
    assert brief.OFF_PACK not in page
    assert _WORLD_MODEL_ACTION not in page


def test_a_tool_only_run_with_a_pack_that_is_not_usable_is_unchanged(tmp_path):
    """Each change is keyed on an artifact-bound capability. A tool run with a
    00-pack/ that no manifest field records has a pack that is not usable, and
    its briefs, its summary, its worklist and its seals are as they were."""
    run = build_toy_run(tmp_path / "runs", upto="score")
    sealed, findings = rounds.seal_scenarios(run)
    assert not findings

    def surfaces():
        return (
            brief.gate_brief(run, 1),
            brief.gate_brief(run, 2),
            summary.run_summary(run),
            rounds.closable_holes(run),
        )

    def seals():
        run.coverage_round(1).unlink(missing_ok=True)
        run.coverage_latest.unlink(missing_ok=True)
        assert reconcile.seal(run) == (run.world_model, [])
        assert rounds.seal_score(run, round_n=1) == (run.coverage_round(1), [])
        return run.world_model.read_bytes(), run.coverage_round(1).read_bytes()

    sealed_before = seals()
    before = surfaces()
    run.pack_dir.mkdir()
    (run.pack_dir / "target.json").write_text("{}", encoding="utf-8")
    assert refs.pack_state(run).status == refs.PACK_UNUSABLE

    assert surfaces() == before
    assert seals() == sealed_before


# -- emit ---------------------------------------------------------------
@pytest.mark.parametrize("expected", [None, "[]"], ids=["no-expected", "expected-not-read"])
def test_emit_refuses_an_artifact_run_before_it_reads_or_writes_anything(
    tmp_path, monkeypatch, capsys, expected
):
    """emit writes tool tests only, and no stage can repair that, so an artifact
    run is a usage error: exit 2, with one line on stderr that names
    02-scenarios.json and each active scenario that names an artifact-bound
    capability. The refusal comes after the world model and the scenario list
    are read, and before anything else: no instance file and no template is
    read, and 06-suite is left as it was.

    The instance files are written by hand here: a seed, a task and an accepted
    verdict, and no `expected.json` -- or, in the second case, an
    `expected.json` that would crash the tool path (`[]` has no `.get`), to
    show that emit never reads it. The template folder is empty, so a template
    read before the refusal would give its own exit 2. Measured before: each
    active scenario got an exit-1 finding on its instance directory, which the
    orchestrator reads as a stage defect that one re-dispatch can repair."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="score-seal")
    write_json(run.seed("scn-plan"), {"schema_version": "0.1", "collections": {"areas": []}})
    write_json(run.instance_dir("scn-plan") / "task.json", {"contract": "rubrica-task/v1"})
    write_json(run.verdict("scn-plan"), {"verdict": "accept"})
    if expected is not None:
        run.expected("scn-plan").write_text(expected, encoding="utf-8")
    # A package an earlier emit left: a refusal must not prune it.
    stale = run.task_dir("scn-old") / "task.toml"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale\n", encoding="utf-8")
    empty = tmp_path / "no-templates"
    empty.mkdir()
    monkeypatch.setenv("RUBRICA_SUITE_DIR", str(empty))

    read: list = []
    real_load = emit_harbor._load

    def spy(path, *args, **kwargs):
        read.append(path)
        return real_load(path, *args, **kwargs)

    monkeypatch.setattr(emit_harbor, "_load", spy)
    with pytest.raises(UsageError) as raised:
        emit_harbor.emit_run(run)

    message = str(raised.value)
    assert "\n" not in message
    assert message.startswith(f"{run.scenarios} ")
    assert "scn-plan (cap-plan), scn-quiet (cap-plan)" in message
    assert "emit does not write artifact tests yet" in message
    assert "no re-dispatch fixes this" in message
    assert read == [run.world_model, run.scenarios]
    assert sorted(p.name for p in run.suite_dir.iterdir()) == ["scn-old"]
    assert stale.read_text(encoding="utf-8") == "stale\n"

    capsys.readouterr()
    assert cli.main(["emit", "--run", str(run.root)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"error: {message}\n"
    assert stale.read_text(encoding="utf-8") == "stale\n"
