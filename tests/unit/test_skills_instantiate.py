"""rb-instantiate's contract, and the rules its prompt must state completely.

The vocabulary and grounding checks are the important ones. This stage writes
the artifact that reaches the scorer, and every rule it does not know is a rule
layer 2 will report *after* a fan-out has been paid for.
"""

from __future__ import annotations

import re

from rubrica.skills import SECTIONS, load, section_body, skills_dir
from rubrica.suite.verify import ASSERTION_KINDS, DATA_KINDS, TRAJECTORY_KINDS
from rubrica.validate import STAGE_ARTIFACTS

SKILL = skills_dir() / "rb-instantiate" / "SKILL.md"

# The section that owns the rules this file checks. Four tests below scope to
# it rather than to the whole file: `load(...).body` is the entire document,
# frontmatter and mandatory headings included, so a whole-body substring check
# is satisfied by text that has nothing to do with the property it names.
METHOD = SECTIONS[2]


def method_body() -> str:
    """The Method section's text, via the parser's own fence-aware slicer."""
    return section_body(load(SKILL), METHOD)


def paragraphs(text: str) -> list[str]:
    """Blank-line-separated paragraphs.

    Used where a property is really a *co-occurrence*: a rule and the remedy
    it prescribes have to be stated together to be followed, and two mentions
    in unrelated paragraphs are what made the whole-body versions of these
    checks vacuous.
    """
    return [chunk for chunk in text.split("\n\n") if chunk.strip()]


def test_the_contract_matches_the_stage_gate():
    skill = load(SKILL)
    assert skill.contract["stage"] == "instantiate"
    assert set(skill.contract["schemas"]) == set(STAGE_ARTIFACTS["instantiate"])


def test_it_writes_the_rationale_as_well_as_the_two_gated_artifacts():
    """Section 6 step 6: the rationale is what lets a reviewer judge fairness
    without reverse-engineering the seed. No schema gates it, so nothing but
    this would require it to exist.
    """
    writes = load(SKILL).contract["writes"]
    assert set(writes) == {"seed", "expected", "rationale"}


def test_it_has_the_five_sections():
    assert all(section in load(SKILL).headings for section in SECTIONS)


def test_it_names_every_kind_in_the_closed_vocabulary():
    """Imported from the scorer. A kind the skill does not know is a kind it
    cannot use; a kind it invents scores as failed and the schema does not
    catch it, because the shape is fine.
    """
    body = load(SKILL).body
    missing = [kind for kind in ASSERTION_KINDS if kind not in body]
    assert not missing, f"the skill never mentions assertion kind(s) {missing}"


def test_it_states_that_the_vocabulary_is_closed():
    """Where the five kinds are listed, that listing must be declared closed.

    **Strengthened from the plan's version under a Task 11 ruling.** The
    original was `"closed" in load(SKILL).body.lower()`, which this skill
    satisfies twice over with "closed objects" and "a closed object" -- both
    about JSON `additionalProperties`, neither about the assertion vocabulary.
    Deleting the sentence that says the vocabulary cannot be extended left it
    passing, so it bounded nothing.

    Checked as a co-occurrence in one paragraph: the paragraph that enumerates
    the vocabulary is the paragraph that has to say it is closed, since a
    reader who has just been handed five kinds is exactly the reader who needs
    to be told there is no sixth.
    """
    owning = [
        para for para in paragraphs(method_body()) if all(kind in para for kind in ASSERTION_KINDS)
    ]
    assert owning, "no single Method paragraph enumerates the whole assertion vocabulary"
    assert any("closed" in para.lower() for para in owning), (
        "the paragraph enumerating the vocabulary must say it is closed; a kind the skill "
        "invents scores as failed and no schema catches it"
    )


def test_it_states_the_grounding_rule_for_both_families():
    """Two rules, and getting them backwards is a schema failure per assertion:
    the expected schema forbids capability_id on a data kind and grounded_in on
    a tool kind.
    """
    body = load(SKILL).body
    assert "seed_pointer" in body
    assert "grounded_in" in body
    assert "capability_id" in body
    # Both families named, so the reader can tell which rule applies to which.
    for kind in DATA_KINDS:
        assert kind in body, kind
    for kind in TRAJECTORY_KINDS:
        assert kind in body, kind


def test_it_states_that_an_exclusion_must_resolve_to_nothing():
    """The inverted check. A skill that grounds answer_excludes the way it
    grounds answer_contains produces an assertion the reachability gate rejects
    with "the seed does contain what the assertion claims it lacks".

    **Strengthened: the whole-body version was vacuous in both clauses.**
    `"answer_excludes" in body` holds from section 2's assertion-kind list and
    from the kind-family rules, and `"resolve" in body.lower()` holds from the
    positive grounding rule one paragraph earlier -- so deleting the entire
    Method inversion paragraph *and* rewriting Invariant 5 left all eleven tests
    in this file green, with the only statement of the inversion gone.

    Checked in the two places that own it, because they are different
    obligations: the Method paragraph tells the author what to ground the
    exclusion *in*, and the invariant is the checkable claim the author verifies
    before reporting done. A document with one and not the other is a document
    where the rule is either unexplained or unchecked, so both are asserted, and
    each is a co-occurrence rather than a mention.
    """
    owning = [
        para
        for para in paragraphs(method_body())
        if "answer_excludes" in para and "nothing" in para.lower()
    ]
    assert owning, (
        "no Method paragraph states that an answer_excludes pointer must resolve to nothing"
    )
    assert any("resolve" in para.lower() for para in owning), (
        "that paragraph must say the *pointer* is what resolves to nothing -- the rule is "
        "about the pointer, never about the excluded string"
    )
    invariants = [
        para
        for para in paragraphs(section_body(load(SKILL), SECTIONS[3]))
        if "answer_excludes" in para and "resolve" in para.lower() and "nothing" in para.lower()
    ]
    assert invariants, (
        "the Invariants section states no checkable form of the exclusion rule, so nothing "
        "obliges the author to verify it before reporting done"
    )


def test_it_requires_an_absence_scenario_to_carry_a_non_exclusion_assertion():
    """The invariant the toy world's smoke run produced.

    verify.score_assertions scores an exclusion satisfied by absence as a point,
    so a task made only of exclusions is substantially passable by an agent that
    answers nothing -- removing the weak-baseline signal exactly where the
    absence-shaped class of test lives. The skill must say so.

    **Strengthened from the plan's version under a Task 11 ruling.** The
    original's `"refusal" in body.lower()` was satisfied by the mandatory
    `## 5. Refusal conditions` heading itself -- `SECTIONS` requires that
    heading and `load` sets `body` to the whole file, so it held for every
    conforming skill in this build, permanently and regardless of content.
    Its other two clauses were whole-body too, and this skill names both kinds
    in its grounding rules, so all three passed without the absence rule
    existing anywhere.

    Checked as a co-occurrence in one Method paragraph, because the property
    is a pairing: the kind that is free to a do-nothing agent and the kind
    that has to accompany it are only actionable stated together.
    """
    owning = [
        para
        for para in paragraphs(method_body())
        if "answer_excludes" in para and "tool_called" in para
    ]
    assert owning, (
        "no single Method paragraph pairs answer_excludes with the tool_called that has to "
        "accompany it in an absence-shaped oracle"
    )
    assert any("refusal" in para.lower() or "answers nothing" in para.lower() for para in owning), (
        "that paragraph must say what the pairing is for: an agent that refuses collects the "
        "exclusion for free"
    )


def test_it_states_the_six_method_steps_in_order():
    """Section 6: "order of operations is the method". The distractor step
    before the seed step, and the answer derived *after* the seed exists -- a
    skill that seeds first and derives the answer later has no reachability
    guarantee, and one that writes the answer first has a label that may be
    true of nothing.

    Checked as an ordering of the step markers rather than of prose, so it is a
    structural assertion and not a substring search.

    **Scoped to the Method section under a Task 11 ruling.** Against the whole
    body, `"1."`, `"2."` and `"3."` resolved to the mandatory section headings
    `## 1. Inputs`, `## 2. Output` and `## 3. Method` -- so only 4 -> 5 -> 6
    was ever constrained, and the two orderings this docstring names first
    were not: Method steps 1-3 could be permuted freely, distractors-after-seed
    included. Slicing the section first makes all six markers the steps
    themselves.
    """
    method = method_body()
    markers = ["1.", "2.", "3.", "4.", "5.", "6."]
    positions = [method.find(marker) for marker in markers]
    assert all(p >= 0 for p in positions), "the six numbered steps must be present"
    assert positions == sorted(positions), "the numbered steps must appear in order"
    # Named separately, because these two are the orderings with consequences
    # and a bare sorted() failure would not say which one broke.
    assert positions[1] < positions[2], (
        "the distractor step must come before the seed step; a seed written first has whatever "
        "near-misses happen to fall out of it"
    )
    assert positions[2] < positions[3], (
        "the answer must be derived after the seed exists; written first, it is a label that "
        "may be true of nothing"
    )


def test_it_names_the_distractor_step_as_the_difficulty_lever():
    """Section 6 step 2 is explicit that the distractor set, not hop_depth, is
    what sets difficulty. A skill that treats hop_depth as the lever produces
    deep-but-trivial tasks.

    **Strengthened from the plan's version under a Task 11 ruling.** The
    original's two whole-body clauses were satisfied by the frontmatter
    description (which mentions distractors) and by section 1's list of the
    scenario fields this stage reads (which includes `hop_depth`). Method
    step 2 could have been deleted outright and it would still have passed.

    Checked as a co-occurrence in one Method paragraph, because the claim is a
    comparison between the two: naming them in separate places says nothing
    about which one is the lever.
    """
    contrasting = [
        para for para in paragraphs(method_body()) if "hop_depth" in para and "distractor" in para
    ]
    assert contrasting, (
        "no single Method paragraph contrasts the distractor set with hop_depth; the skill has "
        "to say which of the two actually sets difficulty"
    )


def test_it_requires_the_discriminating_fact_to_be_copied_verbatim():
    body = load(SKILL).body
    assert "discriminating_fact" in body
    assert "verbatim" in body.lower()


# --- llm_judge authoring (method step 5, Invariant 9) ------------------------
#
# Each check below is a co-occurrence in one paragraph of the section that owns
# the rule. Step 5's closed-vocabulary paragraph already names `llm_judge`, so a
# bare mention of the kind anywhere in Method proves nothing about *how* the
# skill tells an author to use it.


def judge_paragraphs() -> list[str]:
    """Method paragraphs that talk about the judge's criterion."""
    return [para for para in paragraphs(method_body()) if "criterion" in para.lower()]


def per_fact_table() -> list[list[str]]:
    """The fact-to-check table under "Check each fact once", one list of cells per data row.

    Scoped to the block right after that sentence's paragraph, so another table
    added elsewhere in Method cannot satisfy or break the checks below.
    """
    blocks = paragraphs(method_body())
    owner = [i for i, b in enumerate(blocks) if "check each fact once" in b.lower()]
    assert len(owner) == 1, "Method must carry exactly one 'Check each fact once' paragraph"
    following = blocks[owner[0] + 1] if owner[0] + 1 < len(blocks) else ""
    rows = [line.strip() for line in following.splitlines() if line.lstrip().startswith("|")]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[2:]]


def test_each_fact_is_checked_by_the_kind_the_table_assigns():
    """Round 3: each fact the answer must get right gets one check, the most
    reliable kind for it. The table is the rule an author applies fact by fact,
    so it must map every kind it uses -- and both fragile shapes (several
    renderings, a trap a correct answer names) to the judge.
    """
    table = per_fact_table()
    assert table, "Method step 5 carries no table mapping each fact to its kind of check"
    kinds = {kind for _, check in table for kind in re.findall(r"`(\w+)`", check)}
    assert {"value_equals", "answer_contains", "answer_excludes", "llm_judge", "tool_called"} <= (
        kinds
    ), f"the per-fact table names only {sorted(kinds)}"
    judged = [fact.lower() for fact, check in table if check.startswith("`llm_judge`")]
    assert any("rendering" in fact for fact in judged), (
        "no table row sends a fact with several natural renderings to the judge"
    )
    assert any("trap" in fact and "dismiss" in fact for fact in judged), (
        "no table row sends a trap a correct answer would name to dismiss it to the judge"
    )
    trap = [check for fact, check in table if "trap" in fact.lower() and "dismiss" in fact.lower()]
    assert any("never" in check and "`answer_excludes`" in check for check in trap), (
        "the trap row does not forbid an `answer_excludes` on the trap's value"
    )


def test_a_judge_replaces_the_fragile_text_check_on_its_fact():
    """A judge added *beside* a fragile text check leaves the check failing the
    correct answer it was meant to rescue (round 3, measured). The rule pinned:
    one paragraph says the judge replaces the text check on that fact, and that
    no fact is checked twice.
    """
    owning = [
        " ".join(para.lower().split())
        for para in paragraphs(method_body())
        if "judge" in para.lower()
    ]
    assert any(
        "fragile" in p
        and re.search(r"\breplaces?\b.{0,80}text check", p)
        and re.search(r"no fact is checked (twice|more than once)", p)
        for p in owning
    ), (
        "no Method paragraph says a judge replaces the fragile text check on its fact and "
        "that no fact is checked twice"
    )
    assert not any("never instead of" in p for p in owning), (
        "Method still carries the round-1 'beside, never instead of' rule"
    )


def test_the_number_of_judges_follows_the_fragile_facts():
    """One judge per fragile fact: none for a clean id answer, several when
    several facts are fragile. Measured before round 3: 0 or 1 judge per test,
    because the prose said to add *one*."""
    owning = [
        " ".join(para.lower().split())
        for para in paragraphs(method_body())
        if "fragile" in para.lower()
    ]
    assert any(
        re.search(r"number of judges.{0,40}number of fragile facts", p)
        and re.search(r"\b(none|zero)\b", p)
        and "several" in p
        for p in owning
    ), (
        "no Method paragraph says the number of judges is the number of fragile facts -- "
        "none for a clean answer, several when several facts are fragile"
    )


def test_it_requires_a_self_contained_criterion_built_from_the_distractors():
    """The judge sees the question, the target, the criterion and the answer --
    not the seed. A criterion that leans on the seed is undecidable at run
    time, and one that does not name step 2's traps rules nothing out.
    """
    owning = [
        para
        for para in judge_paragraphs()
        if "self-contained" in para.lower() and "distractor" in para.lower()
    ]
    assert owning, (
        "no Method paragraph says the criterion must be self-contained and built from the "
        "step-2 distractors"
    )
    rules_out = ("rule it out", "rule them out")
    assert any(any(p in para.lower() for p in rules_out) for para in owning), (
        "that paragraph must say mentioning a trap in order to rule it out is fine -- the case "
        "text matching gets wrong, and the reason the assertion exists"
    )


def test_the_worked_criterion_earns_its_judge_through_the_dismissal_case():
    """The example is what an author copies, so it has to show the case the
    judge exists for. One that opens with an id the same step says
    `value_equals` handles teaches the author to judge what the matcher already
    checks. The rule pinned: the paragraph that carries the example says why a
    text check gets it wrong -- an `answer_excludes` on the trap fails the
    correct answer that names the trap to dismiss it.
    """
    owning = [
        para
        for para in judge_paragraphs()
        if "self-contained" in para.lower() or "build it from" in para.lower()
    ]
    assert owning, "no Method paragraph carries the worked criterion"
    assert any("`answer_excludes`" in para and "`value_equals`" in para for para in owning), (
        "the worked-criterion paragraph never says which part `value_equals` already covers "
        "and why an `answer_excludes` on the trap would mark the correct answer wrong"
    )


def test_it_requires_the_reference_answer_to_satisfy_the_criterion():
    """A criterion the reference answer fails fails every correct agent the same
    way; rb-challenge would reject it after the fan-out had been paid for.
    """
    owning = [
        para
        for para in judge_paragraphs()
        if "answer_reference" in para and "satisf" in para.lower()
    ]
    assert owning, "no Method paragraph requires answer_reference to satisfy the criterion"


def test_it_states_the_judge_grounding_rule():
    """check-refs accepts a judge pointer that resolves, or one past a list's
    last record, or a missing field of an existing record -- and compares
    nothing about the criterion. The skill must state that rule where the
    criterion is discussed, not leave the author to infer it from the
    answer_excludes paragraph.
    """
    owning = [
        para
        for para in judge_paragraphs()
        if "seed_pointer" in para and "one past" in para.lower() and "check-refs" in para
    ]
    assert owning, "no Method paragraph about the criterion states how its seed_pointer is grounded"


def test_it_forbids_a_scenario_of_judge_assertions_alone():
    """The checkable form, in Invariants, so the author verifies it before
    reporting done: never judge-only, and the floor is a deterministic
    assertion -- the tool call or an exact value -- now that a judge may replace
    a text check rather than sit beside one."""
    owning = [
        " ".join(para.split())
        for para in paragraphs(section_body(load(SKILL), SECTIONS[3]))
        if "llm_judge" in para and "alone" in para.lower()
    ]
    assert owning, "the Invariants section never says a scenario is not llm_judge assertions alone"
    assert any(
        "deterministic" in p and "`tool_called`" in p and "`value_equals`" in p for p in owning
    ), (
        "that Invariant does not name the deterministic floor (the `tool_called`, or an "
        "exact value) a scenario keeps beside its judges"
    )


def test_it_requires_a_target_on_a_judge_assertion():
    """The schema requires `target` on an llm_judge and the judge is shown it,
    while Section 2 calls `target` an optional reader's label for every other
    kind. A model that follows only the general rule omits it and fails
    validation, or writes it as decoration rather than as judge input. So the
    exception has to be stated where the assertion shape is (Output), and the
    judge-kind grounding bullet in Method has to list it as well.
    """
    output = [
        para
        for para in paragraphs(section_body(load(SKILL), SECTIONS[1]))
        if "llm_judge" in para and "`target`" in para and "required" in para.lower()
    ]
    assert output, (
        "no Output paragraph says `target` is required on an llm_judge, so the section's "
        "'target is optional' rule reads as covering it"
    )
    bullet = [
        para
        for para in paragraphs(method_body())
        if "judge kind" in para.lower() and "`target`" in para
    ]
    assert bullet, "the Method judge-kind grounding bullet does not list `target`"


# --- criterion correctness and minimality (round 2) --------------------------
#
# Measured on a real run: the judge follows a criterion literally, so a wrong
# policy number is rewarded and every clause the question did not ask for fails
# a terse correct answer. Each rule below is a co-occurrence in one Method
# paragraph that talks about the criterion.


def test_a_rule_derived_number_carries_its_derivation_in_the_rationale():
    """A fee or allowance is not in any record: it is a world-model rule applied
    to seed values, which is where an oracle goes wrong unseen. The derivation
    has to be written where rb-challenge can read it -- an assertion's
    `rationale`, since `discriminating_fact` is copied verbatim (Invariant 1)
    -- and one result has to feed the values, the reference and the criterion.
    """
    owning = [
        para
        for para in judge_paragraphs()
        if "`rationale`" in para
        and "arithmetic" in para.lower()
        and "rule" in para.lower()
        and "answer_reference" in para
    ]
    assert owning, (
        "no Method paragraph says a rule-derived number's derivation (rule, seed values, "
        "arithmetic) goes in the `rationale` and feeds answer_reference and the criterion"
    )
    assert any("discriminating_fact" in para for para in owning), (
        "that paragraph must say `discriminating_fact` stays verbatim, or the derivation is "
        "written into the one field Invariant 1 forbids editing"
    )


def test_a_criterion_asks_only_what_the_question_asks():
    """Three over-asks measured to fail correct terse answers: restating what
    the user supplied, an id the user did not ask for, and one justification
    where the rule offers several. All three named, with the "why" sent to the
    `rationale` instead.
    """
    owning = [
        para
        for para in judge_paragraphs()
        if "supplied" in para.lower()
        and "did not ask" in para.lower()
        and "justification" in para.lower()
        and "`rationale`" in para
    ]
    assert owning, (
        "no Method paragraph forbids a criterion from requiring a user-supplied detail, an "
        "unasked id or value, or a single justification among several, with the why moved "
        "to the `rationale`"
    )


def test_a_criterion_is_checked_against_the_shortest_acceptable_answer():
    """`answer_reference` restates everything, so it satisfies an over-asking
    criterion as easily as a minimal one: passing it is necessary, not enough.
    The paragraph must name the shortest acceptable answer and say why the
    reference does not suffice.
    """
    owning = [
        para
        for para in judge_paragraphs()
        if "shortest" in para.lower()
        and "answer_reference" in para
        and "not enough" in para.lower()
    ]
    assert owning, (
        "no Method paragraph checks the criterion against the shortest answer a user would "
        "accept and says answer_reference passing is not enough"
    )


def test_each_trap_is_named_by_a_value_the_answer_can_show():
    """An exclusion the answer text cannot distinguish ("the other user's
    certificate" when both carry the same id) is undecidable to a judge that
    sees only the text. One decisive claim, and each trap named by value.
    """
    owning = [
        para
        for para in judge_paragraphs()
        if "trap" in para.lower()
        and "distinguish" in para.lower()
        and re.search(r"\bone decisive claim\b", para.lower())
    ]
    assert owning, (
        "no Method paragraph asks for one decisive claim with each trap named by a value the "
        "answer text can distinguish"
    )


def test_an_invariant_requires_the_derivation_and_the_minimal_answer():
    """The checkable form, in Invariants, so the author verifies both before
    reporting done."""
    owning = [
        para
        for para in paragraphs(section_body(load(SKILL), SECTIONS[3]))
        if "derivation" in para.lower() and "shortest" in para.lower() and "llm_judge" in para
    ]
    assert owning, (
        "no Invariant requires a rule-derived number's derivation in the rationale and an "
        "llm_judge's shortest acceptable answer"
    )


def test_a_re_seed_for_a_judge_check_or_a_missing_derivation_is_repaired_in_expected():
    """Two re-seed causes are defects in expected.json, not in the world: a criterion
    that failed a judge check, and a rule-made number with no stated derivation. The
    Inputs section's re-seed notice must name both and send their repair to
    expected.json -- the criterion reworded, the derivation written -- since its
    default instruction is to change the world."""
    inputs = section_body(load(SKILL), SECTIONS[0])
    flat = [" ".join(block.split()) for block in paragraphs(inputs)]
    assert any(
        "`judge_checks`" in b
        and "derivation" in b
        and "`expected.json`" in b
        and "not in the world" in b
        and "reword" in b
        for b in flat
    ), (
        "the re-seed notice never says a failed judge check or a missing derivation is "
        "repaired in expected.json (reword the criterion, write the derivation), not the world"
    )


def test_a_re_seed_for_an_unchecked_fact_is_repaired_in_expected():
    """rb-challenge also re-seeds a value or call the question asks for that no
    assertion checks. Without this in the notice, that re-seed falls through to
    "act by changing the world", the wrong repair."""
    inputs = section_body(load(SKILL), SECTIONS[0])
    flat = [" ".join(block.split()) for block in paragraphs(inputs)]
    assert any("by no assertion" in b for b in flat), (
        "the re-seed notice does not list a fact no assertion checks among rb-challenge's causes"
    )
    assert any(
        re.search(r"unchecked fact by adding (the|an?) (check|assertion)", b)
        and "`expected.json`" in b
        and "not in the world" in b
        for b in flat
    ), "the re-seed notice never repairs an unchecked fact in expected.json by adding the check"


def test_a_re_seed_for_a_fragile_text_check_is_repaired_in_expected():
    """rb-challenge re-seeds a text check on a fragile fact, naming the fact and
    the kind that should check it. That is an expected.json defect too: the
    repair swaps the check, and changing the world to fit it is wrong."""
    inputs = section_body(load(SKILL), SECTIONS[0])
    flat = [" ".join(block.split()) for block in paragraphs(inputs)]
    assert any(
        "fragile" in b and "`expected.json`" in b and "not in the world" in b and "kind" in b
        for b in flat
    ), (
        "the re-seed notice never says a text check on a fragile fact is repaired in "
        "expected.json by checking that fact with the kind the notes name"
    )


def test_the_shortest_answer_is_made_by_stripping_and_the_criterion_cut_to_it():
    """The rationale's shortest answer is only a check if it is actually minimal.
    Round 2 shipped a criterion requiring a reason the question did not ask for and
    one requiring an identifier the user never asked for. The Method must say how
    the answer is stripped -- reasons unless asked why, unneeded identifiers,
    restated inputs -- and that each clause the stripped answer fails is dropped or
    loosened."""
    owning = [
        " ".join(para.lower().split())
        for para in judge_paragraphs()
        if re.search(r"\b(strip|remov)", para.lower())
    ]
    assert any(
        re.search(r"(reason|justification).{0,200}\bwhy\b", p)
        and re.search(r"\b(identifier|ids?)\b.{0,200}\bneed", p)
        and re.search(r"\b(supplied|already gave|already said|restat)", p)
        and "clause" in p
        and re.search(r"\b(drop|loosen|remove)", p)
        for p in owning
    ), (
        "no Method paragraph strips the shortest answer (reasons unless asked why, unneeded "
        "identifiers, restated inputs) and drops or loosens each clause it fails"
    )


def test_the_clean_floor_is_defined_and_a_record_in_words_is_the_fragile_one():
    """Review: "clean" and "a card or record" were undefined, so an exact record id
    could read as fragile. The table row limits it to a reference in words, and the
    Method defines clean as one canonical rendering, never money/date/status."""
    judged = [fact.lower() for fact, check in per_fact_table() if check.startswith("`llm_judge`")]
    assert any(
        re.search(r"referred to in words.{0,120}rather than by its exact id", f) for f in judged
    ), "the renderings row does not limit a card or record to one referred to in words"
    flat = [" ".join(p.lower().split()) for p in paragraphs(method_body())]
    assert any(
        re.search(r"clean when.{0,80}one canonical rendering.{0,80}verbatim", p)
        and re.search(r"never money, a date or a status word", p)
        for p in flat
    ), "Method never defines a clean check (one canonical rendering; never money/date/status)"


def test_a_clean_value_equals_may_stay_beside_a_judge_as_the_floor():
    """The one allowed overlap: a clean `value_equals` on the judged fact's exact
    decisive value never fails a correct answer, so it may stay as the
    deterministic floor; a fragile text check on the judge's fact may not.
    Stated in Method and in Invariant 9, the two places an author reads it."""
    for heading in (SECTIONS[2], SECTIONS[3]):
        flat = [" ".join(p.lower().split()) for p in paragraphs(section_body(load(SKILL), heading))]
        assert any(
            re.search(r"clean `value_equals`.{0,80}decisive value.{0,80}may stay", p)
            and "floor" in p
            and "fragile text check" in p
            for p in flat
        ), f"{heading} never allows a clean value_equals beside a judge as the floor"


# -- one judge per fact; the references that look clean and are not -----------
#
# Measured on the tau2 airline round 3 (2026-12-10): every instance got exactly
# one judge, four of them each held two asked facts, and correct answers still
# lost points to a `value_equals` on a payment-method id a correct answer calls
# "your gift card", on an id the user supplied, on airport codes a correct answer
# writes as city names, and to an `answer_excludes` on a value a correct answer
# named to rule it out.


def _flat_method() -> list[str]:
    return [" ".join(p.lower().split()) for p in paragraphs(method_body())]


def test_each_judge_checks_one_fact_and_two_asked_facts_are_two_judges():
    assert any(
        "each judge checks one fact" in p
        and re.search(r"two facts the question asks for.{0,200}\btwo judges\b", p)
        and "do not list several asked facts in one criterion" in p
        for p in _flat_method()
    ), (
        "no Method paragraph says each judge checks one fact, that a criterion naming two "
        "asked facts is two judges, and not to list several asked facts in one criterion"
    )


def test_a_reference_in_words_is_fragile_even_with_a_canonical_id():
    judged = [fact.lower() for fact, check in per_fact_table() if check.startswith("`llm_judge`")]
    assert any(
        "payment method" in f
        and "place" in f
        and re.search(r"even when the seed holds a canonical id", f)
        for f in judged
    ), (
        "the renderings row does not send a payment method or place a correct answer names "
        "in words to the judge even when the seed holds a canonical id"
    )
    assert any(
        re.search(r"payment method.{0,40}card.{0,40}place", p)
        and "fragile even when the seed gives it a canonical id" in p
        and "judge" in p
        for p in _flat_method()
    ), "no Method paragraph explains why a reference in words is a judge's fact despite its id"


def test_an_id_the_user_supplied_is_never_checked():
    rows = [(f.lower(), c) for f, c in per_fact_table()]
    assert any(
        "user supplied" in f and "no check" in c and "never a `value_equals`" in c for f, c in rows
    ), "the per-fact table has no row saying an id the user supplied gets no check"
    assert any(
        re.search(r"id or value the user supplied.{0,40}never checked", p) for p in _flat_method()
    ), "no Method paragraph says an id or value the user supplied is never checked"


def test_no_answer_excludes_on_a_value_a_correct_answer_could_name_to_rule_out():
    rows = [(f.lower(), c) for f, c in per_fact_table()]
    assert any(
        c.startswith("`answer_excludes`") and "not even to rule it out" in f for f, c in rows
    ), "the fabrication row does not exclude a value a correct answer would name to rule out"
    assert any(
        re.search(r"never write an `answer_excludes` on a value a correct answer could name", p)
        and "rule it out" in p
        and "exclusion clause" in p
        for p in _flat_method()
    ), (
        "no Method paragraph forbids an answer_excludes on a value a correct answer could "
        "name to rule it out, sending it to a judge's exclusion clause"
    )


def test_invariant_nine_holds_each_judge_to_one_fact():
    flat = [" ".join(p.lower().split()) for p in paragraphs(section_body(load(SKILL), SECTIONS[3]))]
    assert any(
        re.search(r"`llm_judge` checks (one|a single) (\w+ )?fact", p) and "deterministic" in p
        for p in flat
    ), "Invariant 9 does not hold each llm_judge to one fact"


def test_a_re_seed_for_a_two_fact_judge_is_repaired_by_splitting_it():
    flat = [" ".join(b.split()) for b in paragraphs(section_body(load(SKILL), SECTIONS[0]))]
    assert any(
        re.search(r"judge that holds several asked facts by splitting it", b)
        and "one judge per fact" in b
        and "`expected.json`" in b
        for b in flat
    ), "the re-seed notice never repairs a two-fact judge in expected.json by splitting it"
    assert any(
        re.search(r"id the user supplied by deleting it", b) and "`expected.json`" in b
        for b in flat
    ), "the re-seed notice never repairs a check on a user-supplied id by deleting it"


def test_the_clean_row_and_definition_exclude_a_reference_named_in_words():
    """Row 1 and the clean definition must agree with rb-challenge: an id is clean
    only if no correct answer names it in words instead."""
    rows = [(f.lower(), c) for f, c in per_fact_table()]
    assert any(
        c == "`value_equals`" and "no correct answer names in words" in f for f, c in rows
    ), "table row 1 does not exclude an id a correct answer names in words"
    assert any(
        re.search(r"clean when.{0,120}no correct answer names it in words", p)
        and "payment method, card or place" in p
        for p in _flat_method()
    ), "the clean definition does not exclude a payment method, card or place"
