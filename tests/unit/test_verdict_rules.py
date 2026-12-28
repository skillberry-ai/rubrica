"""The rules verdict: `minimum_rules_found` for an artifact scenario.

The hop depth of an artifact scenario counts rules, not tool calls
(refs.scenario_hop_unit). So its verdict says how many rules the adversary
needed, in `minimum_rules_found`, and the verdict of a tool scenario keeps
`minimum_tool_calls_found`. The schema allows exactly one of the two. check-refs
holds each verdict to the field of its scenario's unit and compares that count
with the hop depth. Every reader of the count reads it through
refs.minimum_found, so an artifact verdict raises no KeyError anywhere, and a
tool-only run reads as it did before.
"""

from __future__ import annotations

import copy

import pytest

from rubrica import emit_aeh, emit_harbor, refs, review, summary
from rubrica.artifacts import read_json, write_json
from rubrica.findings import Finding
from rubrica.refs import check_all, check_verdicts
from rubrica.validate import validate_artifact, validate_stage
from tests.builders import minimal_rules_verdict, minimal_verdict
from tests.toy import SIDS, build_toy_run, toy_verdict
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run, toy_artifact_verdict
from tests.unit.test_refs_artifact_scenarios import CELL_FETCH, FETCH


def _schema_findings(tmp_path, payload) -> list[Finding]:
    path = tmp_path / "verdict.json"
    write_json(path, payload)
    return validate_artifact(path, "verdict")


def _without_the_tool_count(verdict: dict) -> dict:
    return {key: value for key, value in verdict.items() if key != "minimum_tool_calls_found"}


def _edit_verdict(run, sid: str, **changes) -> None:
    """Change fields of one verdict on disk. A value of None removes the field."""
    verdict = read_json(run.verdict(sid))
    for key, value in changes.items():
        if value is None:
            verdict.pop(key, None)
        else:
            verdict[key] = value
    write_json(run.verdict(sid), verdict)


# -- the schema ------------------------------------------------------------


def test_verdict_schema_accepts_a_verdict_with_only_minimum_rules_found(tmp_path):
    assert _schema_findings(tmp_path, minimal_rules_verdict()) == []


@pytest.mark.parametrize(
    "payload",
    [
        minimal_verdict(minimum_rules_found=2),
        _without_the_tool_count(minimal_verdict()),
    ],
    ids=["both", "neither"],
)
def test_verdict_schema_needs_exactly_one_of_the_two_counts(tmp_path, payload):
    """Both counts, or neither, is one finding at the root. With both, a reader
    could not tell which unit the adversary counted in; with neither, the
    adversary said nothing about the depth."""
    assert [f.pointer for f in _schema_findings(tmp_path, payload)] == [""]


def test_a_tool_verdict_without_its_count_keeps_the_old_message(tmp_path):
    """A verdict with no count is read as a tool verdict, so it gets the message
    a tool run got before the rules count existed, word for word: the repair
    prompt for rb-challenge names the missing field, not the whole verdict."""
    findings = _schema_findings(tmp_path, _without_the_tool_count(minimal_verdict()))
    assert [f.message for f in findings] == ["'minimum_tool_calls_found' is a required property"]


@pytest.mark.parametrize("bad", [-1, True, "two", 1.5])
def test_verdict_schema_holds_minimum_rules_found_to_a_non_negative_integer(tmp_path, bad):
    findings = _schema_findings(tmp_path, minimal_rules_verdict(minimum_rules_found=bad))
    assert [f.pointer for f in findings] == ["/minimum_rules_found"]


def test_every_existing_verdict_fixture_still_validates(tmp_path):
    """The tool verdicts are unchanged by the new field: `minimum_tool_calls_found`
    is required unless the verdict has `minimum_rules_found`."""
    assert _schema_findings(tmp_path, minimal_verdict()) == []
    for sid in SIDS:
        assert _schema_findings(tmp_path, toy_verdict(sid)) == [], sid
    for sid in ARTIFACT_SIDS:
        assert _schema_findings(tmp_path, toy_artifact_verdict(sid)) == [], sid


# -- refs.minimum_found ----------------------------------------------------


def test_minimum_found_reads_whichever_count_the_verdict_has():
    assert refs.MINIMUM_FOUND_FIELDS == {
        "tool_calls": "minimum_tool_calls_found",
        "rules": "minimum_rules_found",
    }
    assert refs.minimum_found(minimal_verdict(minimum_tool_calls_found=3)) == 3
    assert refs.minimum_found_unit(minimal_verdict()) == "tool_calls"
    assert refs.minimum_found(minimal_rules_verdict(minimum_rules_found=4)) == 4
    assert refs.minimum_found_unit(minimal_rules_verdict()) == "rules"


@pytest.mark.parametrize(
    "verdict",
    [minimal_verdict(minimum_rules_found=2), _without_the_tool_count(minimal_verdict())],
    ids=["both", "neither"],
)
def test_minimum_found_is_none_unless_the_verdict_has_exactly_one_count(verdict):
    """Layer 1 rejects both shapes. With both, picking one would be a guess."""
    assert refs.minimum_found(verdict) is None
    assert refs.minimum_found_unit(verdict) is None


# -- check_verdicts ----------------------------------------------------------


def _tool_run(tmp_path):
    return build_toy_run(tmp_path / "runs", upto="challenge")


def _artifact_run(tmp_path):
    return build_toy_artifact_run(tmp_path / "runs", upto="challenge")


@pytest.mark.parametrize(
    ("build", "sid", "has", "message"),
    [
        (
            _tool_run,
            "scn-open",
            "minimum_rules_found",
            "the hop depth of scenario scn-open counts tool_calls (not every capability it "
            "names is artifact-bound), so its verdict records minimum_tool_calls_found, not "
            "minimum_rules_found",
        ),
        (
            _artifact_run,
            "scn-plan",
            "minimum_tool_calls_found",
            "the hop depth of scenario scn-plan counts rules (every capability it names is "
            "artifact-bound), so its verdict records minimum_rules_found, not "
            "minimum_tool_calls_found",
        ),
    ],
    ids=["tool-scenario-counts-rules", "artifact-scenario-counts-tool-calls"],
)
def test_check_verdicts_requires_the_field_of_the_unit(tmp_path, build, sid, has, message):
    """A verdict whose count is in the other unit is one finding, on that verdict
    file, at the field it has. The count is one more than the hop depth, so a
    check that also compared it would add an understated finding: the count of
    the wrong unit is not compared, because it does not count the hops of this
    scenario."""
    run = build(tmp_path)
    scenario = next(s for s in read_json(run.scenarios)["scenarios"] if s["id"] == sid)
    counts = {"minimum_tool_calls_found": None, "minimum_rules_found": None}
    counts[has] = scenario["hop_depth"] + 1
    _edit_verdict(run, sid, **counts)
    expected = [Finding(run.verdict(sid), "refs", f"/{has}", message)]
    assert check_verdicts(run) == expected
    assert check_all(run) == expected


def _without_a_world_model(run) -> None:
    run.world_model.unlink()


def _naming_an_undeclared_capability(run) -> None:
    doc = read_json(run.scenarios)
    for scenario in doc["scenarios"]:
        scenario["capability_refs"].append(
            {"capability_id": "cap-ghost", "outcome_class_id": "oc-ghost"}
        )
    write_json(run.scenarios, doc)


def _mixing_binding_kinds(run) -> None:
    """scn-plan names the toy's artifact-bound cap-plan and a tool-bound capability."""
    world = read_json(run.world_model)
    world["capabilities"].append(copy.deepcopy(FETCH))
    world["denominator"]["capability_cells"] += 1
    write_json(run.world_model, world)
    doc = read_json(run.scenarios)
    doc["scenarios"][0]["capability_refs"].append(dict(CELL_FETCH))
    write_json(run.scenarios, doc)


def _naming_an_unbound_capability(run) -> None:
    """scn-plan names the toy's artifact-bound cap-plan and a capability with no binding."""
    world = read_json(run.world_model)
    unbound = copy.deepcopy(FETCH)
    del unbound["binding"]
    world["capabilities"].append(unbound)
    write_json(run.world_model, world)
    doc = read_json(run.scenarios)
    doc["scenarios"][0]["capability_refs"].append(dict(CELL_FETCH))
    write_json(run.scenarios, doc)


@pytest.mark.parametrize(
    "edit",
    [
        _without_a_world_model,
        _naming_an_undeclared_capability,
        _mixing_binding_kinds,
        _naming_an_unbound_capability,
    ],
    ids=["no-world-model", "undeclared-capability", "mixed-binding-kinds", "artifact-and-unbound"],
)
def test_the_unit_check_is_skipped_when_the_unit_cannot_be_known(tmp_path, edit):
    """With no world model, or a scenario that names a capability the world model
    does not declare, nothing tells whether the scenario counts rules. The unit
    check used to fall back to tool calls, and so blamed every good rules
    verdict, and no finding named the cause. Now it is skipped, and the count is
    compared with the hop depth in its own unit: scn-plan claims hop depth 2.

    A scenario that names capabilities of two binding kinds has no unit either:
    check_scenarios reports it against 02-scenarios.json, and does not check its
    unit against its goal's. Measured before: its rules verdict got "records
    minimum_tool_calls_found, not minimum_rules_found", a finding no re-dispatch
    of challenge could fix. So does a scenario that names an artifact-bound
    capability and a capability with no binding: it is not artifact-bound, and it
    is not a tool scenario either."""
    run = _artifact_run(tmp_path)
    edit(run)
    assert check_verdicts(run) == []

    _edit_verdict(run, "scn-plan", minimum_rules_found=3)
    assert check_verdicts(run) == [
        Finding(
            run.verdict("scn-plan"),
            "refs",
            "/minimum_rules_found",
            "adversary needed 3 rule(s) but the scenario claims hop_depth 2; the "
            "difficulty_understated flag is required",
        )
    ]


def test_a_tool_verdict_without_a_world_model_is_checked_as_before(tmp_path):
    """A tool verdict's count is in tool calls, the unit the check fell back to,
    so a tool-only run gives the same findings as before. scn-open claims hop
    depth 1."""
    run = _tool_run(tmp_path)
    _edit_verdict(run, "scn-open", minimum_tool_calls_found=2)
    _without_a_world_model(run)
    assert check_verdicts(run) == [
        Finding(
            run.verdict("scn-open"),
            "refs",
            "/minimum_tool_calls_found",
            "adversary needed 2 call(s) but the scenario claims hop_depth 1; the "
            "difficulty_understated flag is required",
        )
    ]


@pytest.mark.parametrize(
    ("found", "flags", "message"),
    [
        (
            1,
            None,
            "adversary solved this in 1 rule(s) but the scenario claims hop_depth 2; the "
            "difficulty_overstated flag is required",
        ),
        (1, ["difficulty_overstated"], None),
        (
            3,
            None,
            "adversary needed 3 rule(s) but the scenario claims hop_depth 2; the "
            "difficulty_understated flag is required",
        ),
        (3, ["difficulty_understated"], None),
        (2, None, None),
    ],
    ids=["overstated", "overstated-flagged", "understated", "understated-flagged", "equal"],
)
def test_the_flag_rules_compare_minimum_rules_found_with_hop_depth(tmp_path, found, flags, message):
    """The understated and overstated rules hold for rules as they do for tool
    calls. scn-plan claims hop depth 2."""
    run = _artifact_run(tmp_path)
    _edit_verdict(run, "scn-plan", minimum_rules_found=found, flags=flags)
    expected = (
        []
        if message is None
        else [Finding(run.verdict("scn-plan"), "refs", "/minimum_rules_found", message)]
    )
    assert check_verdicts(run) == expected


def test_the_flag_messages_of_a_tool_scenario_are_unchanged(tmp_path):
    """A tool scenario keeps today's text, word for word: "call(s)" and the
    pointer /minimum_tool_calls_found. scn-open claims hop depth 1 and
    scn-blocked 2."""
    run = _tool_run(tmp_path)
    _edit_verdict(run, "scn-open", minimum_tool_calls_found=2)
    _edit_verdict(run, "scn-blocked", minimum_tool_calls_found=1)
    assert check_verdicts(run) == [
        Finding(
            run.verdict("scn-blocked"),
            "refs",
            "/minimum_tool_calls_found",
            "adversary solved this in 1 call(s) but the scenario claims hop_depth 2; the "
            "difficulty_overstated flag is required",
        ),
        Finding(
            run.verdict("scn-open"),
            "refs",
            "/minimum_tool_calls_found",
            "adversary needed 2 call(s) but the scenario claims hop_depth 1; the "
            "difficulty_understated flag is required",
        ),
    ]


def test_the_toy_artifact_run_is_clean_at_challenge(tmp_path):
    """Its verdicts carry minimum_rules_found. Layer 1 accepts them, and
    check-refs has nothing to say (test_refs_states.py runs check_all at every
    checkpoint of this run too)."""
    run = _artifact_run(tmp_path)
    for sid in ARTIFACT_SIDS:
        assert "minimum_rules_found" in read_json(run.verdict(sid)), sid
        assert "minimum_tool_calls_found" not in read_json(run.verdict(sid)), sid
    assert validate_stage(run, "challenge") == []
    assert check_all(run) == []


# -- the readers -------------------------------------------------------------
# Each reader on the toy artifact run, where the verdicts count rules, and on the
# golden tool run, whose text must not change. On both runs one scenario is made
# to need one hop more than it claims (understated) and, on the artifact run, one
# to need one fewer (overstated), each with its flag, so the comparison text of
# every reader is on the page.


def _artifact_run_with_both_flags(tmp_path):
    run = _artifact_run(tmp_path)
    _edit_verdict(run, "scn-plan", minimum_rules_found=3, flags=["difficulty_understated"])
    _edit_verdict(run, "scn-quiet", minimum_rules_found=0, flags=["difficulty_overstated"])
    return run


def _tool_run_understated(tmp_path):
    run = _tool_run(tmp_path)
    _edit_verdict(run, "scn-open", minimum_tool_calls_found=2, flags=["difficulty_understated"])
    return run


def test_readers_use_minimum_found_in_the_summary(tmp_path):
    run = _artifact_run_with_both_flags(tmp_path)
    rows = {row.id_: row for row in summary.scenarios(run)}
    assert (rows["scn-plan"].min_tool_calls, rows["scn-plan"].min_found_unit) == (3, "rules")
    assert rows["scn-plan"].difficulty_understated
    assert (rows["scn-quiet"].min_tool_calls, rows["scn-quiet"].min_found_unit) == (0, "rules")
    assert rows["scn-quiet"].difficulty_overstated
    texts = {f.id_: (f.headline, f.threshold, f.detail) for f in summary.flags(run)}
    assert texts["difficulty-understated-rules"] == (
        "1 scenario(s) need more rules than claimed",
        "minimum_rules_found > hop_depth",
        "scn-plan -- tagged shallower than it is",
    )
    assert texts["difficulty-overstated-rules"] == (
        "1 scenario(s) need fewer rules than claimed",
        "minimum_rules_found < hop_depth",
        "scn-quiet",
    )
    assert "difficulty-understated" not in texts
    assert "difficulty-overstated" not in texts

    tool = _tool_run_understated(tmp_path / "tool")
    row = {row.id_: row for row in summary.scenarios(tool)}["scn-open"]
    assert (row.min_tool_calls, row.min_found_unit) == (2, "tool_calls")
    texts = {f.id_: (f.headline, f.threshold, f.detail) for f in summary.flags(tool)}
    assert texts["difficulty-understated"] == (
        "1 scenario(s) need more calls than claimed",
        "minimum_tool_calls_found > hop_depth",
        "scn-open -- shipped tagged shallower than it is",
    )
    assert not [flag for flag in texts if flag.endswith("-rules")]


def test_readers_use_minimum_found_in_the_html_summary(tmp_path):
    page = summary.run_summary(_artifact_run_with_both_flags(tmp_path))
    assert (
        '<span title="minimum_rules_found &gt; hop_depth">3 rule(s) <b>(understated)</b></span>'
        in page
    )
    assert '<span title="minimum_rules_found &lt; hop_depth">0 rule(s) (overstated)</span>' in page
    assert '<th class="num">min tool calls or rules</th>' in page
    assert "need more rules than claimed" in page
    assert "minimum_tool_calls_found" not in page

    page = summary.run_summary(_tool_run_understated(tmp_path / "tool"))
    assert (
        '<span title="minimum_tool_calls_found &gt; hop_depth">2 <b>(understated)</b></span>'
        in page
    )
    assert '<th class="num">min tool calls</th>' in page
    assert "rule(s)" not in page
    assert "or rules" not in page
    assert "minimum_rules_found" not in page


def test_the_html_glossary_counts_rules_only_when_a_scenario_does(tmp_path):
    """The hop depth entry gains its rules sentence on the condition the scenario
    table's heading uses, so a tool-only run's glossary keeps its old text."""
    old = "<dt>hop depth</dt><dd>How many tool calls a scenario should need, at least.</dd>"

    page = summary.run_summary(_tool_run_understated(tmp_path / "tool"))
    assert old in page
    assert '<th class="num">min tool calls</th>' in page

    page = summary.run_summary(_artifact_run_with_both_flags(tmp_path))
    assert (
        "<dt>hop depth</dt><dd>How many tool calls a scenario should need, at least. "
        "A scenario whose capabilities are all bound to artifact types counts rules "
        "instead: how many rules a correct output must combine.</dd>"
    ) in page
    assert '<th class="num">min tool calls or rules</th>' in page
    assert old not in page


def test_readers_use_minimum_found_in_review(tmp_path):
    """emit writes an artifact scenario into 06-dataset/, not as a package in
    06-suite/, and review samples 06-suite/, so the package review samples from
    is written by hand here. Review reads the verdict beside it."""
    run = _artifact_run(tmp_path)
    run.task_dir("scn-plan").mkdir(parents=True)
    (run.task_dir("scn-plan") / "instruction.md").write_text("Plan the brief.\n", encoding="utf-8")
    packet = review.packet(run, review.candidates(run))
    assert "- **`minimum_rules_found`:** 2" in packet
    assert "minimum_tool_calls_found" not in packet

    tool = _tool_run(tmp_path / "tool")
    emitted, findings = emit_harbor.emit_run(tool)
    assert findings == [] and emitted
    packet = review.packet(tool, review.candidates(tool))
    assert "- **`minimum_tool_calls_found`:** 1" in packet
    assert "minimum_rules_found" not in packet


def test_readers_use_minimum_found_in_emit(tmp_path):
    """The Harbor format carries no artifact scenario and reads none of its
    verdicts, so a rules verdict cannot raise there. The aeh format reads only a
    verdict's `verdict` and copies no hop count into a case. Harbor's provenance
    for a tool scenario is unchanged."""
    assert emit_harbor.emit_run(_artifact_run(tmp_path)) == ([], [])

    run = build_toy_artifact_run(tmp_path / "calibrated", upto="calibrate")
    _edit_verdict(run, "scn-plan", minimum_rules_found=3, flags=["difficulty_understated"])
    emitted, findings = emit_aeh.emit_dataset(run)
    assert findings == [] and emitted == list(ARTIFACT_SIDS)
    for sid in ARTIFACT_SIDS:
        text = (run.dataset_case(sid) / "annotations.yaml").read_text(encoding="utf-8")
        assert "minimum_" not in text

    tool = _tool_run(tmp_path / "tool")
    emitted, findings = emit_harbor.emit_run(tool)
    assert findings == [] and emitted
    provenance = (tool.task_dir("scn-open") / "provenance.md").read_text(encoding="utf-8")
    assert "- **`minimum_tool_calls_found`:** 1 (against a declared hop depth of 1)" in provenance
    assert "minimum_rules_found" not in provenance
