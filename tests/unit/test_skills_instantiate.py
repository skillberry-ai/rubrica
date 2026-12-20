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


def test_it_keeps_answer_contains_to_literals_a_correct_answer_cannot_reword():
    """Exact-substring answer checks fail correct paraphrases (prompt half;
    an LLM-judged kind is a separate design question). `answer_contains` is a case-insensitive
    substring check (`suite/verify.py`), so an assertion on a descriptive
    phrase fails a correct answer that words the same fact differently -- the
    test then marks a right answer wrong. The rule has to say both halves in
    one place: what the kind is for (a literal the answer must carry verbatim)
    and what it is not for (a phrase that could be reworded).

    Scoped to one Method paragraph that names the kind, because the kind is
    named across the section and the words "verbatim" and "phrase" each turn
    up elsewhere in the file. Measured both ways in a /tmp copy under
    RUBRICA_SKILLS_DIR: red with the rule's paragraph deleted, green with it
    reworded to "answer_contains is for exact tokens only ... a description a
    right answer might put in other words".
    """
    literal = ("verbatim", "literal", "exact")
    reworded = ("phrase", "description", "descriptive", "other words", "reword", "paraphrase")
    ruled = [
        para
        for para in paragraphs(method_body())
        if "`answer_contains`" in para
        and any(word in para.lower() for word in literal)
        and any(word in para.lower() for word in reworded)
        and ("never" in para.lower() or "only" in para.lower())
    ]
    assert ruled, (
        "no Method paragraph limits `answer_contains` to a literal a correct answer must carry "
        "verbatim and rules out a descriptive phrase a correct answer could reword"
    )


# --- the re-seed rebuild ------------------------------------------------------
#
# Since the dispatcher moves a re-seeded member's earlier seed, oracle and
# rationale aside before it dispatches (and denies the member that folder), the
# member meets an empty slot. The skill used to tell it to find and remove
# something in that seed and overwrite the files "in place" -- instructions
# about a file it can no longer see. The owner's ruling: rebuild from what the
# contract reads plus the verdict text in the prompt. All three tests scope to
# Method, the section that now owns the re-seed's how-to.


def reseed_paragraphs() -> list[str]:
    """Method paragraphs that talk about a re-seed or its verdict text."""
    return [
        para
        for para in paragraphs(method_body())
        if "re-seed" in para.lower() or "verdict" in para.lower()
    ]


def test_a_reseed_rebuilds_from_the_world_model_scenario_and_verdict():
    """The rebuild instruction: one Method paragraph names a re-seed, says the
    instance is built fresh, and names all three sources it is built from.

    Measured both ways in a /tmp copy under RUBRICA_SKILLS_DIR: red with the
    "Re-seeding." paragraph deleted; green with it reworded to "When you are
    dispatched to re-seed, start over: make a brand-new seed and oracle out of
    your scenario and the world model, together with the verdict text quoted
    into the prompt, going through all six steps again".
    """
    fresh = ("fresh", "rebuild", "new seed", "brand-new", "from scratch", "start over")
    owning = [
        para
        for para in reseed_paragraphs()
        if "re-seed" in para.lower()
        and any(word in para.lower() for word in fresh)
        and "world model" in para.lower()
        and "scenario" in para.lower()
        and "verdict" in para.lower()
    ]
    assert owning, (
        "no Method paragraph tells a re-seeded member to build a fresh instance from the "
        "world model, its scenario and the verdict text in its prompt"
    )


def test_a_reseed_makes_each_alternative_answer_plainly_wrong():
    """The rule that turns an alternative answer into a distractor rather than
    a second correct answer, stated in the paragraph that handles alternatives.

    Measured both ways in a /tmp copy under RUBRICA_SKILLS_DIR: red with the
    "Change the world, not the question." paragraph deleted; green with it
    reworded to "Build the new world so every alternative the verdict lists is
    clearly incorrect in it: a distractor, never a second right answer".
    """
    owning = [
        para
        for para in paragraphs(method_body())
        if "alternative" in para.lower()
        and ("wrong" in para.lower() or "incorrect" in para.lower())
        and "distractor" in para.lower()
        and ("each" in para.lower() or "every" in para.lower())
    ]
    assert owning, (
        "no Method paragraph says each alternative answer the verdict names must be plainly "
        "wrong in the new seed -- a distractor, not a second correct answer"
    )


def test_a_reseed_is_not_told_to_edit_a_seed_it_cannot_see():
    """The old wording assumed the earlier seed was on disk. It is not, so no
    instruction may tell the member to edit it, remove something from it, or
    overwrite it in place -- and the skill must not point at the folder the
    dispatcher keeps it in, which is denied to the stage anyway.
    """
    skill = load(SKILL)
    scoped = (method_body() + "\n" + section_body(skill, SECTIONS[0])).lower()
    stale = ("in place", "remove that", "the seed you are replacing", "version control")
    found = [phrase for phrase in stale if phrase in scoped]
    assert not found, f"the re-seed prose still assumes the earlier seed is readable: {found}"
    assert "superseded" not in skill.body.lower(), (
        "the skill must not reference the dispatcher's superseded/ folder"
    )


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
    """Each fact the answer must get right gets one check, the most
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
    correct answer it was meant to rescue (measured on a tau2 airline run,
    2026-12-10). The rule pinned:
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
    several facts are fragile. Measured before this rule (tau2 airline, 2026-12-08):
    0 or 1 judge per test,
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
    way, so the reference must satisfy it, and the fix is to reword the criterion,
    never the reference, which was read out of the seed.

    Pinned to that rule's content. An earlier version accepted any judge paragraph
    naming `answer_reference` and "satisf", and stayed green with the rule
    deleted. Measured: red with the paragraph deleted; green under four
    rewordings ("must satisfy it" -> "has to meet it" / "has to satisfy it" /
    "is held to it and must pass"; "Reword the criterion, never the reference
    answer" -> "Change the criterion, not the reference answer").
    """
    owning = [
        para
        for para in judge_paragraphs()
        if "`answer_reference`" in para
        and re.search(r"(satisf|meet|pass)", para.lower())
        and re.search(r"(reword|change) the criterion, (never|not) the reference", para.lower())
    ]
    assert owning, (
        "no Method paragraph requires answer_reference to satisfy the criterion and "
        "says to reword the criterion, never the reference"
    )


def test_it_states_the_judge_grounding_rule():
    """check-refs accepts a judge pointer that resolves, or one past a list's
    last record -- for a value a record lacks the pointer is the record itself --
    and compares nothing about the criterion. The skill must state that rule where the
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


# --- criterion correctness and minimality (tau2 airline, 2026-12-08) ---------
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
    default instruction is to change the world. On main a re-seed builds a fresh
    instance (Method's *Re-seeding*), so the rule lives there."""
    flat = [" ".join(block.split()) for block in reseed_paragraphs()]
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
    assert any("by no assertion" in " ".join(b.split()) for b in paragraphs(inputs)), (
        "the re-seed notice does not list a fact no assertion checks among rb-challenge's causes"
    )
    flat = [" ".join(block.split()) for block in reseed_paragraphs()]
    assert any(
        re.search(r"unchecked fact gets (the|an?) (check|assertion)", b)
        and "`expected.json`" in b
        and "not in the world" in b
        for b in flat
    ), "the re-seed section never fixes an unchecked fact in expected.json by adding the check"


def test_a_re_seed_for_a_fragile_text_check_is_repaired_in_expected():
    """rb-challenge re-seeds a text check on a fragile fact, naming the fact and
    the kind that should check it. That is an expected.json defect too: the
    repair swaps the check, and changing the world to fit it is wrong."""
    flat = [" ".join(block.split()) for block in reseed_paragraphs()]
    assert any(
        "fragile" in b and "`expected.json`" in b and "not in the world" in b and "kind" in b
        for b in flat
    ), (
        "the re-seed notice never says a text check on a fragile fact is repaired in "
        "expected.json by checking that fact with the kind the notes name"
    )


def test_the_shortest_answer_is_made_by_stripping_and_the_criterion_cut_to_it():
    """The rationale's shortest answer is only a check if it is actually minimal.
    A tau2 airline run (2026-12-08) shipped a criterion requiring a reason the question
    did not ask for and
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
    """ "Clean" and "a card or record" were once undefined, so an exact record id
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
# Measured on a tau2 airline run (2026-12-10): every instance got exactly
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
    flat = [" ".join(b.split()) for b in reseed_paragraphs()]
    assert any(
        re.search(r"judge that held several asked facts is split", b)
        and "one judge per fact" in b
        and "`expected.json`" in b
        for b in flat
    ), "the re-seed section never fixes a two-fact judge in expected.json by splitting it"
    assert any(
        re.search(r"id the user supplied gets no check", b) and "`expected.json`" in b for b in flat
    ), "the re-seed section never drops the check on a user-supplied id"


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


# -- the judging opt-in: both modes -----------------------------------------------
def _flat_paragraphs(heading: str) -> list[str]:
    return [" ".join(p.split()) for p in paragraphs(section_body(load(SKILL), heading))]


def test_inputs_say_the_world_model_decides_whether_a_judge_may_be_written():
    """The setting arrives only through the world model's `judging` block, and off is
    the default; a member that guessed it from the facts would write judges nobody
    asked for."""
    assert any(
        "`judging`" in p
        and "`llm_judge`" in p
        and re.search(r"\bdefault\b", p)
        and re.search(r"judging off.{0,80}\bno\b.{0,20}`llm_judge`", p)
        for p in _flat_paragraphs(SECTIONS[0])
    ), "Inputs does not say the world model's `judging` block decides, off by default"


def test_output_copies_the_judging_block_into_expected_verbatim():
    assert any(
        "`judging`" in p and "verbatim" in p and "`rb-challenge`" in p
        for p in _flat_paragraphs(SECTIONS[1])
    ), "Output does not tell the author to copy `judging` into expected.json verbatim"


def test_the_per_fact_table_is_a_judging_on_rule():
    """With judging off, rb-instantiate writes tests as before the judge existed,
    so the per-fact table introduces itself as a judging-on rule, and its judge
    rows name only the judge. Measured: red with "With judging on," removed from
    the paragraph that introduces the table; green with it reworded to "When
    judging is on,"."""
    intro = [p for p in _flat_paragraphs(METHOD) if "check each fact once" in p.lower()]
    assert len(intro) == 1, intro
    assert re.search(r"(with|when) judging (is )?on", intro[0].lower()), intro[0]
    judged = [check for _, check in per_fact_table() if check.startswith("`llm_judge`")]
    assert len(judged) == 2, judged
    assert not any("judging off" in check for check in judged), judged


def test_judging_off_writes_tests_as_before_the_judge_existed():
    """With judging off, the per-fact rules once changed the
    tests written, and an asked absence -- which no text check can state -- was
    re-seeded twice and rejected. With judging off the per-fact part does not
    apply, no `llm_judge` is written, and Invariant 7 governs an absence.
    Measured: red with the judging-off paragraph deleted; green with "as it was
    before the judge existed" reworded to "as it was written before judges"."""
    owner = [
        p
        for p in _flat_paragraphs(METHOD)
        if "judging off" in p.lower() and "no `llm_judge`" in p.lower()
    ]
    assert owner, "Method has no judging-off paragraph"
    p = owner[0]
    assert re.search(r"before (the judge existed|judges)", p), p
    assert "invariant 7" in p.lower() and re.search(r"`tool_called` alone", p), p
    assert "`rb-challenge` does not re-seed" in p, p


def test_judging_off_no_longer_demands_a_text_check_on_every_asked_fact():
    """The old judging-off rule -- never leave an asked fact to the `tool_called` --
    is what made an asked absence unwritable. Measured: red with the old sentence
    restored to the judging-off paragraph."""
    flat = _flat_paragraphs(METHOD)
    assert not any(
        re.search(r"never leave an asked fact to the `tool_called`", p.lower()) for p in flat
    )


def test_invariant_nine_forbids_any_judge_with_judging_off():
    assert any(
        "judging off" in p and "no assertion is an `llm_judge`" in p
        for p in _flat_paragraphs(SECTIONS[3])
    ), "Invariant 9 does not forbid an llm_judge with judging off"


# -- Phase B: an action's criterion, a contradicted number, and re-seed repairs ----
#
# Measured on 112 real answers (tau2 airline) and a tau2 retail run (2026-12-10):
# a criterion naming only the value passed a reply that quoted it and then asked
# "shall I proceed?"; a wrong fee in a scenario's fact recurred; a re-seed deleted
# an over-asking judge and left the asked fact unchecked; and a re-seed loosened a
# criterion until it accepted a reason the user never gave.


def _flat_section(heading: str) -> list[str]:
    return [" ".join(p.lower().split()) for p in paragraphs(section_body(load(SKILL), heading))]


def _action_paragraph() -> str:
    owning = [p for p in _flat_method() if "completed outcome" in p and "criterion" in p]
    assert len(owning) == 1, "Method must carry exactly one completed-outcome paragraph"
    return owning[0]


def test_an_action_s_criterion_states_the_completed_outcome():
    p = _action_paragraph()
    for excluded in ("offering", "confirm", "would happen"):
        assert excluded in p, f"the completed-outcome rule does not exclude {excluded!r}"
    assert re.search(r"value alone|only the value|names only", p), (
        "the completed-outcome rule never says a criterion on the value alone is the defect"
    )


def test_the_completed_outcome_rule_is_scoped_to_an_oracle_that_does_the_action():
    """Keyed on "the user asks for an action", the rule wrote "has been
    cancelled" for a scenario whose correct reply declines (retail b01-02). It must key
    on the oracle, and when the oracle does not act, the refusal, question or
    confirmation request is the correct answer and the trap is claiming it done."""
    p = _action_paragraph()
    assert re.search(r"when the oracle carries (it|the action) out", p), (
        "the completed-outcome rule is not scoped to an oracle that carries the action out"
    )
    assert re.search(r"when the oracle does not carry (it|the action) out", p), (
        "the completed-outcome rule has no branch for an oracle that does not act"
    )
    for shape in ("refuses", "clarifying question", "confirm"):
        assert shape in p, f"the not-done branch does not name {shape!r}"
    assert "is the correct answer" in p and re.search(r"claims? (the action|it) (was )?done", p), (
        "the not-done branch does not make the reply correct and the done-claim the trap"
    )


def test_with_judging_off_the_tool_called_checks_the_action_and_not_its_value():
    """The action's tool call shows it happened; a result value the question
    asks for still needs its own check, or it is the asked fact left to the
    `tool_called` alone that Method forbids."""
    p = _action_paragraph()
    assert "judging off" in p and "`tool_called`" in p and "`tool_not_called`" in p
    assert re.search(r"result value the question asks for still gets its own", p), (
        "the judging-off sentence lets the tool_called stand in for an asked result value"
    )


def test_a_recorded_confirmation_rule_makes_the_oracle_a_confirmation_request():
    """Under a rule that writes need explicit confirmation, a single-turn
    instruction with no go-ahead is correctly answered by asking first, with no write."""
    owning = [
        p
        for p in _flat_method()
        if "confirmation" in p and "world model" in p and "`tool_not_called`" in p
    ]
    assert len(owning) == 1, "no Method paragraph covers a recorded confirmation rule"
    p = owning[0]
    assert "go-ahead" in p and "write" in p and "criterion" in p
    assert re.search(r"states the proposed action", p), (
        "the confirmation request is not required to state the proposed action"
    )
    assert "`rationale`" in p and "records no such rule" in p and "nothing" in p, (
        "the confirmation paragraph does not quote the rule in the rationale, or does not "
        "say a world model without the rule changes nothing"
    )


def test_the_completion_wording_is_the_judge_prompt_s():
    """Class 2: the criterion paragraph and the judge's fixed prompt must say the same
    thing about tense, or a criterion and its grader read one answer two ways."""
    from rubrica.suite.verify import JUDGE_SYSTEM_PROMPT

    prompt = " ".join(JUDGE_SYSTEM_PROMPT.lower().split())
    p = _action_paragraph()
    for phrase in (
        "an action counts as done only if the answer states it as done",
        "as being done in this reply without waiting for the user",
        "an offer, a question, a condition, or a step that waits for the user's reply",
        "does not count",
    ):
        assert phrase in prompt, f"the judge prompt no longer says {phrase!r}"
        assert phrase in p, f"the criterion paragraph does not say {phrase!r}"


def test_a_derivation_that_contradicts_the_fact_refuses_the_scenario():
    """Class 4: Invariant 1 copies `discriminating_fact` verbatim, so a wrong number
    in it reaches the criterion unless the contradiction refuses the scenario."""
    for heading in (SECTIONS[2], SECTIONS[3]):
        assert any(
            "derivation" in p
            and "discriminating_fact" in p
            and re.search(r"\brefuse", p)
            and "answer_reference" in p
            and "criterion" in p
            and re.search(r"(never|no) (assertion|write)", p)
            for p in _flat_section(heading)
        ), (
            f"{heading} never says a derivation contradicting discriminating_fact refuses the "
            "scenario, with its number in no assertion, answer_reference or criterion"
        )
    assert any(
        "derivation" in p and "discriminating_fact" in p and "do not write" in p
        for p in _flat_section(SECTIONS[4])
    ), "no refusal condition covers a derivation that contradicts discriminating_fact"


def test_a_re_seed_rewrites_an_over_asking_judge_and_never_drops_the_check():
    """Class 5: deleting the judge is not the repair for an over-asking or two-fact
    criterion; every asked fact it held must still be checked."""
    assert any(
        "over-ask" in p
        and "two facts" in p
        and re.search(r"rewrite", p)
        and re.search(r"(never|do not) delete", p)
        and "every asked fact" in p
        for p in [" ".join(b.lower().split()) for b in reseed_paragraphs()]
    ), (
        "the re-seed notice never says an over-asking or two-fact judge is rewritten, and "
        "never deleted without a check on every asked fact it held"
    )


def test_a_re_seed_that_loosens_a_criterion_keeps_its_constraints():
    """Class 6: loosening may drop only what the question did not ask."""
    assert any(
        re.search(r"loosen", p)
        and "constraint" in p
        and "question" in p
        and re.search(r"(the question did not ask|not asked)", p)
        for p in [" ".join(b.lower().split()) for b in reseed_paragraphs()]
    ), (
        "the re-seed notice never says loosening a criterion keeps every constraint the "
        "rules or the question impose and drops only what the question did not ask"
    )


def test_a_confirmation_oracle_still_realises_the_discriminating_fact():
    """A fact phrased as the action's outcome and an oracle that asks to
    confirm it must not read as contradictory; Invariant 1 still copies it verbatim."""
    owning = [
        p
        for p in _flat_method()
        if "confirmation" in p and "world model" in p and "`tool_not_called`" in p
    ]
    assert len(owning) == 1
    assert re.search(r"`discriminating_fact`.{0,200}verbatim", owning[0]) and re.search(
        r"what would be done", owning[0]
    ), "the confirmation paragraph does not say the oracle still realises the fact verbatim"


def test_the_reference_answer_is_written_as_a_reply_not_a_narrative():
    """Measured on a tau2 airline run (b01-01, 2026-12-10): a reference written as "the
    agent tells the user ..."
    failed its own judge 3 of 3 times, because the judge reads it as no reply."""
    owning = [p for p in _flat_method() if "`answer_reference`" in p and "narrative" in p]
    assert len(owning) == 1, "no Method paragraph says to write the reference as a reply"
    p = owning[0]
    assert re.search(r"as the reply the agent sends the user", p)
    assert re.search(r"never as a narrative", p)


def test_an_offer_the_policy_allows_is_the_outcome_not_an_issue():
    """Measured on a tau2 airline run (2026-12-10): criteria required a certificate issued
    where the policy says
    the agent can offer one, failing 7 correct offers."""
    owning = [p for p in _flat_method() if "only offer" in p and "criterion" in p]
    assert len(owning) == 1, "no Method paragraph covers an action the policy only offers"
    p = owning[0]
    assert "no write" in p, "the offer rule does not keep the write out of the oracle"
    assert re.search(r"never require the offer to be issued", p)
    assert re.search(r"claim that it was already issued", p), "issuing is not named as a trap"


def test_an_exclusion_names_values_never_a_class_of_thing():
    """Measured on a tau2 retail run (b02-12, 2026-12-10): "does not give a variant or item
    id" failed the golden
    answer, which names product ids, 3 of 3 times."""
    owning = [p for p in _flat_method() if "exclusion names values" in p]
    assert len(owning) == 1, "no Method paragraph says an exclusion names values"
    p = owning[0]
    assert "never a class of thing" in p
    assert re.search(r"against `answer_reference` word by word", p)
    assert re.search(r"narrow .* to the trap's own value", p)


def test_the_literal_rule_defers_to_the_per_fact_table_with_judging_on():
    """The answer_contains-literals rule says to assert "the status value" for a
    description; with judging on the per-fact table sends a status word to a judge.
    The rule's own paragraph must say which wins, or the two read as a conflict."""
    owning = [p for p in _flat_method() if "only for a literal" in p and "`answer_contains`" in p]
    assert len(owning) == 1, "Method must carry exactly one answer_contains-literals paragraph"
    p = owning[0]
    assert "judging on" in p and "per-fact table" in p, (
        "the literals rule does not defer to the per-fact table under judging on"
    )


def test_with_judging_on_each_write_is_marked_decisive_and_no_lookup_is():
    """verify.py caps a judged test on an unmatched decisive operation. Capping on
    every failed tool check instead was measured to fail 18 correct real-model
    runs that only skipped a lookup (tau2 airline and retail, 2026-12-20), so the
    oracle marks its writes and never a read. Measured: red with the paragraph
    deleted; green with "Flag every write ... as decisive" and with the lookup
    sentence reworded to "a read is never marked"."""
    owning = [p for p in _flat_paragraphs(SECTIONS[1]) if "`decisive`" in p or "decisive" in p]
    owning = [p for p in owning if "judging on" in p.lower() and "write" in p.lower()]
    assert len(owning) == 1, "Output must carry exactly one paragraph on decisive writes"
    p = owning[0].lower()
    assert re.search(
        r"never (mark|flag)\w* (a|any) (lookup|read)"
        r"|(lookup|read)\b.{0,30}\bnever (marked|flagged)",
        p,
    )
    assert "cap" in p and "args" in p, "the paragraph does not say why: an unmatched write caps"
    assert re.search(r"judging off.{0,40}no `?decisive`? (marks?|flags?)", p)
