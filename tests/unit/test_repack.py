"""`rubrica repack`: a run's target pack replaced after intake.

intake copies a target pack into the run's 00-pack/ and records the sha256 of
each file in the manifest's pack.files. repack replaces that copy with a new
pack, for example one whose parser was fixed, rewrites pack.files, and appends
one line to decisions.md. It reads and checks the new pack as intake does, and
it loads the pack's modules, before it changes anything. The new copy is
written into a temporary folder of the run and then swapped with 00-pack/, so
the run never lacks a whole pack.

Each test builds the toy artifact run (tests/toy_artifact.py) through
calibrate, so every verdict is current, and repacks it with an edited copy of
the toy pack.
"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from rubrica import cli as rubrica_cli
from rubrica import repack as repack_module
from rubrica.artifacts import is_temp_name, read_json, sha256_of, write_json
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from tests.artifact_graphs import TOY_CONTEXT, copy_toy_pack
from tests.toy import build_toy_run
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run

PLAN, QUIET = ARTIFACT_SIDS
STAMP = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"

# An edit to the toy parser that moves scores: it drops the summary's note, so
# scn-quiet's references no longer come back whole, and both verdicts fail.
DROP_NOTE = ('fields = {"note": lines["note"]} if "note" in lines else {}', "fields = {}")
# An edit to the toy parser that moves no score, so calibrate still passes.
COMMENT = ('OUT = "out"\n', 'OUT = "out"  # repacked\n')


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
    """The toy artifact run through calibrate: every verdict is current and passes."""
    return build_toy_artifact_run(tmp_path / "runs", upto="calibrate")


def _new_pack(tmp_path: Path, *edits: tuple[str, str, str]) -> Path:
    """-> a copy of the toy pack, with each (file name, old, new) edit made in it."""
    pack = copy_toy_pack(tmp_path / "new-pack")
    for name, old, new in edits:
        path = pack / name
        text = path.read_text(encoding="utf-8")
        assert text.count(old) == 1, f"fixture-cannot-reach: {old!r} is not once in {name}"
        path.write_text(text.replace(old, new), encoding="utf-8")
    return pack


def _repack(cli, run: RunPaths, pack: Path, reason: str = "the parser is fixed") -> Result:
    return cli("repack", "--run", run.root, "--pack", pack, "--reason", reason)


def _tree(folder: Path) -> dict[str, bytes]:
    """-> {path: bytes} for every file under `folder`, by its POSIX path relative to it."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _bytecode(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("__pycache__"))


def _decisions(run: RunPaths) -> list[str]:
    if not run.decisions.exists():
        return []
    return run.decisions.read_text(encoding="utf-8").splitlines()


def _snapshot(run: RunPaths) -> tuple:
    """-> what a refused repack must leave as it was: 00-pack/, the manifest,
    decisions.md, and the names at the run root (so no temporary folder is left)."""
    decisions = run.decisions.read_bytes() if run.decisions.exists() else None
    pack = _tree(run.pack_dir) if run.pack_dir.exists() else None
    names = sorted(p.name for p in run.root.iterdir())
    return pack, run.manifest.read_bytes(), decisions, names


def _temp_entries(run: RunPaths) -> list[str]:
    return sorted(p.name for p in run.root.iterdir() if is_temp_name(p.name))


def _recorded(run: RunPaths) -> dict[str, str]:
    return read_json(run.manifest)["pack"]["files"]


def _calibration_note(run: RunPaths) -> str:
    return (
        f"note: the calibration verdicts may be out of date; run rubrica calibrate --run {run.root}"
    )


# -- a repack that changes the pack ------------------------------------------------


def test_a_context_only_repack_keeps_every_verdict_current(run, tmp_path, cli):
    """No pack function reads a context file, so no verdict records one: after
    the repack, check-refs is clean, and repack says nothing about calibrate."""
    pack = _new_pack(tmp_path, (TOY_CONTEXT, "at least one item", "one item or more"))
    result = _repack(cli, run, pack, "a clearer area guide")
    assert result.exit_code == 0, result
    assert result.stdout == f"{TOY_CONTEXT}\n"
    assert result.stderr == ""

    assert _tree(run.pack_dir) == _tree(pack)
    assert _recorded(run) == {name: sha256_of(run.pack_dir / name) for name in _tree(run.pack_dir)}
    [line] = _decisions(run)
    expected = rf"- {STAMP} repack: {re.escape(TOY_CONTEXT)} changed -- a clearer area guide"
    assert re.fullmatch(expected, line)
    assert _temp_entries(run) == []

    checked = cli("check-refs", "--run", run.root)
    assert checked.exit_code == 0, checked
    assert checked.stdout == ""


def test_a_parser_change_puts_every_verdict_out_of_date_and_calibrate_notes_what_moved(
    run, tmp_path, cli
):
    pack = _new_pack(tmp_path, ("parse_output.py", *DROP_NOTE))
    result = _repack(cli, run, pack)
    assert result.exit_code == 0, result
    assert result.stdout == "parse_output.py\n"
    assert result.stderr == f"{_calibration_note(run)}\n"
    assert _tree(run.pack_dir) == _tree(pack)
    # load_pack ran on the new copy, and it writes no bytecode there.
    assert _bytecode(run.pack_dir) == []
    assert _temp_entries(run) == []

    checked = cli("check-refs", "--run", run.root)
    assert checked.exit_code == 1, checked
    lines = checked.stdout.splitlines()
    for sid in ARTIFACT_SIDS:
        prefix = f"[refs] {run.calibration(sid)}: the calibration verdict is out of date: "
        assert any(line.startswith(prefix) for line in lines), (sid, lines)

    calibrated = cli("calibrate", "--run", run.root)
    assert calibrated.exit_code == 1, calibrated
    assert calibrated.stderr.splitlines() == [
        f"note: calibration of {PLAN} now fails",
        f"note: calibration of {QUIET} changed: reference_a 1.0 -> 0.666667",
        f"note: calibration of {QUIET} changed: reference_b 1.0 -> 0.666667",
        f"note: calibration of {QUIET} changed: wrong_q-one 0.333333 -> 0.0",
        f"note: calibration of {QUIET} changed: wrong_q-area 0.6 -> 0.3",
        f"note: calibration of {QUIET} now fails",
    ]
    # Against the verdicts it just wrote, nothing moved, so there is no note.
    again = cli("calibrate", "--run", run.root)
    assert again.exit_code == 1, again
    assert again.stderr == ""


def test_calibrate_notes_come_in_the_order_of_the_scenarios_not_sorted_order(run, tmp_path, cli):
    """02-scenarios.json lists scn-quiet first here, so the scenario order is not the
    sorted order, and calibrate's notes after the repack follow the scenario order."""
    listed = read_json(run.scenarios)
    listed["scenarios"].reverse()
    write_json(run.scenarios, listed)
    assert [scenario["id"] for scenario in listed["scenarios"]] == [QUIET, PLAN]
    assert _repack(cli, run, _new_pack(tmp_path, ("parse_output.py", *DROP_NOTE))).exit_code == 0

    calibrated = cli("calibrate", "--run", run.root)
    assert calibrated.exit_code == 1, calibrated
    assert calibrated.stderr.splitlines() == [
        f"note: calibration of {QUIET} changed: reference_a 1.0 -> 0.666667",
        f"note: calibration of {QUIET} changed: reference_b 1.0 -> 0.666667",
        f"note: calibration of {QUIET} changed: wrong_q-one 0.333333 -> 0.0",
        f"note: calibration of {QUIET} changed: wrong_q-area 0.6 -> 0.3",
        f"note: calibration of {QUIET} now fails",
        f"note: calibration of {PLAN} now fails",
    ]


def test_a_target_change_also_points_to_check_refs(run, tmp_path, cli):
    pack = _new_pack(tmp_path, ("target.json", '"count": 0.05', '"count": 0.06'))
    result = _repack(cli, run, pack, "a smaller count penalty")
    assert result.exit_code == 0, result
    assert result.stdout == "target.json\n"
    assert result.stderr.splitlines() == [
        _calibration_note(run),
        f"note: target.json changed; run rubrica check-refs --run {run.root} and repair what "
        "it reports",
    ]


def test_an_added_and_a_removed_file_are_changed_names(run, tmp_path):
    pack = _new_pack(tmp_path)
    (pack / "render_echo.py").unlink()
    (pack / "context" / "notes" / "more.txt").write_text("More notes.\n", encoding="utf-8")
    changed = repack_module.repack(run, pack, "no echo; one more note")
    assert changed == ["context/notes/more.txt", "render_echo.py"]
    assert _tree(run.pack_dir) == _tree(pack)
    assert sorted(_recorded(run)) == sorted(_tree(pack))
    [line] = _decisions(run)
    assert line.endswith(
        " repack: context/notes/more.txt, render_echo.py changed -- no echo; one more note"
    )


def test_a_copy_edited_in_place_is_recorded_by_a_repack_with_the_same_files(run, tmp_path, cli):
    """00-pack/ was edited after intake, so check-refs reports it changed, and
    calibrate refuses the pack. A repack with the same files is not identical:
    the manifest still records the old file, and the repack records the new one."""
    old, new = COMMENT
    copy = run.pack_dir / "parse_output.py"
    copy.write_text(copy.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    assert _tree(run.pack_dir) == _tree(pack)

    result = _repack(cli, run, pack, "record the parser edited in place")
    assert result.exit_code == 0, result
    assert result.stdout == "parse_output.py\n"
    assert _recorded(run)["parse_output.py"] == sha256_of(copy)
    checked = cli("check-refs", "--run", run.root)
    assert "pack has changed since intake" not in checked.stdout


def test_a_name_that_is_not_printable_is_written_as_a_json_string(run, tmp_path, cli):
    """A stray file in 00-pack/ goes with the old copy. Its name holds a line
    break, so it is written as a JSON string: decisions.md stays one line per entry."""
    stray = "stray\nname"
    (run.pack_dir / stray).write_text("left here by hand\n", encoding="utf-8")
    result = _repack(cli, run, _new_pack(tmp_path), "remove a stray file")
    assert result.exit_code == 0, result
    assert result.stdout == f"{json.dumps(stray)}\n"
    assert result.stderr == ""
    [line] = _decisions(run)
    assert line.endswith(f" repack: {json.dumps(stray)} changed -- remove a stray file")
    assert not (run.pack_dir / stray).exists()


# -- a repack that changes nothing ---------------------------------------------------


def test_an_identical_pack_is_0_with_a_note_and_changes_nothing(run, tmp_path, cli):
    """Identical after the skips intake applies: a __pycache__ and a .DS_Store,
    in the new pack or in 00-pack/, at the top or under context/, are neither
    copied nor compared."""
    assert cli("decide", "--run", run.root, "--note", "gate 3 held").exit_code == 0
    pack = _new_pack(tmp_path)
    (pack / "__pycache__").mkdir()
    (pack / "__pycache__" / "parse_output.cpython-313.pyc").write_bytes(b"\x00")
    for folder in (pack, pack / "context", run.pack_dir, run.pack_dir / "context"):
        (folder / ".DS_Store").write_bytes(b"\x00")
    before = _snapshot(run)
    result = _repack(cli, run, pack)
    assert result.exit_code == 0, result
    assert result.stdout == ""
    assert result.stderr == "note: the new pack is identical; nothing changed\n"
    assert _snapshot(run) == before


def test_a_pack_with_no_target_json_is_2_and_changes_nothing(run, tmp_path, cli):
    pack = _new_pack(tmp_path)
    (pack / "target.json").unlink()
    before = _snapshot(run)
    result = _repack(cli, run, pack)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert "has no target.json" in result.stderr
    assert _snapshot(run) == before


def test_a_pack_whose_module_does_not_import_is_2_and_changes_nothing(run, tmp_path, cli):
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    with (pack / "parse_output.py").open("a", encoding="utf-8") as handle:
        handle.write('\nraise ValueError("broken at import")\n')
    before = _snapshot(run)
    result = _repack(cli, run, pack)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert "importing it raised ValueError: broken at import" in result.stderr
    assert _snapshot(run) == before
    assert _bytecode(run.root) == []


def test_a_run_with_no_pack_is_2(tmp_path, cli):
    run = build_toy_run(tmp_path / "runs", upto="intake")
    assert not run.pack_dir.exists()
    before = _snapshot(run)
    result = _repack(cli, run, _new_pack(tmp_path))
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert "the run has no pack; repack replaces one" in result.stderr
    assert _snapshot(run) == before


def test_a_pack_field_with_no_00_pack_folder_is_2(run, tmp_path, cli):
    shutil.rmtree(run.pack_dir)
    assert "pack" in read_json(run.manifest)
    before = _snapshot(run)
    result = _repack(cli, run, _new_pack(tmp_path))
    no_pack = f"the run has no pack; repack replaces one, and {run.pack_dir} is not a folder"
    assert result == Result(2, "", f"error: {no_pack}\n")
    assert _snapshot(run) == before


def test_a_00_pack_folder_with_no_pack_field_is_2(run, tmp_path, cli):
    manifest = read_json(run.manifest)
    del manifest["pack"]
    write_json(run.manifest, manifest)
    assert run.pack_dir.is_dir()
    before = _snapshot(run)
    result = _repack(cli, run, _new_pack(tmp_path))
    no_pack = f"the run has no pack; repack replaces one, and {run.manifest} has no pack field"
    assert result == Result(2, "", f"error: {no_pack}\n")
    assert _snapshot(run) == before


@pytest.mark.parametrize("pack", ["", "   "], ids=["empty", "blank"])
def test_a_blank_pack_is_2(run, cli, pack):
    """Path("") is the current folder, so a blank --pack is refused before anything is read."""
    before = _snapshot(run)
    assert _repack(cli, run, pack) == Result(2, "", "error: --pack must not be empty or blank\n")
    assert _snapshot(run) == before


@pytest.mark.parametrize(
    "reason",
    ["", "   ", "two\nlines", "a carriage\rreturn", "caf\udce9"],
    ids=["empty", "blank", "newline", "carriage-return", "not-utf-8"],
)
def test_a_reason_that_is_blank_not_one_line_or_not_utf_8_is_2(run, tmp_path, cli, reason):
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    before = _snapshot(run)
    result = _repack(cli, run, pack, reason)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert "repack's reason (--reason)" in result.stderr
    assert _snapshot(run) == before


@pytest.mark.parametrize(
    ("reason", "text"),
    [
        ("   ", "repack's reason (--reason) cannot be empty"),
        (
            "two\nlines",
            "repack's reason (--reason) cannot contain a line break; decisions.md is one line "
            "per entry",
        ),
        (
            "caf\udce9",
            "repack's reason (--reason) is not valid UTF-8; decisions.md is a UTF-8 file",
        ),
    ],
    ids=["blank", "newline", "not-utf-8"],
)
def test_repack_reason_texts_are_unchanged(run, tmp_path, cli, reason, text):
    """repack's reason is checked by manifest.checked_line, which rule shares,
    and its three texts are the ones repack gave before."""
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    assert _repack(cli, run, pack, reason) == Result(2, "", f"error: {text}\n")


# -- a failure on the way ------------------------------------------------------------


def _rename_failing_at(monkeypatch, *numbers: int) -> list[tuple[Path, Path]]:
    """Make the os.rename calls numbered `numbers`, from 1, raise -> every call's (src, dst).

    A call that fails raises OSError EIO, `injected at rename N`, and moves nothing.
    """
    real_rename = os.rename
    calls: list[tuple[Path, Path]] = []

    def rename(src, dst, *args, **kwargs):
        calls.append((Path(src), Path(dst)))
        if len(calls) in numbers:
            raise OSError(errno.EIO, f"injected at rename {len(calls)}")
        return real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "rename", rename)
    return calls


def _refuse_the_manifest_write(monkeypatch) -> None:
    def refuse(path, payload):
        raise OSError(errno.ENOSPC, "injected at the manifest write")

    monkeypatch.setattr(repack_module, "write_json", refuse)


def test_a_failure_at_the_second_rename_puts_the_old_pack_back(run, tmp_path, cli, monkeypatch):
    """The first rename moves 00-pack/ aside, and the second moves the new copy
    in. When the second fails, the old copy goes back, and the staged copy is
    removed: 00-pack/ and the manifest are byte-identical to before, and the
    error says so after the OSError's text."""
    pack = _new_pack(tmp_path, ("parse_output.py", *DROP_NOTE))
    before = _snapshot(run)
    calls = _rename_failing_at(monkeypatch, 2)
    result = _repack(cli, run, pack)
    monkeypatch.undo()
    assert result == Result(2, "", "error: [Errno 5] injected at rename 2; the run is unchanged\n")
    assert calls[0][0] == run.pack_dir
    assert calls[1][1] == run.pack_dir
    assert _snapshot(run) == before


def test_a_failed_manifest_write_puts_the_old_pack_back(run, tmp_path, cli, monkeypatch):
    pack = _new_pack(tmp_path, ("parse_output.py", *DROP_NOTE))
    before = _snapshot(run)
    _refuse_the_manifest_write(monkeypatch)
    result = _repack(cli, run, pack)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert "injected at the manifest write" in result.stderr
    assert _snapshot(run) == before


def test_a_put_back_that_fails_says_where_the_old_pack_is(run, tmp_path, cli, monkeypatch):
    """The second rename fails, and so does the put-back of the old copy: 00-pack/
    is gone, the old copy is aside, and the manifest still records it. The staged
    copy is removed."""
    pack = _new_pack(tmp_path, ("parse_output.py", *DROP_NOTE))
    old, manifest = _tree(run.pack_dir), run.manifest.read_bytes()
    calls = _rename_failing_at(monkeypatch, 2, 3)
    result = _repack(cli, run, pack)
    monkeypatch.undo()
    aside = calls[0][1]
    assert calls[2] == (aside, run.pack_dir)
    assert result == Result(
        2,
        "",
        f"error: repack could not put the old pack back in {run.pack_dir}: [Errno 5] injected "
        f"at rename 3. The old pack is in {aside}, and the manifest still records it; move it "
        "back to 00-pack by hand\n",
    )
    assert not run.pack_dir.exists()
    assert _tree(aside) == old
    assert run.manifest.read_bytes() == manifest
    assert _temp_entries(run) == [aside.name]


def test_a_put_back_that_cannot_move_the_new_copy_out_says_00_pack_still_holds_it(
    run, tmp_path, cli, monkeypatch
):
    """The manifest write fails, and so does the put-back's first rename, which
    moves the new copy out of 00-pack/ so that the old copy can go back: 00-pack/
    still holds the new copy, the old copy is aside, and the manifest still
    records the old one."""
    pack = _new_pack(tmp_path, ("parse_output.py", *DROP_NOTE))
    old, manifest = _tree(run.pack_dir), run.manifest.read_bytes()
    _refuse_the_manifest_write(monkeypatch)
    calls = _rename_failing_at(monkeypatch, 3)
    result = _repack(cli, run, pack)
    monkeypatch.undo()
    aside = calls[0][1]
    assert calls[2][0] == run.pack_dir
    assert result == Result(
        2,
        "",
        f"error: repack could not put the old pack back in {run.pack_dir}: [Errno 5] injected "
        f"at rename 3. 00-pack/ still holds the new copy. The old pack is in {aside}, and the "
        "manifest still records it; remove 00-pack/, then move the old pack back to 00-pack by "
        "hand\n",
    )
    assert _tree(run.pack_dir) == _tree(pack)
    assert _tree(aside) == old
    assert run.manifest.read_bytes() == manifest
    assert _temp_entries(run) == [aside.name]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_old_copy_that_cannot_be_removed_is_left_with_a_note(run, tmp_path, cli):
    """The old copy's context/notes/ cannot be written to, so its one file cannot
    be removed. The repack is done, the old copy is left at the run root, where
    run-summary lists it as a stray temp entry, and a note on stderr names it. The
    note does not change the exit code."""
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    (run.pack_dir / "context" / "notes").chmod(0o555)
    result = _repack(cli, run, pack)
    [left] = _temp_entries(run)
    aside = run.root / left
    # Writable again, so that tmp_path can be removed.
    (aside / "context" / "notes").chmod(0o755)
    assert re.fullmatch(r"\.00-pack\.old\.[0-9a-f]+\.tmp", left)
    assert result.exit_code == 0, result
    assert result.stdout == "parse_output.py\n"
    note, calibration = result.stderr.splitlines()
    error = r"\[Errno 13\] Permission denied: '[^']*area-guide\.txt'"
    assert re.fullmatch(rf"note: could not remove {re.escape(str(aside))}: {error}", note)
    assert calibration == _calibration_note(run)
    assert _tree(run.pack_dir) == _tree(pack)
    assert _recorded(run)["parse_output.py"] == sha256_of(pack / "parse_output.py")
    [line] = _decisions(run)
    assert line.endswith(" repack: parse_output.py changed -- the parser is fixed")


def test_a_decisions_md_that_cannot_be_appended_to_is_2_with_the_line_to_add(run, tmp_path, cli):
    """As set-limit: the manifest is written first, so the pack WAS replaced, and
    the error says so, with the line to add by hand."""
    run.decisions.mkdir()
    pack = _new_pack(tmp_path, ("parse_output.py", *DROP_NOTE))
    result = _repack(cli, run, pack, "the parser is fixed")
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert "the pack WAS replaced" in result.stderr
    line = rf"- {STAMP} repack: parse_output\.py changed -- the parser is fixed"
    assert re.search(f"add this line by hand: {line}", result.stderr)
    assert _tree(run.pack_dir) == _tree(pack)
    assert _recorded(run)["parse_output.py"] == sha256_of(pack / "parse_output.py")
    assert _temp_entries(run) == []


# -- a dataset emitted before the repack -------------------------------------------------


def test_a_repack_notes_a_dataset_emitted_with_the_old_pack(run, tmp_path, cli):
    """The note is there only when the run has a 06-dataset/, and it does not
    change the exit code."""
    note = (
        f"note: 06-dataset/ was emitted with the old pack; run rubrica emit --run {run.root} "
        "--format aeh"
    )
    first = _new_pack(tmp_path / "first", (TOY_CONTEXT, "at least one item", "one item or more"))
    result = _repack(cli, run, first, "a clearer area guide")
    assert result.exit_code == 0, result
    assert result.stderr == ""

    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    second = _new_pack(tmp_path / "second", (TOY_CONTEXT, "at least one item", "one or more items"))
    result = _repack(cli, run, second, "a shorter area guide")
    assert result.exit_code == 0, result
    assert result.stdout == f"{TOY_CONTEXT}\n"
    assert result.stderr == f"{note}\n"


def test_a_dataset_emitted_before_a_repack_is_stale_until_calibrate_and_emit_run(
    run, tmp_path, cli
):
    emitted = cli("emit", "--run", run.root, "--format", "aeh")
    assert emitted.exit_code == 0, emitted
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    assert _repack(cli, run, pack).exit_code == 0

    checked = cli("check-refs", "--run", run.root)
    assert checked.exit_code == 1, checked
    judge = run.dataset_judge_dir / "parse_output.py"
    stale = Finding(
        judge,
        "refs",
        "",
        f"judge/parse_output.py was emitted with an older pack: it hashes to "
        f"{sha256_of(judge)}, but the manifest records {_recorded(run)['parse_output.py']} for "
        f"00-pack/parse_output.py; re-run `rubrica emit --run {run.root} --format aeh`, which "
        "writes 06-dataset/ again",
    )
    assert str(stale) in checked.stdout.splitlines()

    calibrated = cli("calibrate", "--run", run.root)
    assert calibrated.exit_code == 0, calibrated
    assert calibrated.stderr == ""
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    clean = cli("check-refs", "--run", run.root)
    assert clean.exit_code == 0, clean
    assert clean.stdout == ""
