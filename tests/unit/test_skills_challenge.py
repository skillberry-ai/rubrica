"""rb-challenge's contract, and the ordering that makes it independent.

The ordering test is the one that matters and it is genuinely structural: the
Method section must mention expected.json strictly *after* it mentions
answering from the seed. An adversary that reads the oracle first confirms
almost anything, and no schema can catch that -- the artifact looks identical.
"""

from __future__ import annotations

import re

from rubrica.artifacts import read_json
from rubrica.skills import SECTIONS, load, section_body, skills_dir
from rubrica.validate import ARTIFACT_SCHEMAS, STAGE_ARTIFACTS, schema_dir

SKILL = skills_dir() / "rb-challenge" / "SKILL.md"


def paragraphs(text: str) -> list[str]:
    """Blank-line-separated paragraphs.

    Used where a property is really a *co-occurrence*: a rule and the names it
    is about have to be stated together to be followed at all, and two mentions
    in unrelated sections are what makes a whole-body check vacuous.
    """
    return [chunk for chunk in text.split("\n\n") if chunk.strip()]


def _method_body() -> str:
    """The Method section alone, so the ordering below is about that section.

    Uses skills.section_body rather than splitting on "\\n## " by hand: that
    naive split is not fence-aware, and this skill's Method section contains a
    fenced block. A hand-rolled slice would cut at a `## ` line inside it and
    the ordering assertion would then be about a fragment.
    """
    skill = load(SKILL)
    assert SECTIONS[2] in skill.headings, "the Method section must exist"
    return section_body(skill, SECTIONS[2])


def test_the_contract_matches_the_stage_gate():
    skill = load(SKILL)
    assert skill.contract["stage"] == "challenge"
    assert set(skill.contract["schemas"]) == set(STAGE_ARTIFACTS["challenge"])
    # `reads` is pinned exactly, and this clause is load-bearing rather than
    # decorative. check_contract only requires each entry to be a public
    # RunPaths attribute, so `world_model` -- or any other artifact -- could be
    # added to this adversary's context and every other test in this file would
    # still pass. It was ruled deliberately withheld: refs._check_invariants
    # already evaluates every `machine:` invariant over every seed and the
    # orchestrator runs check-refs, so declaring the world model would buy no
    # coverage and add anchoring surface to the one stage whose entire value is
    # not being anchored. Widening this set is a plan-level decision.
    assert set(skill.contract["reads"]) == {"scenarios", "seed", "expected"}, (
        "rb-challenge reads exactly the scenario list, its own seed and its own oracle; "
        "any further read widens the context of the stage that exists to be un-anchored"
    )


def test_it_has_the_five_sections():
    assert all(section in load(SKILL).headings for section in SECTIONS)


def test_the_method_mentions_the_seed_before_it_mentions_the_oracle():
    """The independence, as a position comparison inside one section.

    This is the only mechanical grip there is on the ordering: the verdict
    artifact produced by an anchored adversary is byte-identical to one produced
    by an independent adversary, so nothing downstream can tell them apart. The
    live exercise is the real check; this stops the ordering being *removed*
    from the prompt.
    """
    method = _method_body()
    seed_at = method.find("seed.json")
    oracle_at = method.find("expected.json")
    assert seed_at >= 0, "the Method must name seed.json"
    assert oracle_at >= 0, "the Method must name expected.json"
    assert seed_at < oracle_at, "the Method must reach the seed before the oracle"


def test_the_method_says_the_oracle_is_read_last():
    """The ordering word has to sit in the paragraph that first names the oracle.

    **Strengthened from the plan's version under a fix-round-1 ruling.** The
    original was `"last" in method or "only then" in method` over the whole
    Method section. Measured against the delivered skill and confirmed by the
    reviewer: `"last"` occurred nowhere in Method, so the assertion rested
    entirely on `"only then"` in step 4's heading -- and the `"last"` disjunct
    is satisfiable by content that has nothing to do with the ordering. This
    fixture's own `scn-blocked` discriminating fact is "only its *last* comment
    names the blocker", so any future edit quoting it inside Method would
    satisfy the test permanently with the ordering sentence deleted. This is
    the only automated guard on this skill's central property, so a floor that
    can be satisfied by an unrelated word is not good enough.

    Checked as a co-occurrence in the Method paragraph that *first* names
    `expected.json`, because that is the paragraph a reader meets before any
    step tells them anything: whatever it says about the oracle is what a model
    reading in order acts on.
    """
    first_oracle = next(
        (para for para in paragraphs(_method_body()) if "expected.json" in para), None
    )
    assert first_oracle is not None, "the Method must name expected.json"
    lowered = first_oracle.lower()
    assert "last" in lowered or "only then" in lowered, (
        "the first Method paragraph to name expected.json must say when it is read; naming "
        "the oracle without the ordering is where an anchored adversary comes from:\n"
        f"{first_oracle}"
    )


def test_it_names_every_verdict_value():
    schema = read_json(schema_dir() / ARTIFACT_SCHEMAS["verdict"])
    enum = schema["properties"]["verdict"]["enum"]
    body = load(SKILL).body
    missing = [verdict for verdict in enum if verdict not in body]
    assert not missing, f"the skill never mentions verdict(s) {missing}"


def test_it_names_every_flag_the_schema_allows():
    """Each flag is required in one direction of the same comparison, and
    refs.check_verdicts reports either absence -- so a skill that does not know a
    flag exists produces a finding on a verdict that is otherwise correct.

    Derived from the enum rather than listed, which is why this test is the one
    that caught `difficulty_understated` -- added when the unrecordable
    understatement (docs/design/findings.md) was closed -- the moment the schema
    gained it: the docstring used to say "the only one today", and the enum is the
    authority for that claim, not the docstring.
    """
    schema = read_json(schema_dir() / ARTIFACT_SCHEMAS["verdict"])
    enum = schema["properties"]["flags"]["items"]["enum"]
    body = load(SKILL).body
    missing = [flag for flag in enum if flag not in body]
    assert not missing, f"the skill never mentions flag(s) {missing}"


def test_it_names_the_four_judgment_fields_the_verdict_carries():
    """Renamed: the old name said "the three boolean judgments and the call
    count", and the four fields are two booleans, an integer and an array --
    `alternative_answers` has never been a boolean and `minimum_tool_calls_found`
    is the count the old name already accounted for separately, so the name
    described a five-field verdict that does not exist.

    Derived from the schema rather than listed, so the name cannot drift from the
    fields again: every property of `verdict-0.1.json` that carries a *judgment*
    (as opposed to identity or the rendered verdict itself) must be named.

    `minimum_rules_found` is the one field exempt. It is the count of an
    artifact scenario, in place of `minimum_tool_calls_found`, and rb-challenge
    cannot tell when to write it: its reads are the scenarios, the seed and the
    expected file, and none of them says that a scenario is artifact-bound. A
    sentence that told it to write the field on such a scenario would be a
    condition it cannot follow. PR 2 gives rb-challenge something it can read
    that marks a scenario as artifact-bound, and then the skill names the field.
    """
    schema = read_json(schema_dir() / ARTIFACT_SCHEMAS["verdict"])
    identity = {"schema_version", "scenario_id", "verdict", "flags", "notes"}
    not_yet_readable = {"minimum_rules_found"}
    judgments = sorted(set(schema["properties"]) - identity - not_yet_readable)
    body = load(SKILL).body
    missing = [field for field in judgments if field not in body]
    assert not missing, f"the skill never mentions judgment field(s) {missing}"


def test_it_states_that_accept_is_incompatible_with_the_two_negatives():
    """check_verdicts reports accept alongside either false. A skill that does
    not know produces a self-contradictory verdict and spends the repair attempt.

    **Strengthened from the plan's version, which its own implementer note
    invited replacing.** The original was
    `load(SKILL).body.count("uniquely_determined") >= 2` -- shape 1 with a
    counter attached. It bounded nothing about the incompatibility: this skill
    names `uniquely_determined` in section 2's field list, in Method step 2
    where the judgment is made, and in the verdict-table prose, so deleting the
    Invariants entry that states the incompatibility outright still left three
    occurrences and the count passing.

    Checked instead as a co-occurrence inside the Invariants section, because
    the property is a *pairing of three names*: `accept` and both negatives
    have to appear together for the rule to be readable at all, and the section
    that owns a rule of this kind is the one the reader consults before filing
    a verdict.
    """
    invariants = section_body(load(SKILL), SECTIONS[3])
    owning = [
        para
        for para in paragraphs(invariants)
        if "accept" in para
        and "uniquely_determined" in para
        and "derivable_without_guessing" in para
    ]
    assert owning, (
        "no single Invariants paragraph states that accept is incompatible with both "
        "uniquely_determined: false and derivable_without_guessing: false; check_verdicts "
        "reports either combination, and a skill that does not know spends the repair attempt"
    )


def test_it_tells_the_adversary_to_report_the_oracle_wrong_when_it_is():
    """Row 4 of the verdict table: the highest-value catch in the pipeline, and
    the one a helpful model will not make unless told to.

    **Strengthened from the plan's version under a fix-round-1 ruling.** The
    original was `"disagree" in load(SKILL).body.lower()`. `"disagree"` occurs
    six times in the delivered skill and two of them have nothing to do with
    this property -- "a denormalised count that disagrees with the records it
    counts" in Method step 3, and a `scenario_id` that "disagrees with the name
    it is filed under" in Invariant 1. So both the section-5 condition *and*
    the brief-supplied verdict-table row could be deleted with the test still
    green, on the row the plan calls the pipeline's highest-value catch.

    Checked as a co-occurrence in the section-5 paragraph that owns the
    instruction: the trigger (a disagreement with `expected.json`) and the
    required action (say in `notes` that the oracle looks wrong) are only
    actionable stated together, and a helpful model needs the action spelled
    out or it defers to the label.
    """
    owning = [
        para
        for para in paragraphs(section_body(load(SKILL), SECTIONS[4]))
        if "expected.json" in para and "oracle looks wrong" in para.lower()
    ]
    assert owning, (
        "no Refusal-conditions paragraph pairs a disagreement with expected.json with the "
        "instruction to say in notes that the oracle looks wrong; a skill that leaves this "
        "out deletes the pipeline's highest-value catch, and a helpful model defers"
    )
    assert any("disagree" in para.lower() for para in owning), (
        "that paragraph must state the trigger as a disagreement, so the reader knows when "
        "the instruction applies"
    )


def test_the_output_section_names_both_flag_directions_together():
    """Section 2 introduces `flags`, so the reader who learns the field exists must
    learn there that it has two members and which comparison each answers.

    A co-occurrence inside the block that owns the field, not a whole-body check:
    both names appear in the Method table and in Invariant 4 as well, so a section-2
    field list that had kept saying "the only permitted value" would pass any
    presence check over `body` while telling the adversary the opposite of the
    schema. Which is what it said before the unrecordable understatement was
    closed, when it was true.
    """
    both = [
        block
        for block in paragraphs(section_body(load(SKILL), SECTIONS[1]))
        if "difficulty_overstated" in block and "difficulty_understated" in block
    ]
    assert both, (
        "no single Output block names both flag directions; the field list is where the "
        "adversary learns what flags exist, and a one-sided list contradicts the schema"
    )


def test_the_method_says_an_understated_hop_depth_does_not_force_a_verdict():
    """The ruling on the unrecordable understatement, and it has to be in the
    prompt with its reason.

    A flag whose remedy is a `hop_depth` edit cannot force a `re-seed`: `hop_depth`
    lives in `02-scenarios.json`, which `rb-propose` owns, `rb-instantiate` cannot
    change it, and the orchestrator shuts the propose door -- so a forced re-seed
    would be unrepairable by construction, the shape docs/design/limitations.md
    already records. Stating the verdict without the reason is what invites a later
    reader to "fix" it into a forced re-seed, so the reason is asserted alongside it.

    Three-way co-occurrence in one Method block: the flag, the verdict it leaves
    alone, and the ownership fact that is the reason. An alternation on the reason
    rather than a phrase pin -- naming the file or naming the stage that owns it are
    equally good, and pinning one of the two would break on a reformat.
    """
    owning = [
        block
        for block in paragraphs(_method_body())
        if "difficulty_understated" in block
        and "accept" in block
        and ("02-scenarios.json" in block or "rb-propose" in block)
    ]
    assert owning, (
        "no single Method block pairs difficulty_understated with the verdict it does not "
        "force and the reason it cannot -- hop_depth belongs to rb-propose, so a forced "
        "re-seed would be unrepairable; without the reason someone later 'fixes' this"
    )


def test_invariant_four_requires_the_flag_in_both_directions():
    """`refs.check_verdicts` reports a missing flag on either side of the
    comparison, so the invariant that tells the adversary about it must cover both.

    Scoped to the Invariants section for the reason
    `test_it_states_that_accept_is_incompatible_with_the_two_negatives` records:
    both flag names occur elsewhere in this file, so deleting half of this invariant
    leaves every whole-body check green on the direction that mislabels a shipped
    scenario.
    """
    owning = [
        block
        for block in paragraphs(section_body(load(SKILL), SECTIONS[3]))
        if "difficulty_overstated" in block and "difficulty_understated" in block
    ]
    assert owning, (
        "no single Invariants block requires both difficulty flags; check_verdicts reports "
        "either absence, and a one-sided invariant spends the repair attempt on the "
        "direction the skill was never told about"
    )


def test_the_verdict_table_row_for_an_understated_depth_scopes_its_absolute():
    """The table row must not read as governing the whole verdict.

    Step 4 says "read the verdict off the table", so a bolded absolute in a cell
    outranks a walk-back two blocks below it. The first draft of this row said
    "**never** a `re-seed`" flat, and the unrecordable understatement's own
    measured case is exactly the collision it mishandles: `sc-r1-b01-05` was a
    legitimate `re-seed` for an undeclared `cap-search-restaurants` *and* had an
    understated depth. A model treating the cell as governing downgrades a real
    row-2/3/4 `re-seed` to `accept`, shipping an ambiguous or non-derivable scenario
    -- strictly worse than the mislabel that finding set out to fix.

    So: the row must exist (it was reachable by no test at all -- deleting it left
    every predicate in this module green, because the flag name and the ruling both
    live elsewhere), and if it denies a `re-seed` it must scope the denial. The
    scoping alternation is deliberately loose: dropping the clause entirely also
    passes, because the paragraph below carries the ruling and a table cell is not
    the place to argue it. What must not pass is an unscoped absolute.
    """
    rows = [
        line
        for line in _method_body().splitlines()
        if line.lstrip().startswith("|")
        and "hop_depth" in line
        and "difficulty_understated" in line
    ]
    assert rows, (
        "the Method verdict table has no row for a call count above the claimed "
        "hop_depth; step 4 tells the adversary to read the verdict off that table, so a "
        "missing row is a case with no stated answer"
    )
    scoped = ("on this row", "on this ground", "this ground alone", "by itself", "alone")
    for row in rows:
        if "re-seed" not in row:
            continue
        assert any(marker in row for marker in scoped), (
            "the row denies a re-seed without scoping the denial to this ground; rows 2 to 4 "
            "can each warrant a genuine re-seed on the same scenario, and a cell read as "
            f"governing downgrades one of those to accept:\n{row}"
        )


def test_the_method_turns_a_failed_judge_check_into_a_re_seed():
    """Any `false` among a criterion's four `judge_checks` is a `re-seed`, and the
    verdict names the criterion, the check it failed and the rewording.

    Pinned to the rule's own content, in one Method block: one false among the
    four checks forces the verdict, and the notes carry the failing check and
    a rewording. An earlier version looked only for "judge_checks", "re-seed"
    and "false" in one block, and stayed green with the rule deleted, since
    other blocks hold all three words. Measured: red with the rule's paragraph
    deleted; green under four rewordings of its first sentence ("A single
    `false` among the four ...", "If any of the four is `false`, the verdict
    is `re-seed` ...", "One `false` among the four checks makes ...", "Should
    any of the four checks be `false`, the verdict is `re-seed` ...").
    """
    flat = [" ".join(block.split()) for block in paragraphs(_method_body())]
    owning = [
        b
        for b in flat
        if re.search(r"\bfour\b", b)
        and "`false`" in b
        and re.search(r"(makes the verdict|the verdict is) `re-seed`", b)
        and "the check it failed" in b
        and "rewording" in b
    ]
    assert owning, (
        "no Method block says one false judge check makes the verdict re-seed and names "
        "the failing check and its rewording"
    )


def test_blind_answer_satisfies_is_checked_against_the_step_1_answer():
    """The check that makes the judge audit independent of the author.

    `answer_reference` was written by the party who wrote the criterion, so a
    criterion tuned to it passes `reference_satisfies` by construction. The
    answer this stage reached blind, before the oracle was open, is the only
    independent correct answer in the run -- and only if the check names it.

    Scoped to the *defining sentence* -- the first one of the block that
    introduces the check -- not to the block: measured, the block-level version
    stayed green with the tie deleted, because the same bullet mentions step 1
    again in its sentence about an own-mistake answer.
    """
    owning = [
        block.split(". ", 1)[0]
        for block in paragraphs(_method_body())
        if "`blind_answer_satisfies` --" in block
    ]
    owning = [sentence for sentence in owning if "step 1" in sentence.lower()]
    assert owning, (
        "no Method block ties blind_answer_satisfies to the answer recorded at step 1; "
        "checked against anything else it is reference_satisfies a second time"
    )


def test_a_refusal_condition_covers_a_failed_judge_criterion():
    """The pull here is to keep an otherwise clean `accept` by rounding a
    borderline check up, or to fix the criterion yourself. Section 5 must name
    the trigger (a `false` judge check) and the action (`re-seed`) together."""
    owning = [
        para
        for para in paragraphs(section_body(load(SKILL), SECTIONS[4]))
        if "llm_judge" in para and "re-seed" in para and "false" in para
    ]
    assert owning, "no Refusal-conditions paragraph pairs a failed llm_judge check with re-seed"


def _row_numbers(span: str) -> set[int]:
    """The row numbers a prose span names: `1 to 4`-style ranges and lone integers."""
    numbers: set[int] = set()
    for low, high in re.findall(r"(\d+)\s+(?:to|through)\s+(\d+)", span):
        numbers.update(range(int(low), int(high) + 1))
    span = re.sub(r"\d+\s+(?:to|through)\s+\d+", " ", span)
    numbers.update(int(n) for n in re.findall(r"\d+", span))
    return numbers


def test_the_judge_row_is_one_of_the_rows_that_decide_the_verdict():
    """The `llm_judge` row is a `re-seed` row, and the sentence that says which
    rows decide the verdict must count it.

    Measured on an earlier draft: the row was first inserted at position 5, which renumbered
    the two hop-depth rows while the prose still said "rows 1 to 4 decide the
    verdict" and "rows 5 and 6" add a flag -- so the judge row was read as a
    flag row, and "Reserve `re-seed` ... for what rows 1 to 4 describe"
    contradicted it outright. This computes the row's number from the table
    itself, so a future insertion that shifts it without updating the sentence
    goes red.
    """
    method = _method_body()
    table = [line.strip() for line in method.splitlines() if line.lstrip().startswith("|")]
    data_rows = table[2:]  # header and separator first
    judge = [i for i, row in enumerate(data_rows, 1) if "llm_judge" in row]
    assert len(judge) == 1, "the verdict table must carry exactly one llm_judge row"
    (number,) = judge
    assert "re-seed" in data_rows[number - 1], "the llm_judge row must be a re-seed row"

    flat = " ".join(method.split())
    deciding = re.findall(r"([^:.;]*)\bdecide the verdict\b", flat)
    assert deciding, "the Method must say which table rows decide the verdict"
    covered = set().union(*(_row_numbers(span) for span in deciding))
    assert number in covered, (
        f"the llm_judge row is row {number}, but the sentence naming the rows that decide "
        f"the verdict covers only {sorted(covered)}; a re-seed row outside it reads as a flag"
    )


# --- rule-derived numbers and minimal answers (tau2 airline, 2026-12-08) ------
#
# Measured on a real run: three correct policy-derived scenarios were rejected
# as "not derivable from the seed" because the challenger cannot see the rule,
# and the one wrong fee was missed for the same reason. The rule lives in the
# world model, which is not in this stage's reads; the derivation the author
# states in an assertion's `rationale` is what this stage can check.


def test_step_3_does_not_call_a_rule_applied_value_underivable():
    """A value that applies a rule to records the seed holds is not material
    the world lacks. The block must tie the missing rule to
    `derivable_without_guessing` being `true` and to the target's policy, which
    the target system applies and this stage does not read."""
    owning = [
        block
        for block in paragraphs(_method_body())
        if "rule" in block.lower()
        and "derivable_without_guessing" in block
        and "`true`" in block
        and "policy" in block.lower()
        and "inputs" in block.lower()
    ]
    assert owning, (
        "no Method block says a value whose rule is missing from the seed, but whose inputs "
        "are all there, keeps derivable_without_guessing true"
    )


def test_step_4_checks_a_stated_derivation_instead_of_rejecting_it():
    """The arithmetic against the seed, one result everywhere, the rule
    consistent with the seed it is applied to -- and never a reject only
    because the rule is not in the seed."""
    owning = [
        block
        for block in paragraphs(_method_body())
        if "`rationale`" in block
        and "arithmetic" in block.lower()
        and "derivation" in block.lower()
        and "reject" in block
        and "answer_reference" in block
    ]
    assert owning, (
        "no Method block checks an assertion rationale's stated derivation (arithmetic, one "
        "result across assertions and answer_reference) and forbids rejecting it for the "
        "rule's absence from the seed"
    )
    # A wrong rule stated consistently passes the arithmetic and one-result checks;
    # only checking the rule's conditions against the records, and what it omits,
    # can catch it.
    flat = [" ".join(block.lower().split()) for block in owning]
    assert any("condition" in b and "records" in b and "omits" in b for b in flat), (
        "the derivation block never checks every condition the stated rule turns on against "
        "the seed records, nor that the rule omits no condition the records make relevant"
    )


def test_the_blind_answer_is_written_minimally():
    """`answer_reference` restates everything; a minimal correct answer is the
    one an over-asking criterion fails. The blind-answer check must say the
    step 1 answer is minimal and that a failing clause is named."""
    owning = [
        block
        for block in paragraphs(_method_body())
        if "`blind_answer_satisfies` --" in block
        and "minimal" in block.lower()
        and "nothing more" in block.lower()
        and "clause" in block.lower()
    ]
    assert owning, (
        "the blind_answer_satisfies block never says the step 1 answer is written minimally "
        "-- what the question asks and nothing more -- or that the over-asking clause is named"
    )


def test_the_underivable_refusal_excludes_a_rule_applied_value():
    """Section 5's first condition fires on `derivable_without_guessing: false`
    and closes the oracle, which is exactly how the three correct scenarios were
    rejected. It must say a value resting on a rule you cannot see is not it."""
    owning = [
        para
        for para in paragraphs(section_body(load(SKILL), SECTIONS[4]))
        if "`derivable_without_guessing: false`" in para and "rule" in para.lower()
    ]
    assert owning, (
        "the cannot-answer refusal condition does not exclude a value that applies a rule "
        "the seed does not state to inputs it does"
    )


def test_a_rule_made_number_with_no_derivation_is_a_re_seed():
    """Step 3 keeps `derivable_without_guessing` true for a rule-made value, so
    an old-style oracle with a wrong fee and no derivation would otherwise match
    row 1 and be accepted. The missing derivation is detectable (rb-instantiate's
    Invariant 10 requires it), so the Method must make it a `re-seed`, and the
    verdict table must carry it in a row that decides the verdict."""
    method = _method_body()
    flat = [" ".join(block.split()) for block in paragraphs(method)]
    assert any("no stated derivation" in b and "re-seed" in b for b in flat), (
        "no Method block makes a rule-made number with no stated derivation a re-seed"
    )
    rows = [line for line in method.splitlines() if line.lstrip().startswith("|")][2:]
    assert any("does not derive" in row and "re-seed" in row for row in rows), (
        "no verdict-table row carries the missing-derivation re-seed"
    )


def test_an_open_blind_value_is_filled_from_the_challengers_own_check():
    """Filling line 1's open value with the oracle's figure would turn the
    blind-answer check into reference_satisfies a second time. It must be the
    figure the challenger's own derivation check produced."""
    owning = [
        " ".join(block.lower().split())
        for block in paragraphs(_method_body())
        if "`blind_answer_satisfies` --" in block
    ]
    assert any("left open" in b and "your own" in b and "not the oracle" in b for b in owning), (
        "the blind_answer_satisfies block never says an open value is filled with the figure "
        "the challenger's own check produced, not the oracle's"
    )


def test_the_blind_answer_is_stripped_by_rule_before_the_criterion_is_judged():
    """A tau2 airline run (2026-12-08) shipped two criteria that failed a minimal correct answer --
    one demanding a reason for declining, one an identifier the user never asked
    for -- while this check recorded `true`, because the challenger's blind answer
    was fuller than minimal. "Minimal" has to be an operation: strip reasons unless
    the question asks why, strip identifiers the question neither asks for nor
    needs, strip restated inputs, then judge the criterion against what is left."""
    flat = [
        " ".join(block.lower().split())
        for block in paragraphs(_method_body())
        if "`blind_answer_satisfies` --" in block
    ]
    assert flat, "no Method block owns the blind_answer_satisfies check"
    block = flat[0]
    assert re.search(r"\b(strip|remov)", block), "the minimal answer is not produced by stripping"
    assert re.search(r"(reason|justification).{0,200}\bwhy\b", block), (
        "reasons are not stripped unless the question asks why"
    )
    assert re.search(r"\b(identifier|ids?)\b.{0,200}\bneed", block), (
        "identifiers the question neither asks for nor needs are not stripped"
    )
    assert re.search(r"\b(supplied|already gave|already said|restat)", block), (
        "restated user inputs are not stripped"
    )
    assert re.search(r"(stripped|minimal) answer.{0,300}`false`", block), (
        "the criterion is not evaluated against the stripped answer, with a failing clause false"
    )


# --- the right check per fact (tau2 airline, 2026-12-10) ---------------------
#
# rb-instantiate now gives each fact one check, of the kind most reliable for it,
# and a judge replaces a fragile text check instead of sitting beside it. The
# adversary is the stage that reads the oracle against the seed, so it is the one
# that can see a fragile text check left on a fact.


def test_the_method_re_seeds_a_text_check_on_a_fragile_fact():
    """Every fact is checked exactly once, and a text check on a fragile fact --
    several renderings, or an exclusion of a trap a correct answer would name --
    is a re-seed naming the fact and the kind that should check it. Co-occurrence
    in one Method block, since `re-seed` and `fragile` alone are not the rule."""
    flat = [" ".join(block.lower().split()) for block in paragraphs(_method_body())]
    assert any(
        "exactly once" in b
        and "fragile" in b
        and "re-seed" in b
        and "rendering" in b
        and "`answer_excludes`" in b
        and "dismiss" in b
        and re.search(r"\bname.{0,80}\bfact\b.{0,80}\bkind\b", b)
        for b in flat
    ), (
        "no Method block checks each fact exactly once and re-seeds a text check on a fragile "
        "fact (several renderings, or a trap a correct answer names), naming the fact and kind"
    )


def test_a_judge_on_a_cleanly_checked_fact_is_noted_not_re_seeded():
    """The mirror case costs one model call and changes no verdict, so it is a
    note, not a re-seed: a re-seed there spends the scenario's one repair on cost."""
    flat = [" ".join(block.lower().split()) for block in paragraphs(_method_body())]
    assert any(
        "judge" in b
        and "cleanly" in b
        and re.search(r"\bnot a `?re-seed`?", b)
        and "cost" in b
        and "`notes`" in b
        for b in flat
    ), (
        "no Method block says a judge on a fact a deterministic check tests cleanly is noted "
        "in `notes` as a cost, not re-seeded"
    )


def test_the_per_fact_row_is_one_of_the_rows_that_decide_the_verdict():
    """The per-fact row is a re-seed row, so both sentences that enumerate the
    verdict-deciding rows -- "decide the verdict" and "Reserve `re-seed`" -- must
    count it, as for the judge row: a re-seed row outside them reads as a flag."""
    method = _method_body()
    blocks = paragraphs(method)
    owner = [i for i, b in enumerate(blocks) if "read the verdict off the table" in b]
    assert len(owner) == 1, "Method must introduce exactly one verdict table"
    following = blocks[owner[0] + 1] if owner[0] + 1 < len(blocks) else ""
    table = [line.strip() for line in following.splitlines() if line.lstrip().startswith("|")]
    data_rows = table[2:]
    fact = [i for i, row in enumerate(data_rows, 1) if "fragile" in row and "fact" in row]
    assert len(fact) == 1, "the verdict table must carry exactly one row for a fragile fact"
    (number,) = fact
    row = data_rows[number - 1]
    assert "re-seed" in row, "the fragile-fact row must be a re-seed row"
    assert "no assertion" in row and "question asks" in row, (
        "the row does not cover a value or call the question asks for that no assertion checks"
    )

    flat = " ".join(method.split())
    for pattern in (r"([^:.;]*)\bdecide the verdict\b", r"Reserve `re-seed`([^.;]*)"):
        spans = re.findall(pattern, flat)
        assert spans, f"the Method has no sentence matching {pattern!r}"
        covered = set().union(*(_row_numbers(span) for span in spans))
        assert number in covered, (
            f"the fragile-fact row is row {number}, but the sentence matching {pattern!r} "
            f"covers only {sorted(covered)}"
        )


def test_a_clean_value_equals_beside_a_judge_is_the_floor_not_a_duplicate():
    """rb-instantiate allows a clean `value_equals` on a judged fact's exact
    decisive value as the floor; the challenger must not re-seed it as a second
    check. Only a fragile text check on the judge's fact is the duplicate."""
    flat = [" ".join(block.lower().split()) for block in paragraphs(_method_body())]
    assert any(
        re.search(r"clean `value_equals`.{0,80}decisive value.{0,80}floor", b)
        and re.search(r"only a fragile text check", b)
        for b in flat
    ), "the per-fact check never says a clean value_equals beside a judge is the floor"


def test_an_unchecked_asked_fact_is_a_re_seed_but_an_unnamed_near_miss_is_not():
    """The no-assertion re-seed covers only what the
    question asks for -- a value or a call -- not every step 2 near-miss, and a
    trap counts as checked by a `value_equals` on the right answer or by a
    judge's exclusion clause. Without the scoping the challenger re-seeds sound
    scenarios for traps nothing needs to name."""
    flat = [" ".join(block.lower().split()) for block in paragraphs(_method_body())]
    owning = [b for b in flat if "exactly once" in b and "fragile" in b]
    assert owning, "no Method block owns the per-fact check"
    b = owning[0]
    assert re.search(r"question asks for.{0,40}no assertion.{0,40}`re-seed`", b), (
        "the per-fact check does not re-seed a value or call the question asks for that no "
        "assertion checks"
    )
    assert re.search(r"near-miss that nothing names is not", b), (
        "the per-fact check does not exempt a step 2 near-miss nothing names"
    )
    assert re.search(r"trap counts as checked by a `value_equals`.{0,120}exclusion clause", b), (
        "the per-fact check does not say a trap is checked by a value_equals on the right "
        "answer or by a judge's exclusion clause"
    )


def test_the_clean_floor_is_defined_and_excludes_fragile_renderings():
    """ "Clean" decides whether a value_equals beside a judge is a floor or a
    re-seed, so it must be defined where it is used: one canonical rendering a
    correct answer writes verbatim, never money, a date or a status word."""
    flat = [" ".join(block.lower().split()) for block in paragraphs(_method_body())]
    assert any(
        re.search(r"clean when.{0,80}one canonical rendering.{0,80}verbatim", b)
        and re.search(r"never money, a date or a status word", b)
        for b in flat
    ), "the Method never defines a clean check (one canonical rendering; never money/date/status)"


def test_a_record_referred_to_by_its_exact_id_is_not_a_fragile_fact():
    """A record id has one canonical rendering; only a card or record referred to
    in words is fragile. Without the distinction the challenger re-seeds a sound
    value_equals on an id."""
    flat = [" ".join(block.lower().split()) for block in paragraphs(_method_body())]
    assert any(
        "fragile" in b and re.search(r"referred to in words.{0,120}rather than by its exact id", b)
        for b in flat
    ), "the per-fact check does not limit the card-or-record rendering to references in words"


def test_a_refusal_condition_covers_the_per_fact_check():
    """The pull is to accept an otherwise clean scenario; Section 5 must name the
    trigger (a fragile text check, or an asked fact nothing checks) and the action."""
    flat = [" ".join(p.lower().split()) for p in paragraphs(section_body(load(SKILL), SECTIONS[4]))]
    assert any(
        "fragile" in p
        and "no assertion" in p
        and "re-seed" in p
        and re.search(r"fact.{0,40}assertion index.{0,40}kind", p)
        for p in flat
    ), "no Refusal-conditions paragraph re-seeds a fragile text check or an unchecked asked fact"


# -- one judge per fact; the references that look clean and are not -----------
#
# Measured on a tau2 airline run (2026-12-10): four judges each held two
# asked facts and nothing flagged them; correct answers lost points to a
# `value_equals` on a payment-method id, on an id the user supplied, on airport
# codes, and to an `answer_excludes` on a value a correct answer named to rule
# it out. The challenger is the stage that can see each.


def _flat_method() -> list[str]:
    return [" ".join(block.lower().split()) for block in paragraphs(_method_body())]


def test_a_judge_asserting_two_asked_facts_is_a_re_seed_naming_the_split():
    assert any(
        "each judge checks one fact" in b
        and re.search(r"two or more facts the question asks for.{0,120}`re-seed`", b)
        and re.search(r"each fact to split", b)
        for b in _flat_method()
    ), (
        "no Method block re-seeds a criterion asserting two or more asked facts, naming the "
        "facts to split"
    )


def test_the_fragile_references_are_re_seeds_the_same_way():
    owning = [b for b in _flat_method() if "look clean and are fragile" in b]
    assert len(owning) == 1, "no single Method block names the references that look clean"
    (b,) = owning
    assert re.search(r"payment method, card, place", b) and "canonical id" in b, (
        "the block does not cover a payment method, card or place named in words despite its id"
    )
    assert re.search(r"id or value the user supplied.{0,80}tests nothing", b), (
        "the block does not re-seed a check on an id the user supplied"
    )
    assert re.search(r"`answer_excludes` on a value a correct answer could name", b) and (
        "exclusion clause" in b
    ), "the block does not re-seed an answer_excludes on a value a correct answer could name"
    assert "`re-seed`" in b


def test_row_8_covers_a_two_fact_judge_and_a_user_supplied_id():
    method = _method_body()
    blocks = paragraphs(method)
    owner = [i for i, blk in enumerate(blocks) if "read the verdict off the table" in blk]
    following = blocks[owner[0] + 1]
    rows = [line for line in following.splitlines() if "fragile" in line and "fact" in line]
    assert len(rows) == 1
    row = rows[0].lower()
    assert "two or more asked facts" in row and "split" in row, (
        "the fragile-fact row does not cover one judge asserting two or more asked facts"
    )
    assert "user supplied" in row, "the fragile-fact row does not cover a user-supplied id"


def test_a_refusal_condition_covers_a_two_fact_judge_and_a_user_supplied_id():
    flat = [" ".join(p.lower().split()) for p in paragraphs(section_body(load(SKILL), SECTIONS[4]))]
    assert any(
        "fragile" in p
        and "two or more asked facts" in p
        and "user supplied" in p
        and "payment method" in p
        and "re-seed" in p
        for p in flat
    ), (
        "no Refusal-conditions paragraph covers a two-fact judge, a user-supplied id, "
        "or a reference in words"
    )


def test_the_clean_definition_excludes_a_reference_a_correct_answer_names_in_words():
    """The clean definition once said only "an exact id or number", which still
    licensed a `value_equals` on a payment-method id beside a judge -- a failure
    measured on a tau2 airline run (2026-12-10). Clean now also requires that no
    correct answer names it in words, in the definition and in the
    judge-on-a-clean-fact exemption; the older fragile
    list names payment methods and places."""
    flat = _flat_method()
    assert any(
        re.search(r"clean when.{0,80}one canonical rendering", b)
        and re.search(r"no correct answer names it in words.{0,40}payment method, card or place", b)
        for b in flat
    ), "the clean definition does not exclude a payment method, card or place named in words"
    assert any(
        re.search(r"exact id that a `value_equals` holds and no correct answer names in words", b)
        for b in flat
    ), "the judge-on-a-clean-fact exemption still covers an id a correct answer names in words"
    assert any(
        "exactly once" in b and re.search(r"payment method, card, place or record referred to", b)
        for b in flat
    ), "the per-fact block's fragile list does not name payment methods and places"


# -- the judging opt-in: both modes -----------------------------------------------
def _flat(heading: str) -> list[str]:
    return [" ".join(p.split()) for p in paragraphs(section_body(load(SKILL), heading))]


def test_inputs_say_expected_json_carries_the_judging_setting():
    """rb-challenge reads neither the world model nor the manifest, so the instance
    is its only source for the setting; the rule must say where, and that off is
    the default."""
    assert any(
        "`judging`" in p and "`llm_judge`" in p and re.search(r"\bdefault\b", p)
        for p in _flat(SECTIONS[0])
    ), "Inputs does not say expected.json's `judging` block carries the setting"


def test_with_judging_off_the_per_fact_check_is_skipped():
    """With judging off, rb-instantiate writes tests as before the judge existed, so
    the per-fact check does not apply: no fragile check, unchecked asked fact or
    user-supplied id is a re-seed. Only an `llm_judge` in such an instance is.
    Measured: red with the judging-off paragraph deleted; green with "skip the
    per-fact check" reworded to "pass over the per-fact check"."""
    owner = [
        p
        for p in _flat(SECTIONS[2])
        if "judging off" in p and re.search(r"(skip|pass over) the per-fact check", p)
    ]
    assert owner, "Method does not skip the per-fact check with judging off"
    p = owner[0]
    assert "asked value or call no assertion checks" in p and "none of these is a `re-seed`" in p
    assert re.search(r"`llm_judge` in an instance whose `judging` is off", p)


def test_row_8_and_its_refusal_are_scoped_to_judging_on():
    """Measured: red with row 8's judging-off half removed; green with the refusal
    condition reworded to "holds only when `judging` is on"."""
    row = [
        line
        for line in _method_body().splitlines()
        if line.lstrip().startswith("|") and "fragile on it" in line
    ]
    assert len(row) == 1, row
    assert "With judging on:" in row[0] and "With judging off: any judge assertion" in row[0]
    refusal = [p for p in _flat(SECTIONS[4]) if "checked by the wrong kind" in p and "judging" in p]
    assert refusal and re.search(r"only (with|when) `judging` (is )?on", refusal[0]), (
        "the per-fact refusal condition is not scoped to judging on"
    )


# -- Phase B: the offer-only trap, row 8 after a re-seed, a loosened criterion -----
def _trap_fails_block() -> str:
    blocks = [b for b in _flat(SECTIONS[2]) if "`trap_fails` --" in b]
    assert len(blocks) == 1, "Method must carry exactly one `trap_fails` block"
    return blocks[0].lower()


def test_trap_fails_includes_an_answer_that_offers_the_action_without_doing_it():
    """Class 1: on real answers a reply that quoted the right value and asked "shall I
    proceed?" passed a value-only criterion."""
    b = _trap_fails_block()
    assert re.search(r"\boffers?\b", b) and "confirm" in b and "action" in b
    assert re.search(r"completed outcome", b) and "`false`" in b, (
        "the trap_fails block does not fail a criterion an offer-only answer passes"
    )


def test_the_offer_only_trap_is_scoped_to_an_oracle_that_does_the_action():
    """When the correct reply declines, asks or waits for confirmation, the
    offer-only answer is correct, and the trap is the one that claims the action done."""
    b = _trap_fails_block()
    assert re.search(r"when (it|the oracle) carries (it|the action) out", b), (
        "the offer-only trap is not scoped to an oracle that carries the action out"
    )
    assert re.search(r"when (it|the oracle) does not", b) and "never a trap" in b, (
        "the trap_fails block does not say a correct decline or confirmation is never a trap"
    )
    assert re.search(r"(performs|claims) .{0,30}(the action|the write)", b), (
        "the trap_fails block does not make the done-claim the trap when the oracle does not act"
    )


def test_a_confirmation_oracle_recasts_the_blind_answer():
    """The challenger cannot read a world-model confirmation rule, so its
    step 1 answer performs the write; held to a confirm-first criterion it would
    always fail. It is recast, as an open rule-made value is filled."""
    blocks = [b.lower() for b in _flat(SECTIONS[2]) if "`blind_answer_satisfies` --" in b]
    assert len(blocks) == 1
    b = blocks[0]
    assert "confirm" in b and "`rationale`" in b and "recast" in b and "world model" in b, (
        "the blind-answer block does not recast the step 1 answer for a confirmation oracle"
    )


def test_trap_fails_holds_a_loosened_criterion_to_its_widest_reading():
    """Class 6: a criterion loosened at a re-seed accepted a reason the user never gave."""
    b = _trap_fails_block()
    assert "widest reading" in b and re.search(r"never (gave|asked)", b) and "`false`" in b, (
        "the trap_fails block does not build the answer a loosened criterion's widest reading "
        "accepts"
    )


def test_row_8_applies_on_a_challenge_after_a_re_seed():
    """Class 5: a re-seed deleted a judge and the re-challenge accepted the instance
    with the asked fact unchecked."""
    assert any(
        "re-seed" in p
        and re.search(r"every pass", p.lower())
        and re.search(r"(deleted|dropped|removed) a judge", p.lower())
        and "no assertion" in p
        and "row 8" in p.lower()
        for p in _flat(SECTIONS[2])
    ), "Method never says row 8's unchecked-fact re-seed applies on a challenge after a re-seed"


def test_the_recast_covers_any_rule_quoted_refusal_or_ask_first_oracle():
    """The step 1 answer cannot see any world-model rule, so a correct
    refusal criterion would fail it too and trigger a needless re-seed."""
    blocks = [b.lower() for b in _flat(SECTIONS[2]) if "`blind_answer_satisfies` --" in b]
    assert len(blocks) == 1
    b = blocks[0]
    assert re.search(r"refuses.{0,40}asks.{0,40}first", b) and "rule" in b and "recast" in b, (
        "the blind-answer recast is limited to confirm-before-write, not any rule-quoted "
        "refusal or ask-first oracle"
    )


def test_step_4_judges_whether_a_judges_pointer_supports_its_criterion():
    """rb-instantiate tells its author that rb-challenge judges whether a judge's
    record supports the criterion; rb-challenge has to say it does, since no gate
    compares the two. Measured: red with the paragraph deleted; green with "judge
    what it shows" reworded to "decide what it shows"."""
    owner = [p for p in _flat(SECTIONS[2]) if "seed_pointer`" in p and "`llm_judge`" in p]
    assert owner, "Method never says rb-challenge reviews a judge's pointer"
    p = owner[0]
    assert re.search(r"never that the record supports", p) and "row 4" in p, p


def test_step_4_never_asks_to_move_an_exclusions_pointer_to_a_real_record():
    """Rounds 3 to 5 of the live exercise asked for an `answer_excludes` pointer to be
    moved to a real record, which check-refs rejects. Measured: red with the
    sentence deleted; green with "never ask for" reworded to "do not ask for"."""
    assert any(
        "`answer_excludes`" in p
        and re.search(r"resolve to \*?nothing\*?", p)
        and re.search(r"(never|do not) ask for an exclusion's pointer to be moved", p)
        for p in _flat(SECTIONS[2])
    ), "Method does not forbid asking to move an exclusion's pointer to a real record"


def test_the_review_checks_the_decisive_marks_and_row_8_names_them():
    """A write left unmarked lets a missed or misdirected write keep most of its
    score; a marked lookup caps a correct answer that skipped it. Either is a
    re-seed under row 8. Measured: red with the paragraph deleted or the row's
    clause removed; green with "flagged" for "marked" in both."""
    owning = [p for p in _flat_method() if "decisive" in p and "re-seed" in p]
    assert owning, "Method never checks a trajectory's decisive marks"
    p = owning[0]
    assert re.search(r"(unmarked|unflagged|not (marked|flagged))", p) and re.search(
        r"(lookup|read)", p
    )
    rows = [
        line.lower()
        for line in _method_body().splitlines()
        if line.strip().lower().startswith("| with judging on")
    ]
    assert rows and "decisive" in rows[0], "row 8 does not name a wrong decisive mark"
