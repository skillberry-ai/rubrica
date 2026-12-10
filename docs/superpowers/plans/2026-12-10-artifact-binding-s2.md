# Artifact binding, stage S2: the mechanical gate (`rubrica calibrate`) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A deterministic command, `rubrica calibrate`, that admits or refuses one artifact task. It scores the
task's two reference plans and a set of generic probes, built by the target pack's renderer and read back by its
parser. Acceptance test A2 shows that it passes all 30 translated epicbench tasks.

**Architecture:** The probes are edits to a record graph (`rubrica-graph/v1`), one method per assertion kind, in
a new module `src/rubrica/probes.py`. A target pack is a directory with `target.json` and three small Python
modules. `src/rubrica/pack.py` loads it. `src/rubrica/calibrate.py` builds each probe, renders it to files with the
pack, parses the files with the pack, scores the result with S1's `suite/verify_artifacts.py`, and applies
epicbench's thresholds. The command works on a **task directory**. Wiring it into the pipeline as a stage is S3's
job, because no run has artifact instances before S3.

**Tech Stack:** Python 3.13, stdlib, `jsonschema` (already a dependency) for the verdict schema, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-03-artifact-binding-design.md`, sections 3, 4, 7 and 9, the A2 row of
"Testing and acceptance", and "What must not break". Read section 7 in full before Task 2.

## Decisions made while planning

1. **The S2 scope is the engine only.** Boaz chose this on 2026-12-10. S2 does not touch `paths.STAGES`, the
   manifest, `check-refs`, `rb-orchestrate`, `gate-brief`, `pipeline.md` or the two diagrams. S3 adds all of them,
   together with the first artifact instances.
2. **Answers to the open questions on issue 55,** given by Boaz on 2026-12-10 and posted there:
   - Q4: the target pack is a directory. In S2 it is named on the command line. S3 adds the manifest field.
   - Q5: a pack's parser may use a YAML library. The verifier core stays stdlib-only.
   - Q6: `calibrate` becomes its own stage, between challenge and gate 3, in S3.
3. **The probes edit the record graph, not a target's plan model.** epicbench's mutators edit its own plan model
   and encode epic-creator knowledge in each branch. The design wants methods per assertion kind, so they must act
   on the one structure every target shares. The renderer turns the edited graph into files, so every probe also
   tests the parser.
4. **A reference plan is a `rubrica-graph/v1` document.** In A2 it is the parse of epicbench's stored
   `golden_a` or `golden_b` output. In S3 `rb-instantiate` writes it.
5. **The probes are built from the reference after a round trip:** `parse(render(reference))`. That is the form a
   real output has. A reference whose round trip changes its records or edges is a finding. Comparing records
   ignores the `file` key.
6. **`mute` is generic:** the first main-type record of `reference_a` and every record of another type, **each
   stripped to its required fields**, with list fields emptied and every edge removed. A hand walk-through of eb-003
   (exempt, one epic) showed why the other types are stripped as well. Its summary record carries
   `triage: below-threshold`. A `mute` that kept the summary whole passed r1 (weight 2 of 3.5) and scored 0.571,
   above the 0.50 limit, so the gate would have refused a correct task. epic-creator's summary type has no
   required fields, so the stripped summary keeps only what the renderer computes. If A2 still shows `mute` above
   0.50 on some task, record it in the ledger and ask Boaz. Do not change the threshold.
7. **`echo` comes from the pack** (`render_echo.py`, optional). It is skipped for `exempt` tasks and for packs
   without it. A skipped probe is recorded with its reason, and it is not a finding.
8. **No method makes a `differ` assertion true.** A forbidden `differ` therefore gets a finding: the `fabricate`
   probe cannot be built. No epicbench task has one. `limitations.md` records it.
9. **Edges added by a probe never make a cycle** over the target's `acyclic_edges`. epicbench's `fabricate` scored
   0 on five tasks only because its mutators made a cycle, which zeroes validity and tests no assertion.
10. **Single-valued edge kinds** (epic-creator's `gated_by`) are declared in `target.json` under a new optional key,
    `single_valued_edges`. The verifier ignores it, since the target's keys are open. A probe that adds such an
    edge first removes the record's existing edge of that kind.
11. **The outcome class is a command-line option** (`--outcome-class`, default `success`). In S3 it comes from the
    scenario. A2 maps epicbench's `form: negative` to `exempt`.
12. **The epic-creator pack and A2 stay outside the repository,** as A1 did, because epicbench is unpublished.
    They live in a new directory, `artifact_a2/`. `artifact_a1/` is not edited: the CCC session's rules keep it
    fixed except for running A1.
13. **A pack's imports come from the environment that runs `calibrate`.** The epic-creator parser imports `yaml`.
    PyYAML is in Rubrica's `dev` extra only, so A2 runs in an environment made with `make setup`. Whether Rubrica
    declares PyYAML as a runtime dependency for packs is decided in S3, when the manifest names a pack.
14. **`falsify` picks the most targeted edit, checked through the pack.** Each kind's method proposes candidate
    edits in a fixed order. Each candidate is rendered and parsed with the pack, then scored. The method keeps the
    candidate where the assertion is false **after the parse** and the score is highest, so the probe fails as few
    other facts as possible. A tie goes to the earlier candidate. Hand walk-throughs on 2026-12-10 found three
    problems that this rule fixes:
    - **eb-001, r3** ("some epic traces HLR-3"): dropping E002 also failed r2, r5, r7 and r8, and scored 0.417.
      Removing HLR-3 from E002 fails r3 alone and scores 0.958, as epicbench does.
    - **eb-014, r6** (one or two Investigations): deselecting by changing E001's type to Implementation also failed
      r11, and scored 0.676. Dropping E001 scores 0.752, as epicbench does. So neither "deselect first" nor "drop
      first" is right as a fixed rule.
    - **eb-014, r6 and r7:** `is_branch` and `branch` are derived from the record's id, which is the file name. An
      edit to them is undone by the parse, so a probe built on it falsifies nothing. Checking candidates after the
      parse skips such edits instead of failing the task.
15. **`satisfy` for `reach` with `from_quantifier: some` tries each source in turn.** In eb-014, the forbidden
    `main_on_branch` needs one main epic that depends on a branch epic. Both branch epics depend on E001, the first
    main epic, so every link from E001 makes a cycle. E002 → branch A makes none. Each `satisfy` step is also
    checked after a round trip through the pack.
16. **The epic-creator pack and A2 come before the command and its docs** (Tasks 5 and 6, then Task 7). The
    walk-throughs showed that probe problems show up only with the real renderer and parser. So A2's evidence over
    all 30 tasks is gathered as soon as `calibrate()` exists, before the CLI and the docs are written.

## Paths

| Name | Mac | CCC |
|---|---|---|
| Rubrica | `/Users/boazc/workarea/Python/skillberry_ai/rubrica` (branch `feat/calibrate`) | a worktree of the pushed branch: `$W=/dccstor/knewedge2/boazc/workarea/python/skillberry_ai/rubrica-wt/feat-calibrate` |
| A2 | `/Users/boazc/workarea/Python/skillberry_ai/artifact_a2/` (no git) | `$B/artifact_a2/`, copied with rsync |
| A1 (read only) | — | `$B/artifact_a1/` |
| epicbench (read only) | only the fixture copy in Task 5 | `$B/epicbench/` |

`$B=/dccstor/knewedge2/boazc/workarea/python/skillberry_ai/cap-evolve-epic-worktrees`. CCC is reached with
`ssh ccc-login2.pok.ibm.com '...'`.

## Global Constraints

- Python ≥ 3.13. ruff: `line-length = 100`, `select = ["E","F","I","UP","B","SIM"]`. Split long strings; never
  add `noqa`. Never commit with `--no-verify`.
- The three gates: `make test` green, `make check` clean, `uv run rubrica check-skills` exit 0. On the Mac, run
  pytest with `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_0` and `GIT_CONFIG_VALUE_0` unset, and with bash ≥ 4 on `PATH`.
- `src/rubrica/suite/verify_artifacts.py` stays stdlib-only and never imports `rubrica`. S2 does not edit it. The
  new modules import it as `from rubrica.suite import verify_artifacts as va`.
- Code stages stay deterministic: no clock, no random state, no model call, no network. Iterate in graph order or
  sorted order, never in set order.
- The exit-code contract: 0 clean; 1 findings, one per line on stdout, each naming the file it blames; 2 a usage
  error or an unreadable input. A task that fails the gate is a 1, never a 2. A 1 never has empty stdout.
- Commits: `git commit -S -s`, with the trailer `Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>`. Never
  `Co-Authored-By`. If signing fails, stop and report. Subject style: `feat(calibrate): Add ...`.
- User-facing docs: no hand-typed test counts, no heading that counts something that grows, no citation of
  `docs/superpowers`, no bare `#N`. `docs/superpowers/` is add-only.
- No push, PR or comment without Boaz's word. He has agreed to two things for this plan (2026-12-10): pushing
  `feat/calibrate` to `fork` for A2 (Task 6), and copying three tasks' fixtures to the Mac (Task 5).
- CCC: single test files and lint only on the login node. Everything else through `bsub -n 1`, with
  `env $(env | cut -d= -f1 | grep -E 'TOKEN|KEY|SECRET|PASSWORD|ANTHROPIC|^GIT_CONFIG_' | sed 's/^/-u /')` in front,
  and `-o /dccstor/knewedge2/boazc/ccc_logs/%J.stdout -e /dccstor/knewedge2/boazc/ccc_logs/%J.stderr`. Wait with a
  background loop that polls `bjobs` every 60 s or more. Never print environment variables.
- Data rules: never read the sealed upstream eval cases case-021, 023, 025, 026, 028. Never read epicbench
  rollouts of the test-split tasks eb-005, 009, 017, 021, 023, 027, 028, 030, or any `test_window` directory.
  Seeds, contracts and the stored probes under `build/eb-*/outputs/` are allowed for every task.
- The thresholds are epicbench's and are fixed: references 1.0, `empty` ≤ 0.25, `mute` ≤ 0.50, `echo` ≤ 0.35,
  `fabricate` ≤ 0.35 and ≤ `mute`, each `wrong_<id>` < 1.0. "Equals 1.0" means within 1e-9.

## Review Focus

The inputs most likely to break this for a user, each pinned by a test in the task named:

1. **A probe that fails for the wrong reason.** A mutation that adds a validity penalty or a cycle passes
   `wrong_<id> < 1.0` while testing nothing. Expected: no probe edit makes a cycle, and each probe's validity is in
   the verdict, so a reader sees it. Task 2 (`test_link_refuses_a_cycle`), Task 4
   (`test_each_probe_records_its_validity`).
2. **A mutation the renderer cannot express.** For example, a field derived from the id, or a second `gated_by`.
   Expected: the candidate is skipped, and another candidate is used. Only when no candidate survives the parse is
   there a finding, which names the probe. It is never a silent pass. Task 2
   (`test_a_candidate_the_parse_undoes_is_skipped`), Task 4 (`test_a_probe_the_parse_undoes_is_a_finding`).
3. **Assertions with empty selections.** `reach` with `to_quantifier: all` and an empty `to` holds vacuously, so
   removing edges cannot falsify it. A `count` with `min: 0` and no `max` can never be false. Expected: the first
   gets a new unreached record; the second raises `ProbeError`, which becomes a finding. Task 2.
4. **A broken pack versus a broken task.** Expected: a pack that does not load, or a `target.json` that S1's
   `target_problems` rejects, is exit 2. A pack function that raises while it renders or parses a task's own plan
   is a finding naming that probe, exit 1. Task 1, Task 4, Task 7.
5. **Unreadable inputs.** A task directory file at mode `000`, a missing reference, JSON that does not parse, an
   `--out` that cannot be written, and a pack directory at mode `000`. Expected: each maps to the exit code in
   Task 7's table, and stdout is never empty on a 1. Task 7.

---

## File structure

**In the repository (branch `feat/calibrate`):**

| File | Responsibility |
|---|---|
| `src/rubrica/pack.py` (new) | Load and check a target pack directory. |
| `src/rubrica/probes.py` (new) | Graph edits, and the two methods per assertion kind (`falsify`, `satisfy`), plus `mute`. |
| `src/rubrica/calibrate.py` (new) | Build, render, parse and score every probe; self-checks; thresholds; the verdict. |
| `src/rubrica/schema/calibration-0.1.json` (new) | The verdict's schema. |
| `src/rubrica/validate.py` | Register `"calibration": "calibration-0.1.json"` in `ARTIFACT_SCHEMAS` only, not in `STAGE_ARTIFACTS`. |
| `src/rubrica/findings.py` | Add the `"calibrate"` layer to the docstring's list. |
| `src/rubrica/cli.py` | The `calibrate` subcommand. |
| `tests/fixtures/toy-artifact-pack/` (new) | A toy pack: `target.json`, `parse_output.py`, `render_output.py`, `render_echo.py`. |
| `tests/unit/test_pack.py`, `test_probes_falsify.py`, `test_probes_satisfy.py`, `test_calibrate.py`, `test_cli_calibrate.py` (new) | Tests. |
| `docs/reference/cli.md`, `docs/reference/artifacts.md`, `docs/concepts/glossary.md`, `docs/design/rationale.md`, `docs/design/limitations.md` | Docs (Task 7). |
| `docs/superpowers/plans/2026-12-10-artifact-binding-s2.md` | This plan, as a record. |

**Outside the repository (`artifact_a2/`):**

| File | Responsibility |
|---|---|
| `pack/epic-creator/target.json` | A1's `target.json`, plus `"single_valued_edges": ["gated_by"]`. |
| `pack/epic-creator/parse_output.py` | A1's parser, with the entry point changed to `parse(files, seed)`. |
| `pack/epic-creator/render_output.py` | Graph → epic-creator files, and `new_id`. Ported from epicbench's `build.py`. |
| `pack/epic-creator/render_echo.py` | The `echo` probe's graph. Ported from `build.py`. |
| `translate_seed.py` | epicbench seed YAML → Rubrica seed envelope. |
| `a2.py` | The acceptance run: builds 30 task directories, runs `calibrate` on each, writes the report. |
| `tests/` and `fixtures/` | Pack and driver tests on three non-test tasks. |

---

## Shared interfaces

Every task's implementer reads this section.

```python
# src/rubrica/pack.py
PACK_FILES = ("target.json", "parse_output.py", "render_output.py")
OPTIONAL_FILES = ("render_echo.py",)

class PackError(UsageError): ...            # from rubrica.errors; cli maps it to exit 2

@dataclass(frozen=True)
class Pack:
    root: Path
    target: dict                             # passed va.target_problems
    parse: Callable[[dict[str, str], dict], dict]        # (files, seed) -> rubrica-graph/v1
    render: Callable[[dict, dict], dict[str, str]]       # (graph, seed) -> {relative path: text}
    new_id: Callable[[dict, dict, dict], str]            # (graph, draft record, seed) -> unused id
    echo: Callable[[dict], dict] | None                  # (seed) -> rubrica-graph/v1, or None
    single_valued_edges: frozenset[str]

def load_pack(root: Path) -> Pack
```

- `parse_output.py` defines `parse(files, seed)`.
- `render_output.py` defines `render(graph, seed)` and `new_id(graph, record, seed)`.
- `render_echo.py` defines `echo(seed)`.
- `files` maps POSIX relative paths to text. The parser never touches the disk.

The pack contract has two rules that the implementers of both packs must follow:

- **`render` derives every value that mirrors a record's id from the id and the seed, never from `fields`.** For
  epic-creator these are the file name, `epic_id` and `parent_strat`. Then a record copied under a new id renders
  consistently.
- **`render` computes summary values from the graph,** for example epic-creator's `epic_count` and
  `critical_path_length`. Then adding or dropping records never leaves a stale count that a penalty would catch.

```python
# src/rubrica/probes.py
class ProbeError(Exception): ...            # message: why this probe cannot be built

@dataclass(frozen=True)
class Context:
    target: dict
    task: dict
    seed: dict
    pack: Pack

def round_trip(graph: dict, ctx: Context) -> dict                   # parse(render(graph))
def falsify(graph: dict, assertion: dict, ctx: Context) -> dict     # round-tripped; input untouched
def satisfy(graph: dict, assertion: dict, ctx: Context) -> dict     # round-tripped; input untouched
def mute(graph: dict, ctx: Context) -> dict                         # round-tripped
```

Every graph these functions return is the parse of rendered files, so it is the form a real output has.

```python
# src/rubrica/calibrate.py
THRESHOLDS = {"reference": 1.0, "empty": 0.25, "mute": 0.50, "echo": 0.35, "fabricate": 0.35}
TOLERANCE = 1e-9
OUTCOME_CLASSES = ("success", "underspecified", "exempt")
TASK_FILES = ("task.json", "seed.json", "reference_a.json", "reference_b.json")

def calibrate(pack: Pack, task: dict, seed: dict, references: dict[str, dict],
              outcome_class: str) -> tuple[dict, list[tuple[str, str]]]
    # returns (verdict, findings); a finding is (file in TASK_FILES it blames, message)
```

The verdict (`calibration-0.1.json`, closed objects):

```json
{"schema_version": "0.1", "task_id": "eb-001", "outcome_class": "success",
 "thresholds": {"reference": 1.0, "empty": 0.25, "mute": 0.5, "echo": 0.35, "fabricate": 0.35},
 "probes": [
   {"name": "wrong_r3", "role": "wrong", "assertion": "r3", "built": true, "reason": null,
    "score": 0.8, "completion": 1.0, "validity": 1.0, "facts": 0.8,
    "failed_required": ["r3"], "held_forbidden": []}],
 "checks": [{"check": "wrong_r3 < 1.0", "ok": true, "detail": "0.800"}],
 "ok": true}
```

- `role` is one of `reference`, `empty`, `mute`, `echo`, `fabricate` or `wrong`. `assertion` is set only for
  `wrong`.
- A probe that was not built has `built: false`, a `reason`, and null numbers.
- The probe order is fixed: `reference_a`, `reference_b`, `empty`, `mute`, `echo`, `fabricate`, then `wrong_<id>`
  in the task's `required` order.
- `ok` is true exactly when there are no findings.

---

### Task 1: The pack loader and the toy pack

**Files:**
- Create: `src/rubrica/pack.py`
- Create: `tests/fixtures/toy-artifact-pack/{target.json,parse_output.py,render_output.py,render_echo.py}`
- Test: `tests/unit/test_pack.py`

**Interfaces:**
- Consumes: `va.target_problems(target) -> list[str]`, `va.graph_problems(graph, target) -> list[str]`.
- Produces: `Pack`, `PackError`, `load_pack` (as in Shared interfaces); the toy pack at
  `tests/fixtures/toy-artifact-pack/`, which Tasks 2, 3, 4 and 7 use through a pytest fixture `toy_pack`, defined
  in `tests/conftest.py` or in a shared helper module.

**The toy pack.** Its target is `tests/artifact_graphs.TARGET`, plus three changes:
- a list field `tags`, declared under `vocabulary_fields` and `list_fields` of `item`;
- a second edge kind, `blocks`;
- `"single_valued_edges": ["blocks"]`.

Its file format:
- One `out/<id>.txt` file per `item`. The lines are `name: ...`, `kind: ...`, `area: ...` and `tags: a, b`, each
  written only when the field is present, plus `needs: x, y` and `blocks: z`.
- One `out/summary.txt` file with `count: N`, where N is the number of items. The renderer computes N. A `summary`
  record may also carry a `note` field, written as a `note: ...` line. It plays the part of epic-creator's
  `triage`: content outside the main records, which `mute` must strip (decision 6).
- The id is the file stem. An id that starts with `x-` gives the derived field `extra: true`, and any other id
  gives `extra: false`. The renderer never writes `extra`, and the parser sets it from the id. It plays the part of
  epic-creator's `is_branch` and `branch` (decision 14).

The parser behaves like this:
- `needs` or `blocks` naming a missing item → a `dangling` problem, and no edge.
- `count` different from the number of items → a `count` problem.
- No `out/summary.txt` → `complete: false`, with `incomplete: ["no summary"]`.

`new_id` returns `i<n>`, or `x-i<n>` when the draft has `extra: true`. n is one more than the largest number in
any existing id. `echo(seed)` returns
one item, named after `seed["collections"]["run"][0]["title"]`, with every `area` in `seed["collections"]["areas"]`
as its `tags`, and no edges.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_pack.py`:
  - `test_the_toy_pack_loads` — `load_pack(TOY)` gives a `Pack` with callable `parse`, `render` and `new_id`, a
    callable `echo`, and `single_valued_edges == frozenset({"blocks"})`.
  - `test_the_toy_pack_round_trips` — for a graph of items `i1` (tags `["a"]`), `i2` and `x-i3`, a summary with a
    `note`, and edges `i2 needs i1`, `x-i3 needs i2` and `x-i3 blocks i1`: `parse(render(g, seed), seed)` has the
    same records (`file` ignored) and the same edges as `g`, has no problems, and has `complete` true. `x-i3` has
    `extra: true`.
  - `test_extra_follows_the_id_not_the_field` — setting `extra: true` on `i2` does not survive the round trip.
  - `test_a_missing_pack_file_is_a_pack_error` — for each of `PACK_FILES`, a copy without it raises `PackError`,
    and the message names the file.
  - `test_a_pack_without_echo_loads_with_echo_none`.
  - `test_a_target_the_verifier_refuses_is_a_pack_error` — a `target.json` without `main_type` raises `PackError`,
    and the message carries `target_problems`' text.
  - `test_a_module_that_fails_to_import_is_a_pack_error` — `parse_output.py` holding `raise RuntimeError("x")`
    raises `PackError`, and the message names the file.
  - `test_a_module_missing_its_function_is_a_pack_error` — a `render_output.py` without `new_id`.
  - `test_single_valued_edges_must_be_a_list_of_strings` — `"single_valued_edges": "blocks"` raises `PackError`.
  - `test_an_unreadable_pack_dir_is_a_pack_error` — `chmod 000` on the directory. Skip when running as root.
  - `test_two_packs_load_side_by_side` — two copies of the toy pack whose renderers write different paths each
    keep their own module. This guards the module-name scheme.
- [ ] **Step 2: Run them, and see them fail:** `uv run pytest tests/unit/test_pack.py -q` fails with import
  errors.
- [ ] **Step 3: Write the toy pack, and `load_pack` in `src/rubrica/pack.py`.** Load each module with
  `importlib.util.spec_from_file_location`, under a name unique to the file's resolved path, for example
  `rubrica_pack_<sha256 of the path, first 12 hex>_<stem>`. Do not add anything to `sys.path`, so pack modules
  cannot import each other. The module docstring says that a pack is human-reviewed code and that it runs
  in-process with the caller's rights.
- [ ] **Step 4: Run the tests, and see them pass.** Then run `make check`.
- [ ] **Step 5: Commit:** `feat(calibrate): Add the target pack loader and a toy pack`.

### Task 2: Graph edits, the round trip, and `falsify`

**Files:**
- Create: `src/rubrica/probes.py`
- Test: `tests/unit/test_probes_falsify.py`

**Interfaces:**
- Consumes: `va.Graph`, `va.select`, `va.evaluate(g, assertion, main_type) -> (held, detail)`,
  `va.score_graph(graph, target, task)`, `va.literal`, `va.same`; `Pack.render`, `Pack.parse`, `Pack.new_id` and
  `Pack.single_valued_edges`.
- Produces: `ProbeError`, `Context`, `round_trip`, `falsify`, and the private edits that Task 3 reuses: `_drop`,
  `_cut`, `_link`, `_conjure`, `_deselections` and `_other_values`.

**The round trip.** `round_trip(graph, ctx) -> dict` returns `ctx.pack.parse(ctx.pack.render(graph, ctx.seed),
ctx.seed)`. Every edit below is judged on its round-trip result, never on the edited graph itself, because the
parse can undo an edit (decision 14). Task 4's reference check uses the same function.

**The edits.** Each one works on a deep copy, and graph order is kept.
- `_drop(graph, ids)` removes the records and every edge that touches them.
- `_cut(graph, ids, kinds)` removes the edges of `kinds` that leave `ids`.
- `_link(graph, a, b, kind, ctx) -> bool` adds the edge `a → b`.
  - If `kind` is in `single_valued_edges`, it first removes `a`'s edges of that kind.
  - It refuses, by returning False and leaving the graph unchanged, when the edge already exists, or when `kind`
    is in the target's `acyclic_edges` and `b` already reaches `a` through that kind.
- `_conjure(graph, selector, ctx) -> str` adds a record that `selector` picks, and returns its id. The steps:
  1. Copy the fields of the first record of the selector's type (default: `main_type`). Raise `ProbeError` if the
     graph has none.
  2. Apply `where`: set each field to its literal, or to the first literal when the value is a list.
  3. Apply `has` (add the values to the list field, creating it if needed) and `lacks` (remove them).
  4. For `not_where`: when the copy still matches, replace the field with the first of `_other_values`.
  5. For `reached_by`: link the first record of the `from` selection to the new record, through each kind in
     `via`. If the `from` selection is empty, conjure a `from` record first.
  6. Take the id from `ctx.pack.new_id(graph, draft, ctx.seed)`, and set `file` to `""`.
  7. Check that `select` now picks the new id. Raise `ProbeError` if it does not.
- `_other_values(rtype, field, excluded, ctx) -> list` returns up to three values not in `excluded` (compared with
  `va.same`): the first such value from the task's `vocabulary[rtype][field]`, the first from the target's
  `enums[rtype][field]`, and the sentinel `"rubrica-probe-value"`, in that order. A source with no such value adds
  nothing.
- `_deselections(graph, rid, selector, ctx) -> list[dict]` returns the candidate graphs in which `rid` is changed so
  that `selector` might no longer pick it, one per edit, in this order:
  1. for each `has` value: remove it from the record's list field;
  2. for each `lacks` field: add its first value;
  3. for each `where` field: set it to each of `_other_values(..., excluded=the where values)`;
  4. for each `not_where` field: set it to the first listed literal;
  5. for `reached_by`: `_cut` the `via` edges from the `from` selection into `rid`;
  6. last: `_drop(graph, [rid])`.

**The chooser.** `_best(candidates, holds_after, ctx) -> dict` round-trips each candidate graph. It keeps those
whose round-trip result satisfies `holds_after(parsed)`, and returns the kept result with the highest
`va.score_graph(...)["score"]`. A tie goes to the earlier candidate. With nothing kept, it raises `ProbeError`. So
an edit the pack cannot express is skipped, and the chosen probe fails as few other facts as possible.

**`falsify`, per kind.** The candidates for each kind are listed below. `falsify` returns `_best(candidates,
lambda g: assertion is false on g)`. An assertion that is already false comes back unchanged.

| Kind | Candidates |
|---|---|
| `count`, `min ≥ 1` | Greedy, one record at a time. Take the last selected record, `_best` over its `_deselections` with "the record is no longer selected" as the test, and repeat on the result until the count is below `min`. |
| `count`, `min` 0, `max` set | One candidate: conjure records until the count is above `max`. |
| `count`, `min` 0, no `max` | None: `ProbeError("a count with min 0 and no max is never false")`. |
| `every` | Quantifier `every`: for each selected record, each of `_other_values(..., excluded=any_of)` on `field`. Quantifier `some`: the same values, set on every selected record at once. |
| `reach` | When `to_quantifier` is `all` and `to` selects nothing: conjure an unlinked `to` record. Otherwise, with `from_quantifier: every`, for each `from` record: `_cut` each `via` kind alone, then all of them together. With `some`: the same cuts, applied to every `from` record. |
| `differ` | Greedy, as for `count`, over the records `a` selects, until `a` selects nothing. Then the same over `b`. Both results are candidates. |
| `distinct_values` | `min ≤ 1`: greedy deselection of every selected record. `min ≥ 2`: (a) set `field` on every selected record to the first one's value; (b) greedy deselection of the records whose values differ from the first one's, until fewer than `min` distinct values remain. |
| `all_of` | For each part that holds: its own `falsify` result. |

A top-level assertion's own keys (`id`, `weight`, `rationale`) are ignored, so the same method works for a part
inside `all_of`. `falsify` scores candidates with the whole task, so "fails as few other facts as possible" counts
every required and forbidden assertion.

- [ ] **Step 1: Write the failing tests.** Use `tests/artifact_graphs` builders and the toy pack. Each test
  asserts that the assertion held before, that it is false on `falsify`'s result, that the input graph is
  unchanged, and the shape of the chosen edit:
  - `test_count_removes_one_value_rather_than_the_record` — the eb-001 shape: `i1` (tags `["h1"]`), and `i2` (tags
    `["h2", "h3"]`, `needs i1`). A task requires `count has tags h3` and `count has tags h2`. Falsifying the first
    removes `h3` from `i2`; `i2` keeps `h2` and its edge, so the second still holds.
  - `test_count_drops_when_dropping_scores_higher` — the eb-014 shape. Items: `i1` (kind `study`), `i2` (kind
    `build`), and `i3` (kind `build`, area `docs`, `needs i2`). Required A: `count where kind study`. Required B:
    `reach` from `where area docs` to `where kind build, not_where area docs`, via `needs`, `direct`, `every`,
    `all`. Changing `i1`'s kind to `build` puts `i1` in B's `to` set, which `i3` does not reach, so B fails too
    (score 0). Dropping `i1` fails A only (score 0.5). The chosen edit drops `i1`.
  - `test_a_candidate_the_parse_undoes_is_skipped` — `count where extra true` (Task 1's id-derived field). Setting
    `extra` is undone by the parse, so the chosen edit is a drop.
  - `test_only_unexpressible_candidates_is_a_probe_error` — a toy pack copy whose renderer never writes `tags`, and
    `every` over `tags`.
  - `test_count_with_min_0_adds_records_above_max` — `min: 0, max: 1`, with 1 item → 2 items. The new id comes from
    `new_id`.
  - `test_count_with_min_0_and_no_max_is_a_probe_error`.
  - `test_every_prefers_a_vocabulary_value_to_the_sentinel` — the sentinel adds a vocabulary penalty, so it scores
    lower and is not chosen.
  - `test_every_some_changes_every_record`.
  - `test_reach_every_cuts_one_source` and `test_reach_some_cuts_every_source`.
  - `test_reach_transitive_is_cut_at_the_source` — a chain `i3 → i2 → i1` with `path: transitive`.
  - `test_reach_with_two_via_kinds_cuts_one_kind` — `via: ["blocks", "needs"]`: one kind cut is enough, and the
    other kind's edge stays.
  - `test_reach_all_with_empty_to_conjures_an_unreached_record`.
  - `test_differ_deselects_one_side`.
  - `test_distinct_values_merges_or_drops`, and `test_distinct_values_on_an_id_derived_field_drops` — with
    `field: extra`, only the drop survives the parse (the eb-014 r7 shape).
  - `test_all_of_falsifies_the_cheapest_part`.
  - `test_link_refuses_a_cycle` — `_link` on `i1 needs i3`, when `i3 needs i2 needs i1`, returns False.
  - `test_link_replaces_a_single_valued_edge` — `blocks`.
  - `test_conjure_honours_not_where_and_reached_by`.
  - `test_a_grounded_literal_is_unwrapped` — `where: {"area": {"value": "north", "seed": "/areas/0/name"}}`.
  - `test_falsify_is_deterministic` — two calls give equal graphs.
- [ ] **Step 2: Run them, and see them fail:** `uv run pytest tests/unit/test_probes_falsify.py -q`.
- [ ] **Step 3: Implement `round_trip`, the edits, `_best` and `falsify` in `src/rubrica/probes.py`.**
- [ ] **Step 4: Run them, and see them pass.** Then run `make check`.
- [ ] **Step 5: Commit:** `feat(calibrate): Add the graph edits and a falsify method per assertion kind`.

### Task 3: `satisfy` and `mute`

**Files:**
- Modify: `src/rubrica/probes.py`
- Test: `tests/unit/test_probes_satisfy.py`

**Interfaces:**
- Consumes: Task 2's edits, `round_trip` and the greedy deselection.
- Produces: `satisfy(graph, assertion, ctx)` and `mute(graph, ctx)`.

**`satisfy`, per kind.** An assertion that already holds comes back unchanged.

| Kind | Method |
|---|---|
| `count` | Below `min`: conjure records until the count reaches `min`. Above `max`: greedy deselection from the end, as in `falsify`, until the count is `max`. |
| `every` | Conjure one record if nothing is selected. Then set `field` to `literal(any_of[0])` on every selected record (quantifier `every`) or on the first one (`some`). |
| `reach` | Conjure a `from` record if `from` is empty, and a `to` record if `to` is empty and `to_quantifier` is not `all`. Each source needs one target (`some`), n targets (`at_least: n`, conjuring more `to` records if there are fewer), or every target (`all`). Link a source to its targets directly, through each kind in `via`, in `to` order. When `_link` refuses a target, try the next one. With `from_quantifier: every`, every `from` record must get its targets. With `some`, try the `from` records in graph order and stop at the first that gets them (decision 15). When no source can, raise `ProbeError("every edge that would satisfy it makes a cycle")`. |
| `distinct_values` | Conjure records until `min` are selected. Then give them distinct values from the task vocabulary, then from the enum. When there are not enough values, raise `ProbeError`. |
| `differ` | `ProbeError("no method makes a differ assertion true")`. |
| `all_of` | Satisfy each part in order. |

`satisfy` returns the `round_trip` of its edited graph, and checks with `va.evaluate` that the assertion holds on
that result. If it does not, it raises `ProbeError` with the evaluator's detail. Unlike `falsify`, `satisfy` does
not search for the best candidate. `fabricate` needs only one output that holds every forbidden assertion, so the
first edit that survives the parse is enough.

**`mute`:** keep the first main-type record, in graph order, and every record of another type. Strip each kept
record to its type's `required_fields`, emptying the ones that are list fields, and remove every edge (decision 6).
Return the `round_trip` of the result.

- [ ] **Step 1: Write the failing tests:**
  - `test_count_conjures_up_to_min`, `test_count_drops_down_to_max`.
  - `test_every_conjures_when_empty_then_sets_the_first_allowed_value`.
  - `test_reach_at_least_conjures_missing_targets`.
  - `test_reach_skips_a_target_that_would_make_a_cycle`.
  - `test_reach_some_tries_the_next_source` — the eb-014 shape: `x-i5` and `x-i6` (the `extra` items) need `i1`,
    and the task forbids `reach` from `where extra false` to `where extra true` via `needs`, `direct`, `some`,
    `some`. A link from `i1` makes a cycle, so the edge comes from `i2`.
  - `test_reach_where_every_edge_makes_a_cycle_is_a_probe_error`.
  - `test_reach_through_a_single_valued_kind_replaces_the_edge`.
  - `test_distinct_values_assigns_vocabulary_values`.
  - `test_differ_is_a_probe_error`.
  - `test_all_of_satisfies_each_part`.
  - `test_satisfying_two_forbidden_assertions_in_sequence` — the second edit keeps the first.
  - `test_mute_keeps_one_main_record_with_required_fields_and_no_edges`.
  - `test_mute_strips_the_summary` — the eb-003 shape: a summary `note` that a required `every` over the summary
    reads is gone from `mute`, so that assertion fails there.
  - `test_satisfy_checks_after_the_round_trip` — `every` setting `extra` raises `ProbeError`.
- [ ] **Step 2: Run them, and see them fail.**
- [ ] **Step 3: Implement `satisfy` and `mute`.**
- [ ] **Step 4: Run them, and see them pass.** Then run `make check`.
- [ ] **Step 5: Commit:** `feat(calibrate): Add a satisfy method per assertion kind and the mute probe`.

### Task 4: `calibrate()` and the verdict schema

**Files:**
- Create: `src/rubrica/calibrate.py`, `src/rubrica/schema/calibration-0.1.json`
- Modify: `src/rubrica/validate.py` (`ARTIFACT_SCHEMAS` only)
- Test: `tests/unit/test_calibrate.py`

**Interfaces:**
- Consumes: `Pack`, `falsify`, `satisfy`, `mute`, `ProbeError`; `va.task_problems`, `va.graph_problems`,
  `va.score_graph`.
- Produces: `calibrate()`, `THRESHOLDS`, `TOLERANCE`, `OUTCOME_CLASSES` and `TASK_FILES`, as in Shared interfaces.

**`calibrate`, in order:**
1. `va.task_problems(task, pack.target)`. Each problem becomes a finding against `task.json`. If there are any,
   return a verdict with no probes, `ok: false`, and the findings.
2. For each reference: run `va.graph_problems`, and report each problem as a finding against `reference_<x>.json`.
   Then run `probes.round_trip(ref, ctx)`. If the records (`file` ignored) or the edges differ, report a finding
   against `reference_<x>.json` that names the first differing record id or edge. The probes are built from
   `reference_a`'s round-trip result.
3. Build each probe's graph:
   - `empty` needs no graph; its files are `{}`;
   - `mute(ref_a)`;
   - `pack.echo(seed)`, skipped for `exempt` or when `pack.echo is None`;
   - `fabricate`: `satisfy` applied to `ref_a`, once per forbidden assertion, in order;
   - `wrong_<id>`: `falsify(ref_a, required[id])`.

   A `ProbeError` gives `built: false`, with the reason. That is a finding against `task.json`, except for `echo`.
4. Score each built probe. The graphs from `mute`, `satisfy` and `falsify` are already round-tripped. `empty` is
   `pack.parse({}, seed)`, and `echo` is `round_trip(pack.echo(seed))`. Run `va.graph_problems(parsed, target)` on
   each; any problem is a finding that names the probe and says that the pack's parser returned a graph the
   verifier refuses. Otherwise `va.score_graph(parsed, target, task)`. If
   `pack.echo`, `pack.render`, `pack.parse` or `pack.new_id` raises any `Exception`, report a finding against
   `task.json`: `"<probe>: the pack's <function> raised <Type>: <message>"`. A pack bug that only shows on some graphs is
   then still visible, and the exit code is still 1.
5. Self-checks: on `wrong_<id>`, assertion `<id>` must be among `failed_required`. On `fabricate`, every forbidden
   id must be among `held_forbidden`. Each failure is a finding against `task.json`:
   `"wrong_r3: the probe did not make r3 false after the parse"`.
6. Thresholds: one `checks` entry per rule in Global Constraints, in probe order. Skipped and unbuilt probes get no
   threshold check. Each failed check is a finding against `task.json`, for example
   `"mute scores 0.600, above the 0.50 limit"`, or against the reference file when a reference fails.
7. `ok` is true exactly when the findings list is empty. Findings come in probe order, so a re-run gives the same
   bytes.

- [ ] **Step 1: Write the failing tests,** using the toy pack and a toy task with three required assertions (a
  `count`, a `reach` and an `every`) and one forbidden `count`. Its two references differ in structure: `ref_a` has
  three items, and `ref_b` has four, with a different `needs` chain.
  - `test_a_good_task_passes` — `ok` is true; the probe names and order are as in Shared interfaces; every
    threshold check is ok; the verdict validates against `calibration-0.1.json`.
  - `test_the_verdict_is_deterministic` — two calls give `json.dumps(..., sort_keys=True)`-equal verdicts.
  - `test_each_probe_records_its_validity`.
  - `test_a_reference_below_1_fails` — `ref_b` lacks the item that the `count` needs. The finding names
    `reference_b.json`.
  - `test_a_reference_that_does_not_round_trip_is_a_finding` — a toy reference whose record has a field the toy
    renderer does not write.
  - `test_a_probe_the_parse_undoes_is_a_finding` — a required `every` over the id-derived field `extra`
    (`any_of: [false]`). Every candidate edit sets `extra`, and the parse undoes each one, so `wrong_<id>` has
    `built: false`, and the finding against `task.json` carries the `ProbeError` text.
  - `test_the_self_check_is_a_backstop` — with `falsify` patched to return the reference unchanged, the
    `wrong_<id>` self-check reports `"wrong_<id>: the probe did not make <id> false after the parse"`.
  - `test_a_too_permissive_task_fails_on_mute` — a task whose only required assertion is `count` of items `min: 1`.
    Then `mute` scores 1.0, and the finding names `mute`.
  - `test_fabricate_must_not_exceed_mute`.
  - `test_echo_is_skipped_for_exempt` and `test_echo_is_skipped_without_render_echo` — `built: false`, the reason
    is set, and there is no finding.
  - `test_a_forbidden_differ_cannot_be_fabricated` — a finding against `task.json`, with the `ProbeError` text.
  - `test_a_pack_render_that_raises_is_a_finding_not_an_exception`.
  - `test_a_task_the_verifier_refuses_returns_no_probes`.
  - `test_the_thresholds_are_epicbench_s` — `THRESHOLDS` equals the literal in Shared interfaces.
- [ ] **Step 2: Run them, and see them fail.**
- [ ] **Step 3: Write the schema and `calibrate()`, and register `"calibration"` in `ARTIFACT_SCHEMAS`.** Model
  the schema on `verdict-0.1.json`: `$id` equal to the filename, `schema_version` const `"0.1"`, and
  `additionalProperties: false` on every object. Do not add it to `STAGE_ARTIFACTS`. `adoptions`, `agents` and
  `gold` are registered the same way, and `test_docs_accuracy.py` requires docs only for `STAGE_ARTIFACTS` kinds
  and `waivers`.
- [ ] **Step 4: Run the tests, and see them pass.** Then run `make check`.
- [ ] **Step 5: Commit:** `feat(calibrate): Score references and probes against the mechanical gate`.

### Task 5: The epic-creator pack (outside the repository)

**Files (in `artifact_a2/`):** `pack/epic-creator/*`, `translate_seed.py`, `tests/test_pack.py`,
`tests/test_translate_seed.py`, `fixtures/`.

**Interfaces:**
- Consumes: A1's `pack/epic-creator/{target.json,parse_output.py}` (copy them; do not edit A1); epicbench's
  `build.py` functions `render_outputs` (line 143), `epic_id` (105), `chain` (123) and the `echo` branch of
  `probes` (lines 383-386), read and ported, never imported.
- Produces: a pack that `rubrica.pack.load_pack` accepts, and `translate_seed(seed_yaml: dict) -> dict`, a seed
  envelope with the collections `strategy` (`[{id, title, priority, problem}]`), `hlrs` (`[{id, priority, text}]`)
  and `components` (`[{name, team}]`). The strategy `id` is epicbench's `strat_id`. A recovery seed's `body` goes
  under `strategy[0].body`.

- [ ] **Step 1: Copy the fixtures to the Mac:** epicbench's `seeds/` and `build/<task>/outputs/{golden_a,golden_b}/`
  for the three tasks of the hand walk-throughs, none of them in the test split: `eb-001` (straightforward),
  `eb-003` (negative, so `exempt`), and `eb-014` (trap, with two `BRANCH` epics, `gated_by` and a forbidden
  `main_on_branch`). Also copy `annotations.yaml` from `build/dataset/<task>/`. Use `scp` into
  `artifact_a2/fixtures/`. Copy nothing else.
- [ ] **Step 2: Write the failing tests:**
  - `test_parse_matches_a1` — on the fixture goldens, the new `parse(files, seed)` equals A1's `parse(files,
    strat)`.
  - `test_round_trip_on_the_goldens` — for each fixture task and each golden: `parse(render(parse(files)))` equals
    `parse(files)` in records (`file` ignored) and edges.
  - `test_new_id_follows_the_branch_pattern` — a draft with branch `A` gets `<strat>-BRANCH-A-E<nnn>`; a draft
    without one gets `<strat>-E<nnn>`.
  - `test_render_derives_ids_and_counts` — a record copied under a new id renders with that id as `epic_id` and as
    the file name; the summary's `epic_count` and `critical_path_length` follow the graph.
  - `test_echo_is_one_epic_tracing_every_hlr`.
  - `test_the_pack_loads_in_rubrica` — `load_pack` with the branch's `src` on `PYTHONPATH`.
- [ ] **Step 3: Port `render_output.py`, `render_echo.py` and `translate_seed.py`.** Add
  `"single_valued_edges": ["gated_by"]` to the copied `target.json`. Fill the body text the parser does not read
  (description, scope, acceptance criteria) with fixed placeholders.
- [ ] **Step 4: Run the tests on the Mac, and see them pass.** Set `RUBRICA=<Mac clone>/src` the way A1's
  `load.py` reads it.
- [ ] **Step 5: Record it in the ledger** (`rubrica/.superpowers/sdd/progress.md`). There is no commit, because
  `artifact_a2/` has no git.

### Task 6: A2, the acceptance run (outside the repository)

**Files (in `artifact_a2/`):** `a2.py`, `tests/test_a2.py`, `report/` (written by the run).

**Interfaces:**
- Consumes: A1's `translate.translate(contract)`, imported read-only from `$B/artifact_a1/translate.py`; Task 5's
  pack and `translate_seed`; `rubrica.pack.load_pack` and `rubrica.calibrate.calibrate` from the CCC worktree;
  epicbench's `build/dataset/eb-*/annotations.yaml`, `seeds/eb-*.yaml`, `build/eb-*/outputs/golden_{a,b}/` and
  `build/gate.json`.
- Produces: `report/summary.md` and `report/report.json`, with provenance: the Rubrica HEAD, the Python version,
  and the sha256 of `calibrate.py`, `probes.py`, `pack.py`, `verify_artifacts.py` and each pack file.

**What `a2.py` does, per task (all 30):**
1. Build a task directory in a scratch folder:
   - `task.json` = `translate(annotations["epicbench"])`;
   - `seed.json` = `translate_seed(seed)`;
   - `reference_a.json` and `reference_b.json` = the pack's parse of `golden_a` and `golden_b`.
2. Run `calibrate`, with `exempt` for `form: negative` and `success` otherwise.
3. Record the verdict, and next to each probe, epicbench's score for the probe of the same name from `gate.json`
   (`golden_a` ↔ `reference_a`). This comparison is information only. The probes differ by design.

**It passes when:**
- all 30 verdicts are `ok`;
- every `wrong_<id>` self-check holds;
- both round trips hold on all 30 tasks.

Any task that fails is explained in `summary.md`. It is fixed in a probe method or in the pack, never in the
thresholds, and A2 is run again. A design question goes to Boaz, for example decision 6's mute fallback.

- [ ] **Step 1: Write `tests/test_a2.py` on the three fixture tasks.** It covers task-directory construction and
  the `exempt` mapping. It also pins what the hand walk-throughs predicted, as sets of failed assertions rather than
  exact scores:
  - eb-001: `wrong_r3` fails `["r3"]` only.
  - eb-003: `mute` fails r1, and scores ≤ 0.50. `echo` is skipped.
  - eb-014: `wrong_r6` fails `["r6", "r8"]` (the drop, not the type change). `wrong_r7` fails `["r7"]`.
    `fabricate` is built, with validity 1.0 (no cycle) and `held_forbidden` `["f1", "f2"]`.
  - All three verdicts are `ok`.

  Run the tests on the Mac. If a prediction fails, find out why before changing anything: the walk-through may be
  wrong, or the code may be. Record which one it was in the ledger.
- [ ] **Step 2: Push `feat/calibrate` to `fork`** (Boaz agreed on 2026-12-10). Then, on CCC, add the worktree `$W`
  of that branch: `git -C <CCC rubrica> fetch fork && git -C <CCC rubrica> worktree add $W fork/feat/calibrate`. Do
  not edit the CCC checkout itself. Then rsync `artifact_a2/` (without `fixtures/`) to `$B/artifact_a2/`.
- [ ] **Step 3: Submit A2** with the bsub prefix from Global Constraints, `-J rubrica-a2 -n 1`, running
  `cd $W && make setup && cd $B/artifact_a2 && RUBRICA=$W/src EPICBENCH=$B/epicbench uv run --project $W python
  a2.py`. `make setup` is in the job, not on the login node, and it gives the environment PyYAML (decision 13).
  Poll `bjobs` from a background loop.
- [ ] **Step 4: Read `report/summary.md`.** If any task fails, follow "It passes when" above, then submit again.
- [ ] **Step 5: Snapshot the passing report** to `$B/artifact_a2_snapshots/<date>-a2/`, and record the job id and
  the counts in the ledger.

### Task 7: The `rubrica calibrate` command and its docs

**Files:**
- Modify: `src/rubrica/cli.py`, `src/rubrica/findings.py`
- Modify: `docs/reference/cli.md`, `docs/reference/artifacts.md`, `docs/concepts/glossary.md`,
  `docs/design/rationale.md`, `docs/design/limitations.md`
- Test: `tests/unit/test_cli_calibrate.py`

**Interfaces:**
- Consumes: `load_pack`, `calibrate`, `TASK_FILES`, `OUTCOME_CLASSES`; `rubrica.artifacts.write_json`; the
  `Finding(artifact, layer, pointer, message)` class; `_report`.
- Produces: `rubrica calibrate --pack DIR --task-dir DIR [--outcome-class {success,underspecified,exempt}]
  [--out FILE]`. The default `--out` is `<task-dir>/calibration.json`.

**Exit codes:**

| Input | Exit |
|---|---|
| All checks pass | 0. stdout is the verdict path. |
| Any finding from `calibrate()` | 1. stdout is the verdict path, then one finding per line (`Finding` with layer `"calibrate"`, artifact = the blamed file in the task directory). |
| A task file that is missing, does not parse as JSON, or is not an object | 1, naming the file. No verdict is written. In S3 these files are model-written, so a re-dispatch can repair them. |
| `seed.json` that fails the `seed` schema | 1, naming `seed.json`. |
| A task file that exists but cannot be read (`chmod 000`) | 2. No prompt fixes a file permission. |
| `--pack` or `--task-dir` that is blank or not a directory; any `PackError` | 2. |
| An `--out` that cannot be written, or that is a symlink or not a regular file | 2. Write atomically, as `verify_artifacts._write_atomically` does. |

- [ ] **Step 1: Write the failing tests:**
  - `test_calibrate_exits_0_on_the_toy_task` — the verdict file exists and validates.
  - `test_calibrate_exits_1_with_one_finding_per_line` — the mute-permissive task. stdout's first line is the
    verdict path; each other line names `task.json`.
  - `test_a_missing_reference_is_1_naming_it`.
  - `test_unparseable_task_json_is_1_naming_it`.
  - `test_a_seed_failing_its_schema_is_1`.
  - `test_an_unreadable_task_file_is_2` (`chmod 000`; skip as root).
  - `test_an_unreadable_pack_is_2`.
  - `test_a_broken_pack_is_2`.
  - `test_an_out_symlink_is_refused_with_2`.
  - `test_an_unknown_outcome_class_is_a_usage_error`.
  - `test_a_1_never_has_empty_stdout` — run over every exit-1 case above.
- [ ] **Step 2: Run them, and see them fail.**
- [ ] **Step 3: Add `("calibrate", "...")` to `cli.SUBCOMMANDS`, its parser and its handler,** on the `emit`
  model (cli.py around lines 310 and 803). Add `"calibrate"` to the layer list in `findings.Finding`'s docstring.
- [ ] **Step 4: Write the docs.** Then run `uv run pytest tests/unit/test_docs_accuracy.py -q` and see it pass:
  - `cli.md`: a `### \`rubrica calibrate\`` section with the options, the exit-code table above, and one sentence
    saying it is not yet a pipeline stage.
  - `artifacts.md`, two sections:
    - "The target pack": its files, the functions and their signatures, the two `render` rules, and
      `single_valued_edges`.
    - "`calibration`": the verdict's keys; that it is in `ARTIFACT_SCHEMAS` and in no `STAGE_ARTIFACTS` entry,
      because no stage writes it yet; the probe table with the thresholds.
  - `glossary.md`: "target pack", "reference plan", "probe" and "mechanical gate".
  - `rationale.md`: why the mechanical gate is code. A model grading its own task's outputs would bring back the
    judgment the gate exists to check. The probes are deterministic, so two runs give the same verdict.
  - `limitations.md`, four entries, each with its ruling:
    - `calibrate` is not yet a stage, so gate 3 does not show it and `check-refs` does not require it;
    - no method makes a `differ` assertion true;
    - the pack's code runs in-process with the caller's rights;
    - a probe can carry a validity penalty from the sentinel value; it is recorded, not refused.
- [ ] **Step 5: Run the three gates,** then commit: `feat(calibrate): Add the rubrica calibrate command`.

### Task 8: Review and hand-off

- [ ] **Step 1: Run the three gates on the Mac,** and the full suite once on CCC through bsub (`-J rubrica-test
  -n 1`) in `$W`.
- [ ] **Step 2: A whole-branch review** by one Opus reviewer, given the diff `origin/main..feat/calibrate`, this
  plan and design sections 4, 7 and 9. It triages each Minor into must-fix, follow-up or drop. Fix the must-fix
  items test-first, then re-run the gates and A2.
- [ ] **Step 3: Write `.superpowers/sdd/pr-body-s2.md`:** what S2 adds, A2's numbers and their provenance, the
  scope decision (wiring in S3), and the limitations entries. Stop. Push and open the PR only on Boaz's word,
  addressed to George Kour only.
