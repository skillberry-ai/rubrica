"""rb-orchestrate's contract, and the control-flow rules it must state.

The orchestrator is the one skill whose defects are silent in a *successful*
run: an orchestrator that passes extra context into a dispatch, or retries three
times, or treats an exit 2 as repairable, produces artifacts that all validate.
So these checks are about the rules being present in the prompt, and the live
exercise is a whole-pipeline run.
"""

from __future__ import annotations

import re

from rubrica_console.pipeline import _GATE_LINE

from rubrica.brief import FIX_FAILED, FIX_FAILED_LAST, FIX_FAILED_REMOVED, FIXES_HEADER
from rubrica.cli import CLEAN, FINDINGS, USAGE, subcommand_names
from rubrica.fixes import OWN_FILES
from rubrica.paths import STAGES
from rubrica.rulings import LAST_TASK_CLAUSE, LAST_TASK_UNSUPPORTED
from rubrica.skills import (
    CODE_ONLY_STAGES,
    ORCHESTRATOR,
    SECTIONS,
    load,
    section_body,
    skills_dir,
)

SKILL = skills_dir() / ORCHESTRATOR / "SKILL.md"
METHOD = "3. Method"


def _norm(text: str) -> str:
    """Whitespace-normalised, so a reflow does not break a phrase pin.

    399dba5 fixed exactly this in the extract/reconcile prose tests; the same
    risk applies here, so the two Task 20 predicates below use it too.
    """
    return re.sub(r"\s+", " ", text.lower())


def _sentences(text: str) -> list[str]:
    """Whitespace-normalised text split into sentences.

    A sentence, not a fixed-width character window, for the reason
    `gate_step` below gives: a window admits whatever the *next* sentence
    happens to say, and this file's prose is long enough that a 300-character
    radius reaches two paragraphs. The boundary is a period followed by
    whitespace, optionally through a closing `**` -- so a bolded lead-in ends
    a sentence -- which leaves `00-catalogue.json` and `manifest.json` intact
    because the character after their period is a letter.
    """
    return [s for s in re.split(r"\.(?:\*\*)?\s", text) if s.strip()]


# Ways English forbids something, for the interface-gate predicate below. A set
# rather than three literals inline, because the predicate's brittleness was
# measured: "and running `validate --stage synthesise-interfaces` is forbidden to
# you" is meaning-preserving and reded the earlier {must not, do not, never}
# spelling, which is the same reword-brittleness CLAUDE.md warns about.
#
# Widened, but not to bare "not", and the ceiling is measured rather than guessed.
# The prose this guards is B3's, not B4's -- B4 halts on a blocking gap and has
# nothing to do with synthesis, and a maintainer who blanks it, sees green and
# concludes the guard is vacuous has measured the wrong band. With B3's prohibition
# paragraph blanked (1132 characters) exactly one prose sentence still carries the
# command -- "when it printed at least one path, gate it with `rubrica validate
# --stage synthesise-interfaces --run <run>`, then `rubrica check-refs --run
# <run>`" -- and it already satisfies the empty-case half through "printed". So the
# prohibition half is the only thing discriminating there, and every token below is
# absent from that sentence deliberately: none of "gate", "then", "when", "path" or
# "run" may ever join this set, however natural it reads.
PROHIBITIONS: frozenset[str] = frozenset(
    {
        "must not",
        "do not",
        "never",
        "not run",
        "forbidden",
        "forbids",
        "prohibited",
        "refuse",
        "skip",
        "avoid",
    }
)


def prose_sentences(text: str) -> list[str]:
    """`text`'s sentences with every fenced code block removed first.

    The Method section opens with the whole-run block, which is fenced, ~2,900
    characters long, and contains almost no `. ` -- so `_sentences` returns the
    entire block as **one** pseudo-sentence. Any co-occurrence predicate over
    sentences is therefore satisfiable by that block alone, which is not a check of
    the prose at all.

    Measured, and it is not hypothetical: the interface-gate predicate below was
    green with its own paragraph deleted the moment the block's synthesis row was
    annotated with `if it printed nothing`, because the block then carried the
    command, `never yours`, and `printed` inside that one pseudo-sentence. Reading
    prose only is what makes the predicate about the prose.

    Not folded into `method_body`, deliberately, and the example is measured rather
    than assumed: folding it in reds
    `test_it_records_each_stage_and_each_decision`, whose `record-stage --run` needle
    exists exactly once in the whole section, at `SKILL.md:402`, inside a fence --
    *the Method must invoke record-stage*. That predicate is satisfied **by** the
    block, so stripping the block there would make it vacuous in the other
    direction.

    Not the stage roster, which is what an earlier draft of this docstring claimed:
    zero of its needles are block-only. Every `rb-*` name and every
    `CODE_ONLY_STAGES` name also appears in the prose bands, so
    `test_it_names_every_stage_it_dispatches` is unaffected by stripping. Measured
    by folding the strip into `method_body` and running the module: two tests red,
    that one not among them.
    """
    return _sentences(re.sub(r"```.*?```", " ", text, flags=re.DOTALL))


def whole_run_block() -> str:
    """The fenced whole-run block that opens the Method section.

    Its own reader, because the block and the prose are two audiences of one
    instruction and each can drift from the other: the block is framed as "every
    `rubrica` command shown is one you actually run", so a command shown there
    unconditionally *is* an instruction to run it, whatever a later band says.
    prose_sentences above exists to read everything except this; this reads only it.
    """
    match = re.search(r"```\n(.*?)```", method_body(), re.DOTALL)
    assert match, "the Method section no longer opens with a fenced whole-run block"
    return match.group(1)


def method_body() -> str:
    """The `## 3. Method` section only.

    Six of the assertions below scope to this rather than to `skill.body`,
    which `load()` sets to the *entire file* -- frontmatter and mandatory
    contract block included. Measured during Task 13's fix round: the
    frontmatter `description:` line alone satisfied the three-things test, and
    the contract block's own `invokes` list alone satisfied two thirds of the
    record-stage test. Section 3 is where the rules the docstrings name have to
    live, so it is what they are asserted against.
    """
    return section_body(load(SKILL), METHOD)


def gate_step(method: str, number: str) -> str:
    """The text of one human-gate step: its label up to the next step marker.

    Scoped to the step rather than to a fixed-width window after the label, so
    the assertion below cannot be satisfied by an artifact named in the
    *following* step -- which is what a lookahead window admits as soon as a
    stubbed gate carries a line or two of filler prose.
    """
    hit = re.search(rf"Human gate {number}", method)
    if hit is None:
        return ""
    rest = method[hit.end() :]
    stop = re.search(r"\n\n\*\*[AB]\d", rest)
    return rest[: stop.start()] if stop else rest


def step_body(method: str, label: str) -> str:
    """One numbered Method step's text, from its `**BN.` marker to the next one.

    Same reasoning as `gate_step` above, for the walk's steps rather than its
    gates, and measured rather than assumed. Every reconcile rule below lives in
    B3, and **two** of the four tests stay green with their own B3 paragraph
    deleted if they are asserted against the whole Method section instead: the
    concurrency cap, satisfied by the one-block walk's own `at most 3 members
    concurrently` marker, and the denominator flag, satisfied by B6's amendment
    rule. Both are real prose about a different place in the run, which is
    exactly the borrowing a scoped slice prevents.

    The count is two rather than three, corrected after measuring each test
    whole instead of only its regex half: the check-refs timing test *would*
    leak on its `after every member` clause, which B9 states verbatim for
    `rb-challenge`, but it also requires the literal `check_contradiction_parts`
    and that identifier appears exactly once in the file -- in the paragraph
    being deleted. So that one goes red either way, and the scoping is
    belt-and-braces for it rather than load-bearing. Recorded rather than
    trimmed to the two that need it, because the next rule added to B3 has no
    guarantee of carrying its own unique identifier.
    """
    hit = re.search(rf"\*\*{label}\.", method)
    if hit is None:
        return ""
    rest = method[hit.end() :]
    stop = re.search(r"\n\n\*\*[AB]\d", rest)
    return rest[: stop.start()] if stop else rest


def test_it_declares_no_stage_because_it_dispatches_them():
    contract = load(SKILL).contract
    assert "stage" not in contract
    assert "schemas" not in contract


def test_it_writes_the_decisions_log():
    assert load(SKILL).contract["writes"] == ["decisions"]


def test_it_declares_every_artifact_its_branches_read():
    """Pinned by set equality under a Task 13 ruling: `verdict` was added to
    `reads` because rule 8's three-way branch *is* the verdict value and no
    gate surfaces it in time (`validate` only schema-checks those files,
    `check-refs` never compares the value to anything, and `emit` reports a
    `re-seed` only at stage 6 and a `reject` not at all).

    `batches` joined it for the same shape of reason once `propose` became a
    fan-out: the roster of that fan-out is the batch ids `propose-batches` mints
    in code and writes to `02-batches/round-N.json`, a member cannot be
    dispatched without being told which one is its own, and nothing else
    surfaces those ids. What the orchestrator may take from that document is
    still only the ids -- a batch's `hole_refs` are the member's to read out of
    the same file -- but the read itself is a requirement, not a convenience.

    `calibration` joined it with the calibrate stage: gate 3 (B10) presents each
    artifact instance's calibration verdict in `05-calibration/`, and a gate
    cannot present a file the orchestrator may not read. No branch reads its
    fields: B9a acts on the lines of calibrate and the two gates.

    `report`, `replay_report`, `trials_report` and `rulings` joined it with the
    real runs and gate 4. B11 reports what smoke wrote: `07-report.json`,
    `07-replay.json` and `07-trials.json`. B12 acts on the rulings in force in
    `07-rulings.json`: a removal for a task defect, a stop for a pack defect. No
    branch reads a field of the three reports: B11 and B12 act on the lines of
    smoke and check-refs.

    Set equality rather than `<=`: `check_contract` only verifies each entry is
    a public `RunPaths` attribute, so both dropping `verdict` again and quietly
    widening this list to an artifact no requirement needs would otherwise pass
    every check in the build.
    """
    assert set(load(SKILL).contract["reads"]) == {
        "manifest",
        "world_model",
        "batches",
        "scenarios",
        "coverage_latest",
        "verdict",
        "calibration",
        "report",
        "replay_report",
        "trials_report",
        "rulings",
    }


def test_it_has_the_five_sections():
    assert all(section in load(SKILL).headings for section in SECTIONS)


def test_it_invokes_every_subcommand_the_loop_needs():
    """Not every subcommand -- compare-gold, diff-runs and sample-for-review are
    measurement tools the orchestrator does not run. But every one it does
    declare must be real, which check_contract already enforces; this pins the
    ones the loop cannot work without.
    """
    invokes = set(load(SKILL).contract["invokes"])
    required = {
        "check-skills",
        "validate",
        "check-refs",
        "record-stage",
        "decide",
        # The loop's three code steps. Without propose-batches there is no
        # fan-out roster, without propose-seal no scenario list for score to
        # read, and without score-seal no coverage document to branch on -- so
        # an orchestrator that does not know they exist cannot run a round at
        # all, which is exactly what this set is for.
        "propose-batches",
        "propose-seal",
        "score-seal",
        "dedupe-candidates",
        # The pack's gate on an artifact run (B9a). It is code, so no skill
        # runs it, and an orchestrator that does not invoke it carries an
        # artifact instance to gate 3 that nothing has run.
        "calibrate",
        "emit",
        "smoke",
        # A task's one fix at gate 4 (B12a). Both are code, and the fix
        # dispatch denies them to the member, so the orchestrator runs them.
        "fix-start",
        "fix-check",
    }
    assert required <= invokes, f"missing: {sorted(required - invokes)}"
    assert invokes <= set(subcommand_names())


def test_it_names_every_stage_it_dispatches():
    """Derived from STAGES, so adding a stage fails here until the loop mentions
    it. The two code-only stages are named as well: intake mints the run and
    smoke scores it, and an orchestrator that does not know they exist skips them.

    Strengthened during Task 13's fix round: scoped to the Method section,
    because against the whole body the `smoke` half was satisfied by the
    mandatory contract block's own `invokes` list -- deleting every prose
    mention of smoke left it green. Same two-sides-from-one-source shape as the
    record-stage test below. `intake` and the seven `rb-*` names did require
    real prose even before the scoping.
    """
    method = method_body()
    for stage in STAGES:
        if stage in CODE_ONLY_STAGES:
            assert stage in method, f"the loop never mentions the code stage {stage!r}"
        else:
            assert f"rb-{stage}" in method, f"the loop never dispatches rb-{stage}"


def test_the_whole_run_block_shows_the_interface_gate_as_conditional():
    """The block must not instruct the command its own prose forbids.

    `validate --stage synthesise-interfaces` accuses a run whose target declares no
    tool (see the predicate above and
    test_the_interface_gate_over_a_run_with_no_services_names_the_run_root), so B3
    forbids it there. The block is framed as "every `rubrica` command shown is one
    you actually run" and nothing in it says the bands override it -- so a row
    showing that gate unconditionally contradicts the prose, and an orchestrator
    that reads the block and skims the band still spends its one repair attempt on
    a correct run. This is the shape `propose-batches` avoids by carrying no
    `validate` row at all, only `# no closable holes -> leave the loop`.

    Asserted over the block alone rather than the section: the prose predicate above
    deliberately strips fenced blocks, so without this nothing checks the block at
    all -- and the block is where this contradiction was introduced.
    """
    lines = [
        line for line in whole_run_block().splitlines() if "validate --stage synthesise" in line
    ]
    assert len(lines) == 1, f"expected one gate row for synthesis, found {lines}"
    assert lines[0].lstrip().lower().startswith("if "), (
        "the block shows `validate --stage synthesise-interfaces` unconditionally: "
        f"{lines[0]!r}. Every command in this block is one the orchestrator runs, so "
        "the condition has to be visible here and not only in B3"
    )
    skips = [
        line
        for line in whole_run_block().splitlines()
        if ("printed nothing" in line or "no path" in line or "no service" in line)
        and ("skip" in line or "not" in line)
    ]
    assert skips, "the block never shows what to do when synthesis printed no path"


def test_the_orchestrator_disclaims_survey_triage_and_gate_zero():
    """`survey` and the triage family both precede intake, and gate 0 precedes
    the orchestrator's own dispatch entirely -- it never runs `rubrica survey`,
    never dispatches any triage pass, and never holds gate 0 itself. A reader
    of this file needs the whole pipeline in view, not just the stages this
    skill dispatches, so the Method section must say where its own walk picks
    up *and* that none of what precedes it is the orchestrator's.

    Scoped to one sentence, and not by accident. Task 14 removed the
    monolithic `triage` stage, which made the predecessor's `"triage" in body`
    vacuous overnight: `triage` is a substring of all five `triage-*` names,
    and the roster test above already requires every one of them somewhere in
    this section, so the token could no longer be attributed to the
    disclaimer. Requiring the disclaiming *sentence* to carry it restores the
    attribution. Deliberately tolerant of how the family is spelled there --
    five names, or one "the triage family" -- because that is editorial, while
    the disclaimer itself is not.
    """
    sentences = _sentences(_norm(method_body()))
    disclaimers = [s for s in sentences if "never" in s or "not yours" in s]
    assert disclaimers, "the Method section disclaims nothing at all"
    assert any("rubrica survey" in s and "triage" in s and "gate 0" in s for s in disclaimers), (
        "no single sentence disclaims survey, the triage family and gate 0 together"
    )


def test_it_forbids_the_interface_gate_when_synthesis_printed_no_path():
    """The gate that accuses a correct run, and the one instruction that closes it.

    `01-interfaces/` holds one document per service, so a target whose corpus
    declares no tool produces none -- `rb-reconcile-services` is instructed to write
    `services: []` for one, and synthesis then exits 0 having printed nothing.
    `validate --stage synthesise-interfaces` over that run exits 1 against the run
    root ("produced no interface artifact"), which would send this skill to spend
    its single repair attempt on a pass that would honestly write `services: []`
    again. Measured before this prose existed, on a run with every `tool` claim
    removed: synthesis 0 with empty stdout, `validate --stage reconcile-services` 0,
    `check-refs` 0, this gate 1.

    Scoped to one sentence of the Method section, and required to carry the
    prohibition together with the command it prohibits: `synthesise-interfaces`
    appears in that section several times by necessity (the dispatch table, the
    exit-code paragraph), so an unscoped check would be satisfied by prose that
    never states the condition. Tolerant of how the empty case is spelled --
    "printed nothing", "no path", `services: []` -- and, since the fix round that
    measured it, equally tolerant of how the prohibition is spelled: PROHIBITIONS
    above holds the vocabulary, and its comment records both why it was widened
    ("is forbidden to you" reded the earlier three-token spelling) and the ceiling
    on widening it further (with B3's prohibition paragraph blanked, one prose
    sentence still carries the command *and* satisfies the empty-case half, so the
    prohibition half is the whole discriminator there).

    The band is **B3**, where synthesis is run, and every citation here says so.
    Measured, because the four that used to say B4 were citing a measurement:
    blanking all 2,130 characters of B4 leaves this test and the block test green,
    while removing B3's synthesis prose fails this one.

    The rule is B6 step 1's, one band earlier, and that step's own version is pinned
    by test_the_batches_gate_over_a_run_with_no_plan_names_the_run_root in
    tests/unit/test_validate.py rather than here.
    """
    sentences = prose_sentences(_norm(method_body()))
    assert any(
        "validate --stage synthesise-interfaces" in s
        and any(prohibition in s for prohibition in PROHIBITIONS)
        and ("print" in s or "no path" in s or "services: []" in s)
        for s in sentences
    ), (
        "no single sentence of the Method section's prose forbids "
        "`validate --stage synthesise-interfaces` AND says which run it applies to"
    )
    # Both halves in one sentence, and over prose rather than the whole section:
    # two vacuities were measured here, one after the other. Splitting this into
    # two assertions let the fenced block satisfy the command-plus-prohibition half
    # alone (`-- not yours`, `never yours`); and once the block's synthesis row was
    # annotated `if it printed nothing`, the block satisfied all three tokens at
    # once and the predicate passed with its own paragraph deleted. prose_sentences
    # is the fix for the second, one co-occurrence for the first.


def test_the_orchestrator_knows_gate_zero_decides_what_the_run_can_know():
    """The reason this gate is different in kind from 1-3: a model that both
    selects the inputs and ratifies the selection makes triage unfalsifiable.

    Scoped to the whole file rather than the Method section, because the
    explanation of *why* gate 0 differs is framing for the reader, not a step
    in the walk -- it can live anywhere the prose puts it.
    """
    body = _norm(load(SKILL).body)
    assert "what the run can" in body


def test_it_states_all_three_exit_codes_and_what_each_means():
    """The branch. An orchestrator that treats 2 as repairable spends its one
    repair attempt on a misconfigured harness and then halts anyway, with the
    real cause buried.

    Strengthened during Task 13's fix round. The original was
    `all(c in body for c in "012")` plus `"exit" in body` and
    `"misconfigur" in body`: measured, "0"/"1"/"2" occur 34/46/36 times in a
    conforming file (section numbers, `0.1`, `02-scenarios.json`) and "exit" 21
    times, so deleting the entire exit-code statement left all eleven tests
    green on the surviving "misconfigured" in refusal condition 3.

    Each code must now be named *as an exit code* beside its own meaning. The
    first form shipped anchored on the bold `| **0** |` table cell, which bound
    the property and then over-coupled to the markup: reformatting the table
    into flowing prose -- an edit that fully preserves the rule -- broke a
    still-conforming file. Measured in fix round 2, the `exits? N` anchor is
    better on both axes at once: it cuts the Method-section search space from
    26 and 18 bare digit occurrences for codes 1 and 2 down to 6 and 6, it goes
    False for **all three** codes when A3 is deleted, and it stays True through
    a prose rewrite of the same rule.

    `stdout` rather than `findings` for exit 1, deliberately: the branch table's
    own "exits 1 | Re-dispatch that stage once, findings appended" row would
    otherwise satisfy this code on its own, and one leaking code in a
    three-code assertion is one code with no gate on it.

    The numbers come from `cli`'s own constants
    rather than hand-typed: the prose is a claim about what the code returns, so if
    `cli.FINDINGS` ever changed, a test pinned to "1" would stay green while the
    orchestrator branched on a code the CLI no longer emits.
    """
    method = method_body()
    for code, meaning in ((CLEAN, "clean"), (FINDINGS, "stdout"), (USAGE, "misconfigur")):
        assert re.search(rf"exits?[- ]{code}\b.{{0,140}}{meaning}", method, re.I | re.S), (
            f"exit {code}'s meaning is not stated in the Method section"
        )


def test_it_states_the_repair_is_bounded_to_one_attempt():
    """Strengthened during Task 13's fix round. The original was
    `("once" in body or "one repair" in body) and "halt" in body`: measured,
    "once" and "halt" both occur many times over in unrelated prose -- "once"
    carries the dispatch protocol's own advice and the re-seed budget, and "halt"
    is what five different rules do -- and "one repair" is in the frontmatter
    `description:` line, so deleting the whole bounded-repair rule left all
    eleven tests green.

    The two phrases this paragraph used to quote, and the count beside them, were
    dropped when the propose fan-out landed. One of them lived in the paragraph
    arguing that propose could not be a fan-out, which is gone, so the count was
    no longer true and the quotation sent a reader looking for text that is not
    there -- and the other is hard-wrapped in the skill, so grepping for it fails
    even though the sentence is still on the page. Neither was load-bearing: the
    measurement's point is that the tokens are common, not how common.

    What has to be stated is the bound itself: the *same* stage, re-dispatched
    *once*, and no third attempt.
    """
    method = method_body()
    assert re.search(r"(same stage|re-dispatch).{0,80}once", method, re.I | re.S), (
        "the Method must say the same stage is re-dispatched once"
    )
    assert "third" in method.lower(), "the Method must rule out a third dispatch"


def test_it_states_the_three_things_a_dispatch_receives():
    """The contract. An orchestrator that threads context through has removed
    the isolation the fan-out design was chosen for, and every artifact still
    validates.

    Strengthened during Task 13's fix round, and this was the worst of the
    seven: the original three substring checks were **all satisfied by the
    frontmatter `description:` line alone**, because `load()` sets `body` to the
    whole file. It constrained no prose at all, and deleting every statement of
    the rule left all eleven tests green.

    The three now have to be named together, in one Method passage, in order.
    """
    assert re.search(r"run directory.{0,120}stage name.{0,120}skill", method_body(), re.I | re.S), (
        "the Method must name the run directory, the stage name and the skill together"
    )


def test_it_names_the_three_human_gates_and_the_no_gate_flag():
    """Strengthened during Task 13's fix round. The original was
    `"--no-gate" in body and body.lower().count("gate") >= 4`: measured,
    "gate" occurs 69 times in a conforming file because it is this project's
    word for validate and check-refs ("gate with", "the reachability gate",
    "both gates"), and the frontmatter contributes two on its own. Deleting all
    three human gates and A7 entirely left all eleven tests green on one
    surviving `--no-gate` mention.

    Strengthened again in fix round 2. The first version required only that
    three distinct "Human gate N" labels exist, which is an improvement on a
    "gate" count and still not the property: measured, a file reducing B5, B7
    and B10 to bare `**B5. Human gate 1.**` stubs passed it, so zero gates
    could be *described*. Each label must now sit in a step that names what is
    reviewed there -- an artifact of the run.

    What this does and does not bound, stated so the docstring does not outrun
    the predicate: it requires each gate to name the artifact presented, and it
    does **not** check that the step explains the judgment to be made there
    (gate 1's "resolve contradictions, rule on gaps"). That much rests on spec
    review and the live exercise. The artifact reference is scoped to the gate's
    own step, so a stub cannot borrow the next step's.
    """
    method = method_body()
    assert "--no-gate" in method
    for number in ("1", "2", "3"):
        step = gate_step(method, number)
        assert step, f"human gate {number} is not identified in the Method section"
        assert re.search(r"`[^`\n]+\.json`|verdicts", step), (
            f"human gate {number} does not name what is reviewed there"
        )


def test_it_states_that_a_waived_finding_is_not_part_of_a_repair_request():
    """A4's last rule, and the one that closes the finding-waiver branch.

    A `[waived] ` line is a finding a human read, ruled correct, and recorded as
    unrepairable in the stage the finding names. Appending one to a repair prompt
    hands a stage a request it cannot satisfy: it either attempts a fix nobody
    believes is available, or refuses because the finding names an artifact
    outside its `writes` -- the exact stall the waiver mechanism exists to remove.
    A4's own budget rule records what an unpinned rule in this file costs: a
    weaker version of that test let the whole bounded-repair rule be deleted with
    every test green, so this one is pinned rather than trusted to survive a
    reflow.

    Scoped to the Method section and asserted as a co-occurrence, and the
    discrimination is measured rather than argued from where the word appears:
    `waived` is now written in several places in this file -- A3's exit-code table
    and invariant 4's pre-report check among them -- so deleting this paragraph
    from a copy under RUBRICA_SKILLS_DIR is what shows the predicate still fails
    without it, which it does.

    `(never|not|no|forbidden)` rather than a single spelling, for the reason
    PROHIBITIONS above exists -- English has several ways to forbid a thing and a
    reword between them changes nothing. `no|forbidden` is there because the
    narrower `(never|not)` was measured false-red: "has no place in any repair
    dispatch, and appending one to a repair prompt is forbidden" prohibits exactly
    what the shipped sentence prohibits, and turned this test red as completely as
    deleting the paragraph did.

    The noun is alternated for that same reason, and this one is measured rather
    than anticipated: the first version of this predicate required the literal
    "repair prompt", and rewording the paragraph to "the prompt of a repair
    dispatch" -- which forbids exactly the same thing -- turned it red. That is the
    phrase-pin failure this repository has taken before, in a predicate written to
    guard against reflow.

    Read through `_norm` for a second measured reason, and it is the same class
    caught one layer down: with the raw section text, "Do not put one in a repair
    request" **also** failed, because the skill hard-wraps between `repair` and
    `request` and a literal space cannot cross a newline. `_norm` collapses
    whitespace, which is what the two Task 20 predicates above already use it for.
    """
    assert re.search(
        r"\[waived\].{0,200}(never|not|no|forbidden).{0,140}repair (prompt|dispatch|request)",
        _norm(method_body()),
        re.S,
    ), "the Method must say a `[waived] ` line is never appended to a repair prompt"


def test_it_states_that_a_rejection_does_not_loop_back_to_propose():
    """Deferred on purpose: looping after instantiation makes run cost unbounded.
    An orchestrator that loops instead of reporting an honest hole turns a
    bounded run into an open-ended one.

    Strengthened during Task 13's fix round. The original was
    `"reject" in body and "hole" in body`: measured, "reject" occurs 27 times
    and "hole" 18 in ordinary coverage vocabulary, the predicate never
    mentioned `propose` at all, and deleting both the reject branch and the
    whole no-loop-back rule left all eleven tests green.

    The deferral and its consequence must be stated together: no return to
    propose, and an honest hole instead.
    """
    assert re.search(
        r"(does not|never).{0,60}(loop back|return).{0,40}propose.{0,300}hole",
        method_body(),
        re.I | re.S,
    ), "the Method must say a rejection does not go back to propose, and leaves a hole"


def test_it_records_each_stage_and_each_decision():
    """Strengthened during Task 13's fix round. Two of the original three
    predicates were satisfied by the **mandatory contract block**: `invokes`
    declares both `record-stage` and `decide`, and `check_contract` requires
    that block to exist -- so deleting both steps entirely left all eleven
    tests green on §2's lone `skill_sha256` mention. Two-sides-from-one-source
    inside a single prompt, where one side is a structure the plan itself
    mandates.

    Both commands must now be *invoked* in the Method, with the flags a caller
    actually needs, and the digest named where the recording step is. Note the
    fix that made the third assertion satisfiable at all: `skill_sha256` was
    moved into the `record-stage` step, rather than the predicate being scoped
    around its absence.
    """
    method = method_body()
    assert "record-stage --run" in method, "the Method must invoke record-stage"
    assert "decide --run" in method, "the Method must invoke decide"
    assert "skill_sha256" in method, "the recording step must name the digest it writes"


def test_b3_caps_the_contradict_fan_out_at_three_concurrent_members():
    """The widest fan-out in the run, against a shared gateway. Envoy returns
    `upstream connect error ... reset reason: connection timeout` intermittently
    at five or more concurrently streaming dispatches, and one to three was
    measured clean, so the cap is a mitigation the orchestrator has to carry --
    nothing in the artifacts records that it was dropped.

    Scoped to B3 and stated as an alternation rather than one phrase: the
    property is that the step names a bound of three on concurrent members, not
    that it spells the bound "at most three", so a meaning-preserving reword
    ("no more than 3 at a time") must stay green while deleting the rule goes
    red.
    """
    b3 = step_body(method_body(), "B3")
    assert b3, "B3 is not a labelled step in the Method section"
    assert re.search(
        # The bound, however it is spelled, then a word for simultaneity within a
        # sentence of it. The first draft of this pattern listed "never more than"
        # as one fixed phrase and went red on the reword "Never dispatch more than
        # 3 ... in parallel", which preserves the rule exactly -- the negation and
        # the comparative can have words between them, so the pattern allows that
        # rather than enumerating the ways an author might separate them.
        r"(?:at most|(?:no|not|never)\b[^.]{0,40}\bmore than|limit\w*[^.]{0,30}\bto|"
        r"cap\w*[^.]{0,30}\b(?:at|to))\s*(?:three|3)\b"
        r".{0,120}(?:at a time|concurrent|at once|in parallel|side by side)",
        b3,
        re.I | re.S,
    ), "B3 must bound the rb-reconcile-contradict fan-out to three concurrent members"


def test_b3_separates_the_concurrency_cap_from_the_reset_the_split_addresses():
    """Two different gateway failures, and the whole risk is a later reader
    "fixing" one by reasoning about the other: capping concurrency does not
    shorten a dispatch, and shortening a dispatch does not make the gateway
    tolerate more of them at once. So B3 has to say they are different, not just
    happen to describe both.
    """
    b3 = step_body(method_body(), "B3")
    assert re.search(r"different failure|not the same failure|unrelated to", b3, re.I), (
        "B3 must say the concurrency cap and the idle reset are different failures"
    )
    assert re.search(r"idle reset|zero bytes|zero-byte", b3, re.I), (
        "B3 must name the reset the pass split addresses, or the distinction has no second half"
    )


def test_b3_defers_the_contradict_check_refs_until_every_member_has_finished():
    """Exactly B9's rule, for the run's other fan-out with a run-global checker:
    `refs.check_contradiction_parts` reports every subject with no part from the
    moment `01-contradictions/` exists, so mid-fan-out findings are about members
    still in flight. Pinned on the checker's own function name, which is a code
    identifier rather than a phrase, plus the timing rule -- either alone would be
    satisfiable by prose that named the mechanism without stating when to run it.
    """
    b3 = step_body(method_body(), "B3")
    assert "check_contradiction_parts" in b3, "B3 must name the checker whose timing this is"
    assert re.search(
        r"check-refs\b.{0,120}(only )?(after|once) (every|all) member",
        b3,
        re.I | re.S,
    ), "B3 must defer check-refs until every contradict member has finished"


def test_b3_invokes_the_seal_as_code_and_reserves_the_denominator_flag():
    """`reconcile-seal` is code, not a dispatch, and it takes the number rather
    than inferring it precisely so the denominator cannot move without a decision
    behind it. An orchestrator that passes `--denominator-version` by habit hands
    back the silent bump B6's rule exists to prevent, so the flag's condition has
    to be stated where the seal is invoked, not only where the amendment rule
    lives.
    """
    b3 = step_body(method_body(), "B3")
    assert "rubrica reconcile-seal --run <run>" in b3, "B3 must invoke the seal as code"
    assert re.search(
        # Either order. Proximity is the property -- the flag named beside the
        # decision it costs -- and which clause an author puts first is not.
        r"--denominator-version.{0,400}decisions\.md|decisions\.md.{0,400}--denominator-version",
        b3,
        re.I | re.S,
    ), "B3 must tie --denominator-version to a decision recorded in decisions.md"


def test_the_orchestrator_is_told_which_passes_a_phase_skips():
    """rb-orchestrate dispatches extract through emit and is the only party that can
    decline to dispatch a pass. The two it must skip are named in its Method section
    beside the manifest field that says so -- and beside the instruction not to record
    a stages entry for either, because a pass that never ran has no digest to hash."""
    section = section_body(load(SKILL), METHOD).lower()
    assert "phase" in section
    assert "reconcile-subjects" in section and "reconcile-contradict" in section
    assert "manifest.stages" in section


def test_the_orchestrator_refuses_to_declare_a_phase_itself():
    """Gate 0's argument, one stage further out. The party that selects the inputs
    must not also ratify the selection, and rb-orchestrate holds gates 1 through 3 --
    so an orchestrator that could declare a deferral would be narrowing the run's
    evidence and then reviewing the result of its own narrowing.

    The refusal names where the decision does live, which is what keeps it an
    instruction rather than a prohibition with no action attached."""
    section = section_body(load(SKILL), "5. Refusal conditions").lower()
    assert "defer" in section
    assert "triage-slices" in section
    assert "--defer-kind" in section


def _invariant(number: int) -> str:
    """One numbered item of the Invariants section, up to the next item."""
    section = section_body(load(SKILL), "4. Invariants")
    hit = re.search(rf"^{number}\. ", section, re.M)
    assert hit, f"the Invariants section has no item {number}"
    rest = section[hit.end() :]
    stop = re.search(r"^\d+\. ", rest, re.M)
    return rest[: stop.start()] if stop else rest


def test_a1_and_invariant_1_name_the_fix_notice():
    """B12a's dispatch carries the fix notice, which the script builds from fix.json. A1's
    named exceptions list every notice the script builds, the fix notice too, and
    invariant 1 defers to that list rather than naming two of them, so the skill does not
    say "nothing else, ever" of a notice it sends."""
    a1 = _norm(step_body(method_body(), "A1"))
    exceptions = a1[a1.find("**two named exceptions") :]
    assert "the fix notice" in exceptions and "`07-fixes/<sid>/fix.json`" in exceptions, (
        "A1's named exceptions must name the fix notice B12a's dispatch carries"
    )
    first = _norm(_invariant(1))
    assert "plus a notice a1 names" in first, "invariant 1 must defer to A1's list"
    assert "`alternative_answers` on a repair" not in first, "invariant 1 still names two notices"


def test_the_record_stage_rules_name_every_code_stage():
    """A5 and invariant 4 each say which stages are code and so are not recorded.

    Derived from `CODE_ONLY_STAGES`, so a new code stage fails here until both
    lists name it. Each list is read alone: a stage that only one of them names
    leaves the other telling the orchestrator to look for a skill that does not
    exist.
    """
    a5 = step_body(method_body(), "A5")
    invariant_4 = _invariant(4)
    for stage in sorted(CODE_ONLY_STAGES):
        assert f"`{stage}`" in a5, f"A5 does not name the code stage {stage!r}"
        assert f"`{stage}`" in invariant_4, f"invariant 4 does not name the code stage {stage!r}"


# ---------------------------------------------------------------------------
# calibrate, on a run with an artifact scenario
# ---------------------------------------------------------------------------


def _b9a() -> str:
    """B9a, the calibration step, whitespace-normalised and lower-cased."""
    return _norm(step_body(method_body(), "B9a"))


def _branch_rows() -> list[str]:
    """The rows of the branch table, one string each."""
    method = method_body()
    start = method.find("### The branch table")
    assert start >= 0, "the Method section has no branch table"
    return [line for line in method[start:].splitlines() if line.startswith("| ")]


def test_the_whole_run_block_runs_calibrate_before_gate_3_on_an_artifact_run():
    """After challenge and its B9 follow-up, and before gate 3: calibrate, its
    layer-1 gate, then check-refs.

    The row must carry its condition. The block is framed as "every `rubrica`
    command shown is one you actually run", so a calibrate row with no condition
    is an instruction to run it on every run, whatever B9a says.
    """
    rows = whole_run_block().splitlines()
    challenge = [i for i, row in enumerate(rows) if "fan out rb-challenge" in row]
    gate_3 = [i for i, row in enumerate(rows) if "HUMAN GATE 3" in row]
    assert challenge and gate_3, "the block no longer shows challenge and gate 3"
    gated = [
        i
        for i, row in enumerate(rows)
        if re.search(r"rubrica calibrate --run.*validate --stage calibrate.*check-refs", row)
    ]
    assert gated, "no row runs calibrate, then validate --stage calibrate, then check-refs"
    assert challenge[0] < gated[0] < gate_3[0], "the calibrate row is not after challenge"
    assert "artifact scenario" in rows[gated[0]], "the calibrate row does not say when it runs"


def test_b9_runs_calibrate_before_the_check_refs_that_follows_the_members():
    """On an artifact run, check-refs after the challenge members comes after
    calibrate, so it never reads a verdict older than the instance files.

    Prose only, and B9's own: the block above states the same order, and
    without the scoping that row alone would satisfy this test.
    """
    b9 = step_body(method_body(), "B9")
    assert any(
        "rubrica calibrate --run" in s and "check-refs" in s and "before" in s and "artifact" in s
        for s in (_norm(s) for s in prose_sentences(b9))
    ), "B9 must run calibrate before the check-refs that follows the members"


def test_b9a_says_which_runs_have_an_artifact_scenario():
    """No decorative condition. The orchestrator branches on whether the run has
    an artifact scenario, so the step must say how its reads show that: a
    scenario's `capability_refs` and each capability's `binding`.
    """
    b9a = _b9a()
    assert "capability_refs" in b9a and "`binding.kind`" in b9a, (
        "B9a must say how the scenario list and the world model show an artifact scenario"
    )


def test_b9a_repairs_a_failing_instance_in_the_order_its_rejection_needs():
    """re-dispatch rb-instantiate, re-dispatch rb-challenge, act on its verdict
    as B9 says, run calibrate again, and only then a rejection through rb-score.

    The order is the code's, not a style. calibrate must run after the
    instantiate re-dispatch and before a rejection of an accepted instance:
    the rejection cites the verdict of the instance as it is now, and
    dispatch-stage.sh refuses one whose verdict is out of date.
    """
    assert re.search(
        r"re-dispatch `rb-instantiate`.*?re-dispatch `rb-challenge`.*?as b9 says"
        r".*?`rubrica calibrate --run.*?again.*?re-dispatch `rb-score`"
        r".*?`rubrica propose-seal.*?`rubrica score-seal",
        _b9a(),
        re.S,
    ), "B9a must give the repair loop in order, ending in the rejection and both seals"


def test_b9a_names_what_each_re_dispatch_carries():
    """The calibrate lines for the instance go to rb-instantiate, verbatim, and the
    rejection names `failed_calibration`. The two carriers dispatch-stage.sh
    uses for the same payloads are named, so the two drivers cannot drift.
    """
    b9a = _b9a()
    assert re.search(r"`rb-instantiate`.{0,300}calibrate.{0,120}lines.{0,200}verbatim", b9a, re.S)
    assert "`rubrica_findings_file`" in b9a, "B9a must name RUBRICA_FINDINGS_FILE"
    assert "`rubrica_reject=" in b9a, "B9a must name RUBRICA_REJECT"
    assert "`failed_calibration`" in b9a, "B9a must name the rejection's reason"


def test_b9a_shares_the_one_re_dispatch_with_re_seed_and_records_it():
    """One re-dispatch per instance, for a re-seed or a calibration repair, not
    one of each. It is the orchestrator's to count, and decisions.md holds it.
    """
    assert any(
        "re-seed" in s and "one re-dispatch" in s and ("decide" in s or "decisions.md" in s)
        for s in _sentences(_b9a())
    ), "B9a must say the re-dispatch is shared with re-seed and recorded with decide"


def test_b9a_spends_no_repair_on_a_verdict_calibrate_writes_again():
    """A check-refs finding on a verdict under 05-calibration/ that says to re-run
    calibrate is fixed by running the code stage, not by a re-dispatch. Any other
    finding there names a file no stage the orchestrator dispatches writes, and
    calibrate never removes a verdict, so it is a harness problem to report.
    """
    b9a = _b9a()
    rerun = r"05-calibration/.{0,300}run `rubrica calibrate --run.{0,200}no repair"
    assert re.search(rerun, b9a, re.S), (
        "B9a must map a stale or missing verdict to a calibrate run, with no repair spent"
    )
    assert re.search(r"any other finding.{0,200}05-calibration/.{0,300}halt", b9a, re.S), (
        "B9a must halt on any other finding under 05-calibration/"
    )


def test_b9a_does_not_repair_the_same_failure_twice():
    """check-refs after calibrate names the files a failing verdict blames: the
    same failures calibrate printed. Spending A4's repair on them as well would
    give the instance two re-dispatches.
    """
    assert any("check-refs" in s and "same" in s and "a4" in s for s in _sentences(_b9a())), (
        "B9a must say check-refs' findings on a failing verdict are not a second repair"
    )


def test_a3_names_the_known_exit_2_refusals():
    """Exit 2 is not always a misconfigured harness. calibrate, two of the seals
    and propose-batches refuse an artifact run they cannot carry; emit refuses an
    unusable pack, pack code that fails to load, a render_input result of the
    wrong type, a context file over the size limit or a pack without
    render_input.py (`--format aeh`), and a suite template folder missing a file
    it copies (either format), as rb-emit lists them. Each prints one stderr
    line. The step names them, so the report says what happened, and they
    halt like any other 2, with no repair spent.
    """
    a3 = _norm(step_body(method_body(), "A3"))
    assert "known refusal" in a3, "A3 must call these exit 2s known refusals"
    assert "`rubrica calibrate" in a3 and "`packerror`" in a3 and "`packs`" in a3
    for seal in ("`reconcile-seal`", "`propose-batches`", "`score-seal`"):
        assert seal in a3, f"A3 must name {seal}'s refusal of an unusable pack"
    # One sentence, not a window: the paragraph's last sentence says no
    # re-dispatch "puts a suite template in place", which a window reaches.
    emit = [s for s in _sentences(a3) if "`emit --format aeh` exits 2" in s]
    assert emit, "A3 must name the exit 2s of emit --format aeh"
    assert re.search(r"not usable|unusable", emit[0]), "A3 must name an unusable pack"
    assert "`render_input.py`" in emit[0], "A3 must name a pack without render_input.py"
    assert "suite template" in emit[0], "A3 must name missing suite templates"
    assert re.search(r"fails? to load", emit[0]), "A3 must name pack code that fails to load"
    assert re.search(r"`?render_input`?.{0,40}wrong type", emit[0]), (
        "A3 must name a render_input result of the wrong type"
    )
    assert re.search(r"context file.{0,40}(size limit|too large)", emit[0]), (
        "A3 must name a context file over the size limit"
    )
    assert re.search(r"known refusal.{0,600}halt.{0,200}no repair", a3, re.S), (
        "A3 must say a known refusal halts with no repair spent"
    )


def test_the_exit_2_refusal_names_the_known_refusals():
    """The refusal condition for exit 2 says the same as A3, in its own words."""
    refusals = _norm(section_body(load(SKILL), "5. Refusal conditions"))
    assert re.search(r"exits 2.{0,900}known refusal", refusals, re.S), (
        "the exit-2 refusal condition must name the known refusals"
    )


def _b11() -> str:
    """B11 up to the next step, B12, or up to the branch table if none follows.

    step_body stops at the next step marker. Were B11 the last step, its slice
    would run on through every row of the table, and a row such as "`smoke`
    verdict is not `healthy`" would then satisfy a B11 predicate with the
    step's own prose deleted. The cut at the table keeps that from coming back
    if B12 ever moves.
    """
    return _norm(step_body(method_body(), "B11").split("### The branch table")[0])


def test_b11_runs_emit_in_the_format_each_kind_of_scenario_needs():
    """The default format carries tool scenarios only. An orchestrator that
    re-emits in that format alone, on a run with artifact scenarios, ships no
    artifact test and sees only a note on stderr.
    """
    assert re.search(r"tool scenarios.{0,40}`--format aeh` for artifact scenarios", _b11()), (
        "B11 must say rb-emit runs --format aeh for the artifact scenarios"
    )


def test_b11_halts_on_an_emit_exit_2_without_smoke():
    """An exit 2 from emit, in either format, halts with no smoke run."""
    assert re.search(r"exits 2.{0,200}halt.{0,40}do not run `smoke`", _b11(), re.S), (
        "B11 must say an emit exit 2 halts without running smoke"
    )


def test_b11_replays_the_dataset_with_no_roster():
    """A run with no tool scenario has no package, but its dataset has cases.
    smoke replays them through the shipped judge, and that needs no roster: an
    orchestrator that skipped smoke there would ship a judge nothing has run.
    """
    b11 = _b11()
    assert re.search(
        r"when `06-dataset/` has a case, `smoke` replays.{0,200}`07-replay\.json`.{0,40}"
        r"needs no roster",
        b11,
        re.S,
    ), "B11 must say smoke replays the dataset with no roster"
    assert "rubrica smoke --run <run> # 06-dataset/ has a case, 06-suite/ has no package" in b11


def test_b11_adds_agents_only_when_the_suite_has_a_package():
    """smoke refuses a run with packages and no --agents (exit 2), and a roster
    on a run with no package is unused, so the flag follows 06-suite/."""
    b11 = _b11()
    assert re.search(r"add `--agents <roster>` only when `06-suite/` has a package", b11), (
        "B11 must tie --agents to a package in 06-suite/"
    )
    assert "rubrica smoke --run <run> --agents <roster> # 06-suite/ has a package" in b11
    assert re.search(
        r"the roster is the operator's file.{0,80}if `06-suite/` has a package and none was "
        r"supplied, ask for one and stop",
        b11,
        re.S,
    ), "B11 must ask for a roster only when the suite has a package"


def test_b11_reports_a_replay_finding_as_a_suite_defect():
    """A smoke finding on a case under 06-dataset/ indicts the shipped judge or
    the pack, not any agent: it is reported, as a verdict other than healthy is,
    and not repaired."""
    sentences = [s for s in _sentences(_b11()) if "finding on a case under `06-dataset/`" in s]
    assert sentences, "B11 must say what a smoke finding on a dataset case is"
    assert "suite defect" in sentences[0]
    assert re.search(r"report it.{0,120}do not repair it", _b11()), (
        "B11 must say to report a replay finding and not repair it"
    )


def test_the_whole_run_block_runs_smoke_with_the_flags_each_folder_needs():
    """The block is framed as "every `rubrica` command shown is one you actually
    run", so each smoke line carries its condition: --agents with a package in
    06-suite/, and no --agents on a run whose only output is 06-dataset/. The
    import of real runs (--runs) is the resume after B11's stop, never the
    first smoke, and it takes no --agents on any run.
    """
    lines = [line for line in whole_run_block().splitlines() if "rubrica smoke" in line]
    assert lines, "the whole-run block no longer shows smoke"
    for line in lines:
        if "--agents" in line:
            assert re.match(r"\s*if 06-suite/ has a package", line), line
            assert "--runs" not in line, line
        elif "--runs" in line:
            assert re.match(r"\s*on resume", line), line
        else:
            assert re.match(r"\s*if 06-dataset/ has a case and 06-suite/ has none", line), line
    assert any("--agents" in line for line in lines), "no smoke line runs the packages"
    assert any("--agents" not in line for line in lines), "no smoke line replays the dataset"


def test_the_branch_table_runs_smoke_on_a_dataset_only_run():
    rows = [row for row in _branch_rows() if "B11" in row]
    assert not any("Do not run `smoke`" in row for row in rows), (
        "a run whose only output is 06-dataset/ still runs smoke"
    )
    assert any(
        "`06-dataset/` has a case" in row
        and "`06-suite/` has no package" in row
        and "`rubrica smoke --run <run>`" in row
        and "no `--agents`" in row
        for row in rows
    ), "no branch row for smoke on a dataset-only run"
    assert any(
        "finding on a case under `06-dataset/`" in row and "suite defect" in row for row in rows
    ), "no branch row for a replay finding"


def test_gate_3_presents_the_calibration_verdicts():
    """On an artifact run, gate 3 is where a person sees each instance's
    calibration verdict, beside the challenge verdicts."""
    assert "05-calibration/" in gate_step(method_body(), "3"), (
        "gate 3 must present the calibration verdicts on an artifact run"
    )


def test_the_branch_table_has_the_calibrate_rows():
    """One row per branch B9a adds, each pointing at it."""
    rows = [row for row in _branch_rows() if "B9a" in row]
    assert any("`rb-instantiate`" in row and "`rb-challenge`" in row for row in rows), (
        "no branch row for the calibration repair"
    )
    assert any("`failed_calibration`" in row and "`rb-score`" in row for row in rows), (
        "no branch row for the calibration rejection"
    )
    assert any("05-calibration/" in row and "rubrica calibrate --run" in row for row in rows), (
        "no branch row for a verdict calibrate writes again"
    )
    assert any("05-calibration/" in row and "Halt" in row for row in rows), (
        "no branch row for any other finding under 05-calibration/"
    )


# ---------------------------------------------------------------------------
# real runs, and gate 4
# ---------------------------------------------------------------------------


def _b12() -> str:
    """B12, gate 4, up to B12a, or up to the branch table if no step follows.

    The same cut as _b11's, for the same reason: were B12 the last step, its
    slice would run on through every row of the table, and a row would satisfy
    a B12 predicate with the step's own prose deleted.
    """
    return step_body(method_body(), "B12").split("### The branch table")[0]


def _removal_path() -> str:
    """B12's removal path, from its bold lead to the next bold paragraph, normalised.

    Read alone, so the order test below is about the list and not about a
    command that B12's other paragraphs name for another reason.
    """
    hit = re.search(r"\*\*The removal path.*?(?=\n\n\*\*|\Z)", _b12(), re.S)
    assert hit, "B12 has no paragraph that starts **The removal path"
    return _norm(hit.group(0))


def _refusal(lead: str) -> str:
    """One item of the Refusal conditions section: the bullet that starts with `lead`."""
    section = section_body(load(SKILL), "5. Refusal conditions")
    items = [item for item in re.split(r"\n- ", section) if item.startswith(lead)]
    assert items, f"no refusal condition starts with {lead!r}"
    return _norm(items[0])


def test_it_names_gate_4_and_b12():
    """Gate 4 is B12's, and A7, the whole-run block and the description say so.

    B12 presents the gate-4 brief and stops. The removal runs on the resume
    after a human has ruled, never in the turn that presents the brief. The
    brief is `rubrica gate-brief --gate 4`, so gate-brief is in `invokes`. The
    gate passes only on a human's word, with a `human gate 4:` line. The
    description names no count of the gates, since the count grows.
    """
    method = method_body()
    assert "**B12. Human gate 4:" in method, "B12 must be human gate 4"
    assert "gate 4 at **b12**" in _norm(step_body(method, "A7")), "A7 must place gate 4 at B12"
    b12 = _norm(_b12())
    shown = b12.find("present `rubrica gate-brief --run <run> --gate 4` and stop")
    assert shown >= 0, "B12 must present the gate-4 brief and stop"
    resume = b12.find("on resume", shown)
    removal = b12.find("**the removal path", shown)
    assert shown < resume < removal, "B12 must run the removal path on a resume, after the stop"
    assert any("same turn" in s and "removal" in s for s in _sentences(b12)), (
        "B12 must say the removal does not run in the turn that presents the brief"
    )
    assert "gate-brief" in load(SKILL).contract["invokes"], "gate-brief must be in invokes"
    assert '`rubrica decide --run <run> --note "human gate 4: ' in b12, (
        "B12 must record gate 4's pass with a `human gate 4:` decision line"
    )
    assert any("only on a human's word" in s for s in _sentences(b12)), (
        "B12 must say gate 4 passes only on a human's word"
    )
    rows = whole_run_block().splitlines()
    smoke = [i for i, row in enumerate(rows) if "rubrica smoke" in row]
    gate_4 = [i for i, row in enumerate(rows) if "HUMAN GATE 4" in row]
    assert smoke and gate_4 and max(smoke) < gate_4[0], "the block must show gate 4 after smoke"
    description = re.search(r"^description: (.*)$", SKILL.read_text(encoding="utf-8"), re.M)
    assert description, "SKILL.md has no description line"
    assert "every human gate" in description.group(1), "the description must hold every gate"
    assert "three human gates" not in description.group(1), "the description counts the gates"
    phase = _refusal("**You are asked to declare, change, or reverse a phase")
    assert "every human gate after gate 0" in phase, "the phase refusal must hold every gate"
    assert "three gates" not in phase and "gates 1 through 3" not in phase, (
        "the phase refusal counts the gates the orchestrator holds"
    )


def test_no_gate_does_not_skip_gate_4():
    """`--no-gate` skips gates 1 to 3 only. Gate 4 passes on a human's word or not
    at all, so A7, invariant 10 and refusal 5 each say that `--no-gate` does not
    skip it, each in its own text.
    """
    a7 = _norm(step_body(method_body(), "A7"))
    assert any(
        "gate 4" in s and "--no-gate" in s and re.search(r"\bnot\b|\bonly\b", s)
        for s in _sentences(a7)
    ), "A7 must say --no-gate does not skip gate 4"
    assert re.search(r"--no-gate.{0,40}skips gates 1 to 3 only", a7), (
        "A7 must say --no-gate skips gates 1 to 3 only"
    )
    invariant_10 = _norm(_invariant(10))
    assert "gate 4" in invariant_10 and "--no-gate" in invariant_10, (
        "invariant 10 must say gate 4 needs a human whatever --no-gate says"
    )
    refusal = _refusal("**A human gate is reached")
    assert "gate 4" in refusal and "--no-gate" in refusal, (
        "refusal 5 must say --no-gate does not skip gate 4"
    )


def test_it_reads_the_smoke_outputs():
    """B11 reports smoke's result and B12 acts on the rulings, so the four files
    are in `reads` by their RunPaths names, and section 1 says why each is read.
    """
    reads = set(load(SKILL).contract["reads"])
    assert {"report", "replay_report", "trials_report", "rulings"} <= reads
    inputs = _norm(section_body(load(SKILL), "1. Inputs"))
    for path, name in (
        ("07-report.json", "report"),
        ("07-replay.json", "replay_report"),
        ("07-trials.json", "trials_report"),
        ("07-rulings.json", "rulings"),
    ):
        assert f"`{path}` (`{name}`)" in inputs, f"section 1 must say why {path} is read"


def test_it_never_runs_rule():
    """A ruling is a human's, as a waiver is: `rule` is not in `invokes`, and the
    refusal at a human gate names the command and says it is never run.
    """
    assert "rule" not in load(SKILL).contract["invokes"]
    refusal = _refusal("**A human gate is reached")
    assert "`rubrica rule`" in refusal and "never run" in refusal, (
        "refusal 5 must name rubrica rule as a command the orchestrator never runs"
    )
    b12 = _norm(_b12())
    assert "`rubrica rule`" in b12 and "not in your `invokes`" in b12, (
        "B12 must say rubrica rule is the human's and not in invokes"
    )


def test_the_removal_path_runs_check_refs_after_emit():
    """The removal path's commands, in the order the code needs.

    rb-score rules the task rejected and both seals publish it, as for a
    `reject`. Then emit writes 06-dataset/ without the case and smoke scores
    the stored trials again. check-refs comes last: the emit writes a new
    index.json and leaves 07-replay.json as it was, so between the two
    check-refs reports that the replay predates the current 06-dataset. No
    re-score command takes --agents.
    """
    path = _removal_path()
    steps = [
        "`rubrica_reject=",
        "`rubrica validate --stage score --run <run> --rejected <the same ids>`",
        "`rubrica propose-seal --run <run>`",
        "`rubrica validate --stage propose-seal --run <run>`",
        "`rubrica score-seal --run <run> --round <latest>`",
        "`rubrica validate --stage score-seal --run <run>`",
        "`rubrica emit --run <run> --format aeh`",
        "`rubrica validate --stage emit --run <run>`",
        "`rubrica smoke --run <run>`",
        "`rubrica check-refs --run <run>`",
    ]
    for step in steps:
        assert step in path, f"the removal path does not run {step}"
    places = [path.index(step) for step in steps]
    assert places == sorted(places), f"the removal path is out of order: {steps}"
    assert "`rb-score`" in path and "`task_defect`" in path
    assert "--agents <" not in path and "--runs <" not in path, (
        "a re-score in the removal path takes no --agents and no --runs"
    )


def test_b11_stops_for_real_runs_after_the_replay():
    """The first smoke on a dataset imports no trial, so it runs the replay only.
    Then the run stops: the operator runs each case with the harness, outside
    Rubrica, and on resume the orchestrator imports those runs.

    `--runs` takes one path each time it is given (`action="append"`), so the
    command shows one folder and the text says how to give more: `--runs a b`
    is a usage error. Smoke prints the path of each file it wrote on stdout
    before its findings, so those lines are no kind of finding, and a trial
    with no score is the same message in check-refs, not the same line: smoke
    tags it `[smoke]` and check-refs `[refs]`.
    """
    b11 = _b11()
    assert re.search(r"runs the replay only.{0,600}\bstop\b", b11, re.S), (
        "B11 must stop after the replay"
    )
    assert "each case of `06-dataset/`" in b11 and "harness" in b11, (
        "B11 must say the operator runs each case of 06-dataset/ with the harness"
    )
    assert "own run id" in b11, "B11 must say each trial is a harness run with its own run id"
    hit = b11.find("rubrica smoke --run <run> --runs <folder>")
    assert hit >= 0, "B11 must name the import command"
    assert "on resume, run that command" in b11[hit:], "B11 must run the import on resume"
    assert "one `--runs` for each run folder" in b11, "B11 must say how to give several folders"
    assert "<their folders>" not in SKILL.read_text(encoding="utf-8"), (
        "a `--runs <their folders>` form invites `--runs a b`, which is exit 2"
    )
    assert "besides the path of each file it wrote" in b11, (
        "B11 must set aside the paths smoke prints before it sorts the lines of an exit 1"
    )
    assert "`check-refs` prints the same message" in b11, (
        "B11 must say check-refs prints the same message, since the tags differ"
    )


def test_the_branch_table_has_the_gate_4_rows():
    """One row per branch the real runs and B12 add, each pointing at its step.

    The gate-4 row counts only the lines gate 4 is held to, the lines the
    brief lists as open gate-4 findings: a line on 07-replay.json that says
    the replay predates 06-dataset is not one of them.
    """
    rows = _branch_rows()
    assert any("B11" in row and "no trial" in row and "--runs <folder>" in row for row in rows), (
        "no branch row for the stop for real runs"
    )
    assert any(
        "B12" in row and "`06-dataset/`" in row and "removal" in row and "emit" in row
        for row in rows
    ), "no branch row for a check-refs finding under 06-dataset/ after a removal"
    gate_4 = [row for row in rows if "B12" in row and "open gate-4 findings" in row]
    assert gate_4, "no branch row for check-refs lines that are gate 4's"
    for name in ("07-trials.json", "07-failures.md", "07-rulings.json", "07-replay.json"):
        assert name in gate_4[0], f"the gate-4 row does not name {name}"
    # The fix and removal rows match the resume after a task_defect ruling, whose
    # lines are open gate-4 findings too, so this row leaves them.
    leaves = "none of them asks for a fix, a fix's next step, a rejection or a removal"
    assert leaves in gate_4[0], "the gate-4 row also matches the fix and removal rows' cases"
    assert "07-trials/" in gate_4[0].replace("07-trials.json", "")
    assert "07-fixes/" in gate_4[0], "the gate-4 row does not name the fix records"
    assert any("B12" in row and "`task_defect`" in row and "removal path" in row for row in rows), (
        "no branch row for a task_defect in force"
    )
    assert any("B12" in row and "`pack_defect`" in row and "stop" in row for row in rows), (
        "no branch row for a pack_defect in force"
    )


def test_no_stop_note_reads_as_a_gate_approval():
    """Each stop at B11 and B12 has a fixed note, and no note form the skill gives
    reads as a gate approval to the console, except a human's `human gate 4:`.

    `_GATE_LINE` is the console's reading of a decisions.md line as a gate
    approval (`rubrica_console/pipeline.py`). A note such as `gate 3: verdicts
    presented` matches it, and the console would then show gate 3 as passed.
    Gate 4 needs more: `approved_gates` passes it only on a line that starts
    `human gate 4`, a human's word. No note in the orchestrator's own words takes
    an approval's form at all. `decide` writes `- <UTC stamp> <note>`.
    """
    text = SKILL.read_text(encoding="utf-8")
    notes = re.findall(r'--note "([^"]*)"', text)
    assert notes, "the skill gives no decide note form"
    for note in notes:
        line = f"- 2026-12-29T00:00:00Z {note}"
        if note.startswith("human gate 4:"):
            assert _GATE_LINE.match(line), f"the gate-4 pass no longer reads as one: {note!r}"
        else:
            assert not _GATE_LINE.match(line), f"this note reads as a gate passed: {note!r}"
    assert '--note "stop for real runs: ' in _b11(), "B11's stop has no fixed note"
    b12 = _norm(_b12())
    assert b12.count('--note "stop at gate 4: ') >= 2, (
        "B12's two stops, the brief presented and a pack defect, need fixed notes"
    )
    assert any(
        "only" in s and '"human gate 4: ' in s and "passes gate 4" in s for s in _sentences(b12)
    ), "B12 must say only a human's `human gate 4:` note passes gate 4"


def test_b12_reads_a_first_task_defect_as_a_fix():
    """A first task_defect asks for the task's one fix, not its removal: check-refs
    says `... fix it once: ...`, and B12a is how. A removal is asked for by a ruling
    made with --remove, one made after the task's fix passed, or a fix that failed
    its check, and each such line ends `remove it: ...`, but a failed fix of the
    run's last artifact task, whose line ends with rulings.LAST_TASK_CLAUSE. The
    gate-4 brief B12 presents has a Fixes part (brief.FIXES_HEADER), one line per
    fix record, and a failed fix's line ends in one of three ways: to be removed,
    to be removed but not supported yet for the last task, or removed (brief.py's
    FIX_FAILED, FIX_FAILED_LAST and FIX_FAILED_REMOVED, after the problem).
    """
    b12 = _norm(_b12())
    assert "`<sid> is ruled a task defect (<cause>); fix it once: ...`, and b12a is how" in b12, (
        "B12 must say a first task_defect asks for the one fix of B12a"
    )
    assert "`<sid> is ruled a task defect (<cause>); remove it`, and the removal" not in b12, (
        "B12 still reads every task_defect in force as a removal"
    )
    removal = [s for s in _sentences(b12) if "`remove it: dispatch rb-score" in s]
    assert removal, "B12 must quote the end of check-refs' removal lines"
    for needle in ("`--remove`", "after the task's fix passed", "failed its check"):
        assert needle in removal[0], f"B12 must say a removal follows {needle!r}"
    assert any(
        "failed fix" in s and "last artifact task" in s and f"`{LAST_TASK_CLAUSE}; ...`" in s
        for s in _sentences(b12)
    ), "B12 must say a failed fix of the last artifact task's line ends otherwise"
    head = b12.find("**which `check-refs` lines are gate 4's")
    assert head >= 0, "B12 no longer has the paragraph that ends its intro"
    intro = b12[:head]
    assert f"a `{FIXES_HEADER.lower()}` part" in intro and "`07-fixes/`" in intro, (
        "B12 must say the gate-4 brief has a Fixes part"
    )
    for form in (FIX_FAILED, FIX_FAILED_LAST, FIX_FAILED_REMOVED):
        tail = form.split("{problem}; ", 1)[1]
        assert f"`{tail}`" in intro, f"B12 must say a failed fix's line can end `{tail}`"


def test_b12_gives_the_true_reason_no_note_of_yours_passes_gate_4():
    """The console passes gate 4 only on a line that starts `human gate 4`
    (pipeline.approved_gates): a `gate 4:` line no longer passes it. The
    orchestrator's own notes at gate 4 start `stop at gate 4`, which passes no
    gate. So B12's reason is about the `human gate 4` form, and it no longer says
    that the console reads a `gate 4` line as the gate passed.
    """
    sentences = _sentences(_norm(_b12()))
    assert any(
        "console" in s and "only on a line that starts `human gate 4`" in s for s in sentences
    ), "B12 must say the console passes gate 4 only on a `human gate 4` line"
    assert any("`stop at gate 4`" in s and "passes no gate" in s for s in sentences), (
        "B12 must say its own gate-4 notes start `stop at gate 4`, which passes no gate"
    )
    assert not any("`gate 4`" in s and "console" in s for s in sentences), (
        "B12 still says the console reads a `gate 4` line as the gate passed"
    )


# ---------------------------------------------------------------------------
# the one fix at gate 4
# ---------------------------------------------------------------------------


def _b12a() -> str:
    """B12a, the one fix, up to the branch table, whitespace-normalised and lower-cased.

    The same cut as _b12's: B12a is the last step, so without it a branch row
    would satisfy a B12a predicate with the step's own prose deleted.
    """
    return _norm(step_body(method_body(), "B12a").split("### The branch table")[0])


def _not_in_order(text: str, needles: list[str]) -> list[str]:
    """-> the needles `text` does not hold in order, each looked for after the one before."""
    at, missing = 0, []
    for needle in needles:
        hit = text.find(needle, at)
        if hit < 0:
            missing.append(needle)
        else:
            at = hit + len(needle)
    return missing


def _paragraph(text: str, lead: str) -> str:
    """-> the paragraph of `text`, a _norm string, from `lead` up to the next bold lead."""
    start = text.find(lead)
    assert start >= 0, f"no paragraph starts {lead!r}"
    stop = text.find(" **", start + len(lead))
    return text[start:] if stop < 0 else text[start:stop]


def _spaced(text: str) -> str:
    """`text` with each run of white space made one space, and its case kept."""
    return re.sub(r"\s+", " ", text)


def test_b12a_runs_fix_start_the_dispatch_and_fix_check_in_order():
    """For each task check-refs asks to fix once (its rule-6a line): fix-start, the
    rb-instantiate dispatch with RUBRICA_FIX=1, then fix-check. On a pass:
    rb-challenge, validate, calibrate, check-refs, emit --format aeh, validate
    --stage emit, smoke with no new runs, check-refs last, and gate 4 again. On a
    failure: B12's removal path.

    The order is the code's. fix-start writes the copy fix-check holds the
    instance to, and dispatch-stage.sh refuses RUBRICA_FIX with no open fix. A
    pass removes the challenge verdict, so emit leaves the task out until
    rb-challenge judges it again. The dispatch is instantiate's, with the one
    scenario id and the notice the script builds, never with a re-seed or a
    findings file, and it spends none of the one re-dispatch a re-seed and a
    calibration repair share. The fix does not always end in a removal: the task
    is removed only when the fix fails or the fixed task is ruled a task defect
    again.
    """
    b12a = _b12a()
    assert "removed only if the fix fails or the fixed task is ruled a task defect again" in (
        b12a
    ), "B12a must say when a fixed task is removed"
    assert "gets one fix before it is removed" not in b12a, "B12a says every fix ends in removal"
    assert "`<sid> is ruled a task defect (<cause>); fix it once" in b12a, (
        "B12a must name the tasks it fixes by check-refs' line"
    )
    steps = [
        "`rubrica fix-start --run <run> --scenario <sid>`",
        "`rubrica_fix=1 scripts/dispatch-stage.sh instantiate <run> <sid>`",
        "`rubrica fix-check --run <run> --scenario <sid>`",
        "on a pass",
        "dispatch `rb-challenge`",
        "`rubrica validate --stage challenge --run <run>`",
        "`rubrica calibrate --run <run>`",
        "`rubrica check-refs --run <run>`",
        "`rubrica emit --run <run> --format aeh`",
        "`rubrica validate --stage emit --run <run>`",
        "`rubrica smoke --run <run>` with no `--runs`",
        "`rubrica check-refs --run <run>`",
        "present gate 4 again",
        "on a failure",
        "removal path",
    ]
    missing = _not_in_order(b12a, steps)
    assert not missing, f"B12a does not run these, in this order: {missing}"
    assert any(
        "never" in s and "`rubrica_reseed`" in s and "`rubrica_findings_file`" in s
        for s in _sentences(b12a)
    ), "B12a must say the fix dispatch never carries a re-seed or a findings file"
    assert "append nothing to it" in b12a, "B12a must leave the fix notice to the script"
    assert any("none of the one re-dispatch" in s for s in _sentences(b12a)), (
        "B12a must say the fix spends none of the one re-dispatch"
    )


def test_a_resumed_fix_is_dispatched_again_only_when_untouched():
    """An open fix on resume (check-refs' `the fix of <sid> is open` line) is not
    started again: fix-start refuses a task with a fix folder. Its dispatch is sent
    again only while each own file (fixes.OWN_FILES, named here from the code) is
    the copy under before/: a file, not a link, of the same bytes, or absent when
    the copy lacks it. That is what the console's fixes.untouched reads, and no
    other file counts: a stray file in the folder would make an untouched fix look
    changed, and fix-check would then fail it unchanged and spend the fix. Otherwise
    it goes straight to fix-check: a second dispatch would be a second change. A
    passed fix still to finish resumes at the first step its line names. Section 1
    says why the orchestrator compares those files and reads neither.
    """
    sentences = _sentences(_b12a())
    assert any("`the fix of <sid> is open" in s for s in sentences), (
        "B12a must name an open fix by check-refs' line"
    )
    assert any("`rubrica fix-start`" in s and "again" in s and "not" in s for s in sentences), (
        "B12a must say an open fix is not started again"
    )
    again = [s for s in sentences if "again only when" in s]
    assert again, "B12a must say when an open fix is dispatched again"
    assert "`07-fixes/<sid>/before/`" in again[0] and "byte for byte" in again[0], (
        "B12a must say the instance is dispatched again only while it is the copy"
    )
    for name in OWN_FILES:
        assert f"`{name}`" in again[0], f"B12a's resume check must name the own file {name}"
    resume = _paragraph(_b12a(), "**on resume, a fix under way.**")
    for needle in ("not a link", "nothing by that name", "no other file counts"):
        assert needle in resume, f"B12a's resume check must say {needle!r}"
    assert "no file the copy lacks" not in resume, "B12a counts every file in the folder"
    inputs = _norm(section_body(load(SKILL), "1. Inputs"))
    assert "`07-fixes/<sid>/before/`" in inputs and "`cmp -s`" in inputs, (
        "section 1 must say B12a compares the fix's copy and reads neither file"
    )
    assert any(s.startswith("otherwise") and "`rubrica fix-check`" in s for s in sentences), (
        "B12a must send a changed open fix straight to fix-check"
    )
    assert any("`the fix of <sid> passed; finish it" in s for s in sentences), (
        "B12a must say how a passed fix still to finish resumes"
    )


def test_b9_gives_a_fixed_task_no_reseed():
    """A task whose one fix passed gets no re-seed: the fix was its one change. A
    re-seed of it, a first one included, is a rejection by B9's reject path, as
    check-refs' line on the fix record says (`a fixed task gets no second change:
    reject it`).
    """
    b9 = _norm(step_body(method_body(), "B9"))
    fixed = [s for s in _sentences(b9) if "fixed task" in s]
    assert any("no re-seed" in s for s in fixed), "B9 must give a fixed task no re-seed"
    assert any("first" in s and "re-seed" in s and "rejection" in s for s in fixed), (
        "B9 must treat a fixed task's first re-seed as a rejection"
    )
    assert "a fixed task gets no second change: reject it" in b9, (
        "B9 must quote check-refs' line on a fixed task to reject"
    )


def test_b9a_gives_a_fixed_task_no_repair():
    """A fixed task whose calibration fails is rejected with `failed_calibration`
    at once, by step 4, however much of its one re-dispatch is left. check-refs
    gives check_calibration's `calibration failed on this file` lines for it beside
    the fix record's line that says to reject it. Elsewhere in B9a such lines ask
    for a repair; for a fixed task they do not.
    """
    b9a = _b9a()
    fixed = [s for s in _sentences(b9a) if "fixed task" in s]
    assert any("no calibration repair" in s for s in fixed), (
        "B9a must give a fixed task no calibration repair"
    )
    assert any("step 4" in s and "`failed_calibration`" in s for s in fixed), (
        "B9a must reject a fixed task that fails calibration at step 4"
    )
    lines = [s for s in _sentences(b9a) if "`calibration failed on this file" in s]
    assert lines, "B9a must name check-refs' calibration lines on a fixed task"
    assert "no cue for a repair" in lines[0], "B9a must say those lines ask for no repair"


def test_b12_step_1_names_the_rulings_that_remove_it():
    """The removal's notice quotes the task_defect rulings that remove the task, the
    ones dispatch-stage.sh quotes (the REMOVE answer of rulings.task_defects), not
    every ruling in force on it: an agent_error on another cause is in force too,
    and so, after a passed fix, is a ruling the fix answered. A1 says the same of
    that notice.
    """
    path = _removal_path()
    assert "the rulings that remove it" in path, "step 1 must quote the rulings that remove it"
    assert "rulings in force on it" not in path
    a1 = _norm(step_body(method_body(), "A1"))
    assert "the rulings that remove it" in a1, "A1 must name the rulings that remove the task"
    assert "rulings in force on it" not in a1


def test_the_branch_table_has_the_fix_rows():
    """One row for each line check-refs gives a task ruled a task defect, quoted as
    check-refs prints it, each pointing at the step that acts on it: the fix (rule
    6a), an open fix and a passed fix to finish (6b), a fixed task to reject, a
    failed fix (6c) and its last-task form, and a removal (6d). A first task_defect
    asks for a fix, so no row sends a task_defect in force straight to removal. A
    failed fix whose copy is not back gets both its own line and rule 6's copy line,
    so its two rows run fix-check first then, as the copy row does: a model that
    reads only the failed fix's row would skip the restore.
    """
    rows = _branch_rows()

    def has(*needles: str) -> bool:
        return any(all(needle in row for needle in needles) for row in rows)

    assert has(
        "B12a",
        "`<sid> is ruled a task defect (<cause>); fix it once",
        "`rubrica fix-start`",
        "`RUBRICA_FIX=1`",
        "`rubrica fix-check`",
    ), "no branch row for a task to fix (6a)"
    assert has("B12a", "`the fix of <sid> is open", "`07-fixes/<sid>/before/`", "fix-check"), (
        "no branch row for an open fix (6b)"
    )
    assert has("B12a", "`the fix of <sid> passed; finish it"), (
        "no branch row for a passed fix to finish"
    )
    assert has("B9a", "a fixed task gets no second change: reject it", "`failed_calibration`"), (
        "no branch row for a fixed task to reject"
    )
    failed = "`the fix of <sid> failed its check (<problem>); remove it"
    assert has("B12", failed, "removal path"), "no branch row for a failed fix (6c)"
    assert has("B12a", "removing the last artifact task is not supported yet", "stop"), (
        "no branch row for the last artifact task"
    )
    # A failed fix whose copy is not back matches the copy row as well, so each row
    # of a failed fix runs fix-check first then, as the copy row does.
    copy_first = "after `rubrica fix-check` when `check-refs` also says the copy is not back"
    for needle in (failed, "removing the last artifact task is not supported yet"):
        assert all(copy_first in row.lower() for row in rows if needle in row), (
            f"the branch row for {needle!r} does not run fix-check first when the copy is not back"
        )
    assert has("B12", "`task_defect`", "`--remove`", "after its fix", "removal path"), (
        "no branch row for a removal (6d)"
    )
    assert has(
        "B12a",
        "is not the copy before the fix; run rubrica fix-check",
        "as the line says",
        "`restored: <sid>`",
    ), "no branch row for a failed fix's copy to put back"
    assert not has("a `task_defect` in force on an active task"), (
        "a row still sends every task_defect in force to the removal path"
    )


def test_it_still_never_runs_rubrica_rule():
    """The fix gives the orchestrator two code commands, fix-start and fix-check, and
    no ruling: `rubrica rule` stays out of `invokes`. The fix dispatch denies the
    member all three, so the orchestrator runs the two itself, and a ruling is
    still the human's.
    """
    invokes = load(SKILL).contract["invokes"]
    assert {"fix-start", "fix-check"} <= set(invokes), "B12a runs fix-start and fix-check"
    assert "rule" not in invokes, "`rubrica rule` is the human's"
    named = [s for s in _sentences(_b12a()) if "`rubrica rule`" in s]
    assert any(
        "`rubrica fix-start`" in s and "`rubrica fix-check`" in s and "denies" in s for s in named
    ), "B12a must say the fix dispatch denies the member the three commands"
    assert any("human's" in s and "`invokes`" in s for s in named), (
        "B12a must say `rubrica rule` stays the human's, out of invokes"
    )


def test_a_rejection_of_the_last_artifact_task_runs_no_emit():
    """At gate 4, B9 or B9a may reject the run's last active artifact task: a fixed
    task the re-challenge does not accept or that fails calibration, or one that
    fails calibration after its one re-dispatch. With no artifact task left, emit
    writes no 06-dataset/, and no command can finish the removal yet. The console
    halts before emit with rulings.LAST_TASK_UNSUPPORTED, and the skill stops there
    too and presents that text, in the constant's words. check-refs ends a failed
    fix's line on the last task with the same text, and no removal path runs then.
    The branch row for a fixed task to reject says the same, so that no two rows
    both match a rejection of the last artifact task.
    """
    raw = _spaced(step_body(method_body(), "B12a").split("### The branch table")[0])
    assert LAST_TASK_UNSUPPORTED in raw, "B12a must present the console's text verbatim"
    b12a = _b12a()
    last = [s for s in _sentences(b12a) if "last artifact task" in s]
    assert any("neither emit nor smoke" in s for s in last), (
        "B12a must run no emit after a rejection of the last artifact task"
    )
    assert any("no removal path" in s for s in last), (
        "B12a must run no removal path for a failed fix of the last artifact task"
    )
    assert '--note "stop at gate 4: ' in b12a, "B12a's stop has no fixed note"
    reject = [row for row in _branch_rows() if "a fixed task gets no second change" in row]
    assert reject, "no branch row for a fixed task to reject"
    assert "unless it was the run's last artifact task" in reject[0], (
        "the row for a fixed task to reject emits even after the last artifact task"
    )


def test_b12a_puts_a_failed_fix_s_copy_back():
    """fix-check has a third line, `restored: <sid>`. It comes from a fix that failed
    already, when the copy was not put back: cli.py runs fixes.restore for a failed
    record, which puts the instance and its challenge verdict back. check-refs' rule
    6 on a failed fix names each own file that is not the copy and says to run
    fix-check to put it back, so B12a runs fix-check as that line says and then
    takes the removal path. Step 3 says what the line means; step 5 names it too,
    so the pin is a phrase step 3 alone has.
    """
    b12a = _b12a()
    # Step 3's own words: step 5's "which prints `restored: <sid>`" does not say what it means.
    assert "`restored: <sid>`, comes only from a fix that failed already" in b12a, (
        "B12a must say what fix-check's `restored:` line means"
    )
    line = (
        "`04-instances/<sid>/<name> is not the copy before the fix; run rubrica fix-check --run "
        "<run> --scenario <sid> to put it back`"
    )
    assert line in b12a, "B12a must quote check-refs' line on a failed fix's copy"
    # The same line on the challenge verdict, which the restore puts back last.
    assert "or says it of `05-verdicts/<sid>.json`" in b12a, (
        "B12a must say check-refs names the verdict's copy the same way"
    )
    assert any(
        "`rubrica fix-check`" in s and "as the line says" in s and "removal path" in s
        for s in _sentences(b12a)
    ), "B12a must run fix-check as that line says, then the removal path"
    [row] = [row for row in _branch_rows() if "is not the copy before the fix; run" in row]
    assert "or says it of `05-verdicts/<sid>.json`" in row, (
        "the branch row for a copy to put back must match the verdict's line too"
    )


# ---------------------------------------------------------------------------
# the gate after a rejection re-dispatch of score
# ---------------------------------------------------------------------------

# The gate each rejection re-dispatch of rb-score gets, before the seals:
# validate --stage score held to the notice (validate.rejection_findings).
_REJECTED_GATE = "`rubrica validate --stage score --run <run> --rejected <the same ids>`"


def _b9_reject() -> str:
    """B9's `reject` bullet, from its bold lead to the paragraph after the list."""
    b9 = step_body(method_body(), "B9")
    hit = re.search(r"- \*\*`reject`\*\*.*?(?=\n\n\*\*)", b9, re.S)
    assert hit, "B9 has no `reject` bullet"
    return _norm(hit.group(0))


def _b9a_step_4() -> str:
    """B9a's step 4, the rejection with `failed_calibration`."""
    b9a = step_body(method_body(), "B9a")
    hit = re.search(r"\n4\. .*?(?=\n\n)", b9a, re.S)
    assert hit, "B9a has no step 4"
    return _norm(hit.group(0))


def _removal_step_1() -> str:
    hit = re.search(r"1\. dispatch `rb-score` once.*?(?= 2\. )", _removal_path())
    assert hit, "the removal path has no step 1 that dispatches rb-score"
    return hit.group(0)


def _holds_the_notice(text: str) -> bool:
    """What the option holds, and how its findings are repaired (A4)."""
    return (
        "changes only the scenarios it names" in text
        and "(a4)" in text
        and "`rubrica_reject` set to the same ids" in text
        and "`rubrica_findings_file`" in text
    )


def test_every_rejection_re_dispatch_of_score_is_gated_with_its_notice():
    """B9's `reject`, B9a's `failed_calibration` and B12's removal all reach rb-score
    with RUBRICA_REJECT, and each is gated with `--rejected` and the same ids, so
    that a part that changes a scenario the notice does not name is a finding."""
    gate = _norm(_REJECTED_GATE)
    for where, text in (
        ("B9's reject", _b9_reject()),
        ("B9a's step 4", _b9a_step_4()),
        ("B12's removal step 1", _removal_step_1()),
    ):
        assert gate in text, f"{where} does not gate rb-score with {_REJECTED_GATE}"


def test_the_rejection_gate_says_what_it_holds_and_how_it_is_repaired():
    assert _holds_the_notice(_b9_reject()), "B9 must say what --rejected holds, and A4's repair"
    assert _holds_the_notice(_removal_step_1()), (
        "B12's removal step 1 must say what --rejected holds, and A4's repair"
    )
    assert "as b9 does for a `reject`" in _b9a_step_4(), "B9a's step 4 must point at B9's gate"


# The one judgment besides the named ones that a rejection may change: a fold onto a
# scenario the notice names, since rb-score folds nothing onto a rejected scenario.
_FOLD_EXEMPT = "except a duplicate of a scenario it names, which may take a new judgment"


def test_the_rejection_gate_lets_a_fold_onto_a_named_scenario_change():
    for where, text in (
        ("B9's reject", _b9_reject()),
        ("B12's removal step 1", _removal_step_1()),
    ):
        assert _FOLD_EXEMPT in text, f"{where} must state the gate's exemption: {_FOLD_EXEMPT}"


def test_b9a_gates_the_rejection_before_the_seals():
    step = _b9a_step_4()
    gate = step.index(_norm(_REJECTED_GATE))
    assert gate < step.index("`rubrica propose-seal --run <run>`"), (
        "B9a's step 4 must gate rb-score before propose-seal"
    )
