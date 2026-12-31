"""fixes: the one fix of a task ruled a task defect at gate 4, and its record in 07-fixes/.

A first task_defect on a task's assertion cause asks for one fix of the task
(rulings.task_defects). The fix lives in the run, under 07-fixes/<sid>/:

- `fix.json` (schema/fix-0.1.json), the record: each task_defect ruling it
  answers, with the cause that ruling named as 07-trials.json listed it, the
  sha256 of each file of the copy, and the check, null until it is made;
- `before/`, a byte copy of each of the instance's BEFORE_FILES that exists
  and of its challenge verdict, as VERDICT.

`rubrica fix-start` writes the folder (start) under the temporary name
07-fixes/.<sid>.tmp and renames it last, so 07-fixes/<sid>/ is always a whole
record, and the folder itself spends the task's one fix. It starts only when
rulings.fix_refusal finds nothing to refuse. `rubrica fix-check` records the
check (check): it holds the fix to its shape (check_problems), and a failure
puts the copy back (restore). Neither is a stage: the record is code's, and
check-refs holds it to what it says (refs.check_fixes). Neither writes a
decisions.md line: the record is the fix's history.

A fix is open while its check is null, passed when the check is ok, and failed
otherwise (state). This module writes and reads the record; it imports nothing
from rulings or refs, which read it. So fix-check gathers check-refs' findings
on the instance itself, and hands them to check as text (instance_findings).
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from rubrica.artifacts import read_json, sha256_of, write_bytes_atomic, write_json
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.manifest import utc_stamp
from rubrica.paths import RunPaths, is_safe_segment, list_dir

# The instance files a fix copies under before/ when it starts, each that exists.
BEFORE_FILES = ("seed.json", "task.json", "reference_a.json", "reference_b.json", "rationale.md")
# The name of the copy of the task's challenge verdict, 05-verdicts/<sid>.json, under before/.
VERDICT = "verdict.json"
# The files an rb-instantiate member writes in its instance folder: a tool
# instance's expected.json, and the artifact instance's BEFORE_FILES. After a
# failed fix the instance is the copy again, with no own file the copy lacks;
# after a passed fix it is what the check recorded.
OWN_FILES = (
    "seed.json",
    "expected.json",
    "task.json",
    "reference_a.json",
    "reference_b.json",
    "rationale.md",
)
# A fix's three states (state).
OPEN, PASSED, FAILED = "open", "passed", "failed"
SCHEMA_VERSION = "0.1"
# The start of every assertion cause id (trials.cause_id), which a fix answers.
_ASSERTION_PREFIX = "assertion:"
# task.json's two lists of assertions, in the order the check reads them.
_LISTS = ("required", "forbidden")
# check_problems' rule 1.
SEED_CHANGED = "seed.json changed; a fix keeps the seed byte for byte"


class FixUnreadable(Exception):
    """A folder under 07-fixes/ whose fix.json is missing, does not parse, or fails its schema.

    `why` says which, on one line.
    """

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


def fixed_ids(run: RunPaths) -> list[str]:
    """-> the sorted scenario ids with a folder under 07-fixes/: each task whose fix has started.

    A name that is not a safe path segment is skipped, and with it fix-start's
    temporary folder, whose name starts with a dot: it is no record until it is
    renamed. A folder that cannot be read is a UsageError (exit 2).
    """
    folder = run.fixes_dir
    try:
        return sorted(p.name for p in list_dir(folder) if p.is_dir() and is_safe_segment(p.name))
    except OSError as exc:
        # list_dir converts the failure to list the folder; this is the narrower
        # shape of a folder that lists but whose child cannot be stat'ed.
        raise UsageError(f"cannot read run directory: {folder} ({exc})") from exc


def load(run: RunPaths, sid: str) -> dict | None:
    """-> `sid`'s fix record, or None when 07-fixes/<sid>/ does not exist.

    A folder whose fix.json is missing, does not parse, or is not a fix record
    by the schema raises FixUnreadable, with the first problem. A file that
    cannot be opened is an OSError (exit 2).
    """
    # trials imports refs, which imports this module, so importing it at module
    # scope would be a load-time cycle.
    from rubrica.trials import schema_problem

    if not run.fix_dir(sid).is_dir():
        return None
    path = run.fix(sid)
    why = schema_problem(path, "fix")
    if why is not None:
        raise FixUnreadable(why)
    return read_json(path)


def records(run: RunPaths) -> tuple[dict[str, dict], dict[str, str]]:
    """-> ({sid: record} for each record under 07-fixes/, {sid: why} for each that is not one).

    Both in scenario id order (fixed_ids). A record that is not one is load's
    FixUnreadable, kept here as its `why`, so a caller can name it and go on
    (refs.check_fixes) or refuse (rulings).
    """
    found: dict[str, dict] = {}
    unreadable: dict[str, str] = {}
    for sid in fixed_ids(run):
        try:
            record = load(run, sid)
        except FixUnreadable as exc:
            unreadable[sid] = exc.why
            continue
        if record is not None:
            found[sid] = record
    return found, unreadable


def valid_records(run: RunPaths) -> dict[str, dict]:
    """-> {sid: record} for each record under 07-fixes/ that is one, in scenario id order.

    records' first half: the records check-refs' gate-4 rules read
    (refs.check_rulings, which takes records whole, to name the others too).
    gate-brief's gate 4 and run-summary read the records through this, so the
    three agree on what a task's fix has done. A record that is not one is left
    out, so it spends no ruling (rulings.standing), and check-refs names it
    (refs.check_fixes). A folder that cannot be listed is a UsageError, and a
    file that cannot be read an OSError (exit 2), as for records.
    """
    found, _ = records(run)
    return found


def start(
    run: RunPaths,
    sid: str,
    answered: list[tuple[int, dict]],
    *,
    now: datetime | None = None,
) -> Path:
    """Write `sid`'s fix record and its copy, which starts the task's one fix. -> the record's path.

    `answered` holds (the entry's index in 07-rulings.json, the entry) for each
    standing task_defect ruling of the task, in the file's order, as
    rulings.TaskDefect.rulings does. Each answer's `cause` is copied from the
    task's causes in 07-trials.json, or is null for a cause it does not list:
    a re-score lost that cause, and the fix answers its ruling all the same.
    The caller has found nothing to refuse (rulings.fix_refusal): the task has
    no folder under 07-fixes/, and at least one answered cause is listed, which
    rulings.task_defects asks of a fix.

    A leftover 07-fixes/.<sid>.tmp, from a start that halted, is cleared
    first. Under that name it writes before/, a byte copy of each of the
    instance's BEFORE_FILES that exists and of its challenge verdict as
    VERDICT, and then fix.json, with the sha256 of each copy and a null check.
    It renames the folder to 07-fixes/<sid>/ last. A file that cannot be read
    or written is an OSError (exit 2), and the temporary folder is cleared
    again, so no record of the task is left. A 07-fixes/ that the start made
    may stay, empty.
    """
    # trials imports refs, which imports this module, as for load.
    from rubrica.trials import pack_digest

    report = read_json(run.trials_report)
    causes = {
        cause["id"]: cause
        for task in report["tasks"]
        if task["scenario_id"] == sid
        for cause in task["causes"]
    }
    folder = run.fix_dir(sid)
    temporary = folder.with_name(f".{folder.name}.tmp")
    _clear(temporary)
    try:
        before = temporary / "before"
        before.mkdir(parents=True)
        digests: dict[str, str] = {}
        for name, source in _copied(run, sid):
            if source.is_file():
                shutil.copyfile(source, before / name)
                digests[name] = sha256_of(before / name)
        record = {
            "schema_version": SCHEMA_VERSION,
            "scenario_id": sid,
            "started_at": utc_stamp(now),
            "pack_sha256": pack_digest(run),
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
            "check": None,
        }
        write_json(temporary / "fix.json", record)
        temporary.rename(folder)
    except BaseException:
        # Best effort: the error raised is the one to report.
        with contextlib.suppress(OSError):
            _clear(temporary)
        raise
    return run.fix(sid)


def _copied(run: RunPaths, sid: str) -> list[tuple[str, Path]]:
    """-> (name under before/, the file it copies) for each file a fix copies, present or not."""
    return [
        *((name, run.instance_dir(sid) / name) for name in BEFORE_FILES),
        (VERDICT, run.verdict(sid)),
    ]


def _clear(path: Path) -> None:
    """Remove `path` if it is there: a folder with what it holds, a file or a link."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.is_symlink() or path.exists():
        path.unlink()


def state(record: dict) -> str:
    """-> OPEN while `record` has no check, PASSED when its check is ok, FAILED otherwise."""
    check = record["check"]
    if check is None:
        return OPEN
    return PASSED if check["ok"] else FAILED


def named_ids(record: dict) -> list[str]:
    """-> the assertion id of each cause the fix answers, in the record's order.

    A fix may change or remove these assertions of task.json, and no other. An
    answer whose cause is null names its assertion too: a person ruled it a
    task defect.
    """
    return [answer["cause_id"].removeprefix(_ASSERTION_PREFIX) for answer in record["answered"]]


def to_check(run: RunPaths, sid: str) -> dict:
    """-> `sid`'s fix record, when `rubrica fix-check` has something to do with it.

    That is an open fix, to check (check), or a failed one whose instance or
    verdict is not the copy, to put back again (restore). Each other case is
    a UsageError (exit 2), with nothing written:

    - a scenario id that is not a safe path segment, or no folder under
      07-fixes/ for it: it has no open fix;
    - a record that is not one (load's FixUnreadable), in the words rule and
      fix-start give it;
    - a copy under before/ whose sha256 is not the one the record gives, or
      that is gone: the instance would be held to a copy fix-start did not
      make, or put back from one;
    - a fix checked already: passed, or failed with the copy in place. A fix
      is checked once.

    A file that cannot be read is an OSError (exit 2).
    """
    try:
        record = load(run, sid) if is_safe_segment(sid) else None
    except FixUnreadable as exc:
        raise UsageError(f"{run.fix_dir(sid)} is not a fix record: {exc.why}") from exc
    if record is None:
        raise UsageError(f"{sid} has no open fix; run rubrica fix-start first")
    for name, digest in record["before"].items():
        copy = run.fix_before(sid) / name
        if not copy.is_file():
            why = "it is gone"
        elif sha256_of(copy) != digest:
            why = "its sha256 changed"
        else:
            continue
        raise UsageError(
            f"07-fixes/{sid}/before/{name} is not the copy fix-start made ({why}); the fix "
            "cannot be checked against it"
        )
    found = state(record)
    if found == OPEN or (found == FAILED and not _is_the_copy(run, sid)):
        return record
    raise UsageError(_checked_once(sid, record))


def _checked_once(sid: str, record: dict) -> str:
    """-> fix-check's refusal of `sid`'s fix, which `record` holds checked."""
    stamp = record["check"]["checked_at"]
    return f"the fix of {sid} was checked at {stamp} ({state(record)}); it is checked once"


def check_problems(run: RunPaths, sid: str, record: dict) -> tuple[list[str], list[str], list[str]]:
    """-> (the problems, the named assertions changed, those removed) of `sid`'s fix in `record`.

    The instance as it is now against its copy under before/, by these rules,
    each problem in this order:

    1. seed.json is the copy's bytes (SEED_CHANGED). JSON that parses the same
       with other bytes fails.
    2. Each key of task.json other than `required` and `forbidden` is the
       copy's: none is changed, added or removed.
    3. No assertion is added to either list: an id the copy's list does not
       have, a second one of an id, an id moved from one list to the other,
       and an entry with no id, named by its list and place (`required[3]`).
    4. Each assertion the fix does not name (named_ids) is in its list, equal
       to the copy's, and the ones it does not name keep the copy's order in
       each list.
    5. Each named assertion whose answer's cause is a 07-trials.json entry
       changed or was removed. One whose answer has a null cause may stay as
       it was: the re-score had lost that cause, so it may change but need
       not.

    A task.json that is gone or does not parse is one problem after rule 1,
    and rules 2 to 5 are not read. Equal is equal JSON: an object's keys in any
    order, a list's items in theirs, and 1 told from 1.0. The changed and
    removed ids are in the record's order; a named assertion moved to the
    other list is removed, and added. Rule 6, the findings of validate and
    check-refs on the instance, is check's. The copy is the task accepted with
    a passing calibration, so it is read as it is. A file that cannot be read
    is an OSError.
    """
    problems: list[str] = []
    before = run.fix_before(sid)
    if not _same_file(run.seed(sid), before / "seed.json"):
        problems.append(SEED_CHANGED)
    task, why = _read_task(run.artifact_task(sid))
    if why is not None:
        problems.append(f"task.json is not JSON: {why}")
        return problems, [], []
    copy = read_json(before / "task.json")
    new = task if isinstance(task, dict) else {}
    for key in sorted((copy.keys() | new.keys()) - set(_LISTS)):
        if key not in copy or key not in new or not _equal(copy[key], new[key]):
            problems.append(f"task.json's {key} changed; a fix changes only the named assertions")
    # Each assertion of the copy, by id: its list and itself.
    was = {item["id"]: (name, item) for name in _LISTS for item in _items(copy, name)}
    # Each assertion of the task that is in its copy's list, the first of its id.
    kept: dict[str, Any] = {}
    order: dict[str, list[str]] = {name: [] for name in _LISTS}
    for name in _LISTS:
        items = new.get(name)
        for k, item in enumerate(items if isinstance(items, list) else []):
            aid = item.get("id") if isinstance(item, dict) else None
            if not isinstance(aid, str):
                problems.append(f"task.json adds assertion {name}[{k}]; a fix adds nothing")
            elif aid in kept or aid not in was or was[aid][0] != name:
                problems.append(f"task.json adds assertion {aid}; a fix adds nothing")
            else:
                kept[aid] = item
                order[name].append(aid)
    named = list(dict.fromkeys(named_ids(record)))
    for name in _LISTS:
        unnamed = [item["id"] for item in _items(copy, name) if item["id"] not in named]
        stayed = [aid for aid in unnamed if aid in kept]
        now = [aid for aid in order[name] if aid in stayed]
        moved = {was_at for was_at, now_at in zip(stayed, now, strict=True) if was_at != now_at}
        for aid in unnamed:
            if aid not in kept or aid in moved or not _equal(was[aid][1], kept[aid]):
                problems.append(f"assertion {aid} changed, but no answered ruling names it")
    causes = {
        answer["cause_id"].removeprefix(_ASSERTION_PREFIX): answer["cause"]
        for answer in record["answered"]
    }
    changed: list[str] = []
    removed: list[str] = []
    for aid in named:
        if aid not in was:
            continue
        if aid not in kept:
            removed.append(aid)
        elif not _equal(was[aid][1], kept[aid]):
            changed.append(aid)
        elif causes[aid] is not None:
            problems.append(f"assertion {aid} is named by the fix's rulings but did not change")
    return problems, changed, removed


def _read_task(path: Path) -> tuple[Any, str | None]:
    """-> (the JSON at `path`, None), or (None, why it is not JSON) for check_problems.

    Read as read_json reads an artifact, but `why` names no path, since the
    record keeps it. A file that cannot be read is an OSError.
    """
    if not path.exists() and not path.is_symlink():
        return None, "it is gone"
    if not path.is_file():
        return None, "it is not a file"
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return None, "it is not UTF-8 text"
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, str(exc)
    except RecursionError:
        return None, "it is nested too deep to read"


def _items(task: dict, name: str) -> list[dict]:
    """-> the assertions of `task`'s list `name` that are objects with a string id."""
    items = task.get(name)
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and isinstance(item.get("id"), str)]


def _equal(a: Any, b: Any) -> bool:
    """-> whether `a` and `b` are the same JSON: keys in any order, and 1 told from 1.0 and true."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def check(
    run: RunPaths,
    sid: str,
    *,
    instance_findings: list[str],
    now: datetime | None = None,
) -> dict:
    """Check `sid`'s open fix and record the check in its fix.json. -> the check.

    The problems are check_problems', then `instance_findings`: the findings
    of validate and check-refs on the files of the instance, as lines
    (instance_findings), which fix-check gathers, so this module imports no
    refs. `after` is the sha256 of each own file that exists, as it was
    checked, before any restore.

    - A failure writes the failed record first, then puts the copy back
      (restore). A check that halts in the restore leaves a failed fix whose
      instance or verdict is not all the copy, each file whole: the fix's or
      the copy's. check-refs names each such file, the verdict too, and one
      that does not parse as well, and the next fix-check puts the copy back
      again (to_check). So an open fix is never one whose instance this check
      has touched, and an untouched open fix is one whose dispatch changed
      nothing. The other order would let a halt after the last own file went
      back leave an open fix that looks untouched, which would be dispatched
      again: a second fix.
    - A pass removes the task's challenge verdict, 05-verdicts/<sid>.json,
      first, then writes the record. The verdict's copy stays under before/.
      Its answers are for the task before the fix, so emit cannot carry the
      task until challenge judges it again. A check that halts in between
      leaves an open fix with no verdict, which check-refs names as open, and
      the next check passes it again, since the instance is as it was (no
      verdict is under it), and writes the record. The other order would
      leave a passed record beside the old verdict, which nothing removes,
      since a fix is checked once.

    to_check's refusals are UsageErrors here too, with nothing written, and so
    is a failed fix to put back: it is checked already. A file that cannot be
    read or written is an OSError.
    """
    record = to_check(run, sid)
    if state(record) != OPEN:
        raise UsageError(_checked_once(sid, record))
    problems, changed, removed = check_problems(run, sid, record)
    problems += instance_findings
    after = {
        name: sha256_of(path)
        for name in OWN_FILES
        if (path := run.instance_dir(sid) / name).is_file()
    }
    record["check"] = {
        "ok": not problems,
        "checked_at": utc_stamp(now),
        "problems": problems,
        "changed": changed,
        "removed": removed,
        "after": after,
    }
    if not problems:
        run.verdict(sid).unlink(missing_ok=True)
    write_json(run.fix(sid), record)
    if problems:
        restore(run, sid)
    return record["check"]


def restore(run: RunPaths, sid: str) -> None:
    """Put `sid`'s copy back: the instance and its challenge verdict as the fix found them.

    Each file under before/ goes back to its place byte for byte, and each own
    file the copy lacks is removed, so the instance is the copy again
    (untouched) and the removal finds the task accepted with a passing
    calibration. Each file is written whole (artifacts.write_bytes_atomic): to
    a temporary file beside its place, which then replaces it, so a restore
    that halts leaves each file the fix's or the copy's, never part of one. A
    link at a file's place is replaced, and a folder there removed, not
    written through. A file that cannot be read or written is an OSError.
    """
    before = run.fix_before(sid)
    for name, place in _places(run, sid):
        copy = before / name
        if place.is_dir() and not place.is_symlink():
            _clear(place)
        if copy.is_file():
            write_bytes_atomic(place, copy.read_bytes(), make_parents=False)
        else:
            _clear(place)


def _places(run: RunPaths, sid: str) -> list[tuple[str, Path]]:
    """-> (name under before/, its place) for each own file, then the challenge verdict."""
    return [
        *((name, run.instance_dir(sid) / name) for name in OWN_FILES),
        (VERDICT, run.verdict(sid)),
    ]


def untouched(run: RunPaths, sid: str) -> bool:
    """-> whether `sid`'s instance is still the copy under before/.

    True when each own file (OWN_FILES) the copy holds is a file of the same
    bytes, and no own file exists that the copy lacks. A link is not an own
    file of the same bytes. The challenge verdict is not an own file, so it is
    not read, and neither is the record.

    It answers for an open fix: fix-check writes a failed record before it
    puts the copy back (check), so nothing but the fix's dispatch changes the
    instance while the fix is open. An untouched open fix is one whose
    dispatch changed nothing, or did not run, and is dispatched again; one
    that is not untouched is checked as it stands. A failed fix may be
    untouched once its copy is back, and is not open. A file that cannot be
    read is an OSError.
    """
    before = run.fix_before(sid)
    return all(_same_file(run.instance_dir(sid) / name, before / name) for name in OWN_FILES)


def _is_the_copy(run: RunPaths, sid: str) -> bool:
    """-> whether `sid`'s instance and its challenge verdict are the copy: what restore leaves."""
    verdict = _same_file(run.verdict(sid), run.fix_before(sid) / VERDICT)
    return verdict and untouched(run, sid)


def _same_file(path: Path, copy: Path) -> bool:
    """-> whether `path` is a file (not a link) of `copy`'s bytes, or is absent as `copy` is."""
    if not (copy.exists() or copy.is_symlink()):
        return not (path.exists() or path.is_symlink())
    return path.is_file() and not path.is_symlink() and path.read_bytes() == copy.read_bytes()


def in_instance(run: RunPaths, sid: str, path: Path) -> bool:
    """-> whether `path` is under 04-instances/<sid>/: a file of the instance, not the folder."""
    return run.instance_dir(sid) in Path(path).parents


def instance_findings(run: RunPaths, sid: str, findings: Iterable[Finding]) -> list[str]:
    """-> each of `findings` on a file under `sid`'s instance folder, as a line, for check.

    In their order, each once, and with each path in the run named from the
    run root, in the message too (_from_the_run), so the record does not say
    where the run sits: `[refs] 04-instances/<sid>/task.json#/required/1:
    MESSAGE`. A finding on
    the folder itself is not on a file of it, and a waived finding is no
    problem, as it sets no exit code.
    """
    lines: list[str] = []
    for finding in findings:
        if finding.waived or not in_instance(run, sid, finding.artifact):
            continue
        where = Path(finding.artifact).relative_to(run.root).as_posix()
        if finding.pointer:
            where = f"{where}#{finding.pointer}"
        lines.append(f"[{finding.layer}] {where}: {_from_the_run(run, finding.message)}")
    return list(dict.fromkeys(lines))


def _from_the_run(run: RunPaths, message: str) -> str:
    """-> `message` with each path in the run named from the run root, and the root as `.`.

    A check-refs or validate message on an instance file names the file it
    read by its full path (`malformed JSON in /.../04-instances/<sid>/task.json:
    ...`, `missing artifact: ...`). Only the run root is stripped: these
    messages name no path outside the run, and a JSON pointer such as
    `/areas/1/name` looks like one, so no other text is touched.
    """
    root = re.escape(str(run.root))
    message = re.sub(rf"{root}/", "", message)
    return re.sub(rf"{root}(?![\w.-])", ".", message)
