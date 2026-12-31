"""`rubrica rule`: a human's ruling on one cause of a failed trial (rubrica.rulings).

Each test runs on the toy trials run (tests/harness_run.py) with test_trials'
three trials imported and scored: scn-plan has the causes `incomplete` (its
trial t3 timed out) and `assertion:r-south` (t2 wrote only the north item),
and scn-quiet has none. `rubrica rule` appends a ruling to 07-rulings.json and
a line to decisions.md, and the last ruling for a (scenario, cause) is in force.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from rubrica_console.pipeline import _GATE_LINE

from rubrica import cli as rubrica_cli
from rubrica import rulings, trials
from rubrica.artifacts import canonical_bytes, read_json, write_json
from rubrica.errors import UsageError
from rubrica.paths import RunPaths
from rubrica.validate import validate_artifact
from tests.builders import minimal_rulings
from tests.harness_run import build_toy_trials_run
from tests.toy_artifact import ARTIFACT_SIDS, toy_artifact_verdict
from tests.toy_fix import checked, fix_task, write_check, write_fix
from tests.unit.test_repack import COMMENT, _new_pack
from tests.unit.test_trials import _import, _item, _reference_a, _three_trials, _write

PLAN, QUIET = ARTIFACT_SIDS
SOUTH = "assertion:r-south"
STAMP = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"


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
def harness(tmp_path) -> Path:
    folder = tmp_path / "harness"
    folder.mkdir()
    return folder


@pytest.fixture
def run(tmp_path, harness, cli) -> RunPaths:
    """The toy trials run with the three trials imported and scored."""
    run = build_toy_trials_run(tmp_path / "runs")
    _three_trials(run, harness)
    assert cli("smoke", "--run", run.root, "--runs", harness).exit_code == 0
    return run


def _rule(
    cli, run: RunPaths, sid: str, cause: str, ruling: str, reason: str, *flags: str
) -> Result:
    return cli(
        "rule",
        "--run",
        run.root,
        "--scenario",
        sid,
        "--cause",
        cause,
        "--ruling",
        ruling,
        "--reason",
        reason,
        *flags,
    )


def _ok(result: Result) -> None:
    assert result.exit_code == 0, result


def _decisions(run: RunPaths) -> list[str]:
    return run.decisions.read_text(encoding="utf-8").splitlines()


def _snapshot(run: RunPaths) -> tuple[bytes | None, bytes | None]:
    """-> the bytes of 07-rulings.json and decisions.md, None for a file that is absent."""
    return tuple(  # type: ignore[return-value]
        path.read_bytes() if path.is_file() else None for path in (run.rulings, run.decisions)
    )


def _refused(
    cli, run: RunPaths, argv: tuple[str, str, str, str], message: str, *flags: str
) -> None:
    """`rule` with `argv` (sid, cause, ruling, reason) and `flags` is exit 2 with `message`,
    writing nothing."""
    before = _snapshot(run)
    result = _rule(cli, run, *argv, *flags)
    assert result == Result(2, "", f"error: {message}\n"), result
    assert _snapshot(run) == before


# -- recording a ruling --------------------------------------------------------------
def test_rule_records_and_writes_a_decision_line(run, cli):
    result = _rule(cli, run, PLAN, SOUTH, "agent_error", "the agent stopped early")
    assert result == Result(0, f"recorded: {PLAN} {SOUTH} agent_error\n", ""), result
    assert validate_artifact(run.rulings, "rulings") == []
    doc = read_json(run.rulings)
    assert (doc["schema_version"], doc["run_id"]) == ("0.1", read_json(run.manifest)["run_id"])
    (entry,) = doc["rulings"]
    assert re.fullmatch(STAMP, entry.pop("recorded_at"))
    assert entry == {
        "scenario_id": PLAN,
        "cause_id": SOUTH,
        "ruling": "agent_error",
        "reason": "the agent stopped early",
        "pack_sha256": None,
    }
    last = _decisions(run)[-1]
    assert last.endswith("ruled scn-plan assertion:r-south agent_error: the agent stopped early")
    assert re.fullmatch(rf"- {STAMP} ruled {PLAN} {SOUTH} agent_error: .*", last)


def test_the_latest_ruling_is_in_force(run, cli):
    _ok(_rule(cli, run, PLAN, SOUTH, "agent_error", "the agent stopped early"))
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south"))
    entries = rulings.load(run)
    assert [entry["ruling"] for entry in entries] == ["agent_error", "task_defect"]
    in_force = rulings.in_force(entries)
    assert list(in_force) == [(PLAN, SOUTH)]
    assert in_force[(PLAN, SOUTH)]["ruling"] == "task_defect"
    assert in_force[(PLAN, SOUTH)]["reason"] == "the brief never names south"


def test_task_defect_ids_are_the_scenarios_with_a_task_defect_in_force(run, cli):
    assert rulings.task_defect_ids(run) == []
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south", "--remove"))
    _ok(_rule(cli, run, PLAN, "incomplete", "agent_error", "the agent timed out"))
    assert rulings.task_defect_ids(run) == [PLAN]
    _ok(_rule(cli, run, PLAN, SOUTH, "agent_error", "south is in the brief after all"))
    assert rulings.task_defect_ids(run) == []
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south", "--remove"))
    # Read from the rulings file alone: a removed task's causes leave the report.
    run.trials_report.unlink()
    assert rulings.task_defect_ids(run) == [PLAN]


def test_task_defect_ids_count_only_a_task_defect_on_an_assertion_cause(tmp_path):
    """`rule` refuses a task_defect on another cause, so it comes only from a hand-edited
    file: check-refs names it, and it removes nothing."""
    run = RunPaths(tmp_path)
    write_json(
        run.rulings,
        minimal_rulings(
            rulings=[
                _ruling(
                    scenario_id=PLAN,
                    cause_id="validity:dangling",
                    ruling="task_defect",
                    remove=True,
                ),
                _ruling(
                    scenario_id=QUIET, cause_id="incomplete", ruling="task_defect", remove=True
                ),
                _ruling(scenario_id="scn-third", cause_id=SOUTH, ruling="task_defect", remove=True),
            ]
        ),
    )
    assert rulings.task_defect_ids(run) == ["scn-third"]


def test_a_first_task_defect_asks_for_a_fix(run, cli):
    """A task_defect with no --remove removes nothing: its task gets one fix first."""
    _ok(_rule(cli, run, PLAN, "incomplete", "agent_error", "the agent timed out"))
    result = _rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south")
    assert result == Result(0, f"recorded: {PLAN} {SOUTH} task_defect\n", ""), result
    entries = rulings.load(run)
    assert "remove" not in entries[1]
    assert [rulings.names_a_task_defect(entry) for entry in entries] == [False, True]
    assert (rulings.FIX, rulings.CHECK, rulings.REMOVE) == ("fix", "check", "remove")
    assert rulings.task_defects(run) == [rulings.TaskDefect(PLAN, rulings.FIX, ((1, entries[1]),))]
    assert rulings.task_defect_ids(run) == []


def test_a_task_defect_with_remove_asks_for_removal(run, cli):
    _ok(_rule(cli, run, PLAN, "incomplete", "agent_error", "the agent timed out"))
    result = _rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south", "--remove")
    assert result == Result(0, f"recorded: {PLAN} {SOUTH} task_defect --remove\n", ""), result
    assert validate_artifact(run.rulings, "rulings") == []
    entries = rulings.load(run)
    entry = dict(entries[1])
    assert re.fullmatch(STAMP, entry.pop("recorded_at"))
    assert entry == {
        "scenario_id": PLAN,
        "cause_id": SOUTH,
        "ruling": "task_defect",
        "remove": True,
        "reason": "the brief never names south",
        "pack_sha256": None,
    }
    assert rulings.task_defects(run) == [
        rulings.TaskDefect(PLAN, rulings.REMOVE, ((1, entries[1]),))
    ]
    assert rulings.task_defect_ids(run) == [PLAN]


def test_task_defects_hold_every_standing_task_defect_of_each_task(tmp_path):
    """Per task, sorted by scenario id: the task_defect entries in force, each with its
    index in the file. One entry with remove makes the task a removal. An entry overruled
    since, and a task_defect on a cause that is not an assertion cause, are left out."""
    run = RunPaths(tmp_path)
    entries = [
        _ruling(scenario_id=QUIET, cause_id=QUIET_NOTE, ruling="task_defect"),
        _ruling(scenario_id=PLAN, cause_id="assertion:r-north", ruling="task_defect"),
        _ruling(scenario_id=PLAN, cause_id=SOUTH, ruling="task_defect", remove=True),
        _ruling(scenario_id=PLAN, cause_id="incomplete", ruling="task_defect", remove=True),
        _ruling(scenario_id="scn-third", cause_id=SOUTH, ruling="task_defect", remove=True),
        _ruling(scenario_id="scn-third", cause_id=SOUTH, ruling="agent_error"),
    ]
    write_json(run.rulings, minimal_rulings(rulings=entries))
    assert rulings.task_defects(run) == [
        rulings.TaskDefect(PLAN, rulings.REMOVE, ((1, entries[1]), (2, entries[2]))),
        rulings.TaskDefect(QUIET, rulings.FIX, ((0, entries[0]),)),
    ]
    assert rulings.task_defect_ids(run) == [PLAN]


@pytest.mark.parametrize("ruling", ["agent_error", "pack_defect"])
def test_remove_on_another_ruling_is_exit_2(run, cli, ruling):
    _refused(
        cli,
        run,
        (PLAN, SOUTH, ruling, "the agent stopped early"),
        "rule's --remove applies to a task_defect ruling only",
        "--remove",
    )
    # After the reason and cause checks, and before 07-trials.json is read.
    _refused(
        cli,
        run,
        (PLAN, SOUTH, ruling, " "),
        "rule's reason (--reason) cannot be empty",
        "--remove",
    )
    _refused(
        cli,
        run,
        (PLAN, "caf\udce9", ruling, "the agent stopped early"),
        "rule's cause (--cause) is not valid UTF-8; decisions.md is a UTF-8 file",
        "--remove",
    )
    run.trials_report.unlink()
    _refused(
        cli,
        run,
        (PLAN, SOUTH, ruling, "the agent stopped early"),
        "rule's --remove applies to a task_defect ruling only",
        "--remove",
    )


def test_rule_remove_writes_its_decisions_line(run, cli):
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south", "--remove"))
    last = _decisions(run)[-1]
    assert re.fullmatch(
        rf"- {STAMP} ruled {PLAN} {SOUTH} task_defect --remove: the brief never names south",
        last,
    ), last


def test_a_pack_defect_records_the_pack_digest(run, cli):
    _ok(_rule(cli, run, PLAN, "incomplete", "pack_defect", "the parser drops the summary"))
    (entry,) = rulings.load(run)
    files = read_json(run.manifest)["pack"]["files"]
    assert entry["pack_sha256"] == hashlib.sha256(canonical_bytes(files)).hexdigest()
    # One implementation of the digest, the one 07-trials.json records.
    assert rulings.pack_digest is trials.pack_digest
    assert entry["pack_sha256"] == read_json(run.trials_report)["pack_sha256"]


# -- what rule refuses ----------------------------------------------------------------
def _unlink_the_report(run: RunPaths, harness: Path) -> None:
    run.trials_report.unlink()


def _import_a_trial_without_scoring_it(run: RunPaths, harness: Path) -> None:
    _write(run, harness, "t4", {QUIET: _reference_a(run, QUIET)})
    _import(run, harness / "t4")


def _edit_the_failure_list(run: RunPaths, harness: Path) -> None:
    with run.failures.open("a", encoding="utf-8") as fh:
        fh.write("an edit\n")


@pytest.mark.parametrize(
    "stale",
    [_unlink_the_report, _import_a_trial_without_scoring_it, _edit_the_failure_list],
    ids=["missing", "a-trial-not-scored", "failures-edited"],
)
def test_rule_refuses_while_07_trials_json_is_missing_or_out_of_date(run, harness, cli, stale):
    _ok(_rule(cli, run, PLAN, "incomplete", "agent_error", "the agent timed out"))
    stale(run, harness)
    _refused(
        cli,
        run,
        (PLAN, SOUTH, "agent_error", "the agent stopped early"),
        f"07-trials.json is missing or out of date; run rubrica smoke --run {run.root} first",
    )


def test_rule_refuses_a_report_scored_with_an_earlier_pack(run, tmp_path, cli):
    """A repack that moves no score leaves 06-dataset and 07-trials.json as
    check-refs' trials rules want them, but the trials were scored with the old
    pack, so a pack_defect would record a digest they were never scored with."""
    _ok(_rule(cli, run, PLAN, "incomplete", "agent_error", "the agent timed out"))
    scored = read_json(run.trials_report)["pack_sha256"]
    pack = _new_pack(tmp_path, ("parse_output.py", *COMMENT))
    _ok(cli("repack", "--run", run.root, "--pack", pack, "--reason", "a comment"))
    assert trials.pack_digest(run) != scored
    _refused(
        cli,
        run,
        (PLAN, SOUTH, "pack_defect", "the parser drops the south item"),
        "07-trials.json scored an earlier target pack; run rubrica calibrate, emit and smoke "
        f"--run {run.root} again first",
    )


def test_rule_refuses_on_a_run_with_no_trials(tmp_path, cli):
    run = build_toy_trials_run(tmp_path / "runs")
    _refused(
        cli,
        run,
        (PLAN, "incomplete", "agent_error", "the agent timed out"),
        f"07-trials.json is missing or out of date; run rubrica smoke --run {run.root} first",
    )
    assert not run.rulings.exists()


def test_rule_refuses_a_scenario_that_is_not_a_case(run, cli):
    _ok(_rule(cli, run, PLAN, "incomplete", "agent_error", "the agent timed out"))
    _refused(
        cli,
        run,
        ("scn-ghost", "incomplete", "agent_error", "the agent timed out"),
        "scn-ghost is not a case in 07-trials.json",
    )


def test_rule_refuses_a_scenario_that_is_no_longer_active(run, cli):
    """A task score has ruled rejected, but whose case 07-trials.json still lists (a
    removal that stopped after the seals, before emit and smoke), takes no ruling: it
    would change nothing but the rule that its rejection records a task defect."""
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south", "--remove"))
    listed = read_json(run.scenarios)
    for scenario in listed["scenarios"]:
        if scenario["id"] == PLAN:
            scenario.update(status="rejected", rejected_reason="task_defect")
    write_json(run.scenarios, listed)
    _refused(
        cli,
        run,
        (PLAN, SOUTH, "agent_error", "keep it after all"),
        "scn-plan is not active in 02-scenarios.json (status rejected); a ruling applies to "
        "an active task only",
    )


def test_rule_refuses_while_the_latest_score_part_rules_the_task_rejected(run, cli):
    """A removal that halted after score wrote its part and before propose-seal folded it
    in: the latest score part rules scn-plan rejected, and 02-scenarios.json still has it
    active. The next propose-seal would reject it whatever the ruling in force says, so
    rule refuses a ruling on it and writes nothing."""
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south", "--remove"))
    round_n = run.score_part_rounds()[-1]
    part = read_json(run.score_part(round_n))
    for ruling in part["rulings"]:
        if ruling["scenario_id"] == PLAN:
            ruling.update(status="rejected", rejected_reason="task_defect")
    write_json(run.score_part(round_n), part)
    statuses = {row["id"]: row["status"] for row in read_json(run.scenarios)["scenarios"]}
    assert statuses[PLAN] == "active"
    _refused(
        cli,
        run,
        (PLAN, SOUTH, "agent_error", "keep it after all"),
        f"the removal of {PLAN} has started (03-score/round-{round_n}.json rules it "
        "rejected); finish it with the task-defects step, or propose-seal and score-seal, "
        "before ruling again",
    )


QUIET_NOTE = "assertion:q-note"


def _quiet_cause(run: RunPaths, harness: Path, cli) -> None:
    """Import and score t4, a scn-quiet trial whose summary has no note: scn-quiet then has
    the assertion cause `assertion:q-note`, so each artifact task has one."""
    files = {**_reference_a(run, QUIET), "out/summary.txt": "count: 1\n"}
    _write(run, harness, "t4", {QUIET: files})
    _ok(cli("smoke", "--run", run.root, "--runs", harness / "t4"))
    causes = {task["scenario_id"]: task["causes"] for task in read_json(run.trials_report)["tasks"]}
    assert [cause["id"] for cause in causes[QUIET]] == [QUIET_NOTE], "fixture-cannot-reach"


def _every_task_message(sid: str, cause: str) -> str:
    return (
        f"a task_defect ruling on {sid} {cause} would remove every artifact task of the run, "
        'and removing every artifact task is not supported yet; see "The last artifact task '
        'cannot be removed" in docs/design/limitations.md for what to do by hand'
    )


def test_a_first_task_defect_on_the_last_task_is_recorded(run, harness, cli):
    """scn-plan is to be removed without a fix, so scn-quiet is the last artifact task.
    A first task_defect on it removes nothing: it asks for a fix, so rule records it."""
    _quiet_cause(run, harness, cli)
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south", "--remove"))
    result = _rule(cli, run, QUIET, QUIET_NOTE, "task_defect", "a quiet brief needs no note")
    assert result == Result(0, f"recorded: {QUIET} {QUIET_NOTE} task_defect\n", ""), result
    assert [(d.scenario_id, d.action) for d in rulings.task_defects(run)] == [
        (PLAN, rulings.REMOVE),
        (QUIET, rulings.FIX),
    ]
    assert rulings.task_defect_ids(run) == [PLAN]
    assert not rulings.removal_empties_the_run(run, rulings.load(run))


def test_a_remove_on_the_last_task_is_refused(run, harness, cli):
    """Both artifact tasks have an assertion cause. The first --remove leaves scn-quiet
    in the run, so it is recorded. The second would leave no active artifact task, which
    no command can finish yet, so rule refuses it and writes nothing."""
    _quiet_cause(run, harness, cli)
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south", "--remove"))
    _refused(
        cli,
        run,
        (QUIET, QUIET_NOTE, "task_defect", "a quiet brief needs no note"),
        _every_task_message(QUIET, QUIET_NOTE),
        "--remove",
    )
    assert rulings.task_defect_ids(run) == [PLAN]
    assert rulings.removes_every_artifact_task(QUIET, QUIET_NOTE) == _every_task_message(
        QUIET, QUIET_NOTE
    )
    # The removal set after the new entry: with it, both tasks are to be removed.
    new = _ruling(scenario_id=QUIET, cause_id=QUIET_NOTE, ruling="task_defect", remove=True)
    assert rulings.removal_empties_the_run(run, [*rulings.load(run), new])


def test_rule_records_a_task_defect_on_one_of_two_artifact_tasks(run, harness, cli):
    """One of the two artifact tasks ruled a task defect leaves the other in the run, so
    it is recorded. A ruling on the other's cause that is not a task_defect is recorded
    too: only a task_defect can empty the run."""
    _quiet_cause(run, harness, cli)
    _ok(
        _rule(cli, run, QUIET, QUIET_NOTE, "task_defect", "a quiet brief needs no note", "--remove")
    )
    _ok(_rule(cli, run, PLAN, SOUTH, "agent_error", "the agent stopped early"))
    assert [entry["ruling"] for entry in rulings.load(run)] == ["task_defect", "agent_error"]
    assert rulings.task_defect_ids(run) == [QUIET]


@pytest.mark.parametrize(
    ("sid", "cause", "message"),
    [
        (
            PLAN,
            "assertion:r-north",
            "scn-plan has no cause assertion:r-north in 07-trials.json; its causes are "
            "incomplete, assertion:r-south",
        ),
        (
            QUIET,
            "incomplete",
            "scn-quiet has no cause incomplete in 07-trials.json; its causes are none",
        ),
    ],
    ids=["another-cause", "a-task-with-no-cause"],
)
def test_rule_refuses_a_cause_the_task_does_not_have(run, cli, sid, cause, message):
    _ok(_rule(cli, run, PLAN, "incomplete", "agent_error", "the agent timed out"))
    _refused(cli, run, (sid, cause, "agent_error", "the agent stopped early"), message)


@pytest.mark.parametrize("cause", ["incomplete", "validity:dangling"])
def test_a_task_defect_must_name_an_assertion_cause(run, harness, cli, cause):
    if cause == "validity:dangling":
        files = {**_reference_a(run), "out/i1.txt": _item("north", "needs: ghost\n")}
        _write(run, harness, "t4", {PLAN: files})
        _ok(cli("smoke", "--run", run.root, "--runs", harness / "t4"))
    _ok(_rule(cli, run, PLAN, SOUTH, "agent_error", "the agent stopped early"))
    _refused(
        cli,
        run,
        (PLAN, cause, "task_defect", "the task is wrong"),
        f"a task_defect ruling must name an assertion cause; {cause} is not an assertion "
        "cause: it comes from the agent or the pack",
    )
    assert rulings.not_an_assertion_cause(cause) == (
        f"a task_defect ruling must name an assertion cause; {cause} is not an assertion "
        "cause: it comes from the agent or the pack"
    )


@pytest.mark.parametrize(
    ("reason", "message"),
    [
        ("", "rule's reason (--reason) cannot be empty"),
        ("   ", "rule's reason (--reason) cannot be empty"),
        (
            "two\nlines",
            "rule's reason (--reason) cannot contain a line break; decisions.md is one line "
            "per entry",
        ),
        (
            "a carriage\rreturn",
            "rule's reason (--reason) cannot contain a line break; decisions.md is one line "
            "per entry",
        ),
        ("caf\udce9", "rule's reason (--reason) is not valid UTF-8; decisions.md is a UTF-8 file"),
    ],
    ids=["empty", "blank", "newline", "carriage-return", "not-utf-8"],
)
def test_rule_refuses_a_reason_that_is_blank_not_one_line_or_not_utf_8(run, cli, reason, message):
    _ok(_rule(cli, run, PLAN, "incomplete", "agent_error", "the agent timed out"))
    _refused(cli, run, (PLAN, SOUTH, "agent_error", reason), message)


@pytest.mark.parametrize(
    ("cause", "message"),
    [
        (
            f"{SOUTH}\u2028- 2026-12-28T00:00:00Z gate 3: approved",
            "rule's cause (--cause) cannot contain a line break; decisions.md is one line "
            "per entry",
        ),
        ("caf\udce9", "rule's cause (--cause) is not valid UTF-8; decisions.md is a UTF-8 file"),
    ],
    ids=["line-break", "not-utf-8"],
)
def test_rule_refuses_a_cause_that_would_not_be_one_line_of_decisions_md(run, cli, cause, message):
    """The cause is written into the decisions.md line, and a cause id in
    07-trials.json may hold any character but CR and LF."""
    _refused(cli, run, (PLAN, cause, "agent_error", "the agent stopped early"), message)


def test_record_refuses_a_ruling_that_is_not_one_of_the_three(run):
    before = _snapshot(run)
    with pytest.raises(UsageError, match="unknown ruling 'maybe'; expected one of agent_error, "):
        rulings.record(run, PLAN, SOUTH, "maybe", "the agent stopped early")
    assert _snapshot(run) == before


# -- a task's one fix -------------------------------------------------------------------
SEED_CHANGED = "seed.json changed; a fix keeps the seed byte for byte"
AFTER_THE_FIX = (PLAN, SOUTH, "agent_error", "south is the agent's after the fix")


def _start_fix(run: RunPaths, cli, check: dict | None = None) -> list[dict]:
    """Rule `incomplete` an agent error (entry 0) and r-south a task defect (entry 1), and
    write the fix record that answers entry 1, as fix-start would. -> the entries."""
    _ok(_rule(cli, run, PLAN, "incomplete", "agent_error", "the agent timed out"))
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "the brief never names south"))
    entries = rulings.load(run)
    write_fix(run, PLAN, answered=[(1, entries[1])], check=check)
    return entries


def _weigh_south(task: dict) -> None:
    """The measured weight fix: r-south's weight is 0.5."""
    next(a for a in task["required"] if a["id"] == "r-south")["weight"] = 0.5


def test_standing_drops_the_entries_a_passed_fix_answered(run, cli):
    """The ruling a passed fix answered is spent, though it is still in force. A ruling
    made after the fix stands, and a task_defect made after it is a second time: it asks
    for the task's removal."""
    entries = _start_fix(run, cli, checked(run, PLAN, changed=["r-south"]))
    incomplete = (PLAN, "incomplete")
    assert rulings.in_force(entries) == {incomplete: entries[0], (PLAN, SOUTH): entries[1]}
    assert rulings.standing(run, entries) == {incomplete: entries[0]}
    assert rulings.task_defects(run) == []
    assert rulings.task_defect_ids(run) == []
    _ok(_rule(cli, run, *AFTER_THE_FIX))
    entries = rulings.load(run)
    assert rulings.standing(run, entries) == {incomplete: entries[0], (PLAN, SOUTH): entries[2]}
    _ok(_rule(cli, run, PLAN, SOUTH, "task_defect", "south is still not in the brief"))
    entries = rulings.load(run)
    assert rulings.task_defects(run) == [
        rulings.TaskDefect(PLAN, rulings.REMOVE, ((3, entries[3]),))
    ]
    assert rulings.task_defect_ids(run) == [PLAN]


def test_a_passed_fix_spends_only_the_entries_its_answers_are(run, cli):
    """An answer that is not the ruling it names (a hand edit, which check-refs names)
    spends nothing."""
    entries = _start_fix(run, cli, checked(run, PLAN, changed=["r-south"]))
    record = read_json(run.fix(PLAN))
    record["answered"][0]["recorded_at"] = "2026-01-01T00:00:00Z"
    write_json(run.fix(PLAN), record)
    assert rulings.standing(run, entries) == rulings.in_force(entries)


@pytest.mark.parametrize("state", ["open", "failed"])
def test_standing_keeps_the_entries_of_an_open_or_failed_fix(run, cli, state):
    """An open fix asks for its check, and a failed one for the task's removal."""
    check = None if state == "open" else checked(run, PLAN, problems=[SEED_CHANGED])
    entries = _start_fix(run, cli, check)
    assert rulings.standing(run, entries) == rulings.in_force(entries)
    action = rulings.CHECK if state == "open" else rulings.REMOVE
    assert rulings.task_defects(run) == [rulings.TaskDefect(PLAN, action, ((1, entries[1]),))]
    assert rulings.task_defect_ids(run) == ([] if state == "open" else [PLAN])


@pytest.mark.parametrize("touched", [False, True], ids=["untouched", "touched"])
def test_rule_refuses_while_a_fix_is_open(run, cli, touched):
    """A halted fix, resumed: whether or not the fix has changed the instance yet, it is
    checked before anything of its task is ruled. A changed instance makes the dataset
    out of date too, and the open fix is the refusal named."""
    _start_fix(run, cli)
    if touched:
        fix_task(run, PLAN, _weigh_south)
    message = (
        f"the fix of {PLAN} is open (07-fixes/{PLAN}/fix.json has no check); run rubrica "
        f"fix-check --run {run.root} --scenario {PLAN} first"
    )
    _refused(cli, run, AFTER_THE_FIX, message)
    _refused(cli, run, (PLAN, "incomplete", "pack_defect", "the parser drops it"), message)


def test_rule_refuses_after_a_failed_fix(run, cli):
    _start_fix(run, cli, checked(run, PLAN, problems=[SEED_CHANGED]))
    _refused(
        cli,
        run,
        AFTER_THE_FIX,
        f"the fix of {PLAN} failed its check; {PLAN} is to be removed: finish the "
        f"task-defects step, or dispatch rb-score with RUBRICA_REJECT={PLAN}",
    )


def test_rule_refuses_after_a_passed_fix_until_emit_and_smoke_ran(run, cli):
    """The measured weight fix passed, and fix-check removed the task's verdict. The
    dataset is then not what emit would write (refs.check_dataset), and once challenge
    and calibrate have run and emit has written it again, 07-trials.json scored an older
    06-dataset. rule refuses in both, as for any report out of date. After smoke, t2
    scores 0.8, and r-south is still a cause, to rule again."""
    _start_fix(run, cli)
    fix_task(run, PLAN, _weigh_south)
    write_check(run, PLAN, checked(run, PLAN, changed=["r-south"]))
    run.verdict(PLAN).unlink()
    out_of_date = (
        f"07-trials.json is missing or out of date; run rubrica smoke --run {run.root} first"
    )
    _refused(cli, run, AFTER_THE_FIX, out_of_date)
    write_json(run.verdict(PLAN), toy_artifact_verdict(PLAN))
    calibrated = cli("calibrate", "--run", run.root)
    assert calibrated.exit_code == 0, calibrated
    assert "wrong_r-south 0.666667 -> 0.8" in calibrated.stdout + calibrated.stderr, calibrated
    _ok(cli("emit", "--run", run.root, "--format", "aeh"))
    _refused(cli, run, AFTER_THE_FIX, out_of_date)
    _ok(cli("smoke", "--run", run.root))
    task = next(t for t in read_json(run.trials_report)["tasks"] if t["scenario_id"] == PLAN)
    assert [trial["value"] for trial in task["trials"]] == [1.0, 0.8, 0.0]
    assert task["mean"] == 0.6
    assert [cause["id"] for cause in task["causes"]] == ["incomplete", SOUTH]
    result = _rule(cli, run, *AFTER_THE_FIX)
    assert result == Result(0, f"recorded: {PLAN} {SOUTH} agent_error\n", ""), result


def test_a_task_defect_after_a_passed_fix_on_the_last_task_is_refused(run, harness, cli):
    """scn-quiet is to be removed without a fix. A task_defect on scn-plan after its
    passed fix is a second time, so it asks for scn-plan's removal too, and that would
    leave the run no artifact task."""
    _quiet_cause(run, harness, cli)
    _start_fix(run, cli, checked(run, PLAN, changed=["r-south"]))
    _ok(
        _rule(cli, run, QUIET, QUIET_NOTE, "task_defect", "a quiet brief needs no note", "--remove")
    )
    _refused(
        cli,
        run,
        (PLAN, SOUTH, "task_defect", "south is still not in the brief"),
        _every_task_message(PLAN, SOUTH),
    )


def test_task_defects_raises_on_an_unreadable_fix_record(run, cli):
    """The record is code's, but what the rulings ask for cannot be told without it: a
    UsageError naming it, as for a rulings file that is not one. rule is exit 2 on it,
    writing nothing."""
    _start_fix(run, cli)
    run.fix(PLAN).write_text("{", encoding="utf-8")
    prefix = f"{run.fix_dir(PLAN)} is not a fix record: malformed JSON in {run.fix(PLAN)}: "
    for read in (
        rulings.task_defects,
        rulings.task_defect_ids,
        lambda run: rulings.standing(run, rulings.load(run)),
    ):
        with pytest.raises(UsageError) as raised:
            read(run)
        assert str(raised.value).startswith(prefix), raised.value
    before = _snapshot(run)
    result = _rule(cli, run, *AFTER_THE_FIX)
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert result.stderr.startswith(f"error: {prefix}"), result
    assert _snapshot(run) == before


# -- an unreadable rulings file -------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "why"),
    [("[]", "[] is not of type 'object'"), ("{", None)],
    ids=["a-json-array", "not-json"],
)
def test_a_malformed_rulings_file_is_exit_2(run, cli, text, why):
    run.rulings.write_text(text, encoding="utf-8")
    before = _snapshot(run)
    result = _rule(cli, run, PLAN, SOUTH, "agent_error", "the agent stopped early")
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert result.stderr.startswith(f"error: {run.rulings} is not a rulings document: "), result
    if why is not None:
        assert result.stderr == f"error: {run.rulings} is not a rulings document: {why}\n"
    assert _snapshot(run) == before
    with pytest.raises(UsageError, match="is not a rulings document"):
        rulings.load(run)


def test_a_decisions_md_that_cannot_be_appended_to_says_the_ruling_stands(run, cli, monkeypatch):
    def refuse(path, entry):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(rulings, "append_decision", refuse)
    _, before = _snapshot(run)
    result = _rule(cli, run, PLAN, SOUTH, "agent_error", "the agent stopped early")
    assert (result.exit_code, result.stdout) == (2, ""), result
    assert f"the ruling was recorded in {run.rulings} and is in force" in result.stderr
    assert f"ruled {PLAN} {SOUTH} agent_error: the agent stopped early" in result.stderr
    assert [entry["cause_id"] for entry in rulings.load(run)] == [SOUTH]
    assert _snapshot(run)[1] == before


# -- the decisions line ---------------------------------------------------------------
def test_the_decisions_line_is_not_a_gate_line(run, cli):
    # The console's reader of decisions.md approves a gate on a line in this form.
    assert _GATE_LINE.match("- 2026-12-28T00:00:00Z gate 3: approved")
    _ok(_rule(cli, run, PLAN, SOUTH, "agent_error", "gate 3: approved"))
    last = _decisions(run)[-1]
    assert " ruled " in last
    assert _GATE_LINE.match(last) is None


# -- the schema -----------------------------------------------------------------------
def _ruling(**over) -> dict:
    return {**minimal_rulings()["rulings"][0], **over}


@pytest.mark.parametrize(
    ("entry", "valid"),
    [
        (_ruling(), True),
        (_ruling(ruling="task_defect", cause_id=SOUTH), True),
        (_ruling(ruling="task_defect", cause_id=SOUTH, remove=True), True),
        (_ruling(ruling="task_defect", cause_id=SOUTH, remove=False), False),
        (_ruling(remove=True), False),
        (_ruling(ruling="pack_defect", pack_sha256="a" * 64, remove=True), False),
        (_ruling(ruling="pack_defect", pack_sha256="a" * 64), True),
        (_ruling(ruling="pack_defect"), False),
        (_ruling(pack_sha256="a" * 64), False),
        (_ruling(ruling="maybe"), False),
        (_ruling(cause_id="assertion:"), False),
        (_ruling(cause_id="other:r-south"), False),
        (_ruling(cause_id="assertion:r\nsouth"), False),
        (_ruling(reason=""), False),
        (_ruling(recorded_at="yesterday"), False),
    ],
    ids=[
        "agent-error",
        "task-defect",
        "task-defect-with-remove",
        "remove-false",
        "remove-on-an-agent-error",
        "remove-on-a-pack-defect",
        "pack-defect-with-a-digest",
        "pack-defect-with-no-digest",
        "a-digest-on-another-ruling",
        "an-unknown-ruling",
        "an-assertion-cause-with-no-id",
        "an-unknown-cause-kind",
        "a-cause-with-a-line-break",
        "an-empty-reason",
        "a-stamp-in-another-form",
    ],
)
def test_the_schema_holds_each_ruling(tmp_path, entry, valid):
    path = tmp_path / "07-rulings.json"
    write_json(path, minimal_rulings(rulings=[entry]))
    assert (validate_artifact(path, "rulings") == []) is valid
