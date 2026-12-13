# Artifact binding, stage S3: a valid artifact run, and the stages that make one

Date: 2026-12-13. Author: Boaz Carmeli. Status: for approval.

Parent design: `docs/superpowers/specs/2026-12-03-artifact-binding-design.md` (here: "the parent design"). S1 (the
artifact verifier) is merged as #70. S2 (`rubrica calibrate`, the mechanical gate) is open as #87; S3 builds on its
pack loader, so the S3 branch starts from S2's branch.

## Intent

Milestone 1 is that Rubrica's own pipeline produces epicbench-like tasks for epic-creator. S1 and S2 built the
parts that score and admit an artifact task. S3 makes the pipeline produce such tasks: the world model learns
artifact bindings, check-refs learns to check artifact scenarios and instances, the LLM stages learn to write them,
and `calibrate` becomes a pipeline stage before gate 3.

S3 ends at gate 3. Smoke, gate 4 and the agent-eval-harness emitter are S4, and so is acceptance test A3 (real
epic-creator tasks compared with epicbench by rule family).

## Goals

- A world model can declare an artifact-bound capability, and every code stage handles it correctly: drivable
  counts, coverage, the gate briefs, and emit.
- check-refs accepts a valid artifact run and refuses an invalid one with a finding that names the right file:
  a seed that does not fit the pack's input types, a literal that is not grounded, a binding that names an artifact
  type the pack does not have, an artifact instance with a missing or malformed file.
- The five LLM stages (reconcile, propose, score, instantiate, challenge) write artifact capabilities, scenarios and
  instances when the target has a target pack.
- `calibrate` runs as a stage between challenge and gate 3, and gate 3's brief shows its verdicts.
- Every tool-bound world model, scenario, suite and fixture gives the same results as before.

## Non-goals

- Smoke for artifact tasks, the failure digest, gate 4, the agent-eval-harness emitter: S4.
- `--scope agent|system` (issue #37): it chooses which binding kinds a suite emits, so it belongs with the emitter in
  S4. S3 adds only the `system` binding kind it will choose from.
- A pipeline stage in which a model writes the pack. The parser decides every score, so a wrong one scores every
  task wrongly with no error; inside a run, the same model would write the references, the renderer and the parser,
  so their errors would agree and pass the round trip and `calibrate`; and a model could invent an allowed value
  that the grounding rule would then accept.
- The pack builder (planned as **S5**, below).
- Changes to the Harbor output.

## Anti-goals

- A tool-bound run whose numbers change. The drivable count on tool targets must stay the same.
- Any fact grounded in an agent's output. Every literal in an artifact assertion is grounded in the seed or in the
  output type's schema.
- A model call in a code stage.
- A re-record of the two `reconcile-*` recordings made in passing (see "Recorded fixtures" below).

## Constraints

The parent design's "What must not break" holds in full. In addition:

- The exit-code contract for every changed subcommand: 0 clean; 1 findings, one per line on stdout, naming the right
  artifact, and a 1 never has empty stdout; 2 usage error or unreadable input. The unreadable-input paths are
  tested, as `CLAUDE.md` requires for `cli.py`, `validate.py`, `refs.py` and `paths.py`.
- `test_docs_accuracy.py` fails until the documents match the code, so each PR updates its documents.
- Commits are signed and signed off (`git commit -S -s`), with an `Assisted-By` trailer.
- `src/rubrica/suite/verify_artifacts.py` stays standard-library only, and S3 changes it only if a check needs a
  public helper there.

## Approaches

Three ways to build S3 were considered (2026-12-13):

| | Approach | Trade-off |
|---|---|---|
| A | A thin path through every stage for one artifact capability first, then widen. | Real runs early, but each PR touches every layer with shallow tests, and a data-model error found late is fixed in many files at once. |
| B | Layers, with a running example from the first day (chosen). | Each contract is tested in both directions before code builds on it. Real data checks the data model before any prompt changes, at no model cost. Nothing runs end to end until PR 2. |
| C | Layers on the toy target only; epic-creator waits for S4. | Smallest PRs, but S2 showed that only real examples find some defects (the eb-003 `mute` limit, the cycle on four A2 tasks). |

Boaz chose B on 2026-12-13, with two PRs, split by what each one proves.

## Corrections to the parent design

A survey of the code (main at 78c6cf1 plus S2) found these. The PRs below follow the corrected version.

1. **Drivable has eight consumers, not four.** Besides `reconcile.seal`, `refs.check_world_model`,
   `rounds.capability_matrix` and `rounds.closable_holes`, the rule is used by `refs.check_coverage`,
   `rounds.seal_score`, the brief and summary drivability classes (`brief._cell_counts`, `drivability_counts`,
   `_excluded_lines`, and the "agent tool" wording), and `emit`. `limitations.md` already lists the full set. All of
   them change in one commit.
2. **emit would crash.** `emit.call_spec` reads `binding["tool"]` with no guard. Once an artifact binding counts as
   drivable, emit must refuse an artifact-bound test with a finding until S4's emitter exists.
3. **Artifact instances fail `validate` today,** because `_artifact_paths` requires an `expected.json` for every
   instance. An artifact instance has `task.json` and two reference graphs instead.
4. **`emit` is not a code-only stage.** It has a thin `rb-emit` skill. The pattern for a code stage is `score-seal`
   or `synthesise-interfaces` (`skills.CODE_ONLY_STAGES`, `summary._CODE_STAGES`).
5. **The challenge verdict** needs `minimum_rules_found` next to `minimum_tool_calls_found`, and its readers in
   `summary`, `summary_html`, `review` and `emit` change with it.
6. **`exempt`** must also get a label in `target_brief._OUTCOME_LABELS`, and `rb-reconcile-outcomes` must name it
   (a test requires the skill to name every outcome class).
7. **Where the pack is named.** `reconcile` copies `manifest.target` into the world model's closed `target` object,
   so the pack field goes at the manifest's top level.
8. **The console** shows the stages too (`console/rubrica_console/pipeline.py`, `jobs.py`, and their tests).
9. **The fixture name.** S2 already added `tests/fixtures/toy-artifact-pack/`. S3 adds the rest of the toy artifact
   target next to it.
10. **The parent design's "re-recorded fixtures"** conflicts with a standing ruling in `limitations.md` (below).

## PR 1: a valid artifact run

Everything deterministic that defines and checks an artifact run. No skill changes their behavior in PR 1.

**World model.**
- `binding` gets a `kind`: `tool` (also when `kind` is absent, so every existing world model stays valid),
  `artifact` (`{"kind": "artifact", "artifact_types": ["epic-task"]}`), and `system` (an HTTP endpoint or an
  internal function the agent cannot call, recorded and never drivable; issue #37).
- `outcome_classes` gains `exempt`, for artifact capabilities only. `empty`, `not_found` and `error` stay tool only.
- Hop depth keeps its 1-to-5 range. For an artifact scenario it counts rules. The challenge verdict schema accepts
  `minimum_rules_found` with the same "understated" and "overstated" flags; check-refs requires the field that fits
  the scenario's binding kind.
- A goal gets an optional `hop_unit`, `tool_calls` (the default) or `rules`. `rounds.goal_matrix` counts only the
  scenarios in the goal's unit, and check-refs refuses a scenario whose unit differs from its goal's. So goal
  coverage never mixes the two units.
- A scenario is `exempt` only when every cell it names is `exempt`. Mixing `exempt` with other classes is a
  check-refs finding.
- The world model does not copy artifact types. A binding names them, and the target pack is their one source.

**Target pack.**
- A person writes the pack before the run, from the target's own code, and may use a model to draft it; gate 1
  reviews it. Intake takes it as an input (`--pack DIR`), next to `--input`. A run without a pack works exactly as
  today.
- The manifest gets a top-level field that names the pack directory. Intake copies the pack into the run, so a run
  holds the exact pack it was built and calibrated with.
- `target.json`'s artifact types get a `role`, `output` or `input`. An input type declares the record types it is
  made of, with their fields (for epic-creator: `hlrs: {id, priority, text}`). Output types keep S1's shape.
- `render_input.py` (`render_input(seed) -> files`) joins the pack, and `pack.py` loads and checks it.

**Drivable.** `refs.binding_is_drivable` becomes: a tool binding is drivable as today (an exact match in
`services` when the world model has one); an artifact binding is drivable when every type it names is an `output`
type in the pack; a system binding never is. The eight consumers change together, and the briefs count artifact
and system bindings in their own classes. emit refuses an artifact-bound test with a finding.

**check-refs, for an artifact scenario.**
- Seed conformance: every seed collection is a record type of one of the pack's input types, with its fields.
  Tool scenarios keep today's check.
- Grounding: every literal in the task's assertions is `{"value", "seed"}` with a pointer that resolves in the
  scenario's seed to the same value, or `{"value", "schema"}` with a value the output type allows for that field.
  A bare literal, or a pointer to a different value, is a finding. A literal is every scalar value (string, number,
  boolean or null) in a selector's `where`, `not_where`, `has` and `lacks`, and in `any_of`. Counts (`min`, `max`,
  `at_least`) and weights are parameters, not literals. "Allowed for that field" means the type's `enums`, or a new
  grounding-only key, `values` (field to allowed values), for fields whose domain the target's schema code fixes
  but whose values do not cost validity: epic-creator's `implementation_type`, its derived booleans `is_branch` and
  `general`, and the summary's `triage`. `values` does not change validity, so A1's scores stay the same. Its
  values come from the target's own schema code, never from claims, and gate 1 reviews them.
- The task's `vocabulary` values must each occur in the scenario's seed.
- A binding that names an artifact type the pack does not have, or an input type, is a finding.
- The instance holds `task.json`, `reference_a.json` and `reference_b.json`, and no `expected.json`. Each is a
  registered artifact kind and is validated: `task.json` through S1's task rules, the references as record graphs.
- The new checks join `_check_reachability`'s dispatch by kind. Issue #78 (LLM-judge assertions) changes the same
  dispatch, so whichever lands second resolves the merge.

**The toy artifact target.** A second fixture target with one artifact-bound capability, its world model, scenarios,
seeds and instances, built by its own builder in the style of `tests/toy.py`. The golden toy fixture does not change.

**Acceptance: the epic-creator example (outside the repository, like A1 and A2).**
- Start from the existing epic-creator run on CCC (`rubrica_epic/runs/run-20261130-192735/`, tool-bound, 33
  capabilities). Add the epic-creator pack's artifact types and artifact-bound capabilities for the rules epicbench
  tests (Rule 19 and the others), written by hand.
- Build artifact scenarios and instances from the 30 translated epicbench tasks: the A2 task directories, plus a
  grounding pass that turns each bare literal of A1's translation into a seed or schema literal.
- It passes when: check-refs exits 0 on the example; a literal that cannot be grounded is listed, explained and
  fixed in the translation, never in the check; and check-refs exits 1, naming the right file, on planted defects
  (an ungrounded literal, a seed collection that is no input type, an unknown artifact type, a missing reference).
- No model calls.

## PR 2: the stages that make one

**The five LLM stages.** Their prompts change for a target with a pack:
- reconcile writes artifact bindings that name the pack's output types, the `exempt` outcome class, and
  `hop_unit: rules` for a goal that artifact capabilities serve (so `rb-reconcile-goals` changes too);
- propose and score count hop depth as rules for artifact scenarios;
- instantiate writes the seed as records of the input types, the assertions with grounded literals, and two
  reference plans that differ in structure;
- challenge asks the parent design's four new questions and writes `minimum_rules_found`.

**The `calibrate` stage.** A code stage between challenge and gate 3, on the `score-seal` pattern. It runs
`calibrate` on every artifact instance with the run's pack and writes one verdict per instance. Each verdict records
the hashes of the files it read, and check-refs requires a current, passing verdict for every artifact instance.
Gate 3's brief shows the verdicts. rb-orchestrate runs the stage. `pipeline.md`, the two diagrams and the console
show it.

A failing instance goes through the parent design's repair loop (section 7): rb-instantiate is dispatched once
more, then challenge and `calibrate` run again. If it fails again, the scenario is rejected with a new
`rejected_reason`, `failed_calibration`, and its cell becomes a hole, as a challenge rejection does today. An
instance gets one re-dispatch in total, shared with challenge's re-seed, so the cost stays bounded. `calibrate`
runs only on scenarios that are not rejected, and check-refs requires a verdict only for those. The outcome class
passed to `calibrate` is `exempt` when the scenario is exempt, `underspecified` when any of its cells is, and
`success` otherwise.

**Acceptance.**
- Fixture tests: the toy artifact target runs through the `calibrate` stage.
- One real run on epic-creator through gate 3, with the changed skills. The tasks it writes pass check-refs and
  `calibrate`, and a person reads them. Each changed skill's `exercise.md` records the run. This is not A3: there is
  no smoke and no comparison with epicbench by rule family.

## Recorded fixtures

The parent design's S3 row says "re-recorded fixtures". `limitations.md` holds the two `reconcile-*` recordings
back on purpose: re-recording spends the last check of a denominator that a prompt wrote, and must be a deliberate
trade. That ruling says the re-record is owed when a `reconcile-*` skill is next dispatched for real against either of
those two fixtures. PR 2 dispatches the changed skills against epic-creator, not against them, so S3 does not
re-record them, and the parent design's "re-recorded fixtures" is dropped.

## Later: S5, the pack builder

After S4, when milestone 1 is complete and the pack format is final (S4's emitter ships the parser and the verifier
as the judge), a new stage S5 adds a pack builder. Boaz proposed it on 2026-12-13.

- An auxiliary skill, outside the pipeline and its set of skills. It helps a person build a pack from the target's
  code and docs. It carries the pack contract (the `render` rules, record order, `single_valued_edges`, roles,
  input types, and `values` taken only from the target's schema code).
- A code command that checks a pack against real outputs of the target (for example `rubrica check-pack --pack DIR
  --samples DIR`): known-good samples parse with validity 1.0, every value seen in them is allowed, and the round
  trips hold. This is what A1 did by hand for epic-creator.
- A source (file and line in the target's schema code) for every allowed value, so a reviewer can check it.
- A person reviews and approves the pack before intake. Intake records the pack's hash, and the gate-1 brief shows
  the pack's types and values.
- A natural first user is a second target that writes files, such as the RFP creator (issue #54). If that work is
  needed sooner, S5 can move before S4.

## Decided earlier

- The parent design's decisions, and Boaz's answers to issue #55's questions (2026-12-10): Q1 `exempt` is a new
  outcome class; Q2 hop depth counts rules, with `minimum_rules_found`; Q3 artifact seeds are checked against the
  pack's input types; Q4 the pack is a directory the manifest names; Q5 a pack's parser may use a YAML library;
  Q6 `calibrate` is its own stage before gate 3.
- Issue #37: the `system` binding kind, as Boaz wrote on #70 (2026-12-09).
- Approach B and the two-PR split (2026-12-13).

## Calls made in this design (Claude's proposals, not yet confirmed)

1. `--scope agent|system` waits for S4; S3 adds only the `system` kind.
2. The world model names artifact types and does not copy them; the pack is their one source.
3. The pack field is at the manifest's top level, and intake copies the pack into the run.
4. A calibration verdict records the hashes of the files it read, so check-refs can refuse a stale one (the S2
   follow-up).
5. emit refuses an artifact-bound test with a finding until S4.
6. The rest of the toy artifact target goes next to S2's `tests/fixtures/toy-artifact-pack/`.
7. Literals, `values`, and vocabulary grounding, as PR 1 describes them.
8. The goal `hop_unit`, and the rule that a scenario is `exempt` only when every cell is.
9. One re-dispatch per instance in total, shared by challenge and `calibrate`; the reject reason
   `failed_calibration`; the outcome class rule for `calibrate`.
10. If PR 1's epic-creator example finds a literal that only the target's documentation supports (not its schema
    code and not the seed), that is reported and brought to Boaz, not grounded by a new rule.

## Answered by Boaz (2026-12-13)

1. **PR 2's real epic-creator run** is a copy of the existing run (`run-20261130-192735`) with the pack added,
   run again from reconcile. Every changed skill gets a real run, and intake and the claims are reused.
2. **PyYAML for packs** becomes an optional extra for packs in `pyproject.toml`. When a pack's import fails,
   `calibrate` gives a finding that names the extra. The runtime dependencies stay as they are. The PR points this
   out to George, since the `dev`-only placement was deliberate.

## Left to the builder

Exact schema shapes, file and directory names (including the calibration verdicts' directory number), test names,
and the order of commits inside each PR, within the rules above.
