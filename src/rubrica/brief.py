"""`gate-brief`: the human surface at every human gate.

A composer, not a new analysis -- it renders reports
that already exist (`utilisation.claim_utilisation`, coverage, verdicts) plus
`sizing.implied_size`, in the shape each gate's human decision actually needs:

- **Gate 0** is this build's new one, and it is what decides whether gate 0 is
  holdable at all. It leads with the objective verdict -- supported or not --
  because that is the single fact most likely to make a tired reader overturn
  the whole triage record, and a reader who stops after ten lines must have
  seen it. The waivers in force follow, on the runs that carry any -- see below
  for why this one gate renders them under the verdict rather than over it -- and
  then the predicted-vs-observed surface divergence, because it is the one
  available measure of how well the corpus map the objective pass ruled from
  actually described the corpus. Verdict, waivers, divergence -- and the order is
  spelled out because this bullet used to say the divergence follows the verdict
  *immediately*, which a reachable run with a waiver in force makes false.
  Admits by priority,
  declines grouped by reason code, and every open deficiency beside the
  projection that would close it come next. The slice table and the summary of
  every group split across more than one slice close the brief: they are the
  mechanics of *how* the fan-out read the corpus rather than *what* it ruled,
  so a reader who only wants the ruling never has to scroll past them, and a
  reader weighing a `near_duplicate` decline has the split that produced the
  residue on the same page.
- **Gate 1** puts the world model's gaps next to the triage record's open
  deficiencies -- a pairing that is deliberately *not* a
  mechanical check (matching gap prose to decline prose is semantic, the same
  hole `check-refs` leaves for a claim's support). Both sides of that pairing are
  listed, each gap and each open deficiency by its id and its prose statement,
  so for that one call this rendering really is the whole instrument. Claim
  utilisation and the implied suite size are reported alongside it, and the
  reconcile sweep comes first: how many subjects cover how many claims, how
  many subjects were swept for contradictions, how many contradictions were
  recorded, and -- only when that count is non-zero -- the tally by
  `resolution`, which names `unresolved` at
  zero whenever that branch renders at all. The sweep is an **aggregate**, and
  saying so matters: it renders counts, never the contradictions themselves, so
  it is a pointer at `01-contradictions/` rather than a substitute for reading
  it. That is still worth leading with, because cross-pass incoherence -- a
  later pass quietly modelling what `rb-reconcile-contradict` recorded
  `unresolved` -- is not something layer 2 can see, and a non-zero `unresolved`
  in the tally is the cheapest signal that there is a part worth opening.
  Read coverage is reported *per pass* beside the per-input utilisation, and the
  two are not the same measure: utilisation is a fact about an input, and a run
  was measured where averaging it across every citing pass reported 33.6% while
  one pass was citing 110 of 135 claims of its own kind and another 2 of 38 --
  the read-coverage variance (docs/design/findings.md). Each pass's own-kind rate
  is its own line, and only the rows that dropped a claim are printed under it,
  each beside the note the drop required. A pass that wrote no readable
  accounting gets a line too, saying so: a pass silently missing from a block of
  four is the anomaly a reader is at this gate to notice.
  The capabilities the coverage denominator *excludes* are listed here too, and
  what makes this listing matter is its timing rather than any uniqueness: the
  same exclusion is reported twice more, and both are too late to act on.
  `seal_score` writes one `unreachable` hole per undrivable cell into the round's
  coverage document (rounds.py:1343-1361, `seal_score`'s `undrivable`/`injected`
  block), which a reader meets at gate 2, and
  `emit` names a single unbound capability per instance at stage 06
  (emit_harbor.py:101-108, `to_contract`'s `unbound` closure; documented in
  world-model-0.1.json). Gate 1 precedes propose,
  so a reader who does not act here has the loop spend every round against the
  narrowed denominator before either of those two says a word. Closing the
  undrivable denominator narrowed `denominator.capability_cells` to the cells a
  scenario can be driven through, and the finding that was to have accompanied it
  miscategorised its own condition -- `check-refs` exit 1 buys one stage
  re-dispatch, which cannot add a binding `rb-reconcile-capabilities` was told not
  to guess. Both numbers print either way, for the sweep's reason. Nothing here
  classifies *why* a binding is absent, because that is semantic; the operation
  and the citing inputs are printed so a reader can group them, and the remedy is
  named because a reader at this gate is the last person who can act on it.
  Last of gate 1's content sections comes one block per **service** a simulator
  would stand in for: its grouping and the evidence cited for it, its tools, any
  schema disagreement the pass had to resolve, every signal beside its locator, and
  the synthesised OpenAPI document -- read from `01-services.json` rather than from
  the assembled model, because a reader whose next action is to correct a grouping
  edits the part. Two sentences in it are load-bearing rather than decorative. A
  short signal list is *not* reassurance: three of the five kinds need a source file
  to see and only Python source is parsed into structure, so absence of evidence may
  mean nobody could look -- which is why that caveat sits above the signal lines it
  qualifies rather than under the last service. And nothing in the run reads a
  decision about these services, stated because a human who records a selection
  expecting coverage to narrow would have been misled by a report that showed them
  services and stayed silent.
- **Gates 2 and 3** render what already exists: the coverage verdict, and the
  challenge stage's verdict tallies. On a run with an artifact scenario, gate 3
  also shows each active artifact instance's calibration verdict, with the
  findings check-refs gives for it, and each `failed_calibration` rejection
  (`_calibration_lines`). A tool run's gate 3 does not change.
- **Gate 4** exists only on a run with an artifact scenario. It shows the failure
  list, the ruling that stands on each cause of a failed trial, each task's one
  fix and its state, the tasks that still need real runs and the findings gate
  4 is held to, says when 06-dataset/ is out of date, and says how gate 4
  passes only when none of that is open (`_gate_4`).

Every gate after gate 0 leads with the **waivers in force**, on the runs that
carry any. A waiver is a standing ruling rather than a note taken at one gate, so a
reader at gate 3 has as much reason to re-read it as the person who recorded it at
gate 1 -- and a clean `check-refs` on a run carrying one is clean *because a human
said so*, which changes how every number below it reads.

**Gate 0 renders it under the verdict instead, and the ten-line promise above is
the whole reason.** It led the gate for one draft, and that promise is measurably
false under a block of any realistic size: with the block on top, two waivers with
two-line reasons put both `objective` and `supported` past line ten, and one waiver
with a three-line reason puts `supported` past it -- `reason` has no `maxLength`,
so nothing bounds a real one -- while the motivating case in
`docs/design/limitations.md` is exactly two admitted harness files. Gate 0 is the
gate that decides what the run can ever know, so the verdict wins the top of the
page. Gate 0's two absent-triage exits still lead with the block, where there is no
verdict to compete with it.
`test_gate_zero_still_leads_with_the_objective_verdict` is parametrised over one
and three waivers, so the promise is guarded at more than one block size rather
than at whichever size a fixture happens to use.

What is *not* an argument for the placement, recorded because an earlier draft of
this docstring made it: that no waiver can exist at gate-0 time. Only the narrow
version of that is true -- none can exist at the moment gate 0 is **held**, since
that is before `intake`, and the one `waivers.WAIVABLE_CHECKS` row's finding needs
`01-claims/` and a world model to be raised at all. A waiver is perfectly
reachable on a run whose triage record is on disk, and it is a run a reader
revisits: strip the world model's citations of one input, `check-refs` raises the
zero-citation finding, `rubrica waive` records it, and this gate's brief renders
the block -- measured end to end through those commands, on the tau2-airline shape
`docs/design/limitations.md` records. Which is why the block renders here at all
rather than being skipped.

Read through `_quietly` rather than `waivers.load` -- see `_waiver_lines`, which is
the one consumer of that file that must not raise on it.

`gate_brief` treats a readable run's *content* as something to render, never to
raise on -- every artifact it reads is optional, and its absence renders as a
stated absence rather than an exception, on the same ruling that already governs
`claim_utilisation`: a report is never a gate, so it exits 0. One measured
exception to that promise is open and on the record, and it arrives through this
module's own unguarded `claim_utilisation(run)` call in `_gate_1`: three
hand-edited `01-claims/` shapes raise out of that report, taking
`gate-brief --gate 1` to exit 1 with them. `docs/design/limitations.md` records
which shapes and why the half that was closed did not reach this one.

Gate 4 exits 2 on one file on purpose: a 07-rulings.json that is not a rulings
document, or that cannot be read, raises out of `rulings.load`, exit 2 as it is
for check-refs. That happens only when 07-trials.json is a readable trials
report: with no report, or one that is not a trials report, the brief does not
read 07-rulings.json, as check-refs does not. A person writes that file, and no
stage can repair it. A fix record under 07-fixes/ that is not one is not such a
file: the brief reads the records as check-refs and run-summary do
(fixes.valid_records), so it is left out and spends no ruling, and the open
findings name it in check-refs' words. A 07-fixes/ that cannot be listed, or a
record the OS will not read, raises as it does for check-refs: exit 2.
07-trials.json, or a file under 07-trials/, that the OS will not read is content
instead, as gate 3's calibration input is: one line names the file and
`rubrica check-refs`, and the brief exits 0. A run
directory that cannot be read at all is a different failure (the harness pointed
at something broken), and is left to raise -- `cli.py`'s shared catch maps that
to exit 2 like every other subcommand's. So, at gate 4, is any other file the
open findings are read from (refs.gate_4_findings), such as 07-replay.json or
06-dataset/index.json, when it cannot be read.
"""

from __future__ import annotations

import os
import textwrap
from pathlib import Path

from rubrica import fixes, phase, rulings

# `_dicts` and `_strings` keep their private names here because target_brief.py
# and summary.py import them from this module; the guards themselves, and the
# measurements that justify them, live in artifacts.py so that refs.py and
# utilisation.py can share them without importing each other.
from rubrica.artifacts import dict_members as _dicts
from rubrica.artifacts import read_json_or_none
from rubrica.artifacts import str_members as _strings
from rubrica.errors import UsageError
from rubrica.intake import admit_sort_key
from rubrica.paths import STAGES, RunPaths, is_safe_segment, list_json

# Imported rather than re-spelled, private name and all: `_as_list` is the one
# definition of "a list or nothing" in this build, and its docstring carries the
# measurement (`value or []` lets a truthy non-list reach a bare `for` and raise
# TypeError). A local copy beside `_dicts` and `_mapping` would be a second
# spelling of that guard, and half-a-module's-worth of inconsistent isinstance
# checks is the defect `_dicts` exists to have fixed.
# PASS_OWN_KINDS is public for exactly this import: which reconcile pass is
# accountable for which claim kind is a *judgment*, and a second copy of it here
# would let the gate's reading surface and the checker that recomputes the
# numbers come to disagree about what a per-pass rate means -- the drift
# utilisation.py exists as its own module to refuse.
# `_cells` and `drivable_cells` are imported for the same reason and with the same
# reservation: the denominator's arithmetic has exactly one definition in this
# build -- `reconcile-seal` writes `len(drivable_cells(world, output_types=...))`
# and `check_world_model` recomputes it -- and a second spelling here would let the
# gate's reading surface and the field it is describing come to disagree about what
# a cell is. Both index unguarded (`cap["id"]`, `oc["id"]`), which is why
# `_cell_counts` below wraps them rather than calling them straight.
from rubrica.refs import (
    CALIBRATION_STATES,
    PASS_OWN_KINDS,
    RESEAL_FIX,
    CalibrationState,
    _and_join,
    _as_list,
    _cells,
    active_artifact_scenarios,
    binding_is_drivable,
    binding_kind,
    calibration_states,
    check_dataset,
    drivable_cells,
    gate_4_findings,
    has_artifact_scenario,
    narrowed_cells,
    pack_not_usable,
    run_output_types,
    service_tool_names,
    trials_report,
    untried_tasks,
)
from rubrica.sizing import implied_size
from rubrica.trials import render_failures
from rubrica.utilisation import claim_utilisation

# The one definition of what `--remedy` accepts, derived from paths.STAGES. Imported
# rather than re-spelled so that a stage added later is a known remedy here on the
# same commit: a second copy of the set would make this report call a legitimate
# value stale, which is the opposite of the mistake the marker exists to catch.
from rubrica.waivers import remedy_choices

GATES = (0, 1, 2, 3, 4)

# Gate 0's three staged-triage section headers, named once. Each is the anchor a
# reader -- and a test -- scopes to, so a rewording that only lands in one of
# two places would silently unscope an assertion to the whole document.
DIVERGENCE_HEADER = "Surface divergence (predicted vs observed)"
SLICES_HEADER = "Slices the triage family read"
SPLIT_HEADER = "Groups split across more than one slice"
READ_COST_HEADER = "Read cost of these admits"
# Gate 0's deferred group. Named here with its siblings for the reason the comment
# above them gives: it is the anchor a reader and a test both scope to, and a
# rewording landing in only one of two places would silently unscope an assertion to
# the whole document.
DEFERRED_HEADER = "Deferred to a later phase"

# Every reconcile pass reads ALL of 01-claims/ -- the family is split on output, not
# on claims, which is what keeps the barrier property and is why a claims-level
# fan-out is not available as a remedy. The consequence is that a pass's input band
# is linear in the number of admitted inputs, and gate 0 is where that number is
# decided while being the one gate that reported nothing about it.
#
# Derived from `paths.STAGES` rather than typed, so a pass added later raises this
# without anybody remembering to. Filtering by name is only honest while every stage
# it selects really does read all the claims; all eight declare `claims_dir` in their
# contract's `reads`, and a test asserts exactly that, so a future `reconcile-` pass
# reading something narrower fails there rather than silently inflating a number a
# human budgets against. `reconcile-seal` is excluded because it is code and reads
# the partials, not the claims.
CLAIMS_READING_PASSES = tuple(
    stage for stage in STAGES if stage.startswith("reconcile-") and stage != "reconcile-seal"
)

# Gate 1's excluded-capability section header, named for the three above's reason:
# it is the anchor a reader and a test both scope to. What this section reports is
# reported twice more and both times too late -- `seal_score` writes one
# `unreachable` hole per undrivable cell (rounds.py:1343-1361, `seal_score`'s
# `undrivable`/`injected` block), read at gate 2, and
# `emit` names one capability per instance at stage 06 (emit_harbor.py:101-108,
# `to_contract`'s `unbound` closure) -- so what
# this listing has over both is that gate 1 precedes propose, and a reader here can
# still act. The design's paired `check-refs` finding was removed in 11a6c25 for a
# different reason than timing, and the two must not be conflated: a `1` from
# `check-refs` tells the orchestrator to spend its one repair attempt on a stage,
# and no re-dispatch adds a binding `rb-reconcile-capabilities` was told to leave
# off rather than guess -- so the finding miscategorised its own condition. Its
# running before this gate is what would have made that fatal rather than merely
# wrong: derived from A3 and A4, never observed, since no orchestrated run was
# dispatched against an unbound world model to watch the halt.
#
# "not drivable" rather than "not bound to an agent tool": an artifact binding to
# output types of the run's target pack is drivable too, so the header names the
# rule and not one kind of binding.
EXCLUDED_HEADER = "Capabilities excluded from the denominator (not drivable)"

# Gate 1's services section header, named for the four above's reason: it is the
# anchor a reader and a test both scope to, and an unscoped assertion here is
# measurably free -- `api-json` is a locator in this section *and* the first row of
# the claim-utilisation block above it, and `01-services.json` is a read-coverage
# row, so `"api-json" in text` passes against a brief with no services section at
# all. Deliberately not the bare word "Services": that is the word the section is
# found by, and a one-word anchor is satisfiable by any sentence containing it.
SERVICES_HEADER = "Services a simulator would stand in for"

# The waiver block's two anchors, named for the five above's reason. This one has a
# measurement of its own: pinning the unreadable notice's prose in the test made a
# meaning-preserving reword ("could not be read" -> "is unreadable") fail it, which
# is the phrase-pin failure this repository has already taken once. Both are
# rendered from here and asserted against from here, so a reword lands in one place.
WAIVERS_HEADER = "Waivers in force"
WAIVERS_UNREADABLE = "Waivers: waivers.json could not be read."

# Gate 3's calibration block and the three lines it prints beside or in place of the
# instance lines. Named here for the reason the constants above give: a reader and a
# test both use them, so a reword lands in one place. The block is printed only on a
# run with an artifact scenario (_calibration_lines).
CALIBRATION_HEADER = "Calibration verdicts"
CALIBRATION_NOT_RUN = (
    "calibration not run: 05-calibration/ is not a directory; `rubrica calibrate --run` "
    "writes a verdict for each active artifact instance"
)
# check-refs, not `validate --stage`: the file that cannot be read may be a verdict,
# an instance file or a pack file that a verdict records. check-refs reads all of
# them (refs.check_calibration), and it names the file when it stops.
CALIBRATION_UNREADABLE = (
    "a calibration verdict, or a file it records, could not be read -- `rubrica check-refs` "
    "names the defect"
)
CALIBRATION_REJECTED = "Rejected as failed_calibration:"

# Gate 4's texts: what a run with no artifact scenario gets, what a run with no
# trials report gets, the headers of its parts, the line of a ruling a fix spent and
# the lines of the fixes part, the line that takes the place of two parts and the
# one that takes the place of all of them, the line for a dataset that is out of
# date, what a task defect asks for, and the closing line. Named here for the reason
# the constants above give: a reader and a test both use them, so a reword lands in
# one place.
GATE_4_NONE = "This run has no artifact task, so it has no gate 4."
# One path for each --runs, as argparse takes it: `--runs a b` is exit 2.
GATE_4_NO_TRIALS = (
    "No real runs are imported yet. Gate 4 needs the harness to run each case of "
    "06-dataset/, then rubrica smoke --run {root} --runs FOLDER, with one --runs for each "
    "run folder, or one for a folder that holds them."
)
RULINGS_HEADER = "Rulings in force"
# A cause whose ruling in force a passed fix answered (rulings.standing), in
# check-refs' words for it (refs.check_rulings, rule 3).
RULING_SPENT = "no ruling since its fix (the fix answered task_defect: {reason})"
FIXES_HEADER = "Fixes"
# One line per fix record (_fix_lines), by its state (fixes.state). A failed fix asks
# for its task's removal (rulings.task_defects). When that removal would remove the
# run's last artifact task, no command can make it yet, which check-refs says too
# (refs.check_rulings, rule 6c); once the task is no longer active, the removal is
# done.
FIX_OPEN = "{sid}: open since {stamp}; answers {causes}"
FIX_PASSED = "{sid}: passed at {stamp}; changed {changed}, removed {removed}"
FIX_FAILED = "{sid}: failed at {stamp}: {problem}; to be removed"
FIX_FAILED_LAST = (
    "{sid}: failed at {stamp}: {problem}; to be removed, but " + rulings.LAST_TASK_CLAUSE
)
FIX_FAILED_REMOVED = "{sid}: failed at {stamp}: {problem}; removed"
# The end of a fix line, a passed one's too, once its task is no longer active.
FIX_REMOVED = "; removed"
UNTRIED_HEADER = "Tasks that need real runs"
OPEN_FINDINGS_HEADER = "Open gate-4 findings"
TRIALS_UNREADABLE = (
    "07-trials.json is not a readable trials report; the open findings below name it."
)
# check-refs, as in CALIBRATION_UNREADABLE: it reads the same trials files
# (refs.gate_4_findings) and names the one it stops on.
TRIALS_FILE_UNREADABLE = (
    "{where} could not be read -- `rubrica check-refs --run {root}` names the defect."
)
# For refs.check_dataset's findings, which gate 4's findings leave out: the console's
# emit and smoke steps hold that state, and rb-orchestrate emits and smokes again on a
# 06-dataset line. A reader of this brief still needs to know the gate cannot pass.
GATE_4_DATASET_OUT_OF_DATE = (
    "06-dataset/ is out of date; run rubrica emit --run {root} --format aeh and rubrica "
    "smoke --run {root} again before gate 4."
)
# After the rule command: what a task_defect asks for (rulings.task_defects), with
# the steps check-refs names for a fix (refs.check_rulings, rule 6).
GATE_4_FIX = (
    "A task ruled a task defect gets one fix, started by rubrica fix-start --run {root} "
    "--scenario SID, made by an rb-instantiate dispatch with RUBRICA_FIX=1 and checked by "
    "rubrica fix-check --run {root} --scenario SID; a ruling with --remove removes it with "
    "no fix, and a second task defect, or a fix that fails its check, removes it."
)
# Printed only when no gate-4 finding is open and 06-dataset/ is not out of date.
GATE_4_PASSES = (
    "No gate-4 finding is open: gate 4 passes with a `human gate 4: <note>` line in "
    "decisions.md, in a human's words."
)


def gate_brief(run: RunPaths, gate: int) -> str:
    """Plain text (a human reads this, not a machine), never JSON."""
    if gate not in GATES:
        raise UsageError(f"unknown gate {gate!r}; expected one of {GATES}")
    return {0: _gate_0, 1: _gate_1, 2: _gate_2, 3: _gate_3, 4: _gate_4}[gate](run)


def _quietly(path):
    """The document at `path`, or None. A malformed or absent artifact is some
    other command's finding to report (validate's, check-refs'); duplicating
    that here would double-count the same defect and, worse, would make a
    report crash instead of stating what it could not read."""
    return read_json_or_none(path, quiet=True)


def _presence(path) -> str:
    """Whether `path` is "absent", "present" or "unknown", without reading it.

    `_quietly` returns None for a missing file, a locked one and broken JSON
    alike, so a brief that branched on None alone told a reader holding a
    malformed `03-coverage/latest.json` that it was absent -- while `validate`
    named the defect. That is the wrong question to hand a human: "run the stage"
    rather than "repair what the stage wrote". `Path.is_file()` is not enough to
    split the two either, because it answers False when a locked parent folder
    stops `stat` from looking, which would turn "could not be read" back into
    "absent". So `stat` is called directly and only a not-found error counts as
    absence; any other OS error is "unknown", which the caller renders as
    unreadable. Never raises: this is a report, not a gate.
    """
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return "absent"
    except OSError:
        return "unknown"
    return "present"


def _unreadable_line(name: str, presence: str, stage: str) -> str:
    """The wording for a document that is on disk (or may be) and was not read.

    Shared so gates 1 and 2 say it the way gate 0 already does, naming the
    `validate` run that reports the actual defect rather than restating it here,
    where it would be counted twice.
    """
    where = "is present but could not be read" if presence == "present" else "could not be read"
    return f"{name} {where} -- `rubrica validate --stage {stage}` names the defect"


def _mapping(value) -> dict:
    """`value` if it is a dict, else `{}`.

    The `x.get("y") or {}` idiom this replaces substitutes only on a *falsy*
    value, so a truthy non-dict -- `"objective_review": "nope"`,
    `"capability_matrix": "x"` -- reached `.get` and raised AttributeError.
    Measured at gates 0, 1 and 2, all three at exit 1.
    """
    return value if isinstance(value, dict) else {}


def _count(value) -> int:
    """`value` if it is an integer, else 0 -- for a field this module *sums*.

    `_dicts`' and `_mapping`'s sibling, and the one whose absence does not fail
    cleanly: a comparison against a string reports, but `sum` over one raises
    `TypeError: unsupported operand type(s) for +: 'int' and 'str'`. Measured in
    refs.check_input_dispositions with `"cited": "2"` in 01-outcomes.json, at
    exit 1 with one fabricated `[internal]` finding that loses every real finding
    in the run; here the loss would be the whole gate-1 brief.

    Counting the malformed value as 0 makes the rendered total disagree with the
    file, which is deliberate and is the softer of the two failures: the
    disagreement is recoverable by reading the artifact, and layer 1 rejects the
    non-integer by name (`inputs-seen-0.1.json` requires an integer) while
    check_input_dispositions reports it against the row it sits on.

    One JSON type slips through as itself rather than as 0: `isinstance(True, int)`
    is True in Python, so `"cited": true` sums as 1. Left alone deliberately --
    narrowing it would put a `bool` special case in a guard whose whole job is to
    not be interesting, and layer 1 rejects the boolean either way.
    """
    return value if isinstance(value, int) else 0


def _cell_counts(
    world: dict, *, output_types: frozenset[str] = frozenset()
) -> tuple[int, int] | None:
    """(drivable, declared) distinct capability x outcome-class cells, or None.

    None means "could not be counted", and the caller says so rather than
    printing a number it does not have. `refs._cells` and `refs.drivable_cells`
    are the two functions in this module's reach that index unguarded, and every
    shape a hand-edit at gate 1 produces reaches them. Measured: `"capabilities":
    "nope"` raises `AttributeError: 'str' object has no attribute 'get'` out of
    both, a capability with no `id` raises `KeyError: 'id'` out of `_cells`, and
    `"outcome_classes": "x"` raises `TypeError: string indices must be integers`
    out of `_cells`. Any one of them would take `gate-brief --gate 1` to exit 1 on
    a readable run with a fabricated `[internal]` finding, which is exactly the
    breach `_dicts` and `_mapping` exist to have closed.

    Guarded here rather than in `refs`: those two are a *checker's* readers, and
    `check_world_model` recomputing the denominator over a malformed document
    should raise into `validate`'s territory rather than quietly count less. It is
    this report that is forbidden to fail, so the guard belongs on this side of
    the call, and `rubrica validate --stage reconcile-seal` is what names the
    defect a None here stands for.
    """
    try:
        return len(drivable_cells(world, output_types=output_types)), len(_cells(world))
    except Exception:  # deliberate, matching _quietly's reasoning
        return None


# The classes a capability falls into, in the order every surface prints them.
# The labels are the reader's wording, not field names, because gate 2 and the
# run summary print them as-is. Three are the classes of a tool binding, which
# every run had before artifact and system bindings existed; the other three are
# for those two kinds. Every surface prints the three old classes always and a
# new one only when a capability is in it, so a tool-only run's text does not
# change (see `drivability_counts`).
DRIVABLE = "drivable (bound to an agent tool)"
ARTIFACT = "drivable (bound to a target-pack output type)"
OFF_TOOL = "bound, but not to an agent tool"
OFF_PACK = "bound to an artifact type, but not to a target-pack output type"
SYSTEM = "system (an endpoint or function the agent cannot call)"
UNBOUND = "unbound (no binding.tool)"
DRIVABILITY_CLASSES: tuple[str, ...] = (DRIVABLE, ARTIFACT, OFF_TOOL, OFF_PACK, SYSTEM, UNBOUND)
# The classes whose cells are in the denominator.
DRIVABLE_CLASSES: tuple[str, ...] = (DRIVABLE, ARTIFACT)
# The classes a tool-only run has, which every surface prints even at zero.
_TOOL_CLASSES: tuple[str, ...] = (DRIVABLE, OFF_TOOL, UNBOUND)
# What gate 1, gate 2 and the run summary print in place of the artifact-bound
# capabilities when the run's target pack is not usable (refs.pack_not_usable).
# Not OFF_PACK: their types may be output types of the pack, and the action is a
# repair of the pack, not an edit of 01-world-model.json. check-refs names the
# cause, so this line points there.
PACK_NOT_USABLE_LINE = (
    "the run's target pack is not usable (check-refs names why, against the manifest or "
    "00-pack/), so no artifact capability is counted"
)


def _drivability_class(
    cap: dict, tools: set[str] | None, *, output_types: frozenset[str] = frozenset()
) -> str:
    """Which of `DRIVABILITY_CLASSES` one capability is in.

    The one spelling of the split in this build: gate 1's excluded block, gate 2's
    drivability lines and the run summary's coverage section all call it, so no
    two of them can disagree about which capabilities a reader is told are out.
    The drivable half is `refs.binding_is_drivable`, the same predicate the
    denominator and `seal_score`'s injected holes use; the only thing added here
    is telling the causes apart, because the actions differ -- an unbound
    capability needs a tool added, an off-tool one needs its binding pointed at a
    tool `services` lists, and an off-pack one needs its artifact types to be
    output types of the run's target pack. A system binding is never drivable.

    `output_types` is the run's `refs.run_output_types`. Without it every
    artifact binding is off-pack.
    """
    kind = binding_kind(cap)
    if binding_is_drivable(cap, tools, output_types=output_types):
        return ARTIFACT if kind == "artifact" else DRIVABLE
    if kind == "artifact":
        return OFF_PACK
    if kind == "system":
        return SYSTEM
    if _mapping(cap.get("binding")).get("tool"):
        return OFF_TOOL
    return UNBOUND


def drivability_counts(
    world: dict, *, output_types: frozenset[str] = frozenset(), uncounted: bool = False
) -> list[tuple[str, int, int]] | None:
    """(class, capabilities, cells) for the classes a surface prints, or None.

    The classes are `DRIVABILITY_CLASSES`, in that order: the three a tool-only
    run has (`DRIVABLE`, `OFF_TOOL`, `UNBOUND`) always, even at zero, and each of
    the other three only when a capability is in it. So a tool-only run gives
    the same three rows as before the other kinds existed, and gate 2 and the
    run summary, which print these rows, print the same text.

    Cells are distinct (capability id, outcome-class id) pairs within each class,
    for `drivable_cells`' reason: a repeated id is one cell in the denominator, so
    counting array lengths would print a number no other surface agrees with. So
    on a well-formed world model the drivable cells here (`DRIVABLE` and
    `ARTIFACT`) add up to `len(drivable_cells(world, output_types=...))`.

    `uncounted` is True when the run's target pack is not usable
    (`refs.pack_not_usable`): then no artifact-bound capability is in any class,
    and the caller prints `PACK_NOT_USABLE_LINE` for them.

    None means "could not be counted", for `_cell_counts`' reason. Every read below
    is guarded already (`_dicts`, `_mapping`, `service_tool_names`' per-element
    guards), so the catch is a backstop: a report must not exit 1 with a
    fabricated `[internal]` finding on a hand-edited world model it can otherwise
    read.
    """
    try:
        tools = service_tool_names(world)
        caps: dict[str, int] = dict.fromkeys(DRIVABILITY_CLASSES, 0)
        cells: dict[str, set[tuple[str, str]]] = {c: set() for c in DRIVABILITY_CLASSES}
        for cap in _dicts(world.get("capabilities")):
            if uncounted and binding_kind(cap) == "artifact":
                continue
            klass = _drivability_class(cap, tools, output_types=output_types)
            caps[klass] += 1
            cap_id = cap.get("id")
            if not isinstance(cap_id, str):
                continue
            for oc in _dicts(cap.get("outcome_classes")):
                if isinstance(oc.get("id"), str):
                    cells[klass].add((cap_id, oc["id"]))
        return [
            (c, caps[c], len(cells[c]))
            for c in DRIVABILITY_CLASSES
            if c in _TOOL_CLASSES or caps[c]
        ]
    except Exception:  # deliberate, matching _quietly's reasoning
        return None


def drivability_lines(
    world_doc, *, output_types: frozenset[str] = frozenset(), uncounted: bool = False
) -> list[str]:
    """Gate 2's drivability block: the classes, in capabilities and cells.

    `world_doc` is whatever `_quietly(run.world_model)` returned, so None is "no
    readable world model" and is said rather than rendered as zeros -- three rows
    of 0 read as a world model that declares nothing, which is a claim about the
    target this report does not have.

    Gate 2 is where a reader approves the matrix, so the skew between what the
    matrix counts and what an agent can actually drive has to be visible there
    rather than first discovered in the emitted suite.

    `uncounted` is `drivability_counts`'. Then the artifact-bound capabilities
    are in no row, and `PACK_NOT_USABLE_LINE` follows the rows.
    """
    lines = ["Drivability (from 01-world-model.json)"]
    if not isinstance(world_doc, dict):
        lines.append("  (no readable world model; not computed)")
        return lines
    counts = drivability_counts(world_doc, output_types=output_types, uncounted=uncounted)
    if counts is None:
        lines.append("  (could not be counted; run `rubrica validate --stage reconcile-seal`)")
        return lines
    for klass, n_caps, n_cells in counts:
        lines.append(
            f"  {klass}: {n_caps} {'capability' if n_caps == 1 else 'capabilities'}, "
            f"{n_cells} {'cell' if n_cells == 1 else 'cells'}"
        )
    if uncounted:
        lines.append(f"  {PACK_NOT_USABLE_LINE}")
    return lines


def _claim_sources(run: RunPaths) -> dict[str, str]:
    """claim id -> the input id that asserted it, for every readable claims file.

    Its own walk rather than `utilisation.claim_utilisation`, which aggregates to
    cited/total per artifact and never exposes the per-claim mapping this needs.
    `_quietly` per file rather than per directory, so one malformed member costs
    its own claims and not every capability's input list -- the promise this
    module's docstring makes, that a report states what it could not read instead
    of crashing.
    """
    sources: dict[str, str] = {}
    for path in list_json(run.claims_dir):
        payload = _mapping(_quietly(path))
        artifact_id = payload.get("artifact_id")
        if not isinstance(artifact_id, str):
            # The filename is what a reader opens next, and `RunPaths.claims`
            # derives it from the artifact id -- so it is the same string on every
            # document this pipeline wrote, and a usable fallback on one it did not.
            artifact_id = path.stem
        for claim in _dicts(payload.get("claims")):
            claim_id = claim.get("id")
            if isinstance(claim_id, str):
                sources[claim_id] = artifact_id
    return sources


def _excluded_lines(run: RunPaths, world: dict) -> list[str]:
    """The `EXCLUDED_HEADER` section: what the denominator does not count.

    Why a human has to read this rather than a checker: absence of `binding.tool`
    has three causes on the one run it was measured against -- a dependency
    declaration that is not target behaviour at all, a real surface on another
    interface, and real agent-level behaviour that `binding`'s tool shape cannot
    express -- and telling them apart is semantic, which layer 2 is forbidden to
    mechanise. So this prints each capability's cells, its `operation` and the
    inputs whose claims it rests on, and lets the reader group them. Counted off
    this rendering on run-20260827-070444: 10 of the 19 excluded capabilities cite
    `pyproject-toml`, 4 of them citing nothing else, and those 4 are dependency
    declarations (`cap-ollama-backend`, `cap-openai-backend`, `cap-keycloak`,
    `cap-langchain-community`). That grouping is the actual cause of the magnitude,
    and it is visible here without this report having asserted it.
    """
    lines = [EXCLUDED_HEADER]
    capabilities = _dicts(world.get("capabilities"))
    # With a target pack that is not usable, whether an artifact-bound capability
    # is drivable is not known: run_output_types is empty, so each would read as
    # off-pack, with an action on 01-world-model.json that would not help. So
    # they get the one line, and the block goes on over the other capabilities
    # alone, as if the world model declared only those. Its counts say so
    # (`of_those`), and it prints no "NOTHING IS DRIVABLE" banner: the banner
    # says the suite has no capability coverage, and that is not known while an
    # artifact capability may be drivable once the pack is repaired. Measured
    # before: "0 of 1 capabilities declare binding.tool" and "no capability
    # coverage", on a world model of 2. A run with no artifact-bound capability,
    # or with a usable pack, never takes this branch, so its text is unchanged.
    left_out = bool(pack_not_usable(run, world))
    if left_out:
        lines.append(f"  {PACK_NOT_USABLE_LINE}")
        capabilities = [cap for cap in capabilities if binding_kind(cap) != "artifact"]
        if not capabilities:
            return lines
        world = {**world, "capabilities": capabilities}
    of_those = " that are not artifact-bound" if left_out else ""
    # `_mapping(cap.get("binding"))` rather than `cap.get("binding", {})`, for the
    # reason drivable_cells records: an explicit `binding: null` is what a
    # hand-edit at this gate produces, and the second spelling returns None and
    # raises AttributeError on the chained `.get`.
    #
    # `excluded` goes through refs.binding_is_drivable rather than a local test, so
    # this list and the denominator cannot disagree about who is out. It is split
    # by class for the banner below, which must never say "0 of N declare
    # binding.tool" of a world model where they do: on hermes run-20261110-150134
    # 117 capabilities declared one and 110 of them named an HTTP route or a
    # function rather than a tool in `services`.
    #
    # The list and the counts come from `_drivability_class`, the one spelling of
    # the split that gate 2 and the run summary also read, kept in document order.
    #
    # Each class is counted directly, never as a difference: with six classes,
    # "excluded minus unbound" would count every off-pack and system capability as
    # off-tool too. `run_output_types` once, for the class and the cell count.
    output_types = run_output_types(run)
    tools = service_tool_names(world)
    classes = [
        (cap, _drivability_class(cap, tools, output_types=output_types)) for cap in capabilities
    ]
    count = {klass: sum(1 for _, k in classes if k == klass) for klass in DRIVABILITY_CLASSES}
    excluded = [(cap, klass) for cap, klass in classes if klass not in DRIVABLE_CLASSES]
    drivable = sum(count[klass] for klass in DRIVABLE_CLASSES)
    off_tool = count[OFF_TOOL]
    off_pack = count[OFF_PACK]
    system = count[SYSTEM]
    unbound = count[UNBOUND]

    if not capabilities:
        # Never "all 0 capabilities are drivable", which is what the branch below
        # renders on an empty list: it is a claim about a surface that does not
        # exist. The two states behind that empty list are separated on `is_file`,
        # the same line the read-coverage block draws for a pass's partial, because
        # a reader acts differently on each -- a run that stopped short of the seal
        # is not the same thing as a sealed world model declaring nothing, and
        # `capabilities: []` is schema-valid (world-model-0.1.json sets no minItems).
        state = (
            "the world model declares no readable capability"
            if run.world_model.is_file()
            else "no world model yet"
        )
        lines.append(f"  ({state}; nothing to report)")
        return lines

    if not excluded:
        # Stated rather than omitted, for the reconcile sweep's reason: rendering
        # "every capability is drivable" as silence hides a strong claim.
        lines.append(f"  all {len(capabilities)} capabilities{of_those} are drivable")
    elif drivable or left_out:
        lines.append(
            f"  {drivable} of {'the ' if left_out else ''}{len(capabilities)} "
            f"capabilities{of_those} are drivable; {len(excluded)} are excluded below"
        )
        if off_tool:
            lines.append(f"  ({off_tool} of them are bound, but not to any tool in services)")
        if off_pack:
            lines.append(
                f"  ({off_pack} of them are bound to artifact types the target pack does not "
                "write as output)"
            )
        if system:
            lines.append(
                f"  ({system} of them are system bindings: an endpoint or function the agent "
                "cannot call)"
            )
    else:
        # The loudest thing this brief says, and the volume is the point: gate 1
        # precedes propose, so a reader here is the last person who can act before
        # the loop spends its rounds -- and on the one shape that halts, `goals: []`
        # with nothing bound, gate 1 is also the only place anyone can tell a world
        # model with no drivable surface from a run that converged, because the loop
        # stops before a coverage document exists. Scoped to that shape on purpose:
        # with goals present the loop runs, seal_score writes its `unreachable` holes
        # with the "declares no binding.tool" justification, and
        # summary_html._hole_reason sets those apart from the open ones -- so a gate-2
        # reader can tell the two apart as well, only later and after the spend.
        # A number in a table is not enough to make anyone look either way.
        #
        # Phrased off the binding count rather than off the cell count, which the
        # line below may not have: `_cell_counts` returns None on a malformed
        # document, and "the denominator is 0 cells" would then be a number this
        # report does not have. "No capability is bound" is computable either way,
        # and it is the premise the rest of the sentence needs.
        #
        # The "no closable holes" clause is conditional, and measured. With nothing
        # bound and `goals: []`, `propose-batches` prints "no closable holes: there
        # is no propose round to dispatch" and exits 0 -- the loop's normal terminal
        # state reached from an entirely undrivable world model. But goal holes are
        # closable independently of any binding: on the same world model with the
        # toy's two goals restored, `propose-batches` wrote `02-batches/round-1.json`
        # and the loop continued, proposing against goals with no capability surface
        # underneath. Both readings are bad and only the second is survivable, so the
        # rendering must not assert the halt as a certainty.
        #
        # Each line stays under 100 characters: a banner that wraps stops being a
        # banner. Measured at 215 on the first draft, where the closing `***` landed
        # mid-paragraph at 80 and 120 columns and everything after the first visual
        # line read as prose -- which costs exactly the loudness these lines exist
        # for. How the warning splits across them is editorial; the fence is not.
        #
        # The first line names which of the two causes it is, and both when both
        # apply, because the actions differ: an unbound capability needs a tool
        # added, a bound one needs its binding pointed at a tool `services` lists
        # (or `services` corrected). "0 of N declare binding.tool" is printed only
        # when it is true.
        #
        # An off-pack or a system capability is a cause of its own, with its own
        # action, and the three tool-run sentences cannot say it. So when one is
        # present the first line says nothing is drivable and one line per class
        # follows, with the class's own label and its count. A tool-only run never
        # takes that branch, so its banner is the same as before.
        if off_pack or system:
            lines.append(
                f"  *** NOTHING IS DRIVABLE: 0 of {len(capabilities)} capabilities are "
                "drivable, by class: ***"
            )
            lines.extend(
                f"  ***   {klass}: {count[klass]} ***"
                for klass in DRIVABILITY_CLASSES
                if klass not in DRIVABLE_CLASSES and count[klass]
            )
        elif not off_tool:
            lines.append(
                f"  *** NOTHING IS DRIVABLE: 0 of {len(capabilities)} capabilities declare "
                "binding.tool. ***"
            )
        elif not unbound:
            lines.append(
                f"  *** NOTHING IS DRIVABLE: all {len(capabilities)} capabilities are bound, "
                "but not to any tool in services. ***"
            )
        else:
            # Two lines, because one runs past 100 characters at three-digit counts.
            lines.append(
                f"  *** NOTHING IS DRIVABLE: {off_tool} of {len(capabilities)} capabilities "
                "are bound, but not to any tool in services; ***"
            )
            lines.append(f"  *** the other {unbound} declare no binding.tool at all. ***")
        lines.append(
            "  *** No cell is drivable, so no scenario can exercise a capability against "
            "the target. ***"
        )
        lines.append(
            '  *** If nothing else is closable either, propose-batches exits 0 with "no '
            'closable holes". ***'
        )
        lines.append(
            "  *** That is NOT a converged run: the suite it leads to has no capability "
            "coverage. ***"
        )

    counts = _cell_counts(world, output_types=output_types)
    if counts is None:
        lines.append(
            "  (the capability x outcome-class cells could not be counted; run "
            "`rubrica validate --stage reconcile-seal`)"
        )
    else:
        drivable_count, declared = counts
        lines.append(
            f"  {drivable_count} of {declared} capability x outcome-class cells "
            f"{'of those capabilities ' if left_out else ''}count toward the denominator"
        )

    if not excluded:
        return lines

    source = _claim_sources(run)
    for cap, klass in excluded:
        raw_id = cap.get("id")
        # Rendered as an absence rather than as `None`: a row reading "None" reads
        # as an id, and layer 1 is what names a capability with no id.
        cap_id = raw_id if isinstance(raw_id, str) else "(no id)"
        # Distinct ids, matching what the denominator counts -- a repeated
        # outcome-class id is one cell there, so counting the array's length here
        # would print a number no other surface agrees with.
        cells = len(
            {oc["id"] for oc in _dicts(cap.get("outcome_classes")) if isinstance(oc.get("id"), str)}
        )
        inputs = sorted(
            {
                source[claim_id]
                for claim_id in _as_list(cap.get("claims"))
                if isinstance(claim_id, str) and claim_id in source
            }
        )
        operation = cap.get("operation")
        lines.append(
            f"  {cap_id}  {cells} {'cell' if cells == 1 else 'cells'}  [{', '.join(inputs) or '?'}]"
        )
        lines.append(f"    {operation if isinstance(operation, str) else '(no operation)'}")
        # The bound name is printed for an off-tool capability, because it is the
        # thing a reader corrects: without it "excluded" reads as "unbound". The
        # same for an off-pack capability's types and a system binding's name.
        binding = _mapping(cap.get("binding"))
        if klass == OFF_PACK:
            names = ", ".join(repr(name) for name in _as_list(binding.get("artifact_types")))
            lines.append(
                f"    bound to artifact types {names or '(none)'}; not every one is an output "
                "type of the run's target pack"
            )
        elif klass == SYSTEM:
            name = binding.get("name")
            shown = repr(name) if isinstance(name, str) else "(no name)"
            lines.append(f"    a system binding to {shown}, which the agent cannot call")
        elif binding.get("tool"):
            lines.append(f"    bound to {binding['tool']!r}, which is not a tool in services")

    # The action, named where the only person who can still take it is reading.
    # emit_harbor.py's late report is the other place that names it, and it names the same
    # two fields; this one has to add what does *not* work, because the natural
    # reading of any finding in this pipeline is "re-dispatch the stage". The two
    # tool fields are named only when a tool class is out: an off-pack or a system
    # capability has a binding of its own kind, which adding binding.tool would
    # replace, and its own action line below.
    if off_tool or unbound:
        lines.append(
            "  Acting on this means editing 01-world-model.json: add binding.tool and "
            "binding.fixed_args to the capability, or accept the reduced surface and record "
            "that as a decision (rubrica decide)."
        )
    else:
        lines.append(
            "  Acting on this means editing 01-world-model.json, or accepting the reduced "
            "surface and recording that as a decision (rubrica decide)."
        )
    if off_tool:
        lines.append(
            "  For a capability bound to something that is not a tool in services, point "
            "binding.tool at the exact name of a tool services lists, or correct services."
        )
    if off_pack:
        lines.append(
            "  For a capability bound to artifact types, bind it only to output types of the "
            "run's target pack (00-pack/target.json), or correct the pack."
        )
    if system:
        lines.append(
            "  A system binding is never drivable: bind the capability to an agent tool or to "
            "output types of the run's target pack, or accept the reduced surface."
        )
    lines.append(
        "  Re-dispatching a reconcile pass will not add a binding -- "
        "rb-reconcile-capabilities is told to leave it off rather than guess a tool name."
    )
    return lines


# 78 rather than 80: the two spare columns are what keep a line off the right edge
# of a terminal exactly 80 wide, where a character in the last column makes some
# terminals wrap and others truncate. Named once because two renderers below fold
# against it, and a section whose prose and whose lists disagreed about the width
# would read as two sections.
_FOLD_WIDTH = 78


def _fold(text: str, indent: str, hang: str) -> list[str]:
    """`text` folded to `_FOLD_WIDTH`, first line under `indent` and the rest `hang`.

    Folded mechanically rather than hand-broken into one `append` per line, and that
    is a measurement rather than a preference: the first draft of the services
    caveat below was hand-broken, and it split the phrase "absence of evidence"
    across a line end -- which left the section carrying the caveat while a reader
    (and the assertion standing in for one) scanning for the phrase found nothing.
    Hand-breaking also renders raggedly, and a paragraph whose lines end at 80 and
    61 alternately reads as a list of fragments.

    `break_long_words=False` with `break_on_hyphens=False` so a single long token
    overflows intact: a tool name split across two lines is not the tool's name, and
    a reader copying it would copy something the target does not have.
    """
    return textwrap.wrap(
        text,
        width=_FOLD_WIDTH,
        initial_indent=indent,
        subsequent_indent=hang,
        break_long_words=False,
        break_on_hyphens=False,
    )


def _wrapped(label: str, values: list[str]) -> list[str]:
    """`    label: a, b, c`, folded onto hanging continuation lines."""
    if not values:
        return [f"    {label}: (none)"]
    return _fold(f"{label}: {', '.join(values)}", "    ", "      ")


def _waiver_lines(run: RunPaths) -> list[str]:
    """The waivers in force, or [] when there are none.

    Shown at every gate rather than only at the one where the waiver was
    written: a waived finding is a standing ruling, and a reader at gate 3 has
    as much reason to re-read it as the person who recorded it at gate 1. It
    also changes how every number below it reads -- a clean `check-refs` on a
    run carrying a waiver is clean *because a human said so* -- which is why it
    leads every gate after gate 0 rather than sitting beneath the content it
    qualifies.
    Gate 0 is the exception and renders it under the verdict: this module's
    docstring carries the measurement, and `_gate_0` the comment.

    Read through `_quietly`'s reasoning rather than `waivers.load`'s, and that
    is the one deliberate divergence from every other consumer of this file.
    `load` schema-validates and raises, which becomes an exit 2; here that would
    make a report into a second gate. A malformed `waivers.json` is
    `check-refs`' exit 2 to raise, and it will raise it on the same run.
    """
    doc = _quietly(run.waivers)
    if doc is None:
        # Absent is the common case and silent. Present-but-unparseable is not:
        # this is the one artifact in a run a human is invited to hand-edit, and
        # `_quietly` cannot tell a reader with a broken waiver anything at all.
        #
        # Narrowly the unparseable case, and not a general rule that a reader is
        # always told why a section is missing -- the code does not do that, on
        # purpose. A file that parses and holds the wrong shape (a top-level
        # array, `"waivers": "oops"`, a list of strings) renders no section at
        # all, because `_dicts` drops what it cannot read; `check-refs` raises
        # exit 2 on the same file, which is what names the shape. Saying more
        # here would be this report inventing a finding.
        return [WAIVERS_UNREADABLE, ""] if run.waivers.exists() else []
    entries = _dicts(_mapping(doc).get("waivers"))
    if not entries:
        return []
    # Computed once outside the loop: remedy_choices() rebuilds a tuple from
    # paths.STAGES on every call, and a run may carry many waivers.
    choices = remedy_choices()
    lines = [f"{WAIVERS_HEADER}: {len(entries)}"]
    for entry in entries:
        remedy = entry.get("remedy", "?")
        if remedy == "none":
            # `none` is the ruling that nothing should change, and it must not
            # read like a deferral to a stage that still owes work.
            gloss = "accepted; no artifact should change"
        elif remedy in choices:
            gloss = f"remedy {remedy}"
        else:
            # A stage renamed after the waiver was written, or a hand-edit.
            # Marked here rather than refused by `load`, because rejecting it
            # would turn cosmetic staleness into an exit 2 on every later check
            # of a run whose suppression -- keyed on (check, subject) -- was
            # never affected by it. `rubrica waive` validates it on write; this
            # is the read-side net, and a stale pointer a reader cannot see is
            # worse than one they can.
            gloss = f"remedy {remedy} (not a known stage)"
        lines.append(
            f"  {entry.get('id', '?')} {entry.get('check', '?')}/"
            f"{entry.get('subject', '?')} -- {gloss}"
        )
        lines.extend(_fold(str(entry.get("reason", "")), "    ", "    "))
    lines.append("")
    return lines


def _joined(prefix: list[str], body: str) -> str:
    """A header block, then one paragraph of prose, as one document.

    `_gate_0`'s two triage early returns compose their whole output from a header
    and a sentence, and the waiver block now has to sit between them. The prose
    keeps its own trailing newline, so with no waivers this produces the byte
    sequence the f-strings it replaced produced -- which is what lets the existing
    assertions on those two messages stand unchanged.
    """
    return "\n".join([*prefix, body])


def _service_lines(run: RunPaths) -> list[str]:
    """The services a simulator would stand in for, and what is known about each.

    Reads `01-services.json` rather than the assembled world model, for the reason
    the reconcile sweep reads `01-subjects.json`: this report points at the parts,
    and a reader whose next action is to correct a grouping edits the part. The seal
    folds the array in verbatim, so the two agree by construction until a human edits
    one -- and after that edit the part is the file that matters, because
    `synthesise-interfaces` re-derives the documents from it and not from the seal.

    Every member is guarded, not just the containers. `{"services": ["nope"]}` is
    readable JSON and precisely what a hand-edit at this gate produces, and three
    measured instances in this module turned that shape into a `TypeError` escaping
    as a fabricated `[internal]` finding against a run that was fine -- so the
    containers go through `_mapping`, `_dicts` and `_strings`, and every scalar is
    `isinstance`-checked at the point it is rendered.

    No number in this section is recomputed, because there is none to recompute: it
    renders a judgment. The one thing it derives is whether a document exists, and it
    asks `is_file` rather than reading a path out of a field -- there is no path field
    anywhere to drift out of agreement with the directory.
    """
    part = _mapping(_quietly(run.services_part))
    # The id guard is applied here rather than inside the loop, and the placement is
    # what makes it load-bearing: a member without an id is not a service this report
    # can render at all -- the document path is derived from the id, so there is no
    # interface row to print and no file for a reader to open next -- and dropping it
    # *before* the emptiness test below is what lets that test say "no service this
    # report could read" instead of rendering `None:` as though it were an id.
    # Measured: with the guard inside the loop, `{"services": [{"tools": "nope"}]}`
    # rendered the section's prose around no service rows at all, and moving the guard
    # here was the difference between a stated absence and a caveat about nothing.
    # Layer 1 names the defect itself -- `world-model-0.1.json`'s `service` requires
    # `id` -- and `rubrica validate --stage reconcile-services` is the command for it.
    services = [
        service for service in _dicts(part.get("services")) if isinstance(service.get("id"), str)
    ]
    lines = [SERVICES_HEADER]

    if not services:
        # The two states separated on `is_file`, the line the excluded block and the
        # read-coverage block both draw, and for their reason: a reader acts
        # differently on each. No pass having run is the ordinary shape of a target
        # that declares no tools and is explicitly not a finding -- the seal omits the
        # key rather than writing `[]`, because an empty array asserts that a pass
        # looked. A part that is present and yields nothing is a defect, and `rubrica
        # validate --stage reconcile-services` is what names it.
        if run.services_part.is_file():
            lines.append(
                "  (none rendered; 01-services.json is present but unreadable, or "
                "declares no service this report could read)"
            )
        else:
            lines.append(
                "  (none recorded; no services pass has run -- the ordinary shape of a "
                "target that declares no tools, and not a finding)"
            )
        return lines

    # Above the signal lines it qualifies, not below them. A caveat about how to read
    # a line has to be readable *before* the line: a reader who finds the one service
    # they came for stops there, so a footnote under the last service is a footnote
    # that reader never sees -- and the misreading it guards against is the dangerous
    # direction, since uncertainty about containment must never read as containment.
    lines.extend(
        _fold(
            "A signal is evidence, never a verdict: no containment field exists "
            "anywhere, because a tool that looks self-contained but holds a hidden "
            "call passes in the lab and fails in production. So "
            "`no_outward_evidence_found` states absence of evidence, and its locator "
            "names what was read -- which is why it renders below as `read:` where "
            "every other kind renders as `at:`. Three of the five signal kinds need a "
            "source file to see, and only Python source is parsed into structure here, "
            "so a short list is not reassurance that a tool stays inside the process.",
            "  ",
            "  ",
        )
    )
    lines.append("")

    for service in services:
        # Narrowed by the comprehension above, so this is a `str` -- asserted by
        # construction rather than re-checked, since a second guard here would read as
        # though the first one might not have held.
        service_id = service["id"]
        statement = service.get("statement")
        shown_statement = (
            statement if isinstance(statement, str) and statement else "(no statement)"
        )
        # Folded, like the tools row below and for its reason: measured, a statement of
        # 67 characters -- unremarkable for one written by the pass -- put this row at
        # 82 columns. Folding re-flows whitespace and changes no word, which is the
        # distinction that matters for prose a stage wrote: this section selects and
        # relabels, it never rewrites. The continuation hangs at four so it sits under
        # the statement rather than under the next service id, and it cannot be
        # mistaken for one of the field rows at that indent because every one of those
        # opens with a label and a colon.
        lines.extend(_fold(f"{service_id}: {shown_statement}", "  ", "    "))

        # The grouping evidence, because the grouping is the judgment in this section
        # a human at this gate is better placed to rule on than the pass was, and this
        # is what they would rule on. Stated as an absence when there is none: the
        # field is optional, and an omitted line would read as a grouping made on
        # evidence the reader simply cannot see rather than on none.
        evidence = _strings(service.get("grouping_evidence"))
        lines.append(f"    grouped by: {', '.join(evidence) if evidence else '(nothing cited)'}")

        tools = _dicts(service.get("tools"))
        names = [tool.get("name") for tool in tools if isinstance(tool.get("name"), str)]
        # Wrapped, because this is the one field in the section whose length grows
        # with the target rather than with a stage's prose: a service registering
        # twenty tools renders one line no terminal shows the end of, and the end is
        # where the tool a reader came looking for would be.
        lines.extend(_wrapped("tools", names))

        for tool in tools:
            disagreement = tool.get("schema_disagreement")
            if isinstance(disagreement, str) and disagreement:
                # Surfaced rather than summarised: the pass picked one of two input
                # schemas for this tool, the pick is what the request body of the
                # synthesised operation carries, and it is the judgment a human at
                # this gate is best placed to overturn.
                name = tool.get("name")
                # Folded for the service row's reason: this carries a sentence the pass
                # wrote about the losing claim, and measured at 91 columns on a
                # perfectly ordinary one.
                lines.extend(
                    _fold(
                        f"{name if isinstance(name, str) else '(unnamed tool)'}: "
                        f"schemas disagreed -- {disagreement}",
                        "    ",
                        "      ",
                    )
                )

        signals = _dicts(service.get("signals"))
        if not signals:
            # Stated, on the reconcile sweep's argument: a service with no signals at
            # all is the strongest claim this section can carry and the one under most
            # pressure to be read as reassurance, so rendering it as silence is the one
            # thing that must not happen here. Schema-invalid (`minItems: 1`) and so
            # reachable only by hand-edit -- which is exactly who reads this page.
            lines.append("    signals: (none recorded -- nothing here says anyone looked)")
        for signal in signals:
            kind = signal.get("kind")
            if not isinstance(kind, str):
                continue
            locator = signal.get("locator")
            # `read:` for the absence signal and `at:` for every other kind, which is
            # the distinction `world-model-0.1.json`'s `signal` draws in prose: the
            # absence signal's locator names what was read, the others name where
            # something was seen. Rendered rather than explained, because the two
            # readings lead a human to opposite conclusions about one string and the
            # caveat above is a sentence a reader may skip.
            label = "read" if kind == "no_outward_evidence_found" else "at"
            shown_locator = locator if isinstance(locator, str) and locator else "?"
            # Folded, not split into two rows, and the difference is the point: a
            # locator can be a path with a line number and measured past the bound on an
            # ordinary one, but a signal whose kind sits on one structural row and whose
            # locator sits on another is an assertion separated from its evidence --
            # which is the shape this section exists to avoid. A continuation at six is
            # visibly part of the row above; a sibling at four is not.
            lines.extend(_fold(f"signal: {kind} ({label}: {shown_locator})", "    ", "      "))

        # `is_safe_segment` first, then `run.interface`, following `check_inputs`'
        # handling of `stored_as`: `run.interface` joins through `safe_segment`, which
        # raises `UnsafeSegment`, which `cli.py` maps to exit 2 -- a report is
        # forbidden that, and a service id like "../etc" is a plausible thing for a
        # confused stage or a hand-edit to leave in this file.
        if not is_safe_segment(service_id):
            shown_document = "-- the service id is not a usable filename, so none was written"
        elif run.interface(service_id).is_file():
            shown_document = f"01-interfaces/{service_id}.json"
        else:
            # A stated absence rather than a blank, matching how this module already
            # renders an absent partial: an empty cell reads as "not checked" where a
            # reader needs "checked, and there is none". `synthesise` creates this
            # directory even for an empty service list, so the directory existing is
            # not evidence that any document does -- the question has to be asked of
            # the file.
            shown_document = "-- not synthesised"
        lines.append(f"    interface: {shown_document}")
        lines.append("")

    # The boundary of this step, stated to the person at the gate rather than left to
    # be discovered. A human who records a selection and expects the run to narrow has
    # been misled by a report that showed them services and stayed silent about what
    # happens next -- and `rubrica decide` is named because putting the ruling on the
    # record is the one action that does work here.
    lines.extend(
        _fold(
            "Nothing in this run reads a decision about these services: no stage reads "
            "a selection, and coverage does not narrow from one. `rubrica decide` puts "
            "a correction on the record for whichever run acts on it.",
            "  ",
            "  ",
        )
    )
    return lines


def _disposition_parts(run: RunPaths) -> tuple[list[dict], list[str]]:
    """Every readable `00-dispositions/<slice>.json`, and the slice ids whose
    part is present but could not be read.

    The parts are the only place the surfaces the fan-out *observed* exist:
    `triage-seal` copies `objective_review` from `00-objective.json` and the
    deficiencies from `00-audit.json`, and carries neither
    `predicted_surface_count` nor any part's `observed_surfaces` into the
    sealed record. So section 4.1's divergence can only be rendered by reading
    back what the members wrote, which is why gate 0's brief reads a staged
    artifact at all.

    The *directory* listing is deliberately not guarded: `list_json` raises
    `UsageError` on an unreadable directory and `cli.py` maps that to exit 2,
    which is this module's docstring's own line between "a readable run's
    content" (always exit 0, absence stated) and "a run directory that cannot
    be read at all". `claim_utilisation` over `01-claims/` and `_gate_3` over
    `05-verdicts/` are the two existing reports doing exactly this, and a third
    spelling of the same decision is how one of them would eventually get it
    wrong. An individual unreadable part *file* is the tolerated case, and it
    is the one a real run produces.
    """
    unreadable: list[str] = []
    parts: list[dict] = []
    for path in list_json(run.dispositions_dir):
        document = _quietly(path)
        if isinstance(document, dict):
            parts.append(document)
        else:
            unreadable.append(path.stem)
    return parts, unreadable


def _divergence_lines(run: RunPaths) -> list[str]:
    """Section 4.1's predicted-vs-observed surface divergence.

    The observed total is computed the way `rb-triage-audit`'s Method computes
    it -- every predicted surface with at least one admitted candidate anywhere
    in the parts, plus every distinct `observed_surfaces` entry any part
    reported. Deliberately not a simpler count: a human reading a shortfall
    here and then reading the audit's deficiencies must see the same
    arithmetic, and two definitions of "observed" in one gate's reading surface
    would make the brief and the record it summarises disagree about a number
    that is supposed to be the same number.
    """
    lines = [DIVERGENCE_HEADER]
    objective = _mapping(_quietly(run.objective))
    parts, unreadable_parts = _disposition_parts(run)

    admitted: set[str] = set()
    for part in parts:
        for entry in _dicts(part.get("dispositions")):
            candidate_id = entry.get("candidate_id")
            if entry.get("disposition") == "admit" and isinstance(candidate_id, str):
                admitted.add(candidate_id)

    # A surface's name is what a human reads it by, so an unnamed one renders
    # as "?" rather than being dropped: dropping it would silently lower the
    # predicted total the reader is asked to compare against.
    predicted_names: list[str] = []
    confirmed: list[str] = []
    unconfirmed: list[str] = []
    for surface in _dicts(_mapping(objective.get("objective_review")).get("surfaces")):
        name = surface.get("name")
        name = name if isinstance(name, str) else "?"
        predicted_names.append(name)
        evidence = _strings(surface.get("evidence"))
        (confirmed if any(cid in admitted for cid in evidence) else unconfirmed).append(name)

    # Names already predicted are not counted twice. `observed_surfaces` is
    # specified as what a member saw that the prediction did *not* name, but a
    # member that restates a predicted surface is schema-legal, and counting it
    # would manufacture a surplus out of agreement.
    seen = set(predicted_names)
    surplus: list[str] = []
    for part in parts:
        for surface in _dicts(part.get("observed_surfaces")):
            name = surface.get("name")
            name = name if isinstance(name, str) else "?"
            if name not in seen:
                seen.add(name)
                surplus.append(name)

    predicted_count = objective.get("predicted_surface_count")
    # The document's own number, not len(predicted_names): they are supposed to
    # agree, `refs.check_objective` is what says so, and rendering the recorded
    # value is what lets a human see them disagree.
    shown = predicted_count if isinstance(predicted_count, int) else "?"
    observed = len(confirmed) + len(surplus)
    lines.append(f"  predicted by the objective pass from the corpus map: {shown}")
    lines.append(
        f"  observed by the fan-out across {len(parts)} disposition "
        f"part{'s' if len(parts) != 1 else ''}: {observed}"
    )
    lines.append(
        f"  predicted, but confirmed by no admitted candidate in any part ({len(unconfirmed)}): "
        + (", ".join(unconfirmed) if unconfirmed else "(none)")
    )
    lines.append(
        f"  observed in a slice and never predicted ({len(surplus)}): "
        + (", ".join(surplus) if surplus else "(none)")
    )
    lines.append(
        "  A shortfall is a loss -- a surface the map expected that nothing any slice ruled "
        "on confirmed -- and `rb-triage-audit` records it as a deficiency. A surplus is not: "
        "`predicted_surface_count` was a prediction against exactly this comparison, never a "
        "target the fan-out was meant to hit, so a surplus reads as how well the map described "
        "the corpus."
    )
    if not run.objective.is_file():
        lines.append(
            "  (00-objective.json is absent -- `triage-objective` has not run for this run, "
            "so there is no prediction to compare against)"
        )
    elif not objective:
        lines.append(
            "  (00-objective.json is present but could not be read -- "
            "`rubrica validate --stage triage-objective` names the defect)"
        )
    if not parts and not unreadable_parts:
        lines.append(
            "  (no disposition parts on disk -- `triage-rule` has not run, or the parts have "
            "been cleared away since; the observed total above is over nothing)"
        )
    if unreadable_parts:
        lines.append(
            "  (could not read the disposition part for: "
            + ", ".join(unreadable_parts)
            + " -- their surfaces and admits are missing from the totals above)"
        )
    return lines


def _slice_lines(run: RunPaths) -> list[str]:
    """The slice table and the split-group summary, from `00-slices.json`.

    One reader for both because they are one document, and reading it twice
    would let the two sections disagree about it.
    """
    document = _mapping(_quietly(run.slices))
    entries = _dicts(document.get("slices"))

    cap = document.get("cap_bytes")
    cap_note = f", cap {cap} bytes each" if isinstance(cap, int) else ""
    table = [f"{SLICES_HEADER} ({len(entries)}{cap_note})"]
    for entry in entries:
        slice_id = entry.get("id")
        slice_id = slice_id if isinstance(slice_id, str) else "?"
        candidate_count = len(_strings(entry.get("candidate_ids")))
        deferred_count = len(_strings(entry.get("deferred_candidate_ids")))
        # The count describes the dispatch, as `triage-slices`' own row does.
        # Measured on run-20261005-113420: this row read "41 candidates" for a
        # member dispatched 14 while the CLI row for the same slice read "14 of
        # 41". `bytes` is the slice's own figure, summed before subtraction, and
        # is labelled as such rather than recomputed: recomputing it would need
        # the catalogue, and a figure the plan did not write is not this table's
        # to state. A slice with nothing deferred renders exactly as it did.
        if deferred_count:
            size = (
                f"{candidate_count - deferred_count} of {candidate_count} candidates "
                f"dispatched ({deferred_count} deferred), "
                f"{entry.get('bytes', '?')} bytes before deferral"
            )
        else:
            size = (
                f"{candidate_count} candidate{'s' if candidate_count != 1 else ''}, "
                f"{entry.get('bytes', '?')} bytes"
            )
        table.append(f"  {slice_id}: {size} -- {entry.get('label', '')}")
    if not run.slices.is_file():
        table.append(
            "  (00-slices.json is absent -- `triage-slices` has not run for this run, or the "
            "slice plan has been cleared away since)"
        )
    elif not entries:
        table.append(
            "  (00-slices.json is present but could not be read, or lists no slices -- "
            "`rubrica validate --stage triage-slices` names the defect)"
        )

    # Every group with a member outside the slice being read, and every slice
    # that holds part of it. Accumulated across the whole plan rather than
    # reported per slice: "held by 4 slices" is the fact a human acts on, and
    # a per-slice rendering would state it four times, once from each side.
    holders: dict[str, set[str]] = {}
    totals: dict[str, object] = {}
    for entry in entries:
        slice_id = entry.get("id")
        for provenance in _dicts(entry.get("provenance")):
            others = _strings(provenance.get("other_slices"))
            if not others:
                continue
            group = provenance.get("group")
            # str() on the key for the reason gate 0's reason_code key is
            # coerced: this is grouped on and then sorted, and a non-string one
            # both risks being unhashable and makes the sort compare str to int.
            group = str(group) if group else "?"
            held = holders.setdefault(group, set())
            if isinstance(slice_id, str):
                held.add(slice_id)
            held.update(others)
            totals.setdefault(group, provenance.get("in_group_total"))

    split = [f"{SPLIT_HEADER} ({len(holders)})"]
    if holders:
        for group in sorted(holders):
            slice_ids = sorted(holders[group])
            split.append(
                f"  {group}: {totals.get(group, '?')} candidates across {len(slice_ids)} "
                f"slices ({', '.join(slice_ids)})"
            )
        split.append(
            "  No member of a split group saw the whole group, so a near-duplicate spanning "
            "the split could be admitted twice or declined against a sibling that is not "
            "there. Gate 0 is the only place that residue can be acted on -- nothing "
            "downstream of `intake` reads the corpus again."
        )
    elif entries:
        split.append("  (none -- every group the slicer found fits inside one slice)")
    else:
        # Not "(none)": with no readable slice plan this section knows nothing
        # about how the groups were partitioned, and "every group fits inside
        # one slice" would be an announcement of absence made because the input
        # could not be read -- the exact shape `paths.list_dir` exists to stop
        # `check-refs` and `validate` doing, stated as a fact to the one human
        # who can act on a split.
        split.append(
            "  (unknown -- see the note above for why 00-slices.json was not read; without "
            "a slice plan, whether any group was split across slices is not established "
            "either way)"
        )
    return table + [""] + split


def _read_cost_lines(admits: list[dict], candidates: dict[str, dict]) -> list[str]:
    """What these admits will cost every pass that reads all of `01-claims/`.

    Reports two measured numbers and refuses to report a third. The admitted count
    and their total source bytes are facts about this catalogue. What those inputs
    *extract to* is not: `01-claims/` does not exist at gate 0 -- `extract` has not
    run -- and a claims file is not a function of its input's size, so presenting
    source bytes as a prediction of the context band would be a reasoned number
    wearing an observed one's clothes. The section says so rather than implying it.

    The multiplier is the honest half of the warning, because it is structural
    rather than estimated: whatever the claims come to, eight passes each read all
    of them, and `reconcile-contradict` fans out one member per subject, so the
    number of full reads is higher than eight by an amount gate 0 cannot know
    either -- subjects are `rb-reconcile-subjects`' output.

    A non-integer `bytes` is summed past rather than raised on. `gate-brief` exits 0
    on any readable run, and a hand-edited catalogue is exactly what this gate
    invites; the count still reports every admit, so a reader can see that the byte
    total covers fewer candidates than the count.
    """
    summable = 0
    unsummable = 0
    for disposition in admits:
        candidate_id = disposition.get("candidate_id")
        candidate = candidates.get(candidate_id) if isinstance(candidate_id, str) else None
        raw = candidate.get("bytes") if candidate is not None else None
        # bool is an int in Python and `True` would add 1; the same exclusion every
        # integer guard in this repo carries.
        if isinstance(raw, int) and not isinstance(raw, bool):
            summable += raw
        else:
            unsummable += 1

    note = "" if not unsummable else f" ({unsummable} with no usable byte count)"
    lines = [
        READ_COST_HEADER,
        f"  admitted candidates: {len(admits)}",
        f"  admitted source bytes: {summable}{note}",
        f"  read in full by {len(CLAIMS_READING_PASSES)} reconcile passes, each of which "
        "reads all of 01-claims/;",
        "  reconcile-contradict fans out one member per subject, so the number of full",
        "  reads is higher than that by a count this gate cannot know either.",
        "",
        "  What these inputs extract to is not knowable here: 01-claims/ does not exist",
        "  until extract has run, and a claims file is not a function of its input's",
        "  size. The source bytes above are the only measure available at this gate,",
        "  and they are a proxy rather than a prediction of what each pass will read.",
    ]
    return lines


def _gate_0(run: RunPaths) -> str:
    # Read before the two early returns below and rendered inside them: a waiver
    # is a standing ruling, so it must not be invisible on the one run shape whose
    # gate 0 has nothing else to say. Computed once and reused by all three exits
    # rather than called three times, so the file is read once.
    waivers = _waiver_lines(run)
    if not run.triage.is_file():
        # A ruling held by the report as well as by
        # the check: a run minted through `intake --input` never had a triage
        # step, and that absence is not a finding.
        #
        # Branched on the catalogue rather than stated unconditionally, because
        # a missing triage record has two causes and this used to name only
        # one. On a run `survey` minted, the catalogue is right there and triage
        # simply has not run yet -- so telling that reader "this run was minted
        # through `intake --input`, which has no catalogue and no triage step at
        # all" was false, and false at precisely the moment they are waiting for
        # triage and asking this command whether it has landed.
        if run.catalogue.is_file():
            return _joined(
                [f"GATE 0 -- {run.root}", "", *waivers],
                "No triage record for this run yet (00-triage.json is absent), but "
                "00-catalogue.json is present: this run was minted by `survey` and the "
                "triage family has not run, or has not reached `triage-seal`. Run the "
                "family through to `triage-seal` and read this brief again -- there is "
                "nothing to review at gate 0 until it lands.\n",
            )
        return _joined(
            [f"GATE 0 -- {run.root}", "", *waivers],
            "No triage record for this run (00-triage.json is absent), and no "
            "00-catalogue.json either. This run was minted through `intake --input`, "
            "which has no catalogue and no triage step at all -- nothing to review "
            "at gate 0.\n",
        )

    triage = _mapping(_quietly(run.triage))
    catalogue = _mapping(_quietly(run.catalogue))
    candidates = {
        c["candidate_id"]: c
        for c in _dicts(catalogue.get("candidates"))
        # isinstance rather than `"candidate_id" in c`: an unhashable id (a
        # list) raises TypeError building this dict, the same shape
        # adopt_projection's own `used` map was measured raising.
        if isinstance(c.get("candidate_id"), str)
    }

    review = _mapping(triage.get("objective_review"))
    lines = [f"GATE 0 -- {run.root}", "", "Objective verdict"]
    lines.append(f"  declared objective: {review.get('declared_objective', '?')}")
    lines.append(
        "  supported by the surfaces found: " + ("yes" if review.get("supported") else "no")
    )
    if review.get("notes"):
        lines.append(f"  notes: {review['notes']}")
    recommended = _mapping(review.get("recommended_objective"))
    if recommended:
        lines.append(
            f"  recommended objective instead: {recommended.get('objective')} -- "
            f"{recommended.get('reason')}"
        )
    lines.append("")

    # Under the verdict, not above it, and unlike gates 1 through 3. Measured with
    # the block on top: two waivers with two-line reasons push both `objective` and
    # `supported` past line ten, and one waiver with a three-line reason pushes
    # `supported` past it -- breaking this module's own promise for the gate that
    # decides what the run can ever know. Not because a waiver is unreachable here:
    # it is reachable, measured end to end, on any run whose triage record is on
    # disk when a zero-citation finding gets waived, and only the moment gate 0 is
    # *held* is waiver-free (it precedes intake, so the finding cannot be raised
    # yet). So the block belongs on this page -- under the verdict, not over it.
    # The two absent-triage exits above still lead with it, where there is no
    # verdict to displace.
    lines.extend(waivers)

    # After the verdict and any waivers, because it is the only measure of the
    # corpus map that verdict was ruled from -- see section 4.1.
    lines.extend(_divergence_lines(run))
    lines.append("")

    dispositions = _dicts(triage.get("dispositions"))
    # intake.admit_sort_key, not a third spelling of the same sort. The lambda
    # this replaces (`d.get("priority", 10**9)`) shared the measured TypeError
    # of the two it is now unified with -- a string `priority` alongside an
    # integer one raised out of `sorted`, at exit 1 from a command whose whole
    # ruling is that it exits 0. Using the *pipeline's* order here has a second
    # benefit beyond not raising: the admits a human reads at gate 0 are listed
    # in the order intake will actually materialise them.
    admits = sorted(
        (d for d in dispositions if d.get("disposition") == "admit"),
        key=admit_sort_key,
    )
    lines.append(f"Admits, by priority ({len(admits)})")
    if admits:
        for d in admits:
            priority = d.get("priority")
            marker = f"[{priority}]" if priority is not None else "-"
            lines.append(f"  {marker} {d.get('candidate_id', '?')}: {d.get('reason', '')}")
    else:
        lines.append("  (none)")
    lines.append("")

    # Immediately after the admits, because the price belongs beside the decision
    # it is the price of. A human ratifying an admit here is committing every
    # reconcile pass to reading it, and this gate reported nothing about that until
    # a run died of it.
    lines.extend(_read_cost_lines(admits, candidates))
    lines.append("")

    declines_by_code: dict[str, list[dict]] = {}
    for d in dispositions:
        if d.get("disposition") == "decline":
            code = d.get("reason_code")
            # str() on the key, not the bare value: `reason_code` is grouped on
            # and then sorted, and a non-string one both risks being unhashable
            # and makes `sorted(declines_by_code)` compare str to int.
            declines_by_code.setdefault(str(code) if code else "?", []).append(d)
    total_declines = sum(len(v) for v in declines_by_code.values())
    lines.append(f"Declines, by reason code ({total_declines})")
    if declines_by_code:
        for code in sorted(declines_by_code):
            entries = declines_by_code[code]
            lines.append(f"  {code} ({len(entries)}):")
            for d in entries:
                bytes_note = ""
                # `candidates.get(...)` raises TypeError on an unhashable
                # candidate_id, so the lookup is gated on the key being the
                # string the schema requires; a non-string one simply renders
                # without its byte count.
                cid = d.get("candidate_id")
                candidate = candidates.get(cid) if isinstance(cid, str) else None
                if candidate is not None:
                    bytes_note = f", {candidate.get('bytes', '?')} bytes"
                lines.append(
                    f"    - {d.get('candidate_id', '?')}{bytes_note}: {d.get('reason', '')}"
                )
    else:
        lines.append("  (none)")
    lines.append("")

    # The third disposition, in a group of its own. Collapsing it into the declines
    # above would tell the operator that 68 inputs were judged useless, which is the
    # claim the separate disposition exists to avoid making; rendering nothing -- what
    # this report did before -- tells them nothing at all, which is worse.
    #
    # Rendered only when the record actually defers something. A header with an empty
    # body on every phaseless run trains a reader to skip it, which is how the one run
    # that does defer something gets skipped too.
    defers = [d for d in dispositions if d.get("disposition") == phase.DEFER]
    if defers:
        block = phase.read(triage)
        number = block.get("number") if block else None
        kinds = sorted(phase.deferred_kinds(block))
        lines.append(DEFERRED_HEADER)
        # The declaration first, then the candidates it caught. A reader deciding
        # whether to overturn the deferral needs the flag, not 68 rows: the rows are
        # the consequence, and the two facts that make it reversible are the kind list
        # and the phase number.
        #
        # An f-string on the number rather than a format that assumes an int, for gate
        # 0's own reason: this block is read from a hand-editable record *without*
        # validating it, so a number that is not one renders as itself rather than
        # raising out of a report whose whole ruling is that it exits 0.
        lines.append(
            f"  declared: phase {number}, deferring "
            f"{_and_join(kinds) if kinds else '(no kind recorded)'}"
        )
        lines.append(
            f"  {len(defers)} candidate(s) held for a later phase, not declined: these carry "
            "evidence value this phase cannot spend, and nothing downstream of intake will "
            "read them."
        )
        for d in defers:
            # candidates.get(...) raises TypeError on an unhashable candidate_id, so
            # the lookup is gated on the key being the string the schema requires --
            # the same guard the declines loop above carries, for the same hand-edit.
            cid = d.get("candidate_id")
            candidate = candidates.get(cid) if isinstance(cid, str) else None
            raw = candidate.get("bytes") if candidate is not None else None
            bytes_note = (
                f" ({raw} bytes)" if isinstance(raw, int) and not isinstance(raw, bool) else ""
            )
            lines.append(
                f"  - {cid if cid is not None else '?'}{bytes_note}: {d.get('reason', '')}"
            )
        lines.append("")

    deficiencies = _dicts(triage.get("deficiencies"))
    projections_by_closes: dict[str, list[dict]] = {}
    for projection in _dicts(triage.get("projections")):
        raw_closes = projection.get("closes")
        # Strings only, from a real list. A non-string `closes` entry can be
        # unhashable (`setdefault` raises TypeError on a list), and one that is
        # not a string cannot match a `deficiency_id` that is, so nothing
        # renderable is lost by skipping it.
        for closes in raw_closes if isinstance(raw_closes, list) else []:
            if isinstance(closes, str):
                projections_by_closes.setdefault(closes, []).append(projection)

    lines.append(f"Open deficiencies and their projections ({len(deficiencies)})")
    if deficiencies:
        for deficiency in deficiencies:
            deficiency_id = deficiency.get("deficiency_id", "?")
            closed_by = deficiency.get("closed_by")
            status = f"closed by {closed_by}" if closed_by else "OPEN"
            lines.append(f"  {deficiency_id} [{status}]: {deficiency.get('statement', '')}")
            for projection in projections_by_closes.get(deficiency_id, []):
                projection_id = projection.get("projection_id", "?")
                confidence = _mapping(projection.get("method")).get("confidence", "?")
                satisfied_by = projection.get("satisfied_by")
                satisfied_note = f", satisfied by {satisfied_by}" if satisfied_by else ""
                wanted = _mapping(projection.get("wanted")).get("statement", "")
                lines.append(
                    f"      -> {projection_id} (confidence: {confidence}{satisfied_note}): {wanted}"
                )
    else:
        lines.append("  (none)")
    lines.append("")

    # Last: how the fan-out read the corpus, rather than what it ruled.
    lines.extend(_slice_lines(run))

    return "\n".join(lines) + "\n"


def _gate_1(run: RunPaths) -> str:
    lines = [f"GATE 1 -- {run.root}", ""]
    lines.extend(_waiver_lines(run))

    # Gates 1 through 3 review a judgment made from evidence already in the run, and a
    # reader ratifying this one needs to know the evidence was bounded by declaration
    # rather than by what the corpus held. Without this the contradiction tally below
    # reads as a count when it is a floor.
    #
    # Read from the world model, which is the artifact this gate is about, and read
    # through _quietly for every other read on this page's reason: a report is never a
    # gate, so an unreadable or hand-edited model renders as this block's absence.
    phase_block = phase.read(_mapping(_quietly(run.world_model)))
    if phase_block is not None:
        deferred_kinds = sorted(phase.deferred_kinds(phase_block))
        lines.append(
            f"This run declared phase {phase_block.get('number')} and deferred "
            f"{_and_join(deferred_kinds) if deferred_kinds else '(no kind recorded)'}: "
            f"{phase_block.get('deferred_count')} admitted-eligible candidate(s) were never "
            "extracted, so every tally below is a floor rather than a count. The "
            "contradiction sweep and the subject cover were not run at all."
        )
        lines.append("")

    # The reconcile sweep, read before anything derived from it. Cross-pass
    # incoherence -- a later pass modelling what rb-reconcile-contradict recorded
    # `unresolved` -- has no mechanical check and must not be given a fake one:
    # whether a claim *supports* an element is semantic, which is the hole layer 2
    # is forbidden to paper over. What follows is an aggregate: counts and a
    # resolution tally, not the contradictions themselves. It goes first because a
    # non-zero `unresolved` is what should send a reader into 01-contradictions/
    # before reading the world model built on top of it -- this report points at
    # the parts, it does not reproduce them.
    cover_payload = _quietly(run.subjects)
    cover = _mapping(cover_payload)
    subjects = _dicts(cover.get("subjects"))
    covered = {
        cid
        for subject in subjects
        # isinstance rather than a truthiness check, and for the same reason gate
        # 0's candidate map above carries one: this builds a *set*, so an
        # unhashable member -- `"claims": [["c-1"]]`, `[{"id": "c-1"}]`, both
        # readable JSON and both what a hand-edit at this gate produces -- raises
        # `TypeError: unhashable type` out of the comprehension. Measured at exit
        # 1 with a fabricated `[internal]` finding, which is the third instance in
        # this module of the shape adopt_projection's `used` map was measured
        # raising. `_as_list` guards the container; only this guards the members,
        # and a truthy element can still be a dict.
        for cid in _as_list(subject.get("claims"))
        if isinstance(cid, str)
    }
    lines.append("Reconcile sweep")
    if subjects:
        lines.append(f"  {len(subjects)} subjects over {len(covered)} claims")
    elif _presence(run.subjects) == "absent":
        lines.append("  (no subject cover yet; nothing to report)")
    elif not isinstance(cover_payload, dict):
        # Split on presence for `_presence`'s reason: a broken 01-subjects.json
        # rendered "no subject cover yet" directly above a line that still counted
        # the subjects swept from it, telling the reader to run a pass whose
        # output is on disk and wants repairing instead.
        lines.append(
            "  ("
            + _unreadable_line("01-subjects.json", _presence(run.subjects), "reconcile-subjects")
            + ")"
        )
    else:
        # Read fine and named no usable subject: neither "not yet" nor
        # "unreadable" is true of it, so say what the file actually holds.
        lines.append("  (01-subjects.json names no readable subject; nothing to report)")

    swept, found = 0, []
    for path in list_json(run.contradictions_dir):
        part = _mapping(_quietly(path))
        swept += 1
        found.extend(_dicts(part.get("contradictions")))
    # Both numbers, always. "12 subjects swept, 0 contradictions" is a strong
    # claim about the corpus and has to be legible as one -- a brief that printed
    # only a non-empty list would render a sweep that found nothing anywhere as
    # silence, which is the reading this stage most needs a human to question.
    lines.append(f"  {swept} subjects swept, {len(found)} contradictions recorded")
    if found:
        tally: dict[str, int] = {}
        for contradiction in found:
            resolution = contradiction.get("resolution")
            key = resolution if isinstance(resolution, str) else "(no resolution)"
            tally[key] = tally.get(key, 0) + 1
        # unresolved first, and shown as a zero whenever this branch renders at
        # all: it is the value under the most pressure to be dropped by a pass
        # that wants to look decisive, so a sweep that recorded contradictions and
        # resolved every one should be visibly odd rather than merely unremarked.
        # Scoped to the branch on purpose -- a run with *no* contradictions at all
        # never reaches here, and its reading is the "0 contradictions recorded"
        # line above, which is the stronger claim of the two anyway.
        ordered = ["unresolved", *sorted(k for k in tally if k != "unresolved")]
        lines.append("  " + ", ".join(f"{key}: {tally.get(key, 0)}" for key in ordered))
    lines.append("")

    # Read once, here, and used again by the gaps section at the foot of this
    # brief: two `_quietly(run.world_model)` calls could disagree if the file
    # changed mid-render, and a brief whose two halves describe different
    # documents is worse than either half alone.
    world = _mapping(_quietly(run.world_model))

    # What the denominator does NOT count. Placed above the numbers derived from
    # it -- utilisation, and the implied size that reads
    # `denominator.capability_cells` -- because a reader who has not seen the
    # exclusion cannot read the size line correctly.
    lines.extend(_excluded_lines(run, world))
    lines.append("")

    utilisation = claim_utilisation(run)
    # Claims files that are listed but did not read as a JSON object. These used
    # to vanish: one truncated `notes-md.json` removed its row and changed nothing
    # else, so the block read as complete over a broken input -- gate 3's verdict
    # defect, one gate earlier. The rows stay a count of what was read; the
    # header and these lines say what they left out.
    unreadable = [name for name in utilisation.get("unreadable", []) if isinstance(name, str)]
    header = "Claim utilisation, per input"
    if unreadable and utilisation["artifacts"]:
        # In the header, not only below it, for gate 3's reason: the row count is
        # what a reader takes as the number of inputs, so it must not read complete.
        n = len(unreadable)
        header += f" ({n} claims file{'s' if n != 1 else ''} unreadable, not counted)"
    lines.append(header)
    if utilisation["artifacts"]:
        for entry in utilisation["artifacts"]:
            lines.append(
                f"  {entry['artifact_id']}: {entry['cited']}/{entry['total']} claims cited "
                f"({entry['percent']}%)"
            )
        for name in unreadable:
            path = run.claims_dir / name
            lines.append(
                "  ("
                + _unreadable_line(f"{run.claims_dir.name}/{name}", _presence(path), "extract")
                + ")"
            )
    else:
        # An empty report has two meanings and they want different actions: no
        # world model yet means "run the seal", a broken one means "repair it".
        # `world` is the single read above, so an empty mapping here is a file
        # that was absent, unreadable, or not a JSON object.
        presence = _presence(run.world_model)
        if presence != "absent" and not world:
            lines.append(
                "  (" + _unreadable_line("01-world-model.json", presence, "reconcile-seal") + ")"
            )
        elif presence == "absent":
            lines.append("  (no world model yet; nothing to report)")
        elif not list_json(run.claims_dir):
            # The world model read fine, so "no world model yet" would send the
            # reader to a seal that already ran. What is missing is the other half
            # of the ratio: there is no claims file to count citations against.
            lines.append("  (no claims files in 01-claims/; nothing to report)")
        else:
            # Claims files are listed but none read as a JSON object, which
            # claim_utilisation skips silently -- so this is the line that says so.
            lines.append(
                "  (no file in 01-claims/ could be read -- "
                "`rubrica validate --stage extract` names the defect)"
            )
    lines.append("")

    # Per pass, not per input, and that distinction is the whole point: the block
    # above is an aggregate across every citing pass, which is what hid the
    # read-coverage variance. Measured on run-20260823-112746, utilisation read
    # 33.6% while the pass that had read every claims file was citing 110 of 135
    # claims of its own kind and the pass that had read three of twenty-three was
    # citing 2 of 38 -- and trajectories-json-9 reported 13 claims cited, every one
    # of them a capability claim, while the goals pass never opened the file. A
    # per-artifact number cannot say which pass did the citing, so one diligent
    # pass masks another's skipped file.
    lines.append("Read coverage, per pass")
    rendered = False
    for attribute, own_kinds in PASS_OWN_KINDS:
        path = getattr(run, attribute)
        rows = _dicts(_mapping(_quietly(path)).get("inputs_seen"))
        if not rows:
            # Named rather than skipped. A bare `continue` dropped the pass out
            # of the block entirely, and the "nothing to report" line below only
            # fires when *every* owning pass is absent -- so all but one pass
            # rendering and one omitted read as a complete brief, with the
            # omission being the anomaly a reader is here to notice. `is_file`
            # separates the two cases a reader would act on differently: a
            # partial that has not been written yet is a run that stopped, and
            # one that is there carrying no readable rows is a defect that
            # `rubrica validate --stage X` will name.
            state = (
                "present, but unreadable or carrying no inputs_seen rows"
                if path.is_file()
                else "not written yet"
            )
            lines.append(f"  {path.name}: no accounting ({state})")
            continue
        rendered = True
        cited = sum(_count(row.get("cited")) for row in rows)
        total = sum(_count(row.get("own_kind_total")) for row in rows)
        # The artifact's filename, not the stage name: it is what a reader opens
        # next, and it is derived from the same attribute rather than needing a
        # second mapping from pass to partial.
        lines.append(f"  {path.name}: {cited}/{total} claims of {', '.join(own_kinds)} cited")
        # Only the rows that dropped something, and always with the note the
        # schema required for the drop. The accounting is total over
        # manifest.inputs, so most rows on a real run read 0/0/0 -- printing them
        # would bury the one line a human is at this gate to rule on.
        for row in rows:
            # Truthiness rather than `_count` here, and the asymmetry is
            # deliberate: a row that states a drop in any shape is a row worth
            # printing, and the values printed below are raw, so a malformed
            # `dropped` shows up as itself. `_count` guards the sums because
            # addition raises; nothing raises on deciding whether to print a line.
            if row.get("dropped"):
                note = row.get("note")
                # Raw, unlike the summed columns above: a reader who came here
                # because the pass total looked wrong needs to see what the row
                # actually says, and a malformed count rendered as 0 would read as
                # the artifact's own claim rather than this report's substitution.
                lines.append(
                    f"    {row.get('artifact_id')}: {row.get('cited')}/"
                    f"{row.get('own_kind_total')} cited, {row.get('dropped')} dropped"
                    f" -- {note if isinstance(note, str) else '(no note)'}"
                )
    if not rendered:
        lines.append("  (no reconcile partials with an accounting yet; nothing to report)")
    lines.append("")

    lines.append("Implied suite size")
    size = implied_size(run)
    if size is None:
        # None means either "no world model yet" or "one exists but could not
        # be read" (sizing.implied_size's own guard) -- this report cannot
        # tell those apart without re-reading what implied_size already
        # decided not to raise on, so it says both rather than picking one
        # and being wrong half the time.
        lines.append("  (implied size unavailable -- no world model yet, or it could not be read)")
    else:
        binding_note = (
            " -- ABOVE the ceiling; this target may want splitting across runs"
            if size["ceiling_binding"]
            else ""
        )
        # blocked_note makes the arithmetic on this line actually add up when
        # coverage has narrowed the denominator: capability_cells + hop_slots
        # alone is the *pre-deduction* total, and printing "= denominator"
        # right after it without showing the subtraction reads as broken math
        # to the human this line exists for.
        blocked_note = f" - {size['blocked_cells']} blocked" if size["blocked_cells"] else ""
        lines.append(
            f"  {size['capability_cells']} capability cells + {size['hop_slots']} hop-depth "
            f"slots{blocked_note} ({size['basis']}) = {size['denominator']} -> "
            f"implied {size['implied']}, ceiling {size['ceiling']}{binding_note}"
        )
    lines.append("")

    gaps = _dicts(world.get("gaps"))
    lines.append(f"World-model gaps ({len(gaps)})")
    if gaps:
        for gap in gaps:
            lines.append(f"  {gap.get('id', '?')}: {gap.get('unknown', '')}")
    else:
        lines.append("  (none)")
    lines.append("")

    triage = _quietly(run.triage)
    lines.append(
        "Triage's open deficiencies -- read against the gaps above. This pairing is "
        "semantic, so it is a human's call and this rendering is the "
        "whole instrument for making it, not a check"
    )
    if triage is None:
        lines.append("  (no triage record for this run)")
    else:
        open_deficiencies = [
            d for d in _dicts(_mapping(triage).get("deficiencies")) if not d.get("closed_by")
        ]
        if open_deficiencies:
            for deficiency in open_deficiencies:
                lines.append(
                    f"  {deficiency.get('deficiency_id', '?')}: {deficiency.get('statement', '')}"
                )
        else:
            lines.append("  (none open)")

    # Placed here rather than beside the excluded-capability block it is thematically
    # nearest to, and the reason is that block's own comment: the exclusion has to sit
    # immediately above the numbers derived from it -- utilisation, and the implied
    # size that reads `denominator.capability_cells` -- because a reader who has not
    # seen the exclusion cannot read the size line correctly. A section this long
    # wedged between them would break that adjacency to buy nothing. Last of the
    # content sections instead, which also keeps the reconcile sweep at the top where
    # a non-zero `unresolved` is what should send a reader into `01-contradictions/`
    # before anything built on top of it.
    lines.append("")
    lines.extend(_service_lines(run))

    # The one place a human at gate 1 certainly looks. Gate 1 ratifies the world
    # model, so it is the only gate at which "send this description to the people
    # who own the target and ask whether it is true" is the next action -- and a
    # report nobody knows exists is a report nobody runs.
    lines.append("")
    lines.append("To ask the target's owners whether this description is right:")
    lines.append(f"  rubrica target-brief --run {run.root}")

    return "\n".join(lines) + "\n"


def _gate_2(run: RunPaths) -> str:
    lines = [f"GATE 2 -- {run.root}", ""]
    lines.extend(_waiver_lines(run))
    coverage = _quietly(run.coverage_latest)
    if coverage is None:
        # None covers missing, locked and malformed alike; only the first is
        # "not yet". A score-seal that wrote broken JSON has run, and telling the
        # reader otherwise sends them to re-run a stage instead of repairing it.
        presence = _presence(run.coverage_latest)
        if presence == "absent":
            lines.append("No coverage report yet (03-coverage/latest.json is absent).")
        else:
            lines.append(
                "No coverage report to show ("
                + _unreadable_line("03-coverage/latest.json", presence, "score-seal")
                + ")."
            )
        return "\n".join(lines) + "\n"

    coverage = _mapping(coverage)
    lines.append(f"Coverage verdict: {coverage.get('verdict', '?')}")
    capability_matrix = _mapping(coverage.get("capability_matrix"))
    goal_matrix = _mapping(coverage.get("goal_matrix"))
    lines.append(
        f"  capability cells: {capability_matrix.get('covered', '?')}/"
        f"{capability_matrix.get('total', '?')}"
    )
    lines.append(f"  goals: {goal_matrix.get('covered', '?')}/{goal_matrix.get('total', '?')}")
    progress = _mapping(coverage.get("progress"))
    lines.append(
        f"  round {coverage.get('round', '?')}: {progress.get('new_cells_this_round', '?')} new "
        f"cells this round, {progress.get('rounds_without_progress', '?')} rounds without progress"
    )
    # len() over the raw value would count a string's characters as holes, so
    # the count is of a real list or nothing.
    raw_holes = coverage.get("holes")
    lines.append(f"  open holes: {len(raw_holes) if isinstance(raw_holes, list) else 0}")

    size = implied_size(run)
    if size is not None:
        binding_note = ", BINDING" if size["ceiling_binding"] else ""
        lines.append(
            f"  implied suite size: {size['implied']} (ceiling {size['ceiling']}{binding_note})"
        )

    world_doc = _quietly(run.world_model)
    # Once, for both blocks below. A report: run_output_types never raises.
    output_types = run_output_types(run)
    lines.extend(_predates_rule_lines(capability_matrix, world_doc, output_types=output_types))

    # Read from the world model rather than the coverage document, which records
    # covered/total but not why a cell can never be covered.
    lines.append("")
    lines.extend(
        drivability_lines(
            world_doc,
            output_types=output_types,
            uncounted=bool(pack_not_usable(run, world_doc)),
        )
    )

    return "\n".join(lines) + "\n"


def _predates_rule_lines(
    capability_matrix: dict, world_doc, *, output_types: frozenset[str] = frozenset()
) -> list[str]:
    """One line when the matrix scores cells the current drivable rule excludes.

    Specifically the cells bound to a tool not listed in `services`
    (`refs.narrowed_cells`): those are what a run scored before the rule narrowed
    carries, and on the five autotrade runs that predate it this page showed 0
    drivable cells beside a matrix scoring 67 with nothing saying why. A report,
    so any malformed shape yields no line rather than an error. `output_types` is
    `refs.narrowed_cells`', so the rule is the one every other consumer applies.
    """
    try:
        narrowed = narrowed_cells(_mapping(world_doc), output_types=output_types)
        scored = {
            (c["capability_id"], c["outcome_class_id"])
            for c in _dicts(capability_matrix.get("cells"))
        }
    except Exception:  # deliberate, matching _cell_counts' reasoning
        return []
    stale = len(scored & narrowed)
    if not stale:
        return []
    return [
        f"  *** The matrix scores {stale} cell(s) bound to a tool not listed in `services`: this "
        f"run predates the narrowed drivable rule and needs re-sealing -- {RESEAL_FIX}."
    ]


def _gate_3(run: RunPaths) -> str:
    lines = [f"GATE 3 -- {run.root}", ""]
    lines.extend(_waiver_lines(run))
    tallies: dict[str, int] = {}
    # Every verdict file that is listed but did not read as a JSON object. These
    # used to be skipped in silence, so one corrupt verdict turned "4 instances
    # challenged / accept: 4" into "3 ... / accept: 3" -- a clean-looking tally
    # over a broken file, while `validate --stage challenge` named the defect. The
    # tally stays a count of what was read; these lines say what it left out.
    unreadable: list[str] = []
    for path in list_json(run.verdicts_dir):
        payload = _quietly(path)
        if not isinstance(payload, dict):
            unreadable.append(
                "  ("
                + _unreadable_line(
                    f"{run.verdicts_dir.name}/{path.name}", _presence(path), "challenge"
                )
                + ")"
            )
        else:
            # str() on the key: `tallies` is grouped on and then `sorted`, so a
            # non-string verdict would either be unhashable or make the sort
            # compare str to int -- the same reason gate 0's reason_code key is
            # coerced.
            verdict = payload.get("verdict")
            verdict = str(verdict) if verdict else "?"
            tallies[verdict] = tallies.get(verdict, 0) + 1

    total = sum(tallies.values())
    header = f"Verdict tallies ({total} instance{'s' if total != 1 else ''} challenged"
    if unreadable:
        # In the header too, not only below it: the count in this line is what a
        # reader takes as the size of the challenge, so it must not read complete.
        n = len(unreadable)
        header += f"; {n} verdict file{'s' if n != 1 else ''} unreadable, not counted"
    lines.append(header + ")")
    if tallies:
        for verdict in sorted(tallies):
            lines.append(f"  {verdict}: {tallies[verdict]}")
    elif not unreadable:
        lines.append("  (none)")
    lines.extend(unreadable)
    lines.extend(_calibration_lines(run))

    return "\n".join(lines) + "\n"


def _calibration_lines(run: RunPaths) -> list[str]:
    """Gate 3's calibration block, or [] on a run with no artifact scenario.

    An artifact scenario is one in 02-scenarios.json, of any status, whose
    capabilities are all artifact-bound (refs.has_artifact_scenario, the rule
    that gives a run its gate 4). A tool run has none, so its gate 3 is the
    same, byte for byte, as before this block. A world model that cannot be
    read also gives [], since no binding kind can be known then; `validate`
    names that defect.

    The block has a count line, then one line per active artifact instance with
    its state, in the order of refs.calibration_states. Under each instance come
    the findings check-refs gives for it: for "fail", the findings the verdict
    records, on the instance file to repair; for "out_of_date", "missing" and
    "malformed", the findings on the verdict's own path (a malformed verdict has
    one per problem). So the reader sees what check-refs will say, in its own
    words. The `failed_calibration` rejections come last. They are not active,
    so calibration_states does not list them; they are read from
    02-scenarios.json.

    While 05-calibration/ is not a directory, calibrate has not run, and
    check-refs holds no verdict then (refs.check_calibration makes the same
    test), so the block says that in place of the count and instance lines.
    calibration_states raises on a file that exists and cannot be read, as
    every check-refs checker does. This is a report, so one line takes the
    place of the count and instance lines then (see `_quietly` for why the
    catch is broad).
    """
    world = _quietly(run.world_model)
    listed = _quietly(run.scenarios)
    if not has_artifact_scenario(world, listed):
        return []
    scenarios = _dicts(_mapping(listed).get("scenarios"))

    lines = ["", CALIBRATION_HEADER]
    if not run.calibration_dir.is_dir():
        lines.append(f"  ({CALIBRATION_NOT_RUN})")
    else:
        try:
            states = calibration_states(run, world, listed)
        except Exception:  # deliberate, matching _quietly's reasoning
            lines.append(f"  ({CALIBRATION_UNREADABLE})")
        else:
            lines.extend(_calibration_state_lines(run, states))

    rejected = [
        str(scenario.get("id", "?"))
        for scenario in scenarios
        if scenario.get("status") == "rejected"
        and scenario.get("rejected_reason") == "failed_calibration"
    ]
    if rejected:
        lines.append(f"  {CALIBRATION_REJECTED}")
        lines.extend(f"    {sid}" for sid in rejected)
    return lines


def _calibration_state_lines(run: RunPaths, states: list[CalibrationState]) -> list[str]:
    """The count line, then each instance's state and the findings check-refs gives for it."""
    counts = dict.fromkeys(CALIBRATION_STATES, 0)
    for state in states:
        counts[state.state] += 1
    n = len(states)
    # "out of date" rather than "out_of_date": the reader's words, not the constant.
    tally = ", ".join(f"{counts[name]} {name.replace('_', ' ')}" for name in CALIBRATION_STATES)
    lines = [f"  {n} active artifact instance{'s' if n != 1 else ''}: {tally}"]
    for state in states:
        lines.append(f"  {state.scenario_id}: {state.state.replace('_', ' ')}")
        for finding in state.findings:
            # Relative to the run, as the rest of this brief names a file. Every
            # path calibration_states gives is under the run; the test only keeps
            # a path outside it from raising ValueError.
            path = finding.artifact
            where = path.relative_to(run.root).as_posix() if path.is_relative_to(run.root) else path
            pointer = f"#{finding.pointer}" if finding.pointer else ""
            lines.append(f"    {where}{pointer}: {finding.message}")
    return lines


def _gate_4(run: RunPaths) -> str:
    """Gate 4: the failure list, a ruling on each of its causes, and what is still open.

    Gate 4 exists only on a run with an artifact scenario
    (refs.has_artifact_scenario, the rule gate 3's calibration block uses), and
    another run's brief says it has none. Until smoke writes 07-trials.json, the
    brief says how to run the cases and import them. Then it has these parts:

    1. the failure list: trials.render_failures of the report, the text smoke
       writes to 07-failures.md;
    2. one line per cause of the report, tasks then causes in report order, with
       the ruling that stands on it (rulings.standing), or "no ruling"; a cause
       whose ruling in force a passed fix answered has no ruling since its fix
       (RULING_SPENT), and the line gives the reason the fix answered;
    3. the fixes, one line per record under 07-fixes/ (fixes.valid_records, in
       scenario id order), by its state (_fix_lines); left out when the run
       has no record;
    4. the tasks that need real runs: check-refs' rule-1 tasks, in its words
       (refs.untried_tasks);
    5. the findings gate 4 is held to (refs.gate_4_findings), each as check-refs
       prints it.

    When refs.check_dataset has a finding, one line after part 5 says that
    06-dataset/ is out of date and to emit and smoke again. Those findings are
    not gate 4's (refs.gate_4_findings leaves them out), but no gate-4 finding
    can be trusted while the dataset is not the one emit would write now: a
    removal that stopped between the seals and emit leaves the report matching
    the old dataset. The brief ends with how to rule a cause, `--remove`
    included, and what a task defect asks for (GATE_4_FIX), and then says how
    gate 4 passes only when part 5 is empty and the dataset is not out of date.
    A 07-trials.json that is not a trials report (refs.trials_report) gives one
    line in place of parts 1 and 2, since neither can be read from it; part 5
    names the report. 07-rulings.json is read only for part 2, as check-refs
    reads it only once 07-trials.json is a trials report, and one that is not a
    rulings document, or that cannot be read, raises out of rulings.load: exit
    2. The fix records, read for parts 2 and 3 whatever 07-trials.json is, are
    the ones check-refs and run-summary read (fixes.valid_records): a record
    that is not one is left out, so it spends no ruling and gets no line, and
    part 5 names it with check-refs' finding. A 07-fixes/ that cannot be
    listed, or a record the OS will not read, raises as it does for check-refs:
    exit 2. 07-trials.json, or a file under 07-trials/, that the OS will not
    read gives one line in place of every part and the closing lines
    (_trials_file_unreadable): with a file unread, no part is whole and gate 4
    cannot pass.
    """
    lines = [f"GATE 4 -- {run.root}", ""]
    lines.extend(_waiver_lines(run))
    world, scenarios = _quietly(run.world_model), _quietly(run.scenarios)
    if not has_artifact_scenario(world, scenarios):
        lines.append(GATE_4_NONE)
        return "\n".join(lines) + "\n"
    # is_file, the test check_trials and refs.trials_report make: a folder by that
    # name is no report to them either.
    if not run.trials_report.is_file():
        lines.append(GATE_4_NO_TRIALS.format(root=run.root))
        return "\n".join(lines) + "\n"
    try:
        report = trials_report(run)
    except OSError as exc:
        return _trials_file_unreadable(run, lines, exc)
    # Outside any catch, as for check-refs: a 07-rulings.json that is not a rulings
    # document, or that the OS will not read, is exit 2, and so is a 07-fixes/ that
    # cannot be listed or a record the OS will not read. A record that is not one is
    # left out, and gate_4_findings names it (refs.check_fixes).
    entries = [] if report is None else rulings.load(run)
    records = fixes.valid_records(run)
    try:
        untried = [finding.message for finding in untried_tasks(run)]
        findings = [str(finding) for finding in gate_4_findings(run)]
        stale = bool(check_dataset(run))
    except OSError as exc:
        return _trials_file_unreadable(run, lines, exc)
    if report is None:
        lines.append(TRIALS_UNREADABLE)
    else:
        # One element, not split into lines: the failure list is printed as it is.
        lines.append(render_failures(report).removesuffix("\n"))
        stand = rulings.standing(run, entries, records=records)
        force = rulings.in_force(entries)
        lines += ["", RULINGS_HEADER, *_ruling_lines(report, force, stand)]
    if records:
        active = {sid for sid, _ in active_artifact_scenarios(world, scenarios)}
        # With no trials report no ruling is read, so nothing asks for a removal.
        last = rulings.removal_empties_the_run(run, entries, records=records)
        lines += ["", FIXES_HEADER, *_fix_lines(records, active, last=last)]
    lines += ["", UNTRIED_HEADER, *_listed(untried)]
    lines += ["", OPEN_FINDINGS_HEADER, *_listed(findings)]
    if stale:
        lines += ["", GATE_4_DATASET_OUT_OF_DATE.format(root=run.root)]
    lines += [
        "",
        f"Rule a cause: rubrica rule --run {run.root} --scenario SID --cause CAUSE --ruling "
        f"{'|'.join(rulings.RULINGS)} --reason TEXT [--remove]",
        GATE_4_FIX.format(root=run.root),
    ]
    if not findings and not stale:
        lines.append(GATE_4_PASSES)
    return "\n".join(lines) + "\n"


def _trials_file_unreadable(run: RunPaths, lines: list[str], exc: OSError) -> str:
    """-> the gate-4 brief, `lines` and then the one line for `exc`'s file.

    For 07-trials.json, or a file under 07-trials/, that the OS will not read
    (refs.trials_report, refs.check_stored_trials). Gate 3's pattern for input
    that cannot be read: one line names the file and the command that names the
    defect, and the brief exits 0. `lines` already holds the waivers in force.
    An OSError on any other file, or one that names no file, is raised again:
    exit 2 on cli.py's shared catch, as for every subcommand.
    """
    name = exc.filename
    path = Path(os.fsdecode(name)) if isinstance(name, (str, bytes, os.PathLike)) else None
    if path is None or not (path == run.trials_report or path.is_relative_to(run.trials_dir)):
        raise exc
    where = path.relative_to(run.root).as_posix()
    lines.append(TRIALS_FILE_UNREADABLE.format(where=where, root=run.root))
    return "\n".join(lines) + "\n"


def _ruling_lines(
    report: dict, force: dict[tuple[str, str], dict], stand: dict[tuple[str, str], dict]
) -> list[str]:
    """One line per cause of `report`, a trials report, with the ruling that stands on it.

    `force` is rulings.in_force and `stand` rulings.standing of the same
    entries. A cause in `force` and not in `stand` is one whose ruling in force
    a passed fix answered: it has no ruling since its fix (RULING_SPENT).
    """
    lines = []
    for task in report["tasks"]:
        sid = task["scenario_id"]
        for cause in task["causes"]:
            pair = (sid, cause["id"])
            entry = stand.get(pair)
            if entry is not None:
                ruled = f"{entry['ruling']}: {entry['reason']}"
            elif pair in force:
                ruled = RULING_SPENT.format(reason=force[pair]["reason"])
            else:
                ruled = "no ruling"
            lines.append(f"  {sid} {cause['id']}: {ruled}")
    return lines or ["  None."]


def _fix_lines(records: dict[str, dict], active: set[str], *, last: bool) -> list[str]:
    """One line per fix record of `records` ({scenario id: record}), by its state.

    `active` holds the ids of the run's active artifact tasks, and `last` says
    whether the removals the rulings ask for would remove every one of them
    (rulings.removal_empties_the_run). An open fix names each cause it
    answers, in the record's order; a passed one the named assertions its check
    found changed and removed, or "none", and ends FIX_REMOVED once its task is
    no longer active, as after a later task_defect or a rejection of the fixed
    task; a failed one its first problem, and that its task is to be removed
    (FIX_FAILED), with check-refs' clause that no command can do it yet when
    `last` holds (FIX_FAILED_LAST), or that it was removed once the task is no
    longer active (FIX_FAILED_REMOVED).
    """
    lines = []
    for sid, record in records.items():
        state, check = fixes.state(record), record["check"]
        if state == fixes.OPEN:
            causes = ", ".join(answer["cause_id"] for answer in record["answered"])
            line = FIX_OPEN.format(sid=sid, stamp=record["started_at"], causes=causes)
        elif state == fixes.PASSED:
            line = FIX_PASSED.format(
                sid=sid,
                stamp=check["checked_at"],
                changed=", ".join(check["changed"]) or "none",
                removed=", ".join(check["removed"]) or "none",
            )
            if sid not in active:
                line += FIX_REMOVED
        else:
            if sid not in active:
                failed = FIX_FAILED_REMOVED
            else:
                failed = FIX_FAILED_LAST if last else FIX_FAILED
            line = failed.format(sid=sid, stamp=check["checked_at"], problem=check["problems"][0])
        lines.append(f"  {line}")
    return lines


def _listed(items: list[str]) -> list[str]:
    """`items` one per line under a part's header, or "None." when there is none."""
    return [f"  {item}" for item in items] or ["  None."]
