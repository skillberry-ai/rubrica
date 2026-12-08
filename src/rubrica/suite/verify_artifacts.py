#!/usr/bin/env python3
"""Generic verifier for a task over the files an agent writes (contract "rubrica-artifact/v1").

Stdlib-only, like verify.py beside it: it runs where the agent ran, with no
third-party packages and no network, and it must never import rubrica.

It never opens the agent's files. A target's parser reads them -- the parser is
the one piece of target-specific code in the scoring path -- and writes a
record graph. This file scores that graph against one task's assertions:

    score = completion x validity x facts

- completion: 1 when the parser reports the run complete, else 0, and a 0 makes
  the score 0 whatever else holds.
- validity: 1 minus the capped penalties for structural problems, never below
  0. A cycle in an edge kind the target declares acyclic makes it 0.
- facts: the weight of the required assertions that hold over the total
  required weight (1 when that total is 0), minus the weight of the forbidden
  assertions that hold (at most 1), never below 0.

This file is the SOLE implementation of those semantics for artifact tasks, and
it is hand-written for verify.py's reason: the assertion vocabulary stays closed
because adding a kind is a human edit to this file.

Its three inputs are JSON documents:

- the record graph, from the target's parser:
    {"contract": "rubrica-graph/v1",
     "records": [{"type", "id", "fields", "file"}],
     "edges": [{"from", "to", "kind"}],
     "problems": [{"rule", "record", "detail"}],
     "complete": bool, "incomplete": [reason]}
  An edge always joins two records of the graph. A reference to a missing
  record is one of the parser's problems, never an edge.
- the target, from the target pack:
    {"contract": "rubrica-target/v1", "main_type",
     "artifact_types": {name: {"required_fields", "enums", "vocabulary_fields"}},
     "acyclic_edges": [kind], "penalties": {rule: amount}, "caps": {rule: cap}}
- the task:
    {"contract": "rubrica-artifact/v1", "task_id",
     "vocabulary": {type: {field: [value]}},
     "required": [assertion], "forbidden": [assertion]}
"""

CONTRACT = "rubrica-artifact/v1"
TARGET_CONTRACT = "rubrica-target/v1"
GRAPH_CONTRACT = "rubrica-graph/v1"

SELECTOR_PARTS = ("type", "where", "not_where", "has", "lacks", "reached_by")
PATHS = ("direct", "transitive")


def literal(value):
    """A grounded literal, {"value": v, "seed": ...} or {"value": v, "schema": ...}, scores as v.

    The grounding is there for check-refs to verify against the seed or the
    output schema; scoring needs only the value.
    """
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return value


def same(a, b):
    """JSON equality, except that a boolean equals only a boolean.

    Python's == makes True equal 1 and False equal 0, so without this
    `where: {"is_branch": false}` would pick a record whose field is 0.
    """
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    return a == b


def one_of(value, options):
    """Whether `value` equals one of `options`, each a bare or a grounded literal."""
    return any(same(value, literal(option)) for option in options)


class Graph:
    """A record graph indexed for selection. Build one only from a graph check() accepted."""

    def __init__(self, graph):
        self.records = {r["id"]: r for r in graph["records"]}
        self.order = [r["id"] for r in graph["records"]]
        self.out = {}  # edge kind -> {record id: [target ids]}
        for edge in graph["edges"]:
            self.out.setdefault(edge["kind"], {}).setdefault(edge["from"], []).append(edge["to"])

    def field(self, rid, name):
        """A record's field. An absent field reads as null, so `where: {f: null}` picks it."""
        return self.records[rid]["fields"].get(name)

    def ordered(self, ids):
        """`ids` in graph order, so a rationale lists records the way the parser found them."""
        return [rid for rid in self.order if rid in ids]

    def reached(self, rid, via, path):
        """The ids `rid` reaches, never `rid` itself.

        `direct` follows one edge, `transitive` any chain of them. With more than
        one edge kind in `via`, a record counts only if every kind reaches it:
        "gated by an Investigation it also depends on" is a gated_by edge and a
        dependencies edge to the same record. A record never reaches itself:
        "B depends on C" relates two records, and through an acyclic edge kind a
        record reaches itself only on a cycle, which zeroes validity anyway.
        """
        found = None
        for kind in via:
            succ = self.out.get(kind, {})
            if path == "direct":
                ids = set(succ.get(rid, ()))
            else:
                ids, todo = set(), list(succ.get(rid, ()))
                while todo:
                    nxt = todo.pop()
                    if nxt not in ids:
                        ids.add(nxt)
                        todo.extend(succ.get(nxt, ()))
            found = ids if found is None else found & ids
        found = found or set()
        found.discard(rid)
        return found


def _matches(value, want):
    """`want` is a literal, or a list of literals meaning "any of"."""
    return one_of(value, want if isinstance(want, list) else [want])


def _holds(value, item):
    """A list field holds `item`; a field that is not a list holds nothing."""
    return isinstance(value, list) and any(same(v, literal(item)) for v in value)


def select(g, selector, main_type):
    """The ids of the records `selector` picks, in graph order. Every part must hold:

    - `type`: the record's artifact type (default: the target's main type);
    - `where` {field: value or [values]}: the field equals the value, or one of them;
    - `not_where` {field: value or [values]}: no listed field equals a listed value;
    - `has` {field: [values]}: the field is a list holding every value;
    - `lacks` {field: [values]}: the field holds none of the values;
    - `reached_by` {"from": selector, "via": [edge kind], "path": "direct" or
      "transitive"}: some record of the `from` selection reaches it (Graph.reached).

    `type` names an artifact type, while `where: {"type": ...}` reads a field
    that happens to be called type: epic-creator's epics carry one.
    """
    rtype = selector.get("type", main_type)
    reached = None
    if "reached_by" in selector:
        by = selector["reached_by"]
        reached = set()
        for source in select(g, by["from"], main_type):
            reached |= g.reached(source, by["via"], by["path"])
    picked = []
    for rid in g.order:
        if g.records[rid]["type"] != rtype:
            continue
        if not all(_matches(g.field(rid, f), w) for f, w in selector.get("where", {}).items()):
            continue
        if any(_matches(g.field(rid, f), w) for f, w in selector.get("not_where", {}).items()):
            continue
        has = selector.get("has", {}).items()
        if not all(_holds(g.field(rid, f), v) for f, values in has for v in values):
            continue
        lacks = selector.get("lacks", {}).items()
        if any(_holds(g.field(rid, f), v) for f, values in lacks for v in values):
            continue
        if reached is not None and rid not in reached:
            continue
        picked.append(rid)
    return picked


QUANTIFIERS = ("some", "every")
# How many record ids one rationale line names before it says "and N more".
_SHOWN = 8


def _names(ids):
    ids = list(ids)
    if not ids:
        return "none"
    shown = ", ".join(ids[:_SHOWN])
    return shown if len(ids) <= _SHOWN else f"{shown} and {len(ids) - _SHOWN} more"


def _count(g, a, main_type):
    ids = select(g, a["select"], main_type)
    low, high = a.get("min", 1), a.get("max")
    held = len(ids) >= low and (high is None or len(ids) <= high)
    need = f"at least {low}" if high is None else f"{low} to {high}"
    return held, f"{len(ids)} selected ({_names(ids)}); need {need}"


def _every(g, a, main_type):
    ids = select(g, a["select"], main_type)
    if not ids:
        return False, "nothing selected"
    field, allowed = a["field"], [literal(o) for o in a["any_of"]]
    good = [rid for rid in ids if one_of(g.field(rid, field), allowed)]
    if a.get("quantifier", "every") == "some":
        if good:
            return True, f"{_names(good)} has {field} in {allowed}"
        return False, f"none of {_names(ids)} has {field} in {allowed}"
    bad = [rid for rid in ids if rid not in good]
    if not bad:
        return True, f"all of {_names(ids)} have {field} in {allowed}"
    shown = "; ".join(f"{rid} has {field} {g.field(rid, field)!r}" for rid in bad[:_SHOWN])
    return False, f"{shown}; allowed: {allowed}"


def _reach(g, a, main_type):
    sources = select(g, a["from"], main_type)
    if not sources:
        return False, "`from` selects nothing"
    targets = set(select(g, a["to"], main_type))
    want = a["to_quantifier"]
    hits = {s: g.reached(s, a["via"], a["path"]) & targets for s in sources}

    def enough(s):
        if want == "some":
            return bool(hits[s])
        if want == "all":
            return (targets - {s}) <= hits[s]
        return len(hits[s]) >= want["at_least"]

    failing = [s for s in sources if not enough(s)]
    held = not failing if a["from_quantifier"] == "every" else len(failing) < len(sources)
    need = want if isinstance(want, str) else f"at least {want['at_least']}"
    to = _names(g.ordered(targets))
    if held:
        reaching = [s for s in sources if s not in failing]
        return True, f"{_names(reaching)} reach {need} of `to` ({to})"
    shown = "; ".join(f"{s} reaches {_names(g.ordered(hits[s]))}" for s in failing[:_SHOWN])
    return False, f"{shown}; need {need} of `to` ({to}) via {' and '.join(a['via'])}"


def _differ(g, a, main_type):
    first, second = select(g, a["a"], main_type), select(g, a["b"], main_type)
    if not first or not second:
        return False, (
            f"`a` selects {_names(first)} and `b` selects {_names(second)}; "
            "both must select something"
        )
    if set(first) == set(second):
        return False, f"`a` and `b` both select {_names(first)}"
    return True, f"`a` selects {_names(first)}, `b` selects {_names(second)}"


def _distinct_values(g, a, main_type):
    ids = select(g, a["select"], main_type)
    values = []
    for rid in ids:
        value = g.field(rid, a["field"])
        if value is not None and not any(same(value, seen) for seen in values):
            values.append(value)
    held = len(values) >= a["min"]
    return held, (
        f"{len(values)} distinct {a['field']} values {values!r} over {_names(ids)}; need {a['min']}"
    )


def _all_of(g, a, main_type):
    for i, part in enumerate(a["of"], 1):
        held, detail = evaluate(g, part, main_type)
        if not held:
            return False, f"part {i} ({part['kind']}) does not hold: {detail}"
    return True, f"all {len(a['of'])} parts hold"


_EVALUATORS = {
    "count": _count,
    "every": _every,
    "reach": _reach,
    "differ": _differ,
    "distinct_values": _distinct_values,
    "all_of": _all_of,
}
# The closed vocabulary: adding a kind is an edit to this file and a review of it.
KINDS = tuple(_EVALUATORS)


def evaluate(g, assertion, main_type):
    """-> (held, detail) for one assertion that check() accepted.

    `detail` names the records and values behind the verdict, because it is what
    a person or an optimizer reads. No kind is vacuously true: `every`, and
    `reach` under either from_quantifier, are false on an empty selection. The
    one exception is to_quantifier "all" over an empty `to`, which holds: "the
    docs epic depends on every Implementation" is met by a plan that has none.
    """
    return _EVALUATORS[assertion["kind"]](g, assertion, main_type)
