import json

import pytest

from rubrica.artifacts import write_json
from rubrica.validate import ARTIFACT_SCHEMAS, CONFIG_KINDS, schema_dir, validate_artifact
from tests.builders import (
    minimal_expected,
    minimal_manifest,
    minimal_scenarios,
    minimal_seed,
    minimal_trial,
    minimal_verdict,
)
from tests.toy import toy_world_model


def _findings(tmp_path, kind, payload):
    path = tmp_path / f"{kind}.json"
    write_json(path, payload)
    return validate_artifact(path, kind)


def test_minimal_seed_is_valid(tmp_path):
    assert _findings(tmp_path, "seed", minimal_seed()) == []


def test_seed_must_have_at_least_one_collection(tmp_path):
    assert _findings(tmp_path, "seed", minimal_seed(collections={}))


def test_seed_collection_must_be_an_array_of_objects(tmp_path):
    assert _findings(tmp_path, "seed", minimal_seed(collections={"jobs": [1, 2]}))


def test_seed_permits_arbitrary_entity_fields(tmp_path):
    payload = minimal_seed(collections={"anything": [{"whatever": {"nested": True}}]})
    assert _findings(tmp_path, "seed", payload) == []


def test_minimal_expected_is_valid(tmp_path):
    assert _findings(tmp_path, "expected", minimal_expected()) == []


def test_data_assertion_without_grounding_is_rejected(tmp_path):
    payload = minimal_expected()
    del payload["assertions"][0]["grounded_in"]
    assert _findings(tmp_path, "expected", payload)


def test_data_assertion_may_not_carry_a_capability_id(tmp_path):
    payload = minimal_expected()
    payload["assertions"][0]["capability_id"] = "cap-find-jobs"
    assert _findings(tmp_path, "expected", payload)


def test_trajectory_assertion_without_a_capability_id_is_rejected(tmp_path):
    payload = minimal_expected()
    del payload["assertions"][1]["capability_id"]
    assert _findings(tmp_path, "expected", payload)


def test_trajectory_assertion_may_not_carry_grounding(tmp_path):
    payload = minimal_expected()
    payload["assertions"][1]["grounded_in"] = {"seed_pointer": "/collections/jobs/0"}
    assert _findings(tmp_path, "expected", payload)


def test_answer_excludes_is_grounded_like_other_data_assertions(tmp_path):
    payload = minimal_expected()
    payload["assertions"] = [
        {
            "kind": "answer_excludes",
            "target": "answer",
            "value": "root cause",
            "rationale": "the log does not support a root-cause claim",
            "grounded_in": {"seed_pointer": "/collections/jobs/0/error_msg"},
        }
    ]
    assert _findings(tmp_path, "expected", payload) == []


def test_assertion_kind_is_closed(tmp_path):
    payload = minimal_expected()
    payload["assertions"][0]["kind"] = "answer_matches_regex"
    assert _findings(tmp_path, "expected", payload)


def test_seed_pointer_must_be_a_json_pointer(tmp_path):
    payload = minimal_expected()
    payload["assertions"][0]["grounded_in"]["seed_pointer"] = "collections.jobs[0]"
    assert _findings(tmp_path, "expected", payload)


def test_expected_needs_at_least_one_assertion(tmp_path):
    assert _findings(tmp_path, "expected", minimal_expected(assertions=[]))


def test_negative_expectations_is_not_a_field(tmp_path):
    payload = minimal_expected()
    payload["negative_expectations"] = [{"statement": "no root cause claimed"}]
    assert _findings(tmp_path, "expected", payload)


def test_minimal_verdict_is_valid(tmp_path):
    assert _findings(tmp_path, "verdict", minimal_verdict()) == []


def test_ambiguity_claim_requires_the_second_answer(tmp_path):
    payload = minimal_verdict(uniquely_determined=False, verdict="re-seed")
    assert _findings(tmp_path, "verdict", payload)


def test_ambiguity_claim_with_an_alternative_is_valid(tmp_path):
    payload = minimal_verdict(
        uniquely_determined=False,
        verdict="re-seed",
        alternative_answers=[
            {"answer": "Job 90421 failed.", "world_consistent_reason": "also outside the window"}
        ],
    )
    assert _findings(tmp_path, "verdict", payload) == []


def test_verdict_notes_may_not_be_empty(tmp_path):
    assert _findings(tmp_path, "verdict", minimal_verdict(notes=""))


def test_the_flags_enum_holds_both_difficulty_directions_and_nothing_else(tmp_path):
    """Renamed from `..._overstated_is_the_only_flag` for the unrecordable
    understatement (docs/design/findings.md).

    The old name *was* the specification, and the specification was wrong: an
    overstated difficulty wastes a tool call, an understated one mislabels a
    scenario in the shipped suite, and only the harmless direction had a member.
    Both members are asserted here and an invented third is still rejected --
    `additionalProperties: false` does not reach inside an enum, so without the
    negative half a `flags` array could carry anything. Six cases in all: empty,
    each singleton, both orderings of the pair, a duplicate, and an invented
    member.
    """
    assert _findings(tmp_path, "verdict", minimal_verdict(flags=["too_easy"]))
    assert _findings(tmp_path, "verdict", minimal_verdict(flags=["difficulty_overstated"])) == []
    assert _findings(tmp_path, "verdict", minimal_verdict(flags=["difficulty_understated"])) == []
    assert _findings(tmp_path, "verdict", minimal_verdict(flags=[])) == []
    # Both at once is rejected, in either order. **This reverses the first ruling
    # on it**, which permitted the pair on the grounds that exclusivity is a
    # semantic judgment and belongs outside layer 1. Two measurements overturned
    # that:
    #
    # First, the consequence. A verdict carrying both flags with `found` 1 against
    # a `hop_depth` of 2 passes layer 1, passes `check-refs` with exit 0 and no
    # finding, and surfaces nowhere at all -- `summary.scenarios` recomputes both
    # booleans from the two numbers and never reads this array, `emit` and `brief`
    # never read it, and `review.confidence_band` only tests truthiness. So the
    # claim that "a human reads the contradiction" was false: no report renders
    # the field.
    #
    # Second, the premise. Exclusivity here is *structural* -- it constrains one
    # array's shape, naming no other artifact and appealing to no meaning, the
    # same register as the `uniqueItems` line above it. CLAUDE.md's prohibition is
    # about layer 2 asserting that a claim *supports* an element; it is not about
    # array shape, and this schema already carries a strictly more semantic layer-1
    # rule in the `allOf` that requires `alternative_answers` when
    # `uniquely_determined` is false.
    #
    # And leaving it permissive made the skill's own §2 statement of the
    # exclusivity decorative: a rule the adversary is told to follow with nothing
    # enforcing it, which is the shape the argument for the layer-2 mirror
    # rejected.
    both = ["difficulty_overstated", "difficulty_understated"]
    assert _findings(tmp_path, "verdict", minimal_verdict(flags=both))
    assert _findings(tmp_path, "verdict", minimal_verdict(flags=both[::-1])), (
        "order must not matter: a `contains`-based constraint that fired on only "
        "one ordering would let the contradiction through half the time"
    )
    assert _findings(tmp_path, "verdict", minimal_verdict(flags=["difficulty_understated"] * 2))


# -- world model: claims on the three child element defs (the read-coverage variance) --
def _world_with_a_gap() -> dict:
    """The golden world model plus one gap, so all three sites are reachable.

    `tests/fixtures/toy/` deliberately keeps `"gaps": []` -- the golden world
    has nothing missing from it, and inventing a gap there would change what
    the fixture teaches. So the gap is added here. Skipping the site instead
    would be the *fixture-cannot-reach* weakness this repo has measured, at
    exactly the def whose claims are the least obvious of the three.
    """
    world = toy_world_model()
    world["gaps"] = [
        {
            "id": "gap-empty-comment-list",
            "subject": "what get_ticket returns for a ticket with no comments",
            "unknown": "whether the comments array comes back empty or the key is absent",
            "why_it_matters": "an oracle over comments cannot be grounded either way",
            "blocks": ["instantiate"],
            # A gap's claims cite the evidence that the *absence matters*, not
            # evidence of the fact that is missing: clm-api-006 is what
            # promises the ticket together with its comments, which is what
            # makes the silence about the empty case a hole rather than a
            # non-question.
            "claims": ["clm-api-006"],
        }
    ]
    return world


def test_a_world_model_with_claims_on_every_child_element_is_valid(tmp_path):
    """The positive direction, and what stops the two below passing vacuously.

    Both of those assert that a *finding* appears. A helper that was invalid
    for some unrelated reason would satisfy them without the schema ever
    requiring anything, so the shape they mutate has to be known-good first.
    """
    assert _findings(tmp_path, "world-model", _world_with_a_gap()) == []


@pytest.mark.parametrize(
    "pointer",
    [
        ("capabilities", 0, "outcome_classes", 0),
        ("entities", 0, "invariants", 0),
        ("gaps", 0),
    ],
)
def test_a_child_element_without_claims_is_rejected(tmp_path, pointer):
    """The three defs that had no `claims` array until the read-coverage variance
    was closed.

    `capability`, `entity`, `actor` and `goal` have always required one. These
    three did not, and `additionalProperties: false` meant a pass could not
    even record provenance voluntarily -- so an invariant's evidence went onto
    its entity, or into `description` prose no counter reads.
    """
    world = _world_with_a_gap()
    node = world
    for key in pointer[:-1]:
        node = node[key]
    del node[pointer[-1]]["claims"]
    assert _findings(tmp_path, "world-model", world), (
        f"a child element at {pointer} with no claims was accepted"
    )


@pytest.mark.parametrize(
    "pointer",
    [
        ("capabilities", 0, "outcome_classes", 0),
        ("entities", 0, "invariants", 0),
        ("gaps", 0),
    ],
)
def test_a_child_element_with_an_empty_claims_array_is_rejected(tmp_path, pointer):
    """minItems 1 comes from $defs/claim_refs, which these now $ref.

    Both directions matter: "the key is present" is not the property. An empty
    array is a pass declaring it has no evidence for an element it declared
    anyway, which is the confabulation every refusal-conditions section warns
    about.
    """
    world = _world_with_a_gap()
    node = world
    for key in pointer[:-1]:
        node = node[key]
    node[pointer[-1]]["claims"] = []
    assert _findings(tmp_path, "world-model", world), (
        f"an empty claims array at {pointer} was accepted"
    )


def test_every_registered_artifact_kind_now_has_a_schema_file():
    """Every kind registered in validate.ARTIFACT_SCHEMAS exists on disk.

    An earlier plan's Task 3 could only assert this for the two schemas it
    created. With that plan's Tasks 4 and 5 landed, the registry and the schema
    directory must agree completely.
    """
    from rubrica.validate import ARTIFACT_SCHEMAS, schema_dir

    for kind, filename in ARTIFACT_SCHEMAS.items():
        assert (schema_dir() / filename).is_file(), kind


# Config kinds (agents, gold, ...) are human-authored, never joined into a run
# path, and carry no id-shaped field -- role is a closed enum, not a segment --
# so there is nothing here for paths.safe_segment's \\A..\\Z convention to apply
# to. They are exempt from the pattern-anchoring check below.
#
# The artifact verifier's task and record graph are exempt too. Their schemas
# check only the root keys and the `contract`, and the verifier checks the rest
# (va.task_problems, va.graph_problems, run by check-refs). Their ids are the
# target's own -- a task id, record ids, edge kinds -- and none is joined into a
# run path, so a pattern there would only refuse what the verifier accepts.
VERIFIER_INPUT_KINDS = frozenset({"artifact-task", "reference"})


@pytest.mark.parametrize(
    "kind", sorted(set(ARTIFACT_SCHEMAS) - CONFIG_KINDS - VERIFIER_INPUT_KINDS)
)
def test_no_schema_pattern_uses_a_caret_dollar_anchor(kind, tmp_path):
    """Python's re lets $ match before a trailing newline; \\Z does not.

    paths.safe_segment uses \\Z, so an id ending in a newline clears layer 1
    and then raises UnsafeSegment, which the CLI maps to exit 2 -- a repairable
    stage defect misreported as a broken harness.
    """
    text = (schema_dir() / ARTIFACT_SCHEMAS[kind]).read_text(encoding="utf-8")
    schema = json.loads(text)
    seen: set[tuple[str, str]] = set()

    def resolve(ref: str, home: str) -> tuple[dict, str]:
        """The subschema `ref` points at, plus the file it now lives in.

        Refs are followed rather than stopped at, because neither the reconcile
        partials nor the triage part schemas own a `pattern` of their own: their
        ids are `world-model-0.1.json#/$defs/id` and `triage-0.1.json#/$defs/id`,
        resolved at validation time through validate._schema_registry. Stopping
        at the ref would make `found` empty for every one of them, and the
        `assert found` guard below -- which is what stops this test passing
        vacuously -- would have to be dropped. This way it keeps its teeth, and
        gains some: a part that pointed at a
        definition anchored with ^ or $ is now caught here too.
        """
        filename, _, pointer = ref.partition("#")
        filename = filename or home
        node = json.loads((schema_dir() / filename).read_text(encoding="utf-8"))
        for part in pointer.lstrip("/").split("/"):
            if part:
                node = node[part.replace("~1", "/").replace("~0", "~")]
        return node, filename

    def patterns(node, home: str):
        """Every string value of a "pattern" key, at any depth, refs followed."""
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "pattern" and isinstance(value, str):
                    yield value
                elif key == "$ref" and isinstance(value, str):
                    if (home, value) in seen:
                        continue  # $defs/machine and friends are self-recursive.
                    seen.add((home, value))
                    target, target_home = resolve(value, home)
                    yield from patterns(target, target_home)
                else:
                    yield from patterns(value, home)
        elif isinstance(node, list):
            for item in node:
                yield from patterns(item, home)

    found = list(patterns(schema, ARTIFACT_SCHEMAS[kind]))
    assert found, f"{kind} declares no patterns; the table in the plan says it should"
    for pattern in found:
        assert not pattern.startswith("^"), f"{kind}: {pattern!r} still uses ^"
        assert not pattern.endswith("$"), f"{kind}: {pattern!r} still uses $"
        assert pattern.startswith("\\A"), f"{kind}: {pattern!r} is not anchored with \\A"


def test_a_scenario_id_ending_in_a_newline_is_rejected(tmp_path):
    payload = minimal_scenarios()
    payload["scenarios"][0]["id"] = "scn-001\n"
    path = tmp_path / "02-scenarios.json"
    write_json(path, payload)
    assert validate_artifact(path, "scenarios") != []


def test_a_seed_pointer_not_starting_with_a_slash_is_rejected(tmp_path):
    payload = minimal_expected()
    payload["assertions"][0]["grounded_in"]["seed_pointer"] = "collections/jobs/0"
    path = tmp_path / "expected.json"
    write_json(path, payload)
    assert validate_artifact(path, "expected") != []


@pytest.mark.parametrize(
    "created_utc",
    [
        "not-a-timestamp",
        "2026-08-06T12:00:00+05:30",
        "2026-08-06 12:00:00Z",
        "2026-08-06T12:00:00Z\n",
    ],
)
def test_a_created_utc_that_is_not_a_utc_stamp_is_rejected(tmp_path, created_utc):
    path = tmp_path / "manifest.json"
    write_json(path, minimal_manifest(created_utc=created_utc))
    assert validate_artifact(path, "manifest") != []


def test_the_canonical_created_utc_is_accepted(tmp_path):
    path = tmp_path / "manifest.json"
    write_json(path, minimal_manifest(created_utc="2026-08-06T12:00:00Z"))
    assert validate_artifact(path, "manifest") == []


# -- trial.json ------------------------------------------------------------------
def test_minimal_trial_is_valid(tmp_path):
    assert _findings(tmp_path, "trial", minimal_trial()) == []


@pytest.mark.parametrize("trial_id", ["bad name", ".hidden", "-leading", "t1\n"])
def test_a_trial_id_that_is_not_a_safe_segment_is_rejected(tmp_path, trial_id):
    """The trial id is the harness run folder's name, and a folder of 07-trials/."""
    assert _findings(tmp_path, "trial", minimal_trial(trial_id=trial_id))


@pytest.mark.parametrize(
    "over",
    [
        {"exit_code": 1.5},
        {"exit_code": None},
        {"error": 1},
        {"duration_s": "1.0"},
        {"token_usage": [10, 5]},
        {"input_sha256": "not-a-digest"},
        {"files": [{"path": "out/i1.txt"}]},
        {"files": [{"path": "out/i1.txt", "sha256": "0" * 64, "size": 1}]},
        {"unscorable": ""},
    ],
)
def test_a_trial_field_of_the_wrong_shape_is_rejected(tmp_path, over):
    assert _findings(tmp_path, "trial", minimal_trial(**over))


@pytest.mark.parametrize(
    ("path", "valid"),
    [
        ("out/i1.txt", True),
        ("report.md/report.md", True),
        ("_modified/.hidden/a..b.txt", True),
        ("/etc/passwd", False),
        ("../x", False),
        ("out/../../x", False),
        ("out/..", False),
        ("./out/i1.txt", False),
        ("out/./i1.txt", False),
        (".", False),
        # A backslash is a file-name character on macOS and Linux, and stays inside files/.
        ("out\\i1.txt", True),
        ("_modified/out\\i1.txt", True),
        ("", False),
    ],
)
def test_a_stored_path_must_stay_inside_files(tmp_path, path, valid):
    """smoke reads files/<path> for each stored file, so a hand edit that names a path
    outside files/ makes trial.json invalid, and the trial is not scored. A name with a
    backslash is a file the agent wrote, and the harness scores it."""
    payload = minimal_trial(files=[{"path": path, "sha256": "1" * 64}])
    assert (_findings(tmp_path, "trial", payload) == []) is valid


@pytest.mark.parametrize(
    ("digests", "valid"),
    [
        ({"input.yaml": "0" * 64, "notes/area-guide.txt": "1" * 64}, True),
        ({}, True),
        ({"../x": "0" * 64}, False),
        ({"/etc/passwd": "0" * 64}, False),
        ({"notes/./x": "0" * 64}, False),
        ({"input.yaml": "not-a-digest"}, False),
        # A case file's name can hold a control character, which a stored path may not.
        ({"notes/a\tb.txt": "0" * 64}, True),
    ],
)
def test_case_digests_name_files_inside_the_case(tmp_path, digests, valid):
    """case_sha256 is optional: a trial imported before it was recorded has none
    (minimal_trial). Its keys are paths inside the case folder: none starts with / or
    has a . or .. part. Unlike a stored path, a key may hold a control character."""
    findings = _findings(tmp_path, "trial", minimal_trial(case_sha256=digests))
    assert (findings == []) is valid
    assert all(finding.pointer.startswith("/case_sha256") for finding in findings)


def test_each_field_the_harness_may_not_write_can_be_null(tmp_path):
    payload = minimal_trial(
        error=None, error_class=None, duration_s=None, cost_usd=None, token_usage=None
    )
    assert _findings(tmp_path, "trial", payload) == []
