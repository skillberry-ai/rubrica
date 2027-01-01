"""sample-for-review: a stratified packet, drawn where the blind spot hides.

The sampling rule is the design. Drawing from the cases the adversary flagged
would find only what the adversary already found; drawing from high-confidence
accepts is what can find a correlated labeler/adversary blind spot, which is the
one failure mode design spec section 10 says the pipeline cannot fix itself.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from rubrica.artifacts import ArtifactError, read_json, write_json
from rubrica.emit_aeh import emit_dataset
from rubrica.errors import UsageError
from rubrica.paths import RunPaths
from rubrica.review import (
    DEFAULT_SAMPLE_SIZE,
    RUBRIC,
    candidates,
    confidence_band,
    packet,
    sample_run,
    stratified,
)
from rubrica.validate import ARTIFACT_SCHEMAS, schema_dir
from tests.builders import minimal_scenarios, minimal_verdict
from tests.toy_artifact import build_toy_artifact_run
from tests.unit.test_refs_states import build_state

SID = "scn-001"


def _entry(sid, band="high", hop_depth=2):
    return {"scenario_id": sid, "band": band, "hop_depth": hop_depth}


# -- confidence_band ---------------------------------------------------------


def test_an_unqualified_accept_is_high_confidence():
    assert confidence_band(minimal_verdict()) == "high"


def test_an_accept_the_adversary_qualified_is_low_confidence():
    for key in ("uniquely_determined", "derivable_without_guessing"):
        assert (
            confidence_band(
                minimal_verdict(
                    **{
                        key: False,
                        "alternative_answers": [
                            {"answer": "other", "world_consistent_reason": "also consistent"}
                        ],
                    }
                )
            )
            == "low"
        )


def test_a_non_accept_verdict_is_low_confidence():
    assert confidence_band(minimal_verdict(verdict="re-seed")) == "low"


def test_any_flag_the_schema_allows_costs_an_accept_its_high_band():
    """A flagged `accept` is qualified, so it must not reach the `high` band.

    Untested until the unrecordable understatement (docs/design/findings.md) was
    closed, and the gap mattered because an *argument* came to rest on it:
    `test_refs_instance.
    test_a_matching_call_count_needs_neither_difficulty_flag` records that no
    converse check is owed for an unwarranted flag, on the grounds that its only
    consequence here is a demotion -- which puts the package *into* the human
    review pool rather than out of it. That reasoning is only true while this
    demotion happens, and nothing held it: narrowing `confidence_band`'s
    `not verdict.get("flags")` clause to `difficulty_overstated` alone left every
    test in this repository green while silently making that docstring false.

    Derived from the schema's enum rather than listing the two members, so a third
    flag added later is held by this test on the day it is added -- the same reason
    `test_skills_challenge.test_it_names_every_flag_the_schema_allows` reads the
    enum instead of naming what it expects to find. One flag per call because the
    schema now forbids carrying both.

    The empty-array case is the control, and it is not decoration: without it a
    `confidence_band` that returned `"low"` unconditionally would satisfy every
    assertion above.
    """
    schema = read_json(schema_dir() / ARTIFACT_SCHEMAS["verdict"])
    enum = schema["properties"]["flags"]["items"]["enum"]
    assert enum, "the flags enum must not be empty, or the loop below is vacuous"
    for flag in enum:
        assert confidence_band(minimal_verdict(flags=[flag])) == "low", (
            f"an accept flagged {flag} reached the high band; a flagged verdict is one the "
            "adversary qualified, and the demotion is what puts it in front of a human"
        )
    assert confidence_band(minimal_verdict(flags=[])) == "high", (
        "an empty flags array is not a qualification; without this the assertions above "
        "are satisfied by a band that is always low"
    )


# -- candidates --------------------------------------------------------------


def test_only_emitted_scenarios_are_reviewable(tmp_path):
    """A reviewer can only act on a task that shipped."""
    run = build_state(tmp_path, "emit")
    assert [entry["scenario_id"] for entry in candidates(run)] == [SID]
    assert candidates(run)[0]["band"] == "high"
    assert candidates(run)[0]["hop_depth"] == 2


def test_a_scenario_with_no_verdict_is_low_confidence_not_excluded(tmp_path):
    """Excluding it would hide exactly the package that most needs a human."""
    run = build_state(tmp_path, "emit")
    run.verdict(SID).unlink()
    assert candidates(run)[0]["band"] == "low"


# -- stratified --------------------------------------------------------------


def test_high_confidence_entries_come_first():
    """The sha256 tie-break is chosen to oppose the band preference.

    sha256("d") sorts before sha256("c"), so a digest-only sort (no band
    preference at all) would pick "d". The expected ["c"] can only come from
    the band term actually running -- do not "tidy" these ids back to a/b,
    whose digests happen to agree with the band order and would let a
    deleted band preference pass unnoticed.
    """
    entries = [_entry("d", band="low"), _entry("c", band="high")]
    assert [e["scenario_id"] for e in stratified(entries, 1)] == ["c"]


def test_the_sample_spreads_across_hop_depths_before_going_deep():
    """Stratified, not just top-ranked.

    Three samples all at hop depth 1 would tell a reviewer nothing about whether
    the deep scenarios are fair.

    The depth-1 ids are chosen so a flat `sorted(entries, key=_order_key)[:2]`
    (no round-robin at all) draws both of its first two picks from depth 1 --
    "a2", "p2", and "p3" sort ahead of "b1" by sha256 digest. The expected
    spread across [1, 3] can only come from the round-robin actually running;
    do not rename these ids casually.
    """
    entries = [
        _entry("a2", hop_depth=1),
        _entry("p2", hop_depth=1),
        _entry("p3", hop_depth=1),
        _entry("b1", hop_depth=3),
    ]
    sampled = stratified(entries, 2)
    assert sorted(e["hop_depth"] for e in sampled) == [1, 3]


def test_the_sample_is_deterministic():
    """No random, no builtin hash (salted per process), no timestamp.

    A sample that moved between runs would make the review trend line meaningless
    -- a change in the scores could not be told from a change in the sample.
    """
    entries = [_entry(f"scn-{i:03d}", hop_depth=(i % 3) + 1) for i in range(20)]
    first = [e["scenario_id"] for e in stratified(entries, 5)]
    assert first == [e["scenario_id"] for e in stratified(list(reversed(entries)), 5)]


def test_the_sample_is_stable_across_process_hash_salts():
    """sha256, not the salted builtin hash().

    The forward-vs-reversed assertion above pins input-order independence --
    a different property. It cannot see a swap to builtin hash(), because both
    of its calls run inside this one test, sharing this one process's hash
    salt, so they stay consistent with each other regardless of which key
    function did the sorting. Seeing the salt requires two separate processes:
    run the same computation under two different PYTHONHASHSEED values and
    require the same answer from both, which sha256 (seed-independent) gives
    and hash() (salted per process) would not.
    """
    script = (
        "from rubrica.review import stratified\n"
        "entries = [\n"
        "    {'scenario_id': f'scn-{i:03d}', 'band': 'high', 'hop_depth': (i % 3) + 1}\n"
        "    for i in range(20)\n"
        "]\n"
        "print(','.join(e['scenario_id'] for e in stratified(entries, 5)))\n"
    )
    outputs = []
    for seed in ("0", "1"):
        result = subprocess.run(
            [sys.executable, "-c", script],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.append(result.stdout.strip())
    assert outputs[0] != "", "the subprocess produced no output"
    assert outputs[0] == outputs[1]


def test_asking_for_more_than_exists_returns_everything():
    entries = [_entry("a"), _entry("b")]
    assert len(stratified(entries, 10)) == 2


def test_asking_for_none_returns_nothing():
    assert stratified([_entry("a")], 0) == []


def test_a_low_band_entry_is_included_once_the_high_band_runs_out():
    """The preference is a preference, not an exclusion.

    A suite where the adversary qualified everything would otherwise produce an
    empty packet -- the run most in need of review producing the least of it.
    """
    entries = [_entry("a", band="high"), _entry("b", band="low")]
    assert len(stratified(entries, 2)) == 2


# -- packet ------------------------------------------------------------------


def test_the_packet_carries_the_five_things_the_spec_names(tmp_path):
    run = build_state(tmp_path, "emit")
    text = packet(run, candidates(run))
    assert "A job failed on prod0" in text, "instruction"
    assert "sha256" in text.lower(), "seed digest"
    assert "90420" in text, "expected"
    assert "answered independently from the seed" in text, "adversary notes"
    for item in RUBRIC:
        assert item.replace("_", " ") in text.replace("_", " ")


def test_the_packet_carries_the_seed_digest_and_not_the_seed(tmp_path):
    """Section 7 says digest.

    A reviewer needs to confirm which world the label was authored against; the
    whole simulated backend pasted inline buries the four questions they are there
    to answer.
    """
    from rubrica.artifacts import sha256_of

    run = build_state(tmp_path, "emit")
    text = packet(run, candidates(run))
    assert sha256_of(run.seed(SID))[:16] in text
    assert '"controller": "prod0"' not in text


def test_the_packet_states_why_the_sample_is_drawn_where_it_is(tmp_path):
    """Without the reason, a reader will 'fix' the sampling to be uniform."""
    run = build_state(tmp_path, "emit")
    text = packet(run, candidates(run))
    assert "blind spot" in text
    assert "high-confidence" in text


def test_the_packet_marks_each_sampled_band(tmp_path):
    run = build_state(tmp_path, "emit")
    assert "high" in packet(run, candidates(run))


def test_a_rationale_is_included_when_the_instantiate_stage_wrote_one(tmp_path):
    run = build_state(tmp_path, "emit")
    run.rationale(SID).write_text("Chose 90420 because it is the only prod0 failure.", "utf-8")
    assert "only prod0 failure" in packet(run, candidates(run))


# -- sample_run --------------------------------------------------------------


def test_sample_run_writes_the_packet_and_the_machine_readable_record(tmp_path):
    run = build_state(tmp_path, "emit")
    sampled, findings = sample_run(run, DEFAULT_SAMPLE_SIZE)
    assert findings == []
    assert run.review_packet.is_file()
    record = read_json(run.review_sample)
    assert record["run_id"] == read_json(run.manifest)["run_id"]
    assert [s["scenario_id"] for s in record["sampled"]] == [SID]
    assert record["rubric"] == list(RUBRIC)
    assert "created" not in json.dumps(record), "no timestamp: the record must be diffable"


def test_sample_run_reports_a_suite_with_nothing_to_review(tmp_path):
    run = build_state(tmp_path, "challenge")  # emit has not run
    sampled, findings = sample_run(run, DEFAULT_SAMPLE_SIZE)
    assert sampled == []
    assert len(findings) == 1
    assert "no emitted packages" in findings[0].message


def test_sample_run_reports_when_no_high_confidence_accept_exists(tmp_path):
    """The signal, not a failure.

    A suite in which the adversary qualified every accept is a suite whose review
    cannot look where the blind spot hides -- which is worth saying out loud.
    """
    run = build_state(tmp_path, "emit")
    write_json(run.verdict(SID), minimal_verdict(verdict="reject", notes="ambiguous"))
    scenarios = minimal_scenarios()
    scenarios["scenarios"][0]["status"] = "rejected"
    scenarios["scenarios"][0]["rejected_reason"] = "ambiguous"
    write_json(run.scenarios, scenarios)
    _, findings = sample_run(run, DEFAULT_SAMPLE_SIZE)
    assert any("high-confidence" in f.message for f in findings)


def test_an_unreadable_scenario_list_names_the_artifact_and_writes_nothing(tmp_path):
    """A default hop depth of 0 collapses the stratification this tool exists for.

    `_load(run.scenarios) or {"scenarios": []}` gave every candidate hop_depth 0,
    so a three-task packet came out drawn from one stratum, at exit 0, with no
    finding -- indistinguishable from a suite that really is flat.
    """
    run = build_state(tmp_path, "emit")
    run.scenarios.write_text("{not json", encoding="utf-8")

    sampled, findings = sample_run(run, DEFAULT_SAMPLE_SIZE)
    assert sampled == []
    assert len(findings) == 1
    assert findings[0].artifact == run.scenarios
    assert "02-scenarios.json" in str(findings[0])
    assert not run.review_packet.exists()
    assert not run.review_sample.exists()


def test_a_non_positive_size_is_a_usage_error_before_anything_is_written(tmp_path):
    """An empty packet at exit 0 cannot be told from a review that found nothing."""
    run = build_state(tmp_path, "emit")
    with pytest.raises(UsageError):
        sample_run(run, 0)
    with pytest.raises(UsageError):
        sample_run(run, -1)
    assert not run.review_packet.exists()
    assert not run.review_sample.exists()


def test_a_directory_that_is_not_a_run_is_refused_before_the_packet_is_written(tmp_path):
    """manifest.json is read first, the way smoke_run reads it.

    It used to be read last, after the packet and the record were already on disk,
    so a directory that is not a run got a measurement/review/ tree written into
    it before the ArtifactError was raised.
    """
    run = build_state(tmp_path / "real", "emit")
    stray = RunPaths(tmp_path / "not-a-run")
    stray.root.mkdir(parents=True)
    # The suite directory is copied in so the refusal cannot be attributed to
    # there being nothing to review.
    shutil.copytree(run.suite_dir, stray.suite_dir)

    with pytest.raises(ArtifactError):
        sample_run(stray, DEFAULT_SAMPLE_SIZE)
    assert not stray.measurement_dir.exists()


def test_sample_run_is_idempotent(tmp_path):
    run = build_state(tmp_path, "emit")
    sample_run(run, DEFAULT_SAMPLE_SIZE)
    first = run.review_packet.read_text()
    sample_run(run, DEFAULT_SAMPLE_SIZE)
    assert run.review_packet.read_text() == first


# -- damaged task files: stated in the packet, never an [internal] exit 1 ------
#
# These files are emit's, instantiate's and challenge's output, so a bad one is a
# hand edit or damage, not a stage defect. Before the fix one non-UTF-8 byte in an
# instruction.md reached cli.py's catch-all as `[internal] ... raised
# UnicodeDecodeError` at exit 1, naming no file and writing no packet.

OTHER = "scn-002"
OTHER_INSTRUCTION = "Second task, intact: find the failed job on prod1."


def _two_task_run(tmp_path):
    """The emit state plus a second, undamaged task, so 'every other section intact'
    has something to check."""
    run = build_state(tmp_path / "run", "emit")
    shutil.copytree(run.task_dir(SID), run.task_dir(OTHER))
    shutil.copytree(run.instance_dir(SID), run.instance_dir(OTHER))
    shutil.copyfile(run.verdict(SID), run.verdict(OTHER))
    (run.task_dir(OTHER) / "instruction.md").write_text(OTHER_INSTRUCTION, "utf-8")
    return run


def _sample(run, capsys):
    from rubrica.cli import main

    code = main(["sample-for-review", "--run", str(run.root), "--size", "5"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "[internal]" not in out
    text = run.review_packet.read_text("utf-8")
    assert f"## `{OTHER}`" in text and OTHER_INSTRUCTION in text, "the other task's section"
    return text


def _section_of(text, sid):
    start = text.index(f"## `{sid}`")
    nxt = text.find("\n## `", start + 1)
    return text[start : nxt if nxt != -1 else len(text)]


def _no_root(reason="chmod 000 does not stop root from reading"):
    return pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason=reason)


def test_a_non_utf8_instruction_is_shown_with_replacements_and_named(tmp_path, capsys):
    run = _two_task_run(tmp_path)
    (run.task_dir(SID) / "instruction.md").write_bytes(b"hi \xff\xfe")
    section = _section_of(_sample(run, capsys), SID)
    assert "instruction.md is not valid UTF-8" in section
    assert "hi �" in section, "the readable part is still shown"
    assert "### Adversary notes" in section, "the rest of the damaged task's section"


def test_a_non_utf8_rationale_is_shown_with_replacements_and_named(tmp_path, capsys):
    run = _two_task_run(tmp_path)
    run.rationale(SID).write_bytes(b"Chose 90420 \xff because")
    section = _section_of(_sample(run, capsys), SID)
    assert "rationale.md is not valid UTF-8" in section
    assert "Chose 90420 � because" in section


@_no_root()
@pytest.mark.parametrize("which", ["instruction", "rationale"])
def test_an_unreadable_text_file_is_named_in_the_packet(tmp_path, capsys, which):
    run = _two_task_run(tmp_path)
    path = run.task_dir(SID) / "instruction.md" if which == "instruction" else run.rationale(SID)
    if which == "rationale":
        path.write_text("why", "utf-8")
    path.chmod(0)
    try:
        section = _section_of(_sample(run, capsys), SID)
    finally:
        path.chmod(0o644)
    assert f"{path.name} could not be read" in section
    assert "ermission" in section, "the reason is stated"


@pytest.mark.parametrize("which", ["verdict", "expected"])
def test_a_non_utf8_verdict_or_expected_is_named_not_shown_as_none(tmp_path, capsys, which):
    run = _two_task_run(tmp_path)
    path = run.verdict(SID) if which == "verdict" else run.expected(SID)
    path.write_bytes(b"{\xff}")
    section = _section_of(_sample(run, capsys), SID)
    assert f"{path.name} could not be read" in section
    assert "not UTF-8" in section


@_no_root()
@pytest.mark.parametrize("which", ["verdict", "expected"])
def test_an_unreadable_verdict_or_expected_is_named_not_exit_two(tmp_path, capsys, which):
    run = _two_task_run(tmp_path)
    path = run.verdict(SID) if which == "verdict" else run.expected(SID)
    path.chmod(0)
    try:
        section = _section_of(_sample(run, capsys), SID)
    finally:
        path.chmod(0o644)
    assert f"{path.name} could not be read" in section
    assert "ermission" in section


# T-67: a locked *folder*, not just a locked file. On Python 3.13 Path.is_file()
# raises PermissionError when the folder cannot be entered, which reached cli.py as
# exit 2 with no packet; on 3.14 it returns False, which would have said "no
# instruction.md" and dropped the rationale silently.
@_no_root()
@pytest.mark.parametrize(
    ("which", "names"),
    [("suite", ["instruction.md"]), ("instances", ["seed.json", "expected.json"])],
)
def test_an_unreachable_task_folder_is_named_in_the_packet(tmp_path, capsys, which, names):
    run = _two_task_run(tmp_path)
    folder = run.task_dir(SID) if which == "suite" else run.instance_dir(SID)
    folder.chmod(0)
    try:
        section = _section_of(_sample(run, capsys), SID)
    finally:
        folder.chmod(0o755)
    for name in names:
        assert f"{name} could not be read" in section, name
    assert "ermission" in section, "the reason is stated"
    assert "(no instruction.md in the emitted package)" not in section
    assert "(no seed.json)" not in section
    assert "### Adversary notes" in section, "the rest of the damaged task's section"


@pytest.mark.parametrize(
    ("which", "content", "kind"),
    [("verdict", "[]", "list"), ("expected", '"oops"', "string")],
)
def test_a_verdict_or_expected_that_is_not_an_object_is_named(
    tmp_path, capsys, which, content, kind
):
    run = _two_task_run(tmp_path)
    path = run.verdict(SID) if which == "verdict" else run.expected(SID)
    path.write_text(content, "utf-8")
    section = _section_of(_sample(run, capsys), SID)
    label = path.relative_to(run.root).as_posix()
    assert f"({label} is a {kind}, not an object)" in section


# T-68: a 02-scenarios.json that parses but is the wrong shape escaped candidates()
# as AttributeError/TypeError/KeyError -- an [internal] line naming the run folder,
# not the file. It must give the same outcome as one that does not parse at all.
def _sample_cli(run, capsys):
    from rubrica.cli import main

    code = main(["sample-for-review", "--run", str(run.root), "--size", "5"])
    return code, capsys.readouterr().out


def _with_hop_depths(doc, depths):
    """`doc` with its scenarios' hop_depths set to `depths`, in order.

    The emit-state run lists one scenario, so a depth past the first is set on a
    copy of it under the next id (scn-002, ...); every other field stays valid.
    """
    listed = [dict(scenario) for scenario in doc["scenarios"]]
    while len(listed) < len(depths):
        listed.append({**listed[0], "id": f"scn-{len(listed) + 1:03d}"})
    for scenario, depth in zip(listed, depths, strict=False):
        scenario["hop_depth"] = depth
    return {**doc, "scenarios": listed}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda doc: [],
        lambda doc: {**doc, "scenarios": ["scn-001", *doc["scenarios"]]},
        lambda doc: {
            **doc,
            "scenarios": [{k: v for k, v in doc["scenarios"][0].items() if k != "id"}],
        },
        lambda doc: {**doc, "scenarios": "oops"},
        # T-70: fields past the four shape checks. A hop_depth that is a list or
        # null crashed stratified() (dict key, sort) as an [internal] TypeError;
        # the null one sits beside an int so the sort really compares the two.
        lambda doc: _with_hop_depths(doc, [[1]]),
        lambda doc: _with_hop_depths(doc, [None, 2]),
        lambda doc: _with_hop_depths(doc, [True]),
    ],
    ids=[
        "list-document",
        "string-entry",
        "entry-without-id",
        "scenarios-not-a-list",
        "hop-depth-list",
        "hop-depth-null-beside-int",
        "hop-depth-bool",
    ],
)
def test_a_malformed_scenario_list_is_named_like_an_unreadable_one(tmp_path, capsys, mutate):
    baseline = build_state(tmp_path / "baseline", "emit")
    baseline.scenarios.write_text("{not json", encoding="utf-8")
    want_code, want_out = _sample_cli(baseline, capsys)

    run = build_state(tmp_path / "run", "emit")
    write_json(run.scenarios, mutate(read_json(run.scenarios)))
    code, out = _sample_cli(run, capsys)

    assert code == want_code, out
    assert "[internal]" not in out
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 1, out
    # Same check tag and same artifact as the unparseable case, path for path.
    assert lines[0].startswith(f"[review] {run.scenarios}: "), lines[0]
    assert want_out.startswith(f"[review] {baseline.scenarios}: "), want_out
    assert not run.review_packet.exists()
    assert not run.review_sample.exists()

    _, findings = sample_run(run, DEFAULT_SAMPLE_SIZE)
    assert len(findings) == 1 and findings[0].artifact == run.scenarios


def test_a_null_hop_depth_beside_an_emitted_int_is_named_not_internal(tmp_path, capsys):
    """Two emitted tasks, depths null and 2, so stratified() really sorts the pair.

    On the code before T-70 this is the `sorted(strata)` TypeError (None < int),
    reported as an [internal] line naming the run folder.
    """
    baseline = build_state(tmp_path / "baseline", "emit")
    baseline.scenarios.write_text("{not json", encoding="utf-8")
    want_code, _ = _sample_cli(baseline, capsys)

    run = _two_task_run(tmp_path)
    write_json(run.scenarios, _with_hop_depths(read_json(run.scenarios), [None, 2]))
    assert sorted(run.scenario_ids_with_tasks()) == [SID, OTHER]
    code, out = _sample_cli(run, capsys)
    assert code == want_code, out
    assert "[internal]" not in out
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 1 and lines[0].startswith(f"[review] {run.scenarios}: "), out
    assert not run.review_packet.exists()


def test_a_schema_finding_is_quoted_in_the_scenario_list_finding(tmp_path, capsys):
    """The reader is told which field is wrong, not only which file (T-70)."""
    run = build_state(tmp_path, "emit")
    write_json(run.scenarios, _with_hop_depths(read_json(run.scenarios), [[1]]))
    _, out = _sample_cli(run, capsys)
    assert "/scenarios/0/hop_depth" in out, out
    assert "[1] is not of type 'integer'" in out, out


def test_a_valid_scenario_list_still_samples(tmp_path, capsys):
    run = build_state(tmp_path, "emit")
    code, out = _sample_cli(run, capsys)
    assert code == 0, out
    assert run.review_packet.exists()


def _seed_digest_block(section):
    start = section.index("### Seed digest")
    return section[start : section.index("The seed itself", start)]


def test_a_missing_seed_is_a_plain_note_not_a_digest(tmp_path, capsys):
    run = _two_task_run(tmp_path)
    run.seed(SID).unlink()
    block = _seed_digest_block(_section_of(_sample(run, capsys), SID))
    assert "(no seed.json)" in block
    assert "sha256:" not in block


@_no_root()
def test_an_unreadable_seed_is_a_plain_note_not_a_digest(tmp_path, capsys):
    run = _two_task_run(tmp_path)
    run.seed(SID).chmod(0)
    try:
        section = _section_of(_sample(run, capsys), SID)
    finally:
        run.seed(SID).chmod(0o644)
    block = _seed_digest_block(section)
    assert "seed.json could not be read" in block
    assert "sha256:" not in block


def test_a_readable_seed_still_shows_its_digest_in_a_code_span(tmp_path, capsys):
    from rubrica.artifacts import sha256_of

    run = _two_task_run(tmp_path)
    block = _seed_digest_block(_section_of(_sample(run, capsys), SID))
    assert f"`sha256:{sha256_of(run.seed(SID))}`" in block


# T-69: a verdict that could not be read is sampled as low, but it is not evidence
# that the adversary qualified anything. A chmod 000 on 05-verdicts/ used to yield
# "every accept was qualified by the adversary" against a run whose only verdict
# was a clean accept.
_QUALIFIED_CLAIM = "every accept was qualified by the adversary"


def _damage_verdicts(run, how):
    if how == "folder-locked":
        run.verdict(SID).parent.chmod(0)
        return run.verdict(SID).parent
    if how == "file-locked":
        run.verdict(SID).chmod(0)
        return run.verdict(SID)
    run.verdict(SID).write_text("[]", "utf-8")
    return run.verdict(SID)


@_no_root()
@pytest.mark.parametrize("how", ["folder-locked", "file-locked", "list"])
def test_a_damaged_verdict_is_not_claimed_as_qualified_by_the_adversary(tmp_path, capsys, how):
    run = build_state(tmp_path, "emit")
    code, out = _sample_cli(run, capsys)
    assert code == 0, out  # the clean accept, untouched, is high confidence

    locked = _damage_verdicts(run, how)
    try:
        code, out = _sample_cli(run, capsys)
    finally:
        locked.chmod(0o755 if locked.is_dir() else 0o644)
    assert "[internal]" not in out
    assert _QUALIFIED_CLAIM not in out
    assert "adversary qualified" not in out.replace("not counted as an accept the adversary", "")
    label = run.verdict(SID).relative_to(run.root).as_posix()
    named = [line for line in out.splitlines() if line.startswith(f"[review] {run.verdict(SID)}")]
    assert len(named) == 1, out
    assert label in named[0]
    assert any(
        line.startswith(f"[review] {run.review_sample}") and label in line
        for line in out.splitlines()
    ), out
    # The packet is still written, and still names the damaged verdict in its section.
    assert label in _section_of(run.review_packet.read_text("utf-8"), SID)


def test_a_damaged_verdict_beside_a_qualified_one_names_both(tmp_path, capsys):
    run = _two_task_run(tmp_path)
    write_json(run.verdict(OTHER), minimal_verdict(flags=["difficulty_overstated"]))
    run.verdict(SID).write_text("[]", "utf-8")
    code, out = _sample_cli(run, capsys)
    assert code == 1, out
    assert _QUALIFIED_CLAIM not in out
    assert "every readable accept was qualified by the adversary" in out
    assert f"[review] {run.verdict(SID)}: " in out
    assert run.verdict(OTHER).relative_to(run.root).as_posix() not in out


@pytest.mark.parametrize(
    "qualified",
    [
        {"flags": ["difficulty_overstated"]},
        {"derivable_without_guessing": False},
        {
            "uniquely_determined": False,
            "alternative_answers": [{"answer": "b", "world_consistent_reason": "both fit"}],
        },
    ],
)
def test_a_really_qualified_verdict_still_gets_the_adversary_finding(tmp_path, capsys, qualified):
    # A schema-valid accept the adversary qualified: the one case the claim is about.
    run = build_state(tmp_path, "emit")
    write_json(run.verdict(SID), minimal_verdict(**qualified))
    code, out = _sample_cli(run, capsys)
    assert code == 1, out
    assert _QUALIFIED_CLAIM in out
    assert f"[review] {run.review_sample}: " in out
    assert f"[review] {run.verdict(SID)}" not in out


# T-73: a verdict that parses as an object but is not a schema-valid accept is in
# the low band too, and used to fall under "every accept was qualified by the
# adversary". emit ships only accepts, so each of these is damage after emit.
def _accept_missing_uniquely_determined():
    verdict = minimal_verdict()
    del verdict["uniquely_determined"]
    return verdict


@pytest.mark.parametrize(
    ("doc", "quoted"),
    [
        ({}, "does not match its schema"),
        ({"verdict": "reject"}, "does not match its schema"),
        (_accept_missing_uniquely_determined(), "'uniquely_determined' is a required property"),
        (minimal_verdict(verdict="reject", notes="ambiguous"), "is not an accept"),
    ],
    ids=["empty", "bare-reject", "accept-missing-field", "valid-reject"],
)
def test_a_verdict_that_is_not_a_schema_valid_accept_is_named(tmp_path, capsys, doc, quoted):
    run = build_state(tmp_path, "emit")
    write_json(run.verdict(SID), doc)
    code, out = _sample_cli(run, capsys)
    assert code == 1, out
    assert "[internal]" not in out
    assert _QUALIFIED_CLAIM not in out
    label = run.verdict(SID).relative_to(run.root).as_posix()
    named = [line for line in out.splitlines() if line.startswith(f"[review] {run.verdict(SID)}")]
    assert len(named) == 1, out
    assert label in named[0]
    assert quoted in named[0]
    assert any(
        line.startswith(f"[review] {run.review_sample}") and label in line
        for line in out.splitlines()
    ), out
    # The sampling is unchanged: the task is still in the packet, as low confidence.
    assert read_json(run.review_sample)["sampled"][0]["band"] == "low"


@pytest.mark.parametrize("how", ["missing", "unresolvable-ref"])
def test_an_unusable_verdict_schema_is_exit_two_not_a_verdict_finding(
    tmp_path, capsys, monkeypatch, how
):
    from rubrica.cli import main

    run = build_state(tmp_path, "emit")
    write_json(run.verdict(SID), minimal_verdict(flags=["difficulty_overstated"]))
    root = tmp_path / f"schemas-{how}"
    shutil.copytree(schema_dir(), root)
    path = root / ARTIFACT_SCHEMAS["verdict"]
    if how == "missing":
        path.unlink()
    else:
        text = path.read_text("utf-8")
        assert '"#/$defs/id"' in text
        path.write_text(text.replace('"#/$defs/id"', '"absent-0.1.json#/x"'), "utf-8")
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(root))
    code = main(["sample-for-review", "--run", str(run.root), "--size", "5"])
    captured = capsys.readouterr()
    assert code == 2, captured
    assert captured.out == "", captured.out
    errors = [line for line in captured.err.splitlines() if line.strip()]
    assert len(errors) == 1, captured.err
    assert str(root) in errors[0]
    assert "RUBRICA_SCHEMA_DIR" in errors[0]
    assert not run.review_dir.exists()


# T-72: a scenarios schema that cannot be loaded is a misconfigured run, not a
# fault in 02-scenarios.json. It used to come out as exit 1 with a finding
# naming 02-scenarios.json, which sends a repair at a file that was fine.
def _broken_schema_dir(tmp_path, how):
    """A copy of the schema directory with the scenarios schema missing or unusable."""
    root = tmp_path / f"schemas-{how}"
    shutil.copytree(schema_dir(), root)
    path = root / ARTIFACT_SCHEMAS["scenarios"]
    if how == "missing":
        path.unlink()
    else:
        # A $ref into a file the directory does not hold. It only fails once
        # validation walks to it, inside validate_artifact.
        text = path.read_text("utf-8")
        assert '"#/$defs/scenario"' in text
        path.write_text(text.replace('"#/$defs/scenario"', '"absent-0.1.json#/x"'), "utf-8")
    return root


@pytest.mark.parametrize("how", ["missing", "unresolvable-ref"])
def test_an_unusable_scenarios_schema_is_exit_two_and_writes_nothing(
    tmp_path, capsys, monkeypatch, how
):
    from rubrica.cli import main

    run = build_state(tmp_path, "emit")
    root = _broken_schema_dir(tmp_path, how)
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(root))
    code = main(["sample-for-review", "--run", str(run.root), "--size", "5"])
    captured = capsys.readouterr()
    assert code == 2, captured
    assert captured.out == "", captured.out
    errors = [line for line in captured.err.splitlines() if line.strip()]
    assert len(errors) == 1, captured.err
    assert str(root) in errors[0]
    assert "02-scenarios.json" not in errors[0]
    assert not run.review_dir.exists()


def test_a_missing_verdict_is_not_claimed_as_qualified_by_the_adversary(tmp_path, capsys):
    run = build_state(tmp_path, "emit")
    run.verdict(SID).unlink()
    code, out = _sample_cli(run, capsys)
    assert code == 1, out
    assert "[internal]" not in out
    assert _QUALIFIED_CLAIM not in out
    label = run.verdict(SID).relative_to(run.root).as_posix()
    named = [line for line in out.splitlines() if line.startswith(f"[review] {run.verdict(SID)}")]
    assert len(named) == 1, out
    assert f"{label} is missing" in named[0]
    assert any(
        line.startswith(f"[review] {run.review_sample}") and label in line
        for line in out.splitlines()
    ), out
    # The sampling is unchanged: the task is still in the packet, as low confidence.
    assert run.review_packet.exists()
    assert read_json(run.review_sample)["sampled"][0]["band"] == "low"


# -- T-303: an artifact run's 06-dataset/ cases are reviewed too ---------------


def test_sample_run_reviews_the_cases_of_an_artifact_only_run(tmp_path):
    """06-suite/ is empty on an artifact run; its cases must still be sampled."""
    run = build_toy_artifact_run(tmp_path / "runs")
    written, emit_findings = emit_dataset(run)
    assert written and not emit_findings, emit_findings
    assert run.scenario_ids_with_tasks() == []

    sampled, findings = sample_run(run, DEFAULT_SAMPLE_SIZE)

    assert not any("emit must run" in finding.message for finding in findings), findings
    assert sorted(entry["scenario_id"] for entry in sampled) == sorted(written)
    assert {entry["kind"] for entry in sampled} == {"case"}
    text = run.review_packet.read_text(encoding="utf-8")
    for sid in written:
        assert f"## `{sid}`" in text
        assert run.dataset_case(sid).joinpath("input.yaml").relative_to(run.root).as_posix() in text
    assert "instruction.md" not in text
    record = read_json(run.review_sample)
    assert [entry["scenario_id"] for entry in record["sampled"]] == [
        entry["scenario_id"] for entry in sampled
    ]


def test_an_unreadable_case_file_is_a_note_in_the_packet(tmp_path):
    run = build_toy_artifact_run(tmp_path / "runs")
    written, _ = emit_dataset(run)
    path = run.dataset_case(written[0]) / "annotations.yaml"
    path.write_bytes(b"\xff\xfe not utf-8")

    sampled, _ = sample_run(run, DEFAULT_SAMPLE_SIZE)

    assert written[0] in [entry["scenario_id"] for entry in sampled]
    text = run.review_packet.read_text(encoding="utf-8")
    assert f"{path.relative_to(run.root).as_posix()} is not valid UTF-8" in text
