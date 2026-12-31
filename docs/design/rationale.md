# Design rationale

The other documents under `docs/` describe what Rubrica does: the stages it
runs ([`docs/concepts/pipeline.md`](../concepts/pipeline.md)), the files that
pass between them
([`docs/concepts/artifact-contract.md`](../concepts/artifact-contract.md)),
the commands that drive it ([`docs/reference/cli.md`](../reference/cli.md)).
This one is about why it is shaped that way — including the shape decisions
that cost something, and were made anyway.

## The experiment

Rubrica is an experiment before it is a tool, and the question it exists to
answer is falsifiable: **does prompt-carried judgment survive a chain of
artifact handoffs well enough to produce a suite worth running?**

Every stage in the pipeline is a skill — a prompt, dispatched fresh, with no
memory of any stage before it. A skill carries judgment; it does not carry
state. The state lives entirely in the files each stage reads and writes. So
the question is really about the handoffs themselves: extract's claims have
to survive being read by reconcile, reconcile's world model has to survive
being read by propose, and so on down the rest of the pipeline, each stage a
fresh dispatch with no conversation to fall back on. If judgment degrades at any
handoff — if a claim reconcile should have kept gets dropped, if a
contradiction extract should have flagged gets silently resolved — nothing
carries it forward to be caught later. The chain is only as good as its
weakest link, and every link is a prompt.

That makes the question answerable both ways. It is falsified by a
reproducible failure mode: a defect that traces back not to a bad input or a
bug in the deterministic code, but to a stage's prompt-carried judgment
failing to survive its handoff — the same kind of information loss, showing
up run after run, at the same seam. It is *not* falsified by the pipeline
running to completion and producing a suite; a suite full of confabulated,
unfalsifiable-in-hindsight assertions would be evidence against the
hypothesis, not for it, if nothing could tell the difference. That is why so
much of what follows is about making a stage's reasoning visible enough that
a failure like that has somewhere to be seen, rather than about making the
pipeline more likely to finish.

## The yardstick

That last point is worth stating as a rule, because it is the test this
project applies to every change under consideration, including changes that
look like straightforward improvements:

> A change that makes the pipeline more likely to produce output while making
> a stage's judgment less observable is a loss, not a win.

Read literally: if a change makes some stage more likely to write a
schema-valid artifact — a looser refusal condition, a wider `reads`, a retry
that papers over a bad dispatch — but makes it harder to tell, afterward,
whether that stage reasoned correctly or guessed, the change has moved the
pipeline further from being able to answer the falsifiable question, not
closer. Throughput is not the metric. Observability of judgment is. A change
that costs some throughput to keep a stage's reasoning inspectable is the
kind of trade this project takes on purpose.

## Why artifacts on disk are the only channel

A stage is dispatched with exactly three things: the run directory, its stage
name, and the path to its skill file. Nothing else — no summary of what an
earlier stage concluded, no aside from the orchestrator about what to expect.
If a stage needs a fact, it reads it from an artifact in that run directory,
or it does not have it.

What this buys: every handoff between stages is a file that exists
independently of the conversation that produced it. It can be opened,
schema-checked, and diffed against the same stage's output from a different
run. Nothing a stage "knew" but didn't write down can affect a later stage,
because there is no channel for it to travel on. That is what makes the
chain in the falsifiable question actually testable — if the only thing that
crosses a handoff is a file, then a handoff failure has to show up as a
defect in that file, somewhere `rubrica validate` or `rubrica check-refs` (or
a human, at a gate) can find it.

What it costs is real and is paid on every single stage: nothing can be told
to a stage. If a fact needs to reach `rb-propose`, it has to already be
written into an artifact `rb-propose` is contracted to read — there is no
shortcut where the orchestrator just mentions it. This is why the skill
contract's `reads` list is not a suggestion; a fact missing from it is a fact
the stage provably cannot have used, and a fact present in it had better
actually be needed, or the contract is claiming an anchoring surface for
nothing.

## Why fan-out is about isolation, not parallelism

Several stages dispatch one subagent per item — one `rb-extract` per input
file, one `rb-instantiate` per active scenario, one `rb-challenge` per
instantiated instance — and it would be easy to read that as an optimization:
running independent work concurrently instead of serially. That is not the
reason it exists.

An `rb-extract` member for one input sees only that input's file, plus the
manifest. It does not see what any other extract member concluded, because
there is no file boundary through which it could. That means when a design
document says an endpoint returns 404 and a trace shows it returning an empty
list, no single subagent ever holds both facts at once and has to pick a
winner. Each writes what its own input actually shows;
`rb-reconcile-contradict`, reading every claim in its own subject across both
claim sets afterward, is where the disagreement first becomes visible —
and it is recorded as a contradiction in the world model, not silently
resolved by whichever file happened to load last into the same context. The
same logic runs through instantiate and challenge: an instantiate member
builds one seed world without seeing what any other scenario's world looks
like, and a challenge member is handed the seed and the scenario's claimed
answer with no visibility into how confident the pipeline is about anything
else. Isolation is what turns "the inputs disagree" from something one
reader would have to adjudicate on the spot into something the pipeline is
structurally forced to write down.

## Why `emit` is code and not a prompt

Every judgment-bearing stage in Rubrica is a skill — a prompt. `emit` is the
one stage that *looks* like judgment and is not: it is deterministic Python
(`src/rubrica/emit_harbor.py`), invoked through a thin skill (`rb-emit`) that exists
only as the human-facing entry point.

The stages in `skills.CODE_ONLY_STAGES` are code as well, and the argument below
is the one several of them rest on — but none of them was ever a candidate for
judgment. They mint run ids and timestamps, partition a catalogue by byte budget,
assemble a family's staged parts, or derive one document from another that a pass
has already judged. `emit` is the case where this argument had to overrule a
stage a reader would expect to be a prompt, which is why it is the one the
heading names.

The reason is the reproducibility criterion the whole pipeline is held to. If
`emit` compiled the accepted scenarios into a runnable suite by prompting a
model, then two runs that produced byte-for-byte identical stage-4
(`04-instances/`) and stage-5 (`05-verdicts/`) artifacts could still emit two
different suites — different task wording, different ordering, different
verifier code — for no reason traceable to anything either run actually
decided. At that point a difference between two suites could no longer be
attributed to a stage: it might be a real difference in judgment somewhere
upstream, or it might just be emit rolling differently on an identical
input, and nothing would tell you which. Making emit a pure function of its
inputs closes that off. Every other stage is judgment by design; emit is
input-in, package-out by design, for the same reason a scorer has to be
trustworthy rather than merely plausible.

## Why the mechanical gate is code

An artifact task is judgment. Its assertions say what a correct output must
hold and what a wrong one would hold, and its two reference plans are correct
outputs. In a run, a model will write all of them. The mechanical gate
(`rubrica calibrate`, `src/rubrica/calibrate.py`) asks one question of that
judgment: can this task fail a wrong output?

If a model answered that question, it would read the task's outputs and grade
them. That brings back the judgment the gate exists to check. A model that
misread what the task asks could misread a probe in the same way. The gate
would then pass a task that it should refuse. So the gate is code. The
artifact verifier scores each output, and code builds each probe. `fabricate`
and each `wrong_<id>` come from one method per assertion kind, and each method
tries its edits in a fixed order. `empty` and `mute` each follow one fixed
rule, and `echo` comes from the pack's own code. No model is called, and no
choice is left to one.

The probes are deterministic. They use no clock, no random state and no
network, and they iterate in graph order, never in set order. So two runs over
the same task, seed, reference plans and pack give the same verdict, byte for
byte, as long as the pack's own code is deterministic too. A verdict that
changes then points to a changed input, which is the same promise `emit` makes
about its suite.

## Why check-refs reads the pack's target and never runs its code

A target pack holds data and code. The data is `target.json`: the artifact
types, the role of each one, the records of each input type, and the values
each field allows. The code is the parser and the renderers. `calibrate`
needs the code, because it turns record graphs into files and files back into
record graphs. Nothing else in a run needs it. So `calibrate` is the one
command that imports a pack's modules. `intake --pack` checks a pack with
`pack.read_pack_target`, which reads the files and `target.json` and imports
nothing. `check-refs` reads the run's copy, `00-pack/target.json`, as JSON.
The seal, the loop and the reports read the same file the same way.

There are three reasons.

The first is who runs it. A pack's code runs in the caller's process, with the
caller's rights, and no timeout limits a call. A person who names a pack to
`calibrate` has chosen to run that code. `check-refs` is a gate. The
orchestrator runs it after most stages, and a dispatched stage runs it to check
its own output. If `check-refs` imported the pack, every one of those calls
would run target code, and no one would have chosen to run it.

The second is the exit-code contract. `check-refs` must never raise on a
malformed artifact: a `1` is a stage defect worth one repair, and a `2` is a
run that cannot be read. A parser that raises, exits or never returns would
make the gate's answer a fact about the pack's code instead of a fact about the
run. A parser that never returns would hang the gate.

The third is that the checks need only facts. To check a binding, a seed or a
literal, `check-refs` must know which types the target writes, what a seed may
hold, and which values a field allows. All of that is data in `target.json`.
Data read twice gives the same answer twice, so two runs of `check-refs` over
the same run give the same findings. That holds without any trust in the
pack's code. `intake` and `check-refs` also hold the target to the same checks
(`pack.target_problems`), so the two cannot disagree about a target.

What this costs: `check-refs` cannot check anything that only the code knows.
It cannot render a reference plan and parse it back, and it cannot tell whether
a task fails a wrong output. That is `calibrate`'s question, and `calibrate` is
its own code stage, after `challenge`. [`docs/design/limitations.md`](limitations.md)
records what follows from that.

## Why `values` changes no score

A literal can be grounded in the pack: its value must be one that the pack
allows for its field. For a field with a fixed set of values, that list is
usually the type's `enums`. An enum is also a validity rule: the verifier
charges a penalty when a record holds a value outside it. Some fields have a
fixed set of values, but a value outside the set should cost no validity. A
field that the parser derives from a file name is an example, and so is a
boolean that the parser computes. A task may still require one of those
values, and `check-refs` must know that the value is real.

`values` is a second list for those fields, and it is for grounding only.
`pack.allowed_values` gives a field's `enums` and then its `values`, and only
`check-refs` calls it, to ground a literal. The verifier does not read
`values`, and no probe of `calibrate` reads it. So a pack that gains `values`
scores every output exactly as it did before. Measured on the epic-creator
pack, which is outside this repository: with an input type and `values` for
four fields added, `calibrate` gave the same verdict and the same score for
every probe on each of three tasks.

That is the point of a second list. The parser and the enums decide every
score, and those scores are what a person checks a pack against. If the list
that grounds a literal also charged validity, then a value added so that a task
may require it would move scores that were already checked, and no error would
show it. With two lists, grounding can grow without moving a score. A field
may be in `enums` or in `values`, never in both, so each field has one rule.

The values come from the target's own schema code, never from the claims. A
value that a model took from the claims would let a model widen what a task may
require, and the grounding rule would then accept it. A person writes the pack
and reviews it, `values` included.

## Why gate 0 cannot be triage's own gate

Of Rubrica's human gates, gates 1 through 3 share a shape: each
reviews a judgment made *from* evidence that is already sitting in the run —
a world model, a scenario list, a set of verdicts. A human overturning one of
them is correcting an inference about the target system, using the same
artifacts the stage that made the inference had in front of it.

Gate 0 is not that. The `triage-*` family reads a catalogue of candidate
inputs and rules on each one — admit, decline, or flag for a manufactured
projection — and nothing downstream of `intake` ever reads the corpus again.
`rb-extract` sees only what `intake` admitted; a candidate the family
declined is not deferred for some later stage to reconsider, it is gone as
completely as if the corpus had never contained it. That makes gate 0 a
decision about what the run can ever know, not a decision about how well the
run reasoned from what it already had — and it is why triage cannot also
hold its own gate. If the party selecting which inputs to admit were also
the party ratifying that selection, no stage after it could ever surface a
candidate it was wrong to exclude, and the run's account of the target would
be unfalsifiable in exactly the way the whole project is trying not to be: a
bad exclusion would look, from every downstream artifact, identical to a
corpus that simply never contained the excluded fact. A separate human at
gate 0 is what keeps "we decided not to look at this" a decision someone
else can see and overturn, rather than a foregone conclusion the run
rubber-stamps on its own input selection. `rb-orchestrate` — the skill that
holds every human gate after gate 0 — dispatches no pass of the triage family
and never holds gate 0; by the time it is ever dispatched, triage and gate 0
are both already finished.

## Why refusal conditions are the most important prompt-level decision

Every skill's prompt ends with a "Refusal conditions" section: the
circumstances under which the stage should record a gap, or halt, rather than
produce an answer. This is treated as the single highest-leverage
prompt-level decision in the whole design, and the reason is a specific
failure mode rather than a general worry about quality.

A model handed an underspecified input does not usually stall — it fills the
gap with something plausible and keeps going, because that is what being
helpful trained it to do. Handed a world model with a hole where error
semantics should be, a stage with no refusal condition covering that hole
will invent error semantics rather than say so, and every stage downstream of
it will treat the invention as fact, with no artifact anywhere recording that
it was ever a guess. A refusal condition is explicit license to fail loudly
instead: write `blocked_by_gap`, decline a candidate, rule a scenario
ambiguous — and that has to be written against the model's own default,
because the default is confident completion, not honest uncertainty.

Not every refusal condition earns its place, and the same three checks apply
to each one written into a skill. A trigger with no stated action is
decorative — it names a bad situation but never says what the stage should
do about it. An action a model cannot actually take is decorative — telling a
stage to "invoke a check it has no access to" is not a real instruction. And a
condition a model cannot detect from what it is contracted to read is
decorative for the same reason a `reads` list matters at all: a stage cannot
act on evidence it was never given.

The third check has a worked example in the pipeline. Each member of
`rb-triage-rule` reads one slice of the catalogue, so "every candidate in
the corpus was declined" — the clearest available signal that the objective
or the scope itself is wrong — is a condition no member can detect. A member
drawing a `tests/` subtree with nothing worth admitting would be right to
decline all of it, and refusing there would strand the run on an answer that
was correct. Written into the member's prompt the condition would be
decorative in exactly the third sense, so it is written into `triage-seal`
instead — the one layer that reads the union of every part. That is the
usual remedy: a condition a stage cannot detect moves to the layer that can,
rather than being dropped.

## Why a pack defect stops gate 4

Gate 4 is where a person reads the failed trials of real agent runs and rules
on each cause of a lost score with
[`rubrica rule`](../reference/cli.md#rubrica-rule): the agent was wrong
(`agent_error`), the task was wrong (`task_defect`), or the target pack was
wrong (`pack_defect`). The three rulings do three different things. An agent
error leaves the task as it is: a task that agents fail is what a benchmark is
for. A task ruled a task defect gets one fix (the next section), and is
removed when the fix fails or the task is ruled a task defect again. A pack
defect stops gate 4 until the pack is fixed with `rubrica repack` and every
stored trial is scored again with it.

The difference is where the error sits. A task defect is in one task: an
assertion that asks for something the brief does not support is wrong for
that task and for no other. A pack defect is in what every task is scored
with. The pack's parser turns every output into records, and its
`target.json` sets every validity rule. A parser that drops a field, or a rule
that charges for a valid output, takes score from every trial whose output
passes through it, the trials that no one has ruled on yet among them.

So one task's fix cannot correct a pack defect: the task is not where the
error is, and a fixed task would still be scored by the same pack. Removing
tasks one by one would hide it. Each task that showed the defect would leave
the run, the tasks left would still be scored by the same pack, and the
benchmark would look clean because its evidence had gone, not because its
scorer was right. The cases it lost would follow the pack's errors, not the
target's. So gate 4 holds: `check-refs` names the ruling until the trials are
scored with a pack that has changed since the ruling. After that re-score, a
cause that the new pack no longer finds is history. A cause that it still
finds must be ruled again, because the ruling was made on a pack that is gone,
and a person must look at the cause as the new pack gives it.

## Why a task defect gets one fix, held to the defect

A task defect is in one assertion of one task, so removing the task would lose
the assertions in it that were right. A task ruled a task defect gets one fix
instead: the task is changed where the ruling says it is wrong, and nowhere
else. A person can still rule a task defect with `--remove`, which removes the
task with no fix. Four choices hold the fix to the defect.

**The seed is the task's evidence.** The trials at gate 4 are real agent runs
that answered the task's input, which `emit` renders from the seed. A fixed
task is scored against those same trials: smoke scores the runs already
imported, and no new run is made. A changed seed would leave the runs
answering an input the task no longer has, and each score would be one that no
run earned. So the fix keeps `seed.json` byte for byte. `rubrica fix-start`
keeps a byte copy of the instance under `07-fixes/<scenario-id>/before/`, and
the check compares bytes, not meaning: a seed that parses the same but has
other bytes fails too.

**The ruling names the assertions.** A task defect is ruled on an assertion
cause, `assertion:<id>`: a person read the failed trials and found that the
assertion asks for something wrong. That is all the ruling says is wrong. So
the fix may change or remove only the assertions its rulings name, with their
weights, and adds nothing. The references and `rationale.md` may change, and
`calibrate` checks the references again. Every other assertion stays as it
was, so the task's other causes come back the same when the trials are scored
again, and their rulings stand.

**A code check keeps the fix to them.** `rb-instantiate` makes the fix, and a
model told to change one assertion can change two, or rewrite the seed it was
told to keep. Nothing later would show it: the fixed task would be scored
against runs that answered another task, and the scores would be wrong in a
way that no finding names. So
[`rubrica fix-check`](../reference/cli.md#rubrica-fix-check) holds the fix to
the copy, in code: the seed's bytes, the task's other fields, no assertion
added, each assertion the rulings do not name equal and in its place, each
named one changed or removed unless its cause was gone when the fix started,
and no finding of `validate` or `check-refs` on the instance. A fix that fails
the check is put back as it was, and the task is removed. The check holds the
fix's shape only. Whether the new task is right is judged by the steps that
judge every task: `rb-challenge` judges it again, `calibrate` checks it, and
smoke scores the runs against it. "A task defect gets one fix, held only by
its shape" in [`docs/design/limitations.md`](limitations.md) says what the
check does not prove.

**One fix, because a second would fit the task to the runs.** The fix is made
after a person has read how the runs failed. A task that could be changed
again after each new score could be changed until the stored runs pass it. It
would then be fitted to those runs, and its score would say nothing about the
next agent. So the folder `07-fixes/<scenario-id>/` spends the one fix, and
the dispatch that makes it quotes the rulings and their causes, not the
agents' files. Its prompt keeps the member from reading those files; nothing
in its settings does ("A task defect gets one fix, held only by its shape" in
[`docs/design/limitations.md`](limitations.md)). A fixed task gets no
re-seed and no calibration repair: a `reject` or `re-seed` verdict, or a
calibration that fails, rejects it. A task defect ruled after the fix passed
removes the task. Removal cannot make a score wrong: the case leaves the
dataset, and each row that only the task covered becomes a `task_defect`
hole, which no later round closes, so the gap is reported and not hidden.
What it costs is the task.

## What has actually been observed

The pipeline has been run end to end, with a model dispatched at every stage,
against the two-capability toy world that this repository's fixtures are
built around. Separately, both negative refusal fixtures — one built around a
contradiction between inputs, one built around a genuine gap — have been
exercised against a live model, and in both cases the stage produced a
recorded decline rather than a guess. Those outputs are committed under
`tests/fixtures/<name>/recorded/`, so a refusal observed once does not have
to be taken on faith the next time this repository is read; it is a
regression test.

`tests/unit/test_refusal_fixtures.py` and
`tests/unit/test_refusals_live.py` are the assertions that hold those facts;
they will fail loudly if a fixture stops carrying the defect it was built to
exercise, or if a re-recorded dispatch stops declining where the earlier one
did. Most of the pipeline's skills also carry an `exercise.md` beside their
`SKILL.md`, recording what one measured dispatch actually did — not a
reasoned estimate of what it should do. The prompt passes of the `triage-*`
family are the exception and have none, and so are those of the `reconcile-*`
family except `rb-reconcile-capabilities`, `rb-reconcile-outcomes` and
`rb-reconcile-goals`, which [`docs/design/limitations.md`](limitations.md)
records as a gap in the evidence rather than something this document should
explain away.

## What is not yet known

One exercise is one sample. A prompt that refused correctly once, or produced a
sound world model once, has not thereby been shown to do so reliably —
`diff-runs` exists specifically to measure whether two runs over the same inputs
land on the same judgment, and that measurement has not been taken at scale. The
prompt stages this document's reasoning is built around — extract through emit —
have been run against a real target system, the epic-creator skill, in two
parts: an earlier run took it from extract through `rb-reconcile-services`, and
the epic-creator artifact run kept four of those stages, extract,
`rb-reconcile-subjects`, `rb-reconcile-contradict` and `rb-reconcile-services`,
and ran again the five reconcile passes between the last two, then every stage
after `rb-reconcile-services` up to `emit`, from `rb-propose` on for the first
time. `emit` then refused to compile an artifact test, so no suite was emitted,
and `smoke` has never run against it. That run is recorded in the `exercise.md` of
`rb-orchestrate` and of each stage whose skill the artifact bindings changed,
and `rb-orchestrate`'s says which stages it kept. What changes when the inputs
are large, messy, and genuinely contradictory in ways nobody constructed on
purpose is open. [`docs/design/limitations.md`](limitations.md) is the record of
what is known not to work yet, including the design questions that were raised
and deliberately parked rather than resolved — read it before treating an
absence of a finding as evidence that a corner of the pipeline works.
