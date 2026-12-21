"""An artifact verdict records challenge's answers to the four questions, and accept follows them.

For each assertion of an artifact task, rb-challenge answers four questions. The
verdict records the answers in `artifact_answers`, one entry for each assertion
of the instance's task.json. Each entry has the assertion's id and one boolean
per question. The good answer is the one that says the assertion is the only
correct reading of the seed:

1. `seed_implies`: does the seed alone imply the assertion? Good: true.
2. `another_correct_output_fails`: does another correct output fail it? Good:
   false.
3. `holds_with_other_traceability`: does it still hold when the output lists
   traceability more widely or more narrowly? Good: true.
4. `forbidden_wrong_in_every_reading`, for a forbidden assertion only: is the
   forbidden structure wrong in every reading of the seed? Good: true.

check_verdicts holds the verdict of each active artifact scenario to one answer
per assertion, and a verdict of `accept` to good answers only. Each finding is
on 05-verdicts/<sid>.json, at /artifact_answers or /artifact_answers/<i>, so
rb-challenge is the stage that repairs it.

The cases edit the toy artifact run (tests/toy_artifact.py) at `challenge`,
where check_all is clean, so each edit can only give its own finding. scn-plan's
task has the required assertions r-north, r-south and r-areas, and the
forbidden assertion f-elsewhere, so its answers are entries 0 to 3 in that
order.
"""

from __future__ import annotations

import copy
import os

import pytest

from rubrica.artifacts import read_json, write_json
from rubrica.cli import main
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.refs import check_all, check_verdicts
from rubrica.validate import validate_stage
from tests.toy import SIDS, build_toy_run
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0

PLAN = "scn-plan"
_PLAN_IDS = '"r-north", "r-south", "r-areas", "f-elsewhere"'

# The good answers to the three questions every assertion gets.
GOOD = {
    "seed_implies": True,
    "another_correct_output_fails": False,
    "holds_with_other_traceability": True,
}
FORBIDDEN_KEY = "forbidden_wrong_in_every_reading"


def _run(tmp_path) -> RunPaths:
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    assert check_all(run) == [], "the baseline every case edits"
    return run


def _good_answers(run: RunPaths, sid: str) -> list[dict]:
    """-> good answers for every assertion of the task on disk, required ones first."""
    task = read_json(run.artifact_task(sid))
    return [{"assertion_id": a["id"], **GOOD} for a in task["required"]] + [
        {"assertion_id": a["id"], **GOOD, FORBIDDEN_KEY: True} for a in task["forbidden"]
    ]


def _edit_verdict(run: RunPaths, sid: str, change) -> None:
    verdict = read_json(run.verdict(sid))
    change(verdict)
    write_json(run.verdict(sid), verdict)


def _set_answers(run: RunPaths, sid: str, answers, **fields) -> None:
    def change(verdict):
        verdict["artifact_answers"] = answers
        verdict.update(fields)

    _edit_verdict(run, sid, change)


def _on_verdict(run: RunPaths, pointer: str, message: str, sid: str = PLAN) -> Finding:
    return Finding(run.verdict(sid), "refs", pointer, message)


def _reject(run: RunPaths, sid: str) -> None:
    doc = read_json(run.scenarios)
    [scenario] = [s for s in doc["scenarios"] if s["id"] == sid]
    scenario.update(status="rejected", rejected_reason="ambiguous")
    write_json(run.scenarios, doc)


# -- the toy run ----------------------------------------------------------------


def test_the_toy_artifact_verdicts_give_good_answers_for_every_assertion(tmp_path):
    """Each toy verdict answers every assertion of its task, with the good answers,
    so the toy run stays clean in every test that builds it."""
    run = _run(tmp_path)
    for sid in ARTIFACT_SIDS:
        assert read_json(run.verdict(sid))["artifact_answers"] == _good_answers(run, sid), sid
    assert validate_stage(run, "challenge") == []


# -- one answer per assertion -------------------------------------------------------


def _no_answers(run):
    _edit_verdict(run, PLAN, lambda verdict: verdict.pop("artifact_answers"))


def _one_left_out(run):
    answers = _good_answers(run, PLAN)
    del answers[1]
    _set_answers(run, PLAN, answers)


def _an_id_task_json_does_not_have(run):
    _set_answers(run, PLAN, [*_good_answers(run, PLAN), {"assertion_id": "r-ghost", **GOOD}])


def _a_duplicate_id(run):
    answers = _good_answers(run, PLAN)
    _set_answers(run, PLAN, [*answers, copy.deepcopy(answers[0])])


@pytest.mark.parametrize(
    ("edit", "pointer", "message"),
    [
        (
            _no_answers,
            "/artifact_answers",
            "scenario scn-plan is artifact-bound, so its verdict records artifact_answers: "
            "challenge's answers to the four questions for each assertion of task.json "
            f"({_PLAN_IDS})",
        ),
        (
            _one_left_out,
            "/artifact_answers",
            'artifact_answers has no answer for assertion "r-south" of task.json; a verdict '
            "answers each assertion once",
        ),
        (
            _an_id_task_json_does_not_have,
            "/artifact_answers/4",
            'answer 4 is for assertion "r-ghost", which task.json does not have; its '
            f"assertions are {_PLAN_IDS}",
        ),
        (
            _a_duplicate_id,
            "/artifact_answers/4",
            'answer 4 is a second answer for assertion "r-north"; a verdict answers each '
            "assertion once",
        ),
    ],
    ids=["no-answers", "one-left-out", "unknown-id", "duplicate-id"],
)
def test_an_artifact_verdict_needs_one_answer_per_assertion(tmp_path, edit, pointer, message):
    run = _run(tmp_path)
    edit(run)
    expected = [_on_verdict(run, pointer, message)]
    assert check_verdicts(run) == expected
    assert check_all(run) == expected


def test_an_answer_whose_id_is_wrong_holds_back_the_missing_answer(tmp_path):
    """An entry with an id that task.json does not have may be the answer for the
    assertion that has none: a typo in the id. So that one defect is one finding,
    the entry's, and its message lists the assertions. The same holds for an
    entry with no readable id."""
    run = _run(tmp_path)
    answers = _good_answers(run, PLAN)
    answers[0]["assertion_id"] = "r-nort"
    _set_answers(run, PLAN, answers)
    assert check_verdicts(run) == [
        _on_verdict(
            run,
            "/artifact_answers/0",
            'answer 0 is for assertion "r-nort", which task.json does not have; its '
            f"assertions are {_PLAN_IDS}",
        )
    ]

    answers[0] = 5
    _set_answers(run, PLAN, answers)
    assert check_verdicts(run) == [
        _on_verdict(run, "/artifact_answers/0", "answer 0 is a number, not an object")
    ]


# -- the fourth question ------------------------------------------------------------


def _fourth_on_a_required_assertion(run):
    answers = _good_answers(run, PLAN)
    answers[0][FORBIDDEN_KEY] = True
    _set_answers(run, PLAN, answers)


def _fourth_missing_on_a_forbidden_assertion(run):
    answers = _good_answers(run, PLAN)
    del answers[3][FORBIDDEN_KEY]
    _set_answers(run, PLAN, answers)


@pytest.mark.parametrize(
    ("edit", "pointer", "message"),
    [
        (
            _fourth_on_a_required_assertion,
            "/artifact_answers/0",
            'assertion "r-north" is in task.json\'s required list, so its answer has no '
            "forbidden_wrong_in_every_reading; question 4 is only for a forbidden assertion",
        ),
        (
            _fourth_missing_on_a_forbidden_assertion,
            "/artifact_answers/3",
            'assertion "f-elsewhere" is in task.json\'s forbidden list, so its answer has '
            "forbidden_wrong_in_every_reading (question 4)",
        ),
    ],
    ids=["on-required", "missing-on-forbidden"],
)
def test_the_forbidden_answer_only_on_forbidden_assertions(tmp_path, edit, pointer, message):
    run = _run(tmp_path)
    edit(run)
    expected = [_on_verdict(run, pointer, message)]
    assert check_verdicts(run) == expected
    assert check_all(run) == expected


# -- accept follows the answers -------------------------------------------------------


@pytest.mark.parametrize(
    ("index", "aid", "key", "bad", "number", "question"),
    [
        (0, "r-north", "seed_implies", False, 1, "does the seed alone imply the assertion"),
        (
            1,
            "r-south",
            "another_correct_output_fails",
            True,
            2,
            "does another correct output fail the assertion",
        ),
        (
            2,
            "r-areas",
            "holds_with_other_traceability",
            False,
            3,
            "does the assertion still hold when the output lists traceability more widely or "
            "more narrowly",
        ),
        (
            3,
            "f-elsewhere",
            FORBIDDEN_KEY,
            False,
            4,
            "is the forbidden structure wrong in every reading of the seed",
        ),
    ],
    ids=["question-1", "question-2", "question-3", "question-4"],
)
def test_accept_needs_every_answer_good(tmp_path, index, aid, key, bad, number, question):
    """One bad answer on an accept is one finding, and it names the assertion and
    the question. The same answers on a re-seed or a reject are what such a
    verdict is for, so they give none."""
    run = _run(tmp_path)
    answers = _good_answers(run, PLAN)
    answers[index][key] = bad
    _set_answers(run, PLAN, answers)
    good = "false" if bad else "true"
    given = "true" if bad else "false"
    [finding] = check_verdicts(run)
    assert finding == _on_verdict(
        run,
        f"/artifact_answers/{index}",
        f"the verdict is accept, but question {number} ({key}: {question}?) is answered "
        f'{given} for assertion "{aid}"; accept needs {good}. That answer shows the assertion '
        "is not the only correct reading, so the verdict is re-seed or reject",
    )
    assert aid in finding.message and key in finding.message
    assert check_all(run) == [finding]

    for verdict in ("re-seed", "reject"):
        _set_answers(run, PLAN, answers, verdict=verdict)
        assert check_verdicts(run) == [], verdict


def test_a_re_seed_or_reject_needs_no_bad_answer(tmp_path):
    """The rule goes one way only: challenge may re-seed or reject for a reason the
    four questions do not ask about, such as an answer that is not unique."""
    run = _run(tmp_path)
    for verdict in ("re-seed", "reject"):
        _set_answers(run, PLAN, _good_answers(run, PLAN), verdict=verdict)
        assert check_verdicts(run) == [], verdict


# -- the answers' shape -------------------------------------------------------------

# As a value for _set_entry_key: remove the key from the answer.
_DROP = object()


def _set_entry_key(index: int, key: str, value):
    def edit(run):
        answers = _good_answers(run, PLAN)
        if value is _DROP:
            del answers[index][key]
        else:
            answers[index][key] = value
        _set_answers(run, PLAN, answers)

    return edit


@pytest.mark.parametrize(
    ("edit", "pointer", "message"),
    [
        (
            lambda run: _set_answers(run, PLAN, "x"),
            "/artifact_answers",
            "artifact_answers is a string, not an array; it holds one answer for each "
            "assertion of task.json",
        ),
        (
            lambda run: _set_answers(run, PLAN, {"r-north": GOOD}),
            "/artifact_answers",
            "artifact_answers is an object, not an array; it holds one answer for each "
            "assertion of task.json",
        ),
        (
            _set_entry_key(0, "assertion_id", 7),
            "/artifact_answers/0",
            "answer 0 has no string assertion_id, so it answers no assertion of task.json",
        ),
        (
            _set_entry_key(0, "assertion_id", _DROP),
            "/artifact_answers/0",
            "answer 0 has no string assertion_id, so it answers no assertion of task.json",
        ),
        (
            _set_entry_key(0, "seed_implies", _DROP),
            "/artifact_answers/0",
            'the answer for assertion "r-north" has no seed_implies (question 1)',
        ),
        (
            _set_entry_key(1, "another_correct_output_fails", "no"),
            "/artifact_answers/1",
            'the answer for assertion "r-south" gives another_correct_output_fails as a '
            "string, not true or false",
        ),
        (
            _set_entry_key(3, FORBIDDEN_KEY, None),
            "/artifact_answers/3",
            'the answer for assertion "f-elsewhere" gives forbidden_wrong_in_every_reading as '
            "null, not true or false",
        ),
    ],
    ids=[
        "answers-a-string",
        "answers-an-object",
        "id-a-number",
        "id-missing",
        "question-missing",
        "answer-a-string",
        "answer-null",
    ],
)
def test_a_malformed_answer_is_one_finding_that_names_it(tmp_path, edit, pointer, message):
    """A hand-edited verdict never makes check-refs raise. Each defect is one
    finding, and an answer that is not a boolean gets no accept finding too."""
    run = _run(tmp_path)
    edit(run)
    assert check_verdicts(run) == [_on_verdict(run, pointer, message)]


# -- which verdicts are checked -------------------------------------------------------


def test_a_tool_verdict_with_artifact_answers_is_a_finding(tmp_path):
    """The four questions are about the assertions of an artifact task, so a tool
    scenario's verdict has no artifact_answers. Without the field, a tool run
    gets no new finding."""
    run = build_toy_run(tmp_path / "runs", upto="challenge")
    assert check_all(run) == []
    sid = SIDS[0]
    _set_answers(run, sid, [{"assertion_id": "a-1", **GOOD}])
    expected = [
        _on_verdict(
            run,
            "/artifact_answers",
            f"scenario {sid} is not artifact-bound, so its verdict has no artifact_answers; "
            "the four questions are for the assertions of an artifact task",
            sid=sid,
        )
    ]
    assert check_verdicts(run) == expected
    assert check_all(run) == expected


def test_a_rejected_scenarios_answers_are_not_checked(tmp_path):
    """A rejected scenario keeps its last verdict as evidence, so its answers are
    not held to the rule: not when they are missing, and not when an accept has a
    bad one."""
    run = _run(tmp_path)
    _reject(run, PLAN)
    _no_answers(run)
    assert check_verdicts(run) == []

    answers = _good_answers(run, PLAN)
    answers[0]["seed_implies"] = False
    _set_answers(run, PLAN, answers)
    assert check_verdicts(run) == []


def test_the_answers_are_checked_when_the_count_is_in_the_wrong_unit(tmp_path):
    """check_verdicts stops reading a verdict whose count is in the other unit. The
    answers are checked before that, so the verdict gets both findings."""
    run = _run(tmp_path)

    def change(verdict):
        del verdict["artifact_answers"]
        verdict["minimum_tool_calls_found"] = verdict.pop("minimum_rules_found")

    _edit_verdict(run, PLAN, change)
    assert [f.pointer for f in check_verdicts(run)] == [
        "/artifact_answers",
        "/minimum_tool_calls_found",
    ]


# -- a task.json the rule cannot read ---------------------------------------------------


def _task_removed(run):
    run.artifact_task(PLAN).unlink()


def _task_not_json(run):
    run.artifact_task(PLAN).write_text("{", encoding="utf-8")


def _task_an_array(run):
    write_json(run.artifact_task(PLAN), [])


def _edit_task(change):
    def edit(run):
        task = read_json(run.artifact_task(PLAN))
        change(task)
        write_json(run.artifact_task(PLAN), task)

    return edit


@pytest.mark.parametrize(
    "edit",
    [
        _task_removed,
        _task_not_json,
        _task_an_array,
        _edit_task(lambda task: task.update(required="x")),
        _edit_task(lambda task: task.pop("forbidden")),
        _edit_task(lambda task: task["required"].append(5)),
        _edit_task(lambda task: task["required"][0].pop("id")),
        _edit_task(lambda task: task["required"][0].update(id=["r-north"])),
        _edit_task(lambda task: task["forbidden"][0].update(id="r-north")),
    ],
    ids=[
        "removed",
        "not-json",
        "an-array",
        "required-a-string",
        "forbidden-missing",
        "assertion-a-number",
        "assertion-without-id",
        "id-an-array",
        "duplicate-id",
    ],
)
def test_a_task_with_no_usable_assertion_list_gives_no_answers_finding(tmp_path, edit):
    """Then which answers the verdict needs is not known. task.json has its own
    finding, from check_instances or check_readable, and rb-instantiate repairs
    it. A finding on the verdict would blame a file whose writer cannot fix the
    cause. The verdict here has no answers at all, so a rule that still read the
    task would report it."""
    run = _run(tmp_path)
    _no_answers(run)
    edit(run)
    assert check_verdicts(run) == []
    findings = check_all(run)
    assert any(f.artifact == run.artifact_task(PLAN) for f in findings), findings
    assert not any(f.artifact == run.verdict(PLAN) for f in findings), findings


@pytest.mark.skipif(_running_as_root, reason="root reads a chmod 000 file")
def test_an_unreadable_task_json_is_exit_2_not_an_answers_finding(tmp_path, capsys):
    """The rule reads task.json as every checker reads a file: one that exists and
    cannot be read raises, for cli.py's exit 2, and no finding is made up."""
    run = _run(tmp_path)
    path = run.artifact_task(PLAN)
    path.chmod(0o000)
    try:
        with pytest.raises(PermissionError):
            check_verdicts(run)
        code = main(["check-refs", "--run", str(run.root)])
    finally:
        path.chmod(0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out.strip() == "", "a filesystem problem must not print a finding line"
    assert str(path) in captured.err


def test_check_refs_exits_1_with_the_answers_finding(tmp_path, capsys):
    run = _run(tmp_path)
    _no_answers(run)
    code = main(["check-refs", "--run", str(run.root)])
    captured = capsys.readouterr()
    assert code == 1, captured.err
    [line] = captured.out.splitlines()
    assert f"{run.verdict(PLAN)}#/artifact_answers" in line, line
