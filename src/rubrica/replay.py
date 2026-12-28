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
   on the case that names the command which writes the dataset again.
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

A finding (exit 1) is on the case folder, with the probe's name as its pointer:

- `the shipped judge scores {probe} {judged}, Rubrica's scorer {rescored}`;
- `the shipped judge raised for {probe}: {error}`;
- `the pack's round trip is not stable for {probe}: calibrate scored
  {calibrated}, one more render and parse scores {rescored}`, or `scores none`
  and why, when the pack could not render or parse the probe again.

A judge process that runs past emit_harbor.VERIFIER_TIMEOUT_SEC, exits non-zero,
or writes no result that can be read is one finding for the whole case, with no
pointer. Its probes are still in the report, with a null `judged`. The other
cases still run. The judge runs in a session of its own, so at the timeout it
is killed with every process it started, and none is left running.

A session of its own also means that no signal sent to smoke's process group
reaches the judge: not the console's cancel (SIGTERM to the group), and not
Ctrl-C (SIGINT). So while a judge runs, smoke kills it and every process it
started before smoke itself ends, on any exception. In the main thread a
SIGTERM is made one, a SystemExit with code 143 (_Terminate).

The judge runs as `python -I -B`, with PATH set to /usr/bin:/bin and no other
environment variable. -I keeps the judge folder off its import path, and -B
keeps the judge from writing bytecode, so the judge process changes nothing
in the Python install that runs it, not even beside a package the pack's code
imports. Pack code that the replay runs inside Rubrica's own process, to
render and parse each probe, follows how Rubrica was started: -B or
PYTHONDONTWRITEBYTECODE keeps it from writing bytecode. The judge's request
and its result are in a temporary folder, which is also its working folder,
so the replay writes nothing into 06-dataset/.

The report, 07-replay.json (schema/replay-0.1.json), lists each case that was
replayed. With no case replayed, no report is written. The report records the
sha256 of 06-dataset/index.json, so check-refs can tell a replay of an older
dataset (refs.check_replay). A probe is `ok` when its three scores are numbers
that agree within calibrate.TOLERANCE (probe_ok), and the report is `ok` when
every probe is.

What no re-dispatch repairs is a UsageError, exit 2: a run that is not a run
(manifest.read_run_id), a world model or a scenario list that is not a JSON
object, a pack that is not usable or does not load, and a PackError from
calibrate's guard. Each is raised before 07-replay.json is written.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal

# bandit B404 -- running the shipped judge as a separate process is what the
# replay is for: it scores the files as the harness would.
import subprocess  # nosec B404
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from rubrica import emit_harbor, refs
from rubrica.artifacts import (
    NOT_JSON_ERRORS,
    ArtifactError,
    read_json,
    read_json_or_none,
    write_json,
)
from rubrica.calibrate import (
    REFERENCES,
    SEED,
    TASK,
    TOLERANCE,
    _CopyFailed,
    _guarded,
    _PackRaised,
    calibrate,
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
JUDGE = "rubrica_judge.py"
# The judge's whole environment. Under -I Python reads no PYTHON* variable, so
# none is set here: -B is what keeps the judge from writing bytecode.
JUDGE_ENV = {"PATH": "/usr/bin:/bin"}
# The probe calibrate builds from no files at all.
EMPTY = "empty"
# How much of the judge's last line on stderr a finding quotes.
_TAIL = 200


def replay_run(run: RunPaths) -> tuple[dict | None, list[Finding]]:
    """Replay every current case of 06-dataset/ and write 07-replay.json.

    -> (the report, or None when no case was replayed, findings). (None, [])
    for a run with no dataset case.
    """
    run_id = read_run_id(run)
    sids = run.scenario_ids_with_cases()
    if not sids:
        return None, []
    world, scenarios = _documents(run)
    states = {s.scenario_id: s.state for s in refs.calibration_states(run, world, scenarios)}
    instances = dict(refs.active_artifact_instances(run, world, scenarios))
    findings: list[Finding] = []
    cases: list[dict] = []
    pack: Pack | None = None
    for sid in sids:
        if states.get(sid) != refs.CALIBRATION_PASS:
            findings.append(
                _on_case(
                    run,
                    sid,
                    "",
                    f"06-dataset is out of date for {sid}, so it was not replayed; "
                    f"{refs._reemit(run)}, then run rubrica smoke again",
                )
            )
            continue
        if pack is None:
            # Once, for every case, and only when a case is replayed.
            refs.refuse_an_unusable_pack(run, world, writer="smoke")
            pack = load_pack(run.pack_dir)
        case, found = _replay_case(run, sid, instances[sid], world, pack)
        findings += found
        if case is not None:
            cases.append(case)
    if not cases:
        return None, findings
    report = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "dataset_index_sha256": refs._current_sha256(run.dataset_index, "06-dataset/index.json"),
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
    if not all(refs._finite_number(score) for score in scores):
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
                "",
                f"{sid}'s {ANNOTATIONS} cannot be read, so {sid} was not replayed: "
                f"{_one_line(str(exc))}; {refs._reemit(run)}",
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
    guarded = _guarded(pack)

    probes: list[dict] = []
    why: dict[str, str] = {}
    items: list[dict] = []
    for name, calibrated in built:
        rendered, rescored, reason = _rescore(guarded, graphs.get(name), name, seed, task)
        probes.append(
            {"name": name, "calibrated": calibrated, "rescored": rescored, "judged": None}
        )
        why[name] = reason
        if rescored is not None:
            outputs = {"files": rendered, "annotations": annotations}
            items.append({"name": name, "outputs": outputs})
    judged, problem = _judge(run, sid, items) if items else ({}, "")

    findings = [_on_case(run, sid, "", problem)] if problem else []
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
            findings.append(_on_case(run, sid, name, message))
        elif score is not None and not _same(score, rescored):
            message = f"the shipped judge scores {name} {score}, Rubrica's scorer {rescored}"
            findings.append(_on_case(run, sid, name, message))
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
        if not isinstance(name, str) or not refs._finite_number(score):
            return None
        built.append((name, score))
    return built


def _rescore(
    pack: Pack, graph: dict | None, name: str, seed: dict, task: dict
) -> tuple[dict[str, str] | None, float | None, str]:
    """-> (the files, Rubrica's score of their parse, "") for one probe, or (None, None, why not).

    `pack` is guarded, so what one of its functions raises is a _PackRaised or a
    _CopyFailed, and a PackError stops the replay, exit 2, as it stops calibrate.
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
    except (_PackRaised, _CopyFailed) as exc:
        return None, None, _one_line(str(exc))
    except RecursionError as exc:
        return None, None, f"the graph is nested too deeply to check: {exc}"


def _judge(
    run: RunPaths, sid: str, items: list[dict]
) -> tuple[dict[str, tuple[float | None, str | None]], str]:
    """-> ({probe: (score, None) or (None, error)}, "") from the shipped judge, or ({}, why not).

    The request and the result are files in a temporary folder, which is the
    judge's working folder, and the folder is removed after.
    """
    timeout = emit_harbor.VERIFIER_TIMEOUT_SEC
    unjudged = f"so no probe of {sid} was judged"
    with tempfile.TemporaryDirectory(prefix="rubrica-replay-") as folder:
        request, result = Path(folder) / "request.json", Path(folder) / "result.json"
        request.write_text(json.dumps({"items": items}), encoding="utf-8")
        argv = [
            sys.executable,
            "-I",
            "-B",
            str(run.dataset_judge_dir / JUDGE),
            "--replay",
            str(request),
            "--out",
            str(result),
        ]
        code, stderr = _run(argv, Path(folder), timeout)
        if code is None:
            return {}, f"the shipped judge did not finish within {timeout} s, {unjudged}"
        if code != 0:
            tail = _tail(stderr)
            return {}, f"the shipped judge exited {code}, {unjudged}" + (
                f": {tail}" if tail else ""
            )
        judged, why = _read_result(result, [item["name"] for item in items])
        if judged is None:
            return {}, f"the shipped judge wrote no readable result, {unjudged}: {why}"
        return judged, ""


def _run(argv: list[str], cwd: Path, timeout: float) -> tuple[int | None, str]:
    """-> (the exit code, stderr) of one judge process, or (None, "") when it was killed.

    The process starts a session of its own. At the timeout the whole session's
    process group is killed, so a process the judge started (a pack's parser
    can start one) goes with it, and the judge is waited for, so none is left.
    Any other exception while the judge runs, a Ctrl-C or a SIGTERM made one by
    _Terminate, kills the group the same way and is then raised again: no
    signal sent to smoke reaches the judge, and Popen's own exit would wait for
    it forever. stdout is read and dropped: the pack's parser may print, and the
    judge does not redirect it.
    """
    terminate = _Terminate()
    # bandit B603 -- argv is a list, never a shell string: this interpreter, the
    # dataset's own judge and two paths this module made.
    with (
        _sigterm_handler(terminate),
        subprocess.Popen(  # nosec B603
            argv,
            cwd=cwd,
            env=dict(JUDGE_ENV),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as child,
    ):
        try:
            terminate.arm()
            _, stderr = child.communicate(timeout=timeout)
        except BaseException as exc:
            # Disarmed first, so a SIGTERM cannot come between the exception
            # and the kill: it is kept, and raised after the kill.
            terminate.armed = False
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            if not isinstance(exc, subprocess.TimeoutExpired):
                raise
            code, text = None, ""
        else:
            code, text = child.returncode, stderr.decode("utf-8", errors="replace")
    # A SIGTERM that came while the timeout's kill ran ends smoke now, with the
    # judge gone and the handler from before back in place.
    terminate.raise_if_received()
    return code, text


class _Terminate:
    """The SIGTERM handler while a judge runs: it raises SystemExit(143), once armed.

    143 is 128 + SIGTERM, the code a shell gives a process that SIGTERM ended.
    A SIGTERM that comes while the judge is being started is kept, and arm()
    raises it, so it is raised only where _run can kill the judge first. The
    handler raises once and disarms itself, so a second SIGTERM (the console
    sends one per cancel) is kept rather than raised inside _run's kill.
    """

    def __init__(self) -> None:
        self.armed = False
        self.received = False

    def __call__(self, signum: int, frame: object) -> None:
        self.received = True
        if self.armed:
            self.armed = False
            raise SystemExit(128 + signal.SIGTERM)

    def arm(self) -> None:
        self.armed = True
        self.raise_if_received()

    def raise_if_received(self) -> None:
        if self.received:
            raise SystemExit(128 + signal.SIGTERM)


@contextlib.contextmanager
def _sigterm_handler(handler: _Terminate) -> Iterator[None]:
    """`handler` for SIGTERM inside the block, and the handler from before after it.

    Only in the main thread, where Python runs signal handlers: elsewhere
    signal.signal raises ValueError, so nothing is installed and the default is
    kept. A handler from before that Python did not install (getsignal gives
    None) cannot be put back, so the default is put back for it.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = signal.signal(signal.SIGTERM, handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_DFL if previous is None else previous)


def _read_result(
    path: Path, names: list[str]
) -> tuple[dict[str, tuple[float | None, str | None]] | None, str]:
    """-> ({name: (score, error)}, "") from the judge's result, or (None, why it cannot be used).

    It must list one item for each probe of the request, in order, each with a
    finite score or a non-empty error, as rubrica_judge.py's REQUEST_SHAPE says.
    """
    if not path.is_file():
        return None, "it wrote no result file"
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, *NOT_JSON_ERRORS):
        return None, "it does not parse as JSON"
    items = result.get("items") if isinstance(result, dict) else None
    if not (
        isinstance(items, list)
        and all(isinstance(item, dict) for item in items)
        and [item.get("name") for item in items] == names
    ):
        return None, "its items are not the probes of the request, in order"
    judged: dict[str, tuple[float | None, str | None]] = {}
    for item in items:
        name, score, error = item["name"], item.get("score"), item.get("error")
        if isinstance(error, str) and error:
            judged[name] = (None, error)
        elif refs._finite_number(score):
            judged[name] = (score, None)
        else:
            return None, f"it gives {name} neither a score nor an error"
    return judged, ""


def _unstable(run: RunPaths, sid: str, name: str, calibrated: float, rescored: str) -> Finding:
    return _on_case(
        run,
        sid,
        name,
        f"the pack's round trip is not stable for {name}: calibrate scored {calibrated}, one "
        f"more render and parse scores {rescored}",
    )


def _on_case(run: RunPaths, sid: str, pointer: str, message: str) -> Finding:
    return Finding(run.dataset_case(sid), LAYER, pointer, message)


def _tail(stderr: str) -> str:
    """-> the judge's last non-blank line on stderr, cut to _TAIL characters, or ""."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1][:_TAIL] if lines else ""


def _one_line(text: str) -> str:
    """-> `text` with each run of white space as one space: one finding is one line."""
    return " ".join(text.split())
