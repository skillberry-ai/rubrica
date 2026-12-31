---
name: rb-instantiate
description: Build one scenario's seed world -- distractors first, so no agent can pass it by reading back the only matching record -- then derive that world's oracle from the seed rather than the other way round, and record which near-misses exist so a reviewer can judge the test's fairness.
---

# rb-instantiate

You are one member of `rb-instantiate`'s fan-out: the orchestrator dispatches
you once per active scenario, and you were dispatched to build exactly one of
them -- the one whose `scenario_id` you were told -- into a seed world, an
oracle, and a note explaining why the test is fair. Sibling subagents are
doing the same thing, right now, for other scenarios, and none of you will
ever see another's output.

This stage and `rb-challenge` are the two that decide whether the suite is
worth running; everything before them is bookkeeping by comparison. The
reason sits in the seed you are about to write. A world containing exactly
one record that matches the question makes the task passable by any agent
that calls the API once and reads back the only row -- it will score full
marks, the label will be correct, both gates will be green, and the test will
have measured nothing. What separates a test from a formality is the set of
near-misses you deliberately put in the world beside the answer. That set is
yours to invent and nobody downstream can supply it for you.

## Contract

```toml
stage = "instantiate"
reads = [
  "world_model", "scenarios", "pack_target",
  "seed", "artifact_task", "reference_a", "reference_b", "rationale",
]
writes = ["seed", "expected", "rationale", "artifact_task", "reference_a", "reference_b"]
schemas = ["seed", "expected"]
invokes = ["validate", "check-refs"]
```

## 1. Inputs

You read exactly the artifacts this skill's contract declares under `reads`:
`01-world-model.json` (`world_model`), `02-scenarios.json` (`scenarios`), and,
only when your scenario is an artifact scenario, `00-pack/target.json`
(`pack_target`). The other names in `reads` are your own instance's files, and
you read them as input only in a fix, the one fix of your task after gate 4
(section 3, *The one fix after gate 4*): `seed.json` (`seed`), `task.json`
(`artifact_task`), `reference_a.json` (`reference_a`), `reference_b.json`
(`reference_b`) and `rationale.md` (`rationale`). On any other dispatch there is
no earlier instance on disk for you to read (below). The world model is frozen
input -- its `entities` with their `collection` names, `fields`, field `type`s
and `invariants`, and its `capabilities` with their ids, `params` and
`outcome_classes`, are the entire universe your seed may be built out of, and
you never amend any of it. Nothing else on disk is yours to read: not a claims
file under `01-claims/`, not a coverage report under `03-coverage/`, not a
verdict under `05-verdicts/` or `05-calibration/`, not `07-trials.json`, a file
under `07-trials/` or anything under `07-fixes/`, and -- this one matters most,
see below -- not another scenario's instance directory under `04-instances/`.

Your slice is one scenario and the one directory you write into. Locate your
entry in `02-scenarios.json`'s `scenarios` array by matching `id` against the
`scenario_id` you were dispatched for. That entry -- its `goal_id`,
`actor_id`, `user_intent`, `hop_depth`, `capability_refs`, and above all its
`discriminating_fact` -- is your specification. Its `status` should be
`active`; anything else means stop and report the dispatch rather than
instantiating it anyway. Two of the other statuses are the ones
`refs.check_instances` reports an instance for, and both can reach you
through a dispatch mistake. `proposed` means `rb-score` has not ruled on the
scenario at all. `duplicate` means it ruled the scenario *out* -- folded into
another scenario that carries the same test, usually with the same or a
near-identical `discriminating_fact`, which is exactly what makes it look
instantiable when you read it, and makes it the likelier of the two to slip
through. Neither is yours to build, and the fold in particular is not
something to second-guess by building it anyway because the fact reads fine.
(A `rejected` scenario is a third case the gate tolerates, because that is
what a scenario `rb-challenge` threw out *after* it was instantiated looks
like -- but it is still not one to build a fresh instance for, and being
handed one is a dispatch mistake to report the same way.)

**Which kind of scenario yours is.** Look up each capability that your
scenario's `capability_refs` names in the world model's `capabilities`, and
read its `binding`. When every one of them has `binding.kind` `"artifact"`,
yours is an **artifact scenario**: the target writes files, an artifact
verifier scores them, and you write a task and two reference plans for it
instead of an oracle (section 2). When none of them is artifact-bound, yours
is a **tool scenario** -- a binding with no `kind` is a tool binding -- and
everything in this document that does not name an artifact scenario is about
it, as it always was. A scenario that names an artifact-bound capability
beside one that is not is neither kind, and which files its instance holds is
not known; section 5 says what to do.

**`00-pack/target.json` is for an artifact scenario only.** It is the run's
copy of the target pack's target document, and a run has it only when the run
was made with a target pack. For an artifact scenario it is the source of
every type and value name your instance may use: its `main_type`, and its
`artifact_types`. A type whose `role` is `input` lists under `records` the
seed collections the target reads, each with its `required` and `optional`
fields. Every other type is an output type, one the target writes, with its
`required_fields`, its `enums` and `values` (the values a field may take), its
`vocabulary_fields` and its `list_fields`. No other file under `00-pack/` is
yours to read. A tool scenario needs nothing from the file: for a tool
scenario, its absence is the normal shape of a run whose target is driven
through tool calls, not a missing input and not a reason to stop. For an
artifact scenario, the file is required: when it is absent or cannot be read,
stop (section 5).

You are dispatched with no memory of any conversation that came before you,
and nothing you write here carries forward as memory either. Whatever you
need -- which scenario is yours, what a `discriminating_fact` obliges you to
make true, what a distractor is -- has to be either in this document, in the
files you just read, or in a notice the orchestrator appended to *this*
dispatch. If it is not in one of those places, you do not have it, and inventing
it is confabulation, not recollection.

More than one kind of notice can arrive. A bounded repair appends a gate's
findings verbatim -- `validate`'s, `check-refs`', or, for an artifact scenario,
`calibrate`'s -- and a `re-seed` re-dispatch appends the adversary's reading of
the instance you wrote, and those two are not alternatives to each other. The
fix notice is the third kind: the dispatch for the one fix of your task after
gate 4 appends the `task_defect` rulings the fix answers, with each cause's
evidence from `07-trials.json` (section 3, *The one fix after gate 4*). The fix
notice comes alone, and section 5 says what to do when another notice comes
beside it. Read
whatever is there; outside a fix nothing obliges the orchestrator to send
exactly one thing, and nothing licenses you to act on a notice that did not
arrive.

**A `re-seed` re-dispatch.** If `rb-challenge` judged your scenario `re-seed`,
the orchestrator dispatches you again for that same scenario, once, with the
verdict's **`alternative_answers` and its `notes`** quoted into your prompt. That
appended text is legitimate input, and it is the only channel it could arrive on
-- `05-verdicts/` is not in your `reads`, so a member that treats the notice as
something it was not supposed to see makes the re-dispatch a no-op. It does not
widen your `reads` and it is not a conclusion to defer to.

**Read which of the two shapes you were handed, because they are different
defects.** `alternative_answers` is populated when the adversary found a
**second answer consistent with the seed you wrote** -- a named, specific
failure of the uniqueness requirement stated below. It arrives *empty* for the
other cases `rb-challenge` re-seeds on, where the defect is not ambiguity at
all: a call it needed that your scenario never declared, an oracle it believes is
wrong, or its own self-reported anchoring. In those the `notes` carry the entire
reason, and the reason is what you act on.

**Your earlier instance is not on disk, except in a fix, and outside a fix it
is not yours to read.** Before a `re-seed` re-dispatch, or a calibration repair,
the dispatcher moves the files you wrote last time out of your instance
directory and keeps them aside, somewhere your dispatch cannot open:
`seed.json`, `expected.json` and `rationale.md`, or for an artifact scenario
`seed.json`, `task.json`, `reference_a.json`, `reference_b.json` and
`rationale.md`. So your directory is empty, as it was on your first dispatch. Do
not go looking for the earlier files, and do not try to remember them -- you
have no memory of writing them. What you build the new instance from, and how,
is the last part of section 3, *Re-seeding* and *Repairing from calibration
findings*. In a fix, nothing is moved aside: your instance is on disk as it was
when the fix started, and you read it and change it where it is (section 3,
*The one fix after gate 4*).

**The fan-out boundary, and why the file boundary alone cannot hold it
here.** In an earlier fan-out stage, isolation is mostly a matter of which
files a subagent opens. Here it is not, because `02-scenarios.json` is a
single document that physically contains every sibling scenario: you cannot
avoid seeing the other scenarios' titles, intents and discriminating facts on
your way to finding your own entry. So the boundary that actually has to hold
is the boundary on what you *use*. **Knowledge of the other scenarios must
not inform this seed.** Concretely, all of the following are the leak, and
none of them requires opening a file you were told not to:

- Building your world so that it would also serve, or deliberately would not
  serve, a sibling scenario's question -- coordinating the seeds.
- Reusing a sibling's record ids, entity values or summaries so the suite
  "looks consistent". Each seed is a separate world. Consistency across
  seeds is not a property anything in this pipeline wants, and reaching for
  it is you optimising a whole you were deliberately not given.
- Choosing a distractor because a sibling scenario tests that distinction,
  or omitting one for the same reason. Your distractor set answers to your
  own `discriminating_fact` and to nothing else.
- Writing anything into `rationale.md` that mentions another scenario. The
  rationale explains your world to a reviewer; a sentence about a sibling is
  proof the reasoning crossed the boundary, and it is the cheapest place to
  catch yourself.

There is a second form of the same boundary, and it is subtler because the
knowledge arrives as convention rather than as a file. Nothing may enter your
seed or your oracle on the strength of what systems like this one usually do.
If you find yourself seeding a record because a real ticket queue would
"normally" have one, or characterising a value as the typical or expected one
for a field, you are importing a premise no artifact you may read
established. Build from what the world model declares, and from the fact your
scenario names.

**What you may and may not check a value against, stated exactly, because
getting this wrong has cost real work.** The world model declares field
*names* and field *types* and nothing else about a field: `entity.fields` and
`capability.params` are both closed objects carrying a name and a type (and
`required`), with no enum, no domain and no examples anywhere. So:

- **The concrete values in your seed are yours to invent, and every one of
  them is synthetic by construction.** There is no artifact in this run that
  says what a real value of any field is -- claims are not in your `reads`,
  and the world model never carried value domains in the first place. A
  concrete value in your scenario's `discriminating_fact` is likewise a
  *prescription to you about what to build*, never an assertion about the
  target. Do not look for a way to ground a value against evidence: there is
  none, and treating the absence as a problem is how a stage ends up writing
  a vaguer world than the fact it was handed.
- **The structure of your seed is checked, exactly and mechanically.** Every
  collection must be one some entity declares; every record must carry every
  declared field of that entity, no undeclared field, and the declared type
  for each; every `machine:` invariant must hold over the whole seed; and the
  scenario's `discriminating_fact` must be true of the world you build, and
  uniquely so. That is where your care belongs. For an artifact scenario, the
  pack's input types take the entities' place, and section 3 says how.

The tell that separates the two is field *names*, not field values. A record
carrying a `priority` or a `created_at` because a plausible, realistic ticket
fixture would have one is a record with an undeclared field, and seed
conformance rejects it -- correctly, because a simulation backend would drop
or recompute a field nobody declared, and a label resting on it would break
at run time. Inventing the *value* of a declared field is your job; inventing
the field is not.

## 2. Output

For a tool scenario, three files, all under your own instance directory
`04-instances/<scenario_id>/`, and no file anywhere else in the run:
`seed.json`, `expected.json` and `rationale.md`. For an artifact scenario, five
files under that same directory, and no file anywhere else: `seed.json`,
`task.json`, `reference_a.json`, `reference_b.json` and `rationale.md`. The end
of this section describes the three that only an artifact instance has.

**Neither `04-instances/` nor your own `04-instances/<scenario_id>/` exists
when you are dispatched, except in a fix, and creating either is not your
job.** Nothing in `src/rubrica/` mkdirs them -- your `Write` creates both,
parents and all.
**Do not reach for `mkdir`.** This project's dispatch allows `rubrica *`
through Bash and nothing else, so the command lands on an approval prompt
that `claude -p` cannot answer.

**`seed.json` (`seed`)** -- the world. `schema_version: "0.1"` and a
`collections` object mapping a collection name to an array of records. Its
schema constrains only that envelope on purpose: the real shape of a seed
comes from the world model's entities, so the collection names, the field
names, the types and the invariants are checked by `check-refs` against the
world model rather than by the schema. A seed that passes
`validate --stage instantiate` has been checked for almost nothing; do not
read that pass as a verdict on your world.

**`expected.json` (`expected`)** -- the oracle. `schema_version: "0.1"`,
`scenario_id` (your own, matching the directory you are writing into),
`discriminating_fact`, `answer_reference`, `assertions` (at least one),
`trajectory`, and `completion`. All seven are required; an incomplete oracle
is a validation failure, not a smaller oracle.

Each assertion carries `kind`, `value` and `rationale`, plus exactly one of
`grounded_in` or `capability_id` according to its family (Method step 5).
Each branch of that schema is a closed object, so an assertion carrying the
wrong one of the two fails validation per assertion rather than being read
charitably. `target` is optional and is a label for a reader; it is not
matched against anything. A trajectory kind's `value` is required by the
schema but is never scored -- write something a human reading the packet can
use, not a placeholder.

`trajectory` is `{match, operations}`. Each operation names a `capability_id`
and the `args` a solution would call it with; `match` is `subset`,
`exact-set`, or `exact-sequence`. Prefer `subset` unless the scenario is
genuinely about the shape of the call sequence: under the other two modes a
single extra exploratory call scores the whole trajectory component `0.0`,
which measures tidiness rather than capability. Note where argument matching
actually lives -- a `tool_called` assertion is emitted without argument
constraints, so if the test depends on the agent calling a capability *with
particular arguments*, that belongs in an operation's `args`.

`completion` is `{status, nonempty_answer}`, and `status` is about **the
agent's own run**, not about your scenario's outcome class. It is the gate on
whether the agent finished and answered at all. A scenario built on an
error-shaped or absence-shaped outcome class still expects the agent to
complete normally and report what it found, so `status: "ok"` with
`nonempty_answer: true` is almost always right; `error` says the run itself
is expected to fail, which is a different and much rarer claim.

**`rationale.md` (`rationale`)** -- prose for a human. Which distractors are
in the seed and why each one is a near-miss; which single dimension separates
the answer from each of them; and anything about the world a reviewer would
otherwise have to reverse-engineer to decide whether the test is fair. No
schema gates this file and no automated check reads it, which is exactly why
it is in this skill's `writes`: it exists because this document requires it,
or it does not exist at all.

**An artifact scenario's instance.** Its `seed.json` has the envelope above,
but its collections hold records of the pack's input types, not of the world
model's entities (section 3, *An artifact scenario*). It has no
`expected.json`. It holds these three files instead:

- **`task.json` (`artifact_task`)** -- the task the artifact verifier scores
  the target's output against: `contract: "rubrica-artifact/v1"`, `task_id`,
  `vocabulary`, `required` and `forbidden`, and no other key. `task_id` is your
  own scenario's id, the same string as the name of your instance directory.
- **`reference_a.json` and `reference_b.json` (`reference_a`, `reference_b`)**
  -- two reference plans: two correct outputs for your seed, each a record
  graph (`contract: "rubrica-graph/v1"`) as the target's parser would read back
  the files the target writes.

`validate --stage instantiate` checks the seed's envelope and none of these
three. `check-refs` checks all four against `00-pack/target.json`: the seed by
the input types, the task and the references by the artifact verifier's own
rules, and the task by the rules section 3 states for it. An `expected.json` in
an artifact instance is a `check-refs` finding.

## 3. Method

Six steps, and the order of operations *is* the method. Each step depends on
the one before it, and the two orderings that matter most are the distractor
design coming *before* the seed, and the answer being read *out of* the
finished seed rather than written first. A stage that reorders these produces
artifacts that validate and mean nothing.

1. **Restate the `discriminating_fact` as a decision problem.** Write down,
   for yourself, what the agent must actually determine, and what it could
   plausibly get wrong. "Which deployment is unhealthy" is not yet a decision
   problem; "the agent must compare a count against a stated threshold, and a
   record sitting one below that threshold reads identically unless the number
   is actually looked at" is. This restatement is what the next step is built
   from: the wrong answers you can name here are the distractors you owe the
   seed.

   The example is deliberately not in the shape of your own scenario: it is
   there to show what a decision problem looks like, not to hand you one.
   Derive yours from your `discriminating_fact`, whatever shape that turns out
   to have.

   If the fact admits no wrong answer -- if any world you can imagine makes it
   true -- stop here and report it. That is the first refusal condition in
   section 5, and it is cheaper now than after you have built a world around
   an unfalsifiable label.

2. **Design the distractor set.** This is the step a naive generator skips,
   and skipping it is how an all-pass suite happens. A world containing
   exactly one failing job makes "find the failing job" passable by any agent
   that calls the API once and reads back the only row: the answer is
   recoverable without doing any of the reasoning the scenario exists to
   probe. Name each near-miss explicitly before you write any record:

   - one record that matches the question on every dimension **but one**, so
     an agent that drops a single filter answers wrongly;
   - one that matches but falls outside the relevant window or scope, so
     ordering, recency or containment has to be applied rather than assumed;
   - one whose description or summary reads superficially like the answer's,
     so a text-similarity shortcut lands on the wrong record.

   Not every scenario can carry all three, and a distractor forced in against
   the scenario's own logic is worse than one left out. But a seed with no
   near-miss at all is a finished defect, and it is the single most likely
   defect this stage produces.

   **The distractor set -- not `hop_depth` -- is what actually sets
   difficulty.** A `hop_depth` of three across a world where each hop has
   exactly one candidate is three trivial lookups in a row. A single hop
   against four near-misses is a real test. Treat the scenario's `hop_depth`
   as a description of the path a solution takes, which it is, and never as
   the dial that makes the task hard.

   An absence-shaped scenario needs this step *more* than a success-shaped
   one, not less. The distractors are what a fabricating agent would reach
   for -- neighbouring records, near ids, plausible material sitting next to
   the hole -- and a world where nothing plausible is available has not
   tested whether the agent fabricates, only that it had nothing to
   fabricate from.

3. **Seed the world, respecting the world model's invariants.** Now write
   `seed.json`: the answer's record, every distractor you named, and whatever
   else the fact requires to be unambiguous -- and nothing beyond that, since
   every extra record is another thing whose consistency you have to hold.
   Every collection is one an entity declares; every record carries exactly
   the declared fields, at the declared types.

   Then check the invariants, entity by entity, before you go on. A seed that
   violates a `machine:` invariant is not merely unrealistic. A simulation
   backend *recomputes* those fields, so the content you authored silently
   changes underneath the label: a denormalised count you wrote by hand gets
   recomputed from the records you actually attached, and your oracle is now
   correct about a world that no longer exists. The failure is invisible in
   your own output -- the seed you wrote and the oracle you derived agree
   perfectly with each other -- which is why `check-refs` evaluates every
   `machine:` invariant over the seed, and why running it yourself, as
   section 4 requires, is not a formality here.

   An invariant recorded as `prose:` rather than `machine:` is not checked by
   anything. It still binds you; it is simply your own responsibility.

4. **Derive the reference answer from the seed.** Read the answer out of the
   world you just built: query the seed the way the scenario's actor would,
   follow the hops the scenario claims, and write down what that yields. Then
   write it into `answer_reference` as a sentence a person holding the seed
   could check -- naming the specific record or value, not "the correct
   ticket".

   **Never write the answer first and hope the world agrees.** It is the most
   common way a generated benchmark acquires a label that is true of nothing,
   and it is invisible afterwards: an answer authored independently of the
   seed and an answer derived from it look identical on the page. If deriving
   the answer produces something other than what you expected when you wrote
   the fact down, the seed is what you built and the derived answer is the
   truth -- either fix the seed deliberately and re-derive, or report that
   the fact cannot be realised, but do not paper over the disagreement by
   writing the answer you meant.

   While you are here, confirm the answer is *unique*: exactly one record or
   value satisfies the question, and each distractor fails it for a reason
   you can state in one clause. Two records satisfying the question is an
   ambiguous label, and a reviewer will reject it.

5. **Write the assertions, with `grounded_in` pointers, negatives included.**
   The vocabulary is **closed** -- these five kinds and no others:
   `answer_contains`, `answer_excludes`, `value_equals`, `tool_called`,
   `tool_not_called`. A skill cannot invent a kind. Adding one is a human
   change to the verifier, `src/rubrica/suite/verify.py`; an invented kind
   scores as failed and neither schema catches it, because the *shape* of the
   assertion is perfectly fine.

   Grounding differs by family, and the two rules are not interchangeable:

   - A **data kind** -- `answer_contains`, `answer_excludes`, `value_equals`
     -- carries `grounded_in.seed_pointer`, a JSON Pointer into your own
     seed, and **no** `capability_id`.
   - A **trajectory kind** -- `tool_called`, `tool_not_called` -- carries
     `capability_id` and **no** `grounded_in`. A JSON pointer into seed data
     would be meaningless for it: there is no value in the seed that a call
     having happened corresponds to.

   For `answer_contains` the pointer must resolve to a value containing the
   asserted `value`; for `value_equals` the pointer must resolve to a value
   whose rendering *equals* it exactly. Prefer `value_equals` for an id or a
   count: it requires the answer to carry the token delimited, so a
   near-miss id that merely contains the right digits does not satisfy it.

   **Use `answer_contains` only for a literal a correct answer must contain
   verbatim** -- an id, a number, a name, a value you seeded. Never use it for
   a descriptive phrase ("is blocked by the payment check", "was escalated to
   support"): the verifier checks for that exact substring, ignoring case and
   nothing else, so a correct answer that says the same thing in other words
   fails it, and the test then marks a right answer wrong. If the fact you
   want to check is a description, assert the literal it turns on -- the
   status value, the record id, the name -- and leave the wording to the
   agent.

   **`answer_excludes` inverts the check.** Its pointer must resolve to
   *nothing* -- the seed must not contain what the assertion says it lacks,
   and the gate reports an exclusion whose pointer resolves to a real value
   with "the seed does contain what the assertion claims it lacks". Ground it
   in the absence itself -- most naturally a position in a collection the
   seed does not fill, one past its last record, or a related record that
   genuinely does not exist. Do **not** manufacture an absence by leaving a
   declared field out of a record: Invariant 2 requires every declared field
   to be present, so that trades a satisfied exclusion for a seed-conformance
   finding. This is what
   makes a log-does-not-say test both expressible and verifiable, and it has
   a consequence worth stating exactly, because the gate cannot state it for
   you: **that rule is about the pointer, not about the string.** `check-refs`
   resolves the `seed_pointer` and nothing else, so an exclusion whose *value*
   does appear elsewhere in the seed still passes layer 2 as long as its
   pointer resolves to nothing -- and in an absence-shaped scenario the excluded
   string very often is somewhere in the seed, because every plausible near-miss
   is in the seed by construction. Nothing mechanical will stop you, which is
   exactly why this one is yours: excluding a near-miss that really exists marks
   an agent wrong for an answer that is *correct and more informative* than the
   reference -- "nothing in this queue is blocked; the one record here is X, and
   it is open" -- and a test that punishes the better answer has measured
   nothing. Exclude the fabrication the absence invites, not the neighbour the
   seed legitimately holds. To rule out a near-miss that does exist, use
   `value_equals` on the right answer instead -- it requires the delimited
   correct token, which a near-miss fails -- and say in the assertion's
   `rationale` which near-miss you meant to rule out, since the pointer alone
   cannot show a reader whether an absence was deliberate or a broken pointer.

   Three rules constrain which capability you may name, in an assertion or in
   a trajectory operation. **First:** every `tool_called`, and every
   `trajectory.operations[]` entry, must name a
   capability the scenario declared in its own `capability_refs`: coverage
   credits the scenario for the cells it declared, so an instance exercising
   an undeclared capability makes coverage confidently wrong about what this
   suite tests. `tool_not_called` is exempt -- forbidding a call to a
   capability the scenario never claimed is exactly what that kind is for.

   **Second:** read that exemption narrowly. It exempts `tool_not_called` from the
   `capability_refs` rule and from nothing else: the capability it names must
   still be one the **world model declares**, because the gate reports
   `no such capability` for any trajectory-kind assertion, exclusions
   included. So an exclusion may name a capability outside your scenario's
   own cells, but never a plausible-sounding capability id you made up.

   **Third**, and this is the one neither of your own two gates can see: every
   capability you name must declare a `binding` in the world model, because
   `emit` turns a
   `capability_id` into a real tool call through `binding.tool` and
   `binding.fixed_args`. A capability with no binding passes both
   `validate --stage instantiate` and `check-refs` and then refuses to
   package at `emit`, with "declares no binding, so it cannot be turned into
   a tool call". If the capability your scenario needs has no binding, that
   is a world-model defect to report, not something to work around by
   naming a different capability that happens to have one. These three rules
   are about the capabilities an `expected.json` names, so they are a tool
   scenario's rules. An artifact scenario's instance names no capability at
   all: its task selects the records the target writes, not tool calls
   (*An artifact scenario*, below).

   **An absence-shaped scenario must carry at least one assertion a refusal
   cannot satisfy.** This is not a style preference. The scorer awards a
   point for an exclusion that is satisfied *by absence*, which is
   deliberate -- it makes a fabrication trap a positively scored item -- but
   it means an agent that answers "I do not have enough information" collects
   every `answer_excludes` in the task for free. So every absence-shaped
   oracle also needs a `tool_called`, or a positive `answer_contains` on
   something the seed genuinely does contain: something an agent that
   answered nothing and called nothing cannot get. Measured on the toy
   world, the weak baseline scores 0.4 on each absence-shaped task and 0.0
   on the others, and what keeps it under `smoke.WEAK_BASELINE_CEILING` --
   the health check that says a suite a do-nothing agent can pass is not
   measuring anything -- is precisely the `tool_called` each absence task
   also carries. Drop it and that signal disappears for exactly the class of
   test that most needs it.

6. **Record the rationale.** Write `rationale.md`: which distractors are in
   the seed, why each is a near-miss, and what single dimension separates it
   from the answer. Its purpose is to let a reviewer judge whether the test is
   fair *without reverse-engineering the seed* -- and a reviewer who has to
   reconstruct your reasoning from records will usually approve a world that
   should have been rejected. Nothing gates this file, so it is only ever as
   good as you choose to make it. Keep it about your own world: a rationale
   that mentions another scenario is the fan-out leak section 1 describes.

**An artifact scenario.** When every capability your scenario names is
artifact-bound (section 1), the target writes files, not tool calls, and the six
steps above still hold in the same order, but three of them write different
files. For an artifact scenario, you write `task.json`, `reference_a.json` and
`reference_b.json` beside `seed.json` in your instance directory, with
`rationale.md`, and you do not write `expected.json`. The task takes the
oracle's role, and `check-refs` reports an `expected.json` in an artifact
instance. So none of the rules above about what `expected.json` holds applies:
not `answer_reference`, not the assertion kinds of steps 4 and 5, not
`seed_pointer` or `capability_id`, not the trajectory, and not the three rules
on which capability to name. Steps 1, 2 and 6 hold as written. In step 2, a
near-miss is a seed record that a plan which ignores one of the scenario's rules
would handle wrongly, so the task can tell that plan from a correct one.

**Step 3: the seed holds records of the pack's input types.** It has the same
envelope, `schema_version` and `collections`, but its collections are not the
world model's entities. Each collection is one that an input type of
`00-pack/target.json` declares under its `records`, and each record carries every
field that collection lists as `required`, may carry a field it lists as
`optional`, and carries no other field. `check-refs` checks exactly that, against
the pack and not against the world model. An input type names its fields only,
with no type for them, so no field type is checked, and no `machine:` invariant
applies, since invariants belong to entities. The seed is what the target reads
-- the brief a user would give it -- so put the near-misses of step 2 into it, as
records of those collections.

**Step 4: two reference plans, read out of the seed.** Instead of
`answer_reference`, write two correct outputs of the target for this seed:
`reference_a.json` and `reference_b.json`. Each is a record graph --
`contract: "rubrica-graph/v1"`, `records`, `edges`, `problems` (empty) and
`complete` (true) -- as the target's parser would read back the files the target
writes. A record has a `type`, an `id`, its `fields` and the `file` it sits in;
an edge has a `from` and a `to`, which are record ids, and a `kind`. Every
record's `type` is an output type of the pack, since a reference is a plan the
target writes. Every record carries its type's `required_fields`, each value of
an `enums` field is one that the field lists, and each value of a
`vocabulary_fields` field is one that the task's `vocabulary` allows. Derive both
plans from the finished seed, as step 4 derives an answer: what a correct target
writes for this brief, never a plan written first with a seed built to fit it.

**The two references differ in structure.** Make them two different plans: a
different number of records, or a different grouping of the same work into
records -- one record split into two, two merged into one, a record attached
through a different edge. Two references that differ only in wording -- other
names, other ids, other text in the same fields -- do not count, because they
test one plan twice. Two are needed because one plan cannot show that the task
accepts more than one correct output, and `calibrate` requires the task to score
each of them 1.0. When the scenario allows one structure only, as an exempt
scenario may, vary instead the value of a field that the task leaves free, such
as an `enums` field that no assertion selects on, and say so in `rationale.md`.

**Step 5: the task.** Instead of the assertions of `expected.json`, write
`task.json`: `contract: "rubrica-artifact/v1"`, `task_id`, `vocabulary`,
`required` and `forbidden`, and no other key. Set `task_id` to your scenario's
id: the `scenario_id` you were dispatched for, which is also the name of your
instance directory. `check-refs` reports any other `task_id`, or none, at
`/task_id`.

Each assertion in `required` and `forbidden` has an `id`, a `weight` (a number,
0 or more), a `kind`, a `rationale`, and the parameters of its kind. A part of
an `all_of` has only its `kind` and the parameters of that kind. The kinds are the artifact
verifier's own, and that list is closed too: `count` (`select`, `min`, `max`),
`every` (`select`, `field`, `any_of`, `quantifier`), `distinct_values`
(`select`, `field`, `min`), `reach` (`from`, `to`, `via`, `path`,
`from_quantifier`, `to_quantifier`), `differ` (`a`, `b`) and `all_of` (`of`). A
selector picks records of one `type`, the pack's `main_type` when it names none,
by `where`, `not_where`, `has`, `lacks` and `reached_by`, and its `type` is an
output type, since a task selects records that the target writes. A `required`
assertion states what every correct plan for this seed has, and a `forbidden`
one states a structure that is wrong in every reading of the seed, not one that
is only unusual. Both references hold every required assertion and no forbidden
one. `vocabulary` maps an output type and one of its `vocabulary_fields` to the
values a plan may use there, and each of those values is one the seed holds.

**Every literal in the task is grounded**, so the task never asks for a value
that a plan could only guess. A literal is a value an assertion compares a field
with: each value of a selector's `where` and `not_where` (one value, or each
element of a list), each element of its `has` and `lacks`, and each element of
an `every` assertion's `any_of`, in every selector, each `reached_by.from` and
each part of an `all_of` included. Counts and weights are not literals. Write
each literal as an object with a `value` and exactly one of two keys, `seed` or
`schema`, and no other key:

- `{"value": "north", "seed": "/areas/0/name"}` grounds the value in the seed.
  `seed` is a JSON Pointer that starts inside the seed's `collections`, not at
  the seed's root, so this one reads `collections["areas"][0]["name"]`. It must
  resolve to a value equal to `value`, not to an object or a list.
- `{"value": "build", "schema": "kind"}` grounds the value in the pack.
  `schema` names the field the literal sits under, and `value` is one of the
  values the pack allows for that field on the selector's type: the type's
  `enums` for the field, or its `values`.

Values are compared as the verifier compares them, so `true` never equals `1`. A
bare value such as `"north"` is not grounded, and `check-refs` reports it at the
literal's pointer, as it reports a pointer that does not resolve and a value the
pack does not allow. A value that is in neither the seed nor the pack is one a
plan could only guess: when the scenario needs one, put it into a declared field
of a seed record, and ground the literal there.

**What `calibrate` checks after `rb-challenge`.** It scores your two references
and a fixed set of probes with the verifier, and holds each score to a fixed
limit. Each reference must score 1.0. The probes must score low: no files
(`empty`), a plan that says almost nothing (`mute`), a plan that only restates
the seed (`echo`, which is not run for an exempt scenario or when the pack has
no echo), `reference_a` with every forbidden structure added (`fabricate`,
which must also score no more than `mute`), and `reference_a` with one required
assertion made false (`wrong_<id>`, one for each required assertion, which must
score below 1.0). So write the required assertions about what only a correct
plan for this seed has -- the records and links that reading the seed gives --
and give the forbidden ones enough weight that a plan with every wrong
structure in it scores no more than one that says almost nothing.

**Re-seeding.** On a `re-seed` re-dispatch you build a fresh instance, not a
repaired one. The earlier seed was moved aside before you were dispatched (section
1), so there is nothing to edit. Build the new seed, `expected.json` and
`rationale.md` from what a first pass has -- the world model and your scenario --
plus the verdict text appended to this prompt, by running the six steps above
again from step 1, with that verdict text as one more input. For an artifact
scenario, build its new seed, `task.json`, both references and `rationale.md`
the same way, from those inputs and `00-pack/target.json`.

Change the world, not the question. Given alternative answers, treat each one as a
near-miss you owe the new world: design it into step 2's distractor set so that, in
the seed you build, each alternative answer the verdict names is plainly *wrong* --
a distractor that fails the question for a reason you can state in one clause --
and not merely less attractive than the answer. Then, in step 4, check each of
them against the finished seed the way you check every other distractor. A
near-miss that is still a correct answer is the defect; a near-miss that is now
incorrect is a distractor, which is what you wanted in the first place.

Given only a reason -- `alternative_answers` empty, the `notes` carrying the whole
of it -- act on it the same way: build the new world so the thing the reason names
no longer holds. An oracle the adversary derived differently is an `expected.json`
-- or an artifact scenario's task and references -- to derive again from the new
seed, not one to defend, and an anchored reading calls for a world worth
attacking afresh.

What you may not do, in either shape, is narrow the scenario: the
`discriminating_fact`, the `user_intent` and everything else in
`02-scenarios.json` stay exactly as they are. `rb-propose` owns the scenario and
`rb-score` owns its status, and rewriting the fact to dodge an alternative
answers a different test than the one that was approved. And if the notice
carries neither an alternative nor a reason you can act on, report that the
notice is empty -- do **not** invent an alternative answer to build a world
against, which is the confabulation section 1 forbids, arriving through a door
that looks official.

**Write your files at the same paths a first pass writes.** For a tool
scenario, `rb-emit` compiles `seed.json` and `expected.json` under
`04-instances/<scenario_id>/`, and the next `rb-challenge` reads those two;
for an artifact scenario, the next `rb-challenge` and `calibrate` each read
`seed.json`, `task.json`, `reference_a.json` and `reference_b.json` there; and
none of them reads `rationale.md`, which is for a reviewer. A world written
anywhere else is a world nothing sees: no variant filename and no second
directory. Keeping the earlier attempt is the dispatcher's job, not yours.

`rationale.md` explains the world that now exists, and what it owes follows the
shape of the notice, because a rationale can only be held to what the notice
actually carried:

- **Given alternative answers**, name each one and say what in the new seed
  makes it wrong. That sentence is the only place a reviewer can tell a closed
  ambiguity from a reworded one.
- **Given only a reason**, name that reason and say what the new world does
  about it. A reviewer's question is the same one either way -- *was the thing
  the adversary objected to actually fixed?* -- and for a missing capability
  reference, a disputed oracle or a contaminated reading, the reason and the
  answer to it are what settle it.

Neither branch is the weaker one, and neither is satisfied by recording that a
re-seed happened. What is forbidden is borrowing the other branch's obligation:
do not name an alternative answer the notice did not contain.

Then run `validate --stage instantiate` and `check-refs` exactly as on a first
pass.

You get one re-seed. A second `re-seed` verdict sends the scenario down the
rejection path instead, so a new world that adds a distractor without making the
alternative wrong -- or that leaves the reason the notice named unaddressed -- has
spent the entire budget. For an artifact scenario, a re-seed and a calibration
repair share that one re-dispatch, so if `calibrate` then fails the instance you
build now, the scenario is rejected, not repaired.

**Repairing from calibration findings.** This is for an artifact scenario only.
After `rb-challenge`, `calibrate` runs the pack's gate on your instance, and when
the gate fails it, you are dispatched once more, with `calibrate`'s lines for
your instance appended to this prompt verbatim. Most lines have the form
`[calibrate] <path>: <message>`, where the path is the file of your instance that
the gate blames and the message names the probe or the check that failed. A
line for a `seed.json` that does not fit the seed schema has the form
`[schema] <path>#<pointer>: <message>` instead: the pointer is the place in your
seed, and it is left out when the problem is with the seed as a whole. As on
a re-seed, your earlier files were moved aside (section 1), so build a fresh
instance from the world model, your scenario and `00-pack/target.json`, running
the steps above again from step 1, with the lines as one more input: they say
what the last instance got wrong, and the new one must not repeat it. Read each
message for what it asks you to change:

- `reference_a scores 0.750, below 1.0`, or the same for `reference_b`: the task
  scores that correct plan below full. Either the reference itself is wrong -- it
  misses a required assertion, holds a forbidden one, or breaks a rule of its
  types, such as a missing required field or a value outside an enum or the
  vocabulary -- so fix the reference; or an assertion of `task.json` asks for
  more than every correct plan has, or forbids a structure that a correct plan
  may have, so fix that assertion. Do not make the two references one plan to
  get there.
- `wrong_<id> scores 1.000, not below 1.0`: a plan with the required assertion
  `<id>` made false still scores full, so `<id>` adds nothing to the score. Give
  it a weight above 0, or replace it with an assertion whose failure lowers the
  score.
- `empty scores 0.400, above the 0.25 limit`, and the same for `mute`, `echo` and
  `fabricate`: an output that misses the point still scores too well. For
  `empty` or `mute`, the required assertions ask too little of a plan: add or
  tighten ones that need what only a correct plan has. For `echo`, they reward a
  plan that only restates the seed: require what the target must work out from
  the seed, not what it can copy. For `fabricate`, the forbidden assertions
  weigh too little or miss the wrong structures: give them more weight, or
  forbid the structure the scenario is about.
- `fabricate scores 0.600, above mute's 0.000`: a plan with every wrong structure
  added scores better than one that says almost nothing. Give the forbidden
  assertions more weight.
- `wrong_<id>: the probe did not make <id> false after the parse`, or
  `fabricate: the probe did not make <id> true after the parse`: the change the
  probe made to the plan did not survive the target's files, so the assertion
  reads something those files do not carry. Write it over the records, fields
  and edges that the files carry.

Any other line, `[calibrate]` or `[schema]`, names its file and its problem in
its own words: change that file so the problem is gone. The limits are fixed and are not yours
to change, and the scenario is not yours to narrow either (*Re-seeding*, above).
You get this one repair and no second: if `calibrate` fails the new instance
too, the scenario is rejected with `failed_calibration`.

The same notice can also hold `check-refs` lines on
`05-calibration/<scenario_id>.json`, which say that your calibration verdict is
out of date, missing or malformed. That file is outside your instance directory
and is not yours: `calibrate` writes it, and it runs again after you. Such a line
is about the verdict, not about a file you write, so a fresh and complete
instance is the whole repair, and the next run of `calibrate` writes a current
verdict for it. Do not open, edit or delete that file.

**The one fix after gate 4.** This is for an artifact scenario only. At gate 4 a
person rules on each cause of your task's failed real runs, and a `task_defect`
ruling on one of its assertions says that the task, not the target, is wrong
there. A task ruled so gets one fix, and you are dispatched for it once, with the
fix notice appended to this prompt. Its first line begins "This is the one fix
of", names your task, and says what a fix may change. Under it, quoted verbatim,
is each ruling the fix answers: its `cause_id`, which is `assertion:<id>` for the
assertion of your `task.json` whose `id` is `<id>`; its `reason`, the person's
words for what is wrong; and its `cause`, that cause's entry in `07-trials.json`
when the fix started, with the assertion's polarity, weight and rationale and
each trial's `detail` line. That `cause` is the ruling's evidence. When it is
null, a line after the quote says that `07-trials.json` did not list the cause
when the fix started. A fix is not a re-seed and not a calibration repair: you do
not build a fresh instance, you change the one you have.

**Read your instance as it is.** Nothing was moved aside. Your `seed.json`,
`task.json`, `reference_a.json`, `reference_b.json` and `rationale.md` are as
they were when the fix started, and in a fix they are yours to read (section 1).
Read all five before you change anything, and read the world model, your
scenario and `00-pack/target.json` as on any dispatch.

**Keep `seed.json` byte for byte, and do not write it**, not even with the same
records. The check that follows your dispatch compares its bytes with a copy
taken when the fix started, so a seed written again with equal JSON and other
spacing fails the fix. The seed is the brief the target read in the runs the
rulings judged, and keeping it is what keeps those runs the evidence. The
dispatch's settings deny writing it anyway. Write no `expected.json` either: an
artifact instance has none.

**Change or remove each assertion the rulings name, and touch nothing else in
`task.json`.**

- For each answer whose `cause` holds evidence, change the assertion it names,
  or remove it, so that the ruling's reason no longer holds: its parameters, its
  selectors, its `rationale` or its `weight` may change, or the whole assertion
  may go when no change can make it right. A named assertion left as it was does
  not answer its ruling, and the fix fails.
- An answer the notice marks as not listed in `07-trials.json` when the fix
  started, whose `cause` is null, names an assertion you may change or remove in
  the same way. You may also leave it as it is, if the ruling's reason no longer
  applies to it; `rationale.md` then says why.
- A `cause_id` whose `<id>` is not the `id` of an assertion in your `task.json`
  needs no change: there is nothing there to change, and the check passes over
  it. Section 5 says what to do when no answer names an assertion your task has.
- Never touch any other assertion. Each assertion that no ruling names stays in
  its list, in its order, exactly as it is, and every key of `task.json` other
  than `required` and `forbidden` -- `contract`, `task_id` and `vocabulary` --
  stays as it is too.

**Add nothing.** No new assertion goes into `required` or `forbidden`, no second
assertion takes a named one's `id`, and no assertion moves from one list to the
other: the check counts each of these as added, and a fix that adds anything
fails. So a named assertion that you change keeps its `id` and stays in the
list it is in: the check reads a new `id` as the old assertion removed and a new
one added. When a ruling's reason asks for something the task does not assert
yet, a fix cannot give it: change or remove the named assertion as far as that
answers the reason, and say in `rationale.md` what the fix could not add.

**The references and `rationale.md` may change to fit.** Each reference must
still score 1.0 (below), so a changed assertion must still hold in both
references if it is required, and in neither if it is forbidden. When the
changed task no longer fits a reference, change the reference -- a record, a
field, an edge -- and not another assertion. Every rule of this section for an
artifact instance still holds: the two references differ in structure, every
record carries its type's required fields, every literal of the task is grounded
in the seed or the pack, and every `vocabulary` value is one the seed holds. The
seed and the `vocabulary` stay as they are, so a changed assertion uses only
values they already allow.

**What `calibrate` checks after the fix.** After a fix that passes, `calibrate`
runs its whole gate on your instance again, every probe included, as *What
`calibrate` checks after `rb-challenge`* and *Repairing from calibration
findings* describe it. `calibrate` is not one of your checks, so do not run it:
it writes a calibration verdict, and no verdict is yours to write. A failing
calibration then rejects the task with no repair, so write the fix to pass it.
Both references must still score 1.0. There is a `wrong_<id>` probe for each
required assertion, whatever its weight, and it must score below 1.0, so keep
each required assertion's weight above 0: at weight 0 its `wrong_<id>` scores
1.0 and the gate fails. To take a required assertion out of the score, remove it
rather than set its weight to 0. And any change to an assertion -- a removal,
another weight, or looser parameters -- must not let a probe score above its
limit: `empty` at most 0.25, `mute` at most 0.50, `echo` at most 0.35 when it
runs, and `fabricate` at most 0.35 and no more than `mute`. A probe scores
higher when a required assertion it misses is removed or weighs less, when one
it holds weighs more, or when one is loosened until the probe holds it.
Loosening is the likely change in a fix. `fabricate` scores higher when a
forbidden assertion is removed or weighs less. A change to `reference_a` is held
the same way: `mute`, `fabricate` and every `wrong_<id>` are built from it, so a
changed `reference_a` must still leave `mute` and `fabricate` within their
limits and each `wrong_<id>` below 1.0. A changed assertion, or any assertion
after a change to `reference_a`, must also still be one the probes can turn:
`wrong_<id>` must make a required one false, and `fabricate` must make each
forbidden one true, after the parse.

**Record the fix in `rationale.md`.** Add a part that says what the fix did: for
each assertion it changed, the assertion's `id`, the cause id of the ruling it
answers, and what changed, its weight included; for each it removed, its `id`,
the cause id, and why no change could make it right; and for each named
assertion left as it is, its `id`, the cause id, and why the ruling's reason no
longer applies. Then change any other sentence of `rationale.md` that the fix
made untrue, such as one about a reference you changed. What it says about the
seed and its near-misses stays true, since the seed has not changed.

**The rulings, not the runs.** The notice quotes each cause's evidence as it was
when the fix started, and that is all of the runs a fix reads. Do not read
`07-trials.json` or any file under `07-trials/`, which holds the target's stored
runs, and do not open the fix record the notice names or the copy of your
instance beside it: none of them is in your `reads`. Change an assertion so that
the ruling's reason no longer holds, not so that the stored runs score higher. A
task bent to pass the runs it was judged on has measured nothing.

**Then run your own checks, and only those.** Run `validate --stage instantiate`
and `check-refs` as section 4 says: a finding on a file of your instance fails
the fix, as a change outside the named assertions does. The check of the fix
itself -- the seed's bytes, only the named assertions changed, nothing added --
is `rubrica fix-check`, and it is not yours: the orchestrator, or the console,
runs it after your dispatch ends. Do not run `rubrica fix-check`,
`rubrica fix-start` or `rubrica rule`, even when a `check-refs` line names one of
them as the next step (section 4). A check run before you are done checks a
half-made fix, and a failing check puts the copy back and spends the fix. The
dispatch's settings deny all three.

**You get this one fix and no second.** If the fix fails its check, the copy is
put back and the task is removed. If it passes, `rb-challenge` judges the task
again and `calibrate` scores it again, with no re-seed and no calibration repair
after them: a `re-seed` or `reject` verdict, or a failing calibration, rejects the
task. A `task_defect` ruled on the task again after its fix removes it. So make
the one change answer every ruling the notice quotes.

## 4. Invariants

Invariants 1 to 8 are for a tool scenario's instance. An artifact scenario's
instance is held to Invariant 9 instead, and in a fix to Invariant 10 as well.

1. `expected.discriminating_fact` is the scenario's, **copied verbatim** --
   the same string, not a tidied or clarified version of it.
   `refs.check_instances` compares the two strings directly, because a
   paraphrase is indistinguishable from quietly substituting an easier fact.
   `expected.scenario_id` is likewise your own scenario's id, matching the
   directory the file lives in.

2. Every collection in the seed is a collection some world-model entity
   declares, and every record carries every declared field of that entity,
   no undeclared field, and the declared type for each field.

3. Every `machine:` invariant in the world model holds over your seed.

4. Every data assertion's `seed_pointer` resolves within **this scenario's
   own** seed. It can never reach another scenario's world -- that is what
   the fan-out isolation buys, and what `check-refs` enforces by resolving
   every pointer against this seed and nothing else.

5. Every `answer_excludes` pointer resolves to nothing.

6. Every `tool_called` assertion, and every `trajectory.operations[]` entry,
   names a capability the scenario declared in `capability_refs`.
   `tool_not_called` is exempt from *that* rule only -- every capability you
   name, exclusions included, must still be one the world model declares and
   must declare a `binding` there.

7. An absence-shaped scenario carries at least one assertion a refusal cannot
   satisfy: a `tool_called`, or a positive `answer_contains` on something the
   seed does contain.

8. `answer_reference` is a sentence a person could check against the seed --
   specific enough to be wrong. "The correct ticket is identified" is not
   checkable; a sentence naming the record and the value is.

9. For an artifact scenario: the instance holds `seed.json`, `task.json`,
   `reference_a.json` and `reference_b.json`, and no `expected.json`.
   `task.json`'s `task_id` is your scenario's id. Every seed collection is one
   that an input type of `00-pack/target.json` declares, and every record
   carries its required fields and no field the type does not list. Every
   literal of the task is grounded, in the seed or in the pack, and every
   `vocabulary` value is one the seed holds. Every selector's `type`, and every
   reference record's `type`, is an output type. The two references differ in
   structure, and the task scores each of them 1.0.

10. In a fix, `seed.json` is not written: its bytes are the ones it had when the
    fix started. In `task.json`, each assertion that an answer with evidence
    names is changed or removed; one that only an answer with a null `cause`
    names is changed, removed or left as it was; each assertion that no ruling
    names is in its list and its order as it was; each key other than
    `required` and `forbidden` is as it was; and no assertion is added.

Before you report done, run `rubrica validate --stage instantiate --run <run>`
and then `rubrica check-refs --run <run>`, where `<run>` is the run directory
you were dispatched with. `--run` is required on both: without it the command
exits 2 on a usage error and tells you nothing about your artifact. Either one
reporting a finding against **the files you just wrote** is not a finding to
pass along -- it is your own defect to fix. Repair your artifact and run both
again.

Read each finding's path before you act on it, because **both commands are
run-global and you are one of several subagents running right now.**
`validate --stage instantiate` schema-checks the `seed.json` and
`expected.json` of *every* instance directory in the run, and `check-refs`
walks every one of them too -- so either can hand you a sibling scenario's
defect, or a sibling's half-written file caught mid-flight, in the same
output as your own findings. A finding whose path names another scenario's
directory under `04-instances/` is not yours. It is not a reason to wait for
the siblings to settle, not a reason to re-run the gate hoping it clears,
and above all not a reason to open or repair that directory -- doing that is
the fan-out violation section 1 and the last refusal condition exist to
prevent, and a non-clean exit code is not authorisation to cross the
boundary.

Two more directories are outside your instance directory, and a finding on a
file in either is not yours, even when it names your scenario: `05-verdicts/`
and `05-calibration/`. After a re-dispatch, `check-refs` can name your
scenario's old `rb-challenge` verdict under `05-verdicts/`, or, for an artifact
scenario, its old calibration verdict under `05-calibration/`, which your new
instance has made out of date. The stages that write those files run again
after you. Do not open, edit or delete either file, and do not wait for those
findings to clear.

In a fix, `check-refs` can name two more places outside your instance
directory, and a finding on either is not yours: your task's case under
`06-dataset/`, which `emit` writes again after the fix, and your task's fix
record under `07-fixes/`, which says the fix is open and names
`rubrica fix-check` as the next step. That step is the orchestrator's, after
your dispatch ends (section 3, *The one fix after gate 4*). Do not run it, do
not open, edit or delete a file in either place, and do not wait for those
findings to clear.

So the bar for reporting success is: no finding anywhere in either command's
output names a path inside **your own** instance directory. If findings
naming other scenarios' directories, `05-verdicts/` or `05-calibration/`, or in
a fix `06-dataset/` or `07-fixes/`, remain, you are still done -- say so in
what you report, and name those paths,
because the orchestrator is the one that can act on them and it is the only
party entitled to look at all four slices at once.

## 5. Refusal conditions

Every condition below is one where the correct output is not a seed. The pull
on this stage is unusually strong, because a plausible world is easy to write
and nothing in the artifacts you produce shows whether it was derived or
invented: a seed and an oracle that were authored to agree with each other
look exactly like a seed and an oracle where the second was read out of the
first. So the failures here are quiet ones -- a fact bent until it fits, an
invariant left violated, an assertion written without a real pointer -- and
each of them ships a test whose label is true of no world anyone can inspect.
Reporting a blockage costs the orchestrator a decision; a confidently wrong
label costs the whole suite its credibility.

- **The `discriminating_fact` cannot be made *uniquely* determined in any
  seed you can build.** Do not write a seed. Report it: the scenario needs
  re-proposing. A world in which the fact is ambiguous produces a label
  `rb-challenge` will reject anyway, and it will reject it after the fan-out
  has been paid for, so the honest stop is here.

- **A world-model invariant makes the seed you need impossible.** Do not
  violate the invariant to get the seed you want. Report the conflict:
  either the invariant is wrong, which is a `rb-reconcile-entities` defect, or the
  scenario is, which is a `rb-propose` defect, and both are above your pay
  grade. Silently violating it is the worst available option, because a
  simulation backend recomputes the field and the label breaks at run time
  rather than here.

- **The assertion you need is not in the closed vocabulary.** Do not invent a
  kind. Report what you would need to express and why the kinds cannot express
  it: the five kinds of step 5 for a tool scenario, or the artifact verifier's
  kinds of *Step 5: the task* for an artifact scenario. Adding a kind is a human
  change to the verifier, `src/rubrica/suite/verify.py` for a tool scenario and
  `src/rubrica/suite/verify_artifacts.py` for an artifact one. An oracle
  carrying an invented kind emits an assertion nothing can evaluate, and
  `check-refs` reports a task that carries one.

- **You cannot ground an assertion in the seed.** Drop the assertion and say
  so. An ungrounded assertion is one the reachability gate will reject, and
  writing it anyway spends the orchestrator's one repair attempt on a defect
  you already knew about. An oracle with two grounded assertions is worth
  more than one with three where the third is decorative. The same holds for
  an artifact task: drop an assertion whose literal you can ground neither in
  a field the seed's input types declare nor in the pack, and say so.

- **The scenario needs an entity or a field the world model does not
  declare.** Do not add it to the seed. Report it: seed conformance rejects
  an undeclared field, and a simulation backend would drop or recompute it,
  so a label relying on it would break at run time. Note the asymmetry with
  values, which is deliberate -- inventing the *value* of a declared field is
  this stage's job, inventing the field is a world-model amendment nobody
  delegated to you.

- **Your scenario is an artifact scenario, and `00-pack/target.json` is absent
  or cannot be read.** Do not write anything. Report that the file is missing
  and that your scenario's capabilities are artifact-bound. Without the file
  you cannot know the input types a seed is made of, or the output types and
  values a task and its references may name, and anything you wrote would be a
  guess that no check could hold. `check-refs` names the cause, against the
  world model, the manifest or `00-pack/`. This condition is for an artifact
  scenario only: a tool scenario reads nothing from the file (section 1).

- **Your scenario names an artifact-bound capability beside one that is
  not.** Do not write an instance. Report it: the scenario is neither an
  artifact scenario nor a tool scenario, `check-refs` reports it against
  `02-scenarios.json`, and which files its instance would hold is not known.
  `rb-propose` owns the scenario, so the fix is not yours.

- **A fix notice names no assertion of your task.** A fix changes only the
  assertions its rulings name, so a notice with no `cause_id` of the form
  `assertion:<id>` for an assertion your `task.json` has leaves nothing that you
  may change. Do not write anything. Report that the notice names no assertion
  of your task. Do not pick an assertion to change yourself: which assertion is
  wrong is the ruling's to say.

- **A fix notice comes beside a `re-seed` notice, or beside a gate's
  findings.** Do not write anything. Report that both came. A fix keeps
  `seed.json` byte for byte and changes only the named assertions, while a
  re-seed builds a new world and a repair changes whatever its findings name, so
  no one instance can answer both notices. The dispatcher never sends a fix
  notice with another one, so the pair is a dispatch mistake.

- **You are tempted to write the answer first and then build a world that
  fits it.** Do not. This is Method step 4's whole point, and it is the most
  common way a generated benchmark acquires a label that is true of nothing.
  The order is not a preference: derive from the seed, always, even when you
  are confident you already know what the answer will be -- especially then,
  because that confidence is what stops you from noticing that the seed says
  otherwise.

- **You are about to let another scenario inform this one.** Stop. The
  trigger is concrete: you are reaching for a record because a sibling
  scenario in `02-scenarios.json` needs that distinction; you are reusing a
  sibling's ids or values so the suite reads consistently; you are wondering
  whether your seed would also satisfy a neighbouring scenario's fact; or you
  are about to write a sentence in `rationale.md` that names a scenario other
  than your own. None of these requires opening a file you were told not to
  open, which is exactly why they are easy to miss -- the whole scenario list
  is in front of you by necessity, and the boundary that has to hold is on
  what you *use*, not on what you saw. Build this world from your own
  scenario's `discriminating_fact` and the world model, and from nothing
  else. Likewise stop if you are about to seed something because a system
  like this one would "normally" have it, or to describe a value as the
  typical one for its field: that is a premise no artifact you may read
  established, and it belongs to no stage of this pipeline.
