"""Importing agent-eval-harness run folders as trials (rubrica.harness_runs).

Every test runs on the toy trials run (tests/harness_run.py): the toy artifact
run, emitted with `emit --format aeh` and replayed, with its two cases
`scn-plan` and `scn-quiet`. The harness run folders are written by
write_harness_run, under tmp_path, outside the run. A FIFO or a link a test
makes is inside tmp_path too.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path

import pytest

from rubrica import cli as rubrica_cli
from rubrica import harness_runs
from rubrica.artifacts import read_json, sha256_of
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.harness_runs import find_run_folders, plan_import, write_import
from rubrica.paths import RunPaths
from rubrica.validate import validate_artifact
from tests.harness_run import build_toy_trials_run, render_toy_files, write_harness_run
from tests.toy_artifact import ARTIFACT_SIDS

PLAN, QUIET = ARTIFACT_SIDS
NO_RECORD = (
    "the harness wrote no usable run record here, so collect the run again or leave the folder out"
)
_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0
_ROOT_SKIP = "root reads a chmod-000 file, so it is not unreadable"


@pytest.fixture
def run(tmp_path) -> RunPaths:
    return build_toy_trials_run(tmp_path / "runs")


@pytest.fixture
def harness(tmp_path) -> Path:
    """The folder the harness run folders of a test are written in."""
    folder = tmp_path / "harness"
    folder.mkdir()
    return folder


def _reference_a(run: RunPaths, sid: str = PLAN) -> dict[str, str]:
    """-> the files an agent writes for `sid`'s reference_a: what the judge scores 1.0."""
    return render_toy_files(run, sid, read_json(run.reference_a(sid)))


def _write(run: RunPaths, parent: Path, run_id: str = "t1", cases=None, **options) -> Path:
    """-> a harness run folder whose one case, by default, is scn-plan's reference_a."""
    if cases is None:
        cases = {PLAN: _reference_a(run)}
    return write_harness_run(parent, run_id, run.dataset_cases_dir, cases, **options)


def _import(run: RunPaths, *paths: Path) -> tuple[harness_runs.ImportPlan, list[str]]:
    plan = plan_import(run, list(paths))
    return plan, write_import(run, plan)


def _trial(run: RunPaths, tid: str = "t1", sid: str = PLAN) -> dict:
    return read_json(run.trial(tid, sid))


def _paths(run: RunPaths, tid: str = "t1", sid: str = PLAN) -> list[str]:
    return [entry["path"] for entry in _trial(run, tid, sid)["files"]]


def _case_sha256(run: RunPaths, sid: str = PLAN) -> dict[str, str]:
    """-> the sha256 of each file of the toy case `sid` but its annotations.yaml, by its path."""
    case = run.dataset_case(sid)
    return {
        rel: sha256_of(case / rel) for rel in ("brief.md", "input.yaml", "notes/area-guide.txt")
    }


def _tree(root: Path) -> dict[str, bytes]:
    """-> every entry under `root`, by its path relative to `root`, with its bytes."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else b"<dir>"
        for path in sorted(root.rglob("*"))
    }


def _no_record(path: Path, why: str) -> str:
    return f"{path}: {why}; {NO_RECORD}"


def _rewrite(path: Path, edit) -> None:
    """Apply `edit` to the JSON document at `path`, and write it back as the harness does."""
    document = json.loads(path.read_text(encoding="utf-8"))
    edit(document)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


# -- finding run folders ---------------------------------------------------------
def test_a_run_folder_path_is_taken_alone(run, harness):
    t1 = _write(run, harness, "t1")
    _write(run, harness, "t2")
    # A run folder is taken alone, even when a run folder sits inside it.
    _write(run, t1, "inner")
    assert find_run_folders([t1]) == [t1]


def test_a_parent_folder_gives_its_run_folders_in_name_order(run, tmp_path):
    first, second = tmp_path / "b-first", tmp_path / "a-second"
    for name in ("t2", "t10", "t1"):
        _write(run, first, name)
    _write(run, second, "t3")
    (first / "notes").mkdir()
    (first / "notes" / "run_result.json").write_text("{}", encoding="utf-8")
    (first / "readme.txt").write_text("not a run\n", encoding="utf-8")
    # By name within a PATH, and in the order the PATHs are given.
    assert find_run_folders([first, second]) == [
        first / "t1",
        first / "t10",
        first / "t2",
        second / "t3",
    ]


def test_the_same_run_folder_given_twice_is_taken_once(run, harness):
    t1 = _write(run, harness, "t1")
    assert find_run_folders([harness, t1]) == [t1]


@pytest.mark.parametrize("shape", ["absent", "empty", "no cases", "no run_result", "linked"])
def test_a_path_with_no_run_folder_is_exit_2(run, harness, shape):
    path = harness / "runs"
    if shape != "absent":
        path.mkdir()
    if shape == "no cases":
        (path / "run_result.json").write_text("{}", encoding="utf-8")
    if shape == "no run_result":
        (path / "cases").mkdir()
    if shape == "linked":
        # A run_result.json that is a link is not the regular file a run folder holds.
        real = _write(run, harness, "real")
        (path / "cases").mkdir()
        (path / "run_result.json").symlink_to(real / "run_result.json")
    with pytest.raises(UsageError) as caught:
        find_run_folders([path])
    assert str(caught.value) == (
        f"{path} holds no harness run folder (a folder with run_result.json and cases/)"
    )


@pytest.mark.parametrize("names", [("t1", "t1"), ("T1", "t1")])
def test_two_run_folders_with_one_name_are_exit_2_and_write_nothing(run, tmp_path, names):
    """Two names that differ only in case are one folder of 07-trials/ on macOS."""
    first = _write(run, tmp_path / "a", names[0])
    second = _write(run, tmp_path / "b", names[1])
    with pytest.raises(UsageError) as caught:
        plan_import(run, [tmp_path / "a", tmp_path / "b"])
    assert str(caught.value) == (
        f"two harness run folders are named {names[0]}: {first} and {second}; each trial "
        "needs its own run id"
    )
    assert not run.trials_dir.exists()


@pytest.mark.parametrize("alone", [True, False])
def test_a_run_folder_name_that_is_not_safe_is_exit_2(run, harness, alone):
    folder = _write(run, harness, "bad name")
    with pytest.raises(UsageError) as caught:
        plan_import(run, [folder if alone else harness])
    assert str(caught.value) == (
        "the harness run folder name 'bad name' cannot be a trial id: use letters, digits, "
        "'.', '_' and '-', starting with a letter or digit"
    )
    assert not run.trials_dir.exists()


# -- run records the import cannot use -------------------------------------------
def test_a_missing_collection_is_exit_2(run, harness):
    folder = _write(run, harness, collection=False)
    with pytest.raises(UsageError) as caught:
        plan_import(run, [folder])
    assert str(caught.value) == _no_record(folder / "collection.json", "it is missing")
    assert not run.trials_dir.exists()


@pytest.mark.parametrize(
    ("name", "text", "why"),
    [
        ("collection.json", "[]", "it is not a JSON object"),
        ("collection.json", '{"scn-plan": 3}', "its entry for scn-plan is not an object"),
        (
            "collection.json",
            '{"scn-plan": {"out": "3"}}',
            "its count of out for scn-plan is not a whole number",
        ),
        (
            "collection.json",
            '{"scn-plan": {"out": 3, "_modified": true}}',
            "its count of _modified for scn-plan is not a whole number",
        ),
        (
            "collection.json",
            '{"scn-plan": {"out": 3, "_unlistable": "out/sub"}}',
            "its _unlistable for scn-plan is not a list of strings",
        ),
        ("run_result.json", '{"exit_code": 0}', "its per_case is not an object"),
        (
            "run_result.json",
            '{"per_case": {"scn-plan": []}}',
            "its per_case entry for scn-plan is not an object",
        ),
        (
            "run_result.json",
            '{"per_case": {"scn-plan": {"exit_code": true}}}',
            "its per_case entry for scn-plan has no integer exit_code",
        ),
        (
            "run_result.json",
            '{"per_case": {"scn-plan": {"exit_code": 0, "cost_usd": "0.01"}}}',
            "the cost_usd of its per_case entry for scn-plan is not a number or null",
        ),
        (
            "run_result.json",
            '{"per_case": {"scn-plan": {"exit_code": 0, "token_usage": [10, 5]}}}',
            "the token_usage of its per_case entry for scn-plan is not an object or null",
        ),
    ],
)
def test_a_collection_that_is_not_an_object_is_exit_2(run, harness, name, text, why):
    """And every other shape of the two records that the import cannot read."""
    folder = _write(run, harness)
    (folder / name).write_text(text, encoding="utf-8")
    with pytest.raises(UsageError) as caught:
        plan_import(run, [folder])
    assert str(caught.value) == _no_record(folder / name, why)
    assert not run.trials_dir.exists()


@pytest.mark.parametrize("name", ["collection.json", "run_result.json"])
def test_a_record_that_is_not_json_is_exit_2(run, harness, name):
    folder = _write(run, harness)
    (folder / name).write_text("{", encoding="utf-8")
    with pytest.raises(UsageError) as caught:
        plan_import(run, [folder])
    assert str(caught.value) == _no_record(
        folder / name,
        "it is not JSON: Expecting property name enclosed in double quotes: line 1 column 2 "
        "(char 1)",
    )
    assert not run.trials_dir.exists()


def test_a_collection_that_is_a_fifo_is_exit_2_and_never_read(run, harness):
    folder = _write(run, harness, collection=False)
    os.mkfifo(folder / "collection.json")
    with pytest.raises(UsageError) as caught:
        plan_import(run, [folder])
    assert str(caught.value) == _no_record(folder / "collection.json", "it is not a regular file")


def test_planning_changes_nothing(run, harness):
    folder = _write(
        run,
        harness,
        cases={PLAN: _reference_a(run), "scn-ghost": {"out/a": "a"}},
        inputs={"scn-ghost": None},
    )
    before = (_tree(run.root), _tree(harness))
    plan = plan_import(run, [folder])
    assert [(t.trial_id, t.scenario_id) for t in plan.trials] == [("t1", PLAN)]
    assert (_tree(run.root), _tree(harness)) == before


# -- what an imported trial holds ------------------------------------------------
def test_import_copies_the_files_the_judge_is_given(run, harness):
    files = _reference_a(run)
    # The harness's own files in the case folder are not the agent's output.
    harness_files = {"stdout.log": "ran\n", "events.json": "[]\n", "run_result.json": "{}\n"}
    folder = _write(run, harness, cases={PLAN: {**files, **harness_files}})
    plan, notes = _import(run, folder)
    assert (plan.findings, plan.notes, notes) == ([], [], [])
    assert run.stored_trials() == [("t1", PLAN)]

    stored = run.trial_files("t1", PLAN)
    assert sorted(_tree(stored)) == ["out", "out/i1.txt", "out/i2.txt", "out/summary.txt"]
    for rel in files:
        assert (stored / rel).read_bytes() == (folder / "cases" / PLAN / rel).read_bytes()
    record = _trial(run)
    assert record == {
        "schema_version": "0.1",
        "trial_id": "t1",
        "scenario_id": PLAN,
        "source": str(folder.resolve()),
        "exit_code": 0,
        "error": None,
        "error_class": None,
        "duration_s": 1.0,
        "cost_usd": 0.01,
        "token_usage": {"input": 10, "output": 5},
        "input_sha256": sha256_of(run.dataset_case(PLAN) / "input.yaml"),
        "case_sha256": _case_sha256(run),
        "files": [
            {"path": rel, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
            for rel, text in files.items()
        ],
        "unscorable": None,
    }
    # In record order: the order the harness's score.py puts them in the judge's record.
    assert _paths(run) == ["out/i1.txt", "out/i2.txt", "out/summary.txt"]


def test_an_import_records_every_case_file_but_annotations(run, harness):
    """The harness gives the agent each file of the case but annotations.yaml, which
    holds the task and the seed for the judge. The digests are index.json's."""
    _import(run, _write(run, harness, cases={PLAN: _reference_a(run), QUIET: {}}))
    assert (run.dataset_case(PLAN) / "annotations.yaml").is_file()
    for sid in (PLAN, QUIET):
        assert _trial(run, sid=sid)["case_sha256"] == _case_sha256(run, sid), sid
        assert harness_runs.case_digests(run, sid) == _case_sha256(run, sid), sid
    index = read_json(run.dataset_index)["files"]
    assert _case_sha256(run) == {
        rel: index[f"cases/{PLAN}/{rel}"]
        for rel in ("brief.md", "input.yaml", "notes/area-guide.txt")
    }


def _break_index(run: RunPaths, index: str) -> None:
    """Make 06-dataset/index.json one that cannot be used: `index` is its text, or "missing"."""
    if index == "missing":
        run.dataset_index.unlink()
    else:
        run.dataset_index.write_text(index, encoding="utf-8")


BROKEN_INDEXES = ["{not json", '{"files": {"../x": "0"}}', "missing"]


@pytest.mark.parametrize("index", BROKEN_INDEXES)
def test_the_case_digests_of_an_index_that_cannot_be_used_are_none(run, index):
    """None, and not {}, which is a case the index lists no file of. check_dataset
    names such an index, and its fix is to emit again."""
    assert harness_runs.case_digests(run, "scn-ghost") == {}
    _break_index(run, index)
    assert harness_runs.case_digests(run, PLAN) is None


@pytest.mark.parametrize("index", BROKEN_INDEXES)
def test_an_import_while_the_index_cannot_be_used_records_no_case_digests(run, harness, index):
    """So the trial is held to its input.yaml only, as a trial imported before the
    import recorded case_sha256 is. smoke itself writes no such trial: check_dataset
    names the index first, and smoke then imports nothing."""
    _break_index(run, index)
    _import(run, _write(run, harness))
    record = _trial(run)
    assert "case_sha256" not in record
    assert record["input_sha256"] == sha256_of(run.dataset_case(PLAN) / "input.yaml")
    assert validate_artifact(run.trial("t1", PLAN), "trial") == []


def test_every_case_of_a_run_folder_is_one_trial(run, harness):
    folder = _write(run, harness, cases={QUIET: _reference_a(run, QUIET), PLAN: _reference_a(run)})
    plan, _ = _import(run, folder)
    assert [(t.trial_id, t.scenario_id) for t in plan.trials] == [("t1", PLAN), ("t1", QUIET)]
    assert run.stored_trials() == [("t1", PLAN), ("t1", QUIET)]


def test_modified_files_are_copied_and_pruned(run, harness):
    files = _reference_a(run)
    modified = {
        "_modified/notes.md": "kept\n",
        "_modified/hooksX.md": "pruned: starts with hooks\n",
        "_modified/.work/a": "pruned: under .work\n",
        "_modified/subagents/s.md": "pruned: under subagents\n",
    }
    folder = _write(run, harness, cases={PLAN: {**files, **modified}}, modified={PLAN: 4})
    _import(run, folder)
    assert _paths(run) == [*files, "_modified/notes.md"]
    stored = run.trial_files("t1", PLAN) / "_modified" / "notes.md"
    assert stored.read_text(encoding="utf-8") == "kept\n"
    assert _trial(run)["unscorable"] is None


def test_symlinks_and_fifos_are_skipped(run, harness, tmp_path):
    files = _reference_a(run)
    folder = _write(run, harness)
    out = folder / "cases" / PLAN / "out"
    (out / "link.txt").symlink_to(out / "i1.txt")
    os.mkfifo(out / "pipe")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "secret.txt").write_text("not the agent's\n", encoding="utf-8")
    (out / "linked").symlink_to(elsewhere)
    _import(run, folder)
    assert _paths(run) == list(files)
    assert _trial(run)["unscorable"] is None


def test_a_modified_that_is_a_link_to_another_folder_copies_nothing(run, harness, tmp_path):
    """_modified/ as a link to a folder outside the case is not read: what it points at
    is not the case's. Python 3.13's rglob follows a link it is called on, so without
    the guard each file there would be copied, as _modified/<rel>."""
    files = _reference_a(run)
    folder = _write(run, harness, modified={PLAN: 2})
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "sub").mkdir(parents=True)
    (elsewhere / "secret.txt").write_text("not the agent's\n", encoding="utf-8")
    (elsewhere / "sub" / "deep.txt").write_text("not the agent's either\n", encoding="utf-8")
    (folder / "cases" / PLAN / "_modified").symlink_to(elsewhere)
    _import(run, folder)
    assert _paths(run) == list(files)
    assert not (run.trial_files("t1", PLAN) / "_modified").exists()
    assert _trial(run)["unscorable"] is None


def test_a_single_file_output_is_nested_as_the_harness_nests_it(run, harness):
    folder = _write(
        run, harness, cases={PLAN: {"report.md/report.md": "# Plan\n"}}, outputs=("report.md",)
    )
    _import(run, folder)
    assert _paths(run) == ["report.md/report.md"]
    stored = run.trial_files("t1", PLAN) / "report.md" / "report.md"
    assert stored.read_text(encoding="utf-8") == "# Plan\n"
    assert _trial(run)["unscorable"] is None


def test_a_binary_file_is_copied_as_it_is(run, harness):
    folder = _write(run, harness, cases={PLAN: {"out/i9.txt": b"\xff\xfe\x00not text"}})
    _import(run, folder)
    stored = run.trial_files("t1", PLAN) / "out" / "i9.txt"
    assert stored.read_bytes() == b"\xff\xfe\x00not text"


# -- case folders that are not imported ------------------------------------------
def test_a_case_that_is_not_in_the_dataset_is_skipped_with_one_note(run, harness):
    """A case of no dataset case, and a case run_result.json does not list: one line."""
    folder = _write(
        run,
        harness,
        cases={PLAN: _reference_a(run), "scn-ghost": {"out/a.txt": "a\n"}, QUIET: {}},
        inputs={"scn-ghost": b"title: ghost\n"},
    )
    _rewrite(folder / "run_result.json", lambda doc: doc["per_case"].pop(QUIET))
    plan, notes = _import(run, folder)
    assert plan.notes == [
        f"note: {folder}: skipped 2 case folder(s) that are not imported: scn-ghost, scn-quiet"
    ]
    assert (plan.findings, notes) == ([], [])
    assert run.stored_trials() == [("t1", PLAN)]


def test_a_case_folder_that_is_a_link_is_skipped_with_the_note(run, harness, tmp_path):
    """cases/<sid> as a link to a case folder elsewhere is not read: what it points at is
    not the run folder's, as for a _modified/ that is a link. run_result.json lists the
    case, so the link alone is why it is skipped, with the note for the run folder."""
    folder = _write(run, harness, cases={QUIET: _reference_a(run, QUIET)})
    elsewhere = _write(run, tmp_path / "elsewhere", "t1")
    (folder / "cases" / PLAN).symlink_to(elsewhere / "cases" / PLAN)
    _rewrite(
        folder / "run_result.json",
        lambda doc: doc["per_case"].update({PLAN: {"exit_code": 0}}),
    )
    plan, notes = _import(run, folder)
    assert plan.notes == [f"note: {folder}: skipped 1 case folder(s) that are not imported: {PLAN}"]
    assert (plan.findings, notes) == ([], [])
    assert run.stored_trials() == [("t1", QUIET)]


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        (
            {"exit_code": 1, "error": "workspace missing: /tmp/ws"},
            " (workspace missing: /tmp/ws)",
        ),
        ({"exit_code": 1, "error": "Traceback:\n  boom"}, " (Traceback: boom)"),
        ({"exit_code": 1}, ""),
        # A lone surrogate, as json.loads gives a `\ud800` escape, is shown escaped.
        ({"exit_code": 1, "error": "bad \ud800 byte"}, " (bad \\ud800 byte)"),
    ],
)
def test_a_hook_stopped_trial_names_the_pack_fix(run, harness, extra, why):
    """A case folder with no input.yaml: the harness stopped the case before the agent
    ran, when a hook failed, say. When the target pack's files cause it, a new run
    fails the same way until the pack is fixed, so the finding says that first."""
    folder = _write(run, harness, inputs={PLAN: None}, per_case_extra={PLAN: extra})
    plan, notes = _import(run, folder)
    assert plan.findings == [
        Finding(
            run.trial_dir("t1", PLAN),
            "smoke",
            "",
            f"trial t1 of {PLAN} has no input.yaml: the harness did not run the case{why}; "
            "if the target pack's files cause it, fix the pack with rubrica repack and "
            "rubrica emit --format aeh first; then run the case again and import it",
        )
    ]
    assert (plan.trials, notes) == ([], [])
    assert not run.trials_dir.exists()


def test_a_changed_input_is_a_finding_and_not_imported(run, harness):
    folder = _write(
        run,
        harness,
        cases={PLAN: _reference_a(run), QUIET: _reference_a(run, QUIET)},
        inputs={PLAN: b'{"title": "An earlier brief"}\n'},
    )
    plan, _ = _import(run, folder)
    assert plan.findings == [
        Finding(
            run.trial_dir("t1", PLAN),
            "smoke",
            "",
            f"trial t1 of {PLAN} answered a different input.yaml than "
            f"06-dataset/cases/{PLAN}/input.yaml; run the case again and import it",
        )
    ]
    assert run.stored_trials() == [("t1", QUIET)]


# -- trials the judge would not run on -------------------------------------------
def test_unlistable_makes_the_trial_unscorable(run, harness):
    folder = _write(run, harness, unlistable={PLAN: ["out/sub", "out/x.txt"]})
    _import(run, folder)
    record = _trial(run)
    assert record["unscorable"] == (
        "collection.json lists paths the harness could not collect: out/sub, out/x.txt"
    )
    # Imported all the same, with the files that are there.
    assert _paths(run) == list(_reference_a(run))


def test_an_empty_unlistable_is_not_unscorable(run, harness):
    folder = _write(run, harness, unlistable={PLAN: []})
    _import(run, folder)
    assert _trial(run)["unscorable"] is None


def test_a_count_mismatch_makes_the_trial_unscorable(run, harness):
    folder = _write(run, harness, counts={PLAN: {"out": 5}})
    _import(run, folder)
    assert _trial(run)["unscorable"] == (
        "collection.json counts 5 file(s) under out, and the run folder holds 3"
    )


def test_a_declared_output_that_is_not_there_is_a_count_mismatch(run, harness):
    folder = _write(run, harness, counts={PLAN: {"artifacts": 2}})
    _import(run, folder)
    assert _trial(run)["unscorable"] == (
        "collection.json counts 2 file(s) under artifacts, and the run folder holds 0"
    )


@pytest.mark.parametrize("key", ["../x", "linked", "ABSOLUTE", "deep/../../out"])
def test_a_key_outside_the_case_folder_is_unscorable(run, harness, tmp_path, key):
    elsewhere = tmp_path / "x"
    elsewhere.mkdir()
    (elsewhere / "secret.txt").write_text("not the agent's\n", encoding="utf-8")
    if key == "ABSOLUTE":
        key = str(elsewhere)
    folder = _write(run, harness, counts={PLAN: {key: 1}})
    case = folder / "cases" / PLAN
    if key == "../x":
        (folder / "cases" / "x").symlink_to(elsewhere)
    if key == "linked":
        (case / "linked").symlink_to(elsewhere)
    if key == "deep/../../out":
        # Inside once the link is followed, outside as written: a stored path that
        # climbs out of files/ would be written outside it.
        (case / "one" / "two").mkdir(parents=True)
        (case / "deep").symlink_to(case / "one" / "two")
    plan, _ = _import(run, folder)
    assert _trial(run)["unscorable"] == f"the declared output {key} leaves the case folder"
    # Nothing outside the case folder is copied.
    assert _paths(run) == list(_reference_a(run))
    assert [t.scenario_id for t in plan.trials] == [PLAN]


@pytest.mark.parametrize(
    ("key", "shown"),
    [("out\u0000x", "out\\x00x"), (".", "."), ("", '""'), ("self", "self")],
    ids=["nul", "dot", "empty", "link-to-the-case"],
)
def test_a_key_that_is_not_a_path_inside_the_case_is_unscorable(run, harness, key, shown):
    """A key with a NUL is no path the disk can look up, and ".", "" and a link to the
    case folder are the case folder itself, input.yaml and all. Each is held as outside
    the case, as a `../` key is: the trial is unscorable, and nothing under the key is
    copied. The reason shows a NUL as \\x00 and the empty key as "", so it stays one
    readable line."""
    folder = _write(run, harness, counts={PLAN: {key: 1}})
    case = folder / "cases" / PLAN
    if key == "self":
        (case / "self").symlink_to(case)
    plan, _ = _import(run, folder)
    assert _trial(run)["unscorable"] == f"the declared output {shown} leaves the case folder"
    assert _paths(run) == list(_reference_a(run))
    stored = run.trial_files("t1", PLAN)
    assert sorted(p.relative_to(stored).as_posix() for p in stored.rglob("*") if p.is_file()) == (
        sorted(_reference_a(run))
    )
    assert [t.scenario_id for t in plan.trials] == [PLAN]


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        (
            {"exit_code": 1, "error_class": "provider", "error": "the provider said 529"},
            "the harness recorded an error for this case (error_class provider): the provider "
            "said 529",
        ),
        (
            {"error_class": "provider"},
            "the harness recorded an error for this case (error_class provider)",
        ),
        (
            {"exit_code": 1, "error": "hook failed:\n  after_each"},
            "the harness recorded an error for this case: hook failed: after_each",
        ),
    ],
)
def test_a_harness_error_makes_the_trial_unscorable(run, harness, extra, reason):
    folder = _write(run, harness, per_case_extra={PLAN: extra})
    _import(run, folder)
    record = _trial(run)
    assert record["unscorable"] == reason
    assert (record["error_class"], record["error"]) == (
        extra.get("error_class"),
        extra.get("error"),
    )


@pytest.mark.parametrize(
    ("options", "field", "reason"),
    [
        (
            {"per_case_extra": {PLAN: {"exit_code": 1, "error": "bad \ud800 byte"}}},
            ("error", "bad \\ud800 byte"),
            "the harness recorded an error for this case: bad \\ud800 byte",
        ),
        (
            {"per_case_extra": {PLAN: {"error_class": "infra\udfff"}}},
            ("error_class", "infra\\udfff"),
            "the harness recorded an error for this case (error_class infra\\udfff)",
        ),
        (
            {"unlistable": {PLAN: ["out/\ud800.txt"]}},
            None,
            "collection.json lists paths the harness could not collect: out/\\ud800.txt",
        ),
    ],
    ids=["error", "error_class", "unlistable"],
)
def test_a_lone_surrogate_in_the_harness_error_is_written_escaped(
    run, harness, capsys, options, field, reason
):
    """json.loads gives a `\\ud800` escape in the harness's JSON as a lone surrogate,
    which UTF-8 cannot encode, so trial.json could not hold it. The import writes it as
    the six characters `\\ud800`. The trial is unscorable, so smoke exits 1 with its
    null-trial line, and not 2: the import itself refuses nothing."""
    folder = _write(run, harness, **options)
    capsys.readouterr()
    code = rubrica_cli.main(["smoke", "--run", str(run.root), "--runs", str(folder)])
    out, err = capsys.readouterr()
    assert (code, err) == (1, ""), (code, out, err)
    null = Finding(run.trial("t1", PLAN), "smoke", "", f"trial t1 of {PLAN} has no score: {reason}")
    assert out.splitlines()[-1] == str(null)
    record = _trial(run)
    assert record["unscorable"] == reason
    if field is not None:
        assert record[field[0]] == field[1]
    assert validate_artifact(run.trial("t1", PLAN), "trial") == []


def test_the_first_reason_that_applies_is_the_one_recorded(run, harness):
    folder = _write(
        run,
        harness,
        per_case_extra={PLAN: {"error_class": "infra"}},
        unlistable={PLAN: ["out/sub"]},
        counts={PLAN: {"out": 9, "../x": 1}},
    )
    _import(run, folder)
    assert _trial(run)["unscorable"] == (
        "the harness recorded an error for this case (error_class infra)"
    )


def test_a_timeout_is_not_unscorable(run, harness):
    """Exit code -1 and no error: the harness's own rollout scores it, and so does smoke."""
    folder = _write(
        run, harness, cases={PLAN: {"out/i1.txt": "name: north\n"}}, exit_codes={PLAN: -1}
    )
    _import(run, folder)
    record = _trial(run)
    assert (record["exit_code"], record["error"], record["unscorable"]) == (-1, None, None)


def _list_one_more(monkeypatch, rel: str, data: bytes) -> None:
    """Make the import find one more regular file, `rel` under the case folder's `out/`.

    For a name this disk cannot hold: APFS, which macOS uses, refuses a name that is
    not UTF-8 and holds two names that differ only in case as one file. On Linux a
    harness folder can hold both, and Path.rglob lists a name that is not UTF-8 as
    os.listdir does, with each byte that is not UTF-8 as a lone surrogate. The file
    is listed in sorted order, as _regular_files lists every file.
    """
    listed = harness_runs._regular_files

    def regular_files(top: Path) -> list[tuple[Path, bytes]]:
        found = listed(top)
        if top.name == "out":
            found = sorted([*found, (top / rel, data)], key=lambda pair: pair[0])
        return found

    monkeypatch.setattr(harness_runs, "_regular_files", regular_files)


def test_a_file_name_that_is_not_utf_8_makes_the_trial_unscorable(run, harness, monkeypatch):
    """A name that is not UTF-8 (byte 0xe9, as Latin-1 writes "e acute") cannot be
    written into trial.json, which is UTF-8. The import finds it before anything is
    written: the trial is unscorable, its other files are stored, and trial.json is
    written. The name is shown with the byte escaped. The test adds the name through
    _list_one_more, since this disk cannot hold it."""
    folder = _write(run, harness, counts={PLAN: {"out": 4}})
    _list_one_more(monkeypatch, "caf\udce9.txt", b"a note\n")
    plan, _ = _import(run, folder)
    record = _trial(run)
    assert record["unscorable"] == (
        "the file name out/caf\\xe9.txt is not UTF-8, so it cannot be stored"
    )
    assert _paths(run) == list(_reference_a(run))
    assert validate_artifact(run.trial("t1", PLAN), "trial") == []
    assert [f.path for f in plan.trials[0].files] == list(_reference_a(run))


def test_file_names_that_differ_only_in_case_make_the_trial_unscorable(run, harness, monkeypatch):
    """out/I1.txt beside out/i1.txt: a disk that ignores case stores them as one file,
    so the record would list a file the disk no longer holds. The import finds the pair
    before anything is written: the trial is unscorable, and only the first of the two,
    in the import's order, is stored. The test adds the second name through
    _list_one_more, since this disk cannot hold both."""
    folder = _write(run, harness, counts={PLAN: {"out": 4}})
    _list_one_more(monkeypatch, "I1.txt", b"name: north\n")
    _import(run, folder)
    record = _trial(run)
    assert record["unscorable"] == (
        "the file names out/I1.txt and out/i1.txt differ only in case, and a disk that "
        "ignores case stores them as one file"
    )
    assert _paths(run) == ["out/I1.txt", "out/i2.txt", "out/summary.txt"]
    stored = run.trial_files("t1", PLAN) / "out"
    assert sorted(p.name for p in stored.iterdir()) == ["I1.txt", "i2.txt", "summary.txt"]
    assert (stored / "I1.txt").read_bytes() == b"name: north\n"
    assert validate_artifact(run.trial("t1", PLAN), "trial") == []


def test_a_file_name_with_a_control_character_makes_the_trial_unscorable(run, harness, monkeypatch):
    """macOS and Linux hold a name with a control character in it, and trial.json's
    schema refuses one in a path: a record that listed it would not be a trial record,
    and importing it again would write the same record. The import finds it before
    anything is written: the trial is unscorable, the file is not stored, and trial.json
    validates. The name is shown with the character escaped."""
    folder = _write(run, harness, counts={PLAN: {"out": 4}})
    _list_one_more(monkeypatch, "a\u0001b.txt", b"a note\n")
    _import(run, folder)
    assert _trial(run)["unscorable"] == (
        "the file name out/a\\x01b.txt holds a control character, so it cannot be stored"
    )
    assert _paths(run) == list(_reference_a(run))
    assert validate_artifact(run.trial("t1", PLAN), "trial") == []


# -- reading one file ------------------------------------------------------------
def test_read_trial_file_reads_a_path_with_a_nul_as_no_file(tmp_path):
    """os.open raises ValueError for a path with a NUL: no stored file has that name."""
    assert harness_runs.read_trial_file(tmp_path / "out\u0000x") is None


def test_read_trial_file_reads_a_name_too_long_for_the_disk_as_no_file(tmp_path):
    """300 characters, 300 bytes, is a name longer than Linux (255 bytes) or macOS (255
    UTF-16 units) holds: os.open raises ENAMETOOLONG, and no stored file has that name."""
    assert harness_runs.read_trial_file(tmp_path / ("a" * 300)) is None


def test_read_regular_raises_a_name_too_long_for_the_disk(tmp_path):
    """The reader of a harness file does not read a path the disk refuses as no file: a
    file the walk listed is there, and the import cannot read it, so it raises."""
    with pytest.raises(OSError) as raised:
        harness_runs.read_regular(tmp_path / ("a" * 300))
    assert raised.value.errno == errno.ENAMETOOLONG


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
@pytest.mark.parametrize("reader", ["read_regular", "read_trial_file"])
def test_both_readers_still_raise_an_unreadable_file(tmp_path, reader):
    """Only a path no stored file can have is no file: a file it cannot read is the
    run's, and raises."""
    path = tmp_path / "x"
    path.write_bytes(b"x")
    path.chmod(0)
    try:
        with pytest.raises(PermissionError):
            getattr(harness_runs, reader)(path)
    finally:
        path.chmod(0o644)


# -- writing ---------------------------------------------------------------------
def test_a_second_import_replaces_the_trial(run, tmp_path):
    first = _write(
        run,
        tmp_path / "first",
        cases={
            PLAN: {**_reference_a(run), "out/extra.txt": "only the first\n"},
            QUIET: _reference_a(run, QUIET),
        },
    )
    _, notes = _import(run, first)
    assert notes == []
    assert (run.trial_files("t1", PLAN) / "out" / "extra.txt").is_file()

    second = _write(run, tmp_path / "second")
    _, notes = _import(run, second)
    assert notes == ["note: trial t1 replaces the one imported before"]
    # The whole 07-trials/t1/ is replaced: its scn-quiet goes with it.
    assert not (run.trial_files("t1", PLAN) / "out" / "extra.txt").exists()
    assert run.stored_trials() == [("t1", PLAN)]
    assert _trial(run)["source"] == str(second.resolve())
    assert sorted(p.name for p in run.trials_dir.iterdir()) == ["t1"]


def test_a_run_folder_with_only_findings_still_replaces_its_trial(run, tmp_path):
    """A run folder that was read replaces its trial id even when no case of it is
    a trial: the trial imported before is not scored beside the new folder's finding."""
    _import(run, _write(run, tmp_path / "first"))
    assert run.stored_trials() == [("t1", PLAN)]
    second = _write(run, tmp_path / "second", inputs={PLAN: b'{"title": "An earlier brief"}\n'})
    plan, notes = _import(run, second)
    assert (plan.trials, [f.artifact for f in plan.findings]) == ([], [run.trial_dir("t1", PLAN)])
    assert notes == ["note: trial t1 replaces the one imported before"]
    assert run.stored_trials() == []
    assert list(run.trials_dir.iterdir()) == []
    # A trial id that was not imported before gets no note.
    _, notes = _import(run, _write(run, tmp_path / "third", "t2", inputs={PLAN: None}))
    assert notes == []
    assert not (run.trials_dir / "t2").exists()


def test_a_failed_import_leaves_the_old_trial_whole(run, tmp_path, monkeypatch):
    _import(run, _write(run, tmp_path / "first"))
    before = _tree(run.trials_dir)
    plan = plan_import(run, [_write(run, tmp_path / "second", counts={PLAN: {"out": 7}})])

    def fail(path, payload):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(harness_runs, "write_json", fail)
    with pytest.raises(OSError, match="No space left"):
        write_import(run, plan)
    # No staging folder is left, and the old trial is as it was.
    assert _tree(run.trials_dir) == before


def test_trials_of_other_ids_are_kept(run, harness):
    _import(run, _write(run, harness, "t1"))
    _import(run, _write(run, harness, "t2"))
    assert run.stored_trials() == [("t1", PLAN), ("t2", PLAN)]


def test_trial_json_validates(run, harness):
    _import(
        run,
        _write(run, harness, "t1"),
        _write(run, harness, "t2", exit_codes={PLAN: -1}, unlistable={PLAN: ["out/sub"]}),
        _write(
            run,
            harness,
            "t3",
            per_case_extra={
                PLAN: {
                    "error": "runner raised",
                    "error_class": "agent",
                    "duration_s": 0,
                    "cost_usd": None,
                    "token_usage": None,
                }
            },
        ),
    )
    stored = run.stored_trials()
    assert stored == [("t1", PLAN), ("t2", PLAN), ("t3", PLAN)]
    for tid, sid in stored:
        assert validate_artifact(run.trial(tid, sid), "trial") == [], tid


def test_a_field_the_harness_wrote_none_of_is_null(run, harness):
    folder = _write(run, harness)

    def exit_code_only(document: dict) -> None:
        document["per_case"][PLAN] = {"exit_code": 0}

    _rewrite(folder / "run_result.json", exit_code_only)
    _import(run, folder)
    record = _trial(run)
    fields = ("error", "error_class", "duration_s", "cost_usd", "token_usage")
    assert {key: record[key] for key in fields} == dict.fromkeys(fields)
    assert validate_artifact(run.trial("t1", PLAN), "trial") == []


def _standard_json(path: Path) -> dict:
    """-> the JSON at `path`, read as standard JSON: a NaN or an infinity raises."""

    def refuse(constant: str) -> None:
        raise ValueError(f"{path.name} is not standard JSON: it holds {constant}")

    return json.loads(path.read_text(encoding="utf-8"), parse_constant=refuse)


NOT_FINITE = [float("nan"), float("inf"), float("-inf")]
NOT_FINITE_IDS = ["nan", "infinity", "minus-infinity"]


@pytest.mark.parametrize("number", NOT_FINITE, ids=NOT_FINITE_IDS)
@pytest.mark.parametrize("where", ["top", "nested"])
def test_a_token_usage_that_holds_a_number_that_is_not_finite_is_null(run, harness, number, where):
    """The harness writes run_result.json with json.dump, which writes NaN and Infinity,
    and standard JSON has neither. trial.json is standard JSON: such a token_usage is
    null, and the import goes on."""
    usage = {"input": number, "output": 5}
    if where == "nested":
        usage = {"input": 10, "cache": {"read": [1, number]}}
    folder = _write(run, harness, per_case_extra={PLAN: {"token_usage": usage}})
    with pytest.raises(ValueError, match="not standard JSON"):
        _standard_json(folder / "run_result.json")
    plan, _ = _import(run, folder)
    assert [t.scenario_id for t in plan.trials] == [PLAN]
    record = _standard_json(run.trial("t1", PLAN))
    assert record["token_usage"] is None
    assert (record["duration_s"], record["cost_usd"]) == (1.0, 0.01)
    assert validate_artifact(run.trial("t1", PLAN), "trial") == []


@pytest.mark.parametrize("number", [*NOT_FINITE, 10**400], ids=[*NOT_FINITE_IDS, "int-past-float"])
@pytest.mark.parametrize("key", ["duration_s", "cost_usd"])
def test_a_duration_or_cost_that_is_not_finite_is_null(run, harness, key, number):
    """The other numeric fields get token_usage's treatment: a NaN, an infinity, or an int
    too large for a float, is null in trial.json, and the import goes on."""
    folder = _write(run, harness, per_case_extra={PLAN: {key: number}})
    _import(run, folder)
    record = _standard_json(run.trial("t1", PLAN))
    assert record[key] is None
    assert record["token_usage"] == {"input": 10, "output": 5}
    assert validate_artifact(run.trial("t1", PLAN), "trial") == []
