"""`rubrica calibrate`: the mechanical gate for one task directory, and its exit codes.

Each test writes a task directory -- task.json, seed.json, reference_a.json and
reference_b.json -- from the toy task in test_calibrate.py, and runs the command
over the toy pack (tests/fixtures/toy-artifact-pack/) or an edited copy of it.

The split under test is the exit-code contract's. A task that fails the gate,
and a task file a re-dispatch could repair, is a 1 with one finding per line on
stdout, each naming the file it blames. A pack that does not load, a file that
exists and cannot be read, and an --out the verdict must not replace are 2s:
no prompt fixes them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import rubrica.cli
from rubrica.artifacts import read_json, write_json
from rubrica.calibrate import TASK_FILES
from rubrica.cli import main
from rubrica.validate import validate_artifact
from tests.artifact_graphs import TOY_PACK, copy_toy_pack, fact
from tests.unit.test_calibrate import R1, R2, R3, _references, _render_raises, _task
from tests.unit.test_probes_falsify import SEED, _edited_pack, _graph, _item

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0
_ROOT_SKIP = "root reads a chmod-000 file or directory, so it is not unreadable"


def _task_dir(tmp_path, t=None, references=None, seed=SEED):
    """-> a task directory holding the toy task, its seed and its two references."""
    d = tmp_path / "task"
    d.mkdir()
    write_json(d / "task.json", _task() if t is None else t)
    write_json(d / "seed.json", seed)
    for key, graph in (references or _references()).items():
        write_json(d / f"{key}.json", graph)
    return d


def _run(pack, task_dir, *extra):
    return main(["calibrate", "--pack", str(pack), "--task-dir", str(task_dir), *extra])


def _lines(out):
    return out.splitlines()


def _finding(task_dir, name, message, layer="calibrate"):
    return f"[{layer}] {task_dir / name}: {message}"


# --- exit 0 ---------------------------------------------------------------------


def test_calibrate_exits_0_on_the_toy_task(tmp_path, capsys):
    d = _task_dir(tmp_path)
    code = _run(TOY_PACK, d)
    captured = capsys.readouterr()
    assert code == 0, captured
    verdict = d / "calibration.json"
    assert _lines(captured.out) == [str(verdict)]
    assert validate_artifact(verdict, "calibration") == []
    doc = read_json(verdict)
    assert doc["ok"] is True
    assert doc["task_id"] == "t-1"
    assert doc["outcome_class"] == "success"


def test_out_names_where_the_verdict_goes(tmp_path, capsys):
    d = _task_dir(tmp_path)
    out = tmp_path / "elsewhere" / "verdict.json"
    assert _run(TOY_PACK, d, "--out", str(out)) == 0
    assert _lines(capsys.readouterr().out) == [str(out)]
    assert validate_artifact(out, "calibration") == []
    assert not (d / "calibration.json").exists()


def test_the_outcome_class_reaches_the_verdict(tmp_path, capsys):
    d = _task_dir(tmp_path)
    assert _run(TOY_PACK, d, "--outcome-class", "exempt") == 0
    doc = read_json(d / "calibration.json")
    assert doc["outcome_class"] == "exempt"
    echo = next(p for p in doc["probes"] if p["name"] == "echo")
    assert echo["built"] is False
    assert "exempt" in echo["reason"]


# --- exit 1 ---------------------------------------------------------------------


def _mute_permissive(tmp_path):
    """Any one item holds the count, so mute's one item and echo's do too."""
    return TOY_PACK, _task_dir(tmp_path, t=_task(required=(fact("r1", kind="count", select={}),)))


def test_calibrate_exits_1_with_one_finding_per_line(tmp_path, capsys):
    pack, d = _mute_permissive(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    assert _lines(captured.out) == [
        str(d / "calibration.json"),
        _finding(d, "task.json", "echo scores 1.000, above the 0.35 limit"),
        _finding(d, "task.json", "mute scores 1.000, above the 0.50 limit"),
    ]
    assert validate_artifact(d / "calibration.json", "calibration") == []
    assert read_json(d / "calibration.json")["ok"] is False


def _reference_b_below_1(tmp_path):
    """reference_b has no study, so the count r1 fails: the finding blames reference_b.json."""
    references = _references()
    references["reference_b"] = _graph(
        _item("i1", area="north"), _item("i2", area="south"), edges=[("i1", "i2", "needs")]
    )
    return TOY_PACK, _task_dir(tmp_path, references=references)


def test_a_finding_names_the_file_it_blames_in_the_task_directory(tmp_path, capsys):
    pack, d = _reference_b_below_1(tmp_path)
    assert _run(pack, d) == 1
    assert _lines(capsys.readouterr().out) == [
        str(d / "calibration.json"),
        _finding(d, "reference_b.json", "reference_b scores 0.333, below 1.0"),
    ]


def _missing_reference(tmp_path):
    d = _task_dir(tmp_path)
    (d / "reference_b.json").unlink()
    return TOY_PACK, d


def test_a_missing_reference_is_1_naming_it(tmp_path, capsys):
    pack, d = _missing_reference(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    path = d / "reference_b.json"
    assert _lines(captured.out) == [_finding(d, "reference_b.json", f"missing artifact: {path}")]
    assert not (d / "calibration.json").exists()


def _unparseable_task(tmp_path):
    d = _task_dir(tmp_path)
    (d / "task.json").write_text('{"contract": ', encoding="utf-8")
    return TOY_PACK, d


def test_unparseable_task_json_is_1_naming_it(tmp_path, capsys):
    pack, d = _unparseable_task(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    (line,) = _lines(captured.out)
    assert line.startswith(_finding(d, "task.json", f"malformed JSON in {d / 'task.json'}: "))
    assert not (d / "calibration.json").exists()


def _not_an_object(name):
    def build(tmp_path):
        d = _task_dir(tmp_path)
        write_json(d / name, [read_json(d / name)])
        return TOY_PACK, d

    return build


@pytest.mark.parametrize("name", TASK_FILES)
def test_a_task_file_that_is_not_an_object_is_1_naming_it(tmp_path, capsys, name):
    pack, d = _not_an_object(name)(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    assert _lines(captured.out) == [_finding(d, name, f"{name} is a JSON array, not an object")]
    assert not (d / "calibration.json").exists()


def test_every_unusable_task_file_is_reported_at_once(tmp_path, capsys):
    """A repair should see every file it has to fix, not one per run."""
    d = _task_dir(tmp_path)
    (d / "reference_a.json").unlink()
    (d / "task.json").write_text("[]", encoding="utf-8")
    assert _run(TOY_PACK, d) == 1
    lines = _lines(capsys.readouterr().out)
    assert [line.split(": ")[0] for line in lines] == [
        f"[calibrate] {d / 'reference_a.json'}",
        f"[calibrate] {d / 'task.json'}",
    ]


def _seed_without_version(tmp_path):
    seed = {k: v for k, v in SEED.items() if k != "schema_version"}
    return TOY_PACK, _task_dir(tmp_path, seed=seed)


def test_a_seed_failing_its_schema_is_1(tmp_path, capsys):
    pack, d = _seed_without_version(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    assert _lines(captured.out) == [
        _finding(d, "seed.json", "'schema_version' is a required property", layer="schema")
    ]
    assert not (d / "calibration.json").exists()


def _newline_pack(tmp_path):
    """This copy's renderer raises on an item with no area, with a newline in its message.

    mute strips the area from its item, and echo's item has none, so both
    probes report the exception.
    """
    raises = _render_raises('"area" not in record["fields"]', "has no area\\n  and no tags")
    pack = _edited_pack(tmp_path, "render_output.py", *raises)
    return pack.root, _task_dir(tmp_path)


def test_a_message_with_a_newline_is_printed_on_one_line(tmp_path, capsys):
    """Every run of whitespace in a message becomes one space; the verdict keeps the text."""
    pack, d = _newline_pack(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    said = "the pack's render raised ValueError: i1 has no area and no tags"
    assert _lines(captured.out) == [
        str(d / "calibration.json"),
        _finding(d, "task.json", f"echo: {said}"),
        _finding(d, "task.json", f"mute: {said}"),
    ]
    mute = next(p for p in read_json(d / "calibration.json")["probes"] if p["name"] == "mute")
    assert mute["reason"] == "the pack's render raised ValueError: i1 has no area\n  and no tags"


def _reach_with_nothing_to_reach(tmp_path):
    """r4: some item reaches all items in area docs, and no item is in area docs.

    It holds with nothing to reach. falsify adds an item in area docs, but `from`
    picks every item, so the new item is a source too, and a record never has to
    reach itself: r4 still holds, and the wrong_r4 probe cannot be built.
    """
    r4 = fact(
        "r4",
        kind="reach",
        to={"where": {"area": "docs"}},
        via=["needs"],
        path="direct",
        from_quantifier="some",
        to_quantifier="all",
        **{"from": {}},
    )
    return TOY_PACK, _task_dir(tmp_path, t=_task(required=(R1, R2, R3, r4)))


def test_a_reach_that_cannot_be_made_false_is_a_finding_not_a_pass(tmp_path, capsys):
    """The shape docs/design/limitations.md records: the probe is not built, and the task fails."""
    pack, d = _reach_with_nothing_to_reach(tmp_path)
    assert _run(pack, d) == 1
    reason = (
        "r4 cannot be made false: none of the 1 candidate edits has its intended effect "
        "after the round trip through the pack"
    )
    assert _lines(capsys.readouterr().out) == [
        str(d / "calibration.json"),
        _finding(d, "task.json", f"wrong_r4: {reason}"),
    ]
    wrong = next(p for p in read_json(d / "calibration.json")["probes"] if p["name"] == "wrong_r4")
    assert wrong["built"] is False
    assert wrong["reason"] == reason


def test_an_internal_error_is_1_naming_the_task_directory(tmp_path, capsys, monkeypatch):
    """A bug in calibrate itself still leaves a line on stdout, naming the task directory."""

    def broken(*args):
        raise RuntimeError("a bug")

    monkeypatch.setattr(rubrica.cli, "calibrate", broken)
    d = _task_dir(tmp_path)
    code = _run(TOY_PACK, d)
    captured = capsys.readouterr()
    assert code == 1
    (line,) = _lines(captured.out)
    assert line.startswith(f"[internal] {d}: calibrate raised RuntimeError: a bug.")
    assert "RuntimeError" in captured.err


_EXIT_1_CASES = {
    "a finding from calibrate": _mute_permissive,
    "a reference below 1.0": _reference_b_below_1,
    "a missing reference": _missing_reference,
    "an unparseable task.json": _unparseable_task,
    **{f"{name} not an object": _not_an_object(name) for name in TASK_FILES},
    "a seed failing its schema": _seed_without_version,
    "a pack message with a newline": _newline_pack,
    "a reach that cannot be made false": _reach_with_nothing_to_reach,
}


@pytest.mark.parametrize("case", list(_EXIT_1_CASES))
def test_a_1_never_has_empty_stdout(tmp_path, capsys, case):
    """Every line is the verdict path or a finding that names a file in the task directory."""
    pack, d = _EXIT_1_CASES[case](tmp_path)
    code = _run(pack, d)
    out = capsys.readouterr().out
    assert code == 1
    assert out.strip()
    lines = _lines(out)
    if lines[0] == str(d / "calibration.json"):
        lines = lines[1:]
    assert lines
    named = [f"{d / name}: " for name in TASK_FILES]
    for line in lines:
        assert line.startswith("["), line
        assert any(f"] {where}" in line for where in named), line


# --- exit 2 ---------------------------------------------------------------------


def _usage_error(captured):
    assert captured.out == "", "a usage error must not print a finding line"
    assert captured.err.strip()


@pytest.mark.parametrize("name", TASK_FILES)
def test_an_unreadable_task_file_is_2(tmp_path, capsys, name):
    if _running_as_root:
        pytest.skip(_ROOT_SKIP)
    d = _task_dir(tmp_path)
    path = d / name
    path.chmod(0)
    try:
        code = _run(TOY_PACK, d)
    finally:
        path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert str(path) in captured.err
    assert not (d / "calibration.json").exists()


def test_an_unreadable_pack_is_2(tmp_path, capsys):
    if _running_as_root:
        pytest.skip(_ROOT_SKIP)
    root = copy_toy_pack(tmp_path / "pack")
    d = _task_dir(tmp_path)
    root.chmod(0)
    try:
        code = _run(root, d)
    finally:
        root.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert "cannot be read" in captured.err
    assert not (d / "calibration.json").exists()


def _without_parser(root):
    (root / "parse_output.py").unlink()
    return "parse_output.py"


def _target_not_json(root):
    (root / "target.json").write_text("{", encoding="utf-8")
    return "target.json"


def _target_refused(root):
    target = json.loads((root / "target.json").read_text(encoding="utf-8"))
    target["contract"] = "rubrica-target/v0"
    (root / "target.json").write_text(json.dumps(target), encoding="utf-8")
    return "target.json"


def _renderer_raises_on_import(root):
    path = root / "render_output.py"
    path.write_text(path.read_text(encoding="utf-8") + "\nraise ImportError('no')\n", "utf-8")
    return "render_output.py"


@pytest.mark.parametrize(
    "breakage", [_without_parser, _target_not_json, _target_refused, _renderer_raises_on_import]
)
def test_a_broken_pack_is_2(tmp_path, capsys, breakage):
    root = copy_toy_pack(tmp_path / "pack")
    blamed = breakage(root)
    d = _task_dir(tmp_path)
    code = _run(root, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert blamed in captured.err
    assert not (d / "calibration.json").exists()


def _blank(tmp_path):
    return ""


def _spaces(tmp_path):
    return "   "


def _missing(tmp_path):
    return str(tmp_path / "nowhere")


def _a_file(tmp_path):
    path = tmp_path / "a-file"
    path.write_text("{}", encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("flag", ["--pack", "--task-dir"])
@pytest.mark.parametrize("value", [_blank, _spaces, _missing, _a_file])
def test_a_blank_or_missing_directory_is_2(tmp_path, capsys, monkeypatch, flag, value):
    """A blank flag is refused before Path() reads it as the current folder."""
    monkeypatch.chdir(_task_dir(tmp_path))
    args = {"--pack": str(TOY_PACK), "--task-dir": "."}
    args[flag] = value(tmp_path)
    code = main(["calibrate", *[part for pair in args.items() for part in pair]])
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert flag in captured.err
    assert not Path("calibration.json").exists()


def test_an_out_symlink_is_refused_with_2(tmp_path, capsys):
    """A link is refused even when it points to a regular file: neither is touched."""
    d = _task_dir(tmp_path)
    kept = tmp_path / "kept.json"
    kept.write_text("keep\n", encoding="utf-8")
    link = tmp_path / "verdict.json"
    link.symlink_to(kept)
    code = _run(TOY_PACK, d, "--out", str(link))
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert str(link) in captured.err
    assert link.is_symlink()
    assert kept.read_text(encoding="utf-8") == "keep\n"


def test_a_symlink_at_the_default_out_is_refused_with_2(tmp_path, capsys):
    d = _task_dir(tmp_path)
    kept = tmp_path / "kept.json"
    kept.write_text("keep\n", encoding="utf-8")
    (d / "calibration.json").symlink_to(kept)
    assert _run(TOY_PACK, d) == 2
    captured = capsys.readouterr()
    _usage_error(captured)
    assert f"{d / 'calibration.json'} exists and is not a regular file" in captured.err
    assert (d / "calibration.json").is_symlink()
    assert kept.read_text(encoding="utf-8") == "keep\n"


def _a_directory(path):
    path.mkdir()


def _a_fifo(path):
    os.mkfifo(path)


@pytest.mark.parametrize("make", [_a_directory, _a_fifo])
def test_an_out_that_is_not_a_regular_file_is_2(tmp_path, capsys, make):
    d = _task_dir(tmp_path)
    out = tmp_path / "verdict.json"
    make(out)
    code = _run(TOY_PACK, d, "--out", str(out))
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert str(out) in captured.err
    assert not out.is_file()


def test_an_out_that_cannot_be_written_is_2(tmp_path, capsys):
    if _running_as_root:
        pytest.skip(_ROOT_SKIP)
    d = _task_dir(tmp_path)
    locked = tmp_path / "locked"
    locked.mkdir()
    out = locked / "verdict.json"
    locked.chmod(0o555)
    try:
        code = _run(TOY_PACK, d, "--out", str(out))
    finally:
        locked.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert str(out) in captured.err
    assert list(locked.iterdir()) == []


def test_a_blank_out_is_2(tmp_path, capsys):
    d = _task_dir(tmp_path)
    assert _run(TOY_PACK, d, "--out", " ") == 2
    captured = capsys.readouterr()
    _usage_error(captured)
    assert "--out must not be empty or blank" in captured.err
    assert not (d / "calibration.json").exists()


def test_an_unknown_outcome_class_is_a_usage_error(tmp_path, capsys):
    d = _task_dir(tmp_path)
    code = _run(TOY_PACK, d, "--outcome-class", "sucess")
    captured = capsys.readouterr()
    assert code == 2
    _usage_error(captured)
    assert "--outcome-class" in captured.err
    assert not (d / "calibration.json").exists()
