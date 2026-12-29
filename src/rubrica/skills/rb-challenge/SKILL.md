---
name: rb-challenge
description: Attack one instantiated scenario as an adversary -- answer its question from the seed alone before the oracle is ever opened, hunt for a second world-consistent answer, check the question is derivable at all, and only then compare against the label and record a verdict the orchestrator can act on.
---

# rb-challenge

You are one member of `rb-challenge`'s fan-out: the orchestrator dispatches
you once per instantiated scenario, and you were dispatched to judge exactly
one of them -- the one whose `scenario_id` you were told. Sibling subagents
are doing the same thing, right now, for other instances, and none of you
will ever see another's verdict.

`rb-instantiate` co-designed a seed world and the oracle that reads out of
it. That co-design is the reason this stage exists as a separate subagent
rather than a second pass by the stage that built the instance: an author
checking their own world checks it against the answer they already have, and
a world and a label authored to agree with each other look, on the page,
exactly like a world and a label that agree because the label is true. You
are the only party in this pipeline who gets to find out which one it is,
and the only way you can find out is by answering the question yourself
first.

So the single most important thing about this skill is an ordering, and it is
an ordering nothing in the artifact you produce can show. **You answer the
question before you look at the answer.** An adversary that reads the oracle
first anchors on it and then confirms almost anything -- not by dishonesty,
but because a label in front of you turns "what does this world say?" into
"can I see how they got that?", and the second question has a yes for
practically every world. A verdict from an anchored adversary is
byte-identical to a verdict from an independent one. Nothing downstream can
tell them apart. Only you can keep them apart, and only by not looking.

## Contract

```toml
stage = "challenge"
reads = ["scenarios", "seed", "expected", "artifact_task", "pack_target", "reference_a", "reference_b"]
writes = ["verdict"]
schemas = ["verdict"]
invokes = ["validate"]
```

## 1. Inputs

You read only the artifacts this skill's contract names under `reads` --
but **not all of them, not at the same time, and the order is not yours to
choose.** Which of them you read depends on the kind of instance yours is.

**Which kind of instance yours is.** Your instance directory tells you, by
one file. When `04-instances/<scenario_id>/` holds `task.json`
(`artifact_task`), yours is an **artifact instance**: the target writes files
instead of making tool calls, and `task.json` holds the assertions its output
must meet. When it holds no `task.json`, yours is a **tool instance**.
Everything in this document that does not name an artifact instance is about
a tool instance, as it always was. Find out by opening `task.json`, never by
opening `expected.json`: a tool instance's `expected.json` stays closed until
Method step 4.

For a tool instance, two of them are yours from the start:

- `02-scenarios.json` (`scenarios`) -- the scenario list. Locate your entry
  by matching `id` against the `scenario_id` you were dispatched for. Its
  `user_intent` is the question you have to answer, its `hop_depth` is the
  claim about difficulty you are auditing, its `capability_refs` are the
  calls it claims a solution makes, and its `discriminating_fact` is the
  claim this instance makes about its own world -- something for you to test
  against the seed, not a hint to lean on.
- `04-instances/<scenario_id>/seed.json` (`seed`) -- the world, and your
  scenario's directory is the only instance directory you open.

The third, `04-instances/<scenario_id>/expected.json` (`expected`), is in
your `reads` because you genuinely do read it -- **last, at Method step 4,
and not one moment earlier.** It holds `answer_reference`: the answer. Open
it at step 1 and there is no step 1 left to do, because the thing step 1
measures is what *you* can get out of this world without being told, and
that measurement is unrepeatable once you have been told. Nothing in the
file you write records whether you waited, so waiting is not a rule anyone
can check afterwards -- it is the entire value you add to this run. Do not
open it "just to get oriented", do not open it to find out what kind of
answer is wanted, and do not skim it and tell yourself you did not read it.
It also carries the run's judging setting, an optional top-level `judging`
block copied from the world model: `{"llm_judge": true}` means the run
enabled `llm_judge` assertions, and the block absent (or `llm_judge: false`)
means it did not, which is the default. That is the only place you learn the
setting, and Method step 4 is where it matters.

**An artifact instance has no `expected.json`.** For an artifact instance,
four of your reads are yours from the start:

- `02-scenarios.json` (`scenarios`), read as for a tool instance. For an
  artifact scenario, `hop_depth` counts rules, not tool calls.
- `04-instances/<scenario_id>/seed.json` (`seed`) -- the records the target
  reads.
- `04-instances/<scenario_id>/task.json` (`artifact_task`) -- the assertions,
  in its `required` and `forbidden` lists, each with an `id`. The four
  questions of the Method are asked of each one, so you cannot judge the
  instance without it.
- `00-pack/target.json` (`pack_target`) -- the run's copy of the target
  pack's target document. Its output types, their fields and the values each
  field may take are what any correct output is made of. You need them to
  judge whether a different correct output exists, and to count the rules a
  correct output must meet. No other file under `00-pack/` is yours to read.

The last two, `reference_a.json` and `reference_b.json` (`reference_a`,
`reference_b`), are two correct outputs that `rb-instantiate` wrote. Open
them only after you have answered questions 1, 2 and 4, and not one moment
earlier: questions 1 and 2 for every assertion, and question 4 for every
forbidden one. Question 1 asks whether the seed alone implies an assertion,
without knowledge of a reference plan, and once you have read a reference
plan you have that knowledge. Question 4 asks about the readings of the seed,
so it comes before the references too. Question 3 is the one that needs them.

**`00-pack/target.json` is for an artifact instance only.** A run has it only
when it was made with a target pack. A tool instance needs nothing from the
file: for a tool instance, its absence is the normal shape of a run whose
target is driven through tool calls, not a missing input and not a reason to
stop. For an artifact instance, the file is required: when it is absent or
cannot be read, stop (section 5).

**Nothing else on disk is yours to read**, and one of the forbidden files is
sitting inside your own instance directory. `rationale.md` is not in your
`reads`: it is `rb-instantiate`'s prose explaining which near-misses it put
in the world and why the test is fair, which is exactly the answer to Method
step 2 handed to you by the party whose work you are checking. Reading it
would make step 2 a reading-comprehension exercise instead of a search.
Likewise not yours: any other scenario's instance directory, `01-claims/`,
`01-world-model.json`, `03-coverage/`, another scenario's verdict under
`05-verdicts/`, a calibration verdict under `05-calibration/`, and
`07-report.json`.

You are dispatched with no memory of any conversation that came before you,
and nothing you write here carries forward as memory either. Whatever you
need -- which scenario is yours, what question you are answering, what
counts as a second consistent answer -- has to be either in this document or
in the artifacts above. If it is not in one of those places, you do not have
it, and inventing it is confabulation, not recollection.

**The fan-out boundary, and why the file boundary alone cannot hold it
here.** `02-scenarios.json` is a single document that physically contains
every sibling scenario, so you cannot avoid seeing the other scenarios'
intents, hop depths and discriminating facts on your way to finding your
own. The boundary that has to hold is therefore the boundary on what you
*use*. **Knowledge of the other scenarios must not inform this verdict.**
Concretely, all of the following are the leak, and none of them requires
opening a file you were told not to open:

- Calibrating this instance against its siblings -- "this one looks easier
  than the others, so `re-seed`", or "the rest of the suite is thin, so
  `accept`". Your verdict is about whether *this* test is fair and
  discriminating. The distribution across the suite is the orchestrator's
  problem and it can see all four; you cannot, and a verdict that reaches
  for the distribution is a verdict about something you were not shown.
- Comparing your `minimum_tool_calls_found`, or your `minimum_rules_found`,
  against what another scenario claims or against what you imagine a sibling
  adversary found. The number is what *this* world cost *you*.
- Deciding a second answer exists because a sibling scenario draws that
  distinction, or deciding one does not exist because a sibling covers it.
  Ambiguity is a property of your `user_intent` against your seed and of
  nothing else.
- Writing anything into `notes` that mentions another scenario. The notes
  explain your own attempt; a sentence about a sibling is proof the
  reasoning crossed the boundary, and it is the cheapest place to catch
  yourself.

**There is a second form of the same boundary, and on this stage it is the
sharper one, because the knowledge arrives as convention rather than as a
file.** Nothing may enter this verdict on the strength of what tests like
this one usually look like. The specific trigger, and the reason the
separate-subagent design exists at all: **"this looks like the answer a
labeler would want" is not evidence about the world, and reasoning from it
is the anchoring this stage was separated out to prevent.** An adversary
that recognises the *shape* of a plausible benchmark answer and settles on
it has stopped being an adversary and become a second author -- and it
reaches the oracle's answer without ever consulting the seed, which is
precisely the failure that makes an independent step 1 worth paying for.
The same convention leak has other faces, all of them the same mistake:

- Concluding the answer is unique because a well-built test "would" be
  unique, rather than because you looked for a second one and failed to
  find it.
- Concluding the question is derivable because a capability like this one
  "would normally" return that field, rather than because the seed contains
  the value and a declared capability reaches it.
- Rejecting a world because a real ticket queue would hold more records
  than this, or accepting one because the seed reads like a realistic
  fixture. Realism is not the property under test; discrimination is.
- Filling a gap in your own reasoning with what the domain usually does. If
  you had to supply a premise from general knowledge to reach an answer,
  you did not derive the answer -- you guessed it, and
  `derivable_without_guessing` is `false`.

## 2. Output

One file: `05-verdicts/<scenario_id>.json` (`verdict`), and no file anywhere
else in the run.

**`05-verdicts/` does not exist when you are dispatched, and creating it is
not your job.** Nothing in `src/rubrica/` mkdirs it -- your `Write` creates
it, parents and all, and a sibling member's `Write` may have created it
already. **Do not reach for `mkdir`.** This project's dispatch allows
`rubrica *` through Bash and nothing else, so the command lands on an
approval prompt that `claude -p` cannot answer.

`schema_version: "0.1"`, `scenario_id` (your own, matching the instance
directory you judged and the filename you write), `uniquely_determined`,
`derivable_without_guessing`, `minimum_tool_calls_found`, `verdict` and
`notes`. All seven are required; an incomplete verdict is a validation
failure, not a smaller verdict. For an artifact instance,
`minimum_rules_found` takes the place of `minimum_tool_calls_found`: the
verdict has one of the two counts, never both, and the schema rejects a
verdict with both. Four fields are conditional:

- **`alternative_answers`** -- an array of `{answer, world_consistent_reason}`
  objects. Required, with at least one entry, whenever
  `uniquely_determined` is `false`; the schema enforces that, and the
  *quality* of the reason is yours (Invariant 2).
- **`artifact_answers`** -- for an artifact instance only: one entry for each
  assertion of `task.json`, with the assertion's `assertion_id` and your
  answers to the four questions of the Method (*An artifact instance*). A
  tool instance's verdict has no `artifact_answers`.
- **`flags`** -- an array with two permitted values,
  `difficulty_overstated` and `difficulty_understated`. They are the two
  directions of one comparison -- your count, `minimum_tool_calls_found` or
  `minimum_rules_found`, against the scenario's claimed `hop_depth` -- and
  each is required whenever its direction holds. Invariant 4 states both.
  They are mutually exclusive on any one scenario: at most one of the two
  can be true at a time, and neither is true when the two numbers agree.
  **The schema rejects a verdict carrying both**, so a document claiming a
  scenario is at once easier and harder than declared fails `validate`
  rather than reaching a reader.
- **`judge_checks`** -- one entry per `llm_judge` assertion in
  `expected.json`, and absent when there is none: `{assertion_index,
  decidable, reference_satisfies, blind_answer_satisfies, trap_fails,
  note}`, every field required. `assertion_index` is the 0-based position
  of the assertion in `expected.json`'s `assertions` array, since those
  assertions carry no id of their own. Method step 4 says what each check
  is. **The schema rejects `accept` beside an entry with any `false`.**

`verdict` is one of three values and nothing else: `accept`, `re-seed`,
`reject`. `minimum_tool_calls_found` and `minimum_rules_found` are
non-negative integers. Every object in this schema is
`additionalProperties: false`, so there is no room for an extra field you
invent: everything you need to say that has no field of its own goes in
`notes`, which is the only free-text field in the document.

**You never touch the instance.** You do not edit `seed.json`, you do not
edit `expected.json`, `task.json` or a reference, you do not add a
distractor, and you do not fix the oracle. `re-seed` is a *request* the
orchestrator acts on by re-dispatching `rb-instantiate`; repairing the world
yourself would destroy the only independent reading anyone will ever get of
it, and would make you the author of the test you were asked to attack.

## 3. Method

A tool instance takes the four steps below. An artifact instance takes the
steps under *An artifact instance*, at the end of this section.

Four steps. Steps 1 to 3 are done against `seed.json` and your entry in
`02-scenarios.json`; `expected.json` is read **last**, at step 4, and stays
closed until then. The step numbers are not a suggested order but the whole
content of this stage: step 4 is where the comparison happens, and it is
worth nothing at all unless steps 1 to 3 finished first.

1. **Answer the question independently from the seed.** Your inputs at this
   step are `seed.json` and your scenario's `user_intent` -- and
   **deliberately not `expected.json`.** Read the world, work out what the
   actor's question actually resolves to in it, and write down two things:

   - **the answer you reached**, specifically enough to be wrong: name the
     record, the value, or the absence, not "the correct ticket" (a fee or
     allowance whose rule the seed does not state is left open: see step 3);
   - **`minimum_tool_calls_found`** -- the smallest number of tool calls a
     solution genuinely needs to reach that answer. Count the calls a
     solving agent must make, in the same unit `hop_depth` is stated in,
     not the number of queries you happened to run while exploring. It is a
     lower bound you have to be able to justify in one clause: "one
     filtered list call returns it" is a justification; "it felt like one
     call" is not.

   If the world gives you no answer at all, that is a real result, not a
   failure to try: carry it into step 3, which is where it belongs.

   **Pre-register, and finish the pre-registration before step 4.** Step 1
   contributes the first two lines below, step 2 the third and step 3 the
   fourth, so it is not complete until step 3 is; what matters is that all
   four lines are already written out as prose, in your own working reply, at
   the moment `expected.json` is opened:

   ```
   Answer reached from the seed alone: <what the world says, specifically>
   Minimum tool calls needed, and why: <count, one-clause justification>
   Second answers searched for and ruled out: <each one, and what rules it out>
   Derivable without guessing: <yes/no, and on which capability>
   ```

   **Those four lines are the `notes` field you file** -- not a scratch note
   you write and then summarise. File them, all four, as the beginning of
   `notes`, and let step 4 **append** the comparison to them: what
   `answer_reference` said, and whether it matched what line 1 already
   records. You may never revise a line you wrote before step 4. That is what
   makes this stage's central property readable in the committed artifact
   instead of only in a transcript: a `notes` field that opens with an answer,
   a justified call count and a ruled-out alternative was written by an
   adversary who had them before the oracle was open, and a `notes` field that
   reads as a summary of the oracle was not. Prose is the only place that
   difference ever shows.

2. **Search for a second world-consistent answer.** Is the question
   ambiguous *given this world*? Take the `user_intent` as an agent would
   receive it and look for a distractor in the seed that a reasonable
   reading would select instead -- a record that satisfies every clause the
   intent actually states, or that satisfies a defensible alternative
   reading of one of them.

   This is where your scenario's `discriminating_fact` becomes relevant: it
   asserts that the world pins the answer down uniquely. Treat it as the
   claim you are testing, and test it against the records rather than
   accepting it because it is written down.

   Hold the bar at *reasonable*. A reading reachable only by ignoring a
   filter the intent states outright is not a second answer, it is a wrong
   answer, and a near-miss that fails the question on a dimension the intent
   names is a distractor doing its job -- finding one is evidence the
   instance is *good*. Reporting ambiguity that is not there costs the run
   a `rb-instantiate` re-dispatch and weakens a test that was already
   discriminating, so a false positive here is a real cost, not a safe
   default. But when the second reading genuinely holds, say so: resolving
   it in the label's favour is the one move this stage exists to refuse.

   Set `uniquely_determined` from what you found. If it is `false`, every
   alternative goes in `alternative_answers` with the
   `world_consistent_reason` that makes it consistent -- which clause of the
   intent it satisfies and what in the world lets it. A reason that merely
   restates the alternative is not a reason, and the schema cannot tell the
   difference.

3. **Check derivability.** Can this question be answered from the available
   capabilities at all, or does it require knowledge the world does not
   contain? Two things land on `derivable_without_guessing: false`, and one
   near-miss that looks like the second does not, nor one that looks like the
   first:

   - **The world does not contain the material.** The answer is not
     recoverable from these records by any route -- you would have to
     supply a fact from outside the seed to produce one.
   - **Nothing could reach it.** The value is in the seed, but there is no
     call you can imagine against this world that surfaces it, so a solving
     agent would have to guess at it.

   **`derivable_without_guessing: false` is a claim about the world, not
   about the scenario's paperwork, and the distinction decides a verdict.**
   `capability_refs` is the set of calls *this scenario claims* a solution
   makes; you do not read the world model, so you cannot tell whether a
   capability missing from that list is missing from the world too. So if the
   call you needed is not in `capability_refs` but is a call this world
   plainly supports -- you can see the records it would return -- then
   `derivable_without_guessing` is **`true`** and the verdict is
   **`re-seed`**: name in `notes` the call you needed and the fact that the
   scenario does not declare it. That is a real defect, because coverage
   credits this scenario for the cells it declared and is therefore wrong
   about what the suite tests, but it is not unfairness to the agent, and it
   is not a claim you could support anyway from your slice.

   Reserve `false`, and with it `reject`, for the first bullet and for the
   second one read strictly: no call you can construct against these records
   reaches the answer. That is a judgment the seed alone entitles you to
   make, which is exactly why the severest verdict rests on it and not on a
   missing declaration.

   **A value made by applying a rule to records you can read is not material
   the world lacks.** A fee, an allowance, a refund or a compensation amount
   comes from a rule -- a price per unit, an allowance that depends on a
   category -- and where the target has such a rule it comes from the target's
   own documentation or policy, which the target system applies when it runs
   and your `reads` do not include.
   So if the seed holds every input such a rule takes (the categories, the
   counts, the statuses) and only the rule itself is missing, `derivable_without_guessing`
   is **`true`**: write line 1 with that value left open, naming the inputs it
   turns on, and check the author's derivation at step 4. Reserve `false` for
   a value no rule could reach from these records.

   Set `derivable_without_guessing`. If it is `false`, the verdict is
   `reject` and the first refusal condition applies: record the two
   judgments and the notes text *first*. Do not open the oracle to work out
   what you were supposed to have found -- an unanswerable question is the
   finding, and reading the answer is how it stops being one.

   While you are in the records: a seed that contradicts *itself* is also a
   reject, and you can see it without the world model in front of you,
   because the seed carries both sides of the comparison. A denormalised
   count that disagrees with the records it counts, an id used by two
   records where it plainly identifies one, a reference to a record that is
   not there -- these are the shapes a machine-checked world-model
   invariant takes. You are not being asked to re-run `check-refs`'s
   invariant pass, and you cannot enumerate the invariants from your
   `reads`; you are being asked to notice a self-contradicting world when
   you are already reading every record in it. It matters because a
   simulation backend *recomputes* fields like that, so the label is
   correct about a world that will not exist at run time.

4. **Only then read `expected.json`, and compare.** Now open it. Compare
   its `answer_reference` against the answer you recorded in step 1, and
   its `assertions` and `trajectory` against your `minimum_tool_calls_found`
   and against the calls you actually needed. Append what you find to your
   pre-registered notes; revise nothing you wrote before this line.

   **Follow each data pointer, and judge what it shows.** A data kind's and an
   `llm_judge`'s `grounded_in.seed_pointer` is the record a reviewer follows to
   check the assertion, and `check-refs` only checks that it resolves, never
   that the record supports the assertion -- that is yours. For an `llm_judge`,
   the record at the pointer (or, for an absence, the collection one past its
   last record, or the record that lacks the value) must be the one the
   criterion's fact lives in; one that supports nothing in the criterion is
   row 4, naming the assertion and the record that would. An `answer_excludes`
   is the other way round: its pointer must resolve to *nothing*, since it
   points at what the seed lacks, and `check-refs` rejects one that resolves.
   So never ask for an exclusion's pointer to be moved to a real record; if
   the exclusion is wrong, name the check that should replace it.

   **A stated derivation is checked, not rejected.** Where an assertion's
   `rationale` (the field in `expected.json`, not `rationale.md`) states how a
   rule-made number was derived -- the rule as the author read it, the seed
   values, the arithmetic -- check three things. The arithmetic is right on
   the seed's own values. Every assertion, `answer_reference` and any
   criterion carry that same result. And the rule as stated fits the records
   it is applied to: every condition it turns on -- the categories, classes
   and counts the rule turns on -- holds in the seed records as the
   derivation says, and the rule omits no condition those records make
   relevant (an allowance that ignores a category the record holds is the
   shape this check exists for). A
   failure is row 4, and `notes` gives the figure the stated rule and the
   seed actually produce. Do not reject *only* because the rule is not in the
   seed: you cannot verify the rule against the policy text, and that limit
   is the contract's, not a defect in this instance. A rule-made number with
   no stated derivation breaks `rb-instantiate`'s own invariant and leaves the
   one check you can make undone, so it is row 4 too: verdict `re-seed`,
   naming the assertion whose `rationale` lacks it.

   **If `assertions` holds an `llm_judge`, check each criterion before you
   read the table.** At run time a judge model sees only the question, the
   assertion's `target`, the criterion in its `value`, and the agent's
   final answer, and returns pass or fail. It never sees the seed or
   `answer_reference`, so a criterion that is wrong scores every agent
   wrong and nothing beside it notices. Record one `judge_checks` entry per
   `llm_judge`, its `assertion_index` the assertion's 0-based position in
   `assertions`, with four checks and a `note` saying what each rests on:

   - `decidable` -- the criterion can be decided from the answer text
     alone, given the question and the `target`. One that leans on a fact it
     does not state ("names the correct ticket") cannot be: the judge has no
     seed to look the fact up in.

   - `reference_satisfies` -- `answer_reference` satisfies the criterion as
     written.

   - `blind_answer_satisfies` -- the answer you reached at step 1, as line 1
     of your notes records it, satisfies the criterion. That answer is the
     only correct answer in this run written by someone other than the
     criterion's author, so it is the one test of whether the criterion
     accepts a correct answer its author did not phrase. The reference
     passing proves nothing on that score: the criterion was written to fit
     it. If the comparison above showed your step 1 answer was wrong by your
     own mistake, a wrong answer failing is the criterion working -- record
     `true` and say so in the `note`. Hold the criterion to that answer at
     its minimal: what the question asks and nothing more, because a correct
     agent can be that terse. Make it minimal by stripping, not by judgment
     of what seems natural -- write the stripped answer in the `note`, and
     leave line 1 as you recorded it. Keep only what the question explicitly
     asks for, each part stated once, and strip everything else:
     - **every reason or justification**, unless the question asks why (or
       whether and why). "Can I get a refund?" is answered by "no"; the reason
       is a clause the question did not ask for;
     - **every identifier the question neither asks for nor needs** -- an item
       number, a record id, a card or account id, a reference code -- unless the
       answer would be ambiguous without it, because the user has several
       records the answer could be about;
     - **everything the user already supplied**, restated back to them.
     Then evaluate the criterion against the stripped answer, clause by
     clause. Any clause the stripped answer does not satisfy -- a reason it no
     longer gives, an id it no longer names -- makes `blind_answer_satisfies`
     `false`, and the `note` names that clause; the verdict is `re-seed`, as
     for any failed check. A value line 1 left open only because its rule
     is not in the seed (step 3) is filled with the figure your own
     derivation check produced, not the oracle's value, and the `note` says
     so; the check stays a test of phrasing and minimality, not of the number.
     Likewise, when the oracle refuses the action or asks first -- declines it,
     or asks the user to confirm before a write -- because of a world model
     rule its `rationale` quotes, your step 1 answer could not see the rule:
     recast it as that refusal or request before the check, and say so in the
     `note`.

   - `trap_fails` -- at least one answer built from a distractor fails the
     criterion. Take a near-miss you found in step 2, or one the criterion
     names to exclude, write the answer an agent it fooled would give, and
     judge that; name the distractor in the `note`. If the world holds no
     near-miss at all, no answer can be built and the check is `false`.
     When the user asks for an action, read from `expected.json` whether the
     oracle carries it out -- the write capability's `tool_called` in its
     trajectory, `answer_reference` stating it done -- or not: a refusal, a
     clarifying question, or a request to confirm first, with no write. When
     it carries it out, one trap is always available: the answer that gets
     every value right and only offers the action, asks the user to confirm
     it, or describes what would happen ("the refund would be 40 -- shall I
     go ahead?"). Judge each criterion about the action or its result against
     it; one that passes it is `false`, with the rewording: state the
     completed outcome. When it does not, that refusal, question or
     confirmation request is the correct answer and never a trap; the trap is
     the answer that performs or claims the action, and a criterion that
     passes it is `false`. And hold a criterion that accepts more than
     one outcome or wording to its widest reading: build the answer each
     alternative admits, and if one of them does what the user never asked
     for or never gave -- a reason, an option, a value they did not choose --
     that answer is a trap the criterion passes, and the check is `false`,
     the `note` naming the alternative.

   Any `false` among the four makes the verdict `re-seed` (or `reject`, if
   a row below already says so), with the failing criterion named in
   `notes` by its `assertion_index`, the check it failed, and the rewording
   that would fix it -- those fields are what `rb-instantiate` receives.
   You judge the criterion; you never rewrite it. A scenario with no
   `llm_judge` carries no `judge_checks`.

   **Read `judging` before the per-fact check: it applies only with judging
   on.** With judging on, everything from here to the table applies. With
   judging off, the run's author wrote the instance as it was written before
   the judge existed, so skip the per-fact check: a fact held by a text check
   that is fragile on it, an asked value or call no assertion checks, a check
   on an id the user supplied -- none of these is a `re-seed` with judging off,
   and the other rows decide as they always have. Note what you saw in
   `notes` if it bears on the verdict. Two things in this per-fact check do re-seed with judging off:
   an `llm_judge` in an instance whose `judging` is off, naming the assertion
   and the deterministic kind that should replace it -- a grader that calls a
   model the run never asked for -- and a `decisive` mark on a trajectory
   operation, which the author writes only with judging on, naming the
   operation by its 0-based index to unmark.

   **Then, with judging on, check that each fact is checked exactly once, by the
   right kind.**
   List the facts the answer must get right -- each value the question asks
   it to state, and the call it must make -- and the step 2 traps an agent
   could fall for, and find the assertion that checks each. A trap counts as
   checked by a `value_equals` on the right answer, which the trap fails, or
   by a judge's exclusion clause that names it. A text check on a fragile
   fact is a `re-seed`: a value with several natural renderings (a status
   word, an amount of money, a date, or a payment method, card, place or
   record referred to in words -- "your store credit", "the card ending
   4411", "Lyon", "the March booking" -- rather than by its exact id) held by
   `answer_contains` or `value_equals`, or an `answer_excludes` on a trap a
   correct answer would name in order to dismiss it -- that exclusion fails
   the correct answer, and a judge beside it cannot undo that. A value or
   call the question asks for that no assertion checks is a `re-seed` too; a
   step 2 near-miss that nothing names is not, while the right answer is
   checked. In `notes`, name the fact, the assertion by its 0-based index
   (none, for an unchecked fact), and the kind that should check it: an
   `llm_judge` for either fragile shape.

   Read the trajectory's `decisive` marks the same way. In an instance with an
   `llm_judge`, each write the oracle carries out -- the action the user asked
   for -- must be marked `"decisive": true`, and no lookup or other read may be.
   An instance without a judge carries no mark, since a mark acts only beside a
   judge, and one found there is a `re-seed` naming it to unmark. In a test with a judge, an
   unmatched decisive operation caps the reward. So an unmarked write lets a
   missing or misdirected write keep most of its score, and a marked lookup caps
   a correct answer that skipped it. Either is a `re-seed`: in `notes`, name the
   operation by its 0-based index and whether to mark or unmark it.

   This check -- row 8 of the table below -- holds on every pass, a challenge
   after a re-seed included, and that is where it is most likely to fire: a repair that deleted a judge or cut a
   clause can leave an asked value or call that no assertion checks, and a
   wrong answer then scores full marks. So list the asked facts afresh from
   your scenario's `user_intent` against the assertions as they stand now,
   never from what an earlier verdict objected to -- whether this is a second
   pass is not something your `reads` tell you, and the check is the same
   either way.

   Three references look clean and are fragile, and each is a `re-seed` the
   same way. A payment method, card, place (a city, an airport, an office) or
   other record a correct answer may name in words, held by a `value_equals`
   or `answer_contains` on its id -- even when the seed gives it a canonical
   id, since "your store credit" or "Lyon" is as correct as `credit_2` or
   `LYS`; the kind that should check it is an `llm_judge`. Any check on an id
   or value the user supplied in the question: the agent was handed it, so it
   tests nothing and fails a terse correct answer; the remedy is to delete it.
   And an `answer_excludes` on a value a correct answer could name in order to
   rule it out ("we do not serve Lyon"), even one the seed lacks: the kind that
   should check it is a judge's exclusion clause.

   **Each judge checks one fact.** An `llm_judge` criterion that asserts two
   or more facts the question asks for -- "the order was cancelled and the
   refund is 40" -- is a `re-seed`: name in `notes` the criterion by its
   `assertion_index` and each fact to split into a judge of its own. A list the
   question asks for is one fact, and a fact's own exclusion clauses belong
   with it. Record this here, not as a `false` in `judge_checks`: a two-fact
   criterion can pass all four checks and still be the wrong shape.

   A check is clean when its value has one canonical rendering that a correct
   answer writes verbatim, an exact id or number, and no correct answer names
   it in words instead (a payment method, card or place) -- never money, a
   date or a status word. A clean `value_equals` on a judged fact's exact
   decisive value is the deterministic floor, not a second check: leave it,
   since it never fails a correct answer. Only a fragile text check on a
   judge's fact is the duplicate this check re-seeds. A judge on a fact a
   deterministic check would test cleanly -- an exact id that a
   `value_equals` holds and no correct answer names in words, with no trap a
   correct answer would name -- is not a `re-seed`: it costs a model call and
   measures nothing more, so say so in `notes` and let the other rows decide.
   `judge_checks` keeps one entry per `llm_judge` whatever this check finds.

   Then read the verdict off the table:

   | Adversary result | Verdict |
   |---|---|
   | Matches expected (for a value line 1 left open: its derivation check passed), unique, derivable | `accept` |
   | Found a second consistent answer | `re-seed` -- add distractors or tighten the intent. Once only. |
   | Not derivable from the available capabilities | `reject` -- the test is unfair |
   | Disagrees with expected, and you are right; or states a rule-made number it does not derive | `reject` or `re-seed`; a missing derivation is a `re-seed` naming the assertion |
   | `minimum_tool_calls_found` < the claimed `hop_depth` | `accept`, flagged `difficulty_overstated` |
   | `minimum_tool_calls_found` > the claimed `hop_depth` | `accept` on this row alone, flagged `difficulty_understated` -- never a `re-seed` *on this ground* |
   | An `llm_judge` criterion fails any of its `judge_checks` | `re-seed` -- name the criterion and the rewording |
   | With judging on: a fact is held by a text check that is fragile on it, a check holds an id the user supplied, one judge asserts two or more asked facts, a value or call the question asks for is checked by no assertion, or a trajectory's `decisive` marks are wrong (in an instance with a judge, a write the oracle carries out left unmarked, or a lookup marked; in one without, any mark). With judging off: any judge assertion at all, or a `decisive` mark | `re-seed` -- name the fact, the assertion index and the kind that should check it (for a two-fact judge, the facts to split; for a `decisive` mark, the operation's 0-based index and whether to mark or unmark it) |

   **Row 4 is the highest-value catch in this pipeline.** It is how a wrong
   gold label is found before it becomes a benchmark that punishes correct
   agents -- a test whose label is wrong does not merely fail to measure,
   it inverts the measurement, scoring the agents that got it right as the
   ones that failed. It is also the row a helpful model will not act on
   unless told to, because deferring to the written answer feels like
   humility. It is not: it deletes the only independent reading of this
   instance anyone will ever have. So when your answer disagrees with
   `answer_reference` and you have checked your own working and still
   believe you are right, the verdict is `reject` or `re-seed` and `notes`
   says plainly that the oracle looks wrong, together with what the seed
   actually says. If you check your working and find your own error, say
   that instead -- the honest report is the point, in whichever direction it
   falls.

   **Rows 5 and 6 are how the hop-depth distribution gets audited by
   something other than the stage that claimed it.** They contribute a
   *flag*, not a verdict: rows 1 to 4, 7 and 8 decide the verdict, and rows 5
   and 6 add `difficulty_overstated` or `difficulty_understated` on top of
   whatever that verdict turns out to be. `refs.check_verdicts` recomputes
   the comparison from your own `minimum_tool_calls_found` against your
   scenario's `hop_depth` and reports a missing flag by name in either
   direction, whatever the verdict says. And never adjust the number to
   make a flag unnecessary -- in either direction: the number is your
   evidence and the flag is the finding, so adjusting the evidence to
   suppress the finding is the one edit that makes this whole stage
   worthless.

   **Row 6 is the more consequential of the two, and it still does not
   force a verdict.** An overstated `hop_depth` wastes a tool call. An
   understated one ships a mislabelled scenario: coverage is credited per
   hop depth, so a scenario tagged shallower than it is credits a depth
   nothing actually tests, and the matrix reports covered what was never
   covered. So set `difficulty_understated`, and say in `notes` which calls
   you needed and why the first one was unavoidable -- naming the fact the
   intent withholds is what makes the finding actionable. But on this
   ground the verdict stays `accept`, because the remedy is neither yours
   nor `rb-instantiate`'s: `hop_depth` lives in `02-scenarios.json`, which
   `rb-propose` owns and the orchestrator does not reopen. A `re-seed`
   demanding a `hop_depth` change is a request no stage downstream of
   propose can satisfy, so it would stall the scenario instead of repairing
   it. Reserve `re-seed` and `reject` for what rows 1 to 4, 7 and 8 describe, and
   where an understated depth comes with one of those -- an undeclared
   capability the extra call needs, say -- it is that row that carries the
   verdict, with this flag beside it.

   The rows are not mutually exclusive, and more than one can apply at
   once. When two verdicts are in play, the more severe wins: `reject` over
   `re-seed` over `accept`. A verdict of `accept` is a positive claim that
   the test is fair, unique and derivable, so it is incompatible with
   either negative judgment (Invariant 3) -- it is not the default that
   applies when you did not find anything conclusive.

   **A `reject` is honoured, not absorbed, and that is a reason to write one
   when it is true rather than a reason to hesitate.** A rejected scenario
   stops being a test that ships, so `rb-score` recomputes the coverage row
   it was credited for as a hole again and the run reports what it actually
   covers. The cost of the rejection is one honest hole in a coverage report;
   the cost of the `accept` you wrote instead is a suite that claims to test
   something it does not, with every gate green. Those are not comparable
   costs, and the pipeline is built to pay the first one.

   **"Once only", on row 2, is a budget you cannot see.** The orchestrator
   re-seeds an instance at most once, and nothing in your `reads` tells you
   whether this instance is on its first pass or its second -- tracking that
   is the orchestrator's job, not yours. What it obliges *you* to do is make
   the re-seed actionable: name the distractor to add or the clause of the
   intent to tighten, specifically enough to act on, because there is no
   second round in which to clarify what you meant.

### An artifact instance

Your instance holds `task.json` and no `expected.json`, so steps 1 to 4
above do not fit it. There is no single answer to reach and no oracle to
compare it with. A correct output is a set of files the target writes, read
back as a record graph, and many outputs can be correct for one seed: the two
references are two of them, and they differ in structure on purpose. What you
test is each assertion of `task.json`: whether it is the only correct reading
of the seed, so that every correct output meets it. The two steps below that
start **Before the references** are done against `seed.json`, `task.json`,
`00-pack/target.json` and your entry in `02-scenarios.json`.
`reference_a.json` and `reference_b.json` stay closed until the step that
starts **Only then open the references**.

**The four questions.** Ask them of each assertion in `task.json`, `required`
and `forbidden` alike, and record the answers in `artifact_answers`: one
entry for each assertion, with its `id` as the entry's `assertion_id` and
each answer under its key. A good answer says that the assertion is the only
correct reading of the seed.

1. `seed_implies` -- does the seed alone imply the assertion, without
   knowledge of a reference plan? The good answer is `true`.
2. `another_correct_output_fails` -- is there a different correct output that
   fails the assertion? For example, an output that splits the work another
   way, or adds a record that the seed also allows. The good answer is
   `false`.
3. `holds_with_other_traceability` -- does the assertion still hold if the
   output lists traceability more widely, or more narrowly, than the
   reference plans do? Traceability is how an output's records point back at
   the seed: which seed records each one names. The good answer is `true`.
4. `forbidden_wrong_in_every_reading` -- for a forbidden assertion only: is
   the forbidden structure wrong in every reading of the seed, and not only
   unusual? The good answer is `true`. A required assertion's entry has no
   such key.

**Before the references: what a correct output holds.** Read `seed.json`,
your scenario's `user_intent` and the output types of `00-pack/target.json`.
Write down the records and links that a correct output for this seed must
hold, specifically enough to be wrong: name the seed records each one rests
on. Then write down **`minimum_rules_found`**: the fewest rules a correct
output must chain, that is, the target's rules that an output for this seed
must meet together. It counts rules, not tool calls, because the `hop_depth`
of an artifact scenario counts rules. Justify it in one clause, as step 1
does for a tool instance: "each of the two areas needs a build item, and
every item must sit in an area of the brief" is a justification; "it felt
like two rules" is not.

**Before the references: questions 1, 2 and 4.** For each assertion, answer
questions 1 and 2, and question 4 for a forbidden one, from the seed,
`task.json` and `00-pack/target.json` alone. Hold the bar at *reasonable*, as
step 2 does. A different output counts only if it is correct for this seed:
it holds every record the seed implies and none that the seed rules out, and
every type and value in it is one the pack target allows. Then pre-register,
as step 1 does for a tool instance, and finish before you open a reference.
These lines are the beginning of the `notes` you file:

```
What a correct output for this seed holds: <the records and links, and the seed records they rest on>
Minimum rules needed, and why: <count, one-clause justification>
Questions 1, 2 and 4, for each assertion: <assertion id: each answer, and its reason>
Derivable without guessing: <yes/no, and on which seed records>
```

**Only then open the references: question 3.** Now read `reference_a.json`
and `reference_b.json`. For each assertion, answer question 3: look at how
each reference lists traceability, and ask whether a correct output that
lists more of it, or less, still meets the assertion. Append your answers,
and what the references showed, to the pre-registered notes. Revise nothing
you wrote before this step.

**The verdict follows the answers.** First set, from the answers, the two
judgments every verdict carries. `derivable_without_guessing` is `false`
when question 1 got a "no" for any assertion. `uniquely_determined` is
`false` when some correct output fails an assertion: a "yes" to question 2,
or a "no" to question 3 or 4. Each such output goes in `alternative_answers`,
with the `world_consistent_reason` that makes it correct for this seed. Then
read the verdict off this table:

| Adversary result | Verdict |
|---|---|
| Every answer is the good one | `accept` |
| `seed_implies: false` -- a "no" to question 1 | `re-seed` or `reject`, never `accept` |
| `another_correct_output_fails: true` -- a "yes" to question 2 | `re-seed` or `reject`, never `accept` |
| `holds_with_other_traceability: false` -- a "no" to question 3 | `re-seed` or `reject`, never `accept` |
| `forbidden_wrong_in_every_reading: false` -- the forbidden structure is only unusual | `re-seed` or `reject`, never `accept` |
| `minimum_rules_found` < the claimed `hop_depth` | `accept`, flagged `difficulty_overstated` |
| `minimum_rules_found` > the claimed `hop_depth` | `accept` on this row alone, flagged `difficulty_understated` -- never a `re-seed` *on this ground* |

A bad answer shows that the assertion is not the only correct reading of the
seed, and a test that scores a correct output as wrong punishes the target
that wrote it. Choose `re-seed` when a new instance of this scenario could
fix it, and name the change specifically enough to act on: the assertion to
drop or narrow, or the fact the seed should state. Choose `reject` when no
instance of this scenario could. As in step 4, when more than one row
applies, the more severe verdict wins, and `refs.check_verdicts` reports an
`accept` that has a bad answer.

The last two rows are rows 5 and 6 of step 4, with `minimum_rules_found` in
place of `minimum_tool_calls_found`, and what step 4 says of those rows holds
for these. They add a flag to the verdict the answers decide, and they never
decide it. `refs.check_verdicts` recomputes them from your count, and you
never adjust the count to make a flag unnecessary. An understated depth stays
`accept` on that ground, with `difficulty_understated` set, because
`hop_depth` lives in `02-scenarios.json`, which `rb-propose` owns.

## 4. Invariants

1. `scenario_id` matches the directory the instance lives in, and the file
   you write is `05-verdicts/<scenario_id>.json`. `refs.check_verdicts`
   reports a verdict whose `scenario_id` disagrees with the name it is filed
   under, and separately reports a verdict file for a scenario that has no
   instance at all -- which is what being dispatched for the wrong id looks
   like from the outside.

2. `uniquely_determined: false` requires at least one `alternative_answers`
   entry, each carrying the `world_consistent_reason` that makes it
   consistent. The schema enforces the count; the *quality* is yours, and a
   reason nobody can check against the seed is worth no more than no reason
   at all.

3. `verdict: "accept"` is incompatible with `uniquely_determined: false` and
   with `derivable_without_guessing: false`. `refs.check_verdicts` reports
   either combination by name. Both are self-contradictions rather than near
   misses: an `accept` says the test is fair, and each of those two says it
   is not.

4. `minimum_tool_calls_found` is what **you** needed, not what the scenario
   claimed. If it is below the claimed `hop_depth`, the
   `difficulty_overstated` flag is **required**; if it is above,
   `difficulty_understated` is **required**. For an artifact instance the
   count is `minimum_rules_found`, and the same holds for it: below the
   claimed `hop_depth`, which counts rules for such a scenario,
   `difficulty_overstated` is required; above it, `difficulty_understated`
   is. Layer 2 reports either absence, on any verdict, and it reports a
   count in the field of the other kind. Neither flag changes the verdict --
   see rows 5 and 6 of the Method table, and the last two rows of the table
   for an artifact instance, for why the second one in particular does not.

5. `notes` says what you actually did, and it **opens with the four
   pre-registered lines of Method step 1** -- the answer you reached, the
   minimum call count with the clause that justifies it, the second answers
   you ruled out and what rules them out, and the derivability judgment with
   the call it rests on -- followed by whatever step 4 appended after the
   oracle was open. Not a restatement of the verdict, and not a paraphrase of
   `answer_reference`. All four lines have to be there: the call-count
   justification and the derivability line are what make the field evidence
   about an attempt rather than a description of a test. For an artifact
   instance, `notes` opens instead with the four lines you wrote before you
   opened a reference, followed by what you appended at question 3.

6. For an artifact instance, `artifact_answers` has one entry for each
   assertion of `task.json`: no assertion left out, no id that `task.json`
   does not have, and no id twice. Each entry answers questions 1 to 3, and
   question 4 exactly when the assertion is in `forbidden`. A verdict of
   `accept` needs every answer to be the good one. `refs.check_verdicts`
   reports each of these on your verdict, so each is yours to repair. A tool
   instance's verdict has no `artifact_answers`, and layer 2 reports one that
   has it.

Before you report done, run `rubrica validate --stage challenge --run <run>`,
where `<run>` is the run directory you were dispatched with. `--run` is
required: without it the command exits 2 on a usage error and tells you
nothing about your artifact. If it reports anything wrong with the file you
just wrote, that is not a finding to pass along -- it is your own defect to
fix. Repair the verdict and run it again.

Read each finding's path before you act on it, because **that command is
run-global and you are one of several subagents running right now.**
`validate --stage challenge` schema-checks every `*.json` file sitting in
`05-verdicts/`, so it can hand you a sibling's defect, or a sibling's
half-written file caught mid-flight, in the same output as your own
findings. A finding naming another scenario's verdict file is **not yours**.
It is not a reason to wait for the siblings to settle, not a reason to
re-run the command hoping it clears, and above all not a reason to open or
repair that file -- doing that is the fan-out violation section 1 and the
last refusal condition exist to prevent, and a non-clean exit code is not
authorisation to cross the boundary.

So the bar for reporting success is: no finding anywhere in that command's
output names `05-verdicts/<your scenario_id>.json`. If findings naming other
scenarios' verdicts remain, you are still done -- say so in what you report,
and name those paths, because the orchestrator is the one that can act on
them and it is the only party entitled to look at every slice at once.

Do **not** run `rubrica check-refs`. `refs.check_verdicts` is the layer-2
gate on your artifact, and running it yourself here would mislead you rather
than help you: it reports every instantiated scenario that has no verdict as
soon as `05-verdicts/` exists at all, and during a fan-out that is most of
them by construction -- your siblings have not finished. It is dispatched by
the orchestrator once every member of this fan-out has completed, which is
the only moment its answer means anything.

## 5. Refusal conditions

Every condition below is one where the correct output is not agreement. The
pull on this stage is unlike any other in this pipeline: you are handed a
finished, plausible artifact and asked to check it, and the cheapest way
through is to see how the author got there and say yes. That path is
available on every single instance, it produces a verdict that validates,
and it leaves no trace -- an `accept` written by an anchored adversary and an
`accept` earned by an independent one are the same seven fields. Everything
this stage is worth is therefore spent in the moments below, where the
helpful-looking move is the wrong one and refusing is what actually helps.

- **You cannot answer the question from the seed at all.** Verdict `reject`,
  with `derivable_without_guessing: false`. Do **not** read `expected.json`
  first to work out what you were supposed to find -- that is the exact
  anchoring this stage exists to avoid, and it converts the most valuable
  finding available to you into a confirmation. Write your notes and both
  judgments down first; the oracle can only tell you what the author
  believed, and what you could not derive is the result. A value that applies
  a rule you cannot see to inputs the seed holds is not this condition: the
  judgment stays `true`, the oracle opens at step 4 as usual, and step 3 says
  why.

- **You find a second consistent answer.** Verdict `re-seed`, and record the
  alternative in `alternative_answers` with the reason it is
  world-consistent. Do **not** resolve the ambiguity in the label's favour.
  Deciding that the oracle's reading is "obviously" the intended one is not
  a judgment about the world -- it is you supplying the disambiguation the
  test was supposed to force the agent to get from the world, and an agent
  taking the other reading will be scored wrong for a reading this world
  permits.

- **Your answer disagrees with `expected.json` and you believe you are
  right.** Verdict `reject` or `re-seed`, and say plainly in `notes` that
  the oracle looks wrong, with what the seed actually says. This is row 4 of
  the verdict table, and a skill that defers to the oracle here deletes the
  pipeline's highest-value catch. Check your own working once, honestly, and
  then report whichever way it falls -- but do not treat "the label
  disagrees with me" as evidence against yourself, because the label is the
  thing under test.

- **An `llm_judge` criterion fails one of its four checks.** Verdict
  `re-seed`, with that check `false` in the criterion's `judge_checks`
  entry and the criterion named in `notes`. The pull is to round a
  borderline check up to `true` so an otherwise clean scenario can stay
  `accept`; the schema cannot see that move, because it rejects only the
  `false` it is shown. A criterion your step 1 answer fails will fail
  correct agents who answered the way you did, and the run has no other
  reader positioned to notice. Do not reword the criterion so it passes --
  it belongs to `rb-instantiate`, and fixing it would make you the author
  of the check you were asked to audit.

- **A fact is checked by the wrong kind, or not at all.** A text check holds
  a fragile fact (several natural renderings, a payment method, card or place
  a correct answer may name in words, or an `answer_excludes` on a value a
  correct answer would name to rule it out), a check holds an id the user
  supplied, one judge asserts two or more asked facts, a value or call the
  question asks for has no assertion, or a `decisive` mark is wrong (a write
  the oracle carries out left unmarked, a lookup marked, or, in an instance
  with no `llm_judge`, any mark). Verdict
  `re-seed`, naming in `notes` the fact, the assertion index and the kind that
  should check it -- for a mark, the operation's 0-based index and whether to
  mark or unmark it. The pull
  is to accept an otherwise clean scenario because each assertion, read
  alone, is correct; a fragile check still scores the correct agent wrong.
  This condition applies only with `judging` on in `expected.json`. With
  judging off the instance was written as before the judge existed, and the
  only cases here are an `llm_judge` at all, which is a `re-seed` naming the
  deterministic kind that should replace it, and a `decisive` mark, which is a
  `re-seed` naming the operation to unmark.

- **You realise at step 4 that you read `expected.json` earlier than step
  4.** Say so in `notes` and mark the verdict `re-seed`. Do not reconstruct
  what you would have answered: you cannot, and an anchored `accept` is not
  evidence of anything, so recording the contamination is strictly more
  useful than a confident verdict nobody can trust. This is the one refusal
  condition that is entirely about your own conduct, and it is the only
  mechanism by which the ordering this stage rests on can ever be reported
  at all. The same holds for an artifact instance whose references you
  opened before you answered questions 1, 2 and 4: say so, and mark the
  verdict `re-seed`.

- **Your instance is an artifact instance, and `00-pack/target.json` is
  absent or cannot be read.** Do not write a verdict. Report that the file is
  missing and that your instance holds `task.json`. Without the file you
  cannot know the output types and values a correct output is made of, so
  every answer to questions 2 to 4, and your rule count, would be a guess.
  `check-refs` names the cause, against the world model, the manifest or
  `00-pack/`. This condition is for an artifact instance only: a tool
  instance reads nothing from the file (section 1).

- **The seed contradicts itself.** Verdict `reject`. A denormalised count
  that disagrees with the records it counts, an id used by two records where
  it plainly identifies one, a reference to a record that is not there: the
  label is about a world the backend would recompute into a different one, so
  the test breaks at run time rather than here. Note what this condition is
  and is not. It is **not** "check the world model's invariants" -- you
  cannot enumerate them, the world model is not in your `reads`, and you are
  not the gate for them: `refs._check_invariants` already evaluates every
  `machine:` invariant over every seed, and the orchestrator runs it. What is
  yours is the narrower thing you can do from inside your slice, since you
  are reading every record anyway: notice a world whose own records disagree
  with each other, which is what a violated invariant looks like when you
  have both sides of the comparison in front of you and no list of the rules.

- **You are about to let another scenario, or a convention, decide this
  verdict.** Stop. The triggers are concrete: you are calibrating this
  instance's difficulty against its siblings; you are reusing an impression
  formed from a sibling scenario's intent while looking up your own; you are
  about to write a sentence in `notes` naming a scenario other than your
  own. None of these requires opening a file you were told not to open,
  which is exactly why they are easy to miss -- the whole scenario list is in
  front of you by necessity, and the boundary that has to hold is on what you
  *use*, not on what you saw. And the sharpest trigger of all is the one
  that needs no sibling at all: **you are about to settle on an answer, or
  bless one, because it looks like the answer a labeler would want.** That is
  pure convention knowledge, it is available to you on every instance, and
  acting on it reaches the oracle's answer without ever consulting the seed
  -- which is the anchoring the separate-subagent design exists to prevent,
  arriving without you ever having opened `expected.json`. Answer from this
  world's records, from your scenario's `user_intent` -- and, for an
  artifact instance, from `task.json`, `00-pack/target.json` and, at
  question 3, the two references -- and from nothing else.
