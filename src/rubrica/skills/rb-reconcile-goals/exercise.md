# rb-reconcile-goals -- live exercise

`tests/unit/test_skills_reconcile_family.py` and `skills.check_contract` can
confirm this skill's shape: its contract, its sections, and that its prose
carries the rule for `hop_unit`. They cannot confirm that a model dispatched
with it writes the goal list of a real target the way the rules say. This file
records what one real dispatch did. It sets no pass criteria; it states what
happened.

## Run record: the epic-creator artifact run

One run of the whole chain against the epic-creator target, a skill that
decomposes a strategy into epic files, with the target pack that describes those
files. The run copied an earlier run of the same target and added the pack the
way intake adds one; it kept that run's `extract`, `reconcile-subjects`,
`reconcile-contradict` and `reconcile-services`, and ran the five reconcile
passes from `rb-reconcile-capabilities` to `rb-reconcile-gaps` again, then the
seal and every stage after it up to `rb-emit`; the stages from `rb-propose` on
ran for the first time, and `smoke` did not run. This pass was dispatched once,
after `rb-reconcile-entities`, against 24 capabilities of which 6 are
artifact-bound, as a subagent of a headless `claude -p` session following
`rb-orchestrate`, at model `rits/zai-org/glm-5-3`, effort medium. Every count
below was measured from the run's files and the session's transcripts after the
run ended.

**What it wrote.** One `01-goals.json`, opened with one `Write` and finished
with four `Edit`s: 8 actors and 19 goals. Every goal's `actor_id` names one of
the 8. 11 goals have `hop_unit: "rules"` and 8 have no `hop_unit`; the depths
of both run from 1 to 5. Its `inputs_seen` has a row for each of the 14
inputs, and in every row `cited` plus `dropped` is `own_kind_total`: 25 actor
and goal claims, 17 cited and 8 dropped, with a note on each of the 4 rows
that dropped any.

**How it read.** It read the claims through Bash, with short Python scripts
over the whole folder and one single file, and read no file outside its
`reads`.

**`hop_unit`, both directions.** A goal names no capability, so the rule was
read through the scenarios that name each goal, all 53 of them, whatever their
status.

- Each of the 11 goals with `hop_unit: "rules"` is named only by scenarios
  whose capabilities are all artifact-bound.
- Each of the 8 others is named only by scenarios whose capabilities are not:
  7 by tool-bound ones, and `goal-reader-jira-epics` by the one scenario on
  the unbound `cap-publish-epics-to-jira`.
- No goal is named by scenarios of both kinds, so no goal needed the split the
  rule asks for.
- After the seal, `check-refs` found no scenario whose unit differs from its
  goal's.

**What the gates said.** Its first `validate --stage reconcile-goals`
reported three hop depths above the schema's maximum of 5, on two goals: 6 and
12 on one, 6 on the other. Two `Edit` calls in the same second then set both
goals' `expected_hop_depths` to `[3, 5]`, one from `[6, 12]` and one from
`[3, 6]`, and its second `validate` and `check-refs` were clean. So were the
orchestrator's after it. `reconcile-seal` counted the 19 goals into the
denominator, and gate 1 accepted the world model.

**Its report misstated its own accounting.** It said 20 claims cited and 5
dropped. The file says 17 and 8, and `check-refs`, which recomputes both from
the `claims` arrays, agreed with the file.

**Not measured.** Time to first byte: nothing in the run records it.
