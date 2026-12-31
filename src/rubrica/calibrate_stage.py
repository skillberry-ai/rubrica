"""calibrate_stage: the mechanical gate over every artifact instance of a run.

`rubrica calibrate --run RUN` runs calibrate_run. It is code, as emit is: two
runs over the same instances and the same pack write the same verdicts, byte
for byte, so a verdict that changes points to a changed input.

For each active scenario whose capabilities are artifact-bound and that has an
instance folder (refs.active_artifact_instances), in the order of
02-scenarios.json, it reads the scenario's instance (04-instances/<id>/) with
calibrate.read_task, runs calibrate.calibrate() with the run's pack copy
(00-pack/) and the scenario's outcome class, and writes the verdict to
05-calibration/<id>.json. The verdict is a calibration-0.1.json document with
three more keys: `scenario_id`; `inputs`, the sha256 of each file it was
computed from; and `findings`, what calibrate() found, each naming the
instance file a repair would change.

The exit-code split follows who can repair what:

- A task that fails the gate is a finding against the instance file that
  calibrate() blames, and the verdict is written. An instance file that is
  missing, does not parse, or is not an object, and a seed that fails its
  schema, is a finding against that file, and the instance gets no verdict.
  rb-instantiate writes these files, so one re-dispatch can repair each: a 1.
- The world model and the scenario list are code output (reconcile-seal and
  propose-seal). One that cannot be read, or has the wrong shape, is a
  UsageError: exit 2, since no prompt re-dispatch repairs it. So is a run pack
  that is not usable, a PackError, and an instance file that exists and cannot
  be read or is not a regular file.

Every verdict is computed before any is written. So a 2 from a later instance
leaves 05-calibration/ as it was, and a 2 never leaves a part of a new set of
verdicts. The stage never removes a verdict either. A rejected scenario keeps
its last one, which is the evidence a `failed_calibration` rejection cites. An
instance that gets no verdict this time keeps its older one, whose inputs no
longer match the files on disk.

A caller that passes a list as `notes` learns what moved since the verdicts
that the new ones replace, for example after `rubrica repack` (change_notes).
A note is not a finding: no re-dispatch is owed for a score that moved.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from rubrica import refs
from rubrica.artifacts import ArtifactError, dict_members, read_json, read_json_or_none, write_json
from rubrica.calibrate import REFERENCES, SEED, TASK, TOLERANCE, calibrate, read_task
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.pack import load_pack
from rubrica.paths import RunPaths, is_safe_segment
from rubrica.rounds import _object_or_refuse, _rows_with_string_id

# The binding kind of the scenarios this stage calibrates.
ARTIFACT = "artifact"


def calibrate_run(run: RunPaths, notes: list[str] | None = None) -> list[Finding]:
    """Write one verdict per active artifact instance whose four files read_task accepts.

    -> every finding: each instance file read_task refused, and each finding of
    the gate, against 04-instances/<id>/<file>. [] on a run with no active
    artifact instance, which writes nothing and creates no 05-calibration/.

    With a list as `notes`, change_notes appends what moved between each
    verdict and the one it replaces, in scenario order, before any verdict is
    written. With None, no earlier verdict is read.

    Raises UsageError (exit 2) for a world model or a scenario list that cannot
    be read or has the wrong shape, a scenario id that is not a safe path
    segment, an unusable run pack, and a PackError. An instance file that
    exists and cannot be read raises its OSError, which the CLI maps to 2 too.
    """
    world = _object_or_refuse(run.world_model, _read(run.world_model), ("capabilities",))
    _rows_with_string_id(run.world_model, "capabilities", world["capabilities"])
    listed = _object_or_refuse(run.scenarios, _read(run.scenarios), ("scenarios",))
    scenarios = _rows_with_string_id(run.scenarios, "scenarios", listed["scenarios"])
    refs.refuse_an_unusable_pack(run, world, writer="calibrate", scores=True)
    for scenario in scenarios:
        # Before any path is joined. RunPaths would raise UnsafeSegment, which the
        # CLI's catch-all reports as an [internal] finding against the run.
        if (
            scenario.get("status") == "active"
            and refs.scenario_binding_kind(world, scenario) == ARTIFACT
            and not is_safe_segment(scenario["id"])
        ):
            raise UsageError(
                f"{run.scenarios} has the scenario id {scenario['id']!r}, which is not a "
                "safe path segment, so calibrate reads no instance for it"
            )
    # The set `validate --stage calibrate` and check-refs ask a verdict for, so the
    # three agree on what is owed. An active artifact scenario with no instance
    # folder (one instantiate refused, say) is not read: check-refs names the
    # missing instance (check_instances). Measured before: four `missing artifact`
    # findings for it, exit 1, while validate and check-refs said nothing was owed.
    selected = [scenario for _, scenario in refs.active_artifact_instances(run, world, listed)]
    if not selected:
        return []
    # Loaded once, for every instance. Under a usable pack, the files load_pack
    # reads are the files the manifest's pack.files records (refs.pack_state), so
    # its digests name each of them.
    pack = load_pack(run.pack_dir)
    pack_inputs = {_relative(run, run.pack_dir / name): d for name, d in pack.digests.items()}
    found: list[Finding] = []
    verdicts: list[tuple[Path, dict]] = []
    for scenario in selected:
        sid = scenario["id"]
        instance = run.instance_dir(sid)
        files = read_task(instance)
        if files.problems:
            found += files.problems
            continue
        references = {key: files.docs[f"{key}.json"] for key in REFERENCES}
        outcome_class = refs.scenario_outcome_class(world, scenario)
        verdict, failures = calibrate(
            pack, files.docs[TASK], files.docs[SEED], references, outcome_class
        )
        inputs = {_relative(run, instance / name): d for name, d in files.digests.items()}
        verdict.update(
            scenario_id=sid,
            inputs={**inputs, **pack_inputs},
            findings=[{"file": name, "message": message} for name, message in failures],
        )
        verdicts.append((run.calibration(sid), verdict))
        found += [Finding(instance / name, "calibrate", "", message) for name, message in failures]
    if notes is not None:
        for path, verdict in verdicts:
            notes += change_notes(verdict["scenario_id"], _earlier_verdict(path), verdict)
    for path, verdict in verdicts:
        write_json(path, verdict)
    return found


def change_notes(sid: str, earlier: Any, verdict: dict) -> list[str]:
    """-> one note for each probe whose score moved, then one if `ok` changed.

    `earlier` is the verdict that `verdict` replaces, as read from disk, or
    None. A score moved when the two differ by more than calibrate.TOLERANCE,
    or when only one of them is a number. A probe that one verdict lacks, or
    does not score, is `none` on that side. The probes come in the order of
    `verdict`, then those only `earlier` has, in its order. [] when `earlier`
    is not an object: there is nothing to compare with.
    """
    if not isinstance(earlier, dict):
        return []
    before, after = _scores(earlier), _scores(verdict)
    notes = []
    for name in [*after, *(name for name in before if name not in after)]:
        old, new = before.get(name), after.get(name)
        if old is None and new is None:
            continue
        if old is not None and new is not None and abs(old - new) <= TOLERANCE:
            continue
        notes.append(
            f"note: calibration of {sid} changed: {name} {_score_text(old)} -> {_score_text(new)}"
        )
    if isinstance(earlier.get("ok"), bool) and earlier["ok"] != verdict["ok"]:
        notes.append(f"note: calibration of {sid} now {'passes' if verdict['ok'] else 'fails'}")
    return notes


def _earlier_verdict(path: Path) -> Any:
    """-> the verdict at `path` that a new one will replace, or None.

    None when there is no such file, and when it cannot be read or does not
    parse: a note only tells what moved, so such a verdict gives none. A path
    that is not a regular file, such as a FIFO, is not opened, so the read
    cannot block.
    """
    return read_json_or_none(path, quiet=True) if path.is_file() else None


def _scores(verdict: dict) -> dict[str, float | None]:
    """-> {probe name: score} for each probe of `verdict`, in its order.

    A score that is not a finite number, such as the null of a probe that was
    not scored, is None. A name that comes twice is taken where it comes first.
    """
    scores: dict[str, float | None] = {}
    for probe in dict_members(verdict.get("probes")):
        name = probe.get("name")
        if isinstance(name, str) and name not in scores:
            scores[name] = _finite(probe.get("score"))
    return scores


def _finite(score: Any) -> float | None:
    """-> `score` as a float when it is a finite number, else None.

    An earlier verdict may be edited by hand. An integer too large for a float
    is None too, since math.isfinite and the subtraction in change_notes raise
    OverflowError on it.
    """
    if not isinstance(score, int | float) or isinstance(score, bool):
        return None
    try:
        value = float(score)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def _score_text(score: float | None) -> str:
    return "none" if score is None else str(score)


def _read(path: Path) -> Any:
    """-> the JSON document at `path`, a code stage's output, or a UsageError naming it."""
    try:
        return read_json(path)
    except ArtifactError as exc:
        raise UsageError(str(exc)) from exc
    except OSError as exc:
        raise UsageError(f"cannot read {path}: {exc.strerror or exc}") from exc


def _relative(run: RunPaths, path: Path) -> str:
    """-> `path` relative to the run's root, as a POSIX path: the form a verdict's inputs use."""
    return path.relative_to(run.root).as_posix()
