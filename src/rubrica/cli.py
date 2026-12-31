"""Command-line surface for the deterministic pipeline components.

Exit codes are part of the contract the orchestrator skill branches on:

    0  clean
    1  findings, printed one per line on stdout
    2  usage error, or a run directory that could not be read

The distinction between 1 and 2 matters. A 1 means the stage produced a bad
artifact and is worth one repair attempt; a 2 means the harness itself is
misconfigured and repeating the stage cannot help.

Two failure modes of that contract are closed here.

**A stage defect must never surface as 2.** The catch below is deliberately
narrow. It used to include a bare `ValueError`, which existed for intake's own
argument checks but swallowed every `ValueError` raised anywhere downstream --
a coverage document with `pct: "half"` was reported as a misconfigured harness
when it is a repairable score-stage defect, and `UnsafeSegment` (a `ValueError`
subclass) could become a 2 from any call site that had not been individually
hardened. intake raises `UsageError` for its own usage problems instead, and
that named subclass -- not `ValueError` -- is what the catch names.

**And the mirror of it: a filesystem problem must never surface as 1.** The
same catch names `OSError`, not just its `FileNotFoundError` subclass. A run
directory that cannot be *read* is the harness pointed at something it cannot
work with, exactly like one that does not exist; reporting it as a stage defect
sent the orchestrator to spend its one repair attempt re-running a stage whose
output was fine. Malformed content still reaches the handler at the bottom and
still exits 1: content errors are `ArtifactError`, `KeyError`, `UnsafeSegment`,
never `OSError`.

**A 1 must never mean "no information".** An unexpected exception from a
checking layer is a layer-1 precondition violation (refs.py and emit_harbor.py both
document it): a malformed artifact indexed directly. That is a repairable stage
defect, so it exits 1 -- but an exception printed nowhere left stdout empty, and
an orchestrator branching on 1 then retried blind with no findings to act on. It
is turned into a finding-shaped line instead. The traceback goes to stderr,
where a human can read it and a machine parsing stdout is unaffected.

**Both invariants also have to hold before any subcommand runs.** Building the
parser is not free: `record-stage`'s `--effort` choices are read out of the
active manifest schema so the CLI cannot accept an effort the schema rejects.
That read happens for *every* invocation, `intake` included, and it happens
before argv has even been parsed -- so a typo'd `RUBRICA_SCHEMA_DIR`, a
non-editable install missing its package data, or a schema edit that moves
`properties.stages.additionalProperties.properties.effort.enum` used to let an
`ArtifactError` or a `KeyError` escape `main` entirely: exit 1, empty stdout,
and `main` not returning an int at all. Nothing about parser construction reads
a run artifact, so no failure of it can be a stage defect: it is exit 2 on the
same stderr channel as every other usage error.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import stat
import sys
import traceback
from pathlib import Path

from rubrica import (
    brief,
    fixes,
    harness_runs,
    interfaces,
    reconcile,
    refs,
    repack,
    replay,
    rounds,
    rulings,
    seal,
    skills,
    slices,
    summary,
    survey,
    target_brief,
    triage,
    trials,
    waivers,
)
from rubrica.artifacts import ArtifactError, read_json, read_json_or_none, write_json
from rubrica.calibrate import OUTCOME_CLASSES, REFERENCES, TASK_FILES, calibrate, read_task
from rubrica.calibrate_stage import calibrate_run
from rubrica.dedupe import candidate_pairs
from rubrica.emit_aeh import FORMATS, carried_by, emit_dataset, not_carried_notes
from rubrica.emit_harbor import emit_run
from rubrica.errors import UsageError
from rubrica.findings import Finding, format_findings
from rubrica.intake import admit_from_triage, intake
from rubrica.manifest import decide, is_encodable, record_stage, set_limit
from rubrica.pack import load_pack
from rubrica.paths import STAGES, RunPaths
from rubrica.profile import judge_dir, write_profile
from rubrica.recall import compare_run, render
from rubrica.review import DEFAULT_SAMPLE_SIZE, sample_run
from rubrica.smoke import load_agents, preflight, smoke_run
from rubrica.stability import diff_runs
from rubrica.utilisation import claim_utilisation
from rubrica.validate import (
    UnknownStage,
    catalogue_candidate_kinds,
    manifest_stage_efforts,
    phase_number_minimum,
    validate_stage,
)

CLEAN, FINDINGS, USAGE = 0, 1, 2

# Every `rubrica` subcommand, as (name, help). The one declared source both
# _build_parser and subcommand_names() read: _build_parser iterates this to
# create each subparser (then adds that subcommand's own arguments to the
# result), and subcommand_names() just reads off the names. A hand-kept
# second list here is exactly how skills.check_contract's validation of a
# SKILL.md's `invokes` list against the real CLI would go stale the first
# time a subcommand was added.
SUBCOMMANDS: tuple[tuple[str, str], ...] = (
    ("survey", "inventory a corpus into a catalogue of candidates and mint a run"),
    ("intake", "register inputs and mint a run"),
    ("adopt-projection", "admit a manufactured projection into the catalogue, structurally"),
    ("triage-slices", "partition a catalogue into byte-bounded slices a dispatch can read"),
    ("triage-seal", "assemble the triage record from the staged parts"),
    ("validate", "schema-validate one stage's output"),
    ("check-refs", "cross-artifact and reachability checks"),
    ("reconcile-seal", "assemble the reconcile partials into one world model"),
    (
        "synthesise-interfaces",
        "derive one OpenAPI document per service from the services part",
    ),
    ("propose-batches", "partition a round's closable holes into byte-bounded batches"),
    ("propose-seal", "assemble the propose parts and score rulings into the scenario list"),
    ("score-seal", "compute the coverage matrices and compose the round's report"),
    ("dedupe-candidates", "propose candidate duplicate scenario pairs as JSON"),
    (
        "calibrate",
        "hold artifact tasks' references and probes to the mechanical gate: every artifact "
        "instance of a run, or one task directory",
    ),
    (
        "emit",
        "compile accepted instances into Harbor packages or an agent-eval-harness dataset",
    ),
    (
        "aeh-profile",
        "write the agent-eval-harness profile that runs a run's dataset with the Rubrica judge",
    ),
    (
        "smoke",
        "run the emitted suite against the agent roster, replay the dataset's probes "
        "through its judge, and score the harness trials of the dataset",
    ),
    ("compare-gold", "recall and novelty against the authored bench tasks"),
    ("diff-runs", "per-stage stability across two runs"),
    ("sample-for-review", "write a stratified review packet for the emitted suite"),
    ("check-skills", "check every skill's contract against the code it names"),
    ("record-stage", "record a stage's model, effort, and skill hash in the manifest"),
    ("decide", "append one orchestrator decision to the run's decisions.md"),
    ("waive", "record a human's waiver of one finding whose remedy lives elsewhere"),
    ("rule", "record a human's ruling on one cause of a failed trial, for gate 4"),
    (
        "fix-start",
        "start the one fix of a task ruled a task defect at gate 4, with a copy of its instance",
    ),
    (
        "fix-check",
        "check a task's one fix against the copy fix-start made: the seed as it was, only the "
        "named assertions changed",
    ),
    ("claim-utilisation", "per-artifact share of claims the world model cites"),
    ("gate-brief", "compose the existing reports into the human surface at one gate"),
    ("run-summary", "render one run as a single self-contained HTML page"),
    ("target-brief", "render one run's description of the target for its owners"),
    ("set-limit", "change a manifest limit, with the reason recorded in decisions.md"),
    ("repack", "replace a run's target pack, with the reason recorded in decisions.md"),
)


def _round_number(raw: str) -> int:
    """`--round`'s argparse type: a round is numbered from 1, and 0 is a usage error.

    Checked here rather than left to `RunPaths.batches`/`score_part`, which raise a
    bare `ValueError` for the same input. That `ValueError` is neither `UsageError`
    nor `ArtifactError`, so it falls through to main()'s catch-all and becomes an
    exit-1 `[internal]` finding -- a fabricated stage defect against a run that is
    fine, and the orchestrator spends its one repair attempt re-dispatching a
    prompt whose output was never read. A round number arrives from argv, so a bad
    one is a *usage* error: exit 2.

    The check is duplicated rather than moved, deliberately. RunPaths' bare
    `ValueError` matches its pre-existing `coverage_round`, and one round accessor
    raising a different class from the rest of them would be a worse defect than
    the same rule being stated in two layers -- the outer one for argv, the inner
    one for every caller that is not the CLI.

    argparse turns an ArgumentTypeError into its own usage error, which main()'s
    SystemExit handler already maps to exit 2 with the message on stderr, so this
    needs no branch of its own below.
    """
    try:
        value = int(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"a round number must be an integer, got {raw!r}"
        ) from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"rounds are numbered from 1, got {value}")
    return value


def _denominator_version(raw: str) -> int:
    """`--denominator-version`'s argparse type: versions are numbered from 1.

    The world-model schema says `denominator.version` has `minimum: 1`, and the
    seal writes the number straight in. Left as a bare `int`, a 0 or a -3 sealed,
    exited 0, and wrote a world model the next `validate` rejected with exit 1 --
    a usage slip dressed as a stage defect, which costs the orchestrator its one
    repair attempt on a stage whose output was never the problem. A bad number
    arrives from argv, so it is a *usage* error: exit 2, before anything is
    written. `reconcile.seal` repeats the check for callers that are not the CLI,
    on `_round_number`'s two-layer argument.
    """
    try:
        value = int(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"--denominator-version must be an integer, got {raw!r}"
        ) from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"--denominator-version is numbered from 1, got {value}")
    return value


def _phase_number_type(minimum: int):
    """An argparse `type` accepting only a whole number >= `minimum`.

    Raising ArgumentTypeError is what makes argparse print a usage error and
    raise SystemExit(2), which main() turns into USAGE before anything is written.
    """

    def parse(text: str) -> int:
        try:
            number = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
        if number < minimum:
            raise argparse.ArgumentTypeError(
                f"must be {minimum} or more (the triage schema's phase minimum), got {number}"
            )
        return number

    return parse


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rubrica", description=__doc__)
    subparsers = parser.add_subparsers(dest="command")
    # One add_parser call per declared name, so SUBCOMMANDS is the roster and
    # this loop cannot omit or misspell one. Each subcommand's own arguments
    # are added below, keyed off the same dict, because they differ too much
    # (required vs. optional, choices, types) to fold into the tuple itself.
    parsers = {name: subparsers.add_parser(name, help=help_) for name, help_ in SUBCOMMANDS}

    p_survey = parsers["survey"]
    p_survey.add_argument(
        "--corpus",
        action="append",
        required=True,
        metavar="PATH",
        help="a folder to walk, or a single file to catalogue as named (repeatable)",
    )
    p_survey.add_argument("--runs-dir", required=True)
    p_survey.add_argument("--target-name", required=True)
    p_survey.add_argument("--target-interface", required=True)
    p_survey.add_argument("--objective", required=True, choices=["breadth", "depth"])
    p_survey.add_argument("--objective-note", default=None)
    p_survey.add_argument("--scope-note", default=None)
    p_survey.add_argument("--exclude", action="append", default=[], metavar="GLOB")
    p_survey.add_argument("--max-rounds", type=int, default=2)
    p_survey.add_argument("--max-scenarios", type=int, default=128)
    p_survey.add_argument("--max-candidates", type=int, default=survey.DEFAULT_MAX_CANDIDATES)
    p_survey.add_argument(
        "--max-catalogue-bytes", type=int, default=survey.DEFAULT_MAX_CATALOGUE_BYTES
    )

    p_intake = parsers["intake"]
    # --input (register the files named on argv, minting a fresh manifest from
    # argv) and --run (admit whatever the triage record at an existing survey
    # run already ruled on, minting the manifest from the catalogue instead)
    # are two different ways to reach the same artifact, never both at once.
    p_intake_mode = p_intake.add_mutually_exclusive_group(required=True)
    p_intake_mode.add_argument("--input", action="append", metavar="PATH")
    p_intake_mode.add_argument("--run", metavar="PATH")
    # On both paths, unlike the five below: survey takes no pack, so admission
    # is where a triage run gets one, and no catalogue field stands in for it.
    p_intake.add_argument(
        "--pack", metavar="DIR", help="a target pack to copy into the run as 00-pack/"
    )
    # These five belong to --input only -- --run's equivalents live in the
    # catalogue that survey already wrote, and mixing the two is the shape
    # that produced findings against an unfixable artifact (manifest.json,
    # which no skill wrote and no repair prompt can fix). argparse cannot make
    # a flag conditionally required on which member of a mutually exclusive
    # group was chosen, so none of the five below carry required=True; main()
    # checks both directions explicitly once args.run is known.
    p_input_group = p_intake.add_argument_group("intake --input")
    p_input_group.add_argument("--runs-dir")
    p_input_group.add_argument("--target-name")
    p_input_group.add_argument("--target-interface")
    # A ceiling, not an estimate of the right suite size: the point past which
    # no human reviews the output (128 Harbor packages) and a run costs on the
    # order of $200 at the development run's ~$1.66/scenario across instantiate and
    # challenge. It was 8, which made refs.check_scenarios' guard bind in normal
    # operation and forced a hand-raise on the first real target.
    #
    # default=None rather than 2/128 here: main() needs to tell "the flag was
    # not on argv" apart from "the flag was given its old default value" so it
    # can refuse either one alongside --run, and only substitutes the 2/128
    # default itself, on the --input path, once that distinction is no longer
    # needed.
    p_input_group.add_argument("--max-rounds", type=int, default=None)
    p_input_group.add_argument("--max-scenarios", type=int, default=None)

    p_adopt = parsers["adopt-projection"]
    p_adopt.add_argument("--run", required=True)
    p_adopt.add_argument("--projection", required=True, metavar="ID")
    p_adopt.add_argument("--file", required=True, metavar="PATH")
    p_adopt.add_argument("--check-only", action="store_true")

    p_slices = parsers["triage-slices"]
    p_slices.add_argument("--run", required=True)
    # Declared here rather than on `intake`, where the design that motivated this
    # first put it: paths.STAGES puts triage-slices at index 1 and intake at index
    # 6, so manifest.json does not exist yet and a consumer cannot read a file five
    # stages downstream. This is the first stage that needs the declaration, and
    # putting it here also means there is exactly one declaration site to disagree
    # with itself -- the block is carried verbatim from the plan through
    # 00-triage.json and manifest.json to the world model.
    #
    # Re-running this command with a different --defer-kind is how a human at gate
    # 0 reverses the decision, which is affordable precisely because triage-slices
    # is code.
    # A whole number at or above the schema's own minimum, refused by argparse so
    # a typo is exit 2: a bare `type=int` let `--phase 0` exit 0 and write a
    # 00-slices.json its own schema rejects, surfacing one stage later as an
    # exit-1 finding no re-dispatch can repair. The bound is read from
    # triage-0.1.json's `$defs/phase`, the --defer-kind choices' precedent.
    p_slices.add_argument(
        "--phase", type=_phase_number_type(phase_number_minimum()), default=None, metavar="N"
    )
    # choices from the schema, not a literal: a --defer-kind naming a kind no
    # candidate can carry would defer nothing and still report a phase, so the run
    # would cost full price and claim a saving.
    p_slices.add_argument(
        "--defer-kind",
        action="append",
        default=[],
        metavar="KIND",
        choices=list(catalogue_candidate_kinds()),
    )

    p_triage_seal = parsers["triage-seal"]
    p_triage_seal.add_argument("--run", required=True)

    p_validate = parsers["validate"]
    p_validate.add_argument("--run", required=True)
    p_validate.add_argument("--stage", required=True, choices=list(STAGES))
    # The ids of a score re-dispatch's rejection notice, as RUBRICA_REJECT gave
    # them. Valid with --stage score only, which validate_stage checks.
    p_validate.add_argument(
        "--rejected",
        nargs="+",
        default=None,
        metavar="SID",
        help="with --stage score, after a re-dispatch with a rejection notice: the ids the "
        "notice names. The newest score part must rule each of them rejected, and keep the "
        "judgment that 02-scenarios.json holds for every other scenario but a duplicate of "
        "one it names",
    )

    p_refs = parsers["check-refs"]
    p_refs.add_argument("--run", required=True)

    p_dedupe = parsers["dedupe-candidates"]
    p_dedupe.add_argument("--run", required=True)

    p_emit = parsers["emit"]
    p_emit.add_argument("--run", required=True)
    # One format per call, so each writes one folder and neither touches the
    # other's: harbor, the default, writes the tool scenarios into 06-suite/, and
    # aeh the artifact scenarios into 06-dataset/. A run with both is emitted
    # once in each.
    p_emit.add_argument(
        "--format",
        choices=list(FORMATS),
        default=FORMATS[0],
        help="harbor: a Harbor package per tool scenario, in 06-suite/ (the default); aeh: an "
        "agent-eval-harness case per artifact scenario, in 06-dataset/",
    )

    # All three required: the profile is written for one run's dataset, over one
    # base eval config, to one file the caller names. Nothing is defaulted, since
    # the profile never goes in the run folder and the base is the target's.
    p_profile = parsers["aeh-profile"]
    p_profile.add_argument("--run", required=True)
    p_profile.add_argument(
        "--base",
        required=True,
        metavar="EVAL_YAML",
        help="the target's own eval config, which the profile extends",
    )
    p_profile.add_argument(
        "--out",
        required=True,
        metavar="FILE",
        help="where to write the profile: in an existing folder outside the run",
    )

    # Two modes. --run is the stage: every active artifact instance of a run,
    # with the run's pack and each scenario's own outcome class. --pack and
    # --task-dir name one task directory, where a caller put its four files. No
    # flag is required or defaulted here, so _calibrate can tell which were given:
    # it refuses a mix of the two modes, and a call that names neither.
    p_calibrate = parsers["calibrate"]
    p_calibrate.add_argument(
        "--run",
        default=None,
        metavar="RUN",
        help="calibrate every active artifact instance of this run, and write "
        "05-calibration/<scenario-id>.json for each; it cannot be combined with the flags below",
    )
    p_calibrate.add_argument(
        "--pack", default=None, metavar="DIR", help="the target pack's directory (with --task-dir)"
    )
    p_calibrate.add_argument(
        "--task-dir",
        default=None,
        metavar="DIR",
        help="the directory holding task.json, seed.json, reference_a.json and reference_b.json",
    )
    # calibrate.OUTCOME_CLASSES, not a literal. calibrate() takes any string, so a
    # typo there would run echo on an exempt task and write a verdict that its own
    # schema refuses. Here it is a usage error, exit 2, before any file is read.
    # No default, so a --outcome-class given with --run is refused; --task-dir mode
    # takes "success" when it is not given.
    p_calibrate.add_argument("--outcome-class", choices=list(OUTCOME_CLASSES), default=None)
    p_calibrate.add_argument(
        "--out",
        default=None,
        metavar="FILE",
        help="where to write the verdict (default: <task-dir>/calibration.json); it must not "
        "be in the --pack directory, and an existing one must be a regular file, not a symlink",
    )

    p_reconcile_seal = parsers["reconcile-seal"]
    p_reconcile_seal.add_argument("--run", required=True)
    # Passed rather than inferred: an amendment to the frozen goal list costs an
    # explicit orchestrator decision, and a seal that incremented a version it
    # found on disk would let the denominator move without one on the record.
    p_reconcile_seal.add_argument("--denominator-version", type=_denominator_version, default=1)

    # No argument but --run: the documents are a pure function of 01-services.json
    # and the claims it cites, so there is nothing for a caller to choose. Nothing
    # to select either -- synthesis owns 01-interfaces/ whole, and a --service flag
    # would let a human at gate 1 re-derive one document and leave a sibling stale.
    p_synthesise = parsers["synthesise-interfaces"]
    p_synthesise.add_argument("--run", required=True)

    p_batches = parsers["propose-batches"]
    p_batches.add_argument("--run", required=True)
    # Passed rather than inferred, on reconcile-seal's --denominator-version
    # reasoning just above: a command that incremented a round it found on disk
    # would let the loop advance without a decision on the record, and
    # decisions.md is where a round is accounted for. _round_number rather than
    # int, so a round below 1 is exit 2 here instead of an exit-1 [internal]
    # finding out of RunPaths' bare ValueError.
    p_batches.add_argument("--round", type=_round_number, required=True)

    p_propose_seal = parsers["propose-seal"]
    # No --round: the seal is a pure function of every part in every round, so
    # there is no round for a caller to name. That is what lets it run twice per
    # round -- after propose and again after score -- with no way for the second
    # run to disagree with the first.
    p_propose_seal.add_argument("--run", required=True)

    p_score_seal = parsers["score-seal"]
    p_score_seal.add_argument("--run", required=True)
    p_score_seal.add_argument("--round", type=_round_number, required=True)

    # --agents runs the Harbor packages in 06-suite/, so it is needed only when
    # there are some and 06-dataset/ has no case: the replay and the trials run
    # no agent. _smoke refuses a run with packages, no case and no --agents,
    # which argparse cannot know of. --runs imports harness run folders, so it
    # needs the cases of 06-dataset/, which _smoke checks too.
    p_smoke = parsers["smoke"]
    p_smoke.add_argument("--run", required=True)
    p_smoke.add_argument(
        "--agents",
        default=None,
        metavar="PATH",
        help="the agent roster that runs 06-suite/'s packages; needed when 06-suite/ has any "
        "and 06-dataset/ has no case",
    )
    p_smoke.add_argument(
        "--runs",
        action="append",
        default=None,
        metavar="PATH",
        help="a harness run folder, or a folder of them, to import as trials of 06-dataset/'s "
        "cases; give it again for more",
    )

    p_gold = parsers["compare-gold"]
    p_gold.add_argument("--run", required=True)
    p_gold.add_argument("--gold", required=True, metavar="PATH")

    p_diff = parsers["diff-runs"]
    p_diff.add_argument("--a", required=True)
    p_diff.add_argument("--b", required=True)

    p_review = parsers["sample-for-review"]
    p_review.add_argument("--run", required=True)
    p_review.add_argument("--size", type=int, default=DEFAULT_SAMPLE_SIZE)

    p_skills = parsers["check-skills"]
    p_skills.add_argument("--skills-dir", default=None, metavar="PATH")

    p_record = parsers["record-stage"]
    p_record.add_argument("--run", required=True)
    p_record.add_argument("--stage", required=True, choices=list(STAGES))
    p_record.add_argument("--model", required=True)
    p_record.add_argument("--effort", required=True, choices=list(manifest_stage_efforts()))
    p_record.add_argument("--skill", required=True, metavar="PATH")

    p_decide = parsers["decide"]
    p_decide.add_argument("--run", required=True)
    p_decide.add_argument("--note", required=True)

    p_waive = parsers["waive"]
    p_waive.add_argument("--run", required=True)
    # Both choice lists are read from the registries rather than restated: --check
    # from waivers.WAIVABLE_CHECKS, which is what the handler indexes into
    # refs.WAIVABLE_FINDING_SOURCES with, and --remedy from remedy_choices(), which
    # derives every stage name from paths.STAGES. A second spelling of either set
    # is a thing to forget the day a stage or a waivable check is added.
    p_waive.add_argument("--check", required=True, choices=sorted(waivers.WAIVABLE_CHECKS))
    p_waive.add_argument("--subject", required=True)
    p_waive.add_argument("--remedy", required=True, choices=waivers.remedy_choices())
    p_waive.add_argument("--reason", required=True)

    p_rule = parsers["rule"]
    p_rule.add_argument("--run", required=True)
    p_rule.add_argument("--scenario", required=True, metavar="SID")
    p_rule.add_argument(
        "--cause",
        required=True,
        metavar="ID",
        help="a cause of the task in 07-trials.json: incomplete, validity:<rule> or "
        "assertion:<assertion id>",
    )
    # rulings.RULINGS, not a literal, for the reason --check and --remedy above
    # read theirs from the registry.
    p_rule.add_argument("--ruling", required=True, choices=rulings.RULINGS)
    p_rule.add_argument("--reason", required=True)
    # A flag, not a fourth ruling: the ruling is still task_defect, and record
    # refuses --remove on another (exit 2), after the reason and cause checks.
    p_rule.add_argument(
        "--remove",
        action="store_true",
        help="with --ruling task_defect only: remove the task without a fix",
    )

    p_fix_start = parsers["fix-start"]
    p_fix_start.add_argument("--run", required=True)
    p_fix_start.add_argument("--scenario", required=True, metavar="SID")

    p_fix_check = parsers["fix-check"]
    p_fix_check.add_argument("--run", required=True)
    p_fix_check.add_argument("--scenario", required=True, metavar="SID")

    p_utilisation = parsers["claim-utilisation"]
    p_utilisation.add_argument("--run", required=True)

    p_brief = parsers["gate-brief"]
    p_brief.add_argument("--run", required=True)
    # brief.GATES, not a literal: gate_brief already refuses anything outside it,
    # and a second spelling of the gate set is a thing to forget. Gate 0 was added
    # after the other three, which is the update this would have missed.
    p_brief.add_argument("--gate", required=True, type=int, choices=brief.GATES)

    p_summary = parsers["run-summary"]
    p_summary.add_argument("--run", required=True)
    # Defaulted rather than required: the page's home is the run it describes,
    # and an operator rendering one run after another should not have to name a
    # path each time. -o is for the case where the run directory is read-only.
    p_summary.add_argument(
        "-o",
        "--output",
        default=None,
        metavar="PATH",
        help="where to write the page (default: <run>/run-summary.html)",
    )

    p_target = parsers["target-brief"]
    p_target.add_argument("--run", required=True)
    # Defaulted for run-summary's reason -- the page's home is the run it
    # describes -- and `-o` matters more here than there: this page is the one
    # that gets attached to an email, so writing it somewhere an operator can
    # find is the normal case rather than the read-only-run exception.
    p_target.add_argument(
        "-o",
        "--output",
        default=None,
        metavar="PATH",
        help="where to write the page (default: <run>/target-brief.html)",
    )

    p_set_limit = parsers["set-limit"]
    p_set_limit.add_argument("--run", required=True)
    p_set_limit.add_argument("--max-rounds", type=int, default=None)
    p_set_limit.add_argument("--max-scenarios", type=int, default=None)
    p_set_limit.add_argument("--max-scenario-part-bytes", type=int, default=None)
    p_set_limit.add_argument("--reason", required=True)

    p_repack = parsers["repack"]
    p_repack.add_argument("--run", required=True)
    p_repack.add_argument(
        "--pack",
        required=True,
        metavar="DIR",
        help="the new target pack's directory, which replaces the run's 00-pack/",
    )
    p_repack.add_argument("--reason", required=True)
    return parser


def subcommand_names() -> tuple[str, ...]:
    """Every `rubrica` subcommand, as argparse accepts it.

    skills.check_contract validates each skill's `invokes` list against this,
    so a SKILL.md telling a model to run `rubrica check_refs` fails in CI
    rather than at run time. Reads SUBCOMMANDS -- the same tuple _build_parser
    iterates over -- rather than a second list, so the parser and this check
    cannot disagree.
    """
    return tuple(name for name, _ in SUBCOMMANDS)


def _refuse_blank(flag: str, *values: str | None) -> None:
    """Raise a UsageError if any value given for a path flag is empty or blank.

    Path("") is Path("."), so once a value is converted nothing downstream can
    tell an unset shell variable in a caller's script ($CORPUS, $RUNS, $RUN)
    from a deliberate "." -- and the former silently reads, or writes into,
    whatever folder the caller happened to be in. Whitespace-only is refused
    too: no real path is named "  ", and a value like that is a quoting mistake
    far more often than a folder. None is not blank: an omitted optional flag is
    each caller's own business.
    """
    if any(v is not None and not v.strip() for v in values):
        raise UsageError(f"{flag} must not be empty or blank")


def _run_dir(raw: str, flag: str = "--run") -> RunPaths:
    # A blank --run would resolve to the current folder, which is_dir() accepts:
    # run-summary and target-brief then wrote their HTML pages into it and
    # exited 0, as if the caller's folder were a run.
    _refuse_blank(flag, raw)
    root = Path(raw)
    if not root.is_dir():
        raise FileNotFoundError(f"run directory does not exist: {root}")
    return RunPaths(root)


def _real_run(raw: str, flag: str = "--run", *, world_model_counts: bool = False) -> RunPaths:
    """`_run_dir`, plus proof the folder is a run: it holds manifest.json or
    00-catalogue.json. Every subcommand that reads an existing run resolves --run
    (and diff-runs its --a and --b) through here; only run-summary does not.

    Why every one, not only the two that wrote into a wrong folder: pointed at
    `runs/` (the parent) or an empty folder, check-refs exited 0 with no output --
    the layer-2 gate reporting clean on nothing -- and `validate --stage extract`
    exited 1 blaming the stage, which spends the orchestrator's one repair attempt
    on a stage that was never the problem. No stage re-dispatch produces a run
    folder, so 2 is the honest answer. refs.check_all returning [] on an empty
    folder is deliberate at library level, so the refusal lives here.

    00-catalogue.json counts as well as manifest.json because survey writes it and
    every triage stage, intake --run and the console's gate-0 `decide` run before
    intake mints the manifest. survey and intake --input create a run and take no
    --run, so they never come here. run-summary keeps _run_dir: a page for "not
    even a manifest" is its documented, tested behaviour (test_summary.py's
    almost-empty-run case). is_file, not exists: a directory under either name is
    not a run's artifact. `world_model_counts` is for the loop's three code
    stages (propose-batches, propose-seal, score-seal) alone: 01-world-model.json
    is the one artifact they read, and test_rounds_cli.py drives them over a folder
    holding only that. Without this they stay on _run_dir, where propose-seal on an
    empty folder exited 0 having sealed nothing. An unreadable folder is named as unreadable first,
    because is_file reports False through a permission error and "not a run" would
    send the reader to the wrong fault.
    """
    run = _run_dir(raw, flag)
    if not os.access(run.root, os.R_OK | os.X_OK):
        raise UsageError(f"run directory is unreadable: {run.root}")
    if world_model_counts:
        if not (run.manifest.is_file() or run.catalogue.is_file() or run.world_model.is_file()):
            raise UsageError(
                f"{run.root} is not a run directory "
                "(no manifest.json, 00-catalogue.json or 01-world-model.json)"
            )
    elif not (run.manifest.is_file() or run.catalogue.is_file()):
        raise UsageError(
            f"{run.root} is not a run directory (no manifest.json or 00-catalogue.json)"
        )
    return run


def _report(findings) -> int:
    """Print every finding; let only the unwaived ones set the exit code.

    The split lives here rather than in the check-refs branch so it is uniform
    across every command that reports *through this function*, and inert for every
    command whose checks never set the flag. Two arms print findings and return
    FINDINGS without coming through here -- `intake --run` and
    `adopt-projection`, each with its own catch -- so the split is not literally
    universal. Neither can produce a waived finding: `waivers.WAIVABLE_CHECKS`
    has one row and its checker is `refs.check_claim_utilisation`, which neither
    of those two runs. Their last-resort `[backstop]` line does come through
    here, and cannot be waived either: no waiver keys on that layer.

    Both invariants of the exit-code contract survive: a `1` still means unwaived
    findings, one per line on stdout, and still never has empty stdout. A run
    whose only findings are waived exits 0 *with those lines still printed* --
    which is the point, since a waived finding a reader can no longer see is a
    mute button rather than a record.
    """
    if not findings:
        return CLEAN
    print(format_findings(findings))
    return FINDINGS if any(not f.waived for f in findings) else CLEAN


# The layer a backstop line carries, and the reason it is not "internal". Two of
# the blocks that sit before main()'s try -- `intake --run` and `adopt-projection`
# -- end in a last `except Exception` that reports one finding at exit 1, and a
# test has to be able to tell that line from a finding someone named on purpose.
# "internal" cannot do it: intake.py already reports deliberate, named findings
# under that layer, so `"[internal]" not in out` would fail a correct run, and
# matching on message text breaks on the first rewording. A label of its own
# means a backstop line is never mistaken for a named fix, and a test that wants
# every crash to stay visible asserts on `[backstop]` alone.
BACKSTOP_LAYER = "backstop"

# The advice main()'s own catch-all gives. Every subcommand that reaches it reads
# a run a stage wrote, so a malformed artifact is the likely cause and
# `validate` is where the reader finds out which.
_CATCH_ALL_ADVICE = (
    "An artifact in this run is malformed in a way layer 1 must reject first; run "
    "`rubrica validate --stage <stage>` for the stages this run has reached and repair "
    "the artifact it names"
)


def _backstop_advice(run_root: Path) -> str:
    """The advice a pre-net block's backstop line gives about `run_root`.

    Narrower than _CATCH_ALL_ADVICE because the reader is narrower: `intake --run`
    and `adopt-projection` read the catalogue `survey` wrote and the triage record
    `triage-seal` assembled, so those two stages are the ones to validate. And it
    says outright that a clean pair means a rubrica bug, because the line cannot
    tell a malformed record from a defect in the command itself -- claiming the
    first when it is the second would send a human to repair a file that was fine.
    """
    return (
        f"Run `rubrica validate --run {run_root} --stage survey` and `rubrica validate "
        f"--run {run_root} --stage triage-seal` and repair what they name; if both are "
        "clean, this is a rubrica bug, not a defect in this run (the traceback is on stderr)"
    )


def _crash_finding(artifact: Path, command: str, exc: BaseException, layer: str, advice: str):
    """One finding-shaped line for an exception nothing named.

    Shared by main()'s catch-all and the backstops of the blocks before it, so
    the "<command> raised <Exc>: <msg>" wording lives in one place. The message is
    folded onto one line, because the contract is one finding per line on stdout
    and an exception's text is free to hold a newline.
    """
    detail = " ".join(str(exc).splitlines())
    message = f"{command} raised {type(exc).__name__}: {detail}. {advice}"
    return Finding(artifact, layer, "", message)


def _usage_crash(command: str, exc: BaseException) -> int:
    """The backstop for a pre-net block that read nothing a stage wrote.

    `survey` and `intake --input` read a corpus and the command line. An
    exception nothing named there cannot be a stage defect -- no stage produced
    their input -- so it exits 2, on stderr, with stdout left empty: a 1 would
    send whoever reads it looking for a stage to repair, and none exists.
    """
    traceback.print_exc(file=sys.stderr)
    print(
        f"error: {command} raised {type(exc).__name__}: {exc}; "
        "no stage wrote what this command read",
        file=sys.stderr,
    )
    return USAGE


def _backstop_crash(run_arg: str, command: str, exc: BaseException) -> int:
    """The backstop for a pre-net block that read what a stage wrote.

    `intake --run` and `adopt-projection` read the run folder, so an exception
    nothing named there may be a stage defect: it exits 1 with one `[backstop]`
    finding against the run folder, never 2, and the traceback on stderr.
    """
    traceback.print_exc(file=sys.stderr)
    root = Path(run_arg)
    return _report([_crash_finding(root, command, exc, BACKSTOP_LAYER, _backstop_advice(root))])


AGENTS_NEEDED = "06-suite holds packages, and running them needs --agents"
AGENTS_UNUSED = "note: --agents is unused: 06-suite has no packages"
PACKAGES_NOT_RUN = f"note: {AGENTS_NEEDED}; smoke ran 06-dataset only"


def _smoke(args: argparse.Namespace) -> int:
    """-> the exit code of `rubrica smoke`, with each path it wrote and its findings printed.

    smoke has two halves, one for each of emit's outputs. With packages in
    06-suite/, it runs them against the --agents roster and writes
    07-report.json (smoke.smoke_run). With cases in 06-dataset/, it replays each
    case's calibrated probes through the shipped judge, imports the harness run
    folders --runs names, and scores every stored trial (trials.smoke_dataset).
    A run with both runs both. A run with neither gets smoke_run's finding that
    there is nothing to run, as before the replay.

    A run with packages, no case and no --agents is a usage error: exit 2,
    before anything runs. With cases too, smoke runs 06-dataset/ only, and says
    so on stderr. A roster that is given is always read and checked, so a bad
    one is exit 2 here as it was, and one that no package needs is a note on
    stderr. The inner catch handles a roster failure next to the call that
    raises it; the shared catch in main() is the backstop.

    Each refusal comes before anything runs or is written: the roster, --runs
    with no case, the run folders' import plan (harness_runs.plan_import), and
    the replay's own (replay.preflight). The plan's notes go to stderr.
    """
    run = _real_run(args.run)
    packages = run.scenario_ids_with_tasks()
    cases = run.scenario_ids_with_cases()
    try:
        if packages and not cases and args.agents is None:
            raise UsageError(AGENTS_NEEDED)
        specs = None if args.agents is None else preflight(load_agents(Path(args.agents)))
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return USAGE
    if specs is not None and not packages:
        print(AGENTS_UNUSED, file=sys.stderr)
    if packages and specs is None:
        print(PACKAGES_NOT_RUN, file=sys.stderr)
    plan = None
    if args.runs:
        if not cases:
            raise UsageError(
                f"--runs needs the cases of 06-dataset; run rubrica emit --run {run.root} "
                "--format aeh first"
            )
        plan = harness_runs.plan_import(run, [Path(path) for path in args.runs])
        for note in plan.notes:
            print(note, file=sys.stderr)
    if cases:
        replay.preflight(run)
    findings: list[Finding] = []
    if (packages and specs is not None) or not (packages or cases):
        report, found = smoke_run(run, specs or ())
        if report is not None:
            print(run.report)
        findings += found
    if cases:
        findings += trials.smoke_dataset(run, plan)
    return _report(findings)


# The verdict's file name when --out is not given. In the task directory, beside
# the four files it was computed from, and not one of them.
CALIBRATION = "calibration.json"
# --task-dir mode's outcome class when --outcome-class is not given.
DEFAULT_OUTCOME_CLASS = "success"


def _calibrate(args: argparse.Namespace) -> int:
    """-> the exit code of `rubrica calibrate`, in the mode its flags name.

    The mode is resolved first, before any file is read. --run is the stage
    mode (_calibrate_run), and it cannot be combined with --pack, --task-dir,
    --outcome-class or --out, which belong to one task directory. Without --run,
    --task-dir is the mode (_calibrate_task_dir), and it needs --pack. A mix of
    the two modes, or neither, is a usage error: exit 2, and nothing is read,
    written or removed.
    """
    task_dir_flags = {
        "--pack": args.pack,
        "--task-dir": args.task_dir,
        "--outcome-class": args.outcome_class,
        "--out": args.out,
    }
    if args.run is not None:
        given = [flag for flag, value in task_dir_flags.items() if value is not None]
        if given:
            raise UsageError(
                f"--run cannot be combined with {' and '.join(given)}: those flags name one "
                "task directory, and --run calibrates every artifact instance of the run with "
                "the run's own pack"
            )
        return _calibrate_run(args.run)
    if args.task_dir is None:
        raise UsageError(
            "calibrate needs --run RUN, or --task-dir DIR with --pack DIR; it got neither "
            "--run nor --task-dir"
        )
    if args.pack is None:
        raise UsageError("--task-dir needs --pack DIR, the target pack to run the task with")
    return _calibrate_task_dir(args)


def _calibrate_run(raw: str) -> int:
    """-> the exit code of `rubrica calibrate --run`, with the findings printed.

    calibrate_stage.calibrate_run writes the verdicts and returns the findings.
    They print one per line, sorted, as every run command prints them, and each
    message is folded onto its one line (_one_line). A clean run prints nothing.
    Its change notes, what moved since the verdicts it replaced, go to stderr
    first: they are not findings. No catch of its own: the shared except in
    main() maps what calibrate_run raises (an unreadable world model or
    scenario list, an unusable pack, a PackError, an instance file that cannot
    be read) to 2.
    """
    notes: list[str] = []
    findings = calibrate_run(_real_run(raw), notes=notes)
    for note in notes:
        print(note, file=sys.stderr)
    return _report([_one_line(f) for f in findings])


def _calibrate_task_dir(args: argparse.Namespace) -> int:
    """-> the exit code of `rubrica calibrate --task-dir`, with the verdict path and the findings.

    Every check that can refuse without running the gate comes first: the
    blank flags, then --out, then the two directories, then the pack, then the
    four task files. So a 2 from those checks costs no gate run, and writes
    nothing, and a 1 from a task file writes no verdict. One 2 can come while
    the gate runs: calibrate() raises a PackError for a pack function that
    returns what no correct pack returns for any task (the pack errors under
    "The target pack" in docs/reference/artifacts.md), and then no verdict is
    written either. A verdict is written only when calibrate() returned, and
    then its path is printed: on exit 0 to stdout, where it is the only line,
    and on exit 1 to stderr, so that stdout holds only the findings.

    --out is checked by its path alone, so it needs no directory to exist: it
    must not be a task file, must not be in the --pack directory, and must not
    be anything but a regular file. Then an older verdict at --out is removed,
    before the directories are checked and before the pack or any task file is
    read. So every later refusal, a mistyped --pack included, leaves no verdict
    to be read as this run's. This is the pattern of suite/verify_artifacts.py's
    _verify, where a refusal after a scored run was measured leaving the old
    score 1.0 in place. A parent of --out that does not exist or is a file
    cannot hold an older verdict, so the run goes on to the checks that name
    the real problem. Any other failed removal is a 2 naming the file, since a
    verdict that cannot be removed must not be trusted. That message does not
    say a verdict is there: when the parent cannot be searched, no one can tell.
    """
    # Blank first: Path("") is the current folder, so a blank --task-dir would
    # make the default --out the calibration.json there, and the removal below
    # would delete it.
    _refuse_blank("--pack", args.pack)
    _refuse_blank("--task-dir", args.task_dir)
    _refuse_blank("--out", args.out)
    out = Path(args.out) if args.out is not None else Path(args.task_dir) / CALIBRATION
    _refuse_task_file(args.out, out, Path(args.task_dir))
    _refuse_in_pack(args.out, out, args.pack)
    _refuse_irregular(out)
    try:
        out.unlink(missing_ok=True)
    except NotADirectoryError:
        # A parent of --out is a file, so no older verdict can be there.
        # missing_ok covers a parent that does not exist, for the same reason.
        # The checks below then name the real problem.
        pass
    except OSError as exc:
        print(f"error: could not remove {out}: {exc}", file=sys.stderr)
        return USAGE
    pack_dir = _directory(args.pack, "--pack")
    task_dir = _directory(args.task_dir, "--task-dir")
    pack = load_pack(pack_dir)
    files = read_task(task_dir)
    if files.problems:
        return _report([_one_line(f) for f in files.problems])
    docs = files.docs
    references = {key: docs[f"{key}.json"] for key in REFERENCES}
    outcome_class = DEFAULT_OUTCOME_CLASS if args.outcome_class is None else args.outcome_class
    verdict, found = calibrate(
        pack, docs["task.json"], docs["seed.json"], references, outcome_class
    )
    # Its own catch, so the error names --out: write_json's OSError names the
    # temporary file beside it, which a reader never asked for.
    try:
        write_json(out, verdict)
    except OSError as exc:
        print(f"error: could not write the verdict to {out}: {exc}", file=sys.stderr)
        return USAGE
    findings = [_one_line(Finding(task_dir / name, "calibrate", "", m)) for name, m in found]
    # On a 1 the exit-code contract makes stdout the findings alone, one per
    # line, so the path goes to stderr. Measured before: the path was stdout's
    # first line on a 1, and a caller that reads each line as a finding would
    # try to repair the verdict. On a 0 the path is all that stdout holds.
    print(out, file=sys.stderr if findings else sys.stdout)
    return _report(findings)


def _directory(raw: str, flag: str) -> Path:
    """-> `raw` as a Path. A UsageError when it names no directory.

    _calibrate, the only caller, refuses a blank value before this runs, for
    _refuse_blank's reason: Path("") is the current folder, which is a
    directory, so a blank --task-dir from an unset shell variable would
    calibrate and write into whatever folder the caller is in.
    """
    path = Path(raw)
    if not path.is_dir():
        raise UsageError(f"{flag} {raw} is not a directory")
    return path


def _out_named(raw: str | None, out: Path) -> str:
    """-> how a refusal names --out: the flag as given, or the default path.

    With no --out the default is the one named, so the message does not credit
    the caller with a flag they never passed.
    """
    return f"--out {raw}" if raw is not None else f"the default --out {out}"


def _refuse_task_file(raw: str | None, out: Path, task_dir: Path) -> None:
    """Raise a UsageError when `out` is one of calibrate.TASK_FILES in `task_dir`.

    The verdict would replace an input, and the next run would read the verdict
    as that input. Measured before this check: `--out <task-dir>/task.json` exited
    0 and left task.json holding the verdict. The paths are compared once every
    symlink and `..` is resolved, so a relative spelling or one through `..` is
    caught too. Where both files exist, samefile also catches a spelling that
    differs only in case on a file system that ignores case, where the paths
    differ but name one file.
    """
    target = os.path.realpath(out)
    for name in TASK_FILES:
        task_file = task_dir / name
        same = target == os.path.realpath(task_file)
        if not same:
            try:
                same = os.path.samefile(out, task_file)
            except OSError:
                same = False
        if same:
            raise UsageError(
                f"{_out_named(raw, out)} is the task file {name} in --task-dir, "
                "so the verdict does not replace it"
            )


def _refuse_in_pack(raw: str | None, out: Path, pack: str) -> None:
    """Raise a UsageError when `out` is the `pack` directory or a path in it.

    No verdict belongs in a pack, and the removal of an older verdict comes
    before the pack is read. Measured before this check: `--out
    <pack>/target.json` deleted target.json, and the run then exited 2 with
    "has no target.json", which hides the cause. The pattern of
    suite/verify_artifacts.py's _input_clashes, which refuses an --out that
    names any input.

    Only paths are compared, so the check works when --pack does not exist:
    both paths are resolved, every symlink and `..` with them. Where a folder on
    the way to `out` and the pack both exist, samefile also catches a spelling
    of the pack that differs only in case, on a file system that ignores case.
    """
    target = Path(os.path.realpath(out))
    root = Path(os.path.realpath(pack))
    inside = target == root or root in target.parents
    if not inside:
        for folder in (target, *target.parents):
            try:
                inside = os.path.samefile(folder, pack)
            except OSError:
                continue
            if inside:
                break
    if inside:
        raise UsageError(
            f"{_out_named(raw, out)} is the --pack directory {pack} or a path in it, "
            "so the verdict does not go there"
        )


def _refuse_irregular(out: Path) -> None:
    """Raise a UsageError when `out` exists and is not a regular file.

    The pattern of suite/verify_artifacts.py's _irregular_out, copied rather
    than imported: that file is written to run on its own, where the agent ran,
    and its private helpers are not an interface of this package. write_json
    moves its temporary file over `out`, so whatever stands there is replaced: a
    FIFO or a device by a regular file, and a symlink by the verdict, while the
    file the link points to, which is what the caller meant, keeps its old
    content. lstat reads the link itself, so a link is refused even when it
    points to a regular file. A directory would make the write fail only after
    the whole gate had run.

    An `out` that lstat cannot read at all (a parent that is a file, or one this
    user cannot search) passes here. The removal of an older verdict, which
    comes next, fails on a parent this user cannot search, and that is a 2 as
    well. A parent that is a file cannot hold a verdict, so the run goes on, and
    a later check or the write refuses it, also with a 2.
    """
    try:
        mode = os.lstat(out).st_mode
    except OSError:
        return
    if not stat.S_ISREG(mode):
        raise UsageError(
            f"{out} exists and is not a regular file, so the verdict does not replace it"
        )


def _one_line(finding: Finding) -> Finding:
    """-> `finding` with every run of whitespace in its message, newlines included, made one space.

    The exit-code contract is one finding per line, and a finding can carry the
    text of an exception a pack raised, which may hold a newline. Only what is
    printed changes: the verdict keeps a probe's reason as calibrate() wrote it.
    """
    return dataclasses.replace(finding, message=" ".join(finding.message.split()))


def main(argv: list[str] | None = None) -> int:
    # Inside a try, because _build_parser reads three schemas off disk for
    # argparse choices: the manifest schema for record-stage's --effort, the
    # catalogue schema for triage-slices --defer-kind, and the triage schema
    # for triage-slices --phase. The catch is wider than the one around the
    # subcommand bodies below on purpose, and it is still narrow in the way that
    # matters: no run artifact is read here, so nothing this can catch is a
    # repairable stage defect. ArtifactError is a schema file missing or not
    # being JSON; KeyError (validate.SchemaShapeError) and TypeError are a
    # schema whose value has moved or has the wrong shape; OSError is a file
    # being unreadable rather than absent. Each names the file that failed, so
    # the hint below does not guess which one -- it used to always blame the
    # manifest schema, even when the triage schema was the broken one.
    try:
        parser = _build_parser()
    except (ArtifactError, OSError, KeyError, TypeError) as exc:
        print(
            f"error: cannot build the command-line parser: {type(exc).__name__}: {exc}. "
            "Subcommand choices are read from the manifest, catalogue and triage "
            "schemas, so every subcommand needs all three; check RUBRICA_SCHEMA_DIR and "
            "that the package's schema/ data is installed",
            file=sys.stderr,
        )
        return USAGE
    # parse_known_args rather than parse_args so an unknown subcommand becomes
    # our exit code 2 instead of argparse's SystemExit(2) escaping the caller.
    try:
        args, extra = parser.parse_known_args(argv)
    except SystemExit as exc:
        # argparse raises SystemExit(0) after printing --help and SystemExit(2)
        # for a usage error. Collapsing both to USAGE told the orchestrator the
        # harness was misconfigured every time someone asked for help. The
        # comparison is deliberately `== 0` rather than an int cast: exc.code
        # can in principle be None or a string, neither of which argparse ever
        # uses for a successful --help, and both compare False without raising.
        return CLEAN if exc.code == 0 else USAGE
    if args.command is None or extra:
        parser.print_usage(sys.stderr)
        return USAGE

    if args.command == "survey":
        # Its own block and its own catch, exactly like intake's below: it
        # mints a run from arguments a human or orchestrator supplied and reads
        # a corpus, not a run artifact, so every failure here really is a
        # usage error or a misconfigured harness -- there is no stage to send
        # a finding back to.
        #
        # That is also why its last `except Exception` exits 2 rather than 1.
        # The block sits before main()'s try, so an exception nothing named
        # used to escape main() altogether: exit 1, empty stdout, and main() not
        # returning an int. "A stage defect must never surface as 2" cannot be
        # broken here, because no stage wrote anything survey reads; a 1 would
        # send its reader looking for a stage to repair when none exists.
        #
        # A blank --corpus or --runs-dir is refused here, before Path() sees
        # it (see _refuse_blank): a blank --corpus would silently catalogue
        # whatever folder the caller happened to be in, $HOME or a repository
        # with secrets included, and a blank --runs-dir would write the run
        # into it -- where a later survey of that folder catalogues the run's
        # own files.
        try:
            _refuse_blank("--corpus", *args.corpus)
            _refuse_blank("--runs-dir", args.runs_dir)
            run = survey.survey(
                corpus_roots=[Path(p) for p in args.corpus],
                runs_dir=Path(args.runs_dir),
                target_name=args.target_name,
                target_interface=args.target_interface,
                objective=args.objective,
                objective_note=args.objective_note,
                scope_note=args.scope_note,
                operator_globs=args.exclude,
                max_rounds=args.max_rounds,
                max_scenarios=args.max_scenarios,
                max_candidates=args.max_candidates,
                max_catalogue_bytes=args.max_catalogue_bytes,
            )
        except (UsageError, ArtifactError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return USAGE
        except UnicodeError as exc:
            # Backstop only: the walk records a non-UTF-8 file name as
            # `unreadable` itself, so this is for a surrogate reaching an
            # artifact some other way (a corpus root's own name, say). Survey
            # sits outside main()'s catch-all, so without this it was a
            # traceback with exit 1 and empty stdout. `2`, not `1`: no stage
            # exists to repair a corpus survey could not name. Kept ahead of
            # the generic backstop below because it names the problem, which
            # that one cannot.
            print(f"error: survey met text it cannot write as UTF-8: {exc}", file=sys.stderr)
            return USAGE
        except Exception as exc:
            return _usage_crash("survey", exc)
        print(run.root)
        return CLEAN

    if args.command == "intake":
        # `is not None`, not truthiness: a blank --run ("" from an unset $RUN)
        # is falsy, so a truthiness test sent it down the --input branch, where
        # it either drew a misleading "intake --input needs ..." message or,
        # with those flags given, crashed iterating a None --input -- a
        # traceback with exit 1 and empty stdout.
        if args.run is not None:
            # Minting a run from an ambiguous parameter set (a human's
            # --target-name alongside a catalogue that already carries one)
            # is refused rather than resolved by precedence -- this is the
            # one constraint argparse could not express, so it is checked
            # here, once, in main() itself. It is a usage error like any
            # other on this path, though, so it shares the same try/except
            # as the admit_from_triage call below rather than escaping
            # uncaught: an uncaught exception here would print nothing to
            # stdout and exit 1, which is indistinguishable from a stage
            # defect and would cost the orchestrator its one repair attempt
            # on a run that was never broken. admit_from_triage's own
            # findings (an inconsistent triage record) are a different
            # failure shape -- exit 1, printed on stdout -- and must not be
            # caught here.
            try:
                # Before the illegal-flags check, so a blank --run is named as
                # the problem rather than the flags beside it.
                _refuse_blank("--run", args.run)
                _refuse_blank("--pack", args.pack)
                illegal = [
                    flag
                    for flag, value in (
                        ("--runs-dir", args.runs_dir),
                        ("--target-name", args.target_name),
                        ("--target-interface", args.target_interface),
                        ("--max-rounds", args.max_rounds),
                        ("--max-scenarios", args.max_scenarios),
                    )
                    if value is not None
                ]
                if illegal:
                    raise UsageError(
                        f"intake --run mints its manifest from the catalogue at {args.run}; "
                        f"{', '.join(illegal)} is illegal alongside --run"
                    )
                run = _real_run(args.run)
                findings = admit_from_triage(
                    run, pack=Path(args.pack) if args.pack is not None else None
                )
            except (UsageError, ArtifactError, OSError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return USAGE
            except Exception as exc:
                # The last resort, for an exception nothing above named. This
                # block sits before main()'s try, so such an exception used to
                # escape main() altogether: exit 1, empty stdout. It exits 1
                # still, but with one `[backstop]` line against the run folder,
                # and 1 rather than survey's 2 on purpose: admit_from_triage reads
                # the triage record `triage-seal` assembled from stage-written
                # parts, so the likely cause is a stage defect, and a stage defect
                # must never surface as 2. The line says it may be a rubrica bug
                # instead, because nothing here can tell the two apart. Every
                # named failure keeps its own, better message; a test that sees
                # `[backstop]` treats it as a crash still to be named.
                return _backstop_crash(args.run, "intake --run", exc)
            if findings:
                print(format_findings(findings))
                return FINDINGS
            print(run.root)
            return CLEAN

        # intake's own block, with its own catch. It reads paths the human
        # supplied rather than artifacts a stage wrote, so every failure here
        # really is a usage error or a misconfigured harness -- there is no
        # stage to send a finding back to. OSError covers the FileNotFoundError
        # for a missing input and the FileExistsError for a run id collision.
        # For the same reason its last `except Exception` exits 2, as survey's
        # does, rather than escaping main() with exit 1 and empty stdout.
        try:
            missing = [
                flag
                for flag, value in (
                    ("--runs-dir", args.runs_dir),
                    ("--target-name", args.target_name),
                    ("--target-interface", args.target_interface),
                )
                if value is None
            ]
            if missing:
                raise UsageError(f"intake --input needs {', '.join(missing)}")
            # Present but blank is refused too, for survey's reason above: a
            # blank --runs-dir would mint the run in the current folder.
            _refuse_blank("--runs-dir", args.runs_dir)
            _refuse_blank("--input", *args.input)
            _refuse_blank("--pack", args.pack)
            run = intake(
                inputs=[Path(p) for p in args.input],
                runs_dir=Path(args.runs_dir),
                target_name=args.target_name,
                target_interface=args.target_interface,
                max_rounds=args.max_rounds if args.max_rounds is not None else 2,
                max_scenarios=args.max_scenarios if args.max_scenarios is not None else 128,
                pack=Path(args.pack) if args.pack is not None else None,
            )
        except (UsageError, ArtifactError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return USAGE
        except UnicodeError as exc:
            # Backstop only: intake() refuses a non-UTF-8 --target-name or
            # --target-interface before minting, so this is for a surrogate
            # reaching the manifest some other way (an input's own file name on
            # Linux, say). intake sits outside main()'s catch-all, so without
            # this it was a traceback with exit 1 and empty stdout. `2`, not
            # `1`: no stage exists to repair what a person passed on the
            # command line. Ahead of the generic backstop below, which cannot
            # name the problem the way this does.
            print(f"error: intake met text it cannot write as UTF-8: {exc}", file=sys.stderr)
            return USAGE
        except Exception as exc:
            return _usage_crash("intake --input", exc)
        print(run.root)
        return CLEAN

    if args.command == "adopt-projection":
        # Its own block, mirroring intake --run just above: adopt_projection
        # reads a human-supplied --file path as well as the run's own
        # artifacts, so a raised UsageError -- an unreadable file, an unknown
        # projection_id, a missing catalogue or triage record -- is a usage
        # error like intake --run's illegal-flag check, sharing its catch
        # rather than escaping uncaught. A non-empty return is the other
        # failure shape: check_acceptance's findings, repairable by
        # manufacturing the file again, so it is handled after the try like
        # admit_from_triage's findings are.
        #
        # Its last `except Exception` is intake --run's, for intake --run's
        # reason: it parses 00-triage.json, which a stage's parts assembled, so
        # an exception nothing named exits 1 with one `[backstop]` line against
        # the run folder rather than 2 -- a stage defect must never surface as 2.
        try:
            run = _real_run(args.run)
            findings = triage.adopt_projection(
                run,
                projection_id=args.projection,
                source=Path(args.file),
                check_only=args.check_only,
            )
        except (UsageError, ArtifactError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return USAGE
        except Exception as exc:
            return _backstop_crash(args.run, "adopt-projection", exc)
        if findings:
            print(format_findings(findings))
            return FINDINGS
        print(triage.ACCEPTANCE_PASS_MESSAGE)
        return CLEAN

    try:
        if args.command == "triage-slices":
            # Modeled on validate/check-refs just below, not on survey above:
            # this is a code stage over an existing run's artifact, not a
            # minter of one. write_slices reports no findings -- it either
            # produces a plan or it does not -- so this block has no _report
            # call and cannot exit FINDINGS. Its only two exits are CLEAN
            # here and USAGE via the shared except below: an unreadable
            # catalogue, no candidates, a candidate over cap, or -- guarded
            # inside write_slices itself, before any bare dict[...] read of
            # untrusted catalogue content -- a catalogue that is not a JSON
            # object, one missing run_id, request, policy, or excluded, an
            # excluded that is present but is not an array, or a candidate
            # that is not an object carrying a string candidate_id. Those
            # guards are load-bearing, not decorative: a bare KeyError
            # from any of those falls through to the generic `except
            # Exception` below this try block, which fabricates a `1`
            # blaming this stage for a defect that actually lives in the
            # catalogue -- exactly wrong, since a malformed catalogue cannot
            # be fixed by the one retry a `1` earns it, and this repository
            # has shipped both that failure shape and a `1` with empty
            # stdout before, from an exit path that assumed a case it did
            # not have.
            run = _real_run(args.run)
            # A usage error, exit 2, not a finding: argv is where this came from,
            # and no stage re-dispatch fixes a flag. argparse cannot express
            # "these two are required together", so it is checked here.
            if (args.phase is None) != (not args.defer_kind):
                raise UsageError(
                    "--phase and --defer-kind are declared together or not at all: a phase "
                    "deferring nothing pays full price and reports a saving, and a deferred "
                    "kind with no phase number has no phase to be deferred to"
                )
            phase_block = None
            if args.phase is not None:
                # Sorted and de-duplicated so two invocations naming the same kinds
                # in different order produce byte-identical plans -- the same
                # determinism argument reconcile-seal and emit rest on.
                phase_block = {
                    "number": args.phase,
                    "deferred_kinds": sorted(set(args.defer_kind)),
                }
            plan_path, plan = slices.write_slices(run, phase_block=phase_block)
            # The plan's own record of what it subtracted from each shard, read back
            # rather than re-resolved from the catalogue and the phase block: the
            # writer is the authority on what it actually wrote, which is the same
            # discipline refs.check_slices' clauses follow.
            deferred_counts: dict[str, int] = {}
            if phase_block is not None:
                for entry in read_json(plan_path).get("slices", []):
                    deferred_counts[entry["id"]] = len(entry.get("deferred_candidate_ids", ()))
            for s in plan:
                shard_path = run.slice_shard(s.id)
                # A fully deferred slice has no shard, so there is no size to
                # stat: it is reported with its candidate count and a dash where
                # the bytes go, rather than skipped. Skipping it would make the
                # eight dispatches an operator sees on stdout indistinguishable
                # from a plan that only ever had eight slices, which is precisely
                # the saving they are reading this output to confirm -- and the
                # bare .stat() this replaces raised FileNotFoundError, which
                # cli.py's catch-all below turns into an exit-1 [internal] finding
                # blaming a stage that did exactly what it was told.
                size = shard_path.stat().st_size if shard_path.is_file() else "-"
                # The count describes the dispatch, exactly as the size beside it
                # does. The slice's own total there would put two populations in one
                # row: measured on the toy corpus under `--defer-kind trace`, the row
                # read "s01 5106 3" for a shard carrying two candidates. Rendered as
                # "2 of 3" only when they differ, so a run that declared no phase
                # prints byte-identically to what it always has.
                total = len(s.candidate_ids)
                deferred_here = deferred_counts.get(s.id, 0)
                count = f"{total - deferred_here} of {total}" if deferred_here else f"{total}"
                print(f"{s.id}  {size}  {count}  {s.label}")
            return CLEAN

        if args.command == "triage-seal":
            # seal.seal raises nothing at all -- every failure mode, including
            # an unreadable run artifact, comes back as a Finding -- so this
            # block's only two exits are CLEAN/FINDINGS via _report below and
            # USAGE via the shared except, for the same reason triage-slices'
            # block above has none of its own: an unsafe run root or the like,
            # never a stage defect the seal itself could have reported.
            run = _real_run(args.run)
            path, findings = seal.seal(run)
            if path is not None:
                print(path)
            return _report(findings)

        if args.command == "validate":
            run = _real_run(args.run)
            return _report(validate_stage(run, args.stage, rejected=args.rejected))

        if args.command == "check-refs":
            return _report(refs.check_all(_real_run(args.run)))

        if args.command == "dedupe-candidates":
            run = _real_run(args.run)
            scenarios = read_json(run.scenarios).get("scenarios", [])
            print(
                json.dumps(
                    [dataclasses.asdict(c) for c in candidate_pairs(scenarios)],
                    indent=2,
                    sort_keys=True,
                )
            )
            return CLEAN

        # A scenario the chosen format does not carry is a note on stderr, not a
        # finding: no re-dispatch of a stage changes which format a scenario needs,
        # and a 1 would tell the orchestrator that one can. Each format's own
        # finding paths are its writer's (emit_harbor.py, emit_aeh.py).
        if args.command == "emit":
            run = _real_run(args.run)
            if args.format == "aeh":
                emitted, findings = emit_dataset(run)
                written = [run.dataset_case(sid) for sid in emitted]
            else:
                emitted, findings = emit_run(run)
                written = [run.task_dir(sid) for sid in emitted]
            for path in written:
                print(path)
            split = carried_by(
                run, read_json_or_none(run.world_model), read_json_or_none(run.scenarios)
            )
            for note in not_carried_notes(split, args.format):
                print(note, file=sys.stderr)
            return _report(findings)

        # Not a stage, and no finding: the profile is a file for the harness, written
        # outside the run. Every refusal is write_profile's UsageError and every
        # failed write an OSError, both exit 2 through the shared except below.
        if args.command == "aeh-profile":
            _refuse_blank("--base", args.base)
            _refuse_blank("--out", args.out)
            run = _real_run(args.run)
            print(write_profile(run, Path(args.base), Path(args.out)))
            print(f"score with PYTHONPATH={judge_dir(run)}")
            return CLEAN

        # No catch of its own but the --task-dir mode's removal and write, on emit's
        # model: the shared except below maps a mix of the two modes, a blank or
        # missing directory, a refused --out, a PackError, an unusable run pack and
        # an unreadable task file to 2, and every finding is a 1.
        if args.command == "calibrate":
            return _calibrate(args)

        if args.command == "reconcile-seal":
            run = _real_run(args.run)
            world, findings = reconcile.seal(run, denominator_version=args.denominator_version)
            if world is not None:
                print(world)
            return _report(findings)

        # No catch of its own, and that is the whole exit-code split: every finding
        # synthesise returns is repairable by re-dispatching reconcile-services or
        # the one extractor whose claims file it names, so those are 1s. An
        # unwritable 01-interfaces/ raises OSError past this branch to the shared
        # except below and becomes a 2, because no prompt re-dispatch fixes a
        # directory permission.
        if args.command == "synthesise-interfaces":
            run = _real_run(args.run)
            written, findings = interfaces.synthesise(run)
            for path in written:
                print(path)
            return _report(findings)

        # The loop's three code steps. No catch of their own, on purpose: every
        # artifact they refuse to trust divides by WHO WROTE IT, and rounds.py
        # already draws that line for them. manifest.json, 01-world-model.json,
        # 02-scenarios.json and 03-coverage/round-N.json are code output, so a
        # malformed one raises the UsageError the shared except below maps to
        # exit 2 -- no re-dispatch of any prompt could repair it. The propose
        # parts and the score parts are model output, so a malformed one comes
        # back as a Finding naming that part: exit 1, one line each, repairable
        # by re-dispatching that one member. Catching anything here would
        # collapse the two.
        if args.command == "propose-batches":
            run = _real_run(args.run, world_model_counts=True)
            path = rounds.write_batches(run, round_n=args.round)
            if path is None:
                # Exit 0 with a message, not a finding: no closable hole is a
                # fact about the run, and the orchestrator branches on it to
                # stop the loop rather than to repair a stage. A finding here
                # would send it to re-dispatch a propose member that has
                # nothing wrong with it and no batch to read.
                print("no closable holes: there is no propose round to dispatch")
                return CLEAN
            print(path)
            return CLEAN

        if args.command == "propose-seal":
            run = _real_run(args.run, world_model_counts=True)
            path, findings = rounds.seal_scenarios(run)
            # `path is None` is two different states here and neither is an
            # error: findings were reported and nothing was written, or no
            # propose part exists yet at all. seal_scenarios' docstring keeps
            # them apart; this print just declines to name a file that was
            # never written.
            if path is not None:
                print(path)
            return _report(findings)

        if args.command == "score-seal":
            run = _real_run(args.run, world_model_counts=True)
            path, findings = rounds.seal_score(run, round_n=args.round)
            if path is not None:
                print(path)
            return _report(findings)

        if args.command == "smoke":
            return _smoke(args)

        if args.command == "compare-gold":
            run = _real_run(args.run)
            try:
                report, findings = compare_run(run, Path(args.gold))
            except UsageError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return USAGE
            # The path, not the document. Exit 1 means finding lines on stdout,
            # and a 25-line markdown report printed to the same stream ahead of
            # them leaves an orchestrator parsing stdout with prose it must
            # somehow tell from findings -- the hazard diff-runs names and avoids.
            # compare_run has already written the rendering to measurement/,
            # so `smoke`'s discipline applies: print where it is. The prose goes
            # to stderr, where a human still sees it and no parser is affected.
            # Except on a run with no 06-suite/: compare_run wrote nothing then,
            # so the path would name a missing file or a stale older report
            # whose recall would read as this call's result. stdout carries
            # only the finding.
            if not report.get("no_suite"):
                print(run.recall_md)
            print(render(report), file=sys.stderr)
            return _report(findings)

        if args.command == "sample-for-review":
            run = _real_run(args.run)
            # Same shape as smoke's inner catch above, and the same reason:
            # --size 0 is a usage error, handled beside the call that raises it.
            # The shared catch below is the backstop.
            try:
                sampled, findings = sample_run(run, args.size)
            except UsageError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return USAGE
            if sampled:
                print(run.review_packet)
            return _report(findings)

        if args.command == "claim-utilisation":
            # A report, not a gate: always CLEAN on a readable run. The finding
            # half lives in check-refs, so this command never returns 1 and an
            # orchestrator reading its exit code cannot mistake data for a defect.
            print(json.dumps(claim_utilisation(_real_run(args.run)), indent=2, sort_keys=True))
            return CLEAN

        if args.command == "gate-brief":
            # Same ruling as claim-utilisation just above, for the same reason:
            # this composes existing reports rather than checking anything, so
            # it is never the thing that turns a readable run into exit 1.
            # --gate's argparse choices are brief.GATES, so anything outside the
            # set is already rejected before this line is reached, on the same
            # SystemExit(2) path every other bad argument takes.
            print(brief.gate_brief(_real_run(args.run), args.gate))
            return CLEAN

        if args.command == "run-summary":
            # The same ruling as claim-utilisation and gate-brief above: this
            # composes what the run already contains, so it is never the thing
            # that turns a readable run into exit 1. Every artifact the page
            # reads is optional and an absent one renders as a stated absence,
            # so a run that stopped at extract is a page saying so, not a
            # finding -- which is why there is no _report call on this path.
            # The one --run command left on _run_dir, not _real_run: see there.
            run = _run_dir(args.run)
            # A blank --output is refused rather than read as "use the default":
            # truthiness would quietly write somewhere the caller did not name.
            _refuse_blank("--output", args.output)
            destination = (
                Path(args.output) if args.output is not None else run.root / "run-summary.html"
            )
            # No local catch: an OSError from write_text -- a read-only
            # destination, a missing parent -- is the filesystem refusing, and
            # the shared handler below already maps that to USAGE. Catching it
            # here to return FINDINGS would be the 2-as-1 inversion this
            # module's docstring says it closed.
            destination.write_text(summary.run_summary(run), encoding="utf-8")
            # The path, not the page: the page is a file an operator opens, and
            # 300KB of markup on a terminal is not a report.
            print(destination)
            return CLEAN

        if args.command == "target-brief":
            # A report, the same ruling as claim-utilisation, gate-brief and
            # run-summary: it composes what the run already contains and is never
            # the thing that turns a readable run into exit 1. It goes further than
            # claim-utilisation and gate-brief, deliberately: an unreadable
            # 01-claims/ exits 2 out of both, because an empty utilisation table is
            # the one reading a human at gate 1 must never be handed. run-summary
            # already exits 0 here, measured, so it is not the foil this contrast
            # wants -- but this page has no number to be quietly wrong, so it
            # banners the missing citations and still exits 0.
            # A blank --output is refused rather than read as "use the default":
            # truthiness would quietly write somewhere the caller did not name.
            # Checked before the run, so a blank --output is named as the fault
            # even when --run is also wrong.
            _refuse_blank("--output", args.output)
            # _real_run: every artifact the page reads is optional, so on a
            # folder that is not a run it wrote a page about nothing.
            run = _real_run(args.run)
            destination = (
                Path(args.output) if args.output is not None else run.root / "target-brief.html"
            )
            # No local catch, for run-summary's reason: an OSError from write_text
            # is the filesystem refusing, and the shared handler below already
            # maps that to USAGE. Catching it here to return FINDINGS would be the
            # 2-as-1 inversion this module's docstring says it closed.
            destination.write_text(target_brief.page(run), encoding="utf-8")
            print(destination)
            return CLEAN

        if args.command == "set-limit":
            run = _real_run(args.run)
            # Its own UsageError catch, matching decide and record-stage just
            # above: --max-rounds, --max-scenarios, --max-scenario-part-bytes and
            # --reason are the orchestrator's own arguments, not a stage's output,
            # so a bad one is a misconfigured harness rather than a repairable
            # stage defect.
            try:
                set_limit(
                    run,
                    max_rounds=args.max_rounds,
                    max_scenarios=args.max_scenarios,
                    max_scenario_part_bytes=args.max_scenario_part_bytes,
                    reason=args.reason,
                )
            except (UsageError, OSError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return USAGE
            print(run.manifest)
            return CLEAN

        # Not a stage, and no finding: the new pack is a person's input. Every
        # refusal is a UsageError (a PackError among them), an OSError, or an
        # ArtifactError for a manifest that does not parse: exit 2 through the
        # shared except below. Each leaves the run as it was, but for a
        # decisions.md that cannot be appended to, whose UsageError says so.
        if args.command == "repack":
            _refuse_blank("--pack", args.pack)
            run = _real_run(args.run)
            changed = repack.repack(run, Path(args.pack), args.reason)
            if not changed:
                print(repack.IDENTICAL, file=sys.stderr)
            for name in changed:
                print(name)
            for note in repack.notes(run, changed):
                print(note, file=sys.stderr)
            return CLEAN

        if args.command == "diff-runs":
            report = diff_runs(_real_run(args.a, "--a"), _real_run(args.b, "--b"))
            print(json.dumps(report, indent=2, sort_keys=True))
            if not report["comparable"]:
                # stderr, not a finding. Exit 1 means finding lines on stdout, and
                # a JSON document mixed with them would break the orchestrator's
                # line parser -- so incomparability is data in the JSON plus a
                # warning a human sees.
                for reason in report["incomparable_reasons"]:
                    print(f"warning: {reason}", file=sys.stderr)
            return CLEAN

        if args.command == "check-skills":
            # Its own UsageError catch, for the same reason smoke and
            # sample-for-review have one. A SKILL.md that cannot be parsed at
            # all is human-authored and unrepairable by re-prompting, so it is
            # exit 2 -- and unlike the other two, this one is not about a run
            # directory at all, so keeping it local is what documents that.
            try:
                # A blank --skills-dir is Path("."): the current folder was read
                # as the skills folder and every contract drew a fabricated
                # "no skill named ..." finding with exit 1 -- a 1 naming the
                # wrong artifact for what is a usage error.
                _refuse_blank("--skills-dir", args.skills_dir)
                findings = skills.check_all(args.skills_dir)
            except UsageError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return USAGE
            return _report(findings)

        if args.command == "record-stage":
            run = _real_run(args.run)
            # Its own UsageError catch: these arguments come from the
            # orchestrator's own invocation, not from a stage's output, so a bad
            # one is a misconfigured harness and no repair prompt helps.
            try:
                record_stage(
                    run,
                    stage=args.stage,
                    model=args.model,
                    effort=args.effort,
                    skill=Path(args.skill),
                )
            except (UsageError, OSError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return USAGE
            print(run.manifest)
            return CLEAN

        if args.command == "decide":
            # Outside the try below on purpose: the shared handler already maps
            # UsageError to exit 2 with an `error:` line, and nothing is written.
            run = _real_run(args.run)
            # (UsageError, OSError), matching record-stage above -- not just
            # UsageError. decisions.md being a directory, or the run directory
            # being read-only with no decisions.md yet, raises a bare OSError out
            # of append_decision's open(). Measured, because this comment used to
            # claim the catch-all below would turn that into an exit 1 with a
            # fabricated "internal" finding: it does not. `main`'s outer handler
            # names OSError too, so with this arm narrowed to UsageError the
            # directory case still exits 2 with byte-identical output. What the
            # arm buys is attribution to this subcommand, which is exactly what
            # the `waive` arm below records for its own two writes.
            try:
                decide(run, args.note)
            except (UsageError, OSError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return USAGE
            print(run.decisions)
            return CLEAN

        if args.command == "waive":
            run = _real_run(args.run)
            # The finding must exist before it can be waived: no pre-emptive
            # waivers for findings nobody has seen, and `finding_text` copied from
            # the finding rather than typed by a person who could paraphrase it.
            #
            # It bounds *creation* and nothing else. Measured: fix the defect a
            # waiver answers and the waiver stays, `check-refs` exits 0 with no
            # line at all, and `gate-brief` goes on reporting it in force -- so
            # this refusal is not a claim that a run carries no stale waiver.
            #
            # Dispatched through the registry rather than calling one check
            # directly: --check is a choice over waivers.WAIVABLE_CHECKS, so
            # hardcoding one accessor would silently run the wrong check the day a
            # second row lands.
            # Text that is not valid UTF-8 is refused here, naming the flag, before
            # the finding lookup: a --subject with lone surrogates matches no
            # finding, so without this it would read as "no such finding" rather
            # than as the encoding problem it is. `waivers.record` repeats the
            # guard for direct callers.
            for flag, value in (("--subject", args.subject), ("--reason", args.reason)):
                if not is_encodable(value):
                    print(
                        f"error: a waiver's {flag} is not valid UTF-8; "
                        "decisions.md is a UTF-8 file",
                        file=sys.stderr,
                    )
                    return USAGE
            pairs = refs.WAIVABLE_FINDING_SOURCES[args.check](run)
            # `subject == args.subject`, never `args.subject in finding.message`.
            # Measured: `"api-json" in "...any claim from api-json2 (1 claims)"` is
            # True, so a substring match over the prose waives the wrong artifact.
            matched = next(
                (finding for subject, finding in pairs if subject == args.subject),
                None,
            )
            if matched is None:
                print(
                    f"error: no such finding to waive: {args.check} raises nothing for "
                    f"{waivers.WAIVABLE_CHECKS[args.check]} {args.subject!r}",
                    file=sys.stderr,
                )
                return USAGE
            # (UsageError, OSError), matching decide above, so the error names this
            # subcommand's write rather than reaching the shared handler. Both
            # members are needed, and for different reasons -- measured:
            # waivers.json being a directory, or the run being read-only, raises a
            # bare OSError out of write_json, while a decisions.md append that
            # fails is *not* a bare OSError any more. Since the ordered-write fix,
            # `record` catches it and re-raises a UsageError naming the waiver id
            # and saying the waiver stands. Removing this catch entirely gives
            # byte-identical output either way, because main's outer handler names
            # both -- so what it buys is attribution, not a different exit code.
            try:
                waiver_id = waivers.record(
                    run,
                    check=args.check,
                    subject=args.subject,
                    remedy=args.remedy,
                    reason=args.reason,
                    finding_text=matched.message,
                )
            except (UsageError, OSError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return USAGE
            print(waiver_id)
            return CLEAN

        # Not a stage, and no finding: a ruling is a person's. Every refusal is a
        # UsageError, exit 2 through the shared except below, and leaves the run as
        # it was, but for a decisions.md that cannot be appended to, whose
        # UsageError says the ruling stands.
        if args.command == "rule":
            run = _real_run(args.run)
            print(
                rulings.record(
                    run, args.scenario, args.cause, args.ruling, args.reason, remove=args.remove
                )
            )
            return CLEAN

        # A code command, not a stage and not a person's: the console and
        # rb-orchestrate run it. Every refusal is a UsageError, exit 2 through the
        # shared except below, and comes before anything is written. No exit 1:
        # there is no stage to send a repair to. No decisions.md line either:
        # 07-fixes/<sid>/ is the record.
        if args.command == "fix-start":
            run = _real_run(args.run)
            refusal = rulings.fix_refusal(run, args.scenario)
            if refusal is not None:
                raise UsageError(refusal)
            (defect,) = (d for d in rulings.task_defects(run) if d.scenario_id == args.scenario)
            fixes.start(run, args.scenario, list(defect.rulings))
            causes = ", ".join(entry["cause_id"] for _, entry in defect.rulings)
            print(f"started: {args.scenario} answers {causes}")
            return CLEAN

        # A code command, as fix-start is. A pass and a failure both exit 0: each
        # is an outcome fix.json records, and check-refs names the next step. An
        # exit 1 would ask for a repair, and a fix gets none. Every refusal is a
        # UsageError, exit 2 through the shared except below, with nothing
        # written. check-refs' findings are gathered here, since fixes imports no
        # refs: validate's and check-refs' findings on the instance's files are
        # problems of the fix.
        if args.command == "fix-check":
            run = _real_run(args.run)
            sid = args.scenario
            record = fixes.to_check(run, sid)
            if fixes.state(record) == fixes.FAILED:
                fixes.restore(run, sid)
                print(f"restored: {sid}")
                return CLEAN
            # check_all checks nothing more while a file does not parse, so the
            # instance could not be held to check-refs' rules. One of the
            # instance's own files is a problem of the fix, not a refusal.
            elsewhere = [
                finding
                for finding in refs.check_readable(run)
                if not fixes.in_instance(run, sid, finding.artifact)
            ]
            if elsewhere:
                raise UsageError(
                    f"the fix of {sid} cannot be checked while check-refs names a file it "
                    f"cannot read: {elsewhere[0]}"
                )
            found = validate_stage(run, "instantiate") + refs.check_all(run)
            check = fixes.check(
                run, sid, instance_findings=fixes.instance_findings(run, sid, found)
            )
            if check["ok"]:
                changed = ", ".join(check["changed"]) or "none"
                removed = ", ".join(check["removed"]) or "none"
                print(f"passed: {sid} changed {changed} removed {removed}")
            else:
                print(f"failed: {sid}: {check['problems'][0]}")
            return CLEAN
    except (OSError, UsageError, ArtifactError, UnknownStage) as exc:
        # A run directory that cannot be read, an artifact that is absent or is
        # not JSON at all, an unknown stage name: the harness was pointed at
        # something it cannot work with, and repeating the stage cannot help.
        #
        # OSError rather than just its FileNotFoundError subclass, and UsageError
        # alongside it, close the last member of a family this build kept
        # rediscovering: a *filesystem* problem on the run directory reported as
        # a repairable stage defect. `chmod 000` on 04-instances raised
        # PermissionError out of paths.scenario_ids_with_instances and became an
        # exit-1 [internal] finding telling the orchestrator to repair an
        # artifact that was fine. paths.list_dir now converts the listing shapes
        # into UsageError with the directory named (following skills._skill_dirs),
        # and OSError here is the backstop for the rest: `run.manifest.is_file()`
        # on a run root with mode 000 raises PermissionError from a plain stat,
        # and there are dozens of such stats no per-call-site wrapper would ever
        # cover. Nothing about this widens the 1-vs-2 line in the wrong
        # direction: a stage defect is malformed *content* -- ArtifactError,
        # KeyError, UnsafeSegment -- and reaches the handler below. An OSError is
        # the filesystem refusing, which no repair prompt can fix.
        print(f"error: {exc}", file=sys.stderr)
        return USAGE
    except Exception as exc:
        # Anything else is a malformed artifact indexed directly by a checking
        # layer, in violation of the layer-1 precondition both refs.py and
        # emit_harbor.py document -- a repairable stage defect. Exit 1, with a
        # finding-shaped line so the orchestrator has something to act on
        # instead of a bare 1 and an empty stdout.
        traceback.print_exc(file=sys.stderr)
        # `args.run` is not universal: diff-runs and check-skills have none, and
        # calibrate's is None in its --task-dir mode. `Path(args.run)` raised
        # AttributeError *inside this handler* -- exit 1 with an empty stdout,
        # verbatim the failure mode this module's docstring says it closed, and
        # main() stopped returning an int at all. diff-runs' run-shaped argument is
        # --a, calibrate's --task-dir mode has --task-dir, and "." is the last
        # resort so this line can never be the thing that fails.
        #
        # The layer stays "internal" here, not BACKSTOP_LAYER: every subcommand
        # reaching this handler reads a run a stage wrote, and the tests that
        # pin this line pin that label. Only the wording is shared.
        where = getattr(args, "run", None) or getattr(args, "task_dir", None)
        return _report(
            [
                _crash_finding(
                    Path(where or getattr(args, "a", ".")),
                    args.command,
                    exc,
                    "internal",
                    _CATCH_ALL_ADVICE,
                )
            ]
        )

    parser.print_usage(sys.stderr)
    return USAGE


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
