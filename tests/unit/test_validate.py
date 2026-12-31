import json
import os
from pathlib import Path

import pytest

from rubrica.artifacts import write_json
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.validate import (
    ARTIFACT_SCHEMAS,
    CONFIG_KINDS,
    HUMAN_RUN_KINDS,
    STAGE_ARTIFACTS,
    UnknownStage,
    schema_dir,
    validate_artifact,
    validate_stage,
)
from tests.builders import (
    minimal_adoptions,
    minimal_agents,
    minimal_artifact_task,
    minimal_audit,
    minimal_batches,
    minimal_calibration,
    minimal_capabilities_part,
    minimal_catalogue,
    minimal_claims,
    minimal_contradictions_part,
    minimal_coverage,
    minimal_dataset_annotations,
    minimal_dispositions_part,
    minimal_entities_part,
    minimal_expected,
    minimal_fix,
    minimal_gaps_part,
    minimal_goals_part,
    minimal_gold,
    minimal_interface,
    minimal_manifest,
    minimal_objective,
    minimal_outcomes_part,
    minimal_record_graph,
    minimal_replay,
    minimal_report,
    minimal_rules_verdict,
    minimal_rulings,
    minimal_scenarios,
    minimal_scenarios_part,
    minimal_score_part,
    minimal_seed,
    minimal_services_part,
    minimal_slices,
    minimal_subjects,
    minimal_suite_expected,
    minimal_triage,
    minimal_trial,
    minimal_trials,
    minimal_verdict,
    minimal_waivers,
    minimal_world_model,
)


def test_every_stage_has_an_artifact_mapping():
    from rubrica.paths import STAGES

    assert set(STAGE_ARTIFACTS) == set(STAGES)


def test_every_mapped_kind_has_a_registered_schema():
    mapped = {k for kinds in STAGE_ARTIFACTS.values() for k in kinds}
    assert mapped <= set(ARTIFACT_SCHEMAS)


def test_the_human_run_kinds_are_registered_and_belong_to_no_stage():
    """waivers.json and 07-rulings.json: a person writes each, through a command,
    inside a run. So no `validate --stage X` may hunt for one, and neither is a
    config kind, which is never joined into a run path."""
    mapped = {k for kinds in STAGE_ARTIFACTS.values() for k in kinds}
    assert {"waivers", "rulings"} == HUMAN_RUN_KINDS
    assert HUMAN_RUN_KINDS.issubset(ARTIFACT_SCHEMAS)
    assert HUMAN_RUN_KINDS.isdisjoint(mapped | CONFIG_KINDS)


def test_this_tasks_schemas_exist_on_disk():
    """Only the two schemas this task creates.

    The other six registered kinds arrive in Tasks 4 and 5; Task 5 adds the
    test that every registered kind has a file.
    """
    for kind in ("claims", "world-model"):
        assert (schema_dir() / ARTIFACT_SCHEMAS[kind]).is_file(), kind


def test_the_schemas_live_inside_the_package_so_a_wheel_can_validate():
    """schema_dir() must resolve beside validate.py, not at the repo root.

    Walking up to the repository root only ever worked for the editable
    install make setup performs; in a wheel it resolved to a nonexistent
    path, so an installed copy silently could not validate anything.
    """
    import rubrica

    package_root = Path(rubrica.__file__).resolve().parent
    assert schema_dir() == package_root / "schema"
    assert schema_dir().is_dir()


def test_the_schema_directory_env_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(tmp_path))
    assert schema_dir() == tmp_path


# Every registered artifact kind -> the builder for its minimal valid payload.
# Keyed off ARTIFACT_SCHEMAS below, so registering a kind without adding its
# builder here fails loudly rather than silently skipping it.
MINIMAL_BUILDERS = {
    "catalogue": minimal_catalogue,
    "triage": minimal_triage,
    "subjects": minimal_subjects,
    "contradictions-part": minimal_contradictions_part,
    "capabilities-part": minimal_capabilities_part,
    "outcomes-part": minimal_outcomes_part,
    "entities-part": minimal_entities_part,
    "goals-part": minimal_goals_part,
    "gaps-part": minimal_gaps_part,
    "services-part": minimal_services_part,
    "interface": minimal_interface,
    "batches": minimal_batches,
    "scenarios-part": minimal_scenarios_part,
    "score-part": minimal_score_part,
    "slices": minimal_slices,
    "objective": minimal_objective,
    "dispositions-part": minimal_dispositions_part,
    "audit": minimal_audit,
    "adoptions": minimal_adoptions,
    "manifest": minimal_manifest,
    "claims": minimal_claims,
    "world-model": minimal_world_model,
    "scenarios": minimal_scenarios,
    "coverage": minimal_coverage,
    "seed": minimal_seed,
    "expected": minimal_expected,
    "verdict": minimal_verdict,
    "suite-expected": minimal_suite_expected,
    "report": minimal_report,
    "agents": minimal_agents,
    "gold": minimal_gold,
    "waivers": minimal_waivers,
    "calibration": minimal_calibration,
    "artifact-task": minimal_artifact_task,
    "reference": minimal_record_graph,
    "dataset-annotations": minimal_dataset_annotations,
    "replay": minimal_replay,
    "trial": minimal_trial,
    "trials": minimal_trials,
    "rulings": minimal_rulings,
    "fix": minimal_fix,
}


def test_every_registered_kind_has_a_minimal_builder():
    assert set(MINIMAL_BUILDERS) == set(ARTIFACT_SCHEMAS)


@pytest.mark.parametrize("kind", sorted(ARTIFACT_SCHEMAS))
def test_the_minimal_payload_for_every_kind_is_valid(tmp_path, kind):
    """The other half of the closed-world check below: the baseline is clean,
    so a finding there can only come from the key the next test adds."""
    path = tmp_path / f"{kind}.json"
    write_json(path, MINIMAL_BUILDERS[kind]())
    assert validate_artifact(path, kind) == []


# The one artifact whose root is deliberately open, and the reason the check
# below excludes it rather than being weakened for everybody. `interface` is an
# OpenAPI document: its top-level vocabulary is OpenAPI's, not ours, so
# `components` or `servers` appearing there is a later step adding a key the
# format already defines rather than a stage inventing contract. What this
# project *does* own inside that document -- its `x-rubrica` provenance block,
# and each path item, where a second HTTP method would be a synthesis defect --
# is closed, and test_the_interface_document_closes_the_blocks_this_project_owns
# below is what holds that half, so the property is moved rather than dropped.
#
# `reference` is the second: a record graph's root is open in the artifact
# verifier, which reads only the keys it knows, so a parser may add keys of its
# own. Its `contract` is closed, and
# test_the_reference_graph_is_open_at_the_root_and_checks_its_contract holds that.
OPEN_ROOT_KINDS = frozenset({"interface", "reference"})


@pytest.mark.parametrize("kind", sorted(set(ARTIFACT_SCHEMAS) - OPEN_ROOT_KINDS))
def test_an_unknown_top_level_key_is_rejected_for_every_kind(tmp_path, kind):
    """additionalProperties: false at every artifact root, not just one.

    A stage that invents a top-level field is inventing contract, and a
    downstream reader that does not know the field would silently ignore it.
    """
    path = tmp_path / f"{kind}.json"
    write_json(path, MINIMAL_BUILDERS[kind](surprise_key=1))
    findings = validate_artifact(path, kind)
    assert findings, f"{kind} accepted an unknown top-level key"
    assert any("surprise_key" in f.message for f in findings), [f.message for f in findings]


def test_the_interface_document_closes_the_blocks_this_project_owns(tmp_path):
    """The open root above, bounded: open at the top, closed where we own it.

    Both halves are asserted, because the open root is only defensible if the
    parts that are ours are shut. A second HTTP method on a path is a synthesis
    defect -- the carrier convention is one `post` per tool -- and an
    unrecognised key inside `x-rubrica` is a stage inventing provenance.
    """
    # The exemption is pinned here rather than left implicit: this test is
    # hand-written for `interface` and not parameterised, so another kind added
    # to OPEN_ROOT_KINDS would silently lose the closed-root property with
    # nothing going red. Extending the exemption forces whoever does it to write
    # the replacement too; `reference` has its own, after this test.
    # `sorted(...)` rather than `== frozenset({...})`: ruff SIM300 reads an
    # ALL_CAPS name as the constant and calls that form a Yoda condition. Same
    # predicate -- two sets are equal exactly when their sorted lists are.
    assert sorted(OPEN_ROOT_KINDS) == ["interface", "reference"]

    path = tmp_path / "interface.json"

    # Open at the root: an OpenAPI key we do not model is carried, not rejected.
    write_json(path, minimal_interface(servers=[{"url": "https://example.invalid"}]))
    assert validate_artifact(path, "interface") == []

    payload = minimal_interface()
    payload["paths"]["/query_aap2"]["get"] = {"operationId": "query_aap2"}
    write_json(path, payload)
    findings = validate_artifact(path, "interface")
    assert findings, "a second HTTP method on a path item must be rejected"
    # The QUOTED form, and the pointer beside it. A bare `"get" in f.message` is
    # the substring-of-message shape CLAUDE.md names: the word "target" contains
    # "get", so any future finding mentioning a target would satisfy it for the
    # wrong reason. The pointer also pins _pointer's RFC 6901 escaping -- an
    # interface document's path keys all begin with `/`, so `/paths//query_aap2`
    # would be indistinguishable from a property named "" followed by one named
    # "query_aap2".
    assert any("'get'" in f.message for f in findings), [f.message for f in findings]
    assert [f.pointer for f in findings] == ["/paths/~1query_aap2"], [f.pointer for f in findings]

    payload = minimal_interface()
    payload["x-rubrica"]["surprise_key"] = 1
    write_json(path, payload)
    findings = validate_artifact(path, "interface")
    assert findings, "x-rubrica accepted an unknown key"
    assert any("surprise_key" in f.message for f in findings), [f.message for f in findings]


def test_the_reference_graph_is_open_at_the_root_and_checks_its_contract(tmp_path):
    """The open root of `reference`, bounded. A key the verifier does not read is
    carried; a wrong contract and a missing key the verifier reads are refused.
    Every rule below the root is the verifier's (va.graph_problems), which
    check-refs runs with the run's target pack."""
    path = tmp_path / "reference_a.json"
    write_json(path, minimal_record_graph(parser="toy 0.1"))
    assert validate_artifact(path, "reference") == []

    write_json(path, minimal_record_graph(contract="rubrica-artifact/v1"))
    assert [f.pointer for f in validate_artifact(path, "reference")] == ["/contract"]

    graph = minimal_record_graph()
    del graph["complete"]
    write_json(path, graph)
    findings = validate_artifact(path, "reference")
    assert [f.pointer for f in findings] == [""]
    assert "'complete'" in findings[0].message


def test_the_artifact_task_root_is_closed_and_checks_its_contract(tmp_path):
    path = tmp_path / "task.json"
    write_json(path, minimal_artifact_task(contract="rubrica-graph/v1"))
    assert [f.pointer for f in validate_artifact(path, "artifact-task")] == ["/contract"]

    # `vocabulary` may be left out, as the verifier reads a missing one as {}.
    task = minimal_artifact_task()
    del task["vocabulary"]
    write_json(path, task)
    assert validate_artifact(path, "artifact-task") == []


def test_instance_paths_split_by_the_task_file(tmp_path):
    """An instance with task.json is an artifact instance: its task and its two
    references are listed, and its expected.json is not. Every other instance
    is listed for expected.json as before, so the artifact instance no longer
    fails `validate --stage instantiate` for lacking one."""
    from rubrica.validate import _artifact_paths

    run = RunPaths(tmp_path)
    write_json(run.seed("scn-tool"), minimal_seed())
    write_json(run.expected("scn-tool"), minimal_expected())
    write_json(run.seed("scn-art"), minimal_seed())
    write_json(run.artifact_task("scn-art"), minimal_artifact_task())
    assert _artifact_paths(run, "seed") == [run.seed("scn-art"), run.seed("scn-tool")]
    assert _artifact_paths(run, "expected") == [run.expected("scn-tool")]
    assert _artifact_paths(run, "artifact-task") == [run.artifact_task("scn-art")]
    # Listed though absent, so validate_artifact names the missing reference.
    assert _artifact_paths(run, "reference") == [
        run.reference_a("scn-art"),
        run.reference_b("scn-art"),
    ]
    findings = validate_artifact(run.reference_a("scn-art"), "reference")
    assert "missing artifact" in findings[0].message
    assert validate_stage(run, "instantiate") == []


def test_minimal_claims_is_valid(tmp_path):
    path = tmp_path / "c.json"
    write_json(path, minimal_claims())
    assert validate_artifact(path, "claims") == []


def test_minimal_world_model_is_valid(tmp_path):
    path = tmp_path / "wm.json"
    write_json(path, minimal_world_model())
    assert validate_artifact(path, "world-model") == []


def test_the_world_model_carries_services_optionally_and_still_checks_them(tmp_path):
    """`services` is optional, and the optional key is the one that needs a test.

    Optional because a target declaring no tools has nothing to say, and because
    both committed live recordings predate the key -- requiring it would
    invalidate the only behavioural evidence the refusal conditions have and
    oblige a paid re-record. The consequence is that minimal_world_model omits
    it, so nothing else follows `#/$defs/service`: jsonschema resolves a $ref
    only when the instance reaches it, so an unresolvable one would sit here
    unnoticed for as long as every tested world model left the key out. Both
    directions, because "accepted" alone would also be true of a key nothing
    constrains.
    """
    path = tmp_path / "wm.json"
    services = minimal_services_part()["services"]
    write_json(path, minimal_world_model(services=services))
    assert validate_artifact(path, "world-model") == []

    del services[0]["signals"]
    write_json(path, minimal_world_model(services=services))
    findings = validate_artifact(path, "world-model")
    assert findings, "a service with no signals must be rejected"
    assert any("signals" in f.message for f in findings), [f.message for f in findings]


@pytest.mark.parametrize(
    "hop_unit,valid", [("tool_calls", True), ("rules", True), ("hops", False), (None, False)]
)
def test_a_goal_hop_unit_is_tool_calls_or_rules(tmp_path, hop_unit, valid):
    """Optional, so every goal written before it still validates: minimal_world_model's
    goal has none. Present, it names what the goal's hop depths count."""
    world = minimal_world_model()
    world["goals"][0]["hop_unit"] = hop_unit
    path = tmp_path / "wm.json"
    write_json(path, world)
    findings = validate_artifact(path, "world-model")
    if valid:
        assert findings == []
    else:
        assert [f.pointer for f in findings] == ["/goals/0/hop_unit"], findings


def test_an_outcome_class_may_be_exempt(tmp_path):
    """Layer 1 accepts `exempt` on any capability; check-refs holds it to an
    artifact-bound one, because only check-refs reads the binding beside it."""
    world = minimal_world_model()
    world["capabilities"][0]["outcome_classes"][0]["kind"] = "exempt"
    path = tmp_path / "wm.json"
    write_json(path, world)
    assert validate_artifact(path, "world-model") == []


def test_claim_without_evidence_is_rejected(tmp_path):
    payload = minimal_claims()
    payload["claims"][0]["evidence"] = []
    path = tmp_path / "c.json"
    write_json(path, payload)
    findings = validate_artifact(path, "claims")
    assert findings
    assert findings[0].layer == "schema"
    assert findings[0].pointer == "/claims/0/evidence"


def test_a_tool_claim_carrying_its_input_schema_validates(tmp_path):
    """The seventh kind, and the payload the whole design rests on reaching synthesis.

    `payload` is `{"type": "object"}` in claims-0.1.json -- free-form on purpose,
    because a tool's input schema is whatever the target declared. So this asserts
    the *kind* is admitted and that a nested schema survives the round trip; the
    shape of the schema itself is not layer 1's business.
    """
    path = tmp_path / "01-claims" / "api-json.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps(
            {
                "schema_version": "0.1",
                "artifact_id": "api-json",
                "claims": [
                    {
                        "id": "clm-api-010",
                        "kind": "tool",
                        "statement": "query_tickets is the only tool the target declares",
                        "payload": {
                            "type": "object",
                            "required": ["action"],
                            "properties": {"action": {"type": "string"}},
                        },
                        "evidence": [
                            {"artifact_id": "api-json", "locator": "#/tools/0/input_schema"}
                        ],
                        "confidence": "high",
                        "derivation": "stated",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert validate_artifact(path, "claims") == []


def test_traversal_shaped_id_is_rejected_by_the_schema(tmp_path):
    payload = minimal_claims()
    payload["claims"][0]["id"] = "../../etc/passwd"
    path = tmp_path / "c.json"
    write_json(path, payload)
    assert any(f.pointer == "/claims/0/id" for f in validate_artifact(path, "claims"))


def test_wrong_schema_version_is_rejected(tmp_path):
    path = tmp_path / "c.json"
    write_json(path, minimal_claims(schema_version="0.2"))
    assert any(f.pointer == "/schema_version" for f in validate_artifact(path, "claims"))


def test_unknown_top_level_key_is_rejected(tmp_path):
    path = tmp_path / "c.json"
    write_json(path, minimal_claims(surprise=1))
    assert validate_artifact(path, "claims")


def test_structured_machine_invariant_is_valid(tmp_path):
    payload = minimal_world_model()
    payload["entities"][0]["invariants"] = [
        {
            "id": "inv-event-count",
            "statement": "event_count equals the number of matching job_events",
            "machine": {
                "form": "count",
                "collection": "jobs",
                "field": "event_count",
                "of": "job_events",
                "local_key": "job_id",
                "foreign_key": "job_id",
            },
            # $defs/invariant has required `claims` since the read-coverage
            # variance (docs/design/findings.md) was closed. The one id
            # minimal_claims declares: this test is about the `machine` form
            # validating, so the rest of the invariant is the minimum the schema
            # accepts rather than anything the test asserts on.
            "claims": ["clm-001"],
        }
    ]
    path = tmp_path / "wm.json"
    write_json(path, payload)
    assert validate_artifact(path, "world-model") == []


def test_machine_invariant_with_an_unknown_form_is_rejected(tmp_path):
    payload = minimal_world_model()
    payload["entities"][0]["invariants"] = [
        {"id": "inv-1", "statement": "s", "machine": {"form": "regex", "pattern": ".*"}}
    ]
    path = tmp_path / "wm.json"
    write_json(path, payload)
    assert validate_artifact(path, "world-model")


def test_machine_compare_needs_exactly_one_of_field_or_literal(tmp_path):
    payload = minimal_world_model()
    payload["entities"][0]["invariants"] = [
        {
            "id": "inv-1",
            "statement": "s",
            "machine": {
                "form": "compare",
                "collection": "jobs",
                "left": "log_trimmed_size",
                "op": "<=",
                "right": {"field": "log_original_size", "literal": 0},
            },
        }
    ]
    path = tmp_path / "wm.json"
    write_json(path, payload)
    assert validate_artifact(path, "world-model")


def test_invariant_with_both_machine_and_prose_is_rejected(tmp_path):
    payload = minimal_world_model()
    payload["entities"][0]["invariants"] = [
        {
            "id": "inv-1",
            "statement": "both",
            "machine": {"form": "unique", "collection": "jobs", "field": "job_id"},
            "prose": "also prose",
        }
    ]
    path = tmp_path / "wm.json"
    write_json(path, payload)
    assert validate_artifact(path, "world-model")


def test_invariant_with_neither_machine_nor_prose_is_rejected(tmp_path):
    payload = minimal_world_model()
    payload["entities"][0]["invariants"] = [{"id": "inv-1", "statement": "neither"}]
    path = tmp_path / "wm.json"
    write_json(path, payload)
    assert validate_artifact(path, "world-model")


def test_gap_must_name_what_it_blocks(tmp_path):
    payload = minimal_world_model()
    payload["gaps"] = [
        {
            "id": "gap-1",
            "subject": "error semantics",
            "unknown": "what happens on an unknown controller",
            "why_it_matters": "cannot build not_found scenarios",
            "blocks": [],
        }
    ]
    path = tmp_path / "wm.json"
    write_json(path, payload)
    assert any(f.pointer == "/gaps/0/blocks" for f in validate_artifact(path, "world-model"))


def test_missing_artifact_is_reported_not_raised(tmp_path):
    findings = validate_artifact(tmp_path / "absent.json", "claims")
    assert len(findings) == 1
    assert "missing artifact" in findings[0].message


def test_malformed_artifact_is_reported_not_raised(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{oops", encoding="utf-8")
    findings = validate_artifact(path, "claims")
    assert len(findings) == 1
    assert "malformed JSON" in findings[0].message


def test_validate_stage_walks_every_claims_file(tmp_path):
    run = RunPaths(tmp_path)
    write_json(run.claims("good"), minimal_claims(artifact_id="good"))
    bad = minimal_claims(artifact_id="bad")
    bad["claims"][0]["confidence"] = "certain"
    write_json(run.claims("bad"), bad)
    findings = validate_stage(run, "extract")
    assert len(findings) == 1
    assert findings[0].artifact == run.claims("bad")


def test_validate_stage_walks_every_disposition_part(tmp_path):
    """Same shape as extract's claims check above, one directory over: a
    triage-rule dispatch's own `invokes = ["validate"]` runs `rubrica validate
    --stage triage-rule`, which has to resolve `dispositions-part` to
    `00-dispositions/*.json` or that gate cannot run at all."""
    run = RunPaths(tmp_path)
    write_json(run.disposition_part("s01"), minimal_dispositions_part(slice_id="s01"))
    bad = minimal_dispositions_part(slice_id="s02")
    bad["dispositions"][0]["authority"] = "not-a-real-authority"
    write_json(run.disposition_part("s02"), bad)
    findings = validate_stage(run, "triage-rule")
    # Every finding names the bad part and none names the good one -- which is the
    # claim here, deliberately asserted as a set of artifacts rather than as a
    # count. The count is a property of the sample defect, not of the walk:
    # `not-a-real-authority` violates two enums at once now that
    # dispositions-part-0.1.json overlays the shared $def's authority set with the
    # single value a fan-out member may sign, and a count assertion made this test
    # fail for a reason that had nothing to do with walking the directory.
    assert {f.artifact for f in findings} == {run.disposition_part("s02")}


def test_validate_stage_reports_a_stage_that_produced_nothing(tmp_path):
    findings = validate_stage(RunPaths(tmp_path), "reconcile-seal")
    assert len(findings) == 1
    assert "produced no world-model artifact" in findings[0].message


@pytest.mark.parametrize("stage", sorted(STAGE_ARTIFACTS))
def test_every_stage_reports_findings_without_raising_on_a_bare_run(stage, tmp_path):
    """Systemic guard against a missing `_artifact_paths` branch.

    Two artifact kinds have now shipped with no matching branch in
    `_artifact_paths` -- `dispositions-part` (fixed before this test existed)
    and `objective` (fixed alongside this test). Both failures had the same
    shape: `validate_stage` calls `_artifact_paths(run, kind)`, which falls
    through to `raise KeyError(f"unknown artifact kind {kind!r}")` -- an
    exception `validate_stage` does not catch, so it escapes past the
    findings-or-clean contract this module exists to hold. A member whose own
    `invokes = ["validate"]` step hits this does not get a repairable finding
    naming its own artifact; it gets a raw crash that, wrapped by whatever
    dispatched it, can surface as a fabricated finding blaming the run for a
    defect that lives here instead.

    A bare run -- no artifacts written at all -- is deliberately the
    strictest input: every kind's `_artifact_paths` branch must both exist
    and return cleanly (typically `[]` or a path list) rather than raise, so
    `validate_stage` can turn "nothing produced" into an honest finding
    instead of an unhandled exception. The next kind added to
    `STAGE_ARTIFACTS` without a matching branch fails here, by the stage's
    own name, rather than three stages later as a mystery crash.
    """
    findings = validate_stage(RunPaths(tmp_path), stage)
    assert isinstance(findings, list)
    assert findings, f"stage {stage!r} reported nothing at all for a bare run"


def test_validate_stage_rejects_an_unknown_stage(tmp_path):
    with pytest.raises(UnknownStage):
        validate_stage(RunPaths(tmp_path), "reconsile")


def test_every_stage_now_has_a_real_gate(tmp_path):
    """Placeholder behaviour this task removes: every stage used to map to
    () and pass trivially. emit and smoke are the last two stages that did,
    and an empty run now fails both -- exit 0 here would tell the
    orchestrator that an empty suite, or a run with no report, was a
    success.
    """
    run = RunPaths(tmp_path)
    assert validate_stage(run, "emit") != []
    assert validate_stage(run, "smoke") != []


def test_validate_stage_does_not_raise_on_an_unsafe_instance_directory(tmp_path):
    """_artifact_paths simply never sees an unsafe name any more.

    It builds seed/expected paths from scenario_ids_with_instances(), which
    now excludes them; refs.check_instances reports them instead. Previously
    the join raised UnsafeSegment out of validate_stage.
    """
    from tests.builders import minimal_expected, minimal_seed

    run = RunPaths(tmp_path)
    write_json(run.seed("scn-001"), minimal_seed())
    write_json(run.expected("scn-001"), minimal_expected())
    (run.instances_dir / "scn 001").mkdir(parents=True, exist_ok=True)
    assert validate_stage(run, "instantiate") == []


def test_the_emit_stage_reports_a_run_that_produced_no_package(tmp_path):
    """Exit 0 here would tell the orchestrator an empty suite was a success.

    emit has two outputs, and a run with neither owes both: one finding for each,
    on the run folder.
    """
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_stage

    run = RunPaths(tmp_path)
    run.root.mkdir(parents=True, exist_ok=True)
    assert [(f.artifact, f.message) for f in validate_stage(run, "emit")] == [
        (run.root, "stage 'emit' produced no suite-expected artifact"),
        (run.root, "stage 'emit' produced no dataset-annotations artifact"),
    ]


def test_the_smoke_stage_reports_a_run_with_no_report(tmp_path):
    """smoke has two outputs, as emit has: the report on the Harbor packages and
    the replay of the dataset. A run with neither owes both."""
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_stage

    run = RunPaths(tmp_path)
    run.root.mkdir(parents=True, exist_ok=True)
    assert [(f.artifact, f.message) for f in validate_stage(run, "smoke")] == [
        (run.root, "stage 'smoke' produced no report artifact"),
        (run.root, "stage 'smoke' produced no replay artifact"),
    ]


def test_the_smoke_stage_gates_its_four_kinds():
    assert STAGE_ARTIFACTS["smoke"] == ("report", "replay", "trials", "trial")


def _smoke_inputs(run: RunPaths, *, packages: bool, cases: bool) -> None:
    """Give the run a Harbor package under 06-suite/, a case under 06-dataset/, or both."""
    if packages:
        (run.suite_dir / "scn-001").mkdir(parents=True)
    if cases:
        (run.dataset_cases_dir / "scn-002").mkdir(parents=True)


@pytest.mark.parametrize("present", ["report", "replay"])
def test_a_run_with_one_kind_of_output_owes_only_its_smoke_artifact(tmp_path, present):
    """A tool run has only packages, and owes no replay; an artifact run has only cases,
    and owes no report."""
    from rubrica.validate import _owes_none
    from tests.builders import minimal_replay, minimal_report

    run = RunPaths(tmp_path)
    _smoke_inputs(run, packages=present == "report", cases=present == "replay")
    if present == "report":
        write_json(run.report, minimal_report())
    else:
        write_json(run.replay_report, minimal_replay())
    other = "replay" if present == "report" else "report"
    assert _owes_none(run, other) is True
    assert _owes_none(run, present) is False
    assert validate_stage(run, "smoke") == []


def test_validate_owes_the_replay_on_a_mixed_run_that_has_only_a_report(tmp_path):
    """A run with both packages and cases owes both smoke outputs. Measured before: a
    report alone made the run owe no replay, so the gate was clean."""
    from tests.builders import minimal_report

    run = RunPaths(tmp_path)
    _smoke_inputs(run, packages=True, cases=True)
    write_json(run.report, minimal_report())
    assert [(f.artifact, f.message) for f in validate_stage(run, "smoke")] == [
        (run.root, "stage 'smoke' produced no replay artifact")
    ]


def test_validate_owes_the_report_on_a_mixed_run_that_has_only_a_replay(tmp_path):
    """The other half: smoke ran the dataset only, as it does without --agents."""
    from tests.builders import minimal_replay

    run = RunPaths(tmp_path)
    _smoke_inputs(run, packages=True, cases=True)
    write_json(run.replay_report, minimal_replay())
    assert [(f.artifact, f.message) for f in validate_stage(run, "smoke")] == [
        (run.root, "stage 'smoke' produced no report artifact")
    ]


def _scored_trials_run(tmp_path) -> RunPaths:
    """The toy trials run with the three trials of test_trials, imported and scored."""
    from rubrica.cli import main
    from tests.harness_run import build_toy_trials_run
    from tests.unit.test_trials import _three_trials

    run = build_toy_trials_run(tmp_path / "runs")
    harness = tmp_path / "harness"
    harness.mkdir()
    _three_trials(run, harness)
    assert main(["smoke", "--run", str(run.root), "--runs", str(harness)]) == 0
    return run


def test_validate_stage_smoke_on_a_dataset_only_run_with_trials_is_clean(tmp_path, capsys):
    from rubrica.cli import main
    from rubrica.validate import _artifact_paths
    from tests.toy_artifact import ARTIFACT_SIDS

    plan, quiet = ARTIFACT_SIDS
    run = _scored_trials_run(tmp_path)
    assert _artifact_paths(run, "trials") == [run.trials_report]
    assert _artifact_paths(run, "trial") == [
        run.trial("t1", plan),
        run.trial("t1", quiet),
        run.trial("t2", plan),
        run.trial("t3", plan),
    ]
    assert validate_stage(run, "smoke") == []
    capsys.readouterr()
    assert main(["validate", "--run", str(run.root), "--stage", "smoke"]) == 0
    assert capsys.readouterr().out == ""


def test_validate_stage_smoke_holds_each_trial_json_to_its_schema(tmp_path):
    from tests.toy_artifact import ARTIFACT_SIDS

    run = _scored_trials_run(tmp_path)
    path = run.trial("t2", ARTIFACT_SIDS[0])
    write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "exit_code": "zero"})
    assert [(f.artifact, f.pointer) for f in validate_stage(run, "smoke")] == [(path, "/exit_code")]


def test_validate_owes_trials_only_when_a_trial_is_stored(tmp_path):
    """A run owes 07-trials.json once a trial is stored under 07-trials/, and not before."""
    from rubrica.harness_runs import plan_import, write_import
    from rubrica.validate import _owes_none
    from tests.harness_run import build_toy_trials_run
    from tests.toy_artifact import ARTIFACT_SIDS
    from tests.unit.test_trials import _reference_a, _write

    run = build_toy_trials_run(tmp_path / "runs")
    assert run.stored_trials() == []
    assert (_owes_none(run, "trials"), _owes_none(run, "trial")) == (True, True)
    assert validate_stage(run, "smoke") == []
    harness = tmp_path / "harness"
    harness.mkdir()
    _write(run, harness, "t1", {ARTIFACT_SIDS[0]: _reference_a(run)})
    # Imported, and not scored: no 07-trials.json yet.
    write_import(run, plan_import(run, [harness]))
    assert not run.trials_report.exists()
    assert (_owes_none(run, "trials"), _owes_none(run, "trial")) == (False, False)
    assert [(f.artifact, f.message) for f in validate_stage(run, "smoke")] == [
        (run.root, "stage 'smoke' produced no trials artifact")
    ]


def test_an_emitted_contract_validates(tmp_path):
    from rubrica.artifacts import write_json
    from rubrica.validate import validate_artifact
    from tests.builders import minimal_suite_expected

    path = tmp_path / "expected.json"
    write_json(path, minimal_suite_expected())
    assert validate_artifact(path, "suite-expected") == []


def test_a_contract_with_the_wrong_contract_string_is_rejected(tmp_path):
    from rubrica.artifacts import write_json
    from rubrica.validate import validate_artifact
    from tests.builders import minimal_suite_expected

    path = tmp_path / "expected.json"
    write_json(path, minimal_suite_expected(contract="bench/v2"))
    assert validate_artifact(path, "suite-expected") != []


def test_a_data_assertion_carrying_a_tool_is_rejected(tmp_path):
    """The two assertion shapes must stay distinguishable in the emitted file."""
    from rubrica.artifacts import write_json
    from rubrica.validate import validate_artifact
    from tests.builders import minimal_suite_expected

    payload = minimal_suite_expected()
    payload["assertions"][0]["tool"] = "query_aap2"
    path = tmp_path / "expected.json"
    write_json(path, payload)
    assert validate_artifact(path, "suite-expected") != []


def test_a_trajectory_assertion_without_a_tool_is_rejected(tmp_path):
    from rubrica.artifacts import write_json
    from rubrica.validate import validate_artifact
    from tests.builders import minimal_suite_expected

    payload = minimal_suite_expected()
    del payload["assertions"][1]["tool"]
    path = tmp_path / "expected.json"
    write_json(path, payload)
    assert validate_artifact(path, "suite-expected") != []


def test_weights_other_than_verifys_defaults_are_rejected(tmp_path):
    """Authoring-time backstop for verify.py's runtime refusal.

    verify.py exits 2 without writing a reward when a contract's weights do
    not sum to 1.0. emit only ever writes verify.DEFAULT_WEIGHTS, so the
    schema pins those exact constants with const -- JSON Schema has no sum
    constraint -- catching the defect at validate time instead of at score
    time.
    """
    from rubrica.artifacts import write_json
    from rubrica.validate import validate_artifact
    from tests.builders import minimal_suite_expected

    payload = minimal_suite_expected()
    payload["weights"] = {"assertions": 0.5, "trajectory": 0.5}
    path = tmp_path / "expected.json"
    write_json(path, payload)
    assert validate_artifact(path, "suite-expected") != []


def test_a_minimal_report_validates(tmp_path):
    from rubrica.artifacts import write_json
    from rubrica.validate import validate_artifact
    from tests.builders import minimal_report

    path = tmp_path / "07-report.json"
    write_json(path, minimal_report())
    assert validate_artifact(path, "report") == []


def test_an_unscored_result_need_not_carry_a_reward(tmp_path):
    """Unscoreable is not zero: verify.py refuses rather than reporting 0.0."""
    from rubrica.artifacts import write_json
    from rubrica.validate import validate_artifact
    from tests.builders import minimal_report

    payload = minimal_report()
    payload["tasks"][0]["results"][0] = {"role": "oracle", "scored": False}
    path = tmp_path / "07-report.json"
    write_json(path, payload)
    assert validate_artifact(path, "report") == []


def test_a_scored_result_must_carry_a_reward(tmp_path):
    from rubrica.artifacts import write_json
    from rubrica.validate import validate_artifact
    from tests.builders import minimal_report

    payload = minimal_report()
    payload["tasks"][0]["results"][0] = {"role": "oracle", "scored": True}
    path = tmp_path / "07-report.json"
    write_json(path, payload)
    assert validate_artifact(path, "report") != []


def test_a_report_over_no_tasks_is_rejected(tmp_path):
    """The "passes trivially" defect the emit and smoke gates exist to remove.

    tasks: [] with verdict: "healthy" validated clean and `validate --stage
    smoke` reported success -- a green smoke gate over a suite nobody ran.
    """
    from rubrica.artifacts import write_json
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_artifact, validate_stage
    from tests.builders import minimal_report

    payload = minimal_report(
        tasks=[],
        summary={
            "mean_reward_by_role": {},
            "all_pass_tasks": 0,
            "all_fail_tasks": 0,
            "oracle_failures": 0,
            "unscoreable": 0,
        },
    )
    run = RunPaths(tmp_path)
    write_json(run.report, payload)
    findings = validate_artifact(run.report, "report")
    assert findings
    assert any(f.pointer == "/tasks" for f in findings), [f.pointer for f in findings]
    assert validate_stage(run, "smoke") != [], "the smoke gate must not pass over no tasks"


# -- score-seal's two coverage artifacts ------------------------------------
# The "coverage" kind is score-seal's gate, not score's: score writes only the
# rulings, the holes and the verdict, and the matrices and the report around them
# are the seal's arithmetic.
def test_the_score_seal_reports_a_coverage_directory_with_no_latest(tmp_path):
    """Every coverage check added in Tasks 2 and 4 was bypassable without this.

    _artifact_paths globbed 03-coverage/*.json, so round-1.json alone satisfied
    the gate -- while refs.check_limits and refs.check_coverage both read
    coverage_latest and return [] when it is absent. A score-seal that wrote the
    round file and forgot the pointer passed both gates with every coverage
    check skipped.
    """
    from rubrica.artifacts import write_json
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_stage
    from tests.builders import minimal_coverage

    run = RunPaths(tmp_path)
    write_json(run.coverage_round(1), minimal_coverage())
    assert not run.coverage_latest.exists()

    findings = validate_stage(run, "score-seal")

    assert len(findings) == 1, [str(f) for f in findings]
    assert findings[0].artifact == run.coverage_latest
    assert "missing artifact" in findings[0].message


def test_the_score_seal_still_validates_the_round_files(tmp_path):
    """Requiring latest.json must not stop the round files being checked."""
    from rubrica.artifacts import write_json
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_stage
    from tests.builders import minimal_coverage

    run = RunPaths(tmp_path)
    write_json(run.coverage_latest, minimal_coverage())
    write_json(run.coverage_round(1), minimal_coverage(schema_version="0.9"))

    findings = validate_stage(run, "score-seal")

    assert len(findings) == 1, [str(f) for f in findings]
    assert findings[0].artifact == run.coverage_round(1)


def test_the_score_seal_is_clean_with_latest_and_its_rounds(tmp_path):
    from rubrica.artifacts import write_json
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_stage
    from tests.builders import minimal_coverage

    run = RunPaths(tmp_path)
    write_json(run.coverage_latest, minimal_coverage())
    write_json(run.coverage_round(1), minimal_coverage())
    assert validate_stage(run, "score-seal") == []


def test_the_score_seal_reports_a_run_with_no_coverage_directory(tmp_path):
    """No 03-coverage/ at all is still "produced no coverage artifact"."""
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_stage

    run = RunPaths(tmp_path)
    run.root.mkdir(parents=True, exist_ok=True)
    findings = validate_stage(run, "score-seal")
    assert len(findings) == 1
    assert "produced no coverage artifact" in findings[0].message


def test_manifest_stage_efforts_tracks_a_schema_override(tmp_path, monkeypatch):
    """Reads the *active* schema directory, so RUBRICA_SCHEMA_DIR moves it.

    Without this the caching could be hiding a read that happens once against
    the shipped schema and never again -- which would make the "no second copy"
    claim false in exactly the case a candidate schema is being tried.

    No cache_clear() here: the cache is keyed on schema_dir() (same pattern
    _validator_for uses for the same reason), so the override takes effect on
    the very next call with no teardown discipline required to make this test
    meaningful. An earlier version of this test called manifest_stage_efforts
    .cache_clear() before and after -- that only worked because the function
    was cached on zero arguments back then, and it is gone now that the public
    function is not the cached one.
    """
    from rubrica.artifacts import read_json
    from rubrica.validate import ARTIFACT_SCHEMAS, manifest_stage_efforts, schema_dir

    original = read_json(schema_dir() / ARTIFACT_SCHEMAS["manifest"])
    original["properties"]["stages"]["additionalProperties"]["properties"]["effort"]["enum"] = [
        "low",
        "ludicrous",
    ]
    write_json(tmp_path / ARTIFACT_SCHEMAS["manifest"], original)
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(tmp_path))
    assert manifest_stage_efforts() == ("low", "ludicrous")


def test_catalogue_candidate_kinds_is_the_catalogue_schemas_own_enum():
    """`triage-slices --defer-kind` takes its argparse choices from this, so the
    CLI cannot accept a kind the schema will reject.

    Asserted against the enum read from the schema on disk rather than a
    hand-typed tuple: a literal here would *be* the second copy of the enum this
    function exists to remove, and it would pass just as happily if the function
    returned a stale list.

    Read from the **catalogue** schema, which is the point of the function's name:
    `--defer-kind` selects catalogue candidates, so the enum that matters is the
    one validating the `kind` each candidate carries. triage-0.1.json restates that
    enum for its projection fields; the two are byte-identical today, which is
    exactly why this test names its file explicitly -- against the restatement it
    would pass either way and prove nothing.
    """
    from rubrica.artifacts import read_json
    from rubrica.validate import ARTIFACT_SCHEMAS, catalogue_candidate_kinds, schema_dir

    schema = read_json(schema_dir() / ARTIFACT_SCHEMAS["catalogue"])
    assert catalogue_candidate_kinds() == tuple(schema["$defs"]["kind"]["enum"])
    # Order too, not just membership: argparse renders choices in the order it is
    # given them, and a set comparison would let the help text reshuffle silently.
    assert list(catalogue_candidate_kinds()) == schema["$defs"]["kind"]["enum"]


def test_catalogue_candidate_kinds_tracks_a_schema_override(tmp_path, monkeypatch):
    """The cache-key behaviour its docstring claims, measured.

    Same argument as manifest_stage_efforts' override test above: without this,
    the caching could be hiding a read that happens once against the shipped
    schema and never again -- and the sentinel below is a kind no shipped
    catalogue can carry, so it can only have come from the override.

    It also pins *which* schema is read, in the one direction that can tell the two
    copies apart: only catalogue-0.1.json is overridden here, and triage-0.1.json
    is copied across unchanged, so a function reading triage's restatement would
    return the shipped seven and fail.
    """
    from rubrica.artifacts import read_json
    from rubrica.validate import ARTIFACT_SCHEMAS, catalogue_candidate_kinds, schema_dir

    for name in (ARTIFACT_SCHEMAS["catalogue"], ARTIFACT_SCHEMAS["triage"]):
        write_json(tmp_path / name, read_json(schema_dir() / name))
    overridden = read_json(tmp_path / ARTIFACT_SCHEMAS["catalogue"])
    overridden["$defs"]["kind"]["enum"] = ["trace", "haruspicy"]
    write_json(tmp_path / ARTIFACT_SCHEMAS["catalogue"], overridden)
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(tmp_path))
    assert catalogue_candidate_kinds() == ("trace", "haruspicy")


def test_a_structurally_invalid_schema_is_a_usage_error_not_a_finding(tmp_path, monkeypatch):
    """A readable-but-invalid schema file is a misconfigured run: exit 2, not 1.

    It is the same class as a schema file that is *absent*, which read_json one
    line above already turns into ArtifactError and cli.py already exits 2 for.
    Measured before this door existed, against a copied schema/ whose
    slices-0.1.json was replaced by {"type": 7}: exit 1, nine stdout lines, and
    an [internal] finding anchored on the run directory -- three violations of
    the exit-code contract at once, the last of them naming an artifact that was
    not the broken one and in fact was not broken at all.
    """
    from jsonschema.exceptions import SchemaError

    from rubrica.artifacts import read_json
    from rubrica.errors import UsageError
    from rubrica.validate import ARTIFACT_SCHEMAS, _validator_for, schema_dir

    for filename in ARTIFACT_SCHEMAS.values():
        write_json(tmp_path / filename, read_json(schema_dir() / filename))
    write_json(tmp_path / ARTIFACT_SCHEMAS["slices"], {"type": 7})
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(tmp_path))

    with pytest.raises(UsageError) as caught:
        _validator_for("slices", tmp_path)
    # The path, so the operator knows which file to fix -- the [internal]
    # finding this replaced named the run root instead.
    assert str(tmp_path / ARTIFACT_SCHEMAS["slices"]) in str(caught.value)
    # UsageError, not SchemaError: what escapes decides the exit code, and
    # SchemaError is neither in cli.py's usage tuple nor a subclass of anything
    # in it, so it would reach the catch-all and become a 1 again.
    assert not isinstance(caught.value, SchemaError)
    # One line. SchemaError's own str is eleven, dumping the metaschema branch.
    assert "\n" not in str(caught.value)


# The propose/score loop's part kinds. Registered here rather than only in
# test_schemas_planning.py because the registration itself -- kind -> filename,
# and the filename present as package data -- is what this module owns.
@pytest.mark.parametrize("kind", ["batches", "scenarios-part", "score-part"])
def test_the_new_round_kinds_resolve_to_a_shipped_schema(kind):
    assert kind in ARTIFACT_SCHEMAS
    assert (schema_dir() / ARTIFACT_SCHEMAS[kind]).is_file()


def test_a_batches_document_validates(tmp_path):
    path = tmp_path / "batches.json"
    write_json(
        path,
        {
            "schema_version": "0.1",
            "round": 1,
            "cap_bytes": 28000,
            "bytes_per_scenario": 1600,
            "batches": [
                {"id": "b01", "hole_refs": ["cell:cap-a/oc-success"], "projected_bytes": 1600},
            ],
        },
    )
    assert validate_artifact(path, "batches") == []


def test_a_batches_document_with_no_batches_is_refused(tmp_path):
    # Zero batches means nothing to dispatch. propose-batches writes no
    # document at all when there are no closable holes, so a batches file that
    # exists and is empty is a partition defect rather than a quiet round.
    path = tmp_path / "batches.json"
    write_json(
        path,
        {
            "schema_version": "0.1",
            "round": 1,
            "cap_bytes": 28000,
            "bytes_per_scenario": 1600,
            "batches": [],
        },
    )
    assert validate_artifact(path, "batches") != []


def test_the_batches_gate_walks_the_rounds_that_have_a_plan(tmp_path):
    """`_artifact_paths("batches")` iterates `batches_rounds()`, so two rounds are
    two gated documents anchored on their own files rather than one shared path.

    Per-round is the whole reason the plan is not a singleton: a `02-batches.json`
    overwritten by round 2 would have round 1's parts checked against round 2's
    assignment. Round 3 is written broken and round 2 correct, so a gate that
    validated only the first or only the last would come back green.
    """
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_stage

    run = RunPaths(tmp_path)
    plan = {
        "schema_version": "0.1",
        "round": 2,
        "cap_bytes": 28000,
        "bytes_per_scenario": 1600,
        "batches": [{"id": "b01", "hole_refs": ["cell:cap-a/oc-success"], "projected_bytes": 1600}],
    }
    write_json(run.batches(2), plan)
    write_json(run.batches(3), dict(plan, round=3, batches=[]))
    findings = validate_stage(run, "propose-batches")
    assert [f.artifact for f in findings] == [run.batches(3)], [str(f) for f in findings]


def test_the_batches_gate_over_a_run_with_no_plan_names_the_run_root(tmp_path):
    """The iterated resolver returns `[]` when no round has a plan, and
    `validate_stage`'s "produced no X artifact" arm then fires against the run
    root.

    **So this gate must not be run on a terminal round.** `propose-batches` writes
    no document at all when no hole is closable, which is how the loop learns it is
    over -- and this is what that state costs if the gate is run anyway, which is
    why `rb-orchestrate`'s loop step 1 gates only when a plan was written.

    Pinned rather than left implicit, because Task 8's brief and its Ruling R2 both
    justified the iterated resolver by claiming it "would" avoid failing layer 1 on
    a correct terminal round -- and it does not. What it actually avoids is naming a
    `02-batches/round-N.json` that was never written, since `_artifact_paths` has no
    round number to build one from. The resolver's own comment now says so; this
    test is what keeps the two from drifting apart again.
    """
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_stage

    run = RunPaths(tmp_path)
    run.root.mkdir(parents=True, exist_ok=True)
    findings = validate_stage(run, "propose-batches")
    assert [f.artifact for f in findings] == [run.root]
    assert "produced no batches artifact" in findings[0].message


def test_the_interface_gate_over_a_run_with_no_services_names_the_run_root(tmp_path):
    """The batches trap, one band earlier, and the mirror of the test above.

    `01-interfaces/` holds one document per service, so the iterated resolver
    returns `[]` for a run with no service -- and `validate_stage`'s "produced no X
    artifact" arm then fires against the run root.

    **So this gate must not be run when synthesis printed no path.** A target whose
    corpus declares no tool at all is a real target: `rb-reconcile-services` is
    instructed to write `services: []` for one rather than invent a service, and
    `interfaces.synthesise` then correctly writes nothing and exits 0. Measured on
    such a run before `rb-orchestrate` was told to gate conditionally:
    `synthesise-interfaces` exited 0 printing nothing, `validate --stage
    reconcile-services` exited 0, `check-refs` exited 0, and this gate exited 1
    naming the run root -- a finding against a run with no defect, which would then
    have cost the run its one repair attempt on a pass that would honestly write
    `services: []` again.

    Pinned rather than left to the prose, for the reason the batches test above is:
    the resolver's comment and the orchestrator's instruction are the only two
    places this rule lives, and neither is executable.
    """
    from rubrica.paths import RunPaths
    from rubrica.validate import validate_stage

    run = RunPaths(tmp_path)
    run.root.mkdir(parents=True, exist_ok=True)
    findings = validate_stage(run, "synthesise-interfaces")
    assert [f.artifact for f in findings] == [run.root]
    assert "produced no interface artifact" in findings[0].message


def test_a_batch_projecting_zero_bytes_is_refused(tmp_path):
    """`minimum: 1`, because 0 is unreachable by the formula the field states.

    projected_bytes is hole_refs length times bytes_per_scenario, and both factors
    carry their own floor -- minItems: 1 and minimum: 1 -- so a product of 0 can
    only come from a partition that did not compute what it claims to have
    computed. Layer 1 refuses it outright rather than leaving the sole objection
    to a recompute a run may never reach.
    """
    payload = minimal_batches()
    payload["batches"][0]["projected_bytes"] = 0
    path = tmp_path / "batches.json"
    write_json(path, payload)
    assert validate_artifact(path, "batches") != []


def test_a_scenarios_part_validates_and_carries_its_own_batch_id(tmp_path):
    path = tmp_path / "scenarios-part.json"
    write_json(path, {"schema_version": "0.1", "round": 1, "batch_id": "b01", "scenarios": []})
    # An empty array is a real record: this member swept its batch and closed
    # nothing, the same reading contradictions-part-0.1.json gives its own.
    assert validate_artifact(path, "scenarios-part") == []


def test_a_scenarios_part_holds_its_scenarios_to_the_shared_definition(tmp_path):
    """The cross-file $ref both resolves and constrains.

    The empty-array case above cannot reach it -- `items` is never applied to an
    empty array, so scenarios-part-0.1.json would pass that test with its $ref
    pointing at nothing. This is the fixture-cannot-reach weakness, and the two
    directions here are the fix: minimal_scenarios_part carries a real scenario
    (so the ref must resolve at all), and this document breaks it in a way only
    scenarios-0.1.json#/$defs/scenario knows about.
    """
    payload = minimal_scenarios_part()
    # `duplicate` without `duplicate_of`: a conditional that lives in the shared
    # $def and nowhere in this part's own file.
    payload["scenarios"][0]["status"] = "duplicate"
    path = tmp_path / "scenarios-part.json"
    write_json(path, payload)
    assert validate_artifact(path, "scenarios-part") != []


@pytest.mark.parametrize(
    "reason,expected_findings",
    [("failed_calibration", False), ("failed_calibratoin", True)],
)
def test_failed_calibration_is_a_rejected_reason(tmp_path, reason, expected_findings):
    """A scenario whose instance still fails calibration after its one repair is
    rejected with this reason. The misspelling fails, because the enum is closed."""
    payload = minimal_scenarios()
    payload["scenarios"][0].update(status="rejected", rejected_reason=reason)
    path = tmp_path / "scenarios.json"
    write_json(path, payload)
    assert bool(validate_artifact(path, "scenarios")) is expected_findings


# One entry of a verdict's artifact_answers: challenge's good answers to the three
# questions every assertion of an artifact task gets.
_ANSWER = {
    "assertion_id": "r-north",
    "seed_implies": True,
    "another_correct_output_fails": False,
    "holds_with_other_traceability": True,
}


def _verdict_findings(tmp_path, answers):
    path = tmp_path / "verdict.json"
    write_json(path, minimal_rules_verdict(artifact_answers=answers))
    return validate_artifact(path, "verdict")


def test_the_schema_accepts_artifact_answers_with_and_without_the_fourth_key(tmp_path):
    """The fourth key is for a forbidden assertion only. Which assertions are
    forbidden is in task.json, so check-refs holds the key to them, not the schema."""
    forbidden = {**_ANSWER, "assertion_id": "f-elsewhere", "forbidden_wrong_in_every_reading": True}
    assert _verdict_findings(tmp_path, [_ANSWER, forbidden]) == []
    assert _verdict_findings(tmp_path, []) == []


def test_the_schema_refuses_an_extra_answer_key(tmp_path):
    """Each answer is closed: a key the four questions do not name is an answer to
    no question, and a reader that does not know it would skip it."""
    findings = _verdict_findings(tmp_path, [{**_ANSWER, "seed_implies_maybe": True}])
    assert [f.pointer for f in findings] == ["/artifact_answers/0"]
    assert "seed_implies_maybe" in findings[0].message


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        ({"seed_implies": None}, "/artifact_answers/0"),
        ({"assertion_id": None}, "/artifact_answers/0"),
        (
            {"another_correct_output_fails": "no"},
            "/artifact_answers/0/another_correct_output_fails",
        ),
        (
            {"forbidden_wrong_in_every_reading": 1},
            "/artifact_answers/0/forbidden_wrong_in_every_reading",
        ),
        ({"assertion_id": ""}, "/artifact_answers/0/assertion_id"),
    ],
    ids=["question-missing", "id-missing", "answer-a-string", "answer-a-number", "id-empty"],
)
def test_the_schema_holds_each_answer_to_a_boolean_and_an_id(tmp_path, change, pointer):
    """A value of None removes the key. Each answer needs its id and the three
    answers, each a boolean."""
    answer = {**_ANSWER, **change}
    answer = {key: value for key, value in answer.items() if value is not None}
    assert [f.pointer for f in _verdict_findings(tmp_path, [answer])] == [pointer]


@pytest.mark.parametrize(
    "reason,expected_findings",
    [
        ("out_of_scope", False),
        ("failed_calibration", False),
        ("task_defect", False),
        ("because_i_said_so", True),
    ],
)
def test_a_score_part_rejected_reason_is_the_scenario_enum(tmp_path, reason, expected_findings):
    """score-part's rejected_reason $refs the sealed scenario's own enum.

    Both directions in one parametrization, because neither alone proves the ref
    *binds*: the valid case shows it resolves at all (an unresolvable ref raises
    out of iter_errors rather than returning findings), and the invalid case shows
    it constrains. Before this predicate existed nothing reached the enum at all
    -- every other score-part case here rules `active`, and minimal_score_part
    carries no rejected_reason -- so the values could have been a copy that
    had silently fallen behind scenarios-0.1.json. `failed_calibration` and
    `task_defect` are the newest values, so they show the part follows an edit to
    the scenario's enum.

    The drift this closes is concrete: score-seal writes a ruling's
    rejected_reason straight onto the scenario it names, so a new value on one
    side alone would either make the ruling unrecordable in a part or make the
    assembled 02-scenarios.json schema-invalid -- a finding against an artifact
    code wrote, and no repair prompt fixes one of those.
    """
    payload = minimal_score_part()
    payload["rulings"] = [
        {"scenario_id": "sc-b01-002", "status": "rejected", "rejected_reason": reason}
    ]
    path = tmp_path / "score-part.json"
    write_json(path, payload)
    assert bool(validate_artifact(path, "score-part")) is expected_findings


def test_the_score_part_status_enum_is_a_subset_of_the_scenario_status_enum(tmp_path):
    """The one deliberate non-$ref in these part schemas, pinned as a subset.

    `status` is restated rather than shared *because* it subtracts `proposed`: a
    ruling exists to change a status, and `proposed` is what a scenario already
    carries out of its propose member. A $ref would widen the part back to the
    value it exists to exclude, so this asserts both halves -- proper subset, and
    `proposed` specifically absent -- rather than leaving the asymmetry with
    rejected_reason above readable only as an oversight.
    """
    scenario = json.loads(
        (schema_dir() / ARTIFACT_SCHEMAS["scenarios"]).read_text(encoding="utf-8")
    )
    part = json.loads((schema_dir() / ARTIFACT_SCHEMAS["score-part"]).read_text(encoding="utf-8"))
    sealed = set(scenario["$defs"]["scenario"]["properties"]["status"]["enum"])
    ruling = set(part["properties"]["rulings"]["items"]["properties"]["status"]["enum"])

    assert ruling < sealed, "score-part's status is no longer a proper subset of the scenario's"
    assert sealed - ruling == {"proposed"}, (
        "the subtraction has changed; `proposed` is the only value a ruling may not name"
    )


def test_a_score_part_verdict_is_the_coverage_enum(tmp_path):
    """score-part's verdict $refs coverage-0.1.json's *property*, not a $def.

    That is an unusual ref target -- a property subschema rather than a `$defs`
    entry -- so it gets its own guard: a ref that silently resolved to nothing
    would accept any string here, and the loop's whole control flow is this one
    value. `halted_forever` is not one of the four the coverage report defines.
    """
    payload = minimal_score_part()
    payload["verdict"] = "halted_forever"
    path = tmp_path / "score-part.json"
    write_json(path, payload)
    assert validate_artifact(path, "score-part") != []


def test_a_score_part_validates(tmp_path):
    path = tmp_path / "score-part.json"
    write_json(
        path,
        {
            "schema_version": "0.1",
            "round": 1,
            "rulings": [{"scenario_id": "sc-b01-001", "status": "active"}],
            "holes": [],
            "verdict": "converged",
        },
    )
    assert validate_artifact(path, "score-part") == []


def test_a_fold_ruling_must_name_its_survivor(tmp_path):
    path = tmp_path / "score-part.json"
    write_json(
        path,
        {
            "schema_version": "0.1",
            "round": 1,
            "holes": [],
            "verdict": "converged",
            "rulings": [{"scenario_id": "sc-b01-002", "status": "duplicate"}],
        },
    )
    assert validate_artifact(path, "score-part") != []


def test_a_rejection_ruling_must_name_a_reason(tmp_path):
    path = tmp_path / "score-part.json"
    write_json(
        path,
        {
            "schema_version": "0.1",
            "round": 1,
            "holes": [],
            "verdict": "converged",
            "rulings": [{"scenario_id": "sc-b01-002", "status": "rejected"}],
        },
    )
    assert validate_artifact(path, "score-part") != []


def test_a_services_part_validates_and_a_tool_with_no_schema_claim_does_not(tmp_path):
    """`schema_claim` is required, and the requirement is the whole reason the
    field exists: two claims can describe one tool, they can disagree about its
    input schema, and deterministic synthesis cannot pick a winner. Making it
    optional would put that choice back into code.
    """
    good = {
        "schema_version": "0.1",
        "services": [
            {
                "id": "svc-tickets",
                "statement": "The support ticket backend the one declared tool addresses",
                "grouping_evidence": ["shared_mcp_server_entry"],
                "tools": [
                    {
                        "name": "query_tickets",
                        "claims": ["clm-api-010"],
                        "schema_claim": "clm-api-010",
                    }
                ],
                "signals": [
                    {
                        "kind": "no_outward_evidence_found",
                        "locator": "api-json, notes-md, trace-json",
                    }
                ],
            }
        ],
        "inputs_seen": [
            {"artifact_id": "api-json", "own_kind_total": 1, "cited": 1, "dropped": 0},
            {"artifact_id": "notes-md", "own_kind_total": 0, "cited": 0, "dropped": 0},
            {"artifact_id": "trace-json", "own_kind_total": 0, "cited": 0, "dropped": 0},
        ],
    }
    path = tmp_path / "01-services.json"
    path.write_text(json.dumps(good), encoding="utf-8")
    assert validate_artifact(path, "services-part") == []

    bad = json.loads(json.dumps(good))
    del bad["services"][0]["tools"][0]["schema_claim"]
    path.write_text(json.dumps(bad), encoding="utf-8")
    findings = validate_artifact(path, "services-part")
    assert findings, "a tool with no schema_claim must be rejected by layer 1"
    assert any("schema_claim" in f.message for f in findings)


def test_an_interface_document_validates_and_a_missing_request_body_does_not(tmp_path):
    """The carrier convention is pinned here rather than left to the code that
    writes it: one path per tool, `post`, an operationId matching the survival
    predicate, and a requestBody. `responses` is deliberately absent -- the
    harness's inline_schema_evidence feeds request bodies as entity evidence, so
    a request-only document is its intended input, not a degraded one.
    """
    good = {
        "openapi": "3.1.0",
        "info": {"title": "svc-tickets", "version": "0.1.0"},
        "paths": {
            "/query_tickets": {
                "post": {
                    "operationId": "query_tickets",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "required": ["action"]}
                            }
                        },
                    },
                }
            }
        },
        "x-rubrica": {
            "service_id": "svc-tickets",
            "tools": [
                {
                    "name": "query_tickets",
                    "claims": ["clm-api-010"],
                    "schema_claim": "clm-api-010",
                }
            ],
        },
    }
    path = tmp_path / "svc-tickets.json"
    path.write_text(json.dumps(good), encoding="utf-8")
    assert validate_artifact(path, "interface") == []

    bad = json.loads(json.dumps(good))
    del bad["paths"]["/query_tickets"]["post"]["requestBody"]
    path.write_text(json.dumps(bad), encoding="utf-8")
    assert validate_artifact(path, "interface"), "an operation with no requestBody must be rejected"

    worse = json.loads(json.dumps(good))
    worse["paths"]["/query_tickets"]["post"]["operationId"] = "_query_tickets"
    path.write_text(json.dumps(worse), encoding="utf-8")
    assert validate_artifact(path, "interface"), (
        "an operationId the harness would rewrite must be rejected by layer 1 too"
    )


# --- the calibrate stage ------------------------------------------------------------
# validate --stage calibrate asks for one verdict for each active artifact scenario
# with an instance directory: the verdicts `rubrica calibrate --run` writes. A tool
# run has no such scenario, so it owes no verdict, and the gate is clean there.

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0
_ROOT_SKIP = "root reads a chmod-000 file, so it is not unreadable"


def _calibrated_run(tmp_path):
    from tests.toy_artifact import build_toy_artifact_run

    return build_toy_artifact_run(tmp_path / "runs", upto="calibrate")


def test_the_calibrate_stage_gates_the_calibration_verdicts():
    assert STAGE_ARTIFACTS["calibrate"] == ("calibration",)


def test_validate_calibrate_is_clean_on_the_toy_artifact_run(tmp_path):
    assert validate_stage(_calibrated_run(tmp_path), "calibrate") == []


def test_validate_calibrate_needs_a_verdict_per_instance(tmp_path):
    """One verdict deleted is one finding, on the path where that verdict belongs."""
    from tests.toy_artifact import ARTIFACT_SIDS

    run = _calibrated_run(tmp_path)
    gone = run.calibration(ARTIFACT_SIDS[1])
    gone.unlink()
    findings = validate_stage(run, "calibrate")
    assert [f.artifact for f in findings] == [gone]
    assert "missing artifact" in findings[0].message


def test_validate_calibrate_before_calibrate_ran_names_each_verdict(tmp_path):
    """On an artifact run where calibrate never ran, each instance's verdict is missing."""
    from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run

    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    findings = validate_stage(run, "calibrate")
    assert sorted(f.artifact for f in findings) == sorted(
        run.calibration(sid) for sid in ARTIFACT_SIDS
    )


def test_validate_calibrate_holds_each_verdict_to_its_schema(tmp_path):
    from tests.toy_artifact import ARTIFACT_SIDS

    run = _calibrated_run(tmp_path)
    path = run.calibration(ARTIFACT_SIDS[0])
    verdict = json.loads(path.read_text(encoding="utf-8"))
    verdict["ok"] = "yes"
    write_json(path, verdict)
    findings = validate_stage(run, "calibrate")
    assert [(f.artifact, f.pointer) for f in findings] == [(path, "/ok")]


def test_a_rejected_artifact_scenario_owes_no_verdict(tmp_path):
    """calibrate writes a verdict only for an active scenario, so a rejected one owes none."""
    from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run

    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    doc = json.loads(run.scenarios.read_text(encoding="utf-8"))
    for scenario in doc["scenarios"]:
        if scenario["id"] == ARTIFACT_SIDS[1]:
            scenario.update(status="rejected", rejected_reason="ambiguous")
    write_json(run.scenarios, doc)
    findings = validate_stage(run, "calibrate")
    assert [f.artifact for f in findings] == [run.calibration(ARTIFACT_SIDS[0])]


def test_validate_calibrate_is_clean_on_a_tool_run(tmp_path, capsys):
    """tests/toy.py's run has no artifact scenario, so calibrate owes it no verdict.

    Unlike `synthesise-interfaces` on a run with no service (see
    test_the_interface_gate_over_a_run_with_no_services_names_the_run_root), this
    gate does not say "produced no calibration artifact" here: the world model and
    the scenario list say that no verdict is owed, so an empty list is the right
    answer. A run with no pack gets the same exit code and the same bytes as before
    calibrate became a stage.
    """
    from rubrica.cli import main
    from tests.toy import build_toy_run

    run = build_toy_run(tmp_path / "runs")
    assert validate_stage(run, "calibrate") == []
    assert main(["validate", "--run", str(run.root), "--stage", "calibrate"]) == 0
    assert capsys.readouterr().out == ""


def test_validate_calibrate_with_no_scenario_list_names_the_run_root(tmp_path):
    """With no scenario list, which verdicts are owed is not known: a finding, as on a bare run."""
    run = _calibrated_run(tmp_path)
    run.scenarios.unlink()
    findings = validate_stage(run, "calibrate")
    assert [f.artifact for f in findings] == [run.root]
    assert "produced no calibration artifact" in findings[0].message


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
@pytest.mark.parametrize("which", ["world_model", "scenarios"])
def test_validate_calibrate_on_an_unreadable_input_is_2(tmp_path, capsys, which):
    """The world model and the scenario list decide which verdicts are owed."""
    from rubrica.cli import main

    run = _calibrated_run(tmp_path)
    path = getattr(run, which)
    path.chmod(0)
    try:
        code = main(["validate", "--run", str(run.root), "--stage", "calibrate"])
    finally:
        path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert str(path) in captured.err


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
def test_validate_calibrate_on_an_unreadable_verdict_is_2(tmp_path, capsys):
    from rubrica.cli import main
    from tests.toy_artifact import ARTIFACT_SIDS

    run = _calibrated_run(tmp_path)
    path = run.calibration(ARTIFACT_SIDS[0])
    path.chmod(0)
    try:
        code = main(["validate", "--run", str(run.root), "--stage", "calibrate"])
    finally:
        path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""


def test_validate_calibrate_reads_a_read_only_run(tmp_path, capsys):
    from rubrica.cli import main

    run = _calibrated_run(tmp_path)
    paths = [run.world_model, run.scenarios, *run.calibration_dir.iterdir()]
    for path in paths:
        path.chmod(0o444)
    try:
        code = main(["validate", "--run", str(run.root), "--stage", "calibrate"])
    finally:
        for path in paths:
            path.chmod(0o644)
    assert code == 0, capsys.readouterr().out


def test_validate_calibrate_with_a_bad_schema_dir_is_2(tmp_path, capsys, monkeypatch):
    from rubrica.cli import main

    run = _calibrated_run(tmp_path)
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(tmp_path / "no-schemas"))
    code = main(["validate", "--run", str(run.root), "--stage", "calibrate"])
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""


# --- the instantiate stage on a run with artifact scenarios -------------------------
# An artifact instance holds task.json and two references, never an expected.json.
# So a run whose every instance directory belongs to an artifact scenario owes no
# expected.json, and finding none there is clean. Which scenarios are artifact ones
# is read from the world model and the scenario list, never from an instance's files.

_NO_EXPECTED = "stage 'instantiate' produced no expected artifact"


def test_validate_instantiate_is_clean_on_an_artifact_run(tmp_path, capsys):
    from rubrica.cli import main
    from tests.toy_artifact import build_toy_artifact_run

    run = build_toy_artifact_run(tmp_path / "runs", upto="instantiate")
    assert validate_stage(run, "instantiate") == []
    assert main(["validate", "--run", str(run.root), "--stage", "instantiate"]) == 0
    assert capsys.readouterr().out == ""


def _with_a_tool_scenario(run: RunPaths, sid: str) -> None:
    """Add `sid`, a scenario on a tool-bound capability, with an instance that has
    a seed and no expected.json."""
    world = json.loads(run.world_model.read_text(encoding="utf-8"))
    tool = {**world["capabilities"][0], "id": "cap-tool", "binding": {"kind": "tool"}}
    world["capabilities"].append(tool)
    write_json(run.world_model, world)
    doc = json.loads(run.scenarios.read_text(encoding="utf-8"))
    first = doc["scenarios"][0]
    ref = {**first["capability_refs"][0], "capability_id": "cap-tool"}
    doc["scenarios"].append({**first, "id": sid, "capability_refs": [ref]})
    write_json(run.scenarios, doc)
    write_json(run.seed(sid), minimal_seed())


@pytest.mark.parametrize("stray_task", [False, True], ids=["no-task", "stray-task"])
def test_a_tool_instance_beside_artifact_ones_still_owes_its_expected_json(tmp_path, stray_task):
    """A mixed run. Without a task.json, the tool instance's expected.json is listed
    and reported missing by its own path. With a stray task.json no expected.json is
    listed, and the stage still owes one: the scenario is a tool scenario, whatever
    files its instance holds."""
    from tests.toy_artifact import build_toy_artifact_run

    run = build_toy_artifact_run(tmp_path / "runs", upto="instantiate")
    _with_a_tool_scenario(run, "scn-tool")
    if stray_task:
        write_json(run.artifact_task("scn-tool"), minimal_artifact_task())
    findings = validate_stage(run, "instantiate")
    if stray_task:
        assert [(f.artifact, f.message) for f in findings] == [(run.root, _NO_EXPECTED)]
    else:
        assert [f.artifact for f in findings] == [run.expected("scn-tool")]
        assert "missing artifact" in findings[0].message


def test_a_tool_run_whose_instances_hold_task_files_still_owes_expected_json(tmp_path):
    """On the tool toy run, a task.json in place of each expected.json leaves no
    expected.json listed, and the stage still owes them."""
    from tests.toy import build_toy_run

    run = build_toy_run(tmp_path / "runs")
    for sid in run.scenario_ids_with_instances():
        run.expected(sid).unlink()
        write_json(run.artifact_task(sid), minimal_artifact_task())
    findings = validate_stage(run, "instantiate")
    assert [(f.artifact, f.message) for f in findings] == [(run.root, _NO_EXPECTED)]


@pytest.mark.parametrize("upto", [None, "score-seal"], ids=["bare", "artifact-no-instance"])
def test_validate_instantiate_with_no_instance_still_names_both_kinds(tmp_path, upto):
    """With no instance directory the stage produced nothing, on a bare run and on
    an artifact run before instantiate: both kinds are findings, as before."""
    from tests.toy_artifact import build_toy_artifact_run

    run = RunPaths(tmp_path) if upto is None else build_toy_artifact_run(tmp_path, upto=upto)
    assert [(f.artifact, f.message) for f in validate_stage(run, "instantiate")] == [
        (run.root, "stage 'instantiate' produced no seed artifact"),
        (run.root, _NO_EXPECTED),
    ]


@pytest.mark.parametrize("how", ["absent", "not-json"])
@pytest.mark.parametrize("which", ["world_model", "scenarios"])
def test_validate_instantiate_owes_as_before_when_the_scenarios_are_not_known(tmp_path, which, how):
    """Without both documents, which scenarios are artifact ones is not known. The
    stage owes as before, so the finding stays, and nothing raises: each
    document's own gate reports its defect."""
    from tests.toy_artifact import build_toy_artifact_run

    run = build_toy_artifact_run(tmp_path / "runs", upto="instantiate")
    path = getattr(run, which)
    if how == "absent":
        path.unlink()
    else:
        path.write_text("{", encoding="utf-8")
    findings = validate_stage(run, "instantiate")
    assert [(f.artifact, f.message) for f in findings] == [(run.root, _NO_EXPECTED)]


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
@pytest.mark.parametrize("which", ["world_model", "scenarios"])
def test_validate_instantiate_on_an_unreadable_input_is_2(tmp_path, capsys, which):
    """An all-artifact run owes no expected.json, and the world model and the
    scenario list say so. When one of them exists and cannot be read, the run is
    unreadable input, exit 2, as `validate --stage calibrate` says of the same
    run. Measured before: exit 1, with "stage 'instantiate' produced no expected
    artifact", which blamed the stage."""
    from rubrica.cli import main
    from tests.toy_artifact import build_toy_artifact_run

    run = build_toy_artifact_run(tmp_path / "runs", upto="instantiate")
    path = getattr(run, which)
    path.chmod(0)
    try:
        code = main(["validate", "--run", str(run.root), "--stage", "instantiate"])
    finally:
        path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert str(path) in captured.err


# -- emit's two outputs: Harbor packages and the aeh dataset ------------------


def _emitted_artifact_run(tmp_path) -> RunPaths:
    """The toy artifact run through calibrate, then `emit --format aeh`: two cases."""
    from rubrica.emit_aeh import emit_dataset
    from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run

    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    assert emit_dataset(run) == (list(ARTIFACT_SIDS), [])
    return run


def test_the_emit_stage_gates_both_of_its_outputs():
    assert STAGE_ARTIFACTS["emit"] == ("suite-expected", "dataset-annotations")


def test_validate_emit_is_clean_on_an_artifact_run_after_emit_aeh(tmp_path, capsys):
    """A run whose only output is 06-dataset/ owes no Harbor package. Measured
    before: exit 1, with "stage 'emit' produced no suite-expected artifact"."""
    from rubrica.cli import main

    run = _emitted_artifact_run(tmp_path)
    assert not run.suite_dir.exists()
    assert validate_stage(run, "emit") == []
    assert main(["validate", "--run", str(run.root), "--stage", "emit"]) == 0
    assert capsys.readouterr().out == ""


def test_validate_emit_is_clean_on_a_tool_run_after_emit(tmp_path):
    """The other half: a run whose only output is 06-suite/ owes no dataset case."""
    from rubrica.emit_harbor import emit_run
    from tests.toy import build_toy_run

    run = build_toy_run(tmp_path / "runs")
    emitted, findings = emit_run(run)
    assert emitted and findings == []
    assert not run.dataset_dir.exists()
    assert validate_stage(run, "emit") == []


def test_validate_emit_holds_each_case_annotations_to_its_schema(tmp_path):
    """annotations.yaml is YAML written as JSON text, so it is read as JSON."""
    from tests.toy_artifact import ARTIFACT_SIDS

    run = _emitted_artifact_run(tmp_path)
    path = run.dataset_case(ARTIFACT_SIDS[0]) / "annotations.yaml"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["rubrica"]["contract"] = "rubrica-aeh/v2"
    path.write_text(json.dumps(doc), encoding="utf-8")
    findings = validate_stage(run, "emit")
    assert [(f.artifact, f.pointer) for f in findings] == [(path, "/rubrica/contract")]


def test_validate_emit_names_a_case_with_no_annotations(tmp_path):
    from tests.toy_artifact import ARTIFACT_SIDS

    run = _emitted_artifact_run(tmp_path)
    path = run.dataset_case(ARTIFACT_SIDS[1]) / "annotations.yaml"
    path.unlink()
    findings = validate_stage(run, "emit")
    assert [f.artifact for f in findings] == [path]
    assert "missing artifact" in findings[0].message


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
def test_validate_emit_on_an_unreadable_dataset_is_2(tmp_path, capsys):
    """A 06-dataset/cases/ that cannot be listed is unreadable input, exit 2, as
    an unreadable 06-suite/ is (test_cli's unreadable-listing table)."""
    from rubrica.cli import main

    run = _emitted_artifact_run(tmp_path)
    run.dataset_cases_dir.chmod(0)
    try:
        code = main(["validate", "--run", str(run.root), "--stage", "emit"])
    finally:
        run.dataset_cases_dir.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert str(run.dataset_cases_dir) in captured.err


# -- a rejection re-dispatch of score: --rejected ------------------------------------
# A score dispatch with a rejection notice rewrites the round's part. It must rule
# each scenario the notice names rejected, and restate every other judgment that
# 02-scenarios.json holds, which is still the one before the dispatch: only
# propose-seal rebuilds that file. The toy run, sealed through score-seal, has four
# active scenarios and scn-open-dup, a duplicate of scn-open.

_RESTATES = "a rejection re-dispatch restates every judgment the notice does not name"
_NAMED = "a rejection re-dispatch rules every scenario its notice names rejected"


def _scored_toy_run(tmp_path) -> RunPaths:
    from tests.toy import build_toy_run

    return build_toy_run(tmp_path / "runs", upto="score-seal")


def _rejection_part(run: RunPaths, edit=None, *, reject=("scn-blocked",)) -> Path:
    """-> the round's part as a rejection re-dispatch writes it: each id in `reject`
    ruled rejected as ambiguous and every other judgment restated, then `edit` applied
    to the rulings, a list."""
    from tests.toy import toy_score_part

    part = toy_score_part()
    for ruling in part["rulings"]:
        if ruling["scenario_id"] in reject:
            ruling.update(status="rejected", rejected_reason="ambiguous")
    if edit is not None:
        edit(part["rulings"])
    write_json(run.score_part(1), part)
    return run.score_part(1)


def _ruling_of(rulings: list, sid: str) -> dict:
    (ruling,) = (r for r in rulings if r["scenario_id"] == sid)
    return ruling


def _validate_cli(run: RunPaths, *extra: str, stage: str = "score"):
    from rubrica.cli import main

    return main(["validate", "--run", str(run.root), "--stage", stage, *extra])


def test_a_rejection_part_that_keeps_every_other_judgment_is_clean(tmp_path, capsys):
    run = _scored_toy_run(tmp_path)
    _rejection_part(run)
    assert validate_stage(run, "score", rejected=["scn-blocked"]) == []
    assert _validate_cli(run, "--rejected", "scn-blocked") == 0
    assert capsys.readouterr().out == ""


def test_an_unnamed_active_scenario_turned_duplicate_is_one_finding(tmp_path, capsys):
    """The case the acceptance run met: the notice named other tasks, and score folded
    an active scenario it did not name into another."""
    run = _scored_toy_run(tmp_path)

    def fold(rulings):
        _ruling_of(rulings, "scn-missing").update(status="duplicate", duplicate_of="scn-empty")

    path = _rejection_part(run, fold)
    message = (
        "scn-missing is active in 02-scenarios.json and the notice does not name it, "
        f"but the part rules it duplicate of scn-empty: {_RESTATES}"
    )
    findings = validate_stage(run, "score", rejected=["scn-blocked"])
    assert [(f.artifact, f.pointer, f.message) for f in findings] == [(path, "/rulings/3", message)]
    assert _validate_cli(run, "--rejected", "scn-blocked") == 1
    out = capsys.readouterr().out
    assert out.splitlines() == [f"[rejection] {path}#/rulings/3: {message}"]


@pytest.mark.parametrize(
    ("sid", "before"),
    [("scn-empty", "active"), ("scn-open-dup", "duplicate of scn-open")],
)
def test_an_unnamed_scenario_missing_from_the_part_is_one_finding(tmp_path, capsys, sid, before):
    """A re-dispatch restates each judgment the notice leaves alone, so a part with no
    ruling for one is a finding, whatever an earlier round's part holds for it."""
    run = _scored_toy_run(tmp_path)

    def drop(rulings):
        rulings.remove(_ruling_of(rulings, sid))

    path = _rejection_part(run, drop)
    message = (
        f"{sid} is {before} in 02-scenarios.json and the notice does not name it, "
        f"but the part has no ruling for it: {_RESTATES}"
    )
    findings = validate_stage(run, "score", rejected=["scn-blocked"])
    assert [(f.artifact, f.pointer, f.message) for f in findings] == [(path, "/rulings", message)]
    assert _validate_cli(run, "--rejected", "scn-blocked") == 1
    assert capsys.readouterr().out.splitlines() == [f"[rejection] {path}#/rulings: {message}"]


def test_an_unnamed_rejected_scenario_with_another_reason_is_one_finding(tmp_path):
    """A scenario rejected before keeps its rejected_reason, not only its status."""
    run = _scored_toy_run(tmp_path)
    doc = json.loads(run.scenarios.read_text(encoding="utf-8"))
    for scenario in doc["scenarios"]:
        if scenario["id"] == "scn-missing":
            scenario.update(status="rejected", rejected_reason="out_of_scope")
    write_json(run.scenarios, doc)

    def reason(rulings):
        _ruling_of(rulings, "scn-missing").update(status="rejected", rejected_reason="ambiguous")

    path = _rejection_part(run, reason)
    findings = validate_stage(run, "score", rejected=["scn-blocked"])
    assert [(f.artifact, f.pointer, f.message) for f in findings] == [
        (
            path,
            "/rulings/3",
            "scn-missing is rejected as out_of_scope in 02-scenarios.json and the notice "
            f"does not name it, but the part rules it rejected as ambiguous: {_RESTATES}",
        )
    ]


def test_an_unnamed_rejected_scenario_with_the_same_reason_is_clean(tmp_path):
    run = _scored_toy_run(tmp_path)
    doc = json.loads(run.scenarios.read_text(encoding="utf-8"))
    for scenario in doc["scenarios"]:
        if scenario["id"] == "scn-missing":
            scenario.update(status="rejected", rejected_reason="out_of_scope")
    write_json(run.scenarios, doc)

    def same(rulings):
        _ruling_of(rulings, "scn-missing").update(status="rejected", rejected_reason="out_of_scope")

    _rejection_part(run, same)
    assert validate_stage(run, "score", rejected=["scn-blocked"]) == []


def test_a_named_scenario_still_active_in_the_part_is_one_finding(tmp_path, capsys):
    run = _scored_toy_run(tmp_path)
    path = _rejection_part(run, reject=())
    message = (
        f"scn-blocked is named by the rejection notice, and the part rules it active: {_NAMED}"
    )
    findings = validate_stage(run, "score", rejected=["scn-blocked"])
    assert [(f.artifact, f.pointer, f.message) for f in findings] == [(path, "/rulings/2", message)]
    assert _validate_cli(run, "--rejected", "scn-blocked") == 1
    assert capsys.readouterr().out.splitlines() == [f"[rejection] {path}#/rulings/2: {message}"]


def test_a_named_scenario_missing_from_the_part_is_one_finding(tmp_path):
    run = _scored_toy_run(tmp_path)

    def drop(rulings):
        rulings.remove(_ruling_of(rulings, "scn-blocked"))

    path = _rejection_part(run, drop)
    findings = validate_stage(run, "score", rejected=["scn-blocked"])
    assert [(f.artifact, f.pointer, f.message) for f in findings] == [
        (
            path,
            "/rulings",
            f"scn-blocked is named by the rejection notice, and the part has no ruling for "
            f"it: {_NAMED}",
        )
    ]


def test_a_duplicate_of_a_named_scenario_may_be_promoted(tmp_path, capsys):
    """rb-score folds nothing onto a rejected scenario, and check-refs reports a fold
    that is left on one. So when the notice names scn-open, scn-open-dup, its
    duplicate, may take a new judgment: here it is promoted to active."""
    run = _scored_toy_run(tmp_path)

    def promote(rulings):
        dup = _ruling_of(rulings, "scn-open-dup")
        del dup["duplicate_of"]
        dup["status"] = "active"

    _rejection_part(run, promote, reject=("scn-open",))
    assert validate_stage(run, "score", rejected=["scn-open"]) == []
    assert _validate_cli(run, "--rejected", "scn-open") == 0
    assert capsys.readouterr().out == ""
    # The part passes check-refs' hold on folds too, once propose-seal has sealed it.
    assert _seal_and_check_folds(run) == []


def _seal_and_check_folds(run: RunPaths) -> list[str]:
    from rubrica.cli import main
    from rubrica.refs import check_score_parts

    assert main(["propose-seal", "--run", str(run.root)]) == 0
    return [str(f) for f in check_score_parts(run)]


def test_a_fold_kept_on_a_named_scenario_is_a_check_refs_finding(tmp_path):
    """The gate leaves the duplicate's new judgment to the stage, and check-refs still
    holds its shape: a part that restates scn-open-dup's fold onto the rejected scn-open
    passes the gate, and check_score_parts names the fold once it is sealed."""
    run = _scored_toy_run(tmp_path)
    path = _rejection_part(run, reject=("scn-open",))
    assert validate_stage(run, "score", rejected=["scn-open"]) == []
    (line,) = _seal_and_check_folds(run)
    assert line.startswith(f"[refs] {path}#/rulings/4/duplicate_of: folds scn-open-dup onto "), line


def test_a_duplicate_of_a_named_scenario_may_fold_onto_an_unnamed_one(tmp_path, capsys):
    run = _scored_toy_run(tmp_path)

    def refold(rulings):
        _ruling_of(rulings, "scn-open-dup").update(duplicate_of="scn-empty")

    _rejection_part(run, refold, reject=("scn-open",))
    assert validate_stage(run, "score", rejected=["scn-open"]) == []
    assert _validate_cli(run, "--rejected", "scn-open") == 0
    assert capsys.readouterr().out == ""


def test_a_duplicate_of_a_named_scenario_with_no_ruling_is_one_finding(tmp_path, capsys):
    """The exemption is for a new judgment, and a dropped ruling is none: the seal
    would leave scn-open-dup proposed, which coverage counts as live with no test."""
    run = _scored_toy_run(tmp_path)

    def drop(rulings):
        rulings.remove(_ruling_of(rulings, "scn-open-dup"))

    path = _rejection_part(run, drop, reject=("scn-open",))
    message = (
        "scn-open-dup is duplicate of scn-open in 02-scenarios.json and the notice does not "
        f"name it, but the part has no ruling for it: {_RESTATES}"
    )
    findings = validate_stage(run, "score", rejected=["scn-open"])
    assert [(f.artifact, f.pointer, f.message) for f in findings] == [(path, "/rulings", message)]
    assert _validate_cli(run, "--rejected", "scn-open") == 1
    assert capsys.readouterr().out.splitlines() == [f"[rejection] {path}#/rulings: {message}"]


def test_a_duplicate_of_an_unnamed_scenario_that_changes_is_one_finding(tmp_path, capsys):
    """The exemption is for a fold onto a scenario the notice names, and no other:
    scn-open-dup's duplicate_of, scn-open, is not named here, so it keeps its fold."""
    run = _scored_toy_run(tmp_path)

    def promote(rulings):
        dup = _ruling_of(rulings, "scn-open-dup")
        del dup["duplicate_of"]
        dup["status"] = "active"

    path = _rejection_part(run, promote)
    message = (
        "scn-open-dup is duplicate of scn-open in 02-scenarios.json and the notice does not "
        f"name it, but the part rules it active: {_RESTATES}"
    )
    findings = validate_stage(run, "score", rejected=["scn-blocked"])
    assert [(f.artifact, f.pointer, f.message) for f in findings] == [(path, "/rulings/4", message)]
    assert _validate_cli(run, "--rejected", "scn-blocked") == 1
    assert capsys.readouterr().out.splitlines() == [f"[rejection] {path}#/rulings/4: {message}"]


def test_the_rejection_check_reads_the_newest_score_part(tmp_path):
    """A round-2 part is the one a re-dispatch of round 2 rewrote; round 1's is older."""
    from tests.toy import toy_score_part

    run = _scored_toy_run(tmp_path)
    write_json(run.score_part(2), toy_score_part(round=2))
    findings = validate_stage(run, "score", rejected=["scn-blocked"])
    assert [(f.artifact, f.pointer) for f in findings] == [(run.score_part(2), "/rulings/2")]


def test_the_rejection_check_is_a_function_of_the_two_documents(tmp_path):
    """One pure function holds the rule, for the CLI, the console and these tests."""
    from rubrica.validate import rejection_findings

    scenarios = {
        "scenarios": [
            {"id": "sc-x", "status": "active"},
            {"id": "sc-y", "status": "active"},
            {"id": "sc-z", "status": "proposed"},
        ]
    }
    part = {
        "rulings": [
            {"scenario_id": "sc-x", "status": "duplicate", "duplicate_of": "sc-y"},
            {"scenario_id": "sc-y", "status": "rejected", "rejected_reason": "task_defect"},
        ]
    }
    path = tmp_path / "round-1.json"
    findings = rejection_findings(scenarios, part, path, ["sc-y"])
    assert [str(f) for f in findings] == [
        f"[rejection] {path}#/rulings/0: sc-x is active in 02-scenarios.json and the "
        f"notice does not name it, but the part rules it duplicate of sc-y: {_RESTATES}"
    ]
    assert rejection_findings(scenarios, part, path, ["sc-x", "sc-y"]) == [
        Finding(
            path,
            "rejection",
            "/rulings/0",
            "sc-x is named by the rejection notice, and the part rules it duplicate of "
            f"sc-y: {_NAMED}",
        )
    ]


def test_without_rejected_a_drift_is_not_reported(tmp_path, capsys):
    """The option is the whole check: a score round with no notice may re-judge a
    scenario that something new bears on, so the default gate stays as it was."""
    run = _scored_toy_run(tmp_path)

    def fold(rulings):
        _ruling_of(rulings, "scn-missing").update(status="duplicate", duplicate_of="scn-empty")

    _rejection_part(run, fold, reject=())
    assert validate_stage(run, "score") == []
    assert _validate_cli(run) == 0
    assert capsys.readouterr().out == ""


def test_rejected_with_another_stage_is_a_usage_error(tmp_path, capsys):
    from rubrica.errors import UsageError

    run = _scored_toy_run(tmp_path)
    assert _validate_cli(run, "--rejected", "scn-blocked", stage="score-seal") == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "error: --rejected applies only to --stage score, not 'score-seal'"
    ]
    with pytest.raises(UsageError):
        validate_stage(run, "propose-seal", rejected=["scn-blocked"])


def test_a_named_id_that_is_no_scenario_is_a_usage_error(tmp_path, capsys):
    run = _scored_toy_run(tmp_path)
    _rejection_part(run)
    assert _validate_cli(run, "--rejected", "scn-blocked", "scn-nowhere") == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "error: --rejected names scn-nowhere, which is not a scenario in 02-scenarios.json"
    ]


@pytest.mark.parametrize("damage", ["missing", "not-json", "not-a-list"])
def test_a_scenario_list_the_check_cannot_use_is_exit_2(tmp_path, capsys, damage):
    """02-scenarios.json is code output: propose-seal writes it, so no score
    re-dispatch could repair it."""
    run = _scored_toy_run(tmp_path)
    _rejection_part(run)
    if damage == "missing":
        run.scenarios.unlink()
    elif damage == "not-json":
        run.scenarios.write_text("{", encoding="utf-8")
    else:
        write_json(run.scenarios, {"scenarios": {}})
    assert _validate_cli(run, "--rejected", "scn-blocked") == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert str(run.scenarios) in captured.err


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
@pytest.mark.parametrize("which", ["scenarios", "part"])
def test_an_unreadable_scenario_list_or_part_is_exit_2(tmp_path, capsys, which):
    run = _scored_toy_run(tmp_path)
    part = _rejection_part(run)
    path = run.scenarios if which == "scenarios" else part
    path.chmod(0)
    try:
        code = _validate_cli(run, "--rejected", "scn-blocked")
    finally:
        path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert str(path) in captured.err


def test_a_part_that_does_not_parse_is_the_schema_gate_s_finding_alone(tmp_path, capsys):
    """The part is model output, so a part that does not parse stays the score gate's
    one finding, as without --rejected: the repair rewrites it, and the next gate
    compares it."""
    run = _scored_toy_run(tmp_path)
    run.score_part(1).write_text("{", encoding="utf-8")
    findings = validate_stage(run, "score", rejected=["scn-blocked"])
    assert [(f.artifact, f.layer) for f in findings] == [(run.score_part(1), "schema")]
