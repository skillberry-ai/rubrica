#!/usr/bin/env python3
"""The agent-eval-harness judge for a task over the files an agent writes ("rubrica-artifact/v1").

A dataset ships this file in its judge/ folder, beside three others:
verify_artifacts.py, and the target pack's parse_output.py and target.json. The
harness imports it as a module judge, with the folder on PYTHONPATH, and calls
judge(outputs=record) once per case, perhaps from several threads at once.

Standard library only, like verify_artifacts.py, and it never imports rubrica.
The pack's parser may import what the pack needs, so the judge runs where that
is installed.

judge() scores the files the way Rubrica's calibrate scores them: the pack's
parse reads the files into a record graph, and verify_artifacts.py scores the
graph against the case's task. It returns (score, rationale), the pair the
harness reads.

Bad output from the agent is a score. A judge that cannot work raises
JudgeError, and no other exception leaves judge(): the harness counts an
exception with a message as an errored case, but leaves one with an empty
message out of every count, so the case would vanish from the results. So each
JudgeError names what failed, and its message is never empty.

The replay scores many outputs in one process, for Rubrica's smoke stage:

    python rubrica_judge.py --replay REQUEST.json --out RESULT.json

REQUEST is {"items": [{"name": str, "outputs": dict}]}. RESULT is {"items":
[...]}, in request order: {"name", "score", "rationale", "breakdown"} for an
item that was scored, and {"name", "error"} for one judge() would raise
JudgeError on. The score and the rationale are judge()'s pair, and the
breakdown is where the score came from (_verdict). An item's outputs are
scored as judge() scores them, so outputs that are not a dict are that item's
error, and an item that cannot be scored does not stop the others. Exit 0 when
RESULT is written; 2, with one line on stderr, for a request that cannot be
read or a RESULT that cannot be written.
"""

import argparse
import importlib.util
import json
import sys
import threading
import traceback
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
VERIFIER = FOLDER / "verify_artifacts.py"
PARSER = FOLDER / "parse_output.py"
TARGET = FOLDER / "target.json"
# The names the two siblings load under, which no module of the harness or the
# pack can have, as "verify_artifacts" or "parse_output" could.
VERIFIER_NAME = "rubrica_judge_verify"
PARSER_NAME = "rubrica_judge_parse"
VERIFIER_FUNCTIONS = ("check", "score_graph", "rationale")
# The harness adds an entry under this prefix for each file the agent changed
# outside the declared output folders. Only the declared outputs are scored.
MODIFIED = "_modified/"
NO_CONTRACT = "rubrica judge: the case's annotations.yaml has no rubrica contract"
REQUEST_SHAPE = '{"items": [{"name": str, "outputs": dict}]}'


class JudgeError(RuntimeError):
    """The judge cannot score this case. The message says why, and is never empty."""


def judge(outputs: dict | None = None, **arguments) -> tuple[float, str]:
    """-> (score, rationale) for one case. Any other keyword argument is ignored.

    The judge folder loads first, so a folder that cannot work raises on every
    case, even one that would score 0.
    """
    score, why, _ = _verdict(outputs, **arguments)
    return score, why


def _verdict(outputs, **arguments):
    """-> (score, rationale, breakdown) for one case, as judge() scores it.

    The breakdown is verify_artifacts.score_graph's, with breakdown=True. A
    declared file that is not text scores 0 before anything is parsed, so its
    breakdown is incomplete for that one reason, and judges no assertion.
    """
    verifier, parse, target = _siblings()
    if not isinstance(outputs, dict):
        raise JudgeError(f"rubrica judge: outputs must be a dict, not {type(outputs).__name__}")
    if outputs.get("annotations_error") is not None:
        raise JudgeError(
            "rubrica judge: the case's annotations.yaml could not be read: "
            f"{outputs['annotations_error']}"
        )
    task, seed = _contract(outputs.get("annotations"))
    files = _declared(outputs.get("files"))
    for path, text in files.items():
        if not isinstance(text, str):
            # The harness's marker for a file that is not text.
            why = f"{path} is not a text file, so the output cannot be read"
            breakdown = {"complete": False, "incomplete": [why], "penalties": [], "assertions": []}
            return 0.0, why, breakdown
    graph = _call("the pack's parse", parse, files, seed)
    problems = _call("verify_artifacts.check", verifier.check, graph, target, task)
    if problems:
        more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        raise JudgeError(f"rubrica judge: the verifier cannot score this case: {problems[0]}{more}")
    verdict = _call(
        "verify_artifacts.score_graph", verifier.score_graph, graph, target, task, breakdown=True
    )
    why = _call("verify_artifacts.rationale", verifier.rationale, verdict)
    return verdict["score"], why, verdict["breakdown"]


def _contract(annotations):
    """-> (task, seed), from the case's annotations under the key "rubrica"."""
    rubrica = annotations.get("rubrica") if isinstance(annotations, dict) else None
    if not (
        isinstance(rubrica, dict)
        and isinstance(rubrica.get("task"), dict)
        and isinstance(rubrica.get("seed"), dict)
    ):
        raise JudgeError(NO_CONTRACT)
    return rubrica["task"], rubrica["seed"]


def _declared(files):
    """-> {path: text} for the declared outputs: `files` without its _modified/ entries.

    No files at all is an agent that wrote nothing, which is scored, as
    calibrate's empty probe is: parse({}).
    """
    if files is None:
        return {}
    if not isinstance(files, dict):
        raise JudgeError(f"rubrica judge: outputs files must be a dict, not {type(files).__name__}")
    declared = {}
    for path, text in files.items():
        if not isinstance(path, str):
            raise JudgeError(
                f"rubrica judge: outputs files has a path that is not a string: {path!r}"
            )
        if not path.startswith(MODIFIED):
            declared[path] = text
    return declared


def _call(what, function, *args, **keywords):
    """-> function(*args, **keywords). What it raises, KeyboardInterrupt aside, is a JudgeError.

    The JudgeError names `what` and the exception (_described). Every
    BaseException is caught, not only an Exception, as Rubrica's calibrate
    guards each pack call: a pack that calls sys.exit() must not end the
    harness's process or the replay. KeyboardInterrupt goes through, so Ctrl-C
    still stops the run.
    """
    try:
        return function(*args, **keywords)
    except KeyboardInterrupt:
        raise
    except BaseException as exc:
        raise JudgeError(f"rubrica judge: {what} raised {_described(exc)}") from exc


def _described(exc):
    """-> "{type name}: {message}" for `exc`, or the type's name alone when the message raises.

    The type's name keeps the text non-empty when the exception's own message
    is empty, as KeyError() and AssertionError() are. A pack's exception can
    have a __str__ that raises, and what it raises, KeyboardInterrupt aside,
    must not leave judge(): the text is then the type's name alone.
    """
    try:
        return f"{type(exc).__name__}: {exc}"
    except KeyboardInterrupt:
        raise
    except BaseException:
        return type(exc).__name__


_lock = threading.Lock()
_loaded = None


def _siblings():
    """-> (the verifier module, the pack's parse, the target), loaded once per process.

    Behind a lock, because the harness judges cases on several threads. A load
    that fails caches nothing, so each later call loads the folder again.
    """
    global _loaded
    with _lock:
        if _loaded is None:
            _loaded = _load_siblings()
        return _loaded


def _load_siblings():
    try:
        verifier = _load(VERIFIER_NAME, VERIFIER)
        for name in VERIFIER_FUNCTIONS:
            _function(verifier, VERIFIER, name)
        parse = _function(_load(PARSER_NAME, PARSER), PARSER, "parse")
        target = _call(f"loading {TARGET}", _read_json, TARGET)
    except BaseException:
        # No module of a load that failed is left for anything to find.
        sys.modules.pop(VERIFIER_NAME, None)
        sys.modules.pop(PARSER_NAME, None)
        raise
    return verifier, parse, target


def _load(name, path):
    return _call(f"loading {path}", _import, name, path)


def _import(name, path):
    """-> the module at `path`, run under `name` and registered in sys.modules.

    Registered, as importlib's own recipe for a source file does, so code that
    looks its module up by name (dataclasses does) finds it. Compiled from the
    file's bytes rather than run by importlib's loader, so no bytecode cache of
    a sibling is read or written: an edited sibling runs as edited. The judge
    folder gets no __pycache__ only when this file runs as __main__, as the
    replay runs it: the harness imports this file as a module, and that import
    writes this file's own bytecode there unless Python is told not to.
    dont_inherit keeps this file's compiler flags out of it.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    code = compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
    # bandit B102 -- running the shipped verifier and the pack's parser is this file's job.
    exec(code, module.__dict__)  # nosec B102
    return module


def _function(module, path, name):
    # Under _call: getattr's default stands in for an AttributeError only, and a
    # module __getattr__ can raise anything else.
    function = _call(f"looking up {name}() in {path}", getattr, module, name, None)
    if not callable(function):
        raise JudgeError(f"rubrica judge: {path} defines no function {name}()")
    return function


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="rubrica_judge.py",
        description="Score each output of a replay request with judge(), in one process.",
    )
    parser.add_argument("--replay", required=True, metavar="REQUEST.json", help=REQUEST_SHAPE)
    parser.add_argument(
        "--out", required=True, metavar="RESULT.json", help="the results, in request order"
    )
    args = parser.parse_args(argv)
    # The safety net, as in verify_artifacts.py: anything unforeseen exits 2 with
    # its traceback, never 1 with an empty stdout.
    try:
        return _replay(Path(args.replay), Path(args.out))
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        return _refuse(f"internal error: {type(exc).__name__}: {exc}")


def _replay(request, out):
    items, problem = _read_request(request)
    if problem is not None:
        return _refuse(problem)
    results = [_replay_item(item) for item in items]
    try:
        out.write_text(json.dumps({"items": results}, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        return _refuse(f"could not write {out}: {exc}")
    return 0


def _read_request(path):
    """-> (items, None), or (None, the problem) for a request that cannot be read."""
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        return None, f"the request {path} cannot be read: {exc}"
    items = request.get("items") if isinstance(request, dict) else None
    if not (
        isinstance(items, list)
        and all(isinstance(item, dict) and isinstance(item.get("name"), str) for item in items)
    ):
        return None, f"the request {path} is not {REQUEST_SHAPE}"
    return items, None


def _replay_item(item):
    try:
        score, why, breakdown = _verdict(item.get("outputs"))
    except JudgeError as exc:
        return {"name": item["name"], "error": str(exc)}
    return {"name": item["name"], "score": score, "rationale": why, "breakdown": breakdown}


def _refuse(problem):
    """Print the problem as one line on stderr. -> 2."""
    print(f"rubrica_judge.py: {problem}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
