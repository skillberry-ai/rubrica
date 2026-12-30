import json
import os
import shutil
import sys
from pathlib import Path

import pytest

import rubrica.cli
import rubrica.validate
from rubrica import survey
from rubrica.artifacts import read_json, write_json
from rubrica.cli import main, subcommand_names
from rubrica.paths import RunPaths
from tests.builders import (
    MINIMAL_INPUT_BYTES,
    MINIMAL_INPUT_NAME,
    minimal_claims,
    minimal_gold,
    minimal_manifest,
    minimal_scenarios,
    minimal_world_model,
)
from tests.toy import build_toy_run
from tests.unit.test_refs_states import build_state
from tests.unit.test_smoke_subprocess import COMPETENT, TOOLLESS


def _seeded_run(tmp_path):
    # A manifest and the input it names, not just claims and a world model: every
    # --run subcommand now refuses a folder holding neither manifest.json nor
    # 00-catalogue.json as "not a run" (exit 2), so a seeded run has to be one.
    run = RunPaths(tmp_path / "runs" / "run-1")
    write_json(run.manifest, minimal_manifest())
    run.input_file(MINIMAL_INPUT_NAME).parent.mkdir(parents=True, exist_ok=True)
    run.input_file(MINIMAL_INPUT_NAME).write_bytes(MINIMAL_INPUT_BYTES)
    write_json(run.claims("aap2-api"), minimal_claims())
    write_json(run.world_model, minimal_world_model())
    return run


def test_no_subcommand_is_a_usage_error(capsys):
    assert main([]) == 2


def test_unknown_subcommand_is_a_usage_error():
    assert main(["frobnicate"]) == 2


def test_top_level_help_exits_clean(capsys):
    """--help is not a misconfigured harness.

    argparse raises SystemExit(0) here and SystemExit(2) for a real usage
    error; the orchestrator branches on the difference.
    """
    assert main(["--help"]) == 0
    assert "usage: rubrica" in capsys.readouterr().out


def test_subcommand_help_exits_clean(capsys):
    assert main(["validate", "--help"]) == 0
    assert "--stage" in capsys.readouterr().out


def test_bad_stage_choice_is_still_a_usage_error(tmp_path):
    """The SystemExit(2) path argparse takes for an invalid --choice."""
    run = _seeded_run(tmp_path)
    assert main(["validate", "--run", str(run.root), "--stage", "not-a-stage"]) == 2


def test_a_missing_required_argument_is_still_a_usage_error():
    assert main(["validate"]) == 2


def test_validate_a_clean_stage_exits_zero(tmp_path, capsys):
    run = _seeded_run(tmp_path)
    assert main(["validate", "--run", str(run.root), "--stage", "reconcile-seal"]) == 0
    assert capsys.readouterr().out.strip() == ""


def test_validate_a_failing_stage_exits_one_and_prints_findings(tmp_path, capsys):
    run = _seeded_run(tmp_path)
    write_json(run.world_model, minimal_world_model(schema_version="0.9"))
    assert main(["validate", "--run", str(run.root), "--stage", "reconcile-seal"]) == 1
    assert "[schema]" in capsys.readouterr().out


def test_validate_an_unknown_stage_is_a_usage_error(tmp_path):
    run = _seeded_run(tmp_path)
    assert main(["validate", "--run", str(run.root), "--stage", "reconsile"]) == 2


def test_validate_a_missing_run_directory_is_a_usage_error(tmp_path):
    assert main(["validate", "--run", str(tmp_path / "absent"), "--stage", "reconcile-seal"]) == 2


def test_check_refs_on_a_clean_run_exits_zero(tmp_path, capsys):
    run = _seeded_run(tmp_path)
    assert main(["check-refs", "--run", str(run.root)]) == 0
    assert capsys.readouterr().out.strip() == ""


def test_check_refs_prints_findings_and_exits_one(tmp_path, capsys):
    run = _seeded_run(tmp_path)
    world = minimal_world_model()
    world["denominator"]["goals"] = 7
    write_json(run.world_model, world)
    assert main(["check-refs", "--run", str(run.root)]) == 1
    assert "[refs]" in capsys.readouterr().out


def test_an_unsafe_instance_directory_exits_one_not_two(tmp_path, capsys):
    """A badly-named directory is a repairable stage defect, not a bad harness.

    Exit 1 buys the orchestrator its one repair attempt with the finding in
    hand; exit 2 would tell it to halt.
    """
    run = _seeded_run(tmp_path)
    write_json(run.scenarios, minimal_scenarios())
    (run.instances_dir / "scn 001").mkdir(parents=True, exist_ok=True)
    assert main(["check-refs", "--run", str(run.root)]) == 1
    assert "scn 001" in capsys.readouterr().out


def test_a_non_numeric_coverage_pct_exits_one_not_two(tmp_path, capsys):
    """A repairable score-stage defect must never be reported as a bad harness.

    `float("half")` raised ValueError out of _check_matrix_arithmetic, and the
    bare ValueError in cli.py's catch tuple -- there for intake's own usage
    checks -- turned it into exit 2, telling the orchestrator to halt when one
    repair would have cleared it.
    """
    from tests.builders import minimal_coverage

    run = _seeded_run(tmp_path)
    write_json(run.scenarios, minimal_scenarios())
    coverage = minimal_coverage()
    coverage["capability_matrix"]["pct"] = "half"
    write_json(run.coverage_latest, coverage)

    assert main(["check-refs", "--run", str(run.root)]) == 1
    out = capsys.readouterr().out
    assert "/capability_matrix/pct" in out
    assert "'half'" in out


def test_an_unexpected_exception_exits_one_with_a_finding_on_stdout(tmp_path, capsys, monkeypatch):
    """A 1 with an empty stdout makes the orchestrator retry blind.

    The check-refs sweep (T-244, T-249, T-250) made every checker guard its
    inputs, so no artifact can drive a KeyError out any more -- a manifest with
    no `limits`, the case this test used to write, is now an ordinary finding.
    What is checked here is cli.py's catch-all, so the KeyError is raised inside
    a real checker, where a future unguarded read would raise it: the line must
    still name the run and the exception rather than leave a bare exit code.
    """
    from rubrica import refs

    run = _seeded_run(tmp_path)

    def explode(_run):
        raise KeyError("limits")

    monkeypatch.setattr(refs, "check_limits", explode)

    assert main(["check-refs", "--run", str(run.root)]) == 1
    captured = capsys.readouterr()
    assert "[internal]" in captured.out
    assert "KeyError" in captured.out
    assert "validate" in captured.out, "the line must say what to run next"
    assert str(run.root) in captured.out
    assert "Traceback" not in captured.out, "the traceback belongs on stderr"
    assert "Traceback" in captured.err


def test_an_emit_over_a_malformed_oracle_exits_one_with_a_finding(tmp_path, capsys):
    """The same, through emit, which holds the most direct indexing in the project."""
    from tests.builders import minimal_expected, minimal_seed, minimal_verdict, minimal_world_model

    run = _seeded_run(tmp_path)
    write_json(run.world_model, minimal_world_model())
    write_json(run.scenarios, minimal_scenarios())
    write_json(run.seed("scn-001"), minimal_seed())
    expected = minimal_expected()
    del expected["completion"]
    write_json(run.expected("scn-001"), expected)
    write_json(run.verdict("scn-001"), minimal_verdict())

    assert main(["emit", "--run", str(run.root)]) == 1
    out = capsys.readouterr().out
    assert "[internal]" in out
    assert "KeyError" in out


def test_an_escaping_unsafe_segment_exits_one_not_two(tmp_path, capsys, monkeypatch):
    """UnsafeSegment is a ValueError subclass, so the bare catch tuple hid it too.

    Every id-joining call site in the project now derives its ids from a
    safe-segment-filtered listing, so no artifact can currently drive
    UnsafeSegment out to the CLI -- writing a run directory that provokes one
    would be a test whose values never reach the behaviour its name claims. The
    check is that cli.py's *mapping* is right, so the exception is raised where
    a future unhardened call site would raise it: exit 1 with a line, not the
    exit 2 that tells the orchestrator the harness is broken.
    """
    from rubrica import refs
    from rubrica.paths import UnsafeSegment

    run = _seeded_run(tmp_path)

    def explode(_run):
        raise UnsafeSegment("unsafe path segment: '../escape'")

    monkeypatch.setattr(refs, "check_all", explode)

    assert main(["check-refs", "--run", str(run.root)]) == 1
    out = capsys.readouterr().out
    assert "[internal]" in out
    assert "UnsafeSegment" in out
    assert "../escape" in out, "exit 1 must never mean 'no information'"


def test_dedupe_candidates_emits_json_on_stdout(tmp_path, capsys):
    run = _seeded_run(tmp_path)
    payload = minimal_scenarios()
    second = dict(payload["scenarios"][0])
    second["id"] = "scn-002"
    payload["scenarios"].append(second)
    write_json(run.scenarios, payload)
    assert main(["dedupe-candidates", "--run", str(run.root)]) == 0
    emitted = json.loads(capsys.readouterr().out)
    assert emitted == [
        {
            "a": "scn-001",
            "b": "scn-002",
            "shared_cells": ["cell:cap-find-jobs/oc-success"],
            "identical_cells": True,
        }
    ]


def test_dedupe_candidates_without_scenarios_is_a_usage_error(tmp_path):
    run = _seeded_run(tmp_path)
    assert main(["dedupe-candidates", "--run", str(run.root)]) == 2


def test_intake_creates_a_run_and_prints_its_path(tmp_path, capsys):
    source = tmp_path / "api.json"
    source.write_text('{"tools": []}', encoding="utf-8")
    code = main(
        [
            "intake",
            "--input",
            str(source),
            "--runs-dir",
            str(tmp_path / "runs"),
            "--target-name",
            "aap2",
            "--target-interface",
            "mcp",
            "--max-rounds",
            "2",
            "--max-scenarios",
            "8",
        ]
    )
    assert code == 0
    printed = capsys.readouterr().out.strip()
    assert (tmp_path / "runs") == Path(printed).parent
    assert (Path(printed) / "manifest.json").is_file()


def test_intake_with_a_missing_input_is_a_usage_error(tmp_path):
    code = main(
        [
            "intake",
            "--input",
            str(tmp_path / "absent.json"),
            "--runs-dir",
            str(tmp_path / "runs"),
            "--target-name",
            "aap2",
            "--target-interface",
            "mcp",
        ]
    )
    assert code == 2


@pytest.mark.parametrize(
    "flag,value",
    [
        ("--target-name", ""),
        ("--target-interface", "   "),
        ("--max-rounds", "0"),
        ("--max-scenarios", "0"),
    ],
)
def test_intake_refuses_to_mint_a_run_the_intake_gate_would_fail(tmp_path, capsys, flag, value):
    """Exit 2 and an empty runs directory, where it used to be exit 0 and a run.

    Each of these violates manifest-0.1.json (minLength 1 on the target strings,
    minimum 1 on the limits), so the run intake minted failed `validate --stage
    intake` immediately -- a finding against an artifact intake wrote itself, so
    no repair prompt could ever clear it. Checked at the CLI as well as in
    intake() because this is the surface a person actually mistypes.
    """
    source = tmp_path / "api.json"
    source.write_text('{"tools": []}', encoding="utf-8")
    arguments = {
        "--input": str(source),
        "--runs-dir": str(tmp_path / "runs"),
        "--target-name": "aap2",
        "--target-interface": "mcp",
        flag: value,
    }
    argv = ["intake"]
    for name, argument in arguments.items():
        argv += [name, argument]
    code = main(argv)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out.strip() == "", "a refused intake must not print a run directory"
    assert captured.err.startswith("error: ")
    assert not (tmp_path / "runs").exists(), "a refused intake must mint nothing"


@pytest.mark.parametrize("flag", ["--target-name", "--target-interface"])
def test_intake_refuses_a_target_string_that_is_not_utf8(tmp_path, capsys, flag):
    """Exit 2 naming the flag, and no run folder, where it was exit 1 and half a run.

    Measured before the guard: `--target-name "$(printf 'caf\\xe9')"` reached
    write_json(manifest) as the lone surrogate 'caf\\udce9', raised
    UnicodeEncodeError there, and left the run with 00-inputs/ copied and no
    manifest.json -- exit 1 with empty stdout, which breaks both exit-code rules.
    """
    runs_dir = tmp_path / "runs"
    arguments = {
        "--input": str(Path("tests/fixtures/toy/api.json")),
        "--runs-dir": str(runs_dir),
        "--target-name": "aap2",
        "--target-interface": "http",
        flag: "caf\udce9",
    }
    argv = ["intake"]
    for name, argument in arguments.items():
        argv += [name, argument]
    code = main(argv)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out.strip() == ""
    assert flag in captured.err
    assert not runs_dir.exists() or not any(runs_dir.iterdir()), "nothing may be minted"


def test_intake_into_an_unwritable_runs_dir_is_still_a_usage_error(tmp_path, capsys):
    """The unreadable-input path beside the UTF-8 guard keeps its exit 2."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    runs_dir.chmod(0o555)
    try:
        code = main(
            [
                "intake",
                "--input",
                str(Path("tests/fixtures/toy/api.json")),
                "--runs-dir",
                str(runs_dir),
                "--target-name",
                "aap2",
                "--target-interface",
                "http",
            ]
        )
    finally:
        runs_dir.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out.strip() == ""
    assert captured.err.startswith("error: ")


def test_intake_defaults_the_first_slice_limits(tmp_path, capsys):
    from rubrica.artifacts import read_json

    source = tmp_path / "api.json"
    source.write_text('{"tools": []}', encoding="utf-8")
    main(
        [
            "intake",
            "--input",
            str(source),
            "--runs-dir",
            str(tmp_path / "runs"),
            "--target-name",
            "aap2",
            "--target-interface",
            "mcp",
        ]
    )
    printed = capsys.readouterr().out.strip()
    manifest = read_json(Path(printed) / "manifest.json")
    assert manifest["limits"] == {"max_rounds": 2, "max_scenarios": 128}


def test_the_scenario_default_is_a_ceiling_not_an_estimate():
    """128 is a blast-radius guard, not a suite size.

    refs.check_scenarios already reports a finding above max_scenarios and
    rb-propose already refuses at it, so the parameter was always a guard --
    a default of 8 just made it bind in normal operation, which is why the
    parsec run (docs/.../2026-08-13-parsec-full-run-design.md §10, error 4)
    had to raise it by hand and had the hand-raise read as a defect.
    """
    parser = rubrica.cli._build_parser()
    args = parser.parse_args(
        [
            "intake",
            "--input",
            "x",
            "--runs-dir",
            "r",
            "--target-name",
            "t",
            "--target-interface",
            "i",
        ]
    )
    # The parser itself now leaves this None rather than defaulting to 128:
    # main() needs to tell "not on argv" apart from "given its old default"
    # so it can refuse either one alongside --run, and substitutes 128 itself
    # once that distinction is no longer needed -- pinned end to end by
    # test_intake_defaults_the_first_slice_limits, which reads it back out of
    # the manifest main() writes.
    assert args.max_scenarios is None
    # Deliberately no schema maximum: a human who types 300 has asked for it.
    # The default protects the autonomous run that sets nothing.
    schema = json.loads(
        (rubrica.validate.schema_dir() / "manifest-0.1.json").read_text(encoding="utf-8")
    )
    limits = schema["properties"]["limits"]
    assert "maximum" not in limits["properties"]["max_scenarios"]


def _write_roster(tmp_path, weak_is_competent=False):
    """An agents.json whose three commands are scripted stand-ins, not models.

    weak_is_competent hands the weak baseline the same script as the oracle, so
    a degenerate suite (a tool-less agent is not required to pass it) can be
    provoked on demand.
    """
    weak_script = tmp_path / "weak.py"
    weak_script.write_text(COMPETENT if weak_is_competent else TOOLLESS, encoding="utf-8")
    under_script = tmp_path / "under.py"
    under_script.write_text(COMPETENT, encoding="utf-8")
    oracle_script = tmp_path / "oracle.py"
    oracle_script.write_text(COMPETENT, encoding="utf-8")

    roster = tmp_path / "agents.json"
    write_json(
        roster,
        {
            "schema_version": "0.1",
            "agents": [
                {
                    "role": "weak_baseline",
                    "model": "model-weak",
                    "command": [sys.executable, str(weak_script)],
                },
                {
                    "role": "under_test",
                    "model": "model-under",
                    "command": [sys.executable, str(under_script)],
                },
                {
                    "role": "oracle",
                    "model": "model-oracle",
                    "command": [sys.executable, str(oracle_script)],
                },
            ],
        },
    )
    return roster


def test_smoke_exits_zero_on_a_healthy_suite(tmp_path, capsys):
    run = build_state(tmp_path / "run", "emit")
    roster = _write_roster(tmp_path)
    code = main(["smoke", "--run", str(run.root), "--agents", str(roster)])
    assert code == 0
    assert str(run.report) in capsys.readouterr().out


def test_smoke_exits_two_on_an_unusable_roster(tmp_path, capsys):
    run = build_state(tmp_path / "run", "emit")
    assert main(["smoke", "--run", str(run.root), "--agents", str(tmp_path / "nope.json")]) == 2
    assert "unusable agent roster" in capsys.readouterr().err


def test_smoke_exits_one_with_findings_on_a_degenerate_suite(tmp_path, capsys):
    run = build_state(tmp_path / "run", "emit")
    roster = _write_roster(tmp_path, weak_is_competent=True)
    assert main(["smoke", "--run", str(run.root), "--agents", str(roster)]) == 1
    out = capsys.readouterr().out
    assert "[smoke]" in out and "not testing anything" in out


def test_smoke_exits_two_when_the_directory_has_no_manifest(tmp_path, capsys):
    """A directory without a manifest is not a run, and no stage repair makes one."""
    run = build_state(tmp_path / "run", "emit")
    run.manifest.unlink()
    roster = _write_roster(tmp_path)
    assert main(["smoke", "--run", str(run.root), "--agents", str(roster)]) == 2


def _write_gold(tmp_path, payload=None):
    path = tmp_path / "gold.json"
    write_json(path, payload if payload is not None else minimal_gold())
    return path


def test_compare_gold_prints_only_the_path_it_wrote_on_stdout(tmp_path, capsys):
    """stdout is the findings channel, so prose must not share it.

    Exit 1 means finding lines on stdout, one per line. A 25-line markdown
    document printed to the same stream ahead of them is indistinguishable from
    findings to the orchestrator's line parser -- the hazard diff-runs names and
    avoids. smoke prints the path to the report it wrote; so does this. The
    rendering still reaches a human, on stderr.
    """
    run = build_state(tmp_path / "run", "emit")
    gold = _write_gold(tmp_path)
    assert main(["compare-gold", "--run", str(run.root), "--gold", str(gold)]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == str(run.recall_md)
    assert "Recall and novelty" not in captured.out
    assert "Recall and novelty" in captured.err
    assert run.recall.is_file()
    assert run.recall_md.is_file()


def test_compare_gold_exits_one_on_an_unmatched_gold_task(tmp_path, capsys):
    run = build_state(tmp_path / "run", "emit")
    payload = minimal_gold()
    payload["tasks"][0]["goal_id"] = "goal-elsewhere"
    gold = _write_gold(tmp_path, payload)
    assert main(["compare-gold", "--run", str(run.root), "--gold", str(gold)]) == 1
    out = capsys.readouterr().out
    assert "[recall]" in out
    assert "bench-001" in out


def test_compare_gold_exits_two_on_a_malformed_gold_file(tmp_path, capsys):
    run = build_state(tmp_path / "run", "emit")
    payload = minimal_gold()
    payload["tasks"][0]["hop_depth"] = 99
    gold = _write_gold(tmp_path, payload)
    assert main(["compare-gold", "--run", str(run.root), "--gold", str(gold)]) == 2
    assert "unusable gold" in capsys.readouterr().err


def test_diff_runs_emits_json_on_stdout_for_two_identical_runs(tmp_path, capsys):
    run_a = build_state(tmp_path / "a", "emit")
    run_b = build_state(tmp_path / "b", "emit")
    assert main(["diff-runs", "--a", str(run_a.root), "--b", str(run_b.root)]) == 0
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report["comparable"] is True
    assert captured.err == ""


def test_diff_runs_warns_on_stderr_when_the_runs_read_different_inputs(tmp_path, capsys):
    run_a = build_state(tmp_path / "a", "emit")
    run_b = build_state(tmp_path / "b", "emit")
    manifest = json.loads(run_b.manifest.read_text(encoding="utf-8"))
    manifest["inputs"][0]["sha256"] = "f" * 64
    write_json(run_b.manifest, manifest)

    code = main(["diff-runs", "--a", str(run_a.root), "--b", str(run_b.root)])
    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["comparable"] is False
    assert "different input" in captured.err


def test_diff_runs_exits_two_on_a_nonexistent_b_directory(tmp_path):
    run_a = build_state(tmp_path / "a", "emit")
    assert main(["diff-runs", "--a", str(run_a.root), "--b", str(tmp_path / "absent")]) == 2


def test_sample_for_review_exits_zero_and_prints_the_packet_path(tmp_path, capsys):
    run = build_state(tmp_path / "run", "emit")
    assert main(["sample-for-review", "--run", str(run.root)]) == 0
    out = capsys.readouterr().out
    assert out.strip() == str(run.review_packet)
    assert run.review_sample.is_file()


def test_sample_for_review_exits_one_when_emit_has_not_run(tmp_path, capsys):
    run = build_state(tmp_path / "run", "challenge")
    assert main(["sample-for-review", "--run", str(run.root)]) == 1
    out = capsys.readouterr().out
    assert "[review]" in out
    assert "no emitted packages" in out


def test_sample_for_review_exits_two_on_a_nonexistent_run_directory(tmp_path):
    assert main(["sample-for-review", "--run", str(tmp_path / "absent")]) == 2


def test_sample_for_review_with_a_size_of_zero_is_a_usage_error_and_writes_nothing(
    tmp_path, capsys
):
    """An empty packet at exit 0 is indistinguishable from success.

    --size 0 used to overwrite an existing packet with a packet of no tasks and
    exit clean, which reads as "reviewed, nothing to say". intake validates its
    own numeric arguments as a usage error; so does this.
    """
    run = build_state(tmp_path / "run", "emit")
    assert main(["sample-for-review", "--run", str(run.root)]) == 0
    capsys.readouterr()
    first = run.review_packet.read_text()
    sample_before = run.review_sample.read_text()

    assert main(["sample-for-review", "--run", str(run.root), "--size", "0"]) == 2
    captured = capsys.readouterr()
    assert "size" in captured.err
    assert captured.out.strip() == "", "a usage error must not print a path or a finding"
    assert run.review_packet.read_text() == first, "the existing packet must be untouched"
    assert run.review_sample.read_text() == sample_before


# -- the 1-vs-2 contract, across every subcommand ----------------------------


def _argv_for(command, run, tmp_path):
    """A well-formed invocation of `command` against `run`."""
    if command == "diff-runs":
        return ["diff-runs", "--a", str(run.root), "--b", str(run.root)]
    argv = [command, "--run", str(run.root)]
    if command == "validate":
        argv += ["--stage", "reconcile-seal"]
    if command == "smoke":
        argv += ["--agents", str(_write_roster(tmp_path))]
    if command == "compare-gold":
        argv += ["--gold", str(_write_gold(tmp_path))]
    return argv


# The call each subcommand makes after its arguments are resolved, as
# (module path, attribute), so a test can force an exception out of it.
_EXPLODE_TARGETS = {
    "validate": ("rubrica.cli", "validate_stage"),
    "check-refs": ("rubrica.refs", "check_all"),
    "dedupe-candidates": ("rubrica.cli", "candidate_pairs"),
    "emit": ("rubrica.cli", "emit_run"),
    "smoke": ("rubrica.cli", "smoke_run"),
    "compare-gold": ("rubrica.cli", "compare_run"),
    "sample-for-review": ("rubrica.cli", "sample_run"),
    "diff-runs": ("rubrica.cli", "diff_runs"),
}


@pytest.mark.parametrize("command", sorted(_EXPLODE_TARGETS))
def test_every_subcommand_turns_an_unexpected_exception_into_a_finding(
    tmp_path, capsys, monkeypatch, command
):
    """main() is total, and exit 1 always carries information -- for every subcommand.

    The catch-all handler built its finding from `args.run`, and diff-runs is the
    only subcommand without one: it raised AttributeError *inside the handler*,
    giving exit 1 with zero stdout lines -- verbatim the failure mode cli.py's
    docstring says it closed -- and main() stopped returning an int at all. A
    single-subcommand test could not have caught that, so this is parametrized
    over every subcommand that routes through the handler.

    intake is excluded deliberately: it has its own block with its own catch and
    returns before this one, because it reads paths a person supplied rather than
    artifacts a stage wrote, so its failures are usage errors with no stage to
    send a finding to.
    """
    module_name, attribute = _EXPLODE_TARGETS[command]
    module = __import__(module_name, fromlist=[attribute])

    def explode(*_args, **_kwargs):
        raise RuntimeError("forced through the handler")

    monkeypatch.setattr(module, attribute, explode)

    run = build_state(tmp_path / "run", "emit")
    code = main(_argv_for(command, run, tmp_path))
    captured = capsys.readouterr()
    assert isinstance(code, int), "main must return an int, never raise"
    assert code == 1
    assert [line for line in captured.out.splitlines() if line.strip()], (
        "exit 1 must never mean 'no information'"
    )
    assert "[internal]" in captured.out
    assert "RuntimeError" in captured.out
    assert "forced through the handler" in captured.out
    assert "Traceback" in captured.err


def test_diff_runs_over_a_malformed_scenario_reports_json_at_exit_zero(tmp_path, capsys):
    """The reproduction, without monkeypatching anything.

    A scenario missing goal_id used to raise KeyError in
    stability.goal_cell_claims, which the catch-all turned into an `[internal]`
    line at exit 1. diff-runs promises a JSON report at exit 0, so the entry is
    now skipped as data: it drops out of that run's goal-cell set rather than
    being raised on, and the set sizes show what each side contributed.
    """
    run = build_state(tmp_path / "run", "emit")
    scenarios = read_json(run.scenarios)
    del scenarios["scenarios"][0]["goal_id"]
    write_json(run.scenarios, scenarios)

    code = main(["diff-runs", "--a", str(run.root), "--b", str(run.root)])
    captured = capsys.readouterr()
    assert code == 0, captured.out
    assert "[internal]" not in captured.out
    report = json.loads(captured.out)
    assert report["format"] == "rubrica-stability/1"
    assert "2_goal_cell_claims" in report["stages"]


@pytest.mark.parametrize("command", ["smoke", "compare-gold", "sample-for-review"])
def test_a_directory_that_is_not_a_run_is_a_usage_error_and_nothing_is_written(
    tmp_path, capsys, command
):
    """One empty directory, one answer from every tool that writes into a run.

    These three used to disagree: smoke read the manifest first and exited 2,
    while compare-gold and sample-for-review exited 1 -- and compare-gold left a
    measurement/recall.json behind in a directory that is not a run. No stage
    repair produces a manifest, so 2 is the honest answer and nothing belongs on
    disk.

    diff-runs is deliberately not here. It spans two runs and belongs to neither,
    so it writes nothing, reports incomparability as data in its JSON plus a
    stderr warning, and exits 0 -- comparability() already names an unreadable
    manifest as the reason.
    """
    empty = tmp_path / "not-a-run"
    empty.mkdir()
    run = RunPaths(empty)
    assert main(_argv_for(command, run, tmp_path)) == 2, capsys.readouterr().out
    assert list(empty.iterdir()) == [], "nothing may be written into a non-run"


# -- a misconfigured invocation is never a finding about the run -------------


@pytest.mark.parametrize("breakage", ["directory", "non-utf8", "mode-000"])
@pytest.mark.parametrize("flag", ["--agents", "--gold"])
def test_an_unreadable_config_file_is_a_usage_error_not_a_finding(tmp_path, capsys, flag, breakage):
    """A person wrote these files, so there is no stage to send a repair prompt to.

    read_json converts only FileNotFoundError, so a config path pointing at a
    directory, at a non-UTF-8 file, or at a file with mode 000 raised
    IsADirectoryError / UnicodeDecodeError / PermissionError out to cli.py's
    catch-all and was reported as "an artifact in this run is malformed" at exit
    1 -- sending the orchestrator to spend its one repair attempt rewriting stage
    artifacts that were fine.
    """
    if breakage == "mode-000" and os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = build_state(tmp_path / "run", "emit")
    path = tmp_path / "config-input"
    if breakage == "directory":
        path.mkdir()
    elif breakage == "non-utf8":
        path.write_bytes(b"\xff\xfe\x00\x00{}")
    else:
        path.write_text("{}", encoding="utf-8")
        path.chmod(0o000)

    command = "smoke" if flag == "--agents" else "compare-gold"
    try:
        code = main([command, "--run", str(run.root), flag, str(path)])
    finally:
        if breakage == "mode-000":
            path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out.strip() == "", "a misconfigured harness must not print findings"
    assert "unusable" in captured.err


# -- an unreadable run directory is a filesystem problem, not a stage defect -


# (directory attribute on RunPaths, argv for a subcommand that lists it).
_UNREADABLE_LISTINGS = {
    "instances-validate": ("instances_dir", ["validate", "--stage", "instantiate"]),
    "instances-emit": ("instances_dir", ["emit"]),
    "instances-check-refs": ("instances_dir", ["check-refs"]),
    "claims-validate": ("claims_dir", ["validate", "--stage", "extract"]),
    "claims-check-refs": ("claims_dir", ["check-refs"]),
    # score-seal, not score: the "coverage" kind moved onto the seal's row when
    # the loop was split, and score's own gate is 03-score/round-N.json.
    "coverage-validate": ("coverage_dir", ["validate", "--stage", "score-seal"]),
    "verdicts-validate": ("verdicts_dir", ["validate", "--stage", "challenge"]),
    "suite-validate": ("suite_dir", ["validate", "--stage", "emit"]),
    "root-validate": ("root", ["validate", "--stage", "intake"]),
    "root-check-refs": ("root", ["check-refs"]),
}


@pytest.mark.parametrize("mode", [0o000, 0o444])
@pytest.mark.parametrize("case", sorted(_UNREADABLE_LISTINGS))
def test_an_unreadable_run_directory_is_exit_2_not_a_finding(tmp_path, capsys, case, mode):
    """The last member of a family: a filesystem problem dressed as a stage defect.

    Two shapes, one cause. `Path.iterdir` and `Path.is_dir`/`is_file` raise
    PermissionError, which was not in cli.py's catch tuple, so `chmod 000` on
    04-instances produced an exit-1 `[internal]` finding advising a repair of an
    artifact that was fine. `Path.glob` does the opposite and *swallows* EACCES,
    so an unreadable 01-claims made `validate --stage extract` announce "produced
    no claims artifact" and made `check-refs` report "no such claim" against a
    correct world model -- a check reporting absence, and naming the wrong
    artifact, because its input was unreadable rather than missing.

    Both modes are exercised because they are different code paths: 0o000 fails
    the listing itself, while 0o444 lists fine and fails on stat'ing a child.
    """
    if os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    attribute, command = _UNREADABLE_LISTINGS[case]
    run = build_state(tmp_path / "run", "emit")
    target = getattr(run, attribute)
    target.chmod(mode)
    try:
        code = main([command[0], "--run", str(run.root), *command[1:]])
    finally:
        target.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out.strip() == "", "a filesystem problem must not print a finding line"
    assert captured.err.startswith("error: ")


# -- the parser itself reads the schema, and that read can fail --------------


@pytest.mark.parametrize("command", sorted(subcommand_names()))
@pytest.mark.parametrize("breakage", ["missing-dir", "moved-enum"])
def test_an_unbuildable_parser_is_exit_2_on_every_subcommand(
    tmp_path, capsys, monkeypatch, command, breakage
):
    """A schema the parser cannot read is a misconfigured harness, not a finding.

    _build_parser reads the manifest schema for record-stage's --effort choices,
    which happens on *every* invocation and before argv is parsed. The call sat
    outside main's try blocks, so an ArtifactError (schema directory absent) or a
    KeyError (the effort enum moved) escaped main entirely: exit 1 with zero
    stdout lines -- both halves of the exit-code contract broken at once -- and
    main not returning an int at all. Parametrized over every subcommand because
    the failure precedes dispatch: intake, which has its own catch and never
    reaches the shared one, was affected too.
    """
    if breakage == "missing-dir":
        monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(tmp_path / "definitely-not-here"))
    else:
        schema_dir = tmp_path / "schema"
        schema_dir.mkdir()
        schema = read_json(Path(rubrica.validate.__file__).parent / "schema" / "manifest-0.1.json")
        del schema["properties"]["stages"]["additionalProperties"]["properties"]["effort"]
        write_json(schema_dir / "manifest-0.1.json", schema)
        monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(schema_dir))

    run = build_state(tmp_path / "run", "emit")
    argv = _argv_for(command, run, tmp_path) if command in _EXPLODE_TARGETS else [command]
    code = main(argv)
    captured = capsys.readouterr()
    assert isinstance(code, int), "main must return an int, never raise"
    assert code == 2, captured.out
    assert captured.out.strip() == "", "a misconfigured harness must not print a finding line"
    assert captured.err.startswith("error: ")


def _drop_phase_def(schema: dict) -> None:
    del schema["$defs"]["phase"]


def _drop_kind_enum(schema: dict) -> None:
    del schema["$defs"]["kind"]["enum"]


@pytest.mark.parametrize(
    ("kind", "breakage"),
    [("triage", _drop_phase_def), ("catalogue", _drop_kind_enum)],
    ids=["triage-phase", "catalogue-kind"],
)
def test_an_unbuildable_parser_names_the_schema_that_failed(
    tmp_path, capsys, monkeypatch, kind, breakage
):
    """The parser reads choices from three schemas, so the error must say which.

    The hint used to always blame the manifest schema: deleting `$defs/phase`
    from triage-0.1.json printed `KeyError: 'phase'. record-stage's --effort
    choices are read from the manifest schema ...`, naming no file at all and
    pointing the reader at one that was fine. Copies the whole shipped schema
    set, so the other two reads succeed and only the broken file can fail.
    """
    shipped = Path(rubrica.validate.__file__).parent / "schema"
    schema_dir = tmp_path / "schema"
    shutil.copytree(shipped, schema_dir)
    name = rubrica.validate.ARTIFACT_SCHEMAS[kind]
    schema = read_json(schema_dir / name)
    breakage(schema)
    write_json(schema_dir / name, schema)
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(schema_dir))

    code = main(["check-skills"])
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out.strip() == "", "a misconfigured harness must not print a finding line"
    assert captured.err.startswith("error: ")
    assert name in captured.err
    manifest = rubrica.validate.ARTIFACT_SCHEMAS["manifest"]
    assert manifest not in captured.err
    assert "read from the manifest schema" not in captured.err


def test_check_skills_is_clean_on_the_shipped_skills():
    """The whole point of check-skills existing as a subcommand: the
    orchestrator runs it before a run. This is also the test that fails the
    moment a stage is added to paths.STAGES without a prompt.
    """
    assert main(["check-skills"]) == 0


def test_check_skills_reports_findings_at_exit_1_with_lines_on_stdout(tmp_path, capsys):
    """The exit-code contract: a 1 must never mean "no information"."""
    (tmp_path / "rb-extract").mkdir()
    (tmp_path / "rb-extract" / "SKILL.md").write_text(
        '---\nname: rb-extract\n---\n\n## Contract\n\n```toml\nstage = "nope"\n```\n',
        encoding="utf-8",
    )
    assert main(["check-skills", "--skills-dir", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert out.strip(), "exit 1 with an empty stdout is the failure mode the CLI closed"
    assert "[skill]" in out


def test_check_skills_on_a_missing_directory_is_exit_2(tmp_path, capsys):
    """A human-authored path nothing can repair by re-prompting."""
    assert main(["check-skills", "--skills-dir", str(tmp_path / "nope")]) == 2
    assert capsys.readouterr().err.startswith("error: ")


def test_check_skills_on_an_unparseable_skill_is_exit_2(tmp_path, capsys):
    """A SKILL.md with no contract block at all: same ruling as a malformed
    --agents roster. Contrast with the exit-1 test above, where the block parses
    and declares something wrong -- that names a line to edit, so it is a finding.
    """
    (tmp_path / "rb-extract").mkdir()
    (tmp_path / "rb-extract" / "SKILL.md").write_text("# no contract\n", encoding="utf-8")
    assert main(["check-skills", "--skills-dir", str(tmp_path)]) == 2
    assert capsys.readouterr().err.startswith("error: ")


def _toy_survey_run(tmp_path):
    return survey.survey(
        corpus_roots=[Path("tests/fixtures/toy")],
        runs_dir=tmp_path / "runs",
        target_name="toy",
        target_interface="http",
        objective="breadth",
        max_rounds=2,
        max_scenarios=128,
    )


def test_triage_slices_exits_two_on_a_catalogue_with_no_candidates(tmp_path):
    """Spec 10.2: a refusal condition that moves from the prompt to code. It is
    a survey defect or a broken run, and code detects it without a dispatch."""
    run = RunPaths(tmp_path / "run-1")
    run.root.mkdir(parents=True)
    write_json(
        run.catalogue,
        {
            "schema_version": "0.1",
            "run_id": "run-1",
            "created_utc": "z",
            "request": {},
            "policy": {},
            "candidates": [],
            "excluded": [],
        },
    )
    assert main(["triage-slices", "--run", str(run.root)]) == 2


def test_triage_slices_exits_two_on_an_unreadable_catalogue(tmp_path):
    run = RunPaths(tmp_path / "run-1")
    run.root.mkdir(parents=True)
    run.catalogue.write_text("{not json", encoding="utf-8")
    assert main(["triage-slices", "--run", str(run.root)]) == 2


def _minimal_catalogue(**over):
    """A schema-shaped catalogue with one candidate, for every field-drop
    case below -- each removes exactly one key a bare `dict[...]` read
    relies on, rather than reaching for an intentionally-malformed document
    the way test_triage_slices_exits_two_on_an_unreadable_catalogue does."""
    document = {
        "schema_version": "0.1",
        "run_id": "run-1",
        "created_utc": "z",
        "request": {},
        "policy": {},
        "candidates": [
            {
                "candidate_id": "c1",
                "origin": "corpus",
                "bytes": 1,
                "sha256": "a" * 64,
                "kind": "text",
                "admissible": True,
                "digest": {},
            }
        ],
        "excluded": [],
    }
    document.update(over)
    return document


@pytest.mark.parametrize("missing_field", ["run_id", "request", "policy", "excluded"])
def test_triage_slices_exits_two_on_a_catalogue_missing_a_head_field(
    tmp_path, capsys, missing_field
):
    """The Critical this covers: run_id/request/policy/excluded are read with a
    bare catalogue[...], never catalogue.get(...) -- run_id, request and policy
    because every shard carries them verbatim, `excluded` because the plan's
    catalogue_facts block summarises it. A catalogue missing one of them must
    raise UsageError (exit 2) before that bare read ever happens -- not fall
    through as a bare KeyError, which cli.py's generic handler turns into a
    fabricated exit-1 finding blaming the stage rather than the catalogue.

    Asserted through main(), not slices.write_slices directly: the defect
    this guards is precisely how main() maps the exception, so a
    pytest.raises(UsageError) test would stay green through a regression in
    cli.py's catch."""
    run = RunPaths(tmp_path / "run-1")
    run.root.mkdir(parents=True)
    write_json(run.catalogue, _minimal_catalogue())
    document = read_json(run.catalogue)
    del document[missing_field]
    write_json(run.catalogue, document)

    assert main(["triage-slices", "--run", str(run.root)]) == 2
    out, err = capsys.readouterr()
    assert out == ""  # a 2 must never carry a fabricated finding on stdout
    assert str(run.catalogue) in err
    assert missing_field in err


def test_triage_slices_exits_two_on_a_candidate_missing_candidate_id(tmp_path, capsys):
    """candidate_id is read bare by oversized_rows and by every grouping and
    sort step plan_slices runs -- the KeyError the review reproduced came
    from exactly this field, at the first sort in _top_level_groups."""
    run = RunPaths(tmp_path / "run-1")
    run.root.mkdir(parents=True)
    document = _minimal_catalogue()
    del document["candidates"][0]["candidate_id"]
    write_json(run.catalogue, document)

    assert main(["triage-slices", "--run", str(run.root)]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert str(run.catalogue) in err
    assert "candidate_id" in err


def test_triage_slices_exits_zero_and_prints_the_plan(tmp_path, capsys):
    run = _toy_survey_run(tmp_path)
    assert main(["triage-slices", "--run", str(run.root)]) == 0
    out, err = capsys.readouterr()
    assert "s01" in out
    assert err == ""


def test_triage_slices_refuses_half_a_phase_declaration(tmp_path, capsys):
    """Exit 2, both directions. A --phase with nothing deferred pays full price and
    reports a saving; a --defer-kind with no number is a deferral with no phase to
    defer to. argparse cannot express "required together", so main() does."""
    run = _toy_survey_run(tmp_path)
    for argv in (
        ["triage-slices", "--run", str(run.root), "--phase", "1"],
        ["triage-slices", "--run", str(run.root), "--defer-kind", "trace"],
    ):
        assert main(argv) == 2
        out, err = capsys.readouterr()
        assert out == ""  # a 2 must never carry a fabricated finding on stdout
        assert err.startswith("error: ")


def test_triage_slices_refuses_a_defer_kind_the_schema_does_not_declare(tmp_path):
    """argparse's own usage error, which main() maps to 2. The choices come from
    catalogue-0.1.json's $defs/kind, so this cannot drift from what a candidate can
    carry -- `traces` is the plural a hand-typed list would have accepted, deferring
    nothing while reporting a phase."""
    run = _toy_survey_run(tmp_path)
    assert (
        main(["triage-slices", "--run", str(run.root), "--phase", "1", "--defer-kind", "traces"])
        == 2
    )


# `target-brief`: the run's description of the target, written for its owners.
# Six CLI tests, each pinning a wiring mistake rather than the exit code alone --
# run-summary's six in test_summary.py are the model (its CLI tests are module-local;
# these are here, where most subcommands' are), and the same mutations are what they were
# strengthened past: a handler that writes nothing still exits 0 and still prints a
# path, so every test that claims a page was written reads the file back.
def test_target_brief_writes_the_page_and_prints_its_path(tmp_path, capsys):
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    assert main(["target-brief", "--run", str(run.root)]) == 0
    printed = capsys.readouterr().out.strip()
    destination = run.root / "target-brief.html"
    assert printed == str(destination)
    # The path, not the page: markup on a terminal is not a report.
    assert "<!doctype html>" not in printed
    page = destination.read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>")
    # And *this* page. `<!doctype html>` opens summary_html's too, so on its own it is
    # satisfied by any page the handler could have been miswired to: substituting
    # `summary.run_summary(run)` for `target_brief.page(run)` left the whole suite
    # green but for one root-skipped test. The title is the discriminator, and it is
    # also the first thing the recipient reads.
    assert "<title>ticketq — does this describe your system?</title>" in page


def test_target_brief_honours_output(tmp_path, capsys):
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    destination = tmp_path / "elsewhere" / "brief.html"
    destination.parent.mkdir()
    assert main(["target-brief", "--run", str(run.root), "-o", str(destination)]) == 0
    assert capsys.readouterr().out.strip() == str(destination)
    assert destination.exists()
    # And only there: writing to both the explicit destination and the default
    # leaves the assertion above green, which is the mutation run-summary's own
    # -o test was measured satisfiable by.
    assert not (run.root / "target-brief.html").exists()


def test_target_brief_exits_clean_on_a_run_that_stopped_early(tmp_path):
    """A report, not a gate. A partial run is a page saying so, never a finding --
    the same ruling as claim-utilisation, gate-brief and run-summary."""
    run = build_toy_run(tmp_path, upto="extract")
    assert main(["target-brief", "--run", str(run.root)]) == 0
    assert (run.root / "target-brief.html").exists()


def test_target_brief_exits_clean_when_the_claims_cannot_be_read(tmp_path):
    """Deliberately different from claim-utilisation and gate-brief, which exit 2
    on this. Those two report *numbers* a human acts on, and an empty utilisation
    table is the one reading gate 1 must never be handed. This page reports the
    target's own description with a banner saying the citations are missing, so
    there is no number to be quietly wrong."""
    if os.geteuid() == 0:
        pytest.skip("chmod-based deny is bypassed under CAP_DAC_OVERRIDE (root)")
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    run.claims_dir.chmod(0o000)
    try:
        assert main(["target-brief", "--run", str(run.root)]) == 0
    finally:
        run.claims_dir.chmod(0o755)
    assert 'class="banner"' in (run.root / "target-brief.html").read_text(encoding="utf-8")


def test_target_brief_maps_an_unwritable_destination_to_usage(tmp_path, capsys):
    """USAGE, not FINDINGS: the filesystem refusing is not a stage defect, and the
    inversion this closes is the one cli.py's docstring names."""
    run = build_toy_run(tmp_path, upto="reconcile-seal")
    unwritable = tmp_path / "no" / "x.html"
    assert main(["target-brief", "--run", str(run.root), "-o", str(unwritable)]) == 2
    out, err = capsys.readouterr()
    # A 2 must never carry a fabricated finding on stdout, and it must say what
    # refused -- a bare exit code is satisfied by argparse rejecting the
    # subcommand's name, which is how this test passed before the wiring existed.
    assert out == ""
    assert str(unwritable) in err


@pytest.mark.parametrize("output", [None, "elsewhere.html"])
def test_target_brief_refuses_a_folder_that_is_not_a_run(tmp_path, capsys, output):
    """Every artifact the page reads is optional, so `target-brief --run runs/`
    (the parent, not the run) used to exit 0 and leave a page about nothing.
    With -o the page would land outside the folder, and it is still refused.
    """
    folder = tmp_path / "runs"
    folder.mkdir()
    extra = [] if output is None else ["-o", str(tmp_path / output)]
    assert main(["target-brief", "--run", str(folder), *extra]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err.strip() == (
        f"error: {folder} is not a run directory (no manifest.json or 00-catalogue.json)"
    )
    assert list(folder.iterdir()) == []
    assert not (tmp_path / "elsewhere.html").exists()


def test_target_brief_rejects_a_missing_run(tmp_path, capsys):
    missing = tmp_path / "nope"
    assert main(["target-brief", "--run", str(missing)]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert str(missing) in err


# Bytes that are not valid UTF-8 in argv reach Python as lone surrogates, and a
# UTF-8 write of one raises UnicodeEncodeError. Measured before the guard: each
# of these exited 1 with an `[internal]` finding blaming a sound artifact, and
# `set-limit` had already written the new limit to manifest.json with no
# decisions.md line beside it.
_NOT_UTF8 = os.fsdecode(b"caf\xe9")


def _not_utf8_argv(run, command):
    from tests.unit.test_refs_claim_utilisation_waivers import SUBJECT, _uncited

    root = str(run.root)
    if command == "decide":
        return ["decide", "--run", root, "--note", _NOT_UTF8], "--note"
    if command == "set-limit":
        argv = ["set-limit", "--run", root, "--max-scenarios", "9", "--reason", _NOT_UTF8]
        return argv, "--reason"
    if command == "record-stage":
        skill = Path(rubrica.cli.__file__).parent / "skills" / "rb-extract" / "SKILL.md"
        argv = [
            "record-stage", "--run", root, "--stage", "extract", "--model", _NOT_UTF8,
            "--effort", "medium", "--skill", str(skill),
        ]  # fmt: skip
        return argv, "--model"
    assert command == "waive"
    _uncited(run)
    argv = [
        "waive", "--run", root, "--check", "claim-utilisation", "--subject", SUBJECT,
        "--remedy", "triage-rule", "--reason", _NOT_UTF8,
    ]  # fmt: skip
    return argv, "--reason"


@pytest.mark.parametrize("command", ["decide", "set-limit", "record-stage", "waive"])
def test_text_that_is_not_utf8_is_refused_with_exit_2_naming_the_flag(tmp_path, capsys, command):
    run = build_toy_run(tmp_path / "runs")
    # A decisions.md that already exists, so "byte-identical" compares content
    # rather than two absences.
    assert main(["decide", "--run", str(run.root), "--note", "before"]) == 0
    argv, flag = _not_utf8_argv(run, command)
    watched = [run.manifest, run.decisions, run.waivers]
    before = {p: p.read_bytes() if p.exists() else None for p in watched}
    capsys.readouterr()

    assert main(argv) == 2
    captured = capsys.readouterr()
    assert flag in captured.err
    assert "UTF-8" in captured.err
    assert "[internal]" not in captured.out
    # Nothing written: for set-limit this is the whole bug, a changed limit with
    # no note; for the others it is the same "before anything is written" rule.
    assert {p: p.read_bytes() if p.exists() else None for p in watched} == before


def test_waive_refuses_a_subject_that_is_not_utf8_naming_the_flag(tmp_path, capsys):
    """Without the CLI's own guard this read as "no such finding", since a
    surrogate subject matches nothing."""
    run = build_toy_run(tmp_path / "runs")
    argv, _ = _not_utf8_argv(run, "waive")
    argv[argv.index("--subject") + 1] = _NOT_UTF8
    argv[argv.index("--reason") + 1] = "a reason"
    assert main(argv) == 2
    assert "--subject" in capsys.readouterr().err
    assert not run.waivers.exists()


def test_set_limit_backstop_turns_a_unicode_error_into_the_by_hand_exit_2(
    tmp_path, capsys, monkeypatch
):
    """If text that cannot be encoded ever reaches the append past the guard,
    the exit 2 still says the limit changed and gives the line to add."""
    import rubrica.manifest

    def boom(path, entry):
        raise UnicodeEncodeError("utf-8", "x", 0, 1, "surrogates not allowed")

    monkeypatch.setattr(rubrica.manifest, "append_decision", boom)
    run = build_toy_run(tmp_path / "runs", upto="intake")
    argv = ["set-limit", "--run", str(run.root), "--max-scenarios", "9", "--reason", "ok"]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert "WAS changed" in err
    assert "add this line by hand" in err


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_set_limit_on_an_unreadable_manifest_still_exits_2(tmp_path, capsys):
    run = build_toy_run(tmp_path / "runs", upto="intake")
    run.manifest.chmod(0o000)
    try:
        argv = ["set-limit", "--run", str(run.root), "--max-scenarios", "9", "--reason", "ok"]
        assert main(argv) == 2
        assert "[internal]" not in capsys.readouterr().out
    finally:
        run.manifest.chmod(0o644)


# The last-resort net of the three blocks that run before main()'s try.
# Each of these four calls used to let an exception nothing named escape main()
# altogether -- exit 1, empty stdout, and main() not returning an int at all. The
# split between the two exits is the ruling, not an accident: survey and intake
# --input read nothing a stage wrote, so a crash there is a 2 on stderr; intake
# --run and adopt-projection read the triage record a stage's parts assembled,
# and a stage defect must never surface as 2, so a crash there is a 1 with one
# `[backstop]` line on stdout.
_BACKSTOP_CORPUS = Path(__file__).parent.parent / "fixtures" / "corpus-toy"


def _surveyed_run(tmp_path) -> RunPaths:
    from tests.unit.test_admit import _triage_record

    run = survey.survey(
        corpus_roots=[_BACKSTOP_CORPUS],
        runs_dir=tmp_path / "runs",
        target_name="ticketq",
        target_interface="mcp",
        objective="breadth",
        max_rounds=2,
        max_scenarios=128,
    )
    write_json(
        run.triage,
        _triage_record(run.root.name, drop_a_disposition=False, decline_everything=False),
    )
    return run


def _backstop_argv(tmp_path, command: str) -> list[str]:
    if command == "survey":
        return [
            "survey",
            "--corpus",
            str(_BACKSTOP_CORPUS),
            "--runs-dir",
            str(tmp_path / "runs"),
            "--target-name",
            "ticketq",
            "--target-interface",
            "mcp",
            "--objective",
            "breadth",
        ]
    if command == "intake --input":
        source = tmp_path / "api.json"
        source.write_text("{}", encoding="utf-8")
        return [
            "intake",
            "--input",
            str(source),
            "--runs-dir",
            str(tmp_path / "runs"),
            "--target-name",
            "ticketq",
            "--target-interface",
            "mcp",
        ]
    run_root = tmp_path / "run-x"
    run_root.mkdir(exist_ok=True)
    # A catalogue marker, so the folder passes cli._real_run's "is this a run"
    # check and the call reaches the function the case monkeypatches. Both
    # commands run after survey, which is what writes that file.
    (run_root / "00-catalogue.json").write_text("{}", encoding="utf-8")
    if command == "intake --run":
        return ["intake", "--run", str(run_root)]
    source = tmp_path / "manufactured.json"
    source.write_text("{}", encoding="utf-8")
    return ["adopt-projection", "--run", str(run_root), "--projection", "p", "--file", str(source)]


# (command, the attribute cli.py calls, the exit it must take)
_BACKSTOP_CASES = [
    ("survey", (survey, "survey"), 2),
    ("intake --input", (rubrica.cli, "intake"), 2),
    ("intake --run", (rubrica.cli, "admit_from_triage"), 1),
    ("adopt-projection", (rubrica.cli.triage, "adopt_projection"), 1),
]


@pytest.mark.parametrize(("command", "target", "expected"), _BACKSTOP_CASES)
def test_an_unnamed_crash_before_the_net_still_returns_an_int(
    tmp_path, capsys, monkeypatch, command, target, expected
):
    def explode(*args, **kwargs):
        raise RuntimeError("probe\nsecond line")

    module, attribute = target
    monkeypatch.setattr(module, attribute, explode)
    code = main(_backstop_argv(tmp_path, command))
    captured = capsys.readouterr()

    assert isinstance(code, int)
    assert code == expected
    # The traceback, every time, for the human the line points at.
    assert "Traceback" in captured.err
    if expected == 2:
        assert captured.out == ""
        assert (
            f"error: {command} raised RuntimeError: probe\nsecond line; "
            "no stage wrote what this command read"
        ) in captured.err
    else:
        lines = captured.out.splitlines()
        assert len(lines) == 1, lines
        line = lines[0]
        assert line.startswith(f"[{rubrica.cli.BACKSTOP_LAYER}] {tmp_path / 'run-x'}: ")
        assert f"{command} raised RuntimeError: probe second line." in line
        assert "--stage survey" in line and "--stage triage-seal" in line
        assert "rubrica bug" in line


@pytest.mark.parametrize(("command", "target", "expected"), _BACKSTOP_CASES)
def test_the_named_catches_still_win_over_the_backstop(
    tmp_path, capsys, monkeypatch, command, target, expected
):
    """An OSError is a named failure in every one of the four blocks: exit 2,
    its own message, never a backstop line. The net sits *after* the narrow
    catches, and this is what goes red if it is ever moved in front of them."""

    def refuse(*args, **kwargs):
        raise PermissionError("denied by the probe")

    module, attribute = target
    monkeypatch.setattr(module, attribute, refuse)
    assert main(_backstop_argv(tmp_path, command)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error: denied by the probe" in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
@pytest.mark.parametrize("command", ["intake --run", "adopt-projection"])
def test_an_unreadable_triage_record_is_still_a_2_and_not_a_backstop(tmp_path, capsys, command):
    run = _surveyed_run(tmp_path)
    argv = ["intake", "--run", str(run.root)]
    if command == "adopt-projection":
        source = tmp_path / "manufactured.json"
        source.write_text("{}", encoding="utf-8")
        argv = ["adopt-projection", "--run", str(run.root), "--projection", "p"]
        argv += ["--file", str(source)]
    run.triage.chmod(0o000)
    try:
        code = main(argv)
    finally:
        run.triage.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured
    assert "[backstop]" not in captured.out
    assert "Traceback" not in captured.err


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_a_read_only_run_folder_on_intake_run_is_not_a_backstop(tmp_path, capsys):
    """chmod 0555 on the run: intake cannot mint 00-inputs/, an OSError the
    named catch owns."""
    run = _surveyed_run(tmp_path)
    run.root.chmod(0o555)
    try:
        code = main(["intake", "--run", str(run.root)])
    finally:
        run.root.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured
    assert captured.out == ""
    assert "Permission denied" in captured.err


@pytest.mark.parametrize(("command", "target", "expected"), _BACKSTOP_CASES)
def test_a_bad_schema_dir_is_still_a_2_before_any_backstop(
    tmp_path, capsys, monkeypatch, command, target, expected
):
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(tmp_path / "definitely-not-here"))
    assert main(_backstop_argv(tmp_path, command)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot build the command-line parser" in captured.err


# -- a folder that is not a run is refused by every --run subcommand ----------

# Every subcommand that reads an existing run, each with a well-formed argv built
# around a run folder `r`. run-summary is the one --run command not here: a page
# for "not even a manifest" is its documented behaviour (test_summary.py). survey
# and intake --input create a run and take no --run; check-skills reads no run.
# calibrate is here for its --run mode; its --task-dir mode reads no run.
# The loop's three code stages also accept a folder holding 01-world-model.json,
# which is the one artifact they read, so their refusal names that file too.
_LOOP_STAGES = {"propose-batches", "propose-seal", "score-seal"}


def _not_a_run_argv(command, r, tmp_path):
    r = str(r)
    extra = {
        "intake": [],
        "adopt-projection": ["--projection", "p", "--file", str(tmp_path / "made.json")],
        "validate": ["--stage", "extract"],
        "propose-batches": ["--round", "1"],
        "score-seal": ["--round", "1"],
        "smoke": ["--agents", str(tmp_path / "agents.json")],
        "aeh-profile": [
            "--base",
            str(tmp_path / "made.json"),
            "--out",
            str(tmp_path / "profile.yaml"),
        ],
        "compare-gold": ["--gold", str(tmp_path / "gold.json")],
        "record-stage": [
            "--stage",
            "extract",
            "--model",
            "m",
            "--effort",
            "high",
            "--skill",
            str(tmp_path / "SKILL.md"),
        ],
        "decide": ["--note", "n"],
        "waive": [
            "--check",
            "claim-utilisation",
            "--subject",
            "s",
            "--remedy",
            "none",
            "--reason",
            "r",
        ],
        "gate-brief": ["--gate", "1"],
        "set-limit": ["--max-scenarios", "9", "--reason", "r"],
        "repack": ["--pack", str(tmp_path / "pack"), "--reason", "r"],
        "rule": [
            "--scenario",
            "s",
            "--cause",
            "incomplete",
            "--ruling",
            "agent_error",
            "--reason",
            "r",
        ],
        "fix-start": ["--scenario", "s"],
        "fix-check": ["--scenario", "s"],
    }
    if command == "diff-runs":
        return ["diff-runs", "--a", r, "--b", r]
    return [command, "--run", r, *extra.get(command, [])]


_NOT_A_RUN_COMMANDS = [
    "intake",
    "adopt-projection",
    "triage-slices",
    "triage-seal",
    "validate",
    "check-refs",
    "reconcile-seal",
    "synthesise-interfaces",
    "propose-batches",
    "propose-seal",
    "score-seal",
    "dedupe-candidates",
    "calibrate",
    "emit",
    "aeh-profile",
    "smoke",
    "compare-gold",
    "diff-runs",
    "sample-for-review",
    "record-stage",
    "decide",
    "waive",
    "claim-utilisation",
    "gate-brief",
    "target-brief",
    "set-limit",
    "repack",
    "rule",
    "fix-start",
    "fix-check",
]


def _not_a_run_line(command, folder):
    markers = (
        "manifest.json, 00-catalogue.json or 01-world-model.json"
        if command in _LOOP_STAGES
        else "manifest.json or 00-catalogue.json"
    )
    return f"error: {folder} is not a run directory (no {markers})"


def test_the_not_a_run_table_covers_every_run_reading_subcommand():
    # A subcommand added later with a --run has to be placed: in the table, or
    # named here as an exception with its reason in the comment above.
    exceptions = {"survey", "check-skills", "run-summary"}
    assert set(_NOT_A_RUN_COMMANDS) | exceptions == set(subcommand_names())


def _write_side_files(tmp_path):
    (tmp_path / "made.json").write_text("{}", encoding="utf-8")
    (tmp_path / "SKILL.md").write_text("# s\n", encoding="utf-8")
    _write_gold(tmp_path)
    _write_roster(tmp_path)


@pytest.mark.parametrize("where", ["empty", "parent-of-a-run"])
@pytest.mark.parametrize("command", _NOT_A_RUN_COMMANDS)
def test_every_run_subcommand_refuses_a_folder_that_is_not_a_run(tmp_path, capsys, command, where):
    """Pointed at `runs/` or an empty folder, check-refs used to exit 0 with no
    output -- the layer-2 gate reporting clean on nothing -- and `validate --stage
    extract` exited 1 blaming the stage, which would spend the orchestrator's one
    repair attempt. No stage repair makes a folder a run, so 2 is the answer, with
    nothing on stdout and nothing written.
    """
    side = tmp_path / "side"
    side.mkdir()
    _write_side_files(side)
    if where == "empty":
        folder = tmp_path / "empty"
        folder.mkdir()
    else:
        run = build_toy_run(tmp_path / "runs", upto="intake")
        folder = run.root.parent
    before = sorted(p.relative_to(folder) for p in folder.rglob("*"))
    assert main(_not_a_run_argv(command, folder, side)) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert _not_a_run_line(command, folder) in err.splitlines()
    assert sorted(p.relative_to(folder) for p in folder.rglob("*")) == before


@pytest.mark.parametrize("command", _NOT_A_RUN_COMMANDS)
def test_every_run_subcommand_still_reaches_a_real_run(tmp_path, capsys, command):
    # The other direction: a real toy run is never refused as "not a run". Each
    # command may still exit 1 or 2 for its own reason (smoke wants an emitted
    # suite, adopt-projection a real projection), so the assertion is on the
    # refusal line, which is the only thing this change adds.
    side = tmp_path / "side"
    side.mkdir()
    _write_side_files(side)
    run = build_toy_run(tmp_path / "runs", upto="intake")
    main(_not_a_run_argv(command, run.root, side))
    assert "is not a run directory" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "command", ["check-refs", "validate", "claim-utilisation", "gate-brief", "diff-runs"]
)
def test_the_read_only_run_subcommands_exit_clean_on_a_real_run(tmp_path, capsys, command):
    side = tmp_path / "side"
    side.mkdir()
    _write_side_files(side)
    run = build_toy_run(tmp_path / "runs", upto="extract")
    assert main(_not_a_run_argv(command, run.root, side)) == 0, capsys.readouterr().out


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_check_refs_on_an_unreadable_run_folder_is_a_2(tmp_path, capsys):
    # is_file reports False through a permission error, so without its own check
    # this read as "not a run"; it is named as unreadable instead, still a 2.
    run = build_toy_run(tmp_path / "runs", upto="extract")
    run.root.chmod(0o000)
    try:
        assert main(["check-refs", "--run", str(run.root)]) == 2
    finally:
        run.root.chmod(0o755)
    out, err = capsys.readouterr()
    assert out == ""
    assert err.strip() == f"error: run directory is unreadable: {run.root}"
