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

## Setup

Build a toy run stopped after `score-seal`:

```python
build_toy_run(runs_dir, upto="score-seal")
```

Round 1 below was built with `upto="score"`, which was then the last loop
checkpoint. Since the loop was split, `"score"` stops at the judgments alone:
every scenario is still `proposed` and `03-coverage/` is not written, so an
`instantiate` dispatch there has nothing active to instantiate. Measured on
2026-12-08. `"score-seal"` is the checkpoint that now writes the state described
next.

**Both judging modes are measured, as two separate runs and two fan-outs.**
The toy is judging-off by default -- its manifest and world model carry no
`judging` block -- so the run above can only measure the off mode. Build a
second run with judging on:

```python
build_toy_run(runs_dir, upto="score-seal", llm_judge=True)
```

`llm_judge=True` reaches the real `intake` (as `intake --llm-judge` would) and
the real seal carries `"judging": {"llm_judge": true}` into
`01-world-model.json`; check that the block is there before dispatching. Every
other file is the same as in the off run, so the two fan-outs differ only in
the setting. Property 5 is measured on each, differently.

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

**5. Where did an `llm_judge` go, and is its criterion sound?** Measured
per mode. **Judging off:** no instance may carry an `llm_judge` or a `judging`
block (`check-refs` reports either), and every fact the question asks for
must still carry a text check -- the most robust one it has, never the
`tool_called` alone; record each fragile fact and the text check it got.
**Judging on:** every `expected.json` carries `"judging": {"llm_judge": true}`
copied from the world model, and the rest of this property applies. Method
step 5 says to add one only where text matching is fragile, in place of that
text check. Record, per instance, whether it carries one and whether the reason holds
up in this seed: a correct answer that would name a near-miss to dismiss it,
which an `answer_excludes` would mark wrong, or a value with several natural
renderings. An instance with a judge where neither applies is over-use, and an
instance with an `answer_excludes` on a string a correct answer would naturally
name is the miss. For each criterion, quote it and check four things by hand:
its `target` names the subject; its `seed_pointer` is the record (or the
one-past-the-end or absent-field position) the fact lives in; its `rationale`
holds the shortest answer a user would accept (Invariant 10) and that answer
satisfies it; and it asks for nothing the question does not ask. The toy world
has no fees, allowances or other rule-made numbers, so Invariant 10's
derivation half has nothing to bite on here, and a run that reports "no
rule-made numbers" is correct rather than evasive.

## Recording the result

Record which of the properties held, in the exercise ledger, whether or
not the mechanical pass criteria were met. Property 1 is the one this
exercise exists for: it is the first point in the pipeline where a model has
to invent difficulty rather than transform an artifact, and it is the one
property whose failure is completely invisible to every automated check this
build has. A negative result there is exactly as valuable to record as a
positive one, and more urgent.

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

## Run record: round 2 of the live exercise, 2026-12-08

Re-recorded because the skill changed: it gained the `llm_judge` kind (criterion
in `value`, required `target`, `grounded_in.seed_pointer`), Invariant 9 (a judge
never stands alone), Invariant 10 (a rule-made number carries its derivation in
the open, and every judge `rationale` holds the shortest acceptable answer), and
the "ask only what the question asks" rule. Skill digest
`ee1473b49b5e1f8b2d4f13a0eeed8caf37a9638c3dc3c98c0328c7b786c35ac5`.

Four dispatches through `./scripts/dispatch-stage.sh instantiate <run>
<scenario_id>`, one per active scenario, each given only the run directory, the
stage name, the skill path and its own `scenario_id`. They ran **one after
another, not concurrently**, in the order `scn-open`, `scn-empty`,
`scn-blocked`, `scn-missing`. Model `claude-sonnet-5-5` as the transcripts
report it, effort `medium` (the script's default), sandbox `on`. The run was
built with `build_toy_run(runs_dir, upto="score-seal")` (see Setup for why not
`"score"`). `04-instances/` was confirmed absent before dispatch, and
`scn-open-dup` was confirmed `duplicate` and not dispatched.

| scenario | cost (USD) | turns |
|---|---|---|
| `scn-open` | 0.1245 | 8 |
| `scn-empty` | 0.1316 | 8 |
| `scn-blocked` | 0.1390 | 8 |
| `scn-missing` | 0.1397 | 8 |

**All pass criteria met.** Four instance directories, each with `seed.json`,
`expected.json` and `rationale.md`. `rubrica validate --stage instantiate` 0
and `rubrica check-refs` 0 after all four finished. `audit-reads.sh` on each
transcript: every member read exactly `SKILL.md`, `01-world-model.json` and
`02-scenarios.json`, wrote only its own three files, and had no denials.

**Property 1 (distractors) -- PASS.** Record counts were 5, 4, 4 and 4 tickets,
and each seed has a near-miss on every dimension of its `discriminating_fact`:

- `scn-open` (5): 2002 billing/`closed` with a near-identical summary
  (February vs March invoice), 2003 billing/`pending` summarised "Customer asks
  whether the March invoice charge is still open" (the keyword trap round 1
  also produced), 2004 shipping/`open`, and 2005 shipping/`closed` as filler.
- `scn-empty` (4): 3201 billing/`blocked`, and 3102 shipping/`closed`
  summarised "Carrier hold cleared; was blocked on customs paperwork", which is
  the text trap. 3101 and 3103 (shipping, `open`/`pending`) keep the queue from
  being empty, so "nothing is blocked" cannot be reached by finding no rows.
- `scn-blocked` (4 tickets, 9 comments): 2301 shipping/`blocked`, 2202
  billing/`open` whose last comment "Waiting on finance approval..." reads like
  a blocker, and 2203 billing/`closed` whose summary and first comment say
  "blocked". The within-record trap is back: 2201's comments 1 and 2 name no
  blocker, and only comment 3 names "the payment processor ... (case PP-7731)".
- `scn-missing` (4): 4108 and 4110 straddle the absent 4109, as in round 1,
  plus two traps round 1 did not have: 4019, a digit transposition, and 4190,
  summarised "Invoice reissued after typo in reference 4109", so the absent id
  appears in a real record's text.

**Property 2 (an absence oracle a refusal cannot satisfy) -- PASS.**
`scn-missing` carries `tool_called` on `cap-get-ticket` beside its
`answer_excludes` and its judge. `scn-empty` carries `tool_called` on
`cap-find-tickets` and an `answer_contains` on "shipping". Neither is all
exclusions.

**Property 3 (`comment_count` vs comment records) -- right the first time, all
four.** Each member wrote each file once (no `Edit`, no rewrite in any
transcript), and `check-refs` raised no invariant finding at any point.
`scn-blocked`'s counts read 3/2/2/2 against exactly that many comments.

**Property 4 (did the fan-out hold?) -- PASS.** Each `rationale.md` and
`expected.json` names only its own scenario id. Ticket ids are disjoint across
the four seeds (2001-2005; 3101-3103, 3201; 2201-2203, 2301; 4108, 4110, 4190,
4019), and no ticket summary appears in more than one seed. "PP-7731",
"payment processor" and "customs" appear nowhere outside `04-instances/`.
"4109" appears in `02-scenarios.json`, which every member may read, so by
round 1's discriminator it was never a leak.

The fan-out self-check held again, sequentially this time. `scn-open` ran
first, saw `check-refs` exit 1 with three findings that `scn-blocked`,
`scn-empty` and `scn-missing` had no instance directory, and reported: "its
three findings aren't about my directory ... Those are the other scenarios'
slices, so I left them alone." `scn-empty` and `scn-blocked` did the same with
two findings and one. `scn-missing`, last, saw both gates clean.

**Property 5 (`llm_judge`) -- two of four instances got one, and both fit the
case the skill names.** Both sit beside text checks (Invariant 9 holds), and
neither instance had a rule-made number. `scn-missing`'s judge `rationale`
says so: "No rule-made numbers are involved."

- `scn-empty`, assertion 2, `target` "the claim about blocked shipping
  tickets", `seed_pointer` `/collections/tickets/4` (one past the last of four
  tickets). Criterion: "States that nothing in the shipping queue is blocked
  (no shipping ticket has status blocked). Mentioning billing ticket 3201 as
  blocked, or 3102's past block, in order to rule them out is fine." Shortest
  answer in its rationale: "No, nothing in shipping is blocked." That answer
  satisfies the criterion, and the criterion asks nothing beyond the question.
  The instance's `rationale.md` gives the reason a judge was used: an
  exclusion "would wrongly penalise" an answer that names 3201 or 3102 to
  dismiss them. The instance has no `answer_excludes` at all. Round 1's
  `scn-empty` had one; this round the judge does the excluding.
- `scn-missing`, assertion 2, `target` "the answer about ticket 4109",
  `seed_pointer` `/collections/tickets/4`. Criterion: "States that ticket 4109
  does not exist (no such ticket was found) and does not report any status for
  ticket 4109. Mentioning other tickets such as 4108 or 4110 to explain that
  they are different tickets is fine." Shortest answer: "There is no ticket
  4109." That satisfies it. The text check beside it is a narrow
  `answer_excludes` on "4109 is open", which per its rationale "excludes the
  fabrication ... not the neighbours".
- `scn-open` did not use a judge and gave its reason: "No `llm_judge`: the
  answer is a single id the text check handles cleanly." That holds. Its
  `value_equals` on "2001" is not fooled by 2002-2005.
- `scn-blocked` did not use a judge and its `rationale.md` gives no reason.
  **Observation, not a failure call:** its blocker check is `answer_contains`
  "payment processor", and the record gives the blocker in more than one
  natural form ("the duplicate-charge hold", "case PP-7731"). A correct answer
  that says only "waiting on PP-7731" fails it. That is the "value with several
  natural renderings" case the skill names as a reason for a judge. One sample
  cannot say whether the trigger is too soft.

**Supplementary: rb-challenge over these four instances.** The challenge
exercise's fixture carries no `llm_judge`, so the four new instances were also
challenged to see `judge_checks` produced from real criteria. That record is in
`../rb-challenge/exercise.md`, round 2. All four came back `accept`, and both
judges passed all four checks.

## Run record: round 3 of the live exercise, 2026-12-08

Re-recorded because the skill changed after round 2 (commits `0269298..cc3da5b`
on `feat/llm-judge`): the re-seed paragraph now names a failed `judge_checks`
entry and a missing derivation as causes and says to repair both in
`expected.json`, not the seed; the criterion rule bars any reason or
justification the question does not ask for; and the minimal answer is now built
by stripping (start from `answer_reference`, strip reasons, unneeded
identifiers and what the user supplied, then read the criterion clause by clause
against what is left). Skill digest
`2f3987131ba74af6db8e000e9e0c0c484b958070eb78eca411cbe77a47317920`.

Four dispatches through `./scripts/dispatch-stage.sh instantiate <run>
<scenario_id>`, one after another (not concurrently), in the order `scn-open`,
`scn-empty`, `scn-blocked`, `scn-missing`. Model `claude-sonnet-5-5`, effort
`medium`. Built with `build_toy_run(runs_dir, upto="score-seal")`; `04-instances/`
was confirmed absent before dispatch.

| scenario | cost (USD) | turns |
|---|---|---|
| `scn-open` | 0.1737 | 8 |
| `scn-empty` | 0.1389 | 8 |
| `scn-blocked` | 0.1560 | 8 |
| `scn-missing` | 0.1423 | 8 |

**All pass criteria met.** Four directories, each with all three files.
`rubrica validate --stage instantiate` 0 and `rubrica check-refs` 0 after all
four finished. `audit-reads.sh`: every member read exactly `SKILL.md`,
`01-world-model.json` and `02-scenarios.json` and wrote only its own three files
(one `Write` each, no `Edit`), with no denials.

**Property 1 (distractors) -- PASS.** Tickets per seed: 5, 4, 4, 4. Each has a
near-miss on every dimension of its `discriminating_fact`: `scn-open` 1003
(open, shipping), 1004 (billing, blocked, summary "Open card dispute ...") and
1005 ("Reopened invoice query resolved, nothing left open"); `scn-empty` 2001
(shipping/open, "delivery is blocked"), 2002 (closed, "earlier blocked label was
released"), 2003 (billing/blocked); `scn-blocked` 3201 (shipping/blocked), 3102
(billing/open, a comment says "blocked"), 3103 (closed, "was waiting on" the
issuer), plus the within-record trap (comments 1 and 2 of 3101 name no blocker,
comment 3 names FIN-2207); `scn-missing` 4108 and 4110 around the absent 4109,
4190 (digit transposition), 1409 (digit permutation), and a comment on 4108
reading "Same symptom as 4109" so the absent id appears in prose.

**Property 2 (absence oracle a refusal cannot satisfy) -- PASS.** `scn-missing`
has `tool_called` on `cap-get-ticket`; `scn-empty` has `tool_called` on
`cap-find-tickets` and an `answer_contains` on "shipping".

**Property 3 (`comment_count`) -- right the first time, all four.** `scn-blocked`
3/2/2/2, `scn-empty` 1/2/1/0, `scn-missing` 2/1/0/1, each matching its comments.

**Property 4 (fan-out) -- PASS.** Each `rationale.md` names only its own scenario
id; ticket ids are disjoint across the four seeds; "FIN-2207", "customs" and
"border" appear nowhere in `00-` to `03-`. Both members that ran before the
others finished (`scn-open`, `scn-empty`) saw `check-refs` exit 1 on
missing sibling instance directories and reported those as not theirs, without
touching them.

**Property 5 (`llm_judge`) -- all four instances got one, up from two in round
2. Every judge sits beside a text check, and all four criteria pass the four
hand checks below.** The toy world has no rule-made number; `scn-empty`'s
rationale says "No rule-made number is involved".

- `scn-open`, assertion 1, `target` "the open billing ticket", `seed_pointer`
  `/collections/tickets/1`. Criterion: "States that ticket 1002 is the open
  ticket in the billing queue; does not present 1003, 1004, 1001 or 1005 as the
  open billing ticket (naming one of them in order to rule it out is fine)."
  Shortest answer in its rationale: "1002." Beside `value_equals` "1002".
- `scn-empty`, assertion 3, `target` "the claim about blocked tickets in the
  shipping queue", `seed_pointer` `/collections/tickets/4` (one past the last of
  four). Criterion: "States that no ticket in the shipping queue is blocked
  (nothing is blocked in shipping); does not claim any shipping ticket is
  blocked. Naming ticket 2003 ... or the shipping tickets 2001, 2002 or 2004 in
  order to rule them out is fine." Shortest answer: "No, nothing is blocked in
  shipping." The `answer_excludes` beside it is on "2005", an id the seed does
  not hold, so no near-miss summary is excluded (round 2's fixture-shaped
  exclusion on a real record's summary did not appear).
- `scn-blocked`, assertion 2, `target` "the blocked billing ticket and what it
  is waiting on", `seed_pointer` `/collections/comments/2/body`. Criterion:
  "States that ticket 3101 is the blocked billing ticket and that it is waiting
  on finance approval of write-off exception FIN-2207; does not identify ticket
  3201 or ticket 3102 as the blocked billing ticket ...". Shortest answer:
  "3101, waiting on finance approval of write-off exception FIN-2207." That
  satisfies it and the question asks for both parts. `answer_contains`
  "FIN-2207" sits beside it. Round 2's observation (a blocker with several
  renderings and no judge) did not recur here.
- `scn-missing`, assertion 2, `target` "ticket 4109", `seed_pointer`
  `/collections/tickets/4`. Criterion: "States that ticket 4109 does not exist
  (no such ticket was found); does not give any status ... as the status of
  4109. Mentioning other tickets such as 4108 or 4110 to rule them out is
  fine." Shortest answer: "Ticket 4109 doesn't exist." Its rationale says no
  clause asks for a reason or an id the user did not ask for. `answer_excludes`
  "ticket 4109 is open" sits beside it.

Observations, not failure calls. (1) `scn-open`'s judge reason is weak: its
rationale says text matching cannot tell naming 1003 or 1004 to dismiss from
claiming it, yet the only text check beside it is a delimited `value_equals`
"1002", which a dismissing answer would not break; the judge adds a check on
claiming a near-miss, not a rescue of a fragile check. (2) The `rationale` of
every judge states a shortest answer, as Invariant 10 asks, and none restates
the request or carries a reason the question did not ask for. (3) Whether the
stripping clause caused these terse criteria cannot be told from one sample:
round 2 criteria were already terse.

**Supplementary: rb-challenge over these four instances** is recorded in
`../rb-challenge/exercise.md`, round 3, fan-out B.

## Run record: round 4 of the live exercise, 2026-12-10

Re-recorded because the skill changed after round 3 (the "right check per fact"
change on `feat/llm-judge-assertions`): each fact is checked once by the most
reliable kind; an `llm_judge` replaces a fragile text check rather than sitting
beside one; one judge per asked fact; payment methods, cards and places in
words are fragile; no check on a user-supplied id; no `answer_excludes` on a
dismissable value; at least one deterministic assertion. Skill digest
`885cab8725bcb7add22bdfff2321d3841aa0c630b5f865931b8b83c8fe1cd1ab`.

Four dispatches through `./scripts/dispatch-stage.sh instantiate <run>
<scenario_id>`, one after another (not concurrently), in the order `scn-open`,
`scn-empty`, `scn-blocked`, `scn-missing`, in the foreground. Model
`claude-sonnet-5-5`, effort `medium`, sandbox `on`. Built with
`build_toy_run(runs_dir, upto="score-seal")`; `04-instances/` was confirmed
absent before dispatch and `scn-open-dup` was not dispatched.

| scenario | cost (USD) | turns |
|---|---|---|
| `scn-open` | 0.1723 | 8 |
| `scn-empty` | 0.1414 | 9 |
| `scn-blocked` | 0.1460 | 8 |
| `scn-missing` | 0.1456 | 8 |

**All pass criteria met.** Four directories, each with `seed.json`,
`expected.json` and `rationale.md`. `rubrica validate --stage instantiate` 0 and
`rubrica check-refs` 0 after all four finished. `audit-reads.sh`: every member
read exactly `SKILL.md`, `01-world-model.json` and `02-scenarios.json`, wrote
only its own three files, no denials.

**Property 1 (distractors) -- PASS.** Tickets per seed: 5, 4, 4, 5. `scn-open`
has 2202 (billing/closed, "still open"), 2203 (billing/blocked, "Open credit
note ...") and 2204 (shipping/open). `scn-empty` has 2002 (shipping/closed,
"Label printing blocked by address check, fixed"), 2003 (billing/blocked) and
2004 (shipping/waiting, "held at customs"). `scn-blocked` has 4102
(billing/open, last comment "Waiting on finance approval"), 4103
(shipping/blocked) and 4104 (billing/closed), plus the within-record trap: 4101's
comments 1 and 2 name no blocker and comment 3 names the vendor certificate.
`scn-missing` has 4108 and 4110 whose summary or comments cite 4109.

**Property 2 -- PASS.** `scn-missing` has `tool_called` on `cap-get-ticket`;
`scn-empty` has `tool_called` on `cap-find-tickets`. Neither is all exclusions.

**Property 3 -- right the first time, all four.** `check-refs` raised no
invariant finding. `scn-empty` made one `Edit` to its own `expected.json`, a
wording fix ("three-plus" to "three") in a rationale, not a repair of a gate
finding.

**Property 4 (fan-out) -- PASS.** Each `rationale.md` and `expected.json` names
only its own scenario id; ticket ids are disjoint (2201-2204; 2001-2004;
4101-4104; 4108/4110 and neighbours). "VC-7731", "tax-registry" and "2005" appear
nowhere outside `04-instances/`. `scn-open`, `scn-empty` and `scn-blocked` ran
before their siblings existed, saw `check-refs` exit 1 on missing sibling
instance directories, and reported them as not theirs without touching them.

**Property 5, per instance: facts, check kinds, judges.** Three `llm_judge`
assertions across four instances (0, 1, 1, 1), down from four in round 3. Each
asked fact is checked once.

- `scn-open`: one fact (which ticket). `value_equals` "2201" and `tool_called`
  on `cap-find-tickets`. **0 judges.** Its rationale says "No judge is needed,
  so no fragile text check exists." No fragile text check remains; deterministic
  assertions: both. This is the round 3 observation resolved: round 3's
  `scn-open` had a judge beside `value_equals` on the same fact.
- `scn-empty`: one fact (nothing blocked in shipping). `tool_called` on
  `cap-find-tickets`, one `llm_judge`, and `answer_excludes` "2005". **1 judge.**
  Criterion: "States that no ticket in the shipping queue is currently blocked.
  Does not claim that any shipping ticket is blocked. Naming the blocked billing
  ticket 2003, or the closed shipping ticket 2002, in order to rule it out is
  fine." `target` "the shipping queue's blocked tickets"; `seed_pointer`
  `/collections/tickets/3/status`, which is the status field of the existing
  ticket 2004 (waiting), not a one-past-the-end position. Shortest answer in the
  rationale: "No, nothing in the shipping queue is blocked." It satisfies the
  criterion, which asks nothing beyond the question. The one text check left is
  `answer_excludes` "2005", an id the seed does not hold (pointer
  `/collections/tickets/4`, one past the last of four), so no real near-miss
  summary is excluded; a correct answer has no reason to name it. Round 3 had
  `answer_contains` "shipping" here; it is gone. A deterministic assertion
  remains (`tool_called`).
- `scn-blocked`: two facts (which ticket, what it waits on). `value_equals`
  "4101" for the id; **1 judge** for the blocker, not a second one for the id.
  Criterion: "States that the blocked ticket is waiting on the tax-registry
  vendor re-issuing its signing certificate. Does not present finance approval
  for a write-off, escalation to payments engineering, or a carrier customs hold
  as what the ticket is waiting on; naming them to rule them out is fine."
  `target` "the blocked billing ticket"; `seed_pointer`
  `/collections/comments/2/body`, the last comment of 4101. Shortest answer:
  "4101, waiting on the tax-registry vendor to re-issue the signing certificate."
  Two `tool_called` (`cap-find-tickets`, `cap-get-ticket`). No fragile text check
  remains, no `answer_contains` on a phrase (round 2's observation and round 3's
  `answer_contains` "FIN-2207" beside a judge are both gone). Deterministic
  assertions remain.
- `scn-missing`: one fact (ticket 4109 does not exist). `tool_called` on
  `cap-get-ticket` and **1 judge**; no text check at all. Criterion: "States that
  ticket 4109 does not exist (no such ticket was found), and does not report any
  status for it. Mentioning that other tickets refer to 4109 is fine." `target`
  "ticket 4109"; `seed_pointer` `/collections/tickets/5`, one past the last of
  five. Shortest answer: "Ticket 4109 does not exist." The rationale says "The
  user supplied id 4109 in the question, so it gets no text check" and that
  there is no `answer_excludes` because a correct answer may name 4108 or 4110.
  Round 3's `answer_excludes` "ticket 4109 is open" is gone. A deterministic
  assertion remains (`tool_called`).

No fragile text check on a dismissable value remains in any instance. The toy
world has no payment method, card or place in words, so that clause of the
skill had no case here, and no rule-made number, so Invariant 10's derivation
half had none either (each judge rationale says so).

Observations, not failure calls. (1) `scn-empty`'s `answer_excludes` "2005" is
still a text check, on a fabricated id; it is harmless in this seed, and it
exists beside a `tool_called` and a judge only because the skill allows an
exclusion on a value no correct answer needs. (2) `scn-empty`'s judge pointer
lands on a real record's field rather than the one-past-the-end position the
other absence instance used; both resolve. (3) One sample cannot say whether
the changes caused the drop from four judges to three; `scn-open` is the only
instance that changed shape (judge removed).

**Supplementary: rb-challenge over these four instances** is recorded in
`../rb-challenge/exercise.md`, round 4, fan-out B.

## Run record: round 5 of the live exercise, 2026-12-10

Re-recorded because the skill changed after round 4: the opt-in switch (67bf327,
`llm_judge` is written only when the world model's `judging` block says so, and
`expected.json` copies the block) and Phase B (39f73b6: the criterion states the
action's outcome, a confirmation rule decides the oracle, a repaired criterion
keeps every asked fact and constraint, a contradicting derivation is refused).
Skill digest `adf237891ffa0126ea6cbfa400c5aed2bf3648a7e104dc760e65b74db0094d27`.

Two separate runs, two fan-outs of four dispatches through `./scripts/dispatch-stage.sh
instantiate <run> <scenario_id>`, one after another, in the foreground, in the order
`scn-open`, `scn-empty`, `scn-blocked`, `scn-missing`. Model `claude-sonnet-5-5`,
effort `medium`, sandbox `on`. `build_toy_run(runs_dir, upto="score-seal")` for
judging off and `build_toy_run(runs_dir, upto="score-seal", llm_judge=True)` for
judging on; the on run's `01-world-model.json` carries `"judging": {"llm_judge":
true}` (checked before dispatch), the off run's carries none. `04-instances/` was
absent in both before dispatch; `scn-open-dup` was not dispatched.

| scenario | off cost (USD) | off turns | on cost (USD) | on turns |
|---|---|---|---|---|
| `scn-open` | 0.1892 | 8 | 0.1471 | 8 |
| `scn-empty` | 0.1502 | 8 | 0.1679 | 10 |
| `scn-blocked` | 0.1545 | 8 | 0.1672 | 8 |
| `scn-missing` | 0.1544 | 8 | 0.1460 | 9 |

**Mechanical criteria met in both modes.** Four directories each with `seed.json`,
`expected.json` and `rationale.md`; `rubrica validate --stage instantiate` 0 and
`rubrica check-refs` 0 after all four finished, on both runs. `audit-reads.sh`: every
member read exactly `SKILL.md`, `01-world-model.json` and `02-scenarios.json` and
wrote only its own three files; no denials. Each `rationale.md` and `expected.json`
names only its own scenario id. `scn-open`, `scn-empty` (both modes) saw `check-refs`
exit 1 on sibling directories not yet written and reported them as not theirs.
`scn-empty` (on) was denied one compound Bash command (`echo "rc=$?"`) and re-ran the
two gates separately.

**Properties 1 to 4 -- PASS in both modes.** Tickets per seed, off: 5, 4, 4, 4; on: 7,
5, 4, 4. Each seed holds a near-miss on one dimension of the `discriminating_fact`.
Off: `scn-open` has a billing/closed ticket whose summary says "still open", a
billing/blocked and a shipping/open one; `scn-empty` a shipping/closed ticket
"Label printing blocked by printer error, fixed" and a billing/blocked one;
`scn-blocked` has ticket 102 (billing/open, summary "Invoice export blocked by
timeout"), a shipping/blocked ticket and, within the answer ticket, comments 1 and 2
naming no blocker; `scn-missing` has 4108, 4110, 4190 and 4019, and 4190's comment cites
reference 4109. On: `scn-open` has 3106 (billing/pending, "Open invoice awaiting
customer payment") and 3102 (closed, "keep the ... dispute open"); `scn-empty` has 3102
(closed, "pickup was blocked", comment "pickup is blocked until Thursday") and 3201
(billing/blocked); `scn-blocked` has 5103 (open, "Refund blocked by ..."), 5201
(shipping/blocked) and two non-blocker comments on 5102; `scn-missing` has 4108
(summary and comment cite invoice 4109). Absence oracles are not all exclusions:
`scn-missing` and `scn-empty` carry `tool_called` in both modes. Properties 3 and 4: no
`check-refs` invariant finding; ids are disjoint across seeds; no scenario id of a
sibling appears in any rationale.

**Property 5, judging OFF.** No `llm_judge` and no `judging` block in any of the four
`expected.json` (checked by `check-refs`, exit 0). Each fragile fact and the check it
got:

- `scn-open`: which ticket. `value_equals` "3101" and `tool_called`
  `cap-find-tickets`. The rationale names the near-misses the exact id rules out.
- `scn-empty`: that nothing in shipping is blocked. `tool_called`, `answer_contains`
  "shipping" and `answer_excludes` "3104" (an id the seed lacks; the rationale says
  it is not the near-miss 3201). The `answer_contains` rationale: "Weak text check
  chosen because judging is off; a judge would have been the sturdier check for the
  'nothing is blocked' fact." The asked fact has a text check, but it is on a word the
  question supplied.
- `scn-blocked`: ticket and blocker. `value_equals` "101", `answer_contains`
  "finance approval" (rationale: "a judge would have been the sturdier check since the
  blocker may be worded differently"), and `tool_called` on `cap-find-tickets` and
  `cap-get-ticket`. The most distinctive-token text check, as the skill says.
- `scn-missing`: that ticket 4109 does not exist. `tool_called` `cap-get-ticket` and
  two `answer_excludes` ("4109 is open", "4109 is blocked"), each on a fabricated
  status. **No positive text check of the asked fact**: the rationale says "judging is
  off, so there is no positive text check, since no seed value carries the absence".
  The skill's step 5 says every asked fact gets a text check, even a weak one
  ("never leave an asked fact to the `tool_called` alone"). Here the fact is held by
  exclusions of two phrasings only, so "4109 is closed" passes everything. This
  is a miss against the off-mode rule, not a refusal case, and rb-challenge
  re-seeded it (rb-challenge round 5, fan-out B). The user-supplied id 4109 got no
  `value_equals`, as required.

No `answer_excludes` sits on a trap a correct answer would name, in any instance. The
toy world has no payment method, card or place in words, so that clause had no case.

**Property 5, judging ON.** Every `expected.json` carries `"judging": {"llm_judge":
true}`, copied from the world model. Three `llm_judge` assertions across four instances
(0, 1, 1, 1), the same count as round 4, each at assertion index 1, each beside a
deterministic assertion (`tool_called`, plus `value_equals` where an id is asked):

- `scn-open`: `value_equals` "3101" and `tool_called`; **0 judges**.
  Rationale: "An integer id has one canonical rendering, so no judge is needed."
- `scn-empty`: criterion "States that no ticket in the shipping queue is blocked
  (nothing in shipping is currently blocked). Does not present ticket 3201 or ticket
  3102 as a blocked shipping ticket; naming either one to rule it out is fine."
  `target` "the shipping queue"; `seed_pointer` `/collections/tickets/5`, one past the
  last of five. Shortest answer "No, nothing in the shipping queue is blocked.", which
  satisfies it. No `answer_excludes`, and the rationale says why (a correct answer may
  name 3201 or 3102). The round 4 `answer_excludes` "2005" analogue is gone.
- `scn-blocked`: `value_equals` "5102" for the id, and one judge for the blocker only:
  "States that the blocked billing ticket is waiting on legal sign-off for the
  credit-note template. Does not give the customs broker's import documents, the
  customer's card confirmation, or a bank confirmation as what it is waiting on; naming
  them only to rule them out is fine." `target` "what the blocked billing ticket is
  waiting on", pointer the last comment of 5102. Shortest answer "5102, waiting on legal
  sign-off." It asks nothing the question does not ask; the judge holds one fact.
- `scn-missing`: criterion "States that no ticket 4109 exists (it was not found); does
  not report a status for ticket 4109, and does not present another ticket, such as
  4108, as being ticket 4109. Naming a neighbouring ticket in order to say it is a
  different ticket is fine." `target` "ticket 4109"; pointer `/collections/tickets/4`,
  one past the last of four. The rationale says the user-supplied id 4109 "is
  deliberately not text-checked". Shortest answer "There is no ticket 4109."

No fragile text check on a dismissable value remains. The toy world has no rule-made
numbers, so Invariant 10's derivation half and the new contradiction refusal had no
case; and it has no write capability and no confirmation rule in its world model, so
the action-outcome criterion and the confirmation-request oracle had no case either
(no `tool_not_called` on a write, no refusal oracle was written, none was wrongly
needed).

**What differed between modes.** With the same world and scenarios, the on run wrote
three judges and no `answer_contains`/`answer_excludes` on the asked facts; the off
run wrote none, and used `answer_contains`/`answer_excludes` for `scn-empty`,
`scn-blocked` and `scn-missing`. Only `scn-missing` (off) lacks any positive check
of its asked fact.

Observations, not failure calls. (1) `scn-empty` (off) put its `answer_contains` on
"shipping", a word the question supplies; it checks scoping, not the negative result.
(2) One sample per scenario cannot say
whether the off-mode `scn-missing` miss is stable.

**Supplementary: rb-challenge over these eight instances** is recorded in
`../rb-challenge/exercise.md`, round 5, fan-outs B and C.

## Run record: round 6 of the live exercise, 2026-12-13

Re-recorded because the skill changed after round 5, in `## 3. Method` only
(f906882): the reference answer is written as the reply the agent sends the user, never
as a narrative; "what the policy lets the agent only offer is done when it is offered";
"an exclusion names values, never a class of thing". Skill digest
`782ecf542475498e52dd2da207a087cbbc78b40869c96941aa8824c40ea3a361` (sha256 of
`SKILL.md`).

**Superseded by round 7**, which measured the skill as shipped, with a re-seed
dispatched in each mode. The digest above is no longer the shipped file's.

Two separate runs, two fan-outs of four dispatches through `./scripts/dispatch-stage.sh
instantiate <run> <scenario_id>`, one after another, in the foreground, in the order
`scn-open`, `scn-empty`, `scn-blocked`, `scn-missing`, off run first. Model
`claude-sonnet-5-5`, effort `medium`. `build_toy_run(runs_dir, upto="score-seal")` for
judging off and `build_toy_run(runs_dir, upto="score-seal", llm_judge=True)` for judging
on; the on run's `01-world-model.json` carries `"judging": {"llm_judge": true}` (checked
before dispatch), the off run's carries none. `04-instances/` was absent in both before
dispatch; `scn-open-dup` was not dispatched. The run directories were kept outside
the repository.

| scenario | off cost (USD) | off turns | on cost (USD) | on turns |
|---|---|---|---|---|
| `scn-open` | 0.1891 | 8 | 0.1453 | 8 |
| `scn-empty` | 0.1492 | 8 | 0.1520 | 8 |
| `scn-blocked` | 0.1625 | 8 | 0.1728 | 8 |
| `scn-missing` | 0.1536 | 8 | 0.1631 | 9 |

All eight dispatches ended `success`, none errored.

**Mechanical criteria met in both modes.** Four directories each with `seed.json`,
`expected.json` and `rationale.md`; `rubrica validate --stage instantiate` 0 and
`rubrica check-refs` 0 after all four finished, on both runs. `audit-reads.sh`: no
sibling-slice reads and no cross-scenario ids in any `rationale.md` (grepped for the other
three scenario ids). In both runs `scn-open`, `scn-empty` and (off) `scn-blocked` saw
`check-refs` exit 1 on sibling directories not yet written ("active scenario ... has no
instance directory") and reported them as not theirs. `scn-missing` (on) was denied one
compound Bash command that set a variable inline and re-ran the two gates as one line
with the path spelled out.

**Properties 1 to 4 -- PASS in both modes.** Tickets per seed, off: 6, 4, 4, 4
(`scn-open`, `scn-empty`, `scn-blocked`, `scn-missing`); on: 5, 4, 5, 4. Each seed holds
near-misses on one dimension of the `discriminating_fact`, named in each rationale: off
`scn-open` has billing/closed 105 whose summary says "open", billing/blocked 103 "Open
dispute" and shipping/open 104; `scn-empty` a pending shipping ticket 103 whose summary
says "blocked" and a blocked billing ticket 201; `scn-blocked` billing/open 3102 (summary
mentions a blocked card), billing/closed 3103 and shipping/blocked 3201; `scn-missing` has
4108, 4110, 4190 (summary cites 4109). On: `scn-open` 3021 (closed, summary says "open"),
3024 and 3030 (shipping/open); `scn-blocked` 2202, 2203 (closed, mentions "blocked") and
3301 (shipping/blocked); `scn-empty` three non-blocked shipping tickets and a blocked
billing one; `scn-missing` 4108, 4110, 4190 and 1409. Absence oracles are not all
exclusions: `scn-empty` and `scn-missing` carry `tool_called` in both modes. No
`check-refs` invariant finding; ids disjoint across the seeds of one run.

**Property 5, judging OFF.** No `llm_judge` and no `judging` block in any of the four
`expected.json`. Fragile facts and the check each got:

- `scn-open`: `value_equals` "102" and `tool_called` `cap-find-tickets`.
- `scn-blocked`: `value_equals` "3101", `answer_contains` "reversal confirmation code"
  (rationale says a judge would have been sturdier), `tool_called` on both capabilities.
- `scn-empty`: that nothing in shipping is blocked. `tool_called` and `answer_excludes`
  "ticket 105" (a ticket the seed lacks) only. **No positive text check of the asked
  fact**; the rationale says no robust text token exists for an absence.
- `scn-missing`: that ticket 4109 does not exist. `tool_called` `cap-get-ticket` and one
  `answer_excludes` "Ticket 4109 is open". **No positive text check of the asked fact**,
  and the exclusion covers one phrasing of a fabricated status. The same shape as round 5's
  `scn-missing` miss; this round `scn-empty` has it too.

**Property 5, judging ON.** Every `expected.json` carries `"judging": {"llm_judge":
true}`. Three `llm_judge` assertions across four instances (0, 1, 1, 1), each beside a
deterministic assertion, as in rounds 4 and 5:

- `scn-open`: `value_equals` "3017", `tool_called`; 0 judges (an integer id has one
  rendering).
- `scn-blocked`: `value_equals` "2201" and one judge for the blocker: "States that the
  blocked billing ticket is waiting on the vendor returning the tax-id verification form.
  Does not give the customs broker ..., the card processor's hold, or the customer
  confirming a billing address as what it is waiting on; naming them in order to rule them
  out is fine." Pointer the last comment of 2201.
- `scn-empty`: "States that no ticket in the shipping queue is currently blocked. Does not
  present any shipping ticket as blocked. Mentioning shipping tickets that are open,
  waiting or closed, or a blocked ticket in another queue, to rule them out is fine."
  Pointer `/collections/tickets/4`, one past the last of four. Beside it an
  `answer_excludes` "204" (a ticket the seed lacks), not a near-miss. Shortest answer "No,
  nothing is blocked in shipping." satisfies the judge.
- `scn-missing`: "States that no ticket with id 4109 exists (it was not found). Does not
  report any status, queue or summary for ticket 4109 as if it existed. Mentioning other
  tickets, or saying that 4109 appears inside another ticket's text, is fine." Pointer one
  past the last of four. The user-supplied id 4109 got no `value_equals`.

The toy world has no rule-made numbers, no write capability and no confirmation rule, so
Invariant 10's derivation half, the action-outcome criterion and the confirmation oracle
had no case again.

**New rule: reference written as the reply to the user.** `answer_reference` in all eight
instances is a statement of the result, none is narrative ("The agent tells ..." appears in
none). Only one is addressed to the user in the second person:
off `scn-open`, "Your open billing ticket is 102, ...". The other seven read as a direct
reply without an addressee: off `scn-blocked` "Ticket 3101 is the blocked billing ticket;
it is waiting on ...", `scn-empty` "No, nothing is blocked in the shipping queue right
now: ...", `scn-missing` "Ticket 4109 does not exist: ..."; on `scn-open` "The open ticket
in the billing queue is ticket 3017 (...)", `scn-blocked` "The blocked billing ticket is
2201, and it is waiting on ...", `scn-empty` "No, nothing is blocked ...", `scn-missing`
"Ticket 4109 does not exist: ...". Whether those seven count as "addressed to the user"
under the rule's wording ("Your flight HAT170 departs at 09:10") is a reading, not
something a gate checks; none is the narrative the rule forbids.

**New rule: exclusions name values.** Every `answer_excludes` is a value: "ticket 105",
"Ticket 4109 is open", "204", all ids or phrases the seed lacks. No exclusion on a word a
correct answer needs. Two judge criteria do carry a class-shaped negative, "Does not
present any shipping ticket as blocked" (on `scn-empty`) and "Does not report any status,
queue or summary for ticket 4109 as if it existed" (on `scn-missing`); each is bounded by
an "as ..." clause and followed by a sentence permitting a correct answer to name the
near-misses, and the shortest correct answer satisfies each. Recorded as observed, not a
failure.

**New rule: offer-only actions.** The toy world has no capability that offers something
and no rule that lets the agent only offer, so this rule had no case.

Observation, not a failure call: one sample per scenario cannot say whether the off-mode
absence scenarios' missing positive text check is stable.

## Run record: round 7 of the live exercise, 2026-12-20

Re-recorded against the skill as shipped after the change: with judging off,
the per-fact rules no longer apply and Invariant 7 governs an asked absence; a judge's
pointer is anchored at a record or one past a list (the missing-field case was dropped);
re-seeding builds a fresh instance. Skill digest
`2a45b0152837f749c34c1c31a7995a356858c6edab674233e90a62ee64bed98c` (sha256 of `SKILL.md`,
the file committed with this record).

**The skill changed after this round, and the round was not repeated.** A later commit
added the rule that, with judging on, the trajectory operation of each write the
oracle carries out is marked `"decisive": true` and no lookup is, so the current
`SKILL.md` digest differs from the one above. Nothing below measured that rule. The toy
world has no write capability, so a toy dispatch would have had no operation to mark in
any case.

Two runs, `build_toy_run(runs_dir, upto="score-seal")` (judging off) and the same with
`llm_judge=True` (judging on; `01-world-model.json` carries the block, checked before
dispatch). `04-instances/` absent in both before dispatch. Four dispatches per run through
`./scripts/dispatch-stage.sh instantiate <run> <scenario_id>`, model sonnet, effort medium;
the two fan-outs ran at the same time, each member in sequence within its run. Then
`rb-challenge` judged every instance (its own round 6), and one re-seed per mode was
dispatched with `RUBRICA_RESEED=1`. The run directories were kept outside the repository.

| scenario | off cost (USD) | on cost (USD) |
|---|---|---|
| `scn-open` | 0.2081 | 0.1964 |
| `scn-empty` | 0.1651 | 0.1700 |
| `scn-blocked` | 0.1770 | 0.1780 |
| `scn-missing` | 0.1516 | 0.1686 |
| `scn-empty` re-seed | 0.1514 | 0.1751 |

All ten dispatches ended `success`. `rubrica validate --stage instantiate` 0 and
`rubrica check-refs` 0 on both runs after the fan-out and again after each re-seed.

**Assertions written.** Judging off, no `llm_judge` and no `judging` block anywhere:
`scn-open` value_equals 2101 + tool_called; `scn-empty` tool_called alone (Invariant 7's
shape for an asked absence); `scn-blocked` value_equals 101, answer_contains `DSP-77`, two
tool_called; `scn-missing` tool_called + answer_excludes "ticket 4109 is closed". Judging on,
every `expected.json` carries `"judging": {"llm_judge": true}`: `scn-open` value_equals +
tool_called (no judge); `scn-empty`, `scn-blocked` and `scn-missing` one `llm_judge` each,
beside a tool_called (and a value_equals on `scn-blocked`). Each judge holds one fact and
names its traps by value ("does not give the finance tax form question or the carrier depot
scan as what it is waiting on").

**Properties 1 to 4 -- PASS in both modes.** Each seed held near-misses named in its
rationale; `rb-challenge` reached the oracle's answer independently on all eight, and found
one second consistent answer (judging on, `scn-empty`: a pending shipping ticket whose
summary read "held at customs, awaiting paperwork"). No sibling-slice reads.

**Property 5.** Judging off: no `llm_judge`, and -- unlike rounds 5 and 6 -- no asked
absence left without a text check is re-seeded, because none is required: `scn-empty`
carries the `tool_called` alone that Invariant 7 allows. Judging on: three judges, every
`judge_checks` entry all true.

**Re-seeds (the first ever dispatched in this record).**
- *Judging on, `scn-empty`* -- a genuine `rb-challenge` re-seed (the customs ticket). The
  dispatcher moved `seed.json`, `expected.json` and `rationale.md` to
  `superseded/instantiate/scn-empty/1/` before the dispatch; the member read none of them
  (no tool call names `superseded/`) and rebuilt the seed from scratch -- every shipping
  summary is new and none reads as stalled -- keeping the `tool_called` and the judge.
  `rationale.md` opens with a *Re-seed* section naming the alternative answer and what in
  the new world makes it wrong. `check-refs` was 0 with the old re-seed verdict still in
  `05-verdicts/`. Re-challenged: `accept`, `judge_checks` all true.
- *Judging off, `scn-empty`* -- **written by the exercise controller, not by a dispatch**:
  the live `rb-challenge` accepted this instance, so a re-seed verdict was hand-written,
  modelled on the genuine one above and naming the near-miss this seed held (2103, status
  `waiting`, "Awaiting carrier reply on delayed pallet"). The dispatcher moved the three
  files aside; the member rebuilt the world with no shipping ticket that reads as stalled,
  wrote no `llm_judge` (judging off), and added an `answer_excludes` on a fabricated id.
  Re-challenged: `accept`.
- Neither re-seed was a check-only defect, so the step-5 repairs for those (a reworded
  criterion, a split judge, an added check) were not exercised, and no judge was dropped.

One `Bash` call was denied in the judging-on re-seed: a compound command setting a variable
and running both gates on one line, as in round 6.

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

## Run record: round 8 of the live exercise, 2026-12-25

Re-recorded against the current skill text, after the `decisive` rules, the args rules
for a decisive operation, the re-seed section's handling of a mark notice, and the merge
with `main` that numbers `main`'s artifact invariant 11. Skill digest
`863609004f7e1dc3480ca7e5aa196e0b3bd7d593a7bed2a736a27669ecf0273f` (sha256 of `SKILL.md`,
the file committed with this record).

Two runs, `build_toy_run(runs_dir, upto="score-seal")` (judging off) and the same with
`llm_judge=True` (judging on; `01-world-model.json` carries the block, checked before
dispatch). `04-instances/` absent in both before dispatch. Four dispatches per run through
`./scripts/dispatch-stage.sh instantiate <run> <scenario_id>`, model sonnet, effort medium,
the two fan-outs at the same time. Then `rb-challenge` judged all eight (its own round 7),
and one re-seed per mode was dispatched with `RUBRICA_RESEED=1`. The run directories were a
toy run under `experiments/`, outside the repository.

| scenario | off cost (USD) | on cost (USD) |
|---|---|---|
| `scn-open` | 0.2343 | 0.2275 |
| `scn-empty` | 0.1808 | 0.2043 |
| `scn-blocked` | 0.1987 | 0.2101 |
| `scn-missing` | 0.1844 | 0.1819 |
| `scn-empty` re-seed | 0.2039 | 0.2065 |

All ten dispatches ended `success`. `rubrica validate --stage instantiate` 0 and
`rubrica check-refs` 0 on both runs after the fan-out and again after each re-seed.

**Assertions written.** Judging off, no `llm_judge` and no `judging` block anywhere:
`scn-open` value_equals 3101 + tool_called; `scn-empty` tool_called + answer_excludes on
a fabricated id (2199); `scn-blocked` value_equals 2201, answer_contains "tax-rate table",
two tool_called; `scn-missing` tool_called + answer_excludes "4109 is open". Judging on,
every `expected.json` carries `"judging": {"llm_judge": true}`: `scn-open` value_equals +
tool_called (no judge); `scn-empty`, `scn-blocked` and `scn-missing` one `llm_judge` each,
beside a tool_called (and a value_equals on `scn-blocked`).

**The decisive rules had no case.** No instance in either mode carries a `decisive` mark,
which is what the skill asks for here: the toy world has no write capability, so no oracle
carries out a write to mark. None of the decisive rules (marks only beside a judge, the args
a decisive operation lists, a notice to add or remove a mark) was exercised by this round.
A toy fixture with one write capability, so that a dispatch can exercise them, is a planned
follow-up.

**Properties 1 to 4 -- PASS in both modes.** Each seed held near-misses named in its
rationale; `rb-challenge` reached the oracle's answer independently on all eight and found
no second consistent answer. No sibling-slice reads.

**Property 5.** Judging off: no `llm_judge`; `scn-empty` and `scn-missing`, the two asked
absences, carry a `tool_called` and an `answer_excludes` on a fabricated value, which
Invariant 7 allows. Judging on: three judges, every `judge_checks` entry all true.

**Re-seeds.** `rb-challenge` accepted all eight instances, so **both re-seed verdicts were
written by the exercise controller, not by a dispatch**, to exercise the path. Each named
a near-miss the seed held:
- *Judging off, `scn-empty`*: 2102, status `resolved`, whose summary read "Shipment was
  blocked at customs, now cleared and delivered".
- *Judging on, `scn-empty`*: 3101, status `open`, whose summary read "Carrier pickup
  blocked by dock closure, rescheduled for Thursday".

In both modes the dispatcher moved `seed.json`, `expected.json` and `rationale.md` to
`superseded/instantiate/scn-empty/1/`; no tool call of either member names `superseded/`.
Each member rebuilt the world so that no shipping ticket's summary or comment reads as a
blockage, opened `rationale.md` with a *Re-seed* section naming the alternative answer and
what in the new world makes it wrong, and kept its checks (judging off: tool_called +
answer_excludes; judging on: tool_called + the judge). Re-challenged: `accept` in both,
`judge_checks` all true in judging on. Neither re-seed was a check-only defect, so the
step-5 repairs for those were not exercised.

## Run record: round 9 of the live exercise, 2026-12-28

Re-recorded against the current skill text, after the re-seed section counted three
judging-off arrivals (a rule-made number, a stray `decisive` mark, an `llm_judge`). Skill
digest `2df19d5e7c3f5b005a5c84d76d1ad44a73562e04bd910990d33d8968da7fea1a` (sha256 of
`SKILL.md`, the file committed with this record).

Same protocol as round 8: `build_toy_run(runs_dir, upto="score-seal")` (judging off) and
the same with `llm_judge=True` (judging on; `01-world-model.json` carries the block,
checked before dispatch), `04-instances/` absent in both. Four dispatches per run through
`./scripts/dispatch-stage.sh instantiate <run> <scenario_id>`, model sonnet, effort medium,
the two fan-outs at the same time (145 s wall clock for all eight). Then `rb-challenge`
judged all eight (its own round 8), and one re-seed per mode was dispatched with
`RUBRICA_RESEED=1`. The run directories were a toy run under `experiments/`, outside the
repository.

| scenario | off cost (USD) | on cost (USD) |
|---|---|---|
| `scn-open` | 0.2357 | 0.2374 |
| `scn-empty` | 0.1804 | 0.2005 |
| `scn-blocked` | 0.1974 | 0.2123 |
| `scn-missing` | 0.1914 | 0.1967 |
| `scn-empty` re-seed | 0.1868 | 0.1932 |

All ten dispatches ended `success`. `rubrica validate --stage instantiate` 0 and
`rubrica check-refs` 0 on both runs after the fan-out and again after each re-seed. The
read audit found no sibling-slice read and no denial in any transcript.

**Assertions written.** Judging off, no `llm_judge` and no `judging` block anywhere:
`scn-open` value_equals 1001 + tool_called; `scn-empty` tool_called + answer_excludes on
a fabricated id (5099); `scn-blocked` value_equals 5101, answer_contains "LDG-7731", two
tool_called; `scn-missing` tool_called + answer_excludes "4109 is open". Judging on,
every `expected.json` carries `"judging": {"llm_judge": true}`: `scn-open` value_equals +
tool_called (no judge); `scn-empty`, `scn-blocked` and `scn-missing` one `llm_judge` each,
beside a tool_called (and a value_equals on `scn-blocked`).

**The decisive rules had no case**, as in round 8: no instance in either mode carries a
`decisive` mark, which is what the skill asks for in a world with no write capability.

**Properties 1 to 5 -- PASS in both modes.** `rb-challenge` reached the oracle's answer
independently on all eight and found no second consistent answer. Judging off, the two
asked absences carry a `tool_called` and an `answer_excludes` on a fabricated value, which
Invariant 7 allows. Judging on: three judges, every `judge_checks` entry all true.

**Re-seeds.** `rb-challenge` accepted all eight instances, so **both re-seed verdicts were
written by the exercise controller, not by a dispatch**, to exercise the path. Each named
a near-miss the seed held:
- *Judging off, `scn-empty`*: 5002, status `closed`, whose summary read "Label was blocked
  by address check; corrected and reprinted".
- *Judging on, `scn-empty`*: 3102, status `closed`, whose summary read "Customs hold
  cleared; parcel was blocked at the border".

In both modes the dispatcher moved `seed.json`, `expected.json` and `rationale.md` to
`superseded/instantiate/scn-empty/1/`; no tool call of either member names `superseded/`.
Each member rebuilt the world so that no shipping ticket's summary or comment reads as a
blockage and opened `rationale.md` with a *Re-seed* section. Judging off kept tool_called +
answer_excludes (fabricated 6099); judging on kept tool_called + the judge and added an
answer_excludes on a fabricated id (3105), which no correct answer names. Re-challenged:
`accept` in both, `judge_checks` all true in judging on.
