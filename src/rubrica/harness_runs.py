"""harness_runs: import agent-eval-harness run folders into a run, as trials.

An operator runs agents on 06-dataset/ with agent-eval-harness. Each harness
run writes a run folder:

- `run_result.json`, whose `per_case` has an entry for each case the run
  selected: its `exit_code` (-1 for a timeout), and `error`, `error_class`,
  `duration_s`, `cost_usd` and `token_usage` when the harness wrote them;
- `collection.json`, with an entry for each case that collect copied files
  for: the number of files under each declared output path, `_modified` (the
  number of changed files it copied), and `_unlistable` (the paths it could
  not copy);
- `cases/<case_id>/`, with the case's copy of `input.yaml`, the harness's own
  logs, the files under each declared output, and `_modified/`.

A case id is the name of the dataset case folder, so the case of
06-dataset/cases/<sid>/ is cases/<sid>/ in a run folder. A trial is one case of
one run folder, and its id is the run folder's name, the harness's run id. The
harness has no trials inside one run: each repeat of a case is a run folder of
its own.

smoke imports run folders in three steps, and only the last writes anything:

1. find_run_folders takes each PATH that is a run folder (a folder with a
   regular run_result.json and a cases/ folder) alone, and otherwise the run
   folders directly inside it, by name. A PATH with no run folder, a run
   folder name that cannot be a trial id, and two run folders with one name
   (compared as paths.segment_key compares ids) are a UsageError, exit 2.
2. plan_import reads every run folder and changes nothing. A run_result.json
   or collection.json that is missing, is not JSON or has the wrong shape is a
   UsageError, exit 2, and a file it cannot read, one whose path is longer
   than the disk opens included, is an OSError, exit 2. Each case folder is
   then, in name order: skipped, when it is not a case of 06-dataset/,
   run_result.json does not list it, or it is a link (one note per run folder
   names them); a finding, when it has no input.yaml (the harness did not run
   the case, which the target pack's files can cause) or one that is not byte
   for byte the dataset case's (the agent answered another input); or a
   planned trial. A duration_s, cost_usd or token_usage that holds a number
   that is not finite (NaN, an infinity, an int too large for a float) is null
   in its trial.json, which is standard JSON.
3. write_import copies each planned trial into 07-trials/<tid>/<sid>/: the
   files under files/, at their paths in the harness case folder, and then
   trial.json (schema/trial-0.1.json). Each trial id's folder is built aside
   and then moved into place, so a copy that fails leaves the old trial whole.
   A trial id imported before is replaced whole, with a note: by the run
   folder of that name that plan_import read, even when no case of it is a
   trial, so the old trial is not scored beside the new folder's findings.

trial.json records the case the trial answered: the sha256 of its input.yaml,
and case_digests, the sha256 of each file of the case but annotations.yaml, as
06-dataset/index.json lists them at import. The harness keeps only input.yaml
of the case, so the other files can only be digested as they are then.
trials.read_stored holds the trial to both, and to the case files only while
the index can be used. The harness's text that trial.json copies (error,
error_class and the _unlistable paths) passes through _text, so a lone
surrogate, which json.loads gives for a `\\ud800` escape, is written escaped
and cannot stop the write.

A planned trial's files are the ones the harness's score.py gives a judge: for
each declared output path that collection.json lists for the case, in its
order, every regular file under it, links skipped, in sorted order, each at its
path relative to the harness case folder. The harness copies a declared output
that is one file into a folder of that name, so `report.md` is stored as
`report.md/report.md`, as score.py has it. Then each regular file under
_modified/, as `_modified/<rel>`, except a `rel` that starts with `.work`,
`subagents` or `hooks`, which score.py prunes. No file is read through a link,
and a FIFO is never opened for a blocking read.

A planned trial is unscorable when the import already knows the judge would not
run on it. trial.json records the first reason that applies: the harness
recorded an error or an error class for the case; collection.json lists paths
the harness could not collect; a declared output path leaves the case folder
(it is absolute, has a `..` part or a NUL, or resolves outside it or to the
case folder itself, as `.` and `""` do), whose files are not copied;
collection.json counts other than the number of files found under a declared
output; a file name that is not UTF-8, which trial.json cannot hold; a
file name with a control character, which trial.json's schema refuses; or two
file names that differ only in case, which a disk that ignores case stores as
one file. A file of the last three reasons is not copied (of two names that
differ only in case, the second), and plan_import finds each, so none stops
write_import half way. A timeout, exit code -1 with no error, is scored,
as the harness's own rollouts score it.

The findings are on 07-trials/<tid>/<sid>, with the pointer "". The notes are
lines a caller prints to stderr.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rubrica import refs
from rubrica.artifacts import NOT_JSON_ERRORS, temp_affixes, write_json
from rubrica.emit_aeh import ANNOTATIONS, INPUT
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.paths import RunPaths, is_safe_segment, safe_segment, segment_key
from rubrica.refs import finite_number

SCHEMA_VERSION = "0.1"
# The layer of every finding of the import: smoke imports the trials.
LAYER = "smoke"
RUN_RESULT = "run_result.json"
COLLECTION = "collection.json"
CASES = "cases"
# collection.json's two keys in a case's entry that are not declared output paths.
MODIFIED = "_modified"
UNLISTABLE = "_unlistable"
# The paths under _modified/ that score.py prunes, by a string prefix: so
# `hooksX.md` is pruned too.
PRUNED = (".work", "subagents", "hooks")
# A control character: _shown shows one as \xNN, and trial.json's schema refuses one in a path.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _is_text(value: Any) -> bool:
    return isinstance(value, str)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _is_object(value: Any) -> bool:
    return isinstance(value, dict)


# The per_case fields a trial records beside exit_code. Each is null in trial.json
# when the harness wrote none, and otherwise must be what is named here.
_CASE_FIELDS: dict[str, tuple[Callable[[Any], bool], str]] = {
    "error": (_is_text, "text"),
    "error_class": (_is_text, "text"),
    "duration_s": (_is_number, "a number"),
    "cost_usd": (_is_number, "a number"),
    "token_usage": (_is_object, "an object"),
}
# The fields of _CASE_FIELDS that hold numbers. One that holds a number that is
# not finite (_not_finite) is null in trial.json too.
_NUMERIC_FIELDS = ("duration_s", "cost_usd", "token_usage")


@dataclass(frozen=True)
class PlannedFile:
    """One file of a planned trial, at its path relative to the harness case folder."""

    path: str
    data: bytes


@dataclass(frozen=True)
class PlannedTrial:
    """One trial plan_import read and checked: its files, and the trial.json to write."""

    trial_id: str
    scenario_id: str
    files: tuple[PlannedFile, ...]
    record: dict[str, Any]


@dataclass
class ImportPlan:
    """What plan_import found: the trials to write, the findings, and the notes for stderr.

    `trial_ids` names each run folder that was read, in order: each replaces
    its trial id's folder, whether or not a case of it is a trial.
    """

    trials: list[PlannedTrial] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    trial_ids: list[str] = field(default_factory=list)


def find_run_folders(paths: Sequence[Path]) -> list[Path]:
    """-> the harness run folders of `paths`, each PATH's in name order, the PATHs in order.

    A folder that two PATHs both give, by its resolved path, is taken once. Each
    is named as the PATH names it. A UsageError for a PATH with no run folder,
    for a run folder name that is not a safe path segment, and for two run
    folders whose names are one trial id.
    """
    folders: list[Path] = []
    seen: set[Path] = set()
    by_name: dict[str, Path] = {}
    for path in map(Path, paths):
        found = (
            [path] if _is_run_folder(path) else [p for p in _children(path) if _is_run_folder(p)]
        )
        if not found:
            raise UsageError(
                f"{path} holds no harness run folder (a folder with {RUN_RESULT} and {CASES}/)"
            )
        for folder in found:
            real = folder.resolve()
            if real in seen:
                continue
            seen.add(real)
            if not is_safe_segment(folder.name):
                raise UsageError(
                    f"the harness run folder name {folder.name!r} cannot be a trial id: use "
                    "letters, digits, '.', '_' and '-', starting with a letter or digit"
                )
            first = by_name.setdefault(segment_key(folder.name), folder)
            if first is not folder:
                raise UsageError(
                    f"two harness run folders are named {first.name}: {first} and {folder}; "
                    "each trial needs its own run id"
                )
            folders.append(folder)
    return folders


def plan_import(run: RunPaths, paths: Sequence[Path]) -> ImportPlan:
    """-> the import of the run folders of `paths` into `run`, read and checked; nothing written.

    A UsageError for find_run_folders' refusals, and for a run_result.json or a
    collection.json that is missing, is not JSON or has the wrong shape. An
    OSError for a file that cannot be read.
    """
    plan = ImportPlan()
    sids = set(run.scenario_ids_with_cases())
    cases: dict[str, tuple[bytes | None, dict[str, str] | None]] = {}
    for folder in find_run_folders(paths):
        _plan_folder(run, folder, sids, cases, plan)
    return plan


def case_digests(run: RunPaths, sid: str) -> dict[str, str] | None:
    """-> {rel: sha256} for each file of the case `sid` but annotations.yaml, as index.json has it.

    `rel` is the file's path in the case folder, `cases/<sid>/<rel>` in
    06-dataset/index.json, and the sha256 is the one the index records. These
    are the files the harness gives the agent: annotations.yaml holds the task
    and the seed for the judge, which the agent never sees, and a change to the
    task's assertions rewrites that file alone. The one reading, for the import
    and for trials.read_stored.

    None when the index cannot be used (refs._dataset_index), which tells it
    apart from a case with no file listed. check_dataset names such an index,
    and the fix is to emit again, so neither caller compares the case files
    then: the import records no case_sha256, and read_stored skips the check.
    """
    index, _ = refs._dataset_index(run)
    if index is None:
        return None
    prefix = f"cases/{sid}/"
    return {
        rel.removeprefix(prefix): digest
        for rel, digest in sorted(index["files"].items())
        if rel.startswith(prefix) and rel != f"{prefix}{ANNOTATIONS}"
    }


def write_import(run: RunPaths, plan: ImportPlan) -> list[str]:
    """Write each trial of `plan` under 07-trials/, and -> the notes, one line each.

    Each trial id's folder is built aside, under a temporary name in 07-trials/,
    and then moved into place: a trial id imported before is replaced whole,
    with a note. Any error removes what was built aside and leaves the old
    trial as it was. A run folder with no trial to write still replaces its
    trial id's folder: the folder imported before is removed, with the note.
    """
    by_id: dict[str, list[PlannedTrial]] = {trial_id: [] for trial_id in plan.trial_ids}
    for trial in plan.trials:
        by_id.setdefault(trial.trial_id, []).append(trial)
    notes: list[str] = []
    for trial_id, trials in by_id.items():
        target = run.trials_dir / safe_segment(trial_id)
        replaces = target.exists() or target.is_symlink()
        if trials:
            _write_trial_id(run, target, trials)
        elif replaces:
            _remove_trial_id(target)
        if replaces:
            notes.append(f"note: trial {trial_id} replaces the one imported before")
    return notes


# -- reading a run folder --------------------------------------------------------
def _plan_folder(
    run: RunPaths,
    folder: Path,
    sids: set[str],
    cases: dict[str, tuple[bytes | None, dict[str, str] | None]],
    plan: ImportPlan,
) -> None:
    """Add the trials, findings and note of one run folder to `plan`.

    `cases` holds each dataset case's input.yaml and case_digests once they are
    read, for the next run folder.
    """
    trial_id = folder.name
    plan.trial_ids.append(trial_id)
    per_case = _read_record(folder / RUN_RESULT).get("per_case")
    if not isinstance(per_case, dict):
        raise _unusable(folder / RUN_RESULT, "its per_case is not an object")
    collection = _read_record(folder / COLLECTION)
    skipped: list[str] = []
    for case in _case_folders(folder / CASES):
        sid = case.name
        # A case folder that is a link is not read: what it points at is not the
        # run folder's, as for a _modified/ that is a link.
        if case.is_symlink() or sid not in sids or sid not in per_case:
            skipped.append(sid)
            continue
        entry = _case_entry(folder / RUN_RESULT, sid, per_case[sid])
        counts, unlistable = _collected(folder / COLLECTION, sid, collection.get(sid, {}))
        where = run.trial_dir(trial_id, sid)
        data = read_regular(case / INPUT)
        if data is None:
            error = entry["error"]
            said = f" ({_one_line(error)})" if error else ""
            message = (
                f"trial {trial_id} of {sid} has no {INPUT}: the harness did not run the "
                f"case{said}; if the target pack's files cause it, fix the pack with rubrica "
                "repack and rubrica emit --format aeh first; then run the case again and "
                "import it"
            )
            plan.findings.append(Finding(where, LAYER, "", message))
            continue
        if sid not in cases:
            cases[sid] = (read_regular(run.dataset_case(sid) / INPUT), case_digests(run, sid))
        dataset_input, digests = cases[sid]
        if data != dataset_input:
            message = (
                f"trial {trial_id} of {sid} answered a different {INPUT} than "
                f"06-dataset/cases/{sid}/{INPUT}; run the case again and import it"
            )
            plan.findings.append(Finding(where, LAYER, "", message))
            continue
        files, unscorable = _files(case, counts, unlistable, entry)
        record = {
            "schema_version": SCHEMA_VERSION,
            "trial_id": trial_id,
            "scenario_id": sid,
            "source": str(folder.resolve()),
            **entry,
            "input_sha256": _sha256(data),
            "files": [{"path": f.path, "sha256": _sha256(f.data)} for f in files],
            "unscorable": unscorable,
        }
        # No case_sha256 while index.json cannot be used, so the trial is held
        # to its input.yaml only. smoke writes no such plan: check_dataset
        # names the index first, and smoke then imports nothing.
        if digests is not None:
            record["case_sha256"] = dict(digests)
        plan.trials.append(PlannedTrial(trial_id, sid, files, record))
    if skipped:
        plan.notes.append(
            f"note: {folder}: skipped {len(skipped)} case folder(s) that are not imported: "
            f"{', '.join(skipped)}"
        )


def _files(
    case: Path, counts: dict[str, int], unlistable: list[str], entry: dict[str, Any]
) -> tuple[tuple[PlannedFile, ...], str | None]:
    """-> (the files score.py gives the judge for `case`, in its order; why it would not run).

    A path two declared outputs both hold is listed once, where it first comes,
    as in score.py's dict.
    """
    root = case.resolve()
    files: dict[str, bytes] = {}
    leaves = mismatch = None
    for key, count in counts.items():
        declared, top = Path(key), case / key
        # The key as a reason shows it: on one line, and "" for the empty key.
        shown = _shown(key) or '""'
        # `..` is refused as written too: a path that resolves inside only
        # through a link would, as a stored path, climb out of files/.
        if declared.is_absolute() or ".." in declared.parts or not _inside(top, root):
            leaves = leaves or f"the declared output {shown} leaves the case folder"
            continue
        kept = [(p.relative_to(case).as_posix(), data) for p, data in _regular_files(top)]
        if len(kept) != count and mismatch is None:
            mismatch = (
                f"{COLLECTION} counts {count} file(s) under {shown}, and the run folder holds "
                f"{len(kept)}"
            )
        for rel, data in kept:
            files.setdefault(rel, data)
    modified = case / MODIFIED
    # A _modified/ that is a link is not read: what it points at is not the case's.
    if not modified.is_symlink():
        for path, data in _regular_files(modified):
            rel = path.relative_to(modified).as_posix()
            if not rel.startswith(PRUNED):
                files.setdefault(f"{MODIFIED}/{rel}", data)
    lost = None
    if unlistable:
        lost = f"{COLLECTION} lists paths the harness could not collect: {', '.join(unlistable)}"
    named = _drop_unstorable(files)
    reasons = (_harness_error(entry), lost, leaves, mismatch, named)
    unscorable = next((reason for reason in reasons if reason), None)
    return tuple(PlannedFile(rel, data) for rel, data in files.items()), unscorable


def _inside(top: Path, root: Path) -> bool:
    """Whether `top` resolves to a path inside the case folder `root`, and not to `root` itself.

    A key of "." or "" is the case folder itself, input.yaml and all, and so is
    a key that is a link to it: none is a declared output inside it. A key with
    a NUL is no path the disk can look up, and resolve raises ValueError for it.
    """
    try:
        real = top.resolve()
    except ValueError:
        return False
    return real != root and real.is_relative_to(root)


def _drop_unstorable(files: dict[str, bytes]) -> str | None:
    """Drop from `files` each path the store cannot hold; -> why the first went, or None.

    A path that is not UTF-8 cannot be written into trial.json, a UTF-8 file:
    on Linux, os.listdir gives each byte of a name that is not UTF-8 as a lone
    surrogate. A path with a control character, which macOS and Linux hold in
    a name, is one trial.json's schema refuses. Of two paths that differ only
    in case, the second is dropped: a disk that ignores case, as macOS's does,
    stores the two as one file, and the record would list a file the disk no
    longer holds. Each is found here, before anything is written.
    """
    why = None
    seen: dict[str, str] = {}
    for rel in list(files):
        if not _is_utf_8(rel):
            reason = f"the file name {_shown(rel)} is not UTF-8, so it cannot be stored"
        elif _CONTROL.search(rel):
            reason = (
                f"the file name {_shown(rel)} holds a control character, so it cannot be stored"
            )
        elif (first := seen.setdefault(rel.casefold(), rel)) != rel:
            reason = (
                f"the file names {first} and {rel} differ only in case, and a disk "
                "that ignores case stores them as one file"
            )
        else:
            continue
        del files[rel]
        why = why or reason
    return why


def _text(value: str) -> str:
    """-> `value`, the harness's text, with each lone surrogate in it escaped, as `\\udfff`.

    json.loads gives a `\\ud800` escape in the harness's JSON as a lone
    surrogate, which UTF-8 cannot encode, so trial.json could not hold it and
    its write would raise. Every other character is kept.
    """
    return value.encode("utf-8", "backslashreplace").decode("utf-8")


def _is_utf_8(text: str) -> bool:
    """-> whether `text` encodes as UTF-8: it holds no lone surrogate."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _shown(rel: str) -> str:
    """-> `rel` with each byte of it that is not UTF-8, and each control character, as \\xNN.

    A control character (U+0000 to U+001F, and U+007F) would put a NUL, a line
    break or a terminal escape into a finding, which is one line of text.
    """
    try:
        raw = rel.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        text = rel.encode("utf-8", "backslashreplace").decode("utf-8")
    else:
        text = raw.decode("utf-8", "backslashreplace")
    return _CONTROL.sub(lambda match: f"\\x{ord(match.group()):02x}", text)


def _harness_error(entry: dict[str, Any]) -> str | None:
    """-> why a case the harness recorded an error or an error class for is not scored, or None.

    The harness's own rollouts count a case as an infrastructure error when
    either is set, and do not score it.
    """
    error, error_class = entry["error"], entry["error_class"]
    if not error and not error_class:
        return None
    text = "the harness recorded an error for this case"
    if error_class:
        text += f" (error_class {error_class})"
    if error:
        text += f": {_one_line(error)}"
    return text


def _regular_files(top: Path) -> list[tuple[Path, bytes]]:
    """-> (path, bytes) for every regular file under `top`, in sorted order, links skipped.

    score.py's walk: `sorted(top.rglob("*"))`, which does not go into a linked
    folder. [] for a `top` that does not exist or is not a folder.
    """
    found = []
    for path in sorted(top.rglob("*")):
        data = read_regular(path)
        if data is not None:
            found.append((path, data))
    return found


def _case_entry(path: Path, sid: str, value: Any) -> dict[str, Any]:
    """-> the fields of `sid`'s per_case entry that a trial records, or a UsageError."""
    if not isinstance(value, dict):
        raise _unusable(path, f"its per_case entry for {sid} is not an object")
    exit_code = value.get("exit_code")
    if not isinstance(exit_code, int) or isinstance(exit_code, bool):
        raise _unusable(path, f"its per_case entry for {sid} has no integer exit_code")
    entry: dict[str, Any] = {"exit_code": exit_code}
    for key, (check, what) in _CASE_FIELDS.items():
        found = value.get(key)
        if found is not None and not check(found):
            raise _unusable(
                path, f"the {key} of its per_case entry for {sid} is not {what} or null"
            )
        if key in _NUMERIC_FIELDS and _not_finite(found):
            found = None
        entry[key] = _text(found) if isinstance(found, str) else found
    return entry


def _not_finite(value: Any) -> bool:
    """Whether `value`, or a value inside it, is a number that is not finite (refs.finite_number).

    The harness writes run_result.json with json.dump, which writes NaN and
    Infinity, and Python's json reads them. Standard JSON has neither, and
    trial.json is standard JSON, so a field that holds one is not copied as it
    is: it is null, as when the harness wrote none. An int too large for a
    float is not finite either. Fixed here, at the import, and not in
    artifacts.canonical_bytes, which every writer uses.
    """
    if isinstance(value, dict):
        return any(_not_finite(item) for item in value.values())
    if isinstance(value, list):
        return any(_not_finite(item) for item in value)
    return _is_number(value) and not finite_number(value)


def _collected(path: Path, sid: str, value: Any) -> tuple[dict[str, int], list[str]]:
    """-> ({declared output path: count}, the paths not collected) of `sid`'s entry."""
    if not isinstance(value, dict):
        raise _unusable(path, f"its entry for {sid} is not an object")
    counts: dict[str, int] = {}
    for key, count in value.items():
        if key == UNLISTABLE:
            if not isinstance(count, list) or not all(isinstance(p, str) for p in count):
                raise _unusable(path, f"its {UNLISTABLE} for {sid} is not a list of strings")
        elif not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise _unusable(path, f"its count of {key} for {sid} is not a whole number")
        elif key != MODIFIED:
            counts[key] = count
    return counts, [_text(lost) for lost in value.get(UNLISTABLE, [])]


def _read_record(path: Path) -> dict[str, Any]:
    """-> the JSON object in the harness file `path`, or a UsageError that says what is wrong."""
    data = read_regular(path)
    if data is None:
        there = path.exists() or path.is_symlink()
        raise _unusable(path, "it is not a regular file" if there else "it is missing")
    try:
        document = json.loads(data.decode("utf-8"))
    except NOT_JSON_ERRORS as exc:
        raise _unusable(path, f"it is not JSON: {_one_line(str(exc))}") from exc
    if not isinstance(document, dict):
        raise _unusable(path, "it is not a JSON object")
    return document


def _unusable(path: Path, why: str) -> UsageError:
    return UsageError(
        f"{path}: {why}; the harness wrote no usable run record here, so collect the run "
        "again or leave the folder out"
    )


def read_regular(path: Path) -> bytes | None:
    """-> the bytes of the regular file at `path`, or None: no file, a link, a FIFO, a folder.

    The one reader of a harness file, and under read_trial_file of a stored
    trial's file (trials.py). The approach of pack._read_regular: open with
    O_NONBLOCK, then fstat what was opened, so a FIFO never blocks the open or
    the read. O_NOFOLLOW makes a link at `path` fail the open, so no link is
    followed. A folder on the path that is a file (ENOTDIR) is no file too.
    Any other error, an unreadable file above all, is raised. That includes a
    path longer than the disk opens (ENAMETOOLONG): a harness file the walk
    listed is there, and one Rubrica cannot read stops the import, exit 2,
    rather than being left out of the trial unseen.
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ELOOP, errno.ENOTDIR):
            return None
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read()
    finally:
        os.close(fd)


def read_trial_file(path: Path) -> bytes | None:
    """-> read_regular of a file a stored trial.json names, or None when it cannot be there.

    A path with a NUL (ValueError), or one the disk refuses as too long
    (ENAMETOOLONG), is a stored file that is not there, so smoke and check-refs
    report the trial's stored files as changed: exit 1, never exit 2. A
    trial.json edited since the import can name one: its schema counts a name
    part in characters, and a disk counts a name in its own units, so a path
    the schema accepts can still be one the disk refuses. A harness file is
    read with read_regular instead, which raises: the walk listed it, so it is
    there, and the import cannot read it. Any other error is raised here too.
    """
    try:
        return read_regular(path)
    except ValueError:
        return None
    except OSError as exc:
        if exc.errno == errno.ENAMETOOLONG:
            return None
        raise


def _is_run_folder(path: Path) -> bool:
    """Whether `path` is a folder with a regular run_result.json and a cases/ folder."""
    try:
        regular = stat.S_ISREG((path / RUN_RESULT).lstat().st_mode)
    except OSError:
        return False
    return regular and (path / CASES).is_dir()


def _children(path: Path) -> list[Path]:
    """-> the entries directly inside `path`, sorted, or [] when it is not a folder."""
    if not path.is_dir():
        return []
    try:
        return sorted(path.iterdir())
    except OSError as exc:
        raise UsageError(f"cannot read {path}: {exc}") from exc


def _case_folders(cases: Path) -> list[Path]:
    """-> the folders in a run folder's cases/, by name."""
    try:
        return [p for p in sorted(cases.iterdir()) if p.is_dir()]
    except OSError as exc:
        raise UsageError(f"cannot read {cases}: {exc}") from exc


# -- writing ---------------------------------------------------------------------
def _write_trial_id(run: RunPaths, target: Path, trials: list[PlannedTrial]) -> None:
    """Build the folder of one trial id aside, with each of its trials, and move it to `target`."""
    run.trials_dir.mkdir(parents=True, exist_ok=True)
    prefix, suffix = temp_affixes(target.name)
    staging = run.trials_dir / f"{prefix}import.{secrets.token_hex(8)}{suffix}"

    def staged(path: Path) -> Path:
        return staging / path.relative_to(target)

    try:
        staging.mkdir()
        for trial in trials:
            files = staged(run.trial_files(trial.trial_id, trial.scenario_id))
            files.mkdir(parents=True)
            for planned in trial.files:
                path = files / planned.path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(planned.data)
            write_json(staged(run.trial(trial.trial_id, trial.scenario_id)), trial.record)
        _move_in(target, staging)
    except BaseException:
        _remove(staging)
        raise


def _remove_trial_id(target: Path) -> None:
    """Remove the folder of a trial id: renamed aside first, so no listing reads it as a trial.

    A removal that fails leaves it under a temporary name, as _move_in leaves
    an old copy.
    """
    prefix, suffix = temp_affixes(target.name)
    aside = target.parent / f"{prefix}old.{secrets.token_hex(8)}{suffix}"
    os.rename(target, aside)
    with contextlib.suppress(OSError):
        _remove(aside)


def _move_in(target: Path, staging: Path) -> None:
    """Make the folder `staging` the folder `target`, by the swap emit makes for 06-dataset/.

    The old `target`, when there is one, is renamed aside, and `staging` is
    renamed in. If the second rename fails, the old one is renamed back. Only
    then is the old copy removed. A removal that fails leaves it under a
    temporary name, which no listing reads as a trial. A rename back that fails
    is a UsageError that says where the old trial is.
    """
    if not (target.exists() or target.is_symlink()):
        os.rename(staging, target)
        return
    prefix, suffix = temp_affixes(target.name)
    aside = target.parent / f"{prefix}old.{secrets.token_hex(8)}{suffix}"
    os.rename(target, aside)
    try:
        os.rename(staging, target)
    except BaseException:
        try:
            os.rename(aside, target)
        except OSError as exc:
            raise UsageError(
                f"smoke could not put the old trial back in {target}: {exc}. The old trial is "
                f"in {aside}; move it back to {target.name} by hand"
            ) from exc
        raise
    with contextlib.suppress(OSError):
        _remove(aside)


def _remove(path: Path) -> None:
    """Remove the file or folder at `path`, if there is one. A link is removed, not followed."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _one_line(text: str) -> str:
    """-> `text` with each run of white space as one space: one finding is one line."""
    return " ".join(text.split())
