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
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rubrica import refs
from rubrica.artifacts import ArtifactError, read_json, write_json
from rubrica.calibrate import REFERENCES, SEED, TASK, calibrate, read_task
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.pack import load_pack
from rubrica.paths import RunPaths, is_safe_segment
from rubrica.rounds import _object_or_refuse, _rows_with_string_id

# The binding kind of the scenarios this stage calibrates.
ARTIFACT = "artifact"


def calibrate_run(run: RunPaths) -> list[Finding]:
    """Write one verdict per active artifact instance whose four files read_task accepts.

    -> every finding: each instance file read_task refused, and each finding of
    the gate, against 04-instances/<id>/<file>. [] on a run with no active
    artifact instance, which writes nothing and creates no 05-calibration/.

    Raises UsageError (exit 2) for a world model or a scenario list that cannot
    be read or has the wrong shape, a scenario id that is not a safe path
    segment, an unusable run pack, and a PackError. An instance file that
    exists and cannot be read raises its OSError, which the CLI maps to 2 too.
    """
    world = _object_or_refuse(run.world_model, _read(run.world_model), ("capabilities",))
    _rows_with_string_id(run.world_model, "capabilities", world["capabilities"])
    listed = _object_or_refuse(run.scenarios, _read(run.scenarios), ("scenarios",))
    scenarios = _rows_with_string_id(run.scenarios, "scenarios", listed["scenarios"])
    refs.refuse_an_unusable_pack(run, world, writer="calibrate")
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
    for path, verdict in verdicts:
        write_json(path, verdict)
    return found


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
