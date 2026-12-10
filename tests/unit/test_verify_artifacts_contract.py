"""verify_artifacts.py refuses inputs it cannot score, and runs on the stdlib alone."""

from __future__ import annotations

import ast
import copy
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from rubrica.suite import verify_artifacts as va
from tests.artifact_graphs import TARGET, fact, graph, item, rec, task

GOOD_GRAPH = graph(item("A"))
GOOD_TASK = task([fact("r1", kind="count", select={})])


def test_good_inputs_have_no_problems():
    assert va.check(GOOD_GRAPH, TARGET, GOOD_TASK) == []


# Acceptance, the other direction from the refusals below: every kind, every
# selector part, every optional parameter and quantifier form the translator
# emits, a grounded literal wherever a literal goes, and a graph that carries
# edges, priced parser problems, and an unfinished twin.
SEEDED = {"value": "edge", "seed": "/areas/1"}
EVERY_PART = {
    "type": "item",
    "where": {"kind": "build", "area": ["core", SEEDED]},
    "not_where": {"name": ["Z"]},
    "has": {"tags": [{"value": "x", "seed": "/tags/0"}]},
    "lacks": {"tags": ["z"]},
    "reached_by": {"from": {"where": {"name": "A"}}, "via": ["needs"], "path": "transitive"},
}
FROM_A = {"where": {"name": "A"}}
RICH_TASK = task(
    [
        fact("count-from-0", kind="count", select=EVERY_PART, min=0),
        fact(
            "every-some",
            kind="every",
            select={"type": "item"},
            field="area",
            any_of=["core", SEEDED],
            quantifier="some",
        ),
        fact(
            "reach-all",
            kind="reach",
            **{"from": FROM_A},
            to={"where": {"kind": "build"}},
            via=["needs"],
            path="transitive",
            from_quantifier="every",
            to_quantifier="all",
        ),
        fact(
            "reach-some",
            kind="reach",
            **{"from": FROM_A},
            to={"where": {"kind": "study"}},
            via=["needs"],
            path="transitive",
            from_quantifier="every",
            to_quantifier="some",
        ),
        fact(
            "reach-two",
            kind="reach",
            **{"from": FROM_A},
            to={},
            via=["needs", "uses"],
            path="direct",
            from_quantifier="some",
            to_quantifier={"at_least": 2},
        ),
        fact("differ", kind="differ", a={"has": {"tags": ["x"]}}, b={"lacks": {"tags": ["x"]}}),
        fact("distinct", kind="distinct_values", select={}, field="area", min=2),
        fact(
            "all-of",
            kind="all_of",
            of=[
                {"kind": "count", "select": {"type": "summary"}, "min": 1, "max": 1},
                {
                    "kind": "every",
                    "select": {"type": "summary"},
                    "field": "triage",
                    "any_of": ["none"],
                    "quantifier": "every",
                },
            ],
        ),
    ],
    [fact("no-loose-study", weight=0.5, kind="count", select={"not_where": {"area": "core"}})],
    vocabulary={"item": {"area": ["core", "edge"]}},
)
RICH_GRAPH = graph(
    item("A", area="core", tags=["x", "y"]),
    item("B", area="edge", tags=["x"]),
    item("C", kind="study", area="core", tags=["y"]),
    rec("S", "summary", triage="none"),
    edges=[("A", "B", "needs"), ("B", "C", "needs"), ("A", "B", "uses"), ("A", "C", "uses")],
    problems=[
        ("dangling", "B", "needs D, which the run never wrote"),
        ("count", "S", "two summaries expected, one written"),
    ],
)
UNFINISHED_GRAPH = graph(item("A"), complete=False, incomplete=["the parser stopped at out/B.md"])


@pytest.mark.parametrize("g", [RICH_GRAPH, UNFINISHED_GRAPH], ids=["complete", "unfinished"])
def test_a_rich_valid_input_has_no_problems(g):
    assert va.check(g, TARGET, RICH_TASK) == []
    # The scorer scores what check() accepted here. That is not a promise for every
    # input check() accepts: measured, an all_of nested 600 deep passes check() and
    # exhausts the recursion limit in score_graph, which the CLI's safety net then
    # turns into a refusal.
    assert va.score_graph(g, TARGET, RICH_TASK)["task_id"] == "t-1"


def _target(change):
    target = copy.deepcopy(TARGET)
    change(target)
    return target


@pytest.mark.parametrize(
    "change, finding",
    [
        (lambda t: t.update(contract="rubrica-target/v0"), "target contract"),
        (lambda t: t.update(main_type="nope"), "main_type"),
        (lambda t: t["penalties"].pop("vocabulary"), "'vocabulary' rule"),
        (lambda t: t.update(acyclic_edges="needs"), "acyclic_edges"),
        (lambda t: t["artifact_types"]["item"].update(enums={"kind": []}), "enums"),
        (lambda t: t["caps"].update(enum=-1), "caps"),
        (
            lambda t: t["penalties"].update(dangling="0.1"),
            "target penalties does not map each rule to a non-negative number",
        ),
        (
            lambda t: t["artifact_types"]["item"].update(list_fields="kind"),
            "target artifact type 'item': list_fields is not a list of strings",
        ),
        (
            # A misspelt list field would leave the real one compared whole, and charged.
            lambda t: t["artifact_types"]["item"].update(list_fields=["aera"]),
            "target artifact type 'item': list_fields names 'aera', which is not one of its "
            "required, enum or vocabulary fields",
        ),
    ],
)
def test_a_broken_target_is_refused(change, finding):
    problems = va.check(GOOD_GRAPH, _target(change), GOOD_TASK)
    assert any(finding in p for p in problems), problems


def test_a_list_field_may_be_any_field_the_type_names():
    # Only required, only an enum, only a vocabulary field: each is one the type names.
    # The toy's `kind` is both required and an enum, so `labels` is the enum-only one.
    def declare(t):
        t["artifact_types"]["item"]["enums"]["labels"] = ["p", "q"]
        t["artifact_types"]["item"]["list_fields"] = ["name", "labels", "area"]

    assert va.check(GOOD_GRAPH, _target(declare), GOOD_TASK) == []


@pytest.mark.parametrize(
    "required, forbidden, other, finding",
    [
        ([fact("r1", kind="regex")], [], None, "unknown assertion kind 'regex'"),
        ([{"id": "r1", "kind": "count", "select": {}}], [], None, "weight"),
        (
            [fact("r1", kind="count", select={})],
            [fact("r1", kind="count", select={})],
            None,
            "duplicate assertion id",
        ),
        ([fact("r1", kind="count", select={"wher": {}})], [], None, "unknown selector part 'wher'"),
        ([fact("r1", kind="count", select={"type": "nope"})], [], None, "is not an artifact type"),
        ([fact("r1", kind="count", select={}, min=2, max=1)], [], None, "min and max"),
        ([fact("r1", kind="every", select={}, field="area", any_of=[])], [], None, "any_of"),
        (
            [
                fact(
                    "r1",
                    kind="reach",
                    **{"from": {}},
                    to={},
                    via=["needs"],
                    path="sideways",
                    from_quantifier="some",
                    to_quantifier="some",
                )
            ],
            [],
            None,
            "path must be",
        ),
        (
            [
                fact(
                    "r1",
                    kind="reach",
                    **{"from": {}},
                    to={},
                    via=["needs"],
                    path="direct",
                    from_quantifier="some",
                    to_quantifier={"at_least": 0},
                )
            ],
            [],
            None,
            "to_quantifier",
        ),
        (
            [fact("r1", kind="distinct_values", select={}, field="area", min=0)],
            [],
            None,
            "min must be",
        ),
        ([fact("r1", kind="all_of", of=[])], [], None, "`of` must be"),
        (
            [fact("r1", kind="all_of", of=[{"kind": "nope"}])],
            [],
            None,
            "of[0]: unknown assertion kind",
        ),
        (
            [],
            [],
            {"vocabulary": {"item": {"kind": ["build"]}}},
            "does not declare a vocabulary field",
        ),
        (
            # Measured before the task's keys were closed: read as no vocabulary, so
            # a record outside it went unpriced and validity rose from 0.9 to 1.0.
            [fact("r1", kind="count", select={})],
            [],
            {"vocabluary": {"item": {"area": ["core"]}}},
            "task: unknown key 'vocabluary'; it takes contract, task_id, vocabulary",
        ),
        (
            [fact("r1", kind="count", select={"has": {"tags": "x"}})],
            [],
            None,
            "select: has must map fields to lists of values",
        ),
        (
            [],
            [],
            {"vocabulary": {"item": {"area": "core"}}},
            "task vocabulary for item.area is not a list",
        ),
        (
            [fact("r1", weight=True, kind="count", select={})],
            [],
            None,
            "required[0]: weight must be a non-negative number",
        ),
        (
            [fact("r1", weight=float("nan"), kind="count", select={})],
            [],
            None,
            "required[0]: weight must be a non-negative number",
        ),
        (
            [fact("r1", weight=-1, kind="count", select={})],
            [],
            None,
            "required[0]: weight must be a non-negative number",
        ),
        (
            # Too large for a float, which math.isfinite needs: it raised OverflowError.
            [fact("r1", weight=int("9" * 400), kind="count", select={})],
            [],
            None,
            "required[0]: weight must be a non-negative number",
        ),
        (
            # Measured before the keys were closed: scored as `every`, 0.0 not 1.0.
            [fact("r1", kind="every", select={}, field="area", any_of=["core"], quantifer="some")],
            [],
            None,
            "required[0]: unknown key 'quantifer' for kind 'every'",
        ),
        (
            # Measured before the keys were closed: read as "min 0, no max", always held.
            [fact("r1", kind="count", select={})],
            [fact("f1", kind="count", select={}, min=0, mx=0)],
            None,
            "forbidden[0]: unknown key 'mx' for kind 'count'",
        ),
        (
            [fact("r1", kind="all_of", of=[{"kind": "count", "select": {}, "mn": 0}])],
            [],
            None,
            "required[0].of[0]: unknown key 'mn' for kind 'count'",
        ),
        (
            [
                fact(
                    "r1",
                    kind="count",
                    select={
                        "reached_by": {"from": {}, "via": ["needs"], "path": "direct", "paht": 1}
                    },
                )
            ],
            [],
            None,
            "required[0].select.reached_by: unknown key 'paht'",
        ),
        (
            # Each weight is finite, the total is not: measured scoring 0.0 with both held.
            [
                fact("r1", weight=1e308, kind="count", select={}),
                fact("r2", weight=1e308, kind="count", select={}),
            ],
            [],
            None,
            "task required weights do not sum to a finite number",
        ),
        (
            [fact("r1", kind="count", select={})],
            [
                fact("f1", weight=1e308, kind="count", select={}),
                fact("f2", weight=1e308, kind="count", select={}),
            ],
            None,
            "task forbidden weights do not sum to a finite number",
        ),
        (
            [fact("r1", kind="count", select={}, rationale=float("nan"))],
            [],
            None,
            "required[0]: rationale must be a string",
        ),
        (
            # A falsy one, 0 or [], passed too, and rationale() prints only a truthy one.
            [fact("r1", kind="count", select={})],
            [fact("f1", kind="count", select={}, rationale=0)],
            None,
            "forbidden[0]: rationale must be a string",
        ),
        (
            [fact("r1", kind="count", select={}, rationale=[])],
            [],
            None,
            "required[0]: rationale must be a string",
        ),
        (
            # Measured before the refusal: passed check(), and a forbidden count over it
            # never held, whatever the agent wrote.
            [fact("r1", kind="count", select={})],
            [fact("f1", kind="count", select={"where": {"area": []}})],
            None,
            "forbidden[0].select: where 'area' must list at least one value",
        ),
        (
            [fact("r1", kind="count", select={"not_where": {"area": []}})],
            [],
            None,
            "required[0].select: not_where 'area' must list at least one value",
        ),
        (
            [fact("r1", kind="count", select={"has": {"tags": []}})],
            [],
            None,
            "required[0].select: has 'tags' must list at least one value",
        ),
        (
            [fact("r1", kind="count", select={"lacks": {"tags": []}})],
            [],
            None,
            "required[0].select: lacks 'tags' must list at least one value",
        ),
        (
            [
                fact(
                    "r1",
                    kind="count",
                    select={
                        "reached_by": {
                            "from": {"where": {"area": []}},
                            "via": ["needs"],
                            "path": "direct",
                        }
                    },
                )
            ],
            [],
            None,
            "required[0].select.reached_by.from: where 'area' must list at least one value",
        ),
    ],
)
def test_a_broken_task_is_refused(required, forbidden, other, finding):
    # `other` holds the task's remaining top-level keys, the vocabulary among them.
    problems = va.check(GOOD_GRAPH, TARGET, task(required, forbidden, **(other or {})))
    assert any(finding in p for p in problems), problems


@pytest.mark.parametrize(
    "change, finding",
    [
        (lambda g: g.update(contract="rubrica-graph/v0"), "graph contract"),
        (lambda g: g["records"].append(item("A")), "duplicate record id"),
        (
            lambda g: g["edges"].append({"from": "A", "to": "Z", "kind": "needs"}),
            "Z is not a record id",
        ),
        (
            lambda g: g["problems"].append({"rule": "spelling", "record": "A", "detail": "x"}),
            "no penalty for the 'spelling' rule",
        ),
        (lambda g: g.update(complete="yes"), "complete is not a boolean"),
        (
            lambda g: g["records"].append({"type": "nope", "id": "B", "fields": {}}),
            "is not an artifact type",
        ),
        (lambda g: g.update(records={}), "record graph records is not a list"),
        (lambda g: g.update(edges={}), "record graph edges is not a list"),
        (lambda g: g.update(problems="none"), "record graph problems is not a list"),
    ],
)
def test_a_broken_graph_is_refused(change, finding):
    g = copy.deepcopy(GOOD_GRAPH)
    change(g)
    problems = va.check(g, TARGET, GOOD_TASK)
    assert any(finding in p for p in problems), problems


def _write(tmp_path, graph_doc, target_doc, task_doc):
    argv = []
    for name, doc in (("graph", graph_doc), ("target", target_doc), ("task", task_doc)):
        path = tmp_path / f"{name}.json"
        path.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
        argv += [f"--{name}", str(path)]
    return argv


def test_the_cli_prints_the_verdict_and_exits_zero(tmp_path, capsys):
    assert va.main(_write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)) == 0
    captured = capsys.readouterr()
    verdict = json.loads(captured.out)
    assert verdict["score"] == 1.0 and verdict["rationale"].startswith("t-1: score 1.000")
    assert captured.err == ""


def test_the_cli_writes_the_verdict_to_out(tmp_path, capsys):
    out = tmp_path / "verdict.json"
    assert va.main([*_write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["score"] == 1.0
    assert capsys.readouterr().out == ""
    # The write goes through a temporary file beside --out; none is left over.
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "graph.json",
        "target.json",
        "task.json",
        "verdict.json",
    ]


# Nested deeper than json.loads can decode, so it raises RecursionError.
DEEP_ARRAY = "[" * 200_000 + "]" * 200_000


@pytest.mark.parametrize(
    "graph_doc, task_doc", [(GOOD_GRAPH, task([fact("r1", kind="regex")])), (DEEP_ARRAY, GOOD_TASK)]
)
def test_a_refusal_with_out_leaves_no_verdict_not_even_a_stale_one(
    tmp_path, capsys, graph_doc, task_doc
):
    # Measured before the fix: the first run's 1.0 survived the second run's exit 2.
    out = tmp_path / "verdict.json"
    assert va.main([*_write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["score"] == 1.0
    assert va.main([*_write(tmp_path, graph_doc, TARGET, task_doc), "--out", str(out)]) == 2
    assert not out.exists()
    assert capsys.readouterr().out == ""


@pytest.mark.skipif(os.geteuid() == 0, reason="root removes a file from a read-only directory")
def test_an_out_that_cannot_be_cleared_is_refused_by_name(tmp_path, capsys):
    # A stale verdict in a directory this user cannot write, so unlink() fails. A
    # directory at --out used to reach this path too; it is now refused before it.
    argv = _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)
    locked = tmp_path / "locked"
    locked.mkdir()
    out = locked / "verdict.json"
    out.write_text("{}", encoding="utf-8")
    locked.chmod(0o555)
    try:
        assert va.main([*argv, "--out", str(out)]) == 2
    finally:
        locked.chmod(0o755)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"a leftover verdict {out} could not be removed" in captured.err


@pytest.mark.parametrize("kind", ["fifo", "directory"])
def test_an_out_that_is_not_a_regular_file_is_refused_and_kept(tmp_path, capsys, kind):
    # Measured before the refusal: the stale-verdict removal took a FIFO at --out
    # and the write left a regular file in its place, and a directory was refused
    # only after the removal had been tried on it. Reasoned, not measured on a root
    # run: as root, `--out /dev/stdout` would have deleted the symlink. What was
    # measured is that os.path.isfile("/dev/stdout") is True when stdout goes to a
    # file, so a check that follows links would have let it through.
    argv = _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)
    out = tmp_path / "verdict.json"
    if kind == "fifo":
        os.mkfifo(out)
    else:
        out.mkdir()
    assert va.main([*argv, "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"--out {out} exists and is not a regular file" in captured.err
    mode = out.lstat().st_mode
    assert stat.S_ISFIFO(mode) if kind == "fifo" else stat.S_ISDIR(mode)
    # Nothing was written beside it either: no verdict, no temporary file.
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "graph.json",
        "target.json",
        "task.json",
        "verdict.json",
    ]


def test_an_out_that_is_a_symlink_is_refused_even_to_a_regular_file(tmp_path, capsys):
    # A check that follows the link passed this, and run as root `--out
    # /dev/stdout` would then delete the /dev/stdout symlink: with stdout
    # redirected to a file, the link resolves to a regular file.
    argv = _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("kept", encoding="utf-8")
    out = tmp_path / "verdict.json"
    out.symlink_to(elsewhere)
    assert va.main([*argv, "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"--out {out} exists and is not a regular file" in captured.err
    # The link and its target are both as they were, and nothing was written.
    assert out.is_symlink() and os.readlink(out) == str(elsewhere)
    assert elsewhere.read_text(encoding="utf-8") == "kept"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "elsewhere.json",
        "graph.json",
        "target.json",
        "task.json",
        "verdict.json",
    ]


@pytest.mark.parametrize("spelling", ["same", "through-a-subdirectory"])
def test_an_out_that_names_an_input_is_refused_and_the_input_kept(tmp_path, capsys, spelling):
    # The stale-verdict removal runs first, so without this refusal the task is deleted.
    argv = _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)
    task_path = tmp_path / "task.json"
    before = task_path.read_bytes()
    out = str(task_path)
    if spelling == "through-a-subdirectory":
        (tmp_path / "sub").mkdir()
        out = str(tmp_path / "sub" / ".." / "task.json")
    assert va.main([*argv, "--out", out]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"--out {out} is the same file as --task {task_path}" in captured.err
    assert task_path.read_bytes() == before


def _deep_reached_by(depth):
    """GOOD_TASK with its selector nested `depth` reached_by deep, as JSON text.

    Built as text because json.dumps recurses too, and would fail first.
    """
    by = (
        '{"reached_by": {"from": ' * depth + "{}" + ', "via": ["needs"], "path": "direct"}}' * depth
    )
    text = json.dumps(GOOD_TASK)
    assert '"select": {}' in text
    return text.replace('"select": {}', f'"select": {by}', 1)


def _huge_weight():
    huge = copy.deepcopy(GOOD_TASK)
    huge["required"][0]["weight"] = int("9" * 400)
    return huge


@pytest.mark.parametrize(
    "graph_doc, task_doc, finding",
    [
        # json.loads raises RecursionError, which read_json does not catch.
        (DEEP_ARRAY, GOOD_TASK, "internal error: RecursionError"),
        # json.loads decodes it, then check() recurses once per reached_by.
        (GOOD_GRAPH, _deep_reached_by(1_200), "internal error: RecursionError"),
        # math.isfinite raised OverflowError; the weight check now refuses it itself.
        (GOOD_GRAPH, _huge_weight(), "required[0]: weight must be a non-negative number"),
    ],
    ids=["deep-json", "deep-reached-by", "huge-weight"],
)
def test_an_input_that_crashed_the_cli_exits_two_with_no_verdict(
    tmp_path, capsys, graph_doc, task_doc, finding
):
    out = tmp_path / "verdict.json"
    argv = [*_write(tmp_path, graph_doc, TARGET, task_doc), "--out", str(out)]
    assert va.main(argv) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and finding in captured.err and not out.exists()


def test_a_nan_rationale_is_refused_and_never_reaches_the_verdict(tmp_path, capsys):
    # json.loads accepts NaN, and score_graph copies the rationale into the verdict as
    # it is. Measured before the check: exit 0, and the verdict on stdout carried
    # `"rationale": NaN`, which a strict JSON reader rejects.
    # The file now stops at read_json, which refuses the bare NaN itself; check()
    # still refuses the same rationale from a caller that passes the dict directly.
    bad = task([fact("r1", kind="count", select={}, rationale=float("nan"))])
    code = va.main(_write(tmp_path, GOOD_GRAPH, TARGET, bad))
    captured = capsys.readouterr()
    assert "NaN" not in captured.out
    assert code == 2 and "non-finite number" in captured.err
    assert "required[0]: rationale must be a string" in va.check(GOOD_GRAPH, TARGET, bad)


@pytest.mark.parametrize(
    "graph_doc, task_doc, what",
    [
        (
            GOOD_GRAPH,
            '{"contract": "rubrica-artifact/v1", "task_id": "t-1", "required": [], "forbidden": '
            '[{"id": "f1", "weight": 1, "kind": "count", "select": {"where": {"area": NaN}}}]}',
            "task",
        ),
        (
            '{"contract": "rubrica-graph/v1", "complete": true, "edges": [], "problems": [], '
            '"records": [{"type": "item", "id": "A", "file": "a.md", '
            '"fields": {"name": "A", "kind": "build", "score": NaN}}]}',
            GOOD_TASK,
            "graph",
        ),
    ],
    ids=["nan-where", "nan-field"],
)
def test_a_bare_nan_in_an_input_file_is_refused_by_name(
    tmp_path, capsys, graph_doc, task_doc, what
):
    # Written as raw text: json.dumps would need allow_nan to write it, as a
    # target's Python parser does by default. Before the fix json.loads read NaN
    # as a float that equals nothing, so this forbidden fact could never hold.
    out = tmp_path / "verdict.json"
    assert va.main([*_write(tmp_path, graph_doc, TARGET, task_doc), "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and not out.exists()
    assert f"{what} at {tmp_path / (what + '.json')} is not parseable JSON" in captured.err
    assert "NaN is a non-finite number" in captured.err


def test_check_refuses_a_non_finite_field_or_selector_value():
    # A library caller passes dicts, so read_json's refusal never runs for it.
    # Measured before: two NaN fields passed distinct_values min 2.
    two_nans = graph(item("A", score=float("nan")), item("B", score=float("nan")))
    distinct = task([fact("r1", kind="distinct_values", select={}, field="score", min=2)])
    problems = va.check(two_nans, TARGET, distinct)
    assert any("records[0] (A): fields.score is nan, a non-finite" in p for p in problems)
    inf_where = task([], [fact("f1", kind="count", select={"where": {"area": float("inf")}})])
    problems = va.check(GOOD_GRAPH, TARGET, inf_where)
    assert any("forbidden[0].select.where.area is inf, a non-finite" in p for p in problems)
    inf_any_of = task([fact("r1", kind="every", select={}, field="kind", any_of=[float("-inf")])])
    assert any(
        "required[0].any_of[0] is -inf" in p for p in va.check(GOOD_GRAPH, TARGET, inf_any_of)
    )
    nan_vocab = task([], vocabulary={"item": {"area": [float("nan")]}})
    assert any(
        "task vocabulary for item.area[0] is nan" in p
        for p in va.check(GOOD_GRAPH, TARGET, nan_vocab)
    )
    nan_enum = copy.deepcopy(TARGET)
    nan_enum["artifact_types"]["item"]["enums"]["kind"].append(float("nan"))
    assert any("enums.kind[2] is nan" in p for p in va.check(GOOD_GRAPH, nan_enum, GOOD_TASK))


def test_a_rationale_may_be_absent_or_empty():
    bare = {"id": "r1", "weight": 1.0, "kind": "count", "select": {}}
    assert va.check(GOOD_GRAPH, TARGET, task([bare, {**bare, "id": "r2", "rationale": ""}])) == []


def test_an_unwritable_out_exits_two(tmp_path, capsys):
    out = tmp_path / "missing-dir" / "verdict.json"
    assert va.main([*_write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK), "--out", str(out)]) == 2
    assert "could not write" in capsys.readouterr().err


def test_a_truncated_input_exits_two_with_no_verdict(tmp_path, capsys):
    argv = _write(tmp_path, '{"contract": "rubrica-graph/v1", "rec', TARGET, GOOD_TASK)
    assert va.main(argv) == 2
    captured = capsys.readouterr()
    assert (
        captured.out == "" and "graph at" in captured.err and "not parseable JSON" in captured.err
    )


def test_an_input_that_is_not_an_object_exits_two(tmp_path, capsys):
    assert va.main(_write(tmp_path, "[]", TARGET, GOOD_TASK)) == 2
    assert "not an object" in capsys.readouterr().err


def _command(argv):
    """The verifier run as a command in a child process. A FIFO input that blocks the
    read then fails the test at the timeout, where a call to main() would hang it."""
    return subprocess.run(
        [sys.executable, str(Path(va.__file__)), *argv],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


@pytest.mark.parametrize("what", va.INPUTS)
@pytest.mark.parametrize("kind", ["fifo", "directory"])
def test_an_input_that_is_not_a_regular_file_is_refused_unread(tmp_path, kind, what):
    # Measured before the refusal: with a FIFO nobody writes to as an input, the
    # command was still blocked in its read when this test's 20 s timeout killed it.
    argv = _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)
    path = tmp_path / f"{what}.json"
    path.unlink()
    if kind == "fifo":
        os.mkfifo(path)
    else:
        path.mkdir()
    out = tmp_path / "verdict.json"
    out.write_text('{"score": 1.0}', encoding="utf-8")  # an earlier run's verdict
    proc = _command([*argv, "--out", str(out)])
    assert proc.returncode == 2 and proc.stdout == ""
    assert f"--{what} {path} is not a regular file" in proc.stderr
    # Refused after the stale verdict was removed, as any refusal of an input is.
    assert not out.exists()


def test_an_input_that_links_to_a_regular_file_is_read(tmp_path, capsys):
    # The input check follows links, unlike --out's: an input is only read.
    argv = _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)
    link = tmp_path / "linked-task.json"
    link.symlink_to(tmp_path / "task.json")
    argv[argv.index("--task") + 1] = str(link)
    assert va.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["score"] == 1.0


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_an_unreadable_input_exits_two(tmp_path, capsys):
    argv = _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)
    path = tmp_path / "task.json"
    path.chmod(0o000)
    try:
        assert va.main(argv) == 2
    finally:
        path.chmod(0o644)
    assert "could not be read" in capsys.readouterr().err


def test_the_verifier_imports_nothing_but_the_standard_library():
    # Static, so it also sees an import inside a function no test run reaches.
    tree = ast.parse(Path(va.__file__).read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            # A relative import (level > 0) reaches into a package, never the stdlib.
            top = (node.module or "").split(".")[0]
            modules.add(top if node.level == 0 else "." * node.level + top)
    assert "json" in modules, modules  # the walk found the imports at all
    assert modules <= sys.stdlib_module_names, modules - sys.stdlib_module_names


def _isolated(script, tmp_path, argv):
    # -I ignores PYTHON* variables and the user site, and implies -P, so the
    # script's directory is not on sys.path; -S skips site-packages. Only the
    # standard library is importable -- rubrica included is not.
    return subprocess.run(
        [sys.executable, "-I", "-S", str(script), *argv],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )


def test_the_verifier_runs_with_the_standard_library_alone(tmp_path):
    script = tmp_path / "verify_artifacts.py"
    shutil.copyfile(Path(va.__file__), script)
    proc = _isolated(script, tmp_path, _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["score"] == 1.0


def test_the_isolated_run_would_catch_an_import_of_rubrica(tmp_path):
    # The other direction, measured: the same harness fails on the import this
    # file must never make, so the test above is a guard and not a run that
    # cannot fail.
    script = tmp_path / "verify_artifacts.py"
    script.write_text(
        "import rubrica\n" + Path(va.__file__).read_text(encoding="utf-8"), encoding="utf-8"
    )
    proc = _isolated(script, tmp_path, _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK))
    assert proc.returncode != 0 and "ModuleNotFoundError: No module named 'rubrica'" in proc.stderr
