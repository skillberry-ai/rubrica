"""The toy artifact target: one skill that writes a plan as files.

The second toy target, beside the golden one in tests/toy.py. Its target,
`planner`, is a skill that reads a brief and writes items and a summary; the
toy target pack in tests/fixtures/toy-artifact-pack/ describes those files.
The world model has one capability, `cap-plan`, bound to the pack's two output
types, so this is the running example for every artifact check.

It is built the way build_toy_run builds the golden run: real intake (with the
pack), hand-written claims for the one input, the reconcile parts, and then the
real reconcile.seal. Then round 1 of the loop, also as build_toy_run runs it:
the real batch plan, one propose part, the real rounds.seal_scenarios, one score
part, and the real rounds.seal_scenarios and rounds.seal_score again. So the
manifest, the pack copy, the world model, the scenario list and the coverage
document come from the code that writes them in a real run. Then one
hand-written instance per scenario: a seed of the pack's input records, a task,
and two references. Then one hand-written verdict per instance, which counts
rules (`minimum_rules_found`), because every scenario here is an artifact
scenario. Last, the real calibrate stage (calibrate_stage.calibrate_run), which
writes one calibration verdict per instance.
tests/fixtures/toy/ is not touched.

The world model holds only what the seal and check-refs need: the capability
and its two outcome classes, one actor and one goal. No entity: an artifact
seed is checked against the pack's input types, not against entities. No
services part: the seal reads it only when it exists.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from rubrica import rounds
from rubrica.artifacts import read_json, write_json
from rubrica.calibrate import TASK_FILES
from rubrica.calibrate_stage import calibrate_run
from rubrica.emit_aeh import judge_template
from rubrica.emit_harbor import suite_template_dir
from rubrica.intake import intake
from rubrica.paths import RunPaths
from rubrica.reconcile import seal
from rubrica.refs import check_dataset
from tests.artifact_graphs import TOY_PACK

TOY_ARTIFACT_DIR = Path(__file__).resolve().parent / "fixtures" / "toy-artifact"

# The one input, and the artifact id intake.slug makes of its file name.
_INPUT = TOY_ARTIFACT_DIR / "planner.md"
_ARTIFACT_ID = "planner-md"

# The scenarios of this target: `scn-plan` on the success cell and `scn-quiet` on
# the exempt cell. The loop's checkpoints write them.
ARTIFACT_SIDS: tuple[str, ...] = ("scn-plan", "scn-quiet")

# "intake" is the run with its pack copy and nothing else. "reconcile-seal" adds
# the claims, the parts and the sealed world model. The next four are round 1 of
# the loop, as build_toy_run has them: "propose" writes the batch plan and the
# propose part, "propose-seal" seals the scenario list (every scenario still
# `proposed`), "score" writes the score part, and "score-seal" folds the rulings
# and seals the coverage document. "instantiate" writes one instance for each
# scenario, "challenge" one verdict for each instance, and "calibrate" runs the
# calibrate stage, which writes one calibration verdict for each instance.
_UPTO_STAGES: tuple[str, ...] = (
    "intake",
    "reconcile-seal",
    "propose",
    "propose-seal",
    "score",
    "score-seal",
    "instantiate",
    "challenge",
    "calibrate",
)
_UPTO_INDEX: dict[str, int] = {name: i for i, name in enumerate(_UPTO_STAGES)}


def _claim(cid, kind, statement, locator, *, quote=None):
    evidence: dict[str, Any] = {"artifact_id": _ARTIFACT_ID, "locator": locator}
    if quote is not None:
        evidence["quote"] = quote
    return {
        "id": cid,
        "kind": kind,
        "statement": statement,
        "evidence": [evidence],
        "confidence": "high",
        "derivation": "stated",
    }


# Every claim is cited by the world model below, so the input's utilisation is
# whole and every pass's accounting row drops nothing.
_CLAIMS: list[dict[str, Any]] = [
    _claim(
        "clm-plan-001",
        "capability",
        "planner reads a brief that lists areas, and writes a plan as files",
        "#the-brief-it-reads",
    ),
    _claim(
        "clm-plan-002",
        "capability",
        "Each planned item is a file out/<id>.txt with a name, a kind (build or study), an "
        "area, tags, and needs and blocks lines",
        "#what-it-writes",
    ),
    _claim(
        "clm-plan-003",
        "capability",
        "planner always writes out/summary.txt, with the number of items and a note when "
        "there is one",
        "#what-it-writes",
        quote="`planner` always writes `out/summary.txt`.",
    ),
    _claim(
        "clm-plan-004",
        "outcome_class",
        "For a brief that lists areas, planner writes at least one item for each area, and "
        "the summary",
        "#what-it-writes",
    ),
    _claim(
        "clm-plan-005",
        "outcome_class",
        "For a quiet brief, planner writes one item and a summary with a note, and no other "
        "item and no needs or blocks line",
        "#a-quiet-brief",
        quote="A quiet brief asks for no plan.",
    ),
    _claim(
        "clm-plan-006",
        "actor",
        "A team lead gives planner a brief and reads the plan that it writes",
        "#who-uses-it",
    ),
    _claim(
        "clm-plan-007",
        "goal",
        "A team lead turns a brief into a plan that they can act on",
        "#what-a-team-lead-checks",
    ),
    _claim(
        "clm-plan-008",
        "goal",
        "A team lead checks a plan against one rule at a time, or against two rules together",
        "#what-a-team-lead-checks",
        quote="against one rule at a time, or against two rules together",
    ),
]

_CAPABILITY: dict[str, Any] = {
    "id": "cap-plan",
    "operation": "planner.plan",
    "binding": {"kind": "artifact", "artifact_types": ["item", "summary"]},
    "params": [],
    "claims": ["clm-plan-001", "clm-plan-002", "clm-plan-003"],
    "confidence": "high",
}

_OUTCOME_CLASSES: list[dict[str, Any]] = [
    {
        "id": "oc-plan-ok",
        "kind": "success",
        "description": "a brief that lists areas gets a plan: at least one item for each "
        "area, and the summary",
        "claims": ["clm-plan-004"],
    },
    {
        "id": "oc-plan-quiet",
        "kind": "exempt",
        "description": "a quiet brief gets no plan: one item and a summary with a note, and "
        "no other item and no edge",
        "claims": ["clm-plan-005"],
    },
]

_ACTORS: list[dict[str, Any]] = [
    {"id": "act-lead", "name": "Team lead", "claims": ["clm-plan-006"]},
]

# hop_unit "rules": for an artifact scenario a hop depth counts the rules it
# combines, and clm-plan-008 says a plan is checked one rule or two at a time.
_GOALS: list[dict[str, Any]] = [
    {
        "id": "goal-plan",
        "actor_id": "act-lead",
        "statement": "Turn a brief into a plan to act on, checked against one rule at a time "
        "or two rules together",
        "expected_hop_depths": [1, 2],
        "hop_unit": "rules",
        "claims": ["clm-plan-007", "clm-plan-008"],
    },
]


# The one batch round 1 partitions into: the two cells of `cap-plan` and the one
# goal are three refs, which fit one batch. The builder asserts the plan holds
# exactly this id, so a partition that grew to two batches fails there.
TOY_ARTIFACT_BATCH_ID = "r1-b01"

# Round 1's scenarios. Both name `cap-plan` and the one goal, whose hop unit is
# "rules": `scn-plan` combines two rules of the plan, `scn-quiet` checks one.
_SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "scn-plan",
        "round": 1,
        "goal_id": "goal-plan",
        "actor_id": "act-lead",
        "title": "Plan a brief that lists two areas",
        "user_intent": "Turn this brief into a plan: one build item per area, and the summary.",
        "hop_depth": 2,
        "capability_refs": [{"capability_id": "cap-plan", "outcome_class_id": "oc-plan-ok"}],
        "discriminating_fact": "the brief lists two areas, so the plan has an item for each",
        "status": "proposed",
        "provenance": {
            "hole_refs": ["cell:cap-plan/oc-plan-ok", "goal:goal-plan"],
            "claim_ids": ["clm-plan-004"],
            "round": 1,
        },
    },
    {
        "id": "scn-quiet",
        "round": 1,
        "goal_id": "goal-plan",
        "actor_id": "act-lead",
        "title": "Plan a quiet brief",
        "user_intent": "This brief asks for no plan. Write what planner writes for it.",
        "hop_depth": 1,
        "capability_refs": [{"capability_id": "cap-plan", "outcome_class_id": "oc-plan-quiet"}],
        "discriminating_fact": "the brief is quiet, so the plan has one item and a note",
        "status": "proposed",
        "provenance": {
            "hole_refs": ["cell:cap-plan/oc-plan-quiet"],
            "claim_ids": ["clm-plan-005"],
            "round": 1,
        },
    },
]


def _scenario_part() -> dict[str, Any]:
    """Round 1's one propose part: both scenarios, as a propose member writes them."""
    return {
        "schema_version": "0.1",
        "round": 1,
        "batch_id": TOY_ARTIFACT_BATCH_ID,
        "scenarios": [dict(scenario) for scenario in _SCENARIOS],
    }


def _score_part() -> dict[str, Any]:
    """Round 1's score part: both scenarios made active, no hole, converged.

    No hole, because both cells and the goal are covered once the two scenarios
    are active. rounds.seal_score refuses a part whose holes and computed
    matrices disagree, so a wrong hole here is caught.
    """
    return {
        "schema_version": "0.1",
        "round": 1,
        "rulings": [{"scenario_id": sid, "status": "active"} for sid in ARTIFACT_SIDS],
        "holes": [],
        "verdict": "converged",
    }


# -- round 1's instances ---------------------------------------------------------
# One per scenario, each a task that `rubrica calibrate` passes with the toy pack
# and its scenario's outcome class (tests/unit/test_refs_artifact_instances.py).
# A seed holds records of the pack's input type `brief`: `run`, whose title the
# pack's echo probe reads, and `areas`. Every literal of a task is grounded: a
# seed literal points inside the seed's `collections`, and a schema literal names
# the field it sits under. Every vocabulary value occurs in the seed.

_NORTH = {"value": "north", "seed": "/areas/0/name"}
_SOUTH = {"value": "south", "seed": "/areas/1/name"}
_BUILD = {"value": "build", "schema": "kind"}

_SEEDS: dict[str, dict[str, list[dict[str, Any]]]] = {
    "scn-plan": {
        "run": [{"title": "Plan a brief that lists two areas"}],
        "areas": [{"name": "north"}, {"name": "south"}],
    },
    "scn-quiet": {
        "run": [{"title": "Plan a quiet brief"}],
        "areas": [{"name": "north"}],
    },
}


def _fact(aid: str, kind: str, rationale: str, **body: Any) -> dict[str, Any]:
    return {"id": aid, "weight": 1.0, "kind": kind, "rationale": rationale, **body}


# scn-plan combines two rules, as its hop depth says: a build item for each area,
# and every item in an area of the brief. The forbidden build outside the
# brief's areas has weight 1, so fabricate can reach 0, which is mute's score.
_TASKS: dict[str, dict[str, Any]] = {
    "scn-plan": {
        "vocabulary": {"item": {"area": ["north", "south"]}},
        "required": [
            _fact(
                "r-north",
                "count",
                "the brief lists north, so a build item belongs to north",
                select={"where": {"kind": _BUILD, "area": _NORTH}},
            ),
            _fact(
                "r-south",
                "count",
                "the brief lists south, so a build item belongs to south",
                select={"where": {"kind": _BUILD, "area": _SOUTH}},
            ),
            _fact(
                "r-areas",
                "every",
                "every item belongs to an area of the brief",
                select={},
                field="area",
                any_of=[_NORTH, _SOUTH],
            ),
        ],
        "forbidden": [
            _fact(
                "f-elsewhere",
                "count",
                "a build item outside the brief's areas is work the brief did not ask for",
                select={"where": {"kind": _BUILD}, "not_where": {"area": [_NORTH, _SOUTH]}},
            ),
        ],
    },
    # scn-quiet checks one rule: a quiet brief gets one item and a summary with a
    # note, and no needs line.
    "scn-quiet": {
        "vocabulary": {"item": {"area": ["north"]}},
        "required": [
            _fact("q-one", "count", "a quiet brief gets one item", select={}, min=1, max=1),
            _fact(
                "q-area",
                "every",
                "the one item belongs to the brief's area",
                select={},
                field="area",
                any_of=[_NORTH],
            ),
            _fact(
                "q-note",
                "distinct_values",
                "the summary of a quiet brief has a note",
                select={"type": "summary"},
                field="note",
                min=1,
            ),
        ],
        "forbidden": [
            _fact(
                "f-needs",
                "count",
                "a quiet plan has no needs line",
                select={"reached_by": {"from": {}, "via": ["needs"], "path": "direct"}},
            ),
        ],
    },
}


def _item(rid: str, kind: str, area: str, name: str, **fields: Any) -> dict[str, Any]:
    """An item as the toy pack parses it back: `extra` is the one its id gives."""
    return {
        "type": "item",
        "id": rid,
        "fields": {"name": name, "kind": kind, "area": area, **fields, "extra": False},
        "file": f"out/{rid}.txt",
    }


def _summary(**fields: Any) -> dict[str, Any]:
    return {"type": "summary", "id": "summary", "fields": fields, "file": "out/summary.txt"}


def _graph(*records: dict[str, Any], edges: tuple = ()) -> dict[str, Any]:
    return {
        "contract": "rubrica-graph/v1",
        "records": list(records),
        "edges": [{"from": a, "to": b, "kind": k} for a, b, k in edges],
        "problems": [],
        "complete": True,
    }


# The two references of a task differ in structure, not only in ids. For
# scn-plan, reference_b has a study that one build needs; for scn-quiet, whose
# task allows one item and no edge, they differ in the item's kind and tags.
_REFERENCES: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "scn-plan": (
        _graph(
            _item("i1", "build", "north", "build the north site"),
            _item("i2", "build", "south", "build the south site"),
            _summary(),
        ),
        _graph(
            _item("i1", "study", "north", "survey the north site"),
            _item("i2", "build", "north", "build the north site"),
            _item("i3", "build", "south", "build the south site", tags=["fast"]),
            _summary(note="the north build waits for its survey"),
            edges=(("i2", "i1", "needs"),),
        ),
    ),
    "scn-quiet": (
        _graph(
            _item("i1", "study", "north", "ask why the brief is quiet"),
            _summary(note="the brief is quiet"),
        ),
        _graph(
            _item("i1", "build", "north", "nothing to build yet", tags=["quiet"]),
            _summary(note="no plan: the brief asks for none"),
        ),
    ),
}


def _instance(sid: str) -> dict[str, dict[str, Any]]:
    """-> {file name: payload} for one scenario's instance, keyed by calibrate.TASK_FILES."""
    reference_a, reference_b = _REFERENCES[sid]
    task = {"contract": "rubrica-artifact/v1", "task_id": sid, **_TASKS[sid]}
    seed = {"schema_version": "0.1", "collections": _SEEDS[sid]}
    return dict(zip(TASK_FILES, (task, seed, reference_a, reference_b), strict=True))


def toy_artifact_answers(scenario_id: str) -> list[dict[str, Any]]:
    """Challenge's good answers to the four questions, for each assertion of the task.

    One entry per assertion, the required ones first, in the task's order. Each
    answers questions 1 to 3 with the good answer (true, false, true), and the
    answer for a forbidden assertion answers question 4 too (true). So an accept
    follows the answers (refs.ARTIFACT_QUESTIONS).
    """
    task = _TASKS[scenario_id]
    good = {
        "seed_implies": True,
        "another_correct_output_fails": False,
        "holds_with_other_traceability": True,
    }
    return [{"assertion_id": a["id"], **good} for a in task["required"]] + [
        {"assertion_id": a["id"], **good, "forbidden_wrong_in_every_reading": True}
        for a in task["forbidden"]
    ]


def toy_artifact_verdict(scenario_id: str, **over: Any) -> dict[str, Any]:
    """An accepting adversary whose rule count matches the claimed hop depth.

    The artifact twin of tests/toy.py's toy_verdict. It carries
    `minimum_rules_found` and no `minimum_tool_calls_found`, because the hop depth
    of an artifact scenario counts rules (refs.scenario_hop_unit). The count
    equals the hop depth for toy_verdict's reason: it is the only count that
    needs neither difficulty flag, so the clean run is clean. A test that wants a
    flag edits one verdict on a built run. It carries good answers for every
    assertion of its task (toy_artifact_answers), which an accept needs.
    """
    scenario = next(s for s in _SCENARIOS if s["id"] == scenario_id)
    payload: dict[str, Any] = {
        "schema_version": "0.1",
        "scenario_id": scenario_id,
        "uniquely_determined": True,
        "derivable_without_guessing": True,
        "minimum_rules_found": scenario["hop_depth"],
        "artifact_answers": toy_artifact_answers(scenario_id),
        "verdict": "accept",
        "notes": (
            "wrote the plan from the seed alone and it met the task; no second plan meets "
            "the task as well"
        ),
    }
    payload.update(over)
    return payload


def _cited(node: Any) -> set[str]:
    """Every id in every `claims` array anywhere in a part."""
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "claims":
                found.update(v for v in value if isinstance(v, str))
            else:
                found.update(_cited(value))
    elif isinstance(node, list):
        for item in node:
            found.update(_cited(item))
    return found


def _with_inputs_seen(part: dict[str, Any], own_kinds: tuple[str, ...]) -> dict[str, Any]:
    """`part` with its one `inputs_seen` row, computed from what the part cites."""
    own = [claim["id"] for claim in _CLAIMS if claim["kind"] in own_kinds]
    cited = len(set(own) & _cited(part))
    row = {
        "artifact_id": _ARTIFACT_ID,
        "own_kind_total": len(own),
        "cited": cited,
        "dropped": len(own) - cited,
    }
    return {**part, "inputs_seen": [row]}


def _parts() -> dict[str, dict[str, Any]]:
    """The five parts the seal requires, keyed by their RunPaths attribute."""
    return {
        "capabilities_part": _with_inputs_seen(
            {"schema_version": "0.1", "capabilities": [dict(_CAPABILITY)]}, ("capability",)
        ),
        "outcomes_part": _with_inputs_seen(
            {
                "schema_version": "0.1",
                "outcomes": [
                    {
                        "capability_id": _CAPABILITY["id"],
                        "outcome_classes": [dict(oc) for oc in _OUTCOME_CLASSES],
                    }
                ],
            },
            ("outcome_class",),
        ),
        "entities_part": _with_inputs_seen(
            {"schema_version": "0.1", "entities": []}, ("entity", "invariant")
        ),
        "goals_part": _with_inputs_seen(
            {
                "schema_version": "0.1",
                "actors": [dict(actor) for actor in _ACTORS],
                "goals": [dict(goal) for goal in _GOALS],
            },
            ("actor", "goal"),
        ),
        "gaps_part": {"schema_version": "0.1", "gaps": []},
    }


def build_toy_artifact_run(runs_dir: Path, *, upto: str | None = None) -> RunPaths:
    """Mint the toy artifact run with real intake, and build it up to `upto`.

    `upto` is one of _UPTO_STAGES, or None for every stage this builder knows.
    Any other value raises, as build_toy_run's does, so a typo never hands a
    test a run one stage off from the one it asked for.
    """
    if upto is not None and upto not in _UPTO_INDEX:
        raise ValueError(
            f"unknown stage {upto!r} for build_toy_artifact_run(upto=...); expected one of "
            f"{_UPTO_STAGES} or None for everything"
        )
    stop = _UPTO_INDEX[upto] if upto is not None else len(_UPTO_STAGES) - 1

    run = intake(
        inputs=[_INPUT],
        runs_dir=Path(runs_dir),
        target_name="planner",
        target_interface="files",
        max_rounds=2,
        max_scenarios=8,
        pack=TOY_PACK,
    )
    if stop < _UPTO_INDEX["reconcile-seal"]:
        return run

    write_json(
        run.claims(_ARTIFACT_ID),
        {
            "schema_version": "0.1",
            "artifact_id": _ARTIFACT_ID,
            "claims": [dict(claim) for claim in _CLAIMS],
        },
    )
    for attribute, part in _parts().items():
        write_json(getattr(run, attribute), part)

    # The real seal, for build_toy_run's reason: the world model every later
    # check reads is the code's output, not a hand-written answer.
    sealed, findings = seal(run)
    assert not findings, f"the toy artifact parts must seal cleanly: {findings}"
    assert sealed == run.world_model
    if stop < _UPTO_INDEX["propose"]:
        return run

    # The real batch plan, for build_toy_run's reason: check_scenario_parts holds
    # each scenario's hole_refs to the batch the code assigned them to.
    plan = rounds.write_batches(run, round_n=1)
    assert plan == run.batches(1), f"the toy artifact world must have a round-1 plan: {plan}"
    batch_ids = [batch["id"] for batch in read_json(plan)["batches"]]
    assert batch_ids == [TOY_ARTIFACT_BATCH_ID], batch_ids
    write_json(run.scenario_part(1, TOY_ARTIFACT_BATCH_ID), _scenario_part())
    if stop < _UPTO_INDEX["propose-seal"]:
        return run

    sealed, findings = rounds.seal_scenarios(run)
    assert not findings, f"the toy artifact propose part must seal cleanly: {findings}"
    assert sealed == run.scenarios
    if stop < _UPTO_INDEX["score"]:
        return run

    write_json(run.score_part(1), _score_part())
    if stop < _UPTO_INDEX["score-seal"]:
        return run

    # The second seal of the round, before seal_score, for build_toy_run's
    # reason: the rulings must be folded in before the matrices are computed.
    sealed, findings = rounds.seal_scenarios(run)
    assert not findings, f"the toy artifact score rulings must fold cleanly: {findings}"
    assert sealed == run.scenarios
    coverage, findings = rounds.seal_score(run, round_n=1)
    assert not findings, f"the toy artifact score part must seal cleanly: {findings}"
    assert coverage == run.coverage_round(1)
    if stop < _UPTO_INDEX["instantiate"]:
        return run

    for sid in ARTIFACT_SIDS:
        for name, payload in _instance(sid).items():
            write_json(run.instance_dir(sid) / name, payload)
    if stop < _UPTO_INDEX["challenge"]:
        return run

    for sid in ARTIFACT_SIDS:
        write_json(run.verdict(sid), toy_artifact_verdict(sid))
    if stop < _UPTO_INDEX["calibrate"]:
        return run

    # The real stage, for the seal's reason: each verdict is the code's output, so
    # its inputs record the sha256 of the files on disk. Both instances pass.
    findings = calibrate_run(run)
    assert not findings, f"the toy artifact instances must pass calibrate: {findings}"
    assert all(run.calibration(sid).is_file() for sid in ARTIFACT_SIDS)
    return run


# -- hand edits that a check which "never raises" must survive ---------------------
# Each writes its JSON as text: json.dumps with an indent walks a value in Python,
# so it would raise RecursionError before the file was written.

# Deep enough that a recursive walk in Python raises RecursionError, and shallow
# enough that json.loads still reads the file, so the run stays readable.
DEEP = 3000
# A reached_by is two objects deep ({"reached_by": {"from": ...}}), so this is
# 2,400 levels of JSON: the depth the verifier's own test raises RecursionError on.
DEEP_REACHED_BY = 1200
_MARK = "__nested_here__"


def nest_deeply(path: Path, *keys: str | int, depth: int = DEEP) -> None:
    """Replace the value at `keys` in the JSON file at `path` with a list `depth` deep."""
    document = read_json(path)
    node = document
    for key in keys[:-1]:
        node = node[key]
    node[keys[-1]] = _MARK
    deep = "[" * depth + "1" + "]" * depth
    path.write_text(json.dumps(document).replace(f'"{_MARK}"', deep, 1), encoding="utf-8")


def nest_reached_by(path: Path, *, depth: int = DEEP_REACHED_BY) -> None:
    """Nest the first empty selector of the task at `path` `depth` reached_by deep.

    The toy task's `r-areas` has the empty selector, so a task nested this way
    has the same assertions, and only its shape is too deep to walk.
    """
    text = json.dumps(read_json(path))
    assert '"select": {}' in text, "fixture-cannot-reach: the task has no empty selector"
    by = '{"reached_by": {"from": ' * depth + "{}" + ', "via": ["needs"]}}' * depth
    path.write_text(text.replace('"select": {}', f'"select": {by}', 1), encoding="utf-8")


def reference_b_below_1(run: RunPaths, sid: str = "scn-plan") -> None:
    """Move scn-plan's one south build in reference_b to north, so r-south fails there.

    reference_b then scores below 1.0. Every finding of the gate blames
    reference_b.json, since each probe is built from reference_a or from no
    reference.
    """
    path = run.reference_b(sid)
    graph = read_json(path)
    [south] = [r for r in graph["records"] if r["fields"].get("area") == "south"]
    south["fields"]["area"] = "north"
    write_json(path, graph)


def edit_pack_copy(run: RunPaths, name: str, old: str, new: str) -> None:
    """Replace `old` with `new` in the run's pack copy of `name`, and record its new sha256.

    The manifest then records the edited file, so the pack stays usable. A test
    that wants a pack with other code uses this. A test that wants a pack
    changed after intake edits 00-pack/ alone.
    """
    path = run.pack_dir / name
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"fixture-cannot-reach: {old!r} is not once in {name}"
    path.write_text(text.replace(old, new), encoding="utf-8")
    manifest = read_json(run.manifest)
    manifest["pack"]["files"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
    write_json(run.manifest, manifest)


def record_judge_copy(run: RunPaths, name: str) -> None:
    """Record 06-dataset/judge/<name> in index.json as it is now, so the index check passes it."""
    index = read_json(run.dataset_index)
    digest = hashlib.sha256((run.dataset_judge_dir / name).read_bytes()).hexdigest()
    index["files"][f"judge/{name}"] = digest
    write_json(run.dataset_index, index)


def ship_judge_copy(run: RunPaths, name: str, suite: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make 06-dataset/judge/<name>, as a test changed it, the file this Rubrica ships.

    For a test of a judge of its own, such as one that hangs or halves a score.
    check-refs holds the judge's rubrica_judge.py and verify_artifacts.py to
    the files emit copies (emit_aeh.judge_template). So the changed file goes
    into `suite`, a copy of the suite template folder that RUBRICA_SUITE_DIR
    names, as a candidate judge does, and index.json records it: 06-dataset
    stays current. The installed suite template folder is never written.
    """
    if not suite.is_dir():
        shutil.copytree(suite_template_dir(), suite, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setenv("RUBRICA_SUITE_DIR", str(suite))
    assert judge_template(name) == suite / name
    shutil.copyfile(run.dataset_judge_dir / name, suite / name)
    record_judge_copy(run, name)
    assert check_dataset(run) == [], "fixture-cannot-reach: 06-dataset must stay current"


# What calibrate records when the pack copy of render_raises_over_two_lines
# raises, with its newline folded into one space: the form check-refs prints.
RAISED_OVER_TWO_LINES = "the pack's render raised ValueError: i1 has no area and no tags"


def render_raises_over_two_lines(run: RunPaths) -> None:
    """Make the run's pack copy raise on an item with no area, in a message over two lines.

    A pack's exception text can hold a newline, as a PyYAML error does, and
    calibrate records it in the verdict as it was. The toy's mute and echo
    probes strip the area of item i1, so after calibrate each instance's verdict
    fails with such a message. RAISED_OVER_TWO_LINES is that message on one line.
    """
    edit_pack_copy(
        run,
        "render_output.py",
        "    lines = []\n",
        '    if "area" not in record["fields"]:\n'
        '        raise ValueError(record["id"] + " has no area\\n  and no tags")\n'
        "    lines = []\n",
    )
