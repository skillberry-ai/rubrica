# Artifact binding, stage S3, PR 1: a valid artifact run — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every deterministic part of an artifact run: the target pack in the run, artifact and system bindings in
the world model, drivable counts that know them, and check-refs rules that accept a valid artifact run and refuse
an invalid one with a finding that names the right file. An epic-creator example, built outside the repository,
is the acceptance test.

**Architecture:** The target pack gets roles (`output`, `input`), input record types and a grounding-only `values`
key. Intake copies the pack into the run as `00-pack/` and records its file hashes in the manifest. Code that
checks a run reads only the copy's `target.json`, as JSON; only `calibrate` imports pack code. A binding gets a
`kind` (`tool`, `artifact`, `system`). `refs.binding_is_drivable` learns the two new kinds, and all its consumers
change in one commit. check-refs learns artifact scenarios (one binding kind per scenario, the `exempt` rule, hop
units), artifact instances (`task.json` and two reference graphs, checked with S1's verifier), and grounded
literals. A second toy target, built through the real intake and seals, is the running example for every task.

**Tech Stack:** Python 3.13, stdlib, `jsonschema` (already a dependency), pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-13-artifact-binding-s3-design.md`, section "PR 1: a valid artifact run",
with "Corrections to the parent design" and "Calls made in this design". The parent design is
`docs/superpowers/specs/2026-12-03-artifact-binding-design.md`; read its sections 2 and 3 before Task 6.

## Decisions made while planning

These settle what the spec leaves open. Each one is binding for the tasks.

1. **Seed pointers in an artifact literal start inside `collections`:** `{"value": "HLR-3", "seed": "/hlrs/2/id"}`
   points at `seed["collections"]["hlrs"][2]["id"]`. This is the parent design's form, and S1's tests use it. Tool
   scenarios keep their pointers from the seed's root (`/collections/...`).
2. **A schema literal names the field it sits under:** `{"value": "Investigation", "schema": "type"}` is valid only
   under the field `type`, and its value must be in that field's `enums` or `values` for the selector's artifact
   type (the selector's `type`, or the target's `main_type`).
3. **`role` is optional and defaults to `output`,** so S2's packs (the toy pack and A2's epic-creator pack) load
   unchanged. The `main_type` must be an output type.
4. **An input type** is `{"role": "input", "records": {<collection>: {"required": [...], "optional": [...]}}}`.
   `optional` defaults to `[]`. It carries none of the output keys (`required_fields`, `enums`,
   `vocabulary_fields`, `list_fields`, `values`). Two input types may not declare the same collection.
   epic-creator's `strategy` record needs `optional`: a seed has `problem` or `body`, not both.
5. **`values`** is `{field: [scalar, ...]}` on an output type: a non-empty list of distinct strings, numbers,
   booleans or nulls, compared with `va.same`. A field may not be in both `enums` and `values`. `values` changes no
   score.
6. **`render_input.py` is optional in PR 1.** `pack.Pack` gets `render_input: Callable[[dict], dict[str, str]] |
   None`. The toy pack has one. epic-creator's is written when it is first used (smoke, in S4).
7. **Only `calibrate` imports pack code.** Intake checks a pack with `pack.read_pack_target`, which reads the files
   and `target.json` and imports nothing. check-refs reads the run copy's `target.json` as JSON.
8. **The run's pack.** The copy is `00-pack/` (`RunPaths.pack_dir`, `RunPaths.pack_target`). The manifest gets an
   optional top-level `pack: {"files": {<file name>: <sha256>}}`. Intake copies only the files in
   `pack.PACK_FILES` and `pack.OPTIONAL_FILES`, with `shutil.copyfile`. It refuses a pack directory with any other
   entry except `__pycache__`, with exit 2. `--pack` belongs to the `--input` path; `--run` refuses it, as it
   refuses the other `--input` options. `admit_from_triage` keeps the manifest's `pack` field.
9. **A system binding** is `{"kind": "system", "name": <the endpoint or function, as the claims name it>}`. S4
   may add keys when its emitter needs them.
10. **A scenario's binding kind** is the kind shared by every capability it names. A scenario that mixes kinds is
    a finding. An artifact scenario's instance holds `seed.json`, `task.json`, `reference_a.json` and
    `reference_b.json`; a tool scenario's holds `seed.json` and `expected.json`. Any other file set is a finding.
    The rationale rule stays as it is today for both kinds.
11. **Drivability classes.** The brief keeps its three classes and their labels, and adds three: `ARTIFACT`
    (drivable), `OFF_PACK` and `SYSTEM` (not drivable). Every surface prints the three old classes as today and a
    new class only when its count is not zero, so a tool-only run's text does not change. `EXCLUDED_HEADER`
    becomes "Capabilities excluded from the denominator (not drivable)".
12. **Two skill sentences.** Tests require rb-reconcile-outcomes to name every outcome class and rb-challenge to
    name every verdict field. So Task 3 adds one sentence that names `exempt` and Task 8 one that names
    `minimum_rules_found`. Each sentence only limits the new value to artifact-bound capabilities, so no tool run
    changes. Each is measured in both directions, as `CLAUDE.md` asks. No recording is re-recorded (the spec's
    "Recorded fixtures").
13. **New artifact kinds.** `artifact-task` (`task.json`, schema `artifact-task-0.1.json`, closed root) and
    `reference` (`reference_a.json` and `reference_b.json`, schema `record-graph-0.1.json`, open root as in S1's
    verifier, so it joins `OPEN_ROOT_KINDS`). Each schema checks only the root keys and the `contract`. The full
    rules come from `va.task_problems` and `va.graph_problems`, which check-refs calls with the run's pack target.
    Neither kind joins a `STAGE_ARTIFACTS` row: PR 2 decides what rb-instantiate declares.
14. **The epic-creator example builds its run the way `tests/toy.py` does:** a copy of the existing run, the pack
    attached with intake's helper, the artifact capabilities added to the reconcile parts, and then the real
    `reconcile.seal`, `rounds.seal_scenarios` and `rounds.seal_score`. Scenarios and instances come from the 30
    A2 task directories.

## Paths

| Name | Mac | CCC |
|---|---|---|
| Rubrica | `/Users/boazc/workarea/Python/skillberry_ai/rubrica` (branch `feat/artifact-binding-s3`) | a worktree of the pushed branch: `$W3=/dccstor/knewedge2/boazc/workarea/python/skillberry_ai/rubrica-wt/artifact-s3` |
| The example | `/Users/boazc/workarea/Python/skillberry_ai/artifact_s3/` (no git) | `$B/artifact_s3/`, copied with rsync |
| A2 (read only) | `/Users/boazc/workarea/Python/skillberry_ai/artifact_a2/` | `$B/artifact_a2/` |
| The epic-creator run (read only) | — | `$B/rubrica_epic/runs/run-20261130-192735/` |

`$B=/dccstor/knewedge2/boazc/workarea/python/skillberry_ai/cap-evolve-epic-worktrees`. CCC is reached with
`ssh ccc-login2.pok.ibm.com '...'`.

## Global Constraints

- Python ≥ 3.13. ruff: `line-length = 100`, `select = ["E","F","I","UP","B","SIM"]`. Split long strings; never add
  `noqa`. Never commit with `--no-verify`.
- The three gates: `make test` green, `make check` clean, `uv run rubrica check-skills` exit 0. On the Mac, run
  tests with this prefix: `env $(env | cut -d= -f1 | grep -E '^GIT_CONFIG_' | sed 's/^/-u /') BROWSER=true
  PYTHONPATH=/Users/boazc/workarea/Python/skillberry_ai/rubrica/src`, with bash ≥ 4 on `PATH`. Stop only the
  dashboard servers you started.
- `src/rubrica/suite/verify_artifacts.py` does not change. Import it as `from rubrica.suite import
  verify_artifacts as va`. Compare grounded values with `va.same`, never with `==`.
- Code stages stay deterministic: no clock, no random state, no model call, no network. Iterate in document order
  or sorted order, never in set order.
- The exit-code contract for every changed subcommand: 0 clean; 1 findings, one per line on stdout, each naming
  the file it blames; 2 a usage error or an unreadable input. A 1 never has empty stdout. The unreadable-input
  paths of `cli.py`, `validate.py`, `refs.py` and `paths.py` are tested.
- check-refs never raises on a malformed or hand-edited artifact. It gives a finding, or exit 2 for an unreadable
  file.
- A tool-only run gives the same numbers and the same text as before. `tests/fixtures/toy/` does not change.
- No skill changes its behavior. The only skill edits are the two sentences of decision 12.
- `test_docs_accuracy.py` passes at every commit, so each task updates its own documents.
- Commits: `git commit -S -s`, with the trailer `Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>`. Never
  `Co-Authored-By`. If signing fails, stop and report. Subject style: `feat(refs): Add ...`.
- User-facing docs: no hand-typed test counts, no heading that counts something that grows, no citation of
  `docs/superpowers`, no bare `#N`. No tracker citation (`#NN`) in any `.py` under `src/` or `tests/`.
  `docs/superpowers/` is add-only.
- No push, PR or comment without Boaz's word. Task 9 needs one OK: pushing `feat/artifact-binding-s3` to `fork`,
  so CCC can check it out.
- CCC: single test files and lint only on the login node. Everything else through `bsub -n 1`, with
  `env $(env | cut -d= -f1 | grep -E 'TOKEN|KEY|SECRET|PASSWORD|ANTHROPIC|^GIT_CONFIG_' | sed 's/^/-u /')` in front,
  and `-o /dccstor/knewedge2/boazc/ccc_logs/%J.stdout -e /dccstor/knewedge2/boazc/ccc_logs/%J.stderr`. Wait with a
  background loop that polls `bjobs` every 60 s or more. Never print environment variables.
- Data rules: never read the sealed upstream eval cases case-021, 023, 025, 026, 028. Never read epicbench
  rollouts of the test-split tasks eb-005, 009, 017, 021, 023, 027, 028, 030, or any `test_window` directory.
  Seeds, contracts and the stored probes under `build/eb-*/outputs/` are allowed for every task.

## Review Focus

The inputs most likely to break this for a user, each pinned by a test in the task named:

1. **A consumer that is not told the pack's output types.** World-only callers get `output_types` as a keyword
   with an empty default, so a caller that forgets it counts an artifact cell as not drivable, with no error.
   Expected: every consumer counts the toy artifact cell. Task 4
   (`test_every_drivable_consumer_counts_the_artifact_cell`, one case per consumer).
2. **An artifact binding in a run whose pack is missing, unreadable or malformed.** Expected: a finding on the
   world model ("the run has no target pack", or the pack's own finding), the brief counts the capability as
   `OFF_PACK`, and nothing raises. Task 3 (`test_artifact_binding_without_a_pack_is_a_finding`), Task 4
   (`test_run_output_types_is_empty_for_a_malformed_pack_target`).
3. **A seed pointer that almost matches.** A pointer to `1` for the value `true`, a pointer with `~0` or `~1`
   escapes, an index past the end, a pointer to an object or a list. Expected: only the exact scalar grounds the
   literal; each other case is one finding at the literal's pointer. Task 7
   (`test_seed_pointer_edge_cases`, parametrized).
4. **A literal deep in an assertion.** A grounded literal in a list `where` value, inside `reached_by.from`, inside
   an `all_of`. Expected: the walker finds it and reports the exact JSON pointer. Task 7
   (`test_walker_finds_every_literal_position`).
5. **Unreadable artifact files.** `00-pack/target.json`, `task.json` or `reference_b.json` at mode `000`. Expected:
   check-refs and validate exit 2 and name the file. Task 2 (`test_check_refs_exits_2_on_an_unreadable_pack_copy`),
   Task 6 (`test_check_refs_exits_2_on_an_unreadable_artifact_instance_file`).

---

## File structure

**In the repository (branch `feat/artifact-binding-s3`):**

| File | Change |
|---|---|
| `src/rubrica/pack.py` | Roles, input types, `values`, optional `render_input.py`; `read_pack_target`; pure helpers. |
| `src/rubrica/paths.py` | `pack_dir`, `pack_target`, `artifact_task(sid)`, `reference_a(sid)`, `reference_b(sid)`. |
| `src/rubrica/intake.py`, `src/rubrica/cli.py` | `--pack`; `copy_pack`; the manifest field. |
| `src/rubrica/schema/manifest-0.1.json`, `world-model-0.1.json`, `verdict-0.1.json` | The new fields. |
| `src/rubrica/schema/artifact-task-0.1.json`, `record-graph-0.1.json` (new) | The two new kinds. |
| `src/rubrica/validate.py` | The new kinds; `_artifact_paths` by instance kind. |
| `src/rubrica/refs.py` | `check_pack`, binding checks, drivable, scenario and instance checks, grounding, verdicts. |
| `src/rubrica/rounds.py`, `reconcile.py`, `brief.py`, `summary.py`, `summary_html.py`, `review.py`, `emit.py`, `target_brief.py` | The drivable consumers and the verdict readers. |
| `src/rubrica/skills/rb-reconcile-outcomes/SKILL.md`, `rb-challenge/SKILL.md` | One sentence each (decision 12). |
| `tests/fixtures/toy-artifact-pack/` | Input type `brief`, `values`, `render_input.py`. |
| `tests/fixtures/toy-artifact/planner.md` (new) | The toy artifact target's one input. |
| `tests/toy_artifact.py` (new) | `build_toy_artifact_run`, the running example. |
| `tests/unit/test_*.py` | Named in each task. |
| `docs/reference/artifacts.md`, `cli.md`, `docs/concepts/artifact-contract.md`, `glossary.md`, `docs/design/rationale.md`, `limitations.md` | Each task's docs. |

**Outside the repository (`artifact_s3/`):** the epic-creator pack with roles and `values`, the grounding pass,
the hand-written artifact capabilities, the run builder, the planted defects, and their tests (Task 9).

---

## Task 1: The pack format: roles, input types, values, `render_input`

**Files:**
- Modify: `src/rubrica/pack.py`, `tests/fixtures/toy-artifact-pack/target.json`
- Create: `tests/fixtures/toy-artifact-pack/render_input.py`
- Test: `tests/unit/test_pack.py`
- Docs: `docs/reference/artifacts.md` ("The target pack")

**Interfaces:**
- Produces (in `rubrica.pack`):
  ```python
  OPTIONAL_FILES = ("render_echo.py", "render_input.py")
  def read_pack_target(root: Path) -> dict          # file checks + target checks, imports nothing; PackError
  def target_extension_problems(target: dict) -> list[str]   # roles, records, values (decisions 3-5)
  def output_types(target: dict) -> frozenset[str]           # role "output" or no role
  def input_records(target: dict) -> dict[str, dict]         # collection -> {"required": [...], "optional": [...]}
  def allowed_values(target: dict, rtype: str, field: str) -> list   # enums[field] + values[field], in that order
  Pack.render_input: Callable[[dict], dict[str, str]] | None
  ```
  `load_pack(root)` calls `read_pack_target(root)`, then imports the modules. The three pure helpers assume a
  target that `target_extension_problems` accepted.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_pack.py`:
  - `test_toy_pack_target_is_target_plus_its_additions`: replace the exact-equality test. The toy `target.json`
    equals `TARGET` plus `tags`, `blocks`, `"role": "output"` on `item` and `summary`, an input type
    `"brief": {"role": "input", "records": {"areas": {"required": ["name"]}}}`, and
    `"values": {"extra": [true, false]}` on `item` (`extra` is the toy's field derived from the id).
  - `test_output_and_input_helpers`: `output_types(toy) == {"item", "summary"}`;
    `input_records(toy) == {"areas": {"required": ["name"], "optional": []}}`;
    `allowed_values(toy, "item", "kind") == ["build", "study"]`; `allowed_values(toy, "item", "extra") == [True,
    False]`; `allowed_values(toy, "item", "name") == []`.
  - `test_target_extension_problems` (parametrized, one problem each): an unknown role; a `main_type` with role
    `input`; an input type without `records`; an input type with `enums`; an output type with `records`; a
    collection declared by two input types; `values` with an empty list, a duplicate (`[true, true]`), a list
    value, or NaN; a field in both `enums` and `values`. Each gives exactly one problem that names the type and the
    key.
  - `test_a_target_without_roles_still_loads`: `load_pack` on a copy of the toy pack with every `role` and the
    input type removed succeeds (S2's packs keep working).
  - `test_read_pack_target_imports_nothing`: on a pack copy whose `parse_output.py` raises at import,
    `read_pack_target` returns the target, and `load_pack` raises `PackError`.
  - `test_load_pack_reads_the_optional_render_input`: the toy pack's `render_input({"schema_version": "0.1",
    "collections": {"areas": [{"name": "north"}]}})` returns `{"brief.md": ...}` holding `north`; a pack without
    the file has `render_input is None`.

- [ ] **Step 2: Run them; they fail.** `<prefix> uv run pytest tests/unit/test_pack.py -q`. Expected: FAIL
  (missing names, toy target differs).

- [ ] **Step 3: Implement** the helpers and the toy pack changes. `render_input.py` writes `brief.md` with one
  `area: <name>` line per record of `areas`, in seed order.

- [ ] **Step 4: Run** `test_pack.py`, `test_calibrate.py`, `test_cli_calibrate.py` and the probe tests. Expected:
  PASS. S2's tests must pass with the extended toy pack.

- [ ] **Step 5: Docs.** In artifacts.md "The target pack": roles, input types, `values` (grounding only, no score
  effect), `render_input.py` (optional). Remove "no run names one yet" only in Task 2.

- [ ] **Step 6: Commit** `feat(pack): Add roles, input types, values and render_input to the target pack`.

## Task 2: Intake takes the pack, and check-refs checks the run's copy

**Files:**
- Modify: `src/rubrica/paths.py`, `src/rubrica/intake.py`, `src/rubrica/cli.py`, `src/rubrica/refs.py`,
  `src/rubrica/schema/manifest-0.1.json`
- Test: `tests/unit/test_intake_pack.py` (new), `tests/unit/test_refs_pack.py` (new),
  `tests/unit/test_refs_readable.py`
- Docs: `docs/reference/cli.md` (`rubrica intake`), `docs/reference/artifacts.md` (`manifest`, "The target pack"),
  `docs/concepts/artifact-contract.md` (the run tree)

**Interfaces:**
- Consumes: `pack.read_pack_target`, `pack.PACK_FILES`, `pack.OPTIONAL_FILES`.
- Produces:
  ```python
  RunPaths.pack_dir -> Path                     # root / "00-pack"
  RunPaths.pack_target -> Path                  # pack_dir / "target.json"
  intake.copy_pack(pack: Path, run: RunPaths) -> dict   # -> {"files": {name: sha256}}; PackError
  intake.intake(..., pack: Path | None = None) -> RunPaths
  intake.register(..., pack: dict | None = None)
  refs.check_pack(run: RunPaths) -> list[Finding]
  refs.run_pack_target(run: RunPaths) -> dict | None   # the copy's target.json when the manifest names a pack
                                                       # and the target passes both checks, else None
  ```

- [ ] **Step 1: Write the failing tests.**
  - `test_intake_copies_the_pack_and_records_hashes`: intake with `--pack <toy pack>` gives `00-pack/` with exactly
    the pack's known files, and `manifest["pack"]["files"]` maps each name to its sha256. `__pycache__` is not
    copied.
  - `test_intake_refuses_a_bad_pack_and_leaves_no_run`: a missing `target.json`, an unknown file `notes.txt`, a
    target with an input `main_type`. Each exits 2 with a message naming the problem, and `runs_dir` holds no new
    run.
  - `test_intake_without_a_pack_is_unchanged`: the manifest has no `pack` key, and there is no `00-pack/`.
  - `test_run_refuses_pack`: `rubrica intake --run R --pack P` exits 2, as for the other `--input` options.
  - `test_admit_from_triage_keeps_the_pack`: on a triage run minted with a pack, the manifest after admission
    still has the same `pack` field.
  - `test_manifest_pack_file_names_match_the_pack_module`: the schema's `propertyNames` enum equals
    `PACK_FILES + OPTIONAL_FILES`.
  - `test_check_pack` (parametrized; each one finding, naming the file shown): a file edited after intake
    (`00-pack/render_output.py`, "changed since intake"); a recorded file deleted (that file); an extra file in
    `00-pack/` (that file); a `00-pack/` with no `pack` field in the manifest (`00-pack`); a `target.json` that
    `target_extension_problems` rejects (`00-pack/target.json`). A clean run gives `[]`.
  - `test_check_refs_exits_2_on_an_unreadable_pack_copy`: `00-pack/target.json` at mode `000` gives exit 2 and
    names it. Add the pack copy's files to `_readable_targets`, and to the hand list in `test_refs_readable.py`.
  - `test_run_pack_target`: the dict for a clean run; `None` for a run without a pack, and for a copy whose
    `target.json` does not parse or fails a check.

- [ ] **Step 2: Run them; they fail.**

- [ ] **Step 3: Implement.** Check the pack with `read_pack_target` before the run directory is made. Call
  `check_pack` in `check_all` right after `check_inputs`. `run_pack_target` never raises.

- [ ] **Step 4: Run** the new tests, `test_manifest_stages.py`, `test_refs_states.py`, `test_intake*.py`,
  `test_docs_accuracy.py`. Expected: PASS.

- [ ] **Step 5: Docs.** cli.md: `--pack DIR`, and replace "the five flags above are illegal alongside" with
  wording that does not count them. artifacts.md: the manifest's `pack` field; in "The target pack", replace
  "no run names one yet" with how intake copies the pack into the run. artifact-contract.md: `00-pack/` and its files in the run tree.

- [ ] **Step 6: Commit** `feat(intake): Copy a target pack into the run, and check the copy in check-refs`.

## Task 3: World model: binding kinds, `exempt`, `hop_unit`, and the toy artifact target

**Files:**
- Modify: `src/rubrica/schema/world-model-0.1.json` (`$defs.binding`, `$defs.outcome_class`, `$defs.goal`),
  `src/rubrica/refs.py` (`check_world_model`), `src/rubrica/target_brief.py` (`_OUTCOME_LABELS`),
  `src/rubrica/skills/rb-reconcile-outcomes/SKILL.md`
- Create: `tests/fixtures/toy-artifact/planner.md`, `tests/toy_artifact.py`
- Test: `tests/unit/test_world_model_bindings.py` (new), `tests/unit/test_refs_states.py`,
  `tests/unit/test_schema_part_sharing.py`, `tests/unit/test_validate.py`
- Docs: artifacts.md (`world-model`, `capabilities-part`, `outcomes-part`, `goals-part`)

**Interfaces:**
- Consumes: `refs.run_pack_target`, `pack.output_types`. An artifact type of the pack that is not an output type
  is an input type.
- Produces:
  ```python
  # binding shapes (schema; `$defs/binding` keeps its name and its $ref from `capability`)
  {"tool": str, "fixed_args": {...}}                    # kind absent, or "kind": "tool"
  {"kind": "artifact", "artifact_types": [str, ...]}   # minItems 1, unique, closed
  {"kind": "system", "name": str}                       # closed
  # outcome_class.kind gains "exempt"; goal gains optional "hop_unit": "tool_calls" | "rules"
  refs.binding_kind(cap: dict) -> str | None   # "tool", "artifact", "system"; None when there is no binding
  # tests/toy_artifact.py
  TOY_ARTIFACT_DIR: Path                        # tests/fixtures/toy-artifact
  ARTIFACT_SIDS: tuple[str, ...] = ("scn-plan", "scn-quiet")
  def build_toy_artifact_run(runs_dir: Path, *, upto: str | None = None) -> RunPaths
  _UPTO_STAGES = ("intake", "reconcile-seal")   # Tasks 5, 6 and 8 add "score-seal", "instantiate", "challenge"
  ```

- [ ] **Step 1: Write the failing tests** in `test_world_model_bindings.py`:
  - `test_binding_shapes`: each of the three shapes validates; a binding without `kind` that has `tool` and
    `fixed_args` validates (every existing world model stays valid); an artifact binding without `artifact_types`
    fails with an error that names `artifact_types`; a system binding with `tool` fails. Use if/then/else on
    `kind` in the schema, so an error names the failing key instead of "is not valid under any of the given
    schemas".
  - `test_binding_checks` (parametrized, one finding each, on the world model, with the pointer shown): an
    artifact type the pack does not have (`/capabilities/<i>/binding/artifact_types/<j>`); an input type there;
    `exempt` on a tool-bound capability (`/capabilities/<i>/outcome_classes/<k>`); `empty`, `not_found` or `error`
    on an artifact-bound capability.
  - `test_artifact_binding_without_a_pack_is_a_finding`: the message says the run has no target pack; and with a
    pack whose `target.json` fails its check, the world-model finding says the pack's target is not usable.
  - `test_exempt_has_a_label`: `target_brief._OUTCOME_LABELS` covers every outcome kind in the schema enum.
  - In `test_refs_states.py`: `check_all(run) == []` for `build_toy_artifact_run(upto=s)` at each of its stages.

- [ ] **Step 2: Run them; they fail.**

- [ ] **Step 3: Implement** the schema, `binding_kind` and the checks in `check_world_model`.

- [ ] **Step 4: Write the toy artifact target.** `planner.md` describes a toy planner skill: it reads a brief
  that lists areas, and writes `out/<id>.txt` items (`name`, `kind` build or study, `area`, `tags`, `needs` and
  `blocks` edges, `x-` ids for extra items) and `out/summary.txt`; for a brief marked quiet it writes one item
  and a summary note. The builder follows `build_toy_run`'s order: real intake with `--input planner.md --pack
  <toy pack>`, hand-written claims for `planner.md`, the reconcile parts, then the real `reconcile.seal`. The world
  model has one capability, `cap-plan`, bound `{"kind": "artifact", "artifact_types": ["item", "summary"]}`, with
  outcome classes `oc-plan-ok` (`success`) and `oc-plan-quiet` (`exempt`), and one goal, `goal-plan`, with
  `hop_unit: rules` and `expected_hop_depths: [1, 2]`. Write whatever else the seal and check-refs require (an
  actor; an entity, if the schema needs one) and nothing more. Every claim is cited.

- [ ] **Step 5: The skill sentence.** In rb-reconcile-outcomes' Method, add one sentence: `exempt` is for an
  artifact-bound capability only, where a correct output writes no artifact of that kind; never use it on a
  tool-bound capability. Measure it in both directions: blank the sentence in a `/tmp` copy under
  `RUBRICA_SKILLS_DIR` and see `test_outcomes_names_every_outcome_class_kind` fail; reword it and see it pass.

- [ ] **Step 6: Run** the new tests, `test_skills_reconcile_family.py`, `test_schema_part_sharing.py`,
  `test_validate.py`, `test_refs_states.py`, `test_docs_accuracy.py`. Expected: PASS. Before Task 4, the artifact
  capability is not drivable, so its cells are holes; that is expected here.

- [ ] **Step 7: Docs.** artifacts.md: the three binding kinds, `exempt` (artifact-bound only), `hop_unit`.

- [ ] **Step 8: Commit** `feat(world-model): Add artifact and system bindings, exempt, and hop_unit`.

## Task 4: Drivable, for artifact and system bindings, in every consumer

**Files:**
- Modify: `src/rubrica/refs.py`, `rounds.py`, `reconcile.py`, `brief.py`, `summary.py`, `emit.py`
- Test: `tests/unit/test_drivable_artifacts.py` (new); extend `test_drivable_services.py`, `test_brief.py`,
  `test_summary.py` (the class list near line 5759), `test_rounds.py`, `test_reconcile_seal.py`,
  `test_emit_contract.py`, `test_skills_score.py`
- Docs: `docs/design/limitations.md` (the drivable rule, around lines 2618-2677, and "binding is tool-shaped",
  around 1748-1819)

**Interfaces:**
- Consumes: `refs.binding_kind`, `refs.run_pack_target`, `pack.output_types`.
- Produces:
  ```python
  refs.binding_is_drivable(cap, tools, *, output_types: frozenset[str] = frozenset()) -> bool
  refs.run_output_types(run: RunPaths) -> frozenset[str]   # frozenset() when run_pack_target is None
  # the same keyword on drivable_cells, narrowed_cells, sealed_before_narrowing, rounds.capability_matrix,
  # brief._cell_counts, brief.drivability_counts, brief.drivability_lines, brief._drivability_class,
  # and _predates_rule_lines
  brief.ARTIFACT = "drivable (bound to a target-pack output type)"
  brief.OFF_PACK = "bound to an artifact type, but not to a target-pack output type"
  brief.SYSTEM = "system (an endpoint or function the agent cannot call)"
  brief.DRIVABILITY_CLASSES = (DRIVABLE, ARTIFACT, OFF_TOOL, OFF_PACK, SYSTEM, UNBOUND)
  brief.DRIVABLE_CLASSES = (DRIVABLE, ARTIFACT)
  brief.EXCLUDED_HEADER = "Capabilities excluded from the denominator (not drivable)"
  ```
  An artifact binding is drivable when `artifact_types` is not empty and every type in it is in `output_types`.
  A system binding never is. A tool binding (or no `kind`) is drivable as today. The `unreachable` hole text that
  `seal_score` writes for an off-pack capability is "bound to artifact types the target pack does not write as
  output"; for a system capability it is "a system binding: an endpoint or function the agent cannot call".

- [ ] **Step 1: Record the tool-run surfaces at BASE.** Before any edit, render for `build_toy_run` (full) and
  `build_toy_run(upto="score-seal")`: the gate-1 brief, the gate-2 brief, the run summary, the coverage document,
  and the emitted suite. Save them under `/tmp`. Step 6 compares them byte for byte. If a surface holds a clock
  value or a path of the temporary run, mask it in both copies and say which in the report.

- [ ] **Step 2: Write the failing tests** in `test_drivable_artifacts.py`:
  - `test_binding_is_drivable_by_kind` (parametrized): tool rules unchanged; artifact with all types output →
    True; with one input type or unknown type → False; empty `output_types` → False; system → False.
  - `test_every_drivable_consumer_counts_the_artifact_cell` (parametrized over every consumer in Interfaces and
    every RunPaths caller: `reconcile.seal`, `check_world_model`, `check_coverage`, `closable_holes`,
    `seal_score`, `_excluded_lines`, `_gate_2`, `summary.coverage`): on the toy artifact run, the artifact cells
    count as drivable.
  - `test_run_output_types_is_empty_for_a_malformed_pack_target`.
  - `test_brief_classes_on_an_artifact_run`: the toy artifact run's brief prints `ARTIFACT` with its count; a run
    with a system capability prints `SYSTEM`; an artifact binding to an input type prints `OFF_PACK`.
    `_excluded_lines` counts each class, never by subtraction.
  - `test_tool_only_run_prints_only_the_three_old_classes`.
  - `test_emit_refuses_an_artifact_bound_test_before_reading_expected`: on an artifact scenario whose instance has
    no `expected.json`, `emit_run` returns a finding with layer `emit` saying that emit does not write artifact
    tests yet, exit 1, and reads no `expected.json`.

- [ ] **Step 3: Run them; they fail.**

- [ ] **Step 4: Implement** in one commit across all consumers. Each RunPaths caller computes `run_output_types`
  once and passes it on. Update the existing tests that pin the class list or the header, through the constants.

- [ ] **Step 5: Run** every test file named above, then `make test`. Expected: PASS.

- [ ] **Step 6: Compare** the five surfaces from Step 1 with the same surfaces at HEAD. Expected: identical,
  except the excluded-block header (decision 11). Record the result in the task report.

- [ ] **Step 7: Docs.** limitations.md: the drivable rule names the three kinds and the full consumer list; the
  "binding is tool-shaped" entry says what changed and what is still open (the emitter, S4).

- [ ] **Step 8: Commit** `feat(refs): Count artifact bindings as drivable and system bindings as never drivable`.

## Task 5: Artifact scenarios: one binding kind, the `exempt` rule, hop units

**Files:**
- Modify: `src/rubrica/refs.py` (`check_scenarios`, `check_coverage`), `src/rubrica/rounds.py` (`goal_matrix`),
  `tests/toy_artifact.py`
- Test: `tests/unit/test_refs_artifact_scenarios.py` (new), `tests/unit/test_rounds.py`,
  `tests/unit/test_refs_states.py`
- Docs: artifacts.md (`scenarios`, `goals-part`)

**Interfaces:**
- Consumes: `refs.binding_kind`.
- Produces:
  ```python
  refs.scenario_binding_kind(world: dict, scenario: dict) -> str | None   # the shared kind; None if mixed/unknown
  refs.scenario_hop_unit(world: dict, scenario: dict) -> str              # "rules" for artifact, else "tool_calls"
  refs.goal_hop_unit(goal: dict) -> str                                    # hop_unit, default "tool_calls"
  # toy_artifact._UPTO_STAGES gains "score-seal"
  ```

- [ ] **Step 1: Write the failing tests:**
  - `test_scenario_checks` (parametrized; one finding on `02-scenarios.json` each, pointer shown): capabilities of
    two binding kinds (`/scenarios/<i>/capability_refs`); an `exempt` cell next to a `success` cell (same
    pointer); a scenario whose hop unit differs from its goal's (`/scenarios/<i>/goal_id`).
  - `test_all_exempt_cells_are_allowed`.
  - `test_goal_matrix_counts_only_the_goals_unit`: a tool scenario that names a `rules` goal is not counted in that
    goal's row; `check_coverage` agrees with `goal_matrix` on the same run.
  - The toy builder writes `scn-plan` (cell `cap-plan`/`oc-plan-ok`, `hop_depth` 2) and `scn-quiet`
    (`cap-plan`/`oc-plan-quiet`, `hop_depth` 1) through the real `rounds.seal_scenarios` and `rounds.seal_score`.
    `check_all == []` at `upto="score-seal"`.

- [ ] **Step 2: Run them; they fail.**

- [ ] **Step 3: Implement.** The three checks go in `check_scenarios`. `goal_matrix` and `check_coverage` use the
  same helper for a scenario's unit, so they cannot disagree.

- [ ] **Step 4: Run** the new tests, `test_rounds.py`, `test_refs_states.py`, `test_summary.py`. Expected: PASS.

- [ ] **Step 5: Docs, then commit** `feat(refs): Check binding kinds, exempt cells and hop units of a scenario`.

## Task 6: Artifact instances: their files, two new kinds, seed conformance

**Files:**
- Create: `src/rubrica/schema/artifact-task-0.1.json`, `src/rubrica/schema/record-graph-0.1.json`
- Modify: `src/rubrica/paths.py`, `src/rubrica/validate.py`, `src/rubrica/refs.py` (`check_instances`,
  `_check_seed_conformance`, `_readable_targets`), `tests/builders.py`, `tests/toy_artifact.py`
- Test: `tests/unit/test_refs_artifact_instances.py` (new), `tests/unit/test_validate.py`,
  `tests/unit/test_refs_readable.py`, `tests/unit/test_refs_states.py`
- Docs: artifacts.md (`artifact-task`, `reference`; "The artifact verifier's inputs"), artifact-contract.md (the
  instance files)

**Interfaces:**
- Consumes: `refs.scenario_binding_kind`, `refs.run_pack_target`, `pack.input_records`, `pack.output_types`,
  `va.task_problems`, `va.graph_problems`.
- Produces:
  ```python
  RunPaths.artifact_task(sid) -> Path      # 04-instances/<sid>/task.json
  RunPaths.reference_a(sid) -> Path        # .../reference_a.json
  RunPaths.reference_b(sid) -> Path        # .../reference_b.json
  validate.ARTIFACT_SCHEMAS["artifact-task"] = "artifact-task-0.1.json"
  validate.ARTIFACT_SCHEMAS["reference"] = "record-graph-0.1.json"   # "reference" joins OPEN_ROOT_KINDS
  tests.builders.minimal_artifact_task(**over), minimal_record_graph(**over)
  # toy_artifact._UPTO_STAGES gains "instantiate"
  ```
  `_artifact_paths("expected")` lists only instances without `task.json`; `"artifact-task"` and `"reference"`
  list the instances with one.

- [ ] **Step 1: Write the failing tests:**
  - `test_instance_file_sets` (parametrized; one finding each, naming the file): an artifact instance with
    `expected.json` (that file); without `reference_b.json` (that path); a tool instance with `task.json` (that
    file).
  - `test_artifact_files_go_through_the_verifier`: a `task.json` with an unknown assertion kind, a reference
    graph with a dangling edge, a reference record of the input type `brief`. Each is a finding on that file with
    the verifier's message.
  - `test_artifact_seed_conformance` (parametrized; findings on `seed.json` at `/collections/...`): a collection
    no input type declares; a record missing a required field; a record with an undeclared field. A missing
    optional field is not a finding.
  - `test_tool_seed_conformance_is_unchanged`: the golden toy run gives the same findings as before.
  - `test_check_refs_exits_2_on_an_unreadable_artifact_instance_file` (parametrized over `task.json` and
    `reference_b.json` at mode `000`), and the same for `rubrica validate`.
  - `test_validate.py`: `MINIMAL_BUILDERS` gains the two kinds; the unknown-key test skips `reference` as an open
    root.
  - `test_toy_instances_pass_calibrate`: for each of `ARTIFACT_SIDS`, `calibrate()` with the toy pack and the
    scenario's outcome class (`success`, `exempt`) gives a passing verdict.
  - `check_all == []` at `upto="instantiate"`.

- [ ] **Step 2: Run them; they fail.**

- [ ] **Step 3: Implement.** In `check_instances`, branch on `scenario_binding_kind` before any file is read, so
  an artifact instance is never skipped for lacking `expected.json`. Run `va.task_problems` and
  `va.graph_problems` only when `run_pack_target` is not `None` (the pack's own finding already covers that case).
  The toy builder writes the two instances: seeds of `areas` records, tasks whose literals are already grounded
  (Task 7 checks them), and two references per task. The references differ in structure.

- [ ] **Step 4: Run** the new tests, `test_validate.py`, `test_refs_readable.py`, `test_refs_states.py`,
  `test_docs_accuracy.py`, `test_schemas_planning.py`, `test_skills_contract.py`. Expected: PASS.

- [ ] **Step 5: Docs, then commit** `feat(refs): Check artifact instances, their files and their seeds`.

## Task 7: Grounded literals and vocabulary

**Files:**
- Modify: `src/rubrica/refs.py` (`_check_reachability`'s dispatch by kind)
- Test: `tests/unit/test_refs_grounding.py` (new)
- Docs: artifacts.md ("The artifact verifier's inputs": the grounding rule)

**Interfaces:**
- Consumes: `pack.allowed_values`, `pack.output_types`, `va.same`, `va.literal`.
- Produces (private to refs):
  ```python
  @dataclass(frozen=True)
  class _Literal:
      pointer: str   # JSON pointer into task.json
      rtype: str     # the selector's artifact type (its `type`, or the target's main_type)
      field: str     # the field the literal sits under
      value: Any     # as written
  def _literal_sites(task: dict, main_type: str) -> list[_Literal]      # in document order
  def _resolve_in_collections(collections: dict, pointer: str) -> tuple[bool, Any]   # RFC 6901
  def _grounding_problems(site: _Literal, seed: dict, target: dict) -> list[str]
  ```
  Literal positions: a selector's `where[f]` and `not_where[f]` (a literal, or each element of a list),
  `has[f]` and `lacks[f]` (each element); every selector in `count.select`, `every.select`,
  `distinct_values.select`, `reach.from`, `reach.to`, `differ.a`, `differ.b`, and `reached_by.from` (recursive);
  `every.any_of` (each element, with `every.field` on `every.select`'s type); `all_of.of` (recursive). Counts and
  weights are never literals.

  A literal is grounded when it is an object with `value` (a scalar) and exactly one of `seed` or `schema`, and
  nothing else, and:
  - `seed`: the pointer resolves in `seed["collections"]` (decision 1) to a scalar `x` with `va.same(x, value)`;
  - `schema`: it equals the field, and `value` is in `allowed_values(target, rtype, field)` by `va.same`.

  Also: a selector `type` that names an input type is a finding, and each value of the task's `vocabulary` must
  equal (`va.same`) some scalar in the seed's collections, at any depth.

- [ ] **Step 1: Write the failing tests:**
  - `test_walker_finds_every_literal_position`: one task with a literal at each position, including a list
    `where` value inside `reached_by.from` inside `all_of`. `[s.pointer for s in _literal_sites(task, "item")]`
    equals the expected list, in order.
  - `test_grounding_findings` (parametrized; one finding on `task.json` at the literal's pointer each): a bare
    scalar; an object with both `seed` and `schema`; an extra key; a non-scalar `value`; a `schema` that names
    another field; a schema value not allowed; a seed pointer to a different value.
  - `test_seed_pointer_edge_cases` (parametrized): `true` against a seed `1`; a pointer with `~1` in a field name
    that resolves; an index past the end; a pointer to an object; a pointer to a list. Only the exact scalar
    grounds.
  - `test_values_ground_a_derived_field`: `{"value": true, "schema": "extra"}` under `where` on `item` grounds.
  - `test_vocabulary_must_occur_in_the_seed`: a value that is in the seed passes; one that is not is a finding at
    `/vocabulary/<type>/<field>/<i>`.
  - `test_selector_type_input_is_a_finding`.
  - `test_planted_defects_name_the_right_file` (parametrized, on copies of the toy artifact run at
    `instantiate`): an ungrounded literal (`task.json`); a seed collection that no input type declares
    (`seed.json`); a binding to an unknown artifact type (`01-world-model.json`); a missing `reference_a.json`
    (that path). Each: `rubrica check-refs --run` exits 1, and one stdout line names the file.

- [ ] **Step 2: Run them; they fail.**

- [ ] **Step 3: Implement.** The artifact branch joins `_check_reachability`'s dispatch by binding kind. The tool
  branch does not change.

- [ ] **Step 4: Run** the new tests, `test_refs_states.py` and the instance tests. Expected: PASS.

- [ ] **Step 5: Docs, then commit** `feat(refs): Require every artifact literal to be grounded in the seed or the pack`.

## Task 8: The rules verdict

**Files:**
- Modify: `src/rubrica/schema/verdict-0.1.json`, `src/rubrica/refs.py` (`check_verdicts`), `summary.py`
  (around lines 1400, 1909, 1919), `summary_html.py` (around 1081-1090), `review.py` (around 360), `emit.py`
  (around 297), `src/rubrica/skills/rb-challenge/SKILL.md`, `tests/builders.py`, `tests/toy_artifact.py`
- Test: `tests/unit/test_verdict_rules.py` (new), `tests/unit/test_summary.py`, `tests/unit/test_skills_challenge.py`
- Docs: artifacts.md (`verdict`)

**Interfaces:**
- Consumes: `refs.scenario_hop_unit`.
- Produces:
  ```python
  # verdict: minimum_tool_calls_found leaves `required`; minimum_rules_found (integer >= 0) is added;
  # exactly one of the two is present (oneOf on `required`)
  refs.minimum_found(verdict: dict) -> int | None   # whichever of the two the verdict has
  # toy_artifact._UPTO_STAGES gains "challenge"
  ```

- [ ] **Step 1: Write the failing tests:**
  - `test_verdict_schema`: a verdict with only `minimum_rules_found` validates; with both, or with neither, it
    fails. Every existing verdict fixture still validates.
  - `test_check_verdicts_requires_the_field_of_the_unit` (parametrized): a tool scenario's verdict with
    `minimum_rules_found`, and an artifact scenario's verdict with `minimum_tool_calls_found`. Each is a finding on
    that verdict file. The understated and overstated flag rules apply to `minimum_rules_found` against
    `hop_depth`, as they do for tool calls.
  - `test_readers_use_minimum_found`: the summary, the HTML summary, review and emit read an artifact verdict
    without a `KeyError`. Their text says "rules" for an artifact scenario and keeps today's tool-call text for a
    tool scenario.
  - `check_all == []` at `upto="challenge"`, with verdicts that carry `minimum_rules_found`.

- [ ] **Step 2: Run them; they fail.**

- [ ] **Step 3: Implement.** `check_verdicts` loads the world model to find each scenario's unit.

- [ ] **Step 4: The skill sentence.** In rb-challenge, one sentence: for a scenario whose capabilities are
  artifact-bound, write `minimum_rules_found` (the fewest rules a correct output must chain) and leave out
  `minimum_tool_calls_found`. Measure it in both directions with `test_skills_challenge.py`, as in Task 3.

- [ ] **Step 5: Run** the new tests, `test_summary.py`, `test_skills_challenge.py`, `test_refs_states.py`, then
  `make test`. Expected: PASS.

- [ ] **Step 6: Docs, then commit** `feat(challenge): Accept minimum_rules_found for an artifact scenario`.

## Task 9: The epic-creator example (outside the repository)

**Files (all in `artifact_s3/`, no git):**
- `pack/epic-creator/`: A2's pack, with `target.json` changed only by an input type `strat-task` (records
  `strategy` {required `id`, `title`, `priority`; optional `problem`, `body`}, `hlrs` {`id`, `priority`,
  `text`}, `components` {`name`, `team`}, from `artifact_a2/translate_seed.py`) and `values` for
  `implementation_type`, `is_branch` and `general` on `epic-task`, and `triage` on `decomposition-summary`.
- `pack/VALUES.md`: for every allowed value, the file and line in epic-creator's schema code it comes from.
- `ground.py`: `ground_task(task: dict, seed: dict, target: dict) -> tuple[dict, list[dict]]` — the task with
  every bare literal grounded, and the literals it could not ground, each with its pointer and reason. A seed
  match takes the first pointer in document order.
- `capabilities.json`: the artifact capabilities (one per rule family epicbench tests, Rule 19 among them), their
  outcome classes (`exempt` for the three negative tasks), and one `rules` goal. Every capability cites claims
  already in the copied run.
- `build_example.py`: `build(run_src: Path, a2_tasks: Path, out: Path) -> Path` (decision 14).
- `plant.py`: the four defects of Task 7's planted-defect test, each on its own copy of the example run.
- `tests/`: `ground.py` on the three Mac fixture tasks (`artifact_a2/fixtures/`), and `build` on a small fake run.

**Steps:**
- [ ] **Step 1:** Write `ground.py` and its tests on the Mac. Run A1's translation of the three fixture tasks
  through it. Expected: every literal grounds. A literal that grounds only in the target's documentation is
  listed and brought to Boaz (spec call 10), not grounded by a new rule.
- [ ] **Step 2:** Write the pack changes and `VALUES.md`. The pack still loads with `load_pack`, and A2's
  `calibrate` results on the three fixture tasks do not change.
- [ ] **Step 3:** Write `capabilities.json` and `build_example.py`. Read the copied run's claims on CCC, read only.
- [ ] **Step 4:** Ask Boaz for the push of `feat/artifact-binding-s3` to `fork`. Make `$W3` from it. rsync
  `artifact_s3/` to `$B/artifact_s3/`.
- [ ] **Step 5:** In one `bsub -n 1` job: build the example from `run-20261130-192735` and the 30 A2 task
  directories into `$B/artifact_s3/run/`, run `rubrica check-refs --run` on it, then build and check each planted
  copy. Write `report.json` and `summary.md` with the Rubrica commit, the Python version, the LSF job id and the
  sha256 of each file used.
- [ ] **Step 6: Pass criteria.** check-refs exits 0 on the example. On each planted copy it exits 1, and a stdout
  line names the planted file. Every literal of the 30 tasks is grounded, or listed with its reason and fixed in
  the translation, never in the check. No model calls.
- [ ] **Step 7:** A defect found here is fixed in the repository by a new commit with its own test, and Step 5
  runs again. Snapshot the final report to `$B/artifact_s3_snapshots/<date>-<commit7>/`.

## Task 10: Docs sweep and the whole-branch checks

**Files:**
- Modify: `docs/concepts/glossary.md`, `docs/design/rationale.md`, `docs/design/limitations.md`

- [ ] **Step 1: Glossary:** "binding kind", "input type", "grounded literal", "exempt".
- [ ] **Step 2: Rationale:** why check-refs reads the pack's `target.json` and never imports pack code (decision
  7), and why `values` changes no score.
- [ ] **Step 3: Limitations:** emit refuses artifact tests until the artifact emitter exists; `calibrate` is not
  yet a stage, so check-refs does not require a verdict; a system binding records an endpoint and nothing drives
  it; no skill writes artifact scenarios yet (PR 2); anything Task 9 found and did not fix.
- [ ] **Step 4: Run** the three gates: `make test`, `make check`, `uv run rubrica check-skills`. Expected: green,
  clean, exit 0.
- [ ] **Step 5: Commit** `docs: Describe artifact runs in the glossary, rationale and limitations`.
