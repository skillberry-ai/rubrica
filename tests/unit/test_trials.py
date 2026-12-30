"""smoke scores each imported trial with the judge 06-dataset ships (rubrica.trials).

Most tests run on the toy trials run (tests/harness_run.py): the toy artifact
run, emitted with `emit --format aeh` and replayed, with its two cases
`scn-plan` and `scn-quiet`. The harness run folders are written by
write_harness_run under tmp_path, and `rubrica smoke --run RUN --runs PATH`
imports and scores them.

A test that changes the shipped judge imports first and then calls
trials.score_trials itself: smoke checks 06-dataset first, and a judge file
that is not the one emit wrote makes it score nothing (the whole-dataset rule).
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from rubrica import cli as rubrica_cli
from rubrica import emit_harbor, judge_child, trials
from rubrica.artifacts import canonical_bytes, read_json, sha256_of, write_json
from rubrica.findings import Finding, format_findings
from rubrica.harness_runs import plan_import, write_import
from rubrica.paths import RunPaths
from rubrica.refs import check_dataset
from rubrica.validate import validate_artifact
from tests.artifact_graphs import TOY_CONTEXT
from tests.builders import minimal_trials
from tests.harness_run import build_toy_trials_run, render_toy_files, write_harness_run
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run, record_judge_copy
from tests.unit.test_cli import _write_roster
from tests.unit.test_refs_states import build_state
from tests.unit.test_repack import COMMENT, _new_pack

PLAN, QUIET = ARTIFACT_SIDS
JUDGE = "rubrica_judge.py"
# e acute, two bytes in UTF-8, and an emoji, four bytes and two UTF-16 units.
TWO_BYTES, FOUR_BYTES = "\u00e9", "\U0001f600"
R_SOUTH = "the brief lists south, so a build item belongs to south"


@dataclass(frozen=True)
class Result:
    exit_code: int
    stdout: str
    stderr: str


@pytest.fixture
def cli(capsys):
    """-> a function that runs `rubrica` with the given arguments and returns its Result."""

    def invoke(*argv: object) -> Result:
        capsys.readouterr()
        code = rubrica_cli.main([str(arg) for arg in argv])
        out, err = capsys.readouterr()
        return Result(code, out, err)

    return invoke


@pytest.fixture
def run(tmp_path) -> RunPaths:
    return build_toy_trials_run(tmp_path / "runs")


@pytest.fixture
def harness(tmp_path) -> Path:
    """The folder the harness run folders of a test are written in."""
    folder = tmp_path / "harness"
    folder.mkdir()
    return folder


# -- the files an agent writes -----------------------------------------------------
def _reference_a(run: RunPaths, sid: str = PLAN) -> dict[str, str]:
    """-> the files of `sid`'s reference_a, as an agent would write them: they score 1.0."""
    return render_toy_files(run, sid, read_json(run.reference_a(sid)))


def _item(area: str, extra: str = "") -> str:
    """-> the text of one toy build item in `area`, as the toy pack renders one."""
    return f"name: build the {area} site\nkind: build\narea: {area}\n{extra}"


def _summary(count: int) -> str:
    return f"count: {count}\n"


def _write(run: RunPaths, parent: Path, run_id: str, cases, **options) -> Path:
    return write_harness_run(parent, run_id, run.dataset_cases_dir, cases, **options)


def _three_trials(run: RunPaths, harness: Path) -> None:
    """scn-plan's t1 (reference_a), t2 (north only) and t3 (no files, timed out); scn-quiet's t1."""
    _write(run, harness, "t1", {PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET)})
    _write(
        run, harness, "t2", {PLAN: {"out/i1.txt": _item("north"), "out/summary.txt": _summary(1)}}
    )
    _write(run, harness, "t3", {PLAN: {}}, exit_codes={PLAN: -1})


def _import(run: RunPaths, *paths: Path) -> None:
    """Import the run folders of `paths`, as smoke --runs does, without scoring them."""
    write_import(run, plan_import(run, list(paths)))


def _task(report: dict, sid: str = PLAN) -> dict:
    return next(task for task in report["tasks"] if task["scenario_id"] == sid)


def _trial(report: dict, tid: str, sid: str = PLAN) -> dict:
    return next(trial for trial in _task(report, sid)["trials"] if trial["trial_id"] == tid)


def _null(run: RunPaths, tid: str, sid: str, reason: str) -> Finding:
    return Finding(run.trial(tid, sid), "smoke", "", f"trial {tid} of {sid} has no score: {reason}")


def _replace_judge(run: RunPaths, source: str) -> None:
    (run.dataset_judge_dir / JUDGE).write_text(source, encoding="utf-8")


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"fixture-cannot-reach: {old!r} is not once in {path.name}"
    path.write_text(text.replace(old, new), encoding="utf-8")


# -- scores and causes -------------------------------------------------------------
def test_scores_and_causes_of_three_trials(run, harness, cli):
    _three_trials(run, harness)
    result = cli("smoke", "--run", run.root, "--runs", harness)
    assert result == Result(0, f"{run.replay_report}\n{run.trials_report}\n{run.failures}\n", ""), (
        result
    )
    report = read_json(run.trials_report)
    plan = _task(report)
    assert plan["trials"] == [
        {"trial_id": "t1", "exit_code": 0, "value": 1.0, "error": None, "causes": []},
        {
            "trial_id": "t2",
            "exit_code": 0,
            "value": 0.666667,
            "error": None,
            "causes": ["assertion:r-south"],
        },
        {"trial_id": "t3", "exit_code": -1, "value": 0.0, "error": None, "causes": ["incomplete"]},
    ]
    assert (plan["scored"], plan["unscored"], plan["mean"], plan["pass_k"]) == (
        3,
        0,
        0.555556,
        False,
    )
    assert plan["causes"] == [
        {
            "id": "incomplete",
            "kind": "incomplete",
            "key": None,
            "trials": [{"trial_id": "t3", "problems": ["no summary"]}],
        },
        {
            "id": "assertion:r-south",
            "kind": "assertion",
            "key": "r-south",
            "polarity": "required",
            "weight": 1.0,
            "rationale": R_SOUTH,
            "trials": [
                {
                    "trial_id": "t2",
                    "detail": "0 selected (none); need at least 1",
                    "selected": {"select": []},
                }
            ],
        },
    ]
    quiet = _task(report, QUIET)
    assert quiet["trials"] == [
        {"trial_id": "t1", "exit_code": 0, "value": 1.0, "error": None, "causes": []}
    ]
    assert (quiet["mean"], quiet["pass_k"], quiet["causes"]) == (1.0, True, [])


def test_the_report_records_what_it_scored_with(run, harness, cli):
    _three_trials(run, harness)
    # The harness writes judge/__pycache__/ when it imports the judge: it is not
    # one of the judge's files, as check_dataset does not count it.
    cache = run.dataset_judge_dir / "__pycache__"
    cache.mkdir()
    (cache / "rubrica_judge.cpython-313.pyc").write_bytes(b"\x00")
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    report = read_json(run.trials_report)
    assert report["schema_version"] == "0.1"
    assert report["run_id"] == read_json(run.manifest)["run_id"]
    assert report["dataset_index_sha256"] == sha256_of(run.dataset_index)
    assert report["judge_sha256"] == {
        path.name: sha256_of(path)
        for path in sorted(run.dataset_judge_dir.iterdir())
        if path.is_file()
    }
    assert sorted(report["judge_sha256"]) == [
        "parse_output.py",
        "rubrica_judge.py",
        "target.json",
        "verify_artifacts.py",
    ]
    files = read_json(run.manifest)["pack"]["files"]
    assert report["pack_sha256"] == hashlib.sha256(canonical_bytes(files)).hexdigest()
    assert trials.pack_digest(run) == report["pack_sha256"]


def test_a_validity_cause_names_rule_records_and_amount(run, harness, cli):
    files = {**_reference_a(run), "out/i1.txt": _item("north", "needs: ghost\n")}
    _write(run, harness, "t4", {PLAN: files})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    report = read_json(run.trials_report)
    assert _trial(report, "t4")["value"] == 0.9
    assert _task(report)["causes"] == [
        {
            "id": "validity:dangling",
            "kind": "validity",
            "key": "dangling",
            "trials": [
                {
                    "trial_id": "t4",
                    "records": ["i1"],
                    "amount": 0.1,
                    "messages": ["i1: needs ghost, not an item"],
                }
            ],
        }
    ]


def test_a_forbidden_cause_is_listed(run, harness, cli):
    files = {
        "out/i1.txt": _item("north"),
        "out/i2.txt": _item("south"),
        "out/i3.txt": _item("east"),
        "out/summary.txt": _summary(3),
    }
    _write(run, harness, "t1", {PLAN: files})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    report = read_json(run.trials_report)
    trial = _trial(report, "t1")
    assert trial["value"] == 0.0
    assert trial["causes"] == ["validity:vocabulary", "assertion:r-areas", "assertion:f-elsewhere"]
    vocabulary, areas, elsewhere = _task(report)["causes"]
    assert vocabulary["trials"] == [
        {
            "trial_id": "t1",
            "records": ["i3"],
            "amount": 0.1,
            "messages": ["i3: area 'east' not in the task's vocabulary"],
        }
    ]
    assert (areas["polarity"], elsewhere["polarity"]) == ("required", "forbidden")
    assert elsewhere["trials"] == [
        {
            "trial_id": "t1",
            "detail": "1 selected (i3); need at least 1",
            "selected": {"select": ["i3"]},
        }
    ]


def test_a_timed_out_trial_is_scored_and_shows_its_exit_code(run, harness, cli):
    """Review Focus 1: exit code -1, some files, no summary. It is scored, not null."""
    _write(run, harness, "t5", {PLAN: {"out/i1.txt": _item("north")}}, exit_codes={PLAN: -1})
    result = cli("smoke", "--run", run.root, "--runs", harness)
    assert result.exit_code == 0, result
    report = read_json(run.trials_report)
    assert _trial(report, "t5") == {
        "trial_id": "t5",
        "exit_code": -1,
        "value": 0.0,
        "error": None,
        "causes": ["incomplete"],
    }
    assert "| t5 | -1 | 0 |" in run.failures.read_text(encoding="utf-8").splitlines()


def test_a_binary_output_scores_zero_with_the_reason(run, harness, cli):
    """Review Focus 2: a file that is not UTF-8 is the harness's binary marker."""
    files = {**_reference_a(run), "out/i9.txt": b"\xff\xfe\x00not text"}
    _write(run, harness, "t1", {PLAN: files})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    report = read_json(run.trials_report)
    assert _trial(report, "t1")["value"] == 0.0
    assert _task(report)["causes"] == [
        {
            "id": "incomplete",
            "kind": "incomplete",
            "key": None,
            "trials": [
                {
                    "trial_id": "t1",
                    "problems": ["out/i9.txt is not a text file, so the output cannot be read"],
                }
            ],
        }
    ]


def test_a_file_name_with_a_backslash_is_scored(run, harness, cli):
    """A backslash is a file-name character on macOS and Linux: the import stores the
    file, trial.json is a trial record, and the trial is scored as the harness scores it."""
    files = {**_reference_a(run), "_modified/out\\i1.txt": "kept\n"}
    _write(run, harness, "t1", {PLAN: files}, modified={PLAN: 1})
    assert cli("smoke", "--run", run.root, "--runs", harness) == Result(
        0, f"{run.replay_report}\n{run.trials_report}\n{run.failures}\n", ""
    )
    record = read_json(run.trial("t1", PLAN))
    assert "_modified/out\\i1.txt" in [entry["path"] for entry in record["files"]]
    assert validate_artifact(run.trial("t1", PLAN), "trial") == []
    assert _trial(read_json(run.trials_report), "t1") == {
        "trial_id": "t1",
        "exit_code": 0,
        "value": 1.0,
        "error": None,
        "causes": [],
    }
    assert cli("smoke", "--run", run.root).exit_code == 0


def test_crlf_output_scores_as_lf(run, harness, cli, monkeypatch):
    """Review Focus 2: CRLF line ends are read as the harness reads them, as LF."""
    crlf = {rel: text.replace("\n", "\r\n") for rel, text in _reference_a(run).items()}
    assert all("\r\n" in text for text in crlf.values())
    _write(run, harness, "t1", {PLAN: crlf})
    given: list[dict] = []
    real = judge_child.run_judge

    def spy(judge_dir, items, **kwargs):
        if kwargs["prefix"] == "rubrica-trials-":
            given.extend(items)
        return real(judge_dir, items, **kwargs)

    monkeypatch.setattr(judge_child, "run_judge", spy)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    assert _trial(read_json(run.trials_report), "t1")["value"] == 1.0
    [item] = given
    texts = item["outputs"]["files"]
    assert texts == _reference_a(run)
    assert not any("\r" in text for text in texts.values())


def test_the_judge_is_given_each_stored_file_and_the_annotations(run, harness, monkeypatch):
    files = {
        **_reference_a(run),
        "out/i9.txt": b"\xff\xfe\x00not text",
        "_modified/notes.md": "kept\n",
    }
    _write(run, harness, "t1", {PLAN: files}, modified={PLAN: 1})
    _import(run, harness)
    given: list[tuple[list[dict], dict]] = []

    def run_judge(judge_dir, items, **kwargs):
        given.append((items, kwargs))
        return [{"name": i["name"], "error": "it broke"} for i in items]

    monkeypatch.setattr(judge_child, "run_judge", run_judge)
    trials.score_trials(run)
    [(items, kwargs)] = given
    stored = run.trial_files("t1", PLAN)
    assert items == [
        {
            "name": "t1",
            "outputs": {
                "files": {
                    **_reference_a(run),
                    "out/i9.txt": {
                        "_binary": True,
                        "path": str(stored / "out" / "i9.txt"),
                        "name": "i9.txt",
                    },
                    "_modified/notes.md": "kept\n",
                },
                "annotations": read_json(run.dataset_case(PLAN) / "annotations.yaml"),
            },
        }
    ]
    assert kwargs == {
        "timeout": emit_harbor.VERIFIER_TIMEOUT_SEC,
        "prefix": "rubrica-trials-",
        "breakdown": True,
        "noun": "trials",
    }


# -- trials that get no score ------------------------------------------------------
def test_an_unscorable_trial_is_null_and_a_finding(run, harness, cli):
    _write(run, harness, "t6", {PLAN: _reference_a(run)}, unlistable={PLAN: ["out/sub"]})
    result = cli("smoke", "--run", run.root, "--runs", harness)
    reason = "collection.json lists paths the harness could not collect: out/sub"
    assert result == Result(
        1,
        f"{run.replay_report}\n{run.trials_report}\n{run.failures}\n"
        f"{_null(run, 't6', PLAN, reason)}\n",
        "",
    )
    report = read_json(run.trials_report)
    assert _trial(report, "t6") == {
        "trial_id": "t6",
        "exit_code": 0,
        "value": None,
        "error": reason,
        "causes": [],
    }
    task = _task(report)
    assert (task["scored"], task["unscored"], task["mean"], task["pass_k"]) == (0, 1, None, False)
    assert f"| t6 | 0 | not scored: {reason} |" in run.failures.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("key", "shown"),
    [("../x", "../x"), ("out\u0000x", "out\\x00x"), (".", "."), ("", '""')],
    ids=["climbs-out", "nul", "dot", "empty"],
)
def test_a_key_that_is_not_a_path_inside_the_case_is_a_trial_with_no_score(
    run, harness, cli, key, shown
):
    """A collection.json key with a NUL, ".", or "" exits as a `../` key does: 1, with
    the trial named as having no score. Never an [internal] line."""
    _write(run, harness, "t1", {PLAN: _reference_a(run)}, counts={PLAN: {key: 1}})
    result = cli("smoke", "--run", run.root, "--runs", harness)
    reason = f"the declared output {shown} leaves the case folder"
    assert result == Result(
        1,
        f"{run.replay_report}\n{run.trials_report}\n{run.failures}\n"
        f"{_null(run, 't1', PLAN, reason)}\n",
        "",
    )
    stored = [entry["path"] for entry in read_json(run.trial("t1", PLAN))["files"]]
    assert stored == list(_reference_a(run))


def test_an_exit_1_trial_with_a_harness_error_is_null(run, harness, cli):
    """C6 scores an exit-1 trial, and P3 makes one with a harness error null: P3 wins."""
    extra = {PLAN: {"exit_code": 1, "error": "the agent crashed"}}
    _write(run, harness, "t1", {PLAN: _reference_a(run)}, per_case_extra=extra)
    result = cli("smoke", "--run", run.root, "--runs", harness)
    reason = "the harness recorded an error for this case: the agent crashed"
    assert result.exit_code == 1, result
    assert str(_null(run, "t1", PLAN, reason)) in result.stdout.splitlines()
    assert _trial(read_json(run.trials_report), "t1")["value"] is None


def test_an_exit_1_trial_with_no_harness_error_is_scored(run, harness, cli):
    _write(run, harness, "t1", {PLAN: _reference_a(run)}, exit_codes={PLAN: 1})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    trial = _trial(read_json(run.trials_report), "t1")
    assert (trial["exit_code"], trial["value"]) == (1, 1.0)


def test_a_case_with_no_trial_is_listed_with_none(run, harness, cli):
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    assert _task(read_json(run.trials_report), QUIET) == {
        "scenario_id": QUIET,
        "trials": [],
        "scored": 0,
        "unscored": 0,
        "mean": None,
        "pass_k": False,
        "causes": [],
    }


def test_a_stored_file_that_changed_makes_the_trial_null(run, harness, cli):
    _write(run, harness, "t1", {PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET)})
    _import(run, harness)
    (run.trial_files("t1", PLAN) / "out" / "i1.txt").write_text("edited\n", encoding="utf-8")
    result = cli("smoke", "--run", run.root)
    reason = "its stored files changed since import; import it again"
    assert result.exit_code == 1, result
    assert result.stdout.splitlines()[-1] == str(_null(run, "t1", PLAN, reason))
    assert _trial(read_json(run.trials_report), "t1")["error"] == reason
    assert _trial(read_json(run.trials_report), "t1", QUIET)["value"] == 1.0


@pytest.mark.parametrize("change", ["removed", "link"])
def test_a_stored_file_that_is_gone_makes_the_trial_null(run, harness, change):
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    _import(run, harness)
    path = run.trial_files("t1", PLAN) / "out" / "i1.txt"
    copy = path.with_name("copy.txt")
    shutil.copy(path, copy)
    path.unlink()
    if change == "link":
        path.symlink_to(copy)
    reason = "its stored files changed since import; import it again"
    assert trials.score_trials(run) == [_null(run, "t1", PLAN, reason)]
    assert trials.read_stored(run, "t1", PLAN, read_json(run.trial("t1", PLAN))).stale == reason


def test_a_trial_of_an_earlier_input_is_null(run, harness):
    """The dataset case's input.yaml changed after the import, as after a re-emit."""
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    _import(run, harness)
    path = run.dataset_case(PLAN) / "input.yaml"
    path.write_bytes(path.read_bytes() + b"# a new brief\n")
    reason = "it answered an earlier input.yaml; run the case again and import it"
    assert trials.score_trials(run) == [_null(run, "t1", PLAN, reason)]
    assert _trial(read_json(run.trials_report), "t1")["error"] == reason


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ("{not json", "malformed JSON in "),
        ('{"files": "../x"}', "is a required property"),
        ("ids", "it names trial t9 of scn-quiet"),
        ("path", "/files/0/path: "),
    ],
    ids=["not-json", "wrong-shape", "other-ids", "path-leaves-files"],
)
def test_a_trial_json_that_is_not_a_trial_record_is_null(run, harness, cli, change, why):
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    _import(run, harness)
    path = run.trial("t1", PLAN)
    if change == "ids":
        write_json(path, {**read_json(path), "trial_id": "t9", "scenario_id": QUIET})
    elif change == "path":
        record = read_json(path)
        record["files"][0]["path"] = "../../../00-pack/target.json"
        write_json(path, record)
    else:
        path.write_text(change, encoding="utf-8")
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 1, result
    trial = _trial(read_json(run.trials_report), "t1")
    assert (trial["exit_code"], trial["value"]) == (None, None)
    assert trial["error"].startswith("its trial.json is not a trial record: "), trial["error"]
    assert why in trial["error"]
    assert trial["error"].endswith("; import the trial again")
    assert str(_null(run, "t1", PLAN, trial["error"])) in result.stdout.splitlines()


def _with_path(run: RunPaths, path: str) -> Path:
    """Set the path of the first file of trial t1 of scn-plan to `path`. -> its trial.json."""
    trial = run.trial("t1", PLAN)
    record = read_json(trial)
    record["files"][0]["path"] = path
    write_json(trial, record)
    return trial


@pytest.mark.parametrize(
    ("path", "valid"),
    [
        (f"out/{'a' * 255}", True),
        (f"{'a' * 255}/{'b' * 255}", True),
        (f"out/{TWO_BYTES * 200}", True),
        (f"out/{FOUR_BYTES * 128}", True),
        (f"out/{TWO_BYTES * 256}", False),
        ("out/i1\u0000.txt", False),
        ("out/i1\u001f.txt", False),
        ("out/i1\u007f.txt", False),
        ("out/i1\n.txt", False),
        (f"out/{'a' * 256}", False),
        (f"{'a' * 256}/i1.txt", False),
        ("/out/i1.txt", False),
        ("./out/i1.txt", False),
        ("out/../i1.txt", False),
        ("out/.", False),
    ],
    ids=[
        "name-part-of-255",
        "two-parts-of-255",
        "200-two-byte-characters",
        "128-four-byte-characters",
        "256-two-byte-characters",
        "nul",
        "unit-separator",
        "delete",
        "line-break",
        "name-part-of-256",
        "folder-part-of-256",
        "leading-slash",
        "dot-part",
        "dot-dot-part",
        "trailing-dot-part",
    ],
)
def test_the_trial_schema_refuses_a_control_character_and_a_part_over_255_characters(
    run, harness, path, valid
):
    """A file's path holds no control character (U+0000 to U+001F, U+007F) and no
    part longer than 255 characters, beside the rules it had: no leading '/', and no
    '.' or '..' part. A part is counted in characters, not in the bytes or the UTF-16
    units a disk counts, so 200 two-byte characters pass, as 128 four-byte ones do."""
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    _import(run, harness)
    problems = validate_artifact(_with_path(run, path), "trial")
    assert (problems == []) is valid, problems
    assert all(p.pointer == "/files/0/path" for p in problems), problems


@pytest.mark.parametrize(
    "path", ["out/i1\u0000.txt", f"out/{'a' * 300}.txt"], ids=["nul", "name-part-over-255"]
)
def test_a_trial_file_path_with_a_nul_or_a_long_name_part_is_named_never_internal(
    run, harness, cli, path
):
    """validate --stage smoke names the trial.json, smoke gives the trial no score, and
    check-refs names it once smoke has scored again: each is exit 1. None says
    [internal] or exits 2, as an open of the path did.

    Until smoke scores again, check-refs is clean: it does not check a trial.json that
    is not a trial record (refs.check_stored_trials), and validate is what names it.
    Each case has a trial that scores 1, so no gate-4 rule has a finding either."""
    _write(run, harness, "t1", {PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET)})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    assert cli("check-refs", "--run", run.root) == Result(0, "", "")
    trial = _with_path(run, path)
    assert cli("check-refs", "--run", run.root) == Result(0, "", "")
    validated = cli("validate", "--run", run.root, "--stage", "smoke")
    assert validated.exit_code == 1, validated
    assert [line for line in validated.stdout.splitlines() if str(trial) in line], validated
    assert all(
        line.startswith(f"[schema] {trial}#/files/0/path: ")
        for line in validated.stdout.splitlines()
    ), validated
    smoked = cli("smoke", "--run", run.root)
    assert smoked.exit_code == 1, smoked
    assert "[internal]" not in smoked.stdout
    error = _trial(read_json(run.trials_report), "t1")["error"]
    assert error.startswith("its trial.json is not a trial record: /files/0/path: "), error
    assert str(_null(run, "t1", PLAN, error)) in smoked.stdout.splitlines()
    refs = cli("check-refs", "--run", run.root)
    assert refs.exit_code == 1, refs
    assert "[internal]" not in refs.stdout
    named = trials.null_trial_finding(run, "t1", PLAN, error, layer="refs")
    assert str(named) in refs.stdout.splitlines()


def test_a_stored_path_the_disk_refuses_as_too_long_is_a_changed_file(run, harness, cli):
    """A path whose every part is 255 characters at most passes the schema, and can still
    be longer than the longest path the disk opens. check-refs names the trial as out of
    date, and smoke gives it no score: its stored files changed. Neither exits 2."""
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    trial = _with_path(run, "/".join(["a" * 250] * 20))
    assert validate_artifact(trial, "trial") == []
    reason = "its stored files changed since import; import it again"
    refs = cli("check-refs", "--run", run.root)
    assert refs.exit_code == 1, refs
    out_of_date = f"[refs] {trial}: trial t1 of {PLAN} is out of date: {reason}"
    assert out_of_date in refs.stdout.splitlines(), refs
    smoked = cli("smoke", "--run", run.root)
    assert smoked.exit_code == 1, smoked
    assert str(_null(run, "t1", PLAN, reason)) in smoked.stdout.splitlines()


@pytest.mark.parametrize(
    "part",
    [TWO_BYTES * 200, FOUR_BYTES * 128],
    ids=["200-two-byte-characters", "128-four-byte-characters"],
)
def test_a_name_part_the_schema_takes_and_the_disk_may_not_is_a_changed_file(
    run, harness, cli, part
):
    """A disk counts a name in its own units: Linux 255 bytes, macOS 255 UTF-16 units.
    200 two-byte characters are 400 bytes, too long for Linux, and macOS holds them as
    a name; 128 four-byte characters are 512 bytes and 256 UTF-16 units, too long for
    both. validate passes either, and no stored file is there: check-refs names the
    trial as out of date, smoke gives it no score, and check-refs then names it, each
    exit 1 on its trial.json. None says [internal] or exits 2."""
    _write(run, harness, "t1", {PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET)})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    trial = _with_path(run, f"out/{part}")
    assert cli("validate", "--run", run.root, "--stage", "smoke") == Result(0, "", "")
    reason = "its stored files changed since import; import it again"
    out_of_date = f"[refs] {trial}: trial t1 of {PLAN} is out of date: {reason}\n"
    assert cli("check-refs", "--run", run.root) == Result(1, out_of_date, "")
    smoked = cli("smoke", "--run", run.root)
    assert (smoked.exit_code, smoked.stderr) == (1, ""), smoked
    assert "[internal]" not in smoked.stdout
    assert str(_null(run, "t1", PLAN, reason)) in smoked.stdout.splitlines()
    named = trials.null_trial_finding(run, "t1", PLAN, reason, layer="refs")
    assert cli("check-refs", "--run", run.root) == Result(1, f"{named}\n", "")


@contextlib.contextmanager
def _a_file_past_the_longest_path(folder: Path) -> Iterator[Path]:
    """Make a file under `folder` whose path is longer than the longest path the disk opens.

    -> its path, and remove it after. Each folder of the chain is shorter than that
    limit (PC_PATH_MAX, 1024 bytes on macOS and 4096 on Linux), so mkdir makes it, and
    os.scandir lists the file. The file is made through its folder's descriptor, as no
    path to it can be opened; its name is 255 bytes at most.
    """
    limit = os.pathconf(folder, "PC_PATH_MAX")
    while limit - len(os.fsencode(folder)) > 255:
        folder = folder / ("d" * 200)
        folder.mkdir()
    name = "f" * (limit - len(os.fsencode(folder)))
    where = os.open(folder, os.O_RDONLY)
    try:
        handle = os.open(name, os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=where)
        os.write(handle, b"written by the agent\n")
        os.close(handle)
        yield folder / name
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name, dir_fd=where)
        os.close(where)


def test_a_harness_file_past_the_longest_path_stops_the_import_with_exit_2(run, harness, cli):
    """A file under _modified/ that the disk lists and cannot open is a harness file
    Rubrica cannot read: smoke --runs stops on it, exit 2, with one line that names it,
    and writes nothing. It is not skipped: under _modified/ no count would tell that a
    file of the agent's was left out."""
    folder = _write(run, harness, "t1", {PLAN: _reference_a(run)}, modified={PLAN: 1})
    modified = folder / "cases" / PLAN / "_modified"
    modified.mkdir()
    with _a_file_past_the_longest_path(modified) as deep:
        assert len(os.fsencode(deep)) > os.pathconf(modified, "PC_PATH_MAX")
        result = cli("smoke", "--run", run.root, "--runs", harness)
    too_long = OSError(errno.ENAMETOOLONG, os.strerror(errno.ENAMETOOLONG), str(deep))
    assert result == Result(2, "", f"error: {too_long}\n"), result
    assert not run.trials_dir.exists()
    assert not run.trials_report.exists()


def test_a_judge_that_raises_for_one_trial_makes_only_it_null(run, harness):
    """The pack's parser in the judge folder raises on a file that says boom. Carry 20:
    the trial is listed and counted, never dropped."""
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    _write(run, harness, "t2", {PLAN: {**_reference_a(run), "out/summary.txt": "boom\n"}})
    _import(run, harness)
    _edit(
        run.dataset_judge_dir / "parse_output.py",
        "def parse(files, seed):\n",
        "def parse(files, seed):\n"
        '    if "boom\\n" in files.values():\n'
        '        raise ValueError("boom")\n',
    )
    error = "rubrica judge: the pack's parse raised ValueError: boom"
    reason = f"the shipped judge raised for trial t2: {error}"
    assert trials.score_trials(run) == [_null(run, "t2", PLAN, reason)]
    task = _task(read_json(run.trials_report))
    assert [(t["trial_id"], t["value"], t["error"]) for t in task["trials"]] == [
        ("t1", 1.0, None),
        ("t2", None, reason),
    ]
    assert (task["scored"], task["unscored"], task["mean"]) == (1, 1, 1.0)


def test_a_hanging_judge_makes_the_case_null(run, harness, monkeypatch):
    """One finding on the case, and one for each trial it did not judge: three here."""
    monkeypatch.setattr(emit_harbor, "VERIFIER_TIMEOUT_SEC", 3)
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    _write(run, harness, "t2", {PLAN: _reference_a(run)})
    _import(run, harness)
    _replace_judge(run, "import time\ntime.sleep(120)\n")
    reason = f"the shipped judge did not finish within 3 s, so no trial of {PLAN} was judged"
    findings = trials.score_trials(run)
    assert findings == [
        Finding(run.dataset_case(PLAN), "smoke", "", reason),
        _null(run, "t1", PLAN, reason),
        _null(run, "t2", PLAN, reason),
    ]
    task = _task(read_json(run.trials_report))
    assert [(t["value"], t["error"]) for t in task["trials"]] == [(None, reason)] * 2
    assert _task(read_json(run.trials_report), QUIET)["trials"] == []


def test_a_result_with_no_breakdown_makes_the_trials_null(run, harness):
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    _import(run, harness)
    _replace_judge(
        run,
        "import json, sys\n"
        'request = sys.argv[sys.argv.index("--replay") + 1]\n'
        'out = sys.argv[sys.argv.index("--out") + 1]\n'
        'items = json.load(open(request, encoding="utf-8"))["items"]\n'
        'result = [{"name": i["name"], "score": 1.0, "rationale": ""} for i in items]\n'
        'json.dump({"items": result}, open(out, "w", encoding="utf-8"))\n',
    )
    reason = (
        f"the shipped judge wrote no readable result, so no trial of {PLAN} was judged: it gives "
        "t1 no well-formed breakdown"
    )
    assert trials.score_trials(run) == [
        Finding(run.dataset_case(PLAN), "smoke", "", reason),
        _null(run, "t1", PLAN, reason),
    ]


def test_a_judge_result_that_lists_other_items_names_trials(run, harness):
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    _import(run, harness)
    _replace_judge(
        run,
        "import json, sys\n"
        'out = sys.argv[sys.argv.index("--out") + 1]\n'
        'json.dump({"items": []}, open(out, "w", encoding="utf-8"))\n',
    )
    [case, _] = trials.score_trials(run)
    assert case.message.endswith(": its items are not the trials of the request, in order")


def test_the_null_trial_finding_is_one_shared_line():
    """Smoke's null-trial finding and check-refs' are built by one function, pointer ""."""
    run = RunPaths(Path("/r"))
    finding = trials.null_trial_finding(run, "t1", PLAN, "it broke")
    assert finding == _null(run, "t1", PLAN, "it broke")
    assert trials.null_trial_finding(run, "t1", PLAN, "it broke", layer="refs") == Finding(
        run.trial("t1", PLAN), "refs", "", f"trial t1 of {PLAN} has no score: it broke"
    )


# -- what is stored, and what is scored --------------------------------------------
def test_with_no_stored_trial_no_report_is_written_and_an_old_one_goes(run, cli):
    run.trials_report.write_text("{}\n", encoding="utf-8")
    run.failures.write_text("old\n", encoding="utf-8")
    assert cli("smoke", "--run", run.root) == Result(0, f"{run.replay_report}\n", "")
    assert not run.trials_report.exists()
    assert not run.failures.exists()


def test_rescoring_without_runs_gives_the_same_bytes(run, harness, cli):
    _three_trials(run, harness)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    first = (run.trials_report.read_bytes(), run.failures.read_bytes())
    result = cli("smoke", "--run", run.root)
    assert result == Result(0, f"{run.replay_report}\n{run.trials_report}\n{run.failures}\n", "")
    assert (run.trials_report.read_bytes(), run.failures.read_bytes()) == first


def test_stored_trials_of_a_case_not_in_the_dataset_are_left_out(run, harness, capsys):
    _write(run, harness, "t1", {PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET)})
    _write(run, harness, "t2", {QUIET: _reference_a(run, QUIET)})
    _import(run, harness)
    shutil.rmtree(run.dataset_case(QUIET))
    capsys.readouterr()
    assert trials.score_trials(run) == []
    assert capsys.readouterr().err == (
        f"note: 2 stored trial(s) of {QUIET} are left out: it is not a case of 06-dataset\n"
    )
    report = read_json(run.trials_report)
    assert [task["scenario_id"] for task in report["tasks"]] == [PLAN]
    # They stay on disk.
    assert run.stored_trials() == [("t1", PLAN), ("t1", QUIET), ("t2", QUIET)]


def test_a_stale_dataset_scores_nothing_and_removes_old_reports(run, harness, cli, tmp_path):
    """Review Focus 4: the whole-dataset rule. A calibration verdict goes out of date."""
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    assert run.trials_report.is_file() and run.failures.is_file()
    graph = read_json(run.reference_b(QUIET))
    graph["records"][0]["fields"]["name"] = "a new name"
    write_json(run.reference_b(QUIET), graph)
    stale = check_dataset(run)
    assert stale, "fixture-cannot-reach: 06-dataset is still current"
    later = _write(run, tmp_path / "later", "t2", {PLAN: _reference_a(run)})
    result = cli("smoke", "--run", run.root, "--runs", later)
    assert result == Result(
        1,
        f"{format_findings(stale)}\n",
        "note: nothing was replayed, imported or scored, because 06-dataset is out of date\n",
    )
    for path in (run.replay_report, run.trials_report, run.failures):
        assert not path.exists(), path
    assert run.stored_trials() == [("t1", PLAN)]


def test_a_judge_another_rubrica_shipped_imports_and_scores_nothing(run, harness, cli):
    """A dataset emitted by another version of Rubrica ships that version's judge,
    which may give no breakdown. index.json records it, so only check-refs' rule on
    the judge's own files finds it. smoke gives that finding, which says to emit
    again, and imports and scores nothing: the whole-dataset rule."""
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    judge = run.dataset_judge_dir / JUDGE
    judge.write_text(judge.read_text(encoding="utf-8") + "# another version\n", encoding="utf-8")
    record_judge_copy(run, JUDGE)
    finding = Finding(
        judge,
        "refs",
        "",
        f"06-dataset/judge/{JUDGE} is not the {JUDGE} this Rubrica ships: the dataset was "
        f"emitted by another version of Rubrica; re-run `rubrica emit --run {run.root} --format "
        "aeh`, which writes 06-dataset/ again",
    )
    result = cli("smoke", "--run", run.root, "--runs", harness)
    assert result == Result(1, f"{finding}\n", f"{trials.OUT_OF_DATE}\n")
    assert not run.trials_report.exists()
    assert not run.trials_dir.exists()
    assert not run.replay_report.exists()


def test_runs_needs_a_dataset_case(tmp_path, harness, cli):
    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    result = cli("smoke", "--run", run.root, "--runs", harness)
    assert result == Result(
        2,
        "",
        f"error: --runs needs the cases of 06-dataset; run rubrica emit --run {run.root} "
        "--format aeh first\n",
    )


def test_an_import_refusal_is_exit_2_and_writes_nothing(run, harness, cli):
    _write(run, harness, "t1", {PLAN: _reference_a(run)}, collection=False)
    before = {p: p.read_bytes() for p in (run.replay_report,)}
    result = cli("smoke", "--run", run.root, "--runs", harness)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert result.stderr.startswith(f"error: {harness / 't1' / 'collection.json'}: it is missing")
    assert {p: p.read_bytes() for p in before} == before
    assert not run.trials_dir.exists() and not run.trials_report.exists()


def test_the_import_notes_and_findings_are_printed(run, harness, tmp_path, cli):
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    again = _write(
        run,
        tmp_path / "again",
        "t1",
        {PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET), "scn-ghost": {}},
        inputs={QUIET: b"title: another brief\n", "scn-ghost": None},
    )
    result = cli("smoke", "--run", run.root, "--runs", again)
    assert result.exit_code == 1, result
    assert result.stderr.splitlines() == [
        f"note: {again}: skipped 1 case folder(s) that are not imported: scn-ghost",
        "note: trial t1 replaces the one imported before",
    ]
    assert result.stdout.splitlines()[-1] == str(
        Finding(
            run.trial_dir("t1", QUIET),
            "smoke",
            "",
            f"trial t1 of {QUIET} answered a different input.yaml than "
            f"06-dataset/cases/{QUIET}/input.yaml; run the case again and import it",
        )
    )


# -- a pack_defect ruling, a repack and the re-score ------------------------------------
DANGLING = "validity:dangling"


def _a_dangling_item(run: RunPaths, harness: Path, cli) -> None:
    """Import and score t1. scn-plan's item i1 needs an item that is not there, which
    costs the validity rule `dangling` 0.1, its one cause. scn-quiet's t1 scores 1.0."""
    files = {**_reference_a(run), "out/i1.txt": _item("north", "needs: ghost\n")}
    _write(run, harness, "t1", {PLAN: files, QUIET: _reference_a(run, QUIET)})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    assert [cause["id"] for cause in _task(read_json(run.trials_report))["causes"]] == [DANGLING]


def _written(run: RunPaths) -> str:
    """-> what smoke prints on stdout when it replays and scores: the three reports."""
    return f"{run.replay_report}\n{run.trials_report}\n{run.failures}\n"


def _on_the_ruling(run: RunPaths, message: str) -> str:
    """-> check-refs' line for the one ruling in 07-rulings.json."""
    return str(Finding(run.rulings, "refs", "/rulings/0", message))


def _rule_a_pack_defect_and_repack(run: RunPaths, cli, pack: Path) -> Result:
    """The gate-4 path for a pack defect -> what `rubrica smoke --run` gives at its end.

    (a) scn-plan's dangling cause is ruled a pack defect, and check-refs says to
    fix the pack. (b) `rubrica repack` with `pack`, and check-refs says that
    07-trials.json scored an earlier pack. (c) calibrate and `emit --format aeh`,
    each exit 0, then `smoke --run`, with no --agents, which scores the stored
    trials again. The caller asserts what check-refs says then.
    """
    ruled = cli(
        "rule",
        *("--run", run.root, "--scenario", PLAN, "--cause", DANGLING, "--ruling", "pack_defect"),
        *("--reason", "the item it needs is planned for later, and the pack charges for it"),
    )
    assert ruled == Result(0, f"recorded: {PLAN} {DANGLING} pack_defect\n", ""), ruled
    fix = (
        f"{PLAN} {DANGLING} is ruled a pack defect; fix the pack with rubrica repack, then run "
        "rubrica calibrate, rubrica emit --format aeh and rubrica smoke"
    )
    assert cli("check-refs", "--run", run.root) == Result(1, f"{_on_the_ruling(run, fix)}\n", "")

    repacked = cli("repack", "--run", run.root, "--pack", pack, "--reason", "the pack is fixed")
    assert repacked.exit_code == 0, repacked
    earlier = (
        f"{PLAN} {DANGLING} is ruled a pack defect, and 07-trials.json scored an earlier "
        f"target pack; run rubrica calibrate, emit and smoke --run {run.root} again first"
    )
    checked = cli("check-refs", "--run", run.root)
    assert checked.exit_code == 1, checked
    assert _on_the_ruling(run, earlier) in checked.stdout.splitlines(), checked

    for argv in (("calibrate", "--run", run.root), ("emit", "--run", run.root, "--format", "aeh")):
        result = cli(*argv)
        assert result.exit_code == 0, result
    smoked = cli("smoke", "--run", run.root)
    assert read_json(run.trials_report)["pack_sha256"] == trials.pack_digest(run)
    return smoked


def test_the_pack_defect_path_on_the_toy_run(run, harness, tmp_path, cli):
    """The fixed pack charges nothing for a dangling edge, so the re-score no longer
    finds the cause, and the ruling on it is history: gate 4 has nothing left."""
    _a_dangling_item(run, harness, cli)
    pack = _new_pack(tmp_path, ("target.json", '"dangling": 0.1', '"dangling": 0'))
    assert _rule_a_pack_defect_and_repack(run, cli, pack) == Result(0, _written(run), "")
    plan = _task(read_json(run.trials_report))
    assert plan["trials"] == [
        {"trial_id": "t1", "exit_code": 0, "value": 1.0, "error": None, "causes": []}
    ]
    assert plan["causes"] == []
    assert cli("check-refs", "--run", run.root) == Result(0, "", "")


def test_a_kept_cause_after_a_repack_must_be_ruled_again(run, harness, tmp_path, cli):
    """The repack changes the parser, not the dangling rule, so the re-score with the
    new pack still finds the cause, and the ruling, made on the old pack, must be
    made again."""
    _a_dangling_item(run, harness, cli)
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    assert _rule_a_pack_defect_and_repack(run, cli, pack) == Result(0, _written(run), "")
    plan = _task(read_json(run.trials_report))
    assert [cause["id"] for cause in plan["causes"]] == [DANGLING]
    again = (
        f"{PLAN} {DANGLING} was ruled a pack defect, and it is still found after the pack "
        "changed; rule it again"
    )
    assert cli("check-refs", "--run", run.root) == Result(1, f"{_on_the_ruling(run, again)}\n", "")


def test_a_trial_that_answered_an_older_input_is_stale(run, harness, tmp_path, cli):
    """The new pack's render_input words scn-plan's title another way, so the re-emit
    changes scn-plan's input.yaml and leaves scn-quiet's as it was. scn-plan's trial
    answered the earlier input: it has no score, so no cause, and its case must be
    run again. check-refs names it on its trial.json."""
    _a_dangling_item(run, harness, cli)
    title = '"title": collections["run"][0]["title"]'
    renamed = f'{title}.replace("two areas", "2 areas")'
    pack = _new_pack(tmp_path, ("render_input.py", title, renamed))
    inputs = {sid: (run.dataset_case(sid) / "input.yaml").read_bytes() for sid in ARTIFACT_SIDS}
    reason = "it answered an earlier input.yaml; run the case again and import it"
    assert _rule_a_pack_defect_and_repack(run, cli, pack) == Result(
        1, f"{_written(run)}{_null(run, 't1', PLAN, reason)}\n", ""
    )
    assert (run.dataset_case(PLAN) / "input.yaml").read_bytes() != inputs[PLAN]
    assert (run.dataset_case(QUIET) / "input.yaml").read_bytes() == inputs[QUIET]
    report = read_json(run.trials_report)
    assert _trial(report, "t1") == {
        "trial_id": "t1",
        "exit_code": 0,
        "value": None,
        "error": reason,
        "causes": [],
    }
    assert _task(report)["causes"] == []
    assert _trial(report, "t1", QUIET)["value"] == 1.0
    stale = Finding(run.trial("t1", PLAN), "refs", "", f"trial t1 of {PLAN} has no score: {reason}")
    assert cli("check-refs", "--run", run.root) == Result(1, f"{stale}\n", "")


# A pack whose render_input writes one more line into the brief.md of a brief with
# more than one area: scn-plan's, and not scn-quiet's. It leaves each input.yaml as it was.
AREAS = '    lines = [f"area: {area[\'name\']}" for area in collections["areas"]]\n'
ONE_MORE_LINE = f'{AREAS}    if len(lines) > 1:\n        lines.append(f"areas: {{len(lines)}}")\n'


def _case_files(run: RunPaths, sid: str) -> dict[str, bytes]:
    """-> the bytes of each file of `sid`'s case under 06-dataset/cases/, by its path there."""
    case = run.dataset_case(sid)
    return {p.relative_to(case).as_posix(): p.read_bytes() for p in case.rglob("*") if p.is_file()}


def test_a_trial_whose_case_file_changed_is_stale(run, harness, tmp_path, cli):
    """The new pack's render_input writes one more line into scn-plan's brief.md, and
    leaves its input.yaml and scn-quiet's case as they were. scn-plan's trial answered
    the earlier brief: it has no score, so no cause, and its case must be run again.
    check-refs gives the same reason on its trial.json."""
    _a_dangling_item(run, harness, cli)
    before = {sid: _case_files(run, sid) for sid in ARTIFACT_SIDS}
    pack = _new_pack(tmp_path, ("render_input.py", AREAS, ONE_MORE_LINE))
    reason = "it answered an earlier case (brief.md changed); run the case again and import it"
    assert _rule_a_pack_defect_and_repack(run, cli, pack) == Result(
        1, f"{_written(run)}{_null(run, 't1', PLAN, reason)}\n", ""
    )
    after = _case_files(run, PLAN)
    assert [rel for rel in sorted(after) if after[rel] != before[PLAN].get(rel)] == ["brief.md"]
    assert after["brief.md"] == b"area: north\narea: south\nareas: 2\n"
    assert _case_files(run, QUIET) == before[QUIET]
    report = read_json(run.trials_report)
    assert _trial(report, "t1") == {
        "trial_id": "t1",
        "exit_code": 0,
        "value": None,
        "error": reason,
        "causes": [],
    }
    assert _trial(report, "t1", QUIET)["value"] == 1.0
    stale = Finding(run.trial("t1", PLAN), "refs", "", f"trial t1 of {PLAN} has no score: {reason}")
    assert cli("check-refs", "--run", run.root) == Result(1, f"{stale}\n", "")


def test_an_assertions_change_leaves_the_trials_current(run, harness, cli):
    """A change to the task's assertions, here a weight, rewrites only the case's
    annotations.yaml. The agent never sees that file, and the import does not digest
    it, so smoke scores the stored trials again with no new runs. With r-south's
    weight at 0.5, t2, which has no south build, scores 0.8."""
    _three_trials(run, harness)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    index = read_json(run.dataset_index)["files"]
    task = read_json(run.artifact_task(PLAN))
    [south] = [assertion for assertion in task["required"] if assertion["id"] == "r-south"]
    south["weight"] = 0.5
    write_json(run.artifact_task(PLAN), task)
    for argv in (("calibrate", "--run", run.root), ("emit", "--run", run.root, "--format", "aeh")):
        result = cli(*argv)
        assert result.exit_code == 0, result
    now = read_json(run.dataset_index)["files"]
    assert [rel for rel in sorted(now) if now[rel] != index.get(rel)] == [
        f"cases/{PLAN}/annotations.yaml"
    ]
    assert cli("smoke", "--run", run.root) == Result(0, _written(run), "")
    report = read_json(run.trials_report)
    assert [trial["value"] for trial in _task(report)["trials"]] == [1.0, 0.8, 0.0]
    assert [trial["value"] for trial in _task(report, QUIET)["trials"]] == [1.0]


def test_a_trial_without_case_digests_is_held_to_input_yaml_only(run, harness, tmp_path, cli):
    """A trial imported before the import recorded case_sha256 has only its input.yaml
    to answer to, so the brief.md change leaves it scored. The repack does not touch the
    dangling rule, so it keeps its cause."""
    _a_dangling_item(run, harness, cli)
    path = run.trial("t1", PLAN)
    record = read_json(path)
    del record["case_sha256"]
    write_json(path, record)
    pack = _new_pack(tmp_path, ("render_input.py", AREAS, ONE_MORE_LINE))
    assert _rule_a_pack_defect_and_repack(run, cli, pack) == Result(0, _written(run), "")
    assert (run.dataset_case(PLAN) / "brief.md").read_bytes().endswith(b"areas: 2\n")
    assert _trial(read_json(run.trials_report), "t1") == {
        "trial_id": "t1",
        "exit_code": 0,
        "value": 0.9,
        "error": None,
        "causes": [DANGLING],
    }


# -- runs with packages in 06-suite/ ---------------------------------------------------
def _mixed(run: RunPaths, tmp_path: Path) -> RunPaths:
    """The toy trials run with the tool toy run's one Harbor package in 06-suite/."""
    tool = build_state(tmp_path / "tool", "emit")
    shutil.copytree(tool.suite_dir, run.suite_dir)
    assert run.scenario_ids_with_tasks() and run.scenario_ids_with_cases()
    return run


def test_replay_preconditions_are_checked_before_packages_run(run, tmp_path, cli):
    """Carry 3: an unusable pack is exit 2 before any agent runs a package."""
    _mixed(run, tmp_path)
    run.replay_report.unlink()
    context = run.pack_dir / TOY_CONTEXT
    context.write_text(context.read_text(encoding="utf-8") + "one more line\n", encoding="utf-8")
    result = cli("smoke", "--run", run.root, "--agents", _write_roster(tmp_path))
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert "the run's target pack is not usable" in result.stderr
    assert not run.report.exists()
    assert not run.replay_report.exists()


def test_a_mixed_run_without_agents_scores_the_dataset_only(run, harness, tmp_path, cli):
    _mixed(run, tmp_path)
    _write(run, harness, "t1", {PLAN: _reference_a(run)})
    result = cli("smoke", "--run", run.root, "--runs", harness)
    assert result == Result(
        0,
        f"{run.replay_report}\n{run.trials_report}\n{run.failures}\n",
        "note: 06-suite holds packages, and running them needs --agents; smoke ran 06-dataset "
        "only\n",
    )
    assert not run.report.exists()


def test_a_tool_only_run_without_agents_is_still_exit_2(tmp_path, cli):
    run = build_state(tmp_path / "run", "emit")
    assert cli("smoke", "--run", run.root) == Result(
        2, "", "error: 06-suite holds packages, and running them needs --agents\n"
    )
    assert not run.report.exists()


# The sha256 of 07-report.json from a tool-only smoke of the tool toy run, written
# by the code before trials.py, with its run_id replaced by RUN_ID.
# pragma: allowlist nextline secret -- a sha256 digest, not a credential
_TOOL_REPORT_SHA256 = "c167274a5b4b910ac5eb062b8c6e4a4a47bba7030b7e4cbfee84441478745d8d"


def test_tool_only_smoke_is_unchanged(tmp_path, cli):
    run = build_state(tmp_path / "run", "emit")
    result = cli("smoke", "--run", run.root, "--agents", _write_roster(tmp_path))
    assert result == Result(0, f"{run.report}\n", "")
    run_id = read_json(run.manifest)["run_id"]
    data = run.report.read_bytes().replace(run_id.encode(), b"RUN_ID")
    assert hashlib.sha256(data).hexdigest() == _TOOL_REPORT_SHA256
    for path in (run.replay_report, run.trials_report, run.failures, run.trials_dir):
        assert not path.exists(), path


# -- the failure list ----------------------------------------------------------------
_FAILURES = """\
# Failure list

Run {run_id}. Written by rubrica smoke from 07-trials.json. Do not edit it.

## scn-plan

3 trial(s): 3 scored, 0 not scored. Mean 0.555556. pass^3: no.

| Trial | Exit code | Score |
| --- | --- | --- |
| t1 | 0 | 1 |
| t2 | 0 | 0.666667 |
| t3 | -1 | 0 |

### incomplete

Incomplete run. Trials: t3.

- t3: no summary

### assertion:r-south

Required assertion that did not hold, weight 1. Trials: t2.
the brief lists south, so a build item belongs to south

- t2: 0 selected (none); need at least 1; selected select: none

## scn-quiet

1 trial(s): 1 scored, 0 not scored. Mean 1. pass^1: yes.

| Trial | Exit code | Score |
| --- | --- | --- |
| t1 | 0 | 1 |

No cause: every scored trial is 1.
"""


def test_render_failures_is_deterministic_and_matches_the_template(run, harness, cli):
    _three_trials(run, harness)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    report = read_json(run.trials_report)
    text = _FAILURES.format(run_id=report["run_id"])
    assert run.failures.read_text(encoding="utf-8") == text
    assert trials.render_failures(report) == text
    assert trials.render_failures(json.loads(json.dumps(report))) == text


def test_a_cause_found_in_two_trials_is_one_cause_that_lists_both(run, harness, cli):
    """t2 and t5 both write only the north item, so both miss r-south. The task has one
    cause for it, with the assertion's polarity, weight and rationale once, and each
    trial's own detail in trial order. The failure list names both trials on the
    cause's line, then one line for each."""
    north = {"out/i1.txt": _item("north"), "out/summary.txt": _summary(1)}
    _write(run, harness, "t2", {PLAN: north})
    _write(run, harness, "t5", {PLAN: north})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    plan = _task(read_json(run.trials_report))
    shown = {"detail": "0 selected (none); need at least 1", "selected": {"select": []}}
    assert plan["causes"] == [
        {
            "id": "assertion:r-south",
            "kind": "assertion",
            "key": "r-south",
            "polarity": "required",
            "weight": 1.0,
            "rationale": R_SOUTH,
            "trials": [{"trial_id": "t2", **shown}, {"trial_id": "t5", **shown}],
        }
    ]
    assert [trial["causes"] for trial in plan["trials"]] == [["assertion:r-south"]] * 2
    failures = run.failures.read_text(encoding="utf-8")
    line = "- {}: 0 selected (none); need at least 1; selected select: none"
    assert (
        "### assertion:r-south\n\n"
        "Required assertion that did not hold, weight 1. Trials: t2, t5.\n"
        f"{R_SOUTH}\n\n{line.format('t2')}\n{line.format('t5')}\n"
    ) in failures


def test_no_cause_is_said_only_of_a_task_with_a_scored_trial(run, harness, cli):
    """scn-plan's one trial has no score (the harness recorded an error), so it has no
    cause, and the failure list does not say that every scored trial is 1: none is.
    scn-quiet's one trial scores 1, and the list says so."""
    cases = {PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET)}
    extra = {PLAN: {"exit_code": 1, "error": "the agent crashed"}}
    _write(run, harness, "t1", cases, per_case_extra=extra)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 1
    report = read_json(run.trials_report)
    assert [(task["scored"], task["causes"]) for task in report["tasks"]] == [(0, []), (1, [])]
    failures = run.failures.read_text(encoding="utf-8")
    plan, quiet = failures.split(f"## {QUIET}\n")
    assert trials.NO_CAUSE not in plan
    assert quiet.endswith(f"\n{trials.NO_CAUSE}\n")


def test_render_failures_writes_each_kind_of_cause_and_trial():
    report = minimal_trials(
        tasks=[
            {
                "scenario_id": "scn-a",
                "trials": [
                    {"trial_id": "t1", "exit_code": 0, "value": 0.0, "error": None, "causes": []},
                    {
                        "trial_id": "t2",
                        "exit_code": None,
                        "value": None,
                        "error": "it | broke",
                        "causes": [],
                    },
                ],
                "scored": 1,
                "unscored": 1,
                "mean": 0.0,
                "pass_k": False,
                "causes": [
                    {
                        "id": "validity:cycle",
                        "kind": "validity",
                        "key": "cycle",
                        "trials": [
                            {
                                "trial_id": "t1",
                                "records": [],
                                "amount": 1.0,
                                "messages": ["the needs edges have a cycle"],
                            }
                        ],
                    },
                    {
                        "id": "assertion:f-x",
                        "kind": "assertion",
                        "key": "f-x",
                        "polarity": "forbidden",
                        "weight": 0.5,
                        "rationale": "",
                        "trials": [
                            {
                                "trial_id": "t1",
                                "detail": "it holds",
                                # Not in sorted order: the list sorts the selector keys, so
                                # 07-trials.json as read back, sorted, renders the same.
                                "selected": {"to": [], "from": ["i1", "i2"]},
                            }
                        ],
                    },
                ],
            },
            {
                "scenario_id": "scn-b",
                "trials": [],
                "scored": 0,
                "unscored": 0,
                "mean": None,
                "pass_k": False,
                "causes": [],
            },
        ]
    )
    text = trials.render_failures(report)
    assert text.endswith(
        "| t1 | 0 | 0 |\n"
        "| t2 | none | not scored: it \\| broke |\n"
        "\n"
        "### validity:cycle\n"
        "\n"
        "Validity penalty for the rule cycle. Trials: t1.\n"
        "\n"
        "- t1: records none, amount 1: the needs edges have a cycle\n"
        "\n"
        "### assertion:f-x\n"
        "\n"
        "Forbidden assertion that held, weight 0.5. Trials: t1.\n"
        "\n"
        "- t1: it holds; selected from: i1, i2; selected to: none\n"
        "\n"
        "## scn-b\n"
        "\n"
        "No trial imported: run the case with the harness and import it.\n"
    )


def test_trials_report_validates(run, harness, cli):
    _three_trials(run, harness)
    _write(run, harness, "t6", {PLAN: _reference_a(run)}, unlistable={PLAN: ["out/sub"]})
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 1
    assert validate_artifact(run.trials_report, "trials") == []


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r["tasks"][0]["trials"][0].update(value=None),
        lambda r: r["tasks"][0]["trials"][0].update(error="it broke"),
        lambda r: r["tasks"][0]["causes"][0].update(kind="assertion"),
        lambda r: r["tasks"][0]["causes"][0].update(id="incomplete:x"),
        lambda r: r.pop("pack_sha256"),
    ],
    ids=["value-null-no-error", "value-and-error", "kind-other", "id-other", "no-pack-digest"],
)
def test_a_trials_report_of_the_wrong_shape_is_refused(tmp_path, change):
    path = tmp_path / "07-trials.json"
    write_json(path, minimal_trials())
    assert validate_artifact(path, "trials") == []
    report = minimal_trials()
    change(report)
    write_json(path, report)
    assert validate_artifact(path, "trials")


# -- the pure functions --------------------------------------------------------------
def test_cause_ids():
    assert trials.cause_id("incomplete", None) == "incomplete"
    assert trials.cause_id("validity", "dangling") == "validity:dangling"
    assert trials.cause_id("assertion", "r-south") == "assertion:r-south"


def _row(aid: str, polarity: str, held: bool, weight: float = 1.0) -> dict:
    return {
        "id": aid,
        "polarity": polarity,
        "held": held,
        "weight": weight,
        "rationale": f"why {aid}",
        "detail": f"detail of {aid}",
        "selected": {"select": ["i1"]},
    }


def _penalty(rule: str, amount: float) -> dict:
    return {"rule": rule, "records": ["i1"], "amount": amount, "messages": [f"i1: {rule}"]}


def test_causes_of_lists_only_what_cost_score_in_order():
    breakdown = {
        "complete": True,
        "incomplete": [],
        "penalties": [_penalty("vocabulary", 0.1), _penalty("free", 0.0), _penalty("count", 0.05)],
        "assertions": [
            _row("r-held", "required", True),
            _row("r-failed", "required", False),
            _row("r-light", "required", False, weight=0.0),
            _row("f-quiet", "forbidden", False),
            _row("f-held", "forbidden", True),
        ],
    }
    causes = trials.causes_of(breakdown)
    assert [cid for cid, _ in causes] == [
        "validity:count",
        "validity:vocabulary",
        "assertion:r-failed",
        "assertion:f-held",
    ]
    assert causes[0][1] == {
        "kind": "validity",
        "key": "count",
        "details": {"records": ["i1"], "amount": 0.05, "messages": ["i1: count"]},
    }
    assert causes[3][1] == {
        "kind": "assertion",
        "key": "f-held",
        "polarity": "forbidden",
        "weight": 1.0,
        "rationale": "why f-held",
        "details": {"detail": "detail of f-held", "selected": {"select": ["i1"]}},
    }


@pytest.mark.parametrize(
    "assertions",
    [[_row("r-failed", "required", False)], []],
    ids=["every-assertion", "no-assertion"],
)
def test_an_incomplete_run_has_only_its_incomplete_cause(assertions):
    """score_graph's incomplete branch lists every assertion, and the judge's binary
    branch lists none: either way the run's one cause is that it is incomplete."""
    breakdown = {
        "complete": False,
        "incomplete": ["no summary"],
        "penalties": [],
        "assertions": assertions,
    }
    assert trials.causes_of(breakdown) == [
        ("incomplete", {"kind": "incomplete", "key": None, "details": {"problems": ["no summary"]}})
    ]


def test_a_complete_run_with_nothing_lost_has_no_cause():
    breakdown = {
        "complete": True,
        "incomplete": [],
        "penalties": [],
        "assertions": [_row("r", "required", True), _row("f", "forbidden", False)],
    }
    assert trials.causes_of(breakdown) == []


@pytest.mark.parametrize(
    ("values", "summary"),
    [
        ([], {"scored": 0, "unscored": 0, "mean": None, "pass_k": False}),
        ([1.0, 1.0], {"scored": 2, "unscored": 0, "mean": 1.0, "pass_k": True}),
        ([1.0, None], {"scored": 1, "unscored": 1, "mean": 1.0, "pass_k": False}),
        ([None], {"scored": 0, "unscored": 1, "mean": None, "pass_k": False}),
        ([1.0, 0.666667, 0.0], {"scored": 3, "unscored": 0, "mean": 0.555556, "pass_k": False}),
        ([0.999999], {"scored": 1, "unscored": 0, "mean": 0.999999, "pass_k": False}),
    ],
)
def test_task_summary(values, summary):
    assert trials.task_summary(values) == summary
