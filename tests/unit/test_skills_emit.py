"""rb-emit's contract: a thin entry point that writes nothing itself."""

from __future__ import annotations

import re

from rubrica.skills import SECTIONS, load, section_body, skills_dir
from rubrica.validate import STAGE_ARTIFACTS

SKILL = skills_dir() / "rb-emit" / "SKILL.md"


def test_the_contract_matches_the_stage_gate():
    """The `reads` pin arrived with a Task 13 ruling: `scenarios` and `verdict`
    were added because Method step 4 has to report *why* a package is absent,
    and the two silent-prune reasons live only in those files -- `emit` skips a
    non-`active` scenario and a `reject` verdict with no finding either time,
    and no gate covers either (`refs.check_suite` reports a package that is
    present for an unjudged scenario and nothing about one that is absent).

    Set equality, not `<=`: `check_contract` only checks that each name is a
    public `RunPaths` attribute, so a silent narrowing back to the two-name form
    would pass every other check in the build.
    """
    skill = load(SKILL)
    assert skill.contract["stage"] == "emit"
    assert set(skill.contract["schemas"]) == set(STAGE_ARTIFACTS["emit"])
    assert set(skill.contract["reads"]) == {"scenarios", "verdict", "expected", "world_model"}


def test_it_invokes_the_emit_subcommand_rather_than_describing_how_to_emit():
    """The whole reason this skill is thin. A prompt that explained how to build
    a Harbor package would reintroduce the nondeterminism emit-as-code removed.
    """
    assert "emit" in load(SKILL).contract["invokes"]


def test_it_has_the_five_sections():
    assert all(section in load(SKILL).headings for section in SECTIONS)


def test_it_states_why_emit_is_code_rather_than_a_prompt():
    """Strengthened during Task 13's fix round, and this one the implementer had
    wrongly judged sound. Measured: `"reproducib"` occurs exactly twice in the
    delivered file, and one of them is Invariant 1's *unreproducible* -- a
    consequence of hand-editing a package, not a reason emit is code. Deleting
    the whole preamble paragraph that states the reason left all five tests
    green on that one word. (The refusal conditions do not rescue it either:
    they say "reproduce"/"reproduced", which the substring never matches.)

    So the causal claim itself is what is asserted -- reproducibility named
    alongside the prompt alternative, and the two-identical-runs argument that
    makes it a reason rather than an adjective.
    """
    body = load(SKILL).body
    assert re.search(r"reproducib.{0,200}prompt|prompt.{0,200}reproducib", body, re.I | re.S), (
        "the reason emit is code rather than a prompt must be stated"
    )
    assert re.search(r"two runs.{0,120}identical", body, re.I | re.S), (
        "the two-identical-runs argument is what makes reproducibility the reason"
    )


def test_it_states_that_a_pruned_package_is_information_not_an_error():
    """Strengthened during Task 13's fix round, after the review refuted the
    original as vacuous on both sides. `"prune" in body` was satisfied by the
    frontmatter `description:` line, and `"rejected" in body` by an incidental
    mention of `check-refs`'s tolerance inside Method step 3 -- so deleting
    Method step 4 *and* refusal condition 2, every statement of the property,
    left all five tests green.

    Scoped to the Method section, where step 4 owns this, and requiring both
    halves of the claim: that a prune is information rather than a defect, and
    that a `rejected` scenario's package is supposed to be gone. A co-occurrence
    of "prune" and "rejected" would not do -- step 3's tolerance paragraph
    contains both within a few lines of each other, by itself.
    """
    method = section_body(load(SKILL), "3. Method")
    assert re.search(r"information,? not an error", method, re.I), (
        "step 4 must say a pruned package is information rather than an error"
    )
    assert re.search(r"rejected.{0,100}supposed.{0,4}to be pruned", method, re.I | re.S), (
        "step 4 must say a rejected scenario's package is supposed to be pruned"
    )


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower()


def test_the_writes_contract_names_both_output_folders():
    """emit writes 06-suite/ for tool scenarios and 06-dataset/ for artifact
    scenarios, and `writes` names where the stage's output lands.
    """
    assert set(load(SKILL).contract["writes"]) == {"task_dir", "dataset_dir"}


def test_the_method_runs_each_format_for_its_kind_of_scenario():
    """A run with artifact scenarios needs `--format aeh`: the default format
    carries tool scenarios only, so a skill that ran just the one command would
    ship no artifact test and report no defect.
    """
    method = _norm(section_body(load(SKILL), "3. Method"))
    assert re.search(
        r"`rubrica emit --run <run>` when the run has tool scenarios.{0,40}"
        r"`rubrica emit --run <run> --format aeh` when it has artifact scenarios",
        method,
    ), "step 1 must run the default format for tool scenarios and aeh for artifact ones"


def _exit_2_text(section: str, bullet: str) -> str:
    """The one paragraph of `section` that starts with `bullet`, whitespace folded."""
    match = re.search(re.escape(bullet) + r"(.*?)(?:\n\n|\Z)", section, re.S)
    assert match, f"no paragraph starts with {bullet!r}"
    return _norm(match.group(1))


# Each pattern allows the wordings a meaning-preserving edit would reach for.
_KNOWN_REFUSALS = (
    ("an unusable pack", r"pack.{0,60}(not usable|unusable)|unusable.{0,30}pack"),
    ("a pack without render_input.py", r"(no|without) `?render_input\.py"),
    ("missing suite templates", r"suite template"),
    ("pack code that fails to load", r"fails? to load"),
    ("a render_input result of the wrong type", r"`?render_input`?.{0,40}wrong type"),
    ("a context file over the size limit", r"context file.{0,40}(size limit|too large)"),
)


def test_the_method_names_emits_known_exit_2_refusals():
    """emit's exit 2 has known causes that no stage repair fixes: an unusable
    target pack, pack code that fails to load, a render_input result of the
    wrong type, a context file over the size limit and a pack without
    render_input.py (`--format aeh`), and a suite template folder missing a file
    it copies (either format), as emit_aeh's docstring lists them. The Method's
    exit-2 item names each, so the report says what happened.
    """
    text = _exit_2_text(section_body(load(SKILL), "3. Method"), "- **2**")
    assert "known refusal" in text
    for what, pattern in _KNOWN_REFUSALS:
        assert re.search(pattern, text), f"the Method's exit 2 must name {what}"


def test_the_exit_2_refusal_names_the_same_known_refusals():
    """The refusal condition for exit 2 says the same, in its own words."""
    text = _exit_2_text(
        section_body(load(SKILL), "5. Refusal conditions"), "- **`rubrica emit` exits 2.**"
    )
    assert "known refusal" in text
    for what, pattern in _KNOWN_REFUSALS:
        assert re.search(pattern, text), f"the exit-2 refusal condition must name {what}"


def test_the_internal_finding_refusal_names_every_stage_emit_needs_validated():
    """emit's precondition is layer 1 of every stage it reads from, as emit_aeh's
    docstring lists it. An [internal] finding means one of them was skipped, so
    the refusal condition tells the model to run each, calibrate's too."""
    from rubrica import emit_aeh

    needed = re.findall(r"--stage (\w+)", emit_aeh.__doc__)
    assert needed == ["instantiate", "challenge", "calibrate"]
    text = _exit_2_text(
        section_body(load(SKILL), "5. Refusal conditions"),
        "- **Emit exits 1 with an `[internal]` finding",
    )
    for stage in needed:
        assert f"`rubrica validate --stage {stage} --run <run>`" in text, stage
