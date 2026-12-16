"""The reconcile family's contracts, and the rules each pass now owns.

One module over the family rather than seven, because most of what is checked
here is a property of the *split*: every pass reads all of 01-claims/, no pass
reads 01-world-model.json, and the enumerations that used to be complete in one
prompt must still be complete in whichever pass inherited them.

Every prose assertion is scoped with `section_body`, and asserts co-occurrence
inside the section that owns the rule. `load()` sets `body` to the entire file
text and the five headings are mandatory, so a substring check against `body` is
satisfied by the frontmatter `description:` line, by the contract block, or by
any other section -- roughly nineteen assertions in this repository were
measured satisfiable that way before the convention changed.

**Probe both directions, and expect the green one to be where the fragility is.**
CLAUDE.md requires both; what this module has measured is which half actually
finds things. Deleting the prose a predicate claims to check finds *vacuity* --
the failure everybody anticipates, and the one a careful author rarely ships.
Rewording it meaning-preservingly finds *over-pinning*, and that is the failure
this repository keeps taking: 399dba5 fixed two phrase pins that broke on an
innocuous reformat, and the round that closed the gap about the run
(docs/design/findings.md) added three more, every one of them green under deletion
probing first. Two of those three were two-way alternations
that a single honest reword emptied, and the third -- the §3 restriction below --
was a window assertion that a *neighbouring sentence* satisfied, so deleting the
rule it named left it green. The rule that follows: a predicate is not measured
until at least one meaning-preserving reword of the prose it pins has been run
against it, and an alternation of two is a hypothesis about which words survive a
reword rather than a finding about it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from rubrica.artifacts import read_json
from rubrica.paths import STAGES, RunPaths
from rubrica.skills import SECTIONS, SKILL_PREFIX, load, section_body, skills_dir
from rubrica.validate import ARTIFACT_SCHEMAS, STAGE_ARTIFACTS, schema_dir

# Derived from STAGES, not restated: a pass added to the family joins this
# parametrization without anyone remembering to edit a list, which is the same
# reasoning skills.expected_skill_names() rests on. reconcile-seal is excluded
# because it is code -- it has no skill file to read.
FAMILY = tuple(s for s in STAGES if s.startswith("reconcile-") and s != "reconcile-seal")


def _skill(stage: str):
    return load(skills_dir() / f"{SKILL_PREFIX}{stage}" / "SKILL.md")


def _flat(stage: str, heading: str) -> str:
    """One section, lowercased with runs of whitespace collapsed.

    Normalised because a pure rewrap changes no words and must not flip a test:
    measured once that rewrapping a paragraph at width 60 split "becomes an
    entity" across a line boundary and turned an assertion red.
    """
    return " ".join(section_body(_skill(stage), heading).lower().split())


def _bullets(stage: str, heading: str) -> list[str]:
    """One entry per top-level `- ` bullet in a section, each flattened like _flat.

    A continuation line joins the bullet above it, so a wrapped bullet is one
    entry rather than several. Anything before the first bullet -- a section's
    intro paragraph -- is deliberately dropped: this exists to scope an assertion
    to the condition that owns a rule, and an intro is owned by none of them.
    """
    out: list[str] = []
    for line in section_body(_skill(stage), heading).splitlines():
        if line.startswith("- "):
            out.append(line)
        elif out:
            out[-1] += " " + line
    return [" ".join(bullet.lower().split()) for bullet in out]


def _bullet_carrying(stage: str, heading: str, *keys: str) -> str:
    """The one bullet in a section carrying any of `keys`, flattened.

    Asserting inside one bullet rather than over a whole section is what makes a
    §5 assertion mean something: `assert "guess" in refusals` is satisfied by any
    of five sibling conditions, so a rule deleted from the one that owns it stays
    green. The exactly-one check is part of the instrument -- a key that matches
    two bullets is not a locator, and one that matches none means the rule is gone
    rather than that the test should quietly pass.
    """
    found = [bullet for bullet in _bullets(stage, heading) if any(k in bullet for k in keys)]
    assert len(found) == 1, (
        f"{keys} locates {len(found)} bullet(s) in {stage}'s {heading}, not one: {found}"
    )
    return found[0]


def _paragraphs(stage: str, heading: str) -> list[str]:
    """One entry per blank-line-delimited prose block in a section, each flattened.

    Blocks that open a `- ` bullet or a `N. ` numbered step are dropped: those
    belong to `_bullets` and to a Method's steps, and folding them in would give
    `_paragraph_carrying` two kinds of thing to disambiguate between. A step's
    *continuation* paragraph is not dropped -- it opens with neither marker -- so a
    locator still has to be distinctive enough to pass the exactly-one check
    below. That is not slack: `reconcile-gaps` says "you are not editing another
    pass's artifact" inside one such continuation, which is why the write bound is
    located on the shape it forbids rather than on the tool names it recommends.
    """
    out: list[str] = []
    for block in re.split(r"\n[ \t]*\n", section_body(_skill(stage), heading)):
        first = block.strip().split("\n")[0] if block.strip() else ""
        if not first or first.startswith("- ") or re.match(r"\d+\. ", first):
            continue
        out.append(" ".join(block.lower().split()))
    return out


def _paragraph_carrying(stage: str, heading: str, *keys: str) -> str:
    """The one paragraph in a section carrying any of `keys`, flattened.

    `_bullet_carrying`'s argument, one scope up: a rule that lives in a paragraph
    has to be asserted against that paragraph, because a section-scoped predicate
    is satisfied by any sibling paragraph and stays green when the rule is deleted.
    """
    found = [para for para in _paragraphs(stage, heading) if any(k in para for k in keys)]
    assert len(found) == 1, (
        f"{keys} locates {len(found)} paragraph(s) in {stage}'s {heading}, not one: {found}"
    )
    return found[0]


def _world_schema():
    return read_json(schema_dir() / ARTIFACT_SCHEMAS["world-model"])


def test_the_family_is_exactly_the_stages_between_extract_and_propose_batches():
    """Guards the derivation above, and the ordering the passes that have a real
    dependency depend on: outcomes quantifies over capabilities' output, entities
    and goals read the partials above them, gaps audits all of them, and the seal
    runs last. A reordering among those is a real change to what each pass can
    read, not a cosmetic one.

    `reconcile-services` is pinned here on a different footing, and this docstring
    must not be read as giving it a dependency it does not have *upward*: it reads
    no partial, and every claims file exists the moment `extract` finishes, so
    nothing above it constrains the slot. Its readers below do -- both
    `synthesise-interfaces` and the seal read the part it writes, the seal folding
    it into the world model's optional `services` field -- so it cannot sort after
    either. The comment beside it in `paths.STAGES` says exactly that, and the two
    must not disagree. What the position pins beyond that window is the
    *documentation*: STAGES is the on-disk numbering and both generated drawings
    render it in order, so moving it silently would redraw the family.

    `synthesise-interfaces` is in the slice and is **not** in `FAMILY`: it is code,
    it has no skill, and it merges nothing -- it derives one OpenAPI document per
    service from `01-services.json`. Its position is a dependency for the same
    reason, one step further: it reads the part the pass before it writes.
    """
    assert STAGES[STAGES.index("extract") + 1 : STAGES.index("propose-batches")] == (
        "reconcile-subjects",
        "reconcile-contradict",
        "reconcile-capabilities",
        "reconcile-outcomes",
        "reconcile-entities",
        "reconcile-goals",
        "reconcile-gaps",
        "reconcile-services",
        "synthesise-interfaces",
        "reconcile-seal",
    )


@pytest.mark.parametrize("stage", FAMILY)
def test_the_contract_matches_the_stage_gate(stage):
    skill = _skill(stage)
    assert skill.contract["stage"] == stage
    assert set(skill.contract["schemas"]) == set(STAGE_ARTIFACTS[stage])


@pytest.mark.parametrize("stage", FAMILY)
def test_it_has_the_five_sections(stage):
    assert all(section in _skill(stage).headings for section in SECTIONS)


@pytest.mark.parametrize("stage", FAMILY)
def test_every_pass_reads_the_whole_claims_directory(stage):
    """The barrier property, and the reason the split is safe. The family is cut
    on *output*: a pass declaring a single claims file would be a fan-out member
    over the evidence, and a contradiction spanning two inputs would then be
    invisible to every one of them.
    """
    assert "claims_dir" in _skill(stage).contract["reads"]


@pytest.mark.parametrize("stage", FAMILY)
def test_no_pass_declares_the_world_model_and_the_prose_says_so(stage):
    """The single-pass prohibition on rereading your own last answer, rewritten
    for a sequence. A later pass reading an earlier pass's partial *is* the
    design, so what survives is narrower: nobody reads the assembled answer, and
    a re-dispatched pass does not reread its own output instead of the claims.
    """
    reads = _skill(stage).contract["reads"]
    assert "world_model" not in reads
    inputs = _flat(stage, "1. Inputs")
    assert "no pass reads `01-world-model.json`" in inputs
    assert "does not read its own previous output" in inputs


# The passes that could settle a disagreement, and so must carry the rule that a
# resolution may rest only on what the claims establish. Not every pass in the
# family: subjects writes no resolution and has nowhere to put one, and goals and
# gaps are held to the narrower constraint that an unresolved contradiction is
# not theirs to settle.
RESOLVERS = (
    "reconcile-contradict",
    "reconcile-capabilities",
    "reconcile-outcomes",
    "reconcile-entities",
)


@pytest.mark.parametrize("stage", RESOLVERS)
def test_the_resolvers_forbid_convention_standing_in_for_evidence(stage):
    """The rule with the sharpest tell in the whole design: convention reasoning
    would have produced the same answer even if the losing claim had never been
    extracted, which is what distinguishes it from a resolution the claim set
    actually earned. Carried unchanged from the superseded single-pass stage,
    worked example included, into every pass that could settle a disagreement.
    """
    inputs = _flat(stage, "1. Inputs")
    assert 'a system "like this" usually does' in inputs
    assert "get_ticket" in inputs
    assert "even if `notes.md` had never been extracted at all" in inputs


# The passes that own a claim kind and therefore carry an inputs_seen
# accounting. Derived from the schema rather than restated: a part schema that
# gains the field joins this parametrization without anyone editing a literal.
OWNING = tuple(
    stage
    for stage in FAMILY
    if "inputs_seen"
    in read_json(schema_dir() / ARTIFACT_SCHEMAS[STAGE_ARTIFACTS[stage][0]]).get("properties", {})
)


# The complement, derived so it cannot drift from OWNING: these passes have no
# field in which a partial read could be recorded, which is why the reading bound
# below says so to them and routes the others to their accounting.
UNACCOUNTED = tuple(stage for stage in FAMILY if stage not in OWNING)


def test_the_unaccounted_passes_are_the_complement_of_the_owning_ones():
    """A guard on the derivation, the mirror of the one below it. If a partial ever
    gains inputs_seen, this roster shrinks and the pass moves to the accounting
    branch of the reading bound rather than keeping prose that says its partial
    reads are invisible."""
    assert UNACCOUNTED == (
        "reconcile-subjects",
        "reconcile-contradict",
        "reconcile-gaps",
    ), UNACCOUNTED


@pytest.mark.parametrize("stage", FAMILY)
def test_the_method_bounds_how_the_claims_are_read(stage):
    """Every pass reads all of `01-claims/` and nothing bounded HOW.

    The band is linear in admitted-input count, and on tau2-retail it crossed the
    ceiling: `rb-reconcile-outcomes` died with `Prompt is too long` after 84 turns
    and 80 `Read` calls against a 22-input, 403 KB `01-claims/`. None of those 80
    calls passed `offset` or `limit`, and the same eight claim files were read three
    times each as the member ran out of room.

    `offset` and `limit` occur in **no** Method section in this family today --
    measured across all eight before this predicate was written -- so it cannot be
    satisfied by prose that predates the instruction.
    """
    method = _flat(stage, "3. Method")
    assert "offset" in method and "limit" in method, (
        f"{stage}'s Method names no bounded-read mechanism"
    )


@pytest.mark.parametrize("stage", FAMILY)
def test_the_reading_bound_carries_the_failure_that_justifies_it(stage):
    """Prose buys a probability, and an instruction whose cost is invisible is the
    first thing a member under pressure drops. The measured failure is what makes
    this one worth obeying, so the instruction and the death are asserted together.
    """
    method = _flat(stage, "3. Method")
    assert "prompt is too long" in method, f"{stage}'s Method does not name the failure"
    assert "re-read" in method or "reread" in method, (
        f"{stage}'s Method does not name re-reading as what caused it"
    )


# The shape the write bound forbids, in the two spellings a reword picks between.
# This is a locator, and pinning it is deliberate rather than incidental: composing
# the document in one turn is the thing prohibited, so a rewrite that names neither
# spelling has dropped the rule and should turn these red. What is *not* pinned is
# any phrasing of the advice -- that is asserted on `Write` and `Edit`, for the
# reason `offset` and `limit` are asserted above.
#
# MEASURED both directions across all eight passes: deleting the paragraph pair
# turns all sixteen red; replacing it with a full reword -- numerals flipped to
# digits, "one turn" to "a single turn", the appositive dropped, sentence order
# changed, the two survivors described rather than tabulated -- leaves all sixteen
# green.
ONE_TURN = ("one turn", "single turn")


@pytest.mark.parametrize("stage", FAMILY)
def test_the_method_bounds_how_the_artifact_is_written(stage):
    """The read bound above has no output half, and the output is the term that
    killed a pass twelve times.

    On a 149-input corpus `rb-reconcile-entities` failed twelve consecutive
    dispatches with no accepted write and no artifact, while the two siblings that
    finished had each opened a small file and appended to it -- 3 `Write` + 23
    `Edit`, and 3 + 10. **Nothing in any of the eight skills asked them to**:
    measured across all eight before this predicate was written, `one turn`,
    `incremental` and `append` occurred in no Method section in the family, so this
    cannot be satisfied by prose that predates the instruction.

    `Write` and `Edit` are asserted rather than any phrasing of the advice, for the
    reason `offset` and `limit` are asserted above: a tool name is not prose and a
    reword does not move it. The paragraph is located on the shape it forbids
    instead, because `edit` alone matches a `reconcile-gaps` continuation that says
    the opposite thing.
    """
    para = _paragraph_carrying(stage, "3. Method", *ONE_TURN)
    assert "write" in para and "edit" in para, (
        f"{stage}'s write bound names no incremental mechanism"
    )


@pytest.mark.parametrize("stage", FAMILY)
def test_the_writing_bound_carries_the_evidence_that_justifies_it(stage):
    """The read bound's argument, applied to its sibling: prose buys a probability,
    and an instruction whose cost is invisible is the first thing a member under
    pressure drops.

    Both halves of the observation are pinned, because either alone invites the
    wrong reading. Without the twelve failures the instruction is a style note;
    without the two passes that finished it is a prohibition with no worked
    alternative, and a member with no alternative reaches for the generator script
    the permission layer denied twelve times.

    The numeral alternation is two spellings of one measurement, not two candidate
    wordings -- which is the distinction CLAUDE.md draws when it calls an
    alternation of two a hypothesis about which words survive a reword.
    """
    para = _paragraph_carrying(stage, "3. Method", *ONE_TURN)
    assert "twelve" in para or "12" in para, (
        f"{stage}'s write bound does not say how often the failure was observed"
    )
    assert "edit" in para and ("sibling" in para or "reconcile-" in para), (
        f"{stage}'s write bound names no pass that survived by appending"
    )


@pytest.mark.parametrize("stage", UNACCOUNTED)
def test_a_pass_with_no_accounting_is_told_its_partial_reads_are_invisible(stage):
    """These three have no `inputs_seen`, so nothing downstream can tell that one of
    them read half the claims. That is an argument for the bound being tighter here,
    not looser, and the prose has to say which of the two situations the pass is in
    -- otherwise the instruction reads as though a note somewhere would cover it.
    """
    method = _flat(stage, "3. Method")
    assert "no field" in method or "nowhere" in method, (
        f"{stage} has no inputs_seen and its Method does not say a partial read is recorded nowhere"
    )


def test_the_owning_passes_are_exactly_the_ones_with_a_claim_kind():
    """A guard on the derivation above, not a restatement of it.

    If another partial gains inputs_seen, this fails and someone has to decide
    whether that pass really owns a claim kind -- rb-reconcile-gaps owns none,
    and giving it an accounting would assert a read coverage no output shape can
    force. The list is the same roster refs.PASS_OWN_KINDS carries, reached from
    the other side: this one reads the schemas, that one names the kinds, and a
    pass added to either without the other is what this catches.
    """
    assert OWNING == (
        "reconcile-capabilities",
        "reconcile-outcomes",
        "reconcile-entities",
        "reconcile-goals",
        "reconcile-services",
    ), OWNING


@pytest.mark.parametrize("stage", OWNING)
def test_the_output_section_states_the_accounting_is_total_over_the_manifest(stage):
    """Totality is the whole instrument, so the prose that describes it must say
    which set it is total over. A pass told only to "record what you read"
    records what it read, which is the artifact the read-coverage variance
    already has.
    """
    output = _flat(stage, "2. Output")
    assert "inputs_seen" in output
    assert "manifest.inputs" in output
    assert "every input" in output


@pytest.mark.parametrize("stage", OWNING)
def test_the_method_says_to_record_the_row_as_each_file_is_finished(stage):
    """A row reconstructed at the end is a recollection of having read.

    That is the distinction the accounting exists to draw, so the instruction
    has to be about *when*, not only about *what*.

    "not" is in every Method section already, measured; "as you finish" and "at
    the end" are the two that carry the rule, and deleting the step turns both
    red.
    """
    method = _flat(stage, "3. Method")
    assert "as you finish" in method
    assert "not" in method and "at the end" in method


@pytest.mark.parametrize("stage", OWNING)
def test_the_invariants_say_the_counts_are_recomputed_rather_than_trusted(stage):
    """A pass that believes its numbers are taken on faith has no reason to
    measure them. Naming the checker is what makes the obligation legible.

    "check-refs" alone is satisfied by the run-both-commands paragraph that
    already closes every §4, measured -- so "recomputes" and "own_kind_total"
    are what this actually pins.
    """
    invariants = _flat(stage, "4. Invariants")
    assert "check-refs" in invariants
    assert "recomputes" in invariants
    assert "own_kind_total" in invariants


@pytest.mark.parametrize("stage", OWNING)
def test_a_claims_file_that_cannot_be_read_is_a_refusal_not_a_guessed_count(stage):
    """The one new refusal condition, and the one that can defeat the whole
    change: a pass that guesses four numbers to satisfy the schema has produced
    a clean artifact that means nothing.
    """
    refusals = _flat(stage, "5. Refusal conditions")
    assert "could not read" in refusals
    assert "guess" in refusals
    assert "refuse" in refusals


def test_subjects_instructs_over_assignment_rather_than_a_guess():
    """The cover's one safe direction. A claim in no subject is compared against
    nothing and the omission appears nowhere on disk -- refs.check_subjects
    catches a claim missing from the cover, but nothing catches a disagreement
    split across two subjects, which is why the prompt has to instruct the safe
    direction rather than leave it to judgment.
    """
    refusals = _flat("reconcile-subjects", "5. Refusal conditions")
    assert "over-assign" in refusals
    assert "never compared against anything" in refusals


def test_contradict_is_dispatched_with_one_subject_id_and_sweeps_across_inputs():
    """Its two fan-out properties, which are in tension: the slice is one
    subject, and the reading inside that slice is every input. Getting the second
    wrong is what would silently un-do cross-artifact contradiction detection.
    """
    inputs = _flat("reconcile-contradict", "1. Inputs")
    assert "subject_id" in inputs
    assert "never a sibling's" in inputs
    assert "from every file they appear in" in inputs


def test_contradict_writes_its_part_even_when_it_found_nothing():
    """An empty array is the record that the subject was swept. A missing file is
    indistinguishable from a member that was never dispatched, which is why
    refs.check_contradiction_parts requires a file per subject rather than a
    non-empty one.
    """
    output = _flat("reconcile-contradict", "2. Output")
    assert "write the part even when you found nothing" in output
    assert "empty `contradictions` array" in output


def test_contradict_names_every_contradiction_resolution_value():
    """Including `unresolved`, which is the one a skill under pressure to look
    decisive will omit -- and it is the only honest answer for a real
    disagreement the claims do not settle.
    """
    enum = _world_schema()["$defs"]["contradiction"]["properties"]["resolution"]["enum"]
    method = _flat("reconcile-contradict", "3. Method")
    missing = [value for value in enum if value not in method]
    assert not missing, f"the Method section never mentions resolution(s) {missing}"


def test_capabilities_treats_the_recorded_contradictions_as_a_constraint():
    """The cross-pass incoherence this design is most exposed to: a later pass
    modelling what the sweep recorded `unresolved`. No mechanical check can catch
    it -- whether a claim *supports* an element is semantic -- so the prompt is
    the only instrument, beside a human at gate 1.
    """
    inputs = _flat("reconcile-capabilities", "1. Inputs")
    assert "unresolved" in inputs
    assert "constraint" in inputs


def test_capabilities_requires_a_binding_and_names_what_a_missing_one_costs():
    method = _flat("reconcile-capabilities", "3. Method")
    assert "`binding`" in method
    assert "fixed_args" in method
    assert "costs a shipped test" in method


def test_capabilities_may_not_write_outcome_classes():
    """The subtraction that defines the artifact, and the reason for it: making
    the capability list a file the next pass reads, rather than a memory of
    having just written one, is what lets that pass quantify over it.
    """
    output = _flat("reconcile-capabilities", "2. Output")
    assert "do not write `outcome_classes`" in output


def test_outcomes_names_every_outcome_class_kind():
    """The denominator is capability x outcome class. A pass that omits
    `underspecified` produces a denominator missing that column for every
    capability, and coverage is then measured against a surface smaller than the
    target's.
    """
    # $defs/outcome_class, not the shape inlined under $defs/capability: the
    # definition was extracted so the partial schemas could $ref it, and reading
    # it through capability's `items` now lands on a $ref and raises KeyError.
    enum = _world_schema()["$defs"]["outcome_class"]["properties"]["kind"]["enum"]
    method = _flat("reconcile-outcomes", "3. Method")
    missing = [kind for kind in enum if kind not in method]
    assert not missing, f"the Method section never mentions outcome class kind(s) {missing}"


def test_outcomes_quantifies_over_the_capability_list_on_disk():
    """The measured instruction. "For every capability" produced every
    outcome-class cell a real run needed; an unquantified "group claims" dropped
    45% of them. Quantifying over the *file* is what the split bought, so the
    assertion pins the file rather than just the phrase.
    """
    method = _flat("reconcile-outcomes", "3. Method")
    assert "for each capability in `01-capabilities.json`" in method
    assert "45%" in method


def test_outcomes_harvests_from_claims_of_every_kind():
    """The measurement behind it: one real run filed the same fact as
    `outcome_class` from one input and as `invariant`, twice, from another, and
    nothing in the claims schema forces the right label.
    """
    method = _flat("reconcile-outcomes", "3. Method")
    assert "not only the ones already tagged `outcome_class`" in method
    assert "twice" in method


def test_outcomes_says_what_an_underspecified_class_cites():
    """`$defs/outcome_class` requires `claims` with `minItems: 1`, and
    `underspecified` is the kind written precisely where no claim states the
    behaviour -- so a pass told to write one, with nowhere named to point it,
    either fabricates an id (which `refs.check_world_model` catches only after
    the seal, at gate 1, against an artifact this pass finished long before) or
    refuses a class §3 tells it to write. The rule that closes the gap: cite the
    claims that establish the *operation* the class belongs to.

    "cite" and "underspecified" were both in this section already, measured, so
    "operation" is the token carrying the rule -- and Output is the section that
    owns it because Method uses all three words for other purposes.
    """
    output = _flat("reconcile-outcomes", "2. Output")
    assert "underspecified" in output
    assert "operation" in output
    assert "cite" in output


def test_entities_requires_an_entity_for_a_capabilitys_described_response_shape():
    """Task 6 of the trajectory run dropped a claim that named all six fields of
    cancel_reservation's success payload -- confidence high, a JSON Pointer into
    an observed span, the refund_policy string quoted -- and produced four
    entities, none of them a cancellation receipt. Nothing in the prompt was
    violated: the old Method step 2 said "group claims", an unquantified verb.

    Asserting co-occurrence inside Method, because "entity" and "capability"
    appear throughout this file and a presence check anywhere in `body` would
    pass with this rule deleted.
    """
    method = _flat("reconcile-entities", "3. Method")
    assert "for every capability declared in `01-capabilities.json`" in method
    assert "becomes an entity" in method


def test_entities_names_every_machine_invariant_form_the_code_implements():
    """Imported from invariants.py, not from the schema and not from a literal:
    the forms the code can evaluate are the forms a skill may write, and a skill
    naming a fifth would produce an invariant refs reports as unimplemented.
    """
    from rubrica.invariants import _HANDLERS

    method = _flat("reconcile-entities", "3. Method")
    missing = [form for form in _HANDLERS if form not in method]
    assert not missing, f"the Method section never mentions machine form(s) {missing}"


def test_entities_states_both_directions_of_the_machine_prose_choice():
    """Both, because they fail differently and the costlier one is the
    safer-looking mistake. `prose:` where a form fits leaves the reachability
    gate nothing to check; `machine:` on an inference fails every seed that is
    actually correct, because check-refs evaluates it as ground truth.
    """
    method = _flat("reconcile-entities", "3. Method")
    assert "leaves the reachability gate with nothing mechanical to check" in method
    assert "fails every seed that is actually correct" in method


def test_goals_states_that_the_list_is_frozen_and_what_an_amendment_costs():
    """The half of the denominator a prompt still writes. A list a later, more
    permissive stage could add to is not a denominator -- it is a number that
    stage can inflate its own coverage against by discovering more of it after
    the fact. The arithmetic itself is reconcile-seal's and is pinned in
    tests/unit/test_reconcile_seal.py.
    """
    output = _flat("reconcile-goals", "2. Output")
    assert "frozen" in output
    assert "denominator_version" in output
    assert "request" in output


def test_goals_refuses_to_manufacture_an_actor():
    """Every goal needs a real actor_id to resolve, so a goal list written over
    an invented actor is a denominator whose shape was invented too."""
    refusals = _flat("reconcile-goals", "5. Refusal conditions")
    assert "you cannot identify any actor" in refusals
    assert "blocks `propose`" in refusals


def test_gaps_names_every_stage_a_gap_may_block():
    """A gap's `blocks` list is what makes the orchestrator halt. A pass that
    names only `propose` cannot express a gap that blocks instantiate.
    """
    enum = _world_schema()["$defs"]["gap"]["properties"]["blocks"]["items"]["enum"]
    method = _flat("reconcile-gaps", "3. Method")
    missing = [stage for stage in enum if stage not in method]
    assert not missing, f"the Method section never mentions blockable stage(s) {missing}"


def test_gaps_forbids_naming_blocks_narrowly_to_avoid_a_halt():
    """The refusal with a consequence outside the artifact: a blocking gap is the
    only mechanism this pipeline has for refusing to invent knowledge it does not
    have, and a gap detector that never stops a run is not doing its job.
    """
    refusals = _flat("reconcile-gaps", "5. Refusal conditions")
    assert "honestly rather than narrowly" in refusals
    assert "never leave it empty" in refusals


def test_gaps_audits_the_earlier_partials_and_may_not_edit_them():
    """The second half of this pass's method, which no other pass has and no gate
    can do: layer 2 checks that an element *references* a resolvable claim, never
    that the claim *supports* it, because support is semantic. Recording rather
    than editing is what keeps the record of which pass made the mistake.
    """
    method = _flat("reconcile-gaps", "3. Method")
    assert "audit every earlier partial" in method
    assert "never that the claim *supports* it" in method
    refusals = _flat("reconcile-gaps", "5. Refusal conditions")
    assert "do not edit that artifact" in refusals


def test_gaps_carries_the_confabulation_refusal_as_the_last_close_reader():
    """It was "you are the last stage that does" when one stage read every claim
    and wrote everything. Passes later it is still true of this one, and only of
    this one: after it, nothing in the pipeline compares the world model against
    the evidence it came from. `rb-reconcile-services` is dispatched after it and
    reads the claims too, but it reads them to group tools rather than to check a
    model against them, which is why the claim survives as stated below.

    Scoped to the owning bullet and asserted as concepts, not as a sentence. This
    pinned the exact phrase "you are the last pass that reads the claims closely"
    until `reconcile-services` made that sentence false; the sentence was
    corrected, and an exact pin would then have gone red on the correction rather
    than on the defect -- the phrase-pin failure this repository has already had
    once. Locating the bullet by "confabulation" is what keeps the assertions off
    the four sibling conditions in the same section.
    """
    bullet = _bullet_carrying("reconcile-gaps", "5. Refusal conditions", "confabulation")
    assert "under-specification" in bullet
    # The last-ness, and what it is last *with respect to*. An OR over the three
    # natural formulations rather than one of them, because which noun carries it
    # is exactly the part a meaning-preserving reword changes.
    assert any(k in bullet for k in ("last pass", "last stage", "last to read")), bullet
    assert "claims" in bullet
    # And why the last-ness matters: nothing after this pass can tell an invention
    # from a fact. The verb is the rewordable part, so this is an OR too.
    assert any(k in bullet for k in ("catch", "detect", "notice")), bullet


def test_gaps_says_a_gap_cites_the_claims_that_make_the_absence_matter():
    """rb-reconcile-gaps gets no accounting -- it owns no claim kind -- so the
    gap's own claims array is the whole of what it gained. The distinction the
    prose has to carry: the claims are not evidence *for* the unknown, they are
    evidence the unknown matters.

    Both tokens are scoped tighter than the obvious ones: bare "claims" and
    "why_it_matters" were both already in this section before the array existed
    ("built from claims that actually leave things unstated", and the field
    list), so a predicate on either is green with the new paragraph deleted --
    measured, which is why it names the array and the word the distinction turns
    on instead.
    """
    output = _flat("reconcile-gaps", "2. Output")
    assert "`claims` array" in output
    assert "absence" in output


def _missing_input_refusal(stage: str) -> str:
    """The one §5 bullet in `stage` that owns the missing-input refusal.

    Located by the trigger's vocabulary rather than by "absent", and the choice
    is the instrument. Measured before the bullet was written: no §5 bullet
    anywhere in the family carried "absent", "absent from", "run directory" or
    "unreadable", so any of them was a unique locator then -- but
    `reconcile-gaps` now deliberately carries a *second* bullet naming absence,
    the one routing it here, so bare "absent" locates two bullets there and
    `_bullet_carrying`'s exactly-one check would fail against correct prose.
    "absent from" does not: measured, it locates exactly this bullet in every
    member, because the second one says "absent rather than wrong".

    **This is a token pin and the alternation only widens it.** Measured
    counter-example: "is not present in the run's directory, or cannot be read"
    means the same thing and carries none of the three, and all three
    predicates then fail as "locates 0 bullet(s)" -- reporting the rule gone
    when it is intact, which is the mirror failure CLAUDE.md names. Three
    alternatives from three lexical families (the state, the place, the
    capability) is as far as an alternation gets it; what closes the gap is not
    a fourth token but the identity test below, which is red on drift and blind
    to wording. So: a reword of this bullet must keep one of these three, and
    that is the pin this instrument accepts rather than a robustness claim.
    """
    return _bullet_carrying(
        stage, "5. Refusal conditions", "absent from", "run directory", "unreadable"
    )


@pytest.mark.parametrize("stage", FAMILY)
def test_every_pass_refuses_a_missing_input_rather_than_modelling_around_it(stage):
    """The gap about the run: three passes met the same absent partial and two
    answered one way.

    `reconcile-outcomes` and `reconcile-entities` refused, naming the missing
    `01-capabilities.json`; `reconcile-gaps` recorded the absence in its own
    artifact and halted the run. Nothing in any §5 picked between the two
    answers -- the five passes that own a claim kind carried "a claims file you
    could not read", which is narrower on both ends (a claims file, not a
    partial; a guessed `own_kind_total`, not a modelled-around hole), and
    `subjects`, `contradict` and `gaps` carried nothing at all. So the rule is
    asserted over the whole derived family rather than over a roster: a pass
    added to the band inherits the obligation without anyone editing a list.
    """
    bullet = _missing_input_refusal(stage)
    # The trigger. "absent" is the token, not the locator -- see the helper.
    assert "absent" in bullet, bullet
    # The action, both halves: a refusal that does not stop leaves the pass free
    # to write the artifact anyway, which is the failure being ruled out.
    #
    # Word-bounded and imperative-only, because a substring check is satisfied
    # here by the bullet's own closing measurement -- "the ones that refused cost
    # a re-dispatch each" and "Refusing is the cheap answer" both contain
    # "refus", so `"refuse" in bullet` stayed green with the instruction sentence
    # struck. Measured, and it is the substring-of-message trap one bullet down
    # from where the convention usually catches it. `\brefuse\b` matches neither
    # inflection.
    assert re.search(r"\b(?:refuse|decline)\b", bullet), bullet
    assert re.search(r"\bstop\b", bullet), bullet
    # And the diagnostic half, which is what made the two sibling refusals
    # recoverable on the measured run: both named `01-capabilities.json`, and an
    # operator acts on the file name rather than on the refusal. Measured:
    # reducing the sentence to "Refuse and stop." in every member's copy left
    # every other predicate in this module green.
    #
    # Widened rather than documented as a limitation, because the lexical family
    # is small and enumerable -- but widened as verb-plus-object, not as the bare
    # object. Measured: `\b(?:which|the) (?:file|input)\b` is **vacuous** here,
    # because the bullet's own recovery sentence says "once the input exists", so
    # the predicate stayed green with the diagnostic sentence struck. Requiring
    # the naming verb in front of it is what keeps the assertion on the
    # instruction.
    assert re.search(
        r"(?:say|name|state|report)s?\s+(?:which|the|what)\s+(?:file|input|artifact|path)",
        bullet,
    ), bullet
    # And what it may not do instead. Both the prohibition form and the verb are
    # rewordable, so both are free -- the same shape the record-the-absence
    # predicate in the next test already used. Measured: the substring pair
    # ("do not model around", "do not infer") went red on "never model around /
    # never infer", which changes no meaning.
    assert re.search(r"(?:do not|never) (?:model around|infer)", bullet), bullet


@pytest.mark.parametrize("stage", FAMILY)
def test_the_missing_input_refusal_forbids_recording_the_absence_as_output(stage):
    """The half that reaches outside the refusing pass.

    Refusing and recording are not the same failure: a pass that writes the
    absence into its own artifact has produced a schema-valid statement about
    the *run* inside a document every later stage reads as a statement about the
    *target*, and neither check layer can tell them apart -- `check-refs` has
    nothing to compare the prose against. That is what halted
    `run-20260907-065440`, so the ground is asserted with the prohibition rather
    than left to the reader.
    """
    bullet = _missing_input_refusal(stage)
    # The prohibition, with the verb left free: which of record/write/report
    # carries it is the part a meaning-preserving reword changes, and the object
    # is what the rule is about.
    assert re.search(r"(?:do not|never) (?:record|write|report) the absence", bullet), bullet
    # The ground it rests on, without which the prohibition reads as a style note.
    assert any(k in bullet for k in ("fact about the run", "not about the target")), bullet


def test_the_missing_input_refusal_is_worded_identically_across_the_family():
    """Uniformity is the fix, not the wording. The second suggestion recorded
    under the gap about the run asks for the rule to live in one place; there is no
    include mechanism for a SKILL.md, so byte-identity across the family's copies
    is the enforceable proxy.

    This is deliberately *not* a phrase pin: it is invariant under any reword
    applied to every member and red only on drift in one, which is the state
    the issue reported -- three passes asked the same question, two answers. It
    is also the only predicate here that is blind to wording, which is what
    makes it the backstop for the token pin `_missing_input_refusal` documents.
    """
    worded = {stage: _missing_input_refusal(stage) for stage in FAMILY}
    assert len(set(worded.values())) == 1, sorted(worded)


def test_gaps_routes_an_absent_partial_to_refusal_and_a_wrong_one_to_a_gap():
    """The ruling the gap about the run is really about, and it is a split rather
    than an addition: the audit's own §5 condition used to say "finds a defect ...
    record it as a gap", and absence is a defect by any reading. The pass obeyed it. So
    the two cases are now two bullets -- wrongness keeps the gap, absence routes
    to the refusal every sibling now carries.

    Located by the *trigger* -- the absent/wrong distinction -- and deliberately
    not by the ruling sentence: locating on "never about the run" made the
    ruling its own locator, so striking that sentence failed as "locates 0
    bullets" and the assertion below it was never independently exercised.
    Measured: each of "not a gap", "rather than wrong", "absent rather than",
    "never about the run" and "is about the target" locates exactly this bullet
    today, so the alternation is over trigger wordings only. Bare "absent"
    locates two bullets here by design -- this one and the shared refusal it
    routes to -- and "gap" locates five.
    """
    absent = _bullet_carrying(
        "reconcile-gaps", "5. Refusal conditions", "rather than wrong", "absent rather than"
    )
    assert "absent" in absent, absent
    assert "not a gap" in absent, absent
    # The ruling, stated as the rule rather than as this one case, so a later
    # reader does not have to re-derive it from the example.
    assert "`gaps` entry is about the target" in absent, absent
    # Why an absent partial cannot be one. The reason is stated over what a gap
    # asserts `unknown` rather than over `subject`, and that is not a wording
    # preference: the `subject`-only form ("a gap's `subject` names something the
    # target has or does") contradicted §3 step 3, which requires an audit gap to
    # name the artifact and element it found wrong. Two of the three statements
    # would then have to lose, and the review found the losing one is the ruling.
    #
    # Six alternatives, spanning both halves of the reason -- that an absent
    # partial leaves no *target* knowledge unknown, and that what it leaves is
    # the run incomplete. Either half states the reason, so an OR across both is
    # the right shape and the deletion probe removes all six together. Measured
    # counter-example for the narrow pair this replaces: "leaves nothing about
    # the target unknown ... a run half-finished" means the same and carries
    # neither "no target knowledge" nor "leaves the run unfinished".
    assert any(
        k in absent
        for k in (
            "no target knowledge",
            "nothing about the target",
            "no knowledge about the target",
            "leaves the run unfinished",
            "run unfinished",
            "half-finished",
        )
    ), absent
    # And that the audit reference §3 step 3 requires is explicitly not what the
    # ruling forbids -- otherwise the ruling reads as revoking it. Pinned to the
    # two structural halves of the carve-out, the cross-reference and its object,
    # rather than to the noun phrase "audit gap": measured, that phrase goes red
    # on "a gap the audit raises under §3 step 3", which changes no meaning.
    assert re.search(r"§3[^.]{0,24}(?:step 3|audit)", absent), absent
    assert re.search(r"artifact and (?:the )?element", absent), absent
    # And the cost that makes it worse than an ordinary bad gap: it was true when
    # written and false by the time anyone could read it.
    assert "false when read" in absent, absent

    # The other half of the split, still a gap. Located by the prohibition that
    # keeps the record of which pass erred, which only this bullet carries.
    wrong = _bullet_carrying("reconcile-gaps", "5. Refusal conditions", "do not edit that artifact")
    assert "wrong" in wrong, wrong
    assert "record it as a gap" in wrong, wrong


def test_the_gaps_audit_step_records_what_it_finds_wrong_and_not_what_is_absent():
    """§5 is the exception list; §3 is the procedure the pass executes.

    The whole diagnosis behind the gap about the run is that an undifferentiated
    "record what you find as a gap" is what the pass obeyed -- an absent partial is something
    you find. A ruling in §5 that §3 step 3 still contradicts leaves the pass
    holding three statements, two of them inconsistent, and the reading that
    survives is whichever one the procedure states. So the restriction is pinned
    where the instruction lives, not only where the exception does.

    Windowed forward from the step's own opener, radius 400. Measured
    anchor-to-token distances in the shipped prose: "wrong" 55, "absent" 102,
    "not a gap" 131, "refusal in §5" 175 -- so 400 is over 2x the farthest
    required token, per the margin convention `test_skills_triage_family.py`
    documents. A radius sized to the measurement instead would be a length pin:
    it passes today and fails on an honest lengthening between the two.
    """
    method = _flat("reconcile-gaps", "3. Method")
    anchor = method.index("audit every earlier partial")
    opener = method[anchor : anchor + 400]

    # The audit's product is restricted to what is wrong, and the restriction is
    # scoped to the step's own **bold lead** rather than to the window. Measured:
    # reverting the lead to the exact "record what you find as a gap" it carried
    # before the gap about the run was closed, while keeping the new absence
    # sentence, left `"wrong" in opener` green, because that sentence says "absent
    # rather than wrong" -- so the window satisfied the predicate with the
    # restriction it names actually gone. The absence half was guarded and the
    # restriction was not.
    #
    # The lead is where the instruction lives, and it is delimited: every §3 step
    # and §5 bullet in this family opens with a bold condition, and `*wrong*`
    # inside it is single-asterisk, so the first `**` after the anchor closes the
    # lead rather than appearing within it.
    lead = method[anchor : method.index("**", anchor)]
    assert "wrong" in lead, lead
    # ... and absence is routed out of the step rather than left to §5 to catch.
    assert "absent" in opener, opener
    # The exclusion, over four formulations rather than two. Measured: a
    # meaning-preserving reword of this very sentence to "it is no gap at all:
    # §5's missing-input refusal covers it" carries neither "not a gap" nor
    # "refusal in §5", and the narrower alternation went red against prose that
    # was entirely correct -- the mirror failure, caught by probing the green
    # direction rather than the red one. Both the negation and the cross-
    # reference are alternatives here because either alone states the exclusion.
    assert any(k in opener for k in ("no gap", "not a gap", "refusal", "§5")), opener

    # And the reconciliation, at the step's own instruction to name the artifact
    # and element: that reference is legitimate because what such a gap asserts
    # unknown is target knowledge, and a fact about the run's progress is not.
    # Measured from "names the artifact and element" (1 occurrence in the
    # section): "§5" at 187, "knowledge about the *target*" at 297, "run's own
    # progress" at 526 -- radius 1100 is over 2x the farthest.
    ref = method.index("names the artifact and element")
    window = method[ref : ref + 1100]
    assert "knowledge about the *target*" in window, window
    assert any(k in window for k in ("run's own progress", "absent partial")), window


def test_capabilities_binds_only_tools_the_agent_calls():
    """The pass once bound HTTP routes and functions as if they were tools.

    Measured on a real run: of 117 bound capabilities, 110 carried a `binding.tool`
    like `POST /api/sessions` -- a route the web app calls, not a tool the agent
    calls -- and every one of them was then scored and given tests. This pass runs
    before `reconcile-services` and cannot read a tool list, so the guard is the
    prose: step 3 must say what "the tool name a transcript will show" means and
    what to do when the claims give only a route or function, and §5 must carry the
    same case as a condition with an action.

    Located by the route example, which only the owning paragraph and bullet carry.
    Measured both ways in a RUBRICA_SKILLS_DIR copy: blanking the step-3 paragraph,
    or the §5 bullet, turns the test red (the locator finds no unit); dropping just
    "leave `binding` off" from either turns it red on the action; rewording each
    ("the agent's own tool calls", "omit `binding`") keeps it green.
    """
    method = _paragraph_carrying("reconcile-capabilities", "3. Method", "post /api/sessions")
    assert "agent" in method, "step 3 no longer says the binding is a tool the agent calls"
    assert "route" in method and "function" in method, (
        "step 3 no longer names HTTP routes and internal functions as not being agent tools"
    )
    assert any(k in method for k in ("`binding` off", "omit `binding`")), (
        "step 3 names routes and functions as non-tools but gives no action for them"
    )

    refusal = _bullet_carrying("reconcile-capabilities", "5. Refusal conditions", "/api/sessions")
    assert "binding.tool" in refusal, refusal
    assert any(k in refusal for k in ("`binding` off", "omit `binding`")), (
        "the route-or-function refusal condition has no stated action, which makes it "
        "decorative by CLAUDE.md's rule for section 5"
    )


# The artifact run. A run made with a target pack binds a capability that writes
# the target's output to the pack's artifact types, its outcome classes follow the
# binding, and a goal those capabilities serve counts rules. Each condition below is
# one the pass can see in its own `reads`: the manifest's `pack` field, the pack's
# `target.json`, and each capability's `binding.kind` in `01-capabilities.json`.
# check-refs holds the binding, outcome-kind and hop-unit rules only after the
# seal, against `01-world-model.json` or `02-scenarios.json`, so at each pass the
# prose is the only instrument.

# The run's copy of its pack's target document, by its RunPaths name, so a rename
# fails here rather than leaving these tests pinning a path nothing writes.
_RUN = RunPaths(Path("/run"))
PACK_TARGET = _RUN.pack_target.relative_to(_RUN.root).as_posix()


def _step(stage: str, heading: str, n: int) -> str:
    """Numbered step `n` of a section, its continuation paragraphs included, flattened.

    A step's rule can live in a continuation paragraph or in the step's own first
    paragraph, and a Method's steps are the procedure a pass executes, so this is
    the scope for a rule that must hold inside one step.
    """
    body = section_body(_skill(stage), heading)
    match = re.search(rf"^{n}\. .*?(?=^{n + 1}\. |\Z)", body, re.S | re.M)
    assert match, f"{stage}'s {heading} has no step {n}"
    return " ".join(match.group(0).lower().split())


def _sentences(text: str) -> list[str]:
    """`text` cut after each `.` or `;` that a space follows.

    The scope for a rule whose words must stand together. A file name such as
    `01-capabilities.json` has no space after its dot, so it is not cut.
    """
    return re.split(r"(?<=[.;])\s+", text)


def _trigger(bullet: str) -> str:
    """A flattened §5 bullet's bold lead -- the trigger a model matches -- or ''."""
    match = re.match(r"- \*\*(.*?)\*\*", bullet)
    return match.group(1) if match else ""


def test_capabilities_reads_the_pack_target():
    """An artifact binding names the types of the run's pack, and `target.json` is
    the one place those names and their roles are. A pass that cannot read it can
    only guess the names, and check-refs reports a guessed one only after the seal.

    `reads` is what check-skills holds to RunPaths. §1 is what tells the pass when
    the file is there at all: only when the manifest has a `pack` field. Measured:
    deleting `pack_target` from `reads`, or the §1 paragraph about the file, turns
    this red; rewording that paragraph ("is present only if the manifest carries
    a `pack` field") keeps it green.
    """
    assert "pack_target" in _skill("reconcile-capabilities").contract["reads"]
    paragraphs = _paragraphs("reconcile-capabilities", "1. Inputs")
    assert any(PACK_TARGET in p and "`pack`" in p and "manifest.json" in p for p in paragraphs), (
        "§1 does not say that the pack's target.json is there only when the manifest has `pack`"
    )


def test_capabilities_binds_an_artifact_only_when_the_manifest_names_a_pack():
    """The binding rule of an artifact run, both directions in one paragraph.

    The shape is the world model's `$defs/binding` for the artifact kind, so it is
    asserted as data, not as prose. The types are the pack's output types: an input
    type is what the target reads, and check-refs reports one at gate 1 against the
    world model. With no `pack` field the run has no pack, and every artifact
    binding is a finding there too -- so a tool run must get none, and its tool
    bindings stay as they were.

    Located by `artifact_types`, which only this paragraph of the Method carries.
    What check-refs reports is §4's, not this paragraph's: a gate sentence here
    that named "an input type" and "a run with no pack" kept the two halves below
    green with their instructions deleted, measured, so it moved to §4.
    Measured both ways in a RUBRICA_SKILLS_DIR copy: deleting the paragraph turns
    this red (the locator finds no paragraph), and so does deleting the sentence
    that forbids an input type, or the one about a run with no `pack`; rewording
    those two ("Do not put an input type in it", "in a run without a `pack`
    field, leave out every artifact binding") keeps it green.
    """
    para = _paragraph_carrying("reconcile-capabilities", "3. Method", "artifact_types")
    assert '"artifact"' in para and "kind" in para, para
    # The condition, read off manifest.json.
    assert "`pack`" in para and "manifest" in para, para
    # Which types: what the target writes, never what it reads.
    assert re.search(r"\boutput\b", para), para
    assert any(
        re.search(r"\binput\b", s) and re.search(r"\b(?:never|not|no)\b", s)
        for s in _sentences(para)
    ), para
    # The other direction: no pack, so no artifact binding.
    assert re.search(r"\b(?:no|without an?)\s+(?:target\s+)?`?pack\b", para), para


def test_capabilities_does_not_leave_an_artifact_capability_unbound_for_want_of_a_tool():
    """§5's no-tool-name condition, read in an artifact run.

    An artifact-bound capability has no tool name by design. Without a pointer to
    §3's artifact binding, this condition matches it and says to leave `binding`
    off, so a model that reads §5 top to bottom would leave unbound every
    capability that §3 binds. A tool run never meets the pointer: it has no pack.

    Located by the condition's own action, which only this bullet carries.
    Measured: deleting the pointer sentence turns this red; rewording it ("If the
    run has a pack and the operation writes the target's output, bind it to
    artifact types as §3 step 3 says") keeps it green.
    """
    bullet = _bullet_carrying(
        "reconcile-capabilities", "5. Refusal conditions", "guessing a tool name"
    )
    assert "artifact" in bullet and "pack" in bullet, bullet


def test_capabilities_reads_past_an_absent_pack_target_when_the_manifest_has_no_pack():
    """Adding `pack_target` to `reads` makes a tool run's missing `target.json` an
    absent input, and the shared absent-input condition says refuse.

    That is the failure `test_skills_reconcile_phase` records for an absent
    `01-contradictions/`: three dispatches, three refusals, and no phased run could
    reach gate 1. A run with no pack is every tool run, so the exception has to be
    a condition of its own, and it has to come first, because a model acts on the
    first condition that matches. The absent-input condition itself is held
    byte-identical across the family, so the exception cannot live inside it.

    The polarity is held too, in both halves. The trigger must say the manifest has
    **no** `pack` field: flipped to "has a `pack`", it would tell a run with a pack
    but no `target.json` to write a partial with no artifact binding, when that run
    must refuse. And the body must send that case, a `pack` field with the file
    absent or unreadable, to the absent-input condition, so the exception stays as
    narrow as it is meant to be.

    Measured: deleting the bullet, moving it below the absent-input condition,
    flipping the trigger to "has a `pack`", or deleting or flipping the sentence
    that sends the pack-present case on, turns this red; rewording the trigger
    ("carries no `pack`", "does not have a `pack`") or that sentence ("If the
    manifest does have a `pack` field but the file is missing ..., refuse as the
    last condition below says") keeps it green.
    """
    bullets = _bullets("reconcile-capabilities", "5. Refusal conditions")
    triggers = [_trigger(bullet) for bullet in bullets]
    found = [i for i, trigger in enumerate(triggers) if PACK_TARGET in trigger]
    assert len(found) == 1, triggers
    (i,) = found
    assert "manifest.json" in triggers[i], triggers[i]
    # The manifest has no `pack` field: the negation is the rule, not decoration.
    assert re.search(
        r"\bno\s+`pack`|\bwithout\s+an?\s+`pack`|\b(?:not|n't)\s+(?:have|carry)\s+an?\s+`pack`"
        r"|\blacks\s+an?\s+`pack`",
        triggers[i],
    ), triggers[i]
    assert any(k in triggers[i] for k in ("absent", "missing", "does not exist")), triggers[i]
    absent_input = [j for j, t in enumerate(triggers) if "absent from the run directory" in t]
    assert absent_input and i < min(absent_input), triggers
    # The action: write the partial, with no artifact binding, rather than refuse.
    assert re.search(r"\bwrite\b", bullets[i]) and "artifact" in bullets[i], bullets[i]
    # And the other side: with a `pack` field, the missing file is the absent-input
    # condition's. One sentence must name a manifest that does have `pack` (a
    # "not" right before the verb does not count) and send it to that condition.
    body = bullets[i].split("**", 2)[-1]
    has_pack = re.compile(r"(?<!not )(?<!n't )\b(?:has|have|carries|carry)\s+an?\s+`pack`")
    assert any(
        has_pack.search(s) and any(k in s for k in ("condition below", "refuse", "refusal"))
        for s in _sentences(body)
    ), body


def test_routes_still_get_no_binding():
    """A route keeps the rule it had: leave `binding` off. System bindings for
    routes are left out on purpose, because writing them changes what a tool run
    writes, and the two committed reconcile recordings would no longer show what
    the skill does.

    `test_capabilities_binds_only_tools_the_agent_calls` above holds the rule, and
    it is unchanged. This test holds the other side: the paragraph and the §5
    condition that name a route name no binding kind, so the artifact binding
    added beside them is not read as a binding for a route. It asserts on the
    kind literals and on the binding names, not on words a reword could add.
    Measured: adding "give it a `system` binding" or "give it an artifact
    binding" to the route paragraph or to the route condition turns this red.
    """
    method = _paragraph_carrying("reconcile-capabilities", "3. Method", "post /api/sessions")
    refusal = _bullet_carrying("reconcile-capabilities", "5. Refusal conditions", "/api/sessions")
    kinds = ('"kind"', "`system`", "system binding", "artifact binding", "artifact_types")
    for unit in (method, refusal):
        assert not any(k in unit for k in kinds), unit


def test_outcomes_names_exempt_for_artifact_capabilities_only():
    """Which outcome kinds fit a capability depends on its binding kind, and §2 is
    where the output's kinds are listed.

    check-refs reports an `exempt` class on a capability that is not
    artifact-bound, and an `empty`, `not_found` or `error` class on one that is,
    each against the world model after the seal. Layer 1 accepts every kind,
    because a class does not sit beside its binding in `01-outcomes.json`. So
    this pass learns the rule from the prose or not at all.

    Located by "artifact-bound", which only this paragraph of §2 carries. The
    kinds are enum values, read from the schema; they are not prose. The kind
    list is checked in the paragraph that lists the output's fields, not over
    all of §2: measured, the rule paragraph names `exempt` too, so a check over
    the section stayed green with `exempt` dropped from the list. Measured:
    deleting the rule paragraph, its `exempt` sentence or its tool-kinds
    sentence, or dropping `exempt` from the list, turns this red; rewording the
    `exempt` sentence ("Only a capability bound to artifact types may have
    `exempt`") keeps it green.
    """
    enum = _world_schema()["$defs"]["outcome_class"]["properties"]["kind"]["enum"]
    fields = _paragraph_carrying("reconcile-outcomes", "2. Output", "outcomes-part-0.1.json")
    missing = [kind for kind in enum if f"`{kind}`" not in fields]
    assert not missing, f"§2's list of the output's fields never names kind(s) {missing}"

    para = _paragraph_carrying("reconcile-outcomes", "2. Output", "artifact-bound")
    assert any(
        "exempt" in s and "artifact" in s and re.search(r"\b(?:only|never)\b", s)
        for s in _sentences(para)
    ), para
    # The three kinds that are results of a tool call, and so not an artifact's.
    assert all(f"`{kind}`" in para for kind in ("empty", "not_found", "error")), para
    # The condition, read off 01-capabilities.json.
    assert "`binding" in para, para


def test_outcomes_asks_an_artifact_bound_capability_only_its_own_kinds():
    """§3 step 1 is the procedure the pass executes, and it asks five questions of
    every capability. Left as it was, it would have the pass ask an artifact-bound
    capability for `empty`, `not_found` and `error` classes, which §2 says it has
    none of. So the step names an artifact-bound capability's own kinds itself.

    Measured: deleting the step's artifact sentence turns this red; rewording it
    ("an artifact-bound capability has three kinds only: `success`, `exempt` and
    `underspecified`") keeps it green.
    """
    step = _step("reconcile-outcomes", "3. Method", 1)
    assert any(
        "artifact" in s and all(f"`{k}`" in s for k in ("success", "underspecified", "exempt"))
        for s in _sentences(step)
    ), step


def test_goals_sets_hop_unit_rules_for_artifact_goals():
    """A goal's `hop_unit` says what its hop depths count, and a goal's coverage
    row counts only the scenarios of its own unit. A goal that only artifact-bound
    capabilities serve gets `"rules"`; every other goal keeps `tool_calls`, the
    default when the key is absent, so a tool run writes what it wrote before.

    A goal that both kinds would serve has no single unit: a scenario names
    capabilities of one binding kind only, so the scenarios of the other kind would
    never count toward it. The method splits such a goal in two. Nothing checks
    the unit at this pass; after the seal, check-refs reports each scenario whose
    unit is not its goal's, against the scenario.

    Located by `hop_unit`, which only this paragraph of the Method carries.
    Measured: deleting the paragraph turns this red (the locator), and so does
    deleting its two sentences about a goal that mixes the kinds, its `"rules"`
    sentence or its `tool_calls` sentence; rewording the split sentence ("divide
    it into two goals, one per kind") or the `"rules"` one ("set the goal's
    `hop_unit` to `rules`") keeps it green.
    """
    para = _paragraph_carrying("reconcile-goals", "3. Method", "hop_unit")
    assert re.search(r'["`]rules["`]', para), para
    # The condition, read off the capabilities' bindings.
    assert "artifact" in para and "binding" in para, para
    # Every other goal: tool calls.
    assert "tool_calls" in para, para
    # A goal does not mix the two kinds, and such a goal is split.
    assert any(k in para for k in ("mix", "both kinds", "two kinds")), para
    assert any(k in para for k in ("split", "two goals", "separate goals", "divide")), para
