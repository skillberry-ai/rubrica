"""Reading and writing run artifacts.

Artifacts are the only channel between pipeline stages, so their on-disk form
has to be stable: two runs that produce the same content must produce
byte-identical files, or diff-runs reports formatting as variance. Hence
sort_keys and a fixed indent.

Writes are atomic because a stage that dies mid-write must not leave a
half-written artifact that the next stage would read as valid JSON.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

# mkstemp always creates its file 0600, and os.replace keeps that mode, so every
# artifact write_json wrote was owner-only -- including tests/expected.json in an
# emitted package, which a verifier run as another user then could not read while
# the write_text files beside it were 0644. The mode a plain open() would give is
# 0o666 less the umask, and the umask can only be read by setting it, so it is read
# once here and restored on the next line rather than on every write.
_UMASK = os.umask(0)
os.umask(_UMASK)
_FILE_MODE = 0o666 & ~_UMASK


class ArtifactError(Exception):
    """Raised when an artifact is missing or is not readable JSON."""


class NotRegularFile(ArtifactError):
    """An artifact path that holds a FIFO, a device or a socket (see read_regular_text).

    An ArtifactError, so cli.py maps it to exit 2 naming the path; read_json_or_none
    re-raises it rather than reading it as an absent artifact.
    """


# Everything json.loads raises for text that is not usable JSON, in one place.
# ValueError covers three causes: JSONDecodeError (a subclass), UnicodeDecodeError
# for a caller that decodes bytes inline, and CPython's int-conversion guard -- an
# integer literal over 4300 digits makes json.loads raise a *plain* ValueError,
# "Exceeds the limit (4300 digits) for integer string conversion". RecursionError
# is the fourth: a document nested too deep (measured: '[' * 100000). Before this
# tuple the list was spelled out at eight sites with five different sets, and the
# corpus readers caught only JSONDecodeError and RecursionError, so one corpus
# file holding '{"n": ' + '1' * 5000 + '}' made `rubrica survey` exit 2 with no
# catalogue and no file named (measured, T-253). A corpus is arbitrary real-world
# files; a long id or a data dump is not exotic.
NOT_JSON_ERRORS: tuple[type[BaseException], ...] = (ValueError, RecursionError)


def loads_or_none(text: str) -> Any | None:
    """Parse `text`, or None when it is not usable JSON (see NOT_JSON_ERRORS).

    A document that *is* the JSON literal `null` also gives None; a caller that
    must tell the two apart catches NOT_JSON_ERRORS itself.
    """
    try:
        return json.loads(text)
    except NOT_JSON_ERRORS:
        return None


def read_regular_text(path: Path | str, *, errors: str = "strict") -> str:
    """-> the UTF-8 text of `path`, read without ever blocking on the open or the read.

    Path.read_text opens for a blocking read, and a blocking open of a FIFO
    that no process writes to never returns. Measured with `timeout 15` on a
    run copy with one file replaced by `mkfifo`: 01-world-model.json made
    check-refs, run-summary and `gate-brief --gate 1` hang (rc=124), and a
    FIFO decisions.md made run-summary and set-limit hang, where a mode-000
    file exits 2 naming itself. So this opens with O_NONBLOCK and fstats the
    descriptor it got -- the pattern of pack._read_regular and
    calibrate._read_task_file, so a FIFO swapped in after any earlier look
    still cannot block -- and a FIFO, a device or a socket is a NotRegularFile
    naming it, before a byte is read. A directory keeps the IsADirectoryError
    read_text gave it, so the callers that already map that OSError to exit 2
    or to "could not be read" are unchanged.

    Errors other than that one are left as they are -- FileNotFoundError and
    the other OSErrors from the open, UnicodeDecodeError from the decode -- so
    each caller keeps its own wording for them. The text is decoded with
    universal newlines, exactly as read_text decoded it; `errors` is passed to
    the decoder, so a reader of hand-edited text can ask for "replace".
    """
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        mode = os.fstat(fd).st_mode
        if stat.S_ISDIR(mode):
            # The error read_text gave for a directory, kept so every caller
            # that maps an OSError (exit 2, "could not be read") still does.
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(path))
        if not stat.S_ISREG(mode):
            raise NotRegularFile(f"not a regular file: {path}")
        with os.fdopen(fd, "r", encoding="utf-8", errors=errors, closefd=False) as handle:
            return handle.read()
    finally:
        os.close(fd)


def read_json(path: Path | str) -> Any:
    """Read one artifact, raising ArtifactError with the path on any failure."""
    path = Path(path)
    try:
        text = read_regular_text(path)
    except FileNotFoundError as exc:
        raise ArtifactError(f"missing artifact: {path}") from exc
    except UnicodeDecodeError as exc:
        # Bytes that are not UTF-8 at all are malformed content, exactly like
        # JSON that does not parse, and belong in the same ArtifactError so the
        # finding names *this* path. Measured before this line existed:
        # `validate --stage triage-slices` over a 00-slices.json holding
        # b"\xff\xfe\x00bogus" exited 1 with an [internal] finding anchored on
        # the run root, whose advice was to "run `rubrica validate --stage
        # <stage>` ... and repair the artifact it names" -- circular, since that
        # was the command being run, and the one path it needed to name was
        # already in hand here. UnicodeDecodeError is a ValueError, not an
        # OSError, so it reached cli.py's catch-all rather than either handler
        # that knows a path.
        raise ArtifactError(f"not UTF-8 text: {path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ArtifactError(f"malformed JSON in {path}: {exc}") from exc
    except RecursionError as exc:
        # CPython's decoder raises RecursionError, not JSONDecodeError, for a
        # document nested too deep (measured: '[' * 100000). It is the same
        # malformed-content case as the two above, and it is not an
        # ArtifactError or OSError, so before this line it reached cli.py's
        # catch-all: a traceback and an [internal] finding against the run
        # root whose advice was to run `rubrica validate` -- the command that
        # had just failed. Caught here once, so validate, check-refs and every
        # other read_json caller name the file instead of patching it locally.
        raise ArtifactError(f"malformed JSON in {path}: nested too deeply to decode") from exc
    except NOT_JSON_ERRORS as exc:
        # Must stay after the two branches above, which NOT_JSON_ERRORS also
        # covers. What is left is CPython's int-conversion guard: an integer
        # literal over 4300 digits (measured: '{"x": ' + '1' * 5000 + '}') makes
        # json.loads raise a plain ValueError, "Exceeds the limit (4300 digits)
        # for integer string conversion", which reached cli.py's catch-all the
        # same way deep nesting did. The limit is deliberately not raised with
        # sys.set_int_max_str_digits: it guards against a quadratic-time parse.
        raise ArtifactError(
            f"malformed JSON in {path}: a number has too many digits to decode"
        ) from exc


def read_json_or_none(path: Path | str, *, quiet: bool = False) -> Any | None:
    """Read one artifact, or None when it cannot be read -- in one of two senses.

    Default (`quiet=False`), for the checkers and code stages (refs, emit,
    review, stability): only ArtifactError becomes None -- absent, not UTF-8, or
    malformed JSON, which is "that stage has not run yet" or some other check's
    finding. Anything else, PermissionError above all, still propagates, so
    cli.py maps an unreadable run to exit 2 rather than a check quietly treating
    a chmod-000 file as absent and reporting fabricated findings against the
    wrong artifact.

    `quiet=True`, for the reports (brief, utilisation, calibrate_stage, the
    console): *any* exception but NotRegularFile becomes None. A report is
    never a gate; an unreadable artifact is validate's or check-refs' finding
    to report, and repeating it here would
    double-count one defect and, worse, make a report crash instead of stating
    what it could not read.

    A NotRegularFile is the exception to both: it propagates, so cli.py maps it
    to exit 2 naming the path. A FIFO or a device where an artifact belongs is
    neither "not run yet" nor content a stage re-dispatch can repair, and read
    as None it made check-refs exit 0 over a run whose 01-world-model.json was
    a FIFO (measured with this helper in place and the re-raise absent).
    The console (`rubrica_console.pipeline._quietly`) catches it itself and
    reads the file as absent: it is a report, not a gate, so a FIFO must not
    turn its run page into a 500, and it cannot hang it either, since the read
    never blocks; check-refs remains the place that names the file.
    """
    if quiet:
        try:
            return read_json(path)
        except NotRegularFile:
            raise
        except Exception:  # deliberate: see the docstring
            return None
    try:
        return read_json(path)
    except NotRegularFile:
        raise
    except ArtifactError:
        return None


def sha256_of(path: Path | str) -> str:
    """Hex digest of a file's bytes, streamed so a large trace is fine."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_bytes(payload: Any) -> bytes:
    """The canonical on-disk form of an artifact, as bytes.

    Separate from write_json because survey needs the *digest* of a container
    element before any file exists, and intake materialises that same element
    later. Two spellings of "the canonical form" would make every exploded
    input's sha256 mismatch after materialisation.
    """
    return (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


# The temp-name rule, in one place. write_json builds its temp names from
# temp_affixes, and run-summary recognises a stray one with is_temp_name, so the
# two cannot drift: run-summary once matched only the Write tool's `*.tmp.*` shape
# and could never see a temp file a killed code stage (propose-seal, the world-model
# seal, the manifest) left behind under write_json's `.<name>.<random>.tmp` (T-215).
_TEMP_SUFFIX = ".tmp"


def temp_affixes(name: str) -> tuple[str, str]:
    """The (prefix, suffix) write_json hands mkstemp for a file called `name`.

    Leading dot so the temp is hidden from a plain `ls`, and a `.tmp` suffix so
    `list_json`, which keeps only `.json`, never reads a half-written artifact.
    """
    return f".{name}.", _TEMP_SUFFIX


def is_temp_name(name: str) -> bool:
    """True when `name` is the shape of a temp file an interrupted write leaves.

    Two shapes: write_json's own `.<name>.<random>.tmp` (see temp_affixes), and
    the Write tool's `<name>.tmp.<pid>.<random>`, which a prompt stage leaves
    when its dispatch dies mid-write.
    """
    if ".tmp." in name:
        return True
    return name.startswith(".") and name.endswith(_TEMP_SUFFIX) and len(name) > 1 + len(".tmp")


def write_json(path: Path | str, payload: Any) -> None:
    """Write `payload` atomically in the canonical artifact format.

    Serialization happens before any filesystem mutation, so an unserializable
    payload leaves the previous content and the directory untouched. The file
    lands with the mode a plain open() would give it (see _FILE_MODE), not
    mkstemp's 0600. The write is write_text_atomic's.
    """
    body = canonical_bytes(payload).decode("utf-8")
    write_text_atomic(path, body)


def write_text_atomic(path: Path | str, text: str, *, make_parents: bool = True) -> None:
    """Write `text` at `path` as UTF-8, atomically: whole, or not at all.

    The text goes to a temp file in `path`'s folder, named by temp_affixes so
    run-summary can find one that a killed write leaves, and the temp file is
    then moved over `path`. On any error the temp file is removed, and `path`
    keeps what it held. The file lands with the mode a plain open() would give
    it (see _FILE_MODE), not mkstemp's 0600. A link at `path` is replaced, not
    followed. With `make_parents`, the missing folders on the way are made
    first. Without it, a missing folder is mkstemp's OSError.
    """
    path = Path(path)
    if make_parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    prefix, suffix = temp_affixes(path.name)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=prefix, suffix=suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            # fchmod on the fd, before the write and the replace, so the file is
            # never visible at its final path with the wrong mode.
            os.fchmod(fh.fileno(), _FILE_MODE)
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def append_decision(path: Path | str, entry: str) -> None:
    """Append one orchestrator decision to decisions.md.

    decisions.md is the run's append-only lab notebook; it is never rewritten,
    so this is a plain append rather than an atomic replace.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # A person hand-editing decisions.md can save it without a final newline, and a
    # plain append then glues the new entry onto their last line -- the console's
    # gate reader needs each entry to start its own line with `- `, so an Approve
    # written that way left the gate open. Only the last byte is read, in binary:
    # decoding the whole file would make one non-UTF-8 byte a human typed (T-81)
    # fail every later append.
    lead = "" if _ends_cleanly(path) else "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(lead + entry.rstrip("\n") + "\n")


def _ends_cleanly(path: Path) -> bool:
    """True when appending to `path` needs no leading newline.

    That is: the file is missing, empty, or already ends with "\\n". A file that
    cannot be read (write-only, say) is treated as clean, so this check never
    turns an append that would have succeeded into a failure; the open for append
    that follows still reports a real permission problem as before.
    """
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                return True
            fh.seek(-1, os.SEEK_END)
            return fh.read(1) == b"\n"
    except OSError:
        return True


# The two type guards every reader of an artifact's *elements* needs. They live
# here because `brief`, `utilisation` and `refs` all import this module and it
# imports none of them back: `refs` imports `claim_utilisation`, so a guard kept
# in `refs` cannot be imported by `utilisation` without a circular import, and
# three local copies of one guard is how half a module's isinstance checks came
# to disagree with the other half.


def dict_members(value: Any) -> list[dict]:
    """The dict members of `value`, or `[]` if it is not a list at all.

    `read_json_or_none` only guards the document; a reader that then indexes into
    that document's *elements* with a bare `.get` needs this too. Measured in
    `brief.py`: a triage record carrying `"deficiencies": ["oops-a-string"]` --
    which is precisely the shape a human hand-editing the document gate 0 invites
    them to hand-edit produces -- raised `AttributeError: 'str' object has no
    attribute 'get'` and turned `gate-brief` into a fabricated `[internal]`
    finding at exit 1.

    Measured again in `utilisation.py`, one level up: on a readable world model,
    every one of `capabilities`, `entities`, `actors`, `goals`, `gaps`,
    `contradictions`, `capabilities[].outcome_classes` and
    `entities[].invariants` set to `"nope"` or `["nope"]` raised
    `AttributeError: 'str' object has no attribute 'get'` -- a bare string is the
    shape that does not fail loudly, since iterating it yields characters that
    then reach `.get` -- and an integer raised `TypeError: 'int' object is not
    iterable`. Both `claim-utilisation` and `gate-brief` exited 1 with one
    fabricated `[internal]` finding. Three of those eight containers -- `gaps`,
    `outcome_classes` and `invariants` -- are walks added when the read-coverage
    variance was closed, so those crashes were through a path that build created
    rather than one it inherited.

    That is two promises at once: `gate_brief` never raises on a readable run's
    *content*, and the exit-code contract's ruling for a report (claim-
    utilisation's, restated at cli.py's gate-brief arm) is that it always exits 0
    on a readable run, so an orchestrator reading its code cannot mistake data
    for a defect. A layer-2 checker that raises degrades to an `internal` finding
    at exit 1, which is bad but is still a finding, while a **report** has no
    findings channel at all -- so a raise there is a violation of the exit-code
    contract rather than a strict reading of a malformed document.

    Silently dropping the malformed element is deliberate and is the *only* thing
    this can do: raising breaks the promise above, and inventing a finding is
    `validate`'s job -- run `rubrica validate --stage triage` and the schema
    names it precisely. Each caller states the count it rendered, so a dropped
    element shows up as a number that disagrees with the file.
    """
    if not isinstance(value, list):
        return []
    return [member for member in value if isinstance(member, dict)]


def str_members(value: Any) -> list[str]:
    """The string members of `value`, or `[]` if it is not a list at all.

    `dict_members`' sibling, for the fields whose elements are ids rather than
    objects -- `candidate_ids`, `other_slices`, a surface's `evidence`, a
    `claims` array. The same measured failure applies: a hand-edited
    `"other_slices": "s02"` is a string, iterating it yields characters, and
    every one of them would be counted as a slice holding the group.

    Measured on a readable toy run carrying `"claims": [{"a": 1}]` on a gap --
    JSON that parses, and precisely what a hand-edit at gate 1 produces from a
    list of ids: `set.update` raised `TypeError: unhashable type: 'dict'` in
    `utilisation.py`, and cli.py turned that into exit 1 with one fabricated
    `[internal]` finding for `claim-utilisation` and for `gate-brief --gate 1`,
    which reads that report. Both are reports, and a report always exits 0 on a
    readable run -- so that was a violation of the exit-code contract, not a
    strictness question. Closing the read-coverage variance widened the exposure
    from four citation sites to seven and `gaps[].claims` is the newest of them,
    but the shape was always reachable.

    A non-list is dropped whole for `refs._as_list`'s measured reason, and a bare
    string is the sharper case of it: `set.update("clm-api-001")` does not raise
    at all, it iterates the string and adds each character, so a guard on
    truthiness alone would have counted one hand-typed id as nine citations of
    nothing.

    Dropping the malformed member is the only thing this can do, on
    `dict_members`' ruling: raising breaks the promise above, and inventing a
    finding is layer 1's job -- `claim_refs` is an array of ids in
    world-model-0.1.json, so `rubrica validate --stage reconcile-seal` names it
    precisely. The dropped member shows up as a claim that resolves against
    nothing, which is what it is.
    """
    if not isinstance(value, list):
        return []
    return [member for member in value if isinstance(member, str)]
