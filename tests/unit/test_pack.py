"""load_pack loads a target pack or refuses it by name, and the toy pack round-trips."""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import math
import os
import re
import sys
from pathlib import Path

import pytest

from rubrica.cli import main
from rubrica.errors import UsageError
from rubrica.pack import (
    CONTEXT_DIR,
    PACK_FILES,
    RESERVED_CASE_NAMES,
    Pack,
    PackError,
    allowed_values,
    context_name_problem,
    input_problems,
    input_records,
    load_pack,
    output_types,
    read_pack_target,
    target_extension_problems,
    target_problems,
)
from rubrica.suite import verify_artifacts as va
from rubrica.validate import validate_artifact
from tests.artifact_graphs import TARGET, TOY_CONTEXT, TOY_PACK, copy_toy_pack, graph, item, rec
from tests.toy_artifact import build_toy_artifact_run, edit_pack_copy, nest_deeply

SEED = {
    "schema_version": "0.1",
    "collections": {
        "run": [{"title": "Toy run"}],
        "areas": [{"name": "north"}, {"name": "south"}],
    },
}
# The toy pack's context file by its path in a case: its manifest name without
# the leading context/.
_TOY_CASE_CONTEXT = frozenset({TOY_CONTEXT.removeprefix(f"{CONTEXT_DIR}/")})

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0


def _bare(records):
    """Records without `file`: the parser sets it from the path, so a round trip ignores it."""
    return [{k: v for k, v in r.items() if k != "file"} for r in records]


def _edges(g):
    return sorted((e["from"], e["to"], e["kind"]) for e in g["edges"])


def _round_trip_graph():
    """Three items, one of them an `x-` item, a summary with a note, and both edge kinds.

    Each item carries the `extra` its id gives it, since the parser derives it.
    """
    return graph(
        item("i1", tags=["a"], extra=False),
        item("i2", extra=False),
        item("x-i3", extra=True),
        rec("summary", "summary", note="two builds wait on review"),
        edges=[("i2", "i1", "needs"), ("x-i3", "i2", "needs"), ("x-i3", "i1", "blocks")],
    )


def _edit_target(root, change):
    path = root / "target.json"
    target = json.loads(path.read_text(encoding="utf-8"))
    change(target)
    path.write_text(json.dumps(target), encoding="utf-8")
    return target


def test_the_toy_pack_loads():
    pack = load_pack(TOY_PACK)
    assert isinstance(pack, Pack)
    assert callable(pack.parse) and callable(pack.render) and callable(pack.new_id)
    assert callable(pack.echo) and callable(pack.render_input)
    assert pack.single_valued_edges == frozenset({"blocks"})


def test_toy_pack_target_is_target_plus_its_additions():
    expected = copy.deepcopy(TARGET)
    types = expected["artifact_types"]
    types["item"]["vocabulary_fields"].append("tags")
    types["item"]["list_fields"] = ["tags"]
    types["item"]["role"] = "output"
    types["item"]["values"] = {"extra": [True, False]}
    types["summary"]["role"] = "output"
    types["brief"] = {
        "role": "input",
        "records": {"run": {"required": ["title"]}, "areas": {"required": ["name"]}},
    }
    expected["single_valued_edges"] = ["blocks"]
    assert load_pack(TOY_PACK).target == expected


def test_output_and_input_helpers():
    toy = read_pack_target(TOY_PACK)
    assert output_types(toy) == {"item", "summary"}
    assert input_records(toy) == {
        "run": {"required": ["title"], "optional": []},
        "areas": {"required": ["name"], "optional": []},
    }
    assert allowed_values(toy, "item", "kind") == ["build", "study"]
    extra = allowed_values(toy, "item", "extra")
    # == alone would also accept [1, 0], since True == 1 in Python.
    assert extra == [True, False] and all(isinstance(v, bool) for v in extra)
    assert allowed_values(toy, "item", "name") == []


def _toy_types(target):
    return target["artifact_types"]


# Each change makes the toy target wrong in one way: (change, the type, the key).
# The verifier's target_problems still accepts every changed target, since a
# target's keys are open, so each problem is one only the pack's own check finds.
EXTENSION_CASES = {
    "unknown role": (
        lambda t: _toy_types(t)["summary"].update(role="reference"),
        "summary",
        "role",
    ),
    "input main_type": (lambda t: t.update(main_type="brief"), "brief", "main_type"),
    "input type without records": (
        lambda t: _toy_types(t)["brief"].pop("records"),
        "brief",
        "records",
    ),
    "input type with enums": (
        lambda t: _toy_types(t)["brief"].update(enums={"name": ["north"]}),
        "brief",
        "enums",
    ),
    "output type with records": (
        lambda t: _toy_types(t)["summary"].update(records={"notes": {"required": []}}),
        "summary",
        "records",
    ),
    "a collection of two input types": (
        lambda t: _toy_types(t).update(
            other={"role": "input", "records": {"areas": {"required": []}}}
        ),
        "other",
        "records",
    ),
    "values with an empty list": (
        lambda t: _toy_types(t)["item"]["values"].update(extra=[]),
        "item",
        "values",
    ),
    "values with a duplicate": (
        lambda t: _toy_types(t)["item"]["values"].update(extra=[True, True]),
        "item",
        "values",
    ),
    "values with a list value": (
        lambda t: _toy_types(t)["item"]["values"].update(extra=[True, ["a"]]),
        "item",
        "values",
    ),
    "values with NaN": (
        lambda t: _toy_types(t)["item"]["values"].update(extra=[math.nan]),
        "item",
        "values",
    ),
    "a field in enums and values": (
        lambda t: _toy_types(t)["item"]["values"].update(kind=["review"]),
        "item",
        "values",
    ),
}


@pytest.mark.parametrize("case", EXTENSION_CASES)
def test_target_extension_problems(case):
    change, rtype, key = EXTENSION_CASES[case]
    target = read_pack_target(TOY_PACK)
    assert target_extension_problems(target) == []
    change(target)
    assert va.target_problems(target) == []
    [problem] = target_extension_problems(target)
    assert repr(rtype) in problem
    assert key in problem


def test_an_extension_problem_is_a_pack_error(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    target = _edit_target(root, lambda t: t.update(main_type="brief"))
    [problem] = target_extension_problems(target)
    for read in (read_pack_target, load_pack):
        with pytest.raises(PackError) as raised:
            read(root)
        assert "target.json" in str(raised.value)
        assert problem in str(raised.value)


def test_a_target_without_roles_still_loads(tmp_path):
    """role defaults to output, so a pack written before roles existed loads unchanged."""
    root = copy_toy_pack(tmp_path / "pack")

    def strip(target):
        types = target["artifact_types"]
        del types["brief"]
        for spec in types.values():
            spec.pop("role")

    target = _edit_target(root, strip)
    assert all("role" not in spec for spec in target["artifact_types"].values())
    pack = load_pack(root)
    assert pack.target == target
    assert output_types(pack.target) == {"item", "summary"}
    assert input_records(pack.target) == {}


def test_read_pack_target_imports_nothing(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    modules = sorted(root.glob("*.py"))
    assert [m.name for m in modules] == [
        "parse_output.py",
        "render_echo.py",
        "render_input.py",
        "render_output.py",
    ]
    for module in modules:
        module.write_text('raise RuntimeError("imported")\n', encoding="utf-8")
    assert read_pack_target(root) == read_pack_target(TOY_PACK)
    with pytest.raises(PackError, match="RuntimeError"):
        load_pack(root)


def test_load_pack_reads_the_optional_render_input(tmp_path, toy_pack):
    seed = {
        "schema_version": "0.1",
        "collections": {"run": [{"title": "One area"}], "areas": [{"name": "north"}]},
    }
    assert toy_pack.render_input(seed) == {
        "fields": {"title": "One area"},
        "files": {"brief.md": "area: north\n"},
    }
    # One line per record, in the seed's order.
    assert toy_pack.render_input(SEED)["files"] == {"brief.md": "area: north\narea: south\n"}
    root = copy_toy_pack(tmp_path / "pack")
    (root / "render_input.py").unlink()
    pack = load_pack(root)
    assert pack.render_input is None
    assert callable(pack.parse) and callable(pack.echo)


def test_toy_render_input_returns_fields_and_files(toy_pack):
    out = toy_pack.render_input(SEED)
    assert set(out) == {"fields", "files"}
    assert out["fields"] == {"title": SEED["collections"]["run"][0]["title"]}
    assert "brief.md" in out["files"]
    # The toy's input passes the check, next to the toy's own context file.
    assert input_problems(out, _TOY_CASE_CONTEXT) == []


def test_the_toy_pack_round_trips(toy_pack):
    g = _round_trip_graph()
    back = toy_pack.parse(toy_pack.render(g, SEED), SEED)
    assert _bare(back["records"]) == _bare(g["records"])
    assert _edges(back) == _edges(g)
    assert back["problems"] == []
    assert back["complete"] is True
    assert va.graph_problems(back, toy_pack.target) == []
    x = next(r for r in back["records"] if r["id"] == "x-i3")
    assert x["fields"]["extra"] is True


def test_extra_follows_the_id_not_the_field(toy_pack):
    g = _round_trip_graph()
    g["records"][1]["fields"]["extra"] = True
    back = toy_pack.parse(toy_pack.render(g, SEED), SEED)
    i2 = next(r for r in back["records"] if r["id"] == "i2")
    assert i2["fields"]["extra"] is False


def test_an_empty_list_field_survives_the_round_trip(toy_pack):
    """mute empties list fields, so an empty `tags` must come back empty, not absent."""
    g = graph(item("i1", tags=[], extra=False), rec("summary", "summary"))
    back = toy_pack.parse(toy_pack.render(g, SEED), SEED)
    assert _bare(back["records"]) == _bare(g["records"])


def test_the_renderer_computes_the_count(toy_pack):
    g = _round_trip_graph()
    g["records"][3]["fields"]["count"] = 99
    files = toy_pack.render(g, SEED)
    assert "count: 3" in files["out/summary.txt"].splitlines()
    assert toy_pack.parse(files, SEED)["problems"] == []


def test_a_reference_to_a_missing_item_is_dangling_and_no_edge(toy_pack):
    files = {"out/i1.txt": "name: i1\nkind: build\nneeds: i9\n", "out/summary.txt": "count: 1\n"}
    back = toy_pack.parse(files, SEED)
    assert back["edges"] == []
    assert [(p["rule"], p["record"]) for p in back["problems"]] == [("dangling", "i1")]
    assert "i9" in back["problems"][0]["detail"]


def test_a_count_that_is_not_the_number_of_items_is_a_count_problem(toy_pack):
    files = {"out/i1.txt": "name: i1\nkind: build\n", "out/summary.txt": "count: 2\n"}
    back = toy_pack.parse(files, SEED)
    assert [(p["rule"], p["record"]) for p in back["problems"]] == [("count", "summary")]


def test_no_summary_is_incomplete(toy_pack):
    back = toy_pack.parse({}, SEED)
    assert back["complete"] is False
    assert back["incomplete"] == ["no summary"]
    assert va.graph_problems(back, toy_pack.target) == []


def test_new_id_numbers_past_the_largest_id(toy_pack):
    g = _round_trip_graph()
    assert toy_pack.new_id(g, {"type": "item", "fields": {"extra": False}}, SEED) == "i4"
    assert toy_pack.new_id(g, {"type": "item", "fields": {"extra": True}}, SEED) == "x-i4"
    assert toy_pack.new_id(graph(), {"type": "item", "fields": {}}, SEED) == "i1"


def test_the_test_seed_is_a_seed(tmp_path):
    """seed-0.1.json makes every collection a list of objects, so `areas` holds objects too."""
    path = tmp_path / "seed.json"
    path.write_text(json.dumps(SEED), encoding="utf-8")
    assert validate_artifact(path, "seed") == []


def test_echo_copies_the_seed(toy_pack):
    echoed = toy_pack.echo(SEED)
    assert va.graph_problems(echoed, toy_pack.target) == []
    [only] = [r for r in echoed["records"] if r["type"] == "item"]
    assert only["fields"]["name"] == "Toy run"
    assert only["fields"]["tags"] == ["north", "south"]
    assert echoed["edges"] == []


@pytest.mark.parametrize("read", [load_pack, read_pack_target])
@pytest.mark.parametrize("name", PACK_FILES)
def test_a_missing_pack_file_is_a_pack_error(tmp_path, name, read):
    root = copy_toy_pack(tmp_path / "pack")
    (root / name).unlink()
    with pytest.raises(PackError, match=re.escape(name)):
        read(root)


def test_a_pack_error_is_a_usage_error():
    """cli.py maps UsageError to exit 2: a pack that does not load is not the task's defect."""
    assert issubclass(PackError, UsageError)


def test_a_pack_without_echo_loads_with_echo_none(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    (root / "render_echo.py").unlink()
    pack = load_pack(root)
    assert pack.echo is None
    assert callable(pack.parse) and callable(pack.render) and callable(pack.new_id)


def test_a_target_the_verifier_refuses_is_a_pack_error(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    target = _edit_target(root, lambda t: t.pop("main_type"))
    problems = va.target_problems(target)
    assert problems
    with pytest.raises(PackError) as raised:
        load_pack(root)
    assert "target.json" in str(raised.value)
    for problem in problems:
        assert problem in str(raised.value)


def test_a_target_that_is_not_json_is_a_pack_error(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    (root / "target.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(PackError, match=re.escape("target.json")):
        load_pack(root)


def test_a_module_that_fails_to_import_is_a_pack_error(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    (root / "parse_output.py").write_text('raise RuntimeError("x")\n', encoding="utf-8")
    with pytest.raises(PackError, match=re.escape("parse_output.py")) as raised:
        load_pack(root)
    assert "RuntimeError" in str(raised.value)


def test_a_module_that_calls_sys_exit_at_import_is_a_pack_error(tmp_path):
    """SystemExit is not an Exception, so it is named: without the catch it ended the caller."""
    root = copy_toy_pack(tmp_path / "pack")
    (root / "parse_output.py").write_text("import sys\n\nsys.exit(0)\n", encoding="utf-8")
    with pytest.raises(PackError, match=re.escape("parse_output.py")) as raised:
        load_pack(root)
    assert "importing it raised SystemExit: 0" in str(raised.value)


def test_a_module_missing_its_function_is_a_pack_error(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    path = root / "render_output.py"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("def new_id(", "def _not_new_id("), encoding="utf-8")
    with pytest.raises(PackError, match=re.escape("render_output.py")) as raised:
        load_pack(root)
    assert "new_id" in str(raised.value)


def test_single_valued_edges_must_be_a_list_of_strings(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    _edit_target(root, lambda t: t.update(single_valued_edges="blocks"))
    # The reason, not the key alone: tmp_path is named after this test, so the
    # path in the message already holds "single_valued_edges".
    reason = "target.json: single_valued_edges is not a list of edge kinds"
    with pytest.raises(PackError, match=re.escape(reason)):
        load_pack(root)


@pytest.mark.parametrize(
    "change",
    [
        lambda t: t.update(contract="rubrica-target/v0"),
        lambda t: t.update(single_valued_edges="blocks"),
        lambda t: t.update(main_type="brief"),
    ],
    ids=["verifier", "single_valued_edges", "extension"],
)
def test_target_problems_is_what_read_pack_target_refuses(tmp_path, change):
    """check-refs holds a run's copy to target_problems, so it must be intake's own check."""
    assert target_problems(read_pack_target(TOY_PACK)) == []
    root = copy_toy_pack(tmp_path / "pack")
    target = _edit_target(root, change)
    problems = target_problems(target)
    assert problems
    with pytest.raises(PackError) as raised:
        read_pack_target(root)
    assert str(raised.value) == f"{root / 'target.json'}: {'; '.join(problems)}"


def test_target_problems_does_not_raise_on_a_target_that_is_not_an_object():
    assert target_problems(["not", "a", "target"]) == ["the target is a list, not an object"]


def test_target_problems_does_not_raise_on_a_target_nested_too_deep(tmp_path):
    """The verifier walks `enums` recursively, looking for a non-finite number. A
    target that json.loads still reads but whose enums nest deeper than Python's
    recursion limit gets one problem, not a RecursionError: check-refs, the seal
    and the reports read the run's copy, and intake gives the problem with
    target.json's path."""
    root = copy_toy_pack(tmp_path / "pack")
    nest_deeply(root / "target.json", "artifact_types", "item", "enums", "kind")
    target = json.loads((root / "target.json").read_text(encoding="utf-8"))
    assert target_problems(target) == ["target.json nests deeper than the checks can read"]
    with pytest.raises(PackError) as raised:
        read_pack_target(root)
    assert str(raised.value) == (
        f"{root / 'target.json'}: target.json nests deeper than the checks can read"
    )


@pytest.mark.parametrize("read", [load_pack, read_pack_target])
def test_an_unreadable_pack_dir_is_a_pack_error(tmp_path, read):
    """Named as unreadable, not as missing every file: a listing that fails is not an empty one."""
    if _running_as_root:
        pytest.skip("root reads a chmod-000 directory, so it is not unreadable")
    root = copy_toy_pack(tmp_path / "pack")
    root.chmod(0)
    try:
        with pytest.raises(PackError, match="cannot be read") as raised:
            read(root)
    finally:
        root.chmod(0o755)  # so tmp_path cleanup can remove it
    assert str(root) in str(raised.value)
    assert "has no" not in str(raised.value)


def test_two_packs_load_side_by_side(tmp_path):
    """Each module is named after its own path, so a second pack never shadows the first."""
    a = copy_toy_pack(tmp_path / "a")
    b = copy_toy_pack(tmp_path / "b")
    path = b / "render_output.py"
    text = path.read_text(encoding="utf-8")
    assert 'OUT = "out"' in text
    path.write_text(text.replace('OUT = "out"', 'OUT = "alt"'), encoding="utf-8")
    pack_a, pack_b = load_pack(a), load_pack(b)
    g = _round_trip_graph()
    assert all(p.startswith("out/") for p in pack_a.render(g, SEED))
    assert all(p.startswith("alt/") for p in pack_b.render(g, SEED))
    assert pack_a.render.__module__ != pack_b.render.__module__
    for pack, root in ((pack_a, a), (pack_b, b)):
        module = inspect.getmodule(pack.render)
        assert Path(module.__file__).resolve() == (root / "render_output.py").resolve()


# --- a pack that imports yaml ---------------------------------------------------
# PyYAML is the `packs` extra, not a dependency. A pack module that imports yaml
# where it is not installed is a PackError that names the extra, so the reader
# learns what to install. Blocking the module in sys.modules makes `import yaml`
# raise ModuleNotFoundError, as it does where PyYAML is not installed.

PACKS_EXTRA = "install the packs extra: pip install 'rubrica[packs]'"
_FUTURE = "from __future__ import annotations\n"


def _imports(module):
    """(old, new) for an edit that makes the toy parse_output.py import `module` at its top."""
    return _FUTURE, f"{_FUTURE}\nimport {module}  # noqa: F401\n"


def _yaml_pack(root):
    """-> a copy of the toy pack at `root` whose parse_output.py imports yaml."""
    root = copy_toy_pack(root)
    path = root / "parse_output.py"
    text = path.read_text(encoding="utf-8")
    assert text.count(_FUTURE) == 1, "fixture-cannot-reach: no __future__ import to follow"
    path.write_text(text.replace(*_imports("yaml")), encoding="utf-8")
    return root


def test_a_missing_yaml_names_the_packs_extra(tmp_path, monkeypatch):
    root = _yaml_pack(tmp_path / "pack")
    # The other direction first: with yaml importable, the same pack loads.
    assert callable(load_pack(root).parse)
    monkeypatch.setitem(sys.modules, "yaml", None)
    with pytest.raises(PackError) as raised:
        load_pack(root)
    message = str(raised.value)
    assert message.startswith(
        f"{root / 'parse_output.py'}: importing it raised ModuleNotFoundError"
    )
    assert message.endswith(PACKS_EXTRA)
    assert "rubrica[packs]" in message


def test_another_missing_module_does_not_name_the_packs_extra(tmp_path):
    """The extra holds yaml alone, so it is named for yaml alone."""
    root = copy_toy_pack(tmp_path / "pack")
    path = root / "parse_output.py"
    path.write_text(
        path.read_text(encoding="utf-8").replace(*_imports("rubrica_no_such_module")),
        encoding="utf-8",
    )
    with pytest.raises(PackError, match="ModuleNotFoundError") as raised:
        load_pack(root)
    assert "rubrica[packs]" not in str(raised.value)


@pytest.mark.parametrize("mode", ["task-dir", "run"])
def test_a_missing_yaml_is_2_naming_the_extra_in_both_cli_modes(
    tmp_path, capsys, monkeypatch, mode
):
    """Exit 2, not a finding: no run artifact is at fault, and no re-dispatch installs a library."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    if mode == "task-dir":
        root = _yaml_pack(tmp_path / "pack")
        out = tmp_path / "verdict.json"
        task_dir = run.instance_dir("scn-plan")
        argv = ["--pack", str(root), "--task-dir", str(task_dir), "--out", str(out)]
    else:
        edit_pack_copy(run, "parse_output.py", *_imports("yaml"))
        argv = ["--run", str(run.root)]
    monkeypatch.setitem(sys.modules, "yaml", None)
    code = main(["calibrate", *argv])
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert PACKS_EXTRA in captured.err
    assert not run.calibration_dir.exists()
    if mode == "task-dir":
        assert not out.exists()


# --- a pack function that imports a module as it runs ---------------------------
# A pack may import yaml inside a function, so load_pack runs fine and the import
# fails only when the gate calls the function. That is a PackError too, exit 2,
# with the same advice. As findings, a missing library would send every instance
# to its one repair, and then to rejection with failed_calibration.

_PARSE = "def parse(files, seed):\n"


def _parse_body(line):
    """(old, new) for an edit that makes the toy parse() run `line` first."""
    return _PARSE, f"{_PARSE}    {line}\n"


def _calibrate_argv(tmp_path, run, mode, old, new):
    """-> (argv, out) for `rubrica calibrate` in `mode`, with parse_output.py edited."""
    if mode == "task-dir":
        root = copy_toy_pack(tmp_path / "pack")
        path = root / "parse_output.py"
        text = path.read_text(encoding="utf-8")
        assert text.count(old) == 1, "fixture-cannot-reach: the edit is not once in parse_output.py"
        path.write_text(text.replace(old, new), encoding="utf-8")
        out = tmp_path / "verdict.json"
        task_dir = run.instance_dir("scn-plan")
        return ["--pack", str(root), "--task-dir", str(task_dir), "--out", str(out)], out
    edit_pack_copy(run, "parse_output.py", old, new)
    return ["--run", str(run.root)], None


@pytest.mark.parametrize("mode", ["task-dir", "run"])
@pytest.mark.parametrize(
    ("line", "module"),
    [
        ("import yaml", "yaml"),
        ("import rubrica_no_such_module", "rubrica_no_such_module"),
        # A package the pack imports from: the statement names it and each parent.
        ("from rubrica_no_such_pkg.sub import thing  # noqa: F401", "rubrica_no_such_pkg"),
        # yaml is the packs extra however the pack imports it.
        ("import importlib; importlib.import_module('ya' + 'ml')", "yaml"),
    ],
)
def test_a_lazy_yaml_import_names_the_packs_extra(
    tmp_path, capsys, monkeypatch, mode, line, module
):
    """Exit 2 naming the module, and the extra for yaml alone; no verdict, empty stdout.

    Only for a module the pack itself imports, by an import statement in one of its
    modules, or yaml: the test below gives the other side."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    argv, out = _calibrate_argv(tmp_path, run, mode, *_parse_body(line))
    monkeypatch.setitem(sys.modules, "yaml", None)
    code = main(["calibrate", *argv])
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out == ""
    assert "parse() raised ModuleNotFoundError" in captured.err
    assert module in captured.err
    assert (PACKS_EXTRA in captured.err) == (module == "yaml")
    assert not run.calibration_dir.exists()
    if out is not None:
        assert not out.exists()


@pytest.mark.parametrize("mode", ["task-dir", "run"])
@pytest.mark.parametrize(
    ("line", "said"),
    [
        ("raise ValueError('a pack bug')", "ValueError: a pack bug"),
        # ImportError but not ModuleNotFoundError: the module is there, a name in it is not.
        ("from os import rubrica_no_such_name  # noqa: F401", "ImportError: cannot import name"),
        # A module no import statement of the pack names: here the task's data picks
        # it, so a repair of the task can fix it. Measured before: exit 2, a PackError.
        (
            "import importlib; importlib.import_module('rubrica_fmt_' + str(len(seed)))",
            "ModuleNotFoundError: No module named 'rubrica_fmt_",
        ),
    ],
)
def test_another_raise_in_a_pack_function_is_still_a_finding(
    tmp_path, capsys, monkeypatch, mode, line, said
):
    """The control: only a ModuleNotFoundError of a module the pack imports stops the
    run. Other raises keep their findings."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    argv, out = _calibrate_argv(tmp_path, run, mode, *_parse_body(line))
    monkeypatch.setitem(sys.modules, "yaml", None)
    code = main(["calibrate", *argv])
    captured = capsys.readouterr()
    assert code == 1, captured.err
    lines = captured.out.splitlines()
    assert lines
    for printed in lines:
        assert f"the pack's parse raised {said}" in printed, printed
        assert printed.split(": ")[0].endswith(("task.json", "seed.json")), printed
    verdicts = [out] if out is not None else sorted(run.calibration_dir.iterdir())
    assert len(verdicts) == (1 if out is not None else 2)
    for path in verdicts:
        assert json.loads(path.read_text(encoding="utf-8"))["ok"] is False


def test_load_pack_records_the_sha256_of_each_file_it_read(tmp_path):
    """The bytes hashed are the bytes parsed or run, so a verdict can say which pack ran."""
    root = copy_toy_pack(tmp_path / "pack")
    files = sorted(p for p in root.iterdir() if p.is_file())
    assert [p.name for p in files] == sorted([*PACK_FILES, "render_echo.py", "render_input.py"])
    # The toy pack has a context/ folder too. load_pack reads no file in it.
    assert (root / CONTEXT_DIR).is_dir()
    assert load_pack(root).digests == {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files
    }
    (root / "render_echo.py").unlink()
    assert "render_echo.py" not in load_pack(root).digests


@pytest.mark.parametrize(
    "name",
    [
        "context/a",
        "context/notes/area-guide.txt",
        "context/.context/architecture/rhoai-3.0/A_Z-09.md",
        "context/..a/a..",
        # A reserved case name is refused only as the first segment after context/.
        "context/notes/input.yaml",
        "context/input.yaml.md",
        "context/.context/x.md",
    ],
)
def test_context_name_problem_takes_a_valid_name(name):
    assert context_name_problem(name) is None


@pytest.mark.parametrize(
    "name, words",
    [
        ("notes/a.txt", "context/"),
        ("context", "context/"),
        ("/context/a", "context/"),
        ("context/", "empty segment"),
        ("context//a", "empty segment"),
        ("context/a/", "empty segment"),
        ("context/bad name.txt", "'bad name.txt'"),
        ("context/bad:name.txt", "'bad:name.txt'"),
        ("context/a\\b", "'a\\\\b'"),
        ("context/a\n", "'a\\n'"),
        ("context/caf\u00e9.txt", "'caf\u00e9.txt'"),
        ("context/.", "'.'"),
        ("context/../target.json", "'..'"),
        ("context/a/../../b", "'..'"),
        ("context/__pycache__/a.pyc", "'__pycache__'"),
        # Each case holds a context file at its name without context/, so the
        # first segment after it may not be a name the harness reads there.
        ("context/annotations.yaml", "'annotations.yaml'"),
        ("context/Input.yaml", "'input.yaml'"),
        ("context/input.yaml/x", "'input.yaml'"),
        ("context/ANSWERS.YAML", "'answers.yaml'"),
    ],
)
def test_context_name_problem_refuses_a_name_outside_the_rule(name, words):
    problem = context_name_problem(name)
    assert isinstance(problem, str)
    assert words in problem


@pytest.mark.parametrize("name", RESERVED_CASE_NAMES)
def test_context_name_problem_refuses_each_reserved_case_name_first(name):
    for first in (name, name.upper()):
        problem = context_name_problem(f"{CONTEXT_DIR}/{first}")
        assert isinstance(problem, str)
        assert repr(name) in problem, problem
    assert context_name_problem(f"{CONTEXT_DIR}/notes/{name}") is None


def test_the_reserved_case_names_are_the_files_the_harness_reads_in_a_case():
    assert RESERVED_CASE_NAMES == (
        "input.yaml",
        "input.yml",
        "input.json",
        "answers.yaml",
        "annotations.yaml",
    )


@pytest.mark.parametrize(
    "result, needle",
    [
        ({"files": {}}, "fields"),
        ({"fields": {"1x": "a"}, "files": {}}, "1x"),
        ({"fields": {"t": 3}, "files": {}}, "t"),
        ({"fields": {}, "files": {"../x": "a"}}, "../x"),
        ({"fields": {}, "files": {"/abs": "a"}}, "/abs"),
        ({"fields": {}, "files": {"a/../../b": "a"}}, "a/../../b"),
        ({"fields": {}, "files": {"annotations.yaml": "a"}}, "annotations.yaml"),
        ({"fields": {}, "files": {"notes/area-guide.txt": "a"}}, "notes/area-guide.txt"),
        ({"fields": {}, "files": {"x.md": b"a"}}, "x.md"),
        # The result's own shape.
        (["fields", "files"], "list"),
        (None, "NoneType"),
        ({"fields": {}}, "files"),
        ({"fields": {}, "files": {}, "notes": {}}, "'notes'"),
        ({"fields": [], "files": {}}, "fields of type list"),
        ({"fields": {}, "files": "brief.md"}, "files of type str"),
        ({"fields": {1: "a"}, "files": {}}, "int"),
        ({"fields": {}, "files": {1: "a"}}, "int"),
        # Field names.
        ({"fields": {"a-b": "a"}, "files": {}}, "'a-b'"),
        ({"fields": {"": "a"}, "files": {}}, "''"),
        ({"fields": {"café": "a"}, "files": {}}, "'café'"),
        ({"fields": {"a\n": "a"}, "files": {}}, "'a\\n'"),
        # File paths.
        ({"fields": {}, "files": {"": "a"}}, "''"),
        ({"fields": {}, "files": {"a//b": "a"}}, "'a//b'"),
        ({"fields": {}, "files": {"a/": "a"}}, "'a/'"),
        ({"fields": {}, "files": {"./a": "a"}}, "'./a'"),
        ({"fields": {}, "files": {"a/./b": "a"}}, "'a/./b'"),
        ({"fields": {}, "files": {"a\\b": "a"}}, "'a\\\\b'"),
        ({"fields": {}, "files": {"a\x00b": "a"}}, "'a\\x00b'"),
        ({"fields": {}, "files": {"INPUT.YAML": "a"}}, "'INPUT.YAML'"),
        ({"fields": {}, "files": {"Input.yaml": "a"}}, "'Input.yaml'"),
        ({"fields": {}, "files": {"answers.yaml/x": "a"}}, "'answers.yaml/x'"),
    ],
)
def test_input_problems_names_each_bad_part(result, needle):
    problems = input_problems(result, frozenset({"notes/area-guide.txt"}))
    assert problems and any(needle in p for p in problems)


def test_input_problems_accepts_a_good_result():
    assert input_problems({"fields": {"t": "x"}, "files": {"a/b.md": "x"}}, frozenset()) == []


def test_input_problems_accepts_paths_that_only_look_alike():
    """A name that starts like a folder's is not inside it, and a name may start with a dot."""
    result = {
        "fields": {"_t": "", "T9": "x", "title": "Toy run"},
        "files": {
            "notes2/x.md": "",
            "notes.md": "",
            "notes/other.txt": "",
            ".context/rhai-components.txt": "",
            "artifacts/strat-tasks/RHAISTRAT-1.md": "",
            "a..b/c": "",
            "input.yaml.md": "",
            "docs/input.yaml": "",
        },
    }
    assert input_problems(result, _TOY_CASE_CONTEXT) == []


@pytest.mark.parametrize("name", RESERVED_CASE_NAMES)
def test_input_problems_refuses_a_reserved_name_only_as_the_first_segment(name):
    for path in (name, name.upper(), f"{name}/x.md"):
        problems = input_problems({"fields": {}, "files": {path: ""}}, frozenset())
        assert len(problems) == 1 and repr(path) in problems[0], problems
    assert input_problems({"fields": {}, "files": {f"docs/{name}": ""}}, frozenset()) == []


@pytest.mark.parametrize(
    "files, one, other",
    [
        ({"notes/area-guide.txt": "a"}, "notes/area-guide.txt", "notes/area-guide.txt"),
        ({"Notes/Area-Guide.txt": "a"}, "Notes/Area-Guide.txt", "notes/area-guide.txt"),
        ({"notes": "a"}, "notes", "notes/area-guide.txt"),
        ({"NOTES": "a"}, "NOTES", "notes/area-guide.txt"),
        (
            {"notes/area-guide.txt/more.md": "a"},
            "notes/area-guide.txt/more.md",
            "notes/area-guide.txt",
        ),
        ({"a": "x", "a/b.md": "y"}, "a/b.md", "a"),
        ({"a/b.md": "y", "a": "x"}, "a/b.md", "a"),
        ({"Dir/x.md": "x", "dir": "y"}, "Dir/x.md", "dir"),
        ({"A.md": "x", "a.md": "y"}, "a.md", "A.md"),
    ],
)
def test_input_problems_names_both_paths_that_collide(files, one, other):
    """Two paths that one case folder cannot hold are one problem that names both.

    A path cannot be a file and a folder at once, and a disk that ignores case,
    as macOS's does, takes two names that differ only in case as one.
    """
    problems = input_problems({"fields": {}, "files": files}, _TOY_CASE_CONTEXT)
    assert len(problems) == 1, problems
    assert problems[0].startswith(f"render_input returned the file path {one!r}, which ")
    assert repr(other) in problems[0].removeprefix(f"render_input returned the file path {one!r}")


def test_input_problems_says_what_is_wrong_with_each_part():
    """One message per problem, in order: field names, file paths, then paths that collide.

    A folder that holds more than one context file is named by its first file in
    sorted order, so the message is the same in every run.
    """
    result = {
        "fields": {"title": "a", "1x": "b"},
        "files": {
            "brief.md": "c",
            "../x": "d",
            "Annotations.yaml": "e",
            "notes": "f",
            "A.md": "g",
            "a.md": "h",
            "A.md/x": "i",
        },
    }
    assert input_problems(result, frozenset({"notes/b.txt", "notes/a.txt"})) == [
        "render_input returned the field name '1x', which is not an ASCII letter or '_' "
        "followed by ASCII letters, digits or '_'",
        "render_input returned the file path '../x': it has the segment '..'",
        "render_input returned the file path 'Annotations.yaml': its first segment "
        "'Annotations.yaml' is 'annotations.yaml' when case is ignored, as on macOS, "
        "and the harness reads that name in each case folder",
        "render_input returned the file path 'notes', which would have to be a folder "
        "to hold the pack's context file 'notes/a.txt'",
        "render_input returned the file path 'a.md', which differs only in case from "
        "the file path 'A.md', and a disk that ignores case, as on macOS, makes the two "
        "one file",
        "render_input returned the file path 'A.md/x', which would have to be inside "
        "the file path 'A.md', as if that file were a folder",
    ]


def test_input_problems_gives_one_problem_for_a_result_of_the_wrong_shape():
    """The rest of a result of the wrong shape is not checked, as target_problems does."""
    result = {"fields": {"1x": 3}, "files": {"../x": b"a"}}
    assert input_problems(result, frozenset()) == [
        "render_input returned a value of type int for fields['1x'], not a string"
    ]
