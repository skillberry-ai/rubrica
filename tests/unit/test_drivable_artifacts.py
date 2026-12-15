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

from rubrica import brief, cli, emit, pack, reconcile, refs, rounds, summary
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
    """No usable pack, no output types: an artifact binding is then off-pack in
    every consumer, and nothing raises. check-refs reports the pack itself."""
    if spoil is _unreadable and os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = build_toy_artifact_run(tmp_path, upto="score-seal")
    assert refs.run_output_types(run) == OUTPUTS, "the baseline this case is measured against"
    spoil(run)
    try:
        assert refs.run_output_types(run) == frozenset()
        # The brief counts the capability as off-pack, and says so.
        assert f"  {brief.OFF_PACK}: 1 capability, 2 cells" in brief.gate_brief(run, 2)
        assert (brief.OFF_PACK, 1, 2) in summary.coverage(run).drivability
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
    real_load = emit._load

    def spy(path, *args, **kwargs):
        read.append(path)
        return real_load(path, *args, **kwargs)

    monkeypatch.setattr(emit, "_load", spy)
    with pytest.raises(UsageError) as raised:
        emit.emit_run(run)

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
