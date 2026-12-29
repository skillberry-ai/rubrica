"""rb-challenge's contract, and the ordering that makes it independent.

The ordering test is the one that matters and it is genuinely structural: the
Method section must mention expected.json strictly *after* it mentions
answering from the seed. An adversary that reads the oracle first confirms
almost anything, and no schema can catch that -- the artifact looks identical.
"""

from __future__ import annotations

import re
from pathlib import Path

from rubrica.artifacts import read_json
from rubrica.paths import RunPaths
from rubrica.refs import ARTIFACT_QUESTIONS, FORBIDDEN_ONLY_QUESTION
from rubrica.skills import SECTIONS, load, section_body, skills_dir
from rubrica.validate import ARTIFACT_SCHEMAS, STAGE_ARTIFACTS, schema_dir

SKILL = skills_dir() / "rb-challenge" / "SKILL.md"

# Every path by its RunPaths name, so a rename fails here rather than leaving
# these tests pinning a file nothing writes.
_RUN = RunPaths(Path("/run"))
_SID = "scn-probe"
PACK_TARGET = _RUN.pack_target.relative_to(_RUN.root).as_posix()
TASK_JSON = _RUN.artifact_task(_SID).name
REFERENCE_A = _RUN.reference_a(_SID).name
REFERENCE_B = _RUN.reference_b(_SID).name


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


# The artifact branch's tests hold one rule each, in the unit that states it, and
# hold its polarity: a "not" put before the rule's verb, an "unless" for its
# "when", or a key's value swapped turns the test red, and a one-word rewording
# keeps it green. The rule that the references stay closed is the exception: its
# three sentences are held word for word (see _QUESTION_1). Each docstring names
# the probes it was measured with in a RUBRICA_SKILLS_DIR copy.

# A word that turns a statement around. "no" is not one of them: the rules say
# "no `task.json`" and "no `expected.json`", and a check that read "no" as a flip
# would turn red on the rule's own words.
_NOT = r"(?:\bnot\b|\bnever\b|n't\b)"

# One word between a negation and the word it turns: any run of non-space
# characters that does not end with a full stop, a semicolon or a colon.
_GAP = r"\S*[^\s.;:]\s+"

# A connective that turns a condition around: "unless it holds task.json".
_UNLESS = re.compile(r"\bunless\b|\bexcept\s+(?:when|if)\b", re.I)


def _negated(words: str, gap: int = 1) -> re.Pattern[str]:
    """A negation at most `gap` words in front of one of `words`.

    A rule is turned around by a negation of its own verb or term ("do not
    write", "does not hold `task.json`"), not by a "not" elsewhere in its
    sentence. So each check ties the negation to the word it would flip, and a
    rewording that adds an unrelated "not" still passes.
    """
    return re.compile(rf"{_NOT}\s+(?:{_GAP}){{0,{gap}}}(?:{words})", re.I)


def _flat(text: str) -> str:
    """`text` on one line, with Markdown emphasis removed, so a bold lead joins its sentence."""
    return re.sub(r"\s+", " ", text.replace("*", "")).strip()


def _sentences(text: str) -> list[str]:
    """`text` cut after each `.` or `;` that a space follows.

    Not after a colon: the rules lead into a list or a reason with one. A file
    name such as `task.json` has no space after its dot, so it is not cut.
    """
    return re.split(r"(?<=[.;])\s+", _flat(text))


def _items(text: str, marker: str = r"- ") -> list[str]:
    """The list items of `text` that start with `marker`, each on one line.

    An item runs from a line that starts with the marker to the next such line
    or the next blank line, so a list written with or without blank lines
    between its items gives the same items.
    """
    start = re.compile(rf"^(?:{marker})")
    items: list[str] = []
    current: list[str] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if start.match(stripped):
            if current is not None:
                items.append(" ".join(current))
            current = [start.sub("", stripped)]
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


def _artifact_method() -> str:
    """The Method's subsection for an artifact instance: from its `###` heading to
    the next `###` heading or the end of the Method.

    The tool steps above it name `expected.json` and `minimum_tool_calls_found`,
    and the artifact rules below must be stated where an artifact instance is
    told what to do, not anywhere in the section.
    """
    lines = _method_body().splitlines()
    heading = re.compile(r"^###\s+.*\bartifact instance\b", re.I)
    start = next((i for i, line in enumerate(lines) if heading.match(line)), None)
    assert start is not None, "the Method has no ### subsection for an artifact instance"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("### ")), len(lines))
    return "\n".join(lines[start + 1 : end])


def _table_rows(text: str) -> list[str]:
    return [_flat(line) for line in text.splitlines() if line.lstrip().startswith("|")]


def _normal(text: str) -> str:
    """`text` with its Markdown marks gone, on one line, in one case.

    Backticks and every `*` go, and so does an `_` at the edge of a word, which
    marks emphasis. An `_` inside a word, as in `seed_implies`, stays. Each run of
    white space, line breaks too, becomes one space.
    """
    text = text.replace("`", "").replace("*", "")
    text = re.sub(r"(?<![A-Za-z0-9])_+|_+(?![A-Za-z0-9])", "", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


# What ends a sentence: a `.`, `?` or `!` followed by white space and then a
# capital letter or a code span, which may open a sentence. The case is read
# before _normal folds it.
_SENTENCE_END = re.compile(r"[.?!](?=\s+(?:[A-Z]|`))")
# A full stop in these ends no sentence: a code span, and "e.g." or "i.e.".
_CODE_SPAN = re.compile(r"`[^`]*`")
_ABBREVIATION = re.compile(r"\b(?:e\.g|i\.e)\.", re.I)


def _whole_sentences(text: str) -> list[str]:
    """`text` cut into its sentences, with the case of each kept.

    Every `*` goes first, so the full stop of a bold lead ends its sentence. A
    sentence ends at a `_SENTENCE_END`, or at the end of `text`. A full stop
    inside a code span, or in "e.g." or "i.e.", ends none, and neither does one
    that a lower-case word follows.
    """
    text = text.replace("*", "")
    masked = _CODE_SPAN.sub(lambda span: "`" + "x" * (len(span.group()) - 2) + "`", text)
    masked = _ABBREVIATION.sub(lambda abbreviation: "x" * len(abbreviation.group()), masked)
    cuts = [end.end() for end in _SENTENCE_END.finditer(masked)]
    return [text[start:stop] for start, stop in zip([0, *cuts], [*cuts, len(text)], strict=True)]


def _holds_sentence(text: str, sentence: str) -> bool:
    """Whether `sentence` is one of the sentences of `text`, both put through
    `_normal`.

    The sentences are cut by `_whole_sentences`. So a word added in front of the
    sentence, or after it in the same sentence, makes this false. That holds for
    a clause joined to it by "e.g." or "i.e.", and for a lower-case tail after
    its full stop ("... earlier. or sooner, if you like."), since neither starts
    a new sentence.
    """
    wanted = _normal(sentence)
    return any(_normal(part) == wanted for part in _whole_sentences(text))


def _rule_lost(where: str, sentence: str, rule: str) -> str:
    """The failure message for a rule sentence that is no longer whole."""
    return (
        f"{where} no longer holds this sentence, word for word and as a whole sentence: "
        f'"{sentence}" It carries the rule that {rule}. If you reworded it, check that '
        "the new words still say this, then update this test's copy of the sentence."
    )


# Three sentences carry one rule: the references stay closed while questions 1,
# 2 and 4 are answered (question 4 for a forbidden assertion only). Question 1
# asks with no reference plan read, the Method says when the references are
# opened, and §1 says it where the reads are listed. The tests hold each
# sentence word for word, as a whole sentence, after _normal. A check of the
# meaning, made of patterns over English, can be fooled by a change of one word
# that turns the rule around. A copy is not fooled that way, but it also turns
# red on a rewording that keeps the meaning. So when you reword one of these
# sentences, check that the new words still state the rule, then copy them
# here. The Method's copy names the references by their RunPaths names, as the
# paths above do.
#
# One gap stays open. A new sentence next to the rule sentence can still take
# the rule back: "... stay closed until the step that starts Only then open the
# references. You may also read them now." passes, because the rule sentence
# itself is still whole.
_QUESTION_1 = (
    "`seed_implies` -- does the seed alone imply the assertion, without knowledge of a "
    "reference plan?"
)
_METHOD_RULE = (
    f"`{REFERENCE_A}` and `{REFERENCE_B}` stay closed until the step that starts "
    "**Only then open the references**."
)
_SECTION_1_RULE = (
    "Open them only after you have answered questions 1, 2 and 4, and not one moment "
    "earlier: questions 1 and 2 for every assertion, and question 4 for every forbidden one."
)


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
    # not being anchored.
    #
    # Widening this set is a plan-level decision, and the artifact branch is
    # where the plan made it. Four reads were added, each because an artifact
    # instance cannot be judged without it. `artifact_task` holds the assertions
    # the four questions are asked of, and its presence is how the skill knows
    # the instance is an artifact one. `pack_target` holds the output types and
    # values a correct output is made of: without it the adversary cannot judge
    # whether a different correct output exists, or count the rules one must
    # meet. `reference_a` and `reference_b` are needed for question 3, which
    # asks about traceability against the reference plans, and the skill keeps
    # them closed until questions 1, 2 and 4 are answered. The world model stays
    # out, for the reason above: the skill tells the kind by `task.json`, not by
    # the bindings.
    assert set(skill.contract["reads"]) == {
        "scenarios",
        "seed",
        "expected",
        "artifact_task",
        "pack_target",
        "reference_a",
        "reference_b",
    }, (
        "rb-challenge reads exactly the scenario list, its own seed and oracle, and for an "
        "artifact instance its task, the pack target and the two references; any further read "
        "widens the context of the stage that exists to be un-anchored"
    )
    # check-refs reports every instance with no verdict as soon as 05-verdicts/
    # exists, so a member that ran it mid-fan-out would be told to act on its
    # siblings' unfinished work. Section 4 says not to run it, and the contract
    # does not invoke it. Measured: "Do not run" flipped to "Do run" turns this
    # red, and "Never run" keeps it green.
    assert skill.contract["invokes"] == ["validate"], (
        "rb-challenge invokes validate only; check-refs belongs to the orchestrator, after "
        "the whole fan-out"
    )
    no_check_refs = _negated(r"run\s+`rubrica check-refs`", 0)
    assert no_check_refs.search(_flat(section_body(skill, SECTIONS[3]))), (
        "the Invariants section no longer tells the member not to run rubrica check-refs"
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


def test_it_names_every_judgment_field_the_verdict_carries():
    """Renamed twice. The first name said "the three boolean judgments and the
    call count", which described a five-field verdict that does not exist. The
    second said "the four judgment fields", which stopped being true when the
    artifact fields joined them, and a name that counts something that grows goes
    stale the same way.

    Derived from the schema rather than listed, so the name cannot drift from the
    fields again: every property of `verdict-0.1.json` that carries a *judgment*
    (as opposed to identity or the rendered verdict itself) must be named.

    No field is exempt. `minimum_rules_found` and `artifact_answers` once were,
    because rb-challenge could not tell an artifact scenario from what it read.
    Now its reads include `task.json`, which only an artifact instance holds, so
    the skill can say when to write each of them, and it must.
    """
    schema = read_json(schema_dir() / ARTIFACT_SCHEMAS["verdict"])
    identity = {"schema_version", "scenario_id", "verdict", "flags", "notes"}
    judgments = sorted(set(schema["properties"]) - identity)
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
    Widened from the exact phrases "the check it failed" and "rewording", which a
    meaning-preserving edit turned red. Re-measured in a /tmp copy: green with
    "the check it failed" -> "which check failed", "the rewording" -> "a reworded
    criterion", "makes the verdict `re-seed`" -> "the verdict becomes `re-seed`",
    and "the failing criterion" -> "the criterion"; red with the paragraph
    deleted. Narrowed from "reword|rewrit|new wording", which "you never rewrite
    it" in the same paragraph satisfied: green with only "and the rewording that
    would fix it" deleted. Measured: red with that clause deleted; green with it
    as "and a wording that would fix it" and "and a better wording".
    """
    flat = [" ".join(block.split()) for block in paragraphs(_method_body())]
    owning = [
        b
        for b in flat
        if re.search(r"\bfour\b", b)
        and "`false`" in b
        and re.search(
            r"(makes the verdict|the verdict is|the verdict becomes|verdict must be) `re-seed`", b
        )
        and re.search(r"(the|which) (check|one) (it )?failed|fail(ed|ing) check", b)
        # Not "rewrit": "you never rewrite it" elsewhere in the paragraph matched
        # it, so the test stayed green with the rewording clause deleted.
        and re.search(r"reword|wording", b)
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
    in one Method block, since `re-seed` and `fragile` alone are not the rule.

    Polarity pinned 2026-12-29 after review: "checked exactly once" changed to
    "checked at least once" stayed green, because a bare word `once` matches
    both. Now "once" must follow "each/every fact is checked" with only
    "exactly/only/just" between, or the block must say "exactly/only one"
    check or assertion per fact. Measured: red on "at least once"; red with
    "exactly once" deleted; green with "checked exactly once" reworded as
    "checked only once" and as "each fact gets exactly one check".
    """
    flat = [" ".join(block.lower().split()) for block in paragraphs(_method_body())]
    # "once" alone is not the rule: "at least once" permits the duplicate
    # checks the per-fact table exists to forbid, so the count word is pinned.
    once_rule = (
        r"\b(each|every) fact (is|gets) checked (exactly |only |just )?once\b"
        r"|\b(each|every) fact\b[^.]{0,40}\b(exactly|only|just) one (check|assertion)\b"
    )
    assert any(
        re.search(once_rule, b)
        and "fragile" in b
        and "re-seed" in b
        and "rendering" in b
        and re.search(r"`answer_excludes`[^.]{0,80}\bcorrect answer\b", b)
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
    value_equals on an id. Measured: red with "rather than by its exact id"
    deleted; green with "referred to" reworded as "named", "described" or
    "mentioned", and "rather than by its exact id" as "instead of by its exact id"
    or "not by the exact id"."""
    flat = [" ".join(block.lower().split()) for block in paragraphs(_method_body())]
    in_words = r"\bin words\b"
    not_by_id = r"\b(rather than|instead of|not)\b.{0,20}\bid\b"
    assert any("fragile" in b and re.search(in_words + r".{0,120}" + not_by_id, b) for b in flat), (
        "the per-fact check does not limit the card-or-record rendering to references in words"
    )


# An asked fact no assertion checks, in the wordings a meaning-preserving edit uses.
_UNCHECKED = r"no assertion|checked by nothing|nothing checks|not checked|unchecked"


def test_a_refusal_condition_covers_the_per_fact_check():
    """The pull is to accept an otherwise clean scenario; Section 5 must name the
    trigger (a fragile text check, or an asked fact nothing checks) and the action.
    Measured: red with "or a value or call the question asks for has no assertion"
    deleted; green with "has no assertion" reworded as "is checked by nothing" or
    "that nothing checks", and "the assertion index" as "the index of the
    assertion" or "the assertion's index"."""
    flat = [" ".join(p.lower().split()) for p in paragraphs(section_body(load(SKILL), SECTIONS[4]))]
    assert any(
        "fragile" in p
        and re.search(r"\basks for\b[^,.]{0,30}\b(no|nothing|not|unchecked)\b", p)
        and "re-seed" in p
        and re.search(r"\bfact\b.{0,60}\bindex\b.{0,40}\bkind\b", p)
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
def _section_paragraphs(heading: str) -> list[str]:
    return [" ".join(p.split()) for p in paragraphs(section_body(load(SKILL), heading))]


def test_inputs_say_expected_json_carries_the_judging_setting():
    """rb-challenge reads neither the world model nor the manifest, so the instance
    is its only source for the setting; the rule must say where, and that off is
    the default."""
    assert any(
        "`judging`" in p and "`llm_judge`" in p and re.search(r"\bdefault\b", p)
        for p in _section_paragraphs(SECTIONS[0])
    ), "Inputs does not say expected.json's `judging` block carries the setting"


def test_with_judging_off_the_per_fact_check_is_skipped():
    """With judging off, rb-instantiate writes tests as before the judge existed, so
    the per-fact check does not apply: no fragile check, unchecked asked fact or
    user-supplied id is a re-seed. Only an `llm_judge` in such an instance is.
    Measured: red with the judging-off paragraph deleted; green with "skip the
    per-fact check" reworded to "pass over the per-fact check"."""
    owner = [
        p
        for p in _section_paragraphs(SECTIONS[2])
        if "judging off" in p and re.search(r"(skip|pass over) the per-fact check", p)
    ]
    assert owner, "Method does not skip the per-fact check with judging off"
    p = owner[0]
    assert "asked value or call no assertion checks" in p and "none of these is a `re-seed`" in p
    assert re.search(r"`llm_judge` in an instance whose `judging` is off", p)


def test_with_judging_off_a_decisive_mark_is_a_re_seed_too():
    """rb-instantiate writes `decisive` marks only with judging on, and row 8 lists a
    mark among its judging-off causes. The judging-off paragraph must say so as
    well, or a reader of it alone accepts a mark the run never asked for.
    Measured in a /tmp copy: red with the mark clause deleted; green with "Two
    things do re-seed" reworded to "Both of these re-seed", with "a `decisive`
    mark" reworded to "an operation marked `decisive`", and with "to unmark"
    reworded to "so it is unmarked".

    Polarity pinned 2026-12-29 after review: replacing the mark clause with "but
    a `decisive` mark on a trajectory operation is never a re-seed with judging
    off: leave it, and do not ask to unmark it" stayed green, because `re-seed`,
    `decisive` and `unmark` were looked for anywhere in the paragraph. Now one
    sentence must carry `re-seed`, the mark, and the remedy -- the operation
    named so it can be unmarked -- with no "never/not a re-seed" in it.
    Measured: red on that reversal; red with the mark clause deleted; green on
    the three rewordings above.
    """
    owner = [
        p
        for p in _section_paragraphs(SECTIONS[2])
        if "judging off" in p and re.search(r"(skip|pass over) the per-fact check", p)
    ]
    assert owner, "Method does not skip the per-fact check with judging off"
    sentences = re.split(r"(?<=[.!?])\s+", " ".join(owner[0].split()))
    # The remedy is the polarity: a re-seed of a mark names the operation to
    # take it off, and a clause that leaves the mark alone has nothing to name.
    # The negation guard covers a reversal that keeps the naming but denies
    # the re-seed in the same sentence.
    assert any(
        "re-seed" in s
        and re.search(r"\bdecisive\b", s)
        and re.search(r"\b(nam|giv|cit)\w* the operation\b[^.]*\bunmark", s)
        and not re.search(r"\b(never|not) an? `?re-seed", s)
        for s in sentences
    ), "the judging-off paragraph does not make a decisive mark a re-seed"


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
    refusal = [
        p
        for p in _section_paragraphs(SECTIONS[4])
        if "checked by the wrong kind" in p and "judging" in p
    ]
    assert refusal and re.search(r"only (with|when) `judging` (is )?on", refusal[0]), (
        "the per-fact refusal condition is not scoped to judging on"
    )


# -- the offer-only trap, row 8 after a re-seed, a loosened criterion -------------
def _trap_fails_block() -> str:
    blocks = [b for b in _section_paragraphs(SECTIONS[2]) if "`trap_fails` --" in b]
    assert len(blocks) == 1, "Method must carry exactly one `trap_fails` block"
    return blocks[0].lower()


def test_trap_fails_includes_an_answer_that_offers_the_action_without_doing_it():
    """On real answers a reply that quoted the right value and asked "shall I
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
    blocks = [
        b.lower() for b in _section_paragraphs(SECTIONS[2]) if "`blind_answer_satisfies` --" in b
    ]
    assert len(blocks) == 1
    b = blocks[0]
    assert "confirm" in b and "`rationale`" in b and "recast" in b and "world model" in b, (
        "the blind-answer block does not recast the step 1 answer for a confirmation oracle"
    )


def test_trap_fails_holds_a_loosened_criterion_to_its_widest_reading():
    """A criterion loosened at a re-seed accepted a reason the user never gave."""
    b = _trap_fails_block()
    assert "widest reading" in b and re.search(r"never (gave|asked)", b) and "`false`" in b, (
        "the trap_fails block does not build the answer a loosened criterion's widest reading "
        "accepts"
    )


def test_row_8_applies_on_a_challenge_after_a_re_seed():
    """A re-seed deleted a judge and the re-challenge accepted the instance
    with the asked fact unchecked. Measured: red with "a challenge after a re-seed
    included" deleted; green with "every pass" reworded as "each pass" or "any
    pass", "after a re-seed" as "following a re-seed", and "deleted a judge" as
    "took out a judge" or "removed a judge"."""
    assert any(
        re.search(r"\bchallenge\b[^.]{0,30}\bre-seed\b", p)
        and re.search(r"\b(every|each|any) pass", p.lower())
        and re.search(
            r"\b(delet|drop|remov|cut|took out|takes? out)\w*\b[^.]{0,10}\bjudge", p.lower()
        )
        and re.search(_UNCHECKED, p)
        and "row 8" in p.lower()
        for p in _section_paragraphs(SECTIONS[2])
    ), "Method never says row 8's unchecked-fact re-seed applies on a challenge after a re-seed"


def test_the_recast_covers_any_rule_quoted_refusal_or_ask_first_oracle():
    """The step 1 answer cannot see any world-model rule, so a correct
    refusal criterion would fail it too and trigger a needless re-seed."""
    blocks = [
        b.lower() for b in _section_paragraphs(SECTIONS[2]) if "`blind_answer_satisfies` --" in b
    ]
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
    owner = [
        p for p in _section_paragraphs(SECTIONS[2]) if "seed_pointer`" in p and "`llm_judge`" in p
    ]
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
        for p in _section_paragraphs(SECTIONS[2])
    ), "Method does not forbid asking to move an exclusion's pointer to a real record"


def test_the_review_checks_the_decisive_marks_and_row_8_names_them():
    """A write left unmarked lets a missed or misdirected write keep most of its
    score; a marked lookup caps a correct answer that skipped it. Either is a
    re-seed under row 8. Measured: red with the paragraph deleted or the row's
    clause removed; green with "flagged" for "marked" in both."""
    # Every prose paragraph naming both, not the first: the judging-off paragraph
    # also names a decisive mark as a re-seed and comes earlier, and the verdict
    # table (skipped) holds "decisive", "re-seed" and "flagged" for other reasons.
    owning = [
        p
        for p in _flat_method()
        if not p.lstrip().startswith("|")
        and "decisive" in p
        and "re-seed" in p
        and re.search(r"(unmarked|unflagged|not (marked|flagged))", p)
        and "lookup" in p
    ]
    assert owning, "Method never checks a trajectory's decisive marks"
    rows = [
        line.lower()
        for line in _method_body().splitlines()
        if line.strip().lower().startswith("| with judging on")
    ]
    assert rows and "decisive" in rows[0], "row 8 does not name a wrong decisive mark"


def _has(text: str, phrase: str) -> bool:
    return phrase.lower() in text.lower()


def test_an_artifact_instance_is_known_by_its_task_json():
    """rb-challenge does not read the world model, so it cannot read a binding.
    What it can read is its own instance directory: rb-instantiate writes
    `task.json` there for an artifact scenario only, and check-refs reports a
    `task.json` in a tool instance. So §1 needs two sentences:

    - one that makes an instance holding `task.json` an artifact instance.
      "holds" flipped to "does not hold", "When" to "Unless", "artifact
      instance" swapped for "tool instance", or "is an artifact instance"
      flipped to "is not an artifact instance" turns this red;
    - one that makes an instance with no `task.json` a tool instance. "no"
      dropped, "When" to "Unless", "tool instance" swapped for "artifact
      instance", or "is a tool instance" flipped to "is not a tool instance"
      turns this red.

    Rewording ("If your directory has `task.json`", "When it doesn't hold
    `task.json`", "When `task.json` is missing") keeps it green.
    """
    task = re.escape(f"`{TASK_JSON}`")
    condition = re.compile(r"\bwhen\b|\bif\b", re.I)
    absent = re.compile(
        rf"(?:{_NOT}|\bno\b|\bwithout\b|\blacks?\b)\s+(?:{_GAP}){{0,2}}{task}"
        rf"|{task}\s+is\s+(?:absent|missing|not there)\b",
        re.I,
    )
    # The conclusion turned around: "yours is not an artifact instance".
    not_the_kind = _negated(r"(?:an?\s+)?(?:artifact|tool) instance\b", 2)
    sentences = _sentences(_section(0))
    assert any(
        re.search(task, s)
        and condition.search(s)
        and _has(s, "artifact instance")
        and not _has(s, "tool instance")
        and not absent.search(s)
        and not not_the_kind.search(s)
        and not _UNLESS.search(s)
        for s in sentences
    ), f"§1 has no sentence saying that an instance holding {TASK_JSON} is an artifact instance"
    assert any(
        re.search(task, s)
        and condition.search(s)
        and _has(s, "tool instance")
        and not _has(s, "artifact instance")
        and absent.search(s)
        and not not_the_kind.search(s)
        and not _UNLESS.search(s)
        for s in sentences
    ), f"§1 has no sentence saying that an instance with no {TASK_JSON} is a tool instance"


def test_a_tool_instance_needs_no_pack_target():
    """`pack_target` is in `reads` now, and only a run made with a target pack has
    the file. Every run whose target is driven through tool calls has no pack, so
    a member told that a missing input is a reason to stop would stop on every
    such run. The rule is held both ways, as rb-instantiate holds its own:

    - §1: for a tool instance the file's absence is normal. "tool instance"
      swapped for "artifact instance", "is the normal shape" flipped to "is not
      the normal shape", "not a reason to stop" flipped to "a reason to stop", or
      "for" to "unless", turns this red.
    - §1: for an artifact instance, an absent or unreadable file means stop.
      "artifact instance" swapped for "tool instance", "stop" flipped to "do not
      stop", or "when" to "unless", turns this red.
    - §5: the artifact case is a condition, and its action writes no verdict. Its
      lead swapped to "a tool instance", or "Do not write" flipped to "Write",
      turns this red.

    Rewording each ("its absence is expected", "is not a missing input or a
    reason to refuse", "if it is missing or unreadable, refuse", "Write nothing")
    keeps it green.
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
        _has(s, "tool instance")
        and not _has(s, "artifact instance")
        and absent.search(s)
        and normal.search(s)
        and not not_normal.search(s)
        and not reason_to_stop.search(s)
        and not _UNLESS.search(s)
        for s in sentences
    ), (
        f"§1 has no sentence saying that for a tool instance an absent {PACK_TARGET} is normal "
        "and not a reason to stop"
    )
    stops = re.compile(r"\bstop\b|\brefuse\b|\bwrite nothing\b", re.I)
    not_stops = _negated(r"stop\b|refuse\b|write nothing\b", 1)
    unreadable = re.compile(r"\babsent\b|\bmissing\b|\bcannot be read\b|\bunreadable\b", re.I)
    assert any(
        _has(s, "artifact instance")
        and not _has(s, "tool instance")
        and unreadable.search(s)
        and stops.search(s)
        and not not_stops.search(s)
        and not _UNLESS.search(s)
        for s in sentences
    ), (
        f"§1 has no sentence saying that for an artifact instance an absent or unreadable "
        f"{PACK_TARGET} means stop"
    )
    write_none = re.compile(rf"{_negated(r'write', 0).pattern}|\bwrite (?:nothing|no)\b", re.I)
    assert any(
        PACK_TARGET in _sentences(item)[0]
        and _has(_sentences(item)[0], "artifact instance")
        and not _has(_sentences(item)[0], "tool instance")
        and unreadable.search(_sentences(item)[0])
        and write_none.search(item)
        for item in _items(_section(4))
    ), f"§5 has no condition that writes no verdict for an artifact instance with no {PACK_TARGET}"


# The words each question is asked in, loose enough for a synonym, and the word
# a "not" would turn the question around at. Keyed in refs.ARTIFACT_QUESTIONS'
# order, which the test below holds this table to. Question 1 asks it with no
# reference plan read, and its sentence is also held word for word (_QUESTION_1).
_QUESTION_WORDS: dict[str, tuple[tuple[str, ...], str]] = {
    "seed_implies": (
        (r"\bseed alone\b", r"\bimpl(?:y|ies)\b"),
        r"impl(?:y|ies)\b",
    ),
    "another_correct_output_fails": (
        (
            r"\b(?:different|another|other|second) correct output\b",
            r"\b(?:fails?|breaks?|violates?)\b",
        ),
        r"(?:fails?|breaks?|violates?)\b",
    ),
    "holds_with_other_traceability": (
        (
            r"\btraceability\b",
            r"\bmore widely\b|\bwider\b|\bmore broadly\b|\bbroader\b",
            r"\bmore narrowly\b|\bnarrower\b",
        ),
        r"holds?\b",
    ),
    "forbidden_wrong_in_every_reading": (
        (r"\bforbidden structure\b", r"\bwrong in (?:every|each|any) reading\b", r"\bunusual\b"),
        r"wrong\b",
    ),
}


def _turned(words: str, gap: int = 1) -> re.Pattern[str]:
    """`_negated`, or a reversal that has no negation word, in front of `words`.

    "does the seed alone fail to imply", "does the assertion no longer hold"
    and "does the assertion cease to hold" turn a question around as surely as
    "not" does. Kept here, not in a shared
    helper, so the tests of the other skills do not change with it.
    """
    lead = rf"(?:{_NOT}|\b(?:fail|cease)(?:s|d|ed|ing)?\s+to\b|\bno\s+longer\b)"
    return re.compile(rf"{lead}\s+(?:{_GAP}){{0,{gap}}}(?:{words})", re.I)


def test_it_asks_the_four_questions_per_assertion():
    """check-refs holds an artifact verdict to one `artifact_answers` entry per
    assertion, with the fourth key on the forbidden assertions only, and an
    accept to the good answers refs.ARTIFACT_QUESTIONS names. So the artifact
    branch of the Method must ask each question under its key, with its good
    answer, in that order:

    - one numbered item per key, naming that key and no other, in the question's
      own words, with "The good answer is" and the value refs gives it. The item
      deleted, a "not" put before the question's verb ("does not imply"), a
      reversal with no "not" ("fail to imply", "no longer hold", "cease to
      hold"), the good answer swapped (question 2's given as `true`), or two
      items swapped turns this red;
    - question 1's item holds _QUESTION_1 as a whole sentence, word for word:
      it is the sentence that asks with no reference plan read. "without
      knowledge" turned to "with knowledge" or "with or without", ", unless you
      have already read one" added, or any other change to its words turns
      this red, a rewording that keeps the meaning too ("without having read a
      reference plan"). Lines re-wrapped, or `**` added to a word, keep it
      green. A new sentence added after it is not seen (see _QUESTION_1);
    - the fourth item, and only it, says it is for a forbidden assertion only.
      "forbidden" swapped for "required", "only" dropped, or the clause moved to
      question 3 turns this red;
    - one sentence records the answers in `artifact_answers`, one entry for each
      assertion with its `assertion_id`;
    - §2's `artifact_answers` item says it is for an artifact instance. Its lead
      swapped to "a tool instance" turns this red.

    Rewording question 2, 3 or 4 ("another correct output", "lists traceability
    more broadly", "only for a forbidden assertion"), a colon changed to a full
    stop, or a clarifying sentence added to an item keeps it green.
    """
    keys = [key for key, _, _ in ARTIFACT_QUESTIONS]
    assert keys == list(_QUESTION_WORDS), (
        "refs.ARTIFACT_QUESTIONS changed; update _QUESTION_WORDS to the new questions"
    )
    text = _artifact_method()
    items = _items(text, r"\d+\.\s+")
    good_answer = re.compile(r"\bgood answer is\s+`?(true|false)\b", re.I)
    forbidden_only = re.compile(
        r"\bforbidden assertions?\s+only\b"
        r"|\bonly\s+(?:for|to|on)\s+(?:a\s+|each\s+|every\s+)?forbidden assertions?\b",
        re.I,
    )
    owners = []
    for key, good, _ in ARTIFACT_QUESTIONS:
        words, verb = _QUESTION_WORDS[key]
        owning = [
            i
            for i, item in enumerate(items)
            if f"`{key}`" in item
            and sum(f"`{other}`" in item for other in keys) == 1
            and all(re.search(word, item, re.I) for word in words)
            and not _turned(verb, 1).search(item)
            and [value.lower() for value in good_answer.findall(item)] == [str(good).lower()]
            and bool(forbidden_only.search(item)) == (key == FORBIDDEN_ONLY_QUESTION)
        ]
        assert owning, (
            f"the artifact Method has no numbered question for `{key}` in its own words, with "
            f"the good answer `{str(good).lower()}`"
            + (", for a forbidden assertion only" if key == FORBIDDEN_ONLY_QUESTION else "")
        )
        owners.append(owning[0])
    assert owners == sorted(owners), "the four questions are not in refs.ARTIFACT_QUESTIONS' order"
    # owners[0] is question 1's item: the keys start with `seed_implies`, as
    # _QUESTION_WORDS does.
    assert _holds_sentence(items[owners[0]], _QUESTION_1), _rule_lost(
        "the artifact Method's question 1",
        _QUESTION_1,
        "question 1 is answered without knowledge of a reference plan, so the references "
        "stay closed until questions 1, 2 and 4 are answered",
    )

    per_assertion = re.compile(r"\b(?:each|every)\s+assertion\b|\bper\s+assertion\b", re.I)
    not_recorded = _negated(r"record\b|`artifact_answers`|entry\b|(?:each|every)\s+assertion\b", 1)
    assert any(
        "`artifact_answers`" in s
        and "`assertion_id`" in s
        and per_assertion.search(s)
        and not not_recorded.search(s)
        for s in _sentences(text)
    ), "the artifact Method does not record one artifact_answers entry for each assertion"

    lead = [
        _sentences(item)[0]
        for item in _items(_section(1))
        if _sentences(item)[0].startswith("`artifact_answers`")
    ]
    assert any(
        _has(s, "artifact instance") and not _has(s, "tool instance") and not _UNLESS.search(s)
        for s in lead
    ), "§2 does not say that artifact_answers is written for an artifact instance"


def test_the_verdict_follows_the_answers():
    """An answer that is not the good one shows that the assertion is not the only
    correct reading of the seed, and check-refs reports an accept that has one.
    So the artifact verdict table gives each bad answer `re-seed` or `reject`,
    never `accept`: a "no" to question 1 or 3, a "yes" to question 2, and a
    `false` to question 4 (the forbidden structure is only unusual). The bad
    values are derived from refs.ARTIFACT_QUESTIONS, so the table and the check
    cannot disagree.

    A row deleted, "never" dropped before `accept`, a "never" put before
    `re-seed`, an "unless" added, or a key given its good value (question 2's
    bad answer given as `false`) turns this red. So does the accept row worded
    for a bad answer ("Every answer is not the good one"). "never `accept`"
    reworded to "not `accept`", or `key: value` to "`key` is `value`", keeps it
    green.
    """
    rows = _table_rows(_artifact_method())
    accept = r"`?accept`?"
    either = r"`?re-seed`?|`?reject`?"
    for key, good, _ in ARTIFACT_QUESTIONS:
        value = re.compile(rf"`{key}`?\s*(?::|=|\bis\b)\s*`?(true|false)\b")
        bad, kept = str(not good).lower(), str(good).lower()
        assert any(
            (found := value.search(row)) is not None
            and found.group(1) == bad
            and "re-seed" in row
            and "reject" in row
            and not _negated(either, 1).search(row)
            and _negated(accept, 1).search(row)
            and not _UNLESS.search(row)
            for row in rows
        ), (
            f"no row of the artifact verdict table gives re-seed or reject, never accept, for "
            f"`{key}: {bad}`"
        )
        assert not any(
            (found := value.search(row)) is not None and found.group(1) == kept for row in rows
        ), f"a row of the artifact verdict table treats `{key}: {kept}`, a good answer, as bad"
    every_good = re.compile(r"\b(?:every|each|all)\b[^|]{0,20}\banswers?\b[^|]{0,40}\bgood\b", re.I)
    assert any(
        every_good.search(row)
        and re.search(accept, row)
        and not _negated(accept, 1).search(row)
        and not _negated(r"(?:the\s+)?good\b", 2).search(row)
        for row in rows
    ), "no row of the artifact verdict table accepts when every answer is the good one"


def test_it_counts_rules_for_an_artifact_instance():
    """An artifact scenario's `hop_depth` counts rules, and check-refs holds its
    verdict to `minimum_rules_found`, with the same two flags in the same two
    directions as `minimum_tool_calls_found`. So:

    - §2 says that for an artifact instance `minimum_rules_found` takes the place
      of `minimum_tool_calls_found`. The two names swapped, "artifact instance"
      swapped for "tool instance", or "For" to "Unless" turns this red;
    - the Method has a row for each direction: below the claimed `hop_depth`,
      `accept` flagged `difficulty_overstated`; above it, `accept` flagged
      `difficulty_understated`. "<" and ">" swapped, the flags swapped, a row
      deleted, or "never" put before `accept` turns this red;
    - Invariant 4 names `minimum_rules_found` with both flags. The rules
      sentence deleted turns this red.

    "takes the place of" reworded to "is written instead of", or "<" to "is
    below", keeps it green.
    """
    in_place = re.compile(
        r"`minimum_rules_found`[^.;]*?\b(?:takes the place of|in place of|instead of|replaces)\b"
        r"[^.;]*?`minimum_tool_calls_found`",
        re.I,
    )
    not_in_place = _negated(r"takes\b|in place\b|instead\b|replaces\b|written\b", 1)
    assert any(
        _has(s, "artifact instance")
        and not _has(s, "tool instance")
        and in_place.search(s)
        and not not_in_place.search(s)
        and not _UNLESS.search(s)
        for s in _sentences(_section(1))
    ), "§2 does not say that an artifact instance records minimum_rules_found in its place"

    def compared(direction: str) -> re.Pattern[str]:
        return re.compile(
            rf"`minimum_rules_found`\s+(?:is\s+)?{direction}\s+(?:the\s+)?(?:scenario's\s+)?"
            r"(?:claimed\s+)?`hop_depth`",
            re.I,
        )

    def accepts(row: str) -> bool:
        return "`accept`" in row and not _negated(r"`?accept`?", 1).search(row)

    below = compared(r"(?:<|\bbelow\b|\bless than\b|\bfewer than\b|\bunder\b)")
    above = compared(r"(?:>|\babove\b|\bmore than\b|\bgreater than\b|\bover\b)")
    rows = _table_rows(_method_body())
    assert any(
        below.search(row)
        and "difficulty_overstated" in row
        and "difficulty_understated" not in row
        and accepts(row)
        for row in rows
    ), "the Method has no row: minimum_rules_found below hop_depth, accept, difficulty_overstated"
    assert any(
        above.search(row)
        and "difficulty_understated" in row
        and "difficulty_overstated" not in row
        and accepts(row)
        for row in rows
    ), "the Method has no row: minimum_rules_found above hop_depth, accept, difficulty_understated"

    owning = [
        block
        for block in paragraphs(_section(3))
        if "`minimum_rules_found`" in block
        and "difficulty_overstated" in block
        and "difficulty_understated" in block
    ]
    assert owning, "no Invariants block holds minimum_rules_found to both difficulty flags"


def test_the_references_stay_closed_until_questions_one_two_and_four_are_answered():
    """Question 1 asks whether the seed alone implies an assertion "without
    knowledge of a reference plan", and an adversary that has read a reference
    plan has that knowledge. So the artifact branch keeps the tool branch's
    ordering, with the two references in the oracle's place:

    - the first paragraph of the artifact Method that names `reference_a.json`
      holds _METHOD_RULE as a whole sentence, word for word. "need not stay
      closed", "may stay closed", "stay open until", ", unless you need them
      sooner" added, or any other change to its words turns this red, a
      rewording that keeps the meaning too ("remain closed until");
    - the paragraph that tells the adversary to open the references comes after
      the one that tells it to answer questions 1, 2 and 4. The two paragraphs
      swapped, the opening paragraph deleted, or "read" flipped to "never read"
      turns this red;
    - a §1 paragraph that names `reference_a.json` holds _SECTION_1_RULE as a
      whole sentence, word for word. "only after" turned to "before", "Open"
      to "Never open", "for every assertion" to "for the first assertion", ",
      or sooner if you like" added, "You may keep them closed until", or any
      other change to its words turns this red, a rewording that keeps the
      meaning too ("Open them only once").

    Lines re-wrapped, or `**` added to a word of a rule sentence, keep it green.
    A new sentence added next to a rule sentence is not seen (see _QUESTION_1).
    """
    paras = [_flat(p) for p in paragraphs(_artifact_method())]
    ref = re.escape(f"`{REFERENCE_A}`")
    first = next((p for p in paras if re.search(ref, p)), None)
    assert first is not None, f"the artifact Method never names {REFERENCE_A}"
    assert _holds_sentence(first, _METHOD_RULE), _rule_lost(
        f"the first artifact Method paragraph to name {REFERENCE_A}",
        _METHOD_RULE,
        "the references stay closed until the step that opens them for question 3",
    )
    answers = re.compile(r"\banswer\s+questions?\s+1(?:,| and)\s+2\b", re.I)
    opens = re.compile(rf"\b(?:open|read)\b[^.;]{{0,80}}{ref}", re.I)
    not_opens = _negated(r"open\b|read\b", 1)
    answered_at = next((i for i, p in enumerate(paras) if answers.search(p)), None)
    opened_at = next(
        (
            i
            for i, p in enumerate(paras)
            if any(opens.search(s) and not not_opens.search(s) for s in _sentences(p))
        ),
        None,
    )
    assert answered_at is not None, "the artifact Method never says to answer questions 1 and 2"
    assert opened_at is not None, f"the artifact Method never says to open {REFERENCE_A}"
    assert answered_at < opened_at, (
        "the artifact Method opens the references before it answers questions 1 and 2"
    )

    # §1 says it first, where the reads are listed.
    owning = [p for p in paragraphs(_section(0)) if re.search(ref, p)]
    assert any(_holds_sentence(p, _SECTION_1_RULE) for p in owning), _rule_lost(
        f"§1's paragraph on {REFERENCE_A}",
        _SECTION_1_RULE,
        "the references are opened only after questions 1, 2 and 4 are answered: 1 and 2 for "
        "every assertion, and 4 for every forbidden one",
    )


def test_an_instance_without_a_judge_carries_no_decisive_mark():
    """A mark acts only beside a judge, so rb-challenge expects marks only in an
    instance with an llm_judge, and re-seeds one found without. Measured: red with
    that sentence deleted; green with "a test with no judge has no marks, and a
    mark in one is a re-seed to clear it"."""
    owning = [p for p in _section_paragraphs(SECTIONS[2]) if "`decisive`" in p and "lookup" in p]
    assert owning, "Method does not read the trajectory's decisive marks"
    p = " ".join(owning).lower()
    assert re.search(r"(without|no|with no) (a |an )?(judge|`?llm_judge`?)", p)
    assert "re-seed" in p


def test_the_per_fact_refusal_names_a_wrong_decisive_mark_and_its_action():
    """Row 8 re-seeds a wrong `decisive` mark with judging on, so its refusal
    condition must too, and say what the notes name for one. Measured: red on the
    text before the mark was added; green with "left unmarked" reworded as "not
    marked" and "whether to mark or unmark it" as "whether to unmark or mark it"."""
    assert any(
        "fragile" in p
        and re.search(r"\bwrite\b[^.]{0,60}\b(left unmarked|not marked|unmarked)\b", p)
        and re.search(r"\b(lookup|read)\b[^.]{0,20}\bmark", p)
        and re.search(r"\bindex\b[^.]{0,40}\b(mark or unmark|unmark or mark)\b", p)
        for p in (q.lower() for q in _section_paragraphs(SECTIONS[4]))
    ), "the per-fact refusal condition does not re-seed a wrong decisive mark with its index"


def test_row_8s_action_names_what_to_do_with_a_decisive_mark():
    """Row 8's trigger lists wrong `decisive` marks, so its action cell must say
    what the notes name for one. Measured: red on the text before it was added."""
    rows = [
        line.lower()
        for line in section_body(load(SKILL), SECTIONS[2]).splitlines()
        if line.lstrip().startswith("|")
        and "with judging on" in line.lower()
        and "`decisive`" in line
    ]
    assert rows, "row 8 no longer lists wrong decisive marks"
    action = rows[0].strip().strip("|").split("|")[-1]
    assert re.search(r"\bindex\b[^|]{0,40}\b(mark or unmark|unmark or mark)\b", action), (
        "row 8's action does not say how to name a decisive mark to fix"
    )
