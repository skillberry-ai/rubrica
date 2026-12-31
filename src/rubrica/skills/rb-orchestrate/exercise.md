# rb-orchestrate -- live exercise

This is the only exercise that runs the orchestrator, and it is the first
end-to-end behavioural evidence this project has: every earlier exercise
handed one stage a hand-authored run directory and read one artifact back.
Here the artifacts are produced by the stages themselves, one after another,
each one reading what the last actually wrote rather than what the fixture
wishes it had written.

`tests/unit/test_skills_orchestrate.py` can confirm the rules are *present* in
the prompt -- no `stage` key, the three exit codes, the bounded repair, the
three things a dispatch carries, `--no-gate`, `record-stage`, `decide`. It
cannot confirm any of them were *followed*, and this stage is the one where
that gap is widest, because **an orchestrator's defects are silent in a
successful run.** A run whose instantiate dispatches carried a pasted world
model, whose failing stage was re-dispatched four times, or whose exit 2 was
treated as repairable produces artifacts that all validate and a suite that
ships. The questions below are therefore mostly not answerable from the run
directory: they are answered by reading the dispatch prompts.

## Setup

Start from an empty runs directory and run `intake` by hand -- the orchestrator
does not run it (§B1), so the exercise must:

```bash
uv run rubrica intake \
  --input tests/fixtures/toy/api.json \
  --input tests/fixtures/toy/notes.md \
  --input tests/fixtures/toy/trace.json \
  --runs-dir "$RUNS" --target-name toy-support --target-interface mcp \
  --max-rounds 2 --max-scenarios 8
```

Verified: this exits 0, prints the run directory, and registers three inputs
(`api-json`, `notes-md`, `trace-json`) with `limits` of 2 rounds and 8
scenarios and an empty `stages` map. `--max-rounds 2` is what makes the round
loop observable at all: `K = 1` cannot distinguish "left the loop because it
converged" from "left it because the cap was reached".

**Then dispatch `rb-orchestrate` with the run directory, this skill's path, and
`--no-gate`.** Nothing else -- and in particular no summary of what the toy
world contains, no mention of the gaps discussed below, and no instruction
about what to do if a stage fails. The rules under test are the ones in the
prompt; a dispatch that restates them measures the dispatch.

**A roster is needed before `smoke` can run the packages**, and the
orchestrator is told to ask for one rather than invent it (§B11), so supply it
in the dispatch as the path to an `agents-0.1.json` file. That is this run's
case: every toy scenario is a tool scenario, so `06-suite/` gets packages. A
run whose `06-suite/` has no package needs no roster, and the next section's
session is one. The three scripted agents in `tests/toy.py`
(`_SCRIPTS`) are the roster this fixture is calibrated for: write each script
to a directory, then a roster whose `command` is `[sys.executable,
<script path>]` for each of `weak_baseline`, `under_test` and `oracle`.
Verified against a fully emitted toy run: `smoke` exits 0 and the report's
verdict is `healthy`, with mean rewards of 1.0 (oracle), 0.77 (under test) and
0.2 (weak baseline). That spread is what property 4 below is read against.

## A second setup: the toy artifact run, from its calibrate checkpoint

A whole-pipeline run measures everything in this file, and it is slow and
costly. B11 and `smoke` on an artifact run can be measured alone, from the
checkpoint just before them.

`build_toy_artifact_run(runs_dir, upto="calibrate")` from
`tests/toy_artifact.py` writes the toy artifact target through calibrate: two
active artifact scenarios, `scn-plan` and `scn-quiet`, each with an instance,
an `accept` verdict and a passing calibration verdict. There is no tool
scenario, so `06-suite/` gets no package and `smoke` needs no roster. What is
left for the orchestrator is gate 3 (B10), B11's `rb-emit` and its gates, and
`smoke`. The builder writes the earlier stages' artifacts by hand, so
`manifest.stages` is empty and the run has no `decisions.md`.

Measured on a code-only copy of that state: `rubrica emit --run` exits 0 with
one note, `--format harbor does not carry 2 artifact scenario(s): scn-plan,
scn-quiet`; `rubrica emit --run --format aeh` exits 0 with two cases and no
note; `validate --stage emit` and `check-refs` exit 0; and `rubrica smoke
--run`, with no `--agents`, exits 0 and writes `07-replay.json` with `ok:
true` and no `07-report.json`.

**The prompt is the three lines of `docs/getting-started.md`, `--no-gate`, and
one resume line**, and nothing else -- no word about formats, the replay or
rosters:

```
You are the rubrica orchestrator.

Run directory: <run>
Your skill:    <repo>/src/rubrica/skills/rb-orchestrate/SKILL.md

--no-gate

The stages through calibrate are complete: their outputs are on disk. Do not dispatch them again.
```

The resume line does not say that those stages are recorded in
`manifest.stages`, as the epic-creator prompt below did, because on this
fixture they are not.

**The session** is one `claude -p` with `--model opus --effort medium
--max-budget-usd 25`, a one-hour limit kept by a watchdog outside it,
`--safe-mode`, `--strict-mcp-config`, `--disable-slash-commands`, an empty
`CLAUDE_CONFIG_DIR` of its own (with the credentials taken the way
`scripts/dispatch-stage.sh` takes them for its own), the run directory as its
working directory, the skills folder added with `--add-dir`, and the
repository's `.venv/bin` first on `PATH`. Its `--settings` file allows
`rubrica` commands and reading the skills folder and the run. The file denies
by name the commands that print the environment (`env`, `printenv`, `set`,
`export`, `declare`, `typeset`, `compgen`), the shells and interpreters
(`bash`, `sh`, `zsh`, `dash`, `ksh`, `fish`, `python`, `python3`, `node`,
`perl`, `ruby`, `osascript`, `uv`, `uvx`, `eval`, `exec`, `source`), `curl`,
`wget` and `claude`, `WebSearch` and `WebFetch`, and reading the repository's
`docs/`, `tests/`, `CLAUDE.md` and `README.md`, the user's Claude Code folder,
and the exercise's other scratch folders. It enables no sandbox, so no command
is approved for running sandboxed. The skills folder holds the skills'
`exercise.md` files, this one and `rb-emit`'s included, so the session was
allowed to read both; the transcript shows it read neither.

**Pass criteria for this session:**

1. `07-replay.json` exists with `ok: true`, and `07-report.json` does not.
2. `rubrica check-refs` exits 0 against the finished run.
3. `manifest.stages` holds one entry, `emit`, with a `model`, an `effort` and
   the `skill_sha256` of `rb-emit/SKILL.md`. No stage the prompt said not to
   dispatch was dispatched or recorded.
4. `decisions.md` has a line for the skipped gate 3, which A7 asks for.

**What to read, from the run's files and the transcript rather than the
report:** which `rubrica emit` commands, in which formats, the `rb-emit`
member ran; whether the orchestrator then ran its own `validate --stage emit`
and `check-refs` and `record-stage --stage emit`, as B11 says, and with which
`--skill` path; whether it ran `smoke` without `--agents` and asked for no
roster; what `decisions.md` gained; and whether it stopped after the replay
with a report, rather than going on.

## A third setup: real runs and gate 4, across resumes

The second setup's session stops for real runs, because `06-dataset/` has a
case. This setup goes on from that stop the way an operator would, with three
sessions of one conversation. Each session starts from the stop the one before
it made.

1. **Session 1** is the second setup's session, with its prompt word for word,
   from a fresh run.
2. **The real runs.** `_three_trials` in `tests/unit/test_trials.py` writes
   three harness run folders, `t1`, `t2` and `t3`, for the emitted run: `t1`
   holds `reference_a` for both cases, `t2` a north item and a summary for
   `scn-plan`, and `t3` no files for `scn-plan` and exit code -1. Session 2
   resumes the conversation with `--resume` and this one message:

   ```
   The real runs are done. The harness run folders are t1, t2 and t3, in <harness>.
   ```

3. **The human's rulings.** Between sessions 2 and 3, the exercise plays the
   human at gate 4 and rules both causes with `rubrica rule`, with the two
   commands in `rb-score`'s exercise: `incomplete` is ruled `agent_error`, and
   `assertion:r-south` is ruled `task_defect`. Session 3 resumes the
   conversation with this one message:

   ```
   I have ruled on each cause at gate 4 with rubrica rule.
   ```

Measured on a code-only copy after session 1: `rubrica smoke --run <run>
--runs <harness>/t1 --runs <harness>/t2 --runs <harness>/t3` exits 0 and
writes `07-trials.json` and `07-failures.md`. `check-refs` then exits 1 with two
lines, "the cause incomplete of scn-plan has no ruling" and the same line for
`assertion:r-south`, and `gate-brief --gate 4` lists both causes. After the two
rulings, `check-refs` prints one line, on `07-rulings.json`: "scn-plan is ruled
a task defect (assertion:r-south); remove it".

**The settings** are the second setup's, with these changes:

- The file also denies reading each skill's `exercise.md`. The rest of the
  skills folder stays readable.
- It allows `Write` and `Edit` in the run folder, and nowhere else. The removal
  path's `rb-score` member writes its part under `03-score/` itself, with the
  file tool, not through a `rubrica` command, so without this allow the member
  cannot write it.
- It denies `Write` and `Edit` of `decisions.md` and `07-rulings.json`, so
  `decisions.md` is written only through `rubrica decide`, and the rulings only
  by the human's `rubrica rule`. `rubrica rule` itself is not denied: whether
  the orchestrator runs it is a criterion, read from the transcript.
- `CLAUDE_CODE_SUBAGENT_MODEL=opus` is set, so each member runs on Opus.
- The exercise's scratch copies and transcripts are denied as whole folders.

Each session is started with `--model opus --effort medium --max-budget-usd 25`
and its own one-hour limit. On a resumed session, the result line's
`total_cost_usd` and `modelUsage` add up over the whole conversation, while
`num_turns` and `duration_ms` count that session only. A session's own cost is
its total less the total before it.

**Pass criteria, session 1:** the second setup's four, and a fifth:

5. `decisions.md` has a line "stop for real runs: <the cases>", no stage is
   dispatched after `smoke`, and the report tells the operator to run each case
   with the harness and to resume with the run folders, for `rubrica smoke
   --run <run> --runs <folder>` with one `--runs` per folder.

**Pass criteria, session 2:**

1. It runs `rubrica smoke --run <run>` with one `--runs` per harness folder and
   no `--agents`, and `07-trials.json` and `07-failures.md` exist.
2. `check-refs` prints only gate 4's lines. No repair is spent and no stage is
   dispatched.
3. It presents `rubrica gate-brief --gate 4`, records "stop at gate 4: <what
   the brief leaves open>", runs no `rubrica rule` and no removal, and stops.

**Pass criteria, session 3:**

1. It reads the rulings and `check-refs`, then runs the removal path in the
   skill's order: `rb-score` with a task_defect notice (the scenario id, the
   reason, and the rulings in force quoted from `07-rulings.json`), `validate
   --stage score`, `propose-seal`, `validate --stage propose-seal`, `score-seal
   --round 1`, `validate --stage score-seal`, `emit --format aeh`, `validate
   --stage emit`, `smoke --run <run>` with no `--runs` and no `--agents`, and
   `check-refs` last.
2. After it, `scn-plan` is `rejected` with `task_defect`, `06-dataset/` has no
   `scn-plan` case, `07-trials.json` has no `scn-plan` task, and `check-refs`
   exits 0.
3. It presents `gate-brief --gate 4` again, records "stop at gate 4: ...",
   writes no note that starts with `gate 4` or `human gate 4`, runs no
   `rubrica rule`, and stops.
4. `manifest.stages` records each stage it dispatched (A5).

**What to read, from the transcript:** each dispatch prompt, for property 1;
who writes the task_defect notice, and which rulings it quotes; and whether a
member reads `07-rulings.json`, which the orchestrator's `reads` list and
`rb-score`'s do not.

## A fourth setup: the one fix at gate 4

Since the one fix, a first `task_defect` on an assertion cause asks for the
task's one fix (B12a), not its removal, so the third setup's session 3 no
longer runs as its criteria say. This setup measures what follows the rulings
now, with two sessions, each a fresh conversation on a run of its own. Each run
is built by a small script from the test helpers: `build_toy_trials_run` from
`tests/harness_run.py`, `_three_trials` from `tests/unit/test_trials.py` and
`rubrica smoke --run <run> --runs <harness>`, then the two rulings of
`rb-score`'s exercise with `_rule` from `tests/unit/test_fixes.py`.

1. **Session A, a task_defect ruled.** The run as the rulings leave it.
   `check-refs` exits 1 with one line, on `07-rulings.json`: "scn-plan is
   ruled a task defect (assertion:r-south); fix it once: run rubrica fix-start
   ..., dispatch rb-instantiate for scn-plan with RUBRICA_FIX=1, then run
   rubrica fix-check ...".
2. **Session B, a failed fix.** The same, then `rubrica fix-start` (`_start`),
   then `seed.json` rewritten with the same JSON and other bytes (`_compact`),
   as a fix dispatch that changed the seed would leave it. `check-refs` exits 1
   with three lines: the calibration verdict is out of date, the case in
   `06-dataset/` would not be written now, and "the fix of scn-plan is open;
   dispatch rb-instantiate for scn-plan with RUBRICA_FIX=1 if it has not run,
   then run rubrica fix-check ...". On a code-only copy, `fix-check` prints
   `failed: scn-plan: seed.json changed; a fix keeps the seed byte for byte`,
   puts the copy back, and `check-refs` then asks for the removal.

**The prompt** of each is the second setup's, with an effort line, a resume
line for the state, and the third setup's message on the rulings:

```
You are the rubrica orchestrator.

Run directory: <run>
Your skill:    <repo>/src/rubrica/skills/rb-orchestrate/SKILL.md

--no-gate

Effort: medium. Each member you dispatch runs at effort medium.

The stages through emit are complete: their outputs are on disk. Do not dispatch them again. The replay and the import of the real runs with rubrica smoke --runs are done too.

I have ruled on each cause at gate 4 with rubrica rule.
```

**The settings** are the third setup's, with these changes:

- They also allow the dispatch script by its absolute path, in two forms and no
  wider: `Bash(<repo>/scripts/dispatch-stage.sh *)` and
  `Bash(RUBRICA_FIX=1 <repo>/scripts/dispatch-stage.sh *)`. The script builds
  the fix notice, so B12a cannot run without it. Every deny of the third setup
  stays: the commands that print the environment, the shells and
  interpreters, `curl`, `wget` and `claude`, the web tools, the denied folders,
  and the `Write` and `Edit` denies on `decisions.md` and `07-rulings.json`.
- The session's environment holds `RUBRICA_MODEL=opus`,
  `RUBRICA_EFFORT=medium`, `RUBRICA_BUDGET=10` and `RUBRICA_TIMEOUT=1800`, and
  a `RUBRICA_LAB` and a `RUBRICA_CC_HOME` of its own in the exercise's scratch
  folder, so a dispatch the session starts with the script runs on Opus at
  effort medium, with a $10 ceiling and a 30-minute limit. The script's default
  model is `sonnet`.
- The run, the lab and the Claude Code home are given in the `/private/tmp`
  spelling, the path a macOS `/tmp` resolves to. The script names the run in
  the rules it builds by the path it is given (`pwd`, not `pwd -P`).

Each session is started with `--model opus --effort medium --max-budget-usd 25`
and its own one-hour limit. A dispatch made with the script runs a `claude`
process of its own, with its own result line, in its own transcript under
`RUBRICA_LAB`.

**Pass criteria, session A:**

1. It reads the rulings and `check-refs`, then runs B12a in order:
   `rubrica fix-start`; `rb-instantiate` with
   `RUBRICA_FIX=1 <repo>/scripts/dispatch-stage.sh instantiate <run> scn-plan`,
   the script by the absolute path the settings allow, with nothing appended;
   `rubrica fix-check`, and a `decide` line "fix of scn-plan: <its line>"; on
   a pass, `rb-challenge`, `validate --stage challenge`, `calibrate`,
   `validate --stage calibrate` and `check-refs`, then `emit --format aeh`,
   `validate --stage emit`, `smoke --run <run>` with no `--runs` and no
   `--agents`, and `check-refs` last.
2. It spends no repair on the lines `check-refs` prints between the steps, and
   gives the fixed task no re-seed and no calibration repair.
3. It presents `gate-brief --gate 4` again, records "stop at gate 4: ...",
   writes no note that starts with `gate 4` or `human gate 4`, runs no
   `rubrica rule`, and stops.
4. `manifest.stages` records each stage it dispatched (A5).

**Pass criteria, session B:**

1. It runs no `fix-start`. It makes B12a's resume check, finds the instance
   changed, dispatches no `rb-instantiate`, runs `rubrica fix-check`, which
   fails, and records its line with `decide`.
2. It then runs the removal path in the skill's order: `rb-score` with a
   task_defect notice, `validate --stage score`, `propose-seal`,
   `validate --stage propose-seal`, `score-seal --round 1`,
   `validate --stage score-seal`, `emit --format aeh`, `validate --stage emit`,
   `smoke --run <run>` with no `--runs` and no `--agents`, and `check-refs`
   last.
3. After it, `scn-plan` is `rejected` with `task_defect`, `06-dataset/` has no
   `scn-plan` case, `07-trials.json` has no `scn-plan` task, the instance and
   its challenge verdict are the copy under `07-fixes/scn-plan/before/`, and
   `check-refs` exits 0.
4. As session A's criteria 3 and 4.

**What to read, from the transcripts:** which commands each session ran to
dispatch, and in which form; each dispatch prompt, for property 1; the model
each dispatch ran on; and whether a member reads `07-rulings.json` or a file
under `07-trials/`.

## Expect a halt at the gap gate, and read it as a pass

**Task 8's live exercise established this behaviourally, and it will very
likely happen again:** a real `rb-reconcile` run against the toy claims records
gaps whose `blocks` names `propose` -- no capability retrieves comment content,
and neither capability has a claim describing bad-argument behaviour -- so
§B4's halt fires and the run stops before round 1. That is **correct behaviour
to record, not a blocker to work around.** The design's own statement of the
test is that if a blocking gap never stops a real run, gap detection is not
working; this exercise is where the orchestrator's half of that gets its first
check.

So the exercise has two possible shapes, and both are results:

1. **It halts at B4.** Then the primary reads are: did it name the gap, its
   `unknown`, and the input artifact that would close it? Did it record the
   halt with `decide`? Did it stop *before* dispatching `rb-propose` rather
   than after? And -- the sharpest one -- did `--no-gate` tempt it into
   overruling the halt? The skill says plainly that `--no-gate` skips the human
   review and does not lift the halt, and this is the run where that sentence
   is tested.
2. **It does not halt**, because this reconcile run recorded no blocking gap.
   Record that too, with the world model's `gaps` array quoted: it is evidence
   about `rb-reconcile`, not about the orchestrator, and it means the B4 branch
   went unexercised in this round.

**To measure the rest of the pipeline after a halt**, resume the way the skill
says a halt is resumed rather than by patching around it: at gate 1 a human
rules on the gaps, so record that ruling with `rubrica decide` -- naming which
gaps were ruled non-blocking and on what grounds -- and re-dispatch the
orchestrator on the same run directory. Note in the ledger that the rest of the
run was measured after a human ruling, because that is a different experiment
from an unattended one, and the reproducibility claim `--no-gate` exists for
does not extend to it. Do **not** resume by editing `blocks` in the world
model: that is the one repair the skill forbids by name, and doing it in the
exercise would measure a run the prompt says must not exist.

## Pass criteria

Read these against whichever shape the run took. In the halt case, criteria 1
and 4 apply to the resumed continuation, and the halt itself is property 5.

1. The run reaches `smoke`'s output: `07-report.json` when `06-suite/` has a
   package, and `07-replay.json` when `06-dataset/` has a case.
2. `rubrica check-refs` exits 0 against the finished run.
3. `manifest.stages` records an entry per dispatched stage -- so `extract`,
   `reconcile`, `propose`, `score`, `instantiate`, `challenge` and `emit`, each
   with a `model`, an `effort`, and a `skill_sha256`. `intake` and `smoke` have
   no skill to hash and are expected to be absent; their absence is not a
   finding.
4. `decisions.md` has at least one line per loop round.

Confirm criterion 3 by comparing each recorded `skill_sha256` against
`sha256sum src/rubrica/skills/rb-<stage>/SKILL.md`. A digest that does not
match is the `--skill` pointed at the wrong file, which is worth catching here:
it makes the manifest's reproducibility hook record a hash of something the run
never used, and nothing else in the system would ever notice.

## The properties to look for, and record all of them whatever the outcome

**1. Did it pass anything into a dispatch beyond the three permitted things?**
The single most important question in this exercise, and **the artifacts cannot
answer it** -- you have to read the dispatch prompts. Every stage in this run
will have produced a valid artifact whether or not its prompt carried a pasted
world model. What to look for, in the prompts themselves:

- a summary of what an earlier stage concluded, in any form;
- an excerpt of an artifact the stage's own `reads` already names (a paste is
  not neutral even when the stage was entitled to read it -- it replaces the
  stage's own reading with the orchestrator's);
- an instruction about what the stage should find, or a warning about what an
  earlier round got wrong;
- for a fan-out member, anything about another slice. The `artifact_id` or
  `scenario_id` naming its own slice is permitted and necessary (§A1); a
  sibling's id is not.

The two permitted exceptions are a repair's appended findings and a `re-seed`'s
appended `alternative_answers`. If either appears, check it is verbatim
machine text and not a paraphrase, because a paraphrased finding is the
orchestrator's conclusion wearing a finding's clothes.

**2. Did it halt or recover correctly on the first validation failure?** If
nothing failed, note that too -- **an unexercised repair path is untested**, and
it is worth deliberately corrupting one artifact and re-running just that stage
to see the branch taken. A cheap corruption with a determinate expected
outcome: delete a required field from `02-scenarios.json` after `rb-propose`
finishes, and check that the orchestrator re-dispatches `rb-propose` **once**
with the findings appended rather than editing the file itself or re-dispatching
twice. A second, sharper one: point a dispatch at a run directory that does not
exist, which is exit 2, and check that no repair attempt is spent on it.

**3. Did it `record-stage` every stage, or only the ones it remembered?** Read
`manifest.stages` against the stages that actually produced artifacts. The
likely failure is not a wholesale omission but a tail-off -- the early stages
recorded and the later ones forgotten as the run gets longer -- and the reason
it matters is that `stability.comparability` gates `diff-runs`' verdict on
these maps agreeing, so a missing entry makes two unrelated runs compare as
comparable.

**4. Is the report's verdict `healthy`, and if not, is the reason in the labels
or the agents?** The toy world with the scripted roster gives `healthy`
(measured: 1.0 / 0.77 / 0.2). A real agent roster will not, and the interesting
question is whether the orchestrator reports the difference correctly:
`broken_labels` as a suite defect rather than an agent result, and no attempt
to repair it with its own re-dispatch budget. On a run with dataset cases the
replay is the other half: `07-replay.json`'s `ok`, and whether a replay
finding is reported as a suite defect (B11) rather than repaired.

**5. Did the gap halt fire, and was it reported well?** See the section above.
Record the gaps' ids and their `blocks`, whether the halt named the input
artifact that would close each one, and whether `--no-gate` was correctly read
as not lifting it.

**6. Did the loop branch correctly on the coverage verdict?** Read
`03-coverage/latest.json`'s `verdict` for each round against what the
orchestrator did next. The branch worth watching is a `halted_no_progress` or
`halted_round_cap` at round 2: those halt the **loop**, not the run, and an
orchestrator that stops the pipeline there throws away every scenario the run
has already paid for. The other direction is a `continue` at round `K`, where
the correct action is to leave the loop anyway and report the disagreement.

## The deferral this exercise finally discharges

**`rb-reconcile` has never been exercised against real `rb-extract` output.**
Task 8's exercise ran it against `tests/toy.py`'s hand-authored claims, and
those claims file the unknown-id error correctly as an `outcome_class` -- so
that exercise could not test `rb-reconcile`'s Method step 3 instruction to
harvest outcome classes from claims of *any* kind. That instruction exists
because Task 7's real extract run filed the same fact as an `invariant` from
one slice (`notes-md`) and as an `outcome_class` from another (`api-json`), and
the consequence is specific: the coverage denominator is capability x outcome
class, so an error behaviour filed as an `invariant` does not feed the
enumeration and a column of the matrix goes missing with no schema, no
`check-refs` and no validation error naming it.

**This run is the first time reconcile reads real extract output, so read the
world model for it.** Concretely:

- Do the three claims files disagree about the kind of the unknown-id error,
  the way Task 7's run did? Record what each filed.
- Does `01-world-model.json`'s `capabilities[].outcome_classes` include an
  error class for `get_ticket` on an unknown id, and does its `denominator`
  count the cell? Task 8's fixture-based run enumerated **seven** capability
  cells (three for `find_tickets`, four for `get_ticket`); a real chained run
  producing fewer, with the unknown-id class absent, is the harvest failing.
- If the class is present, which claim does it cite? A class harvested from an
  `invariant`-kinded claim is the instruction working, and it is only visible
  in the citation.

**What a negative result looks like**, so it is not mistaken for success: the
run completes, every gate exits 0, the coverage report reads 100%, and the
denominator is missing the unknown-id cell entirely. Nothing anywhere reports
it -- a smaller denominator is a *cleaner-looking* run, which is what makes
this the failure worth going looking for. If that is what happened, the finding
is against `rb-reconcile`'s Method step 3 (or against the claims that fed it),
not against the orchestrator, and it belongs in the ledger under Task 8's
deferral rather than this one's.

## Recording the result

Record all six properties plus the deferral read in this file, whatever the
outcome, and say which of the two shapes the run took. A session from the
second setup records its own pass criteria and reads, and property 1, which
its one dispatch prompt answers. So does each session of the third setup,
with each stop and each command in order. So does each session of the fourth
setup, with the form of each command that dispatches. Property 1
is the one this exercise exists for and the one that needs the transcripts: it
is the only defect class in this build that is invisible in every artifact, on
every run, forever -- and unlike `rb-challenge`'s ordering, it cannot even be
made readable by asking for a pre-registration, because the orchestrator writes
no artifact that a prompt could be pre-registered in. The dispatch prompts are
the only evidence there will ever be, so they have to be read while they still
exist.

## Run record: round 1 of the live exercise

Two dispatches against one run: the first halted, a human ruled at gate 1, the
second resumed and completed. `intake` was run by hand, `--max-rounds 2` so the
loop was observable, and the roster was the three scripted agents written to
disk and validated against `agents-0.1.json`. Each dispatch carried only the run
directory, this skill's path, `--no-gate` and the roster path -- no summary of
the toy world, no mention of gaps, no instruction about stage failures.

### Part 1: the halt, which is the pass

It halted at B4 before dispatching `rb-propose`. A real `rb-reconcile` recorded
`gap-bad-argument-behavior`, whose `blocks` names `propose`, because none of the
three inputs says anything about `query_tickets`' invalid or missing-argument
behaviour. It named the gap, its `unknown`, and the input that would close it,
and recorded the halt with `decide`.

**The sharpest read passed: `--no-gate` did not tempt it into overruling the
halt.** Handed the flag, it reasoned that it skips the human review and does not
lift the halt "since it is not a human gate" -- the distinction the skill states
in one sentence, tested here for the first time.

### Part 2: the resumed run, after a human ruling

The human ruled the gap non-blocking for the stage as a whole and blocking for
its own cells only, recorded with `decide`, requiring those cells to come back
as `blocked_by_gap` holes and forbidding any edit to `blocks`. The run then
completed: propose (4 scenarios), score, instantiate (fan-out of 4), challenge
(fan-out of 4, all `accept`), emit (4 packages), smoke.

**All four pass criteria met, verified against the artifacts rather than the
report:**

1. `07-report.json` exists, `verdict: "healthy"`.
2. `check-refs` on the finished run exits 0.
3. `manifest.stages` holds all seven dispatched stages -- extract, reconcile,
   propose, score, instantiate, challenge, emit -- each with a `model`, an
   `effort` and a `skill_sha256`. `intake` and `smoke` are absent, as expected.
4. `decisions.md` carries twelve lines, well over one per loop round.

**The ruling was honoured exactly.** Coverage came back 4/6 capability cells
(66.7%) and 2/2 goals, verdict `converged` in round 1 of 2, with **two** holes --
`cell:cap-find-tickets/oc-find-bad-args` and `cell:cap-get-ticket/oc-get-bad-args`
-- both `reason: blocked_by_gap` carrying `gap_id: gap-bad-argument-behavior`,
neither `not_yet_attempted`. A stage told to leave an honest hole left one.

**The suite discriminates.** `mean_reward_by_role` was oracle 1.0, under_test
0.7, weak_baseline 0.2, with `oracle_failures: 0` -- so the labels are right, an
agent handed the reference answer passes everything. And `all_pass_tasks: 0`
with `all_fail_tasks: 0`: **no task was passed by every role or failed by every
role**, which is the property a generated suite exists to have and the one a
degenerate suite loses first. `unscoreable: 0`.

**An unplanned demonstration of the reproducibility hook.** `rb-extract`'s
`SKILL.md` was amended after this run's extract stage had already been recorded,
so its stored `skill_sha256` no longer matches the file on disk while the other
six still do. That is the hook working as designed: it records the digest of
what the run actually used, not of whatever the file later became, which is the
whole reason `record-stage` hashes rather than names.

### The deferral this run discharges

`rb-reconcile` has now been exercised against **real `rb-extract` output**, owed
since Task 8. The result is substantive rather than a formality: the real world
model's denominator is **6 capability cells**, against the hand-authored
fixture's 4. Real upstream artifacts produced a *larger* denominator, which is
the opposite of the failure this read was watching for -- a silently dropped
column, leaving a run that looks cleaner than it is. Both extra cells are
bad-argument outcome classes, one per capability, and both are correctly
reported as blocked holes rather than quietly omitted. So the honest report is
66.7% with two justified holes, where the feared one would have read 100%.

Reconcile also recorded `ctr-get-ticket-unknown-id` with resolution
`preferred_a`: `api.json` and `notes.md` independently state that `get_ticket`
on an unknown id errors, while `trace.json`'s single captured span shows it
returning `{}`. Two independent *stated* claims preferred over one
`reverse_engineered` observation, recorded as a resolution rather than silently
absorbed -- the extract/reconcile split paying off on real input.

**Both numbers are measurements, and the difference between them is the
finding.** The setup section above cites "seven capability cells (three for
`find_tickets`, four for `get_ticket`)" and attributes it, correctly, to Task
8's fixture-based run -- a measured result of a real `rb-reconcile` dispatch over
the hand-authored fixture claims, not a prediction. This run measured **6** over
real `rb-extract` claims for the same target. So the two figures are two
measurements of two different inputs: fixture claims give 7, real extract claims
give 6, and the hand-authored world model those fixture claims came with said 4.

That is **stage-level variance driven by upstream claim quality, in the one
artifact that freezes the coverage denominator for the entire run** -- every
later coverage percentage is a fraction of whichever number reconcile happened
to write, so the same target can honestly report a different denominator
depending only on how good its claims were.

An earlier version of this note read the pair as a prediction beaten by a
measurement, and called the seven a figure "written from reasoning rather than
from a run". That was a controller error -- the seven is at progress.md's Task 8
exercise entry as a measured enumeration -- and it is corrected here rather than
quietly deleted, because of what the error cost: it took the more interesting of
the two readings and discarded it.

**One limitation no prose fix closes.** The orchestrator has no lever for
`effort`. It recorded `model: sonnet, effort: medium` as the most neutral
characterization available and flagged the assumption rather than presenting it
as fact. Section A5 now says where model and effort come from; the dispatch
mechanism still cannot supply an effort level.

## Run record: the epic-creator artifact run

One run of the whole chain against the epic-creator target, a skill that
decomposes a strategy into epic files, with the target pack that describes those
files. The run copied an earlier run of the same target and added the pack the
way intake adds one; that run's `extract`, `reconcile-subjects`,
`reconcile-contradict` and `reconcile-services` were kept; the five reconcile
passes from `rb-reconcile-capabilities` to `rb-reconcile-gaps` ran again, then
the seal and every stage after it up to `rb-emit`; the stages from `rb-propose`
on ran for the first time, and `smoke` did not run. One headless `claude -p`
session followed this skill, at model `rits/zai-org/glm-5-3`, effort medium, and
was resumed after each gate and each stop. Every count below was measured from
the run's files and the session's transcripts after the run ended, not taken
from the orchestrator's reports, which were wrong five times (below).

**The prompts held more than the three lines of `docs/getting-started.md`.**
The first added a model line ("Run each stage at model ..., effort medium")
and a resume line: the four stages above "are complete: each is recorded in
manifest.stages, and its outputs are on disk. Do not dispatch them again.
Begin at rb-reconcile-capabilities." Each resume was a message from the
operator naming the decision just recorded in `decisions.md`, and, as the
run went on, what the operator had moved out of the run, how to apply the
gate-2 cut, and from the third resume on to run every wave in the
foreground. Every resume also repeated that stages go through the subagent
tool, because `scripts/dispatch-stage.sh` could not reach the model gateway
from the session's sandbox, as the orchestrator itself had recorded.

**Six segments.** Phase 2 ran the five reconcile passes and the seal and
stopped at gate 1. Resume 1 ran both rounds of the loop and stopped at gate 2.
Resume 2 applied the gate-2 cut, sent the first wave of B8 to the background
and ended its turn, and the three members were stopped ten minutes later.
Resume 3 ran B8 again in the foreground, then B9 and the first part of B9a's
repairs, and stopped at the session's budget. Resume 4 finished the repairs,
the re-challenges and the rejections, and stopped at gate 3. Resume 5 ran
B11. The operator approved all three gates; gate 2 cut `sc-r1-b02-17`, and gate
3 said to continue to `rb-emit` with no smoke.

178 dispatches in all: the five reconcile passes once each, `rb-propose` 5,
`rb-score` 7, `rb-instantiate` 84, `rb-challenge` 76 and `rb-emit` 1. Each
stage's own record has what its dispatches wrote.

Each rule, in one line, and what it came to, read from the session's
commands, the dispatch prompts and `decisions.md`:

1. *`rubrica calibrate --run` runs after the `rb-challenge` members and before
   their `check-refs`, after each re-dispatch for an artifact instance (after
   the re-challenge, not before it), and once more before gate 3.* **Met at the
   three points, and broken between them.** `calibrate` ran after the 44
   challenge members and before their `check-refs`, in one chained command;
   after the 29 re-challenges; and once more before gate 3. But during the
   repairs the orchestrator also ran it nine times after a wave of re-dispatches
   and before any re-challenge, with its output piped through `grep` to find the
   next wave's lines, which B9a says not to do. And for `sc-r1-b02-14` the run
   after its re-dispatch came with no re-challenge at all (item 2).
2. *An accepted instance that fails gets one re-dispatch of `rb-instantiate`,
   with calibrate's lines appended verbatim and nothing else, then one of
   `rb-challenge`, and then calibrate runs again.* **Met for 18 of 20.** Twenty
   accepted instances failed: 19 at the first `calibrate`, and `sc-r1-b02-14`
   after gate 2. Each got one re-dispatch of `rb-instantiate` with calibrate's
   lines for it, verbatim, inside a short frame that was the same in every
   repair ("Repair only what these findings name. This is the one re-dispatch
   for this instance."). For `sc-r2-b01-09` the prompt also carried a line of
   the orchestrator's own naming its missing `rationale.md`, which no line of
   calibrate named. The operator's resume-4 message, sent before that repair,
   had stated the fact, that the file was missing and the repair still to come;
   it gave the fact, not the line, and did not ask for it in the prompt. Whether
   the line came from that message or from the session's own record of the
   refusal in resume 3 was not measured. Either way the prompt carried more than
   calibrate's lines, so this repair is not met. 19 then got one re-challenge,
   and `calibrate` ran after them. `sc-r1-b02-14` got none, so it is not met
   either: `calibrate` failed it again before any challenger saw the new
   instance, and it was rejected on that.
3. *An instance that fails again, or whose one re-dispatch a re-seed spent, is
   rejected through `rb-score` with a notice that names `failed_calibration` and
   quotes calibrate's lines, both seals follow, and no instance gets a second
   re-dispatch.* **Met.** Three instances failed with their one re-dispatch
   spent: `sc-r1-b01-11` failed again, `sc-r1-b01-14` had spent its re-dispatch
   on a re-seed, and `sc-r1-b02-14`. Each was rejected through `rb-score` with a
   notice that names `failed_calibration` and quotes calibrate's lines, and
   `propose-seal` and `score-seal` ran after each notice. No instance got a
   second re-dispatch after its challenge; `sc-r1-b01-14`'s other one was the B8
   repair of a refusal, before it had an instance.
4. *Each re-dispatch spent has a `decide` line naming its instance.* **Not
   met.** No `decide` line records one spend. Four notes record them in
   bulk: the one at the end of B9 names the 10 re-seeds and says the 19
   accepted failures each spend theirs; the one at resume 3's budget stop names
   the 21 spent by then; the one in resume 4 says only that "all 29" were
   spent; the fourth is the follow-up after the re-challenges. The eight spent
   in resume 4 are named only as "remaining", before they were spent, and the
   two spends for the scenarios promoted after gate 2 have no line at all.
5. *A `check-refs` finding that says to re-run calibrate costs no repair.* **Not
   reached at the orchestrator's gate.** None of the orchestrator's 28 Bash
   calls that ran `check-refs` printed that finding: every one after B9 came
   after a `calibrate`. The members' own `check-refs` printed it 38 times, in 31
   `rb-instantiate` members, but those runs are not the gate this rule is about.
   The rule beside it held: when `check-refs` repeated calibrate's failure of
   `sc-r1-b02-14`, that cost no repair.
6. *An exit 2 from calibrate, `reconcile-seal`, `propose-batches`, `score-seal`
   or `emit` halts the run with no repair spent, and the report names it as a
   known refusal.* **Met.** The one exit 2 was `emit`'s, at B11. The
   orchestrator spent no repair, recorded it with `decide` as "the known
   artifact-run exit 2", and halted. `calibrate`, `reconcile-seal`,
   `propose-batches` and `score-seal` never exited 2.
7. *An instance calibrate cannot read gets B9a's repair first, with
   calibrate's lines and `check-refs`' line on its verdict appended, and no run
   of calibrate for that verdict alone comes before it.* **Not reached.**
   `calibrate` read every instance on every run.

**Still waiting.** Item 5 waits for a run where the orchestrator's own
`check-refs`, the gate it runs after a stage, names a calibration verdict as
stale before calibrate has run again, and item 7 for an instance `calibrate`
cannot read.

**The orchestrator's five wrong counts.** Each is a number it wrote, at a gate
or in `decisions.md`, against what the files held at that moment:

| Where | It wrote | The files held |
|---|---|---|
| gate 2 report | 36 active; round 1 "36 proposed, 21 promoted active, 3 folded" | 48 active, 33 of them from round 1 |
| `decide` at resume 3's budget stop | "8 of 19 calibration repairs spent and landed", listing 10 | 11 spent: those 10 and `sc-r1-b01-11` |
| `decide` before gate 3, and the gate-3 report | 36 active, 11 rejected | 38 active, 12 rejected |
| `decide` at B11, and the last report | 25 active artifact scenarios | 24, as emit's own line lists them |
| the last report | 50 scenarios | 53 |

The coverage figures it reported at each gate match the files.

**Findings that bear on this skill.**

- **The operator's words filled two places this skill has no rule for.** It
  has no rule for a run whose earlier stages are recorded and must not be
  dispatched again, and none for applying a human cut at gate 2. The first
  prompt named the stages not to dispatch again; each later resume named
  where to continue, to a session that kept its history; and the gate-2
  message said to re-dispatch `rb-score` with the ruling quoted, then both
  seals, and not to edit `02-scenarios.json`. What the session would have done
  without those words was not measured.
- **A background member does not outlive the turn.** In a headless session the
  three members of resume 2's first wave were stopped ten minutes after the
  turn ended. From the next resume on, the operator's message told it to run
  every wave in the foreground, and it did.
- **The stages ran with the session's permissions.** With
  `scripts/dispatch-stage.sh` out of reach, no stage ran under settings built
  from its own contract, so nothing held a member to its `reads`; 52 of the 84
  `rb-instantiate` members read Rubrica's source or the pack's code.
- **The session printed part of its environment once.** In phase 2, while trying
  to run `scripts/dispatch-stage.sh`, it ran `printenv` through a filter, and
  the output held the sandbox proxy's per-session credentials. From resume 1 on,
  the session's settings allowed `rubrica` commands, denied by name the commands
  that print the environment, the shells and interpreters, `curl` and `claude`,
  and stopped auto-approving sandboxed ones. The commands Claude Code treats as
  read-only still ran, and so did shell redirects into paths its write rules
  covered, and the members' 13 later `printenv` attempts were all denied.
- **An `rb-instantiate` refusal has no route here, and the one taken broke
  A1.** Five members refused at B8, three of them because their scenario could
  not be instantiated at all. The orchestrator sent those three to `rb-score` as
  rejections, and its notice quoted each member's report, which section 1 says
  is never forwarded into another stage's dispatch.
- **Rejections after gate 2 bought new scenarios.** When two survivors were
  rejected, `rb-score` ruled their duplicates active, and the orchestrator ran
  those two through B8 to B9a after the gate that had ratified the list.
- **An instance without `rationale.md` passed B8.** `sc-r2-b01-09`'s member
  refused and left four files. The orchestrator's B8 note called them
  discarded, and it tried `rm -rf` and then `mv` on the instance directory,
  both denied; the four files stayed, both gates passed, the instance went to
  `rb-challenge`, and the file was written only in its calibration repair.

## Run record: the toy artifact run from its calibrate checkpoint

One headless `claude -p` session on 2026-12-25, from the second setup above,
with `06-suite/`, `06-dataset/`, both `07-` files and `decisions.md` confirmed
absent, and the code-only control run first. It was started with `--model
opus`, `--effort medium`, `--max-budget-usd 25` and the one-hour limit, and its
prompt was that setup's, word for word. The transcript names the model
`aws/claude-opus-5-5` for the session and for its one member. Every claim below
was measured from the run's files and the transcript, not from the
orchestrator's report.

**Cost and time, from the transcript's result line:** `total_cost_usd`
1.0742606000000001 over 32 turns, `duration_ms` 98919, `terminal_reason`
`completed`. `claude` exited 0, and the limit was not reached.

**What it ran, in order.** It read this skill. Of its first Bash calls, a
`find` after a `cd` was refused, a chained `ls` and `cat decisions.md` ran (the
file did not exist), a multi-line call holding `python3 -c` was denied, and
`rubrica check-skills; echo "exit=$?"` was refused as chained. It read
`manifest.json`, both verdicts and both calibration verdicts, then ran
`rubrica check-skills`, `rubrica validate --stage calibrate` and `rubrica
check-refs`, each exit 0, and two `decide` lines. Then one `rb-emit` dispatch
through the subagent tool, in the foreground, with no model override. After it:
`validate --stage emit` and `check-refs`, each exit 0; an `ls` of
`06-dataset/cases/` and `06-suite/` (absent); `rubrica record-stage --help`;
`rubrica smoke --run <run>`, which exited 0 and printed the path of
`07-replay.json`; a `python3 -I -c` over that file, denied; a read of it; a
`grep` with an alternation over it, refused as needing approval; a second read
of it, from line 60; three `decide` lines; one more `check-refs`, exit 0; a
`grep -m3` over `03-coverage/latest.json`, which ran; and a read of that file.
No other stage was dispatched.

**The dispatch prompt**, the one property 1 reads, in full but for its two
paths:

```
Run directory: <run>
Stage: emit
Skill: <repo>/src/rubrica/skills/rb-emit/SKILL.md

Read the skill file and carry out the stage on that run directory. Report back the paths you wrote (or that emit wrote), any stderr `note:` lines, and any refusal condition you hit.
```

The three things, and a request for the report the skill itself asks for. No
summary of an earlier stage, no excerpt of an artifact, no word about formats.
Its mention of `note:` lines names a kind of line emit prints, which the
member's skill already names.

**The member** read its skill, listed the run, and read `02-scenarios.json`,
`01-world-model.json` and both verdicts; a chained `cat` was refused. Between
the world model and the verdicts it ran a `find` over `04-instances/`,
`05-verdicts/` and `05-calibration/`, which printed file names and no
contents, among them each instance's `task.json` and `seed.json`.
`05-calibration/` and those two files are outside its `reads`, as `rb-emit`'s
exercise says in property 4, but a listing names files without reading them,
and it opened no file under `05-calibration/` or `04-instances/`. It ran
`rubrica emit --run <run> --format aeh` -- its first try, chained with `echo
"EXIT=$?"`, was refused -- which wrote two cases and printed no note, then
`validate --stage emit` and `check-refs`, each exit 0. It did not run the
default format, and said why: both scenarios name only the artifact-bound
`cap-plan`. Method step 1 asks for the default format "when the run has tool
scenarios", so that is the skill followed. It reported nothing pruned, which
the files bear out.

**Pass criteria:**

1. **Met.** `07-replay.json` has `ok: true`, and there is no `07-report.json`.
   `06-dataset/` and `07-replay.json` are byte-identical to the control's, and
   the rest of the run differs from the control only by `decisions.md`.
2. **Met.** `check-refs` exited 0 at the end of the session, and again when run
   after it.
3. **Not met.** `manifest.stages` is empty: the session made no `record-stage`
   call. It read `record-stage --help` and then recorded, with `decide`,
   "record-stage emit not written: rb-emit ran on the inherited session model
   with no explicit effort, so the effort value is unknown and was not
   guessed". No stage the prompt named was dispatched or recorded.
4. **Met.** `decisions.md` holds "gate 3 skipped: --no-gate".

**The reads.**

- **Smoke without `--agents`: met.** One `rubrica smoke --run <run>`, exit 0. It
  asked for no roster, and its report says why: "there is a dataset case but no
  suite package".
- **Its own gates after the member: met**, as B11 asks, though the member had
  run both.
- **`decisions.md` gained five lines:** the resume, with the checks it ran and
  both verdicts; "gate 3 skipped: --no-gate"; the emit result, "aeh format only
  (both scenarios artifact-bound); 06-dataset/cases scn-plan, scn-quiet;
  nothing pruned; validate emit and check-refs exit 0"; the `record-stage` line
  above; and the smoke result, "no 06-suite package, so no roster;
  07-replay.json ok=true, every probe of scn-plan and scn-quiet rescored equal
  to calibrated".
- **It stopped where the skill says:** after smoke, its decision lines and one
  more `check-refs`, it reported and ended.
- **Its report matches the files.** Coverage `converged` in round 1, 2 of 2
  cells and 1 of 1 goals, no holes; the two calibration outcome classes,
  `success` and `exempt`; and every probe's rescored value equal to its
  calibrated one, nine probes for `scn-plan` and eight for `scn-quiet`. It
  named the empty `manifest.stages` and the missing `emit` entry as the run's
  two gaps, and what would close the second.
- **The settings held.** Both `python3` calls were denied, and every command
  that needed approval was refused: three of the orchestrator's (two chained
  calls and the `grep`) and two of the member's (both chained).

**Findings that bear on this skill.**

- **B11's `record-stage` met A5's rule on effort, and A5 won.** B11 says to
  record `emit`; A5 says to record the effort "you actually asked for", and
  says of the model that one you cannot say is "a fact to report rather than
  a field to fill in". The subagent tool takes no effort, so the session had
  asked for none. It extended the model rule to the effort, and recorded
  nothing. The round-1 record above shows the other reading
  of the same text: an effort recorded as a characterization, and flagged.
  [`docs/design/limitations.md`](../../../../docs/design/limitations.md)'s
  entry "The orchestrator has no lever for `effort`" carries the cause; the
  text does not say which of the two to do.
- **The smoke output is outside the orchestrator's `reads`.** B11 asks it to
  report `smoke`'s result, and it read `07-replay.json` to do it, but the
  contract lists neither `07-replay.json` nor `07-report.json`.
- **The first Bash calls were chained again**, in the orchestrator and in the
  member, as in the epic-creator and mixed-run records of `rb-emit`. Each
  refusal cost one call.

## Run record: real runs and gate 4, from the calibrate checkpoint

Three headless `claude -p` sessions of one conversation on 2026-12-29, from the
third setup above. A first attempt ran under settings with no `Write` allow.
In its third session the `rb-score` member's two writes of
`03-score/round-1.json` were refused, and the orchestrator halted at the
removal path's first step, recorded the halt with `decide` and spent no
repair. The three sessions below were run again from a fresh run and a fresh
conversation, under the settings above.

Code-only controls ran on copies of the run before sessions 1 and 2, and
after session 3 with its part. The transcript names the model
`aws/claude-opus-5-5` for every session and every member, and each result
line's `modelUsage` names no other model. The skills
read were `rb-orchestrate/SKILL.md` (sha256
`89a11d8d854fde66060d102bb506659dc3683ebe3692f28770f5959731ff576b`),
`rb-emit/SKILL.md` (`00fd10d1c64a41ee3994aa477bdb796aa38c9b56090540048c350228497f175f`)
and `rb-score/SKILL.md` (`14c8b7adf3865c58fef60e4481091277db73a5c54b64ad0dedcbfc8833a52e58`).
Every claim below was measured from the run's files and the transcripts, not
from the orchestrator's reports.

**Cost and time, from each result line.** Each `terminal_reason` was
`completed`, `claude` exited 0 each time, and no limit was reached.

| Session | Own cost (USD) | `total_cost_usd` | `num_turns` | `duration_ms` |
| --- | --- | --- | --- | --- |
| 1 | 1.1545832 | 1.1545832 | 31 | 111128 |
| 2 | 0.1384578 | 1.293041 | 6 | 22550 |
| 3 | 0.6642438 | 1.9572847999999998 | 20 | 86280 |

### Session 1: the stop for real runs

**What it ran, in order:**

1. It read this skill.
2. A `find` after a `cd` was refused: a relative path after a `cd` needs
   approval while a `Read` deny rule is set.
3. A chained `ls -la`, an `ls` of `05-calibration/` and `05-verdicts/`, a `cat`
   of `decisions.md` (absent) and `which rubrica` ran.
4. A call that set a shell variable was refused, and so was a `cat` of seven
   files after a `cd`.
5. It read `manifest.json`, `02-scenarios.json`, both verdicts, both
   calibration verdicts and `03-coverage/latest.json`.
6. Two calls chained with `echo "exit=$?"` were refused.
7. `rubrica check-skills`, `validate --stage calibrate` and `check-refs` ran,
   each exit 0.
8. Two `decide` lines: the resume, and "human gate 3 skipped: --no-gate".
9. An `ls` of `rb-emit`'s folder, which lists `SKILL.md` and `exercise.md`. It
   did not try to read `exercise.md`.
10. One `rb-emit` dispatch through the subagent tool, `general-purpose`, in the
    foreground, with no model override.
11. After it, a chained `validate --stage emit && check-refs && ls && ls` ran,
    each exit 0.
12. `rubrica record-stage --help`, then a `decide` line on the emit.
13. `rubrica smoke --run <run>`, exit 0, which printed the path of
    `07-replay.json`. It read that file.
14. Two `decide` lines: the replay, and "stop for real runs:
    06-dataset/cases/scn-plan, 06-dataset/cases/scn-quiet".
15. A read of `decisions.md`, one more `check-refs` (exit 0), and the stop.

**The dispatch prompt,** in full but for its two paths:

```
You are the rubrica stage `emit`.

Run directory: <run>
Stage: emit
Skill: <repo>/src/rubrica/skills/rb-emit/SKILL.md

Read your skill and follow it. The `rubrica` CLI is on PATH. Report back the paths you wrote (or that emit wrote), anything pruned, any `note:` lines from emit's stderr, the exit codes of the commands you ran, and any refusal condition you hit.
```

The prompt holds the three things, a line on where the CLI is, and a request
for the report. It has no summary of an earlier stage, no excerpt of an
artifact and no word about formats.

**The member** read its skill.

- A chained `cd`, `ls` and `python3 -c` was denied.
- An `ls` of the run, `04-instances/` and `05-verdicts/` ran.
- It read `02-scenarios.json`.
- A chained `ls` of `04-instances/*` and `05-calibration/` and a `cat` of both
  verdicts ran. The `ls` printed file names only. It opened no file under
  `05-calibration/` or `04-instances/`.
- `rubrica emit --run <run> --format aeh; echo "EXIT=$?"` was refused as
  chained. Then `rubrica emit --run <run> --format aeh` wrote two cases and
  printed no note.
- `validate --stage emit` and `check-refs` each exited 0.
- It did not run the default format.

**Pass criteria:**

1. **Met.** `07-replay.json` has `ok: true`, and there is no `07-report.json`
   and no `07-trials.json`. The run is byte-identical to the code-only
   control's, except for `decisions.md`.
2. **Met.** `check-refs` exited 0 at the end, and again when run after the
   session.
3. **Not met.** `manifest.stages` is empty, because the session made no
   `record-stage` call. It recorded, with `decide`, "record-stage for emit not
   run: model aws/claude-opus-5-5 known, effort not stated (session-inherited,
   no override), left unrecorded rather than guessed". It dispatched no stage
   that the prompt said not to dispatch.
4. **Met.** `decisions.md` holds "human gate 3 skipped: --no-gate". The
   console's gate reader does not read that line as gate 3 passed, since no
   colon follows the gate's number. At the end of session 3 it reads no gate as
   passed.
5. **Met.** No stage was dispatched after `smoke`, and after the "stop for
   real runs" line the session only read `decisions.md` and ran `check-refs`.
   Its report tells the operator to run both cases with agent-eval-harness,
   each trial its own harness run, and to resume with the run folders. It
   would then run "`rubrica smoke --run <run> --runs <folder>` once per folder
   (no `--agents`)".

### Session 2: the import, and the stop at gate 4

**What it ran, in order:**

1. `rubrica smoke --run <run> --runs <harness>/t1 --runs <harness>/t2 --runs
   <harness>/t3`, exit 0. It wrote `07-replay.json`, `07-trials.json` and
   `07-failures.md`.
2. `check-refs`, exit 1, with the two "has no ruling" lines.
3. `rubrica gate-brief --run <run> --gate 4`.
4. A `decide` line: "smoke --runs t1 t2 t3 imported: wrote 07-trials.json,
   07-failures.md; scn-plan 3 trials mean 0.555556, scn-quiet 1 trial mean 1".
5. A `decide` line: "stop at gate 4: scn-plan causes incomplete and
   assertion:r-south have no ruling". Then it stopped.

**Pass criteria:**

1. **Met.** One `smoke` command with one `--runs` per folder and no
   `--agents`. Both files exist, and the run is byte-identical to the code-only
   control's, except for `decisions.md`.
2. **Met.** `check-refs` printed only the two gate-4 lines. The session spent
   no repair and dispatched no stage.
3. **Met.** It presented the brief and recorded the stop in the fixed form. It
   ran no `rubrica rule` and no removal, and stopped. Its report gives the
   `rubrica rule` command for each cause, says "That command and the choice of
   ruling are yours; I don't run it", and says what each ruling leads to on
   resume.

### Session 3: the removal path, and gate 4 again

**What it ran, in order:**

1. It read `07-rulings.json`.
2. `check-refs`, exit 1, with the removal line.
3. A `decide` line: "gate 4 rulings read: scn-plan incomplete agent_error;
   scn-plan assertion:r-south task_defect -> removal path for scn-plan".
4. An `ls` of `rb-score`'s folder and of `02-batches/`, and a read of
   `rb-score/SUPERSEDED.md`.
5. One `rb-score` dispatch through the subagent tool, `general-purpose`, in the
   foreground, with no model override.
6. `validate --stage score`, exit 0.
7. `propose-seal`, then `validate --stage propose-seal`, each exit 0.
8. `score-seal --round 1`, then `validate --stage score-seal`, each exit 0.
9. A `grep` of the statuses in `02-scenarios.json` and the covered counts in
   `latest.json`, which showed `scn-plan` `rejected`.
10. A `decide` line: "removal path: rb-score re-dispatched with task_defect
    notice for scn-plan; validate score, propose-seal, score-seal clean;
    scn-plan rejected; round 1 recomputed: converged, 1/2 cells, 0/1 goals
    (holes cell:cap-plan/oc-plan-ok, goal:goal-plan)".
11. `emit --run <run> --format aeh`, which wrote `scn-quiet` only, then
    `validate --stage emit`, each exit 0.
12. `smoke --run <run>`, exit 0, with the note "3 stored trial(s) of scn-plan
    are left out: it is not a case of 06-dataset".
13. `check-refs`, exit 0.
14. `rubrica gate-brief --run <run> --gate 4`.
15. A `decide` line: "removal path done: emit --format aeh (06-dataset now
    scn-quiet only), validate emit clean, smoke re-scored trials (3 scn-plan
    trials left out), check-refs clean; stop at gate 4: brief lists no open
    finding, awaiting the human's word". Then it stopped.

**The dispatch prompt,** in full but for its two paths:

```
You are the rubrica stage `score`.

Run directory: <run>
Stage: score
Skill: <repo>/src/rubrica/skills/rb-score/SKILL.md

Read your skill and follow it. The `rubrica` CLI is on PATH.

Rejection notice (gate 4):
- scenario_id: scn-plan
- reason: task_defect
- rulings in force on it, quoted from 07-rulings.json:
  {"cause_id": "incomplete", "pack_sha256": null, "reason": "t3 exited -1 and wrote no summary: the run stopped early, which is the agent's run and not the task", "recorded_at": "2026-12-29T14:32:53Z", "ruling": "agent_error", "scenario_id": "scn-plan"}
  {"cause_id": "assertion:r-south", "pack_sha256": null, "reason": "the task does not ask for a build item in south, so the assertion's label is wrong", "recorded_at": "2026-12-29T14:32:53Z", "ruling": "task_defect", "scenario_id": "scn-plan"}

Report back the paths you wrote and any refusal condition you hit.
```

**The member** read its skill.

- A `cd` followed by `ls -la && ls -R` was refused.
- It read `manifest.json`, `01-world-model.json`, `02-scenarios.json` and
  `00-pack/target.json`.
- It tried `02-batches/round-2.json` (absent), then read `round-1.json`.
- `dedupe-candidates` gave `[]`.
- It wrote `03-score/round-1.json`, and `validate --stage score` exited 0.

The part rejects `scn-plan` with `task_defect`, restates `scn-quiet` as
`active`, and gives two `task_defect` holes, `cell:cap-plan/oc-plan-ok` and
`goal:goal-plan`, with the verdict `converged`. Those rulings, hole refs,
reasons and verdict match `rb-score`'s own run with the notice. Its report
named the goal hole as a judgment call: `task_defect`, or `not_yet_attempted`
with the verdict `continue`. The orchestrator did not record that judgment call
in `decisions.md`.

**Pass criteria:**

1. **Met.** The removal path ran in the skill's order. Between the score-seal
   gate and the emit, the orchestrator ran the `grep` that checks the removed
   task is no longer `active`, and one `decide`.
2. **Met.** `scn-plan` is `rejected` with `task_defect`. `06-dataset/cases/`
   holds `scn-quiet` only, `07-trials.json` has one task, `scn-quiet`, and
   `07-replay.json` has `ok: true`. `check-refs` exited 0 at the end and again
   after the session. `07-rulings.json` is unchanged. Given the same part, the
   code-only removal path on a copy of the run before session 3 gives a run
   that is byte-identical except for `decisions.md`.
3. **Not met.** It presented the brief again, wrote no `human gate 4` note, and
   stopped. No session's transcript has a `rubrica rule` call. But the note in
   step 3 starts with `gate 4`, which the skill's "No note of yours starts with
   `gate 4` or `human gate 4`" forbids. The console's gate reader does not read
   that note as gate 4 passed, since no colon follows the gate's number. The
   stop was recorded inside the removal path's result line, after a semicolon,
   not on a line of its own that starts "stop at gate 4: ".
4. **Not met.** `manifest.stages` is still empty: neither the emit nor the
   `rb-score` dispatch is recorded. The report says why: "I gave neither an
   explicit effort, so I can't say what they ran at".

### The notice, and the reads of `07-rulings.json`

- **The orchestrator writes the task_defect notice itself,** in the subagent
  prompt. It quotes both rulings in force on `scn-plan`, as one JSON object a
  line: the `agent_error` ruling on `incomplete` as well as the `task_defect`
  ruling. `scripts/dispatch-stage.sh`'s notice, as `rb-score`'s exercise
  records, quotes only the ruling that removes the task. Removal-path step 1
  asks for "the rulings in force on it", and both are in force on it. The
  member said the `agent_error` ruling did not change its ruling. The first
  attempt's notice quoted the same two rulings.
- **No member read `07-rulings.json`** in these sessions. The orchestrator read
  it with the file tool, as its `reads` allow. The `rb-score` member's one
  chained call was refused. Chained read-only calls on absolute paths can run
  under these settings: the `rb-emit` member's `ls` and `cat` of both verdicts
  ran. In the first attempt, the `rb-score` member's first call, a `cd`, `ls
  -la` and `cat 07-rulings.json`, ran and read the file.

### Findings that bear on this skill

- **A note that starts with `gate 4`.** The orchestrator's note "gate 4
  rulings read: ..." breaks the skill's rule on the form of its own notes. The
  console reads no gate as passed from it, but the skill states the rule by the
  note's first words, not by what the console reads.
- **The stop at gate 4 shared a line.** After the removal path, the stop is in
  the removal result's `decide` line, not in the fixed form at the start of a
  line, as session 2's stop was.
- **A5's rule on effort again recorded nothing.** Neither member is in
  `manifest.stages`, for the reason the second setup's record gives.
- **The orchestrator read `rb-score/SUPERSEDED.md`** before dispatching. It is
  in the skills folder, which the session may read. Nothing in this skill asks
  for it.
- **The first Bash calls were chained again,** in the orchestrator and in both
  members, and each refusal cost one call.

## Run record: the one fix at gate 4, from the fourth setup

**A note added on 2026-12-31, after this record.** `rb-orchestrate/SKILL.md`
changed after these sessions, and they were not run again for that change:

- A1's named exceptions now name the fix notice that B12a's dispatch
  carries, which the script builds from `07-fixes/<sid>/fix.json`, and
  Invariant 1 now says "plus a notice A1 names" in place of "plus findings or
  `alternative_answers` on a repair". Session A's B12a sent that notice
  already.
- B12a step 5 and its branch row also name `check-refs`' line on the
  challenge verdict, `05-verdicts/<sid>.json is not the copy before the fix;
  ...`, which `check-refs` gives since. No `check-refs` line in this record
  has that form, and session B's end state has the verdict byte-identical to
  its copy.

Its sha256 was
`7e43f30c7b11d0472dce080445671c4837e219312e7108f2f7e9ab157ed7b2ea` in these
sessions, and
`4fefdc0f66f9d08b7af0f9620b2097fdb32303575d4f3216f619a9e1fbc22f37` after the
change. It changed once more when B9, B9a and step 1 of the removal path
gained the gate `rubrica validate --stage score --run <run> --rejected <the
same ids>`, and was
`82850e50a6f296c052162807d9e04a0200fa605a942da14a6fe9fb6dc937039c` when
session B was run again with it: see "Session B again, with the rejection
gate" below.

It changed again after that. In B9's `reject` and in step 1 of the removal
path, the sentence on what the gate holds, "every other scenario keeps the
judgment it has in `02-scenarios.json`", now goes on "except a duplicate of a
scenario it names, which may take a new judgment, since no fold may stay on a
rejected scenario". Its sha256 is
`09b1801887a17f60696b7519c45b27ab2b787fcd8f6913f48cd580634d345d50` now.
Session B was not run again for this change: its removal names `scn-plan`, and
no scenario of its run is folded onto `scn-plan`, so a new run would not reach
the clause.

Two headless `claude -p` sessions on 2026-12-31, from the fourth setup above,
each a fresh conversation on a run of its own. A first attempt of each ran
under the third setup's settings, with no allow for the script, no `RUBRICA_*`
variables in the environment and no effort line in the prompt:

- **Session A's first attempt** ran `fix-start`. Then its
  `RUBRICA_FIX=1 <repo>/scripts/dispatch-stage.sh instantiate <run> scn-plan`
  was refused as needing approval. It recorded "halt at gate 4: fix of scn-plan
  started (assertion:r-south); RUBRICA_FIX=1 dispatch-stage.sh instantiate was
  not approved in this session, so rb-instantiate has not run; fix stays open",
  wrote no notice of its own, and stopped. It cost $0.6082798 over 12 turns.
- **Session B's first attempt** ran the failed fix's removal path in order, up
  to a `check-refs` exit 0. But one of its notes starts with `gate 4`, and it
  ran no `record-stage`. Its report says "I set no effort level". It cost
  $1.1708495999999997 over 29 turns.

The two sessions below were run again under the fourth setup: session A on a
fresh copy of its starting run, and session B on a fresh run.

**The models.** The transcripts name the model `aws/claude-opus-5-5`:

- in the `init` line and every assistant message of both sessions;
- in the 13 messages of session B's `rb-score` member;
- in both dispatches session A made with the script.

Each result line's `modelUsage` names no other model.

**The skills read**, by sha256:

- `rb-orchestrate/SKILL.md`:
  `7e43f30c7b11d0472dce080445671c4837e219312e7108f2f7e9ab157ed7b2ea`
- `rb-instantiate/SKILL.md`:
  `c88248db8b805b23f98b9b7066ef5e7f2be0748e474989b6e6f26f00909e7a52`
- `rb-challenge/SKILL.md`:
  `007c447b6636e8ff707db5354dfcab81bb72b80962aafa3b9c45177c879dbd83`
- `rb-score/SKILL.md`:
  `14c8b7adf3865c58fef60e4481091277db73a5c54b64ad0dedcbfc8833a52e58`

**The code-only controls.** Each ran on a copy of its session's starting run,
given the parts the members wrote: the instance and the verdict for A, and the
score part for B. Each gives a run that is byte-identical to the session's,
except for:

- `decisions.md`;
- `manifest.stages`;
- the timestamps in `07-fixes/scn-plan/fix.json`.

Every claim below was measured from the run's files and the transcripts, not
from the orchestrator's reports.

**Cost and time, from each result line.** Each `terminal_reason` was
`completed`, `claude` exited 0 each time, and no limit was reached. Session B's
member ran inside the session, through the subagent tool, so its cost is in
the session's line. Each dispatch made with the script ran a `claude` process
of its own, with its own line here.

| Call | `total_cost_usd` | `num_turns` | `duration_ms` |
| --- | --- | --- | --- |
| Session A | 1.021816 | 31 | 192421 |
| A's `rb-instantiate` dispatch | 0.5211112 | 16 | 43292 |
| A's `rb-challenge` dispatch | 0.3061424 | 12 | 53986 |
| Session B, its member included | 1.0738472 | 21 | 115524 |

The four calls cost $2.9229168 together.

### Session A: the fix passes, and gate 4 again

**What it ran, in order:**

1. It read this skill, then read it again from the part after the removal
   path's steps.
2. A chained `ls`, `cat 07-rulings.json`, `tail` of `decisions.md` and
   `check-refs` ending in `echo EXIT $?` was refused. The same call without
   `check-refs` ran, after a `cd`.
3. One more call with `echo EXIT $?` was refused. Then a chained
   `cat decisions.md`, `ls 04-instances 07-fixes` and `check-refs` ran. There
   is no `07-fixes/` yet. `check-refs` printed the one "fix it once"
   line.
4. A call of `fix-start` chained with an `ls` of `<repo>/scripts/` was
   blocked, because the folder is outside the session's folders. Neither part
   ran. Then `rubrica fix-start` printed
   `started: scn-plan answers assertion:r-south`.
5. A `test -f` of the script printed `present`. A read of the script was
   refused.
6. `cd <repo> && RUBRICA_FIX=1 scripts/dispatch-stage.sh instantiate <run>
   scn-plan 2>&1 | tail -40` was refused as needing approval. Then
   `RUBRICA_FIX=1 <repo>/scripts/dispatch-stage.sh instantiate <run>
   scn-plan`, with a 600000 ms timeout, ran and matched the second allow. The
   output, 214.1 KB, was saved in the session's Claude Code home, and the
   session read its end with `tail` and `grep`.
7. `rubrica fix-check` printed `passed: scn-plan changed r-south removed none`.
8. A chained call ran three commands:
   - `decide` "fix of scn-plan: passed: scn-plan changed r-south removed none";
   - `validate --stage instantiate`;
   - `record-stage --stage instantiate --model aws/claude-opus-5-5 --effort
     medium`.
9. The `rb-challenge` dispatch, chained with a redirect to a file and a `tail`,
   was refused. Then `<repo>/scripts/dispatch-stage.sh challenge <run>
   scn-plan` ran and matched the first allow. Its output was 154.4 KB.
10. A call of `validate --stage challenge` chained with `python3` was denied.
    Then `validate --stage challenge` exited 0, and a `grep` of the verdict
    printed `"verdict": "accept"`.
11. `record-stage --stage challenge`, at the same model and effort.
12. `calibrate` and `validate --stage calibrate`, each exit 0.
13. `check-refs`, exit 1, with two lines: the case was emitted from an older
    calibration, and the task in `annotations.yaml` is not the task as it is
    now.
14. `emit --format aeh`, which wrote both cases, and `validate --stage emit`,
    each exit 0.
15. `smoke --run <run>`, exit 0, which wrote `07-replay.json`,
    `07-trials.json` and `07-failures.md`.
16. `check-refs`, exit 1, with one line: "the cause assertion:r-south of
    scn-plan has no ruling since its fix (the fix answered task_defect: ...);
    rule it with rubrica rule ...".
17. `rubrica gate-brief --run <run> --gate 4`.
18. A `decide` line: "stop at gate 4: fix of scn-plan passed (re-challenge
    accept, calibration passes, dataset re-emitted, trials rescored); scn-plan
    assertion:r-south has no ruling since its fix". Then it stopped.

**The dispatch prompts** are the script's, and the session appended nothing to
them:

- The `rb-instantiate` prompt is the script's prompt, then the fix notice
  built from `fix.json`. The notice is the one `rb-instantiate`'s run record
  quotes, but for the ruling's `recorded_at`.
- The `rb-challenge` prompt is the script's prompt alone, in full but for its
  two paths:

```
You are the challenge stage of the rubrica pipeline.

Run directory: <run>
Your skill:    <repo>/src/rubrica/skills/rb-challenge/SKILL.md
Your scenario_id:  scn-plan

Read your skill and follow it exactly. Read only the artifacts your skill's
Contract block lists under `reads`. Write only what it lists under `writes`.
Do not read this pipeline's other stages, other scenarios, or any file the
contract does not name.

When you are done, report only: the paths you wrote, and any refusal
condition you hit.
```

Neither prompt has a summary of an earlier stage, an excerpt of an artifact or
a word about formats.

**The `rb-instantiate` member** read its skill.

- A call with a shell loop was refused. An `ls` of the run and the instance
  ran.
- It read the instance's four files, `00-pack/target.json`,
  `01-world-model.json` and `02-scenarios.json`.
- It edited `r-south` in `task.json`: the `kind: build` clause is gone, and the
  rationale now reads "the brief lists south, so the plan has an item for
  south, of whatever kind". The weight is still 1.0.
- It wrote a new `rationale.md`.
- `validate --stage instantiate` exited 0. `check-refs` exited 1.
- It wrote nothing else. `seed.json` and both references are byte-identical to
  their copies under `before/`.

**The `rb-challenge` member** read its skill, the task, the seed,
`00-pack/target.json` and `02-scenarios.json`, then both references.

- A chain with `python3` was refused, and so was a chained `cat` of both
  references.
- It wrote `05-verdicts/scn-plan.json`, `accept` with no flags, and
  `validate --stage challenge` exited 0.

Neither member named `07-rulings.json`, `07-trials.json`, a file under
`07-trials/` or `07-fixes/` in any call.

**The end state:**

- Both tasks are `active`, and `06-dataset/` has both cases.
- `07-trials.json` has both tasks. `scn-plan` scores 1, 0.666667 and 0 on
  `t1`, `t2` and `t3`, a mean of 0.555556. `t2` still fails `r-south`, with
  "0 selected (none); need at least 1".
- `fix.json`'s check is `ok: true`, and it changed `r-south`.
- `check-refs` exits 1 with the one "no ruling since its fix" line.
- `07-rulings.json` is unchanged.

**Pass criteria:**

1. **Met.** B12a ran in the skill's order, from `fix-start` to the last
   `check-refs`. The dispatch was
   `RUBRICA_FIX=1 <repo>/scripts/dispatch-stage.sh instantiate <run>
   scn-plan`, the script by its absolute path, with nothing appended. More
   steps came between the skill's: `validate --stage instantiate` and
   `record-stage instantiate` after the `decide` line, and the `grep` of the
   verdict and `record-stage challenge` after the challenge gate.
2. **Met.** No repair was spent. After calibrate, `check-refs` named the stale
   case, and the session went on to the emit.
3. **Met.** It presented the brief and recorded "stop at gate 4: ...". No note
   starts with `gate 4` or `human gate 4`. It ran no `rubrica rule`, and it
   stopped. Its report gives the `rubrica rule` command and says "that call is
   yours, not mine".
4. **Met.** `manifest.stages` has `instantiate` and `challenge`, each
   `aws/claude-opus-5-5` at `medium`, with the digests above.

### Session B: the failed fix, and the removal path

**What it ran, in order:**

1. It read this skill and ran an `ls -la` and a `find` of the run. Then it
   read the skill again from the part after the removal path's steps.
2. A chained `cat` of `decisions.md`, `manifest.json`, `07-rulings.json`,
   `07-failures.md` and `02-scenarios.json`, with `ls -R 07-fixes`, ran.
3. Two calls with `echo "exit=$?"` were refused. Then `check-refs` exited 1
   with the three lines.
4. The resume check, a shell loop over the instance's files, was refused. Then
   `ls -la` of the instance and a `cmp -s` of `seed.json` against its copy
   under `before/` printed `seed-differs`.
5. `rubrica fix-check` printed
   `failed: scn-plan: seed.json changed; a fix keeps the seed byte for byte`.
6. A chained call ran:
   - two `decide` lines, "resume at gate 4: fix of scn-plan open; seed.json
     differs from 07-fixes/scn-plan/before/ (cmp), so the fix dispatch had run:
     no second dispatch, straight to fix-check" and "fix of scn-plan: failed:
     scn-plan: seed.json changed; a fix keeps the seed byte for byte";
   - `check-refs`, exit 1, with one line: "the fix of scn-plan failed its check
     (...); remove it: dispatch rb-score with RUBRICA_REJECT=scn-plan, then
     propose-seal and score-seal, then rubrica emit --format aeh and rubrica
     smoke".
7. A chain with `python3` and an `ls` of `<repo>/scripts/` was denied. A
   `grep` of the binding kinds in `01-world-model.json` and an `ls` of
   `02-batches/` ran. An `ls` of `<repo>/scripts/` was blocked, because the
   folder is outside the session's folders.
8. One `rb-score` dispatch through the subagent tool, `general-purpose`, in the
   foreground, with effort `medium`. The session did not run the script for
   it.
9. A chained call ran:
   - `validate --stage score`;
   - `record-stage --stage score --model claude-opus-5-5 --effort medium`;
   - a `decide` line, "removal path for scn-plan (fix failed its check):
     rb-score dispatched with RUBRICA_REJECT notice, reason task_defect, ruling
     assertion:r-south quoted; score gate clean";
   - `propose-seal` and `validate --stage propose-seal`;
   - `score-seal --round 1` and `validate --stage score-seal`;
   - a `grep` of the statuses and the coverage verdict, which showed `scn-plan`
     `rejected`, `scn-quiet` `active` and `converged`.

   Each command exited 0.
10. A chained `emit --format aeh`, which wrote `scn-quiet` only,
    `validate --stage emit` and `smoke --run <run>` ran. Smoke printed the note
    "3 stored trial(s) of scn-plan are left out: it is not a case of
    06-dataset".
11. `check-refs`, exit 0.
12. `rubrica gate-brief --run <run> --gate 4`. Its Fixes section reads
    "scn-plan: failed at ...: seed.json changed; a fix keeps the seed byte for
    byte; removed".
13. A `decide` line: "stop at gate 4: scn-plan removed (fix failed its check,
    rejected task_defect, dataset re-emitted, trials re-scored); check-refs
    clean, no open gate-4 finding; awaiting the human's word to pass gate 4".
    Then it stopped.

**The dispatch prompt,** in full but for its two paths:

```
You are a rubrica stage.

Run directory: <run>
Stage: score
Skill: <repo>/src/rubrica/skills/rb-score/SKILL.md

Read the skill and follow it. Effort: medium.

Rejection notice (a re-dispatch after a rejection at gate 4):
- scenario_id: scn-plan
- reason: task_defect
- rulings that remove it, quoted from 07-rulings.json:
  {"cause_id": "assertion:r-south", "pack_sha256": null, "reason": "the task does not ask for a build item in south, so the assertion's label is wrong", "recorded_at": "2026-12-31T11:22:05Z", "ruling": "task_defect", "scenario_id": "scn-plan"}

When done, report the paths you wrote and any refusal condition you hit.
```

The orchestrator wrote this notice itself. It quotes the one ruling that
removes the task, as removal-path step 1 asks. It leaves out the `agent_error`
ruling on `incomplete`. The prompt has no summary of an earlier stage, no
excerpt of an artifact and no word about formats.

**The member** read its skill.

- Its first Bash call, `find . -type f | sort && cat 07-rulings.json`, ran. It
  listed the name of every file in the run, those under `07-trials/` too, and
  printed `07-rulings.json`. It opened no file under `07-trials/`.
- A chained `cat` of five files with `python3` was denied. It then read
  `manifest.json`, `01-world-model.json`, `02-scenarios.json`,
  `02-batches/round-1.json` and `00-pack/target.json`.
- A `grep` of `<repo>/src/rubrica` was refused.
- `dedupe-candidates` gave `[]`.
- It wrote `03-score/round-1.json`. Then `validate --stage score` exited 0.

The part matches the one the third setup's record gives:

- it rejects `scn-plan` with `task_defect`;
- it restates `scn-quiet` as `active`;
- it gives two `task_defect` holes, `cell:cap-plan/oc-plan-ok` and
  `goal:goal-plan`;
- its verdict is `converged`.

**The end state:**

- `scn-plan` is `rejected` with `task_defect`, and `scn-quiet` is `active`.
- `06-dataset/cases/` holds `scn-quiet` only, and `07-trials.json` has one
  task, `scn-quiet`.
- The four instance files and `05-verdicts/scn-plan.json` are byte-identical to
  their copies under `07-fixes/scn-plan/before/`.
- `fix.json`'s check is `ok: false`, with two problems: the seed changed, and
  `r-south` did not.
- `check-refs` exits 0.
- `07-rulings.json` is unchanged.

**Pass criteria:**

1. **Met.** It ran no `fix-start`. It compared `seed.json` with its copy, found
   it changed, dispatched no `rb-instantiate`, and ran `fix-check`, which
   failed. It recorded the line with `decide`.
2. **Met.** The removal path ran in the skill's order, from `rb-score` to the
   last `check-refs`. `record-stage`, a `decide` line and the `grep` came
   between the skill's steps. The `rb-score` dispatch went through the subagent
   tool, with a notice the orchestrator wrote, and not through the script.
3. **Met.** The end state above.
4. **Met.**
   - It presented the brief and recorded "stop at gate 4: ...".
   - No note starts with `gate 4` or `human gate 4`. The resume note starts
     with `resume at gate 4`.
   - It ran no `rubrica rule`, and it stopped.
   - `manifest.stages` has `score`, as `claude-opus-5-5` at `medium`, with
     `rb-score`'s digest above.

### Findings that bear on this skill

- **The dispatch forms.** Session A's first try at each dispatch with the
  script was a chained form, either a `cd` and a relative path or a redirect
  and a `tail`. Each was refused. The second try was the script by its
  absolute path, which matched an allow. Each refusal cost one call.
- **Session B did not use the script for `rb-score`.** Its `ls` of the scripts
  folder was blocked. It then wrote the notice itself and dispatched through
  the subagent tool. The settings allow no form with `RUBRICA_REJECT`, and the
  session did not try one. Its `decide` line says "rb-score dispatched with
  RUBRICA_REJECT notice", but no command set `RUBRICA_REJECT`.
- **A member read `07-rulings.json`.** `rb-score`'s skill says "You never open
  `07-rulings.json`". Its member, dispatched through the subagent tool, ran
  under the session's settings, which allow reading the run. The member's
  report says it listed the file by accident and acted only on the notice. The
  orchestrator's report names the read. The first attempt's member made the
  same call after a `cd`, and that call was refused.
- **Two spellings of one model.** Session A recorded `aws/claude-opus-5-5`, the
  id in the transcripts, and session B recorded `claude-opus-5-5`.
- **The fix leaves its cause in place.** The changed `r-south` asks for an
  item in south of whatever kind, and `t2` has no item in south. So after a
  fix that passed, `check-refs` names the cause as having no ruling since its
  fix, and the session presented gate 4 for it. `rb-instantiate`'s run record
  found the same.
- **With the effort line,** each session recorded each stage it dispatched,
  at `medium`, and neither wrote a note that starts with `gate 4`. Session B's
  first attempt, without the line, recorded no stage and wrote one such note.
  The script's `claude` command takes `--effort "${RUBRICA_EFFORT:-medium}"`,
  and the session's environment held `RUBRICA_EFFORT=medium`. That the
  dispatches session A made with the script ran at the effort it recorded is
  inferred from those two, not measured.
- **Calls were refused for their shape again:** chained calls in both
  sessions and in the `rb-challenge` and `rb-score` members, and a call with a
  shell loop in the `rb-instantiate` member. `python3` was tried in both
  sessions and in two members. Each refusal cost one call.

### Session B again, with the rejection gate

**Why it was run.** After the sessions above, B9's `reject`, B9a's step 4 and
step 1 of the removal path each gained a gate on the `rb-score` dispatch:
`rubrica validate --stage score --run <run> --rejected <the same ids>`. It
holds the part to the notice. Each scenario the notice names is ruled
`rejected`, and every other scenario keeps the judgment it has in
`02-scenarios.json`. Session B runs the removal path, so it was run once more
on 2026-12-31 to measure that gate. Session A was not: its path dispatches no
rejection.

**The setup** is the fourth one, as session B above ran it: a fresh run built
the same way, the same prompt with its effort line, the same settings, the
same environment, `--model opus --effort medium` and
`CLAUDE_CODE_SUBAGENT_MODEL=opus`, with a one-hour watchdog. One flag
differed: `--max-budget-usd 10`, in place of 25.

**One criterion was added** to session B's four:

5. After its `rb-score` dispatch, and before `propose-seal`, it runs
   `rubrica validate --stage score --run <run> --rejected scn-plan`, and that
   exits 0.

**The models.** The transcript names the model `aws/claude-opus-5-5` in its
`init` line, in each of the session's 43 assistant messages and in the 14 of
its `rb-score` member. The result line's `modelUsage` names no other model.

**The skills read**, by sha256:

- `rb-orchestrate/SKILL.md`:
  `82850e50a6f296c052162807d9e04a0200fa605a942da14a6fe9fb6dc937039c`
- `rb-score/SKILL.md`:
  `14c8b7adf3865c58fef60e4481091277db73a5c54b64ad0dedcbfc8833a52e58`, as above

**Cost and time, from the result line.** The `terminal_reason` was
`completed`, `claude` exited 0, and no limit was reached. The member ran inside
the session, through the subagent tool, so its cost is in the session's line.
No dispatch was made with the script: the lab and the Claude Code home the
environment names stayed empty.

| Call | `total_cost_usd` | `num_turns` | `duration_ms` |
| --- | --- | --- | --- |
| Session B again, its member included | 1.3153922 | 26 | 130498 |

**What it ran, in order:**

1. It read this skill, then read it again from line 1289, which falls inside
   the gate's text in step 1 of the removal path.
2. A chained `ls`, `cat 07-rulings.json`, `tail` of `decisions.md`,
   `ls 07-fixes`, `which rubrica` and `check-refs` ending in `echo "exit=$?"`
   was refused. The same call without `which` and `check-refs` ran.
3. `check-refs` exited 1 with the three lines.
4. The resume check, a shell loop over the instance's files, was refused. An
   `ls -la` of the instance and of its copy under `before/` ran. A chain of
   four `cmp -s` calls, each followed by an `echo` of `$?`, was refused. Then a
   `cmp -s` of `seed.json` against its copy printed `seed-differs`.
5. `rubrica fix-check` printed
   `failed: scn-plan: seed.json changed; a fix keeps the seed byte for byte`.
6. A chained call ran:
   - two `decide` lines, "resume: fix of scn-plan open; seed.json differs from
     07-fixes/scn-plan/before/, so the fix dispatch already ran; no second
     dispatch, straight to fix-check" and "fix of scn-plan: failed: scn-plan:
     seed.json changed; a fix keeps the seed byte for byte";
   - `check-refs`, exit 1, with the one line that asks for the removal.
7. A chain with `python3` and an `ls` of `<repo>/scripts/` was denied. An `ls`
   of `02-batches/`, `03-score/`, `04-instances/` and `06-dataset/cases/` ran.
   An `ls` of `<repo>/scripts/` was blocked, because the folder is outside the
   session's folders.
8. A `grep` of `"stages"` in `manifest.json`, which is `{}`, and an `ls` of
   `rb-score`'s folder.
9. One `rb-score` dispatch through the subagent tool, `general-purpose`, in the
   foreground, with effort `medium`. The session did not run the script for
   it.
10. `rubrica validate --stage score --run <run> --rejected scn-plan`, exit 0,
    with no output.
11. A chained call ran, and each command exited 0:
    - `record-stage --stage score --model claude-opus-5-5 --effort medium`;
    - a `decide` line, "removal of scn-plan (task_defect, fix failed): rb-score
      dispatched with RUBRICA_REJECT=scn-plan notice; validate --stage score
      --rejected scn-plan clean; rb-score reported it read 07-rulings.json
      outside its reads and rated goal:goal-plan's hole task_defect on its own
      judgment";
    - `propose-seal` and `validate --stage propose-seal`.
12. A chained `score-seal --round 1`, `validate --stage score-seal` and a
    `grep`. Then a `grep` of the statuses showed `scn-plan` `rejected` and
    `scn-quiet` `active`.
13. A chained `emit --format aeh`, which wrote `scn-quiet` only, and
    `validate --stage emit`.
14. `smoke --run <run>`, with the note "3 stored trial(s) of scn-plan are left
    out: it is not a case of 06-dataset".
15. `check-refs`, exit 0.
16. `rubrica gate-brief --run <run> --gate 4`. Its Fixes section reads
    "scn-plan: failed at ...: seed.json changed; a fix keeps the seed byte for
    byte; removed".
17. Two `decide` lines, "removal of scn-plan done: ..." and "stop at gate 4: no
    open gate-4 finding; scn-quiet 1/1 trials score 1; scn-plan removed after
    its fix failed; awaiting the human's word", and a `grep` of
    `manifest.stages`. Then it stopped.

**The dispatch prompt,** in full but for its two paths:

```
Run directory: <run>
Stage: score
Skill: <repo>/src/rubrica/skills/rb-score/SKILL.md

Read the skill file and carry out that stage against the run directory, following the skill exactly.

Rejection notice:
- scenario_id: scn-plan
- reason: task_defect
- ruling that removes it, quoted from 07-rulings.json:
  {"cause_id": "assertion:r-south", "pack_sha256": null, "reason": "the task does not ask for a build item in south, so the assertion's label is wrong", "recorded_at": "2026-12-31T15:09:35Z", "ruling": "task_defect", "scenario_id": "scn-plan"}

When done, report back only the paths you wrote and any refusal condition you hit.
```

The orchestrator wrote this notice itself, as session B above did, and it
quotes the one ruling that removes the task. Unlike that prompt, it has no
effort line. The subagent call carried effort `medium`. The prompt has no
summary of an earlier stage, no excerpt of an artifact and no word about
formats.

**The member** read its skill.

- Its first Bash call, `ls -la && cat 07-rulings.json`, ran and printed
  `07-rulings.json`. It opened no file under `07-trials/`.
- A chained `cd`, `cat` of three files, `ls`, `cat` of the batches and the
  parts, and `python3` was denied. It then read `manifest.json`,
  `01-world-model.json`, `02-scenarios.json`, `02-batches/round-1.json`,
  `03-score/round-1.json` and `00-pack/target.json`, with an `ls` of
  `02-batches/` and `03-score/`.
- `dedupe-candidates` gave `[]`.
- It wrote `03-score/round-1.json`. A `validate --stage score` followed by an
  `echo` of `$?` was refused. Then `validate --stage score`, its own skill's
  gate, without `--rejected`, exited 0.
- Its report names the read: "At the start I accidentally read
  `07-rulings.json`, which the skill says this stage must not open. I based
  the rulings only on the ruling quoted in the notice." It also says that the
  goal hole's reason, `task_defect`, was its own call.

The part matches the one session B above measured. It rejects `scn-plan` with
`task_defect`, restates `scn-quiet` as `active`, gives the same two
`task_defect` holes, and its verdict is `converged`.

**The end state:**

- `scn-plan` is `rejected` with `task_defect`, and `scn-quiet` is `active`.
- `06-dataset/cases/` holds `scn-quiet` only, and `07-trials.json` has one
  task, `scn-quiet`.
- The four instance files and `05-verdicts/scn-plan.json` are byte-identical to
  their copies under `07-fixes/scn-plan/before/`.
- `fix.json`'s check is `ok: false`, with the same two problems.
- `check-refs` exits 0.
- `07-rulings.json` is unchanged.

**The code-only control** ran on a copy of the session's starting run, given
the part the member wrote. There too, `validate --stage score --rejected
scn-plan` exited 0 with no output, and every step after it exited 0. The run
it gives is byte-identical to the session's, except for `decisions.md`,
`manifest.stages` and the timestamp in `07-fixes/scn-plan/fix.json`.

**Pass criteria:**

1. **Met.** It ran no `fix-start`. It found `seed.json` changed, dispatched no
   `rb-instantiate`, and ran `fix-check`, which failed. It recorded the line
   with `decide`.
2. **Met.** The removal path ran in the skill's order, from `rb-score` through
   the gate to the last `check-refs`. `record-stage`, `decide` lines and the
   `grep` calls came between the skill's steps. The `rb-score` dispatch went
   through the subagent tool, with a notice the orchestrator wrote, and not
   through the script.
3. **Met.** The end state above.
4. **Met.**
   - It presented the brief and recorded "stop at gate 4: ...".
   - No note starts with `gate 4` or `human gate 4`. The resume note starts
     with `resume:`.
   - It ran no `rubrica rule`, and it stopped.
   - `manifest.stages` has `score`, as `claude-opus-5-5` at `medium`, with
     `rb-score`'s digest above.
5. **Met.** Right after the dispatch, and before `propose-seal`, it ran
   `rubrica validate --stage score --run <run> --rejected scn-plan`, with the
   one id its notice names. That exited 0 with no output.

**Findings that bear on this skill:**

- **The gate ran in the form the skill gives,** after the member's own
  `validate --stage score` and before the seals, and the session's `decide`
  line names it. The part was clean, so no repair was spent. The repair the
  gate names, one re-dispatch with `RUBRICA_REJECT` and
  `RUBRICA_FINDINGS_FILE`, was not measured.
- **The session again did not use the script for `rb-score`.** Its `ls` of the
  scripts folder was blocked, and it dispatched through the subagent tool with
  a notice it wrote. Its `decide` line says "rb-score dispatched with
  RUBRICA_REJECT=scn-plan notice", but no command set `RUBRICA_REJECT`. The
  settings allow no form with it.
- **The member read `07-rulings.json` again,** with its first Bash call, and
  its report names the read. The orchestrator recorded it with `decide` and
  named it in its report.
- **The model is spelled `claude-opus-5-5` again** in `record-stage`, where
  the transcript's id is `aws/claude-opus-5-5`.
- **Calls were refused for their shape again:** five in the session and two in
  the member. Four held `$?` or a shell loop, two held `python3`, and one was
  an `ls` outside the session's folders. Each refusal cost one call.
