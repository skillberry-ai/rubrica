import json

import pytest

from rubrica.artifacts import write_json
from rubrica.paths import RunPaths
from rubrica.refs import UNSET, check_all, check_instances, check_verdicts, resolve_pointer
from rubrica.suite import verify
from tests.builders import (
    JUDGING_ON,
    MINIMAL_INPUT_BYTES,
    MINIMAL_INPUT_NAME,
    minimal_claims,
    minimal_expected,
    minimal_manifest,
    minimal_scenarios,
    minimal_seed,
    minimal_verdict,
    minimal_world_model,
)


def _run(tmp_path, *, seed=None, expected=None, verdict=None, world=None, sid="scn-001"):
    run = RunPaths(tmp_path)
    write_json(run.claims("aap2-api"), minimal_claims())
    write_json(run.world_model, world if world is not None else minimal_world_model())
    write_json(run.scenarios, minimal_scenarios())
    write_json(run.seed(sid), seed if seed is not None else minimal_seed())
    write_json(run.expected(sid), expected if expected is not None else minimal_expected())
    if verdict is not None:
        write_json(run.verdict(sid), verdict)
    return run


# -- pointer resolver ---------------------------------------------------
def test_pointer_resolves_nested_objects_and_arrays():
    doc = {"collections": {"jobs": [{"job_id": 7}]}}
    assert resolve_pointer(doc, "/collections/jobs/0/job_id") == 7


def test_empty_pointer_is_the_whole_document():
    doc = {"a": 1}
    assert resolve_pointer(doc, "") == doc


def test_pointer_unescapes_rfc6901_sequences():
    assert resolve_pointer({"a/b": {"c~d": 1}}, "/a~1b/c~0d") == 1


@pytest.mark.parametrize(
    "pointer",
    ["/collections/absent", "/collections/jobs/9", "/collections/jobs/x", "/collections/jobs/0/x"],
)
def test_unresolvable_pointers_return_unset(pointer):
    doc = {"collections": {"jobs": [{"job_id": 7}]}}
    assert resolve_pointer(doc, pointer) is UNSET


def test_pointer_without_a_leading_slash_raises():
    with pytest.raises(ValueError):
        resolve_pointer({"a": 1}, "a")


# "²" is a digit to str.isdigit() and not to int(), and int() refuses a string
# of more than 4300 digits, even one that is an RFC 6901 index. None of these
# is an index resolve_pointer reads, so none of them resolves.
_NOT_AN_INDEX = ["²", "1" * 4301, "0" * 4300 + "1"]


@pytest.mark.parametrize("token", _NOT_AN_INDEX, ids=["superscript", "long", "long-zeros"])
def test_an_index_int_cannot_read_does_not_resolve(token):
    doc = {"collections": {"jobs": [{"job_id": 7}]}}
    assert resolve_pointer(doc, f"/collections/jobs/{token}/job_id") is UNSET


def test_a_canonical_index_resolves_and_a_leading_zero_does_not():
    """resolve_pointer and the artifact path's seed walk share one rule, since
    the seed walk calls resolve_pointer: "1" is the index 1, and "01" is no
    RFC 6901 index at all."""
    doc = {"collections": {"jobs": [{"job_id": 7}, {"job_id": 8}]}}
    assert resolve_pointer(doc, "/collections/jobs/1/job_id") == 8
    assert resolve_pointer(doc, "/collections/jobs/01/job_id") is UNSET
    assert resolve_pointer(doc, "/collections/jobs/2") is UNSET


@pytest.mark.parametrize("token", _NOT_AN_INDEX, ids=["superscript", "long", "long-zeros"])
def test_a_seed_pointer_with_an_index_int_cannot_read_is_a_finding(tmp_path, capsys, token):
    """A hand-edited expected.json passes layer 1, which checks only that the
    pointer starts with "/". check-refs then gives a finding on the file, the
    pointer does not resolve, and never an [internal] line."""
    from rubrica.cli import main

    expected = minimal_expected()
    pointer = f"/collections/jobs/{token}/job_id"
    expected["assertions"][0]["grounded_in"]["seed_pointer"] = pointer
    run = _run(tmp_path, expected=expected)
    assert [(f.artifact, f.pointer, f.message) for f in check_instances(run)] == [
        (
            run.expected("scn-001"),
            "/assertions/0/grounded_in/seed_pointer",
            f"{pointer} does not resolve in this scenario's seed",
        )
    ]
    # A manifest and the input it names: check-refs refuses a folder that holds
    # neither manifest.json nor 00-catalogue.json as "not a run" (exit 2).
    write_json(run.manifest, minimal_manifest())
    run.input_file(MINIMAL_INPUT_NAME).parent.mkdir(parents=True, exist_ok=True)
    run.input_file(MINIMAL_INPUT_NAME).write_bytes(MINIMAL_INPUT_BYTES)
    assert main(["check-refs", "--run", str(run.root)]) == 1
    out = capsys.readouterr().out
    assert "[internal]" not in out
    assert (
        f"[refs] {run.expected('scn-001')}#/assertions/0/grounded_in/seed_pointer: "
        f"{pointer} does not resolve in this scenario's seed\n"
    ) in out


# -- seed conformance ---------------------------------------------------
def test_a_conformant_instance_has_no_findings(tmp_path):
    assert check_instances(_run(tmp_path)) == []


def test_an_instance_for_no_such_scenario_is_reported(tmp_path):
    run = _run(tmp_path, sid="scn-ghost")
    assert any("scn-ghost" in f.message for f in check_instances(run))


def test_an_instance_for_a_scenario_marked_duplicate_is_reported(tmp_path):
    run = _run(tmp_path)
    payload = minimal_scenarios()
    payload["scenarios"][0]["status"] = "duplicate"
    payload["scenarios"][0]["duplicate_of"] = "scn-000"
    write_json(run.scenarios, payload)
    findings = check_instances(run)
    assert any("'duplicate'" in f.message and "judged" in f.message for f in findings)


def test_an_instance_for_a_rejected_scenario_is_tolerated(tmp_path):
    """The state the design spec's reject path prescribes, so not a finding.

    challenge marks a scenario `rejected` in 02-scenarios.json *after* it has
    been instantiated and judged, and the instance directory stays as the record
    the honest-hole report is built from. Reporting it made check-refs
    permanently dirty with no repair able to clear it. See refs.JUDGED_STATUSES.
    """
    run = _run(tmp_path)
    payload = minimal_scenarios()
    payload["scenarios"][0]["status"] = "rejected"
    payload["scenarios"][0]["rejected_reason"] = "out_of_scope"
    write_json(run.scenarios, payload)
    assert check_instances(run) == []


def test_an_instance_for_a_still_proposed_scenario_is_reported(tmp_path):
    """score has not judged this scenario yet, so instantiate jumped the gun."""
    run = _run(tmp_path)
    payload = minimal_scenarios()
    payload["scenarios"][0]["status"] = "proposed"
    write_json(run.scenarios, payload)
    findings = check_instances(run)
    assert any("'proposed'" in f.message and "judged" in f.message for f in findings)


@pytest.mark.parametrize("status", ["proposed", "duplicate"])
def test_an_unfit_status_yields_exactly_one_finding_per_instance(tmp_path, status):
    """`rejected` is deliberately absent: it is judged, so it is admitted."""
    run = _run(tmp_path)
    payload = minimal_scenarios()
    payload["scenarios"][0]["status"] = status
    payload["scenarios"][0]["duplicate_of"] = "scn-001"
    write_json(run.scenarios, payload)
    findings = [f for f in check_instances(run) if "judged" in f.message]
    assert len(findings) == 1
    assert findings[0].artifact == run.instance_dir("scn-001")


# -- fan-out completeness -----------------------------------------------
def test_an_active_scenario_with_no_instance_directory_is_reported(tmp_path):
    """The instantiate fan-out's missing member: a sibling landed, this one wrote nothing."""
    scenarios = minimal_scenarios()
    second = dict(scenarios["scenarios"][0])
    second["id"] = "scn-002"
    scenarios["scenarios"].append(second)
    run = _run(tmp_path)
    write_json(run.scenarios, scenarios)
    findings = check_instances(run)
    assert len(findings) == 1
    assert findings[0].artifact == run.instances_dir
    assert "scn-002" in findings[0].message
    assert "has no instance directory on disk" in findings[0].message


def test_a_rejected_scenario_with_no_instance_directory_is_not_reported(tmp_path):
    """The exclusion `rejected` earns, and the regression this file already shipped once.

    A rejected scenario reaches that status by either of two prescribed routes:
    score can rule it `rejected` during the loop, in which case instantiate was
    never dispatched for it and it has no directory at all, or challenge can
    reject it after the fact, in which case it has one. Requiring a directory
    would make check-refs permanently dirty in the first state, with no repair
    able to clear it -- which is the failure JUDGED_STATUSES' own comment
    records having shipped.
    """
    scenarios = minimal_scenarios()
    second = dict(scenarios["scenarios"][0])
    second["id"] = "scn-002"
    second["status"] = "rejected"
    second["rejected_reason"] = "out_of_scope"
    scenarios["scenarios"].append(second)
    run = _run(tmp_path)
    write_json(run.scenarios, scenarios)
    assert not run.instance_dir("scn-002").exists()
    assert check_instances(run) == []


def test_an_active_scenario_is_not_reported_before_the_instances_directory_exists(tmp_path):
    """The guard: with no 04-instances/ at all the run has not reached instantiate, and
    reporting every active scenario there would spend the orchestrator's one repair attempt
    on a phantom."""
    run = RunPaths(tmp_path)
    write_json(run.claims("aap2-api"), minimal_claims())
    write_json(run.world_model, minimal_world_model())
    write_json(run.scenarios, minimal_scenarios())
    assert not run.instances_dir.exists()
    assert check_instances(run) == []


# -- unsafe instance directory names ------------------------------------
def test_an_unsafe_instance_directory_name_is_a_finding_not_an_exception(tmp_path):
    """A stage that wrote a badly-named directory is repairable at exit 1.

    Before this was partitioned in paths.py, the later run.seed(sid) call
    raised UnsafeSegment from inside check_instances; cli.py catches ValueError
    and returned 2, telling the orchestrator the harness was misconfigured.
    """
    run = _run(tmp_path)
    (run.instances_dir / "scn 001").mkdir(parents=True, exist_ok=True)
    findings = check_instances(run)
    assert any("'scn 001'" in f.message and "scenario id" in f.message for f in findings)
    assert all(f.layer == "refs" for f in findings)


def test_an_unsafe_instance_directory_is_filed_against_the_instances_directory(tmp_path):
    run = _run(tmp_path)
    (run.instances_dir / "scn 001").mkdir(parents=True, exist_ok=True)
    unsafe = [f for f in check_instances(run) if "scn 001" in f.message]
    assert len(unsafe) == 1
    assert unsafe[0].artifact == run.instances_dir


def test_an_unsafe_directory_does_not_discard_the_other_instances_findings(tmp_path):
    """One bad name must not cost the operator every other finding.

    The repair prompt gets the whole list, so losing the valid instance's
    genuine defect to an unrelated bad directory name is the real damage.
    """
    expected = minimal_expected()
    expected["assertions"][0]["grounded_in"]["seed_pointer"] = "/collections/jobs/9/job_id"
    run = _run(tmp_path, expected=expected)
    (run.instances_dir / "scn 001").mkdir(parents=True, exist_ok=True)
    messages = [f.message for f in check_instances(run)]
    assert any("scn 001" in m for m in messages)
    assert any("does not resolve" in m for m in messages)


@pytest.mark.parametrize("name", ["scn 001", ".hidden", "scn:001", "-leading"])
def test_check_all_survives_an_unsafe_instance_directory(tmp_path, name):
    run = _run(tmp_path)
    (run.instances_dir / name).mkdir(parents=True, exist_ok=True)
    assert any(repr(name) in f.message for f in check_all(run))


def test_a_seed_collection_the_world_model_does_not_declare_is_reported(tmp_path):
    seed = minimal_seed(collections={"widgets": [{"x": 1}]})
    assert any("widgets" in f.message for f in check_instances(_run(tmp_path, seed=seed)))


def test_a_record_missing_a_declared_field_is_reported(tmp_path):
    seed = minimal_seed(collections={"jobs": [{"job_id": 1, "status": "failed"}]})
    findings = check_instances(_run(tmp_path, seed=seed))
    assert any("controller" in f.message for f in findings)


def test_a_record_with_an_undeclared_field_is_reported(tmp_path):
    seed = minimal_seed(
        collections={
            "jobs": [{"job_id": 1, "status": "failed", "controller": "prod0", "invented": 1}]
        }
    )
    findings = check_instances(_run(tmp_path, seed=seed))
    assert any("invented" in f.message for f in findings)


def test_a_field_of_the_wrong_declared_type_is_reported(tmp_path):
    seed = minimal_seed(
        collections={"jobs": [{"job_id": "one", "status": "failed", "controller": "prod0"}]}
    )
    findings = check_instances(_run(tmp_path, seed=seed))
    assert any("job_id" in f.message and "integer" in f.message for f in findings)


def test_a_boolean_does_not_satisfy_an_integer_field(tmp_path):
    seed = minimal_seed(
        collections={"jobs": [{"job_id": True, "status": "failed", "controller": "prod0"}]}
    )
    assert any("job_id" in f.message for f in check_instances(_run(tmp_path, seed=seed)))


def test_a_violated_machine_invariant_is_reported_at_the_invariant_layer(tmp_path):
    world = minimal_world_model()
    world["entities"][0]["invariants"] = [
        {
            "id": "inv-unique-job",
            "statement": "job_id is unique",
            "machine": {"form": "unique", "collection": "jobs", "field": "job_id"},
        }
    ]
    seed = minimal_seed(
        collections={
            "jobs": [
                {"job_id": 1, "status": "failed", "controller": "prod0"},
                {"job_id": 1, "status": "failed", "controller": "prod0"},
            ]
        }
    )
    findings = check_instances(_run(tmp_path, seed=seed, world=world))
    assert any(f.layer == "invariant" and "duplicate" in f.message for f in findings)


# -- the reachability gate ----------------------------------------------
def test_an_unresolvable_seed_pointer_is_reported(tmp_path):
    expected = minimal_expected()
    expected["assertions"][0]["grounded_in"]["seed_pointer"] = "/collections/jobs/9/job_id"
    findings = check_instances(_run(tmp_path, expected=expected))
    assert any("does not resolve" in f.message for f in findings)


def test_an_asserted_value_absent_from_the_seed_is_reported(tmp_path):
    expected = minimal_expected()
    expected["assertions"][0]["value"] = "99999"
    findings = check_instances(_run(tmp_path, expected=expected))
    assert any("not present" in f.message for f in findings)


def test_value_equals_requires_an_exact_match(tmp_path):
    expected = minimal_expected()
    expected["assertions"][0] = {
        "kind": "value_equals",
        "target": "job_id",
        "value": "9042",
        "rationale": "prefix is not equality",
        "grounded_in": {"seed_pointer": "/collections/jobs/0/job_id"},
    }
    findings = check_instances(_run(tmp_path, expected=expected))
    assert any("does not equal" in f.message for f in findings)


def test_answer_excludes_holds_when_the_pointer_resolves_to_nothing(tmp_path):
    expected = minimal_expected()
    expected["assertions"] = [
        {
            "kind": "answer_excludes",
            "target": "answer",
            "value": "root cause",
            "rationale": "the seed carries no error_msg, so no root cause is derivable",
            "grounded_in": {"seed_pointer": "/collections/jobs/0/error_msg"},
        }
    ]
    assert check_instances(_run(tmp_path, expected=expected)) == []


def test_answer_excludes_is_reported_when_the_data_is_actually_there(tmp_path):
    world = minimal_world_model()
    world["entities"][0]["fields"].append({"name": "error_msg", "type": "string"})
    seed = minimal_seed(
        collections={
            "jobs": [
                {
                    "job_id": 90420,
                    "status": "failed",
                    "controller": "prod0",
                    "error_msg": "datastream file not found",
                }
            ]
        }
    )
    expected = minimal_expected()
    expected["assertions"] = [
        {
            "kind": "answer_excludes",
            "target": "answer",
            "value": "root cause",
            "rationale": "claims the data is silent",
            "grounded_in": {"seed_pointer": "/collections/jobs/0/error_msg"},
        }
    ]
    findings = check_instances(_run(tmp_path, seed=seed, expected=expected, world=world))
    assert any("resolves to a value" in f.message for f in findings)


def test_a_trajectory_assertion_naming_an_unknown_capability_is_reported(tmp_path):
    expected = minimal_expected()
    expected["assertions"][1]["capability_id"] = "cap-ghost"
    assert any("cap-ghost" in f.message for f in check_instances(_run(tmp_path, expected=expected)))


def test_a_trajectory_operation_naming_an_unknown_capability_is_reported(tmp_path):
    expected = minimal_expected()
    expected["trajectory"]["operations"][0]["capability_id"] = "cap-ghost"
    assert any("cap-ghost" in f.message for f in check_instances(_run(tmp_path, expected=expected)))


def test_an_expected_document_naming_a_different_scenario_is_reported(tmp_path):
    expected = minimal_expected(scenario_id="scn-002")
    findings = check_instances(_run(tmp_path, expected=expected))
    assert any("scn-002" in f.message for f in findings)


def test_an_expected_whose_discriminating_fact_differs_is_reported(tmp_path):
    """The field is the contract stage 4 builds to; a paraphrase hides a substitution."""
    expected = minimal_expected(discriminating_fact="some prod0 job failed at some point")
    messages = " || ".join(f.message for f in check_instances(_run(tmp_path, expected=expected)))
    assert "discriminating_fact" in messages
    assert "verbatim" in messages


def test_a_matching_discriminating_fact_is_clean(tmp_path):
    scenario_fact = minimal_scenarios()["scenarios"][0]["discriminating_fact"]
    expected = minimal_expected(discriminating_fact=scenario_fact)
    assert check_instances(_run(tmp_path, expected=expected)) == []


def test_a_trajectory_operation_outside_the_scenarios_capability_refs_is_reported(tmp_path):
    """Coverage credits the scenario for cells the instance never exercises."""
    world = minimal_world_model()
    world["capabilities"].append(
        {
            "id": "cap-get-log",
            "operation": "query_aap2.get_job_log",
            "params": [{"name": "job_id", "type": "integer", "required": True}],
            "outcome_classes": [
                {"id": "oc-success", "kind": "success", "description": "log returned"}
            ],
            "claims": ["clm-001"],
            "confidence": "high",
        }
    )
    world["denominator"] = {"version": 1, "capability_cells": 3, "goals": 1}
    expected = minimal_expected(
        discriminating_fact=minimal_scenarios()["scenarios"][0]["discriminating_fact"],
        trajectory={
            "match": "subset",
            "operations": [{"capability_id": "cap-get-log", "args": {"job_id": 90420}}],
        },
    )
    findings = check_instances(_run(tmp_path, world=world, expected=expected))
    assert [f.pointer for f in findings] == ["/trajectory/operations/0/capability_id"]
    assert "the scenario does not claim" in findings[0].message


def test_a_tool_called_assertion_outside_the_capability_refs_is_reported(tmp_path):
    expected = minimal_expected(
        discriminating_fact=minimal_scenarios()["scenarios"][0]["discriminating_fact"]
    )
    expected["assertions"][1]["capability_id"] = "cap-nowhere"
    messages = " || ".join(f.message for f in check_instances(_run(tmp_path, expected=expected)))
    assert "no such capability: cap-nowhere" in messages


def test_a_tool_called_assertion_naming_a_real_capability_outside_the_refs_is_reported(tmp_path):
    """The assertion-level mirror of the trajectory-operations scoping check.

    cap-nowhere (used above) is absent from the world model entirely, so it is
    caught by the sibling "no such capability" branch and never reaches the
    scoping check. This uses a capability that *is* in the world model but is
    not in the scenario's capability_refs, which is the only way to exercise
    the `kind == "tool_called" and capability_id not in scenario_caps` branch.
    """
    world = minimal_world_model()
    world["capabilities"].append(
        {
            "id": "cap-get-log",
            "operation": "query_aap2.get_job_log",
            "params": [{"name": "job_id", "type": "integer", "required": True}],
            "outcome_classes": [
                {"id": "oc-success", "kind": "success", "description": "log returned"}
            ],
            "claims": ["clm-001"],
            "confidence": "high",
        }
    )
    world["denominator"] = {"version": 1, "capability_cells": 3, "goals": 1}
    expected = minimal_expected(
        discriminating_fact=minimal_scenarios()["scenarios"][0]["discriminating_fact"]
    )
    expected["assertions"].append(
        {
            "kind": "tool_called",
            "target": "query_aap2.get_job_log",
            "value": "at least once",
            "rationale": "the scenario never claimed this capability",
            "capability_id": "cap-get-log",
        }
    )
    findings = check_instances(_run(tmp_path, world=world, expected=expected))
    assert [f.pointer for f in findings] == ["/assertions/2/capability_id"]
    assert "the scenario does not claim" in findings[0].message


def test_a_tool_not_called_assertion_may_name_a_capability_outside_the_refs(tmp_path):
    """A forbidden-call check about an unclaimed capability is the point of the kind."""
    world = minimal_world_model()
    world["capabilities"].append(
        {
            "id": "cap-delete-job",
            "operation": "query_aap2.delete_job",
            "params": [{"name": "job_id", "type": "integer", "required": True}],
            "outcome_classes": [{"id": "oc-success", "kind": "success", "description": "deleted"}],
            "claims": ["clm-001"],
            "confidence": "high",
        }
    )
    world["denominator"] = {"version": 1, "capability_cells": 3, "goals": 1}
    expected = minimal_expected(
        discriminating_fact=minimal_scenarios()["scenarios"][0]["discriminating_fact"]
    )
    expected["assertions"].append(
        {
            "kind": "tool_not_called",
            "target": "query_aap2.delete_job",
            "value": "never",
            "rationale": "a read-only triage task must not mutate state",
            "capability_id": "cap-delete-job",
        }
    )
    assert check_instances(_run(tmp_path, world=world, expected=expected)) == []


def test_a_pointer_cannot_reach_another_scenarios_seed(tmp_path):
    """Cross-contamination is impossible by construction, not by convention."""
    run = _run(tmp_path)
    write_json(run.seed("scn-002"), minimal_seed(collections={"jobs": []}))
    write_json(run.expected("scn-002"), minimal_expected(scenario_id="scn-002"))
    payload = minimal_scenarios()
    second = dict(payload["scenarios"][0])
    second["id"] = "scn-002"
    payload["scenarios"].append(second)
    write_json(run.scenarios, payload)
    findings = check_instances(run)
    assert any("scn-002" in str(f.artifact) and "does not resolve" in f.message for f in findings)


# -- verdicts -----------------------------------------------------------
def test_a_matching_verdict_has_no_findings(tmp_path):
    assert check_verdicts(_run(tmp_path, verdict=minimal_verdict())) == []


def test_an_instance_with_no_verdict_is_reported_once_challenge_has_run(tmp_path):
    """The property is "every instance has a verdict", not "verdicts exist".

    Two instances, one verdict: the un-challenged instance is named. A run
    with no verdicts directory at all is the normal post-instantiate state
    and is covered by test_check_all_is_clean_on_an_un_challenged_run.
    """
    run = _run(tmp_path, verdict=minimal_verdict())
    write_json(run.seed("scn-002"), minimal_seed())
    write_json(run.expected("scn-002"), minimal_expected(scenario_id="scn-002"))
    payload = minimal_scenarios()
    second = dict(payload["scenarios"][0])
    second["id"] = "scn-002"
    payload["scenarios"].append(second)
    write_json(run.scenarios, payload)

    findings = check_verdicts(run)
    assert [f.message for f in findings] == ["instance scn-002 has no verdict"]


def test_no_verdicts_directory_means_challenge_has_not_run_yet(tmp_path):
    """The pre-challenge state is not a finding; reporting it burns the
    orchestrator's one repair attempt on a phantom."""
    assert check_verdicts(_run(tmp_path)) == []


def test_a_verdict_naming_a_different_scenario_is_reported(tmp_path):
    run = _run(tmp_path, verdict=minimal_verdict(scenario_id="scn-999"))
    assert any("scn-999" in f.message for f in check_verdicts(run))


def test_an_accept_that_admits_the_test_is_not_derivable_is_reported(tmp_path):
    verdict = minimal_verdict(derivable_without_guessing=False)
    findings = check_verdicts(_run(tmp_path, verdict=verdict))
    assert any("derivable" in f.message for f in findings)


def test_an_accept_that_admits_the_test_is_ambiguous_is_reported(tmp_path):
    verdict = minimal_verdict(
        uniquely_determined=False,
        alternative_answers=[{"answer": "other", "world_consistent_reason": "also fits"}],
    )
    findings = check_verdicts(_run(tmp_path, verdict=verdict))
    assert any("uniquely determined" in f.message for f in findings)


def test_an_easier_than_claimed_test_must_carry_the_flag(tmp_path):
    verdict = minimal_verdict(minimum_tool_calls_found=1)
    findings = check_verdicts(_run(tmp_path, verdict=verdict))
    assert any("difficulty_overstated" in f.message for f in findings)


def test_an_easier_than_claimed_test_with_the_flag_is_accepted(tmp_path):
    verdict = minimal_verdict(minimum_tool_calls_found=1, flags=["difficulty_overstated"])
    assert check_verdicts(_run(tmp_path, verdict=verdict)) == []


def test_a_harder_than_claimed_test_must_carry_the_flag(tmp_path):
    """The mirror of the two checks above, added with the flag for the
    unrecordable understatement (docs/design/findings.md).

    Enforced in layer 2 rather than left to the prompt for the reason the
    overstated direction is: both numbers are in the run, the comparison is
    mechanical, and a rule nothing recomputes is a rule an adversary can omit on a
    verdict that is otherwise correct. It is also *repairable* -- the remedy is a
    flag in `05-verdicts/<sid>.json`, which is `rb-challenge`'s own `writes`, so a
    re-dispatch closes it. That is what distinguishes this finding from the forced
    re-seed the ruling on the unrecordable understatement declined: that one would
    have asked for a `hop_depth` edit in `02-scenarios.json`, which no stage below
    propose may make.
    """
    verdict = minimal_verdict(minimum_tool_calls_found=3)
    findings = check_verdicts(_run(tmp_path, verdict=verdict))
    assert any("difficulty_understated" in f.message for f in findings)
    # The finding names both numbers, so a reader does not have to open two files
    # to see which way round the mismatch went.
    assert any("3" in f.message and "2" in f.message for f in findings)


def test_a_harder_than_claimed_test_with_the_flag_is_accepted(tmp_path):
    verdict = minimal_verdict(minimum_tool_calls_found=3, flags=["difficulty_understated"])
    assert check_verdicts(_run(tmp_path, verdict=verdict)) == []


def test_a_matching_call_count_needs_neither_difficulty_flag(tmp_path):
    """The control both directions share: `found == claimed` warrants no finding.

    `minimal_verdict` and `minimal_scenarios` already agree at 2, so this asserts
    the check is not firing on equality -- a `>=` or `<=` in either comparison
    passes every test above and fails here.

    **Narrowed on review.** The flag-present half asserted `findings == []`, which
    pinned *in* the absence of a converse check: nothing recomputes whether a flag
    that is present is warranted, and a test demanding silence on that shape would
    have to be edited before the check could ever be added -- which is how a guard
    gets deleted instead. So the assertion is scoped to the property this test is
    about, the missing-flag requirement not firing at equality, and says nothing
    about what else a future checker might report there.

    No converse check is owed today, and the reason is that its one consumer errs
    the safe way. `review.confidence_band` is the only reader of the raw `flags`
    array besides this checker, and it tests truthiness: an unwarranted flag
    demotes an otherwise-clean `accept` from "high" to "low", which puts the
    package *into* the human review pool rather than out of it. Nothing else reads
    the array -- `summary.scenarios` recomputes both booleans from the two numbers,
    and `emit` and `brief` never read it.

    **That demotion is held by a test, not merely asserted here:**
    `test_review.test_any_flag_the_schema_allows_costs_an_accept_its_high_band`.
    It was added because this paragraph is an argument resting on one clause of
    another module, and nothing held that clause -- measured, narrowing it to
    `difficulty_overstated` alone left every test in the repository green while
    making the reasoning above silently false. A docstring whose claim no test
    holds is worse than an unpinned rule, because a reader takes it as settled.
    """
    assert check_verdicts(_run(tmp_path, verdict=minimal_verdict())) == []
    for flag in ("difficulty_overstated", "difficulty_understated"):
        findings = check_verdicts(_run(tmp_path, verdict=minimal_verdict(flags=[flag])))
        assert not [f for f in findings if "is required" in f.message], (
            f"an unwarranted {flag} at equal counts must not be reported as a *missing* "
            f"flag; the requirement is on the relation, not on the array: {findings}"
        )


# -- aggregation --------------------------------------------------------
def test_check_all_now_includes_instance_and_verdict_findings(tmp_path):
    """A genuinely warranted verdict finding reaches check_all's output.

    challenge has run — there is a verdicts directory holding one verdict —
    but it names the wrong scenario, so the pairing check fires.
    """
    run = _run(tmp_path, verdict=minimal_verdict(scenario_id="scn-999"))
    assert any("scn-999" in f.message for f in check_all(run))


def test_check_all_is_clean_on_an_un_challenged_run(tmp_path):
    """The state between instantiate and challenge warrants no finding."""
    run = _run(tmp_path)
    assert not run.verdicts_dir.exists()
    assert check_all(run) == []


# -- llm_judge grounding --------------------------------------------------
TOOL_CALLED = minimal_expected()["assertions"][1]


def judge_at(pointer):
    return {
        "kind": "llm_judge",
        "target": "answer",
        "value": "the answer names no job outside the failure window",
        "rationale": "a semantic criterion no substring can express",
        "grounded_in": {"seed_pointer": pointer},
    }


def _judged(tmp_path, *, expected, verdict=None):
    """A run that opted in to judging, so its llm_judge instances are legal."""
    return _run(
        tmp_path,
        expected={**expected, "judging": JUDGING_ON},
        verdict=verdict,
        world=minimal_world_model(judging=JUDGING_ON),
    )


def _judge_findings(tmp_path, pointer):
    expected = minimal_expected(assertions=[judge_at(pointer), TOOL_CALLED])
    return check_instances(_judged(tmp_path, expected=expected))


def test_a_judge_grounded_at_a_real_record_is_clean(tmp_path):
    assert _judge_findings(tmp_path, "/collections/jobs/0") == []


def test_a_judge_grounded_one_past_a_collection_is_clean(tmp_path):
    end = len(minimal_seed()["collections"]["jobs"])
    assert _judge_findings(tmp_path, f"/collections/jobs/{end}") == []


def test_a_judge_grounded_at_a_field_no_record_declares_is_reported(tmp_path):
    """Seed conformance already puts every declared field in every record, so a
    field a record lacks can only be a name the world model does not declare -- a
    typo like `stauts` for `status`. The same pointer on a value_equals is
    reported; an absent value is anchored at the record itself."""
    for pointer in ("/collections/jobs/0/nofield", "/collections/jobs/0/stauts"):
        findings = _judge_findings(tmp_path, pointer)
        assert [f.pointer for f in findings] == ["/assertions/0/grounded_in/seed_pointer"]


@pytest.mark.parametrize(
    "grounded_in",
    ["<absent>", None, "a string", {}, {"seed_pointer": 7}, {"seed_pointer": "collections/jobs/0"}],
    ids=["absent", "null", "string", "empty", "int-pointer", "no-leading-slash"],
)
def test_a_malformed_judge_grounding_is_a_finding_on_expected_not_a_crash(tmp_path, grounded_in):
    judge = judge_at("/collections/jobs/0")
    if grounded_in == "<absent>":
        del judge["grounded_in"]
    else:
        judge["grounded_in"] = grounded_in
    run = _judged(tmp_path, expected=minimal_expected(assertions=[judge, TOOL_CALLED]))
    findings = check_instances(run)
    assert [(f.artifact, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "/assertions/0/grounded_in/seed_pointer")
    ]


def test_a_malformed_judge_grounding_in_a_judging_off_run_gets_both_findings(tmp_path):
    """The crash hid every other finding, including the judging-off one."""
    judge = judge_at("/collections/jobs/0")
    del judge["grounded_in"]
    run = _run(tmp_path, expected=minimal_expected(assertions=[judge, TOOL_CALLED]))
    pointers = sorted(f.pointer for f in check_instances(run))
    assert pointers == ["/assertions/0/grounded_in/seed_pointer", "/assertions/0/kind"]


@pytest.mark.parametrize(
    "pointer",
    [
        "/collections/nope/0",
        "/collections/jobs/99",
        "/collections/nope",
        "/nope",
        "/collections/jobs/",
    ],
)
def test_a_judge_grounded_nowhere_in_the_seed_is_reported(tmp_path, pointer):
    findings = _judge_findings(tmp_path, pointer)
    assert any("not an absence inside an existing collection" in f.message for f in findings)
    assert any(f.pointer == "/assertions/0/grounded_in/seed_pointer" for f in findings)


def test_a_judge_criterion_is_never_substring_checked(tmp_path):
    pointer = "/collections/jobs/0/job_id"
    judge = judge_at(pointer)
    assert judge["value"] not in str(minimal_seed())
    assert _judge_findings(tmp_path, pointer) == []
    equals = {**judge, "kind": "value_equals"}
    findings = check_instances(
        _judged(tmp_path, expected=minimal_expected(assertions=[equals, TOOL_CALLED]))
    )
    assert any("does not equal" in f.message for f in findings)


def test_a_judge_pointer_with_an_empty_last_segment_on_a_record_is_reported(tmp_path):
    """`/collections/jobs/0/` names the record's "" field, which no seed record has.

    The depth rule alone accepted it as "a missing field of a record": the parent
    resolves to a dict at depth 3. An empty key is a typo, not a named absence.
    """
    findings = _judge_findings(tmp_path, "/collections/jobs/0/")
    assert [f.pointer for f in findings] == ["/assertions/0/grounded_in/seed_pointer"]


def test_a_judge_pointer_at_a_missing_collection_level_key_is_reported(tmp_path):
    """Depth 2 (`/collections/<missing>`) is a collection that does not exist, not a
    missing field of a record -- the depth >= 3 floor is what keeps it out."""
    findings = _judge_findings(tmp_path, "/collections/nope")
    assert [f.pointer for f in findings] == ["/assertions/0/grounded_in/seed_pointer"]


# -- judge_checks ---------------------------------------------------------
JUDGE = judge_at("/collections/jobs/0")


def _check(index, **over):
    entry = {
        "assertion_index": index,
        "decidable": True,
        "reference_satisfies": True,
        "blind_answer_satisfies": True,
        "trap_fails": True,
        "note": "the reference meets it, the trap does not",
    }
    entry.update(over)
    return entry


def _judged_run(tmp_path, assertions, judge_checks=None):
    verdict = minimal_verdict()
    if judge_checks is not None:
        verdict["judge_checks"] = judge_checks
    expected = minimal_expected(assertions=assertions)
    return _judged(tmp_path, expected=expected, verdict=verdict)


def _judge_check_findings(tmp_path, assertions, judge_checks=None):
    return [
        (f.artifact.name, f.pointer, f.message)
        for f in check_verdicts(_judged_run(tmp_path, assertions, judge_checks))
    ]


def test_one_check_per_judge_assertion_is_clean(tmp_path):
    assertions = [TOOL_CALLED, JUDGE, {**JUDGE, "value": "the answer names prod0"}]
    assert _judge_check_findings(tmp_path, assertions, [_check(2), _check(1)]) == []


def test_a_verdict_in_the_wrong_hop_unit_still_has_its_judge_checks_checked(tmp_path):
    """check_verdicts stops early (`continue`) on a verdict that records the wrong
    minimum_* field for its scenario's hop unit. judge_checks is independent of the
    unit, so it runs first: a verdict wrong in both ways gets both findings."""
    run = _judged_run(tmp_path, [TOOL_CALLED, JUDGE], judge_checks=[])
    verdict = json.loads(run.verdict("scn-001").read_text())
    verdict["minimum_rules_found"] = verdict.pop("minimum_tool_calls_found")
    write_json(run.verdict("scn-001"), verdict)
    pointers = [f.pointer for f in check_verdicts(run)]
    assert "/minimum_rules_found" in pointers
    assert any(p.startswith("/judge_checks") for p in pointers)


@pytest.mark.parametrize("judge_checks", [None, []])
def test_no_judge_and_no_checks_is_clean(tmp_path, judge_checks):
    assert _judge_check_findings(tmp_path, [TOOL_CALLED], judge_checks) == []


@pytest.mark.parametrize("judge_checks", [None, []])
def test_a_judge_assertion_with_no_checks_is_reported(tmp_path, judge_checks):
    findings = _judge_check_findings(tmp_path, [TOOL_CALLED, JUDGE], judge_checks)
    assert findings == [
        (
            "scn-001.json",
            "/judge_checks",
            "no judge_checks entry for the llm_judge assertion at /assertions/1 of "
            "expected.json; record exactly one per llm_judge assertion, keyed by its "
            "0-based assertion_index",
        )
    ]


def test_one_unchecked_judge_among_two_is_named(tmp_path):
    assertions = [JUDGE, TOOL_CALLED, JUDGE]
    findings = _judge_check_findings(tmp_path, assertions, [_check(0)])
    assert [(p, m.split(";")[0]) for _, p, m in findings] == [
        (
            "/judge_checks",
            "no judge_checks entry for the llm_judge assertion at /assertions/2 of expected.json",
        )
    ]


def test_a_duplicate_check_is_reported_at_the_second_entry(tmp_path):
    findings = _judge_check_findings(tmp_path, [TOOL_CALLED, JUDGE], [_check(1), _check(1)])
    assert findings == [
        (
            "scn-001.json",
            "/judge_checks/1/assertion_index",
            "assertion_index 1 is already checked by /judge_checks/0; record exactly one "
            "entry per llm_judge assertion",
        )
    ]


@pytest.mark.parametrize(
    ("index", "why"),
    [
        (0, "names a tool_called assertion, not an llm_judge one"),
        (7, "names no assertion: expected.json has 2"),
    ],
)
def test_a_check_not_pointing_at_a_judge_is_reported(tmp_path, index, why):
    findings = _judge_check_findings(tmp_path, [TOOL_CALLED, JUDGE], [_check(1), _check(index)])
    assert findings == [
        ("scn-001.json", "/judge_checks/1/assertion_index", f"assertion_index {index} {why}")
    ]


def test_checks_without_any_judge_assertion_are_reported(tmp_path):
    findings = _judge_check_findings(tmp_path, [TOOL_CALLED], [_check(0)])
    assert findings == [
        (
            "scn-001.json",
            "/judge_checks",
            "the verdict records judge_checks but expected.json carries no llm_judge "
            "assertion; omit judge_checks or leave it empty",
        )
    ]


def test_an_unreadable_expected_skips_the_judge_check_comparison(tmp_path):
    """check_instances already reports a missing expected.json against that file; a
    second finding here would blame the verdict for an instance defect."""
    run = _judged_run(tmp_path, [TOOL_CALLED, JUDGE])
    run.expected("scn-001").unlink()
    assert check_verdicts(run) == []


def test_a_verdict_with_malformed_checks_does_not_raise(tmp_path):
    """Nothing orders validate before check-refs, so a non-object entry or a
    non-integer index must be a finding, not a traceback."""
    findings = _judge_check_findings(
        tmp_path, [TOOL_CALLED, JUDGE], [3, {"assertion_index": "1"}, _check(1)]
    )
    assert [p for _, p, _ in findings] == [
        "/judge_checks/0",
        "/judge_checks/1/assertion_index",
    ]


# -- rb-instantiate Invariant 9: no judge-only instance --------------------------
def test_an_instance_whose_every_assertion_is_a_judge_is_one_finding_on_expected(tmp_path):
    """A model call alone must never be the whole oracle: rb-instantiate's Invariant 9
    requires at least one deterministic assertion. The case a gate can decide
    without reading prose is the instance whose assertions are all llm_judge."""
    run = _judged(
        tmp_path,
        expected=minimal_expected(assertions=[judge_at("/collections/jobs/0")] * 2),
    )
    findings = check_instances(run)
    assert [(f.artifact, f.pointer) for f in findings] == [(run.expected("scn-001"), "/assertions")]
    assert "llm_judge" in findings[0].message and "Invariant 9" in findings[0].message
    assert "deterministic assertion" in findings[0].message


def test_a_judge_only_instance_exits_1_with_its_line_on_stdout(tmp_path, capsys):
    from rubrica import cli

    run = _judged(tmp_path, expected=minimal_expected(assertions=[judge_at("/collections/jobs/0")]))
    # A manifest and the input it names, so the folder is a run: every --run
    # subcommand refuses one with neither manifest.json nor 00-catalogue.json.
    write_json(run.manifest, minimal_manifest(judging=JUDGING_ON))
    run.input_file(MINIMAL_INPUT_NAME).parent.mkdir(parents=True, exist_ok=True)
    run.input_file(MINIMAL_INPUT_NAME).write_bytes(MINIMAL_INPUT_BYTES)
    assert cli.main(["check-refs", "--run", str(run.root)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert "expected.json" in lines[0] and "/assertions" in lines[0]


def test_a_judge_beside_any_other_assertion_is_not_judge_only(tmp_path):
    assert _judge_findings(tmp_path, "/collections/jobs/0") == []


# -- the judging opt-in ------------------------------------------------------------
def test_a_judge_in_a_run_with_judging_off_is_one_finding_naming_the_assertion(tmp_path):
    """Off is the default: a world model with no `judging` block admits no llm_judge,
    so a grader never calls a model the run did not ask for."""
    run = _run(tmp_path, expected=minimal_expected(assertions=[TOOL_CALLED, JUDGE]))
    findings = check_instances(run)
    assert [(f.artifact, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "/assertions/1/kind")
    ]
    assert "judging off" in findings[0].message
    assert "deterministic" in findings[0].message


def test_a_decisive_mark_in_a_run_with_judging_off_is_one_finding(tmp_path):
    """A mark acts only beside a judge, and rb-instantiate writes none with judging
    off; a stray one misstates what the test checks, so it is reported where the
    author can remove it."""
    expected = minimal_expected()
    expected["trajectory"]["operations"][0]["decisive"] = True
    run = _run(tmp_path, expected=expected)
    findings = check_instances(run)
    assert [(f.artifact, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "/trajectory/operations/0/decisive")
    ]
    assert "judging off" in findings[0].message


def test_a_decisive_mark_in_an_instance_with_no_judge_is_one_finding_with_judging_on(tmp_path):
    """With judging on, a mark beside no llm_judge acts on nothing: verify.py reads a
    mark only in a contract with a judge. rb-instantiate writes marks only beside a
    judge, so one here is reported, as it is with judging off."""
    expected = minimal_expected()
    expected["trajectory"]["operations"][0]["decisive"] = True
    run = _judged(tmp_path, expected=expected)
    findings = check_instances(run)
    assert [(f.artifact, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "/trajectory/operations/0/decisive")
    ]
    assert "llm_judge" in findings[0].message


@pytest.mark.parametrize("args", [{}, None], ids=["empty", "missing"])
def test_a_decisive_operation_with_no_args_is_one_finding(tmp_path, args):
    """A decisive operation with no args matches any call to its tool, so a write
    to the wrong record would pass it and never cap."""
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    operation = expected["trajectory"]["operations"][0]
    operation["decisive"] = True
    if args is None:
        operation.pop("args", None)
    else:
        operation["args"] = args
    run = _judged(tmp_path, expected=expected)
    findings = [f for f in check_instances(run) if f.pointer.endswith("/args")]
    assert [(f.artifact, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "/trajectory/operations/0/args")
    ]
    assert "any call" in findings[0].message


def test_a_decisive_operation_that_names_only_fixed_args_is_one_finding(tmp_path):
    """A decisive operation whose every arg is its binding's fixed_arg names nothing
    that picks a record, so any call to the tool matches it."""
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    operation = expected["trajectory"]["operations"][0]
    operation["decisive"] = True
    operation["args"] = {"action": "find_jobs"}
    run = _judged(tmp_path, expected=expected)
    findings = [f for f in check_instances(run) if f.pointer.endswith("/args")]
    assert [(f.artifact, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "/trajectory/operations/0/args")
    ]
    assert "fixed" in findings[0].message


@pytest.mark.parametrize(
    ("fixed", "args", "reported"),
    [
        ({"action": "find_jobs", "flag": True}, {"flag": 1}, False),
        ({"action": "find_jobs", "mode": 1}, {"mode": "1"}, True),
        ({"action": "find_jobs", "mode": 1}, {"mode": 1.0}, True),
    ],
    ids=["true-is-not-1", "string-1-is-1", "float-1-is-1"],
)
def test_an_arg_counts_as_fixed_exactly_when_the_verifier_reads_it_so(
    tmp_path, fixed, args, reported
):
    """The fixed-args-only test compares as the verifier does (values_equal), not
    with ==: `true` and 1 are different values to it, while "1" and 1.0 equal 1. So
    an arg the verifier tells apart from the fixed one still picks the record."""
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    operation = expected["trajectory"]["operations"][0]
    operation["decisive"] = True
    operation["args"] = args
    world = minimal_world_model(judging=JUDGING_ON)
    world["capabilities"][0]["binding"]["fixed_args"] = fixed
    run = _run(tmp_path, expected={**expected, "judging": JUDGING_ON}, world=world)
    findings = [f for f in check_instances(run) if "fixed_args" in f.message]
    assert bool(findings) is reported


@pytest.mark.parametrize("empty", [{}, []], ids=["empty-object", "empty-list"])
def test_an_empty_fixed_arg_does_not_refuse_the_decisive_operation(tmp_path, empty):
    """An empty value among the binding's fixed_args is the world model's, which no
    instance can edit, and the operation's own args still pick the record; only an
    empty value in the operation's own args is reported."""
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    expected["trajectory"]["operations"][0]["decisive"] = True
    world = minimal_world_model(judging=JUDGING_ON)
    world["capabilities"][0]["binding"]["fixed_args"] = {"action": "find_jobs", "opts": empty}
    run = _run(tmp_path, expected={**expected, "judging": JUDGING_ON}, world=world)
    assert not [f for f in check_instances(run) if f.pointer.endswith("/args")]


def test_a_decisive_operation_with_a_list_capability_id_does_not_raise(tmp_path):
    """A malformed capability_id on a decisive operation gets the finding any
    operation with that id gets, not a crash that hides every other finding."""
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    operation = expected["trajectory"]["operations"][0]
    operation["decisive"] = True
    operation["capability_id"] = ["cap-find-jobs"]
    run = _judged(tmp_path, expected=expected)
    findings = check_instances(run)
    assert findings
    assert all(f.artifact == run.expected("scn-001") for f in findings)
    assert any("/trajectory/operations/0" in f.pointer for f in findings)


@pytest.mark.parametrize("mark", ["true", 1, None, "yes"], ids=["string", "one", "null", "yes"])
def test_a_non_boolean_decisive_mark_in_a_judged_instance_is_one_finding(tmp_path, mark):
    """emit copies a mark only when it is exactly true, so a "true" written as text
    would ship without its cap and with no word said; check-refs reports it."""
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    expected["trajectory"]["operations"][0]["decisive"] = mark
    run = _judged(tmp_path, expected=expected)
    findings = [f for f in check_instances(run) if f.pointer.endswith("/decisive")]
    assert [(f.artifact, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "/trajectory/operations/0/decisive")
    ]
    assert "true or false" in findings[0].message


@pytest.mark.parametrize("mark", ["true", 1], ids=["string", "one"])
def test_a_non_boolean_mark_does_not_hide_its_own_operations_args_defect(tmp_path, mark):
    """Review round 4: only a mark that was exactly true had its args checked, so
    one operation with a bad mark and no args got the mark finding alone, and the
    args finding only after the mark was fixed. Both now come in one pass."""
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    operation = expected["trajectory"]["operations"][0]
    operation["decisive"] = mark
    operation.pop("args", None)
    run = _judged(tmp_path, expected=expected)
    pointers = {f.pointer for f in check_instances(run) if "/operations/0" in f.pointer}
    assert "/trajectory/operations/0/decisive" in pointers
    assert "/trajectory/operations/0/args" in pointers


def test_a_decisive_operation_with_args_is_clean(tmp_path):
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    expected["trajectory"]["operations"][0]["decisive"] = True
    assert expected["trajectory"]["operations"][0].get("args")
    run = _judged(tmp_path, expected=expected)
    assert not [
        f for f in check_instances(run) if "decisive" in f.pointer or f.pointer.endswith("/args")
    ]


def test_an_explicit_false_is_off_too(tmp_path):
    off = {"llm_judge": False}
    run = _run(
        tmp_path,
        expected=minimal_expected(assertions=[TOOL_CALLED, JUDGE], judging=off),
        world=minimal_world_model(judging=off),
    )
    assert [f.pointer for f in check_instances(run)] == ["/assertions/1/kind"]


def test_a_judge_free_instance_with_judging_on_is_clean(tmp_path):
    """Judging on permits a judge; it never requires one."""
    run = _judged(tmp_path, expected=minimal_expected())
    assert check_instances(run) == []


@pytest.mark.parametrize(
    ("in_world", "in_expected"),
    [(JUDGING_ON, None), (None, JUDGING_ON), (JUDGING_ON, {"llm_judge": False})],
)
def test_an_instance_whose_judging_copy_differs_from_the_world_model_is_reported(
    tmp_path, in_world, in_expected
):
    expected = minimal_expected()
    if in_expected is not None:
        expected["judging"] = in_expected
    world = minimal_world_model() if in_world is None else minimal_world_model(judging=in_world)
    run = _run(tmp_path, expected=expected, world=world)
    findings = check_instances(run)
    assert [(f.artifact, f.pointer) for f in findings] == [(run.expected("scn-001"), "/judging")]
    assert "copy the world model's block verbatim" in findings[0].message


# -- judge_checks on verdicts no stage rewrites at that point -------------------------


@pytest.mark.parametrize("verdict_kind", ["re-seed", "reject"])
def test_a_non_accept_verdict_is_not_held_to_the_current_oracle(tmp_path, verdict_kind):
    """A re-seed verdict stays in 05-verdicts/ while rb-instantiate rebuilds the
    oracle, and check-refs runs before rb-challenge can write a new one. A split,
    added or dropped judge then disagrees with the old entries, and a gate failure
    there sent the repair to rb-instantiate, which cannot write verdicts, halting
    the orchestrator. A step-3 reject never opens the oracle, so it has none."""
    verdict = minimal_verdict(verdict=verdict_kind, notes="n")
    verdict["judge_checks"] = [_check(0)]  # index 0 is now the tool_called
    run = _judged(
        tmp_path, expected=minimal_expected(assertions=[TOOL_CALLED, JUDGE]), verdict=verdict
    )
    assert [f for f in check_verdicts(run) if "judge_checks" in f.pointer] == []


def test_a_non_accept_verdict_still_has_its_present_entries_shape_checked(tmp_path):
    verdict = minimal_verdict(verdict="re-seed", notes="n")
    verdict["judge_checks"] = ["not an object", _check(True)]
    run = _judged(
        tmp_path, expected=minimal_expected(assertions=[TOOL_CALLED, JUDGE]), verdict=verdict
    )
    pointers = [f.pointer for f in check_verdicts(run)]
    assert "/judge_checks/0" in pointers and "/judge_checks/1/assertion_index" in pointers


# -- the judge-only floor is a positive deterministic check -------------------------------

ANSWER_EXCLUDES = {
    "kind": "answer_excludes",
    "value": "90421",
    "rationale": "the near-miss job",
    "grounded_in": {"seed_pointer": "/collections/jobs/9/job_id"},
}
TOOL_NOT_CALLED = {**TOOL_CALLED, "kind": "tool_not_called"}


@pytest.mark.parametrize(
    "other", [ANSWER_EXCLUDES, TOOL_NOT_CALLED], ids=["excludes", "not-called"]
)
def test_a_judge_beside_only_a_negative_check_is_still_judge_only(tmp_path, other):
    """answer_excludes and tool_not_called can only fail an answer, never confirm
    one, so beside them the judge still decides alone."""
    run = _judged(tmp_path, expected=minimal_expected(assertions=[JUDGE, other]))
    assert any(f.pointer == "/assertions" and "positive" in f.message for f in check_instances(run))


# -- judge checks belong to tool instances only --------------------------------------


def _artifact_run(tmp_path):
    from tests.toy_artifact import build_toy_artifact_run

    return build_toy_artifact_run(tmp_path / "runs", upto="challenge")


def test_a_stray_expected_json_on_an_artifact_scenario_sends_no_repair_to_challenge(tmp_path):
    """check_instances names the stray expected.json; check_verdicts must not add a
    /judge_checks finding on the verdict, which would send rb-challenge to repair a
    file it is told never to open for an artifact instance."""
    run = _artifact_run(tmp_path)
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    write_json(run.expected("scn-plan"), expected)
    findings = check_verdicts(run)
    assert not any(
        f.artifact == run.verdict("scn-plan") and f.pointer.startswith("/judge_checks")
        for f in findings
    )


def test_an_artifact_verdict_that_carries_judge_checks_is_one_finding_on_it(tmp_path):
    run = _artifact_run(tmp_path)
    verdict = json.loads(run.verdict("scn-plan").read_text())
    verdict["judge_checks"] = []
    write_json(run.verdict("scn-plan"), verdict)
    findings = [f for f in check_verdicts(run) if f.artifact == run.verdict("scn-plan")]
    assert [f.pointer for f in findings] == ["/judge_checks"]
    assert "artifact-bound" in findings[0].message


def test_a_judge_grounded_at_the_whole_seed_is_reported(tmp_path):
    """The empty pointer resolves to the seed itself, which grounds nothing."""
    findings = _judge_findings(tmp_path, "")
    assert findings and any("/assertions/0" in f.pointer for f in findings)


def _nested(depth):
    value = {"id": "R1"}
    for _ in range(depth - 1):
        value = {"x": value}
    return value


@pytest.mark.parametrize(
    "args",
    [
        {"action": "find_jobs", "controller": {}},
        {"action": "find_jobs", "controller": [{}]},
        {"action": "find_jobs", "ids": []},
        {"action": "find_jobs", "x": {"y": [[]]}},
    ],
    ids=["empty-object", "list-of-empty-object", "empty-list", "deep-empty-list"],
)
def test_a_decisive_operation_with_an_empty_nested_arg_is_one_finding(tmp_path, args):
    """An empty object or list inside a decisive operation's args is matched by
    anything under the lenient comparison, so a write to another record would pass."""
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    operation = expected["trajectory"]["operations"][0]
    operation["decisive"] = True
    operation["args"] = args
    run = _judged(tmp_path, expected=expected)
    findings = [f for f in check_instances(run) if f.pointer.endswith("/args")]
    assert [(f.artifact, f.pointer) for f in findings] == [
        (run.expected("scn-001"), "/trajectory/operations/0/args")
    ]
    assert "empty" in findings[0].message


# The minimal world's binding carries one fixed arg (`"action": "find_jobs"`), and
# the bound counts the args merged with it, so one value below the bound in the
# oracle's own args is at the bound.
_LEAVES = verify.DECISIVE_ARGS_MAX_LEAVES


@pytest.mark.parametrize(
    ("leaves", "reported"),
    [(1, False), (_LEAVES - 1, False), (_LEAVES, True)],
    ids=["one", "at-the-bound", "past-the-bound"],
)
def test_a_decisive_operation_past_the_size_bound_is_one_finding(tmp_path, leaves, reported):
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    operation = expected["trajectory"]["operations"][0]
    operation["decisive"] = True
    operation["args"] = {"items": [{"id": f"R{i}"} for i in range(leaves)]}
    run = _judged(tmp_path, expected=expected)
    findings = [f for f in check_instances(run) if f.pointer.endswith("/args")]
    assert bool(findings) is reported
    if reported:
        assert str(_LEAVES) in findings[0].message


@pytest.mark.parametrize(
    ("depth", "reported"),
    [(32, False), (33, True), (900, True)],
    ids=["at-the-bound", "past-the-bound", "very-deep"],
)
def test_a_decisive_operation_past_the_depth_bound_is_one_finding(tmp_path, depth, reported):
    from rubrica.suite.verify import DECISIVE_ARGS_MAX_DEPTH

    assert DECISIVE_ARGS_MAX_DEPTH == 32
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    operation = expected["trajectory"]["operations"][0]
    operation["decisive"] = True
    operation["args"] = {"record": _nested(depth - 1)} if depth > 1 else {"id": "R1"}
    run = _judged(tmp_path, expected=expected)
    findings = [f for f in check_instances(run) if f.pointer.endswith("/args")]
    assert bool(findings) is reported


@pytest.mark.parametrize(
    ("leaves", "reported"),
    [(_LEAVES - 2, False), (_LEAVES - 1, False), (_LEAVES, True)],
    ids=["below", "at-the-bound-with-fixed-args", "past-the-bound-with-fixed-args"],
)
def test_the_size_bound_counts_the_bindings_fixed_args_too(tmp_path, leaves, reported):
    """The verifier compares a decisive operation's args merged with its binding's
    fixed_args (emit.call_spec), so the bound is checked on the merged args: an
    oracle at the bound beside one fixed value lands one past it in the verifier."""
    expected = minimal_expected(assertions=[TOOL_CALLED, JUDGE])
    operation = expected["trajectory"]["operations"][0]
    operation["decisive"] = True
    operation["args"] = {"items": [f"R{i}" for i in range(leaves)]}
    world = minimal_world_model(judging=JUDGING_ON)
    world["capabilities"][0]["binding"]["fixed_args"] = {"ctx": [{"mode": "bulk"}]}
    run = _run(tmp_path, expected={**expected, "judging": JUDGING_ON}, world=world)
    findings = [f for f in check_instances(run) if f.pointer.endswith("/args")]
    assert bool(findings) is reported
