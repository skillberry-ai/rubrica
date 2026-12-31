# Artifact binding s4-pr3: the one fix for a task defect — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A task that a person rules a task defect at gate 4 gets one fix before it is removed. rb-instantiate is
dispatched again with the ruling as its finding. It keeps `seed.json` byte for byte and changes or removes only
the assertions the ruling names. A code check holds the fix to those rules. Then challenge, calibrate and emit
run again, and smoke scores the stored runs again with no new runs. A second task defect on the task, or a fix
that fails the check, removes the task through the s4-pr2 removal path.

**Architecture:**
- A new module `fixes.py` and a new run folder `07-fixes/<sid>/`. They hold the fix record, the copy of the
  instance before the fix, and the budget: one fix per task.
- `rubrica fix-start` writes the record and the copy. `rubrica fix-check` compares the instance with the copy.
  On a pass it records the check. On a failure it puts the copy back.
- `rulings.py` decides what each standing task_defect asks for: a fix, a check, or a removal.
- check-refs' gate-4 rule 6 is split by that answer, and `check_fixes` holds the record to the run.
- dispatch-stage.sh gains `RUBRICA_FIX=1`. It builds the fix notice from the record, moves nothing aside, and
  denies writes to the seed.
- rb-instantiate gains a fix mode.
- The console gains a fix step before the removal step. rb-orchestrate gains the same path.
- A fixed task gets no re-seed and no calibration repair.
- The pipeline diagram shows the fix as a note.
- A stored trial is held to every file of its case, not only `input.yaml` (Task 1, pending Boaz).

**Tech Stack:** Python 3.13, standard library, argparse CLI, JSON Schema documents under `src/rubrica/schema/`,
pytest. The console is the existing stdlib server and `static/app.js`.

**Spec:** `docs/superpowers/specs/2026-12-24-artifact-binding-s4-design.md` (approved 2026-12-24). Section 5
("Gate 4") binds this PR, in particular these bullets:
- "task_defect, first time (Boaz, Q7): one fix";
- "task_defect, second time, or a fix that does not pass the check";
- "The one fix after smoke is its own budget".

Also read sections 4 and 6, "Acceptance" and "Documents to update". This plan is s4-pr3, the second half of the
spec's PR 2 (B1 in the s4-pr2 plan).

**Facts this plan is built on:**
- The Rubrica code at 9203941, the head of s4-pr2 (GitHub PR 107), read on 2026-12-30.
- The s4-pr2 planning surveys kept outside the repository, mainly pr2-decisions.md and pr2-gates-code-facts.md.
- The s4-pr2 ledger, its deferred items and its acceptance notes.

File and line references are from 9203941. Check them against the code before editing.

## Global Constraints

- The exit-code contract for every changed or new subcommand: 0 clean; 1 findings, one per line on stdout,
  naming the right artifact, and a 1 never has empty stdout; 2 usage error or unreadable input. The
  unreadable-input paths are tested.
- `emit` stays deterministic: the same inputs give a byte-identical dataset.
- `src/rubrica/suite/verify_artifacts.py` and `src/rubrica/suite/rubrica_judge.py` stay standard-library only.
  Neither may import `rubrica`.
- `verify_artifacts.py` scores stay unchanged, byte for byte. Every key that `score_graph` returns today keeps
  its value. The breakdown is a new key, and only when asked for.
- Rubrica's own code never imports `yaml`. Only pack code and tests may.
- The harness is pinned: agent-eval-harness v1.69.0 at commit 1c04462. Its judge call is `fn(outputs=record)`
  and the result is read as `(value, rationale)`. That path does not change.
- Harbor output stays byte-identical: every tool-bound run gives the same Harbor bytes and the same smoke report
  `07-report.json` as before. The two template digests that `tests/unit/test_emit_packages.py` pins do not
  change.
- `test_docs_accuracy.py` fails until the documents match the code, so each task updates its own documents.
- User-facing docs (everything outside `docs/superpowers/`, shipped skill files included): no stage labels such
  as "S4", no citation of `docs/superpowers` or of a review, no bare `#N`, no hand-typed test counts, no heading
  that counts something that grows. No `#NN` in any `.py` under `src/` or `tests/`.
- Commit subjects use Conventional Commits, `type(scope): Subject`, with a capital letter after the colon (a code
  name keeps its own case, as in `feat(skills): rb-challenge asks ...`). The
  hook is conventional-pre-commit. Real examples: `feat(smoke): Replay each calibrated probe through the shipped
  judge`, `fix(refs): ...`, `docs(skills): ...`.
- Commits: `git commit -S -s` with the trailer `Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>`. Never
  `Co-Authored-By`, never `--no-verify`. If signing fails, stop and report it.
- pre-commit also runs detect-secrets and bandit. A sha256 that a test pins needs the `allowlist nextline` pragma
  that says it is a digest. A new `subprocess` or `except ...: continue` needs a `nosec` comment with its reason,
  as replay.py and the console's `_emitted` have.
- Tests run from the worktree root with
  `BROWSER=true PYTHONPATH=<worktree>/src:<worktree>/console .venv/bin/python -B -m pytest -q -p no:cacheprovider
  <files>`, from a bash script, with the `env -u` prefix for every `GIT_CONFIG_*` variable. Never `uv run`. The
  worktree has no `.venv` yet. The executor links one.
- The repo's git hooks do not run on this Mac. After each task's commits, run
  `.venv/bin/pre-commit run --from-ref BASE --to-ref HEAD` by hand, where BASE is the commit the task started
  from. Check each subject against the Conventional Commits rule above by hand too. Fix a failure in a new commit.

## Changes to the work plan

- **B1 (Boaz, 2026-12-27), carried from s4-pr2.** The spec's PR 2 was split in two. s4-pr2 made every
  task_defect a removal. This PR adds the one fix: an instantiate fix mode that keeps `seed.json`, a code check
  against a stored copy, its own budget, and a console loop. `07-rulings.json` keeps every ruling so "first
  time" can be counted.
- **B2 (Boaz, 2026-12-30): one fix kind.** The fix is the spec's: the seed byte for byte, the named assertions
  only, nothing added, the references free to change. A second kind that would have added earlier pipeline
  state to a case was drafted and withdrawn. The target starts each case from a fresh pipeline state, so a
  prior state written into the case would not be read. No pack input type changes in this PR.
- **B3 (Boaz, 2026-12-30): fix every task defect that can be fixed.** The acceptance task fixes five tasks and
  leaves four to Boaz (Task 15).
- **B4 (pending Boaz): a stored trial is held to every file of its case.** Task 1. It stands alone: the other
  tasks do not need it, and it can be dropped or moved to a later PR without changing them.

## Calls made in this plan

Each is "Call (Claude's proposal)" unless it says "Spec". Boaz checks the calls. The open questions file asks
about the ones that matter most.

- **F1. What a task_defect asks for.** Call (Claude's proposal).
  - `rulings.removes_its_task(entry)` is renamed `rulings.names_a_task_defect(entry)`. The test is the same: a
    task_defect on an assertion cause. It no longer means removal.
  - `rulings.task_defects(run) -> list[TaskDefect]` answers per task. A standing task_defect asks for:
    - `FIX` when the task has no `07-fixes/<sid>/`;
    - `CHECK` while its fix is open (started and not checked);
    - `REMOVE` when its fix failed, when the ruling was made after a passed fix (a second time), or when it was
      made with `--remove` (F2).
  - `rulings.task_defect_ids(run)` stays the one removal set: the `REMOVE` answers.
- **F2. `rubrica rule ... --ruling task_defect --remove`.** Call (Claude's proposal). Removal with no fix. Q7
  allows one fix but does not require one, and the four review tasks of the acceptance run have no fix within
  these rules. The rulings schema gains an optional `remove: true`, allowed on a task_defect only.
- **F3. One fix answers every standing task_defect of its task.** Call (Claude's proposal).
  - `fix-start` records each standing task_defect of the task as answered.
  - It refuses while an assertion cause of the task has no standing ruling. A task_defect ruled after the fix
    would count as a second time and remove the task.
  - It does not wait on `incomplete` or `validity:` causes, which cannot be task defects.
  - Ruling the other assertion causes first costs nothing. An assertions fix leaves the unnamed assertions and
    the stored outputs as they were, so those causes come back the same, and their rulings stand (F12).
- **F4. The budget and the copy live in the run, under `07-fixes/<sid>/`.**
  - `fix.json` is the record.
  - `before/` holds byte copies of `seed.json`, `task.json`, `reference_a.json`, `reference_b.json`,
    `rationale.md` and the challenge verdict.
  - The folder itself spends the budget. `fix-start` writes the folder under a temporary name and renames it, so
    `07-fixes/<sid>/` is always a whole record.
  - Not the console ledger, not `Ledger.reseeded`, not `decisions.md`: the run is what check-refs reads
    (pr2-gates-code-facts fact 5).
- **F5. Two code commands: `rubrica fix-start` and `rubrica fix-check`.** Call (Claude's proposal). The console
  and rb-orchestrate run them. `rule` stays the one human-only command. Neither writes a `decisions.md` line:
  the record is in `07-fixes/`.
- **F6. The fix notice.** Call (Claude's proposal). `RUBRICA_FIX=1`, for instantiate only, with one slice, and
  not combined with `RUBRICA_RESEED` or `RUBRICA_FINDINGS`. The script builds the notice with jq from
  `fix.json`. For each answered ruling it gives the cause id and the reason, and the cause's `07-trials.json`
  entry as it was at the start. That entry holds each trial's detail line, not the agent's files. The notice
  carries no output file, so the fix answers the ruling, not the runs.
- **F7. Nothing is moved aside in a fix.** Call (Claude's proposal; fact 4 is the clash).
  - rb-instantiate's `reads` gain its own `seed`, `artifact_task`, `reference_a`, `reference_b` and
    `rationale`, read only in a fix.
  - The fix dispatch's write scope drops `seed.json` and `expected.json`, and its settings deny Write and Edit
    on the seed.
- **F8. The check.** Spec: the seed byte for byte; in `task.json` only the named assertions may change or be
  removed, with their weights; nothing added; the references may change. Call (Claude's proposal) for the
  exact rules:
  1. `seed.json`'s bytes equal the copy's. JSON that parses the same with other bytes fails.
  2. `task.json`'s keys other than `required` and `forbidden` equal the copy's.
  3. No assertion id is added to either list. An id moved from one list to the other counts as added.
  4. Each assertion the rulings do not name is present, equal, in the same list and in the same order.
  5. Each named assertion changed or was removed. A named assertion left as it was fails: the fix did not
     answer the ruling.
  6. The findings that `validate` and check-refs give for the files under `04-instances/<sid>/` count as
     problems.
  - The named ids come from the answered cause ids, `assertion:<id>`.
- **F9. `fix-check` exits 0 for a pass and for a failure.** Call (Claude's proposal). Both are outcomes it
  records in `fix.json`, and check-refs then names the next step. An exit 1 would ask for a repair, and a fix
  does not get one. Exit 2 is kept for usage errors and unreadable input.
- **F10. After the check.** Call (Claude's proposal).
  - A failure puts the `before/` files back byte for byte, and removes any own file the copy lacks, so the
    removal notice finds the task accepted with a passing calibration, as s4-pr2's removal needs.
  - A pass removes `05-verdicts/<sid>.json`; its copy stays in `before/`. A fix that removes an assertion
    leaves the old verdict answering an assertion the task no longer has: measured, check-refs names
    `artifact_answers/1` for `r-south`. A weight change leaves no such trace. So emit cannot carry the task
    until challenge judges it again, and check-refs' "has no verdict" line names that step (fact 10).
  - `superseded/` is not used: it is the dispatcher's alone.
- **F11. After a passed fix.** Spec: challenge, calibrate and emit again, and smoke scores the stored runs with
  no new runs. Call (Claude's proposal): a fixed task gets no re-seed and no calibration repair. A re-seed or
  reject verdict, or a failing calibration, rejects it through the existing B9 and B9a paths with that path's
  reason. The fix was its one change.
- **F12. Which rulings stand after a fix.** Call (Claude's proposal). `rulings.standing(run, entries)` is
  `in_force` minus the entries a passed fix answered.
  - If a cause an answered ruling named is still found after the re-score, it needs a new ruling. Measured: a
    weight change keeps `assertion:r-south`.
  - Every other ruling stands, since its cause is unchanged.
  - A cause that is gone is history (P19).
- **F13. Removal.** Spec: through score and both seals with `rejected_reason` `task_defect`, then emit and smoke
  again. This is s4-pr2's path, unchanged.
- **F14. The rejection evidence rule.** Call (Claude's proposal). `refs._task_defect_findings` (P22) needs a
  standing task_defect (`names_a_task_defect` over `standing`). Removals made under s4-pr2, which have no fix
  record, stay clean. A task rejected after a passed fix with no new ruling is a finding.
- **F15. Refusals.** Call (Claude's proposal).
  - `rule` refuses while the task's fix is open, and after its fix failed (the task is to be removed).
  - Its out-of-date refusal also covers a dataset that `check_dataset` finds stale, as after a passed fix
    before emit.
  - `fix-start`'s refusals come from one function, `rulings.fix_refusal(run, sid)` (Task 4).
- **F16. The last artifact task.** Call (Claude's proposal).
  - A first task_defect no longer removes anything, so `rule` refuses only a ruling whose removal would empty
    the run: a task_defect after a fix, or one with `--remove`.
  - A failed fix of the last task gets a check-refs and console text saying its removal is not supported yet.
  - The limitations entry is renamed "The last artifact task cannot be removed".
  - The fuller I1 fix (ledger line 251 (1)) is not taken.
- **F17. rb-challenge and rb-score do not change.** Call (Claude's proposal). The re-challenge reads no ruling
  (fact 15 stays open, see "Not in this PR"), and the removal notice keeps its form. So neither skill is
  re-recorded.
- **F18. The console step.** Call (Claude's proposal). A follow-up step `fix-task-defects` ("Fix the tasks
  ruled task defects") comes before `task-defects`.
  - Its op runs `fix-start`, the instantiate dispatch with `fix=True`, `fix-check`, the challenge dispatch for
    the passed fixes, validate, `_calibrated_check_refs`, then emit, validate emit, smoke and check-refs.
  - A resumed open fix is dispatched again only if `fixes.untouched`. Otherwise it is checked as it stands.
- **F19 (pending Boaz). The case digests.** Call (Claude's proposal).
  - At import, `trial.json` gains an optional `case_sha256`: every file of the case in `06-dataset/index.json`
    except `annotations.yaml`.
  - `annotations.yaml` is left out because it holds the task and the seed for the judge, which the agent never
    sees. An assertions fix rewrites it: measured, it is the only case file that changes. If it were digested,
    every fix would need new runs.
  - A trial without the field, imported before this PR, is held to `input.yaml` only.

**Measured toy values** (2026-12-30, on 9203941, by running the toy pack once in a temporary folder):
- Before any fix, with `_three_trials`, scn-plan scores t1 1.0, t2 0.666667 and t3 0.0. Its mean is 0.555556.
  Its causes are `incomplete` and `assertion:r-south`.
- **Remove `r-south`:**
  - `calibrate --run` exits 0, with the notes `wrong_r-north 0.666667 -> 0.5` and `wrong_r-south 0.666667 ->
    none`;
  - after emit and `smoke --run`, t2 scores 1.0, the mean is 0.666667, and the one cause is `incomplete`;
  - check-refs names `05-verdicts/scn-plan.json#/artifact_answers/1` ("answer 1 is for assertion "r-south",
    which task.json does not have").
- **Set `r-south`'s weight to 0.5:** calibrate exits 0 (`wrong_r-south 0.666667 -> 0.8`). t2 scores 0.8, the
  mean is 0.6, and `assertion:r-south` stays.
- **What emit rewrites.** In both changes, the only `06-dataset/index.json` entry that changes is
  `cases/scn-plan/annotations.yaml`. The toy case's files are `input.yaml`, `brief.md`, `notes/area-guide.txt`
  and `annotations.yaml`.
- **A fourth trial** with a north, a south and an `east` build item, and `count: 3`, scores 0.0. Its causes are
  `validity:vocabulary`, `assertion:r-areas` and `assertion:f-elsewhere`.

The implementer confirms each value by running the toy pack once. A value that differs is a plan error to report
to the controller, not a test to bend.

## Review Focus

1. **A halted fix, resumed.**
   - An open fix whose instance matches `before/` is dispatched again.
   - One whose instance changed is checked as it stands.
   - `rule` refuses while a fix is open.
   - Tests: Task 10, `test_a_resumed_open_fix_that_is_untouched_is_dispatched_again` and
     `test_a_resumed_open_fix_that_was_touched_is_checked_as_it_stands`; Task 3,
     `test_rule_refuses_while_a_fix_is_open`.
2. **A cause that survives the fix.**
   - A weight change keeps `assertion:r-south`, and check-refs asks for a new ruling on it ("no ruling since its
     fix").
   - The `incomplete` agent_error stands.
   - A new task_defect on `r-south` removes the task.
   - Test in Task 9: `test_a_weight_fix_leaves_the_cause_to_rule_again`.
3. **s4-pr2-era runs.**
   - A removal finished under s4-pr2 (a task_defect with no `remove` and no fix record) reads clean: no
     `_task_defect_findings` line, no fix finding.
   - A task_defect ruled under s4-pr2 and not yet removed now asks for a fix.
   - Tests in Task 9: `test_an_s4_pr2_era_removal_reads_clean` and
     `test_an_s4_pr2_era_task_defect_now_asks_for_a_fix`.
4. **A fix that keeps the seed's meaning but not its bytes, or changes nothing.**
   - Each fails the check: a `seed.json` rewritten with equal JSON and other bytes; an instance left untouched.
   - After each, the instance is the copy again, byte for byte.
   - Tests in Task 5: `test_fix_check_fails_a_seed_with_equal_json_but_other_bytes` and
     `test_fix_check_fails_an_untouched_instance`.
5. **The trials stay current after an assertions fix** (pending Boaz with Task 1). Only `annotations.yaml`
   changes, and it is not digested. So smoke scores the stored trials, and none is stale. A change to `brief.md`
   makes them stale. Tests in Task 1: `test_an_assertions_change_leaves_the_trials_current` and
   `test_a_trial_whose_case_file_changed_is_stale`.

- In the test sketches below, `cli(...)`, `build_toy_trials_run`, `write_harness_run`, `render_toy_files`,
  `_three_trials`, `_reference_a`, `_item`, `edit_pack_copy` and the like stand for the repo's existing test
  helpers (tests/harness_run.py, tests/toy_artifact.py, tests/unit/test_trials.py). `write_fix` and `fix_task`
  are the new helpers in `tests/toy_fix.py` (Task 3). The assertions are what is fixed.

---

## File structure

- `src/rubrica/fixes.py` (new): the fix record, start, check, restore, `untouched`.
- `src/rubrica/schema/fix-0.1.json` (new); `src/rubrica/schema/rulings-0.1.json` (`remove`);
  `src/rubrica/schema/trial-0.1.json` (`case_sha256`).
- `src/rubrica/paths.py`: `fixes_dir`, `fix_dir`, `fix`, `fix_before`.
- `src/rubrica/rulings.py`: `names_a_task_defect`, `standing`, `TaskDefect`, `task_defects`, `fix_refusal`,
  `removal_empties_the_run`, `--remove`.
- `src/rubrica/refs.py`: `check_fixes`; rules 3 and 6 of `check_rulings`; `_task_defect_findings`;
  `_readable_targets`; `gate_4_findings`.
- `src/rubrica/validate.py`: the `fix` kind.
- `src/rubrica/cli.py`: `fix-start`, `fix-check`, `rule --remove`.
- `src/rubrica/harness_runs.py`, `src/rubrica/trials.py`: the case digests, the hook-stop text, the surrogate
  guard.
- `src/rubrica/brief.py`, `src/rubrica/summary.py`: fixes at gate 4.
- `scripts/dispatch-stage.sh`, `scripts/stage-write-scope.py`: `RUBRICA_FIX`.
- `src/rubrica/skills/rb-instantiate/SKILL.md`, `src/rubrica/skills/rb-orchestrate/SKILL.md`, and their
  `exercise.md` records.
- `console/rubrica_console/pipeline.py`, `jobs.py`, `dispatch.py`, `server.py`, `static/app.js`.
- `scripts/render-pipeline-diagram.py` and its committed render.
- `tests/toy_fix.py` (new); `tests/unit/test_fixes.py`, `tests/unit/test_refs_fixes.py`,
  `tests/unit/test_fix_path.py` (new).
- Docs: `docs/reference/cli.md`, `docs/reference/artifacts.md`, `docs/concepts/pipeline.md`,
  `docs/concepts/glossary.md`, `docs/design/limitations.md`, `docs/design/rationale.md`,
  `docs/guides/console.md`, `docs/guides/invoking-rubrica.md`.

---

### Task 1: A stored trial answers every file of its case (pending Boaz)

Run this task only once Boaz approves it (open question 2). Every later task works without it.

**Files:**
- Modify:
  - `src/rubrica/harness_runs.py` (the record :291-301; the hook-stop text :276; the JSON strings it copies);
  - `src/rubrica/schema/trial-0.1.json`;
  - `src/rubrica/trials.py` (`read_stored` :173).
- Test: `tests/unit/test_harness_runs.py`, `tests/unit/test_trials.py`, `tests/unit/test_refs_trials.py`.

**Interfaces:**
- Produces: `harness_runs.case_digests(run, sid) -> dict[str, str]`. It maps each file of the case in
  `06-dataset/index.json` (`cases/<sid>/<rel>`) except `annotations.yaml` to its sha256, keyed by `rel`.
- Produces: the import record gains `"case_sha256": case_digests(run, sid)`. Schema: an optional object whose
  keys are safe relative paths and whose values are sha256.
- Produces in `trials.read_stored`, after the `input.yaml` check, which keeps its text: when the record has
  `case_sha256`, the first differing `rel` in sorted order gives
  `Stored({}, "it answered an earlier case ({rel} changed); run the case again and import it")`. The text says
  "{rel} is new" for an added file and "{rel} is gone" for a removed one. A record without the field is held to
  `input.yaml` only. check-refs' `check_stored_trials` reads the same function, so it gives the same reason.
- Produces (ledger line 277): the hook-stop text becomes "trial {tid} of {sid} has no input.yaml: the harness did
  not run the case ({error}); if the target pack's files cause it, fix the pack with rubrica repack and rubrica
  emit --format aeh first; then run the case again and import it".
- Produces (ledger line 251 (3)): the harness strings copied into `trial.json` (`error`, `error_class`, the
  `_unlistable` entries) pass through `harness_runs._text(value) -> str`. It escapes a lone surrogate with
  `backslashreplace`, so the write cannot raise.

- [ ] **Step 1: Write the failing tests.**
  - `test_an_import_records_every_case_file_but_annotations`: the toy trial's `case_sha256` keys are
    `input.yaml`, `brief.md` and `notes/area-guide.txt`.
  - `test_a_trial_whose_case_file_changed_is_stale` (Review Focus 5):
    - a pack copy whose `render_input` writes one more line into `brief.md` (`edit_pack_copy`, then repack,
      calibrate and emit, as `_rule_a_pack_defect_and_repack` does);
    - `smoke --run` gives t1 of scn-plan null with "it answered an earlier case (brief.md changed); run the case
      again and import it";
    - check-refs gives the same reason.
  - `test_an_assertions_change_leaves_the_trials_current` (Review Focus 5): set `r-south`'s weight to 0.5,
    calibrate, emit, then `smoke --run`. No trial is null, and t2 scores 0.8.
  - `test_a_trial_without_case_digests_is_held_to_input_yaml_only`: remove the key from t1's `trial.json`, then
    make the `brief.md` change. t1 is scored, not stale.
  - `test_a_hook_stopped_trial_names_the_pack_fix`: the exact text above.
  - `test_a_lone_surrogate_in_the_harness_error_is_written_escaped`: the import exits 0, and `trial.json` holds
    the escape.
  - Schema: a `case_sha256` key `../x` is a schema finding.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_harness_runs.py tests/unit/test_trials.py
  tests/unit/test_refs_trials.py tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.**
  - `artifacts.md`: `trial.json`'s `case_sha256`.
  - `cli.md`, `rubrica smoke`: the stale texts and the hook-stop text.
  - `limitations.md`, a new entry, "A run made before a dataset change and imported after it": the harness keeps
    only `input.yaml` from the case, so an import can hold the run only to that file. The other files are
    digested as they are at import.
- [ ] **Step 6: Commit** `feat(smoke): Hold a stored trial to every file of its case`.

---

### Task 2: `rule --remove`, and a task_defect that asks for a fix

**Files:**
- Modify:
  - `src/rubrica/rulings.py` (`removes_its_task` :108, `task_defect_ids` :120, `_empties_the_run` :167,
    `record` :187);
  - `src/rubrica/schema/rulings-0.1.json`;
  - `src/rubrica/cli.py` (the rule parser :532);
  - `src/rubrica/refs.py` (`_ruling_findings` ~:9040; `check_rulings`' docstring :8913);
  - `scripts/dispatch-stage.sh` (the selection :807-869);
  - `console/rubrica_console/pipeline.py` (`task_defects_to_remove` :557, docstring only).
- Test:
  - `tests/unit/test_rulings.py`, `tests/unit/test_refs_rulings.py`, `tests/unit/test_refs_task_defect.py`;
  - `tests/unit/test_dispatch_harness.py`;
  - `console/tests/test_console_jobs.py` (:4023 and the s4-pr2 removal tests), `console/tests/test_console_pipeline.py`.

**Interfaces:**
- Produces: `rulings.names_a_task_defect(entry) -> bool`, the renamed `removes_its_task`. Every caller is renamed.
- Produces: `FIX = "fix"`, `CHECK = "check"`, `REMOVE = "remove"`, and
  `TaskDefect(scenario_id: str, action: str, rulings: tuple[tuple[int, dict], ...])`, frozen. `rulings` holds
  the standing task_defect entries of the task, each with its index in `07-rulings.json`.
- Produces: `rulings.task_defects(run) -> list[TaskDefect]`, sorted by scenario id. In this task, with no fix
  record yet, each standing task_defect gives `REMOVE` when an entry has `remove: true`, else `FIX`. Task 3 adds
  `CHECK` and the answers after a fix.
- Produces: `rulings.task_defect_ids(run)`: the `REMOVE` scenarios.
- Produces: `rule --remove`.
  - Allowed with `--ruling task_defect` only. Otherwise it is exit 2, with "rule's --remove applies to a
    task_defect ruling only", after the reason and cause checks.
  - The entry gains `"remove": true`. Schema: an optional boolean, `const: true`, in the task_defect branch
    only.
  - `decisions.md`: `- <stamp> ruled <sid> <cause> task_defect --remove: <reason>`. Output:
    `recorded: SID CAUSE task_defect --remove`.
- Produces: `rulings.removal_empties_the_run(run, entries) -> bool` (F16), the renamed `_empties_the_run`. It
  reads the removal set after the new entry, so a plain first task_defect never empties the run.
- Produces: the limitations title "The last artifact task cannot be removed". `rulings.removes_every_artifact_task`
  cites it.
- Produces: rule 6 splits by `task_defects`.
  - 6a `FIX`, at `/rulings/{i}`: "{sid} is ruled a task defect ({cause}); fix it once: run rubrica fix-start --run
    RUN --scenario {sid}, dispatch rb-instantiate for {sid} with RUBRICA_FIX=1, then run rubrica fix-check --run
    RUN --scenario {sid}".
  - 6d `REMOVE`, at `/rulings/{i}`: today's text. With `--remove` it reads "{sid} is ruled a task defect ({cause})
    to remove without a fix; remove it: dispatch rb-score with RUBRICA_REJECT={sid}, ...".
  - Task 3 adds 6b and 6c.
- Produces in dispatch-stage.sh: the removal notice selects `rulings.task_defect_ids`, and quotes that task's
  `TaskDefect.rulings`. A task_defect that asks for a fix gives the existing "would invent one" exit 2.

- [ ] **Step 1: Write the failing tests.**
  - test_rulings.py:
    - `test_a_first_task_defect_asks_for_a_fix`;
    - `test_a_task_defect_with_remove_asks_for_removal`;
    - `test_remove_on_another_ruling_is_exit_2`;
    - `test_rule_remove_writes_its_decisions_line`;
    - `test_a_first_task_defect_on_the_last_task_is_recorded` (no refusal now);
    - `test_a_remove_on_the_last_task_is_refused`, with the renamed entry title.
  - test_refs_rulings.py: `test_rule_6a_asks_for_the_fix` and `test_rule_6d_names_a_removal_without_a_fix`, each
    with the exact text and pointer.
  - test_dispatch_harness.py: `test_a_task_defect_that_asks_for_a_fix_gets_no_removal_notice` (exit 2, "would
    invent one").
  - The s4-pr2 removal tests that rule a plain task_defect and expect a removal now rule with `--remove`. This
    covers test_refs_task_defect.py's `test_the_removal_path_on_the_toy_run`, the dispatch notice tests, and
    the console's removal tests. Change no assertion of theirs except the ruling's flag and the new decisions
    line.
  - Measure the rename both ways: `grep -rn removes_its_task src console scripts tests` is empty after.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_rulings.py tests/unit/test_refs_rulings.py
  tests/unit/test_refs_task_defect.py tests/unit/test_dispatch_harness.py console/tests/test_console_jobs.py
  console/tests/test_console_pipeline.py tests/unit/test_schemas_planning.py tests/unit/test_docs_accuracy.py`.
  Expected: PASS.
- [ ] **Step 5: Docs.**
  - `cli.md`, `rubrica rule`: the `--remove` flag; the refusal table (the last-task row now reads "would remove
    every artifact task"); the paragraph "A task ruled a task defect is removed" now reads "gets one fix, or is
    removed with `--remove`".
  - `artifacts.md`: `remove` in the rulings entry.
  - `limitations.md`: the renamed entry.
- [ ] **Step 6: Commit** `feat(rule): A first task defect asks for a fix; rule --remove removes without one`.

---

### Task 3: The fix record

**Files:**
- Create: `src/rubrica/fixes.py`, `src/rubrica/schema/fix-0.1.json`, `tests/toy_fix.py`,
  `tests/unit/test_refs_fixes.py`.
- Modify:
  - `src/rubrica/paths.py` (beside `rulings` :662);
  - `src/rubrica/validate.py` (the kinds);
  - `src/rubrica/rulings.py`;
  - `src/rubrica/refs.py` (`_readable_targets` :138, `_task_defect_findings` :7759, `check_rulings` :8913,
    `gate_4_findings` :9108).
- Test: `tests/unit/test_rulings.py`, `tests/unit/test_refs_rulings.py`, `tests/unit/test_refs_task_defect.py`,
  `tests/unit/test_paths.py`.

**Interfaces:**
- Produces in `paths.RunPaths`: `fixes_dir` (`07-fixes`); `fix_dir(sid)`; `fix(sid)` (`07-fixes/<sid>/fix.json`);
  `fix_before(sid)` (`07-fixes/<sid>/before`).
- Produces: `fix-0.1.json`. Its fields:
  - `schema_version`, `scenario_id`, `started_at`, `pack_sha256`;
  - `answered`: a list of `{index, cause_id, reason, recorded_at, cause}`, where `cause` is the cause's
    `07-trials.json` entry;
  - `before`: the file name mapped to its sha256, for the five instance files and `verdict.json`;
  - `check`: null, or `{ok, checked_at, problems, changed, removed, after}`.
- Produces in `fixes.py`:
  - `BEFORE_FILES = ("seed.json", "task.json", "reference_a.json", "reference_b.json", "rationale.md")`;
  - `fixed_ids(run) -> list[str]`: the scenario folders under `07-fixes/`;
  - `load(run, sid) -> dict | None`: None when there is no folder. It raises `FixUnreadable(why)` when the
    record cannot be read or fails its schema;
  - `state(record) -> str`: `open`, `passed` or `failed`;
  - `named_ids(record) -> list[str]`: the assertion ids of the answered causes.
  - `fixes.py` imports nothing from `rulings` or `refs`. `rulings` imports `fixes`.
- Produces in `rulings.py`:
  - `standing(run, entries) -> dict[tuple[str, str], dict]` (F12);
  - `task_defects` gains `CHECK` (an open record) and the F1 answers after a record. It raises `UsageError` on
    `FixUnreadable`, as `load` does on a rulings file that is not one.
- Produces in refs.py:
  - **`check_fixes(run) -> list[Finding]`**, at `fix.json` unless it says otherwise:
    - "07-fixes/{sid} is not a fix record: {why}";
    - "it names {other}, not {sid}";
    - "answer {k} is 07-rulings.json entry {i}, which is not the task_defect on {cause} recorded at {stamp}";
    - "before/{name} is not the copy fix-start made (its sha256 changed)";
    - for a passed fix, "04-instances/{sid}/{name} changed since its fix was checked; a task gets one fix", at
      the instance file;
    - for a failed fix, "04-instances/{sid}/{name} is not the copy before the fix; run rubrica fix-check --run
      RUN --scenario {sid} to put it back", at the instance file. `fix-check` restores again on a failed
      record (Task 5).
    - A leftover temporary folder `07-fixes/.{sid}.tmp` is no finding: `fix-start` clears it.
  - Rule 3 reads `standing`. A cause whose ruling a passed fix answered: "the cause {cause} of {sid} has no ruling
    since its fix (the fix answered task_defect: {reason}); rule it with rubrica rule ...".
  - 6b `CHECK`, at `fix.json`: "the fix of {sid} is open; dispatch rb-instantiate for {sid} with RUBRICA_FIX=1
    if it has not run, then run rubrica fix-check --run RUN --scenario {sid}".
  - 6c `REMOVE` after a failed check, at `fix.json`: "the fix of {sid} failed its check ({first problem}); remove
    it: dispatch rb-score with RUBRICA_REJECT={sid}, then propose-seal and score-seal, then rubrica emit
    --format aeh and rubrica smoke". When the removal would empty the run, the "remove it: ..." part becomes the
    F16 text: "removing the last artifact task is not supported yet; see "The last artifact task cannot be
    removed" in docs/design/limitations.md".
  - 6d after a passed fix: "{sid} is ruled a task defect ({cause}) after its fix; remove it: ...".
  - A task whose record raises `FixUnreadable` gets `check_fixes`' line and no rule-6 line.
  - `_task_defect_findings` reads `names_a_task_defect` over `standing` (F14).
  - `07-fixes/` joins `_readable_targets`. `gate_4_findings` adds `check_fixes`.
- Produces in rulings.record (F15), refusals at exit 2, nothing written:
  - "the fix of SID is open (07-fixes/SID/fix.json has no check); run rubrica fix-check --run RUN --scenario SID
    first";
  - "the fix of SID failed its check; SID is to be removed: finish the task-defects step, or dispatch rb-score
    with RUBRICA_REJECT=SID";
  - the out-of-date refusal fires on `check_dataset`'s findings too. If it already does, the test pins it.
- Produces in `tests/toy_fix.py`:
  - `write_fix(run, sid, *, answered, check=None) -> Path`: a valid record and its `before/`, as `fix-start`
    writes them, so this task's tests need no command;
  - `fix_task(run, sid, edit)`: applies `edit` to scn-plan's `task.json`, as a model would.

- [ ] **Step 1: Write the failing tests.**
  - test_refs_fixes.py, each with its exact text and pointer:
    - `test_a_fix_record_that_is_not_one_is_a_finding`;
    - `test_a_record_that_names_another_scenario_is_a_finding`;
    - `test_an_answer_that_is_not_its_ruling_is_a_finding`;
    - `test_a_changed_copy_is_a_finding`;
    - `test_an_instance_changed_after_a_passed_fix_is_a_finding`;
    - `test_an_instance_not_restored_after_a_failed_fix_is_a_finding`;
    - `test_an_unreadable_fixes_folder_is_exit_2` (chmod 000).
  - test_refs_rulings.py:
    - `test_rule_6b_names_an_open_fix`;
    - `test_rule_6c_names_a_failed_fix`;
    - `test_rule_6c_on_the_last_task_says_removal_is_not_supported`;
    - `test_rule_6d_names_a_task_defect_after_a_fix`;
    - `test_rule_3_asks_again_for_a_cause_a_passed_fix_answered`;
    - `test_a_cause_gone_after_a_fix_is_history`.
  - test_rulings.py:
    - `test_standing_drops_the_entries_a_passed_fix_answered`;
    - `test_standing_keeps_the_entries_of_an_open_or_failed_fix`;
    - `test_rule_refuses_while_a_fix_is_open` (Review Focus 1);
    - `test_rule_refuses_after_a_failed_fix`;
    - `test_rule_refuses_after_a_passed_fix_until_emit_and_smoke_ran`;
    - `test_task_defects_raises_on_an_unreadable_fix_record`.
  - test_refs_task_defect.py: `test_a_rejection_after_a_passed_fix_with_no_new_ruling_is_a_finding`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_refs_fixes.py tests/unit/test_refs_rulings.py
  tests/unit/test_rulings.py tests/unit/test_refs_task_defect.py tests/unit/test_paths.py
  tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.**
  - `artifacts.md`: a `07-fixes/` section (the record, `before/`, who writes it, who reads it).
  - `cli.md`, `check-refs`: the gate-4 rule texts.
  - `glossary.md`: "fix (gate 4)".
- [ ] **Step 6: Commit** `feat(refs): Record a task's one fix and hold gate 4 to it`.

---

### Task 4: `rubrica fix-start`

**Files:**
- Modify: `src/rubrica/cli.py` (`SUBCOMMANDS` :120, a parser and a handler); `src/rubrica/fixes.py`;
  `src/rubrica/rulings.py`.
- Test: `tests/unit/test_fixes.py` (new).

**Interfaces:**
- Produces: `rubrica fix-start --run RUN --scenario SID`.
  - Exit 0 prints `started: SID answers CAUSES` (the cause ids, comma separated).
  - Each refusal is exit 2 with one stderr line, and nothing is written.
  - No exit 1.
- Produces: `rulings.fix_refusal(run, sid) -> str | None`. It returns the first refusal, in this order:
  1. the out-of-date and earlier-pack refusals, as `rule` words them;
  2. "SID is not a case in 07-trials.json", not active, or not artifact-bound;
  3. a removal in progress (`_rejected_by_latest_score`), as `rule` words it;
  4. "SID has had its one fix (07-fixes/SID/); a task defect after it removes the task";
  5. "SID has no task_defect ruling to fix";
  6. "SID is ruled a task defect to remove (--remove); it gets no fix";
  7. "SID's cause CAUSE has no ruling; rule every assertion cause of SID before its fix, since a task_defect
     ruled after the fix removes the task". This names the first unruled assertion cause in the report's
     order (F3);
  8. "SID CAUSE is ruled a pack defect; fix the pack first, with rubrica repack", for a standing pack_defect
     whose pack is the current one;
  9. "SID's instance is not accepted with a passing calibration ({state}); a fix starts from the task smoke
     scored".
- Produces: `fixes.start(run, sid, answered: list[tuple[int, dict]]) -> Path`.
  - It clears a leftover `07-fixes/.{sid}.tmp`, then writes `before/` (byte copies) and `fix.json` there.
  - It renames the folder to `07-fixes/{sid}` last. `answered[].cause` is copied from `07-trials.json`.
- Unreadable `07-rulings.json`, `07-trials.json`, `07-fixes/` or instance files are exit 2.

- [ ] **Step 1: Write the failing tests** (the toy run with `_three_trials`, `smoke --runs`, then rules):
  - `test_fix_start_records_the_rulings_and_the_copy`. The rules are `incomplete agent_error` (entry 0), then
    `assertion:r-south task_defect` (entry 1). It exits 0 with `started: scn-plan answers assertion:r-south`.
    `fix.json` is valid with `answered[0].index == 1`, and `answered[0].cause` equals the report's cause
    entry. Each `before/` file is byte-identical to the instance's, and `check` is null.
  - `test_fix_start_refuses_a_second_fix`;
  - `test_fix_start_refuses_while_an_assertion_cause_has_no_ruling`: with a fourth trial (the measured one), only
    `r-south` ruled; the refusal names `assertion:r-areas` (confirm once);
  - `test_fix_start_does_not_wait_on_an_unruled_validity_cause`;
  - `test_fix_start_refuses_a_task_ruled_with_remove`;
  - `test_fix_start_refuses_with_no_task_defect`;
  - `test_fix_start_refuses_a_stale_report` and `test_fix_start_refuses_after_a_repack`;
  - `test_fix_start_refuses_a_removal_in_progress`;
  - `test_fix_start_refuses_a_standing_pack_defect`;
  - `test_fix_start_writes_nothing_on_a_refusal`;
  - `test_fix_start_clears_a_leftover_temporary_folder`;
  - `test_fix_start_unreadable_inputs_are_exit_2`: chmod 000 on `07-rulings.json`, on `task.json`, and on
    `07-fixes/`.
  - After a start, check-refs gives rule 6b (Task 3's text).
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_fixes.py tests/unit/test_refs_rulings.py tests/unit/test_cli.py
  tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.** `cli.md`: a `### rubrica fix-start` section, with the refusal table and an example.
  `pipeline.md`: the fix in the gate-4 text.
- [ ] **Step 6: Commit** `feat(fix): Start a task's one fix with rubrica fix-start`.

---

### Task 5: `rubrica fix-check`

**Files:**
- Modify: `src/rubrica/cli.py`; `src/rubrica/fixes.py`.
- Test: `tests/unit/test_fixes.py`.

**Interfaces:**
- Produces: `rubrica fix-check --run RUN --scenario SID`.
  - Exit 0 prints `passed: SID changed IDS removed IDS` (`none` for an empty list) or `failed: SID: PROBLEM`
    (the first problem). Every problem is in `fix.json`.
  - Exit 2: "SID has no open fix; run rubrica fix-start first"; "the fix of SID was checked at STAMP (passed);
    it is checked once"; unreadable input.
  - On a failed record whose instance is not the copy, it restores again and prints `restored: SID`.
- Produces: `fixes.check_problems(run, sid, record) -> tuple[list[str], list[str], list[str]]`, giving the
  problems, the changed ids and the removed ids. These are the F8 rules 1-5, with these texts:
  - "seed.json changed; a fix keeps the seed byte for byte";
  - "task.json's {key} changed; a fix changes only the named assertions";
  - "task.json adds assertion {id}; a fix adds nothing";
  - "assertion {id} changed, but no answered ruling names it";
  - "assertion {id} is named by the fix's rulings but did not change";
  - "task.json is not JSON: {why}".
- Produces: `fixes.check(run, sid, *, instance_findings: list[str]) -> dict`. The command gathers
  `instance_findings`: validate's and `refs.check_all`'s findings whose path is under `04-instances/<sid>/`, so
  `fixes` imports no `refs` (F8 rule 6).
  - On a failure it restores first, then writes the record.
  - On a pass it writes the record, then removes `05-verdicts/<sid>.json` (F10).
- Produces: `fixes.untouched(run, sid) -> bool`. It is true when each own file is byte-identical to `before/` and
  no own file exists that `before/` lacks.

- [ ] **Step 1: Write the failing tests** (after Task 4's start; `fix_task` stands in for the model):
  - `test_fix_check_passes_a_fix_that_removes_the_named_assertion`. It removes `r-south` and prints
    `passed: scn-plan changed none removed r-south`. The verdict is gone, and `before/verdict.json` stays.
  - `test_fix_check_passes_a_weight_change` (`changed r-south removed none`);
  - `test_fix_check_lets_the_references_and_rationale_change`;
  - `test_fix_check_fails_a_seed_with_equal_json_but_other_bytes` (Review Focus 4), after which the instance is
    the copy byte for byte;
  - `test_fix_check_fails_an_untouched_instance` (Review Focus 4);
  - `test_fix_check_fails_an_added_assertion`;
  - `test_fix_check_fails_an_assertion_moved_to_forbidden`;
  - `test_fix_check_fails_a_change_to_an_unnamed_assertion`;
  - `test_fix_check_fails_a_reordered_list`;
  - `test_fix_check_fails_a_changed_contract_or_vocabulary`;
  - `test_fix_check_fails_a_task_that_does_not_validate`;
  - `test_a_failed_fix_removes_an_own_file_the_copy_lacks`;
  - `test_fix_check_refuses_a_second_check`;
  - `test_fix_check_refuses_with_no_open_fix`;
  - `test_fix_check_restores_a_failed_fix_again`;
  - `test_fix_check_unreadable_inputs_are_exit_2`;
  - `test_untouched_is_true_until_an_own_file_changes`.
  - After a pass, check-refs has no rule-6 line for scn-plan and gives the "has no verdict" line. After a
    failure, it gives 6c.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_fixes.py tests/unit/test_refs_fixes.py tests/unit/test_cli.py
  tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.** `cli.md`: a `### rubrica fix-check` section, with the rules, the outcomes, the restore and
  the verdict removal. `limitations.md`, a new entry, "A fix is held to its shape, not its intent": the check
  proves which assertions changed, not that the change is right. Challenge and calibrate judge that, and a
  second task defect removes the task.
- [ ] **Step 6: Commit** `feat(fix): Check a task's one fix against the copy with rubrica fix-check`.

---

### Task 6: Gate 4's brief and the summary

**Files:**
- Modify: `src/rubrica/brief.py` (`_gate_4` :2280, the constants :319-349, `_ruling_lines` ~:2377);
  `src/rubrica/summary.py` (`trials` :1833).
- Test: `tests/unit/test_brief.py`, `tests/unit/test_summary.py`.

**Interfaces:**
- Produces in gate 4's brief:
  - a "Fixes" part, one line per record: "SID: open since STAMP; answers CAUSES", "SID: passed at STAMP; changed
    IDS, removed IDS" or "SID: failed at STAMP: PROBLEM; to be removed". With no record, the part is left out.
  - A spent ruling's line reads "CAUSE: no ruling since its fix (the fix answered task_defect: REASON)".
  - The rule usage line gains `[--remove]`.
  - The gate-4 text names the fix: "A task ruled a task defect gets one fix, ... a second task defect, or a fix
    that fails its check, removes it".
- Produces in the summary: the unruled count reads `standing`, and a task row shows "fixed" or "fix failed".

- [ ] **Step 1: Write the failing tests:**
  - `test_gate_4_lists_each_fix_and_its_state`;
  - `test_a_ruling_spent_by_a_fix_shows_no_ruling_since_its_fix`;
  - `test_the_rule_usage_line_names_remove`;
  - `test_a_run_with_no_fix_has_no_fixes_part`;
  - `test_the_unruled_count_reads_the_standing_rulings`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_brief.py tests/unit/test_summary.py
  tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(brief): Show each fix at gate 4`.

---

### Task 7: The fix dispatch, `RUBRICA_FIX`

**Files:**
- Modify:
  - `scripts/dispatch-stage.sh` (the env docs :25-60, a FIX block beside RESEED :676-699, the prompt :957-1004,
    the move-aside :1022-1100, the write scope :604-625);
  - `scripts/stage-write-scope.py`;
  - `console/rubrica_console/dispatch.py` (`env_for` :172, `CLEARED_SETTINGS`).
- Test: `tests/unit/test_dispatch_harness.py`, `tests/unit/test_stage_write_scope.py`,
  `console/tests/test_console_dispatch.py`.

**Interfaces:**
- Produces in dispatch-stage.sh:
  - `RUBRICA_FIX=1` is for `instantiate` only, with a slice. Each of these is exit 2 with one stderr line: another
    stage; no slice; set together with `RUBRICA_RESEED` or `RUBRICA_FINDINGS`; no open fix ("SID has no open
    fix; run rubrica fix-start first"); a `fix.json` jq cannot read.
  - `FIX_BLOCK`, with the heading "This is the one fix of {sid}'s task, after gate 4. Keep seed.json byte for
    byte and do not write it. Change or remove only the assertions these rulings name, with their weights. Add
    nothing. The references and rationale.md may change. The rulings it answers, and each cause's evidence
    from 07-trials.json when the fix started, quoted verbatim from {path}:". Then comes the `answered` array.
  - In a fix, no file is moved aside.
- Produces: `stage-write-scope.py <run-dir> instantiate <sid> --fix` drops `seed.json` and `expected.json`. In a
  fix, the settings deny Write and Edit on `04-instances/<sid>/seed.json`.
- Produces: `dispatch.env_for(..., fix: bool = False)` sets `RUBRICA_FIX=1`. `RUBRICA_FIX` is in
  `CLEARED_SETTINGS`, so it never leaks into another dispatch.

- [ ] **Step 1: Write the failing tests** (print-settings mode, nothing dispatched):
  - `test_a_fix_notice_quotes_the_answered_rulings_and_their_evidence`;
  - `test_a_fix_dispatch_moves_nothing_aside`;
  - `test_a_fix_dispatch_cannot_write_the_seed`: the settings allow no Write for `seed.json` and deny it;
  - `test_a_fix_with_no_open_fix_is_exit_2`;
  - `test_a_fix_with_reseed_or_findings_is_exit_2`;
  - `test_a_fix_without_a_slice_is_exit_2`;
  - `test_a_fix_for_another_stage_is_exit_2`;
  - test_stage_write_scope.py: `test_the_fix_scope_drops_the_seed_and_expected`;
  - test_console_dispatch.py: `test_env_for_a_fix_sets_rubrica_fix` and `test_rubrica_fix_is_cleared`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_dispatch_harness.py tests/unit/test_stage_write_scope.py
  console/tests/test_console_dispatch.py tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.** `invoking-rubrica.md`: a `RUBRICA_FIX` row and its paragraph beside `RUBRICA_RESEED`.
- [ ] **Step 6: Commit** `feat(dispatch): Dispatch a task's one fix with RUBRICA_FIX`.

---

### Task 8: rb-instantiate's fix mode

**Files:**
- Modify: `src/rubrica/skills/rb-instantiate/SKILL.md`:
  - the contract;
  - the notices :105-138;
  - a new section beside the re-seeding section :624-693 and the calibration-repair section :695-751;
  - Invariants :753;
  - Refusal conditions :840.
- Test: `tests/unit/test_skills_instantiate.py` (:64 pins the reads).

**Interfaces:**
- Produces: the contract's `reads` gain `seed`, `artifact_task`, `reference_a`, `reference_b` and `rationale`.
  The text says they are read only in a fix. Everywhere else they are moved aside before a re-dispatch, as
  today.
- Produces: a section "The one fix after gate 4". With the fix notice, rb-instantiate:
  - reads the instance as it is;
  - does not write `seed.json`;
  - changes or removes each named assertion, with its weight, and touches no other assertion and no other key
    of `task.json`;
  - adds nothing;
  - may change `reference_a`, `reference_b` and `rationale.md` to fit;
  - records in `rationale.md` what changed, by assertion id and cause id;
  - reads no file under `07-trials/`;
  - gets this one fix and no second.
- Produces: the notices list names the fix notice. "Your earlier instance is not on disk" gains "except in a
  fix". An invariant: in a fix, `seed.json` is not written. Two refusals: a fix notice that names no assertion,
  and a fix notice together with a re-seed notice.

- [ ] **Step 1: Write the failing tests.** Use `skills.section_body`, and measure each predicate both ways
  under `RUBRICA_SKILLS_DIR`: it fails on today's SKILL.md and passes on the new one.
  - `test_the_fix_section_keeps_the_seed_byte_for_byte`;
  - `test_the_fix_section_changes_only_the_named_assertions`;
  - `test_the_fix_section_adds_nothing`;
  - `test_the_fix_section_reads_no_trial`;
  - `test_the_notices_list_names_the_fix`;
  - `test_the_refusals_name_a_fix_with_a_reseed`;
  - the reads pin at :64 gains the five names.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Edit SKILL.md.** Run `rubrica check-skills`. It exits 0.
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_skills_instantiate.py tests/unit/test_skills_contracts.py
  tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.** `pipeline.md`: instantiate's reads, if it lists them.
- [ ] **Step 6: Commit** `feat(skills): rb-instantiate makes a task's one fix and keeps the seed`. The record
  is re-made in Task 14.

---

### Task 9: The fix path end to end, on the toy run

**Files:**
- Create: `tests/unit/test_fix_path.py`.
- Test only. A step that fails is a bug in Tasks 2-7, fixed there, in a `fix(...)` commit.

**Interfaces:**
- Consumes: Tasks 2-7. `fix_task` stands in for rb-instantiate. A challenge verdict for the new task, written as
  `toy_artifact_verdict` writes one, stands in for rb-challenge. No model is called.

- [ ] **Step 1: Write the tests:**
  - `test_the_fix_path_on_the_toy_run`:
    - with `_three_trials` and `smoke --runs`, rule `incomplete agent_error` and `assertion:r-south task_defect`;
      check-refs gives 6a;
    - `fix-start`, then `fix_task` removes `r-south`, then `fix-check` passes, and check-refs gives the
      "has no verdict" line;
    - write the verdict (answers for `r-north`, `r-areas` and `f-elsewhere`), then validate, then
      `calibrate --run` (exit 0, the measured notes), then `emit --format aeh`, then `smoke --run` with no
      `--runs`;
    - t2 scores 1.0 and the mean is 0.666667; the one cause is `incomplete`, and its agent_error stands;
    - check-refs has no gate-4 line.
  - `test_a_weight_fix_leaves_the_cause_to_rule_again` (Review Focus 2):
    - the same path with `r-south`'s weight set to 0.5: t2 scores 0.8, and rule 3 asks for a new ruling on
      `assertion:r-south` with the "no ruling since its fix" text;
    - ruling it agent_error leaves check-refs clean;
    - ruling it task_defect instead gives 6d.
  - `test_a_failed_fix_goes_the_removal_path`:
    - rewrite `seed.json`'s bytes, then `fix-check`, which fails and restores;
    - check-refs gives 6c;
    - then follow s4-pr2's removal steps: the rejection and the `task_defect` hole written into the score part,
      both seals, emit and smoke. check-refs has no gate-4 line, and scn-quiet stays.
  - `test_a_removal_with_remove_on_the_toy_run`: the same removal, after `rule --remove`, with no
    `07-fixes/`.
  - `test_an_s4_pr2_era_removal_reads_clean` (Review Focus 3): a ruling with no `remove` key and a finished
    removal. check-refs has no `_task_defect_findings` line and no fix line, and the brief has no Fixes part.
  - `test_an_s4_pr2_era_task_defect_now_asks_for_a_fix` (Review Focus 3): such a ruling on an active task gives
    6a.
- [ ] **Step 2: Run** `... pytest -q tests/unit/test_fix_path.py`. Expected: PASS. Fix any failing code in its
  own task's module.
- [ ] **Step 3: Commit** `test(fix): The one fix end to end on the toy run`.

---

### Task 10: The console's fix step

**Files:**
- Modify: `console/rubrica_console/pipeline.py` (`_gate_4_steps` :1174, beside `task_defects_to_remove` :557);
  `console/rubrica_console/jobs.py` (`_FOLLOWUP_OPS` :317, beside `_REMOVE_TASK_DEFECTS` :320 and
  `_remove_task_defects` :1935, `_dispatch_members` :2208).
- Test: `console/tests/test_console_pipeline.py`, `console/tests/test_console_jobs.py`.

**Interfaces:**
- Produces: `pipeline.task_defects_to_fix(run) -> list[str]`: the active scenarios whose `TaskDefect.action` is
  `FIX` or `CHECK`, sorted.
- Produces: `pipeline.fixes_unfinished(run) -> list[str]`: the scenarios with a passed fix whose task has no
  verdict, or whose case or trials are not current (`check_dataset`, `check_trials`), sorted.
- Produces: a step `Step("fix-task-defects", "Fix the tasks ruled task defects", FOLLOWUP, phase="Suite", ...)`
  before `task-defects`.
  - Its members are `task_defects_to_fix`. It is done when that list and `fixes_unfinished` are both empty.
  - Its note is "N task(s) ruled a task defect, to fix once". A record that cannot be read holds it with a
    reason (`FIXES_UNREAD`).
  - Its recipe is `[{"op": "fix-task-defects", "round": latest_round}]`.
- Produces: `jobs._fix_task_defects(job, run, round_n)`:
  1. `fix-start` for each `FIX` member;
  2. for each open fix, the instantiate dispatch with `fix=True`, unless the instance has changed since the
     start (`fixes.untouched` is false); `_dispatch_members` gains a `fix` keyword;
  3. `fix-check` for each;
  4. the challenge dispatch for the passed fixes;
  5. validate, then `_calibrated_check_refs`;
  6. if a fixed task is not accepted, or fails calibration, it stops with the note "SID's fixed task was not
     accepted (VERDICT); the next step rejects it". The followup and calibrate steps reject it (F11, Task 11);
  7. `emit --format aeh`, `validate --stage emit`, `smoke --run`, check-refs.
  - A failed check needs nothing more here: the task joins `task_defects_to_remove`.
  - It never touches `Ledger.reseeded`.

- [ ] **Step 1: Write the failing tests** (the fake dispatcher of the s4-pr2 console tests; its instantiate
  removes `r-south`, and its challenge writes the verdict):
  - `test_the_fix_step_is_ready_when_a_task_defect_asks_for_a_fix`;
  - `test_the_fix_step_comes_before_the_removal_step`;
  - `test_the_fix_op_runs_its_commands_in_order` (the recorded calls);
  - `test_a_resumed_open_fix_that_is_untouched_is_dispatched_again` (Review Focus 1);
  - `test_a_resumed_open_fix_that_was_touched_is_checked_as_it_stands` (Review Focus 1);
  - `test_the_fix_op_does_not_spend_the_shared_redispatch`;
  - `test_a_failed_fix_leaves_the_task_to_the_removal_step`;
  - `test_the_fix_step_is_held_when_a_fix_record_cannot_be_read`;
  - `test_the_fix_step_is_done_only_after_smoke_ran_again`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q console/tests/test_console_pipeline.py console/tests/test_console_jobs.py`.
  Expected: PASS. Stop every console server a test leaves.
- [ ] **Step 5: Docs.** `console.md`: the fix step, before the removal step.
- [ ] **Step 6: Commit** `feat(console): Fix each task ruled a task defect once`.

---

### Task 11: The console after a fix

**Files:**
- Modify:
  - `console/rubrica_console/pipeline.py` (`_late_steps` :1052, its re-seed or reject choice :1063-1071;
    `_calibrate_steps` ~:1253-1267);
  - `console/rubrica_console/jobs.py` (`accept` ~:2662, its text :2670; `rule` :2774; `_remove_task_defects`
    :1935);
  - `console/rubrica_console/server.py` (the rule route);
  - `console/rubrica_console/static/app.js` (the rule form ~:1207-1226).
- Test: `console/tests/test_console_pipeline.py`, `console/tests/test_console_jobs.py`,
  `console/tests/test_console_server.py`.

**Interfaces:**
- Produces (F11):
  - in `_late_steps`, a scenario with a passed fix and a re-seed verdict goes to reject, whatever
    `ledger.reseeded` says;
  - in `_calibrate_steps`, a scenario with a passed fix that fails calibration goes to reject, never to
    recalibrate.
- Produces (F16): when `rulings.removal_empties_the_run` holds, the task-defects step shows the "not supported
  yet" text, and its op refuses.
- Produces (ledger line 251 (6)): the gate-4 accept refusal names both ways gate 4 passes: Approve, or a decide
  line `human gate 4: ...`.
- Produces: the rule form gains a "Remove without a fix" box, shown for `task_defect` only. `jobs.rule(...,
  remove: bool = False)` passes `--remove`, and the server refuses `remove` on another ruling.

- [ ] **Step 1: Write the failing tests:**
  - `test_a_fixed_task_with_a_reseed_verdict_is_rejected_not_reseeded`;
  - `test_a_fixed_task_that_fails_calibration_is_rejected_not_repaired`;
  - `test_an_unfixed_task_still_gets_its_reseed` (no change for the others);
  - `test_the_removal_step_refuses_to_empty_the_run`;
  - `test_the_gate_4_accept_refusal_names_both_ways`;
  - `test_the_rule_form_sends_remove_for_a_task_defect_only`;
  - `test_rule_with_remove_on_another_ruling_is_refused`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q console/tests/test_console_pipeline.py console/tests/test_console_jobs.py
  console/tests/test_console_server.py`. Expected: PASS.
- [ ] **Step 5: Docs.** `console.md`: no re-seed after a fix, the box, the accept text.
- [ ] **Step 6: Commit** `feat(console): A fixed task gets no second change`.

---

### Task 12: rb-orchestrate learns the fix

**Files:**
- Modify: `src/rubrica/skills/rb-orchestrate/SKILL.md`:
  - `invokes`;
  - B9 :911 and B9a :985;
  - B12 :1185-1276, with its step 1 and the gate-4 note reason at :1272-1274;
  - the branch table :1278-1316.
- Test: `tests/unit/test_skills_orchestrate.py`.

**Interfaces:**
- Produces: `invokes` gains `rubrica fix-start` and `rubrica fix-check`. `rubrica rule` stays out.
- Produces: a B12a, "The one fix". For each task check-refs names with 6a, rb-orchestrate:
  1. runs `fix-start`;
  2. dispatches instantiate with `RUBRICA_FIX=1` for the task;
  3. runs `fix-check`;
  4. on a pass: dispatches challenge for the task, then validate, `calibrate --run`, check-refs, `emit --format
     aeh`, `validate --stage emit`, `smoke --run` with no new runs, check-refs, and presents gate 4 again;
  5. on a failure: B12's removal.
  - A resumed open fix (6b) is dispatched again only when its instance matches `before/`. Otherwise it goes
    straight to `fix-check`.
  - The fix does not count toward the shared re-dispatch.
- Produces in B9 and B9a: a task with a passed fix gets no re-seed and no calibration repair. It is rejected with
  that path's reason.
- Produces (M10, ledger line 248 (2) and 251 (5)): B12 step 1 asks for "the rulings that remove it", the ones the
  script quotes. The reason given for "no note of yours starts with gate 4" is rewritten to be true after I4.
- Produces: branch-table rows for 6a, 6b, 6c and 6d.

- [ ] **Step 1: Write the failing tests.** Use `skills.section_body`, and measure both ways:
  - `test_b12a_runs_fix_start_the_dispatch_and_fix_check_in_order`;
  - `test_a_resumed_fix_is_dispatched_again_only_when_untouched`;
  - `test_b9_gives_a_fixed_task_no_reseed`;
  - `test_b9a_gives_a_fixed_task_no_repair`;
  - `test_b12_step_1_names_the_rulings_that_remove_it`;
  - `test_the_branch_table_has_the_fix_rows`;
  - `test_it_still_never_runs_rubrica_rule`;
  - the invokes pin gains the two commands.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Edit SKILL.md.** Run `rubrica check-skills`. It exits 0.
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_skills_orchestrate.py tests/unit/test_skills_contracts.py
  tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: CLAUDE.md, only with Boaz's word** (open question 9). The line "The orchestrator may append
  exactly two things to a re-dispatch" would name a third: a fix's rulings and their evidence, quoted
  verbatim. The script builds that notice, not the orchestrator, so the line may stand as it is. Without his
  word, leave CLAUDE.md alone and record the question in the PR text.
- [ ] **Step 6: Commit** `feat(skills): rb-orchestrate runs a task's one fix at gate 4`.

---

### Task 13: The pipeline diagram and the remaining docs

**Files:**
- Modify:
  - `scripts/render-pipeline-diagram.py` (the gate-4 band note :390-397; the human-gates text :1217-1219), and
    its committed render, generated, never hand-edited;
  - `docs/design/rationale.md` (:313-347);
  - `docs/design/limitations.md` (:2967, :4699-4740, :4821-4828);
  - `docs/concepts/pipeline.md` (:158);
  - `docs/concepts/glossary.md` (:499-501);
  - `docs/reference/artifacts.md` (`superseded/` and `07-fixes/`);
  - `docs/guides/console.md`.
- Test: `tests/unit/test_docs_accuracy.py`, the diagram's tests.

- [ ] **Step 1: The diagram.** The fix is a note in the gate-4 band, not an arrow: "A task defect gets one fix:
  instantiate again with the seed kept and only the named assertions changed, then challenge, calibrate, emit
  and smoke on the stored runs. A second task defect, or a fix that fails its check, removes the task: score,
  both seals, then emit and smoke again. A pack defect stops gate 4 until the pack is fixed." The human-gates
  text says the same. Re-render with the script, and commit the script and the render together.
- [ ] **Step 2: rationale.md.** Replace "A task defect is removed for now, not repaired" with the section "Why a
  task defect gets one fix, held to the defect". It covers:
  - the seed is the task's evidence;
  - the ruling names the assertions;
  - a code check keeps the fix to them;
  - one fix, because a second would fit the task to the runs.
- [ ] **Step 3: limitations.md.**
  - "A task ruled a task defect is removed, and nothing fixes it" becomes "A task defect gets one fix, held only
    by its shape" (Task 5's entry, linked).
  - Add "A re-challenge after a fix reads no ruling" (fact 15).
  - Update the `task_defect` hole entries: a hole now follows a failed fix, a second task defect, or
    `--remove`.
- [ ] **Step 4: pipeline.md, glossary.md, artifacts.md, console.md.** The fix in each. `superseded/` stays the
  dispatcher's, and a fix moves nothing there.
- [ ] **Step 5: Run the whole suite** `... pytest -q` and `rubrica check-skills`. Expected: PASS, with no warning.
  Stop every server the tests leave.
- [ ] **Step 6: Commits** `docs(diagram): Show the one fix at gate 4 as a note` and
  `docs(reference): The one fix for a task defect`.

---

### Task 14: Re-record the changed skills

The SKILL.md files of rb-instantiate and rb-orchestrate changed, so each is re-recorded. Use s4-pr2 Task 18's
settings and rules:
- Mac toy runs, on Opus, effort medium, with the effort named in the exercise prompt;
- `RUBRICA_LAB` and `RUBRICA_CC_HOME` under `/tmp`;
- records state measured facts only, with no stage labels, user paths or names;
- one commit per skill.

1. **rb-instantiate.** `RUBRICA_MODEL=opus RUBRICA_EFFORT=medium RUBRICA_BUDGET=10 RUBRICA_TIMEOUT=1800
   RUBRICA_FIX=1 scripts/dispatch-stage.sh instantiate "$RUN" scn-plan`, on the toy trials run after the test
   helper rules `assertion:r-south` a task defect and `fix-start` runs. The record states:
   - `seed.json` is byte for byte the copy;
   - only `r-south` changed or was removed;
   - nothing was added;
   - the `fix-check` outcome;
   - no file under `07-trials/` was read (from the dispatch's tool log).
2. **rb-orchestrate.** `claude -p --model opus`, effort medium, `--max-budget-usd 25`, a one-hour limit, on the
   same run:
   - once to gate 4 with a task_defect ruled: it runs B12a in order and stops at gate 4 again;
   - once with a failed fix (the seed bytes changed by the helper before `fix-check`): it runs B12's removal.
   - The record states each stop and each command, in order.
- If a measured criterion fails, report it to the controller. Do not edit the criterion to pass.
- Commits: `docs(skills): Re-record rb-instantiate with the one fix` and `docs(skills): Re-record rb-orchestrate
  with the one fix`.

---

### Task 15: Acceptance outside the repository (the controller runs it, on CCC)

This task changes nothing in the repository. The controller runs it after the final review and reports to Boaz.
Every CCC rule in force applies:
- only a single test file, lint and `bjobs` run on the login node, and no other Python;
- everything else goes through `bsub -n 1`, every Rubrica command included: `check-refs`, `gate-brief`, `rule`,
  `fix-start`, `fix-check`, the skill dispatches, `calibrate`, `emit` and `smoke`.
  - Each `bsub` has the `env -u` prefix for every TOKEN, KEY, SECRET and ANTHROPIC variable and every
    `GIT_CONFIG_*` variable.
  - Each has `-o` and `-e` in the operator's log folder, as the cluster notes kept outside the repository say;
- at most 40 jobs at a time, counting Boaz's own jobs;
- the protected folders are never written, and nothing is written into the CCC home folder (check `~/.npm/_logs`
  after the jobs);
- the sealed and test-split data stays unread.

Boaz says go before any `bsub`. Boaz sets the gateway environment. The job script reads it from a file whose
path Boaz gives as a job argument. The controller never opens or sources that file.

1. **A copy.** `cp -a` the s4-pr2 acceptance run copy to a new folder next to it. That copy is at import 2, with
   the six agent_error rulings already made. All work is on the new copy.
2. **The code.** Check out s4-pr3's head into a folder beside the copy. With it, one job runs check-refs and
   `gate-brief --gate 4` on the copy (Review Focus 3 on real data): the six rulings stand, 26 causes have no ruling, there
   is no fix line, and no trial is stale.
3. **Rulings, on Boaz's word**, by a rule job as in s4-pr2's acceptance. Each reason quotes his approval and the
   proposal row.
   The cause ids are in the acceptance notes kept outside the repository (`acceptance-causes.md`), since an
   assertion id can carry words of its case.
   - task_defect on the causes to fix: nine assertion causes of sc-r2-b01-17 (2), sc-r1-b02-16 (3),
     sc-r1-b02-09 (1), sc-r1-b01-13 (1) and sc-r2-b01-14 (2).
   - agent_error on the other assertion causes of those tasks, which F3 needs before the fix: sc-r1-b02-16 (2)
     and sc-r2-b01-17 (1).
     - The `validity:` causes may wait until after the fix. This changes the s4-pr2 ledger's order for these
       labels (wait until the fix). An assertions fix leaves the unnamed causes as they are, so a ruling now
       stands after it (F3, F12).
4. **The four review tasks: Boaz decides.** These are sc-r1-b01-10, sc-r1-b02-15, sc-r1-b03-01 and sc-r2-b01-12.
   No assertions-only fix keeps what they ask, so removal is the likely path. For each, Boaz chooses one:
   - remove: one assertion cause ruled `task_defect --remove`, then the removal path (rb-score with
     `RUBRICA_REJECT`, both seals, emit, validate emit, smoke). Their other causes then leave the report;
   - keep it open for a later stage: gate 4 then stays shut on this copy, and the report says so.
5. **The five fixes**, one job chain per task: `fix-start`; the instantiate dispatch with `RUBRICA_FIX=1`, the
   model as open question 7 settles; `fix-check`; on a pass, the challenge dispatch. Report each `fix-check`
   line, the changed and removed ids, and, on a failure, the problem. A failure is a removal, not a retry.
6. **The re-score**, one job chain: `calibrate --run`, `emit --format aeh`, `validate --stage emit`, `smoke --run`
   with no `--runs`, then check-refs. No harness job runs. The fixed tasks score again from the stored trials.
   With Task 1, the trials stay current because only `annotations.yaml` changed. The trials imported before
   this PR are held to `input.yaml`, which no fix changes. A fixed task that challenge or calibrate does not pass
   is rejected (F11): report it and run its removal.
7. **Gate 4 with Boaz.** Present `gate-brief --gate 4`. Boaz rules:
   - each cause a fix answered that is still found ("no ruling since its fix");
   - each new cause;
   - the `validity:` causes left from step 3.
   - A task_defect after a fix removes the task (the removal path).
   - Gate 4 passes on his word alone, as a `human gate 4:` line.
8. **Checks.** The protected folders are untouched, nothing new is in the CCC home folder or `~/.npm/_logs`, and
   no job is left running.
9. **Report** to Boaz:
   - each task's mean and pass^3, before and after;
   - the five fix records;
   - the removals;
   - every command.
   - Post nothing to GitHub.

## Deferred items from s4-pr2

**Taken:**

| Item (s4-pr2 ledger) | What | Task |
|---|---|---|
| 248 (2), 251 (5), M10 | rb-orchestrate's gate-4 note reason; B12 step 1's "rulings in force" | 12 |
| 251 (3) | a lone surrogate in the harness JSON raises at write | 1 |
| 251 (6) | the accept refusal names Approve only | 11 |
| 277 | a hook-stopped trial: the text gains the pack fix | 1 |
| Task 19 finding | a stored trial is held only to `input.yaml` | 1 (pending Boaz) |

**Not in this PR:**

| Item | Why | Where |
|---|---|---|
| 248 (3), 251 (2), 251 (4): case and Unicode edge cases of the import, case-sensitive disks | import hardening, not the fix | S7 |
| 251 (1): the I1 refusal counts an active scenario with no case | there is a way on, and F16 narrows the refusal | later |
| 284: Harbor's verify.py and test.sh not held to the shipped files | Harbor | S7 |
| 298: scenarios whose premise the pack cannot render (the four review tasks) | a generator premise check | S5, with issue 99 |
| A re-challenge that reads the rulings (fact 15) | F17: the re-challenge judges the new task as a first challenge does | later; a limitations entry (Task 13) |
| M3: the console asks for a roster on every import on a mixed run | outside the brief | flagged to Boaz |
| The six minors of the s4-pr2 Task 19a commit | outside the brief | flagged to Boaz |
| The fix's provenance in `annotations.yaml` | the judge does not need it; `07-fixes/` holds it | later |
| A dry run of `fix-check` | `untouched` and the record cover the console | later |
| A pack input type for earlier pipeline state | withdrawn (B2) | none |

## Self-review notes

- **Spec coverage.** Section 5's bullets map to tasks:
  - first time, one fix: Tasks 2-5, 7, 8;
  - re-dispatch with the ruling as finding: Tasks 7 and 8;
  - the check's rules: Task 5;
  - challenge, calibrate, emit and smoke again, with no new runs: Tasks 9, 10, 12;
  - second time or a failed check, removal: Tasks 2, 3, 9;
  - its own budget: Task 3 (the folder), Task 10 (`Ledger.reseeded` untouched);
  - the console, rb-orchestrate and the diagrams: Tasks 10-13;
  - the documents: Task 13.
  - Acceptance item 5's fix: Task 15.
- **Names.** These names are used the same way in every task: `names_a_task_defect`, `standing`, `task_defects`,
  `TaskDefect`, `FIX`/`CHECK`/`REMOVE`, `fix_refusal`, `removal_empties_the_run`, `fixes.start`,
  `fixes.check`, `fixes.check_problems`, `fixes.untouched`, `check_fixes`, `task_defects_to_fix`,
  `fixes_unfinished`, `RUBRICA_FIX`, `07-fixes/<sid>/fix.json`, `before/`.
- **Order.** Task 2 lands `--remove` before rule 6's split moves the s4-pr2 removal tests onto it. Task 3's
  `write_fix` lets the record be tested before the commands exist. Task 1 stands alone.
- **Unknowns to confirm once.** The cause named first by Task 4's refusal (`assertion:r-areas`); whether `rule`'s
  out-of-date refusal already covers a stale dataset (Task 3); whether test_docs_accuracy holds a finding's
  `rubrica X` to a real subcommand. If it does, 6a's text lands in Task 4 instead.
- **Public text.** Scenarios and causes are named by id only. No seed, case or target content is quoted. Boaz is
  the only person named.
