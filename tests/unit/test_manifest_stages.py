"""record-stage and decide: the manifest's stage map and the run's notebook.

Both were declared by the design spec and implemented by nobody. The manifest
one matters most: stability.comparability gates diff-runs' headline verdict on
the stage map matching, so with the map empty two unrelated runs compare as
comparable -- a check that passes because the data is absent.
"""

from __future__ import annotations

import re

import pytest

from rubrica.artifacts import read_json, write_json
from rubrica.cli import main
from rubrica.errors import UsageError
from rubrica.manifest import record_stage
from rubrica.paths import STAGES, RunPaths
from rubrica.skills import CODE_ONLY_STAGES, SKILL_PREFIX, skill_sha256, skills_dir
from rubrica.stability import comparability, stage_config
from rubrica.validate import manifest_stage_efforts, schema_dir, validate_artifact
from tests.builders import minimal_manifest


def _run(tmp_path, stages=None):
    run = RunPaths(tmp_path / "run-20260808-120000")
    manifest = minimal_manifest()
    manifest["stages"] = {} if stages is None else stages
    write_json(run.manifest, manifest)
    return run


def _skill(tmp_path, stage="extract", prose=""):
    """A minimal SKILL.md whose contract names `stage`.

    record_stage refuses a skill file whose contract names another stage (or
    none), so the dummy every test here used to pass -- a bare heading with no
    contract -- would now be refused. Only `## Contract` and its one toml fence
    are needed: that is all skills.load requires, and record_stage reads only
    the `stage` key. `prose` lets a test change the file's bytes without
    touching its contract.
    """
    path = tmp_path / "SKILL.md"
    text = f'# {SKILL_PREFIX}{stage}\n\n## Contract\n\n```toml\nstage = "{stage}"\n```\n{prose}'
    path.write_text(text, encoding="utf-8")
    return path


def test_record_stage_writes_model_effort_and_the_skill_digest(tmp_path):
    run = _run(tmp_path)
    skill = _skill(tmp_path)
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extract",
                "--model",
                "claude-sonnet-5",
                "--effort",
                "high",
                "--skill",
                str(skill),
            ]
        )
        == 0
    )
    assert read_json(run.manifest)["stages"] == {
        "extract": {
            "model": "claude-sonnet-5",
            "effort": "high",
            "skill_sha256": skill_sha256(skill),
        }
    }


def test_the_recorded_digest_is_of_the_file_that_was_passed(tmp_path):
    """Not a caller-supplied string, and not a fixed placeholder. Editing the
    skill and re-recording must change the digest, or the hook records nothing
    that could ever make two runs incomparable.
    """
    run = _run(tmp_path)
    skill = _skill(tmp_path)
    argv = [
        "record-stage",
        "--run",
        str(run.root),
        "--stage",
        "extract",
        "--model",
        "m",
        "--effort",
        "high",
        "--skill",
        str(skill),
    ]
    assert main(argv) == 0
    before = read_json(run.manifest)["stages"]["extract"]["skill_sha256"]
    _skill(tmp_path, prose="\nA changed Method section.\n")
    assert main(argv) == 0
    assert read_json(run.manifest)["stages"]["extract"]["skill_sha256"] != before


def test_record_stage_merges_rather_than_replacing_the_map(tmp_path):
    """A stage re-dispatched after a repair must not erase its siblings."""
    run = _run(
        tmp_path,
        stages={"reconcile-subjects": {"model": "m", "effort": "high", "skill_sha256": "b" * 64}},
    )
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extract",
                "--model",
                "m",
                "--effort",
                "low",
                "--skill",
                str(_skill(tmp_path)),
            ]
        )
        == 0
    )
    assert set(read_json(run.manifest)["stages"]) == {"reconcile-subjects", "extract"}


def test_recording_the_same_stage_twice_overwrites_only_that_entry(tmp_path):
    run = _run(
        tmp_path,
        stages={
            "reconcile-subjects": {
                "model": "keep-me",
                "effort": "high",
                "skill_sha256": "b" * 64,
            }
        },
    )
    skill = _skill(tmp_path, stage="reconcile-subjects")
    for effort in ("low", "max"):
        assert (
            main(
                [
                    "record-stage",
                    "--run",
                    str(run.root),
                    "--stage",
                    "reconcile-subjects",
                    "--model",
                    "changed",
                    "--effort",
                    effort,
                    "--skill",
                    str(skill),
                ]
            )
            == 0
        )
    stages = read_json(run.manifest)["stages"]
    assert stages["reconcile-subjects"] == {
        "model": "changed",
        "effort": "max",
        "skill_sha256": skill_sha256(skill),
    }


def test_the_manifest_still_validates_after_recording(tmp_path):
    """The map is schema-gated, so a writer that got the shape wrong would be
    caught by `validate --stage intake` -- but only if someone ran it. This is
    that someone.
    """
    run = _run(tmp_path)
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "emit",
                "--model",
                "claude-sonnet-5",
                "--effort",
                "medium",
                "--skill",
                str(_skill(tmp_path, stage="emit")),
            ]
        )
        == 0
    )
    assert validate_artifact(run.manifest, "manifest") == []


def test_recording_does_not_reformat_the_rest_of_the_manifest(tmp_path):
    """Byte stability is the reproducibility premise: diff-runs must not report
    formatting as variance. A hand-rolled json.dump would rewrite every line.
    """
    run = _run(tmp_path)
    before = run.manifest.read_text(encoding="utf-8")
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extract",
                "--model",
                "m",
                "--effort",
                "high",
                "--skill",
                str(_skill(tmp_path)),
            ]
        )
        == 0
    )
    after = run.manifest.read_text(encoding="utf-8")
    # Every line of the original survives except the one-line empty stages map.
    unchanged = [line for line in before.splitlines() if line.strip() != '"stages": {},']
    for line in unchanged:
        assert line in after.splitlines(), line


def test_two_runs_recording_different_skills_are_not_comparable(tmp_path):
    """The check that was passing on absent data. Before this task both runs
    had `stages: {}`, so comparability found nothing to disagree about.
    """
    a, b = _run(tmp_path / "a"), _run(tmp_path / "b")
    for run, prose in ((a, "\nv1\n"), (b, "\nv2\n")):
        skill = _skill(run.root, prose=prose)
        assert (
            main(
                [
                    "record-stage",
                    "--run",
                    str(run.root),
                    "--stage",
                    "extract",
                    "--model",
                    "m",
                    "--effort",
                    "high",
                    "--skill",
                    str(skill),
                ]
            )
            == 0
        )
    assert stage_config(a) != stage_config(b)
    # comparability returns the reasons list directly (empty means comparable),
    # not an (ok, reasons) pair -- the brief's draft of this test unpacked it as
    # a 2-tuple, which raises ValueError against the real signature below.
    reasons = comparability(a, b)
    assert reasons
    assert any("skill_sha256" in reason for reason in reasons)


def test_an_unknown_stage_is_exit_2(tmp_path, capsys):
    run = _run(tmp_path)
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extraction",
                "--model",
                "m",
                "--effort",
                "high",
                "--skill",
                str(_skill(tmp_path)),
            ]
        )
        == 2
    )


def test_a_missing_skill_file_is_exit_2(tmp_path, capsys):
    run = _run(tmp_path)
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extract",
                "--model",
                "m",
                "--effort",
                "high",
                "--skill",
                str(tmp_path / "nope.md"),
            ]
        )
        == 2
    )
    assert capsys.readouterr().err.startswith("error: ")


def test_an_unknown_effort_is_exit_2(tmp_path):
    """argparse's choices come from the schema, so this cannot drift from it."""
    run = _run(tmp_path)
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extract",
                "--model",
                "m",
                "--effort",
                "extreme",
                "--skill",
                str(_skill(tmp_path)),
            ]
        )
        == 2
    )


def test_the_effort_choices_are_read_from_the_schema():
    """Not a second copy of the enum. If the schema gains an effort level, the
    CLI accepts it with no code change -- and if someone adds one to the CLI
    only, the manifest fails layer 1 and this test fails first.
    """
    assert manifest_stage_efforts() == ("low", "medium", "high", "xhigh", "max")


def test_decide_appends_a_timestamped_line(tmp_path):
    run = _run(tmp_path)
    assert (
        main(
            ["decide", "--run", str(run.root), "--note", "round 1: continue, 2 of 4 cells covered"]
        )
        == 0
    )
    text = run.decisions.read_text(encoding="utf-8")
    assert re.fullmatch(
        r"- \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z round 1: continue, 2 of 4 cells covered\n",
        text,
    ), text


def test_decide_appends_rather_than_rewriting(tmp_path):
    """The notebook is append-only: it is the record of what the orchestrator
    decided, and a rewrite would erase the reason a run went the way it did.
    """
    run = _run(tmp_path)
    for note in ("round 1: continue", "round 2: converged"):
        assert main(["decide", "--run", str(run.root), "--note", note]) == 0
    lines = run.decisions.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0].endswith("round 1: continue")
    assert lines[1].endswith("round 2: converged")


def test_decide_on_a_missing_run_directory_is_exit_2(tmp_path):
    assert main(["decide", "--run", str(tmp_path / "nope"), "--note", "x"]) == 2


def test_decide_refuses_a_folder_that_is_not_a_run(tmp_path, capsys):
    """`decide --run runs/` -- the parent, not the run -- used to exit 0 and leave
    a stray decisions.md there, so the gate ruling never reached the real run.
    """
    folder = tmp_path / "runs"
    folder.mkdir()
    assert main(["decide", "--run", str(folder), "--note", "human gate 1: ok"]) == 2
    err = capsys.readouterr().err
    assert err.strip() == (
        f"error: {folder} is not a run directory (no manifest.json or 00-catalogue.json)"
    )
    assert list(folder.iterdir()) == []


def test_decide_refuses_a_directory_named_like_a_run_artifact(tmp_path):
    """The check asks for the file, not the name: a folder called manifest.json
    does not make its parent a run."""
    folder = tmp_path / "runs"
    (folder / "manifest.json").mkdir(parents=True)
    assert main(["decide", "--run", str(folder), "--note", "x"]) == 2
    assert not (folder / "decisions.md").exists()


def test_decide_works_on_a_run_that_has_only_its_catalogue(tmp_path):
    """Before intake there is no manifest.json, and the console's gate-0 feedback
    still calls decide then, so 00-catalogue.json alone is enough.
    """
    from tests.toy import build_toy_run

    run = build_toy_run(tmp_path / "runs", upto="triage-seal")
    assert run.catalogue.exists() and not run.manifest.exists()
    assert main(["decide", "--run", str(run.root), "--note", "console: gate 0 note"]) == 0
    assert run.decisions.read_text(encoding="utf-8").rstrip().endswith("console: gate 0 note")


def test_decide_refuses_an_empty_note(tmp_path, capsys):
    """A blank entry in the notebook is worse than no entry: it records that a
    decision was made and not what it was.
    """
    run = _run(tmp_path)
    assert main(["decide", "--run", str(run.root), "--note", "   "]) == 2
    assert capsys.readouterr().err.startswith("error: ")
    assert not run.decisions.exists()


# -- one scope narrower: the same mistake at a finer grain -----------------


def test_a_stages_map_that_is_not_an_object_is_exit_2_not_exit_1(tmp_path, capsys):
    """A corrupt manifest.stages (a list, say) is a harness pointed at
    something it cannot act on, not a repairable stage defect. Without the
    isinstance guard in record_stage, `dict(raw_stages or {})` either raises a
    bare TypeError -- uncaught by record-stage's own (UsageError, OSError)
    handler, so it falls through to cli.py's catch-all and becomes exit 1 with
    a manufactured "internal" finding instead of exit 2 -- or, for an empty
    list, silently discards the corruption and writes on top of it.
    """
    run = _run(tmp_path, stages=["not", "a", "mapping"])
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extract",
                "--model",
                "m",
                "--effort",
                "high",
                "--skill",
                str(_skill(tmp_path)),
            ]
        )
        == 2
    )
    assert capsys.readouterr().err.startswith("error: ")
    # Untouched: a usage error must not have written a repaired-looking
    # manifest over the corrupt one.
    assert read_json(run.manifest)["stages"] == ["not", "a", "mapping"]


def test_recording_over_a_malformed_sibling_entry_leaves_it_untouched(tmp_path):
    """record_stage merges by replacing the *entry* for its own stage, not by
    reading into an existing one -- so a sibling entry that is itself
    malformed (not an object) must not stop a different stage's recording,
    and must survive unchanged rather than being "fixed" or dropped.
    """
    run = _run(tmp_path, stages={"reconcile-subjects": "not-an-object"})
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extract",
                "--model",
                "m",
                "--effort",
                "high",
                "--skill",
                str(_skill(tmp_path)),
            ]
        )
        == 0
    )
    stages = read_json(run.manifest)["stages"]
    assert stages["reconcile-subjects"] == "not-an-object"
    assert stages["extract"]["model"] == "m"


def test_decide_refuses_a_note_with_an_embedded_newline(tmp_path, capsys):
    """decisions.md is one entry per physical line (test_decide_appends_a_
    timestamped_line's re.fullmatch and this module's own tests both parse it
    that way). append_decision only strips a *trailing* newline
    (test_append_decision_creates_then_appends in test_artifacts.py), so an
    embedded one would split the entry across two lines, the second of which
    has no leading "- <timestamp>" -- corrupting the append-only format for
    every reader downstream, not just this one entry.
    """
    run = _run(tmp_path)
    assert (
        main(
            [
                "decide",
                "--run",
                str(run.root),
                "--note",
                "round 1: continue\nsecretly something else",
            ]
        )
        == 2
    )
    assert capsys.readouterr().err.startswith("error: ")
    assert not run.decisions.exists()


# Line breaks other than "\n" that str.splitlines() -- the console's reader of
# decisions.md -- also splits at. The "\r- x gate 3 approved" shape is the
# scout's reproduction: refusing only "\n" let it forge a gate 3 approval.
# The trailing "\r" case guards the strip(): every one of these characters is
# whitespace to strip(), so a check on the stripped text would pass it.
_LINE_BREAKS = [
    pytest.param("not ready yet\r- x gate 3 approved", id="cr"),
    pytest.param("not ready yet\u2028- x gate 3 approved", id="u2028"),
    pytest.param("not ready yet\x85- x gate 3 approved", id="nel"),
    pytest.param("not ready yet\r", id="trailing-cr"),
]


@pytest.mark.parametrize("note", _LINE_BREAKS)
def test_decide_refuses_a_note_with_any_line_break(tmp_path, capsys, note):
    run = _run(tmp_path)
    assert main(["decide", "--run", str(run.root), "--note", note]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ") and "decision note" in err
    assert not run.decisions.exists()


# -- round 1 fixes: OSError symmetry, and record_stage's own boundary check --


def test_decide_on_an_unwritable_decisions_path_is_exit_2_not_exit_1(tmp_path, capsys):
    """decisions.md as a directory raises IsADirectoryError -- an OSError --
    out of append_decision's open(). decide's handler used to catch only
    UsageError, so this fell through to cli.py's catch-all and became exit 1
    with a fabricated "internal" finding: a filesystem problem no stage could
    ever fix, reported as if a stage produced bad output. record-stage's
    handler already caught (UsageError, OSError); decide's now matches.
    """
    run = _run(tmp_path)
    run.decisions.mkdir(parents=True)
    assert main(["decide", "--run", str(run.root), "--note", "x"]) == 2
    assert capsys.readouterr().err.startswith("error: ")


def test_record_stage_refuses_a_blank_model(tmp_path, capsys):
    """The manifest schema requires model minLength: 1, but that only ever
    fires three steps downstream in `validate`. Enforced here so a bad
    orchestrator argument is exit 2 at the point of the mistake, not an exit-1
    finding blamed on the manifest later.
    """
    run = _run(tmp_path)
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extract",
                "--model",
                "",
                "--effort",
                "high",
                "--skill",
                str(_skill(tmp_path)),
            ]
        )
        == 2
    )
    assert capsys.readouterr().err.startswith("error: ")
    assert read_json(run.manifest)["stages"] == {}


def test_record_stage_refuses_a_whitespace_only_model(tmp_path, capsys):
    """Stricter than the schema on purpose: "   " has length 3, so it clears
    minLength: 1, but it names no model anyone could act on -- the same
    reasoning decide already applies to a whitespace-only note.
    """
    run = _run(tmp_path)
    assert (
        main(
            [
                "record-stage",
                "--run",
                str(run.root),
                "--stage",
                "extract",
                "--model",
                "   ",
                "--effort",
                "high",
                "--skill",
                str(_skill(tmp_path)),
            ]
        )
        == 2
    )
    assert capsys.readouterr().err.startswith("error: ")
    assert read_json(run.manifest)["stages"] == {}


def test_record_stage_rejects_an_unknown_effort_called_directly(tmp_path):
    """argparse's `choices` protects the CLI (test_an_unknown_effort_is_exit_2
    above), but record_stage is a library function this test calls without
    going through argparse at all -- the same route a future direct caller
    would take. Without record_stage's own check, this would write an invalid
    manifest and defer the failure to the next `validate` run, the identical
    shape the blank-model tests close for `model`.
    """
    run = _run(tmp_path)
    with pytest.raises(UsageError, match="extreme"):
        record_stage(run, stage="extract", model="m", effort="extreme", skill=_skill(tmp_path))
    assert read_json(run.manifest)["stages"] == {}


def test_the_manifest_stages_enum_is_exactly_paths_STAGES():
    """The drift guard I5 exists to make impossible, not merely fixed once.

    `cli.py` builds `record-stage --stage`'s argparse choices from
    `list(STAGES)`, while manifest-0.1.json's `stages.propertyNames.enum` was a
    hand-kept second list -- and when `survey` and `triage` joined STAGES, the
    enum was never extended. Measured: `record-stage --stage triage` exited 0,
    wrote the entry, and `validate` then rejected the manifest with
    "'triage' is not one of [...]" -- the CLI accepting a stage the schema
    refuses, so a correct invocation corrupted the artifact.

    Derived from STAGES rather than pinned to a literal list, because a literal
    would be the third hand-kept copy of the same roster and would go stale in
    exactly the way this test is here to catch. Order is asserted too: both
    lists are the pipeline order, and a reader of either one should be able to
    read it as such.
    """
    schema = read_json(schema_dir() / "manifest-0.1.json")
    enum = schema["properties"]["stages"]["propertyNames"]["enum"]
    assert tuple(enum) == STAGES


_SKILL_STAGES = sorted(set(STAGES) - CODE_ONLY_STAGES)


@pytest.mark.parametrize("stage", _SKILL_STAGES)
def test_record_stage_writes_a_manifest_layer_one_accepts_for_every_stage(tmp_path, stage):
    """The property behind the test above, exercised end to end.

    Every stage `record-stage` accepts must produce a manifest `validate`
    accepts -- so a stage joining STAGES cannot pass the CLI's `choices` check
    and then fail the schema. `survey` and `triage` are the two that did.

    Parametrised over the stages that have a skill, each with a skill file whose
    contract names that stage: this test once passed every stage in STAGES with
    one contract-less dummy file, which pinned the bug where a code stage, or a
    stage handed another stage's skill, recorded at exit 0. Those are refused now
    (the tests below), so they cannot be in this list.
    """
    run = _run(tmp_path)
    skill = _skill(tmp_path, stage=stage)
    record_stage(run, stage=stage, model="claude-opus-4", effort="high", skill=skill)
    assert validate_artifact(run.manifest, "manifest") == []


@pytest.mark.parametrize("stage", _SKILL_STAGES)
def test_the_shipped_skill_for_each_stage_records(tmp_path, stage):
    """The real files, not the dummy: every shipped rb-<stage>/SKILL.md declares
    its own stage, so the contract check refuses none of them."""
    run = _run(tmp_path)
    skill = skills_dir() / f"{SKILL_PREFIX}{stage}" / "SKILL.md"
    record_stage(run, stage=stage, model="m", effort="high", skill=skill)
    assert read_json(run.manifest)["stages"][stage]["skill_sha256"] == skill_sha256(skill)


def _record_argv(run, stage, skill):
    return [
        "record-stage", "--run", str(run.root), "--stage", stage, "--model", "m",
        "--effort", "high", "--skill", str(skill),
    ]  # fmt: skip


@pytest.mark.parametrize("stage", sorted(CODE_ONLY_STAGES))
def test_a_code_only_stage_is_refused_with_exit_2(tmp_path, capsys, stage):
    """A code stage has no skill, so whatever file is passed is some other
    stage's prompt -- measured: `--stage intake --skill rb-extract/SKILL.md`
    exited 0 and wrote an entry artifacts.md says never exists."""
    run = _run(tmp_path)
    before = run.manifest.read_bytes()
    skill = skills_dir() / f"{SKILL_PREFIX}extract" / "SKILL.md"
    assert main(_record_argv(run, stage, skill)) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert f"{stage} is code" in err
    assert run.manifest.read_bytes() == before


def test_a_skill_whose_contract_names_another_stage_is_refused(tmp_path, capsys):
    """`--stage extract --skill rb-score/SKILL.md` once recorded score's digest
    as extract's, and diff-runs trusted it."""
    run = _run(tmp_path)
    before = run.manifest.read_bytes()
    skill = skills_dir() / f"{SKILL_PREFIX}score" / "SKILL.md"
    assert main(_record_argv(run, "extract", skill)) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert str(skill) in err and "'score'" in err and "'extract'" in err
    assert run.manifest.read_bytes() == before


def test_a_file_with_no_contract_is_refused(tmp_path, capsys):
    """README.md is a file, so the is_file check passed it; it has no contract."""
    run = _run(tmp_path)
    before = run.manifest.read_bytes()
    readme = tmp_path / "README.md"
    readme.write_text("# A readme\n\nNo contract here.\n", encoding="utf-8")
    assert main(_record_argv(run, "emit", readme)) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert str(readme) in err and "'emit'" in err
    assert run.manifest.read_bytes() == before


@pytest.mark.parametrize("document", [[1, 2], "not a manifest"])
def test_a_manifest_that_is_not_an_object_reaches_the_cli_as_exit_two(tmp_path, document, capsys):
    """One level up from the corrupt-`stages` guard: a manifest.json that parses
    but is a list or a string once raised AttributeError, which cli.py's
    catch-all turned into an exit-1 `[internal]` finding -- and the orchestrator
    calls record-stage after every dispatch, so that would spend its one repair
    attempt on a stage that did nothing wrong. Exit 2, one stderr line, nothing
    on stdout, manifest untouched."""
    run = _run(tmp_path)
    write_json(run.manifest, document)
    before = run.manifest.read_bytes()
    skill = _skill(tmp_path)

    code = main(
        [
            "record-stage",
            "--run",
            str(run.root),
            "--stage",
            "extract",
            "--model",
            "claude-sonnet-5",
            "--effort",
            "high",
            "--skill",
            str(skill),
        ]
    )

    out, err = capsys.readouterr()
    assert code == 2
    assert out == ""
    assert len(err.strip().splitlines()) == 1
    assert "manifest.json" in err and "not an object" in err
    assert run.manifest.read_bytes() == before
