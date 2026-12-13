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
document come from the code that writes them in a real run.
tests/fixtures/toy/ is not touched.

The world model holds only what the seal and check-refs need: the capability
and its two outcome classes, one actor and one goal. No entity: an artifact
seed is checked against the pack's input types, not against entities. No
services part: the seal reads it only when it exists.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rubrica import rounds
from rubrica.artifacts import read_json, write_json
from rubrica.intake import intake
from rubrica.paths import RunPaths
from rubrica.reconcile import seal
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
# and seals the coverage document. Later tasks add "instantiate" and "challenge".
_UPTO_STAGES: tuple[str, ...] = (
    "intake",
    "reconcile-seal",
    "propose",
    "propose-seal",
    "score",
    "score-seal",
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
    return run
