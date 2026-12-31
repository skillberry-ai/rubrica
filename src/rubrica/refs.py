"""Referential integrity across run artifacts: layer 2 of three.

Layer 1 (validate.py) checks that each artifact has the right shape. This
module checks what a schema cannot see: whether ids resolve across artifact
boundaries, whether declared arithmetic matches the data it summarizes, and
(Task 8) whether every assertion is reachable in its own seed.

check_all tolerates a partially-populated run directory. It runs after every
stage, so when reconcile finishes there is no 02-scenarios.json yet and that
absence is normal. A stage that should have produced an artifact and did not
is validate.validate_stage's finding, not this module's. The enumeration of
those valid partial states is executable, in tests/unit/test_refs_states.py.

**Precondition: layer 1 must have run first.** This module assumes every
artifact present is already schema-valid -- _check_reachability and
_check_seed_conformance index required keys directly and would raise KeyError
on a malformed document rather than return a finding. check_all is publicly
callable and the CLI exposes check-refs with no way to require that validate
ran, so a caller running them out of order gets a traceback, not a finding.
"""

from __future__ import annotations

import errno
import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from rubrica import fixes, pack, phase
from rubrica.artifacts import (
    ArtifactError,
    dict_members,
    read_json,
    read_json_or_none,
    sha256_of,
    str_members,
)
from rubrica.calibrate import OUTCOME_CLASSES, TASK_FILES
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.interfaces import (
    TOOL_NAME,
    claims_shape_problem,
    duplicate_service_id_message,
    duplicate_service_id_pairs,
    duplicate_service_ids,
    repeated_tool_names,
)
from rubrica.invariants import InvariantForm, machine_problem
from rubrica.invariants import evaluate as evaluate_invariant
from rubrica.parts import read_checked
from rubrica.paths import (
    RunPaths,
    duplicate_id_pairs,
    is_safe_segment,
    list_dir,
    list_json,
    scenario_case_collision_message,
    stored_name_collisions,
)
from rubrica.seal import _NESTED_READS as _SEAL_READS
from rubrica.slices import candidate_bytes_index, excluded_summary, row_bytes
from rubrica.suite import verify_artifacts as va
from rubrica.suite.verify import DATA_KINDS, TRAJECTORY_KINDS
from rubrica.utilisation import claim_utilisation

# validate.py's RFC 6901 pointer, so a finding's pointer is escaped the way
# layer 1's are, by the one rule that validate.py and survey.py share.
from rubrica.validate import _pointer as _json_pointer
from rubrica.waivers import waived_subjects

_CELL_RE = re.compile(r"\Acell:([A-Za-z0-9][A-Za-z0-9._-]*)/([A-Za-z0-9][A-Za-z0-9._-]*)\Z")
_GOAL_RE = re.compile(r"\Agoal:([A-Za-z0-9][A-Za-z0-9._-]*)\Z")

# A scenario that still counts: one the pipeline has not discarded. Shared with
# dedupe.py, which must exclude the same set -- re-proposing a pair resolved in
# an earlier round is how the enrichment loop fails to converge.
OPEN_STATUSES = frozenset({"proposed", "active"})

# A scenario the pipeline has *ruled on*: fit to instantiate when it was ruled
# on, or thrown out afterwards. This is the status set that may legitimately
# appear under 04/05/06.
#
# An earlier enumeration of this check said `active`, which contradicts the
# challenge loop it was written beside: a rejected scenario is marked
# `rejected` in 02-scenarios.json *after* it has been instantiated and judged,
# so requiring `active` made check-refs permanently dirty in a state the reject
# path prescribes, with no repair able to clear it. The reasoned commitment
# wins over the one-clause enumeration -- the
# artifact record of the rejection is what makes the honest-hole report ("87%,
# 3 cells lost to rejected scenarios") possible, so that record must survive.
#
# `proposed` and `duplicate` stay out on purpose. A `proposed` scenario
# instantiated before score ruled on it is a real defect, and so is an
# instance for a scenario dedupe folded into another.
JUDGED_STATUSES = frozenset({"active", "rejected"})


def cell_ref(capability_id: str, outcome_class_id: str) -> str:
    """Canonical hole reference for one capability x outcome-class cell."""
    return f"cell:{capability_id}/{outcome_class_id}"


def goal_ref(goal_id: str) -> str:
    """Canonical hole reference for one goal row."""
    return f"goal:{goal_id}"


def parse_hole_ref(ref: str) -> tuple[str, tuple[str, ...]]:
    """Parse a hole reference into ("cell", (cap, oc)) or ("goal", (goal,)).

    A non-string is malformed like any other unparseable ref -- ValueError, which
    every caller turns into a finding -- rather than the TypeError `re.match`
    raises on a number, which escaped into an `[internal]` line.
    """
    if not isinstance(ref, str):
        raise ValueError(f"malformed hole reference: {ref!r}")
    match = _CELL_RE.match(ref or "")
    if match:
        return "cell", (match.group(1), match.group(2))
    match = _GOAL_RE.match(ref or "")
    if match:
        return "goal", (match.group(1),)
    raise ValueError(f"malformed hole reference: {ref!r}")


# Read an artifact, or None when it does not exist yet. Only ArtifactError reads
# as absence; a PermissionError still reaches cli.py's exit-2 path.
_load = read_json_or_none


def _readable_targets(run: RunPaths) -> list[Path]:
    """Every JSON document in the run that a layer-2 check goes on to read.

    Pipeline order, so the first finding names the earliest broken artifact --
    the one a repair should start from. tests/unit/test_refs_readable.py breaks
    each of these in turn, which is what keeps the list complete: an artifact
    missing here is one whose truncation still misdirects the repair.

    The gaps partial is listed although no layer-2 check reads it, so this is
    slightly wider than its first line: it is an input to reconcile-seal, and
    listing it names a truncated one at check-refs time instead of leaving it to
    the seal's own dispatch. The services partial needs no such argument at all --
    it has two layer-2 readers of its own, check_input_dispositions for its
    accounting and check_services for the grouping itself, and the seal reads it
    too when it exists, folding it into the world model's optional `services`
    field. So unlike the gaps partial it is named here for the ordinary reason,
    and this listing is the earliest of three guards rather than the only one.
    The entities, goals and services partials are read as well as listed --
    check_input_dispositions recomputes each pass's accounting out of them. Being
    named here is not the only guard, and measurably not: the seal refuses a
    broken partial itself, exit 1 with the artifact named. And
    check_readable covers only JSON that will not parse, so a partial that parses
    to a non-object passes here; layer 1 and the seal each reject that shape by
    name. tests/unit/test_refs_reconcile_parts.py breaks each of the partials in
    turn.
    """
    # The pack copy's target.json after the manifest that records it. It is the
    # pack's one JSON file; check_pack hashes the modules and parses none of them.
    targets = [run.catalogue, run.triage, run.manifest, run.pack_target]
    targets += list_json(run.claims_dir)
    targets += [run.subjects]
    targets += list_json(run.contradictions_dir)
    targets += [
        run.capabilities_part,
        run.outcomes_part,
        run.entities_part,
        run.goals_part,
        run.gaps_part,
        run.services_part,
    ]
    # The synthesised documents, after the part they are derived from: a truncated
    # one is named here rather than left to whichever later reader hands it to the
    # harness, and check_interfaces is the reader that would otherwise treat it as
    # absent and report a missing document against the part instead. Iterated,
    # because there is one per service and none at all in a run whose target
    # declares no tools.
    targets += list_json(run.interfaces_dir)
    targets.append(run.world_model)
    # The loop's per-round documents, in the order one round writes them:
    # propose-batches' plan, every propose part, the sealed scenario list the
    # parts assemble into, then score's own part. check_batches,
    # check_scenario_parts and check_score_parts each read their own, and
    # check_scenario_parts reads the *plan* beside the parts as well -- so a
    # truncated plan left unnamed here is a checker reporting a missing batch for
    # every correct part in the round while naming the wrong artifact.
    for round_n in run.batches_rounds():
        targets.append(run.batches(round_n))
    for round_n in run.scenario_part_rounds():
        targets += [run.scenario_part(round_n, b) for b in run.scenario_part_batch_ids(round_n)]
    targets.append(run.scenarios)
    for round_n in run.score_part_rounds():
        targets.append(run.score_part(round_n))
    targets += list_json(run.coverage_dir)
    # Every instance file of either kind: a tool instance's expected.json, and an
    # artifact instance's task and two references. check_readable skips a file
    # that is absent, so on a tool run the artifact files add nothing.
    for sid in run.scenario_ids_with_instances():
        targets += [run.seed(sid), run.expected(sid), *_artifact_instance_files(run, sid)]
    targets += list_json(run.verdicts_dir)
    # Not 05-calibration/. check_calibration names each verdict there that does not
    # parse, on the verdict, and only it reads them. Listed here, one such verdict
    # would stop every other checker, and calibrate writes again only an active
    # artifact instance's: a stray verdict, or a rejected scenario's, would stop
    # them for good.
    for sid in run.scenario_ids_with_tasks():
        task = run.task_dir(sid)
        targets += [
            task / "seed.json",
            task / "golden.json",
            task / "tests" / "expected.json",
        ]
    targets.append(run.report)
    # The record of each task's one fix at gate 4, which check_fixes and gate 4's
    # rules read. Not its before/ copies: check_fixes holds each to the sha256
    # the record gives, which names a copy that does not parse as well.
    targets += [run.fix(sid) for sid in fixes.fixed_ids(run)]
    return targets


def check_readable(run: RunPaths) -> list[Finding]:
    """Every artifact that is present but is not parseable JSON, named.

    Absence is deliberately not reported: a stage that has not run yet is
    validate_stage's finding, and reporting it here would fire in states where
    nothing is wrong.
    """
    out: list[Finding] = []
    claim_files = set(list_json(run.claims_dir))
    for path in _readable_targets(run):
        if not path.is_file():
            continue
        try:
            payload = read_json(path)
        except ArtifactError as exc:
            out.append(Finding(path, "refs", "", str(exc)))
            continue
        if path in claim_files:
            problem = claims_shape_problem(payload)
            if problem is not None:
                out.append(Finding(path, "refs", "", problem))
    return out


def _claim_index(run: RunPaths) -> dict[str, list[Path]]:
    """Claim id -> every claims file defining it, one entry per definition.

    A list rather than a set: two definitions of one id in the *same* file is
    as much of a reconciliation hazard as two across files, and a set would
    hide it. check_manifest reports any id with more than one entry.
    """
    index: dict[str, list[Path]] = {}
    for path in list_json(run.claims_dir):
        payload = _load(path)
        if not isinstance(payload, dict):
            continue
        # Guarded although check_readable's claims_shape_problem short-circuits
        # check_all on these shapes first: the index must not depend on its caller
        # having run that gate, and a bare index here once raised into [internal].
        for claim in dict_members(payload.get("claims")):
            if (claim_id := _str_or_none(claim.get("id"))) is not None:
                index.setdefault(claim_id, []).append(path)
    return index


def _claim_ids(run: RunPaths) -> set[str]:
    """Every claim id across every 01-claims file."""
    return set(_claim_index(run))


def _claims_by_artifact(run: RunPaths) -> dict[str, list[dict]]:
    """artifact_id -> its claim records, from 01-claims/ itself.

    Keyed on the payload's own `artifact_id` rather than the filename, because
    that is the field every other checker resolves against and a mismatch
    between the two is check_manifest's finding, not this reader's. Not silently,
    though: a claims file whose payload names an artifact the manifest does not
    register lands under a key no accounting row can name, so
    check_input_dispositions reports a consequential own_kind_total disagreement
    against the partial as well, and one defect ends up naming two artifacts.
    check_manifest's is the finding to repair from.
    """
    out: dict[str, list[dict]] = {}
    for path in list_json(run.claims_dir):
        payload = _load(path)
        if not isinstance(payload, dict):
            continue
        artifact_id = payload.get("artifact_id")
        if not isinstance(artifact_id, str):
            continue
        out.setdefault(artifact_id, []).extend(dict_members(payload.get("claims")))
    return out


def _claim_refs_in(node: Any) -> list[str]:
    """Every id in every `claims` array anywhere in a document.

    A walk rather than a per-part list of paths: the reconcile partials each nest
    their citations differently -- an entity carries them on itself and on each
    invariant, the outcomes part two levels down inside an `outcomes` record --
    and a path list would need revising by whoever nests a new element, which is
    the drift this module's "$ref, do not restate" rule refuses elsewhere. An
    inputs_seen row has no `claims` key, so the accounting cannot count itself.

    An explicit stack rather than recursion (T-244): read_json accepts a value
    nested a few thousand levels deep, one Python frame per level then raised
    RecursionError past check-refs as a lone [internal] line against the run
    root, hiding every real finding. The loop still walks the whole document, so
    a stray deep value costs nothing and layer 1 names its file. The ids come out
    in a different order from the recursive walk's, which is harmless: the one
    caller uses the result as a set.
    """
    found: list[str] = []
    stack: list[Any] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            children: list[Any] = []
            for key, value in current.items():
                if key == "claims":
                    found.extend(str_members(value))
                else:
                    children.append(value)
            stack.extend(children)
        elif isinstance(current, list):
            stack.extend(current)
    return found


def _cells_walkable(world: Any) -> bool:
    """Whether `_cells`, `drivable_cells` and `narrowed_cells` can walk `world`.

    Those three index `cap["id"]` and `oc["id"]` bare, and stay that way on
    purpose: `brief._cell_counts` reads their raise as "could not be counted" and
    says so at gate 1. A checker asks this first instead, so a capability with no
    id, or outcome classes that are not a list of objects, becomes a finding (in
    check_world_model, which owns the shape) or a skip (everywhere else) rather
    than an `[internal]` line naming no artifact.
    """
    if not isinstance(world, dict):
        return False
    capabilities = world.get("capabilities", [])
    if not isinstance(capabilities, list):
        return False
    for cap in capabilities:
        # Strings, not merely hashable: the cell sets are sorted, and a number
        # beside a string in one raises TypeError.
        if not isinstance(cap, dict) or not isinstance(cap.get("id"), str):
            return False
        classes = cap.get("outcome_classes", [])
        if not isinstance(classes, list):
            return False
        for oc in classes:
            if not isinstance(oc, dict) or not isinstance(oc.get("id"), str):
                return False
    return True


def _cells(world: dict) -> set[tuple[str, str]]:
    """Every (capability_id, outcome_class_id) pair the world model declares."""
    return {
        (cap["id"], oc["id"])
        for cap in world.get("capabilities", [])
        for oc in cap.get("outcome_classes", [])
    }


def drivable_cells(
    world: dict, *, output_types: frozenset[str] = frozenset()
) -> set[tuple[str, str]]:
    """The cells a scenario could actually be driven through the target on.

    `_cells` above and this are deliberately two functions, and collapsing them
    is the mistake this split exists to prevent. `_cells` answers "does this
    reference resolve" -- it backs hole refs, scenario capability_refs and batch
    hole_refs -- so it must stay wide, or a scenario on an undrivable cell reads
    as naming a cell the world model does not declare. This one answers "is this
    cell in the denominator", which is a narrower question with a different right
    answer.

    Keyed on `binding.tool` naming a tool in the world model's `services` (see
    `binding_is_drivable`; a world model with no `services` key keeps the older
    any-`binding.tool` rule). That older floor is one notch tighter than the test
    `emit_harbor.bindings` keeps a capability by: a binding object that is not empty and
    is of the tool kind (the `if cap.get("binding") and binding_kind(cap) == "tool"`
    clause of its comprehension). It is tighter because `emit_harbor.call_spec` then
    reads `binding["tool"]` unguarded -- cited by function rather than by line,
    since line numbers here went stale once already -- so the denominator equals
    what the pipeline can actually ship, not merely what it retains. For a tool
    binding the two predicates disagree on exactly one shape, a binding that is
    not empty and has no `tool`, and do not "align" them: that shape crashes
    call_spec, so it belongs outside the denominator rather than inside the suite.
    Measured on run-20260827-070444: 24 capabilities, 5 bound, 37 of 56 cells
    counted against a suite that could never contain them, with both gate layers
    exiting 0.

    The proxy is lossy and knowingly so: of the 37 excluded cells on that run, 29
    were correctly excluded (dependency declarations from pyproject.toml, and real
    surfaces on another interface) and 8 were real agent-level behaviour that
    `binding`'s tool shape cannot express at all -- see docs/design/limitations.md
    on why that is recorded rather than fixed here.

    The binding is read through an isinstance test rather than
    `cap.get("binding", {})`: an explicit `binding: null` is what a hand-edit at
    gate 1 produces, and that spelling returns None and raises AttributeError on
    the chained `.get`.

    A set of distinct pairs, for _cells' reason: the seal writes len() of this and
    check_world_model recomputes it, so a sum of per-capability counts would
    diverge the moment an id repeated.

    `output_types` is the run's `run_output_types`, for an artifact binding (see
    `binding_is_drivable`). A caller that holds a RunPaths computes it once and
    passes it on. The default is empty, so a caller that does not pass it counts
    no artifact cell, and a tool-only run gives the same number either way.
    """
    tools = service_tool_names(world)
    return {
        (cap["id"], oc["id"])
        for cap in world.get("capabilities", [])
        if binding_is_drivable(cap, tools, output_types=output_types)
        for oc in cap.get("outcome_classes", [])
    }


def service_tool_names(world: dict) -> set[str] | None:
    """Every `services[].tools[].name` the world model declares, or None.

    None means the world model carries no `services` key at all, and that is a
    different answer from an empty set on purpose. A world model sealed before the
    services pass existed -- both committed `recorded/` world models, and every run
    whose services pass never ran -- has no tool list to hold a binding against, so
    `binding_is_drivable` keeps the older rule for it (any `binding.tool` counts)
    rather than declaring its whole surface undrivable. A `services` key that is
    present, even `[]`, is a pass's statement of which tools the agent has, and is
    held to.

    Guarded per element rather than trusting layer 1, for `_as_list`'s reason:
    check_all has no ordering guarantee that a malformed `services` has been
    rejected before this reads it, and the seal calls it on a partial layer 1 has
    not seen yet. A present but malformed value narrows to the tool names that can
    be read, so it can only ever count less, never invent a tool.
    """
    if "services" not in world:
        return None
    return {
        tool["name"]
        for service in dict_members(world["services"])
        for tool in dict_members(service.get("tools"))
        if isinstance(tool.get("name"), str)
    }


# The `kind` values of world-model-0.1.json's `$defs/binding`, in its order.
BINDING_KINDS = ("tool", "artifact", "system")


def binding_kind(cap: dict) -> str | None:
    """-> the kind of `cap`'s binding: "tool", "artifact" or "system". None when it has none.

    A binding with no `kind` is a tool binding, so every world model written
    before the key existed reads as it did. None also for a binding that is not
    an object, or whose `kind` is not one of the three: layer 1 rejects both, and
    a caller must not count such a binding as any kind. `in` on a tuple compares
    with `==`, so an unhashable `kind` (a hand-edit, a list) does not raise.
    """
    binding = cap.get("binding")
    if not isinstance(binding, dict):
        return None
    kind = binding.get("kind", "tool")
    return kind if kind in BINDING_KINDS else None


# The values of world-model-0.1.json's goal `hop_unit`, in its order.
HOP_UNITS = ("tool_calls", "rules")

# Why a scenario's hop depth counts its unit (scenario_hop_unit), for the
# findings that name the unit.
_HOP_UNIT_REASONS = {
    "rules": "every capability it names is artifact-bound",
    "tool_calls": "not every capability it names is artifact-bound",
}

# The verdict-0.1.json field that records the fewest hops the adversary needed,
# for each hop unit. A verdict has exactly one of the two (the schema's
# if/then/else), and check_verdicts holds it to the one of its scenario's unit.
MINIMUM_FOUND_FIELDS = {
    "tool_calls": "minimum_tool_calls_found",
    "rules": "minimum_rules_found",
}


def minimum_found_unit(verdict: dict) -> str | None:
    """-> the hop unit `verdict`'s count is in: "tool_calls" or "rules".

    The unit of the one MINIMUM_FOUND_FIELDS field the verdict has. None when it
    has neither or both: layer 1 rejects both shapes, and with both there is no
    way to tell which count the adversary meant.
    """
    units = [unit for unit, field in MINIMUM_FOUND_FIELDS.items() if field in verdict]
    return units[0] if len(units) == 1 else None


def minimum_found(verdict: dict) -> int | None:
    """-> the fewest hops the adversary needed: whichever of the two counts the verdict has.

    None when it has neither or both (minimum_found_unit). On a verdict that
    layer 1 accepts the value is an int. A hand-edited value is returned as the
    document holds it, so a report can show it; a caller that compares it with
    a hop depth checks its type first, as check_verdicts and summary.scenarios
    do.
    """
    unit = minimum_found_unit(verdict)
    return None if unit is None else verdict[MINIMUM_FOUND_FIELDS[unit]]


def _named_capabilities(world: dict, scenario: dict) -> list[dict | None]:
    """-> one entry for each of `scenario`'s capability refs, in order.

    The entry is the capability the ref names, or None when the world model does
    not declare it. A ref that is not an object, or whose `capability_id` is not
    a string, is None too: layer 1 rejects both, and a string test before the
    lookup keeps an unhashable id from raising.
    """
    by_id = {
        cap["id"]: cap
        for cap in _as_list(world.get("capabilities"))
        if isinstance(cap, dict) and isinstance(cap.get("id"), str)
    }
    named: list[dict | None] = []
    for ref in _as_list(scenario.get("capability_refs")):
        cap_id = ref.get("capability_id") if isinstance(ref, dict) else None
        named.append(by_id.get(cap_id) if isinstance(cap_id, str) else None)
    return named


def scenario_binding_kind(world: dict, scenario: dict) -> str | None:
    """-> the binding kind that every capability `scenario` names shares, or None.

    None when the scenario names capabilities of two or more kinds, a capability
    the world model does not declare, a capability whose `binding_kind` is None,
    or no capability at all. check_scenarios reports a scenario that mixes kinds,
    and a scenario that names a missing capability already has its own finding.
    It never raises.
    """
    kinds = {
        binding_kind(cap) if cap is not None else None
        for cap in _named_capabilities(world, scenario)
    }
    if len(kinds) != 1:
        return None
    (kind,) = kinds
    return kind


def _named_cells(world: dict, scenario: dict) -> list[tuple[dict, dict] | None]:
    """-> one entry for each of `scenario`'s capability refs, in order.

    The entry is (capability, outcome class) for the cell the ref names. It is
    None when the ref names no cell the world model declares: the capability is
    not declared (_named_capabilities), the ref's `outcome_class_id` is not a
    string, or the capability has no outcome class with that id. The one reading
    of a scenario's cells, for check_scenarios' exempt rule and for
    scenario_outcome_class, so the two cannot disagree. It never raises.
    """
    cells: list[tuple[dict, dict] | None] = []
    refs = _as_list(scenario.get("capability_refs"))
    for ref, cap in zip(refs, _named_capabilities(world, scenario), strict=True):
        # A ref whose outcome_class_id is not a string names no cell. Without this
        # test, a ref with no outcome_class_id matched a class with no id (None ==
        # None), and the class's absent id raised KeyError in the exempt rule.
        oc_id = ref.get("outcome_class_id") if cap is not None else None
        if not isinstance(oc_id, str):
            cells.append(None)
            continue
        outcome_class = next(
            (
                oc
                for oc in _as_list(cap.get("outcome_classes"))
                if isinstance(oc, dict) and oc.get("id") == oc_id
            ),
            None,
        )
        cells.append(None if outcome_class is None else (cap, outcome_class))
    return cells


def scenario_outcome_class(world: dict, scenario: dict) -> str:
    """-> the outcome class that calibrate holds `scenario`'s task to.

    One of calibrate.OUTCOME_CLASSES: "exempt" when every cell the scenario names
    is exempt, "underspecified" when any cell is underspecified, and "success"
    otherwise. The cells are read as check_scenarios' exempt rule reads them
    (_named_cells). A cell that cannot be resolved counts as success, and it
    already has its own finding in check_scenarios. A scenario that names no cell
    at all is success, because it has no exempt cell; layer 1 rejects it. A
    scenario that mixes exempt cells with success cells is success too, and
    check_scenarios reports the mix. It never raises: a `kind` is only compared
    with `==`, so an unhashable one does not raise.
    """
    kinds = [
        "success" if cell is None else cell[1].get("kind") for cell in _named_cells(world, scenario)
    ]
    if kinds and all(kind == "exempt" for kind in kinds):
        return "exempt"
    if "underspecified" in kinds:
        return "underspecified"
    return "success"


def scenario_hop_unit(world: dict, scenario: dict) -> str:
    """-> what `scenario`'s hop depth counts: "rules" or "tool_calls".

    "rules" only when every capability it names is artifact-bound
    (`scenario_binding_kind` is "artifact"): such a scenario is driven by the
    files the target writes, and its depth counts the rules of those files that
    it combines. "tool_calls" for every other scenario, so a tool-only run counts
    every depth as it did before units existed.

    The one rule for a scenario's unit. rounds.goal_matrix counts a scenario in a
    goal's row only when this equals `goal_hop_unit(goal)`, check_coverage
    recomputes the row with it, and check_scenarios reports a scenario whose unit
    is not its goal's. So the three cannot disagree. check_verdicts uses it too:
    a verdict records its count in the field of this unit (MINIMUM_FOUND_FIELDS).
    """
    return "rules" if scenario_binding_kind(world, scenario) == "artifact" else "tool_calls"


def _kind_unknown(world: dict, scenario: dict) -> bool:
    """Whether `scenario`'s binding kind cannot be known, for a cause check_scenarios reports.

    Three causes: it names a capability the world model does not declare, which
    has no binding to read; it names capabilities of two or more known binding
    kinds; or it names an artifact-bound capability and a capability with no
    binding of a known kind, so it is neither an artifact scenario nor a tool
    one. check_scenarios reports each against 02-scenarios.json. A capability
    that is declared but unbound is not a cause on its own: it is known not to
    be artifact-bound, and a tool run's scenario may name one. It never raises.
    """
    named = _named_capabilities(world, scenario)
    if any(cap is None for cap in named):
        return True
    kinds = {kind for cap in named if (kind := binding_kind(cap)) is not None}
    if len(kinds) > 1:
        return True
    return "artifact" in kinds and scenario_binding_kind(world, scenario) != "artifact"


def _known_hop_unit(world: dict | None, scenario: dict | None) -> str | None:
    """-> scenario_hop_unit(world, scenario), or None when the unit cannot be known.

    It cannot be known with no world model, with no scenario, or when the
    scenario's binding kind cannot be known (_kind_unknown): it names a
    capability the world model does not declare, so whether every capability
    is artifact-bound is not known; it names capabilities of two binding kinds;
    or it names an artifact-bound capability next to one with no binding. The
    unit of the last two check_scenarios does not check either. It never raises.
    """
    if world is None or not isinstance(scenario, dict) or _kind_unknown(world, scenario):
        return None
    return scenario_hop_unit(world, scenario)


def goal_hop_unit(goal: dict) -> str:
    """-> what `goal`'s hop depths count: its `hop_unit`, or "tool_calls".

    "tool_calls" when the key is absent, so every world model written before the
    key existed reads as it did. Also for a value that is not one of HOP_UNITS:
    layer 1 rejects it. `in` on a tuple compares with `==`, so an unhashable
    value does not raise.
    """
    unit = goal.get("hop_unit")
    return unit if unit in HOP_UNITS else "tool_calls"


def binding_is_drivable(
    cap: dict, tools: set[str] | None, *, output_types: frozenset[str] = frozenset()
) -> bool:
    """Whether `cap`'s binding names something the agent can drive.

    By the binding's kind (`binding_kind`):

    - An artifact binding is drivable when `artifact_types` is a non-empty list
      and every type in it is in `output_types`, the output types of the run's
      target pack (`run_output_types`). The agent drives such a capability by
      writing those files. An input type is what the target reads, and a type
      the pack does not have is a name nothing defines, so either one makes the
      binding not drivable. With no usable pack, `output_types` is empty and no
      artifact binding is drivable.
    - A system binding never is: it names an endpoint or a function, and the
      agent cannot call one.
    - A tool binding (also when `kind` is absent) follows the rule below, and
      `output_types` does not change it.
    - A binding that is not an object, or whose `kind` is not one of the three,
      is not drivable. Layer 1 rejects both.

    For a tool binding, `tools` is `service_tool_names(world)`. With None (no
    `services` key) any non-empty `binding.tool` counts, which is the rule every
    run had before this narrowed. With a set, the name must be in it *exactly* --
    no prefix or case folding, because `suite/verify.py`'s `call_matches`
    compares tool names exactly and rb-reconcile-capabilities is told to copy
    them exactly, so a folded match would count a cell no emitted test could pass.

    Measured on hermes run-20261110-150134: 117 capabilities bound, 7 of them to
    one of the 21 tools its services listed (all spelled in full, like
    `mcp__builtin__jira_search`); the other 110 were bound to strings like
    `POST /api/sessions` -- an HTTP route or a function, which no agent tool call
    can hit, yet every one of them sat in the denominator and got tests.

    Shared with `brief._excluded_lines` and `rounds.seal_score`, so the brief's
    excluded list, the injected `unreachable` holes and the denominator cannot
    disagree about which capabilities are out.
    """
    kind = binding_kind(cap)
    if kind == "artifact":
        types = cap["binding"].get("artifact_types")
        # isinstance before `in`, for the tool rule's reason below: a hand-edited
        # list member that is not a string (a list) would raise on a frozenset.
        return (
            isinstance(types, list)
            and bool(types)
            and all(isinstance(name, str) and name in output_types for name in types)
        )
    if kind != "tool":
        return False
    binding = cap["binding"]
    tool = binding.get("tool")
    if not tool:
        return False
    # isinstance before `in`: a non-string tool (a hand-edit, a list) would raise
    # TypeError on an unhashable value, and it is not a tool name in any case.
    return tools is None or (isinstance(tool, str) and tool in tools)


def narrowed_cells(
    world: dict, *, output_types: frozenset[str] = frozenset()
) -> set[tuple[str, str]]:
    """The cells the older drivable rule counted and the current one does not.

    Empty unless the world model has a `services` key: without one,
    `binding_is_drivable` still applies the older rule, so nothing narrowed. With
    one, these are the cells whose `binding.tool` is non-empty but names no tool
    in `services` -- the exact difference T-101's narrowing made.

    Exists so a run sealed (or scored) before that narrowing can be told apart
    from a run whose stage got the count wrong. Measured on the five autotrade
    runs sealed before the change: every one failed check-refs with around a
    hundred findings, none of which said the rule had moved or how to recover,
    and every sealed `capability_cells` equalled the older rule's count exactly.
    The owner ruled (2026-11-23) to keep the strict rule and name the cause and
    the fix rather than grandfather such runs, so this feeds a message, never a
    pass.

    `output_types` goes to both rules. The narrowing is about tool names only,
    so an artifact cell is drivable under both rules or under neither, and it is
    never in this set.
    """
    tools = service_tool_names(world)
    if tools is None:
        return set()
    return {
        (cap["id"], oc["id"])
        for cap in world.get("capabilities", [])
        if binding_is_drivable(cap, None, output_types=output_types)
        and not binding_is_drivable(cap, tools, output_types=output_types)
        for oc in cap.get("outcome_classes", [])
    }


def sealed_before_narrowing(world: dict, *, output_types: frozenset[str] = frozenset()) -> bool:
    """Whether the sealed `capability_cells` is the older rule's count, not today's.

    True only when some cell narrowed and the declared number equals the current
    count plus exactly those cells -- i.e. what the any-`binding.tool` rule gives.
    A miscount that happens to differ from both rules stays an ordinary finding.
    `output_types` is `drivable_cells`', so the artifact cells are in the count.
    """
    narrowed = narrowed_cells(world, output_types=output_types)
    denominator = world.get("denominator")
    declared = denominator.get("capability_cells") if isinstance(denominator, dict) else None
    current = len(drivable_cells(world, output_types=output_types))
    return bool(narrowed) and declared == current + len(narrowed)


# The fix, spelled once so the finding and gate-brief cannot drift apart on it.
# `score` is the prompt stage (a paid dispatch); `reconcile-seal` and `score-seal`
# are code.
RESEAL_FIX = "re-run `rubrica reconcile-seal`, then `score` and `score-seal`"


def _dupes(values: list[str]) -> list[str]:
    # key=str: a hand-edited id can be a number beside strings, and sorting the
    # two together raises TypeError.
    return sorted({v for v in values if values.count(v) > 1}, key=str)


def _as_list(value: Any) -> list:
    """`value` if it is a list, else `[]`.

    Every list-typed field check_triage iterates is schema-required to be an
    array, but check_all has no ordering guarantee that layer 1 has rejected a
    malformed document before layer 2 reads it. `value or []` is not a
    sufficient guard on its own: it only substitutes on a *falsy* value, and a
    truthy non-list (an int, a non-empty string) still reaches a bare `for`
    loop and raises TypeError rather than being skipped -- measured directly
    below, where `"sources": "not-a-list"` used to do exactly that.
    """
    return value if isinstance(value, list) else []


def _str_or_none(value: Any) -> str | None:
    """`value` if it is a string, else `None`.

    Every id check_triage resolves against a dict or set key is
    schema-required to be a string, but the same ordering gap means one can
    arrive as a list or a dict instead -- and `x in some_dict` or
    `some_set.add(x)` raises TypeError on an unhashable `x` rather than
    producing a finding. Routing every id through this before it touches a
    dict or set keeps the lookup on a guaranteed-hashable value; the
    mismatched value itself stays visible in the message, which is why call
    sites keep reporting the original (`cid!r`), not this function's result.
    """
    return value if isinstance(value, str) else None


def _hashable(value: Any) -> bool:
    """Whether `value` can key a set or dict lookup. JSON's only unhashable values
    are arrays and objects; `x in some_set` raises TypeError on either."""
    return not isinstance(value, list | dict)


def _member(value: Any, container: set | dict) -> bool:
    """`value in container`, False for a value that cannot be looked up at all.

    A tuple is hashable only if its members are, so a cell pair carrying an
    array is tested member by member rather than trusted.
    """
    if isinstance(value, tuple):
        if not all(_hashable(v) for v in value):
            return False
    elif not _hashable(value):
        return False
    return value in container


def _ids_or_none(members: Any) -> set | None:
    """The hashable `id`s of a world-model container's object members, or None
    when the container is not an array (check_world_model's finding), so the
    reference check against it is skipped rather than run against nothing."""
    if not isinstance(members, list):
        return None
    return {m["id"] for m in dict_members(members) if "id" in m and _hashable(m["id"])}


def _is_number(value: Any) -> bool:
    """An int or float, never a bool -- the values `>` may compare a bound with."""
    return isinstance(value, int | float) and not isinstance(value, bool)


def _shape_name(value: Any) -> str:
    """How a finding names a value of the wrong shape: `null`, `a number`, ..."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, int | float):
        return "a number"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, list):
        return "an array"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


def _array(doc: dict, key: str, report: Callable[[str, str], None], at: str = "") -> list:
    """`doc[key]` when it is a list; otherwise `[]`, plus one finding at `/key`
    when the key is present with the wrong shape.

    For a schema-required array a checker iterates. `_as_list` alone would skip a
    wrong shape silently, and the T-250 sweep's rule is that a malformed artifact
    is a finding naming it -- so the one checker that owns the field calls this,
    and any other reader of the same field stays on `_as_list` so one defect is
    one line. An *absent* key stays silent, as every reader treated it before:
    a missing required key is layer 1's finding, and reporting it here would add
    a line to runs built from minimal fixtures that never carried the field.

    `at` is the pointer of `doc` itself, for a field nested inside an element.
    """
    value = doc.get(key)
    if isinstance(value, list):
        return value
    if key not in doc:
        return []
    report(
        f"{at}/{key}", f"`{key}` is {_shape_name(value)}, not an array, so nothing in it was read"
    )
    return []


def _scalar(
    doc: dict, key: str, report: Callable[[str, str], None], at: str, expected: str
) -> None:
    """One finding when `doc[key]` is present and not of the `expected` kind
    ("an integer" or "a string"). An absent key stays layer 1's, as in `_array`."""
    if key not in doc:
        return
    value = doc[key]
    if expected == "a string":
        ok = isinstance(value, str)
    else:
        ok = isinstance(value, int) and not isinstance(value, bool)
    if not ok:
        report(f"{at}/{key}", f"`{key}` is {_shape_name(value)}, not {expected}")


def _objects(items: list, at: str, report: Callable[[str, str], None]) -> list[tuple[int, dict]]:
    """The (index, member) pairs of `items` that are objects, plus one finding per
    member that is not. For the one loop that owns an array's elements: before
    T-250 a non-object member was skipped silently or raised into `[internal]`,
    and either way check-refs named nothing. Every other loop over the same
    array keeps `dict_members`, so one defect is one line.

    The pointer is the array's, with the index in the message: a pointer into an
    element that is not an object would point into something with no fields,
    and tests/unit/test_refs_planning.py holds that no finding points below an
    unreadable `gaps` element.
    """
    pairs: list[tuple[int, dict]] = []
    for i, item in enumerate(items):
        if isinstance(item, dict):
            pairs.append((i, item))
        else:
            report(
                at,
                f"element {i} is {_shape_name(item)}, not an object, so nothing in it was read",
            )
    return pairs


def _object(doc: dict, key: str, report: Callable[[str, str], None], at: str = "") -> dict:
    """`_array`'s twin for a schema-required object field."""
    value = doc.get(key)
    if isinstance(value, dict):
        return value
    if key not in doc:
        return {}
    report(
        f"{at}/{key}", f"`{key}` is {_shape_name(value)}, not an object, so nothing in it was read"
    )
    return {}


def _load_object(path: Path) -> dict | None:
    """`_load`, with a document that is not an object read as absent.

    Only for the documents check_documents covers: that checker names such a
    document once, so every other reader may skip it rather than raise on it.
    """
    document = _load(path)
    return document if isinstance(document, dict) else None


def _object_documents(run: RunPaths) -> list[Path]:
    """The documents check_documents holds to being a JSON object.

    Exactly those whose readers had no `is not a JSON object` finding of their
    own -- each skipped such a document as absent, or raised on it. The claims
    files (check_readable), the batch plans, the propose and score parts, the
    instances, the verdicts and the smoke report each already name the shape,
    and listing them here would print one defect twice; `_null_documents` is
    the one case those readers miss.
    """
    paths = [run.catalogue, run.slices]
    paths += list_json(run.slices_dir)
    paths += [run.objective]
    paths += list_json(run.dispositions_dir)
    paths += [run.audit, run.triage, run.manifest, run.subjects]
    paths += list_json(run.contradictions_dir)
    paths += [run.capabilities_part, run.outcomes_part]
    paths += list_json(run.interfaces_dir)
    paths += [run.world_model, run.scenarios, run.coverage_latest]
    paths += [run.task_dir(s) / "tests" / "expected.json" for s in run.scenario_ids_with_tasks()]
    return paths


def _null_documents(run: RunPaths) -> list[Path]:
    """Documents whose readers name a non-object one but read `null` as absent.

    `_load` returns None for both, so a `null` instance, verdict or report was
    skipped as not-yet-written while the file sat on disk.
    """
    paths: list[Path] = []
    for sid in run.scenario_ids_with_instances():
        paths += [run.seed(sid), run.expected(sid)]
    paths += list_json(run.verdicts_dir)
    paths.append(run.report)
    return paths


def check_documents(run: RunPaths) -> list[Finding]:
    """Every present document in `_object_documents` whose top level is an object.

    The T-250 sweep's one home for this shape. Before it, `[]`, `7` or `"x"` in
    place of any of these raised out of whichever checker read it first, into an
    `[internal]` line naming the run root; and a `null` one read as absent, so
    check-refs exited 0 over a run with a broken artifact in it.
    """
    out: list[Finding] = []
    null_only = set(_null_documents(run))
    for path in [*_object_documents(run), *sorted(null_only)]:
        if not path.is_file():
            continue
        # read_json rather than _load, because _load cannot tell a `null`
        # document from an absent one. An unparseable one is check_readable's or
        # its own checker's finding (the triage parts are outside
        # _readable_targets and self-guard), so it is skipped here.
        try:
            document = read_json(path)
        except ArtifactError:
            continue
        if path in null_only and document is not None:
            continue
        if not isinstance(document, dict):
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"{path.name} is {_shape_name(document)}, not a JSON object, so no check "
                    "that reads it could run",
                )
            )
    return out


def _scenarios_by_id(doc: Any) -> dict[str, dict]:
    """`02-scenarios.json`'s scenarios keyed by their string id.

    check_instances and check_verdicts only look scenarios up; the document's
    shape is check_scenarios' and layer 1's to report. A non-object document, a
    non-object member, or a non-string id is skipped here rather than raising
    (`s["id"]` on a member with none, or an unhashable id as a dict key).
    """
    if not isinstance(doc, dict):
        return {}
    return {
        sid: s
        for s in dict_members(doc.get("scenarios"))
        if (sid := _str_or_none(s.get("id"))) is not None
    }


# The three lookups below were each written out by hand at two or three sites
# (check_audit and check_triage share the first two; check_disposition_parts,
# check_objective and check_triage the third). One home each, for the reason
# artifacts.dict_members gives: copies of one guard drift apart.


def _deficiency_ids(doc: dict) -> set[str]:
    """Every string `deficiency_id` among `doc["deficiencies"]`'s dict members."""
    return {_str_or_none(d.get("deficiency_id")) for d in dict_members(doc.get("deficiencies"))} - {
        None
    }


def _projected_candidate_ids(doc: dict) -> set[str]:
    """Every string `candidate_id` some `doc["projections"][].sources[]` names."""
    return {
        _str_or_none(source.get("candidate_id"))
        for projection in dict_members(doc.get("projections"))
        for source in dict_members(projection.get("sources"))
    } - {None}


def _catalogue_candidates(catalogue: Any) -> dict[str, dict]:
    """The catalogue's candidates keyed by `candidate_id`, string ids only.

    `{}` for a catalogue that is not a dict. A duplicate id keeps the last
    candidate carrying it -- the dict comprehension's own behaviour, and what
    every site this replaced did.
    """
    if not isinstance(catalogue, dict):
        return {}
    return {
        cid: c
        for c in dict_members(catalogue.get("candidates"))
        if isinstance(cid := c.get("candidate_id"), str)
    }


def check_catalogue(run: RunPaths) -> list[Finding]:
    """Conditional constraints over 00-catalogue.json that layer 1 cannot state.

    An absent catalogue is not a finding: a run minted through `intake --input`
    never had one, and treating that as a defect would report every pre-triage
    run as broken. Same ruling as intake's and smoke's absence from
    manifest.stages.
    """
    catalogue = _load(run.catalogue)
    if not isinstance(catalogue, dict):
        return []
    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(run.catalogue, "refs", pointer, message))

    # Shape only for `excluded`: check_slices walks it, and this is the
    # catalogue's owner, so a wrong-shaped one is named once, here.
    _array(catalogue, "excluded", report)
    candidates = catalogue.get("candidates")
    if not isinstance(candidates, list):
        _array(catalogue, "candidates", report)
        return out

    ids = [c.get("candidate_id") for c in dict_members(candidates)]
    # By paths.segment_key, not exactly: an admitted candidate_id becomes an
    # artifact id and a file under 00-inputs/, so on a case-insensitive disk
    # `orders-capture` and `Orders-Capture` are one file and intake's second
    # copy overwrites the first. Reported here, against the catalogue that
    # carries both, rather than later against a manifest no stage can repair.
    for first, repeat in duplicate_id_pairs(ids):
        if first == repeat:
            report("/candidates", f"duplicate candidate_id {first!r}")
        else:
            report(
                "/candidates",
                f"candidate_ids {first!r} and {repeat!r} differ only in case: on a "
                "case-insensitive filesystem they would share one file in 00-inputs/",
            )
    known = {i for i in ids if isinstance(i, str)}

    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            continue
        origin = candidate.get("origin")
        pointer = f"/candidates/{index}"
        if origin == "corpus" and not candidate.get("path"):
            report(f"{pointer}/path", "a corpus candidate must carry the path it was read from")
        if origin == "container_element":
            container = candidate.get("container")
            if not isinstance(container, dict):
                report(f"{pointer}/container", "a container element must name its container")
                continue
            parent = container.get("candidate_id")
            if parent not in known:
                report(
                    f"{pointer}/container/candidate_id",
                    f"no such candidate {parent!r} to have been exploded from",
                )
        if origin == "projection" and not isinstance(candidate.get("provenance"), dict):
            report(
                f"{pointer}/provenance",
                "an adopted projection must record the projection_id it satisfies",
            )
    return out


def _and_join(items: list[str]) -> str:
    """ "a and b" for two items, "a, b, and c" for more -- never a bare comma list.

    Called on candidate coverage overlaps and on a hole ref assigned to more than
    one batch. Both are rare enough (a hand-edited plan, not a normal
    `write_slices` or `write_batches` output) that this exists purely so the
    message reads as English rather than "a, b" for the common two-item case.
    """
    if len(items) <= 1:
        return ", ".join(items)
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def check_slices(run: RunPaths) -> list[Finding]:
    """00-slices.json against 00-catalogue.json: same partition, or a finding.

    Absent is not a finding: a run before `triage-slices` has run has nothing
    to check here, same ruling as check_catalogue's for a run minted through
    `intake --input` -- check_all runs every checker the run has inputs for,
    so a pre-slicing run must report nothing.

    A *present* plan that is not parseable JSON is exactly one finding naming
    00-slices.json, returned immediately. This is the module docstring's
    `01-claims/` incident again: continuing past an unreadable plan to resolve
    candidate_ids that were never actually parsed would fabricate a `no such
    candidate` finding for every id the read failed on, blaming a catalogue
    that is fine for a plan that is broken.

    `_readable_targets` does not cover 00-slices.json or its shards -- the
    plan is minted well after the artifacts that list enumerates -- so
    `check_readable`'s short-circuit never fires for this artifact and this
    checker must guard the unreadable case for itself.
    """
    if not run.slices.is_file():
        return []
    try:
        plan = read_json(run.slices)
    except ArtifactError as exc:
        return [Finding(run.slices, "refs", "", str(exc))]
    if not isinstance(plan, dict):
        return []
    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(run.slices, "refs", pointer, message))

    # The plan's two walked containers: a wrong-shaped one is named here, the
    # plan's owner, rather than every check over its contents passing silently.
    _object(plan, "catalogue_facts", report)
    slice_entries = plan.get("slices")
    if not isinstance(slice_entries, list):
        _array(plan, "slices", report)
        return out

    cap_bytes = plan.get("cap_bytes")

    # Check 3: slice ids unique. Duplicate ids are reported once here rather
    # than left to corrupt every check below that addresses a shard by id --
    # two entries sharing one id would otherwise both resolve to the same
    # shard file and their shard/bytes findings would look like agreement.
    raw_ids = [s.get("id") for s in dict_members(slice_entries)]
    for dup in _dupes([i for i in raw_ids if isinstance(i, str)]):
        report("/slices", f"slice id {dup!r} is used by more than one slice")

    # Checks 1 & 2 resolve candidate_ids against the catalogue's own ids. A
    # catalogue that is absent, unreadable, or missing a candidates array
    # cannot support that resolution -- reported already by check_catalogue,
    # or not yet a defect if triage has not run -- so known_ids is None and
    # this checker skips 1 & 2 rather than treating every id as unresolvable.
    catalogue = _load(run.catalogue)
    catalogue_candidates = catalogue.get("candidates") if isinstance(catalogue, dict) else None
    known_ids: set[str] | None
    if isinstance(catalogue_candidates, list):
        known_ids = {
            cid
            for c in dict_members(catalogue_candidates)
            if isinstance(cid := c.get("candidate_id"), str)
        }
    else:
        known_ids = None

    # A set, not a list: what check 1 below asks is "how many *distinct*
    # slice ids cover this candidate", not "how many entries do". A slice id
    # duplicated across two entries (check 3's own defect) would otherwise
    # make every candidate the duplicate shares look doubly-covered even
    # when both entries name the same slice -- an artifact of counting
    # entries, not of the candidate actually crossing a slice boundary.
    coverage: dict[str, set[str]] = {}

    for index, entry in enumerate(slice_entries):
        if not isinstance(entry, dict):
            continue
        pointer = f"/slices/{index}"
        sid = _str_or_none(entry.get("id"))
        candidate_ids = str_members(entry.get("candidate_ids"))
        # The plan's own record of what its phase deferred. Read from the entry
        # rather than recomputed from the catalogue and the phase block: what the
        # three clauses below must agree with is the shard the *writer* produced,
        # and recomputing would check the catalogue against itself while leaving a
        # writer that ignored its own declaration undetected.
        deferred_ids = [
            c for c in _as_list(entry.get("deferred_candidate_ids")) if isinstance(c, str)
        ]
        expected_shard_ids = [c for c in candidate_ids if c not in set(deferred_ids)]

        # Check 10: a deferred id must be one this slice actually owns. A plan
        # naming a sibling's candidate here would subtract a row from the wrong
        # shard, and check 6 below would then report the *shard* as wrong when the
        # defect is in the plan. Ahead of every `continue` in this loop
        # deliberately: a fully deferred slice leaves at the shard-presence
        # branch, and that is exactly the entry whose stray id has removed a
        # shard the plan still owes, so a clause sited after it could not see
        # the one case where this is worse than untidy.
        for j, cid in enumerate(deferred_ids):
            if cid not in candidate_ids:
                report(
                    f"{pointer}/deferred_candidate_ids/{j}",
                    f"{cid!r} is deferred by slice {sid!r} but is not one of its candidate_ids",
                )

        if known_ids is not None:
            for j, cid in enumerate(candidate_ids):
                if cid not in known_ids:
                    report(f"{pointer}/candidate_ids/{j}", f"no such candidate {cid!r}")
                elif sid is not None:
                    coverage.setdefault(cid, set()).add(sid)

        declared_bytes = entry.get("bytes")
        # Check 7: no slice is over cap_bytes, the budget every slice in this
        # plan was packed against. Numbered because the checks below cite it as
        # a landmark -- it went unlabelled when it was added on top of 1-6, and
        # a stale pointer to it outlived that in two docstrings.
        if (
            isinstance(cap_bytes, int)
            and isinstance(declared_bytes, int)
            and declared_bytes > cap_bytes
        ):
            report(
                f"{pointer}/bytes",
                f"slice {sid!r} is {declared_bytes} bytes, over the {cap_bytes}-byte cap "
                "this plan was packed against",
            )

        if sid is None:
            continue  # nothing safe to join into a shard path
        # A string id can still be no usable filename ("", ".", "a/b"):
        # run.slice_shard would raise UnsafeSegment, which reached cli.py as an
        # [internal] line naming no artifact. Named here instead, shard skipped.
        if not is_safe_segment(sid):
            report(
                f"{pointer}/id",
                f"slice id {sid!r} is not a usable filename, so its shard cannot be located",
            )
            continue

        # Check 4 (missing half): a shard this slice claims must exist on
        # disk. Named at slices_dir, not the nonexistent shard path, mirroring
        # check_verdicts' Finding(run.instance_dir(sid), ...) for a missing
        # verdict -- point at the thing that does exist and should hold it.
        shard_path = run.slice_shard(sid)
        if not shard_path.is_file():
            # A fully deferred slice has no shard by declaration, not by omission:
            # every candidate it owns is deferred, so there is nothing for a member
            # to rule and dispositions-part-0.1.json's minItems: 1 would refuse the
            # empty part anyway. Reported only when the plan does NOT account for
            # the absence.
            if not expected_shard_ids:
                continue
            out.append(Finding(run.slices_dir, "refs", "", f"slice {sid} has no shard on disk"))
            continue
        try:
            shard = read_json(shard_path)
        except ArtifactError as exc:
            out.append(Finding(shard_path, "refs", "", str(exc)))
            continue
        if not isinstance(shard, dict):
            continue

        shard_candidates = dict_members(shard.get("candidates"))

        # Check 6: shard candidates match candidate_ids, in order -- the same
        # ids in the same sequence, not merely the same set.
        shard_ids = [c.get("candidate_id") for c in shard_candidates]
        if shard_ids != expected_shard_ids:
            out.append(
                Finding(
                    shard_path,
                    "refs",
                    "/candidates",
                    f"shard candidates do not match slice {sid}'s candidate_ids minus its "
                    "deferred_candidate_ids, in order",
                )
            )

        # Check 5: bytes is arithmetic, not testimony -- recomputed from the
        # shard's own candidates via slices.row_bytes, the same function
        # write_slices used to produce the number in the first place. Unchanged by
        # phasing, and the reason is worth stating: a deferred candidate is absent
        # from the shard, so recomputing from the shard already yields the
        # undeferred sum the writer declares. The number's meaning moved with the
        # subtraction; its check did not.
        recomputed = sum(row_bytes(c) for c in shard_candidates)
        if isinstance(declared_bytes, int) and declared_bytes != recomputed:
            out.append(
                Finding(
                    run.slices,
                    "refs",
                    f"{pointer}/bytes",
                    f"slice {sid} declares bytes={declared_bytes} but its shard's candidates "
                    f"sum to {recomputed}",
                )
            )

    # Check 1: every catalogue candidate lands in exactly one slice.
    if known_ids is not None:
        for cid in sorted(known_ids):
            covering = coverage.get(cid, set())
            if not covering:
                report("", f"no slice covers {cid!r}")
            elif len(covering) > 1:
                report("", f"{cid!r} is in slices {_and_join(sorted(covering))}")

    # Check 4 (orphan half): every shard on disk is named by the plan.
    # Mirrors check_verdicts' orphan-verdict scan just as directly as the
    # missing-shard branch above mirrors its missing-verdict one.
    plan_shard_ids = {i for i in raw_ids if isinstance(i, str)}
    for shard_path in list_json(run.slices_dir):
        if shard_path.stem not in plan_shard_ids:
            out.append(
                Finding(
                    shard_path,
                    "refs",
                    "",
                    f"{shard_path.name} is a shard on disk that no slice in the plan names",
                )
            )

    # Checks 8 and 9: the catalogue_facts block's *derived* fields, recomputed
    # from the catalogue through the same functions write_slices used to
    # produce them -- check 5's discipline, for check 5's reason. What this
    # catches is drift between the plan and the catalogue, the realistic case
    # being a plan minted before a human adopted a projection at gate 0,
    # rather than arithmetic this module could get wrong twice identically.
    #
    # Two criteria put a field in, and each field below carries its own. The
    # first is the wrong-artifact hazard: check_objective recomputes
    # weight.bytes from the catalogue's own candidates[], and
    # rb-triage-objective's reads are 00-slices.json alone, so it takes those
    # same numbers from candidate_bytes -- undetected drift here would surface
    # that pass's *correct* arithmetic as a finding against 00-objective.json.
    # Checking the plan is what keeps the 1 on the artifact actually at fault --
    # the exit-code contract's third rule, and what four fabricated `no such
    # claim` findings against a correct world model once cost.
    #
    # The second is a reader's rather than a recomputation's, and the tally is
    # in on it: `total` and `by_reason` are the only account of what survey
    # dropped that the objective pass can see, and a drifted tally is a lie no
    # artifact it reads can correct.
    #
    # `request` and `policy` stay unchecked because they are verbatim copies,
    # and nothing verifies the shards' own copies of either. `excluded.entries`
    # stays unchecked for a different reason, and *not* because it is a copy --
    # its selection is derived twice, filtered to DISPUTABLE_EXCLUSION_REASONS
    # and then cut to a prefix that fits the byte budget, with only each
    # retained element verbatim. It is out because a mismatch message would
    # inline up to MAX_EXCLUDED_ENTRY_BYTES twice on one line, against a
    # contract that wants one *readable* finding per line. Its truncation flag
    # is checked below on the same reader's grounds as the tally, and scoped the
    # same way: that is one boolean, and a stale `false` tells the objective
    # pass the disputable list is complete when it is not. Not a gate-0 human --
    # `entries_truncated` is never rendered by brief.py, so the only party it
    # misleads directly is the pass that reads the plan and nothing else; a
    # human inherits the error only through that pass's notes.
    facts = plan.get("catalogue_facts")
    if isinstance(facts, dict) and isinstance(catalogue, dict):
        # Both halves skip on an unreadable or wrong-shaped catalogue rather
        # than reporting every entry, reusing the same reasoning that leaves
        # known_ids None above.
        if isinstance(catalogue_candidates, list):
            expected_bytes = candidate_bytes_index(catalogue_candidates)
            declared = facts.get("candidate_bytes")
            declared = declared if isinstance(declared, dict) else {}
            for cid in sorted(expected_bytes):
                pointer = f"/catalogue_facts/candidate_bytes/{cid}"
                if cid not in declared:
                    report(pointer, f"catalogue_facts has no candidate_bytes entry for {cid!r}")
                elif declared[cid] != expected_bytes[cid]:
                    report(
                        pointer,
                        f"catalogue_facts records {cid!r} at {declared[cid]!r} bytes but "
                        f"the catalogue says {expected_bytes[cid]}",
                    )
            for cid in sorted(set(declared) - set(expected_bytes)):
                report(
                    f"/catalogue_facts/candidate_bytes/{cid}",
                    f"catalogue_facts records candidate_bytes for {cid!r}, which is not "
                    "a catalogue candidate",
                )
        catalogue_excluded = catalogue.get("excluded")
        if isinstance(catalogue_excluded, list):
            expected_excluded = excluded_summary(catalogue_excluded)
            declared_excluded = facts.get("excluded")
            declared_excluded = declared_excluded if isinstance(declared_excluded, dict) else {}
            for key in ("total", "by_reason", "entries_truncated"):
                if declared_excluded.get(key) != expected_excluded[key]:
                    report(
                        f"/catalogue_facts/excluded/{key}",
                        f"catalogue_facts records excluded.{key}={declared_excluded.get(key)!r} "
                        f"but the catalogue's exclusions give {expected_excluded[key]!r}",
                    )
    return out


def check_disposition_parts(run: RunPaths) -> list[Finding]:
    """One part per slice, and the union of parts and adoptions covers the catalogue.

    Returns nothing until 00-dispositions/ exists: with no dispositions
    directory at all the run has not reached the dispositions fan-out, and
    reporting every slice as unruled there would spend the orchestrator's
    single repair attempt on a phantom.

    Note what that does *not* tolerate. Once the directory exists -- i.e. once
    the first part has landed -- every slice without one is reported. The
    dispositions fan-out window, where some members have finished and others
    are still in flight, is therefore *not* tolerated; the guard is `is_dir()`,
    not a count. That is deliberate: check-refs is dispatched after the
    fan-out completes, so a missing part at that point is real -- there is no
    such thing as a stage-scoped check-refs.

    Nothing here is semantic: every check below is "does this reference
    resolve", never "does this disposition make sense for this candidate".

    `_readable_targets` does not cover 00-slices.json, any disposition part,
    or 00-adoptions.json -- all three are minted well after the artifacts
    that list enumerates -- so this checker self-guards each of them exactly
    as check_slices does for the plan.
    """
    if not run.dispositions_dir.is_dir():
        return []
    if not run.slices.is_file():
        return []
    try:
        plan = read_json(run.slices)
    except ArtifactError as exc:
        return [Finding(run.slices, "refs", "", str(exc))]
    if not isinstance(plan, dict):
        return []
    slice_entries = plan.get("slices")
    if not isinstance(slice_entries, list):
        return []

    # Slice id -> the candidate_ids the plan says belong to it, the same
    # population check_slices already holds every plan entry to -- reading
    # it here rather than importing that check's own tables keeps this
    # checker independent of check_slices' internal shape.
    slice_candidates: dict[str, set[str]] = {}
    for entry in dict_members(slice_entries):
        sid = _str_or_none(entry.get("id"))
        if sid is not None:
            slice_candidates[sid] = set(str_members(entry.get("candidate_ids")))

    # Slice id -> the subset of those candidates the run's declared phase defers.
    # Read from the plan for check_slices' reason: it is the writer's own record of
    # what it subtracted from the shards, and this checker must agree with what was
    # dispatched rather than with what a re-resolution says should have been.
    slice_deferred: dict[str, set[str]] = {}
    for entry in dict_members(slice_entries):
        sid = _str_or_none(entry.get("id"))
        if sid is not None:
            slice_deferred[sid] = {
                c for c in _as_list(entry.get("deferred_candidate_ids")) if isinstance(c, str)
            }

    have_parts = set(run.slice_ids_with_parts())
    out: list[Finding] = []

    # Clause 1: every slice the plan declares has a part written for it -- except
    # one the plan declares fully deferred, which is never dispatched at all. Its
    # rulings are triage-seal's to synthesise from the plan, so the absence here is
    # accounted for rather than missing.
    expected_parts = {
        sid for sid, ids in slice_candidates.items() if ids - slice_deferred.get(sid, set())
    }
    missing_slices = sorted(expected_parts - have_parts)
    for sid in missing_slices:
        out.append(
            Finding(
                run.dispositions_dir,
                "refs",
                "",
                f"slice {sid} has no disposition part on disk",
            )
        )

    # Every present part is read exactly once, here, and an unreadable one is
    # its own finding excluded from every check below -- continuing past a
    # parse failure would fabricate findings against candidates the failed
    # part never actually let this checker see, the module docstring's
    # `01-claims/` incident again.
    parts: dict[str, dict] = {}
    readable_sids: set[str] = set()
    for sid in sorted(have_parts):
        path = run.disposition_part(sid)
        try:
            doc = read_json(path)
        except ArtifactError as exc:
            out.append(Finding(path, "refs", "", str(exc)))
            continue
        if not isinstance(doc, dict):
            continue
        # The part's two walked containers, named here, the part's owner; without
        # it a wrong-shaped `dispositions` surfaced only as every candidate of the
        # slice lacking a disposition, a finding against the directory.
        for key in ("dispositions", "deficiency_notes"):
            _array(
                doc,
                key,
                lambda pointer, message, path=path: out.append(
                    Finding(path, "refs", pointer, message)
                ),
            )
        readable_sids.add(sid)
        parts[sid] = doc

    # Clause 2: every disposition names a candidate that belongs to the slice
    # its own part rules on -- the same defect seal.py's item 3 refuses
    # before the write, reported here after the fact over any run's staged
    # parts, including one the seal never sealed.
    rulings: dict[str, list[tuple[Path, dict]]] = {}
    for sid, doc in parts.items():
        allowed = slice_candidates.get(sid, set())
        path = run.disposition_part(sid)
        for index, entry in enumerate(_as_list(doc.get("dispositions"))):
            if not isinstance(entry, dict):
                continue
            cid = _str_or_none(entry.get("candidate_id"))
            if cid is None:
                continue
            if cid not in allowed:
                out.append(
                    Finding(
                        path,
                        "refs",
                        f"/dispositions/{index}/candidate_id",
                        f"candidate {entry.get('candidate_id')!r} is not in slice {sid!r}, "
                        "which this part rules on",
                    )
                )
            rulings.setdefault(cid, []).append((path, entry))

    # Adoptions bypass slicing entirely (spec 8.1: an adopted candidate needs
    # no slice member to rule on it since a human already did), so they fold
    # into the same rulings map. Required-and-may-be-empty per
    # adoptions-0.1.json's own description: absence is not a defect, but a
    # present-and-broken file is, same self-guard as every other part above.
    adoptions_unreadable = False
    if run.adoptions.is_file():
        # Read through the door triage-seal reads this file through -- the same
        # parts.read_checked, the same payload key and the same nested spec,
        # seal._NESTED_READS["adoptions"] -- so the two gates cannot disagree
        # about which file a broken document is the defect of. They did twice:
        # first a document that parsed but had the wrong shape, then (left by
        # the fix for that) one with no `adoptions` key or `"adoptions": null`,
        # which this check read as "no adoptions" and so reported the adopted
        # candidate as having no disposition, naming 00-dispositions/ while
        # triage-seal named this file over the same bytes. Any finding the door
        # records makes the whole file unusable, as it does for the seal: its
        # good entries are not counted, since a file we cannot fully read is not
        # a record we trust, and clause 4 is held back.
        shape_findings: list[Finding] = []
        adoptions_doc = read_checked(
            run.adoptions,
            ("adoptions",),
            shape_findings,
            check="refs",
            nested=_SEAL_READS["adoptions"],
        )
        # One check past the seal's: the door asserts candidate_id's presence,
        # never its type, and a non-string id cannot key the rulings map.
        if adoptions_doc is not None:
            for index, adoption in enumerate(adoptions_doc["adoptions"]):
                if _str_or_none(adoption.get("candidate_id")) is None:
                    shape_findings.append(
                        Finding(
                            run.adoptions,
                            "refs",
                            f"/adoptions/{index}/candidate_id",
                            f"candidate_id is {adoption.get('candidate_id')!r}, not a string",
                        )
                    )
        if shape_findings:
            out.extend(shape_findings)
            adoptions_unreadable = True
        elif adoptions_doc is not None:
            for adoption in adoptions_doc["adoptions"]:
                cid = adoption["candidate_id"]
                rulings.setdefault(cid, []).append((run.adoptions, adoption))

    # Clause 3: no candidate ruled twice across parts and adoptions.
    for cid in sorted(cid for cid, entries in rulings.items() if len(entries) > 1):
        out.append(
            Finding(
                rulings[cid][0][0],
                "refs",
                "",
                f"candidate {cid!r} has more than one disposition across the staged parts",
            )
        )

    # Clause 4: the union of parts and adoptions covers the catalogue --
    # scoped to exclude candidates whose owning slice was already reported
    # missing or unreadable above, so one broken slice does not also report
    # every one of its own candidates as separately uncovered.
    catalogue = _load(run.catalogue)
    if isinstance(catalogue, dict):
        catalogue_ids = set(_catalogue_candidates(catalogue))
        uncheckable: set[str] = set()
        for sid in missing_slices:
            uncheckable |= slice_candidates.get(sid, set())
        # Deferred candidates are excluded for the reason a missing slice's are:
        # no staged part can be responsible for them. Unlike a missing slice this
        # is a declaration rather than a defect -- the plan says these were never
        # dispatched -- and triage-seal is what puts a ruling on the record for
        # each. Reporting them here would name 00-dispositions/ for a decision
        # taken in 00-slices.json.
        uncheckable |= {cid for ids in slice_deferred.values() for cid in ids}
        for sid in have_parts - readable_sids:
            uncheckable |= slice_candidates.get(sid, set())
        if adoptions_unreadable:
            # The content of a broken 00-adoptions.json is unknowable, so
            # its actual scope cannot be folded in the way a broken part's
            # can (that scope comes from the plan, not from the part
            # itself). What *can* be bounded is which candidates an
            # adoption could ever have been responsible for: adoptions
            # bypass slicing entirely (spec 8.1), so every candidate no
            # slice covers is exactly that population, and is excluded
            # rather than guessed at. A slice-covered candidate stays
            # checkable -- a broken adoptions file cannot explain away a
            # candidate that was never adoption-eligible to begin with.
            slice_covered = {cid for ids in slice_candidates.values() for cid in ids}
            uncheckable |= catalogue_ids - slice_covered
        checkable = catalogue_ids - uncheckable
        for cid in sorted(checkable - set(rulings)):
            out.append(
                Finding(
                    run.dispositions_dir,
                    "refs",
                    "",
                    f"candidate {cid!r} has no disposition in any staged part or adoption",
                )
            )

    return out


def check_objective(run: RunPaths) -> list[Finding]:
    """Reference checks over 00-objective.json. Nothing here is semantic.

    Unlike check_disposition_parts, this reads one file written whole by one
    pass -- there is no fan-out window where "some surfaces resolved, some
    have not landed yet" is a normal, in-progress state to tolerate. A
    present-but-broken 00-objective.json is a defect from the moment it
    exists, so this carries no check_verdicts-style caveat.

    `_readable_targets` does not cover 00-objective.json -- it is minted well
    after the artifacts that list enumerates -- so this checker self-guards
    its own read exactly as check_slices does for the plan.
    """
    if not run.objective.is_file():
        return []
    try:
        objective = read_json(run.objective)
    except ArtifactError as exc:
        return [Finding(run.objective, "refs", "", str(exc))]
    if not isinstance(objective, dict):
        return []

    # The catalogue is already covered by check_readable/_readable_targets,
    # so an unreadable one is check_readable's finding, not this checker's to
    # repeat -- reading it through _load, silently None on failure, matches
    # check_triage's identical treatment of the same artifact.
    catalogue = _load(run.catalogue)
    candidates_by_id = _catalogue_candidates(catalogue)

    out: list[Finding] = []
    review = objective.get("objective_review")
    if not isinstance(review, dict):
        _object(
            objective,
            "objective_review",
            lambda pointer, message: out.append(Finding(run.objective, "refs", pointer, message)),
        )
        return out
    surfaces = _as_list(review.get("surfaces"))

    for index, surface in enumerate(surfaces):
        if not isinstance(surface, dict):
            continue
        pointer = f"/objective_review/surfaces/{index}"
        evidence = str_members(surface.get("evidence"))

        # Clause 1: every evidence id resolves to a real catalogue candidate.
        # Skipped (like check_slices' known_ids is None branch) when the
        # catalogue itself could not be read, rather than treating every id
        # as unresolvable.
        unresolved = False
        if candidates_by_id:
            for position, cid in enumerate(evidence):
                if cid not in candidates_by_id:
                    out.append(
                        Finding(
                            run.objective,
                            "refs",
                            f"{pointer}/evidence/{position}",
                            f"no such candidate {cid!r}",
                        )
                    )
                    unresolved = True

        # Clause 2: weight is arithmetic over the catalogue, recomputed from
        # evidence rather than compared against itself -- a surface cannot
        # certify its own count (lesson from earlier tasks: "weight is
        # arithmetic a reader recomputes"). Distinct evidence ids, not raw
        # count: evidence carries no uniqueItems constraint, and a candidate
        # named twice in one surface is still one physical candidate.
        # Skipped when evidence did not fully resolve above, or the
        # catalogue could not be read -- the weight of a broken evidence list
        # is not a second, independent defect to report.
        if unresolved or not candidates_by_id:
            continue
        weight = surface.get("weight")
        if not isinstance(weight, dict):
            continue
        distinct = set(evidence)
        recomputed_candidates = len(distinct)
        # bytes sums each candidate's own catalogue `bytes` field (the
        # source file's size), never row_bytes' serialized-row size. digest.py
        # clamps the digest skeleton at 128 nodes, so a 2.7MB source and
        # a 20KB one can serialize to nearly the same row -- a metric that
        # saturates under that cap is not a weight metric, it stops
        # discriminating between candidates of very different evidential
        # size right where this pass needs it to.
        recomputed_bytes = sum(
            b for cid in distinct if isinstance(b := candidates_by_id[cid].get("bytes"), int)
        )
        declared_candidates = weight.get("candidates")
        declared_bytes = weight.get("bytes")
        if declared_candidates != recomputed_candidates:
            out.append(
                Finding(
                    run.objective,
                    "refs",
                    f"{pointer}/weight/candidates",
                    f"declares weight.candidates={declared_candidates!r} but its evidence "
                    f"names {recomputed_candidates} distinct candidate(s)",
                )
            )
        if declared_bytes != recomputed_bytes:
            out.append(
                Finding(
                    run.objective,
                    "refs",
                    f"{pointer}/weight/bytes",
                    f"declares weight.bytes={declared_bytes!r} but its evidence candidates "
                    f"sum to {recomputed_bytes}",
                )
            )
    return out


def check_audit(run: RunPaths) -> list[Finding]:
    """Reference checks over 00-audit.json against the staged dispositions.

    00-audit.json is written once, by the pass that runs last among the
    staged-triage prompts precisely because it consolidates every disposition
    part's deficiency_notes -- rb-triage-audit cannot even start until every
    dispositions fan-out member has finished, the same barrier reconcile and
    score hold for their own fan-outs. So unlike check_disposition_parts, this
    checker never has to tolerate a mid-fan-out 00-dispositions/: by the time
    00-audit.json exists to be checked at all, the barrier it was written
    behind has already closed, and it carries no check_verdicts-style caveat.
    Nothing here is semantic.

    `_readable_targets` does not cover 00-audit.json or any disposition part
    -- both are minted well after the artifacts that list enumerates -- so
    this checker self-guards each of them exactly as check_slices does for
    the plan.
    """
    if not run.audit.is_file():
        return []
    try:
        audit = read_json(run.audit)
    except ArtifactError as exc:
        return [Finding(run.audit, "refs", "", str(exc))]
    if not isinstance(audit, dict):
        return []

    out: list[Finding] = []
    deficiency_ids = _deficiency_ids(audit)
    projections = _as_list(audit.get("projections"))
    # Strong, exactly like check_triage's own needs_projection check:
    # projections[].sources[] does name a candidate, so this checks the
    # decline's own candidate is sourced, not merely that some projection
    # exists for something else.
    projected_candidate_ids = _projected_candidate_ids(audit)

    # Clause 3: every projection's closes names a real deficiency.
    for index, projection in enumerate(projections):
        if not isinstance(projection, dict):
            continue
        pointer = f"/projections/{index}/closes"
        for position, closes in enumerate(_as_list(projection.get("closes"))):
            if _str_or_none(closes) not in deficiency_ids:
                out.append(
                    Finding(
                        run.audit,
                        "refs",
                        f"{pointer}/{position}",
                        f"no such deficiency {closes!r}",
                    )
                )

    # Clauses 1 & 2 read every staged part's own declines. An absent
    # dispositions_dir here means a hand-assembled or manufactured audit
    # artifact rather than a mid-fan-out one (see the docstring for why that
    # distinction holds), so it is skipped rather than guessed at.
    if not run.dispositions_dir.is_dir():
        return out

    for slice_id in run.slice_ids_with_parts():
        part_path = run.disposition_part(slice_id)
        try:
            part = read_json(part_path)
        except ArtifactError as exc:
            out.append(Finding(part_path, "refs", "", str(exc)))
            continue
        if not isinstance(part, dict):
            continue

        # Strong for digest_insufficient too, unlike check_triage/seal's weak
        # form: those read the *consolidated* triage record, where
        # deficiencies[] carries no candidate-reference field to key a
        # stronger check on. One level upstream, before consolidation,
        # deficiency_notes[].candidate_id is exactly that field -- this is
        # not re-implementing rb-triage-audit's consolidation (which dedupes
        # notes across slices and mints deficiency_id), only checking whether
        # the consolidation the pass already performed covers what this part
        # flagged before it ran.
        noted_candidate_ids = {
            _str_or_none(note.get("candidate_id"))
            for note in dict_members(part.get("deficiency_notes"))
        } - {None}

        for index, entry in enumerate(_as_list(part.get("dispositions"))):
            if not isinstance(entry, dict):
                continue
            if entry.get("disposition") != "decline":
                continue
            cid = _str_or_none(entry.get("candidate_id"))
            code = entry.get("reason_code")
            pointer = f"/dispositions/{index}/reason_code"
            if code == "digest_insufficient" and cid not in noted_candidate_ids:
                out.append(
                    Finding(
                        part_path,
                        "refs",
                        pointer,
                        f"a digest_insufficient decline for {entry.get('candidate_id')!r} is "
                        "not referenced by any deficiency_notes entry in this part",
                    )
                )
            elif code == "needs_projection" and cid not in projected_candidate_ids:
                out.append(
                    Finding(
                        part_path,
                        "refs",
                        pointer,
                        f"a needs_projection decline for {entry.get('candidate_id')!r} has no "
                        f"projection in {run.audit.name} sourcing it",
                    )
                )
    return out


def check_triage(run: RunPaths) -> list[Finding]:
    """Reference checks over 00-triage.json. Nothing here is semantic.

    The finding this check might seem to ask for -- a world-model gap whose closing
    evidence was declined at triage -- is deliberately NOT here. Matching gap
    prose to decline prose is semantic, and layer 2 checks that an element
    *references* a resolvable thing and never that the thing *supports* it. That
    pairing is a human's call at gate 1, surfaced by `rubrica gate-brief`.
    """
    triage = _load(run.triage)
    if not isinstance(triage, dict):
        return []
    catalogue = _load(run.catalogue)
    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(run.triage, "refs", pointer, message))

    # Every list read below goes through _as_list, and every id that will
    # touch a dict or set goes through _str_or_none, because none of this is
    # schema-validated yet -- check_all has no ordering guarantee that layer 1
    # has already rejected the document check_triage is reading.
    dispositions = _as_list(triage.get("dispositions"))
    deficiency_ids = _deficiency_ids(triage)
    projections = _as_list(triage.get("projections"))
    # Strong form, for needs_projection only: the candidate a decline names must
    # actually be sourced by some projection, not merely coexist with an
    # unrelated one. digest_insufficient stays weak (see the comment at its
    # check below) because deficiencies[] carries no candidate-reference field
    # to check against -- projections[].sources[] does, so this one can be tight.
    projected_candidate_ids = _projected_candidate_ids(triage)

    candidates = _catalogue_candidates(catalogue)

    seen: set[str | None] = set()
    admits = 0
    for index, entry in enumerate(dispositions):
        if not isinstance(entry, dict):
            continue
        pointer = f"/dispositions/{index}"
        cid = entry.get("candidate_id")
        cid_str = _str_or_none(cid)
        if candidates and cid_str not in candidates:
            report(f"{pointer}/candidate_id", f"no such candidate {cid!r} in the catalogue")
        if cid_str in seen:
            report(f"{pointer}/candidate_id", f"candidate {cid!r} already has a disposition")
        seen.add(cid_str)

        code = entry.get("reason_code")
        disposition = entry.get("disposition")
        if disposition == "decline":
            if not code:
                report(f"{pointer}/reason_code", "a decline must carry a reason_code")
            elif code == phase.DEFER_REASON_CODE:
                # The mirror of the defer clause below, and not symmetry for its
                # own sake: this is the collapse the two dispositions were split
                # to prevent, arriving from the other side. `deferred_to_phase`
                # shares the decline enum for $ref economy -- `reason_code` is
                # one field with one $ref -- so layer 1 cannot tell the halves
                # apart, and this branch is where they were promised separated.
                #
                # What a decline wearing the defer code actually does: the
                # manifest's `deferred_count` counts `disposition == "defer"`,
                # so it reports zero deferrals, while the gate-0 brief files that
                # input under a *decline* reason code. On the run that motivated
                # phasing that is 68 inputs reported as judged useless -- the
                # exact misreport `defer` was made a distinct value to prevent.
                report(
                    f"{pointer}/reason_code",
                    f"reason_code {phase.DEFER_REASON_CODE!r} belongs to a defer, not a decline; "
                    "a decline says this input has no evidence value, so wearing the defer code "
                    "would report the input as judged useless and count it as no deferral at all",
                )
            elif code == "digest_insufficient" and not deficiency_ids:
                # Weak by necessity: triage-0.1.json's deficiencies[] has no
                # candidate-reference field (deficiency_id, subject, statement,
                # optional closed_by -- none of them name a candidate_id), so
                # the strongest check layer 2 can mechanically make here is
                # "at least one deficiency exists at all". Anything stronger
                # would mean matching decline prose to deficiency prose, which
                # is semantic and out of bounds for this layer.
                report(
                    f"{pointer}/reason_code",
                    "a digest_insufficient decline must be referenced by a deficiency, or the "
                    "loss it records is invisible",
                )
            elif code == "needs_projection" and cid_str not in projected_candidate_ids:
                # Strong: projections[].sources[].candidate_id does name a
                # candidate, so this checks the decline's own candidate is
                # actually sourced by some projection -- not merely that the
                # triage record contains a projection for something else.
                report(
                    f"{pointer}/reason_code",
                    "a needs_projection decline must be sourced by a projection naming this "
                    "candidate, or its remedy is unstated",
                )
        elif disposition == phase.DEFER:
            # A defer is neither an admit nor a decline, and the branches either
            # side of this one were each wrong about it. Before this clause
            # existed a defer took the `else` below, which fabricated
            # "reason_code names a decline; an admit has none" against a correct
            # record -- exit 1 naming the wrong defect -- and counted the defer
            # toward `admits`, masking the empty-admitted-set scoping check
            # fifty lines down. Sending it to the decline branch instead would
            # demand one of the decline codes for a ruling that is not one.
            #
            # Deliberately *not* also checked here: `admissible is False`. A
            # container of a deferred kind is never deferred --
            # phase.deferred_candidate_ids excludes it, so it stays in the shard
            # for a member to decline -- and a second guard here would report a
            # shape no writer in this package can produce.
            if code != phase.DEFER_REASON_CODE:
                report(
                    f"{pointer}/reason_code",
                    f"a defer must carry reason_code {phase.DEFER_REASON_CODE!r}, not {code!r}; "
                    "a decline says this input has no evidence value and a defer says it has "
                    "value this phase cannot spend, and only the second is a deferral",
                )
        else:
            admits += 1
            if code:
                report(f"{pointer}/reason_code", "reason_code names a decline; an admit has none")
            if cid_str in candidates and candidates[cid_str].get("admissible") is False:
                report(
                    f"{pointer}/disposition",
                    f"candidate {cid!r} is not admissible -- it is a container whose elements "
                    "are the candidates",
                )

    for cid in sorted(set(candidates) - seen):
        report("/dispositions", f"candidate {cid!r} has no disposition; every one must be ruled on")

    if dispositions and admits == 0:
        report(
            "/dispositions",
            "no candidate was admitted; an empty admitted set is a scoping failure rather than "
            "a triage result",
        )

    for index, projection in enumerate(projections):
        if not isinstance(projection, dict):
            continue
        pointer = f"/projections/{index}"
        for closes in _as_list(projection.get("closes")):
            if _str_or_none(closes) not in deficiency_ids:
                report(f"{pointer}/closes", f"no such deficiency {closes!r}")
        for position, source in enumerate(_as_list(projection.get("sources"))):
            if not isinstance(source, dict):
                continue
            source_cid = source.get("candidate_id")
            if candidates and _str_or_none(source_cid) not in candidates:
                report(
                    f"{pointer}/sources/{position}/candidate_id",
                    f"no such candidate {source_cid!r} to project from",
                )
    return out


def check_manifest(run: RunPaths) -> list[Finding]:
    """The manifest against 01-claims, and each claim's evidence against the manifest.

    Both directions: every claims file must name a registered input, and every
    registered input must have a claims file. The relation was one-directional
    until the silent fan-out gap (docs/design/findings.md) was closed, on the
    argument that a registered input with no claims file is the normal state
    *during* the extract fan-out -- true, but not a state check-refs observes.
    There is no stage-scoped check-refs; check_all runs every checker the run has
    inputs for, and the orchestrator dispatches it after a fan-out completes. That
    is the argument check_disposition_parts, check_contradiction_parts,
    check_instances, check_verdicts and _scenario_round_findings all make, and
    until that gap was closed the extract and instantiate fan-outs were the ones
    making it differently: a member that refused, died or was killed passed both
    layers at zero findings, then surfaced stages later -- here as findings against
    the reconcile partials that had cited its absent claims, and for instantiate as
    an emitted suite one test short, which check_instances records.
    """
    manifest = _load_object(run.manifest)
    if manifest is None:
        return []
    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(run.manifest, "refs", pointer, message))

    # A JSON Schema `format` keyword cannot express calendar validity: the
    # schema declares created_utc's format as date-time, but jsonschema's
    # date-time format is a no-op without rfc3339-validator, which this
    # project does not depend on -- so month 13 and hour 99 pass layer 1
    # unchallenged. This strptime call is what actually rejects them, which
    # makes it a genuine layer-2 check, not defensive tolerance of a run that
    # skipped validate; the try/except is only converting strptime's
    # documented raise into a finding instead of a traceback.
    # `.get`: a manifest with no created_utc reports through the same finding
    # below rather than raising KeyError.
    created = manifest.get("created_utc")
    try:
        datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        report(
            "/created_utc",
            f"{created!r} is not a real UTC timestamp of the form YYYY-MM-DDTHH:MM:SSZ",
        )

    registered: dict[str, int] = {}
    for i, entry in enumerate(_array(manifest, "inputs", report)):
        # A non-object entry, an absent id, or an array/object id is layer 1's to
        # describe; skipped here, since an unhashable id cannot key `registered`.
        # A number is kept, as before the sweep, so "input 7 has no claims file"
        # still names it.
        artifact_id = entry.get("artifact_id") if isinstance(entry, dict) else None
        if artifact_id is None or not _hashable(artifact_id):
            continue
        if artifact_id in registered:
            report(
                f"/inputs/{i}/artifact_id",
                f"artifact_id {artifact_id!r} is already registered at "
                f"/inputs/{registered[artifact_id]}",
            )
            continue
        registered[artifact_id] = i

    # The guard is `is_dir()`, not a count, exactly as the sibling fan-out
    # checkers guard theirs: with no 01-claims/ at all the run has not reached
    # extract, and reporting every input there would spend the orchestrator's
    # single repair attempt on a phantom. Once the directory exists the
    # mid-fan-out window is deliberately *not* tolerated -- check-refs is
    # dispatched after every member has finished, so a missing file is real.
    if run.claims_dir.is_dir():
        extracted = {path.stem for path in list_json(run.claims_dir)}
        # key=str: a numeric id beside string ones cannot be sorted otherwise.
        for artifact_id in sorted(set(registered) - extracted, key=str):
            out.append(
                Finding(
                    run.claims_dir,
                    "refs",
                    "",
                    f"input {artifact_id} has no claims file on disk; every registered input "
                    "needs one, even one recording that nothing could be extracted from it",
                )
            )

    for claim_id, paths in sorted(_claim_index(run).items()):
        if len(paths) > 1:
            names = ", ".join(sorted(p.name for p in paths))
            out.append(
                Finding(
                    run.claims_dir,
                    "refs",
                    "",
                    f"claim id {claim_id!r} is defined more than once, in {names}; every "
                    "world-model reference to it would resolve ambiguously",
                )
            )

    for path in list_json(run.claims_dir):
        payload = _load(path)
        if not isinstance(payload, dict):
            continue
        declared = payload.get("artifact_id")
        if declared != path.stem:
            out.append(
                Finding(
                    path,
                    "refs",
                    "/artifact_id",
                    f"file declares artifact_id {declared!r} but is named {path.name}; the "
                    "filename is how every other stage addresses it",
                )
            )
        elif declared not in registered:
            out.append(
                Finding(
                    path,
                    "refs",
                    "/artifact_id",
                    f"artifact_id {declared!r} is not registered in the manifest",
                )
            )
        # claims_shape_problem guarantees only `claims[].id`; the evidence below it
        # is owned here, so a wrong-shaped `evidence` or evidence entry is a finding
        # against this file rather than a skip or an `[internal]` line.

        def report_claims(pointer: str, message: str, path: Path = path) -> None:
            out.append(Finding(path, "refs", pointer, message))

        for i, claim in enumerate(_as_list(payload.get("claims"))):
            if not isinstance(claim, dict):
                continue
            at = f"/claims/{i}"
            evidence_list = _array(claim, "evidence", report_claims, at=at)
            for j, evidence in _objects(evidence_list, f"{at}/evidence", report_claims):
                cited = evidence.get("artifact_id")
                if not _hashable(cited) or cited not in registered:
                    out.append(
                        Finding(
                            path,
                            "refs",
                            f"/claims/{i}/evidence/{j}/artifact_id",
                            f"evidence cites unregistered artifact: {cited}",
                        )
                    )
    return out


def check_inputs(run: RunPaths) -> list[Finding]:
    """The bytes in 00-inputs/ against the digests the manifest records.

    The reproducibility claim rests on this and nothing checked it. Two runs are
    comparable only if they read the same inputs, and manifest.inputs[].sha256 is
    the only record of what those were; a registered copy edited after intake
    makes every claim derived from it unattributable while every other gate in
    the project stays green.

    This re-hashes on every check-refs call, which is once per stage. Slice 1
    registers an api.json, a schema.json and a handful of traces, so the cost is
    milliseconds. If a large source tree is ever registered, the fix is a
    size-and-mtime shortcut here, not skipping the check.

    `stored_as` is validated rather than joined blindly: paths.input_file raises
    UnsafeSegment, which cli.py maps to exit 2, and a bad value in a stage output
    is a repairable defect that must arrive as a finding instead.
    """
    manifest = _load_object(run.manifest)
    if manifest is None:
        return []
    out: list[Finding] = []
    # A repeated stored_as is one file recorded twice: the later copy replaced
    # the earlier, so one of the two sha256s below can never match, and the
    # mismatch finding alone would blame an edit nobody made. Compared under
    # segment_key, because `orders.json` and `Orders.json` are one file on a
    # case-insensitive disk. Reported here, before the per-entry checks, so the
    # line naming the real cause comes first.
    # Guarded rather than indexed: check_manifest names a non-array `inputs`, and a
    # non-object entry is layer 1's -- a raise here would hide every other finding.
    inputs = _as_list(manifest.get("inputs"))
    named = [
        (i, entry["stored_as"])
        for i, entry in enumerate(inputs)
        if isinstance(entry, dict) and isinstance(entry.get("stored_as"), str)
    ]
    for first_index, first_name, i, stored_as in stored_name_collisions(named):
        case = "" if first_name == stored_as else " (differing only in case)"
        out.append(
            Finding(
                run.manifest,
                "refs",
                f"/inputs/{i}/stored_as",
                f"{inputs[i].get('artifact_id')!r} is stored as {stored_as!r}, the same file as "
                f"/inputs/{first_index}{case}; one copy replaced the other at intake",
            )
        )
    for i, entry in enumerate(inputs):
        if not isinstance(entry, dict):
            continue
        artifact_id = entry.get("artifact_id")
        stored_as = entry.get("stored_as")
        if not is_safe_segment(stored_as):
            out.append(
                Finding(
                    run.manifest,
                    "refs",
                    f"/inputs/{i}/stored_as",
                    f"{stored_as!r} is not a safe path segment, so the registered copy of "
                    f"{artifact_id!r} cannot be located",
                )
            )
            continue
        path = run.input_file(stored_as)
        if _name_too_long(path) or not path.is_file():
            out.append(
                Finding(
                    run.manifest,
                    "refs",
                    f"/inputs/{i}/stored_as",
                    f"registered input {artifact_id!r} has no stored copy at {path}",
                )
            )
            continue
        actual = sha256_of(path)
        if actual != entry.get("sha256"):
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"stored bytes hash to {actual} but the manifest records {entry.get('sha256')} "
                    f"for {artifact_id!r}; the registered copy has been edited since intake, so "
                    "nothing derived from it is attributable to these inputs",
                )
            )
            continue
        size = path.stat().st_size
        if size != entry.get("bytes"):
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"stored copy is {size} bytes but the manifest records "
                    f"{entry.get('bytes')} for "
                    f"{artifact_id!r}",
                )
            )
    return out


def check_pack(run: RunPaths) -> list[Finding]:
    """The run's copy of its target pack, 00-pack/, against the manifest's `pack` field.

    check_inputs' counterpart for the pack. Each file the field records must be
    in 00-pack/ with the bytes intake hashed, a file under context/ as well.
    00-pack/ must hold no other entry but a __pycache__ (Python writes one
    beside a module it imports) and a .DS_Store (Finder writes one), at its
    top or under context/ (pack.SKIPPED_NAMES), and the copy's target.json
    must pass pack.target_problems: the checks intake made with
    read_pack_target, so intake and check-refs cannot disagree about a target.
    A run with neither the field nor 00-pack/ has no pack, and that is not a
    finding. A malformed field is one finding against the manifest for
    each defect (_pack_record_problems), and no file in 00-pack/ is blamed for
    it. The findings are _examine_pack's, and a pack with any of them is not
    usable (pack_state).

    A target.json that does not parse is check_readable's finding, so it is not
    checked here. A file in 00-pack/ that cannot be read, or that is not a
    regular file (a FIFO, a directory, a device), is a UsageError, exit 2, that
    names it: check_readable parses only target.json, and the modules are only
    hashed, here. Exit 2 and not a finding, as for any file of the run that
    cannot be read: no re-dispatch makes it readable. A file that is missing or
    edited since intake is a finding, exit 1. Each file is read with
    _read_pack_copy, so none is opened for a blocking read.
    """
    return list(_examine_pack(run).findings)


# The three states of a run's target pack (PackState.status).
PACK_NONE = "none"
PACK_USABLE = "usable"
PACK_UNUSABLE = "unusable"


@dataclass(frozen=True)
class PackState:
    """The run's target pack, as every reader of it sees it (pack_state).

    `status` is one of three:

    - PACK_NONE: the run has no pack. The manifest has no `pack` field and
      the run has no 00-pack/, or there is no manifest to read.
    - PACK_USABLE: the manifest records a pack, its record is well formed,
      00-pack/ holds each file it records with the sha256 it records and no
      other entry but a __pycache__ and a .DS_Store (at its top or under
      context/), and the copy's target.json parses and passes
      pack.target_problems. `target` is that target.
    - PACK_UNUSABLE: the manifest records a pack, but one of those does not
      hold; or the run has a 00-pack/ that the manifest does not record (no
      `pack` field); or the manifest is not a JSON object. `target` is None.
      The cause is a finding against the manifest or 00-pack/ (`findings`,
      which check_pack reports), or check_readable's for a target.json that
      does not parse, or check_documents' for a manifest that is not an object.

    One notion for every reader: when the pack is not usable, no checker
    compares the run with the pack's types; the seals and the loop refuse,
    exit 2, when a capability is artifact-bound (refuse_an_unusable_pack); and
    the reports say that the pack is not usable and count no artifact capability
    (pack_not_usable).
    """

    status: str
    target: dict | None = None
    findings: tuple[Finding, ...] = ()


def pack_state(run: RunPaths) -> PackState:
    """-> the run's PackState. It never raises.

    A file of the copy that cannot be read, or that is not a regular file, makes
    the pack PACK_UNUSABLE here, and check_pack's exit 2. A manifest that cannot
    be read does too.
    """
    # Deliberate, as run_pack_target's catch was: the seal, the loop and the
    # reports read the state, and a report must state what it could not read
    # rather than raise. check_pack calls _examine_pack itself, so a file that
    # cannot be read is still exit 2 there.
    try:
        return _examine_pack(run)
    except Exception:
        return PackState(PACK_UNUSABLE)


def _examine_pack(run: RunPaths) -> PackState:
    """-> the run's PackState, with check_pack's findings. See check_pack for the rules.

    A file of the copy that cannot be read, or that is not a regular file, is
    _read_pack_copy's UsageError, so check_pack can exit 2 on it.
    """
    manifest = _load(run.manifest)
    if manifest is None:
        return PackState(PACK_NONE)
    if not isinstance(manifest, dict):
        # check_documents' finding. Whether a pack is recorded cannot be read.
        return PackState(PACK_UNUSABLE)
    entries = list_dir(run.pack_dir)
    if "pack" not in manifest:
        # A copy that nothing records is not usable: which pack it is cannot be
        # checked, so no checker compares the run with its types, and this is
        # the one line.
        if run.pack_dir.exists():
            return PackState(
                PACK_UNUSABLE,
                findings=(
                    Finding(
                        run.pack_dir,
                        "refs",
                        "",
                        "00-pack/ is in the run, but the manifest has no pack field, so nothing "
                        "records which pack intake copied there",
                    ),
                ),
            )
        return PackState(PACK_NONE)
    # A malformed record is named against the manifest, once per defect, and
    # nothing in 00-pack/ is blamed for it.
    out = [
        Finding(run.manifest, "refs", pointer, message)
        for pointer, message in _pack_record_problems(manifest)
    ]
    record = manifest["pack"]
    if not isinstance(record, dict):
        return PackState(PACK_UNUSABLE, findings=tuple(out))
    if not run.pack_dir.is_dir():
        out.append(
            Finding(
                run.pack_dir,
                "refs",
                "",
                "the manifest records a target pack, but the run has no 00-pack/ directory",
            )
        )
        return PackState(PACK_UNUSABLE, findings=tuple(out))
    recorded = record.get("files")
    for name, digest in recorded.items() if isinstance(recorded, dict) else ():
        # A name that is neither a pack file nor a valid context name is layer
        # 1's finding (the schema's propertyNames) or _pack_record_problems'
        # above, and it is never joined into a path here. A digest that is not
        # a sha256 is _pack_record_problems' finding above.
        if not _is_pack_file_name(name) or not _is_sha256(digest):
            continue
        path = run.pack_dir / name
        # exists() and not is_file(): a path that is there but is not a regular
        # file goes on to _read_pack_copy, which refuses it by name. Measured
        # with is_file(): a FIFO, a directory or a link to a device was the
        # finding "00-pack/ has no such file", exit 1, for a file that is there.
        if not path.exists():
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"the manifest records {name} in the run's pack, but 00-pack/ has no such file",
                )
            )
            continue
        actual = _pack_file_sha256(path)
        if actual != digest:
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"the copy hashes to {actual} but the manifest records {digest}; the run's "
                    "pack has changed since intake",
                )
            )
    # With `files` not an object nothing is recorded, so no entry is called
    # unrecorded: the record's own finding above is the one line.
    for name in _pack_copy_names(entries) if isinstance(recorded, dict) else ():
        if name not in recorded:
            out.append(
                Finding(
                    run.pack_dir / name,
                    "refs",
                    "",
                    f"00-pack/ holds {name}, which the manifest's pack field does not "
                    "record; intake copies only the pack's own files",
                )
            )
    # A record without target.json, and no copy of one: nothing else names it,
    # and without a target the pack is not usable.
    if (
        isinstance(recorded, dict)
        and "target.json" not in recorded
        and not run.pack_target.exists()
    ):
        out.append(
            Finding(
                run.manifest,
                "refs",
                "/pack/files",
                "the manifest's pack field records no target.json, and 00-pack/ has none, so "
                "the run's pack has no target; intake copies and records the target.json of "
                "every pack",
            )
        )
    target = _pack_copy_target(run)
    if target is not UNSET:
        out += [
            Finding(
                run.pack_target,
                "refs",
                "",
                f"{problem}; intake refuses a pack whose target has this problem",
            )
            for problem in pack.target_problems(target)
        ]
    # UNSET is a target.json that is missing (named above) or does not parse
    # (check_readable's finding). A target that is not an object fails a check.
    if out or not isinstance(target, dict):
        return PackState(PACK_UNUSABLE, findings=tuple(out))
    return PackState(PACK_USABLE, target=target)


# A recorded digest, as manifest-0.1.json's $defs/sha256 has it.
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _pack_record_problems(manifest: dict) -> list[tuple[str, str]]:
    """-> (pointer, message) for each malformed part of the manifest's `pack` field.

    [] when the field is absent or well formed. A `pack` that is not an object
    is one problem at /pack, and a `files` that is absent or not an object one
    at /pack or /pack/files: nothing below either can be read. Otherwise each
    `files` value that is not a sha256 is one problem at its own pointer, with
    the name escaped by RFC 6901. So is each name under context/ that
    pack.context_name_problem refuses: the schema's pattern for such a name
    cannot refuse a `.`, `..` or `__pycache__` segment, or a reserved case
    name as the first segment after context/, so this is the check that
    does. A name outside context/ that is no pack file is layer 1's
    finding alone. Each is worded as malformed, never as absent:
    the field is there. A pack with a malformed record is a pack that is not
    usable, so no checker compares the run's artifacts with its types
    (_pack_types_unknown). It never raises.
    """
    if "pack" not in manifest:
        return []
    record = manifest["pack"]
    malformed = "the manifest's pack field is malformed"
    if not isinstance(record, dict):
        return [
            (
                "/pack",
                f"{malformed}: it is {_shape_name(record)}, not an object, so nothing records "
                "which files of the target pack intake copied into 00-pack/",
            )
        ]
    if "files" not in record:
        return [
            (
                "/pack",
                f"{malformed}: it has no files, so nothing records which files of the target "
                "pack intake copied into 00-pack/",
            )
        ]
    files = record["files"]
    if not isinstance(files, dict):
        return [
            (
                "/pack/files",
                f"{malformed}: its files is {_shape_name(files)}, not an object, so nothing "
                "records the sha256 of each file in 00-pack/",
            )
        ]
    problems = []
    for name, digest in files.items():
        pointer = _json_pointer(("pack", "files", name))
        if not _is_sha256(digest):
            problems.append(
                (
                    pointer,
                    f"{malformed}: it records {_json(digest)} for {name}, which is not a sha256 "
                    "(64 lowercase hex digits), so the copy of that file cannot be checked "
                    "against it",
                )
            )
        context_problem = (
            pack.context_name_problem(name) if name.startswith(f"{pack.CONTEXT_DIR}/") else None
        )
        if context_problem is not None:
            problems.append(
                (
                    pointer,
                    f"{malformed}: it records {name}, which is not a valid context file name: "
                    f"{context_problem}; intake records no such name, so it names no file of "
                    "00-pack/ that can be checked",
                )
            )
    return problems


def _is_pack_file_name(name: str) -> bool:
    """Whether intake can record `name` in the manifest's pack.files: a pack file or a context file.

    Only such a name is joined into a path under 00-pack/. A valid context name
    stays inside 00-pack/context/ (pack.context_name_problem).
    """
    return name in pack.PACK_FILES + pack.OPTIONAL_FILES or pack.context_name_problem(name) is None


def _pack_copy_names(entries: list[Path]) -> list[str]:
    """-> the name of each entry of 00-pack/, as the manifest's pack.files records it, sorted.

    `entries` is list_dir(run.pack_dir). Each entry is named by its own name,
    except a context/ directory, which stands for the entries under it that are
    not directories, each named `context/<path>`. A __pycache__ and a
    .DS_Store are skipped, at the top and under context/ (pack.SKIPPED_NAMES),
    as intake skips them. A link is an entry, and is never followed. A
    directory that cannot be listed is list_dir's UsageError, exit 2. The walk
    keeps a list of the directories it still has to read, and does not recurse,
    so no depth of directories can raise RecursionError.
    """
    names: list[str] = []
    pending = [(path, path.name) for path in entries]
    while pending:
        path, name = pending.pop()
        if path.name in pack.SKIPPED_NAMES:
            continue
        in_context = name == pack.CONTEXT_DIR or name.startswith(f"{pack.CONTEXT_DIR}/")
        if in_context and path.is_dir() and not path.is_symlink():
            pending += [(child, f"{name}/{child.name}") for child in list_dir(path)]
        else:
            names.append(name)
    return sorted(names)


def _pack_types_unknown(run: RunPaths) -> bool:
    """Whether the manifest records a target pack whose types no checker can read.

    True when the pack is PACK_UNUSABLE (pack_state): its record is malformed,
    00-pack/ is not what the record says, or the copy's target.json is not
    usable. The cause is named against the manifest or 00-pack/, so every
    comparison that depends on the pack's types is skipped: the denominator,
    the artifact bindings and the matrix's artifact cells. Each would blame the
    world model or the coverage file for that one defect. An instance's checks
    against the pack are skipped too, since run_pack_target is None. It never
    raises.
    """
    return pack_state(run).status == PACK_UNUSABLE


def _read_pack_copy(path: Path) -> bytes:
    """-> the bytes of one file of the run's pack copy, or a UsageError that names it.

    Read with pack.read_pack_file, as intake read the pack: a file that is not
    a regular file is refused, and no file is opened for a blocking read.
    Measured before: run_pack_target read a target.json that was a FIFO with a
    blocking read, so check-refs on a run with artifact bindings was still
    waiting for a writer after 15 seconds.
    """
    try:
        return pack.read_pack_file(path)
    except pack.PackError as exc:
        raise UsageError(f"cannot read the run's pack copy: {exc}") from exc


def _pack_file_sha256(path: Path) -> str:
    """-> the sha256 of one file of the pack copy, or a UsageError that names it."""
    return hashlib.sha256(_read_pack_copy(path)).hexdigest()


def _pack_copy_target(run: RunPaths) -> Any:
    """-> the copy's target.json, parsed, or UNSET when it is absent or is not parseable JSON.

    UNSET rather than None, so a target.json that holds JSON `null` still goes
    to pack.target_problems, which refuses it. Not parseable is check_readable's
    finding. A target.json that cannot be read, or is not a regular file, is
    _read_pack_copy's UsageError.
    """
    if not run.pack_target.exists():
        return UNSET
    data = _read_pack_copy(run.pack_target)
    try:
        return json.loads(data.decode("utf-8"))
    except ValueError:
        # UnicodeDecodeError and json.JSONDecodeError are both ValueErrors.
        return UNSET


def run_pack_target(run: RunPaths) -> dict | None:
    """-> the run copy's target.json when the pack is usable, else None. It never raises.

    pack_state's target: None for a run without a pack, and for a pack that is
    not usable (PACK_UNUSABLE), which check_readable or check_pack reports. It
    reads every file of the copy with _read_pack_copy, so a FIFO there does not
    block it: the seal, the loop and the reports call it too. A caller that
    must tell "no pack" from "a pack that is not usable" reads pack_state.
    """
    return pack_state(run).target


def run_output_types(run: RunPaths) -> frozenset[str]:
    """-> the output types of the run's target pack, or frozenset(). It never raises.

    Empty when run_pack_target is None: a run without a pack, or with a pack
    that is not usable. Then no artifact binding is drivable, which is the
    honest count. Without a pack, check_world_model reports the cause against
    the binding. A pack that is not usable is named against the manifest or
    00-pack/, and the checks that depend on its types are skipped
    (_pack_types_unknown).

    Every consumer of the drivable rule that holds a RunPaths calls this once
    and passes the result on as `output_types`, so the seal, the checks, the
    loop and the reports cannot disagree about which artifact cells count. The
    seals and the loop refuse a pack that is not usable first, and the reports
    say so (pack_not_usable), so none of them uses the empty set in silence.
    """
    target = run_pack_target(run)
    return frozenset() if target is None else pack.output_types(target)


def pack_not_usable(run: RunPaths, world: Any) -> list[str]:
    """-> the ids of `world`'s artifact-bound capabilities when the run's pack is
    not usable (PACK_UNUSABLE), in document order, else []. It never raises.

    For the readers of run_output_types that are not checks: the seals, the loop
    and the reports. With a pack that is not usable, run_output_types is empty,
    so each would count no artifact cell as drivable, and say nothing about why.
    A writer refuses (refuse_an_unusable_pack), and a report says so and counts
    no artifact capability. Keyed on an artifact-bound capability, so a tool-only
    run is never affected. `world` may be anything a hand-edit left.
    """
    ids: list[str] = []
    if not isinstance(world, dict):
        return ids
    for cap in dict_members(world.get("capabilities")):
        cap_id = cap.get("id")
        if isinstance(cap_id, str) and binding_kind(cap) == "artifact" and cap_id not in ids:
            ids.append(cap_id)
    if not ids or pack_state(run).status != PACK_UNUSABLE:
        return []
    return ids


def refuse_an_unusable_pack(
    run: RunPaths, world: Any, *, writer: str, scores: bool = False
) -> None:
    """Raise UsageError when the run's pack is not usable and a capability is artifact-bound.

    Each writer calls it before it writes anything. The callers:

    - the writers that count artifact cells: reconcile-seal (reconcile.seal),
      propose-batches (rounds.closable_holes) and score-seal
      (rounds.seal_score). Without it each counted no artifact cell as
      drivable and wrote a count, a worklist or a matrix that is wrong once
      the pack is repaired, with nothing to say why. The text says the writer
      cannot tell whether the cells are drivable.
    - the writers that run the pack's code on the tasks, with `scores`:
      calibrate (calibrate_stage.calibrate_run), emit --format aeh
      (emit_aeh.emit_dataset) and smoke (replay.replay_run). The text says the
      writer cannot score the tasks.

    Exit 2 and not a finding: the cause is the pack, which no re-dispatch of a
    stage repairs, and check-refs names it against the manifest or 00-pack/.
    """
    ids = pack_not_usable(run, world)
    if ids:
        capabilities = f"artifact-bound capability {_and_join(ids)}"
        cannot = (
            f"score the tasks of {capabilities}"
            if scores
            else f"tell whether the cells of {capabilities} are drivable"
        )
        raise UsageError(
            f"{run.pack_dir}: the run's target pack is not usable, so {writer} cannot {cannot}, "
            f"and writes nothing; `rubrica check-refs --run {run.root}` names why, against "
            "the manifest or 00-pack/"
        )


def check_partials(run: RunPaths) -> list[Finding]:
    """The reconcile partials on disk against the digests the seal recorded.

    The hole this closes was confirmed on two domains: `01-world-model.json` records
    no digest of the partials it was assembled from, so a partial rewritten *after*
    `reconcile-seal` left `validate --stage reconcile-seal`, `check-refs` and
    `gate-brief --gate 1` byte-identical to the clean run. Re-running the seal would
    have caught it, and nothing at gate 1 obliged anyone to.

    Mechanically `check_inputs` one layer in -- that closes the reproducibility hole
    for the run's corpus inputs, this one for the intermediate artifacts a human is
    actually invited to hand-edit. `CLAUDE.md` has a reader correct a grouping at
    gate 1, so an edit below the seal is a workflow this design encourages rather
    than a tamper-only path; re-running the seal after such a correction updates the
    record and clears the finding, which is why this reports a *stale* seal rather
    than an edit.

    Silent when the manifest records no `partials` block, and that is load-bearing
    rather than lenient. A run sealed before the block existed has nothing to check
    against, and the two committed live recordings are exactly that case. Reporting
    its absence would be the fabricated-finding failure the exit-code contract
    exists to prevent: `check-refs` over an unreadable `01-claims/` once reported
    four invented `no such claim` findings against a correct world model.

    Each finding names the *partial*, not the world model, except where the recorded
    path itself is unusable -- there the manifest is the artifact at fault. The world
    model is not wrong: it faithfully describes the partials as they were when it was
    sealed, which is precisely why the drift is invisible without this.
    """
    manifest = _load(run.manifest)
    if not isinstance(manifest, dict):
        return []
    out: list[Finding] = []
    recorded = manifest.get("partials")
    if not isinstance(recorded, list):
        # Absent stays silent (see above); present with the wrong shape is a
        # finding, since it would otherwise read as "nothing to check".
        _array(
            manifest,
            "partials",
            lambda pointer, message: out.append(Finding(run.manifest, "refs", pointer, message)),
        )
        return out

    for i, entry in enumerate(recorded):
        if not isinstance(entry, dict):
            out.append(
                Finding(run.manifest, "refs", f"/partials/{i}", "partial entry is not an object")
            )
            continue
        relative = entry.get("path")
        if not isinstance(relative, str) or not relative:
            out.append(
                Finding(run.manifest, "refs", f"/partials/{i}/path", "partial entry has no path")
            )
            continue
        # Refused rather than joined, for the reason check_inputs validates
        # `stored_as`: a traversing or absolute path in a stage output must arrive as
        # a repairable finding, never as a read outside the run directory.
        if not _within_run(run, relative):
            out.append(
                Finding(
                    run.manifest,
                    "refs",
                    f"/partials/{i}/path",
                    f"{relative!r} is not a path inside the run directory",
                )
            )
            continue
        path = run.root / relative
        if _name_too_long(path):
            out.append(
                Finding(
                    run.manifest,
                    "refs",
                    f"/partials/{i}/path",
                    f"{relative!r} is too long a name for this filesystem",
                )
            )
            continue
        if not path.is_file():
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"the seal assembled {relative} but no such file exists now; "
                    "01-world-model.json describes partials that are no longer on disk, so "
                    "re-run `rubrica reconcile-seal` or restore the file",
                )
            )
            continue
        try:
            actual = sha256_of(path)
            size = path.stat().st_size
        except OSError as exc:
            # A finding rather than a raise, and against the partial rather than the
            # manifest: an unreadable partial is a repairable state, and naming the
            # wrong artifact here is the misdirection CLAUDE.md records as having
            # cost this project a fix round.
            out.append(Finding(path, "refs", "", f"cannot read partial {relative} ({exc})"))
            continue
        if actual != entry.get("sha256"):
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"{relative} hashes to {actual} but the seal recorded "
                    f"{entry.get('sha256')}; the partial has been edited since "
                    "01-world-model.json was sealed, so the sealed model describes the "
                    "file as it was and not as it is -- re-run `rubrica reconcile-seal`",
                )
            )
            continue
        if size != entry.get("bytes"):
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"{relative} is {size} bytes but the seal recorded {entry.get('bytes')}",
                )
            )
    return out


def _within_run(run: RunPaths, relative: str) -> bool:
    """Whether `relative` stays inside the run directory once joined.

    Checked by resolving rather than by scanning for `..`, so a spelling this
    function did not anticipate cannot slip past a substring test.
    """
    if PurePosixPath(relative).is_absolute():
        return False
    try:
        (run.root / relative).resolve().relative_to(run.root.resolve())
    except (ValueError, OSError):
        return False
    return True


def check_admitted_inputs(run: RunPaths) -> list[Finding]:
    """manifest.inputs[] against the admitted dispositions, one to one.

    Silent when there is no triage record: a run minted through `intake --input`
    never had one. Matching is by artifact_id, which admit_from_triage derives
    from candidate_id by the same suffix-on-collision rule -- so a mismatch here
    means an admission was dropped or one arrived from outside the gate.

    What this cannot catch: it replays admit_from_triage's own derivation
    (same sort, same _unique_artifact_id) rather than re-deriving the rule
    independently, so a bug in that shared computation, or in its sort order,
    is invisible here -- both sides would compute the identical wrong answer.
    """
    triage = _load(run.triage)
    if not isinstance(triage, dict):
        return []
    manifest = _load(run.manifest)
    if not isinstance(manifest, dict):
        return []

    # A local import, not a top-level one: intake.py already imports
    # check_triage from this module, so importing intake at module scope here
    # would be a load-time cycle. Reusing _unique_artifact_id -- rather than
    # writing a second spelling of "suffix on collision" in this module --
    # matters because the reverse direction is genuinely ambiguous:
    # "cap-json-2" could name either a real collision suffix or a candidate
    # literally called that. Replaying the same forward computation
    # admit_from_triage used, in the same sorted order, has no such ambiguity.
    from rubrica.intake import _unique_artifact_id, admit_sort_key

    admits = [
        entry
        for entry in dict_members(triage.get("dispositions"))
        if entry.get("disposition") == "admit" and isinstance(entry.get("candidate_id"), str)
    ]
    # intake.admit_sort_key, imported rather than respelled here, for the
    # reason its own docstring gives: this replay must produce the *identical*
    # order admit_from_triage materialised in, because `_unique_artifact_id`'s
    # collision suffixes depend on it. The local lambda it replaces also
    # shared that function's measured TypeError -- a string `priority`
    # alongside an integer one raised out of `sort`, and check-refs turned a
    # malformed triage record into a fabricated `[internal]` finding naming the
    # run directory instead of the record that carries the defect.
    admits.sort(key=admit_sort_key)
    used: dict[str, int] = {}
    expected = {_unique_artifact_id(d["candidate_id"], used): d["candidate_id"] for d in admits}

    registered = {
        entry["artifact_id"]
        for entry in dict_members(manifest.get("inputs"))
        if isinstance(entry.get("artifact_id"), str)
    }

    out: list[Finding] = []
    for artifact_id, candidate_id in sorted(expected.items()):
        if artifact_id not in registered:
            out.append(
                Finding(
                    run.manifest,
                    "refs",
                    "/inputs",
                    f"candidate {candidate_id!r} was admitted at triage but has no entry in the "
                    "manifest -- an admission intake dropped",
                )
            )
    for artifact_id in sorted(registered - set(expected)):
        out.append(
            Finding(
                run.manifest,
                "refs",
                "/inputs",
                f"input {artifact_id!r} is registered but was never admitted at triage -- it "
                "entered the run from outside the gate",
            )
        )

    # The deferred count, recomputed. It is the only number in the phase block that
    # intake derives rather than copies, so it is the only one that can be wrong
    # without the plan being wrong too -- and a world model reporting that 68 inputs
    # were deferred when the record shows 4 would misstate the analysis to the very
    # people target-brief is written for.
    #
    # Silent when the manifest declares no phase: a run without one has nothing to
    # recompute, and a clause that fired there would report against every manifest
    # already on disk.
    manifest_phase = phase.read(manifest)
    if manifest_phase is not None:
        declared = manifest_phase.get("deferred_count")
        actual = sum(
            1
            for entry in dict_members(triage.get("dispositions"))
            if entry.get("disposition") == phase.DEFER
        )
        if declared != actual:
            out.append(
                Finding(
                    run.manifest,
                    "refs",
                    "/phase/deferred_count",
                    f"the manifest declares deferred_count={declared} but {run.triage.name} "
                    f"carries {actual} defer disposition(s)",
                )
            )
    return out


def check_limits(run: RunPaths) -> list[Finding]:
    """The manifest's loop and suite bounds against what the run actually holds.

    intake writes these and, until now, nothing read them. They are the reason
    run cost is finite, so an unenforced cap is not a documentation gap: it is
    the absence of the bound.

    `limits`, `max_rounds`, `max_scenarios`, and every key indexed below are
    `required` by their schemas, so on a schema-valid document they are always
    present -- but not guaranteed to be a Python `int`: jsonschema's `type:
    integer` accepts any float with a zero fractional part, so a schema-valid
    manifest can carry max_rounds as 2.0. No isinstance guard is added here
    for that, because `>` compares int and float transparently and needs no
    help. A guard would be actively wrong: the brief this function was
    transcribed from wrapped the entire round-check loop in `if
    isinstance(max_rounds, int):`, which would make a float bound silently
    turn the check into a no-op instead of enforcing it -- the exact
    unenforced-cap defect this task exists to close, not a safer version of
    it. A malformed document (e.g. a non-numeric bound) used to raise on the
    `>` comparison -- an `[internal]` line naming no artifact -- so the T-250
    sweep turned it into a finding: a bound that is not a number is
    reported against the manifest and its comparisons skipped, and a round that
    is not a number is skipped (layer 1's to describe). `_is_number` accepts a
    float, so the float case above is still enforced.
    """
    manifest = _load_object(run.manifest)
    if manifest is None:
        return []
    out: list[Finding] = []

    def report_manifest(pointer: str, message: str) -> None:
        out.append(Finding(run.manifest, "refs", pointer, message))

    # An absent `limits` is reported here, unlike _object's other callers: with
    # no bound the run's cost is unbounded, which is the defect this checker
    # exists for, so it cannot be left to a validate nobody ordered first.
    if "limits" not in manifest:
        report_manifest(
            "/limits",
            "the manifest records no limits, so neither max_rounds nor max_scenarios was enforced",
        )
    limits = _object(manifest, "limits", report_manifest)
    bounds: dict[str, Any] = {}
    for key in ("max_rounds", "max_scenarios"):
        value = limits.get(key)
        if _is_number(value):
            bounds[key] = value
        elif isinstance(manifest.get("limits"), dict):  # else _object reported it
            report_manifest(
                f"/limits/{key}",
                f"{key} is {_shape_name(value)}, not a number, so nothing was checked against it",
            )
    max_rounds = bounds.get("max_rounds")
    max_scenarios = bounds.get("max_scenarios")

    scenarios_doc = _load_object(run.scenarios)
    if scenarios_doc is not None:
        # check_scenarios names a non-array `scenarios`; silent here so one defect
        # is one line.
        scenarios = dict_members(scenarios_doc.get("scenarios"))

        def report(pointer: str, message: str) -> None:
            out.append(Finding(run.scenarios, "refs", pointer, message))

        for i, scenario in enumerate(_as_list(scenarios_doc.get("scenarios"))):
            if not isinstance(scenario, dict) or max_rounds is None:
                continue
            if _is_number(scenario.get("round")) and scenario["round"] > max_rounds:
                report(
                    f"/scenarios/{i}/round",
                    f"scenario is tagged round {scenario['round']} but the manifest caps "
                    f"the enrichment loop at max_rounds={max_rounds}",
                )
            provenance = scenario.get("provenance")
            provenance_round = provenance.get("round") if isinstance(provenance, dict) else None
            if _is_number(provenance_round) and provenance_round > max_rounds:
                report(
                    f"/scenarios/{i}/provenance/round",
                    f"provenance records round {provenance_round} but the manifest caps "
                    f"the enrichment loop at max_rounds={max_rounds}",
                )
        open_count = sum(1 for s in scenarios if _str_or_none(s.get("status")) in OPEN_STATUSES)
        if max_scenarios is not None and open_count > max_scenarios:
            report(
                "/scenarios",
                f"{open_count} scenarios are proposed or active but the manifest caps the "
                f"suite at max_scenarios={max_scenarios}; duplicate and rejected scenarios "
                "do not count against it",
            )

    coverage = _load_object(run.coverage_latest)
    if coverage is None:
        return out
    if not _is_number(coverage.get("round")):
        out.append(
            Finding(
                run.coverage_latest,
                "refs",
                "/round",
                f"round is {_shape_name(coverage.get('round'))}, not a number, so it was not "
                "checked against max_rounds",
            )
        )
    elif max_rounds is not None and coverage["round"] > max_rounds:
        out.append(
            Finding(
                run.coverage_latest,
                "refs",
                "/round",
                f"coverage is reported for round {coverage['round']} but the manifest caps the "
                f"enrichment loop at max_rounds={max_rounds}",
            )
        )
    return out


def check_subjects(run: RunPaths) -> list[Finding]:
    """The claim subject cover, and its totality.

    Totality is the whole reason a subject cover is acceptable where a
    code-proposed pair filter was not. A filter drops one of ~n^2/2 pairs that
    appear nowhere on disk, so nothing can report the omission and no human can
    overrule it; a cover names every claim, so a claim it misses is a finding
    here. That difference is why the cover exists in this shape, and this checker
    is the half of it that is mechanical.

    The design's other clause for this checker -- every subject has at least one
    claim -- is not here because layer 1 already has it: subjects-0.1.json
    reaches world-model-0.1.json#/$defs/claim_refs, which carries minItems 1. A
    property a deterministic gate already enforces belongs to that gate.
    """
    cover = _load_object(run.subjects)
    if cover is None:
        return []
    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(run.subjects, "refs", pointer, message))

    subjects = _array(cover, "subjects", report)
    # By paths.segment_key, not exactly: a subject id becomes
    # 01-contradictions/<subject_id>.json, so on a case-insensitive disk `s-auth`
    # and `S-AUTH` are one part and one sweep member overwrites the other.
    for first, repeat in duplicate_id_pairs([s.get("id") for s in dict_members(subjects)]):
        if first == repeat:
            report("/subjects", f"duplicate subject id {first!r}")
        else:
            report(
                "/subjects",
                f"subject ids {first!r} and {repeat!r} differ only in case: on a "
                f"case-insensitive filesystem they would share the one file "
                f"01-contradictions/{first}.json, so one subject's sweep overwrites the other's",
            )

    known = _claim_ids(run)
    covered: set[str] = set()
    for i, subject in enumerate(subjects):
        if not isinstance(subject, dict):
            continue
        for j, claim_id in enumerate(_as_list(subject.get("claims"))):
            if not _hashable(claim_id):
                report(f"/subjects/{i}/claims/{j}", f"claim id is {_shape_name(claim_id)}")
                continue
            covered.add(claim_id)
            if claim_id not in known:
                report(f"/subjects/{i}/claims/{j}", f"no such claim: {claim_id}")

    for claim_id in sorted(known - covered):
        report(
            "/subjects",
            f"no subject covers claim {claim_id}; the cover must be total, or the "
            "contradiction sweep never compares that claim against anything",
        )
    return out


def check_contradiction_parts(run: RunPaths) -> list[Finding]:
    """One contradictions part per subject in the cover, and its references.

    **Meaningful only once every fan-out member has finished.** This reports every
    subject without a part from the moment 01-contradictions/ exists, so mid-
    fan-out most of them are missing by construction -- exactly the caveat
    check_verdicts carries, and for the same reason. There is no stage-scoped
    check-refs: check_all runs every checker the run has inputs for.

    The subject_id *field* is checked against the *filename* because they answer
    different questions: the filename is the slice the member was dispatched with,
    the field is the slice it believed it was working on. A mismatch means one
    member wrote a sibling's slice, which is the failure the fourth dispatch
    argument exists to prevent and which no schema can see.

    Both sides of every recorded contradiction must also be claims the part's own
    subject names -- rb-reconcile-contradict's invariant 3, and until this clause
    existed nothing enforced it: the two claim ids were resolved against the whole
    run, so a member reaching outside its slice was clean. A claim outside a
    member's own subject is a sibling member's to sweep, so recording it here
    would double-count what that sibling already covers, and the finding belongs
    on the part. This stays a **reference** check, in layer 2's remit: does this
    id appear in that subject's claim list. Whether the two claims genuinely
    contradict is semantic, and nothing here judges it.
    """
    cover = _load_object(run.subjects)
    if cover is None or not run.contradictions_dir.is_dir():
        return []
    out: list[Finding] = []
    declared = {
        s["id"] for s in dict_members(cover.get("subjects")) if "id" in s and _hashable(s["id"])
    }
    on_disk = set(run.subject_part_ids())

    # A part filename that is not a safe path segment cannot be a subject id, so
    # it is not in on_disk and contradiction_part() cannot be asked for it. Same
    # treatment as check_instances gives an unsafe instance directory name: a
    # repairable defect in the pass that wrote it, so an ordinary finding at exit
    # 1 rather than an UnsafeSegment reaching cli.py as exit 2 and taking every
    # other finding in the run with it.
    for name in run.unsafe_contradiction_part_names():
        out.append(
            Finding(
                run.contradictions_dir,
                "refs",
                "",
                f"contradictions part {name!r} is not a usable subject id: a subject id must "
                "start with a letter or digit and contain only letters, digits, dots, dashes, "
                "and underscores",
            )
        )

    for subject_id in sorted(declared - on_disk):
        out.append(
            Finding(
                run.contradictions_dir,
                "refs",
                "",
                f"no contradictions part for subject {subject_id}; every subject needs one, "
                "even one recording that no disagreement was found there",
            )
        )
    for subject_id in sorted(on_disk - declared):
        out.append(
            Finding(
                run.contradiction_part(subject_id),
                "refs",
                "",
                f"contradictions part for subject {subject_id}, which 01-subjects.json does "
                "not declare",
            )
        )

    # Keyed only on string ids, so an id-less or non-string-id subject simply has
    # no entry and the own-subject clause below skips its part rather than
    # resolving against a claim list it cannot address.
    covered_by = {
        s["id"]: set(str_members(s.get("claims")))
        for s in dict_members(cover.get("subjects"))
        if isinstance(s.get("id"), str)
    }

    known = _claim_ids(run)
    seen: list[str] = []
    for path in list_json(run.contradictions_dir):
        # _load_object: check_documents names a part that is not an object.
        part = _load_object(path)
        if part is None:
            continue
        field = _str_or_none(part.get("subject_id"))
        # The filename/field comparison is skipped for an unsafe stem, already
        # reported above. Its message would otherwise read "is the part for
        # 'subject 1'", asserting that an unusable stem is the subject this file
        # belongs to -- a second finding restating the first, and doing it with a
        # false clause. The contents are still checked below: nothing here joins
        # a path, so an unsafe name is no hazard once list_json has handed it over.
        if field is not None and field != path.stem and is_safe_segment(path.stem):
            out.append(
                Finding(
                    path,
                    "refs",
                    "/subject_id",
                    f"declares subject_id {field!r} but is the part for {path.stem!r}",
                )
            )
        # The claim list of the subject this file *is* the part for, or None when
        # the cover does not declare that subject at all -- already reported above
        # as an undeclared part, so the clause below stays quiet rather than adding
        # a second finding derived from the same absence.
        own = covered_by.get(path.stem)
        for i, contradiction in enumerate(_as_list(part.get("contradictions"))):
            if not isinstance(contradiction, dict):
                continue
            # _str_or_none, not str(): str(None) produced the literal id 'None',
            # so an id-less contradiction in two parts drew "duplicate
            # contradiction id 'None' across parts" and sent the one bounded
            # repair after an id that exists nowhere. The real defect -- a missing
            # required `id` -- is contradictions-part-0.1.json's, at layer 1.
            contradiction_id = _str_or_none(contradiction.get("id"))
            if contradiction_id is not None:
                seen.append(contradiction_id)
            for side in ("claim_a", "claim_b"):
                claim_id = contradiction.get(side)
                # An array or object side cannot be looked up in `known` at all;
                # it is reported the way an unknown id is, which it also is.
                if not _hashable(claim_id) or claim_id not in known:
                    out.append(
                        Finding(
                            path,
                            "refs",
                            f"/contradictions/{i}/{side}",
                            f"no such claim: {claim_id}",
                        )
                    )
                elif own is not None and claim_id not in own:
                    # Reached only after `_hashable` and `claim_id in known`
                    # succeeded, so this set membership cannot raise TypeError on a
                    # list- or dict-valued side.
                    out.append(
                        Finding(
                            path,
                            "refs",
                            f"/contradictions/{i}/{side}",
                            f"claim {claim_id} is not one subject {path.stem!r} names; both "
                            "sides of a contradiction must be claims this subject covers, "
                            "since a claim outside this subject is a sibling member's to "
                            "sweep, not this one's",
                        )
                    )
    for dupe in _dupes(seen):
        out.append(
            Finding(
                run.contradictions_dir,
                "refs",
                "",
                f"duplicate contradiction id {dupe!r} across parts",
            )
        )
    return out


def check_outcomes(run: RunPaths) -> list[Finding]:
    """Every declared capability has outcome classes, and no others do.

    The completeness half is what splitting the outcomes pass out bought: an
    unswept capability shrinks the coverage denominator, and a run can reach high
    coverage that way without ever testing anything hard. Nothing checked it while
    both lived in one turn.

    Both clauses overlap a branch of reconcile.seal's refusal, deliberately: the
    layers fire at different times. The seal refuses before writing a world model;
    this reports on a run at any stage, including one that is never sealed. What
    neither clause can see is *two outcome records for one capability*: the
    `recorded` set comprehension below collapses them to one member, so neither
    direction of its comparison reports anything and the seal stays the only place
    a duplicate outcomes record is ever caught.
    """
    capabilities = _load_object(run.capabilities_part)
    outcomes = _load_object(run.outcomes_part)
    if capabilities is None or outcomes is None:
        return []
    out: list[Finding] = []

    def reporter(path: Path) -> Callable[[str, str], None]:
        return lambda pointer, message: out.append(Finding(path, "refs", pointer, message))

    # Hashable ids only: an array or object one cannot enter a set, and its shape
    # is layer 1's to describe. A number is kept, as before the sweep, so its
    # "no outcome classes" finding still prints; key=str sorts it beside strings.
    declared = [
        c["id"]
        for c in dict_members(_array(capabilities, "capabilities", reporter(run.capabilities_part)))
        if c.get("id") is not None and _hashable(c.get("id"))
    ]
    recorded = {
        e["capability_id"]
        for e in dict_members(_array(outcomes, "outcomes", reporter(run.outcomes_part)))
        if e.get("capability_id") is not None and _hashable(e.get("capability_id"))
    }
    for capability_id in sorted(set(declared) - recorded, key=str):
        out.append(
            Finding(
                run.outcomes_part,
                "refs",
                "/outcomes",
                # Same correction as reconcile.py's twin of this refusal: "a
                # capability left unswept shrinks the surface every later percentage
                # is measured against" was true of every capability while the
                # denominator counted every cell, and is true of a bound one only
                # now that it counts the drivable ones. The finding does not change
                # -- an unswept capability names no cells, so nothing accounts for
                # it in either direction.
                f"no outcome classes for declared capability {capability_id}; a capability "
                "with no outcome classes names no cells at all, so a bound one left unswept "
                "shrinks the surface every later percentage is measured against, and an "
                "unbound one leaves the seal's unreachable holes nothing to account for",
            )
        )
    for capability_id in sorted(recorded - set(declared), key=str):
        out.append(
            Finding(
                run.outcomes_part,
                "refs",
                "/outcomes",
                f"outcome classes for {capability_id}, which 01-capabilities.json does not declare",
            )
        )
    return out


def check_world_model(run: RunPaths) -> list[Finding]:
    """Internal consistency of the world model, including the denominator.

    The owner of the world model's top-level shape in layer 2: each required
    array or object that is the wrong shape is one finding here (`_array`,
    `_object`), and every other reader of the same field skips it silently.
    Elements are guarded too -- a non-object member is skipped, an array or
    object id is never used as a set key -- so one malformed element cannot hide
    the rest of the model's findings behind an `[internal]` line (T-250).
    """
    world = _load_object(run.world_model)
    if world is None:
        return []
    out: list[Finding] = []
    path = run.world_model

    def report(pointer: str, message: str) -> None:
        out.append(Finding(path, "refs", pointer, message))

    groups = {
        group: _array(world, group, report)
        for group in ("capabilities", "entities", "actors", "goals", "contradictions", "gaps")
    }
    known_claims = _claim_ids(run)
    entities = dict_members(groups["entities"])
    entity_ids = {e.get("id") for e in entities if _hashable(e.get("id"))}
    actor_ids = {a.get("id") for a in dict_members(groups["actors"]) if _hashable(a.get("id"))}
    collections = {e.get("collection") for e in entities if _hashable(e.get("collection"))}

    # This loop owns every group's elements: a non-object one is named here, and
    # every later loop over the same group skips it.
    for group in ("contradictions", "gaps"):
        _objects(groups[group], f"/{group}", report)
    for group in ("capabilities", "entities", "actors", "goals"):
        ids = [item.get("id") for item in dict_members(groups[group]) if _hashable(item.get("id"))]
        for dupe in _dupes(ids):
            report(f"/{group}", f"duplicate id {dupe!r}")
        for i, item in _objects(groups[group], f"/{group}", report):
            # An id that is not a string cannot be referenced by anything, so it is
            # named here rather than every reference to it reading as dangling.
            # (`_cells_walkable` already reports a capability's.)
            if group != "capabilities" and "id" in item and not isinstance(item["id"], str):
                report(
                    f"/{group}/{i}/id",
                    f"id is {_shape_name(item['id'])}, not a string, so nothing can reference it",
                )
            # Owned here: a `claims` that is not an array used to be iterated
            # character by character, or raised; now it is one shape finding.
            for j, claim_id in enumerate(_array(item, "claims", report, at=f"/{group}/{i}")):
                if not _hashable(claim_id) or claim_id not in known_claims:
                    report(f"/{group}/{i}/claims/{j}", f"no such claim: {claim_id}")

    # The three nested citation sites $defs/invariant, $defs/outcome_class and
    # $defs/gap gained when the read-coverage variance was closed, resolved on the
    # same one-directional rule as every other reference in this module: that the
    # id exists, never that the claim supports the element. Support is semantic and
    # belongs to gate 1.
    #
    # Without these loops the requirement would be satisfiable with an invented
    # id: `utilisation._cited_claim_ids` counts a child element's claims, so a
    # fabricated one would raise an input's utilisation without any checker ever
    # resolving it.
    #
    # `_as_list` at every level, `isinstance` on each element, and `isinstance` on
    # each claim entry, because these loops reach shapes nothing reached before.
    # `gaps` in particular was iterated by no loop in this function, so every
    # malformed spelling of it was clean here and an unguarded loop makes it raise
    # instead. (check_coverage reads the gap ids too, for its hole refs, through
    # _ids_or_none.)
    # Three measurements, each of a real defect an earlier draft of this block had:
    #
    #   - `"gaps": null` and `"gaps": "x"` raised AttributeError out of a layer-2
    #     gate. Exit 1, not 2, and the distinction is the same one the third
    #     bullet draws: cli.py's named handler maps only (OSError, UsageError,
    #     ArtifactError, UnknownStage) to 2, and `except Exception` takes an
    #     AttributeError to exit 1 with a generic `internal` finding -- measured,
    #     by raising one out of this very checker. So it is the specificity half
    #     of the rule that it breaks, never the exit-code half: a repairable
    #     stage defect reported against nothing in particular.
    #   - `outcome_class["claims"] = "nope"` reported four `no such claim` findings,
    #     one per character: the wrong-artifact class this module has shipped once.
    #   - `claims: [{"a": 1}]` at any of the three sites raised `TypeError:
    #     unhashable type: 'dict'` from the `not in known_claims` test below.
    #     `cli.py` converts that to exit 1 with a generic `internal` finding, so it
    #     is not an exit-2 violation -- but every other real finding in that world
    #     model is suppressed and replaced by a message naming nothing, which is the
    #     specificity half of the same rule.
    #
    # A non-string claim entry is therefore skipped silently rather than reported,
    # and that is deliberate: `claim_refs` items `$ref` `#/$defs/id`, a patterned
    # string, so a non-string there is already a layer-1 failure -- and a property a
    # deterministic gate enforces belongs to that gate, not to a second one.
    for i, capability in enumerate(_as_list(world.get("capabilities"))):
        if not isinstance(capability, dict):
            continue
        for j, outcome_class in enumerate(_as_list(capability.get("outcome_classes"))):
            if not isinstance(outcome_class, dict):
                continue
            for k, claim_id in enumerate(_as_list(outcome_class.get("claims"))):
                if not isinstance(claim_id, str):
                    continue
                if claim_id not in known_claims:
                    report(
                        f"/capabilities/{i}/outcome_classes/{j}/claims/{k}",
                        f"no such claim: {claim_id}",
                    )
    for i, entity in enumerate(_as_list(world.get("entities"))):
        if not isinstance(entity, dict):
            continue
        for j, invariant in enumerate(_as_list(entity.get("invariants"))):
            if not isinstance(invariant, dict):
                continue
            for k, claim_id in enumerate(_as_list(invariant.get("claims"))):
                if not isinstance(claim_id, str):
                    continue
                if claim_id not in known_claims:
                    report(
                        f"/entities/{i}/invariants/{j}/claims/{k}",
                        f"no such claim: {claim_id}",
                    )
    for i, gap in enumerate(_as_list(world.get("gaps"))):
        if not isinstance(gap, dict):
            continue
        for k, claim_id in enumerate(_as_list(gap.get("claims"))):
            if not isinstance(claim_id, str):
                continue
            if claim_id not in known_claims:
                report(f"/gaps/{i}/claims/{k}", f"no such claim: {claim_id}")

    for i, entity in enumerate(groups["entities"]):
        if not isinstance(entity, dict):
            continue
        at = f"/entities/{i}"
        relations = _objects(_array(entity, "relations", report, at=at), f"{at}/relations", report)
        for j, relation in relations:
            target = relation.get("target_entity_id")
            if not _hashable(target) or target not in entity_ids:
                report(
                    f"/entities/{i}/relations/{j}/target_entity_id",
                    f"no such entity: {target}",
                )
        invariants = _array(entity, "invariants", report, at=at)
        for j, invariant in _objects(invariants, f"{at}/invariants", report):
            machine = _object(invariant, "machine", report, at=f"{at}/invariants/{j}")
            # A missing or non-string `form` is also reported against each seed, as
            # an unimplemented form, by the existing finding; this names its owner.
            if machine and not isinstance(machine.get("form"), str):
                report(
                    f"{at}/invariants/{j}/machine/form",
                    f"form is {_shape_name(machine.get('form'))}, not a string",
                )
            elif machine and (problem := machine_problem(machine)) is not None:
                report(
                    f"{at}/invariants/{j}/machine",
                    f"{problem}, so the directive is not evaluated against any seed",
                )
            for key in ("collection", "of"):
                name = machine.get(key)
                if name is not None and (not _hashable(name) or name not in collections):
                    report(
                        f"/entities/{i}/invariants/{j}/machine/{key}",
                        f"invariant references undeclared collection: {name}",
                    )

    for i, goal in enumerate(groups["goals"]):
        if not isinstance(goal, dict):
            continue
        actor_id = goal.get("actor_id")
        if not _hashable(actor_id) or actor_id not in actor_ids:
            report(f"/goals/{i}/actor_id", f"no such actor: {actor_id}")
        # check_coverage compares these with each goal row only when they are a
        # list of numbers, so any other shape is named here, against its owner.
        depths = goal.get("expected_hop_depths")
        if "expected_hop_depths" in goal and not (
            isinstance(depths, list) and all(_is_number(d) for d in depths)
        ):
            report(
                f"/goals/{i}/expected_hop_depths",
                f"expected_hop_depths is {_shape_name(depths)}, not an array of numbers, so "
                "no goal row's hop depths were checked against it",
            )

    for i, contradiction in enumerate(groups["contradictions"]):
        if not isinstance(contradiction, dict):
            continue
        for side in ("claim_a", "claim_b"):
            claim_id = contradiction.get(side)
            if not _hashable(claim_id) or claim_id not in known_claims:
                report(f"/contradictions/{i}/{side}", f"no such claim: {claim_id}")

    _check_bindings(run, world, report)

    denominator = _object(world, "denominator", report)
    # A wrong-shaped denominator is one finding (_object's), not that plus one
    # "declared ...=None" line per field below.
    denominator_readable = isinstance(world.get("denominator", {}), dict)
    # drivable_cells, not _cells: the denominator counts what the suite can be
    # scored against, while _cells stays wide because it resolves references. The
    # seal writes len() of this same function, which is what keeps the field an
    # identity rather than two spellings that can drift. The seal passes the same
    # run_output_types too. When the run records a pack whose types no checker
    # can read (_pack_types_unknown), whether an artifact cell is drivable is
    # not known, so a world model with an artifact binding is not held to a
    # count: check_pack names the cause.
    output_types = run_output_types(run)
    count_unknown = _pack_types_unknown(run) and bool(_artifact_capability_ids(world))
    if not _cells_walkable(world):
        # Only when `capabilities` itself is an array: a wrong-shaped one was
        # reported by _array above, and this would be the same defect twice.
        if isinstance(world.get("capabilities", []), list):
            report(
                "/capabilities",
                "a capability or one of its outcome classes has no usable id, so the "
                "capability x outcome-class cells could not be counted against "
                "denominator.capability_cells",
            )
    elif (
        denominator_readable
        and not count_unknown
        and denominator.get("capability_cells")
        != (actual_cells := len(drivable_cells(world, output_types=output_types)))
    ):
        # Still one finding, still exit 1, still against this file: when the sealed
        # number is exactly what the older any-`binding.tool` rule gives, the cause
        # is the rule moving under a sealed run, not a stage miscounting, and the
        # finding says so and names the fix (see narrowed_cells).
        cause = ""
        if sealed_before_narrowing(world, output_types=output_types):
            cause = (
                "; the declared number matches the older drivable rule, so this run was "
                "sealed before cells bound to a tool not listed in `services` stopped "
                f"counting as drivable -- {RESEAL_FIX}"
            )
        report(
            "/denominator/capability_cells",
            f"declared capability_cells={denominator.get('capability_cells')} but the world "
            f"model declares {actual_cells} drivable capability x outcome-class cells{cause}",
        )
    actual_goals = len(groups["goals"])
    if denominator_readable and denominator.get("goals") != actual_goals:
        report(
            "/denominator/goals",
            f"declared goals={denominator.get('goals')} but the world model declares "
            f"{actual_goals}",
        )
    return out


def _artifact_capability_ids(world: dict) -> set[str]:
    """-> the string ids of the world model's artifact-bound capabilities. It never raises."""
    return {
        cap["id"]
        for cap in dict_members(world.get("capabilities"))
        if isinstance(cap.get("id"), str) and binding_kind(cap) == "artifact"
    }


# Outcome kinds that are results of a tool call, so they are not for an
# artifact-bound capability: a file the target writes is not empty, missing or an
# error the way a tool's reply is.
_TOOL_OUTCOME_KINDS = ("empty", "not_found", "error")

# How a finding names a binding kind that is not `artifact`.
_NOT_ARTIFACT_BOUND = {
    "tool": "is bound to a tool",
    "system": "has a system binding",
    None: "has no binding of a known kind",
}


def _check_bindings(run: RunPaths, world: dict, report: Callable[[str, str], None]) -> None:
    """Each capability's outcome classes against its binding kind, and each
    artifact binding against the run's target pack.

    `exempt` is for an artifact-bound capability only, and `empty`, `not_found`
    and `error` are not for one. An artifact binding must name only output types
    of the run's pack: a type the pack does not have is a name nothing defines,
    and an input type is what the target reads, not what it writes.

    By the run's pack_state. With no pack (the manifest has no `pack` field,
    and the run has no 00-pack/), an artifact binding gets one finding that says
    so, and its types are not checked. With a pack that is not usable (a
    malformed record, a copy that is not what the record says or that nothing
    records, or a target that is not usable), no binding
    gets a finding: check_pack names the one cause against the manifest or
    00-pack/, and a finding here would blame the world model for it.
    Nothing reads the pack unless a capability is artifact-bound, so a tool-only
    run gives the same findings as before.

    Every read is guarded, for the reason check_world_model's guard block gives:
    layer 1 may not have run, and a malformed binding must give a finding or
    nothing, never a raise.
    """
    artifact_bound: list[tuple[int, dict]] = []
    for i, capability in enumerate(_as_list(world.get("capabilities"))):
        if not isinstance(capability, dict):
            continue
        kind = binding_kind(capability)
        if kind == "artifact":
            artifact_bound.append((i, capability))
        for k, outcome_class in enumerate(_as_list(capability.get("outcome_classes"))):
            if not isinstance(outcome_class, dict):
                continue
            oc_kind = outcome_class.get("kind")
            named = f"outcome class {outcome_class.get('id')} of capability {capability.get('id')}"
            if oc_kind == "exempt" and kind != "artifact":
                report(
                    f"/capabilities/{i}/outcome_classes/{k}",
                    f"{named} is exempt, but the capability {_NOT_ARTIFACT_BOUND[kind]}; "
                    "exempt is for an artifact-bound capability only, where an exception in "
                    "the rule applies, so the rule must not be applied",
                )
            elif oc_kind in _TOOL_OUTCOME_KINDS and kind == "artifact":
                report(
                    f"/capabilities/{i}/outcome_classes/{k}",
                    f"{named} is {oc_kind}, but the capability is bound to artifact types; "
                    f"{oc_kind} is a result of a tool call, and an artifact-bound capability's "
                    "outcome classes are success, underspecified and exempt",
                )
    if not artifact_bound:
        return

    state = pack_state(run)
    if state.status == PACK_UNUSABLE:
        # check_pack names the cause against the manifest or 00-pack/. The
        # bindings wait for a pack whose types can be read.
        return
    target = state.target
    for i, capability in artifact_bound:
        if target is None:
            report(
                f"/capabilities/{i}/binding",
                f"capability {capability.get('id')} is bound to artifact types, but the run "
                "has no target pack (the manifest has no pack field), so nothing says which "
                "artifact types the target writes",
            )
            continue
        outputs = pack.output_types(target)
        for j, name in enumerate(_as_list(capability["binding"].get("artifact_types"))):
            if not isinstance(name, str):
                continue
            if name not in target["artifact_types"]:
                report(
                    f"/capabilities/{i}/binding/artifact_types/{j}",
                    f"capability {capability.get('id')} is bound to artifact type {name!r}, "
                    "which the run's target pack does not have",
                )
            elif name not in outputs:
                report(
                    f"/capabilities/{i}/binding/artifact_types/{j}",
                    f"capability {capability.get('id')} is bound to artifact type {name!r}, "
                    "an input type of the run's target pack; a capability is bound to what "
                    "the target writes, which is its output types",
                )


# Which claim kinds each reconcile pass is accountable for. Every kind in
# claims-0.1.json's enum now has an owner among the passes below -- `tool` was
# the one that did not, and reconcile-services took it in the commit that added
# the pass -- so the partition is whole rather than pending. Nothing compares
# this table to the schema's enum, deliberately: a pass's own-kind number is well
# defined whether or not every kind has an owner, so a checker demanding total
# coverage would have had to invent an owner for a kind whose pass did not exist
# yet, and would demand one again of the next kind added ahead of its pass.
#
# What makes a per-pass number possible is the *partition* -- no kind having two
# owners -- and not one kind per pass: entities_part owns two and goals_part owns
# two, and both numbers are still per-pass because no other pass is accountable
# for those kinds. Measured on run-20260823-112746, per-kind citation ran
# capability 110/135 (the pass that read 23/23 files) and goal 2/38 (the pass
# that read 3/23), while the run's one aggregate utilisation figure was 33.6% --
# the average that hid both. reconcile-gaps owns no kind, and reconcile-subjects
# and reconcile-contradict need no accounting because check_subjects already
# makes the cover total.
PASS_OWN_KINDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("capabilities_part", ("capability",)),
    ("entities_part", ("entity", "invariant")),
    ("outcomes_part", ("outcome_class",)),
    ("goals_part", ("actor", "goal")),
    ("services_part", ("tool",)),
)


def check_input_dispositions(run: RunPaths) -> list[Finding]:
    """Each reconcile pass's accounting of the inputs it read, recomputed.

    A pass's read coverage of 01-claims/ was measured varying 3/23 to 23/23 across
    byte-identical dispatches, with claims in files it never opened cited at
    exactly 0/167 -- the read-coverage variance. Neither check layer could see it:
    a skimmed read produces a well-formed partial, and utilisation is a lagging
    aggregate that averages a diligent pass with a skimming one.

    So every number a row declares is recomputed here -- `own_kind_total` from
    the claims file, `cited` from the part's own citations -- which makes a wrong
    number a finding rather than making a right one evidence of a read.
    `own_kind_total` is **recomputable, not unforgeable**: it is legitimately zero
    wherever the input holds no claim of `own_kinds`, the finding message below
    states the recomputed count back to the pass inside its own dispatch, and a
    mechanical count over `01-claims/` yields it without reading a claim.
    `docs/design/limitations.md` records that leak beside the `rb-reconcile-gaps`
    entry, with what this accounting does deliver instead.

    What this deliberately does *not* report: a row whose own_kind_total is
    positive and whose cited is zero. Such a row already carries a required note,
    so the drop is on the record and belongs to the human at gate 1. Making it a
    finding would fail a repair round that cannot repair anything, and would put
    a coverage judgment behind an exit code -- the threshold
    check_claim_utilisation refuses for a reason its own docstring measures.
    """
    manifest = _load_object(run.manifest)
    if manifest is None:
        return []
    declared = [
        entry["artifact_id"]
        for entry in dict_members(manifest.get("inputs"))
        if isinstance(entry.get("artifact_id"), str)
    ]
    by_artifact = _claims_by_artifact(run)

    out: list[Finding] = []
    for attribute, own_kinds in PASS_OWN_KINDS:
        path = getattr(run, attribute)
        part = _load(path)
        if not isinstance(part, dict):
            # An absent or unreadable partial is reconcile.seal's finding and
            # layer 1's; reporting it again here would double-count one defect
            # and name a second artifact for it.
            #
            # `isinstance` rather than `is None`, and the difference is reachable:
            # `_load` returns whatever the document holds, so a partial that is a
            # list or a string reached `part.get` and raised AttributeError out of
            # layer 2 -- measured, `["nope"]` in each of the four partials that
            # then existed. For `01-entities.json` and `01-goals.json` this is the
            # *only* layer-2 reader, so nothing older raised first and the guard
            # closes the whole instance for them rather than moving it.
            # `01-services.json` was the third such case and the deepest of them
            # when the guard was written, since reconcile-seal did not read it then
            # either; it now has readers on every side -- `synthesise-interfaces`
            # refuses a non-dict one by name (interfaces.synthesise), the seal
            # refuses one through its own read door, and `check_services` below
            # guards the same read the same way -- so the guard here no longer
            # closes that instance alone. It stays because this checker still runs
            # first and must not raise past any of them.
            # `01-capabilities.json` and `01-outcomes.json` still raise out of
            # `check_outcomes`, which runs earlier in check_all and is not this
            # branch's read. A non-dict document is the same class as an
            # unreadable one -- layer 1 rejects it, and every partial's schema is
            # `"type": "object"` -- so it takes the same branch rather than a
            # finding of its own.
            continue

        # `path=path` binds the loop variable deliberately: ruff's B023 fires
        # otherwise, and it would be a real bug -- every finding in the run would
        # be reported against the last partial this loop reached.
        def report(pointer: str, message: str, path: Path = path) -> None:
            out.append(Finding(path, "refs", pointer, message))

        rows = dict_members(part.get("inputs_seen"))
        cited_ids = set(_claim_refs_in(part))
        seen: set[str] = set()

        for i, row in enumerate(rows):
            artifact_id = row.get("artifact_id")
            if not isinstance(artifact_id, str):
                continue
            seen.add(artifact_id)
            if artifact_id not in declared:
                report(
                    f"/inputs_seen/{i}/artifact_id",
                    f"no such input: {artifact_id}; the accounting must be over "
                    "manifest.inputs, and a row for an artifact the manifest does not "
                    "name is a row about nothing",
                )
                continue
            # A claims file that is absent or unreadable contributes no claims, so
            # this counts 0 for it and reports only the count disagreement it
            # genuinely sees against the partial.
            #
            # An *unreadable* claims file is check_readable's finding, by name. An
            # *absent* one is deliberately nobody's: check_manifest checks the
            # claims-to-manifest direction only, because "a registered input with
            # no claims file yet is the normal state during the extract fan-out",
            # and this checker must not become the place it is reported for the
            # same reason -- the reconcile partials do not exist during that
            # fan-out, so a row's disagreement is the only signal here, and it is
            # a true one: a row declaring counts for a file that is gone is wrong
            # whatever became of the file. Inferring the absence *from* the
            # disagreement is what this must not do. check-refs over an unreadable
            # claims directory once produced four fabricated `no such claim`
            # findings against a correct world model, and naming the wrong
            # artifact is what sends the orchestrator's one bounded repair at a
            # file that is fine.
            own = [
                claim
                for claim in by_artifact.get(artifact_id, [])
                if claim.get("kind") in own_kinds
            ]
            actual_cited = sum(1 for claim in own if claim.get("id") in cited_ids)
            if row.get("own_kind_total") != len(own):
                report(
                    f"/inputs_seen/{i}/own_kind_total",
                    f"declared own_kind_total={row.get('own_kind_total')} for "
                    f"{artifact_id} but 01-claims/ holds {len(own)} claim(s) of "
                    f"{', '.join(own_kinds)}",
                )
            if row.get("cited") != actual_cited:
                report(
                    f"/inputs_seen/{i}/cited",
                    f"declared cited={row.get('cited')} for {artifact_id} but this "
                    f"artifact's claims appear {actual_cited} time(s) in this part",
                )
            # Only this clause is guarded on the reads being integers, and that
            # asymmetry is the point: the two comparisons above are `!=` against a
            # recomputed int, which a string or a None fails cleanly and reports,
            # so a malformed row still produces findings rather than falling
            # silent. Addition does not fail cleanly. Measured on a real toy run,
            # `"cited": "2"` in 01-outcomes.json raised `TypeError: can only
            # concatenate str (not "int") to str` out of this line; cli.py turns
            # that into exit 1 with one generic `[internal]` finding, so every
            # other real finding in the run is lost -- the specificity failure
            # check_world_model's guard block above records the same measurement
            # for. check_all has no ordering guarantee that layer 1 rejected the
            # document first (_as_list's docstring states the rule), and
            # check_verdicts' declared-vs-found comparison guards both sides this
            # same way.
            #
            # One behaviour change comes with the guard, and it is deliberate: a
            # row *missing* `dropped` outright now fails the isinstance and this
            # clause does not fire, where the `.get(key, 0)` default it replaced
            # read the absence as 0 and could report the arithmetic. The two
            # comparisons above are untouched and still report. Layer 1 owns the
            # absence -- `dropped` is required and `"type": "integer"` in
            # inputs-seen-0.1.json -- and a property a deterministic gate already
            # enforces belongs to that gate, not to a second reading of it here
            # that would report the same defect against a different pointer.
            counts = [row.get(key) for key in ("cited", "dropped", "own_kind_total")]
            if all(isinstance(value, int) for value in counts) and (
                counts[0] + counts[1] != counts[2]
            ):
                report(
                    f"/inputs_seen/{i}",
                    f"cited + dropped does not equal own_kind_total for {artifact_id}",
                )

        for artifact_id in [a for a in declared if a not in seen]:
            report(
                "/inputs_seen",
                f"no row for input {artifact_id}; the accounting must be total over "
                "manifest.inputs, or a pass that never opened a claims file is "
                "indistinguishable from one that opened it and cited nothing",
            )
    return out


def _stored_input_paths(run: RunPaths) -> dict[str, Path]:
    """artifact_id -> the registered copy of that input under 00-inputs/.

    The same resolution check_inputs performs -- manifest entry, `stored_as`,
    paths.input_file -- and it has to stay the same one: a payload compared
    against some other reading of the input would answer a question nobody asked.

    `stored_as` is asked is_safe_segment first for the reason check_inputs asks
    it: paths.input_file raises UnsafeSegment, which cli.py maps to exit 2, and a
    bad value in a stage's output is a repairable defect that must arrive as a
    finding instead. Here it owes silence rather than a second finding -- it is
    reported already, against the manifest it lives in.
    """
    manifest = _load(run.manifest)
    if not isinstance(manifest, dict):
        return {}
    out: dict[str, Path] = {}
    for entry in dict_members(manifest.get("inputs")):
        artifact_id = _str_or_none(entry.get("artifact_id"))
        stored_as = _str_or_none(entry.get("stored_as"))
        if artifact_id is None or stored_as is None or not is_safe_segment(stored_as):
            continue
        path = run.input_file(stored_as)
        # Too long a name is check_inputs' finding too; reading it would raise.
        if not _name_too_long(path):
            out[artifact_id] = path
    return out


def _payload_findings(
    claim_id: str,
    claim: dict,
    claims_file: Path | None,
    claim_index: int,
    stored: dict[str, Path],
) -> list[Finding]:
    """One `schema_claim`'s payload against the input region its evidence names.

    This is what makes a prompt's byte-for-byte transcription of an input schema
    falsifiable. Synthesis does not read 00-inputs/ -- the stage that reads inputs
    is extract -- so the payload reaches the OpenAPI document through a claim or
    not at all, and nothing else in the pipeline can tell a transcribed schema
    from an invented one.

    Structural identity, not support. Whether a claim *supports* an element is
    semantic and layer 2 is forbidden to invent a mechanical check for it; whether
    a payload equals the document region its own locator names is decidable, and
    is exactly the class layer 2 exists for. Decoded values, never bytes: the
    payload and the input are each parsed first, so a reformatted schema whose
    parsed value is unchanged is not a fidelity defect and must not read as one.

    Everything that is merely *not comparable* returns nothing, because a
    structural non-comparison is not evidence of a defect:

    - no payload -- interfaces.synthesise refuses a `schema_claim` carrying none,
      by name and against the services part, so a second report here would name a
      second artifact for one defect;
    - an input this checker cannot resolve to a path, or whose registered copy is
      absent, not UTF-8 or not JSON: check_manifest, check_inputs and
      check_readable each own one of those, and a markdown input reaches the last
      of them every time a prose claim is named as a schema claim;
    - a locator that is not a JSON pointer. Locators come in three shapes across
      this project's corpora, and only the first is comparable:
      `#/tools/0/input_schema`, a bare pointer into a JSON input;
      `#operator-notes`, a markdown heading anchor for prose; and
      `api.json#/tools/0`, the URI-with-path form tests/builders.py carries.
      claims-0.1.json constrains `locator` to a non-empty string and nothing
      further, so layer 1 admits all three and any fourth. resolve_pointer
      *raises* on the last two rather than returning UNSET, and an exception
      escaping here is exit 1 with one `[internal]` finding naming the run root --
      the class cli.py's catch-all and findings.py exist to prevent.

    A pointer that resolves to *nothing* is a finding, and deliberately so: a
    fabricated payload behind a fabricated locator is precisely what silence there
    would let through, and that is the property this check exists to observe.

    A pointer that resolves to a JSON *string* is the one further abstention, and
    unlike the three above it is about the resolved value rather than the locator's
    shape. `payload` is `{"type": "object"}` in claims-0.1.json, so a string target
    makes the comparison below unequal by construction and the finding a certain
    false positive. See the guard for the measurement that found it.
    """
    payload = claim.get("payload")
    if not isinstance(payload, dict) or claims_file is None:
        return []
    evidence = _as_list(claim.get("evidence"))
    first = evidence[0] if evidence and isinstance(evidence[0], dict) else None
    if first is None:
        # minItems 1 of evidence objects is layer 1's requirement; a claim with
        # neither names no region for this to read.
        return []
    artifact_id = _str_or_none(first.get("artifact_id"))
    locator = _str_or_none(first.get("locator"))
    if artifact_id is None or locator is None:
        return []
    document_path = stored.get(artifact_id)
    if document_path is None:
        return []
    document = _load(document_path)
    if document is None:
        return []
    pointer = locator[1:] if locator.startswith("#") else locator
    if not pointer.startswith("/"):
        return []
    value = resolve_pointer(document, pointer)
    if value is UNSET:
        return [
            Finding(
                claims_file,
                "refs",
                f"/claims/{claim_index}/evidence/0/locator",
                f"{claim_id} records locator {locator} in {artifact_id}, which resolves to "
                f"nothing in {document_path.name}, so the payload every simulator of this "
                "tool is built from cannot be checked against the input it claims to copy",
            )
        ]
    if isinstance(value, str):
        # A pointer that lands on a JSON *string* is not comparable, and reporting
        # drift for it is a guaranteed false positive: claims-0.1.json declares
        # `payload` as `{"type": "object"}`, so layer 1 has already rejected any
        # payload that could equal a string, and the `!=` below can therefore only
        # ever fire. Measured on run-20260830-101018, an MLflow trace corpus: every
        # one of twelve rb-extract dispatches found the target's tool declarations
        # stored inside JSON-*encoded string* attributes, so no pointer over the
        # document reaches a schema object at all. One of the twelve pointed its
        # locator at the enclosing attribute -- an honest pointer, a verbatim
        # payload -- and this comparison called it drift that "makes the synthesised
        # interface describe a tool the target does not have". That accuses the
        # claims file of a defect it does not have, which is the "a 1 must name the
        # right artifact" rule read from the other side.
        #
        # Abstaining loses no real check for the reason above, and it is deliberately
        # narrower than the fix it stands in for: teaching resolve_pointer to decode a
        # string target and keep descending would make these payloads genuinely
        # checkable. That is a capability rather than a workaround -- MLflow traces
        # are a real input kind -- and docs/design/limitations.md carries the ruling
        # that parked it.
        return []
    if value != payload:
        return [
            Finding(
                claims_file,
                "refs",
                f"/claims/{claim_index}/payload",
                f"{claim_id}'s payload is not what {document_path.name} holds at {locator}; "
                "the tool's input schema has to be transcribed verbatim, and a payload that "
                "has drifted from it makes the synthesised interface describe a tool the "
                "target does not have",
            )
        ]
    return []


def check_services(run: RunPaths) -> list[Finding]:
    """The tool grouping in 01-services.json, against the claims it cites.

    Six clauses, reported in the order below so a repair reads resolution before
    the grouping the resolution feeds: every id in a tool's `claims` resolves to a
    `tool` claim, every `schema_claim` is one of its own tool's ids, no two
    services share a tool claim and no two share an id, no tool name is declared
    twice anywhere in the part, every tool name survives the harness's
    sanitisation unchanged, and every `schema_claim`'s payload equals the input
    region its evidence names.

    A tool claim in two services is two simulators serving one tool name, which is
    one database the agent under test sees two conflicting views of. Two services
    with one id is the same hazard arriving by a different route, and it is worth
    its own clause because of where the alternative surfaces: before T-129
    `interfaces.synthesise` accepted the part and wrote one document, last grouping
    wins, and check_interfaces then reported both directions of the difference
    against `01-interfaces/<id>.json` -- a 1 naming a derived file that is
    byte-for-byte what synthesis wrote, for a defect living in the part. Synthesis
    now refuses such a part, using the same rule (interfaces.duplicate_service_ids)
    and wording; this clause still has to hold for a part hand-corrected at gate 1
    after synthesis ran. services-part-0.1.json carries no uniqueness constraint.

    The orphan side of the partition is deliberately absent; see the comment on
    the clause itself.

    Silent on an absent or non-dict part, and silent on the whole run when any
    claims file is unreadable: see the guards inline. Nothing here reports a
    defect in an *input* to itself -- check_readable, check_manifest and
    check_inputs each own one of those, and check-refs over an unreadable
    01-claims/ once produced four fabricated `no such claim` findings against a
    correct world model.
    """
    part = _load(run.services_part)
    if not isinstance(part, dict):
        # Absent is the ordinary state before reconcile-services. isinstance
        # rather than `is None` for the reason check_input_dispositions guards the
        # same read that way: `null` and a list are legitimate JSON that reach
        # `.get` and raise AttributeError out of layer 2.
        return []

    # Every claims file has to be whole before one id is resolved. A file that is
    # unreadable, not an object, or an object with no `claims` array leaves the
    # index short of the claims it should have held, so each "no such claim" below
    # would be a guess against a part that may be perfectly correct -- the
    # fabricated-finding class this module has paid for once. This says nothing at
    # all instead: check_readable names the first shape and layer 1 the other two,
    # `claims` being required in claims-0.1.json. The third is worth its own
    # clause because it is neither of the first two and measurably reachable --
    # `{"schema_version": "0.1"}` in place of a claims file made this checker
    # report `no claim in 01-claims/ has id clm-api-010` against a correct
    # services part, and takes _claim_index down a KeyError.
    #
    # An empty or absent 01-claims/ takes the same branch: a services part with
    # nothing to resolve against means extract has not run, which is
    # validate_stage's finding.
    #
    # Two reads of each claims file, deliberately. _claims_by_artifact already
    # carries the member guards this checker needs and skips a broken file
    # silently, so the alternative is a third walker of 01-claims/ restating those
    # guards -- and check_inputs re-hashing every registered input on every call
    # is the cost precedent for a re-read here.
    claim_files = list_json(run.claims_dir)
    if not claim_files or any(
        not isinstance(document, dict) or not isinstance(document.get("claims"), list)
        for document in (_load(path) for path in claim_files)
    ):
        return []

    # Claim id -> the record, the file it came from, and its index in that file.
    # From _claims_by_artifact rather than _claim_index: that index carries only
    # defining *paths*, which is neither the `kind` clause 1 needs nor the
    # `payload` clause 5 does, and it reaches `payload["claims"]` and `claim["id"]`
    # unguarded besides -- so a claims file that is a dict with no `claims` key
    # raises KeyError out of it, a third shape check_readable cannot see.
    claims: dict[str, dict] = {}
    defined_in: dict[str, tuple[Path | None, int]] = {}
    for artifact_id, records in _claims_by_artifact(run).items():
        # A declared artifact_id that is not a safe segment cannot be turned into
        # a path to name in a finding, and the disagreement between the declared
        # id and the filename is check_manifest's. The claims stay in the index
        # either way: dropping them would make every service citing one look as
        # though it cited nothing, which is the fabricated-finding class again.
        # Two files declaring one artifact_id is check_manifest's finding too, and
        # is the one case where the index below is that of the merged list rather
        # than of the file.
        path = run.claims(artifact_id) if is_safe_segment(artifact_id) else None
        for index, claim in enumerate(records):
            claim_id = _str_or_none(claim.get("id"))
            if claim_id is None or claim_id in claims:
                # A duplicate id is check_manifest's finding, and it reports every
                # definition; keeping the first is enough to resolve against here
                # and adds no second report of the same defect.
                continue
            claims[claim_id] = claim
            defined_in[claim_id] = (path, index)

    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(run.services_part, "refs", pointer, message))

    # Clauses 3, 4 and 5 are collected during the one walk and emitted after it,
    # so each arrives as a group rather than interleaved per tool. Clauses 1 and 2
    # emit inline, because a tool's own resolution findings belong beside each
    # other -- so the order is *by clause from 3 onwards*, and across tools a tool
    # B clause-1 finding can still follow a tool A clause-2 one. What the grouping
    # buys is that a repair reads every unresolvable id before the grouping and
    # payload consequences of those ids.
    references: dict[str, list[str]] = {}
    names: list[tuple[str, Any]] = []
    schema_claims: list[str] = []

    for i, service in enumerate(_as_list(part.get("services"))):
        if not isinstance(service, dict):
            # Layer 1 rejects it and interfaces.synthesise refuses it by name;
            # a third report would name a third pointer for one defect.
            continue
        service_id = _str_or_none(service.get("id"))
        # The label a partition finding names. A service with no usable id is
        # synthesise's finding, so this falls back to the pointer rather than
        # reporting the id again.
        label = service_id if service_id is not None else f"/services/{i}"
        cited_here: set[str] = set()
        for j, tool in enumerate(_as_list(service.get("tools"))):
            if not isinstance(tool, dict):
                continue
            pointer = f"/services/{i}/tools/{j}"
            declared = _as_list(tool.get("claims"))
            own_ids = {c for c in declared if isinstance(c, str)}
            for k, claim_id in enumerate(declared):
                if not isinstance(claim_id, str):
                    # Layer 1 owns a non-string id, and a set built from unguarded
                    # members raises TypeError: unhashable type instead.
                    continue
                cited_here.add(claim_id)
                claim = claims.get(claim_id)
                if claim is None:
                    report(
                        f"{pointer}/claims/{k}",
                        f"no claim in 01-claims/ has id {claim_id}, so this tool cites nothing "
                        "a simulator could be built from",
                    )
                elif claim.get("kind") != "tool":
                    report(
                        f"{pointer}/claims/{k}",
                        f"{claim_id} is a {claim.get('kind')!r} claim, not a tool claim: it "
                        "records no tool contract for this service to preserve",
                    )
            schema_claim = tool.get("schema_claim")
            if isinstance(schema_claim, str):
                if schema_claim not in own_ids:
                    report(
                        f"{pointer}/schema_claim",
                        f"{schema_claim} is not among this tool's own claims, so the request "
                        "body it names has no recorded evidence of belonging to this tool",
                    )
                schema_claims.append(schema_claim)
            names.append((f"{pointer}/name", tool.get("name")))
        for claim_id in sorted(cited_here):
            # Once per service, not once per citation: two tools of one service
            # sharing a schema claim are one simulator with one database, which is
            # not the hazard the duplicate clause reports.
            references.setdefault(claim_id, []).append(label)

    for first, service_id in duplicate_service_id_pairs(part):
        # Named here and *only* here: run.interface() derives one path from the id,
        # so two services with one id collapse onto one file. Synthesis writes
        # nothing for such a part, so a document at that path can only be left
        # from synthesising the earlier grouping, before a hand edit at gate 1
        # added the repeat; reporting the difference against it would be a 1
        # naming a file with no defect in it.
        # check_interfaces skips these services for that reason, so this is the one
        # line a repair can act on. Ids differing only in case count as one id:
        # on a case-insensitive filesystem they are one file too.
        report("/services", duplicate_service_id_message(service_id, first))

    # The duplicate side of the claim-level partition only. The orphan side -- a `tool` claim
    # no service references -- is deliberately NOT reported here, because
    # check_input_dispositions already enforces it by identity: PASS_OWN_KINDS
    # binds services_part to ("tool",), that checker recomputes `own_kind_total`
    # from 01-claims/ and `cited` from the part's own citations rather than
    # trusting either, and reports both disagreements plus
    # `cited + dropped != own_kind_total`. So on a run where it is clean, the
    # number of unreferenced tool claims per input already equals the declared
    # `dropped` -- and inputs-seen-0.1.json requires a `note` on any row with
    # `dropped >= 1`, which makes the reason a layer-1 property. A property a
    # deterministic gate already enforces belongs to that gate, not to a second
    # reading of it here against a different pointer; reporting it twice would
    # also make a documented drop permanently dirty, a 1 no re-dispatch can clear.
    #
    # The asymmetry is why the duplicate side stays. It has no counterpart in that
    # accounting at all: `cited` counts a claim referenced *at all*, so a claim in
    # two services counts once and the arithmetic still balances. And the two
    # counters coincide only because every citation in the services part sits
    # inside a service's tool -- a field carrying claim ids somewhere else in the
    # part would silently pull them apart, and that is the change that would owe
    # this clause's orphan half back.
    #
    # The residual case neither side covers: a tool claim in a claims file whose
    # `artifact_id` the manifest does not register has no accounting row to be
    # counted in. That is check_manifest's finding, plus the `no row for input`
    # clause beside the arithmetic.
    for claim_id, claim in sorted(claims.items()):
        if claim.get("kind") != "tool":
            continue
        where = references.get(claim_id, [])
        if len(set(where)) > 1:
            report(
                "/services",
                f"{claim_id} is referenced by more than one service ({', '.join(where)}): two "
                "simulators serving one tool name give the agent two conflicting views of one "
                "database",
            )

    # A tool name declared twice, within one service or across two. The claim
    # clause above cannot see it: a second service whose tool is also
    # `query_tickets`, citing a *copied* claim under its own id, passed every gate
    # while two documents both served `operationId: query_tickets` -- two
    # simulators answering one name. Within one service it was quieter still:
    # interfaces._document keys `paths` by `/<name>`, so the second schema
    # overwrote the first, and check_interfaces compares names as sets, so it saw
    # nothing. One finding per repeat, at the repeat's own pointer and naming the
    # first, so a repair knows both places. Exact comparison, because
    # rb-reconcile-services copies names exactly; and string names only, since a
    # non-string one is the sanitisation clause's below.
    # The walk is interfaces.repeated_tool_names, shared with synthesise so the
    # two commands report the same repeats at the same pointers.
    for pointer, name, first in repeated_tool_names(part):
        report(
            pointer,
            f"tool name {name!r} is already declared at {first}: one name "
            "the agent calls would be served by two simulators or two input schemas, "
            "and only one of them can answer it",
        )

    for pointer, name in names:
        if not isinstance(name, str) or not TOOL_NAME.match(name):
            # Checked here as well as in interfaces.synthesise, and not
            # redundantly: a document hand-corrected at gate 1 reaches check-refs
            # without passing through synthesis again, so the property has to hold
            # at check time and not only at write time. TOOL_NAME is imported from
            # the module that owns it rather than restated -- a second copy of the
            # pattern is exactly the drift its one home exists to prevent, and it
            # is already one restatement away from the harness's own rule.
            report(
                pointer,
                f"tool name {name!r} would not survive the harness's sanitisation unchanged, "
                "so the agent would call a name the simulator does not serve",
            )

    stored = _stored_input_paths(run)
    # set, because `schema_claims` is appended per tool: two tools of one service
    # naming one drifted schema claim produced two byte-identical findings -- same
    # artifact, same pointer, same message -- which is two stdout lines for one
    # defect and one of them a repair cannot act on separately. sorted, so the
    # emission order is the claim id's rather than the walk's.
    for claim_id in sorted(set(schema_claims)):
        claim = claims.get(claim_id)
        if claim is None:
            # Already reported above, through the tool's own `claims` array.
            continue
        path, index = defined_in[claim_id]
        out.extend(_payload_findings(claim_id, claim, path, index, stored))
    return out


def _operation_ids(document: dict) -> set[str]:
    """Every `operationId` a document declares, across every path and method.

    A walk rather than the fixed `/paths/<tool>/post` this project's synthesis
    writes. The check below exists for a document a human corrected at gate 1, and
    reading only `post` would report an operation moved to another method as
    missing -- a finding naming a defect that is not the one there. A non-string
    operationId is skipped and then surfaces as a tool name with no operation,
    which names the same file either way.
    """
    found: set[str] = set()
    paths = document.get("paths")
    if not isinstance(paths, dict):
        return found
    for item in paths.values():
        if not isinstance(item, dict):
            continue
        for operation in item.values():
            if isinstance(operation, dict):
                name = _str_or_none(operation.get("operationId"))
                if name is not None:
                    found.add(name)
    return found


def check_interfaces(run: RunPaths) -> list[Finding]:
    """One synthesised document per service, each preserving its tool names.

    Three clauses: a service with no document, a document no service asked for,
    and a document whose set of `operationId`s differs from its service's set of
    tool names -- the difference named in both directions, because a rename is two
    defects and a human shown one half would rename the wrong side back.

    Silent about a service whose id another service also declares. Those collapse
    onto one document. Synthesis writes nothing for a part with a repeated id, so
    that document can only be left from synthesising the earlier grouping, before
    a hand edit at gate 1 added the repeat. Every clause here would report the
    collapse against a file that is byte-for-byte what synthesis wrote from that
    grouping, for a defect living in the part -- and check_services names that
    defect once, where a repair can act on it. The path is still counted as
    expected, or the document they share would come back as one no service asked
    for.

    The third is the check the rest of the lab design rests on. `operationId` is
    what the harness turns back into an MCP tool name, so the substitution the
    whole measurement depends on is invisible to the agent's reasoning only if the
    name it calls is the name the simulator serves.

    Returns nothing until 01-interfaces/ exists, for the reason check_verdicts
    returns nothing until 05-verdicts/ does: before synthesis has run there is no
    document to be missing, and reporting one per service would make
    reconcile-services' own check-refs gate exit 1 on a correct run, spending the
    orchestrator's single repair attempt re-dispatching a pass whose output was
    never the problem. interfaces.synthesise mkdirs the directory even for a run
    whose target declares no tool, so its existence is what distinguishes
    "synthesis has not run" from "synthesis ran and wrote nothing". Once it
    exists every missing document is reported: synthesis is all-or-nothing, so
    there is no partially-written window to tolerate -- the guard is `is_dir()`,
    not a count.
    """
    if not run.interfaces_dir.is_dir():
        return []
    part = _load(run.services_part)
    if not isinstance(part, dict):
        # With no readable grouping there is no expectation to hold the directory
        # to; an absent part is validate_stage's finding and an unreadable one is
        # check_readable's.
        return []

    missing: list[Finding] = []
    mismatched: list[Finding] = []
    expected: set[Path] = set()
    duplicated = duplicate_service_ids(part)
    for i, service in enumerate(_as_list(part.get("services"))):
        if not isinstance(service, dict):
            continue
        service_id = _str_or_none(service.get("id"))
        if service_id is None or not is_safe_segment(service_id):
            # An id that cannot be a filename is interfaces.synthesise's finding
            # against the part, and there is no path to expect for it.
            continue
        path = run.interface(service_id)
        expected.add(path)
        if service_id in duplicated:
            continue
        if _name_too_long(path) or not path.is_file():
            missing.append(
                Finding(
                    run.services_part,
                    "refs",
                    f"/services/{i}/id",
                    f"service {service_id} has no synthesised document at {path}: nothing "
                    "downstream can stand a simulator up for it",
                )
            )
            continue
        document = _load(path)
        if not isinstance(document, dict):
            # Present but unreadable, or parsing to something other than an
            # object. check_readable names the first and layer 1 the second;
            # reporting a *missing* document for it would send the repair at the
            # grouping instead of at the file that will not parse.
            continue
        declared = {
            name
            for name in (
                _str_or_none(tool.get("name")) for tool in dict_members(service.get("tools"))
            )
            if name is not None
        }
        served = _operation_ids(document)
        for name in sorted(declared - served):
            mismatched.append(
                Finding(
                    path,
                    "refs",
                    "/paths",
                    f"service {service_id} declares tool {name!r} and this document serves no "
                    "operation with that operationId, so the agent would call a name the "
                    "simulator does not answer",
                )
            )
        for name in sorted(served - declared):
            mismatched.append(
                Finding(
                    path,
                    "refs",
                    "/paths",
                    f"this document serves operationId {name!r}, which is not a tool of "
                    f"service {service_id}: the simulator would answer a name the agent under "
                    "test was never given",
                )
            )

    extra = [
        Finding(
            path,
            "refs",
            "",
            f"no service in 01-services.json is named {path.stem}, so this document describes "
            "a simulator nothing asked for; synthesis owns this directory and removes what a "
            "superseded grouping left behind",
        )
        for path in list_json(run.interfaces_dir)
        if path not in expected
    ]
    return missing + extra + mismatched


def claim_utilisation_findings(run: RunPaths) -> list[tuple[str, Finding]]:
    """An input whose claims the world model cites *none* of, as (subject, finding).

    The mirror of check_world_model's claim check, which reports a world model
    citing an id that does not exist; this reports a claims file no world model
    cites. Same pair, opposite directions -- the shape the parked-decisions record
    already has four rows of.

    Zero, not a percentage. Measured on run-20260812-130056: 130 of 287 claims
    were uncited and almost all of those drops were correct, so a threshold would
    have failed a run whose rb-reconcile was behaving. Zero is indefensible under
    every reading -- a human registered that input through intake, so either
    rb-extract produced nothing usable from it or the reconcile passes ignored a
    whole artifact.

    Two causes are named above and both are real defects. There is a third this
    check cannot distinguish from them: rb-extract produced good claims and every
    reconcile pass correctly declined them, because the artifact is outside the
    target's domain. Measured on a tau2-airline run where all seven passes dropped
    two admitted harness files, each recording its reason. That case is not
    repairable here -- the finding names 01-world-model.json, which no dispatchable
    stage declares in `writes` -- so a human waives it and the finding keeps
    printing without holding the gate open.

    The subject travels beside the finding rather than being recoverable from its
    message. `rubrica waive` needs to match a subject exactly, and a substring
    match over the message is wrong in a way that is easy to miss: an artifact id
    that is a prefix of another ("orphan" against "orphan2") would waive the wrong
    one. Parsing an id back out of prose is the text keying this design rejects.
    """
    out: list[tuple[str, Finding]] = []
    # Read once rather than per artifact: this raises on a malformed waivers.json,
    # and doing it before the loop means a corrupt human record surfaces as one
    # exit 2 rather than as a partial list of findings.
    waived = waived_subjects(run, "claim-utilisation")
    for entry in claim_utilisation(run)["artifacts"]:
        # `entry["total"]` guards a claims file with zero claims -- exactly the first
        # of the two causes named above ("rb-extract produced nothing usable"), which
        # `rb-extract` is explicitly allowed to produce for an input with nothing to
        # extract. Exempting it is not a hole: the report above still shows the
        # artifact at 0/0, so a human at gate 1 still sees it, it just is not a finding.
        if entry["total"] and entry["cited"] == 0:
            out.append(
                (
                    entry["artifact_id"],
                    Finding(
                        run.world_model,
                        "refs",
                        "/",
                        f"no world-model element cites any claim from "
                        f"{entry['artifact_id']} ({entry['total']} claims)",
                        # The third cause above: rb-extract produced good claims and
                        # every reconcile pass correctly declined them as out of the
                        # target's domain. That is not a defect, and the finding names
                        # an artifact no dispatchable stage owns, so no repair can
                        # clear it. A human rules on it with `rubrica waive`.
                        waived=entry["artifact_id"] in waived,
                    ),
                )
            )
    return out


def check_claim_utilisation(run: RunPaths) -> list[Finding]:
    """The findings alone, for check_all and every caller that has no subject to key on."""
    return [finding for _, finding in claim_utilisation_findings(run)]


# check name -> the accessor that yields its (subject, finding) pairs. Kept here
# rather than in waivers.py because that module must not import refs (refs imports
# it), and asserted equal to waivers.WAIVABLE_CHECKS by a test: the comment above
# validate.CONFIG_KINDS records what letting two such sets drift cost last time.
WAIVABLE_FINDING_SOURCES: dict[str, Callable[[RunPaths], list[tuple[str, Finding]]]] = {
    "claim-utilisation": claim_utilisation_findings,
}


# Exactly the two statuses scenarios-0.1.json's enum carries that OPEN_STATUSES
# does not, spelled out rather than derived as a complement: a status this module
# has never seen (a hand-edit, a schema that grew) must not be silently counted
# as discarded, which `not in OPEN_STATUSES` would do.
_DISCARDED_STATUSES = frozenset({"duplicate", "rejected"})


def _batch_plan_findings(
    path: Path,
    plan: dict,
    round_n: int,
    cells: set[tuple[str, str]] | None,
    goal_ids: set[str] | None,
) -> list[Finding]:
    """One round's batch plan, checked.

    Split out of check_batches so the per-round `report` closure does not capture
    a loop variable, and so every finding is anchored on this round's own file.
    """
    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(path, "refs", pointer, message))

    declared_round = plan.get("round")
    if declared_round != round_n:
        report(
            "/round",
            f"declares round {declared_round!r} but is the plan for round {round_n}; the round "
            "in the filename is the one the parts beside it were dispatched for",
        )

    # Both factors of the projection, and both guarded against a bool: `True` is
    # an `int` in Python, so a bare isinstance would multiply by it and report a
    # projection of 0 as if the plan had declared one.
    per_scenario = plan.get("bytes_per_scenario")
    have_per_scenario = isinstance(per_scenario, int) and not isinstance(per_scenario, bool)
    cap = plan.get("cap_bytes")
    have_cap = isinstance(cap, int) and not isinstance(cap, bool)

    # ref -> every batch id that claimed it, one entry per occurrence. A list
    # rather than a set for the reason _claim_index keeps one: the same ref twice
    # in ONE batch costs a second dispatched write exactly as it does across two,
    # and a set would hide it.
    owners: dict[str, list[str]] = {}
    batch_ids: list[str] = []
    for i, batch in enumerate(_array(plan, "batches", report)):
        if not isinstance(batch, dict):
            continue
        bid = _str_or_none(batch.get("id"))
        if bid is not None:
            batch_ids.append(bid)
        # A batch with no usable id is still checked for its own arithmetic --
        # the missing id is layer 1's finding -- so the message falls back to the
        # pointer rather than printing `None` as if that were the batch's name.
        label = f"batch {bid}" if bid is not None else f"the batch at /batches/{i}"
        refs = _as_list(batch.get("hole_refs"))
        projected = batch.get("projected_bytes")
        if have_per_scenario:
            expected = len(refs) * per_scenario
            if projected != expected:
                report(
                    f"/batches/{i}/projected_bytes",
                    f"{label} declares projected_bytes={projected!r} but {len(refs)} hole_refs "
                    f"at bytes_per_scenario={per_scenario} is {expected}",
                )
        if (
            have_cap
            and isinstance(projected, int)
            and not isinstance(projected, bool)
            and projected > cap
        ):
            # Anchored on hole_refs, not on projected_bytes, and the split is the
            # repair: a batch over budget holds too many holes, where a drifted
            # projection holds the wrong number. Two findings sharing one pointer
            # would leave a test unable to tell which one fired.
            report(
                f"/batches/{i}/hole_refs",
                f"{label} projects {projected} bytes, over the cap_bytes={cap} budget it was "
                "packed against, so one member's output would not fit the harness",
            )
        for j, ref in enumerate(refs):
            pointer = f"/batches/{i}/hole_refs/{j}"
            if not isinstance(ref, str):
                report(pointer, f"hole reference is not a string: {ref!r}")
                continue
            if bid is not None:
                owners.setdefault(ref, []).append(bid)
            try:
                kind, parts = parse_hole_ref(ref)
            except ValueError as exc:
                report(pointer, str(exc))
                continue
            # Resolved only when a world model was readable. An absent one is not
            # this checker's finding -- validate_stage owns that -- and an
            # unreadable one is check_readable's, which check_all short-circuits
            # on before reaching here.
            if kind == "cell" and cells is not None and parts not in cells:
                report(pointer, f"hole reference names no real cell: {ref}")
            if kind == "goal" and goal_ids is not None and parts[0] not in goal_ids:
                report(pointer, f"hole reference names no real goal: {ref}")

    for dupe in _dupes(batch_ids):
        report(
            "/batches",
            f"duplicate batch id {dupe!r}; a batch id is a part filename "
            "(02-scenarios/round-N/<id>.json), so two batches sharing one share a part",
        )

    for ref in sorted(owners):
        holders = owners[ref]
        distinct = sorted(set(holders))
        if len(distinct) > 1:
            report(
                "/batches",
                f"hole ref {ref!r} is assigned to {_and_join(distinct)}; this is a partition, "
                "not a covering, so two members proposing against one hole is a guaranteed "
                "duplicate that score then has to fold",
            )
        elif len(holders) > 1:
            report(
                "/batches",
                f"hole ref {ref!r} appears {len(holders)} times in batch {distinct[0]}, so that "
                "batch spends two of its own slots on one hole",
            )
    return out


def check_batches(run: RunPaths) -> list[Finding]:
    """Every round's batch plan: its arithmetic, its budget, and its hole refs.

    Walks `run.batches_rounds()` rather than one file, and anchors every finding
    on the round's own `02-batches/round-N.json`, so a defect in round 2's
    partition never names round 1's plan.

    An absent 02-batches/ is not a finding: a run that has not reached propose has
    no plan to check, and reporting one there would spend the orchestrator's
    single repair attempt on a phantom. An *unreadable* plan is a finding naming
    that plan, never a silent skip -- a checker that returns nothing because it
    could not read its input is the `01-claims/` incident in the module docstring
    wearing a checker's clothes.

    Nothing here is semantic. Whether the partition is a *good* one -- whether
    these holes belong together in one dispatch -- is not a question layer 2 can
    ask; whether each ref resolves and each projection recomputes is.
    """
    rounds = run.batches_rounds()
    if not rounds:
        return []
    world = _load(run.world_model)
    # None (no cell check) rather than a raise when the capabilities cannot be
    # walked; check_world_model reports that shape against the world model.
    cells = _cells(world) if _cells_walkable(world) else None
    goal_ids = (
        {g["id"] for g in dict_members(world.get("goals")) if "id" in g and _hashable(g["id"])}
        if isinstance(world, dict)
        else None
    )
    out: list[Finding] = []
    for round_n in rounds:
        path = run.batches(round_n)
        try:
            plan = read_json(path)
        except ArtifactError as exc:
            out.append(Finding(path, "refs", "", str(exc)))
            continue
        if not isinstance(plan, dict):
            out.append(Finding(path, "refs", "", "batch plan is not a JSON object"))
            continue
        out.extend(_batch_plan_findings(path, plan, round_n, cells, goal_ids))
    return out


def _scenario_part_findings(
    path: Path, batch_id: str, round_n: int, owners: dict[str, str]
) -> list[Finding]:
    """One propose part, checked against the batch it was dispatched with.

    Split out of check_scenario_parts for the reason _batch_plan_findings is: the
    `report` closure must not capture a loop variable, and every finding here
    belongs on this part rather than on 02-scenarios.json, which no member wrote.
    """
    try:
        part = read_json(path)
    except ArtifactError as exc:
        return [Finding(path, "refs", "", str(exc))]
    if not isinstance(part, dict):
        return [Finding(path, "refs", "", "propose part is not a JSON object")]
    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(path, "refs", pointer, message))

    # The field against the filename, for the reason check_contradiction_parts
    # compares subject_id against its own stem: the filename is the batch the
    # member was dispatched with, the field is the batch it believed it was
    # working on, and a mismatch means one member wrote a sibling's slice. No
    # schema can see it, because both documents are individually valid.
    field = _str_or_none(part.get("batch_id"))
    if field is not None and field != batch_id:
        report("/batch_id", f"declares batch_id {field!r} but is the part for {batch_id!r}")
    declared_round = part.get("round")
    if declared_round != round_n:
        report(
            "/round",
            f"declares round {declared_round!r} but sits in round {round_n}'s part directory",
        )

    for i, scenario in enumerate(_array(part, "scenarios", report)):
        if not isinstance(scenario, dict):
            continue
        sid = _str_or_none(scenario.get("id"))
        named = sid if sid is not None else f"the scenario at /scenarios/{i}"
        # `provenance.hole_refs` and nothing else, because that is where the member
        # DECLARES which holes it wrote this scenario to close (rb-propose Method
        # step 9), and scenarios-0.1.json requires it with minItems 1. It is the
        # faithful analogue of the triage precedent: a dispositions part names a
        # `candidate_id` and the seal refuses one outside the slice it rules on,
        # because the candidate IS that fan-out's work unit. Here the work unit is
        # a hole.
        #
        # `goal_id` and `capability_refs` are the ids a scenario NAMES, which is a
        # different thing from the holes it TARGETS, and resolving them here was
        # measured unsatisfiable rather than merely wrong (Ruling R21). A scenario
        # closing one cell still has to carry a `goal_id` -- required, drawn from
        # the world model's frozen list -- and that goal is not a hole assignment
        # at all. `partition` chunks a sorted ref list and `cell:` sorts before
        # `goal:`, so a cell-only batch is the normal shape: on a real
        # write_batches partition of 20 cells and 2 goals (first batch = 17 cells,
        # second = 3 cells + 2 goals), resolving those two fields reported 19 of 22
        # CORRECT scenarios -- the first batch's 17 cell scenarios for naming the
        # goal the second owns, and the second's 2 goal scenarios for naming the
        # cell the first owns. Positionally rather than by id because the ids that
        # run actually carried were b01/b02, before the round term was added to
        # them; restating them in today's spelling would attribute the measurement
        # to a partition nobody ran. The same parts
        # against `provenance.hole_refs` report none.
        #
        # This stays a reference check, in layer 2's remit: does this ref name a
        # hole this batch was given. Whether the scenario actually CLOSES it is
        # semantic and nothing here judges it.
        provenance = scenario.get("provenance")
        declared = _as_list(provenance.get("hole_refs")) if isinstance(provenance, dict) else []
        for j, ref in enumerate(declared):
            pointer = f"/scenarios/{i}/provenance/hole_refs/{j}"
            if not isinstance(ref, str):
                report(pointer, f"hole reference is not a string: {ref!r}")
                continue
            owner = owners.get(ref)
            if owner is None:
                # A different defect from naming the wrong batch, and it needs its
                # own message: no member at all was dispatched to close this hole,
                # so the scenario is either closing something the round did not
                # consider closable or naming a hole that does not exist.
                report(
                    pointer,
                    f"scenario {named} targets {ref}, which round {round_n} assigns to no batch "
                    f"at all, so no member -- {batch_id} included -- was dispatched to close it",
                )
            elif owner != batch_id:
                report(
                    pointer,
                    f"scenario {named} targets {ref}, which round {round_n} assigns to batch "
                    f"{owner}, not to {batch_id} that wrote this part; a member that wandered "
                    "into a sibling's holes writes a part byte-identical to one that did not, "
                    "so this is the only layer that can see it",
                )
    return out


def _scenario_round_findings(run: RunPaths, round_n: int) -> list[Finding]:
    """One round's part directory against that round's own batch plan."""
    out: list[Finding] = []
    round_dir = run.scenario_round_dir(round_n)
    # An unsafe stem cannot be a batch id, so it is not in scenario_part_batch_ids
    # and scenario_part() cannot be asked for it. Reported as an ordinary finding
    # for the reason check_contradiction_parts gives: an UnsafeSegment reaching
    # cli.py would become exit 2 and take every other finding in the run with it.
    for name in run.unsafe_scenario_part_names(round_n):
        out.append(
            Finding(
                round_dir,
                "refs",
                "",
                f"propose part {name!r} is not a usable batch id: a batch id must start with a "
                "letter or digit and contain only letters, digits, dots, dashes, and underscores",
            )
        )
    plan_path = run.batches(round_n)
    try:
        plan = read_json(plan_path)
    except ArtifactError as exc:
        out.append(
            Finding(
                plan_path,
                "refs",
                "",
                f"{exc}; round {round_n} has propose parts, so the plan they were dispatched "
                "from must be beside them -- without it no part can be checked against the "
                "batch that owns its holes",
            )
        )
        return out
    if not isinstance(plan, dict):
        out.append(Finding(plan_path, "refs", "", "batch plan is not a JSON object"))
        return out

    roster: set[str] = set()
    # First declarer wins: a ref in two batches is check_batches' finding, and
    # restating it here as an own-batch violation would report one plan defect
    # twice and send the repair at a part instead of at the partition.
    owners: dict[str, str] = {}
    for batch in dict_members(plan.get("batches")):
        bid = _str_or_none(batch.get("id"))
        if bid is None:
            continue
        roster.add(bid)
        for ref in _as_list(batch.get("hole_refs")):
            if isinstance(ref, str):
                owners.setdefault(ref, bid)

    on_disk = set(run.scenario_part_batch_ids(round_n))
    for bid in sorted(roster - on_disk):
        out.append(
            Finding(
                round_dir,
                "refs",
                "",
                f"batch {bid} of round {round_n} has no propose part on disk; every batch needs "
                "one, even one recording that its member could close nothing",
            )
        )
    for bid in sorted(on_disk - roster):
        out.append(
            Finding(
                run.scenario_part(round_n, bid),
                "refs",
                "",
                f"propose part for batch {bid}, which round {round_n}'s batch plan does not "
                "declare",
            )
        )
    for bid in sorted(on_disk):
        out.extend(_scenario_part_findings(run.scenario_part(round_n, bid), bid, round_n, owners))
    return out


def check_scenario_parts(run: RunPaths) -> list[Finding]:
    """One propose part per batch, and every scenario inside its own batch.

    **Meaningful only once every fan-out member has finished.** Every batch
    without a part is reported from the moment 02-scenarios/round-N/ exists, so
    mid-fan-out most of them are missing by construction -- exactly the caveat
    check_verdicts and check_contradiction_parts carry, and for the same reason.
    There is no stage-scoped check-refs: check_all runs every checker the run has
    inputs for.

    Each round's roster comes from that round's own `run.batches(round_n)`, never
    from one shared plan: a singleton overwritten by round 2 would have round 1's
    parts checked against round 2's assignment, reporting a missing batch for
    every correct part after the first and naming the wrong artifact while doing
    it.

    The own-batch clause is the one check here that overlaps no other layer. A
    member that proposed against a sibling's hole produces a part that satisfies
    scenarios-part-0.1.json, hashes like any other, and reads as ordinary output;
    only the plan beside it says whose hole that was. It mirrors
    check_disposition_parts' clause 2, "a disposition naming a candidate outside
    the slice its own part rules on", and it mirrors it in the field it reads as
    well as in the shape: that clause resolves the `candidate_id` a disposition
    names because the candidate is the triage fan-out's work unit, and this one
    resolves `provenance.hole_refs` because a hole is the propose fan-out's.
    """
    rounds = run.scenario_part_rounds()
    if not rounds:
        return []
    out: list[Finding] = []
    for round_n in rounds:
        out.extend(_scenario_round_findings(run, round_n))
    return out


def _score_part_findings(
    path: Path, round_n: int, status_of: dict[str, Any] | None
) -> list[Finding]:
    """One score part's rulings against the sealed scenario list."""
    try:
        part = read_json(path)
    except ArtifactError as exc:
        return [Finding(path, "refs", "", str(exc))]
    if not isinstance(part, dict):
        return [Finding(path, "refs", "", "score part is not a JSON object")]
    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(path, "refs", pointer, message))

    declared_round = part.get("round")
    if declared_round != round_n:
        report("/round", f"declares round {declared_round!r} but is the part for round {round_n}")
    for i, ruling in enumerate(_array(part, "rulings", report)):
        if not isinstance(ruling, dict):
            continue
        sid = _str_or_none(ruling.get("scenario_id"))
        if sid is None:
            continue
        if status_of is not None and sid not in status_of:
            report(
                f"/rulings/{i}/scenario_id",
                f"rules on {sid}, which 02-scenarios.json does not carry",
            )
        target = _str_or_none(ruling.get("duplicate_of"))
        if target is None:
            continue
        if target == sid:
            # Reported and then skipped: once a ruling folds a scenario onto
            # itself, its target's status says nothing further, and a second
            # finding on the same pointer would leave a test unable to tell which
            # clause fired.
            report(
                f"/rulings/{i}/duplicate_of",
                f"folds {sid} onto itself, so nothing survives the fold",
            )
            continue
        if status_of is None:
            continue
        if target not in status_of:
            report(
                f"/rulings/{i}/duplicate_of",
                f"folds {sid} onto {target}, which 02-scenarios.json does not carry",
            )
        elif _str_or_none(status_of.get(target)) in _DISCARDED_STATUSES:
            report(
                f"/rulings/{i}/duplicate_of",
                f"folds {sid} onto {target}, which is itself {status_of[target]} in the sealed "
                "document, so neither ships and every cell the two claimed is a hole again",
            )
    return out


def check_score_parts(run: RunPaths) -> list[Finding]:
    """Every round's score rulings against the sealed scenario list.

    Reads the *sealed* 02-scenarios.json rather than the propose parts, because
    that is the document a ruling has to resolve against and the one score-seal
    folds it into. A fold chain -- a ruling folding A onto B while B is itself
    `duplicate` or `rejected` -- leaves no shipped test for either scenario's
    cells, and nothing else reports it: check_scenarios asks only whether
    `duplicate_of` resolves, never what the target's own status is.

    A finding names the part, not 02-scenarios.json, because the part is what a
    re-dispatch of that round's rb-score can actually repair -- the sealed
    document is code output.

    Statuses are read as of the seal, which is what makes the fold-chain clause
    honest across rounds: a later round may overturn an earlier ruling
    (rb-score's Output sanctions exactly that), and if it rejects the scenario an
    earlier fold pointed at, the earlier fold is *now* a chain with no shipped
    test at its end. Reporting it is the point, not a false positive.

    Reports nothing until 03-score/ holds a round part, and reads the sealed
    document only if it is there: a score part is written after the propose seal,
    so an absent 02-scenarios.json means the run is in a state no ruling can be
    resolved against, which is validate_stage's finding rather than this one's.
    """
    rounds = run.score_part_rounds()
    if not rounds:
        return []
    sealed = _load(run.scenarios)
    status_of: dict[str, Any] | None = None
    if isinstance(sealed, dict):
        status_of = {
            s["id"]: s.get("status")
            for s in dict_members(sealed.get("scenarios"))
            if isinstance(s.get("id"), str)
        }
    out: list[Finding] = []
    for round_n in rounds:
        out.extend(_score_part_findings(run.score_part(round_n), round_n, status_of))
    return out


def _check_scenario_kinds(
    report: Callable[[str, str], None],
    world: dict,
    goals: dict[str, dict],
    i: int,
    scenario: dict,
) -> None:
    """Three rules for the scenario at /scenarios/<i>, each one finding.

    1. Every capability it names has the same binding kind, because the kind
       decides how the scenario is driven and what its hop depth counts. Only
       known kinds count as a second kind: a capability with no binding, or
       with a kind layer 1 rejects, is not one. But such a capability next to
       an artifact-bound one is a finding of this rule too: every capability an
       artifact scenario names must be artifact-bound, and a tool scenario
       names no artifact-bound capability, so the scenario is neither.
    2. An `exempt` cell is not next to a cell that is not exempt. A scenario is
       exempt only when every cell it names is exempt.
    3. Its hop unit (`scenario_hop_unit`) is its goal's (`goal_hop_unit`).
       rounds.goal_matrix counts a scenario only in a goal of its own unit, so
       without this a scenario would drop out of its goal's row with no finding.

    A capability, an outcome class or a goal that the world model does not
    declare already has its own finding in check_scenarios, so it adds nothing
    here: rules 1 and 2 skip such a cell, and rule 3 is not checked for a
    scenario that names a missing capability or goal. Rule 3 is not checked for
    a scenario that breaks rule 1 either, because its unit is not defined, so
    such a scenario has the one finding of rule 1. A run
    written before binding kinds existed has only tool bindings, no exempt class
    and no hop_unit, so every scenario and every goal counts tool calls and none
    of the three can fire.
    """
    sid = scenario.get("id")
    named = _named_capabilities(world, scenario)

    ids_by_kind: dict[str, list[str]] = {}
    for cap in named:
        kind = None if cap is None else binding_kind(cap)
        if kind is None:
            continue
        ids = ids_by_kind.setdefault(kind, [])
        if cap["id"] not in ids:
            ids.append(cap["id"])
    unbound: list[str] = []
    for cap in named:
        if cap is not None and binding_kind(cap) is None and cap["id"] not in unbound:
            unbound.append(cap["id"])
    artifact_and_unbound = "artifact" in ids_by_kind and bool(unbound)
    if len(ids_by_kind) > 1:
        kinds = [
            f"{kind} ({', '.join(ids_by_kind[kind])})"
            for kind in BINDING_KINDS
            if kind in ids_by_kind
        ]
        report(
            f"/scenarios/{i}/capability_refs",
            f"scenario {sid} names capabilities of more than one binding kind: "
            f"{_and_join(kinds)}; every capability a scenario names must have the same "
            "binding kind, because the kind decides how the scenario is driven and what its "
            "hop depth counts",
        )
    elif artifact_and_unbound:
        report(
            f"/scenarios/{i}/capability_refs",
            f"scenario {sid} names artifact-bound capability "
            f"{_and_join(ids_by_kind['artifact'])} and {_and_join(unbound)}, "
            f"which {'has' if len(unbound) == 1 else 'have'} no binding of a known kind; every "
            "capability an artifact scenario names must be artifact-bound, because the kind "
            "decides how the scenario is driven and what its hop depth counts",
        )

    exempt: list[str] = []
    not_exempt: list[str] = []
    for named_cell in _named_cells(world, scenario):
        if named_cell is None:
            continue
        cap, outcome_class = named_cell
        cell = cell_ref(cap["id"], outcome_class["id"])
        cells = exempt if outcome_class.get("kind") == "exempt" else not_exempt
        if cell not in cells:
            cells.append(cell)
    if exempt and not_exempt:
        report(
            f"/scenarios/{i}/capability_refs",
            f"scenario {sid} names exempt cells and cells that are not exempt (exempt: "
            f"{', '.join(exempt)}; not exempt: {', '.join(not_exempt)}); a scenario is exempt "
            "only when every cell it names is exempt, so it does not mix exempt with other "
            "outcome classes",
        )

    goal = goals.get(_str_or_none(scenario.get("goal_id")))
    if goal is None or None in named or len(ids_by_kind) > 1 or artifact_and_unbound:
        return
    unit = scenario_hop_unit(world, scenario)
    goal_unit = goal_hop_unit(goal)
    if unit != goal_unit:
        report(
            f"/scenarios/{i}/goal_id",
            f"the hop depth of scenario {sid} counts {unit} ({_HOP_UNIT_REASONS[unit]}), but "
            f"the hop depths of its goal {goal['id']} count {goal_unit}; a goal counts only the "
            "scenarios of its own hop unit, so this scenario does not count toward its goal",
        )


def check_scenarios(run: RunPaths) -> list[Finding]:
    """Scenario references into the world model, and internal consistency.

    The owner of 02-scenarios.json's `scenarios` shape in layer 2 (`_array`).
    Everything read from the world model is guarded rather than reported: a
    malformed world model is check_world_model's finding, and a world-model
    container that cannot be read here leaves the references into it unchecked
    rather than reported as dangling against a scenario list that may be right.
    """
    scenarios_doc = _load_object(run.scenarios)
    world = _load_object(run.world_model)
    if scenarios_doc is None or world is None:
        return []
    out: list[Finding] = []
    path = run.scenarios

    def report(pointer: str, message: str) -> None:
        out.append(Finding(path, "refs", pointer, message))

    # None for a world-model container this cannot read, which turns the check
    # that resolves against it off -- see the docstring.
    cells = _cells(world) if _cells_walkable(world) else None
    capability_ids = _ids_or_none(world.get("capabilities", []))
    goal_ids = _ids_or_none(world.get("goals", []))
    goals_by_id = {
        g["id"]: g for g in dict_members(world.get("goals")) if isinstance(g.get("id"), str)
    }
    actor_ids = _ids_or_none(world.get("actors", []))
    scenarios = _array(scenarios_doc, "scenarios", report)
    members = dict_members(scenarios)
    scenario_ids = {s.get("id") for s in members if _hashable(s.get("id"))}

    declared_version = scenarios_doc.get("denominator_version")
    denominator = world.get("denominator", {})
    world_version = denominator.get("version") if isinstance(denominator, dict) else None
    if declared_version != world_version:
        report(
            "/denominator_version",
            f"scenarios were proposed against denominator_version={declared_version} but the "
            f"world model is at {world_version}",
        )

    # By paths.segment_key, not exactly: a scenario id becomes a folder or file
    # name three times over, so a case-only repeat collides on macOS.
    for first, repeat in duplicate_id_pairs([s.get("id") for s in members]):
        if first == repeat:
            report("/scenarios", f"duplicate scenario id {first!r}")
        else:
            report("/scenarios", scenario_case_collision_message(first, repeat))

    for i, scenario in _objects(scenarios, "/scenarios", report):
        at = f"/scenarios/{i}"
        # The scalars other checkers compare or look up (check_limits, the score
        # and coverage checks): each skips a wrong-shaped one, so it is named here.
        _scalar(scenario, "round", report, at, "an integer")
        _scalar(scenario, "status", report, at, "a string")
        goal_id = scenario.get("goal_id")
        if goal_ids is not None and not _member(goal_id, goal_ids):
            report(f"/scenarios/{i}/goal_id", f"no such goal: {goal_id}")
        actor_id = scenario.get("actor_id")
        if actor_ids is not None and not _member(actor_id, actor_ids):
            report(f"/scenarios/{i}/actor_id", f"no such actor: {actor_id}")
        target = scenario.get("duplicate_of")
        if target is not None and not _member(target, scenario_ids):
            report(f"/scenarios/{i}/duplicate_of", f"no such scenario: {target}")
        capability_refs = _array(scenario, "capability_refs", report, at=at)
        for j, ref in _objects(capability_refs, f"{at}/capability_refs", report):
            capability_id = ref.get("capability_id")
            outcome_class_id = ref.get("outcome_class_id")
            if capability_ids is not None and not _member(capability_id, capability_ids):
                report(
                    f"/scenarios/{i}/capability_refs/{j}/capability_id",
                    f"no such capability: {capability_id}",
                )
            elif (
                cells is not None
                and capability_ids is not None
                and not _member((capability_id, outcome_class_id), cells)
            ):
                report(
                    f"/scenarios/{i}/capability_refs/{j}/outcome_class_id",
                    f"capability {capability_id} has no outcome class {outcome_class_id}",
                )
        _check_scenario_kinds(report, world, goals_by_id, i, scenario)
        provenance = _object(scenario, "provenance", report, at=at)
        # `round` is required, and check_limits compares it with max_rounds; an
        # absent one raised KeyError before T-250.
        if isinstance(scenario.get("provenance"), dict) and "round" not in provenance:
            report(f"{at}/provenance", "provenance has no round")
        _scalar(provenance, "round", report, f"{at}/provenance", "an integer")
        hole_refs = _array(provenance, "hole_refs", report, at=f"{at}/provenance")
        for j, ref in enumerate(hole_refs):
            pointer = f"/scenarios/{i}/provenance/hole_refs/{j}"
            try:
                kind, parts = parse_hole_ref(ref)
            except ValueError as exc:
                report(pointer, str(exc))
                continue
            if kind == "cell" and cells is not None and parts not in cells:
                report(pointer, f"hole reference names no real cell: {ref}")
            if kind == "goal" and goal_ids is not None and parts[0] not in goal_ids:
                report(pointer, f"hole reference names no real goal: {ref}")
    return out


def _check_matrix_arithmetic(
    report, pointer: str, covered_flags: list[bool], declared: dict
) -> None:
    """Covered/total/pct must agree with the rows they summarize.

    `pct` is converted rather than compared directly, because a schema-valid
    `number` can arrive as an int. The conversion is guarded: `float("half")`
    raises ValueError, and a coverage document carrying a non-numeric pct is a
    repairable score-stage defect, so it has to become an ordinary finding. Left
    unguarded it escaped to cli.py and was reported as exit 2 -- a misconfigured
    harness -- which is the one thing the exit-code contract forbids.
    """
    total = len(covered_flags)
    covered = sum(1 for flag in covered_flags if flag)
    if declared.get("total") != total:
        report(f"{pointer}/total", f"declared total={declared.get('total')} but found {total}")
    if declared.get("covered") != covered:
        report(
            f"{pointer}/covered",
            f"declared covered={declared.get('covered')} but {covered} rows are marked covered",
        )
    expected_pct = (covered / total) if total else 0.0
    declared_pct = declared.get("pct", -1)
    if isinstance(declared_pct, bool) or not isinstance(declared_pct, (int, float)):
        report(
            f"{pointer}/pct",
            f"declared pct={declared_pct!r} is not a number, so it cannot be checked against "
            f"covered/total, which is {expected_pct}",
        )
        return
    # JSON integers are unbounded, so a pct of 10**400 parses as an int that
    # float() cannot hold: OverflowError, which escaped as an [internal] line.
    # The value is not echoed: it is hundreds of digits, and past 4300 repr()
    # itself raises.
    try:
        declared_float = float(declared_pct)
    except OverflowError:
        report(
            f"{pointer}/pct",
            "declared pct is too large to be a number, so it is not a usable fraction; "
            f"covered/total is {expected_pct}",
        )
        return
    if abs(declared_float - expected_pct) > 1e-9:
        report(
            f"{pointer}/pct",
            f"declared pct={declared.get('pct')} but covered/total is {expected_pct}",
        )


def check_coverage(run: RunPaths) -> list[Finding]:
    """Coverage matrices against the world model and the scenario list.

    The owner of latest.json's top-level shape in layer 2: a wrong-shaped
    `capability_matrix`, `goal_matrix` or `holes` is one finding here (`_object`,
    `_array`), and a malformed row is skipped. The world model and the scenario
    list are read with guards and never reported on -- check_world_model and
    check_scenarios own those -- and a world-model container this cannot read
    turns off the check that resolves against it, since a cell or goal cannot be
    called invented against a list nobody could read (T-250).
    """
    coverage = _load_object(run.coverage_latest)
    world = _load_object(run.world_model)
    if coverage is None or world is None:
        return []
    out: list[Finding] = []
    path = run.coverage_latest

    def report(pointer: str, message: str) -> None:
        out.append(Finding(path, "refs", pointer, message))

    walkable = _cells_walkable(world)
    cells = _cells(world) if walkable else None
    goal_ids = _ids_or_none(world.get("goals", []))
    gap_ids = _ids_or_none(world.get("gaps", []))
    scenarios_doc = _load_object(run.scenarios) or {"scenarios": []}
    scenario_members = dict_members(scenarios_doc.get("scenarios", []))
    scenario_ids = {s["id"] for s in scenario_members if "id" in s and _hashable(s["id"])}
    live_ids = {
        s["id"]
        for s in scenario_members
        if "id" in s and _hashable(s["id"]) and _str_or_none(s.get("status")) in OPEN_STATUSES
    }

    def check_live_credit(pointer: str, label: str, ids: list[str]) -> None:
        """A row marked covered must be credited to a scenario that still counts.

        `covered` means an accepted scenario exercises the row. When challenge
        rejects that scenario, the reject path is "mark rejected in
        02, recompute coverage" -- because the cell is a hole again. Nothing
        enforced the recomputation: this function checked only that a cited
        scenario_id *existed*, so the post-rejection state with the recomputation
        skipped left both check-refs and `validate --stage score` green while
        latest.json still reported the cell covered by the scenario the adversary
        threw out as ambiguous. Coverage confidently wrong with no finding is the
        defect class this module exists to catch.

        `duplicate` counts as dead alongside `rejected`, which is why this reuses
        OPEN_STATUSES rather than naming one status: a folded scenario is never
        instantiated and never emitted (see JUDGED_STATUSES) and does not count
        against max_scenarios either, so no test ships for the row it claimed and
        the credit belongs to the scenario it was folded into. Both cases are
        repaired the same way, by recomputing.

        A row credited to a mix of live and dead scenarios stays covered: a live
        scenario still exercises it. Only a row whose every credit is dead has
        lost its coverage.
        """
        if ids and not ({i for i in ids if _hashable(i)} & live_ids):
            crediting = ", ".join(sorted(map(str, ids)))
            report(
                pointer,
                f"{label} is marked covered but every scenario crediting it "
                f"({crediting}) is rejected or a duplicate, so no accepted scenario "
                "exercises it; a rejection reopens the row, so the score stage must recompute "
                "coverage and justify the row as a hole",
            )

    denominator = world.get("denominator", {})
    world_version = denominator.get("version") if isinstance(denominator, dict) else None
    if coverage.get("denominator_version") != world_version:
        report(
            "/denominator_version",
            f"coverage was computed against denominator_version="
            f"{coverage.get('denominator_version')} but the world model is at {world_version}",
        )

    matrix = _object(coverage, "capability_matrix", report)
    raw_cells = _as_list(matrix.get("cells", []))
    # (index in the file, row) for each row whose two ids are strings: nothing
    # else can name a cell, and cell_ref and sorted below need strings. The index
    # is kept so a pointer still names the row's real position. Layer 1 names
    # the rows skipped here.
    indexed_cells = [
        (i, c)
        for i, c in enumerate(raw_cells)
        if isinstance(c, dict)
        and isinstance(c.get("capability_id"), str)
        and isinstance(c.get("outcome_class_id"), str)
    ]
    matrix_cells = [c for _, c in indexed_cells]
    seen = {(c["capability_id"], c["outcome_class_id"]) for c in matrix_cells}
    # drivable_cells here and `cells` (wide) for the hole refs below, which is the
    # whole point of the split. The matrix is the SCORED surface, so it enumerates
    # what a scenario could be driven on; a hole is an ACCOUNT of a cell, so its
    # ref only has to resolve. Compared against the wide set, a correctly narrowed
    # matrix reported one 'matrix omits cell' per undrivable cell -- 37 of them on
    # run-20260827-070444, every one of them fabricated.
    # With capabilities that cannot be walked (check_world_model's finding) both
    # directions are skipped: `seen` stands in for the drivable set.
    output_types = run_output_types(run)
    drivable = drivable_cells(world, output_types=output_types) if walkable else seen
    for missing in sorted(drivable - seen):
        report("/capability_matrix/cells", f"matrix omits cell {cell_ref(*missing)}")
    # `seen - drivable` rather than `seen - cells`: a matrix row on an undrivable
    # cell is now also wrong, because that cell belongs in the holes instead. This
    # tightens the invented-cell direction rather than loosening it.
    #
    # Two messages, not one, because they are two different defects and only one
    # of them is an invention. A declared-but-undrivable cell is one the human at
    # gate 2 will find sitting in 01-world-model.json, so telling them the matrix
    # "invents" it reads as the checker being wrong rather than the document --
    # 37 rows' worth on run-20260827-070444 before the matrix itself narrowed.
    # `cells` is the wide set, so membership in it is exactly the partition:
    # inside, the world model declares the cell and the matrix scored a row it
    # should have left to the holes; outside, no capability declares the pair.
    # On a run sealed before the drivable rule narrowed, every one of these rows
    # is the same cause, so each points at the one world-model finding that
    # explains it and names the fix, rather than repeating it ~100 times. Not
    # suppressed: each row is still wrong until the run is re-scored.
    old_seal = walkable and sealed_before_narrowing(world, output_types=output_types)
    narrowed = narrowed_cells(world, output_types=output_types) if old_seal else set()
    # With a pack whose types no checker can read (_pack_types_unknown), whether
    # an artifact cell is drivable is not known, so its row is not called
    # undrivable: check_pack names the cause.
    unknown = _artifact_capability_ids(world) if _pack_types_unknown(run) else set()
    for extra in sorted(seen - drivable):
        if cells is not None and extra in cells and extra[0] in unknown:
            continue
        if cells is not None and extra in cells:
            pointer_note = (
                " (sealed before the drivable rule narrowed; see the "
                "/denominator/capability_cells finding on 01-world-model.json)"
                if extra in narrowed
                else ""
            )
            report(
                "/capability_matrix/cells",
                f"matrix scores undrivable cell {cell_ref(*extra)}; it belongs in the holes"
                f"{pointer_note}",
            )
        else:
            report("/capability_matrix/cells", f"matrix invents cell {cell_ref(*extra)}")
    for i, cell in indexed_cells:
        for j, sid in enumerate(_as_list(cell.get("scenario_ids", []))):
            if not _member(sid, scenario_ids):
                report(f"/capability_matrix/cells/{i}/scenario_ids/{j}", f"no such scenario: {sid}")
        if cell.get("covered") and not cell.get("scenario_ids"):
            report(
                f"/capability_matrix/cells/{i}",
                f"cell {cell_ref(cell['capability_id'], cell['outcome_class_id'])} is marked "
                "covered but lists no scenarios",
            )
        elif cell.get("covered"):
            check_live_credit(
                f"/capability_matrix/cells/{i}",
                f"cell {cell_ref(cell['capability_id'], cell['outcome_class_id'])}",
                _as_list(cell.get("scenario_ids", [])),
            )
    # Every row in the file counts toward `total`, a malformed one as uncovered,
    # so the arithmetic is still over the document as written.
    _check_matrix_arithmetic(
        report,
        "/capability_matrix",
        [isinstance(c, dict) and bool(c.get("covered")) for c in raw_cells],
        matrix,
    )

    goal_matrix = _object(coverage, "goal_matrix", report)
    raw_rows = _as_list(goal_matrix.get("rows", []))
    # (index, row) for each row whose fields indexed below have the shapes they
    # are indexed as, the cell matrix's reason; the rest are layer 1's to name.
    indexed_rows = [
        (i, r)
        for i, r in enumerate(raw_rows)
        if isinstance(r, dict)
        and isinstance(r.get("goal_id"), str)
        and isinstance(r.get("scenario_ids"), list)
        and all(_hashable(sid) for sid in r["scenario_ids"])
        and isinstance(r.get("hop_depths_expected"), list)
        and isinstance(r.get("hop_depths_present"), list)
        and all(_is_number(d) for d in r["hop_depths_expected"] + r["hop_depths_present"])
        and "covered" in r
    ]
    rows = [r for _, r in indexed_rows]
    seen_goals = {r["goal_id"] for r in rows}
    if goal_ids is not None:
        for missing_goal in sorted(goal_ids - seen_goals, key=str):
            report("/goal_matrix/rows", f"matrix omits goal {missing_goal}")
        for invented_goal in sorted(seen_goals - goal_ids):
            report("/goal_matrix/rows", f"matrix invents goal {invented_goal}")

    goals_by_id = {
        g["id"]: g for g in dict_members(world.get("goals", [])) if "id" in g and _hashable(g["id"])
    }
    # The same guarded read as scenario_ids above, keeping each scenario whole:
    # its hop unit is read below.
    scenarios_by_id = {s["id"]: s for s in scenario_members if "id" in s and _hashable(s["id"])}
    for i, row in indexed_rows:
        goal = goals_by_id.get(row["goal_id"])
        # The row's scenarios in the goal's hop unit, which are the ones
        # rounds.goal_matrix counts. Both ask refs.scenario_hop_unit, so the two
        # cannot disagree. A scenario of the other unit is a finding on its place
        # in the row, and its depth is not counted below. In a run with only tool
        # bindings and no hop_unit, every scenario and every goal counts tool
        # calls, so this keeps every scenario.
        in_unit: list[dict] = []
        for j, sid in enumerate(row["scenario_ids"]):
            scenario = scenarios_by_id.get(sid)
            if scenario is None:
                report(f"/goal_matrix/rows/{i}/scenario_ids/{j}", f"no such scenario: {sid}")
                continue
            if goal is not None:
                unit = scenario_hop_unit(world, scenario)
                goal_unit = goal_hop_unit(goal)
                if unit != goal_unit:
                    report(
                        f"/goal_matrix/rows/{i}/scenario_ids/{j}",
                        f"goal {row['goal_id']} counts {goal_unit}, but the hop depth of "
                        f"scenario {sid} counts {unit}; a goal row counts only the scenarios "
                        "of the goal's own hop unit, so the score stage must recompute coverage",
                    )
                    continue
            in_unit.append(scenario)
        expected_depths: set[int] = set()
        declared_depths = goal.get("expected_hop_depths") if goal is not None else None
        if isinstance(declared_depths, list) and all(_is_number(d) for d in declared_depths):
            expected_depths = set(declared_depths)
            if set(row["hop_depths_expected"]) != expected_depths:
                report(
                    f"/goal_matrix/rows/{i}/hop_depths_expected",
                    f"row expects hop depths {sorted(row['hop_depths_expected'])} but the "
                    f"world model declares {sorted(expected_depths)} for {row['goal_id']}",
                )
        present = {
            scenario["hop_depth"]
            for scenario in in_unit
            if isinstance(scenario.get("hop_depth"), int)
        }
        if set(row["hop_depths_present"]) != present:
            report(
                f"/goal_matrix/rows/{i}/hop_depths_present",
                f"row reports hop depths {sorted(row['hop_depths_present'])} but its "
                f"scenarios have {sorted(present)}",
            )
        # A goal row is covered iff it has a *live* scenario and every expected
        # hop depth is present. A goal exercised at one depth when two are
        # expected is a partial row, and calling it covered is how a goal
        # denominator reaches 100% without testing the hard half of the goal. The
        # live-credit half is checked on both matrices, because both feed
        # _check_matrix_arithmetic and the hole reconciliation below: a one-sided
        # check would leave the goal denominator confidently wrong in exactly the
        # state the capability denominator now reports.
        if not row["scenario_ids"]:
            if row["covered"]:
                report(
                    f"/goal_matrix/rows/{i}/covered",
                    f"goal {row['goal_id']} is marked covered but lists no scenarios",
                )
        elif bool(row["covered"]) != (expected_depths <= present):
            report(
                f"/goal_matrix/rows/{i}/covered",
                f"goal {row['goal_id']} is marked covered={row['covered']} but its scenarios "
                f"reach hop depths {sorted(present)} against an expected {sorted(expected_depths)}",
            )
        if row["covered"]:
            check_live_credit(
                f"/goal_matrix/rows/{i}", f"goal {row['goal_id']}", row["scenario_ids"]
            )
    _check_matrix_arithmetic(
        report,
        "/goal_matrix",
        [isinstance(r, dict) and bool(r.get("covered")) for r in raw_rows],
        goal_matrix,
    )

    hole_refs: set[str] = set()
    for i, hole in _objects(_array(coverage, "holes", report), "/holes", report):
        try:
            kind, parts = parse_hole_ref(hole.get("ref"))
        except ValueError as exc:
            report(f"/holes/{i}/ref", str(exc))
            continue
        if kind == "cell" and cells is not None and parts not in cells:
            report(f"/holes/{i}/ref", f"hole names no real cell: {hole['ref']}")
        if kind == "goal" and goal_ids is not None and parts[0] not in goal_ids:
            report(f"/holes/{i}/ref", f"hole names no real goal: {hole['ref']}")
        hole_refs.add(hole["ref"])
        gap_id = hole.get("gap_id")
        if gap_id is not None and gap_ids is not None and not _member(gap_id, gap_ids):
            report(f"/holes/{i}/gap_id", f"no such gap: {gap_id}")

    # Every uncovered row must be justified, and no justified row may be
    # covered. Without both directions the hole vocabulary is decorative: a
    # report could show 60% and explain none of the missing 40%.
    uncovered = {
        cell_ref(c["capability_id"], c["outcome_class_id"])
        for c in matrix_cells
        if not c.get("covered")
    } | {goal_ref(r["goal_id"]) for r in rows if not r["covered"]}
    covered = {
        cell_ref(c["capability_id"], c["outcome_class_id"])
        for c in matrix_cells
        if c.get("covered")
    } | {goal_ref(r["goal_id"]) for r in rows if r["covered"]}
    for ref in sorted(uncovered - hole_refs):
        report("/holes", f"{ref} is uncovered but no hole justifies it")
    for ref in sorted(hole_refs & covered):
        report("/holes", f"hole {ref} names a row the matrix marks covered")
    return out


class _Unset:
    def __repr__(self) -> str:
        return "<unset>"


UNSET = _Unset()

# Declared field type -> the predicate a seed value must satisfy. `integer`
# excludes bool deliberately: bool is an int subclass in Python, and a seed
# writing `true` where an id belongs is a real defect, not a wide integer.
_TYPE_CHECKS: dict[str, Any] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


# The explicit [0-9] class is load-bearing: re's \d is Unicode-wide.
_ARRAY_INDEX = re.compile(r"0|[1-9][0-9]*")


def resolve_pointer(document: Any, pointer: str) -> Any:
    """Resolve an RFC 6901 JSON Pointer, returning UNSET if it does not exist.

    Written here rather than pulled from a library because the whole surface
    is fifteen lines and the reachability gate depends on its exact
    does-not-resolve semantics.
    """
    if pointer == "":
        return document
    if not pointer.startswith("/"):
        raise ValueError(f"not a JSON pointer: {pointer!r}")
    current = document
    for raw in pointer.split("/")[1:]:
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            if token not in current:
                return UNSET
            current = current[token]
        elif isinstance(current, list):
            # RFC 6901 allows an array index of "0" or [1-9][0-9]* in ASCII only,
            # and str.isdigit() is the wrong test both ways -- the trap paths.py's
            # _ROUND_PART comment measures. U+00B2 passes isdigit() and makes
            # int() raise a bare ValueError, which surfaced as an [internal]
            # check-refs finding against the run folder; "01" and U+0663 pass
            # both and silently resolved. Anything else is "does not resolve",
            # exactly like an out-of-range index, so the caller's own finding
            # names the claims file or instance that holds the pointer.
            #
            # The length test comes before int(): past 4300 digits int() raises
            # ValueError (Python's int-string limit), and a token with more digits
            # than len(current) has cannot be in range anyway (T-250).
            if (
                not _ARRAY_INDEX.fullmatch(token)
                or len(token) > len(str(len(current)))
                or int(token) >= len(current)
            ):
                return UNSET
            current = current[int(token)]
        else:
            return UNSET
    return current


def _is_empty(value: Any) -> bool:
    return value is UNSET or value is None or value in ("", [], {})


def _check_seed_conformance(report, world: dict, seed: dict) -> None:
    """Seed collections, fields, and types against the world model's entities.

    The rule for a tool scenario's seed. An artifact scenario's seed is held to
    the target pack's input types instead (_check_artifact_seed_conformance).
    """
    # Every read below is shape-guarded: seed.json is hand-editable at gate 3,
    # and a malformed member has to be a finding, not an exception that hides
    # every other finding in the run behind one [internal] line.
    entities = {
        name: e
        for e in dict_members(world.get("entities"))
        if (name := _str_or_none(e.get("collection"))) is not None
    }
    collections = seed.get("collections", {})
    if not isinstance(collections, dict):
        report("/collections", "collections is not an object")
        return
    for name in sorted(set(collections) - set(entities)):
        report(
            f"/collections/{name}",
            f"seed declares collection {name!r}, which no world-model entity declares",
        )
    for name, records in sorted(collections.items()):
        entity = entities.get(name)
        if entity is None:
            continue
        declared = {
            field_name: f.get("type")
            for f in dict_members(entity.get("fields"))
            if (field_name := _str_or_none(f.get("name"))) is not None
        }
        if not isinstance(records, list):
            report(f"/collections/{name}", f"collection {name!r} is not a list of records")
            continue
        for i, record in enumerate(records):
            pointer = f"/collections/{name}/{i}"
            if not isinstance(record, dict):
                report(pointer, "record is not an object")
                continue
            for missing in sorted(set(declared) - set(record)):
                report(pointer, f"record is missing declared field {missing!r}")
            for extra in sorted(set(record) - set(declared)):
                report(
                    pointer,
                    f"record carries undeclared field {extra!r}; a simulation backend will "
                    "drop or recompute it, so a label relying on it would break at run time",
                )
            for field, type_name in sorted(declared.items()):
                if field not in record:
                    continue
                check = _TYPE_CHECKS.get(type_name) if isinstance(type_name, str) else None
                if check is not None and not check(record[field]):
                    report(
                        f"{pointer}/{field}",
                        f"field {field!r} is declared {type_name} but holds {record[field]!r}",
                    )


def _check_artifact_seed_conformance(report, records: dict[str, dict], seed: Any) -> None:
    """Seed collections and fields against the input types of the run's target pack.

    `records` is pack.input_records of the run's target. The tool rule's checks
    of collections and fields, with these records in place of the world model's
    entities: a collection that no input type declares, a record without a
    required field, and a record with a field that is neither required nor
    optional. A missing optional field is not a finding. There is no type check,
    since an input type declares only the names of its fields.

    It never raises, so a seed that layer 1 would reject gives what it can. A
    wrong shape it reads gets the tool rule's finding, in the same words: a
    `collections` that is not an object, a collection that is not a list, and a
    record that is not an object. A seed that is not an object is
    _check_artifact_instance's finding.
    """
    if not isinstance(seed, dict):
        return
    collections = seed.get("collections", {})
    if not isinstance(collections, dict):
        report("/collections", "collections is not an object")
        return
    for name in sorted(set(collections) - set(records)):
        report(
            f"/collections/{name}",
            f"seed declares collection {name!r}, which no input type of the target pack declares",
        )
    for name, rows in sorted(collections.items()):
        fields = records.get(name)
        if fields is None:
            continue
        if not isinstance(rows, list):
            report(f"/collections/{name}", f"collection {name!r} is not a list of records")
            continue
        required = set(fields["required"])
        declared = required | set(fields["optional"])
        for i, record in enumerate(rows):
            pointer = f"/collections/{name}/{i}"
            if not isinstance(record, dict):
                report(pointer, "record is not an object")
                continue
            for missing in sorted(required - set(record)):
                report(pointer, f"record is missing required field {missing!r}")
            for extra in sorted(set(record) - declared):
                report(
                    pointer,
                    f"record carries undeclared field {extra!r}; the pack's input type for "
                    f"{name!r} neither requires nor allows it",
                )


def _artifact_instance_files(run: RunPaths, sid: str) -> tuple[Path, Path, Path]:
    """-> the files an artifact scenario's instance holds beside its seed."""
    return run.artifact_task(sid), run.reference_a(sid), run.reference_b(sid)


def _input_type_records(graph: Any, target: dict) -> list[tuple[str, str]]:
    """-> (pointer, message) for each record of a reference whose type is an input type.

    va.graph_problems accepts a record of any artifact type the target names,
    and an input type is one of them. But a reference is a plan the target could
    write, and the target writes only its output types, so check-refs reports
    the record itself. It never raises: a shape the verifier refuses is the
    verifier's finding.
    """
    outputs = pack.output_types(target)
    records = graph.get("records") if isinstance(graph, dict) else None
    found = []
    for i, record in enumerate(records if isinstance(records, list) else []):
        rtype = record.get("type") if isinstance(record, dict) else None
        if isinstance(rtype, str) and rtype in target["artifact_types"] and rtype not in outputs:
            found.append(
                (
                    f"/records/{i}/type",
                    f"record {record.get('id')!r} has type {rtype!r}, an input type of the "
                    "target pack; a reference is a plan the target writes, so its records "
                    f"have output types only ({', '.join(sorted(outputs))})",
                )
            )
    return found


# -- an artifact task's literals ---------------------------------------------------
# A literal is a value an assertion compares a record's field with. Each one must
# say where its value comes from, the seed or the target pack, so a task can never
# require a value that neither holds: a fact the agent could only guess.


@dataclass(frozen=True)
class _Literal:
    """One literal of an artifact task, where _literal_sites found it."""

    pointer: str  # JSON pointer into task.json
    rtype: str  # the selector's artifact type: its `type`, or the target's main_type
    field: str  # the field the literal sits under
    value: Any  # as written


# The keys of each assertion kind that hold a selector. va.PARAMETERS has every
# key a kind takes; `any_of` (every) and `of` (all_of) are read on their own.
_SELECTOR_KEYS: dict[str, tuple[str, ...]] = {
    "count": ("select",),
    "every": ("select",),
    "distinct_values": ("select",),
    "reach": ("from", "to"),
    "differ": ("a", "b"),
    "all_of": (),
}
# The selector parts that hold literals, each a map from a field to its values.
_LITERAL_PARTS = ("where", "not_where", "has", "lacks")


def _task_walk(task: dict, main_type: str) -> tuple[list[_Literal], list[tuple[str, dict]]]:
    """-> the task's literals, and its selectors as (pointer, selector), in document order.

    Only for a task that va.task_problems accepted: the walk trusts its shape.
    Every object is read in its key order, so when a selector's reached_by comes
    before its where, the literals of the reached_by come first, as in the file.
    """
    literals: list[_Literal] = []
    selectors: list[tuple[str, dict]] = []

    def site(parts: tuple, rtype: str, field: str, value: Any) -> None:
        literals.append(_Literal(_json_pointer(parts), rtype, field, value))

    def walk_selector(selector: dict, parts: tuple) -> None:
        selectors.append((_json_pointer(parts), selector))
        rtype = selector.get("type", main_type)
        for part, value in selector.items():
            if part == "reached_by":
                walk_selector(value["from"], (*parts, part, "from"))
            elif part in _LITERAL_PARTS:
                # A `where` or `not_where` value is a literal or a list of them.
                # A `has` or `lacks` value is always a list.
                for field, want in value.items():
                    if isinstance(want, list):
                        for k, element in enumerate(want):
                            site((*parts, part, field, k), rtype, field, element)
                    else:
                        site((*parts, part, field), rtype, field, want)

    def walk_assertion(assertion: dict, parts: tuple) -> None:
        for key, value in assertion.items():
            if key in _SELECTOR_KEYS[assertion["kind"]]:
                walk_selector(value, (*parts, key))
            elif key == "any_of":
                rtype = assertion["select"].get("type", main_type)
                for j, element in enumerate(value):
                    site((*parts, key, j), rtype, assertion["field"], element)
            elif key == "of":
                for j, part in enumerate(value):
                    walk_assertion(part, (*parts, key, j))

    for side, assertions in task.items():
        if side in ("required", "forbidden"):
            for i, assertion in enumerate(assertions):
                walk_assertion(assertion, (side, i))
    return literals, selectors


def _literal_sites(task: dict, main_type: str) -> list[_Literal]:
    """-> every literal of a task that va.task_problems accepted, in document order.

    The literals are, in every selector: each value of `where` and `not_where`
    (a literal, or each element of a list), and each element of `has` and
    `lacks`. The selectors are an assertion's `select`, reach's `from` and `to`,
    differ's `a` and `b`, and each `reached_by.from` inside any of them. Then
    each element of an `every` assertion's `any_of`, which is `field` on the
    type of its `select`. The parts of an `all_of` are read the same way. Counts
    and weights are never literals.
    """
    return _task_walk(task, main_type)[0]


def _resolve_in_collections(collections: Any, pointer: Any) -> tuple[bool, Any]:
    """-> (True, value) where the RFC 6901 `pointer` resolves in `collections`, else (False, None).

    The pointer starts inside the seed's `collections`, not at the seed's root,
    so "/areas/0/name" is collections["areas"][0]["name"]. A null resolves, so
    (True, None) is a null, and (False, None) is a pointer that does not
    resolve. A pointer that is not a string, or that is not "" and does not start
    with "/", does not resolve. It never raises, on any `collections`.

    The walk is resolve_pointer's, so a list index follows its one RFC 6901
    rule. resolve_pointer raises on a pointer that is not a string, or that is
    not "" and does not start with "/", so each is refused here first.
    """
    if not isinstance(pointer, str) or (pointer and not pointer.startswith("/")):
        return False, None
    value = resolve_pointer(collections, pointer)
    return (False, None) if value is UNSET else (True, value)


def _json(value: Any) -> str:
    """`value` as JSON, so a message shows true and null, not Python's True and None."""
    return json.dumps(value, ensure_ascii=False)


_GROUNDED_KEYS = ("value", "seed", "schema")
_GROUNDED_FORMS = (
    'a literal in an artifact task is {"value": ..., "seed": <a pointer into the '
    'seed\'s collections>} or {"value": ..., "schema": <the field it sits under>}'
)


def _grounding_problems(site: _Literal, seed: Any, target: dict) -> list[str]:
    """-> the problems that keep one literal from being grounded; [] when it is grounded.

    A literal is grounded when it is an object with `value`, a scalar, and
    exactly one of `seed` and `schema`, and no other key, and:

    - `seed`: the pointer resolves in the seed's `collections` to a scalar
      equal to `value` by va.same, so a seed's 1 does not ground true;
    - `schema`: it names the field the literal sits under, and `value` is one
      of the values that pack.allowed_values gives for that field on the
      literal's type (its enums, then its values), by va.same.

    A literal of the wrong shape gets one problem for each thing wrong with its
    shape, and its grounding is not checked. A grounding gets at most one.

    `seed` is the instance's seed.json as read, in any shape, or UNSET when it
    is missing or does not parse. With UNSET a seed literal's pointer is not
    checked, since layer 1 or check_readable reports the seed; a schema literal
    still is. It never raises.
    """
    literal = site.value
    named = f"literal {_json(literal)} for {site.rtype}.{site.field}"
    if not isinstance(literal, dict):
        return [f"{named} is not grounded: {_GROUNDED_FORMS}"]
    problems = []
    if "value" not in literal:
        problems.append(f'{named} has no "value"; {_GROUNDED_FORMS}')
    elif not _is_scalar(literal["value"]):
        problems.append(
            f"{named} has the value {_json(literal['value'])}, which is not a string, "
            "number, boolean or null"
        )
    extra = [key for key in literal if key not in _GROUNDED_KEYS]
    if extra:
        problems.append(
            f"{named} has the key{'s' if len(extra) > 1 else ''} "
            f"{', '.join(_json(key) for key in extra)}; a grounded literal holds only "
            '"value" and one of "seed" and "schema"'
        )
    if "seed" in literal and "schema" in literal:
        problems.append(
            f'{named} has both "seed" and "schema"; a grounded literal has exactly one of them'
        )
    elif "seed" not in literal and "schema" not in literal:
        problems.append(f'{named} has neither "seed" nor "schema"; {_GROUNDED_FORMS}')
    if problems:
        return problems

    # The shape is right, so a message names the value and not the whole object.
    value = literal["value"]
    named = f"literal {_json(value)} for {site.rtype}.{site.field}"
    if "seed" in literal:
        if seed is UNSET:
            return []
        pointer = literal["seed"]
        collections = seed.get("collections", UNSET) if isinstance(seed, dict) else UNSET
        resolved, held = (
            (False, None) if collections is UNSET else _resolve_in_collections(collections, pointer)
        )
        at = f"{named} is grounded at {_json(pointer)}"
        if not resolved:
            return [f"{at}, which does not resolve in the seed's collections"]
        if isinstance(held, (dict, list)):
            shape = "an object" if isinstance(held, dict) else "a list"
            return [f"{at}, which holds {shape}, not a scalar"]
        if not va.same(held, value):
            return [f"{at}, where the seed holds {_json(held)}, not {_json(value)}"]
        return []

    # A field name, not a grounded value, so plain equality: site.field is a
    # string, and nothing that is not a string names it.
    field = literal["schema"]
    if field != site.field:
        return [
            f"{named} names the schema field {_json(field)}, but it sits under "
            f"{_json(site.field)}; a schema literal names the field it sits under"
        ]
    allowed = pack.allowed_values(target, site.rtype, site.field)
    if not allowed:
        return [
            f"{named} is grounded in the schema, but the pack lists no values for "
            f"{site.rtype}.{site.field} (in its enums or its values)"
        ]
    if not any(va.same(value, option) for option in allowed):
        return [
            f"{named} is not one of the values {site.rtype}.{site.field} allows: {_json(allowed)}"
        ]
    return []


def _is_scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _seed_scalars(seed: Any) -> list:
    """-> every scalar in the seed's `collections`, at any depth; [] when it has none.

    Iterative rather than recursive, so a deeply nested seed cannot raise.
    """
    collections = seed.get("collections") if isinstance(seed, dict) else None
    found: list = []
    todo = [collections] if isinstance(collections, (dict, list)) else []
    while todo:
        node = todo.pop()
        for child in node.values() if isinstance(node, dict) else node:
            if isinstance(child, (dict, list)):
                todo.append(child)
            else:
                found.append(child)
    return found


def _artifact_task_problems(task: dict, seed: Any, target: dict) -> list[tuple[str, str]]:
    """-> (pointer, message) for check-refs' own rules on a task that the verifier accepted.

    Three rules, which the verifier does not apply:

    - a selector's `type` is an output type. The verifier accepts any artifact
      type of the target, but a task selects records that the target writes;
    - every literal is grounded (_grounding_problems);
    - each value of the task's `vocabulary` is a value the seed holds: it is
      equal by va.same to some scalar in the seed's collections, at any depth.
      The verifier unwraps a grounded literal there (va.literal), so this
      check compares the value that the verifier compares.

    `seed` is UNSET when seed.json is missing or does not parse. A seed whose
    `collections` is not an object is read as UNSET too. Then the seed literals
    and the vocabulary are not checked, since layer 1 or check_readable reports
    the seed, and each literal would otherwise get a second finding for it.
    """
    if not (isinstance(seed, dict) and isinstance(seed.get("collections"), dict)):
        seed = UNSET
    found: list[tuple[str, str]] = []
    literals, selectors = _task_walk(task, target["main_type"])
    outputs = pack.output_types(target)
    for pointer, selector in selectors:
        rtype = selector.get("type")
        if rtype is not None and rtype not in outputs:
            found.append(
                (
                    f"{pointer}/type",
                    f"selector type {_json(rtype)} is an input type of the target pack; a task "
                    "selects records that the target writes, so a selector's type is one of "
                    f"its output types ({', '.join(sorted(outputs))})",
                )
            )
    for site in literals:
        found += [(site.pointer, problem) for problem in _grounding_problems(site, seed, target)]
    if seed is UNSET:
        return found
    held = _seed_scalars(seed)
    for rtype, fields in task.get("vocabulary", {}).items():
        for field, values in fields.items():
            for i, value in enumerate(values):
                if not any(va.same(va.literal(value), scalar) for scalar in held):
                    found.append(
                        (
                            _json_pointer(("vocabulary", rtype, field, i)),
                            f"vocabulary value {_json(value)} for {rtype}.{field} does not "
                            "occur in the seed; a vocabulary value names a value that the "
                            "seed holds",
                        )
                    )
    return found


def _check_artifact_instance(
    out: list[Finding], run: RunPaths, sid: str, target: dict | None
) -> None:
    """An artifact scenario's instance: its file set, its seed, its task, its references.

    The file set is checked first and always: seed.json, task.json,
    reference_a.json and reference_b.json, and no expected.json. Then the seed's
    shape, also always: as for a tool instance, a missing seed is layer 1's
    finding, and one that is not a JSON object is a finding on it. Then the
    task's task_id, also always: it must be the scenario's id, and any other
    value, or none, is one finding at /task_id. The rest
    needs the run's target pack, so it is skipped when `target` is None:
    check_world_model reports a run with no pack, and check_pack (or
    check_readable) a run whose pack is not usable (pack_state). A file that is
    not parseable JSON is check_readable's finding, and is skipped here; one
    that cannot be read at all still raises, for cli.py's exit 2. One that
    parses but nests too deep for the checks to walk is one finding on it.

    A task that the verifier accepts is then held to check-refs' own rules
    (_artifact_task_problems): its selectors' types, its grounded literals and
    its vocabulary.
    """
    expected = run.expected(sid)
    if expected.exists():
        out.append(
            Finding(
                expected,
                "refs",
                "",
                f"scenario {sid} is artifact-bound, so its instance holds task.json, "
                "reference_a.json and reference_b.json beside its seed, not expected.json",
            )
        )
    present = []
    for path in _artifact_instance_files(run, sid):
        if path.is_file():
            present.append(path)
        else:
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"scenario {sid} is artifact-bound, but its instance has no {path.name}; "
                    "an artifact instance holds seed.json, task.json, reference_a.json and "
                    "reference_b.json",
                )
            )
    # A seed that is not an object gets the tool instance's finding, in its
    # words, and with or without a usable pack: its shape is not a pack type.
    # A `null` one is check_documents' finding (_null_documents).
    seed_path = run.seed(sid)
    seed = _read_file(seed_path)
    if seed is not UNSET and seed is not None and not isinstance(seed, dict):
        out.append(Finding(seed_path, "refs", "", f"{seed_path.name} is not a JSON object"))
    # The task's task_id is its scenario's id. The rule needs no pack, so it is
    # checked with or without a usable one. A task that is not an object is the
    # verifier's finding, and one that does not parse is check_readable's.
    task_path = run.artifact_task(sid)
    task = _read_file(task_path)
    if isinstance(task, dict) and task.get("task_id") != sid:
        out.append(Finding(task_path, "refs", "/task_id", _task_id_problem(task, sid)))
    if target is None:
        return

    if isinstance(seed, dict):

        def report(pointer: str, message: str) -> None:
            out.append(Finding(seed_path, "refs", pointer, message))

        _check_artifact_seed_conformance(report, pack.input_records(target), seed)
    for path in present:
        payload = task if path == task_path else _read_file(path)
        if payload is UNSET:
            continue
        # The verifier walks a selector's reached_by and a record's fields
        # recursively, and so does _task_walk, so a file json.loads still reads
        # (a list 3,000 deep, a reached_by 1,200 deep) can raise RecursionError.
        # It is one finding on that file, and the rest of the run is checked.
        try:
            if path == task_path:
                found = _artifact_task_findings(path, payload, seed, target)
            else:
                found = _reference_findings(path, payload, target)
        except RecursionError:
            found = [Finding(path, "refs", "", pack.too_deep(path.name))]
        out.extend(found)


def _task_id_problem(task: dict, sid: str) -> str:
    """-> the message for an artifact task whose task_id is not `sid`, its scenario's id."""
    rule = f"an artifact task's task_id is the id of its scenario, {sid}"
    if "task_id" not in task:
        return f"task.json has no task_id; {rule}"
    return f"task.json's task_id is {_value_words(task['task_id'])}; {rule}"


def _value_words(value: Any) -> str:
    """How a message shows a value read from a file: a string as JSON, else its shape.

    Only a string is shown in full. Any other value is named by its shape
    (_shape_name), so a value nested too deep to print raises nothing.
    """
    return _json(value) if isinstance(value, str) else _shape_name(value)


def _artifact_task_findings(path: Path, task: Any, seed: Any, target: dict) -> list[Finding]:
    """-> the findings on an artifact instance's task.json: the verifier's, then check-refs'."""
    problems = va.task_problems(task, target)
    if problems:
        # check-refs' own rules walk the task, so they wait for a task whose
        # shape the verifier accepts.
        return [Finding(path, "refs", "", p) for p in problems]
    return [
        Finding(path, "refs", pointer, message)
        for pointer, message in _artifact_task_problems(task, seed, target)
    ]


def _reference_findings(path: Path, graph: Any, target: dict) -> list[Finding]:
    """-> the findings on one reference: the verifier's, then the output-types rule."""
    return [Finding(path, "refs", "", p) for p in va.graph_problems(graph, target)] + [
        Finding(path, "refs", pointer, message)
        for pointer, message in _input_type_records(graph, target)
    ]


def _read_file(path: Path) -> Any:
    """-> the JSON at `path`, or UNSET when it is not a file or is not parseable JSON.

    UNSET rather than _load's None, so a file that holds JSON `null` still goes
    to the verifier, which refuses it by name. A path that is not a regular file
    is not opened, since reading a directory would raise. A file that cannot be
    read still raises, for cli.py's exit 2.
    """
    if not path.is_file():
        return UNSET
    try:
        return read_json(path)
    except ArtifactError:
        return UNSET


def _check_invariants(report_invariant, world: dict, seed: dict) -> None:
    collections = seed.get("collections", {})
    # A non-object collections is _check_seed_conformance's finding; evaluating
    # invariants over it would only raise.
    if not isinstance(collections, dict):
        return
    for entity in dict_members(world.get("entities")):
        for invariant in dict_members(entity.get("invariants")):
            machine = invariant.get("machine")
            # A directive evaluate cannot run is check_world_model's finding.
            if not machine or machine_problem(machine) is not None:
                continue
            try:
                violations = evaluate_invariant(machine, collections)
            except InvariantForm as exc:
                report_invariant("", f"invariant {invariant.get('id')}: {exc}")
                continue
            except RecursionError:
                # A backstop, not the fix (T-244): invariants._frozen walks with
                # its own stack, but a handler comparing or printing a seed value
                # nested deeper than the interpreter allows could still raise.
                # One finding against this seed lets check-refs report the rest,
                # where an escape was one [internal] line against the run root.
                report_invariant(
                    "",
                    f"invariant {invariant.get('id')}: a value it reads is nested too "
                    "deeply to evaluate",
                )
                continue
            for violation in violations:
                report_invariant("", f"invariant {invariant.get('id')}: {violation}")


def _check_reachability(
    report, world: dict, seed: dict, expected: dict, scenario_caps: set[str]
) -> None:
    """Every assertion is grounded in this scenario's own seed.

    Resolution happens against `seed` and nothing else, so an assertion can
    never reach another scenario's world.

    `scenario_caps` is the scenario's own declared capability_refs. A positive
    trajectory claim must stay inside it: coverage credits the scenario for the
    cells it declared, so an instance exercising a capability the scenario never
    claimed makes coverage confidently wrong. tool_not_called is exempt --
    forbidding a call to an unclaimed capability is exactly what the kind is for.
    """
    # expected.json is hand-editable at gate 3, so every field read below is
    # shape-guarded: a malformed one is a finding against expected.json, never
    # a KeyError/TypeError that turns the whole check-refs run into [internal].
    capability_ids = {
        cap_id
        for cap in dict_members(world.get("capabilities"))
        if (cap_id := _str_or_none(cap.get("id"))) is not None
    }
    assertions = expected.get("assertions")
    if not isinstance(assertions, list):
        report("/assertions", "assertions is not a list")
        assertions = []
    for i, assertion in enumerate(assertions):
        pointer = f"/assertions/{i}"
        if not isinstance(assertion, dict):
            report(pointer, "assertion is not an object")
            continue
        kind = assertion.get("kind")
        if kind in TRAJECTORY_KINDS:
            capability_id = assertion.get("capability_id")
            # An unhashable id would raise on set membership; it is no capability.
            if _str_or_none(capability_id) not in capability_ids:
                report(f"{pointer}/capability_id", f"no such capability: {capability_id}")
            elif kind == "tool_called" and capability_id not in scenario_caps:
                report(
                    f"{pointer}/capability_id",
                    f"asserts a call to {capability_id}, which the scenario does not claim in "
                    "capability_refs; coverage would credit cells this test does not exercise",
                )
            continue
        if kind not in DATA_KINDS:
            continue
        grounded_in = assertion.get("grounded_in")
        seed_pointer = grounded_in.get("seed_pointer") if isinstance(grounded_in, dict) else None
        if not isinstance(seed_pointer, str):
            report(
                f"{pointer}/grounded_in/seed_pointer",
                "seed_pointer is missing or not a string, so it cannot be resolved in this "
                "scenario's seed",
            )
            continue
        # resolve_pointer raises on a non-empty pointer without a leading "/";
        # that is this assertion's defect, so it is named here.
        if seed_pointer and not seed_pointer.startswith("/"):
            report(
                f"{pointer}/grounded_in/seed_pointer",
                f"seed_pointer {seed_pointer!r} is not a JSON pointer (no leading '/'), so it "
                "cannot be resolved in this scenario's seed",
            )
            continue
        resolved = resolve_pointer(seed, seed_pointer)
        if kind == "answer_excludes":
            if not _is_empty(resolved):
                report(
                    f"{pointer}/grounded_in/seed_pointer",
                    f"answer_excludes is grounded at {seed_pointer}, which resolves to a value "
                    f"({resolved!r}); the seed does contain what the assertion claims it lacks",
                )
            continue
        if resolved is UNSET:
            report(
                f"{pointer}/grounded_in/seed_pointer",
                f"{seed_pointer} does not resolve in this scenario's seed",
            )
            continue
        rendered = str(resolved)
        value = assertion.get("value")
        # `value not in rendered` raises TypeError on a non-string value.
        if not isinstance(value, str):
            report(f"{pointer}/value", f"asserted value {value!r} is not a string")
            continue
        if kind == "answer_contains" and value not in rendered:
            report(
                f"{pointer}/value",
                f"asserted value {value!r} is not present at {seed_pointer} (found {resolved!r})",
            )
        if kind == "value_equals" and rendered != value:
            report(
                f"{pointer}/value",
                f"asserted value {value!r} does not equal the seed value {resolved!r} at "
                f"{seed_pointer}",
            )

    trajectory = expected.get("trajectory")
    operations = trajectory.get("operations") if isinstance(trajectory, dict) else None
    if not isinstance(operations, list):
        report("/trajectory/operations", "trajectory operations is missing or not a list")
        operations = []
    for i, operation in enumerate(operations):
        if not isinstance(operation, dict):
            report(f"/trajectory/operations/{i}", "operation is not an object")
            continue
        capability_id = operation.get("capability_id")
        # An unhashable id would raise on set membership; it is no capability.
        if _str_or_none(capability_id) not in capability_ids:
            report(
                f"/trajectory/operations/{i}/capability_id",
                f"no such capability: {capability_id}",
            )
        elif capability_id not in scenario_caps:
            report(
                f"/trajectory/operations/{i}/capability_id",
                f"the trajectory uses {capability_id}, which the scenario does not claim in "
                "capability_refs; coverage would credit cells this test does not exercise",
            )


def check_instances(run: RunPaths) -> list[Finding]:
    """Completeness, seed conformance, machine invariants, and the reachability gate.

    Completeness is checked in both directions. The loop below reports an
    instance directory whose scenario was never judged; the clause above it
    reports an `active` scenario with no instance directory, which nothing reported
    at all until the silent fan-out gap was closed -- and the silence compounded,
    because check_verdicts and check_suite both derive their populations from what
    is on disk, so a dropped active scenario reached an emitted suite one test
    short with no finding anywhere.

    `rejected` is excluded from the population that must have a directory, and
    the asymmetry is deliberate: challenge marks a scenario `rejected` *after* it
    was instantiated, so a rejected scenario legitimately has a directory, and
    requiring one would fire on a run whose reject path worked exactly as
    prescribed. Score can also rule a scenario `rejected` during the loop, in
    which case instantiate was never dispatched for it and it has no directory
    at all -- so both presence and absence are prescribed states for `rejected`,
    and neither is checkable here.
    """
    world = _load(run.world_model)
    # A non-object world model is that document's own finding elsewhere; here
    # it would only raise on the first `.get`.
    if not isinstance(world, dict):
        return []
    by_id = _scenarios_by_id(_load(run.scenarios))
    out: list[Finding] = []
    # Each instance's kind comes from its scenario, before any of its files is
    # read, so an artifact instance is never skipped for having no expected.json.
    # The run's pack target is read only when some instance needs it.
    kinds = {
        sid: scenario_binding_kind(world, by_id[sid])
        for sid in run.scenario_ids_with_instances()
        if sid in by_id
    }
    target = run_pack_target(run) if "artifact" in kinds.values() else None

    # A directory name that is not a safe path segment cannot be a scenario id,
    # so no artifact under it can be read. That is a repairable defect in the
    # stage that wrote it, so it is an ordinary finding at exit 1 rather than
    # an UnsafeSegment escaping to cli.py as exit 2 and taking every other
    # finding in the run with it.
    for name in run.unsafe_instance_dir_names():
        out.append(
            Finding(
                run.instances_dir,
                "refs",
                "",
                f"instance directory {name!r} is not a usable scenario id: a scenario id must "
                "start with a letter or digit and contain only letters, digits, dots, dashes, "
                "and underscores",
            )
        )

    # The guard is `is_dir()`, not a count, for the reason the sibling fan-out
    # checkers give: with no 04-instances/ at all the run has not reached
    # instantiate, and reporting every active scenario there would spend the
    # orchestrator's single repair attempt on a phantom. Every other loop in
    # this checker iterates the directory and is empty-safe without a guard,
    # which is why this is the first clause to need one.
    if run.instances_dir.is_dir():
        instantiated = set(run.scenario_ids_with_instances())
        # `sorted(by_id)` rather than `sorted(by_id.items())`: sorting the items
        # sorts pairs whose second element is never compared, since the ids that
        # order them are unique keys -- so it reads as though the scenario dicts
        # were being ordered, buys nothing over sorting the keys, and diverges
        # from the idiom the sibling completeness clauses use. A duplicate id in
        # 02-scenarios.json is reported from the list rather than caught here;
        # this mapping is a comprehension, so two equal ids collapse into one
        # key long before anything sorts them.
        for sid in sorted(by_id):
            if by_id[sid].get("status") == "active" and sid not in instantiated:
                out.append(
                    Finding(
                        run.instances_dir,
                        "refs",
                        "",
                        f"active scenario {sid} has no instance directory on disk; every "
                        "scenario score left active is one instantiate was dispatched for",
                    )
                )

    for sid in run.scenario_ids_with_instances():
        scenario = by_id.get(sid)
        if scenario is None:
            out.append(
                Finding(run.instance_dir(sid), "refs", "", f"no scenario named {sid} was proposed")
            )
            continue
        # Every scenario_id under 04/05/06 must have been *judged* in 02:
        # `active`, or `rejected` after the fact by challenge. A `rejected`
        # scenario that was already instantiated is the state the reject path
        # prescribes, so it is not a finding; a `proposed`
        # one is, because score has not ruled on it yet, and so is a
        # `duplicate`, because dedupe folded it into another scenario.
        status = scenario.get("status")
        # _str_or_none: an array status is unhashable and `in` a frozenset raises.
        if _str_or_none(status) not in JUDGED_STATUSES:
            out.append(
                Finding(
                    run.instance_dir(sid),
                    "refs",
                    "",
                    f"scenario {sid} has status {status!r} but only a judged scenario (active, "
                    "or rejected after the fact) should have been instantiated",
                )
            )

        if kinds[sid] == "artifact":
            _check_artifact_instance(out, run, sid, target)
            continue
        # A tool or system instance holds no artifact file. When the scenario's
        # kind cannot be known (_kind_unknown: it mixes kinds, names a capability
        # the world model does not declare, or names an artifact-bound capability
        # next to an unbound one) the file set its instance should hold is not
        # known either, and the defect is in 02-scenarios.json, which
        # check_scenarios names. So that instance gets no file-set finding: one
        # would blame a correct file, and no re-dispatch of instantiate could
        # fix it.
        if not _kind_unknown(world, scenario):
            out.extend(
                Finding(
                    path,
                    "refs",
                    "",
                    f"scenario {sid} is not artifact-bound, so its instance holds seed.json and "
                    f"expected.json; {path.name} belongs only in an artifact scenario's instance",
                )
                for path in _artifact_instance_files(run, sid)
                if path.exists()
            )
        # Layer 1 lists expected.json only for an instance without task.json, so
        # it has not checked this one, and the tool checks below index it as
        # though it had. So the tool checks below skip this instance until the
        # stray file is removed: check_instances gives it only its stray-file
        # findings, beside the status finding above when its status is wrong,
        # and check_readable still parses its expected.json. An instance whose
        # kind cannot be known and that holds a task.json is skipped here too,
        # with no finding: it is an artifact instance whose scenario
        # check_scenarios reports. One with no task.json gets the tool checks,
        # as every instance did before binding kinds: a tool run's scenario
        # that names an undeclared capability got them too.
        if run.artifact_task(sid).is_file():
            continue

        seed = _load(run.seed(sid))
        expected = _load(run.expected(sid))
        if seed is None or expected is None:
            continue

        seed_path, expected_path = run.seed(sid), run.expected(sid)
        # seed.json and expected.json are hand-editable at gate 3, so a
        # non-object one is a finding naming it, and the next instance is read.
        shape_ok = True
        for doc, doc_path in ((seed, seed_path), (expected, expected_path)):
            if not isinstance(doc, dict):
                out.append(Finding(doc_path, "refs", "", f"{doc_path.name} is not a JSON object"))
                shape_ok = False
        if not shape_ok:
            continue

        def out_seed(pointer: str, message: str, path=seed_path) -> None:
            out.append(Finding(path, "refs", pointer, message))

        def out_inv(pointer: str, message: str, path=seed_path) -> None:
            out.append(Finding(path, "invariant", pointer, message))

        def out_exp(pointer: str, message: str, path=expected_path) -> None:
            out.append(Finding(path, "refs", pointer, message))

        _check_seed_conformance(out_seed, world, seed)
        _check_invariants(out_inv, world, seed)
        # A missing field is its own finding rather than a KeyError: a
        # hand-edit that drops one is the likeliest way it goes missing.
        if "scenario_id" not in expected:
            out_exp(
                "/scenario_id",
                f"expected.json carries no scenario_id; it must name {sid}, the scenario whose "
                "instance directory it lives in",
            )
        elif expected["scenario_id"] != sid:
            out_exp(
                "/scenario_id",
                f"expected.json names scenario {expected['scenario_id']} but lives in the "
                f"instance directory for {sid}",
            )
        scenario_fact = scenario.get("discriminating_fact")
        if "discriminating_fact" not in expected:
            out_exp(
                "/discriminating_fact",
                f"expected.json carries no discriminating_fact; copy the scenario's verbatim: "
                f"{scenario_fact!r}",
            )
        # A scenario with no string fact cannot be compared against, and that
        # is 02-scenarios.json's defect, so it is not blamed on the oracle here.
        elif isinstance(scenario_fact, str) and expected["discriminating_fact"] != scenario_fact:
            out_exp(
                "/discriminating_fact",
                f"the oracle's discriminating_fact is {expected['discriminating_fact']!r} but "
                f"the scenario declared {scenario_fact!r}; copy the scenario's verbatim -- a "
                "paraphrase is indistinguishable from substituting an easier fact",
            )
        scenario_caps = {
            cap_id
            for ref in dict_members(scenario.get("capability_refs"))
            if (cap_id := _str_or_none(ref.get("capability_id"))) is not None
        }
        _check_reachability(out_exp, world, seed, expected, scenario_caps)
    return out


def check_verdicts(run: RunPaths) -> list[Finding]:
    """One coherent verdict per instantiated scenario.

    Returns nothing until 05-verdicts/ exists: with no verdict directory at all
    the run has not reached challenge, and reporting every instance as
    unjudged there would spend the orchestrator's single repair attempt on a
    phantom.

    Note what that does *not* tolerate. Once the directory exists -- i.e. once
    the first verdict has landed -- every instance without one is reported. The
    challenge fan-out window, where some instances are judged and others are
    still in flight, is therefore *not* tolerated; the guard is `is_dir()`, not
    a count. That is deliberate: check-refs is dispatched after the fan-out
    completes, so a missing verdict at that point is real.

    The count a verdict records is in its scenario's hop unit
    (scenario_hop_unit): `minimum_rules_found` for a scenario whose capabilities
    are all artifact-bound, `minimum_tool_calls_found` for every other one. A
    verdict whose count is in the other unit is one finding at that count, and
    the count is not compared with the hop depth, because it does not count this
    scenario's hops. The world model decides the unit, so the unit cannot be
    known when no world model can be read, when the scenario is not in
    02-scenarios.json, when it names a capability the world model does not
    declare, when it names capabilities of two binding kinds, or when it names
    an artifact-bound capability next to one with no binding (_known_hop_unit).
    Then this check is skipped, since a guessed unit blamed
    every good verdict in the other one, and the count is compared with the hop
    depth in its own unit. A tool verdict is therefore checked as it was before
    units existed.

    The verdict of an active artifact scenario records challenge's answers to
    the four questions, one per assertion of its task.json, and an accept needs
    every answer to be the good one (_check_artifact_answers). A tool verdict
    that has the answers is one finding.
    """
    if not run.verdicts_dir.is_dir():
        return []
    # Read through _scenarios_by_id: a malformed 02-scenarios.json is that
    # document's own finding, never a reason for this checker to raise.
    by_id = _scenarios_by_id(_load(run.scenarios))
    world = _load(run.world_model)
    if not isinstance(world, dict):
        world = None
    instantiated = run.scenario_ids_with_instances()
    out: list[Finding] = []

    for sid in instantiated:
        path = run.verdict(sid)
        verdict = _load(path)
        if verdict is None:
            out.append(Finding(run.instance_dir(sid), "refs", "", f"instance {sid} has no verdict"))
            continue

        def report(pointer: str, message: str, path=path) -> None:
            out.append(Finding(path, "refs", pointer, message))

        # A gate-3 verdict is a file a human is invited to hand-edit, so a
        # non-object one is an expected shape, not a corruption: name the file
        # rather than raise on `.get` and lose every other finding in the run.
        if not isinstance(verdict, dict):
            report("", "verdict is not a JSON object")
            continue
        if verdict.get("scenario_id") != sid:
            report(
                "/scenario_id",
                f"verdict names scenario {verdict.get('scenario_id')} but is filed under {sid}",
            )
        if verdict.get("verdict") == "accept":
            if not verdict.get("derivable_without_guessing", True):
                report(
                    "/verdict",
                    "verdict is accept but the test is reported as not derivable without "
                    "guessing; those cannot both be true",
                )
            if not verdict.get("uniquely_determined", True):
                report(
                    "/verdict",
                    "verdict is accept but the answer is reported as not uniquely determined; "
                    "those cannot both be true",
                )
        # Before the unit check below, which stops reading a verdict whose count
        # is in the other unit: the answers are checked on every verdict.
        _check_artifact_answers(report, run, world, by_id.get(sid), sid, verdict)
        scenario = by_id.get(sid, {})
        has = minimum_found_unit(verdict)
        unit = _known_hop_unit(world, by_id.get(sid))
        if unit is None:
            unit = has or "tool_calls"
        elif has is not None and has != unit:
            report(
                f"/{MINIMUM_FOUND_FIELDS[has]}",
                f"the hop depth of scenario {sid} counts {unit} ({_HOP_UNIT_REASONS[unit]}), so "
                f"its verdict records {MINIMUM_FOUND_FIELDS[unit]}, not "
                f"{MINIMUM_FOUND_FIELDS[has]}",
            )
            continue
        field = MINIMUM_FOUND_FIELDS[unit]
        claimed = scenario.get("hop_depth")
        found = minimum_found(verdict)
        flags = verdict.get("flags", [])
        # `"x" not in None` raises TypeError, so a non-list flags is reported
        # and then read as empty -- which still lets the required-flag findings
        # below fire, since a malformed flags list carries no flag either.
        if not isinstance(flags, list):
            report("/flags", f"flags is {flags!r}, not a list")
            flags = []
        # "call(s)" for a tool scenario is the text these findings have always had.
        hops = "rule(s)" if unit == "rules" else "call(s)"
        if isinstance(claimed, int) and isinstance(found, int):
            # Both directions since the unrecordable understatement was closed, and
            # each is required rather than merely permitted for the same reason: both
            # numbers are already in the run, the comparison is mechanical, and an
            # adversary that finds the mismatch and has nowhere structured to record
            # it writes prose no report reads -- which is exactly what was measured
            # on run-20260907-065438.
            #
            # Both are repairable stage defects, so a `1` here is the right exit
            # code: the remedy is a flag in this file, which is `rb-challenge`'s own
            # `writes`. That is *not* true of the mislabelled `hop_depth` an
            # understatement reveals -- fixing that means editing
            # `02-scenarios.json`, which `rb-propose` owns -- which is why the flag
            # is required and a forced re-seed is not (see docs/design/
            # limitations.md).
            if found < claimed and "difficulty_overstated" not in flags:
                report(
                    f"/{field}",
                    f"adversary solved this in {found} {hops} but the scenario claims hop_depth "
                    f"{claimed}; the difficulty_overstated flag is required",
                )
            if found > claimed and "difficulty_understated" not in flags:
                report(
                    f"/{field}",
                    f"adversary needed {found} {hops} but the scenario claims hop_depth "
                    f"{claimed}; the difficulty_understated flag is required",
                )

    if run.verdicts_dir.is_dir():
        known = set(instantiated)
        for path in list_json(run.verdicts_dir):
            if path.stem not in known:
                out.append(
                    Finding(path, "refs", "", f"verdict for {path.stem}, which has no instance")
                )
    return out


# The four questions challenge answers for each assertion of an artifact task,
# in their order, as a verdict's `artifact_answers` records them: (the key, the
# good answer, the question in plain words). A good answer says that the
# assertion is the only correct reading of the seed, and an accept needs every
# answer to be the good one. Question 4 is only for a forbidden assertion.
ARTIFACT_QUESTIONS: tuple[tuple[str, bool, str], ...] = (
    ("seed_implies", True, "does the seed alone imply the assertion"),
    ("another_correct_output_fails", False, "does another correct output fail the assertion"),
    (
        "holds_with_other_traceability",
        True,
        "does the assertion still hold when the output lists traceability more widely or "
        "more narrowly",
    ),
    (
        "forbidden_wrong_in_every_reading",
        True,
        "is the forbidden structure wrong in every reading of the seed",
    ),
)
FORBIDDEN_ONLY_QUESTION = "forbidden_wrong_in_every_reading"


def _task_assertions(task: Any) -> dict[str, bool] | None:
    """-> each assertion id of an artifact task, mapped to whether it is forbidden.

    In the task's order: `required`, then `forbidden`. None when the task has no
    usable assertion list: it is not an object, `required` or `forbidden` is not
    a list, a member is not an object or has no non-empty string id, or an id
    comes twice. The verifier names each of these on task.json
    (va.task_problems), and with one of them the answers a verdict needs are not
    known. It never raises.
    """
    if not isinstance(task, dict):
        return None
    found: dict[str, bool] = {}
    for side in ("required", "forbidden"):
        members = task.get(side)
        if not isinstance(members, list):
            return None
        for member in members:
            aid = member.get("id") if isinstance(member, dict) else None
            if not isinstance(aid, str) or not aid or aid in found:
                return None
            found[aid] = side == "forbidden"
    return found


def _check_artifact_answers(
    report: Callable[[str, str], None],
    run: RunPaths,
    world: dict | None,
    scenario: Any,
    sid: str,
    verdict: dict,
) -> None:
    """The verdict of an active artifact scenario follows challenge's answers.

    Its `artifact_answers` has one entry for each assertion of the instance's
    task.json: no assertion left out, no id that task.json does not have, and no
    id twice. Each entry answers questions 1 to 3 (ARTIFACT_QUESTIONS) with a
    boolean, and question 4 too exactly when the assertion is in `forbidden`. A
    verdict of `accept` needs every answer to be the good one. A re-seed or a
    reject may have any answers: challenge may re-seed or reject for a reason
    the four questions do not ask about.

    Each finding is on the verdict, at /artifact_answers or /artifact_answers/<i>,
    so rb-challenge repairs it. The path is outside the instance directory, so
    rb-instantiate's own check-refs ignores it during a repair. When an entry
    has no id that task.json has, the findings for an assertion with no answer
    are held back: that entry may be the answer, with a wrong id, and the
    entry's own finding lists the assertions.

    Nothing is checked when the scenario's binding kind cannot be known
    (_kind_unknown, or no world model or no scenario): check_scenarios names
    that. Nor for a scenario that is not active: a rejected scenario keeps its
    last verdict as evidence. Nor when task.json is not a file, does not parse,
    or has no usable assertion list (_task_assertions): then check_instances or
    check_readable names task.json, or, while the run's pack is not usable,
    check_pack or check_world_model names the pack. A finding here would blame a
    file whose writer cannot fix the cause. A task.json that exists and cannot
    be read raises, for cli.py's exit 2, as in every checker here.

    A verdict of a scenario that is not artifact-bound has no `artifact_answers`,
    and one that has the field is one finding at it, whatever the scenario's
    status. A tool-only run without the field gets no finding. It never raises
    on the content of a file.
    """
    if world is None or not isinstance(scenario, dict) or _kind_unknown(world, scenario):
        return
    if scenario_binding_kind(world, scenario) != "artifact":
        if "artifact_answers" in verdict:
            report(
                "/artifact_answers",
                f"scenario {sid} is not artifact-bound, so its verdict has no artifact_answers; "
                "the four questions are for the assertions of an artifact task",
            )
        return
    if scenario.get("status") != "active":
        return
    assertions = _task_assertions(_read_file(run.artifact_task(sid)))
    if assertions is None:
        return
    listed = ", ".join(_json(aid) for aid in assertions)
    if "artifact_answers" not in verdict:
        report(
            "/artifact_answers",
            f"scenario {sid} is artifact-bound, so its verdict records artifact_answers: "
            f"challenge's answers to the four questions for each assertion of task.json "
            f"({listed})",
        )
        return
    answers = verdict["artifact_answers"]
    if not isinstance(answers, list):
        report(
            "/artifact_answers",
            f"artifact_answers is {_shape_name(answers)}, not an array; it holds one answer for "
            "each assertion of task.json",
        )
        return

    accept = verdict.get("verdict") == "accept"
    answered: set[str] = set()
    unmatched = False
    for i, entry in enumerate(answers):
        at = f"/artifact_answers/{i}"
        if not isinstance(entry, dict):
            report(at, f"answer {i} is {_shape_name(entry)}, not an object")
            unmatched = True
            continue
        aid = entry.get("assertion_id")
        if not isinstance(aid, str):
            report(
                at,
                f"answer {i} has no string assertion_id, so it answers no assertion of task.json",
            )
            unmatched = True
            continue
        if aid not in assertions:
            report(
                at,
                f"answer {i} is for assertion {_json(aid)}, which task.json does not have; its "
                f"assertions are {listed}",
            )
            unmatched = True
            continue
        if aid in answered:
            report(
                at,
                f"answer {i} is a second answer for assertion {_json(aid)}; a verdict answers "
                "each assertion once",
            )
            continue
        answered.add(aid)
        for problem in _answer_problems(entry, _json(aid), assertions[aid], accept):
            report(at, problem)

    if unmatched:
        return
    for aid in assertions:
        if aid not in answered:
            report(
                "/artifact_answers",
                f"artifact_answers has no answer for assertion {_json(aid)} of task.json; a "
                "verdict answers each assertion once",
            )


def _answer_problems(entry: dict, aid: str, forbidden: bool, accept: bool) -> list[str]:
    """-> the problems of one answer: a question left out, or not answered true or false.

    `aid` is the assertion's id as a message shows it. Question 4 is answered
    exactly when the assertion is `forbidden`. With `accept`, an answer that is
    not the good one is a problem too. It never raises: a value that is not a
    boolean is named by its shape.
    """
    found: list[str] = []
    for number, (key, good, question) in enumerate(ARTIFACT_QUESTIONS, start=1):
        if key == FORBIDDEN_ONLY_QUESTION and not forbidden:
            if key in entry:
                found.append(
                    f"assertion {aid} is in task.json's required list, so its answer has no "
                    f"{key}; question {number} is only for a forbidden assertion"
                )
            continue
        if key not in entry:
            if key == FORBIDDEN_ONLY_QUESTION:
                found.append(
                    f"assertion {aid} is in task.json's forbidden list, so its answer has "
                    f"{key} (question {number})"
                )
            else:
                found.append(f"the answer for assertion {aid} has no {key} (question {number})")
            continue
        value = entry[key]
        if not isinstance(value, bool):
            found.append(
                f"the answer for assertion {aid} gives {key} as {_shape_name(value)}, not true "
                "or false"
            )
        elif accept and value is not good:
            found.append(
                f"the verdict is accept, but question {number} ({key}: {question}?) is answered "
                f"{_json(value)} for assertion {aid}; accept needs {_json(good)}. That answer "
                "shows the assertion is not the only correct reading, so the verdict is re-seed "
                "or reject"
            )
    return found


# The states of an active artifact instance's calibration verdict
# (CalibrationState.state). bandit B105 -- not a credential: B105 matches on the
# name, and "PASS" here means the instance passed the pack's gate.
CALIBRATION_PASS = "pass"  # nosec B105
CALIBRATION_FAIL = "fail"
CALIBRATION_OUT_OF_DATE = "out_of_date"
CALIBRATION_MISSING = "missing"
CALIBRATION_MALFORMED = "malformed"
CALIBRATION_STATES = (
    CALIBRATION_PASS,
    CALIBRATION_FAIL,
    CALIBRATION_OUT_OF_DATE,
    CALIBRATION_MISSING,
    CALIBRATION_MALFORMED,
)

# The repair for a finding on a verdict's own path. The code stage writes every
# active artifact instance's verdict again, so no prompt stage is re-dispatched.
_RECALIBRATE = "re-run `rubrica calibrate --run`, which writes the verdict again"


@dataclass(frozen=True)
class CalibrationState:
    """One active artifact instance's calibration verdict, as check-refs reads it.

    `state` is one of CALIBRATION_STATES:

    - "pass": the verdict is current, and its `ok` is true.
    - "fail": the verdict is current, and its `ok` is false.
    - "out_of_date": the verdict is well formed, but a file it records in
      `inputs` is not that file on disk now, or the scenario's cells now give
      another outcome class than the one it was computed for.
    - "missing": 05-calibration/ has no verdict for the instance.
    - "malformed": the verdict does not parse, is not an object, or a field that
      check-refs reads (`scenario_id`, `inputs`, `ok`, `findings`,
      `outcome_class`) is missing or wrong.

    `findings` is what check_calibration reports for the instance once
    05-calibration/ exists: none for "pass"; for "fail", one per finding the
    verdict records, on the instance file calibrate blamed; for each other
    state, findings on the verdict's own path.
    """

    scenario_id: str
    state: str
    findings: list[Finding]


def check_calibration(run: RunPaths, world: Any, scenarios: Any) -> list[Finding]:
    """Every active artifact instance has a calibration verdict that is current and passing.

    `world` and `scenarios` are 01-world-model.json and 02-scenarios.json as
    read: any JSON value, or None for a file that is absent. A wrong shape is
    that document's own finding, so here it only leaves less to check.

    Each finding names the file whose writer can fix it:

    - A verdict that is out of date, malformed or missing is a finding on the
      verdict's own path (calibration_states). Re-running `rubrica calibrate
      --run` fixes it. rb-instantiate's own check-refs reads only the findings
      under its instance directory, so a re-dispatched instance is never told
      to repair what an old verdict said.
    - A current verdict with `ok: false` is one finding per finding it records,
      on 04-instances/<id>/<file>, the file calibrate blamed. rb-instantiate
      repairs that file.
    - Any other verdict that does not parse is a finding on it
      (_unparsed_verdict_findings): calibrate writes it again only once its
      scenario is an active artifact instance.
    - A verdict whose file name is the id of no scenario, or of a scenario that
      is not artifact-bound, is a finding on it: calibrate writes no such file.
    - A scenario rejected as `failed_calibration` must be an artifact scenario
      whose verdict has `ok: false`. Otherwise the finding is on
      02-scenarios.json, at the scenario's rejected_reason.
    - A scenario rejected as `task_defect` must be an artifact scenario with a
      task defect to remove in force for it in 07-rulings.json
      (_task_defect_findings). Otherwise the finding is on 02-scenarios.json,
      at the scenario's rejected_reason.

    The first four need 05-calibration/. While it does not exist, calibrate
    has not run, and reporting every instance as missing its verdict would spend
    the orchestrator's one repair attempt on a phantom, as check_verdicts says
    of 05-verdicts/. The last two rules hold whether or not 05-calibration/
    exists: with no verdict or no ruling, the rejection's reason cannot be true.

    The verdict of a rejected scenario is not held to being current or passing,
    only to parsing. The stage never removes a verdict, and a rejected
    scenario's last one is the evidence for its rejection.

    It never raises on the content of a file, but for a 07-rulings.json that
    is not a rulings document, read for a task_defect rejection: a person wrote
    it, so it is a UsageError, exit 2 (rulings.load). A file that exists and
    cannot be read raises, for cli.py's exit 2, as in every checker here.
    """
    out: list[Finding] = []
    if run.calibration_dir.is_dir():
        states = calibration_states(run, world, scenarios)
        for state in states:
            out.extend(state.findings)
        out.extend(_unparsed_verdict_findings(run, states))
        out.extend(_stray_calibration_findings(run, world, scenarios))
    out.extend(_failed_calibration_findings(run, world, scenarios))
    out.extend(_task_defect_findings(run, world, scenarios))
    return out


def _unparsed_verdict_findings(run: RunPaths, states: list[CalibrationState]) -> list[Finding]:
    """-> a finding on each verdict under 05-calibration/ that does not parse and `states` skip.

    `states` is calibration_states' answer. It reads each active artifact
    instance's verdict, and one that does not parse is "malformed" there, which
    re-running calibrate fixes. Every other verdict -- a stray one, the last one
    of a scenario that is no longer active, or that of an active artifact
    scenario whose instance folder is missing -- is read here, since
    check_readable does not list 05-calibration/ (_readable_targets): this
    finding is its only report. calibrate writes such a verdict again only once
    its scenario is an active artifact instance, as when instantiate writes the
    missing folder (check_instances' finding). So the message says which
    verdicts calibrate writes, and does not send the reader to calibrate, which
    rb-orchestrate runs, with no repair spent, for a finding that says to re-run
    it. A file that exists and cannot be read raises, for cli.py's exit 2.
    """
    read = {run.calibration(state.scenario_id) for state in states}
    out: list[Finding] = []
    for path in list_json(run.calibration_dir):
        if path in read:
            continue
        try:
            read_json(path)
        except ArtifactError as exc:
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"{exc}; calibrate writes a verdict only for an active artifact "
                    "scenario that has an instance folder, and it never removes one",
                )
            )
    return out


def calibration_states(run: RunPaths, world: Any, scenarios: Any) -> list[CalibrationState]:
    """-> one CalibrationState per active artifact scenario that has an instance directory.

    In the order of 02-scenarios.json: the instances active_artifact_instances
    names. `world` and `scenarios` are as check_calibration takes them.

    It does not look at whether 05-calibration/ exists, so with none every
    entry is "missing"; check_calibration reports nothing then.

    The checks, in this order, so a verdict has one state:

    1. The verdict is a file. If not, "missing".
    2. It parses, is an object, and each field check-refs reads is well formed
       (_verdict_problems). If not, "malformed", one finding per problem.
    3. It is current (_out_of_date). If not, "out_of_date", one finding. So a
       verdict that is both out of date and failing gives only that finding.
    4. Its `ok` is true: "pass". Else "fail".

    The files a verdict must record in `inputs` are the four instance files and
    each file of 00-pack/ that the manifest's pack.files lists. Only those
    paths are hashed, and no path is ever taken from a verdict. When the
    manifest has no well-formed pack record, check_pack or check_world_model
    names the cause, and the pack files are not compared (_pack_input_names).
    """
    if not isinstance(world, dict):
        return []
    instances = active_artifact_instances(run, world, scenarios)
    pack_names = _pack_input_names(_load(run.manifest))
    current: dict[Path, str | None] = {}
    return [
        _calibration_state(run, world, scenario, sid, pack_names, current)
        for sid, scenario in instances
    ]


def active_artifact_instances(run: RunPaths, world: Any, scenarios: Any) -> list[tuple[str, dict]]:
    """-> (id, scenario) for each active artifact scenario that has an instance directory.

    These are the instances that `rubrica calibrate --run` writes a verdict for:
    the verdicts calibration_states reads, and the ones `validate --stage
    calibrate` asks for. In the order of 02-scenarios.json: active_artifact_scenarios,
    less those with no instance directory. Only safe ids have one
    (RunPaths.scenario_ids_with_instances), so each id can be joined into a path.

    It never raises on the content of a file. An instance folder that cannot be
    listed raises, for cli.py's exit 2.
    """
    if not isinstance(world, dict):
        return []
    instantiated = set(run.scenario_ids_with_instances())
    return [
        (sid, scenario)
        for sid, scenario in active_artifact_scenarios(world, scenarios)
        if sid in instantiated
    ]


def active_artifact_scenarios(world: Any, scenarios: Any) -> list[tuple[str, dict]]:
    """-> (id, scenario) for each active artifact scenario, in the order of 02-scenarios.json.

    An active artifact scenario is one with status `active` whose capabilities
    are all artifact-bound (scenario_binding_kind). `world` and `scenarios` are
    as check_calibration takes them. A world model that is not an object gives
    []: no scenario's binding kind can be known. A scenario id that comes twice
    is taken once, where it comes first. It never raises.
    """
    if not isinstance(world, dict):
        return []
    found: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for scenario in _scenario_members(scenarios):
        sid = _str_or_none(scenario.get("id"))
        if (
            sid is None
            or sid in seen
            or scenario.get("status") != "active"
            or scenario_binding_kind(world, scenario) != "artifact"
        ):
            continue
        seen.add(sid)
        found.append((sid, scenario))
    return found


def has_artifact_scenario(world: Any, scenarios: Any) -> bool:
    """-> whether 02-scenarios.json has an artifact scenario, of any status.

    An artifact scenario is one whose capabilities are all artifact-bound
    (scenario_binding_kind), as in active_artifact_scenarios, but whatever its
    status. A run with one has gate 4, and a calibration block at gate 3
    (brief.py). `world` and `scenarios` are as active_artifact_scenarios takes
    them, and a world model that is not an object gives False. It never raises.
    """
    if not isinstance(world, dict):
        return False
    return any(
        scenario_binding_kind(world, scenario) == "artifact"
        for scenario in _scenario_members(scenarios)
    )


def _scenario_members(scenarios: Any) -> list[dict]:
    """-> the object members of 02-scenarios.json's `scenarios`, or [] for a wrong shape."""
    return dict_members(scenarios.get("scenarios")) if isinstance(scenarios, dict) else []


def _pack_input_names(manifest: Any) -> list[str] | None:
    """-> the 00-pack/ files a verdict records: the names of the manifest's pack.files.

    In the record's order, and only the names that are files of a pack
    (pack.PACK_FILES and pack.OPTIONAL_FILES), which are the only names
    load_pack reads. So a context file is never one: no pack function reads it
    and no score depends on it, so a change to it leaves each verdict current.
    Another name is layer 1's finding, and it is never joined into a path.
    None when the manifest has no well-formed pack record: no
    `pack` object, no `files` object, or a value in it that is not a sha256.
    check_pack names a malformed record against the manifest, and
    check_world_model a run whose artifact bindings have no pack. Then which
    pack files a verdict must record is not known, so they are not compared.
    """
    record = manifest.get("pack") if isinstance(manifest, dict) else None
    files = record.get("files") if isinstance(record, dict) else None
    if not isinstance(files, dict) or not all(_is_sha256(d) for d in files.values()):
        return None
    known = pack.PACK_FILES + pack.OPTIONAL_FILES
    return [name for name in files if name in known]


def _run_relative(run: RunPaths, path: Path) -> str:
    """-> `path` relative to the run's root, as a POSIX path: the form of a verdict's inputs."""
    return path.relative_to(run.root).as_posix()


def _calibration_state(
    run: RunPaths,
    world: dict,
    scenario: dict,
    sid: str,
    pack_names: list[str] | None,
    current: dict[Path, str | None],
) -> CalibrationState:
    """-> the CalibrationState of one active artifact instance's verdict. See calibration_states.

    `current` caches the sha256 of each file read, so the pack files are hashed
    once for every verdict.
    """
    path = run.calibration(sid)

    def state(name: str, findings: list[Finding]) -> CalibrationState:
        return CalibrationState(sid, name, findings)

    def on_verdict(pointer: str, message: str) -> Finding:
        return Finding(path, "refs", pointer, message)

    if not path.is_file():
        return state(
            CALIBRATION_MISSING,
            [
                on_verdict(
                    "",
                    f"active artifact scenario {sid} has no calibration verdict; "
                    "`rubrica calibrate --run` writes one for each active artifact instance",
                )
            ],
        )
    try:
        verdict = read_json(path)
    except ArtifactError as exc:
        return state(CALIBRATION_MALFORMED, [on_verdict("", f"{exc}; {_RECALIBRATE}")])
    if not isinstance(verdict, dict):
        return state(
            CALIBRATION_MALFORMED,
            [
                on_verdict(
                    "",
                    f"the calibration verdict is {_shape_name(verdict)}, not a JSON object; "
                    f"{_RECALIBRATE}",
                )
            ],
        )

    # (input key, path) for each file the verdict must record. Every path is
    # built here, from the instance's id and the manifest's pack names.
    expected = [
        (_run_relative(run, run.instance_dir(sid) / name), run.instance_dir(sid) / name)
        for name in TASK_FILES
    ]
    if pack_names is not None:
        expected += [
            (_run_relative(run, run.pack_dir / name), run.pack_dir / name) for name in pack_names
        ]
    problems = _verdict_problems(
        verdict, sid, [key for key, _ in expected], f"{run.pack_dir.name}/", pack_names is not None
    )
    if problems:
        return state(
            CALIBRATION_MALFORMED,
            [on_verdict(pointer, f"{message}; {_RECALIBRATE}") for pointer, message in problems],
        )

    reason = _out_of_date(verdict, expected, scenario_outcome_class(world, scenario), current)
    if reason is not None:
        return state(
            CALIBRATION_OUT_OF_DATE,
            [on_verdict("", f"the calibration verdict is out of date: {reason}; {_RECALIBRATE}")],
        )
    if verdict["ok"]:
        return state(CALIBRATION_PASS, [])
    # Each `file` is one of TASK_FILES (_verdict_problems), so this joins no
    # name a hand-edit chose. A recorded message can hold a newline: calibrate
    # keeps a pack's exception text as it was, and a hand edit can add one. The
    # exit-code contract is one finding per line, so each run of white space in
    # it becomes one space here, as cli._one_line does for `calibrate --run`.
    where = _run_relative(run, path)
    return state(
        CALIBRATION_FAIL,
        [
            Finding(
                run.instance_dir(sid) / entry["file"],
                "refs",
                "",
                f"calibration failed on this file ({where}): {' '.join(entry['message'].split())}",
            )
            for entry in verdict["findings"]
        ],
    )


def _verdict_problems(
    verdict: dict, sid: str, expected: list[str], pack_prefix: str, pack_compared: bool
) -> list[tuple[str, str]]:
    """-> (pointer, message) for each field check-refs reads that is missing or wrong.

    The stage always writes `scenario_id`, `inputs` and `findings`, so a verdict
    under 05-calibration/ must have them. `scenario_id` is `sid`, the verdict's
    file name. `inputs` is an object whose keys are exactly `expected`, each
    with a sha256. When the pack files are not compared (`pack_compared` false),
    a key under `pack_prefix` is not held to the list. `ok` is a boolean.
    `findings` is an array of objects, each with a `file` from TASK_FILES and a
    non-empty string `message`, and it is empty exactly when `ok` is true.
    `outcome_class` is one of calibrate.OUTCOME_CLASSES. It never raises: no
    value is printed but a string, and no value is hashed but a string.
    """
    found: list[tuple[str, str]] = []
    if "scenario_id" not in verdict:
        found.append(("/scenario_id", f"the calibration verdict has no scenario_id; it is {sid}"))
    elif verdict["scenario_id"] != sid:
        found.append(
            (
                "/scenario_id",
                f"the calibration verdict names scenario {_value_words(verdict['scenario_id'])} "
                f"but is filed under {sid}",
            )
        )

    inputs = verdict.get("inputs")
    if "inputs" not in verdict:
        found.append(
            ("/inputs", "the calibration verdict has no inputs, so nothing says what it is about")
        )
    elif not isinstance(inputs, dict):
        found.append(
            ("/inputs", f"the calibration verdict's inputs is {_shape_name(inputs)}, not an object")
        )
    else:
        recorded = [k for k in inputs if pack_compared or not k.startswith(pack_prefix)]
        extra = [_json(k) for k in recorded if k not in expected]
        lacking = [k for k in expected if k not in inputs]
        if extra or lacking:
            parts = []
            if lacking:
                parts.append(f"it lacks {_and_join(lacking)}")
            if extra:
                parts.append(f"it also names {_and_join(extra)}")
            found.append(
                (
                    "/inputs",
                    "the calibration verdict's inputs are not the files a verdict is computed "
                    f"from: {' and '.join(parts)}. They are the four instance files and each "
                    "pack file the manifest records",
                )
            )
        for key in expected:
            if key in inputs and not _is_sha256(inputs[key]):
                found.append(
                    (
                        _json_pointer(("inputs", key)),
                        f"the calibration verdict records {_value_words(inputs[key])} for "
                        f"{key}, which is not a sha256 (64 lowercase hex digits)",
                    )
                )

    outcome_class = verdict.get("outcome_class")
    if outcome_class not in OUTCOME_CLASSES:
        found.append(
            (
                "/outcome_class",
                f"the calibration verdict's outcome_class is {_value_words(outcome_class)}, not "
                f"one of {', '.join(OUTCOME_CLASSES)}",
            )
        )

    ok = verdict.get("ok")
    if not isinstance(ok, bool):
        found.append(
            ("/ok", f"the calibration verdict's ok is {_shape_name(ok)}, not true or false")
        )
    entries = verdict.get("findings")
    if "findings" not in verdict:
        found.append(("/findings", "the calibration verdict has no findings"))
    elif not isinstance(entries, list):
        found.append(
            (
                "/findings",
                f"the calibration verdict's findings is {_shape_name(entries)}, not an array",
            )
        )
    else:
        bad = [
            (f"/findings/{j}", problem)
            for j, entry in enumerate(entries)
            if (problem := _recorded_finding_problem(entry)) is not None
        ]
        found += bad
        if not bad and ok is True and entries:
            found.append(
                (
                    "/ok",
                    f"the calibration verdict's ok is true, but it records {len(entries)} "
                    f"finding{'s' if len(entries) != 1 else ''}; a verdict is ok exactly when "
                    "it records no finding",
                )
            )
        if not bad and ok is False and not entries:
            found.append(
                (
                    "/findings",
                    "the calibration verdict's ok is false, but it records no finding, so it "
                    "names no instance file to repair",
                )
            )
    return found


def _recorded_finding_problem(entry: Any) -> str | None:
    """-> what is wrong with one entry of a verdict's `findings`, or None."""
    if not isinstance(entry, dict):
        return f"this finding is {_shape_name(entry)}, not an object"
    file = entry.get("file")
    if not (isinstance(file, str) and file in TASK_FILES):
        return (
            f"this finding's file is {_value_words(file)}, not one of the task files "
            f"({', '.join(TASK_FILES)})"
        )
    message = entry.get("message")
    if not (isinstance(message, str) and message):
        return f"this finding's message is {_value_words(message)}, not a non-empty string"
    return None


def _out_of_date(
    verdict: dict,
    expected: list[tuple[str, Path]],
    outcome_class: str,
    current: dict[Path, str | None],
) -> str | None:
    """-> why a well-formed verdict is out of date, or None when it is current.

    Out of date when a file it records has another sha256 now, or is gone, and
    when the scenario's cells now give another outcome class
    (scenario_outcome_class) than the one it was computed for: calibrate takes
    the class as an input, though no file holds it.
    """
    changed = []
    for key, path in expected:
        if path not in current:
            current[path] = current_sha256(path)
        if verdict["inputs"][key] != current[path]:
            changed.append(key)
    reasons = []
    if changed:
        verb = "has" if len(changed) == 1 else "have"
        reasons.append(f"{_and_join(changed)} {verb} changed, or gone, since it was written")
    if verdict["outcome_class"] != outcome_class:
        reasons.append(
            f"it was computed for outcome class {verdict['outcome_class']}, but the scenario's "
            f"cells now give {outcome_class}"
        )
    return "; and ".join(reasons) if reasons else None


def current_sha256(path: Path, what: str = "a file a calibration verdict records") -> str | None:
    """-> the sha256 of the regular file at `path` now, or None when there is none.

    A path that is not a regular file is not opened. A regular file is read
    with pack.read_pack_file, which never opens a file for a blocking read. One
    that cannot be read is a UsageError, exit 2, as for every file of the run
    that cannot be read: no re-dispatch makes it readable. `what` names the
    file in that error.
    """
    if not path.is_file():
        return None
    try:
        data = pack.read_pack_file(path)
    except pack.PackError as exc:
        raise UsageError(f"cannot read {what}: {exc}") from exc
    return hashlib.sha256(data).hexdigest()


def _stray_calibration_findings(run: RunPaths, world: Any, scenarios: Any) -> list[Finding]:
    """-> a finding on each verdict whose file name is no scenario's id, or a non-artifact one's.

    calibrate writes a verdict only for an artifact scenario's instance. A
    verdict for an artifact scenario that is not active, or that has no
    instance directory, gets no finding here: a rejected scenario keeps its
    last verdict as evidence, and an instance directory that is missing is
    check_instances' finding. A scenario list that cannot be read gives none,
    and a world model that cannot be read leaves the binding kind unchecked:
    each is that document's own finding.
    """
    if not (isinstance(scenarios, dict) and isinstance(scenarios.get("scenarios"), list)):
        return []
    by_id = _scenarios_by_id(scenarios)
    out: list[Finding] = []
    for path in list_json(run.calibration_dir):
        scenario = by_id.get(path.stem)
        if scenario is None:
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"calibration verdict for {path.stem}, which is the id of no scenario in "
                    "02-scenarios.json; calibrate writes a verdict only for an artifact "
                    "scenario's instance",
                )
            )
            continue
        kind = scenario_binding_kind(world, scenario) if isinstance(world, dict) else None
        if kind is not None and kind != "artifact":
            out.append(
                Finding(
                    path,
                    "refs",
                    "",
                    f"calibration verdict for {path.stem}, a {kind} scenario; calibrate writes "
                    "a verdict only for an artifact scenario's instance",
                )
            )
    return out


def _failed_calibration_findings(run: RunPaths, world: Any, scenarios: Any) -> list[Finding]:
    """-> a finding on 02-scenarios.json per failed_calibration rejection with no failing verdict.

    A scenario with status `rejected` and rejected_reason `failed_calibration`
    must be an artifact scenario whose verdict is an object with `ok: false`.
    The verdict need not be current: a rejected scenario's verdict is evidence,
    and it is kept as it was. The pointer is the scenario's, in the form
    check_scenarios uses, at its rejected_reason. A scenario whose binding kind
    cannot be known (scenario_binding_kind is None) is reported by
    check_scenarios, so here only its verdict is checked. A scenario with no
    string id is layer 1's finding, and is skipped.
    """
    members = scenarios.get("scenarios") if isinstance(scenarios, dict) else None
    out: list[Finding] = []
    for i, scenario in enumerate(members if isinstance(members, list) else []):
        if not (
            isinstance(scenario, dict)
            and scenario.get("status") == "rejected"
            and scenario.get("rejected_reason") == "failed_calibration"
        ):
            continue
        sid = _str_or_none(scenario.get("id"))
        if sid is None:
            continue
        problem = _no_failing_verdict(run, world, scenario, sid)
        if problem is not None:
            out.append(
                Finding(
                    run.scenarios,
                    "refs",
                    f"/scenarios/{i}/rejected_reason",
                    f"scenario {sid} is rejected as failed_calibration, but {problem}; that "
                    "reason names an artifact scenario whose calibration verdict has ok false",
                )
            )
    return out


def _no_failing_verdict(run: RunPaths, world: Any, scenario: dict, sid: str) -> str | None:
    """-> why `scenario` has no failing calibration verdict, or None when it has one."""
    kind = scenario_binding_kind(world, scenario) if isinstance(world, dict) else None
    if kind is not None and kind != "artifact":
        return f"it is a {kind} scenario, and calibrate checks only artifact scenarios"
    if not is_safe_segment(sid):
        return "its id is not a safe path segment, so no calibration verdict can be filed for it"
    path = run.calibration(sid)
    where = _run_relative(run, path)
    if not path.is_file():
        return f"it has no calibration verdict ({where})"
    try:
        verdict = read_json(path)
    except ArtifactError:
        return f"its calibration verdict ({where}) does not parse"
    if not isinstance(verdict, dict):
        return f"its calibration verdict ({where}) is not a JSON object"
    if verdict.get("ok") is not False:
        return f"its calibration verdict ({where}) has ok {_ok_words(verdict.get('ok'))}"
    return None


def _ok_words(ok: Any) -> str:
    """How a message shows a verdict's `ok`: true or false, else its shape."""
    return _json(ok) if isinstance(ok, bool) else _shape_name(ok)


def _task_defect_findings(run: RunPaths, world: Any, scenarios: Any) -> list[Finding]:
    """-> a finding on 02-scenarios.json per task_defect rejection with no ruling for it.

    A scenario with status `rejected` and rejected_reason `task_defect` must be
    an artifact scenario with a task_defect on an assertion cause
    (rulings.names_a_task_defect) among its rulings that stand
    (rulings.standing): one in force that no passed fix answered. Read from
    07-rulings.json and 07-fixes/ alone, as gate 4's rule 6 reads them
    (check_rulings), since a removed task's causes leave 07-trials.json. So a
    removal made after a failed fix, after a task_defect ruled after a passed
    fix, or with `--remove` has its ruling, and so has one made before a first
    task_defect asked for a fix, with no `remove` and no fix record. A
    rejection after a passed fix with no task_defect ruled since has none. A
    task whose fix record is not one is check_fixes' to name. The pointer, the
    skipped ids and an unknown binding kind are as in
    _failed_calibration_findings.

    07-rulings.json and 07-fixes/ are read only when a scenario is rejected as
    `task_defect`, so a run with no such rejection is not held to them here. A
    rulings file that is not a rulings document is a UsageError
    (rulings.load), exit 2.
    """
    # rulings imports this module, so importing it at module scope would be a
    # load-time cycle, as in check_rulings.
    from rubrica import rulings

    members = scenarios.get("scenarios") if isinstance(scenarios, dict) else None
    ruled: set[str] | None = None
    records: dict[str, dict] = {}
    unreadable: dict[str, str] = {}
    out: list[Finding] = []
    for i, scenario in enumerate(members if isinstance(members, list) else []):
        if not (
            isinstance(scenario, dict)
            and scenario.get("status") == "rejected"
            and scenario.get("rejected_reason") == "task_defect"
        ):
            continue
        sid = _str_or_none(scenario.get("id"))
        if sid is None:
            continue
        kind = scenario_binding_kind(world, scenario) if isinstance(world, dict) else None
        if kind is not None and kind != "artifact":
            problem = "it is not an artifact scenario"
        else:
            if ruled is None:
                records, unreadable = fixes.records(run)
                stand = rulings.standing(run, rulings.load(run), records=records)
                ruled = {s for (s, _), e in stand.items() if rulings.names_a_task_defect(e)}
            if sid in ruled or sid in unreadable:
                continue
            spent = sid in records and fixes.state(records[sid]) == fixes.PASSED
            since = " since its fix" if spent else ""
            problem = f"07-rulings.json has no task_defect ruling in force for it{since}"
        out.append(
            Finding(
                run.scenarios,
                "refs",
                f"/scenarios/{i}/rejected_reason",
                f"scenario {sid} is rejected as task_defect, but {problem}; that reason records "
                "a gate-4 ruling",
            )
        )
    return out


_PACKAGE_FILES = (
    "task.toml",
    "instruction.md",
    "seed.json",
    "golden.json",
    "provenance.md",
    "tests/expected.json",
    "tests/verify.py",
    "tests/test.sh",
)


def check_suite(run: RunPaths) -> list[Finding]:
    """Each emitted package is complete and addresses a judged scenario.

    A package missing its verifier or its contract is worse than no package: it
    reaches the platform, fails to score, and reads as an agent failure.

    A `rejected` scenario is tolerated here, not reported. emit prunes the
    package for a scenario that stopped qualifying, but nothing orders emit and
    check-refs, so between challenge marking a scenario `rejected` and the next
    emit the package is legitimately still on disk. Reporting it would make
    check-refs dirty in a state the reject path prescribes, and no repair the
    orchestrator dispatched could clear it. See JUDGED_STATUSES.

    **The `.get()` calls below are deliberate, not an inconsistency with this
    module's layer-1 precondition.** Everywhere else this module indexes
    schema-required keys directly, because layer 1 gated the artifact first.
    Here the files being read live under 06-suite/, and nothing orders
    `validate --stage emit` before `check-refs` -- so this is the one place
    where an ungated document can legitimately arrive. Tolerating a missing key
    is what turns that into an ordinary finding instead of a traceback.
    """
    # _scenarios_by_id rather than a bare comprehension: 02-scenarios.json's shape
    # is check_documents' and check_scenarios' to report, never this checker's.
    by_id = _scenarios_by_id(_load(run.scenarios))
    out: list[Finding] = []

    for sid in run.scenario_ids_with_tasks():
        task = run.task_dir(sid)
        for name in _PACKAGE_FILES:
            if not (task / name).is_file():
                out.append(Finding(task, "refs", "", f"emitted package is missing {name}"))

        scenario = by_id.get(sid)
        if scenario is None:
            out.append(Finding(task, "refs", "", f"no scenario named {sid} was proposed"))
        elif _str_or_none(scenario.get("status")) not in JUDGED_STATUSES:
            out.append(
                Finding(
                    task,
                    "refs",
                    "",
                    f"scenario {sid} has status {scenario.get('status')!r} but only a judged "
                    "scenario (active, or rejected after the fact) should have been emitted",
                )
            )

        # _load_object: check_documents names a contract that is not an object.
        contract = _load_object(task / "tests" / "expected.json")
        if contract is not None and contract.get("scenario_id") != sid:
            out.append(
                Finding(
                    task / "tests" / "expected.json",
                    "refs",
                    "/scenario_id",
                    f"contract names scenario {contract.get('scenario_id')} but lives in the "
                    f"task directory for {sid}",
                )
            )
    return out


def reemit(run: RunPaths) -> str:
    """The repair each check_dataset finding names: emit writes the whole dataset again."""
    return f"re-run `rubrica emit --run {run.root} --format aeh`, which writes 06-dataset/ again"


def check_dataset(run: RunPaths) -> list[Finding]:
    """06-dataset/ against its index.json, and against the run it was emitted from.

    `rubrica emit --run RUN --format aeh` writes the dataset as a whole, from the
    run as it was then (emit_aeh.emit_dataset). A run can change after that: a
    pack is changed, an instance is written again, a scenario is rejected. And
    another version of Rubrica may have emitted it. This check names each file
    of the dataset that no longer matches:

    1. index.json, which emit writes last. One that is absent, does not parse,
       or does not map paths inside 06-dataset/ to sha256s is one finding on
       it, and no file is compared with it.
    2. Each file the index lists is there and has the sha256 the index records.
    3. Each file under 06-dataset/ is one the index lists. A __pycache__ and a
       .DS_Store are skipped at any depth (dataset_files): the harness writes
       judge/__pycache__/ when it imports the judge.
    4. The judge's copies of the pack's parse_output.py and target.json have
       the sha256 the manifest's pack.files records now. A copy that differs
       was emitted with an older pack. A copy that the index check already
       names (2, 3) gets no second finding.
    5. The judge's copies of rubrica_judge.py and verify_artifacts.py have the
       bytes of the files this Rubrica ships, the ones emit copies
       (emit_aeh.judge_template). A copy that differs was emitted by another
       version of Rubrica. A copy that the index check already names (2, 3)
       gets no second finding. A suite template folder without the file is a
       UsageError, as it is for emit.
    6. Each case is one emit would write now, by the rules and the functions
       emit_dataset uses: an active artifact scenario with an instance folder
       (active_artifact_instances), an accept challenge verdict
       (emit_harbor.accepted_verdict), and a current, passing calibration
       verdict (calibration_states). A challenge verdict that is not an object
       counts as none, and check_verdicts names its shape. Without a world
       model and a scenario list that are objects, which cases emit writes is
       not known, so this rule is skipped, and those documents' own checks name
       the defect.
    7. The task and the seed in a case's annotations.yaml are its instance's
       task.json and seed.json as they are now. A case with no instance
       folder is rule 6's.
    8. What index.json's built_from records the dataset was built from is the
       run as it is now (_built_from_findings): each pack file's sha256 is the
       one the manifest's pack.files records now, and each case's calibration
       verdict has the sha256 recorded for it. One finding for each pack file
       that changed, on index.json, as a context file or render_input.py
       changes every case. One for each case whose calibration verdict
       changed, on the case. A pack file rule 4 names, and a case rule 6
       names, gets no second finding.

    Every finding names the stale file and ends with the command that writes
    the dataset again (reemit). Nothing when 06-dataset/ does not exist: emit
    has not run with --format aeh, or had no case to write. The check does not
    load the pack, so it does not render each case again: an input that
    render_input would now write another way is found through its seed (7) or
    the pack (8).

    The dataset's files are not in _readable_targets. Only this check reads
    them, a file that does not parse is a finding here, and re-running emit
    repairs it. A file or a folder that exists and cannot be read raises, for
    cli.py's exit 2, as in every checker here.
    """
    if not run.dataset_dir.is_dir():
        return []
    # emit_aeh imports this module, so importing it at module scope would be a
    # load-time cycle, as for smoke in check_report.
    from rubrica.emit_aeh import (
        ANNOTATIONS,
        JUDGE_PACK_FILES,
        JUDGE_TEMPLATE_FILES,
        judge_template,
    )

    repair = reemit(run)

    def stale(path: Path, message: str, pointer: str = "") -> Finding:
        return Finding(path, "refs", pointer, f"{message}; {repair}")

    out, index = _dataset_file_findings(run, stale)
    listed = index["files"] if index is not None else None
    judge_files = _judge_pack_findings(run, stale, listed, JUDGE_PACK_FILES)
    out += judge_files
    out += _judge_template_findings(run, stale, listed, JUDGE_TEMPLATE_FILES, judge_template)
    unwritten: set[str] = set()
    inputs = _emit_case_inputs(run)
    if inputs is not None:
        for sid in run.scenario_ids_with_cases():
            reason = _why_emit_skips_case(run, sid, *inputs)
            if reason is None:
                continue
            unwritten.add(sid)
            out.append(
                stale(run.dataset_case(sid), f"emit would not write the case {sid} now: {reason}")
            )
    out += _annotations_findings(run, stale, ANNOTATIONS)
    if index is not None:
        named = {finding.artifact.name for finding in judge_files}
        out += _built_from_findings(run, stale, index, named, unwritten)
    return out


def _emit_case_inputs(run: RunPaths) -> tuple[set[str], dict[str, str]] | None:
    """-> (active, states) for _why_emit_skips_case, or None when they cannot be known.

    `active` are the active artifact scenarios with an instance folder
    (active_artifact_instances), and `states` each one's calibration state
    (calibration_states). Without a world model and a scenario list that are
    objects, which cases emit writes is not known.
    """
    world, scenarios = _load(run.world_model), _load(run.scenarios)
    if not (isinstance(world, dict) and isinstance(scenarios, dict)):
        return None
    active = {sid for sid, _ in active_artifact_instances(run, world, scenarios)}
    states = {s.scenario_id: s.state for s in calibration_states(run, world, scenarios)}
    return active, states


def _why_emit_skips_case(
    run: RunPaths, sid: str, active: set[str], states: dict[str, str]
) -> str | None:
    """-> why emit would not write `sid`'s case now, or None when it would.

    check_dataset's rule 6, and the one test of it: emit writes the case of an
    active artifact scenario with an instance folder (`active`), an accept
    challenge verdict (emit_harbor.accepted_verdict), and a current, passing
    calibration verdict (`states`, _emit_case_inputs).
    """
    # emit_harbor imports this module, so importing it at module scope would be a
    # load-time cycle, as for emit_aeh in check_dataset.
    from rubrica.emit_harbor import accepted_verdict

    if sid not in active:
        return "it is not an active artifact scenario with an instance folder"
    if accepted_verdict(run, sid)[0] is None:
        # A verdict that is not an object is none to accepted_verdict, and
        # check_verdicts names its shape.
        return "it has no accept challenge verdict"
    if states.get(sid) != CALIBRATION_PASS:
        return "it has no current, passing calibration verdict"
    return None


def _dataset_file_findings(
    run: RunPaths, stale: Callable[..., Finding]
) -> tuple[list[Finding], dict[str, Any] | None]:
    """-> (findings, index.json as read): rules 1 to 3 of check_dataset.

    The index is None when it cannot be used, which is then the one finding:
    no file is compared with an index that cannot be trusted.
    """
    index, problem = _dataset_index(run)
    if index is None:
        return [stale(run.dataset_index, problem)], None
    listed = index["files"]
    out: list[Finding] = []
    for rel, recorded in listed.items():
        path = run.dataset_dir / rel
        actual = current_sha256(path, "a file of 06-dataset")
        if actual is None:
            out.append(stale(path, f"index.json lists {rel}, but 06-dataset/ has no such file"))
        elif actual != recorded:
            out.append(
                stale(
                    path,
                    f"{rel} hashes to {actual}, but index.json records {recorded}: it changed "
                    "after emit wrote it",
                )
            )
    out += [
        stale(run.dataset_dir / rel, f"06-dataset/ holds {rel}, which index.json does not list")
        for rel in dataset_files(run)
        if rel not in listed
    ]
    return out, index


def _judge_pack_findings(
    run: RunPaths,
    stale: Callable[..., Finding],
    listed: dict[str, str] | None,
    names: tuple[str, ...],
) -> list[Finding]:
    """-> rule 4 of check_dataset: each judge copy of a pack file the manifest records otherwise.

    `names` are emit_aeh.JUDGE_PACK_FILES, and `listed` is index.json's files,
    or None. A copy that is absent, or that the index does not list or records
    otherwise, is rule 2's or 3's finding, so it gets no second one here. A
    malformed pack record is check_pack's finding, on the manifest.
    """
    manifest = _load(run.manifest)
    record = manifest.get("pack") if isinstance(manifest, dict) else None
    pack_files = record.get("files") if isinstance(record, dict) else None
    out: list[Finding] = []
    for name in names:
        recorded = pack_files.get(name) if isinstance(pack_files, dict) else None
        if not _is_sha256(recorded):
            continue
        path = run.dataset_judge_dir / name
        rel = path.relative_to(run.dataset_dir).as_posix()
        actual = current_sha256(path, "a file of 06-dataset")
        if actual is None or actual == recorded:
            continue
        if listed is not None and listed.get(rel) != actual:
            continue
        out.append(
            stale(
                path,
                f"{rel} was emitted with an older pack: it hashes to {actual}, but the manifest "
                f"records {recorded} for {run.pack_dir.name}/{name}",
            )
        )
    return out


def _judge_template_findings(
    run: RunPaths,
    stale: Callable[..., Finding],
    listed: dict[str, str] | None,
    names: tuple[str, ...],
    shipped: Callable[[str], Path],
) -> list[Finding]:
    """-> rule 5 of check_dataset: each judge copy of a file that this Rubrica does not ship.

    `names` are emit_aeh.JUDGE_TEMPLATE_FILES, `shipped` is
    emit_aeh.judge_template, which gives the file emit copies for a name, and
    `listed` is index.json's files, or None. A copy that is absent, or that the
    index does not list or records otherwise, is rule 2's or 3's finding, so it
    gets no second one here, and the file this Rubrica ships is not read for
    it. A suite template folder without that file is a UsageError, exit 2: emit
    refuses the folder too, and no re-dispatch repairs it.
    """
    out: list[Finding] = []
    for name in names:
        path = run.dataset_judge_dir / name
        rel = path.relative_to(run.dataset_dir).as_posix()
        actual = current_sha256(path, "a file of 06-dataset")
        if actual is None or (listed is not None and listed.get(rel) != actual):
            continue
        source = shipped(name)
        expected = current_sha256(source, f"the {name} this Rubrica ships")
        if expected is None:
            raise UsageError(
                f"suite template folder {source.parent} has no readable {name}, so "
                f"06-dataset/{rel} cannot be checked against it. Check RUBRICA_SUITE_DIR, or "
                "the installed rubrica/suite package data if it is unset"
            )
        if actual != expected:
            out.append(
                stale(
                    path,
                    f"06-dataset/{rel} is not the {name} this Rubrica ships: the dataset was "
                    "emitted by another version of Rubrica",
                )
            )
    return out


def _annotations_findings(
    run: RunPaths, stale: Callable[..., Finding], annotations_name: str
) -> list[Finding]:
    """-> rule 7 of check_dataset: each case whose annotations copy another task or seed.

    `annotations_name` is emit_aeh.ANNOTATIONS. Only a case with an instance
    folder is compared; one without is rule 6's. An annotations file that is
    missing, does not parse or has no `rubrica` object is layer 1's finding,
    and the index's when it changed after emit.
    """
    instantiated = set(run.scenario_ids_with_instances())
    out: list[Finding] = []
    for sid in run.scenario_ids_with_cases():
        if sid not in instantiated:
            continue
        path = run.dataset_case(sid) / annotations_name
        document = _read_file(path)
        contract = document.get("rubrica") if isinstance(document, dict) else None
        if not isinstance(contract, dict):
            continue
        for key, source in (("task", run.artifact_task(sid)), ("seed", run.seed(sid))):
            if key in contract and not _same_json(contract[key], _read_file(source)):
                out.append(
                    stale(
                        path,
                        f"the {key} in {annotations_name} is not {_run_relative(run, source)} as "
                        "it is now",
                        f"/rubrica/{key}",
                    )
                )
    return out


def _built_from_findings(
    run: RunPaths,
    stale: Callable[..., Finding],
    index: dict[str, Any],
    judge_files: set[str],
    unwritten: set[str],
) -> list[Finding]:
    """-> rule 8 of check_dataset: what index.json's built_from records, against the run now.

    emit records, under built_from, `pack`: the manifest's pack.files as it
    read them, and `calibration`: each case's id -> the sha256 of its
    calibration verdict (emit_aeh._write). An index with no built_from, or one
    that is not that shape, is one finding on index.json. Else:

    - each pack file whose sha256 there is not the one the manifest records
      now, a file added or removed since emit among them, is one finding on
      index.json, unless rule 4 names its judge copy (`judge_files`). A
      malformed pack record in the manifest is check_pack's finding, so the
      pack is not compared then;
    - each case folder whose calibration verdict has another sha256 now, or
      none, is one finding on the case, unless rule 6 names the case
      (`unwritten`). A case the record does not list is rule 3's: none of its
      files is in the index.
    """
    if "built_from" not in index:
        return [
            stale(
                run.dataset_index,
                "index.json records no built_from: 06-dataset/ was emitted by an older Rubrica, "
                "so which pack and calibration verdicts it was built from is not known",
            )
        ]
    built_from = index["built_from"]
    pack_record = built_from.get("pack") if isinstance(built_from, dict) else None
    calibrations = built_from.get("calibration") if isinstance(built_from, dict) else None
    if not (_sha256_map(pack_record) and _sha256_map(calibrations)):
        return [
            stale(
                run.dataset_index,
                "index.json's built_from does not map each pack file and each case to a sha256, "
                "so what 06-dataset/ was built from cannot be checked",
            )
        ]
    out: list[Finding] = []
    manifest = _load(run.manifest)
    record = manifest.get("pack") if isinstance(manifest, dict) else None
    pack_files = record.get("files") if isinstance(record, dict) else None
    if _sha256_map(pack_files):
        for name in sorted(set(pack_record) | set(pack_files)):
            if name in judge_files or pack_record.get(name) == pack_files.get(name):
                continue
            shown = name if name.isprintable() else json.dumps(name)
            out.append(
                stale(
                    run.dataset_index,
                    f"06-dataset/ was emitted with an older pack ({shown} changed)",
                )
            )
    for sid in run.scenario_ids_with_cases():
        if sid in unwritten or sid not in calibrations:
            continue
        verdict = run.calibration(sid)
        if current_sha256(verdict, "a calibration verdict") != calibrations[sid]:
            out.append(
                stale(
                    run.dataset_case(sid),
                    f"the case was emitted from an older calibration of {sid} "
                    f"({_run_relative(run, verdict)} changed)",
                )
            )
    return out


def _sha256_map(value: Any) -> bool:
    """Whether `value` is an object whose every value is a sha256."""
    return isinstance(value, dict) and all(_is_sha256(digest) for digest in value.values())


def _dataset_index(run: RunPaths) -> tuple[dict[str, Any] | None, str]:
    """-> (index.json as read, ""), or (None, why the index cannot be used).

    Usable when it is a regular file that parses to an object whose `files`
    maps each path inside 06-dataset/ (_outside_dataset) to a sha256. Its
    built_from is _built_from_findings' to check.
    """
    path = run.dataset_index
    if not path.is_file():
        return None, "06-dataset/ has no index.json, so the dataset's files cannot be checked"
    try:
        index = read_json(path)
    except ArtifactError as exc:
        return None, str(exc)
    files = index.get("files") if isinstance(index, dict) else None
    if not isinstance(files, dict):
        return None, (
            "index.json is not an object with a files object, so the dataset's files cannot "
            "be checked"
        )
    for rel, digest in files.items():
        if _outside_dataset(run, rel):
            return None, f"index.json lists {_json(rel)}, which is not a path inside 06-dataset/"
        if not _is_sha256(digest):
            return None, (
                f"index.json records {_value_words(digest)} for {rel}, which is not a sha256"
            )
    return index, ""


def _outside_dataset(run: RunPaths, rel: str) -> bool:
    """Whether `rel`, a key of index.json, is not a path inside 06-dataset/.

    A path inside is relative and POSIX, with no empty, `.` or `..` segment and
    no NUL, as each key emit writes is, so joining it to 06-dataset/ stays
    there. A name the OS refuses as too long is outside too, so no check raises
    on it (_name_too_long).
    """
    if not rel or rel.startswith("/") or "\0" in rel:
        return True
    if any(segment in ("", ".", "..") for segment in rel.split("/")):
        return True
    return _name_too_long(run.dataset_dir / rel)


def dataset_files(run: RunPaths) -> list[str]:
    """-> the path under 06-dataset/ of each entry there that is not a folder, sorted.

    check_dataset's listing, and the one smoke records the judge files by
    (trials.judge_digests). index.json at the top is left out: it lists every
    other file, and not itself. A __pycache__ and a .DS_Store are skipped at
    any depth, as intake skips them in a pack (pack.SKIPPED_NAMES): Python
    writes the first beside a module it imports, as the harness does the
    judge, and Finder the second. A link is an entry, and is never followed.
    A folder that cannot be listed is list_dir's UsageError, exit 2. The walk
    keeps a list of the folders it still has to read, as _pack_copy_names
    does, so no depth of folders raises RecursionError.
    """
    names: list[str] = []
    pending = list_dir(run.dataset_dir)
    while pending:
        path = pending.pop()
        if path.name in pack.SKIPPED_NAMES:
            continue
        if path.is_dir() and not path.is_symlink():
            pending += list_dir(path)
        else:
            names.append(path.relative_to(run.dataset_dir).as_posix())
    return sorted(name for name in names if name != run.dataset_index.name)


def _same_json(first: Any, second: Any) -> bool:
    """Whether two values read from JSON are one document: equal keys, values and types.

    Compared as JSON text, so 1, 1.0 and true differ, as they do to the
    verifier, and the order of an object's keys does not matter. A value that
    is UNSET (_read_file), or nested too deep to write, is not the same as
    anything.
    """
    if first is UNSET or second is UNSET:
        return False
    try:
        return json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    except (RecursionError, ValueError, TypeError):
        return False


def _malformed_task_results(task: dict) -> str | None:
    """None if `task["results"]` is shaped well enough for smoke's own functions
    to index directly; otherwise a message naming what is missing.

    check_report's `.get()` tolerance stops at the top of each result: smoke's
    `comparable`, `task_flags`, and `summarize` all index `results`, `role`
    (unconditionally, for every result -- `summarize` checks `result["role"] ==
    "oracle"` before it looks at whether the result was even scored), and
    `reward` (for a scored result) directly, because layer 1 normally guarantees
    they are there. A report that arrives before `validate --stage smoke` has
    run can be missing any of them. This is what turns that into a finding
    naming one task instead of a traceback that names none.
    """
    results = task.get("results")
    if not isinstance(results, list):
        return "results is missing or not a list"
    for result in results:
        if not isinstance(result, dict):
            return "a result is not an object"
        if "role" not in result:
            return "a result has no role"
        # Types too, not only presence: smoke.comparable puts `role` in a set (an
        # array there is unhashable) and task_flags compares `reward` with `>=`
        # (a string there raises), so presence alone still crashed check_report.
        if not isinstance(result["role"], str):
            return "a result's role is not a string"
        if result.get("scored"):
            if "reward" not in result:
                return "a scored result has no reward"
            if not finite_number(result["reward"]):
                return "a scored result's reward is not a finite number"
    return None


def finite_number(value: object) -> bool:
    """Whether `value` is an int or float, not a bool, and neither NaN nor infinite.

    An int too large for a float is not finite: JSON can carry an int of any
    size, and math.isfinite converts it to a float, which raises OverflowError.
    """
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _name_too_long(path: Path) -> bool:
    """Whether the OS refuses `path` as too long a name (ENAMETOOLONG).

    Path.is_file re-raises that errno rather than answering False, so a
    300-character id from an artifact joined into a path escaped a checker as an
    OSError, which cli.py maps to exit 2: a stage defect surfacing as "retrying
    cannot help". Any other OSError (a permission error, say) still raises, since
    that one really is the run's and not the stage's.
    """
    try:
        path.is_file()
    except OSError as exc:
        if exc.errno == errno.ENAMETOOLONG:
            return True
        raise
    return False


def check_report(run: RunPaths) -> list[Finding]:
    """07-report.json against 06-suite/, and its own arithmetic against its results.

    check_all had no report checker, so a report could list a scenario whose
    package emit had pruned and `validate --stage smoke` stayed clean. That became
    reachable when emit started pruning.

    **Status is the distinguisher for the hard case.** A report naming a scenario
    with no package is legitimate when the scenario is `rejected`: challenge marks
    it rejected *after* smoke ran, emit prunes the package, and that record is
    what the honest-hole report ("87%, 3 cells lost to rejected scenarios") is
    built from. Reporting it would make check-refs permanently dirty in a state the
    reject path prescribes, and the only way to clear it would be to delete the
    evidence. An `active` scenario with no package, or an id absent from
    02-scenarios.json, is the real defect: a report over a suite nobody emitted.

    Every recomputed number comes from calling smoke's own functions. A second
    implementation of the arithmetic here would agree today and drift the first
    time a threshold moved -- the per-seam defect class that produced the previous
    build's Critical.

    `.get()` throughout: nothing orders `validate --stage smoke` before
    check-refs, so an ungated report can legitimately arrive. Same exception
    check_suite documents, same reason. That tolerance has to hold all the way
    down to smoke's own functions, not just at this module's boundary: a task
    whose `results` don't have the shape smoke indexes directly is excluded from
    the flag comparison and from the summary/verdict recomputation, via
    `_malformed_task_results`, rather than handed to smoke to crash on. A
    present report that is not even an object gets one whole-document finding
    instead of being silently waved through the way an absent one is.
    """
    from rubrica import smoke

    report = _load(run.report)
    if report is None:
        return []
    if not isinstance(report, dict):
        return [
            Finding(
                run.report,
                "refs",
                "",
                "07-report.json is valid JSON but not an object, so none of its fields "
                "can be checked",
            )
        ]
    out: list[Finding] = []

    def report_finding(pointer: str, message: str) -> None:
        out.append(Finding(run.report, "refs", pointer, message))

    manifest = _load(run.manifest)
    if isinstance(manifest, dict) and report.get("run_id") != manifest.get("run_id"):
        report_finding(
            "/run_id",
            f"report is filed against run {report.get('run_id')!r} but this run is "
            f"{manifest.get('run_id')!r}",
        )

    # _as_list / _str_or_none / _object-style guards through the rest of this
    # function: a truthy non-list `agents` or `tasks`, a non-object `summary`, or
    # an array where an id belongs each raised here before T-250.
    agents = _as_list(report.get("agents"))
    roles = tuple(
        role
        for role in smoke.ROLES
        if role in {_str_or_none(agent.get("role")) for agent in dict_members(agents)}
    )
    for role in smoke.REQUIRED_ROLES:
        if role not in roles:
            report_finding(
                "/agents",
                f"no {role!r} agent ran, so the suite cannot be judged: it is what detects "
                + ("a trivial suite" if role == "weak_baseline" else "broken gold labels"),
            )

    by_id = _scenarios_by_id(_load(run.scenarios))
    emitted = set(run.scenario_ids_with_tasks())

    tasks = dict_members(report.get("tasks"))
    named: list[str] = []
    well_formed_tasks: list[dict] = []
    for i, task in enumerate(tasks):
        sid = task.get("scenario_id")
        named.append(sid)
        scenario = by_id.get(sid) if _hashable(sid) else None
        if scenario is None:
            report_finding(
                f"/tasks/{i}/scenario_id",
                f"the report ran {sid!r}, which no scenario in 02-scenarios.json proposes",
            )
        elif _str_or_none(scenario.get("status")) not in JUDGED_STATUSES:
            report_finding(
                f"/tasks/{i}/scenario_id",
                f"the report ran {sid!r}, whose status is {scenario.get('status')!r}; only a "
                "judged scenario (active, or rejected after the fact) should have been emitted",
            )
        elif sid not in emitted and scenario.get("status") != "rejected":
            report_finding(
                f"/tasks/{i}/scenario_id",
                f"the report ran {sid!r} but it has no emitted package; a report over a suite "
                "that was never emitted describes nothing",
            )

        declared = {
            role for r in dict_members(task.get("results")) if _hashable(role := r.get("role"))
        }
        for role in roles:
            if role not in declared:
                report_finding(
                    f"/tasks/{i}/results",
                    f"{role} is declared in /agents but produced no result for {sid!r}, so its "
                    "mean is taken over a different task set than the other roles",
                )
        malformed = _malformed_task_results(task)
        if malformed is not None:
            report_finding(
                f"/tasks/{i}/results",
                f"{malformed}, so this task cannot be checked against smoke's own "
                "arithmetic; excluded from the flag and summary recomputation below "
                "rather than crashing it",
            )
            continue
        well_formed_tasks.append(task)

        expected_pass, expected_fail = smoke.task_flags(task, roles)
        for key, value in (("all_pass", expected_pass), ("all_fail", expected_fail)):
            if task.get(key) is not value:
                report_finding(
                    f"/tasks/{i}/{key}",
                    f"declared {task.get(key)!r} but the results say {value!r}",
                )

    # key=str: `named` can hold None for a task with no scenario_id (already
    # reported above, via the ghost-scenario branch), and None does not compare
    # against str -- sorting the raw set would raise before that finding's
    # message could be read.
    named = [sid for sid in named if _hashable(sid)]
    for sid in sorted(set(named), key=str):
        if named.count(sid) > 1:
            report_finding(
                "/tasks",
                f"scenario {sid!r} appears more than once, which doubles its weight in every "
                "mean the summary reports",
            )
    for sid in sorted(emitted - set(named)):
        report_finding(
            "/tasks",
            f"the emitted package for {sid!r} was never run: the suite ships a task nothing "
            "has executed",
        )

    expected_summary = smoke.summarize(well_formed_tasks, roles)
    declared_summary = report.get("summary")
    if not isinstance(declared_summary, dict):
        declared_summary = {}
    for key, value in expected_summary.items():
        if declared_summary.get(key) != value:
            report_finding(
                f"/summary/{key}",
                f"declared {declared_summary.get(key)!r} but the results give {value!r}",
            )

    expected_verdict = smoke.verdict_for(well_formed_tasks, expected_summary, roles)
    if report.get("verdict") != expected_verdict:
        report_finding(
            "/verdict",
            f"declared {report.get('verdict')!r} but the results give {expected_verdict!r}; the "
            "verdict is the number a human reads first",
        )
    return out


# The repair for every check_replay and check_trials finding but check_trials'
# first: smoke writes the replay, the trials report and the failure list again.
_SMOKE_AGAIN = "run rubrica smoke again"


def check_replay(run: RunPaths) -> list[Finding]:
    """07-replay.json against 06-dataset/, and each `ok` in it against its scores.

    smoke writes the replay (replay.replay_run). This check names:

    1. A replay that does not parse, or is not an object: one finding, and
       nothing else is checked.
    2. Each case of 06-dataset/ the replay does not list: "the replay for
       {sid} was never run".
    3. Each probe whose `ok` is not what its three scores give
       (replay.probe_ok, the function smoke used).
    4. A top `ok` that is not true exactly when every probe's `ok` is true.
       A probe's `ok` that is not a boolean counts as false.
    5. A `dataset_index_sha256` that is not the sha256 of 06-dataset/index.json
       now: the replay is of another dataset.
    6. Each probe whose `ok` is not true (replay_differences): the shipped
       judge or the pack's round trip does not score it as Rubrica's scorer
       does. A replay that is not ok never passes, so the honest `ok: false`
       smoke writes is a finding too, until the judge or the pack is fixed.

    `.get()` throughout, as in check_report: nothing orders `validate --stage
    smoke` before check-refs. The replay is not in _readable_targets, as
    06-dataset's files are not: only this check reads it, and re-running smoke
    repairs it. Nothing when there is no 07-replay.json.
    """
    if not run.replay_report.is_file():
        return []
    # replay imports this module, so importing it at module scope would be a
    # load-time cycle, as for smoke in check_report.
    from rubrica.replay import probe_ok

    path = run.replay_report

    def on_replay(pointer: str, message: str) -> Finding:
        return Finding(path, "refs", pointer, message)

    try:
        report = read_json(path)
    except ArtifactError as exc:
        return [on_replay("", f"{exc}; {_SMOKE_AGAIN}")]
    if not isinstance(report, dict):
        return [
            on_replay(
                "", f"{path.name} is {_shape_name(report)}, not a JSON object; {_SMOKE_AGAIN}"
            )
        ]
    out: list[Finding] = []
    cases = dict_members(report.get("cases"))
    listed = {case.get("scenario_id") for case in cases if _hashable(case.get("scenario_id"))}
    for sid in run.scenario_ids_with_cases():
        if sid not in listed:
            out.append(on_replay("/cases", f"the replay for {sid} was never run"))
    every = True
    for i, case in enumerate(cases):
        for j, probe in enumerate(dict_members(case.get("probes"))):
            declared = probe.get("ok")
            every = every and declared is True
            ok = probe_ok(probe.get("calibrated"), probe.get("rescored"), probe.get("judged"))
            if declared is not ok:
                out.append(
                    on_replay(
                        f"/cases/{i}/probes/{j}/ok",
                        f"{case.get('scenario_id')}'s probe {probe.get('name')} is ok "
                        f"{_ok_words(declared)}, but its three scores give {_json(ok)}",
                    )
                )
    if report.get("ok") is not every:
        out.append(
            on_replay(
                "/ok",
                f"the replay is ok {_ok_words(report.get('ok'))}, but its probes give "
                f"{_json(every)}",
            )
        )
    current = current_sha256(run.dataset_index, "06-dataset/index.json")
    if report.get("dataset_index_sha256") != current:
        out.append(
            on_replay(
                "/dataset_index_sha256",
                f"the replay predates the current 06-dataset; {_SMOKE_AGAIN}",
            )
        )
    return out + _not_ok_probes(run, report)


def replay_differences(run: RunPaths) -> list[Finding]:
    """-> check_replay's rule 6 alone: a finding for each probe of 07-replay.json that is not ok.

    Nothing when there is no 07-replay.json, or when it does not parse or is
    not an object: check_replay names that.
    """
    if not run.replay_report.is_file():
        return []
    try:
        report = read_json(run.replay_report)
    except ArtifactError:
        return []
    return _not_ok_probes(run, report) if isinstance(report, dict) else []


def _not_ok_probes(run: RunPaths, report: dict) -> list[Finding]:
    """-> a finding on 07-replay.json for each probe whose `ok` is not true, at its `ok`.

    An `ok` that is not a boolean counts as false, as in check_replay's rule 4.
    """
    out: list[Finding] = []
    for i, case in enumerate(dict_members(report.get("cases"))):
        for j, probe in enumerate(dict_members(case.get("probes"))):
            if probe.get("ok") is not True:
                out.append(
                    Finding(
                        run.replay_report,
                        "refs",
                        f"/cases/{i}/probes/{j}/ok",
                        f"the replay of {case.get('scenario_id')}'s probe {probe.get('name')} is "
                        "not ok: the shipped judge or the pack's round trip disagrees with "
                        f"Rubrica's scorer; fix it, then {_SMOKE_AGAIN}",
                    )
                )
    return out


def check_trials(run: RunPaths) -> list[Finding]:
    """07-trials.json and 07-failures.md against 07-trials/, 06-dataset/ and the run.

    smoke writes both (trials.score_trials) whenever a trial is stored. Gate 4
    rules on the causes the report lists, so the report must be the one smoke
    would write from what is on disk now. Each finding is on 07-trials.json
    but the last:

    1. A stored trial, and no 07-trials.json: one finding, and nothing else.
    2. A report that does not parse, or is not a trials report
       (schema/trials-0.1.json): one finding, and nothing else.
    3. A `run_id` that is not the manifest's.
    4. A `dataset_index_sha256` or `judge_sha256` that is not what 06-dataset/
       holds now: one finding, since a judge that changed changes index.json too.
    5. A case of 06-dataset/ with no task, and a task that is not a case.
    6. A trial a case's task lists that is not stored, and a stored trial of
       the case it does not list.
    7. A task's `scored`, `unscored`, `mean` or `pass_k` that its trials'
       values do not give (trials.task_summary, the function smoke used).
    8. A trial whose `causes` are not the causes that list it.
    9. A 07-failures.md that is missing, or is not trials.render_failures of
       the report, on 07-failures.md.

    A report checked against the stored trials, not their contents: a trial
    whose input or files no longer match is check_stored_trials'. Nothing when
    there is no 07-trials.json and no stored trial. As the replay, the report
    is not in _readable_targets: only this check reads it, and re-running smoke
    repairs it. A file of it that cannot be read is exit 2.
    """
    # trials imports this module, so importing it at module scope would be a
    # load-time cycle, as for replay in check_replay.
    from rubrica import harness_runs, trials

    path = run.trials_report
    stored = run.stored_trials()
    if not path.is_file():
        if not stored:
            return []
        return [
            Finding(
                path,
                "refs",
                "",
                "07-trials/ holds imported trials, but 07-trials.json does not exist; run "
                f"rubrica smoke --run {run.root}",
            )
        ]

    def on_report(pointer: str, message: str) -> Finding:
        return Finding(path, "refs", pointer, f"{message}; {_SMOKE_AGAIN}")

    why = trials.schema_problem(path, "trials")
    if why is not None:
        return [on_report("", f"{path.name} is not a trials report: {why}")]
    report = read_json(path)
    out: list[Finding] = []
    manifest = _load(run.manifest)
    if isinstance(manifest, dict) and report["run_id"] != manifest.get("run_id"):
        out.append(
            on_report(
                "/run_id",
                f"{path.name} is filed against run {report['run_id']}, but this run is "
                f"{manifest.get('run_id')}",
            )
        )
    current = current_sha256(run.dataset_index, "06-dataset/index.json")
    older = [
        key
        for key, now in (
            ("dataset_index_sha256", current),
            ("judge_sha256", trials.judge_digests(run)),
        )
        if not _same_json(report[key], now)
    ]
    if older:
        out.append(on_report(f"/{older[0]}", f"{path.name} scored an older 06-dataset"))
    cases = run.scenario_ids_with_cases()
    listed = [task["scenario_id"] for task in report["tasks"]]
    for sid in cases:
        if sid not in listed:
            out.append(
                on_report("/tasks", f"{path.name} has no task for {sid}, a case of 06-dataset")
            )
    by_case: dict[str, list[str]] = {}
    for trial_id, sid in stored:
        by_case.setdefault(sid, []).append(trial_id)
    for i, task in enumerate(report["tasks"]):
        out += _task_findings(path.name, task, f"/tasks/{i}", cases, by_case, on_report)
    expected = trials.render_failures(report).encode("utf-8")
    if harness_runs.read_regular(run.failures) != expected:
        out.append(
            Finding(
                run.failures,
                "refs",
                "",
                f"{run.failures.name} does not match {path.name}; {_SMOKE_AGAIN}",
            )
        )
    return out


def _task_findings(
    name: str,
    task: dict,
    at: str,
    cases: list[str],
    by_case: dict[str, list[str]],
    on_report: Callable[[str, str], Finding],
) -> list[Finding]:
    """-> check_trials' rules 5 to 8 for one task of 07-trials.json, a valid trials report.

    `at` is the task's pointer, `cases` the cases of 06-dataset/, and `by_case`
    the stored trial ids of each case. Only a task that is a case is held to
    the stored trials: a task that is not is named, and that is its finding.
    """
    from rubrica import trials

    sid = task["scenario_id"]
    out: list[Finding] = []
    if sid not in cases:
        out.append(
            on_report(
                f"{at}/scenario_id",
                f"{name} has a task for {sid}, which is not a case of 06-dataset",
            )
        )
    else:
        listed = [trial["trial_id"] for trial in task["trials"]]
        stored = by_case.get(sid, [])
        for j, trial_id in enumerate(listed):
            if trial_id not in stored:
                out.append(
                    on_report(
                        f"{at}/trials/{j}",
                        f"{name} lists trial {trial_id} of {sid}, which is not stored in "
                        "07-trials/",
                    )
                )
        for trial_id in stored:
            if trial_id not in listed:
                out.append(
                    on_report(
                        f"{at}/trials",
                        f"trial {trial_id} of {sid} is stored in 07-trials/, but {name} does not "
                        "list it",
                    )
                )
    summary = trials.task_summary([trial["value"] for trial in task["trials"]])
    for key, value in summary.items():
        if not _same_json(task[key], value):
            out.append(
                on_report(
                    f"{at}/{key}",
                    f"{sid}'s {key} is {_json(task[key])}, but its trials give {_json(value)}",
                )
            )
    for j, trial in enumerate(task["trials"]):
        listing = [
            cause["id"]
            for cause in task["causes"]
            if any(entry["trial_id"] == trial["trial_id"] for entry in cause["trials"])
        ]
        if sorted(trial["causes"]) != sorted(listing):
            out.append(
                on_report(
                    f"{at}/trials/{j}/causes",
                    f"trial {trial['trial_id']} of {sid} lists the causes "
                    f"{_cause_ids(trial['causes'])}, but the causes that list it are "
                    f"{_cause_ids(listing)}",
                )
            )
    return out


def _cause_ids(ids: list[str]) -> str:
    return ", ".join(ids) or "none"


def check_stored_trials(run: RunPaths) -> list[Finding]:
    """Each stored trial of a case of 06-dataset/ that no longer matches, on its trial.json.

    A trial no longer matches when it answered an earlier input.yaml than its
    case's now, or an earlier file of its case but annotations.yaml, or when a
    stored file is not the one the import copied (trials.read_stored, the check
    smoke scores with). Apart from check_trials, so that `rubrica rule` can
    hold the report to rules 1-9 while a stale trial waits to be run or
    imported again. A trial.json that is not a trial record (trials.trial_record)
    is not checked: `validate --stage smoke` names it, and smoke scores it as a
    trial with no score. Stored trials of a case that is no longer in
    06-dataset/, a task removed since, are not checked either: the report
    leaves them out.

    A trial is named only while 07-trials.json is absent or not a trials report
    (check_trials names it), or lists the trial with a value. Once smoke scores
    again, the report gives such a trial no score, for the same reason, and
    check_rulings' null-trial rule names it on the same trial.json: a second
    line there would say the same thing. A stored file that cannot be read is
    exit 2.
    """
    from rubrica import trials

    report = trials_report(run)
    # None: no report scores the trials, so each one that no longer matches is named.
    scored: set[tuple[str, str]] | None = None
    if report is not None:
        scored = {
            (trial["trial_id"], task["scenario_id"])
            for task in report["tasks"]
            for trial in task["trials"]
            if trial["value"] is not None
        }
    cases = set(run.scenario_ids_with_cases())
    out: list[Finding] = []
    for trial_id, sid in run.stored_trials():
        if sid not in cases or (scored is not None and (trial_id, sid) not in scored):
            continue
        record, _ = trials.trial_record(run, trial_id, sid)
        if record is None:
            continue
        stale = trials.read_stored(run, trial_id, sid, record).stale
        if stale is not None:
            out.append(
                Finding(
                    run.trial(trial_id, sid),
                    "refs",
                    "",
                    f"trial {trial_id} of {sid} is out of date: {stale}",
                )
            )
    return out


def trials_report(run: RunPaths) -> dict | None:
    """-> 07-trials.json, or None when it is absent, does not parse or is not a trials report.

    check_trials names a report that is not one. A report that cannot be read
    is exit 2. The one reading, for check_stored_trials, check_rulings and gate
    4's brief (brief.py).
    """
    from rubrica import trials

    path = run.trials_report
    if not path.is_file() or trials.schema_problem(path, "trials") is not None:
        return None
    return read_json(path)


def check_rulings(run: RunPaths) -> list[Finding]:
    """Gate 4's rules: an imported trial for each artifact task, and a ruling on each cause.

    smoke scores the imported trials into 07-trials.json, and a human rules on
    each cause it lists with `rubrica rule`, into 07-rulings.json (rulings.py).
    The rules:

    1. Each active artifact scenario (active_artifact_scenarios) with no stored
       trial, on 07-trials.json (untried_tasks). The text says what it lacks: a
       trial; a case in 06-dataset/ and a trial; or an instance, a case and a
       trial, as a duplicate made active after a rejection does.
    2. Each trial the report gives no score, on its trial.json: smoke's line
       (trials.null_trial_finding), in this layer.
    3. A report scored with another pack than the run's now (its pack_sha256 is
       not trials.pack_digest), or on a run whose manifest records no pack: one
       finding on its pack_sha256 that says to score again first
       (rulings.scored_an_earlier_pack), before the lines of rule 2. Otherwise,
       each cause the report lists with no ruling that stands
       (rulings.standing), at the cause. A cause whose ruling in force a passed
       fix answered is named only once the report is current again
       (_trials_current): until the fixed task is challenged, calibrated,
       emitted and smoked, the report scores the task as it was, and the fix
       record's line names the steps (check_fixes). Its line says the
       fix answered the ruling, and gives the reason. `rubrica rule` refuses a
       ruling on a report of an earlier pack, or on one that is not current, so
       its causes are not named then: "rule it" would be advice that rule
       refuses.
    4. A task_defect in force on a cause that is not an assertion cause, at the
       ruling. `rubrica rule` refuses one, so the file was edited by hand; the
       ruling is named, not a fix or a removal (rule 6).
    5. A pack_defect in force, at the ruling: while the report still lists its
       cause, it never passes. A report scored with another pack than the
       run's now, or a run whose manifest records no pack, says to score
       again first. Then a ruling made on the pack the report scored says to
       fix the pack, and one made on an earlier pack says to rule again.
    6. A task_defect on an assertion cause (rulings.names_a_task_defect) that
       stands on a scenario that is still active, by what the task's
       task_defects ask for (rulings.task_defects, _task_defect_finding):
       6a. FIX, at the ruling: fix the task once, with rubrica fix-start, an
           rb-instantiate dispatch with RUBRICA_FIX=1 and rubrica fix-check;
       6b. CHECK, at the fix record, once for the task: the fix is open, so
           check it with rubrica fix-check;
       6c. REMOVE after a failed check, at the fix record, once for the task:
           remove the task, or, when that would remove the run's last artifact
           task (rulings.removal_empties_the_run), say that no command can;
       6d. REMOVE otherwise, at the ruling: remove the task. A ruling made with
           `--remove` says the task is removed without a fix, and one made
           after a passed fix says it was ruled after its fix.
       A task whose fix record is not one (fixes.FixUnreadable) gets no rule-6
       line: check_fixes names the record.

    Rules 4 and 5 read only the rulings in force on a cause the report lists. A
    ruling on a cause it no longer lists, a pack fixed since, is history. Rule
    6 reads every ruling that stands, listed or not: the removal and a fix
    under way or done rest on the ruling, not on the report
    (rulings.task_defects, the same rulings), so a re-score that no longer
    finds the cause does not pass gate 4 while the task is still active. A fix
    answers what the trials show, so a task with no fix record and no
    task_defect on a cause the report lists asks for nothing: 6a names no
    such task. A ruling a passed fix spent asks for nothing, and its cause,
    once the report no longer lists it, is history.

    Nothing when 07-trials.json is absent, does not parse or is not a trials
    report: until real runs are imported there is nothing to rule on, and
    check_trials names a report that is not one. A 07-rulings.json that is not
    a rulings document is a UsageError (rulings.load), exit 2: a person wrote
    it.
    """
    # rulings and trials import this module, so importing them at module scope
    # would be a load-time cycle, as for replay in check_replay.
    from rubrica import rulings, trials

    report = trials_report(run)
    if report is None:
        return []
    entries = rulings.load(run)
    force = rulings.in_force(entries)
    records, unreadable = fixes.records(run)
    stand = rulings.standing(run, entries, records=records)
    out = untried_tasks(run)
    pack_now = _current_pack_digest(run)
    earlier = report["pack_sha256"] != pack_now
    # _trials_current, read once, and only for a cause whose ruling a passed fix spent.
    current: bool | None = None
    if earlier:
        message = rulings.scored_an_earlier_pack(run)
        out.append(Finding(run.trials_report, "refs", "/pack_sha256", message))
    kinds: dict[tuple[str, str], str] = {}
    for i, task in enumerate(report["tasks"]):
        sid = task["scenario_id"]
        for trial in task["trials"]:
            if trial["value"] is None:
                out.append(
                    trials.null_trial_finding(
                        run, trial["trial_id"], sid, trial["error"], layer="refs"
                    )
                )
        for j, cause in enumerate(task["causes"]):
            pair = (sid, cause["id"])
            kinds[pair] = cause["kind"]
            if earlier or pair in stand:
                continue
            spent = force.get(pair)
            if spent is not None:
                if current is None:
                    current = _trials_current(run)
                if not current:
                    continue
            since = (
                ""
                if spent is None
                else f" since its fix (the fix answered task_defect: {spent['reason']})"
            )
            out.append(
                Finding(
                    run.trials_report,
                    "refs",
                    f"/tasks/{i}/causes/{j}",
                    f"the cause {cause['id']} of {sid} has no ruling{since}; rule it with "
                    f"rubrica rule --run {run.root} --scenario {sid} --cause {cause['id']} "
                    f"--ruling {'|'.join(rulings.RULINGS)} --reason TEXT",
                )
            )
    return out + _ruling_findings(
        run, report, entries, stand, kinds, pack_now, records, set(unreadable)
    )


def _trials_current(run: RunPaths) -> bool:
    """-> whether 07-trials.json scores the run as it is now.

    The report is what smoke would write from 06-dataset/ and the stored trials
    (check_trials), and 06-dataset/ is what emit would write from the run
    (check_dataset): the test rulings.record makes before it records a ruling
    (its out-of-date refusals). After a passed fix, 06-dataset/ holds the task
    as it was until it is challenged, calibrated and emitted again, and the
    report scores that dataset until smoke has run again.
    """
    return not check_trials(run) and not check_dataset(run)


def untried_tasks(run: RunPaths) -> list[Finding]:
    """-> check_rulings' rule 1: each active artifact scenario with no stored trial.

    The one source of these tasks and their texts, for check_rulings and gate
    4's brief (brief.py), so both name the same tasks in the same words.
    """
    tried = {sid for _, sid in run.stored_trials()}
    cases = set(run.scenario_ids_with_cases())
    instances = set(run.scenario_ids_with_instances())
    out: list[Finding] = []
    for sid, _ in active_artifact_scenarios(_load(run.world_model), _load(run.scenarios)):
        if sid in tried:
            continue
        if sid in cases:
            message = (
                f"the artifact task {sid} has no imported trial; run its case with the harness "
                "and import it with rubrica smoke --runs"
            )
        elif sid in instances:
            message = (
                f"the artifact task {sid} has no case in 06-dataset and no trial; run rubrica "
                f"emit --run {run.root} --format aeh, then run its case with the harness and "
                "import it"
            )
        else:
            message = (
                f"the artifact task {sid} has no instance, no case in 06-dataset and no trial; "
                "dispatch rb-instantiate and rb-challenge for it, run rubrica calibrate --run "
                f"{run.root} and rubrica emit --run {run.root} --format aeh, then run its case "
                "with the harness and import it"
            )
        out.append(Finding(run.trials_report, "refs", "", message))
    return out


def _ruling_findings(
    run: RunPaths,
    report: dict,
    entries: list[dict],
    stand: dict[tuple[str, str], dict],
    kinds: dict[tuple[str, str], str],
    pack_now: str | None,
    records: dict[str, dict],
    unreadable: set[str],
) -> list[Finding]:
    """-> check_rulings' rules 4 to 6, at each ruling that stands.

    `entries` is rulings.load's, `stand` is rulings.standing of them, and
    `kinds` is {(scenario id, cause id): the cause's kind} for each cause of
    the report. Rules 4 and 5 read a ruling only when its cause is in `kinds`.
    `pack_now` is the run's pack digest now, or None when the manifest gives
    none (_current_pack_digest). `records` are the fix records that are ones,
    and `unreadable` the scenario ids of those that are not (fixes.records):
    such a task gets no rule-6 line.
    """
    from rubrica import rulings, trials

    ruled = [
        (i, entry)
        for i, entry in enumerate(entries)
        if stand.get((entry["scenario_id"], entry["cause_id"])) is entry
    ]
    asks = {
        defect.scenario_id: defect.action
        for defect in rulings.task_defects(run, entries, records=records)
    }
    active = _active_ids(run)
    out: list[Finding] = []
    for i, entry in ruled:
        sid, cause, ruling = entry["scenario_id"], entry["cause_id"], entry["ruling"]
        listed = (sid, cause) in kinds
        if listed and ruling == rulings.TASK_DEFECT and kinds[(sid, cause)] != trials.ASSERTION:
            message = rulings.not_an_assertion_cause(cause)
        elif rulings.names_a_task_defect(entry) and sid in active:
            # A task with no ask has a task_defect on a cause that is gone and no
            # fix: history (rulings.task_defects).
            if sid in unreadable or sid not in asks:
                continue
            finding = _task_defect_finding(run, i, entry, asks[sid], entries, records)
            # 6b and 6c are one line for the task, at its record.
            if finding not in out:
                out.append(finding)
            continue
        elif not listed:
            continue
        elif ruling == rulings.PACK_DEFECT and report["pack_sha256"] != pack_now:
            message = (
                f"{sid} {cause} is ruled a pack defect, and {rulings.scored_an_earlier_pack(run)}"
            )
        elif ruling == rulings.PACK_DEFECT and entry["pack_sha256"] == pack_now:
            message = (
                f"{sid} {cause} is ruled a pack defect; fix the pack with rubrica repack, then "
                "run rubrica calibrate, rubrica emit --format aeh and rubrica smoke"
            )
        elif rulings.to_rule_again(entry, report["pack_sha256"]):
            message = rulings.found_after_the_pack_changed(sid, cause)
        else:
            continue
        out.append(Finding(run.rulings, "refs", f"/rulings/{i}", message))
    return out


def _task_defect_finding(
    run: RunPaths,
    i: int,
    entry: dict,
    action: str,
    entries: list[dict],
    records: dict[str, dict],
) -> Finding:
    """-> check_rulings' rule 6 line for `entry`, entry `i` of `entries`, a task_defect that stands.

    `action` is what the task's task_defects ask for (rulings.task_defects),
    and `records` are the run's fix records by scenario id. Each action is
    named on its own, so no other action gets the removal text:

    - FIX (6a), at the ruling: fix the task once.
    - CHECK (6b), at the record: the fix is open; check it.
    - REMOVE after a failed check (6c), at the record: remove the task, or say
      that no command can when it is the run's last artifact task
      (rulings.removal_empties_the_run, over `entries`).
    - REMOVE otherwise (6d), at the ruling: remove the task. A ruling made with
      `--remove` says it is removed without a fix, and one made after a passed
      fix says so.

    Any other action is a bug, and raises ValueError.
    """
    from rubrica import rulings

    sid, cause = entry["scenario_id"], entry["cause_id"]
    record = records.get(sid)
    state = None if record is None else fixes.state(record)
    remove_it = (
        f"remove it: dispatch rb-score with RUBRICA_REJECT={sid}, then propose-seal and "
        "score-seal, then rubrica emit --format aeh and rubrica smoke"
    )
    if action == rulings.FIX:
        return Finding(
            run.rulings,
            "refs",
            f"/rulings/{i}",
            f"{sid} is ruled a task defect ({cause}); fix it once: run rubrica fix-start --run "
            f"{run.root} --scenario {sid}, dispatch rb-instantiate for {sid} with RUBRICA_FIX=1, "
            f"then run rubrica fix-check --run {run.root} --scenario {sid}",
        )
    if action == rulings.CHECK:
        return Finding(
            run.fix(sid),
            "refs",
            "/check",
            f"the fix of {sid} is open; dispatch rb-instantiate for {sid} with RUBRICA_FIX=1 if "
            f"it has not run, then run rubrica fix-check --run {run.root} --scenario {sid}",
        )
    if action == rulings.REMOVE and record is not None and state == fixes.FAILED:
        if rulings.removal_empties_the_run(run, entries, records=records):
            remove_it = rulings.LAST_TASK_UNSUPPORTED
        first = record["check"]["problems"][0]
        message = f"the fix of {sid} failed its check ({first}); {remove_it}"
        return Finding(run.fix(sid), "refs", "/check", message)
    if action == rulings.REMOVE:
        if state == fixes.PASSED:
            why = " after its fix"
        elif entry.get("remove"):
            why = " to remove without a fix"
        else:
            why = ""
        message = f"{sid} is ruled a task defect ({cause}){why}; {remove_it}"
        return Finding(run.rulings, "refs", f"/rulings/{i}", message)
    raise ValueError(f"unknown task_defect action {action!r} for {sid}")


def _current_pack_digest(run: RunPaths) -> str | None:
    """-> trials.pack_digest, or None when the manifest gives no digest: none is known."""
    from rubrica import trials

    try:
        return trials.pack_digest(run)
    except (UsageError, ArtifactError):
        return None


def check_fixes(run: RunPaths) -> list[Finding]:
    """Each fix record under 07-fixes/ against what it says, and its task's instance after it.

    `rubrica fix-start` writes 07-fixes/<sid>/ (fixes.py) under a temporary name
    and renames it last, and `rubrica fix-check` records the check. Each
    finding is on the record's fix.json, but those of rules 5 and 6:

    1. A folder whose fix.json is missing, does not parse, or is not a fix
       record by the schema (fixes.FixUnreadable): one finding, and nothing
       else of it. Gate 4's rule 6 says nothing of its task (check_rulings).
    2. A record whose scenario_id is not its folder's name.
    3. Each answer that is not the 07-rulings.json entry it names
       (rulings.answers_its_ruling): the task_defect on its cause, of its
       scenario, with its stamp and reason.
    4. Each copy under before/ whose sha256 is not the one the record gives,
       or that is gone.
    5. After a passed fix, each own file of the instance (fixes.OWN_FILES)
       that is not what the check recorded, at the file: a task gets one fix.
    6. After a failed fix, each own file that is not the copy before the fix,
       and each one the copy lacks, at the file, then the challenge verdict
       when it is not the copy's (_fixed_instance_findings): fix-check puts
       the copy back. check_all gives these even while a file does not parse
       (failed_fix_findings).
    7. A passed fix of an active task that emit leaves out for good, for a
       reject or re-seed verdict or a calibration that fails
       (_why_a_fixed_task_is_left_out): one finding, at the record's check,
       that says to reject the task. Else one that is not finished, by the
       task's own state (_unfinished_fix): one finding there that names the
       first step left. Gate 4's other rules find nothing in either state
       (rule 3 waits for the re-score), so without it gate 4 would read clear.
       A task no longer active has nothing to finish, and once rb-score has
       rejected it, nothing to reject.

    An open fix's instance is not held to anything: the fix may be under way.
    fix-start's temporary folder is no record (fixes.fixed_ids). Nothing when
    07-fixes/ is absent. 07-rulings.json is read only when a record is, and
    one that is not a rulings document is a UsageError (rulings.load), exit 2.
    A folder or file of a record that cannot be read is exit 2 too.
    """
    # rulings imports this module, so importing it at module scope would be a
    # load-time cycle, as in check_rulings.
    from rubrica import rulings

    records, unreadable = fixes.records(run)
    entries = rulings.load(run) if records else []
    # Read once, and only for a passed fix: the active ids, and what _unfinished_fix reads.
    active: set[str] | None = None
    seen: dict[str, Any] = {}
    out: list[Finding] = []
    for sid in sorted(records.keys() | unreadable.keys()):
        path = run.fix(sid)
        if sid in unreadable:
            message = f"07-fixes/{sid} is not a fix record: {unreadable[sid]}"
            out.append(Finding(path, "refs", "", message))
            continue
        record = records[sid]
        if record["scenario_id"] != sid:
            message = f"it names {record['scenario_id']}, not {sid}"
            out.append(Finding(path, "refs", "/scenario_id", message))
        for k, answer in enumerate(record["answered"]):
            if not rulings.answers_its_ruling(entries, sid, answer):
                message = (
                    f"answer {k} is 07-rulings.json entry {answer['index']}, which is not the "
                    f"task_defect on {answer['cause_id']} recorded at {answer['recorded_at']}"
                )
                out.append(Finding(path, "refs", f"/answered/{k}", message))
        for name, digest in record["before"].items():
            now = current_sha256(run.fix_before(sid) / name, "a fix's copy")
            if now != digest:
                why = "it is gone" if now is None else "its sha256 changed"
                message = f"before/{name} is not the copy fix-start made ({why})"
                out.append(Finding(path, "refs", _json_pointer(["before", name]), message))
        out += _fixed_instance_findings(run, sid, record)
        if fixes.state(record) != fixes.PASSED:
            continue
        if active is None:
            active = _active_ids(run)
        if sid not in active:
            continue
        if "emit" not in seen:
            seen["emit"] = _emit_case_inputs(run)
        inputs = seen["emit"]
        why = None if inputs is None else _why_a_fixed_task_is_left_out(run, sid, inputs)
        if why is not None:
            message = (
                f"the fix of {sid} passed, but {why}; a fixed task gets no second change: "
                "reject it: dispatch rb-score with the rejection quoted from its verdict, then "
                f"run rubrica propose-seal --run {run.root} and rubrica score-seal --run "
                f"{run.root} --round N, then rubrica emit --run {run.root} --format aeh and "
                f"rubrica smoke --run {run.root}"
            )
            out.append(Finding(path, "refs", "/check", message))
            continue
        steps = _unfinished_fix(run, sid, seen)
        if steps is not None:
            message = f"the fix of {sid} passed; finish it: {steps}"
            out.append(Finding(path, "refs", "/check", message))
    return out


def _why_a_fixed_task_is_left_out(
    run: RunPaths, sid: str, inputs: tuple[set[str], dict[str, str]]
) -> str | None:
    """-> why emit leaves `sid`'s fixed task out for good, as a clause, or None.

    Of the reasons emit would not write the case now (_why_emit_skips_case,
    over `inputs`), the ones that running the steps again does not change: a
    challenge verdict that is reject or re-seed, and a current calibration
    verdict that fails. A fixed task gets no re-seed and no calibration repair:
    the fix was its one change, so it is rejected, by rb-orchestrate's
    challenge path (B9). None for every other reason: no verdict, a
    calibration out of date, and a task that is not active are _unfinished_fix's
    or no fix's.
    """
    active, states = inputs
    if _why_emit_skips_case(run, sid, active, states) is None:
        return None
    verdict = _load(run.verdict(sid))
    value = verdict.get("verdict") if isinstance(verdict, dict) else None
    if value in ("reject", "re-seed"):
        return f"its verdict is {value}"
    if states.get(sid) == CALIBRATION_FAIL:
        return "its calibration does not pass"
    return None


def _unfinished_fix(run: RunPaths, sid: str, seen: dict[str, Any]) -> str | None:
    """-> the steps left to finish `sid`'s passed fix, from the first, or None.

    Read from the task's own state, so another task's fix or removal does not
    name a fix that is done. A repack does: it puts every calibration verdict
    out of date, so check_dataset names every case, and the line says to
    calibrate, emit and smoke, as for every other task.

    1. No challenge verdict (fix-check removes it): challenge, calibrate,
       emit and smoke.
    2. Its case is not current: check_dataset has a finding on the case folder
       or a file in it, or 06-dataset/ has no folder for it while emit would
       write one now (_why_emit_skips_case): calibrate, emit and smoke. A
       folder emit leaves out for any other reason gets no line here: a reject
       or re-seed verdict, or a calibration that fails, is check_fixes' line
       that says to reject the task (_why_a_fixed_task_is_left_out).
    3. Its task in 07-trials.json is not current: the report has no task for
       it, or check_trials has a finding at the task: smoke.

    None when none holds, and also when the task's case or task cannot be told
    apart from the rest. With no 06-dataset/, or when check_dataset does not
    hold each case to the index in full (_cases_known), a case with no finding
    of its own may still not be current, and the finding on the whole dataset
    leads. A 07-trials.json that is not a trials report is check_trials'
    one finding, and leads too. So does a report that scored an older
    06-dataset: after emit, that is check_trials' one finding, on the whole
    report, and a gate-4 one. `seen` keeps what is read once for the run:
    check_dataset, _cases_known, check_trials, the report, and emit's case
    inputs (_emit_case_inputs), which check_fixes reads too.
    """
    smoke = f"rubrica smoke --run {run.root}"
    rest = (
        f"rubrica calibrate --run {run.root}, rubrica emit --run {run.root} --format aeh "
        f"and {smoke}"
    )
    if not run.verdict(sid).is_file():
        return f"dispatch rb-challenge for {sid}, then run {rest}"
    if not run.dataset_dir.is_dir():
        return None
    if "dataset" not in seen:
        seen["dataset"] = check_dataset(run)
        seen["cases_known"] = _cases_known(run)
    case = run.dataset_case(sid)
    if not case.is_dir():
        if "emit" not in seen:
            seen["emit"] = _emit_case_inputs(run)
        inputs = seen["emit"]
        if inputs is None or _why_emit_skips_case(run, sid, *inputs) is not None:
            return None
        return f"run {rest}"
    if any(
        finding.artifact == case or case in finding.artifact.parents for finding in seen["dataset"]
    ):
        return f"run {rest}"
    if not seen["cases_known"]:
        return None
    if "report" not in seen:
        seen["report"] = trials_report(run)
        seen["trials"] = check_trials(run)
    report = seen["report"]
    if report is None:
        return None
    at = next(
        (f"/tasks/{i}" for i, task in enumerate(report["tasks"]) if task["scenario_id"] == sid),
        None,
    )
    if at is None or any(
        finding.artifact == run.trials_report
        and (finding.pointer == at or finding.pointer.startswith(f"{at}/"))
        for finding in seen["trials"]
    ):
        return f"run {smoke}"
    return None


def _cases_known(run: RunPaths) -> bool:
    """-> whether check_dataset holds each case of 06-dataset/ to index.json in full.

    In full is its files (rules 2 and 3) and the calibration verdict built_from
    records for it (rule 8). That needs an index.json that can be used
    (_dataset_index), which rules 2 and 3 read, and a built_from of the shape
    emit writes (_built_from_findings), which rule 8 reads. With an index that
    cannot be used, neither runs; with a built_from of another shape, rule 8
    does not. The finding is then on the whole dataset. Rules 6 and 7 read
    each case either way.
    """
    index, _ = _dataset_index(run)
    built_from = index.get("built_from") if index is not None else None
    return (
        isinstance(built_from, dict)
        and _sha256_map(built_from.get("pack"))
        and _sha256_map(built_from.get("calibration"))
    )


def _active_ids(run: RunPaths) -> set[str]:
    """-> the ids of the scenarios 02-scenarios.json has active, as _ruling_findings reads them."""
    return {
        sid
        for scenario in _scenario_members(_load(run.scenarios))
        if (sid := _str_or_none(scenario.get("id"))) is not None
        and scenario.get("status") == "active"
    }


def _fixed_instance_findings(run: RunPaths, sid: str, record: dict) -> list[Finding]:
    """-> check_fixes' rules 5 and 6: `sid`'s instance after a passed or a failed fix.

    Each own file is compared by its bytes, so a file that does not parse is
    named too. After a failed fix the challenge verdict is held to its copy as
    well: absent when the copy lacks it, else the same bytes. fix-check puts it
    back with the instance (fixes.restore), and the removal's rejection notice
    is built from it.
    """
    state = fixes.state(record)
    if state == fixes.PASSED:
        held = record["check"]["after"]
        tail = "changed since its fix was checked; a task gets one fix"
    elif state == fixes.FAILED:
        held = {name: record["before"].get(name) for name in fixes.BEFORE_FILES}
        tail = (
            f"is not the copy before the fix; run rubrica fix-check --run {run.root} "
            f"--scenario {sid} to put it back"
        )
    else:
        return []
    out: list[Finding] = []
    for name in fixes.OWN_FILES:
        path = run.instance_dir(sid) / name
        if current_sha256(path, "an instance file") != held.get(name):
            out.append(Finding(path, "refs", "", f"04-instances/{sid}/{name} {tail}"))
    if state == fixes.FAILED:
        verdict, copy = run.verdict(sid), record["before"].get(fixes.VERDICT)
        if current_sha256(verdict, "a challenge verdict") != copy:
            out.append(Finding(verdict, "refs", "", f"05-verdicts/{sid}.json {tail}"))
    return out


def failed_fix_findings(run: RunPaths) -> list[Finding]:
    """-> check_fixes' rule 6 on each failed fix: each file that is not the copy before it.

    For check_all while a file does not parse. A restore that halted can leave
    a failed fix's own file or verdict as the fix wrote it, one that does not
    parse among them, and only fix-check puts it back. Rule 6 compares bytes
    and reads no other artifact, so it holds while nothing else is checked. A
    record that is not one gives nothing here: check_readable names a fix.json
    that does not parse.
    """
    records, _ = fixes.records(run)
    out: list[Finding] = []
    for sid, record in records.items():
        if fixes.state(record) == fixes.FAILED:
            out += _fixed_instance_findings(run, sid, record)
    return out


def gate_4_findings(run: RunPaths) -> list[Finding]:
    """-> the findings gate 4 is held to, in order, each once.

    The replay's probes that are not ok (replay_differences), the trials report
    (check_trials), the stored trials (check_stored_trials), gate 4's own
    rules (check_rulings) and the fix records (check_fixes). check_all gives
    each of them too. A finding equal to one before it is dropped.
    """
    found = (
        replay_differences(run)
        + check_trials(run)
        + check_stored_trials(run)
        + check_rulings(run)
        + check_fixes(run)
    )
    return list(dict.fromkeys(found))


def check_all(run: RunPaths) -> list[Finding]:
    """Every layer-2 check that the run directory currently has inputs for.

    An unparseable artifact short-circuits everything below it, but for the
    lines on a failed fix whose copy is not back (failed_fix_findings), which
    compare bytes only and still say to run fix-check. Every checker
    treats an unreadable document as an absent one, so continuing produces
    findings that blame artifacts which are fine and never names the one that is
    broken -- and the orchestrator's single bounded repair attempt then rewrites
    the wrong file.

    The checkers that read a human-authored file are the exception, and it is
    deliberate: `check_claim_utilisation` reads `waivers.json`, and an unreadable
    one *raises* rather than reading as absent, which cli.py turns into an exit 2.
    The comment at its call below carries the ruling, and
    `test_an_unreadable_waivers_file_is_exit_two` is where it is pinned.
    `check_rulings` does the same for the human-authored `07-rulings.json`
    (rulings.load), once `07-trials.json` is a trials report, and
    `check_calibration` for the same file once a scenario is rejected as
    `task_defect` (_task_defect_findings).
    """
    unreadable = check_readable(run)
    if unreadable:
        # But rule 6 on a failed fix, which compares bytes only: a file a halted
        # restore left that does not parse is one fix-check puts back.
        return unreadable + failed_fix_findings(run)
    findings: list[Finding] = []
    # First, so a document that is not an object is named before any checker
    # that reads it skips it as absent.
    findings.extend(check_documents(run))
    findings.extend(check_catalogue(run))
    findings.extend(check_slices(run))
    findings.extend(check_disposition_parts(run))
    findings.extend(check_objective(run))
    findings.extend(check_audit(run))
    findings.extend(check_triage(run))
    findings.extend(check_manifest(run))
    findings.extend(check_inputs(run))
    findings.extend(check_pack(run))
    findings.extend(check_admitted_inputs(run))
    findings.extend(check_limits(run))
    findings.extend(check_subjects(run))
    findings.extend(check_contradiction_parts(run))
    # Before anything reasons about the assembled model, because a stale seal makes
    # every later finding describe partials the world model was not built from. It
    # sits after check_inputs for the same reason it mirrors it: both are "is what
    # this run recorded still what is on disk", one for the corpus and one for the
    # intermediates.
    findings.extend(check_partials(run))
    findings.extend(check_outcomes(run))
    # After the partials are readable, before anything reasons about the model
    # assembled from them: the accounting is a property of what each pass wrote,
    # so it is answerable while the parts are still separate documents.
    findings.extend(check_input_dispositions(run))
    # After each pass's accounting, before anything reasons about the assembled
    # model: these are properties of what reconcile-services and
    # synthesise-interfaces wrote, answerable while the parts are still separate
    # documents.
    findings.extend(check_services(run))
    findings.extend(check_interfaces(run))
    findings.extend(check_world_model(run))
    # One of the two checkers below that may *raise* rather than return findings, the
    # exceptions to this function's promise above. It reads waivers.json, which is
    # human-authored and therefore deliberately outside check_readable: a malformed one
    # is a UsageError/ArtifactError that cli.py turns into exit 2, not a repairable
    # stage defect, because there is no stage to hand a repair prompt to. Converting
    # that raise into a finding would flip the code to 1 and undo the ruling -- it is
    # not the layer-1 precondition violation this module's docstring describes.
    findings.extend(check_claim_utilisation(run))
    findings.extend(check_batches(run))
    findings.extend(check_scenario_parts(run))
    findings.extend(check_score_parts(run))
    findings.extend(check_scenarios(run))
    findings.extend(check_coverage(run))
    findings.extend(check_instances(run))
    findings.extend(check_verdicts(run))
    # May raise on a 07-rulings.json that is not a rulings document, read for a
    # task_defect rejection, for waivers.json's reason above.
    findings.extend(check_calibration(run, _load(run.world_model), _load(run.scenarios)))
    findings.extend(check_suite(run))
    findings.extend(check_dataset(run))
    findings.extend(check_report(run))
    findings.extend(check_replay(run))
    findings.extend(check_trials(run))
    findings.extend(check_stored_trials(run))
    # The other checkers that read 07-rulings.json: one that is not a rulings
    # document is exit 2, for waivers.json's reason above. check_fixes reads it
    # only once 07-fixes/ holds a record.
    findings.extend(check_rulings(run))
    findings.extend(check_fixes(run))
    return findings
