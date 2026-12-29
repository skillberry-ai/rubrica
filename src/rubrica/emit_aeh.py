"""Writing the artifact scenarios as an agent-eval-harness dataset: stage 6's aeh format.

`rubrica emit --run RUN --format aeh` runs emit_dataset. It writes one case
folder per active, accepted, calibrated artifact scenario under
06-dataset/cases/, the judge the harness imports under 06-dataset/judge/, and
two files for the whole dataset: groups.json and index.json. emit_harbor.py
writes the tool scenarios, `--format harbor`, into 06-suite/. Neither touches
the other's folder, so a run with both kinds is emitted once in each format.

It is code for emit_harbor.py's reason: the same instances, calibration
verdicts and pack give the same bytes, every time. A YAML file is written by
yamltext.yaml_text, as JSON text that YAML reads back exactly, and a JSON file
by artifacts.write_json. Nothing here sorts by a set or reads a clock.

A case folder holds:

- `input.yaml`: the `fields` the pack's render_input returns for the seed;
- each file render_input returns, at its path;
- each context file of the pack, at its name without the leading `context/`;
- `annotations.yaml`: the case's contract under the one key `rubrica`, which
  the harness never reads as a file name: the contract name, the run id, the
  scenario id and its capability_refs, the task and the seed as the instance
  holds them, the score of each calibration probe (null for one that was not
  scored), and the challenge verdict. The judge reads only the task and the
  seed; the rest is the case's provenance.

The judge folder holds rubrica_judge.py and verify_artifacts.py from the suite
template folder, and the pack's parse_output.py and target.json from the run's
copy, 00-pack/. index.json maps every other file under 06-dataset/ to its
sha256, so a reader can check the dataset. Its `built_from` records what the
dataset was built from: the manifest's pack.files as emit read them, and the
sha256 of each written case's calibration verdict. check-refs compares both
with the run as it is now (refs.check_dataset), so a dataset that a repack or
a new calibration made stale is named. It holds the judge's two template files
to the ones this Rubrica ships (judge_template), so a dataset that another
version of Rubrica emitted is named too.

The exit-code split follows who can repair what, as in emit_harbor.py and the
calibrate stage. A case defect is a finding (exit 1) on the instance file a
re-dispatch repairs, and that case is not written: no accepting verdict, no
current passing calibration verdict, or a seed for which render_input raises,
returns a bad name or path, or returns what the YAML or the disk cannot hold.
What no re-dispatch repairs is a UsageError (exit 2), raised before anything
is written: an unusable pack, a pack that does not load or has no
render_input.py, a render_input result of a type no correct pack returns (a
PackError from calibrate's guard), a missing suite template, a context file
over the size limit, and a file that cannot be read.

**Precondition: layer 1 must have run first,** as for emit_harbor.py:
`validate --stage instantiate`, `--stage challenge` and `--stage calibrate`.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import math
import os
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rubrica import refs
from rubrica.artifacts import (
    canonical_bytes,
    dict_members,
    read_json,
    sha256_of,
    temp_affixes,
    write_json,
)
from rubrica.calibrate import CopyFailed, PackRaised, guarded
from rubrica.emit_harbor import (
    accepted_verdict,
    artifact_capabilities,
    carries,
    read_inputs,
    suite_template_dir,
)
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.pack import (
    CONTEXT_DIR,
    CONTEXT_MAX_BYTES,
    Pack,
    input_problems,
    load_pack,
    read_pack_file,
)
from rubrica.paths import RunPaths
from rubrica.yamltext import _cut, yaml_text

# emit's two output formats, as `--format` takes them. The first is the default.
FORMATS: tuple[str, ...] = ("harbor", "aeh")
# The contract name a case's annotations.yaml carries under `rubrica`.
CONTRACT = "rubrica-aeh/v1"
SCHEMA_VERSION = "0.1"
# The files emit copies from suite_template_dir() into 06-dataset/judge/ (judge_template).
JUDGE_TEMPLATE_FILES: tuple[str, ...] = ("rubrica_judge.py", "verify_artifacts.py")
# The pack files the judge reads beside them, copied byte for byte from 00-pack/.
JUDGE_PACK_FILES: tuple[str, ...] = ("parse_output.py", "target.json")
INPUT = "input.yaml"
ANNOTATIONS = "annotations.yaml"
UNCHANGED = "Nothing in 06-dataset was changed"


def carried_by(run: RunPaths, world: Any, scenarios: Any) -> dict[str, list[str]]:
    """-> the ids of the run's active instances, by the format that carries each.

    The keys are "harbor", "aeh" and "neither". It covers each active scenario
    that has an instance folder, in the order of 02-scenarios.json, and takes an
    id that comes twice once. "aeh" is refs.active_artifact_instances: every
    capability the scenario names is artifact-bound. "harbor" is each other
    scenario that names no artifact-bound capability (emit_harbor.carries), the
    set emit wrote before the aeh format existed. "neither" is the rest: a
    scenario that names an artifact-bound capability beside one of another kind,
    or beside one the world model does not declare.

    `world` and `scenarios` are 01-world-model.json and 02-scenarios.json as
    read: any JSON value, or None for a file that is absent. It never raises on
    their content. An instance folder that cannot be listed raises, for cli.py's
    exit 2.
    """
    aeh = [sid for sid, _ in refs.active_artifact_instances(run, world, scenarios)]
    split: dict[str, list[str]] = {"harbor": [], "aeh": aeh, "neither": []}
    instantiated = set(run.scenario_ids_with_instances())
    artifact_ids = artifact_capabilities(world)
    seen = set(aeh)
    members = dict_members(scenarios.get("scenarios")) if isinstance(scenarios, dict) else []
    for scenario in members:
        sid = scenario.get("id")
        if (
            not isinstance(sid, str)
            or sid in seen
            or sid not in instantiated
            or scenario.get("status") != "active"
        ):
            continue
        seen.add(sid)
        split["harbor" if carries(scenario, artifact_ids) else "neither"].append(sid)
    return split


def not_carried_notes(split: dict[str, list[str]], fmt: str) -> list[str]:
    """-> the stderr notes for the scenarios that `fmt` does not carry, from carried_by's `split`.

    One line for the scenarios the other format carries, then one for those no
    format carries. A list with no scenario gives no line. A note is not a
    finding: no re-dispatch of a stage changes which format a scenario needs,
    and an exit-1 finding would tell the orchestrator that one can.
    """
    lines = []
    other = split["aeh"] if fmt == "harbor" else split["harbor"]
    if other:
        kind, to = ("artifact", "aeh") if fmt == "harbor" else ("tool", "harbor")
        lines.append(
            f"note: --format {fmt} does not carry {len(other)} {kind} scenario(s): "
            f"{', '.join(other)}; emit them with --format {to}"
        )
    if split["neither"]:
        lines.append(
            f"note: no format carries {len(split['neither'])} scenario(s) that mix binding "
            f"kinds: {', '.join(split['neither'])}"
        )
    return lines


@dataclass(frozen=True)
class _Source:
    """What every case is built from: read once, before any case, and before any write."""

    run_id: str
    pack: Pack  # guarded, so what a pack function raises is a PackRaised
    # The manifest's pack.files as read: each pack file's name -> its sha256.
    # index.json's built_from records it as the pack the dataset was built from.
    pack_files: dict[str, Any]
    # Each context file's path in a case (its name without `context/`) -> its bytes.
    context: dict[str, bytes]
    # Each file of 06-dataset/judge/ -> its bytes.
    judge: dict[str, bytes]


@dataclass(frozen=True)
class _Case:
    """One case built in memory, before anything is written."""

    scenario: dict[str, Any]
    # Each file's path in the case folder -> its bytes.
    files: dict[str, bytes]
    # The sha256 of the case's calibration verdict, which index.json's built_from records.
    calibration: str


def emit_dataset(run: RunPaths) -> tuple[list[str], list[Finding]]:
    """Write a dataset case for every active artifact instance that qualifies, and prune the rest.

    Returns (emitted scenario ids, in the order of 02-scenarios.json, findings).
    A finding means that case is not written; the cases without one are.

    1. A run with no world model or no scenario list gives emit_run's finding,
       and 06-dataset/ is left as it is (emit_harbor.read_inputs).
    2. With at least one active artifact instance, the pack is read: it must be
       usable (refs.refuse_an_unusable_pack), it is loaded and guarded as
       calibrate guards it, and it must have render_input.py. The suite
       templates, the judge's pack files and the context files are read too.
    3. Each case must have an accepting challenge verdict (as for Harbor), a
       current, passing calibration verdict, and a seed that render_input turns
       into an input with no problem (pack.input_problems).
    4. Every case is built in memory first. Then the dataset is written into a
       staging folder in the run, and it replaces 06-dataset/ whole, so an
       error while writing leaves 06-dataset/ as it was. With no case to write,
       06-dataset/ is removed and nothing is written: a dataset must be a
       function of the current run state, as 06-suite/ is (emit_run).
    """
    world, scenarios, missing = read_inputs(run)
    if missing:
        return [], missing
    instances = refs.active_artifact_instances(run, world, scenarios)
    findings: list[Finding] = []
    cases: dict[str, _Case] = {}
    if instances:
        source = _read_source(run, world)
        states = {s.scenario_id: s.state for s in refs.calibration_states(run, world, scenarios)}
        for sid, scenario in instances:
            files, found = _case(run, sid, scenario, states.get(sid), source)
            findings += found
            if files is not None:
                cases[sid] = _Case(scenario, files, sha256_of(run.calibration(sid)))
        written, found = _write(run, cases, source)
        return written, findings + found
    _remove(run.dataset_dir)
    return [], findings


def _read_source(run: RunPaths, world: Any) -> _Source:
    """-> the run id, the guarded pack, its context files and the judge files, or a UsageError.

    Each read is here, before any case is built, so a pack or a template folder
    that cannot be used stops emit with nothing written. The context files are
    the ones the manifest records. refuse_an_unusable_pack has already held each
    of them to the sha256 the manifest records, and each name to
    pack.context_name_problem, so a name joined into a path stays in context/.
    """
    refs.refuse_an_unusable_pack(run, world, writer="emit", scores=True)
    pack = guarded(load_pack(run.pack_dir))
    if pack.render_input is None:
        raise UsageError(
            f"{run.pack_dir} has no render_input.py; --format aeh needs it to write each case's "
            f"input. {UNCHANGED}"
        )
    judge = _read_templates()
    judge.update({name: read_pack_file(run.pack_dir / name) for name in JUDGE_PACK_FILES})
    run_id, files = _manifest_record(run)
    prefix = f"{CONTEXT_DIR}/"
    context = {
        name[len(prefix) :]: _read_context(run.pack_dir / name)
        for name in sorted(files)
        if name.startswith(prefix)
    }
    return _Source(run_id=run_id, pack=pack, pack_files=files, context=context, judge=judge)


def judge_template(name: str) -> Path:
    """-> the file this Rubrica ships as judge/<name>, for `name` in JUDGE_TEMPLATE_FILES.

    It is in suite_template_dir(): the folder RUBRICA_SUITE_DIR names, or the
    installed package data when it is unset. emit copies it from here, and
    check-refs holds the copy in 06-dataset/judge/ to it (refs.check_dataset),
    so the two never disagree about which file that is.
    """
    return suite_template_dir() / name


def _read_templates() -> dict[str, bytes]:
    """-> the bytes of each of JUDGE_TEMPLATE_FILES, or a UsageError naming the first gap.

    As emit_harbor._read_templates does for a package, and for its reason: read
    before anything is written, so a RUBRICA_SUITE_DIR without the judge leaves
    06-dataset/ as it was.
    """
    folder = suite_template_dir()
    contents: dict[str, bytes] = {}
    for name in JUDGE_TEMPLATE_FILES:
        try:
            contents[name] = judge_template(name).read_bytes()
        except OSError as exc:
            raise UsageError(
                f"suite template folder {folder} has no readable {name} "
                f"({exc.strerror or type(exc).__name__}); --format aeh copies "
                f"{', '.join(JUDGE_TEMPLATE_FILES)} from it into 06-dataset/judge/. Check "
                "RUBRICA_SUITE_DIR, or the installed rubrica/suite package data if it is unset. "
                f"{UNCHANGED}"
            ) from exc
    return contents


def _manifest_record(run: RunPaths) -> tuple[str, dict[str, Any]]:
    """-> the manifest's run_id and its pack.files, or a UsageError when either is not there.

    Under a usable pack both are well formed, except when the manifest is
    absent or is not JSON: then pack_state reads the run as one with no pack,
    though 00-pack/ loads. The manifest is intake's output, so no re-dispatch
    repairs it: exit 2.
    """
    manifest = read_json(run.manifest) if run.manifest.is_file() else None
    record = manifest.get("pack") if isinstance(manifest, dict) else None
    files = record.get("files") if isinstance(record, dict) else None
    run_id = manifest.get("run_id") if isinstance(manifest, dict) else None
    if not isinstance(run_id, str) or not isinstance(files, dict):
        raise UsageError(
            f"{run.manifest} records no run_id or no pack files, and --format aeh writes both "
            f"into the dataset; `rubrica check-refs --run {run.root}` names why. {UNCHANGED}"
        )
    return run_id, files


def _read_context(path: Path) -> bytes:
    """-> the bytes of one context file of the pack copy, held to pack.CONTEXT_MAX_BYTES.

    intake checks the size before it reads the file, so a file that grew in
    between is copied, and recorded, at its new size. emit copies each context
    file into every case, so it checks the size again on the bytes it copies.
    read_pack_file refuses a file that is not a regular file, and never opens
    one for a blocking read.
    """
    data = read_pack_file(path)
    if len(data) > CONTEXT_MAX_BYTES:
        raise UsageError(
            f"{path} is {len(data)} bytes; emit copies a context file of at most "
            f"{CONTEXT_MAX_BYTES} bytes into every case. {UNCHANGED}"
        )
    return data


def _case(
    run: RunPaths, sid: str, scenario: dict[str, Any], state: str | None, source: _Source
) -> tuple[dict[str, bytes] | None, list[Finding]]:
    """-> ({path in the case folder: bytes}, []) for one case, or (None, its findings).

    A PackError from render_input is not caught: no correct pack returns such a
    result for any seed, so it stops emit, exit 2, before anything is written.
    """
    verdict, refused = accepted_verdict(run, sid)
    if verdict is None:
        return None, refused
    if state != refs.CALIBRATION_PASS:
        return None, [
            Finding(
                run.calibration(sid),
                "emit",
                "",
                f"{sid} has no current, passing calibration verdict; run rubrica calibrate "
                f"--run {run.root}, then emit again",
            )
        ]
    scores = _probe_scores(read_json(run.calibration(sid)))
    if scores is None:
        return None, [
            Finding(
                run.calibration(sid),
                "emit",
                "/probes",
                f"{sid}'s calibration verdict does not give each probe a name and a score, so "
                f"emit cannot copy its scores; run rubrica calibrate --run {run.root}, then emit "
                "again",
            )
        ]
    # A current verdict records the sha256 of both files as calibrate read them,
    # as JSON objects, so they parse here.
    task = read_json(run.artifact_task(sid))
    seed = read_json(run.seed(sid))
    on_seed = run.seed(sid)

    try:
        result = source.pack.render_input(seed)
    except (PackRaised, CopyFailed) as exc:
        # render_input's one input is the seed, so the finding is the seed's, as
        # calibrate files what the echo probe raises against seed.json. The pack's
        # message can hold a newline, and the contract is one finding per line.
        message = f"{exc}, so {sid} has no input; the seed is render_input's one input"
        return None, [Finding(on_seed, "emit", "", " ".join(message.split()))]
    problems = input_problems(result, frozenset(source.context))
    if problems:
        return None, [Finding(on_seed, "emit", "", problem) for problem in problems]

    found: list[Finding] = []
    files: dict[str, bytes] = {}
    try:
        files[INPUT] = yaml_text(result["fields"]).encode("utf-8")
    except (ValueError, RecursionError) as exc:
        found.append(
            Finding(
                on_seed, "emit", "", f"render_input's fields cannot be written to {INPUT}: {exc}"
            )
        )
    for path, text in result["files"].items():
        try:
            path.encode("utf-8")
            files[path] = text.encode("utf-8")
        except UnicodeEncodeError as exc:
            found.append(
                Finding(
                    on_seed,
                    "emit",
                    "",
                    f"render_input returned the file {path!r}, whose path or text holds a "
                    f"character UTF-8 cannot encode: {exc.reason} at {exc.start}",
                )
            )
    # Each document the annotations copy is held to the YAML writer on its own,
    # so a finding names the instance file that holds the value. The run id and
    # the capability_refs are ids, which their schemas keep short and plain.
    for path, doc in ((run.artifact_task(sid), task), (on_seed, seed)):
        try:
            yaml_text(doc)
        except (ValueError, RecursionError) as exc:
            found.append(
                Finding(
                    path, "emit", "", f"{path.name} cannot be written into {ANNOTATIONS}: {exc}"
                )
            )
    found.extend(_score_key_problems(run, sid, task, scores))
    if found:
        return None, found

    annotations = {
        "rubrica": {
            "contract": CONTRACT,
            "run_id": source.run_id,
            "scenario_id": sid,
            "capability_refs": scenario["capability_refs"],
            "task": task,
            "seed": seed,
            "calibration": {"scores": scores},
            "challenge": {"verdict": verdict["verdict"]},
        }
    }
    try:
        files[ANNOTATIONS] = yaml_text(annotations).encode("utf-8")
    except (ValueError, RecursionError) as exc:
        # The checks above hold the task, the seed and the score keys. The run
        # id and the capability_refs are held only by their schemas, so a hand
        # edit that breaks one of those schemas reaches here: a finding and not
        # a crash, so the other cases are still written.
        return None, [
            Finding(
                run.instance_dir(sid),
                "emit",
                "",
                f"{sid}'s {ANNOTATIONS} cannot be written: {exc}",
            )
        ]
    files.update(source.context)
    return files, []


def _score_key_problems(
    run: RunPaths, sid: str, task: dict[str, Any], scores: dict[str, float | None]
) -> list[Finding]:
    """Findings for the probe names that YAML cannot hold as keys of the annotations' scores.

    A key is limited where a value is not (yaml_text). calibrate names each
    wrong probe after a required assertion, `wrong_<id>`, and an id has no length
    limit, so that finding is on task.json at the id, where the repair is a
    shorter id. Any other name came from the calibration verdict itself.
    """
    wrong = {
        f"wrong_{assertion['id']}": (index, assertion["id"])
        for index, assertion in enumerate(dict_members(task.get("required")))
        if isinstance(assertion.get("id"), str)
    }
    found: list[Finding] = []
    for name in scores:
        try:
            yaml_text({name: None})
        except (ValueError, RecursionError) as exc:
            if name in wrong:
                index, assertion_id = wrong[name]
                found.append(
                    Finding(
                        run.artifact_task(sid),
                        "emit",
                        f"/required/{index}/id",
                        f"assertion id {_cut(assertion_id)} gives the calibration probe name "
                        f"wrong_<id>, too long to be a key in {sid}'s {ANNOTATIONS}: {exc}; "
                        f"shorten the id, then run rubrica calibrate --run {run.root} and emit "
                        "again",
                    )
                )
            else:
                found.append(
                    Finding(
                        run.calibration(sid),
                        "emit",
                        "/probes",
                        f"{sid}'s calibration verdict names a probe that cannot be a key in "
                        f"{ANNOTATIONS}: {exc}; run rubrica calibrate --run {run.root}, then "
                        "emit again",
                    )
                )
    return found


def _probe_scores(verdict: Any) -> dict[str, float | None] | None:
    """-> {probe name: score} from a calibration verdict, or None when its probes are malformed.

    check-refs holds a verdict's inputs, ok and findings, not its probes, so a
    hand edit can leave a current verdict whose probes YAML cannot hold. A
    score is a finite number, or null for a probe that was not scored.
    """
    probes = verdict.get("probes") if isinstance(verdict, dict) else None
    if not isinstance(probes, list):
        return None
    scores: dict[str, float | None] = {}
    for probe in probes:
        name = probe.get("name") if isinstance(probe, dict) else None
        score = probe.get("score") if isinstance(probe, dict) else None
        number = isinstance(score, int | float) and not isinstance(score, bool)
        if not isinstance(name, str) or not (score is None or (number and math.isfinite(score))):
            return None
        scores[name] = score
    return scores


def _write(
    run: RunPaths, cases: dict[str, _Case], source: _Source
) -> tuple[list[str], list[Finding]]:
    """-> (the ids written, findings): the dataset written in a staging folder, then moved in.

    The staging folder is named by artifacts.temp_affixes, as a temp file
    write_json leaves is, so one that a killed emit leaves is a stray temp entry
    to the readers that look for one. _move_in puts the staging folder in
    place. Any error removes the staging folder and leaves 06-dataset/ as it
    was, with one exception: when _move_in's second rename fails and its rename
    back fails too, the old dataset stays at the aside path, which _move_in's
    UsageError names.

    index.json's built_from records source.pack_files as the pack, and the
    calibration verdict's sha256 of each case written.

    The OS can still refuse a render_input path as too long a name
    (ENAMETOOLONG), though input_problems accepts it. A path can be built from
    the seed, so that is a finding on the seed, and the case is dropped, not
    an exit 2.
    """
    if not cases:
        _remove(run.dataset_dir)
        return [], []
    prefix, suffix = temp_affixes(run.dataset_dir.name)
    staging = run.root / f"{prefix}emit{suffix}"
    _remove(staging)

    def staged(path: Path) -> Path:
        return staging / path.relative_to(run.dataset_dir)

    digests: dict[str, str] = {}
    written: list[str] = []
    findings: list[Finding] = []
    try:
        staging.mkdir()
        for sid, built in cases.items():
            case = staged(run.dataset_case(sid))
            try:
                for name, data in built.files.items():
                    path = case / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
            except OSError as exc:
                if exc.errno != errno.ENAMETOOLONG:
                    raise
                shutil.rmtree(case)
                findings.append(
                    Finding(
                        run.seed(sid),
                        "emit",
                        "",
                        f"render_input returned a file path that is too long a name for this "
                        f"filesystem: {exc.filename!r}",
                    )
                )
                continue
            written.append(sid)
            for name, data in built.files.items():
                digests[_relative(run, run.dataset_case(sid) / name)] = _sha256(data)
        if not written:
            _remove(staging)
            _remove(run.dataset_dir)
            return [], findings
        for name, data in source.judge.items():
            path = run.dataset_judge_dir / name
            staged(path).parent.mkdir(parents=True, exist_ok=True)
            staged(path).write_bytes(data)
            digests[_relative(run, path)] = _sha256(data)
        groups = {
            "schema_version": SCHEMA_VERSION,
            "cases": {
                sid: {"capability_refs": cases[sid].scenario["capability_refs"]} for sid in written
            },
        }
        write_json(staged(run.dataset_groups), groups)
        digests[_relative(run, run.dataset_groups)] = _sha256(canonical_bytes(groups))
        index = {
            "schema_version": SCHEMA_VERSION,
            "files": digests,
            "built_from": {
                "pack": source.pack_files,
                "calibration": {sid: cases[sid].calibration for sid in written},
            },
        }
        write_json(staged(run.dataset_index), index)
        _move_in(run, staging)
    except BaseException:
        _remove(staging)
        raise
    return written, findings


def _move_in(run: RunPaths, staging: Path) -> None:
    """Make the folder `staging` the run's 06-dataset/, by the swap repack makes for 00-pack/.

    The old 06-dataset/, when there is one, is renamed aside, and `staging` is
    renamed in: two renames in the run folder, so neither copies a file. If the
    second fails, the old one is renamed back. Only once the new one is in place
    is the old copy removed, so at no point is the run left with no dataset. A
    removal that fails leaves the old copy as a stray temp entry, which
    run-summary lists, with the new dataset in place. A rename back that fails
    is a UsageError that says where the old dataset is.
    """
    if not (run.dataset_dir.exists() or run.dataset_dir.is_symlink()):
        os.rename(staging, run.dataset_dir)
        return
    prefix, suffix = temp_affixes(run.dataset_dir.name)
    aside = run.root / f"{prefix}old.{secrets.token_hex(8)}{suffix}"
    os.rename(run.dataset_dir, aside)
    try:
        os.rename(staging, run.dataset_dir)
    except BaseException:
        try:
            os.rename(aside, run.dataset_dir)
        except OSError as exc:
            raise UsageError(
                f"emit could not put the old dataset back in {run.dataset_dir}: {exc}. The old "
                f"dataset is in {aside}; move it back to {run.dataset_dir.name} by hand"
            ) from exc
        raise
    with contextlib.suppress(OSError):
        _remove(aside)


def _relative(run: RunPaths, path: Path) -> str:
    """-> `path` relative to 06-dataset/, as a POSIX path: the form index.json's keys take."""
    return path.relative_to(run.dataset_dir).as_posix()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _remove(path: Path) -> None:
    """Remove the folder emit writes at `path`, if there is one. A link is removed, not followed."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)
