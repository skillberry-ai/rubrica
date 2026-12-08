"""The artifact verifier's selectors: literals, field matching and reachability.

Imports the tracked original, as the verify.py tests do, so the tested file and
the file a suite would ship cannot differ.
"""

from __future__ import annotations

from rubrica.suite.verify_artifacts import Graph, literal, same, select
from tests.artifact_graphs import graph, item, rec


def _sel(g, selector):
    return select(Graph(g), selector, "item")


def test_a_grounded_literal_scores_as_its_value():
    assert literal({"value": "HLR-3", "seed": "/hlrs/2/id"}) == "HLR-3"
    assert literal({"value": "study", "schema": "kind"}) == "study"
    assert literal("plain") == "plain"


def test_a_boolean_equals_only_a_boolean():
    assert same(True, True) and same(False, False)
    assert not same(True, 1) and not same(0, False)
    assert same(1, 1.0)


def test_the_default_type_is_the_main_type_and_type_narrows_it():
    g = graph(item("A"), rec("S", "summary"))
    assert _sel(g, {}) == ["A"]
    assert _sel(g, {"type": "summary"}) == ["S"]


def test_where_matches_a_value_or_any_of_a_list():
    g = graph(item("A", area="x"), item("B", area="y"), item("C"))
    assert _sel(g, {"where": {"area": "x"}}) == ["A"]
    assert _sel(g, {"where": {"area": ["x", "y"]}}) == ["A", "B"]
    assert _sel(g, {"where": {"area": {"value": "y", "seed": "/areas/1"}}}) == ["B"]


def test_an_absent_field_reads_as_null():
    g = graph(item("A", area="x"), item("B"))
    assert _sel(g, {"where": {"area": None}}) == ["B"]
    assert _sel(g, {"not_where": {"area": None}}) == ["A"]


def test_not_where_drops_a_record_matching_any_listed_field():
    g = graph(item("A"), item("B", kind="study"), item("C", area="x"))
    assert _sel(g, {"not_where": {"kind": "study"}}) == ["A", "C"]
    assert _sel(g, {"not_where": {"kind": "study", "area": "x"}}) == ["A"]


def test_has_needs_every_value_and_lacks_needs_none():
    g = graph(item("A", tags=["p", "q"]), item("B", tags=["p"]), item("C"))
    assert _sel(g, {"has": {"tags": ["p"]}}) == ["A", "B"]
    assert _sel(g, {"has": {"tags": ["p", "q"]}}) == ["A"]
    assert _sel(g, {"lacks": {"tags": ["q"]}}) == ["B", "C"]


def test_a_field_that_is_not_a_list_holds_nothing():
    g = graph(item("A", tags="p"))
    assert _sel(g, {"has": {"tags": ["p"]}}) == []
    assert _sel(g, {"lacks": {"tags": ["p"]}}) == ["A"]


def test_every_part_of_a_selector_must_hold():
    g = graph(item("A", area="x", tags=["p"]), item("B", area="x"), item("C", tags=["p"]))
    assert _sel(g, {"where": {"area": "x"}, "has": {"tags": ["p"]}}) == ["A"]


CHAIN = graph(
    item("A"),
    item("B"),
    item("C"),
    item("D"),
    edges=[("A", "B", "needs"), ("B", "C", "needs"), ("A", "D", "blocks"), ("A", "B", "blocks")],
)


def test_direct_follows_one_edge_and_transitive_any_chain():
    g = Graph(CHAIN)
    assert g.reached("A", ["needs"], "direct") == {"B"}
    assert g.reached("A", ["needs"], "transitive") == {"B", "C"}


def test_two_edge_kinds_must_reach_the_same_record():
    assert Graph(CHAIN).reached("A", ["needs", "blocks"], "direct") == {"B"}


def test_two_edge_kinds_each_follow_their_own_chain_and_then_must_agree():
    # Transitive, each kind's chain is followed on its own: n reaches B and C, g
    # reaches only C, so only C counts. Unioned instead, B would count too.
    g = graph(
        item("A"), item("B"), item("C"), edges=[("A", "B", "n"), ("B", "C", "n"), ("A", "C", "g")]
    )
    assert Graph(g).reached("A", ["n", "g"], "transitive") == {"C"}


def test_a_record_never_reaches_itself():
    loop = graph(item("A"), item("B"), edges=[("A", "B", "needs"), ("B", "A", "needs")])
    assert Graph(loop).reached("A", ["needs"], "transitive") == {"B"}
    self_loop = graph(item("A"), edges=[("A", "A", "needs")])
    assert Graph(self_loop).reached("A", ["needs"], "direct") == set()


def test_reached_by_picks_what_another_selection_reaches():
    g = graph(
        item("A", area="ui"),
        item("B", area="core"),
        item("C", area="core"),
        item("D", area="core"),
        edges=[("A", "B", "needs"), ("B", "C", "needs")],
    )
    from_ui = {"from": {"where": {"area": "ui"}}, "via": ["needs"], "path": "transitive"}
    assert _sel(g, {"where": {"area": "core"}, "reached_by": from_ui}) == ["B", "C"]
    from_ui["path"] = "direct"
    assert _sel(g, {"where": {"area": "core"}, "reached_by": from_ui}) == ["B"]
