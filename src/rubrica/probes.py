"""Probes: edits to a record graph that make an assertion false, checked through a target pack.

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
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import partial

from rubrica.pack import Pack
from rubrica.suite import verify_artifacts as va

# The value an edit writes when neither the task's vocabulary nor the target's
# enums offers one outside the values to avoid. Neither lists it, so a record
# that carries it in a vocabulary or enum field costs a penalty, and _best
# prefers a listed value whenever one is offered.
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
    """-> the pack's parse of the pack's rendering of `graph`: the form a real output has."""
    return ctx.pack.parse(ctx.pack.render(graph, ctx.seed), ctx.seed)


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


# --- the graph edits -----------------------------------------------------------
# _drop and _cut return an edited copy. _link and _conjure edit the graph they
# are given, since they return a verdict and an id; a caller hands them a copy.


def _drop(graph: dict, ids: Iterable[str]) -> dict:
    """-> a copy of `graph` without the records `ids` and without any edge touching one."""
    gone = set(ids)
    out = copy.deepcopy(graph)
    out["records"] = [r for r in out["records"] if r["id"] not in gone]
    out["edges"] = [e for e in out["edges"] if e["from"] not in gone and e["to"] not in gone]
    return out


def _cut(graph: dict, ids: Iterable[str], kinds: Iterable[str], into=None) -> dict:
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
            others = _other_values(rtype, field, _listed(want), ctx)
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


def _other_values(rtype: str, field: str, excluded: list, ctx: Context) -> list:
    """-> up to three values for `field` that are none of `excluded`, compared with va.same.

    In order: the first such value in the task's vocabulary for the field, the
    first in the target's enum for it, and PROBE_VALUE. A source with no such
    value adds nothing, and a value an earlier source gave is not given twice.
    """
    sources = (
        ctx.task.get("vocabulary", {}).get(rtype, {}).get(field, []),
        ctx.target["artifact_types"][rtype].get("enums", {}).get(field, []),
        [PROBE_VALUE],
    )
    found = []
    for values in sources:
        for value in (va.literal(v) for v in values):
            if not va.one_of(value, excluded):
                if not any(va.same(value, seen) for seen in found):
                    found.append(value)
                break
    return found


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
        others = _other_values(rtype, field, _listed(want), ctx)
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
    values = _other_values(rtype, a["field"], a["any_of"], ctx)
    put = [partial(_put, field=a["field"], value=v) for v in values]
    if a.get("quantifier", "every") == "every":
        return [_changed(base, [rid], change) for rid in ids for change in put]
    return [_changed(base, ids, change) for change in put]


def _falsify_reach(base: dict, a: dict, ctx: Context) -> list[dict]:
    if a["to_quantifier"] == "all" and not _selected(base, a["to"], ctx):
        # Every source reaches all of an empty `to`, so no cut can falsify it.
        grown = copy.deepcopy(base)
        _conjure(grown, a["to"], ctx)
        return [grown]
    sources = _selected(base, a["from"], ctx)
    via = a["via"]
    cuts = [[kind] for kind in via] + ([via] if len(via) > 1 else [])
    if a["from_quantifier"] == "every":
        return [_cut(base, [s], kinds) for s in sources for kinds in cuts]
    return [_cut(base, sources, kinds) for kinds in cuts]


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
