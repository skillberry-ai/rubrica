"""rb-instantiate's contract, and the rules its prompt must state completely.

The vocabulary and grounding checks are the important ones. This stage writes
the artifact that reaches the scorer, and every rule it does not know is a rule
layer 2 will report *after* a fan-out has been paid for.
"""

from __future__ import annotations

import re
from pathlib import Path

from rubrica.paths import RunPaths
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


def test_reads_and_writes():
    """Section 6 step 6: the rationale is what lets a reviewer judge fairness
    without reverse-engineering the seed. No schema gates it, so nothing but
    this would require it to exist.

    An artifact scenario's instance holds `task.json` and two references instead
    of `expected.json`, and their names come from the run's copy of the pack's
    target document. `scripts/stage-write-scope.py` grants a member only the
    paths its `writes` names, so without the three artifact files there a
    member's `Write` of `task.json` is denied mid-dispatch. And without
    `pack_target` in `reads` the pass would read a file its contract does not
    give it. Measured: deleting `pack_target` from `reads`, or `artifact_task`
    from `writes`, turns this red.
    """
    contract = load(SKILL).contract
    assert set(contract["reads"]) == {"world_model", "scenarios", "pack_target"}
    assert set(contract["writes"]) == {
        "seed",
        "expected",
        "rationale",
        "artifact_task",
        "reference_a",
        "reference_b",
    }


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
    answer" -> "Change the criterion, not the reference answer"). Widened when
    "Fix the criterion, never the reference answer" turned it red: the verb is
    not the rule. Re-measured: green with "Fix ...", "Rewrite the criterion, not
    the reference answer", "Change the criterion rather than the reference
    answer" and "Edit the criterion, never the reference answer"; red with the
    sentence deleted. Split into two parts when "Reword the criterion; leave the
    reference answer as it is" and "Keep the reference answer and reword the
    criterion" turned it red. Re-measured: both green, "Fix the criterion, never
    the reference answer" green, red with the sentence deleted.

    Polarity pinned 2026-12-29 after review: the reversal "If the reference
    answer does not satisfy it, fix the reference answer, never the criterion"
    stayed green, because `[^.]*` let "fix" reach "criterion" across "the
    reference answer, never the" and let the "not" of "does not satisfy" reach
    "reference answer". Each part now binds its word to its object directly.
    Measured: red on that reversal; red with the sentence deleted; green on all
    eight rewordings above ("Reword/Change/Fix/Rewrite/Edit the criterion,
    never/not the reference answer", "Change the criterion rather than the
    reference answer", "Reword the criterion; leave the reference answer as it
    is", "Keep the reference answer and reword the criterion").
    """
    # Two parts, looked for on their own within one sentence: a verb on the
    # criterion, and the reference answer kept. One combined pattern pinned the
    # order and the joining word, so "Reword the criterion; leave the reference
    # answer as it is" failed it. Each word is bound to its object with nothing
    # but an article between them: a `[^.]*` gap is what let the reversed rule
    # ("fix the reference answer, never the criterion") satisfy both parts.
    det = r"(?:the |your |its |that )?"
    verb_on_criterion = rf"\b(reword|change|fix|rewrite|edit|revise|amend|adjust) {det}criterion\b"
    reference_kept = (
        rf"\b(never|not|rather than|instead of) {det}reference answer\b"
        rf"|\b(leave|keep) {det}reference answer\b"
    )
    owning = [
        para
        for para in judge_paragraphs()
        if "`answer_reference`" in para
        and re.search(r"(satisf|meet|pass)", para.lower())
        and any(
            re.search(verb_on_criterion, sentence) and re.search(reference_kept, sentence)
            for sentence in re.split(r"(?<=[.!?])\s+", para.lower())
        )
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
    Stated in Method and in Invariant 9, the two places an author reads it.
    Measured in a /tmp copy: red with Invariant 9's floor sentence deleted; green
    with "may stay" -> "can remain", "clean `value_equals`" -> "exact
    `value_equals`", "decisive value" -> "exact value", and "fragile text check"
    -> "fragile check", each in both sections."""
    for heading in (SECTIONS[2], SECTIONS[3]):
        flat = [" ".join(p.lower().split()) for p in paragraphs(section_body(load(SKILL), heading))]
        assert any(
            re.search(
                r"(clean|exact) `value_equals`.{0,80}(decisive|exact) value"
                r".{0,80}(may|can) (stay|remain|be kept)",
                p,
            )
            and "floor" in p
            and re.search(r"fragile (text )?check", p)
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
        and re.search(r"\beven when\b[^.|]{0,30}\bcanonical id\b", f)
        for f in judged
    ), (
        "the renderings row does not send a payment method or place a correct answer names "
        "in words to the judge even when the seed holds a canonical id"
    )
    assert any(
        re.search(r"payment method.{0,40}card.{0,40}place", p)
        and re.search(r"\bfragile even when\b[^.:]{0,30}\bcanonical id\b", p)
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


# -- an action's criterion, a contradicted number, and re-seed repairs ------------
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
    """The criterion paragraph and the judge's fixed prompt must say the same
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
    """Invariant 1 copies `discriminating_fact` verbatim, so a wrong number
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
    """Deleting the judge is not the repair for an over-asking or two-fact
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
    """Loosening may drop only what the question did not ask."""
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
    failed its own judge 3 of 3 times, because the judge reads it as no reply.
    Measured in a /tmp copy: red with the reply sentence deleted; green with "as
    the reply the agent sends the user" -> "as a reply to the user", "never as"
    -> "not as", "never as a narrative" -> "not a narrative", and the example
    quote dropped."""
    owning = [p for p in _flat_method() if "`answer_reference`" in p and "narrative" in p]
    assert len(owning) == 1, "no Method paragraph says to write the reference as a reply"
    p = owning[0]
    assert re.search(
        r"as (the|a) reply (the agent sends|to) the user|addressed to (the user|them)", p
    )
    assert re.search(r"(never|not) (as )?a narrative", p)


def test_an_offer_the_policy_allows_is_the_outcome_not_an_issue():
    """Measured on a tau2 airline run (2026-12-10): criteria required a certificate issued
    where the policy says
    the agent can offer one, failing 7 correct offers. Measured in a /tmp copy: red
    with the paragraph deleted; green with "Never require the offer to be issued"
    -> "Do not demand the offer be issued", "a claim that it was already issued"
    -> "a claim that it has been issued", "no write" kept, and the example
    dropped."""
    owning = [p for p in _flat_method() if "only offer" in p and "criterion" in p]
    assert len(owning) == 1, "no Method paragraph covers an action the policy only offers"
    p = owning[0]
    assert "no write" in p, "the offer rule does not keep the write out of the oracle"
    assert re.search(
        r"(never|do not|don't) (require|demand) (the offer|it|that the offer)"
        r" (to be|be|is) issued",
        p,
    )
    assert re.search(r"(claim|say)s? (that )?it (was|has been) (already )?issued", p), (
        "issuing is not named as a trap"
    )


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


def test_a_decisive_operation_lists_only_the_args_that_pick_the_record():
    """Each listed arg of a decisive operation must match, so an arg the question
    did not fix caps a correct write that chose another value. Measured in a /tmp
    copy: red with the args sentences deleted; green with "only the `args` that
    pick the record" reworded to "only the `args` that identify the record", with
    "Leave out every value" reworded to "Omit every value", with "the values the
    question itself fixes" reworded to "the values the question fixes", and with
    the example list dropped."""
    owning = [
        p
        for p in _flat_paragraphs(SECTIONS[1])
        if "decisive" in p and "judging on" in p.lower() and "write" in p.lower()
    ]
    assert len(owning) == 1, "Output must carry exactly one paragraph on decisive writes"
    p = owning[0].lower()
    assert re.search(r"only the `?args`? that (pick|identify|select) the record", p)
    assert re.search(r"the values the question (itself )?fixes", p)
    assert re.search(r"(leave out|omit|never list) every value", p)


# --- the artifact branch -----------------------------------------------------
#
# A scenario whose every capability is artifact-bound gets another instance: a
# seed of the pack's input records, a task and two reference plans, and no
# expected.json. The pass reads the run's copy of the pack's target document for
# the names those files use, and a calibration repair brings calibrate's lines.
# Each test below holds one rule in the unit that states it, and holds its
# polarity: a "not" put before the rule's verb, an "unless" for its "when", or its
# key value swapped turns it red, and a one-word rewording keeps it green. Each
# docstring names the probes it was measured with in a RUBRICA_SKILLS_DIR copy.

# Every path by its RunPaths name, so a rename fails here rather than leaving
# these tests pinning a file nothing writes.
_RUN = RunPaths(Path("/run"))
_SID = "scn-probe"
PACK_TARGET = _RUN.pack_target.relative_to(_RUN.root).as_posix()
SEED_JSON = _RUN.seed(_SID).name
EXPECTED_JSON = _RUN.expected(_SID).name
TASK_JSON = _RUN.artifact_task(_SID).name
REFERENCE_A = _RUN.reference_a(_SID).name
REFERENCE_B = _RUN.reference_b(_SID).name
VERDICTS_DIR = f"{_RUN.verdicts_dir.name}/"
CALIBRATION_DIR = f"{_RUN.calibration_dir.name}/"

# A word that turns a statement around. "no" is not one of them: the rules
# below say "no other key" and "no expected.json", and a check that read "no" as
# a flip would turn red on the rule's own words.
_NOT = r"(?:\bnot\b|\bnever\b|n't\b)"

# One word between a negation and the word it turns: any run of non-space
# characters that does not end with a full stop, a semicolon or a colon.
_GAP = r"\S*[^\s.;:]\s+"

# A connective that turns a condition around: "unless it is an artifact scenario".
_UNLESS = re.compile(r"\bunless\b|\bexcept\s+(?:when|if)\b", re.I)

# A weight above zero, in the words a rule would use for one.
_POSITIVE_WEIGHT = re.compile(
    r"\bweight\s+(?:of\s+)?(?:above|over|greater\s+than|more\s+than|higher\s+than|larger\s+than)"
    r"\s+(?:0|zero)\b|\b(?:positive|non-?zero)\s+weight\b|\bweight\s+(?:that\s+is\s+)?(?:positive|non-?zero)\b",
    re.I,
)

# More weight, or less: a comparative at most one word before "weight", after
# "weigh", or a verb of raising or lowering a little before "weight".
_MORE = r"more|heavier|larger|greater|higher|bigger"
_LESS = r"less|lighter|smaller|lower|reduced"
_MORE_WEIGHT = re.compile(
    rf"\b(?:{_MORE})\s+(?:\S+\s+)?weights?\b|\bweighs?\s+(?:{_MORE})\b"
    r"|\b(?:raise|increase)\s+(?:\S+\s+){0,3}weights?\b",
    re.I,
)
_LESS_WEIGHT = re.compile(
    rf"\b(?:{_LESS})\s+(?:\S+\s+)?weights?\b|\bweighs?\s+(?:{_LESS})\b"
    r"|\b(?:lower|reduce|decrease|cut)\s+(?:\S+\s+){0,3}weights?\b",
    re.I,
)


def _negated(words: str, gap: int = 1) -> re.Pattern[str]:
    """A negation at most `gap` words in front of one of `words`.

    A rule is turned around by a negation of its own verb or term ("do not
    write", "is not grounded"), not by a "not" elsewhere in its sentence ("not at
    the seed's root"). So each check ties the negation to the word it would flip,
    and a rewording that adds an unrelated "not" still passes. A gap word is any
    run of non-space characters, so "pack's" and "`seed.json`," count as one,
    but not one that ends a sentence or a clause: in a list item read as one
    string, "do not carry. Write it" has no negation of "Write".
    """
    return re.compile(rf"{_NOT}\s+(?:{_GAP}){{0,{gap}}}(?:{words})", re.I)


def _flat(text: str) -> str:
    """`text` on one line, with Markdown emphasis removed, so a bold lead joins its sentence."""
    return re.sub(r"\s+", " ", text.replace("*", "")).strip()


def _sentences(text: str) -> list[str]:
    """`text` cut after each `.` or `;` that a space follows.

    Not after a colon: the rules below lead into a list or an example with one.
    A number such as `1.0` and a file name such as `task.json` have no space
    after their dot, so neither is cut.
    """
    return re.split(r"(?<=[.;])\s+", _flat(text))


def _items(text: str) -> list[str]:
    """The list items of `text`, each on one line.

    An item runs from a line that starts with "- " to the next such line or the
    next blank line, so a list written with or without blank lines between its
    items gives the same items.
    """
    items: list[str] = []
    current: list[str] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("- "):
            if current is not None:
                items.append(" ".join(current))
            current = [stripped[2:]]
        elif not stripped:
            if current is not None:
                items.append(" ".join(current))
            current = None
        elif current is not None:
            current.append(stripped)
    if current is not None:
        items.append(" ".join(current))
    return [_flat(item) for item in items]


def _section(index: int) -> str:
    return section_body(load(SKILL), SECTIONS[index])


def test_the_artifact_branch_is_chosen_by_the_binding_kind():
    """The branch's condition is a fact the pass reads: the `binding.kind` of each
    capability its scenario names, in the world model. `refs.scenario_binding_kind`
    calls a scenario artifact-bound when every one of them is, and
    `refs.check_instances` holds such a scenario's instance to the artifact file
    set. So §1 needs three sentences:

    - every capability `"artifact"` makes an artifact scenario. "any" for
      "every", "not every", "unless" for "when", or `"tool"` for `"artifact"`
      turns this red;
    - none artifact-bound makes a tool scenario, which is what every run with no
      pack has. "any" for "none", or "unless", turns this red;
    - a mix of the two is neither, and §5 says to write no instance for it.
      "Do not write" flipped to "Write" turns this red.

    Rewording each ("If all of them have", "When each one has", "When no
    capability it names is artifact-bound", "Do not build an instance") keeps it
    green.
    """
    sentences = _sentences(_section(0))
    universal = re.compile(r"\bevery\b|\ball\b|\beach\b", re.I)
    not_universal = _negated(r"every\b|all\b|each\b", 0)
    assert any(
        ("`binding.kind`" in s or "`kind`" in s)
        and '`"artifact"`' in s
        and "artifact scenario" in s
        and universal.search(s)
        and not not_universal.search(s)
        and not _UNLESS.search(s)
        for s in sentences
    ), (
        "§1 has no sentence saying that a scenario whose every capability has binding.kind "
        '"artifact" is an artifact scenario'
    )
    none_bound = re.compile(
        r"\bnone of (?:them|its capabilities)\b|\bno capability\b[^.;]{0,40}\bartifact-bound\b",
        re.I,
    )
    assert any(
        "tool scenario" in s and none_bound.search(s) and not _UNLESS.search(s) for s in sentences
    ), "§1 has no sentence saying that a scenario with no artifact-bound capability is a tool one"
    mixed = re.compile(r"\bbeside\b|\bnext to\b|\btogether with\b|\bmix", re.I)
    assert any("artifact-bound" in s and mixed.search(s) and "neither" in s for s in sentences), (
        "§1 does not say that a scenario mixing artifact-bound and other capabilities is neither"
    )
    write_none = _negated(r"write\b|build\b", 0)
    assert any(
        "artifact-bound" in _sentences(item)[0]
        and mixed.search(_sentences(item)[0])
        and write_none.search(item)
        for item in _items(_section(4))
    ), "§5 has no condition that writes no instance for a scenario that mixes binding kinds"


def test_a_tool_scenario_needs_no_pack_target():
    """`pack_target` is in `reads` now, and only a run made with a target pack has
    the file. Every run whose target is driven through tool calls has no pack, so
    a pass told that a missing input is a reason to stop would stop on every such
    run. The rule is held both ways, as the reconcile and score passes hold theirs:

    - §1: for a tool scenario the file's absence is normal. "tool scenario" swapped
      for "artifact scenario", "is the normal shape" flipped to "is not the normal
      shape", "not a reason to stop" flipped to "a reason to stop", or "for" to
      "unless", turns this red.
    - §1: for an artifact scenario, an absent or unreadable file means stop.
      "artifact scenario" swapped for "tool scenario", "stop" flipped to "do not
      stop", or "when" to "unless", turns this red.
    - §5: the artifact case is a condition, and its action writes nothing. Its
      lead swapped to "a tool scenario", or "Do not write" flipped to "Write",
      turns this red.

    Rewording each ("its absence is expected", "is not a missing input or a reason
    to refuse", "if it is missing or unreadable, refuse", "Write nothing") keeps it
    green.
    """
    blocks = [_flat(b) for b in paragraphs(_section(0)) if PACK_TARGET in b]
    sentences = [s for block in blocks for s in _sentences(block)]
    absent = re.compile(r"\babsen(?:t|ce)\b|\bmissing\b|\bnot there\b", re.I)
    normal = re.compile(r"\bnormal\b|\bexpected\b", re.I)
    not_normal = _negated(r"normal\b|expected\b", 1)
    # "a reason to stop" with no negation right before it: the rule's "not a
    # reason to stop" turned around. An "or" or "nor" before it carries the
    # negation of the list it ends ("not a missing input or a reason to refuse").
    reason_to_stop = re.compile(
        r"(?<!not )(?<!never )(?<!\bor )(?<!nor )\ba reason to (?:stop|refuse)\b", re.I
    )
    assert any(
        "tool scenario" in s
        and "artifact scenario" not in s
        and absent.search(s)
        and normal.search(s)
        and not not_normal.search(s)
        and not reason_to_stop.search(s)
        and not _UNLESS.search(s)
        for s in sentences
    ), (
        f"§1 has no sentence saying that for a tool scenario an absent {PACK_TARGET} is normal "
        "and not a reason to stop"
    )
    stops = re.compile(r"\bstop\b|\brefuse\b|\bwrite nothing\b", re.I)
    not_stops = _negated(r"stop\b|refuse\b|write nothing\b", 1)
    unreadable = re.compile(r"\babsent\b|\bmissing\b|\bcannot be read\b|\bunreadable\b", re.I)
    assert any(
        "artifact scenario" in s
        and "tool scenario" not in s
        and unreadable.search(s)
        and stops.search(s)
        and not not_stops.search(s)
        and not _UNLESS.search(s)
        for s in sentences
    ), (
        f"§1 has no sentence saying that for an artifact scenario an absent or unreadable "
        f"{PACK_TARGET} means stop"
    )
    write_none = re.compile(rf"{_negated(r'write', 0).pattern}|\bwrite nothing\b", re.I)
    assert any(
        PACK_TARGET in _sentences(item)[0]
        and "artifact scenario" in _sentences(item)[0]
        and "tool scenario" not in _sentences(item)[0]
        and unreadable.search(_sentences(item)[0])
        and write_none.search(item)
        for item in _items(_section(4))
    ), f"§5 has no condition that writes nothing for an artifact scenario with no {PACK_TARGET}"


def test_an_artifact_instance_has_no_expected_json():
    """`check-refs` reports an `expected.json` in an artifact instance, and each of
    `task.json`, `reference_a.json` and `reference_b.json` that one lacks, and a
    `task_id` other than the scenario's id. So Method needs:

    - one sentence that, for an artifact scenario, writes the three files beside
      `seed.json` and no `expected.json`. "artifact scenario" swapped for "tool
      scenario", "For" flipped to "Unless", "you write" flipped to "you never
      write", or `task.json` swapped with `expected.json`, turns this red;
    - one sentence that sets `task_id` to the scenario's id. "your scenario's id"
      swapped for "your goal's id", or "Set" flipped to "Never set", turns this red.

    Rewording ("you don't write `expected.json`", "you write no `expected.json`",
    "you put `task.json` ... beside `seed.json`", "`task_id` is the id of your
    scenario") keeps it green.
    """
    sentences = _sentences(method_body())
    others = "|".join(re.escape(f"`{name}`") for name in (SEED_JSON, TASK_JSON, REFERENCE_A))
    others += "|" + re.escape(f"`{REFERENCE_B}`")
    no_expected = re.compile(rf"(?:{_NOT}|\bno\b)\s+(?:{_GAP}){{0,3}}`{re.escape(EXPECTED_JSON)}`")
    # A negation right before one of the four files the instance does hold.
    no_other = re.compile(rf"(?:{_NOT}|\bno\b)\s+(?:{_GAP}){{0,3}}(?:{others})")
    assert any(
        "artifact scenario" in s
        and "tool scenario" not in s
        and all(f"`{name}`" in s for name in (SEED_JSON, TASK_JSON, REFERENCE_A, REFERENCE_B))
        and no_expected.search(s)
        and not no_other.search(s)
        and not _UNLESS.search(s)
        for s in sentences
    ), (
        "Method has no sentence saying that an artifact scenario's instance holds task.json, "
        "reference_a.json and reference_b.json beside seed.json, and no expected.json"
    )
    scenario_id = re.compile(r"\bscenario's id\b|`scenario_id`|\bid of (?:your|the) scenario\b")
    other_id = re.compile(r"`(?:goal|actor|batch)_id`|\b(?:goal|actor|batch)'s id\b")
    not_set = _negated(r"set\b|is\b|equals?\b|(?:your|the)\s+scenario's\b|`scenario_id`", 1)
    assert any(
        "`task_id`" in s
        and scenario_id.search(s)
        and not other_id.search(s)
        and not not_set.search(s)
        for s in sentences
    ), "Method has no sentence saying that task.json's task_id is your scenario's id"


def test_the_seed_is_records_of_input_types():
    """An artifact seed is checked against the pack's input types, not the world
    model's entities (`refs._check_artifact_seed_conformance`): each collection is
    one an input type declares under its `records`, each record has every
    `required` field, may have an `optional` one, and has no other field.

    Method needs one sentence with that rule. "input type" swapped for "output
    type", "is one that an input type declares" flipped to "is not one", or the
    `required` and `optional` lists swapped, turns this red. Rewording ("Every
    collection is one an input type lists under `records`", "every record has
    each field listed as `required`") keeps it green.
    """
    every_required = re.compile(r"\b(?:every|each|all)\b[^.;]{0,40}`required`", re.I)
    flipped = _negated(r"one\b|an?\s+input\b|declares?\b|lists?\b|carr(?:y|ies)\b|has\b", 1)
    assert any(
        re.search(r"\bcollections?\b", s)
        and re.search(r"\binput types?\b", s)
        and not re.search(r"\boutput types?\b", s)
        and every_required.search(s)
        and not flipped.search(s)
        for s in _sentences(method_body())
    ), (
        "Method has no sentence saying that an artifact seed's collections are those the "
        "pack's input types declare, with every required field"
    )


def test_every_literal_is_grounded():
    """`check-refs` reports every literal of a task that is not grounded
    (`refs._grounding_problems`): an object with a `value` and exactly one of
    `seed` and `schema`. A `seed` pointer starts inside the seed's `collections`,
    not at its root, and a `schema` literal names the field it sits under. Method
    needs:

    - a sentence that every literal is grounded. "is grounded" flipped to "is not
      grounded", or "Every literal" to "No literal", turns this red;
    - the shape: "exactly one of" swapped for "both of", or "Write each literal"
      flipped to "Do not write", turns this red;
    - the seed form with its pointer rule: "starts inside the seed's
      `collections`" flipped to "does not start inside", or swapped for "starts at
      the seed's root", turns this red;
    - the schema form: "names the field" flipped to "does not name the field", or
      `enums` dropped, turns this red.

    Rewording ("Each literal of the task must be grounded", "begins inside",
    "`schema` names the field that the literal is under") keeps it green.
    """
    sentences = _sentences(method_body())
    no_literal = re.compile(rf"(?:^|\W)(?:no|{_NOT})\s+(?:{_GAP}){{0,1}}literals?\b", re.I)
    assert any(
        re.search(r"\b(?:every|each|all)\s+literals?\b", s, re.I)
        and re.search(r"\bgrounded\b", s)
        and not _negated(r"grounded\b", 2).search(s)
        and not no_literal.search(s)
        for s in sentences
    ), "Method has no sentence saying that every literal of an artifact task is grounded"
    assert any(
        "literal" in s
        and "`value`" in s
        and re.search(r"\bexactly one\b", s)
        and "`seed`" in s
        and "`schema`" in s
        and not _negated(r"write\b|exactly\b|an?\s+object\b", 1).search(s)
        for s in sentences
    ), "Method does not say that a literal is a `value` and exactly one of `seed` and `schema`"
    method = _flat(method_body())
    assert re.search(r'\{"value": [^}]*"seed": ', method), "Method shows no seed literal"
    assert re.search(r'\{"value": [^}]*"schema": ', method), "Method shows no schema literal"
    starts_inside = re.compile(r"\b(?:starts?|begins?)\s+(?:inside|in|within)\b", re.I)
    assert any(
        "`seed`" in s
        and "`collections`" in s
        and starts_inside.search(s)
        and not _negated(r"starts?\b|begins?\b|start\b|begin\b", 1).search(s)
        for s in sentences
    ), "Method does not say that a seed literal's pointer starts inside the seed's `collections`"
    assert any(
        "`schema`" in s
        and re.search(r"\bnames?\s+the\s+field\b", s)
        and "`enums`" in s
        and not _negated(r"names?\b", 0).search(s)
        for s in sentences
    ), "Method does not say that a schema literal names its field and is one the pack allows"


def test_the_two_references_differ_in_structure():
    """`calibrate` requires the task to score both references 1.0, which shows that
    the task accepts more than one correct output only when the two are different
    plans: a different number of records, or a different grouping of the work. Two
    that differ only in wording test one plan twice.

    Method needs a sentence that the two differ in structure, a sentence that names
    the record count and the grouping, and a sentence that two which differ only in
    wording do not count. "differ in structure" swapped with "differ only in
    wording", "differ" flipped to "need not differ", "do not count" flipped to
    "count", or "a different number of records, or a different grouping" turned
    to "the same number of records, and the same grouping", turns this red.
    Rewording ("must be different in structure", "don't count", "never count",
    "differ in their number of records or in their grouping") keeps it green.
    """
    sentences = _sentences(method_body())
    differ = re.compile(r"\bdiffer(?:s|ent)?\b|\bdistinct\b", re.I)
    not_differ = _negated(r"differ\w*|distinct\b", 1)
    not_count = _negated(r"counts?\b|qualify\b|suffice\b|enough\b", 0)
    assert any(
        re.search(r"\breferences?\b", s)
        and re.search(r"\bstructure\b", s)
        and differ.search(s)
        and not not_differ.search(s)
        and not not_count.search(s)
        for s in sentences
    ), "Method has no sentence saying that the two references differ in structure"
    # Each term must be the thing that differs: "a different number of records",
    # "differ in their grouping", or a term joined by "or" to one that is. A
    # "different" elsewhere in the sentence ("two different plans: the same
    # number of records") does not count.
    count = r"(?:number\s+of\s+records|record\s+counts?|how\s+many\s+records)"
    grouping = r"(?:grouping|groups?)"
    different = r"(?:\bdifferent\b|\banother\b|\bother\b|\bdiffer\w*\s+in\b)"
    article = r"(?:(?:their|the|its|a|an|in|by)\s+){0,2}"
    count_differs = re.compile(rf"{different}\s+{article}{count}\b", re.I)
    grouping_differs = re.compile(
        rf"{different}\s+{article}{grouping}\b"
        rf"|{different}\s+{article}{count}\b,?\s+or\s+{article}(?:different\s+)?{grouping}\b",
        re.I,
    )
    assert any(
        count_differs.search(s)
        and grouping_differs.search(s)
        and not _negated(r"make\b|differ\w*|(?:a\s+)?different\b", 1).search(s)
        for s in sentences
    ), "Method does not name a different record count or grouping as the difference"
    assert any(
        re.search(r"\bonly in (?:their )?(?:wording|words|names|ids)\b", s) and not_count.search(s)
        for s in sentences
    ), "Method does not say that two references differing only in wording do not count"


def test_it_repairs_from_calibration_findings():
    """A calibration repair re-dispatches the member once, with calibrate's lines
    appended. Each is `[calibrate] <instance file>: <message>` (findings.Finding
    and calibrate_stage.py), and the message names the probe or check that failed
    (calibrate.py's _thresholds and _self_check). The pass can act on a line only
    when it knows what each kind asks it to change. Method needs:

    - a sentence giving the `[calibrate]` form, with the message naming the probe
      or check. "names" flipped to "does not name", or `[calibrate]` swapped for
      `calibration:`, turns this red;
    - a sentence that builds a fresh instance from the run's inputs and the lines.
      "build" flipped to "do not build" turns this red;
    - one list item for each message kind, saying what to change: a reference
      "below 1.0", a `wrong_<id>` "not below 1.0", a probe "above the ... limit",
      fabricate "above mute's", and a probe that "did not make" its assertion
      false or true "after the parse". The item's verb flipped ("so do not fix
      the reference", "Do not give it a weight", "do not add or tighten", "Do not
      write it") turns this red, and so does its direction turned: "a weight
      above 0" to "a weight of 0", "more weight" to "less weight", or "add or
      tighten" to "remove or loosen". The limit item is held clause by clause, one
      remedy for `empty` and `mute`, one for `echo` and one for `fabricate`, so a
      verb in one clause cannot stand in for another. A clause runs from the
      sentence that names its probe to the next sentence that names one, so a
      colon before a remedy turned into a full stop or a semicolon keeps it
      green, and the echo remedy moved under `fabricate` turns it red. Each check
      reads one sentence of the clause at a time, so an added sentence that
      negates the verb for something else ("Do not add ones about wording.")
      keeps it green, and a clause whose only remedy is negated turns it red.
      The fabricate remedy may also be split over its clause ("They need more
      weight. Give it to them, or forbid ..."). Then the verb must have an
      object that points back ("it", "them"), and neither part may be negated
      or hold a word of lowering or of nothing. So "Do not give them more
      weight, or forbid .... That would make it worse." turns it red, and so do
      the remedy swapped for an unrelated verb ("Make sure the scenario names
      one.") and "Give them none";
    - the paragraph on a `check-refs` line about `05-calibration/`, which says
      that file is outside the instance directory and not the pass's, and not to
      open or edit it. "is not yours" flipped to "is yours", "outside" to
      "inside", or "Do not open, edit or delete" to "Open, edit or delete", turns
      this red.

    Rewording each ("so correct the reference", "Set its weight above 0", "a
    weight greater than 0", "a larger weight", "make them weigh more", "tighten or
    add ones", "never open, edit or delete it") keeps it green.
    """
    method = method_body()
    sentences = _sentences(method)
    assert any(
        "[calibrate]" in s
        and re.search(r"\bprobe\b", s)
        and re.search(r"\bcheck\b", s)
        and re.search(r"\bnames?\b", s)
        and not _negated(r"names?\b", 0).search(s)
        for s in sentences
    ), "Method does not give the `[calibrate]` line form and say its message names the probe"
    fresh = re.compile(r"\bfresh\b|\bnew instance\b|\brebuild\b|\bfrom scratch\b", re.I)
    assert any(
        fresh.search(s)
        and "world model" in s
        and "scenario" in s
        and PACK_TARGET in s
        and not _negated(r"build\b|rebuild\b|make\b", 1).search(s)
        for s in sentences
        if re.search(r"\blines?\b", s)
    ), "Method does not tell a calibration repair to build a fresh instance from its inputs"
    items = _items(method)

    def has_item(form: str, act: str, also: str = "", toward=None, away=None) -> bool:
        """An item for `form` that says to `act`, not negated, and holds `also`.

        `toward` must match and `away` must not, so that the action keeps its
        direction: "a weight above 0", not "a weight of 0"; "more weight", not
        "less weight".
        """
        acting = re.compile(rf"\b(?:{act})\b", re.I)
        flipped = _negated(act, 1)
        return any(
            re.search(form, item)
            and acting.search(item)
            and not flipped.search(item)
            and (not also or re.search(also, item))
            and (toward is None or toward.search(item))
            and (away is None or not away.search(item))
            for item in items
        )

    assert has_item(
        r"reference_[ab]\b.*(?<!not )\bbelow 1\.0", "fix|change|correct|rewrite", TASK_JSON
    ), "no Method item says what to change for a reference that scores below 1.0"
    assert has_item(
        r"wrong_<id>.*\bnot below 1\.0", "give|set|raise|replace", r"\bweight\b", _POSITIVE_WEIGHT
    ), "no Method item says to give a wrong_<id> probe's assertion a weight above 0"

    # The limit item gives one remedy for each probe, and each is held in its own
    # clause: a verb of the right kind elsewhere in the item cannot stand in for it.
    probes = ("empty", "mute", "echo", "fabricate")
    limit_items = [
        item
        for item in items
        # The limit is a number with a dot, so the gap may hold one.
        if re.search(r"\babove (?:the|its)\b.{0,12}?\blimit\b", item)
        and re.search(r"`empty`.*`mute`.*`echo`.*`fabricate`", item)
    ]
    assert limit_items, "no Method item says what to change for a probe above its limit"

    def named(text: str) -> int:
        return sum(f"`{p}`" in text for p in probes)

    def clauses(probe: str) -> list[list[str]]:
        """The clauses of the limit item about `probe` and at most one other probe.

        A clause starts at a sentence that names a probe and runs on over every
        sentence after it that names none, up to the next sentence that names one.
        So a remedy cut off by a full stop or a semicolon ("too little of a plan.
        Add or tighten ones ...") stays with the probe it is for, and a remedy
        moved under another probe's name leaves its own probe's clause.

        Each clause is a list of its sentences, and each check reads one sentence
        at a time: one sentence must hold the remedy. So a second sentence that
        negates the verb for something else ("Do not add ones about wording.")
        cannot turn the remedy red, while a clause whose only remedy is negated
        ("Do not add or tighten ...") is still red. The fabricate check below also
        takes a remedy split over two sentences of the clause.
        """
        found: list[list[str]] = []
        for item in limit_items:
            groups: list[list[str]] = []
            for sentence in _sentences(item):
                if named(sentence) or not groups:
                    groups.append([sentence])
                else:
                    groups[-1].append(sentence)
            found += [g for g in groups if f"`{probe}`" in g[0] and named(g[0]) < 3]
        return found

    def says(clause: str, act: str) -> bool:
        return bool(re.search(rf"\b(?:{act})\b", clause, re.I)) and not _negated(act, 1).search(
            clause
        )

    ask_more = "add|tighten|require|strengthen|sharpen|demand"
    for probe in ("empty", "mute"):
        assert any(says(s, ask_more) for c in clauses(probe) for s in c), (
            f"the limit item does not say to add or tighten required assertions for `{probe}`"
        )
    worked_out = re.compile(
        rf"\b(?:require|demand|ask\s+for|test\s+for)\s+(?:{_GAP}){{0,6}}"
        r"(?:work\s+out|works\s+out|derive|infer|deduce|figure\s+out|compute)\b",
        re.I,
    )
    assert any(
        worked_out.search(s) and says(s, r"require|demand|ask\s+for|test\s+for")
        for c in clauses("echo")
        for s in c
    ), "the limit item does not say to require for `echo` what the target must work out"
    # The fabricate remedy may sit in one sentence ("give them more weight"), with
    # its verb not negated and more weight, not less. Or it may be split over its
    # clause ("They need more weight. Give it to them."). Then one sentence asks
    # for more weight, and one gives, raises or increases it. That verb must be
    # followed by an object that points back ("it", "them", "that weight"), so an
    # unrelated verb ("Make sure ...") does not count. Neither part may be turned
    # around: no negation before it in its own sentence, up to a colon, and no
    # word of lowering or of nothing in that sentence. The words of lowering are
    # the ones _LESS_WEIGHT is built from, on their own, so "Give them less" is
    # one; the words of nothing are "zero", "0", "none" and "no weight".
    give = "give|raise|add|make|increase|set"
    raise_it = re.compile(
        r"\b(?:give|raise|increase)\s+(?:it|them|those|(?:that|their|this|the|its)\s+weights?)\b",
        re.I,
    )
    lowering = re.compile(
        rf"\b(?:{_LESS}|reduce|decrease|cut|zero|none)\b|\bno\s+weights?\b|(?<![\d.])0(?!\.?\d)",
        re.I,
    )

    def in_one_sentence(clause: list[str]) -> bool:
        return any(
            says(s, give) and _MORE_WEIGHT.search(s) and not _LESS_WEIGHT.search(s) for s in clause
        )

    def unturned(part: re.Pattern[str], s: str) -> bool:
        """`part` is in `s` with no negation before it, up to a colon, and `s` has no lowering."""
        return not lowering.search(s) and any(
            not re.search(_NOT, s[: m.start()].rsplit(":", 1)[-1], re.I) for m in part.finditer(s)
        )

    def split_over_the_clause(clause: list[str]) -> bool:
        return any(unturned(_MORE_WEIGHT, s) for s in clause) and any(
            unturned(raise_it, s) for s in clause
        )

    assert any(in_one_sentence(c) or split_over_the_clause(c) for c in clauses("fabricate")), (
        "the limit item does not say to give `fabricate`'s forbidden assertions more weight"
    )

    assert has_item(
        r"\babove mute's\b",
        "give|raise|add|make|increase|set",
        r"\bweigh(?:t|ts|s)?\b",
        _MORE_WEIGHT,
        _LESS_WEIGHT,
    ), "no Method item says to give the forbidden assertions more weight when fabricate beats mute"
    assert has_item(r"\bdid not make\b[^.;]*\bafter the parse\b", "write|rewrite", r"\bcarr"), (
        "no Method item says what to change when a probe's change did not survive the parse"
    )
    owning = [_flat(p) for p in paragraphs(method) if CALIBRATION_DIR in p and "check-refs" in p]
    assert any(
        re.search(rf"{_NOT}\s+yours\b", p)
        and re.search(r"\boutside\b", p)
        and not _negated(r"outside\b", 0).search(p)
        and _negated(r"open\b", 0).search(p)
        for p in owning
    ), (
        f"Method does not say that a check-refs line on {CALIBRATION_DIR} is about a file outside "
        "the instance directory that the pass must not open or edit"
    )


def test_findings_outside_the_instance_directory_are_not_yours():
    """After a re-dispatch, `check-refs` can name the scenario's old challenge
    verdict under `05-verdicts/` and its old calibration verdict under
    `05-calibration/`: rewriting the instance is what makes the second out of
    date. Both are outside the instance directory, and the stages that write them
    run again after the pass. The self-check must say so, and say not to touch
    either.

    "are outside" flipped to "are inside" or "are not outside", "is not yours" to
    "is yours", `05-calibration/` swapped for `04-instances/`, or "Do not open,
    edit or delete" flipped to "Open, edit or delete", turns this red. Rewording
    ("isn't yours", "never open, edit or delete") keeps it green.
    """
    sentences = _sentences(_section(3))
    assert any(
        VERDICTS_DIR in s
        and CALIBRATION_DIR in s
        and re.search(r"\boutside\b", s)
        and re.search(r"\binstance director", s)
        and re.search(rf"{_NOT}\s+yours\b", s)
        and not _negated(r"outside\b", 0).search(s)
        for s in sentences
    ), (
        f"the self-check does not name {VERDICTS_DIR} and {CALIBRATION_DIR} as outside the "
        "instance directory and not the pass's"
    )
    assert any(
        re.search(r"\beither file\b|\bthose files\b|\bthat file\b", s)
        and _negated(r"open\b|edit\b", 0).search(s)
        for s in sentences
    ), "the self-check does not tell the pass to leave those verdict files alone"


def test_a_decisive_mark_is_written_only_beside_a_judge():
    """verify.py reads a `decisive` mark only in a contract with an llm_judge, so a
    mark in an instance without one changes nothing and misstates the test.
    Measured: red with the "none in an instance without a judge" sentence deleted;
    green with "and no mark goes in an instance that has no judge" and with "an
    instance with no llm_judge carries no marks either"."""
    owning = [
        p for p in _flat_paragraphs(SECTIONS[1]) if "decisive" in p and "judging on" in p.lower()
    ]
    assert len(owning) == 1, "Output must carry exactly one paragraph on decisive writes"
    p = owning[0].lower()
    assert re.search(r"(without|no|with no) (a |an )?(judge|`?llm_judge`?)", p), (
        "the decisive rule does not keep marks to an instance that has a judge"
    )


def test_a_re_seed_can_add_or_remove_a_decisive_mark():
    """rb-challenge re-seeds a wrong mark in both modes, so rb-instantiate's re-seed
    section must say how a mark notice is fixed, and that a stray one can arrive
    with judging off. Measured: red with the mark clause deleted; green with "a
    mark the notes call wrong is set or cleared on the operation they name"."""
    owning = [p for p in _flat_method() if "re-seed reasons" in p]
    assert len(owning) == 1, "Method must carry one paragraph on the expected.json re-seeds"
    p = owning[0].lower()
    assert "decisive" in p and re.search(r"judging off", p)
    assert re.search(r"(stray|any|a) `?decisive`? mark", p)


def test_a_decisive_write_keeps_two_unpaired_lists_apart():
    """Lists of one length in a decisive operation are compared as pairs, so two the
    question fixes that are not paired -- a booking's flights and passengers -- cap a
    correct call that orders one differently. The rule says to list only the one
    that picks the record. Measured: red with the sentence deleted; green reworded as
    "If the question fixes two such lists, keep just the one that identifies the
    record" and "Of two unpaired lists the question fixes, list only the record's".

    Polarity pinned 2026-12-29 after review: the reversal "list both, never only
    the one that picks the record" stayed green, because `only` and `one` were
    looked for anywhere in the paragraph. Now one sentence must carry the two
    fixed lists and a verb directly followed by `only`/`just` and the one kept,
    with no `never`/`not` in front of that `only`. Measured: red on the reversal;
    red with the clause deleted; green on both rewordings above.
    """
    owning = [p.lower() for p in _flat_paragraphs(SECTIONS[1]) if "decisive" in p and "pairs" in p]
    assert owning, "no Output paragraph says a decisive operation's lists are paired"
    sentences = [s for p in owning for s in re.split(r"(?<=[.!?])\s+", p)]
    # "list only the one" / "keep just the one" / "list only the record's": the
    # instruction itself, verb first, so "list both" does not read as it. The
    # negation guard catches "never only the one", which the verb pin alone
    # would miss if a reversal kept "list only" behind a "not".
    keep_one = r"\b(list|keep|name|give)s? (only|just) (the )?(one|record)"
    assert any(
        re.search(keep_one, s)
        and not re.search(r"\b(never|not)\b (list |keep )?(only|just)\b", s)
        and re.search(r"\b(two|both)\b[^.]*\blists?\b", s)
        and re.search(r"\bfix(es|ed)?\b", s)
        for s in sentences
    ), "the decisive rule does not say to keep only one of two unpaired fixed lists"


def test_a_decisive_write_names_at_least_one_arg_that_picks_the_record():
    """A decisive operation with no args matches any call to its tool, so a write
    to the wrong record would pass it. The requirement and the record must share a
    sentence, since the paragraph's first sentence already lists the args that
    pick the record without requiring one. Measured: red with the sentence
    deleted; green reworded as "It always lists one or more args that identify the
    record", "Never leave a decisive operation without an arg that picks its
    record", "It must always name an arg that selects the record" and "Every
    decisive operation has an arg that singles out the record".

    Polarity pinned 2026-12-29 after review: the reversal "It never needs an arg
    that picks the record: with none, it matches any call to its tool, which is
    what a write wants" stayed green, because `never` was in the alternation and
    the polarity word could sit anywhere in the sentence. Now the requiring
    phrase must come right before `arg`: "at least one", "one or more",
    "without a(n)", "must (always) <verb> a(n)", "always <verb> a(n)", or
    "every ... has a(n)". Measured: red on the reversal; red with the sentence
    deleted; green on all four rewordings above.
    """
    owning = [p.lower() for p in _flat_paragraphs(SECTIONS[1]) if "decisive" in p and "args" in p]
    sentences = [s for p in owning for s in re.split(r"(?<=[.!?])\s+", p)]
    # Bare `never` is gone: it requires in "never leave one without an arg"
    # (caught by `without`) and exempts in "never needs an arg", so it cannot
    # tell the rule from its reversal.
    requires_arg = (
        r"\b(at least one|one or more|without an?|must (always )?\w+ an?|always \w+ an?"
        r"|every\b[^.]*\bhas an?) `?args?\b"
    )
    assert any(
        re.search(requires_arg, s) and re.search(r"\bargs?\b[^.]*\brecord", s) for s in sentences
    ), "the decisive rule does not require at least one arg that picks the record"


def test_with_judging_off_a_re_seeded_judge_is_replaced_at_step_5():
    """With judging off rb-challenge re-seeds any `llm_judge`, naming the
    deterministic kind; the re-seed paragraph must list that reason among those
    that can arrive, or the new instance has no rule for it. Measured: red on the
    text that listed two; green with "replaces with" reworded as "swaps for".

    Polarity pinned 2026-12-29 after review: the reversal "which step 5 keeps as
    it is, whatever deterministic kind the `notes` name" stayed green, because
    only the nouns were pinned. Now a replacing verb must sit between
    `llm_judge` and "deterministic kind". Measured: red on the reversal; red
    with the clause deleted; green with "replaces with" reworded as "swaps for"
    and with "which step 5 replaces with" as "which is replaced at step 5 by".
    """
    assert any(
        re.search(
            r"judging off[^.]*\bllm_judge\b[^.]*\b(replac|swap|substitut|exchang)\w*\b"
            r"[^.]*\bdeterministic kind\b",
            p,
        )
        for p in (q.lower() for q in _flat_paragraphs(METHOD))
    ), "the re-seed paragraph does not say a judge re-seeded with judging off is replaced"
