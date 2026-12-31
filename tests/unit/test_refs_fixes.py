"""check-refs' rules for a task's one fix: the record under 07-fixes/<sid>/ (refs.check_fixes).

A task ruled a task defect gets one fix. `rubrica fix-start` writes the record,
07-fixes/<sid>/fix.json, and a byte copy of the instance and its verdict under
07-fixes/<sid>/before/. `rubrica fix-check` records the check. check-refs holds
the record to what it says: it is a fix record, of its own scenario; each
answer is the ruling of 07-rulings.json it names; each copy has the sha256 the
record gives. After a passed fix the instance stays as it was checked: a task
gets one fix. After a failed fix it is the copy before the fix again.

The tests run on the toy trials run (tests/harness_run.py) with test_trials'
three trials imported and scored, scn-plan's `incomplete` ruled an agent error
(entry 0) and `assertion:r-south` a task defect (entry 1). tests/toy_fix.py
writes the record as fix-start would.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from rubrica import cli as rubrica_cli
from rubrica import fixes, rulings
from rubrica.artifacts import read_json, write_json
from rubrica.findings import Finding
from rubrica.paths import RunPaths
from rubrica.refs import check_all, check_fixes, check_readable, check_rulings, gate_4_findings
from rubrica.validate import validate_artifact
from tests.harness_run import build_toy_trials_run
from tests.toy_artifact import ARTIFACT_SIDS
from tests.toy_fix import checked, fix_task, write_fix
from tests.unit.test_trials import _three_trials

PLAN, QUIET = ARTIFACT_SIDS
INCOMPLETE, SOUTH = "incomplete", "assertion:r-south"
SEED_CHANGED = "seed.json changed; a fix keeps the seed byte for byte"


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
def ruled(tmp_path, cli) -> RunPaths:
    """The toy trials run, scored, with `incomplete` an agent error and r-south a task defect."""
    run = build_toy_trials_run(tmp_path / "runs")
    harness = tmp_path / "harness"
    harness.mkdir()
    _three_trials(run, harness)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    rulings.record(run, PLAN, INCOMPLETE, "agent_error", "the agent timed out")
    rulings.record(run, PLAN, SOUTH, "task_defect", "the brief never names south")
    return run


def _answered(run: RunPaths) -> list[tuple[int, dict]]:
    """-> the ruling the fix answers: entry 1, the task_defect on r-south."""
    return [(1, rulings.load(run)[1])]


def _edit_record(run: RunPaths, sid: str, **over: object) -> None:
    record = read_json(run.fix(sid))
    record.update(over)
    write_json(run.fix(sid), record)


def _on_record(run: RunPaths, pointer: str, message: str) -> Finding:
    return Finding(run.fix(PLAN), "refs", pointer, message)


def _drop_south(task: dict) -> None:
    task["required"] = [a for a in task["required"] if a["id"] != "r-south"]


# -- a clean record ----------------------------------------------------------------
@pytest.mark.parametrize("state", ["open", "passed", "failed"])
def test_a_record_as_the_commands_write_it_is_clean(ruled, state):
    """Open, passed with the instance as checked, and failed with the instance put back."""
    check = {
        "open": None,
        "passed": checked(ruled, PLAN, removed=["r-south"]),
        "failed": checked(ruled, PLAN, problems=[SEED_CHANGED]),
    }[state]
    path = write_fix(ruled, PLAN, answered=_answered(ruled), check=check)
    assert path == ruled.fix(PLAN)
    assert validate_artifact(path, "fix") == []
    record = fixes.load(ruled, PLAN)
    assert fixes.state(record) == state
    assert fixes.named_ids(record) == ["r-south"]
    assert fixes.fixed_ids(ruled) == [PLAN]
    assert sorted(path.name for path in ruled.fix_before(PLAN).iterdir()) == [
        "reference_a.json",
        "reference_b.json",
        "seed.json",
        "task.json",
        "verdict.json",
    ]
    assert check_fixes(ruled) == []


def test_a_run_with_no_fix_has_no_record(ruled):
    assert fixes.fixed_ids(ruled) == []
    assert fixes.load(ruled, PLAN) is None
    assert check_fixes(ruled) == []


def test_a_leftover_temporary_folder_is_no_finding(ruled):
    """fix-start writes the record under .<sid>.tmp and renames it last, and clears a
    leftover one, so a halted start leaves no record."""
    (ruled.fixes_dir / f".{PLAN}.tmp" / "before").mkdir(parents=True)
    (ruled.fixes_dir / f".{PLAN}.tmp" / "fix.json").write_text("{", encoding="utf-8")
    assert fixes.fixed_ids(ruled) == []
    assert check_fixes(ruled) == []
    assert check_readable(ruled) == []
    assert rulings.task_defects(ruled)[0].action == rulings.FIX


# -- a record that is not one -------------------------------------------------------
def _not_json(run: RunPaths) -> str:
    run.fix(PLAN).write_text("{", encoding="utf-8")
    return (
        f"malformed JSON in {run.fix(PLAN)}: Expecting property name enclosed in double "
        "quotes: line 1 column 2 (char 1)"
    )


def _gone(run: RunPaths) -> str:
    run.fix(PLAN).unlink()
    return f"missing artifact: {run.fix(PLAN)}"


def _no_answer(run: RunPaths) -> str:
    _edit_record(run, PLAN, answered=[])
    return "/answered: [] should be non-empty"


def _a_check_of_another_shape(run: RunPaths) -> str:
    _edit_record(run, PLAN, check="done")
    return "/check: 'done' is not valid under any of the given schemas"


@pytest.mark.parametrize(
    "spoil",
    [_not_json, _gone, _no_answer, _a_check_of_another_shape],
    ids=["not-json", "no-fix-json", "no-answer", "a-check-of-another-shape"],
)
def test_a_fix_record_that_is_not_one_is_a_finding(ruled, cli, spoil):
    """One line, on fix.json, and nothing else of the task's fix: no rule-6 line."""
    write_fix(ruled, PLAN, answered=_answered(ruled))
    why = spoil(ruled)
    not_one = _on_record(ruled, "", f"07-fixes/{PLAN} is not a fix record: {why}")
    assert check_fixes(ruled) == [not_one]
    with pytest.raises(fixes.FixUnreadable) as raised:
        fixes.load(ruled, PLAN)
    assert raised.value.why == why
    assert check_rulings(ruled) == []
    assert gate_4_findings(ruled) == [not_one]
    result = cli("check-refs", "--run", ruled.root)
    assert result.exit_code == 1, result
    if spoil is _not_json:
        # check_readable names a fix.json that does not parse first, and alone.
        assert result.stdout == f"{Finding(ruled.fix(PLAN), 'refs', '', why)}\n"
    else:
        assert result.stdout == f"{not_one}\n"


def test_a_record_that_names_another_scenario_is_a_finding(ruled):
    write_fix(ruled, PLAN, answered=_answered(ruled))
    _edit_record(ruled, PLAN, scenario_id=QUIET)
    assert check_fixes(ruled) == [
        _on_record(ruled, "/scenario_id", f"it names {QUIET}, not {PLAN}")
    ]


def _answer(run: RunPaths, **over: object) -> None:
    record = read_json(run.fix(PLAN))
    record["answered"][0].update(over)
    write_json(run.fix(PLAN), record)


@pytest.mark.parametrize(
    ("over", "index"),
    [
        ({"index": 0}, 0),
        ({"index": 2}, 2),
        ({"recorded_at": "2026-01-01T00:00:00Z"}, 1),
        ({"reason": "another reason"}, 1),
    ],
    ids=["another-entry", "no-such-entry", "another-stamp", "another-reason"],
)
def test_an_answer_that_is_not_its_ruling_is_a_finding(ruled, over, index):
    write_fix(ruled, PLAN, answered=_answered(ruled))
    _answer(ruled, **over)
    stamp = read_json(ruled.fix(PLAN))["answered"][0]["recorded_at"]
    assert check_fixes(ruled) == [
        _on_record(
            ruled,
            "/answered/0",
            f"answer 0 is 07-rulings.json entry {index}, which is not the task_defect on "
            f"{SOUTH} recorded at {stamp}",
        )
    ]


def test_an_answer_whose_ruling_was_made_again_since_is_still_its_ruling(ruled):
    """The answer names an entry, and 07-rulings.json is never rewritten: a ruling made
    after the fix is a new entry, which leaves the answered one as it was."""
    write_fix(ruled, PLAN, answered=_answered(ruled), check=checked(ruled, PLAN))
    rulings.record(ruled, PLAN, SOUTH, "agent_error", "south is the agent's after the fix")
    assert check_fixes(ruled) == []


@pytest.mark.parametrize("change", ["edited", "gone"])
def test_a_changed_copy_is_a_finding(ruled, change):
    write_fix(ruled, PLAN, answered=_answered(ruled))
    copy = ruled.fix_before(PLAN) / "task.json"
    if change == "edited":
        copy.write_bytes(copy.read_bytes() + b"\n")
        why = "its sha256 changed"
    else:
        copy.unlink()
        why = "it is gone"
    assert check_fixes(ruled) == [
        _on_record(
            ruled, "/before/task.json", f"before/task.json is not the copy fix-start made ({why})"
        )
    ]


# -- the instance after the check ----------------------------------------------------
def _changed_since(run: RunPaths, name: str) -> Finding:
    return Finding(
        run.instance_dir(PLAN) / name,
        "refs",
        "",
        f"04-instances/{PLAN}/{name} changed since its fix was checked; a task gets one fix",
    )


def test_an_instance_changed_after_a_passed_fix_is_a_finding(ruled):
    """The fixed task keeps its verdict here but is not emitted again, so each list ends
    with the line that says to finish the fix from calibrate: its case is not current."""
    write_fix(ruled, PLAN, answered=_answered(ruled))
    fix_task(ruled, PLAN, _drop_south)
    record = read_json(ruled.fix(PLAN))
    record["check"] = checked(ruled, PLAN, removed=["r-south"])
    write_json(ruled.fix(PLAN), record)
    assert check_fixes(ruled) == [_unfinished(ruled, challenged=True)]
    # A second change to the task, and a file the checked instance did not have.
    fix_task(ruled, PLAN, lambda task: task["required"][0].update(weight=0.5))
    ruled.rationale(PLAN).write_text("a second fix\n", encoding="utf-8")
    assert check_fixes(ruled) == [
        _changed_since(ruled, "task.json"),
        _changed_since(ruled, "rationale.md"),
        _unfinished(ruled, challenged=True),
    ]
    # A file the checked instance had, gone since.
    ruled.rationale(PLAN).unlink()
    ruled.reference_b(PLAN).unlink()
    assert check_fixes(ruled) == [
        _changed_since(ruled, "task.json"),
        _changed_since(ruled, "reference_b.json"),
        _unfinished(ruled, challenged=True),
    ]


def _not_put_back(run: RunPaths, name: str) -> Finding:
    return Finding(
        run.instance_dir(PLAN) / name,
        "refs",
        "",
        f"04-instances/{PLAN}/{name} is not the copy before the fix; run rubrica fix-check "
        f"--run {run.root} --scenario {PLAN} to put it back",
    )


def test_an_instance_not_restored_after_a_failed_fix_is_a_finding(ruled):
    """fix-check puts the copy back when the check fails, and removes an own file the
    copy lacks: here rationale.md, which the toy instance has no copy of."""
    write_fix(ruled, PLAN, answered=_answered(ruled), check=checked(ruled, PLAN, problems=["x"]))
    assert check_fixes(ruled) == []
    fix_task(ruled, PLAN, _drop_south)
    ruled.rationale(PLAN).write_text("what the fix wrote\n", encoding="utf-8")
    ruled.reference_a(PLAN).unlink()
    assert check_fixes(ruled) == [
        _not_put_back(ruled, "task.json"),
        _not_put_back(ruled, "reference_a.json"),
        _not_put_back(ruled, "rationale.md"),
    ]


def _verdict_not_put_back(run: RunPaths) -> Finding:
    return Finding(
        run.verdict(PLAN),
        "refs",
        "",
        f"05-verdicts/{PLAN}.json is not the copy before the fix; run rubrica fix-check "
        f"--run {run.root} --scenario {PLAN} to put it back",
    )


def _remove_the_verdict(run: RunPaths) -> None:
    run.verdict(PLAN).unlink()


def _change_the_verdict(run: RunPaths) -> None:
    verdict = read_json(run.verdict(PLAN))
    verdict["notes"] = "written after the fix failed"
    write_json(run.verdict(PLAN), verdict)


@pytest.mark.parametrize("change", [_remove_the_verdict, _change_the_verdict])
def test_a_verdict_not_restored_after_a_failed_fix_is_a_finding(ruled, change):
    """fix-check puts the challenge verdict back with the instance, last. A verdict that
    is gone or changed after a failed fix is named as an own file is: the next fix-check
    puts it back (fixes.to_check counts it too), and the removal's rejection notice is
    built from it."""
    write_fix(ruled, PLAN, answered=_answered(ruled), check=checked(ruled, PLAN, problems=["x"]))
    change(ruled)
    assert check_fixes(ruled) == [_verdict_not_put_back(ruled)]


def _truncate(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])


@pytest.mark.parametrize(
    "target",
    [lambda run: run.artifact_task(PLAN), lambda run: run.verdict(PLAN)],
    ids=["task", "verdict"],
)
def test_a_file_that_does_not_parse_after_a_failed_fix_still_names_fix_check(ruled, target):
    """A failed fix whose task.json or verdict does not parse, such as the fix's own task
    when a restore halted before it. check_all checks nothing else while a file does not
    parse, but rule 6 on a failed fix compares bytes only, so it still says to run
    fix-check, after the file's malformed-JSON line."""
    write_fix(ruled, PLAN, answered=_answered(ruled), check=checked(ruled, PLAN, problems=["x"]))
    path = target(ruled)
    _truncate(path)
    malformed = check_readable(ruled)
    assert [finding.artifact for finding in malformed] == [path]
    if path == ruled.verdict(PLAN):
        put_back = _verdict_not_put_back(ruled)
    else:
        put_back = _not_put_back(ruled, "task.json")
    assert check_all(ruled) == [*malformed, put_back]


def _unfinished(run: RunPaths, *, challenged: bool = False) -> Finding:
    """-> the fix record's line for scn-plan's passed fix: from the challenge, or, once
    the task has its verdict again, from calibrate (refs._unfinished_fix)."""
    rest = (
        f"rubrica calibrate --run {run.root}, rubrica emit --run {run.root} --format aeh and "
        f"rubrica smoke --run {run.root}"
    )
    steps = f"run {rest}" if challenged else f"dispatch rb-challenge for {PLAN}, then run {rest}"
    return Finding(run.fix(PLAN), "refs", "/check", f"the fix of {PLAN} passed; finish it: {steps}")


def test_a_passed_fix_whose_task_has_no_verdict_is_unfinished(ruled):
    """fix-check removes the task's challenge verdict when the fix passes. Until the task
    is challenged and scored again, gate 4 is not clear. A task no longer active has
    nothing to finish: its removal is under way."""
    write_fix(ruled, PLAN, answered=_answered(ruled), check=checked(ruled, PLAN))
    assert check_fixes(ruled) == []
    ruled.verdict(PLAN).unlink()
    assert check_fixes(ruled) == [_unfinished(ruled)]
    assert gate_4_findings(ruled) == [_unfinished(ruled)]
    doc = read_json(ruled.scenarios)
    row = next(row for row in doc["scenarios"] if row["id"] == PLAN)
    row.update(status="rejected", rejected_reason="task_defect")
    write_json(ruled.scenarios, doc)
    assert check_fixes(ruled) == []


def test_an_instance_that_changes_during_an_open_fix_is_no_finding(ruled):
    """The fix is under way: fix-check holds the instance to the copy."""
    write_fix(ruled, PLAN, answered=_answered(ruled))
    fix_task(ruled, PLAN, _drop_south)
    assert check_fixes(ruled) == []


# -- where check-refs reads the records --------------------------------------------
def test_check_all_and_gate_4_hold_the_records(ruled):
    write_fix(ruled, PLAN, answered=_answered(ruled), check=checked(ruled, PLAN))
    _edit_record(ruled, PLAN, scenario_id=QUIET)
    other = _on_record(ruled, "/scenario_id", f"it names {QUIET}, not {PLAN}")
    assert other in check_all(ruled)
    assert other in gate_4_findings(ruled)


def test_a_fix_json_that_does_not_parse_is_named_by_check_readable(ruled):
    """07-fixes/ is among the files check-refs reads first (refs._readable_targets)."""
    write_fix(ruled, PLAN, answered=_answered(ruled))
    assert check_readable(ruled) == []
    ruled.fix(PLAN).write_text("{", encoding="utf-8")
    assert [finding.artifact for finding in check_readable(ruled)] == [ruled.fix(PLAN)]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
@pytest.mark.parametrize("target", ["folder", "record", "copy"])
def test_an_unreadable_fixes_folder_is_exit_2(ruled, cli, target):
    write_fix(ruled, PLAN, answered=_answered(ruled))
    path = {
        "folder": ruled.fixes_dir,
        "record": ruled.fix(PLAN),
        "copy": ruled.fix_before(PLAN) / "seed.json",
    }[target]
    path.chmod(0o000)
    try:
        result = cli("check-refs", "--run", ruled.root)
    finally:
        path.chmod(0o755 if path.is_dir() else 0o644)
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert str(path) in result.stderr


def test_an_unreadable_rulings_file_is_exit_2_once_a_record_is_read(ruled, cli):
    """check_fixes reads 07-rulings.json for the answers. A person wrote it, so one that
    is not a rulings document is a usage error."""
    write_fix(ruled, PLAN, answered=_answered(ruled))
    ruled.rulings.write_text("[]", encoding="utf-8")
    result = cli("check-refs", "--run", ruled.root)
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert result.stderr.startswith(f"error: {ruled.rulings} is not a rulings document: ")


# -- the schema -------------------------------------------------------------------------
def _record(run: RunPaths, **over: object) -> Path:
    path = run.fix(PLAN)
    record = {**read_json(path), **over}
    spare = run.root / "spare-fix.json"
    spare.write_text(json.dumps(record), encoding="utf-8")
    return spare


@pytest.mark.parametrize(
    ("over", "valid"),
    [
        ({}, True),
        ({"scenario_id": "../scn-plan"}, False),
        ({"started_at": "yesterday"}, False),
        ({"pack_sha256": "a" * 63}, False),
        ({"before": {}}, False),
        ({"before": {"expected.json": "a" * 64}}, False),
        ({"check": {"ok": True}}, False),
        ({"extra": 1}, False),
    ],
    ids=[
        "as-written",
        "an-unsafe-scenario-id",
        "a-stamp-in-another-form",
        "a-short-pack-digest",
        "no-copy",
        "a-copy-of-another-file",
        "a-check-with-no-fields",
        "an-extra-field",
    ],
)
def test_the_schema_holds_each_record_field(ruled, over, valid):
    write_fix(ruled, PLAN, answered=_answered(ruled))
    assert (validate_artifact(_record(ruled, **over), "fix") == []) is valid


def _without_cause(answer: dict) -> None:
    del answer["cause"]


def _null_cause(answer: dict) -> None:
    answer["cause"] = None


def _cause_of_another_kind(answer: dict) -> None:
    answer["cause"] = {"id": "incomplete", "kind": "incomplete", "trials": []}


@pytest.mark.parametrize(
    ("change", "valid"),
    [(_null_cause, True), (_without_cause, False), (_cause_of_another_kind, False)],
    ids=["a-null-cause", "no-cause", "a-cause-that-is-not-an-assertion-cause"],
)
def test_the_schema_holds_each_answer(ruled, change, valid):
    """An answer's cause is its entry in 07-trials.json when the fix started, or null when
    that report did not list it then. It is never left out."""
    write_fix(ruled, PLAN, answered=_answered(ruled))
    answered = read_json(ruled.fix(PLAN))["answered"]
    change(answered[0])
    assert (validate_artifact(_record(ruled, answered=answered), "fix") == []) is valid


@pytest.mark.parametrize(
    ("check", "valid"),
    [
        ({"ok": True, "problems": []}, True),
        ({"ok": False, "problems": [SEED_CHANGED]}, True),
        ({"ok": True, "problems": [SEED_CHANGED]}, False),
        ({"ok": False, "problems": []}, False),
        ({"after": {"verdict.json": "a" * 64}}, False),
    ],
    ids=["passed", "failed", "passed-with-a-problem", "failed-with-no-problem", "after-a-verdict"],
)
def test_the_schema_holds_the_check(ruled, check, valid):
    write_fix(ruled, PLAN, answered=_answered(ruled))
    full = {**checked(ruled, PLAN), **check}
    assert (validate_artifact(_record(ruled, check=full), "fix") == []) is valid
