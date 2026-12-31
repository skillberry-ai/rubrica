"""rb-instantiate's contract, and the rules its prompt must state completely.

The vocabulary and grounding checks are the important ones. This stage writes
the artifact that reaches the scorer, and every rule it does not know is a rule
layer 2 will report *after* a fan-out has been paid for.
"""

from __future__ import annotations

import re
from pathlib import Path

from rubrica.calibrate import THRESHOLDS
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

    In a task's one fix after gate 4, nothing is moved aside: the member reads
    its own instance and changes it. So `reads` names the instance's five files
    too, and §1 says they are read only in a fix. Everywhere else they are moved
    aside before a re-dispatch. Measured both ways in a RUBRICA_SKILLS_DIR copy:
    red on the skill before the fix section, and red with "only in a fix" turned
    to "on every dispatch" or to "not only in a fix". Green with it reworded to
    "you read them only in a fix of your task".
    """
    contract = load(SKILL).contract
    assert set(contract["reads"]) == {
        "world_model",
        "scenarios",
        "pack_target",
        "seed",
        "artifact_task",
        "reference_a",
        "reference_b",
        "rationale",
    }
    assert set(contract["writes"]) == {
        "seed",
        "expected",
        "rationale",
        "artifact_task",
        "reference_a",
        "reference_b",
    }
    own = (SEED_JSON, TASK_JSON, REFERENCE_A, REFERENCE_B, RATIONALE)
    assert any(
        all(f"`{name}`" in s for name in own)
        and re.search(r"\bonly in a fix\b", s)
        and not _negated(r"only\b", 0).search(s)
        for s in _sentences(_section(0))
    ), "§1 does not say that the instance's own files in `reads` are read only in a fix"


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
RATIONALE = _RUN.rationale(_SID).name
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


# --- the one fix after gate 4 ---------------------------------------------------
#
# A task ruled a task defect at gate 4 gets one fix. `rubrica fix-start` copies
# the instance under 07-fixes/<sid>/before/, scripts/dispatch-stage.sh dispatches
# this skill for the task with RUBRICA_FIX=1 and the fix notice, and `rubrica
# fix-check` then holds what the member wrote to the copy (fixes.check_problems):
# seed.json byte for byte, only the named assertions changed or removed, nothing
# added. Nothing is moved aside, so the member reads its own instance. The section
# that says so is the last part of Method, led by FIX_LEAD. Each test below is red
# on the skill as it was before the section was written, and each docstring names
# the probes it was measured with in a RUBRICA_SKILLS_DIR copy.

FIX_LEAD = "**The one fix after gate 4.**"
TRIALS_DIR = f"{_RUN.trials_dir.name}/"
TRIALS_REPORT = _RUN.trials_report.name
FIXES_DIR = f"{_RUN.fixes_dir.name}/"


def fix_section() -> str:
    """The fix section: Method from the paragraph FIX_LEAD leads to the section's end.

    It is the last part of Method, after *Re-seeding* and *Repairing from
    calibration findings*. A skill without it fails here, named.
    """
    method = method_body()
    start = method.find(FIX_LEAD)
    assert start >= 0, f"Method has no part led by {FIX_LEAD}"
    return method[start:]


def test_the_fix_section_keeps_the_seed_byte_for_byte():
    """fix-check's first rule: seed.json's bytes are the copy's, so a seed written
    again with equal JSON and other bytes fails. The fix section says to keep it
    byte for byte and not to write it, and §4 holds it as an invariant.

    Red with "Keep" turned to "Do not keep", with "do not write it" turned to
    "write it", and with the invariant's "is not written" turned to "is written".
    Green with "Leave `seed.json` byte for byte as it is, and never write it".
    """
    sentences = _sentences(fix_section())
    assert any(
        f"`{SEED_JSON}`" in s
        and "byte for byte" in s
        and re.search(r"\b(?:keep|leave)\b", s, re.I)
        and not _negated(r"keep\b|leave\b", 1).search(s)
        for s in sentences
    ), "the fix section does not say to keep seed.json byte for byte"
    assert any(
        f"`{SEED_JSON}`" in s and _negated(r"write\b|rewrite\b|edit\b", 1).search(s)
        for s in sentences
    ), "the fix section does not say not to write seed.json"
    assert any(
        re.search(r"\bfix\b", s)
        and f"`{SEED_JSON}`" in s
        and _negated(r"written\b|rewritten\b|write\b", 0).search(s)
        for s in _sentences(_section(3))
    ), "no invariant says that in a fix seed.json is not written"


# The sentence that touches no other assertion, which the two tests below share.
def _touches_no_other_assertion(sentences: list[str]) -> bool:
    return any(
        re.search(r"\bother assertions?\b", s) and _negated(r"touch\b|change\b|edit\b", 1).search(s)
        for s in sentences
    )


def test_the_fix_section_changes_only_the_named_assertions():
    """fix-check's rules 2, 4 and 5: each assertion the rulings name is changed or
    removed, its weight with it, and no other assertion and no other key of
    task.json changes. The fix section needs:

    - a sentence that changes or removes each named assertion. Each such sentence
      turned to "do not change or remove" turns this red;
    - a sentence that lets the named assertion's `weight` change. "may change"
      turned to "may not change" turns this red;
    - a sentence that touches no other assertion. "Never touch" turned to "Touch"
      turns this red;
    - a sentence that keeps each key of task.json other than the two lists as it
      is. "stays as it is too" turned to "may change too" turns this red.

    Green with "Alter or remove each assertion a ruling names" for the first and
    "Do not change any other assertion" for the third.
    """
    sentences = _sentences(fix_section())
    assert any(
        re.search(r"\b(?:change|alter)\b", s, re.I)
        and re.search(r"\bremove\b", s, re.I)
        and re.search(r"\beach\b|\bevery\b", s, re.I)
        and re.search(r"\bassertions?\b", s)
        and re.search(r"\bnam(?:e|es|ed)\b", s)
        and not _negated(r"change\b|alter\b|remove\b", 1).search(s)
        for s in sentences
    ), "the fix section does not say to change or remove each assertion the rulings name"
    assert any(
        "`weight`" in s and re.search(r"\bchange\b", s) and not _negated(r"change\b", 1).search(s)
        for s in sentences
    ), "the fix section does not say that a named assertion's weight may change"
    assert _touches_no_other_assertion(sentences), (
        "the fix section does not say to touch no other assertion"
    )
    assert any(
        f"`{TASK_JSON}`" in s
        and re.search(r"\bkeys?\b", s)
        and re.search(r"\bother than\b", s)
        and re.search(r"\bstays?\b[^.;]*\bas it (?:is|was)\b", s)
        and not _negated(r"stays?\b", 0).search(s)
        and not re.search(r"\bmay change\b", s)
        for s in sentences
    ), "the fix section does not keep each key of task.json other than the two lists"


def test_the_fix_section_may_keep_an_assertion_whose_cause_was_not_listed():
    """fix-check holds a named assertion to a change only when its answer has
    evidence. An answer whose `cause` is null names a cause that 07-trials.json did
    not list when the fix started, and the notice adds a line saying so. Its
    assertion may change or be removed, and may also stay as it was when the
    ruling's reason no longer applies. No other assertion is touched. The fix
    section needs:

    - a list item that changes or removes the assertion of each answer with
      evidence. Its "change" turned to "do not change" turns this red;
    - a list item that lets the assertion of an answer the notice marks as not
      listed stay as it is when the ruling's reason no longer applies. "may also
      leave" turned to "may not leave", or "no longer applies" to "still applies",
      turns this red;
    - the sentence that touches no other assertion, as in the test above.

    Green with "You may also keep it as it was, when the ruling's reason no longer
    holds for it".
    """
    section = fix_section()
    items = _items(section)
    assert any(
        re.search(r"\bevidence\b", item)
        and re.search(r"\bchange\b", item)
        and re.search(r"\bremove\b", item)
        and not _negated(r"change\b|remove\b", 1).search(item)
        and "null" not in item
        for item in items
    ), "the fix section does not say to change or remove the assertion of an answer with evidence"
    assert any(
        ("null" in item or TRIALS_REPORT in item)
        and re.search(r"\bmay\b[^.;]*\b(?:leave|keep)\b[^.;]*\bas it (?:is|was)\b", item)
        and re.search(r"\breason\b[^.;]*\bno longer\b", item)
        and not _negated(r"leave\b|keep\b", 1).search(item)
        for item in items
    ), (
        "the fix section does not let the assertion of an answer whose cause was not listed stay "
        "as it is when the ruling's reason no longer applies"
    )
    assert _touches_no_other_assertion(_sentences(section)), (
        "the fix section does not say to touch no other assertion"
    )


def test_the_fix_section_adds_nothing():
    """fix-check's rule 3: no assertion is added to either list, and an id moved
    from one list to the other counts as added. So does a new id: fix-check reads
    a named assertion whose `id` changed as that assertion removed and another
    added. The fix section needs a sentence that adds nothing, one that says a
    move between `required` and `forbidden` counts as an addition, and one that
    says a changed assertion keeps its `id`.

    Red with "Add nothing." turned to "Add what the reasons need.", with the
    clause about a move deleted, and with "keeps its `id`" turned to "may take a
    new `id`" or to "does not keep its `id`". Green with "Do not add anything."
    and with "A named assertion you change must keep the same `id`".
    """
    sentences = _sentences(fix_section())
    assert any(
        re.search(r"\badds?\s+nothing\b|\b(?:do\s+not|never)\s+add\b", s, re.I) for s in sentences
    ), "the fix section does not say to add nothing"
    assert any(
        "`required`" in s
        and "`forbidden`" in s
        and re.search(r"\bmov(?:e|es|ed)\b", s)
        and re.search(r"\badd(?:ed|ition|s)?\b", s)
        for s in sentences
    ), "the fix section does not say that an assertion moved between the lists counts as added"
    assert any(
        re.search(r"\bchange", s)
        and re.search(r"\bkeeps?\b[^.;]*`id`", s)
        and not _negated(r"keeps?\b", 1).search(s)
        for s in sentences
    ), "the fix section does not say that a changed assertion keeps its `id`"


def test_the_fix_section_reads_no_trial():
    """The fix answers the rulings, not the runs. The notice quotes each cause's
    evidence as it was when the fix started, and `07-trials/` is not in `reads`, so
    the member reads no stored trial. The fix section needs a clause that does
    not read a file under it: the negation comes before `07-trials/`, with no
    full stop, semicolon or colon between them, so a "do not open" later in the
    same sentence, about another file, does not count.

    Red with "Do not read" turned to "Read", measured: the sentence's later "do
    not open the fix record" kept a looser version green. Green with "Never open a
    file under `07-trials/`".
    """
    not_read = re.compile(
        rf"{_NOT}\s+(?:{_GAP})?(?:read|open)\b(?:(?![.;:]\s).)*?{re.escape(TRIALS_DIR)}", re.I
    )
    assert any(not_read.search(s) for s in _sentences(fix_section())), (
        f"the fix section does not say to read no file under {TRIALS_DIR}"
    )


def test_the_notices_list_names_the_fix():
    """§1 lists the notices a dispatch can carry, and a fix brings one of its own.
    §1 also says the earlier instance is not on disk, which is true before a
    re-seed and a calibration repair and not in a fix, where nothing is moved
    aside. So §1 needs:

    - the paragraph that lists the kinds of notice names the fix notice. Its
      sentence deleted turns this red;
    - the lead of the paragraph that says the earlier instance is not on disk
      says "except in a fix". The clause deleted turns this red.
    """
    blocks = [_flat(p) for p in paragraphs(_section(0))]
    listing = [
        p
        for p in blocks
        if re.search(r"\bkinds? of notice\b", p) and "re-seed" in p and "findings" in p
    ]
    assert listing, "§1 has no paragraph that lists the kinds of notice"
    assert any(re.search(r"\bfix notice\b", p) and "gate 4" in p for p in listing), (
        "the paragraph that lists the kinds of notice does not name the fix notice"
    )
    leads = [_sentences(p)[0] for p in blocks if "not on disk" in _sentences(p)[0]]
    assert leads, "§1 has no paragraph led by the earlier instance not being on disk"
    assert any(re.search(r"\bexcept in a fix\b", s) for s in leads), (
        "§1 says the earlier instance is not on disk, but not that a fix is the exception"
    )


def test_the_refusals_name_a_fix_with_a_reseed():
    """§5 holds the two fix refusals. A fix notice beside a re-seed notice asks for
    two changes no one instance can answer: a fix keeps the seed and a re-seed
    builds a new one. A fix notice that names no assertion leaves nothing a fix may
    change. Each is a condition whose action writes nothing.

    Red with each "Do not write anything" turned to "Write the fix", with the
    re-seed item's lead turned to "A fix notice arrives alone", and with the other
    item's "names no assertion" turned to "names one assertion".
    """
    items = _items(_section(4))
    write_none = re.compile(rf"{_negated(r'write\b|change\b', 0).pattern}|\bwrite nothing\b", re.I)
    assert any(
        re.search(r"\bfix notice\b", _sentences(item)[0])
        and "re-seed" in _sentences(item)[0]
        and write_none.search(item)
        for item in items
    ), "§5 has no condition that writes nothing for a fix notice beside a re-seed notice"
    assert any(
        re.search(r"\bfix notice\b", _sentences(item)[0])
        and re.search(r"\bnames?\s+no\s+assertion\b", _sentences(item)[0])
        and write_none.search(item)
        for item in items
    ), "§5 has no condition that writes nothing for a fix notice that names no assertion"


def test_the_fix_section_leaves_the_check_to_the_orchestrator():
    """The member does not check, start or rule its own fix. The dispatch's settings
    deny `rubrica fix-check`, `rubrica fix-start` and `rubrica rule`, and a check
    run part-way would check a half-made fix, and a failing one would spend it.
    Measured: the member's own check-refs names `07-fixes/<sid>/fix.json` with
    "then run rubrica fix-check". So the contract invokes none of the three, the
    fix section says that fix-check runs after the dispatch and not by the member,
    and says not to run the three, and §4 says a line on `07-fixes/` is not the
    member's.

    Red with "after your dispatch ends" turned to "before you report", with "Do not
    run" turned to "Run", and with §4's "not yours" turned to "yours".
    """
    assert not {"fix-check", "fix-start", "rule"} & set(load(SKILL).declared("invokes"))
    sentences = _sentences(fix_section())
    assert any(
        "fix-check" in s
        and "orchestrator" in s
        and re.search(r"\bafter\b", s)
        and re.search(rf"{_NOT}\s+yours\b", s)
        for s in sentences
    ), "the fix section does not say that fix-check is the orchestrator's, after the dispatch"
    commands = ("`rubrica fix-check`", "`rubrica fix-start`", "`rubrica rule`")
    assert any(
        all(command in s for command in commands) and _negated(r"run\b", 0).search(s)
        for s in sentences
    ), "the fix section does not say not to run fix-check, fix-start or rule"
    assert any(
        FIXES_DIR in s and re.search(rf"{_NOT}\s+yours\b", s) for s in _sentences(_section(3))
    ), f"§4 does not say that a check-refs line on {FIXES_DIR} is not the member's"


# The probes calibrate holds to a limit, each with its limit from calibrate itself,
# so the skill's numbers cannot drift from the gate's.
_PROBE_LIMITS = {probe: THRESHOLDS[probe] for probe in ("empty", "mute", "echo", "fabricate")}


def test_the_fix_section_holds_the_change_to_calibrate():
    """After a fix that passes, calibrate runs its whole gate again: both
    references, and every probe (calibrate.py). There is a `wrong_<id>` for each
    required assertion, whatever its weight, so a required assertion set to weight
    0 makes its probe score 1.0 and calibrate fail. Any other change to an
    assertion can also let `empty`, `mute`, `echo` or `fabricate` score above its
    limit: a removal, another weight (a higher one on an assertion a probe holds
    raises that probe), or looser parameters that let a probe hold it, which is the
    likely direction of a task_defect fix. calibrate is not one of the member's
    checks, and a failing calibration rejects the fixed task with no repair. So the
    fix section needs:

    - a sentence that says calibrate runs every probe again. Its "runs" turned to
      "does not run" turns this red;
    - a sentence that says calibrate is not one of the member's checks, so not to
      run it, as it writes a calibration verdict; and none that says the member
      cannot run it: the dispatch grants `rubrica *` and denies only fix-check,
      fix-start and rule, so "cannot" is a claim, not a rule. "do not run it"
      turned to "run it", "is not one of your checks" turned to "is one of your
      checks", "a calibration verdict" turned to "a verdict", or the old "You
      cannot run it yourself" put back, turns this red;
    - a sentence that keeps each required assertion's weight above 0. "above 0"
      turned to "at 0", or "keep" turned to "do not keep", turns this red. The
      weight's words are those of _POSITIVE_WEIGHT, which the calibration-repair
      test uses too;
    - a sentence that removes an assertion rather than set its weight to 0. The
      two turned around ("set its weight to 0 rather than remove it") turns this
      red;
    - a sentence that does not let any change -- a removal, another weight, or
      looser parameters -- push a probe above its limit, naming each of `empty`,
      `mute`, `echo` and `fabricate` with its limit from calibrate.THRESHOLDS.
      "must not let" turned to "may let", "looser parameters" deleted, the weight
      deleted, or one limit changed, turns this red.

    Green with "runs all of its probes on your instance again" and "give each
    required assertion a weight above 0".
    """
    sentences = _sentences(fix_section())
    assert any(
        "`calibrate`" in s
        and re.search(r"\b(?:every|each|all)\b(?:\s+\S+){0,3}?\s+probes?\b", s)
        and re.search(r"\bagain\b", s)
        and not _negated(r"runs?\b|scores?\b", 1).search(s)
        for s in sentences
    ), "the fix section does not say that calibrate runs every probe again after the fix"
    flat = [s.replace("`", "") for s in sentences]
    assert any(
        re.search(r"\brequired\b", s)
        and _POSITIVE_WEIGHT.search(s)
        and re.search(r"\b(?:keep|stays?|give|leave)\b", s)
        and not _negated(r"keep\b|stays?\b|give\b|leave\b", 1).search(s)
        for s in flat
    ), "the fix section does not keep each required assertion's weight above 0"
    assert any(
        re.search(
            r"\bremove\b[^.;]*\b(?:rather\s+than|instead\s+of)\b[^.;]*\bweights?\b[^.;]*?\b(?:0|zero)\b",
            s,
        )
        and not _negated(r"remove\b", 1).search(s)
        for s in flat
    ), "the fix section does not say to remove an assertion rather than set its weight to 0"

    def names_its_limit(s: str, probe: str, limit: float) -> bool:
        # The probe's name, then its limit before the next probe's name, in one clause.
        others = "|".join(p for p in _PROBE_LIMITS if p != probe)
        return bool(
            re.search(
                rf"`{probe}`(?:(?!`(?:{others})`|[;:]\s|\.\s).)*?\b{re.escape(f'{limit:.2f}')}\b",
                s,
            )
        )

    assert any(
        all(names_its_limit(s, probe, limit) for probe, limit in _PROBE_LIMITS.items())
        and re.search(r"\b(?:removal|remove|removing)\b", s)
        and re.search(r"\bweights?\b", s)
        and re.search(r"\b(?:looser|loosen\w*)\s+(?:\S+\s+)?param", s)
        and _negated(r"let\b|push\b|allow\b", 1).search(s)
        for s in sentences
    ), (
        "the fix section does not say that a removal, another weight or looser parameters "
        f"must not let a probe score above its limit, naming {_PROBE_LIMITS}"
    )
    # The whole clause: `calibrate` is not one of the member's checks, so the member does
    # not run it. A negation of "run" alone would let "is one of your checks" through.
    not_to_run = re.compile(
        rf"`calibrate`\s+is\s+{_NOT}\s+(?:one\s+of\s+)?your\s+checks?\b,?\s+so\s+"
        r"(?:do\s+not|don't|never)\s+run\s+it\b"
    )
    assert any(not_to_run.search(s) for s in sentences), (
        "the fix section does not say that calibrate is not one of the member's checks, "
        "so the member does not run it"
    )
    assert any(not_to_run.search(s) and "calibration verdict" in s for s in sentences), (
        "the fix section does not say that calibrate writes a calibration verdict"
    )
    assert not any(re.search(r"\bcannot\s+run\b", s) for s in sentences), (
        "the fix section says the member cannot run a command; say it is not to run it"
    )


def test_the_fix_section_holds_a_changed_reference_a_to_the_probes():
    """`mute`, `fabricate` and each `wrong_<id>` start from reference_a's round trip
    (calibrate.py), so a fix that changes reference_a changes those probes too. The
    fix section needs one sentence that names the three as built from
    `reference_a` and holds a changed `reference_a` to their limits: `mute` and
    `fabricate` within theirs, each `wrong_<id>` below 1.0. The probes' self-checks
    are built on the same round trip, so after a changed `reference_a` every
    assertion, not only a changed one, must still be one the probes can turn.

    Red with "are built from it" turned to "are not built from it", with "must
    still leave" turned to "need not leave", with `fabricate` deleted from the
    list of what is built from it (measured: a looser version stayed green, since
    the sentence names `fabricate` again after it), with "`mute` and `fabricate`"
    deleted from what a changed `reference_a` must leave within their limits, with
    "or any assertion after a change to `reference_a`" deleted from the "can turn"
    sentence, and with `reference_a` swapped for `reference_b`. Green with
    "`mute`, `fabricate` and every `wrong_<id>` start from it, so ... must keep".
    """
    # The probes name the reference by its contract name, `reference_a`, not its file.
    reference = Path(REFERENCE_A).stem
    # The probes held, named in the clause that holds them.
    held = re.compile(
        r"\b(?:leave|keep)\b[^.;]*`mute`[^.;]*`fabricate`[^.;]*\blimits?\b"
        r"[^.;]*`wrong_<id>`[^.;]*\bbelow 1\.0\b"
    )

    def built_from(s: str) -> bool:
        # The three probes are named in the clause that says what they are built from,
        # not elsewhere in the sentence.
        clause = re.search(r"([^:;.]*?)\b(?:built|start|starts|made)\s+from\b", s)
        return bool(clause) and all(
            probe in clause.group(1) for probe in ("`mute`", "`fabricate`", "`wrong_<id>`")
        )

    assert any(
        f"`{reference}`" in s
        and built_from(s)
        and held.search(s)
        and not _negated(r"built\b|start\b|made\b|leave\b|keep\b", 1).search(s)
        for s in _sentences(fix_section())
    ), (
        "the fix section does not say that mute, fabricate and every wrong_<id> are built from "
        "reference_a, and that a changed reference_a must keep them within their limits"
    )
    can_turn = re.compile(
        rf"\b(?:any|every|each)\s+assertion\b[^.;:]*\bafter\s+a\s+change\s+to\s+`{reference}`"
        r"[^.;:]*\bcan\s+turn\b"
    )
    assert any(can_turn.search(s) for s in _sentences(fix_section())), (
        "the fix section does not say that after a change to reference_a every assertion must "
        "still be one the probes can turn"
    )


def test_the_instance_directory_exists_in_a_fix():
    """§2 says neither `04-instances/` nor the member's own instance directory
    exists when it is dispatched. In a fix both do: nothing is moved aside, and
    the member changes its instance where it is. So that sentence says "except in
    a fix". The clause deleted turns this red.
    """
    assert any(
        "04-instances/" in s
        and re.search(r"\bdispatched\b", s)
        and re.search(r"\bexcept in a fix\b", s)
        for s in _sentences(_section(1))
    ), "§2 says the instance directory does not exist when you are dispatched, and names no fix"
