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
# keeps it green. Each docstring names the probes it was measured with in a
# RUBRICA_SKILLS_DIR copy.

# A word that turns a statement around. "no" is not one of them: the rules say
# "no `task.json`" and "no `expected.json`", and a check that read "no" as a flip
# would turn red on the rule's own words.
_NOT = r"(?:\bnot\b|\bnever\b|n't\b)"

# One word between a negation and the word it turns: any run of non-space
# characters that does not end with a full stop, a semicolon or a colon.
_GAP = r"\S*[^\s.;:]\s+"

# A connective that turns a condition around: "unless it holds task.json".
_UNLESS = re.compile(r"\bunless\b|\bexcept\s+(?:when|if)\b", re.I)

# Words in front of a rule's verb that take the rule back: a negation, or "no
# need". "do not have to", "need not" and "it is not true that" hold a
# negation, so they count wherever they stand in front of the verb.
_WAIVED = re.compile(rf"{_NOT}|\bno\s+need\b", re.I)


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
    # them closed until questions 1 and 2 are answered. The world model stays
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
# reference plan read, and that is held too (_NO_PLAN). It is why the references
# stay closed until questions 1 and 2 are answered.
_PLAN = r"(?:(?:a|any|the|either|both|one)\s+)?reference\s+plans?\b"
# A word of absence that governs "reference plan" itself: "without", "no",
# "not ... any" or "before ... read", with only these words between them. So
# "without guessing, using a reference plan" and "with no other help than a
# reference plan" do not count, and "not without" turns it around.
_NO_PLAN = (
    rf"(?<!\bnot\s)(?<!\bnever\s)(?<!n't\s)\b(?:without|no)\s+(?:any\s+)?"
    r"(?:(?:knowledge\s+of|knowing|help\s+from|sight\s+of|having\s+(?:read|seen|opened|consulted)"
    rf"|reading|seeing|opening|looking\s+at|consulting)\s+)?{_PLAN}"
    rf"|{_NOT}\s+(?:knowing|reading|seeing|opening|consulting|using|having\s+(?:read|seen|opened))"
    r"\s+any\s+reference\s+plans?\b"
    r"|\b(?:before|prior\s+to)\s+(?:you\s+(?:have\s+)?|you've\s+)?"
    rf"(?:read|reading|seen|see|seeing|open|opened|opening|consult|consulting)\s+{_PLAN}"
    r"|\bbefore\s+(?:a|any|the|either)\s+reference\s+plans?\s+(?:is|are|has\s+been)\s+"
    r"(?:read|opened|seen)\b"
)
_QUESTION_WORDS: dict[str, tuple[tuple[str, ...], str]] = {
    "seed_implies": (
        (r"\bseed alone\b", r"\bimpl(?:y|ies)\b", _NO_PLAN),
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
      hold"), question 1's "without knowledge of a reference plan" turned to
      "with knowledge", the good answer swapped (question 2's given as
      `true`), or two items swapped turns this red. So does an absence word
      that governs another word ("without ignoring a reference plan",
      "without guessing, using a reference plan", "with no other help than a
      reference plan") or "not without". "without knowledge of" reworded to
      "with no knowledge of", "without having read", "without consulting" or
      "without knowledge of either reference plan" keeps it green;
    - the fourth item, and only it, says it is for a forbidden assertion only.
      "forbidden" swapped for "required", "only" dropped, or the clause moved to
      question 3 turns this red;
    - one sentence records the answers in `artifact_answers`, one entry for each
      assertion with its `assertion_id`;
    - §2's `artifact_answers` item says it is for an artifact instance. Its lead
      swapped to "a tool instance" turns this red.

    Rewording a question ("another correct output", "lists traceability more
    broadly", "only for a forbidden assertion"), a colon changed to a full stop,
    or a clarifying sentence added to an item keeps it green.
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


def test_the_references_stay_closed_until_questions_one_and_two_are_answered():
    """Question 1 asks whether the seed alone implies an assertion "without
    knowledge of a reference plan", and an adversary that has read a reference
    plan has that knowledge. So the artifact branch keeps the tool branch's
    ordering, with the two references in the oracle's place. Each check is
    narrow: the verb, its time word and what it waits for stand together, and
    nothing in front of the verb takes the rule back (_WAIVED).

    - the first paragraph of the artifact Method that names `reference_a.json`
      says, in the clause that names the references, that they wait for the
      third step: "stay closed until", "remain unopened until", "wait until"
      or "are not opened until" the third step, "are opened only after the
      second step", or "are read last". "need not stay closed", "do not have
      to stay closed", "stay open until", "stay closed until the first
      step", "are opened before", "are read, not opened, before", "are open
      from the start, and the verdict waits until", or ", or are read at
      once" added turns this red. A clarifying sentence added, or a "not" in
      another sentence, keeps it green;
    - the paragraph that tells the adversary to open the references comes after
      the one that tells it to answer questions 1 and 2. The two paragraphs
      swapped, the opening paragraph deleted, or "read" flipped to "never read"
      turns this red;
    - §1's paragraph on the references has a sentence that opens them only
      after questions 1 and 2 are answered: "Open them (only) after", "once"
      or "when you have answered questions 1 and 2", "Keep them closed until
      you have answered", "Wait until you have answered", or "Do not open them
      until" or "before you have answered". The paragraph deleted, "only
      after" turned to "before", "Open" flipped to "Never open", "questions 1
      and 2" cut to "question 1", "once" used as an adverb ("Read them once
      before you answer"), another event in between ("after you read the
      seed, before you answer", "right after you start"), a waiver in front
      ("You do not have to keep them closed until", "There is no need to wait
      until", "It is not true that"), or ", or open them at once" or ", or
      open them as soon as you start" added turns this red.

    "Now read" reworded to "Now open", "never before" or "never read them one
    moment earlier" added, or a clarifying sentence added, keeps it green.
    """
    paras = [_flat(p) for p in paragraphs(_artifact_method())]
    ref = re.escape(f"`{REFERENCE_A}`")
    named = rf"{ref}|{re.escape(f'`{REFERENCE_B}`')}"
    first = next((p for p in paras if re.search(ref, p)), None)
    assert first is not None, f"the artifact Method never names {REFERENCE_A}"
    # A word that keeps the references shut, a word that opens them, and what
    # the verb is done to.
    shut = r"(?:closed|shut|unopened|unread|sealed|wait|waits)\b"
    opened = r"(?:open|opens|opened|read|reads)\b"
    them = r"(?:them|both|the\s+references)\s+"
    # A sentence that also opens them early, or goes on with "or" or "but" to
    # open them, takes the rule back: "..., or open them at once", "..., or
    # open them as soon as you start". A "not" in front of the verb keeps the
    # rule ("but do not open them early").
    early = re.compile(
        rf"\b{opened}\s+(?:{them})?(?:at\s+once|now|first|right\s+away|straight\s+away"
        r"|immediately|from\s+the\s+start|early|earlier)\b",
        re.I,
    )
    anyway = re.compile(rf"\b(?:or|but)\s+(?:(?!{_NOT})\S+\s+){{0,3}}{opened}", re.I)

    def opens_early(sentence: str) -> bool:
        return bool(anyway.search(sentence)) or any(
            not re.search(rf"{_NOT}\s+(?:{_GAP}){{0,2}}$", sentence[: m.start()], re.I)
            for m in early.finditer(sentence)
        )

    # The Method waits for its third step, where question 3 is asked.
    third = r"(?:the\s+third\s+step|step\s+3|question\s+3)\b"
    second = r"(?:the\s+second\s+step|step\s+2|questions\s+1\s+and\s+2)\b"

    def waits(clause: str) -> bool:
        """A wait form, with nothing in front of it that takes it back.

        "until" alone is not one, since "stay open until" says the opposite.
        A shut word may not follow an opening word either: "are open from the
        start and the verdict waits until" is about the verdict.
        """
        for m in re.finditer(rf"\b{shut}\s+until\s+{third}", clause, re.I):
            before = clause[: m.start()]
            if not _WAIVED.search(before) and not re.search(rf"\b{opened}", before, re.I):
                return True
        for form in (
            rf"{_NOT}\s+(?:{_GAP}){{0,2}}{opened}\s+(?:until|before)\s+{third}",
            rf"\b{opened}\s+(?:{_GAP}){{0,1}}"
            rf"(?:only\s+(?:after|once)\s+{second}|only\s+then\b|last\b)",
        ):
            if any(
                not _WAIVED.search(clause[: m.start()]) for m in re.finditer(form, clause, re.I)
            ):
                return True
        return False

    clauses = [
        clause
        for sentence in _sentences(first)
        if not opens_early(sentence)
        for clause in sentence.split(",")
        if re.search(named, clause)
    ]
    assert any(waits(clause) for clause in clauses), (
        f"the first artifact Method paragraph to name {REFERENCE_A} does not say that it "
        f"stays closed until later:\n{first}"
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

    # §1 says it first, where the reads are listed. The time word comes right
    # after its verb, and "you have answered questions 1 and 2" comes right after
    # the time word, so no other event fits between them. "once" counts only in
    # "once you have answered", not as an adverb.
    q12 = r"questions?\s+1(?:,|\s+and)\s+2\b"
    answered = (
        rf"(?:(?:you\s+have|you've)\s+answered|you\s+answer)\s+{q12}"
        rf"|{q12}\s+(?:are|have\s+been)\s+answered\b"
    )
    open_after = rf"\b{opened}\s+{them}(?:only\s+)?(?:after|once|when)\s+(?:{answered})"
    shut_until = rf"\b{shut}\s+until\s+(?:{answered})"
    not_open_until = (
        rf"{_NOT}\s+(?:{_GAP}){{0,2}}{opened}\s+(?:{them})?(?:until|before)\s+(?:{answered})"
    )

    def says_wait(sentence: str) -> bool:
        if opens_early(sentence):
            return False
        for form in (open_after, shut_until, not_open_until):
            for m in re.finditer(form, sentence, re.I):
                before = sentence[: m.start()]
                if _WAIVED.search(before):
                    continue
                if form == shut_until and re.search(rf"\b{opened}", before, re.I):
                    continue
                return True
        return False

    sentences = [s for p in paragraphs(_section(0)) if re.search(ref, p) for s in _sentences(p)]
    assert any(says_wait(s) for s in sentences), (
        f"§1 does not say to open {REFERENCE_A} only after questions 1 and 2 are answered"
    )
