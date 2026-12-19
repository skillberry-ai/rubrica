# rb-reconcile-capabilities -- live exercise

`tests/unit/test_skills_reconcile_family.py` and `skills.check_contract` can
confirm this skill's shape: its contract, its sections, and that its prose
carries the rules for each kind of binding. They cannot confirm that a model
dispatched with it binds the capabilities of a real target the way the rules
say. This file records what one real dispatch did. It sets no pass criteria;
it states what happened.

## Run record: the epic-creator artifact run

One run of the whole chain against the epic-creator target, a skill that
decomposes a strategy into epic files, with the target pack that describes those
files: its output types are `epic-task`, `decomposition-summary` and
`decomposition-review`, and its input types are `strat-task` and
`rhai-components`. The run copied an earlier run of the same target and added
the pack the way intake adds one, so `manifest.json` has a `pack` field and no
`phase` block. It kept the output of that run's `extract`, `reconcile-subjects`,
`reconcile-contradict` and `reconcile-services`, among them its 14 claims files
and its contradictions, and ran the five reconcile passes from this one to
`rb-reconcile-gaps` again, then the seal and every stage after it up to
`rb-emit`; the stages from `rb-propose` on ran for the first time, and `smoke`
did not run. This pass was dispatched once, as a subagent of a headless `claude
-p` session following `rb-orchestrate`, at model `rits/zai-org/glm-5-3`, effort
medium. Every count below was measured from the run's files and the session's
transcripts after the run ended.

**What it wrote.** One `01-capabilities.json`, opened with one `Write` and
finished with one `Edit`: 24 capabilities, of which 6 are artifact-bound, 16
are tool-bound (15 on `Bash`, 1 on `Agent`) and 2 have no binding
(`cap-parse-skill-arguments` and `cap-publish-epics-to-jira`). Its
`inputs_seen` has a row for each of the 14 inputs, and in every row `cited`
plus `dropped` is `own_kind_total`: 137 capability claims, 127 cited and 10
dropped, with a note on each of the 5 rows that dropped any.

**How it read.** It listed and sized the claims folder through Bash first,
then read all 14 claims files with `Read`, in 16 reads, 7 of them with an
`offset` or a `limit`. The two files it read twice,
`decompose-agent-md.json` and `pipeline-state-py.json`, it read in two
consecutive slices each, so it re-opened no file it had finished. It read
`00-pack/target.json`. Outside its
`reads` it read Rubrica's schema files for its own part and for the world
model, and searched Rubrica's source for the part's name.

**The artifact binding, both directions.**

- Each of the 6 artifact bindings names at least one type and none twice;
  every type is an output type of `target.json`; none has a `tool` or
  `fixed_args`. They are `cap-decompose-strategy` and
  `cap-revise-decomposition` (`epic-task` and `decomposition-summary`),
  `cap-compute-ai-scores` and `cap-score-epic-signals` (`epic-task`),
  `cap-triage-strategy` (`decomposition-summary`) and
  `cap-review-decomposition` (`decomposition-review`).
- No binding names an input type. No tool binding names an artifact type, and
  each of the 16 has a `tool` and `fixed_args`.
- The clause for a run with no pack is not reached: this run has one.

**What the gates said.** Its own `validate --stage reconcile-capabilities`
and `check-refs` were clean before it reported, and so were the
orchestrator's after it. `reconcile-seal` sealed the world model with no
finding on any binding, and at gate 1 the operator ruled that the bindings
stand as recorded.

**A finding: two capabilities that look alike got different bindings.**
`cap-compute-ai-scores` is a script the agent runs through `Bash`, and its
claims say it writes `ai_implementability` back into each epic's frontmatter;
the pass bound it to `epic-task`. `cap-set-frontmatter-fields` is also a
script the agent runs through `Bash` (`python3 scripts/frontmatter.py set`),
and its claims say it writes fields into epic and review frontmatter; the pass
kept a tool binding on `Bash`. Both of section 3 step 3's rules apply to each,
the one for a capability that writes the target's output and the one for a
capability the agent reaches through a tool call, and the skill does not say
which wins. The difference counts: the first one's 3 cells are in the
denominator and its scenarios are artifact scenarios, while the second's 4
cells are `unreachable`, because the world model lists no service.

**Not measured.** Time to first byte: nothing in the run records it.
