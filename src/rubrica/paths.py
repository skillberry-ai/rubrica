"""Run-directory layout: the single source of truth for artifact paths.

Every module reads and writes artifacts through this module, so the on-disk
contract is expressed in exactly one place.
"""

from __future__ import annotations

import re
from pathlib import Path

from rubrica.errors import UsageError

# Stage names in pipeline order. The validate and check-refs CLIs accept
# these, and the orchestrator names the stage it is dispatching with them.
STAGES = (
    "survey",
    "triage-slices",
    "triage-objective",
    "triage-rule",
    # The last of the staged-triage family's prompt passes: the self-audit,
    # reading every triage-rule part plus 00-objective.json and writing what
    # the admitted set cannot cover. It has to sort immediately before
    # triage-seal: it cannot start until every fan-out member has finished
    # (the same barrier reconcile and score hold for their own fan-outs), and
    # triage-seal folds its 00-audit.json into the sealed record right after.
    "triage-audit",
    # triage-seal has to sort last in the family regardless of which of the
    # above has landed yet: it is the pass that seals every one of their
    # outputs into 00-triage.json, and this tuple is both the on-disk
    # numbering and the documentation of that ordering -- placing it any
    # earlier would draw both generated diagrams with the seal running
    # before the passes it seals.
    "triage-seal",
    "intake",
    "extract",
    # One logical step, engineered as substeps. Separate stages rather than one
    # skill branching on a slice id, for two reasons that are both load-bearing:
    # check-skills binds one skill file to one stage name, and manifest.stages
    # records model, effort and skill digest per stage -- which is what lets a
    # think-heavy pass carry a different budget from a mechanical one. The name
    # prefix keeps the family legible here, where the ordering is the pipeline's
    # documentation.
    "reconcile-subjects",
    "reconcile-contradict",
    "reconcile-capabilities",
    "reconcile-outcomes",
    "reconcile-entities",
    "reconcile-goals",
    "reconcile-gaps",
    # Owns the `tool` kind, and the only pass in this family whose output the
    # human at gate 1 reads as a description of something outside the run: the
    # services a simulator would stand in for.
    #
    # Nothing *above* it constrains the slot, and saying so is still the point: it
    # reads no partial, and every claims file exists the moment `extract` finishes,
    # so it could sort anywhere after `extract`. What bounds it is what reads its
    # output -- synthesise-interfaces derives from 01-services.json, and
    # reconcile-seal folds that part into the world model's optional `services`
    # field -- so it cannot sort after either of them. It sits at this end of that
    # window because this tuple is the pipeline's documentation and both generated
    # drawings render it in order: with the other prompt passes and ahead of the
    # seal, the family reads as one block.
    "reconcile-services",
    # Code, for emit's reason: one OpenAPI document per service is a pure function
    # of the tool contract, so two runs with identical groupings must produce
    # byte-identical documents or a difference in an emitted lab stops being
    # attributable to a stage. The only row in this band that does not merge
    # claims into a partial -- it derives documents from one part, reading
    # 01-claims/ solely to resolve each operation's request body. Its position is a
    # dependency: it reads 01-services.json, so it cannot sort before the pass that
    # writes it.
    "synthesise-interfaces",
    "reconcile-seal",
    # The propose/score loop, engineered as substeps for the reason the triage
    # and reconcile families are. propose-batches and both seals are code, so
    # they carry no skill and no manifest.stages entry, and their absence there
    # is not a finding.
    #
    # The two seals sort after the passes they seal, and propose-seal sorts
    # before score because score reads 02-scenarios.json: this tuple is the
    # documentation of that ordering, and placing either seal earlier would draw
    # both generated diagrams with a seal running before its own inputs.
    #
    # Stages 02a through 03b are a loop bounded by max_rounds, and the whole
    # loop repeats -- not just propose and score. score-seal computes the
    # coverage verdict's document; only the orchestrator acts on the verdict.
    "propose-batches",
    "propose",
    "propose-seal",
    "score",
    "score-seal",
    "instantiate",
    "challenge",
    # Code, for score-seal's reason: two runs over the same instances and the same
    # pack write the same verdicts, byte for byte. It runs the target pack's gate
    # on every active artifact instance and writes 05-calibration/<id>.json. It
    # sorts after challenge, because a challenge verdict of reject or re-seed is
    # acted on first (rb-orchestrate B9), and before emit, because gate 3 reads its
    # verdicts. On a run with no artifact scenario it writes nothing.
    "calibrate",
    "emit",
    "smoke",
)

_SAFE_SEGMENT = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]*\Z")

# The one definition of a round-part name, shared by batches_rounds,
# scenario_part_rounds and score_part_rounds so no two of them can disagree about
# what counts as a round.
#
# A regex rather than str.isdigit(), because isdigit() is *wider* than int() in
# one direction and equally wide in the other, and both hurt. Measured (codepoints
# spelled out rather than pasted: U+0663 is right-to-left and reorders the rest of
# a comment line in most editors):
#
#   - U+00B2, superscript two. isdigit() is True, int() raises a bare ValueError.
#     That is neither OSError nor UsageError, so unlike an unreadable directory it
#     is *not* in cli.py's exit-2 tuple -- it reaches the catch-all and becomes an
#     exit-1 [internal] finding, telling the orchestrator to repair a stage over a
#     directory name. Latent until a subcommand calls these, and closed here
#     rather than left to whichever caller first does.
#   - U+FF11 and U+0663, fullwidth one and Arabic-Indic three. isdigit() and int()
#     BOTH accept them, so no amount of guarding int() helps: a filter built on
#     either alone silently counts rounds 1 and 3 from names nothing ever wrote.
#
# re's `\d` is Unicode-wide too, so the explicit [0-9] class is load-bearing --
# `[1-9]\d{0,}` looks like the same pattern and accepts round-1<U+0663> as 13.
#
# `[1-9][0-9]*` rather than `\d+` on purpose, and this is a ruling, not an
# oversight: round-01 is REJECTED, not normalised to 1. `\d+` accepts it and
# int() folds it onto the same number, so round-01 beside round-1 yields
# [1, 1] -- a duplicated round makes a caller walk one round twice and every
# scenario id collide. Normalising would invent a round from a directory nobody
# writes; rejecting says the truth, that the name is not one of ours. It also
# excludes round-0, which the round_n >= 1 guards already refuse to build.
_ROUND_PART = re.compile(r"round-([1-9][0-9]*)")


class UnsafeSegment(ValueError):
    """Raised when an id from an artifact would escape the run directory."""


def list_dir(directory: Path) -> list[Path]:
    """Every entry directly inside `directory`, sorted; `[]` if it does not exist.

    The one place this package lists a run directory, because listing has a
    failure mode every caller was getting wrong in one of two ways.

    `Path.glob` *swallows* EACCES and yields nothing, so an unreadable
    `01-claims/` made `validate --stage extract` report "stage 'extract'
    produced no claims artifact" and made `check-refs` report four "no such
    claim" findings against a world model that was perfectly correct -- checks
    announcing absence, and in the refs case naming the wrong artifact
    entirely, because their input could not be read rather than was not there.
    `Path.iterdir` and `Path.is_dir` do the opposite and raise PermissionError
    (`is_dir` only swallows ENOENT/ENOTDIR/EBADF/ELOOP), which is not in
    cli.py's narrow catch tuple, so it reached the catch-all and dressed a
    filesystem problem as a repairable stage defect at exit 1.

    Neither is right: an unreadable run directory is the harness pointed at
    something it cannot read, which is exit 2. Raising the UsageError that maps
    there is what skills._skill_dirs already does for the same shape on the
    prompt directory. `is_dir()` on `directory` itself is inside the try for
    the same reason the comprehension is: it stats the path, so it raises when
    the *parent* is the unreadable one.
    """
    try:
        if not directory.is_dir():
            return []
        return sorted(directory.iterdir())
    except OSError as exc:
        raise UsageError(f"cannot read run directory: {directory} ({exc})") from exc


def list_json(directory: Path) -> list[Path]:
    """Every `*.json` file directly inside `directory`, sorted.

    The replacement for `sorted(directory.glob("*.json"))` at every call site
    that was reading a run's claims, coverage rounds or verdicts -- see
    list_dir for why the glob was the wrong tool.
    """
    try:
        return sorted(p for p in list_dir(directory) if p.suffix == ".json" and p.is_file())
    except OSError as exc:
        raise UsageError(f"cannot read run directory: {directory} ({exc})") from exc


def is_safe_segment(value: str) -> bool:
    """Whether `value` is safe to use as one path segment.

    The one definition of segment safety in the system. safe_segment raises on
    the negative answer, for call sites joining a path; callers that need to
    partition a list of names rather than abort on the first bad one ask this
    instead.
    """
    return isinstance(value, str) and bool(_SAFE_SEGMENT.match(value)) and ".." not in value


def segment_key(value: str) -> str:
    """The form under which two ids name the same file on a case-insensitive disk.

    Ids that stages write become file or folder names (a service id, a scenario
    id, a subject id), and _SAFE_SEGMENT allows capitals, so on macOS `sc-1` and
    `SC-1` are one `04-instances/` folder and the second write silently replaces
    the first. Every check that refuses a repeated id compares under this key, so
    a case-only repeat is the same finding as an exact one. One home, because
    three readers each spelling `casefold()` themselves are three answers free to
    drift.
    """
    return value.casefold()


def stored_name_collisions[K](named: list[tuple[K, str]]) -> list[tuple[K, str, K, str]]:
    """`(first_id, first_name, repeat_id, repeat_name)` for each stored name already taken.

    `named` is `(artifact_id, stored_as)` in copy order. Unique artifact ids do
    not give unique file names, because the stored name appends a suffix and an
    id may itself contain a dot: `capture-json-0` stored from a `.json` source
    and a suffix-less `capture-json-0.json` are both `capture-json-0.json`, and
    the second copy silently replaced the first (measured, on a run whose
    projection id was model-minted). Compared under `paths.segment_key`, since
    `orders.json` and `Orders.json` are one file on macOS too.

    One home for intake (which refuses a collision before copying) and
    `refs.check_inputs` (which records one already on disk): `refs` cannot import
    `intake`, and the hand copy it used to carry was free to drift, letting intake
    accept a set check-refs then flagged. The id is opaque here -- intake passes
    artifact ids, check-refs passes manifest entry indices.
    """
    seen: dict[str, tuple[K, str]] = {}
    out = []
    for artifact_id, name in named:
        key = segment_key(name)
        if key in seen:
            out.append((*seen[key], artifact_id, name))
        else:
            seen[key] = (artifact_id, name)
    return out


def duplicate_id_pairs(ids: list) -> list[tuple[str, str]]:
    """`(first, repeat)` for every id an earlier id already took, by segment_key.

    `first` is the earlier spelling and `repeat` this one's; they differ only when
    the two differ only in case. Deduplicated and sorted, so a checker reports one
    line per distinct pair. Non-string ids are skipped: an unhashable one would
    raise, and layer 1 owns the shape.
    """
    first_spelling: dict[str, str] = {}
    pairs: set[tuple[str, str]] = set()
    for value in ids:
        if not isinstance(value, str):
            continue
        key = segment_key(value)
        if key in first_spelling:
            pairs.add((first_spelling[key], value))
        else:
            first_spelling[key] = value
    return sorted(pairs)


def scenario_case_collision_message(first: str, repeat: str) -> str:
    """The one wording for two scenario ids that differ only in case.

    Shared by propose-seal (which refuses the parts) and check-refs (which reads
    the sealed document), so both say the same thing about the same defect.
    """
    return (
        f"scenario ids {first} and {repeat} differ only in case: on a case-insensitive "
        f"filesystem they would share the one folder 04-instances/{first}/, the one file "
        f"05-verdicts/{first}.json and one suite task folder, so one scenario overwrites "
        "the other"
    )


def safe_segment(value: str) -> str:
    """Return `value` if it is safe to use as one path segment, else raise.

    Ids in artifacts are produced by language models and must never be joined
    into a path unchecked: "../../etc" is a plausible thing for a confused
    stage to emit, and the run directory is the only place we write.
    """
    if not is_safe_segment(value):
        raise UnsafeSegment(f"unsafe path segment: {value!r}")
    return value


class RunPaths:
    """Resolves every artifact path for one run directory."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    def __repr__(self) -> str:
        return f"RunPaths({str(self.root)!r})"

    # -- singleton artifacts ---------------------------------------------
    @property
    def manifest(self) -> Path:
        return self.root / "manifest.json"

    @property
    def inputs_dir(self) -> Path:
        return self.root / "00-inputs"

    @property
    def pack_dir(self) -> Path:
        """The run's copy of its target pack, which intake makes when it is given one.

        In the 00 band beside 00-inputs/, for the same reason: intake copies it,
        and the manifest records the sha256 of each of its files.
        """
        return self.root / "00-pack"

    @property
    def pack_target(self) -> Path:
        return self.pack_dir / "target.json"

    @property
    def catalogue(self) -> Path:
        """Every candidate survey found, with one bounded digest each.

        In the 00 family beside 00-inputs/ because survey, triage and intake are
        00a, 00b and 00c -- the same relationship 01-claims/ and
        01-world-model.json already have.
        """
        return self.root / "00-catalogue.json"

    @property
    def triage(self) -> Path:
        """One disposition per candidate, plus deficiencies and projections."""
        return self.root / "00-triage.json"

    @property
    def slices(self) -> Path:
        """The catalogue partitioned into fixed-size slices for triage's passes.

        Still in the 00 band: the band means "what this run will be allowed to
        know," a property of the whole survey/triage/intake family rather than
        of the catalogue alone, and the 00-numbering stays intake's -- 00a/00b/00c
        -- no matter how many artifacts triage now writes on the way to its
        sealed record. Splitting triage into a slicer, three prompt passes and a
        seal turns one logical step into bounded substeps engineered for scale;
        every substep's own artifact still belongs where the single triage
        artifact used to sit, because the substep boundary is an engineering
        choice about *how* triage decides, not a new thing this run is allowed
        to know.
        """
        return self.root / "00-slices.json"

    @property
    def slices_dir(self) -> Path:
        return self.root / "00-slices"

    @property
    def objective(self) -> Path:
        return self.root / "00-objective.json"

    @property
    def dispositions_dir(self) -> Path:
        return self.root / "00-dispositions"

    @property
    def audit(self) -> Path:
        return self.root / "00-audit.json"

    @property
    def adoptions(self) -> Path:
        return self.root / "00-adoptions.json"

    @property
    def claims_dir(self) -> Path:
        return self.root / "01-claims"

    @property
    def subjects(self) -> Path:
        """The claim subject cover: every claim, assigned to one or more subjects.

        In the 01 family with the rest of world-model construction, because that
        is what the band means -- the numbering stays intake's, and everything
        between 01-claims/ and 01-world-model.json is one logical step engineered
        as substeps.
        """
        return self.root / "01-subjects.json"

    @property
    def contradictions_dir(self) -> Path:
        return self.root / "01-contradictions"

    @property
    def capabilities_part(self) -> Path:
        return self.root / "01-capabilities.json"

    @property
    def outcomes_part(self) -> Path:
        return self.root / "01-outcomes.json"

    @property
    def entities_part(self) -> Path:
        return self.root / "01-entities.json"

    @property
    def goals_part(self) -> Path:
        return self.root / "01-goals.json"

    @property
    def gaps_part(self) -> Path:
        return self.root / "01-gaps.json"

    @property
    def services_part(self) -> Path:
        """The tools the target declares, grouped into services.

        In the 01 band for the reason every other partial is: the numbering stays
        intake's, and everything between 01-claims/ and 01-world-model.json is one
        logical step engineered as substeps.

        The one input to reconcile-seal that may be absent. The seal folds it into
        the world model's optional `services` field when the file exists and omits
        the key entirely when it does not, so a run whose services pass never ran
        seals without one rather than asserting an empty grouping.
        """
        return self.root / "01-services.json"

    @property
    def interfaces_dir(self) -> Path:
        return self.root / "01-interfaces"

    def interface(self, service_id: str) -> Path:
        """One service's synthesised OpenAPI document.

        Derivable from the service id rather than recorded as a path field on the
        service, so there is nothing to drift out of agreement with the directory.
        Through safe_segment because a service id comes out of a prompt: callers
        that must report a bad one as a finding rather than abort ask
        is_safe_segment first -- see interfaces.synthesise.
        """
        return self.interfaces_dir / f"{safe_segment(service_id)}.json"

    @property
    def world_model(self) -> Path:
        return self.root / "01-world-model.json"

    @property
    def scenarios(self) -> Path:
        return self.root / "02-scenarios.json"

    @property
    def batches_dir(self) -> Path:
        return self.root / "02-batches"

    def batches(self, round_n: int) -> Path:
        """This round's batch plan.

        Per-round rather than a singleton `02-batches.json`, and the difference
        is a checker's correctness rather than tidiness: check_scenario_parts
        walks every round in scenario_part_rounds() and resolves each round's
        batch roster from here, so one overwritten file would validate round 1's
        parts against round 2's assignment -- emitting `no such batch` findings
        against parts that are correct, and naming the wrong artifact while doing
        it. This package has twice shipped a checker that named the wrong
        artifact, which is why the plan is kept beside the parts it explains
        rather than replaced by the next round's.
        """
        if round_n < 1:
            raise ValueError(f"batches round must be >= 1, got {round_n}")
        return self.batches_dir / f"round-{round_n}.json"

    def batches_rounds(self) -> list[int]:
        """Every round number that has a batch plan, ascending.

        The same shape as score_part_rounds, down to ignoring a stem that is not
        _ROUND_PART: a stray file in the directory must not be able to stop a
        round from being read.
        """
        rounds: list[int] = []
        for path in list_json(self.batches_dir):
            match = _ROUND_PART.fullmatch(path.stem)
            if match:
                rounds.append(int(match.group(1)))
        return sorted(rounds)

    @property
    def scenario_parts_dir(self) -> Path:
        return self.root / "02-scenarios"

    def scenario_round_dir(self, round_n: int) -> Path:
        if round_n < 1:
            raise ValueError(f"scenario round must be >= 1, got {round_n}")
        return self.scenario_parts_dir / f"round-{round_n}"

    def scenario_part(self, round_n: int, batch_id: str) -> Path:
        return self.scenario_round_dir(round_n) / f"{safe_segment(batch_id)}.json"

    def scenario_part_rounds(self) -> list[int]:
        """Every round number that has a part directory, ascending.

        Sorted numerically rather than lexically: round-10 must not sort between
        round-1 and round-2, which is exactly what sorted() on the stem does.

        Names that are not _ROUND_PART are skipped rather than raising -- a stray
        02-scenarios/notes.json, a round-x/, a plain file named round-3 -- for
        the reason score_part_rounds gives: this is what the seal iterates, and
        one stray entry must not stop a real round from being assembled.
        """
        rounds: list[int] = []
        try:
            for entry in list_dir(self.scenario_parts_dir):
                match = _ROUND_PART.fullmatch(entry.name)
                if match and entry.is_dir():
                    rounds.append(int(match.group(1)))
        except OSError as exc:
            # The same catch _instance_dir_names carries, for the same reason:
            # list_dir converts the failure of listing this directory, but a
            # directory that can be listed and not stat'ed through (mode 0o444)
            # makes `entry.is_dir()` on a *child* raise instead, and list_dir
            # never touches the child.
            #
            # This is message fidelity, not an exit-code repair: cli.py's
            # `except (OSError, UsageError, ArtifactError, UnknownStage)` already
            # maps both to exit 2. What the bare error got wrong is *which
            # artifact it named* -- it names an arbitrary child it happened to
            # stat first (.../02-scenarios/round-1) where every sibling listing
            # names the directory the accessor actually reads. Same exception
            # type and the same message shape as _instance_dir_names, so a
            # caller cannot tell the two apart.
            raise UsageError(
                f"cannot read run directory: {self.scenario_parts_dir} ({exc})"
            ) from exc
        return sorted(rounds)

    def _scenario_part_stems(self, round_n: int) -> list[str]:
        return [p.stem for p in list_json(self.scenario_round_dir(round_n))]

    def scenario_part_batch_ids(self, round_n: int) -> list[str]:
        """The safe batch ids with a part in this round, sorted."""
        return sorted(s for s in self._scenario_part_stems(round_n) if is_safe_segment(s))

    def unsafe_scenario_part_names(self, round_n: int) -> list[str]:
        """Part stems this package refuses to join into a path.

        Split from scenario_part_batch_ids for the reason
        unsafe_contradiction_part_names is split from subject_part_ids: an
        id-listing accessor that raised made the failure surface at a call site
        with no way to report it, and these belong in a finding instead.
        """
        return sorted(s for s in self._scenario_part_stems(round_n) if not is_safe_segment(s))

    @property
    def score_parts_dir(self) -> Path:
        return self.root / "03-score"

    def score_part(self, round_n: int) -> Path:
        if round_n < 1:
            raise ValueError(f"score round must be >= 1, got {round_n}")
        return self.score_parts_dir / f"round-{round_n}.json"

    def score_part_rounds(self) -> list[int]:
        """Every round number that has a score part, ascending.

        Sorted numerically for the reason scenario_part_rounds is, and a file
        whose stem is not _ROUND_PART is ignored rather than raising: this is
        the accessor the seal iterates, and a stray file in the directory must
        not be able to stop a round from being assembled.
        """
        rounds: list[int] = []
        for path in list_json(self.score_parts_dir):
            match = _ROUND_PART.fullmatch(path.stem)
            if match:
                rounds.append(int(match.group(1)))
        return sorted(rounds)

    @property
    def coverage_dir(self) -> Path:
        return self.root / "03-coverage"

    @property
    def coverage_latest(self) -> Path:
        return self.coverage_dir / "latest.json"

    @property
    def instances_dir(self) -> Path:
        return self.root / "04-instances"

    @property
    def verdicts_dir(self) -> Path:
        return self.root / "05-verdicts"

    @property
    def calibration_dir(self) -> Path:
        """A run's calibration verdicts, one per artifact instance.

        In the 05 band, beside 05-verdicts/: calibrate checks the instances that
        challenge judges.
        """
        return self.root / "05-calibration"

    @property
    def suite_dir(self) -> Path:
        return self.root / "06-suite"

    @property
    def dataset_dir(self) -> Path:
        """The agent-eval-harness dataset that emit writes for artifact scenarios.

        In the 06 band, beside 06-suite/, which holds the Harbor tasks: the two
        folders are emit's two output formats.
        """
        return self.root / "06-dataset"

    @property
    def dataset_cases_dir(self) -> Path:
        """The folder the harness reads as its dataset, one case folder per scenario."""
        return self.dataset_dir / "cases"

    @property
    def dataset_judge_dir(self) -> Path:
        """The judge the harness runs, with the pack files it reads."""
        return self.dataset_dir / "judge"

    @property
    def dataset_index(self) -> Path:
        return self.dataset_dir / "index.json"

    @property
    def dataset_groups(self) -> Path:
        return self.dataset_dir / "groups.json"

    @property
    def report(self) -> Path:
        return self.root / "07-report.json"

    @property
    def replay_report(self) -> Path:
        """Smoke's replay of each calibration probe through the shipped judge.

        In the 07 band, beside 07-report.json, smoke's report on the Harbor tasks.
        """
        return self.root / "07-replay.json"

    @property
    def trials_dir(self) -> Path:
        """The trials smoke imported from harness run folders, one folder per trial id.

        In the 07 band, beside 07-replay.json: smoke imports them and scores them.
        A trial id is the name of the harness run folder it came from.
        """
        return self.root / "07-trials"

    @property
    def trials_report(self) -> Path:
        """Smoke's scores of the stored trials, task by task."""
        return self.root / "07-trials.json"

    @property
    def failures(self) -> Path:
        """The failure list: 07-trials.json's causes, task by task, for a human to read."""
        return self.root / "07-failures.md"

    @property
    def rulings(self) -> Path:
        """A human's rulings on the causes in 07-trials.json, kept in the order they were made."""
        return self.root / "07-rulings.json"

    @property
    def fixes_dir(self) -> Path:
        """The one fix of each task ruled a task defect at gate 4, one folder per scenario.

        In the 07 band, beside 07-rulings.json: a fix answers the task_defect
        rulings of its task. `rubrica fix-start` writes a folder, and `rubrica
        fix-check` records its check in it (fixes.py).
        """
        return self.root / "07-fixes"

    def fix_dir(self, scenario_id: str) -> Path:
        """One task's fix: its record and the copy of the instance before it."""
        return self.fixes_dir / safe_segment(scenario_id)

    def fix(self, scenario_id: str) -> Path:
        """The fix's record (schema/fix-0.1.json)."""
        return self.fix_dir(scenario_id) / "fix.json"

    def fix_before(self, scenario_id: str) -> Path:
        """Byte copies of the instance's files and its challenge verdict before the fix."""
        return self.fix_dir(scenario_id) / "before"

    @property
    def decisions(self) -> Path:
        return self.root / "decisions.md"

    @property
    def waivers(self) -> Path:
        """A human's waivers for this run, or an absent file when there are none.

        Beside `manifest.json` and `decisions.md` rather than under a stage's
        numbered directory, because no stage writes it: it records a person's
        ruling about a finding, and the numbering belongs to the stages.
        """
        return self.root / "waivers.json"

    @property
    def superseded_dir(self) -> Path:
        """Where `scripts/dispatch-stage.sh` moves a member's earlier output aside.

        A re-dispatched `challenge` or `instantiate` member used to find its own
        earlier output sitting at the path it was about to write. Reading it would
        anchor the new judgment on the old one, and no such member's `reads` names
        it; a re-challenge that found its stale verdict declined to re-judge (see
        "A re-challenge is indistinguishable from a first challenge" in
        docs/design/limitations.md). So the dispatcher -- code, not a prompt --
        moves that output here before the member starts.

        Written by the dispatcher alone and read by nothing in the pipeline: no
        skill's `reads` names it, no `refs` checker and not `emit` looks inside it,
        and the dispatcher denies it to the stage. It is kept as a record of what
        the earlier dispatch wrote. Unnumbered for the reason `measurement_dir` is:
        it is not a stage's artifact.
        """
        return self.root / "superseded"

    def superseded(self, stage: str, slice_id: str) -> Path:
        """One member's superseded outputs, as numbered attempt folders beneath.

        Keyed by stage and slice id so two members never share a folder; the
        dispatcher adds a `1/`, `2/`, ... child per re-dispatch, so two
        re-dispatches of the same member never overwrite each other.
        """
        return self.superseded_dir / safe_segment(stage) / safe_segment(slice_id)

    # -- per-id artifacts ------------------------------------------------
    def input_file(self, stored_as: str) -> Path:
        """The registered copy of one input artifact, by its manifest name.

        `stored_as` comes from manifest.inputs[].stored_as, which intake writes.
        That is what makes the manifest self-describing: a reader re-verifying a
        digest does not have to re-derive intake's naming rule, and there is only
        one definition of that rule to keep correct.
        """
        return self.inputs_dir / safe_segment(stored_as)

    def claims(self, artifact_id: str) -> Path:
        return self.claims_dir / f"{safe_segment(artifact_id)}.json"

    def contradiction_part(self, subject_id: str) -> Path:
        return self.contradictions_dir / f"{safe_segment(subject_id)}.json"

    def _contradiction_part_stems(self) -> list[str]:
        """Every contradictions part filename on disk, without its suffix, sorted.

        The shared half of the two listings below, the way _instance_dir_names is
        for scenario_ids_with_instances and unsafe_instance_dir_names: one read of
        the directory, partitioned twice, so the two can never disagree about what
        is there.
        """
        return [path.stem for path in list_json(self.contradictions_dir)]

    def subject_part_ids(self) -> list[str]:
        """Subject ids that have a contradictions part on disk, from the filenames.

        Derived from the directory rather than from 01-subjects.json on purpose:
        this is what the fan-out actually produced, and comparing it against the
        cover is exactly the check refs.check_contradiction_parts performs. A
        helper that read the cover instead could never report a part nobody
        asked for.

        Names that are not safe path segments are excluded and surfaced by
        unsafe_contradiction_part_names() instead, for the reason
        scenario_ids_with_instances records further down this file -- an incident,
        not a precaution: every caller joins these back onto a path, here through
        contradiction_part(), and returning an unsafe one made the later call
        raise UnsafeSegment, which cli.py mapped to exit 2, so one badly-named
        entry both misreported a repairable stage defect as a misconfigured
        harness and discarded every other finding in the run. A fan-out member
        told to write `01-contradictions/<subject_id>.json` can emit
        `01-contradictions/subject 1.json`, and this listing is what
        refs.check_contradiction_parts consumes.
        """
        return [name for name in self._contradiction_part_stems() if is_safe_segment(name)]

    def unsafe_contradiction_part_names(self) -> list[str]:
        """Contradictions part names that are not safe path segments, sorted.

        What unsafe_instance_dir_names is to the instances directory:
        refs.check_contradiction_parts turns each into an ordinary finding, so a
        pass that wrote a badly-named part is reported at exit 1 alongside
        everything else rather than being silently dropped by the listing above.
        """
        return [name for name in self._contradiction_part_stems() if not is_safe_segment(name)]

    def slice_shard(self, slice_id: str) -> Path:
        return self.slices_dir / f"{safe_segment(slice_id)}.json"

    def disposition_part(self, slice_id: str) -> Path:
        return self.dispositions_dir / f"{safe_segment(slice_id)}.json"

    def coverage_round(self, round_n: int) -> Path:
        if round_n < 1:
            raise ValueError(f"coverage round must be >= 1, got {round_n}")
        return self.coverage_dir / f"round-{round_n}.json"

    def instance_dir(self, scenario_id: str) -> Path:
        return self.instances_dir / safe_segment(scenario_id)

    def seed(self, scenario_id: str) -> Path:
        return self.instance_dir(scenario_id) / "seed.json"

    def expected(self, scenario_id: str) -> Path:
        return self.instance_dir(scenario_id) / "expected.json"

    # An artifact scenario's instance holds these three beside seed.json, and no
    # expected.json: the task the artifact verifier scores, and two reference
    # record graphs that the task must score 1.0. Named as calibrate.TASK_FILES
    # names them, so an instance directory is a task directory calibrate reads.
    def artifact_task(self, scenario_id: str) -> Path:
        return self.instance_dir(scenario_id) / "task.json"

    def reference_a(self, scenario_id: str) -> Path:
        return self.instance_dir(scenario_id) / "reference_a.json"

    def reference_b(self, scenario_id: str) -> Path:
        return self.instance_dir(scenario_id) / "reference_b.json"

    def rationale(self, scenario_id: str) -> Path:
        return self.instance_dir(scenario_id) / "rationale.md"

    def verdict(self, scenario_id: str) -> Path:
        return self.verdicts_dir / f"{safe_segment(scenario_id)}.json"

    def calibration(self, scenario_id: str) -> Path:
        """One artifact instance's calibration verdict (schema/calibration-0.1.json)."""
        return self.calibration_dir / f"{safe_segment(scenario_id)}.json"

    def task_dir(self, scenario_id: str) -> Path:
        return self.suite_dir / safe_segment(scenario_id)

    def dataset_case(self, scenario_id: str) -> Path:
        return self.dataset_cases_dir / safe_segment(scenario_id)

    def trial_dir(self, trial_id: str, scenario_id: str) -> Path:
        """One imported trial: the run of one dataset case in one harness run folder."""
        return self.trials_dir / safe_segment(trial_id) / safe_segment(scenario_id)

    def trial(self, trial_id: str, scenario_id: str) -> Path:
        """The trial's record (schema/trial-0.1.json)."""
        return self.trial_dir(trial_id, scenario_id) / "trial.json"

    def trial_files(self, trial_id: str, scenario_id: str) -> Path:
        """The files the judge is given for the trial, at their paths in the harness case folder."""
        return self.trial_dir(trial_id, scenario_id) / "files"

    @property
    def measurement_dir(self) -> Path:
        """Outputs of the measurement tools, which are not pipeline stages.

        Kept out of the numbered prefixes on purpose: those are the stage
        contract, and STAGES/STAGE_ARTIFACTS must not grow an entry for a tool
        that no orchestrator dispatches.
        """
        return self.root / "measurement"

    @property
    def recall(self) -> Path:
        return self.measurement_dir / "recall.json"

    @property
    def recall_md(self) -> Path:
        """The human-facing rendering of recall.json.

        Here rather than joined inline by recall.compare_run: this module is the
        single source of truth for artifact paths, and its sibling recall.json
        was already a property, so the one file the tool writes outside this
        module was the one nothing else could find by name.
        """
        return self.measurement_dir / "recall.md"

    @property
    def review_dir(self) -> Path:
        return self.measurement_dir / "review"

    @property
    def review_packet(self) -> Path:
        return self.review_dir / "packet.md"

    @property
    def review_sample(self) -> Path:
        return self.review_dir / "sample.json"

    def smoke_dir(self, role: str, scenario_id: str) -> Path:
        """Where one (role, task) execution's logs go.

        The `agent/` and `verifier/` children below this mirror Harbor's
        /logs/agent and /logs/verifier, so the verifier is handed the same paths
        it is handed in the container.
        """
        return self.measurement_dir / "smoke" / safe_segment(role) / safe_segment(scenario_id)

    # -- listings --------------------------------------------------------
    def _instance_dir_names(self) -> list[str]:
        try:
            return sorted(p.name for p in list_dir(self.instances_dir) if p.is_dir())
        except OSError as exc:
            # list_dir already converts the failure of listing the directory
            # itself. This catch is for the narrower shape: a directory that can
            # be listed but not stat'ed through (mode 0o444), where iterdir
            # succeeds and `p.is_dir()` on a *child* is what raises.
            raise UsageError(f"cannot read run directory: {self.instances_dir} ({exc})") from exc

    def scenario_ids_with_instances(self) -> list[str]:
        """Scenario ids that have an instance directory, sorted.

        Stage 5 and stage 6 iterate over this rather than re-reading
        02-scenarios.json, so a scenario rejected after instantiation is
        still visible to them and can be reported rather than vanishing.

        Names that are not safe path segments are excluded and surfaced by
        unsafe_instance_dir_names() instead. Returning them raw made every
        later seed()/expected() call raise UnsafeSegment, which cli.py mapped
        to exit 2 -- so one badly-named directory both misreported a
        repairable stage defect as a misconfigured harness and discarded every
        other finding in the run.
        """
        return [name for name in self._instance_dir_names() if is_safe_segment(name)]

    def scenario_ids_with_tasks(self) -> list[str]:
        """Scenario ids that have an emitted task directory, sorted.

        Names that are not safe path segments are excluded, for the same reason
        scenario_ids_with_instances excludes them: returning one makes every
        later task_dir() call raise UnsafeSegment, and UnsafeSegment is not in
        cli.py's narrow catch tuple, so it reaches the catch-all and becomes a
        single `[internal]` finding at exit 1 -- one badly-named directory
        discarding every other finding the run would have reported.
        Unlike the instances directory this one is written only by emit, which
        derives every name from an id safe_segment already vetted -- so an
        unsafe name here means someone edited the run directory by hand, and
        skipping it is the honest response.
        """
        return self._safe_dir_names(self.suite_dir)

    def scenario_ids_with_cases(self) -> list[str]:
        """Scenario ids that have an emitted dataset case folder, sorted.

        The same listing as scenario_ids_with_tasks, over 06-dataset/cases/. Emit
        alone writes that folder too, so an unsafe name is skipped for the same
        reason.
        """
        return self._safe_dir_names(self.dataset_cases_dir)

    def stored_trials(self) -> list[tuple[str, str]]:
        """Every (trial id, scenario id) under 07-trials/ that has a trial.json, sorted.

        The import writes a trial's trial.json last, so a folder without one is
        not a trial. Names that are not safe path segments are skipped, for
        scenario_ids_with_tasks' reason, and with them the import's staging
        folders, whose names start with a dot.
        """
        stored: list[tuple[str, str]] = []
        for trial_id in self._safe_dir_names(self.trials_dir):
            folder = self.trials_dir / trial_id
            for scenario_id in self._safe_dir_names(folder):
                try:
                    if self.trial(trial_id, scenario_id).is_file():
                        stored.append((trial_id, scenario_id))
                except OSError as exc:
                    # The narrow shape _safe_dir_names catches, one level down.
                    raise UsageError(f"cannot read run directory: {folder} ({exc})") from exc
        return stored

    def _safe_dir_names(self, directory: Path) -> list[str]:
        """The names of the folders in `directory` that are safe path segments, sorted."""
        try:
            return sorted(
                p.name for p in list_dir(directory) if p.is_dir() and is_safe_segment(p.name)
            )
        except OSError as exc:
            # Same narrow shape _instance_dir_names catches: a listable but not
            # traversable directory, where `p.is_dir()` on a child is the raise.
            raise UsageError(f"cannot read run directory: {directory} ({exc})") from exc

    def slice_ids_with_parts(self) -> list[str]:
        """Slice ids that have a written disposition part on disk, sorted.

        Mirrors scenario_ids_with_tasks's shape but over files rather than
        directories: list_json already converts an unreadable dispositions_dir
        into a UsageError (both the EACCES-at-listing and the
        not-stat-able-child shapes), so this only has to filter, not re-guard
        the listing. Names that are not safe path segments are excluded rather
        than returned, since returning one would make the next
        disposition_part() call raise UnsafeSegment at a call site that cannot
        report it usefully.
        """
        return sorted(p.stem for p in list_json(self.dispositions_dir) if is_safe_segment(p.stem))

    def unsafe_instance_dir_names(self) -> list[str]:
        """Instance directory names that are not safe path segments, sorted.

        refs.check_instances turns each into an ordinary finding, so a stage
        that wrote a badly-named directory is reported at exit 1 alongside
        everything else rather than aborting the run.
        """
        return [name for name in self._instance_dir_names() if not is_safe_segment(name)]
