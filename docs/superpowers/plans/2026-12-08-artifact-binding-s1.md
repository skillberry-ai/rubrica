# Artifact binding, stage S1: the generic artifact verifier — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a stdlib-only verifier that scores a task over the files an agent writes (record graph + six assertion kinds + validity), and prove it reproduces epicbench/v1's score on every stored output (acceptance test A1).

**Architecture:** One new file in Rubrica, `src/rubrica/suite/verify_artifacts.py`, beside `verify.py` and built the same way: hand-written, stdlib-only, never imports rubrica, the single statement of the scoring semantics. A target's parser (target code, may use PyYAML) turns the agent's files into a record graph; the verifier scores the graph against the task's assertions and the target's validity rules. For S1, the epic-creator target pack (parser + `target.json`), the epicbench-to-assertion translator and the A1 harness live outside the repository; no pipeline stage changes.

**Tech Stack:** Python 3.13 (Rubrica's `uv` venv), pytest, ruff; PyYAML only outside the repository (the epic-creator parser and the A1 harness).

**Spec:** `docs/superpowers/specs/2026-12-03-artifact-binding-design.md` (sections 3 to 5, 9, "Testing and acceptance", "Work plan", and the appendix).

## Global Constraints

- Python `>=3.13`; ruff `line-length = 100`, `select = ["E","F","I","UP","B","SIM"]`. `make check` clean, `make test` green and `uv run rubrica check-skills` exiting 0 are the three gates. `ruff format` wraps calls but not a long string: split an f-string that `ruff check` reports as E501, and never add `noqa`. The code blocks below are laid out for reading; `ruff format` decides the final layout. Pre-commit hooks are not installed locally (CI runs them); never commit with `--no-verify`.
- `src/rubrica/suite/verify_artifacts.py` is **stdlib-only and never imports rubrica**. `emit` copies only `verify.py` and `test.sh`, by name (`emit.py`), so the Harbor output does not change; do not touch `emit.py`.
- Every commit: `git commit -S -s`, with the trailer `Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>`. **Never** `Co-Authored-By`. If signing fails, stop and report it; never commit unsigned. Subject style: `type(scope): Capitalised imperative`.
- In `src/`, `tests/`, `scripts/` and every user-facing document: no bare `#<number>` issue citation, no mention of the recorded-history tree (the token `superpowers`), no hand-typed test count, no heading that counts something that grows.
- `docs/superpowers/` is history: add new dated files, never edit an existing one.
- Nothing is pushed and no PR is opened without the project owner's approval.
- epicbench is read-only: no edit to `verify_epic.py`, the seeds or `build/`. Never read or score a rollout of a test-split task, anything under a `test_window` directory, or any case that is not an epicbench task (`case-*` is the real dataset).
- No heavy work on a shared login node: the full Rubrica suite and the A1 run go to the batch system, with logs in `$LOGS/%J.stdout` and `$LOGS/%J.stderr`.
- A1 tolerance: `1e-9` on every number (the spec asks for the third decimal; this is stricter on purpose).

## Paths

Every command assumes these are exported. Their values are local and are not written into any file:

```bash
export RUBRICA=...    # this repository's checkout
export EPICBENCH=...  # the epicbench/v1 directory (verify_epic.py, build/, splits.json)
export RUNS=...       # the stored runs (meter_seed/ and search/, each with harness_runs/)
export A1=...         # a new directory beside EPICBENCH: the epic-creator pack and the A1 harness (not in git)
export LOGS=...       # the batch system's log directory (absolute)
export PY=$RUBRICA/.venv/bin/python   # Python 3.13 with pytest and PyYAML (from `make setup`)
```

## Decisions made while planning

1. **S1's target pack is `target.json` and the parser.** The renderers (`render_input.py`, `render_output.py`, `render_echo.py`) and the render/parse round-trip test move to S2, where `calibrate` first uses them.
2. **The epic-creator pack, the translator and the A1 harness stay outside the repository for S1.** The parser needs PyYAML, which Rubrica has only as a dev dependency (the design's open question 5); where packs live is open question 4; and epicbench is not published. The pack is two files and moves when the maintainers answer. Rubrica's own tests use a toy target built inline.
3. **A1's inputs:** the 423 gate probes of all 30 tasks (authored, not agent output), and the stored rollouts of **train and val tasks only**: 71 seed rollouts and 324 search rollouts. The seed's rollouts on test-split tasks are not re-scored, under the standing ruling that the seed is not scored on the test split again; no `test_window` directory and no real-dataset case is read.
4. **A1's reference is epicbench's current `score_files` on each task's current contract**, not the score recorded at run time (a few were recorded under earlier contract versions). A1 compares score, completion, validity and facts to `1e-9`, and every fact's held value on outputs without a dependency cycle (on a cycle validity is 0 for both, and a record reaching itself is defined differently, by design).
5. **Two corrections to the spec's appendix**, already applied: `general` is its own derived field (an agent can write `implementation_type: general`, which epicbench does not count as general), and `triage` with no value is a `count` with `max: 0` over summary records whose `triage` is set.
6. **Validity rules.** The verifier finds `missing_fields`, `enum` and `vocabulary` itself (epicbench calls the last one `component`). The parser reports `dangling`, `count`, `cpl`, and `missing_fields` for a file whose frontmatter does not parse. `target.json` prices every rule; a cap defaults to 1.0, as in epicbench.
7. **Three contract strings:** the graph `rubrica-graph/v1`, the target `rubrica-target/v1`, the task `rubrica-artifact/v1`. The verifier checks all three before it trusts anything else.
8. **The parser leaves empty values out of `fields`** (null, false, 0, `""`, `[]`, `{}`), because epicbench reads every field by truthiness (`not fm.get(k)`, `fm.get(k) or None`). The verifier then has one rule: an absent field reads as null.
9. **Literals.** The verifier scores a bare literal or a grounded one (`{"value": v, "seed": ...}` or `{"value": v, "schema": ...}`) as its value. Checking the grounding is check-refs' job in S3. The S1 translator writes bare literals.

## File structure

In the repository (branch `feat/artifact-verifier` from `origin/main`):

| File | Responsibility |
|---|---|
| `src/rubrica/suite/verify_artifacts.py` (create) | The verifier: literals, the graph index, selectors, the six kinds, validity, the score, the rationale, input checks, the CLI. |
| `tests/artifact_graphs.py` (create) | A toy target and small graph/task builders shared by the four test modules. |
| `tests/unit/test_verify_artifacts_select.py` (create) | Literals, equality, selectors, reachability. |
| `tests/unit/test_verify_artifacts_kinds.py` (create) | Each kind true, false and on an empty selection. |
| `tests/unit/test_verify_artifacts_score.py` (create) | Completion, validity, the facts formula, the rationale. |
| `tests/unit/test_verify_artifacts_contract.py` (create) | Input refusals, CLI exit codes, stdlib-only by execution. |
| `docs/reference/artifacts.md` (modify) | A section on the verifier's three inputs. |
| `docs/concepts/glossary.md` (modify) | The entry `record graph`. |
| `docs/superpowers/specs/2026-12-03-artifact-binding-design.md` (add) | The design, as posted for review. |
| `docs/superpowers/plans/2026-12-08-artifact-binding-s1.md` (add) | This plan. |

Outside the repository, in `$A1`:

| File | Responsibility |
|---|---|
| `pack/epic-creator/target.json` | epic-creator's artifact types, validity rules, penalties and caps. |
| `pack/epic-creator/parse_output.py` | Files → record graph, ported from `verify_epic.py`. |
| `translate.py` | epicbench/v1 contract → `rubrica-artifact/v1` task, one function per fact kind. |
| `load.py` | Loads the two scorers and the pack from the paths in the environment. |
| `a1.py` | The A1 runner: every stored output, both scorers, a report. |
| `pytest.ini`, `tests/helpers.py`, `tests/test_parse_output.py`, `tests/test_translate.py`, `tests/test_a1.py` | Their tests. |

---

### Task 1: Selectors (the verifier file, part 1)

**Files:**
- Create: `src/rubrica/suite/verify_artifacts.py`
- Create: `tests/artifact_graphs.py`
- Test: `tests/unit/test_verify_artifacts_select.py`

**Interfaces:**
- Produces: `literal(value)`, `same(a, b)`, `one_of(value, options)`, `class Graph(graph)` with `.records`, `.order`, `.out`, `.field(rid, name)`, `.ordered(ids)`, `.reached(rid, via, path) -> set`, and `select(g, selector, main_type) -> list[str]`. Constants `CONTRACT`, `TARGET_CONTRACT`, `GRAPH_CONTRACT`, `SELECTOR_PARTS`, `PATHS`.
- Test builders in `tests/artifact_graphs.py`: `TARGET`, `rec(rid, rtype="item", **fields)`, `item(rid, kind="build", **fields)`, `graph(*records, edges=(), problems=(), complete=True, incomplete=None)`, `task(required=(), forbidden=(), vocabulary=None)`, `fact(aid, weight=1.0, **body)`.

- [ ] **Step 1: Branch and check signing**

```bash
cd $RUBRICA
git fetch origin
git switch -c feat/artifact-verifier origin/main
git status --short          # expect only the untracked spec, slides and this plan
git config --get user.signingkey || echo "NO SIGNING KEY: stop and ask the owner"
```

If no signing key is configured, stop here and report; the tasks below commit.

- [ ] **Step 2: Write the test builders**

Create `tests/artifact_graphs.py`:

```python
"""A toy target and small builders for the artifact verifier's tests.

Inline on purpose: the verifier knows no target, so its tests use a made-up one
-- items of kind build or study that need one another -- rather than any real
target's files.
"""

from __future__ import annotations

TARGET = {
    "contract": "rubrica-target/v1",
    "main_type": "item",
    "artifact_types": {
        "item": {
            "required_fields": ["name", "kind"],
            "enums": {"kind": ["build", "study"]},
            "vocabulary_fields": ["area"],
        },
        "summary": {},
    },
    "acyclic_edges": ["needs"],
    "penalties": {
        "missing_fields": 0.1,
        "enum": 0.1,
        "vocabulary": 0.1,
        "dangling": 0.1,
        "count": 0.05,
    },
    "caps": {"missing_fields": 0.3, "enum": 0.2, "dangling": 0.2},
}


def rec(rid, rtype="item", **fields):
    return {"type": rtype, "id": rid, "fields": fields, "file": f"out/{rid}.md"}


def item(rid, kind="build", **fields):
    """An item with every required field set, so a validity test starts at 1.0."""
    return rec(rid, name=rid, kind=kind, **fields)


def graph(*records, edges=(), problems=(), complete=True, incomplete=None):
    doc = {
        "contract": "rubrica-graph/v1",
        "records": list(records),
        "edges": [{"from": a, "to": b, "kind": k} for a, b, k in edges],
        "problems": [{"rule": r, "record": i, "detail": d} for r, i, d in problems],
        "complete": complete,
    }
    if incomplete is not None:
        doc["incomplete"] = incomplete
    return doc


def task(required=(), forbidden=(), vocabulary=None):
    return {
        "contract": "rubrica-artifact/v1",
        "task_id": "t-1",
        "vocabulary": vocabulary or {},
        "required": list(required),
        "forbidden": list(forbidden),
    }


def fact(aid, weight=1.0, **body):
    return {"id": aid, "weight": weight, "rationale": f"test fact {aid}", **body}
```

- [ ] **Step 3: Write the failing tests**

Create `tests/unit/test_verify_artifacts_select.py`:

```python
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
```

- [ ] **Step 4: Run them to see them fail**

Run: `cd $RUBRICA && uv run pytest -q tests/unit/test_verify_artifacts_select.py`
Expected: collection error, `ModuleNotFoundError: No module named 'rubrica.suite.verify_artifacts'`.

- [ ] **Step 5: Write the verifier's first part**

Create `src/rubrica/suite/verify_artifacts.py`:

```python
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
```

- [ ] **Step 6: Run the tests to see them pass**

Run: `cd $RUBRICA && uv run pytest -q tests/unit/test_verify_artifacts_select.py`
Expected: all pass.

- [ ] **Step 7: Lint, format, commit**

```bash
cd $RUBRICA
uv run ruff format src/rubrica/suite/verify_artifacts.py tests/artifact_graphs.py tests/unit/test_verify_artifacts_select.py
uv run ruff check src/rubrica/suite/verify_artifacts.py tests/artifact_graphs.py tests/unit/test_verify_artifacts_select.py
git add src/rubrica/suite/verify_artifacts.py tests/artifact_graphs.py tests/unit/test_verify_artifacts_select.py
git commit -S -s -m "feat(suite): Add the artifact verifier's record selectors" \
  -m "A second verifier beside verify.py, for tasks whose capability shows in the files an agent writes. It scores a record graph a target's parser wrote; this first part reads literals (bare or grounded), matches fields and follows edges. Stdlib-only, like verify.py." \
  -m "Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>"
```

If pre-commit hooks run and fail, fix the finding and commit again; never `--no-verify`.

---

### Task 2: The six assertion kinds

**Files:**
- Modify: `src/rubrica/suite/verify_artifacts.py` (append)
- Test: `tests/unit/test_verify_artifacts_kinds.py`

**Interfaces:**
- Consumes: `Graph`, `select`, `literal`, `same`, `one_of` (Task 1).
- Produces: `evaluate(g, assertion, main_type) -> (bool, str)`, `KINDS` (the closed tuple), `QUANTIFIERS = ("some", "every")`.
- Assertion parameters, used by every later task: `count {select, min=1, max?}`; `every {select, field, any_of, quantifier="every"|"some"}`; `reach {from, to, via, path, from_quantifier, to_quantifier: "some"|"all"|{"at_least": n}}`; `differ {a, b}`; `distinct_values {select, field, min}`; `all_of {of: [assertion]}`.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_verify_artifacts_kinds.py`:

```python
"""The six assertion kinds, each true and false, and each on an empty selection."""

from __future__ import annotations

import pytest

from rubrica.suite.verify_artifacts import KINDS, Graph, evaluate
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
    g = graph(item("A"), item("B"), item("C", kind="study"), edges=[("A", "B", "needs"), ("B", "C", "needs")])
    a = _reach(**{"from": {"where": {"name": "A"}}})
    assert not held(g, a)
    assert held(g, {**a, "path": "transitive"})


@pytest.mark.parametrize("quantifier", ["every", "some"])
def test_reach_is_false_when_from_selects_nothing(quantifier):
    assert not held(G, _reach(**{"from": NONE}, from_quantifier=quantifier))


def test_reach_all_holds_when_to_selects_nothing_and_some_does_not():
    assert held(G, _reach(to=NONE, to_quantifier="all"))
    assert not held(G, _reach(to=NONE))


def test_a_record_reaching_only_itself_does_not_reach():
    g = graph(item("A"), edges=[("A", "A", "needs")])
    assert not held(g, _reach(**{"from": {}, "to": {}}))


def test_reach_through_two_edge_kinds_needs_both_to_one_record():
    a = _reach(**{"from": {"where": {"name": "A"}}}, via=["needs", "gates"])
    split = graph(item("A"), item("S", kind="study"), item("T", kind="study"), edges=[("A", "S", "needs"), ("A", "T", "gates")])
    assert not held(split, a)
    joint = graph(item("A"), item("S", kind="study"), edges=[("A", "S", "needs"), ("A", "S", "gates")])
    assert held(joint, a)


def test_differ_needs_two_non_empty_different_sets():
    assert held(G, {"kind": "differ", "a": {"has": {"tags": ["p"]}}, "b": {"has": {"tags": ["q"]}}})
    assert not held(G, {"kind": "differ", "a": BUILD, "b": {"where": {"area": ["x", "y"]}}})
    assert not held(G, {"kind": "differ", "a": BUILD, "b": NONE})


def test_distinct_values_counts_different_non_null_values():
    assert held(G, {"kind": "distinct_values", "select": BUILD, "field": "area", "min": 2})
    assert not held(G, {"kind": "distinct_values", "select": BUILD, "field": "area", "min": 3})
    assert not held(G, {"kind": "distinct_values", "select": STUDY, "field": "area", "min": 1})


def test_all_of_needs_every_part():
    yes, no = {"kind": "count", "select": STUDY}, {"kind": "count", "select": NONE}
    assert held(G, {"kind": "all_of", "of": [yes, yes]})
    assert not held(G, {"kind": "all_of", "of": [yes, no]})


def test_a_failing_detail_names_the_records_and_values():
    a = {"kind": "every", "select": BUILD, "field": "area", "any_of": ["x"]}
    assert "B has area 'y'" in evaluate(Graph(G), a, "item")[1]
    detail = evaluate(Graph(G), _reach(to_quantifier={"at_least": 2}), "item")[1]
    assert detail.startswith("B reaches S1;")
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd $RUBRICA && uv run pytest -q tests/unit/test_verify_artifacts_kinds.py`
Expected: `ImportError: cannot import name 'KINDS'`.

- [ ] **Step 3: Append the kinds**

Append to `src/rubrica/suite/verify_artifacts.py`:

```python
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
        f"{len(values)} distinct {a['field']} values {values!r} over {_names(ids)}; "
        f"need {a['min']}"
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
```

- [ ] **Step 4: Run the tests to see them pass**

Run: `cd $RUBRICA && uv run pytest -q tests/unit/test_verify_artifacts_kinds.py tests/unit/test_verify_artifacts_select.py`
Expected: all pass.

- [ ] **Step 5: Lint, format, commit**

```bash
cd $RUBRICA
uv run ruff format src/rubrica/suite/verify_artifacts.py tests/unit/test_verify_artifacts_kinds.py
uv run ruff check src/rubrica/suite/verify_artifacts.py tests/unit/test_verify_artifacts_kinds.py
git add src/rubrica/suite/verify_artifacts.py tests/unit/test_verify_artifacts_kinds.py
git commit -S -s -m "feat(suite): Add the six assertion kinds for artifact tasks" \
  -m "count, every, reach, differ, distinct_values and all_of, a closed set. None is vacuously true except reach to all of an empty set. Each verdict carries a detail that names the records and values behind it." \
  -m "Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>"
```

---

### Task 3: Validity, completion and the score

**Files:**
- Modify: `src/rubrica/suite/verify_artifacts.py` (append)
- Test: `tests/unit/test_verify_artifacts_score.py`

**Interfaces:**
- Consumes: `Graph`, `evaluate`, `one_of` (Tasks 1, 2).
- Produces: `OWN_RULES`, `find_cycle(g, kinds) -> str | None`, `structural_problems(g, graph, target, task) -> list[(rule, message)]`, `validity(problems, cycle, target) -> float`, `score_graph(graph, target, task) -> dict`, `rationale(verdict) -> str`.
- The verdict: `{"contract", "task_id", "score", "completion", "validity", "facts", "cycle", "problems": [str], "required": [row], "forbidden": [row]}`, each row `{"id", "kind", "held", "weight", "detail", "rationale"}`. A1 (Task 7) reads exactly these keys.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_verify_artifacts_score.py`:

```python
"""Completion, validity and the score formula. A1 holds all three to epicbench's."""

from __future__ import annotations

import pytest

from rubrica.suite.verify_artifacts import rationale, score_graph
from tests.artifact_graphs import TARGET, fact, graph, item, rec, task

ALWAYS = {"kind": "count", "select": {}}
NEVER = {"kind": "count", "select": {"where": {"area": "nowhere"}}}


def score(g, t):
    return score_graph(g, TARGET, t)


def test_a_clean_complete_run_holding_every_fact_scores_one():
    v = score(graph(item("A")), task([fact("r1", **ALWAYS)]))
    assert (v["score"], v["completion"], v["validity"], v["facts"]) == (1.0, 1.0, 1.0, 1.0)
    assert v["cycle"] is None and v["problems"] == []


def test_an_incomplete_run_scores_zero_and_says_why():
    g = graph(item("A"), complete=False, incomplete=["no summary"])
    v = score(g, task([fact("r1", **ALWAYS)]))
    assert (v["score"], v["completion"], v["validity"], v["facts"]) == (0.0, 0.0, 0.0, 0.0)
    assert v["problems"] == ["no summary"]
    assert v["required"][0]["held"] is True  # still judged, for the rationale


def test_facts_are_the_held_share_of_the_required_weight():
    t = task([fact("r1", 3.0, **ALWAYS), fact("r2", 1.0, **NEVER)])
    assert score(graph(item("A")), t)["facts"] == 0.75


def test_no_required_weight_counts_as_all_held():
    assert score(graph(item("A")), task([fact("r1", 0.0, **NEVER)]))["facts"] == 1.0


def test_a_held_forbidden_fact_costs_its_weight_capped_at_one_floored_at_zero():
    one = task([fact("r1", **ALWAYS)], [fact("f1", 0.25, **ALWAYS)])
    assert score(graph(item("A")), one)["facts"] == 0.75
    two = task([fact("r1", **ALWAYS)], [fact("f1", 0.7, **ALWAYS), fact("f2", 0.7, **ALWAYS)])
    assert score(graph(item("A")), two)["facts"] == 0.0
    clear = task([fact("r1", **ALWAYS)], [fact("f1", 0.5, **NEVER)])
    assert score(graph(item("A")), clear)["facts"] == 1.0


def test_each_record_missing_a_required_field_costs_one_penalty():
    g = graph(item("A"), rec("B", kind="build"), rec("C", kind="study"))
    v = score(g, task([fact("r1", **ALWAYS)]))
    assert v["validity"] == 0.8
    assert "B: missing name" in v["problems"] and "C: missing name" in v["problems"]


def test_an_absent_enum_field_is_also_out_of_enum():
    v = score(graph(rec("B", name="B")), task([fact("r1", **ALWAYS)]))
    assert v["validity"] == 0.8
    assert "B: missing kind" in v["problems"] and "B: kind None out of enum" in v["problems"]


def test_penalties_are_capped_per_rule():
    g = graph(*[rec(f"R{i}", kind="build") for i in range(5)])
    assert score(g, task([fact("r1", **ALWAYS)]))["validity"] == 0.7


def test_a_vocabulary_field_must_use_the_tasks_values_when_it_is_set():
    t = task([fact("r1", **ALWAYS)], vocabulary={"item": {"area": ["x"]}})
    assert score(graph(item("A", area="x"), item("B")), t)["validity"] == 1.0
    v = score(graph(item("A", area="z")), t)
    assert v["validity"] == 0.9
    assert "A: area 'z' not in the task's vocabulary" in v["problems"]


def test_an_empty_vocabulary_list_checks_nothing():
    t = task([fact("r1", **ALWAYS)], vocabulary={"item": {"area": []}})
    assert score(graph(item("A", area="z")), t)["validity"] == 1.0


def test_parser_problems_cost_the_targets_penalty_for_their_rule():
    g = graph(
        item("A"),
        problems=[("dangling", "A", "needs Z, which does not exist"), ("count", "S", "typed 3")],
    )
    v = score(g, task([fact("r1", **ALWAYS)]))
    assert v["validity"] == pytest.approx(0.85)
    assert "A: needs Z, which does not exist" in v["problems"]


def test_a_cycle_in_an_acyclic_edge_kind_makes_validity_zero():
    g = graph(item("A"), item("B"), edges=[("A", "B", "needs"), ("B", "A", "needs")])
    v = score(g, task([fact("r1", **ALWAYS)]))
    assert (v["validity"], v["score"], v["cycle"]) == (0.0, 0.0, "needs")


def test_a_self_loop_is_a_cycle_and_other_edge_kinds_may_cycle():
    looped = graph(item("A"), edges=[("A", "A", "needs")])
    assert score(looped, task([fact("r1", **ALWAYS)]))["validity"] == 0.0
    blocks = graph(item("A"), item("B"), edges=[("A", "B", "blocks"), ("B", "A", "blocks")])
    assert score(blocks, task([fact("r1", **ALWAYS)]))["validity"] == 1.0


def test_the_score_is_validity_times_facts_rounded_to_six_places():
    g = graph(item("A"), rec("B", kind="build"))  # validity 0.9
    t = task([fact("r1", 2.0, **ALWAYS), fact("r2", 1.0, **NEVER)])  # facts 2/3
    assert score(g, t)["score"] == round(0.9 * (2.0 / 3.0), 6) == 0.6


def test_the_rationale_names_what_cost_score():
    every = {"kind": "every", "select": {}, "field": "area", "any_of": ["x"]}
    t = task([fact("r1", **ALWAYS), fact("r2", **every)], [fact("f1", 0.5, **ALWAYS)])
    text = rationale(score(graph(item("A", area="y")), t))
    assert "required r2 does not hold (w=1): A has area 'y'" in text
    assert "forbidden f1 holds (w=0.5)" in text
    assert "held: r1" in text
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd $RUBRICA && uv run pytest -q tests/unit/test_verify_artifacts_score.py`
Expected: `ImportError: cannot import name 'rationale'`.

- [ ] **Step 3: Append validity and the score**

Append to `src/rubrica/suite/verify_artifacts.py`:

```python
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


def structural_problems(g, graph, target, task):
    """-> [(rule, message)]: the parser's problems, then the ones found here.

    One problem per record and rule, naming every field at fault, so a record
    missing three fields costs one penalty, not three.
    """
    found = [(p["rule"], f"{p['record']}: {p['detail']}") for p in graph["problems"]]
    vocabulary = task.get("vocabulary", {})
    for rid in g.order:
        rtype = g.records[rid]["type"]
        at = target["artifact_types"][rtype]
        missing = [f for f in at.get("required_fields", []) if g.field(rid, f) is None]
        if missing:
            found.append(("missing_fields", f"{rid}: missing {', '.join(missing)}"))
        enums = at.get("enums", {}).items()
        off = [f"{f} {g.field(rid, f)!r}" for f, allowed in enums if not one_of(g.field(rid, f), allowed)]
        if off:
            found.append(("enum", f"{rid}: {', '.join(off)} out of enum"))
        unknown = []
        for f, allowed in vocabulary.get(rtype, {}).items():
            value = g.field(rid, f)
            if allowed and value is not None and not one_of(value, allowed):
                unknown.append(f"{f} {value!r}")
        if unknown:
            found.append(("vocabulary", f"{rid}: {', '.join(unknown)} not in the task's vocabulary"))
    return found


def validity(problems, cycle, target):
    """1 minus the capped penalties, never below 0; 0 on a cycle.

    Each problem costs its rule's penalty, and a rule's total is capped (at 1.0
    when the target names no cap), so one systematic slip cannot outweigh
    everything else the run got right.
    """
    if cycle is not None:
        return 0.0
    totals = {}
    for rule, _ in problems:
        totals[rule] = totals.get(rule, 0.0) + target["penalties"][rule]
    caps = target.get("caps", {})
    spent = sum(min(total, caps.get(rule, 1.0)) for rule, total in totals.items())
    return max(0.0, 1.0 - spent)


def score_graph(graph, target, task):
    """-> the verdict for one run. The three inputs must have passed check()."""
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
    if graph["complete"] is not True:
        # The assertions are judged anyway, so the rationale can say what the
        # finished part of the run got right; an unfinished run earns nothing.
        reasons = list(graph.get("incomplete") or []) or ["the parser reports the run incomplete"]
        verdict.update(score=0.0, completion=0.0, validity=0.0, facts=0.0, problems=reasons)
        return verdict
    problems = structural_problems(g, graph, target, task)
    valid = validity(problems, cycle, target)
    if cycle is not None:
        problems.append(("cycle", f"the {cycle} edges have a cycle"))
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
            lines.append(f"- required {r['id']} does not hold (w={r['weight']:g}): {r['detail']}{why(r)}")
    for r in v["forbidden"]:
        if r["held"]:
            lines.append(f"- forbidden {r['id']} holds (w={r['weight']:g}): {r['detail']}{why(r)}")
    held = [r["id"] for r in v["required"] if r["held"]]
    lines.append(f"- held: {', '.join(held) or 'none'}")
    return "\n".join(lines)
```

- [ ] **Step 4: Run the tests to see them pass**

Run: `cd $RUBRICA && uv run pytest -q tests/unit/test_verify_artifacts_score.py tests/unit/test_verify_artifacts_kinds.py tests/unit/test_verify_artifacts_select.py`
Expected: all pass.

- [ ] **Step 5: Lint, format, commit**

```bash
cd $RUBRICA
uv run ruff format src/rubrica/suite/verify_artifacts.py tests/unit/test_verify_artifacts_score.py
uv run ruff check src/rubrica/suite/verify_artifacts.py tests/unit/test_verify_artifacts_score.py
git add src/rubrica/suite/verify_artifacts.py tests/unit/test_verify_artifacts_score.py
git commit -S -s -m "feat(suite): Score an artifact task as completion x validity x facts" \
  -m "Validity charges a target-priced penalty per structural problem, capped per rule, and is 0 on a cycle in an edge kind the target declares acyclic. Facts are the held share of the required weight minus the held forbidden weight. The rationale names the records behind every lost point." \
  -m "Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>"
```

---

### Task 4: Input checks and the command line

**Files:**
- Modify: `src/rubrica/suite/verify_artifacts.py` (imports at the top; append the rest)
- Test: `tests/unit/test_verify_artifacts_contract.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `check(graph, target, task) -> list[str]` (empty when scoreable), `target_problems`, `task_problems`, `graph_problems`, `read_json(path, what) -> (doc, problems)`, `main(argv=None) -> int`. CLI: `verify_artifacts.py --graph G --target T --task K [--out FILE]`, exit 0 with the verdict JSON (plus `rationale`), or exit 2 with the problems on stderr and no verdict.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_verify_artifacts_contract.py`:

```python
"""verify_artifacts.py refuses inputs it cannot score, and runs on the stdlib alone."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rubrica.suite import verify_artifacts as va
from tests.artifact_graphs import TARGET, fact, graph, item, task

GOOD_GRAPH = graph(item("A"))
GOOD_TASK = task([fact("r1", kind="count", select={})])


def test_good_inputs_have_no_problems():
    assert va.check(GOOD_GRAPH, TARGET, GOOD_TASK) == []


def _target(change):
    target = copy.deepcopy(TARGET)
    change(target)
    return target


@pytest.mark.parametrize(
    "change, finding",
    [
        (lambda t: t.update(contract="rubrica-target/v0"), "target contract"),
        (lambda t: t.update(main_type="nope"), "main_type"),
        (lambda t: t["penalties"].pop("vocabulary"), "'vocabulary' rule"),
        (lambda t: t.update(acyclic_edges="needs"), "acyclic_edges"),
        (lambda t: t["artifact_types"]["item"].update(enums={"kind": []}), "enums"),
        (lambda t: t["caps"].update(enum=-1), "caps"),
    ],
)
def test_a_broken_target_is_refused(change, finding):
    problems = va.check(GOOD_GRAPH, _target(change), GOOD_TASK)
    assert any(finding in p for p in problems), problems


@pytest.mark.parametrize(
    "required, forbidden, vocabulary, finding",
    [
        ([fact("r1", kind="regex")], [], None, "unknown assertion kind 'regex'"),
        ([{"id": "r1", "kind": "count", "select": {}}], [], None, "weight"),
        ([fact("r1", kind="count", select={})], [fact("r1", kind="count", select={})], None, "duplicate assertion id"),
        ([fact("r1", kind="count", select={"wher": {}})], [], None, "unknown selector part 'wher'"),
        ([fact("r1", kind="count", select={"type": "nope"})], [], None, "is not an artifact type"),
        ([fact("r1", kind="count", select={}, min=2, max=1)], [], None, "min and max"),
        ([fact("r1", kind="every", select={}, field="area", any_of=[])], [], None, "any_of"),
        ([fact("r1", kind="reach", **{"from": {}}, to={}, via=["needs"], path="sideways", from_quantifier="some", to_quantifier="some")], [], None, "path must be"),
        ([fact("r1", kind="reach", **{"from": {}}, to={}, via=["needs"], path="direct", from_quantifier="some", to_quantifier={"at_least": 0})], [], None, "to_quantifier"),
        ([fact("r1", kind="distinct_values", select={}, field="area", min=0)], [], None, "min must be"),
        ([fact("r1", kind="all_of", of=[])], [], None, "`of` must be"),
        ([fact("r1", kind="all_of", of=[{"kind": "nope"}])], [], None, "of[0]: unknown assertion kind"),
        ([], [], {"item": {"kind": ["build"]}}, "does not declare a vocabulary field"),
    ],
)
def test_a_broken_task_is_refused(required, forbidden, vocabulary, finding):
    problems = va.check(GOOD_GRAPH, TARGET, task(required, forbidden, vocabulary))
    assert any(finding in p for p in problems), problems


@pytest.mark.parametrize(
    "change, finding",
    [
        (lambda g: g.update(contract="rubrica-graph/v0"), "graph contract"),
        (lambda g: g["records"].append(item("A")), "duplicate record id"),
        (lambda g: g["edges"].append({"from": "A", "to": "Z", "kind": "needs"}), "Z is not a record id"),
        (lambda g: g["problems"].append({"rule": "spelling", "record": "A", "detail": "x"}), "no penalty for the 'spelling' rule"),
        (lambda g: g.update(complete="yes"), "complete is not a boolean"),
        (lambda g: g["records"].append({"type": "nope", "id": "B", "fields": {}}), "is not an artifact type"),
    ],
)
def test_a_broken_graph_is_refused(change, finding):
    g = copy.deepcopy(GOOD_GRAPH)
    change(g)
    problems = va.check(g, TARGET, GOOD_TASK)
    assert any(finding in p for p in problems), problems


def _write(tmp_path, graph_doc, target_doc, task_doc):
    argv = []
    for name, doc in (("graph", graph_doc), ("target", target_doc), ("task", task_doc)):
        path = tmp_path / f"{name}.json"
        path.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
        argv += [f"--{name}", str(path)]
    return argv


def test_the_cli_prints_the_verdict_and_exits_zero(tmp_path, capsys):
    assert va.main(_write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)) == 0
    verdict = json.loads(capsys.readouterr().out)
    assert verdict["score"] == 1.0 and verdict["rationale"].startswith("t-1: score 1.000")


def test_the_cli_writes_the_verdict_to_out(tmp_path):
    out = tmp_path / "verdict.json"
    assert va.main([*_write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["score"] == 1.0


def test_an_unwritable_out_exits_two(tmp_path, capsys):
    out = tmp_path / "missing-dir" / "verdict.json"
    assert va.main([*_write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK), "--out", str(out)]) == 2
    assert "could not write" in capsys.readouterr().err


def test_a_truncated_input_exits_two_with_no_verdict(tmp_path, capsys):
    argv = _write(tmp_path, '{"contract": "rubrica-graph/v1", "rec', TARGET, GOOD_TASK)
    assert va.main(argv) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "graph at" in captured.err and "not parseable JSON" in captured.err


def test_an_input_that_is_not_an_object_exits_two(tmp_path, capsys):
    assert va.main(_write(tmp_path, "[]", TARGET, GOOD_TASK)) == 2
    assert "not an object" in capsys.readouterr().err


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_an_unreadable_input_exits_two(tmp_path, capsys):
    argv = _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK)
    path = tmp_path / "task.json"
    path.chmod(0o000)
    try:
        assert va.main(argv) == 2
    finally:
        path.chmod(0o644)
    assert "could not be read" in capsys.readouterr().err


def _isolated(script, tmp_path, argv):
    # -I ignores PYTHON* variables and the user site; -S skips site-packages, so
    # only the standard library is importable -- rubrica included is not.
    return subprocess.run(
        [sys.executable, "-I", "-S", str(script), *argv],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )


def test_the_verifier_runs_with_the_standard_library_alone(tmp_path):
    script = tmp_path / "verify_artifacts.py"
    shutil.copyfile(Path(va.__file__), script)
    proc = _isolated(script, tmp_path, _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["score"] == 1.0


def test_the_isolated_run_would_catch_a_third_party_import(tmp_path):
    # The other direction, measured: the same harness fails on a non-stdlib
    # import, so the test above is a guard and not a run that cannot fail.
    script = tmp_path / "verify_artifacts.py"
    script.write_text("import yaml\n" + Path(va.__file__).read_text(encoding="utf-8"), encoding="utf-8")
    proc = _isolated(script, tmp_path, _write(tmp_path, GOOD_GRAPH, TARGET, GOOD_TASK))
    assert proc.returncode != 0 and "ModuleNotFoundError" in proc.stderr
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd $RUBRICA && uv run pytest -q tests/unit/test_verify_artifacts_contract.py`
Expected: failures, `AttributeError: module ... has no attribute 'check'`.

- [ ] **Step 3: Add the imports**

In `src/rubrica/suite/verify_artifacts.py`, directly after the module docstring and before `CONTRACT = ...`, insert:

```python
import argparse
import json
import math
import sys
from pathlib import Path
```

- [ ] **Step 4: Append the checks and the CLI**

Append to `src/rubrica/suite/verify_artifacts.py`:

```python
def _is_weight(value):
    """A real, finite, non-negative number. True is not a weight, and neither is NaN."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def _is_count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _strings(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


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
        for key in ("required_fields", "vocabulary_fields"):
            if key in at and not _strings(at[key]):
                found.append(f"target artifact type {name!r}: {key} is not a list of strings")
        enums = at.get("enums", {})
        if not (isinstance(enums, dict) and all(isinstance(v, list) and v for v in enums.values())):
            found.append(
                f"target artifact type {name!r}: enums does not map each field to a non-empty list"
            )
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
    for part in ("has", "lacks"):
        value = selector.get(part, {})
        if not (isinstance(value, dict) and all(isinstance(v, list) for v in value.values())):
            found.append(f"{where}: {part} must map fields to lists of values")
    if "reached_by" in selector:
        by = selector["reached_by"]
        if not isinstance(by, dict):
            found.append(f"{where}: reached_by must be an object")
        else:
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
    kind = a.get("kind")
    if kind not in KINDS:
        return [
            *found,
            f"{where}: unknown assertion kind {kind!r}; the vocabulary is closed ({', '.join(KINDS)})",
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
    found = []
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
        if not (isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("fields"), dict)):
            found.append(f"records[{i}] needs a string id and a fields object")
            continue
        if not (isinstance(r.get("type"), str) and r["type"] in types):
            found.append(f"records[{i}] ({r['id']}): type {r.get('type')!r} is not an artifact type")
        if r["id"] in ids:
            found.append(f"records[{i}]: duplicate record id {r['id']!r}")
        ids.add(r["id"])
    edges = graph.get("edges")
    if not isinstance(edges, list):
        found.append("record graph edges is not a list")
        edges = []
    for i, e in enumerate(edges):
        if not (isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("from", "to", "kind"))):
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
        if not (isinstance(p, dict) and all(isinstance(p.get(k), str) for k in ("rule", "record", "detail"))):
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
    """-> (document, problems). A file that cannot be read or parsed is a problem."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"{what} at {path} could not be read: {exc}"]
    try:
        return json.loads(text), []
    except ValueError as exc:
        return None, [f"{what} at {path} is not parseable JSON: {exc}"]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--graph", required=True, help="the record graph the target's parser wrote")
    parser.add_argument("--target", required=True, help="the target pack's target.json")
    parser.add_argument("--task", required=True, help="the task's assertions")
    parser.add_argument("--out", help="write the verdict to this file instead of stdout")
    args = parser.parse_args(argv)

    docs, problems = {}, []
    for what in ("graph", "target", "task"):
        docs[what], found = read_json(getattr(args, what), what)
        problems += found
    if not problems:
        problems = check(docs["graph"], docs["target"], docs["task"])
    if problems:
        # Exit 2 and write no verdict: a missing score reads as a refusal, where a
        # written 0 would read as a failed agent.
        print("verify_artifacts.py: " + "; ".join(problems), file=sys.stderr)
        return 2

    verdict = score_graph(docs["graph"], docs["target"], docs["task"])
    verdict["rationale"] = rationale(verdict)
    text = json.dumps(verdict, indent=2, sort_keys=True) + "\n"
    if args.out is None:
        sys.stdout.write(text)
        return 0
    try:
        Path(args.out).write_text(text, encoding="utf-8")
    except OSError as exc:
        print(f"verify_artifacts.py: could not write {args.out}: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 5: Run the tests to see them pass**

Run: `cd $RUBRICA && uv run pytest -q tests/unit/test_verify_artifacts_contract.py tests/unit/test_verify_artifacts_score.py tests/unit/test_verify_artifacts_kinds.py tests/unit/test_verify_artifacts_select.py`
Expected: all pass.

- [ ] **Step 6: Lint, format, commit**

```bash
cd $RUBRICA
uv run ruff format src/rubrica/suite/verify_artifacts.py tests/unit/test_verify_artifacts_contract.py
uv run ruff check src/rubrica/suite/verify_artifacts.py tests/unit/test_verify_artifacts_contract.py
git add src/rubrica/suite/verify_artifacts.py tests/unit/test_verify_artifacts_contract.py
git commit -S -s -m "feat(suite): Refuse unreadable artifact-verifier inputs and run on the stdlib alone" \
  -m "check() reads the target first, then the task and the graph against it, and the CLI exits 2 with no verdict on any problem, as verify.py does. A test runs a copy of the file with -I -S, so only the standard library is importable, and a second test shows that harness failing on a third-party import." \
  -m "Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>"
```

**Note, after review.** The task review added two fix commits, so the code above is no longer the final code;
the branch is. The fixes are:

- each kind's assertion keys are closed, and so are `reached_by`'s;
- `--out` is removed before the inputs are read and written atomically, and an `--out` that names an input is
  refused;
- a safety net turns any unforeseen error into exit 2;
- weights must be finite and so must their sums;
- an acceptance test, a static stdlib-import check and the stream checks were added.

---

### Task 5: The epic-creator target pack (outside the repository)

**Files (all in `$A1`, not in git):**
- Create: `pack/epic-creator/target.json`, `pack/epic-creator/parse_output.py`, `load.py`, `pytest.ini`, `tests/helpers.py`
- Test: `tests/test_parse_output.py`

**Interfaces:**
- Consumes: `check` (Task 4), loaded by path through `load.verifier()`.
- Produces: `parse(files: dict[str, str], strat: str) -> dict` (a `rubrica-graph/v1` graph). Record types `epic-task` (id = file name without `.md`), `decomposition-summary` (id `<strat>-decomposition`), `decomposition-review` (id `<strat>-decomp-review`). Derived epic fields `traces` (sorted HLR ids), `is_branch`, `branch` (branch epics only), `general`. Edge kinds `dependencies`, `gated_by`. Problem rules `missing_fields`, `dangling`, `count`, `cpl`.
- `load.py`: `path(name)`, `verifier()`, `epicbench()`, `parser()`, `target()`, `PACK`.
- `tests/helpers.py`: `S`, `epic(key, *, hlrs=(), deps=(), comp="Dashboard", team="T", typ="Implementation", prio="P0", extra=None)`, `plan(*epics, summary=None, review=True, complete=True)`.

- [ ] **Step 1: Write `target.json`**

Create `$A1/pack/epic-creator/target.json`:

```json
{
  "contract": "rubrica-target/v1",
  "target": "epic-creator",
  "source": "ported from epicbench/v1 verify_epic.py: REQUIRED_EPIC_FIELDS, TYPES, PRIORITIES, RULE_PENALTY, COUNT_PENALTY, RULE_CAP",
  "main_type": "epic-task",
  "artifact_types": {
    "epic-task": {
      "role": "output",
      "path": "artifacts/epic-tasks/{strat_id}-E{nnn}.md, or {strat_id}-BRANCH-{letter}-E{nnn}.md for a branch epic",
      "id": "the file name without .md",
      "references": {"dependencies": "a list of epic ids", "gated_by": "one epic id"},
      "derived_fields": {
        "traces": "the HLR ids listed in the body's HLR Traceability section (the whole body if it has none)",
        "is_branch": "the file name has -BRANCH-<letter>-",
        "branch": "that letter, on branch epics only",
        "general": "type Implementation with no implementation_type"
      },
      "required_fields": ["epic_id", "title", "parent_strat", "component", "team", "type", "priority"],
      "enums": {"type": ["Implementation", "Investigation"], "priority": ["P0", "P1", "P2"]},
      "vocabulary_fields": ["component"]
    },
    "decomposition-summary": {
      "role": "output",
      "path": "artifacts/epic-tasks/{strat_id}-decomposition.md",
      "id": "{strat_id}-decomposition"
    },
    "decomposition-review": {
      "role": "output",
      "path": "artifacts/epic-reviews/{strat_id}-decomp-review.md",
      "id": "{strat_id}-decomp-review"
    }
  },
  "acyclic_edges": ["dependencies"],
  "penalties": {"missing_fields": 0.1, "vocabulary": 0.1, "enum": 0.1, "dangling": 0.1, "count": 0.05, "cpl": 0.05},
  "caps": {"missing_fields": 0.3, "vocabulary": 0.3, "enum": 0.2, "dangling": 0.2}
}
```

- [ ] **Step 2: Write `load.py`, `pytest.ini` and the test helpers**

Create `$A1/load.py`:

```python
"""Where A1 finds the two scorers and the pack.

Every location comes from the environment, so no local path is written into a
file: RUBRICA (the Rubrica checkout), EPICBENCH (the epicbench/v1 directory) and
RUNS (the stored runs). The pack sits beside this file.
"""

from __future__ import annotations

import functools
import importlib.util
import json
import os
import sys
from pathlib import Path

PACK = Path(__file__).resolve().parent / "pack" / "epic-creator"


def path(name):
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is not set; see the Paths block of the S1 plan")
    return Path(value)


def _module(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up while a class is built
    spec.loader.exec_module(module)
    return module


@functools.cache
def verifier():
    return _module("verify_artifacts", path("RUBRICA") / "src" / "rubrica" / "suite" / "verify_artifacts.py")


@functools.cache
def epicbench():
    return _module("verify_epic", path("EPICBENCH") / "verify_epic.py")


@functools.cache
def parser():
    return _module("parse_output", PACK / "parse_output.py")


@functools.cache
def target():
    return json.loads((PACK / "target.json").read_text(encoding="utf-8"))
```

Create `$A1/pytest.ini`:

```ini
[pytest]
testpaths = tests
pythonpath = .
```

Create `$A1/tests/helpers.py`:

```python
"""Small epic-creator plans, built the way epicbench's own tests build them."""

from __future__ import annotations

import yaml

S = "RHAISTRAT-9999"


def epic(key, *, hlrs=(), deps=(), comp="Dashboard", team="T", typ="Implementation", prio="P0", extra=None):
    fm = {
        "epic_id": f"{S}-{key}",
        "title": key,
        "parent_strat": S,
        "component": comp,
        "team": team,
        "type": typ,
        "priority": prio,
        "dependencies": [f"{S}-{d}" for d in deps],
    }
    fm.update(extra or {})
    trace = "\n".join(f"- {h}" for h in hlrs)
    return f"artifacts/epic-tasks/{S}-{key}.md", f"---\n{yaml.safe_dump(fm)}---\n\n## HLR Traceability\n\n{trace}\n"


def plan(*epics, summary=None, review=True, complete=True):
    out = dict(epics)
    sfm = {
        "parent_strat": S,
        "epic_count": len(epics),
        "critical_path_length": 1,
        "decompose_complete": complete,
        **(summary or {}),
    }
    out[f"artifacts/epic-tasks/{S}-decomposition.md"] = f"---\n{yaml.safe_dump(sfm)}---\n"
    if review:
        out[f"artifacts/epic-reviews/{S}-decomp-review.md"] = "---\nscore: 8\n---\n"
    return out
```

- [ ] **Step 3: Write the failing parser tests**

Create `$A1/tests/test_parse_output.py`:

```python
"""The epic-creator parser reads files the way verify_epic.py does."""

from __future__ import annotations

import load
from helpers import S, epic, plan

P = load.parser()
VA = load.verifier()


def records(graph, rtype="epic-task"):
    return {r["id"]: r["fields"] for r in graph["records"] if r["type"] == rtype}


def test_an_epic_becomes_a_record_with_its_derived_fields():
    g = P.parse(plan(epic("E001", hlrs=["HLR-2", "HLR-1"], extra={"implementation_type": ""})), S)
    f = records(g)[f"{S}-E001"]
    assert f["traces"] == ["HLR-1", "HLR-2"]
    assert f["is_branch"] is False and "branch" not in f
    assert f["general"] is True
    assert "implementation_type" not in f  # empty, so left out, as verify_epic.py reads it


def test_a_branch_epic_carries_its_letter():
    f = records(P.parse(plan(epic("BRANCH-B-E001", typ="Investigation")), S))[f"{S}-BRANCH-B-E001"]
    assert f["is_branch"] is True and f["branch"] == "B" and f["general"] is False


def test_dependencies_become_edges_and_a_missing_one_a_dangling_problem():
    g = P.parse(plan(epic("E001"), epic("E002", deps=["E001", "E009"])), S)
    assert {"from": f"{S}-E002", "to": f"{S}-E001", "kind": "dependencies"} in g["edges"]
    dangling = {"rule": "dangling", "record": f"{S}-E002", "detail": f"depends on missing epic {S}-E009"}
    assert dangling in g["problems"]


def test_gated_by_is_an_edge_only_as_one_existing_id():
    def gated(value):
        g = P.parse(plan(epic("E001", typ="Investigation"), epic("E002", extra={"gated_by": value})), S)
        return [e for e in g["edges"] if e["kind"] == "gated_by"], g["problems"]

    assert gated(f"{S}-E001")[0] == [{"from": f"{S}-E002", "to": f"{S}-E001", "kind": "gated_by"}]
    assert gated([f"{S}-E001"])[0] == []
    edges, problems = gated(f"{S}-E009")
    assert edges == [] and not [p for p in problems if p["rule"] == "dangling"]


def test_an_unparseable_epic_is_a_missing_fields_problem_and_no_record():
    files = plan(epic("E001"))
    files[f"artifacts/epic-tasks/{S}-E002.md"] = "no frontmatter here\n"
    g = P.parse(files, S)
    assert f"{S}-E002" not in records(g)
    bad = {"rule": "missing_fields", "record": f"{S}-E002", "detail": "frontmatter does not parse"}
    assert bad in g["problems"]


def test_completion_follows_verify_epic():
    assert P.parse(plan(epic("E001")), S)["complete"] is True
    g = P.parse(plan(epic("E001"), review=False), S)
    assert g["complete"] is False and g["incomplete"] == ["no review file with an integer score"]
    g = P.parse(plan(epic("E001"), complete=False), S)
    assert g["incomplete"] == ["summary lacks decompose_complete: true"]
    files = plan(epic("E001"))
    files[f"artifacts/epic-reviews/{S}-decomp-review.md"] = "---\nscore: true\n---\n"
    assert P.parse(files, S)["incomplete"] == ["no review file with an integer score"]


def test_hand_typed_counts_match_either_convention_or_cost_a_problem():
    two = (epic("E001"), epic("E002", deps=["E001"]))
    ok = P.parse(plan(*two, summary={"epic_count": 2, "critical_path_length": 2}), S)
    assert not [p for p in ok["problems"] if p["rule"] in ("count", "cpl")]
    bad = P.parse(plan(*two, summary={"epic_count": 5, "critical_path_length": 7}), S)
    assert sorted(p["rule"] for p in bad["problems"]) == ["count", "cpl"]


def test_a_cycle_skips_the_count_checks():
    looped = plan(epic("E001", deps=["E002"]), epic("E002", deps=["E001"]), summary={"epic_count": 9})
    assert not [p for p in P.parse(looped, S)["problems"] if p["rule"] in ("count", "cpl")]


def test_the_summary_and_the_review_are_records():
    g = P.parse(plan(epic("E001"), summary={"triage": "below-threshold"}), S)
    assert records(g, "decomposition-summary")[f"{S}-decomposition"]["triage"] == "below-threshold"
    assert records(g, "decomposition-review")[f"{S}-decomp-review"] == {"score": 8}


def test_the_graph_passes_the_verifiers_check():
    graph = P.parse(plan(epic("E001"), epic("E002", deps=["E001", "E009"])), S)
    empty = {"contract": "rubrica-artifact/v1", "task_id": "t", "vocabulary": {}, "required": [], "forbidden": []}
    assert VA.check(graph, load.target(), empty) == []
```

- [ ] **Step 4: Run them to see them fail**

Run: `cd $A1 && $PY -m pytest -q tests/test_parse_output.py`
Expected: errors, `FileNotFoundError` or `No such file` for `parse_output.py`.

- [ ] **Step 5: Write the parser**

Create `$A1/pack/epic-creator/parse_output.py`:

```python
"""epic-creator's output parser: the agent's files -> a record graph (rubrica-graph/v1).

Ported from epicbench/v1's verify_epic.py -- parse_frontmatter, traced_hlrs,
_as_list, parse_outputs, longest_chain, _completion and the two count checks of
_validity -- so that acceptance test A1 compares two scorers on one reading of
the same files. Where the two could differ, this file follows verify_epic.py,
and the place says so.

Uses PyYAML, as verify_epic.py does. The verifier that scores the graph is
stdlib-only; only this parser is target code.
"""

from __future__ import annotations

import json
import re

import yaml

GRAPH_CONTRACT = "rubrica-graph/v1"
EPIC, SUMMARY, REVIEW = "epic-task", "decomposition-summary", "decomposition-review"

_FM = re.compile(r"^\s*---\s*\n(.*?\n)---\s*(?:\n|$)", re.DOTALL)
_HEADING = re.compile(r"^\s*(#{1,6}\s+.*|\*\*[^*]+\*\*\s*:?\s*)$")
_HLR = re.compile(r"\bHLR-(\d+)\b")


def parse_frontmatter(text):
    """(mapping, body); ({}, text) when there is no parseable frontmatter block. Verbatim."""
    if not isinstance(text, str):
        return {}, ""
    m = _FM.match(text)
    if not m:
        return {}, text
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}, text[m.end():]
    return (data if isinstance(data, dict) else {}), text[m.end():]


def traced_hlrs(body):
    """HLR ids in the body's "HLR Traceability" section (the whole body without one). Verbatim."""
    lines = body.splitlines()
    start = next((i for i, ln in enumerate(lines) if "hlr traceability" in ln.lower()), None)
    if start is None:
        section = body
    else:
        end = next((j for j in range(start + 1, len(lines)) if _HEADING.match(lines[j])), len(lines))
        section = "\n".join(lines[start:end])
    return {f"HLR-{n}" for n in _HLR.findall(section)}


def as_list(v):
    """verify_epic.py's _as_list, verbatim: a list keeps its non-blank strings (unstripped);
    a string is split on commas."""
    if isinstance(v, list):
        return [x for x in v if isinstance(x, str) and x.strip()]
    if isinstance(v, str) and v.strip():
        return [x.strip() for x in v.split(",") if x.strip()]
    return []


def longest_chain(nodes, deps):
    """Epics on the longest dependency chain within `nodes`; None on a cycle. Verbatim."""
    depth, stack = {}, set()

    def visit(e):
        if e in depth:
            return depth[e]
        if e in stack:
            raise ValueError
        stack.add(e)
        best = 1 + max((visit(t) for t in deps.get(e, []) if t in nodes), default=0)
        stack.discard(e)
        depth[e] = best
        return best

    try:
        return max((visit(e) for e in sorted(nodes)), default=0)
    except ValueError:
        return None


def _jsonable(value):
    """A YAML value as JSON. A date becomes its string, which no seed literal equals,
    just as no seed literal equals the date."""
    try:
        return json.loads(json.dumps(value, default=str, skipkeys=True))
    except (TypeError, ValueError, RecursionError):
        return str(value)


def fields_of(fm):
    """Frontmatter as record fields. An empty value (null, false, 0, "", [], {}) is left
    out: verify_epic.py reads every field as `not fm.get(k)` or `fm.get(k) or None`."""
    return {str(k): _jsonable(v) for k, v in fm.items() if v}


def _member(value, options):
    """`value in options` for a set of ints, without the TypeError an unhashable value raises."""
    return any(value == option for option in options)


def parse(files, strat):
    """{relative path: text} and the task's strategy id -> the record graph."""
    epat = re.compile(r"(" + re.escape(strat) + r"-(BRANCH-[A-Z]-)?E\d{3})\.md$")
    epics, bad = {}, []  # verify_epic.py's Parsed.epics and .unparseable
    summary = review = None  # (frontmatter, path)
    for path, text in sorted((files or {}).items()):
        if not isinstance(text, str):
            continue
        if path.endswith(f"{strat}-decomposition.md"):
            summary = (parse_frontmatter(text)[0], path)
            continue
        if path.endswith(f"{strat}-decomp-review.md"):
            review = (parse_frontmatter(text)[0], path)
            continue
        m = epat.search(path)
        if not m:
            continue
        fm, body = parse_frontmatter(text)
        if not fm:
            bad.append(m.group(1))
            continue
        epics[m.group(1)] = (fm, body, bool(m.group(2)), path)

    records, edges, deps = [], [], {}
    problems = [{"rule": "missing_fields", "record": b, "detail": "frontmatter does not parse"} for b in bad]
    for eid, (fm, body, branch, path) in epics.items():
        f = fields_of(fm)
        # Derived fields win over a frontmatter key of the same name: verify_epic.py reads
        # these from the body and the file name, never from the frontmatter.
        f["traces"] = sorted(traced_hlrs(body))
        f["is_branch"] = branch
        f.pop("branch", None)
        if branch:
            f["branch"] = eid.split("-BRANCH-")[1][0]
        f["general"] = fm.get("type") == "Implementation" and not fm.get("implementation_type")
        records.append({"type": EPIC, "id": eid, "fields": f, "file": path})
        deps[eid] = as_list(fm.get("dependencies"))
    for eid, (fm, _, _, _) in epics.items():
        linked = set()
        for t in deps[eid]:
            if t not in epics:
                problems.append({"rule": "dangling", "record": eid, "detail": f"depends on missing epic {t}"})
            elif t not in linked:
                linked.add(t)
                edges.append({"from": eid, "to": t, "kind": "dependencies"})
        gated_by = fm.get("gated_by")
        # verify_epic.py's `gated` reads gated_by only as one id string, and never
        # penalises one that names a missing epic; neither does this parser.
        if isinstance(gated_by, str) and gated_by in epics:
            edges.append({"from": eid, "to": gated_by, "kind": "gated_by"})

    # The two hand-typed counts, checked only on an acyclic plan: verify_epic.py returns
    # validity 0 on a cycle before it reaches them.
    main = [eid for eid, e in epics.items() if not e[2]]
    if longest_chain(set(epics), deps) is not None:
        s = summary[0] if summary else {}
        counts = {len(epics), len(main)}
        if not _member(s.get("epic_count"), counts):
            problems.append({"rule": "count", "record": f"{strat}-decomposition",
                             "detail": f"summary epic_count {s.get('epic_count')!r} matches neither "
                                       f"convention {sorted(counts)}"})
        main_ids = set(main) or set(epics)
        chains = {longest_chain(main_ids, deps), longest_chain(set(epics), deps)}
        if not _member(s.get("critical_path_length"), chains):
            problems.append({"rule": "cpl", "record": f"{strat}-decomposition",
                             "detail": f"summary critical_path_length {s.get('critical_path_length')!r} "
                                       f"matches neither convention {sorted(c for c in chains if c is not None)}"})

    incomplete = []
    sfm = summary[0] if summary else None
    if not sfm:
        incomplete.append("no decomposition summary")
    elif sfm.get("decompose_complete") is not True:
        incomplete.append("summary lacks decompose_complete: true")
    if not epics:
        incomplete.append("no parseable epic file")
    rfm = review[0] if review else None
    score = rfm.get("score") if rfm else None
    if not rfm or not isinstance(score, int) or isinstance(score, bool):
        incomplete.append("no review file with an integer score")

    if summary is not None:
        records.append({"type": SUMMARY, "id": f"{strat}-decomposition", "fields": fields_of(summary[0]),
                        "file": summary[1]})
    if review is not None:
        records.append({"type": REVIEW, "id": f"{strat}-decomp-review", "fields": fields_of(review[0]),
                        "file": review[1]})
    return {"contract": GRAPH_CONTRACT, "records": records, "edges": edges, "problems": problems,
            "complete": not incomplete, "incomplete": incomplete}
```

- [ ] **Step 6: Run the tests to see them pass**

Run: `cd $A1 && RUBRICA=$RUBRICA EPICBENCH=$EPICBENCH $PY -m pytest -q tests/test_parse_output.py`
Expected: all pass.

---

### Task 6: The translator (outside the repository)

**Files:**
- Create: `$A1/translate.py`
- Test: `$A1/tests/test_translate.py`

**Interfaces:**
- Consumes: `parse` (Task 5), `evaluate`, `Graph`, `check` (Tasks 2, 4), epicbench's `parse_outputs`, `_evaluate`, `FACTS`.
- Produces: `translate_fact(fact) -> dict` (kind + parameters, no id or weight), `translate(contract) -> dict` (a `rubrica-artifact/v1` task), `KINDS` (fact kind -> function).

- [ ] **Step 1: Write the failing tests**

Create `$A1/tests/test_translate.py`:

```python
"""Each epicbench fact kind's translation agrees with verify_epic.py, in both directions."""

from __future__ import annotations

import pytest

import load
import translate
from helpers import S, epic, plan

VE, VA, P = load.epicbench(), load.verifier(), load.parser()


def both(files, fact):
    ours = VA.evaluate(VA.Graph(P.parse(files, S)), translate.translate_fact(fact), "epic-task")[0]
    theirs = VE._evaluate(VE.parse_outputs(files, S), fact)
    return ours, theirs


DOCS = {"implementation_type": "docs-authoring"}
CASES = [
    ("traced", {"kind": "traced", "hlr": "HLR-1"},
     plan(epic("E001", hlrs=["HLR-1"])), plan(epic("E001", hlrs=["HLR-2"]))),
    ("traced-priority", {"kind": "traced", "hlr": "HLR-1", "priority_at_least": "P1"},
     plan(epic("E001", hlrs=["HLR-1"], prio="P1")), plan(epic("E001", hlrs=["HLR-1"], prio="P2"))),
    ("separate", {"kind": "separate", "hlrs": ["HLR-1", "HLR-2"]},
     plan(epic("E001", hlrs=["HLR-1"]), epic("E002", hlrs=["HLR-2"])),
     plan(epic("E001", hlrs=["HLR-1", "HLR-2"]))),
    ("together", {"kind": "together", "hlrs": ["HLR-1", "HLR-2"]},
     plan(epic("E001", hlrs=["HLR-1", "HLR-2"])),
     plan(epic("E001", hlrs=["HLR-1"]), epic("E002", hlrs=["HLR-2"]))),
    ("component-all", {"kind": "component", "hlr": "HLR-1", "any_of": ["KServe"]},
     plan(epic("E001", hlrs=["HLR-1"], comp="KServe")),
     plan(epic("E001", hlrs=["HLR-1"], comp="KServe"), epic("E002", hlrs=["HLR-1"]))),
    ("component-any", {"kind": "component", "hlr": "HLR-1", "any_of": ["KServe"], "mode": "any"},
     plan(epic("E001", hlrs=["HLR-1"], comp="KServe"), epic("E002", hlrs=["HLR-1"])),
     plan(epic("E001", hlrs=["HLR-1"]))),
    ("team", {"kind": "team", "hlr": "HLR-1", "any_of": ["T"]},
     plan(epic("E001", hlrs=["HLR-1"])), plan(epic("E001", hlrs=["HLR-1"], team="U"))),
    ("team_present", {"kind": "team_present", "team": "U"},
     plan(epic("E001", team="U")), plan(epic("E001"))),
    ("gated", {"kind": "gated", "hlr": "HLR-1"},
     plan(epic("E001", typ="Investigation"),
          epic("E002", hlrs=["HLR-1"], deps=["E001"], extra={"gated_by": f"{S}-E001"})),
     plan(epic("E001", typ="Investigation"), epic("E002", hlrs=["HLR-1"], extra={"gated_by": f"{S}-E001"}))),
    ("investigations", {"kind": "investigations", "min": 1, "max": 1},
     plan(epic("E001", typ="Investigation"), epic("E002")),
     plan(epic("E001", typ="Investigation"), epic("E002", typ="Investigation"))),
    ("impl_type_present", {"kind": "impl_type_present", "impl_type": "docs-authoring"},
     plan(epic("E001", extra=DOCS)), plan(epic("E001"))),
    ("docs_last", {"kind": "docs_last"},
     plan(epic("E001"), epic("E002", deps=["E001"], extra=DOCS)),
     plan(epic("E001"), epic("E002", extra=DOCS))),
    ("depends", {"kind": "depends", "before": "HLR-1", "after": "HLR-2"},
     plan(epic("E001", hlrs=["HLR-1"]), epic("E002", hlrs=["HLR-2"], deps=["E001"])),
     plan(epic("E001", hlrs=["HLR-1"]), epic("E002", hlrs=["HLR-2"]))),
    ("edge", {"kind": "edge", "from": "general", "to": "docs-authoring"},
     plan(epic("E001", deps=["E002"]), epic("E002", extra=DOCS)),
     plan(epic("E001"), epic("E002", deps=["E001"], extra=DOCS))),
    ("triage-value", {"kind": "triage", "value": "below-threshold"},
     plan(epic("E001"), summary={"triage": "below-threshold"}),
     plan(epic("E001"), epic("E002"), summary={"triage": "below-threshold"})),
    ("triage-none", {"kind": "triage", "value": None},
     plan(epic("E001"), epic("E002")),
     plan(epic("E001"), epic("E002"), summary={"triage": "below-threshold"})),
    ("epic_count", {"kind": "epic_count", "min": 2, "max": 3},
     plan(epic("E001"), epic("E002")), plan(epic("E001"))),
    ("epic_present", {"kind": "epic_present", "component": "KServe", "type": "Investigation"},
     plan(epic("E001", comp="KServe", typ="Investigation")), plan(epic("E001", comp="KServe"))),
    ("inv_deps", {"kind": "inv_deps", "hlr": "HLR-1", "min": 2},
     plan(epic("E001", typ="Investigation"), epic("E002", typ="Investigation"),
          epic("E003", hlrs=["HLR-1"], deps=["E001", "E002"])),
     plan(epic("E001", typ="Investigation"), epic("E002", typ="Investigation"),
          epic("E003", hlrs=["HLR-1"], deps=["E001"]))),
    ("priority-hlr", {"kind": "priority", "hlr": "HLR-1", "value": "P0"},
     plan(epic("E001", hlrs=["HLR-1"])), plan(epic("E001", hlrs=["HLR-1"], prio="P1"))),
    ("priority-component",
     {"kind": "priority", "component": "KServe", "prerequisite_of": "Dashboard", "value": "P0"},
     plan(epic("E001", comp="KServe"), epic("E002", deps=["E001"])),
     plan(epic("E001", comp="KServe", prio="P1"), epic("E002", deps=["E001"]))),
    ("impl_type_priority", {"kind": "impl_type_priority", "impl_type": "docs-authoring", "value": "P2"},
     plan(epic("E001", prio="P2", extra=DOCS)), plan(epic("E001", extra=DOCS))),
    ("component_depends", {"kind": "component_depends", "before": "KServe", "after": "Dashboard"},
     plan(epic("E001", comp="KServe"), epic("E002", deps=["E001"])),
     plan(epic("E001", comp="KServe"), epic("E002"))),
    ("branches", {"kind": "branches", "min": 2},
     plan(epic("E001"), epic("BRANCH-A-E001"), epic("BRANCH-B-E001")),
     plan(epic("E001"), epic("BRANCH-A-E001"), epic("BRANCH-A-E002"))),
    ("main_on_branch", {"kind": "main_on_branch"},
     plan(epic("E001", deps=["BRANCH-A-E001"]), epic("BRANCH-A-E001")),
     plan(epic("E001"), epic("BRANCH-A-E001"))),
]


@pytest.mark.parametrize("name, fact, holds, fails", CASES, ids=[c[0] for c in CASES])
def test_each_kind_agrees_with_verify_epic_in_both_directions(name, fact, holds, fails):
    assert both(holds, fact) == (True, True)
    assert both(fails, fact) == (False, False)


def test_every_fact_kind_has_a_translation_and_a_case():
    assert set(translate.KINDS) == set(VE.FACTS)
    assert {c[1]["kind"] for c in CASES} == set(VE.FACTS)


def test_a_translated_contract_passes_the_verifiers_check():
    contract = {
        "id": "eb-x",
        "strat_id": S,
        "valid_components": ["Dashboard", "KServe"],
        "facts": {
            "required": [{"id": f"r{i}", **c[1]} for i, c in enumerate(CASES)],
            "forbidden": [{"id": "f1", "kind": "main_on_branch"}],
        },
    }
    task = translate.translate(contract)
    assert VA.check(P.parse(plan(epic("E001")), S), load.target(), task) == []
    assert task["required"][0]["weight"] == 1.0 and task["forbidden"][0]["weight"] == 0.5
    assert task["vocabulary"] == {"epic-task": {"component": ["Dashboard", "KServe"]}}
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd $A1 && RUBRICA=$RUBRICA EPICBENCH=$EPICBENCH $PY -m pytest -q tests/test_translate.py`
Expected: `ModuleNotFoundError: No module named 'translate'`.

- [ ] **Step 3: Write the translator**

Create `$A1/translate.py`:

```python
"""epicbench/v1 contracts -> rubrica-artifact/v1 tasks, one function per fact kind.

Each function reproduces verify_epic.py's predicate of the same name exactly; the
docstring of the matching _f_<kind> there is the specification. Every value taken
from the seed goes into `where` as a one-item list, so a list-valued seed value
is compared whole, as verify_epic.py's == compares it. A1 checks the table on
every stored output; tests/test_translate.py checks each kind both ways.
"""

from __future__ import annotations

TASK_CONTRACT = "rubrica-artifact/v1"
SUMMARY = "decomposition-summary"
RANK = {"P0": 0, "P1": 1, "P2": 2}
INVESTIGATION = {"where": {"type": "Investigation"}}
NOT_DOCS = {"implementation_type": "docs-authoring"}
DEPS = ["dependencies"]


def _impl(where=None, has=None, lacks=None):
    """tracing(implementation_only=True): Implementations that are not docs-authoring."""
    sel = {"where": {"type": "Implementation", **(where or {})}, "not_where": dict(NOT_DOCS)}
    if has:
        sel["has"] = {"traces": list(has)}
    if lacks:
        sel["lacks"] = {"traces": list(lacks)}
    return sel


def _main(**where):
    """main_plan(): epics not on a branch."""
    return {"where": {"is_branch": False, **where}}


def _kind(kind):
    """_impl_match(): "general" is the derived field; anything else is an implementation_type."""
    return {"where": {"general": True}} if kind == "general" else {"where": {"implementation_type": [kind]}}


def _count(sel, low=1, high=None):
    a = {"kind": "count", "select": sel, "min": low}
    if high is not None:
        a["max"] = high
    return a


def _every(sel, field, values, quantifier="every"):
    return {"kind": "every", "select": sel, "field": field, "any_of": list(values), "quantifier": quantifier}


def _reach(src, dst, via, path, from_q, to_q):
    return {"kind": "reach", "from": src, "to": dst, "via": via, "path": path,
            "from_quantifier": from_q, "to_quantifier": to_q}


def _narrow(f):
    """The `component` and `without` narrowing gated and inv_deps share."""
    where = {"component": [f["component"]]} if "component" in f else None
    return where, f.get("without") or None


def _traced(f):
    sel = {"has": {"traces": [f["hlr"]]}}
    if "priority_at_least" in f:
        want = RANK[f["priority_at_least"]]
        sel["where"] = {"priority": [p for p, r in RANK.items() if r <= want]}
    return _count(sel)


def _separate(f):
    a, b = f["hlrs"]
    return {"kind": "differ", "a": {"has": {"traces": [a]}}, "b": {"has": {"traces": [b]}}}


def _together(f):
    return _count({"has": {"traces": list(f["hlrs"])}})


def _component(f):
    quantifier = "some" if f.get("mode") == "any" else "every"
    return _every(_impl(has=[f["hlr"]]), "component", f["any_of"], quantifier)


def _team(f):
    return _every(_impl(has=[f["hlr"]]), "team", f["any_of"])


def _team_present(f):
    return _count({"where": {"team": [f["team"]]}})


def _gated(f):
    where, without = _narrow(f)
    sel = _impl(where=where, has=[f["hlr"]] if "hlr" in f else None, lacks=without)
    return _reach(sel, INVESTIGATION, ["gated_by", "dependencies"], "direct", "every", "some")


def _investigations(f):
    return _count(_main(type="Investigation"), f.get("min", 0), f.get("max"))


def _impl_type_present(f):
    where = {"implementation_type": [f["impl_type"]]}
    if "component" in f:
        where["component"] = [f["component"]]
    return _count({"where": where})


def _docs_last(f):
    impls = {"where": {"is_branch": False, "type": "Implementation"}, "not_where": dict(NOT_DOCS)}
    return _reach(_main(implementation_type="docs-authoring"), impls, DEPS, "transitive", "every", "all")


def _depends(f):
    after = _impl(has=[f["after"]], lacks=f.get("without") or None)
    return _reach(after, _impl(has=[f["before"]]), DEPS, "transitive", "some", "some")


def _edge(f):
    return _reach(_kind(f["from"]), _kind(f["to"]), DEPS, "direct", "some", "some")


def _triage(f):
    if f["value"] in (None, "none"):
        triage_set = _count({"type": SUMMARY, "not_where": {"triage": None}}, 0, 0)
        return {"kind": "all_of", "of": [triage_set, _count(_main(), 2)]}
    return {"kind": "all_of", "of": [_every({"type": SUMMARY}, "triage", [f["value"]]), _count(_main(), 1, 1)]}


def _epic_count(f):
    return _count(_main(), f.get("min", 0), f.get("max"))


MATCH_FIELDS = {"component": "component", "team": "team", "type": "type",
                "impl_type": "implementation_type", "priority": "priority"}


def _epic_present(f):
    return _count({"where": {fld: [f[k]] for k, fld in MATCH_FIELDS.items() if k in f}})


def _inv_deps(f):
    where, without = _narrow(f)
    sel = _impl(where=where, has=[f["hlr"]], lacks=without)
    return _reach(sel, INVESTIGATION, DEPS, "transitive", "every", {"at_least": f["min"]})


def _priority(f):
    if "component" in f:
        sel = {"where": {"component": [f["component"]]}}
        if f.get("prerequisite_of"):
            sel["reached_by"] = {"from": {"where": {"component": [f["prerequisite_of"]]}},
                                 "via": DEPS, "path": "transitive"}
    else:
        sel = {"has": {"traces": [f["hlr"]]}}
        if f.get("without"):
            sel["lacks"] = {"traces": [f["without"]]}
    return _every(sel, "priority", [f["value"]])


def _impl_type_priority(f):
    return _every({"where": {"implementation_type": [f["impl_type"]]}}, "priority", [f["value"]])


def _component_depends(f):
    src = {"where": {"type": "Implementation", "component": [f["after"]]}}
    return _reach(src, {"where": {"component": [f["before"]]}}, DEPS, "transitive", "every", "some")


def _branches(f):
    return {"kind": "distinct_values", "select": {"where": {"is_branch": True}}, "field": "branch",
            "min": f.get("min", 2)}


def _main_on_branch(f):
    return _reach(_main(), {"where": {"is_branch": True}}, DEPS, "direct", "some", "some")


KINDS = {
    "traced": _traced, "separate": _separate, "together": _together, "component": _component,
    "team": _team, "team_present": _team_present, "gated": _gated, "investigations": _investigations,
    "impl_type_present": _impl_type_present, "docs_last": _docs_last, "depends": _depends,
    "edge": _edge, "triage": _triage, "epic_count": _epic_count, "epic_present": _epic_present,
    "inv_deps": _inv_deps, "priority": _priority, "impl_type_priority": _impl_type_priority,
    "component_depends": _component_depends, "branches": _branches, "main_on_branch": _main_on_branch,
}


def translate_fact(fact):
    if fact["kind"] not in KINDS:
        raise ValueError(f"unknown epicbench fact kind {fact['kind']!r} in fact {fact.get('id')!r}")
    return KINDS[fact["kind"]](fact)


def translate(contract):
    """One epicbench contract -> one task. Weights default as verify_epic.py's do."""

    def one(f, default_weight):
        return {"id": f["id"], "weight": float(f.get("weight", default_weight)),
                "rationale": f"{f['kind']}: {f.get('rationale', '')}", **translate_fact(f)}

    facts = contract.get("facts") or {}
    return {
        "contract": TASK_CONTRACT,
        "task_id": contract["id"],
        "vocabulary": {"epic-task": {"component": list(contract.get("valid_components") or [])}},
        "required": [one(f, 1.0) for f in facts.get("required", [])],
        "forbidden": [one(f, 0.5) for f in facts.get("forbidden", [])],
    }
```

- [ ] **Step 4: Run the tests to see them pass**

Run: `cd $A1 && RUBRICA=$RUBRICA EPICBENCH=$EPICBENCH $PY -m pytest -q tests/test_translate.py tests/test_parse_output.py`
Expected: all pass. A case that fails on one side only is a translation defect: fix `translate.py` (or the parser), never the case's expected value.

---

### Task 7: A1, the acceptance run (outside the repository)

**Files:**
- Create: `$A1/a1.py`
- Test: `$A1/tests/test_a1.py`
- Output: `$A1/report/report.json`, `$A1/report/summary.md`

**Interfaces:**
- Consumes: `load.*`, `translate.translate`, `parse`, `check`, `score_graph` and its verdict keys (Task 3), epicbench's `score_files` and its `Verdict` (`score`, `completion`, `validity`, `facts`, `required`, `forbidden` as `(id, held, weight)`).
- Produces: `probe_outputs(epicbench)`, `rollout_outputs(runs, test)`, each yielding `(source, task, where, files)`; `compare(...) -> row`; exit 0 only when no output disagrees.

- [ ] **Step 1: Write the failing test for the exclusion rule**

Create `$A1/tests/test_a1.py`:

```python
"""A1 reads exactly the rollouts it may: train and val epicbench tasks, never a test window."""

from __future__ import annotations

import a1


def test_rollouts_skip_test_tasks_test_windows_and_other_datasets(tmp_path):
    for rel in (
        "meter_seed/1/harness_runs/r1/cases/eb-001/artifacts/x.md",
        "meter_seed/1/harness_runs/r1/cases/eb-005/artifacts/x.md",
        "search/2/test_window/harness_runs/r2/cases/eb-001/artifacts/x.md",
        "search/2/harness_runs/r3/cases/case-900/artifacts/x.md",
    ):
        path = tmp_path / rel
        path.parent.mkdir(parents=True)
        path.write_text("x", encoding="utf-8")
    got = [(task, where, sorted(files)) for _, task, where, files in a1.rollout_outputs(tmp_path, {"eb-005"})]
    assert got == [("eb-001", "meter_seed/1/harness_runs/r1", ["artifacts/x.md"])]


def test_a_case_with_no_artifacts_is_an_empty_output(tmp_path):
    (tmp_path / "m/harness_runs/r1/cases/eb-002").mkdir(parents=True)
    assert [files for *_, files in a1.rollout_outputs(tmp_path, set())] == [{}]
```

- [ ] **Step 2: Run it to see it fail**

Run: `cd $A1 && $PY -m pytest -q tests/test_a1.py`
Expected: `ModuleNotFoundError: No module named 'a1'`.

- [ ] **Step 3: Write the runner**

Create `$A1/a1.py`:

```python
"""Acceptance test A1: the artifact verifier reproduces epicbench/v1's score on every stored output.

    python a1.py --out <report dir>     (RUBRICA, EPICBENCH and RUNS set; see load.py)

Inputs, read-only:
- the gate probes, $EPICBENCH/build/eb-*/outputs/<probe>/, for all 30 tasks (authored, not agent output);
- the stored rollouts, $RUNS/**/harness_runs/<run>/cases/eb-*/, of train and val tasks only. Every
  test_window directory is skipped, and so is every rollout of a test-split task in any run: the seed is
  not scored on the test split again, and re-scoring a stored test rollout would be exactly that. A case
  that is not an epicbench task (the real dataset) is never opened.

For each output, epicbench's score_files(files, contract) is set against parse -> translate -> score_graph,
both on the task's current contract. A1 passes when score, completion, validity and facts agree within
1e-9 on every output and, on outputs without a dependency cycle, every fact's held value agrees too.
Writes report.json (a row per output) and summary.md; exits 1 on any disagreement.
"""

from __future__ import annotations

import argparse
import itertools
import json
from collections import Counter
from pathlib import Path

import yaml

import load
import translate

TOL = 1e-9


def probe_outputs(epicbench):
    for task_dir in sorted((epicbench / "build").glob("eb-*")):
        for probe in sorted(p for p in (task_dir / "outputs").iterdir() if p.is_dir()):
            # Read as epicbench's gate.py reads them.
            files = {str(p.relative_to(probe)): p.read_text() for p in sorted(probe.rglob("*")) if p.is_file()}
            yield "probe", task_dir.name, probe.name, files


def rollout_outputs(runs, test):
    for harness_runs in sorted(runs.glob("**/harness_runs")):
        if "test_window" in harness_runs.parts:
            continue
        for run in sorted(p for p in harness_runs.iterdir() if p.is_dir()):
            cases = run / "cases"
            if not cases.is_dir():
                continue
            for case in sorted(p for p in cases.iterdir() if p.is_dir()):
                if not case.name.startswith("eb-") or case.name in test:
                    continue
                root = case / "artifacts"
                # Read as epicbench's rescore.py reads them.
                files = ({str(p.relative_to(case)): p.read_text(errors="replace")
                          for p in sorted(root.rglob("*")) if p.is_file()} if root.is_dir() else {})
                yield "rollout", case.name, str(run.relative_to(runs)), files


def compare(ve, va, parser, target, contract, files):
    try:
        theirs = ve.score_files(files, contract)
    except Exception as exc:  # a crash in the reference is a finding, never a pass
        return {"error": f"epicbench raised {type(exc).__name__}: {exc}"}
    graph = parser.parse(files, contract["strat_id"])
    task = translate.translate(contract)
    refused = va.check(graph, target, task)
    if refused:
        return {"error": "the verifier refused its inputs: " + "; ".join(refused)}
    ours = va.score_graph(graph, target, task)
    diffs = [
        f"{name}: epicbench {a!r}, rubrica {b!r}"
        for name, a, b in (
            ("score", theirs.score, ours["score"]),
            ("completion", theirs.completion, ours["completion"]),
            ("validity", theirs.validity, ours["validity"]),
            ("facts", theirs.facts, ours["facts"]),
        )
        if abs(a - b) > TOL
    ]
    if ours["cycle"] is None:
        for side, their_rows, our_rows in (("required", theirs.required, ours["required"]),
                                           ("forbidden", theirs.forbidden, ours["forbidden"])):
            for (fid, held, _), row in zip(their_rows, our_rows, strict=True):
                if fid != row["id"] or bool(held) != row["held"]:
                    diffs.append(f"{side} {fid}: epicbench {bool(held)}, rubrica {row['held']} ({row['detail']})")
    return {"epicbench": theirs.score, "rubrica": ours["score"], "cycle": ours["cycle"], "diffs": diffs}


def summary(rows, bad):
    by = Counter(r["source"] for r in rows)
    scored = [r for r in rows if "diffs" in r]
    exact = sum(1 for r in scored if r["epicbench"] == r["rubrica"])
    worst = max((abs(r["epicbench"] - r["rubrica"]) for r in scored), default=0.0)
    lines = [
        "# A1: the artifact verifier against epicbench/v1",
        "",
        f"- outputs: {len(rows)} ({by['probe']} gate probes, {by['rollout']} stored rollouts of train and val tasks)",
        f"- scores equal as floats: {exact}; largest difference: {worst:.2e} (tolerance {TOL:g})",
        f"- outputs with a dependency cycle (validity 0 in both; per-fact comparison skipped): "
        f"{sum(1 for r in scored if r['cycle'])}",
        f"- disagreements: {len(bad)}",
    ]
    lines += [f"  - {r['source']} {r['task']} {r['where']}: {r.get('error') or '; '.join(r['diffs'])}" for r in bad]
    lines += ["", "Not read, by rule: every test_window directory, every rollout of a test-split task, "
                  "and every case that is not an epicbench task."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    epicbench, runs = load.path("EPICBENCH"), load.path("RUNS")
    ve, va, parser, target = load.epicbench(), load.verifier(), load.parser(), load.target()
    test = set(json.loads((epicbench / "splits.json").read_text())["test"])
    contracts = {d.name: yaml.safe_load((d / "annotations.yaml").read_text())["epicbench"]
                 for d in sorted((epicbench / "build" / "dataset").glob("eb-*"))}
    rows = []
    for source, task, where, files in itertools.chain(probe_outputs(epicbench), rollout_outputs(runs, test)):
        rows.append({"source": source, "task": task, "where": where,
                     **compare(ve, va, parser, target, contracts[task], files)})
    bad = [r for r in rows if r.get("error") or r.get("diffs")]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    text = summary(rows, bad)
    (out / "summary.md").write_text(text, encoding="utf-8")
    print(text)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Run the harness tests**

Run: `cd $A1 && RUBRICA=$RUBRICA EPICBENCH=$EPICBENCH $PY -m pytest -q`
Expected: all pass (parser, translator and A1 tests).

- [ ] **Step 5: Run A1 as a batch job**

```bash
cd $A1
bsub -J a1 -n 1 -o "$LOGS/%J.stdout" -e "$LOGS/%J.stderr" "$PY a1.py --out $A1/report"
```

Note the job id; wait until `bjobs -noheader -o stat <id>` shows `DONE` or `EXIT` (poll no faster than every 30 s), then read `$A1/report/summary.md`.

Expected (as of 2026-12-08): `outputs: 818 (423 gate probes, 395 stored rollouts of train and val tasks)` and `disagreements: 0`, with the job `DONE`. A different output count is not itself a failure, but explain it before going on.

- [ ] **Step 6: If anything disagrees, fix the vocabulary, not the expectation**

Use superpowers:systematic-debugging. For each disagreement: load that one output in a Python shell (`a1.compare(...)` on its files), find the first fact or validity term that differs, and write a failing unit test that reproduces it in `tests/test_translate.py` or `tests/test_parse_output.py` (or, for a verifier defect, in Rubrica's tests). Then fix `translate.py`, `parse_output.py` or `verify_artifacts.py`, with a signed `fix(suite): ...` commit for the last. Never edit epicbench, never relax `TOL`, never drop an output. Add a line per fix, with its cause, under a `## Fixes` heading at the end of `summary.md` (the spec requires every difference to be explained in writing). Re-run Step 5 until `disagreements: 0`.

---

### Task 8: Documents, records and the full gates

**Files:**
- Modify: `docs/reference/artifacts.md` (a new section after `## suite-expected`)
- Modify: `docs/concepts/glossary.md` (a new entry between `## projection` and `## round`)
- Add: `docs/superpowers/specs/2026-12-03-artifact-binding-design.md`, `docs/superpowers/plans/2026-12-08-artifact-binding-s1.md`

- [ ] **Step 1: Document the verifier's inputs**

In `docs/reference/artifacts.md`, insert before `## report`:

```markdown
## The artifact verifier's inputs

- **Read by:** `src/rubrica/suite/verify_artifacts.py`, the verifier for tasks
  whose capability shows in the files an agent writes rather than in its tool
  calls — not itself a pipeline stage
- **Written by:** no stage yet. A target's parser writes the record graph; the
  target and task documents are written by hand for now.

Three JSON documents, each carrying its own `contract` string, which the
verifier checks before it trusts anything else in the file:

- the **record graph** (`rubrica-graph/v1`): `records` (each with `type`,
  `id`, `fields` and the `file` it came from), `edges` (`from`, `to`, `kind`),
  `problems` (`rule`, `record`, `detail`), `complete`, and the `incomplete`
  reasons. An edge always joins two records, so a reference to a missing record
  is a problem, never an edge;
- the **target** (`rubrica-target/v1`): the artifact types, each with its
  required fields, allowed values and vocabulary fields; the edge kinds that
  must be acyclic; and the validity penalty and cap for every rule;
- the **task** (`rubrica-artifact/v1`): the values the seed allows for each
  vocabulary field, and the `required` and `forbidden` assertions.

The score is completion × validity × facts. The selectors, the assertion kinds
and the formula are stated once, in the verifier's own docstrings.
```

- [ ] **Step 2: Add the glossary entry**

In `docs/concepts/glossary.md`, insert before `## round`:

```markdown
## record graph

What a target's parser makes of the files an agent wrote, for
`src/rubrica/suite/verify_artifacts.py` to score: one record per artifact
(its type, its id, and its fields, including the ones the parser derives, such
as the requirement ids an epic lists), one edge per reference between two
records, and the structural problems the parser found. The verifier never
opens the agent's files, so the graph is all it sees. Its layout is under "The
artifact verifier's inputs" in `docs/reference/artifacts.md`.
```

- [ ] **Step 3: Run the documentation tests**

Run: `cd $RUBRICA && uv run pytest -q tests/unit/test_docs_accuracy.py`
Expected: all pass. A failure here is the guard working: fix the document, not the test.

- [ ] **Step 4: Commit the documents**

```bash
cd $RUBRICA
git add docs/reference/artifacts.md docs/concepts/glossary.md
git commit -S -s -m "docs: Document the artifact verifier's inputs" \
  -m "A reference section for the record graph, the target and the task the new verifier reads, and a glossary entry for record graph." \
  -m "Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>"
```

- [ ] **Step 5: Commit the design and this plan as records**

The slides beside the spec stay untracked: they are a presentation of the design, not a record of it.

```bash
cd $RUBRICA
git add docs/superpowers/specs/2026-12-03-artifact-binding-design.md docs/superpowers/plans/2026-12-08-artifact-binding-s1.md
git commit -S -s -m "docs: Record the artifact-binding design and its S1 plan" \
  -m "The design proposed for review, with two corrections to its appendix found while planning S1, and the S1 implementation plan." \
  -m "Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>"
```

- [ ] **Step 6: Run the three gates**

```bash
cd $RUBRICA
uv run ruff check . && uv run ruff format --check .
uv run rubrica check-skills
bsub -J rubrica-test -n 2 -o "$LOGS/%J.stdout" -e "$LOGS/%J.stderr" "cd $RUBRICA && uv run pytest -q"
```

Expected: ruff clean; `check-skills` exits 0; the test job `DONE`, with its stdout ending in a pass line and no failures. Any failure: read it, fix it with a signed commit, re-run.

- [ ] **Step 7: Confirm the Harbor output did not change**

Run: `cd $RUBRICA && git diff origin/main --stat -- src/rubrica/emit.py src/rubrica/suite/verify.py src/rubrica/suite/test.sh`
Expected: no output.

---

### Task 9: Review and hand-off

- [ ] **Step 1: Review the branch**

Use superpowers:requesting-code-review over `git diff origin/main...feat/artifact-verifier`, and separately over `$A1` (`translate.py`, `parse_output.py`, `a1.py`). Address every finding that holds; record the ones that do not, with the reason.

- [ ] **Step 2: Record the outcome**

Append to the experiment's decision log: the branch and its commits, A1's summary line and any fixes, and where `$A1/report/summary.md` is. Update the experiment plan's design item: S1 done, waiting for review.

- [ ] **Step 3: Hand off; do not push**

Report to the owner: the commits, the A1 result, the open decisions (where the pack lives, PyYAML in a parser), and a draft PR description. Push and open the PR only after the owner approves.
