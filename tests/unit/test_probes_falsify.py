"""falsify makes one assertion false with the most targeted edit the pack can express.

Every test runs through the toy pack (tests/fixtures/toy-artifact-pack/), so each
candidate edit is rendered to files and parsed back before it is judged. Each
falsify test checks that the assertion held before, that it is false on the
result, that the input graph is unchanged, and the shape of the edit chosen.
"""

from __future__ import annotations

import copy

import pytest

from rubrica.pack import load_pack
from rubrica.probes import (
    Context,
    ProbeError,
    _conjure,
    _link,
    _other_values,
    falsify,
    round_trip,
)
from rubrica.suite import verify_artifacts as va
from tests.artifact_graphs import copy_toy_pack, fact, graph, item, rec, task

SEED = {
    "schema_version": "0.1",
    "collections": {
        "run": [{"title": "Toy run"}],
        "areas": [{"name": "north"}, {"name": "south"}],
    },
}
AREAS = {"item": {"area": ["north", "south", "docs"]}}
SENTINEL = "rubrica-probe-value"


def _item(rid, kind="build", **fields):
    """An item the toy pack round-trips unchanged: its `extra` is the one its id gives it."""
    return item(rid, kind, extra=rid.startswith("x-"), **fields)


def _graph(*items, edges=()):
    return graph(*items, rec("summary", "summary"), edges=edges)


def _ctx(pack, *required, forbidden=(), vocabulary=None):
    t = task(required, forbidden, vocabulary=AREAS if vocabulary is None else vocabulary)
    return Context(target=pack.target, task=t, seed=SEED, pack=pack)


def held(g, assertion):
    return va.evaluate(va.Graph(g), assertion, "item")[0]


def _ids(g):
    return [r["id"] for r in g["records"] if r["type"] == "item"]


def _fields(g, rid):
    return next(r["fields"] for r in g["records"] if r["id"] == rid)


def _edges(g):
    return sorted((e["from"], e["to"], e["kind"]) for e in g["edges"])


def _score(g, ctx):
    return va.score_graph(g, ctx.target, ctx.task)["score"]


def _falsify(g, assertion, ctx):
    """falsify, with the checks every test makes of it."""
    assert held(g, assertion)
    before = copy.deepcopy(g)
    out = falsify(g, assertion, ctx)
    assert g == before
    assert not held(out, assertion)
    assert va.check(out, ctx.target, ctx.task) == []
    return out


def _reach(src, to, via=("needs",), path="direct", fq="every", tq="some", aid="r1"):
    return fact(
        aid,
        kind="reach",
        to=to,
        via=list(via),
        path=path,
        from_quantifier=fq,
        to_quantifier=tq,
        **{"from": src},
    )


BUILD = {"where": {"kind": "build"}}
STUDY = {"where": {"kind": "study"}}


# --- count --------------------------------------------------------------------


def test_count_removes_one_value_rather_than_the_record(toy_pack):
    """The eb-001 shape: dropping i2 would fail the second fact as well."""
    g = _graph(
        _item("i1", tags=["h1"]),
        _item("i2", tags=["h2", "h3"]),
        edges=[("i2", "i1", "needs")],
    )
    h3 = fact("r3", kind="count", select={"has": {"tags": ["h3"]}})
    h2 = fact("r2", kind="count", select={"has": {"tags": ["h2"]}})
    ctx = _ctx(toy_pack, h3, h2)
    out = _falsify(g, h3, ctx)
    assert _ids(out) == ["i1", "i2"]
    assert _fields(out, "i2")["tags"] == ["h2"]
    assert _edges(out) == [("i2", "i1", "needs")]
    assert held(out, h2)


def test_count_drops_when_dropping_scores_higher(toy_pack):
    """The eb-014 shape. Making i1 a build puts it in B's `to`, which i3 does not reach."""
    g = _graph(
        _item("i1", "study"),
        _item("i2", "build"),
        _item("i3", "build", area="docs"),
        edges=[("i3", "i2", "needs")],
    )
    a = fact("r6", kind="count", select=STUDY)
    b = _reach(
        {"where": {"area": "docs"}},
        {"where": {"kind": "build"}, "not_where": {"area": "docs"}},
        tq="all",
        aid="r11",
    )
    ctx = _ctx(toy_pack, a, b)
    assert held(g, b)
    changed = copy.deepcopy(g)
    _fields(changed, "i1")["kind"] = "build"
    assert _score(round_trip(changed, ctx), ctx) == 0.0
    out = _falsify(g, a, ctx)
    assert _ids(out) == ["i2", "i3"]
    assert held(out, b)
    assert _score(out, ctx) == 0.5


def test_count_cuts_only_the_edge_into_a_record_reached_by(toy_pack):
    """Changing i2's area or dropping it fails r2, so the one edge that reaches it is cut."""
    g = _graph(
        _item("i1", "study"),
        _item("i2", area="docs"),
        _item("i3"),
        edges=[("i1", "i2", "needs"), ("i1", "i3", "needs")],
    )
    reached = {"from": STUDY, "via": ["needs"], "path": "direct"}
    a = fact("r1", kind="count", select={"where": {"area": "docs"}, "reached_by": reached})
    b = fact("r2", kind="count", select={"where": {"area": "docs"}})
    out = _falsify(g, a, _ctx(toy_pack, a, b))
    assert _ids(out) == ["i1", "i2", "i3"]
    assert _edges(out) == [("i1", "i3", "needs")]
    assert held(out, b)


def test_a_record_selected_again_after_its_deselection_is_a_probe_error(toy_pack):
    """Deselecting i2 makes it a study, which reaches i3 and selects it again.

    i3 goes first: cutting i1 -> i3 keeps "two builds", so it beats every other
    edit. Then i2's change to study ties the cut into i2 at 0.5 and, being
    earlier, wins; as a study, i2 reaches i3 through i2 -> i3.
    """
    g = _graph(
        _item("i1", "study"),
        _item("i2"),
        _item("i3"),
        edges=[("i1", "i2", "needs"), ("i1", "i3", "needs"), ("i2", "i3", "needs")],
    )
    reached = {"from": STUDY, "via": ["needs"], "path": "direct"}
    a = fact("r1", kind="count", select={**BUILD, "reached_by": reached})
    two_builds = fact("r2", kind="count", select=BUILD, min=2)
    ctx = _ctx(toy_pack, a, two_builds)
    assert held(g, a)
    before = copy.deepcopy(g)
    with pytest.raises(ProbeError, match="i3 is selected again after it was deselected"):
        falsify(g, a, ctx)
    assert g == before


def test_a_candidate_the_parse_undoes_is_skipped(toy_pack):
    """`extra` comes from the id, so changing it comes back unchanged; only the drop is left."""
    g = _graph(_item("i1"), _item("x-i2"))
    a = fact("r7", kind="count", select={"where": {"extra": True}})
    ctx = _ctx(toy_pack, a)
    out = _falsify(g, a, ctx)
    assert _ids(out) == ["i1"]
    assert _fields(out, "i1") == _fields(g, "i1")


def _edited_pack(tmp_path, name, old, new):
    """A loaded copy of the toy pack with `old` replaced by `new` in its file `name`."""
    root = copy_toy_pack(tmp_path / "pack")
    path = root / name
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")
    return load_pack(root)


def test_round_trip_leaves_its_input_unchanged_when_render_changes_it(tmp_path):
    """Most probes are built from a reference's round trip, so a render must not edit the reference.

    This copy's renderer writes its files, then deletes a key, appends to a
    list field and removes every edge of the graph it was given.
    """
    old = "    return files\n"
    new = (
        '    for record in graph["records"]:\n'
        '        record["fields"].pop("area", None)\n'
        '        record["fields"].setdefault("tags", []).append("rendered")\n'
        '    graph["edges"].clear()\n' + old
    )
    pack = _edited_pack(tmp_path, "render_output.py", old, new)
    g = _graph(
        _item("i1", area="north", tags=["a"]),
        _item("i2", area="south"),
        edges=[("i1", "i2", "needs")],
    )
    before = copy.deepcopy(g)
    back = round_trip(g, _ctx(pack))
    assert g == before
    assert _fields(back, "i1")["area"] == "north"
    assert _edges(back) == [("i1", "i2", "needs")]


def test_a_candidate_the_verifier_cannot_read_is_skipped(tmp_path):
    """A parse with a problem whose rule the target does not price cannot be scored: it is skipped.

    This copy's parser reports such a problem for a study, so setting i1's kind
    to study, the first candidate, is skipped and the sentinel is the next one.
    """
    line = '            fields["extra"] = rid.startswith("x-")\n'
    unpriced = (
        '            if fields.get("kind") == "study":\n'
        '                problems.append(_problem("unpriced", rid, "a study"))\n'
    )
    pack = _edited_pack(tmp_path, "parse_output.py", line, line + unpriced)
    g = _graph(_item("i1"))
    a = fact("r1", kind="count", select=BUILD)
    ctx = _ctx(pack, a)
    changed = copy.deepcopy(g)
    _fields(changed, "i1")["kind"] = "study"
    assert va.graph_problems(round_trip(changed, ctx), pack.target) != []
    out = _falsify(g, a, ctx)
    assert _fields(out, "i1")["kind"] == SENTINEL


def test_only_unexpressible_candidates_is_a_probe_error(tmp_path):
    line = 'FIELDS = ("name", "kind", "area", "tags")'
    pack = _edited_pack(tmp_path, "render_output.py", line, 'FIELDS = ("name", "kind", "area")')
    g = _graph(_item("i1"), _item("i2"))
    a = fact("r1", kind="every", select={}, field="tags", any_of=[None])
    ctx = _ctx(pack, a, vocabulary={"item": {"tags": ["h1"]}})
    assert held(g, a)
    before = copy.deepcopy(g)
    with pytest.raises(ProbeError, match="after the round trip through the pack"):
        falsify(g, a, ctx)
    assert g == before


def test_count_with_min_0_adds_records_above_max(toy_pack):
    g = _graph(_item("i7"))
    a = fact("r1", kind="count", select=BUILD, min=0, max=1)
    ctx = _ctx(toy_pack, a)
    out = _falsify(g, a, ctx)
    # i8, not i2: the id is the pack's new_id, which numbers past every id in use.
    assert _ids(out) == ["i7", "i8"]
    assert _fields(out, "i8") == {"name": "i7", "kind": "build", "extra": False}


def test_count_with_min_0_and_no_max_is_a_probe_error(toy_pack):
    g = _graph(_item("i1"))
    a = fact("r1", kind="count", select=BUILD, min=0)
    with pytest.raises(ProbeError, match="a count with min 0 and no max is never false"):
        falsify(g, a, _ctx(toy_pack, a))


def test_an_assertion_already_false_comes_back_unchanged(toy_pack):
    """`every` over an empty selection is false, and it has no record to propose an edit for."""
    g = _graph(_item("i1"))
    ctx = _ctx(toy_pack)
    for a in (
        fact("r1", kind="count", select=STUDY),
        fact("r2", kind="every", select=STUDY, field="area", any_of=["north"]),
    ):
        assert not held(g, a)
        assert falsify(g, a, ctx) == round_trip(g, ctx)


# --- every --------------------------------------------------------------------


def test_every_prefers_a_vocabulary_value_to_the_sentinel(toy_pack):
    g = _graph(_item("i1", area="north"), _item("i2", "study", area="north"))
    a = fact("r1", kind="every", select={}, field="area", any_of=["north"])
    b = fact("r2", kind="count", select=STUDY)
    ctx = _ctx(toy_pack, a, b)
    out = _falsify(g, a, ctx)
    assert _fields(out, "i1")["area"] == "south"
    assert _fields(out, "i2")["area"] == "north"
    # The sentinel is in no vocabulary, so the same edit with it costs a penalty.
    sentinel = copy.deepcopy(g)
    _fields(sentinel, "i1")["area"] = SENTINEL
    assert _score(round_trip(sentinel, ctx), ctx) < _score(out, ctx)


def test_every_some_changes_every_record(toy_pack):
    g = _graph(_item("i1", area="north"), _item("i2", area="north"))
    a = fact("r1", kind="every", select={}, field="area", any_of=["north"], quantifier="some")
    ctx = _ctx(toy_pack, a)
    out = _falsify(g, a, ctx)
    assert [_fields(out, rid)["area"] for rid in _ids(out)] == ["south", "south"]


# --- reach --------------------------------------------------------------------


def _two_sources():
    return _graph(
        _item("i1", "study"),
        _item("i2"),
        _item("i3"),
        edges=[("i2", "i1", "needs"), ("i3", "i1", "needs")],
    )


def test_reach_every_cuts_one_source(toy_pack):
    g = _two_sources()
    a = _reach(BUILD, STUDY)
    out = _falsify(g, a, _ctx(toy_pack, a))
    assert _edges(out) == [("i3", "i1", "needs")]


def test_reach_some_cuts_every_source(toy_pack):
    g = _two_sources()
    a = _reach(BUILD, STUDY, fq="some")
    out = _falsify(g, a, _ctx(toy_pack, a))
    assert _edges(out) == []


def test_reach_transitive_is_cut_at_the_source(toy_pack):
    g = _graph(
        _item("i1", "study"),
        _item("i2"),
        _item("i3", area="docs"),
        edges=[("i3", "i2", "needs"), ("i2", "i1", "needs")],
    )
    a = _reach({"where": {"area": "docs"}}, STUDY, path="transitive")
    out = _falsify(g, a, _ctx(toy_pack, a))
    assert _edges(out) == [("i2", "i1", "needs")]


def test_reach_with_two_via_kinds_cuts_one_kind(toy_pack):
    """Cutting blocks would also fail r2, so the needs edge is the one cut."""
    g = _graph(
        _item("i1", "study"),
        _item("i2"),
        edges=[("i2", "i1", "needs"), ("i2", "i1", "blocks")],
    )
    a = _reach(BUILD, STUDY, via=("blocks", "needs"))
    b = _reach(BUILD, STUDY, via=("blocks",), aid="r2")
    ctx = _ctx(toy_pack, a, b)
    out = _falsify(g, a, ctx)
    assert _edges(out) == [("i2", "i1", "blocks")]
    assert held(out, b)


def test_reach_all_with_empty_to_conjures_an_unreached_record(toy_pack):
    g = _graph(_item("i1"), _item("i2"), edges=[("i2", "i1", "needs")])
    a = _reach(BUILD, STUDY, tq="all")
    out = _falsify(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2", "i3"]
    assert _fields(out, "i3")["kind"] == "study"
    assert _edges(out) == [("i2", "i1", "needs")]


def test_reach_all_whose_to_selects_only_its_source_conjures_an_unreached_record(toy_pack):
    """i1 is the one study, so `to` minus the source is empty: it holds with no edge to cut."""
    g = _graph(_item("i1", "study"), _item("i2"), edges=[("i2", "i1", "needs")])
    a = _reach(STUDY, STUDY, path="transitive", tq="all")
    out = _falsify(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2", "i3"]
    assert _fields(out, "i3")["kind"] == "study"
    assert _edges(out) == [("i2", "i1", "needs")]


def test_reach_some_whose_one_source_has_nothing_to_reach_conjures_an_unreached_record(
    toy_pack,
):
    """i1 is the one study. Under `some` it alone keeps the reach true, whatever is cut."""
    g = _graph(_item("i1", "study"), _item("i2"), edges=[("i2", "i1", "needs")])
    a = _reach({}, STUDY, path="transitive", fq="some", tq="all")
    out = _falsify(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1", "i2", "i3"]
    assert _fields(out, "i3")["kind"] == "study"
    assert _edges(out) == [("i2", "i1", "needs")]


def test_reach_keeps_its_cuts_when_no_new_to_record_can_be_made(tmp_path):
    """This copy's new_id gives an id in use, so the new study is refused, and the cut is tried.

    Measured before the new record was built through _attempts: the refusal
    ended the method, and the cut was never tried. Now the error is _best's.
    """
    pack = _edited_pack(tmp_path, "render_output.py", 'return f"{prefix}i{n}"', 'return "i1"')
    g = _graph(_item("i1", "study"), _item("i2"), edges=[("i2", "i1", "needs")])
    a = _reach(STUDY, STUDY, path="transitive", tq="all")
    with pytest.raises(ProbeError, match="^none of the 1 candidate edits has its intended effect"):
        falsify(g, a, _ctx(pack, a))


# --- differ, distinct_values, all_of -------------------------------------------


def test_differ_deselects_one_side(toy_pack):
    """Emptying `a` takes two edits and fails r2; emptying `b` takes one and keeps it."""
    g = _graph(_item("i1"), _item("i2", "study"), _item("i3"))
    a = fact("r1", kind="differ", a=BUILD, b=STUDY)
    b = fact("r2", kind="count", select=BUILD, min=2)
    ctx = _ctx(toy_pack, a, b)
    out = _falsify(g, a, ctx)
    assert [_fields(out, rid)["kind"] for rid in _ids(out)] == ["build", "build", "build"]
    assert held(out, b)


def test_distinct_values_merges_or_drops(toy_pack):
    a = fact("r1", kind="distinct_values", select={}, field="area", min=2)
    # Dropping i2 would fail "two items", so its area is merged into i1's.
    g = _graph(_item("i1", area="north"), _item("i2", area="south"))
    two = fact("r2", kind="count", select={}, min=2)
    out = _falsify(g, a, _ctx(toy_pack, a, two))
    assert [_fields(out, rid)["area"] for rid in _ids(out)] == ["north", "north"]
    # Merging would put a build among the north items, which r2 forbids, so i2 is dropped.
    g = _graph(_item("i1", "study", area="north"), _item("i2", area="south"))
    north_studies = fact(
        "r2", kind="every", select={"where": {"area": "north"}}, field="kind", any_of=["study"]
    )
    out = _falsify(g, a, _ctx(toy_pack, a, north_studies))
    assert _ids(out) == ["i1"]


def test_distinct_values_merges_all_at_once_where_one_at_a_time_cannot(toy_pack):
    """Exactly two north items is forbidden, so merging i3 alone scores 0 and the greedy
    deselection drops it instead, ending at 0. Merging i2 and i3 at once keeps three items.
    """
    g = _graph(_item("i1", area="north"), _item("i2", area="south"), _item("i3", area="docs"))
    a = fact("r1", kind="distinct_values", select={}, field="area", min=2)
    three = fact("r2", kind="count", select={}, min=3)
    two_north = fact("f1", kind="count", select={"where": {"area": "north"}}, min=2, max=2)
    ctx = _ctx(toy_pack, a, three, forbidden=[two_north])
    out = _falsify(g, a, ctx)
    assert [_fields(out, rid)["area"] for rid in _ids(out)] == ["north", "north", "north"]
    assert _score(out, ctx) == 0.5


def test_distinct_values_with_min_1_leaves_records_without_a_value(toy_pack):
    """i2 has no area, so it adds no value, and an edit to it would falsify nothing."""
    g = _graph(_item("i1", area="north"), _item("i2"), _item("i3", area="south"))
    a = fact("r1", kind="distinct_values", select={}, field="area", min=1)
    three = fact("r2", kind="count", select={}, min=3)
    out = _falsify(g, a, _ctx(toy_pack, a, three))
    assert _ids(out) == ["i1", "i2", "i3"]
    assert [_fields(out, rid).get("area") for rid in _ids(out)] == [None, None, None]
    assert _fields(out, "i2") == _fields(g, "i2")


def test_distinct_values_on_an_id_derived_field_drops(toy_pack):
    """The eb-014 r7 shape: setting `extra` is undone by the parse, so only the drop is left."""
    g = _graph(_item("i1"), _item("x-i2"))
    a = fact("r7", kind="distinct_values", select={}, field="extra", min=2)
    out = _falsify(g, a, _ctx(toy_pack, a))
    assert _ids(out) == ["i1"]


def test_all_of_falsifies_the_cheapest_part(toy_pack):
    """Falsifying the study part also fails r2; falsifying the docs part fails r1 alone."""
    g = _graph(_item("i1", "study"), _item("i2", area="docs"))
    a = fact(
        "r1",
        kind="all_of",
        of=[
            {"kind": "count", "select": STUDY},
            {"kind": "count", "select": {"where": {"area": "docs"}}},
        ],
    )
    b = fact("r2", kind="count", select=STUDY)
    ctx = _ctx(toy_pack, a, b)
    out = _falsify(g, a, ctx)
    assert _fields(out, "i1")["kind"] == "study"
    assert _fields(out, "i2")["area"] == "north"
    assert held(out, b)


# --- the edits ------------------------------------------------------------------


def test_link_refuses_a_cycle(toy_pack):
    g = _graph(
        _item("i1"), _item("i2"), _item("i3"), edges=[("i3", "i2", "needs"), ("i2", "i1", "needs")]
    )
    ctx = _ctx(toy_pack)
    before = copy.deepcopy(g)
    assert _link(g, "i1", "i3", "needs", ctx) is False
    assert _link(g, "i1", "i1", "needs", ctx) is False
    assert g == before
    assert _link(g, "i3", "i1", "needs", ctx) is True
    assert ("i3", "i1", "needs") in _edges(g)


def test_link_refuses_an_edge_that_exists(toy_pack):
    g = _graph(_item("i1"), _item("i2"), edges=[("i2", "i1", "blocks")])
    before = copy.deepcopy(g)
    assert _link(g, "i2", "i1", "blocks", _ctx(toy_pack)) is False
    assert g == before


def test_link_replaces_a_single_valued_edge(toy_pack):
    g = _graph(
        _item("i1"),
        _item("i2"),
        _item("i3"),
        edges=[("i1", "i2", "blocks"), ("i1", "i2", "needs")],
    )
    ctx = _ctx(toy_pack)
    assert _link(g, "i1", "i3", "blocks", ctx) is True
    assert _edges(g) == [("i1", "i2", "needs"), ("i1", "i3", "blocks")]
    # needs is not single-valued, so a second one is added beside the first.
    assert _link(g, "i1", "i3", "needs", ctx) is True
    assert _edges(g) == [("i1", "i2", "needs"), ("i1", "i3", "blocks"), ("i1", "i3", "needs")]


def test_conjure_honours_not_where_and_reached_by(toy_pack):
    g = _graph(_item("i1", area="north"), _item("i2", "study"))
    selector = {
        "where": {"kind": "build"},
        "not_where": {"area": "north"},
        "reached_by": {"from": STUDY, "via": ["needs"], "path": "direct"},
    }
    ctx = _ctx(toy_pack)
    rid = _conjure(g, selector, ctx)
    assert rid == "i3"
    new = next(r for r in g["records"] if r["id"] == rid)
    assert new["file"] == ""
    assert new["fields"] == {"name": "i1", "kind": "build", "area": "south", "extra": False}
    assert _edges(g) == [("i2", "i3", "needs")]
    assert va.select(va.Graph(g), selector, "item") == ["i3"]


def test_conjure_makes_a_source_when_from_selects_nothing(toy_pack):
    g = _graph(_item("i1"))
    selector = {"reached_by": {"from": STUDY, "via": ["needs"], "path": "direct"}}
    rid = _conjure(g, selector, _ctx(toy_pack))
    assert rid == "i3"
    assert _ids(g) == ["i1", "i2", "i3"]
    assert _fields(g, "i2")["kind"] == "study"
    assert _edges(g) == [("i2", "i3", "needs")]


def test_conjure_refuses_an_id_already_in_use(tmp_path):
    """Two records with one id would render as one file, and the selector would still pick it."""
    pack = _edited_pack(tmp_path, "render_output.py", 'return f"{prefix}i{n}"', 'return "i1"')
    g = _graph(_item("i1"))
    with pytest.raises(ProbeError, match="'i1', an id the graph already has"):
        _conjure(g, BUILD, _ctx(pack))


def test_conjure_with_no_record_to_copy_is_a_probe_error(toy_pack):
    g = graph(_item("i1"))
    with pytest.raises(ProbeError, match="no summary record"):
        _conjure(g, {"type": "summary"}, _ctx(toy_pack))


def test_a_grounded_literal_is_unwrapped(toy_pack):
    north = {"value": "north", "seed": "/areas/0/name"}
    g = _graph(_item("i1", area="north"))
    a = fact("r1", kind="count", select={"where": {"area": north}})
    ctx = _ctx(toy_pack, a)
    # Left wrapped, "north" would not be excluded: setting it changes nothing, and
    # the sentinel would be chosen.
    out = _falsify(g, a, ctx)
    assert _fields(out, "i1")["area"] == "south"
    grown = copy.deepcopy(g)
    rid = _conjure(grown, {"where": {"area": north}}, ctx)
    assert _fields(grown, rid)["area"] == "north"


def test_other_values_take_one_value_from_each_source(toy_pack):
    ctx = _ctx(toy_pack)
    assert _other_values("item", "area", ["north"], ctx) == ["south", SENTINEL]
    assert _other_values("item", "kind", ["build"], ctx) == ["study", SENTINEL]
    # The made-up value is never one of `excluded`: with the sentinel there, the next one comes.
    every_area = ["north", "south", "docs", SENTINEL]
    assert _other_values("item", "area", every_area, ctx) == [f"{SENTINEL}-1"]
    # A value two sources both offer is offered once.
    target = copy.deepcopy(toy_pack.target)
    target["artifact_types"]["item"]["enums"]["area"] = ["south", "west"]
    both = Context(target=target, task=ctx.task, seed=SEED, pack=toy_pack)
    assert _other_values("item", "area", ["north"], both) == ["south", SENTINEL]


def test_other_values_make_up_a_value_in_the_shape_of_the_values_present(toy_pack):
    """The made-up value follows _distinct's rule, over the excluded values and the graph's.

    A number past the largest when they are all numbers, an int when the
    largest is an int, and a list of one item for a field in list_fields.
    It is none of the values present, so a string that a record carries is
    skipped for the next one. Measured before: it was always the string
    rubrica-probe-value, so a render that converts a numeric field raised on
    it, and for a list field a bare string replaced the list.
    """
    ctx = _ctx(toy_pack, vocabulary={})
    sizes = _graph(_item("i1", size=1), _item("i2", size=7))
    made = _other_values("item", "size", [1, 2], ctx, sizes)
    assert made == [8]
    assert type(made[0]) is int
    assert _other_values("item", "size", [2.5], ctx, _graph(_item("i1", size=1))) == [3.5]
    # An int past every float, added exactly: a float of it would overflow.
    big = 10**400
    assert _other_values("item", "size", [big, 1.5], ctx, sizes) == [big + 1]
    tags = _graph(_item("i1", tags=["x"]), _item("i2", tags=["y"]))
    assert _other_values("item", "tags", ["x"], ctx, tags) == [[SENTINEL]]
    numbered = _graph(_item("i1", tags=[1]), _item("i2", tags=[2, 5]))
    assert _other_values("item", "tags", [[1]], ctx, numbered) == [[6]]
    # A vocabulary value for a list field is offered as a list of one item too.
    words = _ctx(toy_pack, vocabulary={"item": {"tags": ["x", "z"]}})
    assert _other_values("item", "tags", [["x"]], words, tags) == [["z"], [SENTINEL]]
    taken = _graph(_item("i1", area=SENTINEL))
    assert _other_values("item", "area", ["north"], ctx, taken) == [f"{SENTINEL}-1"]


def test_every_over_a_list_field_writes_a_list(tmp_path):
    """This pack's render joins a list field's items and never wraps a bare value, as many do.

    Measured before: the edit wrote the bare string rubrica-probe-value, the
    render joined its letters, and the parse read back a list of letters.
    """
    old = "            values = value if isinstance(value, list) else [value]\n"
    pack = _edited_pack(tmp_path, "render_output.py", old, "            values = value\n")
    g = _graph(_item("i1", tags=["x"]), _item("i2", tags=["x"]))
    a = fact("r1", kind="every", select={}, field="tags", any_of=[["x"]])
    out = _falsify(g, a, _ctx(pack, a, vocabulary={}))
    assert _fields(out, "i1")["tags"] == [SENTINEL]
    assert _fields(out, "i2")["tags"] == ["x"]


def test_falsify_is_deterministic(toy_pack):
    g = _graph(
        _item("i1", "study"),
        _item("i2", "build"),
        _item("i3", "build", area="docs"),
        edges=[("i3", "i2", "needs")],
    )
    a = fact("r6", kind="count", select=STUDY)
    b = fact("r1", kind="every", select={}, field="area", any_of=["docs", None])
    ctx = _ctx(toy_pack, a, b)
    for assertion in (a, b):
        assert falsify(g, assertion, ctx) == falsify(g, assertion, ctx)
