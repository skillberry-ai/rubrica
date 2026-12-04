"""Satisfying a projection without throwing the run away.

Appending a candidate to the catalogue is the same append-and-record move
02-scenarios.json makes round by round, and a human authoring an admission at
their own gate is what gate 0 is.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rubrica import cli, intake, refs, triage
from rubrica.artifacts import read_json, write_json
from rubrica.errors import UsageError
from rubrica.paths import RunPaths

NOW = datetime(2026, 8, 14, 21, 30, 0, tzinfo=UTC)


def _acceptance() -> dict:
    """The mechanical half of prj-tools' acceptance contract.

    `prose` is the semantic half check_acceptance never touches -- see
    test_structural_acceptance_never_claims_the_file_is_accepted.
    """
    return {
        "classifies_as": "mcp_tool_schema",
        "pointers_required": ["/tools/0/name", "/tools/0/result_shape"],
        "must_contain": ["query_aap2"],
        "must_not_contain": ["TODO"],
        "prose": "Each tool's result_shape truly describes what a caller receives.",
    }


def _catalogue(run_id: str, stamp: datetime) -> dict:
    """One declined candidate, src-notes, the sole source prj-tools projects from."""
    return {
        "schema_version": "0.1",
        "run_id": run_id,
        "created_utc": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "request": {
            "target": {"name": "ticketq", "interface": "mcp"},
            "objective": "breadth",
            "corpus_roots": ["/tmp/rubrica-nonexistent-corpus"],
            "limits": {"max_rounds": 2, "max_scenarios": 128},
        },
        "policy": {
            "exclusion_reasons": ["binary"],
            "explode_min_elements": 2,
            "explode_min_common_keys": 1,
            "digest_body_chars": 2000,
            "max_candidates": 500,
            "max_catalogue_bytes": 1_000_000,
        },
        "candidates": [
            {
                "candidate_id": "src-notes",
                "origin": "corpus",
                "path": "notes.md",
                "root_index": 0,
                "bytes": 42,
                "sha256": "0" * 64,
                "kind": "design_doc",
                "admissible": True,
                "digest": {},
            }
        ],
        "excluded": [],
    }


def _triage_record(run_id: str) -> dict:
    """src-notes declined needs_projection; prj-tools projects from it, closing def-shapes."""
    return {
        "schema_version": "0.1",
        "run_id": run_id,
        "objective_review": {
            "declared_objective": "breadth",
            "supported": True,
            "surfaces": [
                {
                    "name": "tool shapes",
                    "evidence": ["src-notes"],
                    "weight": {"candidates": 1, "bytes": 42},
                }
            ],
        },
        "dispositions": [
            {
                "candidate_id": "src-notes",
                "disposition": "decline",
                "reason_code": "needs_projection",
                "reason": "describes tools in prose; no machine-readable result shape",
                "authority": "triage",
            }
        ],
        "deficiencies": [
            {
                "deficiency_id": "def-shapes",
                "subject": "tool result shapes",
                "statement": "no candidate carries a machine-readable result_shape per tool",
            }
        ],
        "projections": [
            {
                "projection_id": "prj-tools",
                "closes": ["def-shapes"],
                "sources": [{"candidate_id": "src-notes", "digest_note": "prose tool list only"}],
                "wanted": {
                    "kind": "mcp_tool_schema",
                    "statement": "an mcp_tool_schema file with each tool's result_shape",
                    "why": "closes def-shapes",
                },
                "method": {
                    "confidence": "medium",
                    "steps": ["read src-notes", "write one JSON object per tool"],
                },
                "acceptance": _acceptance(),
                "boundary": "no implementation code, only the shapes",
            }
        ],
    }


def _run_with_projection(tmp_path) -> RunPaths:
    run, stamp = intake.mint_run(tmp_path / "runs", now=NOW)
    write_json(run.catalogue, _catalogue(run.root.name, stamp))
    write_json(run.triage, _triage_record(run.root.name))
    return run


def _good(tmp_path) -> Path:
    """A file that meets prj-tools' acceptance contract exactly."""
    path = tmp_path / "tools-list.json"
    path.write_text(
        json.dumps({"tools": [{"name": "query_aap2", "result_shape": {}}]}),
        encoding="utf-8",
    )
    return path


def test_a_file_meeting_every_structural_criterion_is_adopted(tmp_path):
    run = _run_with_projection(tmp_path)
    projected = tmp_path / "tools-list.json"
    projected.write_text(
        json.dumps({"tools": [{"name": "query_aap2", "result_shape": {}}]}), encoding="utf-8"
    )
    assert triage.adopt_projection(run, projection_id="prj-tools", source=projected) == []
    catalogue = read_json(run.catalogue)
    adopted = next(c for c in catalogue["candidates"] if c["origin"] == "projection")
    assert adopted["provenance"]["projection_id"] == "prj-tools"
    assert adopted["kind"] == "mcp_tool_schema"
    # 00-adoptions.json, not 00-triage.json: this call's disposition is
    # triage-seal's to fold into the sealed record, the next time it runs --
    # see test_an_adoption_survives_a_re_seal in test_seal.py for that half.
    adoptions = read_json(run.adoptions)
    entry = next(a for a in adoptions["adoptions"] if a["candidate_id"] == adopted["candidate_id"])
    assert entry["disposition"]["disposition"] == "admit"
    # The human's authority, not triage's -- and recorded as such, so a reader can
    # tell which admissions the gate authored.
    assert entry["disposition"]["authority"] == "human"
    assert entry["projection_id"] == "prj-tools"
    assert entry["closed_deficiency_ids"] == ["def-shapes"]


def test_the_adopted_candidates_digest_is_computed_not_empty(tmp_path):
    """digest.digest_for_path, not `{}` -- gate-brief (a later stage) renders a
    candidate's digest for the human at gate 0, and a re-dispatched rb-triage-rule
    reading its shard fresh would be obliged to decline an empty-digest
    candidate as digest_insufficient, naming the field it needed, for the very
    file a human just manufactured and admitted. That is the failure this test
    pins.

    mcp_tool_schema is not "trace", so digest_for_payload's generic branch
    fires: `{"skeleton": {...}}`, a flat dict keyed by JSON-pointer-shaped
    strings rather than a nested structure -- so the way to confirm it "carries"
    a pointer is membership, not refs.resolve_pointer (which walks nested
    containers, and would not resolve a flat pointer-string key at all). Both
    pointers_required entries land in the skeleton at _SKELETON_DEPTH=3, which
    ties the two halves of the acceptance contract together: the same pointers
    check_acceptance already required resolvable are exactly what triage's own
    reader gets to see.
    """
    run = _run_with_projection(tmp_path)
    assert triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path)) == []
    catalogue = read_json(run.catalogue)
    adopted = next(c for c in catalogue["candidates"] if c["origin"] == "projection")
    assert adopted["digest"]
    skeleton = adopted["digest"]["skeleton"]
    for pointer in _acceptance()["pointers_required"]:
        assert pointer in skeleton, f"{pointer!r} missing from the adopted candidate's skeleton"


def test_the_adopted_run_still_passes_check_all(tmp_path):
    """The seven checks above pin the fields the brief names; this one pins the
    shapes it does not: a wrong provenance, a candidate_id collision, or a
    closes/satisfied_by mismatch would pass every assertion above while still
    leaving the run referentially broken. check_all is the guard that would
    catch what the named-field assertions cannot.

    check_all right after adopt_projection alone, with no seal in between,
    would correctly report the adopted candidate as having no disposition --
    that gap is real and expected until triage-seal next folds
    00-adoptions.json in (see test_seal.py's own coverage of that fold). This
    fixture hand-writes an already-"sealed" 00-triage.json rather than
    staging through survey/triage-slices/triage-seal, so there is no seal to
    run here either -- the fold-in is done by hand instead, exactly what
    seal.py's own fold-in step does, so this test still pins what it always
    pinned: check_all over a *sealed* record that has folded this adoption in.
    """
    run = _run_with_projection(tmp_path)
    assert triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path)) == []
    catalogue = read_json(run.catalogue)
    adopted = next(c for c in catalogue["candidates"] if c["origin"] == "projection")
    adoption = read_json(run.adoptions)["adoptions"][0]

    record = read_json(run.triage)
    record["dispositions"].append(adoption["disposition"])
    for projection in record["projections"]:
        if projection["projection_id"] == adoption["projection_id"]:
            projection["satisfied_by"] = adoption["candidate_id"]
    for deficiency in record["deficiencies"]:
        if deficiency["deficiency_id"] in adoption["closed_deficiency_ids"]:
            deficiency["closed_by"] = adoption["projection_id"]
    write_json(run.triage, record)

    assert refs.check_all(run) == []
    projection = next(p for p in record["projections"] if p["projection_id"] == "prj-tools")
    assert projection["satisfied_by"] == adopted["candidate_id"]


def test_a_projection_id_differing_only_in_case_from_a_candidate_is_suffixed(tmp_path):
    """rb-triage-audit mints projection_id and may capitalise it. Measured:
    `Orders-Capture` beside survey's `orders-capture` was kept as is, and intake
    then copied both into one file on a case-insensitive disk. The used-set is
    keyed by paths.segment_key, so the adopted candidate now gets a suffix."""
    run = _run_with_projection(tmp_path)
    catalogue = read_json(run.catalogue)
    catalogue["candidates"][0]["candidate_id"] = "orders-capture"
    write_json(run.catalogue, catalogue)
    record = read_json(run.triage)
    record["dispositions"][0]["candidate_id"] = "orders-capture"
    record["objective_review"]["surfaces"][0]["evidence"] = ["orders-capture"]
    record["projections"][0]["projection_id"] = "Orders-Capture"
    record["projections"][0]["sources"][0]["candidate_id"] = "orders-capture"
    write_json(run.triage, record)

    assert (
        triage.adopt_projection(run, projection_id="Orders-Capture", source=_good(tmp_path)) == []
    )
    ids = [c["candidate_id"] for c in read_json(run.catalogue)["candidates"]]
    assert ids == ["orders-capture", "Orders-Capture-2"]
    assert refs.check_catalogue(run) == []


def test_a_suffixed_projection_id_at_the_length_limit_stays_within_it(tmp_path):
    """Measured before the fix: candidate `"p"*128` beside projection `"P"*128`
    adopted with no findings and a 130-character candidate_id, so
    00-catalogue.json and 00-adoptions.json then failed their own schema
    (maxLength 128). _unique_artifact_id now trims the base to fit the suffix."""
    from rubrica import validate

    long_id = "p" * 128
    run = _run_with_projection(tmp_path)
    catalogue = read_json(run.catalogue)
    catalogue["candidates"][0]["candidate_id"] = long_id
    write_json(run.catalogue, catalogue)
    record = read_json(run.triage)
    record["dispositions"][0]["candidate_id"] = long_id
    record["objective_review"]["surfaces"][0]["evidence"] = [long_id]
    record["projections"][0]["projection_id"] = long_id.upper()
    record["projections"][0]["sources"][0]["candidate_id"] = long_id
    write_json(run.triage, record)

    assert triage.adopt_projection(run, projection_id=long_id.upper(), source=_good(tmp_path)) == []
    ids = [c["candidate_id"] for c in read_json(run.catalogue)["candidates"]]
    assert ids == [long_id, "P" * 126 + "-2"]
    assert validate.validate_artifact(run.catalogue, "catalogue") == []
    assert validate.validate_artifact(run.adoptions, "adoptions") == []
    assert refs.check_catalogue(run) == []


def test_a_128_character_projection_id_still_gives_a_manifest_that_validates(tmp_path):
    """Measured before the fix: a `"p"*128` projection id plus `.json` was a
    133-character stored_as, so intake reported success and then the manifest
    failed its own schema (maxLength 128). stored_name now trims the stem."""
    from rubrica import validate

    long_id = "p" * 128
    run = _run_with_projection(tmp_path)
    record = read_json(run.triage)
    record["projections"][0]["projection_id"] = long_id
    write_json(run.triage, record)
    assert triage.adopt_projection(run, projection_id=long_id, source=_good(tmp_path)) == []

    adoption = read_json(run.adoptions)["adoptions"][0]
    record = read_json(run.triage)
    record["dispositions"].append(adoption["disposition"])
    for projection in record["projections"]:
        if projection["projection_id"] == adoption["projection_id"]:
            projection["satisfied_by"] = adoption["candidate_id"]
    for deficiency in record["deficiencies"]:
        if deficiency["deficiency_id"] in adoption["closed_deficiency_ids"]:
            deficiency["closed_by"] = adoption["projection_id"]
    write_json(run.triage, record)

    assert intake.admit_from_triage(run) == []
    stored = [a["stored_as"] for a in read_json(run.manifest)["inputs"]]
    assert stored and all(len(name) <= 128 for name in stored)
    assert validate.validate_artifact(run.manifest, "manifest") == []
    # The planned name (collision checks) and the written name agree.
    adopted = next(
        c for c in read_json(run.catalogue)["candidates"] if c["candidate_id"] == long_id
    )
    assert intake.planned_stored_name(adopted, long_id) in stored


def test_a_missing_required_string_is_one_finding_per_failed_check(tmp_path):
    """Exit 1 with findings the worker reads and retries against -- and the same
    findings a future rb-project member would read as its gate."""
    run = _run_with_projection(tmp_path)
    bad = tmp_path / "tools-list.json"
    # Drops must_contain's "query_aap2" AND pointers_required's /tools/0/name --
    # two independent failed checks, so this pins "one finding per check", not
    # just "at least one finding".
    bad.write_text(json.dumps({"tools": [{"result_shape": {}}]}), encoding="utf-8")

    findings = triage.adopt_projection(run, projection_id="prj-tools", source=bad)

    assert len(findings) == 2
    assert all(f.artifact == bad for f in findings)
    assert any("query_aap2" in f.message for f in findings)
    assert any("/tools/0/name" in f.message for f in findings)
    # Nothing was written: a repairable finding must never look like a
    # completed admission.
    assert read_json(run.triage) == _triage_record(run.root.name)


def test_a_forbidden_string_is_a_finding(tmp_path):
    """must_not_contain is the boundary. A projection that dragged in
    implementation defeats the objective it was requested for."""
    run = _run_with_projection(tmp_path)
    bad = tmp_path / "tools-list.json"
    bad.write_text(
        json.dumps(
            {"tools": [{"name": "query_aap2", "result_shape": {}}], "note": "TODO wire this"}
        ),
        encoding="utf-8",
    )

    findings = triage.adopt_projection(run, projection_id="prj-tools", source=bad)

    assert len(findings) == 1
    assert "TODO" in findings[0].message
    assert findings[0].artifact == bad


def test_a_file_of_the_wrong_kind_is_a_finding(tmp_path):
    """classifies_as, checked through intake.classify -- the same classifier
    intake will use, so adoption cannot promise a kind admission then disagrees with."""
    run = _run_with_projection(tmp_path)
    # Otherwise identical to _good()'s content -- passes must_contain,
    # must_not_contain and every pointer -- but intake.classify reads the
    # suffix before it ever looks at the content, so a .md-suffixed file
    # classifies as design_doc regardless of what is inside it. Isolates
    # classifies_as as the one failing check, rather than conflating it with
    # a content failure that would also fail on its own.
    bad = tmp_path / "tools-list.md"
    bad.write_text(
        json.dumps({"tools": [{"name": "query_aap2", "result_shape": {}}]}), encoding="utf-8"
    )

    findings = triage.adopt_projection(run, projection_id="prj-tools", source=bad)

    assert len(findings) == 1
    assert "design_doc" in findings[0].message
    assert "mcp_tool_schema" in findings[0].message


def test_check_only_writes_nothing(tmp_path):
    run = _run_with_projection(tmp_path)
    before = run.catalogue.read_bytes()
    triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path), check_only=True)
    assert run.catalogue.read_bytes() == before


def test_check_only_on_a_failing_file_still_writes_nothing(tmp_path):
    """check_only guards the write path even when acceptance itself would have
    failed anyway -- otherwise this branch would be exercised only by the
    happy path above, and a regression that writes on failure regardless of
    check_only would slip through untested."""
    run = _run_with_projection(tmp_path)
    before_catalogue = run.catalogue.read_bytes()
    before_triage = run.triage.read_bytes()
    bad = tmp_path / "tools-list.json"
    bad.write_text(json.dumps({"tools": [{"result_shape": {}}]}), encoding="utf-8")

    findings = triage.adopt_projection(run, projection_id="prj-tools", source=bad, check_only=True)

    assert findings
    assert run.catalogue.read_bytes() == before_catalogue
    assert run.triage.read_bytes() == before_triage


def test_an_unknown_projection_id_is_a_usage_error(tmp_path):
    """Not a finding: nothing in the run is defective, the caller names something
    that does not exist."""
    run = _run_with_projection(tmp_path)

    with pytest.raises(UsageError, match="prj-nonexistent"):
        triage.adopt_projection(run, projection_id="prj-nonexistent", source=_good(tmp_path))


def test_an_unreadable_source_file_is_a_usage_error(tmp_path):
    """The other UsageError trigger: adopt-projection cannot repair a file that
    is not there to read, so this is a misconfigured invocation, not a
    structural finding against it."""
    run = _run_with_projection(tmp_path)

    with pytest.raises(UsageError):
        triage.adopt_projection(
            run, projection_id="prj-tools", source=tmp_path / "does-not-exist.json"
        )


def test_a_second_call_for_an_already_satisfied_projection_is_a_usage_error(tmp_path):
    """Without this guard, a second call re-runs check_acceptance (which still
    passes -- the file has not changed), mints a *second* candidate,
    appends a *second* valid `admit` disposition, and overwrites
    `satisfied_by` -- silent duplication that neither check_triage nor
    check_catalogue detects, since neither checks "at most one admitted
    candidate per projection_id". The caller most likely to hit this is a
    human at gate 0 retrying a command whose first outcome they were unsure
    about, so the fix is a UsageError naming what already happened, not a
    finding: nothing in the run is defective, the caller is repeating a
    completed action.
    """
    run = _run_with_projection(tmp_path)
    assert triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path)) == []
    before_catalogue = run.catalogue.read_bytes()
    before_triage = run.triage.read_bytes()

    with pytest.raises(UsageError, match="prj-tools"):
        triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path))

    # Neither artifact changed -- not just "no second candidate", the whole
    # byte image, so a second write that happened to be idempotent in content
    # would still be caught.
    assert run.catalogue.read_bytes() == before_catalogue
    assert run.triage.read_bytes() == before_triage


def test_a_projection_missing_its_acceptance_object_is_a_finding_not_a_traceback(tmp_path):
    """projection["acceptance"] used to be a bare index -- on an unvalidated
    triage record (hand-edited, or a future triage-family bug) that raises
    KeyError, and cli.py's adopt-projection dispatch block catches only
    (UsageError, ArtifactError, OSError), so the KeyError would escape
    main() as a traceback: an empty-stdout exit, exactly what the exit-code
    contract's "a 1 must never have empty stdout" rule forbids. A malformed
    triage record is a repairable stage defect, and this function already
    returns findings for check_acceptance's four checks, so a missing
    acceptance object becomes one too, naming the record it actually lives
    in -- never the source file, which is not what is malformed here.
    """
    run = _run_with_projection(tmp_path)
    record = read_json(run.triage)
    del record["projections"][0]["acceptance"]
    write_json(run.triage, record)

    findings = triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path))

    assert len(findings) == 1
    assert findings[0].artifact == run.triage
    assert "acceptance" in findings[0].message
    assert "acceptance" in findings[0].pointer
    assert read_json(run.catalogue) == _catalogue(run.root.name, NOW)


def test_a_catalogue_missing_digest_body_chars_is_a_finding_not_a_traceback(tmp_path):
    """catalogue["policy"]["digest_body_chars"] used to be a bare index too --
    same failure shape, same fix, this time against the catalogue rather than
    the triage record, since that is where policy.digest_body_chars lives.
    """
    run = _run_with_projection(tmp_path)
    catalogue = read_json(run.catalogue)
    del catalogue["policy"]["digest_body_chars"]
    write_json(run.catalogue, catalogue)

    findings = triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path))

    assert len(findings) == 1
    assert findings[0].artifact == run.catalogue
    assert "digest_body_chars" in findings[0].message
    assert "digest_body_chars" in findings[0].pointer
    assert read_json(run.triage) == _triage_record(run.root.name)


def test_structural_acceptance_never_claims_the_file_is_accepted(tmp_path):
    """Whether result_shape truly describes what a caller receives is semantic,
    and the rule against inventing a mechanical check for support applies here as
    it applies to layer 2. The prose criterion is the human's to judge."""
    findings = triage.check_acceptance(_good(tmp_path), _acceptance())
    assert findings == []
    # And the CLI's success line says so:
    assert "structural" in triage.ACCEPTANCE_PASS_MESSAGE.lower()
    assert "accepted" not in triage.ACCEPTANCE_PASS_MESSAGE.lower()


def test_adopt_projection_via_the_cli_prints_the_pass_message_and_exits_clean(tmp_path, capsys):
    run = _run_with_projection(tmp_path)
    good = _good(tmp_path)
    code = cli.main(
        [
            "adopt-projection",
            "--run",
            str(run.root),
            "--projection",
            "prj-tools",
            "--file",
            str(good),
        ]
    )
    assert code == 0
    assert capsys.readouterr().out.strip() == triage.ACCEPTANCE_PASS_MESSAGE
    catalogue = read_json(run.catalogue)
    assert any(c["origin"] == "projection" for c in catalogue["candidates"])


def test_adopt_projection_via_the_cli_reports_findings_at_exit_one(tmp_path, capsys):
    run = _run_with_projection(tmp_path)
    bad = tmp_path / "tools-list.json"
    bad.write_text(json.dumps({"tools": [{"result_shape": {}}]}), encoding="utf-8")
    code = cli.main(
        [
            "adopt-projection",
            "--run",
            str(run.root),
            "--projection",
            "prj-tools",
            "--file",
            str(bad),
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.strip()
    assert read_json(run.triage) == _triage_record(run.root.name)


def test_adopt_projection_via_the_cli_reports_an_unknown_projection_as_exit_two(tmp_path, capsys):
    run = _run_with_projection(tmp_path)
    good = _good(tmp_path)
    code = cli.main(
        [
            "adopt-projection",
            "--run",
            str(run.root),
            "--projection",
            "prj-nonexistent",
            "--file",
            str(good),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err.strip()


def test_a_non_utf8_source_file_is_exit_two_and_leaves_the_catalogue_unchanged(tmp_path, capsys):
    """UnicodeDecodeError is a ValueError, not an OSError, so check_acceptance's
    `except OSError` let it escape main() as a traceback: exit 1, empty stdout.
    An undecodable --file is a usage error, like a missing one."""
    run = _run_with_projection(tmp_path)
    bad = tmp_path / "src.md"
    bad.write_bytes(b"\xff\xfe not utf-8 \x80\x81")
    before = run.catalogue.read_bytes()
    code = cli.main(
        [
            "adopt-projection",
            "--run",
            str(run.root),
            "--projection",
            "prj-tools",
            "--file",
            str(bad),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1
    assert "UTF-8" in lines[0]
    assert run.catalogue.read_bytes() == before


def test_an_acceptance_contract_with_no_classifies_as_is_a_finding_not_a_traceback(tmp_path):
    """`acceptance["classifies_as"]` was a bare index one function away from the
    guard that already existed for `acceptance` itself.

    That is what makes it worth its own test rather than a line in the sweep:
    `adopt_projection` goes to the trouble of returning a finding for a missing
    `acceptance` object (the test above), and then hands what it found to
    `check_acceptance`, which indexed straight into it. Measured with
    `"acceptance": {"prose": "p"}`: KeyError, exit 1, empty stdout.

    The finding names the *source file*, not the triage record, and that is
    deliberate rather than an oversight: every finding check_acceptance produces
    names the manufactured file, because that is what the acceptance contract is
    judged against. The record-level pointer belongs to adopt_projection, which
    owns the "no acceptance object at all" case.
    """
    run = _run_with_projection(tmp_path)
    record = read_json(run.triage)
    record["projections"][0]["acceptance"] = {"prose": "p"}
    write_json(run.triage, record)
    source = _good(tmp_path)

    findings = triage.adopt_projection(run, projection_id="prj-tools", source=source)

    assert findings
    assert all(f.artifact == source for f in findings)
    assert any("classifies_as" in f.message for f in findings)
    # Nothing written: a projection whose acceptance contract cannot be
    # evaluated has not passed it.
    assert read_json(run.catalogue) == _catalogue(run.root.name, NOW)
    assert read_json(run.triage) == record


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("classifies_as", ["mcp_tool_schema"]),
        ("must_contain", [17]),
        ("must_contain", "list_tickets"),
        ("must_not_contain", [17]),
        ("pointers_required", [17]),
        ("pointers_required", "/tools"),
    ],
)
def test_an_acceptance_criterion_of_the_wrong_type_is_reported_never_skipped(
    tmp_path, field, value
):
    """Each of these raised out of main(), or would have checked the wrong thing.

    `needle not in text` raises TypeError on a non-string needle
    ("'in <string>' requires string as left operand"), and `resolve_pointer`
    raises AttributeError on `pointer.startswith` for a non-string pointer --
    both measured escaping cli.main(). The bare-string cases are the quieter
    half: `acceptance.get("must_contain") or []` substitutes only on a *falsy*
    value, so `"list_tickets"` iterated character by character and checked
    twelve one-character criteria instead of the one asked for.

    Reported rather than silently skipped, because check_acceptance returning
    clean is precisely what authorises `adopt_projection` to write to the
    catalogue: a criterion nobody could evaluate must not read as one that
    passed.
    """
    run = _run_with_projection(tmp_path)
    record = read_json(run.triage)
    record["projections"][0]["acceptance"][field] = value
    write_json(run.triage, record)
    source = _good(tmp_path)

    findings = triage.adopt_projection(run, projection_id="prj-tools", source=source)

    assert findings, f"{field}={value!r} must be reported"
    assert any(field in f.message or "classifies as" in f.message for f in findings)
    assert read_json(run.catalogue) == _catalogue(run.root.name, NOW)


def test_a_projections_that_is_not_a_list_is_a_finding_rather_than_exit_two(tmp_path, capsys):
    """A malformed record must be exit 1, never exit 2 -- and this one was 2.

    The distinction the fix turns on: an *absent* or *empty* `projections` with a
    `--projection` on argv is the caller naming something that does not exist,
    which is a usage error at exit 2 and stays one. A `projections` that is not
    a list at all is 00-triage.json being wrong, and
    `triage_record.get("projections") or []` sent it down the same path -- a
    truthy non-list iterates character by character, no character is a dict, so
    the loop found nothing and raised the "no projection" UsageError. A stage
    defect surfacing as 2 makes the orchestrator halt instead of spending its one
    repair attempt.

    Asserted here rather than in test_malformed_artifact_exits.py because that
    file's contract assertion (`code in (0, 1, 2)`) accepts either code by
    design; only naming the required one guards this.
    """
    run = _run_with_projection(tmp_path)
    record = read_json(run.triage)
    record["projections"] = "nope"
    write_json(run.triage, record)

    findings = triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path))

    assert len(findings) == 1
    assert findings[0].artifact == run.triage
    assert findings[0].pointer == "/projections"
    assert read_json(run.catalogue) == _catalogue(run.root.name, NOW)

    code = cli.main(
        [
            "adopt-projection",
            "--run",
            str(run.root),
            "--projection",
            "prj-tools",
            "--file",
            str(_good(tmp_path)),
        ]
    )
    assert code == 1, "a malformed triage record is a repairable stage defect, not exit 2"
    assert capsys.readouterr().out.strip()


def test_an_absent_projections_block_is_still_a_usage_error(tmp_path):
    """The other direction of the branch above: the exit-2 path the fix had to
    preserve. Nothing in the run is defective when a caller names a projection a
    record legitimately does not carry."""
    run = _run_with_projection(tmp_path)
    record = read_json(run.triage)
    record["projections"] = []
    write_json(run.triage, record)

    with pytest.raises(UsageError, match="no projection"):
        triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path))


# The four JSON documents that are not objects. `null` is the one that was
# measured escaping main() as exit 1 with empty stdout and a raw
# AttributeError, but all four take the same `.get` and adopt-projection is one
# of the three cli.py blocks that return before the catch-all's try begins, so
# none of them had anything downstream to turn them into a finding.
_NOT_OBJECTS = ["null", "7", '"hi"', "[]"]


@pytest.mark.parametrize("document", _NOT_OBJECTS)
def test_a_triage_record_that_is_not_an_object_is_a_finding_not_a_traceback(tmp_path, document):
    run = _run_with_projection(tmp_path)
    run.triage.write_text(f"{document}\n", encoding="utf-8")
    findings = triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path))
    # Three separate halves of the exit-code contract, and the reason each is
    # asserted rather than just the first: a finding at all (so this is a 1,
    # not a traceback), a non-empty message (a 1 with empty stdout sends an
    # orchestrator to retry blind), and the offending artifact rather than the
    # run root (a 1 that names the wrong artifact once produced four
    # fabricated findings against a correct world model).
    assert findings, "a non-object triage record produced no finding at all"
    assert all(f.message for f in findings)
    assert [f.artifact for f in findings] == [run.triage]


@pytest.mark.parametrize("document", _NOT_OBJECTS)
def test_a_catalogue_that_is_not_an_object_is_a_finding_not_a_traceback(tmp_path, document):
    """The second door, reached only once acceptance has already passed.

    check_acceptance and the --check-only short-circuit both return ahead of
    the catalogue read, so this guard is not the triage record's guard again
    from a different angle: a run can hold a perfectly good triage record and
    still meet a catalogue it cannot append to.
    """
    run = _run_with_projection(tmp_path)
    run.catalogue.write_text(f"{document}\n", encoding="utf-8")
    findings = triage.adopt_projection(run, projection_id="prj-tools", source=_good(tmp_path))
    assert findings, "a non-object catalogue produced no finding at all"
    assert all(f.message for f in findings)
    assert [f.artifact for f in findings] == [run.catalogue]


@pytest.mark.parametrize(
    "existing_id,existing_path,projection_id",
    [
        ("capture-json-0", "capture.json", "capture-json-0.json"),
        ("orders", "orders.json", "Orders.json"),
    ],
)
def test_a_projection_id_whose_stored_name_collides_is_a_finding(
    tmp_path, existing_id, existing_path, projection_id
):
    """Unique candidate ids are not unique files in 00-inputs/: a projection id
    with a dot, adopted from a suffix-less file, lands on the name an admitted
    candidate is stored under (and `Orders.json` is `orders.json` on macOS).
    Refused against the triage record that minted the id, writing nothing."""
    run = _run_with_projection(tmp_path)
    catalogue = read_json(run.catalogue)
    colliding = dict(catalogue["candidates"][0], candidate_id=existing_id, path=existing_path)
    catalogue["candidates"].append(colliding)
    write_json(run.catalogue, catalogue)
    record = read_json(run.triage)
    # Admitted, so intake would copy it into 00-inputs/ beside the projection.
    record["dispositions"].append(
        {
            "candidate_id": existing_id,
            "disposition": "admit",
            "reason": "carries the trace",
            "authority": "triage",
        }
    )
    record["projections"][0]["projection_id"] = projection_id
    write_json(run.triage, record)
    source = tmp_path / "tool"
    source.write_text(_good(tmp_path).read_text(encoding="utf-8"), encoding="utf-8")
    before = run.catalogue.read_bytes()

    findings = triage.adopt_projection(run, projection_id=projection_id, source=source)
    assert len(findings) == 1
    assert findings[0].artifact == run.triage
    assert findings[0].pointer == "/projections/0/projection_id"
    assert repr(existing_id) in findings[0].message
    assert run.catalogue.read_bytes() == before
    assert not run.adoptions.exists()


def test_a_projection_named_after_its_declined_source_is_adopted(tmp_path):
    """The usual shape: a projection named after the needs_projection source it
    was made from. That source is declined, so intake never copies it, and
    sharing its stored name cannot collide with anything."""
    run = _run_with_projection(tmp_path)
    catalogue = read_json(run.catalogue)
    catalogue["candidates"][0]["candidate_id"] = "capture-json-0"
    catalogue["candidates"][0]["path"] = "capture.json"
    write_json(run.catalogue, catalogue)
    record = read_json(run.triage)
    record["dispositions"][0]["candidate_id"] = "capture-json-0"
    record["objective_review"]["surfaces"][0]["evidence"] = ["capture-json-0"]
    record["projections"][0]["projection_id"] = "capture-json-0.json"
    record["projections"][0]["sources"][0]["candidate_id"] = "capture-json-0"
    write_json(run.triage, record)
    source = tmp_path / "tool"
    source.write_text(_good(tmp_path).read_text(encoding="utf-8"), encoding="utf-8")

    assert triage.adopt_projection(run, projection_id="capture-json-0.json", source=source) == []
    adopted = [a["candidate_id"] for a in read_json(run.adoptions)["adoptions"]]
    assert adopted == ["capture-json-0.json"]


def test_a_projection_colliding_with_an_earlier_adoption_is_a_finding(tmp_path):
    """An earlier adoption is admitted too, though it sits in 00-adoptions.json
    until triage-seal folds it into the triage record."""
    run = _run_with_projection(tmp_path)
    catalogue = read_json(run.catalogue)
    earlier = dict(catalogue["candidates"][0], candidate_id="orders", path="/abs/orders.json")
    catalogue["candidates"].append(earlier)
    write_json(run.catalogue, catalogue)
    write_json(
        run.adoptions,
        {
            "schema_version": "0.1",
            "run_id": run.root.name,
            "adoptions": [
                {
                    "candidate_id": "orders",
                    "disposition": {
                        "candidate_id": "orders",
                        "disposition": "admit",
                        "reason": "structural acceptance passed",
                        "authority": "human",
                    },
                    "projection_id": "prj-orders",
                    "closed_deficiency_ids": ["def-shapes"],
                }
            ],
        },
    )
    record = read_json(run.triage)
    record["projections"][0]["projection_id"] = "Orders.json"
    write_json(run.triage, record)
    source = tmp_path / "tool"
    source.write_text(_good(tmp_path).read_text(encoding="utf-8"), encoding="utf-8")

    findings = triage.adopt_projection(run, projection_id="Orders.json", source=source)
    assert len(findings) == 1
    assert findings[0].pointer == "/projections/0/projection_id"
    assert "'orders'" in findings[0].message


def test_a_suffix_less_projection_with_a_distinct_stored_name_is_still_adopted(tmp_path):
    run = _run_with_projection(tmp_path)
    source = tmp_path / "tool"
    source.write_text(_good(tmp_path).read_text(encoding="utf-8"), encoding="utf-8")
    assert triage.adopt_projection(run, projection_id="prj-tools", source=source) == []
