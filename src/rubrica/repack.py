"""repack: replace a run's target pack after intake.

intake copies a target pack into the run's 00-pack/ and records the sha256 of
each file it copied in the manifest's pack.files. check-refs reports a copy
that differs from that record, and `intake --run` refuses a run that already
has a 00-pack/. `rubrica repack --run RUN --pack DIR --reason TEXT` is the one
way to change the pack after intake, for example after a fix to the pack's
parser. It replaces the copy, rewrites the record, and says why in
decisions.md. `rubrica calibrate --run` then runs the gate again, and its
change notes say which scores moved (calibrate_stage.change_notes).

repack() works in the order manifest.set_limit works in: every check comes
before any change to 00-pack/, the manifest or decisions.md, and the manifest
is written before decisions.md.

1. The reason is held to set_limit's rules for its own (manifest.checked_line).
   The new pack is read and checked as intake reads and checks a pack
   (intake._read_pack).
2. The run must have a pack to replace: a manifest with a pack field, and a
   00-pack/ folder. So nothing is written into a run that has none.
3. The new pack is written into a temporary folder of the run, and load_pack
   loads it there, so its modules must import, and the bytes that import are
   the bytes 00-pack/ will hold.
4. A new pack that changes nothing changes nothing: the temporary folder is
   removed, and repack() returns [].
5. The temporary folder is swapped with 00-pack/, and the manifest's pack
   field is rewritten.
6. One line is appended to decisions.md, and the old copy is removed, even
   when the append fails.

Every refusal is a UsageError (a PackError among them) or an OSError, which
the CLI maps to exit 2, and the run is as it was. The swap never leaves the
run without a whole pack. 00-pack/ is moved aside, and the new copy is moved
in. If either move or the manifest write fails, the old copy goes back. The
old copy is removed only once the manifest records the new one. Each
temporary folder is named by artifacts.temp_affixes, so one that a killed
repack leaves is a stray temp entry to run-summary. So is one that cannot be
removed, and a note on stderr names it (_remove).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import sys
from pathlib import Path

from rubrica import refs
from rubrica.artifacts import append_decision, temp_affixes, write_json
from rubrica.errors import UsageError
from rubrica.intake import _read_pack, _write_pack
from rubrica.manifest import checked_line, read_manifest, utc_stamp
from rubrica.pack import OPTIONAL_FILES, PACK_FILES, PackError, load_pack, read_pack_file
from rubrica.paths import RunPaths, list_dir

# What `rubrica repack` prints on stderr when the new pack changes nothing.
IDENTICAL = "note: the new pack is identical; nothing changed"
NO_PACK = "the run has no pack; repack replaces one"
# The files load_pack reads, so the files a calibration verdict records. No
# verdict records a context file, so a change to one leaves each verdict current.
_CALIBRATION_INPUTS = PACK_FILES + OPTIONAL_FILES
# The digest given to a file of 00-pack/ that cannot be read. It equals no
# sha256, so such a file is always a changed name.
_UNREADABLE = "unreadable"


def repack(run: RunPaths, new_pack: Path, reason: str) -> list[str]:
    """Replace the run's 00-pack/ with the pack at `new_pack` -> the names that changed.

    A name is a file's path in the pack, such as `parse_output.py` or
    `context/notes/a.md`. It changed when the new pack's file differs from the
    file in 00-pack/ now, or from what the manifest records for it, and that
    covers a file that was added or removed (_changed_names). The names are
    sorted. [] when no name changed: then nothing is written. The module
    docstring gives the order and what each failure leaves.
    """
    # Checked before anything is read.
    text = checked_line(reason, "repack's reason (--reason)")
    contents = _read_pack(Path(new_pack))
    manifest = _manifest_with_a_pack(run)
    staged, aside = _temp_folder(run, "new"), _temp_folder(run, "old")
    try:
        files = _write_pack(contents, staged)["files"]
        # Loaded from the staged copy, so the bytes that import are the bytes
        # 00-pack/ will hold. load_pack compiles each module from the bytes it
        # read, so it writes no __pycache__ there.
        load_pack(staged)
        changed = _changed_names(run, manifest["pack"], files)
        if not changed:
            return []
        _swap(run, staged, aside)
        manifest["pack"] = {"files": files}
        try:
            write_json(run.manifest, manifest)
        except BaseException:
            _put_back(run, aside, new_copy=staged)
            raise
    finally:
        # The staged copy is gone once it is 00-pack/. It is still here after
        # a refusal or a failed swap, and back here after a failed manifest
        # write, and it is removed then.
        _remove(staged)
    try:
        _record(run, changed, text)
    finally:
        _remove(aside)
    return changed


def notes(run: RunPaths, changed: list[str]) -> list[str]:
    """-> the notes `rubrica repack` prints on stderr after a change to the names `changed`.

    One says the calibration verdicts may be out of date, when a file that a
    verdict records changed. One says to run check-refs, when target.json
    changed, since every check of the run's artifacts against the pack reads
    its types from target.json. One says to emit the dataset again, when the
    run has a 06-dataset/: emit wrote it with the old pack, and any changed
    file, a context file too, can change what it would write now. A note does
    not change the exit code.
    """
    found = []
    if any(name in _CALIBRATION_INPUTS for name in changed):
        found.append(
            "note: the calibration verdicts may be out of date; run rubrica calibrate "
            f"--run {run.root}"
        )
    if "target.json" in changed:
        found.append(
            f"note: target.json changed; run rubrica check-refs --run {run.root} and repair "
            "what it reports"
        )
    if changed and run.dataset_dir.is_dir():
        found.append(
            f"note: {run.dataset_dir.name}/ was emitted with the old pack; run rubrica emit "
            f"--run {run.root} --format aeh"
        )
    return found


def _manifest_with_a_pack(run: RunPaths) -> dict:
    """-> the run's manifest, or a UsageError when the run has no pack to replace.

    A run has one when its manifest has a pack field and the run has a
    00-pack/ folder. Either may be malformed, or not match the other: repack
    rewrites both, so it repairs such a pack too.
    """
    if not run.manifest.is_file():
        raise UsageError(f"{NO_PACK}, and {run.root} has no manifest.json")
    manifest = read_manifest(run)
    if "pack" not in manifest:
        raise UsageError(f"{NO_PACK}, and {run.manifest} has no pack field")
    if not run.pack_dir.is_dir():
        raise UsageError(f"{NO_PACK}, and {run.pack_dir} is not a folder")
    return manifest


def _temp_folder(run: RunPaths, tag: str) -> Path:
    """-> a path at the run's root for a temporary folder, not made yet.

    Named by artifacts.temp_affixes for 00-pack/, with `tag` and a random part,
    so it names no folder of the run.
    """
    prefix, suffix = temp_affixes(run.pack_dir.name)
    return run.root / f"{prefix}{tag}.{secrets.token_hex(8)}{suffix}"


def _changed_names(run: RunPaths, record: object, files: dict[str, str]) -> list[str]:
    """-> the sorted names whose file the new pack changes, each as _shown writes it.

    `record` is the manifest's pack field, and `files` maps each name of the
    new pack to its sha256. A name changed when its new sha256 is not the
    sha256 of that file in 00-pack/ now, or not the sha256 the manifest
    records. A name that only one side has is a change. So is one where
    00-pack/ and the manifest disagree, for example a copy edited after
    intake, which check-refs reports: repack records the new pack even when
    00-pack/ already holds the same files.
    """
    recorded = record.get("files") if isinstance(record, dict) else None
    if not isinstance(recorded, dict):
        recorded = {}
    copy = _copy_digests(run)
    names = set(files) | set(copy) | set(recorded)
    return [
        _shown(name)
        for name in sorted(names)
        if files.get(name) != copy.get(name) or files.get(name) != recorded.get(name)
    ]


def _copy_digests(run: RunPaths) -> dict[str, str]:
    """-> {name: sha256} for each file of 00-pack/ now, named as pack.files names them.

    The names are refs._pack_copy_names', which skips what intake skips: a
    __pycache__ and a .DS_Store, at the top and under context/. A file that
    cannot be read, or is not a regular file, is _UNREADABLE, since it is
    replaced either way. Each is read with pack.read_pack_file, so a FIFO
    cannot block the read.
    """
    digests = {}
    for name in refs._pack_copy_names(list_dir(run.pack_dir)):
        try:
            data = read_pack_file(run.pack_dir / name)
        except PackError:
            digests[name] = _UNREADABLE
        else:
            digests[name] = hashlib.sha256(data).hexdigest()
    return digests


def _shown(name: str) -> str:
    """-> `name` as stdout and decisions.md show it: as it is, or as a JSON string.

    A JSON string when the name is not printable. Only a hand edit gives such
    a name, as a stray file in 00-pack/ or a key in pack.files, and a line
    break in it would split the decisions.md line.
    """
    return name if name.isprintable() else json.dumps(name)


def _swap(run: RunPaths, staged: Path, aside: Path) -> None:
    """Move 00-pack/ to `aside`, then `staged` to 00-pack/; undo the first if the second fails.

    Two renames in one folder, so neither copies a file, and at no point is a
    copy half moved. An OSError at the second rename, once the old copy is
    back, is a UsageError that says so after the OSError's text.
    """
    os.rename(run.pack_dir, aside)
    try:
        os.rename(staged, run.pack_dir)
    except OSError as exc:
        _put_back(run, aside)
        raise UsageError(f"{exc}; the run is unchanged") from exc
    except BaseException:
        _put_back(run, aside)
        raise


def _put_back(run: RunPaths, aside: Path, *, new_copy: Path | None = None) -> None:
    """Move the old copy at `aside` back to 00-pack/, the new copy first to `new_copy` when given.

    A move that fails is a UsageError that says where the old copy is, since
    the manifest still records it. When the new copy cannot be moved out, it
    says too that 00-pack/ still holds the new copy, which must go before the
    old copy can go back.
    """
    failed = f"repack could not put the old pack back in {run.pack_dir}"
    old_copy = f"The old pack is in {aside}, and the manifest still records it"
    name = run.pack_dir.name
    if new_copy is not None:
        try:
            os.rename(run.pack_dir, new_copy)
        except OSError as exc:
            raise UsageError(
                f"{failed}: {exc}. {name}/ still holds the new copy. {old_copy}; remove {name}/, "
                f"then move the old pack back to {name} by hand"
            ) from exc
    try:
        os.rename(aside, run.pack_dir)
    except OSError as exc:
        raise UsageError(f"{failed}: {exc}. {old_copy}; move it back to {name} by hand") from exc


def _remove(folder: Path) -> None:
    """Remove the temporary folder `folder`, or say on stderr that it is left.

    As much of it is removed as can be, and the note gives the first error:
    `note: could not remove <folder>: <error>`. A note does not change the exit
    code, and the folder left is a stray temp entry to run-summary. A folder
    that is not there, such as the staged copy once it is 00-pack/, is no error.
    """
    errors: list[BaseException] = []

    def keep(function, path, error: BaseException) -> None:
        if not isinstance(error, FileNotFoundError):
            errors.append(error)

    shutil.rmtree(folder, onexc=keep)
    if errors:
        print(f"note: could not remove {folder}: {errors[0]}", file=sys.stderr)


def _record(run: RunPaths, changed: list[str], text: str) -> None:
    """Append the repack's decisions.md line, or raise set_limit's UsageError for a failed append.

    The manifest records the new pack by now, so the error says the pack WAS
    replaced, and gives the line to add by hand.
    """
    names = ", ".join(changed)
    note = f"- {utc_stamp()} repack: {names} changed -- {text}"
    try:
        append_decision(run.decisions, note)
    except (OSError, UnicodeError) as exc:
        raise UsageError(
            f"the pack WAS replaced in {run.pack_dir} ({names}), and {run.manifest} records "
            f"it, but {run.decisions} could not be appended to: {exc}. The decisions.md note "
            f"is missing; add this line by hand: {note}"
        ) from exc
