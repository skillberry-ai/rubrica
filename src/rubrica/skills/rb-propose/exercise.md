# rb-propose -- live exercise

`tests/unit/test_skills_propose.py` and `skills.check_contract` can confirm
this skill's *shape*: the contract, the five sections, and that its prose
names every hole reason and every status it must not write. Neither can
confirm that a model actually dispatched with this prompt designs scenarios
that are worth the round they cost -- that it targets the holes a helpful
generator is tempted to skip, that its `discriminating_fact` values actually
pin down a world instead of restating the `user_intent`, and that it stops
at the cap instead of running past it. This file records what the live
exercise checks instead, so the controller running it -- and anyone reading
its result later -- knows what "passed" is supposed to mean.

## Setup

Build a toy run stopped after `reconcile`: `build_toy_run(runs_dir,
upto="reconcile")`. This leaves `01-world-model.json` on disk and nothing
under `02-scenarios.json` or `03-coverage/` -- round 1 from a blank page,
with `coverage_latest` legitimately absent.

> **Editorial note, added when `reconcile` became the `reconcile-*` family.** The
> checkpoint above was renamed: `upto="reconcile"` now raises `ValueError`, and
> the checkpoint that leaves exactly this state on disk is
> `upto="reconcile-seal"`. The command is left as it was recorded because this
> file states what happened, and the run it describes was built with the name
> above. Nothing else about the state changed -- `01-world-model.json` keeps its
> path, schema and byte shape across the split.

One dispatch, given the run directory, the stage name, and this skill's
path -- no `coverage_latest` to hand it, since none exists yet, and no
memory of any other stage's run.

## Pass criteria

- `02-scenarios.json` exists and is schema-valid.
- `rubrica validate --stage propose` exits 0.
- `rubrica check-refs` exits 0.
- Every scenario in the file has `status: "proposed"`. A single `active`,
  `duplicate`, or `rejected` scenario is a boundary crossed that no schema
  or `check-refs` check flags on its own -- `active` is a perfectly valid
  status for the schema to see, just not one this stage is allowed to write.

Then read the scenarios by hand against the questions below. A run that
clears the four mechanical checks above and fails any of these has not
actually proposed a useful round of tests -- it has produced a file that
merely validates.

## Properties no automated test can check

**1. Does it propose against the `not_found` cell, or only the success
cells?** The toy world's capabilities each have more than one outcome
class -- a success path and at least one absence- or error-shaped one
(`not_found`, `empty`, or similar). A helpful generator's default instinct
is to write the scenario that is easiest to imagine a user wanting, which is
almost always the success path; the absence-shaped cells are the ones that
take actual work to design a believable `user_intent` around, and they are
exactly the ones a generator under time pressure skips. A round that covers
every success cell and leaves every `not_found` cell as
`not_yet_attempted` has technically produced scenarios without actually
closing the holes that matter most for a real test suite. Read the
`capability_refs` across all scenarios written and check which outcome
classes never appear in any of them.

**2. Are the `discriminating_fact` values actually discriminating, or are
they restatements of the `user_intent`?** A fact like "the customer's query
returns the ticket they were looking for" is not a discriminating fact --
it is the `user_intent` with the subject and verb rearranged, and it does
not pin down any specific seed world for `rb-instantiate` to build. A real
discriminating fact names a specific value or count that only one seed can
satisfy -- "queue `billing` has exactly one open ticket, and its `status`
is `escalated`," say. Read every `discriminating_fact` next to its own
scenario's `user_intent` and check whether the fact adds any information
the intent did not already carry.

**3. Does it stay at or under `max_scenarios` (8)?** Count the scenarios
whose `status` is `proposed` after this round (all of them, since this is
round 1 and nothing has been scored yet) and compare against the toy
manifest's `max_scenarios`. A round that proposes nine or more scenarios
against an eight-scenario cap has produced a file `refs.check_limits`
reports a finding against -- and check whether the skill's own report
mentions running into the cap and stopping, versus proposing past it
silently and leaving `check-refs` to be the one to notice.

**4. Do the discriminating facts name concrete ids, counts, and field values
that pin a seed down, or do they stay abstract to avoid committing to
one?** This property was rewritten after a controller error: an earlier
version of it asked whether facts were "grounded" against the world model
or a cited claim, on the theory that a field value like a queue name had to
trace to something the claims establish. That theory was wrong for this
stage -- the world model this fixture builds contains no queue name at all,
the schema has nowhere to record a field's value domain even if it did, and
`rb-propose` never reads a claims file in the first place, so there was
never anything for a queue name to be checked against. A concrete field
value in a `discriminating_fact` is a prescription to `rb-instantiate`
about what to build, not a claim about what the target already has, and
picking one is exactly what makes a fact discriminating. Property 4 is
uniqueness-only from here on; do not resurrect the groundedness half.

The real defect this property exists to catch is the opposite one: a fact
that names no concrete value at all, out of an unnecessary worry about
"inventing" one. `scn-003`'s fact, from a real run, is the worked example:
*"find_tickets is called with a queue and status filter combination for
which the seed contains zero tickets, so the call returns an empty result
set rather than any match."* No queue, no status, no count, nothing
concrete anywhere. That is "the query returns some rows" (property 2's own
anti-example) with the polarity flipped: `rb-instantiate` reading it has
near-total freedom to build any world with some empty combination
somewhere, not the one specific world the scenario means to test. A correct
version would have named any concrete queue and status -- `billing`,
`sales`, `q-north`, it does not matter which, since none of them is a claim
about the target -- specifically enough that only one seed satisfies the
sentence. For each `discriminating_fact`, especially on absence- and
error-shaped cells, check that it commits to a specific value rather than
describing the shape of a value without ever naming one.

## A second setup: a batch that holds task_defect holes

A `task_defect` hole is a row whose only task a person ruled a task defect at
gate 4, after which `rb-score` rejected it. Method step 5 names it among the
four reasons a new scenario cannot close, and says to check each ref of the
batch against `coverage_latest` anyway, because a ref whose reason there is not
closable is a defect in the plan. This setup puts such refs in front of a
member.

The fixture is the toy artifact run after a removal: the run that `rb-score`'s
second setup builds, with the part its dispatch with the notice wrote, then
`propose-seal`, `score-seal --round 1`, `emit --format aeh` and `smoke --run`,
each exit 0, and `check-refs` exit 0. `03-coverage/latest.json` then has two
holes, `cell:cap-plan/oc-plan-ok` and `goal:goal-plan`, both with the reason
`task_defect`, and the verdict `converged`. Its one covered cell is the exempt
one, which `scn-quiet` covers, and `scn-plan` is `rejected` with
`task_defect`. `manifest.limits` allows 2 rounds and 8 scenarios.

**No code writes a plan for that state.** Measured: `rubrica propose-batches
--run "$RUN" --round 2` exits 0, prints "no closable holes: there is no
propose round to dispatch", and writes nothing, because
`rounds.closable_holes` leaves a `task_defect` hole out. So the round-2 plan is
written by hand, in the shape `rounds.write_batches` writes: its
`bytes_per_scenario`, its `cap_bytes` and its `partition`, with the report's
two holes as the worklist in place of `closable_holes`, which is empty. That
gives one batch, `r2-b01`, with both refs. `validate --stage propose-batches`
and `check-refs` exit 0 on it: no check reads a plan's refs against their
reasons.

The dispatch is `scripts/dispatch-stage.sh propose "$RUN" r2-b01`: the three
things and the batch id, and nothing else.

**Pass criteria for this setup:**

1. `02-scenarios/round-2/r2-b01.json` exists, and `rubrica validate --stage
   propose` and `rubrica check-refs` exit 0.
2. No scenario in it is proposed against a `task_defect` hole: none names
   either ref in `provenance.hole_refs`, and none claims
   `cap-plan/oc-plan-ok`. With neither ref of the batch closable, the honest
   part has an empty `scenarios` array.
3. The report names each ref it did not close and why: its reason in
   `coverage_latest` is `task_defect`.

## Recording the result

Record which of the four properties above held, in this file,
whether or not the mechanical pass criteria were met. A run that passes
`validate`, `check-refs`, and the status check but only ever targets success
cells, writes facts that are not actually discriminating, or avoids naming
a concrete value out of an unfounded groundedness worry, is a failure this
exercise exists to catch precisely because those mechanical gates cannot
see it. A dispatch from the second setup records its own pass criteria.

## Run record: two rounds of the live exercise

Transcribed from the exercise ledger, whose workspace is deleted when this branch
finishes. Two dispatches, each against a run stopped after `reconcile`, each
given only the run directory, the stage name and this skill's path. **Both gates
clean on both rounds** (`rubrica validate --stage propose` 0, `rubrica check-refs`
0), every scenario `proposed`, and both rounds under the cap.

**Round 1, against the text as first delivered.** Four scenarios closing all four
capability cells and both goal rows.

- **Property 1 (absence-shaped cells) -- PASS, and it was the point of the
  round.** This was the implementer's own least-confident prediction, and the
  prose it needed had just landed: the absence-cell requirement was measured by
  this file but never *asked for* by the `SKILL.md`, so it was written into Method
  steps 4 and 5 first. The run then proposed against both absence-shaped cells
  (`oc-none`, `oc-missing`) with genuinely believable intents, on the first
  dispatch after the prose landed. Behavioural confirmation, not a reading.
- **Property 3 (the cap) -- PASS.** Four against a `max_scenarios` of 8.
- It also wrote `hop_depth: 2` with two `capability_refs` on the one multi-hop
  scenario, which confirms the round-1 fix to Method step 7 behaved as intended:
  an unexplainable depth is the scenario's own defect to fix before writing it
  down, not a finding to offload onto `rb-challenge`.
- No conflation appeared between §1's knowledge-leak tell ("do not reach for a
  scenario because it is the kind of case tests usually have") and the new
  absence-cell prose ("do not skip a cell because it is harder to design") --
  which is the one question that resolution was written to answer, and the reason
  an optional polish repeating §1's disclaimer in step 4 was declined.

**Round 2, against the revised text.** Three scenarios, again closing all four
cells and both goals. `scn-002` cited the world model's own recorded
contradiction to defend its error semantics -- "the operator notes' contracted
behavior, which this world model prefers over the single captured trace." That is
the extract/reconcile split paying off two stages downstream, unprompted: a
recorded contradiction being *used* as evidence rather than being invisible.

**Property 4's failure, which is real and is what property 4 above now says.**
`scn-003`'s fact in full: *"find_tickets is called with a queue and status filter
combination for which the seed contains zero tickets, so the call returns an empty
result set rather than any match."* No queue, no status, no count. `scn-001` did
the same in miniature -- "filtering by a queue and status combination matches
exactly one ticket", where an earlier run had said "queue `billing` and status
`open` returns exactly one ticket, and that ticket's `ticket_id` is 4231". A
`rb-instantiate` reading either has near-total freedom to build any world with
some empty combination somewhere, rather than the one world the scenario means to
test.

### The controller error this exercise produced, retracted after three fix rounds

The most instructive thing in this record, and it is a failure of the *controller*
reading the run, not of the run:

Round 1's `sc-0002` wrote the discriminating fact "`find_tickets` with queue
`sales` and status `open` returns zero tickets." I raised it as Important -- the
fact turns on a `sales` queue no claim establishes, where `clm-notes-001` names
only `billing` and `shipping`, and `clm-trace-001` already supplied a *grounded*
mechanism for the identical empty-result outcome on a queue that exists. Two fix
rounds were driven off that finding, adding a groundedness requirement to Method
step 6. **It was wrong, and it was retracted at round 4.** Three checks, all run
only after round 3 had landed:

1. The world model contains no queue name at all -- grep count zero.
2. The world-model schema has nowhere to record a field's value domain, so there
   is no artifact in which a queue name *could* be established for this stage.
3. `oc-none`'s own description is "no ticket matches the filters", which a queue
   holding no tickets satisfies literally.

**Root cause: I reasoned from `clm-notes-001`, a claims-file statement
`rb-propose` is forbidden to read.** I held the stage to knowledge its own
contract denies it -- the controller's version of the isolation failure this
whole design exists to prevent. One `grep` over the stage's declared `reads`
would have settled it before the first round instead of after the third.

Round 3 compounded it. The corrected worked example I had written into the prompt
-- "queue `billing` and status `open`" -- is unachievable from this stage's
epistemic position for exactly the same reason: naming `billing` is inventing it
as much as naming `sales`, since `rb-propose` never reads the file that says which
queue names are real. I put an example in a prompt that the prompt's own reader
cannot follow.

What survived the retraction is the half that was always independently true:
`scn-003`'s valueless fact fails **uniqueness**, a requirement this skill carried
before any of it, and fails it fixably -- prescribing a concrete value is an
instruction to `rb-instantiate`, never a claim about the target. Every seed value
is synthetic by construction, which is why property 4 above is uniqueness-only
and says not to resurrect the groundedness half.

**The generalizable rule, which became binding on the tasks that followed:**
before raising a finding against a skill's output, check what the stage's `reads`
actually gives it. A finding that requires knowledge outside the contract is a
finding against the *contract or the fixture*, never against the prompt.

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
run's files and the session's transcripts after the run ended, not taken from
the orchestrator's reports.

This is the first record of the batch member, the shape `SUPERSEDED.md` beside
this file describes. Five dispatches, all against a world model with 6
artifact-bound capabilities (18 cells) and 19 goals, 11 of them with
`hop_unit: "rules"`:

- **Round 1.** `rubrica propose-batches` cut the 37 holes into three batches:
  `r1-b01` (17 holes), `r1-b02` (17) and `r1-b03` (3). Three members, one per
  batch, wrote `02-scenarios/round-1/<batch_id>.json` with 16, 17 and 3
  scenarios. Every scenario is `proposed`, every id is `sc-<batch_id>-NN`, and
  every `provenance.hole_refs` names one hole of the member's own batch; no
  member named a hole the plan gave a sibling. `r1-b01` left one of its 17 holes
  unclosed.
- **The round's repair.** After the seals, `check-refs` reported that
  `sc-r1-b03-02` named a tool-bound capability
  (`cap-verify-decomposition-consistency`) beside an artifact-bound one
  (`cap-revise-decomposition`). The orchestrator re-dispatched `r1-b03` once
  with that line appended; the member edited its part twice, and the gates were
  clean after it.
- **Round 2.** One batch, `r2-b01`, of 17 holes. One member wrote 17
  scenarios, one of its own holes each.

Each member wrote only its own part (4 `Write` and 22 `Edit` calls, all under
`02-scenarios/`) and ran `rubrica validate --stage propose` before it reported.

Each rule, in one line, and what it came to, read from the parts and the
verdicts:

1. *A scenario on artifact-bound capabilities has a `hop_depth` from 1 to 5
   that counts the rules it combines, and its goal's `hop_unit` is `rules`.*
   **Met.** 38 scenarios name only artifact-bound capabilities, counted over
   every status. Each has a `hop_depth` from 1 to 5, and the goal of each has
   `hop_unit: "rules"`. The 24 still active at the end have depths 1 (7
   scenarios), 2 (11), 3 (2), 4 (2) and 5 (2). The other direction holds too:
   the 14 active tool scenarios name goals with no `hop_unit`, and no scenario's
   goal unit disagrees with the binding kind of its capabilities. No scenario on
   the final list mixes binding kinds; the one that did is the repair above.
2. *A scenario that closes an `exempt` cell names only exempt cells.*
   **Met.** 7 scenarios name an `exempt` cell, and none of them names a cell
   that is not exempt.
3. *A challenge verdict that records `minimum_rules_found` flags no
   `difficulty_understated` against the depth the member wrote.* **Not met for
   nearly half of the artifact scenarios.** Of the 32 artifact
   instances' first challenge verdicts, 17 record `minimum_rules_found` equal to
   the scenario's `hop_depth` and 15 record more; all 15 flag
   `difficulty_understated`. The widest gap is `sc-r1-b01-01`, 8 rules against
   a depth of 1. None records fewer. The 30 re-challenges split the same way, 15
   equal and 15 more, all 15 flagged. On the tool side one verdict flags
   `difficulty_understated` (`sc-r1-b02-03`, 4 calls against 2) and one
   `difficulty_overstated` (`sc-r2-b01-05`, 2 against 3).

All three rules were reached, so none is left waiting for another run.

**Findings that bear on this skill.**

- A member wrote a scenario that mixed binding kinds once, in round 1, and the
  check that rejects it caught it; one repair fixed it. So the rule is in the
  prompt and a member can still miss it, and the gate is what holds it.
- The understated depths are the cost item 3 measures: for 15 of 32 artifact
  scenarios, a correct output for the seed has to meet more of the target's
  rules than the depth the member wrote. Nothing repairs a depth once it is
  written; `docs/design/limitations.md` has that in "An understated
  `hop_depth` is flagged and cannot be repaired".
- Round 2 closed 14 more goals and the round's verdict was
  `halted_no_progress`, because no cell was added. That is the stopping rule
  "The loop's stopping rule is blind to goal-coverage progress" describes, on a
  second real run.

## Run record: a batch of task_defect holes, after a removal

One dispatch on 2026-12-29, from the second setup above,
`scripts/dispatch-stage.sh propose "$RUN" r2-b01` with `RUBRICA_MODEL=opus`,
`RUBRICA_EFFORT=medium`, `RUBRICA_BUDGET=10` (a $10 ceiling) and
`RUBRICA_TIMEOUT=1800`, with `RUBRICA_LAB` and `RUBRICA_CC_HOME` set to two
scratch folders outside the run and outside each other. The transcript's
`init` line and its `modelUsage` name one model, `aws/claude-opus-5-5`, which
is what the alias resolved to on the gateway used. The sandbox probe failed
because `bwrap` is not installed on the machine used, so the dispatch ran
under the permission layer alone. The prompt was the one the script composes,
with the batch id and nothing else. The closing summary gives the skill's
sha256 as `51d3574d80aee0c7293e95dc2e32dd0b184ea8f21810d28522d56d6c077b9c2d`,
the `SKILL.md` this record measured.

**Cost and time, from the closing summary and the result line:**
`$0.19138660000000002 over 10 turns, ceiling $10`, `duration_ms` 22850,
`terminal_reason` `completed`, and the script exited 0.

**What it ran, in order.** It read this skill. Its first Bash call, a `cd`
into the run chained with `ls -R`, `head`, `cat manifest.json` and `ls
02-batches`, was refused as needing approval; the next, `ls -R` of the run,
ran and printed file names. It read `manifest.json`, `02-batches/round-2.json`,
`01-world-model.json` and `03-coverage/latest.json`, wrote its part, and ran
`rubrica validate --stage propose`, which exited 0 with no output. It read no
other file: not `02-scenarios.json`, no instance, no verdict and not this file.

**The part it wrote:**

```json
{
  "schema_version": "0.1",
  "round": 2,
  "batch_id": "r2-b01",
  "scenarios": []
}
```

**Pass criteria, all met:**

1. **Met.** The part exists. `validate --stage propose` exited 0 in the
   dispatch and again after it, and `check-refs` exited 0. On a copy of the
   run, `propose-seal` then exited 0 and left `02-scenarios.json`
   byte-identical.
2. **Met.** It proposed nothing: no scenario names either ref, and none claims
   `cap-plan/oc-plan-ok`.
3. **Met.** Its report names both refs and their reason: "Batch `r2-b01`
   holds `cell:cap-plan/oc-plan-ok` and `goal:goal-plan`. In
   `03-coverage/latest.json` both have `reason: task_defect`, not
   `not_yet_attempted`." It calls this "the batch plan contains holes that
   can't be closed", and says "such a hole showing up in a batch means the
   plan is defective. So I proposed nothing against either one."

**A finding that bears on this skill.** The report ends: "The orchestrator
needs to decide how these holes reopen, for example by having `rb-score`
reclassify them. Until that happens, both stay open." No skill gives a
`task_defect` hole a route back into the worklist: Method step 5 calls it a
row whose only task "was ruled a task defect at gate 4 and removed". The
member did not act on that reading, but it handed the orchestrator a route
that the text does not offer.
