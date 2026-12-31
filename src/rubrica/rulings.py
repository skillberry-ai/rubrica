"""rulings: a human's ruling on each cause of a failed trial, and 07-rulings.json.

smoke scores each imported trial and lists the causes of each task's scores in
07-trials.json and the failure list, 07-failures.md (trials.py). At gate 4 a
person rules on each cause:

- `agent_error`: the agent was wrong. The task stays as it is.
- `task_defect`: the task is wrong, and it is removed. Only an assertion cause
  can be a task defect: an incomplete run and a validity penalty come from the
  agent or the pack, never from the task's assertions. A task_defect that would
  remove every active artifact task of the run is refused: no command can
  finish that removal yet (removes_every_artifact_task).
- `pack_defect`: the target pack is wrong. The ruling records the pack digest
  (trials.pack_digest), so a later pack can be told from this one.

`rubrica rule --run RUN --scenario SID --cause ID --ruling RULING --reason TEXT`
records one (record). 07-rulings.json (schema/rulings-0.1.json) keeps every
ruling in the order it was made and is never rewritten, so a cause ruled again
gets a new entry: the last entry for a (scenario, cause) is the one in force
(in_force). Each ruling also gets one line in decisions.md. check-refs holds
gate 4 to the rulings in force (refs.check_rulings).

Only a person writes this file, as for waivers.json, so a file that is not a
rulings document is a usage error (exit 2) wherever it is read (load), not a
finding: there is no stage to hand a repair to.
"""

from __future__ import annotations

from datetime import datetime

from rubrica import refs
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
    clears gate 4 then, so the removal is refused before it starts. The
    limitations entry it names says what a person can do by hand.
    """
    return (
        f"a task_defect ruling on {sid} {cause} would remove every artifact task of the run, "
        'and removing every artifact task is not supported yet; see "The last artifact task '
        'cannot be ruled a task defect" in docs/design/limitations.md for what to do by hand'
    )


def scored_an_earlier_pack(run: RunPaths) -> str:
    """-> what to do when 07-trials.json was scored with a pack other than the run's now.

    The one text, for rule's refusal and for the end of check-refs' finding on
    a pack_defect in force while the report is of an earlier pack.
    """
    return (
        "07-trials.json scored an earlier target pack; run rubrica calibrate, emit and smoke "
        f"--run {run.root} again first"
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


def removes_its_task(entry: dict) -> bool:
    """-> whether `entry` is a task defect to remove: a task_defect on an assertion cause.

    Read from the ruling alone, by its cause id (trials.cause_id), not from
    07-trials.json. record refuses a task_defect on another cause, so one comes
    only from a hand-edited file: it removes nothing, and check-refs names it
    while the report lists its cause. The one definition, for task_defect_ids
    and check-refs' rule that a task defect is removed (refs.check_rulings).
    """
    return entry["ruling"] == TASK_DEFECT and entry["cause_id"].startswith(_ASSERTION_PREFIX)


def task_defect_ids(run: RunPaths) -> list[str]:
    """-> the sorted ids of the scenarios with a task defect to remove (removes_its_task) in force.

    Read from 07-rulings.json alone, not from 07-trials.json: once a task ruled
    a task defect is removed, its causes leave the report, and the ruling is
    still what the removal rests on. A re-score that no longer finds the cause
    does not undo the ruling either. A task_defect in force on a cause that is
    not an assertion cause is left out.
    """
    return sorted(
        {sid for (sid, _), entry in in_force(load(run)).items() if removes_its_task(entry)}
    )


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


def _empties_the_run(run: RunPaths, entries: list[dict], sid: str, cause: str) -> bool:
    """-> whether a task_defect on `sid`'s `cause`, after `entries`, removes every artifact task.

    The removal set is task_defect_ids' after the new ruling: the scenarios with
    a task defect to remove (removes_its_task) in force. It empties the run when
    it holds every active artifact scenario of 02-scenarios.json
    (refs.active_artifact_scenarios). A world model or scenario list that cannot
    be parsed gives no active artifact scenario, so nothing is refused here.
    """
    new = {"scenario_id": sid, "cause_id": cause, "ruling": TASK_DEFECT}
    removed = {s for (s, _), entry in in_force([*entries, new]).items() if removes_its_task(entry)}
    active = {
        s
        for s, _ in refs.active_artifact_scenarios(
            read_json_or_none(run.world_model), read_json_or_none(run.scenarios)
        )
    }
    return bool(active) and active <= removed


def record(
    run: RunPaths,
    sid: str,
    cause: str,
    ruling: str,
    reason: str,
    *,
    now: datetime | None = None,
) -> str:
    """Append one ruling to 07-rulings.json, and a line to decisions.md. -> what rule prints.

    Every check comes before either write, so a refusal (a UsageError, exit 2)
    leaves both files as they were. The ruling and the texts are checked first,
    before anything is read. The reason ends the decisions.md line, and the
    cause is written into it, so each is held to manifest.checked_line. Then
    07-trials.json must be the report smoke would write now (refs.check_trials)
    and must have been scored with the run's pack as it is now (its
    `pack_sha256` is pack_digest), `sid` one of its tasks and active in
    02-scenarios.json, not ruled rejected by the latest score part
    (_rejected_by_latest_score), and `cause` one of the task's causes. A
    task_defect must name an assertion cause, and must leave the run an active
    artifact task (_empties_the_run).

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
    if not run.trials_report.is_file() or refs.check_trials(run):
        raise UsageError(
            f"07-trials.json is missing or out of date; run rubrica smoke --run {run.root} first"
        )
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
        raise UsageError(
            f"the removal of {sid} has started ({started} rules it rejected); finish it with "
            "the task-defects step, or propose-seal and score-seal, before ruling again"
        )
    found = next((entry for entry in task["causes"] if entry["id"] == cause), None)
    if found is None:
        ids = ", ".join(entry["id"] for entry in task["causes"]) or "none"
        raise UsageError(f"{sid} has no cause {cause} in 07-trials.json; its causes are {ids}")
    if ruling == TASK_DEFECT and found["kind"] != ASSERTION:
        raise UsageError(not_an_assertion_cause(cause))
    # Through load, so a malformed file is refused before anything is added to it.
    entries = load(run)
    if ruling == TASK_DEFECT and _empties_the_run(run, entries, sid, cause):
        raise UsageError(removes_every_artifact_task(sid, cause))
    stamp = utc_stamp(now)
    entries.append(
        {
            "scenario_id": sid,
            "cause_id": cause,
            "ruling": ruling,
            "reason": text,
            "recorded_at": stamp,
            "pack_sha256": digest if ruling == PACK_DEFECT else None,
        }
    )
    write_json(
        run.rulings,
        {"schema_version": SCHEMA_VERSION, "run_id": read_run_id(run), "rulings": entries},
    )
    line = f"- {stamp} ruled {sid} {cause} {ruling}: {text}"
    try:
        append_decision(run.decisions, line)
    except OSError as exc:
        # As in waivers.record: the file a gate reads is written first, and a
        # failed append must not read as "nothing happened".
        raise UsageError(
            f"the ruling was recorded in {run.rulings} and is in force, but {run.decisions} "
            f"could not be appended to: {exc}. Add this line by hand: {line}"
        ) from exc
    return f"recorded: {sid} {cause} {ruling}"
