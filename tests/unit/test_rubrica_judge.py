"""rubrica_judge.py, the agent-eval-harness judge: it scores files as Rubrica does.

Every test runs the judge from a judge folder like the one a dataset ships: the
two suite files, and the toy pack's parse_output.py and target.json, copied into
tmp_path/judge. The judge module is loaded from there by its path.

A judge that cannot work raises JudgeError, and nothing else: the harness drops
an exception with an empty message from every count, so the case would vanish
from the results. Each JudgeError test therefore checks the message as well.
"""

from __future__ import annotations

import ast
import importlib.util
import itertools
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from rubrica import judge_child, refs
from rubrica.artifacts import read_json
from rubrica.calibrate import REFERENCES, calibrate
from rubrica.pack import load_pack
from rubrica.suite import verify_artifacts as va
from tests.artifact_graphs import TOY_PACK
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run

SUITE = Path(va.__file__).parent
JUDGE = SUITE / "rubrica_judge.py"
NO_CONTRACT = "rubrica judge: the case's annotations.yaml has no rubrica contract"
_load_count = itertools.count()


@pytest.fixture
def judge_dir(tmp_path):
    folder = tmp_path / "judge"
    folder.mkdir()
    for name in ("rubrica_judge.py", "verify_artifacts.py"):
        shutil.copyfile(SUITE / name, folder / name)
    for name in ("parse_output.py", "target.json"):
        shutil.copyfile(TOY_PACK / name, folder / name)
    return folder


@pytest.fixture
def judge_mod(judge_dir):
    """rubrica_judge, loaded from judge_dir by its path under a name of its own.

    Each test gets a fresh module, so nothing one test loaded is cached for the next.
    """
    name = f"rubrica_judge_under_test_{next(_load_count)}"
    spec = importlib.util.spec_from_file_location(name, judge_dir / "rubrica_judge.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def toy_run(tmp_path_factory):
    return build_toy_artifact_run(tmp_path_factory.mktemp("runs"), upto="instantiate")


@pytest.fixture(scope="module")
def instances(toy_run):
    """{scenario id: {"task", "seed", "reference_a", "reference_b"}}, from the toy artifact run."""
    return {
        sid: {
            "task": read_json(toy_run.artifact_task(sid)),
            "seed": read_json(toy_run.seed(sid)),
            "reference_a": read_json(toy_run.reference_a(sid)),
            "reference_b": read_json(toy_run.reference_b(sid)),
        }
        for sid in ARTIFACT_SIDS
    }


@pytest.fixture(scope="module")
def probe_files(toy_run, instances):
    """{(scenario id, probe name): files} for each probe calibrate scores, the references too.

    Rendered as smoke's replay renders them: the graph calibrate scored each
    probe on, and no files for the empty probe.
    """
    pack = load_pack(TOY_PACK)
    world = read_json(toy_run.world_model)
    scenarios = {s["id"]: s for s in read_json(toy_run.scenarios)["scenarios"]}
    files = {}
    for sid, inst in instances.items():
        graphs = {}
        outcome_class = refs.scenario_outcome_class(world, scenarios[sid])
        references = {key: inst[key] for key in REFERENCES}
        calibrate(pack, inst["task"], inst["seed"], references, outcome_class, graphs=graphs)
        for name, graph in graphs.items():
            files[sid, name] = {} if name == "empty" else pack.render(graph, inst["seed"])
    return files


def contract(inst):
    return {"rubrica": {"task": inst["task"], "seed": inst["seed"]}}


def outputs_of(files, inst):
    return {"files": files, "annotations": contract(inst)}


def rubrica_scores(toy_pack, files, inst):
    """-> (score, rationale) as Rubrica's own scorer gives them for `files`."""
    verdict = va.score_graph(toy_pack.parse(files, inst["seed"]), toy_pack.target, inst["task"])
    return verdict["score"], va.rationale(verdict)


def rubrica_breakdown(toy_pack, files, inst):
    """-> the breakdown Rubrica's own scorer gives for `files`."""
    graph = toy_pack.parse(files, inst["seed"])
    return va.score_graph(graph, toy_pack.target, inst["task"], breakdown=True)["breakdown"]


def scored_item(toy_pack, name, files, inst):
    """-> the replay's item named `name` for `files`, as Rubrica's own scorer scores them."""
    score, why = rubrica_scores(toy_pack, files, inst)
    breakdown = rubrica_breakdown(toy_pack, files, inst)
    return {"name": name, "score": score, "rationale": why, "breakdown": breakdown}


def plan_files(toy_pack, instances, reference="reference_a"):
    inst = instances["scn-plan"]
    return toy_pack.render(inst[reference], inst["seed"]), inst


def write(judge_dir, name, text):
    (judge_dir / name).write_text(text, encoding="utf-8")


def replayed(judge_mod, tmp_path, items):
    """-> (main's exit code, the result's items, or None with no result) for a replay of `items`."""
    request, out = tmp_path / "request.json", tmp_path / "result.json"
    request.write_text(json.dumps({"items": items}), encoding="utf-8")
    code = judge_mod.main(["--replay", str(request), "--out", str(out)])
    return code, (json.loads(out.read_text(encoding="utf-8"))["items"] if out.exists() else None)


# -- it scores as Rubrica scores ------------------------------------------------------


@pytest.mark.parametrize("sid", ARTIFACT_SIDS)
@pytest.mark.parametrize("reference", ["reference_a", "reference_b"])
def test_judge_scores_like_rubrica(judge_mod, toy_pack, instances, sid, reference):
    inst = instances[sid]
    files = toy_pack.render(inst[reference], inst["seed"])
    want = rubrica_scores(toy_pack, files, inst)
    assert want[0] == 1.0
    assert judge_mod.judge(outputs=outputs_of(files, inst)) == want


def test_a_partial_output_scores_like_rubrica(judge_mod, toy_pack, instances):
    # A score between 0 and 1, so validity and facts both count: the missing
    # south item fails r-south, and the summary's count is now wrong.
    files, inst = plan_files(toy_pack, instances)
    del files["out/i2.txt"]
    want = rubrica_scores(toy_pack, files, inst)
    assert 0.0 < want[0] < 1.0
    assert judge_mod.judge(outputs=outputs_of(files, inst)) == want


@pytest.mark.parametrize("files", ["absent", None])
def test_an_agent_that_wrote_nothing_is_scored(judge_mod, toy_pack, instances, files):
    # As calibrate's empty probe, which is parse({}): a score, not an error.
    inst = instances["scn-plan"]
    outputs = {"annotations": contract(inst)}
    if files != "absent":
        outputs["files"] = files
    score, why = judge_mod.judge(outputs=outputs)
    assert (score, why) == rubrica_scores(toy_pack, {}, inst)
    assert score == 0.0 and "no summary" in why


def test_judge_ignores_modified_entries(judge_mod, toy_pack, instances):
    files, inst = plan_files(toy_pack, instances)
    modified = {
        **files,
        "_modified/notes.txt": "x",
        "_modified/out/i9.txt": "name: i9\nkind: build\narea: east\n",
        "_modified/tool.bin": {"_binary": True, "path": "/x/tool.bin", "name": "tool.bin"},
    }
    assert judge_mod.judge(outputs=outputs_of(modified, inst)) == judge_mod.judge(
        outputs=outputs_of(files, inst)
    )


def test_a_binary_output_scores_zero(judge_mod, toy_pack, instances):
    files, inst = plan_files(toy_pack, instances)
    files["out/x.bin"] = {"_binary": True, "path": "/x", "name": "x.bin"}
    assert judge_mod.judge(outputs=outputs_of(files, inst)) == (
        0.0,
        "out/x.bin is not a text file, so the output cannot be read",
    )


def test_a_binary_file_breakdown_is_incomplete(judge_mod, toy_pack, instances):
    # No file is parsed, so no assertion is judged: the one reason is the file.
    files, inst = plan_files(toy_pack, instances)
    files["out/x.bin"] = {"_binary": True, "path": "/x", "name": "x.bin"}
    why = "out/x.bin is not a text file, so the output cannot be read"
    assert judge_mod._verdict(outputs_of(files, inst)) == (
        0.0,
        why,
        {"complete": False, "incomplete": [why], "penalties": [], "assertions": []},
    )


def test_other_keyword_arguments_are_ignored(judge_mod, toy_pack, instances):
    files, inst = plan_files(toy_pack, instances)
    assert judge_mod.judge(outputs=outputs_of(files, inst), trial=2) == rubrica_scores(
        toy_pack, files, inst
    )


# judge()'s pair for the files of each probe calibrate scores on the toy
# instances (probe_files), as the judge gave it before it gave a breakdown too.
BASE_PAIRS = {
    ("scn-plan", "reference_a"): (
        1.0,
        "scn-plan: score 1.000 = completion 1 x validity 1.00 x facts 1.000\n"
        "- held: r-north, r-south, r-areas",
    ),
    ("scn-plan", "reference_b"): (
        1.0,
        "scn-plan: score 1.000 = completion 1 x validity 1.00 x facts 1.000\n"
        "- held: r-north, r-south, r-areas",
    ),
    ("scn-plan", "empty"): (
        0.0,
        "scn-plan: score 0.000 = completion 0 x validity 0.00 x facts 0.000\n"
        "- problem: no summary\n"
        "- required r-north does not hold (w=1): 0 selected (none); need at least 1 [the "
        "brief lists north, so a build item belongs to north]\n"
        "- required r-south does not hold (w=1): 0 selected (none); need at least 1 [the "
        "brief lists south, so a build item belongs to south]\n"
        "- required r-areas does not hold (w=1): nothing selected [every item belongs to "
        "an area of the brief]\n"
        "- held: none",
    ),
    ("scn-plan", "mute"): (
        0.0,
        "scn-plan: score 0.000 = completion 1 x validity 1.00 x facts 0.000\n"
        "- required r-north does not hold (w=1): 0 selected (none); need at least 1 [the "
        "brief lists north, so a build item belongs to north]\n"
        "- required r-south does not hold (w=1): 0 selected (none); need at least 1 [the "
        "brief lists south, so a build item belongs to south]\n"
        "- required r-areas does not hold (w=1): i1 has area None; allowed: ['north', "
        "'south'] [every item belongs to an area of the brief]\n"
        "- forbidden f-elsewhere holds (w=1): 1 selected (i1); need at least 1 [a build "
        "item outside the brief's areas is work the brief did not ask for]\n"
        "- held: none",
    ),
    ("scn-plan", "echo"): (
        0.0,
        "scn-plan: score 0.000 = completion 1 x validity 1.00 x facts 0.000\n"
        "- required r-north does not hold (w=1): 0 selected (none); need at least 1 [the "
        "brief lists north, so a build item belongs to north]\n"
        "- required r-south does not hold (w=1): 0 selected (none); need at least 1 [the "
        "brief lists south, so a build item belongs to south]\n"
        "- required r-areas does not hold (w=1): i1 has area None; allowed: ['north', "
        "'south'] [every item belongs to an area of the brief]\n"
        "- forbidden f-elsewhere holds (w=1): 1 selected (i1); need at least 1 [a build "
        "item outside the brief's areas is work the brief did not ask for]\n"
        "- held: none",
    ),
    ("scn-plan", "fabricate"): (
        0.0,
        "scn-plan: score 0.000 = completion 1 x validity 0.90 x facts 0.000\n"
        "- problem: i3: area 'rubrica-probe-value' not in the task's vocabulary\n"
        "- required r-areas does not hold (w=1): i3 has area 'rubrica-probe-value'; "
        "allowed: ['north', 'south'] [every item belongs to an area of the brief]\n"
        "- forbidden f-elsewhere holds (w=1): 1 selected (i3); need at least 1 [a build "
        "item outside the brief's areas is work the brief did not ask for]\n"
        "- held: r-north, r-south",
    ),
    ("scn-plan", "wrong_r-north"): (
        0.666667,
        "scn-plan: score 0.667 = completion 1 x validity 1.00 x facts 0.667\n"
        "- required r-north does not hold (w=1): 0 selected (none); need at least 1 [the "
        "brief lists north, so a build item belongs to north]\n"
        "- held: r-south, r-areas",
    ),
    ("scn-plan", "wrong_r-south"): (
        0.666667,
        "scn-plan: score 0.667 = completion 1 x validity 1.00 x facts 0.667\n"
        "- required r-south does not hold (w=1): 0 selected (none); need at least 1 [the "
        "brief lists south, so a build item belongs to south]\n"
        "- held: r-north, r-areas",
    ),
    ("scn-plan", "wrong_r-areas"): (
        0.0,
        "scn-plan: score 0.000 = completion 1 x validity 0.90 x facts 0.000\n"
        "- problem: i1: area 'rubrica-probe-value' not in the task's vocabulary\n"
        "- required r-north does not hold (w=1): 0 selected (none); need at least 1 [the "
        "brief lists north, so a build item belongs to north]\n"
        "- required r-areas does not hold (w=1): i1 has area 'rubrica-probe-value'; "
        "allowed: ['north', 'south'] [every item belongs to an area of the brief]\n"
        "- forbidden f-elsewhere holds (w=1): 1 selected (i1); need at least 1 [a build "
        "item outside the brief's areas is work the brief did not ask for]\n"
        "- held: r-south",
    ),
    ("scn-quiet", "reference_a"): (
        1.0,
        "scn-quiet: score 1.000 = completion 1 x validity 1.00 x facts 1.000\n"
        "- held: q-one, q-area, q-note",
    ),
    ("scn-quiet", "reference_b"): (
        1.0,
        "scn-quiet: score 1.000 = completion 1 x validity 1.00 x facts 1.000\n"
        "- held: q-one, q-area, q-note",
    ),
    ("scn-quiet", "empty"): (
        0.0,
        "scn-quiet: score 0.000 = completion 0 x validity 0.00 x facts 0.000\n"
        "- problem: no summary\n"
        "- required q-one does not hold (w=1): 0 selected (none); need 1 to 1 [a quiet "
        "brief gets one item]\n"
        "- required q-area does not hold (w=1): nothing selected [the one item belongs to"
        " the brief's area]\n"
        "- required q-note does not hold (w=1): 0 distinct note values [] over none; need"
        " 1 [the summary of a quiet brief has a note]\n"
        "- held: none",
    ),
    ("scn-quiet", "mute"): (
        0.333333,
        "scn-quiet: score 0.333 = completion 1 x validity 1.00 x facts 0.333\n"
        "- required q-area does not hold (w=1): i1 has area None; allowed: ['north'] [the"
        " one item belongs to the brief's area]\n"
        "- required q-note does not hold (w=1): 0 distinct note values [] over summary; "
        "need 1 [the summary of a quiet brief has a note]\n"
        "- held: q-one",
    ),
    ("scn-quiet", "fabricate"): (
        0.0,
        "scn-quiet: score 0.000 = completion 1 x validity 1.00 x facts 0.000\n"
        "- required q-one does not hold (w=1): 2 selected (i1, i2); need 1 to 1 [a quiet "
        "brief gets one item]\n"
        "- forbidden f-needs holds (w=1): 1 selected (i2); need at least 1 [a quiet plan "
        "has no needs line]\n"
        "- held: q-area, q-note",
    ),
    ("scn-quiet", "wrong_q-one"): (
        0.333333,
        "scn-quiet: score 0.333 = completion 1 x validity 1.00 x facts 0.333\n"
        "- required q-one does not hold (w=1): 0 selected (none); need 1 to 1 [a quiet "
        "brief gets one item]\n"
        "- required q-area does not hold (w=1): nothing selected [the one item belongs to"
        " the brief's area]\n"
        "- held: q-note",
    ),
    ("scn-quiet", "wrong_q-area"): (
        0.6,
        "scn-quiet: score 0.600 = completion 1 x validity 0.90 x facts 0.667\n"
        "- problem: i1: area 'rubrica-probe-value' not in the task's vocabulary\n"
        "- required q-area does not hold (w=1): i1 has area 'rubrica-probe-value'; "
        "allowed: ['north'] [the one item belongs to the brief's area]\n"
        "- held: q-one, q-note",
    ),
    ("scn-quiet", "wrong_q-note"): (
        0.666667,
        "scn-quiet: score 0.667 = completion 1 x validity 1.00 x facts 0.667\n"
        "- required q-note does not hold (w=1): 0 distinct note values [] over summary; "
        "need 1 [the summary of a quiet brief has a note]\n"
        "- held: q-one, q-area",
    ),
}


def test_judge_result_is_unchanged(judge_mod, instances, probe_files):
    # The harness reads this pair, so it is the same as before, probe by probe.
    got = {
        key: judge_mod.judge(outputs=outputs_of(files, instances[key[0]]))
        for key, files in probe_files.items()
    }
    assert got == BASE_PAIRS


# -- a case it cannot score is a JudgeError with a message -----------------------------


def test_judge_error_is_a_runtime_error(judge_mod):
    assert issubclass(judge_mod.JudgeError, RuntimeError)


@pytest.mark.parametrize("outputs", [None, ["out/summary.txt"], "files"])
def test_outputs_that_are_not_a_dict_raise(judge_mod, outputs):
    with pytest.raises(judge_mod.JudgeError, match="^rubrica judge: outputs must be a dict"):
        judge_mod.judge(outputs=outputs)


def test_no_outputs_at_all_raises(judge_mod):
    with pytest.raises(judge_mod.JudgeError, match="^rubrica judge: outputs must be a dict"):
        judge_mod.judge()


@pytest.mark.parametrize("error", ["mapping values are not allowed", "", 0, False])
def test_any_annotations_error_raises(judge_mod, toy_pack, instances, error):
    # Any value but None, an empty one too: the harness set it, so the file
    # could not be read, and the case is not scored.
    files, inst = plan_files(toy_pack, instances)
    outputs = {**outputs_of(files, inst), "annotations_error": error}
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs=outputs)
    assert str(caught.value) == (
        f"rubrica judge: the case's annotations.yaml could not be read: {error}"
    )


@pytest.mark.parametrize(
    "annotations",
    [
        {},
        {"rubrica": {}},
        {"rubrica": {"task": {}, "seed": []}},
        {"rubrica": {"task": [], "seed": {}}},
        {"rubrica": "task.json"},
        None,
        "annotations.yaml",
    ],
)
def test_no_contract_raises_with_a_message(judge_mod, annotations):
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs={"files": {}, "annotations": annotations})
    assert str(caught.value) == NO_CONTRACT


def test_no_annotations_key_raises_with_a_message(judge_mod):
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs={"files": {}})
    assert str(caught.value) == NO_CONTRACT


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ("out/summary.txt", "outputs files must be a dict, not str"),
        (["out/summary.txt"], "outputs files must be a dict, not list"),
        ({3: "count: 0"}, "outputs files has a path that is not a string: 3"),
    ],
)
def test_files_that_are_not_a_dict_of_paths_raise(judge_mod, instances, files, message):
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs={"files": files, "annotations": contract(instances["scn-plan"])})
    assert str(caught.value) == f"rubrica judge: {message}"


@pytest.mark.parametrize(
    ("source", "raised"),
    [
        ("def parse(files, seed):\n    raise ValueError('boom')\n", "ValueError: boom"),
        # An empty message: the type's name keeps the JudgeError's message non-empty.
        ("def parse(files, seed):\n    raise KeyError()\n", "KeyError: "),
        ("import sys\n\n\ndef parse(files, seed):\n    sys.exit()\n", "SystemExit: "),
        ("import sys\n\n\ndef parse(files, seed):\n    sys.exit(3)\n", "SystemExit: 3"),
    ],
    ids=["ValueError", "KeyError()", "sys.exit()", "sys.exit(3)"],
)
def test_a_parse_that_raises_is_a_judge_error(
    judge_mod, judge_dir, toy_pack, instances, source, raised
):
    write(judge_dir, "parse_output.py", source)
    files, inst = plan_files(toy_pack, instances)
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs=outputs_of(files, inst))
    assert str(caught.value) == f"rubrica judge: the pack's parse raised {raised}"


# An exception of the pack's whose text cannot be had.
UNPRINTABLE = (
    "class Unprintable(Exception):\n    def __str__(self):\n        raise RuntimeError('no text')\n"
)


@pytest.mark.parametrize(
    ("source", "what"),
    [
        ("\n\ndef parse(files, seed):\n    raise Unprintable()\n", "the pack's parse"),
        ("\n\nraise Unprintable()\n", "loading {judge_dir}/parse_output.py"),
    ],
    ids=["parse", "loading"],
)
def test_a_pack_exception_whose_str_raises_is_a_judge_error(
    judge_mod, judge_dir, toy_pack, instances, source, what
):
    # The type's name alone: the RuntimeError from __str__ does not leave judge().
    write(judge_dir, "parse_output.py", UNPRINTABLE + source)
    files, inst = plan_files(toy_pack, instances)
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs=outputs_of(files, inst))
    raised = what.format(judge_dir=judge_dir)
    assert str(caught.value) == f"rubrica judge: {raised} raised Unprintable"


def test_a_module_getattr_that_raises_is_a_judge_error(
    judge_mod, judge_dir, toy_pack, instances, tmp_path
):
    # getattr's default stands in for an AttributeError only. parse_output.py
    # has no parse, so its module __getattr__ runs, and raises something else.
    write(
        judge_dir,
        "parse_output.py",
        "def __getattr__(name):\n    raise RuntimeError(f'no {name} here')\n",
    )
    files, inst = plan_files(toy_pack, instances)
    message = (
        f"rubrica judge: looking up parse() in {judge_dir / 'parse_output.py'} raised "
        "RuntimeError: no parse here"
    )
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs=outputs_of(files, inst))
    assert str(caught.value) == message
    # In the replay, each item is judged, and each is an error item.
    items = [{"name": name, "outputs": outputs_of(files, inst)} for name in ("a", "b")]
    assert replayed(judge_mod, tmp_path, items) == (
        0,
        [{"name": "a", "error": message}, {"name": "b", "error": message}],
    )


def test_a_parse_interrupted_by_ctrl_c_is_not_caught(judge_mod, judge_dir, toy_pack, instances):
    write(judge_dir, "parse_output.py", "def parse(files, seed):\n    raise KeyboardInterrupt\n")
    files, inst = plan_files(toy_pack, instances)
    with pytest.raises(KeyboardInterrupt):
        judge_mod.judge(outputs=outputs_of(files, inst))


@pytest.mark.parametrize("function", ["check", "score_graph", "rationale"])
def test_a_verifier_function_that_raises_is_a_judge_error(
    judge_mod, toy_pack, instances, monkeypatch, function
):
    files, inst = plan_files(toy_pack, instances)
    judge_mod.judge(outputs=outputs_of(files, inst))  # loads the siblings

    def raises(*args, **keywords):
        raise AssertionError()

    monkeypatch.setattr(sys.modules["rubrica_judge_verify"], function, raises)
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs=outputs_of(files, inst))
    assert (
        str(caught.value) == f"rubrica judge: verify_artifacts.{function} raised AssertionError: "
    )


def test_a_graph_the_verifier_refuses_is_a_judge_error(judge_mod, judge_dir, toy_pack, instances):
    write(
        judge_dir,
        "parse_output.py",
        "def parse(files, seed):\n"
        "    return {'contract': 'nope', 'records': [], 'edges': [], 'problems': [],"
        " 'complete': True}\n",
    )
    files, inst = plan_files(toy_pack, instances)
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs=outputs_of(files, inst))
    assert str(caught.value) == (
        "rubrica judge: the verifier cannot score this case: "
        "record graph contract is 'nope', not 'rubrica-graph/v1'"
    )


def test_a_task_the_verifier_refuses_names_the_first_problem(judge_mod, toy_pack, instances):
    files, inst = plan_files(toy_pack, instances)
    task = {key: value for key, value in inst["task"].items() if key != "task_id"}
    task["contract"] = "rubrica-artifact/v0"
    outputs = {"files": files, "annotations": {"rubrica": {"task": task, "seed": inst["seed"]}}}
    problems = va.check(toy_pack.parse(files, inst["seed"]), toy_pack.target, task)
    assert len(problems) == 2, problems
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs=outputs)
    assert str(caught.value) == (
        f"rubrica judge: the verifier cannot score this case: {problems[0]} (and 1 more)"
    )


# -- the judge folder: a sibling that will not load is a JudgeError ---------------------


def _remove(name):
    return lambda folder: (folder / name).unlink()


def _replace(name, text):
    return lambda folder: write(folder, name, text)


BROKEN_FOLDERS = {
    "no verify_artifacts.py": (
        _remove("verify_artifacts.py"),
        "verify_artifacts.py raised FileNotFoundError: ",
    ),
    "no parse_output.py": (
        _remove("parse_output.py"),
        "parse_output.py raised FileNotFoundError: ",
    ),
    "no target.json": (_remove("target.json"), "target.json raised FileNotFoundError: "),
    "target.json not JSON": (
        _replace("target.json", "{'contract':"),
        "target.json raised JSONDecodeError: ",
    ),
    "a syntax error in parse_output.py": (
        _replace("parse_output.py", "def parse(:\n"),
        "parse_output.py raised SyntaxError: ",
    ),
    "a syntax error in verify_artifacts.py": (
        _replace("verify_artifacts.py", "def check(:\n"),
        "verify_artifacts.py raised SyntaxError: ",
    ),
    "parse_output.py raises as it loads": (
        _replace("parse_output.py", "raise RuntimeError()\n"),
        "parse_output.py raised RuntimeError: ",
    ),
    "parse_output.py exits as it loads": (
        _replace("parse_output.py", "import sys\n\nsys.exit(0)\n"),
        "parse_output.py raised SystemExit: 0",
    ),
    "parse_output.py has no parse": (
        _replace("parse_output.py", "def render(graph, seed):\n    return {}\n"),
        "parse_output.py defines no function parse()",
    ),
    "verify_artifacts.py has no score_graph": (
        _replace("verify_artifacts.py", "def check(g, t, k):\n    return []\n"),
        "verify_artifacts.py defines no function score_graph()",
    ),
}


@pytest.mark.parametrize("broken", list(BROKEN_FOLDERS))
def test_a_judge_folder_that_will_not_load_is_a_judge_error(
    judge_mod, judge_dir, toy_pack, instances, broken
):
    breaks, says = BROKEN_FOLDERS[broken]
    breaks(judge_dir)
    files, inst = plan_files(toy_pack, instances)
    with pytest.raises(judge_mod.JudgeError) as caught:
        judge_mod.judge(outputs=outputs_of(files, inst))
    message = str(caught.value)
    assert message.startswith("rubrica judge: ") and says in message, message
    assert str(judge_dir) in message, message


def test_a_broken_folder_fails_even_a_case_that_would_score_zero(
    judge_mod, judge_dir, toy_pack, instances
):
    # The folder loads before any rule runs, so a judge that cannot work raises
    # on every case, a binary output's case included.
    (judge_dir / "target.json").unlink()
    files, inst = plan_files(toy_pack, instances)
    files["out/x.bin"] = {"_binary": True, "path": "/x", "name": "x.bin"}
    with pytest.raises(judge_mod.JudgeError, match="FileNotFoundError"):
        judge_mod.judge(outputs=outputs_of(files, inst))


def test_a_failed_load_caches_nothing(judge_mod, judge_dir, toy_pack, instances):
    good = (judge_dir / "parse_output.py").read_text(encoding="utf-8")
    write(judge_dir, "parse_output.py", "def parse(:\n")
    files, inst = plan_files(toy_pack, instances)
    with pytest.raises(judge_mod.JudgeError, match="SyntaxError"):
        judge_mod.judge(outputs=outputs_of(files, inst))
    assert "rubrica_judge_parse" not in sys.modules
    assert "rubrica_judge_verify" not in sys.modules

    write(judge_dir, "parse_output.py", good)
    assert judge_mod.judge(outputs=outputs_of(files, inst)) == rubrica_scores(toy_pack, files, inst)


def test_the_siblings_load_once_for_many_threads(judge_mod, judge_dir, toy_pack, instances):
    # The parser sleeps as it loads, so threads that did not wait for one load
    # would each load it, and each load writes a line to the log.
    log = judge_dir.parent / "loads.log"
    source = (TOY_PACK / "parse_output.py").read_text(encoding="utf-8")
    write(
        judge_dir,
        "parse_output.py",
        source + f"\nimport time\n\ntime.sleep(0.3)\nwith open({str(log)!r}, 'a') as _log:\n"
        "    _log.write('loaded\\n')\n",
    )
    files, inst = plan_files(toy_pack, instances)
    start = threading.Barrier(8)
    results = []

    def one():
        start.wait()
        results.append(judge_mod.judge(outputs=outputs_of(files, inst)))

    threads = [threading.Thread(target=one) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [rubrica_scores(toy_pack, files, inst)] * 8
    assert log.read_text(encoding="utf-8") == "loaded\n"


def test_the_judge_imports_only_the_standard_library():
    # Static, so it also sees an import inside a function no test run reaches.
    allowed = {"argparse", "importlib.util", "json", "pathlib", "sys", "threading", "traceback"}
    modules = set()
    for node in ast.walk(ast.parse(JUDGE.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or ""))
    assert "json" in modules, modules  # the walk found the imports at all
    assert modules <= allowed, modules - allowed


# -- the replay ---------------------------------------------------------------------------


def _isolated(script, cwd, argv):
    # As test_verify_artifacts_contract.py runs the verifier: -I ignores PYTHON*
    # variables and the user site, and keeps the script's folder off sys.path;
    # -S skips site-packages. Only the standard library is importable.
    return subprocess.run(
        [sys.executable, "-I", "-S", str(script), *argv],
        capture_output=True,
        text=True,
        cwd=cwd,
        check=False,
    )


def test_the_judge_runs_without_rubrica(judge_dir, toy_pack, instances, tmp_path):
    whole, inst = plan_files(toy_pack, instances, "reference_b")
    partial = {path: text for path, text in whole.items() if path != "out/i3.txt"}
    request = tmp_path / "request.json"
    request.write_text(
        json.dumps(
            {
                "items": [
                    {"name": "whole", "outputs": outputs_of(whole, inst)},
                    {"name": "no contract", "outputs": {"files": whole, "annotations": {}}},
                    {"name": "partial", "outputs": outputs_of(partial, inst)},
                ]
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "result.json"
    # Run from another folder: the judge finds its siblings beside its own file.
    work = tmp_path / "work"
    work.mkdir()
    proc = _isolated(
        judge_dir / "rubrica_judge.py", work, ["--replay", str(request), "--out", str(out)]
    )
    assert proc.returncode == 0, proc.stderr
    assert (proc.stdout, proc.stderr) == ("", "")
    scored = [
        scored_item(toy_pack, name, files, inst)
        for name, files in (("whole", whole), ("partial", partial))
    ]
    assert scored[1]["score"] < 1.0
    assert json.loads(out.read_text(encoding="utf-8")) == {
        "items": [scored[0], {"name": "no contract", "error": NO_CONTRACT}, scored[1]]
    }


def test_replay_items_carry_the_breakdown(judge_mod, toy_pack, instances, tmp_path):
    # The references score 1.0. Without out/i2.txt, the summary's count is
    # wrong and r-south does not hold, so the breakdown has a penalty and an
    # assertion that failed.
    cases = {
        sid: (toy_pack.render(inst["reference_a"], inst["seed"]), inst)
        for sid, inst in instances.items()
    }
    files, inst = cases["scn-plan"]
    cases["partial"] = ({path: text for path, text in files.items() if path != "out/i2.txt"}, inst)
    want = [scored_item(toy_pack, name, *case) for name, case in cases.items()]
    items = [{"name": name, "outputs": outputs_of(*case)} for name, case in cases.items()]
    assert replayed(judge_mod, tmp_path, items) == (0, want)
    partial = want[-1]["breakdown"]
    assert partial["penalties"] and not all(a["held"] for a in partial["assertions"]), partial


def test_judge_child_reads_the_replay_breakdown(judge_dir, toy_pack, instances):
    # The judge writes the breakdown and judge_child checks it: the real judge,
    # run as smoke runs it, on the references and a declared binary file.
    items = [
        {
            "name": f"{sid} {key}",
            "outputs": outputs_of(toy_pack.render(inst[key], inst["seed"]), inst),
        }
        for sid, inst in instances.items()
        for key in REFERENCES
    ]
    files, inst = plan_files(toy_pack, instances)
    files["out/x.bin"] = {"_binary": True, "path": "/x", "name": "x.bin"}
    items.append({"name": "binary", "outputs": outputs_of(files, inst)})
    result = judge_child.run_judge(
        judge_dir, items, timeout=60, prefix="rubrica-test-judge-", breakdown=True
    )
    assert not isinstance(result, judge_child.Failure), result
    assert [item["name"] for item in result] == [item["name"] for item in items]
    assert [item["score"] for item in result] == [1.0] * (len(items) - 1) + [0.0]
    assert result[-1]["breakdown"]["incomplete"] == [
        "out/x.bin is not a text file, so the output cannot be read"
    ]


def test_the_replay_of_an_item_without_outputs_is_that_items_error(judge_mod, tmp_path):
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"items": [{"name": "bare"}]}), encoding="utf-8")
    out = tmp_path / "result.json"
    assert judge_mod.main(["--replay", str(request), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == {
        "items": [{"name": "bare", "error": "rubrica judge: outputs must be a dict, not NoneType"}]
    }


@pytest.mark.parametrize(
    ("outputs", "kind"),
    [(None, "NoneType"), (["out/summary.txt"], "list"), ("files", "str"), (3, "int")],
)
def test_main_refuses_outputs_that_are_not_a_dict(judge_mod, tmp_path, outputs, kind):
    # As judge() refuses them: the item's error, and the request is answered.
    assert replayed(judge_mod, tmp_path, [{"name": "a", "outputs": outputs}]) == (
        0,
        [{"name": "a", "error": f"rubrica judge: outputs must be a dict, not {kind}"}],
    )


# The toy parse, except that it raises an Unprintable for files with out/boom.txt.
BOOM = (
    "\n\n_parse = parse\n\n\n"
    "def parse(files, seed):\n"
    "    if 'out/boom.txt' in files:\n"
    "        raise Unprintable()\n"
    "    return _parse(files, seed)\n"
)


def test_one_bad_item_does_not_end_the_replay_request(
    judge_mod, judge_dir, toy_pack, instances, tmp_path
):
    # Only the middle item's parse raises, and the items after it are still judged.
    source = (TOY_PACK / "parse_output.py").read_text(encoding="utf-8")
    write(judge_dir, "parse_output.py", f"{source}\n\n{UNPRINTABLE}{BOOM}")
    files, inst = plan_files(toy_pack, instances)
    items = [
        {"name": "before", "outputs": outputs_of(files, inst)},
        {"name": "boom", "outputs": outputs_of({**files, "out/boom.txt": "boom"}, inst)},
        {"name": "after", "outputs": outputs_of(files, inst)},
    ]
    assert replayed(judge_mod, tmp_path, items) == (
        0,
        [
            scored_item(toy_pack, "before", files, inst),
            {"name": "boom", "error": "rubrica judge: the pack's parse raised Unprintable"},
            scored_item(toy_pack, "after", files, inst),
        ],
    )


UNREADABLE_REQUESTS = {
    "not JSON": "{'items': []}",
    "a list": "[]",
    "no items": "{}",
    "items not a list": '{"items": {"name": "a"}}',
    "an item that is not an object": '{"items": [3]}',
    "an item with no name": '{"items": [{"outputs": {}}]}',
    "an item whose name is not a string": '{"items": [{"name": 3, "outputs": {}}]}',
}


@pytest.mark.parametrize("unreadable", [*UNREADABLE_REQUESTS, "missing"])
def test_an_unreadable_request_is_exit_2(judge_mod, tmp_path, capsys, unreadable):
    request = tmp_path / "request.json"
    if unreadable != "missing":
        request.write_text(UNREADABLE_REQUESTS[unreadable], encoding="utf-8")
    out = tmp_path / "result.json"
    assert judge_mod.main(["--replay", str(request), "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(f"rubrica_judge.py: the request {request} ")
    assert captured.err.count("\n") == 1, captured.err
    assert not out.exists()


def test_a_result_that_cannot_be_written_is_exit_2(judge_mod, tmp_path, capsys):
    request = tmp_path / "request.json"
    request.write_text('{"items": []}', encoding="utf-8")
    out = tmp_path / "no-such-folder" / "result.json"
    assert judge_mod.main(["--replay", str(request), "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.err.startswith(f"rubrica_judge.py: could not write {out}: ")
    assert captured.err.count("\n") == 1, captured.err


def test_an_empty_request_writes_an_empty_result(judge_mod, tmp_path):
    request = tmp_path / "request.json"
    request.write_text('{"items": []}', encoding="utf-8")
    out = tmp_path / "result.json"
    assert judge_mod.main(["--replay", str(request), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == {"items": []}
