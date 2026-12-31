"""smoke's replay: each calibrated probe, scored again through the judge 06-dataset ships.

Most tests run on the toy artifact run (tests/toy_artifact.py) built through
calibrate and then emitted with `emit --format aeh`: two cases, `scn-plan`
(a success task) and `scn-quiet` (an exempt task, so its echo probe is not
built). The run has no 06-suite/, so `smoke --run RUN` needs no --agents.

A test that changes the shipped judge edits or replaces the files under
06-dataset/judge/. The judge runs in a separate process, as the harness runs
it, so nothing here imports it. smoke checks 06-dataset first, and replays
nothing when a file of it is not what index.json records, or when
verify_artifacts.py or rubrica_judge.py is not the file this Rubrica ships
(the whole-dataset rule). So a test that edits one of those two makes the edit
the file this Rubrica ships, in a suite template folder that RUBRICA_SUITE_DIR
names, as a candidate judge does, and records its new sha256 in index.json
(the `ship` fixture). A test that edits parse_output.py, a calibration verdict,
an instance or a case's annotations calls replay_run itself: check-refs also
holds those to the pack and the run.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import signal
import subprocess  # nosec B404
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from rubrica import cli as rubrica_cli
from rubrica import emit_harbor, judge_child, refs, replay
from rubrica.artifacts import read_json, sha256_of, write_json
from rubrica.emit_aeh import ANNOTATIONS, emit_dataset
from rubrica.findings import Finding
from rubrica.judge_child import Failure
from rubrica.pack import PackError, load_pack
from rubrica.paths import RunPaths
from rubrica.refs import check_all, check_dataset, check_replay
from rubrica.replay import replay_run
from rubrica.validate import validate_artifact, validate_stage
from tests.artifact_graphs import TOY_CONTEXT
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run, ship_judge_copy
from tests.unit.test_cli import _write_roster
from tests.unit.test_refs_states import build_state

PLAN, QUIET = ARTIFACT_SIDS
JUDGE = "rubrica_judge.py"


@dataclass(frozen=True)
class Result:
    exit_code: int
    stdout: str
    stderr: str


@pytest.fixture
def cli(capsys):
    """-> a function that runs `rubrica` with the given arguments and returns its Result."""

    def invoke(*argv: object) -> Result:
        capsys.readouterr()
        code = rubrica_cli.main([str(arg) for arg in argv])
        out, err = capsys.readouterr()
        return Result(code, out, err)

    return invoke


@pytest.fixture
def run(tmp_path) -> RunPaths:
    """The toy artifact run through calibrate, with the dataset emit --format aeh wrote."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    assert emit_dataset(run) == (list(ARTIFACT_SIDS), [])
    return run


def _tree(root: Path) -> dict[str, bytes]:
    """-> every entry under `root`, by its POSIX path relative to `root`, with its bytes."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else b"<dir>"
        for path in sorted(root.rglob("*"))
    }


def _built(run: RunPaths, sid: str) -> list[dict]:
    """-> the probes of the stored calibration verdict of `sid` that were built, in its order."""
    return [p for p in read_json(run.calibration(sid))["probes"] if p["built"]]


def _probes(report: dict, sid: str) -> list[dict]:
    return next(case["probes"] for case in report["cases"] if case["scenario_id"] == sid)


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"fixture-cannot-reach: {old!r} is not once in {path.name}"
    path.write_text(text.replace(old, new), encoding="utf-8")


@pytest.fixture
def ship(tmp_path, monkeypatch) -> Callable[[RunPaths, str], None]:
    """-> a function that makes the judge file `name` of 06-dataset, as it is now, the one
    this Rubrica ships, so 06-dataset stays current (toy_artifact.ship_judge_copy)."""
    return lambda run, name: ship_judge_copy(run, name, tmp_path / "suite", monkeypatch)


def _replace_judge(ship: Callable[[RunPaths, str], None], run: RunPaths, source: str) -> None:
    (run.dataset_judge_dir / JUDGE).write_text(source, encoding="utf-8")
    ship(run, JUDGE)


def _smoke(run: RunPaths, message: str, sid: str = PLAN) -> str:
    """-> a replay finding as smoke prints it: on the case's folder, with no pointer."""
    return str(_on_case(run, message, sid))


def _on_case(run: RunPaths, message: str, sid: str = PLAN) -> Finding:
    return Finding(run.dataset_case(sid), "smoke", "", message)


def _reemit(run: RunPaths) -> str:
    return f"re-run `rubrica emit --run {run.root} --format aeh`, which writes 06-dataset/ again"


def _gone(pid: int, within: float = 10.0) -> bool:
    """Whether no process has the id `pid`, waiting up to `within` seconds for one to end."""
    deadline = time.monotonic() + within
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)


# -- a clean replay ------------------------------------------------------------
def test_smoke_replays_a_dataset_only_run_with_no_agents(run, cli):
    result = cli("smoke", "--run", run.root)
    assert result == Result(0, f"{run.replay_report}\n", "")
    report = read_json(run.replay_report)
    assert validate_artifact(run.replay_report, "replay") == []
    assert report["schema_version"] == "0.1"
    assert report["run_id"] == read_json(run.manifest)["run_id"]
    assert report["dataset_index_sha256"] == sha256_of(run.dataset_index)
    assert report["ok"] is True
    assert [case["scenario_id"] for case in report["cases"]] == list(ARTIFACT_SIDS)
    for sid in ARTIFACT_SIDS:
        built = _built(run, sid)
        probes = _probes(report, sid)
        assert [p["name"] for p in probes] == [p["name"] for p in built]
        for probe, stored in zip(probes, built, strict=True):
            assert probe["calibrated"] == probe["rescored"] == probe["judged"] == stored["score"]
            assert probe["ok"] is True
    # scn-quiet is exempt, so its verdict lists an echo that was never built: it
    # is not replayed, and it gives no finding.
    quiet = read_json(run.calibration(QUIET))["probes"]
    assert [p["built"] for p in quiet if p["name"] == "echo"] == [False]
    assert "echo" not in [p["name"] for p in _probes(report, QUIET)]


def test_the_replay_leaves_the_dataset_as_emit_wrote_it(run, cli):
    """The judge runs with its request and result in a folder of its own, under
    `python -I -B`, so 06-dataset/ gets no file and no __pycache__, and check-refs
    stays clean."""
    before = _tree(run.dataset_dir)
    assert cli("smoke", "--run", run.root).exit_code == 0
    assert _tree(run.dataset_dir) == before
    assert not list(run.dataset_dir.rglob("__pycache__"))
    assert check_all(run) == []


def test_the_judge_writes_no_bytecode_beside_a_module_the_pack_imports(run, cli, tmp_path):
    """The pack's parser in the judge folder imports a module from a folder of
    its own, as a pack imports an installed package such as yaml. The judge
    runs as `python -I -B`, so no __pycache__ is written beside that module:
    the judge process changes nothing in the Python install that runs it.
    Under -I, Python reads no PYTHONDONTWRITEBYTECODE, so only -B stops the
    bytecode."""
    helpers = tmp_path / "helpers"
    helpers.mkdir()
    (helpers / "helper.py").write_text("OUT = 'out'\n", encoding="utf-8")
    _edit(
        run.dataset_judge_dir / "parse_output.py",
        "from pathlib import PurePosixPath\n",
        "import sys\nfrom pathlib import PurePosixPath\n\n"
        f"sys.path.insert(0, {str(helpers)!r})\nimport helper\n",
    )
    # A judge that could not import the helper raises, which is a finding.
    report, findings = replay_run(run)
    assert findings == []
    assert report["ok"] is True
    assert [p.relative_to(helpers).as_posix() for p in sorted(helpers.rglob("*"))] == ["helper.py"]


def test_validate_stage_smoke_is_clean_on_a_dataset_only_run(run, cli):
    assert cli("smoke", "--run", run.root).exit_code == 0
    assert not run.report.exists()
    assert validate_stage(run, "smoke") == []


def test_a_second_replay_writes_the_same_report(run, cli):
    assert cli("smoke", "--run", run.root).exit_code == 0
    first = run.replay_report.read_bytes()
    assert cli("smoke", "--run", run.root).exit_code == 0
    assert run.replay_report.read_bytes() == first


# -- the shipped judge disagrees -------------------------------------------------
def test_a_judge_whose_verifier_halves_the_score_is_a_finding_per_probe(run, cli, ship):
    _edit(
        run.dataset_judge_dir / "verify_artifacts.py",
        "score=round(valid * facts, 6),",
        "score=round(valid * facts / 2, 6),",
    )
    ship(run, "verify_artifacts.py")
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 1, result
    report = read_json(run.replay_report)
    assert report["ok"] is False
    expected = []
    for sid in ARTIFACT_SIDS:
        for probe in _probes(report, sid):
            assert probe["calibrated"] == probe["rescored"]
            assert probe["judged"] == pytest.approx(probe["rescored"] / 2, abs=1e-6)
            # A probe that scores 0 scores 0 halved too.
            assert probe["ok"] is (probe["calibrated"] == 0)
            if probe["calibrated"] != 0:
                name = probe["name"]
                message = (
                    f"the shipped judge scores {name} {probe['judged']}, Rubrica's scorer "
                    f"{probe['rescored']}"
                )
                expected.append(_smoke(run, message, sid=sid))
    assert len(expected) > len(ARTIFACT_SIDS), "fixture-cannot-reach: too few scored probes"
    assert result.stdout.splitlines() == [str(run.replay_report), *sorted(expected)]


def test_a_judge_that_raises_for_a_probe_is_a_finding_on_that_probe(run, cli):
    """The pack's parser in the judge folder raises on no files: the empty probe."""
    _edit(
        run.dataset_judge_dir / "parse_output.py",
        "def parse(files, seed):\n",
        'def parse(files, seed):\n    if not files:\n        raise ValueError("no files at all")\n',
    )
    report, findings = replay_run(run)
    error = "rubrica judge: the pack's parse raised ValueError: no files at all"
    assert findings == [
        _on_case(run, f"the shipped judge raised for empty: {error}", sid=sid)
        for sid in ARTIFACT_SIDS
    ]
    assert read_json(run.replay_report) == report
    for sid in ARTIFACT_SIDS:
        [empty] = [p for p in _probes(report, sid) if p["name"] == "empty"]
        assert empty == {
            "name": "empty",
            "calibrated": 0.0,
            "rescored": 0.0,
            "judged": None,
            "ok": False,
        }
    assert report["ok"] is False


# -- the shipped judge does not finish -------------------------------------------
_HANGS = """\
import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
with open({pids!r}, "a", encoding="utf-8") as handle:
    handle.write(f"{{os.getpid()}} {{child.pid}}\\n")
time.sleep(120)
"""


def test_a_judge_that_hangs_is_killed_and_is_one_finding_for_the_case(
    run, cli, monkeypatch, tmp_path, ship
):
    """Review focus: a pack parser in a loop. The judge, and the process it
    started, are killed at the timeout; each case is one finding that names it,
    and smoke does not crash."""
    monkeypatch.setattr(emit_harbor, "VERIFIER_TIMEOUT_SEC", 3)
    pids = tmp_path / "pids.txt"
    _replace_judge(ship, run, _HANGS.format(pids=str(pids)))
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 1, result
    assert "Traceback" not in result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        str(run.replay_report),
        *[
            _smoke(
                run,
                f"the shipped judge did not finish within 3 s, so no probe of {sid} was judged",
                sid=sid,
            )
            for sid in ARTIFACT_SIDS
        ],
    ]
    report = read_json(run.replay_report)
    assert report["ok"] is False
    for sid in ARTIFACT_SIDS:
        probes = _probes(report, sid)
        assert [p["name"] for p in probes] == [p["name"] for p in _built(run, sid)]
        assert all(p["judged"] is None and p["ok"] is False for p in probes)
    started = [int(pid) for line in pids.read_text().splitlines() for pid in line.split()]
    assert len(started) == 2 * len(ARTIFACT_SIDS)
    assert all(_gone(pid) for pid in started), "a process the judge started is still running"


# -- smoke stopped while the judge runs --------------------------------------------
# The folder rubrica is imported from, so a CLI in a child process runs this code.
_SRC = Path(rubrica_cli.__file__).resolve().parents[1]


def _pids(path: Path) -> list[int]:
    """-> every pid the hanging judges wrote, from each whole line."""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").split("\n")[:-1]
    return [int(pid) for line in lines for pid in line.split()]


def _first_judge(path: Path, within: float = 60.0) -> list[int]:
    """-> the first hanging judge's pid and its child's, once it has written them."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if started := _pids(path):
            return started
        time.sleep(0.05)
    raise AssertionError("the judge never started")


def _kill_leftovers(pids: list[int]) -> None:
    """Kill each of `pids` that still runs, so a failed test leaves no process behind."""
    for pid in pids:
        if not _gone(pid, within=0):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize(
    ("sig", "exit_code"),
    [(signal.SIGTERM, 128 + signal.SIGTERM), (signal.SIGINT, -signal.SIGINT)],
    ids=["console-cancel", "ctrl-c"],
)
def test_stopping_smoke_while_the_judge_hangs_kills_the_judge_and_its_child(
    run, tmp_path, sig, exit_code, ship
):
    """The console cancels a job by sending SIGTERM to the CLI's process group
    (jobs.Console.cancel), and Ctrl-C sends SIGINT to the terminal's group. The
    judge runs in a session of its own, so neither signal reaches it: smoke must
    kill the judge, and the process it started, before smoke itself ends.

    An ignored SIGINT is passed on to each process started, and Python keeps
    it ignored, so a CLI that inherited one would wait out the 30 s and fail.
    The CLI's process gets the default SIGINT, whatever this process has. A
    test process that ignores SIGINT (a background job, or `trap "" INT`)
    skips the ctrl-c case: no Ctrl-C reaches a rubrica it starts."""
    if sig == signal.SIGINT and signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        pytest.skip("this test process ignores SIGINT, so no Ctrl-C reaches what it starts")
    pids = tmp_path / "pids.txt"
    _replace_judge(ship, run, _HANGS.format(pids=str(pids)))
    # As jobs.Console._cli starts the CLI: this interpreter, a session of its own.
    parent = subprocess.Popen(  # nosec B603
        [sys.executable, "-m", "rubrica.cli", "smoke", "--run", str(run.root)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        env={**os.environ, "PYTHONPATH": str(_SRC)},
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    try:
        started = _first_judge(pids)
        os.killpg(parent.pid, sig)
        parent.communicate(timeout=30)
        assert parent.returncode == exit_code
        assert all(_gone(pid) for pid in started), "the judge or its child is still running"
        assert _pids(pids) == started, "a second judge started after the signal"
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.communicate()
        _kill_leftovers(_pids(pids))


def test_a_sigterm_while_the_judge_runs_ends_smoke_after_the_judge_is_killed(
    run, cli, monkeypatch, tmp_path, ship
):
    """In process: the SIGTERM is a SystemExit, raised once the judge's group is
    killed, and the handler that was there before the replay is back."""
    monkeypatch.setattr(emit_harbor, "VERIFIER_TIMEOUT_SEC", 20)
    pids = tmp_path / "pids.txt"
    _replace_judge(ship, run, _HANGS.format(pids=str(pids)))
    caught: list[int] = []

    def before(signum, frame):
        caught.append(signum)

    previous = signal.signal(signal.SIGTERM, before)
    sender = threading.Thread(
        target=lambda: (_first_judge(pids), os.kill(os.getpid(), signal.SIGTERM))
    )
    try:
        sender.start()
        with pytest.raises(SystemExit) as stopped:
            cli("smoke", "--run", run.root)
        sender.join(timeout=60)
        assert stopped.value.code == 128 + signal.SIGTERM
        assert caught == [], "the SIGTERM reached the handler from before the replay"
        assert signal.getsignal(signal.SIGTERM) is before
        assert all(_gone(pid) for pid in _pids(pids)), "the judge or its child is still running"
        assert not run.replay_report.exists()
    finally:
        signal.signal(signal.SIGTERM, previous)
        sender.join(timeout=60)
        _kill_leftovers(_pids(pids))


def test_a_clean_replay_puts_the_sigterm_handler_back(run, cli):
    def before(signum, frame):
        raise AssertionError("no SIGTERM was sent")

    previous = signal.signal(signal.SIGTERM, before)
    try:
        assert cli("smoke", "--run", run.root).exit_code == 0
        assert signal.getsignal(signal.SIGTERM) is before
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_the_replay_runs_outside_the_main_thread(run):
    """signal.signal raises ValueError outside the main thread, so there the
    replay installs no handler, and runs as it does in the main thread."""
    out: dict = {}

    def replay() -> None:
        try:
            out["result"] = replay_run(run)
        except BaseException as exc:
            out["error"] = exc

    worker = threading.Thread(target=replay)
    worker.start()
    worker.join(timeout=120)
    assert "error" not in out, out.get("error")
    report, findings = out["result"]
    assert findings == []
    assert report["ok"] is True


def test_a_judge_that_exits_non_zero_is_one_finding_for_the_case(run, cli, ship):
    _replace_judge(
        ship, run, 'import sys\nprint("the judge broke", file=sys.stderr)\nsys.exit(3)\n'
    )
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 1, result
    assert "Traceback" not in result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        str(run.replay_report),
        *[
            _smoke(
                run,
                f"the shipped judge exited 3, so no probe of {sid} was judged: the judge broke",
                sid=sid,
            )
            for sid in ARTIFACT_SIDS
        ],
    ]
    report = read_json(run.replay_report)
    assert all(p["judged"] is None for sid in ARTIFACT_SIDS for p in _probes(report, sid))


def test_a_judge_that_exits_with_no_message_says_so(run, cli, ship):
    _replace_judge(ship, run, "import sys\nsys.exit(3)\n")
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 1, result
    assert _smoke(run, f"the shipped judge exited 3, so no probe of {PLAN} was judged") in (
        result.stdout.splitlines()
    )


_WRITES = """\
import json, sys
out = sys.argv[sys.argv.index("--out") + 1]
with open(out, "w", encoding="utf-8") as handle:
    handle.write({text!r})
"""


@pytest.mark.parametrize(
    ("source", "why"),
    [
        ("pass\n", "it wrote no result file"),
        (_WRITES.format(text="not json"), "it does not parse as JSON"),
        (
            _WRITES.format(text='{"items": []}'),
            "its items are not the probes of the request, in order",
        ),
        (
            _WRITES.format(text='{"items": [{"name": "reference_a"}]}'),
            "its items are not the probes of the request, in order",
        ),
    ],
    ids=["none", "not-json", "no-items", "one-item"],
)
def test_a_judge_that_writes_no_readable_result_is_one_finding_for_the_case(
    run, cli, ship, source, why
):
    _replace_judge(ship, run, source)
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 1, result
    assert result.stdout.splitlines() == [
        str(run.replay_report),
        *[
            _smoke(
                run,
                f"the shipped judge wrote no readable result, so no probe of {sid} was judged: "
                f"{why}",
                sid=sid,
            )
            for sid in ARTIFACT_SIDS
        ],
    ]


def test_a_result_item_with_neither_a_score_nor_an_error_is_unreadable(run, cli, ship):
    names = [p["name"] for p in _built(run, PLAN)]
    items = json.dumps({"items": [{"name": name} for name in names]})
    _replace_judge(ship, run, _WRITES.format(text=items))
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 1, result
    assert (
        _smoke(
            run,
            f"the shipped judge wrote no readable result, so no probe of {PLAN} was judged: it "
            f"gives {names[0]} neither a score nor an error",
        )
        in result.stdout.splitlines()
    )


# -- Rubrica's own round trip ------------------------------------------------------
def test_a_stored_score_the_round_trip_does_not_give_again_is_a_finding(run, cli):
    """The replay scores the files again with Rubrica's scorer, and holds that to
    the stored verdict's score. Here the stored score is a hand edit."""
    verdict = read_json(run.calibration(PLAN))
    [reference_a] = [p for p in verdict["probes"] if p["name"] == "reference_a"]
    reference_a["score"] = 0.5
    write_json(run.calibration(PLAN), verdict)
    report, findings = replay_run(run)
    assert findings == [
        _on_case(
            run,
            "the pack's round trip is not stable for reference_a: calibrate scored 0.5, one "
            "more render and parse scores 1.0",
        ),
    ]
    assert read_json(run.replay_report) == report
    [probe] = [p for p in _probes(report, PLAN) if p["name"] == "reference_a"]
    assert probe == {
        "name": "reference_a",
        "calibrated": 0.5,
        "rescored": 1.0,
        "judged": 1.0,
        "ok": False,
    }


def test_a_stored_probe_calibrate_does_not_score_again_is_a_finding(run, cli):
    verdict = read_json(run.calibration(PLAN))
    extra = dict(verdict["probes"][-1], name="wrong_zz", assertion="zz", score=0.5)
    verdict["probes"].append(extra)
    write_json(run.calibration(PLAN), verdict)
    report, findings = replay_run(run)
    assert findings == [
        _on_case(
            run,
            "the pack's round trip is not stable for wrong_zz: calibrate scored 0.5, one more "
            "render and parse scores none: calibrate, run again, scored no such probe",
        ),
    ]
    [probe] = [p for p in _probes(report, PLAN) if p["name"] == "wrong_zz"]
    assert (probe["rescored"], probe["judged"], probe["ok"]) == (None, None, False)


# -- cases that are not replayed ---------------------------------------------------
def test_a_case_whose_calibration_is_not_current_is_not_replayed(run):
    """check-refs names the stale dataset, and smoke then replays nothing. Called
    on its own, the replay names the case once and the command that writes the
    dataset again, and replays the rest."""
    graph = read_json(run.reference_b(QUIET))
    graph["records"][0]["fields"]["name"] = "a new name"
    write_json(run.reference_b(QUIET), graph)
    report, findings = replay_run(run)
    assert findings == [
        _on_case(
            run,
            f"06-dataset is out of date for {QUIET}, so it was not replayed; {_reemit(run)}, "
            "then run rubrica smoke again",
            sid=QUIET,
        ),
    ]
    assert read_json(run.replay_report) == report
    assert [case["scenario_id"] for case in report["cases"]] == [PLAN]
    assert report["ok"] is True


def test_with_no_case_replayed_no_report_is_written(run, cli):
    """And a report from an earlier replay is removed (carry 2): its ok would
    still stand for a replay that did not run."""
    assert cli("smoke", "--run", run.root).exit_code == 0
    assert run.replay_report.is_file()
    for sid in ARTIFACT_SIDS:
        graph = read_json(run.reference_b(sid))
        graph["records"][0]["fields"]["name"] = "a new name"
        write_json(run.reference_b(sid), graph)
    report, findings = replay_run(run)
    assert report is None
    assert findings == [
        _on_case(
            run,
            f"06-dataset is out of date for {sid}, so it was not replayed; {_reemit(run)}, "
            "then run rubrica smoke again",
            sid=sid,
        )
        for sid in ARTIFACT_SIDS
    ]
    assert not run.replay_report.exists()


def test_finite_number_reads_an_int_too_large_for_a_float_as_not_finite():
    """JSON can carry an int of any size, and math.isfinite converts it to a float,
    which raises OverflowError past the float range: that is not a finite number."""
    assert refs.finite_number(10**400) is False
    assert refs.finite_number(-(10**400)) is False
    assert refs.finite_number(10**300) is True
    assert refs.finite_number(1.5) is True
    assert refs.finite_number(float("nan")) is False
    assert refs.finite_number(True) is False


@pytest.mark.parametrize("score", [None, 10**400], ids=["none", "too-large-for-a-float"])
def test_a_verdict_whose_built_probes_have_no_score_is_a_finding_on_it(run, score):
    """An int too large for a float is no score: the same finding, not an OverflowError."""
    verdict = read_json(run.calibration(PLAN))
    verdict["probes"][0]["score"] = score
    write_json(run.calibration(PLAN), verdict)
    report, findings = replay_run(run)
    assert findings == [
        Finding(
            run.calibration(PLAN),
            "smoke",
            "/probes",
            f"{PLAN}'s calibration verdict does not give each probe it built a name and a "
            f"score, so {PLAN} was not replayed; run rubrica calibrate --run {run.root}, "
            "then emit and smoke again",
        )
    ]
    assert [c["scenario_id"] for c in report["cases"]] == [QUIET]


def test_a_case_whose_annotations_do_not_parse_is_not_replayed(run):
    path = run.dataset_case(PLAN) / ANNOTATIONS
    path.write_text("rubrica: [not json\n", encoding="utf-8")
    _, findings = replay_run(run)
    [line] = [str(finding) for finding in findings]
    prefix = _smoke(run, f"{PLAN}'s {ANNOTATIONS} cannot be read, so {PLAN} was not replayed: ")
    assert line.startswith(prefix), line
    assert f"malformed JSON in {path}" in line
    assert line.endswith(f"; {_reemit(run)}")


def test_a_world_model_that_is_not_an_object_is_exit_2(run, cli):
    write_json(run.world_model, [])
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert str(run.world_model) in result.stderr
    assert not run.replay_report.exists()


def test_replay_refuses_an_unusable_pack_with_exit_2(run, cli):
    """A context file of 00-pack/ changed after intake, so the pack is not what
    the manifest records. No calibration verdict and no part of the dataset
    records the file on disk, so both are current and the replay refuses."""
    path = run.pack_dir / TOY_CONTEXT
    path.write_text(path.read_text(encoding="utf-8") + "one more line\n", encoding="utf-8")
    assert check_dataset(run) == []
    result = cli("smoke", "--run", run.root)
    assert result == Result(
        2,
        "",
        f"error: {run.pack_dir}: the run's target pack is not usable, so smoke cannot score the "
        "tasks of artifact-bound capability cap-plan, and writes nothing; "
        f"`rubrica check-refs --run {run.root}` names why, against the manifest or 00-pack/\n",
    )
    assert not run.replay_report.exists()


def _does_not_load(root: Path) -> None:
    raise PackError(f"{root / 'parse_output.py'}: the pack does not load")


def _renders_a_number(root: Path):
    """-> the pack at `root`, with a render that returns what no correct render returns."""
    return dataclasses.replace(load_pack(root), render=lambda graph, seed: 5)


@pytest.mark.parametrize(
    ("loader", "module", "said"),
    [
        (_does_not_load, "parse_output.py", "the pack does not load"),
        (
            _renders_a_number,
            "render_output.py",
            "render() returned a value of type int, not its files (a dict of paths to texts)",
        ),
    ],
    ids=["does-not-load", "guard"],
)
def test_replay_pack_error_is_exit_2(run, cli, monkeypatch, loader, module, said):
    """A pack that does not load, and a PackError from calibrate's guard."""
    monkeypatch.setattr(replay, "load_pack", loader)
    result = cli("smoke", "--run", run.root)
    assert result == Result(2, "", f"error: {run.pack_dir / module}: {said}\n")
    assert not run.replay_report.exists()


# -- the replay's texts, as they were before judge_child --------------------------------
_TEXTS = {
    "timeout": (
        Failure("timeout", None, "", 3.0),
        "the shipped judge did not finish within 3.0 s, so no probe of {sid} was judged",
    ),
    "exit": (
        Failure("exit", 3, "the judge broke", 3.0),
        "the shipped judge exited 3, so no probe of {sid} was judged: the judge broke",
    ),
    "result": (
        Failure("result", None, "it wrote no result file", 3.0),
        "the shipped judge wrote no readable result, so no probe of {sid} was judged: it wrote "
        "no result file",
    ),
    "raised": (None, "the shipped judge raised for {name}: rubrica judge: it broke"),
}


@pytest.mark.parametrize("kind", list(_TEXTS))
def test_replay_texts_are_unchanged(run, monkeypatch, kind):
    """One finding per case for a judge process that failed, and one per probe
    for an item the judge raised for. judge_child.run_judge is replaced, so each
    comes from what it returns."""
    failure, text = _TEXTS[kind]
    calls: list[tuple[Path, dict]] = []

    def run_judge(judge_dir, items, **kwargs):
        calls.append((judge_dir, kwargs))
        if failure is not None:
            return failure
        return [{"name": i["name"], "error": "rubrica judge: it broke"} for i in items]

    monkeypatch.setattr(judge_child, "run_judge", run_judge)
    _, findings = replay_run(run)
    if failure is None:
        expected = [
            _on_case(run, text.format(name=probe["name"]), sid)
            for sid in ARTIFACT_SIDS
            for probe in _built(run, sid)
        ]
    else:
        expected = [_on_case(run, text.format(sid=sid), sid) for sid in ARTIFACT_SIDS]
    assert findings == expected
    kwargs = {"timeout": emit_harbor.VERIFIER_TIMEOUT_SEC, "prefix": "rubrica-replay-"}
    assert calls == [(run.dataset_judge_dir, kwargs)] * len(ARTIFACT_SIDS)


def test_replay_pointers_are_empty(run, monkeypatch):
    """A probe's name is no JSON Pointer into a case's folder, so each replay
    finding has the pointer "", and its message names the probe."""
    verdict = read_json(run.calibration(PLAN))
    [reference_a] = [p for p in verdict["probes"] if p["name"] == "reference_a"]
    reference_a["score"] = 0.5
    write_json(run.calibration(PLAN), verdict)

    def run_judge(judge_dir, items, **kwargs):
        return [
            {"name": "empty", "error": "it broke"}
            if i["name"] == "empty"
            else {"name": i["name"], "score": 0.25, "rationale": ""}
            for i in items
        ]

    monkeypatch.setattr(judge_child, "run_judge", run_judge)
    _, findings = replay_run(run)
    messages = [f.message for f in findings]
    for start in (
        "the pack's round trip is not stable for reference_a: ",
        "the shipped judge raised for empty: ",
        "the shipped judge scores reference_b 0.25, ",
    ):
        assert any(m.startswith(start) for m in messages), start
    assert {(f.artifact, f.layer, f.pointer) for f in findings} == {
        (run.dataset_case(sid), "smoke", "") for sid in ARTIFACT_SIDS
    }


# -- --agents ------------------------------------------------------------------------
def test_a_run_with_packages_needs_agents(tmp_path, cli):
    run = build_state(tmp_path / "run", "emit")
    assert run.scenario_ids_with_tasks()
    result = cli("smoke", "--run", run.root)
    assert result == Result(
        2, "", "error: 06-suite holds packages, and running them needs --agents\n"
    )
    assert not run.report.exists()


def test_agents_on_a_run_with_no_package_are_unused(run, cli, tmp_path):
    roster = _write_roster(tmp_path)
    result = cli("smoke", "--run", run.root, "--agents", roster)
    assert result == Result(
        0, f"{run.replay_report}\n", "note: --agents is unused: 06-suite has no packages\n"
    )
    assert not run.report.exists()


def test_a_run_with_neither_output_gives_the_no_packages_finding(tmp_path, cli):
    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    result = cli("smoke", "--run", run.root)
    assert result.exit_code == 1, result
    assert result.stdout.splitlines() == [
        str(
            Finding(
                run.suite_dir,
                "smoke",
                "",
                "no emitted packages to run; emit must produce at least one package before "
                "smoke, and a report over no tasks cannot be written",
            )
        )
    ]
    assert not run.replay_report.exists()


# -- check-refs over 07-replay.json ----------------------------------------------------
@pytest.fixture
def replayed(run, cli) -> RunPaths:
    assert cli("smoke", "--run", run.root).exit_code == 0
    assert check_replay(run) == []
    return run


def _edit_report(run: RunPaths, change) -> None:
    report = read_json(run.replay_report)
    change(report)
    write_json(run.replay_report, report)


def _on_report(run: RunPaths, pointer: str, message: str) -> Finding:
    return Finding(run.replay_report, "refs", pointer, message)


def test_check_replay_says_nothing_without_a_replay(run):
    assert not run.replay_report.exists()
    assert check_replay(run) == []


def test_check_replay_names_a_case_the_replay_never_ran(replayed):
    _edit_report(replayed, lambda r: r["cases"].pop())
    assert check_replay(replayed) == [
        _on_report(replayed, "/cases", f"the replay for {QUIET} was never run")
    ]


def test_check_replay_names_a_probe_whose_ok_does_not_match_its_numbers(replayed):
    def change(report):
        report["cases"][0]["probes"][0]["judged"] = 0.25

    _edit_report(replayed, change)
    name = read_json(replayed.replay_report)["cases"][0]["probes"][0]["name"]
    assert check_replay(replayed) == [
        _on_report(
            replayed,
            "/cases/0/probes/0/ok",
            f"{PLAN}'s probe {name} is ok true, but its three scores give false",
        )
    ]


def test_check_replay_names_a_top_ok_that_does_not_match_its_probes(replayed):
    _edit_report(replayed, lambda r: r.update(ok=False))
    assert check_replay(replayed) == [
        _on_report(replayed, "/ok", "the replay is ok false, but its probes give true")
    ]


def test_check_replay_names_a_replay_of_another_dataset(replayed):
    _edit_report(replayed, lambda r: r.update(dataset_index_sha256="0" * 64))
    assert check_replay(replayed) == [
        _on_report(
            replayed,
            "/dataset_index_sha256",
            "the replay predates the current 06-dataset; run rubrica smoke again",
        )
    ]


def test_a_dataset_emitted_again_makes_the_replay_out_of_date(replayed):
    index = read_json(replayed.dataset_index)
    index["files"]["groups.json"] = "f" * 64
    write_json(replayed.dataset_index, index)
    assert _on_report(
        replayed,
        "/dataset_index_sha256",
        "the replay predates the current 06-dataset; run rubrica smoke again",
    ) in check_replay(replayed)


@pytest.mark.parametrize(
    ("text", "what"),
    [("{not json", "malformed JSON in"), ("[]", "07-replay.json is an array, not a JSON object")],
    ids=["not-json", "array"],
)
def test_check_replay_names_a_replay_it_cannot_read(replayed, text, what):
    replayed.replay_report.write_text(text, encoding="utf-8")
    [finding] = check_replay(replayed)
    assert (finding.artifact, finding.layer, finding.pointer) == (
        replayed.replay_report,
        "refs",
        "",
    )
    assert what in finding.message
    assert finding.message.endswith("; run rubrica smoke again")
