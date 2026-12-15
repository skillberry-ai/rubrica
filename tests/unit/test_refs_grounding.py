"""Every literal of an artifact task is grounded in the instance's seed or in the target pack.

A literal is a value an assertion compares a record's field with: a selector's
`where`, `not_where`, `has` and `lacks` values, and an `every` assertion's
`any_of`. Counts and weights are parameters, not literals. A grounded literal is
`{"value": v, "seed": <pointer>}`, where the pointer starts inside the seed's
`collections` and resolves to v, or `{"value": v, "schema": <field>}`, where the
field is the one the literal sits under and the pack allows v for it. check-refs
also reports a selector whose `type` is an input type, and a vocabulary value
that the seed does not hold.

These checks run only on a task that `va.task_problems` accepts, so they can
trust its shape. The run-level cases edit the toy artifact run
(tests/toy_artifact.py) at `instantiate`, where check_all is clean, so each edit
can only give its own finding.
"""

from __future__ import annotations

from typing import Any

import pytest

from rubrica.artifacts import read_json, write_json
from rubrica.cli import main
from rubrica.pack import read_pack_target
from rubrica.paths import RunPaths
from rubrica.refs import (
    _SELECTOR_KEYS,
    _artifact_task_problems,
    _grounding_problems,
    _literal_sites,
    _resolve_in_collections,
    check_all,
    check_instances,
)
from rubrica.suite import verify_artifacts as va
from tests.artifact_graphs import TOY_PACK
from tests.builders import minimal_artifact_task
from tests.toy_artifact import build_toy_artifact_run

PLAN = "scn-plan"
QUIET = "scn-quiet"
TARGET = read_pack_target(TOY_PACK)

# A literal the walker test places at every position. The walker only finds
# literals; what each one is worth is _grounding_problems' business.
G = {"value": "north", "seed": "/areas/0/name"}


def _run(tmp_path) -> RunPaths:
    run = build_toy_artifact_run(tmp_path, upto="instantiate")
    assert check_all(run) == [], "the baseline every case edits"
    return run


def _edit(path, change) -> None:
    payload = read_json(path)
    change(payload)
    write_json(path, payload)


def _edit_task(run: RunPaths, sid: str, change) -> None:
    _edit(run.artifact_task(sid), change)
    assert va.task_problems(read_json(run.artifact_task(sid)), TARGET) == [], (
        "each case edits a task the verifier still accepts, so only check-refs' own rule fires"
    )


def _rows(findings):
    return [(f.artifact, f.layer, f.pointer) for f in findings]


# -- the walker -------------------------------------------------------------------


def _count(aid, select, **body):
    return {"id": aid, "weight": 1.0, "kind": "count", "select": select, **body}


_WALKED_TASK: dict[str, Any] = minimal_artifact_task(
    vocabulary={"item": {"area": ["north"]}},
    required=[
        # Every part of a selector, a list `where` value, and field names that
        # need RFC 6901 escaping. min and max are counts, never literals.
        _count(
            "r-parts",
            {
                "where": {"area": G, "a/b": [G, G]},
                "not_where": {"a~b": G},
                "has": {"tags": [G]},
                "lacks": {"tags": [G, G]},
            },
            min=0,
            max=3,
        ),
        # any_of is read as `field` on the type of `select`.
        {
            "id": "r-every",
            "weight": 2.0,
            "kind": "every",
            "select": {"type": "summary", "where": {"note": G}},
            "field": "count",
            "any_of": [G, G],
        },
        {
            "id": "r-distinct",
            "weight": 1.0,
            "kind": "distinct_values",
            "select": {"where": {"name": G}},
            "field": "name",
            "min": 1,
        },
        # reached_by comes before where here, so its literals come first in the
        # document, and they are on the type of their own selector.
        {
            "id": "r-reach",
            "weight": 1.0,
            "kind": "reach",
            "from": {
                "reached_by": {
                    "from": {"type": "summary", "where": {"note": G}},
                    "via": ["needs"],
                    "path": "direct",
                },
                "where": {"kind": G},
            },
            "to": {"where": {"area": G}},
            "via": ["needs"],
            "path": "transitive",
            "from_quantifier": "every",
            "to_quantifier": {"at_least": 2},
        },
        {
            "id": "r-differ",
            "weight": 1.0,
            "kind": "differ",
            "a": {"where": {"kind": G}},
            "b": {"not_where": {"kind": G}},
        },
        # A list `where` value inside reached_by.from inside all_of.
        {
            "id": "r-all",
            "weight": 1.0,
            "kind": "all_of",
            "of": [
                {"kind": "count", "select": {"where": {"kind": G}}},
                {
                    "kind": "count",
                    "select": {
                        "reached_by": {
                            "from": {"where": {"area": [G, G]}},
                            "via": ["needs"],
                            "path": "direct",
                        }
                    },
                },
            ],
        },
    ],
    forbidden=[_count("f-one", {"where": {"area": G}}, min=0, max=0)],
)


def test_walker_finds_every_literal_position():
    task = _WALKED_TASK
    assert va.task_problems(task, TARGET) == []
    sites = _literal_sites(task, "item")
    assert [(s.pointer, s.rtype, s.field) for s in sites] == [
        ("/required/0/select/where/area", "item", "area"),
        ("/required/0/select/where/a~1b/0", "item", "a/b"),
        ("/required/0/select/where/a~1b/1", "item", "a/b"),
        ("/required/0/select/not_where/a~0b", "item", "a~b"),
        ("/required/0/select/has/tags/0", "item", "tags"),
        ("/required/0/select/lacks/tags/0", "item", "tags"),
        ("/required/0/select/lacks/tags/1", "item", "tags"),
        ("/required/1/select/where/note", "summary", "note"),
        ("/required/1/any_of/0", "summary", "count"),
        ("/required/1/any_of/1", "summary", "count"),
        ("/required/2/select/where/name", "item", "name"),
        ("/required/3/from/reached_by/from/where/note", "summary", "note"),
        ("/required/3/from/where/kind", "item", "kind"),
        ("/required/3/to/where/area", "item", "area"),
        ("/required/4/a/where/kind", "item", "kind"),
        ("/required/4/b/not_where/kind", "item", "kind"),
        ("/required/5/of/0/select/where/kind", "item", "kind"),
        ("/required/5/of/1/select/reached_by/from/where/area/0", "item", "area"),
        ("/required/5/of/1/select/reached_by/from/where/area/1", "item", "area"),
        ("/forbidden/0/select/where/area", "item", "area"),
    ]
    assert all(s.value == G for s in sites), "a site holds the literal as written"


def test_walker_uses_the_main_type_it_is_given():
    task = minimal_artifact_task(required=[_count("r1", {"where": {"kind": G}})])
    [site] = _literal_sites(task, "summary")
    assert (site.rtype, site.field) == ("summary", "kind")


def test_the_walker_knows_every_assertion_kind():
    """A kind added to the verifier must say where its selectors are, or the
    walker would not know where to look for its literals."""
    assert set(_SELECTOR_KEYS) == set(va.KINDS)
    for kind, keys in _SELECTOR_KEYS.items():
        assert set(keys) <= set(va.PARAMETERS[kind]), kind


# -- the grounding rule, on the toy run ------------------------------------------------

_AREA = "/required/0/select/where/area"  # scn-plan's r-north: {"value": "north", "seed": ...}
_KIND = "/required/0/select/where/kind"  # scn-plan's r-north: {"value": "build", "schema": "kind"}


def _set(field, literal):
    def change(task):
        task["required"][0]["select"]["where"][field] = literal

    return change


@pytest.mark.parametrize(
    "change, pointer, words",
    [
        (
            _set("area", "north"),
            _AREA,
            'literal "north" for item.area is not grounded: a literal in an artifact task is',
        ),
        (
            _set("area", {"value": "north", "seed": "/areas/0/name", "schema": "area"}),
            _AREA,
            'has both "seed" and "schema"',
        ),
        (
            _set("area", {"value": "north", "seed": "/areas/0/name", "note": "the first"}),
            _AREA,
            'has the key "note"',
        ),
        (
            _set("area", {"value": ["north"], "seed": "/areas/0/name"}),
            _AREA,
            'has the value ["north"], which is not a string, number, boolean or null',
        ),
        (
            _set("kind", {"value": "build", "schema": "area"}),
            _KIND,
            'names the schema field "area", but it sits under "kind"',
        ),
        (
            _set("kind", {"value": "ship", "schema": "kind"}),
            _KIND,
            'is not one of the values item.kind allows: ["build", "study"]',
        ),
        (
            _set("area", {"value": "north", "seed": "/areas/1/name"}),
            _AREA,
            'where the seed holds "south", not "north"',
        ),
    ],
    ids=[
        "bare-scalar",
        "seed-and-schema",
        "extra-key",
        "non-scalar-value",
        "schema-names-another-field",
        "schema-value-not-allowed",
        "seed-pointer-to-another-value",
    ],
)
def test_grounding_findings(tmp_path, change, pointer, words):
    run = _run(tmp_path)
    _edit_task(run, PLAN, change)
    findings = check_all(run)
    assert _rows(findings) == [(run.artifact_task(PLAN), "refs", pointer)]
    assert words in findings[0].message


# -- the seed pointer --------------------------------------------------------------

_COLLECTIONS: dict[str, Any] = {
    "areas": [{"name": "north", "rank": 1, "flag": True, "lead": None, "a/b": "x", "a~b": "y"}]
}


def _problems(literal) -> list[str]:
    """-> the messages for a task whose one literal is `literal`, under item.area.

    Every finding must be at the literal's pointer.
    """
    task = minimal_artifact_task(required=[_count("r1", {"where": {"area": literal}})])
    assert va.task_problems(task, TARGET) == []
    seed = {"schema_version": "0.1", "collections": _COLLECTIONS}
    found = _artifact_task_problems(task, seed, TARGET)
    assert {pointer for pointer, _ in found} <= {"/required/0/select/where/area"}
    return [message for _, message in found]


@pytest.mark.parametrize(
    "literal, words",
    [
        ({"seed": "/areas/0/name"}, 'has no "value"'),
        ({"value": "north"}, 'has neither "seed" nor "schema"'),
    ],
    ids=["no-value", "no-grounding"],
)
def test_a_literal_with_no_value_or_no_grounding_is_a_finding(literal, words):
    """Two more shapes, each one problem."""
    problems = _problems(literal)
    assert len(problems) == 1 and words in problems[0], problems


@pytest.mark.parametrize(
    "literal, words",
    [
        ({"value": "north", "seed": "/areas/0/name"}, None),
        ({"value": 1, "seed": "/areas/0/rank"}, None),
        ({"value": True, "seed": "/areas/0/flag"}, None),
        ({"value": None, "seed": "/areas/0/lead"}, None),
        ({"value": "x", "seed": "/areas/0/a~1b"}, None),
        ({"value": "y", "seed": "/areas/0/a~0b"}, None),
        ({"value": True, "seed": "/areas/0/rank"}, "where the seed holds 1, not true"),
        ({"value": 1, "seed": "/areas/0/flag"}, "where the seed holds true, not 1"),
        ({"value": "x", "seed": "/areas/0/a/b"}, 'grounded at "/areas/0/a/b", which does not'),
        ({"value": None, "seed": "/areas/0/owner"}, "does not resolve in the seed's collections"),
        ({"value": "north", "seed": "/areas/1/name"}, "does not resolve"),
        ({"value": "north", "seed": "/areas/-/name"}, "does not resolve"),
        ({"value": "north", "seed": "/areas/00/name"}, "does not resolve"),
        ({"value": "north", "seed": "/areas/²/name"}, "does not resolve"),
        ({"value": "north", "seed": "areas/0/name"}, "does not resolve"),
        ({"value": "north", "seed": 0}, "grounded at 0, which does not resolve"),
        ({"value": "north", "seed": "/areas/0"}, "which holds an object, not a scalar"),
        ({"value": "north", "seed": "/areas"}, "which holds a list, not a scalar"),
        ({"value": "north", "seed": ""}, "which holds an object, not a scalar"),
    ],
    ids=[
        "exact-string",
        "exact-number",
        "exact-boolean",
        "exact-null",
        "tilde1-in-a-field-name",
        "tilde0-in-a-field-name",
        "true-against-1",
        "1-against-true",
        "unescaped-slash",
        "null-against-an-absent-field",
        "index-past-the-end",
        "dash-index",
        "leading-zero-index",
        "non-ascii-digit-index",
        "no-leading-slash",
        "not-a-string",
        "pointer-to-an-object",
        "pointer-to-a-list",
        "pointer-to-the-collections",
    ],
)
def test_seed_pointer_edge_cases(literal, words):
    """Only the exact scalar grounds the literal, compared with va.same: true is not 1."""
    problems = _problems(literal)
    if words is None:
        assert problems == []
    else:
        assert len(problems) == 1 and words in problems[0], problems


def test_a_message_shows_values_as_json():
    """true and null, as the task file writes them, not Python's True and None."""
    assert _problems({"value": True, "seed": "/areas/0/rank"}) == [
        'literal true for item.area is grounded at "/areas/0/rank", where the seed holds 1, '
        "not true"
    ]
    assert _problems({"value": None, "seed": "/areas/0/owner"}) == [
        'literal null for item.area is grounded at "/areas/0/owner", which does not resolve '
        "in the seed's collections"
    ]


@pytest.mark.parametrize(
    "seed",
    [
        [],
        "north",
        None,
        {},
        {"collections": []},
        {"collections": "north"},
        {"collections": {"areas": "north"}},
        {"collections": {"areas": [None, 3]}},
        {"collections": {"areas": [{"name": ["north"]}]}},
    ],
    ids=[
        "list",
        "string",
        "null",
        "no-collections",
        "collections-list",
        "collections-string",
        "rows-string",
        "rows-not-objects",
        "field-a-list",
    ],
)
def test_seed_pointer_resolution_never_raises(seed):
    """A seed of any shape gives the literal one finding; it never raises."""
    task = minimal_artifact_task(required=[_count("r1", {"where": {"area": G}})])
    [site] = _literal_sites(task, "item")
    problems = _grounding_problems(site, seed, TARGET)
    assert len(problems) == 1, problems


def test_resolve_in_collections_tells_null_from_absent():
    collections = {"a/b": [0, {"~": None}]}
    assert _resolve_in_collections(collections, "/a~1b/1/~0") == (True, None)
    assert _resolve_in_collections(collections, "/a~1b/1/~1") == (False, None)
    assert _resolve_in_collections(collections, "/a~1b/0") == (True, 0)
    assert _resolve_in_collections(collections, "") == (True, collections)


# -- the pack's values -----------------------------------------------------------------


def test_values_ground_a_derived_field(tmp_path):
    """`extra` is in the toy pack's `values`, not in its enums: it costs no
    validity, so only grounding reads it. true grounds; 1 does not, by va.same."""
    run = _run(tmp_path)

    def extra(value):
        def change(task):
            task["forbidden"][0]["select"]["where"]["extra"] = {"value": value, "schema": "extra"}

        return change

    _edit_task(run, PLAN, extra(True))
    assert check_all(run) == []

    _edit_task(run, PLAN, extra(1))
    findings = check_all(run)
    assert _rows(findings) == [(run.artifact_task(PLAN), "refs", "/forbidden/0/select/where/extra")]
    assert "is not one of the values item.extra allows: [true, false]" in findings[0].message


def test_a_schema_literal_on_a_field_the_pack_lists_no_values_for(tmp_path):
    run = _run(tmp_path)
    _edit_task(run, PLAN, _set("area", {"value": "north", "schema": "area"}))
    findings = check_all(run)
    assert _rows(findings) == [(run.artifact_task(PLAN), "refs", _AREA)]
    assert "the pack lists no values for item.area" in findings[0].message


# -- the vocabulary --------------------------------------------------------------------


def test_vocabulary_must_occur_in_the_seed(tmp_path):
    run = _run(tmp_path)
    assert read_json(run.artifact_task(PLAN))["vocabulary"] == {
        "item": {"area": ["north", "south"]}
    }

    _edit_task(run, PLAN, lambda task: task["vocabulary"]["item"]["area"].append("west"))
    findings = check_all(run)
    assert _rows(findings) == [(run.artifact_task(PLAN), "refs", "/vocabulary/item/area/2")]
    assert findings[0].message == (
        'vocabulary value "west" for item.area does not occur in the seed; a vocabulary value '
        "names a value that the seed holds"
    )


def test_a_vocabulary_value_is_compared_as_the_verifier_reads_it(tmp_path):
    """The verifier unwraps a grounded literal in the vocabulary, so this check
    does too. The seed holds only strings, so true matches none of them."""
    run = _run(tmp_path)
    _edit_task(
        run,
        PLAN,
        lambda task: task["vocabulary"]["item"]["area"].extend(
            [{"value": "south", "seed": "/areas/1/name"}, True]
        ),
    )
    assert _rows(check_all(run)) == [(run.artifact_task(PLAN), "refs", "/vocabulary/item/area/3")]


# -- the selector's type -------------------------------------------------------------


def test_selector_type_input_is_a_finding(tmp_path):
    """The verifier accepts any artifact type of the target, the input type
    `brief` included. But a task selects records the target writes."""
    run = _run(tmp_path)
    _edit_task(run, QUIET, lambda task: task["required"][2]["select"].update(type="brief"))
    findings = check_all(run)
    assert _rows(findings) == [(run.artifact_task(QUIET), "refs", "/required/2/select/type")]
    assert findings[0].message == (
        'selector type "brief" is an input type of the target pack; a task selects records '
        "that the target writes, so a selector's type is one of its output types (item, summary)"
    )


# -- what the checks do not read -------------------------------------------------------


def test_a_task_the_verifier_refuses_is_not_walked(tmp_path):
    """The walker trusts the task's shape, so it runs only on a task the verifier
    accepts. Here the verifier's finding stands alone."""
    run = _run(tmp_path)

    def change(task):
        task["required"][0]["select"]["where"]["area"] = "north"
        task["required"][1]["kind"] = "guess"

    _edit(run.artifact_task(PLAN), change)
    findings = check_all(run)
    assert _rows(findings) == [(run.artifact_task(PLAN), "refs", "")]
    assert "unknown assertion kind 'guess'" in findings[0].message


def _ungroundable_task(task):
    """A seed literal and a vocabulary value that no seed of this run holds, and a
    schema literal that the pack does not allow."""
    task["required"][0]["select"]["where"]["area"] = {"value": "nowhere", "seed": "/x"}
    task["vocabulary"]["item"]["area"].append("west")
    task["required"][1]["select"]["where"]["kind"] = {"value": "ship", "schema": "kind"}


_SCHEMA_ROW = "/required/1/select/where/kind"


def test_a_missing_seed_skips_seed_grounding_and_the_vocabulary(tmp_path):
    """A missing seed.json is layer 1's finding. The seed literals and the
    vocabulary are not checked against a seed that is not there, while a schema
    literal still is."""
    run = _run(tmp_path)
    _edit_task(run, PLAN, _ungroundable_task)
    run.seed(PLAN).unlink()
    assert _rows(check_all(run)) == [(run.artifact_task(PLAN), "refs", _SCHEMA_ROW)]


def test_an_unparseable_seed_skips_seed_grounding_and_the_vocabulary(tmp_path):
    """check_all stops at check_readable's finding on the seed, so check_instances
    is called here directly: it skips the seed literals and the vocabulary too."""
    run = _run(tmp_path)
    _edit_task(run, PLAN, _ungroundable_task)
    run.seed(PLAN).write_text("{", encoding="utf-8")
    assert [f.artifact for f in check_all(run)] == [run.seed(PLAN)]
    assert _rows(check_instances(run)) == [(run.artifact_task(PLAN), "refs", _SCHEMA_ROW)]


@pytest.mark.parametrize(
    "seed, own",
    [
        ({"schema_version": "0.1"}, []),
        ({"schema_version": "0.1", "collections": []}, ["/collections"]),
        ([], [""]),
    ],
    ids=["no-collections", "collections-a-list", "seed-a-list"],
)
def test_a_seed_with_no_collections_object_skips_seed_grounding_and_the_vocabulary(
    tmp_path, seed, own
):
    """Layer 1 reports a seed with no `collections` object. check-refs names a
    `collections` or a seed of the wrong shape on the seed itself, in the words
    it uses for a tool seed, and leaves an absent `collections` to layer 1, as
    for a tool seed. Either way the seed is read as no seed at all, so each seed
    literal does not also get "does not resolve" on task.json, and each
    vocabulary value "does not occur in the seed"."""
    run = _run(tmp_path)
    _edit_task(run, PLAN, _ungroundable_task)
    write_json(run.seed(PLAN), seed)
    assert _rows(check_all(run)) == [
        *[(run.seed(PLAN), "refs", pointer) for pointer in own],
        (run.artifact_task(PLAN), "refs", _SCHEMA_ROW),
    ]


# -- planted defects, through the command ------------------------------------------------


def _ungrounded_literal(run):
    _edit(run.artifact_task(PLAN), _set("area", "north"))
    return run.artifact_task(PLAN), "is not grounded"


def _undeclared_seed_collection(run):
    _edit(run.seed(PLAN), lambda seed: seed["collections"].update(notes=[{"text": "a note"}]))
    return run.seed(PLAN), "which no input type of the target pack declares"


def _unknown_artifact_type(run):
    def change(world):
        world["capabilities"][0]["binding"]["artifact_types"].append("ghost")

    _edit(run.world_model, change)
    return run.world_model, "which the run's target pack does not have"


def _missing_reference_a(run):
    run.reference_a(PLAN).unlink()
    return run.reference_a(PLAN), "has no reference_a.json"


@pytest.mark.parametrize(
    "plant",
    [
        _ungrounded_literal,
        _undeclared_seed_collection,
        _unknown_artifact_type,
        _missing_reference_a,
    ],
    ids=[
        "ungrounded-literal",
        "undeclared-seed-collection",
        "unknown-artifact-type",
        "missing-reference",
    ],
)
def test_planted_defects_name_the_right_file(tmp_path, capsys, plant):
    """Each defect is one line on stdout, and that line names the file at fault.

    An unknown artifact type also makes the capability's cells not drivable, so
    the denominator and the coverage findings that follow from it print too.
    """
    run = _run(tmp_path)
    path, words = plant(run)
    capsys.readouterr()
    assert main(["check-refs", "--run", str(run.root)]) == 1
    lines = capsys.readouterr().out.strip().splitlines()
    [line] = [line for line in lines if words in line]
    assert str(path) in line
