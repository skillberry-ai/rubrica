"""judge_child: the judge 06-dataset ships, run in a child process as the harness runs it.

smoke scores files with 06-dataset/judge/rubrica_judge.py in its replay mode
(`--replay REQUEST --out RESULT`) through run_judge: the replay (replay.py)
scores the files of each calibration probe of a case this way, and trials.py
the files of each imported trial of a case. One process scores every item of
one request.

The judge runs as `python -I -B`, with PATH set to /usr/bin:/bin and no other
environment variable (JUDGE_ENV). -I keeps the judge folder off its import
path, and -B keeps the judge from writing bytecode, so the judge process
changes nothing in the Python install that runs it, not even beside a package
the pack's code imports. The request and the result are in a temporary
folder, which is also the judge's working folder, so nothing is written into
06-dataset/.

A judge that runs past the timeout, exits non-zero, or writes no result that
can be read gives a Failure, and failure_message gives its text. The judge
runs in a session of its own, so at the timeout it is killed with every
process it started, and none is left running. When the judge ends by itself,
its process group is killed too: a process it started (a pack's parser can
start one) does not outlive it.

A session of its own also means that no signal sent to smoke's process group
reaches the judge: not the console's cancel (SIGTERM to the group), and not
Ctrl-C (SIGINT). So while a judge runs, smoke kills it and every process it
started before smoke itself ends, on any exception. In the main thread a
SIGTERM is made one, a SystemExit with code 143 (Terminate), unless the caller
ignores SIGTERM: then it stays ignored. SIGINT and SIGTERM are blocked from
before the judge starts to where the kill can run (_start), and the judge
itself starts with the signal mask from before.
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import signal

# bandit B404 -- running the shipped judge as a separate process is what smoke
# does with it: it scores the files as the harness would.
import subprocess  # nosec B404
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from rubrica.artifacts import NOT_JSON_ERRORS
from rubrica.refs import finite_number

JUDGE = "rubrica_judge.py"
# The judge's whole environment. Under -I Python reads no PYTHON* variable, so
# none is set here: -B is what keeps the judge from writing bytecode.
JUDGE_ENV = {"PATH": "/usr/bin:/bin"}
# How much of the judge's last line on stderr a Failure keeps.
_TAIL = 200
# The signals that stop smoke: blocked while the judge is started.
_STOPS = (signal.SIGINT, signal.SIGTERM)


class Failure(NamedTuple):
    """Why a judge process gave no items.

    `kind` is "timeout" (killed at the timeout), "exit" (a non-zero exit, with
    `code`) or "result" (no result that can be used). `detail` is, for an
    "exit", the judge's last line on stderr (_tail), or "" when it wrote none;
    for a "result", why the result cannot be used; for a "timeout", "".
    `timeout` is the one the judge ran under, in seconds.
    """

    kind: str
    code: int | None
    detail: str
    timeout: float


class Unreadable(Exception):
    """A judge's result that cannot be used. The message says why."""


def run_judge(
    judge_dir: Path,
    items: list[dict],
    *,
    timeout: float,
    prefix: str,
    breakdown: bool = False,
    noun: str = "probes",
) -> list[dict] | Failure:
    """-> the judge's items for `items`, in their order (read_items), or the Failure.

    `judge_dir` holds rubrica_judge.py, and each of `items` is `{"name",
    "outputs"}`, as its REQUEST_SHAPE says. The request and the result are files
    in a temporary folder whose name starts with `prefix`. It is the judge's
    working folder, and it is removed after. `breakdown` and `noun` are
    read_items'.
    """
    with tempfile.TemporaryDirectory(prefix=prefix) as folder:
        request, result = Path(folder) / "request.json", Path(folder) / "result.json"
        request.write_text(json.dumps({"items": items}), encoding="utf-8")
        argv = [
            sys.executable,
            "-I",
            "-B",
            str(judge_dir / JUDGE),
            "--replay",
            str(request),
            "--out",
            str(result),
        ]
        code, stderr = _run(argv, Path(folder), timeout)
        if code is None:
            return Failure("timeout", None, "", timeout)
        if code != 0:
            return Failure("exit", code, _tail(stderr), timeout)
        try:
            names = [item["name"] for item in items]
            return read_items(result, names, breakdown=breakdown, noun=noun)
        except Unreadable as exc:
            return Failure("result", None, str(exc), timeout)


def failure_message(failure: Failure, unjudged: str) -> str:
    """-> the text of `failure`, where `unjudged` says what was not judged.

    The replay's `unjudged` is "so no probe of {sid} was judged", and the
    trials' "so no trial of {sid} was judged".
    """
    if failure.kind == "timeout":
        return f"the shipped judge did not finish within {failure.timeout} s, {unjudged}"
    if failure.kind == "exit":
        tail = f": {failure.detail}" if failure.detail else ""
        return f"the shipped judge exited {failure.code}, {unjudged}{tail}"
    return f"the shipped judge wrote no readable result, {unjudged}: {failure.detail}"


def read_items(
    path: Path, names: list[str], *, breakdown: bool, noun: str = "probes"
) -> list[dict]:
    """-> the items of the judge's result at `path`, or Unreadable(why it cannot be used).

    The result must list one item for each of `names`, in order, each with a
    non-empty error or a finite score, as rubrica_judge.py's REQUEST_SHAPE says.
    An item with an error is one the judge raised for, and it comes back as
    `{"name", "error"}`. Any other comes back as the judge wrote it, without an
    `error` key, so an item has an `error` exactly when the judge raised for it.
    With `breakdown`, each scored item must also have a well-formed `breakdown`
    (_breakdown_ok). Without it, a breakdown is not read. `noun` names what the
    items stand for in the text of an Unreadable: the replay's are probes, and
    the trials' are trials.
    """
    if not path.is_file():
        raise Unreadable("it wrote no result file")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, *NOT_JSON_ERRORS) as exc:
        raise Unreadable("it does not parse as JSON") from exc
    items = result.get("items") if isinstance(result, dict) else None
    if not (
        isinstance(items, list)
        and all(isinstance(item, dict) for item in items)
        and [item.get("name") for item in items] == names
    ):
        raise Unreadable(f"its items are not the {noun} of the request, in order")
    read: list[dict] = []
    for item in items:
        name, error = item["name"], item.get("error")
        if isinstance(error, str) and error:
            read.append({"name": name, "error": error})
        elif not finite_number(item.get("score")):
            raise Unreadable(f"it gives {name} neither a score nor an error")
        elif breakdown and not _breakdown_ok(item.get("breakdown")):
            raise Unreadable(f"it gives {name} no well-formed breakdown")
        else:
            read.append({key: value for key, value in item.items() if key != "error"})
    return read


def _breakdown_ok(breakdown: object) -> bool:
    """Whether `breakdown` has the shape verify_artifacts.score_graph gives with breakdown=True.

    Exactly the keys complete (a bool), incomplete (a list of strings),
    penalties and assertions. Each penalty has a string rule, a list of string
    records, a finite amount and a list of string messages. Each assertion has
    a string id, a polarity of "required" or "forbidden" and a bool held. An
    assertion's weight, rationale, detail and selected are not checked.
    """
    if not isinstance(breakdown, dict) or breakdown.keys() != {
        "complete",
        "incomplete",
        "penalties",
        "assertions",
    }:
        return False
    penalties, assertions = breakdown["penalties"], breakdown["assertions"]
    return (
        isinstance(breakdown["complete"], bool)
        and _strings(breakdown["incomplete"])
        and isinstance(penalties, list)
        and all(_penalty_ok(penalty) for penalty in penalties)
        and isinstance(assertions, list)
        and all(_assertion_ok(assertion) for assertion in assertions)
    )


def _penalty_ok(penalty: object) -> bool:
    return (
        isinstance(penalty, dict)
        and isinstance(penalty.get("rule"), str)
        and _strings(penalty.get("records"))
        and finite_number(penalty.get("amount"))
        and _strings(penalty.get("messages"))
    )


def _assertion_ok(assertion: object) -> bool:
    # A tuple, not a set: a polarity that is a list must compare, not raise.
    return (
        isinstance(assertion, dict)
        and isinstance(assertion.get("id"), str)
        and assertion.get("polarity") in ("required", "forbidden")
        and isinstance(assertion.get("held"), bool)
    )


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(entry, str) for entry in value)


def _run(argv: list[str], cwd: Path, timeout: float) -> tuple[int | None, str]:
    """-> (the exit code, stderr) of one judge process, or (None, "") when it was killed.

    The process starts a session of its own (_start). At the timeout the whole
    session's process group is killed, so a process the judge started (a
    pack's parser can start one) goes with it, and the judge is waited for, so
    none is left. When the judge ends by itself, the group is killed as well,
    for a process it started with its stdio closed, which would run on. Any
    other exception while the judge runs, a Ctrl-C or a SIGTERM made one by
    Terminate, kills the group the same way and is then raised again: no
    signal sent to smoke reaches the judge, and Popen's own exit would wait for
    it forever. stdout is read and dropped: the pack's parser may print, and the
    judge does not redirect it.
    """
    terminate = Terminate()
    with _sigterm_handler(terminate):
        child, before = _start(argv, cwd)
        with child:
            try:
                # The mask from before. A Ctrl-C or a SIGTERM that came while
                # the judge started is raised here, where the kill can run.
                signal.pthread_sigmask(signal.SIG_SETMASK, before)
                terminate.arm()
                _, stderr = child.communicate(timeout=timeout)
            except BaseException as exc:
                # Disarmed first, so a SIGTERM cannot come between the exception
                # and the kill: it is kept, and raised after the kill.
                terminate.armed = False
                _kill_group(child)
                child.wait()
                if not isinstance(exc, subprocess.TimeoutExpired):
                    raise
                code, text = None, ""
            else:
                # Disarmed here too: signal.signal runs a pending handler before
                # it puts the one from before back, so an armed one would raise
                # out of it and stay installed. The SIGTERM is kept, and raised
                # below.
                terminate.armed = False
                # The judge has ended. A process it started may still run.
                _kill_group(child)
                code, text = child.returncode, stderr.decode("utf-8", errors="replace")
    # A SIGTERM that came while the kill ran, or as the judge ended, ends smoke
    # now, with the judge gone and the handler from before back in place.
    terminate.raise_if_received()
    return code, text


def _start(argv: list[str], cwd: Path) -> tuple[subprocess.Popen, set[signal.Signals]]:
    """-> (the judge's process, the signal mask from before), with SIGINT and SIGTERM blocked.

    They stay blocked until _run's try puts the mask back, so neither can stop
    smoke after the fork and before the kill can run. Should the start fail,
    the mask is put back here. The mask is read first, apart: a signal that is
    pending when the block is made raises out of that call, and the mask from
    before would be lost. A mask is the calling thread's, and a child inherits
    it, so the judge sets the mask from before itself, between the fork and
    the exec: it does not start with the two blocked. In a process with other
    threads, a signal for the process can still go to one that does not block
    it; the rubrica CLI has one thread.
    """
    before = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    try:
        signal.pthread_sigmask(signal.SIG_BLOCK, _STOPS)
        # bandit B603 -- argv is a list, never a shell string: this interpreter, the
        # dataset's own judge and two paths this module made.
        child = subprocess.Popen(  # nosec B603
            argv,
            cwd=cwd,
            env=dict(JUDGE_ENV),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            preexec_fn=functools.partial(signal.pthread_sigmask, signal.SIG_SETMASK, before),
        )
    except BaseException:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)
        raise
    return child, before


def _kill_group(child: subprocess.Popen) -> None:
    """Kill the judge's process group, which holds every process it started.

    A group that is gone is a ProcessLookupError. macOS gives PermissionError
    (EPERM) for a group whose processes have all ended and are not yet reaped,
    so that group is gone too: a cancel then still ends with 143, not with a
    PermissionError.
    """
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(child.pid, signal.SIGKILL)


class Terminate:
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
def _sigterm_handler(handler: Terminate) -> Iterator[None]:
    """`handler` for SIGTERM inside the block, and the handler from before after it.

    Only in the main thread, where Python runs signal handlers: elsewhere
    signal.signal raises ValueError, so nothing is installed and the default is
    kept. Not when SIGTERM is ignored (SIG_IGN), as a caller sets it that must
    not be ended by one: it stays ignored. A handler from before that Python
    did not install (getsignal gives None) cannot be put back, so the default
    is put back for it.
    """
    if (
        threading.current_thread() is not threading.main_thread()
        or signal.getsignal(signal.SIGTERM) == signal.SIG_IGN
    ):
        yield
        return
    previous = signal.signal(signal.SIGTERM, handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_DFL if previous is None else previous)


def _tail(stderr: str) -> str:
    """-> the judge's last non-blank line on stderr, cut to _TAIL characters, or ""."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1][:_TAIL] if lines else ""
