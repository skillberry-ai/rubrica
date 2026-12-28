# Artifact binding s4-pr1: the aeh dataset — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `rubrica emit --format aeh` writes the run's artifact tasks as an agent-eval-harness dataset, with a
shipped judge, and `rubrica smoke` replays every calibrated probe through that judge to prove it scores as
Rubrica does.

**Architecture:** A new writer, `emit_aeh.py`, sits beside the Harbor writer `emit_harbor.py` (today's `emit.py`, renamed); the CLI picks one with
`--format`. The dataset holds one case folder per artifact scenario and one `judge/` folder: Rubrica's verifier,
the pack's parser and target, and a small standard-library glue module with the harness's judge interface. The
pack format gains a `context/` folder and a defined `render_input` result. `rubrica repack` replaces a run's pack,
`rubrica aeh-profile` writes the machine-specific harness profile, and a replay inside smoke compares the shipped
judge with Rubrica's own scorer.

**Tech Stack:** Python 3.13, standard library (plus PyYAML only where a pack parser or the tests need it),
argparse CLI, JSON Schema documents under `src/rubrica/schema/`, pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-artifact-binding-s4-design.md` (approved 2026-12-24). This plan is
s4-pr1, the spec's "PR 1, the dataset". s4-pr2 (real runs and gate 4) gets its own plan.

**Facts this plan is built on** (read-only surveys, 2026-12-24, kept outside the repository): the Rubrica code at
72611d7, and agent-eval-harness v1.69.0 at 1c04462. File and line references below are from those surveys; check
them against the code before editing.

## Global Constraints

- The exit-code contract for every changed subcommand: 0 clean; 1 findings, one per line on stdout, naming the
  right artifact, and a 1 never has empty stdout; 2 usage error or unreadable input. The unreadable-input paths
  are tested.
- `emit` stays deterministic: the same inputs give a byte-identical dataset.
- `src/rubrica/suite/verify_artifacts.py` stays standard-library only, and so does the new
  `src/rubrica/suite/rubrica_judge.py`. Neither may import `rubrica`.
- Rubrica's own code never imports `yaml` (pyproject.toml's `packs` extra comment). Only pack code and tests may.
- The harness is pinned: agent-eval-harness v1.69.0 at commit 1c04462. Its judge call is
  `fn(outputs=record)` and the result is read as `(value, rationale)`.
- Every tool-bound run gives the same Harbor bytes and the same smoke report as before.
- `test_docs_accuracy.py` fails until the documents match the code, so each task updates its own documents.
- User-facing docs (everything outside `docs/superpowers/`, shipped skill files included): no stage labels such
  as "S4", no citation of `docs/superpowers` or of a review, no bare `#N`, no hand-typed test counts, no heading
  that counts something that grows. No `#NN` in any `.py` under `src/` or `tests/`.
- Commits: `git commit -S -s` with the trailer `Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>`. Never
  `Co-Authored-By`, never `--no-verify`. If signing fails, stop and report it.
- Tests run from the worktree root with `BROWSER=true PYTHONPATH=$PWD/src:$PWD/console .venv/bin/python -m pytest
  -q <files>`. Create `.venv` once with `make setup`. Do not use `uv run`.

## Corrections to the spec found while planning

The harness and code surveys showed that some of the spec's details would not work as written. Each line gives the
plan's version and the reason. None changes a decision Boaz made.

1. **A judge that cannot work raises `JudgeError` with a non-empty message; it does not return `(None, reason)`.**
   The harness shows a `None` value as SKIP and leaves it out of every count; only a raised error with a message
   is counted as an error.
2. **The case contract is inline in `annotations.yaml`, under one top-level key, `rubrica`.** The case folder has
   no `task.json` or `seed.json`. The harness reads any short top-level string annotation that names a file under
   the dataset root as that file, even one in another case's folder; nested values are never read as files.
3. **emit does not write `profile.yaml`; the new command `rubrica aeh-profile` does.** A profile's `extends:` must
   be relative to the profile's folder and its `dataset.path` absolute, so it depends on the machine and cannot be
   byte-identical.
4. **The judge ignores `files` entries under `_modified/`,** which the harness adds for files the agent changed
   outside the declared outputs. **A binary entry in a declared output scores 0, with the reason.**
5. **`groups.json` records each case's `capability_refs` only.** A Rubrica scenario has no cell field.
6. **`input.yaml`, `annotations.yaml` and the profile are written as canonical JSON text,** which YAML reads, with
   every character PyYAML refuses or folds written as an escape.
7. **The toy pack already has `render_input.py`.** What is new is calling it and its result shape:
   `{"fields": {...}, "files": {...}}`.
8. **Calibration verdicts do not record `context/` files.** No score depends on them, so a context change must not
   make a verdict out of date.
9. **The replay scores each rebuilt probe twice on the same files:** with the shipped judge, and with Rubrica's own
   scorer. A difference between those two is a judge finding. A difference between Rubrica's scorer and the stored
   calibration score is a separate finding: the pack's round trip is not stable.
10. **After `repack`, a changed calibration is a stderr note from `calibrate`, not a finding.** A finding tells
    the orchestrator that a re-dispatch can repair the run.
11. **`validate --stage emit` and `--stage smoke` accept either output.** A run that has one of a stage's two
    outputs owes none of the other.
12. **This PR makes two small console changes** so an artifact-only run does not stall at emit: the emit step is
    done when either output exists, and smoke runs without a roster when `06-suite/` is empty. The rest of the
    console work stays in s4-pr2.
13. **For s4-pr2, recorded here:** one harness run is one trial (three trials are three run folders); the
    transcript is `cases/<id>/stdout.log`; judge results are only in the run's `summary.yaml`; annotations are read
    from the dataset at scoring time.
14. **`emit.py` is renamed `emit_harbor.py`** (Boaz, 2026-12-24), so the two writers are named by their formats.
    This is Task 5, a pure rename.

## Review Focus

1. **Seed or task strings that YAML reads specially** (U+2028, U+0085, U+007F to U+009F, a leading `- ` or `#`,
   `yes`, tabs, emoji): `input.yaml` and `annotations.yaml` must load back with `yaml.safe_load` to exactly the
   source data. Test in Task 3.
2. **A `render_input` path that leaves the case folder or takes a reserved name** (`../x`, `/abs`, `a/../../b`,
   `annotations.yaml`, a context file's path): a finding on the instance's seed, and nothing written for that
   case. Test in Task 6.
3. **A pack `context/` entry that is a symlink, a FIFO, a name with a space or a `:`, or `__pycache__`:**
   intake refuses with exit 2, except `__pycache__`, which it skips. Test in Task 1.
4. **A dataset that went stale:** emitted, then the pack was repacked or an instance changed. check-refs names the
   stale file and the command to re-run. Test in Task 7.
5. **A shipped judge that hangs or exits without a result** (a pack parser in a loop, or `sys.exit`): smoke
   reports a finding that names the case and does not crash. Test in Task 10.

- In the test sketches below, `cli(...)`, `sha256_of`, `read_manifest`, `toy_seed`, `toy_input_fields` and the
  like stand for the repo's existing test helpers (tests/toy.py, tests/toy_artifact.py, tests/builders.py,
  tests/artifact_graphs.py) or for small local helpers in the new test file. The assertions are what is fixed.

---

## File structure

- `src/rubrica/pack.py` — the `context/` name rule and the `render_input` result check.
- `src/rubrica/intake.py` — copies `context/`.
- `src/rubrica/schema/manifest-0.1.json` — `pack.files` accepts `context/...` names.
- `src/rubrica/refs.py` — the pack checks know `context/`; new `check_dataset` and `check_replay`.
- `src/rubrica/yamltext.py` (new) — canonical JSON text that YAML reads back exactly.
- `src/rubrica/paths.py` — the dataset and replay paths.
- `src/rubrica/suite/rubrica_judge.py` (new, shipped) — the harness judge glue.
- `src/rubrica/emit_aeh.py` (new) — the aeh writer and the per-format split of scenarios.
- `src/rubrica/emit_harbor.py` (renamed from `emit.py`) — loses the artifact refusal and carries tool scenarios only.
- `src/rubrica/profile.py` (new) — `rubrica aeh-profile`.
- `src/rubrica/repack.py` (new) — `rubrica repack`.
- `src/rubrica/replay.py` (new) — the replay.
- `src/rubrica/calibrate.py`, `calibrate_stage.py` — the probe graphs for the replay, and change notes.
- `src/rubrica/validate.py`, `src/rubrica/summary.py`, `src/rubrica/cli.py` — wiring.
- `src/rubrica/schema/dataset-annotations-0.1.json`, `replay-0.1.json` (new).
- `console/rubrica_console/pipeline.py`, `jobs.py` — the two console changes.
- `tests/fixtures/toy-artifact-pack/` — a `context/` file and the new `render_input` result.
- Docs: `docs/reference/cli.md`, `docs/reference/artifacts.md`, `docs/concepts/artifact-contract.md`,
  `docs/design/limitations.md`, `docs/concepts/glossary.md`, `docs/concepts/pipeline.md`, `docs/design/rationale.md`, the rb-emit and rb-orchestrate skills,
  and the pipeline diagram.

---

### Task 1: The pack's `context/` folder

**Files:**
- Modify: `src/rubrica/pack.py` (near `PACK_FILES`, :55-56)
- Modify: `src/rubrica/intake.py` (`_pack_files` :382-412, `_read_pack`, `_write_pack` :444-451)
- Modify: `src/rubrica/schema/manifest-0.1.json` (`pack`, :121-140)
- Modify: `src/rubrica/refs.py` (`_examine_pack` :2434-2567, `_pack_input_names` :7236)
- Create: `tests/fixtures/toy-artifact-pack/context/notes/area-guide.txt` (a few lines of plain text)
- Test: `tests/unit/test_intake_pack.py`, `tests/unit/test_refs_pack.py`, `tests/unit/test_calibrate_stage.py`

**Interfaces:**
- Produces: `pack.CONTEXT_DIR = "context"`, `pack.CONTEXT_MAX_FILES = 256`, `pack.CONTEXT_MAX_BYTES = 1_048_576`
  (per file), and `pack.context_name_problem(name: str) -> str | None`, which returns None for a valid
  `context/<segment>(/<segment>)*` name. A segment matches `[A-Za-z0-9._-]+` and is not `.`, `..` or
  `__pycache__`.
- Produces: manifest `pack.files` keys `context/<rel>` with the file's sha256, written by intake.
- Produces: `refs._pack_input_names(run)` returns only names in `PACK_FILES + OPTIONAL_FILES`, so calibration
  verdict `inputs` never list a context file.

- [ ] **Step 1: Write the failing tests**

```python
# test_intake_pack.py
def test_intake_copies_and_records_context_files(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="intake")
    rel = "context/notes/area-guide.txt"
    assert (run.pack_dir / rel).read_bytes() == (TOY_PACK / rel).read_bytes()
    assert read_manifest(run)["pack"]["files"][rel] == sha256_of(TOY_PACK / rel)

@pytest.mark.parametrize("bad", ["a symlink", "a fifo", "bad name.txt", "bad:name.txt"])
def test_intake_refuses_a_bad_context_entry(tmp_path, bad):
    # build a copy of the toy pack with the bad entry under context/, run intake --pack on it
    ...
    assert result.exit_code == 2 and "context" in result.stderr
    assert not run_root.exists() or not (run_root / "00-pack").exists()

def test_intake_skips_pycache_in_context(tmp_path): ...  # copy has no __pycache__, exit 0

def test_manifest_schema_accepts_context_names():
    names = schema["properties"]["pack"]["properties"]["files"]["propertyNames"]
    # the enum of PACK_FILES + OPTIONAL_FILES still holds, plus the context pattern
    ...

# test_refs_pack.py
def test_check_pack_reports_an_edited_context_file(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="intake")
    (run.pack_dir / "context/notes/area-guide.txt").write_text("changed\n")
    assert any("has changed since intake" in f.message for f in check_pack(run))

def test_check_pack_reports_an_unrecorded_context_file(tmp_path):
    ...  # add 00-pack/context/extra.txt
    assert any("does not record" in f.message for f in check_pack(run))

# test_calibrate_stage.py
def test_calibration_inputs_name_no_context_file(tmp_path):
    run = build_toy_artifact_run(tmp_path, upto="calibrate")
    verdict = json.loads(run.calibration(ARTIFACT_SIDS[0]).read_text())
    assert not [k for k in verdict["inputs"] if k.startswith("00-pack/context/")]
```

- [ ] **Step 2: Run them and see them fail**

Run: `BROWSER=true PYTHONPATH=$PWD/src:$PWD/console .venv/bin/python -m pytest -q tests/unit/test_intake_pack.py
tests/unit/test_refs_pack.py tests/unit/test_calibrate_stage.py`
Expected: the new tests FAIL (intake refuses `context`, which "is not a pack file").

- [ ] **Step 3: Implement**

- intake `_pack_files` walks `context/` (sorted), refuses with the existing refusal style: a symlink, a non-regular
  file, a name `context_name_problem` rejects, more than `CONTEXT_MAX_FILES` files, a file over
  `CONTEXT_MAX_BYTES`. It reads context files with `pack.read_pack_file`.
- The manifest schema's `propertyNames` becomes `anyOf` of the existing enum and the pattern
  `^context/[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$`. Update the pin in test_intake_pack.py (:342-343) to match.
- `_examine_pack` hashes recorded context names like other files, and walks `00-pack/context/` for unrecorded
  files (skipping `__pycache__`).
- Update the tests that list the toy pack's files exactly (test_intake_pack.py:76-77, test_pack.py:664).

- [ ] **Step 4: Run the tests above, then every test that builds a toy artifact run**

Run: the Step 2 command, then `... pytest -q tests/unit -k "artifact or pack or calibrat or drivable"`
Expected: PASS.

- [ ] **Step 5: Docs.** In `docs/reference/artifacts.md`, "The target pack" (file table :1576-1582, intake
paragraph ~1747-1758) and "The manifest's pack field" (:392-445): the `context/` folder, its name rule and limits,
and that calibration does not record it. Same in `docs/concepts/artifact-contract.md` (00-pack entries :83-88).

- [ ] **Step 6: Commit**

```bash
git add -A src/rubrica tests docs
git commit -S -s -m "pack: a context/ folder of fixed files, copied and hashed by intake" \
  -m "Assisted-By: Claude (Anthropic AI) <noreply@anthropic.com>"
```

---

### Task 2: The `render_input` result and its check

**Files:**
- Modify: `src/rubrica/pack.py`
- Modify: `src/rubrica/calibrate.py` (`_guarded` :440, `_wrong_type` ~610, `ARGUMENTS` :91-96)
- Modify: `tests/fixtures/toy-artifact-pack/render_input.py`
- Test: `tests/unit/test_pack.py` (:227, 237-245), `tests/unit/test_calibrate_stage.py` (:90)

**Interfaces:**
- Produces: the contract `render_input(seed: dict) -> {"fields": dict[str, str], "files": dict[str, str]}`.
  `fields` fill the case's `input.yaml`; `files` are written into the case folder, at paths relative to the agent's
  workspace root.
- Produces: `pack.RESERVED_CASE_NAMES = ("input.yaml", "input.yml", "input.json", "answers.yaml",
  "annotations.yaml")` and `pack.input_problems(result: object, context_paths: frozenset[str]) -> list[str]`. It
  returns one plain message per problem. A field name must match `[A-Za-z_][A-Za-z0-9_]*` and its value must be a
  str. A file path must be POSIX and relative, with no empty, `.` or `..` segment, no backslash and no NUL. Its
  first segment must not be a reserved name, and the path must not be one of `context_paths` (the case-relative
  paths of the pack's context files). Every value must be a str.
- Produces: `calibrate._guarded(pack)` also wraps `render_input` when the pack has one, with the same rules as the
  other four functions: an exception becomes `_PackRaised`, and the result is copied.

- [ ] **Step 1: Write the failing tests**

```python
def test_toy_render_input_returns_fields_and_files(toy_pack):
    out = toy_pack.render_input(toy_seed())
    assert set(out) == {"fields", "files"}
    assert out["fields"] == {"title": toy_seed()["collections"]["run"][0]["fields"]["title"]}
    assert "brief.md" in out["files"]

@pytest.mark.parametrize("result, needle", [
    ({"files": {}}, "fields"),
    ({"fields": {"1x": "a"}, "files": {}}, "1x"),
    ({"fields": {"t": 3}, "files": {}}, "t"),
    ({"fields": {}, "files": {"../x": "a"}}, "../x"),
    ({"fields": {}, "files": {"/abs": "a"}}, "/abs"),
    ({"fields": {}, "files": {"a/../../b": "a"}}, "a/../../b"),
    ({"fields": {}, "files": {"annotations.yaml": "a"}}, "annotations.yaml"),
    ({"fields": {}, "files": {"notes/area-guide.txt": "a"}}, "notes/area-guide.txt"),
    ({"fields": {}, "files": {"x.md": b"a"}}, "x.md"),
])
def test_input_problems_names_each_bad_part(result, needle):
    problems = input_problems(result, frozenset({"notes/area-guide.txt"}))
    assert problems and any(needle in p for p in problems)

def test_input_problems_accepts_a_good_result():
    assert input_problems({"fields": {"t": "x"}, "files": {"a/b.md": "x"}}, frozenset()) == []
```

(Adjust the toy seed accessor to the real shape of the toy seed; the assertion is that `title` comes from the
seed's run record.)

- [ ] **Step 2: Run them and see them fail** — Run: `... pytest -q tests/unit/test_pack.py`; Expected: FAIL.

- [ ] **Step 3: Implement** `input_problems` in pack.py, the toy `render_input` result, and the `_guarded`
extension. Update test_pack.py:237-245 and test_calibrate_stage.py:90 to the new result.

- [ ] **Step 4: Run** `... pytest -q tests/unit/test_pack.py tests/unit/test_calibrate_stage.py
tests/unit/test_calibrate.py`; Expected: PASS.

- [ ] **Step 5: Docs.** artifacts.md's pack file table row for `render_input.py` (:1582) and a short paragraph on
its result and the path rule; `docs/concepts/artifact-contract.md:88`; `docs/concepts/glossary.md:656`.

- [ ] **Step 6: Commit** — `"pack: render_input returns input fields and files, checked before use"`.

---

### Task 3: Dataset paths and the YAML text writer

**Files:**
- Create: `src/rubrica/yamltext.py`
- Modify: `src/rubrica/paths.py` (near `suite_dir` :600, `task_dir` :753, `scenario_ids_with_tasks` :829)
- Modify: `docs/concepts/artifact-contract.md` ("A run on disk" tree, :63-121)
- Test: `tests/unit/test_yamltext.py` (new), `tests/unit/test_paths.py`

**Interfaces:**
- Produces in `RunPaths`: `dataset_dir` = `root/"06-dataset"`, `dataset_cases_dir` = `dataset_dir/"cases"`,
  `dataset_case(sid)` = `dataset_cases_dir/safe_segment(sid)`, `dataset_judge_dir` = `dataset_dir/"judge"`,
  `dataset_index` = `dataset_dir/"index.json"`, `dataset_groups` = `dataset_dir/"groups.json"`, `replay_report` =
  `root/"07-replay.json"`, and `scenario_ids_with_cases() -> list[str]`, which behaves like
  `scenario_ids_with_tasks` on `dataset_cases_dir`.
- Produces: `yamltext.yaml_text(doc: object) -> str`: `json.dumps(doc, indent=2, sort_keys=True,
  ensure_ascii=False)` plus `"\n"`, with each character outside PyYAML's printable set (`\t \n \r`, U+0020 to
  U+007E, U+00A0 to U+D7FF, U+E000 to U+FFFD, U+10000 and above), and also U+0085, U+2028, U+2029 and U+FEFF,
  written as `\uXXXX`. `yamltext.yaml_scalar(text: str) -> str` returns one such double-quoted scalar.

- [ ] **Step 1: Write the failing tests**

```python
TRICKY = ["ab", "a\u0085b", "a\x7fb\x9f", "- not a list", "# not a comment", "yes", "on", "a\tb",
          "emoji \U0001F600", "﻿bom", "  lead and trail  ", "", "line\nbreak", 'quote " and \\']

@pytest.mark.parametrize("s", TRICKY)
def test_yaml_text_round_trips_through_pyyaml(s):
    doc = {"k": s, "list": [s], "nested": {"v": s}}
    assert yaml.safe_load(yaml_text(doc)) == doc

def test_yaml_text_is_json_and_byte_stable():
    doc = {"b": 1, "a": ["x"]}
    assert yaml_text(doc) == yaml_text(json.loads(yaml_text(doc)))
    assert json.loads(yaml_text(doc)) == doc

def test_yaml_scalar_round_trips():
    for s in TRICKY:
        assert yaml.safe_load("k: " + yaml_scalar(s)) == {"k": s}

def test_run_paths_name_the_dataset(tmp_path):
    run = RunPaths(tmp_path)
    assert run.dataset_case("scn-plan") == tmp_path / "06-dataset" / "cases" / "scn-plan"
    assert run.replay_report == tmp_path / "07-replay.json"
```

- [ ] **Step 2: Run and see them fail** — `... pytest -q tests/unit/test_yamltext.py tests/unit/test_paths.py`.
- [ ] **Step 3: Implement** both. Add every new path to the artifact-contract tree (the docs test at
`test_docs_accuracy.py:1120` checks it).
- [ ] **Step 4: Run** the Step 2 files plus `tests/unit/test_docs_accuracy.py`; Expected: PASS.
- [ ] **Step 5: Commit** — `"paths: the aeh dataset and replay paths; yamltext writes YAML as JSON text"`.

---

### Task 4: The shipped judge

**Files:**
- Create: `src/rubrica/suite/rubrica_judge.py` (shipped by `suite/*.py` package data)
- Test: `tests/unit/test_rubrica_judge.py` (new)

**Interfaces:**
- Consumes: the files next to it in a judge folder: `verify_artifacts.py`, `parse_output.py`, `target.json`.
- Produces: `class JudgeError(RuntimeError)`, and `judge(outputs: dict | None = None, **arguments) ->
  tuple[float, str]`, where the second item is the verifier's rationale.
- Produces a CLI: `python rubrica_judge.py --replay REQUEST.json --out RESULT.json`. REQUEST is
  `{"items": [{"name": str, "outputs": dict}]}`. RESULT is `{"items": [{"name", "score", "rationale"} or
  {"name", "error"}]}`, in request order. Exit 0 when RESULT is written, and 2 (with a stderr line
  `rubrica_judge.py: ...`) for an unreadable request.

Rules, in this order:
1. `outputs` must be a dict. `outputs.get("annotations_error")`, when set, raises `JudgeError` carrying it.
2. `outputs["annotations"]["rubrica"]` must be a dict with dict values `task` and `seed`. If not:
   `JudgeError("rubrica judge: the case's annotations.yaml has no rubrica contract")`.
3. `files` = the entries of `outputs["files"]` whose key does not start with `_modified/`. An entry whose value
   is not a str (the harness's binary marker) returns `(0.0, "<path> is not a text file, so the output cannot be
   read")`.
4. `graph = parse(files, seed)`. Any exception raises `JudgeError(f"rubrica judge: the pack's parse raised
   {type(exc).__name__}: {exc}")`.
5. `problems = verify_artifacts.check(graph, target, task)`. Any problem raises `JudgeError` naming the first one.
6. `verdict = verify_artifacts.score_graph(graph, target, task)`, and the function returns
   `(verdict["score"], verify_artifacts.rationale(verdict))`.

Every `JudgeError` message is non-empty. The sibling modules load by file path with `importlib.util`, under names
that cannot clash (`rubrica_judge_verify`, `rubrica_judge_parse`). They load once per process, behind a lock,
because the harness judges cases on several threads. Allowed imports: `argparse`, `importlib.util`, `json`,
`pathlib`, `sys`, `threading`, `traceback`.

- [ ] **Step 1: Write the failing tests.** A fixture copies the four files into `tmp_path/judge`: the two suite
files, plus `parse_output.py` and `target.json` from `TOY_PACK`. It loads `rubrica_judge` from there by path.

```python
def test_judge_scores_like_rubrica(judge_mod, toy_pack, toy_task, toy_seed, toy_reference_a):
    files = toy_pack.render(toy_reference_a, toy_seed)
    want = va.score_graph(toy_pack.parse(files, toy_seed), toy_pack.target, toy_task)["score"]
    score, why = judge_mod.judge(outputs={"files": files, "annotations": contract(toy_task, toy_seed)})
    assert score == want and why

def test_judge_ignores_modified_entries(judge_mod, ...):
    files = {**toy_files, "_modified/notes.txt": "x"}
    assert judge_mod.judge(outputs={"files": files, ...})[0] == judge_mod.judge(outputs={"files": toy_files, ...})[0]

def test_a_binary_output_scores_zero(judge_mod, ...):
    files = {**toy_files, "out/x.bin": {"_binary": True, "path": "/x", "name": "x.bin"}}
    assert judge_mod.judge(outputs={"files": files, ...}) == (0.0, ANY_STR_NAMING("out/x.bin"))

@pytest.mark.parametrize("annotations", [{}, {"rubrica": {}}, {"rubrica": {"task": {}, "seed": []}}])
def test_no_contract_raises_with_a_message(judge_mod, annotations):
    with pytest.raises(judge_mod.JudgeError, match="no rubrica contract"):
        judge_mod.judge(outputs={"files": {}, "annotations": annotations})

def test_a_parse_that_raises_is_a_judge_error(...): ...   # parse_output.py replaced by one that raises

def test_the_judge_imports_only_the_standard_library():   # AST walk of rubrica_judge.py

def test_the_judge_runs_without_rubrica(tmp_path):        # sys.executable -I -S rubrica_judge.py --replay ...
    # as test_verify_artifacts_contract.py:786-815 does; the toy parser is stdlib-only
```

- [ ] **Step 2: Run and see them fail** — `... pytest -q tests/unit/test_rubrica_judge.py`.
- [ ] **Step 3: Implement** `rubrica_judge.py`.
- [ ] **Step 4: Run** the file again; Expected: PASS.
- [ ] **Step 5: Commit** — `"suite: rubrica_judge, the agent-eval-harness judge for artifact tasks"`.

---

### Task 5: Rename `emit.py` to `emit_harbor.py`

A pure rename, with no change in behaviour. It comes before the aeh writer, so the two writers are named by their
formats from the start (Boaz, 2026-12-24).

**Files:**
- Rename: `src/rubrica/emit.py` → `src/rubrica/emit_harbor.py` (`git mv`)
- Modify: every import of `rubrica.emit` and every mention of `emit.py` in code, comments, docstrings, shipped
  skill files and user docs. From the survey: `src/rubrica/{brief,cli,smoke}.py`, `src/rubrica/suite/verify.py`,
  `src/rubrica/skills/rb-emit/{SKILL,exercise}.md`, `src/rubrica/skills/rb-orchestrate/SKILL.md`, 14 test files
  under `tests/unit/`, and `docs/{concepts/glossary,design/findings,design/rationale,guides/invoking-rubrica,
  reference/artifacts}.md`. Find them again with `grep -rlE 'rubrica\.emit\b|from rubrica\.emit import|emit\.py'
  src tests console scripts docs | grep -v docs/superpowers`.
- Do not touch: anything under `docs/superpowers/` (dated records), and the subcommand name `emit`, the stage name
  `emit` and the skill name `rb-emit`, which stay as they are.

**Interfaces:**
- Produces: the module `rubrica.emit_harbor`, with every name `rubrica.emit` had (`emit_run`,
  `suite_template_dir`, `VERIFIER_TIMEOUT_SEC`, `AGENT_TIMEOUT_SEC`, `TEMPLATE_FILES`, ...). No `rubrica.emit`
  shim is left behind.

- [ ] **Step 1: Rename** with `git mv src/rubrica/emit.py src/rubrica/emit_harbor.py`, then update the imports
and mentions listed above.
- [ ] **Step 2: Check** that `grep -rlE 'rubrica\.emit\b|from rubrica\.emit import|emit\.py' src tests console
scripts docs | grep -v docs/superpowers` prints nothing, and that `python -c "import rubrica.emit"` fails.
- [ ] **Step 3: Run the whole suite:** `BROWSER=true PYTHONPATH=$PWD/src:$PWD/console .venv/bin/python -m pytest
-q`; Expected: PASS with the same number of tests as before the rename.
- [ ] **Step 4: Commit** — `"refactor: emit.py becomes emit_harbor.py, named by its output format"`.

---

### Task 6: `emit --format aeh`

**Files:**
- Create: `src/rubrica/emit_aeh.py`
- Modify: `src/rubrica/emit_harbor.py` (remove `_refuse_artifact_tests` :404-446 and its call :498; carry tool
  scenarios only)
- Modify: `src/rubrica/cli.py` (emit subparser :135, :348-349; dispatch :1304-1309)
- Modify: `src/rubrica/skills/rb-emit/SKILL.md`, `src/rubrica/skills/rb-orchestrate/SKILL.md` (A3 :414-427,
  B11 :1058-1097, the 106-character line at :1063)
- Test: `tests/unit/test_emit_aeh.py` (new); update `test_drivable_artifacts.py:729-790`,
  `test_emit_contract.py:272-295` and `:420-444`, `test_verdict_rules.py:432-465`, `test_skills_emit.py:87-103`,
  `test_skills_orchestrate.py:893-927`

**Interfaces:**
- Consumes: Task 1 context names, Task 2 `input_problems` and guarded `render_input`, Task 3 paths and
  `yaml_text`, Task 4's judge file name.
- Produces: `emit_aeh.FORMATS = ("harbor", "aeh")`, `emit_aeh.JUDGE_TEMPLATE_FILES = ("rubrica_judge.py",
  "verify_artifacts.py")` (read with `emit_harbor.suite_template_dir()`), `emit_aeh.CONTRACT = "rubrica-aeh/v1"`, and:
  - `carried_by(run: RunPaths, world: Any, scenarios: Any) -> dict[str, list[str]]`, with keys `harbor`, `aeh`
    and `neither`. It covers active scenarios that have an instance folder, in 02-scenarios.json order. `aeh` is
    `refs.active_artifact_instances`. `harbor` is the scenarios with no artifact-bound capability, which is
    today's emit set. `neither` is the rest.
  - `not_carried_notes(split: dict[str, list[str]], fmt: str) -> list[str]` returns the exact lines:
    - harbor: `note: --format harbor does not carry {n} artifact scenario(s): {ids}; emit them with --format aeh`
    - aeh: `note: --format aeh does not carry {n} tool scenario(s): {ids}; emit them with --format harbor`
    - both: `note: no format carries {n} scenario(s) that mix binding kinds: {ids}`
    Here `{ids}` is comma-separated, and a list with no scenarios gives no line.
  - `emit_dataset(run: RunPaths) -> tuple[list[str], list[Finding]]`.
- Produces: `emit_harbor.emit_run(run)` with the same signature, emitting only the `harbor` scenarios.
- Produces the dataset layout:
  - `06-dataset/cases/<sid>/input.yaml` = `yaml_text(fields)`;
  - each `render_input` file at its path;
  - each pack context file at its path minus the leading `context/`;
  - `annotations.yaml` = `yaml_text({"rubrica": {"contract": CONTRACT, "run_id", "scenario_id",
    "capability_refs", "task", "seed", "calibration": {"scores": {probe name: score}}}})`.
  - `06-dataset/judge/`: the two template files, plus `parse_output.py` and `target.json` copied byte for byte from
    `00-pack/`.
  - `06-dataset/groups.json` = `{"schema_version": "0.1", "cases": {sid: {"capability_refs": [...]}}}`.
  - `06-dataset/index.json` = `{"schema_version": "0.1", "files": {rel: sha256}}`, for every other file under
    `06-dataset/`.
  - JSON files use `artifacts.write_json`, and YAML files use `yaml_text`.

`emit_dataset` flow:
1. No world model or scenario list: the same findings as `emit_run`.
2. When `carried_by(...)["aeh"]` is not empty:
   - `refs.refuse_an_unusable_pack(run, world, writer="emit")`;
   - the pack is `calibrate._guarded(load_pack(run.pack_dir))`;
   - no `render_input` raises `UsageError(f"{run.pack_dir} has no render_input.py; --format aeh needs it to write
     each case's input. Nothing in 06-dataset was changed")`;
   - missing judge templates raise `UsageError` before anything is written.
3. For each case:
   - the challenge verdict follows emit's rules (no verdict, or `re-seed`, is a finding; any other non-accept is
     skipped);
   - the calibration state (`refs.calibration_states`) must be current and ok, or there is a finding on
     `run.calibration(sid)`: `"{sid} has no current, passing calibration verdict; run rubrica calibrate --run
     {run.root}, then emit again"`;
   - `render_input(seed)` must give no `input_problems`, or there is a finding on `run.seed(sid)` for each
     problem.
4. Everything is built in memory first. Then `06-dataset/` is removed and written again with the cases that had
   no finding. With no case to write, `06-dataset/` is removed and nothing is written.

CLI:
- `--format` takes `choices=FORMATS`, with `default="harbor"`. The help becomes "compile accepted instances into
  Harbor packages or an agent-eval-harness dataset".
- Dispatch runs `emit_run` or `emit_dataset`, prints each emitted `task_dir` or `dataset_case` path on stdout,
  prints `not_carried_notes(...)` on stderr, and returns `_report(findings)`.

- [ ] **Step 1: Write the failing tests** (in test_emit_aeh.py, on `build_toy_artifact_run(tmp_path,
upto="calibrate")` unless noted)

```python
def test_emit_aeh_writes_the_dataset(run):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    case = run.dataset_case("scn-plan")
    ann = yaml.safe_load((case / "annotations.yaml").read_text())["rubrica"]
    assert ann["contract"] == "rubrica-aeh/v1" and ann["scenario_id"] == "scn-plan"
    assert ann["task"] == json.loads(run.artifact_task("scn-plan").read_text())
    assert yaml.safe_load((case / "input.yaml").read_text()) == toy_input_fields("scn-plan")
    assert (case / "notes/area-guide.txt").read_bytes() == (TOY_PACK / "context/notes/area-guide.txt").read_bytes()
    assert sorted(p.name for p in run.dataset_judge_dir.iterdir()) == [
        "parse_output.py", "rubrica_judge.py", "target.json", "verify_artifacts.py"]
    index = json.loads(run.dataset_index.read_text())["files"]
    assert all(sha256_of(run.dataset_dir / rel) == d for rel, d in index.items())

def test_emit_aeh_is_byte_stable(run): ...          # two emits, every byte of 06-dataset equal

def test_a_case_without_current_calibration_is_a_finding(run): ...   # edit a probe score in 05-calibration/

def test_a_pack_without_render_input_is_exit_2(run): ...  # remove it from 00-pack and the manifest; 06-dataset untouched

def test_missing_judge_templates_are_exit_2(run, monkeypatch, tmp_path):
    monkeypatch.setenv("RUBRICA_SUITE_DIR", str(tmp_path / "empty"))
    ...  # exit 2, an existing 06-dataset is unchanged

@pytest.mark.parametrize("path", ["../x", "/abs", "a/../../b", "annotations.yaml", "notes/area-guide.txt"])
def test_a_bad_render_input_path_is_a_finding_and_writes_nothing_outside(run, path): ...

def test_aeh_on_a_tool_run_notes_the_tool_scenarios(tmp_path):
    run = build_toy_run(tmp_path)
    r = cli("emit", "--run", run.root, "--format", "aeh")
    assert r.exit_code == 0 and not run.dataset_dir.exists()
    assert "--format aeh does not carry 4 tool scenario(s)" in r.stderr

def test_harbor_on_an_artifact_run_notes_and_writes_nothing(run):
    r = cli("emit", "--run", run.root)
    assert r.exit_code == 0 and run.scenario_ids_with_tasks() == []
    assert "--format harbor does not carry 2 artifact scenario(s): scn-plan, scn-quiet" in r.stderr
```

- [ ] **Step 2: Run and see them fail** — `... pytest -q tests/unit/test_emit_aeh.py`.
- [ ] **Step 3: Implement** `emit_aeh.py`, the emit_harbor.py change and the CLI.
- [ ] **Step 4: Update the refusal tests** listed under Files to the new behavior (a note and exit 0, not exit 2),
and the two skills: rb-emit runs `rubrica emit --run DIR` when the run has tool scenarios and
`rubrica emit --run DIR --format aeh` when it has artifact scenarios. Its known exit-2 refusals become: an unusable
pack, a pack without `render_input.py`, and missing suite templates. Do the same in rb-orchestrate A3 and B11, and
fix the long line at B11.
- [ ] **Step 5: Run** `... pytest -q tests/unit/test_emit_aeh.py tests/unit/test_emit_packages.py
tests/unit/test_emit_contract.py tests/unit/test_drivable_artifacts.py tests/unit/test_verdict_rules.py
tests/unit/test_skills_emit.py tests/unit/test_skills_orchestrate.py tests/unit/test_docs_accuracy.py`;
Expected: PASS, and `test_emit_is_byte_stable_across_runs` unchanged.
- [ ] **Step 6: Docs.** cli.md `### rubrica emit` (:1719-1765): `--format`, the notes, the new exit-2 cases;
remove the refusal text (:1733-1742). artifacts.md: a new section on the aeh dataset layout, with the
`annotations.yaml` contract. glossary.md :257-275 (the quoted help text) and :319-320 (the old refusal).
- [ ] **Step 7: Commit** — `"emit: --format aeh writes the artifact tasks as an agent-eval-harness dataset"`.

---

### Task 7: Dataset checks, the run summary, and the console's emit step

**Files:**
- Create: `src/rubrica/schema/dataset-annotations-0.1.json`
- Modify: `src/rubrica/validate.py` (`STAGE_ARTIFACTS` :180, `_artifact_paths` ~571, `_owes_none` :710)
- Modify: `src/rubrica/refs.py` (new `check_dataset`, called by check-refs with the other checks)
- Modify: `src/rubrica/summary.py` (`_stage_evidence["emit"]` :305, the emit counts)
- Modify: `console/rubrica_console/pipeline.py` (`_suite_built` :285-289, emit step :905-913, gates :1033-1034)
- Test: `tests/unit/test_validate.py`, `tests/unit/test_refs_dataset.py` (new), `tests/unit/test_summary.py`,
  `console/tests/test_console_pipeline.py`

**Interfaces:**
- Consumes: Task 6's layout and `carried_by`.
- Produces: the artifact kind `dataset-annotations`, whose files are each case's `annotations.yaml`, parsed as
  JSON and checked against the new schema. `STAGE_ARTIFACTS["emit"] = ("suite-expected", "dataset-annotations")`.
  `_owes_none(run, "suite-expected")` is True when the run has dataset cases, and
  `_owes_none(run, "dataset-annotations")` is True when the run has Harbor packages.
- Produces: `refs.check_dataset(run: RunPaths) -> list[Finding]`. It returns nothing when `06-dataset/` is absent.
  Each finding names the file and the command to re-run (`rubrica emit --run DIR --format aeh`). It finds:
  - an unreadable `index.json`;
  - a listed file that is missing or has another hash;
  - a file that the index does not list;
  - `judge/parse_output.py` or `judge/target.json` whose hash differs from the manifest's `pack.files` ("was
    emitted with an older pack");
  - a case that is no longer an active artifact scenario with an accept verdict and a current, passing
    calibration;
  - a case whose annotations' `task` or `seed` differ from the instance's current files.
- Produces: `pipeline._emitted(run) -> bool`, which is True when `run.scenario_ids_with_tasks()` or
  `run.scenario_ids_with_cases()` is not empty. It replaces `_suite_built` in the emit step and the inferred gates.
- Produces: the run summary's emit line counts Harbor packages, aeh cases, and the active scenarios that no
  emitted output carries.

- [ ] **Step 1: Write the failing tests**: `validate --stage emit` is clean on a toy artifact run after
`emit --format aeh`, and reports "produced no" when neither output exists. There is one `check_dataset` test per
finding above; each changes one file and asserts the finding's file and its re-run hint. The console emit step
reads as done for an aeh-only run. The summary counts the cases.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the touched test files plus `tests/unit/test_docs_accuracy.py`; Expected: PASS.
- [ ] **Step 5: Docs.** artifacts.md: a `## dataset-annotations` section. The docs test needs every
`STAGE_ARTIFACTS` kind backticked there. cli.md `### rubrica check-refs`: the dataset checks.
- [ ] **Step 6: Commit** — `"check-refs: the aeh dataset is checked against the run it came from"`.

---

### Task 8: `rubrica aeh-profile`

**Files:**
- Create: `src/rubrica/profile.py`
- Modify: `src/rubrica/cli.py` (new subcommand in `SUBCOMMANDS`)
- Test: `tests/unit/test_profile.py` (new)

**Interfaces:**
- Consumes: Task 3 `yaml_scalar` and the dataset paths.
- Produces: `rubrica aeh-profile --run DIR --base EVAL_YAML --out FILE`, and
  `profile.write_profile(run: RunPaths, base: Path, out: Path) -> Path`. It writes this text, with each value
  written by `yaml_scalar`:

```yaml
# Written by rubrica aeh-profile. Score with the judge folder on PYTHONPATH: <judge dir>
extends: "<base, relative to out's folder>"
dataset:
  path: "<absolute 06-dataset/cases>"
  workspace:
    files:
      - "<each top-level entry of the cases other than input.yaml and annotations.yaml, sorted, once>"
judges: !replace
  - name: "rubrica"
    module: "rubrica_judge"
    function: "judge"
```

- Exit 2 for a base that is not a readable regular file, a run with no dataset cases ("emit --format aeh first"),
  and an `out` inside the run folder. The file is written atomically. stdout prints the `out` path and the line
  `score with PYTHONPATH=<judge dir>`.

- [ ] **Step 1: Write the failing tests.** A YAML loader with a `!replace` constructor reads the file to the
expected dict. `extends` joined to out's folder resolves to the base. Add one test per exit-2 case. The
`workspace.files` list for the toy dataset is `["brief.md", "notes"]`.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_profile.py tests/unit/test_docs_accuracy.py`; Expected: PASS.
- [ ] **Step 5: Docs.** cli.md `### rubrica aeh-profile` (the docs test needs the section). Explain where the
profile goes, the PYTHONPATH line, and that the profile replaces the target's own judges.
- [ ] **Step 6: Commit** — `"aeh-profile: the harness profile for a run's dataset"`.

---

### Task 9: `rubrica repack`, and calibrate's change notes

**Files:**
- Create: `src/rubrica/repack.py`
- Modify: `src/rubrica/intake.py` (let `_write_pack` write into a given folder; reuse `_pack_files`, `_read_pack`)
- Modify: `src/rubrica/calibrate_stage.py` (`calibrate_run` :56-122), `src/rubrica/cli.py`
- Test: `tests/unit/test_repack.py` (new), `tests/unit/test_cli_calibrate.py`

**Interfaces:**
- Produces: `rubrica repack --run DIR --pack NEWDIR --reason TEXT` and `repack.repack(run: RunPaths, new_pack:
  Path, reason: str) -> list[str]`, which returns the changed file names. It works in this order, following
  `manifest.set_limit` (manifest.py:221-381):
  1. Read and check the new pack as intake does. It must have a usable target and modules that import
     (`load_pack` on a temporary copy). Any refusal is exit 2, and `00-pack/` stays unchanged.
  2. A run without `00-pack/` is exit 2: "the run has no pack; repack replaces one".
  3. An identical pack prints `note: the new pack is identical; nothing changed` and exits 0, with no other change.
  4. Write the copy into a temporary folder in the run, swap it with `00-pack/`, and remove the old copy.
  5. Rewrite the manifest's `pack.files`.
  6. Append the decisions.md line `- {utc_stamp} repack: {names} changed -- {reason}`. If that fails, raise the
     same kind of UsageError that set_limit raises.
- stdout lists the changed names. stderr prints `note: the calibration verdicts may be out of date; run rubrica
  calibrate --run DIR`, and, when target.json changed, `note: target.json changed; run rubrica check-refs --run DIR
  and repair what it reports`.
- Produces: `calibrate_stage.calibrate_run(run, notes: list[str] | None = None)`. When `notes` is given, it
  appends one line `note: calibration of {sid} changed: {probe} {old} -> {new}` for each probe whose score differs
  by more than `TOLERANCE` from the verdict it replaces, and `note: calibration of {sid} now {passes|fails}` when
  `ok` changed. The CLI prints the notes on stderr.

- [ ] **Step 1: Write the failing tests**, on `build_toy_artifact_run(tmp_path, upto="calibrate")`:
  - repack with only the context file edited: `00-pack/` equals the new pack, the manifest hashes match, there is
    one decisions.md line, and check-refs is clean (calibration still current);
  - repack with `parse_output.py` edited: check-refs reports the calibration as out of date, and calibrate then
    prints change notes when a score moved;
  - a new pack with no target.json is exit 2, and `00-pack/` and the manifest are byte-identical to before;
  - an identical pack is exit 0 with the note, and decisions.md is unchanged;
  - a run with no pack is exit 2.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_repack.py tests/unit/test_cli_calibrate.py
tests/unit/test_intake_pack.py tests/unit/test_docs_accuracy.py`; Expected: PASS.
- [ ] **Step 5: Docs.** cli.md: a `### rubrica repack` section, and calibrate's notes. artifacts.md, "The
manifest's pack field": repack rewrites it, and decisions.md records it.
- [ ] **Step 6: Commit** — `"repack: replace a run's pack after intake"`.

---

### Task 10: The replay in smoke, and the console's smoke step

**Files:**
- Create: `src/rubrica/replay.py`, `src/rubrica/schema/replay-0.1.json`
- Modify: `src/rubrica/calibrate.py` (`calibrate()` :111-113, `_Gate.probe` :194-259)
- Modify: `src/rubrica/cli.py` (smoke :422-424, dispatch :1381-1397), `src/rubrica/validate.py`
  (`STAGE_ARTIFACTS["smoke"]` :181), `src/rubrica/refs.py` (new `check_replay`)
- Modify: `console/rubrica_console/jobs.py` (:1115-1116, :1670-1673)
- Test: `tests/unit/test_replay.py` (new), `tests/unit/test_smoke_run.py`, `console/tests/test_console_jobs.py`

**Interfaces:**
- Produces: `calibrate.calibrate(pack, task, seed, references, outcome_class, *, graphs: dict[str, dict] | None =
  None)`. When `graphs` is given, it is filled with probe name → the parsed graph that was scored, for every
  scored probe. The verdict is unchanged.
- Produces: `replay.replay_run(run: RunPaths) -> tuple[dict | None, list[Finding]]`. For each id in
  `run.scenario_ids_with_cases()`:
  1. Re-run `calibrate` with the run's 00-pack (guarded), the instance files and `graphs={}`.
  2. For each probe built in the stored verdict, the files are `pack.render(graph, seed)`, or `{}` for `empty`.
     `rescored` is `score_graph(pack.parse(files, seed), target, task)["score"]`.
  3. One subprocess per case runs `[sys.executable, "-I", <judge dir>/"rubrica_judge.py", "--replay", REQ, "--out",
     RES]`, with `env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}`, cwd a temporary folder, and
     `timeout=emit_harbor.VERIFIER_TIMEOUT_SEC`. The `outputs` of each item are `{"files": files, "annotations": <the
     case's annotations.yaml>}`.
  4. Findings on `run.dataset_case(sid)`, with pointer = the probe name:
     - `the shipped judge scores {probe} {judged}, Rubrica's scorer {rescored}`;
     - `the shipped judge raised for {probe}: {error}`;
     - `the pack's round trip is not stable for {probe}: calibrate scored {calibrated}, one more render and parse
       scores {rescored}`;
     - one finding for the whole case when the subprocess times out, exits non-zero, or writes no readable result.
  Comparisons use `calibrate.TOLERANCE`. The report it writes to `run.replay_report` is `{"schema_version": "0.1",
  "run_id", "dataset_index_sha256", "cases": [{"scenario_id", "probes": [{"name", "calibrated", "rescored",
  "judged", "ok"}]}], "ok"}`.
- Produces: smoke's `--agents` becomes optional.
  - When `06-suite/` has packages, a missing `--agents` is `UsageError("06-suite holds packages, and running them
    needs --agents")`.
  - When `06-dataset/` has cases, the replay runs.
  - With neither, smoke gives today's "no emitted packages to run" finding.
  - With `--agents` and no packages, stderr prints `note: --agents is unused: 06-suite has no packages`.
  - A tool-only run behaves exactly as today.
- Produces: `STAGE_ARTIFACTS["smoke"] = ("report", "replay")`, with the same rule as emit: a run with one of the
  two owes none of the other.
- Produces: `refs.check_replay(run)`, when `07-replay.json` exists. It reports:
  - a dataset case missing from the report: "the replay for {sid} was never run";
  - a probe whose `ok` does not match its three numbers;
  - a top `ok` that does not match its probes;
  - a `dataset_index_sha256` that differs from the current `index.json`: "the replay predates the current
    06-dataset; run rubrica smoke again".
- Produces in the console: smoke needs a roster only when `06-suite/` has packages, and its command omits
  `--agents` when there is no roster.

- [ ] **Step 1: Write the failing tests**, on a toy artifact run after `emit --format aeh`:
  - `smoke --run DIR` with no `--agents` exits 0 and writes `07-replay.json` with `ok` true. Every built probe of
    the stored verdicts is present, and its three numbers are equal.
  - `06-dataset/judge/verify_artifacts.py` edited to halve the score: exit 1, with a finding per probe that names
    the case and the probe.
  - The judge replaced by one that sleeps, with the timeout set small through monkeypatch: one finding for the
    case, and no traceback.
  - The judge replaced by one that calls `sys.exit(3)`: one finding for the case.
  - A tool-only run's smoke tests pass unchanged.
  - `validate --stage smoke` is clean on the dataset-only run.
  - One `check_replay` test per finding.
  - In the console, smoke on a dataset-only run is not refused.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `... pytest -q tests/unit/test_replay.py tests/unit/test_smoke_run.py
tests/unit/test_smoke_subprocess.py tests/unit/test_calibrate.py console/tests/test_console_jobs.py
tests/unit/test_docs_accuracy.py`; Expected: PASS.
- [ ] **Step 5: Docs.**
  - cli.md `### rubrica smoke` (:1767-1831): the replay, `--agents` now optional, the findings.
  - artifacts.md: a `## replay` section (the docs test needs the kind).
  - limitations.md, a new entry on what the replay cannot catch: it checks the shipped judge against Rubrica's
    scorer on files Rubrica rendered, so a parser that misreads output the renderer never produces passes it.
- [ ] **Step 6: Commit** — `"smoke: replay each calibrated probe through the shipped judge"`.

---

### Task 11: The remaining docs and the diagram

**Files:**
- Modify: `docs/design/limitations.md`:
  - "binding is tool-shaped" (:1815);
  - "The emitter writes tool tests only" (:1902-1915);
  - the exit-2 known-refusal entry (:1916-1928);
  - a new entry: each output format carries one binding kind, so tool tasks are not in the aeh format, and
    artifact tasks are not in Harbor.
- Modify: `docs/concepts/pipeline.md` (the emit and smoke rows, :53-54), `docs/concepts/glossary.md` (an `aeh` entry; check
  the Harbor entry), `docs/design/rationale.md` ("What is not yet known", :333-354, only where it is now wrong).
- Modify: `scripts/render-pipeline-diagram.py` (:356-368, the emit label names both outputs), and commit the fresh
  render (the docs test compares them).
- Test: `tests/unit/test_docs_accuracy.py`

- [ ] **Step 1:** Make the edits. No stage labels, no counts, no citation of `docs/superpowers`.
- [ ] **Step 2: Run** `... pytest -q tests/unit/test_docs_accuracy.py tests/unit/test_precommit_config.py`;
Expected: PASS.
- [ ] **Step 3: Run the whole suite once:** `BROWSER=true PYTHONPATH=$PWD/src:$PWD/console .venv/bin/python -m
pytest -q`; Expected: PASS (state the count in the report, not in any doc).
- [ ] **Step 4: Commit** — `"docs: the aeh dataset in the limitations, the pipeline and the diagram"`.

---

### Task 12: Acceptance outside the repository (the controller runs it, on CCC)

This task changes nothing in the repository. The controller runs it after the final review, and reports to Boaz.
Every CCC rule in force applies:
- only light commands run on the login node, and everything else goes through `bsub -n 1` with the secret-strip
  prefix and the log paths;
- the protected folders are never written;
- nothing is written into the CCC home folder;
- the sealed and test-split data stays unread.

Before the first submission, ask Boaz with the exact commands.

1. **A new epic-creator pack**, in a new folder next to the S3 work, copied from the S3 run's `00-pack/`. The
   earlier copies stay unchanged.
   - `render_input.py` returns:
     - `fields`: `strat_id`, `strategy_title`, `strategy_markdown`;
     - `files`: `artifacts/strat-tasks/<strat_id>.md`, with the front matter keys and body epicbench's
       `build.py` writes, and `.context/rhai-components.txt`, from the seed's component collection.
   - `context/.context/architecture-context/architecture/rhoai-3.0/`: the architecture notes from epicbench's
     `library/`.
   - **The parser review:** check the dropped false, zero and empty fields against real outputs, and fix the
     parser only where a dropped value changes a score. If the parser changes, run A1 again.
2. **A copy of the S3 run**, then `rubrica repack` with the new pack, then `rubrica calibrate`. Every verdict must
   pass, and each change note must be explained.
3. `rubrica emit --format aeh` writes 24 cases and notes the 14 tool scenarios. `rubrica emit --format harbor`
   writes 14 packages, byte-identical to an emit of those scenarios alone, and notes the 24 artifact ones. A second
   emit of each format gives the same bytes. check-refs is clean.
4. `rubrica smoke --run DIR`: the replay passes on every case.
5. `rubrica aeh-profile` against epic-creator's `eval/epic-decompose.yaml`. This is the first step of s4-pr2,
   noted here: one harness run of one case, to check that the harness's `rubrica` judge score equals Rubrica's
   own score of the same outputs.

## Self-review notes

- Spec coverage. The spec's PR 1 list maps to these tasks:
  - emit `--format`: Task 6;
  - the dataset layout: Tasks 3 and 6;
  - the judge and its glue: Task 4;
  - `render_input` and `context/`: Tasks 1 and 2;
  - the pack change of section 6: Task 9;
  - the replay: Task 10;
  - the docs: in each task, and Task 11.
  - Acceptance items 1 to 3 are Task 12.
  - The carry-over point for this PR, the long rb-orchestrate line, is in Task 6.
- Out of this plan, in s4-pr2: importing real runs, per-trial reports, the failure list, gate 4, the rulings,
  `task_defect` and `pack_defect`, the rest of the console, the gate-4 diagram, and the open carry-over points in
  the gate briefs and the console.
