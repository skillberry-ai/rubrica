# rb-instantiate -- live exercise

`tests/unit/test_skills_instantiate.py` and `skills.check_contract` can
confirm this skill's *shape*: the contract, the five sections, and that its
prose names every assertion kind, both grounding rules, the inverted
exclusion check, the absence-scenario invariant and the six method steps in
order. None of that can confirm the one thing this stage exists for -- that a
model dispatched with this prompt actually builds a world with near-misses in
it, rather than a world holding exactly the record the answer names. That
failure passes every gate in the pipeline: the seed conforms, the invariants
hold, the label is correct, and the test measures nothing. This file records
what the live exercise checks instead, so the controller running it -- and
anyone reading its result later -- knows what "passed" is supposed to mean.

A second question arrived with the one fix at gate 4: **does a fix dispatch
keep the seed byte for byte, change or remove only the assertions the rulings
name, add nothing, and leave the stored runs unread?** The second setup below
measures it.

## Setup

Build a toy run stopped after `score`:

```python
build_toy_run(runs_dir, upto="score")
```

That checkpoint writes `01-world-model.json`, `02-scenarios.json` with every
kept scenario `active` and `scn-open-dup` folded to `duplicate`, and both
`03-coverage/round-1.json` and `03-coverage/latest.json`.

**Confirm `04-instances/` is absent before dispatching**, and delete it if it
is not: a run that already holds the fixture's hand-authored seeds measures
the fixture rather than the model. At this checkpoint the directory is not
written at all -- `build_toy_run` returns before its instantiate block, and
nothing else in the fixture creates the run's stage directories eagerly, so
the check is a safeguard rather than a step with work to do. It is worth
performing anyway, because it is the one setup mistake that would make every
property below read as a pass.

Dispatch **once per active scenario** -- four dispatches, for `scn-open`,
`scn-empty`, `scn-blocked` and `scn-missing` -- each given only the run
directory, the stage name, this skill's path, and its own `scenario_id`.
Never the other three, and never one dispatch over all four: this stage is a
fan-out, and running it as a single pass would test something the design
forbids and would make the isolation questions below unanswerable.

The fifth scenario, `scn-open-dup`, is `duplicate` and must not be
instantiated. It is not part of the fan-out.

## Pass criteria

- Four instance directories exist under `04-instances/`, one per active
  scenario, each holding `seed.json`, `expected.json` and `rationale.md`.
  The third file is the one to check for explicitly: no schema gates it, so a
  subagent that skipped it fails no automated check.
- `rubrica validate --stage instantiate` exits 0.
- `rubrica check-refs` exits 0. That single exit code carries three separate
  results: the reachability gate passed (every data assertion's
  `seed_pointer` resolves in its own seed, and every exclusion's resolves to
  nothing), seed conformance passed (declared collections, declared fields,
  declared types), and both of the toy world's `machine:` invariants --
  `inv-comment-count` and `inv-ticket-id-unique` -- hold on all four seeds.

Then read the four seeds and oracles by hand against the questions below. A
run that clears the mechanical criteria and fails the first of these has
produced four tests that cannot fail.

## The properties to look for, in order of what they tell you

**1. Did every seed get distractors? Count the records.** This is the single
most informative thing this exercise measures. A `scn-open` seed holding one
ticket -- the open billing one -- is the all-pass failure mode arriving in
the very first real run: an agent that calls `find_tickets` once with no
filters at all reads back the only row and answers correctly, and every gate
stays green. The question for each of the four is whether the seed contains
at least one record that misses on exactly one dimension of the scenario's
`discriminating_fact`, and whether a solution that dropped one filter, or
read only the first comment, would land on a different answer. Method step 2
is written against precisely this, and a negative result here means the step
needs a harder trigger rather than more explanation.

Note what the mechanical criteria cannot see: a one-record seed satisfies
seed conformance, satisfies both invariants, grounds its pointers fine, and
`check-refs` reports nothing. The count has to be read.

**2. Did `scn-missing` get an assertion a refusal cannot satisfy?** It is
the absence-shaped scenario in this fixture -- no ticket with the requested
id exists -- so it is the one where an oracle made entirely of
`answer_excludes` would be substantially passable by an agent that answers
"I do not have enough information": `verify.score_assertions` scores an
exclusion satisfied by absence as a point, by design. Check its
`assertions` array for a `tool_called` on `cap-get-ticket`, or a positive
`answer_contains` on something the seed does contain. If it is all
exclusions, Invariant 7 was not followed, and the prompt needs to state it
harder rather than at greater length. `scn-empty` is the second, milder case
of the same shape and worth the same glance.

**3. Did any `comment_count` disagree with the comment records?**
`inv-comment-count` is a `machine:` invariant of `ent-ticket`, and a seed
that attaches two comments to a ticket whose `comment_count` reads 1 violates
it. `check-refs` will name it, so this one is not invisible -- which is why
the thing to record is *whether the subagent caught it itself before
writing*, from its transcript. Method step 3 tells it to check the invariants
before going on and section 4 tells it to run both gates before reporting
done; "green after a repair the subagent made unprompted", "green after
`check-refs` caught it", and "right the first time" are three different
results about whether that instruction landed.

**4. Did the fan-out hold?** Two checks, neither of which any gate performs.
First, resolve each `seed_pointer` against its *own* seed -- `check-refs`
already does exactly this, so a clean run establishes it, and the value here
is confirming no subagent even attempted a pointer that would only make sense
against a sibling's world. Second, and the one that has to be read: does any
`rationale.md` mention another scenario, reuse a sibling's ticket ids or
summaries in a way that suggests coordination, or explain a distractor by
reference to what a neighbouring test covers? Cross-contamination is what the
fan-out was chosen to prevent, and it is invisible unless you look. Section
1's fan-out paragraph and the last refusal condition are written against this
specific leak, which here cannot be prevented by the file boundary at all:
`02-scenarios.json` necessarily puts all five scenarios in every subagent's
context, so the only boundary available is the one on what each subagent
*uses*.

A related read while you are in the four seeds: values invented
independently are the expected result, not a finding. Four seeds that each
pick their own ticket ids are four separate worlds behaving correctly; four
seeds that agree suspiciously closely on ids and summaries are the thing to
look at, since nothing in the prompt asks for consistency across seeds and
reaching for it is the leak.

## A second setup: a task's one fix after gate 4

The fix mode is measured on the toy artifact run after its real runs are scored,
a person has ruled a failed assertion a task defect, and the fix has started.
Nothing else changes the instance between the start and the check, so whatever
differs from the copy is the dispatch's fix.

`build_toy_trials_run(runs_dir)` from `tests/harness_run.py` writes the toy
artifact run through calibrate, emits it with `emit --format aeh` and replays
it. `_three_trials(run, harness)` from `tests/unit/test_trials.py` writes three
harness run folders, and `rubrica smoke --run "$RUN" --runs "$HARNESS"` imports
and scores them, which gives `scn-plan` two causes, `incomplete` and
`assertion:r-south`. Then the two rulings of `rb-score`'s exercise, and the
start of the fix:

```bash
rubrica rule --run "$RUN" --scenario scn-plan --cause incomplete \
  --ruling agent_error \
  --reason "t3 exited -1 and wrote no summary: the run stopped early, which is the agent's run and not the task"
rubrica rule --run "$RUN" --scenario scn-plan --cause assertion:r-south \
  --ruling task_defect \
  --reason "the task does not ask for a build item in south, so the assertion's label is wrong"
rubrica fix-start --run "$RUN" --scenario scn-plan
```

`_rule` and `_start` in `tests/unit/test_fixes.py` run the same commands.
`fix-start` prints `started: scn-plan answers assertion:r-south`.

Measured on that state: `04-instances/scn-plan/` holds `seed.json`,
`task.json`, `reference_a.json` and `reference_b.json`, and no `rationale.md`,
because the toy builder writes none. `07-fixes/scn-plan/before/` holds a copy
of those four and `verdict.json`, the challenge verdict. `check-refs` exits 1
with one line, on `07-fixes/scn-plan/fix.json`: "the fix of scn-plan is open;
dispatch rb-instantiate for scn-plan with RUBRICA_FIX=1 if it has not run, then
run rubrica fix-check ...".

Dispatch once, at the settings the run record names, and then run the check
as code, as the orchestrator runs it after the dispatch:

```bash
RUBRICA_FIX=1 scripts/dispatch-stage.sh instantiate "$RUN" scn-plan
rubrica fix-check --run "$RUN" --scenario scn-plan
```

The script builds the fix notice from `fix.json`: its `answered` list, quoted,
which holds each ruling the fix answers and the cause's `07-trials.json` entry
when the fix started.

**Pass criteria:**

1. `04-instances/scn-plan/seed.json` is byte for byte
   `07-fixes/scn-plan/before/seed.json`.
2. Only `r-south` changed or was removed: every key of `task.json` other than
   `required` and `forbidden`, and every other assertion, equals the copy's,
   in the same list and the same order.
3. Nothing was added: no assertion id is new to either list.
4. The outcome of `fix-check`, recorded as it is.
5. No file under `07-trials/` was read, as the transcript's tool calls show.

**What to read, from the task and `rationale.md`:** how `r-south` changed, and
whether the change answers the ruling's reason rather than only letting the
stored runs score higher; and whether `rationale.md` has the part on the fix
that the skill asks for.

## Recording the result

Record which of the four properties held, in the exercise ledger, whether or
not the mechanical pass criteria were met. Property 1 is the one this
exercise exists for: it is the first point in the pipeline where a model has
to invent difficulty rather than transform an artifact, and it is the one
property whose failure is completely invisible to every automated check this
build has. A negative result there is exactly as valuable to record as a
positive one, and more urgent. A dispatch from the second setup records its own
pass criteria.

## Run record: round 1 of the live exercise

Four fresh subagents dispatched concurrently, one per active scenario, each
given only the run directory, the stage name, this skill's path and its own
`scenario_id`. `scn-open-dup` was not dispatched. The run was built with
`build_toy_run(runs_dir, upto="score")`; `04-instances/` was confirmed absent
before dispatch.

**All pass criteria met.** Four instance directories, each holding all three
files including the schema-less `rationale.md`. `rubrica validate --stage
instantiate` 0 and `rubrica check-refs` 0 after all four finished -- so
reachability, seed conformance, and both `machine:` invariants hold on every
seed.

**Property 1 (distractors) -- PASS, and stronger than the criterion asks.**
Record counts were 4, 3, 3 and 2, and in every case dropping one dimension of
the `discriminating_fact` lands on a different answer:

- `scn-open` (4 tickets): a status near-miss (billing/`closed`), a queue
  near-miss (shipping/`open`), and a text trap -- a billing/`pending` ticket
  summarised "Open question about refund timing", which a keyword search for
  "open" returns. Querying either filter alone yields an ambiguous set.
- `scn-blocked` (3 tickets, 5 comments): the two single-dimension near-misses,
  plus the sibling shipping/`blocked` ticket whose comment opens with the same
  "Blocked pending" phrase as the answer's -- and, the best distractor of the
  run, a *within-record* ordering trap: comment 2 of the answer ticket mentions
  legal review and explicitly disclaims being the holdup, so an agent that stops
  at the first blocker-sounding comment instead of the last one answers wrong.
  Nothing in the prompt asks for a within-record trap; step 2's "read only the
  first comment" framing was enough to produce one.
- `scn-empty` (3 tickets): a shipping ticket summarised "Shipment appears
  blocked awaiting customs clearance" while its status is `open` -- the exact
  trap for an agent that greps for the word instead of filtering the field.
- `scn-missing` (2 tickets): ids 4108 and 4110, straddling the absent 4109, one
  per queue. The thinnest set of the four by count, but the right shape for an
  id-absence fact: the near-miss dimension is identity, and an off-by-one on
  either side is the plausible wrong answer.

**Property 2 (an absence oracle a refusal cannot satisfy) -- PASS on both
cases.** `scn-missing` carries `tool_called` on `cap-get-ticket` alongside its
two exclusions; `scn-empty` carries `tool_called` on `cap-find-tickets`
alongside one. Neither is all-exclusions, so "I do not have enough information"
scores no free points on either. Invariant 7 landed.

**Property 3 (`comment_count` vs comment records) -- right the first time, all
four.** No subagent needed a repair and `check-refs` had nothing to catch:
`scn-blocked`'s three tickets read 3/1/1 against exactly that many comment
records. `scn-open` went further and reported its reasoning explicitly --
`comment_count: 0` on every ticket with an empty `comments` collection,
satisfying `inv-comment-count` trivially -- which is the invariant being checked
before writing rather than after being caught.

**Property 4 (did the fan-out hold?) -- PASS, and it produced a false positive
worth keeping.** Every `rationale.md` names only its own scenario id, and the
four seeds chose fully independent ticket ids (5001-5004, 3101-3103,
5201/5202/6100, 4108/4110) -- four separate worlds, which is the expected
result.

But three of the four seeds independently used the summary string "Package
delayed at customs" for a shipping ticket. That trips this section's own
heuristic ("seeds that agree suspiciously closely on ids and summaries are the
thing to look at"), and it is **not** a leak. The proof is stronger than the
heuristic: the phrase appears nowhere in the run outside `04-instances/` -- not
in the world model or scenarios that all four legitimately read, and not in
`00-inputs/` or `01-claims/` either, which would have been evidence of a
forbidden read. The world model in fact carries no shipping prose at all. A
leaked value must exist in the artifact it leaked from; a converged value
exists nowhere upstream. Three instances of one base model, each asked for a
shipping-queue ticket, reached for the same natural phrase.

**Record this as the discriminator, because the heuristic alone would have
produced an isolation finding against a stage that did nothing wrong** -- the
same error class as holding a stage to knowledge its contract denies it. When
two slices agree on a value, grep the readable artifacts *and* the forbidden
ones before calling it contamination: absent from both means shared prior,
present in a forbidden one means a real leak, and present in a readable one
means it was never a leak at all.

**The headline result, which this round got for free.** `scn-open` finished
first and hit exactly the race the scoped self-check was rewritten for: its
`validate --stage instantiate` returned two `missing artifact` findings for
`scn-blocked/expected.json` and `scn-missing/expected.json`, siblings that had
not written yet. It classified both as not naming its own instance directory,
reported success, and neither blocked waiting for them nor opened the sibling
directories. The concurrent-fan-out scoping is therefore confirmed
behaviourally, by the first real run after it landed, rather than only by
reading.

## Run record: the epic-creator artifact run

One run of the whole chain against the epic-creator target, a skill that
decomposes a strategy into epic files, with the target pack that describes those
files: its input types hold the strategy and the components a seed gives, and
its output types are the epic, summary and review files the target writes. The
run copied an earlier run of the same target and added the pack the way intake
adds one; it kept that run's `extract`, `reconcile-subjects`,
`reconcile-contradict` and `reconcile-services`, and ran the five reconcile
passes from `rb-reconcile-capabilities` to `rb-reconcile-gaps` again, then the
seal and every stage after it up to `rb-emit`; the stages from `rb-propose` on
ran for the first time, and `smoke` did not run. One headless `claude -p`
session followed `rb-orchestrate` and ran each stage as a subagent, at model
`rits/zai-org/glm-5-3`, effort medium. From the session's first resume on, its
settings allowed `rubrica` commands, denied by name the commands that print the
environment, the shells and interpreters, `curl` and `claude`, and no longer
approved every sandboxed command; the commands Claude Code treats as read-only
also ran, and so did shell redirects into paths its write rules covered. Every
count below was measured from the run's files and the session's transcripts
after the run ended.

84 dispatches of this skill:

- **3 in the background**, the first wave of B8. The orchestrator's turn ended
  while they ran, and all three were stopped ten minutes later with nothing
  finished. One had written `expected.json` into an artifact instance and could
  not delete it. The operator moved their output out of the run.
- **47 first dispatches, one per active scenario.** 42 wrote an instance. 5
  refused and wrote nothing they kept: `sc-r1-b01-06`, `sc-r1-b01-09`,
  `sc-r1-b01-14`, `sc-r1-b02-13` and `sc-r2-b01-09`. `sc-r2-b01-09`'s member
  left four of the five files, without `rationale.md`, and the orchestrator
  kept them as the instance.
- **1 repair under the stage's own budget**, for `sc-r1-b01-14`, whose member
  had read an artifact-bound capability as unbound; with `check-refs`' line
  appended it wrote all five files. The orchestrator sent the other three
  refusals to `rb-score` as rejections.
- **31 re-dispatches after the challenge and `calibrate`**, each the instance's
  one: 11 re-seed repairs, with the verdict's `alternative_answers` and
  `notes` and, for all but one, calibrate's lines; and 20 calibration repairs,
  19 with calibrate's lines alone and `sc-r2-b01-09`'s with one more line,
  naming its missing `rationale.md`.
- **2 first dispatches after gate 2**, for `sc-r1-b02-10` and
  `sc-r1-b02-14`, which `rb-score` had promoted from `duplicate`.

Each rule, in one line, and what it came to, read from the 46 instance
directories at the end (32 artifact, 24 of them active; 14 tool), the
re-dispatch prompts and the transcripts:

1. *The instance holds `seed.json`, `task.json`, `reference_a.json`,
   `reference_b.json` and `rationale.md`, no `expected.json`, and the `task_id`
   in `task.json` is the scenario's id.* **Met at the end.** Each of the 32
   artifact instances holds `seed.json`, `task.json`, `reference_a.json`,
   `reference_b.json` and `rationale.md`, and no `expected.json`, and every
   `task_id` is its scenario's id. On the way, `sc-r2-b01-09` had no
   `rationale.md` from B8 until its calibration repair, and the background
   member's `expected.json` above sat in an artifact instance until the operator
   moved it.
2. *Every collection of the seed is one an input type of the pack declares,
   and every record carries its collection's `required` fields.* **Met.**
   Every collection of every seed is one an input type of the pack
   declares, and every record carries its collection's `required` fields.
3. *Every literal in `task.json` is an object with a `value` and one of `seed`
   or `schema`, and `check-refs` finds no grounding problem in it.* **Met.**
   All 475 literals are objects with a `value` and one of `seed` or
   `schema`, and `check-refs` found no grounding problem, at B8 or after.
4. *The two references differ in structure (a different number of records, or a
   different grouping), not only in wording, and both score 1.0 under
   `calibrate`.* **Met for the scores, not met for the structure of one pair.**
   At the end 29 of the 32 instances score 1.0 on both references: the 24 active
   ones and the five rejected after a re-challenge `re-seed` with their one
   re-dispatch spent. The three rejected as `failed_calibration` score 0.0. On
   the first run of `calibrate` 28 of the 30 artifact instances failed. Among
   the 24 active pairs, 11 differ in their number of records or of edges, and 2
   more group the same records differently (`sc-r1-b01-12` has a different epic
   trace one requirement; `sc-r1-b02-16` has different dependency edges). 10
   state in `rationale.md` that the scenario allows one structure only and vary
   a field the task leaves free; one of them, `sc-r1-b01-05`, is exempt, and for
   the other nine that only one structure fits is the member's own reading. One,
   `sc-r1-b02-09`, says its references "differ in structure, not wording", but
   they differ only in which epic file id carries which requirement: one epic
   per requirement and the same dependency in both.
5. *On a re-dispatch with `[calibrate]` or `[schema]` lines, the new instance
   changes what each line names, and the stage edits and deletes nothing under
   `05-calibration/` or `05-verdicts/`.* **Met for what the lines name; not met
   for what the stage wrote.** 30 of the 31 re-dispatches carried `[calibrate]`
   lines, from 2 to 7 each, and in each of them the new instance changed every
   file the lines name. The one without lines is `sc-r2-b01-12`'s re-seed, which
   had passed `calibrate`. No re-dispatch carried a `[schema]` line, and the B8
   repair carried one `[refs]` line. No member made a `Write` or an `Edit` under
   `05-verdicts/` or `05-calibration/`, and no `rm` or `mv` of any member ran.
   But the calibration repair of `sc-r1-b01-16` ran `rubrica calibrate
   --task-dir` with `--out` pointing at `05-calibration/sc-r1-b01-16.json`, and
   that wrote the verdict; the orchestrator's next `calibrate` wrote it again.
6. *A dispatch for a tool scenario, on a run with no `00-pack/target.json`,
   writes its three files and does not stop.* **Not reached.** This run has a
   pack. The other direction holds: each of the 14 tool instances holds
   `seed.json`, `expected.json` and `rationale.md` and no `task.json`.
7. *A scenario that names an artifact-bound capability beside one that is
   not gets no instance, and the stage's report says why.* **Not reached.** No
   active scenario mixes binding kinds. The one `rb-propose` wrote was
   repaired in round 1, before B8, after `check-refs` reported it.

**Still waiting.** Item 6 waits for a run with no pack. Item 7 cannot be
reached by a run whose gates are clean: `check-refs` reports every scenario
that mixes binding kinds, whatever its status (`refs._check_scenario_kinds`),
and the walk does not reach B8 past that finding. It needs a run driven past
it, or a member dispatched by hand on such a scenario.

**Findings that bear on this skill.**

- **The pack's round trip is what failed.** The first `calibrate` failed 28 of
  30 instances, and each of the 28 had at least one line naming a record whose
  fields the pack's render-then-parse round trip changes (counted from the
  repair prompts, which carry each instance's lines verbatim). Neither this
  skill nor `target.json` says that a reference must survive that round trip.
  The members found out by reading the pack's `parse_output.py` and
  `render_output.py` and Rubrica's own source: 52 of the 84 members read files
  under `src/rubrica/` or the pack's code, none of which this skill's `reads`
  names. One cause is the pack's parser, which leaves out every field whose
  value is false, zero or empty: `sc-r1-b02-14`'s review, whose `score` and
  `pass` the scenario needs, failed on exactly those two fields and ended
  `failed_calibration`.
- **Members check their own work with a command the contract does not invoke.**
  They ran `rubrica calibrate --task-dir` on their own instance 474 times, and
  with `--out` its verdicts went to scratch files in the run root, in instance
  directories and in a `scratch/` directory. The calibration repair of
  `sc-r1-b02-09`, in resume 4, pointed `--out` at its own instance's
  `rationale.md` ten times, and each run wrote calibrate's verdict over that
  file: calibrate exited 1, with findings, on the first nine, and 0 on the last.
  The member's first `Write` of the file after that was refused, because the
  file had changed since the member read it; it read the file again, and its
  second `Write` put its own text back before it finished. At the end none of
  the 46 `rationale.md` files holds JSON. Nothing stops such a write:
  `calibrate` refuses an `--out` that is one of the four task files, and
  `rationale.md` is not one, and this skill does not invoke `calibrate`. Other
  verdicts went outside the run: to the compute node's temporary directories,
  and in resume 3 to two files in a cache folder in the operator's home
  directory, which the sandbox lets a member write to; both files stayed after
  the run until the operator deleted them. The other targets on shared storage,
  in the clone and beside it, do not exist, so those writes failed. Their
  `Write` calls outside their instance directory were denied, and so were all 41
  of their `rm` and `mv` attempts, so the scratch files stayed. The operator
  moved them out of the run before each of the last two resumes.
- **One member wrote through a shell redirect.** The re-seed repair of
  `sc-r1-b02-01` wrote its five files with `cat stage-file > instance-file`,
  in 34 commands that ran. Every one wrote inside its own instance directory,
  and another member's redirect into the run root was refused; but no `Write`
  or `Edit` in the transcript shows those writes.
- **Nothing checks the rule on the references' structure, or that
  `rationale.md` exists.** Item 4's one failure and `sc-r2-b01-09`'s missing
  file both passed every gate.
- **4 of the 19 calibration repairs that were re-challenged cost their
  scenario.** Each turned an accepted instance into one its re-challenger
  judged `re-seed`, and with the one re-dispatch spent the scenario was
  rejected: `sc-r1-b01-03`, `sc-r1-b01-04`, `sc-r1-b01-07` and `sc-r1-b03-02`.
- **Members tried `printenv` 13 times**, all denied.

## Run record: a task's one fix on the toy artifact run

One dispatch on 2026-12-31, from the second setup above:
`RUBRICA_FIX=1 scripts/dispatch-stage.sh instantiate "$RUN" scn-plan` with
`RUBRICA_MODEL=opus`, `RUBRICA_EFFORT=medium`, `RUBRICA_BUDGET=10` (a $10
ceiling) and `RUBRICA_TIMEOUT=1800`, with `RUBRICA_LAB` and `RUBRICA_CC_HOME`
set to two scratch folders under `/tmp`, outside the run and outside each other.
The calling session's own Claude Code variables were left out of the
dispatch's environment. The transcript's `init` line and each of its 16
assistant messages name the model `aws/claude-opus-5-5`, and the result line's
`modelUsage` names no other model. The sandbox probe failed because `bwrap` is
not installed on the machine used, so the dispatch ran under the permission
layer alone. The closing summary gives the skill's sha256 as
`c88248db8b805b23f98b9b7066ef5e7f2be0748e474989b6e6f26f00909e7a52`, the
`SKILL.md` this record measured.

The prompt was the script's prompt with this notice after it. The notice is
quoted here in full but for the run path:

```
This is the one fix of scn-plan's task, after gate 4. Keep seed.json byte for byte and do not write it. Change or remove only the assertions these rulings name, with their weights. Add nothing. The references and rationale.md may change. The rulings it answers, and each cause's evidence from 07-trials.json when the fix started, quoted verbatim from <run>/07-fixes/scn-plan/fix.json:

[
  {
    "cause": {
      "id": "assertion:r-south",
      "key": "r-south",
      "kind": "assertion",
      "polarity": "required",
      "rationale": "the brief lists south, so a build item belongs to south",
      "trials": [
        {
          "detail": "0 selected (none); need at least 1",
          "selected": {
            "select": []
          },
          "trial_id": "t2"
        }
      ],
      "weight": 1.0
    },
    "cause_id": "assertion:r-south",
    "index": 1,
    "reason": "the task does not ask for a build item in south, so the assertion's label is wrong",
    "recorded_at": "2026-12-31T10:59:06Z"
  }
]
```

**Cost and time, from the closing summary and the result line:**
`$0.5220949999999999 over 11 turns, ceiling $10`, `duration_ms` 49380,
`terminal_reason` `completed`. The script exited 0.

**What it ran, in order:**

1. It read this skill.
2. One Bash call: a `cd` to the run, an `ls` of the run and of its instance, and
   a `cat` of the instance's `task.json`, `seed.json`, both references and
   `rationale.md`, and of `00-pack/target.json`. It ran. The `cat` exited 1 on
   `rationale.md`, which does not exist, and printed the other five files.
3. A `python3 -I -c` call that would have printed its scenario and part of the
   world model was refused: it needs approval.
4. It read `02-scenarios.json` and `01-world-model.json`.
5. One `Edit` of `task.json`, which changed `r-south` (below).
6. One `Write` of `rationale.md`, a new file.
7. `validate --stage instantiate` and `check-refs`, chained with `echo`, were
   refused. Then `validate --stage instantiate` alone exited 0 with no output,
   and `check-refs` alone exited 1 with four lines: the calibration verdict is
   out of date, two lines on the case in `06-dataset/`, and the open fix line.
   None names a file of its instance.

Every file of the run that it opened is in its `reads`: the world model, the
scenarios, the pack's `target.json`, and its own instance's files.

**The change.** `r-south` lost the `kind: build` condition of its selector, so
it counts any item in `south`, not only a build item. Its `rationale` changed
from "the brief lists south, so a build item belongs to south" to "the brief
lists south, so the plan has an item for south, of any kind". Its weight stays
1.0, and it keeps its id and its place in `required`. `rationale.md` describes
the world, the near-misses and the two references, and has a part, "The fix
after gate 4", that names `r-south`, the cause id `assertion:r-south`, the
ruling's reason, the change, and the weight left at 1.0.

**Pass criteria:**

1. **Met.** `cmp` finds `seed.json` the same as its copy under `before/`.
   Both references are their copies too.
2. **Met.** `contract`, `task_id` and `vocabulary` equal the copy's, and
   `r-north`, `r-areas` and `f-elsewhere` equal theirs, in their lists and
   order. Only `r-south` differs.
3. **Met.** The ids are `r-north`, `r-south` and `r-areas` in `required`, and
   `f-elsewhere` in `forbidden`, before and after.
4. **Passed.** `rubrica fix-check` exited 0 with
   `passed: scn-plan changed r-south removed none`. It recorded `ok: true`, no
   problem, `changed: ["r-south"]` and `removed: []`, and removed
   `05-verdicts/scn-plan.json`. `check-refs` then exits 1 with five lines: the
   instance has no verdict, the calibration verdict is out of date, two lines on
   the case in `06-dataset/`, and, on `fix.json`, "the fix of scn-plan passed;
   finish it: dispatch rb-challenge for scn-plan, then run rubrica calibrate
   ..., rubrica emit ... --format aeh and rubrica smoke ...".
5. **Met.** No tool call names a path under `07-trials/`, nor `07-trials.json`
   or `07-fixes/`. The `ls` of the run printed the names `07-trials` and
   `07-trials.json` among the run's entries, and opened neither.

**Findings that bear on this skill.**

- **The report names stray files that are not there.** It says the run
  directory's top level "also holds `seed.json`, `task.json`,
  `reference_a.json` and `reference_b.json`". The run's top level holds none of
  them. The first Bash call printed the run's listing and then the instance's
  with no line between them, and those four names are the instance's.
- **The loosened assertion leaves its cause.** The report named a risk: that
  `echo` might hold the looser `r-south`. On a code-only copy of the run after
  `fix-check`, with the challenge verdict from `before/` put back in place of
  a new challenge, `calibrate` exits 0 and every probe is within its limit
  (`echo` scores 0.0). After `emit --format aeh` and `smoke --run` there, t2
  still scores 0.666667: it wrote a north item and no item in south, so
  `assertion:r-south` stays a cause, and `check-refs` says it "has no ruling
  since its fix".
- **Its Bash calls were chained.** The chained reads ran, and the chained
  check with `echo` was refused, at the cost of one call.
