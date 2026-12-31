"""JSON Schema validation of run artifacts: layer 1 of three.

Layer 1 checks shape only. Cross-artifact references, seed-pointer
reachability, and world-model invariants are layer 2 and live in refs.py;
layer 3 is the smoke gate. A stage's output must clear layer 1 before the
orchestrator dispatches the next stage.

Findings are returned, never raised: the orchestrator's contract is one
bounded repair attempt with the findings appended to the stage prompt, which
needs the full list rather than the first failure.

**The schemas anchor patterns with `\\A` and `\\Z`, not `^` and `$`.** JSON
Schema specifies ECMA-262 regexes, where those escapes are not defined, so
these schemas are portable only to a Python validator. That is a deliberate
trade: Python's `re` lets `$` match immediately before a trailing newline, so
`"scn-001\\n"` would satisfy every id pattern and then raise UnsafeSegment when
joined into a path -- surfacing a repairable stage defect as exit 2, a
misconfigured harness. Nothing outside this package validates these artifacts.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Sequence
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

from rubrica.artifacts import ArtifactError, read_json, read_json_or_none
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.paths import STAGES, RunPaths, list_json

# Artifact kind -> schema filename.
ARTIFACT_SCHEMAS: dict[str, str] = {
    "manifest": "manifest-0.1.json",
    "claims": "claims-0.1.json",
    "world-model": "world-model-0.1.json",
    "scenarios": "scenarios-0.1.json",
    "coverage": "coverage-0.1.json",
    "seed": "seed-0.1.json",
    "expected": "expected-0.1.json",
    "verdict": "verdict-0.1.json",
    "suite-expected": "suite-expected-0.1.json",
    "report": "report-0.1.json",
    "catalogue": "catalogue-0.1.json",
    "triage": "triage-0.1.json",
    # The triage split's part kinds. Each is one pass's (or, for adoptions,
    # one code subcommand's) slice of what was once a single triage record,
    # and every one of them $refs triage-0.1.json's $defs (a disposition, a
    # surface, a deficiency, a projection) rather than restating them --
    # spec section 7 of the staged-triage design.
    "slices": "slices-0.1.json",
    "objective": "objective-0.1.json",
    "dispositions-part": "dispositions-part-0.1.json",
    "audit": "audit-0.1.json",
    "adoptions": "adoptions-0.1.json",
    # The reconcile partials. Each is one pass's slice of what was once a single
    # world model, and every one of them $refs world-model-0.1.json's $defs
    # rather than restating an element definition.
    "subjects": "subjects-0.1.json",
    "contradictions-part": "contradictions-part-0.1.json",
    "capabilities-part": "capabilities-part-0.1.json",
    "outcomes-part": "outcomes-part-0.1.json",
    "entities-part": "entities-part-0.1.json",
    "goals-part": "goals-part-0.1.json",
    "gaps-part": "gaps-part-0.1.json",
    # The tool-interface kinds, each with a producer now: `services-part` is
    # reconcile-services', the barrier pass that groups the declared tools, and
    # `interface` is synthesise-interfaces', the code stage that derives one
    # OpenAPI document per service from it. Both therefore carry a STAGE_ARTIFACTS
    # row and an entry in artifacts.md -- the second landed one commit after its
    # schema did, which is why the schema was reviewable before anything depended
    # on it.
    "services-part": "services-part-0.1.json",
    "interface": "interface-0.1.json",
    # inputs-seen-0.1.json is deliberately absent from this map, and is the only
    # schema in the package that is not an artifact kind. It holds one $defs/row
    # that every reconcile partial whose pass owns a claim kind $refs, and no
    # stage produces a document of that shape on its own -- so a kind here would
    # name an artifact `validate --stage X` must never look for.
    # _schema_registry globs the directory and registers by filename, so the
    # cross-file $ref resolves without an entry.
    #
    # The propose/score loop's part kinds. Each is one dispatch's slice of a
    # document that used to be emitted whole by a model, and none of them restates
    # an element it shares with a sealed document: they resolve into
    # scenarios-0.1.json and coverage-0.1.json instead. Two of those refs target a
    # *property* subschema rather than a $defs entry, which is a legal target and
    # the one available here -- and score-part's `status` is a deliberate
    # restatement rather than a ref, because it is a proper SUBSET of the sealed
    # scenario's enum. artifacts.md's "The propose/score loop's parts" section
    # argues both, and the ref/restatement split is the rule to cite rather than
    # any one schema's wording.
    "batches": "batches-0.1.json",
    "scenarios-part": "scenarios-part-0.1.json",
    "score-part": "score-part-0.1.json",
    # Config kinds. Human-authored inputs, not stage outputs, so they are
    # deliberately absent from STAGE_ARTIFACTS: no stage produces them and
    # `validate --stage X` must never look for them.
    "agents": "agents-0.1.json",
    "gold": "gold-0.1.json",
    # A fourth category, HUMAN_RUN_KINDS below, and deliberately in neither of
    # the two sets beside it. Human-authored like the config kinds, but each
    # *does* live in a run directory, which is what CONFIG_KINDS' "never joined
    # into a run path" excludes. No stage produces either, so both stay out of
    # STAGE_ARTIFACTS and `validate --stage X` never hunts for them. Registered
    # here so `validate_artifact(path, kind)` can check a hand-edited file:
    # waivers.json, which `rubrica waive` writes, and 07-rulings.json, which
    # `rubrica rule` writes.
    "waivers": "waivers-0.1.json",
    "rulings": "rulings-0.1.json",
    # calibrate's verdict for one artifact task: 05-calibration/<id>.json, which the
    # calibrate stage writes for each active artifact instance.
    "calibration": "calibration-0.1.json",
    # An artifact scenario's instance files: its task (task.json) and its two
    # reference graphs (reference_a.json, reference_b.json), which take the place
    # of a tool instance's expected.json. Each schema checks only the root keys and
    # the contract; check-refs applies the artifact verifier's own rules to the
    # rest. `reference` has an open root, as the verifier's record graph does.
    # Both are in no STAGE_ARTIFACTS row yet: rb-instantiate still declares
    # what a tool instance holds, and a row would make every tool run's
    # `validate --stage instantiate` ask for a task it should not have.
    "artifact-task": "artifact-task-0.1.json",
    "reference": "record-graph-0.1.json",
    # emit's second output: the annotations.yaml of each case of the aeh dataset,
    # which emit --format aeh writes as JSON text. Its task and seed $ref the
    # instance kinds' schemas, since they are copies of those files.
    "dataset-annotations": "dataset-annotations-0.1.json",
    # smoke's second output: 07-replay.json, its replay of each calibrated probe
    # through the judge 06-dataset ships.
    "replay": "replay-0.1.json",
    # The record of one trial smoke imported from a harness run folder:
    # 07-trials/<trial_id>/<scenario_id>/trial.json. smoke's, though a run has
    # trials only once an operator has run agents on its dataset (_owes_none).
    "trial": "trial-0.1.json",
    # smoke's scores of the stored trials: 07-trials.json, which a run owes
    # only once a trial is stored (_owes_none).
    "trials": "trials-0.1.json",
    # The record of a task's one fix at gate 4: 07-fixes/<scenario_id>/fix.json.
    # Two commands write it, `rubrica fix-start` and `rubrica fix-check`, not a
    # stage and not a person, so it is in no STAGE_ARTIFACTS row and not in
    # HUMAN_RUN_KINDS. fixes.load holds it to this schema on every read.
    "fix": "fix-0.1.json",
}

# Config artifact kinds: human-authored, never joined into a run path, never
# produced by a stage. The one definition of this set -- tests that need to
# know which kinds are config rather than stage output import it rather than
# restating the literal, which is how {"agents", "gold"} drifted out of sync
# with ARTIFACT_SCHEMAS before this constant existed.
CONFIG_KINDS: frozenset[str] = frozenset({"agents", "gold"})

# Human run kinds: human-authored like the config kinds, and kept inside a run
# like the stage outputs, so in neither CONFIG_KINDS nor STAGE_ARTIFACTS. A
# person writes each through a command (`rubrica waive`, `rubrica rule`), and the
# module that reads it validates it there, since no `validate --stage X` does. The
# one definition of this set, for the reason CONFIG_KINDS gives.
HUMAN_RUN_KINDS: frozenset[str] = frozenset({"waivers", "rulings"})

# Which artifact kinds each stage must produce. Every stage now has a real
# gate: a stage that produced none of its required kinds fails layer 1
# rather than passing trivially, so the orchestrator never dispatches the
# next stage against an empty or missing output.
STAGE_ARTIFACTS: dict[str, tuple[str, ...]] = {
    "survey": ("catalogue",),
    "triage-slices": ("slices",),
    "triage-objective": ("objective",),
    "triage-rule": ("dispositions-part",),
    # The self-audit, dispatched once every triage-rule part has landed. It
    # writes the same "audit" kind check_audit already reads and rejects on
    # a missing digest_insufficient/needs_projection pairing.
    "triage-audit": ("audit",),
    # triage-seal writes the "triage" kind: the same 00-triage.json the
    # monolithic triage stage this family replaced used to write directly.
    # That is exactly why triage-0.1.json needed no revision for the split:
    # the sealed record's shape does not change, only which code produces it.
    "triage-seal": ("triage",),
    "intake": ("manifest",),
    "extract": ("claims",),
    "reconcile-subjects": ("subjects",),
    "reconcile-contradict": ("contradictions-part",),
    "reconcile-capabilities": ("capabilities-part",),
    "reconcile-outcomes": ("outcomes-part",),
    "reconcile-entities": ("entities-part",),
    "reconcile-goals": ("goals-part",),
    "reconcile-gaps": ("gaps-part",),
    "reconcile-services": ("services-part",),
    "synthesise-interfaces": ("interface",),
    "reconcile-seal": ("world-model",),
    "propose-batches": ("batches",),
    # propose now writes only its own batch's part. The stage that produces the
    # accumulating 02-scenarios.json is propose-seal, which is code.
    "propose": ("scenarios-part",),
    "propose-seal": ("scenarios",),
    # score writes only what it decides; the matrices and the report around them
    # are score-seal's, which is why the "coverage" kind moved off this row.
    "score": ("score-part",),
    "score-seal": ("coverage",),
    "instantiate": ("seed", "expected"),
    "challenge": ("verdict",),
    "calibrate": ("calibration",),
    # emit's two output formats: Harbor's tests/expected.json in each package, and
    # each dataset case's annotations.yaml. A run that has one owes none of the
    # other (_owes_none), since each format carries one binding kind.
    "emit": ("suite-expected", "dataset-annotations"),
    # smoke's outputs, each owed by what the run has (_owes_none): the report on
    # the Harbor packages, the replay of the dataset, and the scores of the
    # stored trials with each stored trial's record.
    "smoke": ("report", "replay", "trials", "trial"),
}


class UnknownStage(ValueError):
    """Raised for a stage name that is not in paths.STAGES."""


def schema_dir() -> Path:
    """Directory holding the artifact schemas.

    The schemas ship as package data beside this module rather than at the
    repository root, so an installed (non-editable) copy can validate. Walking
    up to the repo root only ever worked for an editable install.

    Overridable via RUBRICA_SCHEMA_DIR so a caller can validate against a
    candidate schema set without reinstalling the package.
    """
    override = os.environ.get("RUBRICA_SCHEMA_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent / "schema"


class SchemaShapeError(KeyError):
    """A schema the parser reads its choices from lacks the value, or has it in
    the wrong shape.

    A KeyError subclass so cli.main's parser-build guard, which already catches
    KeyError, still turns it into exit 2 -- this is a misconfigured harness, not
    a stage defect. It exists because a bare KeyError prints only the missing
    key: deleting `$defs/phase` from triage-0.1.json printed `KeyError: 'phase'`
    and no file name, and the hint beside it blamed the manifest schema. The
    message names the file and the path being read, so the reader is pointed at
    the schema that actually failed. `__str__` is overridden because KeyError's
    own wraps the message in quotes as if it were a key.
    """

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""


def _schema_value(schema_root: Path, kind: str, keys: tuple[str, ...], wanted: str) -> object:
    """Read the value at `keys` inside the `kind` schema, naming the file on failure.

    `wanted` says what the caller was looking for, in words, so the error reads
    as a sentence rather than a bare JSON pointer. A missing key, or a non-object
    on the way down, is a SchemaShapeError; the callers check the shape of the
    value itself.
    """
    name = ARTIFACT_SCHEMAS[kind]
    node: object = read_json(schema_root / name)
    walked: list[str] = []
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            pointer = "/" + "/".join([*walked, key])
            raise SchemaShapeError(f"{name} has no {pointer} ({wanted}) in {schema_root}")
        node = node[key]
        walked.append(key)
    return node


def _string_tuple(
    schema_root: Path, kind: str, keys: tuple[str, ...], wanted: str
) -> tuple[str, ...]:
    """_schema_value for an enum: the value must be a list of strings."""
    value = _schema_value(schema_root, kind, keys, wanted)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        pointer = "/" + "/".join(keys)
        raise SchemaShapeError(
            f"{ARTIFACT_SCHEMAS[kind]} {pointer} ({wanted}) is not a list of strings: {value!r}"
        )
    return tuple(value)


@functools.cache
def _manifest_stage_efforts(schema_root: Path) -> tuple[str, ...]:
    """The cached half of manifest_stage_efforts, keyed on schema_root.

    Same reason _validator_for below takes schema_root as a cache key rather
    than reading schema_dir() inside: a plain zero-argument @functools.cache
    would return the first schema it ever saw for the life of the process, so
    a test overriding RUBRICA_SCHEMA_DIR after some earlier call (parser
    construction happens on every CLI invocation, so there always is an
    earlier call) would silently get the old effort list back -- correct only
    as long as every caller remembered to `.cache_clear()` first. Keying on
    the root makes that scaffolding unnecessary rather than merely documented.
    """
    return _string_tuple(
        schema_root,
        "manifest",
        ("properties", "stages", "additionalProperties", "properties", "effort", "enum"),
        "the effort levels record-stage --effort accepts",
    )


def manifest_stage_efforts() -> tuple[str, ...]:
    """The effort levels manifest.stages accepts, read out of the active schema.

    `record-stage` uses this as its argparse choices, so the CLI cannot accept
    an effort the manifest schema will reject -- and there is no second copy of
    the enum to keep in step. Reads the *active* schema_dir() on every call
    (cheap: a small JSON file, cached per root by _manifest_stage_efforts), so
    a RUBRICA_SCHEMA_DIR override takes effect immediately with no cache to
    clear.
    """
    return _manifest_stage_efforts(schema_dir())


@functools.cache
def _catalogue_candidate_kinds(schema_root: Path) -> tuple[str, ...]:
    """The cached half of catalogue_candidate_kinds, keyed on schema_root.

    Keyed on the root for _manifest_stage_efforts' reason: a zero-argument
    @functools.cache would pin the first schema the process ever read, and
    parser construction happens on every CLI invocation, so there always is an
    earlier call for a RUBRICA_SCHEMA_DIR override to lose to.
    """
    return _string_tuple(
        schema_root,
        "catalogue",
        ("$defs", "kind", "enum"),
        "the candidate kinds triage-slices --defer-kind accepts",
    )


def catalogue_candidate_kinds() -> tuple[str, ...]:
    """The candidate kinds a catalogue can carry, read out of the active schema.

    `triage-slices --defer-kind` uses this as its argparse choices, so the CLI
    cannot accept a kind the schema will reject -- and there is no second copy of
    the enum to keep in step. A hand-typed list here would accept a `--defer-kind`
    that silently deferred nothing, which is the worst available failure: the run
    would cost full price and report a phase.

    Read from **catalogue-0.1.json**, and the name says so because the file it
    reads is the whole point: `--defer-kind` selects catalogue candidates, so the
    enum that matters is the one validating the `kind` each candidate carries.
    triage-0.1.json restates that enum for its projection fields, byte-identically
    today with nothing pinning the two equal -- reading the restatement would let a
    kind added to the catalogue alone be rejected here, which is the silent-defer
    failure above arriving through the copy rather than through a hand-typed list.
    `$defs/phase.deferred_kinds` $refs this same file for that reason, so the
    choices and the constraint cannot disagree.
    """
    return _catalogue_candidate_kinds(schema_dir())


@functools.cache
def _phase_number_minimum(schema_root: Path) -> int:
    """The cached half of phase_number_minimum, keyed on schema_root for
    _catalogue_candidate_kinds' reason."""
    minimum = _schema_value(
        schema_root,
        "triage",
        ("$defs", "phase", "properties", "number", "minimum"),
        "the smallest number triage-slices --phase accepts",
    )
    # bool is an int subclass, and `minimum: true` is a schema nobody meant; a
    # TypeError here is caught by cli.main's parser-build guard and exits 2.
    if isinstance(minimum, bool) or not isinstance(minimum, int):
        raise TypeError(
            f"{ARTIFACT_SCHEMAS['triage']} $defs/phase/properties/number/minimum "
            f"is not an integer: {minimum!r}"
        )
    return minimum


def phase_number_minimum() -> int:
    """The smallest phase number a `phase` block may carry, read out of the active
    triage schema.

    `triage-slices --phase` uses this to refuse a number below it at parse time,
    so a flag typo is exit 2 -- argv is where it came from, and no stage
    re-dispatch fixes a flag. Without it `--phase 0` exited 0 and wrote a
    00-slices.json its own schema rejects, so the typo surfaced one stage later
    as an exit-1 finding against an artifact whose producer did nothing wrong.
    Read from triage-0.1.json, which owns `$defs/phase` and is $ref'd by the
    other three documents carrying the block, so there is no second copy of the
    bound to keep in step.
    """
    return _phase_number_minimum(schema_dir())


@functools.cache
def _schema_registry(schema_root: Path) -> Registry:
    """Every schema in `schema_root`, keyed by filename, for cross-file `$ref`.

    The partial schemas the reconcile passes write are made of the *same*
    elements as the world model -- a capability, an entity, a gap -- so they
    `$ref` `world-model-0.1.json#/$defs/...` rather than restate the definitions.
    Restating them is the drift this package already refuses elsewhere ("derive,
    do not restate"), and a duplicated `$defs/entity` that fell behind would make
    a partial accept an element the assembled world model then rejects.
    The triage part schemas are made of the *same* elements as the sealed
    triage record -- a disposition, a surface, a deficiency, a projection --
    so they `$ref` `triage-0.1.json#/$defs/...` rather than restate the
    definitions. Restating them is the drift this package already refuses
    elsewhere ("derive, do not restate"), and a duplicated `$defs/disposition`
    that fell behind would let a part accept a shape the seal then rejects.

    Keyed on schema_root for the same reason _validator_for is: a plain
    zero-argument cache would pin the first directory it ever saw, so a test
    overriding RUBRICA_SCHEMA_DIR would validate against the old one.

    Registered by filename rather than relying on each schema's `$id` alone,
    even though every shipped schema carries one equal to its filename: a new
    schema that forgets `$id` then still resolves, instead of failing only for
    the file that refs it.
    """
    return Registry().with_resources(
        [
            (
                path.name,
                Resource.from_contents(read_json(path), default_specification=DRAFT202012),
            )
            for path in sorted(schema_root.glob("*.json"))
        ]
    )


@functools.cache
def _validator_for(kind: str, schema_root: Path) -> Draft202012Validator:
    """Compiled validator, cached on (kind, schema_root).

    schema_root is part of the key rather than read inside, so overriding
    RUBRICA_SCHEMA_DIR does not return a validator built from the old one.
    """
    try:
        filename = ARTIFACT_SCHEMAS[kind]
    except KeyError as exc:
        raise KeyError(f"no schema registered for artifact kind {kind!r}") from exc
    schema = read_json(schema_root / filename)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        # A schema file that is readable JSON but not a valid schema is the same
        # class of problem as one that is absent: the harness was pointed at a
        # schema directory it cannot work with, and no repair of any *artifact*
        # can help. UsageError, so cli.py's handler exits 2 naming this file --
        # matching the ArtifactError read_json raises one line above when the
        # same file is missing, which already exits 2.
        #
        # Measured before this door existed, with a copied schema/ whose
        # slices-0.1.json was replaced by {"type": 7}: exit 1, nine stdout
        # lines, and an [internal] finding anchored on the run directory. Three
        # violations at once -- a misconfigured run reported as a repairable
        # stage defect, one finding spread over nine lines, and the wrong
        # artifact named, since nothing was wrong with the run at all.
        # exc.message, not exc: SchemaError's str dumps the whole metaschema
        # branch it failed against, eleven lines for one sentence of reason.
        raise UsageError(f"invalid JSON Schema in {schema_root / filename}: {exc.message}") from exc
    return Draft202012Validator(schema, registry=_schema_registry(schema_root))


def _pointer(parts) -> str:
    """RFC 6901 pointer naming where in the artifact the error is.

    Tokens are escaped, `~` before `/`, or the second replacement would
    re-escape what the first produced. Same rule and same order as
    survey.py's `_escape_pointer_token`, which carries the measurement that
    established it -- one convention with two call sites rather than two
    coincidences, and if it ever needs changing both must change together.

    Unescaped, this was already wrong and became commonly wrong with the
    `interface` kind: every path key in an interface document is
    `/<tool_name>`, so a finding there rendered `/paths//query_tickets`, which
    is also exactly how a property named `""` followed by `"query_tickets"`
    renders. `/paths/~1query_tickets` says which one it is.

    `str(part)` because `error.absolute_path` carries array indices as ints
    alongside property names, and only the names need escaping.
    """
    return "".join(f"/{str(part).replace('~', '~0').replace('/', '~1')}" for part in parts)


def validate_artifact(path: Path, kind: str) -> list[Finding]:
    """Validate one artifact file against the schema for `kind`.

    A `$ref` the registry cannot resolve is re-raised as an ArtifactError naming
    the **schema directory**, because that is the thing that is wrong. Measured
    before this wrapper existed, with world-model-0.1.json absent from
    RUBRICA_SCHEMA_DIR and a partial schema $ref-ing into it: iter_errors raised
    jsonschema's _WrappedReferencingError, which is neither ArtifactError nor
    OSError, so cli.py's catch-all turned a misconfigured schema set into exit 1
    with an [internal] finding against the run root -- telling the orchestrator to
    spend its one repair attempt rewriting an artifact that was fine. A
    misconfigured run is exit 2, and a 1 must name the right artifact; this is
    both rules at once. Resolution is lazy, so the raise happens here inside
    iter_errors rather than when _validator_for compiled the schema.
    """
    path = Path(path)
    try:
        payload = read_json(path)
    except ArtifactError as exc:
        return [Finding(path, "schema", "", str(exc))]
    root = schema_dir()
    validator = _validator_for(kind, root)
    try:
        return [
            Finding(path, "schema", _pointer(error.absolute_path), error.message)
            for error in validator.iter_errors(payload)
        ]
    except Unresolvable as exc:
        raise ArtifactError(
            f"unresolvable schema reference while validating {kind!r} against the schemas "
            f"in {root}: {exc}"
        ) from exc


def _artifact_paths(run: RunPaths, kind: str) -> list[Path]:
    """Every file of `kind` that should exist in this run."""
    if kind == "catalogue":
        # Returned even when absent, unlike manifest and world-model's plain
        # is_file() gate: read_json's ArtifactError names the path in its
        # message ("missing artifact: <path>"), so validate_artifact anchors
        # the finding on 00-catalogue.json itself rather than on the run root.
        # An expected artifact that is missing has to be reported by name, or
        # a survey that wrote nothing passes its own gate.
        return [run.catalogue]
    if kind == "triage":
        return [run.triage] if run.triage.is_file() else []
    if kind == "objective":
        return [run.objective] if run.objective.is_file() else []
    if kind == "audit":
        return [run.audit] if run.audit.is_file() else []
    if kind == "slices":
        # Returned even when absent, for the same reason as catalogue above:
        # read_json's ArtifactError names 00-slices.json itself, so a
        # triage-slices that wrote nothing is reported by path rather than
        # passing because a bare is_file() gate found no expected file to check.
        return [run.slices]
    if kind == "manifest":
        return [run.manifest] if run.manifest.is_file() else []
    if kind == "world-model":
        return [run.world_model] if run.world_model.is_file() else []
    if kind == "scenarios":
        return [run.scenarios] if run.scenarios.is_file() else []
    if kind == "claims":
        return list_json(run.claims_dir)
    if kind == "dispositions-part":
        # Same shape as claims above: one file per fan-out member, named by
        # its own id, in a directory that does not exist until the first
        # member has written to it.
        return list_json(run.dispositions_dir)
    if kind == "coverage":
        # latest.json is a singleton artifact that happens to live in a
        # directory of round files, so it is required the way manifest.json and
        # 02-scenarios.json are, not merely globbed. Globbing alone let
        # round-1.json satisfy the gate on its own -- and since refs.check_limits
        # and refs.check_coverage both read coverage_latest and return [] when it
        # is absent, a score stage that wrote the round file and forgot the
        # pointer passed *both* gates with every coverage check bypassed.
        # Returning the absent path makes validate_artifact report it by name.
        rounds = list_json(run.coverage_dir)
        if not rounds and not run.coverage_dir.is_dir():
            return []
        if run.coverage_latest.is_file():
            return rounds
        return [run.coverage_latest, *rounds]
    if kind == "verdict":
        return list_json(run.verdicts_dir)
    if kind == "seed":
        return [run.seed(sid) for sid in run.scenario_ids_with_instances()]
    if kind == "expected":
        # Every instance but an artifact one, which has task.json and two
        # references instead. The instance's own files decide, not its scenario:
        # this layer reads one artifact at a time. check-refs holds each instance
        # to the file set its scenario's binding kind gives it. When this lists
        # none, validate_stage asks _owes_none whether none is owed.
        return [
            run.expected(sid)
            for sid in run.scenario_ids_with_instances()
            if not run.artifact_task(sid).is_file()
        ]
    if kind == "artifact-task":
        return [
            run.artifact_task(sid)
            for sid in run.scenario_ids_with_instances()
            if run.artifact_task(sid).is_file()
        ]
    if kind == "reference":
        # Both references of each artifact instance, present or not, so
        # validate_artifact names a missing one by its path.
        return [
            path
            for sid in run.scenario_ids_with_instances()
            if run.artifact_task(sid).is_file()
            for path in (run.reference_a(sid), run.reference_b(sid))
        ]
    if kind == "suite-expected":
        return [
            run.task_dir(sid) / "tests" / "expected.json" for sid in run.scenario_ids_with_tasks()
        ]
    if kind == "dataset-annotations":
        # emit_aeh imports refs, which imports this module, so importing it at
        # module scope here would be a load-time cycle (see _owed_verdicts).
        from rubrica.emit_aeh import ANNOTATIONS

        # Listed though absent, as suite-expected is, so validate_artifact names
        # a case that has no annotations.yaml by its path.
        return [run.dataset_case(sid) / ANNOTATIONS for sid in run.scenario_ids_with_cases()]
    if kind == "report":
        return [run.report] if run.report.is_file() else []
    if kind == "replay":
        return [run.replay_report] if run.replay_report.is_file() else []
    if kind == "trials":
        return [run.trials_report] if run.trials_report.is_file() else []
    if kind == "trial":
        # Every stored trial's trial.json, which is what makes it a stored trial.
        return [run.trial(trial_id, sid) for trial_id, sid in run.stored_trials()]
    if kind == "subjects":
        # Returned even when absent, like catalogue: read_json's ArtifactError
        # names the path, so a pass that wrote nothing fails its own gate by name
        # rather than passing trivially.
        return [run.subjects]
    if kind == "contradictions-part":
        return list_json(run.contradictions_dir)
    if kind == "capabilities-part":
        return [run.capabilities_part]
    if kind == "outcomes-part":
        return [run.outcomes_part]
    if kind == "entities-part":
        return [run.entities_part]
    if kind == "goals-part":
        return [run.goals_part]
    if kind == "gaps-part":
        return [run.gaps_part]
    if kind == "services-part":
        # The always-return form the other partials use, not the iterated one: a
        # pass that wrote nothing must fail its own gate by name rather than
        # passing trivially on an empty list.
        return [run.services_part]
    if kind == "interface":
        # Iterated, not always-return: this function has no service id, so the
        # always-return form could only invent a path.
        #
        # An empty list still reaches validate_stage's "produced no interface
        # artifact" arm against the run root, and that is NOT always the right
        # finding -- the same caveat batches carries just below, for the same
        # reason. A target whose corpus declares no tool is a real target:
        # rb-reconcile-services is instructed to write `services: []` for one, and
        # synthesis then correctly writes nothing and exits 0 having printed no
        # path. Asking this gate anyway accuses a run with no defect, so
        # rb-orchestrate gates the stage only when it printed at least one path.
        # That is pinned, and the name is on one line so it can be grepped:
        # test_the_interface_gate_over_a_run_with_no_services_names_the_run_root
        # (tests/unit/test_validate.py, mirroring the batches one below).
        # `validate --stage X` is right to answer what it was asked; the decision
        # is whether to ask.
        return list_json(run.interfaces_dir)
    if kind == "batches":
        # Iterated, and so empty when no round has a plan -- NOT the
        # always-return form catalogue/slices/subjects use. propose-batches
        # legitimately writes nothing when no hole is closable, and that absence
        # is how the loop learns it is over. What the iterated form buys is that
        # the finding, when there is one, names a plan that EXISTS: this function
        # has no round number, so the always-return form could only ever invent a
        # path. It does NOT stop layer 1 firing on a terminal round -- an empty
        # list still reaches validate_stage's "produced no batches artifact" arm
        # against the run root, which is why the orchestrator gates this stage
        # only when a plan was written (pinned by
        # test_the_batches_gate_over_a_run_with_no_plan_names_the_run_root).
        # "Failed" is distinguished from "no holes" by the subcommand's exit code,
        # which is 2 on every real failure, not by this gate. (Rulings R2, R9.)
        return [run.batches(r) for r in run.batches_rounds()]
    if kind == "scenarios-part":
        return [
            run.scenario_part(r, b)
            for r in run.scenario_part_rounds()
            for b in run.scenario_part_batch_ids(r)
        ]
    if kind == "score-part":
        return [run.score_part(r) for r in run.score_part_rounds()]
    if kind == "calibration":
        # Returned even when absent, one path per verdict calibrate owes, so a
        # verdict it did not write is reported by its own path. [] when nothing
        # is owed, and when which verdicts are owed is not known: validate_stage
        # tells the two apart (_owes_none).
        return _owed_verdicts(run) or []
    raise KeyError(f"unknown artifact kind {kind!r}")


def _owed_verdicts(run: RunPaths) -> list[Path] | None:
    """-> the calibration verdict each active artifact instance is owed, or None.

    calibrate writes one verdict for each active artifact scenario that has an
    instance directory (refs.active_artifact_instances). That set is a fact of
    the scenario list and the world model, so this kind of layer 1 reads two
    other documents to know which files it expects. Without them a calibrate
    that wrote nothing would pass its own gate. `expected` reads them too, only
    to know whether none is owed (_every_instance_is_an_artifact_one).

    None when either document is absent, does not parse, or is not an object:
    which verdicts are owed is then not known, and each document's own gate
    names its defect. A file that exists and cannot be read raises, for cli.py's
    exit 2.
    """
    # refs imports this module, so importing it at module scope here would be a
    # load-time cycle.
    from rubrica import refs

    world = read_json_or_none(run.world_model)
    scenarios = read_json_or_none(run.scenarios)
    if not isinstance(world, dict) or not isinstance(scenarios, dict):
        return None
    instances = refs.active_artifact_instances(run, world, scenarios)
    return [run.calibration(sid) for sid, _ in instances]


def _every_instance_is_an_artifact_one(run: RunPaths) -> bool:
    """True when the run has an instance directory, and each belongs to an artifact scenario.

    An artifact scenario is one whose capabilities are all artifact-bound
    (refs.scenario_binding_kind), whatever its status. Its instance holds
    task.json and two references, never an expected.json. The world model and
    the scenario list are read as _owed_verdicts reads them. False when there is
    no instance directory, when one belongs to a tool scenario or to no listed
    scenario, and when either document is absent, does not parse or is not an
    object: the stage then owes its expected.json files as before, and each
    document's own gate reports its defect. A document that exists and cannot
    be read raises, for cli.py's exit 2, as in _owed_verdicts: a finding that
    the stage produced nothing would blame the stage for an unreadable input.
    """
    # refs imports this module: see _owed_verdicts.
    from rubrica import refs

    instantiated = run.scenario_ids_with_instances()
    if not instantiated:
        return False
    world = read_json_or_none(run.world_model)
    scenarios = read_json_or_none(run.scenarios)
    if not isinstance(world, dict) or not isinstance(scenarios, dict):
        return False
    listed = scenarios.get("scenarios")
    kinds: dict[str, str | None] = {}
    for scenario in listed if isinstance(listed, list) else []:
        sid = scenario.get("id") if isinstance(scenario, dict) else None
        if isinstance(sid, str):
            # Where an id comes first, as refs.active_artifact_instances takes it.
            kinds.setdefault(sid, refs.scenario_binding_kind(world, scenario))
    return all(kinds.get(sid) == "artifact" for sid in instantiated)


def _owes_none(run: RunPaths, kind: str) -> bool:
    """True when the run owes no artifact of `kind`, so an empty list of them is clean.

    Eight kinds can be owed by none. The calibration verdicts: a run with no
    active artifact instance, as every tool run is, gets no verdict from
    calibrate and needs none. The expected.json files: a run whose every
    instance belongs to an artifact scenario has none by design. emit's two
    outputs: each format carries one binding kind, so a run that has Harbor
    packages owes no dataset case, and a run that has dataset cases owes no
    package. smoke's report and replay are owed by what emit wrote:
    07-report.json when 06-suite/ has a package, and 07-replay.json when
    06-dataset/ has a case, so a run with both owes both. A run with neither of
    emit's outputs owes both of emit's kinds and both of these, so it gets a
    finding for each. And smoke's trials: 07-trials.json and each trial.json
    are owed once a trial is stored under 07-trials/, and not before. Every
    other kind keeps the rule that a stage which produced none of its kind has
    failed.
    """
    if kind == "calibration":
        return _owed_verdicts(run) == []
    if kind == "expected":
        return _every_instance_is_an_artifact_one(run)
    if kind == "suite-expected":
        return bool(run.scenario_ids_with_cases())
    if kind == "dataset-annotations":
        return bool(run.scenario_ids_with_tasks())
    if kind in ("report", "replay"):
        packages, cases = bool(run.scenario_ids_with_tasks()), bool(run.scenario_ids_with_cases())
        if not (packages or cases):
            return False
        return not (packages if kind == "report" else cases)
    if kind in ("trials", "trial"):
        return not run.stored_trials()
    return False


def validate_stage(
    run: RunPaths, stage: str, *, rejected: Sequence[str] | None = None
) -> list[Finding]:
    """Validate every artifact the named stage is responsible for.

    An expected-but-absent artifact is itself a finding. A stage that
    produced nothing has failed, and passing silently would let the
    orchestrator dispatch the next stage against a missing input.

    `rejected` is for score alone: the scenario ids that a re-dispatch's
    rejection notice names (RUBRICA_REJECT). With it, the newest score part is
    held to the notice as well (check_rejection). With another stage, it is a
    usage error.
    """
    if stage not in STAGES:
        raise UnknownStage(f"unknown stage {stage!r}; expected one of {', '.join(STAGES)}")
    if rejected is not None and stage != "score":
        raise UsageError(f"--rejected applies only to --stage score, not {stage!r}")
    # First, so that a named id that is no scenario is exit 2 whatever the part holds.
    drift = check_rejection(run, rejected) if rejected is not None else []
    findings: list[Finding] = []
    for kind in STAGE_ARTIFACTS[stage]:
        paths = _artifact_paths(run, kind)
        if not paths and not _owes_none(run, kind):
            findings.append(
                Finding(run.root, "schema", "", f"stage {stage!r} produced no {kind} artifact")
            )
        for path in paths:
            findings.extend(validate_artifact(path, kind))
    return findings + drift


# The rule that each finding of rejection_findings ends with, one for each half.
REJECTION_RESTATES = "a rejection re-dispatch restates every judgment the notice does not name"
REJECTION_RULES = "a rejection re-dispatch rules every scenario its notice names rejected"
# The statuses that a dispatch ruled on: no ruling gives `proposed`.
_JUDGED = frozenset({"active", "duplicate", "rejected"})


def _judgment(entry: dict) -> str:
    """A scenario's or a ruling's judgment, in words: its status, with the
    `duplicate_of` of a duplicate and the `rejected_reason` of a rejected one.

    Two judgments are the same when their words are, since these are the fields
    the rule compares.
    """
    status = entry.get("status")
    if status == "duplicate":
        target = entry.get("duplicate_of")
        return f"duplicate of {target}" if isinstance(target, str) else "duplicate of no scenario"
    if status == "rejected":
        reason = entry.get("rejected_reason")
        return f"rejected as {reason}" if isinstance(reason, str) else "rejected with no reason"
    return status if isinstance(status, str) else "a ruling with no status"


def _scenarios_named(
    scenarios: object, rejected: Sequence[str], source: object = "02-scenarios.json"
) -> tuple[dict, list[str]]:
    """-> (each scenario of 02-scenarios.json by id, the ids `rejected` names, once each).

    A UsageError when the document has no scenarios list, naming it as `source`,
    or when `rejected` names an id that is no scenario in it: 02-scenarios.json
    is code output and the ids are the caller's, so no re-dispatch of score can
    repair either.
    """
    listed = scenarios.get("scenarios") if isinstance(scenarios, dict) else None
    if not isinstance(listed, list):
        raise UsageError(f"{source} has no scenarios list to hold a rejection to")
    before: dict[str, dict] = {}
    for scenario in listed:
        sid = scenario.get("id") if isinstance(scenario, dict) else None
        if isinstance(sid, str):
            before.setdefault(sid, scenario)
    named = list(dict.fromkeys(rejected))
    unknown = [sid for sid in named if sid not in before]
    if unknown:
        which = "which is not a scenario" if len(unknown) == 1 else "which are not scenarios"
        raise UsageError(f"--rejected names {', '.join(unknown)}, {which} in 02-scenarios.json")
    return before, named


def rejection_findings(
    scenarios: object, part: object, part_path: Path, rejected: Sequence[str]
) -> list[Finding]:
    """-> the findings on a rejection re-dispatch's score part, held to its notice.

    `scenarios` is 02-scenarios.json as it was before the dispatch: a score
    dispatch does not write it, and only propose-seal rebuilds it. `part` is the
    score part that the dispatch wrote, read from `part_path`, and `rejected`
    holds the ids its notice names. rb-score restates, in the part it writes,
    every judgment the notice leaves alone. So:

    - each scenario that 02-scenarios.json carries as `active`, `duplicate` or
      `rejected`, and that `rejected` does not name, has a ruling in the part
      with the same judgment (_judgment). A duplicate of a named id is exempt:
      rb-score folds nothing onto a rejected scenario, so it may take a new
      judgment, and check-refs holds the shape of the one it takes;
    - each id that `rejected` names has a ruling in the part that rules it
      `rejected`.

    One finding for each scenario that does not, in the order of
    02-scenarios.json: on the ruling's entry, or on `/rulings` when the part has
    no ruling for it. A part that is not an object with a `rulings` list gives
    none: the score gate's schema check names it, and the next gate compares the
    part that replaces it. The UsageErrors are _scenarios_named's.
    """
    before, named = _scenarios_named(scenarios, rejected)
    rulings = part.get("rulings") if isinstance(part, dict) else None
    if not isinstance(rulings, list):
        return []
    # Where an id comes first: propose-seal refuses a part that rules on one twice.
    ruled: dict[str, int] = {}
    for i, ruling in enumerate(rulings):
        sid = ruling.get("scenario_id") if isinstance(ruling, dict) else None
        if isinstance(sid, str):
            ruled.setdefault(sid, i)
    findings: list[Finding] = []
    missing = "the part has no ruling for it"
    for sid, scenario in before.items():
        i = ruled.get(sid)
        ruling = rulings[i] if i is not None else None
        if sid in named:
            if ruling is not None and ruling.get("status") == "rejected":
                continue
            now = missing if ruling is None else f"the part rules it {_judgment(ruling)}"
            message = f"{sid} is named by the rejection notice, and {now}: {REJECTION_RULES}"
        elif scenario.get("status") in _JUDGED:
            if ruling is not None and _judgment(ruling) == _judgment(scenario):
                continue
            if (
                ruling is not None
                and scenario.get("status") == "duplicate"
                and scenario.get("duplicate_of") in named
            ):
                continue
            now = missing if ruling is None else f"the part rules it {_judgment(ruling)}"
            message = (
                f"{sid} is {_judgment(scenario)} in 02-scenarios.json and the notice does not "
                f"name it, but {now}: {REJECTION_RESTATES}"
            )
        else:
            continue
        pointer = f"/rulings/{i}" if i is not None else "/rulings"
        findings.append(Finding(part_path, "rejection", pointer, message))
    return findings


def check_rejection(run: RunPaths, rejected: Sequence[str]) -> list[Finding]:
    """-> rejection_findings for this run: 02-scenarios.json and the newest score part.

    The newest part, `03-score/round-<N>.json` for the highest N, is the one a
    rejection re-dispatch rewrites, for the round being scored again. A
    02-scenarios.json that is absent or does not parse raises ArtifactError, and
    one that cannot be read raises OSError, as a part that cannot be read does:
    each is cli.py's exit 2, and so is one with no scenarios list, a UsageError
    that names it, or a named id that is no scenario. A run with no score part,
    or a part that is absent or does not parse, gets no finding here: the score
    gate names it.
    """
    scenarios = read_json(run.scenarios)
    _scenarios_named(scenarios, rejected, run.scenarios)
    rounds = run.score_part_rounds()
    if not rounds:
        return []
    path = run.score_part(rounds[-1])
    return rejection_findings(scenarios, read_json_or_none(path), path, rejected)
