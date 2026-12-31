"""score_graph's breakdown: what each part of a score came from, as data beside the score.

The breakdown is a new key, given only when asked for, and the scores must not
move. So every graph here is pinned to the score and the structural problems
the verifier gave it before score_graph had a breakdown, and the verdict
without its breakdown must equal the one given without asking for it.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path

import pytest

from rubrica.artifacts import read_json
from rubrica.calibrate import REFERENCES, calibrate
from rubrica.pack import load_pack
from rubrica.suite import verify_artifacts as va
from tests.artifact_graphs import TARGET, TOY_PACK, fact, graph, item, rec, task
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run

BUILD = {"where": {"kind": "build"}}
STUDY = {"where": {"kind": "study"}}

# One assertion of each kind, so every graph below is judged by all six.
KINDS_TASK = task(
    [
        fact("r-count", kind="count", select=BUILD),
        fact("r-every", kind="every", select={}, field="area", any_of=["x", "y"]),
        fact(
            "r-reach",
            kind="reach",
            to=STUDY,
            via=["needs"],
            path="transitive",
            from_quantifier="every",
            to_quantifier="some",
            **{"from": BUILD},
        ),
        fact("r-differ", kind="differ", a=BUILD, b=STUDY),
        fact("r-distinct", kind="distinct_values", select={}, field="area", min=2),
        fact(
            "r-all",
            2.0,
            kind="all_of",
            of=[
                {"kind": "count", "select": STUDY},
                {"kind": "every", "select": BUILD, "field": "area", "any_of": ["x", "y"]},
            ],
        ),
    ],
    [fact("f-z", 0.5, kind="count", select={"where": {"area": "z"}})],
    vocabulary={"item": {"area": ["x", "y"]}},
)

CLEAN = (
    item("A", area="x"),
    item("B", area="y"),
    item("S", "study", area="x"),
    rec("summary", "summary"),
)
CLEAN_EDGES = (("A", "S", "needs"), ("B", "S", "needs"))
CYCLE_EDGES = (*CLEAN_EDGES, ("S", "A", "needs"))
MISSING_NAME = rec("M", kind="build", area="x")

# The graphs built with tests/artifact_graphs.py, by name: one for each path
# through score_graph, each scored with TARGET and KINDS_TASK.
GRAPHS = {
    "clean": graph(*CLEAN, edges=CLEAN_EDGES),
    "forbidden_held": graph(*CLEAN, item("Z", area="z"), edges=(*CLEAN_EDGES, ("Z", "S", "needs"))),
    "parser_problems": graph(
        *CLEAN,
        edges=CLEAN_EDGES,
        problems=[
            ("dangling", "A", "needs ghost, not an item"),
            ("count", "summary", "count '2', but 3 items"),
        ],
    ),
    "own_rules": graph(
        *CLEAN, MISSING_NAME, item("E", "other", area="y"), item("V", area="w"), edges=CLEAN_EDGES
    ),
    "capped": graph(
        *CLEAN,
        edges=CLEAN_EDGES,
        problems=[
            ("dangling", "A", "needs g1, not an item"),
            ("dangling", "B", "needs g2, not an item"),
            ("dangling", "A", "needs g3, not an item"),
        ],
    ),
    "floored": graph(
        *CLEAN,
        edges=CLEAN_EDGES,
        problems=[("count", "summary", f"count '{n}', but 3 items") for n in range(21)]
        + [("dangling", "A", f"needs g{n}, not an item") for n in range(3)],
    ),
    "cycle": graph(*CLEAN, edges=CYCLE_EDGES),
    "cycle_and_problems": graph(
        *CLEAN,
        MISSING_NAME,
        edges=CYCLE_EDGES,
        problems=[("dangling", "B", "needs ghost, not an item")],
    ),
    "empty": graph(),
    "incomplete": graph(*CLEAN, edges=CLEAN_EDGES, complete=False, incomplete=["no summary"]),
    "incomplete_unsaid": graph(*CLEAN, edges=CLEAN_EDGES, complete=False),
}

_VOCAB = "area 'rubrica-probe-value' not in the task's vocabulary"

# name -> (score, structural_problems), as the verifier gave them before
# score_graph had a breakdown: the graphs above, then every probe graph of
# every toy calibration verdict, as "<scenario id>/<probe name>".
BEFORE = {
    "clean": (1.0, []),
    "forbidden_held": (0.064286, [("vocabulary", "Z: area 'z' not in the task's vocabulary")]),
    "parser_problems": (
        0.85,
        [
            ("dangling", "A: needs ghost, not an item"),
            ("count", "summary: count '2', but 3 items"),
        ],
    ),
    "own_rules": (
        0.3,
        [
            ("missing_fields", "M: missing name"),
            ("enum", "E: kind 'other' out of enum"),
            ("vocabulary", "V: area 'w' not in the task's vocabulary"),
        ],
    ),
    "capped": (
        0.8,
        [
            ("dangling", "A: needs g1, not an item"),
            ("dangling", "B: needs g2, not an item"),
            ("dangling", "A: needs g3, not an item"),
        ],
    ),
    "floored": (
        0.0,
        [("count", f"summary: count '{n}', but 3 items") for n in range(21)]
        + [("dangling", f"A: needs g{n}, not an item") for n in range(3)],
    ),
    "cycle": (0.0, []),
    "cycle_and_problems": (
        0.0,
        [("dangling", "B: needs ghost, not an item"), ("missing_fields", "M: missing name")],
    ),
    "empty": (0.0, []),
    "incomplete": (0.0, []),
    "incomplete_unsaid": (0.0, []),
    "scn-plan/reference_a": (1.0, []),
    "scn-plan/reference_b": (1.0, []),
    "scn-plan/empty": (0.0, []),
    "scn-plan/mute": (0.0, []),
    "scn-plan/echo": (0.0, []),
    "scn-plan/fabricate": (0.0, [("vocabulary", f"i3: {_VOCAB}")]),
    "scn-plan/wrong_r-north": (0.666667, []),
    "scn-plan/wrong_r-south": (0.666667, []),
    "scn-plan/wrong_r-areas": (0.0, [("vocabulary", f"i1: {_VOCAB}")]),
    "scn-quiet/reference_a": (1.0, []),
    "scn-quiet/reference_b": (1.0, []),
    "scn-quiet/empty": (0.0, []),
    "scn-quiet/mute": (0.333333, []),
    "scn-quiet/fabricate": (0.0, []),
    "scn-quiet/wrong_q-one": (0.333333, []),
    "scn-quiet/wrong_q-area": (0.6, [("vocabulary", f"i1: {_VOCAB}")]),
    "scn-quiet/wrong_q-note": (0.666667, []),
}

# sha256 of json.dumps([score_graph(...) for each graph of BEFORE, in order],
# sort_keys=True), before score_graph had a breakdown: every key of every
# verdict, not only the score.
# pragma: allowlist nextline secret -- a sha256 digest, not a secret
VERDICTS_SHA256 = "15b42f83578ef10d7ee11b3e4b3ca831e459d408f4e55ea28bf0c48778fc8d04"


@pytest.fixture(scope="module")
def toy(tmp_path_factory):
    """{sid: {"task", "seed", "reference_a", "reference_b", "probes"}} of the toy artifact run.

    `probes` maps each probe's name to the parsed graph its calibration verdict
    scored: calibrate runs again on the instance with `graphs`, and gives the
    verdict the run holds.
    """
    run = build_toy_artifact_run(tmp_path_factory.mktemp("runs"), upto="calibrate")
    pack = load_pack(TOY_PACK)
    found = {}
    for sid in ARTIFACT_SIDS:
        t, seed = read_json(run.artifact_task(sid)), read_json(run.seed(sid))
        references = {key: read_json(getattr(run, key)(sid)) for key in REFERENCES}
        stored = read_json(run.calibration(sid))
        graphs: dict[str, dict] = {}
        verdict, findings = calibrate(
            pack, t, seed, references, stored["outcome_class"], graphs=graphs
        )
        assert findings == [] and verdict == {key: stored[key] for key in verdict}, sid
        found[sid] = {"task": t, "seed": seed, **references, "probes": graphs}
    return found


@pytest.fixture(scope="module")
def cases(toy):
    """{name: (graph, target, task)} for every graph BEFORE names, in its order."""
    found = {name: (g, TARGET, KINDS_TASK) for name, g in GRAPHS.items()}
    target = load_pack(TOY_PACK).target
    for sid, inst in toy.items():
        for name, g in inst["probes"].items():
            found[f"{sid}/{name}"] = (g, target, inst["task"])
    assert list(found) == list(BEFORE)
    for name, (g, target, t) in found.items():
        assert va.check(g, target, t) == [], name
    return found


def _breakdown(g, target, t):
    return va.score_graph(g, target, t, breakdown=True)["breakdown"]


# -- the scores do not move -------------------------------------------------------


@pytest.mark.parametrize("name", list(BEFORE))
def test_breakdown_leaves_every_score_unchanged(cases, name):
    g, target, t = cases[name]
    plain = va.score_graph(g, target, t)
    assert "breakdown" not in plain
    assert plain["score"] == BEFORE[name][0]
    full = va.score_graph(g, target, t, breakdown=True)
    assert json.loads(json.dumps(full)) == full  # plain JSON data: no tuple, no NaN
    full.pop("breakdown")
    assert full == plain and list(full) == list(plain)
    assert json.dumps(full, sort_keys=True) == json.dumps(plain, sort_keys=True)


def test_every_verdict_is_the_one_given_before_the_breakdown(cases):
    verdicts = [va.score_graph(*cases[name]) for name in BEFORE]
    text = json.dumps(verdicts, sort_keys=True)
    assert hashlib.sha256(text.encode()).hexdigest() == VERDICTS_SHA256


@pytest.mark.parametrize("name", list(BEFORE))
def test_structural_problems_output_is_unchanged(cases, name):
    g, target, t = cases[name]
    assert va.structural_problems(va.Graph(g), g, target, t) == BEFORE[name][1]


def test_structural_names_the_record_of_each_problem(cases):
    g, target, t = cases["parser_problems"]
    assert va._structural(va.Graph(g), g, target, t) == [
        ("dangling", "A", "A: needs ghost, not an item"),
        ("count", "summary", "summary: count '2', but 3 items"),
    ]
    g, target, t = cases["own_rules"]
    assert va._structural(va.Graph(g), g, target, t) == [
        ("missing_fields", "M", "M: missing name"),
        ("enum", "E", "E: kind 'other' out of enum"),
        ("vocabulary", "V", "V: area 'w' not in the task's vocabulary"),
    ]


# -- what the breakdown says ------------------------------------------------------


def test_breakdown_of_a_full_answer(toy, toy_pack):
    plan = toy["scn-plan"]
    v = va.score_graph(plan["reference_a"], toy_pack.target, plan["task"], breakdown=True)
    b = v["breakdown"]
    assert v["score"] == 1.0
    assert list(b) == ["complete", "incomplete", "penalties", "assertions"]
    assert (b["complete"], b["incomplete"], b["penalties"]) == (True, [], [])
    assert [(a["id"], a["polarity"], a["held"]) for a in b["assertions"]] == [
        ("r-north", "required", True),
        ("r-south", "required", True),
        ("r-areas", "required", True),
        ("f-elsewhere", "forbidden", False),
    ]
    assert b["assertions"][0] == {
        "id": "r-north",
        "polarity": "required",
        "held": True,
        "weight": 1.0,
        "rationale": "the brief lists north, so a build item belongs to north",
        "detail": "1 selected (i1); need at least 1",
        "selected": {"select": ["i1"]},
    }
    assert [a["selected"] for a in b["assertions"]] == [
        {"select": ["i1"]},
        {"select": ["i2"]},
        {"select": ["i1", "i2"]},
        {"select": []},
    ]


def test_breakdown_names_the_dangling_record(toy, toy_pack):
    plan = toy["scn-plan"]
    files = toy_pack.render(plan["reference_a"], plan["seed"])
    files["out/i1.txt"] += "\nneeds: ghost\n"
    v = va.score_graph(
        toy_pack.parse(files, plan["seed"]), toy_pack.target, plan["task"], breakdown=True
    )
    assert v["score"] == 0.9
    assert v["problems"] == ["i1: needs ghost, not an item"]
    assert v["breakdown"]["penalties"] == [
        {
            "rule": "dangling",
            "records": ["i1"],
            "amount": 0.1,
            "messages": ["i1: needs ghost, not an item"],
        }
    ]


def test_breakdown_caps_the_amount():
    assert (TARGET["penalties"]["dangling"], TARGET["caps"]["dangling"]) == (0.1, 0.2)
    dangling = [("dangling", rid, f"needs Z{rid}, not an item") for rid in ("A", "B", "C")]
    g = graph(item("A"), item("B"), item("C"), problems=dangling)
    v = va.score_graph(g, TARGET, task([fact("r1", kind="count", select={})]), breakdown=True)
    assert v["validity"] == 0.8
    assert v["breakdown"]["penalties"] == [
        {
            "rule": "dangling",
            "records": ["A", "B", "C"],
            "amount": 0.2,
            "messages": [
                "A: needs ZA, not an item",
                "B: needs ZB, not an item",
                "C: needs ZC, not an item",
            ],
        }
    ]


def test_breakdown_gives_each_rule_once_in_first_seen_order():
    # The parser's problems come first, as in the verdict's problems; a record
    # is named once per rule, where it was first seen; and an amount is rounded
    # as the score is: 3 x 0.05 sums to 0.15000000000000002.
    g = graph(
        item("A"),
        item("B"),
        MISSING_NAME,
        item("E", "other"),
        item("V", area="w"),
        rec("summary", "summary"),
        problems=[
            ("dangling", "B", "needs g1, not an item"),
            ("count", "summary", "count '1', but 5 items"),
            ("dangling", "A", "needs g2, not an item"),
            ("dangling", "B", "needs g3, not an item"),
            ("count", "summary", "count '2', but 5 items"),
            ("count", "summary", "count '3', but 5 items"),
        ],
    )
    t = task([fact("r1", kind="count", select={})], vocabulary={"item": {"area": ["x"]}})
    penalties = _breakdown(g, TARGET, t)["penalties"]
    assert [(p["rule"], p["records"], p["amount"]) for p in penalties] == [
        ("dangling", ["B", "A"], 0.2),
        ("count", ["summary"], 0.15),
        ("missing_fields", ["M"], 0.1),
        ("enum", ["E"], 0.1),
        ("vocabulary", ["V"], 0.1),
    ]
    assert penalties[0]["messages"] == [
        "B: needs g1, not an item",
        "A: needs g2, not an item",
        "B: needs g3, not an item",
    ]


def test_breakdown_of_an_incomplete_run(toy, toy_pack):
    plan = toy["scn-plan"]
    v = va.score_graph(
        toy_pack.parse({}, plan["seed"]), toy_pack.target, plan["task"], breakdown=True
    )
    b = v["breakdown"]
    assert v["score"] == 0.0
    assert (b["complete"], b["incomplete"], b["penalties"]) == (False, ["no summary"], [])
    assert [(a["id"], a["polarity"], a["held"]) for a in b["assertions"]] == [
        ("r-north", "required", False),
        ("r-south", "required", False),
        ("r-areas", "required", False),
        ("f-elsewhere", "forbidden", False),
    ]


def test_an_incomplete_run_has_no_penalties_even_with_problems(toy, toy_pack):
    # Its score is 0 whatever else is true, so no structural problem is priced.
    plan = toy["scn-plan"]
    files = {"out/i1.txt": "name: n\nkind: build\narea: north\nneeds: ghost\n"}
    parsed = toy_pack.parse(files, plan["seed"])
    assert parsed["problems"] and parsed["complete"] is False
    b = _breakdown(parsed, toy_pack.target, plan["task"])
    assert (b["complete"], b["incomplete"], b["penalties"]) == (False, ["no summary"], [])


def test_an_incomplete_run_without_reasons_gives_the_verdicts_reason():
    g = GRAPHS["incomplete_unsaid"]
    b = _breakdown(g, TARGET, KINDS_TASK)
    assert b["incomplete"] == ["the parser reports the run incomplete"]
    assert len(b["assertions"]) == 7


def test_breakdown_of_a_cycle():
    # A cycle makes validity 0 whatever else is wrong, so the cycle is the only
    # penalty given, though the verdict's problems still list every one.
    v = va.score_graph(GRAPHS["cycle_and_problems"], TARGET, KINDS_TASK, breakdown=True)
    assert v["problems"] == [
        "B: needs ghost, not an item",
        "M: missing name",
        "the needs edges have a cycle",
    ]
    assert v["breakdown"]["penalties"] == [
        {
            "rule": "cycle",
            "records": [],
            "amount": 1.0,
            "messages": ["the needs edges have a cycle"],
        }
    ]
    assert _breakdown(GRAPHS["cycle"], TARGET, KINDS_TASK)["penalties"] == [
        {
            "rule": "cycle",
            "records": [],
            "amount": 1.0,
            "messages": ["the needs edges have a cycle"],
        }
    ]


def test_breakdown_assertions_follow_the_task_order():
    b = _breakdown(GRAPHS["forbidden_held"], TARGET, KINDS_TASK)
    assert [(a["id"], a["polarity"], a["held"], a["weight"]) for a in b["assertions"]] == [
        ("r-count", "required", True, 1.0),
        ("r-every", "required", False, 1.0),
        ("r-reach", "required", True, 1.0),
        ("r-differ", "required", True, 1.0),
        ("r-distinct", "required", True, 1.0),
        ("r-all", "required", False, 2.0),
        ("f-z", "forbidden", True, 0.5),
    ]


# -- selections ---------------------------------------------------------------------

SELECTED = graph(
    item("A", area="x"),
    item("B", area="y"),
    item("S1", "study", area="x"),
    item("S2", "study"),
    rec("summary", "summary", note="n"),
    edges=[("A", "S1", "needs"), ("B", "S2", "needs")],
)
AREA_X = {"where": {"area": "x"}}
AREA_Y = {"where": {"area": "y"}}


@pytest.mark.parametrize(
    ("assertion", "selected"),
    [
        ({"kind": "count", "select": BUILD}, {"select": ["A", "B"]}),
        (
            {"kind": "every", "select": {}, "field": "area", "any_of": ["x"]},
            {"select": ["A", "B", "S1", "S2"]},
        ),
        (
            {
                "kind": "reach",
                "from": AREA_Y,
                "to": STUDY,
                "via": ["needs"],
                "path": "direct",
                "from_quantifier": "every",
                "to_quantifier": "some",
            },
            {"from": ["B"], "to": ["S1", "S2"]},
        ),
        ({"kind": "differ", "a": AREA_X, "b": STUDY}, {"a": ["A", "S1"], "b": ["S1", "S2"]}),
        (
            {"kind": "distinct_values", "select": {"type": "summary"}, "field": "note", "min": 1},
            {"select": ["summary"]},
        ),
        (
            {
                "kind": "all_of",
                "of": [
                    {"kind": "count", "select": {"where": {"area": "nowhere"}}},
                    {"kind": "differ", "a": BUILD, "b": AREA_Y},
                    {"kind": "all_of", "of": [{"kind": "count", "select": STUDY}]},
                ],
            },
            {
                "of/1/select": [],
                "of/2/a": ["A", "B"],
                "of/2/b": ["B"],
                "of/3/of/1/select": ["S1", "S2"],
            },
        ),
    ],
    ids=["count", "every", "reach", "differ", "distinct_values", "all_of"],
)
def test_selections_name_the_records_each_selector_chose(assertion, selected):
    t = task([fact("r1", **assertion)])
    assert va.check(SELECTED, TARGET, t) == []
    assert va.selections(va.Graph(SELECTED), assertion, "item") == selected
    assert _breakdown(SELECTED, TARGET, t)["assertions"][0]["selected"] == selected


# -- the verifier stays standalone ------------------------------------------------


def test_verify_artifacts_still_imports_nothing_from_rubrica():
    # Static, so it also sees an import inside a function. The set is pinned:
    # the breakdown added no import.
    tree = ast.parse(Path(va.__file__).read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or ""))
    assert modules == {"argparse", "json", "math", "os", "pathlib", "stat", "sys", "traceback"}
    assert modules <= sys.stdlib_module_names
