"""Completion, validity, and the score formula that multiplies them."""

from __future__ import annotations

import copy

import pytest

from rubrica.suite.verify_artifacts import rationale, score_graph
from tests.artifact_graphs import TARGET, fact, graph, item, rec, task

ALWAYS = {"kind": "count", "select": {}}
NEVER = {"kind": "count", "select": {"where": {"area": "nowhere"}}}


def score(g, t):
    return score_graph(g, TARGET, t)


def test_a_clean_complete_run_holding_every_fact_scores_one():
    v = score(graph(item("A")), task([fact("r1", **ALWAYS)]))
    assert (v["score"], v["completion"], v["validity"], v["facts"]) == (1.0, 1.0, 1.0, 1.0)
    assert v["cycle"] is None and v["problems"] == []


def test_an_incomplete_run_scores_zero_and_says_why():
    g = graph(item("A"), complete=False, incomplete=["no summary"])
    v = score(g, task([fact("r1", **ALWAYS)]))
    assert (v["score"], v["completion"], v["validity"], v["facts"]) == (0.0, 0.0, 0.0, 0.0)
    assert v["problems"] == ["no summary"]
    assert v["required"][0]["held"] is True  # still judged, for the rationale


def test_facts_are_the_held_share_of_the_required_weight():
    t = task([fact("r1", 3.0, **ALWAYS), fact("r2", 1.0, **NEVER)])
    assert score(graph(item("A")), t)["facts"] == 0.75


def test_no_required_weight_counts_as_all_held():
    assert score(graph(item("A")), task([fact("r1", 0.0, **NEVER)]))["facts"] == 1.0


def test_a_held_forbidden_fact_costs_its_weight_capped_at_one():
    one = task([fact("r1", **ALWAYS)], [fact("f1", 0.25, **ALWAYS)])
    assert score(graph(item("A")), one)["facts"] == 0.75
    two = task([fact("r1", **ALWAYS)], [fact("f1", 0.7, **ALWAYS), fact("f2", 0.7, **ALWAYS)])
    assert score(graph(item("A")), two)["facts"] == 0.0
    clear = task([fact("r1", **ALWAYS)], [fact("f1", 0.5, **NEVER)])
    assert score(graph(item("A")), clear)["facts"] == 1.0


def test_a_forbidden_weight_above_the_held_share_floors_facts_at_zero():
    # Half the required weight held, against 0.7 of held forbidden weight: the
    # cap at one does not bite here, so only the floor keeps facts off -0.2.
    t = task([fact("r1", **ALWAYS), fact("r2", **NEVER)], [fact("f1", 0.7, **ALWAYS)])
    v = score(graph(item("A")), t)
    assert (v["facts"], v["score"]) == (0.0, 0.0)


def test_each_record_missing_a_required_field_costs_one_penalty():
    g = graph(item("A"), rec("B", kind="build"), rec("C", kind="study"))
    v = score(g, task([fact("r1", **ALWAYS)]))
    assert v["validity"] == 0.8
    assert "B: missing name" in v["problems"] and "C: missing name" in v["problems"]


def test_an_absent_enum_field_is_also_out_of_enum():
    v = score(graph(rec("B", name="B")), task([fact("r1", **ALWAYS)]))
    assert v["validity"] == 0.8
    assert "B: missing kind" in v["problems"] and "B: kind None out of enum" in v["problems"]


def test_penalties_are_capped_per_rule():
    g = graph(*[rec(f"R{i}", kind="build") for i in range(5)])
    assert score(g, task([fact("r1", **ALWAYS)]))["validity"] == 0.7


def test_capped_penalties_summing_past_one_floor_validity_at_zero():
    # count: 30 x 0.05, capped at the default 1.0; dangling: 3 x 0.1, capped at
    # 0.2. Both caps bite, and the capped totals still sum to 1.2.
    count = [("count", "S", f"typed {n}") for n in range(30)]
    dangling = [("dangling", "A", f"needs Z{n}, which does not exist") for n in range(3)]
    v = score(graph(item("A"), problems=count + dangling), task([fact("r1", **ALWAYS)]))
    assert (v["validity"], v["score"]) == (0.0, 0.0)


def test_a_vocabulary_field_must_use_the_tasks_values_when_it_is_set():
    t = task([fact("r1", **ALWAYS)], vocabulary={"item": {"area": ["x"]}})
    assert score(graph(item("A", area="x"), item("B")), t)["validity"] == 1.0
    v = score(graph(item("A", area="z")), t)
    assert v["validity"] == 0.9
    assert "A: area 'z' not in the task's vocabulary" in v["problems"]


def test_a_record_with_two_fields_out_of_vocabulary_costs_one_penalty():
    # check() refuses a vocabulary field the target does not declare, so this
    # test's target declares a second one; the shared TARGET stays as it is.
    target = copy.deepcopy(TARGET)
    target["artifact_types"]["item"]["vocabulary_fields"].append("team")
    t = task([fact("r1", **ALWAYS)], vocabulary={"item": {"area": ["x"], "team": ["core"]}})
    v = score_graph(graph(item("A", area="z", team="ops")), target, t)
    assert v["problems"] == ["A: area 'z', team 'ops' not in the task's vocabulary"]
    assert v["validity"] == 0.9


def test_an_empty_vocabulary_list_checks_nothing():
    t = task([fact("r1", **ALWAYS)], vocabulary={"item": {"area": []}})
    assert score(graph(item("A", area="z")), t)["validity"] == 1.0


def _tagged(enum=None):
    """TARGET with item's `tags` declared a list field: a vocabulary field, or an enum one."""
    target = copy.deepcopy(TARGET)
    at = target["artifact_types"]["item"]
    at["list_fields"] = ["tags"]
    if enum is None:
        at["vocabulary_fields"].append("tags")
    else:
        at["enums"]["tags"] = enum
    return target


TAGS = task([fact("r1", **ALWAYS)], vocabulary={"item": {"tags": ["x", "y"]}})


def test_a_declared_list_field_checks_each_element_against_the_vocabulary():
    # Measured before list_fields: tags ["x"] and tags ["y", "x"] were each compared
    # whole with the allowed ["x", "y"], matched no value, and took validity to 0.8.
    target = _tagged()
    clean = graph(item("A", tags=["x"]), item("B", tags=["y", "x"]))
    assert score_graph(clean, target, TAGS)["validity"] == 1.0
    # Two elements out cost one penalty, as two fields out do; a null element is one.
    v = score_graph(graph(item("A", tags=["x", "z", None])), target, TAGS)
    assert v["problems"] == ["A: tags elements 'z', None not in the task's vocabulary"]
    assert v["validity"] == 0.9


def test_a_declared_list_field_checks_each_element_against_its_enum():
    target, t = _tagged(enum=["x", "y"]), task([fact("r1", **ALWAYS)])
    assert score_graph(graph(item("A", tags=["y", "x"])), target, t)["validity"] == 1.0
    v = score_graph(graph(item("A", tags=["x", "z"])), target, t)
    assert v["problems"] == ["A: tags element 'z' out of enum"]
    # Absent, as before list_fields: an absent enum field is out of enum.
    assert score_graph(graph(item("A")), target, t)["problems"] == ["A: tags None out of enum"]


@pytest.mark.parametrize("enum", [None, ["x", "y"]], ids=["vocabulary", "enum"])
def test_a_scalar_in_a_declared_list_field_is_checked_as_one_element(enum):
    target, t = _tagged(enum), TAGS if enum is None else task([fact("r1", **ALWAYS)])
    assert score_graph(graph(item("A", tags="x")), target, t)["validity"] == 1.0
    v = score_graph(graph(item("A", tags="z")), target, t)
    assert v["validity"] == 0.9
    assert v["problems"][0].startswith("A: tags element 'z' ")


@pytest.mark.parametrize("enum", [None, ["x", "y"]], ids=["vocabulary", "enum"])
def test_an_empty_list_in_a_declared_list_field_has_no_element_to_charge(enum):
    target, t = _tagged(enum), TAGS if enum is None else task([fact("r1", **ALWAYS)])
    assert score_graph(graph(item("A", tags=[])), target, t)["problems"] == []


def test_a_list_in_a_field_not_declared_a_list_is_still_charged():
    # The agent wrote a list where the type takes one value: the wrong shape.
    t = task([fact("r1", **ALWAYS)], vocabulary={"item": {"area": ["x"]}})
    v = score(graph(item("A", area=["x"]), item("B", kind=["build"])), t)
    assert v["problems"] == [
        "A: area ['x'] not in the task's vocabulary",
        "B: kind ['build'] out of enum",
    ]
    # Declaring a different field a list leaves area read whole.
    assert score_graph(graph(item("A", area=["x"])), _tagged(), t)["validity"] == 0.9


def test_parser_problems_cost_the_targets_penalty_for_their_rule():
    g = graph(
        item("A"),
        problems=[("dangling", "A", "needs Z, which does not exist"), ("count", "S", "typed 3")],
    )
    v = score(g, task([fact("r1", **ALWAYS)]))
    assert v["validity"] == pytest.approx(0.85)
    assert "A: needs Z, which does not exist" in v["problems"]


def test_a_cycle_in_an_acyclic_edge_kind_makes_validity_zero():
    g = graph(item("A"), item("B"), edges=[("A", "B", "needs"), ("B", "A", "needs")])
    v = score(g, task([fact("r1", **ALWAYS)]))
    assert (v["validity"], v["score"], v["cycle"]) == (0.0, 0.0, "needs")


def test_a_diamond_is_not_a_cycle():
    # D is reached twice, through B and through C. The second arrival finds D
    # finished, not on the current path, so it is no cycle.
    edges = [("A", "B", "needs"), ("A", "C", "needs"), ("B", "D", "needs"), ("C", "D", "needs")]
    g = graph(item("A"), item("B"), item("C"), item("D"), edges=edges)
    v = score(g, task([fact("r1", **ALWAYS)]))
    assert (v["validity"], v["cycle"]) == (1.0, None)


def test_a_cycle_through_three_records_makes_validity_zero():
    edges = [("A", "B", "needs"), ("B", "C", "needs"), ("C", "A", "needs")]
    v = score(graph(item("A"), item("B"), item("C"), edges=edges), task([fact("r1", **ALWAYS)]))
    assert (v["validity"], v["cycle"]) == (0.0, "needs")


def test_a_self_loop_is_a_cycle_and_other_edge_kinds_may_cycle():
    looped = graph(item("A"), edges=[("A", "A", "needs")])
    assert score(looped, task([fact("r1", **ALWAYS)]))["validity"] == 0.0
    blocks = graph(item("A"), item("B"), edges=[("A", "B", "blocks"), ("B", "A", "blocks")])
    assert score(blocks, task([fact("r1", **ALWAYS)]))["validity"] == 1.0


def test_the_score_is_validity_times_facts_rounded_to_six_places():
    g = graph(item("A"), rec("B", kind="build"))  # validity 0.9
    t = task([fact("r1", 2.0, **ALWAYS), fact("r2", 1.0, **NEVER)])  # facts 2/3
    assert score(g, t)["score"] == round(0.9 * (2.0 / 3.0), 6) == 0.6


def test_the_rationale_names_what_cost_score():
    every = {"kind": "every", "select": {}, "field": "area", "any_of": ["x"]}
    t = task([fact("r1", **ALWAYS), fact("r2", **every)], [fact("f1", 0.5, **ALWAYS)])
    text = rationale(score(graph(item("A", area="y")), t))
    assert "required r2 does not hold (w=1): A has area 'y'" in text
    assert "forbidden f1 holds (w=0.5)" in text
    assert "held: r1" in text
