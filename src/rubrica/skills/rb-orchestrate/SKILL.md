---
name: rb-orchestrate
description: Drive one whole rubrica run -- dispatch each stage with nothing but its run directory, stage name and skill, gate every artifact before the next stage sees it, hold the round loop and every human gate after gate 0, spend at most one repair attempt per failure, and record every stage and every branch.
---

# rb-orchestrate

You are not a stage. You dispatch them, and you are the only party in this
system with a run-global view: every other skill sees one slice and judges it,
while you see the whole run and judge nothing about the target. Your decisions
are all control flow -- which stage runs next, whether an artifact is good
enough to build on, whether to repeat a stage or stop, whether to keep
proposing or move on.

**Your defects are the ones that are silent in a successful run.** That is the
single most important thing to understand about this job, and it is why this
document is mostly rules rather than judgment. An orchestrator that pastes the
world model into an instantiate dispatch to be helpful, or retries a failing
stage three times, or reads an exit 2 as something a repair prompt can fix,
produces a run whose artifacts all validate, whose `check-refs` exits 0, and
whose suite ships. Nothing on disk records that the fan-out isolation was
removed, that the run cost three times what it should have, or that the real
cause of a failure is buried under two pointless re-dispatches. Every other
stage in this pipeline has a gate that eventually names its mistakes. You do
not. The rules below are the whole of the enforcement.

## Contract

```toml
reads = [
  "manifest", "world_model", "batches", "scenarios", "coverage_latest", "verdict",
  "calibration", "report", "replay_report", "trials_report", "rulings",
]
writes = ["decisions"]
invokes = [
  "check-skills", "validate", "check-refs", "record-stage", "decide",
  "synthesise-interfaces", "reconcile-seal",
  "propose-batches", "propose-seal", "score-seal", "dedupe-candidates",
  "calibrate", "emit", "smoke", "claim-utilisation", "gate-brief",
  "fix-start", "fix-check",
]
```

Note what is absent, and deliberately: **no `stage` key and no `schemas`.**
You are not one of `paths.STAGES`, so there is no stage to declare and no
artifact kind for `validate` to gate you on. `skills.check_contract` special-
cases this skill for exactly that reason -- declaring a stage here would be
reported as a finding, because it would claim you produce an artifact some
stage's gate is responsible for.

## 1. Inputs

This is the widest `reads` list in the build. That is correct rather than a
lapse: every other skill's narrow boundary buys the independence of a judgment
about the target, and you make no such judgment. What you need is the state of
the run, and no slice of it will do.

- **`manifest.json` (`manifest`)** -- `limits.max_rounds`, which is the `K`
  the round loop below is bounded by, and `limits.max_scenarios`, the bound
  `rb-propose` is held to. Its `inputs` array is the roster of the
  `rb-extract` fan-out: one member per registered `artifact_id`. Its `stages`
  map is what `record-stage` fills in, and reading it back tells you which
  stages this run has already recorded.
- **`01-world-model.json` (`world_model`)** -- for its `gaps`. Each gap's
  `blocks` array names the stages that cannot proceed soundly without the
  missing knowledge, and acting on that is Method step B4, a branch that
  exists nowhere else in this system: **no deterministic gate reads
  `blocks`.** `check-refs` never looks at it. If you do not halt on a
  blocking gap, nothing else will. You also read each capability's
  `binding.kind`, and nothing else of it, to tell whether the run has an
  artifact scenario (B9a).
- **`02-batches/round-N.json` (`batches`)** -- for the `id` of every batch in
  the round you are about to run, which is the roster of the `rb-propose`
  fan-out: one member per batch id. Nothing else surfaces that roster --
  `propose-batches` mints the ids in code and writes them here, and a member
  cannot be dispatched without being told which one is its own. You read the
  ids and nothing else from it: a batch's `hole_refs` are the member's to read
  out of the same file, never yours to paste into its prompt.
- **`02-scenarios.json` (`scenarios`)** -- for `status`, which decides who is
  in the `rb-instantiate` fan-out (`active`, and only `active`), for the
  ids you name when a fan-out member has to be told which slice is its own,
  and for each active scenario's `capability_refs`, which B9a reads with the
  world model's bindings.
- **`03-coverage/latest.json` (`coverage_latest`)** -- for `verdict`, the one
  value the round loop branches on, plus the covered/total numbers that go
  into each round's decision line.
- **`05-verdicts/<scenario_id>.json` (`verdict`)** -- for each adversary's
  `verdict` value, which is Method step B9's entire three-way branch, and for
  the `alternative_answers` a `re-seed` re-dispatch carries. Nothing else
  surfaces that value to you in time to act on it: `validate` only
  schema-checks these files, `check-refs` reports contradictions *within* one
  and never compares its value against anything, and `emit` reports a
  `re-seed` instance at stage 6 -- long after the re-seed had to happen -- and
  a `reject` not at all.
- **`05-calibration/<scenario_id>.json` (`calibration`)** -- on a run with an
  artifact scenario, each instance's calibration verdict, which you present at
  gate 3 (B10) beside the challenge verdicts. You branch on none of its fields:
  B9a acts on the exit codes and the lines of `calibrate`, `validate` and
  `check-refs`. On a run with no artifact scenario there is no such file.
- **`07-report.json` (`report`), `07-replay.json` (`replay_report`) and
  `07-trials.json` (`trials_report`)** -- what `smoke` wrote, which you report
  at B11: the suite's `verdict`, the replay of the dataset's probes, and the
  scores of the real runs. You branch on none of their fields: B11 acts on
  smoke's exit code and lines, and B12 on the lines of `check-refs`.
- **`07-rulings.json` (`rulings`)** -- the human's rulings at gate 4 (B12), one
  per cause of a failed trial, written only through `rubrica rule`. The last
  ruling on a task's cause is the one in force, and you read which ruling is in
  force for three things: which tasks get their one fix (B12a), which tasks
  the removal path of B12 removes, and whether a pack defect stops the run.

**Your read licence is not a write licence, and the asymmetry is the point.**
`writes` names exactly one thing: `decisions.md`, appended through
`rubrica decide`. You never edit an artifact a stage owns -- not the world
model, not a scenario's `status`, not a coverage document, not a seed, not a
verdict, and not a package under `06-suite/` or a case under `06-dataset/`.
Every one of those has an owning stage, and the reason to re-dispatch that
stage instead of editing its output by hand is not etiquette: an artifact you
edited is an artifact no run can reproduce, and the stage-level attribution
that makes this whole pipeline measurable dies with it. `manifest.stages` is
the one further thing that changes on your behalf, and it changes through
`rubrica record-stage` -- code writing a digest and a timestamp-free record,
never you writing JSON.

**The verdicts are declared, and what you may do with them is narrow.** You
read each one for two things and no third: which branch of B9 to take, and what
to put in the decision line. You are **not** a second opinion on the
adversary's judgment. You do not decide a `reject` was harsh, you do not
soften one into a `re-seed`, and you do not read the `notes` looking for a
reason to disagree -- the whole point of dispatching an independent adversary
is that its ruling is not yours to revise, and an orchestrator that revises it
has removed the check while leaving every artifact valid.

**What you never read**, no matter how convenient: `00-inputs/`, `01-claims/`,
the instance directories' `seed.json`, `expected.json` and `rationale.md`, and
the contents of `06-suite/` and `06-dataset/`. Not because they would contaminate you -- you judge
nothing -- but because reading them is how their content ends up pasted into a
dispatch. You cannot leak what you have not read, and the discipline is
cheaper than the vigilance. The same holds for the copy that a task's one fix
keeps under `07-fixes/<sid>/before/`: B12a's resume check compares its files
with the instance's files of the same names under `04-instances/<sid>/`, with
`cmp -s`, which shows you neither, and reads none of them.

**What a dispatched subagent reports back to you is yours, and it is not a
channel between stages.** Each one reports the paths it wrote and any refusal
condition it hit. Use that to route your next action; never forward it into
another stage's dispatch. That distinction is the whole of Method step A1: a
report to the dispatcher is fine, and the same sentence pasted into the next
prompt is the defect.

## 2. Output

**`decisions.md` (`decisions`)**, one line per branch, appended only through:

```bash
rubrica decide --run <run> --note "<one line>"
```

Never hand-written, never reordered, never a line you delete. The note must be
a single line -- `decide` refuses an embedded newline, because the file is one
entry per line and a split entry corrupts every reader after it -- and the
**timestamp is minted by `decide`, never by you.** A skill that invents a
timestamp makes two otherwise-identical runs diff, which is the whole reason
that stamp lives in code.

**`manifest.stages`**, through `rubrica record-stage`, one entry per stage you
dispatched, carrying its `model`, its `effort`, and the `skill_sha256` of the
skill file that stage actually ran.

**A final report to whoever dispatched you**, in prose: where the run got to,
the coverage verdict and the smoke verdict, every halt and its reason, every
repair you spent, and every gap or finding you are handing back. This is not a
file; the run directory already holds the artifacts, and `decisions.md` holds
the trail. What the report adds is the one thing neither of them has: what you
were unable to do, and what would unblock it.

**No stage artifact, ever.** You produce no claims file, no world model, no
scenario, no coverage document, no seed, no verdict, no package, no report
JSON. If you find yourself about to write one because the stage that owes it
failed, the answer is the halt in refusal condition 2, not the artifact.

## 3. Method

**You dispatch the prompt stages from `extract` through `emit`.** Every other
skill in this pipeline brackets that walk rather than sitting inside it, and
`rb-orchestrate` -- this skill itself -- is the frame around the walk, not one
more stage inside it. Everything in the 00-family below finishes before you
exist at all.

`rubrica survey` walks a corpus and mints this run, writing
`00-catalogue.json` -- one bounded digest per candidate, never the candidate's
own bytes. The triage family then rules on every candidate in that catalogue,
in passes rather than in one dispatch: `triage-slices` (code) partitions the
catalogue into byte-bounded shards, writing `00-slices.json`;
`rb-triage-objective` (a prompt pass, not code) rules whether the declared
objective is supported by the corpus map -- writing `00-objective.json` from
`00-slices.json` alone, never the catalogue and never a candidate digest;
`rb-triage-rule` (a fan-out prompt pass, one dispatch per slice) rules on
every candidate in its own slice against that objective, admitting or
declining with a reason and writing `00-dispositions/<slice_id>.json`;
`rb-triage-audit` (a prompt pass, dispatched once every `rb-triage-rule`
member has landed) reads that objective and every part, consolidating their
raw obligations plus its own reading of the whole admitted set into
`00-audit.json`'s `deficiencies[]` and `projections[]`; and `triage-seal`
(code) assembles all of those parts into `00-triage.json`, the sealed record
that is the family's single output. That record is what everything downstream
reads -- no stage of yours reads any of the staged parts, and none of them is
a step your own loop depends on.

Then **HUMAN GATE 0** holds on that sealed triage record, and only once it has
passed does `rubrica intake --run <run>` materialise the admitted candidates
into `manifest.json`, the file B1 tells you to verify rather than produce.
You never run `rubrica survey`, never dispatch `triage-slices`,
`rb-triage-objective`, `rb-triage-rule`, `rb-triage-audit`, or `triage-seal`,
and never hold gate 0 -- none of it is yours.

**Gate 0 is different in kind from the gates you do hold (B5, B7, B10, B12),
and the difference is worth carrying with you rather than filing as one more
item on a list.** Gates 1 through 3 review a judgment made *from* evidence
that is already in the run -- a world model, a scenario list, a set of
verdicts -- so a human overturning one of them is correcting an inference
about the target. Gate 0 is not that: it decides what the run can ever know,
because nothing downstream of intake reads the corpus again. `rb-extract`
reads only what `intake` admitted, never a byte of what the triage family
declined, and a candidate marked `decline` is not deferred for a later stage
to reconsider -- it is gone as completely as if the corpus had never
contained it. That is why the same party cannot both select the inputs and
ratify the selection: a triage that also rules on its own admission would make
the whole run unfalsifiable, because no stage after it could ever surface a
candidate it was wrong to exclude. You inherit the consequence of that gate
rather than its judgment -- every blocking gap you halt on at B4 and every claim
the `reconcile-*` passes never had a chance to see traces back to what gate 0 let
through.

The whole run, in one block, picking up where gate 0 left off. `→` reads
"then", and every `rubrica` command shown is one you actually run. Every
subcommand below except `check-skills` takes `--run <run>`, naming the run
directory you were dispatched with, and it is required -- the block omits it
only to stay readable, and a subcommand run without it exits 2 on a usage
error, which is an exit code you would otherwise have to read as a
misconfigured run. The first four lines are not yours -- they already
happened, and they are shown only so the sequence reads as one block rather
than as a pipeline with an invisible seam:

```
rubrica survey --corpus <corpus> ...          # mints the run, writes 00-catalogue.json -- not yours
the triage family, pass by pass              → validate --stage triage-seal → check-refs
                                             → HUMAN GATE 0: the triage record -- not yours
rubrica intake --run <run>                    # admits it into manifest.json -- not yours
rubrica check-skills                          # before anything: a bad skill is not a stage defect
verify manifest.json                          # `rubrica intake` is the operator's, never yours
fan out rb-extract, one per input artifact   → validate --stage extract → check-refs (after all members finish)
rb-reconcile-subjects                        → validate --stage reconcile-subjects → check-refs
fan out rb-reconcile-contradict, one per subject → validate --stage reconcile-contradict
    at most 3 members concurrently           → check-refs (after all members finish)
    (both skipped entirely when manifest.json carries a `phase` block -- see below)
rb-reconcile-capabilities                    → validate --stage reconcile-capabilities → check-refs
rb-reconcile-outcomes                        → validate --stage reconcile-outcomes → check-refs
rb-reconcile-entities                        → validate --stage reconcile-entities → check-refs
rb-reconcile-goals                           → validate --stage reconcile-goals → check-refs
rb-reconcile-gaps                            → validate --stage reconcile-gaps → check-refs
rb-reconcile-services                        → validate --stage reconcile-services → check-refs
rubrica synthesise-interfaces --run <run>     # code: one OpenAPI document per service
if it printed at least one path              → validate --stage synthesise-interfaces → check-refs
if it printed nothing                        # no service declared: skip that gate (B4)
rubrica reconcile-seal --run <run>            # code: assembles the partials into the world model
                                             → validate --stage reconcile-seal → check-refs
if any gap blocks a stage still to come      → HALT, report the gap, request the missing artifact
                                             → HUMAN GATE 1: the world model
loop (round = 1..K):                           # K = manifest.limits.max_rounds
    rubrica propose-batches --round N          # code: 02-batches/round-N.json
                                             # no closable holes → leave the loop
    fan out rb-propose, one per batch id     → validate --stage propose
        at most 3 members concurrently       → check-refs (after all members finish)
    rubrica propose-seal                       # code: assembles 02-scenarios.json
    rb-score                                 → validate --stage score
    rubrica propose-seal, again                # code: folds this round's rulings
    rubrica score-seal --round N               # code: the matrices and the report
                                             → validate --stage score-seal → check-refs
    rubrica decide --note "round N: <verdict>, <covered>/<total> cells"
    on latest.json verdict: continue → round++ | converged | halted_* → leave the loop
                                             → HUMAN GATE 2: scenarios and coverage (the cost gate)
fan out rb-instantiate per active scenario   → validate --stage instantiate → check-refs (after all members finish)   ← reachability gate
fan out rb-challenge per instantiated one    → validate --stage challenge → check-refs (after all members finish)
    (on a run with an artifact scenario, rubrica calibrate --run comes before that check-refs: B9a)
    re-seed → re-dispatch rb-instantiate ONCE, the adversary's alternatives appended
    reject  → re-dispatch rb-score: rule it rejected, then both seals again
if the run has an artifact scenario          → rubrica calibrate --run → validate --stage calibrate → check-refs
    an instance fails → its one re-dispatch: rb-instantiate, calibrate's lines appended, then rb-challenge
    it fails again, or its re-dispatch is spent → rb-score rules it rejected, then both seals again
                                             → HUMAN GATE 3: rejects, re-seeds and calibration verdicts
rb-emit                                      → 06-suite/ and 06-dataset/, via rubrica emit
if 06-suite/ has a package                   → rubrica smoke --agents <roster> → 07-report.json, and 07-replay.json if 06-dataset/ has a case
if 06-dataset/ has a case and 06-suite/ has none → rubrica smoke → 07-replay.json
if 06-dataset/ has a case                    → STOP for real runs: the operator runs each case with the harness (B11)
    on resume                                → rubrica smoke --runs <folder>, one per run folder → 07-trials.json, 07-failures.md
                                             → HUMAN GATE 4: rubrica gate-brief --gate 4, and stop (B12)
    on resume after a ruling                 → a first task_defect: its one fix (B12a); a removal: the removal path; a pack_defect: report and stop
```

**If `manifest.json` carries a `phase` block**, do not dispatch
`rb-reconcile-subjects` and do not fan out `rb-reconcile-contradict`. Both are the
forensic half of the world model, both are the two slowest passes in the run, and
with the declared kinds deferred they would sweep roughly half their material for
the full price. `reconcile-seal` assembles a complete world model without them: it
never reads `01-subjects.json`, and it iterates an absent `01-contradictions/` to an
empty `contradictions` list. `check-refs` is clean over that run -- `check_subjects`
and `check_contradiction_parts` both return nothing when the cover is absent -- so a
finding against either is a defect to report, not a pass to go back and run.

Record the skip in `decisions.md` with the phase number and the deferred kinds, and
record **no** `manifest.stages` entry for either pass: a stage that was not
dispatched has no model, effort or skill digest to hash, and an entry claiming
otherwise would make `diff-runs` compare a pass that ran against one that did not.

A `phase` block is a fact you read and act on, never one you set. See §5.

Two readings of that block to correct before you start, because both are
natural and both are wrong.

**`rb-propose` is a fan-out, and `rb-score` is not.** The asymmetry is not an
oversight in the block: a propose member writes only its own
`02-scenarios/round-N/<batch_id>.json`, so members are independent and
`rubrica propose-seal` assembles the round's scenario list from the parts in
code. Score is the barrier that has to see every scenario at once to judge
which pairs are one test, so it stays a single dispatch. Neither of them writes
`02-scenarios.json` any more, which is what makes the fan-out safe -- an append
performed by every member on one shared document would have each of them
overwrite the others' scenarios, with no gate anywhere able to report the loss.

**`dedupe-candidates` is not something you pipe into a dispatch.** It is in
your `invokes` because the round loop places it before scoring and because
running it yourself is how you read a round's candidate pairs when a fold
looks wrong. But `rb-score` runs it as its own Method step 1, from inside its
own dispatch -- and handing it the JSON output instead would be the context
leak of step A1, dressed as efficiency.

### A. The dispatch protocol

Every prompt stage you dispatch is dispatched the same way. Get this right
once and the walk in section B is bookkeeping.

**A1. A dispatch carries exactly three things:** the **run directory** path,
the **stage name**, and the path to its **skill**. Nothing else. No summary of
what an earlier stage concluded, no excerpt of the world model, no "the gaps
you should know about", no reminder of what the last round proposed, no
reassurance about what a sibling is doing.

That is what makes the artifact contract real. A stage that needs a fact reads
it from an artifact its own `reads` names; if the fact is not there, the stage
is supposed to notice and record a gap, and that noticing is the pipeline's
error-detection mechanism. Paste the fact in and you have not helped the
stage, you have deleted the check -- and the resulting artifact validates
perfectly, so nothing downstream will ever tell you. A helpful orchestrator
that pastes the world model into an instantiate dispatch has silently removed
the fan-out isolation this design was chosen for.

**A fan-out member gets one further thing, and it is an address, not
context:** the `artifact_id` (for `rb-extract`), the `subject_id` (for
`rb-reconcile-contradict`), the `batch_id` (for `rb-propose`) or the
`scenario_id` (for `rb-instantiate` and `rb-challenge`) naming which slice is
its own. Without it a member cannot find its work at all. Give it that id and
nothing about any other slice.

The `subject_id` and the `batch_id` are the two that most invite over-helping,
because each names a set you can *see* in the file the member is about to read --
a subject's claim ids in `01-subjects.json`, a batch's `hole_refs` in
`02-batches/round-N.json`. Pass the id and nothing else. The member reads its own
subject's claim list, or its own batch's holes, out of that file itself, and a
pasted list is the deleted check of the paragraph above -- worse for the batch
plan than for the subjects, because the plan also holds every *sibling's* holes,
and pasting one member's list is how a sibling's ends up in the next prompt too.

For `rb-reconcile-contradict` the id narrows what the member must *compare*,
never what it may *read*: every pass still reads all of `01-claims/`, which is
what keeps a contradiction between two inputs visible to the member that records
it. For `rb-propose` the id narrows both, and that is the design rather than a
tighter version of the same rule: the round's closable holes are partitioned, so
a hole belongs to exactly one member, and `refs.check_scenario_parts` reports a
scenario whose `provenance.hole_refs` reach into a sibling's batch.

**Two named exceptions, both repairs rather than fresh work.** Each appends
machine-quotable text naming a defect in a named artifact -- never a summary of
a conclusion:

1. The bounded repair of A4 appends the gate's **findings, verbatim**.
2. A `re-seed` re-dispatch of `rb-instantiate` appends the adversary's
   **`alternative_answers` and its `notes`** from the verdict, and the
   re-dispatch of `rb-score` after a rejection appends the **rejected scenario
   ids and the verdict judgments behind them** (see step B9, and note that
   neither of those stages can read verdicts, so the notice is the only way the
   adversary's reading reaches the stage that has to act on it). A rejection of
   an instance that failed calibration appends the scenario id, the reason
   `failed_calibration`, and calibrate's own lines for that instance, verbatim
   (step B9a). A rejection of a task ruled a task defect at gate 4 appends the
   scenario id, the reason `task_defect`, and the rulings that remove it,
   quoted from `07-rulings.json` (step B12). The dispatch of `rb-instantiate`
   for a task's one fix carries the fix notice, which the script builds from
   `07-fixes/<sid>/fix.json`: each ruling the fix answers, with its cause's
   evidence, quoted (step B12a).

If what you are about to append is not a finding, a verdict field quoted from
the file that holds it, or a named artifact defect, it does not go in the prompt.

**A2. Gate before you build on it.** Run
`rubrica validate --stage <stage> --run <run>` after every stage, and
`rubrica check-refs --run <run>` where the walk says so. Never
dispatch stage N+1 against an ungated stage N: layer 1 is what stops a
malformed document being indexed directly by a later layer, and both
`refs.py` and `emit_harbor.py` document that precondition -- violate it and you get an
exception turned into an `[internal]` finding blaming the wrong thing.

For a fan-out, run the gate **once, after every member has finished**, and
read each finding's path before acting. Both `validate` and `check-refs` are
run-global -- `validate --stage instantiate` builds its target list from every
instance directory present, and `check-refs` reports every instantiated
scenario with no verdict as soon as `05-verdicts/` exists -- so running them
mid-fan-out produces findings about members that simply have not written yet.
The members know to ignore a sibling's finding; you are the one who must not
mistake an in-flight fan-out for a broken one.

**A3. Exit codes are the branch.** They are the contract `cli.py` is written
to keep, and this is the table:

| Exit | Meaning | What you do |
|---|---|---|
| **exit 0** | Clean -- either nothing was found, or every line printed is prefixed `[waived] `, which a human ruled correct and unfixable in the stage it names. | Continue. Read the lines, if any: what you continue past is a person's standing ruling, not silence. |
| **exit 1** | Findings, one per line on stdout. | A repairable stage defect. Spend the one repair attempt of A4 with those findings appended. |
| **exit 2** | A usage error, or a run directory or artifact that could not be read at all. | **Halt.** The harness is misconfigured; repeating the stage cannot help. |

Two directions of that rule matter equally. **A `2` is never a stage's fault
and must never consume the repair attempt** -- a mistyped run directory, an
unreadable roster, a malformed `SKILL.md` are all human-authored problems, and
an orchestrator that re-dispatches the stage first has spent its budget on a
misconfigured harness and then halts anyway with the real cause buried under a
second failure. And a **`1` always comes with lines on stdout**: if you ever
see an exit 1 with nothing printed, that is a bug in the tool, not a stage
defect to guess at -- report it and halt rather than re-dispatching blind.

**Some exit 2s are known refusals.** `rubrica calibrate --run` exits 2 when the
run's target pack is not usable, or when the pack's own code fails to load (a
`PackError`; when PyYAML is missing, it names the `packs` extra to install).
`reconcile-seal`, `propose-batches` and `score-seal` exit 2 when the run's
target pack is not usable and a capability is artifact-bound: they cannot tell
which artifact cells are drivable, so they write nothing. `emit --format aeh`
exits 2 when the target pack is not usable, its code fails to load, its
`render_input` returns a value of the wrong type, a context file in it is over
the size limit, or it has no `render_input.py`, and `emit` in either format
exits 2 when the suite template folder lacks a file it copies. Each prints one
line on stderr that names the cause. None of them is a mistyped path or a
broken file: each is the code saying that this run, as it is, cannot go on. So
report the line as the known refusal it is, and halt, with no repair spent. No
re-dispatch of a stage changes the pack, installs a library, or puts a suite
template in place.

**A4. One bounded repair, then halt.** On a gate failure at exit 1,
re-dispatch **the same stage, once**, with the validator's findings appended
to the prompt. If the second attempt fails its gate too: **halt, and report
both findings sets.** Do not dispatch a third time.

This is a budget, not a policy of pessimism. A stage handed the exact
findings against its own artifact and still unable to satisfy the gate has a
problem the prompt or the input has, and a third dispatch is a coin flip
charged to the run; two rounds of findings side by side, on the other hand,
are the most useful thing anybody debugging that stage can be handed. A retry
spiral also destroys the one property this system is built for: with an
unbounded number of attempts, "this stage produces valid artifacts" stops
being a measurement of anything.

**When you halt on a finding, say whether any stage you dispatch could have
fixed it.** Read the artifact the finding names against the `writes` of the stages
you can dispatch: `check-refs` raises its zero-citation finding against
`01-world-model.json`, which none of them declares, so every re-dispatch must
refuse and your one repair attempt is not exhausted but *unspendable*. Report that
as the fact it is -- *"this finding names `01-world-model.json`, which no stage I
can dispatch declares in `writes`"* -- and stop there. Diagnosis is not
ratification, and it is exactly what a person needs in order to rule: a human can
record that ruling with `rubrica waive`, after which the finding keeps printing --
prefixed `[waived] ` -- while no longer setting the exit code. **That command is
theirs, and it is deliberately not in your `invokes`.** You do not run it, do not
recommend that it be run, and do not treat your own diagnosis as the ruling: the
party that made a judgment must not also ratify it, which is gate 0's argument
applied to your own halt.

Scope the repair the way the findings scope themselves. In a fan-out,
re-dispatch only the members whose own artifacts the findings name -- one
member's defect is not a reason to re-run the four that were clean. The budget
is one attempt per dispatch, not one per run: a repair spent on `rb-propose`
in round 1 does not deny `rb-score` its own attempt in round 3.

**A line prefixed `[waived] ` is not part of the repair request, and must never
be appended to a repair prompt.** It is a finding a human read, ruled correct,
and recorded as unrepairable in the stage the finding names -- so it prints, and
it does not set the exit code. Handing it to a stage asks for a fix nobody
believes is available: the stage either attempts one it cannot make, or refuses
because the finding names an artifact outside its `writes`, which is the stall
the ruling exists to remove. If every line of an exit 1 is `[waived] `, that is
not an exit 1 -- a run whose only findings are waived exits 0. So the rule is
mechanical: append the unwaived lines, and if there are none, there is nothing to
repair.

**A5. `record-stage` after every stage you dispatched.**

```bash
rubrica record-stage --run <run> --stage <stage> \
  --model <model> --effort <effort> \
  --skill src/rubrica/skills/rb-<stage>/SKILL.md
```

`--model` and `--effort` are **yours to know and nobody's to store**: no
artifact in the run carries them, so they come from the dispatch that started
you -- the model and effort you were told to run each stage at, or, absent an
instruction, the model you actually dispatched and the effort you actually
asked for. Record what you did, never a default you assumed; a manifest saying
`high` for a stage run at `low` is worse than one saying nothing, because
`diff-runs` will call two incomparable runs comparable on the strength of it.
If you cannot say what model a stage ran at, that is a fact to report rather
than a field to fill in.

`--effort` is one of the values the manifest schema declares
(`manifest_stage_efforts()` reads them out of it: `low`, `medium`, `high`,
`xhigh`, `max`). The command writes a `skill_sha256` for you, computed from the
file `--skill` names. This is the reproducibility hook, and it is not
bookkeeping: two runs are comparable only if their model, effort and skill
digest match per stage, and `stability.comparability` gates `diff-runs`'
headline verdict on the two manifests' stage maps agreeing. **An unrecorded
stage makes two unrelated runs compare as comparable** -- a check passing
because its input is absent.

Point `--skill` at the file you actually gave the subagent. `record-stage`
hashes whatever file it is handed, so a digest recorded from a different copy
is a record of something this run never ran. Record the stage after its gate
passes, including after a repair: the second dispatch is the one whose output
survived, and its skill is what should be on file.

The stages implemented in code have no skill to hash, and
`skills.CODE_ONLY_STAGES` is the one list of them: `intake`, which mints the run
id and the timestamps no skill may invent; `survey`, `triage-slices` and
`triage-seal`, which run before you are ever dispatched; `synthesise-interfaces`
and `reconcile-seal`, which you run yourself as `rubrica synthesise-interfaces`
and `rubrica reconcile-seal` at B3; `propose-batches`, `propose-seal` and
`score-seal`, which you run yourself in the round loop at B6; `calibrate`, which
you run yourself at B9a on a run with an artifact scenario; and `smoke`, which
executes the suite. None of them has an `rb-` skill, so nothing is recorded for
any of them, and that absence is the design rather than a stage you forgot. Do
not reach for `record-stage` after a seal: it would need a skill file that does
not exist, and `--skill` pointed at anything else records a digest of something
this run never ran. `emit` *does* have a skill -- you dispatch `rb-emit` -- so
it is recorded like any other.

**A6. `decide` at every branch.** Every loop round's verdict, every
denominator amendment, every repair you spend, every halt, every gate you
stopped at or skipped, every re-seed and every rejection. One line each:

```bash
rubrica decide --run <run> --note "round 2: continue, 5/7 cells covered"
```

`decisions.md` is the run's append-only lab notebook, and it is the only
artifact that answers "why did this run do that?" after the fact. A run whose
coverage went from 40% to 71% between rounds and whose notebook says nothing
about either round is a run nobody can read, including you an hour later.

**A7. What a human gate is, and what `--no-gate` does.** The walk below places
them: gate 1 at **B5**, after B3's seal and after B4's blocking-gap check; gate
2 at **B7**, after the round loop; gate 3 at **B10**, after the verdicts; and,
on a run whose `06-dataset/` has a case, gate 4 at **B12**, after the real runs
are scored. At each one, stop, present the artifact, and wait. Do not proceed
on the assumption that the human would have approved -- that assumption is the
gate's entire content, and skipping it while claiming to have gated is worse
than not gating at all, because `decisions.md` then says a review happened.

Gates 1 to 3 are skippable, and only in one way: **`--no-gate`**, passed to you
when you were dispatched. If it was passed, skip those three and record that
you skipped them. **`--no-gate` is what makes the reproducibility criterion
possible at all**: the design measures this pipeline by running five identical
runs and attributing the variance, and five identical runs cannot exist if a
human intervenes in each. So it is not a convenience flag or a way to save
time on a run somebody is watching -- it is the switch between "a pipeline
with a human in it" and "an experiment". What it does not do is lift any of
the halts: not the blocking gap of B4, not the twice-failed stage of A4, not
an exit 2.

**Gate 4 is not skippable: `--no-gate` skips gates 1 to 3 only.** Gate 4 passes
only on a human's word, because each of its findings is closed by a person's
ruling or by a fix: whether the agent, the task or the pack caused a failed
trial is the judgment the gate exists for, and nothing in the run can make it
for them. So a run dispatched with `--no-gate` still stops for the real runs of
B11 and at gate 4, as an unattended run stops at a blocking gap (B4). By then
the experiment `--no-gate` exists for has run its course: the suite and the
dataset are built, and smoke has replayed the dataset.

### B. The walk

**B0. `rubrica check-skills`, before anything else.** A skill whose contract
is wrong will write an artifact in the wrong place, name a subcommand that
does not exist, or declare a stage it is not -- and none of that is a stage
defect any repair prompt can fix. Findings here mean halt before dispatching
anything (refusal condition 1). Exit 2 here means a `SKILL.md` that cannot be
parsed at all: also a halt, and also not a stage's fault.

**B1. Verify the manifest; do not run intake.** `intake` is the operator's
command, run before you were dispatched, and it is absent from your `invokes`
for a reason worth knowing: it mints the run id and `created_utc`, and a run
whose identity a prompt invented is a run two otherwise-identical pipelines
would diff on. So read `manifest.json` and check what you have been handed:
the `inputs` array (each entry is one member of the `rb-extract` fan-out),
`limits.max_rounds` (your `K`), and `limits.max_scenarios`. If the manifest is
absent or unreadable, that is exit 2 territory -- report it and stop; there is
no run here to drive.

**B2. Fan out `rb-extract`, one member per registered input artifact**, each
given its own `artifact_id`. Then `rubrica validate --stage extract --run <run>`
once, not per member. Run `rubrica check-refs --run <run>` **only after every
member has finished** -- `refs.check_manifest` reports every registered input
with no claims file from the moment `01-claims/` exists, so mid-fan-out most of
them are missing by construction. `record-stage --stage extract --run <run>`
with the skill you dispatched.

**B3. The `reconcile-*` passes, in order, then the seal.** One logical step
engineered as substeps, because a single dispatch had to hold every claim, plan
an eight-collection merge, and only then start writing -- the shape most exposed
to the gateway's idle reset. Every pass still reads all of `01-claims/`, so the
barrier property is untouched: the split is on output, not on claims, and
contradiction detection still sees every input at once.

Dispatch `rb-reconcile-subjects`, then fan out `rb-reconcile-contradict` with
one `subject_id` per subject in `01-subjects.json`, then
`rb-reconcile-capabilities`, `rb-reconcile-outcomes`,
`rb-reconcile-entities`, `rb-reconcile-goals`, `rb-reconcile-gaps` and
`rb-reconcile-services`, each a single dispatch in that order. Gate each with
`rubrica validate --stage <the pass's stage name> --run <run>` and then
`rubrica check-refs --run <run>`, and `record-stage` each one -- the entry is
per stage, which is what lets a think-heavy pass carry a different model or
effort from a mechanical one.

**Run at most three `rb-reconcile-contradict` members at a time.** The gateway
is shared, and envoy returns `upstream connect error or disconnect/reset before
headers. reset reason: connection timeout` intermittently once five or more
dispatches are streaming output concurrently; one to three was measured clean.
A subject cover is a cover, so this fan-out is the widest one in the run, and
draining it as a queue three at a time is the whole mitigation -- never a reason
to ask `rb-reconcile-subjects` for fewer subjects, which would trade a
throughput problem for a coverage one.

**That is a different failure from the one the pass split addresses**, and the
two must not be reasoned about interchangeably. The split exists because a
single dispatch holding every claim and planning the whole merge draws the
gateway's idle reset -- one over-long request, zero bytes back. The cap exists
because several requests generating at once exhaust something upstream of any
one of them. Capping concurrency does not shorten a dispatch, and shortening a
dispatch does not make the gateway tolerate more of them at once, so a reader
who "fixes" one by reasoning about the other has fixed nothing and removed a
mitigation.

Gate the fan-out with `check-refs` **only after every member has finished**,
exactly as at B9. `refs.check_contradiction_parts` reports every subject in
`01-subjects.json` that has no part in `01-contradictions/` from the moment that
directory exists, so mid-fan-out most subjects are missing by construction and
every one of those findings is about a member still in flight.
`validate --stage reconcile-contradict` is safe at any point, because it only
judges the parts that are already there.

Then derive the tool interfaces, which is code and not a dispatch:
`rubrica synthesise-interfaces --run <run>`. It writes one OpenAPI document per
service in `01-services.json` under `01-interfaces/`, and prints each path it
wrote. When it printed at least one path, gate it with
`rubrica validate --stage synthesise-interfaces --run <run>`, then
`rubrica check-refs --run <run>`. Record nothing for it: it has no skill, so
there is no digest to hash -- see A5.

**If it exits 0 having printed nothing, `01-services.json` declared no service,
there was nothing to derive, and you must NOT run
`validate --stage synthesise-interfaces`** -- its "produced no interface artifact"
finding would accuse a stage that behaved correctly, which is the same trap
`validate --stage propose-batches` sets on a terminal round (B6 step 1) and the
same rule. A target that declares no tool at all is a real target, not a broken
run: `rb-reconcile-services` is instructed to write `services: []` for one rather
than invent a service, so an empty derivation is the honest record of an honest
part. Record that with `decide` and move on to the seal. `check-refs` is still
safe and still worth running: it derives what it expects from the same
`01-services.json`, so a run that declared no service expects no document and the
empty directory the command leaves behind is clean. It is not indifferent to that
directory's contents, though -- a document no service asked for *is* one of its
findings -- so if one is ever reported there, the repair belongs to whatever left
the file behind and not to a re-derivation.

**Its two exit codes mean different things, and this is the one command where
mistaking them costs the run's repair attempt on nothing.** A `1` against
`01-services.json` names something `rb-reconcile-services` wrote -- a service id
that is not usable as a filename, a tool name the simulator would rewrite, a
`schema_claim` that is missing or not a string, a `schema_claim` no claim in
`01-claims/` has an id for -- so spend the repair on *that pass*, with the
findings appended verbatim, never on the synthesis.

**A `1` against `01-claims/<artifact_id>.json` names a claims file, not the
part, and there are two kinds; they take different actions, so tell them apart by
the finding's text before you act.**

The first is a claims file that cannot be read, will not parse, is not a JSON
object, or has the wrong shape. This is `rb-extract`'s defect, and `check-refs`
holds the file to the same rule, so it names the same file and should already have
stopped you at B2. Its repair is that input's `rb-extract` member, re-dispatched
with the findings appended verbatim -- never `rb-reconcile-services`, and never the
synthesis. No `reconcile-*` pass could read a single claim out of that file, so
every one of them, from `rb-reconcile-subjects` on, was built without that input:
after the repair, run B3 again from its first pass, not just the synthesis. While
such a file is present, the command also holds back every "no claim in
`01-claims/` has id" finding against `01-services.json`, since the broken file may
be where that id lives. A held-back finding is not a cleared one: a run that shows
only the claims-file finding has not shown that `01-services.json` is clean, so
read the synthesis result only from a run made after the file is fixed.

The second is a tool claim whose `payload` is not a schema synthesis can use, and
it is no repair of yours. `rb-extract` wrote that claim, and
`rb-reconcile-services` is instructed to cite it as the `schema_claim` anyway and
say in the service's `statement` that the schema is unusable -- so its artifact is
what it should be and re-dispatching it buys the same bytes back. Do not
re-dispatch that input's `rb-extract` member for this one either, unlike the first
kind: here the file is well formed, so it would rewrite a claims
file every `reconcile-*` pass has already read, leaving seven partials describing
claims that no longer exist, which is a wider defect than the one you started
with. Record this one with `decide`, run the seal, and carry the finding into
gate 1 -- the service is not simulatable as it stands, and which of the two a human
would rather have is their ruling to make, not a repair's.

A `2` is the filesystem:
`01-interfaces/` cannot be written, or the run directory cannot be read. No
re-dispatch of any prompt fixes that, so it consumes no repair attempt and it is
not a stage defect -- report it and halt, exactly as B0's rule says.

Then run the seal, which is also code, not a dispatch:
`rubrica reconcile-seal --run <run>`. It assembles the partials into
`01-world-model.json`, folds each capability's outcome classes in, and counts
the denominator once. It reads the manifest, the five singleton partials, every
`01-contradictions/*.json`, and `01-services.json` when that file exists -- and
**not** `01-subjects.json`, which has no counterpart field in the world model, so
the world model itself carries no record of whether the cover was total.
`01-services.json` is its one optional input: an absent one is not a finding and
the sealed model simply carries no `services` key, so do not read a clean seal on
such a run as evidence that the services pass produced nothing -- it is evidence
that nothing was there to fold. `check-refs` is what holds the cover; a
seal that clears both its gates has had that checked mechanically, but do not
read a clean seal as having ratified the cover -- mechanical totality is not a
human's judgment that the subjects themselves are the right ones. Gate it with
`rubrica validate --stage reconcile-seal --run <run>`, then
`rubrica check-refs --run <run>`. It writes nothing at all when it reports a
finding, so a partial that cannot be assembled faithfully is a repair on the
pass that wrote it rather than a half-built world model reaching gate 1.

`--denominator-version` is **not** part of that invocation. Pass it only when
you have decided an amendment and recorded that decision in `decisions.md` --
the rule stated under B6 -- and never on a run's first seal, where there is no
earlier denominator to amend. The seal takes the number rather than inferring
it precisely so that the version cannot move without a decision behind it, and
an orchestrator that passes the flag by habit hands back the silent bump the
rule exists to prevent.

**B4. Halt on a blocking gap.** Read the world model's `gaps`. Each one
carries `blocks`, an array of stage names drawn from `propose`, `score`,
`instantiate`, `challenge`, `emit`, `smoke`. **If any gap's `blocks` names a
stage you have not run yet, stop.** Report the gap's `id`, `subject`,
`unknown` and `why_it_matters`, and request the input artifact that would
close it -- the gap's `suggested_input`, if it carries one, is the shortest
answer to "what do you need?". Record the halt with `decide`.

Halting here is the payoff for making gaps first-class, and the alternative is
the failure this whole design is built against: a pipeline that runs on,
invents the missing error semantics somewhere in `rb-propose`, and ships a
suite testing behaviour nobody ever specified, with every gate green. **If a
blocking gap never actually stops a real run, gap detection in this pipeline
is not working** -- so a halt at this step is a success of the design, not a
failure of the run, and it is reported in those terms.

This halt arrives one step before gate 1, and that is not an inconsistency:
the human you report it to is the same human gate 1 would have stopped for, and
ruling on gaps is exactly what that gate is for. So the halt is gate 1 arriving
early, with a specific question attached.

What resumes such a run: a new input artifact, registered by the operator
through a fresh `intake`, or that human's ruling that the gap does not block
after all -- recorded with `decide` in the words they gave you, and, if the
world model itself has to change, carried out by a re-dispatch of
the `reconcile-*` pass that owns the collection in question, followed by
`rubrica reconcile-seal` again -- no pass writes `01-world-model.json` itself. What does not resume it: you editing
`blocks`, you deciding the gap is probably fine, or `--no-gate`. **`--no-gate`
skips the human review; it does not overrule a blocking gap** -- with no human
in the run there is nobody to make the ruling that lifting the halt requires,
so an unattended run ends here, reporting the gap. Ending there is the correct
outcome, not a failure to finish.

**B5. Human gate 1: the world model.** Present `01-world-model.json` and stop.
The human confirms the model, resolves contradictions, and rules on gaps. This
is the highest-leverage review in the pipeline: every downstream stage
inherits whatever is wrong here, and it is the one artifact small enough to
read carefully. A7 above says what stopping at a gate means and what
`--no-gate` does to it.

Before you present, run `rubrica claim-utilisation --run <run>` and fold its
per-artifact cited/total figures into what you show the human: this is a
report, not a gate -- it always exits 0 on a readable run, so there is nothing
to repair here -- but an input that contributed a handful of its claims is
exactly the kind of fact gate 1 exists to surface, because this is where a
human is already deciding whether the input set was right.

**B6. The round loop, `round = 1..K` where `K = manifest.limits.max_rounds`.**

1. **`rubrica propose-batches --run RUN --round N`, code.** It partitions this
   round's closable holes into byte-bounded batches and writes
   `02-batches/round-N.json`. **If it prints that there are no closable holes it
   wrote no document at all, and there is no round to run** -- record that with
   `decide` and leave the loop, and do **not** run
   `validate --stage propose-batches`, whose "produced no batches artifact"
   finding would accuse a stage that behaved correctly. Report the disagreement
   as well: from round 2 on, the previous round's `rb-score` should already have
   said `converged` if nothing was closable, and at round 1 it means the world
   model declares no cell and no goal at all. In round 1 there is no coverage
   document and that is normal -- every cell and goal is an open hole.
2. **`rb-propose`, one dispatch per batch id in that plan, at most three
   concurrently.** A member is given its own `batch_id` and nothing else --
   never a sibling's, and never any batch's *contents*, which it reads out of
   the plan itself. A batch id is an address, not context. Gate each with
   `validate --stage propose`.

   Three is the same bound B3 puts on the contradict fan-out and for the same
   measured reason: this project's model traffic goes through a shared gateway
   that degrades on concurrent streaming requests each generating substantial
   output -- clean at one to three, 60-90s mid-stream stalls at five, envoy
   `upstream connect error ... connection timeout` at six or more -- and a
   propose member writes a whole batch of scenarios, which is exactly the
   sustained generation that contends. Nothing in the artifacts records that
   the cap was dropped.

   Run `check-refs` **once, after every member has landed**, not per member:
   `refs.check_scenario_parts` reports every batch of the round with no part on
   disk from the moment `02-scenarios/round-N/` exists, so mid-fan-out most of
   them are missing by construction and a finding naming a sibling's batch is
   nobody's defect. It is the same rule B3 and B9 already carry, for the same
   shape of checker.
3. **`rubrica propose-seal --run RUN`, code.** It assembles
   `02-scenarios.json` from every part of every round. Gate with
   `validate --stage propose-seal`.
4. **`rb-score`, a single dispatch** -- the second barrier, for the same
   reason `rb-reconcile-subjects` is the first. It writes
   `03-score/round-N.json`: the rulings, the holes and the verdict, and nothing
   it can compute. Gate with `validate --stage score`.

   **You tell it no round number, and it does not need one:** it derives the
   round the same way each `rb-propose` member does, from the highest-numbered
   `round-N.json` under `02-batches/`. Do not append the round to the dispatch.
   The two named exceptions above are the only text this document lets you append,
   and a round number is neither a finding nor a verdict field quoted from the
   file that holds it -- while the plan already carries the answer for every round
   that was dispatched, including one whose members all declined and therefore
   left no scenario tagged with it.
5. **`rubrica propose-seal --run RUN` again, code.** The same command a second
   time, and the repeat is load-bearing rather than belt-and-braces: the seal is
   a pure function of the parts and the rulings, so this run is what folds this
   round's rulings into `02-scenarios.json`, and step 6 reads that document for
   what each *live* scenario credits. Run it in this order or a folded scenario
   still credits the cell it was folded out of.
6. **`rubrica score-seal --run RUN --round N`, code.** It computes both
   matrices and composes `03-coverage/round-N.json`, publishing it as
   `latest.json`. Gate with `validate --stage score-seal`, then `check-refs`.
7. **Record the round's decision, before you branch on it:**
   `decide --note "round N: <verdict>, <covered>/<total> cells"`. Do it in
   this order. A branch taken first and recorded afterwards loses exactly one
   line -- the round that ended the loop -- and that is the round a reader
   most wants.
8. **Branch on `03-coverage/latest.json`'s `verdict`:**
   - **`continue`** -- increment the round and return to step 1 of this loop,
     if the next round is still within `K`. If `verdict` is `continue` at round `K`, the scoring
     stage should have said `halted_round_cap`; report the disagreement, and
     leave the loop anyway. You never run round `K+1`.
   - **`converged`** -- leave the loop. No closable hole remains.
   - **`halted_no_progress`** or **`halted_round_cap`** -- leave the loop.
   **A `halted_*` verdict halts the loop, not the run.** This is the easiest
   branch in the document to invert, and inverting it throws away every
   scenario the run has already paid for. Proceed to gate 2 and then to
   instantiation with whatever is `active`. The only things that stop the
   whole pipeline are a blocking gap (B4), a stage that failed its gate twice
   (A4), an exit 2 (A3), an unskipped human gate (A7), a `smoke` verdict or
   finding you report rather than repair, the real runs that B11 stops for,
   a pack defect at gate 4 (B12), and the stop at gate 4 when the run's last
   artifact task is rejected or is to be removed (B12a).

**Rule for the denominator, which applies throughout this loop: it can move,
but never silently.** If `rb-propose` or `rb-score` reports that the world
model's goals or capabilities are missing something a scenario needs, that is
an amendment *request*, and it costs: an explicit decision from you, recorded
in `decisions.md`; a re-dispatch of the `reconcile-*` pass that owns the
collection -- `rb-reconcile-goals` for a goal, `rb-reconcile-capabilities` and
`rb-reconcile-outcomes` for a cell -- and then
`rubrica reconcile-seal --run <run> --denominator-version <n+1>`, which is the
only thing that writes the world model and the only thing that bumps
`denominator.version`; and a re-score
against the new version, since `rb-score`'s coverage document must carry a
`denominator_version` equal to the world model's. Never a silent edit, and
never a later stage inventing a goal for itself -- a denominator any stage can
grow after the fact is not a denominator, it is a number that stage can
inflate its own coverage against.

**B7. Human gate 2: scenarios and coverage.** Present `02-scenarios.json` and
`03-coverage/latest.json` and stop. This is the cost gate: it sits here
because the per-scenario fan-outs below are where a run starts spending real
money, and reviewing a scenario list is cheap by comparison.

**B8. Fan out `rb-instantiate`, one member per `active` scenario**, each given
its own `scenario_id`. `active` and only `active`: a `proposed` scenario has
not been ruled on, a `duplicate` was folded into another, and a `rejected` one
is not a test -- instantiating any of them is a defect `check-refs` reports.
Gate with `validate --stage instantiate`, then `check-refs` **only after every
member has finished** -- `refs.check_instances` reports every `active` scenario
with no instance directory from the moment `04-instances/` exists, so
mid-fan-out most of them are missing by construction. That `check-refs` is also
**the reachability gate**: it is where every oracle's `grounded_in.seed_pointer`
is resolved against its own scenario's seed, and it is the last chance to catch
a label that points at nothing before the suite is compiled.

**B9. Fan out `rb-challenge`, one member per instantiated scenario**, each
given its own `scenario_id`. Gate with `validate --stage challenge`, then
`check-refs` **only after every member has finished** -- `refs.check_verdicts`
reports every instance without a verdict from the moment `05-verdicts/`
exists, so mid-fan-out most of them are missing by construction. On a run with
an artifact scenario, run `rubrica calibrate --run <run>` and
`validate --stage calibrate` before that `check-refs`, as B9a says, so that it
never reads a calibration verdict older than the instance files.

Then read each verdict and act:

- **`accept`** -- nothing to do.
- **`re-seed`** -- re-dispatch `rb-instantiate` for that scenario **once**,
  with the adversary's `alternative_answers` **and its `notes`** appended --
  both quoted from the verdict file, never paraphrased -- then re-dispatch
  `rb-challenge` for it. Both fields, because three of the cases `rb-challenge`
  prescribes `re-seed` for produce no alternative answer at all: a call the
  adversary needed that the scenario never declared, an oracle it believes is
  wrong, and its own self-reported anchoring. In those, `alternative_answers`
  arrives empty and the `notes` are the entire reason for the re-seed, so
  appending only the alternatives hands the stage a repair dispatch with nothing
  in it. `rb-instantiate` is written to act on either shape and says what it owes
  you for each. Once is the budget: nothing in the verdict tells the
  adversary whether it is on the first pass or the second, so tracking it is
  yours. If the second verdict is still `re-seed`, stop re-seeding and treat
  it as a rejection below -- `emit` refuses to compile a `re-seed` instance and
  reports a finding no further re-seed can clear, so carrying one to stage 6
  buys nothing. Taking the rejection path does clear it: `emit` checks a
  scenario's status before it ever reads the verdict, so once `rb-score` has
  marked the scenario `rejected`, the instance is skipped rather than
  reported.
- **`reject`** -- the scenario must end up `rejected` in `02-scenarios.json`
  with the coverage recomputed against it, and **that is a re-dispatch of
  `rb-score` followed by both seals, not an edit by you.** `rb-score` is the
  only stage that may *rule* on a scenario's status, and its own invariants
  already cover re-scoring after a rejection arrives from `rb-challenge`; the
  ruling reaches `02-scenarios.json` through `rubrica propose-seal` and the
  reopened row reaches the coverage document through
  `rubrica score-seal --round N` for the round you are re-scoring, in that
  order. Run all three or you have done none of it: the part alone changes no
  document any later stage reads. Because `rb-score` does not read verdicts, the notice A1's
  second exception permits is how the rejection reaches it: append each
  rejected `scenario_id` and, **quoted from its verdict file**, the
  `uniquely_determined` and `derivable_without_guessing` values and the `notes`.
  Quote those fields; do not translate them. `rb-score` has its own
  `rejected_reason` enum and picking from it is its judgment, not yours -- a
  notice reading "ambiguous" has already made that choice for it, which is the
  conclusion-passing A1 forbids arriving in the one dispatch that most invites
  it.

  Gate that dispatch with
  `rubrica validate --stage score --run <run> --rejected <the same ids>`, the
  ids the notice names, before the seals. The option holds the part to the
  notice, which changes only the scenarios it names: each of them is ruled
  `rejected`, and every other scenario keeps the judgment it has in
  `02-scenarios.json`, except a duplicate of a scenario it names, which may
  take a new judgment, since no fold may stay on a rejected scenario. Its
  findings are repaired as any gate's (A4): one re-dispatch, with
  `RUBRICA_REJECT` set to the same ids and the findings appended by
  `RUBRICA_FINDINGS_FILE`.

**A fixed task gets no re-seed.** A task whose one fix passed at gate 4 (B12a)
had its one change in that fix. So a fixed task's `re-seed`, a first one
included, is treated as a rejection, by the `reject` path above, with the
verdict quoted as for any rejection. `check-refs` says so on the task's fix
record: `the fix of <sid> passed, but its verdict is re-seed; a fixed task gets
no second change: reject it: ...`, or `reject` in place of `re-seed`. B12a says
what follows the seals at gate 4.

**Doing nothing after a `reject` is silently green, and doing half of it is
loudly red.** Worth knowing, because it tells you which half you are on your
own for. Leave the scenario `active`: `emit` prunes its package without a word,
the coverage row keeps `covered: true` on the strength of a scenario no test
ships for, and `check-refs` exits 0 -- nothing anywhere compares a `reject`
verdict against a scenario's status. Mark it `rejected` but skip the
re-score and `refs.check_coverage` names the row immediately ("every scenario
crediting it is rejected or a duplicate ... the score stage must recompute
coverage and justify the row as a hole"). So the ruling is the half no
gate will ever ask you for, and the recompute is the half that will not let you
forget -- which is why the ruling and the hole belong in one `rb-score`
re-dispatch, and why the two seals that publish them belong in the same step
rather than in a follow-up you might not make.

**A rejection does not loop back to `rb-propose`.** Not once, not for a cell
that matters. The cell the rejected scenario claimed becomes an honest **hole**
in the coverage report, and the run reports it as one. This is deferred on
purpose rather than forgotten: looping after instantiation makes run cost
unbounded and the experiment much harder to read, and "87%, 3 cells lost to
rejected scenarios" tells a reader more than a 100% that hides how it got
there. The re-score you dispatch is a recompute, and whatever `verdict` it
writes does not reopen the loop -- the loop closed at gate 2, and reopening it
here is precisely the unbounded path this rule exists to close.

**B9a. Calibrate, on a run with an artifact scenario.** A run has one when an
`active` scenario in `02-scenarios.json` names, in its `capability_refs`, a
capability whose `binding.kind` in `01-world-model.json` is `artifact`. The
instance of each such scenario is a task for the target's own gate, and
`rubrica calibrate --run <run>` runs that gate. It is code: it reads the run's
`00-pack/` and each active artifact instance, and writes one verdict for each
instance to `05-calibration/<scenario_id>.json`. On a run with no artifact
scenario, skip this step: there is nothing to calibrate. Record nothing for it
with `record-stage`, since it has no skill (A5).

Run it at three points, each time before the `check-refs` that follows: after
the `rb-challenge` members (B9), after every re-dispatch of `rb-instantiate` or
`rb-challenge` for an artifact instance, and once more when all of B9's
follow-up is done, before gate 3. Each time it is `rubrica calibrate --run <run>`,
then `rubrica validate --stage calibrate --run <run>`, then
`rubrica check-refs --run <run>`. That order keeps `check-refs` from reading a
verdict older than the files it was computed from. Inside the repair below,
the run after a re-dispatch is step 3, after the re-challenge. Do not run it
between steps 1 and 2: until `rb-challenge` has judged the new instance, its
old `accept` still stands, and a failure then would send to step 4 an
instance that no one has challenged.

Its exit codes:

- **0** -- every active artifact instance passed the gate. Nothing is printed.
- **1** -- one line on stdout per failure, each naming a file under
  `04-instances/<scenario_id>/`: a file the gate blames, or one it could not
  read. Repair each instance the lines name, as below. This is not A4's repair
  of a stage: the budget is the instance's, and the steps are these.
- **2** -- halt, with no repair spent. A3 names its known refusals.

**The repair, for each instance the lines name.** The challenge verdict decides
first. An instance whose challenge verdict is `reject` or `re-seed` is B9's, and
you act on that verdict as B9 says. A re-seed (B9) and a calibration repair
spend the same one re-dispatch of an instance, and nothing in the run counts
it: you keep that count, as B9 says of a re-seed, and record each spend with
`decide`, so `decisions.md` shows which instance spent it. For an instance whose
challenge verdict is `accept`:

1. If its one re-dispatch is spent, go to step 4. If not, re-dispatch
   `rb-instantiate` for it, with calibrate's lines that name its files
   appended, verbatim. That is A1's first exception, the gate's own findings;
   `scripts/dispatch-stage.sh` carries the same lines in the file that
   `RUBRICA_FINDINGS_FILE` names. Record the spend with `decide`.
2. Re-dispatch `rb-challenge` for it, and act on its verdict as B9 says: a
   `reject` goes through `rb-score`, and a `re-seed` is treated as a
   rejection, because the one re-dispatch is spent.
3. Run `rubrica calibrate --run <run>` again, then `validate --stage calibrate`
   and `check-refs`.
4. If step 1 sent you here, or if calibrate names the instance again while its
   challenge verdict is still `accept`, reject it: re-dispatch `rb-score` with
   a calibration notice, then
   `rubrica validate --stage score --run <run> --rejected <the same ids>`,
   `rubrica propose-seal --run <run>` and `rubrica score-seal --run <run> --round N`,
   as B9 does for a `reject`. The notice names the scenario id, the reason
   `failed_calibration`, and calibrate's lines for it from its last run,
   verbatim. `scripts/dispatch-stage.sh` builds this notice from
   `RUBRICA_REJECT=<scenario_id>`, and quotes the same findings from the
   verdict file. It is the one rejection notice that names its reason: code
   found the failure, not a judging stage, and `failed_calibration` is the only
   reason that describes it. Calibrate must have run since the
   instance's last re-dispatch, so that the rejection cites the verdict of the
   instance as it is now. `dispatch-stage.sh` refuses, with exit 2, to reject an
   accepted instance whose verdict is out of date.

**A fixed task gets no calibration repair.** When calibrate names a fixed
task's files -- a task whose one fix passed at gate 4 (B12a) -- go to step 4 at
once and reject it with `failed_calibration`, however much of its one
re-dispatch is left: the fix was its one change. `check-refs` then gives its
`calibration failed on this file (05-calibration/<sid>.json): <message>` lines
for that task beside the fix record's `the fix of <sid> passed, but its
calibration does not pass; a fixed task gets no second change: reject it: ...`,
and those calibration lines are no cue for a repair here. B12a says what
follows the seals at gate 4.

After calibrate, `check-refs` names the files a failing verdict blames: the
same failures calibrate printed, so they are this repair's, not a second one
under A4.

**An instance calibrate could not read.** calibrate's line for it names the
file it could not read, and calibrate wrote no new verdict for that instance.
So on this path `validate --stage calibrate` names the verdict as a missing
artifact when the instance has none yet, and `check-refs` names it as missing
or out of date. Those lines are the same failure as calibrate's line, and the
instance is what needs repair, not the verdict. So the steps above come
first: steps 1 to 3, with calibrate's lines for the instance and `check-refs`'
line on its verdict appended to the `rb-instantiate` re-dispatch, verbatim.
Spend no repair under A4 on validate's line, and do not act on the verdict's
line by the next paragraph before step 3. Step 3's calibrate writes the
verdict once it can read the new instance. If `validate` or `check-refs` still
names the verdict after step 3, calibrate cannot read the new instance
either: halt, and report the lines. Halt the same way when the instance's one
re-dispatch is already spent. Step 4 needs a current verdict to cite, and
this instance has none.

**A finding on a file under `05-calibration/`.** `check-refs` names a verdict
there when it is missing, out of date or malformed, and the finding says to
re-run calibrate. For that one, run `rubrica calibrate --run <run>` and gate
again, with no repair spent: the stage is code, and running it writes the
verdict again. If the same finding comes back, calibrate could not write that
verdict: halt, and report the finding with calibrate's lines. Any other finding
on a file under `05-calibration/` -- a verdict for a scenario that is not an
artifact scenario, or for no scenario at all, or one that does not parse and is
not an active artifact instance's -- names a file that calibrate does not write
now and never removes, and that no stage you dispatch writes: halt, and
report it as a harness problem, as A4 says of a repair that cannot be spent.

**B10. Human gate 3: rejects and re-seeds.** Present the verdicts and, on a run
with an artifact scenario, each instance's calibration verdict in
`05-calibration/`, and stop.
Mostly informational -- by this point the expensive decisions are made -- but
it is where a pattern of rejections gets noticed by somebody who can act on
it.

**B11. `rb-emit`, then `smoke`.** Dispatch `rb-emit` like any other stage: it
runs `rubrica emit` once for each format the run needs -- the default for tool
scenarios, `--format aeh` for artifact scenarios -- writes nothing itself, and
reports what was emitted and what was pruned. Gate with `validate --stage emit`
and `check-refs`, and `record-stage --stage emit`. Yes, `rb-emit` runs both of
those itself, and you run them again anyway: a stage's account of its own gate
is a report, not evidence, and this is the last artifact before the suite
ships. (`emit` is in your own `invokes` because a re-emit after an upstream
repair is yours to run, in the format of the output it repairs; the first emit
of a run goes through the skill.)

A line on emit's stderr that starts with `note:` names scenarios that format
does not carry. It is not a finding and does not change the exit code; pass it
on in your report. When it says no format carries a scenario that mixes tool
and artifact capabilities, that scenario ships in neither folder. When `rubrica
emit` exits 2, in either format, that is one of A3's known refusals or a
harness problem: report it, halt, and do not run `smoke`.

Then run `smoke`, with the flag the two folders call for:

```bash
rubrica smoke --run <run>                    # 06-dataset/ has a case, 06-suite/ has no package
rubrica smoke --run <run> --agents <roster>  # 06-suite/ has a package
```

When `06-dataset/` has a case, `smoke` replays every probe calibrate scored
through the judge the dataset ships, and writes `07-replay.json`. That needs no
roster. Add `--agents <roster>` only when `06-suite/` has a package: `smoke`
refuses packages without a roster (exit 2), and on a run with no package a
roster is unused. On a run with both, the one command runs the packages and
the replay.

The roster is the operator's file, like the inputs: if `06-suite/` has a
package and none was supplied, ask for one and stop. Do not invent agents -- a
roster missing the `oracle` or `weak_baseline` role makes the verdict
`inconclusive` by construction, because the oracle is what detects broken
labels and the weak baseline is what detects a trivial suite. Then report
`07-report.json`'s `verdict` and record it:

- **`healthy`** -- a real spread.
- **`broken_labels`** -- the oracle cannot pass its own reference answers.
  Report it as a **suite defect, not an agent result** (refusal condition 6),
  and say plainly that every other number in the report is unreadable until
  the labels or the verifier are fixed.
- **`degenerate_trivial`** -- the weak baseline passes too much, so the suite
  is not testing anything.
- **`inconclusive`** -- too little comparable data, or a roster missing a
  required role.

`smoke` is a gate as well as a reporter: any verdict other than `healthy`
comes back as a finding at exit 1. That is not a stage to repair with your one
attempt -- the repair is upstream, in labels, scenarios, or the roster -- so
report it, record it, and stop.

A `smoke` finding on a case under `06-dataset/` is a suite defect: the judge
the dataset ships, or the pack it imports, scores a probe differently from
Rubrica's scorer, so no score that judge gives can be trusted until it is fixed.
The repair is upstream, in the pack or in emit, so report it as you report a
verdict other than `healthy`, and do not repair it here.

**Then stop for real runs, on a run whose `06-dataset/` has a case.** This
first smoke imports no trial, so on the dataset it runs the replay only. When
the replay is clean, record the stop with
`rubrica decide --run <run> --note "stop for real runs: <the cases to run>"`,
then stop and tell the operator what to run outside Rubrica: each case of
`06-dataset/` with agent-eval-harness, N trials of each, as many as they
choose, each trial a harness run of its own with its own run id, since a
trial's id is the name of its run folder; then

```bash
rubrica smoke --run <run> --runs <folder>
```

with one `--runs` for each run folder, or one `--runs` naming a folder that
holds them. `--runs` takes one path each time it is given, so `--runs a b` is
a usage error (exit 2).

On resume, run that command, with the folders the operator names. It takes no
`--agents` on any run: on a run that also has packages, it runs `06-dataset/`
only and says so in a `note:` on stderr, since the packages were run already.
It imports each run folder as trials under `07-trials/`, scores every stored
trial with the judge the dataset ships, and writes `07-trials.json` and
`07-failures.md`. A score below 1 is not a finding: its causes are what a human
rules on at gate 4. Besides the path of each file it wrote, a line it prints
at exit 1 is one of three kinds:

- `trial <trial> of <sid> has no score: <reason>`, on the trial's
  `trial.json`, is gate 4's. `check-refs` prints the same message, tagged
  `[refs]` where smoke tags it `[smoke]`, and gate 4 presents it (B12).
- A finding of the import on `07-trials/<trial>/<sid>` says to run the case
  again and import it. That is the operator's to do: report it, and stop for
  real runs again.
- Any other line is a suite defect, as above: report it, and do not repair it
  here.

Then run `rubrica check-refs --run <run>`, and go to gate 4 (B12).

**B12. Human gate 4: the real runs.** On a run whose `06-dataset/` has a case,
gate 4 follows the real runs of B11. Once `smoke --runs` has scored them, and
`check-refs` prints no line but gate 4's (below), present
`rubrica gate-brief --run <run> --gate 4` and stop. The brief holds the failure
list of `07-failures.md`, the ruling that stands on each cause, a `Fixes` part
once a task has a fix, the tasks that still need real runs, and the open gate-4
findings. The `Fixes` part has one line for each fix under `07-fixes/`: open,
passed, or failed. A failed fix's line ends `to be removed`, or `removed` once
its task is, or, for the run's last artifact task,
`to be removed, but removing the last artifact task is not supported yet`.
The human rules on each cause of a failed trial with `rubrica rule`:
`agent_error` when the agent was wrong, `task_defect` when the task was wrong,
`pack_defect` when the target pack was wrong. A first
`task_defect` asks for the task's one fix (B12a), and one ruled with
`--remove` for its removal with no fix. **That command is theirs, and it is
deliberately not in your `invokes`**: you never run it, and you do not choose a
ruling for them. Record the stop with
`decide --note "stop at gate 4: <what the brief leaves open>"`, and run no fix
and no removal in the same turn: what to fix or remove is the human's ruling,
and it does not exist until they have made it.

**Which `check-refs` lines are gate 4's.** A line is gate 4's when the brief
lists it under "Open gate-4 findings", which gives each line as `check-refs`
prints it. Each is on `07-trials.json`, `07-failures.md`, `07-rulings.json`,
`07-replay.json`, a file under `07-trials/` or `07-fixes/`, or a file of the
instance of a task whose fix was checked: a task with no real run, a trial with
no score, a cause with no ruling, a ruling or a fix that asks for an action, a
probe of the replay that is not ok, and a trials report or a stored trial that
no longer matches the run. When those are the only lines `check-refs` prints,
and none of them asks for a fix, a fix's next step, a rejection or a removal,
they are gate 4's to present, not a stage defect: spend no repair on them under
A4. Not every line on those files is gate 4's, though. After an emit,
`the replay predates the current 06-dataset; run rubrica smoke again` on
`07-replay.json` is not: it means smoke has not run since the emit, which the
removal path below and B12a are ordered to prevent. Any other line is read as
everywhere else in this walk, by A3 and A4, before gate 4 is presented.

**On resume, after a ruling,** read the rulings in force in `07-rulings.json`
and run `rubrica check-refs --run <run>`, which names each ruling that asks for
an action, on that file or on the task's fix record under `07-fixes/`. If the
operator names new run folders as well, import them first with
`rubrica smoke --run <run> --runs <folder>`, one `--runs` for each, as in B11.
A first `task_defect` on an assertion cause of a task that is still `active`
asks for the task's one fix: `check-refs` says
`<sid> is ruled a task defect (<cause>); fix it once: ...`, and B12a is how. A
`task_defect` asks for the task's removal instead when the task has one ruled
with `--remove`, when it was ruled after the task's fix passed, or when the
task's fix failed its check: `check-refs` then ends its line with
`remove it: dispatch rb-score with RUBRICA_REJECT=<sid>, ...`, and the removal
path below is how. A failed fix of the run's last artifact task is the one
exception: its line ends with
`removing the last artifact task is not supported yet; ...` instead, and B12a
says what to do then. A `task_defect` on a cause that is not an assertion cause
removes nothing: `rubrica rule` refuses one, so only a hand edit writes it, and
the line `check-refs` prints on it is gate 4's to present.

**The removal path**, for the tasks whose `task_defect` asks for their removal,
but not for a failed fix of the run's last artifact task (B12a), in this order.
It is B9's rejection, followed by a new dataset and a new score of the trials:

1. Dispatch `rb-score` once, for every task to remove, with a rejection
   notice: each scenario id, the reason `task_defect`, and the rulings that
   remove it, quoted from `07-rulings.json`. `scripts/dispatch-stage.sh` builds
   this notice from `RUBRICA_REJECT=<scenario_id>`, one id or several, and
   those rulings are the ones it quotes. Then
   `rubrica validate --stage score --run <run> --rejected <the same ids>`. The
   option holds the part to the notice, which changes only the scenarios it
   names: each of them is ruled `rejected`, and every other scenario keeps the
   judgment it has in `02-scenarios.json`, except a duplicate of a scenario it
   names, which may take a new judgment, since no fold may stay on a rejected
   scenario. Its findings are repaired as any gate's (A4): one re-dispatch,
   with `RUBRICA_REJECT` set to the same ids and the findings appended by
   `RUBRICA_FINDINGS_FILE`.
2. `rubrica propose-seal --run <run>`, then
   `rubrica validate --stage propose-seal --run <run>`.
3. `rubrica score-seal --run <run> --round <latest>`, where `<latest>` is the
   round `rb-score` scored: the highest-numbered `round-N.json` under
   `02-batches/`. Then `rubrica validate --stage score-seal --run <run>`. If a
   task to remove is still `active` in `02-scenarios.json`, `rb-score` did not
   rule it rejected: halt, report it, and run neither emit nor smoke, which
   would remove nothing.
4. `rubrica emit --run <run> --format aeh`, which writes `06-dataset/` without
   the task's case, then `rubrica validate --stage emit --run <run>`.
5. `rubrica smoke --run <run>`, with no `--runs` and no `--agents`. It scores
   the trials already stored again, and leaves the removed task's trials out
   of `07-trials.json`, with one note on stderr. Read its lines as in B11.
6. Last, `rubrica check-refs --run <run>`. It comes after smoke because the
   emit writes a new `06-dataset/index.json` and leaves `07-replay.json` as it
   was, so between the two `check-refs` reports that the replay predates the
   current `06-dataset`.

**After the removal path, read `check-refs` as above.** When it names a file
under `06-dataset/`, the dataset was not emitted again since the removal -- a
run that halted between steps 3 and 4, say. Run steps 4 to 6 again, emit
first, with no repair spent. When it prints only gate 4's lines, present gate 4
again, as above, and stop.

**A `pack_defect` in force: report it and stop.** `check-refs` names it on
`07-rulings.json` for as long as the report lists its cause. The pack is what
every task is scored with, so no stage you dispatch can fix it, and removing
the tasks that showed it would only hide it. The fix is the human's: they fix
the pack with `rubrica repack`, then run `rubrica calibrate`,
`rubrica emit --format aeh` and `rubrica smoke` to score the trials again with
it. Run none of these for them. Report each line, record the stop with
`decide --note "stop at gate 4: pack defect in force on <sid> <cause>"`, and
stop. When a task to remove is in force as well, run the removal path first:
the removal is yours to run, and the pack is not.

**Gate 4 passes only on a human's word.** It passes when the brief lists no
open gate-4 finding and the human says that it passes. Record their word, in
the words they gave you, with
`rubrica decide --run <run> --note "human gate 4: <their words>"`: only a
human's note in that form passes gate 4. The console passes gate 4 only on a
line that starts `human gate 4`, so no note in your own words starts with it.
Your own notes at gate 4 start with `stop at gate 4`, which passes no gate.
Never pass it on your own reading of the brief, never because `check-refs`
exits 0, and never by `--no-gate` (A7).

**B12a. The one fix.** A task ruled a task defect at gate 4 gets one fix,
unless the ruling was made with `--remove`, which removes it with no fix. A
task with a fix is removed only if the fix fails or the fixed task is ruled a
task defect again. The fix is its one change: after the fix passes, nothing
re-seeds it or repairs its calibration, and if it is not accepted, it is
rejected. For each task `check-refs` names with
`<sid> is ruled a task defect (<cause>); fix it once: ...`, in this order:

1. Run `rubrica fix-start --run <run> --scenario <sid>`. It copies the task's
   instance and its challenge verdict under `07-fixes/<sid>/before/`, records
   the rulings the fix answers in `07-fixes/<sid>/fix.json`, and prints
   `started: <sid> answers <causes>`. That folder spends the task's one fix.
   An exit 2 is a refusal, with one line on stderr that says why, as when an
   assertion cause of the task has no ruling yet: report the line and stop,
   with no repair spent (A3).
2. Dispatch `rb-instantiate` for the task with
   `RUBRICA_FIX=1 scripts/dispatch-stage.sh instantiate <run> <sid>`: for
   instantiate only, with one slice, the scenario id, and never with
   `RUBRICA_RESEED` or `RUBRICA_FINDINGS_FILE`. The script builds the fix
   notice from `fix.json`: each ruling the fix answers, with its cause's
   evidence from `07-trials.json` when the fix started, quoted. Append nothing
   to it. The dispatch denies the member `rubrica fix-start`,
   `rubrica fix-check` and `rubrica rule`. You run the first two yourself, and
   `rubrica rule` stays the human's, out of your `invokes`.
3. Run `rubrica fix-check --run <run> --scenario <sid>`. It exits 0 whether
   the fix passed or failed, and its line says which:
   `passed: <sid> changed <ids> removed <ids>`, or
   `failed: <sid>: <problem>`. Record that line with
   `decide --note "fix of <sid>: <its line>"`. An exit 2 is a refusal, as at
   step 1. Its third line, `restored: <sid>`, comes only from a fix that failed
   already, when the copy was not back in place: fix-check has put the
   instance and its challenge verdict back as they were before the fix, and
   the fix stays failed (step 5).
4. On a pass, fix-check has removed the task's challenge verdict, so
   `check-refs` says `instance <sid> has no verdict`, and the fix record says
   `the fix of <sid> passed; finish it: ...`. Dispatch `rb-challenge` for the
   task, then run `rubrica validate --stage challenge --run <run>`, then
   `rubrica calibrate --run <run>`, `validate --stage calibrate` and
   `rubrica check-refs --run <run>`, as B9a runs them. Act on the verdict and
   the calibration as B9 and B9a say: a fixed task gets no re-seed and no
   calibration repair. Then run `rubrica emit --run <run> --format aeh`, then
   `rubrica validate --stage emit --run <run>`, then
   `rubrica smoke --run <run>` with no `--runs` and no `--agents`, which scores
   the trials already stored, with no new runs, and
   `rubrica check-refs --run <run>` last. Then present gate 4 again, as B12
   says, and stop.
5. On a failure, fix-check has put the instance back as it was, and the task is
   to be removed: `check-refs` says
   `the fix of <sid> failed its check (<problem>); remove it: ...`. That is
   B12's removal path. If `check-refs` also says
   `04-instances/<sid>/<name> is not the copy before the fix; run rubrica fix-check --run <run> --scenario <sid> to put it back`,
   or says it of `05-verdicts/<sid>.json`, the copy is not back in place: run
   `rubrica fix-check` as the line says, which prints `restored: <sid>`, then
   take the removal path, or, for the run's last artifact task, stop as below.

When `check-refs` names several tasks to fix, take steps 1 to 3 for each; then
step 4 once for the fixes that passed, with one `rb-challenge` member for each
and one calibrate, emit and smoke for them all; then step 5 once for the fixes
that failed, and present gate 4 after both.

**What `check-refs` prints between the steps.** From fix-check to the last
`check-refs` of step 4, its lines name the steps still to come: the task's
missing verdict, a calibration verdict out of date, the task's case in
`06-dataset/` that is not current, a replay and a `07-trials.json` that
predate the new dataset, and the fix record's `finish it:` line. They are step
4's next steps, not stage defects: spend no repair on them under A4. Any other
line is read by A3 and A4.

**A fixed task that is not accepted.** When the re-challenge's verdict is
`reject` or `re-seed`, or calibrate names the fixed task, `check-refs` says
`the fix of <sid> passed, but <why>; a fixed task gets no second change: reject it: ...`.
Reject it by B9's `reject` path or by B9a's step 4, with no re-seed and no
repair. When B9 or B9a rejects a task at gate 4, this one or another, run step
4's emit, `validate --stage emit`, smoke and `check-refs` after the seals,
unless it was the run's last artifact task (below).

**The last artifact task.** When B9 or B9a rejects the run's last artifact
task at gate 4 -- a fixed task, or one that fails calibration after its one
re-dispatch -- so that no `active` scenario in `02-scenarios.json` is an
artifact scenario after the seals (B9a says how to tell), run neither emit nor
smoke: `emit --format aeh` would write no `06-dataset/`. When `check-refs` ends
a failed fix's line with `removing the last artifact task is not supported yet; ...`
in place of `remove it: ...`, run no removal path for it. In either case,
record the stop with
`decide --note "stop at gate 4: removing the last artifact task is not supported yet"`,
present this text to the person as it is, and stop:
`removing the last artifact task is not supported yet; see "The last artifact task cannot be removed" in docs/design/limitations.md`.

**On resume, a fix under way.** An open fix is named on its record:
`the fix of <sid> is open; dispatch rb-instantiate for <sid> with RUBRICA_FIX=1 if it has not run, then run rubrica fix-check ...`.
Do not run `rubrica fix-start` for it again: the fix has started, and
fix-start refuses a task that has a folder under `07-fixes/`. Dispatch step 2
again only when the instance is still, byte for byte, the copy under
`07-fixes/<sid>/before/`, read file by file for each file a member writes:
`seed.json`, `expected.json`, `task.json`, `reference_a.json`,
`reference_b.json` and `rationale.md`. When `before/` has one of them, the file
of that name under `04-instances/<sid>/` is a file, not a link, and `cmp -s`
finds the two the same. When `before/` lacks it, the instance has nothing by
that name either. No other file counts, in either folder: `verdict.json` under
`before/` is the copy of the challenge verdict, and a stray file in the
instance, such as a `.DS_Store`, is no change. `cmp -s` shows you neither
file. Otherwise the dispatch ran and changed the instance, so go straight to
`rubrica fix-check`, step 3: a second dispatch would be a second change. A
passed fix whose task is not scored again yet is named
`the fix of <sid> passed; finish it: <steps>`: take step 4 from the first step
it names, and dispatch `rb-challenge` only when it names it.

**The fix is not a re-dispatch.** The fix spends none of the one re-dispatch
that a re-seed and a calibration repair share (B9a), and you record no spend
for it.

### The branch table

Every branch this document defines, and the next action in each. If you are
ever unsure what to do next, the answer is in this table or in the step it
points at:

| Situation | Next action | Where |
|---|---|---|
| A stage's gate exits 0 | `record-stage`, then dispatch the next stage | A2, A5 |
| A stage's gate exits 1 | Re-dispatch that stage once, findings appended | A3, A4 |
| It exits 1 again | Halt; report both findings sets | A4, refusal 2 |
| Any subcommand exits 2 | Halt; no repair attempt spent | A3, refusal 3 |
| `check-skills` reports findings | Halt before dispatching anything | B0, refusal 1 |
| A gap blocks a stage still to come | Halt; name the gap and the input that closes it | B4, refusal 4 |
| `propose-batches` prints no closable holes | No round to run: record it, report the disagreement, leave the loop. Do not gate the stage | B6.1 |
| Coverage verdict `continue` | `round++`, back to `propose-batches` -- unless the round was `K` | B6.8 |
| Coverage verdict `converged` | Leave the loop; go to gate 2 | B6.8 |
| Coverage verdict `halted_no_progress` or `halted_round_cap` | Leave the loop; go to gate 2. The run continues | B6.8 |
| A stage requests a denominator amendment | Decide, re-dispatch the owning `reconcile-*` pass, re-seal with a bumped `--denominator-version`, re-score | B6 |
| Verdict `re-seed`, first time | Re-dispatch `rb-instantiate` once, alternatives appended, then re-challenge | B9 |
| Verdict `re-seed`, second time | Treat as a rejection | B9 |
| Verdict `reject` | Re-dispatch `rb-score` to rule it rejected, then `propose-seal` and `score-seal`; do not return to `rb-propose` | B9 |
| A run with an artifact scenario, after the `rb-challenge` members or a re-dispatch for an artifact instance | `rubrica calibrate --run`, then `validate --stage calibrate`, then `check-refs` | B9, B9a |
| `calibrate` exits 1 on an accepted instance whose one re-dispatch is not spent | Re-dispatch `rb-instantiate` with calibrate's lines for it, then `rb-challenge`; act on the verdict as B9 says; run `calibrate` again | B9a |
| `calibrate` names that instance again, or its one re-dispatch is spent | Re-dispatch `rb-score` with a `failed_calibration` notice, then `propose-seal` and `score-seal` | B9a |
| `check-refs` says to re-run calibrate, on a verdict under `05-calibration/` | Run `rubrica calibrate --run`, with no repair spent; if the finding comes back, halt | B9a |
| Any other finding on a file under `05-calibration/` | Halt; report it as a harness problem | B9a |
| `calibrate`, `reconcile-seal`, `propose-batches` or `score-seal` refuses an artifact run with exit 2, or `emit` refuses the pack or a suite template | Halt; report its stderr line as a known refusal | A3 |
| After emit's gates, `06-dataset/` has a case and `06-suite/` has no package | Run `rubrica smoke --run <run>`, with no `--agents` | B11 |
| After the replay, `06-dataset/` has a case and no trial is imported yet | Stop for real runs: the operator runs each case with the harness. On resume, run `rubrica smoke --run <run> --runs <folder>`, one `--runs` per run folder, with no `--agents` | B11 |
| A human gate reached, no `--no-gate` | Stop and present the artifact | A7, refusal 5 |
| Gate 4 reached, with or without `--no-gate` | Present `rubrica gate-brief --run <run> --gate 4` and stop. It passes only on a human's word, recorded with `rubrica decide --note "human gate 4: ..."` | A7, B12, refusal 5 |
| `smoke` verdict is not `healthy` | Report it as a suite defect; do not repair it here | B11, refusal 6 |
| A `smoke` finding on a case under `06-dataset/` | Report it as a suite defect; do not repair it here | B11 |
| `check-refs` prints only lines that the gate-4 brief lists as open gate-4 findings, on `07-trials.json`, `07-failures.md`, `07-rulings.json`, `07-replay.json`, `07-trials/`, `07-fixes/` or the instance of a task whose fix was checked, and none of them asks for a fix, a fix's next step, a rejection or a removal | They are gate 4's: present gate 4 and stop, with no repair spent | B12 |
| On resume, `check-refs` says `<sid> is ruled a task defect (<cause>); fix it once: ...` | The one fix: `rubrica fix-start`, `rb-instantiate` with `RUBRICA_FIX=1`, then `rubrica fix-check`. On a pass, `rb-challenge`, calibrate, `emit --format aeh`, `validate --stage emit`, `smoke --run <run>` and `check-refs`; on a failure, the removal path | B12a |
| `check-refs` says `the fix of <sid> is open; ...`, on `07-fixes/<sid>/fix.json` | No `fix-start`. Dispatch `rb-instantiate` with `RUBRICA_FIX=1` again only while each file a member writes is still its copy under `07-fixes/<sid>/before/`, as B12a's resume check reads it; then `rubrica fix-check` | B12a |
| `check-refs` says `the fix of <sid> passed; finish it: ...` | Take B12a's step 4 from the first step the line names | B12a |
| `check-refs` says `the fix of <sid> passed, but <why>; a fixed task gets no second change: reject it: ...` | Reject it, with no re-seed and no repair: B9's `reject` path for a `reject` or `re-seed` verdict, B9a's step 4 with `failed_calibration` for a calibration that fails. Then `emit --format aeh`, `validate --stage emit`, `smoke --run <run>` and `check-refs`, unless it was the run's last artifact task | B9, B9a, B12a |
| `check-refs` says `the fix of <sid> failed its check (<problem>); remove it: ...` | The removal path, after `rubrica fix-check` when `check-refs` also says the copy is not back (next row) | B12, B12a |
| `check-refs` says `04-instances/<sid>/<name> is not the copy before the fix; run rubrica fix-check ... to put it back`, or says it of `05-verdicts/<sid>.json` | Run `rubrica fix-check` as the line says, which prints `restored: <sid>`; then follow the failed fix's own line: the removal path, or the stop for the run's last artifact task | B12a |
| On resume, `check-refs` ends a `task_defect`'s line on `07-rulings.json` with `remove it: ...`: the task has one ruled with `--remove`, or one ruled after its fix passed | The removal path: `rb-score` with `RUBRICA_REJECT`, both seals, `emit --format aeh`, `validate --stage emit`, `smoke --run <run>`, and `check-refs` last | B12 |
| At gate 4, B9 or B9a rejects the run's last artifact task, or `check-refs` ends a failed fix's line with `removing the last artifact task is not supported yet; ...` | Run no emit, no smoke and no removal path. After `rubrica fix-check` when `check-refs` also says the copy is not back (the row for `is not the copy before the fix`), record the stop, present that text to the person, and stop | B12a |
| After a removal, `check-refs` names a file under `06-dataset/` | Emit again first: `emit --format aeh`, `validate --stage emit`, `smoke --run <run>`, then `check-refs`, with no repair spent | B12 |
| A `pack_defect` in force | Report it and stop. The human fixes the pack with `rubrica repack`, then runs calibrate, emit and smoke | B12 |

## 4. Invariants

1. **Every dispatch carries exactly the run directory, the stage name and the
   skill path** -- plus a slice id for a fan-out member, plus a notice A1
   names. Nothing else, ever.

2. **At most two dispatches of the same stage for the same failure.** The
   first, and one repair with the findings appended. A third is forbidden even
   when the second's findings look easy.

3. **No exit 2 ever consumes a repair attempt**, and no exit 2 is reported as
   a stage defect.

4. **Every stage you dispatched has a `manifest.stages` entry** with its
   model, its effort, and the `skill_sha256` of the file it ran. The stages in
   `skills.CODE_ONLY_STAGES` are not among them and are not recorded: you
   dispatch no subagent for `intake`, `survey`, `triage-slices`, `triage-seal`,
   `synthesise-interfaces`, `reconcile-seal`, `propose-batches`, `propose-seal`,
   `score-seal`, `calibrate` or `smoke`, because none of them has a skill.

5. **Every branch is in `decisions.md`**, appended through `rubrica decide`,
   one line each, with the timestamp minted by `decide`.

6. **You wrote nothing but `decisions.md`.** Every other change to the run
   directory was made by a stage you dispatched or a subcommand you ran.

7. **No stage was dispatched against an ungated predecessor**, and no fan-out
   was gated before all its members finished.

8. **The loop ran at most `K = manifest.limits.max_rounds` rounds**, and every
   round has a decision line.

9. **If any gap blocked a stage still to come, the run halted there**, and the
   halt names the gap and the input artifact that would close it.

10. **No human gate was passed without either a human or `--no-gate`, and
    gate 4 not without a human.** `--no-gate` skips gates 1 to 3 only, and
    gate 4's pass is a `human gate 4:` line in `decisions.md`, in a human's
    words.

Before you report a run *completed*, confirm the two things that are yours
rather than any stage's: run `rubrica check-refs --run <run>` once more against
the finished run and confirm it exits 0, and read `manifest.stages` back to
confirm it holds
an entry for every stage you dispatched. **If that exit 0 printed any `[waived] `
line, name each of them in the completion report**, with the artifact each names:
an exit 0 a person's ruling is holding clean is different evidence from a silent
one, and reporting it as though it were silent overstates what you checked.
Unlike a stage, you have no artifact of
your own for a gate to check, so those two checks plus the trail in
`decisions.md` are the only evidence that what you did is what you say you did.
Before you report a run *halted*, the bar is different and no lighter: name the
step it halted at, quote the findings or the gap that stopped it, and say what
would let it continue.

## 5. Refusal conditions

Every condition below is one where the correct output is not a finished run.
The pull on this stage is different in kind from the judgment stages': there is
no story to invent and no label to defer to, and the temptation is always to
keep the pipeline moving -- one more retry, one pasted paragraph that would let
a stage get on with it, one gate skipped because the artifact looked fine, one
artifact edited by hand because a stage is one field away from correct. Every
one of those produces a run that finishes, and a run that finishes is what a
helpful orchestrator is trying to produce. But a finished run whose isolation
was removed, whose repairs were unbounded, or whose gaps were papered over is
worse than a halted one, because a halt is legible and those are not: they look
exactly like the run you wanted.

- **You are asked to declare, change, or reverse a phase.** Refuse, and say
  where the decision lives: `--phase` and `--defer-kind` are `triage-slices`'
  arguments, the operator's to pass before gate 0, and reversing a deferral is
  a re-run of that code stage. Deferring an input kind decides what the run can
  ever know -- nothing downstream of `intake` reads the corpus again -- and you
  hold every human gate after gate 0. An orchestrator that could narrow the
  evidence and then review the result of its own narrowing would make those
  gates unfalsifiable, which is gate 0's argument applied to you. Reading
  `manifest.json`'s `phase` block and skipping the two passes it implies (§3)
  is not declaring one: that block was written before you were dispatched.

- **`check-skills` reports findings.** Halt before dispatching anything. A
  skill whose contract is wrong will produce an artifact in the wrong place or
  invoke a subcommand that does not exist, and that is not a stage defect any
  repair prompt can fix -- it is a file a human edits. Do not dispatch the
  stages whose skills happen to be clean, either: you would be starting a run
  you already know cannot finish.

- **A stage fails validation twice.** Halt and report **both** findings sets.
  Do not dispatch a third time, do not fix the artifact yourself, and do not
  proceed with the artifact as it stands on the grounds that the next stage
  might cope. Both sets matter: what changed between the two attempts is the
  most informative thing anyone debugging that prompt can read.

- **Any subcommand exits 2.** Halt. Do not spend the repair attempt: exit 2
  means the harness is misconfigured -- a path that does not exist, an
  artifact that cannot be read at all, a malformed human-authored file -- and
  re-running the stage cannot change any of that. Report the command, its
  stderr, and stop. The known refusals of A3 -- `calibrate`, two of the seals
  or `propose-batches` refusing an artifact run, and `emit` refusing the pack
  or a suite template -- halt the same way; report each as the known refusal
  it is, not as a misconfigured harness.

- **A gap blocks a stage still to come.** Halt and name the gap and the input
  artifact that would close it. Do not ask a later stage to work around it,
  and do not decide for yourself that the gap looks survivable: the stage that
  recorded it had the claims in front of it and you do not. This is the halt
  the design is proudest of, and reporting it well -- which gap, what is
  unknown, what would close it -- is the whole deliverable in that case.

- **A human gate is reached and `--no-gate` was not passed.** Stop and present
  the artifact for review. Do not proceed on the assumption the human would
  have approved, and do not present it and continue in the same breath. If
  waiting is impossible, that is a fact to report, not a licence to infer the
  approval. Gate 4 is reached the same way with `--no-gate` or without it:
  `--no-gate` does not skip it. Its rulings are the human's, made with
  `rubrica rule`, which you never run -- it is not in your `invokes` -- and
  you do not pick a ruling for them, rule a cause by any other route, or pass
  the gate while a cause has no ruling.

- **`smoke` reports `broken_labels`.** Report it as a suite defect, not an
  agent result. If the oracle -- an agent handed the reference answer -- cannot
  pass its own tasks, then the gold labels or the verifier are broken, and
  every other number in that report is measuring the scoring path rather than
  any agent. Do not re-run `smoke`, do not adjust the roster, and above all do
  not report the run as a result about the agents under test.

- **You are tempted to pass an earlier stage's conclusion into a later
  dispatch to save it re-reading.** Do not. That is the whole contract. The
  concrete triggers, all of which feel like efficiency: pasting the world
  model's gaps into a propose dispatch; telling `rb-instantiate` what the
  scenario is "really getting at"; telling `rb-challenge` which scenarios the
  other adversaries accepted; reminding `rb-score` which pair you thought was
  a duplicate; summarising round 1 for round 2's proposer. Every one of them
  produces an artifact that validates, and every one of them deletes the
  independence that artifact was supposed to demonstrate.

- **You are about to edit an artifact a stage owns.** Stop. A scenario's
  `status`, a coverage number, a gap's `blocks`, a verdict, a seed, a package
  under `06-suite/`, a case under `06-dataset/` -- each has an owning stage,
  and the repair is always a re-dispatch of that stage, never a keystroke of
  yours. This is the same refusal `rb-emit` carries about the suite, one level
  up, and it has the same reason: an artifact you edited by hand belongs to no
  stage, so nothing about it can be attributed, reproduced, or compared
  against another run -- and attribution is the only reason this pipeline is
  built in stages at all.
