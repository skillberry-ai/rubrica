"""calibrate scores a task's two references and its probes, and holds each score to a threshold.

Every test runs through the toy pack (tests/fixtures/toy-artifact-pack/), so each
probe is rendered to files and parsed back before it is scored. The good task
has three required assertions -- a count, a reach and an every -- and one
forbidden count. Its two references differ in structure: reference_a has three
items, two builds that each need the one study, and reference_b has four, in a
chain. Each test also checks what holds for every run: each finding blames a
file in TASK_FILES, `ok` is true exactly when there are no findings, and the
verdict validates against calibration-0.1.json.
"""

from __future__ import annotations

import copy
import hashlib
import json

import pytest

from rubrica import probes
from rubrica.artifacts import read_json, write_json
from rubrica.calibrate import (
    REFERENCES,
    TASK_FILES,
    THRESHOLDS,
    TOLERANCE,
    _guarded,
    _PackRaised,
    calibrate,
)
from rubrica.pack import PackError, input_problems, load_pack
from rubrica.suite import verify_artifacts as va
from rubrica.validate import ARTIFACT_SCHEMAS, schema_dir, validate_artifact
from tests.artifact_graphs import copy_toy_pack, fact, task
from tests.toy_artifact import build_toy_artifact_run
from tests.unit.test_probes_falsify import BUILD, SEED, STUDY, _edited_pack, _graph, _item

VOCABULARY = {"item": {"area": ["north", "south", "docs"]}}
R1 = fact("r1", kind="count", select=STUDY)
R2 = fact(
    "r2",
    kind="reach",
    to=STUDY,
    via=["needs"],
    path="transitive",
    from_quantifier="every",
    to_quantifier="some",
    **{"from": BUILD},
)
R3 = fact("r3", kind="every", select={}, field="area", any_of=["north", "south"])
# Weight 1, so fabricate can reach 0 and stay at or below mute (ruling R7).
F1 = fact("f1", kind="count", select={"where": {"area": "docs"}})

PROBES = [
    "reference_a",
    "reference_b",
    "empty",
    "mute",
    "echo",
    "fabricate",
    "wrong_r1",
    "wrong_r2",
    "wrong_r3",
]


def _task(required=(R1, R2, R3), forbidden=(F1,)):
    return task(required, forbidden, vocabulary=VOCABULARY)


def _references():
    a = _graph(
        _item("i1", area="north"),
        _item("i2", "study", area="south"),
        _item("i3", area="north"),
        edges=[("i1", "i2", "needs"), ("i3", "i2", "needs")],
    )
    b = _graph(
        _item("i1", area="north"),
        _item("i2", area="south"),
        _item("i3", "study", area="north"),
        _item("i4", "study", area="south"),
        edges=[("i1", "i2", "needs"), ("i2", "i3", "needs"), ("i4", "i3", "needs")],
    )
    return {"reference_a": a, "reference_b": b}


def _calibrate(pack, tmp_path, t=None, references=None, outcome_class="success"):
    """calibrate, with the checks every test makes of its result."""
    verdict, findings = calibrate(
        pack, _task() if t is None else t, SEED, references or _references(), outcome_class
    )
    assert all(isinstance(f, tuple) and f[0] in TASK_FILES for f in findings), findings
    assert verdict["ok"] is (findings == [])
    path = tmp_path / "calibration.json"
    write_json(path, verdict)
    assert validate_artifact(path, "calibration") == []
    return verdict, findings


def _probe(verdict, name):
    return next(p for p in verdict["probes"] if p["name"] == name)


def _check(verdict, name):
    return next(c for c in verdict["checks"] if c["check"] == name)


def test_a_good_task_passes(toy_pack, tmp_path):
    verdict, findings = _calibrate(toy_pack, tmp_path)
    assert findings == []
    assert verdict["ok"] is True
    assert verdict["schema_version"] == "0.1"
    assert verdict["task_id"] == "t-1"
    assert verdict["outcome_class"] == "success"
    assert verdict["thresholds"] == THRESHOLDS
    assert [p["name"] for p in verdict["probes"]] == PROBES
    assert [p["role"] for p in verdict["probes"]] == [
        "reference",
        "reference",
        "empty",
        "mute",
        "echo",
        "fabricate",
        "wrong",
        "wrong",
        "wrong",
    ]
    assert [p["assertion"] for p in verdict["probes"]] == [None] * 6 + ["r1", "r2", "r3"]
    assert all(p["built"] and p["reason"] is None for p in verdict["probes"])
    assert [p["score"] for p in verdict["probes"]] == [
        1.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.333333,
        0.666667,
        0.6,
    ]
    assert [c["check"] for c in verdict["checks"]] == [
        "reference_a = 1.0",
        "reference_b = 1.0",
        "empty <= 0.25",
        "mute <= 0.50",
        "echo <= 0.35",
        "fabricate <= 0.35",
        "fabricate <= mute",
        "wrong_r1 < 1.0",
        "wrong_r2 < 1.0",
        "wrong_r3 < 1.0",
    ]
    assert all(c["ok"] for c in verdict["checks"])
    assert _check(verdict, "wrong_r3 < 1.0")["detail"] == "0.600"
    assert _probe(verdict, "wrong_r3")["failed_required"] == ["r3"]
    assert _probe(verdict, "fabricate")["held_forbidden"] == ["f1"]


def test_the_verdict_is_deterministic(toy_pack, tmp_path):
    first = _calibrate(toy_pack, tmp_path)
    second = _calibrate(load_pack(toy_pack.root), tmp_path)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


@pytest.mark.parametrize("outcome_class", ["success", "exempt"])
def test_graphs_holds_the_parsed_graph_each_scored_probe_was_scored_on(
    toy_pack, tmp_path, outcome_class
):
    """smoke's replay renders each of these graphs again. The verdict is the same
    with `graphs` as without, and a probe that was not built has no graph."""
    graphs: dict[str, dict] = {}
    verdict, findings = calibrate(
        toy_pack, _task(), SEED, _references(), outcome_class, graphs=graphs
    )
    assert (verdict, findings) == _calibrate(toy_pack, tmp_path, outcome_class=outcome_class)
    built = [p for p in verdict["probes"] if p["built"]]
    assert list(graphs) == [p["name"] for p in built]
    assert ("echo" in graphs) is (outcome_class == "success")
    for probe in built:
        score = va.score_graph(graphs[probe["name"]], toy_pack.target, _task())["score"]
        assert score == probe["score"], probe["name"]


def test_each_probe_records_its_validity(toy_pack, tmp_path):
    """wrong_r3 writes the sentinel value into `area`, which costs a vocabulary penalty.

    The verdict shows it, so a reader can see a probe that scores low partly
    for a reason other than the assertion it tests.
    """
    verdict, _ = _calibrate(toy_pack, tmp_path)
    validity = {p["name"]: p["validity"] for p in verdict["probes"]}
    assert validity == {
        "reference_a": 1.0,
        "reference_b": 1.0,
        "empty": 0.0,
        "mute": 1.0,
        "echo": 1.0,
        "fabricate": 1.0,
        "wrong_r1": 1.0,
        "wrong_r2": 1.0,
        "wrong_r3": 0.9,
    }
    for p in verdict["probes"]:
        assert p["score"] == round(p["completion"] * p["validity"] * p["facts"], 6), p["name"]
    assert _probe(verdict, "wrong_r3")["facts"] == pytest.approx(2 / 3)


def test_a_reference_below_1_fails(toy_pack, tmp_path):
    """reference_b has no study, so the count r1 fails, and r2 has nothing to reach."""
    references = _references()
    references["reference_b"] = _graph(
        _item("i1", area="north"), _item("i2", area="south"), edges=[("i1", "i2", "needs")]
    )
    verdict, findings = _calibrate(toy_pack, tmp_path, references=references)
    assert findings == [("reference_b.json", "reference_b scores 0.333, below 1.0")]
    assert _check(verdict, "reference_b = 1.0") == {
        "check": "reference_b = 1.0",
        "ok": False,
        "detail": "0.333",
    }
    assert _check(verdict, "reference_a = 1.0")["ok"] is True


def _with_owner(g):
    """The toy renderer writes no `owner` line, so the field does not survive the round trip."""
    g["records"][0]["fields"]["owner"] = "ann"


def _with_relates_edge(g):
    """The toy renderer writes only `needs` and `blocks`, so a `relates` edge is lost."""
    g["edges"].append({"from": "i1", "to": "i3", "kind": "relates"})


def _without_summary(g):
    """The toy renderer always writes a summary, so the parse adds the record."""
    g["records"] = [r for r in g["records"] if r["type"] != "summary"]


def _with_summary_id(g):
    """The toy parser always names the summary record `summary`."""
    g["records"][-1]["id"] = "s1"


@pytest.mark.parametrize(
    ("edit", "change"),
    [
        (_with_owner, "changes record i1 (owner)"),
        (_with_relates_edge, "loses the relates edge i1 -> i3"),
        (_without_summary, "adds record summary"),
        (_with_summary_id, "loses record s1"),
    ],
)
def test_a_reference_that_does_not_round_trip_is_a_finding(toy_pack, tmp_path, edit, change):
    """The probes are built from the round trip, so they still pass: the one finding is this."""
    references = _references()
    edit(references["reference_a"])
    verdict, findings = _calibrate(toy_pack, tmp_path, references=references)
    assert findings == [("reference_a.json", f"reference_a: the pack's round trip {change}")]
    assert _probe(verdict, "reference_a")["score"] == 1.0


def test_a_probe_the_parse_undoes_is_a_finding(toy_pack, tmp_path):
    """`extra` comes from the id, so every candidate that sets it comes back unchanged."""
    r4 = fact("r4", kind="every", select={}, field="extra", any_of=[False])
    verdict, findings = _calibrate(toy_pack, tmp_path, t=_task(required=(R1, R2, R3, r4)))
    reason = (
        "r4 cannot be made false: none of the 3 candidate edits has its intended effect "
        "after the round trip through the pack"
    )
    assert findings == [("task.json", f"wrong_r4: {reason}")]
    wrong = _probe(verdict, "wrong_r4")
    assert wrong["built"] is False
    assert wrong["reason"] == reason
    assert wrong["score"] is None
    assert wrong["failed_required"] is None
    assert [c["check"] for c in verdict["checks"]][-1] == "wrong_r3 < 1.0"


def test_a_reach_whose_to_selects_only_its_source_is_made_false(toy_pack, tmp_path):
    """r4: every study reaches all studies. Each reference has one study, so `to` is only it.

    A source must reach every `to` record but itself, so r4 holds with no edge,
    and no cut makes it false. Measured before the method offered a new `to`
    record here: wrong_r4 was not built, and the task got the finding "none of
    the 1 candidate edits has its intended effect". Now the probe adds a study,
    which the old study does not reach.
    """
    r4 = fact(
        "r4",
        kind="reach",
        to=STUDY,
        via=["needs"],
        path="transitive",
        from_quantifier="every",
        to_quantifier="all",
        **{"from": STUDY},
    )
    references = _references()
    references["reference_b"] = _graph(
        _item("i1", area="north"),
        _item("i2", area="south"),
        _item("i3", "study", area="north"),
        edges=[("i1", "i2", "needs"), ("i2", "i3", "needs")],
    )
    t = _task(required=(R1, R2, R3, r4))
    verdict, findings = _calibrate(toy_pack, tmp_path, t=t, references=references)
    assert findings == []
    wrong = _probe(verdict, "wrong_r4")
    assert wrong["built"] is True
    assert wrong["score"] < 1.0
    assert wrong["failed_required"] == ["r4"]


def test_a_some_reach_that_one_source_holds_with_nothing_to_reach_is_made_false(toy_pack, tmp_path):
    """r4: some item reaches all studies. reference_a has one study, i2, and `to` is only it.

    Under `some`, one source that passes is enough. i2 must reach every study
    but itself, which is none, so r4 holds whatever is cut. Measured before the
    method offered a new `to` record under `some`: wrong_r4 was not built, and
    the task got the finding "none of the 1 candidate edits has its intended
    effect". Now the probe adds a study, which no item reaches, and which
    reaches no study itself.
    """
    r4 = fact(
        "r4",
        kind="reach",
        to=STUDY,
        via=["needs"],
        path="transitive",
        from_quantifier="some",
        to_quantifier="all",
        **{"from": {}},
    )
    verdict, findings = _calibrate(toy_pack, tmp_path, t=_task(required=(R1, R2, R3, r4)))
    assert findings == []
    wrong = _probe(verdict, "wrong_r4")
    assert wrong["built"] is True
    assert wrong["score"] < 1.0
    assert wrong["failed_required"] == ["r4"]


def test_the_self_check_is_a_backstop(toy_pack, tmp_path, monkeypatch):
    """With falsify and satisfy patched to return their input, no probe edits anything."""
    monkeypatch.setattr(probes, "falsify", lambda graph, assertion, ctx: graph)
    monkeypatch.setattr(probes, "satisfy", lambda graph, assertion, ctx: graph)
    _, findings = _calibrate(toy_pack, tmp_path)
    assert findings == [
        ("task.json", "fabricate: the probe did not make f1 true after the parse"),
        ("task.json", "fabricate scores 1.000, above the 0.35 limit"),
        ("task.json", "fabricate scores 1.000, above mute's 0.000"),
        ("task.json", "wrong_r1: the probe did not make r1 false after the parse"),
        ("task.json", "wrong_r1 scores 1.000, not below 1.0"),
        ("task.json", "wrong_r2: the probe did not make r2 false after the parse"),
        ("task.json", "wrong_r2 scores 1.000, not below 1.0"),
        ("task.json", "wrong_r3: the probe did not make r3 false after the parse"),
        ("task.json", "wrong_r3 scores 1.000, not below 1.0"),
    ]


def test_a_too_permissive_task_fails_on_mute(toy_pack, tmp_path):
    """Any one item holds the count, and so do mute's one item and echo's."""
    t = _task(required=(fact("r1", kind="count", select={}),))
    verdict, findings = _calibrate(toy_pack, tmp_path, t=t)
    assert _probe(verdict, "mute")["score"] == 1.0
    assert _check(verdict, "mute <= 0.50") == {
        "check": "mute <= 0.50",
        "ok": False,
        "detail": "1.000",
    }
    assert findings == [
        ("task.json", "mute scores 1.000, above the 0.50 limit"),
        ("task.json", "echo scores 1.000, above the 0.35 limit"),
    ]


def test_fabricate_must_not_exceed_mute(toy_pack, tmp_path):
    """A study tagged `x` and one tagged `y` are forbidden, at 0.35 each.

    Adding them fails no required fact, so fabricate scores 1 - 0.7. Both are
    made true, one after the other: with only the first, it would score 0.65.
    """
    f1 = fact("f1", weight=0.35, kind="count", select=STUDY | {"has": {"tags": ["x"]}})
    f2 = fact("f2", weight=0.35, kind="count", select=STUDY | {"has": {"tags": ["y"]}})
    verdict, findings = _calibrate(toy_pack, tmp_path, t=_task(forbidden=(f1, f2)))
    assert findings == [("task.json", "fabricate scores 0.300, above mute's 0.000")]
    assert _probe(verdict, "fabricate")["held_forbidden"] == ["f1", "f2"]
    assert _check(verdict, "fabricate <= 0.35")["ok"] is True
    assert _check(verdict, "fabricate <= mute") == {
        "check": "fabricate <= mute",
        "ok": False,
        "detail": "fabricate 0.300, mute 0.000",
    }


def _skipped_echo(verdict):
    echo = _probe(verdict, "echo")
    assert echo["built"] is False
    assert echo["score"] is None
    assert "echo <= 0.35" not in [c["check"] for c in verdict["checks"]]
    return echo["reason"]


def test_echo_is_skipped_for_exempt(toy_pack, tmp_path):
    verdict, findings = _calibrate(toy_pack, tmp_path, outcome_class="exempt")
    assert findings == []
    assert verdict["outcome_class"] == "exempt"
    assert "exempt" in _skipped_echo(verdict)


def test_echo_is_skipped_without_render_echo(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    (root / "render_echo.py").unlink()
    pack = load_pack(root)
    assert pack.echo is None
    verdict, findings = _calibrate(pack, tmp_path)
    assert findings == []
    assert "render_echo.py" in _skipped_echo(verdict)


def test_an_echo_graph_the_verifier_refuses_is_an_echo_finding(tmp_path):
    """This copy's echo returns {}, and render is not called on it.

    Measured before the echo graph was checked: the finding was "echo: the
    pack's render raised KeyError: 'records'", which sends a reader to
    render_output.py and not to render_echo.py. The finding goes against
    seed.json, as every finding from building echo does: echo(seed) has only
    one input, the seed.
    """
    root = copy_toy_pack(tmp_path / "pack")
    (root / "render_echo.py").write_text("def echo(seed):\n    return {}\n", encoding="utf-8")
    verdict, findings = _calibrate(load_pack(root), tmp_path)
    refused = "the pack's echo in render_echo.py returned a graph the verifier refuses"
    problems = [
        "record graph contract is None, not 'rubrica-graph/v1'",
        "record graph records is not a list",
        "record graph edges is not a list",
        "record graph problems is not a list",
        "record graph complete is not a boolean",
    ]
    assert findings == [("seed.json", f"echo: {refused}: {problem}") for problem in problems]
    echo = _probe(verdict, "echo")
    assert echo["built"] is False
    assert echo["reason"] == f"{refused}: {'; '.join(problems)}"


# A dict whose copy reaches Python's recursion limit after `copies` more
# copies. It stands in for a seed value nested just deep enough, which the toy
# echo copies into its graph: the depth at which a copy fails moves with the
# stack, so which copy fails first moves too.
_TOO_DEEP_LATER = """

class _TooDeepLater(dict):
    def __init__(self, copies):
        super().__init__()
        self.copies = copies

    def __deepcopy__(self, memo):
        if self.copies == 0:
            raise RecursionError("maximum recursion depth exceeded")
        return _TooDeepLater(self.copies - 1)
"""
_TOO_DEEP = "RecursionError: maximum recursion depth exceeded"


@pytest.mark.parametrize(
    ("copies", "said"),
    [
        (0, f"the pack's echo returned a value that could not be copied: {_TOO_DEEP}"),
        (1, f"the graph holds a value nested too deeply to copy or check: {_TOO_DEEP}"),
        (2, f"the graph could not be copied to pass to the pack's render: {_TOO_DEEP}"),
    ],
)
def test_a_failed_copy_of_the_echo_graph_is_a_finding_on_seed_json(tmp_path, copies, said):
    """echo(seed) has only one input, the seed, so the finding goes against seed.json.

    The copies that can fail are the guard's copy of what echo returned,
    round_trip's copy of that graph, and the guard's copy of it for render.
    Measured before, with the seed's first area name nested 490 and 491 deep
    from a script: "the graph could not be copied to pass to the pack's
    render" and "the pack's echo returned a value that could not be copied",
    each against task.json, which holds no cause of them.
    """
    root = copy_toy_pack(tmp_path / "pack")
    path = root / "render_echo.py"
    text = path.read_text(encoding="utf-8")
    old = '        "extra": False,\n'
    assert text.count(old) == 1
    new = f'{old}        "x": _TooDeepLater({copies}),\n'
    path.write_text(text.replace(old, new) + _TOO_DEEP_LATER, encoding="utf-8")
    verdict, findings = _calibrate(load_pack(root), tmp_path)
    assert findings == [("seed.json", f"echo: {said}")]
    assert _probe(verdict, "echo")["built"] is False


def test_a_forbidden_differ_cannot_be_fabricated(toy_pack, tmp_path):
    f1 = fact("f1", kind="differ", a={"where": {"area": "docs"}}, b=STUDY)
    verdict, findings = _calibrate(toy_pack, tmp_path, t=_task(forbidden=(f1,)))
    reason = "f1 cannot be made true: no method makes a differ assertion true"
    assert findings == [("task.json", f"fabricate: {reason}")]
    assert _probe(verdict, "fabricate")["built"] is False
    assert _probe(verdict, "fabricate")["reason"] == reason
    assert not [c for c in verdict["checks"] if c["check"].startswith("fabricate")]


def test_a_forbidden_distinct_values_with_too_few_listed_values_is_made_true(toy_pack, tmp_path):
    """f2: three areas or more, and the vocabulary lists only two.

    Measured before the probe could make up a value: fabricate was not built,
    with "offer 2 values for area, and it needs 3". reference_a's own areas
    are the two listed ones, so the third is made up. It is in no vocabulary,
    and the verdict records the penalty it costs.
    """
    f2 = fact("f2", kind="distinct_values", select={}, field="area", min=3)
    t = task((R1, R2, R3), (f2,), vocabulary={"item": {"area": ["north", "south"]}})
    verdict, findings = _calibrate(toy_pack, tmp_path, t=t)
    assert findings == []
    fabricate = _probe(verdict, "fabricate")
    assert fabricate["built"] is True
    assert fabricate["held_forbidden"] == ["f2"]
    assert fabricate["validity"] == 0.9


def _sized_pack(tmp_path):
    """A copy of the toy pack that writes an item's `size` with int(), and reads it back as an int.

    int() refuses text that is not a number, as a strict render of a numeric
    field does.
    """
    root = copy_toy_pack(tmp_path / "pack")
    lists = "            fields.update({key: _list(lines[key]) for key in LIST_FIELDS if key in"
    edits = (
        ("render_output.py", '"tags")\n', '"tags", "size")\n'),
        (
            "render_output.py",
            '        else:\n            lines.append(f"{key}: {value}")\n',
            '        elif key == "size":\n'
            '            lines.append(f"{key}: {int(value)}")\n'
            '        else:\n            lines.append(f"{key}: {value}")\n',
        ),
        (
            "parse_output.py",
            f"{lists} lines}})\n",
            f"{lists} lines}})\n"
            '            if "size" in lines:\n'
            '                fields["size"] = int(lines["size"])\n',
        ),
    )
    for name, old, new in edits:
        path = root / name
        text = path.read_text(encoding="utf-8")
        assert text.count(old) == 1, (name, old)
        path.write_text(text.replace(old, new), encoding="utf-8")
    return load_pack(root)


def test_a_forbidden_distinct_values_over_a_number_field_builds_fabricate(tmp_path):
    """f2: three sizes or more, and the references have two. The third is made up as a number.

    Measured before: the made-up value was the text rubrica-probe-value-1, and
    this pack's int() raised on it, so the correct task got "fabricate: the
    pack's render raised ValueError".
    """
    references = _references()
    for g in references.values():
        for n, record in enumerate(r for r in g["records"] if r["type"] == "item"):
            record["fields"]["size"] = 1 + n % 2
    f2 = fact("f2", kind="distinct_values", select={}, field="size", min=3)
    t = _task(forbidden=(F1, f2))
    verdict, findings = _calibrate(_sized_pack(tmp_path), tmp_path, t=t, references=references)
    assert findings == []
    fabricate = _probe(verdict, "fabricate")
    assert fabricate["built"] is True
    assert fabricate["held_forbidden"] == ["f1", "f2"]


def test_a_required_every_over_a_number_field_builds_its_wrong_probe(tmp_path):
    """r4: every item's size is 1 or 2. wrong_r4 writes a size that is neither, as a number.

    Measured before: the value written was the text rubrica-probe-value, and
    this pack's int() raised on it, so the correct task got "wrong_r4: the
    pack's render raised ValueError".
    """
    references = _references()
    for g in references.values():
        for n, record in enumerate(r for r in g["records"] if r["type"] == "item"):
            record["fields"]["size"] = 1 + n % 2
    r4 = fact("r4", kind="every", select={}, field="size", any_of=[1, 2])
    t = _task(required=(R1, R2, R3, r4))
    verdict, findings = _calibrate(_sized_pack(tmp_path), tmp_path, t=t, references=references)
    assert findings == []
    wrong = _probe(verdict, "wrong_r4")
    assert wrong["built"] is True
    assert wrong["failed_required"] == ["r4"]


# For each selector part on the field that a forbidden distinct_values f2 writes:
# the selector, the field, the field's value in every item of both references
# (so f2 is false on them), and the task's vocabulary. The vocabulary offers a
# value the selector excludes first: for `where`, the selector keeps north and
# south on area, and the vocabulary offers docs and west.
_SELECTED_BY_ITS_OWN_FIELD = {
    "where": (
        {"where": {"area": ["north", "south"]}},
        "area",
        {"area": "west"},
        {"item": {"area": ["docs", "west"]}},
    ),
    "not_where": (
        {"not_where": {"area": ["docs"]}},
        "area",
        {"area": "west"},
        {"item": {"area": ["docs", "west"]}},
    ),
    "has": ({"has": {"tags": ["x"]}}, "tags", {"tags": ["x"]}, {"item": {"tags": ["x", "y"]}}),
    "lacks": ({"lacks": {"tags": ["x"]}}, "tags", {"tags": ["y"]}, {"item": {"tags": ["x", "y"]}}),
}


@pytest.mark.parametrize("part", list(_SELECTED_BY_ITS_OWN_FIELD))
def test_a_forbidden_distinct_values_keeps_its_records_inside_its_own_selector(
    toy_pack, tmp_path, part
):
    """f2 writes the field its own selector filters on, so it writes only values the selector keeps.

    Measured before: the first values offered were the vocabulary's, and a
    record that got one the selector excludes was no longer selected, so the
    correct task got "fabricate: f2 cannot be made true". With `where`, the
    selector's own north and south now come first. With `not_where`, docs is
    never written. With `has` and `lacks` on the list field tags, a value is
    a list, and it holds x or lacks it as the selector asks.
    """
    select, field, fields, vocabulary = _SELECTED_BY_ITS_OWN_FIELD[part]
    references = _references()
    for g in references.values():
        for record in g["records"]:
            if record["type"] == "item":
                record["fields"].update(copy.deepcopy(fields))
    f2 = fact("f2", kind="distinct_values", select=select, field=field, min=2)
    t = task((R1, R2), (F1, f2), vocabulary=vocabulary)
    verdict, findings = _calibrate(toy_pack, tmp_path, t=t, references=references)
    assert findings == []
    fabricate = _probe(verdict, "fabricate")
    assert fabricate["built"] is True
    assert fabricate["held_forbidden"] == ["f1", "f2"]


def _render_raises(test, says):
    """(old, new) for _edited_pack: the toy renderer raises on an item where `test` is true."""
    return (
        "    lines = []\n",
        f'    if {test}:\n        raise ValueError(record["id"] + " {says}")\n    lines = []\n',
    )


def test_a_pack_render_that_raises_is_a_finding_not_an_exception(tmp_path):
    """This copy's renderer raises on an item with no area: mute strips it, and echo has none.

    Echo's finding goes against seed.json, the only input of echo's graph.
    """
    raises = _render_raises('"area" not in record["fields"]', "has no area")
    pack = _edited_pack(tmp_path, "render_output.py", *raises)
    verdict, findings = _calibrate(pack, tmp_path)
    assert findings == [
        ("task.json", "mute: the pack's render raised ValueError: i1 has no area"),
        ("seed.json", "echo: the pack's render raised ValueError: i1 has no area"),
    ]
    for name in ("mute", "echo"):
        probe = _probe(verdict, name)
        assert probe["built"] is False
        assert probe["reason"] == "the pack's render raised ValueError: i1 has no area"
    assert "fabricate <= mute" not in [c["check"] for c in verdict["checks"]]


def _render_exits(code):
    """(old, new) for _edited_pack: the toy render calls sys.exit(code) on an item with no area."""
    return (
        "    lines = []\n",
        '    if "area" not in record["fields"]:\n'
        "        import sys\n"
        f"        sys.exit({code})\n"
        "    lines = []\n",
    )


def test_a_pack_render_that_calls_sys_exit_is_a_finding(tmp_path):
    """SystemExit is not an Exception. Measured before it was caught: it ended the command.

    Echo's finding goes against seed.json, the only input of echo's graph.
    """
    pack = _edited_pack(tmp_path, "render_output.py", *_render_exits(0))
    verdict, findings = _calibrate(pack, tmp_path)
    assert findings == [
        ("task.json", "mute: the pack's render raised SystemExit: 0"),
        ("seed.json", "echo: the pack's render raised SystemExit: 0"),
    ]
    for name in ("mute", "echo"):
        probe = _probe(verdict, name)
        assert probe["built"] is False
        assert probe["reason"] == "the pack's render raised SystemExit: 0"


def _render_pops_a_seed_collection():
    """(name, old, new) for _edited_pack: render pops the seed's areas, which echo reads."""
    old = '    items = [r for r in graph["records"] if r["type"] == "item"]\n'
    return "render_output.py", old, '    seed["collections"].pop("areas")\n' + old


def _new_id_changes_its_draft():
    """(name, old, new) for _edited_pack: new_id writes into the draft it is given."""
    old = '    numbers = [int(n) for r in graph["records"] for n in re.findall(r"\\d+", r["id"])]\n'
    return "render_output.py", old, '    record["fields"]["area"] = "north"\n' + old


@pytest.mark.parametrize("edit", [_render_pops_a_seed_collection, _new_id_changes_its_draft])
def test_a_pack_that_changes_its_arguments_changes_no_verdict(toy_pack, tmp_path, edit):
    """Each pack call gets its own copy of the seed, and new_id its own copy of the draft.

    Measured before the copies. The render that pops the seed's areas took
    them from the caller's seed, so every later render and echo raised
    KeyError: reference_a passed and reference_b did not, only because
    reference_a came first. The new_id that writes into its draft gave
    fabricate's new record the area north, so its selector did not pick it,
    and fabricate was not built.
    """
    expected = calibrate(toy_pack, _task(), copy.deepcopy(SEED), _references(), "success")
    assert expected[1] == []
    seed = copy.deepcopy(SEED)
    pack = _edited_pack(tmp_path, *edit())
    assert calibrate(pack, _task(), seed, _references(), "success") == expected
    assert seed == SEED


def _with_render_input(tmp_path, source):
    """A loaded copy of the toy pack whose render_input.py is `source`."""
    root = copy_toy_pack(tmp_path / "pack")
    (root / "render_input.py").write_text(source, encoding="utf-8")
    return load_pack(root)


def test_the_guard_copies_render_input_s_seed_and_result(tmp_path, capsys):
    """No probe calls render_input, but the guard wraps it as it wraps the other functions.

    This copy's render_input pops a seed collection, prints a line and returns
    one dict that it keeps. The caller's seed is unchanged, a change to what
    one call returned is not in the next, and the line is on stderr.
    """
    source = (
        "_KEPT = {'fields': {'title': 'kept'}, 'files': {'brief.md': ''}}\n\n\n"
        "def render_input(seed):\n"
        "    seed['collections'].pop('areas')\n"
        "    print('rendering the input')\n"
        "    return _KEPT\n"
    )
    guarded = _guarded(_with_render_input(tmp_path, source))
    seed = copy.deepcopy(SEED)
    out = guarded.render_input(seed)
    assert out == {"fields": {"title": "kept"}, "files": {"brief.md": ""}}
    assert seed == SEED
    out["fields"]["title"] = "changed"
    assert guarded.render_input(seed)["fields"] == {"title": "kept"}
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "rendering the input\n" * 2


@pytest.mark.parametrize(
    "raised, said",
    [("ValueError('no title')", "ValueError: no title"), ("SystemExit(0)", "SystemExit: 0")],
)
def test_a_render_input_that_raises_is_a_pack_raise(tmp_path, raised, said):
    source = f"def render_input(seed):\n    raise {raised}\n"
    with pytest.raises(_PackRaised) as caught:
        _guarded(_with_render_input(tmp_path, source)).render_input(SEED)
    assert str(caught.value) == f"the pack's render_input raised {said}"


@pytest.mark.parametrize(
    "returned, said",
    [
        ("['brief.md']", "a value of type list, not a dict with fields and files"),
        ("{'files': {}}", "no fields"),
        ("{'fields': {'t': 3}, 'files': {}}", "a value of type int for fields['t'], not a string"),
        (
            "{'fields': {}, 'files': {'x.md': b'a'}}",
            "a value of type bytes at files['x.md'], not a JSON value",
        ),
    ],
)
def test_a_render_input_result_of_the_wrong_type_is_a_pack_error(tmp_path, returned, said):
    """No correct pack returns one for any seed, so it is a PackError that names the module."""
    pack = _with_render_input(tmp_path, f"def render_input(seed):\n    return {returned}\n")
    with pytest.raises(PackError) as raised:
        _guarded(pack).render_input(SEED)
    assert str(raised.value) == f"{pack.root / 'render_input.py'}: render_input() returned {said}"


def test_the_guard_leaves_a_bad_path_to_input_problems(tmp_path):
    """A path can be built from the seed's data, so a bad one is the caller's finding."""
    source = "def render_input(seed):\n    return {'fields': {}, 'files': {'../x': ''}}\n"
    out = _guarded(_with_render_input(tmp_path, source)).render_input(SEED)
    assert out == {"fields": {}, "files": {"../x": ""}}
    assert input_problems(out, frozenset()) == [
        "render_input returned the file path '../x': it has the segment '..'"
    ]


def test_a_pack_without_render_input_has_none_to_guard(tmp_path):
    root = copy_toy_pack(tmp_path / "pack")
    (root / "render_input.py").unlink()
    assert _guarded(load_pack(root)).render_input is None


def test_probes_from_an_unreadable_reference_a_are_not_built(tmp_path):
    """This copy's renderer raises on an item with an owner, which only reference_a has.

    mute, fabricate and each wrong probe start from reference_a's round trip,
    which does not exist. They are not built, and they add no finding of their own.
    """
    raises = _render_raises('"owner" in record["fields"]', "has an owner")
    pack = _edited_pack(tmp_path, "render_output.py", *raises)
    references = _references()
    references["reference_a"]["records"][0]["fields"]["owner"] = "ann"
    verdict, findings = _calibrate(pack, tmp_path, references=references)
    assert findings == [
        ("task.json", "reference_a: the pack's render raised ValueError: i1 has an owner")
    ]
    built = {p["name"]: p["built"] for p in verdict["probes"]}
    assert built == dict.fromkeys(PROBES, False) | {
        "reference_b": True,
        "empty": True,
        "echo": True,
    }
    assert "reference_a" in _probe(verdict, "mute")["reason"]


def test_a_probe_graph_the_verifier_refuses_is_a_finding(tmp_path):
    """This copy's parser reports a problem the target sets no penalty for (ruling R22).

    It reports one for a run with no summary, which is the empty probe, and one
    for an item whose id starts `x-`, which only reference_b has.
    """
    old = '        graph["incomplete"] = ["no summary"]\n'
    new = old + (
        '        problems.append(_problem("unpriced", "summary", "no summary"))\n'
        "    for record in records:\n"
        '        if record["id"].startswith("x-"):\n'
        '            problems.append(_problem("unpriced", record["id"], "an extra item"))\n'
    )
    pack = _edited_pack(tmp_path, "parse_output.py", old, new)
    references = _references()
    references["reference_b"]["records"].insert(0, _item("x-i5", area="north"))
    verdict, findings = _calibrate(pack, tmp_path, references=references)
    refused = (
        "the pack's parser returned a graph the verifier refuses: "
        "problems[0]: the target sets no penalty for the 'unpriced' rule"
    )
    assert findings == [
        ("reference_b.json", f"reference_b: {refused}"),
        ("task.json", f"empty: {refused}"),
    ]
    assert _probe(verdict, "empty")["built"] is False
    assert _probe(verdict, "empty")["reason"] == refused


@pytest.mark.parametrize(
    ("edit", "task_id", "problems"),
    [
        (
            lambda t: t | {"contract": "rubrica-artifact/v0", "surprise": 1},
            "t-1",
            [
                "task: unknown key 'surprise'; it takes contract, task_id, vocabulary, "
                "required, forbidden",
                "task contract is 'rubrica-artifact/v0', not 'rubrica-artifact/v1'",
            ],
        ),
        (lambda t: t | {"task_id": ""}, None, ["task needs a non-empty string task_id"]),
        (lambda t: [t], None, ["the task is a list, not an object"]),
    ],
)
def test_a_task_the_verifier_refuses_returns_no_probes(toy_pack, tmp_path, edit, task_id, problems):
    """calibrate stops at the task's problems: reference_b is broken too, and it is not read."""
    references = _references()
    references["reference_b"]["contract"] = "rubrica-graph/v0"
    verdict, findings = _calibrate(toy_pack, tmp_path, t=edit(_task()), references=references)
    assert findings == [("task.json", p) for p in problems]
    assert verdict["task_id"] == task_id
    assert verdict["probes"] == []
    assert verdict["checks"] == []
    assert verdict["ok"] is False


def test_a_reference_the_verifier_refuses_returns_no_probes(toy_pack, tmp_path):
    """Ruling R29: both references are checked, and each problem blames its own file."""
    references = _references()
    references["reference_a"]["contract"] = "rubrica-graph/v0"
    references["reference_b"]["edges"].append({"from": "i1", "to": "i9", "kind": "needs"})
    verdict, findings = _calibrate(toy_pack, tmp_path, references=references)
    assert findings == [
        ("reference_a.json", "record graph contract is 'rubrica-graph/v0', not 'rubrica-graph/v1'"),
        (
            "reference_b.json",
            "edges[3]: i9 is not a record id; a reference to a missing record belongs in "
            "problems, not in edges",
        ),
    ]
    assert verdict["probes"] == []
    assert verdict["ok"] is False


def _stage_verdict(tmp_path):
    """-> calibrate() on the toy artifact run's scn-plan, with the three fields of a stage verdict.

    A verdict in a run has `scenario_id`, `inputs` and `findings` beside what
    calibrate() returns. Here `inputs` holds two of the files the stage hashes, and
    `findings` holds one entry, so the schema of each field is reached.
    """
    run = build_toy_artifact_run(tmp_path / "runs", upto="instantiate")
    files = {name: read_json(run.instance_dir("scn-plan") / name) for name in TASK_FILES}
    references = {key: files[f"{key}.json"] for key in REFERENCES}
    verdict, findings = calibrate(
        load_pack(run.pack_dir), files["task.json"], files["seed.json"], references, "success"
    )
    assert findings == []
    verdict.update(
        scenario_id="scn-plan",
        inputs={
            "04-instances/scn-plan/task.json": hashlib.sha256(b"task").hexdigest(),
            "00-pack/target.json": hashlib.sha256(b"target").hexdigest(),
        },
        findings=[{"file": "task.json", "message": "x"}],
    )
    return verdict


def test_a_stage_verdict_is_schema_valid(tmp_path):
    """The three stage fields pass the schema, and each broken one fails it.

    They are optional, so every other test here still validates a verdict that has
    none of them, as --task-dir mode writes it.
    """
    verdict = _stage_verdict(tmp_path)
    path = tmp_path / "calibration.json"
    write_json(path, verdict)
    assert validate_artifact(path, "calibration") == []

    # Each edit breaks one field, and the one finding points at that field, so no
    # case passes because of some other defect.
    task_key = "04-instances/scn-plan/task.json"
    task_pointer = "/inputs/04-instances~1scn-plan~1task.json"
    broken = {
        "an inputs value of 63 characters": (
            lambda v: v["inputs"].update({task_key: "a" * 63}),
            task_pointer,
        ),
        "an inputs value in upper case": (
            lambda v: v["inputs"].update({task_key: "A" * 64}),
            task_pointer,
        ),
        "an inputs path that is empty": (lambda v: v["inputs"].update({"": "a" * 64}), "/inputs"),
        "a findings file that is not a task file": (
            lambda v: v["findings"][0].update(file="expected.json"),
            "/findings/0/file",
        ),
        "an extra key in a findings entry": (
            lambda v: v["findings"][0].update(pointer="/x"),
            "/findings/0",
        ),
        "a findings entry with an empty message": (
            lambda v: v["findings"][0].update(message=""),
            "/findings/0/message",
        ),
        "a scenario_id that is not an id": (
            lambda v: v.update(scenario_id="../scn-plan"),
            "/scenario_id",
        ),
    }
    for label, (edit, pointer) in broken.items():
        edited = copy.deepcopy(verdict)
        edit(edited)
        write_json(path, edited)
        findings = validate_artifact(path, "calibration")
        assert [f.pointer for f in findings] == [pointer], (label, findings)

    # The schema's list of files is calibrate's own, so the two cannot drift apart.
    schema = read_json(schema_dir() / ARTIFACT_SCHEMAS["calibration"])
    assert tuple(schema["$defs"]["finding"]["properties"]["file"]["enum"]) == TASK_FILES


def test_the_thresholds_are_epicbench_s():
    assert THRESHOLDS == {
        "reference": 1.0,
        "empty": 0.25,
        "mute": 0.50,
        "echo": 0.35,
        "fabricate": 0.35,
    }
    assert TOLERANCE == 1e-9
