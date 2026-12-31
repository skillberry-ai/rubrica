"""Task 18: gate-brief, the human surface at every human gate.

`_triaged` builds a run with a hand-written triage record exercising every
rendering gate 0 must show. `_full_run` builds a run reachable through score
with a world-model gap and a triage record's open deficiency, so gate 1's
pairing (spec section 10) has both halves to render.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from rubrica import brief, cli, fixes, refs, rulings, skills, survey, trials
from rubrica.artifacts import read_json, write_json
from rubrica.calibrate_stage import calibrate_run
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.paths import RunPaths, list_json
from rubrica.utilisation import claim_utilisation
from rubrica.validate import validate_artifact
from tests.harness_run import build_toy_trials_run
from tests.toy import build_toy_catalogue_and_triage, build_toy_run
from tests.toy_artifact import (
    ARTIFACT_SIDS,
    RAISED_OVER_TWO_LINES,
    build_toy_artifact_run,
    reference_b_below_1,
    render_raises_over_two_lines,
)
from tests.toy_fix import CHECKED, STARTED, checked, write_check, write_fix
from tests.unit.test_brief_waivers import _waive
from tests.unit.test_phase_pipeline import phase_run_through_intake, phase_run_through_seal
from tests.unit.test_refs_rulings import AGAIN, _add_scenario
from tests.unit.test_repack import COMMENT, _new_pack
from tests.unit.test_trials import _reference_a, _three_trials, _write

CORPUS = Path(__file__).parent.parent / "fixtures" / "corpus-toy"


def _triaged(tmp_path) -> RunPaths:
    """A surveyed run with a hand-written triage record: three admits by
    priority, declines across six reason codes (including one
    `needs_projection` referenced by a projection and one `digest_insufficient`
    backed only by a non-empty `deficiencies[]`, per refs.check_triage's
    strong/weak split), and one open deficiency with the projection that would
    close it.
    """
    run = survey.survey(
        corpus_roots=[CORPUS],
        runs_dir=tmp_path / "runs",
        target_name="ticketq",
        target_interface="mcp",
        objective="breadth",
        max_rounds=2,
        max_scenarios=128,
    )
    write_json(
        run.triage,
        {
            "schema_version": "0.1",
            "run_id": run.root.name,
            "objective_review": {
                "declared_objective": "breadth",
                "supported": True,
                "surfaces": [
                    {
                        "name": "ticketq",
                        "evidence": ["readme-md", "capture-json-0", "capture-json-1"],
                        "weight": {"candidates": 3, "bytes": 1},
                    }
                ],
            },
            "dispositions": [
                {
                    "candidate_id": "readme-md",
                    "disposition": "admit",
                    "priority": 1,
                    "reason": "names the target and its two queues",
                    "authority": "triage",
                },
                {
                    "candidate_id": "capture-json-0",
                    "disposition": "admit",
                    "priority": 2,
                    "reason": "one captured trajectory shape",
                    "authority": "triage",
                },
                {
                    "candidate_id": "capture-json-1",
                    "disposition": "admit",
                    "priority": 3,
                    "reason": "a second, distinct trajectory shape",
                    "authority": "triage",
                },
                {
                    "candidate_id": "gitignore",
                    "disposition": "decline",
                    "reason_code": "off_objective",
                    "reason": "vcs housekeeping, not evidence about the target",
                    "authority": "triage",
                },
                {
                    "candidate_id": "api-json",
                    "disposition": "decline",
                    "reason_code": "off_objective",
                    "reason": "describes a different surface than this run's objective",
                    "authority": "triage",
                },
                {
                    "candidate_id": "capture-json",
                    "disposition": "decline",
                    "reason_code": "out_of_scope",
                    "reason": "the container; its elements are the real candidates",
                    "authority": "triage",
                },
                {
                    "candidate_id": "capture-json-2",
                    "disposition": "decline",
                    "reason_code": "near_duplicate",
                    "reason": "same shape as capture-json-0",
                    "authority": "triage",
                },
                {
                    "candidate_id": "capture-json-3",
                    "disposition": "decline",
                    "reason_code": "superseded",
                    "reason": "same shape as capture-json-1, less complete",
                    "authority": "triage",
                },
                {
                    "candidate_id": "notes-md",
                    "disposition": "decline",
                    "reason_code": "no_evidence_value",
                    "reason": "carries no statement about the target",
                    "authority": "triage",
                },
                {
                    "candidate_id": "locked-md",
                    "disposition": "decline",
                    "reason_code": "digest_insufficient",
                    "reason": "the digest could not establish what this file describes",
                    "authority": "triage",
                },
                {
                    "candidate_id": "tool-defs-py",
                    "disposition": "decline",
                    "reason_code": "needs_projection",
                    "reason": "valuable but unusable as raw source; see prj-tools",
                    "authority": "triage",
                },
            ],
            "deficiencies": [
                {
                    "deficiency_id": "def-shapes",
                    "subject": "tool result shapes",
                    "statement": "no admitted candidate declares the result shape of the "
                    "tools the captured trajectories call",
                }
            ],
            "projections": [
                {
                    "projection_id": "prj-tools",
                    "closes": ["def-shapes"],
                    "sources": [
                        {
                            "candidate_id": "tool-defs-py",
                            "digest_note": "top-level tool schema literals",
                        }
                    ],
                    "wanted": {
                        "kind": "mcp_tool_schema",
                        "statement": "one JSON document holding each tool's result shape",
                        "why": "every capability binds to a tool, and a scenario cannot be "
                        "seeded without the result shape",
                    },
                    "method": {
                        "confidence": "high",
                        "steps": ["import the module rather than parsing it"],
                    },
                    "acceptance": {
                        "classifies_as": "mcp_tool_schema",
                        "prose": "one document with a /tools pointer",
                    },
                    "boundary": "does not invent a result shape no tool call in the "
                    "admitted traces exercises",
                }
            ],
        },
    )
    return run


def _full_run(tmp_path) -> RunPaths:
    """A run reachable through score, patched with one world-model gap and
    one open triage deficiency -- gate 1's actual state, so the pairing spec
    section 10 rules a human's call has both halves to look at.
    """
    run = build_toy_run(tmp_path / "runs", upto="score-seal")

    world = read_json(run.world_model)
    world["gaps"] = [
        {
            "id": "gap-comment-ordering",
            "subject": "comment ordering",
            "unknown": "whether `position` is stable across edits",
            "why_it_matters": "get_ticket's outcome_class claims comments are ordered by "
            "position, and nothing admitted says whether that ordering can change",
            "blocks": ["score"],
        }
    ]
    write_json(run.world_model, world)

    build_toy_catalogue_and_triage(run)
    triage = read_json(run.triage)
    triage["deficiencies"] = [
        {
            "deficiency_id": "def-comment-stability",
            "subject": "comment ordering stability",
            "statement": "no admitted input says whether position values can change after "
            "a comment is added",
        }
    ]
    write_json(run.triage, triage)

    # One blocked_by_gap hole, referencing the gap above -- so gate 1's
    # implied-size line actually exercises the subtraction path (blocked_cells
    # > 0), not just the zero case toy_coverage() ships by default.
    coverage = read_json(run.coverage_latest)
    coverage["holes"] = [
        {
            "ref": "cell:cap-get-ticket/oc-detail",
            "reason": "blocked_by_gap",
            "justification": "comment ordering stability is unknown; see gap-comment-ordering",
            "gap_id": "gap-comment-ordering",
        }
    ]
    write_json(run.coverage_latest, coverage)

    return run


def test_the_gate_zero_brief_leads_with_the_objective_verdict(tmp_path):
    """A reader who stops after ten lines must have seen the thing most likely to
    make them overturn the selection."""
    text = brief.gate_brief(_triaged(tmp_path), 0)
    head = "\n".join(text.splitlines()[:10]).lower()
    assert "objective" in head
    assert "supported" in head


def test_the_gate_zero_brief_lists_declines_grouped_by_reason_code(tmp_path):
    text = brief.gate_brief(_triaged(tmp_path), 0)
    assert "off_objective" in text
    assert "needs_projection" in text


def test_the_gate_zero_brief_shows_every_open_deficiency_and_its_projection(tmp_path):
    """The block that would have predicted six parsec refusals is useless if the
    brief buries it."""
    text = brief.gate_brief(_triaged(tmp_path), 0)
    assert "def-shapes" in text and "prj-tools" in text


def test_the_gate_zero_brief_would_not_pass_with_an_empty_declines_block(tmp_path):
    """Guards against a rendering that satisfies the substring checks above by
    accident while silently omitting the whole declines section -- the header
    must actually enumerate every decline, not just mention the word."""
    text = brief.gate_brief(_triaged(tmp_path), 0)
    declines_section = text.split("Declines, by reason code")[1]
    for reason_code in (
        "off_objective",
        "out_of_scope",
        "near_duplicate",
        "superseded",
        "no_evidence_value",
        "digest_insufficient",
        "needs_projection",
    ):
        assert reason_code in declines_section
    # And every declined candidate_id is named somewhere under that header.
    for candidate_id in (
        "gitignore",
        "api-json",
        "capture-json",
        "capture-json-2",
        "capture-json-3",
        "notes-md",
        "locked-md",
        "tool-defs-py",
    ):
        assert candidate_id in declines_section


def test_the_gate_one_brief_puts_gaps_and_declined_deficiencies_side_by_side(tmp_path):
    """Spec §10: this pairing is semantic, so it is a human's call and this
    rendering is the whole instrument for making it."""
    text = brief.gate_brief(_full_run(tmp_path), 1)
    assert "gap-" in text
    assert "deficien" in text.lower()
    assert "utilisation" in text.lower()
    assert "implied" in text.lower()


def test_the_gate_one_brief_names_the_gap_and_the_deficiency_by_id(tmp_path):
    """A rendering that only says "1 gap" and "1 deficiency" would pass looser
    checks; gate 1's whole point is pairing specific prose, so both ids must
    appear, not just their counts."""
    text = brief.gate_brief(_full_run(tmp_path), 1)
    assert "gap-comment-ordering" in text
    assert "def-comment-stability" in text


def test_a_brief_for_a_run_with_no_triage_record_says_so_and_exits_clean(tmp_path):
    """Spec §7.1 held consistently by the report as well as by the check."""
    text = brief.gate_brief(build_toy_run(tmp_path), 0)
    assert "no triage" in text.lower()


def test_gate_brief_is_a_report_and_never_a_gate(tmp_path):
    """Same ruling as claim-utilisation: it always exits clean on a readable run."""
    assert cli.main(["gate-brief", "--run", str(_triaged(tmp_path).root), "--gate", "0"]) == 0


def test_gate_brief_covers_gates_two_and_three_without_raising(tmp_path):
    """Gates 2 and 3 render what already exists (the coverage verdict, the
    verdict tallies) -- exercised here on a run that has reached neither stage,
    which must still render cleanly rather than raise."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "2"]) == 0
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "3"]) == 0


def _three_way_world(run: RunPaths) -> dict[str, tuple[int, int]]:
    """Rewrite the toy world model so each drivability class holds one capability.

    `cap-find-tickets` stays bound to `query_tickets` (drivable), `cap-get-ticket`
    is pointed at an HTTP route `services` does not list (bound, not to an agent
    tool), and a third capability with `binding: null` is added (unbound). Returns
    the expected (capabilities, cells) per class, cells counted off the fixture
    rather than hard-coded so a change to the toy's outcome classes does not make
    this test lie.
    """
    world = read_json(run.world_model)
    caps = {cap["id"]: cap for cap in world["capabilities"]}
    caps["cap-get-ticket"]["binding"] = {"tool": "GET /tickets/{id}", "fixed_args": {}}
    extra = dict(caps["cap-find-tickets"], id="cap-unbound-extra", binding=None)
    extra["outcome_classes"] = extra["outcome_classes"][:1]
    world["capabilities"].append(extra)
    write_json(run.world_model, world)
    return {
        brief.DRIVABLE: (1, len(caps["cap-find-tickets"]["outcome_classes"])),
        brief.OFF_TOOL: (1, len(caps["cap-get-ticket"]["outcome_classes"])),
        brief.UNBOUND: (1, 1),
    }


def test_gate_two_shows_drivable_off_tool_and_unbound_counts(tmp_path, capsys):
    """A reader approving the matrix at gate 2 sees how much of it an
    agent can drive, in capabilities and in cells, for each of the three classes."""
    run = build_toy_run(tmp_path / "runs", upto="score-seal")
    expected = _three_way_world(run)
    capsys.readouterr()
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "2"]) == 0
    out = capsys.readouterr().out
    assert "Drivability (from 01-world-model.json)" in out
    for klass, (n_caps, n_cells) in expected.items():
        caps_word = "capability" if n_caps == 1 else "capabilities"
        cells_word = "cell" if n_cells == 1 else "cells"
        assert f"  {klass}: {n_caps} {caps_word}, {n_cells} {cells_word}" in out


def test_drivability_counts_agree_with_the_denominator_and_gate_one(tmp_path):
    """One rule, not three: the drivable cell count equals `refs.drivable_cells`,
    and the excluded count is what gate 1's excluded block reports."""
    run = build_toy_run(tmp_path / "runs", upto="score-seal")
    _three_way_world(run)
    world = read_json(run.world_model)
    counts = {klass: (caps, cells) for klass, caps, cells in brief.drivability_counts(world)}
    assert counts[brief.DRIVABLE][1] == len(refs.drivable_cells(world))
    total_cells = sum(cells for _, cells in counts.values())
    assert total_cells == len(refs._cells(world))
    gate_1 = brief.gate_brief(run, 1)
    assert "1 of 3 capabilities are drivable; 2 are excluded below" in gate_1
    assert "(1 of them are bound, but not to any tool in services)" in gate_1


@pytest.mark.parametrize(
    "corrupt",
    ["not json", "[]", '{"capabilities": "nope", "services": 7}', None],
    ids=["bad-json", "not-an-object", "wrong-shapes", "unreadable"],
)
def test_gate_two_drivability_survives_a_malformed_or_unreadable_world_model(
    tmp_path, capsys, corrupt
):
    """Gate 2 is a report: a world model it cannot read costs the drivability
    block its numbers, never the exit code."""
    if corrupt is None and os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = build_toy_run(tmp_path / "runs", upto="score-seal")
    if corrupt is None:
        run.world_model.chmod(0o000)
    else:
        run.world_model.write_text(corrupt)
    try:
        capsys.readouterr()
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "2"]) == 0
        out = capsys.readouterr().out
    finally:
        run.world_model.chmod(0o644)
    assert "Drivability (from 01-world-model.json)" in out
    if corrupt == '{"capabilities": "nope", "services": 7}':
        # Readable and an object: every class counts zero rather than raising.
        assert f"  {brief.DRIVABLE}: 0 capabilities, 0 cells" in out
    else:
        assert "(no readable world model; not computed)" in out


def test_the_gate_argument_offers_exactly_the_gates_the_code_defines():
    """A consistency check, not a style one: it passes on any spelling of the set
    that agrees with brief.GATES and fails only when the two diverge, which is the
    defect. Reaches into the built parser because that is where the divergence
    would live -- `rubrica gate-brief --gate N` rejecting a gate the code defines,
    or offering one it does not."""
    parser = cli._build_parser()
    action = next(
        a
        for a in parser._subparsers._group_actions[0].choices["gate-brief"]._actions
        if "--gate" in a.option_strings
    )
    assert tuple(action.choices) == brief.GATES


@pytest.mark.parametrize("gate", brief.GATES)
def test_every_gate_the_code_defines_is_accepted_by_the_parser(gate, tmp_path):
    """`--gate`'s argparse choices derive from brief.GATES rather than repeating
    the set, so the two cannot disagree. Parametrised over GATES because a literal
    here would reintroduce exactly the second spelling the choices no longer are:
    the run is deliberately bare, since gate-brief is a report and renders cleanly
    at every gate whether or not that stage has happened."""
    run = build_toy_run(tmp_path / "runs")
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", str(gate)]) == 0


def test_an_unknown_gate_is_a_usage_error(tmp_path):
    """The out-of-range value is derived, not typed. With a literal `4` this test
    asserted that a valid gate was an error the moment gate 4 existed -- the
    mirror of the drift the choices change fixes."""
    run = build_toy_run(tmp_path / "runs")
    beyond = max(brief.GATES) + 1
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", str(beyond)]) != 0


def test_the_gate_one_sizing_line_arithmetic_is_internally_consistent(tmp_path):
    """Review finding 2: the shipped line printed `28 + 23 (...) = 46`, which
    does not add up, because the denominator already has blocked_cells
    subtracted while the two addends are pre-deduction. Extracts the numbers
    straight out of the rendered text rather than hard-coding an expected
    value, so this stays a check on the *line's own arithmetic* and keeps
    catching the bug even if the fixture's numbers ever change. `_full_run`'s
    coverage carries one blocked_by_gap hole, so blocked_cells > 0 here --
    the case the shipped bug was invisible in the zero case."""
    run = _full_run(tmp_path)
    text = brief.gate_brief(run, 1)
    line = next(
        line for line in text.splitlines() if "capability cells" in line and "hop-depth" in line
    )
    capability_cells = int(re.search(r"(\d+) capability cells", line).group(1))
    hop_slots = int(re.search(r"(\d+) hop-depth slots", line).group(1))
    blocked_match = re.search(r"-\s*(\d+) blocked", line)
    blocked = int(blocked_match.group(1)) if blocked_match else 0
    denominator = int(re.search(r"=\s*(\d+)\s*->", line).group(1))

    assert blocked > 0, "fixture must exercise the subtraction path, not just the zero case"
    assert capability_cells + hop_slots - blocked == denominator


def test_gate_one_does_not_raise_on_a_present_but_malformed_world_model(tmp_path):
    """Review finding 1: sizing.implied_size's unguarded reads let a
    malformed-but-present 01-world-model.json raise straight through
    gate_brief -- ArtifactError on bad JSON -- turning a report into exit 2.
    Exercised through cli.main, the actual promise gate-brief makes, not just
    the library function directly."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    run.world_model.write_text("{not valid json", encoding="utf-8")
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_the_gate_two_brief_renders_the_real_coverage_matrix_and_verdict(tmp_path):
    """Review finding 3: the only prior coverage of gates 2/3 exercised the
    early-exit "not reached yet" branch, so a rendering that dropped or
    mis-mapped a real capability_matrix/goal_matrix/progress field would have
    passed every test in the diff. `build_toy_run`'s default `upto=None`
    already ships `toy_coverage()` (tests/toy.py) with known numbers -- 4/4
    capability cells, 2/2 goals, round 1 with 4 new cells and 0 holes, verdict
    converged -- so this is a real oracle, not an invented fixture."""
    run = build_toy_run(tmp_path / "runs")
    text = brief.gate_brief(run, 2)
    assert "Coverage verdict: converged" in text
    assert "capability cells: 4/4" in text
    assert "goals: 2/2" in text
    assert "round 1: 4 new cells this round, 0 rounds without progress" in text
    assert "open holes: 0" in text


def test_the_gate_three_brief_tallies_the_real_verdicts(tmp_path):
    """Same oracle as the gate-2 test above: `build_toy_run`'s default writes
    `toy_verdict()` (verdict "accept") for all four SIDS scenarios at
    challenge, so the tally this asserts is the fixture's real content, not a
    hand-invented one."""
    run = build_toy_run(tmp_path / "runs")
    text = brief.gate_brief(run, 3)
    assert "Verdict tallies (4 instances challenged)" in text
    assert "accept: 4" in text


def test_gate_two_does_not_raise_on_a_present_but_malformed_world_model(tmp_path):
    """Same review finding as the gate-1 test above, a second call site: gate
    2 also calls `implied_size`, so a world model missing `denominator` must
    not turn its KeyError into an exit-1 fabricated finding or an exit-2
    usage error there either.

    Renamed from ...malformed_coverage_document (Task 20's review): the
    fixture below has always corrupted `run.world_model`, never
    `run.coverage_latest`, so the old name and docstring described a case
    nothing here exercises. Checked before renaming rather than repointing:
    `_gate_2` reads every coverage field through `.get(..., default)` after
    an early return on `coverage is None` (`_quietly` swallows bad JSON), so
    there is no unguarded coverage-document read left for a fixture change to
    reach -- pointing this at `run.coverage_latest` would pass trivially and
    prove nothing. The malformed-world-model path is the real second call
    site worth pinning, so the name now says that instead."""
    run = build_toy_run(tmp_path / "runs", upto="score-seal")
    world = read_json(run.world_model)
    del world["denominator"]
    write_json(run.world_model, world)
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "2"]) == 0


UTILISATION_HEADER = "Claim utilisation, per input"


@pytest.mark.parametrize("label", ["malformed", "locked-file", "locked-folder"])
def test_gate_two_says_an_unreadable_coverage_report_is_unreadable_not_absent(tmp_path, label):
    """`_quietly` returns None for missing, locked and malformed alike, and gate 2
    used to render all three as "latest.json is absent" -- while `validate --stage
    score-seal` named the broken JSON. A reader told "absent" re-runs the stage;
    a reader told "could not be read" repairs what it wrote. The locked-folder
    case is the one `Path.is_file()` alone would get wrong: it answers False when
    `stat` is refused, which would put "absent" straight back."""
    if label != "malformed" and os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = build_toy_run(tmp_path / "runs")
    if label == "malformed":
        run.coverage_latest.write_text("{truncated", encoding="utf-8")
        locked = None
    elif label == "locked-file":
        locked, mode = run.coverage_latest, 0o644
    else:
        locked, mode = run.coverage_dir, 0o755
    if locked is not None:
        locked.chmod(0o000)
    try:
        text = brief.gate_brief(run, 2)
        assert "is absent" not in text, text
        assert "03-coverage/latest.json" in text
        assert "could not be read" in text
        assert "`rubrica validate --stage score-seal`" in text
        if label != "locked-folder":
            assert "is present but could not be read" in text
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "2"]) == 0
    finally:
        if locked is not None:
            locked.chmod(mode)


def test_gate_two_still_says_a_missing_coverage_report_is_absent(tmp_path):
    """The other direction of the test above: a run that never sealed a score
    keeps the "not yet" wording, so the split is not "always say unreadable"."""
    run = build_toy_run(tmp_path / "runs")
    run.coverage_latest.unlink()
    text = brief.gate_brief(run, 2)
    assert "No coverage report yet (03-coverage/latest.json is absent)." in text
    assert "could not be read" not in text
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "2"]) == 0


def test_gate_one_says_a_malformed_world_model_is_unreadable_not_absent(tmp_path):
    """Gate 1's utilisation block, same defect as gate 2's coverage line: a
    broken 01-world-model.json rendered "no world model yet", which points the
    reader at the seal as if it had never run."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    run.world_model.write_text("{not valid json", encoding="utf-8")
    block = _section(brief.gate_brief(run, 1), UTILISATION_HEADER)
    assert "no world model yet" not in block, block
    assert "01-world-model.json is present but could not be read" in block
    assert "`rubrica validate --stage reconcile-seal`" in block
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_gate_one_still_says_no_world_model_yet_when_it_is_missing(tmp_path):
    run = build_toy_run(tmp_path / "runs", upto="extract")
    assert not run.world_model.exists()
    block = _section(brief.gate_brief(run, 1), UTILISATION_HEADER)
    assert "(no world model yet; nothing to report)" in block
    assert "could not be read" not in block


SWEEP_HEADER = "Reconcile sweep"
VERDICT_HEADER = "Verdict tallies"


@pytest.mark.parametrize("label", ["malformed", "locked-file"])
def test_gate_three_names_an_unreadable_verdict_file_instead_of_dropping_it(tmp_path, label):
    """Gate 3 used to skip a verdict that was not a readable JSON object, so a
    corrupt `scn-open.json` turned "4 instances challenged / accept: 4" into a
    clean-looking "3 ... / accept: 3" with nothing else -- while `validate
    --stage challenge` named the broken file. The tally still counts only what it
    read; the brief must now say what it could not."""
    if label != "malformed" and os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = build_toy_run(tmp_path / "runs")
    target = run.verdict("scn-open")
    assert target.is_file()
    if label == "malformed":
        target.write_text("{trunc\n", encoding="utf-8")
    else:
        target.chmod(0o000)
    try:
        text = brief.gate_brief(run, 3)
        block = _section(text, VERDICT_HEADER)
        assert (
            "\nVerdict tallies (3 instances challenged; 1 verdict file unreadable, not counted)\n"
            in text
        ), text
        assert "accept: 3" in block
        assert (
            "05-verdicts/scn-open.json is present but could not be read -- "
            "`rubrica validate --stage challenge` names the defect"
        ) in block, block
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "3"]) == 0
    finally:
        target.chmod(0o644)


def test_gate_three_with_every_verdict_readable_names_nothing_unreadable(tmp_path):
    """The other direction: the clean toy run keeps its old header byte for byte,
    so the new wording is not simply always printed."""
    run = build_toy_run(tmp_path / "runs")
    text = brief.gate_brief(run, 3)
    block = _section(text, VERDICT_HEADER)
    assert "\nVerdict tallies (4 instances challenged)\n" in text
    assert "could not be read" not in block
    assert "unreadable" not in block


# --- gate 3's calibration block ----------------------------------------------------
# Each test builds the toy artifact run (tests/toy_artifact.py) through challenge. All
# but the "not run" test then run the real calibrate stage over it, so every verdict
# is one the code writes.

PLAN, QUIET = ARTIFACT_SIDS


def _calibrated_artifact_run(tmp_path) -> RunPaths:
    """The toy artifact run with a verdict for each instance: scn-plan's fails."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    reference_b_below_1(run, PLAN)
    calibrate_run(run)
    assert read_json(run.calibration(PLAN))["ok"] is False
    assert read_json(run.calibration(QUIET))["ok"] is True
    return run


def _calibration_lines(run: RunPaths) -> list[str]:
    return _section(brief.gate_brief(run, 3), brief.CALIBRATION_HEADER).splitlines()


def _instance_lines(lines: list[str]) -> list[str]:
    """The lines that name an artifact instance and its state."""
    return [line for line in lines if line.startswith(tuple(f"  {sid}:" for sid in ARTIFACT_SIDS))]


def _under(lines: list[str], sid: str) -> list[str]:
    """The lines printed under `sid`'s instance line, before the next line at its depth."""
    start = next(i for i, line in enumerate(lines) if line.startswith(f"  {sid}:"))
    under = []
    for line in lines[start + 1 :]:
        if not line.startswith("    "):
            break
        under.append(line)
    return under


def _failing_and_missing(run: RunPaths):
    """scn-plan's verdict fails, and scn-quiet's is removed."""
    run.calibration(QUIET).unlink()
    counts = "0 pass, 1 fail, 0 out of date, 1 missing, 0 malformed"
    return {PLAN: "fail", QUIET: "missing"}, counts


def _out_of_date(run: RunPaths):
    """The seed changes after calibrate ran, so scn-plan's failing verdict is out of date."""
    seed = read_json(run.seed(PLAN))
    seed["collections"]["run"][0]["title"] = "Plan a brief with two areas, rewritten"
    write_json(run.seed(PLAN), seed)
    counts = "1 pass, 0 fail, 1 out of date, 0 missing, 0 malformed"
    return {PLAN: "out of date", QUIET: "pass"}, counts


def _malformed(run: RunPaths):
    """scn-plan's verdict fails, and scn-quiet's records an `ok` that is not a boolean."""
    verdict = read_json(run.calibration(QUIET))
    verdict["ok"] = "yes"
    write_json(run.calibration(QUIET), verdict)
    counts = "0 pass, 1 fail, 0 out of date, 0 missing, 1 malformed"
    return {PLAN: "fail", QUIET: "malformed"}, counts


@pytest.mark.parametrize(
    "make",
    [_failing_and_missing, _out_of_date, _malformed],
    ids=["failing-and-missing", "out-of-date", "malformed"],
)
def test_gate_3_lists_each_artifact_instance_with_its_calibration_state(tmp_path, make):
    """After the verdict tallies, one line per active artifact instance with its state,
    the findings check-refs gives for it, and a count line.

    The toy artifact run has two instances, so the four states that need a reader
    are split across three cases: a failing and a missing verdict; a verdict that
    is failing and out of date; and a failing and a malformed verdict. The
    out-of-date state comes first, as in check-refs, so the second case must not
    show the old verdict's failure."""
    run = _calibrated_artifact_run(tmp_path)
    states, counts = make(run)
    recorded = read_json(run.calibration(PLAN))["findings"]
    text = brief.gate_brief(run, 3)
    assert text.index(VERDICT_HEADER) < text.index(brief.CALIBRATION_HEADER)
    lines = _calibration_lines(run)

    order = [s["id"] for s in read_json(run.scenarios)["scenarios"]]
    assert _instance_lines(lines) == [f"  {sid}: {states[sid]}" for sid in order]
    assert lines[1] == f"  2 active artifact instances: {counts}"

    # Every finding check-refs gives for an instance is printed under its line, and
    # nothing else is.
    world, scenarios = read_json(run.world_model), read_json(run.scenarios)
    for state in refs.calibration_states(run, world, scenarios):
        under = _under(lines, state.scenario_id)
        assert len(under) == len(state.findings), under
        for finding in state.findings:
            assert any(finding.message in line for line in under), (finding, under)

    # The verdict's own findings, read from the file calibrate wrote: shown when it
    # fails, and not shown when it is out of date.
    plan = "\n".join(_under(lines, PLAN))
    for entry in recorded:
        if states[PLAN] == "fail":
            assert f"04-instances/{PLAN}/{entry['file']}" in plan
            assert entry["message"] in plan
        else:
            assert entry["message"] not in "\n".join(lines)
    if states[PLAN] == "out of date":
        assert "out of date" in plan
        assert f"04-instances/{PLAN}/seed.json" in plan
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "3"]) == 0


def test_gate_3_lists_each_failed_calibration_rejection(tmp_path):
    """A scenario rejected as failed_calibration is not active, so it has no instance
    line. The block lists it under the instance lines instead."""
    run = _calibrated_artifact_run(tmp_path)
    document = read_json(run.scenarios)
    [plan] = [s for s in document["scenarios"] if s["id"] == PLAN]
    plan.update(status="rejected", rejected_reason="failed_calibration")
    write_json(run.scenarios, document)
    # A run that check-refs finds consistent: the rejection has its failing verdict.
    world, scenarios = read_json(run.world_model), read_json(run.scenarios)
    assert refs.check_calibration(run, world, scenarios) == []

    lines = _calibration_lines(run)
    assert _instance_lines(lines) == [f"  {QUIET}: pass"]
    assert lines[1] == (
        "  1 active artifact instance: 1 pass, 0 fail, 0 out of date, 0 missing, 0 malformed"
    )
    header = lines.index(f"  {brief.CALIBRATION_REJECTED}")
    assert header > lines.index(f"  {QUIET}: pass")
    assert lines[header + 1 :] == [f"    {PLAN}"]


def test_gate_3_lists_no_rejection_when_none_failed_calibration(tmp_path):
    """The other direction: a rejection for another reason is not listed."""
    run = _calibrated_artifact_run(tmp_path)
    document = read_json(run.scenarios)
    [plan] = [s for s in document["scenarios"] if s["id"] == PLAN]
    plan.update(status="rejected", rejected_reason="ambiguous")
    write_json(run.scenarios, document)
    lines = _calibration_lines(run)
    assert f"  {brief.CALIBRATION_REJECTED}" not in lines
    assert not [line for line in lines if PLAN in line]


def test_gate_3_says_calibration_not_run_without_05_calibration(tmp_path):
    """No 05-calibration/ means calibrate has not run. check-refs gives no finding
    then, and the brief says so instead of calling every verdict missing."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    assert not run.calibration_dir.exists()
    lines = _calibration_lines(run)
    assert lines[1:] == [f"  ({brief.CALIBRATION_NOT_RUN})"]
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "3"]) == 0


def test_gate_3_says_calibration_not_run_when_05_calibration_is_a_file(tmp_path):
    """check-refs holds the verdicts only when 05-calibration/ is a directory
    (refs.check_calibration), so a regular file there gets no verdict finding.
    The brief uses the same test, and does not list every instance as missing.
    Measured before: both instances were listed as "missing", each with a
    finding check-refs never gives. The line names the condition: the path
    exists here, so "does not exist" would be false."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    run.calibration_dir.write_text("not a directory\n", encoding="utf-8")
    world, scenarios = read_json(run.world_model), read_json(run.scenarios)
    assert refs.check_calibration(run, world, scenarios) == []
    lines = _calibration_lines(run)
    assert lines[1:] == [f"  ({brief.CALIBRATION_NOT_RUN})"]
    assert lines[1].startswith("  (calibration not run: 05-calibration/ is not a directory; ")
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "3"]) == 0


def test_gate_3_prints_a_recorded_message_over_two_lines_on_one_line(tmp_path):
    """The verdict keeps a pack's exception text as it was, newline and all.
    Under each instance, each finding is one line, in check-refs' own words.
    Measured before: the second half of each message took a line of its own."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    render_raises_over_two_lines(run)
    calibrate_run(run)
    lines = _calibration_lines(run)
    for sid in ARTIFACT_SIDS:
        recorded = read_json(run.calibration(sid))["findings"]
        assert recorded, "fixture-cannot-reach: no finding recorded"
        under = _under(lines, sid)
        assert len(under) == len(recorded), under
        for line in under:
            assert line.startswith(f"    04-instances/{sid}/"), line
            assert line.endswith(f": {RAISED_OVER_TWO_LINES}"), line


def test_gate_3_names_a_malformed_verdict_field_by_its_pointer(tmp_path):
    """A malformed verdict's finding is at the field it names. Under the instance,
    the line is the verdict's path, then `#` and the pointer, then check-refs'
    message, as check-refs prints the finding."""
    run = _calibrated_artifact_run(tmp_path)
    _malformed(run)
    assert _under(_calibration_lines(run), QUIET) == [
        f"    05-calibration/{QUIET}.json#/ok: the calibration verdict's ok is a string, not "
        "true or false; re-run `rubrica calibrate --run`, which writes the verdict again"
    ]


@pytest.mark.parametrize("target", ["verdict", "seed"])
def test_gate_3_names_unreadable_calibration_input_instead_of_raising(tmp_path, target):
    """calibration_states raises on a file that exists and cannot be read, as every
    check-refs checker does: a PermissionError for a verdict, and a UsageError for an
    instance file a verdict records. Gate 3 is a report, so it prints one line in
    place of the count and instance lines and still exits 0."""
    if os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = _calibrated_artifact_run(tmp_path)
    path = run.calibration(PLAN) if target == "verdict" else run.seed(PLAN)
    raised = PermissionError if target == "verdict" else UsageError
    path.chmod(0o000)
    try:
        world, scenarios = read_json(run.world_model), read_json(run.scenarios)
        with pytest.raises(raised):
            refs.calibration_states(run, world, scenarios)
        lines = _calibration_lines(run)
        assert lines[1:] == [f"  ({brief.CALIBRATION_UNREADABLE})"]
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "3"]) == 0
    finally:
        path.chmod(0o644)


def test_gate_3_is_unchanged_on_a_tool_run(tmp_path):
    """A run with no artifact scenario gets no calibration block: its gate 3 is the
    same, byte for byte, as before the block existed. The same holds with a
    05-calibration/ directory on disk."""
    run = build_toy_run(tmp_path / "runs")
    expected = f"GATE 3 -- {run.root}\n\nVerdict tallies (4 instances challenged)\n  accept: 4\n"
    assert brief.gate_brief(run, 3) == expected
    run.calibration_dir.mkdir()
    assert brief.gate_brief(run, 3) == expected


# --- gate 4: the failure list and its rulings ------------------------------------------
# The scored run is the toy trials run (tests/harness_run.py) with test_trials' three
# trials imported and scored: scn-plan has the causes `incomplete` (its trial t3 timed
# out) and `assertion:r-south` (t2 wrote only the north item), and scn-quiet has none.

INCOMPLETE, SOUTH = "incomplete", "assertion:r-south"
PASSES = (
    "No gate-4 finding is open: gate 4 passes with a `human gate 4: <note>` line in "
    "decisions.md, in a human's words."
)


def _scored_trials_run(tmp_path) -> RunPaths:
    run = build_toy_trials_run(tmp_path / "runs")
    harness = tmp_path / "harness"
    harness.mkdir()
    _three_trials(run, harness)
    assert cli.main(["smoke", "--run", str(run.root), "--runs", str(harness)]) == 0
    return run


def _rule_every_cause(run: RunPaths) -> None:
    for cause in (INCOMPLETE, SOUTH):
        rulings.record(run, PLAN, cause, "agent_error", f"the agent caused {cause}")


def _usage(run: RunPaths) -> str:
    """The brief's closing lines on ruling: the rule command, then what a task defect asks for."""
    return (
        f"Rule a cause: rubrica rule --run {run.root} --scenario SID --cause CAUSE --ruling "
        "agent_error|task_defect|pack_defect --reason TEXT [--remove]\n"
        f"A task ruled a task defect gets one fix, started by rubrica fix-start --run "
        f"{run.root} --scenario SID, made by an rb-instantiate dispatch with RUBRICA_FIX=1 "
        f"and checked by rubrica fix-check --run {run.root} --scenario SID; a ruling with "
        "--remove removes it with no fix, and a second task defect, or a fix that fails its "
        "check, removes it."
    )


def _part(text: str, header: str) -> list[str]:
    """The lines of one part of the gate-4 brief under its header, blank lines left out."""
    return [line for line in _section(text, header).splitlines()[1:] if line]


def _unreadable_report(tmp_path) -> RunPaths:
    run = _scored_trials_run(tmp_path)
    run.trials_report.write_text("{not json", encoding="utf-8")
    return run


def test_gates_include_4():
    assert brief.GATES == (0, 1, 2, 3, 4)


def test_gate_4_on_a_tool_run_says_there_is_none(tmp_path):
    run = build_toy_run(tmp_path / "runs")
    assert not refs.has_artifact_scenario(read_json(run.world_model), read_json(run.scenarios))
    assert brief.gate_brief(run, 4) == (
        f"GATE 4 -- {run.root}\n\nThis run has no artifact task, so it has no gate 4.\n"
    )
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 0


def test_gate_4_with_no_trials_says_to_import(tmp_path):
    """One --runs takes one path, so the text asks for one --runs per run folder, or one
    for a folder that holds them: a `--runs <their folders>` form invites `--runs a b`,
    which is exit 2."""
    run = build_toy_trials_run(tmp_path / "runs")
    assert not run.trials_report.exists()
    text = (
        f"No real runs are imported yet. Gate 4 needs the harness to run each case of "
        f"06-dataset/, then rubrica smoke --run {run.root} --runs FOLDER, with one --runs "
        "for each run folder, or one for a folder that holds them."
    )
    assert brief.GATE_4_NO_TRIALS.format(root=run.root) == text
    assert "<their folders>" not in text
    assert brief.gate_brief(run, 4) == f"GATE 4 -- {run.root}\n\n{text}\n"
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 0


def test_gate_4_exists_whatever_the_status_of_its_artifact_tasks(tmp_path):
    """Any artifact scenario in 02-scenarios.json gives the run a gate 4, a rejected
    one too (refs.has_artifact_scenario)."""
    run = build_toy_trials_run(tmp_path / "runs")
    document = read_json(run.scenarios)
    for scenario in document["scenarios"]:
        scenario.update(status="rejected", rejected_reason="ambiguous")
    write_json(run.scenarios, document)
    assert refs.active_artifact_scenarios(read_json(run.world_model), document) == []
    assert refs.has_artifact_scenario(read_json(run.world_model), document)
    assert brief.gate_brief(run, 4).startswith(f"GATE 4 -- {run.root}\n\nNo real runs ")


def test_gate_4_shows_the_failure_list_rulings_and_findings(tmp_path):
    """The failure list as smoke wrote it, one line per cause of the report with its
    ruling, the tasks that need real runs, and the findings check-refs holds gate 4
    to, each as check-refs prints it. With a finding open, the brief does not say that
    gate 4 can pass."""
    run = _scored_trials_run(tmp_path)
    rulings.record(run, PLAN, SOUTH, "agent_error", "the agent wrote only the north item")
    report = read_json(run.trials_report)
    assert [cause["id"] for cause in report["tasks"][0]["causes"]] == [INCOMPLETE, SOUTH]
    unruled = Finding(
        run.trials_report,
        "refs",
        "/tasks/0/causes/0",
        f"the cause {INCOMPLETE} of {PLAN} has no ruling; rule it with rubrica rule --run "
        f"{run.root} --scenario {PLAN} --cause {INCOMPLETE} --ruling "
        "agent_error|task_defect|pack_defect --reason TEXT",
    )
    assert refs.gate_4_findings(run) == [unruled]
    assert brief.gate_brief(run, 4) == (
        f"GATE 4 -- {run.root}\n\n"
        + trials.render_failures(report)
        + "\nRulings in force\n"
        + f"  {PLAN} {INCOMPLETE}: no ruling\n"
        + f"  {PLAN} {SOUTH}: agent_error: the agent wrote only the north item\n"
        + "\nTasks that need real runs\n  None.\n"
        + f"\nOpen gate-4 findings\n  {unruled}\n"
        + f"\n{_usage(run)}\n"
    )
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 0


def test_gate_4_lists_a_task_that_needs_real_runs(tmp_path):
    """A duplicate made active after the task it duplicates was rejected has no
    instance, no case and no trial. The brief names it with check-refs' text."""
    run = _scored_trials_run(tmp_path)
    _rule_every_cause(run)
    _add_scenario(run, AGAIN)
    message = (
        f"the artifact task {AGAIN} has no instance, no case in 06-dataset and no trial; "
        f"dispatch rb-instantiate and rb-challenge for it, run rubrica calibrate --run "
        f"{run.root} and rubrica emit --run {run.root} --format aeh, then run its case with "
        "the harness and import it"
    )
    assert [finding.message for finding in refs.untried_tasks(run)] == [message]
    text = brief.gate_brief(run, 4)
    assert _part(text, brief.UNTRIED_HEADER) == [f"  {message}"]
    assert _part(text, brief.OPEN_FINDINGS_HEADER) == [
        f"  {Finding(run.trials_report, 'refs', '', message)}"
    ]


def test_gate_4_with_nothing_open_says_none(tmp_path):
    run = _scored_trials_run(tmp_path)
    _rule_every_cause(run)
    assert refs.gate_4_findings(run) == []
    text = brief.gate_brief(run, 4)
    assert _part(text, brief.RULINGS_HEADER) == [
        f"  {PLAN} {INCOMPLETE}: agent_error: the agent caused {INCOMPLETE}",
        f"  {PLAN} {SOUTH}: agent_error: the agent caused {SOUTH}",
    ]
    assert _part(text, brief.UNTRIED_HEADER) == ["  None."]
    assert _part(text, brief.OPEN_FINDINGS_HEADER) == ["  None."]
    assert refs.check_dataset(run) == []
    assert text.endswith(f"\n\n{_usage(run)}\n{PASSES}\n")


def test_gate_4_after_a_repack_names_the_earlier_pack_and_does_not_pass(tmp_path):
    """Every trial scores 1, so nothing is open and the brief says gate 4 can pass. A
    repack that moves no score leaves 07-trials.json pinned to the old pack: its
    open findings name the report's pack_sha256, and the brief no longer says gate 4
    can pass."""
    run = build_toy_trials_run(tmp_path / "runs")
    harness = tmp_path / "harness"
    harness.mkdir()
    _write(run, harness, "t1", {PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET)})
    assert cli.main(["smoke", "--run", str(run.root), "--runs", str(harness)]) == 0
    assert refs.gate_4_findings(run) == []
    assert brief.gate_brief(run, 4).endswith(f"\n{PASSES}\n")
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    argv = ["repack", "--run", str(run.root), "--pack", str(pack), "--reason", "a comment"]
    assert cli.main(argv) == 0
    earlier = Finding(
        run.trials_report, "refs", "/pack_sha256", rulings.scored_an_earlier_pack(run)
    )
    assert refs.gate_4_findings(run) == [earlier]
    text = brief.gate_brief(run, 4)
    assert _part(text, brief.OPEN_FINDINGS_HEADER) == [f"  {earlier}"]
    assert PASSES not in text
    assert text.endswith(f"\n\n{_usage(run)}\n")


def test_gate_4_on_a_dataset_out_of_date_says_to_emit_and_smoke_again(tmp_path):
    """A removal that stopped after the seals and before emit: score rejected scn-quiet,
    and 06-dataset/ still has its case. gate 4's findings do not see it, since the
    report still matches 06-dataset/, but check-refs finds 06-dataset/ out of date.
    The brief says to emit and smoke again, and does not say gate 4 can pass."""
    run = _scored_trials_run(tmp_path)
    _rule_every_cause(run)
    document = read_json(run.scenarios)
    for scenario in document["scenarios"]:
        if scenario["id"] == QUIET:
            scenario.update(status="rejected", rejected_reason="out_of_scope")
    write_json(run.scenarios, document)
    assert refs.gate_4_findings(run) == []
    assert refs.check_dataset(run) != []
    text = brief.gate_brief(run, 4)
    stale = (
        f"06-dataset/ is out of date; run rubrica emit --run {run.root} --format aeh and "
        f"rubrica smoke --run {run.root} again before gate 4."
    )
    assert brief.GATE_4_DATASET_OUT_OF_DATE.format(root=run.root) == stale
    assert _part(text, brief.OPEN_FINDINGS_HEADER) == ["  None."]
    assert PASSES not in text
    assert text.endswith(f"\n\n{stale}\n\n{_usage(run)}\n")
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 0


def test_gate_4_on_a_report_with_no_cause_has_no_ruling_to_show(tmp_path):
    """Every trial scores 1, so the report lists no cause and none waits for a ruling."""
    run = build_toy_trials_run(tmp_path / "runs")
    harness = tmp_path / "harness"
    harness.mkdir()
    _write(run, harness, "t1", {PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET)})
    assert cli.main(["smoke", "--run", str(run.root), "--runs", str(harness)]) == 0
    assert [task["causes"] for task in read_json(run.trials_report)["tasks"]] == [[], []]
    text = brief.gate_brief(run, 4)
    assert _part(text, brief.RULINGS_HEADER) == ["  None."]
    assert _part(text, brief.OPEN_FINDINGS_HEADER) == ["  None."]


@pytest.mark.parametrize("bad", ["not-json", "wrong-kind"])
def test_gate_4_on_a_report_that_is_not_a_trials_report(tmp_path, bad):
    """One line takes the place of the failure list and the rulings. The other two
    parts stay, and the open findings name the report."""
    run = _scored_trials_run(tmp_path)
    if bad == "not-json":
        run.trials_report.write_text("{not json", encoding="utf-8")
    else:
        run.trials_report.write_bytes(run.replay_report.read_bytes())
    [finding] = refs.gate_4_findings(run)
    assert finding.artifact == run.trials_report
    assert finding.message.startswith("07-trials.json is not a trials report: ")
    assert brief.gate_brief(run, 4) == (
        f"GATE 4 -- {run.root}\n\n"
        "07-trials.json is not a readable trials report; the open findings below name it.\n"
        "\nTasks that need real runs\n  None.\n"
        f"\nOpen gate-4 findings\n  {finding}\n"
        f"\n{_usage(run)}\n"
    )
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 0


@pytest.mark.parametrize("bad", ["not-json", "wrong-kind"])
def test_gate_4_on_a_rulings_file_that_is_not_a_rulings_document_is_exit_2(tmp_path, capsys, bad):
    """A person writes 07-rulings.json, so one that is not a rulings document is a
    usage error, as it is for check-refs (rulings.load)."""
    run = _scored_trials_run(tmp_path)
    if bad == "not-json":
        run.rulings.write_text("{", encoding="utf-8")
    else:
        run.rulings.write_bytes(run.trials_report.read_bytes())
    with pytest.raises(UsageError, match="07-rulings.json is not a rulings document"):
        brief.gate_brief(run, 4)
    capsys.readouterr()
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "07-rulings.json is not a rulings document" in err


@pytest.mark.parametrize(
    "make",
    [
        lambda tmp_path: build_toy_run(tmp_path / "runs"),
        lambda tmp_path: build_toy_trials_run(tmp_path / "runs"),
        _scored_trials_run,
        _unreadable_report,
    ],
    ids=["tool-run", "no-trials", "scored", "unreadable-report"],
)
def test_gate_4_leads_with_the_waivers_in_force_in_every_branch(tmp_path, make):
    run = make(tmp_path)
    _waive(run)
    assert brief.gate_brief(run, 4).startswith(
        f"GATE 4 -- {run.root}\n\n{brief.WAIVERS_HEADER}: 1\n"
    )


@pytest.mark.parametrize("locked", ["stored-trial", "report"])
def test_gate_4_names_a_trials_file_the_os_will_not_read_instead_of_raising(
    tmp_path, capsys, locked
):
    """Gate 3's pattern for input that cannot be read
    (test_gate_3_names_unreadable_calibration_input_instead_of_raising): one line
    names the file and check-refs in place of every part, under the waivers in
    force, and the brief exits 0. The OSError came from check_stored_trials for
    the trial and from refs.trials_report for the report."""
    if os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = _scored_trials_run(tmp_path)
    _waive(run)
    failures = trials.render_failures(read_json(run.trials_report))
    head = brief.gate_brief(run, 4).partition(failures)[0]
    assert head.startswith(f"GATE 4 -- {run.root}\n\n{brief.WAIVERS_HEADER}: 1\n")
    if locked == "stored-trial":
        path, where = run.trial("t1", PLAN), f"07-trials/t1/{PLAN}/trial.json"
    else:
        path, where = run.trials_report, "07-trials.json"
    path.chmod(0o000)
    try:
        expected = (
            f"{head}{where} could not be read -- `rubrica check-refs --run {run.root}` "
            "names the defect.\n"
        )
        assert brief.gate_brief(run, 4) == expected
        capsys.readouterr()
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 0
        # print() adds its own newline after the brief.
        assert capsys.readouterr().out == expected + "\n"
    finally:
        path.chmod(0o644)


@pytest.mark.parametrize("locked", ["rulings", "replay", "dataset-index"])
def test_gate_4_on_another_file_the_os_will_not_read_is_exit_2(tmp_path, capsys, locked):
    """Only the trials files get the line. 07-rulings.json is read when 07-trials.json
    is a readable trials report, and it raises as for check-refs; any other file
    stays exit 2 on cli.py's shared catch, an OSError for 07-replay.json and a
    UsageError for 06-dataset/index.json (refs.current_sha256)."""
    if os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = _scored_trials_run(tmp_path)
    _rule_every_cause(run)
    path = {
        "rulings": run.rulings,
        "replay": run.replay_report,
        "dataset-index": run.dataset_index,
    }[locked]
    path.chmod(0o000)
    try:
        capsys.readouterr()
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 2
        out, err = capsys.readouterr()
        assert out == ""
        assert path.name in err
    finally:
        path.chmod(0o644)


# --- gate 4: the one fix of a task ruled a task defect ---------------------------------
# `incomplete` is ruled an agent error (entry 0) and r-south a task defect (entry 1), and
# the fix record answers entry 1, as rubrica fix-start writes it (tests/toy_fix.py).
SOUTH_REASON = "the brief never names south"
SEED_CHANGED = "seed.json changed; a fix keeps the seed byte for byte"


def _ruled_a_task_defect(tmp_path) -> RunPaths:
    run = _scored_trials_run(tmp_path)
    rulings.record(run, PLAN, INCOMPLETE, "agent_error", "the agent timed out")
    rulings.record(run, PLAN, SOUTH, "task_defect", SOUTH_REASON)
    return run


def _fix_south(run: RunPaths, check: dict | None = None) -> None:
    write_fix(run, PLAN, answered=[(1, rulings.load(run)[1])], check=check)


def _headers(text: str) -> list[str]:
    """The headers of the gate-4 brief's parts that list lines, in order."""
    known = {
        brief.RULINGS_HEADER,
        brief.FIXES_HEADER,
        brief.UNTRIED_HEADER,
        brief.OPEN_FINDINGS_HEADER,
    }
    return [line for line in text.splitlines() if line in known]


@pytest.mark.parametrize(
    "state,line",
    [
        ("passed-changed", f"  {PLAN}: passed at {CHECKED}; changed r-south, removed none"),
        ("passed-removed", f"  {PLAN}: passed at {CHECKED}; changed none, removed r-south"),
        ("failed", f"  {PLAN}: failed at {CHECKED}: {SEED_CHANGED}; to be removed"),
    ],
)
def test_gate_4_lists_each_fix_and_its_state(tmp_path, state, line):
    """A part after the rulings, one line per record: a passed fix with the named
    assertions it changed and removed, and a failed one with its first problem. A
    failed fix asks for the task's removal. An open fix has its own test below."""
    run = _ruled_a_task_defect(tmp_path)
    check = {
        "passed-changed": checked(run, PLAN, changed=["r-south"]),
        "passed-removed": checked(run, PLAN, removed=["r-south"]),
        "failed": checked(run, PLAN, problems=[SEED_CHANGED, "another problem"]),
    }[state]
    _fix_south(run, check)
    assert brief.FIXES_HEADER == "Fixes"
    text = brief.gate_brief(run, 4)
    assert _part(text, brief.FIXES_HEADER) == [line]
    assert _headers(text) == [
        brief.RULINGS_HEADER,
        brief.FIXES_HEADER,
        brief.UNTRIED_HEADER,
        brief.OPEN_FINDINGS_HEADER,
    ]
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 0


def test_gate_4_lists_an_open_fix_with_each_cause_it_answers(tmp_path):
    """An open fix names each cause its record answers, in the record's order: here
    a second task_defect, written by hand, on a cause the report does not list."""
    run = _scored_trials_run(tmp_path)
    entries = [
        {
            "scenario_id": PLAN,
            "cause_id": cause,
            "ruling": ruling,
            "reason": "ruled by hand",
            "recorded_at": STARTED,
            "pack_sha256": None,
        }
        for cause, ruling in (
            (INCOMPLETE, "agent_error"),
            (SOUTH, "task_defect"),
            ("assertion:r-north", "task_defect"),
        )
    ]
    run_id = read_json(run.manifest)["run_id"]
    write_json(run.rulings, {"schema_version": "0.1", "run_id": run_id, "rulings": entries})
    write_fix(run, PLAN, answered=[(1, entries[1]), (2, entries[2])])
    assert _part(brief.gate_brief(run, 4), brief.FIXES_HEADER) == [
        f"  {PLAN}: open since {STARTED}; answers {SOUTH}, assertion:r-north"
    ]


def test_gate_4_says_a_failed_fix_removed_its_task_once_it_is_rejected(tmp_path):
    """Once score has rejected the task, the record is history: it no longer says the
    task is to be removed."""
    run = _ruled_a_task_defect(tmp_path)
    _fix_south(run, checked(run, PLAN, problems=[SEED_CHANGED]))
    document = read_json(run.scenarios)
    for scenario in document["scenarios"]:
        if scenario["id"] == PLAN:
            scenario.update(status="rejected", rejected_reason="task_defect")
    write_json(run.scenarios, document)
    assert _part(brief.gate_brief(run, 4), brief.FIXES_HEADER) == [
        f"  {PLAN}: failed at {CHECKED}: {SEED_CHANGED}; removed"
    ]


def test_gate_4_says_a_passed_fix_removed_its_task_once_it_is_rejected(tmp_path):
    """A fixed task can be removed later: by a task_defect ruled on what the fixed task
    scored, or by a challenge or calibration that rejects it. Once score has rejected
    it, its passed fix's line ends `; removed`, as a failed fix's does."""
    run = _ruled_a_task_defect(tmp_path)
    _fix_south(run, checked(run, PLAN, changed=["r-south"]))
    document = read_json(run.scenarios)
    for scenario in document["scenarios"]:
        if scenario["id"] == PLAN:
            scenario.update(status="rejected", rejected_reason="task_defect")
    write_json(run.scenarios, document)
    assert _part(brief.gate_brief(run, 4), brief.FIXES_HEADER) == [
        f"  {PLAN}: passed at {CHECKED}; changed r-south, removed none; removed"
    ]


def test_a_ruling_spent_by_a_fix_shows_no_ruling_since_its_fix(tmp_path):
    """A passed fix spends the ruling it answered (rulings.standing). Its cause, still
    in the report, has no ruling since the fix, and the line gives the reason the fix
    answered. An open fix spends nothing, and a ruling made after the fix stands."""
    run = _ruled_a_task_defect(tmp_path)
    agent = f"  {PLAN} {INCOMPLETE}: agent_error: the agent timed out"
    _fix_south(run)
    assert _part(brief.gate_brief(run, 4), brief.RULINGS_HEADER) == [
        agent,
        f"  {PLAN} {SOUTH}: task_defect: {SOUTH_REASON}",
    ]
    write_check(run, PLAN, checked(run, PLAN, changed=["r-south"]))
    assert _part(brief.gate_brief(run, 4), brief.RULINGS_HEADER) == [
        agent,
        f"  {PLAN} {SOUTH}: no ruling since its fix (the fix answered task_defect: {SOUTH_REASON})",
    ]
    rulings.record(run, PLAN, SOUTH, "agent_error", "the agent wrote only the north item")
    assert _part(brief.gate_brief(run, 4), brief.RULINGS_HEADER) == [
        agent,
        f"  {PLAN} {SOUTH}: agent_error: the agent wrote only the north item",
    ]


def test_the_rule_usage_line_names_remove(tmp_path):
    """The rule command the brief closes with gives `--remove`, which `rubrica rule`
    takes, and the next line says what a task defect asks for: one fix, or a removal."""
    run = _ruled_a_task_defect(tmp_path)
    usage, fix = _usage(run).split("\n")
    assert usage.endswith(" --reason TEXT [--remove]")
    assert brief.GATE_4_FIX.format(root=run.root) == fix
    assert f"\n\n{usage}\n{fix}\n" in brief.gate_brief(run, 4)
    argv = ["rule", "--run", str(run.root), "--scenario", PLAN, "--cause", SOUTH]
    assert cli.main([*argv, "--ruling", "task_defect", "--reason", "r", "--remove"]) == 0
    assert rulings.load(run)[-1]["remove"] is True


def test_a_run_with_no_fix_has_no_fixes_part(tmp_path):
    """No record, no part: a task ruled a task defect with no fix started yet, and
    fix-start's temporary folder, which is no record until it is renamed."""
    run = _ruled_a_task_defect(tmp_path)
    assert brief.FIXES_HEADER not in brief.gate_brief(run, 4).splitlines()
    (run.fixes_dir / f".{PLAN}.tmp" / "before").mkdir(parents=True)
    text = brief.gate_brief(run, 4)
    assert brief.FIXES_HEADER not in text.splitlines()
    assert _headers(text) == [
        brief.RULINGS_HEADER,
        brief.UNTRIED_HEADER,
        brief.OPEN_FINDINGS_HEADER,
    ]


def test_gate_4_on_the_last_artifact_task_says_its_removal_is_not_supported(tmp_path):
    """With scn-quiet rejected, scn-plan is the run's one active artifact task. Its
    failed fix asks for a removal that no command can make yet, and the line says so,
    as check-refs' finding in the same brief does. With no trials report no ruling is
    read, so nothing asks for a removal, and the plain form stays."""
    run = _ruled_a_task_defect(tmp_path)
    _fix_south(run, checked(run, PLAN, problems=[SEED_CHANGED]))
    document = read_json(run.scenarios)
    for scenario in document["scenarios"]:
        if scenario["id"] == QUIET:
            scenario.update(status="rejected", rejected_reason="ambiguous")
    write_json(run.scenarios, document)
    assert rulings.removal_empties_the_run(run, rulings.load(run))
    text = brief.gate_brief(run, 4)
    assert _part(text, brief.FIXES_HEADER) == [
        f"  {PLAN}: failed at {CHECKED}: {SEED_CHANGED}; to be removed, but removing the "
        "last artifact task is not supported yet"
    ]
    not_supported = "removing the last artifact task is not supported yet; see "
    assert any(not_supported in line for line in _part(text, brief.OPEN_FINDINGS_HEADER))
    run.trials_report.write_text("{not json", encoding="utf-8")
    text = brief.gate_brief(run, 4)
    assert brief.TRIALS_UNREADABLE in text.splitlines()
    assert _part(text, brief.FIXES_HEADER) == [
        f"  {PLAN}: failed at {CHECKED}: {SEED_CHANGED}; to be removed"
    ]


@pytest.mark.parametrize("bad", ["not-json", "not-a-record"])
def test_gate_4_leaves_out_a_fix_record_that_is_not_one(tmp_path, capsys, bad):
    """The brief reads the records as check-refs and run-summary do
    (fixes.valid_records). A hand-edited fix.json that is not a record is left out: it
    gets no line, and the passed fix it was spends no ruling. The open findings name
    it, in check-refs' words, and the brief exits 0."""
    run = _ruled_a_task_defect(tmp_path)
    _fix_south(run, checked(run, PLAN, changed=["r-south"]))
    path = run.fix(PLAN)
    path.write_text("{" if bad == "not-json" else "{}", encoding="utf-8")
    with pytest.raises(fixes.FixUnreadable) as raised:
        fixes.load(run, PLAN)
    not_one = Finding(path, "refs", "", f"07-fixes/{PLAN} is not a fix record: {raised.value.why}")
    assert not_one in refs.check_fixes(run)
    text = brief.gate_brief(run, 4)
    assert brief.FIXES_HEADER not in text.splitlines()
    assert _part(text, brief.RULINGS_HEADER) == [
        f"  {PLAN} {INCOMPLETE}: agent_error: the agent timed out",
        f"  {PLAN} {SOUTH}: task_defect: {SOUTH_REASON}",
    ]
    assert f"  {not_one}" in _part(text, brief.OPEN_FINDINGS_HEADER)
    capsys.readouterr()
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 0
    # print() adds its own newline after the brief.
    assert capsys.readouterr().out == text + "\n"


@pytest.mark.parametrize("locked", ["folder", "record"])
def test_gate_4_on_a_fixes_folder_or_record_the_os_will_not_read_is_exit_2(
    tmp_path, capsys, locked
):
    """As for check-refs: a 07-fixes/ that cannot be listed (fixes.fixed_ids) is a
    usage error, and a fix.json the OS will not read an OSError, both exit 2 on cli.py's
    shared catch. The brief prints nothing, and the error names the path."""
    if os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = _ruled_a_task_defect(tmp_path)
    _fix_south(run)
    path = {"folder": run.fixes_dir, "record": run.fix(PLAN)}[locked]
    path.chmod(0o000)
    try:
        if locked == "folder":
            with pytest.raises(UsageError, match="cannot read run directory: "):
                brief.gate_brief(run, 4)
        capsys.readouterr()
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "4"]) == 2
        out, err = capsys.readouterr()
    finally:
        path.chmod(0o755 if locked == "folder" else 0o644)
    assert out == ""
    assert str(path) in err


@pytest.mark.parametrize("label", ["malformed", "non-object", "locked-file"])
def test_gate_one_names_an_unreadable_claims_file_instead_of_dropping_its_row(tmp_path, label):
    """Gate 1 used to lose a claims file that was not a readable JSON object: a
    truncated `notes-md.json` removed the `notes-md: 8/8` row and changed nothing
    else, so the block read as complete -- while `validate --stage extract` named
    the defect. The rows still count only what was read; the header and a line
    beneath them now say what was left out."""
    if label == "locked-file" and os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = build_toy_run(tmp_path / "runs")
    target = run.claims_dir / "notes-md.json"
    if label == "malformed":
        target.write_text("{trunc\n", encoding="utf-8")
    elif label == "non-object":
        target.write_text("[]\n", encoding="utf-8")
    else:
        target.chmod(0o000)
    try:
        text = brief.gate_brief(run, 1)
        assert "\nClaim utilisation, per input (1 claims file unreadable, not counted)\n" in text, (
            text
        )
        block = _section(text, UTILISATION_HEADER)
        assert "api-json: 9/10 claims cited (90%)" in block
        assert "trace-json: 2/2 claims cited (100%)" in block
        assert "notes-md: " not in block, block
        assert (
            "01-claims/notes-md.json is present but could not be read -- "
            "`rubrica validate --stage extract` names the defect"
        ) in block, block
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0
    finally:
        target.chmod(0o644)


def test_gate_one_with_every_claims_file_readable_names_nothing_unreadable(tmp_path):
    """The other direction: the clean toy run keeps its utilisation block byte for
    byte, so the new wording is not simply always printed."""
    run = build_toy_run(tmp_path / "runs")
    text = brief.gate_brief(run, 1)
    assert (
        "\nClaim utilisation, per input\n"
        "  api-json: 9/10 claims cited (90%)\n"
        "  notes-md: 8/8 claims cited (100%)\n"
        "  trace-json: 2/2 claims cited (100%)\n\n"
    ) in text, text


def test_gate_one_says_a_malformed_subject_cover_is_unreadable_not_absent(tmp_path):
    """The sweep's first line said "no subject cover yet" for a broken
    01-subjects.json, directly above a line still counting the subjects swept
    from it -- which tells a reader to run a pass whose output wants repair."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    run.subjects.write_text("{not valid json", encoding="utf-8")
    block = _section(brief.gate_brief(run, 1), SWEEP_HEADER)
    assert "no subject cover yet" not in block, block
    assert (
        "01-subjects.json is present but could not be read -- "
        "`rubrica validate --stage reconcile-subjects` names the defect"
    ) in block, block
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_gate_one_still_says_no_subject_cover_yet_when_it_is_missing(tmp_path):
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    run.subjects.unlink()
    block = _section(brief.gate_brief(run, 1), SWEEP_HEADER)
    assert "(no subject cover yet; nothing to report)" in block
    assert "could not be read" not in block


def test_gate_one_names_missing_claims_files_rather_than_a_missing_world_model(tmp_path):
    """With a world model that reads fine and an empty 01-claims/, the utilisation
    block said "no world model yet" -- pointing the reader at a seal that had
    already run. What is missing is the claims, so that is what it must say."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    assert isinstance(read_json(run.world_model), dict)
    for path in list_json(run.claims_dir):
        path.unlink()
    block = _section(brief.gate_brief(run, 1), UTILISATION_HEADER)
    assert "no world model yet" not in block, block
    assert "could not be read" not in block
    assert "(no claims files in 01-claims/; nothing to report)" in block
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_a_surveyed_but_untriaged_run_is_not_told_it_was_minted_by_intake_input(tmp_path):
    """The absent-triage message had two causes and named only one.

    `gate-brief --gate 0` on a run `survey` minted, before triage has written
    its record, printed "This run was minted through `intake --input`, which has
    no catalogue and no triage step at all" -- false, and said to the human at
    precisely the moment they are waiting for triage and asking this command
    whether it has landed. The catalogue is right there on disk, so the two
    cases are mechanically distinguishable and the message now branches on it.
    """
    run = survey.survey(
        corpus_roots=[CORPUS],
        runs_dir=tmp_path / "runs",
        target_name="ticketq",
        target_interface="mcp",
        objective="breadth",
        max_rounds=2,
        max_scenarios=128,
    )
    assert not run.triage.exists()
    text = brief.gate_brief(run, 0)

    assert "intake --input" not in text
    assert "minted by `survey`" in text
    # `triage-seal`, not any `rb-triage*` name: the record this command is waiting
    # for is the sealed one, and a bare "rb-triage" substring would now be
    # satisfied by any member of the family being named for any reason.
    assert "triage-seal" in text, "and it must say what to do next"
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "0"]) == 0


def test_a_run_with_neither_catalogue_nor_triage_still_names_intake_input(tmp_path):
    """The other direction of the branch above: on a run that really was minted
    through `intake --input`, spec §7.1's ruling is unchanged and the message
    must still say so rather than invite a triage dispatch that has no
    catalogue to read."""
    run = build_toy_run(tmp_path / "runs")
    assert not run.catalogue.exists()
    text = brief.gate_brief(run, 0)

    assert "intake --input" in text
    assert "triage-seal" not in text


def test_gate_one_shows_the_cover_and_the_contradiction_tally(tmp_path):
    """Gate 1 is where a human sees the contradictions beside what was modelled.
    That reading is the only instrument for cross-pass incoherence -- a later pass
    quietly settling what an earlier one recorded unresolved -- because whether a
    claim *supports* an element is semantic and layer 2 is forbidden to guess.
    """
    from rubrica.brief import gate_brief

    run = build_toy_run(tmp_path, upto="reconcile-seal")
    text = gate_brief(run, 1)

    assert "subjects" in text.lower()
    assert "unresolved" in text.lower()


def test_gate_one_still_reads_on_a_run_with_no_partials(tmp_path):
    """A report always exits clean on a readable run. gate-brief is a report, not
    a gate, and a missing partial must not make it raise."""
    from rubrica.brief import gate_brief

    run = build_toy_run(tmp_path, upto="extract")
    assert gate_brief(run, 1)


def test_the_gate_one_sweep_counts_the_cover_and_the_parts_on_disk(tmp_path):
    """The two assertions above are satisfied by the word "subjects" appearing
    anywhere, so this is the real oracle for the sweep: every number is derived
    from the artifacts on disk, keyed by the name the *schema* gives it, so a
    rendering that read the wrong key, dropped a part or mis-summed the tally
    goes red while a reflow of the surrounding prose does not.

    `unresolved: 0` is asserted literally, and it is the load-bearing half: the
    toy world records one contradiction and resolves it, so a tally that only
    printed the resolutions it found would render this run with no mention of
    `unresolved` at all -- which is precisely the reading gate 1 exists to stop a
    human accepting without noticing.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    cover = read_json(run.subjects)["subjects"]
    claims = {cid for subject in cover for cid in subject["claims"]}
    parts = list_json(run.contradictions_dir)
    recorded = [c for part in parts for c in read_json(part)["contradictions"]]

    text = brief.gate_brief(run, 1)

    assert f"{len(cover)} subjects over {len(claims)} claims" in text
    assert f"{len(parts)} subjects swept, {len(recorded)} contradictions recorded" in text
    assert "unresolved: 0" in text, "unresolved is shown even when the sweep found none"
    for contradiction in recorded:
        assert f"{contradiction['resolution']}: " in text
    # And it comes first. Everything below it at gate 1 is derived from the world
    # model the sweep produced, so a human who reads the utilisation percentages
    # before the contradictions has already started trusting the merge.
    assert text.index("Reconcile sweep") < text.index("Claim utilisation")


def test_gate_one_does_not_raise_on_hand_edited_reconcile_partials(tmp_path):
    """A human at gate 1 hand-editing a partial before re-reading the brief is a
    supported thing to do, not an error, so every shape that edit can produce has
    to render rather than raise. `gate-brief` is a report and always exits 0 on a
    readable run; a fabricated `[internal]` finding at exit 1 is the failure this
    pins, and it is the exact failure `_dicts` and `_mapping` were added for at
    gate 0.

    One shape per guard, and no count of them here -- the enumeration is the
    list, and a number beside a list that grows is the first thing to go stale: a
    truthy non-list collection (`_mapping`/`_dicts`), a bare string where a dict
    belongs (`_dicts`), a `claims` value that is not a list (`_as_list`), a
    `claims` list holding unhashable members (the isinstance in the `covered` set
    comprehension), a non-string `resolution` that would otherwise be a dict key
    (the isinstance in the tally), and a part that is not JSON at all
    (`_quietly`). Asserted through cli.main, because the exit code is the
    promise, not the return value.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    write_json(
        run.subjects,
        {
            "schema_version": "0.1",
            "subjects": [
                # No `claims` at all, so the read is None -- the shape that raises
                # `TypeError: 'NoneType' object is not iterable` from a bare `for`.
                {"id": "sub-a", "label": "a"},
                {"id": "sub-b", "label": "b", "claims": "not-a-list"},
                # A real list holding unhashable elements. `_as_list` guards the
                # container and nothing guarded the members, so these two reached
                # a *set* comprehension: measured `TypeError: unhashable type:
                # 'dict'` and `... 'list'` at exit 1 with a fabricated
                # `[internal]` finding, on a readable run.
                {"id": "sub-c", "label": "c", "claims": [{"id": "clm-notes-001"}, ["clm-x"]]},
                "not-a-dict-at-all",
            ],
        },
    )
    parts = list_json(run.contradictions_dir)
    write_json(parts[0], {"schema_version": "0.1", "contradictions": "not-a-list"})
    write_json(parts[1], {"schema_version": "0.1", "contradictions": ["not-a-dict"]})
    write_json(
        parts[2],
        {"schema_version": "0.1", "contradictions": [{"id": "con-x", "resolution": 7}]},
    )
    parts[3].write_text("{not valid json", encoding="utf-8")

    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0
    text = brief.gate_brief(run, 1)
    # Every part still counted as swept, including the unreadable one: the file is
    # the record that the member visited the subject, and a sweep count that
    # silently shrank when one part became unreadable would understate what the
    # fan-out covered at exactly the moment a human is judging its coverage.
    assert f"{len(parts)} subjects swept, 1 contradictions recorded" in text
    assert "(no resolution): 1" in text


def test_gate_one_reports_read_coverage_per_pass(tmp_path):
    """Per pass, not per input -- the aggregate above it is what hid the variance.

    The read-coverage variance (docs/design/findings.md) was measured on
    run-20260823-112746: `claim-utilisation` read 33.6% overall while per-kind
    citation ran 110 of 135 for the pass that had read every claims file and 2 of
    38 for the pass that had read three of twenty-three. A per-artifact
    number cannot say which pass did the citing, so the brief printed the average
    of a diligent pass and a skimming one.

    Every figure asserted here is summed back out of the partials on disk, keyed
    by the name the schema gives it, so a rendering that read the wrong key, lost
    a pass or mis-summed a column goes red while a reflow of the prose does not.
    `refs.PASS_OWN_KINDS` is iterated rather than re-typed for the same reason
    `brief` imports it: a second copy of which pass owns which kind is a copy of
    a judgment, and this test would then be able to agree with a stale one.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")

    text = brief.gate_brief(run, 1)
    section = _section(text, "Read coverage, per pass")

    for attribute, own_kinds in refs.PASS_OWN_KINDS:
        path = getattr(run, attribute)
        rows = read_json(path)["inputs_seen"]
        cited = sum(row["cited"] for row in rows)
        total = sum(row["own_kind_total"] for row in rows)
        assert f"{path.name}: {cited}/{total} claims of {', '.join(own_kinds)} cited" in section

    # The toy's one drop, and the note that says it was a decision: that is the
    # line a human is at gate 1 to rule on. Read off disk rather than named here,
    # so the fixture is the oracle for which row it is.
    dropped = [row for row in read_json(run.outcomes_part)["inputs_seen"] if row["dropped"]]
    assert len(dropped) == 1, f"the toy is expected to carry exactly one drop, got {dropped}"
    row = _row(section, dropped[0]["artifact_id"])
    assert f"{dropped[0]['cited']}/{dropped[0]['own_kind_total']} cited" in row
    assert f"{dropped[0]['dropped']} dropped" in row
    assert dropped[0]["note"] in row, "a drop is only readable beside the note it required"
    # And it is the *only* row printed under any pass. The toy carries a 0/0/0 row
    # for every artifact holding none of a pass's kinds -- honest in the artifact,
    # and it would bury this line in the brief.
    assert [line for line in section.splitlines() if line.startswith("    ")] == [row]


def test_gate_one_read_coverage_names_a_pass_that_wrote_no_accounting(tmp_path):
    """A pass missing from this block is the anomaly a reader is here to notice, so
    it has to be printed rather than skipped.

    The loop used to `continue` on a partial with no readable `inputs_seen`, and
    the "nothing to report" line only fires when *every* pass is absent -- so
    three passes rendering and one omitted rendered as a complete brief with no
    signal at all. Both branches are exercised, because they are the two states a
    reader acts on differently: a partial that was never written is a run that
    stopped, and one that is there carrying nothing readable is a defect
    `rubrica validate --stage X` will name.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    surviving = read_json(run.capabilities_part)["inputs_seen"]

    # Deleted: the partial is not there at all.
    run.goals_part.unlink()
    # Present and readable, but with nothing this block can sum.
    run.entities_part.write_text("{}", encoding="utf-8")

    section = _section(brief.gate_brief(run, 1), "Read coverage, per pass")

    assert f"{run.goals_part.name}: no accounting (not written yet)" in section
    assert f"{run.entities_part.name}: no accounting (present," in section
    # The control: the two passes that *did* write an accounting still render
    # their rate, so this is naming the omissions rather than replacing the block.
    cited = sum(row["cited"] for row in surviving)
    total = sum(row["own_kind_total"] for row in surviving)
    assert f"{run.capabilities_part.name}: {cited}/{total} claims of capability cited" in section
    assert "nothing to report" not in section, (
        "the all-four-absent line must not fire while two passes rendered"
    )


def test_gate_one_read_coverage_is_quiet_before_the_partials_exist(tmp_path):
    """gate-brief is a report, not a gate: it exits 0 on a readable run, so a run
    stopped before any reconcile pass has written its partial must render a line
    saying there is nothing to report rather than raise or print a blank block."""
    run = build_toy_run(tmp_path / "runs", upto="extract")

    section = _section(brief.gate_brief(run, 1), "Read coverage, per pass")

    assert "nothing to report" in section


def test_gate_one_read_coverage_does_not_raise_on_a_hand_edited_accounting(tmp_path):
    """A human at gate 1 hand-editing a partial before re-reading the brief is
    supported, so every shape that edit produces has to render rather than raise
    -- the same ruling `test_gate_one_does_not_raise_on_hand_edited_reconcile_partials`
    pins for the sweep, and the same fabricated `[internal]` finding at exit 1 is
    the failure. One shape per guard: a whole `inputs_seen` that is not a list
    (`_dicts`), a row that is not a dict (`_dicts`), a count that is a string and
    one that is null (`_count`, because `sum` raises rather than skipping), a
    partial that is a directory where a file belongs (`_quietly`), and a row with
    no `dropped` key at all.

    Asserted through cli.main, because the exit code is the promise.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    part = read_json(run.capabilities_part)
    part["inputs_seen"] = [
        {"artifact_id": "api-json", "own_kind_total": "5", "cited": None, "dropped": 5},
        {"artifact_id": "notes-md", "own_kind_total": 1, "cited": 1},
        "not-a-dict-at-all",
    ]
    write_json(run.capabilities_part, part)
    part = read_json(run.entities_part)
    part["inputs_seen"] = "not-a-list"
    write_json(run.entities_part, part)
    run.outcomes_part.unlink()
    run.outcomes_part.mkdir()

    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0
    section = _section(brief.gate_brief(run, 1), "Read coverage, per pass")
    # The one pass whose accounting is intact still renders its own line: a guard
    # that dropped the whole block on one bad row would take the readable passes
    # down with the edited one.
    goals = read_json(run.goals_part)["inputs_seen"]
    assert f"{run.goals_part.name}: {sum(row['cited'] for row in goals)}/" in section
    # Both halves of the raw-vs-summed decision, which is otherwise only argued in a
    # comment. The api-json row states `"own_kind_total": "5"` and `"cited": null`
    # and prints them **verbatim**, because a reader who came here because a total
    # looked wrong needs what the file says; the pass total above it counts only the
    # row it can add, so it reads 1/1 from notes-md alone.
    assert "api-json: None/5 cited, 5 dropped" in _row(section, "api-json")
    assert "(no note)" in _row(section, "api-json"), "a drop with no note says so"
    assert f"{run.capabilities_part.name}: 1/1 claims of capability cited" in section


@pytest.mark.parametrize(
    "member",
    [
        # Readable JSON every one of them, and all four are what a hand-edit at
        # gate 1 produces from a list of claim ids.
        {"a": 1},
        ["clm-api-001"],
        None,
        7,
    ],
)
def test_gate_one_and_utilisation_survive_a_non_string_claim_member(tmp_path, member):
    """Measured before the fix, on a readable run whose world model carried
    `"claims": [{"a": 1}]` on a gap: `utilisation._cited_claim_ids` raised
    `TypeError: unhashable type: 'dict'` out of `set.update`, and cli.py turned
    that into exit 1 with one fabricated `[internal]` finding -- for
    `claim-utilisation` and for `gate-brief --gate 1`, which reads it. Both are
    reports, and CLAUDE.md's ruling for a report is that it always exits 0 on a
    readable run, so this is a contract violation rather than a strictness
    question.

    The mangle walks the document the way `refs._claim_refs_in` walks it rather
    than naming the citation sites: three of them were added when the
    read-coverage variance was closed, and a site list here would leave the next
    one unguarded and this test still green.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    world = read_json(run.world_model)
    # A gap, because the golden world has none and `gaps[].claims` is the newest
    # of the seven sites.
    world["gaps"] = [
        {
            "id": "gap-hand-edited",
            "subject": "billing",
            "unknown": "whether a refund can exceed the original charge",
            "why_it_matters": "the boundary case a suite would exercise",
            "blocks": ["propose"],
            "claims": ["clm-notes-001"],
        }
    ]
    _mangle_every_claims_array(world, member)
    for contradiction in world["contradictions"]:
        # Both sides: check_world_model resolves each as a claim reference and
        # `_cited_claim_ids` counts each, so leaving one intact would leave the
        # input it names cited and the last assertion below unearned.
        contradiction["claim_a"] = member
        contradiction["claim_b"] = member
    write_json(run.world_model, world)

    assert claim_utilisation(run)["artifacts"], "the report still reports every input"
    assert cli.main(["claim-utilisation", "--run", str(run.root)]) == 0
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0
    # Nothing resolves any more, and the report says so rather than guessing: a
    # non-string member is not a claim id, and counting it as one would be the
    # same fabrication the exit code would have been.
    assert all(entry["cited"] == 0 for entry in claim_utilisation(run)["artifacts"])


def _mangle_every_claims_array(node, member) -> None:
    """Replace every `claims` array anywhere in `node` with `[member]`."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "claims":
                node[key] = [member]
            else:
                _mangle_every_claims_array(value, member)
    elif isinstance(node, list):
        for item in node:
            _mangle_every_claims_array(item, member)


def _replace_container(world: dict, site: str, shape) -> None:
    """Put `shape` where `site` names one of the containers `_cited_claim_ids` walks.

    A site rather than a walk, unlike `_mangle_every_claims_array` above: the
    member axis is one shape repeated at every `claims` array, while a container
    is a *different* key at each level, and naming them is what makes a missed
    level a red test rather than a silent pass.
    """
    if "[]." in site:
        parent, child = site.split("[].")
        for element in world[parent]:
            element[child] = shape
    else:
        world[site] = shape


@pytest.mark.parametrize(
    "shape",
    [
        # Not a list at all -- a bare string is the one that does not fail loudly,
        # since iterating it yields characters that then reach `.get`.
        "nope",
        7,
        {"id": "clm-api-001"},
        # A list whose elements are not the objects the walk expects.
        ["nope"],
        [None],
    ],
)
@pytest.mark.parametrize(
    "site",
    [
        "capabilities",
        "entities",
        "actors",
        "goals",
        "gaps",
        "contradictions",
        "capabilities[].outcome_classes",
        "entities[].invariants",
    ],
)
def test_gate_one_and_utilisation_survive_a_malformed_citation_container(tmp_path, site, shape):
    """The container axis of the same defect the member axis above pins.

    Measured before the fix, on readable runs: every one of these exits **1** from
    both `claim-utilisation` and `gate-brief --gate 1` with
    `AttributeError: 'str' object has no attribute 'get'` out of
    `utilisation._cited_claim_ids`, and one fabricated `[internal]` finding on
    stdout. `capabilities = "nope"` is the pre-existing walk; `gaps = "nope"`,
    `outcome_classes = "nope"` and `invariants = "nope"` are walks added when the
    read-coverage variance was closed, so half of these are crashes through a path
    this branch created.

    Both commands are reports, and CLAUDE.md's ruling for a report is that it
    always exits clean on a readable run -- there is no findings channel through
    which a report could say "this document is malformed", which is exactly why
    guarding here is not the same question as `check_input_dispositions`, where a
    raise degrades to an `internal` finding at exit 1.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    world = read_json(run.world_model)
    # A gap first, because the golden world has none and `gaps` is one of the
    # containers under test.
    world["gaps"] = [
        {
            "id": "gap-hand-edited",
            "subject": "billing",
            "unknown": "whether a refund can exceed the original charge",
            "why_it_matters": "the boundary case a suite would exercise",
            "blocks": ["propose"],
            "claims": ["clm-notes-001"],
        }
    ]
    _replace_container(world, site, shape)
    write_json(run.world_model, world)

    assert cli.main(["claim-utilisation", "--run", str(run.root)]) == 0
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0
    report = claim_utilisation(run)["artifacts"]
    assert report, "the report still lists every input"
    # And the citations the *other* containers hold still count. Each case breaks
    # exactly one container, so this is the assertion that separates "skipped the
    # container it could not walk" from "skipped the world model entirely" -- a
    # guard returning `[]` for everything satisfies every line above it, since they
    # all read 01-claims/, and would render every input as zero-cited. That is a
    # different false statement from the crash it replaced, not a fix.
    assert any(entry["cited"] for entry in report), f"only the bad container is skipped: {report}"


def test_an_unreadable_claims_directory_is_exit_2_from_both_reports(tmp_path):
    """The shape that must **not** be guarded into an exit 0, pinned as a test
    rather than only argued in a docstring.

    The other readable-run shapes in this file assert exit **0** -- closing the
    read-coverage variance closed them, by widening the world-model containers
    `utilisation._cited_claim_ids` walks. The report contract violation still open
    is a hand-edited `01-claims/` document, which takes both reports to exit 1 on a
    readable run; its shapes are parked in `docs/design/limitations.md` and
    exercised as `summary.Malformed` markers by
    `tests/unit/test_summary.py::test_utilisation_is_a_marker_rather_than_raising_on_a_readable_run`,
    not here. An unreadable `01-claims/` is a different kind: `paths.list_json`
    raises `UsageError`, `cli.py` maps it to **exit 2** alongside OSError, and the
    exit-code contract's ruling for a filesystem problem *is* 2 -- the harness
    pointed at something broken, not a stage defect.

    Guarding it inside `utilisation.py` the way the world-model walk was guarded
    would turn this into an exit 0 reporting empty utilisation over claims nobody
    could read, which is the one reading a human at gate 1 must never be handed. So
    this test exists to go red if someone reads
    `test_utilisation_is_a_marker_rather_than_raising_on_a_readable_run` as an
    invitation to close its fourth param. Sibling of
    `test_gate_zero_reports_an_unreadable_dispositions_directory_as_a_broken_run`,
    whose docstring already claimed this behaviour for `01-claims/` without pinning
    it.
    """
    if os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    run.claims_dir.chmod(0o000)
    try:
        assert cli.main(["claim-utilisation", "--run", str(run.root)]) == 2
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 2
    finally:
        run.claims_dir.chmod(0o755)


# --------------------------------------------------------------------------
# Task 15: gate 0's three new sections -- the slice table, the
# predicted-vs-observed surface divergence (spec section 4.1), and the summary
# of every group split across more than one slice (spec section 5.2).
# --------------------------------------------------------------------------

# The module's own constants, not a second spelling of them: these three
# headers are what every assertion below scopes to, and a test that re-typed
# them would keep passing against a stale spelling by unscoping itself to the
# whole document -- which is the vacuity the scoping exists to prevent.
SLICES_HEADER = brief.SLICES_HEADER
DIVERGENCE_HEADER = brief.DIVERGENCE_HEADER
SPLIT_HEADER = brief.SPLIT_HEADER


def _staged_and_sealed_run(tmp_path) -> RunPaths:
    """A run carried through the whole triage family to its sealed record, with
    the golden world partitioned into more than one slice.

    `slice_cap=4096` is not decoration. At `slices.DEFAULT_SLICE_BYTES` the
    three-row toy catalogue is a single slice (4102 row-bytes against 65536),
    which is the right default for a real corpus but leaves both the slice
    table and the split-group summary exercising the degenerate case -- one
    row, no group spanning anything. 4096 is the smallest round cap above the
    largest single row (api-json, 2381) and partitions the three candidates
    across s01/s02 with `provenance.other_slices` populated in both
    directions, which is the state
    `test_gate_zero_names_a_group_split_across_slices` asserts it reaches
    before it asserts anything about the rendering.
    """
    return build_toy_run(tmp_path / "runs", upto="triage-seal", slice_cap=4096)


def _section(text: str, header: str) -> str:
    """The body of one named block of the brief, header line included.

    Scoped rather than `in text` for the reason CLAUDE.md gives: a bare
    substring over the whole document is satisfiable by any other section, and
    for these three sections it is satisfiable by the *header line* -- the
    brief opens with `GATE 0 -- <run root>`, and pytest numbers its own tmp
    directories, so `"99" in text` would start passing on the hundredth
    `pytest-NN` of a session no matter what the brief rendered.
    """
    # A blank header would make the `in text` below trivially true and the
    # slice that follows meaningless, so the anchor is checked before it is used.
    assert header.strip(), "a section anchor must be a real header"
    assert header in text, f"the brief has no {header!r} section"
    lines = text.split(header, 1)[1].splitlines()
    body = lines[:1]
    for line in lines[1:]:
        # A non-indented, non-empty line is the next section's header. Every
        # line a section owns is either indented or blank.
        if line and not line.startswith(" "):
            break
        body.append(line)
    return "\n".join(body)


def _row(section: str, prefix: str) -> str:
    """The one line of `section` that starts with `prefix`.

    Per-row rather than per-section, because a section-wide substring check for
    a small integer is satisfiable by the section's own furniture: measured, a
    rendering that dropped the candidate count entirely still passed
    `str(len(candidate_ids)) in table`, since the counts here are 1 and 2 and
    the slice ids are `s01` and `s02`.
    """
    rows = [line for line in section.splitlines() if line.strip().startswith(prefix)]
    assert len(rows) == 1, f"expected exactly one row starting {prefix!r}, got {rows}"
    return rows[0]


def _has_number(row: str, value) -> bool:
    """Whether `row` states `value` as a number, not as digits inside a word.

    The `2` in `s02` and the `1` in `418` are not statements of a count, and an
    assertion that accepts them is measuring the presence of an id or a byte
    figure rather than the thing it names.
    """
    return re.search(rf"(?<!\w){re.escape(str(value))}(?!\w)", row) is not None


def test_gate_zero_reports_the_slice_table(tmp_path):
    """Spec section 11: how many slices, and how many candidates and bytes each.

    Every id, count and byte figure is read back out of 00-slices.json rather
    than written here, so the assertion cannot drift from the slicer.
    """
    run = _staged_and_sealed_run(tmp_path)
    entries = read_json(run.slices)["slices"]
    assert len(entries) > 1, "fixture is a single slice; the slice table is degenerate"

    table = _section(brief.gate_brief(run, 0), SLICES_HEADER)
    for entry in entries:
        assert entry["id"] in table
        # The two figures the spec bullet names, not just the id, and each read
        # off that slice's own row: a rendering that listed ids alone would
        # satisfy an id-only check while omitting the whole reason a human reads
        # this table.
        row = _row(table, f"{entry['id']}:")
        assert _has_number(row, len(entry["candidate_ids"])), row
        assert _has_number(row, entry["bytes"]), row


def test_gate_zero_reports_the_surface_divergence(tmp_path):
    """`predicted_surface_count` reaches the human who can act on it.

    Mutated to a value the fixture cannot produce by accident, and asserted
    inside the divergence section rather than anywhere in the document.
    """
    run = _staged_and_sealed_run(tmp_path)
    doc = read_json(run.objective)
    doc["predicted_surface_count"] = 99
    write_json(run.objective, doc)

    divergence = _section(brief.gate_brief(run, 0), DIVERGENCE_HEADER)
    assert re.search(r"predicted[^\n]*(?<!\w)99(?!\w)", divergence), divergence


def test_gate_zero_counts_the_surfaces_the_parts_actually_observed(tmp_path):
    """The other half of the divergence, which a `predicted_surface_count`
    passthrough would satisfy without computing anything.

    A fourth predicted surface whose evidence names a candidate no part
    admitted must come up unconfirmed -- so observed stays at the three the
    fan-out ruled on, and the shortfall is named rather than left as a
    number the reader has to derive.
    """
    run = _staged_and_sealed_run(tmp_path)
    doc = read_json(run.objective)
    doc["objective_review"]["surfaces"].append(
        {
            "name": "admin console",
            "evidence": ["console-md"],
            "weight": {"candidates": 1, "bytes": 1},
        }
    )
    doc["predicted_surface_count"] = 4
    write_json(run.objective, doc)

    divergence = _section(brief.gate_brief(run, 0), DIVERGENCE_HEADER)
    assert "admin console" in divergence
    # Three of the four predicted surfaces have an admitted candidate in a
    # part, so the observed total is 3 against a predicted 4.
    assert re.search(r"predicted[^\n]*: 4", divergence)
    assert re.search(r"observed[^\n]*: 3", divergence)


def test_gate_zero_reports_a_surface_a_slice_observed_but_the_map_never_predicted(tmp_path):
    """The surplus direction of section 4.1's divergence.

    `observed_surfaces[]` is by definition what a member saw that the corpus
    map did not name, so a rendering that only counted predicted surfaces would
    report "3 observed" here and lose the one fact the field exists to carry.
    """
    run = _staged_and_sealed_run(tmp_path)
    slice_id = run.slice_ids_with_parts()[0]
    part = read_json(run.disposition_part(slice_id))
    part["observed_surfaces"] = [
        {
            "name": "retry semantics",
            "evidence": [part["dispositions"][0]["candidate_id"]],
            "weight": {"candidates": 1, "bytes": 1},
        }
    ]
    write_json(run.disposition_part(slice_id), part)

    divergence = _section(brief.gate_brief(run, 0), DIVERGENCE_HEADER)
    assert "retry semantics" in divergence
    assert re.search(r"observed[^\n]*: 4", divergence)


# The read-cost surface. Gate 0 ratified an admit with its price invisible: a
# candidate admitted here is read in full by every reconcile pass downstream, and
# nothing at this gate said so. On the retail run that made roughly a quarter of a
# 403 KB context band self-inflicted, and the pass that ran out of room died.
_READS_ALL_CLAIMS = "reads all of 01-claims/"


def _read_cost(text: str) -> str:
    return _section(text, "Read cost of these admits")


def test_gate_zero_states_what_the_admits_will_cost_every_reconcile_pass(tmp_path):
    """The number in front of a human at the moment they ratify an admit.

    `gate-brief --gate 0` reported the objective verdict, the surface divergence,
    grouped declines with their bytes, and the slice table -- everything about
    whether an admit is *plausible* and nothing about what it costs. The cost is
    paid downstream by eight passes that each read all of `01-claims/`, and it is
    not visible until gate 1, by construction: utilisation is computed from a world
    model that does not exist until those passes have already run.
    """
    run = _staged_and_sealed_run(tmp_path)
    section = _read_cost(brief.gate_brief(run, 0))
    assert _has_number(_row(section, "admitted candidates"), 3)
    assert _has_number(_row(section, "admitted source bytes"), 2447)


def test_the_read_cost_multiplier_is_derived_from_the_stage_list(tmp_path):
    """Not a typed number. `paths.STAGES` is the one ordering, so a reconcile pass
    added later raises this count without anybody remembering to, and the test that
    follows is what keeps the derivation honest about what those passes read."""
    run = _staged_and_sealed_run(tmp_path)
    section = _read_cost(brief.gate_brief(run, 0))
    assert _has_number(_row(section, "read in full by"), len(brief.CLAIMS_READING_PASSES))
    # Belt to that braces: the count is 8 today, and a rendering that dropped the
    # number entirely would satisfy the row check above against a section whose
    # furniture happens to contain an 8.
    assert len(brief.CLAIMS_READING_PASSES) == 8


def test_every_pass_the_read_cost_counts_actually_declares_it_reads_the_claims(tmp_path):
    """The derivation binds to the contracts, not to a naming convention.

    `CLAIMS_READING_PASSES` is filtered from `paths.STAGES` by name, which is only
    honest while every stage it selects really does read all of `01-claims/`. Each
    of the eight declares `claims_dir` in its contract's `reads`, and this asserts
    it -- so a future `reconcile-` pass that reads something narrower fails here
    rather than silently inflating a number a human budgets against.
    """
    for stage in brief.CLAIMS_READING_PASSES:
        skill = skills.load(skills.skills_dir() / f"rb-{stage}" / "SKILL.md")
        reads = skill.contract.get("reads", [])
        assert "claims_dir" in reads, (
            f"{stage} is counted as reading all of 01-claims/ but its contract's reads is {reads}"
        )


def test_the_read_cost_says_the_claims_bytes_are_not_knowable_here(tmp_path):
    """The honesty clause, and it is the point of the section rather than a caveat
    on it. `01-claims/` does not exist at gate 0 -- `extract` has not run -- and a
    claims file is not a function of its input's size. Reporting source bytes as
    though they predicted the context band would be a reasoned number presented as
    an observed one, which this project treats as corrupting the evidence.
    """
    run = _staged_and_sealed_run(tmp_path)
    section = _read_cost(brief.gate_brief(run, 0)).lower()
    assert "01-claims/" in section
    assert "not knowable" in section or "cannot be known" in section
    # The proxy is named as a proxy: a reader must be able to tell which number is
    # measured (source bytes) from which is not (what they extract to).
    assert "source bytes" in section


def test_the_read_cost_counts_admits_and_not_declines(tmp_path):
    """A declined candidate costs no pass anything, so counting it would overstate
    exactly the number this section exists to make honest. The toy world declines
    nothing, so the decline is introduced here rather than asserted absent."""
    run = _staged_and_sealed_run(tmp_path)
    before = _read_cost(brief.gate_brief(run, 0))
    assert _has_number(_row(before, "admitted candidates"), 3)

    triage = read_json(run.triage)
    for disposition in triage["dispositions"]:
        if disposition["candidate_id"] == "notes-md":
            disposition["disposition"] = "decline"
            disposition["reason_code"] = "no_evidence_value"
    write_json(run.triage, triage)

    after = _read_cost(brief.gate_brief(run, 0))
    assert _has_number(_row(after, "admitted candidates"), 2)
    # 2447 - 898, so the bytes follow the disposition rather than the catalogue.
    assert _has_number(_row(after, "admitted source bytes"), 1549)


def test_a_candidate_with_no_usable_bytes_does_not_break_the_read_cost_line(tmp_path):
    """`gate-brief` always exits clean on a readable run, so a hand-edited
    catalogue at this gate must render rather than raise -- the same rule the
    unhashable-candidate_id guards in this module already carry. The count still
    reports every admit; only the byte total narrows to what is summable.
    """
    run = _staged_and_sealed_run(tmp_path)
    catalogue = read_json(run.catalogue)
    for candidate in catalogue["candidates"]:
        if candidate["candidate_id"] == "api-json":
            candidate["bytes"] = "1231"
    write_json(run.catalogue, catalogue)

    section = _read_cost(brief.gate_brief(run, 0))
    assert _has_number(_row(section, "admitted candidates"), 3)
    assert _has_number(_row(section, "admitted source bytes"), 1216)


def test_gate_zero_names_a_group_split_across_slices(tmp_path):
    """Spec section 5.2's provenance summary: gate 0 is the only place a human
    can act on the near-duplicate residue a split group leaves behind."""
    run = _staged_and_sealed_run(tmp_path)
    text = brief.gate_brief(run, 0)
    split = [
        p for s in read_json(run.slices)["slices"] for p in s["provenance"] if p["other_slices"]
    ]
    # Reachability first, behaviour second, and no branch between them. The
    # brief's `if split:` form is the fixture-cannot-reach weakness shape
    # CLAUDE.md names: it passes silently the day the fixture stops splitting.
    assert split, "fixture no longer splits a group across slices; this test is checking nothing"

    summary = _section(text, SPLIT_HEADER)
    assert split[0]["group"] in summary
    # And how many slices hold it, which is the fact the bullet asks for --
    # read off that group's own row, and as a number rather than as digits the
    # row's own slice-id list would supply anyway (`s02` carries a `2`).
    holders = set(split[0]["other_slices"])
    for entry in read_json(run.slices)["slices"]:
        for provenance in entry["provenance"]:
            if provenance["group"] == split[0]["group"] and provenance["other_slices"]:
                holders.add(entry["id"])
    row = _row(summary, f"{split[0]['group']}:")
    assert _has_number(row, len(holders)), row


def test_gate_zero_still_works_before_the_family_has_run(tmp_path):
    """A surveyed run has a catalogue and nothing else. The three new sections
    read three artifacts that do not exist yet, and none of them may crash the
    report that tells a human triage has not landed."""
    run = survey.survey(
        corpus_roots=[CORPUS],
        runs_dir=tmp_path / "runs",
        target_name="ticketq",
        target_interface="mcp",
        objective="breadth",
        max_rounds=2,
        max_scenarios=128,
    )
    text = brief.gate_brief(run, 0)
    assert text
    assert "triage-seal" in text
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "0"]) == 0


def test_gate_zero_states_which_staged_artifacts_it_could_not_read(tmp_path):
    """A sealed record whose staged parts have been cleared away -- the shape a
    run archived down to its record has. The record still renders in full, and
    each new section says what is missing rather than pretending it read a
    prediction, a slice plan or a fan-out that is not there."""
    run = _staged_and_sealed_run(tmp_path)
    run.slices.unlink()
    run.objective.unlink()
    for slice_id in run.slice_ids_with_parts():
        run.disposition_part(slice_id).unlink()

    text = brief.gate_brief(run, 0)
    # The record's own content is untouched, so the sections that were always
    # here still render.
    assert "Objective verdict" in text
    for header in (SLICES_HEADER, DIVERGENCE_HEADER, SPLIT_HEADER):
        assert header in text, f"{header!r} must state its absence, not vanish"
    assert "00-slices.json" in _section(text, SLICES_HEADER)
    assert "00-objective.json" in _section(text, DIVERGENCE_HEADER)
    # And the split-group section must not answer a question it cannot answer.
    # "(none -- every group the slicer found fits inside one slice)" reads as a
    # finding about the corpus; with no slice plan on disk it would be an
    # announcement of absence made because the input was not there, which is the
    # defect class `paths.list_dir`'s docstring exists to record.
    split = _section(text, SPLIT_HEADER)
    assert "fits inside one slice" not in split, split
    assert "00-slices.json" in split
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "0"]) == 0


@pytest.mark.parametrize(
    ("break_it", "label"),
    [
        (lambda path: path.write_text("{not json", encoding="utf-8"), "malformed"),
        (lambda path: path.chmod(0o000), "unreadable"),
    ],
)
def test_gate_zero_does_not_claim_no_group_was_split_when_it_cannot_tell(tmp_path, break_it, label):
    """The other two ways the slice plan goes unread, alongside the absent case
    above. A run whose 00-slices.json is malformed or unreadable is the run most
    likely to have a split nobody noticed, so this is the worst possible place
    to render "(none)"."""
    run = _staged_and_sealed_run(tmp_path)
    # Reachability: the fixture really does have a split to lose, so a passing
    # assertion below is about the rendering rather than about a plan that never
    # split anything.
    assert "fits inside one slice" not in _section(brief.gate_brief(run, 0), SPLIT_HEADER)
    break_it(run.slices)
    try:
        split = _section(brief.gate_brief(run, 0), SPLIT_HEADER)
        assert "fits inside one slice" not in split, split
        assert "00-slices.json" in split
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "0"]) == 0
    finally:
        run.slices.chmod(0o644)


@pytest.mark.parametrize("artifact", ["slices", "objective", "part"])
def test_gate_zero_does_not_raise_on_a_malformed_staged_artifact(tmp_path, artifact):
    """Each of the three new reads gets its own case.

    One malformed document per parametrize rather than all three at once: with
    all three broken, a section that crashed would be masked by whichever
    raised first, and the case would prove only that *something* was tolerated.
    """
    run = _staged_and_sealed_run(tmp_path)
    target = {
        "slices": run.slices,
        "objective": run.objective,
        "part": run.disposition_part(run.slice_ids_with_parts()[0]),
    }[artifact]
    target.write_text("{not json at all", encoding="utf-8")

    text = brief.gate_brief(run, 0)
    assert "Objective verdict" in text
    for header in (SLICES_HEADER, DIVERGENCE_HEADER, SPLIT_HEADER):
        assert header in text
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "0"]) == 0


@pytest.mark.parametrize("artifact", ["slices", "objective", "part"])
@pytest.mark.parametrize("mode", [0o000, 0o444])
def test_gate_zero_does_not_raise_on_an_unreadable_staged_artifact(tmp_path, artifact, mode):
    """`chmod 000` is the read this report must survive; `chmod 0444` is the
    control that proves the 000 case is measuring permission rather than the
    existence of the file, since a read-only artifact reads perfectly well and
    must render its content in full."""
    run = _staged_and_sealed_run(tmp_path)
    target = {
        "slices": run.slices,
        "objective": run.objective,
        "part": run.disposition_part(run.slice_ids_with_parts()[0]),
    }[artifact]
    target.chmod(mode)
    try:
        text = brief.gate_brief(run, 0)
        assert "Objective verdict" in text
        for header in (SLICES_HEADER, DIVERGENCE_HEADER, SPLIT_HEADER):
            assert header in text
        if mode == 0o444:
            # Readable, so the content must actually be there -- otherwise the
            # 000 case above would pass on a rendering that never reads at all.
            assert read_json(run.slices)["slices"][0]["id"] in _section(text, SLICES_HEADER)
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "0"]) == 0
    finally:
        target.chmod(0o644)


def test_gate_zero_reports_an_unreadable_dispositions_directory_as_a_broken_run(tmp_path):
    """An unreadable *directory* is not the same failure as an unreadable file,
    and this module's docstring already draws that line: a run directory that
    cannot be read at all is the harness pointed at something broken, which is
    exit 2. `paths.list_dir` exists to make that raise instead of silently
    yielding nothing, and `claim_utilisation` over `01-claims/` and gate 3 over
    `05-verdicts/` both already behave this way. Pinned here so the behaviour
    is a measured decision rather than an accident of which helper was reached.
    """
    if os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = _staged_and_sealed_run(tmp_path)
    run.dispositions_dir.chmod(0o000)
    try:
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "0"]) == 2
    finally:
        run.dispositions_dir.chmod(0o755)


# --- Gate 1: the capabilities the denominator excludes ------------------------
#
# Closing the undrivable denominator narrowed `denominator.capability_cells` to
# the cells a scenario can actually be driven through, and this listing is the
# last report of an excluded capability a human can still act on -- not the only
# one. `seal_score` writes an `unreachable` hole per undrivable cell
# (rounds.py:1343-1361, seal_score's `undrivable`/`injected` block) and `emit`
# names one capability per instance
# (emit_harbor.py:101-108, `to_contract`'s `unbound` closure),
# but the first is read at gate 2 and the second at stage 06, by which point the
# loop has already spent its rounds against the narrowed denominator. The spec's
# paired `check-refs` finding was removed in 11a6c25 because `check-refs` runs
# before gate 1, its exit 1 means "a repairable
# stage defect, spend the one repair attempt", and an unbound capability is not
# repairable by re-dispatch -- so the finding would have halted a correct run before
# the gate it was meant to be read at: derived from rb-orchestrate's A3 and A4,
# never observed, since no orchestrated run was dispatched against an unbound world
# model to watch the halt. `gate-brief` is a report, not a gate, which is why every
# test below also pins exit 0.


def _unbound_capabilities() -> list[dict]:
    """Two capabilities with no `binding` at all, for the listing to report.

    No `binding` key rather than an empty one, because that is what
    `rb-reconcile-capabilities` section 5 tells the pass to write rather than
    guess a tool name -- so this is the shape the listing exists to report, not a
    mangling of a well-formed one.

    Two rather than one, and deliberately unlike each other: one cell against
    two, one citing input against two. A single-capability fixture cannot tell a
    rendering that reads each capability's own cells and evidence from one that
    prints a constant, and singular/plural is exactly the detail a rendering gets
    wrong on the row nobody built a fixture for.
    """
    return [
        {
            "id": "cap-keycloak",
            "operation": "Integrate with Keycloak",
            "params": [],
            "outcome_classes": [
                {
                    "id": "oc-keycloak-ok",
                    "kind": "success",
                    "description": "the caller is authenticated against Keycloak",
                    "claims": ["clm-pyproject-001"],
                }
            ],
            "claims": ["clm-pyproject-001"],
            "confidence": "low",
        },
        {
            "id": "cap-a2a-cancel",
            "operation": "agent.task.cancel",
            "params": [{"name": "task_id", "type": "string", "required": True}],
            "outcome_classes": [
                {
                    "id": "oc-cancelled",
                    "kind": "success",
                    "description": "the task reaches a terminal cancelled state",
                    "claims": ["clm-api-005"],
                },
                {
                    "id": "oc-cancel-unsupported",
                    "kind": "error",
                    "description": "the handler raises, and the caller sees a JSON-RPC error",
                    "claims": ["clm-notes-004"],
                },
            ],
            "claims": ["clm-api-001", "clm-notes-001"],
            "confidence": "low",
        },
    ]


def _with_pyproject_claims(run: RunPaths) -> None:
    """One extra input asserting the claim `cap-keycloak` rests on.

    A new input rather than one of the toy's three, because the citing input is the
    one clue about *why* a binding is absent that this listing does not take on
    trust: the `operation` beside it is prose a reconcile pass wrote, while the
    input is resolved from `01-claims/` at read time. On run-20260827-070444, 10 of
    the 19 excluded capabilities cite `pyproject-toml` and 4 of those cite nothing
    else -- and all 4 are dependency declarations read as target behaviour rather
    than surfaces the target has, `cap-keycloak` among them, which is why it is this
    fixture's row. A fixture whose unbound capability cited the same input as the
    bound ones could not tell a rendering that resolves each claim to its input from
    one that prints a constant.
    """
    write_json(
        run.claims("pyproject-toml"),
        {
            "schema_version": "0.1",
            "artifact_id": "pyproject-toml",
            "claims": [
                {
                    "id": "clm-pyproject-001",
                    "kind": "capability",
                    "statement": "the project depends on python-keycloak",
                    "evidence": [{"artifact_id": "pyproject-toml", "locator": "dependencies[3]"}],
                    "confidence": "low",
                    "derivation": "inferred",
                }
            ],
        },
    )
    # The fixture is a document this pipeline could produce, or it teaches the
    # listing to read a shape that never arrives.
    assert validate_artifact(run.claims("pyproject-toml"), "claims") == []


def _unbound_run(tmp_path) -> RunPaths:
    """The toy world plus two capabilities that declare no `binding.tool`."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    _with_pyproject_claims(run)
    world = read_json(run.world_model)
    world["capabilities"].extend(_unbound_capabilities())
    # Honest rather than stale: `reconcile-seal` writes `len(drivable_cells)`, so
    # leaving the toy's own figure here would make the fixture carry the
    # pre-narrowing arithmetic this whole branch exists to remove.
    world["denominator"]["capability_cells"] = len(refs.drivable_cells(world))
    write_json(run.world_model, world)
    assert validate_artifact(run.world_model, "world-model") == []
    return run


def _wholly_unbound_run(tmp_path) -> RunPaths:
    """A schema-valid world model in which *nothing* is drivable.

    Not a hypothetical, and measured on this fixture rather than reasoned. It keeps
    the toy's two goals, and goal holes are closable with no binding anywhere: run
    `propose-batches --round 1` against it and it writes `02-batches/round-1.json`
    and the loop continues, proposing against goals with no capability surface
    underneath. Drop the goals (`goals: []`, `denominator.goals: 0`, still
    schema-valid) and the same run prints "no closable holes: there is no propose
    round to dispatch" and exits 0 -- the loop's normal terminal state, reached from
    an entirely undrivable world model.

    Gate 1 precedes propose, which is what makes the listing worth reading here
    rather than later: in the halting case nothing downstream is ever written, so no
    coverage document carries the `unreachable` holes and `emit` never runs. That is
    a claim about that case, not about every run -- with goals present, gate 2's
    coverage document does report the same cells.
    """
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    _with_pyproject_claims(run)
    world = read_json(run.world_model)
    for capability in world["capabilities"]:
        capability.pop("binding", None)
    world["capabilities"].extend(_unbound_capabilities())
    world["denominator"]["capability_cells"] = len(refs.drivable_cells(world))
    write_json(run.world_model, world)
    assert validate_artifact(run.world_model, "world-model") == []
    assert world["denominator"]["capability_cells"] == 0, "the fixture must be wholly undrivable"
    return run


def test_gate_one_lists_the_capabilities_excluded_from_the_denominator(tmp_path):
    """Code cannot classify WHY a binding is absent -- that is semantic, and layer
    2 never mechanises semantics. So the brief lists what it can read and lets a
    human group them: counted off this rendering on run-20260827-070444, 10 of the
    19 excluded capabilities cite pyproject-toml and 4 of those cite nothing else,
    which is legible from the listing and is the actual cause of the magnitude.
    """
    run = _unbound_run(tmp_path)
    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    one_cell = _row(section, "cap-keycloak")
    assert _has_number(one_cell, 1)
    assert "1 cell" in one_cell and "cells" not in one_cell, "singular for one cell"
    assert "pyproject-toml" in one_cell
    # The discriminating half: a rendering that printed every input, or a
    # constant, would satisfy the line above. cap-keycloak rests on one claim from
    # one input, and the toy's three inputs must not appear beside it.
    assert "api-json" not in one_cell and "notes-md" not in one_cell
    assert "Integrate with Keycloak" in section

    two_cells = _row(section, "cap-a2a-cancel")
    assert "2 cells" in two_cells
    assert "api-json" in two_cells and "notes-md" in two_cells
    assert "pyproject-toml" not in two_cells
    assert "agent.task.cancel" in section


def test_gate_one_states_both_numbers_when_capabilities_are_excluded(tmp_path):
    """Both numbers, always -- the argument the reconcile sweep's line already
    makes. The counts are read back out of the fixture rather than asserted as
    literals alone, so a rendering that printed the wrong one of the two fails
    here: 4 capabilities, 2 of them bound, 4 of the 7 cells drivable."""
    run = _unbound_run(tmp_path)
    world = read_json(run.world_model)
    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    capability_line = _row(section, "2 of 4 capabilities")
    assert _has_number(capability_line, len(world["capabilities"]) - 2), "drivable capabilities"
    assert _has_number(capability_line, len(world["capabilities"])), "declared capabilities"

    cell_line = _row(section, "4 of 7 capability")
    assert _has_number(cell_line, len(refs.drivable_cells(world))), "drivable cells"
    assert _has_number(cell_line, 7), "declared cells"


def test_gate_one_says_so_when_every_capability_is_drivable(tmp_path):
    """A brief that printed the section only when non-empty would render "every
    capability is drivable" as silence, and that is a strong claim a reader should
    see stated. `_full_run` is the toy world: 2 capabilities, both bound."""
    run = _full_run(tmp_path)
    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    assert "all 2 capabilities are drivable" in section
    # No listing and no remedy when there is nothing to act on -- the section is a
    # statement here, not an empty table with advice under it.
    assert "binding.fixed_args" not in section


def test_gate_one_makes_a_wholly_undrivable_world_model_impossible_to_miss(tmp_path):
    """With no binding anywhere and nothing else left to close, `propose-batches`
    prints the same "no closable holes" a genuinely converged round prints. A reader
    at gate 1 is the last one who can tell those apart, so the rendering must not
    let the distinction sit inside a table of counts.

    The condition is stated rather than the halt asserted, and `_wholly_unbound_run`
    records why: this fixture's own goals keep the loop going, so a rendering that
    promised the halt would be wrong on the fixture it is measured against."""
    run = _wholly_unbound_run(tmp_path)
    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    # Located by the fence rather than by each line's opening words: a prefix pin on
    # prose is the mirror failure CLAUDE.md names, where a meaning-preserving
    # reword goes red for no reason. The fence is the rendering decision under
    # test, so it is what the assertion holds.
    banner = [line for line in section.splitlines() if line.strip().startswith("***")]
    # `>= 2` rather than `== 3`: how many lines the warning takes is the same
    # editorial choice the comment below already concedes, and a four-line split
    # (better at 80 columns) or a two-line merge under 100 would go red for no
    # requirement's sake. The alarm has to lead and the rest has to follow it, which
    # is what two lines is the floor for; the per-line fence and width assertions
    # below carry the rest of the requirement.
    assert len(banner) >= 2, f"expected the alarm and at least one line under it, got {banner}"

    loud, *follow = banner
    # The one phrase that IS pinned, deliberately: the requirement is words a reader
    # cannot mistake for a normal result, and shouted absolutes are the whole
    # instrument. Both numbers are on this line too.
    assert "NOTHING IS DRIVABLE" in loud
    assert _has_number(loud, 0) and _has_number(loud, 4)

    # The mistaking this exists to prevent, named in the rendering itself. Asserted
    # over the follow-on lines together, so how the sentence is split between them
    # stays an editorial choice. Both phrases are pinned verbatim on purpose, and
    # neither is incidental wording: "no closable holes" is the literal string
    # propose-batches prints (cli.py:606), which is the message the reader will
    # actually be handed, and "NOT a converged run" is the reading it must not be
    # given. Rewording either would change what this line does.
    rest = " ".join(follow)
    assert "no closable holes" in rest
    assert "NOT a converged run" in rest

    # A banner that wraps is not a banner. Measured at 215 characters on the first
    # draft: at 80 and at 120 columns the closing fence landed mid-paragraph and
    # everything after the first visual line read as prose, which is exactly the
    # loudness this branch exists for. Each fenced line has to fit a normal terminal
    # on its own, so both ends of the fence stay visible.
    for line in banner:
        assert line.rstrip().endswith("***"), line
        assert len(line) <= 100, f"{len(line)} characters wraps in a normal terminal: {line}"

    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_gate_one_names_the_remedy_without_promising_a_re_dispatch(tmp_path):
    """The removed check-refs finding was criticised for stating the exclusion
    with no action, and emit_harbor.py's late report is the one that names it. A reader
    at gate 1 is the only person who can still act, and the one action that does
    NOT work has to be named too: rb-reconcile-capabilities section 5 tells the
    pass to leave `binding` off rather than guess a tool name, so spending a
    repair attempt on it changes nothing."""
    section = _section(brief.gate_brief(_unbound_run(tmp_path), 1), brief.EXCLUDED_HEADER)

    remedy = _row(section, "Acting on this")
    assert "binding.tool" in remedy and "binding.fixed_args" in remedy
    assert "01-world-model.json" in remedy

    # Co-occurrence on the one line that owns the rule, not presence anywhere in
    # the section: a section that promised a repair would still carry both
    # "re-dispatch" and "not" somewhere in it.
    no_repair = _row(section, "Re-dispatching")
    assert "will not" in no_repair


def test_gate_one_does_not_assert_a_cause_for_a_missing_binding(tmp_path):
    """Absence of `binding.tool` has three causes on the one run this was measured
    against -- a dependency declaration that is not target behaviour, a real
    surface on another interface, and real agent-level behaviour `binding`'s tool
    shape cannot express -- and telling them apart is semantic. A rendering that
    named one of them would be asserting a classification code cannot make."""
    section = _section(brief.gate_brief(_unbound_run(tmp_path), 1), brief.EXCLUDED_HEADER)

    for asserted_cause in ("dependency", "another interface", "agent-level", "not real"):
        assert asserted_cause not in section.lower()


def test_gate_one_excluded_listing_survives_a_malformed_claims_file(tmp_path):
    """`gate_brief` never raises on a readable run's content -- this module's
    docstring, and the ruling `_quietly` already carries. The capability is still
    reported when the file that would name its input cannot be read; only the
    input is unknown."""
    run = _unbound_run(tmp_path)
    run.claims("pyproject-toml").write_text("{not json", encoding="utf-8")

    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    one_cell = _row(section, "cap-keycloak")
    assert "pyproject-toml" not in one_cell, "the file that would have named it is unreadable"
    assert "?" in one_cell
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_gate_one_excluded_listing_costs_one_malformed_claims_file_only_its_own(tmp_path):
    """Per file rather than per directory: one unreadable member must cost its own
    claims and not the whole listing. A single guard around the walk would turn
    every capability's input list into `?` instead."""
    run = _unbound_run(tmp_path)
    run.claims("api-json").write_text("{not json", encoding="utf-8")

    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    assert "pyproject-toml" in _row(section, "cap-keycloak")
    assert "notes-md" in _row(section, "cap-a2a-cancel")
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


@pytest.mark.parametrize(
    ("capabilities", "stated"),
    [
        # Every shape a hand-edit at this gate produces that reaches refs._cells'
        # and refs.drivable_cells' unguarded indexing. Measured before the guard:
        # a truthy non-list raises `AttributeError: 'str' object has no attribute
        # 'get'` out of both, a capability with no `id` raises `KeyError: 'id'`
        # out of _cells, and a non-list `outcome_classes` raises `TypeError:
        # string indices must be integers` out of _cells.
        #
        # `stated` is what the section must say for that shape, and it is the half
        # that makes this more than a not-raises test: the three outcomes are
        # "nothing readable to report", "present but uncountable", and "countable
        # even though malformed", and a rendering that dropped the uncountable line
        # entirely would pass a bare not-raises assertion on all six.
        ("nope", "declares no readable capability"),
        (
            [{"operation": "no id at all", "outcome_classes": [{"id": "oc-x"}]}],
            "could not be counted",
        ),
        (
            [{"id": "cap-x", "operation": "bad classes", "outcome_classes": "x"}],
            "could not be counted",
        ),
        (
            [{"id": "cap-x", "operation": "null binding", "binding": None, "outcome_classes": []}],
            "0 of 0 capability x outcome-class cells count",
        ),
        (["not a capability object at all"], "declares no readable capability"),
        (
            [{"id": ["not", "a", "string"], "operation": "unhashable id", "outcome_classes": []}],
            "0 of 0 capability x outcome-class cells count",
        ),
    ],
)
def test_gate_one_excluded_listing_does_not_raise_on_a_malformed_world_model(
    tmp_path, capabilities, stated
):
    """A report that reports "this document is malformed" by crashing is the least
    useful reading of a document -- `_dicts`' ruling, and the exit-code contract's
    for a report. `rubrica validate --stage reconcile-seal` is what names the
    defect; this must state what it could not count and exit 0."""
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    world = read_json(run.world_model)
    world["capabilities"] = capabilities
    write_json(run.world_model, world)

    text = brief.gate_brief(run, 1)  # must not raise

    assert stated in _section(text, brief.EXCLUDED_HEADER)
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_gate_one_excluded_listing_is_quiet_before_the_world_model_exists(tmp_path):
    """Gate 1 is read on runs that stopped short of the seal, and the section must
    say it has nothing to report rather than claim every capability is drivable --
    which is what the "all N" branch renders if it is reached with N of 0."""
    run = build_toy_run(tmp_path / "runs", upto="extract")

    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

    assert "nothing to report" in section
    assert "drivable" not in section
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_gate_one_excluded_listing_separates_an_empty_world_model_from_an_absent_one(tmp_path):
    """`capabilities: []` is schema-valid -- world-model-0.1.json sets no minItems
    on it -- and a reader acts differently on "no world model yet" than on "a
    sealed world model that declares nothing". Neither may render as "all 0
    capabilities are drivable", which is the branch an empty list otherwise falls
    into and is a claim about a surface that does not exist."""
    absent = build_toy_run(tmp_path / "runs-absent", upto="extract")
    empty = build_toy_run(tmp_path / "runs-empty", upto="reconcile-seal")
    world = read_json(empty.world_model)
    world["capabilities"] = []
    world["denominator"]["capability_cells"] = 0
    write_json(empty.world_model, world)
    assert validate_artifact(empty.world_model, "world-model") == []

    absent_section = _section(brief.gate_brief(absent, 1), brief.EXCLUDED_HEADER)
    empty_section = _section(brief.gate_brief(empty, 1), brief.EXCLUDED_HEADER)

    assert "nothing to report" in absent_section
    assert "nothing to report" in empty_section
    assert "drivable" not in absent_section and "drivable" not in empty_section
    assert absent_section != empty_section, "a sealed world model is a different state"
    assert cli.main(["gate-brief", "--run", str(empty.root), "--gate", "1"]) == 0


def test_gate_one_excluded_listing_survives_an_unreadable_claims_file(tmp_path):
    """Unreadable is not the same failure as malformed, and only this one reaches
    `read_json` as an OSError rather than a JSON error. The module's docstring
    draws the line at the *directory*: an unreadable `01-claims/` is the harness
    pointed at something broken and still exits 2
    (`test_an_unreadable_claims_directory_is_exit_2_from_both_reports`), while one
    unreadable member is content this report states rather than raises on."""
    if os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = _unbound_run(tmp_path)
    target = run.claims("pyproject-toml")
    target.chmod(0o000)
    try:
        section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)

        one_cell = _row(section, "cap-keycloak")
        assert "pyproject-toml" not in one_cell
        assert "?" in one_cell
        # The other members are still read, so the listing degrades by one row's
        # input list rather than wholesale.
        assert "notes-md" in _row(section, "cap-a2a-cancel")
        assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0
    finally:
        target.chmod(0o644)


def test_gate_one_banner_names_each_class_when_an_off_pack_or_system_capability_is_out(
    tmp_path,
):
    """The tool-run banner says "0 of N capabilities declare binding.tool", or that
    they are bound but not to a tool in services. Neither sentence is true of an
    artifact binding to an input type or of a system binding, and each needs its
    own action. So with either one present the banner names every class that is
    out, with its count, by the class's own label."""
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    world = read_json(run.world_model)
    plan = world["capabilities"][0]
    plan["binding"] = {"kind": "artifact", "artifact_types": ["brief"]}
    world["capabilities"] += [
        dict(plan, id="cap-system", binding={"kind": "system", "name": "POST /api/plans"}),
        {key: value for key, value in plan.items() if key != "binding"} | {"id": "cap-none"},
    ]
    world["denominator"]["capability_cells"] = 0
    write_json(run.world_model, world)

    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER)
    banner = [line for line in section.splitlines() if line.strip().startswith("***")]
    assert banner[:4] == [
        "  *** NOTHING IS DRIVABLE: 0 of 3 capabilities are drivable, by class: ***",
        f"  ***   {brief.OFF_PACK}: 1 ***",
        f"  ***   {brief.SYSTEM}: 1 ***",
        f"  ***   {brief.UNBOUND}: 1 ***",
    ]
    for line in banner:
        assert len(line) <= 100, line
    assert "declare binding.tool" not in section
    assert "declare no binding.tool" not in section
    # The action for each new class, beside the general one.
    assert "bind it only to output types of the run's target pack" in section
    assert "A system binding is never drivable" in section
    assert "point binding.tool at the exact name" not in section
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


_ADD_A_TOOL = (
    "  Acting on this means editing 01-world-model.json: add binding.tool and "
    "binding.fixed_args to the capability, or accept the reduced surface and record "
    "that as a decision (rubrica decide)."
)


def test_gate_one_asks_for_binding_tool_only_when_a_tool_class_is_out(tmp_path):
    """Adding binding.tool cannot help an off-pack or a system capability: each
    has a binding of its own kind, and its own action line. So with only those
    out, the general line names the world model and the decision, and no tool
    field. With an unbound capability beside them, the tool line is back,
    word for word as a tool-only run prints it."""
    run = build_toy_artifact_run(tmp_path, upto="reconcile-seal")
    world = read_json(run.world_model)
    plan = world["capabilities"][0]
    plan["binding"] = {"kind": "artifact", "artifact_types": ["brief"]}
    world["capabilities"].append(
        dict(plan, id="cap-system", binding={"kind": "system", "name": "POST /api/plans"})
    )
    world["denominator"]["capability_cells"] = 0
    write_json(run.world_model, world)

    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER).splitlines()
    assert _ADD_A_TOOL not in section
    assert not [line for line in section if "add binding.tool" in line]
    assert (
        "  Acting on this means editing 01-world-model.json, or accepting the reduced "
        "surface and recording that as a decision (rubrica decide)."
    ) in section
    assert [line for line in section if "bind it only to output types" in line]
    assert [line for line in section if "A system binding is never drivable" in line]

    world["capabilities"].append(
        {key: value for key, value in plan.items() if key != "binding"} | {"id": "cap-none"}
    )
    write_json(run.world_model, world)
    section = _section(brief.gate_brief(run, 1), brief.EXCLUDED_HEADER).splitlines()
    assert _ADD_A_TOOL in section


def test_gate_1_points_at_the_target_brief(tmp_path):
    """The report is useless if the human holding gate 1 does not know it exists,
    and gate 1's brief is the one thing that human certainly reads."""
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    text = brief.gate_brief(run, 1)
    assert "rubrica target-brief" in text
    # Scoped to what follows the command, not `in text`: the brief's own header
    # line is `GATE 1 -- <run root>`, and every utilisation row above carries a
    # path, so a bare `"--run" in text` is satisfiable by a pointer that names no
    # run at all -- which is a line a human cannot copy.
    pointer = text.split("rubrica target-brief")[1]
    assert "--run" in pointer
    assert str(run.root) in pointer


@pytest.mark.parametrize("gate", [0, 2, 3])
def test_only_gate_1_points_at_the_target_brief(tmp_path, gate):
    """Gate 1 is where the world model is ratified, so it is the only gate at which
    sending the description out for correction is the next action."""
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    assert "target-brief" not in brief.gate_brief(run, gate)


def test_gate_1_shows_each_service_its_signals_and_its_document(tmp_path):
    """Spec section "Gate 1's surface": per service, its tools, its signals each with
    a locator, and the path to its synthesised document.

    Every assertion is scoped to the section rather than to the whole brief, and the
    scoping is not decoration here: `api-json` is a locator in the toy's one signal
    *and* the first row of the claim-utilisation block twelve lines above, and
    `01-services.json` is a read-coverage row -- so an unscoped `in text` for either
    passes against a brief that renders no services section at all. Measured: both
    hold on the pre-change rendering.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    text = brief.gate_brief(run, 1)
    section = _section(text, brief.SERVICES_HEADER)
    assert "svc-tickets" in section
    row = _row(section, "svc-tickets")
    # The statement, not just the id: an id alone is not a description anyone
    # outside this run can rule on.
    assert "The support ticket backend" in row
    # The tool name, bounded on both sides and scoped to the row that is supposed to
    # carry it. `"query_ticket" in "query_tickets"` is true, and that shape shipped
    # once in this plan's own test text -- but the section-wide version of this
    # assertion was measurably worse than that: the toy's *statement* is "the support
    # ticket backend that query_tickets addresses", so a rendering that truncated
    # every tool name by one character still satisfied a section-scoped word-bounded
    # regex, off the statement fifteen lines above the tools row.
    assert re.search(r"(?<!\w)query_tickets(?!\w)", _row(section, "tools:")), section
    # The signal *and* its locator: a signal with no locator is an assertion with no
    # evidence, which is the shape this whole section exists to avoid. Asserted on
    # one line rather than as two section-wide substrings, because a section-wide
    # co-occurrence is satisfied by a kind on one line and an unrelated locator
    # fifteen lines below it.
    signal = _row(section, "signal:")
    assert "no_outward_evidence_found" in signal
    assert "api-json" in signal
    assert "01-interfaces/svc-tickets.json" in _row(section, "interface:")


def test_gate_1_renders_an_absence_signals_locator_as_what_was_read(tmp_path):
    """`no_outward_evidence_found`'s locator names what was *read*, not where
    something was seen -- world-model-0.1.json's `signal` says so, and the two
    readings lead a human to opposite conclusions about the same string.

    Rendered rather than explained: the label is on the line carrying the locator,
    so a reader who skips every sentence in the section still cannot read the
    locator as a sighting.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    signal = _row(_section(brief.gate_brief(run, 1), brief.SERVICES_HEADER), "signal:")
    assert "read:" in signal, signal


def test_gate_1_says_that_nothing_consumes_the_selection(tmp_path):
    """The boundary of this step, stated to the person at the gate. A human who
    records a selection and expects the run to narrow has been misled by a report
    that showed them services and stayed silent about what happens next.
    """
    text = brief.gate_brief(build_toy_run(tmp_path, upto="reconcile-seal"), 1)
    section = _section(text, brief.SERVICES_HEADER)
    # Scoped, for the reason above: gate 1 already names `rubrica decide` in the
    # excluded-capabilities remedy, so an unscoped search for the boundary sentence
    # could be answered by a paragraph about capability bindings.
    assert "no stage reads" in section or "nothing in this run reads" in section


def test_gate_1_does_not_present_a_short_signal_list_as_reassurance(tmp_path):
    """Three of the five signal kinds need a source file to see, and this repo has a
    source parser for Python only -- so a service showing one absence signal may
    mean nobody could look. The caveat has to be readable *before* the signal lines
    it qualifies, not in a trailing block a reader who found their service skips.
    """
    text = brief.gate_brief(build_toy_run(tmp_path, upto="reconcile-seal"), 1)
    section = _section(text, brief.SERVICES_HEADER)
    assert "absence of evidence" in section
    # Position, not just presence, and compared line by line rather than by string
    # offset: the caveat's own prose names the signal kinds, so a `section.index`
    # comparison would be measuring where two sentences sit inside one paragraph.
    # A rendering that moved the caveat below the signals would satisfy a bare
    # substring check while being the exact failure this asserts against.
    rows = section.splitlines()
    caveat = next(i for i, row in enumerate(rows) if "absence of evidence" in row)
    first_signal = next(i for i, row in enumerate(rows) if row.strip().startswith("signal:"))
    assert caveat < first_signal, "the caveat must precede the signals it qualifies"


def test_gate_1_on_a_run_with_no_services_part_says_so_and_exits_clean(tmp_path):
    """gate-brief is a report, not a gate: it always exits clean on a readable run.
    A missing services part is the ordinary shape of a target that declares no
    tools, and must render as a stated absence rather than an empty heading.
    """
    run = build_toy_run(tmp_path, upto="reconcile-gaps")
    assert not run.services_part.exists(), "the fixture state this test is chosen for"
    text = brief.gate_brief(run, 1)
    section = _section(text, brief.SERVICES_HEADER)
    assert "(none" in section
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


@pytest.mark.parametrize(
    "broken",
    [
        '{"services": ["nope"]}',
        '{"services": [{"tools": "nope"}]}',
        # The member above short-circuits at the `id` guard, so on its own it never
        # reaches the `tools` guard it was written for. This one has a usable id and
        # a malformed `tools`, `signals` and `grouping_evidence`, so every
        # per-member guard in the helper is actually exercised.
        '{"services": [{"id": "svc-x", "statement": "s", "tools": "nope",'
        ' "signals": "nope", "grouping_evidence": "nope"}]}',
        # A tool that is not a dict, and a signal that is not a dict, inside
        # containers that are the right shape.
        '{"services": [{"id": "svc-x", "tools": ["nope"], "signals": ["nope"]}]}',
        '{"services": "nope"}',
        '{"services": null}',
        "[]",
        "null",
    ],
)
def test_gate_1_survives_a_services_part_whose_members_are_the_wrong_shape(tmp_path, broken):
    """Every one of these is readable JSON, and every one is what a hand-edit at this
    gate produces. Three measured instances in this module turned exactly that shape
    into a TypeError escaping as a fabricated `[internal]` finding at exit 1, against
    a run that was fine -- so the guard is asserted per member, not per container.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.services_part.write_text(broken, encoding="utf-8")
    text = brief.gate_brief(run, 1)  # must not raise
    assert brief.SERVICES_HEADER in text
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_gate_1_names_a_service_whose_document_was_never_synthesised(tmp_path):
    """`synthesise` mkdirs `01-interfaces/` even for an empty service list, so the
    directory existing does not mean a document does. A blank cell there reads as
    "not checked" where a reader needs "checked, and there is none" -- the same line
    the excluded block draws on `is_file`.
    """
    run = build_toy_run(tmp_path, upto="reconcile-services")
    assert not run.interface("svc-tickets").is_file(), "the fixture state this test needs"
    section = _section(brief.gate_brief(run, 1), brief.SERVICES_HEADER)
    row = _row(section, "interface:")
    assert "not synthesised" in row
    assert "01-interfaces/svc-tickets.json" not in row


def test_gate_1_states_a_services_grouping_evidence(tmp_path):
    """The grouping is the one judgment in this section a human at gate 1 is best
    placed to overturn, and `grouping_evidence` is what they would overturn it on --
    so the section states it rather than leaving the reader to open the part.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    section = _section(brief.gate_brief(run, 1), brief.SERVICES_HEADER)
    assert "sole_service_in_run" in _row(section, "grouped by:")


def test_the_services_section_does_not_bury_the_reconcile_sweep(tmp_path):
    """Ordering, asserted rather than eyeballed once. The sweep is what sends a
    reader into 01-contradictions/ before they read anything built on top of it, so
    a new section that landed above it would cost the sweep its position.
    """
    text = brief.gate_brief(build_toy_run(tmp_path, upto="reconcile-seal"), 1)
    assert text.index("Reconcile sweep") < text.index(brief.SERVICES_HEADER)
    # And the target-brief invitation stays last: it is the one place a human at
    # gate 1 certainly looks.
    assert text.index(brief.SERVICES_HEADER) < text.index("rubrica target-brief")


def _rewrite_sole_service(run: RunPaths, **fields) -> None:
    """The toy's one service with `fields` merged in, written back to the part.

    A hand-edit of `01-services.json`, which is what this section's reader does and
    the only way to reach three of its branches: the toy declares one tool, so it
    carries no `schema_disagreement`, one signal rather than none, and an id that is
    a usable filename. A fixture that cannot reach a branch is the second of the two
    weakness shapes CLAUDE.md names, and it applies here rather than in the golden
    world -- editing `tests/fixtures/toy/` to reach them would teach every skill that
    imitates it a shape no real target has.
    """
    document = read_json(run.services_part)
    document["services"][0].update(fields)
    write_json(run.services_part, document)


def test_gate_1_surfaces_a_tools_schema_disagreement(tmp_path):
    """The pass picked one of two input schemas, that pick is what the synthesised
    operation's request body carries, and it is the judgment a human at this gate is
    best placed to overturn -- so it is surfaced rather than summarised away.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    _rewrite_sole_service(
        run,
        tools=[
            {
                "name": "query_tickets",
                "claims": ["clm-api-010"],
                "schema_claim": "clm-api-010",
                "schema_disagreement": "clm-notes-003 typed status as an enum",
            }
        ],
    )
    section = _section(brief.gate_brief(run, 1), brief.SERVICES_HEADER)
    row = _row(section, "query_tickets:")
    # The tool it belongs to and what the losing claim said, on one line: a section
    # that named the disagreement without naming the tool would leave a reader with
    # twenty tools nothing to act on.
    assert "schemas disagreed" in row
    assert "clm-notes-003" in row


def test_gate_1_states_a_service_that_records_no_signal_at_all(tmp_path):
    """The strongest claim this section can carry, and the one under most pressure to
    be read as reassurance -- so rendering it as silence is the one thing that must
    not happen. Schema-invalid (`minItems: 1`), reachable only by hand-edit, which is
    exactly who reads this page.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    _rewrite_sole_service(run, signals=[])
    section = _section(brief.gate_brief(run, 1), brief.SERVICES_HEADER)
    assert "signals:" in section, section
    row = _row(section, "signals:")
    assert "none recorded" in row
    # And the section must not have gone quiet instead: the service is still rendered.
    assert "svc-tickets" in section


def test_gate_1_does_not_join_an_unsafe_service_id_into_a_path(tmp_path):
    """`run.interface` joins through `safe_segment`, which raises `UnsafeSegment`,
    which `cli.py` maps to **exit 2** -- and a report is forbidden that on a readable
    run. So the id is asked of `is_safe_segment` first, following `check_inputs`'
    handling of `stored_as`, and a bad one renders as a stated absence.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    _rewrite_sole_service(run, id="../etc/passwd")
    text = brief.gate_brief(run, 1)  # must not raise UnsafeSegment
    row = _row(_section(text, brief.SERVICES_HEADER), "interface:")
    assert "not a usable filename" in row
    # Exit 0, not 2. This is the assertion the branch exists for; the row above only
    # says the rendering is honest about why there is no path.
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", "1"]) == 0


def test_gate_1_drops_a_service_with_no_id_rather_than_rendering_one(tmp_path):
    """`{"services": [{"tools": "nope"}]}` is readable JSON and what a hand-edit
    produces. A member with no id is not a service this report can render -- the
    document path is derived from the id -- and rendering it as `None:` would put a
    Python repr where a reader expects something to open.

    Asserted on the output rather than on the absence of an exception: measured, this
    shape raises nothing either way, so a test that only called `gate_brief` was
    green with the guard deleted.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.services_part.write_text('{"services": [{"tools": "nope"}]}', encoding="utf-8")
    section = _section(brief.gate_brief(run, 1), brief.SERVICES_HEADER)
    assert "None" not in section, section
    # And the section states the absence rather than rendering its prose around no
    # rows at all: "no service this report could read" is the honest reading of a
    # part that is present and yields nothing.
    assert "(none" in section


def test_gate_1_does_not_render_a_string_grouping_evidence_one_letter_at_a_time(tmp_path):
    """`"grouping_evidence": "shared_base_url"` -- a string where the schema wants an
    array, which is what a hand-edit produces. Iterating it yields characters, and
    `", ".join` over them renders fifteen bogus evidence values on the one row a
    reader would rule on.

    Asserted on the output for the reason above: this shape raises nothing, so the
    no-raise family of tests was green with `_strings` deleted.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    _rewrite_sole_service(run, grouping_evidence="shared_base_url")
    row = _row(_section(brief.gate_brief(run, 1), brief.SERVICES_HEADER), "grouped by:")
    assert "s, h, a" not in row, row
    # `_strings` returns [] for a non-list, so the row states that nothing was cited
    # -- which is true of the document, and better than a value invented from its
    # characters.
    assert "(nothing cited)" in row


def test_no_line_in_the_services_section_runs_past_a_terminal_width(tmp_path):
    """Every field in this section whose length is set by the target rather than by
    this module is folded, and this is the assertion that says so once instead of per
    field. Measured before folding was added: a 67-character statement put its row at
    82 columns and an ordinary schema-disagreement sentence put its row at 91.

    The three prose sentences are excluded from nothing here -- they are folded by the
    same helper, so the bound holds over the whole section.
    """
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    _rewrite_sole_service(
        run,
        statement=(
            "The support ticket backend the agent reaches for whenever a question "
            "turns out to be about a ticket rather than about a person"
        ),
        grouping_evidence=["shared_base_url", "shared_credential", "shared_mcp_server_entry"],
        tools=[
            {
                "name": f"ticket_operation_number_{n}",
                "claims": ["clm-api-010"],
                "schema_claim": "clm-api-010",
                **(
                    {
                        "schema_disagreement": (
                            "clm-notes-003 typed status as an enum of three values where "
                            "clm-api-010 typed it as a free string"
                        )
                    }
                    if n == 2
                    else {}
                ),
            }
            for n in range(1, 9)
        ],
        signals=[
            {
                "kind": "credential_or_base_url_read",
                "locator": "support/ticket_client_configuration.py:118",
            }
        ],
    )
    section = _section(brief.gate_brief(run, 1), brief.SERVICES_HEADER)
    # The fixture must actually reach past the bound before folding, or this asserts
    # nothing: every field above is longer than the width it is folded to.
    assert len(section.splitlines()) > 12, "the fixture this bound is measured against"
    over = [row for row in section.splitlines() if len(row) > 78]
    assert not over, f"lines past 78 columns: {over}"
    # And a folded row stays one row: the long locator continues at six, under the
    # `signal:` it belongs to, rather than becoming a sibling row at four. A kind on one
    # structural row and its locator on another is an assertion separated from its
    # evidence, which is the shape this whole section exists to avoid.
    rows = section.splitlines()
    kind_at = next(i for i, row in enumerate(rows) if row.startswith("    signal: "))
    assert "ticket_client_configuration.py:118" in rows[kind_at + 1], rows[kind_at : kind_at + 2]
    assert rows[kind_at + 1].startswith("      "), rows[kind_at + 1]


def test_gate_0_reports_the_deferrals_as_their_own_group(tmp_path):
    """The design's own argument, applied to the surface that carries it: collapsing
    defer into decline would tell the operator 68 inputs were judged useless, and
    showing neither tells them nothing at all. The group is separate from the
    declines and says which phase and which kinds."""
    run = phase_run_through_intake(tmp_path)
    page = brief.gate_brief(run, 0)
    assert brief.DEFERRED_HEADER in page
    section = page[page.index(brief.DEFERRED_HEADER) :]
    assert "trace-json" in section
    # The two facts a human needs in order to overturn the deferral, on the page.
    assert "trace" in section and "phase 1" in section
    # And it is not filed under a decline reason code, which is what the design
    # forbids: the deferred candidate must not appear in the declines group.
    declines = page[page.index("Declines, by reason code") : page.index(brief.DEFERRED_HEADER)]
    assert "trace-json" not in declines


def test_gate_0_omits_the_deferred_group_when_nothing_was_deferred(tmp_path):
    """The negative control. A header with an empty body on every phaseless run
    would train a reader to skip it, which is how the one run that does defer
    something gets skipped too."""
    run = build_toy_run(tmp_path, upto="intake")
    assert brief.DEFERRED_HEADER not in brief.gate_brief(run, 0)


def test_gate_1_says_the_world_model_is_incomplete_by_declaration(tmp_path):
    """Gate 1 reviews an inference about the target, and a reader ratifying a
    contradiction tally needs to know it is a floor rather than a count."""
    run = phase_run_through_seal(tmp_path)
    page = brief.gate_brief(run, 1)
    assert "phase 1" in page
    assert "trace" in page
    assert "floor rather than a count" in page


def test_gate_1_omits_the_incompleteness_note_on_a_phaseless_run(tmp_path):
    """The other direction, and the one that makes the note mean something: a full
    run's gate 1 must not tell a reader its tallies are floors."""
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    assert "floor rather than a count" not in brief.gate_brief(run, 1)


@pytest.mark.parametrize("bad", ["one", ["trace"], 7, None])
def test_gate_brief_still_exits_zero_on_a_malformed_phase_block(tmp_path, bad):
    """A report is never a gate. Gate 0 explicitly invites a hand-edited record, so a
    phase block that is not an object must render as its own absence rather than
    raising -- and every shape a hand-edit produces is checked, not just a string."""
    run = phase_run_through_intake(tmp_path)
    triage = read_json(run.triage)
    triage["phase"] = bad
    write_json(run.triage, triage)
    page = brief.gate_brief(run, 0)
    assert isinstance(page, str) and page
    # The defers are still listed -- they are dispositions, not a function of the
    # block -- and the declaration line degrades to what it could actually read.
    assert brief.DEFERRED_HEADER in page
    assert "(no kind recorded)" in page[page.index(brief.DEFERRED_HEADER) :]


@pytest.mark.parametrize("gate", [1, 2])
def test_gate_brief_exits_clean_on_a_null_max_scenarios(tmp_path, gate):
    """T-156: a `null` manifest limits.max_scenarios used to raise TypeError out
    of sizing.implied_size's ceiling comparison, so gate-brief exited 1 at gates
    1 and 2 on a readable run. A report always exits clean on a readable run."""
    run = _full_run(tmp_path)
    manifest = read_json(run.manifest)
    manifest["limits"]["max_scenarios"] = None
    write_json(run.manifest, manifest)
    assert cli.main(["gate-brief", "--run", str(run.root), "--gate", str(gate)]) == 0
