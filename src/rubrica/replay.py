"""replay: smoke's test of the judge that 06-dataset ships, on the probes calibrate scored.

`rubrica smoke --run RUN` runs replay_run when 06-dataset/ has cases.
calibrate has already shown, with Rubrica's own scorer, that each task's
references pass and its probes fail. The replay is the test of the test: it
renders each probe that a case's calibration verdict built to files, and
scores the files twice. Once with Rubrica's scorer, in this process, and once
with the judge as the dataset ships it, 06-dataset/judge/rubrica_judge.py, in a
separate Python process, as the harness runs it. Each score must equal the
calibration verdict's.

For each case of 06-dataset/cases/, in the order of the folder names:

1. A case is replayed only when its calibration verdict is current and passing
   (refs.calibration_states). For any other case the dataset is out of date,
   and check-refs names why (refs.check_dataset): the replay gives one finding
   on the case that names the command which writes the dataset again. smoke
   itself replays nothing while check_dataset has a finding
   (trials.smoke_dataset), so this guards a caller that runs the replay alone.
2. calibrate runs again on the instance, with the run's pack and the scenario's
   outcome class, and gives the parsed graph that each probe was scored on
   (calibrate's `graphs`).
3. For each probe the stored verdict built, in its order, the guarded pack
   renders that graph to files. The `empty` probe has no files, as
   calibrate's has none. The pack parses the files back, and `rescored` is
   Rubrica's score of that parse. A probe the verdict lists and did not build
   is not replayed, and gives no finding.
4. One process per case runs the judge's replay mode (`--replay REQUEST --out
   RESULT`) on the files of every probe that has a `rescored`, each with the
   case's annotations.yaml. Its score for a probe is `judged`.

A finding (exit 1) is on the case folder, with the pointer "" (a probe's name
is no JSON Pointer into a folder), and its message names the probe:

- `the shipped judge scores {probe} {judged}, Rubrica's scorer {rescored}`;
- `the shipped judge raised for {probe}: {error}`;
- `the pack's round trip is not stable for {probe}: calibrate scored
  {calibrated}, one more render and parse scores {rescored}`, or `scores none`
  and why, when the pack could not render or parse the probe again.

A judge process that runs past emit_harbor.VERIFIER_TIMEOUT_SEC, exits non-zero,
or writes no result that can be read is one finding for the whole case
(judge_child.failure_message). Its probes are still in the report, with a null
`judged`. The other cases still run.

judge_child runs the judge: in a session of its own, under `python -I -B`, with
a bare PATH, in a temporary folder whose name starts with `rubrica-replay-`, so
the replay writes nothing into 06-dataset/. It kills the judge, and every
process the judge started, at the timeout and when smoke is stopped, and what
the judge started when the judge ends. Pack code that the replay runs inside
Rubrica's own process, to render and parse each probe, follows how Rubrica was
started: -B or PYTHONDONTWRITEBYTECODE keeps it from writing bytecode.

The report, 07-replay.json (schema/replay-0.1.json), lists each case that was
replayed. With no case replayed, no report is written, and one from an earlier
replay is removed: its `ok` would stand for a replay that did not run. The
report records the sha256 of 06-dataset/index.json, so check-refs can tell a
replay of an older dataset (refs.check_replay). A probe is `ok` when its three
scores are numbers that agree within calibrate.TOLERANCE (probe_ok), and the
report is `ok` when every probe is.

What no re-dispatch repairs is a UsageError, exit 2: a run that is not a run
(manifest.read_run_id), a world model or a scenario list that is not a JSON
object, a pack that is not usable or does not load, and a PackError from
calibrate's guard. Each is raised before 07-replay.json is written. preflight
raises all but the last, and smoke calls it before it runs anything, so a run
that has Harbor packages too gets its exit 2 before any agent runs.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from rubrica import emit_harbor, judge_child, refs
from rubrica.artifacts import ArtifactError, read_json, read_json_or_none, write_json
from rubrica.calibrate import (
    REFERENCES,
    SEED,
    TASK,
    TOLERANCE,
    CopyFailed,
    PackRaised,
    calibrate,
    guarded,
    read_task,
)
from rubrica.emit_aeh import ANNOTATIONS
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.manifest import read_run_id
from rubrica.pack import Pack, load_pack
from rubrica.paths import RunPaths
from rubrica.suite import verify_artifacts as va

SCHEMA_VERSION = "0.1"
# The layer of every finding the replay gives: it is part of smoke.
LAYER = "smoke"
# The probe calibrate builds from no files at all.
EMPTY = "empty"


class Ready(NamedTuple):
    """What preflight read: what the replay of a run needs, checked."""

    run_id: str
    world: dict
    scenarios: dict
    pack: Pack


def preflight(run: RunPaths) -> Ready | None:
    """The replay's exit-2 checks. -> what the replay needs, or None for a run with no case.

    The run is a run (read_run_id), its world model and scenario list are JSON
    objects (_documents), and its pack is usable (refs.refuse_an_unusable_pack)
    and loads (load_pack). Each refusal is a UsageError. smoke calls this before
    it runs anything, and replay_run calls it again.
    """
    if not run.scenario_ids_with_cases():
        return None
    run_id = read_run_id(run)
    world, scenarios = _documents(run)
    refs.refuse_an_unusable_pack(run, world, writer="smoke", scores=True)
    return Ready(run_id, world, scenarios, load_pack(run.pack_dir))


def replay_run(run: RunPaths) -> tuple[dict | None, list[Finding]]:
    """Replay every current case of 06-dataset/ and write 07-replay.json.

    -> (the report, or None when no case was replayed, findings). (None, [])
    for a run with no dataset case. With no case replayed, an old
    07-replay.json is removed.
    """
    ready = preflight(run)
    if ready is None:
        return None, []
    run_id, world, scenarios, pack = ready
    states = {s.scenario_id: s.state for s in refs.calibration_states(run, world, scenarios)}
    instances = dict(refs.active_artifact_instances(run, world, scenarios))
    findings: list[Finding] = []
    cases: list[dict] = []
    for sid in run.scenario_ids_with_cases():
        if states.get(sid) != refs.CALIBRATION_PASS:
            findings.append(
                _on_case(
                    run,
                    sid,
                    f"06-dataset is out of date for {sid}, so it was not replayed; "
                    f"{refs.reemit(run)}, then run rubrica smoke again",
                )
            )
            continue
        case, found = _replay_case(run, sid, instances[sid], world, pack)
        findings += found
        if case is not None:
            cases.append(case)
    if not cases:
        run.replay_report.unlink(missing_ok=True)
        return None, findings
    report = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "dataset_index_sha256": refs.current_sha256(run.dataset_index, "06-dataset/index.json"),
        "cases": cases,
        "ok": all(probe["ok"] for case in cases for probe in case["probes"]),
    }
    write_json(run.replay_report, report)
    return report, findings


def probe_ok(calibrated: Any, rescored: Any, judged: Any) -> bool:
    """Whether a probe's three scores are numbers that agree within calibrate.TOLERANCE.

    The one definition, for the replay that writes `ok` and for check-refs,
    which holds a report's `ok` to it (refs.check_replay). It never raises, so
    a report edited by hand can be checked with it.
    """
    scores = (calibrated, rescored, judged)
    if not all(refs.finite_number(score) for score in scores):
        return False
    return _same(rescored, calibrated) and _same(judged, rescored)


def _same(first: float, second: float) -> bool:
    return abs(first - second) <= TOLERANCE


def _documents(run: RunPaths) -> tuple[dict, dict]:
    """-> the world model and the scenario list, or a UsageError when either is not an object.

    Both are code output (reconcile-seal and propose-seal), so no re-dispatch
    repairs them, and without them no case's calibration can be known current.
    A file that exists and cannot be read raises its OSError, for cli.py's exit 2.
    """
    world, scenarios = read_json_or_none(run.world_model), read_json_or_none(run.scenarios)
    if not isinstance(world, dict) or not isinstance(scenarios, dict):
        raise UsageError(
            f"{run.world_model} or {run.scenarios} is absent or not a JSON object, so smoke "
            f"cannot tell which cases of 06-dataset are current, and replays none; "
            f"`rubrica check-refs --run {run.root}` names why"
        )
    return world, scenarios


def _replay_case(
    run: RunPaths, sid: str, scenario: dict, world: dict, pack: Pack
) -> tuple[dict | None, list[Finding]]:
    """-> (the case's entry in the report, or None when it is not replayed, its findings)."""
    built = _built_probes(read_json(run.calibration(sid)))
    if built is None:
        return None, [
            Finding(
                run.calibration(sid),
                LAYER,
                "/probes",
                f"{sid}'s calibration verdict does not give each probe it built a name and a "
                f"score, so {sid} was not replayed; run rubrica calibrate --run {run.root}, "
                "then emit and smoke again",
            )
        ]
    try:
        annotations = read_json(run.dataset_case(sid) / ANNOTATIONS)
    except ArtifactError as exc:
        return None, [
            _on_case(
                run,
                sid,
                f"{sid}'s {ANNOTATIONS} cannot be read, so {sid} was not replayed: "
                f"{_one_line(str(exc))}; {refs.reemit(run)}",
            )
        ]
    # A current verdict records the sha256 of the four files as calibrate read
    # them, so they read the same now. read_task's findings are kept all the same.
    files = read_task(run.instance_dir(sid))
    if files.problems:
        return None, files.problems
    task, seed = files.docs[TASK], files.docs[SEED]
    references = {key: files.docs[f"{key}.json"] for key in REFERENCES}
    graphs: dict[str, dict] = {}
    outcome_class = refs.scenario_outcome_class(world, scenario)
    calibrate(pack, task, seed, references, outcome_class, graphs=graphs)
    guarded_pack = guarded(pack)

    probes: list[dict] = []
    why: dict[str, str] = {}
    items: list[dict] = []
    for name, calibrated in built:
        rendered, rescored, reason = _rescore(guarded_pack, graphs.get(name), name, seed, task)
        probes.append(
            {"name": name, "calibrated": calibrated, "rescored": rescored, "judged": None}
        )
        why[name] = reason
        if rescored is not None:
            outputs = {"files": rendered, "annotations": annotations}
            items.append({"name": name, "outputs": outputs})
    judged, problem = _judge(run, sid, items) if items else ({}, "")

    findings = [_on_case(run, sid, problem)] if problem else []
    for probe in probes:
        name, rescored = probe["name"], probe["rescored"]
        score, error = judged.get(name, (None, None))
        probe["judged"] = score
        probe["ok"] = probe_ok(probe["calibrated"], rescored, score)
        if rescored is None:
            findings.append(_unstable(run, sid, name, probe["calibrated"], f"none: {why[name]}"))
        elif not _same(rescored, probe["calibrated"]):
            findings.append(_unstable(run, sid, name, probe["calibrated"], str(rescored)))
        if error is not None:
            message = f"the shipped judge raised for {name}: {_one_line(error)}"
            findings.append(_on_case(run, sid, message))
        elif score is not None and not _same(score, rescored):
            message = f"the shipped judge scores {name} {score}, Rubrica's scorer {rescored}"
            findings.append(_on_case(run, sid, message))
    return {"scenario_id": sid, "probes": probes}, findings


def _built_probes(verdict: Any) -> list[tuple[str, float]] | None:
    """-> (name, score) for each probe a calibration verdict built, in its order.

    None when a probe of it is not an object, or one it built has no name or
    no finite score. check-refs holds a verdict's inputs, ok and findings, not
    its probes, so a hand edit can leave a current verdict whose probes cannot
    be replayed.
    """
    probes = verdict.get("probes") if isinstance(verdict, dict) else None
    if not isinstance(probes, list):
        return None
    built: list[tuple[str, float]] = []
    for probe in probes:
        if not isinstance(probe, dict):
            return None
        if probe.get("built") is not True:
            continue
        name, score = probe.get("name"), probe.get("score")
        if not isinstance(name, str) or not refs.finite_number(score):
            return None
        built.append((name, score))
    return built


def _rescore(
    pack: Pack, graph: dict | None, name: str, seed: dict, task: dict
) -> tuple[dict[str, str] | None, float | None, str]:
    """-> (the files, Rubrica's score of their parse, "") for one probe, or (None, None, why not).

    `pack` is guarded, so what one of its functions raises is a PackRaised or a
    CopyFailed, and a PackError stops the replay, exit 2, as it stops calibrate.
    A graph the verifier refuses is not scored, as in calibrate.
    """
    if graph is None:
        return None, None, "calibrate, run again, scored no such probe"
    try:
        files = {} if name == EMPTY else pack.render(graph, seed)
        parsed = pack.parse(files, seed)
        problems = va.graph_problems(parsed, pack.target)
        if problems:
            return None, None, f"the verifier refuses the parse: {'; '.join(problems)}"
        return files, va.score_graph(parsed, pack.target, task)["score"], ""
    except (PackRaised, CopyFailed) as exc:
        return None, None, _one_line(str(exc))
    except RecursionError as exc:
        return None, None, f"the graph is nested too deeply to check: {exc}"


def _judge(
    run: RunPaths, sid: str, items: list[dict]
) -> tuple[dict[str, tuple[float | None, str | None]], str]:
    """-> ({probe: (score, None) or (None, error)}, "") from the shipped judge, or ({}, why not).

    One judge process for the case (judge_child.run_judge). The timeout is read
    when the judge is run, so a test can set a shorter one.
    """
    result = judge_child.run_judge(
        run.dataset_judge_dir,
        items,
        timeout=emit_harbor.VERIFIER_TIMEOUT_SEC,
        prefix="rubrica-replay-",
    )
    if isinstance(result, judge_child.Failure):
        return {}, judge_child.failure_message(result, f"so no probe of {sid} was judged")
    return {
        item["name"]: (None, item["error"]) if "error" in item else (item["score"], None)
        for item in result
    }, ""


def _unstable(run: RunPaths, sid: str, name: str, calibrated: float, rescored: str) -> Finding:
    return _on_case(
        run,
        sid,
        f"the pack's round trip is not stable for {name}: calibrate scored {calibrated}, one "
        f"more render and parse scores {rescored}",
    )


def _on_case(run: RunPaths, sid: str, message: str) -> Finding:
    """-> a finding on the case's folder, with the pointer "". A probe is named in the message."""
    return Finding(run.dataset_case(sid), LAYER, "", message)


def _one_line(text: str) -> str:
    """-> `text` with each run of white space as one space: one finding is one line."""
    return " ".join(text.split())
