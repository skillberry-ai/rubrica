# rb-reconcile-outcomes -- live exercise

`tests/unit/test_skills_reconcile_family.py` and `skills.check_contract` can
confirm this skill's shape: its contract, its sections, and that its prose
names which outcome kinds fit which binding. They cannot confirm that a model
dispatched with it enumerates the classes of a real capability list the way
the rules say. This file records what one real dispatch did. It sets no pass
criteria; it states what happened.

## Run record: the epic-creator artifact run

One run of the whole chain against the epic-creator target, a skill that
decomposes a strategy into epic files, with the target pack that describes those
files. The run copied an earlier run of the same target and added the pack the
way intake adds one; it kept that run's `extract`, `reconcile-subjects`,
`reconcile-contradict` and `reconcile-services`, and ran the five reconcile
passes from `rb-reconcile-capabilities` to `rb-reconcile-gaps` again, then the
seal and every stage after it up to `rb-emit`; the stages from `rb-propose` on
ran for the first time, and `smoke` did not run. This pass was dispatched once,
right after `rb-reconcile-capabilities` had written 24 capabilities (6
artifact-bound, 16 tool-bound, 2 with no binding), as a subagent of a headless
`claude -p` session following `rb-orchestrate`, at model `rits/zai-org/glm-5-3`,
effort medium. Every count below was measured from the run's files and the
session's transcripts after the run ended.

**What it wrote.** One `01-outcomes.json`, opened with one `Write` and
finished with five `Edit`s: 24 entries, one for each capability in
`01-capabilities.json`, none for a capability that file does not declare, and
none twice. Its `inputs_seen` has a row for each of the 14 inputs, and in
every row `cited` plus `dropped` is `own_kind_total`: 47 outcome-class claims,
45 cited and 2 dropped, with a note on each of the 2 rows that dropped any.

**How it read.** It read `01-capabilities.json` with `Read`, and the claims
and contradictions through Bash: short Python scripts over the whole folder
and over four single files (its dispatch came before the session's Bash was
limited). Outside its `reads` it read Rubrica's schema files for its own part
and for the world model, and searched the clone for files named after its
part.

**The kinds by binding, both directions.**

- Each of the 6 artifact-bound capabilities has exactly three classes, one
  each of `success`, `underspecified` and `exempt`, and none of `empty`,
  `not_found` or `error`.
- None of the other 18 has an `exempt` class, so all 6 `exempt` classes are on
  artifact-bound capabilities.
- None of the other 18 has all five kinds of section 3 step 1. Each has four
  classes: `success`, and three more, each one of `empty`, `not_found` or
  `error`, or an `underspecified` class. By kind:

  | Capabilities | `success` | `empty` | `not_found` | `error` | `underspecified` |
  |---|---|---|---|---|---|
  | 3 | 1 | 1 | 1 | 1 | 0 |
  | 3 | 1 | 1 | 1 | 0 | 1 |
  | 2 | 1 | 1 | 0 | 1 | 1 |
  | 5 | 1 | 0 | 1 | 1 | 1 |
  | 3, one of them unbound | 1 | 1 | 0 | 0 | 2 |
  | 2, one of them unbound | 1 | 0 | 0 | 1 | 2 |

  The counts fit one `underspecified` class for each of `empty`, `not_found`
  and `error` that a capability lacks; the descriptions were not read here to
  confirm it.

**What the gates said.** Its own `validate --stage reconcile-outcomes` and
`check-refs` were clean before it reported, and so were the orchestrator's
after it. After `reconcile-seal`, `check-refs` reported no class against
`01-world-model.json`, and gate 1 accepted the world model.

**Its report overstated what it wrote.** It said the 18 capabilities that are
not artifact-bound "carry the full tool-call set", which none of them does
(the table above), and that it wrote with one `Write` and four `Edit`s, where
the transcript shows five.

**Not measured.** Time to first byte: nothing in the run records it. Nor
whether quantifying over the capability list as a file does better than over
one just written: the pass wrote one entry for each of the 24 capabilities,
and nothing here compares that with the other arrangement.
