# The artifact contract

Rubrica's stages are dispatched in the order
[`docs/concepts/pipeline.md`](pipeline.md) describes. This document is about
the rule that governs *how* each dispatch happens, the run directory that
rule produces, and the two layers that check what lands in it.

## The one architectural rule

**Artifacts on disk are the only channel between stages.** A stage is
dispatched with exactly three things: the run directory, the stage name, and
the path to its skill file. No conversational context is threaded through. If
a stage needs a fact, it reads it from an artifact, or it does not have it.

Fan-out members get a fourth thing: the id of their own slice. Each fan-out
stage, in pipeline order, and the id it is given:

- `triage-rule` — `slice_id`, one member per slice of the catalogue;
- `extract` — `artifact_id`, one member per registered input;
- `reconcile-contradict` — `subject_id`, one member per subject;
- `propose` — `batch_id`, one member per batch of the round;
- `instantiate` — `scenario_id`, one member per active scenario;
- `challenge` — `scenario_id`, one member per instance.

That id is an address, not context: it tells a member which file to open,
never what a sibling concluded. It is never a sibling's id. The list is the
set of stages `scripts/dispatch-stage.sh` accepts a slice id for, and
`tests/unit/test_docs_accuracy.py` fails if the two disagree.

`reconcile-contradict`'s slice shows what "address" means most sharply: its
`subject_id` narrows what it must *compare*, not what it may *read*. Inside its
own subject it reads every claim from every input file, because comparing two
inputs is the one thing no input-scoped member could do at all.

### What the orchestrator may append to a re-dispatch

Exactly two things, and both are verbatim machine text, never paraphrased:

- a repair's gate findings — the exact lines a check layer produced, unedited;
- a re-seed's verdict fields — the exact fields `rb-challenge` wrote when it
  ruled `re-seed`, unedited.

A paraphrase is the orchestrator's conclusion wearing a finding's clothes: the
moment the orchestrator summarizes *why* a stage failed instead of quoting
what failed, its own judgment has entered the dispatch, and the artifact
contract is broken for that one round even though every file still validates.

### Why this is a rule, not a check

Nothing on disk can catch a violation of the one architectural rule. A
dispatch that pastes in "helpful" context — a summary of the world model, an
excerpt of what an earlier stage concluded — removes the fan-out isolation the
design was chosen for, and the artifact the stage then writes still validates
against its schema and still passes every reference check. The contamination
lives only in the dispatch itself, which no artifact records.

- For the tooling that dispatches one stage in isolation, by hand, see
  [`docs/guides/invoking-rubrica.md`](../guides/invoking-rubrica.md).
- For why this is called the weakest link in the whole design — no schema, no
  `check-refs`, and no digest can detect a violation after the fact — see
  [`docs/design/limitations.md`](../design/limitations.md).

## A run on disk

One directory per run is the whole state of the system. There is nowhere else
state hides — not in a database, not in an agent's context window between
dispatches, not in a cache.

```
runs/run-20260810-051723/
├── 00-catalogue.json        # every candidate survey found, one bounded digest each
├── 00-adoptions.json        # manufactured artifacts adopt-projection admitted
├── 00-slices.json           # how triage-slices partitioned the catalogue
├── 00-slices/<slice-id>.json        # one shard per slice, what triage-rule reads
├── 00-objective.json        # triage-objective's verdict on the corpus map
├── 00-dispositions/<slice-id>.json  # triage-rule's rulings, one part per slice
├── 00-audit.json            # triage-audit's pass over the parts
├── 00-triage.json           # one disposition per candidate, plus deficiencies and projections
├── manifest.json            # inputs, hashes, limits, per-stage model + skill hash
├── decisions.md             # append-only lab notebook
├── waivers.json             # human-written waivers of check-refs findings, if any
├── 00-inputs/               # byte copies of every registered input
├── 00-pack/                 # the run's copy of its target pack, when intake was given one
│   ├── target.json          # the target document, the one file check-refs reads
│   ├── parse_output.py
│   ├── render_output.py
│   ├── render_echo.py       # optional
│   ├── render_input.py      # optional: a seed to one case's input fields and files
│   └── context/             # optional: fixed files, such as notes an agent reads; no score reads them
├── 01-claims/
│   ├── api-json.json        # one file per input artifact
│   ├── notes-md.json
│   └── trace-json.json
├── 01-subjects.json         # which claims each subject covers
├── 01-contradictions/<subject-id>.json  # one part per subject
├── 01-capabilities.json     # the reconcile partials, one per pass ...
├── 01-outcomes.json
├── 01-entities.json
├── 01-goals.json
├── 01-gaps.json
├── 01-services.json         # ... the last of them groups operations into services
├── 01-interfaces/<service-id>.json  # one OpenAPI document per service
├── 01-world-model.json      # capabilities, entities, goals, invariants,
│                            # contradictions, gaps, frozen denominator
├── 02-batches/round-N.json  # the round's closable holes, split into batches
├── 02-scenarios/round-N/<batch-id>.json  # propose's parts, one per batch
├── 02-scenarios.json        # every round's scenarios, with status
├── 03-score/round-N.json    # score's part for the round
├── 03-coverage/
│   ├── round-1.json
│   └── latest.json          # the pointer the next round reads
├── 04-instances/<scenario-id>/
│   ├── seed.json            # the world, distractors included
│   ├── expected.json        # the oracle, derived from that seed (a tool scenario)
│   ├── task.json            # an artifact scenario's task, in place of expected.json
│   ├── reference_a.json     # ... and its two reference record graphs
│   ├── reference_b.json
│   └── rationale.md         # which near-misses exist, and why
├── 05-verdicts/<scenario-id>.json
├── 05-calibration/<scenario-id>.json  # the calibration verdict of an artifact instance
├── 06-suite/<scenario-id>/   # the emitted task package
├── 06-dataset/              # the emitted agent-eval-harness dataset, for artifact scenarios
│   ├── cases/<scenario-id>/ # one case: input.yaml, annotations.yaml, the files the agent reads
│   ├── judge/               # the judge the harness runs, with the pack files it reads
│   ├── index.json           # the sha256 of every other file, and what it was built from
│   └── groups.json          # each case's capability refs
├── 07-report.json
├── 07-replay.json           # smoke's replay of each calibration probe through the shipped judge
├── 07-trials/<trial-id>/<scenario-id>/  # one case of one harness run folder, imported by smoke
│   ├── trial.json           # where it came from, its exit code, and each file's sha256
│   └── files/               # the files the judge is given, at their paths in the case folder
├── 07-trials.json           # smoke's scores of the stored trials, task by task
├── 07-failures.md           # the failure list, rendered from 07-trials.json
├── 07-rulings.json          # a human's rulings on the causes 07-trials.json lists
├── 07-fixes/<scenario-id>/  # the one fix of a task ruled a task defect
│   ├── fix.json             # the rulings it answers, the copy's sha256s, and its check
│   └── before/              # byte copies of the instance and its verdict before the fix
├── superseded/<stage>/<slice-id>/<n>/  # a re-dispatched member's earlier output,
│                            # moved aside by the dispatcher; read by nothing
└── measurement/             # outputs of the measurement tools, not of stages
    ├── recall.json          # recall against a gold set, and its rendering
    ├── recall.md
    ├── review/
    │   ├── sample.json      # the sample drawn for human review
    │   └── packet.md        # what the reviewer reads
    └── smoke/<role>/<scenario-id>/  # one directory per smoke-run task
```

The `00-` files above `manifest.json` sit there because they exist before a
run has one: `survey` writes the catalogue, the triage family writes its
slices, objective, dispositions and audit, and `triage-seal` writes the triage
record, all before `intake` mints `manifest.json` and `00-inputs/` — the
numbering in the directory names stays intake's regardless, since intake is
still what fixes the run's identity. A run that skips the survey/triage path
(`intake --input`, hand-picked files) simply never writes any of them.

`00-pack/` is there only when `intake` was given a target pack (`--pack`, on
either path). Intake copies the pack's own files and records the sha256 of each
in the manifest's `pack` field. `check-refs` re-hashes the copy, and it reads
only `target.json`, as JSON: no check runs the pack's modules.

An instance in `04-instances/` holds one of two file sets, by its scenario's
binding kind. A scenario whose capabilities are artifact-bound gets
`task.json`, `reference_a.json` and `reference_b.json` beside its seed, the
inputs of the artifact verifier. Any other scenario gets `expected.json`.
`check-refs` reports a file of the other set, and an artifact instance without
its task or one of its references.

The tree names every path `src/rubrica/paths.py`'s `RunPaths` defines, and
`tests/unit/test_docs_accuracy.py` fails if one is missing. What each file
holds, field by field, is in
[`docs/reference/artifacts.md`](../reference/artifacts.md).

## Two check layers

- **Layer 1** — `rubrica validate --stage X`: JSON Schema, one schema per
  artifact kind. Schemas live in `src/rubrica/schema/*.json`, shipped as
  package data; `validate.STAGE_ARTIFACTS` maps each stage to the artifact
  kind(s) it must produce, so a stage that wrote none of them fails layer 1
  rather than passing on an empty output. This is the *is-this-file-shaped-
  correctly* layer.
- **Layer 2** — `rubrica check-refs`: cross-artifact references, seed
  conformance, reachability, and invariant evaluation. This is the *do-the-
  files-agree-with-each-other* layer.

A stage's output must clear layer 1 before the orchestrator dispatches the
next stage; the barrier and gated stages also clear layer 2 before their gate.

### What layer 2 does not do

Layer 2 checks that an element *references* a resolvable claim — the claim id
it cites exists somewhere in `01-world-model.json` — never that the claim
*supports* what the element says. Support is semantic: whether a claim's text
actually backs the assertion built on it is a judgment call, not a mechanical
property a reference check can compute, so this document does not pretend one
exists. Do not invent a mechanical check for it. Two real defects lived under
exactly that hole in the golden fixture itself, and **neither check layer ever
objected to either of them** — that is the load-bearing part. What surfaced both
was a live dispatch of the single-pass `rb-reconcile` that the `reconcile-*`
family replaced, which reported one of them — a capability
whose described behaviour no claim in the set supports — as a *gap*; both were
then confirmed by a human reading `tests/toy.py`. A prompt noticing and a person
reading, in other words, and no check in between.

That gap is deliberate, not an oversight: matching an element's prose against
the claim it cites is a human's call, made at the gate that follows the
stage — not a rule layer 2 can enforce.

## The exit-code contract

| Code | Meaning |
|---|---|
| `0` | clean |
| `1` | findings, one per line on stdout |
| `2` | usage error, or an unreadable/misconfigured run |

Two invariants follow from that split, and this repository has violated both
of them before:

- **A stage defect must never surface as `2`.** A malformed artifact — a
  coverage document with `pct: "half"`, a scenario missing a required field —
  is a repairable failure of the stage that wrote it, and belongs on the `1`
  side even when the failure is an unexpected exception rather than an
  anticipated finding.
- **A `1` must never have empty stdout.** An orchestrator that branches on `1`
  and finds nothing to read on stdout has no findings to hand back as a repair
  prompt, and retries blind.

A third rule was learned the hard way, after both of the above were already
enforced: **a `1` must name the *right* artifact.** `check-refs` run over an
unreadable `01-claims/` once reported four fabricated `no such claim`
findings against a world model that was, in fact, correct — because the
directory listing that fed the check swallowed the permission error and
reported the directory as empty rather than unreadable, and an empty claims
set makes every claim id in the world model look invented.

### Why the split matters to a caller

A `1` is a repairable stage defect worth one retry: hand the findings back to
the stage that produced the bad artifact and let it try again. A `2` means
retrying cannot help — the harness itself is misconfigured, or the run
directory cannot be read — so the orchestrator's one bounded repair attempt is
reserved for `1` and never spent on `2`.

### The mirror rule

A filesystem problem must never surface as `1` either. `Path.glob` swallows
`EACCES` and yields nothing, so a check running over a directory it cannot
read used to announce *absence* — "stage 'extract' produced no claims
artifact" — when the true condition was that the input could not be read at
all. That is the same defect that produced the four fabricated findings above,
traced to its root cause: a directory listing must distinguish "this does not
exist" from "this exists and I cannot read it," and only the second belongs at
exit `2`.

Every listing of an artifact a check reads goes through
`paths.list_dir`/`paths.list_json` rather than a bare `glob` or `iterdir`
call, specifically because both of those raise `UsageError` — and therefore
map to exit `2` — on a directory that cannot be read, instead of silently
reporting it as empty. Transcript logs are a separate class and are globbed
directly: they are an agent's output being collected, not an artifact a gate
resolves references against, and the one that lives inside the run
(`smoke.py`'s clearing of a role's log directory) handles the `OSError` on the
spot — a transcript it could not clear is exactly the transcript it must not
score, so it returns that as a note instead of failing the run.

## The two checks worth understanding

**The reachability gate.** Every data assertion in a gold label carries a JSON
Pointer into its *own* scenario's seed. A positive assertion must resolve that
pointer with the value present; `answer_excludes` must resolve to nothing.
Resolution happens against that scenario's `seed.json` and nothing else, so a
label can never assert something true only of a different scenario's world —
it cannot reach another scenario's seed at all.

**The denominator check.** `denominator.capability_cells`, frozen once by
`reconcile-seal`, must equal the real number of **drivable** capability ×
outcome-class pairs the world model declares. Whether a capability's pairs are
drivable depends on its binding's kind (`refs.binding_is_drivable`). A tool
binding must declare a `binding.tool`, which is what `emit` needs to turn the
capability into a tool call. When the world model carries a `services` list
(even `[]`), that `binding.tool` must also be exactly the name of one of
`services[].tools[]`. A world model with no `services` key keeps the older
rule, any `binding.tool`. An artifact binding is drivable when every type in its
`artifact_types` is an output type of the run's target pack,
`00-pack/target.json`. A run with no pack has no output types, so none of its
artifact bindings is drivable. A run whose pack is not usable has none either,
and the seals, the loop and the reports do not count its artifact cells in
silence: the seals and the loop refuse, and the reports say so. A system
binding is never drivable. A cell
on a capability with no binding, bound to something that is not an agent tool
(an HTTP route, a function), bound to a type that the pack does not write, or
with a system binding, is a scoring target that the agent cannot drive. So
counting it inflates the denominator the whole experiment is scored against;
`score-seal` accounts for each one as a computed `unreachable` hole instead. A
miscount here corrupts every coverage percentage computed downstream, and
nothing else in the pipeline would notice — the numbers would simply be
confidently wrong from that point on. Now that the count is
arithmetic done by code rather than a claim a prompt made about its own output,
this check is closer to an identity than it was;
`docs/design/limitations.md` records what that costs, and what the drivability
predicate cannot express.

## The skill contract

Every `SKILL.md` under `src/rubrica/skills/rb-*/` carries a `## Contract`
block: exactly one TOML fence, declaring `stage`, `reads`, `writes`,
`schemas`, and `invokes`. Below that block, five sections are mandatory, in
this order: Inputs, Output, Method, Invariants, Refusal conditions.

`rubrica check-skills` holds each contract's declared names to the code that
owns them:

- every `reads`/`writes` entry must name a real `paths.RunPaths` attribute;
- every `schemas` entry must match what `validate.STAGE_ARTIFACTS` requires
  for that stage;
- every `invokes` entry must name a real `rubrica` subcommand.

It validates the *names* — that each one resolves to something the code
actually has — never whether the declared set is the *right* one. A `reads`
list can be complete, over-broad, or missing something the stage's own prose
depends on, and `check-skills` passes all three; only reading the prose
against what it actually needs catches that.
