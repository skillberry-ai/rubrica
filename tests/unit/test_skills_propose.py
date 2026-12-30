"""rb-propose's contract, and the two status boundaries it must not cross.

The status boundary is the one that matters here: propose writes `proposed`,
and score owns every other transition. A skill that writes `active` closes the
loop's judgment step by fiat, and refs would not notice -- `active` is a
perfectly valid status for a scenario to have.
"""

from __future__ import annotations

import re

from rubrica.artifacts import read_json
from rubrica.skills import SECTIONS, load, section_body, skills_dir
from rubrica.validate import ARTIFACT_SCHEMAS, STAGE_ARTIFACTS, schema_dir

SKILL = skills_dir() / "rb-propose" / "SKILL.md"

INPUTS, OUTPUT, METHOD, INVARIANTS = SECTIONS[0], SECTIONS[1], SECTIONS[2], SECTIONS[3]


def blocks(heading: str) -> list[str]:
    """Blank-line-separated blocks of one section, via the parser's own slicer.

    The same helper `test_skills_score.py` defines, for the same measured
    reason: `load(...).body` is the whole document, so a whole-body substring
    check for any rule below is satisfied by the frontmatter `description:`
    line, by the mandatory contract block, or by prose belonging to a different
    rule. Every predicate here is a *co-occurrence inside the block that owns
    the rule*, never a presence anywhere in the file.
    """
    return [chunk for chunk in section_body(load(SKILL), heading).split("\n\n") if chunk.strip()]


def test_the_contract_matches_the_stage_gate():
    skill = load(SKILL)
    assert skill.contract["stage"] == "propose"
    assert set(skill.contract["schemas"]) == set(STAGE_ARTIFACTS["propose"])


def test_it_reads_its_batch_plan_and_writes_only_its_own_part():
    """The scenario list is on neither side of this contract any more, and both
    absences are the point rather than an omission.

    It does not READ it because the worklist is now the batch plan: a
    `not_yet_attempted` hole is by definition one no scenario covers, and score
    folds anything that slips, so nothing a member needs is in the accumulating
    document. It does not WRITE it because `propose-seal` does -- an append that
    every member performed on one shared file is exactly the re-emit the round
    cap was blowing on, and a member that rewrote it would lose a sibling's
    provenance rather than its own.

    Both directions are asserted: a contract that quietly kept `scenarios` on
    either side would pass a presence-only check of the two names that replaced
    it.
    """
    contract = load(SKILL).contract
    assert "batches" in contract["reads"]
    assert "scenario_part" in contract["writes"]
    assert "scenarios" not in contract["reads"]
    assert "scenarios" not in contract["writes"]


def test_it_has_the_five_sections():
    assert all(section in load(SKILL).headings for section in SECTIONS)


def test_it_names_every_hole_reason_so_it_can_tell_closable_from_not():
    """A hole whose reason is blocked_by_gap is not closable by proposing. A
    skill that does not know the vocabulary cannot make that distinction and
    will propose against a gap. Nor is a task_defect hole: its cell's only task
    was ruled a task defect at gate 4 and removed.

    Held to Method step 5, which owns the rule, and to its sentences that say a
    reason is not closable. A whole-body check was measured green with the
    task_defect clause deleted: the step's list of the five values still names
    it, and naming a value is not saying it cannot be closed.
    """
    schema = read_json(schema_dir() / ARTIFACT_SCHEMAS["coverage"])
    enum = schema["$defs"]["hole"]["properties"]["reason"]["enum"]
    assert "task_defect" in enum
    step = method_step(5)
    missing = [reason for reason in enum if f"`{reason}`" not in step]
    assert not missing, f"Method step 5 never names hole reason(s) {missing}"
    refusing = [sentence for sentence in _sentences(step) if "not closable" in sentence]
    unrefused = [
        reason
        for reason in enum
        if reason != "not_yet_attempted"
        and not any(f"`{reason}`" in sentence for sentence in refusing)
    ]
    assert not unrefused, f"Method step 5 never says hole reason(s) {unrefused} are not closable"


def test_it_states_that_it_writes_only_the_proposed_status():
    """The boundary, checked against the scenarios schema's own status enum.

    The authority for which statuses exist is the schema, not refs.py's two
    subsets. `OPEN_STATUSES | JUDGED_STATUSES` is {proposed, active, rejected}
    and omits `duplicate` entirely -- no refs check needs to name it -- so a
    test built on those sets passes against a skill whose prose never mentions
    `duplicate`. That is the likeliest omission of the four, because
    `duplicate` is set by score's dedupe ruling rather than by an obvious
    judgement verb, and Method step 8 names it explicitly. Deriving from the
    enum also gives the property the docstring used to claim falsely: a fifth
    status added to the schema fails here.
    """
    schema = read_json(schema_dir() / ARTIFACT_SCHEMAS["scenarios"])
    enum = schema["$defs"]["scenario"]["properties"]["status"]["enum"]
    assert "proposed" in enum, "the status this skill writes must exist"
    body = load(SKILL).body
    assert "proposed" in body
    score_owned = [status for status in enum if status != "proposed"]
    assert score_owned, "the set this test is about must not be empty"
    # The skill must name each status it may not write, so a reader of the
    # prompt knows the boundary rather than inferring it.
    missing = [status for status in score_owned if status not in body]
    assert not missing, f"the skill never says it must not write {missing}"


def test_it_names_the_two_manifest_limits_it_must_respect():
    """check_limits reports a round above max_rounds and an open-scenario count
    above max_scenarios. A skill that does not know the caps exist will hit them
    and spend the orchestrator's one repair attempt.
    """
    body = load(SKILL).body
    for limit in ("max_rounds", "max_scenarios"):
        assert limit in body, limit


def test_it_names_the_discriminating_fact_field():
    assert "discriminating_fact" in load(SKILL).body


def test_inputs_says_why_the_scenario_list_is_on_neither_side_of_the_contract():
    """The contract test above pins that `scenarios` is gone from `reads` and
    `writes`. This pins that the prose *says why*, which is the half a model
    dispatched with the file actually reads.

    Both halves have to be there, and they have different reasons. It does not
    read the document because a hole reaches a member only as
    `not_yet_attempted` -- by definition a row no scenario covers -- and score
    folds any duplicate that slips, so nothing a member needs is in there. It
    does not write it because `propose-seal` does.

    Scoped to the block that names the file rather than to the section, because
    `02-scenarios.json` appears in the Method and Invariants sections too (the
    seal's own document, and the artifact `check_limits` reports an overflow
    against), and a section-wide check would let the justification be deleted
    while some other rule's mention kept it green.
    """
    owning = [block for block in blocks(INPUTS) if "02-scenarios.json" in block]
    assert owning, "the Inputs section never names the document it no longer reads"
    assert any(
        "not_yet_attempted" in block and re.search(r"fold|duplicate", block, re.I)
        for block in owning
    ), (
        "no block naming 02-scenarios.json says why reading it is unnecessary: the hole "
        "reason that makes it redundant, and score folding what slips"
    )
    assert any("propose-seal" in block for block in owning), (
        "no block naming 02-scenarios.json names propose-seal as what writes it instead"
    )


def test_output_requires_the_batch_prefixed_scenario_id():
    """Members mint their own ids and no member can see a sibling's part, so the
    batch prefix is the whole of what stops two members choosing one id.
    `rounds.collect_scenarios` refuses a collision and `seal_scenarios` then
    writes nothing at all, so one member ignoring this costs the round's seal
    rather than its own part -- which is why the cost has to be stated here and
    not only the rule.

    `batch[_ ]id` rather than the literal `batch_id`: "your batch id as its
    prefix" preserves the rule exactly, and pinning the underscore would have
    made an innocuous reword red. The prefix template itself is a format and has
    no paraphrase, so `sc-` is safe to pin.

    The cost half is anchored on `propose-seal`, a code identifier with no
    paraphrase, plus an alternation for what it does about the clash.
    `collision|collide` alone was measured red against "colliding" and against
    "clash" -- both of which state the rule perfectly -- which is a phrase pin
    wearing a semantic requirement's clothes.

    The alternation covers the *consequence* and deliberately not the arithmetic.
    A first draft of this fix also admitted `twice` and `same id`, and that was
    measured GREEN against a contrived unrelated sentence -- "`propose-seal` reads
    each part twice while composing the sealed document" -- which the narrow pin
    had correctly called red. Widening until nothing breaks a pin is the failure
    mode this whole class of test is about, and it is reachable from the fix as
    easily as from the original.
    """
    owning = [
        block
        for block in blocks(OUTPUT)
        if "sc-" in block and re.search(r"batch[_ ]id", block, re.I)
    ]
    assert owning, "no Output block ties the scenario id it must mint to its own batch id"
    assert any(
        "propose-seal" in block and re.search(r"refus|reject|collid|clash", block, re.I)
        for block in owning
    ), (
        "that block must say what the prefix prevents and what ignoring it costs: the seal "
        "that will not accept two members' identical id, and what it does instead"
    )


def test_invariants_hold_every_hole_ref_to_the_members_own_batch():
    """The one rule that makes the partition enforceable rather than merely
    instructed, and the one no other layer can see: a member that wandered into
    a sibling's holes writes a part byte-identical to one that did not, so only
    `refs.check_scenario_parts` -- resolving `provenance.hole_refs` against the
    plan -- can report it.

    The field matters and is asserted: resolving `goal_id` and `capability_refs`
    instead was measured to report 19 of 22 *correct* scenarios (Ruling R21),
    because the ids a scenario names are not the holes it targets.
    `provenance.hole_refs` is the member's own declaration of what it targeted,
    which is why that is the field the checker reads and the field this
    invariant has to name.
    """
    owning = [
        block
        for block in blocks(INVARIANTS)
        if "hole_refs" in block and "check_scenario_parts" in block
    ]
    assert owning, "no Invariants block ties provenance.hole_refs to the checker that resolves it"
    assert any(
        re.search(
            r"own batch|your batch|this batch|sibling|another batch|no other batch", block, re.I
        )
        for block in owning
    ), (
        "that invariant must say the refs have to be the member's OWN batch's, which is the "
        "half no schema and no other layer can see"
    )


def test_method_warns_that_its_own_gate_is_run_global():
    """The warning every other fan-out member carries, and the one this stage
    lacked.

    `validate --stage propose` builds its target list from every batch of every
    round with a part on disk, so mid-fan-out it can hand a member a sibling's
    defect or a sibling's half-written file. Measured: with one honest part and a
    sibling's truncated file present, the command exits 1 with a finding naming
    only the sibling. The instruction "report success once it exits clean" is then
    unsatisfiable through no fault of the member, and a member with no text telling
    it so has two wrong moves available -- wait for siblings that will not settle,
    or open the sibling's file, which is the fan-out violation section 1 exists to
    prevent.

    Scoped to the block that owns the gate command, and required to state the
    remedy in the same block: the hazard without "a finding naming another batch's
    part is not yours" is a warning a dispatched model cannot act on, which is this
    project's own test for a decorative rule. Every alternation is over the
    concept, matching the sibling skills' intent rather than their words.
    """
    owning = [
        block
        for block in blocks(METHOD)
        if "validate --stage propose" in block
        and re.search(r"run-global|every batch|every part|other batch|sibling", block, re.I)
    ]
    assert owning, (
        "no Method block says the propose gate is run-global; every other fan-out member "
        "(rb-extract, rb-reconcile-contradict, rb-instantiate, rb-challenge) says so"
    )
    assert any(
        re.search(r"not\s+\*{0,2}yours|not your defect|is not yours", block, re.I)
        for block in owning
    ), (
        "that block must say a finding naming a sibling's part is not this member's to "
        "repair, or the warning states a hazard with no action a member can take"
    )


def test_the_prefix_and_status_invariants_do_not_lean_on_a_gate_they_lack():
    """Two invariants here have no enforcement anywhere, and the prose has to say so.

    Measured: a part whose scenario id omits the `sc-<batch_id>-` prefix, and a
    part whose scenario carries `status: "active"` out of a member, both pass
    `validate --stage propose`, `refs.check_scenario_parts`, `seal_scenarios`,
    `refs.check_scenarios` and `refs.check_limits` -- with output identical to a
    clean part's. The seal refuses an actual *collision*, which is a different
    property: an unprefixed id that happens not to collide is sealed as written.
    And `scenarios-0.1.json`'s `status` enum admits all four values, because a
    sealed scenario legitimately carries any of them, so nothing can tell a
    member's `active` from score's.

    Invariant 5's round, by contrast, legitimately cites `refs.check_limits`, so
    the property is not "no invariant may name a gate" -- it is that these two must
    not read as though a gate held them. Asserted as a co-occurrence inside each
    owning block, because the whole file names gates constantly.
    """
    prefix = [
        block
        for block in blocks(INVARIANTS)
        if "sc-" in block and re.search(r"prefix", block, re.I)
    ]
    assert prefix, "no Invariants block owns the scenario-id prefix"
    assert any(
        re.search(
            r"nothing checks|no (layer|gate|check)|no other layer|not checked|unchecked",
            block,
            re.I,
        )
        for block in prefix
    ), (
        "the prefix invariant must say nothing checks the prefix; citing the seal's "
        "collision refusal alone reads as a gate this invariant does not have"
    )
    status = [
        block for block in blocks(INVARIANTS) if re.search(r'status:?\s*"?proposed', block, re.I)
    ]
    assert status, "no Invariants block owns the proposed-status rule"
    assert any(
        re.search(
            r"no layer|nothing (catches|checks)|no (gate|check|schema)|your own care",
            block,
            re.I,
        )
        for block in status
    ), (
        "the status invariant must say no layer catches a member that writes `active`, "
        "which is the reason it is an invariant rather than a gate's job"
    )


def test_method_states_the_cost_of_understating_a_hop_depth():
    """`hop_depth` is this stage's to get right, and the prose framed only the
    inflated direction -- the cheap one -- until the unrecordable understatement
    (docs/design/findings.md) was closed.

    An overstated depth spends a later stage's finding budget. An understated one
    ships: coverage is credited per hop depth, so a scenario tagged shallower than
    it is credits a depth nothing actually tests, and the matrix reports covered
    what was never covered. This stage is the only one that can prevent it, because
    it is the only one that may write the field.

    Co-occurrence inside the Method block that owns `hop_depth`, with an alternation
    on how the consequence is worded: a phrase pin on any single sentence here has
    broken on a reformat before, and "credited per depth", "shallower than it is"
    and "mislabelled" are the same fact.
    """
    consequence = ("coverage", "credit", "shallow", "mislabel", "depth nothing")
    owning = [
        block
        for block in blocks(METHOD)
        if "hop_depth" in block
        and "difficulty_understated" in block
        and any(word in block.lower() for word in consequence)
    ]
    assert owning, (
        "no single Method block pairs hop_depth with difficulty_understated and what an "
        "understated depth costs; this stage is the only one that may write the field, so "
        "prose that names only the inflated direction leaves the harmful one unaddressed"
    )


# The artifact run. A scenario on artifact-bound capabilities is driven by the
# files the target writes, so its hop depth counts rules, and an `exempt` cell is
# closed by a scenario whose every cell is exempt. Both conditions are ones a member
# can see in its own `reads`: each capability's `binding.kind` and each outcome
# class's `kind` in the world model. check-refs holds both rules only after the
# seal, against `02-scenarios.json`, so at this stage the prose is the only
# instrument.


def _negated(words: str, gap: int = 2) -> re.Pattern[str]:
    """A negation at most `gap` words in front of one of `words`.

    The same helper `test_skills_score.py` defines. A rule is turned around by a
    negation of its own verb or term ("does not count rules", "never close it"),
    not by a "not" elsewhere in its sentence, so each check below ties the
    negation to the word it would flip.
    """
    return re.compile(rf"(?:\bnot\b|\bnever\b|n't\b)\s+(?:[\w`]+\s+){{0,{gap}}}(?:{words})", re.I)


# A negation of the rule's own words: "not all", "not every", "is not exempt". A
# "not" elsewhere in the sentence does not turn the rule around.
_NOT_ALL_EXEMPT = _negated(r"(?:every|all|each|only|exempt)\b")


def method_step(number: int) -> str:
    """One numbered Method step, whitespace-normalised, paragraphs included.

    The same helper `test_skills_score.py` defines: a step's rule can live in a
    continuation paragraph, which `blocks(METHOD)` would hand back on its own.
    """
    section = section_body(load(SKILL), METHOD)
    start = section.index(f"\n{number}. **")
    try:
        end = section.index(f"\n{number + 1}. **", start)
    except ValueError:
        end = len(section)
    return re.sub(r"\s+", " ", section[start:end])


def _sentences(text: str) -> list[str]:
    """`text` cut after each `.` or `;` that a space follows.

    A file name such as `02-scenarios.json` has no space after its dot, so it is
    not cut, and neither is a field quoted with a colon, such as `kind: "exempt"`.
    """
    return re.split(r"(?<=[.;])\s+", text)


def test_propose_counts_rules_for_artifact_scenarios():
    """A scenario whose capabilities are all artifact-bound is driven by the files
    the target writes, not by tool calls, so its `hop_depth` counts the rules its
    output must meet together (`refs.scenario_hop_unit`). The range stays 1 to 5,
    the schema's.

    Step 8 counted tool calls only. A member that follows it on an artifact
    scenario writes a depth of 1 for a scenario that combines two rules, and
    coverage then credits a depth nothing tests: the understatement the step
    already calls the worse error. A goal counts only the scenarios of its own
    unit, so the step also says to give such a scenario a goal whose `hop_unit`
    is `rules`; check-refs reports a scenario whose unit is not its goal's only
    after the seal.

    The polarity is held in each of the three sentences, and each negation is
    tied to the word it would flip. The rule sentence must name artifact-bound
    capabilities with no negation in front ("not artifact-bound" fails), and must
    say the depth counts rules with no negation of the count ("counts tool calls,
    not rules" and "does not count rules" fail). The range sentence must not
    negate the range, and the `hop_unit` sentence must put `rules` with
    `hop_unit` with no negation between them or before its verb.

    Measured both ways in a RUBRICA_SKILLS_DIR copy: deleting the paragraph, the
    range sentence or the `hop_unit` sentence, flipping "all artifact-bound" to
    "not artifact-bound", "counts rules, not tool calls" to "counts tool calls,
    not rules" or "does not count rules but tool calls", "The range is the same,
    1 to 5" to "The range is not 1 to 5", "`hop_unit` is `rules`" to "`hop_unit`
    is `tool_calls`" or "`hop_unit` is not `rules`", or "Give such a scenario" to
    "Do not give such a scenario", turns this red; rewording each ("When every
    capability a scenario names is artifact-bound, its `hop_depth` is a number of
    rules"), or adding an unrelated "not" to the range or `hop_unit` sentence,
    keeps it green.
    """
    step = method_step(8)
    counts_rules = re.compile(
        r"\bcounts?\s+(?:the\s+)?rules\b|\bnumber of (?:the\s+)?(?:target's\s+)?rules\b"
        r"|\bin rules\b"
    )
    artifact_negated = re.compile(
        r"\b(?:not|no|none)\s+(?:all\s+|of\s+them\s+)?(?:\w+\s+)?artifact|n't\s+artifact"
    )
    not_counts = _negated(r"counts?\b", 1)
    assert any(
        counts_rules.search(s)
        and "artifact" in s
        and not artifact_negated.search(s)
        and not not_counts.search(s)
        for s in _sentences(step)
    ), (
        "Method step 8 has no sentence saying that the hop depth of a scenario on "
        "artifact-bound capabilities counts rules"
    )
    one_to_five = r"1(?:\s*-\s*|\s+to\s+|-to-|\s+and\s+|\s+through\s+)5\b"
    not_range = _negated(one_to_five, 3)
    assert any(
        re.search(rf"\b{one_to_five}", s) and not not_range.search(s) for s in _sentences(step)
    ), "Method step 8 does not say that a depth in rules has the same range, 1 to 5"
    # `hop_unit` and `rules` at most three words apart ("`hop_unit` is `rules`",
    # "a `hop_unit` of `rules`"), with no negation between them.
    unit_rules = re.compile(r"`hop_unit`(?P<between>(?:\s+[\w`]+){0,3}?)\s+`rules`")
    not_give = _negated(r"give\b|use\b|serve\b|pick\b|choose\b", 1)

    def names_a_rules_goal(sentence: str) -> bool:
        return not not_give.search(sentence) and any(
            not re.search(r"\bnot\b|\bnever\b|n't\b", m["between"])
            for m in unit_rules.finditer(sentence)
        )

    assert any(names_a_rules_goal(s) for s in _sentences(step)), (
        "Method step 8 does not say that such a scenario serves a goal whose `hop_unit` is "
        "`rules`; a goal counts only the scenarios of its own unit"
    )


def test_propose_keeps_exempt_cells_alone():
    """A scenario is exempt only when every cell it names is exempt, and check-refs
    reports one that mixes an exempt cell with one that is not, against the sealed
    `02-scenarios.json` (`refs._check_scenario_kinds`, rule 2). Step 5 is where a
    member decides which holes to take, so it is where an exempt cell is told how
    it is closed: by a scenario whose every cell is exempt.

    Scoped to step 5. One sentence must name `exempt` and every cell (or all the
    cells, or only exempt cells), with no negation of those words ("not all",
    "not exempt") and none right before its verb ("never close", "do not
    close"). Measured both ways in a RUBRICA_SKILLS_DIR copy: deleting the rule
    sentence, "every cell" flipped to "any cell", "whose every cell is exempt"
    flipped to "whose cells are not all exempt" or to "whose every cell is not
    exempt", or "Close it" flipped to "Never close it" or "Do not close it",
    turns this red; rewording it ("Give it a scenario in which all the cells are
    exempt", or the rule with ", not with one that mixes kinds" added) keeps it
    green.
    """
    universal = re.compile(
        r"\bevery cell\b|\ball (?:the |its |of its )?cells\b|\beach cell\b"
        r"|\bonly exempt cells\b"
    )
    not_close = _negated(r"close\b|give\b|use\b|cover\b|take\b", 1)
    assert any(
        "exempt" in s
        and universal.search(s)
        and not _NOT_ALL_EXEMPT.search(s)
        and not not_close.search(s)
        for s in _sentences(method_step(5))
    ), (
        "Method step 5 does not say that an exempt cell is closed by a scenario whose every "
        "cell is exempt"
    )
