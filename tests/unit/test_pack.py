"""load_pack loads a target pack or refuses it by name, and the toy pack round-trips."""

from __future__ import annotations

import copy
import inspect
import json
import os
import re
from pathlib import Path

import pytest

from rubrica.errors import UsageError
from rubrica.pack import PACK_FILES, Pack, PackError, load_pack
from rubrica.suite import verify_artifacts as va
from rubrica.validate import validate_artifact
from tests.artifact_graphs import TARGET, TOY_PACK, copy_toy_pack, graph, item, rec

SEED = {
    "schema_version": "0.1",
    "collections": {
        "run": [{"title": "Toy run"}],
        "areas": [{"name": "north"}, {"name": "south"}],
    },
}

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
    assert callable(pack.echo)
    assert pack.single_valued_edges == frozenset({"blocks"})
    expected = copy.deepcopy(TARGET)
    expected["artifact_types"]["item"]["vocabulary_fields"].append("tags")
    expected["artifact_types"]["item"]["list_fields"] = ["tags"]
    expected["single_valued_edges"] = ["blocks"]
    assert pack.target == expected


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


@pytest.mark.parametrize("name", PACK_FILES)
def test_a_missing_pack_file_is_a_pack_error(tmp_path, name):
    root = copy_toy_pack(tmp_path / "pack")
    (root / name).unlink()
    with pytest.raises(PackError, match=re.escape(name)):
        load_pack(root)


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


def test_an_unreadable_pack_dir_is_a_pack_error(tmp_path):
    """Named as unreadable, not as missing every file: a listing that fails is not an empty one."""
    if _running_as_root:
        pytest.skip("root reads a chmod-000 directory, so it is not unreadable")
    root = copy_toy_pack(tmp_path / "pack")
    root.chmod(0)
    try:
        with pytest.raises(PackError, match="cannot be read") as raised:
            load_pack(root)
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
