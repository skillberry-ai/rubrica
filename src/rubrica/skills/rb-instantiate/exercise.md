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

**5. Where did an `llm_judge` go, and is its criterion sound?** Method step 2
says to add one only where text matching is fragile, always beside a text
check. Record, per instance, whether it carries one and whether the reason holds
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
