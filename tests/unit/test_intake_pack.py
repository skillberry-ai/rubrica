"""intake --pack: a target pack copied into the run as 00-pack/, its hashes in the manifest.

Both intake paths take the pack. Intake checks it with pack.read_pack_target,
which imports nothing, and it refuses a pack directory that holds any entry
other than the pack's own files, a context/ folder and __pycache__. It copies
each file under context/ too, and refuses a link, a name outside the rule, or
too many or too big files there. A refused pack leaves nothing behind: no run on
the --input path, and the run as it was on the --run path.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
from datetime import UTC, datetime

import pytest
from jsonschema import Draft202012Validator

from rubrica import cli, intake, refs
from rubrica.artifacts import read_json, sha256_of
from rubrica.pack import (
    CONTEXT_DIR,
    CONTEXT_MAX_BYTES,
    CONTEXT_MAX_FILES,
    OPTIONAL_FILES,
    PACK_FILES,
    PackError,
    read_pack_target,
)
from rubrica.paths import RunPaths
from rubrica.validate import schema_dir, validate_stage
from tests.artifact_graphs import TOY_CONTEXT, TOY_PACK, copy_toy_pack
from tests.toy_artifact import build_toy_artifact_run, nest_deeply
from tests.unit.test_admit import _surveyed_and_triaged
from tests.unit.test_cli_calibrate import _as_directory, _as_fifo, _as_link_to_a_device

NOW = datetime(2026, 12, 13, 9, 0, 0, tzinfo=UTC)

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0


def _input(tmp_path):
    path = tmp_path / "src" / "api.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"tools": []}), encoding="utf-8")
    return path


def _intake_argv(tmp_path, runs_dir, *extra):
    return [
        "intake",
        "--input",
        str(_input(tmp_path)),
        "--runs-dir",
        str(runs_dir),
        "--target-name",
        "toy",
        "--target-interface",
        "files",
        *extra,
    ]


def _edit_target(root, edit):
    path = root / "target.json"
    target = json.loads(path.read_text(encoding="utf-8"))
    edit(target)
    path.write_text(json.dumps(target), encoding="utf-8")


def _the_one_run(runs_dir):
    runs = sorted(runs_dir.iterdir())
    assert len(runs) == 1, runs
    return RunPaths(runs[0])


def _files_under(root):
    """-> the POSIX path, relative to `root`, of each file under `root`, sorted."""
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def test_intake_copies_the_pack_and_records_hashes(tmp_path, capsys):
    pack = copy_toy_pack(tmp_path / "pack")
    (pack / "__pycache__").mkdir()
    (pack / "__pycache__" / "parse_output.cpython-313.pyc").write_bytes(b"not a real cache")
    runs_dir = tmp_path / "runs"

    code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))

    assert code == 0, capsys.readouterr().err
    run = _the_one_run(runs_dir)
    # The toy pack has every known file and one context file, so the copy holds
    # all six, and no cache.
    names = sorted([*PACK_FILES, *OPTIONAL_FILES, TOY_CONTEXT])
    assert _files_under(run.pack_dir) == names
    for name in names:
        assert (run.pack_dir / name).read_bytes() == (pack / name).read_bytes()
    manifest = read_json(run.manifest)
    assert manifest["pack"] == {"files": {name: sha256_of(pack / name) for name in names}}
    assert validate_stage(run, "intake") == []
    assert refs.check_all(run) == []


def test_intake_copies_and_records_context_files(tmp_path):
    run = build_toy_artifact_run(tmp_path / "runs", upto="intake")
    source = TOY_PACK / TOY_CONTEXT
    assert (run.pack_dir / TOY_CONTEXT).read_bytes() == source.read_bytes()
    assert read_json(run.manifest)["pack"]["files"][TOY_CONTEXT] == sha256_of(source)
    assert validate_stage(run, "intake") == []
    assert refs.check_all(run) == []


def _context_link(pack):
    path = pack / CONTEXT_DIR / "link.txt"
    path.symlink_to(pack / "target.json")
    return path, "is a symbolic link", contextlib.nullcontext([])


def _context_folder_link(pack):
    """context/ itself is a link, to a folder of good files outside the pack."""
    outside = pack.parent / "outside"
    outside.mkdir()
    (outside / "note.txt").write_text("a note\n", encoding="utf-8")
    path = pack / CONTEXT_DIR
    shutil.rmtree(path)
    path.symlink_to(outside, target_is_directory=True)
    return path, "is a symbolic link", contextlib.nullcontext([])


def _context_fifo(pack):
    path = pack / CONTEXT_DIR / "pipe.txt"
    path.write_text("", encoding="utf-8")
    return path, "is not a regular file", _as_fifo(path)


def _context_named(name):
    def make(pack):
        path = pack / CONTEXT_DIR / name
        path.write_text("a note\n", encoding="utf-8")
        return path, "is not a valid context file name", contextlib.nullcontext([])

    return make


def _context_folder_named(name):
    def make(pack):
        path = pack / CONTEXT_DIR / name
        path.mkdir()
        (path / "note.txt").write_text("a note\n", encoding="utf-8")
        return path, "is not a valid context file name", contextlib.nullcontext([])

    return make


def _context_a_file(pack):
    path = pack / CONTEXT_DIR
    shutil.rmtree(path)
    path.write_text("a note\n", encoding="utf-8")
    return path, "is not a directory", contextlib.nullcontext([])


@pytest.mark.parametrize(
    "bad",
    [
        _context_link,
        _context_folder_link,
        _context_fifo,
        _context_named("bad name.txt"),
        _context_named("bad:name.txt"),
        _context_folder_named("bad notes"),
        # Each case would hold it at annotations.yaml, a name the harness reads.
        _context_named("annotations.yaml"),
        _context_a_file,
    ],
    ids=[
        "a symlink",
        "a linked context folder",
        "a fifo",
        "bad name.txt",
        "bad:name.txt",
        "a bad folder name",
        "a reserved case name",
        "context a file",
    ],
)
def test_intake_refuses_a_bad_context_entry(tmp_path, capsys, bad):
    """On --input: exit 2, naming the entry, and no run is minted. A FIFO is never waited on."""
    pack = copy_toy_pack(tmp_path / "pack")
    (pack / CONTEXT_DIR).mkdir(exist_ok=True)
    path, words, watch = bad(pack)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()

    with watch as blocked:
        code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))

    captured = capsys.readouterr()
    assert not blocked, "the open of the FIFO blocked until a writer came"
    assert code == 2, captured.out
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert "context" in captured.err
    assert f"{path} {words}" in captured.err
    assert list(runs_dir.iterdir()) == []


@pytest.mark.skipif(_running_as_root, reason="root reads a chmod 000 folder")
@pytest.mark.parametrize(
    "folder, mode, named",
    [
        ("context", 0o000, "context"),
        ("context/notes", 0o000, "context/notes"),
        # Listed, but not searched: the lstat of the file in it fails.
        ("context/notes", 0o444, TOY_CONTEXT),
    ],
    ids=["context", "subfolder", "subfolder-not-searchable"],
)
def test_intake_refuses_a_context_folder_it_cannot_read(tmp_path, capsys, folder, mode, named):
    """On --input: exit 2, naming the entry it could not read, and no run is minted."""
    pack = copy_toy_pack(tmp_path / "pack")
    path = pack / folder
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()

    path.chmod(mode)
    try:
        code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))
    finally:
        path.chmod(0o755)

    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert f"{pack / named} cannot be read" in captured.err
    assert "Traceback" not in captured.err
    assert list(runs_dir.iterdir()) == []


def test_intake_run_refuses_a_bad_context_entry(tmp_path, capsys):
    """On --run: exit 2 by name, and the run is left as it was."""
    run = _surveyed_and_triaged(tmp_path)
    pack = copy_toy_pack(tmp_path / "pack")
    (pack / CONTEXT_DIR).mkdir(exist_ok=True)
    path, words, _ = _context_link(pack)

    code = cli.main(["intake", "--run", str(run.root), "--pack", str(pack)])

    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert f"{path} {words}" in captured.err
    assert not run.manifest.exists()
    assert not run.pack_dir.exists()
    assert not run.inputs_dir.exists()


def _too_many_context_files(pack):
    for i in range(CONTEXT_MAX_FILES + 1):
        (pack / CONTEXT_DIR / f"note-{i:03d}.txt").write_text("a note\n", encoding="utf-8")
    return f"{pack} has more than {CONTEXT_MAX_FILES} files under context/"


def _too_big_context_file(pack):
    path = pack / CONTEXT_DIR / "big.txt"
    path.write_bytes(b"x" * (CONTEXT_MAX_BYTES + 1))
    return f"{path} is {CONTEXT_MAX_BYTES + 1} bytes"


@pytest.mark.parametrize("over", [_too_many_context_files, _too_big_context_file])
def test_intake_refuses_a_context_over_its_limits(tmp_path, capsys, over):
    pack = copy_toy_pack(tmp_path / "pack")
    (pack / CONTEXT_DIR).mkdir(exist_ok=True)
    words = over(pack)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()

    code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))

    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert words in captured.err
    assert list(runs_dir.iterdir()) == []


def test_intake_takes_a_context_at_its_limits(tmp_path, capsys):
    """CONTEXT_MAX_FILES files, one of them CONTEXT_MAX_BYTES bytes, in nested folders."""
    pack = copy_toy_pack(tmp_path / "pack")
    shutil.rmtree(pack / CONTEXT_DIR, ignore_errors=True)
    (pack / CONTEXT_DIR / "a" / "b").mkdir(parents=True)
    (pack / CONTEXT_DIR / "big.txt").write_bytes(b"x" * CONTEXT_MAX_BYTES)
    for i in range(CONTEXT_MAX_FILES - 1):
        (pack / CONTEXT_DIR / "a" / "b" / f"note-{i:03d}.txt").write_text(
            f"note {i}\n", encoding="utf-8"
        )
    runs_dir = tmp_path / "runs"

    code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))

    assert code == 0, capsys.readouterr().err
    run = _the_one_run(runs_dir)
    recorded = [n for n in read_json(run.manifest)["pack"]["files"] if n.startswith("context/")]
    assert len(recorded) == CONTEXT_MAX_FILES
    assert _files_under(run.pack_dir / CONTEXT_DIR) == _files_under(pack / CONTEXT_DIR)
    assert validate_stage(run, "intake") == []
    assert refs.check_all(run) == []


def test_intake_skips_pycache_in_context(tmp_path, capsys):
    """Python writes __pycache__/ beside a module it imports, at any depth, and intake
    copies none. The files beside it are copied."""
    pack = copy_toy_pack(tmp_path / "pack")
    (pack / CONTEXT_DIR / "notes").mkdir(parents=True, exist_ok=True)
    (pack / CONTEXT_DIR / "notes" / "kept.txt").write_text("kept\n", encoding="utf-8")
    for parent in (pack / CONTEXT_DIR, pack / CONTEXT_DIR / "notes"):
        folder = parent / "__pycache__"
        folder.mkdir()
        (folder / "helper.cpython-313.pyc").write_bytes(b"not a real cache")
    runs_dir = tmp_path / "runs"

    code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))

    assert code == 0, capsys.readouterr().err
    run = _the_one_run(runs_dir)
    want = [f"context/{n}" for n in _files_under(pack / CONTEXT_DIR) if "__pycache__" not in n]
    assert "context/notes/kept.txt" in want
    recorded = read_json(run.manifest)["pack"]["files"]
    assert sorted(n for n in recorded if n.startswith("context/")) == want
    assert not [p for p in run.pack_dir.rglob("__pycache__")]
    assert refs.check_all(run) == []


def test_intake_skips_ds_store_at_the_top_and_in_context(tmp_path, capsys):
    """macOS Finder writes .DS_Store into a folder it shows: at the top of the pack,
    and at any depth under context/. intake copies none and records none, and
    refuses none as a file that is not a pack file. The files beside it are copied."""
    pack = copy_toy_pack(tmp_path / "pack")
    (pack / CONTEXT_DIR / "notes").mkdir(parents=True, exist_ok=True)
    for folder in (pack, pack / CONTEXT_DIR, pack / CONTEXT_DIR / "notes"):
        (folder / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    runs_dir = tmp_path / "runs"

    code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))

    assert code == 0, capsys.readouterr().err
    run = _the_one_run(runs_dir)
    recorded = read_json(run.manifest)["pack"]["files"]
    assert sorted(n for n in recorded if n.startswith("context/")) == [TOY_CONTEXT]
    assert not [n for n in recorded if n.endswith(".DS_Store")]
    assert not [p for p in run.pack_dir.rglob(".DS_Store")]
    assert refs.check_all(run) == []


def _no_target(pack):
    (pack / "target.json").unlink()


def _unknown_file(pack):
    (pack / "notes.txt").write_text("a note", encoding="utf-8")


def _input_main_type(pack):
    _edit_target(pack, lambda t: t.update(main_type="brief"))


@pytest.mark.parametrize(
    "breakage,named",
    [
        (_no_target, "target.json"),
        (_unknown_file, "notes.txt"),
        (_input_main_type, "main_type"),
    ],
)
def test_intake_refuses_a_bad_pack_and_leaves_no_run(tmp_path, capsys, breakage, named):
    pack = copy_toy_pack(tmp_path / "pack")
    breakage(pack)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()

    code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert named in captured.err
    assert list(runs_dir.iterdir()) == []


def test_intake_refuses_a_target_nested_too_deep_by_name(tmp_path, capsys):
    """Exit 2 with one message on target.json. Measured before: the cli backstop's
    exit 2, "intake --input raised RecursionError", and a traceback."""
    pack = copy_toy_pack(tmp_path / "pack")
    nest_deeply(pack / "target.json", "artifact_types", "item", "enums", "kind")
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()

    code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err == (
        f"error: {pack / 'target.json'}: target.json nests deeper than the checks can read\n"
    )
    assert list(runs_dir.iterdir()) == []


def test_intake_refuses_a_pack_that_is_not_a_directory(tmp_path, capsys):
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()

    code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(tmp_path / "no-such-pack")))

    captured = capsys.readouterr()
    assert code == 2
    assert "no-such-pack" in captured.err
    assert list(runs_dir.iterdir()) == []


@pytest.mark.parametrize("name", [*PACK_FILES, *OPTIONAL_FILES])
@pytest.mark.parametrize("make", [_as_fifo, _as_directory, _as_link_to_a_device])
def test_intake_refuses_a_pack_file_that_is_not_a_regular_file(tmp_path, capsys, make, name):
    """On --input: exit 2 by name, and no run is minted. A FIFO is never waited on."""
    pack = copy_toy_pack(tmp_path / "pack")
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    path = pack / name

    with make(path) as blocked:
        code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(pack)))

    captured = capsys.readouterr()
    assert not blocked, "the open of the FIFO blocked until a writer came"
    assert code == 2, captured.out
    assert captured.out == ""
    assert f"{path} is not a regular file" in captured.err
    assert list(runs_dir.iterdir()) == []


@pytest.mark.parametrize("name", [*PACK_FILES, *OPTIONAL_FILES, TOY_CONTEXT])
def test_intake_mints_no_run_when_the_copy_cannot_read_a_pack_file(
    tmp_path, monkeypatch, capsys, name
):
    """On --input: a pack file can change after the check, and then the copy's
    own read refuses it. Here that read raises PackError for one file. Then it
    is exit 2, and the runs directory holds no new entry. Measured before: exit
    2, and the runs directory held a run with 00-inputs/ filled and no
    manifest, since the copy ran after the run was minted and nothing removed
    it."""
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    real_read = intake.read_pack_file

    def read_or_refuse(path):
        if path == TOY_PACK / name:
            raise PackError(f"{path} stopped being a regular file")
        return real_read(path)

    monkeypatch.setattr(intake, "read_pack_file", read_or_refuse)
    code = cli.main(_intake_argv(tmp_path, runs_dir, "--pack", str(TOY_PACK)))

    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert captured.err == f"error: {TOY_PACK / name} stopped being a regular file\n"
    assert list(runs_dir.iterdir()) == []


@pytest.mark.parametrize("name", [*PACK_FILES, *OPTIONAL_FILES])
@pytest.mark.parametrize("make", [_as_fifo, _as_directory, _as_link_to_a_device])
def test_intake_run_refuses_a_pack_file_that_is_not_a_regular_file(tmp_path, capsys, make, name):
    """On --run: exit 2 by name, and the run is left as it was. A FIFO is never waited on."""
    run = _surveyed_and_triaged(tmp_path)
    pack = copy_toy_pack(tmp_path / "pack")
    path = pack / name

    with make(path) as blocked:
        code = cli.main(["intake", "--run", str(run.root), "--pack", str(pack)])

    captured = capsys.readouterr()
    assert not blocked, "the open of the FIFO blocked until a writer came"
    assert code == 2, captured.out
    assert captured.out == ""
    assert f"{path} is not a regular file" in captured.err
    assert not run.manifest.exists()
    assert not run.pack_dir.exists()
    assert not run.inputs_dir.exists()


@pytest.mark.parametrize("name", [*PACK_FILES, *OPTIONAL_FILES, TOY_CONTEXT])
@pytest.mark.parametrize("make", [_as_fifo, _as_directory, _as_link_to_a_device])
def test_copy_pack_refuses_a_file_that_is_swapped_after_the_check(
    tmp_path, monkeypatch, make, name
):
    """The copy reads each file itself, without a blocking open, so a swap cannot outrun the check.

    _pack_files checks each file with a stat and then reads target.json. Here
    the file is swapped as that read returns, so only the copy's own read can
    refuse it. It must refuse it by name before 00-pack/ is made.
    """
    pack = copy_toy_pack(tmp_path / "pack")
    run = RunPaths(tmp_path / "run")
    run.root.mkdir()
    path = pack / name
    swapped = contextlib.ExitStack()
    blocked = []  # one entry per swap: the list that make() gives

    def check_then_swap(root):
        target = read_pack_target(root)
        blocked.append(swapped.enter_context(make(path)))
        return target

    monkeypatch.setattr(intake, "read_pack_target", check_then_swap)
    with swapped, pytest.raises(PackError, match=f"{re.escape(str(path))} is not a regular file"):
        intake.copy_pack(pack, run)

    assert len(blocked) == 1, "the file is swapped once, after the check"
    assert not blocked[0], "the open of the FIFO blocked until a writer came"
    assert not run.pack_dir.exists()


def test_intake_without_a_pack_is_unchanged(tmp_path, capsys):
    runs_dir = tmp_path / "runs"

    assert cli.main(_intake_argv(tmp_path, runs_dir)) == 0, capsys.readouterr().err

    run = _the_one_run(runs_dir)
    assert "pack" not in read_json(run.manifest)
    assert not run.pack_dir.exists()


def test_run_accepts_pack(tmp_path, capsys):
    run = _surveyed_and_triaged(tmp_path)
    scratch = RunPaths(tmp_path / "scratch")
    scratch.root.mkdir()
    expected = intake.copy_pack(TOY_PACK, scratch)

    code = cli.main(["intake", "--run", str(run.root), "--pack", str(TOY_PACK)])

    assert code == 0, capsys.readouterr().err
    assert read_json(run.manifest)["pack"] == expected
    assert _files_under(run.pack_dir) == sorted(expected["files"])
    assert validate_stage(run, "intake") == []
    assert refs.check_all(run) == []


def test_admit_from_triage_refuses_a_bad_pack_and_writes_nothing(tmp_path, capsys):
    run = _surveyed_and_triaged(tmp_path)
    pack = copy_toy_pack(tmp_path / "pack")
    _unknown_file(pack)

    code = cli.main(["intake", "--run", str(run.root), "--pack", str(pack)])

    captured = capsys.readouterr()
    assert code == 2
    assert "notes.txt" in captured.err
    assert not run.manifest.exists()
    assert not run.pack_dir.exists()
    assert not run.inputs_dir.exists()


def test_admit_from_triage_removes_its_pack_copy_when_admission_fails(tmp_path, monkeypatch):
    """The run goes back to how it was, so the same call can be made again."""
    run = _surveyed_and_triaged(tmp_path)

    def fail(*args, **kwargs):
        raise OSError("the disk is full")

    monkeypatch.setattr(intake, "register", fail)
    with pytest.raises(OSError, match="the disk is full"):
        intake.admit_from_triage(run, pack=TOY_PACK)
    assert not run.manifest.exists()
    assert not run.pack_dir.exists()
    assert not run.inputs_dir.exists()

    monkeypatch.undo()
    assert intake.admit_from_triage(run, pack=TOY_PACK) == []
    assert read_json(run.manifest)["pack"]["files"].keys() == {
        *PACK_FILES,
        *OPTIONAL_FILES,
        TOY_CONTEXT,
    }


def test_admit_from_triage_leaves_a_pack_directory_it_did_not_make(tmp_path):
    """A 00-pack/ already in the run is refused before anything is written, and kept."""
    run = _surveyed_and_triaged(tmp_path)
    run.pack_dir.mkdir()
    (run.pack_dir / "target.json").write_text("{}", encoding="utf-8")

    with pytest.raises(FileExistsError, match="00-pack"):
        intake.admit_from_triage(run, pack=TOY_PACK)
    assert (run.pack_dir / "target.json").read_text(encoding="utf-8") == "{}"
    assert not run.manifest.exists()
    assert not run.inputs_dir.exists()


def test_copy_pack_refuses_a_bad_pack_with_a_pack_error(tmp_path):
    pack = copy_toy_pack(tmp_path / "pack")
    _unknown_file(pack)
    run = RunPaths(tmp_path / "run")
    run.root.mkdir()

    with pytest.raises(PackError, match="notes.txt"):
        intake.copy_pack(pack, run)
    assert not run.pack_dir.exists()


def test_manifest_pack_file_names_match_the_pack_module():
    schema = read_json(schema_dir() / "manifest-0.1.json")
    files = schema["properties"]["pack"]["properties"]["files"]
    assert files["propertyNames"] == {
        "anyOf": [
            {"enum": list(PACK_FILES + OPTIONAL_FILES)},
            {"pattern": r"\Acontext/[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*\Z"},
        ]
    }
    assert files["required"] == list(PACK_FILES)


@pytest.mark.parametrize(
    "name, accepted",
    [
        *[(name, True) for name in PACK_FILES + OPTIONAL_FILES],
        (TOY_CONTEXT, True),
        ("context/a", True),
        ("context/.context/A-Z_0.9.md", True),
        # The rule refuses it (pack.context_name_problem), and the pattern cannot.
        ("context/annotations.yaml", True),
        ("notes.txt", False),
        ("context", False),
        ("context/", False),
        ("context//a", False),
        ("context/a/", False),
        ("/context/a", False),
        ("context/bad name.txt", False),
        ("context/bad:name.txt", False),
        ("context\\a", False),
        # Python's $ matches before a trailing newline, and \Z does not.
        ("context/a\n", False),
    ],
)
def test_manifest_schema_accepts_context_names(name, accepted):
    """The enum of PACK_FILES and OPTIONAL_FILES still holds, and a context name passes too.

    The pattern cannot refuse a '.', '..' or '__pycache__' segment, or a first
    segment after context/ that is a reserved case name. check-refs does
    (tests/unit/test_refs_pack.py).
    """
    schema = read_json(schema_dir() / "manifest-0.1.json")
    names = schema["properties"]["pack"]["properties"]["files"]["propertyNames"]
    assert Draft202012Validator(names).is_valid(name) is accepted
