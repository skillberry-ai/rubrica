# Artifact binding, stage S3, PR 2: the stages that make one — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The pipeline writes artifact runs. `calibrate` becomes a code stage between challenge and gate 3, with
one verdict per artifact instance that check-refs holds current and passing, a repair loop that ends in a
`failed_calibration` rejection, and gate 3, the console and the docs that show it. The five LLM stages learn to
write artifact capabilities, scenarios and instances when the target has a pack. One real epic-creator run through
gate 3 is the acceptance test.

**Architecture:** `rubrica calibrate --run RUN` is a second mode of the existing command. It runs S2's
`calibrate()` on every active artifact instance with the run's pack and writes `05-calibration/<sid>.json`. Each
verdict records the sha256 of every file it read. check-refs checks each verdict that exists (current, passing,
about an artifact scenario) and, once the directory exists, that every active artifact instance has one. A verdict
that is out of date or missing is a finding against the verdict file, so re-running the code stage fixes it and
no prompt stage is blamed. A failing current verdict is a finding against the instance file `calibrate` blamed.
The repair loop uses the existing machinery: `RUBRICA_FINDINGS_FILE` for the one re-dispatch of rb-instantiate,
and `RUBRICA_REJECT` through rb-score for the rejection. The deterministic tasks come first. The skill tasks follow
them, then the real run.

**Tech Stack:** Python 3.13, stdlib, `jsonschema` (already a dependency), pytest, ruff, bash and jq
(`scripts/dispatch-stage.sh`), the console's Python and `app.js`.

**Spec:** `docs/superpowers/specs/2026-12-13-artifact-binding-s3-design.md`, section "PR 2: the stages that make
one", with "Recorded fixtures", "Calls made in this design" and "Answered by Boaz". The parent design is
`docs/superpowers/specs/2026-12-03-artifact-binding-design.md`. Read its section 6 before Task 12 and section 7
before Task 2.

**Base:** branch `feat/artifact-binding-s3-pr2`, stacked on PR 93 (`feat/artifact-binding-s3`, head a0e4315),
which is not merged yet. Worktree: `/Users/boazc/workarea/Python/skillberry_ai/rubrica-worktrees/artifact-s3-pr2`.
When PR 93 merges, this branch is rebased onto `main`.

## Decisions made while planning

These settle what the spec leaves open, or depart from its text where the text would break a rule. Each one is
binding for the tasks. Boaz confirmed Decisions 5, 6, 10, 11 and 12 on 2026-12-16, after an explanation with
examples; the others follow the spec.

1. **Where verdicts go.** `05-calibration/<sid>.json`, next to `05-verdicts/`. `RunPaths.calibration_dir` and
   `RunPaths.calibration(sid)`, with `safe_segment(sid)` as `verdict(sid)` uses.
2. **The verdict shape.** A stage verdict is a `calibration-0.1.json` document with three new optional
   properties: `scenario_id` (string), `inputs` (object: run-relative POSIX path to lowercase sha256 hex) and
   `findings` (array of `{"file": <one of calibrate.TASK_FILES>, "message": <string>}`). There is no version bump:
   PR 1 added the manifest's `pack` and the binding kinds the same way. The stage always writes all three, and
   check-refs requires them on a file under `05-calibration/`. `--task-dir` mode is unchanged.
3. **What `inputs` covers.** The four instance files (`task.json`, `seed.json`, `reference_a.json`,
   `reference_b.json`) and every file that the manifest's `pack.files` lists, hashed from `00-pack/`. Each file is
   read once, and the bytes that were parsed are the bytes that were hashed.
4. **The stage command.** `rubrica calibrate --run RUN`, stage name `calibrate`, in `paths.STAGES` right after
   `challenge`. `--run` cannot be combined with `--pack`, `--task-dir`, `--outcome-class` or `--out`: that is a
   usage error, exit 2.
5. **When check-refs blames what.** check-refs gives no calibration finding while `05-calibration/` does not
   exist. Once it exists:
   - A verdict that is out of date, malformed, missing, or about an unknown or non-artifact scenario is a finding
     against the verdict's own path. Re-running the code stage fixes it. rb-instantiate's own check-refs ignores
     such a finding, because the path is outside its instance directory (rb-instantiate SKILL.md, "Read each
     finding's path"), so a re-dispatched instance is never told to repair an old verdict.
   - A current verdict with `ok: false` gives one finding per recorded finding, against
     `04-instances/<sid>/<file>`, the file `calibrate` blamed. That is the artifact rb-instantiate repairs.
   - The out-of-date check runs first. A verdict that is both out of date and failing gives only the out-of-date
     finding.
   - The verdict is not moved aside when rb-instantiate is re-dispatched. It stays as evidence, and the
     out-of-date rule covers it.
6. **The order of the checks.** On a run with artifact instances, rb-orchestrate and the console run
   `rubrica calibrate --run` before every `check-refs` that follows a re-dispatch of rb-instantiate or
   rb-challenge. So the protocol never shows check-refs an out-of-date verdict.
7. **The outcome class.** `refs.scenario_outcome_class(world, scenario)` returns `exempt` when every cell the
   scenario names is exempt, `underspecified` when any cell is underspecified, and `success` otherwise (the spec's
   rule).
8. **The rejection.** `failed_calibration` joins `rejected_reason`'s enum. The rejection goes through rb-score with
   a rejection notice, as a challenge rejection does today. `RUBRICA_REJECT` accepts a scenario whose
   calibration verdict has `ok: false`, and quotes the verdict's `findings` verbatim. check-refs requires that a
   `failed_calibration` rejection names an artifact scenario with a failing verdict.
9. **The one-re-dispatch budget** is kept where each driver keeps the re-seed budget today: by rb-orchestrate (in
   `decisions.md`) and by the console (its ledger's `reseeded` set). Re-seed and calibration repair share it.
   `dispatch-stage.sh` does not count it, because an A4 repair of rb-instantiate is a separate budget.
10. **Challenge writes structured answers.** The challenge verdict gets `artifact_answers`, one entry per
    assertion in `task.json`: `assertion_id`, `seed_implies`, `another_correct_output_fails`,
    `holds_with_other_traceability`, and, for a forbidden assertion only, `forbidden_wrong_in_every_reading`.
    check-refs checks that the verdict follows the answers: `accept` needs every answer to be the good one
    (true, false, true, true). This goes beyond the spec's "asks the four questions". It moves a rule that a prompt
    would otherwise carry alone into code, as `CLAUDE.md` asks.
11. **PyYAML.** A new optional extra, `packs = ["pyyaml>=6.0"]`. When a pack module's import fails because `yaml`
    is missing, the `PackError` names the extra. This is exit 2 in both modes, not a finding (exit 1), because no
    run artifact is at fault and no re-dispatch fixes a missing library. The spec says "a finding that names the
    extra"; this keeps the exit-code contract instead.
12. **Left out of PR 2:**
    - `system` bindings for routes: rb-reconcile-capabilities keeps "leave `binding` off" for routes. Changing it
      changes tool-run behavior and would owe the two held-back `reconcile-*` re-records.
    - Calling `render_input`: S4's emitter needs it. PR 2 does not, and epic-creator's pack has no
      `render_input.py` yet.

    Kept in PR 2: check-refs requires that `task.json`'s `task_id` equals the scenario id (PR 1 review note m6.4).
    The toy artifact target and PR 1's epic-creator example already write it so.
13. **rb-emit and rb-orchestrate describe the exit-2 refusals as known refusals.** This covers the seals'
    unusable-pack refusal and emit's refusal of an artifact run. It is the promise made in PR 93's reply on
    point 8.

## Global Constraints

- The exit-code contract for every changed subcommand: 0 clean; 1 findings, one per line on stdout, naming the
  right artifact, and a 1 never has empty stdout; 2 usage error or unreadable input. The unreadable-input paths are
  tested, as `CLAUDE.md` requires for `cli.py`, `validate.py`, `refs.py` and `paths.py`.
- "A 1 must name the right artifact": a finding names the file whose writer can fix it.
- check-refs never raises on a hand-edited file. A malformed artifact is one finding that names it.
- Every tool-bound world model, scenario, suite and fixture gives the same results as before. The golden toy
  fixture does not change. A run with no pack gives byte-identical output from every changed command.
- No model call in a code stage.
- The two `reconcile-*` recordings (`tests/fixtures/toy-contradiction/recorded`, `tests/fixtures/toy-gap/recorded`)
  are not re-recorded.
- `src/rubrica/suite/verify_artifacts.py` stays standard-library only and does not change, unless a check needs a
  public helper there.
- `test_docs_accuracy.py` fails until the documents match the code, so each task updates its documents in the same
  commit.
- Docs rules: no hand-typed test counts; no heading that counts something that grows; no citation of
  `docs/superpowers` or of a review in user-facing docs, and no bare `#N`; no `#NN` in any `.py` under `src/` or
  `tests/`; no stage labels such as "S4" in user-facing docs; `docs/superpowers` is add-only.
- Skill rules from `CLAUDE.md`: no decorative condition (a skill branches only on something its `reads` show); a
  skill predicate is measured in both directions; a changed skill is recorded in its `exercise.md`; before adding
  a rule to a prompt, ask whether a deterministic gate already enforces it.
- Commits: `git commit -S -s`, with the trailer `Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>`. Never
  `Co-Authored-By` or `Made-with`. If signing fails, stop and report it; never commit unsigned. Never
  `--no-verify`. Every commit passes `ruff format --check` and `ruff check` on its own.
- Setup, once: `cd $W && uv sync --python 3.13 --extra dev`, with
  `W=/Users/boazc/workarea/Python/skillberry_ai/rubrica-worktrees/artifact-s3-pr2`.
- Test command (from a bash script, with absolute paths):
  `env $(env | cut -d= -f1 | grep -E '^GIT_CONFIG_' | sed 's/^/-u /') BROWSER=true PYTHONPATH=$W/src $W/.venv/bin/python -m pytest -q <files>`.
  Below this is written `T <files>`.
- The gates before a task is reported done: `T` on the task's test files, then `T tests console/tests` (the full
  suite), `make check`, and `$W/.venv/bin/rubrica check-skills` for a task that touches a skill.

## Review Focus

1. **An instance re-dispatched after `calibrate` ran.** rb-instantiate's own check-refs must see no finding inside
   `04-instances/<sid>/` that comes from the old verdict. Pinned in Task 3:
   `test_an_out_of_date_verdict_names_only_the_verdict_file`.
2. **A hand-edited verdict.** `inputs` that names `../../etc/passwd`, `ok` flipped to true with findings kept,
   `scenario_id` not matching the file name, `findings` not a list. Each gives one finding against the verdict,
   reads no file outside the run, and never raises. Pinned in Task 3: `test_a_hand_edited_verdict_is_one_finding`
   and the fuzz cases.
3. **A run with no pack.** `calibrate --run` exits 0 and writes nothing, and gate 3's brief, `check-refs` and
   `validate` give the same bytes as at a0e4315. Pinned in Task 2 (`test_a_run_with_no_artifact_scenario_writes_nothing`),
   Task 6 (`test_gate_3_is_unchanged_on_a_tool_run`) and Task 7 (`test_validate_calibrate_is_clean_on_a_tool_run`).
4. **PyYAML missing.** A pack whose parser imports `yaml` names the `packs` extra and exits 2, in both modes.
   Pinned in Task 2: `test_a_missing_yaml_names_the_packs_extra`.
5. **A scenario rejected after a failed calibration, for a reason other than `failed_calibration`.** Its verdict
   gets no finding. A `failed_calibration` rejection without a failing verdict gets one. Pinned in Task 3:
   `test_a_rejected_scenarios_verdict_is_not_checked` and
   `test_failed_calibration_needs_a_failing_verdict`.

---

## Part A: the deterministic parts

### Task 1: The verdict's shape, its place in the run, and the rejection reason

**Files:**
- Modify: `src/rubrica/paths.py` (next to `verdict(sid)`, about line 730)
- Modify: `src/rubrica/schema/calibration-0.1.json`
- Modify: `src/rubrica/schema/scenarios-0.1.json:54-56`
- Modify: `src/rubrica/refs.py` (next to `scenario_binding_kind`, line 533)
- Modify: `docs/reference/artifacts.md` (the calibration verdict and `rejected_reason`)
- Test: `tests/unit/test_paths.py`, `tests/unit/test_calibrate.py`, `tests/unit/test_refs_artifact_scenarios.py`,
  `tests/unit/test_validate.py`

**Interfaces:**
- Produces: `RunPaths.calibration_dir -> Path` (`<root>/05-calibration`); `RunPaths.calibration(scenario_id: str)
  -> Path`; `refs.scenario_outcome_class(world: dict, scenario: dict) -> str`, one of
  `calibrate.OUTCOME_CLASSES`; the schema properties of Decision 2; the enum value `failed_calibration`.

- [ ] **Step 1: Write the failing tests**
  - `test_calibration_path_is_in_05_calibration`: `run.calibration("r1-b01-s01") ==
    run.root / "05-calibration" / "r1-b01-s01.json"`, and a sid with a `/` goes through `safe_segment` as
    `verdict()` does.
  - `test_a_stage_verdict_is_schema_valid`: a verdict from `calibrate()` on the toy artifact task, plus
    `scenario_id`, `inputs` (two entries of 64 hex characters) and `findings` (`[{"file": "task.json",
    "message": "x"}]`), passes `calibration-0.1.json`. An `inputs` value of 63 characters, a `findings` file of
    `"expected.json"`, and an extra key in a `findings` entry each fail it.
  - `test_the_outcome_class_follows_the_cells`: on the toy artifact world model, a scenario whose cells are all
    exempt gives `"exempt"`; one with an underspecified cell gives `"underspecified"`; one with only success cells
    gives `"success"`. A scenario that mixes exempt with success cells gives `"success"`; check-refs already
    reports the mix.
  - `test_failed_calibration_is_a_rejected_reason`: a scenarios document with `status: rejected` and
    `rejected_reason: failed_calibration` passes layer 1, and `"failed_calibratoin"` fails it.

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_paths.py tests/unit/test_calibrate.py tests/unit/test_refs_artifact_scenarios.py tests/unit/test_validate.py`
  Expected: the four new tests fail (no attribute `calibration`, schema refuses `scenario_id`, no
  `scenario_outcome_class`, enum refuses the reason).

- [ ] **Step 3: Implement**
  - `paths.py`: the two members. `calibration_dir` is a property, as `verdicts_dir` is.
  - `calibration-0.1.json`: the three optional properties of Decision 2. The root stays closed.
  - `scenarios-0.1.json`: add `failed_calibration` to the enum. `score-part-0.1.json` `$ref`s it, so it follows.
  - `refs.scenario_outcome_class`: read the scenario's cells and their outcome class `kind` the way the exempt rule
    in `check_scenarios` reads them (`refs.py:5101-5121`). A cell that cannot be resolved counts as `success`.
  - If a test requires a skill to name every `rejected_reason` value, add `failed_calibration` to that skill's list
    only. Task 10 writes the rule that uses it.
  - `artifacts.md`: the three verdict fields, what `inputs` covers, and the new reason.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite. Expected: all pass.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(calibrate): A stage verdict's place, its inputs and findings, and failed_calibration"`

### Task 2: `rubrica calibrate --run`, the stage mode

**Files:**
- Create: `src/rubrica/calibrate_stage.py`
- Modify: `src/rubrica/cli.py:351-374` (the `calibrate` options) and `:690-760` (`_calibrate`)
- Modify: `src/rubrica/pack.py` (`_import`, line 403)
- Modify: `pyproject.toml` (`[project.optional-dependencies]`), `uv.lock`
- Modify: `docs/reference/cli.md` (the `calibrate` section), `docs/reference/artifacts.md` (`05-calibration/`)
- Test: `tests/unit/test_calibrate_stage.py` (new), `tests/unit/test_cli_calibrate.py`, `tests/unit/test_pack.py`

**Interfaces:**
- Consumes: Task 1's `RunPaths.calibration`, `refs.scenario_outcome_class`; `refs.refuse_an_unusable_pack(run,
  world, *, writer)`; `refs.scenario_binding_kind(world, scenario)`; `pack.load_pack(root)`;
  `calibrate.calibrate(pack, task, seed, references, outcome_class) -> (verdict, findings)`;
  `artifacts.write_json(path, payload)`; `findings.Finding` with layer `"calibrate"`.
- Produces: `calibrate_stage.calibrate_run(run: RunPaths) -> list[Finding]`. It writes one verdict per active
  artifact instance whose four files can be read, and returns every finding. It raises `UsageError` (exit 2) for an
  unreadable world model or scenarios file, an unusable pack, or a `PackError`.

- [ ] **Step 1: Write the failing tests** (in `test_calibrate_stage.py`, on `build_toy_artifact_run(tmp,
  upto="challenge")`)
  - `test_it_writes_one_verdict_per_active_artifact_instance`: after `calibrate_run(run)`, `05-calibration/` holds
    one file per active artifact scenario. Each has `scenario_id` equal to its sid, `ok: true` and `findings: []`.
    Its `inputs` keys are exactly the four instance files and the manifest's pack files, as run-relative paths, and
    each value is the sha256 of that file's bytes.
  - `test_a_failing_instance_gets_a_verdict_and_findings`: with `reference_b.json` changed so that it scores below
    1.0, the verdict has `ok: false`, `findings` names `reference_b.json`, and the returned `Finding` has the path
    `04-instances/<sid>/reference_b.json` and layer `"calibrate"`.
  - `test_an_unreadable_instance_file_is_a_finding_and_others_still_run`: with one instance's `task.json` deleted,
    that instance gets no verdict and one finding naming its `task.json`, and every other instance gets its verdict.
  - `test_a_rejected_scenario_is_not_calibrated`: a rejected artifact scenario gets no verdict.
  - `test_the_outcome_class_comes_from_the_cells`: an exempt toy scenario's verdict has `outcome_class: "exempt"`
    and no echo probe.
  - `test_a_run_with_no_artifact_scenario_writes_nothing`: on `tests/toy.py`'s tool run, `calibrate_run` returns
    `[]` and creates no `05-calibration/`.
  - `test_an_unusable_pack_is_exit_2`: with `00-pack/target.json` changed after intake, `calibrate_run` raises
    `UsageError` and writes nothing.
  - In `test_cli_calibrate.py`:
    - `test_run_mode_exit_codes`: exit 0 and empty stdout on the clean toy run; exit 1 with one stdout line per
      finding on the failing one.
    - `test_run_cannot_be_combined_with_task_dir_options`: `--run R` with any of `--pack`, `--task-dir`,
      `--outcome-class`, `--out` exits 2, and so does giving neither `--run` nor `--task-dir`.
    - The `--task-dir` tests stay green unchanged.
  - In `test_pack.py`: `test_a_missing_yaml_names_the_packs_extra`. A pack whose `parse_output.py` runs
    `import yaml`, loaded with `yaml` blocked (`sys.modules["yaml"] = None`), raises `PackError`. Its message holds
    `rubrica[packs]`. Through both CLI modes it exits 2 with that text on stderr.

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_calibrate_stage.py tests/unit/test_cli_calibrate.py tests/unit/test_pack.py`
  Expected: the new tests fail (no module `calibrate_stage`, no `--run` option, no extra named).

- [ ] **Step 3: Implement**
  - `calibrate_stage.calibrate_run`, in this order:
    1. Read the world model and the scenarios. An unreadable one is a `UsageError`.
    2. Call `refs.refuse_an_unusable_pack(run, world, writer="calibrate")`.
    3. Select the scenarios with `status == "active"` whose `scenario_binding_kind` is `"artifact"`. If there are
       none, return `[]` before creating anything.
    4. Load the pack once.
    5. For each selected scenario, in file order, read each of the four files once. Use the reader that `--task-dir`
       mode uses, moved out of `cli.py` into `calibrate.py` if it lives in `cli.py`.
    6. Run `calibrate()` with the scenario's outcome class. Add the three fields of Decision 2, and write the
       verdict with `write_json`.
  - `cli.py`: `--run` joins the `calibrate` options. `--pack` and `--task-dir` stop being `required=True`, and
    `--outcome-class` defaults to `None`, so `_calibrate` can tell whether it was given. `_calibrate` resolves the
    mode first, before it reads any file. The run mode prints the findings one per line, in the form the other run
    commands use, and exits 1 when there is any.
  - `pack._import`: a `ModuleNotFoundError` whose `name` is `"yaml"` gives a `PackError` that adds
    "install the packs extra: pip install 'rubrica[packs]'".
  - `pyproject.toml`: `packs = ["pyyaml>=6.0"]`, with a comment saying why it is an extra and why `dev` keeps its
    own `pyyaml`. Then `uv lock`.
  - `cli.md`: the run mode, its exit codes, and the `packs` extra.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite. Expected: all pass.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(calibrate): rubrica calibrate --run writes one verdict per artifact instance"`

### Task 3: check-refs holds every calibration verdict current and passing

**Files:**
- Modify: `src/rubrica/refs.py` (new checker; `check_all` at `:7038-7108`, between `check_verdicts` and
  `check_suite`)
- Modify: `docs/reference/artifacts.md` (what check-refs checks on `05-calibration/`)
- Test: `tests/unit/test_refs_calibration.py` (new), `tests/unit/test_refs_shape_fuzz.py`

**Interfaces:**
- Consumes: Task 1, and Task 2's `calibrate_run` to write verdicts in tests.
- Produces:
  - `refs.CalibrationState`, a frozen dataclass: `scenario_id: str`, `state: str`, `findings: list[Finding]`.
    `state` is one of `"pass"`, `"fail"`, `"out_of_date"`, `"missing"`, `"malformed"`.
  - `refs.calibration_states(run: RunPaths, world: Any, scenarios: Any) -> list[CalibrationState]`: one entry per
    active artifact scenario that has an instance directory, in scenario order. Gate 3 (Task 6) reads it.
  - `refs.check_calibration(run: RunPaths, world: Any, scenarios: Any) -> list[Finding]`, added to `check_all`.

- [ ] **Step 1: Write the failing tests** (on the toy artifact run after `calibrate_run`)
  - `test_a_current_passing_run_has_no_finding`: `check_all` gives `[]`.
  - `test_no_calibration_dir_no_finding`: on `upto="challenge"` with no `05-calibration/`, `check_calibration`
    gives `[]`.
  - `test_a_missing_verdict_is_a_finding_on_its_path`: one verdict deleted gives one finding. Its path is
    `05-calibration/<sid>.json`, and its message holds "no calibration verdict" and `rubrica calibrate --run`.
  - `test_an_out_of_date_verdict_names_only_the_verdict_file`: after `seed.json` of one instance is rewritten with
    one value changed, there is one finding on `05-calibration/<sid>.json` that holds "out of date" and the
    changed file's run-relative path. No finding's path is under `04-instances/<sid>/`, even when the old verdict
    also had `ok: false`. After a pack file in `00-pack/` changes, each verdict gets its out-of-date finding,
    besides PR 93's pack finding on the manifest or `00-pack/`, and again no finding is under `04-instances/`.
  - `test_a_failing_verdict_names_the_blamed_instance_file`: a current verdict with `ok: false` and
    `findings: [{"file": "reference_b.json", "message": "m"}]` gives one finding on
    `04-instances/<sid>/reference_b.json` whose message holds "calibration" and "m".
  - `test_a_hand_edited_verdict_is_one_finding`: each of these gives exactly one finding on the verdict's path and no
    exception: `inputs` with an extra key `../../etc/passwd`; `inputs` missing `task.json`; `ok: true` with a
    non-empty `findings`; `ok: false` with `findings: []`; `scenario_id` not matching the file name; `findings` a
    string; the file not JSON; the file a JSON list. The check opens no path outside the run.
  - `test_a_verdict_for_an_unknown_or_tool_scenario_is_a_finding`: a verdict file named for no scenario, or for a
    tool scenario, gives one finding on it.
  - `test_a_rejected_scenarios_verdict_is_not_checked`: a failing verdict whose scenario is rejected with
    `ambiguous` gives no finding.
  - `test_failed_calibration_needs_a_failing_verdict`: a scenario rejected with `failed_calibration` and a verdict
    with `ok: true`, or with no verdict, or a tool scenario rejected with that reason, gives one finding on
    `02-scenarios.json` at `/scenarios/<i>/rejected_reason`.
  - `test_task_id_must_be_the_scenario_id`: in `_check_artifact_instance` (`refs.py:6115-6192`), a `task.json`
    whose `task_id` is not its scenario's id gives one finding on that `task.json` at `/task_id`. A `task_id` that
    is not a string gives the same finding and no exception.
  - `test_calibration_states_match_the_findings`: `calibration_states` gives `pass`, `fail`, `out_of_date`,
    `missing` and `malformed` for the five cases above, in scenario order.
  - In `test_refs_shape_fuzz.py`: the `toy_artifact` base run gains `05-calibration/` from `calibrate_run`, and
    the fuzz cases reach each verdict's fields. Every case gives findings and never raises.

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_refs_calibration.py tests/unit/test_refs_shape_fuzz.py`
  Expected: the new tests fail (no `check_calibration`).

- [ ] **Step 3: Implement** `calibration_states` and `check_calibration` per Decision 5.
  - Hash only the paths the rule expects: the four instance files and the manifest's pack files. Never open a path
    taken from `inputs`.
  - Read every field through guarded reads, as PR 94's sweep does in `check_verdicts`.
  - Name the finding for a `failed_calibration` rejection with the scenario pointer form that `check_scenarios`
    uses.
  - `artifacts.md`: the check-refs rules for `05-calibration/`.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite. Expected: all pass. The golden toy fixture's check-refs output
  is unchanged.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(refs): check-refs holds each calibration verdict current and passing"`

### Task 4: Challenge records its answers to the four questions

**Files:**
- Modify: `src/rubrica/schema/verdict-0.1.json`
- Modify: `src/rubrica/refs.py` (`check_verdicts`, `:6597-6732`, a new helper for artifact verdicts)
- Modify: `tests/toy_artifact.py` (its challenge verdicts carry the answers)
- Modify: `docs/reference/artifacts.md` (the verdict field)
- Test: `tests/unit/test_refs_artifact_answers.py` (new), `tests/unit/test_validate.py`

**Interfaces:**
- Produces: the verdict property `artifact_answers`, an array of `{"assertion_id": string, "seed_implies": bool,
  "another_correct_output_fails": bool, "holds_with_other_traceability": bool,
  "forbidden_wrong_in_every_reading": bool}`, closed. The last key is present only for an assertion in `task.json`'s
  `forbidden` list. The good answers are `true`, `false`, `true`, `true`. Task 12's skill writes this field.

- [ ] **Step 1: Write the failing tests**
  - `test_an_artifact_verdict_needs_one_answer_per_assertion`: on the toy artifact run, a verdict with no
    `artifact_answers`, one with an assertion left out, one with an id that is not in `task.json`, and one with a
    duplicate id each give one finding on `05-verdicts/<sid>.json` at `/artifact_answers` or
    `/artifact_answers/<i>`.
  - `test_the_forbidden_answer_only_on_forbidden_assertions`: the fourth key on a required assertion, or missing on
    a forbidden one, gives one finding.
  - `test_accept_needs_every_answer_good`: `verdict: accept` with `seed_implies: false` gives one finding that
    names the assertion and the question. The same answers with `verdict: re-seed` or `reject` give none.
  - `test_a_tool_verdict_with_artifact_answers_is_a_finding`.
  - `test_a_rejected_scenarios_answers_are_not_checked`.
  - `test_the_schema_refuses_an_extra_answer_key` (in `test_validate.py`).

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_refs_artifact_answers.py tests/unit/test_validate.py`

- [ ] **Step 3: Implement**
  - The schema property.
  - The check-refs helper, run for every active artifact scenario's verdict, with guarded reads.
  - `toy_artifact.py`: its verdicts carry good answers for every assertion, so its runs stay clean.
  - `artifacts.md`: the field, the four questions in plain words, and the rule.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite. Expected: all pass.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(refs): An artifact verdict records challenge's four answers, and accept follows them"`

### Task 5: The repair loop in `dispatch-stage.sh`

**Files:**
- Modify: `scripts/dispatch-stage.sh` (`RUBRICA_REJECT`, `:734-762`; the own-output list, `:880-888`)
- Modify: `docs/reference/artifacts.md:1882-1886` (the move-aside list), and the `RUBRICA_REJECT` text where the
  docs describe it
- Test: `tests/unit/test_dispatch_harness.py` (the `INSTANCE_FILES` pin, about line 1914)

**Interfaces:**
- Consumes: `RunPaths.artifact_task`, `reference_a`, `reference_b`, `calibration` (Task 1).
- Produces: `RUBRICA_REJECT=<sid>` for a scenario whose `05-calibration/<sid>.json` has `ok: false`. The notice
  says that the scenario failed calibration after its one re-dispatch and that the reason to record is
  `failed_calibration`. It then quotes `jq '.findings'` of the verdict, verbatim. Task 10's rb-score text and Task
  8's console use this notice.

- [ ] **Step 1: Write the failing tests**
  - `test_instantiate_moves_an_artifact_instances_files_aside`: a re-dispatch of instantiate for an artifact
    scenario moves every one of `seed.json`, `task.json`, `reference_a.json`, `reference_b.json` and `rationale.md`
    that exists into `superseded/instantiate/<sid>/<n>/`. It leaves `05-calibration/<sid>.json` in place. The pin
    on the list of files is updated.
  - `test_a_failed_calibration_builds_a_rejection_notice`: with a failing calibration verdict and an `accept`
    challenge verdict, the dispatched prompt holds `failed_calibration` and the verdict's findings verbatim.
  - `test_a_passing_calibration_is_no_rejection`: with `ok: true` and an `accept` challenge verdict, the script exits
    2 and dispatches nothing, as today for an `accept` verdict.
  - The challenge-verdict notice tests stay green unchanged.

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_dispatch_harness.py`

- [ ] **Step 3: Implement**
  - The own-output list for instantiate gains the three artifact files.
  - `RUBRICA_REJECT` reads the calibration verdict first. If it exists with `ok: false`, the script builds the
    calibration notice. Otherwise it builds today's notice.
  - The docs list follows the code.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(dispatch): Move an artifact instance aside on re-dispatch, and reject a failed calibration"`

### Task 6: Gate 3's brief shows the calibration verdicts

**Files:**
- Modify: `src/rubrica/brief.py` (`_gate_3`, `:2068-2112`; a header constant with the others at `:197-264`)
- Modify: the doc that describes gate 3's brief (find it through `test_docs_accuracy.py`)
- Test: `tests/unit/test_brief.py`

**Interfaces:**
- Consumes: `refs.calibration_states` (Task 3).

- [ ] **Step 1: Write the failing tests**
  - `test_gate_3_lists_each_artifact_instance_with_its_calibration_state`: on the toy artifact run with one
    failing, one out-of-date and one missing verdict, gate 3's brief has a calibration block after the verdict
    tallies. The block has one line per active artifact instance with its state, the failing instance's finding
    messages, and a count line. The block also lists each `failed_calibration` rejection.
  - `test_gate_3_is_unchanged_on_a_tool_run`: gate 3's brief on `tests/toy.py`'s run has no calibration header
    and no calibration line. Every existing test that pins gate 3's text on a tool run stays green unchanged.

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_brief.py`

- [ ] **Step 3: Implement** the block. Print it only when the run has an artifact scenario. Say "calibration not
  run" when `05-calibration/` does not exist.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(brief): Gate 3 shows each artifact instance's calibration verdict"`

### Task 7: `calibrate` is a stage of the pipeline

**Files:**
- Modify: `src/rubrica/paths.py` (`STAGES`, `:16-97`), `src/rubrica/schema/manifest-0.1.json` (the stages enum,
  `:94-104`)
- Modify: `src/rubrica/skills.py` (`CODE_ONLY_STAGES`, `:47-73`)
- Modify: `src/rubrica/summary.py` (`_CODE_STAGES`, `:1529-1542`; `_stage_evidence`, `:275-303`)
- Modify: `src/rubrica/validate.py` (`STAGE_ARTIFACTS`, `:142-181`; `_artifact_paths`, `:490-638`)
- Modify: `tests/toy_artifact.py` (`_UPTO_STAGES` gains `"calibrate"`, which runs `calibrate_run`)
- Modify: `src/rubrica/skills/rb-orchestrate/SKILL.md`, `src/rubrica/skills/rb-emit/SKILL.md`
- Modify: `docs/concepts/pipeline.md` (the stage table), `CLAUDE.md` (the stage table), `docs/reference/cli.md`,
  `docs/reference/artifacts.md`, `docs/design/limitations.md`
- Modify: `scripts/render-pipeline-diagram.py` (ROWS) and its output `docs/concepts/pipeline-diagram.html`;
  `scripts/render-readme-diagram.py` (PHASES, "build") and its outputs `docs/assets/how-it-works.svg` and
  `docs/assets/how-it-works-dark.svg`
- Test: `tests/unit/test_paths.py`, `test_manifest_stages.py`, `test_validate.py`, `test_summary.py`,
  `test_skills_parse.py`, `test_skills_orchestrate.py`, `test_refs_states.py`, `test_cli.py`, `test_docs_accuracy.py`

**Interfaces:**
- Consumes: Tasks 1-6.
- Produces: the stage `calibrate` in every stage list; `validate --stage calibrate` expects
  `run.calibration(sid)` for every active artifact scenario with an instance directory; the rb-orchestrate text that
  Task 8's console mirrors.

- [ ] **Step 1: Write the failing tests**
  - Every pin of the stage list gains `"calibrate"` after `"challenge"`: the literal in `test_paths.py:25-53`, and
    the pins in `test_validate.py:55-58`, `test_skills_parse.py:197-206`, `test_skills_orchestrate.py:266-285`,
    `test_manifest_stages.py:621-640` and `:683`, `test_docs_accuracy.py`, and the `_CODE_STAGES` parity test in
    `test_summary.py:3731-3748`.
  - `test_cli.py:1586-1590`: `calibrate` leaves the set of commands that take no `--run`.
  - `test_validate_calibrate_needs_a_verdict_per_instance`: with one verdict deleted, `validate --stage calibrate`
    gives one finding on its path.
  - `test_validate_calibrate_is_clean_on_a_tool_run`: on `tests/toy.py`'s run, `validate --stage calibrate` exits 0,
    as `synthesise-interfaces` does on a run with no interfaces (`validate.py:597-614`).
  - `test_the_toy_artifact_run_goes_through_calibrate`: `build_toy_artifact_run(tmp)` writes `05-calibration/`, and
    `check-refs` and `validate --stage calibrate` exit 0. `test_refs_states.py`'s states include `calibrate`.
  - `test_run_summary_shows_calibrate_evidence`: the run summary shows the calibrate stage as done when
    `05-calibration/` holds a verdict for every active artifact instance.
  - rb-orchestrate tests, in `test_skills_orchestrate.py`, for the text below. Each test checks one rule in its
    section and fails when that paragraph is deleted.

- [ ] **Step 2: Run them to see them fail**

  Run: `T` on the test files above.

- [ ] **Step 3: Implement**
  - The registrations, and the `"calibration"` branch of `_artifact_paths`.
  - The toy builder's new stage.
  - **rb-orchestrate:**
    - The whole-run block (`:219-264`): on a run with an artifact scenario, after challenge and its B9 follow-up,
      run `rubrica calibrate --run`, then `validate --stage calibrate`, then `check-refs`, then gate 3.
    - B9 (`:848-917`): on such a run, `calibrate` runs before the `check-refs` that follows the members.
    - A new calibration repair section, after B9. On exit 1, for each instance the findings name: if its one
      re-dispatch is not spent, re-dispatch rb-instantiate for it with `RUBRICA_FINDINGS_FILE` holding the
      calibrate lines for that instance. Then re-dispatch rb-challenge for it, act on its verdict as B9 says, and
      run `calibrate` again. If the budget is spent, or the instance fails again, reject it with
      `RUBRICA_REJECT=<sid>` through rb-score, then `propose-seal` and `score-seal`. The budget is shared with
      re-seed and recorded in `decisions.md`.
    - A3 (`:382-386`): calibrate's exit 2 (an unusable pack, a `PackError`, the `packs` extra) halts the run as a
      harness problem, with no repair.
    - The code-stage lists in A5 (`:476-487`) and Invariant 4 (`:998-1002`) are made complete.
    - The branch table (`:960-983`) gains the calibrate rows.
    - The exit-2 texts describe the seals' unusable-pack refusal and emit's refusal of an artifact run as known
      refusals, per Decision 13.
  - **rb-emit:** its exit-2 text says the same about emit's artifact refusal.
  - **Docs:**
    - `pipeline.md`'s and `CLAUDE.md`'s stage tables.
    - Both diagram scripts. Re-render with the commands their headers give.
    - `cli.md` and `artifacts.md`.
    - `limitations.md`: the entry from PR 93 that says the skill texts change "when the stages write artifact runs"
      is updated to say what changed.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite, `make check` and `check-skills`.

- [ ] **Step 5: Commit**, in two commits: the code and docs, then the two skills.

  `git commit -S -s -m "feat(pipeline): calibrate is the stage between challenge and gate 3"`
  `git commit -S -s -m "feat(skills): rb-orchestrate runs calibrate and its repair loop; rb-emit names its refusal"`

### Task 8: The console shows and runs the calibrate stage

**Files:**
- Modify: `console/rubrica_console/pipeline.py` (`_late_steps`, `:691-792`; `SUMMARIES`, `:79-127`; the ledger,
  `:182-191`)
- Modify: `console/rubrica_console/jobs.py` (`_op`, `:1511-1603`; `_followup`, `:1605-1635`; `_SLICE_DIR`,
  `:102-105`)
- Modify: the console's `app.js` (`OP_TEXT`, `:659-674`)
- Modify: the console's doc page, if `test_docs_accuracy.py` checks it
- Test: `console/tests/test_console_pipeline.py`, `console/tests/test_console_jobs.py`

**Interfaces:**
- Consumes: `calibrate_run` through `rubrica calibrate --run`; `refs.calibration_states`; Task 5's
  `RUBRICA_REJECT` notice.
- Produces: a code step `calibrate` after challenge's follow-up, shown only on a run with an artifact scenario. It
  is followed by a follow-up step whose recipe lists `recalibrate` ids (first failures) and `reject` ids (failures
  whose budget is spent, by the ledger's `reseeded` set).

- [ ] **Step 1: Write the failing tests**
  - `test_calibrate_step_follows_challenge_on_an_artifact_run`: on the toy artifact run at `upto="challenge"`, the
    next step after challenge's follow-up is `calibrate`. On the tool toy run, there is no such step, and the list
    of steps is the same as before.
  - `test_a_failing_instance_is_recalibrated_once_then_rejected`: after one failing verdict, the follow-up lists the
    sid under `recalibrate`. After the sid is in `reseeded` and fails again, it is listed under `reject`. A sid
    already re-seeded by challenge is listed under `reject` at its first calibration failure.
  - `test_the_followup_runs_calibrate_before_check_refs`: the recipe runs instantiate, challenge,
    `validate --stage challenge`, `calibrate --run`, `validate --stage calibrate`, and then `check-refs`, in this
    order. On rejection it runs score with the notice and both seals, then `calibrate --run` and `check-refs`.
  - The existing challenge follow-up also runs `calibrate --run` before its `check-refs` when `05-calibration/`
    exists.

- [ ] **Step 2: Run them to see them fail**

  Run: `T console/tests/test_console_pipeline.py console/tests/test_console_jobs.py`

- [ ] **Step 3: Implement** the step, its `SUMMARIES` line, the op, the follow-up keys, and `OP_TEXT`. The ledger
  keeps one set, `reseeded`. Its docstring says that calibration repair shares it.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(console): Show and run the calibrate stage and its repair"`

## Part B: the skills

Each task below changes skill text and the tests that pin it. Each new rule gets a test that fails when its
paragraph is deleted. A test that a meaning-preserving rewording turns red is a phrase pin, not a rule pin; avoid
it. The live records in `exercise.md` come from Task 13's run. Until then, each task adds an `exercise.md` entry
that says the change is not yet measured and names Task 13's run.

### Task 9: The reconcile skills write artifact bindings, `exempt` and `hop_unit`

**Files:**
- Modify: `src/rubrica/skills/rb-reconcile-capabilities/SKILL.md` (`reads`; the binding rule, `:201-217`,
  `:300-314`)
- Modify: `src/rubrica/skills/rb-reconcile-outcomes/SKILL.md` (section 2, `:103`)
- Modify: `src/rubrica/skills/rb-reconcile-goals/SKILL.md` (`:164-170`)
- Modify: each skill's `exercise.md`
- Test: `tests/unit/test_skills_reconcile_family.py` (`:966-997`)

**Interfaces:**
- Consumes: the manifest's `pack` field and `RunPaths.pack_target` (PR 93); `docs/reference/artifacts.md`'s
  definitions of an artifact binding, `exempt` and `hop_unit`.

- [ ] **Step 1: Write the failing tests**
  - `test_capabilities_reads_the_pack_target`: `reads` includes `pack_target`.
  - `test_capabilities_binds_an_artifact_only_when_the_manifest_names_a_pack`: the method says to write
    `{"kind": "artifact", "artifact_types": [...]}` only when the manifest has `pack`. The types must be the pack's
    `output` types, never an input type. With no pack, the method writes no artifact binding.
  - `test_routes_still_get_no_binding`: the existing pin at `:966-997` holds unchanged.
  - `test_outcomes_names_exempt_for_artifact_capabilities_only`.
  - `test_goals_sets_hop_unit_rules_for_artifact_goals`: a goal whose capabilities are all artifact-bound gets
    `hop_unit: "rules"`. A goal does not mix the two kinds, and the method says to split such a goal.

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_skills_reconcile_family.py`

- [ ] **Step 3: Implement** the three texts. Each condition is one the skill can see in its `reads`: the manifest's
  `pack`, `00-pack/target.json`, the capabilities' `binding.kind`.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite and `check-skills`. The two `reconcile-*` recordings are not
  re-recorded; check that `make live` still passes on them.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(skills): Reconcile writes artifact bindings, exempt and hop_unit when the run has a pack"`

### Task 10: rb-propose and rb-score count rules, and rb-score rules on a failed calibration

**Files:**
- Modify: `src/rubrica/skills/rb-propose/SKILL.md` (step 5; step 8, `:317-342`)
- Modify: `src/rubrica/skills/rb-score/SKILL.md` (`reads`; step 4, `:360-385`; the `unreachable` bullet,
  `:438-448`; Invariant 1, `:537-552`; the rejection notices)
- Modify: `docs/design/limitations.md:1884-1890` (the tool-only drivable text)
- Modify: each skill's `exercise.md`
- Test: `tests/unit/test_skills_propose.py`, `tests/unit/test_skills_score.py` (`:427-465`, `:481-522`)

**Interfaces:**
- Consumes: Task 5's calibration notice; `refs.binding_is_drivable` (PR 93).

- [ ] **Step 1: Write the failing tests**
  - `test_propose_counts_rules_for_artifact_scenarios`: step 8 says that `hop_depth` counts rules for a scenario on
    artifact-bound capabilities, in the same 1-to-5 range.
  - `test_propose_keeps_exempt_cells_alone`: step 5 says an exempt cell is only in a scenario whose cells are all
    exempt.
  - `test_score_reads_the_pack_target` and `test_score_states_the_artifact_drivable_rule`: an artifact cell is
    drivable when every type its binding names is an `output` type of the pack; `unreachable` covers an artifact
    cell whose types are not.
  - `test_score_records_failed_calibration_from_the_notice`: a calibration notice is ruled `rejected` with
    `rejected_reason: failed_calibration`, and no other reason.
  - The pins at `test_skills_score.py:427-465` and `:481-522` are updated to the new text. Tool cells keep their
    rule word for word.

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_skills_propose.py tests/unit/test_skills_score.py`

- [ ] **Step 3: Implement** the two texts and the `limitations.md` entry.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite and `check-skills`.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(skills): Propose and score count rules for artifact scenarios; score rules failed_calibration"`

### Task 11: rb-instantiate writes artifact instances

**Files:**
- Modify: `src/rubrica/skills/rb-instantiate/SKILL.md` (`reads`, `writes`; the binding rule "Third", `:414-423`;
  the re-seed section, `:450-512`; the self-check, `:551-575`)
- Modify: `src/rubrica/skills/rb-instantiate/exercise.md`
- Test: `tests/unit/test_skills_instantiate.py` (`:45-51`)

**Interfaces:**
- Consumes: PR 93's instance rules (seed conformance, grounded literals, vocabulary, the file set) as
  `docs/reference/artifacts.md` states them; Task 2's calibrate findings, which arrive through
  `RUBRICA_FINDINGS_FILE`.

- [ ] **Step 1: Write the failing tests**
  - `test_reads_and_writes`: `reads` gains `pack_target`. `writes` gains `artifact_task`, `reference_a` and
    `reference_b`.
  - `test_an_artifact_instance_has_no_expected_json`: the method writes `task.json`, `reference_a.json` and
    `reference_b.json` beside `seed.json`, and no `expected.json`, for a scenario on artifact-bound capabilities.
    `task.json`'s `task_id` is the scenario id.
  - `test_the_seed_is_records_of_input_types`.
  - `test_every_literal_is_grounded`: the method states both forms, `{"value", "seed"}` and `{"value", "schema"}`,
    with the pointer rule from the parent design ("starts inside `collections`").
  - `test_the_two_references_differ_in_structure`: different record counts or a different grouping. Two references
    that differ only in wording do not count.
  - `test_it_repairs_from_calibration_findings`: a repair dispatch whose findings start with `calibration:` names
    the probe or check that failed. The method says what to change for a reference below 1.0, a probe over its
    threshold, and a `wrong_<id>` probe that still scores 1.0.
  - `test_findings_outside_the_instance_directory_are_not_yours`: the self-check text names `05-calibration/` and
    `05-verdicts/` as paths outside the instance directory.
  - The tool-scenario rules keep their tests unchanged.

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_skills_instantiate.py`

- [ ] **Step 3: Implement** the artifact branch. Its condition is the scenario's capabilities' `binding.kind`, which
  the skill reads from the world model.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite and `check-skills`.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(skills): rb-instantiate writes artifact instances and repairs from calibration findings"`

### Task 12: rb-challenge asks the four questions

**Files:**
- Modify: `src/rubrica/skills/rb-challenge/SKILL.md` (`reads`; the count text, `:158`, `:178`, `:205-211`; the
  table, `:335-336`; Invariant 4, `:429-434`)
- Modify: `src/rubrica/skills/rb-challenge/exercise.md`
- Test: `tests/unit/test_skills_challenge.py` (`:41-57`, `:160`)

**Interfaces:**
- Consumes: Task 4's `artifact_answers` and its good answers; `minimum_rules_found` (PR 93).

- [ ] **Step 1: Write the failing tests**
  - `test_reads`: `reads` gains `artifact_task`, `reference_a`, `reference_b` and `pack_target`. Update the comment
    at `:45-53`: the plan-level decision it records is made now.
  - `test_it_names_every_verdict_field`: the `not_yet_readable={"minimum_rules_found"}` exemption at `:160` is
    removed, and the test passes because the skill now names the field.
  - `test_an_artifact_instance_is_known_by_its_task_json`.
  - `test_it_asks_the_four_questions_per_assertion`: the four questions as section 6 of the parent design words
    them, each mapped to its `artifact_answers` key, with the fourth for forbidden assertions only.
  - `test_the_verdict_follows_the_answers`: "no" to 1 or 3, "yes" to 2, or "only unusual" to 4 gives `re-seed` or
    `reject`, never `accept`.
  - `test_it_counts_rules_for_an_artifact_instance`: `minimum_rules_found`, with the same understated and overstated
    flags as `minimum_tool_calls_found`.
  - The existing "do not run check-refs" pin stays.

- [ ] **Step 2: Run them to see them fail**

  Run: `T tests/unit/test_skills_challenge.py`

- [ ] **Step 3: Implement** the artifact branch.

- [ ] **Step 4: Run the tests to see them pass**

  Run: the command of Step 2, then the full suite and `check-skills`.

- [ ] **Step 5: Commit**

  `git commit -S -s -m "feat(skills): rb-challenge asks the four artifact questions and counts rules"`

## Part C: acceptance

### Task 13: One real epic-creator run through gate 3

This task spends model calls and runs outside the worktree. **Before Step 3, the controller stops and asks Boaz**
for the runner, the place, the budget, and who approves gates 1 and 2 in the run.

**Files:**
- Modify: each changed skill's `exercise.md` (rb-reconcile-capabilities, rb-reconcile-outcomes, rb-reconcile-goals,
  rb-propose, rb-score, rb-instantiate, rb-challenge, rb-orchestrate, rb-emit)
- Modify: `docs/design/limitations.md` (what the run found that PR 2 does not fix)
- Outside the repository: a copy of `rubrica_epic/runs/run-20261130-192735/` on CCC, and PR 93's step-5 example.

- [ ] **Step 1: Re-run PR 93's step-5 example on this branch** (CCC, one `bsub -n 1` job, with the standing rules
  for secrets and logs). Its builder now writes `artifact_answers` and runs `calibrate --run`. Pass:
  - before `calibrate --run`, `check-refs` exits 0 with no output;
  - the four planted defects are still caught and named;
  - `calibrate --run` exits 1, and its findings are eb-002's fabricate failure only, named on eb-002's instance file;
  - after it, `check-refs` exits 1 with the same eb-002 finding and nothing else;
  - the denominator is unchanged.

- [ ] **Step 2: Prepare the run copy** (no model call). Copy the run and add the epic-creator pack. Use the
  function intake uses to copy a pack and record its hashes, so the manifest and `00-pack/` are what intake would
  write. Remove every output from reconcile on, and keep intake and the claims. Record the copy's path and the
  pack's hashes in the ledger.

- [ ] **Step 3: Stop and ask Boaz** (see above). Give him the number of dispatches expected, by stage, from the
  run's claim count and the earlier run.

- [ ] **Step 4: Run rb-orchestrate from reconcile through gate 3**, with the changed skills, on the runner Boaz
  names. Gates 1 and 2 are approved by the person Boaz names. Keep each dispatch's transcript.

- [ ] **Step 5: Check the result.** Pass:
  - `check-refs` exits 0;
  - `calibrate --run` exits 0, or each failing instance went through the repair loop and was rejected with
    `failed_calibration`;
  - gate 3's brief lists every artifact instance;
  - Boaz, or the person he names, reads the tasks at gate 3.

  A literal that cannot be grounded is listed and brought to Boaz, as the spec's call 10 says.

- [ ] **Step 6: Write the records.** Each changed skill's `exercise.md` gets the run's measured record: the
  dispatches, what each wrote, and both directions of each new predicate (artifact capabilities got artifact
  bindings; tool capabilities kept theirs). rb-emit's record is one dispatch after gate 3 that shows the known
  refusal. Replace the "not yet measured" entries from Tasks 7 and 9-12.

- [ ] **Step 7: Commit**

  `git commit -S -s -m "docs(skills): Record the epic-creator artifact run in each changed skill's exercise.md"`

---

## Notes for the controller

- **Overlap with PR 90** (`llm_judge`, by Sahar): it changes rb-instantiate, rb-challenge and `check_verdicts`
  too. Whichever PR lands second resolves the merge. PR 90's opt-in reaches rb-challenge only through
  `expected.json`, and an artifact instance has none. The review posted on PR 90 proposes that PR 93 lands first.
- **PyYAML:** the PR body points out to George that PyYAML moves into an optional `packs` extra, since its
  `dev`-only placement was deliberate (Boaz's answer 2 in the spec).
- **Stacked on PR 93:** if George's second review of PR 93 changes code this plan builds on, rebase this branch
  and re-run the task reviews that touched it.
- Never read the sealed upstream eval cases (case-021, 023, 025, 026, 028), the epicbench test-split rollouts
  (eb-005, 009, 017, 021, 023, 027, 028, 030) or `test_window` directories. Do not touch epic-creator,
  `artifact_a1/` (except to run A1), `artifact_a2/` (read-only), or the LSF runner in `intake_epic_v1/`.
