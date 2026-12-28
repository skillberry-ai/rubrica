"""Stage 0: register the input artifacts and mint the run.

This module is the reason run ids and timestamps never come from a skill. A
model-invented timestamp would make two otherwise-identical runs diff, and a
model-invented run id could escape the runs directory.

Classification is a heuristic and is meant to be. It seeds the extract
stage's expectations; the extract skill reads the artifact itself and is free
to disagree in its claims.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from datetime import UTC, datetime
from pathlib import Path

from rubrica import phase as phase_mod
from rubrica.artifacts import (
    NOT_JSON_ERRORS,
    ArtifactError,
    canonical_bytes,
    loads_or_none,
    read_json,
    sha256_of,
    write_json,
)
from rubrica.digest import is_message_list
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.manifest import is_encodable, utc_stamp
from rubrica.pack import (
    CONTEXT_DIR,
    CONTEXT_MAX_BYTES,
    CONTEXT_MAX_FILES,
    OPTIONAL_FILES,
    PACK_FILES,
    SKIPPED_NAMES,
    PackError,
    context_name_problem,
    read_pack_file,
    read_pack_target,
)
from rubrica.paths import (
    RunPaths,
    is_safe_segment,
    safe_segment,
    segment_key,
    stored_name_collisions,
)
from rubrica.refs import UNSET, check_triage, resolve_pointer

_SOURCE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".go", ".rs", ".java", ".rb"}
_DOC_SUFFIXES = {".md", ".rst", ".txt", ".adoc"}

# The `maxLength` every id schema shares (catalogue-0.1.json, triage-0.1.json,
# manifest-0.1.json). `_unique_artifact_id` budgets its collision suffix
# against it, because a base already at the limit plus "-2" is an id the very
# artifact it is written into then fails layer 1 on.
MAX_ID_LENGTH = 128


def slug(value: str) -> str:
    """Turn an arbitrary path or name into a safe artifact id.

    Step 1 collapses every run of non-alphanumerics to a single "-", so after
    step 2 strips leading and trailing dashes nothing but an alphanumeric can
    be first or last. safe_segment is the check that this held.
    """
    lowered = re.sub(r"[^A-Za-z0-9]+", "-", str(value).lower())
    trimmed = lowered.strip("-")[:96]
    return safe_segment(trimmed) if trimmed else "input"


def stored_name(artifact_id: str, source: Path) -> str:
    """The filename an input is registered under inside 00-inputs/.

    The suffix is cosmetic and the artifact id is the identity, so a suffix that
    would make the name an unsafe path segment is dropped rather than sanitised
    into something unrecognisable or raised on. Raising would turn a perfectly
    registrable input into a misconfigured-harness exit 2; keeping it would put
    a name in manifest.stored_as that paths.input_file refuses to join.
    """
    suffix = Path(source).suffix.lower()
    candidate = f"{artifact_id}{suffix}"
    if len(candidate) > MAX_ID_LENGTH:
        # manifest.stored_as shares the 128-character limit with the id, and an id
        # of 124-128 characters (a model-written projection id, or one T-138
        # trimmed to exactly 128) leaves no room for the extension. Trim the id's
        # stem and add a digest of the whole id so two long ids that share a
        # prefix still get different names. Both callers go through here, so the
        # collision checks and the copy agree on the name.
        tag = hashlib.sha256(artifact_id.encode("utf-8")).hexdigest()[:8]
        keep = MAX_ID_LENGTH - len(suffix) - len(tag) - 1
        candidate = f"{artifact_id[:keep].rstrip('-.')}-{tag}{suffix}"
    if len(candidate) > MAX_ID_LENGTH or not is_safe_segment(candidate):
        # A suffix that is unsafe (or absurdly long) is dropped, as before.
        return artifact_id
    return candidate


def planned_stored_name(candidate: dict, artifact_id: str) -> str:
    """The name `materialise` will store this catalogue candidate under.

    One spelling, shared by `materialise` itself, by `admit_from_triage`'s
    collision check (which must know every name before anything is copied) and
    by `adopt-projection`. A container element is always written as JSON; any
    other candidate keeps its own path's suffix. A path that is not a string
    gives no suffix rather than raising -- layer 1 owns that shape.
    """
    if candidate.get("origin") == "container_element":
        return stored_name(artifact_id, Path("container-element.json"))
    raw_path = candidate.get("path")
    return stored_name(artifact_id, Path(raw_path) if isinstance(raw_path, str) else Path())


def _collision_message(first_id: str, first_name: str, repeat_id: str, repeat_name: str) -> str:
    same = "" if first_name == repeat_name else " (the two names differ only in case)"
    return (
        f"inputs {first_id!r} and {repeat_id!r} would both be stored as "
        f"00-inputs/{first_name}{same}, so the second copy would replace the first; "
        "nothing was copied"
    )


def _json_or_none(path: Path):
    # RecursionError alongside the three obvious ones, matching
    # digest.digest_for_path's own catch and for the same measured reason:
    # survey.py's "no size-based exclusion" rule means a pathologically nested
    # file (a 200,000-deep `[[[...]]]`) reaches classify() uncaught by anything
    # upstream, and CPython's json decoder raises RecursionError rather than
    # JSONDecodeError for that shape. classify is on the hot path of both new
    # commands -- `survey --corpus DIR` walks an arbitrary user tree, and
    # `adopt-projection` reaches it through triage.check_acceptance -- and
    # neither cli.py dispatch block catches RecursionError, so it escaped
    # main() as a traceback: exit 1 with empty stdout, the shape the exit-code
    # contract forbids. The parse itself goes through artifacts.loads_or_none,
    # whose shared NOT_JSON_ERRORS also covers the over-4300-digit integer that
    # json.loads rejects with a plain ValueError (T-253).
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return loads_or_none(text)


def classify(path: Path) -> str:
    """Best-effort artifact kind, from the filename and then the content."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in _DOC_SUFFIXES:
        return "design_doc"
    if suffix in _SOURCE_SUFFIXES:
        return "source_code"

    payload = _json_or_none(path)
    if isinstance(payload, dict):
        if "openapi" in payload or "swagger" in payload:
            return "openapi"
        if "spans" in payload or "trace_id" in payload:
            return "trace"
        if path.name == "api.json" or "tools" in payload:
            return "mcp_tool_schema"
        if path.name == "schema.json":
            return "entity_schema"
    if (
        isinstance(payload, list)
        and payload
        and isinstance(payload[0], dict)
        and ("spans" in payload[0] or "trace_id" in payload[0])
    ):
        return "trace"
    # A conversation is a capture of what the target did, which is what `trace`
    # means -- and the cost of it classifying `other` was measured: 200 tau2
    # trajectory files reached triage as skeleton-only rows, which is the
    # chat-trajectory skeletons (docs/design/findings.md). Widening the existing
    # kind rather than adding one, because exactly one consumer distinguishes
    # anything by it -- `digest_for_payload`'s `kind == "trace"` branch, which now
    # dispatches on shape and handles a dict-shaped capture and a message list
    # alike. A new kind would land in three schema enums -- manifest, catalogue,
    # triage -- plus the enum `docs/reference/artifacts.md` counts, and arrive in
    # `slices._split_by_kind_then_bytes` as one more bucket, for a distinction
    # nothing else acts on.
    if is_message_list(payload):
        return "trace"
    return "other"


def _unique_artifact_id(base: str, used: dict[str, int]) -> str:
    """One artifact id, suffixed on collision, `used` mutated to remember it.

    The single spelling of the collision rule -- `_unique_ids` (the --input
    path, keyed on a slugified filename) and `admit_from_triage` (the --run
    path, keyed on a candidate_id that is already a slug) both call this
    rather than each keeping their own counter. That matters downstream:
    refs.check_admitted_inputs reverses this exact rule to recover a
    candidate_id from a manifest artifact_id, and two independent spellings
    of "suffix on collision" would make that reversal ambiguous.

    `used` is keyed by `paths.segment_key`, not by exact text, and records
    every id handed out -- suffixed ones too -- not only the bases. Both
    halves were measured defects. Keyed on the base alone, `--input d1/x.md
    d2/x.md x-md-2` gave the second `x.md` the suffix `x-md-2` and then kept
    the literal `x-md-2` as is: two inputs with one id, intake exiting 0, and
    the check-refs finding naming manifest.json, which no stage can repair.
    Keyed on exact text, adopt-projection kept a model-minted `Orders-Capture`
    beside survey's `orders-capture`, and intake then copied both into one
    file on a case-insensitive disk. So a repeat takes the lowest suffix whose
    key is still free. Where nothing collides the ids are exactly the old ones
    (`x`, `x-2`, `x-3` ...), so existing runs and fixtures do not move.

    The value under a base's key is the last suffix tried for it, so a third
    repeat starts after the second's. A caller reserving ids it did not mint
    here (adopt-projection, for the catalogue's existing candidates) stores
    `segment_key(id): 1`.

    A suffixed id never exceeds `MAX_ID_LENGTH`: the base is trimmed just
    enough to make room for the suffix. Measured: adopt-projection on a
    128-character projection id colliding with a 128-character candidate
    minted a 130-character candidate_id, exited clean, and left
    00-catalogue.json and 00-adoptions.json failing their own schema. The
    trim happens only when it is needed, so any id that fits comes out exactly
    as before. Trimming can make two bases share a stem, which is why the loop
    tests every candidate against `used` rather than trusting the counter.
    refs.check_admitted_inputs recovers a candidate_id by replaying this
    function forwards, not by parsing a suffix off, so a trimmed id maps back
    to its candidate the same way an untrimmed one does.
    """
    key = segment_key(base)
    if key not in used:
        used[key] = 1
        return base
    count = used[key]
    while True:
        count += 1
        suffix = f"-{count}"
        room = MAX_ID_LENGTH - len(suffix)
        # rstrip so a cut landing on a separator does not double it against the
        # suffix's "-". Every id schema requires an alphanumeric first
        # character, so the trimmed stem is never empty.
        stem = base if len(base) <= room else base[:room].rstrip("-._")
        candidate = f"{stem}{suffix}"
        if segment_key(candidate) not in used:
            break
    used[key] = count
    used[segment_key(candidate)] = 1
    return candidate


def _unique_ids(inputs: list[Path]) -> list[str]:
    """Artifact ids for the inputs, suffixed on collision, order preserved."""
    used: dict[str, int] = {}
    return [_unique_artifact_id(slug(path.name), used) for path in inputs]


# The lowest priority a disposition without one sorts at -- admits run in
# priority order and one that declares none goes last.
_NO_PRIORITY = 1 << 30


def admit_sort_key(disposition: dict) -> tuple[int, str]:
    """The order admitted candidates are materialised in, as one function.

    Two callers need the *identical* order, not merely a compatible one:
    admit_from_triage materialises in this order and `_unique_artifact_id`'s
    collision suffixes therefore depend on it, and
    refs.check_admitted_inputs replays the same sort to recover which
    artifact_id each admitted candidate_id became. Two spellings of "sorted by
    priority then id" would make that replay silently disagree the first time
    they drifted, so there is one.

    Total-ordering is the whole reason this is a named function rather than a
    lambda. `(d.get("priority", _NO_PRIORITY), d.get("candidate_id"))` was
    measured to raise TypeError on two shapes an *unvalidated* triage record
    reaches it with -- a string `priority` alongside an integer one
    ("'<' not supported between instances of 'int' and 'str'") and a null
    `candidate_id` alongside a string one -- and neither cli.py's `intake
    --run` block nor its `check-refs` block catches TypeError, so it escaped
    main() as a traceback: exit 1 with empty stdout. admit_from_triage does
    not assume layer 1 has already run (its own module comments say so twice),
    so every value is coerced to a comparable one here instead: a non-integer
    priority sorts as if absent, and the id goes through repr() -- the same
    device the `unknown` sort in admit_from_triage already uses, and
    order-preserving for the ids the schema actually permits, since
    `\\A[A-Za-z0-9][A-Za-z0-9._-]*\\Z` contains nothing repr escapes and every
    result gains the same leading quote. A malformed id is reported as a
    finding moments later; all this has to do is get there without raising.
    """
    priority = disposition.get("priority")
    if not isinstance(priority, int) or isinstance(priority, bool):
        priority = _NO_PRIORITY
    return (priority, repr(disposition.get("candidate_id")))


def resolve_stamp(now: datetime | None, *, command: str = "intake") -> datetime:
    """Return `now` as a UTC datetime, or the current UTC time when it is None.

    A naive datetime is refused rather than interpreted: .astimezone() assumes
    the host zone, so the same call on two machines would mint two different run
    ids. `command` only names the caller in the refusal, so `survey` can say
    "survey needs ..." while sharing the rule.
    """
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        raise UsageError(f"{command} needs a timezone-aware datetime, got a naive one")
    return now.astimezone(UTC)


def run_id_for(stamp: datetime) -> str:
    """The run id for a UTC stamp. One spelling, so survey and intake cannot drift."""
    return f"run-{stamp:%Y%m%d-%H%M%S}"


def create_run_dir(runs_dir: Path, run_id: str) -> RunPaths:
    """Create `runs_dir/run_id` and return it; refuse one that already exists."""
    run = RunPaths(Path(runs_dir) / run_id)
    if run.root.exists():
        raise FileExistsError(f"run directory already exists: {run.root}")
    run.root.mkdir(parents=True)
    return run


def mint_run(runs_dir: Path, *, now: datetime | None = None) -> tuple[RunPaths, datetime]:
    """Create the run directory and return it with its resolved UTC stamp.

    The composition of resolve_stamp, run_id_for and create_run_dir, in that
    order. intake() calls it directly. `survey` calls the three helpers itself
    rather than this function, because it needs the stamp early (run_id and
    created_utc go into the catalogue) but must create the directory late --
    only after its max_catalogue_bytes check, so a rejected run leaves no
    directory behind. The manifest is still written by register(), which is
    what keeps manifest-0.1.json's inputs.minItems at 1: the manifest appears
    only when there are inputs to name.
    """
    stamp = resolve_stamp(now)
    return create_run_dir(runs_dir, run_id_for(stamp)), stamp


def register(
    run: RunPaths,
    *,
    entries: list[dict],
    target_name: str,
    target_interface: str,
    max_rounds: int,
    max_scenarios: int,
    created: datetime,
    phase: dict | None = None,
    pack: dict | None = None,
    llm_judge: bool = False,
) -> None:
    """Write manifest.json from already-built input entries.

    `phase` is the run's phase block or None, and it arrives as an argument rather
    than being patched in by the caller afterwards: a second write to one artifact
    is a second chance for a run to end up holding a manifest nobody wrote in full,
    and this function exists precisely so the two intake paths cannot drift. Only
    the triage path can supply one -- `intake --input` slices nothing, so no
    candidate could have been deferred -- and omitted means the key is absent, not
    null, so a manifest from a run that declared no phase is indistinguishable from
    one written before the field existed.

    `pack` is the run's pack field, as copy_pack returns it, or None. It works
    as `phase` does: omitted means the key is absent, so a run without a pack
    has the manifest it had before the field existed.

    `llm_judge` is the run's judging opt-in (`intake --llm-judge`), written as
    `"judging": {"llm_judge": true}` and omitted when off, for `phase`'s reason:
    a run that did not opt in keeps a manifest byte-identical to one written
    before the field existed. Both intake paths accept it, because neither
    survey's catalogue nor the triage record carries it -- the decision is made
    here, after gate 0, and nowhere else.
    """
    document = {
        "schema_version": "0.1",
        "run_id": run.root.name,
        "created_utc": utc_stamp(created),
        "target": {"name": target_name, "interface": target_interface},
        "inputs": entries,
        "stages": {},
        "limits": {"max_rounds": max_rounds, "max_scenarios": max_scenarios},
    }
    if phase is not None:
        document["phase"] = phase
    if pack is not None:
        document["pack"] = pack
    if llm_judge:
        document["judging"] = {"llm_judge": True}
    write_json(run.manifest, document)


def _pack_files(pack: Path) -> list[str]:
    """-> the names of the pack files in the directory `pack`, or a PackError.

    The names come in the order of PACK_FILES, then OPTIONAL_FILES, then each
    file under context/ as `context/<path>`, sorted (_context_files). It
    refuses a directory that holds any other entry, except a context/ folder
    and the entries tools write by themselves (SKIPPED_NAMES), a pack file
    that is not a regular file, a context/ that _context_files refuses, and a
    pack that pack.read_pack_target refuses. It imports no module of the pack.
    Python writes __pycache__/ beside a module that it imports, so a pack whose
    modules were imported may hold one, and macOS Finder writes a .DS_Store
    into a folder it shows. intake neither copies nor records either. calibrate
    writes no __pycache__, since it compiles each module from the bytes it read.
    """
    known = PACK_FILES + OPTIONAL_FILES
    try:
        present = set(os.listdir(pack))
    except OSError as exc:
        raise PackError(f"target pack {pack} cannot be read: {exc.strerror or exc}") from exc
    unknown = sorted(present - set(known) - {CONTEXT_DIR, *SKIPPED_NAMES})
    if unknown:
        raise PackError(
            f"target pack {pack} holds {', '.join(unknown)}, which is not a pack file; "
            f"a pack holds only {', '.join(known)}, a {CONTEXT_DIR}/ folder, and a "
            f"{' or a '.join(SKIPPED_NAMES)} that intake does not copy"
        )
    names = [name for name in known if name in present]
    # A stat, which never opens the file, so a FIFO cannot block here. It
    # refuses before anything is written; copy_pack's own read refuses a file
    # that is swapped in after it.
    for name in names:
        if not (pack / name).is_file():
            raise PackError(f"{pack / name} is not a regular file")
    if CONTEXT_DIR in present:
        names += _context_files(pack)
    read_pack_target(pack)
    return names


def _context_files(pack: Path) -> list[str]:
    """-> the name `context/<path>` of each file under the pack's context/, sorted, or a PackError.

    It refuses a context/ that is a link or is not a directory, and under it:
    a link, since a link can name a file outside the pack; an entry that is
    neither a directory nor a regular file; a name that
    pack.context_name_problem refuses; more than CONTEXT_MAX_FILES files; and a
    file over CONTEXT_MAX_BYTES. It skips each __pycache__ and .DS_Store
    (SKIPPED_NAMES), at any depth: neither is copied or recorded. Each check
    is an lstat, which neither opens nor follows the entry, so a FIFO cannot
    block here.
    """
    root = pack / CONTEXT_DIR
    mode = _lstat(root).st_mode
    if stat.S_ISLNK(mode):
        raise PackError(_link_refusal(root))
    if not stat.S_ISDIR(mode):
        raise PackError(f"{root} is not a directory; a pack's {CONTEXT_DIR}/ is a folder of files")
    names: list[str] = []
    folders = [CONTEXT_DIR]
    while folders:
        folder = folders.pop()
        try:
            entries = sorted(os.listdir(pack / folder))
        except OSError as exc:
            raise PackError(f"{pack / folder} cannot be read: {exc.strerror or exc}") from exc
        for entry in entries:
            if entry in SKIPPED_NAMES:
                continue
            name = f"{folder}/{entry}"
            path = pack / name
            problem = context_name_problem(name)
            if problem is not None:
                raise PackError(f"{path} is not a valid context file name: {problem}")
            info = _lstat(path)
            if stat.S_ISLNK(info.st_mode):
                raise PackError(_link_refusal(path))
            if stat.S_ISDIR(info.st_mode):
                folders.append(name)
                continue
            if not stat.S_ISREG(info.st_mode):
                raise PackError(f"{path} is not a regular file")
            if info.st_size > CONTEXT_MAX_BYTES:
                raise PackError(
                    f"{path} is {info.st_size} bytes; intake copies a context file of at most "
                    f"{CONTEXT_MAX_BYTES} bytes"
                )
            names.append(name)
            if len(names) > CONTEXT_MAX_FILES:
                raise PackError(
                    f"target pack {pack} has more than {CONTEXT_MAX_FILES} files under "
                    f"{CONTEXT_DIR}/; intake copies at most {CONTEXT_MAX_FILES}"
                )
    return sorted(names)


def _lstat(path: Path) -> os.stat_result:
    """-> os.lstat(path), or a PackError that names `path`."""
    try:
        return os.lstat(path)
    except OSError as exc:
        raise PackError(f"{path} cannot be read: {exc.strerror or exc}") from exc


def _link_refusal(path: Path) -> str:
    return (
        f"{path} is a symbolic link, and intake copies no link from a pack's {CONTEXT_DIR}/: "
        "a link can name a file outside the pack"
    )


def copy_pack(pack: Path, run: RunPaths) -> dict:
    """Copy the target pack at `pack` into run.pack_dir, and return the manifest's pack field.

    -> {"files": {name: sha256}}, one entry per file copied, hashed from the
    copy. Only the pack's own files are copied, each file under context/
    included: their bytes, and not their mode or their times. The pack is
    checked first, and then every file is read before 00-pack/ is made, so a
    PackError leaves no 00-pack/.

    Each file is read with pack.read_pack_file, as calibrate reads a pack, so
    no pack file is opened for a blocking read, and a file that is not a
    regular file is a PackError that names it, even when it was swapped in
    after the check. Measured with shutil.copyfile, which this replaces, on a
    file swapped in after the check: a link to /dev/null was copied as an empty
    file, with no error, and a FIFO or a directory raised shutil's own OSError,
    not a PackError.
    """
    return _write_pack(_read_pack(pack), run.pack_dir)


def _read_pack(pack: Path) -> dict[str, bytes]:
    """-> {name: bytes} for each pack file at `pack`, checked, or a PackError.

    The read half of copy_pack. intake() calls it before it mints the run, so
    a pack file that cannot be read mints nothing.
    """
    pack = Path(pack)
    return {name: read_pack_file(pack / name) for name in _pack_files(pack)}


def _write_pack(contents: dict[str, bytes], folder: Path) -> dict:
    """Write the bytes _read_pack read into `folder`, which it makes -> the manifest's pack field.

    intake writes into run.pack_dir. repack writes into a temporary folder of
    the run, and then moves that folder to run.pack_dir.
    """
    folder.mkdir()
    files = {}
    for name, data in contents.items():
        path = folder / name
        # A context file's name holds its folders, which are made as needed.
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        files[name] = sha256_of(path)
    return {"files": files}


def _phase_for_manifest(triage: dict) -> dict | None:
    """The manifest's phase block, from the sealed triage record, or None.

    `number` and `deferred_kinds` are copied verbatim -- gate 0 ratified them, and a
    re-derivation here would be a second answer to a settled question.
    `deferred_count` is added because intake is the stage that knows it exactly, it
    having just read the dispositions, and because reconcile-seal reads the manifest
    and never 00-triage.json: the count has no other route to the world model that
    reports it.

    Counted from the record's own `defer` dispositions rather than from the plan, so
    the number describes what was actually sealed rather than what was intended.
    refs.check_admitted_inputs recomputes it, which makes it arithmetic a reader can
    check rather than testimony -- check_slices' `bytes` discipline, two artifacts
    later.
    """
    block = phase_mod.read(triage)
    if block is None:
        return None
    return {
        "number": block.get("number"),
        "deferred_kinds": list(block.get("deferred_kinds") or []),
        "deferred_count": sum(
            1
            for d in triage.get("dispositions") or []
            if isinstance(d, dict) and d.get("disposition") == phase_mod.DEFER
        ),
    }


def _resolvable_root_index(root_index, roots) -> bool:
    """Whether `root_index` is a usable index into `roots`.

    One spelling, read by `_container_path` (for the container a
    container_element was exploded from) and by `admit_from_triage` (for each
    admitted corpus candidate). Both were indexing `request.corpus_roots` with
    a number the catalogue supplied and neither layer checks against the list's
    actual length; `_container_path` had this test inline and the admit loop had
    none at all, which is how a hand-edited `root_index` reached `roots[5]` and
    raised IndexError out of main().

    `isinstance(root_index, bool)` is excluded explicitly because
    `isinstance(True, int)` is True in Python, and `roots[True]` silently reads
    the *second* corpus root rather than raising -- the wrong file, with no
    error anywhere, which is the failure mode `_container_path`'s docstring
    already says resolving independently exists to prevent.
    """
    return (
        isinstance(root_index, int)
        and not isinstance(root_index, bool)
        and 0 <= root_index < len(roots)
    )


def _container_path(candidate: dict, run: RunPaths) -> Path:
    """The on-disk location of the container a container_element was exploded from.

    Deliberately takes only `candidate` and `run`, not a `source_root`: the
    container being resolved here is a *different* catalogue candidate from
    the one materialise was called for, and that candidate carries its own
    `root_index` into 00-catalogue.json's `request.corpus_roots` -- which need
    not be the same root the caller resolved for the element being admitted.
    survey.py's own per-root walk_corpus loop is exactly why: a multi-root
    survey assigns root_index per root, so a container living under
    corpus_roots[1] must resolve correctly even when the admitted element's own
    materialise call was handed corpus_roots[0] as `source_root`. Joining
    `source_root` with the container's path (as if the two candidates always
    shared a root) would sometimes still resolve -- by accident, in the common
    single-root case -- and sometimes silently read the wrong file, or none at
    all. Resolving independently, against the catalogue's own record of the
    container's root, is what keeps that failure from being silent.

    check_catalogue already reports a container_element whose container
    candidate_id does not resolve, so this raises ArtifactError rather than
    duplicating that check with a second finding shape.
    """
    container_id = candidate["container"]["candidate_id"]
    try:
        catalogue = read_json(run.catalogue)
    except ArtifactError as exc:
        raise ArtifactError(f"cannot resolve container {container_id!r}: {exc}") from exc
    for entry in catalogue.get("candidates", []):
        if not isinstance(entry, dict) or entry.get("candidate_id") != container_id:
            continue
        path = entry.get("path")
        if not path:
            raise ArtifactError(
                f"candidate {container_id!r} in {run.catalogue} has no path to resolve"
            )
        if Path(path).is_absolute():
            return Path(path)
        roots = catalogue.get("request", {}).get("corpus_roots", [])
        root_index = entry.get("root_index")
        if not _resolvable_root_index(root_index, roots):
            raise ArtifactError(
                f"candidate {container_id!r} in {run.catalogue} has an invalid "
                f"root_index {root_index!r} for {len(roots)} corpus_roots"
            )
        return Path(roots[root_index]) / path
    raise ArtifactError(
        f"no such candidate {container_id!r} in {run.catalogue} to have been exploded from"
    )


def _materialise_field_problems(candidate: dict) -> list[str]:
    """Why `materialise` could not read this candidate, one phrase per field.

    Mirrors exactly the subscripts materialise and _container_path perform, so
    that admit_from_triage can report them before anything is created rather
    than let a KeyError escape. Empty means materialise can index everything.
    """
    problems = []
    if not isinstance(candidate.get("kind"), str):
        problems.append(f"has a missing or non-string kind {candidate.get('kind')!r}")
    # Not a subscript materialise performs, but the digest admit_from_triage
    # compares the current bytes against before anything is created.
    if not isinstance(candidate.get("sha256"), str):
        problems.append(f"has a missing or non-string sha256 {candidate.get('sha256')!r}")
    origin = candidate.get("origin")
    if origin == "container_element":
        container = candidate.get("container")
        if not isinstance(container, dict):
            problems.append(f"has a missing or non-object container {container!r}")
        else:
            for key in ("candidate_id", "json_pointer"):
                if not isinstance(container.get(key), str):
                    problems.append(
                        f"has a missing or non-string container {key} {container.get(key)!r}"
                    )
        return problems
    if not isinstance(candidate.get("path"), str):
        problems.append(f"has a missing or non-string path {candidate.get('path')!r}")
    if origin == "projection" and not isinstance(candidate.get("provenance"), dict):
        problems.append(f"has a missing or non-object provenance {candidate.get('provenance')!r}")
    return problems


def _check_container_element(candidate: dict, run: RunPaths) -> tuple[bytes, str, str]:
    """Raise ArtifactError if `materialise` could not resolve this container element.

    Returns what it checked: the element's canonical bytes, the sha256 of those
    bytes it compared with the catalogue, and the sha256 of the container bytes
    they were parsed from. admit_from_triage hands all three to materialise,
    which writes and records them rather than reading the container again -- a
    re-read would admit whatever the file held by then, not what was checked.
    This is the one place a container element's digest is compared.

    Runs the same three steps materialise does -- read the container, parse it,
    resolve the pointer -- so admit_from_triage can refuse before anything is
    created. Each failure is an ArtifactError (exit 2), not a finding, for
    _container_path's reason: the corpus changed after survey recorded it, or
    survey recorded it wrong, and no stage re-dispatch can repair either -- a
    human re-runs survey. A source file deleted after survey is exit 2 for the
    same reason. _container_path's own ArtifactError and an OSError on read
    propagate unchanged.
    """
    pointer = candidate["container"]["json_pointer"]
    # Checked before the file is read: a pointer that is neither "" nor
    # "/..." is a catalogue defect whatever the container holds.
    if pointer != "" and not pointer.startswith("/"):
        raise ArtifactError(
            f"candidate {candidate.get('candidate_id')!r} in {run.catalogue} has a "
            f"container json_pointer {pointer!r} that is not a JSON pointer"
        )
    container_file = _container_path(candidate, run)
    # Read once, as bytes, so the provenance hash and the parsed element come
    # from the same read.
    raw = container_file.read_bytes()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except NOT_JSON_ERRORS as exc:
        # The shared list: its ValueError covers JSONDecodeError,
        # UnicodeDecodeError and the over-long-integer guard alike.
        raise ArtifactError(
            f"container file {container_file} is not valid JSON ({type(exc).__name__}); "
            "the corpus changed since survey, so re-run survey"
        ) from exc
    element = resolve_pointer(payload, pointer)
    if element is UNSET:
        raise ArtifactError(
            f"json_pointer {pointer!r} no longer resolves in container file "
            f"{container_file}; the corpus changed since survey, so re-run survey"
        )
    # A pointer that still resolves says nothing about what it resolves *to*:
    # an element edited in place keeps its pointer. Hashed exactly as
    # materialise will write it, so the comparison is against the bytes the
    # run would actually admit.
    body = canonical_bytes(element)
    digest = hashlib.sha256(body).hexdigest()
    _refuse_changed_digest(
        candidate,
        digest,
        f"element {pointer!r} of container file {container_file}",
    )
    return body, digest, hashlib.sha256(raw).hexdigest()


def _source_path(candidate: dict, source_root: Path) -> Path:
    """Where a corpus or projection candidate's bytes live; see materialise."""
    raw_path = candidate["path"]
    return Path(raw_path) if Path(raw_path).is_absolute() else Path(source_root) / raw_path


def _refuse_changed_digest(candidate: dict, current: str, described: str) -> None:
    """Raise ArtifactError if `current` is not the digest the catalogue recorded.

    Gate 0 approved the bytes survey (or adopt-projection) hashed, and nothing
    downstream reads the corpus again, so admitting different bytes would build
    the run on an input nobody reviewed. refs.check_inputs cannot catch it: it
    compares against the manifest intake writes from these same bytes. Exit 2
    for _check_container_element's reason -- the remedy is a human re-running
    survey, not a stage.
    """
    recorded = candidate["sha256"]
    if current == recorded:
        return
    if candidate.get("origin") == "projection":
        remedy = "re-adopt the projection with adopt-projection"
    else:
        remedy = "re-run survey"
    raise ArtifactError(
        f"{described} (candidate {candidate.get('candidate_id')!r}) changed since it was "
        f"catalogued (catalogue sha256 {recorded}, now {current}); {remedy}"
    )


def materialise(
    run: RunPaths,
    *,
    candidate: dict,
    source_root: Path,
    artifact_id: str,
    checked: tuple[bytes, str, str] | None = None,
) -> dict:
    """Put one admitted candidate into 00-inputs/ and describe it for the manifest.

    A corpus or projection candidate is copied byte for byte, from
    `source_root / candidate["path"]` unless that path is already absolute --
    a projection the human manufactured is not relative to anything survey
    walked, and `Path(source_root) / "/abs/path"` returning the absolute path
    unchanged is an accident of pathlib's `/` operator that this makes
    explicit rather than relying on.

    A container element is *written* from the container's parsed contents
    through canonical_bytes -- the same function survey hashed it with. Two
    spellings of "the canonical form" would make every exploded input report a
    mismatch.

    What is recorded comes from what was written. A copied file's `sha256` and
    `bytes` are taken from one read of the *stored* copy in 00-inputs/, never
    from the source, and that digest is compared with the catalogue's sha256;
    a mismatch raises ArtifactError (exit 2, as _refuse_changed_digest words
    it) and admit_from_triage removes 00-inputs/. admit_from_triage also checks
    every copied candidate before anything is created, which refuses the
    common case early; this second check closes the window between that check
    and the copy. refs.check_inputs later re-hashes 00-inputs/ against this
    manifest, which proves the copy is intact, not that it is what gate 0
    approved -- so the comparison has to happen here.

    A container element is compared once, in _check_container_element, and
    materialise writes exactly the bytes that check approved (`checked`, or a
    fresh check when not given) and records the digest it compared. There is
    no window to close: nothing is re-read between the check and the write.
    """
    origin = candidate.get("origin")
    if origin == "container_element":
        container_file = _container_path(candidate, run)
        if checked is None:
            checked = _check_container_element(candidate, run)
        # Written from the checked bytes rather than a re-read: a container
        # edited after the check was otherwise admitted as the edited element.
        body, digest, container_sha256 = checked
        # Same rule as the corpus/projection branch below: one definition of how
        # an input's on-disk filename is derived, not two. stored_name needs only
        # a suffix from its `source` argument, and a container element is always
        # written as JSON, so a synthetic path supplies exactly that -- there is
        # no real source file to point at.
        stored_as = planned_stored_name(candidate, artifact_id)
        (run.inputs_dir / stored_as).write_bytes(body)
        return {
            "artifact_id": artifact_id,
            "source_path": f"{container_file}#{candidate['container']['json_pointer']}",
            "stored_as": stored_as,
            "sha256": digest,
            "kind": candidate["kind"],
            "bytes": len(body),
            "provenance": {
                "container_sha256": container_sha256,
                "json_pointer": candidate["container"]["json_pointer"],
            },
        }

    source = _source_path(candidate, source_root)
    stored_as = planned_stored_name(candidate, artifact_id)
    stored = run.inputs_dir / stored_as
    shutil.copy2(source, stored)
    # One read of the stored copy supplies both the hash and the size. Reading
    # the source again instead admitted an edit landing after the early check
    # with exit 0, and one landing between the copy and the hash recorded a
    # digest the stored copy did not have, so check-refs blamed 00-inputs/.
    written = stored.read_bytes()
    digest = hashlib.sha256(written).hexdigest()
    _refuse_changed_digest(candidate, digest, f"file {source}")
    entry = {
        "artifact_id": artifact_id,
        "source_path": str(source),
        "stored_as": stored_as,
        "sha256": digest,
        "kind": candidate["kind"],
        "bytes": len(written),
    }
    if origin == "projection":
        entry["provenance"] = dict(candidate["provenance"])
    return entry


def intake(
    *,
    inputs: list[Path],
    runs_dir: Path,
    target_name: str,
    target_interface: str,
    max_rounds: int,
    max_scenarios: int,
    now: datetime | None = None,
    pack: Path | None = None,
    llm_judge: bool = False,
) -> RunPaths:
    """Create a run directory, register the inputs, and write the manifest.

    Returns the RunPaths for the new run. Refuses to touch an existing run
    directory: a re-run gets a new id so the old artifacts stay diffable.

    A caller of mint_run() and register(), so its behaviour cannot drift from
    theirs -- but every argument check below still runs *before* mint_run is
    called, exactly where it ran before the split: a bad --target-name or
    --max-rounds must mint nothing, not a run directory with no manifest.

    `pack`, when given, is a target pack's directory. It is checked and read
    before the run is minted too, and the bytes read are then written into the
    run as 00-pack/.
    """
    if not inputs:
        raise UsageError("intake needs at least one input artifact")
    # Refused here rather than left for the manifest schema, exactly as
    # manifest.record_stage refuses a blank --model and an unknown --effort. All
    # four of these come from the person or orchestrator invoking intake, and
    # all four have a constraint in manifest-0.1.json: minLength 1 on both
    # target strings, minimum 1 on both limits. Minting the run anyway exited 0
    # and printed a run directory, and the defect surfaced steps later as three
    # findings against manifest.json -- an artifact no repair prompt can ever
    # fix, because intake is code and no skill wrote it. Stricter than the
    # schema on the strings, for record_stage's reason: "   " satisfies
    # minLength: 1 but names no target anyone could act on.
    for label, value in (("--target-name", target_name), ("--target-interface", target_interface)):
        if not isinstance(value, str) or not value.strip():
            raise UsageError(f"intake needs a non-empty {label}, got {value!r}")
        # Refused for decide's and set-limit's reason (manifest.is_encodable):
        # bytes that are not UTF-8 arrive as lone surrogates, and write_json
        # raised UnicodeEncodeError at the manifest *after* mint_run had copied
        # the inputs -- exit 1 with empty stdout, and a run folder with no
        # manifest. Checked here so a refusal mints nothing at all.
        if not is_encodable(value):
            raise UsageError(f"intake needs {label} to be valid UTF-8, got {value!r}")
    for label, value in (("--max-rounds", max_rounds), ("--max-scenarios", max_scenarios)):
        # isinstance-checked because intake is a library function too: argparse's
        # type=int protects the CLI, but a direct caller passing 2.5 or "2" would
        # otherwise write a manifest the schema rejects for its *type* rather
        # than its value, which is the same class of defect one step further out.
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise UsageError(f"intake needs {label} to be an integer >= 1, got {value!r}")
    inputs = [Path(p) for p in inputs]
    for path in inputs:
        if not path.is_file():
            raise FileNotFoundError(f"input artifact does not exist: {path}")

    # Every stored name is computed, and checked for a repeat, before the run is
    # minted: a collision is the person's input set, exactly like a missing
    # input above, so it is a UsageError (exit 2) that leaves nothing behind.
    # slug() leaves no dot in an id, so this cannot fire today on this path; it
    # is held here anyway so that a change to slug() cannot reopen the
    # silent-overwrite defect stored_name_collisions describes.
    ids = _unique_ids(inputs)
    names = [stored_name(artifact_id, path) for path, artifact_id in zip(inputs, ids, strict=True)]
    collisions = stored_name_collisions(list(zip(ids, names, strict=True)))
    if collisions:
        raise UsageError("intake refused: " + "; ".join(_collision_message(*c) for c in collisions))
    # The pack is the person's input too, so a refused one is a PackError (exit
    # 2) that mints nothing. Its bytes are read here, before mint_run, and the
    # copy below writes these bytes. So a file that changes after the check,
    # for example one that becomes unreadable or stops being a regular file, is
    # refused here as well. Read after mint_run, as it was, such a file left a
    # run with 00-inputs/ filled and no manifest.
    pack_contents = _read_pack(pack) if pack is not None else None

    run, stamp = mint_run(runs_dir, now=now)
    run.inputs_dir.mkdir(parents=True)
    entries = []
    for path, artifact_id, stored_as in zip(inputs, ids, names, strict=True):
        destination = run.inputs_dir / stored_as
        shutil.copy2(path, destination)
        entries.append(
            {
                "artifact_id": artifact_id,
                "source_path": str(path),
                "stored_as": stored_as,
                "sha256": sha256_of(path),
                "kind": classify(path),
                "bytes": path.stat().st_size,
            }
        )

    register(
        run,
        entries=entries,
        target_name=target_name,
        target_interface=target_interface,
        max_rounds=max_rounds,
        max_scenarios=max_scenarios,
        created=stamp,
        pack=_write_pack(pack_contents, run.pack_dir) if pack_contents is not None else None,
        llm_judge=llm_judge,
    )
    return run


def _registration_from_catalogue(run: RunPaths, catalogue: dict) -> tuple[dict, list[Finding]]:
    """register()'s five arguments, read out of the catalogue, or findings.

    Every read below was a bare index -- `catalogue["request"]["target"]["name"]`,
    `["limits"]["max_rounds"]`, `datetime.strptime(catalogue["created_utc"], ...)`
    -- and every one of them ran *after* the 00-inputs/ materialise loop and
    *outside* the try whose except cleans it up. Deleting `request.target` from
    a surveyed catalogue, which is exactly the hand-edit gate 0 authorises, was
    measured to breach the exit-code contract three ways at once: the KeyError
    escaped cli.py's `(UsageError, ArtifactError, OSError)` catch and left
    main() with exit 1 and empty stdout; 00-inputs/ stayed behind fully
    populated; and every retry after repairing the catalogue then died on
    `[Errno 17] File exists` at exit 2, so the run was permanently unusable
    rather than repairable.

    So this runs *before* the mkdir, alongside the corpus_roots check that was
    already there -- a malformed catalogue leaves no directory behind at all --
    and returns findings against 00-catalogue.json, where the defect lives,
    with a pointer at the key that is wrong. Stricter than the manifest schema
    on the two target strings and on both limits, for the reason intake()'s own
    argument checks give: "   " satisfies minLength: 1 but names no target
    anyone could act on, and a manifest written from a limit the schema rejects
    surfaces steps later as a finding against an artifact no repair prompt can
    fix.
    """
    out: list[Finding] = []

    def report(pointer: str, message: str) -> None:
        out.append(Finding(run.catalogue, "internal", pointer, message))

    request = catalogue.get("request")
    if not isinstance(request, dict):
        report(
            "/request",
            "request is missing or not an object; intake --run mints the manifest from it and "
            "has nothing to read",
        )
        return {}, out

    target = request.get("target")
    values: dict[str, object] = {}
    if not isinstance(target, dict):
        report(
            "/request/target",
            "target is missing or not an object; the manifest's target block is minted from it",
        )
    else:
        for key in ("name", "interface"):
            value = target.get(key)
            if not isinstance(value, str) or not value.strip():
                report(
                    f"/request/target/{key}",
                    f"target.{key} is missing or blank; manifest.target.{key} is minted from it "
                    "and cannot be empty",
                )
            else:
                values[f"target_{key}"] = value

    limits = request.get("limits")
    if not isinstance(limits, dict):
        report(
            "/request/limits",
            "limits is missing or not an object; the manifest's limits block is minted from it",
        )
    else:
        for key in ("max_rounds", "max_scenarios"):
            value = limits.get(key)
            # isinstance(True, int) is True, so bool is excluded explicitly --
            # the same guard intake() and survey() apply to the same two
            # limits, because JSON `true` is not an integer to the manifest
            # schema either.
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                report(
                    f"/request/limits/{key}",
                    f"limits.{key} is {value!r}, not an integer >= 1; manifest.limits.{key} is "
                    "minted from it and the manifest schema requires one",
                )
            else:
                values[key] = value

    created = catalogue.get("created_utc")
    try:
        # TypeError as well as ValueError: strptime raises TypeError, not
        # ValueError, when created_utc is absent (None) or is a number rather
        # than a string, and both escaped main() identically before this guard.
        values["created"] = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except (TypeError, ValueError):
        report(
            "/created_utc",
            f"created_utc is {created!r}, not a UTC stamp in manifest.UTC_FORMAT "
            "('%Y-%m-%dT%H:%M:%SZ'); manifest.created_utc is minted from it",
        )

    return values, out


def read_stage_record(path: Path, consequence: str) -> tuple[object, list[Finding]]:
    """Read 00-catalogue.json or 00-triage.json for intake --run or adopt-projection.

    Returns `(document, [])`, or `(None, [finding])` when the file is there and
    readable but its *content* is not a JSON document: it does not parse, it is
    not UTF-8, or it nests too deep for the decoder. That is one exit-1 finding
    naming the file, worded like the `null`-document finding each caller already
    returns, because survey and the triage family wrote this file and a stage
    defect must never surface as 2 (T-173's ruling). Before this helper,
    read_json's ArtifactError for a cut-off file reached cli.py's
    `(UsageError, ArtifactError, OSError)` catch and exited 2, while a `null`
    one exited 1 and `validate --stage triage-seal` called the same file a
    stage defect -- three answers for one broken file.

    Where the line falls, and why: only the content is a finding. A missing
    file (read_json's ArtifactError from FileNotFoundError) is re-raised, and a
    PermissionError or any other OSError propagates untouched, so cli.py still
    maps both to exit 2 -- no stage re-dispatch fixes a deleted file or a chmod.
    `consequence` finishes the sentence, naming what the caller cannot do.
    """
    try:
        return read_json(path), []
    except ArtifactError as exc:
        # RecursionError is read_json's own now (a pathologically nested
        # document; see _json_or_none above), so it arrives here as the cause
        # of an ArtifactError like the other two content failures.
        # The over-long-integer ValueError (T-251's branch in read_json) is a
        # content failure too: before T-253 this check listed only the other
        # three, so a 00-catalogue.json holding a 5000-digit number re-raised
        # here and exited 2 where a cut-off one gives this exit-1 finding.
        # NOT_JSON_ERRORS covers all four; a missing file's cause is
        # FileNotFoundError, which it does not, so that still re-raises.
        cause = exc.__cause__
        if not isinstance(cause, NOT_JSON_ERRORS):
            raise
        if isinstance(cause, RecursionError):
            detail = "nested too deeply to decode"
        elif isinstance(cause, (json.JSONDecodeError, UnicodeDecodeError)):
            detail = str(cause)
        else:
            detail = "a number has too many digits to decode"
    return None, [
        Finding(
            path,
            "internal",
            "",
            f"expected a JSON object, found unparseable text ({detail}); {consequence}",
        )
    ]


def admit_from_triage(
    run: RunPaths, *, pack: Path | None = None, llm_judge: bool = False
) -> list[Finding]:
    """Register every admitted candidate and write the manifest.

    Returns findings and writes nothing when the triage record is internally
    inconsistent: that is a repairable stage defect at exit 1, fixed by
    re-dispatching triage. Only an unreadable or absent artifact is a
    UsageError, which cli.py maps to 2 -- the distinction the orchestrator
    branches on.

    `pack`, when given, is a target pack's directory, copied into the run as
    00-pack/ with the inputs. survey takes no pack, so admission is where a
    triage run gets one. A refused pack is a PackError (exit 2), and the run is
    left as it was.
    """
    if not run.triage.is_file():
        raise UsageError(
            f"no triage record at {run.triage}; run the triage stage before intake --run"
        )
    if not run.catalogue.is_file():
        raise UsageError(f"no catalogue at {run.catalogue}; this run was not minted by survey")
    if run.manifest.exists():
        raise FileExistsError(
            f"manifest already exists: {run.manifest}; a re-run gets a new run id so the old "
            "artifacts stay diffable"
        )

    # Unparseable content is a finding, not exit 2 -- see read_stage_record.
    # Ahead of check_triage, not after it: check_triage reads both files
    # through read_json_or_none, so a cut-off catalogue reaches it as "absent"
    # and could come back as reference findings against 00-triage.json -- a 1
    # naming the wrong artifact. The catalogue first, matching the order of
    # the null-document loop below.
    consequence = "intake --run cannot read the admitted candidates from it"
    catalogue, unparseable = read_stage_record(run.catalogue, consequence)
    if unparseable:
        return unparseable
    triage, unparseable = read_stage_record(run.triage, consequence)
    if unparseable:
        return unparseable

    findings = check_triage(run)
    if findings:
        return findings

    # check_triage lets a non-object document, or a non-list candidates /
    # dispositions value, through, and the .get() and iteration below would
    # then raise AttributeError/TypeError -- which cli.py's intake --run block
    # does not catch, so it escaped as exit 1 with empty stdout, the one
    # failure the exit-code contract forbids. Same guard as triage.py's
    # adopt_projection: a finding against the file, before anything is written.
    for path, doc in ((run.catalogue, catalogue), (run.triage, triage)):
        if not isinstance(doc, dict):
            return [
                Finding(
                    path,
                    "internal",
                    "",
                    f"expected a JSON object, found {doc!r}; intake --run cannot read "
                    "the admitted candidates from it",
                )
            ]
    for path, doc, key in (
        (run.catalogue, catalogue, "candidates"),
        (run.triage, triage, "dispositions"),
    ):
        value = doc.get(key)
        if value is not None and not isinstance(value, list):
            return [
                Finding(
                    path,
                    "internal",
                    f"/{key}",
                    f"expected a list, found {value!r}; intake --run cannot read the "
                    "admitted candidates from it",
                )
            ]
    candidates = {
        c["candidate_id"]: c
        for c in catalogue.get("candidates") or []
        if isinstance(c, dict) and isinstance(c.get("candidate_id"), str)
    }
    admits = sorted(
        (
            d
            for d in triage.get("dispositions") or []
            if isinstance(d, dict) and d.get("disposition") == "admit"
        ),
        key=admit_sort_key,
    )
    if not admits:
        # check_triage already reports this (admits == 0 with a non-empty
        # dispositions list) whenever the schema-required minItems: 1 on
        # dispositions holds, so this is a defensive backstop rather than the
        # primary source of the finding -- kept because admit_from_triage does
        # not itself assume layer 1 has already run.
        return [Finding(run.triage, "refs", "/dispositions", "no candidate was admitted")]

    # check_triage's own "no such candidate" check is gated behind `if
    # candidates` (refs.py), so it is silent whenever the catalogue's own
    # candidates list is empty or carries no valid string ids -- a degenerate
    # catalogue can pass that gate with an admit disposition naming a
    # candidate that does not exist. admit_from_triage checks this itself,
    # unconditionally, for the same reason as the check above: an unresolved
    # candidate_id must come back as a finding against 00-triage.json, not
    # the KeyError that indexing `candidates` below would otherwise raise --
    # an uncaught exception here would escape every handler as an
    # empty-stdout exit 1, indistinguishable from a crashed harness rather
    # than a repairable stage defect.
    # key=repr rather than the bare default: a malformed disposition's
    # candidate_id need not even be a string on an unvalidated artifact (see
    # the "does not itself assume layer 1 has already run" comment above),
    # and sorted() over a set mixing None/int/str raises TypeError -- which
    # would reintroduce exactly the crash this check exists to prevent.
    unknown = sorted({d.get("candidate_id") for d in admits} - set(candidates), key=repr)
    if unknown:
        return [
            Finding(
                run.triage,
                "refs",
                "/dispositions",
                f"admitted candidate {cid!r} is not in the catalogue",
            )
            for cid in unknown
        ]

    admitted = [candidates[d["candidate_id"]] for d in admits]

    # catalogue["request"]["corpus_roots"] would raise KeyError on an
    # unvalidated catalogue -- the same "does not itself assume layer 1 has
    # already run" reasoning as the unknown-candidate check above, and for
    # the same consequence: an uncaught KeyError here would escape main()'s
    # narrow (UsageError, ArtifactError, OSError) catch as a traceback,
    # exactly the empty-stdout-exit-1 shape the exit-code contract forbids.
    # A malformed catalogue is a repairable stage defect, and this function
    # already returns findings for one (see above), so this becomes one
    # too -- against run.catalogue, where the defect actually lives.
    request = catalogue.get("request")
    roots = request.get("corpus_roots") if isinstance(request, dict) else None
    if not isinstance(roots, list) or not roots:
        return [
            Finding(
                run.catalogue,
                "internal",
                "/request/corpus_roots",
                "corpus_roots is missing, empty, or not a list; intake --run cannot resolve "
                "which corpus root each admitted candidate came from",
            )
        ]
    # A non-empty list is not yet a list of roots: `Path(7)` in the loop below
    # and in `_container_path` was measured to raise TypeError straight out of
    # main() -- exit 1 with empty stdout -- and `Path("")` silently resolves to
    # the current folder, copying from wherever intake happened to be run. Same
    # outcome, artifact and placement as the check just above (before the
    # mkdir), one finding per bad entry so a human knows which one to repair.
    entry_findings = [
        Finding(
            run.catalogue,
            "internal",
            f"/request/corpus_roots/{i}",
            f"corpus_roots entry {root!r} is not a non-empty string; intake --run cannot "
            "resolve a corpus root from it",
        )
        for i, root in enumerate(roots)
        if not isinstance(root, str) or not root
    ]
    if entry_findings:
        return entry_findings
    # `roots[candidate.get("root_index", 0)]` in the loop below is an index into
    # a list whose length nothing has checked against the value the catalogue
    # supplies. `_container_path` already guards its own copy of exactly this
    # lookup, with exactly this reasoning, for the container it resolves; a
    # *corpus* candidate's root_index had no such guard, and a hand-edited
    # root_index of 5 against one corpus root was measured to raise IndexError
    # (a string one, TypeError) straight out of main() -- the cleanup below
    # fired, so the run stayed retryable, but the exit was still 1 with empty
    # stdout. Checked here rather than in the loop so a malformed catalogue
    # leaves no directory behind at all, and reported per candidate so a human
    # repairing 00-catalogue.json is told which one is wrong.
    root_findings = [
        Finding(
            run.catalogue,
            "internal",
            "/candidates",
            f"admitted candidate {candidate.get('candidate_id')!r} has an invalid root_index "
            f"{candidate.get('root_index')!r} for {len(roots)} corpus_roots",
        )
        for candidate in admitted
        if not _resolvable_root_index(candidate.get("root_index", 0), roots)
    ]
    if root_findings:
        return root_findings

    # materialise (and _container_path) index `kind`, `path`, `provenance` and
    # `container` with plain subscripts, and an admitted catalogue entry missing
    # one was measured to raise KeyError straight out of main(): exit 1 with
    # empty stdout, the shape the exit-code contract forbids. Same reasoning and
    # placement as the root_index check above -- before the mkdir, one finding
    # per candidate, against the catalogue where the defect lives.
    field_findings = [
        Finding(
            run.catalogue,
            "internal",
            "/candidates",
            f"admitted candidate {candidate.get('candidate_id')!r} {problem}",
        )
        for candidate in admitted
        for problem in _materialise_field_problems(candidate)
    ]
    if field_findings:
        return field_findings

    # Before the mkdir, exactly like the corpus_roots check just above and for
    # the same reason: a catalogue this function cannot mint a manifest from
    # must leave no half-created run behind. Reading these five values here
    # rather than at the register() call below is the fix for the measured
    # breach _registration_from_catalogue's docstring records.
    registration, findings = _registration_from_catalogue(run, catalogue)
    if findings:
        return findings

    # Every artifact id and stored name is fixed before the mkdir, for the
    # reason the checks above are: a candidate set intake cannot copy without
    # one file replacing another must leave no half-created run behind. The
    # ids are minted here, once, and the loop below uses these same ones.
    used: dict[str, int] = {}
    artifact_ids = [_unique_artifact_id(c["candidate_id"], used) for c in admitted]
    collisions = stored_name_collisions(
        [
            (artifact_id, planned_stored_name(candidate, artifact_id))
            for candidate, artifact_id in zip(admitted, artifact_ids, strict=True)
        ]
    )
    if collisions:
        # A finding against the catalogue, not a UsageError: the ids are
        # candidate ids a stage (or adopt-projection, from a model-minted
        # projection id) wrote, so this is a defect in the run's own
        # artifacts, and a stage defect must never surface as exit 2.
        return [
            Finding(run.catalogue, "refs", "/candidates", _collision_message(*c))
            for c in collisions
        ]

    # A container element's pointer and container file are only as current as
    # the survey that recorded them: a container edited in the corpus while
    # gate 0 was under review was measured to raise ValueError (a pointer
    # without a leading "/"), TypeError (canonical_bytes of an UNSET element)
    # or JSONDecodeError out of materialise -- exit 1, empty stdout. Checked
    # here, before the mkdir, so nothing is left behind; each is exit 2 rather
    # than a finding, because the remedy is re-running survey, not a stage.
    # The same loop compares every admitted candidate's current bytes with the
    # sha256 the catalogue recorded: a file edited after gate 0 approved it was
    # measured to be admitted silently -- exit 0, check-refs clean -- because
    # check_inputs compares against the manifest written from the edited bytes.
    # A source deleted since survey raises OSError here, also before the mkdir.
    # Last of the checks, so a catalogue defect that is a finding (exit 1) is
    # reported as one rather than masked by an exit 2 about the corpus.
    # The checked element bytes are kept and handed to materialise, which
    # writes them rather than re-reading the container (see materialise).
    checked: dict[int, tuple[bytes, str, str]] = {}
    for index, candidate in enumerate(admitted):
        if candidate.get("origin") == "container_element":
            checked[index] = _check_container_element(candidate, run)
        else:
            source = _source_path(candidate, Path(roots[candidate.get("root_index", 0)]))
            _refuse_changed_digest(candidate, sha256_of(source), f"file {source}")

    # After the corpus checks, for the reason they come last: a catalogue defect
    # that is a finding is reported as one. A 00-pack/ that is already in the
    # run is refused here, before anything is written, because the cleanup below
    # removes 00-pack/ and must remove only a copy that this call made.
    if pack is not None:
        pack = Path(pack)
        _pack_files(pack)
        if run.pack_dir.exists():
            raise FileExistsError(
                f"{run.pack_dir} already exists; intake --run copies the pack there "
                "and does not replace a copy that it did not make"
            )

    run.inputs_dir.mkdir(parents=True)
    try:
        entries = []
        for index, (candidate, artifact_id) in enumerate(zip(admitted, artifact_ids, strict=True)):
            # A multi-root survey assigns root_index per corpus root (survey.py's
            # own per-root walk_corpus loop), so each admitted candidate resolves
            # against *its own* root rather than corpus_roots[0] -- defaulting to
            # 0 only for a candidate that predates root_index (there are none in
            # this build, but the field is optional in the schema).
            source_root = Path(roots[candidate.get("root_index", 0)])
            entries.append(
                materialise(
                    run,
                    candidate=candidate,
                    source_root=source_root,
                    artifact_id=artifact_id,
                    checked=checked.get(index),
                )
            )
        # Inside the try, not after it. The five arguments are already read and
        # checked (above, before the mkdir), so nothing here can raise the
        # KeyError this used to -- but register() itself can still fail, on a
        # read-only run directory or a full disk, and a failure there outside
        # this try left 00-inputs/ populated with no manifest and every retry
        # dead on FileExistsError. Whatever the reason a run does not get its
        # manifest, it comes back to its pre-admission state and the same call
        # can simply be made again.
        register(
            run,
            entries=entries,
            target_name=registration["target_name"],
            target_interface=registration["target_interface"],
            max_rounds=registration["max_rounds"],
            max_scenarios=registration["max_scenarios"],
            created=registration["created"],
            phase=_phase_for_manifest(triage),
            pack=copy_pack(pack, run) if pack is not None else None,
            llm_judge=llm_judge,
        )
    except Exception:
        # A source file can vanish between survey and intake -- deleted,
        # moved, permissions changed -- and materialise raises partway
        # through the loop, having already copied some candidates in. Left
        # alone, that leaves 00-inputs/ half-populated with no manifest, and
        # a retry's mkdir above hits FileExistsError forever: the run is
        # stuck, not repairable. Removing what this call created returns the
        # run to its pre-admission state, so the same call can simply be
        # made again once the missing file is back.
        #
        # register() is inside this try too, so this branch covers it as well.
        # It needs no cleanup of its *own* partial output -- per
        # artifacts.write_json's tempfile-then-replace, it either writes a
        # complete manifest or writes nothing -- but it does need the
        # 00-inputs/ removal below, because a register() that fails on a
        # read-only run directory or a full disk would otherwise leave exactly
        # the populated-inputs-no-manifest state that strands the run.
        shutil.rmtree(run.inputs_dir, ignore_errors=True)
        # The pack copy goes too, so the run is as it was. Only when this call
        # was given a pack: the check above refused a 00-pack/ it did not make.
        if pack is not None:
            shutil.rmtree(run.pack_dir, ignore_errors=True)
        raise

    return []
