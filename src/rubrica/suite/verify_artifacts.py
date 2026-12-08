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
