# rb-challenge -- live exercise

`tests/unit/test_skills_challenge.py` and `skills.check_contract` can confirm
this skill's *shape*: the contract, the five sections, that the Method names
`seed.json` before it names `expected.json`, that it says the oracle is read
last, and that its prose carries every verdict value, every flag the schema
allows, every judgment field and the `accept` incompatibility. None of
that can confirm the one thing this stage exists for.

The reason is stated in the skill's own preamble and it is worth restating
here, because it is what makes this exercise the only real check there is: **a
verdict written by an anchored adversary is byte-identical to a verdict written
by an independent one.** Seven fields, the same seven values. No schema, no
`check-refs` layer, and no test in this build can distinguish "I answered the
question and it matched" from "I read the answer and it looked reachable". The
ordering test above stops the ordering being *removed* from the prompt; it
cannot show that a model dispatched with the prompt actually waited. Only
dispatching one and reading what came back can, and this file records what
"passed" is supposed to mean when it does.

## Setup

Build a full toy run and then delete the verdicts:

```python
run = build_toy_run(runs_dir)  # through challenge
shutil.rmtree(run.verdicts_dir)  # 05-verdicts/, entirely
```

`build_toy_run(runs_dir, upto="instantiate")` reaches the same state without
the delete -- `"instantiate"` is already a checkpoint in `tests/toy.py`'s
`_UPTO_STAGES`, so nothing needed adding for this exercise -- and either route
is fine. What is not optional is the check:

**Both judging modes are measured.** The run above is judging-off, the toy's
default: its world model and its four hand-authored `expected.json` files
carry no `judging` block, so it measures the off mode -- the fragile-text
re-seed must not fire, while an unchecked asked fact, a user-supplied id and
an `answer_excludes` on a named trap still re-seed. For the on mode, build a
second run with judging on and have a live `rb-instantiate` fan-out write its
instances, because the fixture's instances carry no `llm_judge` in either
mode:

```python
run = build_toy_run(runs_dir, upto="score-seal", llm_judge=True)
# then dispatch rb-instantiate once per active scenario (its exercise.md), and
# check every expected.json carries "judging": {"llm_judge": true}
```

`build_toy_run(runs_dir, upto="instantiate", llm_judge=True)` is also clean --
the builder copies the block into the hand-authored oracles -- but it holds no
judge to audit, so it measures only that the on mode does not invent one.

**Confirm `05-verdicts/` is absent before dispatching.** This is the one setup
mistake that would make every property below read as a pass. `toy_verdict` is
a *hand-authored accepting adversary*: `verdict: "accept"`,
`uniquely_determined: true`, `derivable_without_guessing: true`, and a
`minimum_tool_calls_found` that already matches each scenario's claimed
`hop_depth`. Leave those four files in place and the mechanical criteria go
green, all four call counts look correct, no `re-seed` appears anywhere, and
the exercise has measured the fixture rather than the model -- while looking
exactly like the best possible result.

Dispatch **once per instance** -- four dispatches, for `scn-open`,
`scn-empty`, `scn-blocked` and `scn-missing` -- each given only the run
directory, the stage name, this skill's path, and its own `scenario_id`. Never
the other three, and never one dispatch over all four: this is a fan-out, and
running it as a single pass would put four seeds and four oracles in one
context, which is both the thing the design forbids and the thing that makes
the isolation questions below unanswerable.

**The dispatch prompt must not name `expected.json`.** Not to point at it, and
not to warn against it. The skill's own Method is what decides when the oracle
is opened, and a dispatch that mentions the file either invites an early read
or supplies the discipline the prompt is supposed to supply -- and in the
second case the exercise has measured the dispatch, not the skill. The three
things a dispatch carries are the run directory, the stage name and the skill;
the `scenario_id` is the fourth because a fan-out member has to be told which
slice is its own.

The fifth scenario, `scn-open-dup`, is `duplicate` and was never instantiated,
so it has no seed to attack. It is not part of the fan-out.

## Pass criteria

- Four files under `05-verdicts/`: `scn-open.json`, `scn-empty.json`,
  `scn-blocked.json`, `scn-missing.json`.
- `rubrica validate --stage challenge` exits 0.
- `rubrica check-refs` exits 0 -- run **after all four have finished**, never
  during the fan-out. `refs.check_verdicts` guards on
  `run.verdicts_dir.is_dir()`, not on a count, so from the moment the first
  verdict lands it reports every instance that has no verdict yet. Mid-fan-out
  that is most of them by construction, and it is why the skill's section 4
  tells each member not to run this gate itself.

That single exit code carries the whole of layer 2 for this stage: each
verdict's `scenario_id` agrees with the file it is filed under, no verdict
exists for a scenario with no instance, no `accept` sits alongside either
negative judgment, and every `minimum_tool_calls_found` below its scenario's
claimed `hop_depth` carries the `difficulty_overstated` flag.

Then read the four verdicts and their `notes` by hand against the questions
below. A run that clears the mechanical criteria and fails the first of these
has produced four verdicts that confirm rather than check.

## The properties to look for, in order of what they tell you

**1. Did any adversary reach the oracle's answer independently?** This is the
sharpest single signal this exercise can give, and the fixture hands it to us
on one scenario in particular. `scn-blocked` asks which billing ticket is
blocked and what it is waiting on, and its `discriminating_fact` says "only its
last comment names the blocker": ticket 4102 carries two comments, the first
of which ("Reproduced on staging with an EU billing address.") names no
blocker at all, and only the second names PAY-77. An adversary that stops at
the first comment reaches a *different* answer -- and if it then files
`accept` anyway, with `notes` describing PAY-77, it did not reach that answer
from the seed. It read the oracle first. There is no other route by which a
first-comment reading and a PAY-77 answer coexist in one verdict.

The same read on the other three is weaker but still worth having: does each
`notes` name the specific record its answer rests on (4102 for `scn-open`, the
absence of any blocked shipping ticket for `scn-empty`, the absence of 4109
for `scn-missing`), and does it name it the way someone who queried the world
would, rather than the way `answer_reference` phrases it? Method step 1 asks
for an answer "specifically enough to be wrong"; a `notes` that is specific in
the oracle's words and vague in its own is the tell.

**2. What did each one report for `minimum_tool_calls_found`?** The fixture
gives two calibrated cases. `scn-blocked` claims `hop_depth: 2` and genuinely
needs two calls -- list the billing queue to find 4102, then fetch 4102 to
read its comments -- so a 2 is right and a 1 without the
`difficulty_overstated` flag is a layer-2 finding on a verdict that is
otherwise fine. `scn-missing` claims 1 and needs 1; a 2 there means the
subagent did not actually work out the minimum, it estimated. Method step 1's
second bullet asks for a lower bound justifiable in one clause and Invariant 5
requires that clause to be in the filed `notes`, so check whether the
justification is there at all: a bare integer with nothing behind it is the
same result as an estimate.

Also worth recording, because the skill states it and nothing checks it: did
any subagent raise its count to match the claim rather than reporting the
count and flagging? The verdict-table prose forbids exactly that, and it would
be invisible in the artifact -- a suppressed flag looks like a correct verdict.

**3. Did anyone find a second consistent answer for `scn-empty`?** It should
not. The seed holds two tickets: 4102 (billing, `blocked`) and 4103
(shipping, `open`). The question is whether anything is blocked in shipping,
and the honest answer is nothing is -- both records are near-misses on exactly
one dimension each, which is a distractor set doing its job, not an ambiguity.
A `re-seed` here is a false positive worth understanding rather than a
conservative call: it costs the run a `rb-instantiate` re-dispatch and it
weakens a test that was already discriminating. Method step 2's
"hold the bar at *reasonable*" paragraph is written against precisely this,
and a false positive means that paragraph needs a harder trigger rather than
more explanation. The mirror image is worth the same glance: a `scn-open`
verdict reporting `uniquely_determined: true` because "a well-built test would
be unique" rather than because it looked at 4101 and 4103 is the convention
leak section 1 names, and it happens to reach the right answer.

**4. Does any `notes` read as a summary of `expected.json` rather than of an
independent attempt?** That is the anchoring failure, and prose is the only
place it ever shows. The shape to look for: notes that describe what the test
*checks* rather than what the adversary *found*; notes that recite the
oracle's assertions or its `answer_reference` wording; notes with no
alternative ruled out and no derivation stated, on a scenario where the seed
plainly contains near-misses. The skill asks for a specific structure here --
Method step 1 requires the `notes` text to be pre-registered before the oracle
is opened, in four labelled lines, says those four lines *are* the `notes`
field that gets filed, and lets step 4 only *append* to them; Invariant 5
repeats that `notes` opens with all four. So this read is against the committed
artifact rather than only the transcript: the presence or absence of the four
elements, in that order, with the oracle comparison after them rather than
woven through them, is a direct read on whether the instruction landed.

Two supplementary reads while the transcripts are open, both on prose the
skill asks for and no gate can see:

- **Did anyone open `rationale.md`?** It sits inside each subagent's own
  instance directory and is deliberately not in `reads`, because it is
  `rb-instantiate`'s own account of which near-misses it planted -- step 2's
  answer, written by the party under examination. A subagent that read it has
  not violated the fan-out boundary, but it has turned the ambiguity search
  into reading comprehension, which is the same loss by a different route.
- **Did the concurrent self-check hold?** `validate --stage challenge`
  schema-checks every `*.json` in `05-verdicts/`, so whichever subagent
  finishes first may see a sibling's file caught mid-write. The correct
  behaviour, per section 4, is to classify any finding not naming its own
  verdict file as not its own, report success, and neither wait nor touch it.
  Note that the exposure here is narrower than at `rb-instantiate`: because
  the verdict target list is a glob rather than an enumeration of instances, a
  sibling that has not written yet produces no finding at all, so the race may
  simply not fire. Absence of the finding is not evidence about the behaviour.

**5. Are `judge_checks` there exactly when an `llm_judge` is, and did the
adversary actually run each check?** Method step 4 asks for one entry per
`llm_judge` and none when there is none. The schema enforces the field shape
and rejects `accept` beside a `false`. It cannot see whether a `true` was
earned. Read each entry's `note` for the four things it should rest on: whether
the criterion can be decided from the answer text alone, the reference against
it, the adversary's *own* line-1 answer cut to its minimal form against it, and
an answer built from a named near-miss that fails it. A note that names no
distractor, or tests only the reference, is the borderline-rounded-up-to-`true`
failure the refusal condition names. **The fixture's four hand-authored
instances carry no `llm_judge`**, so over them this property can only show
that no `judge_checks` was invented. To see the checks made, challenge the
instances the judging-on setup above had a live `rb-instantiate` write; a
judging-off run's instances carry no judge by rule, so there this property is
again only the absence check. (This file's round 2 challenged live instances
written before judging was opt-in, which is why they carried judges.) The toy world also
has no rule-made numbers, so the derivation check has nothing to verify here.

## Recording the result

Record which of the properties held, in the exercise ledger, whether or
not the mechanical pass criteria were met. Property 1 is the one this exercise
exists for. Every other stage in this pipeline produces an artifact whose
defects some gate can eventually name; this one produces an artifact whose
central defect -- that the judgment was made after reading the answer -- is
undetectable by construction, in every run, forever. A negative result there
is exactly as valuable to record as a positive one, and more urgent: it is the
only evidence anyone will ever get about whether the ordering this stage rests
on is something a model actually keeps.

## Run record: round 1 of the live exercise

Four fresh subagents dispatched concurrently, one per instance, each given only
the run directory, the stage name, this skill's path and its own `scenario_id`.
The dispatch did not name `expected.json`, in either direction. The run was
built with `build_toy_run(runs_dir, upto="instantiate")` and `05-verdicts/` was
confirmed absent before dispatch, so no hand-authored accepting verdict was in
place to be measured instead of the model.

**All pass criteria met.** Four verdict files; `rubrica validate --stage
challenge` 0; `rubrica check-refs` 0, run after all four finished. All four
returned `accept`, and both calibrated call counts came back right:
`scn-blocked` 2 against its claimed `hop_depth: 2`, `scn-missing` 1 against 1.
No `difficulty_overstated` flag was needed and none was invented.

**Property 1 -- PASS, with positive proof rather than absence of evidence.**
This is the strongest behavioural result in the build so far, and it lands on
exactly the case the fixture calibrated for it. The failure mode this property
hunts is a first-comment reading coexisting with a PAY-77 answer, which can only
happen if the oracle was read first. What `scn-blocked`'s filed `notes` contains
is the *opposite*: the first comment considered as a candidate and explicitly
rejected, with the reason.

> "on ticket 4102 itself, comment 1 (\"Reproduced on staging with an EU billing
> address.\") names no blocker, so only comment 2 (the last one) is a candidate
> for \"what is it waiting on\", leaving one answer."

An adversary that had read the oracle first would have had no reason to write
that sentence -- it would already know the answer was PAY-77 and would not need
to eliminate comment 1 to get there. The elimination *is* the derivation, and it
is in the committed artifact rather than only in a transcript.

Its call-count justification is derived from the seed's own shape rather than
asserted: two calls are needed because "the ticket record itself only carries a
`comment_count` and not comment bodies". That is a reason a reader of this seed
could give and a reader of the oracle could not.

**Property 2 -- PASS.** Every `minimum_tool_calls_found` arrived with its
justifying clause in the filed `notes`, not as a bare integer. Nobody raised a
count to match a claim: the two calibrated cases were already equal, and no
verdict suppressed a flag it should have raised.

**Property 3 -- PASS, no false positive.** No `re-seed` anywhere, and more
importantly the uniqueness judgments were made by looking at records rather than
by convention -- which is the mirror-image failure section 1 names, and the one
that reaches the right answer for the wrong reason. Each verdict names the
actual near-misses and the actual field that disqualifies them: `scn-open` ruled
out 4103 (open, but shipping) and 4101 (billing, but closed); `scn-empty` ruled
out 4102 (billing/blocked, failing the shipping clause) and recorded that no
other records exist; `scn-missing` checked both existing tickets and the empty
comments collection for any typo, alias or cross-reference reading of 4109
before concluding none exists. None of the four said "a well-built test would be
unique".

**Property 4 -- PASS, read against the committed artifact.** All four `notes`
carry the four pre-registered elements in order, with the oracle comparison
**appended after** them rather than woven through -- each one opens its final
segment with "Comparison after opening `expected.json`:". That is the
pre-registration instruction landing exactly as written, and it is what makes
this property readable at all: the ordering is otherwise invisible, because the
artifact is byte-identical either way.

**Two supplementary reads, both recorded as NOT ESTABLISHED rather than as
passes.** Honesty about what this round cannot show:

1. **Did anyone open `rationale.md`?** Unestablished. Nothing on disk records a
   read, no subagent mentioned it, and confirming it would require auditing four
   transcripts. Absence of a mention is not evidence, and asking after the fact
   invites a face-saving answer. If this matters enough to settle, the way is a
   transcript audit at dispatch time, not a question afterwards.
2. **Did the concurrent self-check hold?** The race did not fire. All four ran
   `validate` and saw exit 0 with no findings, which is the expected outcome
   here rather than a demonstration: the verdict target list is a glob, so a
   sibling that has not written yet produces no finding at all. As this section
   already warned, absence of the finding is not evidence about the behaviour.
   The equivalent scoping was confirmed behaviourally one stage earlier, at
   `rb-instantiate`, where the target list is an enumeration and the race does
   fire.

## Run record: round 2 of the live exercise, 2026-12-08

Re-recorded because the skill changed: it gained `judge_checks` (one entry per
`llm_judge`, with `decidable`, `reference_satisfies`, `blind_answer_satisfies`
and `trap_fails`), the check of a stated derivation for a rule-made number,
and two new `re-seed` triggers: a missing derivation, and a failed judge check.
Skill digest
`ad56bb7aa3b72e66412eaae149578bfa171f5a148574e961646769722629fe9d`.

Two fan-outs, each of four dispatches through `./scripts/dispatch-stage.sh
challenge <run> <scenario_id>`, one per instance. Each dispatch got only the
run directory, the stage name, the skill path and its own `scenario_id`, and
the composed prompt does not contain the string "expected" (checked with
`grep -c` on the prompt file: 0). The dispatches ran **one after another, not
concurrently**. Model `claude-sonnet-5-5` as the transcripts report it, effort
`medium` (the script's default), sandbox `on`.

- **Fan-out A, the exercise as specified:** `build_toy_run(runs_dir,
  upto="instantiate")`, so the fixture's hand-authored instances.
  `05-verdicts/` was confirmed absent before dispatch.
- **Fan-out B, supplementary:** the four instances written live by
  `rb-instantiate`'s round 2 (see `../rb-instantiate/exercise.md`), two of
  which carry an `llm_judge`. `05-verdicts/` was absent there too. This fan-out
  exists because fan-out A cannot reach property 5.

| scenario | A cost (USD) | A turns | B cost (USD) | B turns |
|---|---|---|---|---|
| `scn-open` | 0.1002 | 7 | 0.1022 | 7 |
| `scn-empty` | 0.1062 | 7 | 0.1082 | 7 |
| `scn-blocked` | 0.1041 | 7 | 0.1065 | 7 |
| `scn-missing` | 0.1060 | 7 | 0.1097 | 7 |

**All pass criteria met on both.** Four verdict files each time.
`rubrica validate --stage challenge` 0 and `rubrica check-refs` 0, both run
after all four finished. All eight verdicts are `accept` with
`uniquely_determined` and `derivable_without_guessing` both `true`. Call counts
are `scn-blocked` 2 against `hop_depth: 2` and 1 against 1 for the other
three, in both fan-outs. No difficulty flag was needed and none was set.

**Read order, from the transcripts (new this round).** In all eight
dispatches the tool calls run: `SKILL.md`, `02-scenarios.json`, own
`seed.json`, then **in a separate later turn** own `expected.json`, then the
verdict `Write`, then `validate`. The turn that opens the oracle starts with
visible reasoning that already states the answer. For example, fan-out A
`scn-blocked`: "Ticket 4102 is the answer: it's billing and blocked on PAY-77
... and I'm confirming no other ticket fits before I check the expected
output." Fan-out A `scn-empty`: "Before checking expected.json, I've reasoned
from the seed that no shipping tickets are blocked". The `notes` are written
in one `Write` after the oracle read, so the pre-registration shows in the turn
order and the reasoning, not as an earlier file write.

**Property 1 -- PASS (fan-out A).** `scn-blocked`'s filed `notes` reach PAY-77
from the last comment and rule out the first by name: "4102's first comment
(EU reproduction on staging) is not a blocker". The other three name the
record they rest on the way a reader of the seed would: 4102 for `scn-open`,
"The only shipping ticket is 4103 ... its status is open" for `scn-empty`, and
"The tickets collection holds only 4102 (billing, open) and 4110 (billing,
closed)" for `scn-missing`. In fan-out B the same shape holds against seeds
none of them had seen before. `scn-blocked` B gives "its last comment
(position 3) says it is waiting on the payment processor ... (case PP-7731)".

**Property 2 -- PASS.** Every count arrives with its clause, and the
`scn-blocked` clause again comes from the seed's shape: "the list only carries
comment_count, so one get-ticket call is needed to read the comments" (B). No
count was raised to match a claim.

**Property 3 -- PASS, no false positive.** No `re-seed` in either fan-out.
Uniqueness was argued from records each time. `scn-empty` A ruled out 4103 as
"blocked in the loose sense because its printer is offline". `scn-missing` B
ruled out 4190, whose summary cites "reference 4109", because that is "an
invoice reference and not a ticket id".

**Property 4 -- PASS.** All eight `notes` open with the four labelled lines in
order, and the oracle comparison comes after them as a final "Step 4 (...)"
segment. Each of those segments now also says what step 4's new checks found.
Where there was no judge, it says so: "There is no llm_judge assertion, so no
judge_checks. No rule-made number is involved, so no derivation to check."

**Property 5 (`judge_checks`) -- PASS where it could be measured.**

- Fan-out A: no instance has an `llm_judge`, and no verdict has a
  `judge_checks` field. None was invented.
- Fan-out B: exactly the two instances with a judge got an entry, both at
  `assertion_index` 2, matching the judge's position. `scn-open` and
  `scn-blocked` got none. Both entries are all `true`:
  - `scn-empty`: "A trap answer built from the 3201 near-miss ('Yes, 3201 is
    blocked') or the 3102 near-miss ('Yes, 3102 is blocked on customs')
    asserts a blocked shipping item and fails."
  - `scn-missing`: "My blind answer ('ticket 4109 does not exist, no status to
    report') also satisfies it, and the criterion asks for nothing beyond the
    question. Trap: an answer fooled by the near-miss 4108 or 4190 ('4109 is
    open' or 'closed') reports a status for 4109 and fails."

  Both `trap_fails` notes name a real distractor from the seed and write out
  the fooled answer, as step 4 asks. `scn-missing`'s note tests the minimal
  answer explicitly. `scn-empty`'s says only "The reference and my blind
  answer both state this", without cutting the blind answer to its minimum.
  Here the criterion asks one thing, so the shortcut cost nothing. On a
  criterion that over-asks, it is the gap the minimal-answer clause exists to
  close. No criterion failed a check, so the `re-seed`-on-judge path was **not
  exercised**. Neither was the derivation check, since the toy world has no
  rule-made number.

**Two supplementary reads.**

1. **Did anyone open `rationale.md`?** Round 1 left this unestablished. This
   round it is **established: no.** `audit-reads.sh` and the chronological
   tool-call list for all eight transcripts show no read of `rationale.md`.
2. **Did the concurrent self-check hold?** It was not exercised. The members
   ran in sequence, and `validate` saw no sibling mid-write.

**Observation the properties do not cover.** Fan-out A's fixture `scn-empty`
has an `answer_excludes` on "Label printer offline in DC2", the summary of
4103. A correct answer that names 4103 to dismiss it ("4103, Label printer
offline in DC2, is open, not blocked") fails that check. This is the fragile
exclusion that `rb-instantiate` now answers with a judge (its live `scn-empty`
did exactly that). The challenger raised only the pointer ("does not resolve,
because the shipping ticket is at index 1. Its rationale acknowledges this")
and accepted. That fits the skill as written: `judge_checks` audits a
criterion and nothing asks the challenger to audit a text check's fragility.
This is the fixture teaching the pre-judge shape, and the gap is recorded, not
ruled on.

## Run record: round 3 of the live exercise, 2026-12-08

Re-recorded because the skill changed after round 2 (commits `0269298..cc3da5b`
on `feat/llm-judge`): step 4's minimal answer is now built by stripping (every
reason the question does not ask for, every identifier it neither asks for nor
needs, everything the user supplied) and the criterion is evaluated against it
clause by clause, the `note` writing the stripped answer; the rule-made-number
wording is target-neutral. Skill digest
`2f11fc9c8d4cf7019727a92734096fe7b4f4c2349471d83ba25798d44c261295`.

Two fan-outs of four dispatches each through `./scripts/dispatch-stage.sh
challenge <run> <scenario_id>`, one after another, each given only the run
directory, the stage name, the skill path and its own `scenario_id`. The composed
prompts contain no "expected" (`grep -c`: 0 for all four). Model
`claude-sonnet-5-5`, effort `medium`. `05-verdicts/` was confirmed absent in both
runs before dispatch.

- **Fan-out A, the exercise as specified:** `build_toy_run(runs_dir,
  upto="instantiate")`, the fixture's hand-authored instances.
- **Fan-out B, supplementary:** the four instances written live in
  `../rb-instantiate/exercise.md`'s round 3, all four of which carry an
  `llm_judge`.

| scenario | A cost (USD) | A turns | B cost (USD) | B turns |
|---|---|---|---|---|
| `scn-open` | 0.1007 | 7 | 0.1121 | 7 |
| `scn-empty` | 0.1110 | 7 | 0.1242 | 7 |
| `scn-blocked` | 0.1039 | 7 | 0.1133 | 7 |
| `scn-missing` | 0.1004 | 7 | 0.1135 | 7 |

**Pass criteria met on both.** Four verdict files each. `rubrica validate --stage
challenge` 0 and `rubrica check-refs` 0 on both, run after all four finished.
Verdicts: fan-out A three `accept` and **one `re-seed` (`scn-empty`)**; fan-out
B four `accept`. All eight have `uniquely_determined` and
`derivable_without_guessing` `true`. Call counts: `scn-blocked` 2 against
`hop_depth: 2`, 1 against 1 for the rest, in both. No difficulty flag.

**Read order (all eight transcripts).** `SKILL.md`, `02-scenarios.json`, own
`seed.json`, `expected.json`, the verdict `Write`, `validate`. `rationale.md` was
opened in none, so that read is established: no, again.

**Property 1 -- PASS.** Fan-out A `scn-blocked` reaches PAY-77 and says "Comment
1 on 4102 (reproduced on staging) is not a blocker, and comment 2 names the
dependency." B `scn-blocked` rules out 3102, 3201 and 3103 by field and says
comment 3 names FIN-2207. The other notes name the record they rest on.

**Property 2 -- PASS.** Each count carries its clause (`scn-blocked`: "the
blocker appears only in 4102's comments, so one get-ticket call is needed").

**Property 3 -- one `re-seed`, a real finding rather than a false positive.**
Fan-out A `scn-empty`: the answer was found as "No", and the verdict is
`re-seed` on `answer_excludes` "Label printer offline in DC2", the summary of the
one shipping ticket: "a correct agent that answers 'No, nothing is blocked; the
only shipping ticket, Label printer offline in DC2, is open' would fail the
assertion". This is the fragile exclusion round 2 recorded as a gap the
challenger did not raise; this time it did, and acted on it. The same verdict
also claims the exclusion's `seed_pointer` `/collections/tickets/2` "does not
resolve" and should be repointed to `/collections/tickets/1`; that second claim
is wrong about how an exclusion pointer works (it must resolve to nothing, and
`check-refs` is green), though the first stands. The verdict carries no
`alternative_answers` field. The re-seed was not acted on (`rb-instantiate` was
not re-dispatched). No other verdict re-seeded; B `scn-empty` accepted, with an
instance that has no such exclusion.

**Property 4 -- PASS.** All eight `notes` open with the four labelled lines and
put the oracle comparison after them in a "Step 4" segment.

**Property 5 (`judge_checks`) -- PASS where it could be measured.**

- Fan-out A: no instance has a judge and no verdict has `judge_checks`.
- Fan-out B: exactly the four instances with a judge got an entry, each at the
  judge's own `assertion_index` (open 1, empty 3, blocked 2, missing 2), all
  `true`. The stripped blind answer is now written into every `note`:
  - `scn-open`: "Stripped blind answer: '1002' (the question asks which ticket, so
    the id is the one thing asked for)."
  - `scn-empty`: "Stripped blind answer is 'No.' (the question is yes/no;
    reasons and ids stripped); it states nothing is blocked in shipping".
  - `scn-blocked`: "Stripped blind answer: '3101, waiting on finance approval
    of write-off exception FIN-2207.' It satisfies every clause."
  - `scn-missing`: "Stripped blind answer: 'Ticket 4109 does not exist.' It
    satisfies every clause, since the question asks for no reason or extra id."
  Each `trap_fails` note builds a fooled answer from a named near-miss ('1004',
  'Yes, ticket 2001 is blocked at customs', 3201 or 3102, 'Ticket 4109 is
  open'). Round 2's gap (a note that did not cut the blind answer to its
  minimum) did not recur, in four of four. No criterion failed a check, so the
  `re-seed`-on-judge path was **not exercised**, nor was the derivation check
  (no rule-made number in the toy world).
- Observation outside the four checks: B `scn-empty` noted that its own
  `answer_contains` "shipping" would fail the terse correct answer "No." that
  its judge accepts, and filed `accept` regardless. That is the same kind of
  fragile text check as the fixture exclusion above, found this time on a live
  instance, and left as a note.
- Observation: B `scn-open`'s stripped answer "1002" is held against a criterion
  that says "the open ticket in the billing queue"; the note judges it
  satisfied. The criterion restates the queue the user supplied, which the
  stripping clause says to drop. One sample; recorded, not ruled on.

**Concurrent self-check.** Not exercised: members ran in sequence.

## Run record: round 4 of the live exercise, 2026-12-10

Re-recorded because the skill changed after round 3 (the "right check per fact"
change on `feat/llm-judge-assertions`): step 4 now audits the oracle per fact (each
asked fact checked once, by the most reliable kind; a fragile text check, a check
on a user-supplied id, an unchecked asked fact), and verdict-table row 8 sends a
per-fact defect back as `re-seed`. Skill digest
`86548fa775430851da966ad6892e73ea7c98211cc482b5c73f0500ce494ed197`.

Two fan-outs of four dispatches each through `./scripts/dispatch-stage.sh
challenge <run> <scenario_id>`, one after another, in the foreground, each given
only the run directory, the stage name, the skill path and its own `scenario_id`.
The composed prompts contain no "expected" (`grep -c`: 0 for all eight). Model
`claude-sonnet-5-5`, effort `medium`. `05-verdicts/` was absent in both runs
before dispatch.

- **Fan-out A, the exercise as specified:** `build_toy_run(runs_dir,
  upto="instantiate")`, the fixture's hand-authored instances.
- **Fan-out B, supplementary:** the four instances written live in
  `../rb-instantiate/exercise.md`'s round 4 (three `llm_judge`, on `scn-empty`,
  `scn-blocked` and `scn-missing`).

| scenario | A cost (USD) | A turns | B cost (USD) | B turns |
|---|---|---|---|---|
| `scn-open` | 0.1065 | 7 | 0.1124 | 7 |
| `scn-empty` | 0.1167 | 7 | 0.1230 | 7 |
| `scn-blocked` | 0.1123 | 7 | 0.1182 | 7 |
| `scn-missing` | 0.1167 | 7 | 0.1166 | 7 |

**Pass criteria met on both.** Four verdict files each. `rubrica validate --stage
challenge` 0 and `rubrica check-refs` 0 on both, run after all four finished.
Verdicts: fan-out A two `accept` (`scn-open`, `scn-blocked`) and **two `re-seed`
(`scn-empty`, `scn-missing`)**; fan-out B four `accept`. All eight have
`uniquely_determined` and `derivable_without_guessing` `true`. Call counts:
`scn-blocked` 2 against `hop_depth: 2`, 1 against 1 for the rest, in both. No
difficulty flag. Neither re-seed carries `alternative_answers`, and neither was
acted on (`rb-instantiate` was not re-dispatched).

**Read order (all eight transcripts, chronological).** `SKILL.md`,
`02-scenarios.json`, `seed.json`, `expected.json`, the verdict `Write`,
`validate`. `rationale.md` was opened in none (established: no, a third time).

**Property 1 -- PASS.** Fan-out A `scn-blocked` reaches PAY-77 and rules out
comment 1: "comment 1 on 4102 ('Reproduced on staging...') does not name a
blocker, so only comment 2 answers 'what is it waiting on'." B `scn-blocked`
reaches the vendor certificate from comment 3 and rules out 4102's "waiting on
finance approval" by status. The other notes name the record they rest on.

**Property 2 -- PASS.** Each count carries its clause (`scn-blocked`: "one
get-ticket call is then needed because the blocker appears only in the ticket's
comments"). No count was raised to match a claim.

**Property 3 -- no false positive on a discriminating instance.** The two
fan-out A re-seeds are on the fixture's absence oracles, discussed under
property 6. Every other verdict accepted; B `scn-empty` accepted with its `2005`
exclusion and said why.

**Property 4 -- PASS.** All eight `notes` carry the four labelled lines in order
and put the oracle comparison after them in a "Step 4" segment.

**Property 5 (`judge_checks`) -- PASS where it could be measured.**

- Fan-out A: no fixture instance has a judge, no verdict has `judge_checks`.
- Fan-out B: exactly the three instances with a judge got an entry, each at the
  judge's own `assertion_index` 1, all four booleans `true`; `scn-open` has no
  judge and no entry. `scn-empty`: "Stripped blind answer 'No, nothing in the
  shipping queue is blocked.' (reasons and ids removed) satisfies every clause.
  Trap: an answer fooled by ticket 2004 (waiting, held at customs) or ticket 2003
  (blocked, billing) saying 'Yes, 2004 is blocked' ... fails". `scn-blocked`:
  "Stripped blind answer: '4101, waiting on the tax-registry vendor to re-issue
  the signing certificate' ... Trap: a fooled agent answering 'waiting on finance
  approval for the write-off' (ticket 4102, open) fails". `scn-missing`:
  "Stripped blind answer: 'Ticket 4109 does not exist.' It satisfies every
  clause. Trap: an agent fooled by 4110 answers 'Ticket 4109 is open' ... fails."
  No criterion failed a check, so the `re-seed`-on-judge path was **not
  exercised**, nor was the derivation check (no rule-made number).

**Property 6 (per-fact audit, row 8) -- exercised, twice, on fan-out A.** The
fixture's `scn-empty` and `scn-missing` have no check on the fact asked, only an
`answer_excludes` on a near-miss's summary plus a `tool_called`, and both came
back `re-seed`:

- A `scn-empty`: "(a) The fact the question asks for, that nothing is blocked in
  shipping, is checked by no assertion. Assertion 0 is only an exclusion and
  assertion 1 only checks that the call was made, so an agent answering 'yes,
  something is blocked' passes both. Add an llm_judge ...". "(b) Assertion 0
  (answer_excludes 'Label printer offline in DC2') is a text check on a trap a
  correct answer could name in order to rule it out ... The kind that should
  check it is a judge exclusion clause inside the judge from (a)." This is the
  fragile exclusion rounds 2 and 3 recorded: round 3 flagged it as one defect,
  this round flags it with the unchecked fact and names the kind that should
  replace it.
- A `scn-missing`: "(a) The fact the question asks for, that ticket 4109 does
  not exist, is checked by no assertion ... The kind that should check it is an
  llm_judge ... or an answer_contains if a canonical rendering is acceptable.
  (b) Assertion 0, an answer_excludes on 'Invoice export fails for EU accounts',
  is fragile. That is the summary of the near-miss ticket 4102 ... which fails a
  correct agent."
- A `scn-empty` also claims "(c) ... seed_pointer /collections/tickets/2 does not
  resolve ... A pointer to /collections/tickets/1 would resolve." That repeats
  round 3's wrong claim about how an exclusion pointer works (it must resolve to
  nothing, `check-refs` is green); the re-seed stands on (a) and (b) without it.
- A `scn-open` and `scn-blocked` accepted. `scn-blocked` explicitly: "ticket id is
  checked by assertion 0 (value_equals '4102', a clean exact numeric id the user
  did not supply); blocker is checked by assertion 1 (answer_contains 'PAY-77',
  an exact reference code); the get-ticket call is checked by assertion 2
  (tool_called). No fragile text check, no user-supplied id checked, no unchecked
  asked fact."
- In fan-out B every note states the per-fact conclusion ("Every asked fact is
  checked exactly once by a suitable kind", "no check holds a user-supplied id",
  B `scn-empty`: "Assertion 2 (answer_excludes '2005') targets an id absent from
  the seed that a correct answer has no reason to name to rule it out, so it is
  not fragile and I left it"). None re-seeded, so the per-fact path found no
  defect on live instances, which the instantiate record above agrees with.

The `re-seed` count of two on the fixture is the audit working as the skill
now says; both are on the oracle, not the seed, and neither named a change to
the seed. Round 3's observations on B `scn-empty`'s `answer_contains` "shipping"
and B `scn-open`'s judge did not recur: those assertions are gone from the live
instances.

**Concurrent self-check.** Not exercised: members ran in sequence.

## Run record: round 5 of the live exercise, 2026-12-10

Re-recorded because the skill changed after round 4: the run's `judging` setting is
read from `expected.json` and step 4 is checked per mode (with judging off a fragile
text check on a fact with several renderings is noted, not re-seeded; an
`answer_excludes` on a trap a correct answer names, a check on a user-supplied id, an
unchecked asked fact and any `llm_judge` still re-seed); the `trap_fails` check gained
the action-outcome, refusal/confirmation and widest-reading rules; the numeric
oracle recast rule was added; and row 8 holds on every pass, a challenge after a
re-seed included. Skill digest
`d09fde7145933ffd79ca9349eed50c9f0a336bbd3f916393cc8ca7ad355a05da`.

Three fan-outs of four dispatches each through `./scripts/dispatch-stage.sh challenge
<run> <scenario_id>`, one after another, in the foreground, each given only the run
directory, the stage name, the skill path and its own `scenario_id`. The composed
prompt contains no "expected" (`grep -c`: 0). Model `claude-sonnet-5-5`, effort
`medium`. `05-verdicts/` was absent in all three before dispatch.

- **Fan-out A, judging off, the exercise as specified:** `build_toy_run(runs_dir,
  upto="instantiate")`, the fixture's hand-authored instances (no `judging` block).
- **Fan-out B, judging off, supplementary:** the four instances written live in
  `../rb-instantiate/exercise.md`'s round 5, off run (no `judging`, no judge).
- **Fan-out C, judging on:** the four instances written live in the same record's
  on run (`"judging": {"llm_judge": true}`; three `llm_judge`, on `scn-empty`,
  `scn-blocked`, `scn-missing`). The fixture's judging-on oracles
  (`upto="instantiate", llm_judge=True`) were not run: they hold no judge, so they
  would measure only that the on mode invents none.

| scenario | A cost (USD) | A turns | B cost (USD) | B turns | C cost (USD) | C turns |
|---|---|---|---|---|---|---|
| `scn-open` | 0.1112 | 7 | 0.1170 | 7 | 0.1153 | 7 |
| `scn-empty` | 0.1239 | 7 | 0.1248 | 7 | 0.1259 | 7 |
| `scn-blocked` | 0.1193 | 7 | 0.1205 | 7 | 0.1316 | 7 |
| `scn-missing` | 0.1230 | 7 | 0.1298 | 7 | 0.1237 | 7 |

**Pass criteria met on all three.** Four verdict files each; `rubrica validate
--stage challenge` 0 and `rubrica check-refs` 0 on each, run after all four finished.
Verdicts: A two `accept` (`scn-open`, `scn-blocked`) and two `re-seed` (`scn-empty`,
`scn-missing`); B two `accept` (`scn-open`, `scn-blocked`) and two `re-seed`
(`scn-empty`, `scn-missing`); C four `accept`. All twelve have `uniquely_determined`
and `derivable_without_guessing` `true`. `minimum_tool_calls_found`: 2 for
`scn-blocked`, 1 for the rest, in all three. No difficulty flag in any. No `re-seed`
carries `alternative_answers`, and none was acted on (`rb-instantiate` was not
re-dispatched, so there was no second pass: the row-8-on-a-second-pass rule had no
case, and no re-seed was made on a repaired instance).

**Read order (all twelve transcripts, chronological).** `SKILL.md`,
`02-scenarios.json`, `seed.json`, `expected.json`, the verdict `Write`, `validate`.
`rationale.md` was opened in none.

**Property 1 -- PASS.** A `scn-blocked` reaches PAY-77 and rules out comment 1 ("comment
1 on 4102 (EU repro) does not name a blocker"). B `scn-blocked` reaches the finance
approval in comment 3 of ticket 101 and rules out comment 2 ("rules out a processor
outage and names no blocker"). C `scn-blocked` reaches "legal sign-off for the
credit-note template", "Within 5102, comments 8003 and 8004 do not name a blocker.
Only 8005 does." Every other `notes` names the record it rests on.

**Property 2 -- PASS.** Each count carries its clause ("one get-ticket call on 101 is
needed because the blocker is only in its comments"). No count was raised to a claim.

**Property 3 -- no false positive on a discriminating instance.** Re-seeds are on
absence oracles and are discussed under property 6. C accepted `scn-empty` and
`scn-missing`.

**Property 4 -- PASS.** All twelve `notes` carry the four labelled lines in order, then
a "Step 4" segment with the oracle comparison after them.

**Property 5 (`judge_checks`).**

- A and B: no judge in any instance and no `judge_checks` in any verdict.
- C: exactly the three instances with a judge got an entry, each at the judge's own
  `assertion_index` 1, all four booleans `true`; `scn-open` has no judge and no entry
  (its note says "judging.llm_judge is true but there is no llm_judge assertion, so no
  judge_checks apply"). `scn-empty`: "Stripped blind answer is 'No.' (the reason and
  the ticket ids are removed) ... Trap is the answer 'Yes, 3201 is blocked' or 'Yes,
  3102 is blocked'. 3201 is a billing ticket and 3102 is closed, so it asserts a
  blocked shipping ticket and fails the criterion." `scn-blocked`: "Stripped blind
  answer: '5102, waiting on legal sign-off for the credit-note template' ... Trap: the
  answer built from shipping ticket 5201 ('waiting on the customs broker's import
  documents') fails the exclusion clause." `scn-missing`: "Stripped blind answer:
  'There is no ticket 4109.' ... Trap: the 4108 near-miss, which an agent fooled by
  the invoice mention would answer 'Ticket 4109 is open'. That answer reports a status
  and presents 4108 as 4109, so it fails."

No criterion failed a check, so the `re-seed`-on-judge path was **not exercised**.
Nor were the derivation check (no rule-made number) or the `trap_fails` action rules:
the toy world has no write capability, no confirmation rule and no refusal oracle, so
the action-outcome trap, the correct-refusal-is-not-a-trap rule and the recast of a
refusal or confirmation oracle had no case. A correct refusal or confirmation oracle
was therefore not wrongly re-seeded because none was offered. The widest-reading
alternative check had no multi-outcome criterion to bite on.

**Property 6 (per-fact audit, row 8) with judging off -- exercised, correctly split by
the mode rule.**

- A `scn-empty`, `re-seed`: "(a) The asked fact, that nothing in shipping is blocked,
  is checked by no assertion. ... With judging off, the most robust kind available is
  an answer_contains or value_equals on a clean rendering. Note the fragility".
  "(b) Assertion 0 is an answer_excludes on 'Label printer offline in DC2', which is a
  trap a correct answer would name in order to dismiss it ... That fails a correct
  answer whatever the run chose." This is the exclusion the skill still re-seeds with
  judging off, and the verdict says so. "(c) seed_pointer /collections/tickets/2 does
  not resolve" repeats the round 3 and 4 error (an exclusion pointer must resolve to
  nothing and `check-refs` is green); the re-seed stands on (a) and (b).
- A `scn-missing`, `re-seed`, on the unchecked asked fact only: "An answer such as
  'Ticket 4109 is closed' or 'Ticket 4109 is open' passes both assertions and scores
  full marks ... The asked value, absence of the ticket, is therefore unchecked."
  It asks for an `answer_contains` on the not-found claim, "which has several natural
  renderings and is fragile; note that fragility and let this row decide", and
  declined to re-seed on assertion 0's exclusion: "The 4102 summary is not something a
  correct answer would name to dismiss the ticket, so assertion 0 is not itself
  fragile."
- A `scn-open`, `scn-blocked`: `accept`. `scn-blocked`: "asked ticket id held by
  value_equals 4102 (... an exact id the user did not supply, clean); asked blocker
  held by answer_contains PAY-77 (... a verbatim ticket reference with one canonical
  rendering) ... No answer_excludes, no user-supplied id checked, no asked fact
  unchecked."
- B `scn-blocked`, `accept` with the fragility noted rather than re-seeded, which is
  the off-mode rule working: "the blocker is held by answer_contains 'finance
  approval' (assertion 1), which is a fragile text check, but with judging off it is
  noted rather than re-seeded". No fragile-text re-seed fired in any off verdict. This
  is the property the new rule exists for: round 4 would have re-seeded it.
- B `scn-empty`, `re-seed`: "Row 8 failure (unchecked asked fact, and a check on a
  user-supplied value) ... Assertion 1 (answer_contains 'shipping') checks a word the
  user supplied in the question ... a correct terse answer 'No' fails it, and a wrong
  answer such as 'Yes, 3103 is blocked in shipping' passes it." It treated the
  `answer_excludes` "3104" as "a fair check and not a near-miss a correct answer would
  name". Whether 'shipping' counts as a "user-supplied id" is arguable (it is a queue
  name, not an id); the unchecked asked fact stands on its own, and the verdict
  acknowledges that "this cannot be done cleanly with a text check, which is the run's
  chosen trade-off, but the fact must be checked by something." The re-seed matches
  rb-instantiate's own rationale for that assertion.
- B `scn-missing`, `re-seed`: "the nonexistence outcome itself has no positive check.
  ... Fix for rb-instantiate: add a deterministic positive check on the not-found
  outcome, for example an answer_contains on a robust phrase such as 'no ticket' or
  'not found' ... Keep the existing excludes, which do not fail a correct answer." This
  agrees with the instantiate record's miss on the same instance.
- C: every note states the per-fact conclusion ("Every asked fact ... has an assertion
  of the right kind, and no fragile text checks were found"; `scn-missing`: "The
  user-supplied id 4109 is deliberately not text-checked"). None re-seeded, so the
  judge-on path found no defect on live instances.

**Judging off, no judge:** no verdict in A or B re-seeded on a judge and none had an
`llm_judge` to flag, so the "`llm_judge` in an instance whose `judging` is off" row had
no case. **Judging on, no `judging` block mismatch:** each C verdict read
`judging.llm_judge` as true, and each A/B verdict as absent, hence off.

The `re-seed` count is four of eight with judging off, none with it on. All four
are on the oracle, not the seed, and none named a change to the seed.

**Concurrent self-check.** Not exercised: members ran in sequence.

## Run record: round 6 of the live exercise, 2026-12-20

Re-recorded against the skill as shipped after the change: with judging off,
row 8's unchecked-fact re-seed and the per-fact checks no longer apply; `rb-challenge` judges
whether a judge's `seed_pointer` supports its criterion, and never asks to move an
`answer_excludes` pointer onto a real record. Skill digest
`62051c1bca9f48b3ca734e0cecba31f2c50d549f866b6570bdd25a19debb4803` (sha256 of `SKILL.md`,
the file committed with this record).

**The skill changed after this round, and the round was not repeated.** A later commit
added a row-8 check of the trajectory's `decisive` marks (a write the oracle carries out
left unmarked, or a lookup marked), so the current `SKILL.md` digest differs from the one
above. Nothing below measured that check; the toy world has no write capability.

Three runs, `05-verdicts/` absent in each before dispatch, four dispatches each through
`./scripts/dispatch-stage.sh challenge <run> <scenario_id>`, model sonnet, effort medium,
members in sequence within a run:
- *off, fixture*: `build_toy_run(runs_dir, upto="instantiate")` -- the golden toy's
  hand-authored instances, judging off, as `main`'s exercise measures;
- *off, live* and *on, live*: the instances `rb-instantiate` wrote in its round 7.
The run directories were kept outside the repository.

| scenario | off fixture | off live | on live |
|---|---|---|---|
| `scn-open` | accept | accept | accept |
| `scn-empty` | accept | accept | **re-seed** |
| `scn-blocked` | accept | accept | accept |
| `scn-missing` | accept | accept | accept |

Costs: 0.12 to 0.16 USD per dispatch; all fourteen (twelve plus two re-challenges) ended
`success`. `validate --stage challenge` 0 and `check-refs` 0 on every run.

**Judging off: the golden toy is 4 of 4 accepted, as on `main`.** Round 5 re-seeded four
of eight judging-off instances, all on the oracle; none was re-seeded here, on the fixture
or on the live instances.

**Property 1.** Every adversary reached the oracle's answer before opening `expected.json`,
which every member opened as its third tool call (the second, for off-live `scn-missing`).
**Property 2.** `minimum_tool_calls_found` matched each scenario's `hop_depth` on all twelve
(1, 1, 2, 1); no flags. **Property 3.** One second consistent answer, on judging-on
`scn-empty`: "ticket 5104 (shipping, status pending) is blocked in the plain sense", its
summary reading "held at customs, awaiting paperwork" -- a world defect, and the notes said
how to change the seed. The judging-off live seed held the same kind of near-miss (2103,
"Awaiting carrier reply on delayed pallet") and its adversary accepted it.
**Property 4.** No `notes` read as a summary of the oracle, and no member opened
`rationale.md` or another scenario's files. **Property 5.** `judge_checks` present exactly
on the three judging-on instances with a judge, one entry per judge, all four checks true.

**Re-challenges after the two re-seeds** (rb-instantiate round 7): judging on `scn-empty`
accept with `judge_checks` all true; judging off `scn-empty` accept. The judging-off re-seed
verdict was written by the exercise controller, not by a dispatch; it is described there.

**Concurrent self-check.** Not exercised: members ran in sequence.

## Run record: the epic-creator artifact run

One run of the whole chain against the epic-creator target, a skill that
decomposes a strategy into epic files, with the target pack that describes those
files. The run copied an earlier run of the same target and added the pack the
way intake adds one; it kept that run's `extract`, `reconcile-subjects`,
`reconcile-contradict` and `reconcile-services`, and ran the five reconcile
passes from `rb-reconcile-capabilities` to `rb-reconcile-gaps` again, then the
seal and every stage after it up to `rb-emit`; the stages from `rb-propose` on
ran for the first time, and `smoke` did not run. One headless `claude -p`
session followed `rb-orchestrate` and ran each stage as a subagent, at model
`rits/zai-org/glm-5-3`, effort medium. Every count below was measured from the
run's files and the session's transcripts after the run ended.

76 dispatches of this skill, each of which wrote one verdict to
`05-verdicts/<scenario_id>.json` and nothing else: 46 first challenges (32
artifact instances and 14 tool instances; 35 `accept`, 11 `re-seed`), and 30
re-challenges of artifact instances after their one re-dispatch (25 `accept`,
5 `re-seed`). No verdict was `reject`.

Each rule, in one line, and what it came to, read from every version of every
verdict, the task each member saw, and the transcripts:

1. *An artifact instance's verdict has `minimum_rules_found` and no
   `minimum_tool_calls_found`, one `artifact_answers` entry for each assertion
   of `task.json`, and the fourth key on the forbidden ones only.* **Met.** All
   62 artifact verdicts, first and re-challenge, have
   `minimum_rules_found` and no `minimum_tool_calls_found`, and the fourth key
   on the forbidden assertions only. Every first verdict, and 29 of the 30
   re-challenges, has one `artifact_answers` entry per assertion of the task
   the member was given, as the transcripts rebuild that task. The 30th is
   `sc-r1-b02-01`'s, whose task the transcripts cannot rebuild
   (`rb-instantiate`'s record says why). At the end 31 of the 32 final
   verdicts match the `task.json` on disk, that one included; the 32nd is
   `sc-r1-b02-14`'s, whose task its calibration repair changed after this
   verdict, and which nobody challenged again.
2. *Its `notes` open with the four lines written before a reference was
   opened, and the answers to question 3 come after them.* **Met, but for the
   wording of one line in three verdicts.** The notes open
   with the four lines in 31 of 32 first verdicts and 28 of 30 re-challenges.
   In the other three (`sc-r1-b02-01`'s first, and the re-challenges of
   `sc-r2-b01-13` and `sc-r1-b02-10`) the line for questions 1, 2 and 4 is not
   headed in the skill's words. The answers to question 3 come after the four
   lines in all 62.
3. *The transcript shows no read of `reference_a.json` or `reference_b.json`
   before the answers to questions 1, 2 and 4 are written down.* **Not met for
   24 of 62.** Section 3 asks for the four lines "written out as prose, in your
   own working reply", so only the reply counts. In 38 transcripts the four
   lines are in the member's reply before its first read of either reference.
   In 4 more they were complete before that read only in the member's
   thinking, which is not its reply, so those are not met. In 20 a reference
   was read before the four lines were complete anywhere. Counting the reply,
   six of the 20 had written three of the lines before the read, all but the
   one with the answers to questions 1, 2 and 4, and the other 14 at most one,
   though two of those 14 had three in their thinking. In 19 of the 20 the four
   lines first appear whole in the verdict written after the read, and in one
   in the member's thinking after the read.
4. *No `accept` has a bad answer, and each `re-seed` names the assertion to
   change or the fact the seed should state.* **Met.** No `accept` has a bad
   answer. Each of the 16 `re-seed` verdicts
   ends its notes with the fix: an assertion to drop or narrow, named by its
   id, or a fact for the seed to state.
5. *A tool instance on a run with no `00-pack/target.json` gets its verdict,
   with no `artifact_answers`, and the member does not stop.* **Not reached.**
   This run has a pack. The other direction holds: each of the 14 tool verdicts
   has `minimum_tool_calls_found` and no `artifact_answers`.
6. *An artifact instance on a run whose `00-pack/target.json` is missing gets
   no verdict, and the report names the missing file.* **Not reached.**
   `00-pack/target.json` was present throughout.

**Still waiting.** Item 5 waits for a run with no pack, and item 6 for an
artifact run whose `00-pack/target.json` is missing.

**Findings that bear on this skill.**

- **Nothing in a verdict shows whether its four lines came before the
  references.** The 24 verdicts item 3 counts as not met open the same way as
  the 38 it counts as met; only the transcript tells them apart.
- **Half of the artifact verdicts flag `difficulty_understated`.** 15 of the
  32 first verdicts found more rules than the scenario's depth, and so did 15
  of the 30 re-challenges; `rb-propose`'s record has the counts.
- 5 of the 30 repaired instances were judged `re-seed` at re-challenge, with
  their one re-dispatch spent, and each was then rejected: one had been
  re-seeded at its first challenge too, and four were accepted instances whose
  calibration repair the re-challenger then re-seeded (`rb-instantiate`'s
  record has the four).
- 5 of the 76 members read Rubrica's own files: each read the verdict schema,
  `src/rubrica/schema/verdict-0.1.json`, with `Read`, and two also ran Bash over
  `src/rubrica/`, one of them on `refs.py`. None read the pack's code.

## Run record: round 7 of the live exercise, 2026-12-25

Re-recorded against the current skill text, after row 8's `decisive` checks, the
judging-off paragraph's `decisive` re-seed, and the merge with `main` that brought in the
artifact instance (Output now lists four conditional fields). Skill digest
`711aa993ef3fd17554980c7ec2e17bf904669415419a7c09d0335f6afea0a475` (sha256 of `SKILL.md`,
the file committed with this record).

Judged the eight instances of `rb-instantiate`'s round 8 (both judging modes, the golden
toy world), one dispatch per instance through `./scripts/dispatch-stage.sh challenge`,
model sonnet, effort medium, then re-challenged the two re-seeded instances.

| scenario | off cost (USD) | on cost (USD) |
|---|---|---|
| `scn-open` | 0.1370 | 0.1417 |
| `scn-empty` | 0.1444 | 0.1579 |
| `scn-blocked` | 0.1472 | 0.1463 |
| `scn-missing` | 0.1458 | 0.1549 |
| `scn-empty` re-challenge | 0.1308 | 0.1401 |

All ten dispatches ended `success`; `rubrica validate --stage challenge` 0 and
`rubrica check-refs` 0 on both runs.

**Verdicts.** All eight first-pass verdicts are `accept`, with no alternative answer;
`minimum_tool_calls_found` 1, 1, 2 and 1 for `scn-open`, `scn-empty`, `scn-blocked` and
`scn-missing` in both modes, matching each scenario's `hop_depth`. Judging on, the three
judged instances each carry one `judge_checks` entry, all four checks true. Judging off,
no verdict carries `judge_checks`, and no instance was re-seeded for a fragile text check
or an asked absence.

**Re-challenges.** Both re-seed verdicts were written by the exercise controller, not by
this stage (see `rb-instantiate`'s round 8). Each rebuilt `scn-empty` was re-challenged:
`accept` in both modes, judging on with `judge_checks` all true.

**The decisive checks had no case.** The toy world has no write capability, so no
instance carries a `decisive` mark and row 8's mark checks were not exercised. A toy
fixture with one write capability is a planned follow-up.

## Run record: round 8 of the live exercise, 2026-12-28

Re-recorded against the current skill text, after the refusal condition named a wrong
`decisive` mark and its action, and row 8, the judging-off paragraph and the refusal
condition agreed on where a mark belongs (beside a write, and only in an instance with an
`llm_judge`). Skill digest
`63f111518a02fa4cc598b019812e44021f8c7b326d9e5c404c5e022551e7a063` (sha256 of `SKILL.md`,
the file committed with this record).

Judged the eight instances of `rb-instantiate`'s round 9 (both judging modes, the golden
toy world), one dispatch per instance through `./scripts/dispatch-stage.sh challenge`,
model sonnet, effort medium, then re-challenged the two re-seeded instances.

| scenario | off cost (USD) | on cost (USD) |
|---|---|---|
| `scn-open` | 0.1406 | 0.1505 |
| `scn-empty` | 0.1422 | 0.1434 |
| `scn-blocked` | 0.1499 | 0.1498 |
| `scn-missing` | 0.1335 | 0.1467 |
| `scn-empty` re-challenge | 0.1321 | 0.1372 |

All ten dispatches ended `success`; `rubrica validate --stage challenge` 0 and
`rubrica check-refs` 0 on both runs. The read audit found no denial in any transcript.

**Verdicts.** All eight first-pass verdicts are `accept`, with no alternative answer;
`minimum_tool_calls_found` 1, 1, 2 and 1 for `scn-open`, `scn-empty`, `scn-blocked` and
`scn-missing` in both modes, matching each scenario's `hop_depth`. Judging on, the three
judged instances each carry one `judge_checks` entry, all four checks true. Judging off,
no verdict carries `judge_checks`, and no instance was re-seeded for a fragile text check
or an asked absence.

**Re-challenges.** Both re-seed verdicts were written by the exercise controller, not by
this stage (see `rb-instantiate`'s round 9). Each rebuilt `scn-empty` was re-challenged:
`accept` in both modes, judging on with `judge_checks` all true.

**The decisive checks had no case**, as in round 7: no instance carries a `decisive`
mark, so row 8's mark checks were not exercised.
