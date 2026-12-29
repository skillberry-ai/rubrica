"""Compiling accepted instances into Harbor task packages: stage 6.

This is the only Harbor-aware module in the project. Everything upstream is
platform-neutral, so retargeting a second evaluation platform means writing a
second emitter, not re-running the pipeline. emit_aeh.py is that second
emitter: `--format aeh` writes the artifact scenarios as an agent-eval-harness
dataset, and this module writes the tool scenarios, `--format harbor`, the
default.

It is code rather than a skill because of the reproducibility criterion: if emit
were a prompt, two runs with identical stage-4 and stage-5 artifacts could still
produce different suites, and variance could no longer be attributed to a stage.
A thin rb-emit skill exists purely as the human-facing entry point.

**Precondition: layer 1 must have run first.** Exactly as in refs.py, and for
the same reason: this module holds the most direct key indexing in the project
(`scenario["user_intent"]`, `expected["completion"]`, `binding["tool"]`) and
would raise KeyError or TypeError on a malformed document rather than return a
finding. `emit_run` is publicly callable and the CLI exposes `emit` with no way
to require that `validate --stage instantiate` and `--stage challenge` ran, so a
caller running them out of order gets an exception, not a finding. cli.py turns
that exception into a finding-shaped line on stdout so the exit code still
carries information, but the artifact is not repaired by that -- run layer 1
first.
"""

from __future__ import annotations

import os
import shutil
import urllib.parse
from pathlib import Path
from typing import Any

import tomli_w

from rubrica.artifacts import dict_members, read_json_or_none, write_json
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.refs import (
    MINIMUM_FOUND_FIELDS,
    binding_is_drivable,
    binding_kind,
    decisive_args_defects,
    decisive_mark_defects,
    judging_enabled,
    minimum_found_unit,
    service_tool_names,
)
from rubrica.suite.verify import (
    CONTRACT,
    DATA_KINDS,
    DEFAULT_WEIGHTS,
    JUDGE_DEFAULT_MODEL,
    JUDGE_DEFAULT_URL,
    JUDGE_KINDS,
    JUDGE_TIMEOUT,
    TRAJECTORY_KINDS,
)

# Harbor task metadata. Pinned rather than discovered: a suite emitted against
# one Harbor task schema and scored against another is a silent mismatch.
HARBOR_SCHEMA_VERSION = "1.3"
DOCKER_IMAGE = "registry.access.redhat.com/ubi9/ubi:latest"
VERIFIER_TIMEOUT_SEC = 120.0
# verify.py makes one judge call per llm_judge assertion, sequentially, each bounded
# by verify.JUDGE_TIMEOUT. A package with N judges can therefore spend N times that
# on the network before scoring; without this term Harbor would kill the verifier
# mid-judging and score a slow judge as a verifier crash. Read from verify.py rather
# than restated, so raising the per-call timeout there widens this budget too.
JUDGE_CALL_BUDGET_SEC = JUDGE_TIMEOUT


def verifier_timeout_sec(judges: int) -> float:
    """-> the verifier time budget for a package with `judges` llm_judge assertions.

    One definition, because two callers need the same number: _task_toml writes it
    into the package for Harbor, and smoke.verify_package enforces it when it runs
    that package's verifier itself. Smoke on a smaller budget than the platform's
    would report as a timeout a judged package Harbor would have scored.
    """
    return VERIFIER_TIMEOUT_SEC + JUDGE_CALL_BUDGET_SEC * judges


# The only host a judged verifier may reach: the default judge endpoint's, derived
# from verify.JUDGE_DEFAULT_URL so the two cannot drift apart. A user who points
# RUBRICA_JUDGE_URL elsewhere admits that host at run time with Harbor's
# `--allow-verifier-host <host>` (docs/reference/cli.md), not by editing the package.
JUDGE_ALLOWED_HOSTS = (urllib.parse.urlsplit(JUDGE_DEFAULT_URL).hostname,)
AGENT_TIMEOUT_SEC = 600.0
SUITE_NAME = "rubrica"


def suite_template_dir() -> Path:
    """Directory holding verify.py and test.sh.

    Mirrors validate.schema_dir(): package data beside the module so an
    installed copy can emit, overridable via RUBRICA_SUITE_DIR so a candidate
    verifier can be emitted without reinstalling.
    """
    override = os.environ.get("RUBRICA_SUITE_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent / "suite"


# Every file emit copies out of suite_template_dir() into each package's tests/.
TEMPLATE_FILES: tuple[str, ...] = ("verify.py", "test.sh")


def _read_templates() -> dict[str, bytes]:
    """Read every template file up front, or raise UsageError naming the gap.

    This runs before emit deletes or writes anything, and that ordering is the
    point. The copy used to happen last, after the package had been removed and
    six of its eight files rewritten, so a RUBRICA_SUITE_DIR pointing at an empty
    folder exited 2 having left a half-written package behind -- and check-refs
    then exited 1 naming 06-suite/<sid> as a defect in emit's output, when the
    cause was a setup problem no re-dispatch can fix. Reading the bytes here,
    rather than only checking that the files exist, also catches a file that
    exists but cannot be read, and means the per-package write cannot fail on
    the template half-way through the suite.
    """
    folder = suite_template_dir()
    contents: dict[str, bytes] = {}
    for name in TEMPLATE_FILES:
        try:
            contents[name] = (folder / name).read_bytes()
        except OSError as exc:
            raise UsageError(
                f"suite template folder {folder} has no readable {name} "
                f"({exc.strerror or type(exc).__name__}); emit copies {', '.join(TEMPLATE_FILES)} "
                "from it into every package. Check RUBRICA_SUITE_DIR, or the installed "
                "rubrica/suite package data if it is unset. Nothing in 06-suite was changed"
            ) from exc
    return contents


def bindings(world: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Capability id -> its tool binding, omitting capabilities that declare none.

    Absence is the caller's problem to report, not this function's to paper
    over: a guessed binding is a wrong tool name in the scoring path.

    Tool bindings only, and only a binding that is not empty: the
    `if cap.get("binding") and binding_kind(cap) == "tool"` clause below. An
    artifact or a system binding has no `tool`, so call_spec could not read one;
    to_contract reports a capability of another kind by its kind
    (`_other_kinds`). The truthiness test comes first because binding_kind reads
    a binding with no `kind` as a tool binding, `{}` included, and `{}` has no
    `tool` either; to_contract reports it as declaring no binding.
    """
    return {
        cap["id"]: cap["binding"]
        for cap in world.get("capabilities", [])
        if cap.get("binding") and binding_kind(cap) == "tool"
    }


# How a finding names a binding kind emit cannot drive: binding_kind's values
# other than "tool".
_KIND_WORDS = {
    "artifact": "bound to an artifact type",
    "system": "bound to a system",
}


def _other_kinds(world: dict[str, Any]) -> dict[str, str]:
    """Capability id -> its binding kind, for each capability bound to a kind
    other than a tool: the capabilities `bindings` leaves out on purpose."""
    return {
        cap["id"]: kind
        for cap in world.get("capabilities", [])
        if (kind := binding_kind(cap)) in _KIND_WORDS
    }


def call_spec(binding: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    """A {tool, args} pair for verify.py, with fixed_args merged underneath.

    The operation's own arguments win. fixed_args identifies *which* capability
    a shared tool is invoking, so a collision means the oracle is overriding the
    identity of the call it named -- better visible in the emitted contract than
    silently discarded.
    """
    return {"tool": binding["tool"], "args": {**binding.get("fixed_args", {}), **args}}


def to_contract(
    world: dict[str, Any], scenario: dict[str, Any], expected: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[tuple[str, str]]]:
    """Translate one oracle into the contract verify.py consumes.

    Returns (contract, problems). A non-empty problems list means the contract
    could not be built faithfully and None is returned rather than a package
    that scores against a guess. Problems are (pointer, message) pairs; the
    whole list is returned rather than the first, because emit gets one bounded
    repair attempt and needs every reason.

    grounded_in.seed_pointer is deliberately dropped. It is the authoring-time
    proof that a label is reachable in its own seed, enforced by check-refs; the
    container has no seed to resolve it against and carrying it would suggest
    the verifier checks something it cannot.
    """
    bound = bindings(world)
    other_kinds = _other_kinds(world)
    problems: list[tuple[str, str]] = []

    def unbound(pointer: str, capability_id: str) -> None:
        # A capability bound to an artifact type or a system is not unbound, and
        # telling the user to add binding.tool would replace a binding of the
        # right kind. emit_run does not carry a scenario whose capability_refs name
        # an artifact-bound capability (carries), but an oracle can still name one,
        # or a system-bound one, that its scenario does not list: check-refs lets
        # tool_not_called name any declared capability. Every trajectory assertion
        # and every trajectory operation whose capability has no tool binding
        # comes here, whatever its kind, so none of them reaches call_spec.
        kind = other_kinds.get(capability_id)
        if kind is not None:
            problems.append(
                (
                    pointer,
                    f"capability {capability_id!r} is {_KIND_WORDS[kind]}, not to a tool, so it "
                    "cannot be turned into a tool call: emit drives only tool bindings; name a "
                    "tool-bound capability here, or drop this entry",
                )
            )
            return
        problems.append(
            (
                pointer,
                f"capability {capability_id!r} declares no binding, so it cannot be turned into "
                "a tool call; add binding.tool and binding.fixed_args in the world model",
            )
        )

    # The same rule the coverage denominator uses (refs.binding_is_drivable), not a
    # second copy, so emit can never ship a test for a cell the denominator already
    # excluded. No `output_types`: this is a question about tool names, and only a
    # tool binding reaches here, because `bound` holds nothing else. It is a
    # backstop: a scenario can claim an undrivable capability next
    # to a drivable one, or a gate-1 hand edit can let one through, and a test whose
    # tool_called or trajectory names a route like `GET /x` is one no agent can pass
    # (verify.py's call_matches compares tool names exactly). With no `services` key
    # `tools` is None and binding_is_drivable keeps the older any-binding.tool rule,
    # so such world models emit exactly as before. tool_not_called is deliberately
    # not held to it: asserting an agent never calls a tool it does not have is
    # trivially true, not wrong.
    tools = service_tool_names(world)

    def not_a_tool(pointer: str, capability_id: str, binding: dict[str, Any]) -> bool:
        # `tools is None` first: without a services list there is nothing to hold a
        # tool name against, and binding_is_drivable would otherwise also catch a
        # binding with no `tool` -- a different defect under a wrong message.
        if tools is None or binding_is_drivable({"binding": binding}, tools):
            return False
        problems.append(
            (
                pointer,
                f"capability {capability_id!r} is bound to a tool the agent does not have "
                f"({binding.get('tool')!r} is not a tool name in the world model's services), "
                "so no agent can make this call; point binding.tool at the exact name of a "
                "services tool, or drop this capability from the scenario",
            )
        )
        return True

    assertions: list[dict[str, Any]] = []
    for i, assertion in enumerate(expected.get("assertions", [])):
        kind = assertion["kind"]
        entry: dict[str, Any] = {
            "id": f"a{i}",
            "kind": kind,
            "value": assertion["value"],
            "rationale": assertion["rationale"],
        }
        if "target" in assertion:
            entry["target"] = assertion["target"]
        if kind in DATA_KINDS or kind in JUDGE_KINDS:
            assertions.append(entry)
            continue
        if kind in TRAJECTORY_KINDS:
            capability_id = assertion["capability_id"]
            binding = bound.get(capability_id)
            if binding is None:
                unbound(f"/assertions/{i}/capability_id", capability_id)
                continue
            if kind == "tool_called" and not_a_tool(
                f"/assertions/{i}/capability_id", capability_id, binding
            ):
                continue
            entry.update(call_spec(binding, {}))
            assertions.append(entry)
            continue
        problems.append(
            (
                f"/assertions/{i}/kind",
                f"unknown assertion kind {kind!r}; the vocabulary is closed and verify.py "
                "cannot score this",
            )
        )

    trajectory_in = expected.get("trajectory", {})
    operations: list[dict[str, Any]] = []
    for i, operation in enumerate(trajectory_in.get("operations", [])):
        capability_id = operation["capability_id"]
        binding = bound.get(capability_id)
        if binding is None:
            unbound(f"/trajectory/operations/{i}/capability_id", capability_id)
            continue
        if not_a_tool(f"/trajectory/operations/{i}/capability_id", capability_id, binding):
            continue
        spec = call_spec(binding, operation.get("args", {}))
        # Carried only when the oracle set it, so a package whose oracle has no
        # mark keeps the contract bytes it had (verify.compute_reward caps on it).
        if operation.get("decisive") is True:
            spec["decisive"] = True
        operations.append(spec)

    if problems:
        return None, problems

    contract = {
        "contract": CONTRACT,
        "scenario_id": scenario["id"],
        "completion": dict(expected["completion"]),
        "assertions": assertions,
        "trajectory": {"match": trajectory_in["match"], "operations": operations},
        "weights": dict(DEFAULT_WEIGHTS),
    }
    if any(a["kind"] in JUDGE_KINDS for a in assertions):
        # The judge is shown the same text the agent got (instruction.md), so the
        # contract carries it; verify.py refuses a judge contract without one.
        contract["question"] = scenario["user_intent"].rstrip("\n")
    return contract, []


def _task_toml(scenario: dict[str, Any], world: dict[str, Any], judges: int = 0) -> str:
    target = world.get("target", {})
    payload = {
        "schema_version": HARBOR_SCHEMA_VERSION,
        "task": {
            "name": f"{SUITE_NAME}/{scenario['id']}",
            "description": scenario["title"],
        },
        "metadata": {
            "agent_type": target.get("name", "unknown"),
            "suite": SUITE_NAME,
            "goal_id": scenario["goal_id"],
            "actor_id": scenario["actor_id"],
            "hop_depth": scenario["hop_depth"],
        },
        "environment": {
            "docker_image": DOCKER_IMAGE,
            "workdir": "/",
            "mcp_servers": [{"name": "backend", "url": "${BACKEND_MCP_URL}"}],
        },
        "verifier": {"timeout_sec": VERIFIER_TIMEOUT_SEC},
        "agent": {"timeout_sec": AGENT_TIMEOUT_SEC},
    }
    if judges > 0:
        payload["verifier"] = {
            "timeout_sec": verifier_timeout_sec(judges),
            "env": {
                "RUBRICA_JUDGE_API_KEY": "${RUBRICA_JUDGE_API_KEY}",
                "RUBRICA_JUDGE_URL": "${RUBRICA_JUDGE_URL:-" + JUDGE_DEFAULT_URL + "}",
                "RUBRICA_JUDGE_FORMAT": "${RUBRICA_JUDGE_FORMAT:-anthropic}",
                "RUBRICA_JUDGE_MODEL": "${RUBRICA_JUDGE_MODEL:-" + JUDGE_DEFAULT_MODEL + "}",
                # verify.py sends the verdict schema as a structured-output
                # constraint unless this is "off", for a provider that rejects it.
                "RUBRICA_JUDGE_STRUCTURED": "${RUBRICA_JUDGE_STRUCTURED:-on}",
            },
            "network_mode": "allowlist",
            "allowed_hosts": list(JUDGE_ALLOWED_HOSTS),
        }
    return tomli_w.dumps(payload)


def _golden(expected: dict[str, Any], operations: list[dict[str, Any]]) -> dict[str, Any]:
    """The reference answer plus the calls that reach it.

    No tool *results*: nothing upstream records what the simulated backend would
    return, and inventing them would put fabricated data in the file the oracle
    agent is handed. The seed is the source of truth for results.
    """
    calls = [{"tool": op["tool"], "args": op["args"]} for op in operations]
    return {"answer": expected["answer_reference"], "tool_calls": calls}


def _provenance(scenario: dict[str, Any], expected: dict[str, Any], verdict: dict[str, Any]) -> str:
    provenance = scenario.get("provenance", {})
    alternatives = verdict.get("alternative_answers") or []
    cells = [
        f"{ref['capability_id']}/{ref['outcome_class_id']}"
        for ref in scenario.get("capability_refs", [])
    ]
    # The count the verdict has, named by its own field, as review names it.
    # emit_run carries no scenario that names an artifact-bound capability
    # (carries), so this is the tool count on every package it writes.
    found_field = MINIMUM_FOUND_FIELDS[minimum_found_unit(verdict) or "tool_calls"]
    lines = [
        "# Provenance",
        "",
        "**Status:** generated by rubrica. Every line below is copied from the run",
        "directory, never restated by hand.",
        "",
        f"- **Scenario:** `{scenario['id']}` — {scenario['title']}",
        f"- **Goal:** `{scenario['goal_id']}` for actor `{scenario['actor_id']}`",
        f"- **Declared hop depth:** {scenario['hop_depth']}",
        f"- **Discriminating fact:** {scenario['discriminating_fact']}",
        f"- **Coverage holes targeted:** {', '.join(provenance.get('hole_refs', [])) or 'none'}",
        f"- **Capability cells claimed:** {', '.join(cells) or 'none'}",
        f"- **Claims behind it:** {', '.join(provenance.get('claim_ids', [])) or 'none'}",
        f"- **Proposed in round:** {provenance.get('round', scenario['round'])}",
        "",
        "## Adversarial review",
        "",
        f"- **Verdict:** {verdict.get('verdict')}",
        f"- **Uniquely determined:** {verdict.get('uniquely_determined')}",
        f"- **Derivable without guessing:** {verdict.get('derivable_without_guessing')}",
        f"- **`{found_field}`:** {verdict.get(found_field)} "
        f"(against a declared hop depth of {scenario['hop_depth']})",
        f"- **Notes:** {verdict.get('notes', '')}",
    ]
    if alternatives:
        lines += ["", "### Alternative answers the adversary found world-consistent", ""]
        lines += [
            f"- {alt.get('answer')} — {alt.get('world_consistent_reason')}" for alt in alternatives
        ]
    lines += [
        "",
        "## Reference answer",
        "",
        expected["answer_reference"],
        "",
    ]
    return "\n".join(lines)


# Only ArtifactError reads as absence; a PermissionError still reaches cli.py's
# exit-2 path. See artifacts.read_json_or_none.
_load = read_json_or_none


def _unreadable_instance(run: RunPaths, sid: str, seed: Any | None, expected: Any | None) -> str:
    """Name each unusable instance file, distinguishing absent from unparseable.

    read_json fails the same way for both, but the repair does not. Reporting a
    truncated expected.json as "missing" sends the repair prompt to author the
    oracle again from scratch, discarding labels a human may already have read;
    saying it is present but unparseable asks for the one thing that is wrong.
    """
    bad = [
        path
        for path, payload in ((run.seed(sid), seed), (run.expected(sid), expected))
        if payload is None
    ]
    absent = [path.name for path in bad if not path.exists()]
    unparseable = [path.name for path in bad if path.exists()]
    clauses = []
    if absent:
        clauses.append(f"is missing {', '.join(absent)}")
    if unparseable:
        clauses.append(f"has unparseable JSON in {', '.join(unparseable)}")
    return f"instance {sid} " + " and ".join(clauses)


def artifact_capabilities(world: Any) -> frozenset[str]:
    """-> the ids of the world model's artifact-bound capabilities. It never raises.

    `world` is 01-world-model.json as read, any JSON value. One that is not an
    object, and a capability that is not an object or has no string id, add
    nothing.
    """
    if not isinstance(world, dict):
        return frozenset()
    return frozenset(
        cap["id"]
        for cap in dict_members(world.get("capabilities"))
        if isinstance(cap.get("id"), str) and binding_kind(cap) == "artifact"
    )


def carries(scenario: dict[str, Any], artifact_ids: frozenset[str]) -> bool:
    """Whether --format harbor carries `scenario`: it names no artifact-bound capability.

    `artifact_ids` is artifact_capabilities(world). A Harbor package is a tool
    test: an artifact instance has no expected.json, and call_spec reads
    binding["tool"], which an artifact binding does not have. One artifact-bound
    capability is enough to leave a scenario out, so a scenario that mixes kinds
    (check-refs' finding) is not half translated: no format carries it
    (emit_aeh.carried_by). A scenario whose capability_refs is not a list, or a
    ref that is not an object or names no capability, names no artifact-bound
    capability, so it is carried, as before. A capability_id that is not a
    string names none either, and is not tested against `artifact_ids`, where
    a list would raise TypeError. check-refs reports each such ref.
    """
    refs = scenario.get("capability_refs")
    return not any(
        isinstance(ref, dict)
        and isinstance(ref.get("capability_id"), str)
        and ref["capability_id"] in artifact_ids
        for ref in (refs if isinstance(refs, list) else [])
    )


def read_inputs(run: RunPaths) -> tuple[Any, Any, list[Finding]]:
    """-> (world model, scenario list, []) as read, or (None, None, [finding]) when one is absent.

    Both formats start here, so a run that lacks one of the two gives the same
    finding whichever format is asked for. Symmetric: both are required inputs,
    so a missing scenario list is a finding rather than a silent degradation to
    an empty suite. Degrading exited 0 having written nothing, which told the
    orchestrator an empty suite was a successful emit.
    """
    world = _load(run.world_model)
    if world is None:
        return (
            None,
            None,
            [Finding(run.root, "emit", "", "no world model: emit needs 01-world-model.json")],
        )
    scenarios_doc = _load(run.scenarios)
    if scenarios_doc is None:
        return (
            None,
            None,
            [Finding(run.root, "emit", "", "no scenario list: emit needs 02-scenarios.json")],
        )
    return world, scenarios_doc, []


def accepted_verdict(run: RunPaths, sid: str) -> tuple[dict[str, Any] | None, list[Finding]]:
    """-> (the challenge verdict, []) when it is `accept`, else (None, its findings).

    The challenge rule both formats hold an instance to. No verdict, or one that
    does not parse or is not an object, is a finding on the instance directory:
    challenge must judge every instance before emit runs. check-refs takes a
    verdict that is not an object as none too, and check_verdicts names its
    shape. `re-seed` is a finding on the verdict: the adversary asked for one
    re-instantiation and it has not happened. Any other verdict (`reject`)
    gives no package and no finding: the adversary threw the test out, which is
    information, not a defect.
    """
    verdict = _load(run.verdict(sid))
    if not isinstance(verdict, dict):
        return None, [
            Finding(
                run.instance_dir(sid),
                "emit",
                "",
                f"instance {sid} has no verdict; challenge must judge every instance before "
                "emit runs",
            )
        ]
    if verdict.get("verdict") == "re-seed":
        return None, [
            Finding(
                run.verdict(sid),
                "emit",
                "/verdict",
                f"instance {sid} is marked re-seed; the adversary asked for one "
                "re-instantiation and it has not happened",
            )
        ]
    if verdict.get("verdict") != "accept":
        return None, []
    return verdict, []


def emit_run(run: RunPaths) -> tuple[list[str], list[Finding]]:
    """Write a Harbor package for every accepted tool instance, and prune the rest.

    Returns (emitted scenario ids, findings). A findings list means the suite is
    incomplete and the caller exits 1; packages for the instances that did
    translate are still written, so a single unbound capability does not cost
    the whole suite.

    **Pruning is not optional.** 06-suite/ is shipped to Harbor and scored as a
    whole, so it must be a function of the current run state and nothing else.
    Replacing only the package this run rewrites leaves behind a complete,
    well-formed package for a scenario that has since stopped qualifying -- one
    the adversary threw out as ambiguous, one whose verdict flipped from
    `accept` to `re-seed`, one whose scenario disappeared from
    02-scenarios.json -- and that package would ship and be scored as a test
    somebody accepted. Nobody did.

    Pruning runs only after the emit loop actually ran. The two early returns
    (read_inputs) report a missing *input*, where the emitted set is empty for
    want of information rather than because nothing qualifies; deleting the
    whole suite on a mistyped run directory would destroy work in response to a
    typo.

    A *per-instance* defect -- no verdict, an unbound capability, an oracle that
    no longer parses -- prunes that scenario's package rather than sparing it,
    and that is not the early-return case above. The package on disk was built
    from an oracle nobody can now read, so leaving it in place would ship a test
    whose gold label cannot be checked against anything. emit is deterministic,
    so repairing the oracle and re-emitting restores the package byte for byte:
    the cost is bounded to one re-run, which is the right trade against shipping
    a test that looks accepted and is not.

    Only the scenarios this format carries are emitted: those that name no
    artifact-bound capability (carries). An artifact scenario is
    emit_aeh.emit_dataset's, and a scenario that mixes kinds is no format's.
    Neither is a finding: no re-dispatch of a stage changes which format a
    scenario needs, and an exit-1 finding would tell the orchestrator that one
    can. The CLI prints a note on stderr for each (emit_aeh.not_carried_notes).
    Such a scenario's instance files are never read here, so an artifact
    instance's missing expected.json is not this format's concern. A tool-only
    run is emitted exactly as before.
    """
    world, scenarios_doc, missing = read_inputs(run)
    if missing:
        return [], missing
    by_id = {s["id"]: s for s in scenarios_doc.get("scenarios", [])}
    artifact_ids = artifact_capabilities(world)
    # Before the loop below deletes or writes anything: a bad template folder is
    # a setup error (exit 2), and it must leave 06-suite exactly as it was.
    templates = _read_templates()

    emitted: list[str] = []
    findings: list[Finding] = []

    for sid in run.scenario_ids_with_instances():
        scenario = by_id.get(sid)
        if scenario is None or scenario.get("status") != "active":
            continue
        if not carries(scenario, artifact_ids):
            continue

        verdict, refused = accepted_verdict(run, sid)
        if verdict is None:
            findings.extend(refused)
            continue

        expected = _load(run.expected(sid))
        seed = _load(run.seed(sid))
        if expected is None or seed is None:
            findings.append(
                Finding(
                    run.instance_dir(sid),
                    "emit",
                    "",
                    _unreadable_instance(run, sid, seed, expected),
                )
            )
            continue

        # The opt-in, backstopped here as binding_is_drivable is: check-refs holds
        # it, but a hand edit at gate 3 comes after check-refs, and a package with
        # a judge reads the key and opens the network. A run that did not ask for
        # judges must never ship one.
        assertions = expected.get("assertions") if isinstance(expected, dict) else None
        if not judging_enabled(world) and isinstance(assertions, list):
            judged = [
                i
                for i, a in enumerate(assertions)
                if isinstance(a, dict) and a.get("kind") in JUDGE_KINDS
            ]
            trajectory = expected.get("trajectory")
            operations = trajectory.get("operations") if isinstance(trajectory, dict) else None
            marked = [
                i
                for i, op in enumerate(operations if isinstance(operations, list) else [])
                if isinstance(op, dict) and "decisive" in op
            ]
            findings.extend(
                Finding(
                    run.expected(sid),
                    "emit",
                    f"/trajectory/operations/{i}/decisive",
                    "this run has judging off, so emit ships no decisive mark; a mark acts "
                    "only beside an llm_judge, so remove it",
                )
                for i in marked
            )
            if marked and not judged:
                continue
            if judged:
                findings.extend(
                    Finding(
                        run.expected(sid),
                        "emit",
                        f"/assertions/{i}/kind",
                        "this run has judging off (the world model carries no judging.llm_judge: "
                        "true), so emit ships no llm_judge; check that fact with the most "
                        "robust deterministic kind instead",
                    )
                    for i in judged
                )
                continue
        elif isinstance(assertions, list):
            # With judging on, a mark beside no llm_judge acts on nothing: verify.py
            # reads one only in a contract with a judge. check-refs reports it; this
            # is the same backstop for a hand edit after check-refs.
            judged = any(isinstance(a, dict) and a.get("kind") in JUDGE_KINDS for a in assertions)
            trajectory = expected.get("trajectory")
            operations = trajectory.get("operations") if isinstance(trajectory, dict) else None
            marked = [
                i
                for i, op in enumerate(operations if isinstance(operations, list) else [])
                if isinstance(op, dict) and "decisive" in op
            ]
            if marked and not judged:
                findings.extend(
                    Finding(
                        run.expected(sid),
                        "emit",
                        f"/trajectory/operations/{i}/decisive",
                        "this instance has no llm_judge, so emit ships no decisive mark; a "
                        "mark acts only beside an llm_judge, so remove it",
                    )
                    for i in marked
                )
                continue
            # Both checks run before the instance is skipped, so a bad mark never
            # hides an args defect on the same instance until a second pass.
            marks = decisive_mark_defects(operations) if judged else []
            defects = decisive_args_defects(operations, world) if judged else []
            findings.extend(
                Finding(
                    run.expected(sid),
                    "emit",
                    f"/trajectory/operations/{i}/decisive",
                    f"{message}; emit ships no package until it does",
                )
                for i, message in marks
            )
            findings.extend(
                Finding(
                    run.expected(sid),
                    "emit",
                    f"/trajectory/operations/{i}/args",
                    f"{message}; emit ships no package until it does",
                )
                for i, message in defects
            )
            if marks or defects:
                continue
        contract, problems = to_contract(world, scenario, expected)
        if contract is None:
            findings.extend(
                Finding(run.expected(sid), "emit", pointer, message)
                for pointer, message in problems
            )
            continue

        task = run.task_dir(sid)
        # Replace rather than merge. A re-emit after a fix must not leave a
        # stale file behind, and the path is under 06-suite with a segment that
        # safe_segment has already vetted, so the tree being removed is one this
        # module wrote.
        if task.exists():
            shutil.rmtree(task)
        (task / "tests").mkdir(parents=True)

        judges = sum(1 for a in contract["assertions"] if a["kind"] in JUDGE_KINDS)
        (task / "task.toml").write_text(_task_toml(scenario, world, judges), encoding="utf-8")
        (task / "instruction.md").write_text(
            scenario["user_intent"].rstrip("\n") + "\n", encoding="utf-8"
        )
        write_json(task / "seed.json", seed)
        write_json(task / "golden.json", _golden(expected, contract["trajectory"]["operations"]))
        (task / "provenance.md").write_text(
            _provenance(scenario, expected, verdict), encoding="utf-8"
        )
        write_json(task / "tests" / "expected.json", contract)
        for name, content in templates.items():
            (task / "tests" / name).write_bytes(content)
        (task / "tests" / "test.sh").chmod(0o755)
        emitted.append(sid)

    # Prune. Every directory under 06-suite/ that this run did not emit is a
    # package for a scenario that no longer qualifies, so it goes. The names
    # come from scenario_ids_with_tasks(), which is safe-segment filtered, so
    # every path removed is one this module wrote; a hand-created directory with
    # an unsafe name is left alone rather than deleted on a guess.
    for sid in run.scenario_ids_with_tasks():
        if sid not in emitted:
            shutil.rmtree(run.task_dir(sid))

    return emitted, findings
