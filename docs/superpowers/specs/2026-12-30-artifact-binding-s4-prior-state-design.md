# Artifact binding, S4 addition: review tasks with no earlier state, and what a trial answered

Status: draft for Boaz (2026-12-30). It adds to
`2026-12-24-artifact-binding-s4-design.md`, section 5 ("Gate 4"), for the same
pull request as the one fix for a task defect (s4-pr3).

## Intent

At gate 4 of the S4 acceptance run, 6 of the 24 artifact tasks failed because
of their premise, not because of the agent: sc-r1-b01-10, sc-r1-b01-13,
sc-r1-b02-15, sc-r1-b03-01, sc-r2-b01-12 and sc-r2-b01-14. Each is a review or
revise task. Its seed says, in the strategy text, that epic files or a review
already exist. The pack cannot write them: `epic-task`,
`decomposition-summary` and `decomposition-review` are output types, and the
pack's input types are `strat-task` and `rhai-components` only.

Boaz chose (2026-12-30) to try to fix these tasks rather than remove them.
This addition records why the obvious fix does not work, what can be fixed,
and one gap in how a stored trial is matched to its case.

## Why an earlier-state fix does not work for this target

The first draft of this addition gave the pack an input type for an earlier
decomposition, so that a fix could add the missing epic files to the seed. A
builder check and a reading of the target at its pinned commit show that this
cannot help:

- The eval runs the target's pipeline from its start. The pipeline's state is
  created fresh at the start of every run, and its main sequence always
  decomposes the strategy before it reviews. The review and the revision act on
  the decomposition that run just wrote.
- The decomposition writes epic files under the same names an earlier state
  would use. Earlier files are written over, and any that are not are read as
  the agent's own output.

So a review or revise task whose subject is a decomposition the agent did not
make asks for something the target does not do as the eval runs it. Adding the
earlier state would make the premise true on disk, and the run would still not
use it.

What follows for the 6 tasks:

- **The two revise tasks** (sc-r1-b01-13, sc-r2-b01-14) ask for an end state
  that a fresh decomposition can reach; two of three trials of each reach it.
  The causes that rest only on the missing files can get the S4 design's one
  fix (only the named assertions change). sc-r1-b01-13's one cause is such a
  cause: its assertion follows the missing earlier epic, not the seed.
- **The four review tasks** (sc-r1-b01-10, sc-r1-b02-15, sc-r1-b03-01,
  sc-r2-b01-12) score a review of a decomposition the agent never sees. No fix
  inside the S4 design's rules (the seed stays, only the named assertions
  change, nothing is added) keeps what they ask. For Boaz to rule: remove them
  (their goal rows become task-defect holes), or keep their causes open until a
  later stage gives the generator a way to make such tasks.

The generator gap behind them goes to S5, with the coverage work (issue 99):
propose writes scenarios for capabilities the target does not reach as the
eval runs it. A scenario's premise should be checked against what the pack can
render and what the eval runs, before a task is instantiated.

## What a stored trial answered

### The gap

A stored trial records `input_sha256`, the sha256 of its case's `input.yaml`,
and a trial whose case has another `input.yaml` now is not scored: it must run
again. But emit writes only render_input's `fields` into `input.yaml`, and
writes render_input's `files` (the strategy file and
`.context/rhai-components.txt` for this pack) beside it. A repack or a fix that
changes only those files leaves old trials looking current, and smoke would
score old outputs against the new case. Task 19 did not hit it: the one repack
that changed files changed them only for cases whose trials had not run.

### The change

- At import, a trial records the sha256 of every file of its case, from
  `06-dataset/index.json`, beside `input_sha256`, except `annotations.yaml`.
  That file holds the task and the seed for the judge, and the agent never
  sees it. An assertions fix rewrites it and no other case file, so the stored
  trials stay current after a fix and smoke scores them again.
- A stored trial whose case files differ from those now is not scored, with a
  reason in the form of today's: it answered an earlier case; run the case
  again and import it.
- A trial imported before this change has only `input_sha256`, and is held to
  `input.yaml` alone, as today.

### The limit it leaves

The harness keeps only `input.yaml` as a record of what the agent was given. A
harness run made before a dataset change and imported after it records the new
digests and looks current. The documents say to import a run before the next
`emit`, and the limitation is listed with the others.

## Acceptance

On the Task 19 run copy, after s4-pr3's other tasks:

1. A test case shows a trial going stale when only a rendered file of its case
   changes, and a trial imported before the change held to `input.yaml`.
2. The one fix runs on the causes Boaz rules `task_defect` with a fix: the
   assertions of sc-r2-b01-17, sc-r1-b02-16, sc-r1-b02-09, sc-r1-b01-13 and
   sc-r2-b01-14 that rest on a wrong premise. Smoke scores their stored
   trials again, with no new trials.
3. Gate 4 on the result: each remaining cause gets its ruling.

## Calls made in this addition (Claude's proposals)

- The earlier-state fix is withdrawn, for the reason above, rather than built
  and tried on the cluster: the target's start-from-scratch order is in its
  code at the pin, not a matter of how one trial behaves.
- The trial-match change records digests at import and documents the limit,
  rather than writing a digest of the other files into `input.yaml`. The second
  would close the limit, but it changes every case's `input.yaml`, so every
  stored trial would run again.
