"""check-refs over 06-dataset/: the aeh dataset against the run it came from.

`rubrica emit --run RUN --format aeh` writes the dataset (emit_aeh.py).
refs.check_dataset holds it to its own index.json and to the run: the judge's
pack files to the manifest's pack.files, each case to the rules emit applies
(an active artifact scenario, an accept verdict, a current and passing
calibration verdict), each case's annotations to the instance files they
copy, and the pack and calibration verdicts index.json records it was built
from to the run's. So a dataset that went stale, after the pack, a calibration
verdict or an instance changed, is named, file by file. Every finding ends
with the command that writes the dataset again.

Each test builds the toy artifact run (tests/toy_artifact.py) through calibrate,
runs emit --format aeh, and then changes one thing. Where the change is one a
re-run of emit repairs, the test re-runs it and asserts the dataset is clean.

The last tests are of the replay of the dataset's judge: a probe the shipped
judge or the pack's round trip does not score as Rubrica does is not `ok` in
07-replay.json, and check-refs names each such probe (refs.replay_differences).
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass

import pytest

from rubrica import cli as rubrica_cli
from rubrica import emit_harbor
from rubrica.artifacts import read_json, sha256_of, write_json
from rubrica.calibrate_stage import calibrate_run
from rubrica.emit_aeh import emit_dataset
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.refs import check_all, check_dataset, check_replay, replay_differences
from tests.artifact_graphs import TOY_CONTEXT, copy_toy_pack
from tests.toy import build_toy_run
from tests.toy_artifact import (
    ARTIFACT_SIDS,
    build_toy_artifact_run,
    edit_pack_copy,
    record_judge_copy,
    ship_judge_copy,
)
from tests.unit.test_replay import _edit

PLAN, QUIET = ARTIFACT_SIDS

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0
_ROOT_SKIP = "root reads a chmod-000 file, so it is not unreadable"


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
    """The toy artifact run through calibrate, with the dataset emit --format aeh wrote."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    _emit(run)
    return run


def _emit(run: RunPaths) -> None:
    assert emit_dataset(run) == (list(ARTIFACT_SIDS), [])


def _hint(run: RunPaths) -> str:
    return f"re-run `rubrica emit --run {run.root} --format aeh`, which writes 06-dataset/ again"


def _finding(run: RunPaths, path, message: str, pointer: str = "") -> Finding:
    return Finding(path, "refs", pointer, f"{message}; {_hint(run)}")


def _reemit_clears(run: RunPaths) -> None:
    """The hint is the repair: after emit runs again, the dataset has no finding."""
    _emit(run)
    assert check_dataset(run) == []


def _older_pack(run: RunPaths, name: str) -> Finding:
    return _finding(
        run, run.dataset_index, f"06-dataset/ was emitted with an older pack ({name} changed)"
    )


def _older_calibration(run: RunPaths, sid: str) -> Finding:
    return _finding(
        run,
        run.dataset_case(sid),
        f"the case was emitted from an older calibration of {sid} (05-calibration/{sid}.json "
        "changed)",
    )


# -- a clean dataset, and no dataset -------------------------------------------
def test_a_dataset_emit_just_wrote_is_clean(run):
    assert check_dataset(run) == []
    assert check_all(run) == []


def test_a_run_with_no_dataset_has_no_dataset_finding(tmp_path):
    calibrated = build_toy_artifact_run(tmp_path / "artifact", upto="calibrate")
    assert not calibrated.dataset_dir.exists()
    assert check_dataset(calibrated) == []
    assert check_dataset(build_toy_run(tmp_path / "tool")) == []


def test_pycache_and_ds_store_are_not_files_of_the_dataset(run):
    """The harness imports the judge, and Python writes judge/__pycache__/ beside
    it; Finder writes a .DS_Store into a folder it shows. Neither is reported as a
    file the index does not list, at any depth, as intake skips both under a
    pack's context/."""
    for rel in (
        "judge/__pycache__/x.pyc",
        f"cases/{PLAN}/notes/__pycache__/y.pyc",
        ".DS_Store",
        f"cases/{PLAN}/.DS_Store",
        "judge/.DS_Store",
    ):
        path = run.dataset_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x00junk")
    assert check_dataset(run) == []


# -- index.json ----------------------------------------------------------------
def _no_index(run: RunPaths) -> str:
    run.dataset_index.unlink()
    return "06-dataset/ has no index.json, so the dataset's files cannot be checked"


def _index_not_json(run: RunPaths) -> str:
    run.dataset_index.write_text('{"files": ', encoding="utf-8")
    return f"malformed JSON in {run.dataset_index}: Expecting value: line 1 column 11 (char 10)"


def _index_not_an_object(run: RunPaths) -> str:
    write_json(run.dataset_index, ["cases"])
    return (
        "index.json is not an object with a files object, so the dataset's files cannot be checked"
    )


def _files_not_an_object(run: RunPaths) -> str:
    write_json(run.dataset_index, {"schema_version": "0.1", "files": ["groups.json"]})
    return (
        "index.json is not an object with a files object, so the dataset's files cannot be checked"
    )


def _key_outside(run: RunPaths) -> str:
    index = read_json(run.dataset_index)
    index["files"]["../manifest.json"] = sha256_of(run.manifest)
    write_json(run.dataset_index, index)
    return 'index.json lists "../manifest.json", which is not a path inside 06-dataset/'


def _key_absolute(run: RunPaths) -> str:
    index = read_json(run.dataset_index)
    index["files"][str(run.manifest)] = sha256_of(run.manifest)
    write_json(run.dataset_index, index)
    return (
        f"index.json lists {json.dumps(str(run.manifest))}, which is not a path inside 06-dataset/"
    )


def _value_not_a_sha256(run: RunPaths) -> str:
    index = read_json(run.dataset_index)
    index["files"]["groups.json"] = "abc"
    write_json(run.dataset_index, index)
    return 'index.json records "abc" for groups.json, which is not a sha256'


@pytest.mark.parametrize(
    "spoil",
    [
        _no_index,
        _index_not_json,
        _index_not_an_object,
        _files_not_an_object,
        _key_outside,
        _key_absolute,
        _value_not_a_sha256,
    ],
)
def test_an_unreadable_index_is_one_finding_on_it(run, spoil):
    """With no index to trust, no file is reported as missing, changed or unlisted."""
    message = spoil(run)
    assert check_dataset(run) == [_finding(run, run.dataset_index, message)]
    _reemit_clears(run)


def test_a_listed_file_that_is_missing_is_named(run):
    path = run.dataset_case(PLAN) / "brief.md"
    path.unlink()
    assert check_dataset(run) == [
        _finding(
            run, path, f"index.json lists cases/{PLAN}/brief.md, but 06-dataset/ has no such file"
        )
    ]
    _reemit_clears(run)


def test_a_listed_file_that_changed_is_named(run):
    path = run.dataset_case(QUIET) / "input.yaml"
    recorded = sha256_of(path)
    path.write_text('{"title": "another title"}', encoding="utf-8")
    assert check_dataset(run) == [
        _finding(
            run,
            path,
            f"cases/{QUIET}/input.yaml hashes to {sha256_of(path)}, but index.json records "
            f"{recorded}: it changed after emit wrote it",
        )
    ]
    _reemit_clears(run)


@pytest.mark.parametrize("rel", [f"cases/{PLAN}/extra.txt", "judge/helper.py", "stray.json"])
def test_a_file_the_index_does_not_list_is_named(run, rel):
    path = run.dataset_dir / rel
    path.write_text("{}", encoding="utf-8")
    assert check_dataset(run) == [
        _finding(run, path, f"06-dataset/ holds {rel}, which index.json does not list")
    ]
    _reemit_clears(run)


# -- the judge's pack files against the manifest -------------------------------
@pytest.mark.parametrize(
    "name,old,new",
    [
        ("parse_output.py", 'OUT = "out"\n', 'OUT = "out"  # one more comment\n'),
        ("target.json", '"count": 0.05', '"count": 0.06'),
    ],
)
def test_a_judge_file_from_an_older_pack_is_named(run, name, old, new):
    """The pack changed after emit, and calibrate ran again, so every verdict is
    current. The judge's copy of the file is stale, and each case was emitted from
    the verdict before. The index still matches, since nothing under 06-dataset/
    changed. The pack file is named once, on the judge's copy, and not again as a
    file of the pack the dataset was built from."""
    edit_pack_copy(run, name, old, new)
    assert calibrate_run(run) == []
    path = run.dataset_judge_dir / name
    recorded = read_json(run.manifest)["pack"]["files"][name]
    assert check_dataset(run) == [
        _finding(
            run,
            path,
            f"judge/{name} was emitted with an older pack: it hashes to {sha256_of(path)}, but "
            f"the manifest records {recorded} for 00-pack/{name}",
        ),
        *(_older_calibration(run, sid) for sid in ARTIFACT_SIDS),
    ]
    _reemit_clears(run)


def test_a_judge_file_edited_in_the_dataset_is_one_finding(run):
    """An edit under judge/ changes the file against the index too. That is the
    one finding: the file is not one emit wrote, so it was not written from an
    older pack."""
    path = run.dataset_judge_dir / "parse_output.py"
    recorded = sha256_of(path)
    path.write_text(path.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    assert check_dataset(run) == [
        _finding(
            run,
            path,
            f"judge/parse_output.py hashes to {sha256_of(path)}, but index.json records "
            f"{recorded}: it changed after emit wrote it",
        )
    ]


# -- the judge's own files against the ones this Rubrica ships -------------------
JUDGE_FILES = ("rubrica_judge.py", "verify_artifacts.py")


def _another_version(run: RunPaths, name: str) -> None:
    """Make 06-dataset/judge/<name> the file another version of Rubrica ships.

    index.json records the new bytes, so the index check finds nothing.
    """
    path = run.dataset_judge_dir / name
    path.write_text(path.read_text(encoding="utf-8") + "# another version\n", encoding="utf-8")
    record_judge_copy(run, name)


def _not_shipped(run: RunPaths, name: str) -> Finding:
    return _finding(
        run,
        run.dataset_judge_dir / name,
        f"06-dataset/judge/{name} is not the {name} this Rubrica ships: the dataset was "
        "emitted by another version of Rubrica",
    )


def _suite(tmp_path, names=JUDGE_FILES):
    """-> a suite template folder that holds a copy of each of `names`, as installed."""
    suite = tmp_path / "suite"
    suite.mkdir()
    for name in names:
        shutil.copyfile(emit_harbor.suite_template_dir() / name, suite / name)
    return suite


@pytest.mark.parametrize("name", JUDGE_FILES)
def test_a_judge_file_another_rubrica_shipped_is_named(run, cli, name):
    """A dataset emitted by another version of Rubrica holds that version's judge.
    index.json records it, so the index check is clean. But the file is not the
    one emit copies now, so there is one finding on the copy, and it says to emit
    again."""
    _another_version(run, name)
    assert check_dataset(run) == [_not_shipped(run, name)]
    assert cli("check-refs", "--run", run.root) == Result(1, f"{_not_shipped(run, name)}\n", "")
    _reemit_clears(run)


@pytest.mark.parametrize("name", JUDGE_FILES)
def test_a_judge_file_edited_after_emit_is_the_index_finding_alone(run, name):
    """An edit that index.json does not record is the index check's finding. It is
    not named a second time as a file this Rubrica does not ship."""
    path = run.dataset_judge_dir / name
    recorded = sha256_of(path)
    path.write_text(path.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    assert check_dataset(run) == [
        _finding(
            run,
            path,
            f"judge/{name} hashes to {sha256_of(path)}, but index.json records {recorded}: it "
            "changed after emit wrote it",
        )
    ]
    _reemit_clears(run)


@pytest.mark.parametrize("name", JUDGE_FILES)
def test_a_missing_judge_file_is_the_index_finding_alone(run, name):
    path = run.dataset_judge_dir / name
    path.unlink()
    assert check_dataset(run) == [
        _finding(run, path, f"index.json lists judge/{name}, but 06-dataset/ has no such file")
    ]
    _reemit_clears(run)


def test_the_judge_is_held_to_the_folder_emit_copies_it_from(run, monkeypatch, tmp_path):
    """RUBRICA_SUITE_DIR names the folder emit copies the judge from, and check-refs
    holds each copy to that same folder. A dataset emitted with a judge from there
    is current while the variable names the folder. Without it, this Rubrica ships
    the installed judge, and the copy is not that file."""
    suite = _suite(tmp_path)
    judge = suite / "rubrica_judge.py"
    judge.write_text(judge.read_text(encoding="utf-8") + "# a candidate\n", encoding="utf-8")
    monkeypatch.setenv("RUBRICA_SUITE_DIR", str(suite))
    _reemit_clears(run)
    monkeypatch.delenv("RUBRICA_SUITE_DIR")
    assert check_dataset(run) == [_not_shipped(run, "rubrica_judge.py")]


@pytest.mark.parametrize("name", JUDGE_FILES)
def test_a_suite_folder_without_the_judge_file_is_exit_2(run, cli, monkeypatch, tmp_path, name):
    """No copy can be held to a file that is not there. emit refuses such a folder
    too, and no re-dispatch repairs it: exit 2."""
    suite = _suite(tmp_path, [other for other in JUDGE_FILES if other != name])
    monkeypatch.setenv("RUBRICA_SUITE_DIR", str(suite))
    assert cli("check-refs", "--run", run.root) == Result(
        2,
        "",
        f"error: suite template folder {suite} has no readable {name}, so 06-dataset/judge/{name} "
        "cannot be checked against it. Check RUBRICA_SUITE_DIR, or the installed "
        "rubrica/suite package data if it is unset\n",
    )


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
def test_an_unreadable_judge_file_in_the_suite_folder_is_exit_2(run, cli, monkeypatch, tmp_path):
    suite = _suite(tmp_path)
    judge = suite / "rubrica_judge.py"
    judge.chmod(0)
    monkeypatch.setenv("RUBRICA_SUITE_DIR", str(suite))
    try:
        result = cli("check-refs", "--run", run.root)
    finally:
        judge.chmod(0o644)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert result.stderr.startswith(
        f"error: cannot read the rubrica_judge.py this Rubrica ships: {judge} cannot be read: "
    )


# -- each case against the rules emit applies -----------------------------------
def _rejected(run: RunPaths, sid: str) -> str:
    doc = read_json(run.scenarios)
    for scenario in doc["scenarios"]:
        if scenario["id"] == sid:
            scenario.update(status="rejected", rejected_reason="ambiguous")
    write_json(run.scenarios, doc)
    return "it is not an active artifact scenario with an instance folder"


def _verdict_reject(run: RunPaths, sid: str) -> str:
    write_json(run.verdict(sid), {**read_json(run.verdict(sid)), "verdict": "reject"})
    return "it has no accept challenge verdict"


def _calibration_failing(run: RunPaths, sid: str) -> str:
    verdict = read_json(run.calibration(sid))
    verdict.update(ok=False, findings=[{"file": "task.json", "message": "a probe scored high"}])
    write_json(run.calibration(sid), verdict)
    return "it has no current, passing calibration verdict"


@pytest.mark.parametrize("spoil", [_rejected, _verdict_reject, _calibration_failing])
def test_a_case_emit_would_not_write_now_is_named(run, spoil):
    reason = spoil(run, QUIET)
    assert check_dataset(run) == [
        _finding(
            run, run.dataset_case(QUIET), f"emit would not write the case {QUIET} now: {reason}"
        )
    ]
    # emit prunes the case. A failing calibration is a finding of emit's too, so
    # the re-run is not clean then, and the dataset is.
    emit_dataset(run)
    assert run.scenario_ids_with_cases() == [PLAN]
    assert check_dataset(run) == []


def test_with_the_world_model_unknown_no_case_is_judged(run):
    """Which cases emit would write is not known without the world model: no
    finding then, and the world model's own checks name the defect."""
    write_json(run.world_model, [])
    assert check_dataset(run) == []


@pytest.mark.parametrize("verdict", [["accept"], "accept", 3], ids=["array", "string", "number"])
def test_a_challenge_verdict_that_is_not_an_object_is_no_accept_verdict(run, cli, verdict):
    """check_verdicts names the verdict's shape. check_dataset takes it as no
    verdict, so the case is stale, and it does not raise: an [internal] line
    would hide every other finding."""
    write_json(run.verdict(QUIET), verdict)
    result = cli("check-refs", "--run", run.root)
    assert result.exit_code == 1, result
    assert "[internal]" not in result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        f"[refs] {run.verdict(QUIET)}: verdict is not a JSON object",
        str(
            _finding(
                run,
                run.dataset_case(QUIET),
                f"emit would not write the case {QUIET} now: it has no accept challenge verdict",
            )
        ),
    ]


def _calibration_an_array(run: RunPaths, sid: str) -> tuple:
    write_json(run.calibration(sid), ["ok"])
    return run.calibration(sid), "it has no current, passing calibration verdict"


def _scenario_a_string(run: RunPaths, sid: str) -> tuple:
    doc = read_json(run.scenarios)
    doc["scenarios"] = [sid if s["id"] == sid else s for s in doc["scenarios"]]
    write_json(run.scenarios, doc)
    return run.scenarios, "it is not an active artifact scenario with an instance folder"


@pytest.mark.parametrize("spoil", [_calibration_an_array, _scenario_a_string])
def test_another_input_that_is_not_an_object_adds_only_the_stale_case(run, cli, spoil):
    """The other inputs of the case rules, the calibration verdict and the
    scenario list, are read by functions that skip what is not an object. With
    the dataset, check-refs gives what it gives without one, plus the stale case."""
    owner, reason = spoil(run, QUIET)
    with_dataset = cli("check-refs", "--run", run.root)
    shutil.rmtree(run.dataset_dir)
    without = cli("check-refs", "--run", run.root)
    assert with_dataset.exit_code == without.exit_code == 1
    assert "[internal]" not in with_dataset.stdout + with_dataset.stderr
    assert any(line.startswith(f"[refs] {owner}") for line in without.stdout.splitlines())
    lines = with_dataset.stdout.splitlines()
    lines.remove(
        str(
            _finding(
                run, run.dataset_case(QUIET), f"emit would not write the case {QUIET} now: {reason}"
            )
        )
    )
    assert lines == without.stdout.splitlines()


# -- each case's annotations against the instance --------------------------------
def _task_edited(run: RunPaths, sid: str) -> str:
    task = read_json(run.artifact_task(sid))
    task["required"][0]["rationale"] = "a reworded rationale, which no score reads"
    write_json(run.artifact_task(sid), task)
    return "task"


def _seed_edited(run: RunPaths, sid: str) -> str:
    seed = read_json(run.seed(sid))
    seed["collections"]["run"][0]["title"] = "Plan a brief of two areas"
    write_json(run.seed(sid), seed)
    return "seed"


@pytest.mark.parametrize("edit", [_task_edited, _seed_edited])
def test_annotations_that_no_longer_match_the_instance_are_named(run, edit):
    """The instance changed and calibrate ran again, but emit did not: the
    case's annotations still hold the old file. The verdict records the file, so
    calibrate wrote it again, and the case was emitted from the verdict before."""
    key = edit(run, PLAN)
    assert calibrate_run(run) == []
    name = "task.json" if key == "task" else "seed.json"
    assert check_dataset(run) == [
        _finding(
            run,
            run.dataset_case(PLAN) / "annotations.yaml",
            f"the {key} in annotations.yaml is not 04-instances/{PLAN}/{name} as it is now",
            f"/rubrica/{key}",
        ),
        _older_calibration(run, PLAN),
    ]
    _reemit_clears(run)


# -- what the dataset was built from ----------------------------------------------
def _repack(cli, run: RunPaths, pack, reason: str = "a new pack") -> None:
    result = cli("repack", "--run", run.root, "--pack", pack, "--reason", reason)
    assert result.exit_code == 0, result


def test_a_context_only_repack_names_the_pack_file_until_emit_runs_again(run, cli, tmp_path):
    """Every case holds a copy of each context file. No calibration verdict
    records one, so after the repack every verdict is still current: only the
    record of what emit was built from names the change."""
    pack = copy_toy_pack(tmp_path / "new-pack")
    (pack / TOY_CONTEXT).write_text("A changed area guide.\n", encoding="utf-8")
    _repack(cli, run, pack)
    checked = cli("check-refs", "--run", run.root)
    assert checked.exit_code == 1, checked
    assert checked.stdout.splitlines() == [str(_older_pack(run, TOY_CONTEXT))]

    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    clean = cli("check-refs", "--run", run.root)
    assert clean.exit_code == 0, clean
    assert clean.stdout == ""
    copy = run.dataset_case(PLAN) / "notes" / "area-guide.txt"
    assert copy.read_text(encoding="utf-8") == "A changed area guide.\n"


def test_a_render_input_only_repack_names_the_pack_file_and_each_calibration(run, cli, tmp_path):
    """Each case's input came from render_input.py. Each calibration verdict
    records it too, so calibrate writes each verdict again, and the dataset was
    built from the old ones as well."""
    pack = copy_toy_pack(tmp_path / "new-pack")
    path = pack / "render_input.py"
    text = path.read_text(encoding="utf-8")
    assert text.count('"brief.md"') == 1
    path.write_text(text.replace('"brief.md"', '"brief-v2.md"'), encoding="utf-8")
    _repack(cli, run, pack)
    assert cli("calibrate", "--run", run.root).exit_code == 0
    checked = cli("check-refs", "--run", run.root)
    assert checked.exit_code == 1, checked
    assert checked.stdout.splitlines() == [
        *(str(_older_calibration(run, sid)) for sid in ARTIFACT_SIDS),
        str(_older_pack(run, "render_input.py")),
    ]

    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    clean = cli("check-refs", "--run", run.root)
    assert clean.exit_code == 0, clean
    assert clean.stdout == ""
    assert (run.dataset_case(PLAN) / "brief-v2.md").is_file()


def test_a_calibration_verdict_that_changed_after_emit_names_the_case(run):
    """A verdict can change and stay current and passing, here with a probe
    score that moved. The case's annotations still hold the old score."""
    verdict = read_json(run.calibration(PLAN))
    [probe] = [p for p in verdict["probes"] if p["name"] == "wrong_r-north"]
    probe["score"] = 0.5
    write_json(run.calibration(PLAN), verdict)
    assert check_dataset(run) == [_older_calibration(run, PLAN)]
    _reemit_clears(run)


def test_a_pack_file_added_or_removed_since_emit_is_a_changed_file(run):
    """The record names a file the pack no longer has, and lacks one it has now."""
    index = read_json(run.dataset_index)
    pack = index["built_from"]["pack"]
    pack["context/notes/gone.txt"] = pack.pop(TOY_CONTEXT)
    write_json(run.dataset_index, index)
    assert check_dataset(run) == [
        _older_pack(run, TOY_CONTEXT),
        _older_pack(run, "context/notes/gone.txt"),
    ]
    _reemit_clears(run)


def test_an_index_with_no_built_from_was_emitted_by_an_older_rubrica(run):
    index = read_json(run.dataset_index)
    del index["built_from"]
    write_json(run.dataset_index, index)
    assert check_dataset(run) == [
        _finding(
            run,
            run.dataset_index,
            "index.json records no built_from: 06-dataset/ was emitted by an older Rubrica, so "
            "which pack and calibration verdicts it was built from is not known",
        )
    ]
    _reemit_clears(run)


@pytest.mark.parametrize(
    "built_from",
    [
        ["pack"],
        {"pack": {}},
        {"pack": {"target.json": "abc"}, "calibration": {}},
        {"pack": {}, "calibration": {PLAN: 3}},
    ],
    ids=["array", "no-calibration", "pack-not-sha256", "calibration-not-sha256"],
)
def test_a_built_from_that_is_not_a_record_is_one_finding(run, built_from):
    index = read_json(run.dataset_index)
    index["built_from"] = built_from
    write_json(run.dataset_index, index)
    assert check_dataset(run) == [
        _finding(
            run,
            run.dataset_index,
            "index.json's built_from does not map each pack file and each case to a sha256, so "
            "what 06-dataset/ was built from cannot be checked",
        )
    ]
    _reemit_clears(run)


# -- a stale dataset through check-refs ------------------------------------------
def test_an_instance_edit_names_the_case_and_its_annotations(run, cli):
    """An instance changed after emit, and nothing ran since: check-refs names the
    out-of-date calibration verdict, and the two stale files of the dataset."""
    _seed_edited(run, PLAN)
    result = cli("check-refs", "--run", run.root)
    assert result.exit_code == 1, result
    lines = result.stdout.splitlines()
    for finding in (
        _finding(
            run,
            run.dataset_case(PLAN),
            f"emit would not write the case {PLAN} now: it has no current, passing calibration "
            "verdict",
        ),
        _finding(
            run,
            run.dataset_case(PLAN) / "annotations.yaml",
            f"the seed in annotations.yaml is not 04-instances/{PLAN}/seed.json as it is now",
            "/rubrica/seed",
        ),
    ):
        assert str(finding) in lines
    assert any(line.startswith(f"[refs] {run.calibration(PLAN)}") for line in lines)


def test_a_pack_change_names_the_judge_and_every_case(run, cli):
    """The pack changed after emit, and nothing ran since: every verdict is out of
    date, so every case is stale, and so is the judge's copy of the file."""
    edit_pack_copy(run, "parse_output.py", 'OUT = "out"\n', 'OUT = "out"  # changed\n')
    result = cli("check-refs", "--run", run.root)
    assert result.exit_code == 1, result
    lines = result.stdout.splitlines()
    path = run.dataset_judge_dir / "parse_output.py"
    assert any(
        line.startswith(f"[refs] {path}: judge/parse_output.py was emitted with an older pack")
        and line.endswith(_hint(run))
        for line in lines
    )
    for sid in ARTIFACT_SIDS:
        assert any(
            line.startswith(f"[refs] {run.dataset_case(sid)}: emit would not") for line in lines
        )


# -- what cannot be read is exit 2 ---------------------------------------------------
@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
@pytest.mark.parametrize("rel", [f"cases/{PLAN}/brief.md", f"cases/{PLAN}/notes", "index.json"])
def test_an_unreadable_dataset_file_is_exit_2(run, cli, rel):
    """A file or a folder of the dataset that cannot be read is unreadable input,
    exit 2, as for any file of the run: no re-dispatch makes it readable."""
    path = run.dataset_dir / rel
    path.chmod(0)
    try:
        result = cli("check-refs", "--run", run.root)
    finally:
        path.chmod(0o755 if path.is_dir() else 0o644)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert str(path) in result.stderr


def test_a_listed_path_that_is_a_folder_is_missing_as_a_file(run):
    path = run.dataset_case(PLAN) / "brief.md"
    path.unlink()
    path.mkdir()
    (path / "inside.txt").write_text("x", encoding="utf-8")
    assert check_dataset(run) == [
        _finding(
            run, path, f"index.json lists cases/{PLAN}/brief.md, but 06-dataset/ has no such file"
        ),
        _finding(
            run,
            path / "inside.txt",
            f"06-dataset/ holds cases/{PLAN}/brief.md/inside.txt, which index.json does not list",
        ),
    ]
    shutil.rmtree(path)
    _reemit_clears(run)


# -- a replay that is not ok -------------------------------------------------------
# A probe of scn-plan only: the shipped judge below halves its score.
NORTH = "wrong_r-north"


def _not_ok(run: RunPaths, i: int, j: int, sid: str, name: str) -> Finding:
    return Finding(
        run.replay_report,
        "refs",
        f"/cases/{i}/probes/{j}/ok",
        f"the replay of {sid}'s probe {name} is not ok: the shipped judge or the pack's round "
        "trip disagrees with Rubrica's scorer; fix it, then run rubrica smoke again",
    )


def test_a_replay_with_ok_false_is_a_finding(run, cli, monkeypatch, tmp_path):
    """The shipped judge halves one probe's score. It is the judge this Rubrica ships,
    from the suite template folder RUBRICA_SUITE_DIR names, and index.json records its
    sha256, so 06-dataset stays current and smoke replays it (the whole-dataset rule)."""
    _edit(
        run.dataset_judge_dir / "rubrica_judge.py",
        '"score": score,',
        f'"score": score / 2 if item["name"] == "{NORTH}" else score,',
    )
    ship_judge_copy(run, "rubrica_judge.py", tmp_path / "suite", monkeypatch)
    assert cli("smoke", "--run", run.root).exit_code == 1
    report = read_json(run.replay_report)
    assert report["ok"] is False
    not_ok = [
        (i, j, case["scenario_id"], probe["name"])
        for i, case in enumerate(report["cases"])
        for j, probe in enumerate(case["probes"])
        if probe["ok"] is not True
    ]
    assert [(sid, name) for _, _, sid, name in not_ok] == [(PLAN, NORTH)]
    expected = [_not_ok(run, *where) for where in not_ok]
    assert replay_differences(run) == expected
    assert check_replay(run) == expected
    assert cli("check-refs", "--run", run.root) == Result(1, f"{expected[0]}\n", "")


def test_each_probe_that_is_not_ok_is_a_finding(run, cli):
    """A replay edited by hand: two probes not ok, with the scores that give it."""
    assert cli("smoke", "--run", run.root).exit_code == 0
    report = read_json(run.replay_report)
    for i, j in ((0, 0), (1, 1)):
        probe = report["cases"][i]["probes"][j]
        probe.update(judged=probe["rescored"] / 2, ok=False)
    report["ok"] = False
    write_json(run.replay_report, report)
    expected = [
        _not_ok(
            run, i, j, report["cases"][i]["scenario_id"], report["cases"][i]["probes"][j]["name"]
        )
        for i, j in ((0, 0), (1, 1))
    ]
    assert check_replay(run) == expected
    assert replay_differences(run) == expected


def test_replay_differences_are_the_not_ok_rule_alone(run, cli):
    """A replay of another dataset, with a case missing, is check_replay's to name."""
    assert replay_differences(run) == []
    assert cli("smoke", "--run", run.root).exit_code == 0
    assert replay_differences(run) == []
    report = read_json(run.replay_report)
    report["cases"].pop()
    report["dataset_index_sha256"] = "0" * 64
    write_json(run.replay_report, report)
    assert len(check_replay(run)) == 2
    assert replay_differences(run) == []
    run.replay_report.write_text("{not json", encoding="utf-8")
    assert replay_differences(run) == []
