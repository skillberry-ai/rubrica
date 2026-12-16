"""Binding kinds and the `exempt` outcome class in the world model.

A binding has a `kind`: `tool` (also when `kind` is absent, so every world model
written before the key existed stays valid), `artifact` or `system`. Layer 1
holds each kind to its own keys. check_world_model holds an artifact binding to
the run's target pack, and each outcome class to its capability's binding kind:
`exempt` is for an artifact-bound capability only, and `empty`, `not_found` and
`error` are not for one.
"""

from __future__ import annotations

import shutil

import pytest

from rubrica import target_brief
from rubrica.artifacts import read_json, sha256_of, write_json
from rubrica.refs import (
    BINDING_KINDS,
    binding_kind,
    check_all,
    check_world_model,
    drivable_cells,
    run_output_types,
)
from rubrica.validate import ARTIFACT_SCHEMAS, schema_dir, validate_artifact
from tests.builders import minimal_world_model
from tests.toy_artifact import build_toy_artifact_run

TOOL = {"tool": "query_aap2", "fixed_args": {"action": "find_jobs"}}
ARTIFACT = {"kind": "artifact", "artifact_types": ["item", "summary"]}
SYSTEM = {"kind": "system", "name": "POST /api/plans"}


def _keep_the_count_true(run, world):
    """Set the sealed count to what the edited world gives, so only the check
    under test fires. An artifact cell counts only with the run's output types,
    so the count is taken with them, as check_world_model takes it."""
    world["denominator"]["capability_cells"] = len(
        drivable_cells(world, output_types=run_output_types(run))
    )


def _binding_findings(tmp_path, binding):
    world = minimal_world_model()
    world["capabilities"][0]["binding"] = binding
    path = tmp_path / "01-world-model.json"
    write_json(path, world)
    return validate_artifact(path, "world-model")


@pytest.mark.parametrize(
    "binding,key",
    [
        (TOOL, None),
        ({"kind": "tool", **TOOL}, None),
        (ARTIFACT, None),
        (SYSTEM, None),
        ({"kind": "artifact"}, "artifact_types"),
        ({"kind": "artifact", "artifact_types": []}, "artifact_types"),
        ({"kind": "artifact", "artifact_types": ["item", "item"]}, "artifact_types"),
        ({**ARTIFACT, "fixed_args": {}}, "fixed_args"),
        ({**SYSTEM, "tool": "query_aap2"}, "tool"),
        ({"kind": "system"}, "name"),
        ({"kind": "tool", "fixed_args": {}}, "tool"),
        ({"kind": "agent", **TOOL}, "kind"),
    ],
    ids=[
        "tool-without-kind",
        "tool",
        "artifact",
        "system",
        "artifact-without-types",
        "artifact-with-no-types",
        "artifact-with-a-repeated-type",
        "artifact-with-fixed-args",
        "system-with-tool",
        "system-without-name",
        "tool-without-tool",
        "unknown-kind",
    ],
)
def test_binding_shapes(tmp_path, binding, key):
    """Each kind validates in its own shape, and a binding that does not fit its
    kind gets one error that names the failing key. The schema branches with
    if/then/else on `kind`, so the error is the branch's own, never "is not
    valid under any of the given schemas"."""
    findings = _binding_findings(tmp_path, binding)
    if key is None:
        assert findings == []
        return
    assert len(findings) == 1, [f.message for f in findings]
    finding = findings[0]
    assert finding.pointer.startswith("/capabilities/0/binding")
    assert key in finding.message or finding.pointer.endswith(f"/{key}"), finding
    assert "is not valid under" not in finding.message


def _world_schema():
    return read_json(schema_dir() / ARTIFACT_SCHEMAS["world-model"])


def test_binding_kind():
    kinds = _world_schema()["$defs"]["binding"]["properties"]["kind"]["enum"]
    assert tuple(kinds) == BINDING_KINDS
    assert binding_kind({"binding": TOOL}) == "tool"
    assert binding_kind({"binding": {"kind": "tool", **TOOL}}) == "tool"
    assert binding_kind({"binding": ARTIFACT}) == "artifact"
    assert binding_kind({"binding": SYSTEM}) == "system"
    assert binding_kind({}) is None
    # A hand-edit at gate 1: none of these is a binding of any kind.
    assert binding_kind({"binding": None}) is None
    assert binding_kind({"binding": "query_aap2"}) is None
    assert binding_kind({"binding": {"kind": "agent"}}) is None
    assert binding_kind({"binding": {"kind": ["artifact"]}}) is None


def _types(*types):
    def edit(capability):
        capability["binding"]["artifact_types"] = list(types)

    return edit


def _bind(binding):
    def edit(capability):
        capability["binding"] = dict(binding)

    return edit


def _quiet_kind(kind):
    def edit(capability):
        capability["outcome_classes"][1]["kind"] = kind

    return edit


def _unbind(capability):
    del capability["binding"]


OC_QUIET = "/capabilities/0/outcome_classes/1"


@pytest.mark.parametrize(
    "edit,pointer,words",
    [
        (_types("item", "epic"), "/capabilities/0/binding/artifact_types/1", "'epic'"),
        (_types("item", "brief"), "/capabilities/0/binding/artifact_types/1", "input type"),
        (_bind({"tool": "plan", "fixed_args": {}}), OC_QUIET, "exempt"),
        (_bind(SYSTEM), OC_QUIET, "exempt"),
        (_unbind, OC_QUIET, "has no binding of a known kind"),
        (_quiet_kind("empty"), OC_QUIET, "empty"),
        (_quiet_kind("not_found"), OC_QUIET, "not_found"),
        (_quiet_kind("error"), OC_QUIET, "error"),
    ],
    ids=[
        "type-not-in-pack",
        "input-type",
        "exempt-on-tool",
        "exempt-on-system",
        "exempt-unbound",
        "empty-on-artifact",
        "not-found-on-artifact",
        "error-on-artifact",
    ],
)
def test_binding_checks(tmp_path, edit, pointer, words):
    # The world model's own state: a later checkpoint's coverage matrix would
    # also disagree with an edited binding.
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    assert check_all(run) == [], "the baseline this case is measured against"

    world = read_json(run.world_model)
    edit(world["capabilities"][0])
    # Kept true, so only the check under test fires: an edit can make the
    # capability drivable or not drivable, and the sealed count would no longer
    # match.
    _keep_the_count_true(run, world)
    write_json(run.world_model, world)

    findings = check_all(run)
    assert [(f.artifact, f.pointer) for f in findings] == [(run.world_model, pointer)], [
        f.message for f in findings
    ]
    assert words in findings[0].message
    assert findings[0].layer == "refs"


def test_artifact_binding_without_a_pack_is_a_finding(tmp_path):
    """Two different defects, so two different answers. A run with no `pack`
    field has no pack at all: one finding against the binding. A run whose pack
    target fails its check has a pack that cannot be used: check_pack reports why
    against the copy, and that is the one finding. The world model is not
    blamed for it, neither at the binding nor at the denominator, whose sealed
    count still has the artifact cells."""
    run = build_toy_artifact_run(tmp_path / "no-pack", upto="reconcile-seal")
    manifest = read_json(run.manifest)
    del manifest["pack"]
    write_json(run.manifest, manifest)
    shutil.rmtree(run.pack_dir)
    # Without a pack no artifact cell is drivable, so a run sealed without one
    # counts 0. Kept true, so only the binding finding fires.
    world = read_json(run.world_model)
    _keep_the_count_true(run, world)
    write_json(run.world_model, world)

    findings = check_all(run)
    assert [(f.artifact, f.pointer) for f in findings] == [
        (run.world_model, "/capabilities/0/binding")
    ], [f.message for f in findings]
    assert "the run has no target pack" in findings[0].message

    run = build_toy_artifact_run(tmp_path / "broken-pack", upto="reconcile-seal")
    target = read_json(run.pack_target)
    target["artifact_types"]["summary"]["role"] = "middle"
    write_json(run.pack_target, target)
    manifest = read_json(run.manifest)
    manifest["pack"]["files"]["target.json"] = sha256_of(run.pack_target)
    write_json(run.manifest, manifest)

    findings = check_all(run)
    assert [(f.artifact, f.pointer) for f in findings] == [(run.pack_target, "")], [
        f.message for f in findings
    ]
    assert "role 'middle'" in findings[0].message


def test_exempt_has_a_label():
    """target-brief relabels each outcome kind for the target's owner, so a kind
    added to the schema needs a label too."""
    enum = _world_schema()["$defs"]["outcome_class"]["properties"]["kind"]["enum"]
    assert set(target_brief._OUTCOME_LABELS) == set(enum)


def _malformed_types(value):
    def edit(capability):
        capability["binding"] = {"kind": "artifact", "artifact_types": value}

    return edit


@pytest.mark.parametrize(
    "edit",
    [
        _malformed_types("item"),
        _malformed_types([5, None, ["item"]]),
        _bind({"kind": "artifact"}),
        _quiet_kind(["exempt"]),
    ],
    ids=["types-a-string", "types-not-strings", "no-types", "kind-a-list"],
)
def test_a_malformed_binding_is_layer_1s_finding_and_never_a_raise(tmp_path, edit):
    """check-refs may run before validate. A shape layer 1 rejects gives no
    finding here, and it never raises."""
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    world = read_json(run.world_model)
    edit(world["capabilities"][0])
    # A malformed binding is not drivable, so the sealed count is kept true.
    _keep_the_count_true(run, world)
    write_json(run.world_model, world)
    assert check_world_model(run) == []
