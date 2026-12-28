"""judge_child: the shipped judge's child process, run on stub judges.

Each test writes a stub rubrica_judge.py into a folder of its own and runs it
through run_judge, as the replay does. A stub reads the request named after
`--replay` and writes its result to the path after `--out`, as the real judge's
replay mode does. The real judge is tested in test_rubrica_judge.py, and
through the replay in test_replay.py. The breakdown check is tested here, with
stubs and with result files, and test_rubrica_judge.py runs it once on the
real judge's breakdowns.

A stub that hangs or starts a sleeper writes the pids to a file, and the test
kills each one that is still running, so a failed test leaves no process
behind.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess  # nosec B404
import threading
from pathlib import Path

import pytest

from rubrica import judge_child
from rubrica.judge_child import Failure, Unreadable, failure_message, read_items, run_judge
from rubrica.suite import verify_artifacts as va
from tests.artifact_graphs import TARGET, fact, graph, item, task
from tests.unit.test_replay import _gone

PREFIX = "rubrica-tests-"
TIMEOUT = 60.0
UNJUDGED = "so no probe of scn-plan was judged"
NOT_THE_PROBES = "its items are not the probes of the request, in order"
ITEMS = [
    {"name": "a", "outputs": {"files": {"out/a.md": "# A\n"}, "annotations": {"rubrica": {}}}},
    {"name": "b", "outputs": {"files": {}, "annotations": {"rubrica": {}}}},
]
NAMES = [i["name"] for i in ITEMS]

# A stub judge in replay mode: it reads the request, runs BEFORE, and writes one
# result item per request item, ITEM being an expression of the request item.
_STUB = """\
import json, os, signal, subprocess, sys, time
request = sys.argv[sys.argv.index("--replay") + 1]
out = sys.argv[sys.argv.index("--out") + 1]
with open(request, encoding="utf-8") as handle:
    items = json.load(handle)["items"]
{before}
with open(out, "w", encoding="utf-8") as handle:
    json.dump({{"items": [{item} for item in items]}}, handle)
"""
SCORED = '{"name": item["name"], "score": 0.5, "rationale": "stub"}'


def _judge(tmp_path: Path, before: str = "", item: str = SCORED) -> Path:
    """-> a folder with a stub rubrica_judge.py, made from _STUB."""
    return _source(tmp_path, _STUB.format(before=before, item=item))


def _source(tmp_path: Path, source: str) -> Path:
    """-> a folder whose rubrica_judge.py is `source`."""
    folder = tmp_path / "judge"
    folder.mkdir()
    (folder / "rubrica_judge.py").write_text(source, encoding="utf-8")
    return folder


def _run(folder: Path, timeout: float = TIMEOUT, **kwargs) -> list[dict] | Failure:
    return run_judge(folder, ITEMS, timeout=timeout, prefix=PREFIX, **kwargs)


def _pids(path: Path) -> list[int]:
    return [int(pid) for pid in path.read_text(encoding="utf-8").split()] if path.is_file() else []


def _kill_leftovers(pids: list[int]) -> None:
    """Kill each of `pids` that still runs, so a failed test leaves no process behind."""
    for pid in pids:
        if not _gone(pid, within=0):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)


def _breakdown() -> dict:
    """-> a breakdown as verify_artifacts gives it: one penalty and two assertions."""
    scored = graph(item("A", area="x"), problems=[("dangling", "A", "needs ghost, not an item")])
    judged = task(
        [fact("r-build", kind="count", select={"where": {"kind": "build"}})],
        [fact("f-z", 0.5, kind="count", select={"where": {"area": "z"}})],
    )
    breakdown = va.score_graph(scored, TARGET, judged, breakdown=True)["breakdown"]
    assert breakdown["penalties"] and len(breakdown["assertions"]) == 2, "fixture-cannot-reach"
    return breakdown


# -- what a judge gives -----------------------------------------------------------
def test_run_judge_returns_the_items(tmp_path):
    """The stub echoes each item's outputs in its rationale, so the request reached it."""
    folder = _judge(
        tmp_path,
        item='{"name": item["name"], "score": 0.5, '
        '"rationale": json.dumps(item["outputs"], sort_keys=True)}',
    )
    assert _run(folder) == [
        {"name": i["name"], "score": 0.5, "rationale": json.dumps(i["outputs"], sort_keys=True)}
        for i in ITEMS
    ]


def test_the_judge_runs_in_a_temporary_folder_named_with_the_prefix(tmp_path):
    folder = _judge(tmp_path, item='{"name": item["name"], "score": 0.5, "rationale": os.getcwd()}')
    [first, second] = _run(folder)
    cwd = Path(first["rationale"])
    assert second["rationale"] == str(cwd)
    assert cwd.name.startswith(PREFIX)
    assert not cwd.exists()


def test_an_error_item_is_kept_with_its_error_only(tmp_path):
    """An item with an error is one the judge raised for, even beside a score."""
    folder = _judge(
        tmp_path,
        item='{"name": item["name"], "error": "it broke", "score": 0.5}'
        ' if item["name"] == "b" else '
        '{"name": item["name"], "score": 1.0, "rationale": "", "error": None}',
    )
    assert _run(folder) == [
        {"name": "a", "score": 1.0, "rationale": ""},
        {"name": "b", "error": "it broke"},
    ]


# -- what a judge fails to give ------------------------------------------------------
_HANGS = """\
import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
with open({pids!r}, "a", encoding="utf-8") as handle:
    handle.write(f"{{os.getpid()}} {{child.pid}}\\n")
time.sleep(120)
"""


def test_a_hanging_judge_is_a_timeout_failure(tmp_path):
    """The judge and the process it started are killed at the timeout."""
    pids = tmp_path / "pids.txt"
    folder = _source(tmp_path, _HANGS.format(pids=str(pids)))
    try:
        assert _run(folder, timeout=3) == Failure("timeout", None, "", 3)
        started = _pids(pids)
        assert len(started) == 2
        assert all(_gone(pid) for pid in started), "a process the judge started is still running"
    finally:
        _kill_leftovers(_pids(pids))


def test_a_judge_that_exits_3_is_an_exit_failure_with_its_tail(tmp_path):
    """The tail is the last line on stderr that is not blank, cut to 200 characters."""
    source = (
        "import sys\n"
        "print('first', file=sys.stderr)\n"
        "print('x' * 250, file=sys.stderr)\n"
        "print('   ', file=sys.stderr)\n"
        "sys.exit(3)\n"
    )
    assert _run(_source(tmp_path, source)) == Failure("exit", 3, "x" * 200, TIMEOUT)


def test_a_result_with_the_wrong_names_is_unreadable(tmp_path):
    folder = _judge(tmp_path, before="items.reverse()")
    assert _run(folder) == Failure("result", None, NOT_THE_PROBES, TIMEOUT)


def test_failure_message_gives_the_replay_texts():
    assert failure_message(Failure("timeout", None, "", 3.0), UNJUDGED) == (
        f"the shipped judge did not finish within 3.0 s, {UNJUDGED}"
    )
    assert failure_message(Failure("exit", 3, "the judge broke", 3.0), UNJUDGED) == (
        f"the shipped judge exited 3, {UNJUDGED}: the judge broke"
    )
    assert failure_message(Failure("exit", 3, "", 3.0), UNJUDGED) == (
        f"the shipped judge exited 3, {UNJUDGED}"
    )
    assert failure_message(Failure("result", None, "it wrote no result file", 3.0), UNJUDGED) == (
        f"the shipped judge wrote no readable result, {UNJUDGED}: it wrote no result file"
    )


# -- read_items --------------------------------------------------------------------
def _result(tmp_path: Path, document: object) -> Path:
    path = tmp_path / "result.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (None, "it wrote no result file"),
        ("not json", "it does not parse as JSON"),
        ('{"items": [{"name": "a", "score": 1.0}]}', NOT_THE_PROBES),
        ('{"items": ["a", "b"]}', NOT_THE_PROBES),
        ('[{"name": "a"}]', NOT_THE_PROBES),
        (
            '{"items": [{"name": "a", "score": 1.0}, {"name": "b", "score": NaN}]}',
            "it gives b neither a score nor an error",
        ),
        (
            '{"items": [{"name": "a", "error": ""}, {"name": "b", "score": 1.0}]}',
            "it gives a neither a score nor an error",
        ),
        (
            '{"items": [{"name": "a", "score": true}, {"name": "b", "score": 1.0}]}',
            "it gives a neither a score nor an error",
        ),
    ],
    ids=["none", "not-json", "one-item", "not-objects", "not-an-object", "nan", "no-error", "bool"],
)
def test_read_items_says_why_a_result_cannot_be_used(tmp_path, text, why):
    path = tmp_path / "result.json"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    with pytest.raises(Unreadable) as raised:
        read_items(path, NAMES, breakdown=False)
    assert str(raised.value) == why


def test_the_items_are_named_by_the_noun_given(tmp_path):
    """The replay's items are probes, by default; the trials' are trials."""
    path = _result(tmp_path, {"items": []})
    with pytest.raises(Unreadable) as raised:
        read_items(path, NAMES, breakdown=False, noun="trials")
    assert str(raised.value) == "its items are not the trials of the request, in order"
    folder = _judge(tmp_path, item="None")
    assert _run(folder, noun="trials") == Failure(
        "result", None, "its items are not the trials of the request, in order", TIMEOUT
    )
    assert _run(folder) == Failure("result", None, NOT_THE_PROBES, TIMEOUT)


def test_without_breakdown_the_breakdown_is_not_read(tmp_path):
    items = [{"name": "a", "score": 1.0, "breakdown": "anything"}, {"name": "b", "score": 0.0}]
    assert read_items(_result(tmp_path, {"items": items}), NAMES, breakdown=False) == items


def test_a_well_formed_breakdown_is_kept(tmp_path):
    breakdown = _breakdown()
    items = [{"name": "a", "score": 0.9, "breakdown": breakdown}, {"name": "b", "error": "no"}]
    path = _result(tmp_path, {"items": items})
    assert read_items(path, NAMES, breakdown=True) == items


def _without(mapping: dict, key: str) -> dict:
    return {k: v for k, v in mapping.items() if k != key}


def _malformed() -> dict[str, object]:
    """-> each breakdown the check refuses, by an id that says what is wrong with it."""
    good = _breakdown()
    penalty, assertion = good["penalties"][0], good["assertions"][0]

    def with_penalty(**changes):
        return {**good, "penalties": [{**penalty, **changes}]}

    def with_assertion(**changes):
        return {**good, "assertions": [{**assertion, **changes}]}

    return {
        "absent": None,
        "not-an-object": [good],
        "a-key-missing": _without(good, "incomplete"),
        "a-key-more": {**good, "score": 1.0},
        "complete-not-bool": {**good, "complete": 1},
        "incomplete-not-strings": {**good, "incomplete": [3]},
        "penalties-not-a-list": {**good, "penalties": penalty},
        "penalty-not-an-object": {**good, "penalties": ["dangling"]},
        "rule-not-a-string": with_penalty(rule=None),
        "records-not-strings": with_penalty(records=[1]),
        "records-missing": {**good, "penalties": [_without(penalty, "records")]},
        "amount-nan": with_penalty(amount=float("nan")),
        "amount-bool": with_penalty(amount=True),
        "amount-text": with_penalty(amount="0.1"),
        "messages-not-a-list": with_penalty(messages="needs ghost"),
        "assertions-not-a-list": {**good, "assertions": assertion},
        "assertion-not-an-object": {**good, "assertions": [[assertion]]},
        "id-not-a-string": with_assertion(id=7),
        "polarity-other": with_assertion(polarity="optional"),
        "polarity-a-list": with_assertion(polarity=["required"]),
        "held-not-bool": with_assertion(held=1),
        "held-missing": {**good, "assertions": [_without(assertion, "held")]},
    }


@pytest.mark.parametrize("which", list(_malformed()))
def test_a_scored_item_with_no_well_formed_breakdown_is_unreadable(tmp_path, which):
    first = {"name": "a", "score": 1.0}
    breakdown = _malformed()[which]
    if breakdown is not None:
        first["breakdown"] = breakdown
    items = [first, {"name": "b", "score": 1.0, "breakdown": _breakdown()}]
    with pytest.raises(Unreadable) as raised:
        read_items(_result(tmp_path, {"items": items}), NAMES, breakdown=True)
    assert str(raised.value) == "it gives a no well-formed breakdown"


def test_weight_rationale_detail_and_selected_are_not_checked(tmp_path):
    good = _breakdown()
    loose = {**good["assertions"][0], "weight": "x", "rationale": 3, "detail": None, "selected": 1}
    breakdown = {**good, "assertions": [loose]}
    items = [{"name": "a", "score": 1.0, "breakdown": breakdown}, {"name": "b", "error": "no"}]
    assert read_items(_result(tmp_path, {"items": items}), NAMES, breakdown=True) == items


def test_run_judge_with_breakdown_reads_the_breakdowns_of_a_stub(tmp_path):
    breakdown = _breakdown()
    folder = _judge(
        tmp_path, item=f'{{"name": item["name"], "score": 0.9, "breakdown": {breakdown!r}}}'
    )
    assert _run(folder, breakdown=True) == [
        {"name": name, "score": 0.9, "breakdown": breakdown} for name in NAMES
    ]


def test_run_judge_with_breakdown_refuses_a_stub_without_one(tmp_path):
    folder = _judge(tmp_path)
    why = "it gives a no well-formed breakdown"
    assert _run(folder, breakdown=True) == Failure("result", None, why, TIMEOUT)
    assert _run(folder) == [{"name": n, "score": 0.5, "rationale": "stub"} for n in NAMES]


# -- the judge's process group ---------------------------------------------------------
def test_a_grandchild_is_killed_on_a_normal_exit(tmp_path):
    """The stub starts a sleeper with closed stdio and exits 0 without waiting for it."""
    pids = tmp_path / "pids.txt"
    before = (
        'sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], '
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"with open({str(pids)!r}, 'w', encoding='utf-8') as handle:\n"
        "    handle.write(str(sleeper.pid))"
    )
    try:
        assert _run(_judge(tmp_path, before=before)) == [
            {"name": n, "score": 0.5, "rationale": "stub"} for n in NAMES
        ]
        [sleeper] = _pids(pids)
        assert _gone(sleeper, within=2), "the judge's sleeper is still running"
    finally:
        _kill_leftovers(_pids(pids))


def test_killpg_permission_error_is_suppressed(tmp_path, monkeypatch):
    """macOS gives EPERM for a group whose processes have all exited and are not reaped."""
    calls: list[tuple[int, int]] = []

    def killpg(pgid: int, sig: int) -> None:
        calls.append((pgid, sig))
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "killpg", killpg)
    assert _run(_judge(tmp_path)) == [{"name": n, "score": 0.5, "rationale": "stub"} for n in NAMES]
    assert [sig for _, sig in calls] == [signal.SIGKILL]


# -- signals ------------------------------------------------------------------------------
@pytest.fixture
def sigterm():
    """Put back the SIGTERM handler the test found, whatever the test leaves."""
    previous = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, previous)


def test_an_ignored_sigterm_stays_ignored(tmp_path, sigterm):
    """The stub sends SIGTERM to smoke's process: it stays ignored, and the judge finishes."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    folder = _judge(tmp_path, before="os.kill(os.getppid(), signal.SIGTERM)\ntime.sleep(0.2)")
    assert _run(folder) == [{"name": n, "score": 0.5, "rationale": "stub"} for n in NAMES]
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_IGN


def test_a_sigterm_pending_at_the_restore_ends_with_the_handler_from_before(
    tmp_path, monkeypatch, sigterm
):
    """signal.signal runs a pending handler before it changes one. So a SIGTERM
    that came as the judge ended runs the handler of the judge's run when that
    handler is taken away. It is kept, and raised once the one from before is back."""
    caught: list[int] = []

    def before(signum, frame):
        caught.append(signum)

    signal.signal(signal.SIGTERM, before)
    real = signal.signal

    def with_a_sigterm_pending(signum, handler):
        current = signal.getsignal(signum)
        if signum == signal.SIGTERM and isinstance(current, judge_child.Terminate):
            current(signum, None)
        return real(signum, handler)

    monkeypatch.setattr(signal, "signal", with_a_sigterm_pending)
    with pytest.raises(SystemExit) as stopped:
        _run(_judge(tmp_path))
    assert stopped.value.code == 128 + signal.SIGTERM
    assert signal.getsignal(signal.SIGTERM) is before
    assert caught == []


_SLEEPS = """\
import time
time.sleep(120)
"""


@pytest.mark.parametrize(
    ("sig", "raised"),
    [(signal.SIGINT, KeyboardInterrupt), (signal.SIGTERM, SystemExit)],
    ids=["ctrl-c", "sigterm"],
)
def test_a_signal_while_the_judge_starts_kills_it(tmp_path, monkeypatch, sigterm, sig, raised):
    """The signal comes once Popen has started the judge and before it returns:
    it is raised where the judge can be killed first."""
    # A handler of the test's own, so a SIGTERM the code under test does not
    # handle cannot end the test process.
    signal.signal(signal.SIGTERM, lambda signum, frame: None)
    started: list[int] = []
    real = subprocess.Popen

    class SignalledWhileStarting(real):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self.pid)
            signal.pthread_kill(threading.get_ident(), sig)

    monkeypatch.setattr(subprocess, "Popen", SignalledWhileStarting)
    try:
        with pytest.raises(raised):
            _run(_source(tmp_path, _SLEEPS))
        [pid] = started
        assert _gone(pid), "the judge is still running"
    finally:
        for pid in started:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)


def test_the_judge_starts_with_the_signal_mask_from_before(tmp_path):
    """SIGINT and SIGTERM are blocked while the judge starts, and not in the judge."""
    before = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    folder = _judge(
        tmp_path,
        item='{"name": item["name"], "score": 0.5, "rationale": '
        "json.dumps(sorted(int(s) for s in signal.pthread_sigmask(signal.SIG_BLOCK, ())))}",
    )
    [first, _] = _run(folder)
    assert json.loads(first["rationale"]) == sorted(int(s) for s in before)
    assert signal.pthread_sigmask(signal.SIG_BLOCK, ()) == before
