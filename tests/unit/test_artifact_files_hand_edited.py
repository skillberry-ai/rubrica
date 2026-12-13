"""Every subcommand that reads the artifact files survives a hand edit of each.

The files an artifact run adds are `00-pack/target.json`, an instance's
`task.json` and its `reference_*.json`. Each is edited by hand here in two ways:
nested deeper than a recursive walk in Python can read (json.loads still reads
it, so the run stays readable), and a JSON array where an object belongs. Then
each subcommand that reads the file runs on the toy artifact run. None may
raise. The exit code is the contract's: check-refs exits 1 with a line that
names the file, the two reports exit 0, and intake --pack exits 2 with a
message that names target.json.

Measured before the nesting fixes: a deep target.json made check-refs,
gate-brief --gate 2 and run-summary print one [internal] RecursionError line,
and a deep task.json or reference made check-refs do the same.
"""

from __future__ import annotations

import json
import shutil

import pytest

from rubrica.artifacts import read_json, sha256_of, write_json
from rubrica.cli import main
from rubrica.paths import RunPaths
from tests.artifact_graphs import copy_toy_pack
from tests.toy_artifact import build_toy_artifact_run, nest_deeply, nest_reached_by

PLAN = "scn-plan"


def _rehash_target(run) -> None:
    manifest = read_json(run.manifest)
    manifest["pack"]["files"]["target.json"] = sha256_of(run.pack_target)
    write_json(run.manifest, manifest)


def _deep_target(run):
    nest_deeply(run.pack_target, "artifact_types", "item", "enums", "kind")
    _rehash_target(run)
    return run.pack_target


def _array_target(run):
    run.pack_target.write_text("[]", encoding="utf-8")
    _rehash_target(run)
    return run.pack_target


def _deep_task(run):
    nest_reached_by(run.artifact_task(PLAN))
    return run.artifact_task(PLAN)


def _array_task(run):
    run.artifact_task(PLAN).write_text("[]", encoding="utf-8")
    return run.artifact_task(PLAN)


def _deep_reference(run):
    nest_deeply(run.reference_b(PLAN), "records", 0, "fields", "name")
    return run.reference_b(PLAN)


def _array_reference(run):
    run.reference_a(PLAN).write_text("[]", encoding="utf-8")
    return run.reference_a(PLAN)


EDITS = [_deep_target, _array_target, _deep_task, _array_task, _deep_reference, _array_reference]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The toy artifact run, built once; each case edits a copy."""
    return build_toy_artifact_run(tmp_path_factory.mktemp("toy") / "runs")


def _copy(built, tmp_path):
    root = tmp_path / built.root.name
    shutil.copytree(built.root, root)
    return RunPaths(root)


def _assert_no_raise(captured) -> None:
    assert "[internal]" not in captured.out
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("edit", EDITS, ids=[e.__name__.lstrip("_") for e in EDITS])
def test_check_refs_names_the_edited_file(built, tmp_path, capsys, edit):
    run = _copy(built, tmp_path)
    assert main(["check-refs", "--run", str(run.root)]) == 0, "the baseline"
    capsys.readouterr()
    path = edit(run)

    assert main(["check-refs", "--run", str(run.root)]) == 1
    captured = capsys.readouterr()
    _assert_no_raise(captured)
    assert captured.out
    assert any(line.startswith(f"[refs] {path}") for line in captured.out.splitlines())


@pytest.mark.parametrize("edit", EDITS, ids=[e.__name__.lstrip("_") for e in EDITS])
@pytest.mark.parametrize(
    "argv",
    [["gate-brief", "--gate", "2"], ["run-summary", "-o", "page.html"]],
    ids=["gate-brief-2", "run-summary"],
)
def test_the_reports_exit_clean(built, tmp_path, capsys, edit, argv):
    run = _copy(built, tmp_path)
    edit(run)
    args = [arg if arg != "page.html" else str(tmp_path / "page.html") for arg in argv]
    assert main([args[0], "--run", str(run.root), *args[1:]]) == 0
    _assert_no_raise(capsys.readouterr())


@pytest.mark.parametrize("shape", ["deep", "array"])
def test_intake_refuses_the_target_by_name(tmp_path, capsys, shape):
    pack = copy_toy_pack(tmp_path / "pack")
    if shape == "deep":
        nest_deeply(pack / "target.json", "artifact_types", "item", "enums", "kind")
    else:
        (pack / "target.json").write_text("[]", encoding="utf-8")
    source = tmp_path / "src" / "api.json"
    source.parent.mkdir()
    source.write_text(json.dumps({"tools": []}), encoding="utf-8")
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()

    code = main(
        [
            "intake",
            "--input",
            str(source),
            "--runs-dir",
            str(runs_dir),
            "--target-name",
            "toy",
            "--target-interface",
            "files",
            "--pack",
            str(pack),
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    _assert_no_raise(captured)
    assert captured.err.startswith(f"error: {pack / 'target.json'}: ")
    assert list(runs_dir.iterdir()) == []
