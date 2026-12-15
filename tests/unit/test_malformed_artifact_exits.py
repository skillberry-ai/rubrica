"""The exit-code contract over *present but malformed* ingestion artifacts.

This file exists because the shape it guards recurred four times on one branch,
and two earlier fix rounds patched individual sites without sweeping the class.
Every case below is one mutation of a readable run's 00-catalogue.json or
00-triage.json -- the two documents gate 0 explicitly invites a human to
hand-edit, so "malformed" here is not a hypothetical corruption but the
expected outcome of an ordinary hand-edit -- driven through `cli.main` and
checked against the contract rather than against a message:

    0  clean
    1  findings, one per line ON STDOUT, never empty
    2  usage error, or an unreadable/misconfigured run

The two invariants that were breached, both stated in cli.py's own docstring:
**a 1 must never have empty stdout** (an exception escaping main() produces
exactly that) and **a stage defect must never surface as 2** (the orchestrator
halts instead of spending its one repair attempt). A third, from
claim-utilisation's ruling and restated at cli.py's gate-brief arm: **a report
command always exits 0 on a readable run**, so an orchestrator reading its exit
code cannot mistake data for a defect.

Deliberately asserting the contract and not the wording. A per-mutation
expected message would pin prose that is free to improve, and would not have
caught any of the eleven real failures -- every one of them was an exception
type nobody had enumerated, which is exactly what a contract-shaped assertion
catches and a message-shaped one does not. The named findings' *specific*
behaviour (which artifact a finding points at, whether a run stays retryable)
is asserted in each module's own test file.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rubrica import cli, survey
from rubrica.artifacts import read_json, write_json
from tests.unit.test_admit import _triage_record

CORPUS = Path(__file__).parent.parent / "fixtures" / "corpus-toy"
NOW = datetime(2026, 8, 14, 21, 30, 0, tzinfo=UTC)


def _retarget(catalogue: dict, root_index) -> None:
    """One candidate's root_index, which indexes request.corpus_roots."""
    for candidate in catalogue["candidates"]:
        if candidate.get("candidate_id") == "readme-md":
            candidate["root_index"] = root_index


def _repriority(triage: dict, value) -> None:
    """One admit gets `value` as its priority and its siblings an integer one.

    Mixing the two is the point: a *uniformly* string priority sorts fine, so a
    mutation that set them all would have measured green against the pre-fix
    code and proved nothing.
    """
    for index, disposition in enumerate(triage["dispositions"]):
        if disposition["disposition"] == "admit":
            disposition["priority"] = value if index == 0 else 1


def _renull_one_admit(triage: dict) -> None:
    """One admit's candidate_id becomes null, its siblings keeping theirs --
    mixed for _repriority's reason: the sort key has to compare the two."""
    for disposition in triage["dispositions"]:
        if disposition["disposition"] == "admit":
            disposition["candidate_id"] = None
            break


# Every mutation is `(label, mutate_catalogue, mutate_triage)`, applied to a
# real surveyed-and-triaged run. A `None` mutator leaves that document as
# survey (or the fixture) wrote it. Each was measured against the pre-fix code;
# ESCAPED marks the ones that took an exception straight out of main().
MUTATIONS: tuple[tuple[str, object, object], ...] = (
    # C1: the whole reason this file exists. Deleting request.target from a
    # surveyed catalogue -- the hand-edit gate 0 authorises -- ESCAPED with
    # KeyError, and left the run permanently unusable afterwards.
    ("catalogue has no request.target", lambda c: c["request"].pop("target"), None),
    ("catalogue has no request.limits", lambda c: c["request"].pop("limits"), None),
    ("catalogue has no created_utc", lambda c: c.pop("created_utc"), None),
    ("catalogue request is a string", lambda c: c.update(request="nope"), None),
    ("catalogue target is a string", lambda c: c["request"].update(target="nope"), None),
    ("catalogue target.name is blank", lambda c: c["request"]["target"].update(name="   "), None),
    ("catalogue max_rounds is zero", lambda c: c["request"]["limits"].update(max_rounds=0), None),
    (
        "catalogue max_scenarios is a string",
        lambda c: c["request"]["limits"].update(max_scenarios="8"),
        None,
    ),
    ("catalogue created_utc is not a stamp", lambda c: c.update(created_utc="yesterday"), None),
    # ESCAPED with TypeError rather than ValueError: strptime raises TypeError
    # when handed a number, which a `except ValueError` guard would have missed.
    ("catalogue created_utc is a number", lambda c: c.update(created_utc=17), None),
    # Sweep: root_index indexes request.corpus_roots with no length check.
    # ESCAPED (IndexError; TypeError for the string form).
    ("catalogue root_index is out of range", lambda c: _retarget(c, 5), None),
    ("catalogue root_index is a string", lambda c: _retarget(c, "0"), None),
    # Sweep: the admits sort key was not a total order. Both ESCAPED (TypeError).
    ("triage priority is a string on one admit", None, lambda t: _repriority(t, "high")),
    ("triage candidate_id is null on one admit", None, _renull_one_admit),
    # I7 and its siblings: element-level `.get` with no isinstance guard.
    ("triage deficiencies carries a string", None, lambda t: t.update(deficiencies=["oops"])),
    ("triage projections carries a string", None, lambda t: t.update(projections=["oops"])),
    # Distinct from the entry above, and the distinction is the whole point: a
    # list *carrying* a string lands at exit 2 by the legitimate "no such
    # projection" path, while a `projections` that is not a list at all is a
    # malformed record -- and that reached the same exit 2, surfacing a stage
    # defect as a misconfigured harness, which makes the orchestrator halt
    # instead of spending its one repair attempt. Sweep fix 6's headline case,
    # unguarded until this line existed.
    ("triage projections is a string", None, lambda t: t.update(projections="nope")),
    ("triage dispositions is a string", None, lambda t: t.update(dispositions="nope")),
    ("triage objective_review is a string", None, lambda t: t.update(objective_review="nope")),
    (
        "triage recommended_objective is a string",
        None,
        lambda t: t["objective_review"].update(recommended_objective="depth"),
    ),
    ("triage sources is a string", None, lambda t: t["projections"][0].update(sources="nope")),
    ("triage closes carries a list", None, lambda t: t["projections"][0].update(closes=[["x"]])),
    (
        "triage acceptance has no classifies_as",
        None,
        lambda t: t["projections"][0].update(acceptance={"prose": "p"}),
    ),
    (
        "triage must_contain carries a number",
        None,
        lambda t: t["projections"][0]["acceptance"].update(must_contain=[17]),
    ),
    (
        "triage pointers_required carries a number",
        None,
        lambda t: t["projections"][0]["acceptance"].update(pointers_required=[17]),
    ),
    ("catalogue candidates is a string", lambda c: c.update(candidates="nope"), None),
    ("catalogue candidates carries a string", lambda c: c.update(candidates=["oops"]), None),
    (
        "catalogue candidate_id is a list",
        lambda c: c["candidates"].append({"candidate_id": ["a"], "origin": "corpus"}),
        None,
    ),
    ("catalogue policy is a string", lambda c: c.update(policy="nope"), None),
    (
        "catalogue digest_body_chars is a bool",
        lambda c: c["policy"].update(digest_body_chars=True),
        None,
    ),
    # Not a JSON document at all. A `bytes` mutator replaces the file's whole
    # content rather than editing the parsed dict: a cut-off hand-edit, and a
    # byte that is not UTF-8. Before T-240 intake --run and adopt-projection
    # exited 2 on these, while a `null` document exited 1 and validate called
    # the same file a stage defect.
    ("catalogue is cut off", b'{"x":', None),
    ("catalogue is not UTF-8", b'{"x": "\xff"}', None),
    ("triage is cut off", None, b'{"x":'),
    ("triage is not UTF-8", None, b'{"x": "\xff"}'),
    # Nested past what CPython's decoder can recurse through: RecursionError,
    # not JSONDecodeError. T-243 moved its catch into read_json itself.
    ("catalogue is nested too deeply", b"[" * 100000, None),
    ("triage is nested too deeply", None, b"[" * 100000),
    # An integer past CPython's 4300-digit limit: a plain ValueError, which
    # intake.read_stage_record re-raised as exit 2 until T-253.
    ("catalogue has a 5000-digit number", b'{"x": ' + b"1" * 5000 + b"}", None),
    ("triage has a 5000-digit number", None, b'{"x": ' + b"1" * 5000 + b"}"),
)


# The exact exit each mutation gives `(intake --run, adopt-projection)`, measured
# and then pinned, so a mutation that drifts from one code to another -- a cut-off
# file going back to 2, a named finding turning into a silent 0 -- goes red here
# rather than hiding inside "any of 0, 1 or 2". A 0 means the mutation touches
# nothing that command reads or relies on: adopt-projection never reads the
# catalogue's request block, and intake --run never reads a projection. The one
# deliberate 2 is "triage projections carries a string": a list holding no
# projection object is the caller naming a projection that does not exist, a
# usage error, unlike "triage projections is a string", where the record itself
# is malformed. Every content defect that stops a command is a 1; 2 is kept for
# what really is usage or the filesystem, which the unreadable and missing cases
# further down pin.
EXPECTED_EXIT: dict[str, tuple[int, int]] = {
    "catalogue has no request.target": (1, 0),
    "catalogue has no request.limits": (1, 0),
    "catalogue has no created_utc": (1, 0),
    "catalogue request is a string": (1, 0),
    "catalogue target is a string": (1, 0),
    "catalogue target.name is blank": (1, 0),
    "catalogue max_rounds is zero": (1, 0),
    "catalogue max_scenarios is a string": (1, 0),
    "catalogue created_utc is not a stamp": (1, 0),
    "catalogue created_utc is a number": (1, 0),
    "catalogue root_index is out of range": (1, 0),
    "catalogue root_index is a string": (1, 0),
    "triage priority is a string on one admit": (0, 0),
    "triage candidate_id is null on one admit": (1, 0),
    "triage deficiencies carries a string": (1, 0),
    "triage projections carries a string": (0, 2),
    "triage projections is a string": (0, 1),
    "triage dispositions is a string": (1, 0),
    "triage objective_review is a string": (0, 0),
    "triage recommended_objective is a string": (0, 0),
    "triage sources is a string": (0, 1),
    "triage closes carries a list": (1, 1),
    "triage acceptance has no classifies_as": (0, 1),
    "triage must_contain carries a number": (0, 1),
    "triage pointers_required carries a number": (0, 1),
    "catalogue candidates is a string": (1, 1),
    "catalogue candidates carries a string": (1, 0),
    "catalogue candidate_id is a list": (0, 0),
    "catalogue policy is a string": (0, 1),
    "catalogue digest_body_chars is a bool": (0, 1),
    "catalogue is cut off": (1, 1),
    "catalogue is not UTF-8": (1, 1),
    "triage is cut off": (1, 1),
    "triage is not UTF-8": (1, 1),
    "catalogue is nested too deeply": (1, 1),
    "triage is nested too deeply": (1, 1),
    "catalogue has a 5000-digit number": (1, 1),
    "triage has a 5000-digit number": (1, 1),
}


def _run(tmp_path, label):
    """A real surveyed run with a real triage record, then one mutation."""
    run = survey.survey(
        corpus_roots=[CORPUS],
        runs_dir=tmp_path / "runs",
        target_name="ticketq",
        target_interface="mcp",
        objective="breadth",
        max_rounds=2,
        max_scenarios=128,
        now=NOW,
    )
    triage = _triage_record(run.root.name, drop_a_disposition=False, decline_everything=False)
    # A projection, so `adopt-projection` has something to name. Its acceptance
    # contract is satisfied by the file _projection_source writes, so on an
    # unmutated run the command reaches its write path rather than stopping at
    # a structural finding.
    triage["deficiencies"] = [
        {
            "deficiency_id": "def-1",
            "subject": "the tool result shape",
            "statement": "no admitted candidate records what a call returns",
        }
    ]
    triage["projections"] = [
        {
            "projection_id": "prj-1",
            "wanted": {"statement": "one tool schema carrying result shapes"},
            "closes": ["def-1"],
            "sources": [{"candidate_id": "readme-md"}],
            "method": {"confidence": "high"},
            "acceptance": {"classifies_as": "mcp_tool_schema", "prose": "shapes are named"},
        }
    ]

    catalogue_mutator, triage_mutator = next(
        (c, t) for candidate_label, c, t in MUTATIONS if candidate_label == label
    )
    if isinstance(triage_mutator, bytes):
        run.triage.write_bytes(triage_mutator)
    else:
        if triage_mutator is not None:
            triage_mutator(triage)
        write_json(run.triage, triage)

    if isinstance(catalogue_mutator, bytes):
        run.catalogue.write_bytes(catalogue_mutator)
    elif catalogue_mutator is not None:
        catalogue = read_json(run.catalogue)
        catalogue_mutator(catalogue)
        write_json(run.catalogue, catalogue)
    return run


def _projection_source(tmp_path) -> Path:
    source = tmp_path / "manufactured.json"
    source.write_text(json.dumps({"tools": [{"name": "list_tickets"}]}), encoding="utf-8")
    return source


LABELS = [label for label, _, _ in MUTATIONS]


def _assert_no_backstop(label, out: str) -> None:
    """A mutation that reaches a block's last-resort net is a crash, not a pass.

    `intake --run` and `adopt-projection` end in an `except Exception` that
    turns an unnamed exception into one `[backstop]` line at exit 1. That line
    satisfies both assertions above -- a 1, and stdout not empty -- so without
    this one the net would quietly hide every future crash from this file, and
    nothing would ask for it to be named. The label, not the message text, is
    what is matched: `[internal]` cannot be, because intake reports deliberate
    findings under it, and wording is free to improve.
    """
    marker = f"[{cli.BACKSTOP_LAYER}]"
    assert marker not in out, f"{label}: reached the backstop rather than a named finding: {out}"


@pytest.mark.parametrize("label", LABELS)
def test_intake_run_never_escapes_main_on_a_malformed_artifact(tmp_path, label, capsys):
    """The exact exit EXPECTED_EXIT pins, a 1 never silent, never a backstop."""
    run = _run(tmp_path, label)
    code = cli.main(["intake", "--run", str(run.root)])
    captured = capsys.readouterr()
    assert code == EXPECTED_EXIT[label][0], f"{label}: main() returned {code!r}: {captured}"
    if code == 1:
        assert captured.out.strip(), f"{label}: exit 1 with empty stdout"
    _assert_no_backstop(label, captured.out)


@pytest.mark.parametrize("label", LABELS)
@pytest.mark.parametrize("gate", [0, 1, 2, 3])
def test_gate_brief_always_exits_clean_on_a_malformed_artifact(tmp_path, label, gate, capsys):
    """A report is never a gate: claim-utilisation's ruling, restated at
    cli.py's gate-brief arm and broken by seven of these mutations, each of
    which turned this command into a fabricated `[internal]` finding at exit 1.
    """
    run = _run(tmp_path, label)
    code = cli.main(["gate-brief", "--run", str(run.root), "--gate", str(gate)])
    captured = capsys.readouterr()
    assert code == 0, f"{label}, gate {gate}: gate-brief exited {code}"
    assert captured.out.strip(), f"{label}, gate {gate}: rendered nothing"


@pytest.mark.parametrize("label", LABELS)
def test_adopt_projection_never_escapes_main_on_a_malformed_artifact(tmp_path, label, capsys):
    run = _run(tmp_path, label)
    code = cli.main(
        [
            "adopt-projection",
            "--run",
            str(run.root),
            "--projection",
            "prj-1",
            "--file",
            str(_projection_source(tmp_path)),
        ]
    )
    captured = capsys.readouterr()
    assert code == EXPECTED_EXIT[label][1], f"{label}: main() returned {code!r}: {captured}"
    if code == 1:
        assert captured.out.strip(), f"{label}: exit 1 with empty stdout"
    _assert_no_backstop(label, captured.out)


UNPARSEABLE = [label for label, c, t in MUTATIONS if isinstance(c, bytes) or isinstance(t, bytes)]


def _command(tmp_path, run, command) -> list[str]:
    if command == "intake --run":
        return ["intake", "--run", str(run.root)]
    return [
        "adopt-projection",
        "--run",
        str(run.root),
        "--projection",
        "prj-1",
        "--file",
        str(_projection_source(tmp_path)),
    ]


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("label", UNPARSEABLE)
@pytest.mark.parametrize("command", ["intake --run", "adopt-projection"])
def test_an_unparseable_ingestion_file_is_one_finding_naming_it(tmp_path, label, command, capsys):
    """T-240: a cut-off or non-UTF-8 00-triage.json / 00-catalogue.json is one
    exit-1 finding against *that* file, and nothing in the run is written."""
    run = _run(tmp_path, label)
    broken = run.catalogue if label.startswith("catalogue") else run.triage
    before = _snapshot(run.root)
    code = cli.main(_command(tmp_path, run, command))
    captured = capsys.readouterr()
    assert code == 1, f"{label}/{command}: exit {code}: {captured}"
    lines = captured.out.strip().splitlines()
    assert len(lines) == 1, f"{label}/{command}: {lines}"
    assert str(broken) in lines[0], f"{label}/{command}: names the wrong file: {lines[0]}"
    assert _snapshot(run.root) == before, f"{label}/{command}: wrote into the run"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
@pytest.mark.parametrize("which", ["triage", "catalogue"])
@pytest.mark.parametrize("command", ["intake --run", "adopt-projection"])
def test_an_unreadable_or_missing_ingestion_file_is_still_a_2(tmp_path, which, command, capsys):
    """The other side of the line T-240 drew: chmod 000 and a deleted file are
    the filesystem, not a stage's content, so they stay exit 2."""
    # A mutation both commands run clean on (EXPECTED_EXIT pins it at 0, 0), so
    # the 2 below can only come from the permission or the missing file.
    run = _run(tmp_path, "triage priority is a string on one admit")
    target = getattr(run, which)
    target.chmod(0o000)
    try:
        code = cli.main(_command(tmp_path, run, command))
    finally:
        target.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, f"{which}/{command} chmod 000: exit {code}: {captured}"
    assert captured.out == ""
    target.unlink()
    code = cli.main(_command(tmp_path, run, command))
    captured = capsys.readouterr()
    assert code == 2, f"{which}/{command} missing: exit {code}: {captured}"
    assert captured.out == ""


@pytest.mark.parametrize("label", LABELS)
def test_check_refs_never_escapes_main_on_a_malformed_artifact(tmp_path, label, capsys):
    run = _run(tmp_path, label)
    code = cli.main(["check-refs", "--run", str(run.root)])
    captured = capsys.readouterr()
    assert code in (0, 1, 2), f"{label}: main() returned {code!r}"
    if code == 1:
        assert captured.out.strip(), f"{label}: exit 1 with empty stdout"


@pytest.mark.parametrize("label", LABELS)
def test_validate_survey_and_triage_never_escape_main(tmp_path, label, capsys):
    """Layer 1 is the layer that is *supposed* to name every mutation above, so
    it is also the one that must not fall over reaching them."""
    run = _run(tmp_path, label)
    # "triage-seal", not "triage": the record's kind is still `triage`, but the
    # stage that writes 00-triage.json is the family's seal. Naming the retired
    # stage here would make every iteration an exit-2 usage error, which is in
    # the accepted set and so would pass while reaching none of layer 1.
    for stage in ("survey", "triage-seal"):
        code = cli.main(["validate", "--run", str(run.root), "--stage", stage])
        captured = capsys.readouterr()
        assert code in (0, 1, 2), f"{label}/{stage}: main() returned {code!r}"
        if code == 1:
            assert captured.out.strip(), f"{label}/{stage}: exit 1 with empty stdout"


@pytest.mark.parametrize(
    "argv",
    [["validate", "--stage", "reconcile-seal"], ["check-refs"]],
    ids=["validate", "check-refs"],
)
def test_a_too_deeply_nested_world_model_is_one_finding_naming_it(tmp_path, argv, capsys):
    """T-243: `[` * 100000 makes CPython's decoder raise RecursionError. Before
    read_json caught it, validate and check-refs reached cli.py's catch-all: a
    traceback, and an [internal] finding against the run root whose advice was
    to run `rubrica validate` -- the command that had just failed."""
    from tests.toy import build_toy_run

    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    run.world_model.write_text("[" * 100000, encoding="utf-8")
    code = cli.main([argv[0], "--run", str(run.root), *argv[1:]])
    captured = capsys.readouterr()
    assert code == 1, f"{argv}: exit {code}: {captured}"
    lines = captured.out.strip().splitlines()
    assert len(lines) == 1, f"{argv}: {lines}"
    assert "01-world-model.json" in lines[0], f"{argv}: names the wrong file: {lines[0]}"
    assert "Traceback" not in captured.err, f"{argv}: {captured.err}"


def _deep(depth: int = 3000) -> list:
    value: object = 7
    for _ in range(depth):
        value = [value]
    return value  # type: ignore[return-value]


def _plant_undeclared_field(run, sid: str) -> None:
    """A second, ordinary finding in another instance, so a test can show the deep
    value no longer hides the rest of the run behind one [internal] line."""
    seed = read_json(run.seed(sid))
    seed["collections"]["tickets"][0]["planted_extra"] = 1
    write_json(run.seed(sid), seed)


def _check_refs_lines(run, capsys) -> list[str]:
    code = cli.main(["check-refs", "--run", str(run.root)])
    captured = capsys.readouterr()
    assert code == 1, captured
    assert "Traceback" not in captured.err, captured.err
    lines = captured.out.strip().splitlines()
    assert lines, "exit 1 with empty stdout"
    assert not any(line.startswith("[internal]") for line in lines), lines
    return lines


def test_a_deeply_nested_seed_value_is_a_finding_naming_that_seed(tmp_path, capsys):
    """T-244: a 3,000-deep ticket_id passes validate, but invariants._frozen (under
    the toy's `unique` ticket_id invariant) recursed once per level, so check-refs
    raised RecursionError: one [internal] line against the run root, a traceback,
    and every other finding hidden. _frozen now walks with its own stack."""
    from tests.toy import SIDS, build_toy_run

    run = build_toy_run(tmp_path / "runs", upto="instantiate")
    deep_sid, other_sid = SIDS[0], SIDS[1]
    seed = read_json(run.seed(deep_sid))
    seed["collections"]["tickets"][0]["ticket_id"] = _deep()
    write_json(run.seed(deep_sid), seed)
    _plant_undeclared_field(run, other_sid)

    lines = _check_refs_lines(run, capsys)
    deep_seed = str(run.seed(deep_sid))
    assert any(line.split(" ", 1)[1].startswith(deep_seed) for line in lines), lines
    assert any(str(run.seed(other_sid)) in line and "planted_extra" in line for line in lines)


def test_a_deeply_nested_value_in_a_reconcile_partial_does_not_crash_check_refs(tmp_path, capsys):
    """T-244: refs._claim_refs_in walked a reconcile partial one Python frame per
    level, so a stray value nested 3,000 deep in 01-goals.json (read_json accepts
    it) crashed check-refs the same way. It is a loop now: the partial is still
    walked, the findings against it name 01-goals.json, and the rest still print."""
    from tests.toy import SIDS, build_toy_run

    run = build_toy_run(tmp_path / "runs", upto="instantiate")
    goals = run.root / "01-goals.json"
    doc = read_json(goals)
    doc["stray"] = _deep()
    write_json(goals, doc)
    _plant_undeclared_field(run, SIDS[1])

    lines = _check_refs_lines(run, capsys)
    assert any(str(goals) in line for line in lines), lines
    assert any(str(run.seed(SIDS[1])) in line and "planted_extra" in line for line in lines)


def test_a_recursion_error_inside_an_invariant_is_a_finding_naming_the_seed(
    tmp_path, capsys, monkeypatch
):
    """T-244's backstop in refs._check_invariants: _frozen no longer recurses, but a
    handler comparing or printing a value nested past the interpreter's limit
    still could. Forced here, since no seed read_json accepts reaches it today."""
    from rubrica import refs
    from tests.toy import SIDS, build_toy_run

    run = build_toy_run(tmp_path / "runs", upto="instantiate")
    _plant_undeclared_field(run, SIDS[1])

    def boom(machine, collections):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(refs, "evaluate_invariant", boom)
    lines = _check_refs_lines(run, capsys)
    nested = [line for line in lines if "nested too deeply to evaluate" in line]
    assert nested, lines
    assert all(str(run.seed(SIDS[0]).parent.parent) in line for line in nested), nested
    assert any(line.split(" ", 1)[1].startswith(str(run.seed(SIDS[0]))) for line in nested)
    assert any("planted_extra" in line for line in lines), lines


@pytest.mark.parametrize(
    ("label", "text", "expected"),
    [
        ("over-long number", '{"x": ' + "1" * 5000 + "}", "a number has too many digits"),
        ("ordinary syntax error", "{not json", "Expecting property name"),
    ],
    ids=["over-long-number", "syntax-error"],
)
@pytest.mark.parametrize(
    "argv",
    [["validate", "--stage", "extract"], ["check-refs"]],
    ids=["validate", "check-refs"],
)
def test_an_undecodable_claims_file_is_a_finding_naming_it(
    tmp_path, argv, label, text, expected, capsys
):
    """T-251: an integer literal over CPython's 4300-digit limit makes json.loads
    raise a plain ValueError rather than JSONDecodeError. Before read_json caught
    it, validate and check-refs reached cli.py's catch-all: an [internal] finding
    against the run root. The ordinary syntax error rides along to show its own
    decoder message survived the new branch."""
    from tests.toy import build_toy_run

    run = build_toy_run(tmp_path / "runs", upto="extract")
    claims = run.claims_dir / "api-json.json"
    assert claims.is_file()
    claims.write_text(text, encoding="utf-8")
    code = cli.main([argv[0], "--run", str(run.root), *argv[1:]])
    captured = capsys.readouterr()
    assert code == 1, f"{argv}/{label}: exit {code}: {captured}"
    naming = [line for line in captured.out.splitlines() if "api-json.json" in line]
    assert naming, f"{argv}/{label}: no finding names the file: {captured.out}"
    assert any(expected in line for line in naming), f"{argv}/{label}: {naming}"
    assert "[internal]" not in captured.out, f"{argv}/{label}: {captured.out}"
    assert "Traceback" not in captured.err, f"{argv}/{label}: {captured.err}"
