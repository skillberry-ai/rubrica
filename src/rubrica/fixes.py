"""fixes: the one fix of a task ruled a task defect at gate 4, and its record in 07-fixes/.

A first task_defect on a task's assertion cause asks for one fix of the task
(rulings.task_defects). The fix lives in the run, under 07-fixes/<sid>/:

- `fix.json` (schema/fix-0.1.json), the record: each task_defect ruling it
  answers, with the cause that ruling named as 07-trials.json listed it, the
  sha256 of each file of the copy, and the check, null until it is made;
- `before/`, a byte copy of each of the instance's BEFORE_FILES that exists
  and of its challenge verdict, as VERDICT.

`rubrica fix-start` writes the folder under the temporary name
07-fixes/.<sid>.tmp and renames it last, so 07-fixes/<sid>/ is always a whole
record, and the folder itself spends the task's one fix. `rubrica fix-check`
records the check. Neither is a stage: the record is code's, and check-refs
holds it to what it says (refs.check_fixes).

A fix is open while its check is null, passed when the check is ok, and failed
otherwise (state). This module reads the record; it imports nothing from
rulings or refs, which read it.
"""

from __future__ import annotations

from rubrica.artifacts import read_json
from rubrica.errors import UsageError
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
# The start of every assertion cause id (trials.cause_id), which a fix answers.
_ASSERTION_PREFIX = "assertion:"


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


def state(record: dict) -> str:
    """-> OPEN while `record` has no check, PASSED when its check is ok, FAILED otherwise."""
    check = record["check"]
    if check is None:
        return OPEN
    return PASSED if check["ok"] else FAILED


def named_ids(record: dict) -> list[str]:
    """-> the assertion id of each cause the fix answers, in the record's order.

    A fix may change or remove these assertions of task.json, and no other.
    """
    return [answer["cause_id"].removeprefix(_ASSERTION_PREFIX) for answer in record["answered"]]
