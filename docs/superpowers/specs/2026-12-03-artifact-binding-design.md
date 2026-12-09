# Artifact binding: tests over the files an agent writes

**Status:** draft for discussion. Not yet discussed with Rubrica's maintainers.
**Author:** Boaz Carmeli, with Claude. **Date:** 2026-12-03.
**Based on:** the Rubrica run on epic-creator (`run-20261130-192735`, accepted at gates 0 and 1), and epicbench
v1, a benchmark of 30 tasks for epic-creator that we wrote by hand because Rubrica could not produce them.

## Summary

Today Rubrica can only make a test for a capability that a tool call shows. Many agents do their main work by
writing files: plans, reports, configuration, code. For these agents, the result we want to test is in the files,
not in the tool calls.

This design adds a second kind of binding, the **artifact binding**. A test of an artifact capability works like
this:

1. The agent gets an input document. Code makes the document from the task's seed.
2. The agent writes its output files.
3. A small parser, one per target, reads the files into records.
4. A generic verifier checks a list of assertions about those records and gives a score.

The design keeps Rubrica's rules: every expected value comes from the seed; code stages are deterministic; people
decide at the gates. It also adds one thing Rubrica does not have now: a **mechanical gate**. Before a task is
admitted, code scores two correct reference outputs (they must score 1.0) and several wrong outputs (they must
score low).

The first goal (milestone 1): Rubrica produces tasks like epicbench's, for epic-creator, as an
agent-eval-harness dataset. The tool-call path does not change.

## Why this is needed

### What Rubrica cannot do now

- **A binding is a tool call, and only that.** The world-model schema requires `tool` and `fixed_args`
  (`src/rubrica/schema/world-model-0.1.json:73`). A capability is "drivable" only if it has `binding.tool`
  (`refs.drivable_cells`, `refs.py:270`).
- **The verifier reads only the agent's transcript.** `suite/verify.py` reads the agent logs
  (`_read_logs`, `verify.py:651`; the `--agent-logs` default is `/logs/agent`). It never opens a file the agent
  wrote.
- **The assertion kinds are about tool calls and the final answer:** `tool_called`, `tool_not_called`,
  `answer_contains`, `answer_excludes` and `value_equals` (`schema/expected-0.1.json`).
- **Rubrica already lists this as a gap.** `docs/design/limitations.md:1779-1786` says the fix is "a second
  binding kind", that it reaches "the world-model schema, `emit`, and the emitted verifier contract", and that
  "it wants its own design". This document is that design, for files rather than conversation turns.

### What happened on epic-creator

epic-creator turns a product strategy into a set of epics: a dependency graph (DAG) of work items, written as
Markdown files with YAML frontmatter. Its specification (the decompose prompt) has 25 numbered rules. Example,
Rule 19: "Safety-critical strategy (guardrails, sandboxing, RBAC) → generate fail-mode Investigation + security
Investigation, both blocking main Implementation". In words: such a strategy gets two Investigation epics, and the
main Implementation epic depends on both.

Rubrica ran through gate 1 on this target. It found 33 capabilities and 23 contradictions in the specification
(some of them led to four pull requests and one issue in the epic-creator repo). But 32 of the 33 capabilities
were bound to Claude Code's own tools: `Bash` with a fixed command, `Task` with a prompt file, `Write` to a
directory. A test built on these bindings can check that the agent wrote a file in `artifacts/epic-tasks/`.
It cannot check that the file is an Investigation, or that the main epic depends on it. In other words, it
tests the process, not the product.

So we stopped Rubrica at gate 1 and wrote epicbench by hand. It worked:

- The tasks found real failures. Rule 19 failed in 8 of 22 runs of the original skill.
- An optimizer (cap-evolve) improved the skill on these tasks. On the sealed test tasks, the optimized skill
  scored 1.000 (the original: 0.979, from the runs made while checking the tasks).
- The gain carried over to epic-creator's own evaluation, which the optimizer never saw: 0.785 to 0.902
  (25 cases, 3 trials each, paired).

The hand process is the model for this design. Each of its steps has a place in Rubrica, and this document says
what each step needs.

### How this fits Rubrica's question

Rubrica tests one question: if each LLM stage passes its decisions to the next stage only through files, are the
decisions still good at the end? This design keeps the judgment where it is now, in the LLM stages (reconcile,
propose, score, instantiate, challenge), and makes it more observable, not less:

- every new part that decides a score is code (renderer, parser, verifier, the mechanical gate);
- the challenge stage writes down its answers before any agent runs, and the mechanical gate and the real runs
  then show where those answers were wrong;
- a person rules on every failure of a real run.

### Why it matters beyond epic-creator

agent-eval-harness datasets are today written by hand, or by its `/eval-dataset` generator. Rubrica can produce
datasets with properties those methods do not have: every expected value is grounded in the task's seed, every
step is recorded, and people rule at fixed gates. With an artifact binding, Rubrica can produce datasets for
agents whose output is files, and agent-eval-harness can use them.

## Words used in this document

| Word | Meaning here |
|---|---|
| **Target** | The agent system Rubrica builds tests for (here: epic-creator). |
| **Artifact** | A file the agent writes as its output, or reads as its input. |
| **Artifact type** | One kind of artifact: its role (input or output), where it is, its schema, and how to read it into records. Examples: "epic file", "decomposition summary", "strategy file". |
| **Record** | One parsed artifact, as JSON: its fields, plus fields the parser derives. One epic file is one record. |
| **Record graph** | All records of one run, plus the edges between them (for example, "E003 depends on E001"). |
| **Seed** | The task's input data, as records. Rubrica's rule stays: every expected value must point into the seed. |
| **Renderer** | Target code that turns a seed into the input documents the agent reads, and a reference plan into reference output files. |
| **Parser** | Target code that turns the agent's output files into a record graph. |
| **Target pack** | The target's renderer, parser and artifact types, kept together in one directory. |
| **Assertion** | One checkable statement about the record graph, for example "every Implementation that traces HLR-1 depends on at least 2 Investigations". epicbench calls these "facts". |
| **Required / forbidden** | A required assertion must hold. A forbidden assertion must not hold (it describes a known wrong answer). |
| **Selector** | The part of an assertion that picks a set of records, for example "Implementations in component KServe". |
| **Reference output** | A correct output, written from the seed by code. Each task has two that are different in structure. |
| **Probe** | A wrong output made on purpose (empty, skeleton, echo, planted errors), used to test that a task can fail. |
| **Mechanical gate** | Code that scores the reference outputs and the probes, and admits a task only if the scores pass fixed thresholds. |

## Decisions already made

Boaz made these on 2026-12-03, before the design was written.

| Question | Decision | Why |
|---|---|---|
| What is milestone 1? | Rubrica regenerates epicbench-like tasks for epic-creator. | We have a known good result to compare with: 30 tasks, their scores, and the defects we found in them. |
| What output format? | agent-eval-harness case directories, with a judge. | That is where these datasets will be used. Harbor output stays as it is for tool targets. |
| How is a seed written? | As records, with a per-target renderer that writes the input documents. | Assertions can point into structured data, so the reachability rule stays checkable by code. The agent still sees a normal document. |
| Where does knowledge of the output format live? | Approach A (next section): generic assertions over a record graph, and a parser per target. | See below. |

## Alternatives we considered

The central question: where does knowledge of a target's output format live? This decides what the verifier is.

### A. Generic assertions over a record graph, plus a parser per target (chosen)

- A small parser per target turns the output files into records. For epic-creator, each epic file becomes a
  record with its frontmatter fields, plus derived fields such as the HLRs it traces. Reference fields such as
  `dependencies` and `gated_by` become edges.
- Rubrica gets a small, closed set of generic assertion kinds over the graph: a count of records is in a range;
  a field has a value for every selected record; a relation holds between two sets of records (some or all;
  direct or transitive).
- A selector picks the records: by field value, "traces X", "does not trace Y", "is a prerequisite of Z".
- All 21 of epicbench's fact kinds fit this set (see the appendix).

**Why we chose it:**
- The verifier stays generic and deterministic.
- The probes for the mechanical gate ("make this one assertion false") can be made in code, one method per
  assertion kind.
- It matches Rubrica's style: a closed vocabulary, a hand-written verifier, and judgment only in the LLM stages.
- It can be tested offline before any generation (acceptance test A1 below).

**Its cost:** one parser per target, and a vocabulary that may need a new kind for a new target. A new kind
is a reviewed change to Rubrica, not a target's private code.

### B. A verifier plugin per target (not chosen)

Each target ships its own fact vocabulary and its own verifier, as epicbench's `verify_epic.py` is now.

- **For:** the most expressive option, and it reuses our verifier almost unchanged.
- **Against:** Rubrica's LLM stages would have to learn a new vocabulary for each target. The gate's probes
  cannot be generic. And it goes against Rubrica's closed, hand-written verifier.

### C. An LLM judge per assertion (not chosen)

Assertions are properties written in natural language, and a model checks each one against the outputs.

- **For:** no parser is needed, and it works for free prose.
- **Against:** it gives up determinism and the mechanical gate, and it brings back a model grading a model
  (in our runs, GLM graded GLM). epicbench showed that these are the things that matter most. C stays possible
  later as a fallback for targets whose output has no schema (see "Out of scope").

## The design

### 1. The artifact binding and the world model

Today every capability in the world model has a binding of one kind: a tool name and fixed arguments. We add a
second kind, the **artifact binding**. It says that this capability shows up in the files the agent writes, not
in its tool calls. For epic-creator, a capability is a rule such as Rule 19.

```json
"binding": {"kind": "artifact", "artifact_types": ["epic-task"]}
```

A binding without `kind` is a tool binding, so every existing world model stays valid.

The world model also gets a new list, **artifact types**. Each artifact type describes one kind of file:

- **Its role:** `output` (the agent writes it) or `input` (the agent reads it; section 2).
- **Where it is:** a path pattern, for example `artifacts/epic-tasks/{ID}-E*.md`.
- **Its schema:** taken from the target's own schema. epic-creator already has one
  (`frontmatter.py schema epic-task`).
- **How records are identified:** which field is the record's ID.
- **Its references:** which fields point to other records (`dependencies`, `gated_by`). These become the graph's
  edges.
- **Derived fields:** values the parser computes, for example the HLRs listed in the "HLR Traceability" section.

For epic-creator, the intake run already found the matching entities ("Epic file", "Decomposition summary",
"Decomposition review", "Strategy file"). The artifact types themselves are declared in the target pack
(section 9), and gate 1 reviews them. A check-refs rule makes sure that every artifact type a binding names
exists in the pack.

**A note on value domains.** An artifact type's schema can list allowed values (for example, `type` is
`Implementation` or `Investigation`). Rubrica's world model has no place for allowed values today
(`limitations.md`, "The world model has no representation for a field's value domain"). This design adds them
**for artifact types only**, and only from the target's own schema code, never from claims. Entity fields do not
change, and that limitation stays as it is for them.

Three existing rules change:

1. **Drivable** today means "has a tool binding". It becomes "has a binding of a kind Rubrica can test", so tool
   or artifact. The four places that use this rule (`reconcile.seal`, `refs.check_world_model`,
   `rounds.capability_matrix`, `rounds.closable_holes`) change together, in one commit, as the drivable
   denominator design requires.
2. **Outcome classes.** An artifact capability uses three classes:
   - `success`: the rule applies, and the output must show it.
   - `underspecified`: the input leaves a question open, and the output must handle it (for epic-creator: an
     Investigation that gates the affected work).
   - `exempt` (new): an exception in the rule applies, so the rule must not be applied. Example: a small strategy
     below the threshold gets one epic, not a DAG.

   The other classes (`empty`, `not_found`, `error`) are only for tools. epicbench's task forms map onto these
   classes: straightforward and trap tasks are `success`; recovery tasks are `success` or `underspecified`;
   negative tasks are `exempt`.
3. **Hop depth** today counts tool calls. For an artifact scenario it counts the rules the scenario combines.
   epicbench's compound tasks combine 3 or 4, inside the schema's existing range of 1 to 5. rb-challenge checks
   hop depth today by comparing it with `minimum_tool_calls_found`. For an artifact scenario, the verdict gets a
   matching field, `minimum_rules_found`, with the same "understated" and "overstated" flags.

The tool path does not change at all.

### 2. Seeds as records, and the renderer

An artifact seed uses Rubrica's existing seed envelope, `{schema_version, collections: {name: [object]}}`. For
epic-creator, the collections are the parts of a strategy: `strategy` (one record: title, priority, problem),
`hlrs`, `components`, `dependencies`, `sections`, `out_of_scope`, `open_questions`, `sme_input`. epicbench's seed
YAML has exactly this content; only the envelope is new.

**Seed conformance.** Today `refs._check_seed_conformance` requires every seed collection to be an entity in the
world model, with the entity's declared fields. On epic-creator that check cannot pass: the "Strategy file" entity
has frontmatter fields only, and the HLRs, components and sections are in the document's body. So for an artifact
scenario, the check reads the target pack's `input` artifact types instead: each one declares the record types
it is made of (for example `hlrs: {id, priority, text}`), and every seed collection must be one of them, with its
fields. Tool scenarios keep today's check.

The target's **input renderer** turns the seed into the files the agent reads. For epic-creator it writes
`artifacts/strat-tasks/{ID}.md` and the architecture context that the task names. The renderer is code, so the
same seed always gives the same input.

**Reachability, extended.** Today every expected value must be a JSON Pointer into the task's own seed. An
artifact assertion uses literal values in its selectors, for example `HLR-3`, `KServe` or `Investigation`. Each
literal must be grounded in one of two ways:

- **in the seed:** it carries a pointer, for example `{"value": "HLR-3", "seed": "/hlrs/2/id"}`; or
- **in the output schema:** it is one of the values the artifact type's schema allows, for example
  `{"value": "Investigation", "schema": "type"}`.

A literal that is grounded in neither is a check-refs error. This is the code form of epicbench's first rule:
facts come from the seed, never from an agent's output.

### 3. The parser and the record graph

The target's **output parser** reads the agent's files and returns one JSON document:

```json
{"records": [{"type": "epic-task", "id": "E003", "fields": {"type": "Implementation",
   "component": "KServe", "priority": "P0", "traces": ["HLR-1"], "is_branch": false}, "file": "..."}],
 "edges": [{"from": "E003", "to": "E001", "kind": "dependencies"},
           {"from": "E003", "to": "E002", "kind": "gated_by"}],
 "problems": [{"rule": "dangling", "record": "E004", "detail": "depends on E009, which does not exist"}],
 "complete": true}
```

- `fields` holds the schema fields plus the derived fields.
- `edges` holds every reference that points to an existing record. A reference to a missing record is not an
  edge; it is reported in `problems`.
- `problems` lists the validity problems the parser finds (section 4).
- `complete` says whether the run finished its required outputs.

The parser may use a YAML library. Everything after it works on this JSON only.

### 4. The assertion vocabulary

An assertion has an `id`, a `kind`, a `weight`, a `rationale` (which rule it tests, with a citation), and its
parameters. It sits in a `required` or a `forbidden` list.

**Selectors.** A selector picks a set of records. All its parts must hold:

| Part | Picks records that... | Example |
|---|---|---|
| `type` | are of this artifact type (default: the target's main type) | `epic-task` |
| `where` | have these field values (a list means "any of") | `{"type": "Implementation", "component": "KServe"}` |
| `not_where` | do not have these field values | `{"implementation_type": "docs-authoring"}` |
| `has` | have all of these values in a list field | `{"traces": ["HLR-1"]}` |
| `lacks` | have none of these values in a list field | `{"traces": ["HLR-3"]}` |
| `reached_by` | are reached from another selection through an edge | prerequisites of the Dashboard epics |

**Assertion kinds.** Six kinds, closed:

| Kind | Holds when... |
|---|---|
| `count` | the number of selected records is between `min` (default 1) and `max` (optional). |
| `every` | the selection is not empty, and each selected record's `field` is one of `any_of`. With `quantifier: some`, at least one is. |
| `reach` | records in `from` reach records in `to` through the edges `via`. `path`: `direct` or `transitive`. `from_quantifier`: `some` or `every`. `to_quantifier`: `some`, `all`, or `at_least: n`. A record never counts as reaching itself. If `via` lists two edge kinds, the same target must be reached through both. |
| `differ` | two selections are both not empty, and they are not the same set. |
| `distinct_values` | the selected records have at least `min` different values of `field`. |
| `all_of` | every assertion in its list holds. |

There are no vacuous truths: `every`, and `reach` with `from_quantifier: every`, are false on an empty selection.
The one exception is `to_quantifier: all` with an empty `to` set, which holds (it matches epicbench's `docs_last`).

**Example.** epicbench task eb-018, fact r7 (Rule 19): "both Investigations block the main authorization
Implementation".

```json
{"id": "r7", "kind": "reach", "weight": 1.2,
 "from": {"where": {"type": "Implementation", "component": {"value": "KServe", "seed": "/components/0/name"}},
          "not_where": {"implementation_type": "docs-authoring"},
          "has": {"traces": [{"value": "HLR-1", "seed": "/hlrs/0/id"}]}},
 "to": {"where": {"type": "Investigation"}},
 "via": ["dependencies"], "path": "transitive",
 "from_quantifier": "every", "to_quantifier": {"at_least": 2},
 "rationale": "Rule 19 (decompose-agent.md): both Investigations block the main Implementation"}
```

**Validity.** Separate from the assertions, every output is checked against its artifact types:

- required fields are present;
- enum fields have allowed values;
- vocabulary fields use values from the seed (for epic-creator, `component` must name a seed component);
- references point to existing records;
- edges that the artifact type declares acyclic (`dependencies`) have no cycle;
- target-specific problems the parser reports.

Each problem costs a fixed penalty (0.1 in epicbench), with a cap per rule. The caps and the penalties are part
of the target pack.

**Score.** For one run: `score = completion × validity × facts`, where

- `completion` is 1 if the parser says `complete`, else 0;
- `validity` is 1 minus the capped penalties (never below 0);
- `facts` is the weight of the required assertions that hold, divided by the total required weight, minus the
  weight of the forbidden assertions that hold (at most 1), and never below 0.

This is epicbench's formula. Acceptance test A1 checks that the vocabulary reproduces it exactly.

### 5. The generic verifier

One verifier for all artifact targets. It reads the parsed record graph and the task's assertions, and writes the
score and a **rationale**: each assertion, whether it held, and which records made it fail. The rationale is what
an optimizer or a person reads, so it names records and values, not only assertion IDs.

The core is standard-library Python, like `suite/verify.py` today. The verifier is shipped with the task, as
`suite/verify.py` is, so a task scores the same way years later.

### 6. Instantiate and challenge

**rb-instantiate**, for an artifact scenario, writes:

- the seed (section 2);
- the assertions, each with its grounding;
- two **reference plans**: two correct outputs that are different in structure (in epicbench: different numbers
  of epics, and different ways to split the work). The renderer writes them as real files (section 9).

Two reference plans are needed because one plan cannot show that the assertions accept more than one correct
answer.

**rb-challenge** gets new questions for artifact scenarios. Each answer is written down before any agent runs.
All five defect rounds in epicbench had the same root cause: an assertion was not the only reading of the seed, or
it depended on how the agent wrote its traceability, not on the plan's structure. The questions target that:

1. Does the seed alone imply this assertion, without knowledge of a reference plan?
2. Is there a different correct output that fails it? (For example, a parallel epic that also lists the HLR.)
3. Does it still hold if the agent lists traceability more widely, or more narrowly, than the reference plans do?
4. For a forbidden assertion: is the forbidden structure wrong in every reading of the seed, or only unusual?

An answer that shows the assertion is not the only correct reading means it is re-seeded or dropped, as
challenge verdicts work today: "no" to question 1 or 3, "yes" to question 2, "only unusual" to question 4.

### 7. The mechanical gate (new stage)

A new code stage, **`calibrate`**, run as `rubrica calibrate`. Like `emit`, it is code and has no skill. It runs
after challenge and before human gate 3, so gate 3 shows its results. It is deterministic and needs no model. For
each task it renders the reference plans and a set of probes, parses them with the target's parser, and scores
them with the verifier. These are epicbench's probes and thresholds:

| Output | Made by | Must score |
|---|---|---|
| `reference_a`, `reference_b` | the two reference plans | 1.0 each |
| `empty` | no files | ≤ 0.25 |
| `mute` | a valid skeleton with no content | ≤ 0.50 |
| `echo` | one epic that restates the input (not for `exempt` tasks, where one epic is correct) | ≤ 0.35 |
| `fabricate` | `reference_a` plus every forbidden structure | ≤ 0.35, and ≤ `mute` |
| `wrong_<id>` | `reference_a` with required assertion `<id>` made false | < 1.0, one probe per required assertion |

The probes come from the assertion kinds, not from the target. Each kind has a method that makes it false (and,
for forbidden assertions, true) on a reference plan. Examples: for `reach`, remove the edges that carry it; for
`count`, add or remove records; for `every`, change one field value to a value outside `any_of`. The renderer
writes the changed plan as files, so the probe also tests the parser. `echo` needs a target method (section 9).

A task that fails the gate is not admitted. `calibrate` exits 1, with one finding per failed check, and goes
through Rubrica's existing repair loop: re-dispatch rb-instantiate once (a new seed, assertions or reference
plans), then challenge and calibrate again. If the task still fails, it is rejected, and its cell becomes a hole
in the coverage report, as a challenge rejection does today. The thresholds are fixed per suite and recorded with
the task; they are not tuned per task.

`calibrate` is a stage that writes a verdict artifact. It is not a third check layer: layer 1 (schemas) and
layer 2 (check-refs) are unchanged, and check-refs checks that the calibration verdict exists for every instance.

### 8. Smoke, with real runs and defect triage

Today's smoke stage runs fixed roles (`weak_baseline`, `under_test`, `oracle`). For artifact tasks:

- `oracle` is `reference_a`. It needs no run.
- `weak_baseline` is the `mute` probe. It needs no run.
- `under_test` is the real target: N runs per task (epicbench used 3).

Smoke's existing health thresholds stay: the oracle's mean at least 0.80, the weak baseline's mean at most 0.30.
On epicbench the `mute` probe's mean is 0.02 (at most 0.17 on one task).

The new part is a **failure digest**. For every real run that scores below 1.0, smoke lists the assertions that
failed and the records involved. Then a person decides, at a new human gate after smoke (gate 4), for each failed
assertion:

- **agent error:** the agent broke a rule the seed implies. The task stays as it is. This is what the task is
  for.
- **task defect:** the assertion is wrong, or it is not the only reading of the seed. The task is removed from
  the suite, and its cell is reported as a hole, with the reason `task_defect`. `emit` runs again with the
  ruling as an input, so the dataset no longer has the task. `emit` is code, so this is cheap and gives the
  same bytes every time.

The ruling is recorded with its reason. Removing the task, and not fixing it, follows Rubrica's existing ruling
that nothing loops back after instantiation (`limitations.md`, "A rejection does not loop back to `rb-propose`"):
a loop there makes the cost of a run unbounded, and an honest hole tells a reader more.

This is where Rubrica and epicbench differ. epicbench fixed each defect in place (five rounds), recorded the edit
in the seed, and scored every stored output again. The rule was strict: a fix may only correct the defect, never
make a run pass. Whether Rubrica should allow one such fix per task after smoke, under the same rule, is an open
question. In milestone 1 gate 4 is human only.

### 9. The target pack

Everything specific to one target lives in one directory, which the run manifest names. For epic-creator:

| File | What it does |
|---|---|
| `target.json` | The artifact types (section 1), the validity penalties and caps, and the input layout. |
| `render_input.py` | seed → the input files the agent reads. |
| `render_output.py` | reference plan or probe plan → output files, in the target's real format. |
| `parse_output.py` | output files → record graph (section 3). |
| `render_echo.py` | optional: the `echo` probe, which depends on the target's format. |

All of it is code, deterministic, and tested. One test is a round trip: render a plan, parse the files, and get
the same plan back. For epic-creator, the pack is ported from epicbench's `build.py` and `verify_epic.py`.

### 10. The agent-eval-harness emitter

`emit.py` says it is "the only Harbor-aware module" and that "retargeting a second evaluation platform means
writing a second emitter" (`emit.py:1-5`). We write that second emitter, `emit_aeh.py`. `rubrica emit` chooses
the emitter from the run manifest, and rb-emit stays a thin wrapper over it. Like today's emitter, it is code: the
same stage 4 and stage 5 artifacts must give a byte-identical dataset. For each admitted task it writes an
agent-eval-harness case directory:

- `input.yaml` and the rendered input files;
- `.context/`: the context files the task names;
- `annotations.yaml`: the task's assertions, its grounding, and its provenance (run, scenario and capability
  IDs, the gate and challenge verdicts).

It also writes, once per suite:

- a judge: the generic verifier plus the target's parser, called the way agent-eval-harness calls an external
  judge (a module and a function);
- a group file that lists each task's capability family, so a later train/val/test split can keep families apart;
- the calibration outputs (references and probes), for audit.

The Harbor emitter does not change.

## What must not break

- **Every existing tool-bound world model, scenario and suite** stays valid and gives the same results. A binding
  without `kind` is a tool binding.
- **The drivable count on tool targets** stays the same. The four consumers in section 1 change together.
- **The reachability rule** stays as strict. Every literal in an artifact assertion is grounded in the seed or in
  the schema; nothing is grounded in an agent's output.
- **Code stages stay deterministic.** The renderer, the parser, the gate and the verifier make no model calls and
  use no clock or random state.
- **People still rule at gates 0 to 3.** Gate 4 (after smoke) is added; no gate is removed.
- **The exit-code contract.** `calibrate`, and every changed subcommand, exit 0 (clean), 1 (findings, one per
  line on stdout, naming the right artifact) or 2 (usage error or unreadable run). A task that fails the gate is a
  1, never a 2. The unreadable-input paths are tested, as `CLAUDE.md` requires for `cli.py`, `validate.py`,
  `refs.py` and `paths.py`.
- **Two check layers.** `calibrate` is a stage, not a third layer (section 7).
- **The golden toy fixture** does not change. The artifact path gets its own fixture.
- **The Harbor output** stays as it is.

## Testing and acceptance

Unit tests, as Rubrica has now: a schema test for each new field; a test for each assertion kind, true and false,
including empty selections; a test for each probe method; a check-refs test for grounding and for artifact
seed conformance; the parser round trip; a small fixture target (`tests/fixtures/toy-artifact/`, a toy agent
that writes two kinds of files), so the pipeline tests do not depend on epic-creator. Each new check is
measured in both directions, as `CLAUDE.md` asks: it fails when its rule is broken, and it still passes after a
change that keeps the meaning.

Four acceptance tests, in this order:

| # | Test | Passes when |
|---|---|---|
| A1 | **Translate epicbench.** Write the 30 epicbench contracts in the new vocabulary, and score every stored output again: the 423 gate probes, the 93 calibration runs, and the search's train and val runs. The sealed test window's runs are not used; they stay sealed. | Every score is the same as epicbench's, to the third decimal. Any difference is explained in writing and fixed in the vocabulary, not in the expected scores. |
| A2 | **Gate parity.** Run `calibrate`, with its generic probe methods, on the 30 translated tasks. | All 30 pass, as they pass epicbench's gate. Every `wrong_<id>` probe really makes its assertion false (a self-check). Note: epicbench's gate also passed the defective early versions of several tasks; only real runs found those defects. So A2 cannot test for them, and gate 4 exists for that reason. |
| A3 | **Generation.** Run the pipeline on epic-creator from gate 1, and compare the tasks it makes with epicbench. | The new tasks cover the same rule families, pass the mechanical gate, and in real runs find failures of the same kind (Rule 19 above all). A person compares the two sets by rule family. |
| A4 | **Use** (optional). A cap-evolve search on the generated tasks. | The search behaves as it did on epicbench: it finds the same weaknesses, and its gain carries over to epic-creator's own eval. |

A1 and A2 need no model calls and no generation. They show that the vocabulary is adequate before anything else is
built on it.

## Work plan

Four stages. Each stage is one or more pull requests, and each leaves Rubrica working.

| Stage | Contents | Acceptance |
|---|---|---|
| S1 | Record graph, assertion vocabulary, validity, generic verifier; the epic-creator target pack. No pipeline change. | A1 |
| S2 | The `calibrate` stage (the mechanical gate) and the probe methods. | A2 |
| S3 | The world model and the LLM stages: artifact binding, artifact types (input and output), drivable, outcome classes, hop depth and `minimum_rules_found`; grounding and artifact seed conformance in check-refs; prompts for reconcile, propose, score, instantiate and challenge; the fixture target; re-recorded fixtures. | unit and fixture tests |
| S4 | The agent-eval-harness emitter; smoke with the failure digest; gate 4. | A3, then A4 if wanted |

## Documents to update

Rubrica's `tests/unit/test_docs_accuracy.py` fails until the documents match the code, so each stage updates the
documents for what it adds:

- `docs/concepts/pipeline.md`: the `calibrate` stage and gate 4 (S2, S4).
- `docs/reference/cli.md`: `rubrica calibrate`, and the new `emit` option (S2, S4).
- `docs/reference/artifacts.md`: artifact types, the record graph, the calibration verdict, the gate-4 ruling
  (S1 to S4).
- `docs/concepts/glossary.md`: artifact binding, artifact type, record, target pack, probe (S1, S3).
- `scripts/render-pipeline-diagram.py` (`ROWS`) and `scripts/render-readme-diagram.py` (`PHASES`): the new stage
  and gate, then re-render; the pages are never edited by hand (S2, S4).
- `brief.GATES` and `gate-brief`: a brief for gate 4, and the calibration results in gate 3's brief (S2, S4).
- `docs/design/limitations.md`: the entry "`binding` is tool-shaped" is updated to point to this design; the
  value-domain entry notes that artifact types now carry allowed values (S3).
- `docs/design/rationale.md`: why the mechanical gate is code, and why a task defect found at smoke removes the
  task instead of fixing it (S2, S4).

## Out of scope, each with its reason

- **A conversational binding** (a test of a conversation turn). limitations.md names it too. It needs different
  observables, and nothing in this design depends on it.
- **Free-prose outputs with no schema.** Without a schema there is no record graph, and approach A does not apply.
  Approach C is the fallback for those, in a later design.
- **Generating the parser with a model.** The parser decides every score. In milestone 1 it is written and
  reviewed by people.
- **Learning artifact types from the specification.** The intake stage can find candidate entities, but schemas
  are facts of the target's code. In milestone 1 they come from the target pack and are reviewed at gate 1.
- **Splits.** The emitter writes the group file. Choosing train, val and test is the consumer's job (cap-evolve
  has its own split rule).
- **Changes to agent-eval-harness.** The emitter uses its existing case format and external-judge interface.

## Open questions for the maintainers

1. **The name `exempt`.** Is a new outcome class acceptable, or should artifact capabilities have a separate field,
   so `outcome_classes` keeps one meaning?
2. **Hop depth.** Is it acceptable for hop depth to count rules for artifact scenarios, or should there be a new
   field (for example `rule_depth`)?
3. **Input artifact types.** Seeds for artifact scenarios are checked against the target pack's input types, not
   against world-model entities (section 2). Is that acceptable, or should the input's parts become entities at
   gate 1?
4. **The target pack.** Is a directory named by the manifest the right mechanism? Rubrica has no plugin hooks now;
   `RUBRICA_SUITE_DIR` is the only override.
5. **Verifier dependencies.** The verifier core is standard-library only. Is it acceptable that a target's parser
   uses a YAML library?
6. **Where the gate sits.** `calibrate` as a new stage between challenge and gate 3, or as part of challenge?
7. **A fix after smoke.** A task defect found at gate 4 removes the task (section 8). Should Rubrica allow one fix
   per task instead, as epicbench did, under the rule that a fix may only correct the defect?
8. **Where the emitter lives.** In Rubrica (next to `emit.py`), or in agent-eval-harness as an importer of
   Rubrica's output?
9. **Gate 4 and models.** Gate 4 is human only in milestone 1. Later, may a model propose the ruling for a person
   to confirm?

## Appendix: epicbench's fact kinds in the new vocabulary

"Impl" means `where: {type: Implementation}`, `not_where: {implementation_type: docs-authoring}` (epicbench's
"implementation only"). "Main" means `where: {is_branch: false}`. `is_branch` and `branch` are derived fields
(epics on a fallback branch of the plan), and so is `general` (true for an Implementation with no
`implementation_type`). `general` is its own field, not a value written into `implementation_type`: an agent can
write `implementation_type: general` itself, and epicbench does not count that epic as general.

| epicbench kind | New form |
|---|---|
| `traced` | `count` of `has traces [H]`, with `where priority` if `priority_at_least` is set |
| `separate` | `differ` between `has traces [A]` and `has traces [B]` |
| `together` | `count` of `has traces [A, B]` |
| `component` (mode all / any) | `every` (quantifier every / some) over Impl `has traces [H]`, field `component` |
| `team` | `every` over Impl `has traces [H]`, field `team` |
| `team_present` | `count` of `where team` |
| `gated` | `reach` from Impl (with `has`, `where component`, `lacks`), to `where type Investigation`, via `[gated_by, dependencies]`, direct, from every, to some |
| `investigations` | `count` of Main `where type Investigation`, with `min` and `max` |
| `impl_type_present` | `count` of `where implementation_type` (and `component`, if set) |
| `docs_last` | `reach` from Main docs-authoring to Main Impl, transitive, from every, to all |
| `depends` | `reach` from Impl `has traces [after]` (with `lacks`), to Impl `has traces [before]`, transitive, from some, to some |
| `edge` | `reach` from `where implementation_type X` (or `where general true`) to the same form for Y, direct, some |
| `triage` (value) | `all_of`: `every` over the summary record, field `triage`; and `count` of Main, `min 1`, `max 1` |
| `triage` (none) | `all_of`: `count` of summary records with `not_where {triage: null}` (triage set), `min 0`, `max 0`; and `count` of Main, `min 2` |
| `epic_count` | `count` of Main, with `min` and `max` |
| `epic_present` | `count` of `where` (the given fields) |
| `inv_deps` | `reach` from Impl (with `has`, `where component`, `lacks`), to `where type Investigation`, transitive, from every, to at least n |
| `priority` (by HLR) | `every` over `has traces [H]` (with `lacks`), field `priority` |
| `priority` (by component) | `every` over `where component C`, `reached_by` the epics of component D, field `priority` |
| `impl_type_priority` | `every` over `where implementation_type X`, field `priority` |
| `component_depends` | `reach` from `where {type: Implementation, component: A}` (docs-authoring included) to `where component B`, transitive, from every, to some |
| `branches` | `distinct_values` of `branch` over `where is_branch true`, `min n` |
| `main_on_branch` (forbidden) | `reach` from Main to `where is_branch true`, direct, some |

A1 checks this table: if any row is wrong, some stored score changes.
