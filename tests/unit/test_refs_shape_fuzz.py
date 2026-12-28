"""No check-refs checker raises on artifact data: a shape fuzz over every artifact.

T-250 closed a class that `docs/design/limitations.md` had parked: a layer-2
checker indexing a malformed artifact raised, and cli.py's catch-all turned the
raise into one `[internal]` line naming the run root -- every other finding in
the run lost, and the artifact at fault never named. The sweep (T-249, T-244 and
T-250) made each checker guard its inputs. This file is what keeps it closed.

For every artifact check-refs reads in a built run, the whole document is
replaced, and separately each top-level field is, with each wrong shape in
`SHAPES`; check-refs then has to:

- exit 0 or 1 (never 2: a malformed artifact is a stage defect, not a broken run);
- print no `[internal]` line and no traceback;
- and, when it exits 1, print a finding naming that artifact.

Exit 0 is accepted only where the shape is genuinely acceptable to layer 2, in
two named ways and no other:

- an *empty value of the field's own type* (`[]` for an array, `{}` for an
  object or the whole document), which is a legal document whose consequences,
  if any, are findings against whichever artifact cites into it;
- a field in `NOT_WALKED`: one layer 2 never iterates or indexes -- it either
  never reads it, or only compares it, behind an isinstance test, with a value
  of its own. A wrong shape there cannot break a check, and layer 1 (`rubrica
  validate`) is the gate that names it;
- a field in `SILENT_BY_RULING`: walked, but read as empty when it is the wrong
  shape, by a ruling another test pins. Naming it there would change what
  `intake --run` admits, which is not this sweep's to decide.

In-place mutation with the original bytes restored in `finally`, on one run
built per module, rather than a copy per case: a copy per case measured 45s for
the full run alone, while the in-place loop is a few seconds, and nothing in a
case outlives its `finally`.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from fnmatch import fnmatch
from pathlib import Path

import pytest

from rubrica import cli
from rubrica.calibrate_stage import calibrate_run
from rubrica.emit_harbor import emit_run
from rubrica.refs import UNSET, resolve_pointer
from tests.toy import build_toy_run
from tests.toy_artifact import build_toy_artifact_run
from tests.unit.test_refs_states import build_state

SHAPES: tuple[object, ...] = (None, [], {}, 7, "x")

# One representative per artifact kind and fan-out, so the whole sweep stays a
# few seconds: every claims file, contradictions part and instance is read by
# the same code as its siblings.
ARTIFACTS: dict[str, tuple[str, ...]] = {
    # build_toy_run through instantiate and challenge, then a real emit.
    "full": (
        "manifest.json",
        "01-claims/api-json.json",
        "01-subjects.json",
        "01-contradictions/sub-uncited.json",
        "01-capabilities.json",
        "01-outcomes.json",
        "01-entities.json",
        "01-goals.json",
        "01-gaps.json",
        "01-services.json",
        "01-interfaces/svc-tickets.json",
        "01-world-model.json",
        "02-batches/round-1.json",
        "02-scenarios/round-1/r1-b01.json",
        "02-scenarios.json",
        "03-score/round-1.json",
        "03-coverage/latest.json",
        "04-instances/scn-open/seed.json",
        "04-instances/scn-open/expected.json",
        "05-verdicts/scn-open.json",
        "06-suite/scn-open/tests/expected.json",
    ),
    # The staged gate-0 family, which a run minted through intake never has.
    "triage": (
        "00-catalogue.json",
        "00-slices.json",
        "00-slices/s01.json",
        "00-objective.json",
        "00-dispositions/s01.json",
        "00-audit.json",
        "00-triage.json",
    ),
    # The smoke report, which only the state table's last state carries.
    "smoke": ("07-report.json",),
    # build_toy_artifact_run through challenge, then the calibrate stage: the
    # files only an artifact run has; the manifest, whose `pack` field only this
    # run carries; and a verdict, whose `minimum_rules_found` and
    # `artifact_answers` only an artifact verdict has. The other kinds a
    # tool-only run has too are fuzzed on the full run.
    "artifact": (
        "manifest.json",
        "00-pack/target.json",
        "04-instances/scn-plan/seed.json",
        "04-instances/scn-plan/task.json",
        "04-instances/scn-plan/reference_a.json",
        "04-instances/scn-plan/reference_b.json",
        "05-verdicts/scn-plan.json",
        "05-calibration/scn-plan.json",
    ),
}

# JSON files a built run holds that layer 2 parses (check_readable) but never
# reads: 03-coverage/round-N.json is what latest.json copies, the suite's seed and
# golden copies are checked only for existing, and 00-inputs/ is hashed as bytes.
NOT_READ: tuple[str, ...] = (
    "00-inputs/*",
    "03-coverage/round-*.json",
    "06-suite/*/seed.json",
    "06-suite/*/golden.json",
)

# Per artifact pattern, the top-level fields layer 2 never iterates or indexes;
# see the module docstring. Each was measured exit 0 under the wrong shapes.
NOT_WALKED: dict[str, frozenset[str]] = {
    "manifest.json": frozenset({"schema_version", "run_id", "target", "stages"}),
    "01-claims/*.json": frozenset({"schema_version"}),
    "01-subjects.json": frozenset({"schema_version"}),
    "01-interfaces/*.json": frozenset({"openapi", "info", "x-rubrica"}),
    "01-world-model.json": frozenset({"schema_version", "target"}),
    "02-batches/*.json": frozenset({"schema_version", "cap_bytes", "bytes_per_scenario"}),
    "02-scenarios/round-*/*.json": frozenset({"schema_version", "batch_id"}),
    "02-scenarios.json": frozenset({"schema_version"}),
    "03-score/*.json": frozenset({"schema_version", "holes", "verdict"}),
    "03-coverage/latest.json": frozenset({"schema_version", "progress", "verdict"}),
    "04-instances/*/seed.json": frozenset({"schema_version"}),
    "04-instances/*/expected.json": frozenset({"schema_version", "answer_reference", "completion"}),
    # The two counts are compared with the hop depth only behind an isinstance
    # test, so a wrong shape of either is layer 1's finding. artifact_answers is
    # walked, so it is not here.
    "05-verdicts/*.json": frozenset(
        {
            "schema_version",
            "notes",
            "verdict",
            "minimum_tool_calls_found",
            "minimum_rules_found",
            "derivable_without_guessing",
            "uniquely_determined",
        }
    ),
    # check_calibration reads scenario_id, ok, findings, inputs and outcome_class.
    # The rest is calibrate's record of what it scored, which layer 1 holds to
    # the schema.
    "05-calibration/*.json": frozenset(
        {"schema_version", "task_id", "thresholds", "probes", "checks"}
    ),
    # check_suite reads only scenario_id from the contract.
    "06-suite/*/tests/expected.json": frozenset(
        {"contract", "completion", "assertions", "trajectory", "weights"}
    ),
    "00-catalogue.json": frozenset(
        {"schema_version", "run_id", "created_utc", "policy", "request"}
    ),
    "00-slices.json": frozenset({"schema_version", "run_id", "cap_bytes"}),
    "00-slices/*.json": frozenset(
        {"schema_version", "run_id", "slice_id", "policy", "provenance", "request"}
    ),
    "00-objective.json": frozenset({"schema_version", "run_id", "predicted_surface_count"}),
    "00-dispositions/*.json": frozenset(
        {"schema_version", "run_id", "slice_id", "observed_surfaces"}
    ),
    "00-audit.json": frozenset({"schema_version", "run_id"}),
    "00-triage.json": frozenset({"schema_version", "run_id"}),
    "07-report.json": frozenset({"schema_version"}),
}


@pytest.fixture(scope="module")
def runs(tmp_path_factory) -> dict[str, Path]:
    full = build_toy_run(tmp_path_factory.mktemp("full") / "runs")
    emitted, findings = emit_run(full)
    assert emitted and not findings, findings
    triage = build_toy_run(tmp_path_factory.mktemp("triage") / "runs", upto="triage-seal")
    smoke = build_state(tmp_path_factory.mktemp("smoke") / "run", "smoke")
    artifact = build_toy_artifact_run(tmp_path_factory.mktemp("artifact") / "runs")
    assert calibrate_run(artifact) == []
    return {
        "full": full.root,
        "triage": triage.root,
        "smoke": smoke.root,
        "artifact": artifact.root,
    }


def _check_refs(root: Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["check-refs", "--run", str(root)])
    return code, out.getvalue(), err.getvalue()


# The manifest records the sha256 of each file of 00-pack/, so a written
# target.json would be named by the hash line alone ("the copy hashes to ...
# but the manifest records ...") and never reach the target checks. So each
# write to it records the new sha256 in the manifest too, and the manifest is
# restored with it.
REHASHED: tuple[str, ...] = ("00-pack/target.json",)
_HASH_LINE = "the copy hashes to"

# For the same reason, a calibration verdict records the sha256 of each file it
# was computed from (its `inputs`), so a written instance or pack file would be
# named by the out-of-date line on each verdict alone, and a field that layer 2
# never walks would no longer exit 0. So each write to a file that a verdict
# records also records its new sha256 in that verdict, and the verdict is
# restored with it. test_refs_calibration.py tests the out-of-date line.
_OUT_OF_DATE = "out of date"


def _citing_verdicts(root: Path, rel: str) -> list[Path]:
    """-> each verdict under 05-calibration/ whose `inputs` records `rel`."""
    return [
        path
        for path in sorted((root / "05-calibration").glob("*.json"))
        if rel in json.loads(path.read_bytes()).get("inputs", {})
    ]


@contextlib.contextmanager
def _fuzzing(root: Path, rel: str):
    """-> a write(document) for `root`/`rel`. Restores the file, the manifest when
    `rel` is rehashed, and each verdict that records `rel`, however the block ends."""
    path = root / rel
    saved = {path: path.read_bytes()}
    if rel in REHASHED:
        saved[root / "manifest.json"] = (root / "manifest.json").read_bytes()
    citing = _citing_verdicts(root, rel)
    for verdict in citing:
        saved[verdict] = verdict.read_bytes()

    def write(document: object) -> None:
        path.write_text(json.dumps(document), encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if rel in REHASHED:
            manifest = json.loads(saved[root / "manifest.json"])
            name = rel.split("/", 1)[1]
            manifest["pack"]["files"][name] = digest
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        for verdict in citing:
            recorded = json.loads(saved[verdict])
            recorded["inputs"][rel] = digest
            verdict.write_text(json.dumps(recorded), encoding="utf-8")

    try:
        yield write
    finally:
        for saved_path, data in saved.items():
            saved_path.write_bytes(data)


def _names(stdout: str, path: Path) -> bool:
    """Whether some finding line's artifact is `path` (with or without a pointer)."""
    return any(
        line.split("] ", 1)[-1].startswith((f"{path}:", f"{path}#")) for line in stdout.splitlines()
    )


# check_audit and check_triage read these through _deficiency_ids,
# _projected_candidate_ids and an isinstance test, skipping a wrong shape. The
# exact findings each produces on it are pinned by
# test_refs_triage.py::test_audit_and_triage_read_malformed_deficiencies_and_projections_alike,
# and check_triage is intake's gate, so a new finding would also move
# test_malformed_artifact_exits.EXPECTED_EXIT's measured intake exits (0 for
# "triage projections is a string" and "triage objective_review is a string").
SILENT_BY_RULING: dict[str, frozenset[str]] = {
    "00-audit.json": frozenset({"deficiencies", "projections"}),
    "00-triage.json": frozenset({"deficiencies", "projections", "objective_review"}),
}


def _not_walked(rel: str) -> frozenset[str]:
    """Every field of `rel` where a wrong shape may exit 0; see the module docstring."""
    found: frozenset[str] = frozenset()
    for table in (NOT_WALKED, SILENT_BY_RULING):
        for pattern, fields in table.items():
            if fnmatch(rel, pattern):
                found |= fields
    return found


def _empty_of_its_type(original: object, shape: object) -> bool:
    return (shape == [] and isinstance(original, list)) or (
        shape == {} and isinstance(original, dict)
    )


@pytest.mark.parametrize("base", sorted(ARTIFACTS))
def test_every_built_run_is_clean_before_fuzzing(runs, base):
    """Each base run must be clean, or every finding below could be the base's."""
    code, out, err = _check_refs(runs[base])
    assert code == 0, out


@pytest.mark.parametrize("base", sorted(ARTIFACTS))
def test_the_artifact_list_covers_every_json_file_layer_two_reads(runs, base):
    """A new artifact kind must join ARTIFACTS (or NOT_READ, with a reason), or
    it would sit outside this sweep's protection unnoticed."""
    root = runs[base]
    on_disk = {str(p.relative_to(root)) for p in root.rglob("*.json")}
    read = {rel for rel in on_disk if not any(fnmatch(rel, pat) for pat in NOT_READ)}
    covered = {
        rel
        for rel in read
        if any(fnmatch(rel, _sibling_pattern(listed)) for listed in ARTIFACTS[base])
    }
    if base == "smoke":
        read = {rel for rel in read if rel == "07-report.json"}
    if base == "artifact":
        read = {
            rel
            for rel in read
            if not any(fnmatch(rel, _sibling_pattern(listed)) for listed in ARTIFACTS["full"])
        }
    assert read <= covered, sorted(read - covered)


def _sibling_pattern(rel: str) -> str:
    """`rel` with the one fan-out segment wildcarded, so a listed representative
    covers its siblings (every claims file, every instance)."""
    parts = rel.split("/")
    if len(parts) == 1:
        return rel
    if parts[0] in ("04-instances", "06-suite"):
        return "/".join([parts[0], "*", *parts[2:]])
    return "/".join([*parts[:-1], "*.json"])


CASES = [(base, rel) for base, rels in sorted(ARTIFACTS.items()) for rel in rels]


@pytest.mark.parametrize(("base", "rel"), CASES, ids=[f"{b}:{r}" for b, r in CASES])
def test_no_wrong_shape_raises_and_each_one_is_named(runs, base, rel):
    root = runs[base]
    path = root / rel
    original_bytes = path.read_bytes()
    original = json.loads(original_bytes)
    cases: list[tuple[str, object, object]] = [("", original, s) for s in SHAPES]
    if isinstance(original, dict):
        cases += [(key, original[key], s) for key in original for s in SHAPES]
    accepted_fields = _not_walked(rel)
    cited = bool(_citing_verdicts(root, rel))

    failures: list[str] = []
    with _fuzzing(root, rel) as write:
        for field, before, shape in cases:
            write({**original, field: shape} if field else shape)
            code, out, err = _check_refs(root)
            label = f"{field or '<document>'}={shape!r}: exit {code}"
            if code not in (0, 1):
                failures.append(f"{label} (a stage defect must never be exit 2)\n{out}{err}")
            elif "[internal]" in out or "Traceback" in err:
                failures.append(f"{label} raised\n{out}{err.strip().splitlines()[-1:]}")
            elif rel in REHASHED and _HASH_LINE in out:
                failures.append(f"{label}: the hash line named it, not the checks\n{out}")
            elif cited and _OUT_OF_DATE in out:
                failures.append(f"{label}: the out-of-date line named it, not the checks\n{out}")
            elif _empty_of_its_type(before, shape):
                continue
            elif code == 1 and not _names(out, path):
                failures.append(f"{label} but no finding names {rel}\n{out}")
            elif code == 0 and field not in accepted_fields:
                failures.append(f"{label}: a wrong shape went unreported")
    assert path.read_bytes() == original_bytes
    assert not failures, "\n".join(failures)


# Fields below the top level, each walked by some checker. The two-level fuzz
# above cannot reach them, and before T-250's last round each wrong shape here
# either raised into `[internal]` or was skipped silently (exit 0). Measured by
# a depth-4 probe over every built-run artifact against main; these are the
# sites it found, plus the invariant directive the depth-4 probe did not reach.
NESTED: tuple[tuple[str, str], ...] = (
    ("01-claims/api-json.json", "/claims/0/evidence"),
    ("01-claims/api-json.json", "/claims/0/evidence/0"),
    ("01-world-model.json", "/capabilities/0/claims"),
    ("01-world-model.json", "/actors/0/claims"),
    ("01-world-model.json", "/entities/0/claims"),
    ("01-world-model.json", "/goals/0/claims"),
    ("01-world-model.json", "/entities/0/id"),
    ("01-world-model.json", "/entities/0/relations"),
    ("01-world-model.json", "/entities/0/invariants"),
    ("01-world-model.json", "/entities/0/invariants/0/machine"),
    ("01-world-model.json", "/entities/0/invariants/0/machine/field"),
    ("01-world-model.json", "/entities/0/invariants/0/machine/local_key"),
    ("01-world-model.json", "/entities/0/invariants/1/machine/collection"),
    ("01-world-model.json", "/goals/0/expected_hop_depths"),
    ("01-world-model.json", "/contradictions/0"),
    ("01-world-model.json", "/gaps"),
    ("02-scenarios.json", "/scenarios/0"),
    ("02-scenarios.json", "/scenarios/0/round"),
    ("02-scenarios.json", "/scenarios/0/status"),
    ("02-scenarios.json", "/scenarios/0/capability_refs"),
    ("02-scenarios.json", "/scenarios/0/provenance"),
    ("03-coverage/latest.json", "/holes"),
)


def _token(raw: str) -> int | str:
    """-> one RFC 6901 token of a pointer: an array index, or a key with ~1 and ~0 undone."""
    return int(raw) if raw.isdigit() else raw.replace("~1", "/").replace("~0", "~")


def _set(document: object, pointer: str, value: object) -> None:
    *parents, last = (_token(t) for t in pointer.split("/")[1:])
    for token in parents:
        document = document[token]  # type: ignore[index]
    document[last] = value  # type: ignore[index]


def _same_kind(before: object, shape: object) -> bool:
    """A shape of the value's own JSON type, which may be legal: `[]` for an
    array, a string for a string, `[5]` for an array of numbers. Numbers are not
    exempt: `7` for a `round` is."""
    if isinstance(before, list) and isinstance(shape, list) and before and shape:
        return {type(v) for v in shape} <= {type(v) for v in before}
    if isinstance(before, list | dict):
        return type(before) is type(shape) and not shape
    return isinstance(before, str) and isinstance(shape, str)


@pytest.mark.parametrize(("rel", "pointer"), NESTED, ids=[f"{r}#{p}" for r, p in NESTED])
def test_a_wrong_shape_below_the_top_level_is_a_finding_naming_the_artifact(runs, rel, pointer):
    failures = _nested_failures(runs["full"], rel, pointer)
    assert not failures, "\n".join(failures)


# NESTED's twin for the artifact run: the fields below the top level of its own
# files that a checker walks. The manifest's pack record; an artifact seed's
# collection and record, which _check_artifact_seed_conformance walks; the
# copy's target.json, which pack.target_problems walks once the manifest is
# rehashed (REHASHED); the task and a reference, which the verifier's
# va.task_problems and va.graph_problems walk; a calibration verdict's
# inputs and findings, which check_calibration walks; and a challenge verdict's
# artifact_answers, which check_verdicts walks.
_TARGET = "00-pack/target.json"
_TASK = "04-instances/scn-plan/task.json"
_REFERENCE = "04-instances/scn-plan/reference_a.json"
_VERDICT = "05-calibration/scn-plan.json"
_ANSWERS = "05-verdicts/scn-plan.json"
NESTED_ARTIFACT: tuple[tuple[str, str], ...] = (
    ("manifest.json", "/pack/files"),
    ("04-instances/scn-plan/seed.json", "/collections/areas"),
    ("04-instances/scn-plan/seed.json", "/collections/areas/0"),
    (_TARGET, "/artifact_types/item"),
    (_TARGET, "/artifact_types/item/role"),
    (_TARGET, "/artifact_types/item/required_fields"),
    (_TARGET, "/artifact_types/item/required_fields/0"),
    (_TARGET, "/artifact_types/item/enums"),
    (_TARGET, "/artifact_types/item/enums/kind"),
    (_TARGET, "/artifact_types/item/vocabulary_fields"),
    (_TARGET, "/artifact_types/item/list_fields"),
    (_TARGET, "/artifact_types/item/values"),
    (_TARGET, "/artifact_types/item/values/extra"),
    (_TARGET, "/artifact_types/summary"),
    (_TARGET, "/artifact_types/brief"),
    (_TARGET, "/artifact_types/brief/records"),
    (_TARGET, "/artifact_types/brief/records/run"),
    (_TARGET, "/artifact_types/brief/records/run/required"),
    (_TARGET, "/penalties/enum"),
    (_TARGET, "/caps"),
    (_TARGET, "/acyclic_edges/0"),
    (_TASK, "/required/0"),
    (_TASK, "/required/0/select"),
    (_TASK, "/required/0/select/where"),
    (_TASK, "/required/0/select/where/kind"),
    (_TASK, "/required/2/any_of"),
    (_TASK, "/forbidden/0/select/not_where/area"),
    (_TASK, "/vocabulary/item"),
    (_TASK, "/vocabulary/item/area"),
    (_REFERENCE, "/records/0"),
    (_REFERENCE, "/records/0/fields"),
    (_REFERENCE, "/records/0/type"),
    (_REFERENCE, "/edges"),
    (_REFERENCE, "/problems"),
    # A verdict's inputs and findings below the top level: one recorded sha256 of
    # an instance file and of a pack file, and the findings list, which [5] and
    # {"k": 5} reach.
    (_VERDICT, "/inputs"),
    (_VERDICT, "/inputs/04-instances~1scn-plan~1task.json"),
    (_VERDICT, "/inputs/00-pack~1target.json"),
    (_VERDICT, "/findings"),
    # One answer, its id, and each of the four answers. Entry 3 is the answer for
    # f-elsewhere, the forbidden assertion, so it has the fourth.
    (_ANSWERS, "/artifact_answers/0"),
    (_ANSWERS, "/artifact_answers/0/assertion_id"),
    (_ANSWERS, "/artifact_answers/0/seed_implies"),
    (_ANSWERS, "/artifact_answers/0/another_correct_output_fails"),
    (_ANSWERS, "/artifact_answers/0/holds_with_other_traceability"),
    (_ANSWERS, "/artifact_answers/3/forbidden_wrong_in_every_reading"),
)

# Shapes at a nested pointer that are legal, measured. For target.json the
# target checks accept them, so the copy's target.json gets no finding; the
# instances may no longer fit it, and then their own files are named, which is
# right. Each case must still raise nothing, exit 0 or 1, and give only lines
# that name a file of the run.
LEGAL_NESTED: dict[tuple[str, str], tuple[object, ...]] = {
    # va.graph_problems holds `fields` to an object of finite values. Which
    # fields a record has is what a score compares, so {"k": 5} is a record.
    (_REFERENCE, "/records/0/fields"): ({"k": 5},),
    # An unknown key in a type: the task's literals no longer fit the type.
    (_TARGET, "/artifact_types/item"): ({"k": 5},),
    # An enum of numbers: the task's schema literal "build" is not allowed now.
    (_TARGET, "/artifact_types/item/enums/kind"): ([5],),
    # values are for grounding only, and no task literal uses `extra`.
    (_TARGET, "/artifact_types/item/values/extra"): ([5],),
    # An output type with an unknown key and no fields.
    (_TARGET, "/artifact_types/summary"): ({"k": 5},),
    # `brief` loses its role and its records, so it is an output type, and the
    # seeds' collections are declared by no input type.
    (_TARGET, "/artifact_types/brief"): ({"k": 5},),
    # A penalty of 7, and caps with an unknown key: numbers the checks accept.
    (_TARGET, "/penalties/enum"): (7,),
    (_TARGET, "/caps"): ({"k": 5},),
}


@pytest.mark.parametrize(
    ("rel", "pointer"), NESTED_ARTIFACT, ids=[f"{r}#{p}" for r, p in NESTED_ARTIFACT]
)
def test_a_wrong_shape_below_the_top_level_of_an_artifact_file_is_named(runs, rel, pointer):
    failures = _nested_failures(
        runs["artifact"], rel, pointer, legal=LEGAL_NESTED.get((rel, pointer), ())
    )
    assert not failures, "\n".join(failures)


def _nested_failures(
    root: Path, rel: str, pointer: str, *, legal: tuple[object, ...] = ()
) -> list[str]:
    """Each wrong shape at `pointer` in `root`/`rel`: check-refs must exit 1, raise
    nothing, and name the artifact. A shape in `legal` must raise nothing and
    exit 0 or 1, and each of its lines must name a file of the run. The
    original bytes are restored (_fuzzing)."""
    path = root / rel
    original_bytes = path.read_bytes()
    before = resolve_pointer(json.loads(original_bytes), pointer)
    assert before is not UNSET, f"{pointer} is not in the built run's {rel}"
    cited = bool(_citing_verdicts(root, rel))
    failures: list[str] = []
    with _fuzzing(root, rel) as write:
        for shape in (*SHAPES, [5], {"k": 5}):
            if shape == before or _same_kind(before, shape):
                continue
            document = json.loads(original_bytes)
            _set(document, pointer, shape)
            write(document)
            code, out, err = _check_refs(root)
            label = f"{pointer}={shape!r}: exit {code}"
            if "[internal]" in out or "Traceback" in err:
                failures.append(f"{label} raised\n{out}")
            elif rel in REHASHED and _HASH_LINE in out:
                failures.append(f"{label}: the hash line named it, not the checks\n{out}")
            elif cited and _OUT_OF_DATE in out:
                failures.append(f"{label}: the out-of-date line named it, not the checks\n{out}")
            elif shape in legal:
                if code not in (0, 1) or not all(
                    line.split("] ", 1)[-1].startswith(str(root)) for line in out.splitlines()
                ):
                    failures.append(f"{label}: a legal shape names a line off the run\n{out}")
            elif code != 1:
                failures.append(f"{label}: a wrong shape went unreported\n{out}")
            elif not _names(out, path):
                failures.append(f"{label} but no finding names {rel}\n{out}")
    assert path.read_bytes() == original_bytes
    return failures


def test_a_seed_pointer_without_a_leading_slash_is_a_finding_naming_the_instance(runs):
    """resolve_pointer raises on it; check_instances now names it first."""
    root = runs["full"]
    path = root / "04-instances/scn-open/expected.json"
    original_bytes = path.read_bytes()
    expected = json.loads(original_bytes)
    expected["assertions"][0]["grounded_in"]["seed_pointer"] = "x"
    try:
        path.write_text(json.dumps(expected), encoding="utf-8")
        code, out, err = _check_refs(root)
    finally:
        path.write_bytes(original_bytes)
    assert code == 1, out
    assert "[internal]" not in out and "Traceback" not in err, out + err
    assert _names(out, path), out


def test_an_array_index_past_the_int_string_limit_does_not_resolve():
    """int() raises ValueError past 4300 digits; resolve_pointer must not reach it."""
    assert resolve_pointer({"a": [1]}, "/a/" + "1" * 5000) is UNSET
    assert resolve_pointer({"a": [1, 2]}, "/a/1") == 2


def test_a_claim_locator_with_a_5000_digit_index_is_a_finding_naming_the_claims_file(runs):
    """Through check-refs: the schema_claim payload check resolves the locator,
    and the oversized index is now "resolves to nothing" against the claims file
    rather than an [internal] line naming the run root."""
    root = runs["full"]
    services = json.loads((root / "01-services.json").read_text(encoding="utf-8"))
    schema_claim = next(
        tool["schema_claim"]
        for service in services["services"]
        for tool in service["tools"]
        if isinstance(tool.get("schema_claim"), str)
    )
    for claims_path in sorted((root / "01-claims").glob("*.json")):
        payload = json.loads(claims_path.read_text(encoding="utf-8"))
        for claim in payload["claims"]:
            if claim["id"] == schema_claim:
                break
        else:
            continue
        break
    else:  # pragma: no cover - the toy world always carries one
        pytest.fail(f"no claims file defines {schema_claim}")
    original_bytes = claims_path.read_bytes()
    claim["evidence"][0]["locator"] = "#/tools/" + "1" * 5000
    try:
        claims_path.write_text(json.dumps(payload), encoding="utf-8")
        code, out, err = _check_refs(root)
    finally:
        claims_path.write_bytes(original_bytes)
    assert code == 1, out
    assert "[internal]" not in out and "Traceback" not in err, out + err
    assert _names(out, claims_path), out


def test_a_non_object_record_in_a_seed_collection_is_named_once_against_the_seed(runs):
    """invariants._records checked the collection was a list but not its items, so
    `_field`'s `record.get` raised on a `5` into an [internal] line. The item is
    now skipped by the invariants and reported once, by _check_seed_conformance,
    as "record is not an object" against seed.json -- never a second time."""
    root = runs["full"]
    seed_path = root / "04-instances/scn-open/seed.json"
    original_bytes = seed_path.read_bytes()
    seed = json.loads(original_bytes)
    # `tickets` is the collection the toy world's count and unique invariants walk.
    seed["collections"]["tickets"].append(5)
    try:
        seed_path.write_text(json.dumps(seed), encoding="utf-8")
        code, out, err = _check_refs(root)
    finally:
        seed_path.write_bytes(original_bytes)
    assert code == 1, out
    assert "[internal]" not in out and "Traceback" not in err, out + err
    assert _names(out, seed_path), out
    named = [line for line in out.splitlines() if str(seed_path) in line]
    assert sum("record is not an object" in line for line in named) == 1, out
    assert len(named) == 1, out


def _mutated_check_refs(root: Path, rel: str, pointer: str, value: object):
    path = root / rel
    original_bytes = path.read_bytes()
    document = json.loads(original_bytes)
    _set(document, pointer, value)
    try:
        path.write_text(json.dumps(document), encoding="utf-8")
        return path, *_check_refs(root)
    finally:
        path.write_bytes(original_bytes)


@pytest.mark.parametrize(
    ("pointer", "value"),
    [
        ("/tasks/0/results/0/role", []),
        ("/tasks/0/results/0/role", {}),
        ("/tasks/0/results/0/role", 7),
        ("/tasks/0/results/0/reward", "x"),
        ("/tasks/0/results/0/reward", None),
        ("/tasks/0/results/0/reward", []),
        ("/tasks/0/results/0/reward", True),
    ],
)
def test_a_wrong_typed_role_or_reward_in_the_report_is_a_finding_naming_it(runs, pointer, value):
    """_malformed_task_results checked role and reward were present but not their
    types, so smoke.comparable (a set of roles) and task_flags (`>=` on a reward)
    still raised from check_report into an [internal] line naming no artifact."""
    path, code, out, err = _mutated_check_refs(runs["smoke"], "07-report.json", pointer, value)
    assert code == 1, out
    assert "[internal]" not in out and "Traceback" not in err, out + err
    assert _names(out, path), out


@pytest.mark.parametrize(
    ("rel", "pointer"),
    [
        ("01-services.json", "/services/0/id"),
        ("manifest.json", "/inputs/0/stored_as"),
        ("manifest.json", "/partials/0/path"),
    ],
)
def test_an_id_too_long_to_be_a_filename_is_a_finding_not_exit_two(runs, rel, pointer):
    """Path.is_file re-raises ENAMETOOLONG, which cli.py maps to exit 2: a stage
    defect surfacing as "retrying cannot help". Now a finding naming the artifact."""
    path, code, out, err = _mutated_check_refs(runs["full"], rel, pointer, "a" * 300)
    assert code == 1, out + err
    assert "[internal]" not in out and "Traceback" not in err, out + err
    assert _names(out, path), out


@pytest.mark.parametrize("sid", ["", ".", "a/b", "../x"])
def test_a_slice_id_that_is_no_usable_filename_is_a_finding_naming_the_plan(runs, sid):
    """run.slice_shard raised UnsafeSegment on it, which reached cli.py as an
    [internal] line; check_slices now names the id against 00-slices.json."""
    path, code, out, err = _mutated_check_refs(
        runs["triage"], "00-slices.json", "/slices/0/id", sid
    )
    assert code == 1, out
    assert "[internal]" not in out and "Traceback" not in err, out + err
    assert any(
        line.split("] ", 1)[-1].startswith(f"{path}#/slices/0/id") for line in out.splitlines()
    ), out


@pytest.mark.parametrize(
    ("rel", "pointer", "expected"),
    [
        ("manifest.json", "/inputs/0/artifact_id", "input 7 has no claims file on disk"),
        (
            "01-capabilities.json",
            "/capabilities/0/id",
            "no outcome classes for declared capability 7",
        ),
    ],
)
def test_a_numeric_id_keeps_the_finding_it_printed_before_the_sweep(runs, rel, pointer, expected):
    """A string-only filter dropped these; the sweep must not change an existing finding."""
    _, code, out, err = _mutated_check_refs(runs["full"], rel, pointer, 7)
    assert code == 1, out
    assert "[internal]" not in out and "Traceback" not in err, out + err
    assert expected in out, out
