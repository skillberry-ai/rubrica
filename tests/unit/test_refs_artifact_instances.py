"""An artifact scenario's instance: its files, its seed, and the verifier's checks.

An artifact scenario's instance holds `seed.json`, `task.json`, `reference_a.json`
and `reference_b.json`. A tool scenario's holds `seed.json` and `expected.json`.
check_instances decides which by the scenario's binding kind
(`refs.scenario_binding_kind`), before it reads a file, so an artifact instance is
never skipped for lacking `expected.json`.

For an artifact instance it checks the seed against the input types of the run's
target pack, the task with `va.task_problems`, and each reference with
`va.graph_problems`, plus one rule of its own: a reference holds only output
types. A tool instance is checked as before.

The artifact cases edit the toy artifact run (tests/toy_artifact.py) at
`instantiate`, where check_all is clean, so each edit can only give its own
finding.
"""

from __future__ import annotations

import copy
import os

import pytest

from rubrica.artifacts import read_json, sha256_of, write_json
from rubrica.calibrate import TASK_FILES, calibrate
from rubrica.cli import main
from rubrica.pack import load_pack
from rubrica.paths import RunPaths
from rubrica.refs import (
    check_all,
    check_instances,
    drivable_cells,
    run_output_types,
    run_pack_target,
    scenario_binding_kind,
)
from rubrica.suite import verify_artifacts as va
from rubrica.validate import validate_stage
from tests.builders import minimal_artifact_task, minimal_expected
from tests.toy import build_toy_run
from tests.toy_artifact import (
    ARTIFACT_SIDS,
    build_toy_artifact_run,
    nest_deeply,
    nest_reached_by,
)
from tests.unit.test_refs_artifact_scenarios import CELL_FETCH, FETCH
from tests.unit.test_refs_states import SID, build_state

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0

PLAN = "scn-plan"


def _run(tmp_path) -> RunPaths:
    run = build_toy_artifact_run(tmp_path, upto="instantiate")
    assert check_all(run) == [], "the baseline every case edits"
    return run


def _edit(path, change) -> None:
    payload = read_json(path)
    change(payload)
    write_json(path, payload)


def _seed_records(run: RunPaths, change) -> None:
    _edit(run.seed(PLAN), lambda seed: change(seed["collections"]))


def _rows(findings):
    return [(f.artifact, f.layer, f.pointer, f.message) for f in findings]


# -- the instance's file set ------------------------------------------------------


def _artifact_with_expected(tmp_path):
    run = _run(tmp_path)
    write_json(run.expected(PLAN), minimal_expected(scenario_id=PLAN))
    return run, run.expected(PLAN), "not expected.json"


def _artifact_without_reference_b(tmp_path):
    run = _run(tmp_path)
    run.reference_b(PLAN).unlink()
    return run, run.reference_b(PLAN), "has no reference_b.json"


def _tool_with_task(tmp_path):
    run = build_state(tmp_path, "instantiate")
    assert check_all(run) == [], "the baseline this case edits"
    write_json(run.artifact_task(SID), minimal_artifact_task())
    return run, run.artifact_task(SID), "task.json belongs only in an artifact scenario's"


@pytest.mark.parametrize(
    "make",
    [_artifact_with_expected, _artifact_without_reference_b, _tool_with_task],
    ids=["artifact-with-expected", "artifact-without-reference_b", "tool-with-task"],
)
def test_instance_file_sets(tmp_path, make):
    run, path, words = make(tmp_path)
    findings = check_all(run)
    assert [(f.artifact, f.layer, f.pointer) for f in findings] == [(path, "refs", "")]
    assert words in findings[0].message


def test_a_tool_instance_with_a_stray_task_gets_only_that_finding(tmp_path, capsys):
    """Layer 1 lists expected.json only for an instance without task.json, so here
    it never checked scn-open's expected.json. An expected.json without
    `trajectory` would then raise in the tool checks, which index it as layer 1
    left it. So the stray file is the one finding, and the tool checks wait until
    it is removed."""
    run = build_toy_run(tmp_path / "runs", upto="instantiate")
    assert check_all(run) == []
    write_json(run.artifact_task("scn-open"), minimal_artifact_task())
    _edit(run.expected("scn-open"), lambda expected: expected.pop("trajectory"))
    assert validate_stage(run, "instantiate") == []

    findings = check_all(run)
    assert [(f.artifact, f.layer, f.pointer) for f in findings] == [
        (run.artifact_task("scn-open"), "refs", "")
    ]
    assert "task.json belongs only in an artifact scenario's" in findings[0].message

    capsys.readouterr()
    assert main(["check-refs", "--run", str(run.root)]) == 1
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1 and str(run.artifact_task("scn-open")) in out[0]

    # With the stray file gone, layer 1 checks expected.json again and names it.
    run.artifact_task("scn-open").unlink()
    assert [f.artifact for f in validate_stage(run, "instantiate")] == [run.expected("scn-open")]


def test_an_artifact_instance_is_never_read_as_a_tool_instance(tmp_path):
    """The expected.json beside an artifact task is reported, never read: a `[]`
    there would crash the tool checks, which index it as an object."""
    run = _run(tmp_path)
    run.expected(PLAN).write_text("[]", encoding="utf-8")
    assert [f.artifact for f in check_all(run)] == [run.expected(PLAN)]


# -- the verifier's checks ------------------------------------------------------


def _unknown_kind(run):
    _edit(run.artifact_task(PLAN), lambda task: task["required"][0].update(kind="guess"))
    return run.artifact_task(PLAN)


def _dangling_edge(run):
    edge = {"from": "i1", "to": "i9", "kind": "needs"}
    _edit(run.reference_a(PLAN), lambda graph: graph["edges"].append(edge))
    return run.reference_a(PLAN)


@pytest.mark.parametrize(
    "edit, problems, words",
    [
        (_unknown_kind, va.task_problems, "unknown assertion kind 'guess'"),
        (_dangling_edge, va.graph_problems, "i9 is not a record id"),
    ],
    ids=["task-unknown-kind", "reference-dangling-edge"],
)
def test_artifact_files_go_through_the_verifier(tmp_path, edit, problems, words):
    """Each finding is on the file, with the verifier's own message."""
    run = _run(tmp_path)
    path = edit(run)
    findings = check_all(run)
    expected = problems(read_json(path), run_pack_target(run))
    assert len(expected) == 1 and words in expected[0]
    assert _rows(findings) == [(path, "refs", "", expected[0])]


def test_a_reference_record_of_an_input_type_is_a_finding(tmp_path):
    """The verifier accepts a record of any artifact type, the input type `brief`
    included, so this rule is check-refs' own: a reference is what the target
    writes, and the target writes only its output types."""
    run = _run(tmp_path)
    path = run.reference_b(PLAN)
    graph = read_json(path)
    graph["records"][0]["type"] = "brief"
    write_json(path, graph)
    assert va.graph_problems(graph, run_pack_target(run)) == []
    findings = check_all(run)
    assert [(f.artifact, f.layer, f.pointer) for f in findings] == [
        (path, "refs", "/records/0/type")
    ]
    assert "input type" in findings[0].message
    assert "item, summary" in findings[0].message


def _deep_task(run):
    nest_reached_by(run.artifact_task(PLAN))
    return run.artifact_task(PLAN)


def _deep_reference(run):
    nest_deeply(run.reference_a(PLAN), "records", 0, "fields", "name")
    return run.reference_a(PLAN)


@pytest.mark.parametrize("edit", [_deep_task, _deep_reference], ids=["task", "reference"])
def test_a_file_nested_too_deep_is_one_finding_that_names_it(tmp_path, capsys, edit):
    """json.loads reads the file, and the verifier's recursive walk of it (a
    selector's reached_by, a record's fields) raises RecursionError. That is one
    finding on the file, and the rest of the run is still checked. Measured
    before: check-refs exited 1 with one [internal] line, naming no file."""
    run = _run(tmp_path)
    path = edit(run)
    assert _rows(check_all(run)) == [
        (path, "refs", "", f"{path.name} nests deeper than the checks can read")
    ]
    assert main(["check-refs", "--run", str(run.root)]) == 1
    captured = capsys.readouterr()
    assert captured.out == f"[refs] {path}: {path.name} nests deeper than the checks can read\n"
    assert "Traceback" not in captured.err


def test_a_task_too_deep_for_check_refs_own_walk_is_one_finding(tmp_path, monkeypatch):
    """A backstop for check-refs' own walk of a task the verifier accepted
    (_task_walk, which recurses into each reached_by), made to raise here."""
    run = _run(tmp_path)

    def raising(task, seed, target):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr("rubrica.refs._artifact_task_problems", raising)
    path = run.artifact_task(PLAN)
    assert _rows(check_all(run)) == [
        (path, "refs", "", "task.json nests deeper than the checks can read"),
        (
            run.artifact_task("scn-quiet"),
            "refs",
            "",
            "task.json nests deeper than the checks can read",
        ),
    ]


def test_without_a_usable_pack_only_the_pack_is_reported(tmp_path):
    """The task and the references cannot be read against a target that is not
    there, so they are not checked, and the pack copy's own finding says why."""
    run = _run(tmp_path)
    _edit(run.artifact_task(PLAN), lambda task: task["required"][0].update(kind="guess"))
    run.pack_target.write_text("[]", encoding="utf-8")
    assert run_pack_target(run) is None
    findings = check_all(run)
    assert findings, "the unusable pack copy must be reported"
    assert run.artifact_task(PLAN) not in [f.artifact for f in findings]
    assert run.seed(PLAN) not in [f.artifact for f in findings]


# -- seed conformance -----------------------------------------------------------


@pytest.mark.parametrize(
    "change, pointer, message",
    [
        (
            lambda c: c.update(notes=[{"text": "a note"}]),
            "/collections/notes",
            "seed declares collection 'notes', which no input type of the target pack declares",
        ),
        # The run's title, which no literal of the task points at: without an
        # area's name, the task's literals for it would not be grounded either.
        (
            lambda c: c["run"][0].pop("title"),
            "/collections/run/0",
            "record is missing required field 'title'",
        ),
        (
            lambda c: c["areas"][0].update(owner="kim"),
            "/collections/areas/0",
            "record carries undeclared field 'owner'; the pack's input type for 'areas' "
            "neither requires nor allows it",
        ),
    ],
    ids=["unknown-collection", "missing-required-field", "undeclared-field"],
)
def test_artifact_seed_conformance(tmp_path, change, pointer, message):
    run = _run(tmp_path)
    _seed_records(run, change)
    assert _rows(check_all(run)) == [(run.seed(PLAN), "refs", pointer, message)]


def test_a_missing_optional_field_is_not_a_finding(tmp_path):
    """The copy's target gives `areas` an optional field `lead`, and its new
    sha256 goes into the manifest, so only the seed is tested. A record without
    `lead` and a record with it are both clean; with no input type declaring
    it, `lead` is an undeclared field."""
    run = _run(tmp_path)
    target = read_json(run.pack_target)
    target["artifact_types"]["brief"]["records"]["areas"]["optional"] = ["lead"]
    write_json(run.pack_target, target)
    manifest = read_json(run.manifest)
    manifest["pack"]["files"]["target.json"] = sha256_of(run.pack_target)
    write_json(run.manifest, manifest)
    _seed_records(run, lambda c: c["areas"][0].update(lead="kim"))
    assert check_all(run) == []

    del target["artifact_types"]["brief"]["records"]["areas"]["optional"]
    write_json(run.pack_target, target)
    manifest["pack"]["files"]["target.json"] = sha256_of(run.pack_target)
    write_json(run.manifest, manifest)
    assert [f.message for f in check_all(run)] == [
        "record carries undeclared field 'lead'; the pack's input type for 'areas' "
        "neither requires nor allows it"
    ]


def test_an_artifact_seed_is_not_held_to_the_world_models_entities(tmp_path):
    """The toy world model has no entity, so the tool rule would report every
    collection. The artifact rule reads the pack's input types instead."""
    run = _run(tmp_path)
    assert read_json(run.world_model)["entities"] == []
    assert sorted(read_json(run.seed(PLAN))["collections"]) == ["areas", "run"]
    assert check_all(run) == []


def test_tool_seed_conformance_is_unchanged(tmp_path):
    """The golden toy run, with one seed broken in each way the tool rule checks,
    gives exactly the findings it gave before artifact seeds were checked."""
    run = build_toy_run(tmp_path / "runs", upto="instantiate")
    assert check_all(run) == []
    seed = read_json(run.seed("scn-open"))
    tickets = seed["collections"]["tickets"]
    seed["collections"]["notes"] = [{"text": "a note"}]
    del tickets[0]["summary"]
    tickets[1]["owner"] = "kim"
    tickets[2]["comment_count"] = "none"
    write_json(run.seed("scn-open"), seed)
    path = run.seed("scn-open")
    assert _rows(check_all(run)) == [
        (
            path,
            "refs",
            "/collections/notes",
            "seed declares collection 'notes', which no world-model entity declares",
        ),
        (path, "refs", "/collections/tickets/0", "record is missing declared field 'summary'"),
        (
            path,
            "refs",
            "/collections/tickets/1",
            "record carries undeclared field 'owner'; a simulation backend will drop or "
            "recompute it, so a label relying on it would break at run time",
        ),
        (
            path,
            "refs",
            "/collections/tickets/2/comment_count",
            "field 'comment_count' is declared integer but holds 'none'",
        ),
        (
            path,
            "invariant",
            "",
            "invariant inv-comment-count: tickets[2].comment_count=none but comments has 0 "
            "record(s) with ticket_id==4103",
        ),
    ]


# -- an unreadable file ---------------------------------------------------------


@pytest.mark.skipif(_running_as_root, reason="root reads a chmod 000 file")
@pytest.mark.parametrize("name", ["task.json", "reference_b.json"])
def test_check_refs_exits_2_on_an_unreadable_artifact_instance_file(tmp_path, capsys, name):
    run = _run(tmp_path)
    path = run.instance_dir(PLAN) / name
    path.chmod(0o000)
    try:
        code = main(["check-refs", "--run", str(run.root)])
    finally:
        path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out.strip() == "", "a filesystem problem must not print a finding line"
    assert captured.err.startswith("error: ")
    assert str(path) in captured.err
    assert "Traceback" not in captured.err


# -- the toy instances ----------------------------------------------------------


def _outcome_class(run: RunPaths, sid: str) -> str:
    """-> the kind of the one outcome class the scenario's cell names."""
    scenario = next(s for s in read_json(run.scenarios)["scenarios"] if s["id"] == sid)
    [ref] = scenario["capability_refs"]
    [cap] = [
        c for c in read_json(run.world_model)["capabilities"] if c["id"] == ref["capability_id"]
    ]
    [oc] = [o for o in cap["outcome_classes"] if o["id"] == ref["outcome_class_id"]]
    return oc["kind"]


@pytest.mark.parametrize("sid", ARTIFACT_SIDS)
def test_toy_instances_pass_calibrate(tmp_path, sid):
    """Each toy instance is a task the mechanical gate passes, with the run's
    own pack copy and its scenario's outcome class."""
    run = _run(tmp_path)
    files = {name: read_json(run.instance_dir(sid) / name) for name in TASK_FILES}
    references = {key: files[f"{key}.json"] for key in ("reference_a", "reference_b")}
    outcome = _outcome_class(run, sid)
    assert outcome == {"scn-plan": "success", "scn-quiet": "exempt"}[sid]
    verdict, findings = calibrate(
        load_pack(run.pack_dir), files["task.json"], files["seed.json"], references, outcome
    )
    assert findings == []
    assert verdict["ok"] is True
    assert verdict["task_id"] == sid


@pytest.mark.parametrize("sid", ARTIFACT_SIDS)
def test_toy_references_differ_in_more_than_ids(tmp_path, sid):
    """Two references that differ only in ids test one plan twice."""
    run = _run(tmp_path)

    def shape(path):
        graph = read_json(path)
        records = sorted(
            (r["type"], sorted((k, repr(v)) for k, v in r["fields"].items()))
            for r in graph["records"]
        )
        return records, len(graph["edges"])

    assert shape(run.reference_a(sid)) != shape(run.reference_b(sid))


def test_run_paths_name_the_artifact_instance_files(tmp_path):
    run = RunPaths(tmp_path)
    instance = run.instance_dir(PLAN)
    assert run.artifact_task(PLAN) == instance / "task.json"
    assert run.reference_a(PLAN) == instance / "reference_a.json"
    assert run.reference_b(PLAN) == instance / "reference_b.json"
    names = (run.seed(PLAN).name, run.artifact_task(PLAN).name) + tuple(
        path.name for path in (run.reference_a(PLAN), run.reference_b(PLAN))
    )
    assert sorted(names) == sorted(TASK_FILES)


# -- a scenario whose binding kind is not known -------------------------------------


def _mixes_binding_kinds(world, plan):
    world["capabilities"].append(copy.deepcopy(FETCH))
    plan["capability_refs"].append(dict(CELL_FETCH))


def _names_an_undeclared_capability(world, plan):
    plan["capability_refs"].append({"capability_id": "cap-missing", "outcome_class_id": "oc-x"})


def _names_an_unbound_capability(world, plan):
    unbound = copy.deepcopy(FETCH)
    del unbound["binding"]
    world["capabilities"].append(unbound)
    plan["capability_refs"].append(dict(CELL_FETCH))


@pytest.mark.parametrize(
    "edit, pointer, words",
    [
        (
            _mixes_binding_kinds,
            "/scenarios/0/capability_refs",
            "names capabilities of more than one binding kind",
        ),
        (
            _names_an_undeclared_capability,
            "/scenarios/0/capability_refs/1/capability_id",
            "no such capability: cap-missing",
        ),
        (
            _names_an_unbound_capability,
            "/scenarios/0/capability_refs",
            "cap-fetch, which has no binding of a known kind",
        ),
    ],
    ids=["mixed-kinds", "undeclared-capability", "artifact-and-unbound"],
)
def test_a_scenario_with_no_binding_kind_gets_no_finding_on_its_instance(
    tmp_path, edit, pointer, words
):
    """scenario_binding_kind is None for a scenario that mixes binding kinds,
    names a capability the world model does not declare, or names an
    artifact-bound capability and one with no binding. The defect is in
    02-scenarios.json, and check_scenarios names it there. Measured before: the
    instance took the tool branch, so its correct task.json, reference_a.json
    and reference_b.json each got "belongs only in an artifact scenario's
    instance", and a re-dispatch of instantiate could not fix them."""
    run = _run(tmp_path)
    world = read_json(run.world_model)
    doc = read_json(run.scenarios)
    plan = doc["scenarios"][0]
    assert plan["id"] == PLAN
    edit(world, plan)
    # Kept true, so the edit gives no denominator finding.
    world["denominator"]["capability_cells"] = len(
        drivable_cells(world, output_types=run_output_types(run))
    )
    write_json(run.world_model, world)
    write_json(run.scenarios, doc)
    assert scenario_binding_kind(world, plan) is None

    findings = check_all(run)

    on_scenarios = [(f.pointer, f.message) for f in findings if f.artifact == run.scenarios]
    assert [p for p, _ in on_scenarios] == [pointer], on_scenarios
    assert words in on_scenarios[0][1]
    instance = run.instance_dir(PLAN)
    on_instance = [f for f in findings if instance in (f.artifact, *f.artifact.parents)]
    assert on_instance == [], _rows(on_instance)


def test_a_tool_scenario_on_an_unbound_capability_keeps_its_file_set_finding(tmp_path):
    """A scenario that names an unbound capability has no binding kind either, but
    check_scenarios does not report it: an unbound capability is known not to be
    artifact-bound, and a tool run's scenario may name one. So its instance is a
    tool instance, and a stray task.json there is still a finding."""
    run = build_toy_run(tmp_path / "runs", upto="instantiate")
    world = read_json(run.world_model)
    del world["capabilities"][0]["binding"]
    write_json(run.world_model, world)
    scenario = next(s for s in read_json(run.scenarios)["scenarios"] if s["id"] == "scn-open")
    assert scenario["capability_refs"][0]["capability_id"] == world["capabilities"][0]["id"]
    assert scenario_binding_kind(world, scenario) is None
    write_json(run.artifact_task("scn-open"), minimal_artifact_task())

    findings = check_instances(run)

    assert [(f.artifact, f.pointer) for f in findings] == [(run.artifact_task("scn-open"), "")]
    assert "task.json belongs only in an artifact scenario's" in findings[0].message


@pytest.mark.parametrize("payload", ["[]", "7", '"x"'], ids=["an-array", "a-number", "a-string"])
def test_an_artifact_seed_that_is_not_an_object_gets_the_tool_seeds_finding(tmp_path, payload):
    """The same finding, in the same words and on the same file, as a tool
    instance's seed gets. Measured before: no finding, and check-refs exited 0.
    A `null` seed is check_documents' finding for either kind."""
    tool = build_toy_run(tmp_path / "tool", upto="instantiate")
    tool.seed("scn-open").write_text(payload, encoding="utf-8")
    (tool_finding,) = check_all(tool)

    run = _run(tmp_path / "artifact")
    run.seed(PLAN).write_text(payload, encoding="utf-8")

    assert _rows(check_all(run)) == [
        (run.seed(PLAN), tool_finding.layer, tool_finding.pointer, tool_finding.message)
    ]
    assert tool_finding.artifact == tool.seed("scn-open")
    assert tool_finding.message == "seed.json is not a JSON object"
