"""rulings: a human's ruling on each cause of a failed trial, and 07-rulings.json.

smoke scores each imported trial and lists the causes of each task's scores in
07-trials.json and the failure list, 07-failures.md (trials.py). At gate 4 a
person rules on each cause:

- `agent_error`: the agent was wrong. The task stays as it is.
- `task_defect`: the task is wrong. Only an assertion cause can be a task
  defect: an incomplete run and a validity penalty come from the agent or the
  pack, never from the task's assertions. A first task_defect asks for one fix
  of the task; one made with `--remove` asks for its removal, with no fix
  (task_defects). The fix is recorded under 07-fixes/<sid>/ (fixes.py). A fix
  that fails its check, or a task_defect ruled after a passed fix, asks for the
  task's removal. A removal that would remove every active artifact task of the
  run is refused: no command can finish it yet (removes_every_artifact_task).
- `pack_defect`: the target pack is wrong. The ruling records the pack digest
  (trials.pack_digest), so a later pack can be told from this one.

`rubrica rule --run RUN --scenario SID --cause ID --ruling RULING --reason TEXT
[--remove]` records one (record). 07-rulings.json (schema/rulings-0.1.json)
keeps every ruling in the order it was made and is never rewritten, so a cause
ruled again gets a new entry: the last entry for a (scenario, cause) is the one
in force (in_force). A passed fix spends the rulings it answered: the rulings
that stand are the ones in force less those (standing). Each ruling also gets
one line in decisions.md. check-refs holds gate 4 to the rulings that stand
(refs.check_rulings). `rubrica fix-start` starts a task's one fix only when
fix_refusal finds nothing to refuse; it is code's, and writes no decisions.md
line.

Only a person writes this file, as for waivers.json, so a file that is not a
rulings document is a usage error (exit 2) wherever it is read (load), not a
finding: there is no stage to hand a repair to.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from rubrica import fixes, refs
from rubrica.artifacts import append_decision, read_json, read_json_or_none, write_json
from rubrica.errors import UsageError
from rubrica.manifest import checked_line, read_run_id, utc_stamp
from rubrica.paths import RunPaths
from rubrica.trials import ASSERTION, cause_id, pack_digest, schema_problem

# pack_digest, imported from trials above, is also rulings.pack_digest: one
# implementation, and the digest 07-trials.json records.

SCHEMA_VERSION = "0.1"
# The three rulings a cause can get. The module docstring says what each means.
RULINGS = ("agent_error", "task_defect", "pack_defect")
AGENT_ERROR, TASK_DEFECT, PACK_DEFECT = RULINGS
# The start of every assertion cause id, "assertion:" (trials.cause_id).
_ASSERTION_PREFIX = cause_id(ASSERTION, "")
# What the standing task_defects of a task ask for (task_defects): a fix, the
# check of an open fix, or the task's removal.
FIX, CHECK, REMOVE = "fix", "check", "remove"


@dataclass(frozen=True)
class TaskDefect:
    """What the standing task_defect rulings of one task ask for (task_defects).

    `action` is FIX, CHECK or REMOVE. `rulings` holds each standing task_defect
    entry of the task (names_a_task_defect), with its index in 07-rulings.json,
    in the file's order.
    """

    scenario_id: str
    action: str
    rulings: tuple[tuple[int, dict], ...]


def not_an_assertion_cause(cause: str) -> str:
    """-> why a task_defect ruling on `cause`, a cause that is not an assertion cause, is refused.

    The one text, for rule's refusal and for check-refs' finding on such a
    ruling in 07-rulings.json.
    """
    return (
        f"a task_defect ruling must name an assertion cause; {cause} is not an assertion "
        "cause: it comes from the agent or the pack"
    )


def removes_every_artifact_task(sid: str, cause: str) -> str:
    """-> why rule refuses a task_defect on `sid`'s `cause` that would remove every artifact task.

    A run with no artifact task left has no dataset to smoke, and no command
    clears gate 4 then, so the removal is refused before it starts
    (removal_empties_the_run). The limitations entry it names says what a
    person can do by hand.
    """
    return (
        f"a task_defect ruling on {sid} {cause} would remove every artifact task of the run, "
        'and removing every artifact task is not supported yet; see "The last artifact task '
        'cannot be removed" in docs/design/limitations.md for what to do by hand'
    )


# Why a removal the rulings ask for cannot be made when it would remove every active
# artifact task (removal_empties_the_run), as a failed fix of the last task asks.
# The one text, for check-refs' line on that fix (refs.check_rulings, rule 6c) and
# for the console's removal step, which shows it and refuses to run. The gate-4 brief's
# line on that fix ends with its first clause alone (brief.FIX_FAILED_LAST): the brief's
# open findings give check-refs' whole line beside it.
LAST_TASK_CLAUSE = "removing the last artifact task is not supported yet"
LAST_TASK_UNSUPPORTED = (
    f'{LAST_TASK_CLAUSE}; see "The last artifact task cannot be removed" in '
    "docs/design/limitations.md"
)


def out_of_date(run: RunPaths) -> str:
    """-> what to do when 07-trials.json is missing or is not the report smoke would write now.

    The one text, for rule's refusal: run smoke again, which names what it
    needs first when the dataset is out of date too.
    """
    return f"07-trials.json is missing or out of date; run rubrica smoke --run {run.root} first"


def scored_an_earlier_pack(run: RunPaths) -> str:
    """-> what to do when 07-trials.json was scored with a pack other than the run's now.

    The one text, for rule's refusal and for the end of check-refs' finding on
    a pack_defect in force while the report is of an earlier pack.
    """
    return (
        "07-trials.json scored an earlier target pack; run rubrica calibrate, emit and smoke "
        f"--run {run.root} again first"
    )


def to_rule_again(entry: dict, scored_with: str | None) -> bool:
    """-> whether `entry`, the ruling that stands on a cause the report lists, is to be made again.

    `scored_with` is the pack digest 07-trials.json records. A pack_defect made
    on another pack: the pack has changed since, and the re-score still finds
    the cause, so the ruling no longer says what costs the score. The one test,
    for check-refs' line on such a ruling (refs._ruling_findings) and
    fix-start's refusal while an assertion cause of the task waits for one
    (fix_refusal).
    """
    return entry["ruling"] == PACK_DEFECT and entry["pack_sha256"] != scored_with


def found_after_the_pack_changed(sid: str, cause: str) -> str:
    """-> what to do about a ruling to_rule_again holds: rule `sid`'s `cause` again.

    The one text, for check-refs' line and the start of fix-start's refusal.
    """
    return (
        f"{sid} {cause} was ruled a pack defect, and it is still found after the pack "
        "changed; rule it again"
    )


def removal_started(sid: str, part: str) -> str:
    """-> what to do while `part`, the latest score part, rules `sid` rejected.

    The one text, for rule's refusal and fix-start's, while the removal has
    started (_rejected_by_latest_score): the next propose-seal rejects the task
    whatever is ruled or fixed then.
    """
    return (
        f"the removal of {sid} has started ({part} rules it rejected); finish it with the "
        "task-defects step, or propose-seal and score-seal, before ruling again"
    )


def load(run: RunPaths) -> list[dict]:
    """-> every ruling in 07-rulings.json, in the order made, or [] when the file is absent.

    A file that does not parse, or is not a rulings document by the schema, is
    a UsageError that names it (exit 2), as for waivers.load.
    """
    path = run.rulings
    if not path.exists():
        return []
    why = schema_problem(path, "rulings")
    if why is not None:
        raise UsageError(f"{path} is not a rulings document: {why}")
    return read_json(path)["rulings"]


def in_force(entries: list[dict]) -> dict[tuple[str, str], dict]:
    """-> {(scenario id, cause id): the ruling in force}: the last entry for each pair."""
    return {(entry["scenario_id"], entry["cause_id"]): entry for entry in entries}


def fix_records(run: RunPaths) -> dict[str, dict]:
    """-> {scenario id: its fix record} for each task whose fix has started (fixes.records).

    What a task's rulings ask for depends on its fix, so a record that is not
    one is a UsageError that names it (exit 2), as load's is for a rulings file
    that is not one. check-refs reads the records itself, and names such a
    record as a finding (refs.check_fixes).
    """
    found, unreadable = fixes.records(run)
    if unreadable:
        sid, why = next(iter(unreadable.items()))
        raise UsageError(not_a_fix_record(run, sid, why))
    return found


def not_a_fix_record(run: RunPaths, sid: str, why: str) -> str:
    """-> the text for `sid`'s fix record, which is not one for `why`.

    The one text, for rule's and fix-start's UsageError, and for the refusal of
    a fix dispatch (scripts/dispatch-stage.sh with RUBRICA_FIX).
    """
    return f"{run.fix_dir(sid)} is not a fix record: {why}"


def answers_its_ruling(entries: list[dict], sid: str, answer: dict) -> bool:
    """-> whether `answer`, one of `sid`'s fix record's answered rulings, is the entry it names.

    The entry at its `index` in `entries` must be a task_defect on an
    assertion cause of `sid` (names_a_task_defect), on the answer's cause, with
    its stamp and its reason. 07-rulings.json is never rewritten, so only a
    hand edit of one file or the other makes them differ. The one test, for
    standing and check-refs' rule on a record (refs.check_fixes).
    """
    index = answer["index"]
    if index >= len(entries):
        return False
    entry = entries[index]
    return (
        entry["scenario_id"] == sid
        and names_a_task_defect(entry)
        and entry["cause_id"] == answer["cause_id"]
        and entry["recorded_at"] == answer["recorded_at"]
        and entry["reason"] == answer["reason"]
    )


def standing(
    run: RunPaths, entries: list[dict], *, records: dict[str, dict] | None = None
) -> dict[tuple[str, str], dict]:
    """-> the rulings that stand: the ones in force (in_force), less those a passed fix answered.

    `entries` are the rulings, in the file's order. `records` are the fix
    records by scenario id: fix_records(run)'s when None. A passed fix spends
    each ruling it answered that is still the one in force on its cause
    (answers_its_ruling): its cause, if a re-score still finds it, needs a new
    ruling, and a task_defect ruled then is a second one. A ruling made after
    the fix stands, and so does every ruling an open or a failed fix answered.
    """
    found = fix_records(run) if records is None else records
    spent: set[int] = set()
    for sid, record in found.items():
        if fixes.state(record) != fixes.PASSED:
            continue
        for answer in record["answered"]:
            if answers_its_ruling(entries, sid, answer):
                spent.add(answer["index"])
    last = {(entry["scenario_id"], entry["cause_id"]): i for i, entry in enumerate(entries)}
    return {pair: entries[i] for pair, i in last.items() if i not in spent}


def names_a_task_defect(entry: dict) -> bool:
    """-> whether `entry` rules its task wrong: a task_defect on an assertion cause.

    Read from the ruling alone, by its cause id (trials.cause_id), not from
    07-trials.json. record refuses a task_defect on another cause, so one comes
    only from a hand-edited file: it asks for nothing, and check-refs names it
    while the report lists its cause. What such a ruling asks for, a fix, its
    check or a removal, is the task's, not the entry's (task_defects). The one
    definition, for task_defects, the answers a fix record may hold
    (answers_its_ruling), and check-refs' rules on a task ruled a task defect
    (refs.check_rulings) and on a task_defect rejection
    (refs._task_defect_findings).
    """
    return entry["ruling"] == TASK_DEFECT and entry["cause_id"].startswith(_ASSERTION_PREFIX)


def task_defects(
    run: RunPaths,
    entries: list[dict] | None = None,
    *,
    records: dict[str, dict] | None = None,
) -> list[TaskDefect]:
    """-> what the standing task_defects of each task ask for, sorted by scenario id.

    `entries` are the rulings to read, in the file's order: load(run)'s when
    None. `records` are the fix records by scenario id: fix_records(run)'s when
    None. The standing task_defects of a task are its rulings that stand
    (standing) on its assertion causes (names_a_task_defect), and a task with
    any has a TaskDefect, but for the one case below. It asks for:

    - FIX when the task has no fix record and none of those entries was made
      with `--remove`; REMOVE when one was (`remove: true`);
    - CHECK while its fix is open (fixes.OPEN);
    - REMOVE when its fix failed its check, and when its fix passed: then
      each of them was ruled after the fix, a second time.

    A fix answers what the trials show, so a task that would ask for FIX, and
    none of whose entries names a cause the current 07-trials.json lists
    (refs.trials_report), has no TaskDefect: those causes are history. One
    listed cause is enough for FIX, with every entry. While the report is
    absent or is not a trials report, no cause is taken as gone.

    CHECK and REMOVE are read from the rulings and the records alone: once a
    task ruled a task defect is removed, its causes leave the report, and the
    ruling is still what the removal rests on, and a re-score that no longer
    finds the cause does not undo a fix under way or done. A rulings file that
    is not a rulings document (load) and a fix record that is not one
    (fix_records) are each a UsageError, and a report that cannot be read an
    OSError.
    """
    ruled = load(run) if entries is None else entries
    found = fix_records(run) if records is None else records
    stand = standing(run, ruled, records=found)
    by_task: dict[str, list[tuple[int, dict]]] = {}
    for i, entry in enumerate(ruled):
        sid = entry["scenario_id"]
        if stand.get((sid, entry["cause_id"])) is entry and names_a_task_defect(entry):
            by_task.setdefault(sid, []).append((i, entry))
    listed = _listed_causes(run) if by_task else None
    out: list[TaskDefect] = []
    for sid, pairs in sorted(by_task.items()):
        action = _asks_for(found.get(sid), pairs)
        if (
            action == FIX
            and listed is not None
            and not any((sid, entry["cause_id"]) in listed for _, entry in pairs)
        ):
            continue
        out.append(TaskDefect(sid, action, tuple(pairs)))
    return out


def _listed_causes(run: RunPaths) -> set[tuple[str, str]] | None:
    """-> each (scenario id, cause id) the current 07-trials.json lists, or None.

    None while the report is absent, does not parse or is not a trials report
    (refs.trials_report, as check-refs' rule 3 reads it): then no cause is
    known to be gone. A report that cannot be read is an OSError.
    """
    report = refs.trials_report(run)
    if report is None:
        return None
    return {
        (task["scenario_id"], cause["id"]) for task in report["tasks"] for cause in task["causes"]
    }


def _asks_for(record: dict | None, pairs: list[tuple[int, dict]]) -> str:
    """-> what a task's standing task_defects `pairs` ask for, by its fix `record`."""
    if record is None:
        return REMOVE if any(entry.get("remove") for _, entry in pairs) else FIX
    return CHECK if fixes.state(record) == fixes.OPEN else REMOVE


def task_defect_ids(run: RunPaths) -> list[str]:
    """-> the sorted ids of the scenarios whose task_defects ask for removal (task_defects).

    The one removal set: the tasks to reject with `task_defect`. A task whose
    task_defect asks for a fix is not in it.
    """
    return [defect.scenario_id for defect in task_defects(run) if defect.action == REMOVE]


def _scenario_status(run: RunPaths, sid: str) -> str:
    """-> `sid`'s status in 02-scenarios.json, or `none` when the file has no row for it."""
    doc = read_json_or_none(run.scenarios)
    rows = doc.get("scenarios") if isinstance(doc, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("id") == sid:
            return str(row.get("status"))
    return "none"


def _rejected_by_latest_score(run: RunPaths, sid: str) -> str | None:
    """-> the latest score part, as a path in the run, when it rules `sid` rejected, or None.

    The latest part is 03-score/round-N.json with the highest N. propose-seal
    folds every part into 02-scenarios.json in round order, so while `sid` is
    still active there, a rejection in the latest part is a removal that score
    has made and the seals have not folded in yet. A part that is not a JSON
    object is no ruling here: check-refs names it.
    """
    rounds = run.score_part_rounds()
    if not rounds:
        return None
    path = run.score_part(rounds[-1])
    part = read_json_or_none(path)
    rows = part.get("rulings") if isinstance(part, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        if row.get("scenario_id") == sid and row.get("status") == "rejected":
            return path.relative_to(run.root).as_posix()
    return None


def removal_empties_the_run(
    run: RunPaths, entries: list[dict], *, records: dict[str, dict] | None = None
) -> bool:
    """-> whether the removal set of `entries` holds every active artifact task.

    `entries` are the rulings with a new one last, as record would write them.
    `records` are the fix records, as for task_defects. The removal set is
    task_defect_ids' over them: the tasks whose task_defects ask for removal
    (task_defects). So a first task_defect, which asks for a fix, never empties
    the run; a task_defect after a passed fix, or a failed fix, may. It
    empties the run when it holds every active artifact scenario of
    02-scenarios.json (refs.active_artifact_scenarios). A world model or
    scenario list that cannot be parsed gives no active artifact scenario, so
    nothing is refused here.
    """
    removed = {
        defect.scenario_id
        for defect in task_defects(run, entries, records=records)
        if defect.action == REMOVE
    }
    active = {
        s
        for s, _ in refs.active_artifact_scenarios(
            read_json_or_none(run.world_model), read_json_or_none(run.scenarios)
        )
    }
    return bool(active) and active <= removed


def fix_refusal(run: RunPaths, sid: str) -> str | None:
    """-> why `rubrica fix-start` refuses to start `sid`'s one fix now, or None when it may start.

    The first refusal, in this order:

    1. 07-trials.json is missing or out of date (refs.check_trials), or was
       scored with a pack other than the run's now: rule's texts (out_of_date,
       scored_an_earlier_pack);
    2. `sid` is not a case in 07-trials.json, is not active in
       02-scenarios.json, or is not artifact-bound
       (refs.active_artifact_scenarios);
    3. the latest score part rules it rejected (_rejected_by_latest_score),
       as rule words it (removal_started);
    4. it has a folder under 07-fixes/, whatever its record holds: the folder
       spends the task's one fix;
    5. 06-dataset/ is not what emit would write now (refs.check_dataset):
       rule's out-of-date text again. It comes after the fix, as in record, so
       a fix under way that has changed the instance is named as the fix;
    6. the task has no standing task_defect that asks for a fix
       (task_defects), as when every one it has names a cause 07-trials.json
       no longer lists. When one of them names a listed cause, the fix
       answers them all: the record gives a null cause for each one the
       report does not list (fixes.start);
    7. one was ruled with `--remove`: the task is to be removed without a fix;
    8. an assertion cause of the task, in the report's order, has no ruling
       that stands, or one to be made again (to_rule_again: a pack_defect on
       an earlier pack, while the cause is still found). Either way a
       task_defect ruled on it after the fix would remove the task.
       `incomplete` and a validity cause never wait: neither can be a task
       defect;
    9. a cause of the task has a standing pack_defect ruled on the pack the
       trials were scored with: the pack is fixed first;
    10. the instance is not accepted with a passing calibration: the copy must
        be the task smoke scored. While 06-dataset/ is current (5), each case
        is accepted with a passing calibration (refs.check_dataset's rule 6),
        so this guards the copy behind that refusal.

    A file that does not parse where a person wrote it (load) or a fix record
    that is not one (fix_records) is a UsageError, and a file that cannot be
    read an OSError: exit 2 either way.
    """
    if not run.trials_report.is_file() or refs.check_trials(run):
        return out_of_date(run)
    report = read_json(run.trials_report)
    digest = pack_digest(run)
    if report["pack_sha256"] != digest:
        return scored_an_earlier_pack(run)
    task = next((task for task in report["tasks"] if task["scenario_id"] == sid), None)
    if task is None:
        return f"{sid} is not a case in 07-trials.json"
    status = _scenario_status(run, sid)
    if status != "active":
        return (
            f"{sid} is not active in 02-scenarios.json (status {status}); a fix applies to an "
            "active task only"
        )
    world, scenarios = read_json_or_none(run.world_model), read_json_or_none(run.scenarios)
    if sid not in {s for s, _ in refs.active_artifact_scenarios(world, scenarios)}:
        return f"{sid} is not artifact-bound; a fix applies to an artifact task only"
    started = _rejected_by_latest_score(run, sid)
    if started is not None:
        return removal_started(sid, started)
    if run.fix_dir(sid).is_dir():
        return (
            f"{sid} has had its one fix (07-fixes/{sid}/); a task defect after it removes the task"
        )
    if refs.check_dataset(run):
        return out_of_date(run)
    entries = load(run)
    records = fix_records(run)
    defect = next(
        (d for d in task_defects(run, entries, records=records) if d.scenario_id == sid), None
    )
    if defect is None:
        return f"{sid} has no task_defect ruling to fix"
    if defect.action == REMOVE:
        return f"{sid} is ruled a task defect to remove (--remove); it gets no fix"
    stand = standing(run, entries, records=records)
    after_the_fix = "since a task_defect ruled after the fix removes the task"
    for cause in task["causes"]:
        if cause["kind"] != ASSERTION:
            continue
        entry = stand.get((sid, cause["id"]))
        if entry is None:
            return (
                f"{sid}'s cause {cause['id']} has no ruling; rule every assertion cause of {sid} "
                f"before its fix, {after_the_fix}"
            )
        if to_rule_again(entry, digest):
            return (
                f"{found_after_the_pack_changed(sid, cause['id'])} before its fix, {after_the_fix}"
            )
    for cause in task["causes"]:
        entry = stand.get((sid, cause["id"]))
        if entry is not None and entry["ruling"] == PACK_DEFECT and entry["pack_sha256"] == digest:
            return (
                f"{sid} {cause['id']} is ruled a pack defect; fix the pack first, with rubrica "
                "repack"
            )
    state = _instance_state(run, sid, world, scenarios)
    if state is not None:
        return (
            f"{sid}'s instance is not accepted with a passing calibration ({state}); a fix "
            "starts from the task smoke scored"
        )
    return None


def _instance_state(run: RunPaths, sid: str, world: object, scenarios: object) -> str | None:
    """-> `sid`'s challenge verdict and calibration state, unless they are accept and pass.

    For fix_refusal's last refusal. The challenge verdict is the `verdict` of
    05-verdicts/<sid>.json, or none when there is no such object; the
    calibration state is refs.calibration_states', or missing.
    """
    verdict = read_json_or_none(run.verdict(sid))
    said = verdict.get("verdict") if isinstance(verdict, dict) else None
    said = said if isinstance(said, str) else "none"
    states = {s.scenario_id: s.state for s in refs.calibration_states(run, world, scenarios)}
    calibration = states.get(sid, refs.CALIBRATION_MISSING)
    if said == "accept" and calibration == refs.CALIBRATION_PASS:
        return None
    return f"challenge verdict {said}, calibration {calibration}"


def _refuse_during_a_fix(run: RunPaths, sid: str) -> None:
    """Raise a UsageError while `sid`'s fix is open, or once it failed its check.

    An open fix is checked before anything of its task is ruled: a ruling on it
    then would answer a task the fix may be changing. After a failed check the
    task is to be removed, and a ruling would change nothing but what the
    removal rests on. A record that is not one is a UsageError too
    (fix_records).
    """
    try:
        record = fixes.load(run, sid)
    except fixes.FixUnreadable as exc:
        raise UsageError(not_a_fix_record(run, sid, exc.why)) from exc
    if record is None:
        return
    state = fixes.state(record)
    if state == fixes.OPEN:
        raise UsageError(
            f"the fix of {sid} is open (07-fixes/{sid}/fix.json has no check); run rubrica "
            f"fix-check --run {run.root} --scenario {sid} first"
        )
    if state == fixes.FAILED:
        raise UsageError(
            f"the fix of {sid} failed its check; {sid} is to be removed: finish the "
            f"task-defects step, or dispatch rb-score with RUBRICA_REJECT={sid}"
        )


def record(
    run: RunPaths,
    sid: str,
    cause: str,
    ruling: str,
    reason: str,
    *,
    remove: bool = False,
    now: datetime | None = None,
) -> str:
    """Append one ruling to 07-rulings.json, and a line to decisions.md. -> what rule prints.

    Every check comes before either write, so a refusal (a UsageError, exit 2)
    leaves both files as they were. The ruling and the texts are checked first,
    before anything is read. The reason ends the decisions.md line, and the
    cause is written into it, so each is held to manifest.checked_line. `remove`
    (rule's `--remove`) is for a task_defect only: the entry gains `remove:
    true`, and the task is to be removed without a fix. Then
    07-trials.json must be the report smoke would write now (refs.check_trials)
    and must have been scored with the run's pack as it is now (its
    `pack_sha256` is pack_digest), `sid` one of its tasks and active in
    02-scenarios.json, not ruled rejected by the latest score part
    (_rejected_by_latest_score), with no open fix and no failed one
    (_refuse_during_a_fix), and 06-dataset/ must be what emit would write now
    (refs.check_dataset): after a passed fix it is not, until the task is
    challenged, calibrated and emitted again, and smoke has scored it. `cause` must
    be one of the task's causes. A task_defect must name an assertion cause,
    and must leave the run an active artifact task (removal_empties_the_run,
    with the new entry).

    07-rulings.json is written first, then the line is appended. When the append
    fails, the ruling is recorded and in force, and the UsageError says so and
    gives the line to add by hand.
    """
    if ruling not in RULINGS:
        raise UsageError(f"unknown ruling {ruling!r}; expected one of {', '.join(RULINGS)}")
    text = checked_line(reason, "rule's reason (--reason)")
    # Only checked: the cause is matched as given. A cause id in 07-trials.json
    # holds no CR or LF, but may hold another line break.
    checked_line(cause, "rule's cause (--cause)")
    if remove and ruling != TASK_DEFECT:
        raise UsageError("rule's --remove applies to a task_defect ruling only")
    if not run.trials_report.is_file() or refs.check_trials(run):
        raise UsageError(out_of_date(run))
    report = read_json(run.trials_report)
    # check_trials does not compare the pack: after a repack that moved no score,
    # 06-dataset and the report still agree, but the trials were scored with the
    # old pack, and a pack_defect would record a digest they were not scored with.
    digest = pack_digest(run)
    if report["pack_sha256"] != digest:
        raise UsageError(scored_an_earlier_pack(run))
    task = next((task for task in report["tasks"] if task["scenario_id"] == sid), None)
    if task is None:
        raise UsageError(f"{sid} is not a case in 07-trials.json")
    # A removal that stopped after the seals leaves the task rejected while
    # 07-trials.json still lists it. A ruling on it would change nothing but whether
    # its task_defect rejection still has a ruling in force (refs._task_defect_findings).
    status = _scenario_status(run, sid)
    if status != "active":
        raise UsageError(
            f"{sid} is not active in 02-scenarios.json (status {status}); a ruling applies "
            "to an active task only"
        )
    # A removal that stopped after score wrote its part and before propose-seal:
    # the next propose-seal rejects the task whatever ruling is then in force.
    started = _rejected_by_latest_score(run, sid)
    if started is not None:
        raise UsageError(removal_started(sid, started))
    _refuse_during_a_fix(run, sid)
    # check_trials compares the report with 06-dataset, not 06-dataset with the
    # run: after a passed fix, the dataset holds the task as it was until it is
    # emitted again, and the report scores that. Before the cause check, which
    # reads that report.
    if refs.check_dataset(run):
        raise UsageError(out_of_date(run))
    found = next((entry for entry in task["causes"] if entry["id"] == cause), None)
    if found is None:
        ids = ", ".join(entry["id"] for entry in task["causes"]) or "none"
        raise UsageError(f"{sid} has no cause {cause} in 07-trials.json; its causes are {ids}")
    if ruling == TASK_DEFECT and found["kind"] != ASSERTION:
        raise UsageError(not_an_assertion_cause(cause))
    # Through load, so a malformed file is refused before anything is added to it.
    entries = load(run)
    stamp = utc_stamp(now)
    entry = {
        "scenario_id": sid,
        "cause_id": cause,
        "ruling": ruling,
        **({"remove": True} if remove else {}),
        "reason": text,
        "recorded_at": stamp,
        "pack_sha256": digest if ruling == PACK_DEFECT else None,
    }
    if ruling == TASK_DEFECT and removal_empties_the_run(run, [*entries, entry]):
        raise UsageError(removes_every_artifact_task(sid, cause))
    entries.append(entry)
    write_json(
        run.rulings,
        {"schema_version": SCHEMA_VERSION, "run_id": read_run_id(run), "rulings": entries},
    )
    ruled = f"{ruling} --remove" if remove else ruling
    line = f"- {stamp} ruled {sid} {cause} {ruled}: {text}"
    try:
        append_decision(run.decisions, line)
    except OSError as exc:
        # As in waivers.record: the file a gate reads is written first, and a
        # failed append must not read as "nothing happened".
        raise UsageError(
            f"the ruling was recorded in {run.rulings} and is in force, but {run.decisions} "
            f"could not be appended to: {exc}. Add this line by hand: {line}"
        ) from exc
    return f"recorded: {sid} {cause} {ruled}"
