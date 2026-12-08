"""verify_artifacts.py refuses inputs it cannot score, and runs on the stdlib alone."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rubrica.suite import verify_artifacts as va
from tests.artifact_graphs import TARGET, fact, graph, item, task

GOOD_GRAPH = graph(item("A"))
GOOD_TASK = task([fact("r1", kind="count", select={})])


def test_good_inputs_have_no_problems():
    assert va.check(GOOD_GRAPH, TARGET, GOOD_TASK) == []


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
    ],
)
def test_a_broken_target_is_refused(change, finding):
    problems = va.check(GOOD_GRAPH, _target(change), GOOD_TASK)
    assert any(finding in p for p in problems), problems


@pytest.mark.parametrize(
    "required, forbidden, vocabulary, finding",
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
        ([], [], {"item": {"kind": ["build"]}}, "does not declare a vocabulary field"),
    ],
)
def test_a_broken_task_is_refused(required, forbidden, vocabulary, finding):
    problems = va.check(GOOD_GRAPH, TARGET, task(required, forbidden, vocabulary))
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
    verdict = json.loads(capsys.readouterr().out)
    assert verdict["score"] == 1.0 and verdict["rationale"].startswith("t-1: score 1.000")


def test_the_cli_writes_the_verdict_to_out(tmp_path):
    out = tmp_path / "verdict.json"
    assert va.main([*_write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["score"] == 1.0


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


def _isolated(script, tmp_path, argv):
    # -I ignores PYTHON* variables and the user site; -S skips site-packages, so
    # only the standard library is importable -- rubrica included is not.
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


def test_the_isolated_run_would_catch_a_third_party_import(tmp_path):
    # The other direction, measured: the same harness fails on a non-stdlib
    # import, so the test above is a guard and not a run that cannot fail.
    script = tmp_path / "verify_artifacts.py"
    script.write_text(
        "import yaml\n" + Path(va.__file__).read_text(encoding="utf-8"), encoding="utf-8"
    )
    proc = _isolated(script, tmp_path, _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK))
    assert proc.returncode != 0 and "ModuleNotFoundError" in proc.stderr
