# Artifact binding s4-pr2: real runs and gate 4 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `rubrica smoke --runs` imports agent-eval-harness run folders and scores each trial with the shipped
judge. It writes a per-trial report and a failure list that names every cause of a score below 1.0. A human
rules on each cause with `rubrica rule`. Gate 4 passes only when every cause has a ruling, every trial has a
score, and the replay is clean. A task ruled a task defect is removed. A pack defect stops gate 4 until the pack
is fixed.

**Architecture:**
- The artifact verifier gains a structured breakdown beside its score. The scores do not change.
- The shipped judge returns that breakdown in its `--replay` mode.
- The child-process code moves out of `replay.py` into `judge_child.py`, so the replay and the trials share it.
- `harness_runs.py` reads harness run folders and copies each trial into `07-trials/`.
- `trials.py` scores the stored trials, groups the causes, and writes `07-trials.json` and `07-failures.md`.
- `rulings.py` and `rubrica rule` write `07-rulings.json`.
- check-refs gains the gate-4 rules. `brief.GATES` gains gate 4.
- The task_defect removal reuses the failed_calibration path: a notice to rb-score, then both seals, then emit
  and smoke again.
- The console, rb-orchestrate, rb-score, rb-propose and both diagrams learn gate 4.

**Tech Stack:** Python 3.13, standard library, argparse CLI, JSON Schema documents under `src/rubrica/schema/`,
pytest. The console is the existing stdlib server and `static/app.js`.

**Spec:** `docs/superpowers/specs/2026-12-24-artifact-binding-s4-design.md` (approved 2026-12-24): sections 4,
5 and 6, "Acceptance", "Pull requests" and "Documents to update". This plan is s4-pr2.

**Decisions:** see the plan's "Changes to the work plan" and "Calls made in this plan" sections.

**Facts this plan is built on** (read-only surveys, 2026-12-27, kept outside the repository): the Rubrica code
at fc49ba7 (the head of s4-pr1, GitHub PR 101), and agent-eval-harness v1.69.0 at 1c04462. The surveys are
pr2-harness-run-facts.md, pr2-smoke-code-facts.md, pr2-gates-code-facts.md and pr2-carries.md. File and line
references below are from those surveys. Check them against the code before editing.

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
- Tests run from the worktree root with `BROWSER=true PYTHONPATH=$PWD/src:$PWD/console .venv/bin/python -m pytest
  -q <files>`, from a bash script, with the `env -u` prefix for every `GIT_CONFIG_*` variable. Create `.venv` once
  with `make setup`. Do not use `uv run`.

## Changes to the work plan

- **B1 (Boaz, 2026-12-27): the spec's PR 2 is split in two.**
  - **s4-pr2 (this plan):** importing real runs, the per-trial report, the failure list, `rubrica rule` and
    `07-rulings.json`, gate 4 everywhere, pack_defect, and task_defect as **removal**: the new `rejected_reason`
    `task_defect` through score and both seals, then emit and smoke again. That is acceptance items 4 and 5,
    except the fix.
  - **s4-pr3:** the one fix for a first task_defect. It brings an instantiate fix mode that keeps `seed.json`, a
    code check against a stored baseline, its own budget, and a console loop.
  - `07-rulings.json` keeps every ruling, not only the latest, so s4-pr3 can count "first time".
  - `docs/superpowers` is add-only, so the spec is not edited. This plan records the split.
  - Until s4-pr3, every task_defect ruling leads to removal. The docs say so without a stage label: "a task
    ruled a task defect is removed".

## Calls made in this plan

**The decisions this plan follows** (pr2-decisions.md, made 2026-12-27, summarised):

- C1. A trial is one (harness run folder, case) pair.
- C2. `rubrica smoke --run DIR --runs PATH [--runs PATH ...]`. A PATH is a run folder or a folder whose direct
  children include run folders. A PATH with no run folder is exit 2. The trial id is the run folder's name. Two
  run folders with the same name are exit 2.
- C3. Import copies each trial to `07-trials/<trial_id>/<sid>/` with a `trial.json`. `smoke --run DIR` without
  `--runs` re-scores every stored trial. A second import of the same trial id replaces it.
- C4. The declared outputs come from the run root's `collection.json`. The files record is built as the harness's
  score.py builds it. A missing or unreadable `collection.json` is exit 2. A non-empty `_unlistable` or a file
  count that does not match makes the trial a judge error (null, with the reason).
- C5. A case folder that is not a dataset case is skipped, with one stderr note per run folder. A trial whose
  `input.yaml` is not byte-identical to the dataset's is not imported: a finding that says to run the case again.
- C6. A trial with exit code -1 or 1 is still scored. The report and the failure list show the exit code.
- C7. Scoring uses the shipped judge in a child process, as the replay does.
- C8. `score_graph` gains a structured breakdown beside the score, with the scores unchanged byte for byte.
- C9. A new `07-trials.json`, schema `trials-0.1.json`. `07-report.json` is unchanged.
- C10. Causes are grouped per task across trials: one cause per (task, kind, key), with the trials it appears in.
  Kinds: `incomplete`, `validity` (key = rule), `assertion` (key = assertion id). Gate 4 rules on causes.
- C11. `07-failures.md` is rendered from `07-trials.json`, deterministic, task by task.
- C12. `rubrica rule` appends to `07-rulings.json`. The latest ruling for a cause is in force. It refuses a cause
  not in the current report, and a task_defect on a cause that is not an assertion cause. A pack_defect ruling
  records the pack digest.
- C13. check-refs gate-4 rules fire only once `07-trials.json` exists. Whenever `07-replay.json` exists, `ok:
  false` is a finding.
- C14. Gate 4 is passed by a decisions.md line. `brief.GATES = (0, 1, 2, 3, 4)`. The console's gate-4 step is
  READY only when `07-trials.json` exists. Approve refuses while gate-4 findings exist. No waive or limit panel
  for gate 4.
- C15. The console's three hard-coded gate lists take gate 4.
- C16. A task_defect ruling in force rejects the task with `rejected_reason` `task_defect`, through score and both
  seals, with a new notice kind. Then emit and smoke run again.
- C17. A fifth hole reason, `task_defect`. It is not closable.
- C18. A duplicate made active after a rejection has no trials. The "no imported trial" finding for it is right,
  and the brief says the case needs real runs.
- C19. pack_defect: repack, calibrate, `emit --format aeh`, then `smoke --run DIR` re-scores. A trial whose
  `input.yaml` the new pack changed is stale, and its case must be run again.
- C20. rb-orchestrate stops after the replay for the operator's real runs, and gains a gate-4 part. rb-score gets
  the new notice kind. Every SKILL.md edit obliges a re-record at the end.
- C21. Take every open carry in code or docs this plan changes anyway. The fix items go to s4-pr3.
- C22. Acceptance on CCC, on a copy of the s4-pr1 acceptance run, 24 cases × 3 trials on GLM, one LSF job per (case,
  trial). The plan writes the job scripts. Boaz says go before any `bsub`, and Boaz sets the gateway environment.

**Calls added by this plan:**

- P1. **A cause is listed only when it cost score:** an incomplete run; a validity rule whose amount is above 0;
  a failed required assertion or a held forbidden one whose weight is above 0. An incomplete trial lists only its
  `incomplete` cause, because its score is 0 whatever else is true.
- P2. **Cause ids** are `incomplete`, `validity:<rule>` and `assertion:<assertion id>`. They are unique within a
  task. `--scenario` plus `--cause` names one cause.
- P3. **A harness error makes the trial null.** A trial whose `per_case` entry has an `error`, or an
  `error_class` that is not null, is imported but not scored: "the harness recorded an error for this case". This
  follows the harness's own rollout rule (rollout.py:349-350). A plain timeout (-1, no `error`) is scored (C6).
- P4. **A case folder with no `input.yaml`** (the harness runner raised before the case ran) is not imported. It is
  a finding, like C5's input mismatch.
- P5. **A case folder that `per_case` does not list** is skipped, and named in the same stderr note as C5's.
- P6. **A run folder name that is not a safe segment** (`paths.is_safe_segment`) is exit 2.
- P7. **A re-import replaces the whole `07-trials/<tid>/` folder**, with a stderr note. Nothing keeps the old copy.
  The way to repair a null or stale trial: remove the old harness run folder, run the case again under the same
  run id, and import it again.
- P8. **`trial.json` records `unscorable`** when the import already knows the judge would not run: a non-empty
  `_unlistable`, a count mismatch, a declared key that leaves the case folder, or a harness error (P3).
  Re-scoring keeps such a trial null.
- P9. **Stored files go under `07-trials/<tid>/<sid>/files/<rel>`.** `_modified/` is copied too and pruned as the
  harness prunes it. Text is decoded at scoring time as UTF-8 with universal newlines, which is what the harness
  does on a UTF-8 locale.
- P10. **Read and check everything before writing anything.** Every PATH is read and checked first. The replay's
  and the import's exit-2 preconditions are checked before smoke runs any Harbor package (carry 3).
- P11. **One judge child per case**, holding all its trials (C7 allowed either).
- P12. **The whole-dataset rule.** When `refs.check_dataset(run)` has any finding, smoke replays nothing, imports
  nothing and scores nothing. It removes an old `07-replay.json`, `07-trials.json` and `07-failures.md`, and it
  reports check_dataset's findings, which already say to emit again (carries 1 and 2).
- P13. **A stored trial that no longer matches is null:** its `input_sha256` is not the current case input ("it
  answered an earlier input.yaml; run the case again"), or a stored file's sha256 changed ("import it again").
- P14. **`07-trials.json` lists every dataset case**, with `trials: []` for a case with none. Smoke writes it
  whenever a stored trial exists and removes it when none does.
- P15. **Smoke's findings are null trials and whole-case judge failures only.** A score below 1.0 is not a smoke
  finding. It is a cause, and gate 4 rules on it.
- P16. **Sort orders:** tasks by scenario id; trials by trial id; causes as `incomplete`, then validity causes by
  rule name, then assertion causes in the task's order (required, then forbidden).
- P17. **Stored trials of a case that is no longer in the dataset** (a removed task) stay on disk and are left out
  of the report, with one stderr note per case.
- P18. **A pack_defect in force on a cause still in the report is always a finding.** The message depends on
  whether the pack changed since the ruling. This refines C13 and C19; see Corrections 2.
- P19. **A ruling for a cause no longer in the report is history.** It is ignored, not a finding.
- P20. **`rule` writes a decisions.md line** (`- <stamp> ruled <sid> <cause> <ruling>: <reason>`), and refuses
  while `07-trials.json` is missing or out of date.
- P21. **One shared reason check**, `manifest.checked_line(text, what)`, for repack and rule (carry 35, in part).
- P22. **check-refs holds a task_defect rejection to its evidence:** it must name an artifact scenario that has a
  task_defect ruling in force, as failed_calibration rejections must name a failing calibration verdict. "In force"
  here reads the rulings file alone, not the report, because a removed task's causes leave the report.
- P23. **dispatch-stage.sh builds the task_defect notice from `07-rulings.json`**, under its own heading. The
  console needs no new environment variable: `RUBRICA_REJECT` carries the ids, as for failed_calibration.
- P24. **Gate 4 exists only on a run with an artifact scenario.** `gate-brief --gate 4` on another run says so,
  and the console shows no gate-4 step there.
- P25. **`--no-gate` does not skip gate 4.** Rulings are a human's. A `--no-gate` run of rb-orchestrate ends after
  the replay, as every run does until the operator imports real runs.
- P26. **Every console check-refs and smoke before gate 4 leaves the gate-4 lines through.** Those are the lines
  that `refs.gate_4_findings(run)` gives. The leave set is read after the command runs, so it sees the files the
  command just wrote. The approve guard checks the same lines in process. Smoke's null-trial line and check-refs'
  null-trial line have the same path and text, so one leave set covers both.
- P27. **A new console step, `task-defects`**, between smoke and gate 4. It removes each task ruled a task
  defect, then emits and smokes again.
- P28. **A gate-4 approval stays done** even if trials or rulings change later. A limitations entry says so.
- P29. **The pack digest** is the sha256 of `artifacts.canonical_bytes(manifest["pack"]["files"])`. The manifest
  has no digest field.
- P30. **A replay finding's pointer becomes `""`** (carry 10). The message already names the probe.
- P31. **One judge mode for both:** `--replay` returns the breakdown for every item, and the trials use the same
  mode. The replay ignores the breakdown.
- P32. **rb-propose's SKILL.md also names `task_defect`** (see Corrections 1), so rb-propose is re-recorded too.

## Corrections to the decisions found while planning

None of these changes a decision Boaz made. Each line gives the plan's version and the reason.

1. **C17 names rb-score's hole list only. rb-propose must name the new reason too.**
   `tests/unit/test_skills_propose.py:66-75` fails unless rb-propose's body names every reason in the coverage
   schema's hole enum. So Task 10 edits rb-propose's SKILL.md, and Task 18 re-records rb-propose.
2. **C13 says a pack_defect ruling is a finding while its recorded digest equals the current one.** That lets
   gate 4 pass after a pack change that did not remove the cause: the ruling would still be "in force" and no
   longer a finding. The plan's rule (P18): while the cause is in the current report, a pack_defect in force is a
   finding. Before the pack changes: "fix the pack". After it changes: "still found after the pack changed; rule
   it again". Once the re-score no longer finds the cause, the ruling is history (P19).
3. **C12 says a pack_defect ruling records "the manifest's pack digest".** The manifest has no digest field. P29
   defines one from `pack.files`.
4. **C4 makes a missing `collection.json` exit 2.** The harness's score.py treats a missing file as "no loss
   record". The plan follows C4, because the declared outputs come from that file. The CCC job script (Task 19)
   runs collect even when execute exits non-zero, so a timed-out case still gets a `collection.json`.
5. **The spec's section 4 puts the failure data "in the report".** C9 puts it in `07-trials.json` and keeps
   `07-report.json` unchanged. The plan follows C9.
6. **Task order:** `brief.GATES` and the README diagram must change in one commit, since
   `test_docs_accuracy.py:874-886` holds the diagram's marked gates equal to `brief.GATES`. Task 9 does both.
7. **Carry 18 is taken for smoke only.** Its emit half needs emit's eligibility rule (which scenarios emit carries
   in each format). That is carry 89's shared predicate, which goes to S7 with it.

## Review Focus

1. **A timed-out trial with partial outputs** (exit code -1, some files, no summary): it is scored, 0.0 with an
   `incomplete` cause, and the report and the failure list show exit code -1. It is not null. Test in Task 5:
   `test_a_timed_out_trial_is_scored_and_shows_its_exit_code`.
2. **A binary or CRLF output file.** A file that is not UTF-8 scores 0.0, with the incomplete problem "out/i9.txt
   is not a text file, so the output cannot be read". A text file with CRLF line ends scores as with LF, as the
   harness reads it. Tests in Task 5: `test_a_binary_output_scores_zero_with_the_reason` and
   `test_crlf_output_scores_as_lf`.
3. **The same trial id twice, or a re-import.** Two run folders named `t1` under two PATHs: exit 2, and nothing is
   written. A re-import of `t1`: the old folder is replaced, with one stderr note. A run folder named `bad name`:
   exit 2. Tests in Task 4: `test_two_run_folders_with_one_name_are_exit_2_and_write_nothing`,
   `test_a_second_import_replaces_the_trial`, `test_a_run_folder_name_that_is_not_safe_is_exit_2`.
4. **A dataset that went stale after a repack or a removal.** Smoke scores nothing and gives check_dataset's
   findings. After the re-emit, a trial whose `input.yaml` changed is null and named stale. Tests:
   `test_a_stale_dataset_scores_nothing_and_removes_old_reports` (Task 5) and
   `test_a_trial_that_answered_an_older_input_is_stale` (Task 11).
5. **Collection data that does not match the files.** A non-empty `_unlistable`, a count that does not match, a
   declared key `../x`: the trial is imported, null, with the reason. A missing `collection.json`: exit 2, and
   nothing is written. Tests in Task 4: `test_unlistable_makes_the_trial_unscorable`,
   `test_a_count_mismatch_makes_the_trial_unscorable`, `test_a_key_outside_the_case_folder_is_unscorable`,
   `test_a_missing_collection_is_exit_2`.

- In the test sketches below, `cli(...)`, `sha256_of`, `read_manifest`, `build_toy_artifact_run` and the like stand
  for the repo's existing test helpers (tests/toy.py, tests/toy_artifact.py, tests/builders.py,
  tests/artifact_graphs.py), or for the new helpers in `tests/harness_run.py` (Task 4). The assertions are what is
  fixed.
- **Toy values.** The toy values below (1.0, 0.666667, 0.9, 0.0 and their causes) were worked out by reading the
  toy pack and the verifier. The implementer confirms each one by running the toy pack once. A value that differs
  is a plan error to report to the controller, not a test to bend.

---

## File structure

- `src/rubrica/suite/verify_artifacts.py` — the breakdown (`score_graph(..., breakdown=True)`, `selections`).
- `src/rubrica/suite/rubrica_judge.py` — `--replay` items return the breakdown.
- `src/rubrica/judge_child.py` (new) — the judge child process, moved out of `replay.py`.
- `src/rubrica/replay.py` — uses `judge_child`; the whole-dataset rule.
- `src/rubrica/harness_runs.py` (new) — finds run folders, reads them, plans and writes the import.
- `src/rubrica/trials.py` (new) — scores stored trials, groups causes, writes `07-trials.json` and
  `07-failures.md`.
- `src/rubrica/rulings.py` (new) — loads, checks and records rulings.
- `src/rubrica/schema/trial-0.1.json`, `trials-0.1.json`, `rulings-0.1.json` (new).
- `src/rubrica/schema/scenarios-0.1.json`, `coverage-0.1.json` — the `task_defect` reason.
- `src/rubrica/paths.py` — the trials, failures and rulings paths.
- `src/rubrica/validate.py` — the new kinds, smoke's per-output rule.
- `src/rubrica/refs.py` — `check_trials`, `check_rulings`, `gate_4_findings`, the replay `ok` rule, the
  task_defect rejection rule, the refusal text.
- `src/rubrica/brief.py` — gate 4, and two gate-3 carries.
- `src/rubrica/rounds.py` — the fifth hole reason.
- `src/rubrica/manifest.py`, `src/rubrica/repack.py` — the shared reason check, repack carries.
- `src/rubrica/cli.py` — `smoke --runs`, `rule`.
- `src/rubrica/summary.py`, `src/rubrica/summary_html.py` — the trials line, carry 90.
- `scripts/dispatch-stage.sh` — the task_defect notice, the exercise.md read rule.
- `src/rubrica/skills/rb-score/SKILL.md`, `rb-propose/SKILL.md`, `rb-orchestrate/SKILL.md`, and their
  `exercise.md` records.
- `console/rubrica_console/pipeline.py`, `jobs.py`, `server.py`, `static/app.js`.
- `scripts/render-readme-diagram.py`, `scripts/render-pipeline-diagram.py`, and their committed renders.
- `tests/harness_run.py` (new) — the fake harness run folder builder and the toy trials run.
- `tests/builders.py` — `minimal_trial`, `minimal_trials`, `minimal_rulings`.
- Docs: `docs/reference/cli.md`, `docs/reference/artifacts.md`, `docs/concepts/pipeline.md`,
  `docs/concepts/glossary.md`, `docs/design/limitations.md`, `docs/design/rationale.md`,
  `docs/guides/console.md`, `docs/guides/invoking-rubrica.md`, `README.md` (diagram alt text).

---

### Task 1: The verifier's breakdown

**Files:**
- Modify: `src/rubrica/suite/verify_artifacts.py` (`structural_problems` :398, `validity` :449, `score_graph`
  :464, near `evaluate` :317)
- Test: `tests/unit/test_verify_breakdown.py` (new)

**Interfaces:**
- Produces: `_structural(g, graph, target, task) -> list[tuple[str, str, str]]`, each `(rule, record id,
  message)`, in today's order: the parser's problems first. `structural_problems` becomes `[(rule, message) for
  rule, _, message in _structural(...)]`, so its output does not change.
- Produces: `selections(g, assertion, main_type) -> dict[str, list[str]]`. For each selector key the assertion has,
  of `select`, `from`, `to`, `a`, `b`, it gives `select(g, assertion[key], main_type)`. For `all_of`, the keys are
  `of/<i>/<key>`, with `i` from 1, as `_all_of` numbers its parts. The evaluators do not change.
- Produces: `score_graph(graph, target, task, *, breakdown: bool = False) -> dict`. Without `breakdown`, the
  result is today's dict, unchanged. With it, the dict also has `"breakdown"`:
  - `complete`: bool, `graph["complete"] is True`;
  - `incomplete`: the incomplete reasons score_graph already gives (`[]` when complete);
  - `penalties`: `[]` when incomplete. Otherwise one entry per rule with problems, in first-seen order:
    `{"rule", "records": [record ids, first-seen, no repeats], "amount": round(min(total, cap), 6), "messages":
    [...]}`. A cycle adds `{"rule": "cycle", "records": [], "amount": 1.0, "messages": ["the <kind> edges have a
    cycle"]}` last;
  - `assertions`: one entry per assertion, required first, then forbidden, in task order: `{"id", "polarity":
    "required" | "forbidden", "held", "weight", "rationale", "detail", "selected": selections(...)}`.
- No new import.

- [ ] **Step 1: Write the failing tests** in `test_verify_breakdown.py`:
  - `test_breakdown_leaves_every_score_unchanged`: for every graph in `tests/artifact_graphs.py` and every probe
    graph of every toy calibration verdict, `score_graph(g, t, k, breakdown=True)` without its `breakdown` key
    equals `score_graph(g, t, k)`, compared with `==` on the dict and on `json.dumps(..., sort_keys=True)`.
  - `test_structural_problems_output_is_unchanged`: the same graphs give the same `structural_problems` list as
    before. Pin two cases by value.
  - `test_breakdown_of_a_full_answer`: the toy scn-plan reference_a graph gives `complete: True`,
    `incomplete: []`, `penalties: []`, and four assertions (r-north, r-south, r-areas required, then f-elsewhere
    forbidden), with `held` True, True, True, False.
  - `test_breakdown_names_the_dangling_record`: reference_a with i1's `needs` set to `ghost` gives score 0.9 and
    `penalties == [{"rule": "dangling", "records": ["i1"], "amount": 0.1, "messages": [<the existing message>]}]`.
  - `test_breakdown_caps_the_amount`: three dangling records with penalty 0.1 and cap 0.2 give `amount: 0.2`.
  - `test_breakdown_of_an_incomplete_run`: the empty graph gives `complete: False`, `incomplete: ["no summary"]`,
    `penalties: []`, and its assertions are still listed.
  - `test_breakdown_of_a_cycle`: a needs cycle gives the `cycle` entry last, with `amount: 1.0`.
  - `test_selections_name_the_records_each_selector_chose`: one test per kind (`count`, `every`, `reach`,
    `differ`, `distinct_values`, `all_of`), each with exact record id lists.
  - `test_verify_artifacts_still_imports_nothing_from_rubrica`: an AST scan of the file finds only stdlib imports.
- [ ] **Step 2: Run and see them fail.** Run: `... pytest -q tests/unit/test_verify_breakdown.py`. Expected: FAIL
  (`score_graph` takes no `breakdown`).
- [ ] **Step 3: Implement.** The rounding is `round(x, 6)`, as for the score.
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_verify_breakdown.py tests/unit/test_verify_artifacts_score.py
  tests/unit/test_verify_assertions.py tests/unit/test_verify_artifacts_select.py
  tests/unit/test_verify_artifacts_kinds.py tests/unit/test_calibrate.py tests/unit/test_emit_packages.py`.
  Expected: PASS, with the Harbor template digests unchanged.
- [ ] **Step 5: Docs.** `docs/concepts/artifact-contract.md`, the verifier section: one paragraph on the breakdown
  and what each part means.
- [ ] **Step 6: Commit** — `feat(verifier): Give a breakdown of each score beside it`.

---

### Task 2: The judge child process, in its own module

**Files:**
- Create: `src/rubrica/judge_child.py`
- Modify: `src/rubrica/replay.py` (`_judge`, `_run`, `_read_result`, `_Terminate`, `_sigterm_handler`, imports
  :103-105), `src/rubrica/calibrate.py` and `src/rubrica/refs.py` (the private names replay imports),
  `src/rubrica/refs.py` (`refuse_an_unusable_pack` :2793), `src/rubrica/emit_aeh.py` (:245),
  `src/rubrica/calibrate_stage.py` (:81)
- Test: `tests/unit/test_judge_child.py` (new), `tests/unit/test_replay.py`

**Interfaces:**
- Produces in `judge_child.py`:
  - `JUDGE_ENV = {"PATH": "/usr/bin:/bin"}` (moved).
  - `class Failure(NamedTuple)`: `kind` (`"timeout"`, `"exit"` or `"result"`), `code: int | None`, `detail: str`.
  - `run_judge(judge_dir: Path, items: list[dict], *, timeout: float, prefix: str) -> list[dict] | Failure`. It
    writes the request in a temp folder named with `prefix` (the replay keeps `rubrica-replay-`; the trials use
    `rubrica-trials-`), runs `[sys.executable, "-I", "-B", judge_dir / "rubrica_judge.py",
    "--replay", REQ, "--out", RES]` with `env=JUDGE_ENV`, `cwd` the temp folder, `start_new_session=True`, and reads
    the result. Callers pass `timeout=emit_harbor.VERIFIER_TIMEOUT_SEC`.
  - `read_items(path, names, *, breakdown: bool) -> list[dict]` raises `Unreadable(why)`. The why-texts are
    replay's, unchanged ("its items are not the probes of the request, in order", and so on). With `breakdown`,
    each scored item must have a well-formed `breakdown` (Task 3's shape).
  - `failure_message(failure, unjudged: str) -> str` gives replay's three texts, unchanged: "the shipped judge did
    not finish within {timeout} s, {unjudged}", "the shipped judge exited {code}, {unjudged}: {tail}", "the shipped
    judge wrote no readable result, {unjudged}: {why}".
  - `Terminate`, and the SIGTERM handling, moved.
- Produces: the names replay needs become public: `calibrate.CopyFailed`, `calibrate.guarded`,
  `calibrate.PackRaised`, `refs.reemit`, `refs.current_sha256`, `refs.finite_number` (carry 9). Every caller
  changes with the rename.
- Produces: `refs.refuse_an_unusable_pack(run, world, *, writer, scores: bool = False)`. With `scores=True` the
  text is "...the run's target pack is not usable, so {writer} cannot score the tasks of artifact-bound capability
  {ids}, and writes nothing; ..." Calibrate, emit and smoke pass `scores=True`. The cell-counting writers keep
  today's text. The docstring lists every caller (carry 4).
- Fixed on the way (carries 12-17):
  - `killpg` also suppresses `PermissionError` (macOS gives EPERM for a zombie-only group);
  - the SIGTERM handler is disarmed on the normal path before the old one is restored;
  - a SIGTERM that the caller set to `SIG_IGN` stays ignored;
  - `signal.pthread_sigmask` blocks SIGINT and SIGTERM around `Popen` and the `try` entry, and the child unblocks
    them;
  - the process group is killed on a normal exit too, so a grandchild does not keep running.
- Produces: replay findings keep their texts, with pointer `""` (carry 10).

- [ ] **Step 1: Write the failing tests:**
  - `test_judge_child.py`:
    - `test_run_judge_returns_the_items` (a stub judge that echoes);
    - `test_a_hanging_judge_is_a_timeout_failure` (timeout 3 s, carry 11);
    - `test_a_judge_that_exits_3_is_an_exit_failure_with_its_tail`;
    - `test_a_result_with_the_wrong_names_is_unreadable`, with the exact why-text;
    - `test_a_grandchild_is_killed_on_a_normal_exit` (the stub forks a sleeper with closed stdio and exits 0; its
      pid is gone within 2 s);
    - `test_an_ignored_sigterm_stays_ignored` (set SIG_IGN, run a judge, the handler is SIG_IGN after);
    - `test_killpg_permission_error_is_suppressed` (monkeypatch `os.killpg` to raise PermissionError: no raise).
  - `test_replay.py`:
    - `test_replay_texts_are_unchanged` pins the three failure texts and one probe text;
    - `test_replay_pointers_are_empty` (carry 10);
    - `test_replay_refuses_an_unusable_pack_with_exit_2` and `test_replay_pack_error_is_exit_2` (carry 8). The
      first asserts the new "cannot score the tasks" text;
    - the ctrl-c test resets SIGINT to the default in the child and skips when the test process ignores SIGINT
      (carry 15).
  - The emit and calibrate tests that pin the refusal text change to the new text.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.** Move first, test, then make the fixes one by one.
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_judge_child.py tests/unit/test_replay.py
  tests/unit/test_emit_aeh.py tests/unit/test_calibrate_stage.py tests/unit/test_cli_calibrate.py`. Expected:
  PASS.
- [ ] **Step 5: Docs.** cli.md `### rubrica smoke`, the replay's exit-2 lines: the new refusal text. cli.md
  `### rubrica calibrate` and `### rubrica emit`: the same.
- [ ] **Step 6: Commit** — `refactor(smoke): Move the judge child process into its own module`.

---

### Task 3: The judge returns the breakdown

**Files:**
- Modify: `src/rubrica/suite/rubrica_judge.py` (`judge` :60, the binary check, `_call` :127-141, `_import`
  :180-187, `_replay_item` :255-259)
- Test: `tests/unit/test_rubrica_judge.py`

**Interfaces:**
- Produces: `_verdict(outputs, **arguments) -> tuple[float, str, dict]`, the score, the rationale and the
  breakdown. `judge()` returns `(score, rationale)` from it, unchanged.
- Produces: a binary declared file gives `(0.0, "{path} is not a text file, so the output cannot be read",
  {"complete": False, "incomplete": [that message], "penalties": [], "assertions": []})`.
- Produces: `--replay` items are `{"name", "score", "rationale", "breakdown"}` or `{"name", "error"}`.
- Fixed on the way (carries 79-82):
  - `_import`'s docstring says the judge folder gets no `__pycache__` only when the judge runs as `__main__`;
  - `str(exc)` is guarded: a pack exception whose `__str__` raises gives "the pack raised {type name}";
  - `getattr` on a pack module is guarded, so a module `__getattr__` that raises something other than
    AttributeError is a `JudgeError`, not a crash. In `--replay`, such an item is an error item, and the other
    items are still judged.
- No change to the harness's `fn(outputs=record)` path. No new import.

- [ ] **Step 1: Write the failing tests:**
  - `test_replay_items_carry_the_breakdown`: for the toy reference_a files, the item's breakdown equals
    `score_graph(..., breakdown=True)["breakdown"]`.
  - `test_a_binary_file_breakdown_is_incomplete`: the exact message above.
  - `test_judge_result_is_unchanged`: `judge()` returns the same pair as before for reference_a and for the empty
    files.
  - `test_a_pack_exception_whose_str_raises_is_a_judge_error`; `test_a_module_getattr_that_raises_is_a_judge_error`;
    `test_one_bad_item_does_not_end_the_replay_request` (carry 80).
  - `test_any_annotations_error_raises`, with `""` among the values (carry 81).
  - `test_main_refuses_outputs_that_are_not_a_dict` (carry 82).
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.** `judge_child.read_items(..., breakdown=False)` ignores the new key, so the replay
  is unchanged.
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_rubrica_judge.py tests/unit/test_replay.py
  tests/unit/test_emit_aeh.py`. Expected: PASS. `test_emit_aeh.py`'s determinism test still passes (the judge
  file changes, the same inputs still give the same bytes).
- [ ] **Step 5: Docs.** artifacts.md, the dataset's `judge/` section: the replay mode returns a breakdown.
- [ ] **Step 6: Commit** — `feat(judge): Return the score breakdown for each replayed item`.

---

### Task 4: Importing harness runs

**Files:**
- Create: `src/rubrica/harness_runs.py`, `src/rubrica/schema/trial-0.1.json`, `tests/harness_run.py`
- Modify: `src/rubrica/paths.py`, `src/rubrica/validate.py` (`ARTIFACT_SCHEMAS` :39), `tests/builders.py`
- Test: `tests/unit/test_harness_runs.py` (new), `tests/unit/test_validate.py`, `tests/unit/test_schemas_instance.py`

**Interfaces:**
- Produces in `paths.RunPaths`: `trials_dir` = `07-trials`, `trial_dir(tid, sid)` = `07-trials/<tid>/<sid>`,
  `trial(tid, sid)` = `.../trial.json`, `trial_files(tid, sid)` = `.../files`, `trials_report` = `07-trials.json`,
  `failures` = `07-failures.md`, `rulings` = `07-rulings.json`, and `stored_trials() -> list[tuple[str, str]]`,
  every `(tid, sid)` with a `trial.json`, sorted.
- Produces in `harness_runs.py`:
  - `find_run_folders(paths: Sequence[Path]) -> list[Path]`. A run folder holds a regular `run_result.json` and a
    `cases/` folder. A PATH that is one is taken alone. Otherwise its direct children that are run folders are
    taken, sorted by name. Refusals (`UsageError`, exit 2):
    - "{path} holds no harness run folder (a folder with run_result.json and cases/)";
    - "two harness run folders are named {name}: {a} and {b}; each trial needs its own run id";
    - "the harness run folder name {name!r} cannot be a trial id: use letters, digits, '.', '_' and '-', starting
      with a letter or digit" (P6).
  - `plan_import(run, paths) -> ImportPlan`. It reads every run folder and changes nothing. `ImportPlan` holds
    `trials: list[PlannedTrial]`, `findings: list[Finding]` and `notes: list[str]`. Exit 2 when `run_result.json`
    or `collection.json` is missing, is not JSON, or has the wrong shape: "{path}: {why}; the harness wrote no
    usable run record here, so collect the run again or leave the folder out".
  - Per case folder in `cases/`, sorted:
    - not a case of `06-dataset/` (C5), or not in `per_case` (P5): skipped. One note per run folder: "note:
      {folder}: skipped {n} case folder(s) that are not imported: {names}".
    - no `input.yaml` (P4): a finding on `07-trials/{tid}/{sid}`: "trial {tid} of {sid} has no input.yaml: the
      harness did not run the case ({error}); run the case again and import it".
    - `input.yaml` bytes not equal to `06-dataset/cases/<sid>/input.yaml` (C5): a finding on the same path: "trial
      {tid} of {sid} answered a different input.yaml than 06-dataset/cases/{sid}/input.yaml; run the case again
      and import it".
    - otherwise a `PlannedTrial`.
  - The files list of a planned trial (C4, P9):
    - for each key of `collection[sid]` except `_modified` and `_unlistable`, in key order: walk
      `sorted((case/key).rglob("*"))`, skip symlinks and anything that is not a regular file, and keep each path
      relative to `cases/<sid>/`. The harness nests a single-file output one level deeper, and the walk follows
      that as the harness does;
    - then `_modified/<rel>` for every regular, non-symlink file under `_modified/`, sorted, skipping a `rel` that
      starts with `.work`, `subagents` or `hooks` (a string prefix, as the harness tests it);
    - `unscorable` (P8), the first that applies:
      - "the harness recorded an error for this case (error_class {c}): {error}" (P3);
      - "collection.json lists paths the harness could not collect: {paths}";
      - "the declared output {key} leaves the case folder";
      - "collection.json counts {n} file(s) under {key}, and the run folder holds {m}".
  - `write_import(run, plan) -> list[str]` writes each trial: the files under `trial_files(tid, sid)/<rel>`
    (bytes, as found), then `trial.json`, with `write_json`. Each trial id folder is built aside and moved into
    place, so a failed copy leaves the old trial whole. When `07-trials/<tid>/` already exists, the note is "note:
    trial {tid} replaces the one imported before" (P7). It returns the notes.
- Produces: `trial-0.1.json`, kind `trial`. Required:
  - `schema_version` "0.1", `trial_id` (the safe-segment pattern), `scenario_id`;
  - `source` (absolute path of the run folder at import), `exit_code` (int);
  - `error`, `error_class`, `duration_s`, `cost_usd`, `token_usage` (each null when the harness wrote none);
  - `input_sha256`, `files` (`[{"path", "sha256"}]`, in record order), `unscorable` (string or null).
- Produces: `tests/harness_run.py`:
  - `write_harness_run(parent, run_id, dataset_cases_dir, cases, *, outputs=("out",), exit_codes=None,
    per_case_extra=None, unlistable=None, modified=None, counts=None, collection=True, inputs=None) -> Path`.
    - `cases` is `{sid: {rel: str | bytes}}`, the files under `cases/<sid>/`.
    - It writes `run_result.json` with `per_case[sid] = {"exit_code", "duration_s": 1.0, "cost_usd": 0.01,
      "token_usage": {"input": 10, "output": 5}, "error_class": None}`, updated by `per_case_extra[sid]`.
    - It writes `collection.json` with the file count under each declared output that has files, overridden by
      `counts`, plus `_modified` and `_unlistable` when given. `collection=False` writes none, and a dict writes
      that dict.
    - `input.yaml` is copied from `dataset_cases_dir/<sid>/`, unless `inputs[sid]` gives other bytes (or `None`
      for no file).
  - `render_toy_files(run, sid, graph) -> dict[str, str]`: the toy pack's render of `graph` with the instance's
    seed, as `replay.py` calls it.
  - `build_toy_trials_run(runs_dir) -> RunPaths`: `build_toy_artifact_run(runs_dir)`, then `emit --format aeh`,
    then `smoke --run` (the replay only). `build_toy_artifact_run`'s default is unchanged.
- Produces: `tests/builders.py` `minimal_trial(**over)`, and `"trial"` in `test_validate.MINIMAL_BUILDERS`.

- [ ] **Step 1: Write the failing tests** in `test_harness_runs.py`, on `build_toy_trials_run`:
  - `test_a_run_folder_path_is_taken_alone` and `test_a_parent_folder_gives_its_run_folders_in_name_order`.
  - `test_a_path_with_no_run_folder_is_exit_2`, with the exact text.
  - `test_two_run_folders_with_one_name_are_exit_2_and_write_nothing` (Review Focus 3): `07-trials/` does not
    exist after.
  - `test_a_run_folder_name_that_is_not_safe_is_exit_2` (`bad name`).
  - `test_a_missing_collection_is_exit_2` and `test_a_collection_that_is_not_an_object_is_exit_2` (Review Focus
    5); nothing written.
  - `test_import_copies_the_files_the_judge_is_given`: the reference_a files of scn-plan land under
    `07-trials/t1/scn-plan/files/out/...` with equal bytes, and `trial.json` lists each with its sha256, in record
    order.
  - `test_modified_files_are_copied_and_pruned`: `_modified/notes.md` is kept; `_modified/hooksX.md` and
    `_modified/.work/a` are not.
  - `test_symlinks_and_fifos_are_skipped` (both, under `out/`).
  - `test_a_single_file_output_is_nested_as_the_harness_nests_it`: with `outputs=("report.md",)` and a file at
    `report.md/report.md`, the stored path is `report.md/report.md`.
  - `test_a_case_that_is_not_in_the_dataset_is_skipped_with_one_note` (two such folders, one note line).
  - `test_a_case_with_no_input_is_a_finding` (P4) and `test_a_changed_input_is_a_finding_and_not_imported` (C5).
  - `test_unlistable_makes_the_trial_unscorable`, `test_a_count_mismatch_makes_the_trial_unscorable`,
    `test_a_key_outside_the_case_folder_is_unscorable` (`../x`) (Review Focus 5), and
    `test_a_harness_error_makes_the_trial_unscorable` (`error_class: "provider"`) (P3), each with the exact
    `unscorable` text.
  - `test_a_timeout_is_not_unscorable`: `exit_code -1`, no `error`: `unscorable` is null (C6).
  - `test_a_second_import_replaces_the_trial` (Review Focus 3): a file that only the first import had is gone, and
    the note is printed.
  - `test_trial_json_validates`: every written `trial.json` passes `validate_artifact(path, "trial")`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.** No `yaml` import: `input.yaml` is compared as bytes.
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_harness_runs.py tests/unit/test_validate.py
  tests/unit/test_schemas_instance.py tests/unit/test_validate_registry.py`. Expected: PASS.
- [ ] **Step 5: Docs.** artifacts.md: a `## trial` section (the layout of `07-trials/`, `trial.json`, what makes a
  trial unscorable). cli.md is updated in Task 5, when the flag exists.
- [ ] **Step 6: Commit** — `feat(smoke): Import harness run folders as trials`.

---

### Task 5: Scoring the trials, the report and the failure list

**Files:**
- Create: `src/rubrica/trials.py`, `src/rubrica/schema/trials-0.1.json`
- Modify: `src/rubrica/cli.py` (smoke :467-477, `_smoke` :763-802), `src/rubrica/replay.py` (the stale-case skip
  :146-157, the return at :166-167), `src/rubrica/validate.py`, `tests/builders.py`
- Test: `tests/unit/test_trials.py` (new), `tests/unit/test_replay.py`, `tests/unit/test_smoke_run.py`

**Interfaces:**
- Produces: `smoke --runs PATH` (`action="append"`). On a run with no dataset case it is `UsageError("--runs needs
  the cases of 06-dataset; run rubrica emit --run {root} --format aeh first")`.
- Produces: `_smoke` order (P10, P12):
  1. `harness_runs.plan_import(run, args.runs)` when `--runs` is given (exit 2 here);
  2. `replay.preflight(run)`: the replay's exit-2 checks, moved out of `replay_run` (carry 3);
  3. `smoke_run` when `06-suite/` has packages, unchanged;
  4. when `06-dataset/` has cases: `trials.smoke_dataset(run, plan) -> list[Finding]`.
- Produces in `trials.py`:
  - `smoke_dataset(run, plan)`:
    - when `refs.check_dataset(run)` has findings, it removes `07-replay.json`, `07-trials.json` and
      `07-failures.md`, prints "note: nothing was replayed, imported or scored, because 06-dataset is out of date",
      and returns those findings (P12);
    - otherwise it runs `replay_run(run)`, then `harness_runs.write_import(run, plan)` (when there is a plan), then
      `score_trials(run)`, and returns all their findings.
  - `score_trials(run) -> list[Finding]`:
    - no stored trial: it removes `07-trials.json` and `07-failures.md` if present, and returns `[]` (P14);
    - per dataset case, sorted, its stored trials, sorted by id. A trial is null with its reason when its
      `trial.json` is unreadable or invalid, when `unscorable` is set, when its `input_sha256` is not the current
      input ("trial {tid} of {sid} answered an earlier input.yaml; run the case again and import it"), or when a
      stored file's sha256 changed ("the stored files of trial {tid} of {sid} changed since import; import it
      again") (P13);
    - the others go in one `judge_child.run_judge` call per case (P11). Each item is `{"name": tid, "outputs":
      {"files": record, "annotations": <the case's annotations.yaml, read as JSON>}}`. The record decodes each
      stored file with `read_text(encoding="utf-8")`; a `UnicodeDecodeError` gives `{"_binary": True, "path": <abs
      stored path>, "name": <file name>}`;
    - an error item is null: "the shipped judge raised for trial {tid}: {error}" (carry 20: it is listed and
      counted, never dropped);
    - a whole-case failure makes every judged trial of the case null, with `failure_message(f, "so no trial of
      {sid} was judged")`, and gives one finding on `06-dataset/cases/{sid}`;
    - stored trials of a case not in the dataset give "note: {n} stored trial(s) of {sid} are left out: it is not
      a case of 06-dataset" (P17);
    - it writes `07-trials.json`, then `07-failures.md`, each atomically;
    - findings: one per null trial, on `07-trials/{tid}/{sid}/trial.json`, pointer `""`: "trial {tid} of {sid}
      has no score: {reason}" (P15).
  - `cause_id(kind, key) -> str` (P2).
  - `causes_of(breakdown) -> list[tuple[str, dict]]`, the P1 rule, in P16 order.
  - `task_summary(values: list[float | None]) -> dict`: `{"scored", "unscored", "mean", "pass_k"}`. `mean` is
    `round(sum / scored, 6)`, or null when none is scored. `pass_k` is true only when there is at least one
    trial, none is null, and every value is 1.0.
  - `render_failures(report: dict) -> str` (C11), the format below.
- Produces: `07-trials.json`, kind `trials`:
  - `schema_version` "0.1", `run_id`, `dataset_index_sha256`;
  - `judge_sha256`: `{name: sha256}` for every file in `06-dataset/judge/`;
  - `tasks`: one per dataset case, `{"scenario_id", "trials", "scored", "unscored", "mean", "pass_k", "causes"}`;
  - a trial: `{"trial_id", "exit_code", "value", "error", "causes": [cause ids]}`. `value` is a number or null,
    and `error` is null exactly when `value` is not;
  - a cause: `{"id", "kind", "key", "trials": [...]}`. An assertion cause also has `polarity`, `weight` and
    `rationale`. Its `trials` items are, by kind: `{"trial_id", "problems"}`; `{"trial_id", "records", "amount",
    "messages"}`; `{"trial_id", "detail", "selected"}`.
- Produces: `07-failures.md`, from `render_failures`:

  ```text
  # Failure list

  Run {run_id}. Written by rubrica smoke from 07-trials.json. Do not edit it.

  ## {sid}

  {n} trial(s): {scored} scored, {unscored} not scored. Mean {mean}. pass^{n}: {yes|no}.

  | Trial | Exit code | Score |
  | --- | --- | --- |
  | {tid} | {exit_code} | {value, or "not scored: " + error} |

  ### {cause id}

  {kind line}. Trials: {tid, tid}.

  - {tid}: {details}
  ```

  - Numbers use `format(x, "g")`, and a missing mean is "none".
  - The kind line is "Incomplete run", "Validity penalty for the rule {rule}", or "Required assertion that did not
    hold, weight {w}" / "Forbidden assertion that held, weight {w}", then the rationale on its own line.
  - Details: the problems joined with "; "; "records {ids}, amount {a}: {messages}"; "{detail}; selected {key}:
    {ids}; ...".
  - A task with no cause says "No cause: every scored trial is 1."; a task with no trial says "No trial imported:
    run the case with the harness and import it.".
- Produces: the kind `trials` in `ARTIFACT_SCHEMAS`, and `minimal_trials` in builders.py. `STAGE_ARTIFACTS`
  does not change in this task: Task 6 adds the kind there together with the rule for when it is owed, so `validate
  --stage smoke` never asks for a report a run cannot have.

- [ ] **Step 1: Write the failing tests** in `test_trials.py`, on `build_toy_trials_run`, with run folders made by
  `write_harness_run`:
  - `test_scores_and_causes_of_three_trials`. scn-plan:
    - `t1` reference_a, exit 0, gives 1.0;
    - `t2` only i1 north and the summary, exit 0, gives 0.666667, causes `["assertion:r-south"]`;
    - `t3` no files, exit -1, gives 0.0, causes `["incomplete"]`.
    - The task has scored 3, unscored 0, mean 0.555556, pass_k false.
    - Its causes are `incomplete` (trials [t3], problems ["no summary"]), then `assertion:r-south` (trials [t2],
      polarity required, weight 1.0).
    - scn-quiet `t1` reference_a gives 1.0, pass_k true, causes [].
  - `test_a_validity_cause_names_rule_records_and_amount`: `t4` with i1 `needs: ghost` gives 0.9, and the cause
    `validity:dangling` lists `{"trial_id": "t4", "records": ["i1"], "amount": 0.1, ...}`.
  - `test_a_forbidden_cause_is_listed`: north, south and east builds give 0.0, with causes `validity:vocabulary`
    (records ["i3"], amount 0.1), `assertion:r-areas` and `assertion:f-elsewhere` (polarity forbidden), in that
    order.
  - `test_a_timed_out_trial_is_scored_and_shows_its_exit_code` (Review Focus 1): exit -1 with i1 only, no
    summary: 0.0, `incomplete`, and "| t5 | -1 | 0 |" in `07-failures.md`.
  - `test_a_binary_output_scores_zero_with_the_reason` and `test_crlf_output_scores_as_lf` (Review Focus 2).
  - `test_an_unscorable_trial_is_null_and_a_finding`: exit 1, and stdout has "trial t6 of scn-plan has no score:
    collection.json lists paths ...".
  - `test_a_case_with_no_trial_is_listed_with_none`: `trials: []`, mean null, pass_k false.
  - `test_rescoring_without_runs_gives_the_same_bytes`: a second `smoke --run` writes identical `07-trials.json` and
    `07-failures.md`.
  - `test_a_judge_that_raises_for_one_trial_makes_only_it_null`, `test_a_hanging_judge_makes_the_case_null` (one
    finding on the case), `test_a_result_with_no_breakdown_makes_the_trials_null`.
  - `test_a_stale_dataset_scores_nothing_and_removes_old_reports` (Review Focus 4): after a calibration verdict
    goes out of date, `smoke --run --runs ...` exits 1 with check_dataset's findings. `07-replay.json`,
    `07-trials.json` and `07-failures.md` are gone, and `07-trials/` gets no new trial.
  - `test_replay_preconditions_are_checked_before_packages_run` (carry 3): on a mixed run with an unusable pack,
    exit 2 and no `07-report.json`.
  - `test_tool_only_smoke_is_unchanged`: the existing smoke tests pass, and `07-report.json` bytes equal a pinned
    run from before this task.
  - `test_render_failures_is_deterministic_and_matches_the_template` (pins the full text for the three-trial
    case).
  - `test_trials_report_validates` against `trials-0.1.json`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_trials.py tests/unit/test_harness_runs.py
  tests/unit/test_replay.py tests/unit/test_smoke_run.py tests/unit/test_smoke_subprocess.py
  tests/unit/test_validate.py tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.**
  - cli.md `### rubrica smoke`: `--runs`, what a PATH may be, the import rules, re-scoring, the whole-dataset
    rule, the findings and exit codes. Carry 59: replace the hard-coded "120 seconds" with "the verifier timeout
    (`emit_harbor.VERIFIER_TIMEOUT_SEC`)"; add the malformed-verdict and unreadable-`annotations.yaml` findings and
    the exit-2 refusals to the list; reflow the 9-character line.
  - artifacts.md: `## trials` (the report's shape) and the failure list's file.
  - limitations.md: new entries. (1) "Smoke reads output files as UTF-8"; the harness reads them in the
    locale's encoding, which agrees on a UTF-8 locale only. (2) "A replaced trial leaves no record", P7. (3)
    "Trials are files, not transcripts": the judge sees only the files, as in the harness.
- [ ] **Step 6: Commit** — `feat(smoke): Score imported trials and write the failure list`.

---

### Task 6: check-refs and validate for the trials, and the replay's `ok`

**Files:**
- Modify: `src/rubrica/validate.py` (`STAGE_ARTIFACTS` :149, `_owes_none` :732), `src/rubrica/refs.py`
  (`check_replay` :8383, `check_all` :8464)
- Test: `tests/unit/test_refs_trials.py` (new), `tests/unit/test_refs_dataset.py`, `tests/unit/test_validate.py`

**Interfaces:**
- Produces: `STAGE_ARTIFACTS["smoke"] = ("report", "replay", "trials", "trial")`. validate's path lookup for
  `trial` gives every stored `trial.json` (`run.stored_trials()`). The per-output rule for smoke (carry 18):
  - `report` is owed exactly when `06-suite/` has a package;
  - `replay` is owed exactly when `06-dataset/` has a case;
  - `trials` and `trial` are owed exactly when `07-trials/` holds a stored trial.
  - The emit half stays as it is (Corrections 7).
- Produces: `refs.check_trials(run) -> list[Finding]`. It runs when `07-trials.json` exists or a trial is stored.
  Each finding is on `07-trials.json` unless it says otherwise:
  1. a stored trial and no report: "07-trials/ holds imported trials, but 07-trials.json does not exist; run
     rubrica smoke --run {root}";
  2. unreadable or invalid: "{why}; run rubrica smoke again" (then stop);
  3. `run_id` not the manifest's;
  4. `dataset_index_sha256` or `judge_sha256` not the current one: "07-trials.json scored an older 06-dataset;
     run rubrica smoke again";
  5. a dataset case with no task entry, or a task entry that is not a case (both ways);
  6. a task's listed trials not equal to its stored trials (both ways);
  7. `scored`, `unscored`, `mean` or `pass_k` not equal to `trials.task_summary` of its values;
  8. a trial's `causes` not equal to the causes that list it;
  9. `07-failures.md` missing, or its bytes not equal to `render_failures(report)`: "07-failures.md does not match
     07-trials.json; run rubrica smoke again".
- Produces: `refs.check_stored_trials(run) -> list[Finding]`: on each `trial.json` whose input or stored files no
  longer match, P13's two texts. It is separate from `check_trials`, because `rubrica rule` needs a sound report
  (rules 1-9) but must still work while a stale trial waits to be run again.
- Produces: `check_replay` rule 6 (C13, carry 19): each probe with `ok: false` is a finding on `07-replay.json`:
  "the replay of {sid}'s probe {name} is not ok: the shipped judge or the pack's round trip disagrees with
  Rubrica's scorer; fix it, then run rubrica smoke again". The other five rules are unchanged.
- Produces: `refs.replay_differences(run)`, the rule-6 findings alone, for Task 8.
- `check_all` appends `check_trials` and `check_stored_trials` after `check_replay`.

- [ ] **Step 1: Write the failing tests**, on the toy trials run with the three trials of Task 5. Write one test
  per rule above, and one per `check_stored_trials` text. Each corrupts the one thing, asserts the exact message
  and path, and asserts that the clean run gives no finding. Also:
  - `test_validate_stage_smoke_on_a_dataset_only_run_with_trials_is_clean`;
  - `test_validate_owes_trials_only_when_a_trial_is_stored`;
  - `test_validate_owes_the_replay_on_a_mixed_run_that_has_only_a_report` (carry 18: a mixed run with only
    `07-report.json` gives "smoke produced no replay artifact");
  - `test_a_replay_with_ok_false_is_a_finding`. This edits the judge to halve one probe's score, then runs smoke.
    `07-replay.json` has `ok: false`, and check-refs gives one finding per probe that is not ok.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_refs_trials.py tests/unit/test_refs_dataset.py
  tests/unit/test_replay.py tests/unit/test_validate.py tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.** cli.md `### rubrica check-refs` and `### rubrica validate`: the new checks and the smoke
  rule. artifacts.md `## trials`: what check-refs holds it to.
- [ ] **Step 6: Commit** — `feat(refs): Check the trials report and the replay's ok`.

---

### Task 7: `rubrica rule` and `07-rulings.json`

**Files:**
- Create: `src/rubrica/rulings.py`, `src/rubrica/schema/rulings-0.1.json`
- Modify: `src/rubrica/cli.py`, `src/rubrica/manifest.py`, `src/rubrica/repack.py` (`_checked_reason`
  :139-157), `src/rubrica/validate.py` (a named constant `HUMAN_RUN_KINDS = frozenset({"waivers", "rulings"})`, as
  the comment at :111 asks), `tests/builders.py`
- Test: `tests/unit/test_rulings.py` (new), `tests/unit/test_repack.py`, `tests/unit/test_validate.py`

**Interfaces:**
- Produces: `manifest.checked_line(text: str, what: str) -> str` (P21). It raises `UsageError` with "{what} cannot
  be empty", "{what} cannot contain a line break; decisions.md is one line per entry", or "{what} is not valid
  UTF-8; decisions.md is a UTF-8 file". repack calls it with `what="repack's reason (--reason)"`, so repack's
  texts do not change. set_limit, decide and waivers keep their own checks, because their texts differ in where
  they name the flag.
- Produces: `rulings-0.1.json`, kind `rulings`: `{"schema_version": "0.1", "run_id", "rulings": [{"scenario_id",
  "cause_id", "ruling": "agent_error" | "task_defect" | "pack_defect", "reason", "recorded_at", "pack_sha256"}]}`.
  `pack_sha256` is a sha256 for a pack_defect and null otherwise. The `cause_id` pattern is
  `\A(incomplete|(validity|assertion):[^\n\r]+)\Z`.
- Produces in `rulings.py`:
  - `RULINGS = ("agent_error", "task_defect", "pack_defect")`;
  - `load(run) -> list[dict]`: `[]` when the file is absent; a malformed file raises `UsageError` naming it (exit
    2), as `waivers.load` does;
  - `in_force(entries) -> dict[tuple[str, str], dict]`: the last entry for each (scenario, cause);
  - `task_defect_ids(run) -> list[str]`: sorted scenario ids with a task_defect in force on any cause. It reads
    the rulings file alone, not the report (P22);
  - `pack_digest(run) -> str` (P29);
  - `record(run, sid, cause, ruling, reason) -> str`.
- `record` refuses (exit 2):
  - when `07-trials.json` is missing, or `refs.check_trials(run)` has a finding: "07-trials.json is missing or
    out of date; run rubrica smoke --run {root} first" (P20);
  - a scenario with no task entry: "{sid} is not a case in 07-trials.json";
  - a cause the task does not have: "{sid} has no cause {cause} in 07-trials.json; its causes are {ids}";
  - a task_defect on a non-assertion cause: "a task_defect ruling must name an assertion cause; {cause} is an
    {kind} cause, which comes from the agent or the pack";
  - a bad reason, through `checked_line(reason, "rule's reason (--reason)")`.
- When it records, it writes the file with `write_json`, appends `- {stamp} ruled {sid} {cause} {ruling}:
  {reason}` to decisions.md, and prints "recorded: {sid} {cause} {ruling}".
- Produces: `rubrica rule --run DIR --scenario SID --cause ID --ruling {agent_error,task_defect,pack_defect}
  --reason TEXT`.

- [ ] **Step 1: Write the failing tests** in `test_rulings.py`, on the toy trials run:
  - `test_rule_records_and_writes_a_decision_line`: the file has one entry, with `pack_sha256` null, and
    decisions.md ends with "ruled scn-plan assertion:r-south agent_error: the agent stopped early".
  - `test_the_latest_ruling_is_in_force`: agent_error, then task_defect on the same cause; `in_force` gives
    task_defect, and the file keeps both entries.
  - `test_a_pack_defect_records_the_pack_digest`: equal to `sha256(canonical_bytes(manifest["pack"]["files"]))`.
  - One test per refusal, each with exit 2, its exact text, and the file and decisions.md unchanged.
  - `test_a_malformed_rulings_file_is_exit_2` (the file is `[]`).
  - `test_the_decisions_line_is_not_a_gate_line`: the console's `_GATE_LINE` does not match it.
  - `test_repack_reason_texts_are_unchanged` (in test_repack.py).
  - In test_validate.py: `"rulings"` in `MINIMAL_BUILDERS`, and the root-key refusal test covers it.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_rulings.py tests/unit/test_repack.py
  tests/unit/test_validate.py tests/unit/test_schemas_instance.py tests/unit/test_docs_accuracy.py`. Expected:
  PASS.
- [ ] **Step 5: Docs.** cli.md: a `### rubrica rule` section (flags, the three rulings, the refusals, the
  decisions line). artifacts.md: `## rulings`. glossary.md: "trial", "cause", "ruling", "failure list" (check that
  no entry already uses another meaning).
- [ ] **Step 6: Commit** — `feat(rule): Record a human ruling on each cause of a failed trial`.

---

### Task 8: The gate-4 rules in check-refs

**Files:**
- Modify: `src/rubrica/refs.py`
- Test: `tests/unit/test_refs_rulings.py` (new)

**Interfaces:**
- Produces: `refs.check_rulings(run) -> list[Finding]`. It runs only when `07-trials.json` exists (C13) and is
  readable, and `rulings.load` may raise (exit 2).
  1. An active artifact scenario with no stored trial (C13, C18), on `07-trials.json`. With a dataset case:
     "the artifact task {sid} has no imported trial; run its case with the harness and import it with rubrica
     smoke --runs". With no case: "the artifact task {sid} has no case in 06-dataset and no trial; run rubrica
     emit --run {root} --format aeh, then run its case with the harness and import it".
  2. A null trial, on its `trial.json`: "trial {tid} of {sid} has no score: {error}".
  3. A cause with no ruling in force, on `07-trials.json`, pointer `/tasks/{i}/causes/{j}`: "the cause {cause} of
     {sid} has no ruling; rule it with rubrica rule --run {root} --scenario {sid} --cause {cause} --ruling
     agent_error|task_defect|pack_defect --reason TEXT".
  4. A task_defect in force on a cause that is not an assertion cause, on `07-rulings.json`, pointer
     `/rulings/{i}`: the text from Task 7.
  5. A pack_defect in force on a cause in the report (P18), on `07-rulings.json`. When `pack_sha256` equals the
     current digest: "{sid} {cause} is ruled a pack defect; fix the pack with rubrica repack, then run rubrica
     calibrate, rubrica emit --format aeh and rubrica smoke". When it differs: "{sid} {cause} was ruled a pack
     defect, and it is still found after the pack changed; rule it again".
  6. A task_defect in force on a scenario that is still active, on `07-rulings.json`: "{sid} is ruled a task
     defect ({cause}); remove it: dispatch rb-score with RUBRICA_REJECT={sid}, then propose-seal and score-seal,
     then rubrica emit --format aeh and rubrica smoke".
  - A ruling whose cause is not in the report is ignored (P19).
- Rule 2's path and text are the same as smoke's null-trial finding (Task 5), on purpose (P26).
- Produces: `refs.gate_4_findings(run) -> list[Finding]` = `replay_differences(run) + check_trials(run) +
  check_stored_trials(run) + check_rulings(run)`, with no repeats. The brief and the console use it.
  `check_all` appends `check_rulings` after `check_stored_trials`.

- [ ] **Step 1: Write the failing tests:** one per rule. Each asserts the exact text, path and pointer, and that
  the rule is silent when it should be:
  - no `07-trials.json`: no rule fires (C13);
  - a ruling in force on each cause: no rule 3 finding;
  - a pack_defect after a repack that removed the cause: no finding (P19);
  - the same after a repack that kept it: the "rule it again" text (P18).
  - Also `test_gate_4_findings_holds_the_replay_ok_rule` and `test_check_all_includes_the_gate_4_rules`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.** `active artifact scenario` means `status == "active"` and
  `scenario_binding_kind(...) == "artifact"`, as check_dataset reads them.
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_refs_rulings.py tests/unit/test_refs_trials.py
  tests/unit/test_rulings.py tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.** cli.md `### rubrica check-refs`: the gate-4 rules, and that they fire only once
  `07-trials.json` exists.
- [ ] **Step 6: Commit** — `feat(refs): Hold gate 4 to imported trials and a ruling on every cause`.

---

### Task 9: Gate 4 in the brief, and the README diagram

**Files:**
- Modify: `src/rubrica/brief.py` (`GATES` :202, `gate_brief` :292, the docstring :1, `CALIBRATION_NOT_RUN` :278,
  `_gate_3` :2093), `scripts/render-readme-diagram.py` (`PHASES` :70-161, `gate` :393, `W` :193, `PLATE_OUT_X`
  :204, the description :461), `README.md` (the diagram and its alt text), and the committed render
- Test: `tests/unit/test_brief.py`, `tests/unit/test_docs_accuracy.py`

**Interfaces:**
- Produces: `brief.GATES = (0, 1, 2, 3, 4)`, and the docstring says "all five human gates".
- Produces: `_gate_4(run) -> str`:
  - on a run with no artifact scenario: "This run has no artifact task, so it has no gate 4." (P24);
  - with no `07-trials.json`: "No real runs are imported yet. Gate 4 needs the harness to run each case of
    06-dataset/, then rubrica smoke --run {root} --runs <their folders>.";
  - otherwise four parts, in this order:
    - the failure list (`render_failures` of the report), as it is;
    - "Rulings in force", one line per cause: "{sid} {cause}: {ruling}: {reason}", or "{sid} {cause}: no ruling";
    - "Tasks that need real runs", the rule-1 tasks (C18), each with its message;
    - "Open gate-4 findings", each `gate_4_findings` line, or "None.".
  - It ends with the `rubrica rule` usage line, and "Gate 4 passes with a decisions.md line, when the open
    findings are none."
- Fixed on the way:
  - `CALIBRATION_NOT_RUN` says "05-calibration/ is not a directory", as cli.md already does (carry 22);
  - test_brief.py gains a malformed verdict in gate 3's calibration block, and a test that reaches its `#pointer`
    branch (carry 23).
- Produces: the README diagram marks gate 4 after the compile phase:
  - `PHASES[-1]["gate"] = 4`;
  - the last gap is `GCONN` when the last phase has a gate, `CONN` otherwise;
  - `gate()` connects to `PLATE_OUT_X` for the last phase;
  - `W` grows by `GCONN - CONN` (24);
  - the description and the README alt text say "A numbered marker after a phase is a gate";
  - the `CAPTIONS` comment's number is updated.

- [ ] **Step 1: Write the failing tests** (test_brief.py):
  - `test_gates_include_4`;
  - `test_gate_4_on_a_tool_run_says_there_is_none`;
  - `test_gate_4_with_no_trials_says_to_import`;
  - `test_gate_4_shows_the_failure_list_rulings_and_findings`: on the three-trial toy run with one ruling, the
    output holds `render_failures(...)` as it is, "scn-plan assertion:r-south: agent_error: ...", "scn-plan
    incomplete: no ruling", and the rule-3 finding line;
  - `test_gate_4_lists_a_task_that_needs_real_runs` (C18: a scenario made active with no trial);
  - `test_gate_4_with_nothing_open_says_none`;
  - the two carry tests above.
  - test_docs_accuracy's README gate test then passes only with the diagram change.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement**, then run `scripts/render-readme-diagram.py` and commit the render it writes.
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_brief.py tests/unit/test_brief_waivers.py
  tests/unit/test_docs_accuracy.py console/tests/test_console_server.py`. Expected: PASS. The console now links a
  "Gate 4" page. Approving it still says "this run has no gate 4" until Task 13.
- [ ] **Step 5: Docs.** cli.md `### rubrica gate-brief`: gate 4, and the gate-3 line fix. cli.md's 45-character
  line in the gate-3 block is reflowed (carry 60).
- [ ] **Step 6: Commit** — `feat(brief): Add gate 4, the failure list and its rulings`.

---

### Task 10: Removing a task ruled a task defect

**Files:**
- Modify:
  - `src/rubrica/schema/scenarios-0.1.json` (the `rejected_reason` enum);
  - `src/rubrica/schema/coverage-0.1.json` (`$defs/hole/reason`);
  - `src/rubrica/rounds.py` (`_HOLE_REASONS` :579);
  - `src/rubrica/refs.py` (beside `_failed_calibration_findings` :7641, called at :7179);
  - `scripts/dispatch-stage.sh` (the REJECT block :780-866, the prompt :907-926);
  - `src/rubrica/skills/rb-score/SKILL.md` (the notice paragraph :84-90, Method step 3 :361-372, the reason list
    :205, the hole reasons :488-516);
  - `src/rubrica/skills/rb-propose/SKILL.md` (its hole-reason text).
- Test:
  - `tests/unit/test_refs_task_defect.py` (new);
  - `tests/unit/test_dispatch_harness.py`, `tests/unit/test_rounds.py` (:2388-2398, :2468);
  - `tests/unit/test_skills_score.py` (:200-230, :883-899), `tests/unit/test_skills_propose.py`;
  - `tests/unit/test_schemas_planning.py`.

**Interfaces:**
- Produces: `rejected_reason` gains `task_defect`. score-part's `$ref` picks it up.
- Produces: the hole `reason` enum and `rounds._HOLE_REASONS` gain `task_defect` (C17). `closable_holes` keeps only
  `not_yet_attempted`, so the new reason is not closable, with no code change.
- Produces: `refs._task_defect_findings(run, world, scenarios)` (P22). A scenario rejected as `task_defect` with
  no task_defect ruling in force: "scenario {sid} is rejected as task_defect, but 07-rulings.json has no
  task_defect ruling in force for it; that reason records a gate-4 ruling", at `/scenarios/{i}/rejected_reason`.
  A scenario that is not artifact-bound gets "... but it is not an artifact scenario".
- Produces in dispatch-stage.sh, in the `accept` branch, after the calibration check:
  - when the state is `pass` or `none`, and `07-rulings.json` has a task_defect in force for the scenario
    (`jq --arg sid "$sid" '[.rulings | group_by([.scenario_id, .cause_id])[] | last | select(.ruling ==
    "task_defect" and .scenario_id == $sid)]'`; jq's `group_by` is a stable sort, so `last` is the latest entry),
    the scenario goes into `TASK_DEFECT_BLOCK`, as "{sid}, quoted verbatim from {rulings path}:" and those
    entries;
  - a `07-rulings.json` that jq cannot read is one stderr line and exit 2, as the calibration check does;
  - otherwise the existing "would invent one" exit 2.
  - The prompt block's heading: "The following scenarios were ruled task defects at gate 4. The reason to record
    for each is `task_defect`. For each, the rulings in force:".
- Produces in rb-score's SKILL.md:
  - a third notice, the task_defect notice, with its fixed reason, ruled in Method step 3 like the calibration
    notice;
  - `task_defect` in the `rejected_reason` list;
  - a fifth hole reason, `task_defect`: the cell's only task was removed at gate 4, and no later round closes it.
  - The "four values" wording becomes "five values".
- Produces in rb-propose's SKILL.md: `task_defect` named among the reasons it does not propose against (Corrections
  1).
- Then emit and smoke again. No new code: check_dataset names the removed case, and Task 5's smoke re-scores the
  rest. Task 13 and Task 15 chain the steps.

- [ ] **Step 1: Write the failing tests:**
  - `test_refs_task_defect.py`:
    - `test_a_task_defect_rejection_with_a_ruling_is_clean`;
    - `test_a_task_defect_rejection_with_no_ruling_is_a_finding`, with the exact text and pointer;
    - `test_a_task_defect_rejection_of_a_tool_scenario_is_a_finding`.
  - `test_the_removal_path_on_the_toy_run` (an integration test with no model call):
    - rule `scn-plan assertion:r-south task_defect`;
    - write the rejection and a hole with reason `task_defect` for scn-plan's cell into the round's score part,
      as tests/toy_artifact.py writes the parts it builds;
    - run `propose-seal` and `score-seal`: the hole reaches the sealed coverage, and the P22 rule is silent;
    - check-refs then names the dataset case as stale;
    - run `emit --format aeh`: `06-dataset/cases/scn-plan` is gone;
    - run `smoke --run`: `07-trials.json` lists scn-quiet only, with the note for scn-plan's stored trials;
    - check-refs has no gate-4 finding about scn-plan.
  - test_dispatch_harness.py (print-settings mode, nothing dispatched):
    - `test_a_task_defect_notice_quotes_the_rulings_in_force`: the prompt file holds the heading and the entries;
    - `test_a_reject_of_an_accepted_scenario_with_no_ruling_is_still_exit_2`, with the "would invent one" text;
    - `test_a_task_defect_notice_ignores_an_overruled_entry` (task_defect, then agent_error, on the same cause:
      exit 2).
  - test_rounds.py: the enum equality test still passes, and the loop at :2468 covers `task_defect`.
  - test_skills_score.py: the one-block tests now need five reasons, and `test_it_lists_every_rejected_reason`
    needs `task_defect`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_refs_task_defect.py tests/unit/test_dispatch_harness.py
  tests/unit/test_rounds.py tests/unit/test_skills_score.py tests/unit/test_skills_propose.py
  tests/unit/test_schemas_planning.py tests/unit/test_refs_planning.py tests/unit/test_docs_accuracy.py`.
  Expected: PASS.
- [ ] **Step 5: Docs.**
  - invoking-rubrica.md: the `RUBRICA_REJECT` row (:444) and the paragraph near :475 gain the task_defect notice.
  - artifacts.md: the `rejected_reason` and hole reason lists. glossary.md: the hole reasons, if listed.
  - pipeline.md: score's reads, if it lists `07-rulings.json` for the notice. The notice is built by the script,
    so rb-score's `reads` does not change.
- [ ] **Step 6: Commit** — `feat(score): Remove a task ruled a task defect at gate 4`.

---

### Task 11: The pack_defect path, and repack's carries

**Files:**
- Modify: `src/rubrica/repack.py` (:101, :105, :246-251, :254-269)
- Test: `tests/unit/test_repack.py`, `tests/unit/test_trials.py`

**Interfaces:**
- No new command. The path is: a pack_defect ruling; `rubrica repack`; `rubrica calibrate`; `rubrica emit
  --format aeh`; `rubrica smoke --run DIR`. Rule 5 of Task 8 then says "rule it again" for a cause still found, or
  nothing for a cause that is gone (P18, P19).
- Fixed on the way (carries 32-34):
  - when the first rename fails, the put-back message says that `00-pack/` still holds the new copy;
  - a failed cleanup of a `.00-pack.old.*.tmp` folder prints "note: could not remove {path}: {error}" on stderr,
    in place of `rmtree(ignore_errors=True)`;
  - after a rolled-back second rename, the error says "the run is unchanged" after the OSError text.

- [ ] **Step 1: Write the failing tests:**
  - `test_the_pack_defect_path_on_the_toy_run` (test_trials.py):
    - rule `scn-plan validity:dangling pack_defect`; check-refs gives the "fix the pack" text;
    - repack with a toy pack copy whose `dangling` penalty is 0, then calibrate, emit and smoke;
    - the cause is gone from `07-trials.json`, and check-refs gives no rule-5 finding.
  - `test_a_kept_cause_after_a_repack_must_be_ruled_again`: a repack that changes another file gives the "rule it
    again" text.
  - `test_a_trial_that_answered_an_older_input_is_stale` (Review Focus 4): a repack whose `render_input` changes
    scn-plan's `input.yaml`, then calibrate, emit and smoke. The trial is null with "answered an earlier
    input.yaml", and check-refs names it on its `trial.json`.
  - test_repack.py (carry 36):
    - a pack field with no `00-pack/`;
    - a `00-pack/` with no pack field;
    - the put-back failure message;
    - a blank `--pack`;
    - one test with notes in an order that differs from sorted order.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_repack.py tests/unit/test_trials.py
  tests/unit/test_refs_rulings.py tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.**
  - cli.md `### rubrica repack`: its use after a pack_defect ruling. The exit table says only repack's own
    `load_pack` refuses a module that does not import (carry 58).
  - rationale.md: why a pack defect stops gate 4 (one task's fix cannot correct the pack, and removing tasks one
    by one would hide it), and why a task defect is removed for now. No stage label: "a task ruled a task defect
    is removed".
- [ ] **Step 6: Commit** — `feat(refs): Stop gate 4 on a pack defect until the pack is fixed`.

---

### Task 12: The console's smoke step

**Files:**
- Modify:
  - `console/rubrica_console/jobs.py` (`Options` :738, `_smoke_needs_roster` :1106, `_execute_chain` :1355, `_op`
    smoke :1686);
  - `console/rubrica_console/pipeline.py` (`smoke_needs_roster` :301, the smoke step in `_late_steps`);
  - `console/rubrica_console/server.py` (`_opts` :248);
  - `console/rubrica_console/static/app.js` (`OP_TEXT` :659, the next card :827-837, `runStep` :912, `staticDetail`
    :962).
- Test: `console/tests/test_console_jobs.py`, `console/tests/test_console_pipeline.py`,
  `console/tests/test_console_server.py`

**Interfaces:**
- Produces: `Options.runs: tuple[str, ...] = ()`. `_opts` reads `runs` as a list of non-empty strings, or one
  string. Anything else is `ConsoleError("runs must be a list of folder paths")`.
- Produces: the smoke op is `["smoke", *rid, *agents, *("--runs", p for p in opts.runs)]`.
- Produces: `pipeline.smoke_needs_runs(run) -> bool`: `06-dataset/` has a case and `07-trials/` holds no trial.
- Produces: the smoke step is done when each output that is due exists:
  - `07-report.json` when `06-suite/` has a package;
  - `07-replay.json` when `06-dataset/` has a case;
  - `07-trials.json` when `06-dataset/` has a case.
  - Its reason is "needs an agents roster file", or "needs harness runs: run each case of 06-dataset/ with the
    harness, then give their folders here", or both.
- Produces: `_execute_chain` runs smoke once without runs when none are given, so the replay runs. When the step
  is still not done only because `07-trials.json` is missing, the chain stops with that reason, and the step is
  not FAILED.
- Produces in app.js:
  - a roster is asked for only when `smoke_needs_roster` is true (carry 38);
  - a "Harness run folders" input (one per line) when `smoke_needs_runs` is true or `06-dataset/` has a case;
  - OP_TEXT smoke shows `--agents ROSTER` only when a roster is due, and `--runs PATH` for each folder.
- Fixed on the way: a chain test that reaches smoke on a dataset-only run through `run_to_gate` (carry 44).

- [ ] **Step 1: Write the failing tests:**
  - `test_smoke_step_needs_trials_on_a_dataset_run`: after the replay only, the step is not done, with the runs
    reason.
  - `test_smoke_op_passes_each_runs_folder`.
  - `test_run_to_gate_on_a_dataset_only_run_runs_the_replay_and_stops_for_runs` (carry 44): the job ends with the
    runs reason, `07-replay.json` exists, and the step is not FAILED.
  - `test_opts_refuses_runs_that_are_not_strings`.
  - `test_smoke_needs_no_roster_on_a_dataset_only_run` (the server payload's step has no roster reason).
  - `test_every_op_has_op_text` (the existing test at test_console_pipeline.py:450) still passes.
  - `test_app_js_asks_for_a_roster_only_when_one_is_due`: a source-text check on `needsInput`, which now reads the
    step's reason, not `nxt.id === "smoke"`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q console/tests/test_console_jobs.py console/tests/test_console_pipeline.py
  console/tests/test_console_server.py tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.** `docs/guides/console.md`:
  - the smoke step asks for a roster only when `06-suite/` has packages (:115-120, carry 38);
  - the harness run folders input;
  - "at emit for example" becomes "from emit", since emit is the only step a chain can reach smoke from (:111-112,
    carry 64).
- [ ] **Step 6: Commit** — `feat(console): Import harness runs from the smoke step`.

---

### Task 13: The console's gate 4

**Files:**
- Modify:
  - `console/rubrica_console/pipeline.py` (`_GATE_LINE` :62, `_late_steps`, `steps` :1054-1060, a new
    `Gate4Lines`);
  - `console/rubrica_console/jobs.py` (`_gate` :1988, `_op`, `_calibrated_check_refs` :1718, `approve_gate` :2408,
    `gate_feedback` :2468, a new `rule`);
  - `console/rubrica_console/server.py` (`_post`, a `rule` route);
  - `console/rubrica_console/static/app.js` (`gatePanel` :1066, :1153, a rule form, OP_TEXT).
- Test: `console/tests/test_console_pipeline.py`, `console/tests/test_console_jobs.py`,
  `console/tests/test_console_server.py`

**Interfaces:**
- Produces: the three gate lists take gate 4 (C15):
  - `_GATE_LINE` matches `([0-4])`;
  - in `steps`, `inferred` stays for gates 1-3, and a gate-4 step is done only when gate 4 has an approval line;
  - `gate_feedback` checks `gate not in brief.GATES`, with "a gate is 0, 1, 2, 3 or 4".
- Produces: `_late_steps` adds, after smoke and only on a run with an artifact scenario (P24):
  - a FOLLOWUP step `task-defects`, "Remove the tasks ruled task defects" (P27). Its `done_on_disk` is true when no
    task_defect in force names an active scenario. Its recipe is `[{"op": "remove-task-defects", "round":
    latest_round}]`;
  - a GATE step `gate-4`, gate 4. `steps()` makes it READY only after the steps before it are done, and the smoke
    step is done only when `07-trials.json` exists (Task 12), so C14's rule holds.
- Produces: the `remove-task-defects` op runs, in order:
  - `_reject_via_score(job, run, sorted(set(rulings.task_defect_ids(run)) & active), op, opts)`;
  - `emit --run --format aeh`;
  - `validate --stage emit`;
  - `check-refs`;
  - `smoke --run` (a re-score, with no `--runs`).
- Produces: `pipeline.Gate4Lines(run)`, a `Container[str]` that reads `{str(f) for f in refs.gate_4_findings(run)}`
  the first time it is asked. `_gate` asks only after the command has run, so the set sees the files the command
  just wrote (P26). Every `_gate` call whose argv starts with `check-refs` or `smoke` adds it to `leave`. The
  smoke step's own op does too, so a null trial does not fail the smoke step: it is shown at gate 4, whose approve
  guard refuses it.
- Produces (carry 29): the instantiate step's and the calibrate step's check-refs also leave "instance {sid} has no
  verdict" for the members the step itself just instantiated, until challenge runs.
- Produces: `approve_gate(name, 4, note)` refuses with `ConsoleError("gate 4 has open findings: run rubrica
  check-refs to list them")` while `refs.gate_4_findings(run)` is not empty.
- Produces: `Console.rule(name, scenario, cause, ruling, reason) -> Job`, through `_human(name, f"Rule {scenario}
  {cause}", [["rule", *rid, "--scenario", scenario, "--cause", cause, "--ruling", ruling, "--reason", reason]])`.
  The route is `POST /api/runs/<name>/rule`, with body `{scenario, cause, ruling, reason}`, each a string.
- Produces in app.js:
  - the waive and set-limit forms only when `g >= 1 && g <= 3`;
  - on the gate-4 panel, a "Rule a cause" form with a scenario select, a cause select (from `07-trials.json`'s
    causes), the three rulings, and a reason;
  - OP_TEXT for `remove-task-defects`.

- [ ] **Step 1: Write the failing tests:**
  - test_console_pipeline.py:
    - `test_gate_line_reads_gate_4`;
    - `test_gate_4_step_only_on_an_artifact_run`;
    - `test_gate_4_is_ready_only_with_a_trials_report`;
    - `test_gate_4_is_never_inferred`;
    - `test_task_defects_step_is_ready_when_a_ruled_task_is_active`;
    - `test_app_js_shows_waive_and_limit_only_for_gates_1_to_3` (a source-text check, as at :450).
  - test_console_jobs.py:
    - `test_approve_gate_4_refuses_with_open_findings`;
    - `test_approve_gate_4_writes_the_decision_line` (all causes ruled agent_error);
    - `test_rule_records_through_the_cli`;
    - `test_remove_task_defects_runs_score_seals_emit_and_smoke`. It uses the stub dispatch the console tests use,
      and asserts the argv list in order and `RUBRICA_REJECT=scn-plan` on the score dispatch;
    - `test_check_refs_leaves_gate_4_lines` (a calibrate step on a run that has `07-trials.json` with an open
      cause does not fail);
    - `test_smoke_step_with_a_null_trial_is_done_and_gate_4_refuses` (the line is left at smoke, and the approve
      guard names it);
    - `test_smoke_step_with_a_whole_case_judge_failure_fails` (that line is not a gate-4 line);
    - `test_instantiate_step_leaves_no_verdict_lines_for_its_own_members` and
      `test_calibrate_step_leaves_the_unaccepted_half` (carries 29, 43);
    - `test_gate_feedback_accepts_gate_4`.
  - test_console_server.py: `test_rule_route_refuses_a_list_reason` and `test_gate_4_page_lists_its_link`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q console/tests/test_console_pipeline.py console/tests/test_console_jobs.py
  console/tests/test_console_server.py tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.** `docs/guides/console.md`: gate 4 (when it shows, the rule form, the removal step, why
  there is no waive panel, and that an approval stays done after a later import (P28)). limitations.md: the P28
  entry.
- [ ] **Step 6: Commit** — `feat(console): Hold gate 4 and remove the tasks ruled task defects`.

---

### Task 14: The console's calibrate carries

**Files:**
- Modify: `console/rubrica_console/pipeline.py` (:377-382, :432, :880, :975), `console/rubrica_console/jobs.py`
  (`_calibrate` :1828-1853, :1745)
- Test: `console/tests/test_console_pipeline.py`, `console/tests/test_console_jobs.py`

**Interfaces:**
- The calibrate steps take their `phase` from `_late_steps` (carry 39).
- A malformed old verdict beside an instance that calibrate cannot read counts as unwritten, so its member is named
  (carry 40).
- When calibrate could read no instance, its stderr cause is added to the findings file beside validate's lines
  (carry 41).
- The calibrate op is added only when `_has_artifact_scenario(world, listed)` is also true (carry 42).

- [ ] **Step 1: Write the failing tests:** one per carry:
  - `test_calibrate_steps_take_the_late_phase`;
  - `test_a_malformed_old_verdict_names_its_member`;
  - `test_calibrate_failure_cause_reaches_the_findings_file`;
  - `test_a_hand_made_calibration_folder_on_a_tool_run_adds_no_op`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q console/tests/test_console_pipeline.py console/tests/test_console_jobs.py`.
  Expected: PASS.
- [ ] **Step 5: Docs.** None beyond docstrings. console.md has no text on these.
- [ ] **Step 6: Commit** — `fix(console): Name the calibrate step's members and causes`.

---

### Task 15: rb-orchestrate learns real runs and gate 4

**Files:**
- Modify: `src/rubrica/skills/rb-orchestrate/SKILL.md`:
  - the description (frontmatter);
  - Contract `reads` (:30-33);
  - A7 (:540-558);
  - B11 (:1062-1120);
  - a new B12;
  - the branch table (:1122-1153);
  - Invariant 10, refusal 5;
  - the short lines at :105 and :426 (carries 52, 48).
- Test: `tests/unit/test_skills_orchestrate.py`

**Interfaces:**
- The description says "hold every human gate" in place of "hold ... the three human gates", so it names no
  count that can grow.
- `reads` gains `report`, `replay_report`, `trials_report` and `rulings`. These are RunPaths names, as
  `skills.check_contract` requires, for `07-report.json`, `07-replay.json`, `07-trials.json` and `07-rulings.json`
  (the unrouted carry: B11 asks it to report smoke's result).
- A7: gate 4 is at B12. `--no-gate` skips gates 1-3 only (P25).
- B11: when `06-dataset/` has a case, smoke runs the replay only. Then stop and tell the operator what to run
  outside Rubrica: each case of `06-dataset/` with the harness, N trials each, each trial with its own run id;
  then `rubrica smoke --run <run> --runs <their folders>`. On resume, run that command.
- B12, gate 4:
  - present `rubrica gate-brief --run <run> --gate 4`, and stop;
  - the human rules with `rubrica rule`, which rb-orchestrate never runs;
  - on resume, for each task in a task_defect ruling in force, the removal path: dispatch rb-score with
    `RUBRICA_REJECT`, `validate --stage score`, `propose-seal`, `validate`, `score-seal --round <latest>`,
    `validate`, then `emit --format aeh`, `validate --stage emit`, `check-refs`, `smoke --run <run>`;
  - check-refs must run after the re-emit (carry 21);
  - for a pack_defect: report it and stop. The pack is the human's to fix, with `rubrica repack`, then calibrate,
    emit and smoke;
  - when `gate_4_findings` lines are the only check-refs lines, they are gate 4's, not a repair;
  - gate 4 passes only on a human's word, recorded with `rubrica decide --note "human gate 4: ..."`.
- The branch table gains rows:
  - after the replay, with no imported trial: stop for real runs (B11);
  - a check-refs finding under `06-dataset/` after a removal: emit again first (carry 21);
  - check-refs lines on `07-trials.json`, `07-failures.md`, `07-rulings.json`, `07-replay.json` or `07-trials/`:
    gate 4's, present them (B12);
  - a task_defect in force: the removal path (B12);
  - a pack_defect in force: stop (B12).

- [ ] **Step 1: Write the failing tests** (test_skills_orchestrate.py):
  - `test_it_names_gate_4_and_b12`;
  - `test_no_gate_does_not_skip_gate_4` (the A7 block names gate 4 as not skippable);
  - `test_it_reads_the_smoke_outputs` (the `reads` kinds);
  - `test_it_never_runs_rule` (`rule` is not in `invokes`, and a refusal names it);
  - `test_the_removal_path_runs_check_refs_after_emit` (order within the B12 block);
  - `test_no_line_is_over_79_characters_and_no_stray_short_line` (if the file has such a check, extend it to the
    two lines).
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Edit the skill.** Plain words. No stage label. No count that grows.
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_skills_orchestrate.py tests/unit/test_skills_contract.py
  tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 5: Docs.** `docs/concepts/pipeline.md`: the smoke row's reads (the roster only when `06-suite/` has a
  package, carry 62), and a gate-4 row.
- [ ] **Step 6: Commit** — `docs(skills): Teach rb-orchestrate real runs and gate 4`.

---

### Task 16: The pipeline diagram

**Files:**
- Modify: `scripts/render-pipeline-diagram.py` (`ROWS`, the smoke row :356-368, the gate bands, the human gates
  table :1166, the text "holds gates 1–3" :1215, the intro :464), and the committed
  `docs/concepts/pipeline-diagram.html`
- Test: `tests/unit/test_docs_accuracy.py`

**Interfaces:**
- The smoke row's outputs name `07-trials/`, `07-trials.json` and `07-failures.md`.
- A gate-4 band after smoke: "Human gate 4 — rules on each cause".
- A note row after it, not an arrow: "A task defect is removed: score, both seals, then emit and smoke again. A
  pack defect stops gate 4 until the pack is fixed."
- The human-gates table gains gate 4.
- The text says the console "holds gates 1–4", and the intro names the band after smoke.

- [ ] **Step 1:** Make the edits. Render, and commit the render.
- [ ] **Step 2: Run** `... pytest -q tests/unit/test_docs_accuracy.py`. Expected: PASS.
- [ ] **Step 3: Commit** — `docs(diagram): Add gate 4 and the removal note to the pipeline diagram`.

---

### Task 17: The remaining docs, the summary, and the dispatch read rule

**Files:**
- Modify: `src/rubrica/summary.py` (`_stage_evidence` :315, `replay` :1789, `not_carried` :1651-1653),
  `src/rubrica/summary_html.py` (:1437), `scripts/dispatch-stage.sh` (:640, :1099)
- Modify docs:
  - `docs/reference/artifacts.md` (:422-423, :1817, :2048-2049, :2077-2079);
  - `docs/reference/cli.md` (:1865-1866, :1874-1875, :1992-1995);
  - `docs/concepts/pipeline.md` (:53);
  - `docs/design/limitations.md` (:1902-1907 against :3207-3215, and the gate-4 entries);
  - `src/rubrica/emit_aeh.py` (the `_write` docstring :522-523).
- Test: `tests/unit/test_summary.py`, `tests/unit/test_dispatch_harness.py`, `tests/unit/test_docs_accuracy.py`

**Interfaces:**
- Produces: `summary._stage_evidence["smoke"]` gains `run.trials_report`.
- Produces: `summary.trials(run) -> Trials | Marker`, with `Trials(tasks: int, trials: int, unscored: int, causes:
  int, unruled: int)`. The page shows one line: "{trials} trials of {tasks} tasks; {unscored} not scored; {causes}
  causes, {unruled} with no ruling". A missing report gives the absent marker. An unreadable report, or a rulings
  file that `rulings.load` refuses, gives the malformed marker; the summary never raises.
- Produces: `not_carried` in scenario order (carry 90).
- Produces: dispatch-stage.sh denies `Read(/$skilldir/exercise.md)` to the dispatched stage (carry 49). The settings
  deny list holds it.
- Doc carries:
  - 53: a link at a recorded name under `context/` is read through;
  - 54: wrap the 122-character line;
  - 56: rewrite the unclear aeh-profile sentence;
  - 57: `workspace.files` also skips `__pycache__` and `.DS_Store`;
  - 61: harbor's reads include `seed.json`;
  - 63: drop the bullet that repeats the opening of "Each output format carries one binding kind";
  - 65: a failed second rename leaves the old dataset at the aside path, which the error names;
  - 86 (doc half): "a finding on the file it came from" is not true for a bad manifest `run_id` or an oversized
    `capability_refs` key, which file on `04-instances/<sid>`;
  - 52: cli.md's 34-character line.
- New limitations entries:
  - gate 4 is human only;
  - "a task ruled a task defect is removed", with no fix yet;
  - rulings are per cause, not per trial, so a later import adds trials to a ruled cause;
  - nothing ties a `task_defect` hole to the removed task except rb-score's text.

- [ ] **Step 1: Write the failing tests:**
  - `test_summary_shows_the_trials_line`;
  - `test_summary_marks_absent_trials` (a dataset run with no trial);
  - `test_not_carried_is_in_scenario_order`;
  - `test_the_stage_cannot_read_its_exercise` (print-settings mode: the deny list has the exercise path).
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement and edit.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_summary.py tests/unit/test_dispatch_harness.py
  tests/unit/test_docs_accuracy.py tests/unit/test_precommit_config.py`. Expected: PASS.
- [ ] **Step 5: Run the whole suite once:** `BROWSER=true PYTHONPATH=$PWD/src:$PWD/console .venv/bin/python -m
  pytest -q`. Expected: PASS. State the count in the report, not in any doc. Stop the dashboard servers the tests
  leave, by their process ids.
- [ ] **Step 6: Commit** — `docs: Describe real runs and gate 4 in the reference, the limits and the summary`.

---

### Task 18: Re-record the changed skills

The SKILL.md files of rb-score, rb-propose and rb-orchestrate changed, so each is re-recorded. Follow the s4-pr1
re-record brief's settings and rules:
- Mac toy runs, on Opus, effort medium;
- `RUBRICA_LAB` and `RUBRICA_CC_HOME` under `/tmp`;
- records state measured facts only, with no stage labels, user paths or names;
- one commit per skill.

1. **rb-score.** `RUBRICA_MODEL=opus RUBRICA_EFFORT=medium RUBRICA_BUDGET=10 RUBRICA_TIMEOUT=1800
   scripts/dispatch-stage.sh score "$RUN"`, on a toy artifact run. Run it twice: once with `RUBRICA_REJECT` set
   for a task_defect ruling, to measure the new notice, and once with no notice. The record states that the part
   rejects the scenario with `task_defect`, writes the `task_defect` hole for its cell, and ignores no other row.
2. **rb-propose.** The same settings, on the toy run after the removal. The record states that it does not
   propose against the `task_defect` hole.
3. **rb-orchestrate.** `claude -p --model opus`, effort medium, `--max-budget-usd 25`, a one-hour limit:
   - once with `--no-gate` on a toy artifact run: it stops after the replay with the operator's instructions;
   - then a resume after the test helper imports toy trials and a human ruling is written: it presents gate 4,
     runs the removal path for a task_defect, and stops at gate 4.
   - The record states each stop and each command, in order.
- If a measured criterion fails, report it to the controller. Do not edit the criterion to pass.
- Commits: `docs(skills): Re-record rb-score with the task_defect notice`, `docs(skills): Re-record rb-propose
  with the task_defect hole`, `docs(skills): Re-record rb-orchestrate with real runs and gate 4`.

---

### Task 19: Acceptance outside the repository (the controller runs it, on CCC)

This task changes nothing in the repository. The controller runs it after the final review and reports to Boaz.
Every CCC rule in force applies:
- only light commands run on the login node: a single test file, lint, `bjobs`, `rubrica check-refs` and `rubrica
  gate-brief`;
- everything else goes through `bsub -n 1`: the harness jobs, and `rubrica calibrate`, `emit` and `smoke` too.
  Each `bsub` has the `env -u` prefix for every TOKEN, KEY, SECRET and ANTHROPIC variable and every `GIT_CONFIG_*`
  variable, and with `-o` and `-e` in the operator's log folder, as the cluster notes kept outside the repository
  say;
- at most 40 jobs at a time, counting Boaz's own jobs;
- the protected folders are never written, and nothing is written into the CCC home folder (check `~/.npm/_logs`
  after the jobs);
- the sealed and test-split data stays unread.

Boaz says go before any `bsub`. Boaz sets the gateway environment. The job script reads it from a file whose
path Boaz gives as a job argument. The controller never opens or sources that file.

1. **A copy.** `cp -a` the s4-pr1 acceptance run folder to a new folder next to it. All work is on the copy. Check that check-refs is
   clean and that the replay passes there before any run.
2. **The job script** `run-one.sh <sid> <k> <gateway env file>`:
   - it sources the gateway file inside the job;
   - its run id is `<sid>-t<k>`, and its run folder is `<copy>/harness-runs/<sid>-t<k>`. It removes that folder
     first, so a re-run starts clean (P7);
   - it runs the pinned harness steps the epic-creator runner runs: `workspace.py --cases <sid>`, `execute.py`
     (allowed to exit non-zero), then `collect.py` and `score.py` always (Corrections 4);
   - the profile is the one `rubrica aeh-profile` wrote for epic-creator's `eval/epic-decompose.yaml`, with GLM.
   - The controller checks each flag against the pinned harness before showing the script to Boaz.
3. **A submit script** `submit-all.sh`. It loops over the 24 case ids × k = 1..3. Before each `bsub`, it waits
   until `bjobs` counts fewer than 40 jobs of the operator's. Each job is named `s4-<sid>-t<k>`, with `-n 1`.
4. **The first job alone** (one case, k = 1), carries 5 and 6:
   - `extends` resolves from the profile's real folder;
   - the harness's declared outputs cover every path render writes;
   - the harness's `summary.yaml` rubrica value for the case equals `07-trials.json`'s value after `rubrica smoke
     --run <copy> --runs <copy>/harness-runs/<sid>-t1`.
   - Stop and report if any of the three fails.
5. **The other 71 jobs**, then `rubrica smoke --run <copy> --runs <copy>/harness-runs` as one more job, then
   check-refs. Report:
   - each task's mean and pass^3;
   - the null trials and why (carry 20: judge errors on `.nan` or deep nesting are pack defects);
   - the causes per task.
6. **Gate 4 with Boaz.** Present `gate-brief --gate 4`. The expected causes:
   - carry 24, four scenarios that assume epic files on disk: likely task defects;
   - carry 25, seeds that name a component with no architecture note;
   - carry 26, a scenario whose task needs a table its seed does not give: a task defect;
   - carry 27, a parser misread of one strategy's requirement ids: a pack defect;
   - carry 28, only the first strategy rendered: a pack defect.
   - Boaz rules. Acceptance needs at least: an agent error stays; a task defect is removed, then emit and smoke run
     again; and, if one is ruled, a pack defect goes through repack, calibrate, emit and smoke. If the parser
     changes, A1 runs again with a1.py's parse call changed (carry 31).
7. Report the counts, the rulings and every command to Boaz. Do not post anything to GitHub.

## Carries

**Taken (mapped to tasks):**

| Carry | What | Task |
|---|---|---|
| 1, 2 | the replay on a stale dataset; an old replay surviving | 5 (P12) |
| 3 | check the replay's preconditions before running packages | 5 |
| 4 | the unusable-pack refusal text for calibrate, emit and smoke | 2 |
| 8 | test the replay's exit-2 paths | 2 |
| 9 | the private names replay imports | 2 |
| 10 | a replay pointer that is not a JSON Pointer | 2 |
| 11-17 | the judge child: flaky timeout, EPERM, SIGTERM disarm and SIG_IGN, ctrl-c test, sigmask, killpg | 2 |
| 18 | validate's per-output rule (the smoke half) | 6 |
| 19 | check-refs reports a replay with `ok: false` | 6 |
| 20 | a judge error on agent output is listed and counted | 5 |
| 21 | the gate-4 loop re-emits before check-refs | 13, 15 |
| 22, 23 | gate 3's "not a directory" line; the malformed-verdict test | 9 |
| 29, 43 | the console's instantiate and calibrate leave lines, and their tests | 13 |
| 32-34, 36 | repack's messages and tests | 11 |
| 35 | the shared reason check (repack and rule) | 7 |
| 38 | the roster only when needed, and the guide | 12 |
| 39-42 | the console's calibrate step | 14 |
| 44 | a chain test that reaches smoke on a dataset-only run | 12 |
| 48, 52 | the short lines in rb-orchestrate and cli.md | 15, 17 |
| 49 | the stage cannot read its own exercise.md | 17 |
| 53, 54, 56, 57, 61, 63, 65 | doc wording | 17 |
| 58, 59, 60 | cli.md's repack, replay and gate-3 text | 11, 5, 9 |
| 62, 64 | pipeline.md's smoke reads; console.md "at emit" | 15, 12 |
| 79-82 | the judge's docstring, guards and tests | 3 |
| 86 | the doc half (the test half goes to S7) | 17 |
| 90 | the summary's `not_carried` order | 17 |
| unrouted | rb-orchestrate's `reads` lacks the smoke outputs | 15 |

**Mapped to the acceptance task (outside the repository):** 5 and 6 (Task 19 step 4); 24-28 (step 6); 31 (step 6,
only if the parser changes).

**Left out:**

| Carry | Why | Where |
|---|---|---|
| 7 | profile `--base` tests; profile.py is not changed here | S7 |
| 18 (emit half) | needs emit's eligibility rule, shared with 89 | S7 |
| 30 | one finding per run after a repack is a change to check_dataset's output that the gate-4 flow does not need | S6 |
| 35 (decide, set_limit, waivers) | their texts would change | S7 |
| 37 | repack's private imports; repack's import lines are not changed here | S6 |
| 45, 46, 47, 51 | rb-emit wording, its tests and its write grant; rb-emit's SKILL.md is not changed, and a change would oblige a re-record | S7 |
| 50 | a GLM re-record on CCC is optional | needs Boaz |
| 55 | the manifest schema's description; the manifest is not changed | S6 |
| 66 | the Harbor Bash/Agent binding | needs Boaz |
| 67-72 | intake and pack context edge cases | S6 (the pack builder) |
| 73, 75-78 | yamltext; not changed here | S7 |
| 74, 92 | about a report, not the repository | moot |
| 83-85, 87, 89, 91, 93 | emit_aeh, emit_harbor and test cleanups; not changed here | S7 |
| 88 | a lone surrogate in an assertion id; calibrate is not changed here | S5 |
| the fix (spec 5, "task_defect, first time") | B1 | s4-pr3 |
| a re-challenge that reads the rulings | part of the fix | s4-pr3 |
| the "declined to judge" items (contract value, concurrent emit, groups.json, profile, pack code in the replay, the summary's "0 case(s)" line, the "--agents is unused" note) | no source routes them here, and none is in code this plan changes in a way that touches them | S7 |

## Self-review notes

- **Spec coverage.** Spec section 4, smoke for artifact tasks: Tasks 4 and 5 (`--runs`, the report, the failure
  list), and Task 12 (the console). Section 5, gate 4:
  - `GATES` and the brief: Task 9;
  - "needs real runs" and the replay rule: Tasks 6 and 8;
  - `rubrica rule` and its file: Task 7;
  - agent_error: Tasks 7 and 8;
  - pack_defect: Tasks 8 and 11;
  - task_defect: removal only, in Tasks 10 and 13 (B1: the first-time fix is s4-pr3);
  - the console, rb-orchestrate and the diagrams: Tasks 12, 13, 15, 9 and 16.
  - Section 6 is used, not changed: repack's carries are in Task 11. Acceptance items 4 and 5 are Task 19.
    "Documents to update" is covered in each task and in Task 17.
- **The design's in-path point** (the instantiate step and "has no verdict"): Task 13, carry 29.
- **Decisions.** Every C1-C22 maps to a task: C1-C6 to Task 4; C7 and C8 to Tasks 1-3 and 5; C9-C11 to Task 5;
  C12 to Task 7; C13 to Tasks 6 and 8; C14 and C15 to Tasks 9 and 13; C16 and C17 to Task 10; C18 to Tasks 8 and
  9; C19 to Task 11; C20 to Tasks 10, 15 and 18; C21 to the Carries section; C22 to Task 19. The deviations are in
  "Corrections".
- **Type and name consistency.** The same names are used throughout:
  - `trials_report`, `failures`, `rulings`, `trial(tid, sid)`;
  - `gate_4_findings`, `replay_differences`, `check_trials`, `check_rulings`;
  - `task_summary`, `render_failures`, `task_defect_ids`, `pack_digest`, `Gate4Lines`;
  - `judge_child.run_judge`, `read_items`, `failure_message`.
- **Placeholders.** None. Where a value depends on the toy pack, the plan gives it and says to confirm it once.
- **Kept out on purpose.** Tool tasks in the aeh format, artifact tasks in Harbor, and `--scope` (spec "Later
  work"). Carry 66 (Boaz's ruling).
