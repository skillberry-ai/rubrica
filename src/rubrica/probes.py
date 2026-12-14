"""Probes: edits to a record graph that make an assertion false or true, checked through a pack.

calibrate scores a task's two reference plans and a set of probes built from
them. A probe is a reference with a targeted edit, and every edit here is
judged on its round trip -- the pack renders the edited graph to files and
parses the files back -- never on the edited graph itself, because the parse
can undo an edit. epic-creator's `is_branch` is read from the file name, so an
edit to it alone comes back unchanged, and a probe built on it falsifies nothing.

Each assertion kind has one method, which proposes candidate edits in a fixed
order. _best keeps the candidates whose round trip has the effect each was made
for, and returns the one the whole task scores highest, so the probe fails as
few other facts as possible. A tie goes to the earlier candidate. Neither
"change a field first" nor "drop the record first" is right as a fixed rule.
Walked through by hand on two epic-creator tasks: making "some epic traces
HLR-3" false by dropping the epic scored 0.417, against 0.958 for removing
HLR-3 from it; making "one or two Investigations" false by changing an epic's
type scored 0.676, against 0.752 for dropping it.

satisfy makes an assertion true, for the fabricate probe. It has one method
per kind too, but it does not search: the first edit that holds after the
round trip is enough. mute keeps one main record and strips every kept record
to its required fields.

The edits never add an edge that makes a cycle over the target's acyclic edge
kinds: a cycle zeroes validity, so a probe with one scores low while testing no
assertion. They iterate in graph order, never in set order, so a probe is a
pure function of its inputs.

An exception raised by one of the pack's functions is not caught here.
calibrate reports it against the probe that called the function, so pack bugs
are reported in one place.
"""

from __future__ import annotations

import copy
import itertools
import math
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import partial

from rubrica.pack import Pack
from rubrica.suite import verify_artifacts as va

# The value an edit writes when neither the task's vocabulary nor the target's
# enums offers one outside the values to avoid, and the field's values are not
# all numbers. Neither lists it, so a record that carries it in a vocabulary or
# enum field costs a penalty, and _best prefers a listed value whenever one is
# offered. A made-up value takes the shape of the field's values (_made_up):
# numbers for a field of numbers, a one-item list for a list field, and
# otherwise PROBE_VALUE (_other_values, one value) or PROBE_VALUE-1,
# PROBE_VALUE-2, ... (_distinct, several, all different).
PROBE_VALUE = "rubrica-probe-value"


class ProbeError(Exception):
    """A probe that cannot be built. The message says why."""


@dataclass(frozen=True)
class Context:
    target: dict
    task: dict
    seed: dict
    pack: Pack


def round_trip(graph: dict, ctx: Context) -> dict:
    """-> the pack's parse of the pack's rendering of `graph`: the form a real output has.

    The pack renders a copy. `graph` is often a reference: calibrate compares
    it with its own round trip, and mute, fabricate and each wrong probe are
    built from reference_a's. A render that changed its argument would change
    the reference under both.
    """
    return ctx.pack.parse(ctx.pack.render(copy.deepcopy(graph), ctx.seed), ctx.seed)


def falsify(graph: dict, assertion: dict, ctx: Context) -> dict:
    """-> the round trip of `graph` with the most targeted edit that makes `assertion` false.

    An assertion already false on the round trip of `graph` comes back as that
    round trip. `graph` itself is never changed. Only `kind` and the kind's
    parameters are read, so an `all_of` part is falsified the same way as a
    top-level assertion. Candidates are scored with the whole task, so "fails
    as few other facts as possible" counts every required and forbidden one.
    """
    base = _parsed(graph, ctx)
    false_after = partial(_fails, assertion=assertion, ctx=ctx)
    if false_after(base):
        return base
    return _best(_FALSIFIERS[assertion["kind"]](base, assertion, ctx), false_after, ctx)


def satisfy(graph: dict, assertion: dict, ctx: Context) -> dict:
    """-> the round trip of `graph` with an edit that makes `assertion` true.

    An assertion that already holds on the round trip of `graph` comes back as
    that round trip. `graph` itself is never changed. Unlike falsify, satisfy
    does not look for the best edit. fabricate needs one output that holds
    every forbidden assertion, so the first edit that holds after the parse is
    enough. When the edit does not hold after the round trip, it is a
    ProbeError with the verifier's detail.
    """
    base = _parsed(graph, ctx)
    if _holds(base, assertion, ctx):
        return base
    return _checked(_SATISFIERS[assertion["kind"]](base, assertion, ctx), assertion, ctx)


def mute(graph: dict, ctx: Context) -> dict:
    """-> the round trip of `graph` cut down to the plan of a run that says almost nothing.

    It keeps the first main-type record, in graph order, and every record of
    another type. Each kept record keeps only its type's required fields, and
    a required list field is emptied. Every edge is removed. The other types
    are stripped too: an epic-creator summary kept whole still held a fact,
    and that put a correct task's mute score above the limit.
    """
    main = ctx.target["main_type"]
    first = next((r["id"] for r in graph["records"] if r["type"] == main), None)
    out = copy.deepcopy(graph)
    out["records"] = [r for r in out["records"] if r["type"] != main or r["id"] == first]
    for record in out["records"]:
        spec = ctx.target["artifact_types"][record["type"]]
        lists = spec.get("list_fields", [])
        record["fields"] = {
            field: [] if field in lists else record["fields"][field]
            for field in spec.get("required_fields", [])
            if field in record["fields"]
        }
    out["edges"] = []
    return round_trip(out, ctx)


# --- the graph edits -----------------------------------------------------------
# _drop, _cut and _with_new_record return an edited copy. _link and _conjure
# edit the graph they are given, since they return a verdict and an id; a caller
# hands them a copy.


def _drop(graph: dict, ids: Iterable[str]) -> dict:
    """-> a copy of `graph` without the records `ids` and without any edge touching one."""
    gone = set(ids)
    out = copy.deepcopy(graph)
    out["records"] = [r for r in out["records"] if r["id"] not in gone]
    out["edges"] = [e for e in out["edges"] if e["from"] not in gone and e["to"] not in gone]
    return out


def _cut(
    graph: dict, ids: Iterable[str], kinds: Iterable[str], into: Iterable[str] | None = None
) -> dict:
    """-> a copy of `graph` without the edges of `kinds` that leave `ids`.

    With `into`, only the edges that also end at one of those ids go.
    """
    sources, cut = set(ids), set(kinds)
    ends = None if into is None else set(into)
    out = copy.deepcopy(graph)
    out["edges"] = [
        e
        for e in out["edges"]
        if not (e["from"] in sources and e["kind"] in cut and (ends is None or e["to"] in ends))
    ]
    return out


def _link(graph: dict, a: str, b: str, kind: str, ctx: Context) -> bool:
    """Add the edge a -> b of `kind` to `graph`. -> False, with `graph` unchanged, if refused.

    It is refused when the edge exists, and when `kind` is acyclic and `b`
    already reaches `a` through it, `a` itself included, since a self-loop is a
    cycle too. A single-valued kind (epic-creator's `gated_by`) first loses
    `a`'s edge of that kind: a record with two would describe no plan the
    target's format can write.
    """
    edges = graph["edges"]
    if any(e["from"] == a and e["to"] == b and e["kind"] == kind for e in edges):
        return False
    if kind in ctx.target.get("acyclic_edges", []) and (
        a == b or a in va.Graph(graph).reached(b, [kind], "transitive")
    ):
        return False
    if kind in ctx.pack.single_valued_edges:
        edges[:] = [e for e in edges if not (e["from"] == a and e["kind"] == kind)]
    edges.append({"from": a, "to": b, "kind": kind})
    return True


def _conjure(graph: dict, selector: dict, ctx: Context) -> str:
    """Add to `graph` a record that `selector` picks. -> its id.

    The record copies the fields of the first record of the selector's type,
    then takes the selector's own values. Its id comes from the pack's new_id,
    so it renders as the target names new records. With `reached_by`, the first
    record of the `from` selection is linked to it, through every `via` kind;
    when `from` selects nothing, a `from` record is conjured first. On a
    ProbeError `graph` may hold part of the edit, so a caller passes a copy.
    """
    rtype = selector.get("type", ctx.target["main_type"])
    model = next((r for r in graph["records"] if r["type"] == rtype), None)
    if model is None:
        raise ProbeError(f"the graph has no {rtype} record to copy for a new one")
    fields = copy.deepcopy(model["fields"])
    for field, want in selector.get("where", {}).items():
        fields[field] = copy.deepcopy(va.literal(_listed(want)[0]))
    for field, values in selector.get("has", {}).items():
        _add(fields, field, values)
    for field, values in selector.get("lacks", {}).items():
        _remove(fields, field, values)
    for field, want in selector.get("not_where", {}).items():
        if va.one_of(fields.get(field), _listed(want)):
            others = _other_values(rtype, field, _listed(want), ctx, graph)
            if others:
                fields[field] = others[0]
    by = selector.get("reached_by")
    source = None
    if by is not None:
        sources = _selected(graph, by["from"], ctx)
        source = sources[0] if sources else _conjure(graph, by["from"], ctx)
    rid = ctx.pack.new_id(graph, {"type": rtype, "fields": fields}, ctx.seed)
    if any(r["id"] == rid for r in graph["records"]):
        raise ProbeError(f"the pack's new_id gave {rid!r}, an id the graph already has")
    graph["records"].append({"type": rtype, "id": rid, "fields": fields, "file": ""})
    if source is not None:
        # The new record has no edge of its own yet, so no link to it makes a cycle.
        for kind in by["via"]:
            _link(graph, source, rid, kind, ctx)
    if rid not in _selected(graph, selector, ctx):
        raise ProbeError(f"a new {rtype} record made for the selector is not one it picks")
    return rid


def _with_new_record(graph: dict, selector: dict, ctx: Context) -> dict:
    """-> a copy of `graph` with one more record that `selector` picks, made by _conjure."""
    out = copy.deepcopy(graph)
    _conjure(out, selector, ctx)
    return out


def _other_values(
    rtype: str, field: str, excluded: list, ctx: Context, graph: dict | None = None
) -> list:
    """-> up to three values for `field` that are none of `excluded`, compared with va.same.

    In order: the first such value in the task's vocabulary for the field, the
    first in the target's enum for it, and a made-up value. A source with no
    such value adds nothing, and a value an earlier source gave is not given
    twice. For a field in `list_fields`, each value is a list of one item,
    the field's shape, as in _distinct.

    The made-up value follows _made_up's rule over the values present: the
    values in `excluded` and the values that `rtype` records of `graph` carry
    in `field`. So it is a number past the largest when they are all numbers,
    an int when the largest is an int, and a list of one item for a list
    field. A string is PROBE_VALUE, or PROBE_VALUE-1, PROBE_VALUE-2, ...
    when that one is present. It is none of the values present, and none of
    the values the other sources gave. Measured before: it was always the
    string PROBE_VALUE, so a render that converts a numeric field raised on
    it, and a render that joins a list field's items wrote the letters of
    the string.
    """
    listed = field in ctx.target["artifact_types"][rtype].get("list_fields", [])
    sources = (
        ctx.task.get("vocabulary", {}).get(rtype, {}).get(field, []),
        ctx.target["artifact_types"][rtype].get("enums", {}).get(field, []),
    )
    found = []
    for values in sources:
        for value in (va.literal(v) for v in values):
            value = [value] if listed else value
            if not va.one_of(value, excluded):
                if not any(va.same(value, seen) for seen in found):
                    found.append(value)
                break
    records = [] if graph is None else graph["records"]
    carried = [r["fields"].get(field) for r in records if r["type"] == rtype]
    present = [v for v in (*(va.literal(v) for v in excluded), *carried) if v is not None]
    strings = itertools.chain([PROBE_VALUE], _probe_values())
    taken = [*present, *found]
    # Each made-up value is new, so at most one per value taken is refused.
    for value in itertools.islice(_made_up(present, listed, strings), len(taken) + 1):
        if not any(va.same(value, seen) for seen in taken):
            found.append(value)
            break
    return found


def _offered(rtype: str, field: str, ctx: Context) -> list:
    """-> each value for `field` in the task's vocabulary, then in the target's enum.

    A null is left out, since the verifier does not count a null as a value,
    and a value both sources list is given once, compared with va.same.
    """
    listed = (
        *ctx.task.get("vocabulary", {}).get(rtype, {}).get(field, []),
        *ctx.target["artifact_types"][rtype].get("enums", {}).get(field, []),
    )
    found = []
    for value in (va.literal(v) for v in listed):
        if value is not None and not any(va.same(value, seen) for seen in found):
            found.append(value)
    return found


def _distinct(
    graph: dict, rtype: str, field: str, need: int, ctx: Context, selector: dict | None = None
) -> list:
    """-> up to `need` values for `field`, none null and no two the same, compared with va.same.

    Each value is one that `selector` keeps (_keeps), so a record that gets it
    is still selected when `selector` filters on `field` itself. In order:
    the values the selector allows, when it names them (the `where` values
    for `field`, or the list of its `has` values); _offered's values; each
    value that a `rtype` record of `graph` carries in `field`, in graph order;
    then made-up values from _made_up, in the shape of the values found so
    far. A made-up value for a `has` field starts with the `has` values. With
    a `where` on `field` no value is made up, since none would be kept. A
    value already given is skipped. The graph's values are taken as they are,
    never unwrapped as a grounded literal, since that is how the verifier
    compares them.

    For a field in `list_fields`, an offered value, which the vocabulary or
    the enum lists as one item, is offered as a list of that one item, the
    field's shape. A pack can read a bare value back as a list: the toy pack
    does, so a value the selector kept before the round trip could be one it
    excludes after it.

    Measured before the selector was asked: with a `where` of north and
    south on area and a vocabulary of docs and west, the records got docs
    and west, the selector no longer picked them, and fabricate could not be
    built for a correct task. The same held for a `not_where` on the field,
    and for `has` and `lacks` on a list field.

    Fewer than `need` come back only when the selector keeps fewer values,
    for example a `where` that lists fewer. A made-up value can be refused
    only by a value found earlier or by a value the selector excludes, so at
    most that many more are tried: then a selector that keeps none (one that
    both has and lacks a value) gives no more.
    """
    selector = selector or {}
    listed = field in ctx.target["artifact_types"][rtype].get("list_fields", [])
    where = selector.get("where", {})
    has = [va.literal(v) for v in selector.get("has", {}).get(field, [])]
    first = [va.literal(v) for v in _listed(where[field])] if field in where else []
    if has:
        first.append(has)
    offered = [[v] if listed else v for v in _offered(rtype, field, ctx)]
    carried = [r["fields"].get(field) for r in graph["records"] if r["type"] == rtype]
    found: list = []

    def take(values: Iterable) -> None:
        for value in values:
            if len(found) >= need:
                return
            if (
                value is not None
                and not any(va.same(value, seen) for seen in found)
                and _keeps(selector, rtype, field, value)
            ):
                found.append(value)

    take(itertools.chain(first, offered, carried))
    if field not in where and len(found) < need:
        if has:
            items = [v for value in found for v in (value if isinstance(value, list) else [value])]
            made_up = ([*has, item] for item in _made_up(items, False))
        else:
            made_up = _made_up(list(found), listed)
        refusals = len(found) + sum(
            len(_listed(selector.get(part, {}).get(field, []))) for part in ("not_where", "lacks")
        )
        take(itertools.islice(made_up, need - len(found) + refusals))
    return found


def _keeps(selector: dict, rtype: str, field: str, value: object) -> bool:
    """-> whether the parts of `selector` on `field` pick a `rtype` record whose `field` is `value`.

    The verifier's own select decides, on a graph of that one record, so the
    rule is the one the probe's check applies. The selector's other parts are
    left out: a value written to `field` changes none of them.
    """
    parts = {
        part: {field: selector[part][field]}
        for part in ("where", "not_where", "has", "lacks")
        if field in selector.get(part, {})
    }
    record = {"type": rtype, "id": "candidate", "fields": {field: value}, "file": ""}
    one = va.Graph({"records": [record], "edges": []})
    return bool(va.select(one, {"type": rtype, **parts}, rtype))


def _made_up(present: list, listed: bool, strings: Iterator[str] | None = None) -> Iterator:
    """-> made-up values without end, no two the same. A number is unlike each value in `present`.

    A string can match a value in `present`, and the caller skips it then.

    A made-up value takes the shape of the values present, so that a render
    that converts the field can write it. For a field in `list_fields`
    (`listed`) it is a list of one item, and the item follows the rule below
    for the items present. When every value present is a number, it is a
    number past the largest (_past), an int when the largest is an int.
    Otherwise, and when no value is present, it is `strings`, or
    PROBE_VALUE-1, PROBE_VALUE-2 and so on when that is None. A boolean is
    not a number here, as in va.same.
    Measured before: the values were always strings, so for a numeric field a
    render that converts the value raised, and for a list field a bare string
    replaced the list.
    """
    if listed:
        items = [v for value in present for v in (value if isinstance(value, list) else [value])]
        return ([item] for item in _made_up(items, False, strings))
    numbers = [v for v in present if isinstance(v, int | float) and not isinstance(v, bool)]
    if present and len(numbers) == len(present):
        return _past(max(numbers))
    return _probe_values() if strings is None else strings


def _past(top: float) -> Iterator:
    """-> numbers that rise from `top`: top + 1, top + 2, ... for an int, else floats.

    An int rises in exact int arithmetic, and it is never made a float: each
    one is past every value present, floats included, since `top` is the
    largest, and a float of an int above about 1e308 does not exist. Measured
    before: float() of an int of 401 digits raised OverflowError, an
    [internal] line. A float rises by 1, or by the gap to the next float when
    that gap is larger, so each one is new even past 2**53, where adding 1
    changes nothing. When the next float would not be finite, _probe_values
    follow, so the values never stop being new.
    """
    if isinstance(top, int):
        yield from (top + n for n in itertools.count(1))
    value = top
    while math.isfinite(value + max(1.0, math.ulp(value))):
        value += max(1.0, math.ulp(value))
        yield value
    yield from _probe_values()


def _probe_values() -> Iterator[str]:
    """-> PROBE_VALUE-1, PROBE_VALUE-2, and so on."""
    return (f"{PROBE_VALUE}-{n}" for n in itertools.count(1))


def _deselections(graph: dict, rid: str, selector: dict, ctx: Context) -> list[dict]:
    """-> copies of `graph`, each with one edit to `rid` after which `selector` might not pick it.

    In order: each `has` value removed; each `lacks` field given its first
    value; each `where` field set to each of its _other_values; each
    `not_where` field set to its first value; the `via` edges from the
    `reached_by` selection into `rid` cut; and last, `rid` dropped. Only the
    round trip says which of them deselects it.
    """
    rtype = next(r["type"] for r in graph["records"] if r["id"] == rid)
    out = []
    for field, values in selector.get("has", {}).items():
        out += [_changed(graph, [rid], partial(_remove, field=field, values=[v])) for v in values]
    for field, values in selector.get("lacks", {}).items():
        out.append(_changed(graph, [rid], partial(_add, field=field, values=values[:1])))
    for field, want in selector.get("where", {}).items():
        others = _other_values(rtype, field, _listed(want), ctx, graph)
        out += [_changed(graph, [rid], partial(_put, field=field, value=v)) for v in others]
    for field, want in selector.get("not_where", {}).items():
        value = va.literal(_listed(want)[0])
        out.append(_changed(graph, [rid], partial(_put, field=field, value=value)))
    if "reached_by" in selector:
        by = selector["reached_by"]
        out.append(_cut(graph, _selected(graph, by["from"], ctx), by["via"], into=[rid]))
    out.append(_drop(graph, [rid]))
    return out


# --- choosing among candidates -------------------------------------------------


def _best(candidates: Iterable[dict], holds_after: Callable[[dict], bool], ctx: Context) -> dict:
    """-> the round trip of the candidate the task scores highest, among those it keeps.

    A candidate is kept when its round trip is a graph the verifier reads
    (va.score_graph is defined only on those) and `holds_after` is true of it.
    So an edit the pack cannot express, or one the parse undoes, is skipped. A
    tie goes to the earlier candidate.
    """
    best, top, tried = None, None, 0
    for candidate in candidates:
        tried += 1
        parsed = round_trip(candidate, ctx)
        if va.graph_problems(parsed, ctx.target) or not holds_after(parsed):
            continue
        score = va.score_graph(parsed, ctx.target, ctx.task)["score"]
        if best is None or score > top:
            best, top = parsed, score
    if best is None:
        if not tried:
            raise ProbeError("there is no candidate edit to try")
        raise ProbeError(
            f"none of the {tried} candidate edits has its intended effect "
            "after the round trip through the pack"
        )
    return best


def _deselect_until(
    graph: dict, selector: dict, stop: Callable[[dict], bool], ctx: Context
) -> dict:
    """-> the round trip of `graph` with records deselected, one at a time, until `stop` is true.

    Each step takes the last record `selector` picks and keeps the best of its
    _deselections after which `selector` no longer picks it. The drop is the
    last of them, so a record is dropped only when no smaller edit to it scores
    as well.
    """
    current = _parsed(graph, ctx)
    done = set()
    while not stop(current):
        picked = _selected(current, selector, ctx)
        if not picked:
            raise ProbeError("no record is left to deselect, and the probe's goal is not met")
        rid = picked[-1]
        # An edit changes one record, but a changed field can make it a
        # `reached_by` source and so select again a record deselected earlier.
        # Taking a record a second time could go on forever, so it is refused.
        if rid in done:
            raise ProbeError(f"{rid} is selected again after it was deselected")
        done.add(rid)
        gone = partial(_unselected, rid=rid, selector=selector, ctx=ctx)
        try:
            current = _best(_deselections(current, rid, selector, ctx), gone, ctx)
        except ProbeError as exc:
            raise ProbeError(f"{rid} cannot be deselected: {exc}") from exc
    return current


# --- one method per assertion kind ---------------------------------------------


def _falsify_count(base: dict, a: dict, ctx: Context) -> list[dict]:
    low, high = a.get("min", 1), a.get("max")
    if low >= 1:
        return [_deselect_until(base, a["select"], partial(_fails, assertion=a, ctx=ctx), ctx)]
    if high is None:
        raise ProbeError("a count with min 0 and no max is never false")
    grown = copy.deepcopy(base)
    for _ in range(high + 1 - len(_selected(base, a["select"], ctx))):
        _conjure(grown, a["select"], ctx)
    return [grown]


def _falsify_every(base: dict, a: dict, ctx: Context) -> list[dict]:
    ids = _selected(base, a["select"], ctx)
    rtype = a["select"].get("type", ctx.target["main_type"])
    values = _other_values(rtype, a["field"], a["any_of"], ctx, base)
    put = [partial(_put, field=a["field"], value=v) for v in values]
    if a.get("quantifier", "every") == "every":
        return [_changed(base, [rid], change) for rid in ids for change in put]
    return [_changed(base, ids, change) for change in put]


def _falsify_reach(base: dict, a: dict, ctx: Context) -> list[dict]:
    """Cuts of the `via` edges that leave the sources, after a new `to` record when one is needed.

    Under to_quantifier `all`, a source must reach every `to` record but
    itself, so a source whose `to` selection has nothing but itself passes
    with no edge at all. Under from_quantifier `every` the assertion then holds
    whatever is cut when every source is such a source, and under `some` when
    one is, since one source that passes is enough. A cut can then make it
    false only by changing what a selector picks. So a new `to` record, which
    no source reaches yet, is offered first. With an empty `to` it is the only
    candidate. It is built through _attempts, so a ProbeError from _conjure
    drops that candidate alone, and the cuts are still tried.
    """
    sources = _selected(base, a["from"], ctx)
    via = a["via"]
    kinds = [[kind] for kind in via] + ([via] if len(via) > 1 else [])
    if a["from_quantifier"] == "every":
        cuts = [partial(_cut, base, [s], cut) for s in sources for cut in kinds]
    else:
        cuts = [partial(_cut, base, sources, cut) for cut in kinds]
    if a["to_quantifier"] == "all":
        targets = set(_selected(base, a["to"], ctx))
        enough = all if a["from_quantifier"] == "every" else any
        if enough(targets <= {s} for s in sources):
            added = partial(_with_new_record, base, a["to"], ctx)
            return _attempts([added] if not targets else [added, *cuts])
    return [cut() for cut in cuts]


def _falsify_differ(base: dict, a: dict, ctx: Context) -> list[dict]:
    return _attempts(
        [
            partial(_deselect_until, base, a[side], partial(_none, selector=a[side], ctx=ctx), ctx)
            for side in ("a", "b")
        ]
    )


def _falsify_distinct_values(base: dict, a: dict, ctx: Context) -> list[dict]:
    """A null is no value to the verifier, so a record without one is never merged or deselected.

    With min >= 2 the first value is the first non-null one in graph order. The
    records to deselect are the ones carrying another value, and the selector
    says so with a `not_where`, whose first value is the one each is merged into.
    """
    field, select = a["field"], a["select"]
    stop = partial(_fails, assertion=a, ctx=ctx)
    if a["min"] <= 1:
        return [_deselect_until(base, _excluding(select, field, [None]), stop, ctx)]
    g = va.Graph(base)
    carrying = [rid for rid in _selected(base, select, ctx) if g.field(rid, field) is not None]
    first = g.field(carrying[0], field)
    others = [rid for rid in carrying if not va.same(g.field(rid, field), first)]
    merged = _changed(base, others, partial(_put, field=field, value=first))
    # Wrapped as a grounded literal, so a value that is itself {"value": ...} is not unwrapped.
    narrowed = _excluding(select, field, [{"value": first}, None])
    return _attempts([partial(_deselect_until, base, narrowed, stop, ctx)], merged)


def _falsify_all_of(base: dict, a: dict, ctx: Context) -> list[dict]:
    parts = [part for part in a["of"] if _holds(base, part, ctx)]
    return _attempts([partial(falsify, base, part, ctx) for part in parts])


_FALSIFIERS = {
    "count": _falsify_count,
    "every": _falsify_every,
    "reach": _falsify_reach,
    "differ": _falsify_differ,
    "distinct_values": _falsify_distinct_values,
    "all_of": _falsify_all_of,
}


# --- one satisfy method per assertion kind --------------------------------------
# Each returns an edited graph, and satisfy checks it after the round trip. A
# loop that adds records runs a fixed number of times: a new record linked
# through a single-valued kind can take another record out of the selection, so
# "until enough are selected" might never end. satisfy's check reports a shortfall.


def _satisfy_count(base: dict, a: dict, ctx: Context) -> dict:
    select, low = a["select"], a.get("min", 1)
    if len(_selected(base, select, ctx)) >= low:
        # The count does not hold, so it is above max.
        return _deselect_until(base, select, partial(_holds, assertion=a, ctx=ctx), ctx)
    grown = copy.deepcopy(base)
    for _ in range(low - len(_selected(base, select, ctx))):
        _conjure(grown, select, ctx)
    return grown


def _satisfy_every(base: dict, a: dict, ctx: Context) -> dict:
    grown = copy.deepcopy(base)
    if not _selected(grown, a["select"], ctx):
        _conjure(grown, a["select"], ctx)
    ids = _selected(grown, a["select"], ctx)
    if a.get("quantifier", "every") == "some":
        ids = ids[:1]
    # The first value that is not null: a null in a required field costs validity,
    # so fabricate could pass its threshold for the wrong reason. Null only when
    # any_of holds nothing else.
    values = (va.literal(v) for v in a["any_of"])
    value = next((v for v in values if v is not None), None)
    return _changed(grown, ids, partial(_put, field=a["field"], value=value))


def _satisfy_reach(base: dict, a: dict, ctx: Context) -> dict:
    """The sources get their targets from _reach_sources.

    When that fails, new `to` records are made, one at a time, up to as many as
    a source needs, and _reach_sources runs again after each one. A new record
    has no edge of its own, so a link to it makes no cycle. This is the shape of
    two forbidden assertions that link the same two epics in opposite
    directions: after the first one is satisfied, every link for the second one
    makes a cycle. Under `all`, a new target is one more record to reach, so
    none is made. When every try fails, the error is the one from the last try.
    """
    grown = copy.deepcopy(base)
    if not _selected(grown, a["from"], ctx):
        _conjure(grown, a["from"], ctx)
    want = a["to_quantifier"]
    if want == "all":
        # Under "all", an empty `to` already holds, so no record is added for it.
        return _reach_sources(grown, a, ctx)
    least = want["at_least"] if isinstance(want, dict) else 1
    for _ in range(least - len(_selected(grown, a["to"], ctx))):
        _conjure(grown, a["to"], ctx)
    try:
        return _reach_sources(grown, a, ctx)
    except ProbeError as exc:
        failed = exc
    for _ in range(least):
        try:
            _conjure(grown, a["to"], ctx)
        except ProbeError:
            break
        try:
            return _reach_sources(grown, a, ctx)
        except ProbeError as exc:
            failed = exc
    raise failed


def _reach_sources(graph: dict, a: dict, ctx: Context) -> dict:
    """-> `graph` with links that let the `from` records reach their targets. `graph` is unchanged.

    Under from_quantifier `every`, every source must get them. Under `some`,
    the sources are tried in graph order, each from `graph`, before any link.
    The first one whose links are all accepted, and whose result holds after
    the round trip, is kept. This is the eb-014 shape: every link from the
    first main epic makes a cycle, and a link from the second one does not.
    """
    sources = _selected(graph, a["from"], ctx)
    targets = _selected(graph, a["to"], ctx)
    if a["from_quantifier"] == "every":
        for source in sources:
            graph = _reach_from(graph, source, targets, a, ctx)
        return graph
    # A source whose links are refused, or lost in the round trip, adds nothing to
    # the message. A source whose round trip the verifier cannot read is named,
    # with the problems, since that cause is not a cycle.
    unread = []
    for source in sources:
        try:
            linked = _reach_from(graph, source, targets, a, ctx)
        except ProbeError:
            continue
        try:
            parsed = _parsed(linked, ctx)
        except ProbeError as exc:
            unread.append(f"{source}: {exc}")
            continue
        if _holds(parsed, a, ctx):
            return parsed
    raise ProbeError("; ".join(["every edge that would satisfy it makes a cycle", *unread]))


def _reach_from(graph: dict, source: str, targets: list[str], a: dict, ctx: Context) -> dict:
    """-> a copy of `graph` where `source` reaches as many of `targets` as `a` needs.

    `source` needs one target (to_quantifier `some`), n targets (`at_least`),
    or every target but itself (`all`), since a record never reaches itself.
    Each target it does not reach yet is linked to it directly, in `targets`
    order, with one edge of each `via` kind it does not have yet. When _link
    refuses one of those edges because it would make a cycle, that target gets
    none of them, and the next target is tried.
    """
    want = a["to_quantifier"]
    others = [t for t in targets if t != source]
    if want == "some":
        need = 1
    elif want == "all":
        need = len(others)
    else:
        need = want["at_least"]
    goal = set(targets)

    def reached(g: dict) -> set[str]:
        return va.Graph(g).reached(source, a["via"], a["path"]) & goal

    current = copy.deepcopy(graph)
    for target in others:
        hit = reached(current)
        if len(hit) >= need:
            break
        if target in hit:
            continue
        trial = copy.deepcopy(current)
        if all(
            _has_edge(trial, source, target, kind) or _link(trial, source, target, kind, ctx)
            for kind in a["via"]
        ):
            current = trial
    got = len(reached(current))
    if got < need:
        raise ProbeError(
            f"{source} reaches {got} of the {need} records of `to` it needs, "
            "after every link that makes no cycle"
        )
    return current


def _satisfy_distinct_values(base: dict, a: dict, ctx: Context) -> dict:
    """The first `min` selected records each get a different value from _distinct.

    _distinct is given the selector, so each value is one the selector keeps,
    and a record that gets it is still selected. A made-up value in a
    vocabulary or enum field costs validity. That is allowed, as for
    PROBE_VALUE: the verdict records each probe's validity. With the listed
    values alone, a field that lists fewer than `min` (a free-text field, or
    a short vocabulary) left fabricate unbuildable, and a correct task failed
    the gate.
    """
    select, field, low = a["select"], a["field"], a["min"]
    rtype = select.get("type", ctx.target["main_type"])
    values = _distinct(base, rtype, field, low, ctx, select)
    grown = copy.deepcopy(base)
    for _ in range(low - len(_selected(grown, select, ctx))):
        _conjure(grown, select, ctx)
    chosen = dict(zip(_selected(grown, select, ctx), values, strict=False))
    for record in grown["records"]:
        if record["id"] in chosen:
            _put(record["fields"], field, chosen[record["id"]])
    return grown


def _satisfy_differ(base: dict, a: dict, ctx: Context) -> dict:
    raise ProbeError("no method makes a differ assertion true")


def _satisfy_all_of(base: dict, a: dict, ctx: Context) -> dict:
    """Each part in order, from the result of the part before.

    A later part can undo an earlier one. Then satisfy's check of the whole
    assertion refuses the result.
    """
    current = base
    for part in a["of"]:
        current = satisfy(current, part, ctx)
    return current


_SATISFIERS = {
    "count": _satisfy_count,
    "every": _satisfy_every,
    "reach": _satisfy_reach,
    "differ": _satisfy_differ,
    "distinct_values": _satisfy_distinct_values,
    "all_of": _satisfy_all_of,
}


# --- small helpers -------------------------------------------------------------


def _parsed(graph: dict, ctx: Context) -> dict:
    """-> round_trip(graph), refused when it is a graph the verifier cannot read."""
    parsed = round_trip(graph, ctx)
    problems = va.graph_problems(parsed, ctx.target)
    if problems:
        raise ProbeError(
            "the pack's round trip of the graph is not one the verifier reads: "
            + "; ".join(problems)
        )
    return parsed


def _checked(graph: dict, assertion: dict, ctx: Context) -> dict:
    """-> _parsed(graph), refused unless `assertion` holds on it, with the verifier's detail."""
    parsed = _parsed(graph, ctx)
    held, detail = va.evaluate(va.Graph(parsed), assertion, ctx.target["main_type"])
    if not held:
        raise ProbeError(
            f"the edit does not make it hold after the round trip through the pack: {detail}"
        )
    return parsed


def _has_edge(graph: dict, a: str, b: str, kind: str) -> bool:
    return any(e["from"] == a and e["to"] == b and e["kind"] == kind for e in graph["edges"])


def _attempts(makers: list[Callable[[], dict]], *ready: dict) -> list[dict]:
    """-> `ready`, then each graph a maker builds. A maker's ProbeError drops its graph alone.

    Only when no graph is left is it raised, with every maker's reason.
    """
    built, reasons = list(ready), []
    for make in makers:
        try:
            built.append(make())
        except ProbeError as exc:
            reasons.append(str(exc))
    if not built:
        raise ProbeError("; ".join(reasons) or "there is no candidate edit to try")
    return built


def _selected(graph: dict, selector: dict, ctx: Context) -> list[str]:
    return va.select(va.Graph(graph), selector, ctx.target["main_type"])


def _holds(graph: dict, assertion: dict, ctx: Context) -> bool:
    return va.evaluate(va.Graph(graph), assertion, ctx.target["main_type"])[0]


def _fails(parsed: dict, assertion: dict, ctx: Context) -> bool:
    return not _holds(parsed, assertion, ctx)


def _none(parsed: dict, selector: dict, ctx: Context) -> bool:
    return not _selected(parsed, selector, ctx)


def _unselected(parsed: dict, rid: str, selector: dict, ctx: Context) -> bool:
    return rid not in _selected(parsed, selector, ctx)


def _listed(want) -> list:
    """A `where` or `not_where` value as the list of literals it means."""
    return want if isinstance(want, list) else [want]


def _excluding(selector: dict, field: str, values: list) -> dict:
    """-> `selector`, also refusing every record whose `field` is one of `values`."""
    narrowed = copy.deepcopy(selector)
    not_where = narrowed.setdefault("not_where", {})
    not_where[field] = [*values, *_listed(not_where.get(field, []))]
    return narrowed


def _changed(graph: dict, ids: Iterable[str], change: Callable[[dict], None]) -> dict:
    """-> a copy of `graph` with change(fields) applied to each record in `ids`."""
    chosen = set(ids)
    out = copy.deepcopy(graph)
    for record in out["records"]:
        if record["id"] in chosen:
            change(record["fields"])
    return out


def _put(fields: dict, field: str, value) -> None:
    fields[field] = copy.deepcopy(value)


def _add(fields: dict, field: str, values: list) -> None:
    """Add each of `values` the list field does not hold; a field that is not a list becomes one.

    `values` are a selector's, bare or grounded, and each is unwrapped once here
    and in _remove: unwrapping twice made `{"value": {"value": 1}}` match 1 in the
    verifier.
    """
    held = fields.get(field)
    held = list(held) if isinstance(held, list) else []
    for value in (va.literal(v) for v in values):
        if not any(va.same(value, h) for h in held):
            held.append(copy.deepcopy(value))
    fields[field] = held


def _remove(fields: dict, field: str, values: list) -> None:
    """Remove every element of the list field that is one of `values`."""
    held = fields.get(field)
    if isinstance(held, list):
        fields[field] = [h for h in held if not va.one_of(h, values)]
