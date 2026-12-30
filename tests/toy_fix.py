"""A task's one fix at gate 4, written as `rubrica fix-start` and `rubrica fix-check` write it.

write_fix writes 07-fixes/<sid>/ as fix-start does: a byte copy under
`before/` of each instance file of fixes.BEFORE_FILES that exists and of the
task's challenge verdict (as `before/verdict.json`), and fix.json
(schema/fix-0.1.json), which records each answered ruling, the cause it named
as 07-trials.json lists it, and the sha256 of each copy. The folder is written
under the temporary name 07-fixes/.<sid>.tmp and renamed last, so
07-fixes/<sid>/ is always a whole record. A test can then hold check-refs and
`rubrica rule` to a fix before the commands exist.

checked is the check fix-check records for the instance as it is now, and
write_check puts one into a record. fix_task edits a task.json as the fix
dispatch's model would.
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from rubrica import fixes, trials
from rubrica.artifacts import read_json, write_json
from rubrica.paths import RunPaths

STARTED = "2026-12-30T09:00:00Z"
CHECKED = "2026-12-30T10:00:00Z"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_fix(
    run: RunPaths,
    sid: str,
    *,
    answered: Iterable[tuple[int, dict]],
    check: dict | None = None,
) -> Path:
    """Write `sid`'s fix record and its copy, as fix-start does. -> the record's path.

    `answered` holds (the entry's index in 07-rulings.json, the entry) for each
    ruling the fix answers, as rulings.TaskDefect.rulings does. Each entry's
    cause is copied from 07-trials.json, or is None for a cause it does not
    list. `check` is the record's `check`: None for an open fix, or what
    checked gives.
    """
    report = read_json(run.trials_report)
    causes = {
        cause["id"]: cause
        for task in report["tasks"]
        if task["scenario_id"] == sid
        for cause in task["causes"]
    }
    temporary = run.fixes_dir / f".{sid}.tmp"
    before = temporary / "before"
    before.mkdir(parents=True)
    sources = [(name, run.instance_dir(sid) / name) for name in fixes.BEFORE_FILES]
    sources.append((fixes.VERDICT, run.verdict(sid)))
    digests: dict[str, str] = {}
    for name, source in sources:
        if source.is_file():
            shutil.copyfile(source, before / name)
            digests[name] = _sha256(source)
    record: dict[str, Any] = {
        "schema_version": "0.1",
        "scenario_id": sid,
        "started_at": STARTED,
        "pack_sha256": trials.pack_digest(run),
        "answered": [
            {
                "index": index,
                "cause_id": entry["cause_id"],
                "reason": entry["reason"],
                "recorded_at": entry["recorded_at"],
                "cause": causes.get(entry["cause_id"]),
            }
            for index, entry in answered
        ],
        "before": digests,
        "check": check,
    }
    write_json(temporary / "fix.json", record)
    temporary.rename(run.fix_dir(sid))
    return run.fix(sid)


def checked(
    run: RunPaths,
    sid: str,
    *,
    problems: Iterable[str] = (),
    changed: Iterable[str] = (),
    removed: Iterable[str] = (),
) -> dict:
    """-> the check fix-check records for `sid`'s instance as it is now.

    It passes when there is no problem. `after` holds the sha256 of each own
    file of the instance (fixes.OWN_FILES) that exists.
    """
    problems = list(problems)
    after = {
        name: _sha256(path)
        for name in fixes.OWN_FILES
        if (path := run.instance_dir(sid) / name).is_file()
    }
    return {
        "ok": not problems,
        "checked_at": CHECKED,
        "problems": problems,
        "changed": list(changed),
        "removed": list(removed),
        "after": after,
    }


def write_check(run: RunPaths, sid: str, check: dict) -> None:
    """Record `check` in `sid`'s fix record, as fix-check does once it has checked."""
    record = read_json(run.fix(sid))
    record["check"] = check
    write_json(run.fix(sid), record)


def fix_task(run: RunPaths, sid: str, edit: Callable[[dict], Any]) -> None:
    """Apply `edit` to `sid`'s task.json, as the fix dispatch's model would.

    `edit` changes the task, read as a dict, in place; the task is written back.
    """
    task = read_json(run.artifact_task(sid))
    edit(task)
    write_json(run.artifact_task(sid), task)
