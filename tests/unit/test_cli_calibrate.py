"""`rubrica calibrate`: the mechanical gate, in its two modes, and its exit codes.

Most tests are of the --task-dir mode. Each writes a task directory --
task.json, seed.json, reference_a.json and reference_b.json -- from the toy
task in test_calibrate.py, and runs the command over the toy pack
(tests/fixtures/toy-artifact-pack/) or an edited copy of it. The tests at the
end are of the --run mode, the stage, over the toy artifact run.

The split under test is the exit-code contract's. A task that fails the gate,
and a task file a re-dispatch could repair, is a 1 with one finding per line on
stdout, each naming the file it blames. A pack that does not load, a file that
exists and cannot be read, and an --out the verdict must not replace are 2s:
no prompt fixes them.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import shutil
import sys
import threading
from pathlib import Path

import pytest

import rubrica.cli
from rubrica.artifacts import read_json, write_json
from rubrica.calibrate import TASK_FILES
from rubrica.calibrate_stage import calibrate_run
from rubrica.cli import main
from rubrica.pack import OPTIONAL_FILES, PACK_FILES
from rubrica.validate import ARTIFACT_SCHEMAS, schema_dir, validate_artifact
from tests.artifact_graphs import TOY_PACK, copy_toy_pack, fact, task
from tests.toy_artifact import (
    ARTIFACT_SIDS,
    build_toy_artifact_run,
    edit_pack_copy,
    reference_b_below_1,
)
from tests.unit.test_calibrate import (
    F1,
    R1,
    R2,
    R3,
    _references,
    _render_exits,
    _render_raises,
    _task,
)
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
    """stdout holds the findings and nothing else, so the verdict path goes to stderr.

    Measured before: the path was stdout's first line, so a caller that reads
    every line of a 1 as a finding would try to repair calibration.json.
    """
    pack, d = _mute_permissive(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    assert _lines(captured.out) == [
        _finding(d, "task.json", "echo scores 1.000, above the 0.35 limit"),
        _finding(d, "task.json", "mute scores 1.000, above the 0.50 limit"),
    ]
    assert _lines(captured.err) == [str(d / "calibration.json")]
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


# An integer literal over 4300 digits: json.loads raises a plain ValueError for it,
# "Exceeds the limit (4300 digits) for integer string conversion", not a
# JSONDecodeError. read_json calls that malformed JSON (artifacts.NOT_JSON_ERRORS).
TOO_MANY_DIGITS = '{"x": ' + "1" * 5000 + "}"
DIGITS_SAID = "a number has too many digits to decode"


def _too_many_digits(name):
    """-> a case whose task file `name` holds an integer too long for json.loads."""

    def build(tmp_path):
        d = _task_dir(tmp_path)
        (d / name).write_text(TOO_MANY_DIGITS, encoding="utf-8")
        return TOY_PACK, d

    return build


@pytest.mark.parametrize("name", TASK_FILES)
def test_an_integer_too_long_to_decode_is_1_naming_the_file(tmp_path, capsys, name):
    """Measured before: an [internal] line naming the task directory, "raised ValueError"."""
    pack, d = _too_many_digits(name)(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    path = d / name
    assert _lines(captured.out) == [_finding(d, name, f"malformed JSON in {path}: {DIGITS_SAID}")]
    assert not (d / "calibration.json").exists()


def _deep_text(name, doc, depth):
    """-> `doc`, the task file `name`, as JSON text with a list nested `depth` deep in it.

    The list goes where the verifier or the pack reads it: an area in the
    task's vocabulary, an area's name in the seed, a field of a reference's
    first record. It is spliced into the text, since json.dumps has a depth
    limit of its own.
    """
    marker = "rubrica-deep-value"
    if name == "task.json":
        doc["vocabulary"]["item"]["area"].append(marker)
    elif name == "seed.json":
        doc["collections"]["areas"][0]["name"] = marker
    else:
        doc["records"][0]["fields"]["deep"] = marker
    return json.dumps(doc).replace(f'"{marker}"', "[" * depth + "]" * depth)


def _too_deep_to_parse(name):
    """-> a case whose task file `name` is a list nested 100,000 deep: json.loads cannot read it."""

    def build(tmp_path):
        d = _task_dir(tmp_path)
        (d / name).write_text("[" * _TOO_DEEP + "]" * _TOO_DEEP, encoding="utf-8")
        return TOY_PACK, d

    return build


def _too_deep_to_check(name):
    """-> a case whose task file `name` holds a list nested 2,000 deep.

    json.loads reads it, and the verifier's walk of the file cannot.
    """

    def build(tmp_path):
        d = _task_dir(tmp_path)
        doc = read_json(d / name)
        (d / name).write_text(_deep_text(name, doc, 2000), encoding="utf-8")
        return TOY_PACK, d

    return build


@pytest.mark.parametrize("name", TASK_FILES)
def test_a_task_file_too_deep_to_parse_is_1_like_one_that_does_not_parse(tmp_path, capsys, name):
    """json.loads raises RecursionError for it, not JSONDecodeError.

    Measured before the catch in _read_task_file: an [internal] line that
    named the task directory, and a traceback.
    """
    pack, d = _too_deep_to_parse(name)(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    (line,) = _lines(captured.out)
    assert line.startswith(_finding(d, name, f"malformed JSON in {d / name}: "))
    assert "Traceback" not in captured.err
    assert not (d / "calibration.json").exists()


@pytest.mark.parametrize("name", ["task.json", "reference_a.json", "reference_b.json"])
def test_a_task_file_too_deep_to_check_is_1_naming_it(tmp_path, capsys, name):
    """The verifier checks it before the gate. Measured before the catch in calibrate():
    an [internal] line that named the task directory, and a traceback.
    """
    pack, d = _too_deep_to_check(name)(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    said = f"{name} holds a value nested too deeply to check: RecursionError: "
    assert _lines(captured.out) == [
        _finding(d, name, f"{said}maximum recursion depth exceeded"),
    ]
    assert "Traceback" not in captured.err
    assert validate_artifact(d / "calibration.json", "calibration") == []


@pytest.mark.parametrize("name", TASK_FILES)
def test_no_depth_of_a_task_file_ends_in_an_internal_line(tmp_path, capsys, name):
    """Each depth is clean, or findings on the task files: never [internal], never a traceback.

    The depths span each limit met on the way: round_trip's copy, the
    verifier's walk, the guard's copy of the seed, and json.loads itself.
    """
    named = [f"[calibrate] {{}}/{task_file}: " for task_file in TASK_FILES]
    for depth in (300, 600, 900, 1000, 2000, 5000, 9000, _TOO_DEEP):
        root = tmp_path / f"depth-{depth}"
        root.mkdir()
        d = _task_dir(root)
        if depth == _TOO_DEEP:
            text = "[" * depth + "]" * depth
        else:
            text = _deep_text(name, read_json(d / name), depth)
        (d / name).write_text(text, encoding="utf-8")
        code = _run(TOY_PACK, d)
        captured = capsys.readouterr()
        assert code in (0, 1), (depth, captured)
        assert "Traceback" not in captured.err, depth
        if code == 1:
            assert captured.out.strip(), depth
            prefixes = [prefix.format(d) for prefix in named]
            for line in _lines(captured.out):
                assert any(line.startswith(prefix) for prefix in prefixes), (depth, line)


def test_a_seed_too_deep_to_copy_is_a_finding_on_it_that_no_pack_function_raised(tmp_path, capsys):
    """No pack code runs on a seed the guard cannot copy, so no finding says that a function raised.

    The seed's first area has a name nested `depth` deep. Measured before,
    from a script: from 500 deep, echo, empty, reference_a and reference_b
    each gave "the pack's <function> raised RecursionError" against
    task.json, though the cause is seed.json and no pack code ran. The first
    depth that fails moves with the caller's stack, so the test finds it,
    then runs it, the 3 depths after it, and twice it. Near that depth echo
    copies the seed's area names into its graph, so its result, or the copy
    of that graph for render, can be the first copy to fail. That finding
    goes against seed.json too, as every finding from building echo does:
    its only input is the seed. Measured before: it went against task.json.
    """
    runs = itertools.count()

    def run(depth):
        root = tmp_path / f"run-{next(runs)}"
        root.mkdir()
        d = _task_dir(root)
        text = _deep_text("seed.json", read_json(d / "seed.json"), depth)
        (d / "seed.json").write_text(text, encoding="utf-8")
        code = _run(TOY_PACK, d)
        return code, capsys.readouterr(), d

    low, high = 1, sys.getrecursionlimit()
    assert run(low)[0] == 0
    assert run(high)[0] == 1
    while high - low > 1:
        mid = (low + high) // 2
        low, high = (low, mid) if run(mid)[0] == 1 else (mid, high)
    for depth in [*range(high, high + 4), 2 * high]:
        code, captured, d = run(depth)
        assert code == 1, (depth, captured)
        assert "Traceback" not in captured.err, depth
        assert captured.out.strip(), depth
        for line in _lines(captured.out):
            assert line.startswith(f"[calibrate] {d / 'seed.json'}: "), (depth, line)
            assert " raised " not in line, (depth, line)
        assert validate_artifact(d / "calibration.json", "calibration") == [], depth
    # Twice as deep, each probe that runs stops at its first copy of the seed.
    said = "the seed from seed.json could not be copied to pass to the pack's {}: " + (
        "RecursionError: maximum recursion depth exceeded"
    )
    calls = (
        ("echo", "echo"),
        ("empty", "parse"),
        ("reference_a", "render"),
        ("reference_b", "render"),
    )
    assert _lines(captured.out) == [
        _finding(d, "seed.json", f"{probe}: {said.format(function)}") for probe, function in calls
    ]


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


def test_a_seed_finding_names_its_pointer(tmp_path, capsys):
    """The seed is checked as the document already read, and each finding keeps its pointer."""
    seed = {"schema_version": "0.1", "collections": {"run": "Toy run"}}
    d = _task_dir(tmp_path, seed=seed)
    assert _run(TOY_PACK, d) == 1
    where = f"{d / 'seed.json'}#/collections/run"
    assert _lines(capsys.readouterr().out) == [
        f"[schema] {where}: 'Toy run' is not of type 'array'"
    ]


def _newline_pack(tmp_path):
    """This copy's renderer raises on an item with no area, with a newline in its message.

    mute strips the area from its item, and echo's item has none, so both
    probes report the exception.
    """
    raises = _render_raises('"area" not in record["fields"]', "has no area\\n  and no tags")
    pack = _edited_pack(tmp_path, "render_output.py", *raises)
    return pack.root, _task_dir(tmp_path)


@pytest.mark.parametrize("how", ["missing", "unresolvable-ref", "too-deep"])
def test_an_unusable_seed_schema_is_2_not_a_seed_finding(tmp_path, capsys, monkeypatch, how):
    """A broken schema set is a misconfigured run, so no repair is sent at a seed that was fine.

    too-deep: a seed schema nested 100,000 deep. Measured before the catch in
    _seed_problems: an [internal] line, exit 1, and a traceback.
    """
    d = _task_dir(tmp_path)
    root = tmp_path / f"schemas-{how}"
    shutil.copytree(schema_dir(), root)
    path = root / ARTIFACT_SCHEMAS["seed"]
    if how == "missing":
        path.unlink()
    elif how == "too-deep":
        path.write_text("[" * _TOO_DEEP + "]" * _TOO_DEEP, encoding="utf-8")
    else:
        text = path.read_text("utf-8")
        assert '"schema_version": { "const": "0.1" }' in text
        path.write_text(
            text.replace(
                '"schema_version": { "const": "0.1" }',
                '"schema_version": { "$ref": "absent-0.1.json#/x" }',
            ),
            "utf-8",
        )
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(root))
    code = _run(TOY_PACK, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert str(root) in captured.err
    assert "Traceback" not in captured.err
    assert not (d / "calibration.json").exists()


def test_a_message_with_a_newline_is_printed_on_one_line(tmp_path, capsys):
    """Every run of whitespace in a message becomes one space; the verdict keeps the text."""
    pack, d = _newline_pack(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    said = "the pack's render raised ValueError: i1 has no area and no tags"
    assert _lines(captured.out) == [
        _finding(d, "seed.json", f"echo: {said}"),
        _finding(d, "task.json", f"mute: {said}"),
    ]
    mute = next(p for p in read_json(d / "calibration.json")["probes"] if p["name"] == "mute")
    assert mute["reason"] == "the pack's render raised ValueError: i1 has no area\n  and no tags"


def _exiting_pack(code):
    """-> a case whose pack copy calls sys.exit(code) while it renders an item with no area."""

    def build(tmp_path):
        pack = _edited_pack(tmp_path, "render_output.py", *_render_exits(code))
        return pack.root, _task_dir(tmp_path)

    return build


@pytest.mark.parametrize("code", [0, 1])
def test_a_pack_that_calls_sys_exit_while_rendering_is_1(tmp_path, capsys, code):
    """Measured before SystemExit was caught: exit 0 or 1, with empty stdout and no verdict."""
    pack, d = _exiting_pack(code)(tmp_path)
    exit_code = _run(pack, d)
    captured = capsys.readouterr()
    assert exit_code == 1, captured
    said = f"the pack's render raised SystemExit: {code}"
    assert _lines(captured.out) == [
        _finding(d, "seed.json", f"echo: {said}"),
        _finding(d, "task.json", f"mute: {said}"),
    ]
    assert validate_artifact(d / "calibration.json", "calibration") == []


# Each raises a BaseException that is not an Exception, from the toy render, on
# an item with no area: (the code, the type the finding names).
_BASE_EXCEPTIONS = {
    "CancelledError": ("import asyncio\n\nraise asyncio.CancelledError()", "CancelledError"),
    "GeneratorExit": ("raise GeneratorExit()", "GeneratorExit"),
    "own": ("class Stop(BaseException):\n    pass\n\nraise Stop()", "Stop"),
}


def _render_raising(code):
    """-> (file, old, new) for _pack_with: the toy render runs `code` on an item with no area."""
    body = "".join(f"        {line}\n" if line else "\n" for line in code.split("\n"))
    return (
        "render_output.py",
        "    lines = []\n",
        f'    if "area" not in record["fields"]:\n{body}    lines = []\n',
    )


@pytest.mark.parametrize("raised", list(_BASE_EXCEPTIONS))
def test_a_render_that_raises_a_base_exception_is_1_with_findings(tmp_path, capsys, raised):
    """A BaseException that is not an Exception is a raise like any other: a finding on the probe.

    Measured before: a render that raised asyncio.CancelledError gave exit
    1 with an empty stdout, a traceback and no verdict. GeneratorExit and a
    pack's own subclass of BaseException did the same.
    """
    code, kind = _BASE_EXCEPTIONS[raised]
    pack = _pack_with(tmp_path / "pack", _render_raising(code))
    d = _task_dir(tmp_path)
    exit_code = _run(pack, d)
    captured = capsys.readouterr()
    assert exit_code == 1, captured
    assert "Traceback" not in captured.err
    said = f"the pack's render raised {kind}:"
    assert _lines(captured.out) == [
        _finding(d, "seed.json", f"echo: {said}"),
        _finding(d, "task.json", f"mute: {said}"),
    ]
    assert validate_artifact(d / "calibration.json", "calibration") == []


def test_a_render_that_raises_keyboard_interrupt_still_stops_the_run(tmp_path):
    """Ctrl-C stops the run: KeyboardInterrupt is the one BaseException the guard lets through."""
    pack = _pack_with(tmp_path / "pack", _render_raising("raise KeyboardInterrupt()"))
    d = _task_dir(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        _run(pack, d)
    assert not (d / "calibration.json").exists()


_MODULES = ("parse_output.py", "render_output.py", "render_echo.py")


def _pack_with_at_import(root, module, code):
    """-> the root of a copy of the toy pack whose `module` runs `code` when it is imported."""
    pack = copy_toy_pack(root)
    path = pack / module
    path.write_text(f"{path.read_text(encoding='utf-8')}\n{code}\n", encoding="utf-8")
    return pack


@pytest.mark.parametrize("module", _MODULES)
def test_a_pack_module_that_prints_at_import_leaves_stdout_as_it_is_when_it_does_not(
    tmp_path, capsys, module
):
    """What a module prints while load_pack imports it goes to stderr, as a pack function's does.

    Measured before: the printed line was on stdout, before the verdict path.
    """
    quiet = tmp_path / "quiet"
    code = _run(copy_toy_pack(quiet / "pack"), _task_dir(quiet))
    expected = capsys.readouterr().out.replace(str(quiet), "<root>")
    assert code == 0
    loud = tmp_path / "loud"
    pack = _pack_with_at_import(loud / "pack", module, 'print("debug: import")')
    code = _run(pack, _task_dir(loud))
    captured = capsys.readouterr()
    assert code == 0, captured
    assert captured.out.replace(str(loud), "<root>") == expected
    assert "debug: import" in captured.err


@pytest.mark.parametrize("raised", list(_BASE_EXCEPTIONS))
@pytest.mark.parametrize("module", _MODULES)
def test_a_pack_module_that_raises_a_base_exception_at_import_is_2(
    tmp_path, capsys, module, raised
):
    """Any import failure but Ctrl-C is a pack error that names the module and the exception type.

    Measured before: a module that raised asyncio.CancelledError at import
    went out of load_pack, so `rubrica calibrate` gave exit 1, a traceback
    and an empty stdout. GeneratorExit and a module's own subclass of
    BaseException did the same.
    """
    code, kind = _BASE_EXCEPTIONS[raised]
    pack = _pack_with_at_import(tmp_path / "pack", module, code)
    d = _task_dir(tmp_path)
    exit_code = _run(pack, d)
    captured = capsys.readouterr()
    assert exit_code == 2, captured
    _usage_error(captured)
    assert f"error: {pack / module}: importing it raised {kind}" in captured.err
    assert "Traceback" not in captured.err
    assert not (d / "calibration.json").exists()


def test_a_pack_module_that_raises_keyboard_interrupt_at_import_still_stops_the_run(tmp_path):
    """Ctrl-C stops the load: KeyboardInterrupt is the one BaseException load_pack lets through."""
    pack = _pack_with_at_import(tmp_path / "pack", "parse_output.py", "raise KeyboardInterrupt()")
    d = _task_dir(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        _run(pack, d)
    assert not (d / "calibration.json").exists()


# Each edit makes one pack function return a record graph that holds a
# generator in a record's fields. Only the pack's code can make one: JSON data
# holds no value that cannot be copied. A generator as render's text or as
# new_id's id is a type the contract does not allow, so those two are in
# _WRONG_TYPES.
_UNCOPYABLE_RESULTS = {
    "parse": (
        "parse_output.py",
        '            fields["extra"] = rid.startswith("x-")\n',
        '            fields["extra"] = rid.startswith("x-")\n'
        '            fields["gen"] = _Uncopyable()\n',
    ),
    "echo": (
        "render_echo.py",
        '        "extra": False,\n',
        '        "extra": False,\n        "gen": _Uncopyable(),\n',
    ),
}
# A dict whose own copy fails: JSON can hold a dict, so only the copy finds it.
_UNCOPYABLE_SOURCE = (
    "\n\nclass _Uncopyable(dict):\n"
    "    def __deepcopy__(self, memo):\n"
    '        raise TypeError("cannot copy this dict")\n'
)


@pytest.mark.parametrize("function", list(_UNCOPYABLE_RESULTS))
def test_a_pack_result_that_cannot_be_copied_is_2_naming_the_pack_file(tmp_path, capsys, function):
    """Only the pack can make a value that cannot be copied, so it is a pack error, as a cycle is.

    The guarded call copies what the function returns, so the error names the
    function that made the value and its module, and says that it returned a
    value that could not be copied, since the function itself did not raise.
    A value that JSON cannot hold, such as a generator, is refused before the
    copy (test_a_value_json_cannot_hold_inside_a_pack_result_is_2_naming_its_place),
    so here it is a dict whose own copy fails. Measured before the guard
    copied results: a generator in the fields was an [internal] line and a
    traceback. A copy that reaches the recursion limit stays a finding, since
    a seed nested too deeply can cause it too
    (test_a_seed_too_deep_to_copy_is_a_finding_on_it_that_no_pack_function_raised).
    """
    name, old, new = _UNCOPYABLE_RESULTS[function]
    pack = _edited_pack(tmp_path, name, old, new)
    path = pack.root / name
    path.write_text(path.read_text(encoding="utf-8") + _UNCOPYABLE_SOURCE, encoding="utf-8")
    d = _task_dir(tmp_path)
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    said = (
        f"{pack.root / name}: {function}() returned a value that could not be copied: "
        "TypeError: cannot copy this dict"
    )
    assert _lines(captured.err) == [f"error: {said}"]
    assert "Traceback" not in captured.err
    assert not (d / "calibration.json").exists()


NESTED = "the graph holds a value nested too deeply to copy or check: RecursionError: "
_ITEM_FIELDS = '            fields["extra"] = rid.startswith("x-")\n'
_NESTED_SOURCE = (
    "\n\ndef _nested(depth):\n"
    "    value = []\n"
    "    for _ in range(depth):\n"
    "        value = [value]\n"
    "    return value\n"
)


def _nested(depth):
    """-> an empty list inside `depth` lists."""
    value = []
    for _ in range(depth):
        value = [value]
    return value


def _calibrate_with_a_deep_parse(tmp_path, capsys):
    """-> (run, the task directory). run(depth) runs `rubrica calibrate` over a pack copy
    whose parse puts a list nested `depth` deep in each item's fields, -> (exit code, output).

    Each run rewrites parse_output.py. The loader compiles a module from the
    file's text every time, so the next run reads the new depth.
    """
    root = copy_toy_pack(tmp_path / "pack")
    path = root / "parse_output.py"
    source = path.read_text(encoding="utf-8")
    assert source.count(_ITEM_FIELDS) == 1
    d = _task_dir(tmp_path)

    def run(depth):
        deep = f'            fields["deep"] = _nested({depth})\n'
        path.write_text(source.replace(_ITEM_FIELDS, _ITEM_FIELDS + deep) + _NESTED_SOURCE, "utf-8")
        code = _run(root, d)
        return code, capsys.readouterr()

    return run, d


def _first_refused_depth(run):
    """-> the first depth at which the guard refuses the deep parse's result in reference_a.

    Found by bisection, since it moves with the caller's stack.
    """

    def refused(depth):
        return "reference_a: the pack's parse " in run(depth)[1].out

    low, high = 1, sys.getrecursionlimit()
    assert not refused(low)
    assert refused(high)
    while high - low > 1:
        mid = (low + high) // 2
        low, high = (low, mid) if refused(mid) else (mid, high)
    return high


def test_no_depth_of_a_pack_result_ends_in_an_internal_line(tmp_path, capsys):
    """At every depth a parse result nested too deeply gives findings, a verdict and exit 1.

    The guard's copy refuses a result from some depth on. Just below that
    depth, a result the guard's copy takes can still be too deep for a later
    copy that runs deeper in the stack. Measured before the backstop in
    _Gate.probe: one such depth, 490 from a script and 475 under pytest, was
    an [internal] line and a traceback. That depth moves with the caller's
    stack, so the test finds the first depth the guard refuses and runs every
    depth from 20 below it to 2 above it, then 100,000.
    """
    run, d = _calibrate_with_a_deep_parse(tmp_path, capsys)
    high = _first_refused_depth(run)
    named = [f"[calibrate] {d / name}: " for name in TASK_FILES]
    for depth in [*range(high - 20, high + 3), 100_000]:
        code, captured = run(depth)
        assert code == 1, (depth, captured)
        assert "Traceback" not in captured.err, depth
        for line in _lines(captured.out):
            assert any(line.startswith(prefix) for prefix in named), (depth, line)
        assert validate_artifact(d / "calibration.json", "calibration") == [], depth


def _one_frame_deeper(call, *args):
    """-> call(*args), run one stack frame deeper than a direct call."""
    return call(*args)


def test_a_pack_result_too_deep_for_the_next_calls_copy_names_the_argument(tmp_path, capsys):
    """A parse result the guard's copy takes can be too deep for render's copy of its graph.

    No pack code runs then, so the finding says that the graph could not be
    copied, and never that render raised. Measured before, under pytest: a
    parse that puts a list nested 473 deep in each item gave "fabricate: the
    pack's render raised RecursionError" and the same for the wrong probes.
    That depth moves with the caller's stack, and in each probe it shows on
    every other stack depth only. So every depth from 20 below the first one
    the guard refuses to 2 above it runs twice: once called directly, and
    once one frame deeper.
    """
    run, d = _calibrate_with_a_deep_parse(tmp_path, capsys)
    high = _first_refused_depth(run)
    said = "the graph could not be copied to pass to the pack's render: RecursionError: "
    copied = []
    for depth in range(high - 20, high + 3):
        for _, captured in (run(depth), _one_frame_deeper(run, depth)):
            for line in _lines(captured.out):
                assert "the pack's render raised" not in line, (depth, line)
                assert "the pack's new_id raised" not in line, (depth, line)
                if said in line:
                    copied.append(line)
    assert copied
    probe = r"(fabricate|wrong_r[123])"
    pattern = re.escape(f"[calibrate] {d / 'task.json'}: ") + probe + re.escape(f": {said}")
    for line in copied:
        assert re.fullmatch(pattern + "maximum recursion depth exceeded", line), line


def _reference_too_deep_to_copy(tmp_path):
    """reference_a holds a list nested 700 deep: the verifier takes it, round_trip's copy cannot."""
    references = _references()
    references["reference_a"]["records"][0]["fields"]["deep"] = _nested(700)
    return TOY_PACK, _task_dir(tmp_path, references=references)


def test_a_reference_too_deep_for_the_round_trip_copy_is_a_finding_on_it(tmp_path, capsys):
    """Measured before the backstop in _Gate.probe: an [internal] line and a traceback."""
    pack, d = _reference_too_deep_to_copy(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    said = f"reference_a: {NESTED}maximum recursion depth exceeded"
    assert _lines(captured.out) == [_finding(d, "reference_a.json", said)]
    assert "Traceback" not in captured.err
    assert validate_artifact(d / "calibration.json", "calibration") == []


def _seed_that_the_echo_copies_as_nan(tmp_path):
    """The seed's first area has the name NaN. json.loads reads it, and so does the seed schema.

    The toy pack's echo, which is correct, tags its item with every area name.
    """
    d = _task_dir(tmp_path)
    text = (d / "seed.json").read_text(encoding="utf-8")
    assert text.count('"north"') == 1
    (d / "seed.json").write_text(text.replace('"north"', "NaN"), encoding="utf-8")
    return TOY_PACK, d


def test_an_echo_graph_refused_for_a_seed_value_is_a_finding_on_seed_json(tmp_path, capsys):
    """A refused echo graph can come from the task's own seed, so it is a finding, not a 2.

    echo(seed) has only one input, the seed, so the finding goes against
    seed.json, and its message names render_echo.py and the verifier's
    problem, which shows the seed's value. Measured before: the finding went
    against task.json, which holds no cause of it.
    """
    pack, d = _seed_that_the_echo_copies_as_nan(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    said = (
        "echo: the pack's echo in render_echo.py returned a graph the verifier refuses: "
        "records[0] (i1): fields.tags[0] is nan, a non-finite number, which cannot be compared"
    )
    assert _lines(captured.out) == [_finding(d, "seed.json", said)]
    assert validate_artifact(d / "calibration.json", "calibration") == []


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
    **{f"{name} too deep to parse": _too_deep_to_parse(name) for name in TASK_FILES},
    **{f"{name} with too many digits": _too_many_digits(name) for name in TASK_FILES},
    **{
        f"{name} too deep to check": _too_deep_to_check(name)
        for name in ("task.json", "reference_a.json", "reference_b.json")
    },
    **{f"{name} not an object": _not_an_object(name) for name in TASK_FILES},
    "a seed failing its schema": _seed_without_version,
    "a pack message with a newline": _newline_pack,
    "a pack render that calls sys.exit(0)": _exiting_pack(0),
    "a reference too deep to copy": _reference_too_deep_to_copy,
    "an echo graph refused for a seed value": _seed_that_the_echo_copies_as_nan,
    "a reach that cannot be made false": _reach_with_nothing_to_reach,
}


@pytest.mark.parametrize("case", list(_EXIT_1_CASES))
def test_a_1_never_has_empty_stdout(tmp_path, capsys, case):
    """Every stdout line is a finding that names a file in the task directory.

    A written verdict is named on stderr, never on stdout.
    """
    pack, d = _EXIT_1_CASES[case](tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.strip()
    named = [f"{d / name}: " for name in TASK_FILES]
    for line in _lines(captured.out):
        assert line.startswith("["), line
        assert any(f"] {where}" in line for where in named), line
    verdict = d / "calibration.json"
    assert (str(verdict) in _lines(captured.err)) is verdict.exists()


# --- exit 2 ---------------------------------------------------------------------


def _usage_error(captured):
    assert captured.out == "", "a usage error must not print a finding line"
    assert captured.err.strip()


@contextlib.contextmanager
def _writer_for(fifo, grace=2.0):
    """-> a list that gets an entry each time a writer had to open `fifo` to free a reader.

    A reader that opens a FIFO with a blocking open waits for a writer for
    ever. After `grace` seconds this helper opens `fifo` for writing, again and
    again, and closes it at once, so such a reader gets an empty file and the
    test fails instead of hanging. The list tells the test that the reader
    blocked. A reader that never blocks is done long before the grace ends, so
    no writer ever opens the FIFO and the list stays empty.
    """
    done = threading.Event()
    opened: list[bool] = []

    def write_end():
        if done.wait(grace):
            return
        while not done.is_set():
            # ENXIO while no reader has the FIFO open.
            with contextlib.suppress(OSError):
                os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
                opened.append(True)
            done.wait(0.05)

    thread = threading.Thread(target=write_end, daemon=True)
    thread.start()
    try:
        yield opened
    finally:
        done.set()
        thread.join()


def _as_fifo(path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("this platform has no os.mkfifo")
    path.unlink()
    os.mkfifo(path)
    return _writer_for(path)


def _as_directory(path):
    path.unlink()
    path.mkdir()
    return contextlib.nullcontext([])


def _as_link_to_a_device(path):
    if not os.path.exists(os.devnull) or os.devnull != "/dev/null":
        pytest.skip("this platform has no /dev/null device")
    path.unlink()
    path.symlink_to(os.devnull)
    return contextlib.nullcontext([])


@pytest.mark.parametrize("name", TASK_FILES)
@pytest.mark.parametrize("make", [_as_fifo, _as_directory, _as_link_to_a_device])
def test_a_task_file_that_is_not_a_regular_file_is_2(tmp_path, capsys, make, name):
    """Refused by name, without a blocking read: a FIFO nobody writes to would never return.

    The link to /dev/null reads as an empty file, so without the check it was a
    malformed-JSON finding, exit 1, for a file no re-dispatch can repair.
    """
    d = _task_dir(tmp_path)
    path = d / name
    with make(path) as blocked:
        code = _run(TOY_PACK, d)
    captured = capsys.readouterr()
    assert not blocked, "the open of the FIFO blocked until a writer came"
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"{path} is not a regular file" in captured.err
    assert not (d / "calibration.json").exists()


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


def _renderer_exits_on_import(root):
    """sys.exit(0): before SystemExit was caught, the command exited 0 with no output at all."""
    path = root / "render_output.py"
    path.write_text(path.read_text(encoding="utf-8") + "\nimport sys\n\nsys.exit(0)\n", "utf-8")
    return "render_output.py"


@pytest.mark.parametrize(
    "breakage",
    [
        _without_parser,
        _target_not_json,
        _target_refused,
        _renderer_raises_on_import,
        _renderer_exits_on_import,
    ],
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


# Nested deeper than json.loads can decode, so it raises RecursionError, not ValueError.
_TOO_DEEP = 100_000


def _target_nested_too_deeply(root):
    (root / "target.json").write_text("[" * _TOO_DEEP + "]" * _TOO_DEEP, encoding="utf-8")
    return "target.json"


def _target_enum_nested_too_deeply(root):
    """json.loads reads a list nested 2,000 deep, and the verifier's walk of the enums cannot."""
    path = root / "target.json"
    target = json.loads(path.read_text(encoding="utf-8"))
    target["artifact_types"]["item"]["enums"]["kind"].append("DEEP")
    path.write_text(json.dumps(target).replace('"DEEP"', "[" * 2000 + "]" * 2000), "utf-8")
    return "target.json"


def _renderer_nested_too_deeply(root):
    """An attribute chain this long makes compile() raise RecursionError on Python 3.13."""
    path = root / "render_output.py"
    path.write_text(path.read_text(encoding="utf-8") + "\nx = a" + ".b" * _TOO_DEEP + "\n", "utf-8")
    return "render_output.py"


@pytest.mark.parametrize(
    "breakage",
    [_target_nested_too_deeply, _target_enum_nested_too_deeply, _renderer_nested_too_deeply],
)
def test_a_pack_file_nested_too_deeply_is_2_naming_it(tmp_path, capsys, breakage):
    """RecursionError is no ValueError, so each read or check of target.json has to catch it.

    Measured before: json.loads raised it on the first target.json, and the
    verifier's target_problems on the second, and load_pack let it out, so
    the catch-all printed an [internal] line, exit 1, and a traceback. A
    module that compile() cannot take was a 2 already.
    """
    root = copy_toy_pack(tmp_path / "pack")
    path = root / breakage(root)
    d = _task_dir(tmp_path)
    code = _run(root, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert str(path) in captured.err
    assert "Traceback" not in captured.err
    assert not (d / "calibration.json").exists()


# Each edit makes one pack function return a value that holds a list that holds
# itself: in each item's fields for parse, in its record's fields for echo, as a
# file's text for render, and as the id for new_id. JSON data has no cycles, so
# only the pack's code can make one.
_CYCLE = "    loop = []\n    loop.append(loop)\n"
_CYCLIC_RESULTS = {
    "parse": (
        "parse_output.py",
        _ITEM_FIELDS,
        _ITEM_FIELDS
        + _CYCLE.replace("    ", "            ")
        + '            fields["loop"] = loop\n',
    ),
    "echo": (
        "render_echo.py",
        "    return {\n",
        _CYCLE + '    fields["loop"] = loop\n    return {\n',
    ),
    "render": (
        "render_output.py",
        "    return files\n",
        _CYCLE + '    files["out/loop.txt"] = loop\n    return files\n',
    ),
    "new_id": (
        "render_output.py",
        '    return f"{prefix}i{n}"\n',
        '    loop = [f"{prefix}i{n}"]\n    loop.append(loop)\n    return loop\n',
    ),
}


@pytest.mark.parametrize("function", list(_CYCLIC_RESULTS))
def test_a_pack_result_that_holds_itself_is_2_naming_the_pack_file(tmp_path, capsys, function):
    """Only the pack can make a cycle, so it is a pack error, as a pack that does not load is.

    Measured before: a parse that put such a list in each item gave exit 1,
    with "the graph holds a value nested too deeply to copy or check" against
    reference_a.json and reference_b.json, which are correct. The verifier's
    walk of the graph followed the cycle until the recursion limit.
    """
    name, old, new = _CYCLIC_RESULTS[function]
    pack = _edited_pack(tmp_path, name, old, new)
    d = _task_dir(tmp_path)
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"{pack.root / name}: {function}() returned a value that contains itself" in captured.err
    assert "Traceback" not in captured.err
    assert not (d / "calibration.json").exists()


# Each edit makes a pack function print a line each time it runs, as a
# forgotten debug print does.
_PRINTS = {
    "parse": (
        "parse_output.py",
        "def parse(files, seed):\n",
        'def parse(files, seed):\n    print("debug: parse")\n',
    ),
    "render": (
        "render_output.py",
        '    items = [r for r in graph["records"] if r["type"] == "item"]\n',
        '    print("debug: render")\n'
        '    items = [r for r in graph["records"] if r["type"] == "item"]\n',
    ),
}


def _pack_with(root, *edits):
    """-> the root of a copy of the toy pack with each (file, old, new) edit made in it."""
    pack = copy_toy_pack(root)
    for name, old, new in edits:
        path = pack / name
        text = path.read_text(encoding="utf-8")
        assert text.count(old) == 1, (name, old)
        path.write_text(text.replace(old, new), encoding="utf-8")
    return pack


@pytest.mark.parametrize("finds", [False, True])
@pytest.mark.parametrize("function", list(_PRINTS))
def test_a_pack_that_prints_leaves_stdout_as_it_is_when_it_does_not(
    tmp_path, capsys, function, finds
):
    """What a pack function prints goes to stderr, so stdout holds only the findings or the path.

    With `finds`, the render also raises on an item with no area, so the run
    gives findings. Measured before: a render that printed a line gave exit
    0 with 22 of those lines on stdout before the verdict path, and on a 1
    they sat among the findings.
    """
    raises = [
        ("render_output.py", *_render_raises('"area" not in record["fields"]', "has no area"))
    ]

    def run(edits):
        root = tmp_path / str(len(edits))
        pack = _pack_with(root / "pack", *(raises if finds else []), *edits)
        d = _task_dir(root)
        code = _run(pack, d)
        captured = capsys.readouterr()
        return code, captured.out.replace(str(d), "<task>"), captured.err

    quiet, loud = run([]), run([_PRINTS[function]])
    assert quiet[0] == loud[0] == (1 if finds else 0), loud
    assert loud[1] == quiet[1]
    assert loud[1].strip()
    assert f"debug: {function}" not in quiet[2]
    assert f"debug: {function}" in loud[2]


def test_a_pack_that_prints_before_a_pack_error_leaves_stdout_empty(tmp_path, capsys):
    """A parse that prints and returns a value that holds itself: exit 2, and stdout is empty.

    Measured before: "debug: parse" was on stdout.
    """
    pack = _pack_with(tmp_path / "pack", _PRINTS["parse"], _CYCLIC_RESULTS["parse"])
    d = _task_dir(tmp_path)
    code = _run(pack, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert "debug: parse" in captured.err
    assert f"{pack / 'parse_output.py'}: parse() returned a value that contains itself" in (
        captured.err
    )
    assert not (d / "calibration.json").exists()


def test_a_pack_result_that_shares_a_value_is_no_cycle(tmp_path, capsys):
    """Two places that hold one list are not a cycle: only a value inside itself is one."""
    shared = '            shared = []\n            fields["shared"] = [shared, {"again": shared}]\n'
    pack = _edited_pack(tmp_path, "parse_output.py", _ITEM_FIELDS, _ITEM_FIELDS + shared)
    d = _task_dir(tmp_path)
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    assert "contains itself" not in captured.err
    said = "the pack's round trip changes record i1 (shared)"
    assert _lines(captured.out) == [
        _finding(d, f"{key}.json", f"{key}: {said}") for key in ("reference_a", "reference_b")
    ]


# An object as pandas.NA is: == gives itself, and bool() of it raises.
_AMBIGUOUS_SOURCE = (
    "\n\nclass _Ambiguous:\n"
    "    def __eq__(self, other):\n"
    "        return self\n\n"
    "    def __bool__(self):\n"
    '        raise TypeError("boolean value of NA is ambiguous")\n\n'
    "    __hash__ = object.__hash__\n"
)
# For each value that JSON cannot hold: the expression, and its type's name.
_NOT_JSON = [
    ("_Ambiguous()", "_Ambiguous"),
    ("{1, 2}", "set"),
    ("b'x'", "bytes"),
    ("(c for c in 'x')", "generator"),
]
# Where each edit puts `x` in a record's fields: in each item for parse, and
# in the one item for echo.
_FIELD_X = {
    "parse": ("parse_output.py", _ITEM_FIELDS, _ITEM_FIELDS + '            fields["x"] = VALUE\n'),
    "echo": (
        "render_echo.py",
        '        "extra": False,\n',
        '        "extra": False,\n        "x": VALUE,\n',
    ),
}


def _with_field_x(tmp_path, function, value):
    """-> a toy pack copy whose `function` puts `value` in a record's fields as `x`."""
    name, old, new = _FIELD_X[function]
    pack = _edited_pack(tmp_path, name, old, new.replace("VALUE", value))
    path = pack.root / name
    path.write_text(path.read_text(encoding="utf-8") + _AMBIGUOUS_SOURCE, encoding="utf-8")
    return pack, name


@pytest.mark.parametrize("function", list(_FIELD_X))
@pytest.mark.parametrize(("value", "kind"), _NOT_JSON)
def test_a_value_json_cannot_hold_inside_a_pack_result_is_2_naming_its_place(
    tmp_path, capsys, function, value, kind
):
    """No task file is read into such a value, so only the pack's code can make one.

    Measured before, with each value at fields.x of each item: the object
    that acts as pandas.NA was an [internal] line and a traceback from parse,
    and exit 0 from echo; a set or bytes from parse were round-trip findings
    against reference_a.json and reference_b.json, which are correct; a
    generator was a copy error.
    """
    pack, name = _with_field_x(tmp_path, function, f"[{{'y': {value}}}]")
    d = _task_dir(tmp_path)
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    place = "records[0].fields.x[0].y"
    said = f"{function}() returned a value of type {kind} at {place}, not a JSON value"
    assert _lines(captured.err) == [f"error: {pack.root / name}: {said}"]
    assert "Traceback" not in captured.err
    assert "[internal]" not in captured.err
    assert not (d / "calibration.json").exists()


@pytest.mark.parametrize("function", list(_FIELD_X))
def test_a_key_that_is_not_a_string_inside_a_pack_result_is_2(tmp_path, capsys, function):
    pack, name = _with_field_x(tmp_path, function, "[{1: 'a'}]")
    d = _task_dir(tmp_path)
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    said = f"{function}() returned a key of type int at records[0].fields.x[0], not a string"
    assert _lines(captured.err) == [f"error: {pack.root / name}: {said}"]
    assert not (d / "calibration.json").exists()


def test_a_value_json_cannot_hold_in_a_field_the_round_trip_compares_is_2(tmp_path, capsys):
    """The object that acts as pandas.NA, as an item's name, which the round trip compares.

    Measured before: an [internal] line and a traceback, "calibrate raised
    TypeError: boolean value of NA is ambiguous", from the round trip's
    compare of the reference with its parse, and no verdict.
    """
    old = '            fields["extra"] = rid.startswith("x-")\n'
    new = old + '            fields["name"] = _Ambiguous()\n'
    pack = _edited_pack(tmp_path, "parse_output.py", old, new)
    path = pack.root / "parse_output.py"
    path.write_text(path.read_text(encoding="utf-8") + _AMBIGUOUS_SOURCE, encoding="utf-8")
    d = _task_dir(tmp_path)
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    said = "parse() returned a value of type _Ambiguous at records[0].fields.name, not a JSON value"
    assert _lines(captured.err) == [f"error: {path}: {said}"]
    assert "Traceback" not in captured.err
    assert not (d / "calibration.json").exists()


# A NaN and a tuple, each in `x`: JSON data can hold both, since the seed's
# reader takes NaN, and a tuple is written as a list. The exit each one gives.
_JSON_AFTER_ALL = [
    ("parse", "[{'y': float('nan')}]", 1),
    ("echo", "[{'y': float('nan')}]", 1),
    ("parse", "({'y': 1},)", 1),
    ("echo", "({'y': 1},)", 0),
]


@pytest.mark.parametrize(("function", "value", "exit_code"), _JSON_AFTER_ALL)
def test_a_nan_or_a_tuple_inside_a_pack_result_is_no_pack_error(
    tmp_path, capsys, function, value, exit_code
):
    """Neither is a pack error. A NaN deep in the fields is the verifier's to refuse, a finding.

    The toy pack writes `x` to no file, so parse's round trip of a reference
    loses it, a finding, and echo's graph is not compared with a reference.
    """
    pack, _ = _with_field_x(tmp_path, function, value)
    d = _task_dir(tmp_path)
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == exit_code, captured
    assert bool(captured.out.strip()) is True
    assert "error: " not in captured.err
    assert validate_artifact(d / "calibration.json", "calibration") == []


# The first line of each pack function, and the module that defines it.
_HEADS = {
    "parse": ("parse_output.py", "def parse(files, seed):\n"),
    "echo": ("render_echo.py", "def echo(seed):\n"),
    "render": ("render_output.py", "def render(graph, seed):\n"),
    "new_id": ("render_output.py", "def new_id(graph, record, seed):\n"),
}
_NOT_A_GRAPH = "not a record graph (a dict)"
_NOT_AN_ID = "not an id (a string)"
# For each pack function, results whose type its contract does not allow: the
# expression the function returns, and what the error says it returned.
_WRONG_TYPES = {
    "parse": [
        ("None", f"a value of type NoneType, {_NOT_A_GRAPH}"),
        ("5", f"a value of type int, {_NOT_A_GRAPH}"),
        ("[]", f"a value of type list, {_NOT_A_GRAPH}"),
        ("'graph'", f"a value of type str, {_NOT_A_GRAPH}"),
    ],
    "echo": [
        ("None", f"a value of type NoneType, {_NOT_A_GRAPH}"),
        ("5", f"a value of type int, {_NOT_A_GRAPH}"),
        ("[]", f"a value of type list, {_NOT_A_GRAPH}"),
        ("'graph'", f"a value of type str, {_NOT_A_GRAPH}"),
    ],
    "render": [
        ("None", "a value of type NoneType, not its files (a dict of paths to texts)"),
        ("5", "a value of type int, not its files (a dict of paths to texts)"),
        ("['out/i1.txt']", "a value of type list, not its files (a dict of paths to texts)"),
        ("'files'", "a value of type str, not its files (a dict of paths to texts)"),
        ("{5: 'x'}", "a key of type int, not a string"),
        ("{'out/i1.txt': None}", "a text of type NoneType for 'out/i1.txt', not a string"),
        ("{'out/i1.txt': {'name': 'x'}}", "a text of type dict for 'out/i1.txt', not a string"),
    ],
    "new_id": [
        ("None", f"a value of type NoneType, {_NOT_AN_ID}"),
        ("5", f"a value of type int, {_NOT_AN_ID}"),
        ("['i9']", f"a value of type list, {_NOT_AN_ID}"),
        ("{'id': 'i9'}", f"a value of type dict, {_NOT_AN_ID}"),
    ],
}


@pytest.mark.parametrize(
    ("function", "value", "said"),
    [(function, *case) for function, cases in _WRONG_TYPES.items() for case in cases],
)
def test_a_pack_result_of_a_type_its_contract_does_not_allow_is_2(
    tmp_path, capsys, function, value, said
):
    """Only the pack's code can return a type its contract does not allow, so it is a pack error.

    Measured before, for this sweep: a parse that gave no dict was a finding
    that the verifier refuses the graph, against reference_a.json and
    reference_b.json, which are correct; an echo that gave no dict was the
    same finding against task.json; a render that gave no dict of strings
    was "the pack's parse raised", naming the function it was given to; a
    new_id that gave None or an int passed the gate with exit 0, and one that
    gave a list or a dict was an [internal] line and a traceback. A generator
    as render's text or as new_id's id was the copy error of
    test_a_pack_result_that_cannot_be_copied_is_2_naming_the_pack_file, exit 2.
    """
    name, head = _HEADS[function]
    pack = _edited_pack(tmp_path, name, head, f"{head}    return {value}\n")
    d = _task_dir(tmp_path)
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert _lines(captured.err) == [f"error: {pack.root / name}: {function}() returned {said}"]
    assert "Traceback" not in captured.err
    assert "[internal]" not in captured.err
    assert not (d / "calibration.json").exists()


def test_a_made_up_number_past_an_int_too_large_for_a_float_is_an_int(tmp_path, capsys):
    """f2 needs three tags values, and the vocabulary offers an int of 401 digits and 1.5.

    The third value is made up past the largest, the int, so it is an int
    too. Measured before: float() of that int raised OverflowError, an
    [internal] line and a traceback, and no verdict. Before made-up values
    took the field's shape, this task gave exit 0.
    """
    f2 = fact("f2", kind="distinct_values", select={}, field="tags", min=3)
    vocabulary = {"item": {"area": ["north", "south", "docs"], "tags": [10**400, 1.5]}}
    d = _task_dir(tmp_path, t=task((R1, R2), (F1, f2), vocabulary=vocabulary))
    code = _run(TOY_PACK, d)
    captured = capsys.readouterr()
    assert code == 0, captured
    assert "Traceback" not in captured.err
    assert _lines(captured.out) == [str(d / "calibration.json")]


# A copy of the toy pack whose new_id gives a summary draft the one id a summary
# can have, as the epic-creator pack does for its summary and review records.
# When the graph already has a summary, that id is in use, and the probe that
# asked for it refuses it.
_ONE_SUMMARY_ID = '    if record.get("type") == "summary":\n        return "summary"\n'
# r4: at most one summary. wrong_r4 asks new_id for a second summary.
_AT_MOST_ONE_SUMMARY = fact("r4", kind="count", select={"type": "summary"}, min=0, max=1)


def test_a_new_id_that_gives_the_one_id_of_a_record_in_use_is_a_finding(tmp_path, capsys):
    """A correct new_id can give an id in use: the one id of a record the target allows once.

    The probe refuses that id with a ProbeError, as it does any id in use,
    and the run goes on. Here wrong_r4 has no other edit, so it is one
    finding, and a verdict is written. Measured with the epic-creator pack:
    a PackError for that id stopped the run of 6 of 30 real tasks.
    """
    name, head = _HEADS["new_id"]
    pack = _edited_pack(tmp_path, name, head, head + _ONE_SUMMARY_ID)
    d = _task_dir(tmp_path, t=_task(required=(R1, R2, R3, _AT_MOST_ONE_SUMMARY)))
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    said = "wrong_r4: r4 cannot be made false: the pack's new_id gave 'summary', an id the graph"
    assert _lines(captured.out) == [_finding(d, "task.json", f"{said} already has")]
    assert "error: " not in captured.err
    assert validate_artifact(d / "calibration.json", "calibration") == []


@pytest.mark.parametrize("function", ["parse", "echo"])
def test_an_empty_graph_from_parse_or_echo_stays_a_finding(tmp_path, capsys, function):
    """A graph the verifier refuses is a finding, an empty dict included.

    The line goes by what a correct pack can do: a correct parse or echo can
    return a graph the verifier refuses from task data, as the echo does for
    a NaN in seed.json (test_an_echo_graph_refused_for_a_seed_value_is_a_finding_on_seed_json).
    A pin: this was exit 1 before the type check, and it stays so.
    """
    name, head = _HEADS[function]
    pack = _edited_pack(tmp_path, name, head, f"{head}    return {{}}\n")
    d = _task_dir(tmp_path)
    code = _run(pack.root, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    lines = _lines(captured.out)
    assert lines
    assert all("returned a graph the verifier refuses: " in line for line in lines), lines
    assert validate_artifact(d / "calibration.json", "calibration") == []


@pytest.mark.parametrize("name", [*PACK_FILES, *OPTIONAL_FILES])
@pytest.mark.parametrize("make", [_as_fifo, _as_directory, _as_link_to_a_device])
def test_a_pack_file_that_is_not_a_regular_file_is_2(tmp_path, capsys, make, name):
    """Refused by name, before it is read or imported: a FIFO nobody writes to would never return.

    Measured before: target.json was read with a blocking read_text, and each
    module with importlib's blocking read, so the command hung until a writer
    came. _writer_for is that writer here, so the test cannot hang. A directory
    and a link to a device are refused the same way.
    """
    root = copy_toy_pack(tmp_path / "pack")
    d = _task_dir(tmp_path)
    path = root / name
    with make(path) as blocked:
        code = _run(root, d)
    captured = capsys.readouterr()
    assert not blocked, "the open of the FIFO blocked until a writer came"
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"{path} is not a regular file" in captured.err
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


def _spelled_absolute(d, name):
    return str(d / name)


def _spelled_relative(d, name):
    """Relative to tmp_path, the folder the test runs in."""
    return f"task/{name}"


def _spelled_with_dotdot(d, name):
    return str(d / ".." / "task" / name)


def _spelled_through_a_link(d, name):
    """Through a symlink to the task directory."""
    link = d.parent / "link-to-task"
    if not link.is_symlink():
        link.symlink_to(d)
    return str(link / name)


_SPELLINGS = [_spelled_absolute, _spelled_relative, _spelled_with_dotdot, _spelled_through_a_link]


@pytest.mark.parametrize("name", TASK_FILES)
@pytest.mark.parametrize("spell", _SPELLINGS)
def test_an_out_that_names_a_task_file_is_refused_with_2(
    tmp_path, capsys, monkeypatch, spell, name
):
    """The verdict must not replace an input: the file is left as it was, and nothing is written."""
    d = _task_dir(tmp_path)
    monkeypatch.chdir(tmp_path)
    before = (d / name).read_bytes()
    out = spell(d, name)
    code = _run(TOY_PACK, d, "--out", out)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--out {out} is the task file {name}" in captured.err
    assert (d / name).read_bytes() == before
    assert not (d / "calibration.json").exists()


@pytest.mark.parametrize("spell", _SPELLINGS)
def test_an_out_that_names_a_missing_task_file_is_refused_with_2(
    tmp_path, capsys, monkeypatch, spell
):
    """Refused by the path alone: the verdict must not become the task file a repair will write."""
    d = _task_dir(tmp_path)
    monkeypatch.chdir(tmp_path)
    (d / "task.json").unlink()
    out = spell(d, "task.json")
    code = _run(TOY_PACK, d, "--out", out)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--out {out} is the task file task.json" in captured.err
    assert not (d / "task.json").exists()


def test_an_out_that_names_a_task_file_in_another_case_is_refused_with_2(tmp_path, capsys):
    """Where the file system ignores case, TASK.json and task.json are one file."""
    d = _task_dir(tmp_path)
    if not (d / "TASK.json").exists():
        pytest.skip("this file system tells TASK.json from task.json")
    before = (d / "task.json").read_bytes()
    out = str(d / "TASK.json")
    code = _run(TOY_PACK, d, "--out", out)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--out {out} is the task file task.json" in captured.err
    assert (d / "task.json").read_bytes() == before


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


def test_a_default_out_that_links_to_a_task_file_is_refused_with_2(tmp_path, capsys):
    """The message names the default, since no --out was passed."""
    d = _task_dir(tmp_path)
    before = (d / "task.json").read_bytes()
    (d / "calibration.json").symlink_to(d / "task.json")
    assert _run(TOY_PACK, d) == 2
    captured = capsys.readouterr()
    _usage_error(captured)
    want = f"the default --out {d / 'calibration.json'} is the task file task.json"
    assert want in captured.err
    assert (d / "task.json").read_bytes() == before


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


# --- an older verdict at --out --------------------------------------------------
# S1's verifier measured the defect these pin: a refusal after a scored run left
# the old score 1.0 in place, to be read as this run's.


def _passed_once(tmp_path, *extra):
    """-> the task directory, after a run that passed and wrote its verdict."""
    d = _task_dir(tmp_path)
    assert _run(TOY_PACK, d, *extra) == 0
    return d


def test_an_older_verdict_is_removed_when_a_task_file_is_unusable(tmp_path, capsys):
    d = _passed_once(tmp_path)
    assert read_json(d / "calibration.json")["ok"] is True
    capsys.readouterr()
    (d / "task.json").write_text('{"contract": ', encoding="utf-8")
    code = _run(TOY_PACK, d)
    captured = capsys.readouterr()
    assert code == 1, captured
    (line,) = _lines(captured.out)
    assert line.startswith(_finding(d, "task.json", "malformed JSON in "))
    assert not (d / "calibration.json").exists()


def test_an_older_verdict_is_removed_when_the_pack_does_not_load(tmp_path, capsys):
    out = tmp_path / "verdict.json"
    d = _passed_once(tmp_path, "--out", str(out))
    assert read_json(out)["ok"] is True
    capsys.readouterr()
    root = copy_toy_pack(tmp_path / "pack")
    blamed = _without_parser(root)
    code = _run(root, d, "--out", str(out))
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert blamed in captured.err
    assert not out.exists()


def test_an_older_verdict_that_cannot_be_removed_is_2_naming_it(tmp_path, capsys):
    """A verdict that cannot be removed must not be trusted, so the gate does not run."""
    if _running_as_root:
        pytest.skip(_ROOT_SKIP)
    locked = tmp_path / "locked"
    locked.mkdir()
    out = locked / "verdict.json"
    d = _passed_once(tmp_path, "--out", str(out))
    capsys.readouterr()
    before = out.read_bytes()
    locked.chmod(0o555)
    try:
        code = _run(TOY_PACK, d, "--out", str(out))
    finally:
        locked.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"could not remove {out}: " in captured.err
    assert out.read_bytes() == before


def test_an_older_verdict_is_removed_when_the_pack_is_not_a_directory(tmp_path, capsys):
    """The removal comes before the --pack check, so a mistyped --pack leaves no verdict."""
    d = _passed_once(tmp_path)
    assert read_json(d / "calibration.json")["ok"] is True
    capsys.readouterr()
    code = _run(tmp_path / "no-pack", d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--pack {tmp_path / 'no-pack'} is not a directory" in captured.err
    assert not (d / "calibration.json").exists()


def test_an_older_verdict_is_removed_when_the_task_dir_does_not_exist(tmp_path, capsys):
    """An --out outside the task directory, so the removal can reach it."""
    out = tmp_path / "verdict.json"
    _passed_once(tmp_path, "--out", str(out))
    assert read_json(out)["ok"] is True
    capsys.readouterr()
    code = _run(TOY_PACK, tmp_path / "no-task", "--out", str(out))
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--task-dir {tmp_path / 'no-task'} is not a directory" in captured.err
    assert not out.exists()


def test_a_task_dir_that_is_a_file_is_2_and_names_no_older_verdict(tmp_path, capsys):
    """The default --out is then under a file, where no older verdict can be.

    So the removal goes on, and the --task-dir check names the real problem.
    """
    task_dir = _a_file(tmp_path)
    code = _run(TOY_PACK, task_dir)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--task-dir {task_dir} is not a directory" in captured.err
    assert "older verdict" not in captured.err
    assert "could not remove" not in captured.err


def test_a_blank_task_dir_removes_nothing_in_the_current_folder(tmp_path, capsys, monkeypatch):
    """Blank flags are refused before the removal.

    Path("") is the current folder, so the default --out would be the
    calibration.json there, which is not this run's to remove.
    """
    monkeypatch.chdir(tmp_path)
    kept = tmp_path / "calibration.json"
    kept.write_text("keep\n", encoding="utf-8")
    code = main(["calibrate", "--pack", str(TOY_PACK), "--task-dir", ""])
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert "--task-dir must not be empty or blank" in captured.err
    assert kept.read_text(encoding="utf-8") == "keep\n"


def test_an_out_in_a_folder_that_cannot_be_searched_is_2_and_claims_no_older_verdict(
    tmp_path, capsys
):
    """No one can tell whether a verdict is there, so the message does not say one is."""
    if _running_as_root:
        pytest.skip(_ROOT_SKIP)
    d = _task_dir(tmp_path)
    locked = tmp_path / "locked"
    locked.mkdir()
    out = locked / "verdict.json"
    locked.chmod(0o600)
    try:
        code = _run(TOY_PACK, d, "--out", str(out))
    finally:
        locked.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"could not remove {out}: " in captured.err
    assert "older verdict" not in captured.err
    assert list(locked.iterdir()) == []
    assert not (d / "calibration.json").exists()


# --- an --out in the pack directory ---------------------------------------------
# The removal of an older verdict would delete a pack file, so an --out in the
# pack directory is refused before it, by its path alone. The pack is a copy in
# each test, so a run that does delete a file never touches the fixture.


def _in_pack_absolute(root, name):
    return str(root / name)


def _in_pack_relative(root, name):
    """Relative to tmp_path, the folder the test runs in."""
    return f"pack/{name}"


def _in_pack_with_dotdot(root, name):
    return str(root / ".." / "pack" / name)


def _in_pack_through_a_link(root, name):
    """Through a symlink to the pack directory."""
    link = root.parent / "link-to-pack"
    link.symlink_to(root)
    return str(link / name)


@pytest.mark.parametrize(
    "spell",
    [_in_pack_absolute, _in_pack_relative, _in_pack_with_dotdot, _in_pack_through_a_link],
)
def test_an_out_that_names_a_pack_file_is_refused_with_2(tmp_path, capsys, monkeypatch, spell):
    """The pack file is left byte for byte as it was, and no verdict is written."""
    root = copy_toy_pack(tmp_path / "pack")
    d = _task_dir(tmp_path)
    monkeypatch.chdir(tmp_path)
    before = (root / "target.json").read_bytes()
    out = spell(root, "target.json")
    code = _run(root, d, "--out", out)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--out {out} is the --pack directory {root} or a path in it" in captured.err
    assert (root / "target.json").read_bytes() == before
    assert not (d / "calibration.json").exists()


def test_an_out_that_names_a_pack_file_in_another_case_is_refused_with_2(tmp_path, capsys):
    """Where the file system ignores case, PACK/target.json is a file in the pack."""
    root = copy_toy_pack(tmp_path / "pack")
    if not (tmp_path / "PACK").exists():
        pytest.skip("this file system tells PACK from pack")
    d = _task_dir(tmp_path)
    before = (root / "target.json").read_bytes()
    out = str(tmp_path / "PACK" / "target.json")
    code = _run(root, d, "--out", out)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--out {out} is the --pack directory {root} or a path in it" in captured.err
    assert (root / "target.json").read_bytes() == before


def test_an_out_that_names_a_new_file_in_the_pack_is_refused_with_2(tmp_path, capsys):
    """Nothing is written: not the file, and not a verdict anywhere else."""
    root = copy_toy_pack(tmp_path / "pack")
    d = _task_dir(tmp_path)
    before = sorted(path.name for path in root.iterdir())
    out = root / "new.json"
    code = _run(root, d, "--out", str(out))
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--out {out} is the --pack directory {root} or a path in it" in captured.err
    assert not out.exists()
    assert sorted(path.name for path in root.iterdir()) == before
    assert not (d / "calibration.json").exists()


def test_an_out_that_is_the_pack_directory_is_refused_with_2(tmp_path, capsys):
    root = copy_toy_pack(tmp_path / "pack")
    d = _task_dir(tmp_path)
    code = _run(root, d, "--out", str(root))
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--out {root} is the --pack directory {root} or a path in it" in captured.err
    assert (root / "target.json").is_file()


def test_an_out_in_a_pack_that_does_not_exist_is_refused_with_2(tmp_path, capsys):
    """The check reads only paths, so it does not need the pack to exist."""
    d = _task_dir(tmp_path)
    root = tmp_path / "no-pack"
    out = root / "verdict.json"
    code = _run(root, d, "--out", str(out))
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--out {out} is the --pack directory {root} or a path in it" in captured.err
    assert not root.exists()


def test_a_default_out_in_the_pack_directory_is_refused_with_2(tmp_path, capsys):
    """A task directory inside the pack puts the default --out there too."""
    root = copy_toy_pack(tmp_path / "pack")
    d = _task_dir(root)
    code = _run(root, d)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    want = f"the default --out {d / 'calibration.json'} is the --pack directory {root}"
    assert want in captured.err
    assert not (d / "calibration.json").exists()


def test_an_out_in_the_pack_through_its_real_path_is_refused_with_2(tmp_path, capsys):
    """--pack is a link to the pack, and --out names a pack file by its real path."""
    root = copy_toy_pack(tmp_path / "pack")
    link = tmp_path / "link-to-pack"
    link.symlink_to(root)
    d = _task_dir(tmp_path)
    before = (root / "target.json").read_bytes()
    out = root / "target.json"
    code = _run(link, d, "--out", str(out))
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--out {out} is the --pack directory {link} or a path in it" in captured.err
    assert (root / "target.json").read_bytes() == before
    assert not (d / "calibration.json").exists()


def test_an_out_under_a_regular_file_runs_the_gate_then_is_2(tmp_path, capsys, monkeypatch):
    """No older verdict can be under a file, so the run goes on, and the write fails.

    The gate runs first: the parent is found to be a file only when the verdict
    is written.
    """
    ran = []
    real_calibrate = rubrica.cli.calibrate

    def spy(*args):
        ran.append(True)
        return real_calibrate(*args)

    monkeypatch.setattr(rubrica.cli, "calibrate", spy)
    d = _task_dir(tmp_path)
    parent = tmp_path / "a-file"
    parent.write_text("keep\n", encoding="utf-8")
    out = parent / "verdict.json"
    code = _run(TOY_PACK, d, "--out", str(out))
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert ran == [True]
    assert f"could not write the verdict to {out}: " in captured.err
    assert parent.read_text(encoding="utf-8") == "keep\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["a-file", "task"]
    assert not (d / "calibration.json").exists()


# --- --run: the stage mode ------------------------------------------------------
# `rubrica calibrate --run RUN` runs calibrate_stage.calibrate_run over the toy
# artifact run (tests/toy_artifact.py), built up to challenge.


def _artifact_run(tmp_path, name="runs"):
    return build_toy_artifact_run(tmp_path / name, upto="challenge")


def _run_mode(run, *extra):
    return main(["calibrate", "--run", str(run.root), *extra])


def test_run_mode_exit_codes(tmp_path, capsys):
    """0 with an empty stdout on the clean run; 1 with one line per finding on the failing one."""
    clean = _artifact_run(tmp_path, "clean")
    code = _run_mode(clean)
    captured = capsys.readouterr()
    assert code == 0, captured
    assert captured.out == ""
    for sid in ARTIFACT_SIDS:
        assert validate_artifact(clean.calibration(sid), "calibration") == []

    failing = _artifact_run(tmp_path, "failing")
    reference_b_below_1(failing)
    code = _run_mode(failing)
    captured = capsys.readouterr()
    assert code == 1, captured
    recorded = read_json(failing.calibration("scn-plan"))["findings"]
    assert recorded
    assert _lines(captured.out) == [
        f"[calibrate] {failing.reference_b('scn-plan')}: {f['message']}" for f in recorded
    ]


def test_run_mode_an_integer_too_long_to_decode_is_1_naming_the_file(tmp_path, capsys):
    """One finding on that instance's task.json, and the other instance still gets its verdict.

    Measured before: exit 1 with one [internal] line naming the run root,
    "calibrate raised ValueError: Exceeds the limit (4300 digits)", and no verdict.
    """
    run = _artifact_run(tmp_path)
    path = run.artifact_task("scn-plan")
    path.write_text(TOO_MANY_DIGITS, encoding="utf-8")
    code = _run_mode(run)
    captured = capsys.readouterr()
    assert code == 1, captured
    assert _lines(captured.out) == [f"[calibrate] {path}: malformed JSON in {path}: {DIGITS_SAID}"]
    assert not run.calibration("scn-plan").exists()
    assert read_json(run.calibration("scn-quiet"))["ok"] is True


def test_run_mode_prints_a_message_with_a_newline_on_one_line(tmp_path, capsys):
    """The run's pack copy raises with a newline in its message; the verdict keeps the text."""
    run = _artifact_run(tmp_path)
    raises = _render_raises('"area" not in record["fields"]', "has no area\\n  and no tags")
    edit_pack_copy(run, "render_output.py", *raises)
    code = _run_mode(run)
    captured = capsys.readouterr()
    assert code == 1, captured
    lines = _lines(captured.out)
    assert lines
    said = "the pack's render raised ValueError: i1 has no area and no tags"
    assert f"[calibrate] {run.artifact_task('scn-plan')}: mute: {said}" in lines
    for line in lines:
        assert line.startswith("[calibrate] "), line
    mute = next(p for p in read_json(run.calibration("scn-plan"))["probes"] if p["name"] == "mute")
    assert mute["reason"] == "the pack's render raised ValueError: i1 has no area\n  and no tags"


@pytest.mark.parametrize(
    "flag", ["--pack", "--task-dir", "--outcome-class", "--out"], ids=lambda f: f[2:]
)
def test_run_cannot_be_combined_with_task_dir_options(tmp_path, capsys, flag):
    run = _artifact_run(tmp_path)
    out = tmp_path / "verdict.json"
    value = {
        "--pack": str(run.pack_dir),
        "--task-dir": str(run.instance_dir("scn-plan")),
        "--outcome-class": "success",
        "--out": str(out),
    }[flag]
    code = _run_mode(run, flag, value)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"--run cannot be combined with {flag}" in captured.err
    assert not run.calibration_dir.exists()
    assert not out.exists()
    assert not (run.instance_dir("scn-plan") / "calibration.json").exists()


@pytest.mark.parametrize(
    "argv",
    [
        ["calibrate"],
        ["calibrate", "--pack", str(TOY_PACK)],
        ["calibrate", "--outcome-class", "exempt"],
        ["calibrate", "--out", "verdict.json"],
    ],
    ids=["nothing", "pack-only", "outcome-class-only", "out-only"],
)
def test_neither_run_nor_task_dir_is_2(tmp_path, capsys, monkeypatch, argv):
    monkeypatch.chdir(tmp_path)
    code = main(argv)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert "--run" in captured.err
    assert "--task-dir" in captured.err
    assert list(tmp_path.iterdir()) == []


def test_task_dir_without_pack_is_2(tmp_path, capsys):
    """--pack stopped being required by argparse, so _calibrate requires it for --task-dir."""
    d = _task_dir(tmp_path)
    code = main(["calibrate", "--task-dir", str(d)])
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert "--pack" in captured.err
    assert not (d / "calibration.json").exists()


def test_run_mode_on_an_unusable_pack_is_2(tmp_path, capsys):
    run = _artifact_run(tmp_path)
    target = read_json(run.pack_target)
    target["note"] = "edited after intake"
    write_json(run.pack_target, target)
    code = _run_mode(run)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert (
        "the run's target pack is not usable, so calibrate cannot score the tasks of "
        "artifact-bound capability cap-plan, and writes nothing" in captured.err
    )
    assert not run.calibration_dir.exists()


def test_run_mode_on_a_run_with_no_world_model_is_2(tmp_path, capsys):
    run = build_toy_artifact_run(tmp_path / "runs", upto="intake")
    code = _run_mode(run)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"missing artifact: {run.world_model}" in captured.err


def test_run_mode_on_a_folder_that_is_not_a_run_is_2(tmp_path, capsys):
    code = main(["calibrate", "--run", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert "is not a run directory" in captured.err


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
@pytest.mark.parametrize("which", ["world_model", "scenarios"])
def test_run_mode_on_an_unreadable_world_model_or_scenario_list_is_2(tmp_path, capsys, which):
    run = _artifact_run(tmp_path)
    path = getattr(run, which)
    path.chmod(0)
    try:
        code = _run_mode(run)
    finally:
        path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert str(path) in captured.err
    assert not run.calibration_dir.exists()


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
def test_run_mode_on_an_unreadable_instance_file_is_2_and_writes_nothing(tmp_path, capsys):
    """scn-quiet comes second, so scn-plan's verdict is computed and still not written."""
    run = _artifact_run(tmp_path)
    path = run.artifact_task("scn-quiet")
    path.chmod(0)
    try:
        code = _run_mode(run)
    finally:
        path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert "Permission denied" in captured.err
    assert not run.calibration_dir.exists()


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
def test_run_mode_on_an_unreadable_instance_dir_is_2(tmp_path, capsys):
    run = _artifact_run(tmp_path)
    folder = run.instance_dir("scn-plan")
    folder.chmod(0)
    try:
        code = _run_mode(run)
    finally:
        folder.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert "Permission denied" in captured.err
    assert not run.calibration_dir.exists()


def test_run_mode_on_an_instance_file_that_is_a_fifo_is_2(tmp_path, capsys):
    run = _artifact_run(tmp_path)
    path = run.reference_a("scn-quiet")
    with _as_fifo(path) as blocked:
        code = _run_mode(run)
    captured = capsys.readouterr()
    assert blocked == [], "the reader blocked on the FIFO"
    assert code == 2, captured.out
    _usage_error(captured)
    assert f"{path} is not a regular file" in captured.err
    assert not run.calibration_dir.exists()


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
def test_run_mode_with_a_read_only_calibration_dir_is_2(tmp_path, capsys):
    """A verdict that cannot be written is no stage's defect: no re-dispatch fixes a mode."""
    run = _artifact_run(tmp_path)
    assert _run_mode(run) == 0
    before = {sid: run.calibration(sid).read_bytes() for sid in ARTIFACT_SIDS}
    reference_b_below_1(run)
    capsys.readouterr()
    run.calibration_dir.chmod(0o555)
    try:
        code = _run_mode(run)
    finally:
        run.calibration_dir.chmod(0o755)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert {sid: run.calibration(sid).read_bytes() for sid in ARTIFACT_SIDS} == before


@pytest.mark.parametrize("how", ["missing", "unresolvable-ref"])
def test_run_mode_with_an_unusable_seed_schema_is_2(tmp_path, capsys, monkeypatch, how):
    """The reader is --task-dir mode's, so a broken schema set is a 2 here too."""
    run = _artifact_run(tmp_path)
    root = tmp_path / f"schemas-{how}"
    shutil.copytree(schema_dir(), root)
    path = root / ARTIFACT_SCHEMAS["seed"]
    if how == "missing":
        path.unlink()
    else:
        text = path.read_text("utf-8")
        assert '"schema_version": { "const": "0.1" }' in text
        path.write_text(
            text.replace(
                '"schema_version": { "const": "0.1" }',
                '"schema_version": { "$ref": "absent-0.1.json#/x" }',
            ),
            "utf-8",
        )
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(root))
    code = _run_mode(run)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    _usage_error(captured)
    assert str(root) in captured.err
    assert not run.calibration_dir.exists()


# --- --run: the change notes ---------------------------------------------------------
# When a verdict replaces an earlier one, `calibrate --run` prints on stderr one
# note for each probe whose score moved, and one when the verdict now passes or
# now fails. A note is not a finding: the exit code and stdout are as before.

# An edit to the toy parser that drops the summary's note, so scores move.
_DROP_NOTE = ('fields = {"note": lines["note"]} if "note" in lines else {}', "fields = {}")


def test_run_mode_notes_each_score_that_moved_on_stderr(tmp_path, capsys):
    """The first verdicts replace none, so they give no note."""
    run = _artifact_run(tmp_path)
    assert _run_mode(run) == 0
    assert capsys.readouterr().err == ""
    edit_pack_copy(run, "parse_output.py", *_DROP_NOTE)
    code = _run_mode(run)
    captured = capsys.readouterr()
    assert code == 1, captured
    assert captured.out
    assert captured.err.splitlines() == [
        "note: calibration of scn-plan now fails",
        "note: calibration of scn-quiet changed: reference_a 1.0 -> 0.666667",
        "note: calibration of scn-quiet changed: reference_b 1.0 -> 0.666667",
        "note: calibration of scn-quiet changed: wrong_q-one 0.333333 -> 0.0",
        "note: calibration of scn-quiet changed: wrong_q-area 0.6 -> 0.3",
        "note: calibration of scn-quiet now fails",
    ]


def test_run_mode_a_probe_in_one_verdict_only_is_none_on_the_other_side(tmp_path, capsys):
    """The earlier verdicts are edited by hand; the pack is the same, so the new
    verdicts are the ones the builder's calibrate wrote. A probe the earlier
    verdict lacks is `none` before, and so is one whose score is not a finite
    number, an integer too large for a float included. A probe the new one
    lacks or does not score is `none` after, and one it lacks comes after the
    new verdict's probes. A move within calibrate.TOLERANCE is no change."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    plan = read_json(run.calibration("scn-plan"))
    plan["ok"] = False
    write_json(run.calibration("scn-plan"), plan)
    quiet = read_json(run.calibration("scn-quiet"))
    by_name = {probe["name"]: probe for probe in quiet["probes"]}
    by_name["mute"]["score"] += 1e-12
    by_name["echo"]["score"] = 0.2
    quiet["probes"] = [p for p in quiet["probes"] if p["name"] != "wrong_q-note"]
    quiet["probes"].append({**by_name["fabricate"], "name": "wrong_gone", "score": 0.5})
    by_name["fabricate"]["score"] = 10**400
    write_json(run.calibration("scn-quiet"), quiet)
    code = _run_mode(run)
    captured = capsys.readouterr()
    assert code == 0, captured
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "note: calibration of scn-plan now passes",
        "note: calibration of scn-quiet changed: echo 0.2 -> none",
        "note: calibration of scn-quiet changed: fabricate none -> 0.0",
        "note: calibration of scn-quiet changed: wrong_q-note none -> 0.666667",
        "note: calibration of scn-quiet changed: wrong_gone 0.5 -> none",
    ]


def test_run_mode_an_earlier_verdict_that_does_not_parse_gives_no_note(tmp_path, capsys):
    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    run.calibration("scn-plan").write_text("{not json", encoding="utf-8")
    write_json(run.calibration("scn-quiet"), ["not", "an", "object"])
    code = _run_mode(run)
    captured = capsys.readouterr()
    assert code == 0, captured
    assert captured.err == ""
    for sid in ARTIFACT_SIDS:
        assert read_json(run.calibration(sid))["ok"] is True


def test_calibrate_run_with_notes_writes_what_it_writes_without(tmp_path):
    """notes=None is calibrate_run as it was: the same findings and the same verdicts."""
    runs = [build_toy_artifact_run(tmp_path / name, upto="calibrate") for name in ("a", "b")]
    for run in runs:
        edit_pack_copy(run, "parse_output.py", *_DROP_NOTE)
    notes: list[str] = []
    without, with_notes = calibrate_run(runs[0]), calibrate_run(runs[1], notes=notes)
    assert notes
    assert [(f.artifact.relative_to(runs[0].root), f.message) for f in without] == [
        (f.artifact.relative_to(runs[1].root), f.message) for f in with_notes
    ]
    for sid in ARTIFACT_SIDS:
        assert runs[0].calibration(sid).read_bytes() == runs[1].calibration(sid).read_bytes()
