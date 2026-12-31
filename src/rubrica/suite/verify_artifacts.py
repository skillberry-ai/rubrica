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
     "artifact_types": {name: {"required_fields", "enums", "vocabulary_fields",
                               "list_fields"}},
     "acyclic_edges": [kind], "penalties": {rule: amount}, "caps": {rule: cap}}
- the task:
    {"contract": "rubrica-artifact/v1", "task_id",
     "vocabulary": {type: {field: [value]}},
     "required": [assertion], "forbidden": [assertion]}
"""

import argparse
import json
import math
import os
import stat
import sys
import traceback
from pathlib import Path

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

    The rule applies at the top level only. A list or an object compares with
    ==, so a nested boolean still equals its number: [True] equals [1], and
    {"f": False} equals {"f": 0}.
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

    check() refuses an empty list of values in `where`, `not_where`, `has` and
    `lacks` (EMPTY_VALUES), so none reaches this function from the command.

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


def _each(ids, phrase):
    """`phrase(id)` for the first _SHOWN ids, joined by "; ", then "and N more" for the rest.

    _names for a failing list whose every entry is a clause. Without it the list
    stopped at the first _SHOWN and said nothing of the rest, so it read as whole.
    """
    shown = "; ".join(phrase(rid) for rid in ids[:_SHOWN])
    return shown if len(ids) <= _SHOWN else f"{shown}; and {len(ids) - _SHOWN} more"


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
    # Matched on the raw any_of, since one_of unwraps each grounded literal itself.
    # Matching on the unwrapped list unwrapped twice: `{"value": {"value": 1}}`
    # matched a field value of 1. `allowed` is for the detail only.
    field = a["field"]
    good = [rid for rid in ids if one_of(g.field(rid, field), a["any_of"])]
    allowed = [literal(o) for o in a["any_of"]]
    if a.get("quantifier", "every") == "some":
        if good:
            return True, f"{_names(good)} has {field} in {allowed}"
        return False, f"none of {_names(ids)} has {field} in {allowed}"
    bad = [rid for rid in ids if rid not in good]
    if not bad:
        return True, f"all of {_names(ids)} have {field} in {allowed}"
    shown = _each(bad, lambda rid: f"{rid} has {field} {g.field(rid, field)!r}")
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
    shown = _each(failing, lambda s: f"{s} reaches {_names(g.ordered(hits[s]))}")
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

    The six kinds, each with its parameters (`=` gives a default, `:` the
    choices), and when each holds:

    - `count` {select, min=1, max}: the selection holds at least `min` records
      and, when `max` is given, at most `max`.
    - `every` {select, field, any_of, quantifier=every|some}: the selection is
      non-empty, and every selected record's `field` (under "some", at least
      one's) is one of `any_of`.
    - `reach` {from, to, via, path: direct|transitive, from_quantifier:
      every|some, to_quantifier: some|all|{"at_least": n} with n >= 1}: every
      `from` record (under "some", at least one) reaches, through `via` along
      `path`, some of the `to` records, all of them, or at least n of them. A
      source never reaches itself. With several `via` kinds, a record counts
      only if each kind reaches it (Graph.reached). "all" means every `to`
      record other than the source. An empty `from` is false.
    - `differ` {a, b}: both selections are non-empty and are not the same set.
    - `distinct_values` {select, field, min}, min >= 1: the selected records
      carry at least `min` distinct non-null values of `field`.
    - `all_of` {of}: every part holds. A part carries only `kind` and its
      kind's parameters; the parent's id, weight and rationale are the ones
      scored.

    Two forms hold without the agent's help. A `count` with min 0 and no max
    holds on any graph. A `reach` to "all" holds for a source whenever `to`
    selects nothing but that source, so with an empty `to` it holds on any graph
    where `from` selects something: "the docs epic depends on every
    Implementation" is met by a plan that has none.

    `detail` names the records and values behind the verdict, because it is what
    a person or an optimizer reads.
    """
    return _EVALUATORS[assertion["kind"]](g, assertion, main_type)


# The keys that hold a selector, across the kinds; an assertion has only its own kind's.
SELECTOR_KEYS = ("select", "from", "to", "a", "b")


def selections(g, assertion, main_type):
    """-> {selector key: the ids that selector picks} for one assertion that check() accepted.

    One entry for each of SELECTOR_KEYS the assertion has, in that order, each
    with every id select() gives, where `detail` names at most _SHOWN. An all_of
    gives its parts' entries as "of/<i>/<key>", with `i` from 1 as _all_of
    numbers them, and a part that is an all_of nests the same way.
    """
    if assertion["kind"] == "all_of":
        return {
            f"of/{i}/{key}": ids
            for i, part in enumerate(assertion["of"], 1)
            for key, ids in selections(g, part, main_type).items()
        }
    return {key: select(g, assertion[key], main_type) for key in SELECTOR_KEYS if key in assertion}


# The validity rules this file finds itself. Every other rule in a graph's
# problems is one the target's parser found, and the target prices both kinds.
OWN_RULES = ("missing_fields", "enum", "vocabulary")


def find_cycle(g, kinds):
    """The first edge kind in `kinds` that has a cycle, or None. A self-loop is a cycle."""
    for kind in kinds:
        succ = g.out.get(kind, {})
        state = {}  # record id -> 1 while on the current path, 2 once finished
        for start in g.order:
            if start in state:
                continue
            state[start] = 1
            stack = [(start, iter(succ.get(start, ())))]
            while stack:
                node, rest = stack[-1]
                nxt = next(rest, None)
                if nxt is None:
                    state[node] = 2
                    stack.pop()
                elif state.get(nxt) == 1:
                    return kind
                elif nxt not in state:
                    state[nxt] = 1
                    stack.append((nxt, iter(succ.get(nxt, ()))))
    return None


def _outside(field, value, allowed, listed):
    """-> how `field`'s `value` falls outside `allowed`, or None when it does not.

    A field the type lists in `list_fields` is checked element by element, and a
    scalar there as one element; an absent one (null) is checked whole, as any
    field is. Every other field is checked whole, so a list there is charged.
    """
    if not listed or value is None:
        return None if one_of(value, allowed) else f"{field} {value!r}"
    bad = [v for v in (value if isinstance(value, list) else [value]) if not one_of(v, allowed)]
    if not bad:
        return None
    return f"{field} element{'s' if len(bad) > 1 else ''} {', '.join(repr(v) for v in bad)}"


def structural_problems(g, graph, target, task):
    """-> [(rule, message)]: _structural's problems, without their record ids."""
    return [(rule, message) for rule, _, message in _structural(g, graph, target, task)]


def _structural(g, graph, target, task):
    """-> [(rule, record id, message)]: the parser's problems, then the ones found here.

    The record id is the one a parser problem names, or the record found at
    fault here; the message starts with it.

    One problem per record and rule, naming every field at fault, so a record
    missing three fields costs one penalty, not three.

    An absent field reads as null (Graph.field), so an absent enum field is out
    of enum unless its allowed list includes null. A vocabulary field is checked
    only when it is present (not null) and the task's list for it is non-empty:
    an absent one is never charged here (missing_fields charges it once, if it
    is required), and an empty list checks nothing.

    The enum and vocabulary checks compare a field's whole value, so a list
    matches no allowed value and is charged: the agent wrote a list where the
    type takes one value. The exception is a field the artifact type names in
    `list_fields`. There each element is checked with one_of, a null element
    included, so tags ["x", "y"] passes an allowed ["x", "y"]; a scalar is
    checked as one element, an empty list has no element to charge, and an
    absent field is read as above. A record with two elements out still costs
    one penalty for the rule.
    """
    found = [(p["rule"], p["record"], f"{p['record']}: {p['detail']}") for p in graph["problems"]]
    vocabulary = task.get("vocabulary", {})
    for rid in g.order:
        rtype = g.records[rid]["type"]
        at = target["artifact_types"][rtype]
        lists = at.get("list_fields", [])
        missing = [f for f in at.get("required_fields", []) if g.field(rid, f) is None]
        if missing:
            found.append(("missing_fields", rid, f"{rid}: missing {', '.join(missing)}"))
        off = []
        for f, allowed in at.get("enums", {}).items():
            fault = _outside(f, g.field(rid, f), allowed, f in lists)
            if fault:
                off.append(fault)
        if off:
            found.append(("enum", rid, f"{rid}: {', '.join(off)} out of enum"))
        unknown = []
        for f, allowed in vocabulary.get(rtype, {}).items():
            value = g.field(rid, f)
            if allowed and value is not None:
                fault = _outside(f, value, allowed, f in lists)
                if fault:
                    unknown.append(fault)
        if unknown:
            found.append(
                ("vocabulary", rid, f"{rid}: {', '.join(unknown)} not in the task's vocabulary")
            )
    return found


def _capped_totals(rules, target):
    """-> {rule: the capped total of its penalties}, in the order the rules first appear.

    `rules` names a rule once per problem, and each costs the rule's penalty. A
    rule's total is capped at the target's cap for it, or at 1.0 when the
    target names none.
    """
    totals = {}
    for rule in rules:
        totals[rule] = totals.get(rule, 0.0) + target["penalties"][rule]
    caps = target.get("caps", {})
    return {rule: min(total, caps.get(rule, 1.0)) for rule, total in totals.items()}


def validity(problems, cycle, target):
    """1 minus the capped penalties, never below 0; 0 on a cycle.

    Each problem costs its rule's penalty, and a rule's total is capped (at 1.0
    when the target names no cap), so one systematic slip cannot outweigh
    everything else the run got right.
    """
    if cycle is not None:
        return 0.0
    spent = sum(_capped_totals((rule for rule, _ in problems), target).values())
    return max(0.0, 1.0 - spent)


def _cycle_message(kind):
    """The problem a cycle in the edge kind `kind` adds to a verdict."""
    return f"the {kind} edges have a cycle"


def _penalties(found, cycle, target):
    """-> what validity lost, for the breakdown of a complete run's verdict.

    `found` is _structural's list. One entry per rule, in the order the rules
    first appear, each with the records its problems name (each once, where
    first seen), its capped total rounded as the score is, and its messages. A
    cycle is the one entry, since it makes validity 0 whatever else is wrong.
    """
    if cycle is not None:
        return [
            {"rule": "cycle", "records": [], "amount": 1.0, "messages": [_cycle_message(cycle)]}
        ]
    amounts = _capped_totals((rule for rule, _, _ in found), target)
    entries = {}
    for rule, rid, message in found:
        entry = entries.setdefault(
            rule, {"rule": rule, "records": [], "amount": round(amounts[rule], 6), "messages": []}
        )
        if rid not in entry["records"]:
            entry["records"].append(rid)
        entry["messages"].append(message)
    return list(entries.values())


def score_graph(graph, target, task, *, breakdown=False):
    """-> the verdict for one run. The three inputs must have passed check().

    An incomplete run reports completion, validity and facts as 0, so it scores
    0. Its problems are the incomplete reasons only (the parser's own, or one
    saying the parser reports the run incomplete); no structural problem is
    looked for. It still carries `cycle`, and every assertion is still judged.

    With `breakdown`, the verdict also has a "breakdown": where the score came
    from, as data rather than text. Every other key is the same either way.

    - `complete`: whether the parser reports the run complete;
    - `incomplete`: an incomplete run's reasons, the verdict's problems; [] for
      a complete run;
    - `penalties`: what validity lost (_penalties), one entry per rule:
      {"rule", "records", "amount", "messages"}. A cycle is the one entry, with
      no records and the amount 1.0. An incomplete run has none, since it
      scores 0 whatever else is wrong;
    - `assertions`: one per assertion, the required ones first, each in the
      task's order: {"id", "polarity" ("required" or "forbidden"), "held",
      "weight", "rationale", "detail", "selected" (selections())}.
    """
    g = Graph(graph)
    main_type = target["main_type"]

    def judged(assertions):
        rows = []
        for a in assertions:
            held, detail = evaluate(g, a, main_type)
            rows.append(
                {
                    "id": a["id"],
                    "kind": a["kind"],
                    "held": held,
                    "weight": float(a["weight"]),
                    "detail": detail,
                    "rationale": a.get("rationale", ""),
                }
            )
        return rows

    required, forbidden = judged(task["required"]), judged(task["forbidden"])
    cycle = find_cycle(g, target.get("acyclic_edges", []))
    verdict = {
        "contract": CONTRACT,
        "task_id": task["task_id"],
        "required": required,
        "forbidden": forbidden,
        "cycle": cycle,
    }
    complete = graph["complete"] is True
    reasons, found = [], []
    if not complete:
        # The assertions are judged anyway, so the rationale can say what the
        # finished part of the run got right; an unfinished run earns nothing.
        reasons = list(graph.get("incomplete") or []) or ["the parser reports the run incomplete"]
        verdict.update(score=0.0, completion=0.0, validity=0.0, facts=0.0, problems=reasons)
    else:
        found = _structural(g, graph, target, task)
        problems = [(rule, message) for rule, _, message in found]
        valid = validity(problems, cycle, target)
        if cycle is not None:
            problems.append(("cycle", _cycle_message(cycle)))
        total = sum(r["weight"] for r in required)
        got = sum(r["weight"] for r in required if r["held"]) / total if total else 1.0
        penalty = min(1.0, sum(r["weight"] for r in forbidden if r["held"]))
        facts = max(0.0, got - penalty)
        verdict.update(
            score=round(valid * facts, 6),
            completion=1.0,
            validity=valid,
            facts=facts,
            problems=[message for _, message in problems],
        )
    if breakdown:
        verdict["breakdown"] = {
            "complete": complete,
            "incomplete": list(reasons),
            "penalties": _penalties(found, cycle, target) if complete else [],
            "assertions": [
                {
                    "id": row["id"],
                    "polarity": polarity,
                    "held": row["held"],
                    "weight": row["weight"],
                    "rationale": row["rationale"],
                    "detail": row["detail"],
                    "selected": selections(g, a, main_type),
                }
                for polarity, rows in (("required", required), ("forbidden", forbidden))
                for a, row in zip(task[polarity], rows, strict=True)
            ],
        }
    return verdict


def rationale(verdict):
    """The verdict as text: the formula, then every problem and every assertion that cost score."""
    v = verdict
    lines = [
        f"{v['task_id']}: score {v['score']:.3f} = completion {v['completion']:.0f}"
        f" x validity {v['validity']:.2f} x facts {v['facts']:.3f}"
    ]
    lines += [f"- problem: {p}" for p in v["problems"]]

    def why(r):
        return f" [{r['rationale']}]" if r["rationale"] else ""

    for r in v["required"]:
        if not r["held"]:
            lines.append(
                f"- required {r['id']} does not hold (w={r['weight']:g}): {r['detail']}{why(r)}"
            )
    for r in v["forbidden"]:
        if r["held"]:
            lines.append(f"- forbidden {r['id']} holds (w={r['weight']:g}): {r['detail']}{why(r)}")
    held = [r["id"] for r in v["required"] if r["held"]]
    lines.append(f"- held: {', '.join(held) or 'none'}")
    return "\n".join(lines)


def _is_weight(value):
    """A real, finite, non-negative number. True is not a weight, and neither is NaN.

    Nor is an int too large for a float: score_graph calls float() on every
    weight, and a 400-digit one made math.isfinite raise OverflowError here.
    """
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        number = float(value)
    except OverflowError:
        return False
    return math.isfinite(number) and number >= 0


def _is_count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _strings(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _non_finite(value, where):
    """-> a problem for each NaN or infinity anywhere in `value`, a JSON value.

    same() compares with ==, and NaN equals nothing, itself included. Measured:
    two records whose field was NaN passed distinct_values min 2, a where value
    of NaN matched no record, so a forbidden fact over it could never hold, and
    a required field holding NaN counted as present. read_json refuses the bare
    constants; this covers a library caller that passes dicts to check().
    """
    if isinstance(value, float) and not math.isfinite(value):
        return [f"{where} is {value!r}, a non-finite number, which cannot be compared"]
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _non_finite(v, f"{where}.{k}")]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in _non_finite(v, f"{where}[{i}]")]
    return []


def target_problems(target):
    """Problems with the target; empty when the task and the graph can be read against it."""
    if not isinstance(target, dict):
        return [f"the target is a {type(target).__name__}, not an object"]
    found = []
    if target.get("contract") != TARGET_CONTRACT:
        found.append(f"target contract is {target.get('contract')!r}, not {TARGET_CONTRACT!r}")
    types = target.get("artifact_types")
    if not (isinstance(types, dict) and types):
        return [*found, "target artifact_types is not a non-empty object"]
    for name, at in types.items():
        if not isinstance(at, dict):
            found.append(f"target artifact type {name!r} is not an object")
            continue
        for key in ("required_fields", "vocabulary_fields", "list_fields"):
            if key in at and not _strings(at[key]):
                found.append(f"target artifact type {name!r}: {key} is not a list of strings")
        enums = at.get("enums", {})
        if not (isinstance(enums, dict) and all(isinstance(v, list) and v for v in enums.values())):
            found.append(
                f"target artifact type {name!r}: enums does not map each field to a non-empty list"
            )
        else:
            found += _non_finite(enums, f"target artifact type {name!r}: enums")
        # A list field must be one the type already names. A misspelt one would
        # declare nothing and leave the real field compared whole, so a run whose
        # every tag is allowed is charged for each record; that is the silent typo
        # the task's closed keys stop. A required field may be one too: its check
        # reads only presence, so there the declaration describes and changes nothing.
        lists = at.get("list_fields", [])
        if _strings(lists):
            named = set(enums) if isinstance(enums, dict) else set()
            for key in ("required_fields", "vocabulary_fields"):
                if _strings(at.get(key, [])):
                    named.update(at.get(key, []))
            found += [
                f"target artifact type {name!r}: list_fields names {f!r}, which is not one of "
                "its required, enum or vocabulary fields"
                for f in lists
                if f not in named
            ]
    main_type = target.get("main_type")
    if not (isinstance(main_type, str) and main_type in types):
        found.append(f"target main_type {main_type!r} is not one of its artifact types")
    if not _strings(target.get("acyclic_edges", [])):
        found.append("target acyclic_edges is not a list of edge kinds")
    penalties, caps = target.get("penalties"), target.get("caps", {})
    if not (isinstance(penalties, dict) and all(_is_weight(v) for v in penalties.values())):
        found.append("target penalties does not map each rule to a non-negative number")
    else:
        found += [
            f"target penalties has no entry for the {rule!r} rule"
            for rule in OWN_RULES
            if rule not in penalties
        ]
    if not (isinstance(caps, dict) and all(_is_weight(v) for v in caps.values())):
        found.append("target caps does not map each rule to a non-negative number")
    return found


# The keys an assertion may carry, and no others. A misspelt optional key used to
# be ignored, which changed the verdict where it should have refused the task:
# `"quantifer": "some"` left an every-assertion on its default, and a forbidden
# count's `"mx": 0` read as "no max", so it always held. A top-level assertion
# takes ASSERTION_KEYS and its kind's PARAMETERS. A part inside all_of takes only
# `kind` and the parameters: its parent's id, weight and rationale are the ones
# scored and reported, so a part's own would be ignored the same way.
ASSERTION_KEYS = ("id", "weight", "kind", "rationale")
PARAMETERS = {
    "count": ("select", "min", "max"),
    "every": ("select", "field", "any_of", "quantifier"),
    "reach": ("from", "to", "via", "path", "from_quantifier", "to_quantifier"),
    "differ": ("a", "b"),
    "distinct_values": ("select", "field", "min"),
    "all_of": ("of",),
}
REACHED_BY_KEYS = ("from", "via", "path")
# The task's keys are closed for the same reason. Measured before: `vocabluary`
# read as no vocabulary, so a record with a value outside it went unpriced and
# validity rose from 0.9 to 1.0. The target's keys, and each artifact type's,
# stay open: a target pack carries descriptive keys this file never reads, and
# closing them would refuse a correct pack. docs/design/limitations.md records
# what that leaves unchecked.
TASK_KEYS = ("contract", "task_id", "vocabulary", "required", "forbidden")
# What an empty value list does in each selector part, refused as an empty any_of
# is. Measured on two items, one with tags ["x"] and one with no tags: where
# {"area": []} selected neither, not_where and lacks excluded neither, and has
# {"tags": []} selected both, the untagged one included. check() passed each, so
# a forbidden count over where {"area": []} never held, whatever the agent wrote.
EMPTY_VALUES = {
    "where": "selects no record",
    "not_where": "excludes no record",
    "has": "selects every record",
    "lacks": "excludes no record",
}


def _path_problems(obj, where):
    found = []
    if not (_strings(obj.get("via")) and obj["via"]):
        found.append(f"{where}: via must be a non-empty list of edge kinds")
    if obj.get("path") not in PATHS:
        found.append(f"{where}: path must be one of {', '.join(PATHS)}")
    return found


def _selector_problems(selector, where, types):
    if not isinstance(selector, dict):
        return [f"{where}: a selector must be an object"]
    found = [f"{where}: unknown selector part {k!r}" for k in selector if k not in SELECTOR_PARTS]
    if "type" in selector and not (isinstance(selector["type"], str) and selector["type"] in types):
        found.append(f"{where}: type {selector['type']!r} is not an artifact type")
    for part in ("where", "not_where"):
        if part in selector and not isinstance(selector[part], dict):
            found.append(f"{where}: {part} must map fields to values")
    for part in ("where", "not_where", "has", "lacks"):
        found += _non_finite(selector.get(part), f"{where}.{part}")
    for part in ("has", "lacks"):
        value = selector.get(part, {})
        if not (isinstance(value, dict) and all(isinstance(v, list) for v in value.values())):
            found.append(f"{where}: {part} must map fields to lists of values")
    for part, effect in EMPTY_VALUES.items():
        value = selector.get(part)
        if isinstance(value, dict):
            found += [
                f"{where}: {part} {f!r} must list at least one value; an empty list {effect}"
                for f, values in value.items()
                if isinstance(values, list) and not values
            ]
    if "reached_by" in selector:
        by = selector["reached_by"]
        if not isinstance(by, dict):
            found.append(f"{where}: reached_by must be an object")
        else:
            found += [
                f"{where}.reached_by: unknown key {k!r}; it takes {', '.join(REACHED_BY_KEYS)}"
                for k in by
                if k not in REACHED_BY_KEYS
            ]
            found += _selector_problems(by.get("from"), f"{where}.reached_by.from", types)
            found += _path_problems(by, f"{where}.reached_by")
    return found


def _assertion_problems(a, where, types, top=True):
    if not isinstance(a, dict):
        return [f"{where}: an assertion must be an object"]
    found = []
    if top:
        if not (isinstance(a.get("id"), str) and a["id"]):
            found.append(f"{where}: an assertion needs a non-empty string id")
        if not _is_weight(a.get("weight")):
            found.append(f"{where}: weight must be a non-negative number")
        # score_graph copies the rationale into the verdict as it is. A NaN, which
        # json.loads accepts, was measured coming out as a bare NaN that strict JSON
        # readers reject; and rationale() prints only a truthy one, so 0 or [] went
        # unsaid. An all_of part carries no rationale, so only here is it checked.
        if "rationale" in a and not isinstance(a["rationale"], str):
            found.append(f"{where}: rationale must be a string")
    kind = a.get("kind")
    if kind not in KINDS:
        return [
            *found,
            f"{where}: unknown assertion kind {kind!r}; "
            f"the vocabulary is closed ({', '.join(KINDS)})",
        ]
    allowed = (ASSERTION_KEYS if top else ("kind",)) + PARAMETERS[kind]
    found += [
        f"{where}: unknown key {k!r} for kind {kind!r}; it takes {', '.join(allowed)}"
        for k in a
        if k not in allowed
    ]
    if kind in ("count", "every", "distinct_values"):
        found += _selector_problems(a.get("select"), f"{where}.select", types)
    if kind == "count":
        low, high = a.get("min", 1), a.get("max")
        if not _is_count(low) or (high is not None and not (_is_count(high) and high >= low)):
            found.append(f"{where}: min and max must be whole numbers with min <= max")
    elif kind == "every":
        if not isinstance(a.get("field"), str):
            found.append(f"{where}: field must be a string")
        if not (isinstance(a.get("any_of"), list) and a["any_of"]):
            found.append(f"{where}: any_of must be a non-empty list")
        found += _non_finite(a.get("any_of"), f"{where}.any_of")
        if a.get("quantifier", "every") not in QUANTIFIERS:
            found.append(f"{where}: quantifier must be one of {', '.join(QUANTIFIERS)}")
    elif kind == "reach":
        found += _selector_problems(a.get("from"), f"{where}.from", types)
        found += _selector_problems(a.get("to"), f"{where}.to", types)
        found += _path_problems(a, where)
        if a.get("from_quantifier") not in QUANTIFIERS:
            found.append(f"{where}: from_quantifier must be one of {', '.join(QUANTIFIERS)}")
        want = a.get("to_quantifier")
        at_least = (
            isinstance(want, dict)
            and set(want) == {"at_least"}
            and _is_count(want["at_least"])
            and want["at_least"] >= 1
        )
        if want not in ("some", "all") and not at_least:
            found.append(
                f'{where}: to_quantifier must be "some", "all" or {{"at_least": n}} with n >= 1'
            )
    elif kind == "differ":
        found += _selector_problems(a.get("a"), f"{where}.a", types)
        found += _selector_problems(a.get("b"), f"{where}.b", types)
    elif kind == "distinct_values":
        if not isinstance(a.get("field"), str):
            found.append(f"{where}: field must be a string")
        if not (_is_count(a.get("min")) and a["min"] >= 1):
            found.append(f"{where}: min must be a whole number >= 1")
    elif kind == "all_of":
        parts = a.get("of")
        if not (isinstance(parts, list) and parts):
            found.append(f"{where}: `of` must be a non-empty list of assertions")
        else:
            for i, part in enumerate(parts):
                found += _assertion_problems(part, f"{where}.of[{i}]", types, top=False)
    return found


def task_problems(task, target):
    """Problems with the task, read against a target that target_problems accepted."""
    if not isinstance(task, dict):
        return [f"the task is a {type(task).__name__}, not an object"]
    types = target["artifact_types"]
    found = [
        f"task: unknown key {k!r}; it takes {', '.join(TASK_KEYS)}"
        for k in task
        if k not in TASK_KEYS
    ]
    if task.get("contract") != CONTRACT:
        found.append(f"task contract is {task.get('contract')!r}, not {CONTRACT!r}")
    if not (isinstance(task.get("task_id"), str) and task["task_id"]):
        found.append("task needs a non-empty string task_id")
    vocabulary = task.get("vocabulary", {})
    if not isinstance(vocabulary, dict):
        found.append("task vocabulary is not an object")
        vocabulary = {}
    for rtype, fields in vocabulary.items():
        if rtype not in types:
            found.append(f"task vocabulary names {rtype!r}, which is not an artifact type")
            continue
        if not isinstance(fields, dict):
            found.append(f"task vocabulary for {rtype!r} is not an object")
            continue
        declared = types[rtype].get("vocabulary_fields", [])
        for field, values in fields.items():
            if field not in declared:
                found.append(
                    f"task vocabulary names {rtype}.{field}, but the target does not declare "
                    "a vocabulary field of that name"
                )
            if not isinstance(values, list):
                found.append(f"task vocabulary for {rtype}.{field} is not a list")
            found += _non_finite(values, f"task vocabulary for {rtype}.{field}")
    seen = set()
    for side in ("required", "forbidden"):
        items = task.get(side)
        if not isinstance(items, list):
            found.append(f"task {side} is not a list")
            continue
        for i, a in enumerate(items):
            found += _assertion_problems(a, f"{side}[{i}]", types)
            aid = a.get("id") if isinstance(a, dict) else None
            if isinstance(aid, str):
                if aid in seen:
                    found.append(f"{side}[{i}]: duplicate assertion id {aid!r}")
                seen.add(aid)
        # Each weight can be finite and the side's total still overflow: two
        # required weights of 1e308 passed, both held, and the run scored 0.0,
        # since the total was inf, inf/inf is NaN and max(0.0, nan) is 0.0. The
        # weights are non-negative, so a finite total keeps every partial sum
        # score_graph takes finite too.
        weights = [
            float(a["weight"]) for a in items if isinstance(a, dict) and _is_weight(a.get("weight"))
        ]
        if not math.isfinite(sum(weights)):
            found.append(f"task {side} weights do not sum to a finite number")
    return found


def graph_problems(graph, target):
    """Problems with the record graph, read against a target that target_problems accepted."""
    if not isinstance(graph, dict):
        return [f"the record graph is a {type(graph).__name__}, not an object"]
    types, penalties = target["artifact_types"], target["penalties"]
    found = []
    if graph.get("contract") != GRAPH_CONTRACT:
        found.append(f"record graph contract is {graph.get('contract')!r}, not {GRAPH_CONTRACT!r}")
    ids = set()
    records = graph.get("records")
    if not isinstance(records, list):
        found.append("record graph records is not a list")
        records = []
    for i, r in enumerate(records):
        if not (
            isinstance(r, dict)
            and isinstance(r.get("id"), str)
            and isinstance(r.get("fields"), dict)
        ):
            found.append(f"records[{i}] needs a string id and a fields object")
            continue
        if not (isinstance(r.get("type"), str) and r["type"] in types):
            found.append(
                f"records[{i}] ({r['id']}): type {r.get('type')!r} is not an artifact type"
            )
        if r["id"] in ids:
            found.append(f"records[{i}]: duplicate record id {r['id']!r}")
        found += _non_finite(r["fields"], f"records[{i}] ({r['id']}): fields")
        ids.add(r["id"])
    edges = graph.get("edges")
    if not isinstance(edges, list):
        found.append("record graph edges is not a list")
        edges = []
    for i, e in enumerate(edges):
        if not (
            isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("from", "to", "kind"))
        ):
            found.append(f"edges[{i}] needs string from, to and kind")
            continue
        loose = [e[k] for k in ("from", "to") if e[k] not in ids]
        if loose:
            found.append(
                f"edges[{i}]: {', '.join(loose)} is not a record id; a reference to a missing "
                "record belongs in problems, not in edges"
            )
    problems = graph.get("problems")
    if not isinstance(problems, list):
        found.append("record graph problems is not a list")
        problems = []
    for i, p in enumerate(problems):
        if not (
            isinstance(p, dict)
            and all(isinstance(p.get(k), str) for k in ("rule", "record", "detail"))
        ):
            found.append(f"problems[{i}] needs string rule, record and detail")
        elif p["rule"] not in penalties:
            found.append(f"problems[{i}]: the target sets no penalty for the {p['rule']!r} rule")
    if not isinstance(graph.get("complete"), bool):
        found.append("record graph complete is not a boolean")
    if "incomplete" in graph and not _strings(graph["incomplete"]):
        found.append("record graph incomplete is not a list of strings")
    return found


def check(graph, target, task):
    """-> every problem with the three inputs; empty when they can be scored.

    The verifier refuses rather than scores what it cannot read, for verify.py's
    reason: a broken task or parser scored as 0 would be blamed on the agent.
    """
    found = target_problems(target)
    if found:
        # The task and the graph are read against the target, so with a broken
        # target every later finding would be a guess.
        return found
    return task_problems(task, target) + graph_problems(graph, target)


def read_json(path, what):
    """-> (document, problems). A file that cannot be read or parsed is a problem.

    So is one that is not a regular file (_irregular_input), which is never opened.
    """
    irregular = _irregular_input(path, what)
    if irregular:
        return None, irregular
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"{what} at {path} could not be read: {exc}"]
    try:
        return json.loads(text, parse_constant=_refuse_constant), []
    except ValueError as exc:
        return None, [f"{what} at {path} is not parseable JSON: {exc}"]


def _refuse_constant(name):
    """json.loads calls this for NaN, Infinity and -Infinity, which strict JSON lacks.

    Python's json.dumps writes them by default, so a parser that stores
    float("nan") produces them; read as floats they score wrongly (_non_finite).
    """
    raise ValueError(f"{name} is a non-finite number, which JSON does not allow")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--graph", required=True, help="the record graph the target's parser wrote")
    parser.add_argument("--target", required=True, help="the target pack's target.json")
    parser.add_argument("--task", required=True, help="the task's assertions")
    parser.add_argument(
        "--out",
        help="write the verdict to this file instead of stdout; an existing one must be a "
        "regular file, not a symlink, and is removed first and replaced atomically",
    )
    args = parser.parse_args(argv)

    # The safety net, as in verify.py: each input this file is known to choke on
    # has its own refusal, but those were found one crash at a time, and anything
    # unforeseen must still exit 2 with no verdict rather than 1 with a bare
    # traceback (a 200,000-deep JSON array, a reached_by nested 1,200 deep). The
    # traceback is still printed, because an internal error is a bug in this file.
    # The net removes --out only once --out is known not to name an input and not
    # to exist as anything but a regular file, a symlink included.
    out_is_clear = False
    try:
        if args.out is not None:
            refusals = _input_clashes(args) + _irregular_out(args.out)
            if refusals:
                return _refuse(refusals)
            out_is_clear = True
        return _verify(args)
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        problems = [f"internal error: {type(exc).__name__}: {exc}"]
        if out_is_clear:
            try:
                Path(args.out).unlink(missing_ok=True)
            except OSError as removal_exc:
                problems.append(f"a partial {args.out} could not be removed: {removal_exc}")
        return _refuse(problems)


INPUTS = ("graph", "target", "task")


def _input_clashes(args):
    """A problem for each input --out names. Checked before anything is removed or read.

    _verify removes a stale --out first, so an --out naming the task would delete
    the task, and the refusal that followed would leave the input gone.
    """
    return [
        f"--out {args.out} is the same file as --{what} {getattr(args, what)}; "
        "the verdict must not replace an input"
        for what in INPUTS
        if _same_file(args.out, getattr(args, what))
    ]


def _irregular_out(out):
    """A problem when --out exists as anything but a regular file. Checked with _input_clashes.

    _verify removes a stale --out and the write replaces it, so whatever else
    stood there would be destroyed: a FIFO at --out was measured being replaced
    by a regular file. The link itself is what lstat reads, so a symlink is
    refused even when it points to a regular file. Run as root, `--out
    /dev/stdout` would otherwise delete the /dev/stdout symlink, and a check that
    follows the link passes it whenever stdout is redirected to a file
    (measured: os.path.isfile("/dev/stdout") was then True).

    An --out lstat cannot read at all (a parent that is a file, or that this user
    cannot search) passes here, as it did under os.path.lexists; _verify's
    removal or write then fails on it and refuses by name.
    """
    try:
        mode = os.lstat(out).st_mode
    except OSError:
        return []
    if stat.S_ISREG(mode):
        return []
    return [f"--out {out} exists and is not a regular file; the verdict must not replace it"]


def _irregular_input(path, what):
    """A problem when an input is not a regular file, links followed. Checked before it is read.

    A read of a FIFO that nobody writes to never returns, so the verifier neither
    scored nor refused, and a harness waiting for its verdict hung until its own
    timeout: each of --graph, --target and --task given as such a FIFO was measured
    still blocked when a 20 s timeout killed it. A pipe is refused with it, and so
    is /dev/stdin when stdin is one.

    os.stat, not _irregular_out's lstat: an input is only read, never removed or
    replaced, so a link to a regular file is read as that file, and a link to
    anything else is refused as its target is. read_json runs this after _verify
    has removed a stale --out, so this refusal leaves no verdict, as every refusal
    of an input does.

    A path stat cannot read (a missing file, a parent this user cannot search)
    passes here, and the read that follows fails on it and refuses it by name.
    """
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return []
    if stat.S_ISREG(mode):
        return []
    return [f"--{what} {path} is not a regular file, so it is not read"]


def _same_file(a, b):
    """Whether two paths name one file: samefile when both exist, else their resolved paths."""
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except OSError:
        pass
    return Path(a).resolve() == Path(b).resolve()


def _refuse(problems):
    """Print the problems and write no verdict. -> 2.

    A missing score reads as a refusal, where a written 0 would read as a failed agent.
    """
    print("verify_artifacts.py: " + "; ".join(problems), file=sys.stderr)
    return 2


def _verify(args):
    # An earlier run's verdict at --out is removed before any input is read, so
    # no exit path -- score, refusal or crash -- leaves it to be read as this
    # run's: a refusal after a scored run was measured leaving the old score 1.0
    # in place. A removal that fails is a refusal that names the file, since a
    # verdict that cannot be removed must not be trusted.
    removal = []
    if args.out is not None:
        try:
            Path(args.out).unlink(missing_ok=True)
        except OSError as exc:
            removal.append(f"a leftover verdict {args.out} could not be removed: {exc}")

    docs, problems = {}, []
    for what in INPUTS:
        docs[what], found = read_json(getattr(args, what), what)
        problems += found
    if not problems:
        problems = check(docs["graph"], docs["target"], docs["task"])
    problems += removal
    if problems:
        return _refuse(problems)

    verdict = score_graph(docs["graph"], docs["target"], docs["task"])
    verdict["rationale"] = rationale(verdict)
    text = json.dumps(verdict, indent=2, sort_keys=True) + "\n"
    if args.out is None:
        sys.stdout.write(text)
        return 0
    try:
        _write_atomically(Path(args.out), text)
    except OSError as exc:
        return _refuse([f"could not write {args.out}: {exc}"])
    return 0


def _write_atomically(path, text):
    """Write `text` to a temporary file beside `path`, then os.replace it into place.

    A reader then finds either no verdict or a whole one, never the truncated
    JSON a run killed mid-write would leave. The temporary name is random and
    opened exclusively rather than made by tempfile.mkstemp, which creates the
    file 0600; the verdict keeps the mode a plain write gives it, for a reader
    that is another user.

    The random name never reaches the verdict, which stays a pure function of
    the three inputs: the design promises no clock and no random state in it,
    and this draw names a file and nothing else.
    """
    tmp = path.with_name(f".{path.name}.{os.urandom(8).hex()}.tmp")
    try:
        with tmp.open("x", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    sys.exit(main())
