"""The dispatch harness's deny lists, exercised through the script itself.

`scripts/dispatch-stage.sh` grants the dispatched stage `Read(<run>/**)`, which is
right for artifacts and wrong for `decisions.md` -- the orchestrator's log, which in
a measured run holds the pre-registered predictions for the very stage being
dispatched. On 2026-08-13 a `propose` dispatch ran `ls -la` in a run directory with
P7-P9 sitting in that file; it was one Read from its own answer key, and what
stopped it was an unrelated premature kill.

The deny list is bounded from the other side too, which cost a wrong commit to
learn: four skills' contracts oblige them to invoke `check-refs`, that subprocess
runs inside the member's sandbox, and a denied artifact is therefore invisible to
the *checker*. Denying one makes a stage's own gate fabricate findings about what it
cannot see.

The second half covers the re-seed append -- the one channel by which an
adversary's `alternative_answers` and `notes` reach a re-dispatched
`rb-instantiate`, which cannot read `05-verdicts/` itself.

These tests drive the real script with `RUBRICA_PRINT_SETTINGS=1`, which writes
both settings files plus the composed prompt and exits before dispatching.
Asserting against the emitted JSON and prompt rather than against the script's
source matters: a source grep passes on a rule that is present and unreachable --
the substring-of-message weakness the design spec's section 6 names -- and these
rules' whole difficulty is that they have to survive two settings scopes with
opposite precedence rules.

Measured in every direction before committing:

- deleting `$RUN/decisions.md` from RUN_DENY turns exactly three red and leaves
  the other parametrizations green
- denying a world model the stage must read turns the over-subtraction test red
- appending the *whole* verdict instead of two fields turns the over-inclusion
  test red; appending only `notes` turns the verbatim and empty-list tests red
- moving the sandbox `+ $rundeny` concatenation outside its parenthesis makes jq
  fail the run outright rather than emitting a list quietly missing the entries
- restoring either of the two denies that were wrong -- `07-report.json`, or
  `05-verdicts` for `instantiate` -- turns
  `test_nothing_check_refs_reads_is_ever_denied` red. The `05-verdicts` half only
  goes red against a *populated* run, which is why that test builds a toy run
  through `challenge` rather than using a bare directory.
"""

import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "dispatch-stage.sh"

# The script hard-requires both on PATH and exits 2 without them, so a machine
# lacking either would fail these tests for a reason that is not the deny list.
missing = [tool for tool in ("claude", "jq") if shutil.which(tool) is None]
pytestmark = pytest.mark.skipif(
    bool(missing), reason=f"dispatch-stage.sh requires {', '.join(missing)} on PATH"
)


def _bwrap_dir(tmp_path, *, works):
    """A stub `bwrap` for PATH: one that engages, or one that fails as the pod did.

    The script probes `bwrap` before writing the sandbox block, so every test
    asserting that block's contents would otherwise depend on the developer's own
    bubblewrap working -- and the machine that motivated the probe is exactly the
    one where it does not. MEASURED 2026-09-01 on a pod with an empty capability
    bounding set: `bwrap --unshare-all --dev-bind / / --proc /proc true` exits 1
    with the message below, while the same command without `--proc` exits 0, which
    is how the fault stayed hidden.
    """
    bin_dir = tmp_path / ("bwrap-ok" if works else "bwrap-broken")
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / "bwrap"
    body = "#!/usr/bin/env bash\nexit 0\n"
    if not works:
        # Faithful to the pod rather than failing unconditionally: it fails only
        # when asked to mount `proc`, and succeeds without `--proc`. That asymmetry
        # IS the fault, and a stub ignoring its arguments let the probe drop
        # `--proc` with every test still green -- measured, and why this loop exists.
        body = (
            "#!/usr/bin/env bash\n"
            'for a in "$@"; do\n'
            '  if [ "$a" = "--proc" ]; then\n'
            '    echo "bwrap: Can\'t mount proc on /newroot/proc: Operation not permitted" >&2\n'
            "    exit 1\n"
            "  fi\n"
            "done\n"
            "exit 0\n"
        )
    stub.write_text(body, encoding="utf-8")
    stub.chmod(0o755)
    return bin_dir


def _path_with(*dirs):
    """PATH with each directory prepended, in the order given."""
    return os.pathsep.join([*(str(d) for d in dirs), os.environ["PATH"]])


def _dispatch(tmp_path, *args, run=None, **env):
    """Run the harness in print-settings mode. Returns the CompletedProcess.

    The run directory only has to exist -- the script resolves and grants it
    without reading any artifact, and nothing is dispatched in this mode.

    A working stub `bwrap` is the default, so the sandbox block gets written on any
    machine; a caller passing its own PATH overrides that.
    """
    if run is None:
        run = tmp_path / "run"
        run.mkdir(exist_ok=True)
    env.setdefault("PATH", _path_with(_bwrap_dir(tmp_path, works=True)))
    return subprocess.run(
        [str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "RUBRICA_LAB": str(tmp_path / "lab"),
            "RUBRICA_PRINT_SETTINGS": "1",
            **env,
        },
    )


def _paths(proc):
    """The three paths print-settings mode emits, in its fixed order."""
    assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    perms, sandbox, prompt = proc.stdout.split()
    return json.loads(Path(perms).read_text()), json.loads(Path(sandbox).read_text()), prompt


@pytest.fixture
def settings(tmp_path):
    """(permissions JSON, sandbox JSON, resolved run dir) for a propose dispatch."""
    run = tmp_path / "run"
    run.mkdir()
    perms, sandbox, _ = _paths(_dispatch(tmp_path, "propose", str(run), run=run))
    return perms, sandbox, run.resolve()


# Derived, not guessed: the union of every skill's Contract `reads` is claims_dir,
# coverage_latest, expected, input_file, manifest, scenarios, seed, verdict and
# world_model. None of these is in it, and each is *about* the stages rather
# than merely outside their scope -- an orchestrator log, the human review
# surface, and a re-dispatched member's own earlier judgment, moved aside so it
# cannot anchor the new one.
#
# The list is short for a second reason, which cost a wrong commit to learn: a path
# check-refs reads must never be denied. See
# test_nothing_check_refs_reads_is_ever_denied below, which derives that from
# refs.py rather than from this comment.
OUT_OF_CONTRACT = ("decisions.md", "measurement", "superseded")


@pytest.mark.parametrize("leaf", OUT_OF_CONTRACT)
def test_the_permissions_scope_denies_each_run_local_answer_key(settings, leaf):
    perms, _, run = settings
    assert f"Read(/{run}/{leaf})" in perms["permissions"]["deny"]


@pytest.mark.parametrize("leaf", OUT_OF_CONTRACT)
def test_the_sandbox_scope_denies_each_run_local_answer_key(settings, leaf):
    """The second scope exists because the first one only covers the file tools.

    A `python -c "open(...)"` leaves no Read event for permissions.deny to match,
    which is why the same intent is expressed twice. This asserts the rule is
    *emitted*, never that the OS honours it -- the script's own comment records
    that layer engaging at Claude Code 2.1.231 and not engaging at 2.1.227, so a
    test asserting enforcement would encode one machine's version.
    """
    _, sandbox, run = settings
    assert f"{run}/{leaf}" in sandbox["sandbox"]["filesystem"]["denyRead"]


def test_the_deny_of_a_run_path_outranks_the_blanket_run_read_grant(settings):
    """Both rules are present at once, and the narrow one has to win.

    permissions.deny beats permissions.allow unconditionally in Claude Code, so
    these two coexisting is the mechanism rather than a contradiction. Pinning it
    here because deleting the allow grant would also make the deny tests above
    pass, while breaking every stage's ability to read its own artifacts.
    """
    perms, _, run = settings
    assert f"Read(/{run}/**)" in perms["permissions"]["allow"]
    assert f"Read(/{run}/decisions.md)" in perms["permissions"]["deny"]


def test_write_is_scoped_to_the_run_and_not_granted_bare(settings):
    """A bare "Write" lets a dispatch write anywhere, and one did.

    MEASURED on 2026-08-14: with `Write` unscoped, the `rb-emit` dispatch wrote
    `check_prune_scratch.py` into the *repository root*, ran it, and removed it.
    The content was a read-only analysis script, but the same grant reaches
    `src/rubrica/*.py` and every sibling `SKILL.md` -- the one class of write that
    would corrupt what this project measures. The sandbox scope's
    `allowWrite: [$run]` did not stop it, so this rule is the enforcement.

    Asserting the absence of the bare string as well as the presence of the scoped
    one: granting both would leave the hole open while looking fixed.

    The scope is now the stage's own `writes` contract rather than the run
    directory, which closes the second half of the same hole. `Write(/$RUN/**)`
    stopped a dispatch escaping the run and permitted anything inside it -- and one
    dispatch used that too, putting a `compute_weights.py` helper in the run root:
    the unfiltered stray write (docs/design/findings.md). Both the blanket grant and
    the bare one are asserted absent, since either would make the derived list
    decorative.
    """
    perms, _, run = settings
    allow = perms["permissions"]["allow"]
    assert "Write" not in allow
    assert f"Write(/{run}/**)" not in allow, (
        "the run-wide grant is the hole recorded as the unfiltered stray write"
    )
    assert f"Edit(/{run}/**)" not in allow
    # `propose` writes one scenario part. The fixture's run has no batch plan on
    # disk, so the resolver falls back to the artifact's own directory -- which is
    # the documented behaviour and still refuses everything else in the run.
    assert f"Write(/{run}/02-scenarios/**)" in allow
    assert f"Edit(/{run}/02-scenarios/**)" in allow


def test_no_write_grant_reaches_a_scratch_file_at_the_run_root(settings):
    """The unfiltered stray write's measured defect, stated as the property that refuses it.

    `rb-triage-objective`'s contract is `writes = ["objective"]`, and the dispatch
    documented under the digest over-read also wrote `compute_weights.py` into the
    run directory. A
    scratch script there is not an artifact, is cleaned up by nothing, is covered by
    no schema, and `check-refs` exits 0 with it present -- `summary.orphaned_temp_files`
    keeps `p.name` where `".tmp." in p.name`, so it is a shape that mechanism does not
    cover.

    Asserted as "no grant matches" rather than "this one grant is absent", because
    the hole was a grant that matched *everything* in the run: a test naming one
    forbidden path would pass against a rule that still permitted the rest.
    """
    perms, _, run = settings
    grants = [g for g in perms["permissions"]["allow"] if g.startswith(("Write(", "Edit("))]
    assert grants, "the stage must be able to write something"
    stray = f"/{run}/compute_weights.py"
    for grant in grants:
        pattern = grant[grant.index("(") + 1 : -1]
        prefix = pattern[: -len("**")] if pattern.endswith("**") else pattern
        assert not stray.startswith(prefix) or pattern == stray, (
            f"{grant} would permit a scratch script at the run root"
        )


def test_the_run_artifacts_a_stage_must_read_are_not_denied(settings):
    """The over-subtraction direction, which an over-broad deny list would fail.

    A rule denying the run wholesale, or `01-*`, would satisfy every assertion
    above and leave `rb-propose` unable to read the world model it is dispatched
    to work from.
    """
    perms, sandbox, run = settings
    denied = set(perms["permissions"]["deny"]) | {
        f"Read(/{p})" for p in sandbox["sandbox"]["filesystem"]["denyRead"]
    }
    for artifact in ("manifest.json", "01-world-model.json", "02-scenarios.json", "01-claims"):
        assert f"Read(/{run}/{artifact})" not in denied


# --- triage --------------------------------------------------------------------
#
# triage-objective is a barrier pass (no slice id) reading only
# 00-slices.json, so unlike `settings` above these two dispatch it directly
# rather than through the `propose`-shaped fixture. It stands in for the family
# here because a later `rubrica check-refs` reads a file this pass does not,
# which is the asymmetry the second test needs.


def test_the_triage_dispatch_denies_the_decisions_log(tmp_path):
    """Every stage's dispatch denies decisions.md: a propose dispatch was
    measured one Read from the run's answer key on 2026-08-13."""
    run = tmp_path / "run"
    run.mkdir()
    perms, _, _ = _paths(_dispatch(tmp_path, "triage-objective", str(run), run=run))
    assert any("decisions.md" in rule for rule in perms["permissions"]["deny"])


def test_dispatch_hands_a_rule_member_its_slice_id():
    """triage-rule is a fan-out stage like extract and instantiate/challenge,
    so its dispatch case must hand the member its own slice id -- the shard
    filename `slice_shard` resolves against -- the same way extract hands an
    artifact_id and instantiate/challenge hand a scenario_id."""
    script = SCRIPT.read_text()
    assert "triage-rule)" in script
    assert "Your slice_id" in script


def test_dispatch_hands_a_propose_member_its_batch_id(tmp_path):
    """propose is a fan-out over the round's batch partition, so its dispatch
    case must hand the member its own batch_id -- the key it resolves against
    `02-batches/round-N.json` to find its own hole_refs.

    Asserted against the *composed prompt*, not against the script's source.
    A `"propose)" in script` grep passes on a rule that is present and
    unreachable, which is the weakness the script's own print-settings comment
    names; reading the prompt file proves the arm is reached. Whitespace is
    split rather than pinned, because the arms are column-aligned and a
    realignment is not a behaviour change.
    """
    run = tmp_path / "run"
    run.mkdir()
    _, _, prompt = _paths(_dispatch(tmp_path, "propose", str(run), "b01", run=run))
    lines = [ln for ln in Path(prompt).read_text().splitlines() if "batch_id" in ln]
    assert lines, "the composed prompt carries no batch_id line"
    assert lines[0].split() == ["Your", "batch_id:", "b01"]


def test_the_triage_dispatch_does_not_deny_a_path_check_refs_reads(tmp_path):
    """The mirror of the rule that cost two wrong denies: 2f93726 measured that
    denying a path check-refs reads makes a stage's own gate fabricate findings.
    triage-objective no longer reads the catalogue itself -- `catalogue_facts`
    on the plan is what it reads instead -- and its own gate cannot either,
    since its contract is `invokes = ["validate"]`. What a deny would break is
    a *later* `rubrica check-refs`: check_catalogue and check_slices both read
    the file, and RUN_DENY is one global list rather than a per-stage one, so a
    path denied here is denied to every dispatch whose gate does run it."""
    run = tmp_path / "run"
    run.mkdir()
    perms, sandbox, _ = _paths(_dispatch(tmp_path, "triage-objective", str(run), run=run))
    denied = set(perms["permissions"]["deny"]) | {
        f"Read(/{p})" for p in sandbox["sandbox"]["filesystem"]["denyRead"]
    }
    assert not any("00-catalogue.json" in rule for rule in denied)


# --- the re-seed append -------------------------------------------------------
#
# rb-orchestrate step 227 and rb-instantiate section 1 agree on the payload and it
# is two fields: the verdict's `alternative_answers` and its `notes`. The parent
# spec calls a paraphrased notice "the orchestrator's conclusion wearing a
# finding's clothes", so what these tests hold is not that the script declines to
# paraphrase -- it is that a copy is the only thing it can produce.

VERDICT = {
    "schema_version": "0.1",
    "scenario_id": "scn-001",
    "uniquely_determined": False,
    "derivable_without_guessing": True,
    "minimum_tool_calls_found": 1,
    "verdict": "re-seed",
    "alternative_answers": [
        {"answer": "CANARY-ALT-ANSWER", "world_consistent_reason": "CANARY-REASON"}
    ],
    "flags": ["CANARY-FLAG"],
    "notes": "CANARY-NOTES",
}


def _run_with_verdict(tmp_path, verdict=None, sid="scn-001"):
    run = tmp_path / "run"
    (run / "05-verdicts").mkdir(parents=True, exist_ok=True)
    (run / "05-verdicts" / f"{sid}.json").write_text(json.dumps(verdict or VERDICT))
    return run


def test_a_reseed_dispatch_carries_the_two_verdict_fields_verbatim(tmp_path):
    run = _run_with_verdict(tmp_path)
    _, _, prompt_file = _paths(
        _dispatch(tmp_path, "instantiate", str(run), "scn-001", run=run, RUBRICA_RESEED="1")
    )
    prompt = Path(prompt_file).read_text()
    assert "CANARY-ALT-ANSWER" in prompt
    assert "CANARY-REASON" in prompt
    assert "CANARY-NOTES" in prompt


def test_a_reseed_dispatch_carries_nothing_but_those_two_fields(tmp_path):
    """The over-inclusion direction, which a `cat the verdict` implementation fails.

    `verdict` and `minimum_tool_calls_found` are the adversary's *conclusions*;
    handing them over invites the member to defer rather than re-judge, which
    rb-instantiate's section 1 rules out in as many words.
    """
    run = _run_with_verdict(tmp_path)
    _, _, prompt_file = _paths(
        _dispatch(tmp_path, "instantiate", str(run), "scn-001", run=run, RUBRICA_RESEED="1")
    )
    prompt = Path(prompt_file).read_text()
    assert "CANARY-FLAG" not in prompt
    assert "minimum_tool_calls_found" not in prompt
    assert "uniquely_determined" not in prompt


def test_an_empty_alternatives_list_is_passed_through_rather_than_dropped(tmp_path):
    """Empty is a *shape*, not a missing value.

    rb-instantiate section 1: an empty `alternative_answers` with populated notes
    is the other defect class -- an undeclared call, or a disputed oracle -- and the
    notes are then the entire reason. A script that omitted the empty field would
    hide which of the two shapes arrived.
    """
    run = _run_with_verdict(tmp_path, {**VERDICT, "alternative_answers": []})
    _, _, prompt_file = _paths(
        _dispatch(tmp_path, "instantiate", str(run), "scn-001", run=run, RUBRICA_RESEED="1")
    )
    assert '"alternative_answers": []' in Path(prompt_file).read_text()


def test_no_reseed_flag_means_no_appended_block(tmp_path):
    run = _run_with_verdict(tmp_path)
    _, _, prompt_file = _paths(_dispatch(tmp_path, "instantiate", str(run), "scn-001", run=run))
    prompt = Path(prompt_file).read_text()
    assert "CANARY-NOTES" not in prompt
    assert "re-seed" not in prompt


@pytest.mark.parametrize(
    "verdict_value, sid, stage, expected_in_stderr",
    [
        ("accept", "scn-001", "instantiate", "not 're-seed'"),
        ("reject", "scn-001", "instantiate", "not 're-seed'"),
    ],
)
def test_a_reseed_notice_for_a_non_reseed_verdict_is_a_usage_error(
    tmp_path, verdict_value, sid, stage, expected_in_stderr
):
    """Inventing an objection is the same defect as paraphrasing one."""
    run = _run_with_verdict(tmp_path, {**VERDICT, "verdict": verdict_value}, sid=sid)
    proc = _dispatch(tmp_path, stage, str(run), sid, run=run, RUBRICA_RESEED="1")
    assert proc.returncode == 2
    assert expected_in_stderr in proc.stderr


def test_a_reseed_notice_to_a_stage_that_takes_none_is_a_usage_error(tmp_path):
    run = _run_with_verdict(tmp_path)
    proc = _dispatch(tmp_path, "reconcile-subjects", str(run), run=run, RUBRICA_RESEED="1")
    assert proc.returncode == 2
    assert "only to instantiate" in proc.stderr


def test_a_reseed_notice_with_no_verdict_file_is_a_usage_error(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    proc = _dispatch(tmp_path, "instantiate", str(run), "scn-001", run=run, RUBRICA_RESEED="1")
    assert proc.returncode == 2
    assert "no verdict to re-seed from" in proc.stderr


# --- the rejection notice -----------------------------------------------------
#
# rb-score's Inputs section calls this "a whole kind of dispatch rather than an
# edge case": score may be re-dispatched after rb-challenge has judged, to record
# a rejection and recompute against it. Its `reads` still exclude `05-verdicts/`,
# so the quoted fields are the only way a rejection reaches it.
#
# The payload is three fields -- `uniquely_determined`, `derivable_without_guessing`
# and `notes`. What must stay out is `rejected_reason`: rb-score says the enum is
# its own and a notice that had already chosen from it "would be the
# conclusion-passing the orchestrator's own rules forbid". `verdict` and `flags`
# stay out for the reason they stay out of the re-seed block.
#
# Measured on 2026-08-14, when this mode was added mid-run: widening the jq
# projection to the whole verdict turns the over-inclusion test red; narrowing it
# to `{notes}` turns the verbatim test red; dropping the accept guard turns
# test_a_rejection_notice_for_an_accepted_verdict_is_a_usage_error red while
# leaving the rest green.

REJECT_VERDICT = {
    "schema_version": "0.1",
    "scenario_id": "scn-042",
    "uniquely_determined": False,
    "derivable_without_guessing": False,
    "minimum_tool_calls_found": 2,
    "verdict": "reject",
    "alternative_answers": [
        {"answer": "CANARY-REJECT-ALT", "world_consistent_reason": "CANARY-REJECT-REASON"}
    ],
    "flags": ["CANARY-REJECT-FLAG"],
    "notes": "CANARY-REJECT-NOTES",
}


def test_a_rejection_notice_carries_the_three_verdict_fields_verbatim(tmp_path):
    run = _run_with_verdict(tmp_path, REJECT_VERDICT, sid="scn-042")
    _, _, prompt_file = _paths(
        _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT="scn-042")
    )
    prompt = Path(prompt_file).read_text()
    assert "CANARY-REJECT-NOTES" in prompt
    assert '"uniquely_determined": false' in prompt
    assert '"derivable_without_guessing": false' in prompt
    assert "scn-042" in prompt


def test_a_rejection_notice_never_carries_the_reason_or_the_conclusions(tmp_path):
    """The over-inclusion direction, and `rejected_reason` is the load-bearing one.

    A notice that named the reason would pick from an enum rb-score says is its
    own. The adversary's `flags` and `alternative_answers` are its conclusions and
    belong no more here than in the re-seed block.
    """
    run = _run_with_verdict(tmp_path, REJECT_VERDICT, sid="scn-042")
    _, _, prompt_file = _paths(
        _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT="scn-042")
    )
    prompt = Path(prompt_file).read_text()
    assert "rejected_reason" not in prompt
    assert "CANARY-REJECT-FLAG" not in prompt
    assert "CANARY-REJECT-ALT" not in prompt
    assert "minimum_tool_calls_found" not in prompt


def test_a_rejection_notice_covers_every_id_it_is_given(tmp_path):
    run = _run_with_verdict(tmp_path, REJECT_VERDICT, sid="scn-042")
    second = {**REJECT_VERDICT, "scenario_id": "scn-043", "notes": "CANARY-SECOND-NOTES"}
    (run / "05-verdicts" / "scn-043.json").write_text(json.dumps(second))
    _, _, prompt_file = _paths(
        _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT="scn-042 scn-043")
    )
    prompt = Path(prompt_file).read_text()
    assert "CANARY-REJECT-NOTES" in prompt
    assert "CANARY-SECOND-NOTES" in prompt


def test_a_rejection_notice_to_a_stage_that_takes_none_is_a_usage_error(tmp_path):
    run = _run_with_verdict(tmp_path, REJECT_VERDICT, sid="scn-042")
    proc = _dispatch(tmp_path, "propose", str(run), run=run, RUBRICA_REJECT="scn-042")
    assert proc.returncode == 2
    assert "only to score" in proc.stderr


def test_a_rejection_notice_for_an_accepted_verdict_is_a_usage_error(tmp_path):
    """Inventing a rejection is the same defect as inventing an objection."""
    run = _run_with_verdict(tmp_path, {**REJECT_VERDICT, "verdict": "accept"}, sid="scn-042")
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT="scn-042")
    assert proc.returncode == 2
    assert "would invent one" in proc.stderr


def test_a_rejection_notice_with_no_verdict_file_is_a_usage_error(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT="scn-042")
    assert proc.returncode == 2
    assert "no verdict to build a rejection notice from" in proc.stderr


def test_a_second_reseed_carried_as_a_rejection_announces_the_escalation(tmp_path):
    """rb-orchestrate maps a second re-seed to a rejection, so the id is accepted.

    It is announced on stderr rather than carried silently because the escalation
    is the orchestrator's ruling and not something the verdict file says. Measured
    on this run: the announcement is also what let a misapplication of that rule
    be caught afterwards, when the escalated scenario had never actually received
    a second re-seed verdict.
    """
    run = _run_with_verdict(tmp_path, {**REJECT_VERDICT, "verdict": "re-seed"}, sid="scn-042")
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT="scn-042")
    assert proc.returncode == 0
    assert "re-seed" in proc.stderr and "treat as a rejection" in proc.stderr


# --- the calibration rejection notice -------------------------------------------
#
# An artifact instance that fails calibration after its one re-dispatch is
# rejected through rb-score, with `failed_calibration`. The challenge verdict
# decides first. `reject` or `re-seed` gives today's challenge notice, whatever
# 05-calibration/ holds. `accept` gives the calibration notice only when check-refs
# would call the scenario's calibration verdict current and failing
# (refs.calibration_states). An out-of-date, missing or malformed verdict is
# exit 2, with one stderr line that says to run `rubrica calibrate --run` first.
# The notice names the reason, because a code stage found the failure and only
# one reason describes it, and it quotes the verdict's `findings` as `jq` prints
# them.
#
# These tests build the toy artifact run up to challenge and run the calibrate
# stage over it, so each verdict is the one the code writes, and it is current
# until a test changes a file it records. Challenge accepted both instances.
#
# Measured on 2026-12-16, each mutation made in place in the script and reverted
# after. A stale or malformed verdict treated as failing turns the out-of-date
# test and every malformed case red. Reading the calibration verdict before a
# challenge `reject` turns the reject-wins and side-by-side tests red. A bare
# `05-calibration/<sid>.json` path turns the unsafe-id test red. Without the
# `try` around the lookup, the unsafe-id and unopenable tests go red (a traceback).
# "Run calibrate" with no state and no file turns the tool-scenario test red, and
# a stray file treated as nothing turns the held-to-nothing test red. Quoting the
# whole verdict, or no `continue` after the calibration notice, turns the
# failed-calibration and side-by-side tests red. One heading for both notices, or
# no stderr note, turns the failed-calibration test red.

# tests/toy_artifact.py's ARTIFACT_SIDS. _calibrated_artifact_run checks it.
PLAN, QUIET = "scn-plan", "scn-quiet"


def _calibrated_artifact_run(tmp_path, *, failing=True):
    """-> the root of the toy artifact run up to challenge, with calibrate run over it.

    With `failing`, scn-plan's reference_b scores below 1.0 first, so its
    verdict is current and has `ok: false`. scn-quiet's verdict passes.
    """
    from rubrica.calibrate_stage import calibrate_run
    from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run, reference_b_below_1

    assert (PLAN, QUIET) == ARTIFACT_SIDS
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    if failing:
        reference_b_below_1(run, PLAN)
    calibrate_run(run)
    assert json.loads(run.calibration(PLAN).read_text())["ok"] is (not failing)
    return run.root


def _calibration(run, sid=PLAN):
    return run / "05-calibration" / f"{sid}.json"


def _set_challenge_verdict(run, sid, **over):
    path = run / "05-verdicts" / f"{sid}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **over}), encoding="utf-8")


def _the_calibrate_line(proc):
    """-> the one stderr line that says to run `rubrica calibrate --run` first."""
    [line] = [text for text in proc.stderr.splitlines() if "rubrica calibrate --run" in text]
    return line


def test_a_failed_calibration_builds_a_rejection_notice(tmp_path):
    """Challenge accepted the instance, and its current calibration verdict fails it.

    The notice names `failed_calibration` and quotes the findings verbatim. The
    rest of the verdict stays out, and so does the challenge verdict: it accepted,
    so its fields are no reason for this rejection.
    """
    run = _calibrated_artifact_run(tmp_path)
    findings = json.loads(_calibration(run).read_text())["findings"]
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    _, _, prompt_file = _paths(proc)
    prompt = Path(prompt_file).read_text()
    assert "failed_calibration" in prompt
    assert json.dumps(findings, indent=2, ensure_ascii=False) in prompt
    assert f"05-calibration/{PLAN}.json" in prompt
    for key in ("probes", "checks", "thresholds", "inputs"):
        assert f'"{key}":' not in prompt, key
    challenge = json.loads((run / "05-verdicts" / f"{PLAN}.json").read_text())
    assert challenge["notes"] not in prompt
    assert "uniquely_determined" not in prompt, "the challenge notice was built as well"
    # This script does not count the one re-dispatch, so it says that it carries
    # the caller's ruling, as it does for an escalated re-seed.
    assert "failed_calibration" in proc.stderr


def test_a_passing_calibration_is_no_rejection(tmp_path):
    """`ok: true` and an `accept` verdict: exit 2, and nothing is dispatched."""
    run = _calibrated_artifact_run(tmp_path, failing=False)
    proc, record = _dispatch_with_stub_claude(
        tmp_path, "score", str(run), run=run, expect_exit=2, RUBRICA_REJECT=PLAN
    )
    assert "would invent one" in proc.stderr
    assert not record.exists(), "the stub was dispatched"


@pytest.mark.parametrize("challenge", ["reject", "re-seed"])
def test_a_challenge_reject_wins_over_a_failing_calibration(tmp_path, challenge):
    """A `reject` or `re-seed` verdict gives today's notice, whatever 05-calibration/ holds.

    The failing verdict here may be an old one: the calibration verdict is not
    moved aside when rb-instantiate is re-dispatched, and a re-challenge can
    reject before calibrate runs again.
    """
    run = _calibrated_artifact_run(tmp_path)
    _set_challenge_verdict(
        run, PLAN, verdict=challenge, uniquely_determined=False, notes="CANARY-PLAN-REJECT"
    )
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    _, _, prompt_file = _paths(proc)
    prompt = Path(prompt_file).read_text()
    assert "CANARY-PLAN-REJECT" in prompt
    assert '"uniquely_determined": false' in prompt
    assert "failed_calibration" not in prompt
    assert "failed_calibration" not in proc.stderr


def test_one_notice_carries_a_failed_calibration_and_a_challenge_rejection(tmp_path):
    run = _calibrated_artifact_run(tmp_path)
    _set_challenge_verdict(run, QUIET, verdict="reject", notes="CANARY-QUIET-NOTES")
    findings = json.loads(_calibration(run).read_text())["findings"]
    _, _, prompt_file = _paths(
        _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=f"{PLAN} {QUIET}")
    )
    prompt = Path(prompt_file).read_text()
    assert json.dumps(findings, indent=2, ensure_ascii=False) in prompt
    assert "CANARY-QUIET-NOTES" in prompt
    plan_notes = json.loads((run / "05-verdicts" / f"{PLAN}.json").read_text())["notes"]
    assert plan_notes not in prompt, "scn-plan's accept verdict was quoted"


def test_an_out_of_date_failing_calibration_is_exit_2(tmp_path):
    """A failing verdict whose instance file changed after calibrate wrote it.

    It may describe an instance that no longer exists, so it is no evidence for a
    rejection until calibrate runs again. Exit 2, and nothing is dispatched.
    """
    run = _calibrated_artifact_run(tmp_path)
    seed = run / "04-instances" / PLAN / "seed.json"
    seed.write_text(seed.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    proc, record = _dispatch_with_stub_claude(
        tmp_path, "score", str(run), run=run, expect_exit=2, RUBRICA_REJECT=PLAN
    )
    line = _the_calibrate_line(proc)
    assert str(_calibration(run)) in line
    assert "out of date" in line
    assert f"rubrica calibrate --run {run}" in line
    assert not record.exists(), "the stub was dispatched"


def test_an_accepted_instance_with_no_calibration_verdict_is_exit_2(tmp_path):
    run = _calibrated_artifact_run(tmp_path)
    _calibration(run).unlink()
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    assert proc.returncode == 2, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    line = _the_calibrate_line(proc)
    assert str(_calibration(run)) in line
    assert "missing" in line


def _without(key):
    return lambda verdict: json.dumps({k: v for k, v in verdict.items() if k != key})


@pytest.mark.parametrize(
    "rewrite",
    [
        lambda verdict: "{not json",
        lambda verdict: "",
        lambda verdict: json.dumps(verdict) + " " + json.dumps(verdict),
        lambda verdict: "[]",
        lambda verdict: json.dumps({**verdict, "ok": "false"}),
        _without("ok"),
        lambda verdict: json.dumps({**verdict, "findings": []}),
        lambda verdict: json.dumps({**verdict, "findings": "x"}),
        _without("findings"),
    ],
    ids=[
        "not-json",
        "empty-file",
        "two-documents",
        "not-an-object",
        "ok-a-string",
        "no-ok",
        "findings-empty",
        "findings-a-string",
        "no-findings",
    ],
)
def test_a_malformed_calibration_verdict_is_exit_2(tmp_path, rewrite):
    """Each shape check-refs calls malformed, made from the real failing verdict."""
    run = _calibrated_artifact_run(tmp_path)
    path = _calibration(run)
    path.write_text(rewrite(json.loads(path.read_text())), encoding="utf-8")
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    assert proc.returncode == 2, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    line = _the_calibrate_line(proc)
    assert str(path) in line
    assert "malformed" in line


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_a_calibration_verdict_that_cannot_be_opened_is_exit_2(tmp_path):
    """One stderr line from the script, not a traceback."""
    run = _calibrated_artifact_run(tmp_path)
    path = _calibration(run)
    path.chmod(0o000)
    try:
        proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    finally:
        path.chmod(0o644)
    assert proc.returncode == 2, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    assert "Traceback" not in proc.stderr
    assert str(path) in proc.stderr


def test_an_unsafe_scenario_id_reads_no_calibration_path(tmp_path):
    """The calibration path comes from RunPaths.calibration, which applies safe_segment."""
    run = tmp_path / "run"
    (run / "05-verdicts" / "sub").mkdir(parents=True)
    accept = {**REJECT_VERDICT, "verdict": "accept"}
    (run / "05-verdicts" / "sub" / "scn.json").write_text(json.dumps(accept))
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT="sub/scn")
    assert proc.returncode == 2
    assert "unsafe path segment" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_an_accepted_tool_scenario_keeps_todays_message(tmp_path):
    """A run with no pack: the stderr is today's, byte for byte.

    calibrate writes no verdict for a tool scenario, so there is nothing to run
    `rubrica calibrate --run` for, and the message must not say so.
    """
    from tests.toy import SIDS, build_toy_run

    run = build_toy_run(tmp_path / "runs", upto="challenge").root
    sid = SIDS[0]
    assert json.loads((run / "05-verdicts" / f"{sid}.json").read_text())["verdict"] == "accept"
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=sid)
    assert proc.returncode == 2
    assert (
        proc.stderr == f"{sid}'s verdict is 'accept'; a rejection notice for it would invent one\n"
    )


def test_a_calibration_verdict_check_refs_holds_to_nothing_is_exit_2(tmp_path):
    """A verdict file for a scenario that is not an active artifact instance.

    calibration_states has no entry for it, so nothing says whether it is
    current. It is no evidence for a rejection, and the line says so. The line
    does not tell the caller to run calibrate: calibrate never removes a
    verdict, and it writes none for a tool scenario, so running it cannot help.
    """
    from tests.toy import SIDS, build_toy_run

    run = build_toy_run(tmp_path / "runs", upto="challenge").root
    sid = SIDS[0]
    stray = run / "05-calibration" / f"{sid}.json"
    stray.parent.mkdir()
    stray.write_text('{"ok": false, "findings": [{"file": "task.json", "message": "m"}]}')
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=sid)
    assert proc.returncode == 2, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    assert proc.stderr == (
        f"cannot build a rejection notice for {sid}: its calibration verdict {stray} is not "
        "about an active artifact instance\n"
    )


# --- the task_defect rejection notice --------------------------------------------
#
# A task ruled a task defect at gate 4 to be removed is removed through rb-score,
# with `task_defect`. Its challenge verdict is `accept` and its calibration passes,
# so neither of the two notices above has anything to say. The script's one Python
# call selects the scenario by rulings.task_defect_ids, the tasks to remove: here,
# a task with a task_defect ruled with --remove. The notice quotes that task's
# rulings (rulings.task_defects): each task_defect on an assertion cause in force
# for it (rulings.names_a_task_defect). A task_defect that asks for a fix, any
# other ruling, an overruled entry, and a task_defect on a cause that is not an
# assertion cause leave the "would invent one" exit 2 as it was.
#
# These tests build the toy artifact run with calibrate run over it, both
# verdicts passing, and write 07-rulings.json by hand: the script reads only the
# file, so the trials a ruling was made on are not needed here.

_RULED_AT = "2026-12-28T09:00:00Z"

TASK_DEFECT_HEADING = (
    "The following scenarios were ruled task defects at gate 4. The reason to\n"
    "record for each is `task_defect`. For each, the rulings in force:\n"
)


def _ruling(cause, ruling="task_defect", sid=PLAN, remove=False):
    return {
        "scenario_id": sid,
        "cause_id": cause,
        "ruling": ruling,
        **({"remove": True} if remove else {}),
        "reason": f"CANARY {ruling} on {sid} {cause}",
        "recorded_at": _RULED_AT,
        "pack_sha256": "a" * 64 if ruling == "pack_defect" else None,
    }


def _write_rulings(run, *entries):
    """-> 07-rulings.json, written by hand with `entries`, in the order given."""
    run_id = json.loads((run / "manifest.json").read_text())["run_id"]
    path = run / "07-rulings.json"
    payload = {"schema_version": "0.1", "run_id": run_id, "rulings": list(entries)}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _would_invent_one(sid=PLAN):
    return f"{sid}'s verdict is 'accept'; a rejection notice for it would invent one\n"


def test_a_task_defect_notice_quotes_the_rulings_in_force(tmp_path):
    """The task_defects in force for scn-plan, which one ruled with --remove makes a
    task to remove, in the file's order.

    An agent_error, an entry overruled since, a task_defect on a validity cause,
    and scn-quiet's task_defect stay out. Neither the challenge notice nor the
    calibration notice is built.
    """
    run = _calibrated_artifact_run(tmp_path, failing=False)
    north, south = "assertion:r-north", "assertion:r-south"
    entries = [
        _ruling("incomplete", "agent_error"),
        _ruling(north, "agent_error"),
        _ruling(south, remove=True),
        _ruling("validity:dangling", remove=True),
        _ruling(north),
        _ruling(south, sid=QUIET, remove=True),
    ]
    path = _write_rulings(run, *entries)
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    _, _, prompt_file = _paths(proc)
    prompt = Path(prompt_file).read_text()
    quoted = json.dumps([entries[2], entries[4]], indent=2, ensure_ascii=False)
    assert prompt.endswith(
        f"\n\n{TASK_DEFECT_HEADING}\n{PLAN}, quoted verbatim from {path}:\n\n{quoted}\n\n"
    ), prompt
    for entry in (entries[0], entries[1], entries[3], entries[5]):
        assert entry["reason"] not in prompt, entry
    assert "uniquely_determined" not in prompt, "the challenge notice was built as well"
    assert "failed_calibration" not in prompt, "the calibration notice was built as well"
    assert proc.stderr == ""


@pytest.mark.parametrize(
    "entries",
    [
        None,
        [_ruling("incomplete", "agent_error"), _ruling("assertion:r-south", "pack_defect")],
        [_ruling("assertion:r-south", sid=QUIET, remove=True)],
    ],
    ids=["no-rulings-file", "no-task-defect", "another-scenario"],
)
def test_a_reject_of_an_accepted_scenario_with_no_ruling_is_still_exit_2(tmp_path, entries):
    run = _calibrated_artifact_run(tmp_path, failing=False)
    if entries is not None:
        _write_rulings(run, *entries)
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    assert (proc.returncode, proc.stdout, proc.stderr) == (2, "", _would_invent_one())


def test_a_task_defect_notice_ignores_an_overruled_entry(tmp_path):
    """The last entry for a cause is the one in force: here an agent_error."""
    run = _calibrated_artifact_run(tmp_path, failing=False)
    _write_rulings(
        run,
        _ruling("assertion:r-south", remove=True),
        _ruling("assertion:r-south", "agent_error"),
    )
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    assert (proc.returncode, proc.stdout, proc.stderr) == (2, "", _would_invent_one())


def test_a_task_defect_on_a_validity_cause_gets_no_notice(tmp_path):
    """`rubrica rule` refuses it, so only a hand edit writes one, and it removes nothing."""
    run = _calibrated_artifact_run(tmp_path, failing=False)
    _write_rulings(run, _ruling("validity:dangling", remove=True))
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    assert (proc.returncode, proc.stdout, proc.stderr) == (2, "", _would_invent_one())


def test_a_task_defect_that_asks_for_a_fix_gets_no_removal_notice(tmp_path):
    """A first task_defect, with no --remove, asks for a fix, not a removal: the task is
    not one rulings.task_defect_ids names, so there is no notice to build."""
    run = _calibrated_artifact_run(tmp_path, failing=False)
    _write_rulings(run, _ruling("incomplete", "agent_error"), _ruling("assertion:r-south"))
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    assert (proc.returncode, proc.stdout, proc.stderr) == (2, "", _would_invent_one())


@pytest.mark.parametrize(
    ("text", "why"),
    [("[]", "[] is not of type 'object'"), ("{", None)],
    ids=["a-json-array", "not-json"],
)
def test_a_rulings_file_that_is_not_a_rulings_document_is_exit_2(tmp_path, text, why):
    """One stderr line from the script, as rulings.load words it, not a traceback."""
    run = _calibrated_artifact_run(tmp_path, failing=False)
    path = run / "07-rulings.json"
    path.write_text(text, encoding="utf-8")
    proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    assert proc.returncode == 2, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    start = f"cannot tell whether {PLAN} is ruled a task defect: {path} is not a rulings document: "
    [line] = proc.stderr.splitlines()
    assert line.startswith(start), line
    if why is not None:
        assert line == f"{start}{why}"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_a_rulings_file_that_cannot_be_opened_is_exit_2(tmp_path):
    run = _calibrated_artifact_run(tmp_path, failing=False)
    path = _write_rulings(run, _ruling("assertion:r-south"))
    path.chmod(0o000)
    try:
        proc = _dispatch(tmp_path, "score", str(run), run=run, RUBRICA_REJECT=PLAN)
    finally:
        path.chmod(0o644)
    assert proc.returncode == 2, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    [line] = proc.stderr.splitlines()
    assert line.startswith(f"cannot tell whether {PLAN} is ruled a task defect: "), line
    assert str(path) in line
    assert "Traceback" not in proc.stderr


# --- the fix notice ---------------------------------------------------------------
#
# A first task_defect on a task's assertion cause asks for one fix of the task.
# `rubrica fix-start` writes 07-fixes/<sid>/: fix.json, and a copy of the instance
# under before/. RUBRICA_FIX=1 then dispatches rb-instantiate for that one task. The
# notice quotes fix.json's `answered` with jq: each task_defect ruling the fix
# answers, with its cause's 07-trials.json entry when the fix started. A cause that
# report did not list then has a null `cause`, and the notice says so. Nothing is
# moved aside, because the member changes the instance where it is, and the
# settings deny Write and Edit on its seed.json. RUBRICA_FIX is for instantiate
# only, with a slice, and not with RUBRICA_RESEED or RUBRICA_FINDINGS_FILE. Each
# refusal is exit 2 with one stderr line.
#
# These tests build the toy trials run with test_trials' three trials scored: scn-plan's
# causes are `incomplete` and `assertion:r-south`. They rule the first an agent error
# (entry 0) and the second a task defect (entry 1), and start the fix with `rubrica
# fix-start`, so fix.json is the one fix-start writes.

FIX_HEADING = (
    "This is the one fix of {sid}'s task, after gate 4. Keep seed.json byte for byte and do "
    "not write it. Change or remove only the assertions these rulings name, with their "
    "weights. Add nothing. The references and rationale.md may change. The rulings it "
    "answers, and each cause's evidence from 07-trials.json when the fix started, quoted "
    "verbatim from {path}:"
)
FIX_UNLISTED = (
    "07-trials.json did not list the cause `{cause}` when the fix started, so its `cause` "
    "above is null and there is no evidence to quote for it. Its ruling still names that "
    "assertion, and its reason is above."
)
NO_OPEN_FIX = f"{PLAN} has no open fix; run rubrica fix-start first\n"
CHECKED_ALREADY = (
    "{sid}'s one fix was checked already ({state}); there is no open fix to dispatch\n"
)
# The rubrica commands no member may run, a fix's or any other, each by both
# spellings the allow list grants: bare, and by the venv's path.
FIX_COMMANDS = ("fix-check", "fix-start", "rule")


def _rubrica(*argv):
    """Run `rubrica` in-process with `argv`; it must exit 0."""
    from rubrica import cli as rubrica_cli

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = rubrica_cli.main([str(arg) for arg in argv])
    assert code == 0, f"rubrica {argv[0]} exited {code}: {out.getvalue()}{err.getvalue()}"


def _ruled_trials_run(tmp_path):
    """-> the toy trials run, its three trials scored, and scn-plan's two causes ruled."""
    from tests.harness_run import build_toy_trials_run
    from tests.unit.test_trials import _three_trials

    harness = tmp_path / "harness"
    harness.mkdir()
    run = build_toy_trials_run(tmp_path / "runs")
    _three_trials(run, harness)
    _rubrica("smoke", "--run", run.root, "--runs", harness)
    for cause, ruling in (("incomplete", "agent_error"), ("assertion:r-south", "task_defect")):
        reason = f"CANARY {ruling} on {cause}"
        argv = ("--run", run.root, "--scenario", PLAN, "--cause", cause, "--ruling", ruling)
        _rubrica("rule", *argv, "--reason", reason)
    return run


def _open_fix_run(tmp_path):
    """-> _ruled_trials_run's run, with scn-plan's fix started by `rubrica fix-start`."""
    run = _ruled_trials_run(tmp_path)
    _rubrica("fix-start", "--run", run.root, "--scenario", PLAN)
    return run


def _fix_dispatch(tmp_path, run, *args, **env):
    """The print-settings dispatch of instantiate for scn-plan's fix."""
    return _dispatch(
        tmp_path, "instantiate", str(run.root), *args, run=run.root, RUBRICA_FIX="1", **env
    )


def _covers(grant, path):
    """-> whether a `Tool(/pattern)` grant matches `path`, a pattern ending `/**` included."""
    pattern = grant[grant.index("(") + 2 : -1]
    if pattern.endswith("/**"):
        return path.startswith(pattern[: -len("**")])
    return path == pattern


def test_a_fix_notice_quotes_the_answered_rulings_and_their_evidence(tmp_path):
    """The notice is the brief's heading and fix.json's `answered`, as jq prints it.

    That is the task_defect fix-start recorded, with its cause's 07-trials.json
    entry: its trials' detail lines. The agent_error, which the fix does not
    answer, stays out, and so does the rest of the record. No re-seed or repair
    block is built.
    """
    run = _open_fix_run(tmp_path)
    record = json.loads(run.fix(PLAN).read_text(encoding="utf-8"))
    [answer] = record["answered"]
    assert answer["cause_id"] == "assertion:r-south"
    assert answer["cause"]["trials"], answer
    proc = _fix_dispatch(tmp_path, run, PLAN)
    _, _, prompt_file = _paths(proc)
    prompt = Path(prompt_file).read_text(encoding="utf-8")
    heading = FIX_HEADING.format(sid=PLAN, path=run.fix(PLAN))
    quoted = json.dumps(record["answered"], indent=2, ensure_ascii=False)
    assert prompt.endswith(f"\n\n{heading}\n\n{quoted}\n"), prompt
    for trial in answer["cause"]["trials"]:
        assert json.dumps(trial["detail"], ensure_ascii=False) in prompt
    assert "CANARY agent_error" not in prompt
    for key in ("before", "pack_sha256", "started_at", "scenario_id"):
        assert f'"{key}":' not in prompt, key
    assert "did not list the cause" not in prompt
    assert "re-seed" not in prompt
    assert "A gate reported findings" not in prompt
    assert proc.stderr == ""


def test_a_fix_notice_names_an_answered_cause_the_report_did_not_list(tmp_path):
    """An answer whose `cause` is null is quoted with its cause id and its reason.

    fix-start records a null cause when 07-trials.json did not list the cause when
    the fix started, and still answers its ruling. The notice says there is no
    evidence to quote for it. The record is written as fix-start writes it
    (tests/toy_fix.py), with a second task_defect, on `assertion:r-north`, which
    the report does not list: the script reads only fix.json.
    """
    from rubrica import rulings
    from tests.toy_fix import write_fix

    run = _ruled_trials_run(tmp_path)
    entries = rulings.load(run)
    north = {**entries[1], "cause_id": "assertion:r-north", "reason": "CANARY north reason"}
    write_fix(run, PLAN, answered=[(1, entries[1]), (2, north)])
    record = json.loads(run.fix(PLAN).read_text(encoding="utf-8"))
    assert [a["cause"] is None for a in record["answered"]] == [False, True]
    _, _, prompt_file = _paths(_fix_dispatch(tmp_path, run, PLAN))
    prompt = Path(prompt_file).read_text(encoding="utf-8")
    heading = FIX_HEADING.format(sid=PLAN, path=run.fix(PLAN))
    quoted = json.dumps(record["answered"], indent=2, ensure_ascii=False)
    unlisted = FIX_UNLISTED.format(cause="assertion:r-north")
    assert prompt.endswith(f"\n\n{heading}\n\n{quoted}\n\n{unlisted}\n"), prompt
    assert '"cause_id": "assertion:r-north"' in prompt
    assert '"reason": "CANARY north reason"' in prompt
    assert prompt.count("did not list the cause") == 1


def test_a_fix_dispatch_moves_nothing_aside(tmp_path):
    """The member finds every file of its instance where it was, byte for byte.

    The move-aside runs after the print-only modes, so this one dispatch is real,
    against the stub `claude`, which records what it finds on disk.
    """
    run = _open_fix_run(tmp_path)
    instance = run.instance_dir(PLAN)
    own = [instance / name for name in INSTANCE_FILES if (instance / name).exists()]
    assert len(own) >= 4, own
    before = {path: path.read_bytes() for path in own}
    proc, record = _dispatch_with_stub_claude(
        tmp_path,
        "instantiate",
        str(run.root),
        PLAN,
        run=run.root,
        RUBRICA_FIX="1",
        **_probe_env(tmp_path, own),
    )
    assert record.exists(), "the stub was not dispatched"
    assert _probe(tmp_path) == {str(path): "present" for path in own}
    assert {path: path.read_bytes() for path in own} == before
    assert not (run.root / "superseded").exists()
    assert "moved aside" not in proc.stdout


def test_a_fix_dispatch_cannot_write_the_seed(tmp_path):
    """No Write or Edit grant reaches seed.json, and both are denied by name.

    The other files the fix may change are still granted, and expected.json is
    not. A plain instantiate dispatch of the same task grants the seed, so it is
    the fix that takes it away.
    """
    run = _open_fix_run(tmp_path)
    seed = str(run.seed(PLAN))
    perms, _, _ = _paths(_fix_dispatch(tmp_path, run, PLAN))
    allow, deny = perms["permissions"]["allow"], perms["permissions"]["deny"]
    for tool in ("Write", "Edit"):
        assert f"{tool}(/{seed})" in deny
        grants = [g for g in allow if g.startswith(f"{tool}(")]
        assert grants, f"the fix may {tool} nothing"
        assert not [g for g in grants if _covers(g, seed)], grants
        assert not [g for g in grants if _covers(g, str(run.expected(PLAN)))], grants
        for name in ("task.json", "reference_a.json", "reference_b.json", "rationale.md"):
            assert f"{tool}(/{run.instance_dir(PLAN) / name})" in allow, name
    plain, _, _ = _paths(_dispatch(tmp_path, "instantiate", str(run.root), PLAN, run=run.root))
    assert f"Write(/{seed})" in plain["permissions"]["allow"]
    assert f"Write(/{seed})" not in plain["permissions"]["deny"]


def _not_reads(rules):
    return [rule for rule in rules if not rule.startswith("Read(")]


def _command_denies() -> list[str]:
    """-> the Bash denies of FIX_COMMANDS, each bare and by the venv's path, in order."""
    return [
        f"Bash({prefix} {command} *)"
        for command in FIX_COMMANDS
        for prefix in ("rubrica", f"{REPO}/.venv/bin/rubrica")
    ]


def test_a_fix_dispatch_cannot_check_start_or_rule_its_own_fix(tmp_path):
    """The member keeps `rubrica *` for validate and check-refs, and is denied three commands.

    A `rubrica fix-check` part-way through would check the fix before the member
    is done: a failure puts before/ back and spends the fix. `fix-start` and
    `rule` are the driver's and the person's. Each is denied bare and by the
    venv's path, the two spellings the allow list grants. Besides the Read
    rules, which name the lab and the harness's config dirs, a fix adds exactly
    the two seed rules to the deny list of a plain instantiate dispatch of the
    same task, which denies WebSearch and the three commands, as every dispatch
    does.
    """
    run = _open_fix_run(tmp_path)
    seed = run.seed(PLAN)
    bash = _command_denies()
    fix, _, _ = _paths(_fix_dispatch(tmp_path, run, PLAN))
    assert _not_reads(fix["permissions"]["deny"]) == [
        "WebSearch",
        f"Write(/{seed})",
        f"Edit(/{seed})",
        *bash,
    ]
    assert "Bash(rubrica *)" in fix["permissions"]["allow"]
    assert f"Bash({REPO}/.venv/bin/rubrica *)" in fix["permissions"]["allow"]
    plain, _, _ = _paths(_dispatch(tmp_path, "instantiate", str(run.root), PLAN, run=run.root))
    assert _not_reads(plain["permissions"]["deny"]) == ["WebSearch", *bash]


@pytest.mark.parametrize(
    ("stage", "slice_id"),
    [
        ("propose", None),
        ("score", None),
        ("triage-objective", None),
        ("instantiate", PLAN),
        ("challenge", PLAN),
    ],
)
def test_every_dispatch_denies_the_human_and_driver_commands(tmp_path, stage, slice_id):
    """`rubrica rule` is a person's, and `fix-start` and `fix-check` the driver's: no
    skill a member runs invokes them. So every dispatch denies the three, bare and by the
    venv's path, not only a fix: a score or challenge member, the re-challenge of a
    passed fix included, keeps `rubrica *` for its own validate and no more."""
    run = tmp_path / "run"
    run.mkdir()
    args = [stage, str(run), *([slice_id] if slice_id else [])]
    perms, _, _ = _paths(_dispatch(tmp_path, *args, run=run))
    deny, allow = perms["permissions"]["deny"], perms["permissions"]["allow"]
    assert _not_reads(deny) == ["WebSearch", *_command_denies()]
    assert "Bash(rubrica *)" in allow


@pytest.mark.parametrize("state", ["none", "passed", "failed"])
def test_a_fix_with_no_open_fix_is_exit_2(tmp_path, state):
    """No folder under 07-fixes/ for the task, or a fix checked already.

    fix-start refuses a task whose fix was checked, so only a task with no
    record is told to run it. A checked fix's line names its state as
    fixes.state gives it.
    """
    from rubrica import fixes
    from tests.toy_fix import checked, write_check

    if state == "none":
        run = _ruled_trials_run(tmp_path)
        expected = NO_OPEN_FIX
    else:
        run = _open_fix_run(tmp_path)
        problems = ["CANARY problem"] if state == "failed" else []
        write_check(run, PLAN, checked(run, PLAN, problems=problems))
        assert fixes.state(fixes.load(run, PLAN)) == state
        expected = CHECKED_ALREADY.format(sid=PLAN, state=state)
    proc = _fix_dispatch(tmp_path, run, PLAN)
    assert (proc.returncode, proc.stdout, proc.stderr) == (2, "", expected)


def test_a_fix_with_an_unsafe_scenario_id_has_no_open_fix(tmp_path):
    """As fix-check reads it: an id that is no safe path segment names no fix folder."""
    run = tmp_path / "run"
    run.mkdir()
    proc = _dispatch(tmp_path, "instantiate", str(run), "scn..plan", run=run, RUBRICA_FIX="1")
    assert (proc.returncode, proc.stdout, proc.stderr) == (
        2,
        "",
        "scn..plan has no open fix; run rubrica fix-start first\n",
    )


def _without_answered(path):
    record = json.loads(path.read_text(encoding="utf-8"))
    del record["answered"]
    path.write_text(json.dumps(record), encoding="utf-8")


@pytest.mark.parametrize(
    ("rewrite", "why"),
    [
        (lambda path: path.write_text("{", encoding="utf-8"), None),
        (lambda path: path.write_text("[]", encoding="utf-8"), "[] is not of type 'object'"),
        (_without_answered, "'answered' is a required property"),
        (lambda path: path.unlink(), None),
    ],
    ids=["not-json", "a-json-array", "no-answered", "no-fix-json"],
)
def test_a_fix_record_that_is_not_one_is_exit_2(tmp_path, rewrite, why):
    """One stderr line, in the words fix-start and rule give it, and no traceback.

    The words are rulings.not_a_fix_record's, with fixes.load's reason.
    """
    from rubrica import fixes, rulings

    run = _open_fix_run(tmp_path)
    rewrite(run.fix(PLAN))
    proc = _fix_dispatch(tmp_path, run, PLAN)
    assert (proc.returncode, proc.stdout) == (2, ""), proc.stderr
    [line] = proc.stderr.splitlines()
    with pytest.raises(fixes.FixUnreadable) as caught:
        fixes.load(run, PLAN)
    assert line == rulings.not_a_fix_record(run, PLAN, caught.value.why)
    start = f"{run.fix_dir(PLAN)} is not a fix record: "
    assert line.startswith(start), line
    if why is not None:
        assert line == f"{start}{why}"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_a_fix_record_that_cannot_be_opened_is_exit_2(tmp_path):
    run = _open_fix_run(tmp_path)
    path = run.fix(PLAN)
    path.chmod(0o000)
    try:
        proc = _fix_dispatch(tmp_path, run, PLAN)
    finally:
        path.chmod(0o644)
    assert (proc.returncode, proc.stdout) == (2, ""), proc.stderr
    [line] = proc.stderr.splitlines()
    assert line.startswith(f"cannot read the fix of {PLAN}: "), line
    assert str(path) in line


def test_a_fix_record_jq_cannot_read_is_exit_2(tmp_path):
    """The quote is jq's: a jq that fails on fix.json is one stderr line, not a bare prompt.

    rubrica's own reader holds the record first, so this jq is a stub that fails
    only when it is handed fix.json, and runs the real jq otherwise.
    """
    run = _open_fix_run(tmp_path)
    bin_dir = tmp_path / "jq-bin"
    bin_dir.mkdir()
    stub = bin_dir / "jq"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        'for a in "$@"; do\n'
        '  case "$a" in */fix.json) echo "jq: error: CANARY" >&2; exit 2 ;; esac\n'
        "done\n"
        f'exec {shutil.which("jq")} "$@"\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    proc = _fix_dispatch(
        tmp_path, run, PLAN, PATH=_path_with(bin_dir, _bwrap_dir(tmp_path, works=True))
    )
    assert (proc.returncode, proc.stdout) == (2, ""), proc.stderr
    assert proc.stderr == f"jq cannot read {run.fix(PLAN)}; there is no fix notice to quote\n"


@pytest.mark.parametrize("which", ["reseed", "findings"])
def test_a_fix_with_reseed_or_findings_is_exit_2(tmp_path, which):
    """A fix carries its own notice and no other, even when the fix is open."""
    run = _open_fix_run(tmp_path)
    if which == "reseed":
        env = {"RUBRICA_RESEED": "1"}
    else:
        findings = tmp_path / "findings.txt"
        findings.write_text("[refs] CANARY-GATE-FINDING\n", encoding="utf-8")
        env = {"RUBRICA_FINDINGS_FILE": str(findings)}
    proc = _fix_dispatch(tmp_path, run, PLAN, **env)
    assert (proc.returncode, proc.stdout, proc.stderr) == (
        2,
        "",
        "RUBRICA_FIX cannot be set with RUBRICA_RESEED or RUBRICA_FINDINGS_FILE; a fix "
        "dispatch carries its own notice and no other\n",
    )


def test_a_fix_without_a_slice_is_exit_2(tmp_path):
    run = _open_fix_run(tmp_path)
    proc = _fix_dispatch(tmp_path, run)
    assert (proc.returncode, proc.stdout, proc.stderr) == (
        2,
        "",
        "RUBRICA_FIX needs the scenario_id of the task whose fix is dispatched\n",
    )


@pytest.mark.parametrize(
    ("stage", "slice_id"), [("challenge", PLAN), ("score", None), ("extract", "art-1")]
)
def test_a_fix_for_another_stage_is_exit_2(tmp_path, stage, slice_id):
    run = tmp_path / "run"
    run.mkdir()
    args = [stage, str(run)] + ([slice_id] if slice_id else [])
    proc = _dispatch(tmp_path, *args, run=run, RUBRICA_FIX="1")
    assert (proc.returncode, proc.stdout, proc.stderr) == (
        2,
        "",
        f"RUBRICA_FIX applies only to instantiate; {stage} takes no fix notice\n",
    )


def test_no_fix_flag_means_no_fix_notice(tmp_path):
    """An open fix alone changes nothing: without RUBRICA_FIX the dispatch is as before."""
    run = _open_fix_run(tmp_path)
    proc = _dispatch(tmp_path, "instantiate", str(run.root), PLAN, run=run.root)
    perms, _, prompt_file = _paths(proc)
    assert "one fix" not in Path(prompt_file).read_text(encoding="utf-8")
    assert not [rule for rule in perms["permissions"]["deny"] if rule.startswith("Write(")]


# --- the repair append --------------------------------------------------------
#
# The first of the two appends the design sanctions, and the one this script did
# not implement until a `check-refs` finding needed routing back to rb-challenge.
# It takes a file rather than a string so the appended text is a gate's own bytes.


def test_a_repair_dispatch_carries_the_gate_findings_verbatim(tmp_path):
    findings = tmp_path / "findings.txt"
    findings.write_text(
        "[refs] runs/r/05-verdicts/scn-042.json#/minimum_tool_calls_found: CANARY-GATE-FINDING\n"
    )
    run = _run_with_verdict(tmp_path, REJECT_VERDICT, sid="scn-042")
    _, _, prompt_file = _paths(
        _dispatch(
            tmp_path,
            "challenge",
            str(run),
            "scn-042",
            run=run,
            RUBRICA_FINDINGS_FILE=str(findings),
        )
    )
    assert "CANARY-GATE-FINDING" in Path(prompt_file).read_text()


def test_an_empty_findings_file_is_a_usage_error(tmp_path):
    """A repair dispatch carrying nothing is indistinguishable from a first one.

    Measured on the parsec run: a plain challenge re-dispatch found a complete
    verdict already in its one `writes` slot and correctly declined to re-judge,
    so the repair was a silent no-op. Exit 2 rather than a quiet no-append.
    """
    empty = tmp_path / "empty.txt"
    empty.write_text("")
    run = _run_with_verdict(tmp_path, REJECT_VERDICT, sid="scn-042")
    proc = _dispatch(
        tmp_path, "challenge", str(run), "scn-042", run=run, RUBRICA_FINDINGS_FILE=str(empty)
    )
    assert proc.returncode == 2
    assert "empty or missing" in proc.stderr


def test_no_findings_file_means_no_repair_block(tmp_path):
    run = _run_with_verdict(tmp_path, REJECT_VERDICT, sid="scn-042")
    _, _, prompt_file = _paths(_dispatch(tmp_path, "challenge", str(run), "scn-042", run=run))
    assert "A gate reported findings" not in Path(prompt_file).read_text()


def test_nothing_check_refs_reads_is_ever_denied(tmp_path):
    """The guard that would have caught two wrong denies, derived from refs.py.

    Four skills' contracts oblige them to invoke `check-refs`, and that subprocess
    runs inside the member's sandbox. So denying an artifact hides it from the
    *checker* as well, and bubblewrap masks a denied path to a character device --
    neither absent nor readable.

    MEASURED on 2026-08-13: with `$RUN/05-verdicts` denied to `instantiate`, the
    scn-005 re-seed's own `check-refs` reported ten fabricated "instance scn-XXX has
    no verdict" findings while the identical command outside the sandbox exited 0.
    That is the `1`-naming-the-wrong-artifact failure this repository already
    records for an unreadable `01-claims/`. `07-report.json` was the same mistake
    unbitten: `refs.py` reads it at :115 and :1279, and no run had reached smoke.

    Asserting against `refs._readable_targets` rather than a hand-list means a
    future check-refs that starts reading `decisions.md` fails this test instead of
    silently fabricating findings in a live dispatch.

    **It has to run against a populated run, and the first version did not.**
    `_readable_targets` enumerates instances and verdicts with `list_json`, so on an
    empty directory those contribute nothing and a `05-verdicts` deny sails through
    — measured: restoring that exact deny left this test green. That is the
    fixture-cannot-reach weakness, so the fixture is now a full toy run carrying
    real verdict files.
    """
    from rubrica.paths import RunPaths
    from rubrica.refs import _readable_targets
    from tests.toy import build_toy_run

    # upto=None builds through challenge, so 05-verdicts/ and 04-instances/ are
    # populated and reachable by _readable_targets.
    run_paths = build_toy_run(tmp_path / "runs")
    run = run_paths.root
    perms, sandbox, _ = _paths(_dispatch(tmp_path, "instantiate", str(run), "scn-001", run=run))
    resolved = run.resolve()

    denied_run_paths = {
        Path(p) for p in sandbox["sandbox"]["filesystem"]["denyRead"] if str(resolved) in p
    }
    # permissions.deny carries the same intent in "Read(/abs)" form
    denied_run_paths |= {
        Path(r[len("Read(/") : -1])
        for r in perms["permissions"]["deny"]
        if r.startswith("Read(/") and str(resolved) in r and not r.endswith("/**)")
    }

    read_by_check_refs = {p.resolve() for p in _readable_targets(RunPaths(resolved))}
    for denied in denied_run_paths:
        for target in read_by_check_refs:
            assert denied != target and denied not in target.parents, (
                f"{denied} is denied but check-refs reads {target}; a stage that invokes "
                "check-refs will get fabricated findings about what it cannot see"
            )


# --- the output-token cap, and the transcript that must not be overwritten -----
#
# Both halves come out of one failure. On 2026-08-25 `propose` round 2 died with
# "Claude's response exceeded the 32000 output token maximum" after 3.57 USD and
# 31 minutes, having written nothing; and because transcripts are named by stage
# rather than by attempt, round 2's transcript landed on round 1's path and the
# only per-attempt record of that failure went with it.
#
# The cap half is not about headroom -- the batch partition is what bounds the
# write. It is about a declared dependency: the number was Claude Code's own
# default, so the value a run ran under was not recoverable from this repository
# afterwards.
#
# These tests drive the script rather than grepping it, on the source-grep rule
# this module's docstring sets out. The cap tests put a stub `claude` first on PATH
# and read the environment the harness actually spawned it with; the transcript
# tests use the script's own naming, through RUBRICA_PRINT_TRANSCRIPT and through
# two real invocations of the stub.
#
# Measured in both directions before committing, each mutation made in place in
# the script and reverted after:
#
#   export line deleted            declares red (sees UNSET); overridable green,
#                                  for the reason its own docstring records
#   export made unconditional      overridable red (sees the constant, not 4242)
#   collision block deleted        both re-dispatch tests red; unsuffixed green
#   collision made unconditional   unsuffixed red; both re-dispatch tests green
#   print block moved above the    the naming test red -- it is the mode
#     collision block              reporting a path the dispatch would not use
#   export moved below the         declares red: the line reads exactly as it
#     `| tee` pipeline             should, and governs nothing. This is the form
#                                  the real regression takes, and the source-grep
#                                  assertion this test replaced stays green
#                                  through it
#   export moved below `cd "$RUN"`, green, and correctly so -- it still governs the
#     but still above `claude`     dispatch, so the test is not position-sensitive
#                                  for its own sake
#   either comment reworded        all green
#
# A mutation that only broke the syntax cannot be mistaken for a test that saw the
# change: every helper here asserts the script exited 0 and reports its stderr, so
# a bash parse error fails on that assertion instead. The one mutation that moved
# whole blocks around was additionally checked with `bash -n` before running.

STUB_CLAUDE = """#!/usr/bin/env bash
# Stand-in for the model dispatch. Records the environment and the argv the
# harness spawned it with, prints stream-json lines so `tee` has bytes to write,
# and exits 0 without a model.
printf '%s\\n' "${CLAUDE_CODE_MAX_OUTPUT_TOKENS-UNSET}" >> "$STUB_ENV_RECORD"
# NUL-separated and truncating rather than appending: the prompt is one argv
# entry containing newlines, so a line-per-arg record cannot be split back, and
# the retry test invokes the stub twice with only the last call under assertion.
printf '%s\\0' "$@" > "$STUB_ARGV_RECORD"
echo "{\\"stub_attempt\\": \\"${STUB_ATTEMPT:-1}\\"}"
# What the dispatched stage would find on disk, for the move-aside tests: for each
# path in STUB_PROBE_PATHS (colon-separated), "present" or "absent", one per line.
if [ -n "${STUB_PROBE_PATHS:-}" ]; then
  : > "$STUB_PROBE_RECORD"
  IFS=: read -r -a probe_paths <<< "$STUB_PROBE_PATHS"
  for p in "${probe_paths[@]}"; do
    if [ -e "$p" ]; then echo "present $p"; else echo "absent $p"; fi >> "$STUB_PROBE_RECORD"
  done
fi
# A hung dispatch, for the RUBRICA_TIMEOUT tests: start a child that ignores TERM
# (so only the KILL step can end it), record both pids, and wait on the child.
if [ -n "${STUB_SLEEP:-}" ]; then
  ( trap '' TERM; exec sleep "$STUB_SLEEP" ) &
  printf '%s %s\\n' "$$" "$!" > "$STUB_PIDS_RECORD"
  wait
fi
# The closing summary reads the cost out of the transcript, so the stub has to
# emit the line a real `--output-format stream-json` dispatch ends with. Two ways
# to withhold it, because they fail the summary differently: STUB_NO_RESULT=1
# leaves a parseable transcript with no totals in it, STUB_TRUNCATED=1 leaves one
# jq cannot parse at all.
if [ "${STUB_TRUNCATED:-0}" = "1" ]; then
  # A dispatch killed mid-stream: the last line is half an object. jq cannot
  # parse the file at all, which is a different failure from a missing field.
  printf '%s' "{\\"type\\": \\"result\\", \\"total_cost_"
elif [ "${STUB_IS_ERROR:-0}" = "1" ]; then
  # The shape twelve consecutive `rb-reconcile-entities` dispatches ended with on
  # the parsec run: subtype "success" and is_error true, a terminal_reason, an
  # `api_error_status` of null, and a cost and turn count like any other result
  # line. That last part is what made it invisible.
  printf '{"type": "result", "subtype": "success", "is_error": true, '\\
'"terminal_reason": "api_error", "api_error_status": null, "error": null, '\\
'"result": "API Error: The operation timed out.", '\\
'"total_cost_usd": %s, "num_turns": %s}\\n' \\
    "${STUB_COST:-1.25}" "${STUB_TURNS:-7}"
elif [ "${STUB_NO_RESULT:-0}" != "1" ]; then
  printf '{"type": "result", "total_cost_usd": %s, "num_turns": %s}\\n' \\
    "${STUB_COST:-1.25}" "${STUB_TURNS:-7}"
fi
"""


def _dispatch_with_stub_claude(tmp_path, *args, run=None, expect_exit=0, **env):
    """Run the harness for real against a stub `claude`, and return (proc, record).

    The stub sits first on PATH, so it is what `command -v claude` finds and what
    the dispatch line executes -- the script only prepends its own `.venv/bin`,
    which carries no `claude`. `record` is the file the stub appended its view of
    CLAUDE_CODE_MAX_OUTPUT_TOKENS to, one line per invocation; `_stub_argv` reads
    the sibling file holding the last invocation's argv.
    """
    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / "claude"
    stub.write_text(STUB_CLAUDE, encoding="utf-8")
    stub.chmod(0o755)
    record = tmp_path / "stub-env.txt"
    if run is None:
        run = tmp_path / "run"
        run.mkdir(exist_ok=True)
    base = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_MAX_OUTPUT_TOKENS"}
    proc = subprocess.run(
        [str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env={
            **base,
            "PATH": _path_with(bin_dir, _bwrap_dir(tmp_path, works=True)),
            "RUBRICA_LAB": str(tmp_path / "lab"),
            "STUB_ENV_RECORD": str(record),
            "STUB_ARGV_RECORD": str(tmp_path / "stub-argv.bin"),
            **env,
        },
    )
    assert proc.returncode == expect_exit, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    return proc, record


def _stub_argv(tmp_path):
    """The argv of the last stub invocation, as a list of strings.

    Read from the NUL-separated record rather than reconstructed from the
    script's source: the mutation that matters here is a flag reaching the
    spawned process, and a source grep cannot tell a built-but-unpassed array
    from a passed one.
    """
    raw = (tmp_path / "stub-argv.bin").read_bytes()
    return [arg.decode("utf-8") for arg in raw.split(b"\0")[:-1]]


def test_the_dispatch_declares_the_output_token_cap(tmp_path):
    """The spawned process must see a concrete cap the caller did not have to set.

    The round loop's viability depended on a default belonging to another tool:
    unset in the environment and absent from this repository, so the value a run
    actually ran under was not recoverable afterwards. MEASURED on Claude Code
    2.1.247 with the variable unset, that default is not even one number: 32000
    for the id `aws/claude-sonnet-4-6` and 64000 for `claude-sonnet-5`, which is
    what `--model sonnet` resolved to. 32000 is exactly what killed propose round
    2, so which ceiling a run got was decided outside this repository.

    The assertion is on the *shape* of the value, not its digits: which number the
    script pins is a decision recorded in the script's own comment, and pinning it
    here as well would make a deliberate change a test failure rather than a
    review.
    """
    run = tmp_path / "run"
    run.mkdir()
    _, record = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run)
    seen = record.read_text(encoding="utf-8").split()
    assert seen, "the stub dispatch recorded nothing; it was not executed"
    assert seen[0] != "UNSET", "the dispatch left the output-token cap to Claude Code's default"
    assert seen[0].isdigit() and int(seen[0]) > 0


def test_the_output_token_cap_is_overridable_from_the_environment(tmp_path):
    """Same shape as RUBRICA_MODEL and RUBRICA_EFFORT: a default in the script,
    overridable per dispatch, so a probe does not need the file edited.

    RUBRICA_BUDGET used to be named here as a third example and is not one any
    more -- it has no default, because a dollar ceiling nobody asked for is a
    barrier rather than a record. See the budget tests at the end of this module.

    The mutation this one catches is an unconditional `export VAR=<n>`, which
    would silently discard the value a probe passed in -- and the ceiling is
    precisely the thing this task had to probe. MEASURED green with the export
    line deleted altogether, since the caller's own value then reaches the
    dispatch untouched; that direction is what the test above holds.
    """
    run = tmp_path / "run"
    run.mkdir()
    _, record = _dispatch_with_stub_claude(
        tmp_path, "propose", str(run), run=run, CLAUDE_CODE_MAX_OUTPUT_TOKENS="4242"
    )
    assert record.read_text(encoding="utf-8").split() == ["4242"]


def _transcript_path_for(lab, stage="propose", slice_id=""):
    """The transcript path the script itself would choose, via its print mode.

    Shelling out rather than restating the naming rule, for the reason this
    module's docstring gives.
    """
    run = Path(lab).parent / "run"
    run.mkdir(parents=True, exist_ok=True)
    args = [str(SCRIPT), stage, str(run)] + ([slice_id] if slice_id else [])
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        env={**os.environ, "RUBRICA_LAB": str(lab), "RUBRICA_PRINT_TRANSCRIPT": "1"},
    )
    assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    printed = proc.stdout.split()
    assert len(printed) == 1, f"print-transcript mode printed {printed!r}"
    return Path(printed[0])


def test_a_re_dispatch_does_not_overwrite_the_earlier_transcript(tmp_path):
    # MEASURED consequence, not a hypothetical: transcripts are named by stage,
    # so propose round 2 overwrote round 1's and destroyed the only per-attempt
    # evidence for the failure that motivated this whole change.
    lab = tmp_path / "lab"
    (lab / "transcripts").mkdir(parents=True)
    existing = lab / "transcripts" / "propose.jsonl"
    existing.write_text("round one\n", encoding="utf-8")
    # Drive the script's own naming logic rather than reimplementing it here.
    chosen = _transcript_path_for(lab, stage="propose", slice_id="")
    assert chosen != existing
    assert existing.read_text(encoding="utf-8") == "round one\n"


def test_a_first_dispatch_still_gets_the_unsuffixed_transcript_name(tmp_path):
    """The over-correction direction: suffixing unconditionally would rename every
    first attempt, and the slice id has to stay in the name either way -- the
    fan-out members' transcripts are told apart by nothing else."""
    lab = tmp_path / "lab"
    (lab / "transcripts").mkdir(parents=True)
    assert _transcript_path_for(lab, stage="propose") == lab / "transcripts" / "propose.jsonl"
    assert _transcript_path_for(lab, stage="extract", slice_id="api-json") == (
        lab / "transcripts" / "extract-api-json.jsonl"
    )


def test_a_re_dispatch_leaves_the_earlier_transcripts_bytes_intact(tmp_path):
    """The end-to-end half: two real invocations, both writing a transcript.

    The naming test above cannot see a `tee` that truncates, because print mode
    writes nothing. This one runs the dispatch line twice against the stub and
    reads both files afterwards, which is the form the real regression took.
    """
    run = tmp_path / "run"
    run.mkdir()
    first, _ = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run, STUB_ATTEMPT="1")
    second, _ = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run, STUB_ATTEMPT="2")
    # Which file each attempt wrote comes from the script's own closing summary,
    # so this test does not restate the naming rule either.
    paths = [_reported_transcript(proc) for proc in (first, second)]
    assert paths[0] != paths[1]
    assert '"stub_attempt": "1"' in paths[0].read_text(encoding="utf-8")
    assert '"stub_attempt": "2"' in paths[1].read_text(encoding="utf-8")
    assert len(list((tmp_path / "lab" / "transcripts").iterdir())) == 2


def _reported_transcript(proc):
    """The transcript path out of the script's closing summary ("transcript  <p>")."""
    for line in proc.stdout.splitlines():
        if line.startswith("transcript"):
            return Path(line.split(maxsplit=1)[1].strip())
    raise AssertionError(f"no transcript line in {proc.stdout!r}")


# ---------------------------------------------------------------------------
# The dollar ceiling: opt-in, and the cost reported either way.
#
# `--max-budget-usd` carried a default of 2 until this change, and a ceiling is
# not a neutral guard -- it kills the dispatch where it stands. MEASURED twice on
# real runs: `src/rubrica/summary.py`'s `orphaned_temp_files` docstring records a
# ceiling killing a reconcile pass mid-write, leaving a
# `02-scenarios.json.tmp.*` a human had to remove by hand, and the
# reconcile-subjects dispatch recorded under the enumeration deadlock spent its
# whole ceiling before writing anything. Neither failure is legible from the run
# afterwards: a killed dispatch and a refusing one both leave no artifact.
#
# So the default is now no ceiling, and the cost is reported on every dispatch
# instead. That is strictly more information than a silent default ever gave --
# a run under a ceiling of 2 never said so anywhere either.
# ---------------------------------------------------------------------------


def test_no_dollar_ceiling_is_imposed_unless_the_caller_asks_for_one(tmp_path):
    """The default direction: the flag must be absent from argv, not merely large.

    Passing a very high number instead would satisfy any assertion about the
    dispatch surviving, and would still cap a run at whatever number this file
    happened to pick. The absence is the property.
    """
    run = tmp_path / "run"
    run.mkdir()
    _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run)
    assert "--max-budget-usd" not in _stub_argv(tmp_path)


def test_a_requested_dollar_ceiling_reaches_the_dispatch(tmp_path):
    """The opt-in direction, asserted on the pairing rather than on presence.

    A flag present with the wrong value -- the old default, say -- would pass a
    membership check on the flag name alone, so this pins the value that follows
    it.
    """
    run = tmp_path / "run"
    run.mkdir()
    _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run, RUBRICA_BUDGET="7.5")
    argv = _stub_argv(tmp_path)
    assert "--max-budget-usd" in argv
    assert argv[argv.index("--max-budget-usd") + 1] == "7.5"


def test_an_empty_budget_variable_asks_for_no_ceiling(tmp_path):
    """`RUBRICA_BUDGET=` must mean unset, matching how RUBRICA_LIVE reads.

    The mutation this catches is `${RUBRICA_BUDGET+x}` or a bare `-z` test
    inverted: either would pass an empty string to `--max-budget-usd`, which
    Claude Code rejects as a usage error. A caller clearing the variable to drop
    a ceiling would then get a dispatch that never starts.
    """
    run = tmp_path / "run"
    run.mkdir()
    _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run, RUBRICA_BUDGET="")
    assert "--max-budget-usd" not in _stub_argv(tmp_path)


def _summary_field(proc, label):
    """The closing summary's value for a `<label>  <value>` line."""
    for line in proc.stdout.splitlines():
        if line.startswith(label):
            return line[len(label) :].strip()
    raise AssertionError(f"no {label!r} line in {proc.stdout!r}")


def test_the_closing_summary_reports_what_the_dispatch_cost(tmp_path):
    """Removing the ceiling only holds if the number it hid becomes visible.

    Both figures are asserted because either alone is misleading: a cost with no
    turn count cannot be compared against another dispatch of the same stage, and
    the enumeration deadlock's evidence was exactly the pair (38 turns, $3.72, no
    artifact).
    """
    run = tmp_path / "run"
    run.mkdir()
    proc, _ = _dispatch_with_stub_claude(
        tmp_path, "propose", str(run), run=run, STUB_COST="3.716", STUB_TURNS="38"
    )
    reported = _summary_field(proc, "cost")
    assert "3.716" in reported
    assert "38" in reported


def test_the_closing_summary_names_which_ceiling_was_in_force(tmp_path):
    """A cost figure is only readable next to the ceiling it ran under.

    Asserted in both directions in one test because the two strings have to
    differ: a summary printing the same text whether or not a ceiling was set
    would satisfy either assertion alone.
    """
    run = tmp_path / "run"
    run.mkdir()
    without, _ = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run)
    with_ceiling, _ = _dispatch_with_stub_claude(
        tmp_path, "propose", str(run), run=run, RUBRICA_BUDGET="10"
    )
    assert "10" in _summary_field(with_ceiling, "cost")
    assert "10" not in _summary_field(without, "cost")


def test_a_dispatch_that_reported_no_cost_says_so_rather_than_printing_null(tmp_path):
    """A transcript with no result line is a killed dispatch, not a crash here.

    Two predicates, because the field being absent has two wrong renderings and
    only one right one. Dropping jq's `// ""` defaults makes the summary read
    `cost $null over null turns`, which is a number-shaped answer to a question
    with no answer -- the class this project calls a reasoned figure presented as
    an observed one. Reporting nothing at all is the other.

    MEASURED both directions: deleting either default turns the `null` assertion
    red; deleting the whole cost line turns the other one red.
    """
    run = tmp_path / "run"
    run.mkdir()
    proc, _ = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run, STUB_NO_RESULT="1")
    assert proc.returncode == 0
    reported = _summary_field(proc, "cost")
    assert reported, "the summary dropped the cost line entirely"
    assert "null" not in reported


def _summary_field_or_none(proc, label):
    """`_summary_field` for a line that is *supposed* to be absent sometimes.

    Separate from `_summary_field` rather than a flag on it, because every existing
    caller wants the AssertionError: a missing cost line is a defect, and a helper
    that returned None there would turn a broken summary into a passing test.
    """
    for line in proc.stdout.splitlines():
        if line.startswith(label):
            return line[len(label) :].strip()
    return None


def test_a_dispatch_that_reported_an_error_says_so_rather_than_only_its_cost(tmp_path):
    """The failure this block exists for, and the one the summary could not see.

    On the parsec run `rb-reconcile-entities` failed twelve consecutive dispatches,
    every one reporting `subtype: "success"` with `is_error: true` and `API Error:
    The operation timed out.` -- and every one also carrying a cost and a turn
    count, so the closing summary printed an ordinary `$x over n turns` line and
    said nothing else. Twelve attempts and $67.92 later, the only thing separating a
    dead dispatch from a live one was whether the artifact was on disk.

    Asserted against the summary's own labelled line and never against `proc.stdout`,
    which is the trap this test fell into first: the dispatch runs under `tee`, so
    the transcript's raw result line is echoed to stdout too, and
    `"api_error" in proc.stdout` was green before the summary knew anything about
    errors at all. That is the substring-of-message weakness with the message being
    the thing under test.

    Three predicates, because each covers a different half-fix: a line that says
    "error" without the reason sends the reader back to the transcript; one that
    quotes the prose but drops the machine field cannot be grepped across a run's
    dispatches; and one that reports the error while swallowing the cost has traded
    one blind spot for another.
    """
    run = tmp_path / "run"
    run.mkdir()
    proc, _ = _dispatch_with_stub_claude(
        tmp_path, "propose", str(run), run=run, STUB_IS_ERROR="1", STUB_COST="5.31"
    )
    assert proc.returncode == 0
    reported = _summary_field(proc, "dispatch")
    assert "api_error" in reported, reported
    assert "operation timed out" in reported, reported
    assert "5.31" in _summary_field(proc, "cost")


def test_a_clean_dispatch_is_not_announced_as_an_error(tmp_path):
    """The other direction, and it is not ceremony: the whole value of the line above
    is that it appears only when something went wrong.

    A `select(.is_error == true)` dropped, or inverted into a truthiness test on a
    field that is simply absent from a clean result line, gives a summary that cries
    error on every dispatch -- the same blindness as never crying it, reached from
    the other side.
    """
    run = tmp_path / "run"
    run.mkdir()
    clean, _ = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run)
    errored, _ = _dispatch_with_stub_claude(
        tmp_path, "propose", str(run), run=run, STUB_IS_ERROR="1"
    )
    assert _summary_field_or_none(errored, "dispatch") is not None
    assert _summary_field_or_none(clean, "dispatch") is None


def test_an_errored_dispatch_still_exits_clean_so_the_gates_decide(tmp_path):
    """The exit-code contract's, and the reason this block reports rather than judges.

    A dispatch that died mid-write may still have left a good partial, and one that
    ran clean may still have written nothing. Neither is this script's call: `1`
    means a stage defect with findings on stdout and `2` means an unreadable run, so
    an errored dispatch turned into either from here would put a code on the
    orchestrator's branch that no gate produced.
    """
    run = tmp_path / "run"
    run.mkdir()
    proc, _ = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run, STUB_IS_ERROR="1")
    assert proc.returncode == 0, proc.stderr


def test_a_transcript_truncated_mid_stream_does_not_take_the_exit_code_with_it(tmp_path):
    """The guard that matters most, because it is the exit-code contract's.

    `set -euo pipefail` is on and the summary's `jq` runs in a command
    substitution, so an unparseable transcript without `|| true` makes the script
    exit non-zero *after* a dispatch that may well have written a good artifact.
    The orchestrator branches on that code, and this failure would arrive as a `2`
    -- a stage defect surfacing as an unreadable run, which the contract forbids
    outright.

    A missing field cannot reach this: jq parses that file fine. It takes a
    half-written final line, which is exactly what a killed dispatch leaves, and
    is why the stub can emit one.

    MEASURED: dropping `|| true` turns this red with the script exiting 5.
    """
    run = tmp_path / "run"
    run.mkdir()
    proc, _ = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run, STUB_TRUNCATED="1")
    assert proc.returncode == 0
    assert _summary_field(proc, "cost")


# ---------------------------------------------------------------------------
# The wall-clock limit: a hung dispatch must not block a run forever.
#
# Margins are wide on purpose: the stub hangs for 60s and the limit is 1s, so the
# kill (1s, plus at most the script's 5s grace before KILL) lands far inside the
# 30s ceiling these tests allow, and a slow machine cannot make them flaky.
# ---------------------------------------------------------------------------


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pid reused by someone else's process
        return True
    return True


def test_a_dispatch_past_the_timeout_is_killed_with_its_children(tmp_path):
    """The stub's child ignores TERM, so only a KILL sent to the whole process
    group ends it: killing just the `claude` parent would leave it running."""
    run = tmp_path / "run"
    run.mkdir()
    pids_record = tmp_path / "stub-pids.txt"
    start = time.monotonic()
    proc, _ = _dispatch_with_stub_claude(
        tmp_path,
        "propose",
        str(run),
        run=run,
        expect_exit=124,
        RUBRICA_TIMEOUT="1",
        STUB_SLEEP="60",
        STUB_PIDS_RECORD=str(pids_record),
    )
    elapsed = time.monotonic() - start
    assert elapsed < 30, f"the dispatch was not cut short: {elapsed:.1f}s"
    assert "TIMED OUT" in _summary_field(proc, "dispatch")
    parent, child = (int(p) for p in pids_record.read_text(encoding="utf-8").split())
    # Reaping by init can lag the kill by a moment; poll briefly rather than race.
    deadline = time.monotonic() + 5
    while (_alive(parent) or _alive(child)) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(parent), "the stub claude outlived the timeout"
    assert not _alive(child), "a child the stub claude started outlived the timeout"


def test_a_dispatch_that_finishes_inside_the_timeout_is_unaffected(tmp_path):
    """A limit set and not reached changes nothing: exit 0, the cost read from the
    transcript, no TIMED OUT line -- and the watchdog does not hold the script open
    until its own sleep ends."""
    run = tmp_path / "run"
    run.mkdir()
    start = time.monotonic()
    proc, _ = _dispatch_with_stub_claude(
        tmp_path, "propose", str(run), run=run, RUBRICA_TIMEOUT="60", STUB_COST="0.5"
    )
    assert time.monotonic() - start < 30
    assert "0.5" in _summary_field(proc, "cost")
    assert "TIMED OUT" not in proc.stdout
    assert _summary_field_or_none(proc, "dispatch") is None


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_cancelling_a_dispatch_under_a_timeout_kills_it_at_once(tmp_path, signum):
    """The console's Cancel is `killpg(SIGTERM)` on the script's session, and
    Ctrl-C is SIGINT to the terminal's foreground group. The timeout puts `claude`
    in a group of its own, out of reach of both, so the script has to pass the
    signal on -- otherwise `claude` keeps running until the watchdog fires.

    The limit is 60s and the stub would hang 120s, so a pass here (the stub's
    TERM-ignoring child is dead inside 30s) cannot be the watchdog's doing.

    The script is started with the signal under test reset to its default action.
    MEASURED 2026-12-13: the SIGINT case failed (`proc.wait` timed out at 30s, the
    script still running) every time pytest itself was started with SIGINT
    ignored, and passed every time it was not -- busy machine or idle. A shell
    starts every `&` job with SIGINT ignored, which is how two suites run side by
    side get it, and Popen passes that on. Bash cannot trap a signal that was
    ignored when it started, so the script's INT trap was silently a no-op and
    only the watchdog could end the dispatch. That is not what a person pressing
    Ctrl-C sends to: a foreground script at a terminal has SIGINT at its default,
    so the reset puts the script where the real cancel finds it, whatever shell
    pytest happened to be launched from."""
    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir()
    stub = bin_dir / "claude"
    stub.write_text(STUB_CLAUDE, encoding="utf-8")
    stub.chmod(0o755)
    run = tmp_path / "run"
    run.mkdir()
    lab = tmp_path / "lab"
    pids_record = tmp_path / "stub-pids.txt"
    base = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_MAX_OUTPUT_TOKENS"}
    proc = subprocess.Popen(
        [str(SCRIPT), "propose", str(run)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        # Runs in the forked child just before exec, so it changes only the
        # script's inherited disposition, never pytest's own.
        preexec_fn=lambda: signal.signal(signum, signal.SIG_DFL),
        env={
            **base,
            "PATH": _path_with(bin_dir, _bwrap_dir(tmp_path, works=True)),
            "RUBRICA_LAB": str(lab),
            "STUB_ENV_RECORD": str(tmp_path / "stub-env.txt"),
            "STUB_ARGV_RECORD": str(tmp_path / "stub-argv.bin"),
            "STUB_PIDS_RECORD": str(pids_record),
            "STUB_SLEEP": "120",
            "RUBRICA_TIMEOUT": "60",
        },
    )
    # Why each wait is the size it is. Start-up: the script runs jq, the bwrap
    # probe and writes two settings files before `claude`; MEASURED 2026-12-13 at
    # 0.6-0.8s with a full suite and a CPU burner per core running beside it, so
    # 20s is a ceiling for a broken machine, not a wait this test relies on. The stub writes its
    # pids file with one `printf`, so a non-empty file holds both pids. The cancel
    # itself: the trap's grace is five `sleep 1` rounds before KILL, because the
    # stub's child ignores TERM, so ~5s is the expected exit; `proc.wait(30)` and
    # the `< 30` bound sit far from that and far below the 60s watchdog, so a pass
    # can only be the trap's work. The last 5s is for the kernel to reap the two
    # killed stub processes after the script has already exited.
    try:
        deadline = time.monotonic() + 20
        while not pids_record.exists() or not pids_record.read_text(encoding="utf-8").strip():
            assert time.monotonic() < deadline, "the stub claude never started"
            assert proc.poll() is None, "the script ended before the stub started"
            time.sleep(0.1)
        parent, child = (int(p) for p in pids_record.read_text(encoding="utf-8").split())
        start = time.monotonic()
        os.killpg(proc.pid, signum)
        proc.wait(timeout=30)
        deadline = time.monotonic() + 5
        while (_alive(parent) or _alive(child)) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not _alive(parent), "the stub claude outlived the cancel"
        assert not _alive(child), "a child the stub claude started outlived the cancel"
        assert time.monotonic() - start < 30
        assert proc.returncode != 0
        assert not list(lab.glob("timed-out-*")), "the cancel left its marker file behind"
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


@pytest.mark.parametrize("value", ["abc", "0", "-5", "1.5", "99999999999999999999"])
def test_an_unusable_timeout_is_refused_before_dispatch(tmp_path, value):
    run = tmp_path / "run"
    run.mkdir()
    proc, record = _dispatch_with_stub_claude(
        tmp_path, "propose", str(run), run=run, expect_exit=2, RUBRICA_TIMEOUT=value
    )
    assert "RUBRICA_TIMEOUT" in proc.stderr
    assert not record.exists(), "the stub claude ran although the limit was refused"
    assert not (tmp_path / "lab").exists(), "the lab was touched before the refusal"


# ---------------------------------------------------------------------------
# The sandbox probe.
#
# MEASURED 2026-09-01, three dispatches replicating this script's flags at Claude
# Code 2.1.252: a stage can enumerate `01-claims/` with the sandbox live AND with
# no sandbox block at all -- `ls` and `find` are auto-approved as read-only in both
# -- and can enumerate it in neither when a sandbox is configured that `bwrap`
# cannot engage, because every Bash command then dies at the bwrap layer, the
# stage's own `rubrica validate` and `check-refs` included.
#
# That third state is what cost the dispatch recorded as the enumeration deadlock
# 38 turns and $3.72 for no artifact. It is also invisible: `failIfUnavailable`
# makes the sandbox loud about not engaging, but the dispatch proceeds anyway and
# exits 0. So the script probes first and drops the block rather than handing a
# stage a shell where nothing runs.
#
# The probe is the `--proc` form on purpose. The same command without `--proc`
# succeeds on the pod that motivated this, so a smoke test omitting it reports a
# working sandbox where there is none.
# ---------------------------------------------------------------------------


def test_a_working_probe_leaves_the_sandbox_block_in_place(tmp_path):
    """The non-degraded machine must be unaffected, block and failure mode intact.

    `failIfUnavailable` is asserted alongside `enabled` because a probe that
    replaced the block with a quieter one would satisfy a check on `enabled` alone
    while removing the signal that layer is not engaging.
    """
    run = tmp_path / "run"
    run.mkdir()
    _, sandbox, _ = _paths(_dispatch(tmp_path, "propose", str(run), run=run))
    assert sandbox["sandbox"]["enabled"] is True
    assert sandbox["sandbox"]["failIfUnavailable"] is True


def test_a_failed_probe_drops_the_block_instead_of_dispatching_into_a_dead_shell(tmp_path):
    """The degraded machine: an empty user scope, which is what `NO_SANDBOX` writes.

    Asserted as the absence of the key rather than `enabled: false`, because a
    `sandbox` block present in this scope is the thing that was measured to stop
    the *other* scope's deny rules from being enforced.
    """
    run = tmp_path / "run"
    run.mkdir()
    proc = _dispatch(
        tmp_path,
        "propose",
        str(run),
        run=run,
        PATH=_path_with(_bwrap_dir(tmp_path, works=False)),
    )
    _, sandbox, _ = _paths(proc)
    assert sandbox == {}


def test_the_probe_asks_bwrap_to_mount_proc_which_is_what_discriminates(tmp_path):
    """The fault is invisible to the probe form that omits `--proc`.

    Recorded under the enumeration deadlock: on the pod, `bwrap --unshare-all
    --dev-bind / / true` exits 0 while the same command with `--proc /proc` exits 1,
    so a smoke test without it reports a working sandbox where there is none. The
    stub carries that asymmetry, so a probe dropping `--proc` sees success, leaves
    the block in place, and fails here.

    MEASURED: dropping `--proc` from the probe was green against a stub that failed
    unconditionally. That is why the stub imitates the pod instead, and why this test
    is separate from the fallback tests it would otherwise duplicate.
    """
    run = tmp_path / "run"
    run.mkdir()
    _, sandbox, _ = _paths(
        _dispatch(
            tmp_path,
            "propose",
            str(run),
            run=run,
            PATH=_path_with(_bwrap_dir(tmp_path, works=False)),
        )
    )
    assert sandbox == {}, "the probe did not ask bwrap for --proc"


def test_the_fallback_says_which_of_the_two_reasons_dropped_the_sandbox(tmp_path):
    """A dropped sandbox is a changed measurement, so it may not be silent.

    Both reasons in one test because they have to be distinguishable: a banner
    printing the same words for a deliberate override and for a broken machine
    would tell a reader nothing they could act on, and would satisfy either
    assertion alone.
    """
    run = tmp_path / "run"
    run.mkdir()
    broken = _dispatch(
        tmp_path, "propose", str(run), run=run, PATH=_path_with(_bwrap_dir(tmp_path, works=False))
    )
    asked = _dispatch(tmp_path, "propose", str(run), run=run, RUBRICA_NO_SANDBOX="1")
    assert "bwrap" in broken.stderr
    assert "RUBRICA_NO_SANDBOX" in asked.stderr
    assert "bwrap" not in asked.stderr


def test_the_probes_own_output_is_kept_where_it_can_be_read_afterwards(tmp_path):
    """stderr scrolls away; the reason a recording lost its sandbox must not.

    The file is asserted to hold the probe's actual message rather than merely to
    exist, because an empty file written unconditionally would pass the weaker
    check and leave the diagnosis nowhere.
    """
    run = tmp_path / "run"
    run.mkdir()
    _dispatch(
        tmp_path, "propose", str(run), run=run, PATH=_path_with(_bwrap_dir(tmp_path, works=False))
    )
    logs = sorted((tmp_path / "lab").glob("sandbox-probe-*"))
    assert logs, f"no probe log under {tmp_path / 'lab'}"
    assert "Operation not permitted" in logs[0].read_text(encoding="utf-8")


def test_requiring_the_sandbox_turns_a_failed_probe_into_a_refusal(tmp_path):
    """For a measured run, losing the isolation layer beats running without knowing.

    Exit 2 rather than 1: the exit-code contract reserves 1 for a repairable stage
    defect worth one retry, and no retry fixes a machine whose kernel will not give
    the sandbox its capabilities.

    The second assertion is the one that matters -- refusing after spending a
    dispatch would defeat the point.
    """
    run = tmp_path / "run"
    run.mkdir()
    proc, _ = _dispatch_with_stub_claude(
        tmp_path,
        "propose",
        str(run),
        run=run,
        expect_exit=2,
        RUBRICA_REQUIRE_SANDBOX="1",
        PATH=_path_with(
            tmp_path / "stub-bin", _bwrap_dir(tmp_path, works=False), tmp_path / "bwrap-ok"
        ),
    )
    assert "bwrap" in proc.stderr
    assert not (tmp_path / "stub-argv.bin").exists(), "it dispatched before refusing"


def test_the_closing_summary_records_which_sandbox_the_dispatch_ran_under(tmp_path):
    """Which configuration produced a recording is not reconstructable afterwards.

    Both directions, because a summary naming the sandbox only when it is present
    reads identically to one that never mentions it -- and the degraded case is the
    one a reader needs told.

    The count assertion is here because its absence let a real defect through: the
    line was first composed as `${VAR:+off -- $VAR}${VAR:-on}`, and `${VAR:-on}`
    expands to VAR when VAR is set, so the reason printed twice. A test checking
    only that "off" appeared was green on it, and reading the output caught it.
    """
    run = tmp_path / "run"
    run.mkdir()
    on, _ = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run)
    off, _ = _dispatch_with_stub_claude(
        tmp_path,
        "propose",
        str(run),
        run=run,
        PATH=_path_with(
            tmp_path / "stub-bin", _bwrap_dir(tmp_path, works=False), tmp_path / "bwrap-ok"
        ),
    )
    assert _summary_field(on, "sandbox") == "on"
    reported = _summary_field(off, "sandbox")
    assert reported.startswith("off -- ")
    assert reported.count("cannot engage") == 1, f"the reason is repeated: {reported!r}"


# ---------------------------------------------------------------------------
# The harness's own scratch state, and why it is an answer key too.
#
# MEASURED on run-20260911-120324 (parsec, 149 inputs): an `rb-reconcile-entities`
# dispatch read `cc-config/projects/.../tool-results/bp3kds71p.txt` -- Claude
# Code's own tool-result spool -- and got content back. What it got was a
# *sibling* pass's judgment: an `rb-reconcile-contradict` resolution, complete
# with its rationale. The read succeeded rather than being denied and logged.
#
# The cause was structural. `CLAUDE_CONFIG_DIR` was `$LAB/cc-config`, one
# directory shared by every dispatch of the lab, so all 220 sessions' spools and
# transcripts piled up inside the very directory each dispatch's own harness needs
# -- 121 MB, including 67 `rb-triage-audit` and 217 `rb-extract` sessions. Gate
# 0's argument is that the party which makes a judgment must not ratify it; a
# later stage reading the audit's session is a route straight around that. And no
# rule anywhere mentioned the lab: the deny list enumerated `docs`, `tests`,
# `CLAUDE.md`, `README.md`, `decisions.md`, `measurement/` and every sibling
# `rb-*` skill, while the whole lab sat under a prefix nothing denied.
#
# Two properties close it, and they are separate because either alone leaves a
# hole the other covers:
#
#   the config dir is per dispatch, outside the lab   so a dispatch's own harness
#       state -- the one directory it cannot be denied, since Claude Code writes
#       there and evidently grants itself the access to do it -- holds nothing but
#       its own session.
#   the lab is denied in both scopes                  so `$LAB/transcripts/*.jsonl`,
#       the script's own tee'd stream-JSON of every prior stage, is covered as
#       well. Moving the config dir alone leaves that half untouched.
#
# Per *attempt*, not merely per stage, for a reason the exit-code contract owns: a
# repair re-dispatch that could read its own first attempt's session would be a
# side channel around "the orchestrator may append exactly two things, both
# verbatim machine text". The suffix is the transcript counter's, so the two
# records of one attempt carry the same name.
#
# Siblings are enumerated one at a time rather than denied wholesale by their
# parent, which is the pattern the sibling `rb-*` skills already use and for the
# same reason: `permissions.deny` beats `allow` unconditionally, so a deny of
# `$CC_HOME` could not have this dispatch's own directory re-allowed inside it.
# Denying a dispatch its own harness state would either break the run or resolve
# silently in the harness's favour, and which of those happens is not measured
# here. Enumerating sidesteps the question instead of betting on it.
#
# What these tests do NOT establish, stated because the module's docstring names
# the weakness: that the rules *bind*. Print mode proves the rule is present in
# the file the dispatch is given. Only a transcript proves a read was refused, and
# no dispatch was made for this change.
# ---------------------------------------------------------------------------


def _config_dir(proc):
    """The dispatch's CLAUDE_CONFIG_DIR, via the second path print mode emits.

    Print mode's second line is `$CLAUDE_CONFIG_DIR/settings.json`, so the parent
    is the directory itself. Taken from the script's own output rather than
    rebuilt from the naming rule, for the reason this module's docstring gives.
    """
    assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    _, sandbox, _ = proc.stdout.split()
    return Path(sandbox).parent


def test_the_config_dir_is_not_inside_the_lab(tmp_path):
    """The containment hole itself, as the property that refuses it.

    Asserted on the resolved paths, so a `..` in the default spelling cannot
    satisfy it by looking different while landing in the same place.
    """
    lab = tmp_path / "lab"
    proc = _dispatch(tmp_path, "propose", str(tmp_path / "run"), RUBRICA_LAB=str(lab))
    config = _config_dir(proc)
    assert lab.resolve() not in config.resolve().parents
    assert config.resolve() != lab.resolve()


def test_the_config_dir_is_not_a_prefix_extension_of_the_lab(tmp_path):
    """A sibling named `$LAB-cc-config` would pass the test above and still be
    ambiguous in the layer that cannot be checked here.

    `sandbox.filesystem.denyRead` matching is prefix-shaped and this project has
    measured it twice with opposite results, so a config dir that is the denied
    lab path plus a suffix is a bet on which way that matching resolves. The
    default is chosen not to place that bet, and this pins the property rather
    than the spelling -- any sibling name that is not an extension passes.
    """
    lab = tmp_path / "lab"
    proc = _dispatch(tmp_path, "propose", str(tmp_path / "run"), RUBRICA_LAB=str(lab))
    config = _config_dir(proc)
    assert not str(config.resolve()).startswith(str(lab.resolve()))


@pytest.mark.parametrize(
    "leaf",
    ["", "transcripts"],
    ids=["the lab root", "the transcripts directory inside it"],
)
def test_the_permissions_scope_denies_the_lab(tmp_path, leaf):
    lab = tmp_path / "lab"
    perms, _, _ = _paths(
        _dispatch(tmp_path, "propose", str(tmp_path / "run"), RUBRICA_LAB=str(lab))
    )
    target = lab.resolve() / leaf if leaf else lab.resolve()
    deny = perms["permissions"]["deny"]
    assert f"Read(/{target})" in deny or f"Read(/{lab.resolve()}/**)" in deny


def test_the_sandbox_scope_denies_the_lab(tmp_path):
    """The second scope exists because the first covers only the file tools: a
    `python3 -c open(...)` of a transcript goes around `permissions.deny`
    entirely, and the OS-level layer is what that was measured against."""
    lab = tmp_path / "lab"
    _, sandbox, _ = _paths(
        _dispatch(tmp_path, "propose", str(tmp_path / "run"), RUBRICA_LAB=str(lab))
    )
    assert str(lab.resolve()) in sandbox["sandbox"]["filesystem"]["denyRead"]


def test_the_lab_deny_does_not_reach_the_dispatchs_own_config_dir(tmp_path):
    """The over-subtraction direction, and the one that would break every run.

    Claude Code writes its own spool, history and settings under
    CLAUDE_CONFIG_DIR. A deny that covered it would either kill the dispatch or be
    overridden by the harness's own grant, and this project has measured neither.
    """
    lab = tmp_path / "lab"
    proc = _dispatch(tmp_path, "propose", str(tmp_path / "run"), RUBRICA_LAB=str(lab))
    perms, sandbox, _ = _paths(proc)
    config = _config_dir(proc).resolve()
    for rule in perms["permissions"]["deny"]:
        assert rule != f"Read(/{config})"
        assert rule != f"Read(/{config}/**)"
    assert str(config) not in sandbox["sandbox"]["filesystem"]["denyRead"]


def test_two_stages_do_not_share_a_config_dir(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    first = _config_dir(_dispatch(tmp_path, "propose", str(run), run=run))
    second = _config_dir(_dispatch(tmp_path, "score", str(run), run=run))
    assert first != second


def test_two_fan_out_members_do_not_share_a_config_dir(tmp_path):
    """The slice id has to reach the name: `rb-extract` ran 217 times in the run
    that motivated this, and a per-stage directory would have pooled all of them."""
    run = tmp_path / "run"
    run.mkdir()
    first = _config_dir(_dispatch(tmp_path, "extract", str(run), "api-json", run=run))
    second = _config_dir(_dispatch(tmp_path, "extract", str(run), "notes-md", run=run))
    assert first != second


def test_a_re_dispatch_does_not_reuse_the_earlier_attempts_config_dir(tmp_path):
    """Per attempt, not per stage, and driven end to end because print mode cannot
    see it: the counter keys off the transcript the previous attempt wrote, and
    print mode writes none.

    The side channel this refuses is specific. A repair re-dispatch is handed its
    gate's findings verbatim and nothing else; reading attempt one's whole session
    would hand it the reasoning behind them too.
    """
    run = tmp_path / "run"
    run.mkdir()
    _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run, STUB_ATTEMPT="1")
    _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run, STUB_ATTEMPT="2")
    # Read off the disk rather than from a printed path: what matters is that two
    # directories exist, which is the same thing as neither attempt reusing the
    # other's.
    config_home = _config_dir(_dispatch(tmp_path, "score", str(run), run=run)).parent
    attempts = sorted(p.name for p in config_home.iterdir() if p.name.startswith("propose"))
    assert len(attempts) == 2, f"config dirs under {config_home}: {attempts}"


def test_a_sibling_dispatchs_config_dir_is_denied(tmp_path):
    """The property the whole entry is about, in the shape the leak took: the
    directory a *previous* dispatch left behind must be denied to this one, while
    its own stays reachable."""
    run = tmp_path / "run"
    run.mkdir()
    sibling = _config_dir(_dispatch(tmp_path, "score", str(run), run=run)).resolve()
    proc = _dispatch(tmp_path, "propose", str(run), run=run)
    perms, sandbox, _ = _paths(proc)
    assert _config_dir(proc).resolve() != sibling
    assert f"Read(/{sibling})" in perms["permissions"]["deny"]
    assert f"Read(/{sibling}/**)" in perms["permissions"]["deny"]
    assert str(sibling) in sandbox["sandbox"]["filesystem"]["denyRead"]


def test_the_developers_own_claude_home_is_denied(tmp_path):
    """Not part of the observed leak, and the same class of exposure.

    `$HOME/.claude` holds the global CLAUDE.md this script's header calls the
    answer key -- "measuring the skill plus a briefing, and the briefing is the
    answer key" -- and the auth token the script reads out of it before
    dispatching. Nothing a stage reads is in there.
    """
    perms, sandbox, _ = _paths(_dispatch(tmp_path, "propose", str(tmp_path / "run")))
    home = Path(os.environ["HOME"]) / ".claude"
    assert f"Read(/{home})" in perms["permissions"]["deny"]
    assert f"Read(/{home}/**)" in perms["permissions"]["deny"]
    assert str(home) in sandbox["sandbox"]["filesystem"]["denyRead"]


def test_a_config_home_inside_the_lab_is_a_usage_error(tmp_path):
    """The guard, because the override can put back exactly what was removed."""
    lab = tmp_path / "lab"
    proc = _dispatch(
        tmp_path,
        "propose",
        str(tmp_path / "run"),
        RUBRICA_LAB=str(lab),
        RUBRICA_CC_HOME=str(lab / "cc-config"),
    )
    assert proc.returncode == 2, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"


@pytest.mark.parametrize("var", ["RUBRICA_LAB", "RUBRICA_CC_HOME"])
def test_scratch_state_inside_the_run_is_a_usage_error(tmp_path, var):
    """A `2`, and the reason is the one that cost a wrong commit: denying a path
    inside the run makes the stage's own check-refs fabricate findings about what
    it cannot see. No prompt re-dispatch fixes a misconfigured lab, so this is not
    a `1`.
    """
    run = tmp_path / "run"
    run.mkdir()
    proc = _dispatch(tmp_path, "propose", str(run), run=run, **{var: str(run / "scratch")})
    assert proc.returncode == 2, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"


def test_orchestrate_is_refused_as_a_stage_without_dispatching_a_model(tmp_path):
    """`dispatch-stage.sh orchestrate` must exit 2 rather than run a crippled dispatch.

    `rb-orchestrate/SKILL.md` exists, so the skill-file check alone accepted it, and
    the dispatch that followed had no subagent ability and a deny list naming every
    skill it exists to hand out. Run against the stub `claude` and outside
    print-settings mode, so a refusal that came too late would show up as a stub
    invocation on record.
    """
    proc, record = _dispatch_with_stub_claude(
        tmp_path, "orchestrate", str(tmp_path / "run"), expect_exit=2
    )
    assert "orchestrate is not a stage" in proc.stderr
    assert "docs/getting-started.md" in proc.stderr
    assert not record.exists(), "the stub claude ran: a model would have been dispatched"
    assert not (tmp_path / "lab" / "transcripts").exists()


# ---------------------------------------------------------------------------
# One skill, resolved once through the package.
#
# Under RUBRICA_SKILLS_DIR the script used to prompt from the repository's
# SKILL.md, list and deny the repository's siblings and --add-dir the
# repository's skill directory, while stage-write-scope.py read the candidate's
# contract. Each assertion below names the copy, so a hard-coded repository path
# left in any one of those places turns it red.

SHIPPED_SKILLS = REPO / "src" / "rubrica" / "skills"


def _candidate(tmp_path):
    """A modified copy of the shipped skills: rb-propose writes a score part.

    The write change is what makes the write scope's source visible -- the
    shipped contract grants 02-scenarios/, the copy's does not.
    """
    copy = (tmp_path / "candidate-skills").resolve()
    shutil.copytree(SHIPPED_SKILLS, copy)
    skill = copy / "rb-propose" / "SKILL.md"
    text = skill.read_text(encoding="utf-8")
    assert 'writes = ["scenario_part"]' in text
    skill.write_text(text.replace('writes = ["scenario_part"]', 'writes = ["score_part"]'))
    return copy


def test_a_skills_dir_override_names_the_copy_in_prompt_deny_list_and_write_scope(tmp_path):
    copy = _candidate(tmp_path)
    run = tmp_path / "run"
    run.mkdir()
    proc = _dispatch(tmp_path, "propose", str(run), run=run, RUBRICA_SKILLS_DIR=str(copy))
    perms, sandbox, prompt = _paths(proc)
    run = run.resolve()

    prompt_text = Path(prompt).read_text()
    assert f"Your skill:    {copy}/rb-propose/SKILL.md" in prompt_text
    assert str(SHIPPED_SKILLS) not in prompt_text

    allow = perms["permissions"]["allow"]
    deny = perms["permissions"]["deny"]
    assert f"Read(/{copy}/rb-propose/**)" in allow
    # The copy's siblings are denied, and so is every shipped skill -- the
    # shipped rb-propose most of all, since it is what the copy is measured against.
    assert f"Read(/{copy}/rb-extract/**)" in deny
    assert f"Read(/{copy}/rb-propose/**)" not in deny
    assert f"Read(/{SHIPPED_SKILLS}/rb-propose/**)" in deny

    # The write scope came from the copy's contract, not the shipped one.
    writes = [rule for rule in allow if rule.startswith("Write(")]
    assert writes
    assert not any("02-scenarios" in rule for rule in writes), writes

    fs = sandbox["sandbox"]["filesystem"]
    assert f"{copy}/rb-propose" in fs["allowRead"]
    assert str(copy) in fs["denyRead"]


def test_a_skills_dir_override_reaches_add_dir_and_the_closing_summary(tmp_path):
    copy = _candidate(tmp_path)
    run = tmp_path / "run"
    run.mkdir()
    proc, _ = _dispatch_with_stub_claude(
        tmp_path, "propose", str(run), run=run, RUBRICA_SKILLS_DIR=str(copy)
    )
    argv = _stub_argv(tmp_path)
    add_dirs = [argv[i + 1] for i, a in enumerate(argv) if a == "--add-dir"]
    assert f"{copy}/rb-propose" in add_dirs
    assert f"{SHIPPED_SKILLS}/rb-propose" not in add_dirs

    from rubrica.skills import skill_sha256

    skill = copy / "rb-propose" / "SKILL.md"
    assert _summary_field(proc, "skill ") == str(skill)
    assert _summary_field(proc, "sha256") == skill_sha256(skill)
    assert skill_sha256(skill) != skill_sha256(SHIPPED_SKILLS / "rb-propose" / "SKILL.md")


def test_without_the_override_the_dispatch_names_the_shipped_skill(tmp_path, monkeypatch):
    monkeypatch.delenv("RUBRICA_SKILLS_DIR", raising=False)
    run = tmp_path / "run"
    run.mkdir()
    proc, _ = _dispatch_with_stub_claude(tmp_path, "propose", str(run), run=run)
    argv = _stub_argv(tmp_path)
    assert f"{SHIPPED_SKILLS}/rb-propose" in argv
    assert _summary_field(proc, "skill ") == str(SHIPPED_SKILLS / "rb-propose" / "SKILL.md")


def test_the_stage_cannot_read_its_exercise(tmp_path, monkeypatch):
    """The stage reads its own skill folder, but not the exercise.md in it.

    exercise.md records a measured dispatch of the stage and its pass criteria, so
    it is the stage's own answer key. Both scopes deny it, and the grant of the
    folder stays, so the stage still reads its SKILL.md. Under RUBRICA_SKILLS_DIR
    the denied file is the copy's.
    """
    monkeypatch.delenv("RUBRICA_SKILLS_DIR", raising=False)
    run = tmp_path / "run"
    run.mkdir()
    copy = _candidate(tmp_path)
    for skill, env in (
        (SHIPPED_SKILLS.resolve() / "rb-propose", {}),
        (copy / "rb-propose", {"RUBRICA_SKILLS_DIR": str(copy)}),
    ):
        perms, sandbox, _ = _paths(_dispatch(tmp_path, "propose", str(run), run=run, **env))
        assert f"Read(/{skill}/exercise.md)" in perms["permissions"]["deny"]
        assert f"Read(/{skill}/**)" in perms["permissions"]["allow"]
        fs = sandbox["sandbox"]["filesystem"]
        assert f"{skill}/exercise.md" in fs["denyRead"]
        assert str(skill) in fs["allowRead"]


# ---------------------------------------------------------------------------
# A checkout reached through a symlink.
#
# REPO used to come from a plain `pwd`, which keeps symlinks, while SKILLS_ROOT
# comes from Python's `.resolve()`, which removes them. Through a symlinked
# checkout (anything under /tmp on macOS) the two spellings differed with no
# override in force, so the "another skills folder is in use" loop fired and
# denied the stage's own skill folder under the symlinked spelling while the
# allow list granted it under the resolved one.


def _dispatch_through_symlink(tmp_path, stage, **env):
    link = tmp_path / "linked-repo"
    link.symlink_to(REPO, target_is_directory=True)
    run = tmp_path / "run"
    run.mkdir()
    env.setdefault("PATH", _path_with(_bwrap_dir(tmp_path, works=True)))
    proc = subprocess.run(
        [str(link / "scripts" / "dispatch-stage.sh"), stage, str(run)],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "RUBRICA_LAB": str(tmp_path / "lab"),
            "RUBRICA_PRINT_SETTINGS": "1",
            **env,
        },
    )
    return link, proc


def test_a_symlinked_checkout_never_denies_the_stages_own_skill_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("RUBRICA_SKILLS_DIR", raising=False)
    link, proc = _dispatch_through_symlink(tmp_path, "score")
    perms, sandbox, _ = _paths(proc)
    deny = perms["permissions"]["deny"]
    own = [rule for rule in deny if "/rb-score/" in rule or rule.rstrip(")").endswith("/rb-score")]
    # The one rule inside the folder is its exercise.md, under the resolved
    # spelling (test_the_stage_cannot_read_its_exercise).
    assert own == [f"Read(/{SHIPPED_SKILLS}/rb-score/exercise.md)"], own
    assert f"Read(/{SHIPPED_SKILLS}/rb-score/**)" in perms["permissions"]["allow"]
    assert f"{SHIPPED_SKILLS}/rb-score" not in sandbox["sandbox"]["filesystem"]["denyRead"]
    # One spelling throughout: the symlinked path appears in no rule at all.
    assert not any(str(link) in rule for rule in deny), deny


def test_without_the_override_the_extra_repository_deny_loop_does_not_fire(tmp_path, monkeypatch):
    monkeypatch.delenv("RUBRICA_SKILLS_DIR", raising=False)
    _, proc = _dispatch_through_symlink(tmp_path, "score")
    perms, _, _ = _paths(proc)
    # Each denied folder yields two rules (the folder and its `/**`), so count
    # the rules each folder got rather than the rules overall.
    marker = f"/{SHIPPED_SKILLS.name}/rb-"
    # Less the stage's own exercise.md, the one file denied inside its folder
    # (test_the_stage_cannot_read_its_exercise).
    exercise = f"Read(/{SHIPPED_SKILLS}/rb-score/exercise.md)"
    skill_rules = [r for r in perms["permissions"]["deny"] if marker in r and r != exercise]
    per_folder = {}
    for rule in skill_rules:
        folder = rule.removeprefix("Read(/").removesuffix(")").removesuffix("/**")
        per_folder.setdefault(folder, []).append(rule)
    # Each sibling exactly once, and nothing more: the second loop would add
    # every repository skill folder again, the stage's own among them.
    siblings = {str(d) for d in SHIPPED_SKILLS.glob("rb-*") if d.name != "rb-score"}
    assert set(per_folder) == siblings, sorted(set(per_folder) ^ siblings)
    assert all(len(rules) == 2 for rules in per_folder.values()), per_folder


# ---------------------------------------------------------------------------
# A re-dispatched challenge or instantiate member's own earlier output is moved
# aside by the dispatcher before the member starts, so the stage never sees it.
#
# These run the real dispatch line against the stub `claude`, which records what
# it finds at the member's own output paths: "the file is gone" has to be true
# *when the stage runs*, not merely after the script exits.
#
# Measured in both directions before committing, each mutation made in place in
# the script and reverted after: the move block disabled turns the challenge,
# instantiate, two-re-dispatch and both unwritable tests red; `mv` swapped for
# `cp` turns the challenge and instantiate tests red (the stub sees "present");
# the counter loop replaced with a fixed `1` turns the two-re-dispatch test red;
# the folder-creation failure made non-fatal turns both unwritable tests red.
# Measured the same way on 2026-12-16: dropping the three artifact files from the
# list turns both instantiate tests red, and adding the calibration verdict to it
# turns the artifact-instance test red.
# ---------------------------------------------------------------------------
# Every file an instance can have. A tool instance has seed.json, expected.json
# and rationale.md. An artifact instance has task.json, reference_a.json and
# reference_b.json in place of expected.json.
INSTANCE_FILES = (
    "seed.json",
    "expected.json",
    "task.json",
    "reference_a.json",
    "reference_b.json",
    "rationale.md",
)
ARTIFACT_INSTANCE_FILES = (
    "seed.json",
    "task.json",
    "reference_a.json",
    "reference_b.json",
    "rationale.md",
)


def _probe(tmp_path):
    """What the stub found at each probed path, as {path: "present"|"absent"}."""
    lines = (tmp_path / "stub-probe.txt").read_text(encoding="utf-8").splitlines()
    return {path: state for state, path in (line.split(" ", 1) for line in lines)}


def _probe_env(tmp_path, paths):
    return {
        "STUB_PROBE_PATHS": ":".join(str(p) for p in paths),
        "STUB_PROBE_RECORD": str(tmp_path / "stub-probe.txt"),
    }


def _challenge_run(tmp_path, sid="scn-001", body='{"old": "verdict"}'):
    run = tmp_path / "run"
    (run / "05-verdicts").mkdir(parents=True, exist_ok=True)
    (run / "05-verdicts" / f"{sid}.json").write_text(body, encoding="utf-8")
    return run.resolve()


def test_a_re_challenge_finds_no_earlier_verdict_and_the_old_one_is_kept_aside(tmp_path):
    run = _challenge_run(tmp_path)
    verdict = run / "05-verdicts" / "scn-001.json"
    proc, _ = _dispatch_with_stub_claude(
        tmp_path, "challenge", str(run), "scn-001", run=run, **_probe_env(tmp_path, [verdict])
    )
    assert _probe(tmp_path) == {str(verdict): "absent"}, "the stage saw its earlier verdict"
    kept = run / "superseded" / "challenge" / "scn-001" / "1" / "scn-001.json"
    assert kept.read_text(encoding="utf-8") == '{"old": "verdict"}'
    assert f"moved aside: {verdict} -> {kept}" in proc.stdout


def test_a_re_instantiate_finds_none_of_its_earlier_files(tmp_path):
    run = (tmp_path / "run").resolve()
    instance = run / "04-instances" / "scn-001"
    instance.mkdir(parents=True)
    for name in INSTANCE_FILES:
        (instance / name).write_text(f"old {name}", encoding="utf-8")
    own = [instance / name for name in INSTANCE_FILES]
    proc, _ = _dispatch_with_stub_claude(
        tmp_path, "instantiate", str(run), "scn-001", run=run, **_probe_env(tmp_path, own)
    )
    assert _probe(tmp_path) == {str(p): "absent" for p in own}
    kept = run / "superseded" / "instantiate" / "scn-001" / "1"
    for name in INSTANCE_FILES:
        assert (kept / name).read_text(encoding="utf-8") == f"old {name}"
        assert f"moved aside: {instance / name} -> {kept / name}" in proc.stdout


def test_instantiate_moves_an_artifact_instances_files_aside(tmp_path):
    """Each of the instance's files is moved, and its calibration verdict stays in place.

    The verdict is the calibrate stage's output, not the member's, and it is
    outside the instance directory. It stays as evidence: check-refs holds it to
    the instance files through its out-of-date rule, and a rejected scenario's
    last verdict is what a `failed_calibration` rejection cites.
    """
    run = (tmp_path / "run").resolve()
    instance = run / "04-instances" / "scn-001"
    instance.mkdir(parents=True)
    for name in ARTIFACT_INSTANCE_FILES:
        (instance / name).write_text(f"old {name}", encoding="utf-8")
    calibration = run / "05-calibration" / "scn-001.json"
    calibration.parent.mkdir()
    calibration.write_text('{"old": "calibration"}', encoding="utf-8")
    own = [instance / name for name in ARTIFACT_INSTANCE_FILES]
    proc, _ = _dispatch_with_stub_claude(
        tmp_path,
        "instantiate",
        str(run),
        "scn-001",
        run=run,
        **_probe_env(tmp_path, [*own, calibration]),
    )
    assert _probe(tmp_path) == {
        **{str(p): "absent" for p in own},
        str(calibration): "present",
    }
    kept = run / "superseded" / "instantiate" / "scn-001" / "1"
    assert sorted(p.name for p in kept.iterdir()) == sorted(ARTIFACT_INSTANCE_FILES)
    for name in ARTIFACT_INSTANCE_FILES:
        assert (kept / name).read_text(encoding="utf-8") == f"old {name}"
        assert f"moved aside: {instance / name} -> {kept / name}" in proc.stdout
    assert calibration.read_text(encoding="utf-8") == '{"old": "calibration"}'
    assert "05-calibration" not in proc.stdout


def test_two_re_dispatches_keep_both_earlier_copies(tmp_path):
    run = _challenge_run(tmp_path, body="first")
    _dispatch_with_stub_claude(tmp_path, "challenge", str(run), "scn-001", run=run)
    # The stub writes nothing, so put a second "earlier" verdict back by hand.
    (run / "05-verdicts" / "scn-001.json").write_text("second", encoding="utf-8")
    _dispatch_with_stub_claude(tmp_path, "challenge", str(run), "scn-001", run=run)
    base = run / "superseded" / "challenge" / "scn-001"
    assert (base / "1" / "scn-001.json").read_text(encoding="utf-8") == "first"
    assert (base / "2" / "scn-001.json").read_text(encoding="utf-8") == "second"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
@pytest.mark.parametrize("locked", ["run", "superseded"])
def test_a_superseded_folder_that_cannot_be_created_is_a_usage_error_before_dispatch(
    tmp_path, locked
):
    """Exit 2, and the stub never runs: no prompt re-dispatch fixes a permission.

    Two shapes: the run root itself unwritable (so `superseded/` cannot be made),
    and an existing `superseded/` that is read-only (so the member's folder under
    it cannot be made).
    """
    run = _challenge_run(tmp_path)
    target = run
    if locked == "superseded":
        target = run / "superseded"
        target.mkdir()
    target.chmod(0o555)
    try:
        proc, record = _dispatch_with_stub_claude(
            tmp_path, "challenge", str(run), "scn-001", run=run, expect_exit=2
        )
    finally:
        target.chmod(0o755)
    assert "cannot create" in proc.stderr
    assert not record.exists(), "the stub was dispatched after the move failed"
    assert (run / "05-verdicts" / "scn-001.json").exists(), "the earlier verdict was lost"


def test_a_first_dispatch_moves_nothing(tmp_path):
    run = (tmp_path / "run").resolve()
    (run / "05-verdicts").mkdir(parents=True)
    proc, record = _dispatch_with_stub_claude(tmp_path, "challenge", str(run), "scn-001", run=run)
    assert record.exists(), "the stub was not dispatched"
    assert not (run / "superseded").exists()
    assert "moved aside" not in proc.stdout


def test_print_settings_mode_moves_nothing(tmp_path):
    """A mode that dispatches nothing must leave the run as it found it."""
    run = _challenge_run(tmp_path)
    _paths(_dispatch(tmp_path, "challenge", str(run), "scn-001", run=run))
    assert (run / "05-verdicts" / "scn-001.json").exists()
    assert not (run / "superseded").exists()


# The write-scope step. `mapfile < <(...)` returns 0 whatever the command inside
# does, so the old `|| { ... exit 2; }` around it could never fire: a failing
# lookup printed a traceback and then "resolved to an empty write scope", which
# blames the skill's `writes` for a fault somewhere else.


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_a_failing_write_scope_step_stops_with_its_own_reason(tmp_path):
    """Exit 2 with the script's own reason, and the stub claude never runs."""
    run = (tmp_path / "run").resolve()
    batches = run / "02-batches"
    batches.mkdir(parents=True)
    batches.chmod(0o000)
    try:
        proc, record = _dispatch_with_stub_claude(
            tmp_path, "propose", str(run), "b01", run=run, expect_exit=2
        )
    finally:
        batches.chmod(0o755)
    assert "could not resolve the write scope for stage 'propose'" in proc.stderr
    # The reason is the script's line, not the harness's guess at one.
    assert "cannot read run directory" in proc.stderr
    assert "02-batches" in proc.stderr
    assert "empty write scope" not in proc.stderr
    assert "Traceback" not in proc.stderr
    assert not record.exists(), "the stub was dispatched after the scope lookup failed"


def test_a_genuinely_empty_write_scope_still_says_so(tmp_path):
    """The other half: a contract that resolves to nothing, at exit 0, is still
    reported as an empty scope rather than as a lookup failure."""
    skills = tmp_path / "skills"
    skill = skills / "rb-propose"
    skill.mkdir(parents=True)
    text = (REPO / "src" / "rubrica" / "skills" / "rb-propose" / "SKILL.md").read_text()
    assert 'writes = ["scenario_part"]' in text
    skill.joinpath("SKILL.md").write_text(
        text.replace('writes = ["scenario_part"]', "writes = []"), encoding="utf-8"
    )
    run = (tmp_path / "run").resolve()
    run.mkdir()
    proc, record = _dispatch_with_stub_claude(
        tmp_path,
        "propose",
        str(run),
        "b01",
        run=run,
        expect_exit=2,
        RUBRICA_SKILLS_DIR=str(skills),
    )
    assert "stage 'propose' resolved to an empty write scope" in proc.stderr
    assert "could not resolve the write scope" not in proc.stderr
    assert not record.exists()
