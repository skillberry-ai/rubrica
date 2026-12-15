"""Layer 2 over the triage record: reference resolution, nothing semantic.

Spec §6.1 and §10. Every disposition must resolve to a real candidate and vice
versa, and the two decline codes whose whole purpose is to make a loss visible
(`digest_insufficient`, `needs_projection`) must actually be pointed at by
something -- a deficiency or a projection -- or the loss they record is
invisible. The one finding §11 asks for that *is* semantic (matching a
world-model gap's prose to a decline's prose) is deliberately absent here; it
becomes a human-read report in a later task.
"""

from __future__ import annotations

import pytest

from rubrica import phase, refs, validate
from rubrica.artifacts import read_json, write_json
from rubrica.paths import RunPaths


def _run_with(tmp_path, mutate, decline_code="out_of_scope"):
    """A run with a two-candidate catalogue and a matching, clean triage record.

    cap-json is a container (admissible: False) that was exploded into
    elements elsewhere; readme-md is an ordinary admissible candidate.
    cap-json is declined with `decline_code`, and the baseline always carries
    one deficiency and one projection that reference each other, so a test
    that wipes one side of that reference is the only source of a finding.
    """
    run = RunPaths(tmp_path / "run-20260814-213000")
    run.root.mkdir(parents=True)
    catalogue = {
        "schema_version": "0.1",
        "run_id": "run-20260814-213000",
        "created_utc": "2026-08-14T21:30:00Z",
        "request": {
            "target": {"name": "t", "interface": "i"},
            "objective": "breadth",
            "corpus_roots": ["/tmp/c"],
            "limits": {"max_rounds": 2, "max_scenarios": 128},
        },
        "policy": {
            "exclusion_reasons": ["binary"],
            "explode_min_elements": 3,
            "explode_min_common_keys": 3,
            "digest_body_chars": 2000,
            "max_candidates": 500,
        },
        "candidates": [
            {
                "candidate_id": "cap-json",
                "origin": "corpus",
                "path": "cap.json",
                "bytes": 10,
                "sha256": "a" * 64,
                "kind": "trace",
                "admissible": False,
                "digest": {},
            },
            {
                "candidate_id": "readme-md",
                "origin": "corpus",
                "path": "README.md",
                "bytes": 20,
                "sha256": "b" * 64,
                "kind": "design_doc",
                "admissible": True,
                "digest": {},
            },
        ],
        "excluded": [],
    }
    write_json(run.catalogue, catalogue)

    triage = {
        "schema_version": "0.1",
        "run_id": "run-20260814-213000",
        "objective_review": {
            "declared_objective": "breadth",
            "supported": True,
            "surfaces": [
                {
                    "name": "docs",
                    "evidence": ["readme-md"],
                    "weight": {"candidates": 1, "bytes": 20},
                }
            ],
        },
        "dispositions": [
            {
                "candidate_id": "cap-json",
                "disposition": "decline",
                "reason_code": decline_code,
                "reason": "a container, not evidence on its own",
                "authority": "triage",
            },
            {
                "candidate_id": "readme-md",
                "disposition": "admit",
                "reason": "the only description of the target's purpose",
                "authority": "triage",
            },
        ],
        "deficiencies": [
            {
                "deficiency_id": "def-1",
                "subject": "cap-json",
                "statement": "the digest alone did not show enough to admit it",
            }
        ],
        "projections": [
            {
                "projection_id": "proj-1",
                "closes": ["def-1"],
                "sources": [{"candidate_id": "cap-json", "digest_note": "digest was partial"}],
                "wanted": {
                    "kind": "trace",
                    "statement": "a fuller trace than the digest could show",
                    "why": "needed to ground an assertion",
                },
                "method": {"confidence": "medium", "steps": ["re-read cap-json in full"]},
                "acceptance": {"classifies_as": "trace", "prose": "shows the full call and result"},
                "boundary": "does not cover other candidates",
            }
        ],
    }
    mutate(triage, catalogue)
    write_json(run.triage, triage)
    return run


def _run_with_triage(tmp_path, *, dispositions, candidates):
    """A run directory holding only 00-catalogue.json and 00-triage.json.

    check_triage reads exactly those two, so this is the whole fixture it needs --
    and building it by hand rather than through build_toy_run is what lets a
    disposition list no writer produces yet be checked at all.
    """
    run = RunPaths(tmp_path / "run-20260914-000000")
    run.root.mkdir(parents=True)
    write_json(
        run.catalogue,
        {
            "schema_version": "0.1",
            "run_id": run.root.name,
            "candidates": [{"candidate_id": cid, "kind": "other"} for cid in candidates],
        },
    )
    write_json(
        run.triage,
        {"schema_version": "0.1", "run_id": run.root.name, "dispositions": dispositions},
    )
    return run


def test_a_clean_record_has_no_findings(tmp_path):
    assert refs.check_triage(_run_with(tmp_path, lambda t, c: None)) == []


def test_a_candidate_with_no_disposition_is_a_finding(tmp_path):
    """The coverage requirement is the whole mechanism.

    Without it, 'declined' and 'never considered' are the same absence -- which
    is exactly the confusion that left four parsec gaps indistinguishable from
    gaps nothing could close.
    """

    def mutate(triage, catalogue):
        triage["dispositions"] = [
            d for d in triage["dispositions"] if d["candidate_id"] != "readme-md"
        ]

    findings = refs.check_triage(_run_with(tmp_path, mutate))
    assert findings and "readme-md" in str(findings[0])


def test_a_disposition_for_an_unknown_candidate_is_a_finding(tmp_path):
    """Triage cannot invent a candidate; a candidate it wishes existed is a
    deficiency."""

    def mutate(triage, catalogue):
        triage["dispositions"].append(
            {
                "candidate_id": "invented",
                "disposition": "admit",
                "reason": "x",
                "authority": "triage",
            }
        )

    findings = refs.check_triage(_run_with(tmp_path, mutate))
    assert findings and "invented" in str(findings[0])


def test_two_dispositions_for_one_candidate_is_a_finding(tmp_path):
    def mutate(triage, catalogue):
        triage["dispositions"].append(dict(triage["dispositions"][0]))

    assert refs.check_triage(_run_with(tmp_path, mutate)) != []


def test_a_decline_without_a_reason_code_is_a_finding(tmp_path):
    """Required on declines and forbidden on admits: a conditional constraint,
    so it lives here rather than in an if/then the schema expresses badly."""

    def mutate(triage, catalogue):
        for d in triage["dispositions"]:
            if d["disposition"] == "decline":
                d.pop("reason_code", None)

    assert refs.check_triage(_run_with(tmp_path, mutate)) != []


def test_an_admit_carrying_a_decline_reason_code_is_a_finding(tmp_path):
    def mutate(triage, catalogue):
        for d in triage["dispositions"]:
            if d["disposition"] == "admit":
                d["reason_code"] = "off_objective"

    assert refs.check_triage(_run_with(tmp_path, mutate)) != []


# Every code a decline may legitimately carry: the schema's own enum minus the
# defer code. Read from disk rather than typed out, because a hand-written list
# here would be a second copy of the enum -- and one that could quietly stop
# matching it, which is exactly the drift the test below exists to catch. The
# baseline _run_with record carries the deficiency and the projection that
# `digest_insufficient` and `needs_projection` each need, so every code in this
# list really is clean against it.
_LEGITIMATE_DECLINE_CODES = tuple(
    code
    for code in read_json(validate.schema_dir() / validate.ARTIFACT_SCHEMAS["triage"])["$defs"][
        "decline_reason"
    ]["enum"]
    if code != phase.DEFER_REASON_CODE
)


def test_a_decline_may_not_wear_the_defer_reason_code(tmp_path):
    """The mirror of the defer clause, and the collapse arriving from the other side.

    `deferred_to_phase` shares the decline enum for $ref economy -- `reason_code`
    is one field with one $ref -- so neither layer 1 nor the part overlay (which
    restricts `disposition` and `authority`, not `reason_code`) can tell the halves
    apart. Measured before this clause existed: a decline carrying
    `deferred_to_phase` was clean at both layers.

    What it would cost: the manifest's `deferred_count` counts `disposition ==
    "defer"`, so such a record reports zero deferrals while the gate-0 brief files
    the input under a decline reason code -- on the motivating run, 68 inputs
    reported as judged useless, which is the misreport `defer` was made a distinct
    disposition to prevent.
    """

    def mutate(triage, catalogue):
        for d in triage["dispositions"]:
            if d["disposition"] == "decline":
                d["reason_code"] = phase.DEFER_REASON_CODE

    findings = refs.check_triage(_run_with(tmp_path, mutate))
    assert len(findings) == 1
    assert findings[0].pointer == "/dispositions/0/reason_code"
    assert phase.DEFER_REASON_CODE in findings[0].message


@pytest.mark.parametrize("code", _LEGITIMATE_DECLINE_CODES)
def test_a_decline_carrying_a_real_decline_code_stays_clean(tmp_path, code):
    """The positive control, without which the clause above is not a guard.

    A check written as "a decline's code must be one of these seven" instead of
    "must not be the defer code" would also pass the test above, and would then
    reject the next code added to the enum for no reason. Every legitimate code
    is asserted clean, including the two whose own clauses fire when the record
    has nothing pointing at them.
    """
    assert refs.check_triage(_run_with(tmp_path, lambda t, c: None, decline_code=code)) == []


def test_a_digest_insufficient_decline_with_no_deficiencies_at_all_is_a_finding(tmp_path):
    """Spec §6.1: the two codes whose purpose is to make a loss visible would
    otherwise be the quietest way to lose something. A decline nothing points at
    reads exactly like a decline that was fine.

    Renamed from ..._unreferenced_by_a_deficiency_...: that name claims a
    strength this check does not have. triage-0.1.json's deficiencies[] carries
    no candidate-reference field (deficiency_id, subject, statement, optional
    closed_by -- none names a candidate_id), so this check can only ask "does a
    deficiency exist at all", never "does one actually reference *this*
    candidate". needs_projection has the field it needs
    (projections[].sources[].candidate_id) and is checked at that strength
    below; this one stays the weak form because there is nothing stronger to
    check mechanically without matching decline prose to deficiency prose,
    which is semantic and out of bounds for layer 2."""

    def mutate(triage, catalogue):
        triage["deficiencies"] = []

    findings = refs.check_triage(_run_with(tmp_path, mutate, decline_code="digest_insufficient"))
    assert findings and "digest_insufficient" in str(findings[0])


def test_a_needs_projection_decline_unreferenced_by_a_projection_is_a_finding(tmp_path):
    def mutate(triage, catalogue):
        triage["projections"] = []

    assert refs.check_triage(_run_with(tmp_path, mutate, decline_code="needs_projection")) != []


def test_a_needs_projection_decline_whose_projection_names_a_different_candidate_is_a_finding(
    tmp_path,
):
    """The strong half of the asymmetry above: a projection existing is not
    enough if it is not *this* candidate's projection. The baseline projection
    sources cap-json (the declined candidate); repointing its one source at
    readme-md -- a real candidate, just not the declined one -- leaves the
    projections array non-empty while the decline is still unreferenced. A
    check that only asked "is projections[] non-empty" would miss this."""

    def mutate(triage, catalogue):
        triage["projections"][0]["sources"][0]["candidate_id"] = "readme-md"

    findings = refs.check_triage(_run_with(tmp_path, mutate, decline_code="needs_projection"))
    assert findings and "needs_projection" in str(findings[0])


def test_a_projection_closing_an_unknown_deficiency_is_a_finding(tmp_path):
    def mutate(triage, catalogue):
        triage["projections"][0]["closes"] = ["def-nope"]

    findings = refs.check_triage(_run_with(tmp_path, mutate))
    assert findings and "def-nope" in str(findings[0])


def test_a_projection_source_that_is_not_a_candidate_is_a_finding(tmp_path):
    def mutate(triage, catalogue):
        triage["projections"][0]["sources"][0]["candidate_id"] = "ghost"

    assert refs.check_triage(_run_with(tmp_path, mutate)) != []


def test_an_admitted_inadmissible_candidate_is_a_finding(tmp_path):
    """A container is in the catalogue so a reader can see where elements came
    from. Admitting it hands one stage every record at once."""

    def mutate(triage, catalogue):
        for d in triage["dispositions"]:
            if d["candidate_id"] == "cap-json":
                d["disposition"] = "admit"
                d.pop("reason_code", None)

    findings = refs.check_triage(_run_with(tmp_path, mutate))
    assert findings and "admissible" in str(findings[0])


def test_zero_admits_is_a_finding_naming_the_triage_record(tmp_path):
    """An empty admitted set is a scoping failure, not a triage result -- and it
    is exit 1 against 00-triage.json, repairable by re-dispatching, never exit 2."""

    def mutate(triage, catalogue):
        for d in triage["dispositions"]:
            d["disposition"] = "decline"
            d["reason_code"] = "off_objective"

    findings = refs.check_triage(_run_with(tmp_path, mutate))
    assert findings and "00-triage.json" in str(findings[0].artifact)


def test_an_absent_triage_record_is_not_a_finding(tmp_path):
    """Spec §7.1 again: a run built through intake --input never had one."""
    run = RunPaths(tmp_path / "run-20260814-213000")
    run.root.mkdir(parents=True)
    assert refs.check_triage(run) == []


def test_check_triage_never_raises_on_a_malformed_document(tmp_path):
    """check_all runs on whatever is on disk, ahead of validate --stage triage
    rejecting the same document.

    A hashable-keyed lookup on candidate_id, deficiency_id or projection_id
    would raise TypeError the moment one of those holds a list or a dict
    instead of the string the schema requires -- turning a repairable stage
    defect into exit 2, the one thing the exit-code contract forbids. None of
    these shapes is schema-valid; the point is that layer 2 must not be the
    thing that discovers that by crashing.
    """
    run = RunPaths(tmp_path / "run-20260814-213000")
    run.root.mkdir(parents=True)
    write_json(run.catalogue, {"candidates": "not-a-list"})
    write_json(
        run.triage,
        {
            "dispositions": [
                {"candidate_id": ["nope"], "disposition": "admit"},
                "not-a-dict",
            ],
            "deficiencies": [{"deficiency_id": {"x": 1}}],
            "projections": [{"projection_id": ["nope"], "closes": 5, "sources": "not-a-list"}],
        },
    )
    assert isinstance(refs.check_triage(run), list)


def test_a_defer_is_neither_an_admit_nor_a_decline(tmp_path):
    """The branch this repo shipped before `defer` existed was `if decline: ...
    else: admits += 1`, and both halves of that `else` were wrong about a defer.

    Measured on the record below before the fix: `check-refs` reported
    "reason_code names a decline; an admit has none" against a correct triage
    record -- exit 1 naming the wrong defect, the exit-code contract's third rule
    -- and counted the defer toward `admits`, so a record admitting nothing and
    deferring everything passed the empty-admitted-set scoping check that exists
    to catch exactly that.
    """
    run = _run_with_triage(
        tmp_path,
        dispositions=[
            {
                "candidate_id": "src",
                "disposition": "admit",
                "reason": "declares the tool surface",
                "priority": 1,
                "authority": "triage",
            },
            {
                "candidate_id": "trace-json",
                "disposition": "defer",
                "reason_code": "deferred_to_phase",
                "reason": "trace is deferred in phase 1",
                "authority": "policy",
            },
        ],
        candidates=["src", "trace-json"],
    )
    assert refs.check_triage(run) == []


def test_a_defer_without_the_defer_reason_code_is_a_finding(tmp_path):
    """The other direction, so the clause above is a guard and not a hole. A defer
    carrying a *decline's* code is the shape that would let a stage smuggle a
    judgment ("no_evidence_value") in under a policy's label, and the finding names
    the reason_code pointer rather than the disposition because the code is the
    field that is wrong."""
    run = _run_with_triage(
        tmp_path,
        dispositions=[
            {
                "candidate_id": "src",
                "disposition": "admit",
                "reason": "declares the tool surface",
                "priority": 1,
                "authority": "triage",
            },
            {
                "candidate_id": "trace-json",
                "disposition": "defer",
                "reason_code": "no_evidence_value",
                "reason": "trace is deferred in phase 1",
                "authority": "policy",
            },
        ],
        candidates=["src", "trace-json"],
    )
    findings = refs.check_triage(run)
    assert len(findings) == 1
    assert findings[0].pointer == "/dispositions/1/reason_code"
    assert "deferred_to_phase" in findings[0].message


def test_a_run_that_defers_everything_and_admits_nothing_is_still_a_scoping_failure(tmp_path):
    """The masked check, unmasked. Before the third branch existed the defer below
    incremented `admits`, so this record -- which admits not one candidate -- read
    as clean."""
    run = _run_with_triage(
        tmp_path,
        dispositions=[
            {
                "candidate_id": "trace-json",
                "disposition": "defer",
                "reason_code": "deferred_to_phase",
                "reason": "trace is deferred in phase 1",
                "authority": "policy",
            },
        ],
        candidates=["trace-json"],
    )
    messages = [f.message for f in refs.check_triage(run)]
    assert any("no candidate was admitted" in m for m in messages)


_NEEDS_PROJECTION = (
    "a needs_projection decline must be sourced by a projection naming this candidate, "
    "or its remedy is unstated"
)


@pytest.mark.parametrize("shape", ["oops", 5, ["oops"]], ids=["string", "int", "list-of-string"])
@pytest.mark.parametrize(
    ("field", "audit_expected", "triage_expected"),
    [
        # No usable deficiency: the baseline projection's closes no longer resolves.
        (
            "deficiencies",
            [("00-audit.json", "/projections/0/closes/0", "no such deficiency 'def-1'")],
            [("00-triage.json", "/projections/0/closes", "no such deficiency 'def-1'")],
        ),
        # No usable projection, and so no projection sources the needs_projection
        # decline. check_audit reads declines from staged parts only, which this
        # fixture has none of, so it has nothing to say.
        (
            "projections",
            [],
            [("00-triage.json", "/dispositions/0/reason_code", _NEEDS_PROJECTION)],
        ),
        (
            "sources",
            [],
            [("00-triage.json", "/dispositions/0/reason_code", _NEEDS_PROJECTION)],
        ),
    ],
)
def test_audit_and_triage_read_malformed_deficiencies_and_projections_alike(
    tmp_path, field, shape, audit_expected, triage_expected
):
    """check_audit and check_triage build their deficiency and projected-candidate
    id sets through one shared helper each, so a malformed container must drop the
    same members in both -- pinned to the findings both produced before the two
    hand-written copies were folded into one.
    """

    def mutate(triage, catalogue):
        if field == "sources":
            triage["projections"][0]["sources"] = shape
        else:
            triage[field] = shape

    run = _run_with(tmp_path, mutate, decline_code="needs_projection")
    write_json(run.audit, read_json(run.triage))

    def seen(findings):
        assert {f.layer for f in findings} <= {"refs"}
        return [(f.artifact.name, f.pointer, f.message) for f in findings]

    assert seen(refs.check_audit(run)) == audit_expected
    assert seen(refs.check_triage(run)) == triage_expected
