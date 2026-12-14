"""satisfy makes one assertion true, and mute keeps one stripped main record.

Every test runs through the toy pack (tests/fixtures/toy-artifact-pack/), so
each result is the parse of rendered files. Each satisfy test checks that the
assertion was false before, that it holds on the result, that the input graph
is unchanged, and the shape of the edit. The helpers come from the falsify
tests, so both files build graphs and tasks the same way.
"""

from __future__ import annotations

import copy
import dataclasses

import pytest

from rubrica.probes import Context, ProbeError, _distinct, mute, round_trip, satisfy
from rubrica.suite import verify_artifacts as va
from tests.artifact_graphs import fact, rec
from tests.unit.test_probes_falsify import (
    BUILD,
    SEED,
    SENTINEL,
    STUDY,
    _ctx,
    _edges,
    _edited_pack,
    _fields,
    _graph,
    _ids,
    _item,
    _reach,
    held,
)

DOCS = {"where": {"area": "docs"}}


def _satisfy(g, assertion, ctx):
    """satisfy, with the checks every test makes of it."""
    assert not held(g, assertion)
    before = copy.deepcopy(g)
    out = satisfy(g, assertion, ctx)
    assert g == before
    assert held(out, assertion)
    assert va.check(out, ctx.target, ctx.task) == []
    return out


def _refused(g, assertion, ctx, match):
    """satisfy raises a ProbeError that matches `match`, and leaves `g` unchanged."""
    before = copy.deepcopy(g)
    with pytest.raises(ProbeError, match=match):
        satisfy(g, assertion, ctx)
    assert g == before


def test_an_assertion_that_holds_comes_back_as_its_round_trip(toy_pack):
    """i2 holds it. The every method would also set i1's area, so nothing is edited here."""
    g = _graph(_item("i1", area="north"), _item("i2", area="south"))
    a = fact("f1", kind="every", select={}, field="area", any_of=["south"], quantifier="some")
    ctx = _ctx(toy_pack, a)
    assert held(g, a)
    assert satisfy(g, a, ctx) == round_trip(g, ctx)


# --- count --------------------------------------------------------------------


def test_count_conjures_up_to_min(toy_pack):
    g = _graph(_item("i1", area="north"))
    a = fact("f1", kind="count", select=STUDY, min=2)
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2", "i3"]
    # A new record copies the first item's fields and takes the selector's values.
    assert _fields(out, "i3") == {"name": "i1", "kind": "study", "area": "north", "extra": False}
    assert _fields(out, "i1") == _fields(g, "i1")


def test_count_deselects_down_to_max(toy_pack):
    """Greedy, from the end: i3 and then i2 become studies, since that ties with the drop."""
    g = _graph(_item("i1"), _item("i2"), _item("i3"))
    a = fact("f1", kind="count", select=BUILD, max=1)
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert [_fields(out, rid)["kind"] for rid in _ids(out)] == ["build", "study", "study"]


# --- every --------------------------------------------------------------------


def test_every_conjures_when_empty_then_sets_the_first_allowed_value(toy_pack):
    g = _graph(_item("i1", area="north"))
    a = fact("f1", kind="every", select=STUDY, field="area", any_of=["south", "docs"])
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2"]
    assert _fields(out, "i2") == {"name": "i1", "kind": "study", "area": "south", "extra": False}
    assert _fields(out, "i1") == _fields(g, "i1")


def test_every_sets_every_record_or_only_the_first(toy_pack):
    g = _graph(_item("i1", area="north"), _item("i2", area="north"))
    every = fact("f1", kind="every", select={}, field="area", any_of=["docs"])
    some = fact("f2", kind="every", select={}, field="area", any_of=["docs"], quantifier="some")
    out = _satisfy(g, every, _ctx(toy_pack, every))
    assert [_fields(out, rid)["area"] for rid in _ids(out)] == ["docs", "docs"]
    out = _satisfy(g, some, _ctx(toy_pack, some))
    assert [_fields(out, rid)["area"] for rid in _ids(out)] == ["docs", "north"]


def test_every_sets_the_first_value_that_is_not_null(toy_pack):
    """A null in a required field costs validity, so fabricate could pass for the wrong reason."""
    g = _graph(_item("i1", area="north"))
    a = fact("f1", kind="every", select={}, field="area", any_of=[None, "docs"])
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _fields(out, "i1")["area"] == "docs"


def test_every_sets_null_when_any_of_is_only_null(toy_pack):
    g = _graph(_item("i1", area="north"))
    a = fact("f1", kind="every", select={}, field="area", any_of=[None])
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert "area" not in _fields(out, "i1")


# --- reach --------------------------------------------------------------------


def test_reach_at_least_conjures_missing_targets(toy_pack):
    """Every source needs two studies and there is one, so i4 is made and both link to both."""
    g = _graph(_item("i1"), _item("i2"), _item("i3", "study"))
    a = _reach(BUILD, STUDY, tq={"at_least": 2}, aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2", "i3", "i4"]
    assert _fields(out, "i4")["kind"] == "study"
    assert _edges(out) == [
        ("i1", "i3", "needs"),
        ("i1", "i4", "needs"),
        ("i2", "i3", "needs"),
        ("i2", "i4", "needs"),
    ]


def test_reach_conjures_from_and_to_when_they_are_empty(toy_pack):
    g = _graph(_item("i1"))
    a = _reach(DOCS, STUDY, aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2", "i3"]
    assert _fields(out, "i2")["area"] == "docs"
    assert _fields(out, "i3")["kind"] == "study"
    assert _edges(out) == [("i2", "i3", "needs")]


def test_reach_all_links_every_target(toy_pack):
    """`to` is every item, i1 included. A record never reaches itself, so i1 needs two."""
    g = _graph(_item("i1", area="docs"), _item("i2"), _item("i3"))
    a = _reach(DOCS, {}, tq="all", aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _edges(out) == [("i1", "i2", "needs"), ("i1", "i3", "needs")]


def test_reach_all_links_no_target_it_already_reaches(toy_pack):
    """i1 reaches i2 through i4 already, so only i3 is linked."""
    g = _graph(
        _item("i1", area="docs"),
        _item("i2", "study"),
        _item("i3", "study"),
        _item("i4"),
        edges=[("i1", "i4", "needs"), ("i4", "i2", "needs")],
    )
    a = _reach(DOCS, STUDY, path="transitive", tq="all", aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _edges(out) == [("i1", "i3", "needs"), ("i1", "i4", "needs"), ("i4", "i2", "needs")]


def test_reach_skips_a_target_that_would_make_a_cycle(toy_pack):
    g = _graph(
        _item("i1"), _item("i2", "study"), _item("i3", "study"), edges=[("i2", "i1", "needs")]
    )
    a = _reach(BUILD, STUDY, aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _edges(out) == [("i1", "i3", "needs"), ("i2", "i1", "needs")]


def test_reach_adds_no_edge_to_a_target_it_skips(toy_pack):
    """i1 -> i2 blocks is accepted, but i1 -> i2 needs makes a cycle, so i2 gets neither.

    blocks is made a kind with many edges here. Else i1 -> i3 blocks would
    replace a left-over i1 -> i2 blocks, and the test could not see it.
    """
    pack = dataclasses.replace(toy_pack, single_valued_edges=frozenset())
    g = _graph(
        _item("i1"), _item("i2", "study"), _item("i3", "study"), edges=[("i2", "i1", "needs")]
    )
    a = _reach(BUILD, STUDY, via=("blocks", "needs"), aid="f1")
    out = _satisfy(g, a, _ctx(pack, a))
    assert _edges(out) == [("i1", "i3", "blocks"), ("i1", "i3", "needs"), ("i2", "i1", "needs")]


def test_reach_through_two_kinds_adds_only_the_missing_edge(toy_pack):
    """i1 -> i2 needs exists already, so only the blocks edge is added."""
    g = _graph(_item("i1"), _item("i2", "study"), edges=[("i1", "i2", "needs")])
    a = _reach(BUILD, STUDY, via=("needs", "blocks"), aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _edges(out) == [("i1", "i2", "blocks"), ("i1", "i2", "needs")]


def test_reach_some_tries_the_next_source(toy_pack):
    """The eb-014 shape: both extra items need i1, so every link from i1 makes a cycle."""
    g = _graph(
        _item("i1"),
        _item("i2"),
        _item("x-i5"),
        _item("x-i6"),
        edges=[("x-i5", "i1", "needs"), ("x-i6", "i1", "needs")],
    )
    a = _reach({"where": {"extra": False}}, {"where": {"extra": True}}, fq="some", aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, forbidden=[a]))
    assert _edges(out) == [
        ("i2", "x-i5", "needs"),
        ("x-i5", "i1", "needs"),
        ("x-i6", "i1", "needs"),
    ]


def test_reach_some_tries_the_next_source_when_the_round_trip_loses_the_edge(tmp_path):
    """This copy's renderer writes no edge of i1's, so i1's link is accepted but lost."""
    line = (
        "    lines += [f\"{kind}: {', '.join(linked[kind])}\" for kind in EDGES if linked[kind]]\n"
    )
    pack = _edited_pack(
        tmp_path, "render_output.py", line, '    if record["id"] != "i1":\n    ' + line
    )
    g = _graph(_item("i1"), _item("i2"), _item("i3", "study"))
    a = _reach(BUILD, STUDY, fq="some", aid="f1")
    out = _satisfy(g, a, _ctx(pack, a))
    assert _edges(out) == [("i2", "i3", "needs")]


def test_reach_where_every_edge_makes_a_cycle_is_a_probe_error(toy_pack):
    """Under `all`, a new target is one more record to reach, so none is made, and it fails."""
    g = _graph(_item("i1"), _item("i2", "study"), edges=[("i2", "i1", "needs")])
    some = _reach(BUILD, STUDY, fq="some", tq="all", aid="f1")
    _refused(g, some, _ctx(toy_pack, some), "^every edge that would satisfy it makes a cycle$")
    # Under `every`, the first source that cannot get its targets is named.
    every = _reach(BUILD, STUDY, tq="all", aid="f1")
    _refused(g, every, _ctx(toy_pack, every), "^i1 reaches 0 of the 1 records of `to` it needs")


def test_reach_conjures_a_new_target_when_every_link_makes_a_cycle(toy_pack):
    """The A2 shape: two forbidden reach assertions in opposite directions, satisfied in turn.

    The first adds i2 -> i1. Then i1 -> i2 makes a cycle, so a new south item, i3, is made.
    It has no edge of its own, so i1 -> i3 makes none.
    """
    north, south = {"where": {"area": ["north"]}}, {"where": {"area": ["south"]}}
    g = _graph(_item("i1", area="north"), _item("i2", area="south"))
    f1 = _reach(south, north, fq="some", aid="f1")
    f2 = _reach(north, south, fq="some", aid="f2")
    ctx = _ctx(toy_pack, forbidden=[f1, f2])
    first = _satisfy(g, f1, ctx)
    second = _satisfy(first, f2, ctx)
    assert held(second, f1)
    assert _ids(second) == ["i1", "i2", "i3"]
    assert [r for r in second["records"] if r["id"] != "i3"] == first["records"]
    assert va.select(va.Graph(second), south, "item") == ["i2", "i3"]
    assert _edges(second) == [("i1", "i3", "needs"), ("i2", "i1", "needs")]
    assert va.find_cycle(va.Graph(second), ["needs"]) is None
    assert va.graph_problems(second, toy_pack.target) == []


def test_reach_every_links_every_source_to_one_new_target(toy_pack):
    """i3 needs both builds, so each link from a build to i3 makes a cycle.

    One new study serves both builds.
    """
    g = _graph(
        _item("i1"),
        _item("i2"),
        _item("i3", "study"),
        edges=[("i3", "i1", "needs"), ("i3", "i2", "needs")],
    )
    a = _reach(BUILD, STUDY, aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2", "i3", "i4"]
    assert _edges(out) == [
        ("i1", "i4", "needs"),
        ("i2", "i4", "needs"),
        ("i3", "i1", "needs"),
        ("i3", "i2", "needs"),
    ]


def test_reach_at_least_conjures_only_the_shortfall(toy_pack):
    """i1 can link to i2 but not to i3, so it is one target short, and one new study is made."""
    g = _graph(
        _item("i1"), _item("i2", "study"), _item("i3", "study"), edges=[("i3", "i1", "needs")]
    )
    a = _reach(BUILD, STUDY, tq={"at_least": 2}, aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2", "i3", "i4"]
    assert _edges(out) == [("i1", "i2", "needs"), ("i1", "i4", "needs"), ("i3", "i1", "needs")]


def test_reach_keeps_the_cycle_error_when_no_new_target_can_be_made(tmp_path):
    """This copy's new_id gives an id in use, so no new target can be made."""
    pack = _edited_pack(tmp_path, "render_output.py", 'return f"{prefix}i{n}"', 'return "i1"')
    g = _graph(_item("i1"), _item("i2", "study"), edges=[("i2", "i1", "needs")])
    a = _reach(BUILD, STUDY, fq="some", aid="f1")
    _refused(g, a, _ctx(pack, a), "^every edge that would satisfy it makes a cycle$")


def test_reach_names_the_sources_a_new_target_did_not_help(tmp_path):
    """This copy's parser reports an unpriced problem for a `needs` edge of i1 or of i2.

    i1's link to i3 comes back with that problem, and i2's makes a cycle. With a new
    study, i4, i2's link comes back with the problem too, so both are named, in order.
    """
    line = '            fields["extra"] = rid.startswith("x-")\n'
    unpriced = (
        '            if rid in ("i1", "i2") and lines.get("needs"):\n'
        '                problems.append(_problem("unpriced", rid, "a need"))\n'
    )
    pack = _edited_pack(tmp_path, "parse_output.py", line, line + unpriced)
    g = _graph(_item("i1"), _item("i2"), _item("i3", "study"), edges=[("i3", "i2", "needs")])
    a = _reach(BUILD, STUDY, fq="some", aid="f1")
    unread = (
        "the pack's round trip of the graph is not one the verifier reads: "
        "problems[0]: the target sets no penalty for the 'unpriced' rule"
    )
    before = copy.deepcopy(g)
    with pytest.raises(ProbeError) as raised:
        satisfy(g, a, _ctx(pack, a))
    assert g == before
    assert str(raised.value) == (
        f"every edge that would satisfy it makes a cycle; i1: {unread}; i2: {unread}"
    )


def test_reach_some_names_a_source_whose_round_trip_the_verifier_cannot_read(tmp_path):
    """i1's link comes back with a problem the target sets no penalty for; i2's makes a cycle.

    Only i1 failed for a reason other than a cycle, so only i1 is named, with its problems.
    Under `all` no new target is made, so i2 stays short and is not named.
    """
    line = '            fields["extra"] = rid.startswith("x-")\n'
    unpriced = (
        '            if rid == "i1" and lines.get("needs"):\n'
        '                problems.append(_problem("unpriced", rid, "i1 needs an item"))\n'
    )
    pack = _edited_pack(tmp_path, "parse_output.py", line, line + unpriced)
    g = _graph(_item("i1"), _item("i2"), _item("i3", "study"), edges=[("i3", "i2", "needs")])
    a = _reach(BUILD, STUDY, fq="some", tq="all", aid="f1")
    before = copy.deepcopy(g)
    with pytest.raises(ProbeError) as raised:
        satisfy(g, a, _ctx(pack, a))
    assert g == before
    message = str(raised.value)
    assert message.startswith("every edge that would satisfy it makes a cycle; i1: ")
    assert "the target sets no penalty for the 'unpriced' rule" in message
    assert "i2" not in message


def test_reach_through_a_single_valued_kind_replaces_the_edge(toy_pack):
    g = _graph(
        _item("i1", area="docs"), _item("i2", "study"), _item("i3"), edges=[("i1", "i3", "blocks")]
    )
    a = _reach(DOCS, STUDY, via=("blocks",), aid="f1")
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _edges(out) == [("i1", "i2", "blocks")]


# --- distinct_values, differ, all_of ------------------------------------------


def test_distinct_values_assigns_vocabulary_values(toy_pack):
    g = _graph(_item("i1", area="south"))
    a = fact("f1", kind="distinct_values", select={}, field="area", min=3)
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert [_fields(out, rid)["area"] for rid in _ids(out)] == ["north", "south", "docs"]
    # Past the vocabulary come the enum's values; a value both offer is used once.
    target = copy.deepcopy(toy_pack.target)
    target["artifact_types"]["item"]["enums"]["area"] = ["south", "west"]
    b = fact("f1", kind="distinct_values", select={}, field="area", min=4)
    ctx = Context(target=target, task=_ctx(toy_pack, b).task, seed=SEED, pack=toy_pack)
    out = _satisfy(g, b, ctx)
    assert [_fields(out, rid)["area"] for rid in _ids(out)] == ["north", "south", "docs", "west"]


def test_distinct_values_takes_the_graph_s_own_values_after_the_listed_ones(toy_pack):
    """The vocabulary lists one area, docs, so the second one is south, the study i2's area.

    The selection is the builds i1 and i3, and neither has an area. The graph's
    values come from every item, not only the selected ones, so i2's south is
    used and no value is made up.
    """
    g = _graph(_item("i1"), _item("i2", "study", area="south"), _item("i3"))
    a = fact("f1", kind="distinct_values", select=BUILD, field="area", min=2)
    out = _satisfy(g, a, _ctx(toy_pack, a, vocabulary={"item": {"area": ["docs"]}}))
    assert [_fields(out, rid).get("area") for rid in _ids(out)] == ["docs", "south", "south"]


def test_distinct_values_makes_up_values_past_the_listed_and_the_graph_s_own(toy_pack):
    """A null is no value to the verifier, so the vocabulary's null is not offered.

    The listed north and i1's own area are two values, and the third is made
    up. i1's area is the first made-up value, so that one is not given twice.
    """
    g = _graph(_item("i1", area=f"{SENTINEL}-1"))
    a = fact("f1", kind="distinct_values", select={}, field="area", min=3)
    ctx = _ctx(toy_pack, a, vocabulary={"item": {"area": [None, "north"]}})
    out = _satisfy(g, a, ctx)
    areas = [_fields(out, rid)["area"] for rid in _ids(out)]
    assert areas == ["north", f"{SENTINEL}-1", f"{SENTINEL}-2"]


def test_distinct_values_makes_up_numbers_past_the_largest_for_a_field_of_numbers(toy_pack):
    """A made-up value takes the shape of the values present, so a render that converts it can.

    The largest value gives the type: an int past an int, a float past a
    float. Measured before: the made-up values were always strings,
    rubrica-probe-value-1 and on, so a render that converts a numeric field
    raised on them. A field whose values are not all numbers still gets
    strings, and a boolean is not a number.
    """
    ctx = _ctx(toy_pack)
    ints = _graph(_item("i1", size=1), _item("i2", size=7), _item("i3"))
    made = _distinct(ints, "item", "size", 4, ctx)
    assert made == [1, 7, 8, 9]
    assert [type(v) for v in made] == [int] * 4
    floats = _graph(_item("i1", size=2), _item("i2", size=2.5))
    made = _distinct(floats, "item", "size", 3, ctx)
    assert made == [2, 2.5, 3.5]
    assert type(made[2]) is float
    # The largest decides: an int stays an int, added exactly, even past every float.
    big = 10**400
    huge = _graph(_item("i1", size=big), _item("i2", size=1.5))
    made = _distinct(huge, "item", "size", 3, ctx)
    assert made == [big, 1.5, big + 1]
    assert type(made[2]) is int
    assert (
        _distinct(_graph(_item("i1", size=1.5), _item("i2", size=2)), "item", "size", 3, ctx)[2]
        == 3
    )
    flags = _graph(_item("i1", flag=True), _item("i2", flag=0))
    assert _distinct(flags, "item", "flag", 3, ctx) == [True, 0, f"{SENTINEL}-1"]


def test_distinct_values_makes_up_a_one_item_list_for_a_list_field(toy_pack):
    """tags is in the toy target's list_fields, so a made-up value for it is a list.

    Its one item follows the rule for the items present: a number past the
    largest when they are all numbers, else a string. Measured before: a bare
    string, which replaced the list in the record.
    """
    ctx = _ctx(toy_pack)
    words = _graph(_item("i1", tags=["a"]), _item("i2", tags=["b", "c"]), _item("i3"))
    assert _distinct(words, "item", "tags", 3, ctx) == [["a"], ["b", "c"], [f"{SENTINEL}-1"]]
    numbers = _graph(_item("i1", tags=[1]), _item("i2", tags=[2, 5]))
    assert _distinct(numbers, "item", "tags", 4, ctx) == [[1], [2, 5], [6], [7]]


def test_distinct_values_gives_only_values_its_own_selector_keeps(toy_pack):
    """With a `where` on the field, its own values come first, and none is made up.

    So fewer come back when the `where` lists fewer than `min`, and satisfy's
    check then says why. A vocabulary value for a list field comes as a list
    of one item. A selector that both has and lacks x keeps no value, and the
    search for one ends.
    """
    ctx = _ctx(toy_pack, vocabulary={"item": {"area": ["docs", "west"], "tags": ["x", "y"]}})
    g = _graph(_item("i1", area="west", tags=["y"]))
    north_or_south = {"where": {"area": ["north", "south"]}}
    assert _distinct(g, "item", "area", 3, ctx, north_or_south) == ["north", "south"]
    assert _distinct(g, "item", "tags", 2, ctx) == [["x"], ["y"]]
    lacks_x = {"lacks": {"tags": ["x"]}}
    assert _distinct(g, "item", "tags", 2, ctx, lacks_x) == [["y"], [f"{SENTINEL}-1"]]
    has_x = {"has": {"tags": ["x"]}}
    assert _distinct(g, "item", "tags", 2, ctx, has_x) == [["x"], ["x", f"{SENTINEL}-1"]]
    assert _distinct(g, "item", "tags", 2, ctx, {**has_x, **lacks_x}) == []


def test_differ_is_a_probe_error(toy_pack):
    g = _graph(_item("i1"))
    a = fact("f1", kind="differ", a=BUILD, b=STUDY)
    _refused(g, a, _ctx(toy_pack, a), "^no method makes a differ assertion true$")


def test_all_of_satisfies_each_part(toy_pack):
    g = _graph(_item("i1"))
    a = fact(
        "f1",
        kind="all_of",
        of=[
            {"kind": "count", "select": STUDY},
            {"kind": "every", "select": STUDY, "field": "area", "any_of": ["docs"]},
        ],
    )
    out = _satisfy(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2"]
    assert _fields(out, "i2") == {"name": "i1", "kind": "study", "area": "docs", "extra": False}


def test_satisfying_two_forbidden_assertions_in_sequence(toy_pack):
    """As fabricate does it: the second edit starts from the first one's result and keeps it."""
    g = _graph(_item("i1"), _item("i2", "study"))
    f1 = fact("f1", kind="count", select=DOCS)
    f2 = _reach(DOCS, STUDY, fq="some", aid="f2")
    ctx = _ctx(toy_pack, forbidden=[f1, f2])
    first = _satisfy(g, f1, ctx)
    second = _satisfy(first, f2, ctx)
    assert held(second, f1)
    assert second["records"] == first["records"]
    assert _edges(second) == [("i3", "i2", "needs")]


def test_satisfy_checks_after_the_round_trip(toy_pack):
    """`extra` comes from the id, so setting it is undone by the parse."""
    g = _graph(_item("i1"), _item("i2"))
    a = fact("f1", kind="every", select={}, field="extra", any_of=[True])
    _refused(g, a, _ctx(toy_pack, a), "after the round trip through the pack: i1 has extra False")


def test_a_result_the_verifier_cannot_read_is_a_probe_error(tmp_path):
    """This copy's parser reports a problem the target sets no penalty for, on every study."""
    line = '            fields["extra"] = rid.startswith("x-")\n'
    unpriced = (
        '            if fields.get("kind") == "study":\n'
        '                problems.append(_problem("unpriced", rid, "a study"))\n'
    )
    pack = _edited_pack(tmp_path, "parse_output.py", line, line + unpriced)
    g = _graph(_item("i1"))
    a = fact("f1", kind="count", select=STUDY)
    _refused(g, a, _ctx(pack, a), "no penalty for the 'unpriced' rule")


# --- mute -----------------------------------------------------------------------


def test_mute_keeps_one_main_record_with_required_fields_and_no_edges(toy_pack):
    """i2 is the first item in graph order. With `tags` required, it is kept and emptied."""
    g = _graph(
        _item("i2", "study", area="north", tags=["h1"]),
        _item("i1", area="south", tags=["h2"]),
        _item("x-i3"),
        edges=[("i2", "i1", "needs"), ("x-i3", "i2", "blocks")],
    )
    target = copy.deepcopy(toy_pack.target)
    target["artifact_types"]["item"]["required_fields"].append("tags")
    ctx = Context(target=target, task=_ctx(toy_pack).task, seed=SEED, pack=toy_pack)
    before = copy.deepcopy(g)
    out = mute(g, ctx)
    assert g == before
    assert [r["id"] for r in out["records"]] == ["i2", "summary"]
    # `extra` is not stripped: the parser derives it from the id.
    assert _fields(out, "i2") == {"name": "i2", "kind": "study", "tags": [], "extra": False}
    assert out["edges"] == []
    # An edge kept to a dropped record would come back as a dangling problem.
    assert out["problems"] == []
    assert va.graph_problems(out, target) == []


def test_mute_strips_the_summary(toy_pack):
    """The eb-003 shape: the summary type has no required field, so its note is gone."""
    g = _graph(_item("i1"))
    g["records"][-1] = rec("summary", "summary", note="below-threshold")
    summary = {"type": "summary"}
    a = fact("r1", kind="every", select=summary, field="note", any_of=["below-threshold"])
    ctx = _ctx(toy_pack, a)
    assert held(round_trip(g, ctx), a)
    out = mute(g, ctx)
    assert _fields(out, "summary") == {}
    assert not held(out, a)
