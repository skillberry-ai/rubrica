"""The six assertion kinds, each true and false, and each on an empty selection,
where the kind has one.
"""

from __future__ import annotations

import pytest

from rubrica.suite.verify_artifacts import _SHOWN, KINDS, Graph, evaluate
from tests.artifact_graphs import graph, item


def held(g, assertion):
    return evaluate(Graph(g), assertion, "item")[0]


G = graph(
    item("A", area="x", tags=["p"]),
    item("B", area="y", tags=["q"]),
    item("S1", kind="study"),
    item("S2", kind="study"),
    edges=[("A", "S1", "needs"), ("A", "S2", "needs"), ("B", "S1", "needs"), ("A", "B", "needs")],
)
BUILD = {"where": {"kind": "build"}}
STUDY = {"where": {"kind": "study"}}
NONE = {"where": {"area": "nowhere"}}


def test_the_vocabulary_is_closed_at_six_kinds():
    assert set(KINDS) == {"count", "every", "reach", "differ", "distinct_values", "all_of"}


def test_count_defaults_to_at_least_one():
    assert held(G, {"kind": "count", "select": STUDY})
    assert not held(G, {"kind": "count", "select": NONE})


def test_count_honours_min_and_max():
    assert held(G, {"kind": "count", "select": STUDY, "min": 2, "max": 2})
    assert not held(G, {"kind": "count", "select": STUDY, "max": 1})
    assert not held(G, {"kind": "count", "select": STUDY, "min": 3})


def test_count_with_min_zero_and_max_zero_means_none():
    assert held(G, {"kind": "count", "select": NONE, "min": 0, "max": 0})
    assert not held(G, {"kind": "count", "select": STUDY, "min": 0, "max": 0})


def test_every_needs_each_selected_record_in_any_of():
    assert held(G, {"kind": "every", "select": BUILD, "field": "area", "any_of": ["x", "y"]})
    assert not held(G, {"kind": "every", "select": BUILD, "field": "area", "any_of": ["x"]})


def test_every_with_quantifier_some_needs_one():
    a = {"kind": "every", "select": BUILD, "field": "area", "any_of": ["x"], "quantifier": "some"}
    assert held(G, a)
    assert not held(G, {**a, "any_of": ["z"]})


@pytest.mark.parametrize("quantifier", ["every", "some"])
def test_every_is_false_on_an_empty_selection(quantifier):
    a = {"kind": "every", "select": NONE, "field": "area", "any_of": ["x"]}
    assert not held(G, {**a, "quantifier": quantifier})


def _reach(**over):
    a = {
        "kind": "reach",
        "from": BUILD,
        "to": STUDY,
        "via": ["needs"],
        "path": "direct",
        "from_quantifier": "every",
        "to_quantifier": "some",
    }
    a.update(over)
    return a


def test_reach_with_every_from_and_some_to():
    assert held(G, _reach())
    assert not held(G, _reach(to_quantifier={"at_least": 2}))  # B reaches only S1
    assert held(G, _reach(from_quantifier="some", to_quantifier={"at_least": 2}))


def test_reach_all_needs_every_to_record():
    assert not held(G, _reach(to_quantifier="all"))
    assert held(G, _reach(from_quantifier="some", to_quantifier="all"))


def test_reach_transitive_follows_a_chain_and_direct_does_not():
    g = graph(
        item("A"),
        item("B"),
        item("C", kind="study"),
        edges=[("A", "B", "needs"), ("B", "C", "needs")],
    )
    a = _reach(**{"from": {"where": {"name": "A"}}})
    assert not held(g, a)
    assert held(g, {**a, "path": "transitive"})


@pytest.mark.parametrize("quantifier", ["every", "some"])
def test_reach_is_false_when_from_selects_nothing(quantifier):
    assert not held(G, _reach(**{"from": NONE}, from_quantifier=quantifier))


def test_reach_all_holds_when_to_selects_nothing_and_some_does_not():
    assert held(G, _reach(to=NONE, to_quantifier="all"))
    assert not held(G, _reach(to=NONE))


def test_reach_all_from_every_record_means_every_other_record():
    # Over a complete digraph each record reaches both others and never itself, so
    # "all" holds only because it means `to` without the source. One edge fewer
    # and A reaches only C.
    names = ("A", "B", "C")
    edges = [(a, b, "needs") for a in names for b in names if a != b]
    a = _reach(**{"from": {}, "to": {}}, to_quantifier="all")
    assert held(graph(*map(item, names), edges=edges), a)
    assert not held(graph(*map(item, names), edges=[e for e in edges if e[:2] != ("A", "B")]), a)


def test_a_record_reaching_only_itself_does_not_reach():
    g = graph(item("A"), edges=[("A", "A", "needs")])
    assert not held(g, _reach(**{"from": {}, "to": {}}))


def test_reach_through_two_edge_kinds_needs_both_to_one_record():
    a = _reach(**{"from": {"where": {"name": "A"}}}, via=["needs", "gates"])
    split = graph(
        item("A"),
        item("S", kind="study"),
        item("T", kind="study"),
        edges=[("A", "S", "needs"), ("A", "T", "gates")],
    )
    assert not held(split, a)
    joint = graph(
        item("A"), item("S", kind="study"), edges=[("A", "S", "needs"), ("A", "S", "gates")]
    )
    assert held(joint, a)


def test_differ_needs_two_non_empty_different_sets():
    assert held(G, {"kind": "differ", "a": {"has": {"tags": ["p"]}}, "b": {"has": {"tags": ["q"]}}})
    assert not held(G, {"kind": "differ", "a": BUILD, "b": {"where": {"area": ["x", "y"]}}})
    assert not held(G, {"kind": "differ", "a": BUILD, "b": NONE})


def test_distinct_values_counts_different_non_null_values():
    assert held(G, {"kind": "distinct_values", "select": BUILD, "field": "area", "min": 2})
    assert not held(G, {"kind": "distinct_values", "select": BUILD, "field": "area", "min": 3})
    assert not held(G, {"kind": "distinct_values", "select": STUDY, "field": "area", "min": 1})


def test_distinct_values_is_false_on_an_empty_selection():
    assert not held(G, {"kind": "distinct_values", "select": NONE, "field": "area", "min": 1})


def test_all_of_needs_every_part():
    yes, no = {"kind": "count", "select": STUDY}, {"kind": "count", "select": NONE}
    assert held(G, {"kind": "all_of", "of": [yes, yes]})
    assert not held(G, {"kind": "all_of", "of": [yes, no]})


def test_a_failing_detail_names_the_records_and_values():
    a = {"kind": "every", "select": BUILD, "field": "area", "any_of": ["x"]}
    assert "B has area 'y'" in evaluate(Graph(G), a, "item")[1]
    detail = evaluate(Graph(G), _reach(to_quantifier={"at_least": 2}), "item")[1]
    assert detail.startswith("B reaches S1;")


def test_a_failing_list_longer_than_shown_ends_with_how_many_more():
    # Two past the limit, every one failing both assertions: no record is a study.
    many = Graph(graph(*[item(f"R{i}", area="y") for i in range(_SHOWN + 2)]))
    last = f"R{_SHOWN - 1}"
    every = {"kind": "every", "select": {}, "field": "area", "any_of": ["x"]}
    listed = evaluate(many, every, "item")[1].split("; allowed:")[0]
    assert listed.endswith(f"{last} has area 'y'; and 2 more")
    listed = evaluate(many, _reach(**{"from": {}}), "item")[1].split("; need")[0]
    assert listed.endswith(f"{last} reaches none; and 2 more")


def test_a_grounded_literal_in_any_of_is_unwrapped_once():
    a = {"kind": "every", "select": {}, "field": "area"}
    one = graph(item("A", area=1))
    assert held(one, {**a, "any_of": [{"value": 1, "seed": "/areas/0"}]})
    # Measured before the fix: unwrapped twice, so it matched the 1.
    assert not held(one, {**a, "any_of": [{"value": {"value": 1}}]})
    assert held(graph(item("A", area={"value": 1})), {**a, "any_of": [{"value": {"value": 1}}]})
