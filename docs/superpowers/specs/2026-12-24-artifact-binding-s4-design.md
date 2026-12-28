# Artifact binding, stage S4: the artifact dataset, smoke on real runs, and gate 4

**Date:** 2026-12-24 (first draft 2026-12-21). **Author:** Boaz Carmeli, with Claude. **Status:** approved by Boaz,
2026-12-24.
**Parent design:** `docs/superpowers/specs/2026-12-03-artifact-binding-design.md` (sections 8 and 10, "What must
not break"). **Previous stage:** `docs/superpowers/specs/2026-12-13-artifact-binding-s3-design.md` (merged as PRs
93 and 98).

## Intent

Milestone 1 is that Rubrica's own pipeline produces epicbench-like tasks for epic-creator, as an agent-eval-harness
dataset. S1 to S3 built the parts that score, admit and generate an artifact task, up to gate 3. S4 ships the tasks
and tests them against the real target:

- `emit` writes the artifact tasks as an agent-eval-harness dataset, with Rubrica's verifier and the target's
  parser as its judge.
- Smoke checks that the shipped judge scores the references and probes as `calibrate` did. Then it scores real runs
  of the target, and lists every cause of each lost score.
- At gate 4 a person rules each cause an agent error, a task defect or a pack defect. A task with a defect gets one
  fix that may only correct the defect. If the fix does not hold, the task is removed. A pack defect is fixed in the
  pack, and the tasks are checked again.

## Changes to the work plan

The 2026-12-03 design is a dated record and is not edited, so the changes are recorded here.

- **A3 moves to S5.** The static comparison of 2026-12-20 found that the generated epic-creator tasks miss most
  numbered rules, and that Rule 19 has no task: the rules are entity invariants, and invariants are not coverage
  targets (issue #99). S5 is "rule families as coverage targets" (Boaz, 2026-12-20). S4 is not widened.
- **The pack builder becomes S6.** The S3 design named it S5 (Boaz, 2026-12-21).
- **A new S7, "bindings and formats"** (Boaz, 2026-12-24). It makes every binding kind work in every output format,
  and it takes the rest of issue #37 (see "Later work").
- **S4's acceptance** is the run below ("Acceptance"), not A3.

## Goals

1. `emit` writes one output format per call, chosen by an option: `--format harbor`, the default, or
   `--format aeh` (agent-eval-harness) (Boaz, 2026-12-24). In S4 the Harbor format carries tool tasks, exactly as
   today, and the aeh format carries artifact tasks. Each format lists the tasks it cannot carry, so no task is
   dropped without a note.
2. The shipped judge scores an output folder the way `calibrate` scores a graph: the same parser, the same verifier
   and the same `target.json`. A refusal is never a score.
3. Smoke replays each artifact task's references and probes through the shipped judge, and scores real runs of the
   target from a harness run folder. For each real run below 1.0 it lists every cause of the lost score:
   parser problems, validity penalties and failed assertions, with the records involved.
4. Gate 4 is a human gate after smoke. Its rulings are recorded in a file, and code acts on them.
5. Every tool-bound run gives the same Harbor bytes and the same smoke report as before.

## Non-goals

- Rule families as coverage targets, and acceptance test A3: S5.
- The pack builder: S6.
- `--scope agent|system` (issue #37): S7 (see "Later work"). The S3 design had put it in S4, as
  emitter work. That reason does not hold: a `system` capability is never drivable, so no test for one is ever
  proposed, and at emit time there is nothing for `--scope system` to choose.
- Changes to agent-eval-harness or to the Harbor output.
- Model-proposed rulings at gate 4 (Boaz, Q9: gate 4 is human only for now).
- A format that carries the other binding kind: tool tasks in the aeh format, or artifact tasks in Harbor. This is
  S7 work (see "Later work").

## Anti-goals

- A refusal scored as 0. The harness counts a `None` score or an exception as an error, so the judge returns `None`
  with a reason, or raises.
- Two scorers. The shipped judge must give the same score as `calibrate` for the same files. A difference is a bug
  in one of them, never something to explain away.
- A fix after smoke that makes a run pass. A fix may only correct the defect.
- A tool-bound number that changes.
- Rubrica growing its own agent runner: workspaces, sandboxes, cost caps, long jobs.

## Constraints

The parent design's "What must not break" holds in full. In addition:

- The exit-code contract for every changed subcommand: 0 clean; 1 findings, one per line on stdout, naming the
  right artifact, and a 1 never has empty stdout; 2 usage error or unreadable input. The unreadable-input paths are
  tested.
- `emit` stays deterministic: the same inputs give a byte-identical dataset.
- `src/rubrica/suite/verify_artifacts.py` stays standard-library only. The epic-creator parser may import `yaml`
  (Boaz, Q5), so the judge needs PyYAML where it runs. The harness's judge environment has it; smoke's verifier
  environment (`-S`, scrubbed `PATH` and `PYTHONPATH`) does not.
- The harness is pinned: agent-eval-harness v1.69.0 at commit 1c04462 (Apache-2.0, Python 3.11 or later). Its judge
  interface is `function(outputs=...) -> (score, rationale)`, where `outputs` holds `files` (the declared output
  paths of the run's case folder), `annotations` (from the case's `annotations.yaml`), and the content of each
  case file an annotation names.
- `test_docs_accuracy.py` fails until the documents match the code, so each PR updates its documents.
- Commits are signed and signed off (`git commit -S -s`), with an `Assisted-By` trailer.

## Corrections to the parent design

A survey of `main` at 72611d7 found these. The design below follows the corrected version.

1. **emit refuses the whole run today, with exit 2.** If any active scenario is artifact-bound, `emit` raises a
   usage error, so the 14 tool scenarios of the epic-creator run were not emitted either. S4 replaces the refusal.
2. **The parent design says emit picks the emitter from the run manifest. S4 uses an emit option instead.** No
   manifest field names an emitter today. A manifest field would fix one format for the whole run, at intake. But
   one run can hold tool tasks and artifact tasks, and in S4 each format carries only one of the two kinds. With
   `--format`, the operator runs emit once per format and ships both.
3. **`06-suite/` assumes Harbor.** `check_suite`, `summary.SUITE_FILES`, the console and smoke all expect a Harbor
   package there. The dataset needs its own folder.
4. **The judge is not standard-library only** (see Constraints), and `pack.py` imports Rubrica, so the dataset
   ships its own small glue.
5. **`render_input` is never called, and epic-creator's pack has none.** An epic-creator case also needs context
   files: the component list and architecture notes. The component list can come from the seed. The architecture
   notes have no source in Rubrica's data, and a pack directory allows only its five named files.
6. **A dataset alone does not run.** The harness also needs the target's eval config and a profile overlay that
   points at the dataset and names the judge. The input field names (`strat_id`, `strategy_title`,
   `strategy_markdown`) and the skill's arguments are the target's, so the pack must give them.
7. **N runs per task needs a schema change.** The smoke report has one result per task and no trials, and
   `check_report` recomputes the report.
8. **"oracle is reference_a, weak baseline is mute, no run" does not match smoke.** Every smoke role is a command
   that runs. For artifact tasks S4 replaces the oracle and weak roles with a replay through the shipped judge.
9. **"Calibration outputs, for audit."** The calibration verdicts keep scores, not graphs or files. Writing probe
   files at emit time would make emit load pack code, which today only `calibrate` does.
10. **Gate 4, then emit again, is a loop.** The stage list is linear, and the diagram rules show no arrow back. The
    scenario list's `rejected_reason` has no `task_defect`. The console hard-codes gates 0 to 3 in two places.
11. **The group file.** epicbench groups by its authored `family`. "Family" is not a Rubrica concept, so the design
    must name what groups tasks.
12. **Name clash.** "Digest" already names the survey digest (`digest.py`). S4 calls its list the **failure list**.
13. **The epic-creator parser drops fields whose value is false, zero or empty.** It will ship as the judge and
    decide every score, so it is reviewed before it ships.

## Approaches: who runs the target for real

Boaz chose A (2026-12-24).

| | Approach | Trade-off |
|---|---|---|
| **A** | **Runs outside Rubrica (chosen).** The harness, or the cap-evolve runner, runs the dataset's cases on the cluster, 3 trials each. `rubrica smoke --run DIR --runs HARNESS_RUN_DIR` reads each case's output files, scores them with the shipped judge, and writes the report and the failure list. | Rubrica needs no workspace, sandbox, cost or long-job logic, and the runs use tooling that already ran epicbench. Smoke becomes two steps (run, then import), and the run step is outside the pipeline's own record. |
| B | **Smoke calls the harness itself,** through a roster command that wraps the harness scripts. | One command, but smoke becomes a job of hours that must run inside a cluster job, and Rubrica must pass the harness its configuration. |
| C | **Smoke gets its own runner.** | The most work, and it repeats what the harness does. |

## The design

### 1. emit: one format per call

- `rubrica emit --run DIR [--format harbor|aeh]`, with `harbor` as the default (Boaz, 2026-12-24).
  - `--format harbor` writes a Harbor package in `06-suite/<sid>/` for each active, accepted tool scenario,
    byte-identical to today.
  - `--format aeh` writes an agent-eval-harness case in the new `06-dataset/cases/<sid>/` for each active, accepted
    artifact scenario.
- A scenario that the chosen format cannot carry is not emitted, and emit says so. It prints one note on stderr
  with the count and the format that would carry those scenarios, and exits 0. The run summary and the gate-4
  brief count the scenarios that no emitted format carries. This is not a finding (exit 1), because exit 1 tells
  the orchestrator that a re-dispatch can repair the run, and none can.
- So a run with both kinds needs two emits to ship everything. The two outputs are in separate folders, and
  neither emit touches the other's folder.
- The exit-2 refusal of artifact tests goes. The failures a re-dispatch can fix stay findings (exit 1), as now. A
  tool-only run with the default format behaves exactly as today.
- `emit` stays one stage with one `rb-emit` skill. The new writer is a separate module, `emit_aeh.py`, as the
  parent design names it. `emit.py` stays "the only Harbor-aware module".
- emit loads pack code only for `render_input`, and only for artifact scenarios. A pack import failure is exit 2,
  as in `calibrate` (it names the `packs` extra).

### 2. The dataset

Per case, `06-dataset/cases/<sid>/`:

- `input.yaml` and the input files the agent reads, from the pack's `render_input(seed)`. For epic-creator: the
  strategy file under `artifacts/strat-tasks/`.
- `.context/`: the context files. For epic-creator: the component list, from the seed, and the architecture
  notes. An epicbench seed names its notes in an `architecture` list; a Rubrica seed has no such field, so every
  case gets every note (Boaz, 2026-12-24).
- `annotations.yaml`: provenance (run, scenario, capability, the gate and challenge verdicts) and the names of the
  case's contract files. The agent never sees annotations.
- `task.json` and `seed.json`, the contract the judge reads.

Once per dataset, `06-dataset/`:

- `judge/`: `verify_artifacts.py`, the pack's `parse_output.py` and `target.json`, and a small glue module,
  `rubrica_judge.py`, with `judge(outputs=None, **_) -> (score, rationale)`. The glue parses the declared output
  files with the pack's `parse(files, seed)` and scores the graph with `score_graph`.
  - Bad output from the agent is a score, not a refusal. A missing file, malformed front matter or a file that is
    not text is a problem the parser reports, so the run is incomplete and scores 0, with the reason. The parser
    review makes sure the epic-creator parser reports these and does not raise.
  - `(None, reason)` is only for a judge that cannot work: no contract in the annotations, a judge file missing,
    or an exception inside the parser or the verifier. Such an exception is a judge bug, not the agent's fault.
  - Smoke counts `None` trials apart from scored ones, and gate 4 cannot pass while any trial is `None`. The
    harness drops errors from its mean, so an uncounted `None` would make the agent look better than it is.
- `profile.yaml`: a harness profile overlay that points `dataset.path` at `cases/` and names the judge module and
  function. The target's own eval config stays the target's.
- `groups.json`: the grouping data a later train, val and test split needs. Each case maps to its cell and its
  `capability_refs` (a list, since one task can name several capabilities). S4 chooses no split. The split rule is
  later work, and S5's rule families may change what a group is.
- `index.json`: the cases, with the sha256 of every file, so a reader can check the dataset.

The pack format gains:

- `render_input.py` for epic-creator (`render_input(seed) -> {path: text}`), which also returns the `input.yaml`
  fields;
- an optional `context/` folder of fixed files (for epic-creator, the architecture notes), which intake copies and
  hashes like the other pack files. Every case gets every file in it, and `rb-instantiate` and `rb-challenge` do
  not read them (Boaz, 2026-12-24). A note that conflicts with a task shows at gate 4, as a task defect.

The epic-creator pack stays outside the repository, as in S1 to S3, because the repository is public and
epicbench is not. The repository's tests use the toy pack, which gains a `render_input.py` and a `context/` file.
The epic-creator changes (`render_input.py`, `context/`, the parser review) go into a new copy of that pack, and
the acceptance run checks them. Earlier copies of the pack stay as they are.

### 3. The shipped judge, and its check

- The judge's score for a set of files must equal `calibrate`'s score for the graph the same parser makes. A test
  holds this on the toy pack and on the epic-creator pack, for each reference and probe.
- Smoke runs the replay. For each artifact case it rebuilds the graphs that the calibration verdict scored: the
  two references and each probe the verdict records. It renders each one to files through the pack's `render`,
  then scores the files through the **shipped** judge in a separate Python process, with PyYAML available.
- Each replay score must equal the score in the calibration verdict, within `calibrate`'s tolerance. The
  thresholds were applied at `calibrate`, so the replay checks equality, not thresholds. A difference is a finding
  (exit 1) that names the task and the reference or probe, and gate 4 cannot pass while one is open. This is the
  test of the test: it uses the judge as shipped, not the code that made it.
- The epic-creator parser is reviewed before it ships, starting with the dropped false, zero and empty fields. A
  parser fix may change scores. If it does, the pack changes after intake (section 6), and the A1 parity check
  against epicbench's own scorer runs again.

### 4. Smoke for artifact tasks

- `rubrica smoke --run DIR` on a run with artifact cases runs the replay, and needs no roster for them.
- `rubrica smoke --run DIR --runs HARNESS_RUN_DIR` also imports real runs: for each case and trial in the harness
  run folder, it reads the declared output files and scores them with the shipped judge.
- Smoke reads the run folder layout that the pinned harness writes. Either runner works: the cap-evolve runner's
  cluster job runs the harness and keeps the harness's own run folders under `harness_runs/`. The builder takes
  the exact layout from the pinned harness.
- The report records each trial. For artifact tasks: per task the trial scores, their mean, and pass^k (all trials
  1.0). The existing thresholds stay for tool tasks.
- The **failure list** (`07-failures.md`, and the same data in the report) names every cause of each trial score
  below 1.0, since the score is completion × validity × facts:
  - an incomplete run: the problems the parser reported;
  - each validity penalty: the rule, the records and the amount;
  - each failed required assertion and each held forbidden one, with its rationale and the records it selected.
  Each cause has an id, and gate 4 rules on causes.
- Smoke checks each format that was emitted. `06-suite/` goes through today's smoke, with `--agents`, unchanged.
  `06-dataset/` gets the replay and, with `--runs`, the real runs, and needs no roster. A run whose only output is
  `06-dataset/` needs no `--agents`.

### 5. Gate 4

- `brief.GATES` becomes `(0, 1, 2, 3, 4)`. The gate-4 brief shows the failure list, task by task.
- Gate 4 needs real runs. check-refs reports a finding while any artifact task has no imported trial, any trial
  is `None`, or any replay difference is open. A replay alone never passes gate 4.
- A ruling is written by a code command, for example `rubrica rule --run DIR --scenario SID --cause ID
  --ruling agent_error|task_defect|pack_defect --reason TEXT`, into `07-rulings.json`. The file has a schema, and
  check-refs checks it: every cause in the failure list has a ruling before gate 4 is passed, and each ruling
  names a real cause.
- **agent_error:** the task stays. This is what the task is for.
- **pack_defect:** the cause is in the pack, not in the task, for example a parser that reports good output as
  missing fields. One task's fix cannot correct it, and removing tasks one by one would be wrong. Gate 4 cannot
  pass; the pack is fixed and changes after intake (section 6), then `calibrate`, emit and smoke run again on the
  stored runs.
- **task_defect, first time (Boaz, Q7):** one fix. `rb-instantiate` is dispatched again for that instance with the
  ruling as its finding. Then challenge and `calibrate` run, and `emit` runs again. Smoke re-scores the **stored**
  real runs of that task against the fixed task; no new runs are needed. A code check holds the fix to the defect:
  - `seed.json` stays byte-identical, because the stored runs answered that input;
  - in `task.json`, only the assertions the ruling names may change or be removed, with their weights; nothing
    may be added;
  - the references may change, since a fixed assertion may need them to.
  A `task_defect` ruling must name an assertion cause. An incomplete run or a validity penalty comes from the
  agent or the pack, so check-refs refuses `task_defect` on those causes.
- **task_defect, second time, or a fix that does not pass the check:** the task is rejected with the new
  `rejected_reason` `task_defect`, through score and both seals, as `failed_calibration` is. `emit` runs again, the
  dataset no longer has the task, and the cell is reported as a hole with the reason `task_defect`.
- The one fix after smoke is its own budget, apart from the one re-dispatch that challenge and `calibrate` share.
- The console, `rb-orchestrate` and the diagrams gain gate 4. The diagram shows the fix as a note, not an arrow.

### 6. Pack changes after intake

Boaz chose the code command (2026-12-24). Today the manifest locks the pack by hash, check-refs reports a pack that changed
since intake, and `intake --run` refuses a run that already has `00-pack/`. Every calibration verdict records the
hash of every pack file. S4 changes the pack of an existing run in three cases: the new `render_input.py` and
`context/`, a parser fix from the review, and a `pack_defect` ruling at gate 4.

- **Chosen:** a code command, for example `rubrica repack --run DIR --pack NEW`. It replaces `00-pack/`, records
  the old and new hashes in the run, updates the manifest, and marks the calibration verdicts stale. `calibrate`
  then runs again on every artifact task. That stage is code only, with no model calls. A task whose verdict
  changes is reported as a finding. A task that now fails `calibrate` and has already used its one re-dispatch is
  rejected, as `calibrate` does today.
- **Not chosen:** a new run from intake for every pack change. That repeats every model stage and gates 0 to 3.

## Acceptance

On a copy of the S3 epic-creator run (the 38 active scenarios past gate 3), with the new epic-creator pack put in
by the pack change of section 6. The runs use GLM, as in S3, and need no cost cap beyond the target's own eval
config (Boaz, 2026-12-24).

1. `calibrate` runs again on the 24 artifact tasks under the new pack, and each verdict change is explained.
2. `emit --format aeh` writes the 24 artifact cases and notes the 14 tool scenarios it does not carry.
   `emit --format harbor` writes the 14 tool packages, byte-identical to an emit of those scenarios alone, and
   notes the 24 artifact scenarios. A second emit of each format gives the same bytes.
3. The replay passes on every artifact case.
4. The harness, or the cap-evolve runner, runs each artifact case 3 times on the cluster, and `rubrica smoke --runs`
   writes the report and the failure list.
5. Boaz holds gate 4 on the failure list. At least the rulings' code paths run on this data: agent errors stay, and
   any task defect gets its fix or its removal, with emit run again.

## Pull requests

Proposed: two PRs, each leaving Rubrica working.

- **PR 1, the dataset.** `emit --format`, the aeh dataset layout, the judge and its glue, `render_input` and
  `context/` in the pack format, the pack change of section 6, the replay in smoke, and the docs for these. Outside
  the repository: the new epic-creator pack and its parser review. Acceptance items 1 to 3.
- **PR 2, real runs and gate 4.** Importing harness runs, the per-trial report, the failure list, gate 4, the
  rulings file, the fix, `task_defect` and `pack_defect`, the console and diagram changes, and the docs. Acceptance
  items 4 and 5.
- The deferred minor points that S3 left were sorted against `main` at 72611d7: 24 are fixed, 75 are open, and 6
  no longer apply. Eight of the open ones are limits a ruling accepted, and they need no work. No open point is in
  emit or smoke. The open points in the gate briefs and the console's step checks go into PR 2, since gate 4
  changes that code. The two long lines in `rb-orchestrate`'s emit text and one in the gate-3 part of `cli.md` go
  into PR 1.
- One open point is in S4's path, so PR 2 must fix it. Once `05-verdicts/` exists, check-refs reports an instance
  with no challenge verdict, and the console's instantiate step does not let that line through. The fix after
  smoke re-dispatches `rb-instantiate` on such a run, then runs challenge again, so the console must let the line
  through until challenge has run.

## Documents to update

The parent design's list, plus: the pack format (`context/`, `render_input`) in `docs/reference/artifacts.md`; the
dataset layout, `rubrica rule`, the pack change command and `smoke --runs` in `docs/reference/cli.md`; gate 4 in
`docs/concepts/pipeline.md` and the diagrams; `docs/design/limitations.md` (the "`binding` is tool-shaped" entries on
emit, a new entry saying that each output format carries one binding kind, and a new entry on what the replay
cannot catch); `docs/design/rationale.md` (why a task defect gets one fix,
held to the defect, and why a pack defect stops gate 4).

## Answered by Boaz (2026-12-24)

1. **Who runs the target for real:** A. The harness or the cap-evolve runner runs on the cluster, outside Rubrica,
   and smoke imports the run folder.
2. **How a run's pack changes after intake:** a code command that replaces the pack and runs `calibrate` again
   (section 6).
3. **The fix after smoke:** yes, a re-dispatch of `rb-instantiate`, held by the code check of section 5. This is
   the fix of Q7.
4. **The architecture notes:** the pack gets a `context/` folder, every case gets every note, and `rb-instantiate`
   and `rb-challenge` do not read the notes.
5. **The real runs for acceptance:** 3 trials on each of the 24 tasks. The runs use GLM, so cost is not a limit at
   this point.
6. **Output formats:** one format per emit, chosen by an option. Rubrica must later support both bindings (tools,
   artifacts) in both output formats (Harbor, aeh); see "Later work".

## Calls made in this design (Claude's proposals, approved with the design)

1. The aeh format's option value is `aeh`, and a scenario a format cannot carry is a stderr note with exit 0,
   not a finding.
2. A new `06-dataset/` folder; `06-suite/` stays Harbor-only.
3. `groups.json` records each case's cell and `capability_refs`, and S4 chooses no split.
4. Bad agent output scores 0 with a reason. `(None, reason)` is only for a judge that cannot work, and gate 4
   cannot pass while any trial is `None`.
5. For artifact tasks, the replay replaces smoke's oracle and weak roles, and it checks equality with the
   calibration verdict's scores, not thresholds.
6. "Failure list" as the name, to avoid the clash with the survey digest.
7. The failure list names every cause of a score below 1.0 (incomplete run, validity penalty, assertion), and
   gate 4 rules on causes.
8. Three rulings: `agent_error`, `task_defect` (assertion causes only) and `pack_defect` (stops gate 4 until the
   pack is fixed).
9. Rulings in `07-rulings.json`, written by a code command, checked by check-refs. Gate 4 needs imported real runs
   for every artifact task.
10. The fix after smoke keeps `seed.json` byte-identical, changes or removes only the named assertions, may change
    the references, and re-scores the stored runs with no new runs.
11. Smoke checks each emitted format. A run whose only output is `06-dataset/` needs no `--agents`.
12. The epic-creator pack stays outside the repository. The repository's tests use the toy pack.
13. Two PRs, split as above.
14. Smoke reads only the pinned harness's run folder layout. The cap-evolve runner keeps that layout, so either
    runner works.

## Later work

- **Every binding kind in every output format** (Boaz, 2026-12-24). In S4, Harbor carries only tool tasks, and aeh
  carries only artifact tasks. Rubrica must be extended to support both bindings (tools, artifacts) in both output
  formats (Harbor, aeh):
  - tool tasks in aeh: the harness saves each case's stream-json transcript, the format Rubrica's tool verifier
    reads, but its judge does not receive the transcript, and the task's tools must be set up in the harness
    workspace;
  - artifact tasks in Harbor: a Harbor test script runs the artifact verifier on the output files, in a container
    with the target and PyYAML installed. The harness can also turn its own dataset into Harbor tasks, which may
    be the shorter way.
- **The rest of issue #37,** `--scope agent|system`. With the item above, in S7 (Boaz, 2026-12-24). A comment on
  issue #37 says so (2026-12-24). It needs propose and score
  to make tests for `system` capabilities when the scope asks for them, and a way to run and score those tests,
  such as an HTTP client or a function call. Issue #37 says they are never scored against the agent.
- S4's `docs/design/limitations.md` entry records the first item for users, without a stage label.

## Decided earlier

- Boaz's answers to issue #55 (2026-12-10): Q7, one fix per task after smoke, which may only correct the defect;
  Q8, the emitter lives in Rubrica; Q9, gate 4 is human only for now. Q5, a pack's parser may use a YAML library.
- A3 moves to S5, and the pack builder becomes S6 (above).

## Left to the builder

Exact schema shapes, file and module names other than those fixed above, test names, the order of commits inside
each PR, and how the console shows gate 4, within the rules above.
