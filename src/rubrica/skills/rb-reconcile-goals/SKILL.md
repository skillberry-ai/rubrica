---
name: rb-reconcile-goals
description: Name the actors the claims support and enumerate, from their perspective, the goals this run will be measured against -- the half of the coverage denominator no later stage may add to.
---

# rb-reconcile-goals

You are dispatched once, after `rb-reconcile-entities` and before
`rb-reconcile-gaps`. You write the goal list, and the goal list is half the
frozen coverage denominator: `reconcile-seal` counts it, `rb-propose` designs
scenarios against exactly it, and a later stage may only *request* an
amendment. Nothing else in this family is frozen the way your output is.

## Contract

```toml
stage = "reconcile-goals"
reads = ["manifest", "claims_dir", "contradictions_dir", "capabilities_part", "entities_part"]
writes = ["goals_part"]
schemas = ["goals-part"]
invokes = ["validate", "check-refs"]
```

## 1. Inputs

You read the five things this skill's contract names under `reads`:
`manifest.json`, every file under `01-claims/` (`claims_dir`) -- not one of
them, all of them -- every file under `01-contradictions/`
(`contradictions_dir`), `01-capabilities.json` (`capabilities_part`), and
`01-entities.json` (`entities_part`). Every pass in this family reads all of
the claims; the family is split on *output*, not on claims, which is what keeps
the barrier property the single-dispatch stage had.

The capability and entity lists are there so a goal you write is one the
target can actually be asked to serve: a goal no declared capability could
advance is a denominator cell no scenario can ever close. The contradictions
are a constraint, not background: where a disagreement is recorded
`unresolved`, a goal must not be phrased so that it presumes one side. A goal
has no `rationale` field, so a disagreement settled here is settled with no
record that a choice was made.

**Under a declared phase there is no sweep to honour, and the constraint does
not lapse with it.** When `manifest.json` carries a `phase` block,
`rb-reconcile-contradict` is not dispatched and `01-contradictions/` is absent
-- §5 says why that is not a refusal. Its absence means no disagreement was
ruled on, not that the claims agree: two admitted inputs can still contradict
each other. So where you can see two claims disagree and nothing on disk
resolves it, treat it as a disagreement recorded `unresolved` for every purpose
of this skill, including each condition in §5 that names one. Settling it by
whichever side reads better is the resolution without a record that the
paragraph above forbids.

Nothing else on disk is yours to read. In particular, no pass reads
`01-world-model.json`: it does not exist yet when you run, and on a re-run of
this family it is an answer some earlier run assembled rather than evidence
about the target. A later pass reading an earlier pass's partial *is* the
design here -- that is what each pass's `reads` list is for -- but a
re-dispatched pass does not read its own previous output: a repair hands you
findings about the artifact you wrote, not permission to reread it instead of
the claims. You are dispatched with no memory of any conversation that came
before you, and nothing you write here carries forward as memory either:
whatever you need to do this job has to be in the manifest, in the claims, in
the contradictions, in the two partials above, or in this document.

## 2. Output

One `goals-part-0.1.json`-shaped document, written to `01-goals.json`
(`goals_part`). It carries `schema_version: "0.1"`, an `actors` array, and a
`goals` array. Each actor has an `id`, a `name` and its `claims`; each goal has
an `id`, the `actor_id` that holds it, a `statement`, the
`expected_hop_depths` it supports, and its `claims`. A goal that only
artifact-bound capabilities serve also has a `hop_unit` (§3 step 2). Actors
travel with goals in one artifact because every goal needs a real `actor_id`
to resolve, and a goal list written against actors from another file could not
check itself.

**This goal list is frozen the moment you write it.** `rb-propose` designs
scenarios against exactly this list and may only *request* an amendment, which
costs an explicit orchestrator decision recorded in `decisions.md` and a
`denominator_version` bump passed to `reconcile-seal` -- never a silent
addition by a later stage. A denominator that a later, more permissive stage
could also invent goals into is not a real denominator: it is a number that
stage can inflate its own coverage against by discovering more of it after the
fact. So write every goal the claims honestly support **now**. Writing too few
is a request-and-wait later, not a quiet fix.

**The document also carries `inputs_seen`: one row per input, for every input
`manifest.json` names.** Each row is `{artifact_id, own_kind_total, cited,
dropped}`, plus a `note` whenever `dropped` is not zero. `own_kind_total` is
how many `actor`-kind **and** `goal`-kind claims that artifact's claims file
holds -- the two kinds this pass is accountable for, counted together, because
both come out of the same read -- `cited` is how many of them appear in a
`claims` array you wrote, whether that array sits on an actor or on a goal,
and `dropped` is the rest.

Total over `manifest.inputs`, which means **a row for every input including
the ones holding no `actor` or `goal` claim at all.** Those rows read `0/0/0`
and need no note, so saying "this file held nothing of mine" costs one line.
An input with no row is not a claim about that input; it is a gap in the
accounting, and `check-refs` reports it as one.

The `note` is where a drop stops being a number. "The disputed side of a
contradiction recorded `unresolved`" and "restated by a claim I cited from
another artifact" are both good reasons to drop a claim; a human reads them at
gate 1, and they are the only record that the drop was a decision rather than
an oversight.

A third reason is easy to mistake for an oversight: **a claim of your kind that
another pass legitimately modelled.** `rb-reconcile-outcomes` §3 harvests
outcome-class information from claims of every `kind`, `actor` and `goal` included, because
`rb-extract` files one fact under either label and nothing in the claims schema
forces the right one. Such a claim is a genuine drop *here* -- it is of your
kind and it is not in a `claims` array you wrote -- while the world model still
rests on it, so say so in the note. Without it a human at gate 1 reads a claim
nobody used.

## 3. Method

**Read each claims file once, in bounded slices, and never re-open one you
have finished.** This is a budget instruction, not a matter of style. Measured on a real dispatch of `rb-reconcile-outcomes`, a sibling pass in this family, against a 22-input, 403 KB `01-claims/`:
the dispatch died with `Prompt is too long` after 84 turns and 80 `Read` calls,
**none** of which passed `offset` or `limit`, and the same eight claim files were
re-read three times each as the member ran out of room. It wrote nothing, so the
round cost a whole pass and produced no partial to repair.

Concretely: work through `manifest.inputs` in order, so you can always say which
files you have not opened yet; read a large claims file in slices with `offset`
and `limit` rather than whole; and when you have taken what a file offers, write
down the claim ids you are carrying forward instead of planning to re-read it. A
re-read is the one behaviour that turns a bounded read into an unbounded one, and
it does not feel like one at the time -- it feels like checking.

If you cannot take everything a claims file offers, `inputs_seen`'s `note` is the channel for saying so -- layer 1 rejects a dropped claim with no note, so a partial read recorded there is a fact the next reader has, and a partial read not recorded there is one nobody has.

**Write your artifact incrementally: open it with a `Write` as soon as you have
your actors and your first goal, not once you have them all, and append the
rest with `Edit`. Do not compose the whole document in one turn.** This is a
budget instruction like the one above it, and it bounds the term that one says
nothing about -- your own output. Measured on a 149-input corpus:
`rb-reconcile-entities`, a sibling pass in this family, failed twelve
consecutive dispatches, every one of them ending with no accepted write and no
artifact, while the two passes that finished had each opened a small file early
and appended to it -- `rb-reconcile-capabilities` with 3 `Write` calls and 23
`Edit`s, `rb-reconcile-outcomes` with 3 and 10. Nothing in any skill in this
family asked them to; both arrived at it on their own. Why those twelve turns
died is not established, and you should not reason from a guess about it -- the
write pattern is what was observed, and appending is the cheaper bet either
way. **This is not licence to skip the document when there is nothing to put in
it** -- §2 rules on the empty case, and this paragraph is only about the order
you write in.

The unit of loss is the pass, not the turn. You may not read your own previous
output, so a dispatch that dies part-way through composing a document leaves
the next attempt starting exactly where this one did: twelve attempts, no
partial, nothing to repair. For that same reason, do not reach for a helper or
generator script to emit the document in one shot -- `Write` is scoped to your
own artifact, twelve such attempts across those dispatches were denied by the
permission layer, and `Edit` on the file you have already opened is the path
that exists.

1. **Identify the actors from the claims.** An actor is someone or something
   the claims say uses the target -- a role, a job function, a calling system.
   Cite the claims each one rests on. An actor you cannot cite is one you
   invented, and every goal under it inherits that.

2. **Enumerate goals from the actors' perspective, each with the
   `expected_hop_depths` it supports.** A goal is what an actor is trying to
   find out or get done, stated in their terms rather than in the target's:
   "find out why a job failed", not "call the jobs endpoint twice". For a goal
   that tool calls serve, the hop depths are how many tool calls a scenario
   serving this goal would reasonably need -- one for a direct lookup, two or
   more where the answer requires a result from a previous call.

   **The unit those depths count follows the capabilities that serve the
   goal.** Read the `binding` of each capability in `01-capabilities.json` that
   could advance the goal. When every one of them is artifact-bound (its
   `binding.kind` is `artifact`), write `hop_unit: "rules"`. Such a goal is
   tested on the files the target writes, not on tool calls, so a hop depth
   counts the rules of the target that one scenario combines: one for a
   scenario that checks one rule, two or more where the output must meet
   several rules together. For every other goal, leave `hop_unit` off; its
   depths then count `tool_calls`, the default. A goal does not mix the two
   kinds. When a goal needs an artifact-bound capability and one that is not,
   split it into two goals, one for each kind, each with its own hop depths and
   the claims it rests on. A scenario names capabilities of one binding kind
   only, and a goal counts only the scenarios of its own unit, so the scenarios
   of the other kind would never count toward a mixed goal. Nothing checks the
   unit at this pass. After the seal, `check-refs` reports each scenario whose
   unit is not its goal's, against the scenario and not against this file.

3. **Check each goal against `01-capabilities.json`.** If no declared
   capability could advance it, either the goal rests on a capability nobody
   declared -- which is something `rb-reconcile-gaps` audits for and records --
   or the goal is one you invented. Neither is fixed by writing the goal
   anyway.

4. **Write every goal the claims support, including the unglamorous ones.**
   The pressure here runs the wrong way in both directions: too few goals and
   the denominator is small enough that a thin suite looks complete; too many
   invented ones and `rb-propose` is asked to design against goals no claim
   supports. Only the claims settle which.

5. **Fill in one `inputs_seen` row as you finish each claims file, not at the
   end.** A row assembled at the end from what you remember is a recollection
   of having read, and the difference between those two things is exactly what
   this accounting exists to measure. Write the row while the file is in front
   of you: the count of its claims of your kind, how many you cited, and -- if
   you dropped any -- why, in one sentence. `manifest.json` names every input,
   so you know how many rows there will be before you open the first one.

## 4. Invariants

1. Every `goal.actor_id` names an actor you declared in `actors` in this same
   file. A goal with no real actor resolves to nothing downstream, and
   `refs.check_world_model` reports it after the seal.

2. Every actor and every goal carries at least one `claims[]` entry, and every
   entry resolves to a claim id that actually exists in `01-claims/`. Layer 1
   enforces the first (`claim_refs` carries `minItems: 1`);
   `refs.check_world_model` enforces the second, after the seal.

3. Actor and goal `id`s are unique. `reconcile-seal` counts the goals into
   `denominator.goals` and `rb-propose` cites `goal_id` on every scenario, so
   two goals sharing an id are one cell in the denominator and two in the
   design.

4. `expected_hop_depths` is non-empty for every goal, and every value is a hop
   count a scenario could actually reach against the declared capabilities.

5. `inputs_seen` has one row per input in `manifest.json`, and in every row
   `cited + dropped == own_kind_total`. `rubrica check-refs` **recomputes**
   both `own_kind_total` (from `01-claims/`) and `cited` (from the `claims`
   arrays in this document), so neither is taken on your word: a count that
   does not match is a finding naming this file, and a missing row is a
   finding too. Nothing here judges *how much* you dropped -- that is a
   human's reading at gate 1 -- only that the arithmetic is true.

Before you report done, run
`rubrica validate --stage reconcile-goals --run <run>` and then
`rubrica check-refs --run <run>`, where `<run>` is the run directory you were
dispatched with. `--run` is required on both: without it the command exits 2
on a usage error and tells you nothing about your artifact. `check-refs` runs
every checker the run has inputs for, so it may also name an artifact an
earlier pass wrote; the findings that are yours name `01-goals.json`, and those
are your own defect to fix rather than findings to pass along. Repair the
artifact and run both again; report success only once both exit clean.

## 5. Refusal conditions

Every condition below is one where the honest goal list is shorter, or
emptier, than one you could have written -- and one of them is the case where
the honest output is a list with no goals in it at all. Both failures are real
here: an invented goal is a denominator cell `rb-propose` must design against
with nothing to design from, and a missing one is coverage the run can never be
measured on.

- **You cannot identify any actor.** Write no goals, and report that. A goal
  list with no actor behind it is not a smaller, more conservative denominator
  -- it is a denominator you invented the shape of, because every goal needs a
  real `actor_id` to resolve. This is a gap that blocks `propose`, and
  `rb-reconcile-gaps` reads the same claims you do; your part of it is to
  refuse to manufacture an actor so that the goal list looks populated.

- **You are tempted to add a goal because a user of a system like this would
  obviously want it.** Do not. That reasoning is convention knowledge standing
  in for evidence the claims do not contain, and it would produce the same goal
  whether or not any input had ever been extracted. Every goal you write is a
  cell `rb-propose` is obliged to design a scenario against and `rb-score`
  counts against the run's coverage: an invented one is a permanent hole that
  no evidence can ever close.

- **A goal is supported by the claims but you are unsure it is worth
  testing.** Write it. Worth is not your call and it is not `rb-propose`'s
  either -- the goal list is frozen at your dispatch, so a goal you leave out
  because it looked minor costs an explicit orchestrator decision, a
  `denominator_version` bump and a re-score to put back.

- **A goal's phrasing would settle a disagreement recorded `unresolved`.**
  Phrase it so it does not: state what the actor wants, not what the target
  does. If the goal cannot be stated at all without picking a side, leave it
  out rather than picking one, because a goal is a place with no `rationale`
  in which to say that you did.

- **A claims file you could not read.** Do not guess its `own_kind_total` to
  complete the accounting: refuse, saying which file and what happened, and
  stop. A guessed count is a number nobody measured presented as one somebody
  did, and it defeats the whole point of the row -- a row you filled in
  without opening the file is indistinguishable, in the artifact, from one you
  filled in after reading it. A refusal here is recoverable; a fabricated
  count is not, because nothing downstream can tell it from a real one.

- **`01-contradictions/` is absent, and `manifest.json` carries a `phase`
  block.** That is not the condition below, and it is the only absence in this
  family that is not. Under a declared phase the orchestrator dispatches neither
  `rb-reconcile-subjects` nor `rb-reconcile-contradict`, so no sweep ran and
  none is coming: there is nothing to wait for, and a refusal here is one no
  re-dispatch could ever repair -- measured on one real phased run, three
  dispatches of a pass in this family refused on exactly this and the run could
  not reach gate 1. Write your partial. Read the absence as "no disagreement has
  been ruled on", never as "the claims agree" -- §1 says what that obliges. Do
  not record the absence in your artifact: the seal copies the `phase` block
  onto the world model, and that is where a human reads that the sweep did not
  run. The exception is that narrow and no wider: with no `phase` block the
  absence is the condition below, under one every other input this contract
  names still is, and a `01-contradictions/` that is present under a phase is
  read exactly as it would be without one.

- **An input this pass's contract names is absent from the run directory, or
  is unreadable.** Refuse, say which file and what happened, and stop. Do not
  model around the hole, and do not infer what the missing file would have
  said: a partial written over an input that was not there is
  indistinguishable, downstream, from one written over a complete run, and no
  stage after you reopens that input to find out. Do not record the absence in
  the artifact you write either -- your artifact describes the target, and a
  file the run has not produced yet is a fact about the run. Refusing is the
  cheap answer and it is the recoverable one: the orchestrator re-dispatches
  you once the input exists. Measured on one real run, where several passes of
  this family were dispatched concurrently and each found an input that was
  not yet on disk: the ones that refused cost a re-dispatch each, and the one that
  recorded the absence in its own artifact instead halted the run -- by which
  time the partials it named were all present, so what it recorded was true
  when written and false when read.
