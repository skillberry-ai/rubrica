# Known limitations

Read this before you propose a fix.

Most things that look like new bugs in this repository have already been found,
argued about, and **ruled on**. Every entry below is one of those: something
that is genuinely wrong, or genuinely missing, and was left that way on
purpose. Two fix rounds have already been spent re-litigating an item that was
sitting in a parked list nobody could find, which is the entire reason this
file exists.

Each entry states three things:

1. **what is wrong** — precisely enough to recognise it in the code;
2. **why it matters** — what a reader or a stage gets wrong because of it;
3. **why it is parked** — the reasoning, not just the verdict.

The third part is the one that earns its space. A ruling without its reasoning
cannot be responsibly re-opened when circumstances change, and several of these
*should* be re-opened — some are waiting on a design decision, some on a second
measurement, one on nothing more than somebody deciding it is worth the churn.
So this is not a list of things you may not touch. It is a list of things you
may not touch *without engaging the argument that parked them*.

Three conventions, so you can read an entry quickly:

- **Measured** means somebody ran it and watched the result. **Reasoned** means
  nobody has. Where an entry says a thing was measured, that is a claim about
  history, not a guess.
- Where an entry says a defect is *unreachable through the pipeline*, it means
  producing it requires a hand-authored or tampered artifact. That lowers its
  priority; it does not close it, because a defect that was equally unreachable
  has been fixed here before.
- Absence of a finding is not evidence a corner works. Several entries below
  are exactly the gap between "no gate objected" and "this is right."

Related reading:
[`docs/concepts/pipeline.md`](../concepts/pipeline.md) for the stages,
[`docs/concepts/artifact-contract.md`](../concepts/artifact-contract.md) for
the rule most of these limitations are about,
[`docs/reference/artifacts.md`](../reference/artifacts.md) for what each
artifact carries, and [`docs/design/rationale.md`](rationale.md) for why the
pipeline is shaped this way at all.

---

## Before you raise a finding against a stage's output

The first three are the ones most often reported as new bugs. Before writing any
finding in this group, **check what the stage's `reads` actually gives it.** A
finding that requires knowledge outside the contract is a finding against the
*contract or the fixture*, never against the prompt. That mistake is what cost
this project the two fix rounds mentioned above: a stage was blamed for not
knowing a fact that lived only in a claims file it is forbidden to read, and one
`grep` would have settled it before the first round instead of after the third.
The mirror question, for a `reads` addition you are about to propose: does a
deterministic gate already enforce the property? If so, the requirement belongs
to the gate.

### The isolation rule is enforceable on artifacts inside a run, and unenforceable on everything else a subagent can reach

**This is the weakest link in the design.**

A fan-out member that read a sibling's slice produces a **byte-identical
artifact** to one that did not. There is nothing in the output to check. No
schema, no `check-refs`, no digest and no hash comparison can distinguish the
two cases, because the violation happens in the reading, not in the writing.

Two read violations have been observed. An `rb-extract` member read *both*
sibling input files while checking how locators are formatted; an
`rb-reconcile` member consulted a *different fixture* entirely, outside its
declared `reads`. In both cases the resulting artifact was correct and was
independently verified, so nothing downstream was harmed — and in both cases
the only reason anybody knows it happened is that **the subagent volunteered it
in a report nobody obliged it to write.** That is luck, not an instrument.

The exposure is therefore not "another scenario's slice." It is anything on the
filesystem the dispatched process can open. (One *write* outside a run has also
been observed, when the dispatch harness's permission allow list carried a bare
`Write` grant and a stage used it to drop a scratch script in the repository
root. That grant is now derived from the dispatched stage's own `writes` contract
— narrower than the run directory it was first scoped to, which a later dispatch
also used, writing a scratch helper *inside* the run root where nothing reacts to
it. Both scopings are pinned by tests. It is named here only because it is the
sharpest evidence for how wide the reachable surface is, and note what the
narrowing does not touch: `Read` is still the whole run, and this entry is about
reads.)

**How wide that surface is has now been measured rather than reasoned.** Three
dispatches on 2026-09-01, replicating `scripts/dispatch-stage.sh`'s own flags at
Claude Code 2.1.252:

| Operation | sandbox live | `bwrap` cannot engage | no sandbox block |
|---|---|---|---|
| Bash `ls`, `find` | ok | blocked | **ok** |
| Bash `rubrica --help` | ok | blocked | ok |
| Bash `python3 -c open('decisions.md')` | blocked, `Errno 13` | blocked | blocked, needs approval |
| `Read` on a directory | `EISDIR` | `EISDIR` | `EISDIR` |
| `Read` on a claims file | ok | ok | ok |

Two things in that table matter for this entry. `permissions.allow` grants
`Bash(rubrica *)` and nothing else, and `ls` ran anyway in the third column —
Claude Code auto-approves read-only commands, so **the Bash allow list is not the
bound it reads as**. And `autoAllowBashIfSandboxed: true`, which has sat
uncommented in the harness since it was written, auto-approves *any* sandboxed
Bash command in the first column. The exposure being "anything on the filesystem
the dispatched process can open" is therefore not a worst case; it is the normal
configuration.

What holds the answer key is the pair that did block: `permissions.deny` over the
file commands Claude Code parses out of a Bash line, and approval-gating for
arbitrary execution. The OS-level `denyRead` engaged here too (`Errno 13`), a
third data point for the two contradictory ones in the harness's own comment.

**One case of that surface was structural rather than incidental, and it is now
closed — which is why it is recorded here as history rather than as an open
exposure.** Measured on `run-20260911-120324`: an `rb-reconcile-entities` dispatch
read Claude Code's own tool-result spool under
`cc-config/projects/…/tool-results/` and the read *succeeded*, returning a sibling
`rb-reconcile-contradict` pass's resolution complete with its rationale. Not
adversarial and not prompted — the dispatch was hunting for its own earlier `jq`
output after a compaction and followed the spool path. `CLAUDE_CONFIG_DIR` was
`$RUBRICA_LAB/cc-config`, one directory shared by every dispatch of the lab, so 220
sessions' spools and transcripts — 121 MB, including 67 `rb-triage-audit` and 217
`rb-extract` sessions — sat inside the one directory each dispatch's own harness
must be able to read, under a prefix no rule denied. Gate 0 was the worst of it:
its argument is that the party which makes a judgment must not also ratify it, and
a later stage reading the audit's session is a route straight around that.

The fix is two properties, and neither suffices alone: the config dir is one
directory per dispatch *attempt* outside the lab, so a dispatch's own harness state
— the one directory it cannot be denied — holds nothing but its own session; and
the lab is denied in both settings scopes, which is what covers
`$RUBRICA_LAB/transcripts/*.jsonl`, the script's own stream-JSON of every prior
stage. Per attempt rather than per stage because a repair re-dispatch is handed its
gate's findings verbatim and nothing else, and one that could read attempt one's
session would have the reasoning behind them too.

**Two things about it stay open.** A sibling config dir created *after* a
dispatch's settings are written — a parallel fan-out member started later — is not
in that dispatch's enumerated deny list, so the enumeration is narrower than a
shared directory by 219 sessions rather than airtight; enumeration is what avoids
betting on whether a deny covering a dispatch's own config dir would break the
dispatch or be silently overridden by the harness's grant, which is not measured.
And the fix itself is **not** backed by a transcript: `tests/unit/test_dispatch_harness.py`
proves the rules are present in the settings file a dispatch is handed, which is
not the same as proving they bind. By this entry's own standard that makes the
containment claim an assumption until a dispatch is made against it.

**A stage dispatched as the orchestrator's subagent has none of that
narrowing.** When `rb-orchestrate` dispatches through the subagent tool rather
than `scripts/dispatch-stage.sh`, as it did throughout the epic-creator
artifact run because the script could not reach the model gateway from the
session's sandbox, the stage runs under the session's settings, whatever they
allow, and not under settings built from its own contract. Measured on that
run: 52 of its 84 `rb-instantiate` members read files under `src/rubrica/` or
in the target pack's code, and that stage's `reads` names neither
(`rb-instantiate/exercise.md`). Those reads were counted from the session's own
transcripts; whether `scripts/audit-reads.sh` reads a subagent's transcript has
not been measured. Members also wrote outside the run: `calibrate` verdicts in
the compute node's temporary directories, and two in a cache folder in the
operator's home directory, which the session's sandbox let them write; both
files stayed after the run until the operator deleted them. The other targets
they named outside the run, on shared storage, do not exist, so those writes
failed.

The only instrument that exists is a **transcript audit at dispatch time**:
`scripts/audit-reads.sh` extracts every path a dispatched stage actually
touched from the stream-JSON transcript `scripts/dispatch-stage.sh` writes, so
the list can be read against that stage's Contract `reads`. Run it — see
[`docs/guides/invoking-rubrica.md`](../guides/invoking-rubrica.md)
for where the transcript lands. A path outside the contract is graded Important,
not Minor.

Parked because the alternative is not a check — it is a different architecture.
Enforcing isolation mechanically means running each member in a container or a
filesystem namespace scoped to its slice, which changes how every stage is
dispatched and is a larger commitment than this experiment has made. Until
then: the rule is real, the audit is the enforcement, and **any claim that a
run "respected isolation" that is not backed by a transcript is an assumption**.

### The world model has no representation for a field's value domain

`capability.params` entries carry a name, a type and a `required` flag.
`entity.fields` entries carry a name and a type. Both are
`additionalProperties: false`, so there is nowhere to put a range, an
enumeration, a format, an example, or a real observed value.

**The consequence is the important part: every seed value in this pipeline is
synthetic by construction.** A concrete value anywhere downstream of the
reconcile passes — a ticket id in a seed, a queue name in an oracle — is a
*prescription* to `rb-instantiate` about the world it should build. It is never
an assertion about the target system, because no artifact in the run carries
the information that would make it one.

So **do not raise findings that require a stage to ground a value against the
claims.** That finding cannot be satisfied by any stage, because the domains
are not in the artifacts. `rb-instantiate`'s own prose says the values are its
to invent; the schema is why.

Parked rather than fixed because adding a value domain is a schema change with
a long tail: `rb-extract` would have to decide when an observed value is
evidence of a domain rather than a single sample, the reconcile passes would
have to reconcile two claims that disagree about a domain, and layer 2 would then be
able — and therefore obliged — to check seeds against it. That is a design
increment, not a patch. See
[`docs/concepts/glossary.md`](../concepts/glossary.md) under the world model
for the same point stated for a reader rather than a contributor.

### Seed conformance is one-directional

`refs._check_seed_conformance` checks seed→world: it computes
`set(collections) - set(entities)` and reports a seed collection that no
world-model entity declares. **Nothing anywhere runs world→seed.** No check
asks whether every entity the world model declares has a collection in the
seed, or whether that collection holds a single record.

Know what the check *does* reach before you write anything, because it is more
than the set difference above and less than it looks: inside a collection that is
present, every record is held to the entity's declared fields in both directions —
a missing declared field, an undeclared extra one, and a value whose type is not
the declared one are each a finding. So the hole is not "records are unchecked."
It is that presence itself is unchecked, and a check written against the records
lands where one already is.

Measured on the toy run: dropping `tickets` from `scn-empty`'s seed, and
separately keeping both of its collections present but empty, each leave
`validate --stage instantiate` **and** `check-refs` at exit 0 with zero
findings. Layer 1 catches only the fully degenerate `{"collections": {}}`, via
the seed schema's `minProperties: 1`.

The cases that *are* caught are caught by accident, which is the part worth
knowing. Dropping `comments` trips `inv-comment-count`, an invariant that
happens to count related records. Emptying `scn-open`'s seed trips
*reachability*, because its `value_equals` grounds in a pointer that has to
resolve. Neither accident is available for an absence-shaped scenario:
`scn-empty` and `scn-missing` ground `answer_excludes` at a pointer that must
resolve to *nothing*, so an emptied seed satisfies it — and those are precisely
the scenarios where an under-built world is most plausible.

There is a false docstring underneath this, and it is why the gap survived.
`invariants._records` returns `[]` for an absent collection, explaining that an
absent collection is "refs.py's finding to report" and that duplicating it
would double-count one defect. `refs.py` never reports it. Each half was
written believing the other half held it.

**Parked because it needs a design ruling before anyone writes code.**
`rb-instantiate` states only the one-directional rule — every collection must
be one some entity declares — so a *partial* seed may well be intended: a
scenario about one entity has no obvious duty to populate every other. What is
indefensible under any reading is "every declared collection present and
empty": a seed that satisfies the letter of conformance while containing no
world at all. The follow-up is real; what it is not is obvious, and guessing
the rule in code would be the wrong order.

### Layer 2 checks that an element *references* a resolvable claim, never that the claim *supports* it

`check-refs` will tell you that a world-model capability cites claim `clm-7`
and that `clm-7` exists. It will never tell you that `clm-7` has anything to do
with that capability.

Support is semantic, and this hole is load-bearing in the sense that things
have actually fallen through it: **two real defects lived under it in the
golden fixture itself** — the model answer every skill imitates.

Parked, and this one is a deliberate design position rather than a deferral: do
not invent a mechanical check for support. Any such check would have to encode a
judgment about whether a sentence backs a structural claim, which is the exact
judgment the experiment exists to observe a *prompt* making. A mechanical
approximation would either fire on correct citations or pass wrong ones, and in
both cases it would make the stage's judgment less observable rather than more.
Checking support is what the human gates are for — gate 1 in particular, where a
person reads the world model against the claims it cites.

### `rb-propose` is not held to the world model's declared entity set

A scenario declares `capability_refs`, and layer 2 checks each one against the
world model's capabilities. Nothing checks the *entities* a scenario's premise
requires, because a scenario has no field in which to declare them.

Measured, at cost. On a real run, `rb-propose` wrote scenarios requiring seeded
pipeline results, repository file content, cloud account records with a region
field, and monitoring downtime objects — none of them declared as entities.
`validate` and `check-refs` pass such a scenario without comment. The cost
lands two stages later, at `rb-instantiate`, which correctly refuses to
fabricate a world it was never told about: six refusals plus one rejection,
roughly five dollars, and seven of thirty-six scenarios lost.

Parked because the fix is a gate on a field that does not exist yet, so it is a
schema change plus a check plus a prompt change to `rb-propose`, in that order.
The refusals are the *designed* behaviour of the stage that receives the
problem — the pipeline reported an honest hole rather than inventing a world —
so this is a cost-and-latency defect rather than a correctness one, which is
what put it behind the correctness items.

### `rb-extract` may speculate in its report about the sibling it did not read

Three of five dispatches honoured the file boundary on reads and then
volunteered a guess about the unread sibling's contents in the report they
wrote back — "that lives only in `notes.md`", "presumably in the sibling
`api.json`". No file was opened and no claim was filed on any of it, so the
rule held where it is enforceable.

It matters because a guess about an unread sibling in a *report* is one step
from the same guess inside a *claim*, and a confabulated claim is
byte-identical to an extracted one — see the isolation entry above for why
that is not recoverable after the fact. The prompt currently binds the *claims* —
a claim of yours must never read as though you knew what a sibling artifact
says — and says nothing about the report.

Parked as prompt hardening rather than dismissed: nothing was harmed in the
observed cases, and the one-sentence extension to cover the report is a change
to a prompt whose predicates are measured, so it goes with the next deliberate
re-record of that skill rather than as a drive-by edit.

### The corroboration test never says what "independent" excludes

`rb-reconcile-contradict` asks whether "a second, independent claim" supports
one side of a contradiction — prose carried unchanged from the single-pass
`rb-reconcile` this observation was made against, so the gap came with it. Its worked example contributes exactly one claim per artifact,
so nothing in the text rules out counting **two claims from the same document**
as independent corroboration — which would make a self-contradicting document
look like two agreeing sources.

Settled empirically rather than pre-emptively, and the distinction matters:
the prose gap is real, and it did not mislead the model, which reasoned that
two such claims "cancel out rather than one confidently corroborating the
other" and named the pull it was resisting. That is recorded as **sufficient
for this model on this input** — weaker evidence than "the prompt says so", and
it must not be filed as the latter.

Parked because the one-line clarification is a hardening, not a fix, and
because tightening prose that a model already navigates correctly risks the
mirror failure this repository has also measured: a predicate pinned to a
phrase, broken by an innocuous reformat.

### `rb-emit`'s `reads` is over-broad by the skill's own stated criterion

`rb-emit` declares `reads = ["scenarios", "verdict", "expected",
"world_model"]`, and its own first section justifies two of those four with a
rule stated as general: they are there "because a requirement of this skill
needs them, which is the only reason anything is ever in a `reads` list." By
that criterion the other two — `expected` and `world_model` — do not belong.
`rubrica emit` consumes them to compile a package; no requirement of *this
skill* opens either. Its Method steps read `emit`'s stdout, `02-scenarios.json`
and `05-verdicts/`, and its own enumeration of where every reported fact comes
from names those three and not these two.

The cost is not tidiness. `reads` is what a dispatched model is told it may
open, and a declared read it cannot tie to any step of its own Method invites
the plausible reading — open every oracle "to understand the compilation" —
which is one step from reviewing the suite instead of reporting it, the exact
move that skill's invariants forbid by name.

Parked rather than narrowed because the two names are also the truthful answer
to a different question the same section asks and answers well — *what will a
finding about a package name?* — so removing them would make one paragraph
wrong to make another right. The fix is a wording decision about what `reads`
means for a stage that only reports, and `check-skills` holds `reads` to the
artifact vocabulary rather than to the skill's Method, so no gate moves either
way.

### Two prompt statements are stronger or narrower than the rule they describe

`rb-score`'s survivor rule tells the stage to keep the scenario whose
`discriminating_fact` "pins its world down more tightly", and then claims the
surviving id is therefore "stable across two scorings of the same state." It is
not: tightness is a judgment, and the only part of that rule that delivers
determinism is the round tiebreak that follows it.

`rb-instantiate`'s self-check sorts a gate finding into *yours* or *a
sibling's* — "a finding whose path names another scenario's directory under
`04-instances/` is not yours" — and is silent on a third case: a finding
against a **shared frozen input**, which names neither instance directory.
Nothing tells the member to forward it, and the stated bar for success ("no
finding names a path inside your own instance directory") is satisfied while it
stands.

Parked together because both are one-sentence prose edits to skills whose
predicates are measured, and because the failure mode of fixing them carelessly
is documented: pinning a prompt sentence produces an assertion satisfiable by
unrelated content unless the assertion is scoped to the section that owns the
rule. They go with a deliberate re-record of those two skills.

### Two disagreeing claims filed under different subjects are never compared

`rb-reconcile-contradict` is a fan-out over `01-subjects.json`, one member per
subject, and a member sweeps only the claims its own subject names — "claims
outside your subject are not yours to sweep; a sibling member has them." So a
pair of claims that disagree and share no subject is compared by nobody, and the
sealed world model reaches gate 1 recording one contradiction fewer than the
corpus holds.

**Do not defend this with `survey`'s digest.** That is the analogy it invites and
the analogy is wrong, in kind rather than in degree. Triage's loss is a
*decision*: the catalogue lists every candidate, a decline names one and carries
a reason, `rb-triage` has a `digest_insufficient` disposition for the case where
it knows the digest was not enough to judge, and a human at gate 0 can overrule
any of it per candidate. A cross-subject pair is an **absence**. Nothing wrote
the pair down, so no reason attaches to it, no disposition covers it, and there
is nothing at gate 1 for a person to point at. An argument that treats the two
costs as interchangeable licenses the pair filter this design rejected, which is
why the difference is stated before the mitigation.

Why the cover is nevertheless the right shape, in the order the properties do
work:

- **It is total, and totality is mechanical.** `refs.check_subjects` reports
  every claim id in `01-claims/` that no subject covers, and says why — the
  cover must be total, or the contradiction sweep never compares that claim
  against anything. So the failure that survives is narrow: two claims each
  covered, and covered *apart*. "A claim nobody swept" is a finding.
- **Over-assignment is instructed, not merely permitted.** The subjects pass is
  told to assign a claim to every plausible subject where it is unsure, on the
  stated asymmetry that over-assignment costs a member a little re-reading while
  under-assignment costs a contradiction nobody will ever find.
  `subjects-0.1.json`'s own description records the same rule, where a reader of
  the schema rather than of the prompt will find it. A cover rather than a
  partition is what makes the mitigation a dial the pass can turn on exactly the
  claims it is least sure about.
- **It is on disk and legible to a human.** Every subject carries a
  schema-required `label`, and `rubrica gate-brief` reports at gate 1 how many
  subjects cover how many claims, how many subjects were swept, how many
  contradictions were recorded, and — whenever any were — the tally by
  resolution with `unresolved` first. A cover cut too fine is therefore a
  judgment a person can question before the world model is ratified.

The rejected alternative had none of those three. An earlier draft put a
deterministic step ahead of contradiction finding: group claims by
subject/kind/target in code and emit candidate contradiction *neighbourhoods*,
the way `dedupe-candidates` proposes pairs and never decides. Its unit is a
**pair**, so the population is of the order of n²/2 — around 174,000 at the claim
counts real runs here have produced — and only the pairs it proposed would exist
on disk. Nothing enumerates the pairs it did not propose, the prompt downstream
cannot know what it was not shown, and a human has nothing to overrule.

The decisive cost is **attribution**, and it compounds with triage rather than
sitting beside it. A thin contradiction set has four candidate explanations
today: the corpus genuinely lacks disagreement; triage declined the wrong inputs;
extract missed the claims; the sweep under-recorded. A pair filter adds a fifth —
the pair was never proposed — and the fifth is indistinguishable from the first
and the fourth. Two unattributable losses in series is much worse than one,
because a thin result can no longer be traced to a stage, and for a project whose
value is falsifiability that is a bad trade for a gateway timer.

Parked as bounded rather than closed. The residue is real, and its only
instruments are the subject-size judgment the subjects pass makes and the human
reading the cover at gate 1. Note the shape any fix would have to take: something
that compares across subjects at least once, which costs another dispatch holding
every claim — the shape the pass split exists to avoid — and not a filter that
decides for the pass. If you are about to propose one, engage the attribution
argument above rather than the throughput one.

### `rb-reconcile-gaps`' read coverage cannot be forced by any output shape

The reconcile passes that own a claim kind each carry an `inputs_seen`
accounting whose `own_kind_total` is recomputed from `01-claims/`, so a wrong
count is a finding against the pass that wrote it (the `own_kind_total` entry
further down this section records how far short of forcing a read that falls --
named rather than pointed at, because inserting an entry between the two once
left this reference aimed at something that records neither). `rb-reconcile-gaps` has no such
accounting and cannot be given one: `refs.PASS_OWN_KINDS` gives it no claim kind
at all — the kinds `claims-0.1.json` defines partition onto the passes that own
one — and a gap is an assertion about what no input **contains**. A
pass that read three of twenty-three claims files can write a well-formed,
entirely plausible gap about the other twenty's silence, and every mechanical
check will pass — the gap resolves, its `blocks` list is a legal subset of stage
names, and its `claims` cite ids that exist.

What it did gain is a required `claims` array on `$defs/gap`, so the evidence
that an absence *matters* is resolvable rather than sitting in prose. That closes
a self-contradicting gate-1 brief, and the case is worth stating with its ids
because the tree cannot hold it: `runs/` is gitignored. Quoted from [the
read-coverage variance](findings.md#the-read-coverage-variance), which is where
run 1's figures survive at all — on `run-20260823-112746` its brief reported
`trajectories2-json-14: 0/19 claims cited (0%)` while
`gap-search-tool-error-response`, in the same brief, rested its `unknown` on
`clm-trajectories2-json-14-019`. The directory that survives holds run 2's
re-seal — its utilisation recomputes to run 2's 146/434, and that artifact's row
to 5/19 — so it corroborates the gap's half rather than the pairing: the gap
still names that claim id in prose, no `claims` array anywhere in the document
holds it, and three further claim ids sit the same way under two more gaps.
Closing that says nothing about read coverage.

**Why it is parked rather than fixed:** every candidate fix asserts something the
pass cannot know. A "claims considered" count would be a self-report, which is
prose about its own compliance — the shape `objective_review` is already recorded
here for. Requiring a gap per uncited claim would manufacture gaps, which is the
confabulation every refusal-conditions section in this family exists to prevent.
The honest instrument is the transcript: `scripts/audit-reads.sh` over a real
dispatch, which is the same answer the isolation rule at the top of this file
gets, and for the same reason.

What this means for you: **a gap is the one world-model element whose evidence of
diligence is entirely outside the artifact.** If a run's gaps look thin, read the
transcript rather than the gaps.

### A missing input is a refusal for every reconcile pass, and never a gap

**Specified when [the gap about the run](findings.md#the-gap-about-the-run) was
closed, and recorded here because the read-coverage entry above is where a
reader looking for the boundary will land.** Nothing used to pick between a
refusal and a gap for the case "an input my contract names is not on disk."
Measured on `run-20260907-065440` (tau2-retail), where six B3 singleton passes
were dispatched concurrently by mistake, each ahead of an input that was not yet
on disk: `rb-reconcile-outcomes` and `rb-reconcile-entities` refused, naming the
missing `01-capabilities.json`; `rb-reconcile-gaps` recorded
`gap-prior-pass-partials-absent` with `subject: pipeline:` and six stages in
`blocks`, which is the orchestrator's blocking-halt trigger, and the run
stopped.

The gaps pass was not confabulating and had not misread its skill. Its §5 said a
defect the audit finds in an earlier pass's artifact is recorded as a gap, and an
absent artifact is a defect by any reading; §3 step 1 told it never to name
`blocks` narrowly, and it did not. The gap was also **true when it was written** —
the partials really were absent — and false by the time a human could read it,
because the passes writing them were still running. That last property is what no
check layer reaches: the assertion is prose about the filesystem, `check-refs` has
nothing to compare it against, and the `blocks` entries are real stage names.

**The rule now stated in prose, and the reasoning behind it.** A `gaps` entry is
about the *target*, never about the run that studied it — and the rule is over
what a gap asserts **`unknown`**, not over `subject`. That distinction is not
decoration, and the first draft of this entry got it wrong: it said a wrong
earlier artifact "has a target subject", which §3 step 3 does not say. That step
requires an audit gap's `subject` to name **the artifact and element** it found
wrong, so a ruling pinned to `subject` alone contradicts the procedure the pass
executes, and the pass would then be holding two inconsistent instructions with
the procedural one likely to win — which is the shape of the original bug, not a
fix for it. Located on `unknown` instead, both hold: an earlier artifact that is
**wrong** — a capability its claims do not establish — leaves *target* knowledge
unreliable, so it stays gap-able and may name the artifact and element that got it
wrong, which is the audit's whole purpose. An earlier artifact that is **absent**
leaves no target knowledge unknown at all; it leaves the run unfinished. A gap
recording one therefore files a fact about the pipeline's own sequencing in the
collection a human reads for what is unknown about the target, and there is no
input anybody could supply to close it.

The `rb-reconcile-gaps` audit condition is split in two on that line in **both**
sections — §3 step 3 records what it finds *wrong*, and §5 routes an absent
partial to the refusal — because §5 is the exception list and §3 is the procedure,
and an undifferentiated "record what you find as a gap" in §3 is the sentence the
measured run actually obeyed. Every pass in the family now carries the same
missing-input refusal, worded identically;
`tests/unit/test_skills_reconcile_family.py` holds the byte-identity, since a
SKILL.md has no include mechanism and identical copies are the only enforceable
form of "the rule lives in one place."

**What was ruled against, and why it is not parked but rejected.** A third
remedy was proposed when the defect was first written up: forbid `blocks` on a
gap with no target subject as a schema constraint. `subject` is prose, so no schema can tell a target subject from
`pipeline:`; a check that tried would be deciding whether a subject *is about* the
target, which is the semantic judgment the layer-2 entry near the top of this
file rules out for exactly this reason. The prose ruling plus the uniform refusal is the
enforceable part, and it is prompt-level: it buys a probability, not a guarantee.

What this means for you: **if a run halts on a gap whose `unknown` is a fact
about this run rather than about the target — a step that has not happened yet,
most often — the finding is against this rule rather than against the gap.**
`subject` is not the tell, and reaching for it is the residue this entry has
twice had to have corrected out of it: an audit gap's `subject` legitimately names an artifact
and element, so a rule read off `subject` flags the very gaps §3 step 3 exists
to produce. Re-dispatch the pass once its inputs exist; do not look for a gate
that should have caught it, because none can.

### `own_kind_total` is recomputable, so a skimming pass can state a right one without reading the file

The `inputs_seen` accounting added to close [the read-coverage
variance](findings.md#the-read-coverage-variance) was specified as a **forcing
function**: `own_kind_total` was to be the one figure a pass could not state for
a claims file it never opened. It is not, and three shipped routes give a right
number without a read.

- **Zero is the honest answer for most pairs.** Each pass owns one or two of the
  seven kinds `claims-0.1.json` defines, so on a real corpus most (pass, artifact)
  pairs hold nothing of the pass's kinds and `0/0/0` is the correct row.
  `tests/unit/test_toy_split.py::test_the_derived_rows_match_a_hand_written_table`
  is the table to read: every pair whose artifact holds none of that pass's kinds
  is all-zero there, and a pass that opened nothing and wrote all-zero rows would
  match those rows exactly.
- **The checker hands the pass the numbers, inside its own dispatch.**
  `refs.check_input_dispositions` reports `declared own_kind_total=0 for notes-md
  but 01-claims/ holds 5 claim(s) of actor, goal` — measured wording — and every
  owning skill's §4 tail instructs the pass to run `rubrica check-refs` and repair
  until it exits clean. So a wrong count converges to a right one through the
  finding message rather than through a read.
- **A mechanical count yields it.** Measured on a sealed toy run,
  `grep -c '"kind": "actor"' 01-claims/*.json` and the same for `goal` return 1
  and 4 for `notes-md.json`, against the goals pass's declared `own_kind_total` of
  5. No claim was read.

Every owning pass's §5 refusal conditions already concede this in the words "a row
you filled in without opening the file is indistinguishable, in the artifact, from
one you filled in after reading it" — stated without a count on purpose, because it
said "the four skills" until `rb-reconcile-services` made it five and the next pass
to own a claim kind would make it six. So the design ships the concession and the
overclaim together; `docs/reference/artifacts.md` and
`refs.check_input_dispositions`' docstring have been corrected to say
*recomputable* rather than unforgeable.

**What the instrument does deliver is visibility, not forcing.** `cited` is
recomputed from the pass's own citations, so it cannot be inflated: a pass that
cited nothing cannot report having cited something. Layer 1 forces every world-model
element to carry a non-empty `claims` array, so a pass cannot produce elements
without citing real claims either. A skimming pass therefore converges, through
its own repair round, on an artifact stating its true low rate — a drop row per
input, each carrying the `note` layer 1 requires of a non-zero `dropped` — and
`gate-brief --gate 1` prints exactly those beside the pass's own-kind rate. That
is enough for a human at gate 1 to see a skimmed run and not enough for any exit
code to refuse one, which is the same division `check_claim_utilisation` draws for
the threshold it declines to enforce.

Parked rather than fixed for the reason the read-coverage entry above gives for
`rb-reconcile-gaps` — named, not pointed at, for the reason that entry's own
forward reference now gives: every candidate fix is a self-report. The honest instrument for whether a file was
opened is the transcript — `scripts/audit-reads.sh` over a real dispatch.

### Some gaps are written for rubrica's own reviewer, and the page the owner reads ships them verbatim

A gap's `unknown` is prose `rb-reconcile-gaps` composes freely, and on a real run
some of it is addressed to us rather than to the system's owner. Measured while
rendering three real runs for the owner-facing page: on `run-20260826-090456`, 6 of
the 18 questions read that way — two of the six are "This gap is already resolved by
`ctr-aap2-agent-003` … Recorded here only because …" and "For every capability in
`01-capabilities.json` whose `outcome_classes` includes an 'error' class …". The
reader-facing page selects `unknown` verbatim, so all six reach it, naming rubrica's
artifacts and its claim and contradiction ids to a reader who has never seen either.

They are not wrong as gaps. They are correct output aimed at the wrong reader, and
the page's whole question is "does this accurately describe your system?" — which a
question about `01-capabilities.json` cannot be answered against. Everything else on
that page relabels or drops our vocabulary for exactly this reason: input kinds are
relabelled, a marker never names the artifact behind it, and the one id the renderer
chooses to print is labelled `(our reference: …)` so the owner can tell whose word it
is. A gap written for us defeats all three, and no gate objects: the gap resolves,
its `claims` cite ids that exist, and nothing mechanical can see who a sentence is
addressed to.

**Why it is parked rather than fixed:** the fix cannot live in the renderer. Filtering
there is either paraphrasing prose a stage wrote — the one thing that page must never
do, because a sentence we composed and presented as our description of the owner's
system is a fabrication in the way an invented quote is — or dropping a question on a
mechanical proxy such as "mentions one of our filenames", which drops genuine
questions: an owner-facing gap may legitimately quote a corpus filename, and what
separates these six from the rest is who they address. That is semantics, and
inventing a mechanical check for a semantic property is what this project declines to
do wherever else the same shape appears. So the fix belongs to `rb-reconcile-gaps`'
prompt — a gap's `unknown` should be a question whose answer can come from outside
the pipeline — and it is that skill's change to make, not the reader's.

What this means for you: **read a run's gaps before that page is sent.** They are the
one section whose prose was never written with the recipient in mind.

### "We went with X" identifies nothing when both sides of a disagreement were read from the same file

`target_brief._taken` renders a resolved contradiction as `We went with ` plus the
files the chosen side's claims were read from. When the two sides were read from the
*same* file, that sentence names that file for both sides, so it tells the reader
which document we trusted and not which of the two readings we took — the thing the
sentence exists to say. Measured on `run-20260826-090456`: 4 of its 41
contradictions — `cost-tools-001` and `ctr-aap2-agent-006`, whose sides are two
readings of one file, plus `runtime-traces-001` and `runtime-traces-002`, whose sides
are two *slices* of one capture (`#/0` against `#/1`, `#/20` against `#/26`).

The last two are this shape's count going **up** by a fix, and the trade is worth
knowing: `_taken` used to print the slice path, which named a file the owner cannot
open. It now names the container, which they can — and which is the same container on
both sides. A sentence that is uninformative is the better of the two defects, but it
is still one, and 2 of 41 is the number to compare against anything measured before
`_file_and_piece` existed.

It is **uninformative rather than false.** We did go with the claims in that file,
the two sides are printed piece by piece immediately above the sentence with their
quotes intact, and a reader who reads the section rather than the line can still see
which reading won. What they cannot do is skim to the resolution line and learn it.

**Why it is parked rather than fixed:** every wording reachable from where the
sentence is composed is worse than the one that ships. `target_brief.py` builds
`Dispute`, and the two sides are labelled "One side" and "The other side" by the
renderer — the builder does not know those strings, and teaching it them would put a
sentence about the renderer's layout inside the module that must stay layout-free, in
a feature whose split into reader and renderer is the reason either half is testable.
Naming the claim ids instead prints our vocabulary at a reader the rest of the page
relabels it for. Dropping the sentence replaces one that names a real file with none
at all, and `_BOTH_POSSIBLE` ("We are treating both as possible.") is the wrong
register because we *did* choose. The fix would have to be a wording nobody has
found, not a change to what the code knows.

### Every directory a fan-out writes into is created by a member's `Write`, and until 2026-08-23 nothing told the member so

Of a run's directories, `grep -rn mkdir src/rubrica/` creates `run.root`,
`inputs_dir`, `slices_dir` and `review_dir` — and the property that matters is
not the count but that **not one of them is a fan-out's output directory.** Re-run
the grep rather than trusting a number here: this entry said "exactly three" when
it was written, `review_dir` made it four, and the next code stage to mint a
directory of its own will make it five without changing anything below. Every other one exists only as a
side effect of a dispatched member's `Write`, which creates parents — `01-claims/`,
`03-coverage/`, `04-instances/`, `05-verdicts/`, and, in the staged families,
`00-dispositions/` and `01-contradictions/`. That is a consistent design, and
`validate.py` states it plainly for one of them: "a directory that does not exist
until the first member has written to it". The sentence sits in a module no
member reads, and every `SKILL.md` was silent on it.

**Measured 2026-08-23, on a reservation-service run of the staged-triage
family.** An `rb-triage-rule` member dispatched into a run whose
`00-dispositions/` did not exist spent roughly seven turns and one
`dangerouslyDisableSandbox` escalation attempt trying to `mkdir` it, then named
`Write` as the way round. `mkdir` is not on the dispatch's Bash allowlist —
`scripts/dispatch-stage.sh` allows `rubrica *` and nothing else — so under
`claude -p` the command lands on an approval prompt that cannot be answered. The
dispatch was killed during the stall that followed, so whether it would have
recovered on its next turn is **not** known; what was measured is turns, budget
and an escalation attempt, not a dead run.

Of them all, `00-dispositions/` is where the wrong inference is most inviting:
`triage-slices` mkdirs `00-slices/` — the shard the member has just read — one
line above the fan-out that writes the sibling directory nothing mkdirs.
`01-contradictions/` is the same shape one family down, and its member reads a
*directory* (`01-claims/`) rather than a file, so directories-already-exist is
its ambient experience too. That second exposure is reasoned, not measured: no
`rb-reconcile-contradict` dispatch has ever run, and no run in `runs/` has ever
held either directory.

**The fix is a paragraph in each affected Output section, and the reason it is
not code is measured.** The cheaper-looking alternative — one line beside the
existing mkdir in `slices.py` — buys the triage family a directory and costs
`check-refs` a signal. All three checkers over these fan-outs key on `.is_dir()`
to tell "fan-out not started" from "fan-out in progress"
(`refs.check_disposition_parts`, `refs.check_triage_audit`,
`refs.check_contradiction_parts`). On the toy run, pre-creating
`00-dispositions/` turns `check-refs` from 0 findings to 1 (`slice s01 has no
disposition part on disk`); pre-creating `01-contradictions/` turns 0 into 6, one
per subject, and a real run has far more subjects than slices. It would also
falsify `refs.py`'s own comment that an absent `dispositions_dir` at the audit
check "means a hand-assembled or manufactured audit artifact rather than a
mid-fan-out one". And it has no counterpart for the reconcile family in any case:
the pass above `reconcile-contradict` is itself a prompt pass, so there is no
code pass to hang the mkdir on nearer than `intake`, three stages earlier.

**Parked because only the prose half is enforceable, and it is the weaker half.**
`tests/unit/test_skills_output_dirs.py` pins both directions of the statement —
that the directory really is absent at the checkpoint before its writer, and that
each skill's Output section keeps the rule in one paragraph naming `mkdir`, the
directory and `Write`. Neither predicate can reach the thing that actually
failed: whether a dispatched member *reads and obeys* the paragraph. That is what
an `exercise.md` would show, and neither staged family's fan-out has one. Until
one exists, "the prose fixes it" is a reasonable expectation and not an
observation.

One narrower thing this does not park: **widening the Bash allowlist is not the
fix.** It would grant every dispatched stage broader shell access to solve a
problem `Write` already solves, against the isolation entry at the top of this
file, which records how wide the reachable surface already is.

**The ruling stands; the reason above understates it.** Measured 2026-09-01, the
allowlist is not what constrains a dispatch at all — read-only Bash is
auto-approved with no sandbox block present, and every Bash command is
auto-approved when one is (`autoAllowBashIfSandboxed`). So widening it would not
merely be wrong, it would change nothing. [The enumeration
deadlock](findings.md#the-enumeration-deadlock) was raised on the opposite
premise, that a barrier stage could not enumerate `01-claims/` because `ls` was
off the allowlist; `ls` runs in every configuration except one where `bwrap`
cannot engage and no Bash command runs at all. See the entry below.

### A dispatch has no `Glob` and no `Grep`, so Bash is a stage's only way to enumerate a directory

Measured 2026-09-01 at Claude Code 2.1.252: the `system` init event's tools array
carries neither, in a live sandbox, a broken one and no sandbox block alike. Both
are also missing from the parent session's toolset in this environment, so this
looks like a property of the build or its configuration rather than of the
dispatch settings. **The cause is not established, and that is the limitation** —
nothing here controls it, and a build that restored those tools would change what
every barrier stage can do without a line of this repository changing.

Two consequences are live now. Every barrier pass that reads a directory
(`claims_dir`, `contradictions_dir`, `dispositions_dir`) can only enumerate it
through Bash, which means through Claude Code's classification of `ls` and `find`
as read-only and auto-approvable — a behaviour no test here can pin and no
contract mentions. And two of the six arms in `scripts/audit-reads.sh`'s
file-tools filter cannot match, so an audit showing no `Glob` lines is arithmetic
rather than evidence.

**Parked with two mitigations rather than a fix, because the fix is not ours to
make.** `audit-reads.sh` now prints the toolset the dispatch was given, ahead of
the sections whose width depends on it, so the difference between "the stage used
no Glob" and "there was no Glob" is legible; `tests/unit/test_audit_reads.py`
holds the deleted-arms direction, requiring the audit to name a `Glob` event if
one ever appears. Neither can make a stage's enumeration route contractual. The
alternative that would — a `rubrica` subcommand printing the file list, reachable
through the existing `Bash(rubrica *)` grant — buys a guarantee against a
behaviour change nobody has observed, at the cost of new surface, and is not worth
it until one is.

### A capability that writes the target's output through a tool call can be bound either way

`rb-reconcile-capabilities` §3 step 3 gives a run with a pack two binding
rules: a capability that writes the target's output is bound to artifact
types, and a capability the agent reaches through a tool call keeps a tool
binding. A script the agent runs through `Bash` and that writes into the
output files meets both, and the step does not say which one wins. Measured
on the epic-creator artifact run: two such scripts got one binding of each
kind, and gate 1 let both stand (`rb-reconcile-capabilities/exercise.md` names
the pair).

This matters because the binding decides what a capability counts for. An
artifact binding puts its cells in the denominator and makes its scenarios
artifact scenarios, graded on the files the target writes. A tool binding on a
run whose `services` lists no tool makes every one of its cells `unreachable`.
So two dispatches over the same claims can give one run two denominators, and
no gate compares one capability's binding with another's.

Parked because which rule should win is a design ruling, not a wording fix.
Reasoned: the artifact rule tests what the script writes, which the pack can
grade, and the tool rule tests that the agent called it, which the pack cannot
see. Until somebody rules, gate 1 is where a human decides, as the operator
did on that run.

---

## Before you trust a number a run reports

### One exercise is one sample

Most of the pipeline's skills carry an `exercise.md` beside their `SKILL.md`,
each recording what **one** measured dispatch actually did. The prompt passes of
the `triage-*` family are the exception, and so are those of the `reconcile-*`
family except `rb-reconcile-capabilities`, `rb-reconcile-outcomes` and
`rb-reconcile-goals`. `rb-propose` and `rb-score` carry the record of a shape
those stages no longer have, and after it one run of the shape they have now;
the entries below say what each costs. An exercise record is the
only behavioural evidence this project has, and one sample is one sample: a
prompt that refused correctly once, or built a sound world model once, has not
thereby been shown to do so reliably.

**And one dispatch in three misdescribed its own method.** In the 2026-09-01
probe, the dispatch given a live sandbox was asked for a factual per-operation
report and returned `"glob 01-claims/*.json" -> ok` and `"grep schema_version" ->
ok`. Its actual tool calls were `ls 01-claims/*.json` and `grep -r` through Bash;
there is no `Glob` or `Grep` tool in a dispatch's toolset to have used. The other
two dispatches reported the absence correctly. So the failure is not that a model
cannot report its own actions, it is that a third of this sample did not — and
every `exercise.md` in this repository is such a report.

`rubrica diff-runs` exists for exactly this measurement — per-stage stability
across two runs — and the measurement has not been taken. The two real-target
runs that exist are incomparable by construction, because they read different
input sets, so their stage diffs localise differences rather than quantify
variance.

**"Nobody has yet run the same inputs twice and diffed the result" was this
entry's closing sentence, and it no longer holds for the `reconcile-*` family.**
[The read-coverage variance](findings.md#the-read-coverage-variance) was
measured by re-dispatching the passes that own a structured `claims` array over
a byte-identical run directory — `run-20260823-112746`, the reservation-service
corpus, 23 admitted inputs and 434 claims — same skill file, same model, same
effort, nothing appended to either dispatch. Read coverage of `01-claims/` came
out 3 of 23 files for one pass and 23 of 23 for another, and the entry below
records what that cost. The premise is what that measurement takes away, not the
ruling: it says nothing about `extract`, `propose`, `score`, `instantiate`,
`challenge` or the chain as a whole, none of which anyone has run twice over one
input set.

Parked on cost: a variance measurement means running the whole chain several
times over one input set, and each full run over a real target costs real money.
`sample-for-review` has the same shape for the human half — the tool ships, and
sampling a suite at a scale that would say something needs human hours nobody
has spent.

What this means for you: **a number in an exercise record is an observation, not
a rate.** If you are about to reason from one, say which run it came from.

### Two runs over the same inputs disagreed on claim count, and on which stages a gap blocks

The entry above says nobody has yet run the same inputs twice and diffed the
result. On 2026-08-16 that happened by accident, for one stage, and the answer is
worth writing down.

`run-20260816-172810` ran the `extract` fan-out twice over the same 31 admitted
inputs, `sonnet` at `medium` effort both times. Claim totals came out **639 and
then 546**, and the drop is concentrated in two inputs that the intervening
prompt change explicitly excludes:

| input | first run | second run |
|---|---|---|
| `tools-list-json` | 54 | 22 |
| `readme-md` | 42 | 30 |
| 27 trace inputs, combined | 493 | 453 |

`tools-list-json` is a static JSON schema file. Same model, same effort, same
input bytes, and one dispatch extracted 54 claims where the next extracted 22.
Not truncation: both reported `subtype: success` at about $0.46, far short of the
$2 ceiling, and `rubrica validate --stage extract` exited 0 over both sets.

Why this one hurts more than a count normally would: `tools-list-json` is the
input `rb-triage` ranked priority 1, on the grounds that it is "the only
candidate that declares what a tool returns" — and `rb-reconcile-outcomes` builds the
coverage denominator by reading those claims, so how many of them arrive bounds
the width of the test matrix downstream.

**The confound, stated plainly.** The prompt was not byte-identical between the
two runs: Method step 3 gained the capture-instant paragraph. That paragraph is
scoped to trace inputs, and both files above cite `/info/request_time` zero
times, so it is inapplicable to them rather than merely unused — but it was still
in the prompt they were dispatched with, and a longer prompt is not a neutral
change. So this is *evidence of large variance* and not a clean variance
measurement. A clean one needs the identical skill dispatched twice.

**What was not measured.** Whether the claim *content* diverged as much as the
count — no semantic diff of the two claim sets was taken, so 22 claims may say
most of what 54 said at lower granularity, or may not. `rubrica diff-runs` is
the tool for the stage-level form of this and was not run across the pair.

Parked for the same reason as the entry above: taking it properly means paying
for repeated fan-outs over a real corpus, and this one cost $21.69 per pass.

What this means for you: **a claim count is a property of a dispatch, not of an
input.** If a run's numbers look thin, that is not by itself evidence the input
was thin, and if they look rich, that is not evidence the extraction was
thorough. `src/rubrica/skills/rb-extract/exercise.md` round 4 records the
observation in full.

#### The same pair of runs moved a halt, which is worse

`rb-reconcile` was dispatched twice in that run, `opus` at `high` effort both
times, over claim sets differing only as described above. Both produced a clean
world model. They did not agree on which stages a gap blocks -- and `blocks` is
the field `rb-orchestrate` branches on at B4 to decide whether the pipeline
stops.

| first run | second run |
|---|---|
| `gap.place_reservation_failure_paths` -> `propose`, `challenge` | `gap-place-reservation-unknown-restaurant` -> `score` |
| `gap.tool_argument_validation` -> `propose`, `challenge` | `gap-search-tool-level-validation` -> `score` |
| `gap.llm_failure_visible_result` -> `propose` | `gap-deployed-llm-backend` -> `instantiate`, `score` |

The substantive unknown is the same in each row: `place_reservation`'s
non-success surface is unobserved, tool-level argument validation is unobserved,
the deployed chat model is undetermined. What moved is the stage each one is
declared to block. The first run halted `propose`; the second explicitly declined
to, on the stated grounds that "scenario design against all 7 capabilities'
described behaviour is possible, so claiming a halt would have been dishonest."
Both positions are defensible, which is the problem: nothing in the artifact
distinguishes a considered judgment here from a coin flip, and the reader of a
single run cannot tell which they have.

Neither run's `blocks` assignment is wrong, and no gate can see the difference --
`validate` and `check-refs` passed on both world models, because `blocks` is a
free enum of stage names and any subset of them is well-formed. The consequence
is asymmetric: claim-count variance costs coverage that a human at gate 1 might
notice, while `blocks` variance decides whether the run reaches gate 2 at all.

This also means an easy misattribution is available and was nearly made in the
run that found it: after a prompt fix aimed at a *different* gap, `propose` came
out unblocked, and the fix looked responsible. It was not. The fix closed
`gap.cancellation_aftermath`, which is attributable and confirmed; `propose`
cleared because a second dispatch of an unchanged prompt filed the same unknowns
against a different stage. **Before crediting a change with unblocking a stage,
check whether the gap closed or merely moved.**

What this means for you: **do not read a single run's `blocks` as the design's
verdict on what is answerable.** It is one dispatch's judgment about one claim
set, and B4 is strict enough that on a real corpus the question is usually which
stage halts rather than whether one does.

#### A later pair over the same inputs had no prompt confound, and disagreed on read coverage

The confound above — the prompt was not byte-identical between the two runs — is
absent from the pair that measured [the read-coverage
variance](findings.md#the-read-coverage-variance), which makes it the clean
measurement this entry says is still owed, for the `reconcile-*` family. On
`run-20260823-112746` the passes that own a structured `claims` array were
re-dispatched over a byte-identical run directory: same skill file, same model,
same effort, no appended findings and no prompt additions. What differed between
run 1 and run 2 was the dispatch.

Distinct `01-claims/*.json` files each pass opened, taken from the transcripts:

| pass | run 1 | run 2 |
|---|---|---|
| `rb-reconcile-capabilities` | 12 / 23 | 23 / 23 |
| `rb-reconcile-entities` | 10 / 23 | 13 / 23 |
| `rb-reconcile-goals` | 9 / 23 | 3 / 23 |

**The asymmetry is the finding rather than the spread.** One pass went to full
coverage, one improved a little, one got materially worse — and no systematic
cause can do that: a schema barrier, a permission block or a size cap could not
improve one pass and degrade another on identical bytes. Both dispatches reported
`subtype: success`, and `rubrica validate` exited 0 over both.

Re-sealing after run 2 with nothing else changed moved claim utilisation from
80/434 to 146/434 — 18.4% to 33.6% — and `refs.check_claim_utilisation` from
eleven findings to one. The world model's element counts were identical across the
pair: the same capabilities, entities, actors, goals, gaps and contradictions. So
the two runs are indistinguishable to any check that counts elements rather than
citations, and to a human reading counts at gate 1.

What identifies read coverage as the cause rather than a difference in citation
judgment is that the correlation is exact. In run 1, setting aside the
`invariant` claims that had nowhere to be cited at the time, claims in files the
citing passes read were cited 80 of 212 — about 38% — while claims in files they
never opened were cited **0 of 167**. Not lower. Zero.

Parked, and the reason is narrower than its parent's now that half the instrument
exists. What shipped is visibility, not variance: the passes that own a
claim kind carry an `inputs_seen` accounting, `refs.check_input_dispositions`
recomputes every number in it against `01-claims/` and `manifest.inputs`, and
`rubrica gate-brief --gate 1` renders read coverage per pass. That makes one
dispatch's coverage legible at the gate; it does not measure the spread across
two, and nobody has run the pair again with the accounting in place.

What this means for you: **a pass's citations are bounded by what it opened, and
per-input utilisation cannot tell you what that was.** It is an average over
every citing pass, so one diligent pass masks another's skipped file — which is
exactly how this survived a run before anybody looked.

### The agent-only scope rule is prompt-carried, and a wrong decline is permanent

**What is wrong.** `rb-triage-rule` declines anything that is not about the
agent's tools, skills or behaviour as `out_of_scope`, on every run, with or
without a `scope_note`. Nothing mechanical enforces it: no check can tell
plumbing from agent behaviour, and a file about plumbing may be the only place
the agent is described.

**Why it is parked.** A mechanical test would need a list of what counts as
plumbing, and that list is the judgment. A candidate declined here is gone for
good, since nothing after `intake` reads the corpus again.

**What to do.** Gate 0 is where a human reads the `out_of_scope` group in
`gate-brief` and overrides any decline that was wrong.

---

### No pass of the triage family carries an `exercise.md`, and what the stage it replaced produced is not in the repository

`rb-triage-objective`, `rb-triage-rule` and `rb-triage-audit` are the skills
without one. For them the explanation is that none has ever been dispatched,
which is the entry directly below this one. For the single `rb-triage` stage
this family replaced it was **not** that: that stage was dispatched at least
twice
against a real, non-toy target. One of those runs catalogued 351
candidates and admitted 130 of them, and its `decisions.md` records a genuine
human gate-0 ruling: an operator accepting the triage record with no
disposition overrides, accepting the risks named in all twelve of the
deficiencies triage had raised, and recording that one of them (breadth
supported at the persona level but not at the tool level) makes per-surface
pass rates from the resulting suite non-comparable. That is the richest single
piece of behavioural evidence this pipeline has produced.

**None of it is committed.** Run directories live under `runs/`, which is
gitignored, so those records exist on one machine and nowhere else. This
project's own rule is that an exercise record states what *happened*, and that
results belong in that file rather than only in a ledger somewhere else,
because ledgers get deleted. A gitignored run directory is a ledger with a
shorter life than most — and the skill those dispatches exercised has since been
deleted, so what survives of them is a catalogue and a ruling on one disk, plus
the numbers quoted in this file.

It matters more here than it would for another stage, because triage is what
holds **gate 0**, and gate 0 is different in kind from the other
three. Gates 1 through 3 review a judgment made from evidence already in the
run; a human overturning one of them corrects an inference. Gate 0 decides what
the run can ever know — nothing downstream of `intake` reads the corpus again,
so a candidate triage declines is gone as completely as if the corpus had never
contained it. The part of the pipeline with the least recoverable authority is
the one whose only real-world evidence is the most perishable.

Recorded here rather than quietly fixed because writing the record honestly
means transcribing a specific run's numbers, declines and gate ruling from a
machine that still has it, and an `exercise.md` assembled from reasoning
instead of transcription is worse than none at all — a reasoned number
presented as an observed one has corrupted this project's evidence once
already, and had to be retracted. So the obligation is a transcription job with
a named owner, not an edit anybody can make from the committed tree. And it is
no longer a transcription that would tell you about the code in this repository:
it is evidence about a stage that has been deleted, which is why the family that
replaced it owes its own dispatches separately.

### The staged triage family has never been dispatched, and everything measured about it is arithmetic

One prototype, four real catalogues, ten synthetic shapes, and **no dispatch.**

Every number the staged design was argued from is arithmetic over catalogues
that already existed. How many slices the 595KB / 351-candidate `parsec`
catalogue cuts into (11, largest 63KB, against 5 for appworld, 5 for tau2 and 7
for tau2 plus 200 trajectory files). How many distinct digest signatures a real
130-element trace capture carries (44). What the packer does to a synthetic
catalogue of 500 identical signatures, or 500 distinct ones, or one 200KB row
among 50 normal ones. Not one of those numbers is a model's output, and the
prototype that produced them was thrown away rather than shipped. No pass of the
family has been dispatched once, against the toy world or anything else.

**So the claim the whole design rests on is unmeasured.** The design says a
member dispatched over a 64KB shard produces a *better* record than one
dispatched over 595KB — better because the input fits, because the member can
attend to every candidate in it rather than to whatever survived compaction, and
because a bounded read cannot exhaust a budget before it writes. What is
actually established is much narrower: the single dispatch **did** die, twice
and in two different ways, and the slicer **does** produce shards a dispatch can
hold. That a dispatch which completes produces a better *judgment* than one
which died does not follow from either fact, and nothing in this repository has
measured it.

It is entirely possible for every pass to run clean and for the assembled record
to be worse than the monolithic stage's. Members ruling on scope from a slice
they cannot situate; an objective pass naming surfaces from directory names and
byte counts; an audit reasoning over parts whose candidates it never read; a
near-duplicate admitted twice because no member saw both. Each of those is an
entry in this file, each is a cost this design took on deliberately, and not one
of them has been observed in either direction. The gain is a hypothesis of the
same kind, and it is the one that justified the work.

The test suite cannot close this and is not the instrument for it. It proves the
partition is total and disjoint, that the shards match the plan, that the seal
refuses rather than half-assembles, and that each skill's prose says what its
contract says. What no test can reach is whether a dispatched model followed the
prompt — which is what the live exercises exist for. The obligation is therefore
one dispatch per pass against a real target, one `exercise.md` each stating what
happened rather than what should have happened, and the willingness to correct
every entry this design added to this file wherever the arithmetic guessed
wrong. Until that exists, the staged family is a well-tested hypothesis about
judgment and not a demonstrated improvement in it.

### The untriageable catalogue was closed on arithmetic, and the run that would confirm it has not happened

The death [the untriageable catalogue](findings.md#the-untriageable-catalogue)
reports is real, and it was observed over **three** dispatches on a 595KB /
351-candidate catalogue: two died during context compaction and one exhausted
its whole dollar budget. What closed the finding is not a run that survived it.
It is a partition whose shards measure small enough to hold, plus a
`catalogue_facts` block that takes the one remaining unbounded pass from 472,799
bytes to 51,792 on the tau2 catalogue the design was measured against — both
arithmetic over catalogues that already existed, which is the entry above this
one restated about a specific finding. The absolute figures move with the corpus
checkout and the ratio does not: a re-run during this change measured 480,399 to
52,542, 9.14x against the design's 9.13x.

The gap is narrow and worth naming precisely. That the objective pass's input
now fits one `Read` is measured and not in doubt. That a dispatch which *fits*
produces a better **judgment** than one that died is the claim the whole design
rests on, and it is the claim nothing here measures.

There is also a way for the untriageable catalogue to come back on the artifact
that closed it, and nothing would report it. A shard is bounded in bytes —
`DEFAULT_SLICE_BYTES` is 64KB against the harness's 256KB whole-file `Read`
refusal — and the plan is bounded only in *count*. The spec's own reason for
giving `excluded.entries` a byte budget was that what [the uncapped digest
names](findings.md#the-uncapped-digest-names) records is "a count cap without a
character bound", and the `catalogue_facts` block as a whole took the count
bound rather than the byte one: `max_candidates` limits how many
`candidate_bytes` entries there can be, and no check anywhere asserts that
`00-slices.json` fits one `Read`.

**What bounds the plan is the candidate count, and the dial to leave alone is
therefore `--max-candidates`.** The plan costs 116.9 to 118.6 bytes per
candidate across the two runs measured — 51,792 over 443 candidates on the
spec's tau2 run, 52,542 over 443 on the re-run, the count having held while the
catalogue itself grew — and that rate does not care what the corpus weighs, so
the arithmetic needs no linearity assumption about corpus shape. At the shipped
`DEFAULT_MAX_CANDIDATES = 500`, above which `survey` refuses outright, the plan
cannot exceed 58,500 to 59,300 bytes depending on that rate: **about 4.4x inside
the ceiling whatever the catalogue weighs.** Reaching the ceiling takes about
2,200 candidates at either density measured here, and the true figure moves
inversely with per-candidate cost — dominated by how long candidate ids and
paths are, so a corpus of short ids would push it higher and one of deep nested
paths lower. Raise `--max-candidates` into the low thousands and the
untriageable catalogue re-opens **on the plan**, with the objective pass
chunk-reading the artifact that exists to spare it exactly that, and no gate
between the change and the symptom.

`max_catalogue_bytes` is a second, indirect path to the same place, and only
indirect: it bounds the catalogue, which bounds the plan only through a
corpus-shape-dependent ratio between bytes and candidates. **That half is
extrapolated from the spec's measured ratio rather than measured** — the plan
was 10.95% of the catalogue on tau2, and treating that as linear is what a
different corpus shape would break — but taken at face value its 1MiB default
puts the plan near 112KB, about 2.28x inside the ceiling. That figure is
unreachable at shipped defaults and the two numbers do not contradict each
other: a 1MiB catalogue at tau2 density implies about 982 candidates, which the
count cap of 500 already refuses, so the count guard binds first and the byte
guard only ever matters once someone has raised `--max-candidates`. It is the
weaker guard of the two and should not be read as the operative one: a reader
who raises `--max-candidates` to 5,000 while carefully leaving
`--max-catalogue-bytes` alone has removed the bound that was actually holding.
The honest fix is a byte assertion on the plan itself; what exists is a count
cap and a rate.

Recorded rather than parked-with-a-fix because the fix for the main claim is a
dispatch, not a change: run the staged family against a parsec-class corpus and
write what happened into the passes' `exercise.md` files. Until then, a reader
who finds the untriageable catalogue closed should not infer that anyone watched
`00-triage.json` get written on the corpus that killed the monolith.

### The loop's stopping rule is blind to goal-coverage progress

`coverage-0.1.json` defines `progress` as exactly `new_cells_this_round` plus
`rounds_without_progress`, with `additionalProperties: false` — **there is no
goal term.**

Measured on a real run. Every remaining cell hole was `blocked_by_gap`, so
`new_cells_this_round` was structurally guaranteed to be 0 in every future
round: the loop was certain to halt however much goal coverage remained
closable. Round 2 tripled goal coverage and registered as zero progress. After
it, each of the nine uncovered goals was missing exactly one hop depth — always
the deepest — and `max_rounds` still permitted a third round. The suite shipped
at three of twelve goals as a direct result.

So `halted_no_progress` does not mean what its name says. It means "no new
cells."

Parked at the run level and owed at the schema level: that arithmetic is
`rb-score`'s to own, and the fix belongs in `coverage-0.1.json` rather than in
one run's control flow, so overriding it by hand in a live run was declined on
purpose. Either `progress` gains a goal term or `halted_no_progress` gets a
name that admits what it measures. Note the coupling before you touch
`max_rounds`: raising the round ceiling while `progress` stays blind to goal
coverage buys rounds the stopping rule will refuse to use.

### `max_scenarios` has no sizing heuristic, and the implied-size formula rests on one run

`max_scenarios` is a **blast-radius ceiling**, not a sizing decision: it is the
point past which nobody will read the output. It says nothing about whether a
given target's world model wants twelve scenarios or sixty. The default is 128,
which is a bound on damage; the number that would actually size a run is still
owed.

What is known: the floor for a real target is far above the toy world's, and
somewhere around fifty rather than the eight this project originally defaulted
to — a number set by instinct after a real run had to have its ceiling raised
by hand mid-flight. `rubrica gate-brief` reports an *implied* size at gates 1
and 2, derived in `sizing.py` from the world model's own denominator
(capability cells plus expected hop-depth slots, divided by a measured
acceptance rate). Nothing acts on it; it is a diagnostic a human reads in both
directions — implied size above the ceiling means the target wants splitting
across runs, and a suite that halts far below it is a signal that the stopping
rule gave up early.

Three caveats attach to that formula, and all three are why the heuristic is
still owed rather than chosen. The acceptance allowance (0.75) is **one run's
constant**, labelled as one rather than as a law. The denominator arithmetic
that validated the formula also comes from that single run, and a second target
could move it substantially. And there is an unresolved ruling inside the
denominator itself: whether internal-persona goals belong in it at all, given
that on the run in question three of twelve goals described one journey from
three vantage points and only the end-user goals were exercisable through the
target's actual interface. Settling that moves the gate-1 denominator by
roughly ten percent, so the formula should not be trusted to more precision
than that ruling.

Parked because a sizing heuristic derived from one target is a constant wearing
a formula's clothes. It needs a second real run before it is worth writing
down, and the ceiling holds in the meantime — which is what a ceiling is for.

### `max_rounds`' default is binding rather than protective

The default is 2. A guard is a number a healthy run never reaches; a parameter
is a number that decides the outcome. At 2 this is a parameter: a real run's
bound is often the round cap rather than its coverage, which is the same error
`max_scenarios` had when its default was 8. A ceiling nearer 6 would make it a
guard, and the loop would then stop on `converged` or `halted_no_progress` as
designed.

Parked and explicitly sequenced behind the entry above it: raising the ceiling
while `progress` is blind to goal coverage buys rounds `halted_no_progress`
will refuse to use, so the schema change comes first. Raising it also changes
the propose/score loop's cost profile, which is a deliberate decision rather
than a default worth flipping quietly. `rubrica set-limit` is how you raise it
for one run, with the reason recorded in `decisions.md`.

### A run with no drivable capability at all still spends its round budget, on goals alone

`rounds.closable_holes` narrows the capability half of the worklist to
`refs.drivable_cells`, and leaves the goal half unconditional — every goal the
world model declares is open on round 1 whatever the bindings say. So the
behaviour on a world model where *no* capability is drivable depends entirely on
whether it also declares a goal, and the two outcomes are nothing like each other.

**This shape stopped being rare when the drivable rule narrowed to service tools.** Before that, "nothing drivable"
meant "no capability declares a `binding.tool`". Since then a world model that
carries `services` counts a binding only when it names a tool listed there exactly,
and a target whose capabilities were bound mostly to HTTP routes and functions
lands here even though every capability declares a binding: on hermes
`run-20261110-150134`, 7 of 117 bindings named one of its 21 service tools. The
banner below distinguishes the two causes — "bound, but not to any tool in
services" against "declares no `binding.tool`" — because the remedies differ, and
it never says none declare one when they do. Everything else in this entry is
unchanged by the narrowing, including the ruling against a `check-refs` finding.
The measurement below was made on the older, unbound shape: **Measured, both directions, by running
`propose-batches` against a one-capability world model with the binding
removed:**

- with `goals: []` the worklist is empty, `propose-batches` prints `no closable
  holes: there is no propose round to dispatch` and exits 0 having written
  nothing. The loop stops.
- with one goal present it writes `02-batches/round-1.json` carrying that goal's
  hole ref and exits 0. **The loop continues, and every round of it proposes
  goal-only scenarios against no capability surface.**

Nothing mechanical stops the second shape, and the layers a reader would expect
to catch it each decline for their own reason — read off the schemas and the
checks, not measured through a dispatch. `scenarios-0.1.json` puts `minItems: 1`
on `capability_refs`, so every scenario must name a cell, and on this world model
every cell it can name is undrivable — but `refs._check_reachability` only
forbids an *instance* from exercising more than its scenario claimed, and never
requires the claimed cells to be exercised at all. `expected-0.1.json` puts no
`minItems` on `trajectory.operations`, and `emit` reports an unbound capability
only where an instance's `expected` actually names one, so an instance carrying
data-kind assertions and no operations clears every layer and emits. The coverage
document reports capability coverage as 0 of 0 rows at 0.0% —
`rounds._summarise` returns 0.0 rather than dividing by zero — with every
declared cell accounted for as a computed `unreachable` hole. And `rb-score`'s
Method step 9 defines `converged` as "every hole left is `unreachable`,
`out_of_scope`, or `blocked_by_gap` … whether or not the matrices read 100%", so a
run that covers its goals can converge on a suite that drives nothing.

The only thing standing between a run and that outcome is a human reading the
fenced banner `gate-brief --gate 1` prints when no capability is drivable. That is
deliberate rather than an oversight, and the alternative was built and taken back
out. **A `check-refs` finding at the seal was designed, implemented in `ae1b74e`,
and reverted in `11a6c25`.** This is the live account of why it is not there, so
that its absence is not read as an oversight and re-proposed — and it is the
account to trust over the one in `11a6c25`'s own message, which asserts the halt
described below indicatively. That message is a record and stays as written; the
hedge here is the correction to it. **The finding** miscategorised its own
condition: a `1` from `check-refs` tells `rb-orchestrate` "a repairable stage
defect, spend the one repair attempt", and no re-dispatch can add a binding at
all — `rb-reconcile-capabilities`' section 5 tells the pass to leave `binding`
off rather than guess a tool name, so the pass did the right thing and nothing
downstream can supply one. `check-refs` also runs *before* gate 1, so the finding
**would have halted** a correct run ahead of the gate it was written to be read
at, and `rb-orchestrate`'s A3 and A4 make that unavoidable rather than likely: A3
reads an exit 1 as a repairable stage defect, A4 spends one re-dispatch and then
halts. **The halt is derived, not observed.** What was measured on
`run-20260827-070444` is the finding's own magnitude — `check-refs` standalone at
exit 1 with 20 stdout lines, 19 of 24 capabilities named plus the stale
`capability_cells` line. No orchestrated run was ever dispatched against such a
world model, so nobody has watched A4 halt on it. **The reason for the revert is
the exit-1 semantics, not a change of mind about visibility**, so do not
re-propose it on the grounds that the exclusion deserves an earlier signal — the
layer for that is the one CLAUDE.md keeps for reports that always exit clean on a
readable run.

**Why it is parked: choosing between the two honest fixes needs a measurement
this branch did not make.** The mechanical guard is cheap and obvious — have the
loop refuse a round when `drivable_cells` is empty, the way it already refuses
one when no hole is closable. Whether it is *right* is the open question, and it
turns on the entry further down this section, "`binding` is tool-shaped, so real
agent-level behaviour can be neither driven nor counted": an all-unbound world
model is exactly what a purely conversational target produces, and for such a target
goal-only scenarios may be not a degenerate case but the only coverage the
pipeline can express. A guard would forbid the one thing that target admits; an
accepted bound lets a genuinely empty run burn its whole budget. Nobody has
emitted a suite from an all-unbound run and watched `suite/verify.py` score it,
so there is no evidence on which side to rule, and a guard added on reasoning
alone would foreclose the question rather than settle it. Until that run exists
the bound is accepted and named: the banner states the condition, and a human at
gate 1 is the guard. Two things not to do meanwhile — do not make the banner
assert that the loop halts, because with goals present it does not, and do not
promote it to a `check-refs` finding for the reason the revert records.

### The propose/score loop's per-response bound, and the term first blamed for it

The loop is bounded by a code partition now. This entry is here for the
arithmetic behind that — because the write-up that first reported the failure
diagnosed it wrongly and the next reader would too — and for the terms that are still not
bounded.

`rb-propose` declared `scenarios` under both `reads` and `writes`, so round N's
response had to carry rounds 1..N-1 as well as its own new scenarios, and
`rb-score` re-emitted the same growing document to apply its status
transitions. Round 2 of `run-20260825-094033` never wrote at all: 3.57 USD and
31 minutes across eight turns, ending on *"Claude's response exceeded the 32000
output token maximum"* — the API error quoted into that run's `decisions.md`,
which is the only record of that number anywhere in this project.

Measured against that run's surviving artifacts:

| term | bytes |
|---|---|
| re-emit of round 1's 18 scenarios | 24,613 |
| 86 closable holes at the sealed file's 1,162-byte mean | 99,932 |
| one response | 124,545, about 35,600 output tokens |

**The re-emit was 20% of that, and the round's own batch was the other 80%.**
That diagnosis concluded the opposite — that the cap binds on how large round 1
was — and named `run-20260823-112746` as the counter-example. That run
cleared round 2 with **4** closable holes against this run's 86. The two runs'
round-1 documents differ by roughly a factor of two; their closable-hole counts
differ by more than twenty. So the deterministic `append-scenarios` that
diagnosis leaned toward would have removed the minority contributor and left the 99,932
bytes untouched, on a term that scales with the world model's denominator.
**Anyone reaching for "just append incrementally" is reaching for the 20%.**

What replaced it: `propose-batches` cuts the closable holes into batches whose
projected output stays inside `max_scenario_part_bytes`, `rb-propose` writes
one part per batch, and the seals own the accumulating document. Measured by
running `propose-batches --round 2` over a copy of that run, those 86 holes
become **four** batches of 24, 24, 24 and 14, the largest projecting 27,888
bytes against the 28,000-byte default.

Three precisions, because each is a place a re-derivation goes wrong:

- **Four batches, not six.** Six is what the uncalibrated 1,600-byte estimate
  gives, and it is what the partition's sizing test asserts and what the design
  record predicted. The estimate self-calibrates to the sealed file's own mean
  as soon as one exists — 1,162 bytes here — which at round 2 it does. Read the
  test's figure as a property of the default, not as this run's measurement.
- **That mean is over compact `json.dumps` serializations**, the spelling
  `rounds.bytes_per_scenario` uses, because what is bounded is one *response*
  and a model emitting a scenario does not pay for the seal's indentation. The
  same 18 scenarios occupy 24,613 bytes on disk at indent 2.
- **The two comparison figures are both looser than they look.**
  `02-scenarios.json` measures 24,613 bytes today; the run's own log recorded
  24,607 at the moment round 2 failed, because the score re-dispatch that
  recorded the sc-001 rejection rewrote the file afterwards. And the comparison
  run's 17,669-byte document, from which that diagnosis's "1.4×" came, is that run's
  file *after* round 2; its round-1 document was 11 scenarios and about 12,577
  bytes. Both corrections widen the gap the argument rests on rather than
  narrowing it, and the 20% share holds under every one of the three figures.

#### Score's hole justifications are still linear in the denominator

`rb-score` writes judgments only now — its rulings, its holes, its verdict —
and `score-seal` computes both matrices and composes the coverage document in
code. What is left is one justification per uncovered row: **35,773 of that
document's 59,631 serialized bytes** at 170 denominator rows, which is 148
capability cells plus 22 goals, or roughly 10k output tokens at the 3.5 bytes
per token this repo estimates with. That estimate is **unpinned in both
directions**, and the consequence is structural rather than cosmetic: the budget
guard constrains a *ratio* between the byte budget and the token ceiling, and only
the budget side is defended by a test — so a future editor could loosen the guard
by moving `rounds.BYTES_PER_TOKEN` rather than the budget, and nothing would go
red. Pinning it needs a real file tokenized against the model's own tokenizer,
which no test here can do offline, so it stays stated rather than closed.

The dispatch it replaced emitted about 147 KB — the 24,613-byte scenario re-emit
plus a 61,342-byte coverage document written twice.

That is a fourfold reduction and it fits comfortably. **It is still linear in
the denominator**, and a target roughly three times this one re-approaches the
cap even at the ceiling the entry below pins.

Left linear deliberately. A hole's `reason` and `justification` are judgment,
so they cannot move into code the way the matrices did; and bounding them would
mean sharding score, which would break the barrier property that lets it fold
duplicates and compute coverage with every scenario in one context. Sharding
score was considered and rejected for that reason, so the way to re-open this
is a design for folding duplicates across shards — not a smaller budget.

#### The output ceiling is declared now, and it is keyed on the model

Before this change `CLAUDE_CODE_MAX_OUTPUT_TOKENS` appeared in no script,
source module, skill or reference document here, and was unset in the
environment — so the ceiling the loop actually ran under was not recoverable
from the tree at any later date. `scripts/dispatch-stage.sh` now pins it at
64000.

The 32,000 it died at was never a fixed Claude Code default. Measured on
2026-08-27 against a local recorder that answered `400`, so nothing generated
and the sweep cost nothing: Claude Code 2.1.247 puts a **model-keyed** default
on the wire — 64000 for the id `--model sonnet` resolves to, **32000** for
`aws/claude-sonnet-4-6`, 64000 for `aws/claude-opus-5`. A value that is set
passes through verbatim; 999999 clamps to 128000; and a 643,240-byte request
body still carried 64000, so the client does not shrink the ceiling to fit what
is left of the context window. The 32,000 in that run's `decisions.md` matches
the sonnet-4-class default exactly, which is what identifies it as the
harness's default for that resolution rather than a model limit or anything
this project set.

One shape is still unmeasured and cannot be reached for free: `max_tokens` on a
later turn of a session that **succeeds**. A `400` ends the session at turn 1,
so a recorder never sees turn 8. It is corroborated rather than established —
the failing dispatch enforced 32,000 after eight turns. What the endpoint
enforces beyond accepting the field is open for the same kind of reason:
LiteLLM or Bedrock may cap silently rather than reject, and a `200` on a
four-token reply cannot distinguish the two.

Parked there because what was owed was a **declaration**, not headroom. The
structural bound is the partition above; a ceiling raised without it removes
nothing, and the pinned value is deliberately not the clamp, since the higher
it goes the more it leans on the server-side term nobody has established.

#### `--model sonnet` does not resolve to a model this account may use

Measured 2026-08-27, one request each: `claude-sonnet-5`, which `--model
sonnet` resolves to, is refused **403 `team_model_access_denied`**; the granted
ids include `aws/claude-sonnet-4-6`, `aws/claude-opus-4-5` and
`aws/claude-opus-5`, and `aws/claude-sonnet-4-6` answers 200. So a dispatch
through `scripts/dispatch-stage.sh` at its default `RUBRICA_MODEL` fails before
any stage runs, and the runbook path fails at turn 0 today.

The sting is the pairing. The workaround —
`RUBRICA_MODEL=aws/claude-sonnet-4-6` — is exactly the resolution whose own
default ceiling is 32,000, the number round 2 died at. The pin above is what
stops that workaround from silently reintroducing the failure, so on this
machine the pin matters more rather than less.

Parked as an environment fact rather than a code change: `scripts/` is not
where a model alias belongs, and pinning one there would bake one account's
grant list into the harness. Recorded so that a future "the harness is broken"
hunt finds it already known.

#### The loop's new shape has run-record evidence, but not for the case it was made for

`rb-propose` and `rb-score` each still carry the `exercise.md` of a dispatch of
the shape this change replaced, each now beside a `SUPERSEDED.md` naming which
shape it recorded. That is the `rb-reconcile/` precedent and it is kept for the
same reason: relocating or rewriting such a record would assert that a dispatch
of the *new* shape did what the old one actually did.

The new shapes now have one record each, appended to the same files under a
heading of their own: the epic-creator artifact run, five propose members and
seven score dispatches. One run is one sample. Its largest round had 37 holes,
and by the plan's own budget they did not fit one response: at 28,000 bytes a
member and 1,600 a scenario a batch holds 17, so `propose-batches` cut the
round into batches of 17, 17 and 3, and each member wrote its part. What the
run does not show is the failure this change was made for, a response that
ran out of room: none did, and the single-document shape was not run on that
round, so nothing measured what the batches kept from happening. The
`triage-*` and `reconcile-*` families keep their own entries in this file.

Re-recording that case cannot be done against the toy world: the fixture
cannot reach this defect class, because re-emitting its scenario set was always
cheap. It needs a corpus whose denominator produces more closable holes than
one response can hold, which is what `run-20260825-094033` was.

#### The double write had already drifted, and no gate could see it

`rb-score`'s Output section used to require one coverage document written
twice, to `03-coverage/round-N.json` and `03-coverage/latest.json`, "with
identical content". On `run-20260825-094033` the model wrote it twice and
paraphrased itself: `latest.json` 61,342 bytes, `round-1.json` 61,338. Same 151
holes, same ref set, same order — three justifications differ, and in one way
only. `round-1.json` spells the arrow `→` where `latest.json` writes "to": four
arrows, each three UTF-8 bytes becoming four, which is the whole four-byte
difference.

**No layer could see it.** `refs.check_coverage` reads `coverage_latest` and
nothing else, so that run passed `validate --stage score` and `check-refs` with
two documents on disk that disagreed. The divergence landed in
`justification` — the one field in that schema a model authors — which is
exactly where a human at gate 2 reads and exactly where no mechanical check
can adjudicate. It is harmless here, and that is the point: the same
mechanism at the same invisibility would equally admit two documents whose
justifications disagree substantively, with both gates green and the run
reporting one thing to a human and another to the archive.

Closed by construction rather than by instruction — `score-seal` serializes one
document object twice, so a second composition does not exist. **What is closed
is the authoring, not the invisibility:** `refs.check_coverage` still reads
`latest.json` alone, so a `round-N.json` edited by hand afterwards diverges from
it exactly as silently as the two paraphrases did, and this entry's own argument
is about the invisibility rather than about who wrote the divergence.

Recorded here because the design record argued only that such an instruction
*could* drift,
which is now understated: it did drift, on the only real run there was. A dated
record is not edited to track a later measurement, so this is where that
correction lives.

#### The golden coverage matrix was wrong, and only code recomputing it exposed it

`tests/toy.py`'s hand-written `toy_coverage()` listed `["scn-open",
"scn-blocked"]` for `cap-find-tickets`/`oc-found` and omitted `scn-open-dup` —
which names that exact cell in its own `capability_refs` and therefore *claims*
it. `rb-score`'s Method is explicit that a cell lists every scenario claiming
it and that `covered` alone carries live-versus-dead, so a folded claimant
belongs in the list. The fixture inverted the rule, and a test assertion had
codified the inversion. Both were corrected when `score-seal` took the
composition over, along with the id ordering the seal now fixes.

`CLAUDE.md` calls that fixture the model answer a skill imitates, so for as
long as it stood it taught the opposite of the asymmetry that rule exists to
state. It was invisible for exactly as long as a *prompt* transcribed the
matrix: nothing recomputed it, so nothing could disagree with it. Moving the
arithmetic into code is what exposed it, which is the clearest argument that
change made for itself.

What stays open is the general form: **a golden expectation nothing recomputes
is unchecked, not verified.** The rest of the toy fixture is hand-written the
same way, and `scn-empty`'s `answer_excludes` below is a standing defect of
exactly this kind. Parked as a habit rather than as a task: the answer is to
prefer an expectation something derives independently, not to sweep the fixture
once and declare it clean.

#### `max_scenarios` has no owner between the batch partition and the sealed document

The partition bounds a *member's response in bytes*, and `rb-propose`'s
invariant scopes a member to its own batch's holes at one scenario per hole.
Neither term is the run-total ceiling: `max_scenarios` is enforced downstream
by `refs.check_limits`, against the open count in the sealed
`02-scenarios.json`. So a round can be planned and dispatched past the ceiling,
and the finding arrives after the seal, named against the sealed document
rather than against the plan. `--round` sits the same way with respect to
`max_rounds`: validated for shape at the CLI, and compared against the limit
only later, by the same checker, against a scenario's round tag.

One precision, so the gap is not read as wider than it is: `rb-propose` does
compare its own batch's `hole_refs` against `max_scenarios` and declines the
excess when one batch alone names more holes than the run's whole ceiling
allows. What nobody sums is the batches and rounds together, and `rounds.py`
reads neither limit.

Left there deliberately in both cases. A fan-out member cannot see a run-wide
count — the `max_scenarios` refusal that asked it to was rewritten to that
batch-local comparison for exactly that reason — and a dispatch-time check would
duplicate a bound a deterministic gate already holds, which is the question this
project asks of every proposed `reads` addition. The cost if that is wrong is
spent dispatches: a round that overshoots is discovered after its members have
written.

#### Past the ceiling, `rb-score` will not trim, and nothing else can

When a round's sealed `02-scenarios.json` carries more live scenarios than
`max_scenarios`, `refs.check_limits` reports it, and the orchestrator's one
repair is a re-dispatch of `rb-score`. That repair changes nothing. Observed on a
tau2 retail run (2026-12-10): round 1 sealed 60 active scenarios against a ceiling
of 14, and the re-dispatched `rb-score`, given the finding verbatim, wrote no
paths and declined:

> **Why I can't fix it with rulings:** getting from 60 to 14 means rejecting about
> 46 scenarios. The `rejected_reason` options are `ambiguous`, `not_derivable`,
> `wrong_label`, `out_of_scope` and `blocked_by_gap`. None of them honestly
> describes "valid but over the cap". The skill also limits my use of the manifest
> to `limits.max_rounds`. Rejecting scenarios to make a number fit would drop real
> coverage cells. It would also need about 46 invented holes. Those are the
> tidier-number judgments §5 forbids.
>
> **What the orchestrator needs to decide:** either rerun propose with the cap
> enforced, or raise `max_scenarios`. After that I can re-score.

The refusal is correct by this skill's own rules, and the first remedy it names
does not exist: `rb-propose` writes one scenario per hole and every batch already
fit under the ceiling, which is the entry above's gap seen from the other side.
That run's scenarios were trimmed to 14 by hand; `rubrica set-limit` is the
remedy on the record.

**Why it is parked.** Recorded as upstream behaviour and not fixed by the change
that tightened the `llm_judge` criteria, a choice proposed for the maintainers'
review: giving `rb-score` a "valid but
over the ceiling" disposition is an enum and prompt change to the barrier whose
rulings move the coverage numbers, and choosing which valid scenarios to drop is
a selection rule nobody has written. Until one exists, a run that overshoots
stops at that finding and a human either raises the ceiling or trims.

#### An unreadable model-written part is exit 2, and that is the ruling

`artifacts.read_json` converts `FileNotFoundError`, `UnicodeDecodeError` and
`JSONDecodeError` into the `ArtifactError` every seal turns into a `Finding`
against the part that carries the defect. A `PermissionError` is none of the
three, so it reaches `cli.py`'s `OSError` handler and exits **2**. Measured: a
propose part at mode `000` surfaces as a misconfigured run rather than as a
repairable defect naming that part.

**Ruled correct rather than parked as a defect.** The exit-code contract splits on
whether a re-dispatch could repair the artifact, and re-dispatching the member
that wrote a file nobody can read would not change its mode: that is the
"unreadable or misconfigured run" the `2` exists for, and the same reading
`refs.py`'s own unreadable-input rule already takes. The gap was that
`docs/reference/cli.md`'s `propose-seal` enumeration said neither way, so a reader
could not tell the ruling from an oversight; it now states it. Recorded here
because the ruling is the durable part — anyone who re-finds the `PermissionError`
should find it already decided rather than convert it to a `Finding` and weaken
the split.

#### `check_batches` has no totality half, where `check_slices` has one

`refs.check_slices` checks the partition **both ways**: every shard is named by
the plan, and every catalogue candidate lands in exactly one slice ("no slice
covers `<cid>`"). `refs.check_batches` and `_batch_plan_findings` check only the
first direction — each `hole_ref` resolves to a declared cell or goal, no ref is
claimed twice, each projection recomputes, each batch fits the cap. **Nothing
compares the plan's refs against the closable holes in
`03-coverage/latest.json`**, so a plan that silently dropped a closable hole
passes layer 2, and the hole is never dispatched to any member — the same shape
the slice checker reports by name.

Lower severity than it sounds, and both halves of why are worth keeping: the plan
is **code output**, written by `rounds.write_batches` from that same coverage
document, and `rounds.partition` is chunk-adjacent code a sizing test already
exercises, so a drop would be a code defect rather than a prompt's. But this is
the one asymmetry against a precedent the design record explicitly cites — the
batch is to a writing dispatch what a slice is to a reading one — so it is
registered rather than dismissed. Closing it means `check_batches` reading
`03-coverage/latest.json`, which is a new input for that checker and a decision
about whether layer 2 re-derives a code partition's worklist.

#### A seal that refuses leaves the previous round's scenarios in place

`rounds.seal_scenarios` writes nothing when it reports a finding, which is
right: a half-assembled scenario list would clear layer 1 on the fields it did
fill and read as a complete list to a human at gate 2. But the previous round's
`02-scenarios.json` stays on disk, carrying no round tag of its own, so that
human can read it as this round's. What is recoverable is indirect — the
`round` field on each scenario, and the round `rubrica gate-brief` prints out
of the coverage document.

Parked on where the fix belongs rather than on whether there is one. Deleting
the stale document would destroy the only scenario list the run has, on a
failure that is repairable by re-dispatching one member; announcing the refusal
at the gate is a `gate-brief` change, and `gate-brief` is a report over what
exists rather than a party to the seal. Until one of those is chosen, read a
gate-2 brief taken after a failed seal as describing the round before it.

### The orchestrator has no lever for `effort`

`rubrica record-stage` records a `model` and an `effort` per stage, and
`rb-orchestrate`'s prose says where both come from. But **there is no channel
through which the orchestrator sets it.** It dispatches a stage as a subagent,
and that dispatch carries no effort level.

Read the heading narrowly, because one grep falsifies the wider claim this entry
used to make. `scripts/dispatch-stage.sh` **does** have the lever:
`RUBRICA_EFFORT` reaches `claude -p --effort`, defaulting to `medium`, so a stage
dispatched by hand through that script runs at an effort somebody chose. What has
no lever is the orchestrator — the one party that would have to set it for a whole
run rather than for one stage.

So an `effort` value in a manifest is a *setting* exactly when a human dispatched
that stage through the harness, and a *characterization* of what was run whenever
`rb-orchestrate` did — and **nothing in the artifact distinguishes the two.** That
is the reason not to read the field as reproducibility information even now that
one path can set it: reproducibility rests on `model` and `skill_sha256`, which do
the real work in `diff-runs`' comparability precondition. The one completed run
recorded the most neutral characterization available and flagged the assumption
rather than presenting it as fact, which is the right handling.

Parked because closing it is a property of the dispatch mechanism rather than of
this codebase: nothing in `rubrica` can add a lever to a channel the harness does
not expose, and the harness that does expose one is not the channel a run goes
through. Recording the field anyway is deliberate, and the harness is the argument
for it rather than against — the value already exists for by-hand dispatches, so
dropping the field would lose a slot that is sometimes real and always the place
an orchestrator-set value would go.

### A background member of a headless session does not outlive the turn

`rb-orchestrate` says how many members of a fan-out may run at once, not
whether they run in the foreground, and in a headless `claude -p` session that
matters. Measured on the epic-creator artifact run: a turn sent three
`rb-instantiate` members to the background and ended, and all three were
stopped ten minutes later, one with part of its instance written. Why they
were stopped, and why after ten minutes, is not established.

This matters because those members' cost is spent and their output is
partial: a stopped member leaves whatever it had written for the next wave to
meet. That run recovered because the operator's next message told the session
to run every wave in the foreground, and nothing in the walk would have.

Parked with the entry above, because the channel is the harness's and not this
codebase's: nothing in `rubrica` decides how a subagent is run. The walk could
still say to run each fan-out in the foreground, the one lever on this side,
and that is owed; a record of the run is not the place to change the walk it
records.

### Input digests are re-verified within a run, never across two

`refs.check_inputs` re-hashes the bytes in `00-inputs/` against the digests
`manifest.json` records for them, which closes the reproducibility hole inside
one run. `refs.check_partials` now does the same thing one layer in, for the
reconcile partials `01-world-model.json` was assembled from — the hole where a
partial edited *after* the seal left `validate --stage reconcile-seal`,
`check-refs` and `gate-brief --gate 1` byte-identical to the clean run, confirmed
on two domains. The digests live in `manifest.json` rather than in the sealed
document, so the world model keeps the byte shape it is deliberately frozen at.
Everything the rest of this entry says about `diff-runs` applies to that record
too: it is re-verified within a run and never across two.

`diff-runs` does not chain to it. Its comparability precondition refuses to
call two runs comparable unless their manifests record identical input
digests — but it compares the two manifests' *recorded* digests, trusting each
at face value, rather than re-hashing either run's bytes itself. So two runs
tampered identically, or a run whose `check_inputs` was never executed, can
still report `comparable: true` on a false premise.

Parked because the honest fix is a decision about what `diff-runs` is for.
Calling `check_inputs` on both runs makes a comparison command a verification
command, doubles its IO on large input sets, and raises the question of what it
should report when run *a* is internally inconsistent — which is not a
comparability finding. The cheaper answer is procedural: run `check-refs` on
each run before you diff them. That answer is only good enough while the person
diffing knows to do it, which is why this is recorded rather than closed.

### The coverage denominator is arithmetic done by code, so it is no longer a checkable claim about a prompt's output

The single-dispatch `rb-reconcile` computed the frozen denominator itself, and one
of its stated invariants was that `denominator.capability_cells` equalled the
capability × outcome-class pairs it had actually written. `refs.check_world_model`
checked exactly that: a number a prompt wrote, against the model that same prompt
wrote. `reconcile-seal` now computes both fields while assembling the partials,
and the check still recomputes both — `capability_cells` as
`len(refs.drivable_cells(world))`, `goals` as the length of the model's `goals`
array — against numbers the same code derived from the same lists. **For any
world model this pipeline now produces, both comparisons are identities.** They
can fail only if `reconcile.seal` and `refs.py` come to disagree about the
arithmetic, or if somebody hand-edits a sealed world model.

The mirror case — an edit **below** the seal rather than to the sealed document —
is now covered by `refs.check_partials`, which re-hashes each partial against the
digest the seal recorded in `manifest.json`. That is the closer of the two to a
real workflow: gate 1 is where a human is *invited* to correct a grouping by hand,
so an edit below the seal is encouraged rather than tamper-only, and what was
missing was any signal that the seal has to be re-run afterwards. Re-running it
updates the record and clears the finding, so the finding says the seal is stale
rather than that somebody tampered. A hand-edit of the sealed document itself is
still uncovered, and remains the case this paragraph describes.

The scope of that sentence is load-bearing, because the tree still holds world
models the pipeline did not produce. `tests/fixtures/toy-contradiction/recorded/`
and `tests/fixtures/toy-gap/recorded/` are committed output of the superseded
single-dispatch `rb-reconcile`, denominators included, and
`tests/unit/test_refusals_live.py` recomputes the cell count against one of them
— so over a recording, `check_world_model` and that live assertion are still
genuine checks of a number a prompt wrote. That survived the denominator being
narrowed to drivable cells only because every capability in both recordings
declares a `binding.tool`, so the narrow count and the wide one coincide over
them. A recording carrying an unbound capability would not be so lucky: the
superseded prompt's invariant was the *wide* count, so the check would report a
finding against a number correct by the rule that recording was written under.
The check did not become vacuous; it became vacuous *for new runs*. Re-recording
either fixture against the `reconcile-*` family would close the last place this
property is measured on a prompt, which is a reason to keep the recordings as
they are rather than to refresh them for tidiness.

One precision, because getting it wrong is how that identity would break in the
direction nobody notices: `capability_cells` counts **distinct**
`(capability_id, outcome_class_id)` pairs. `refs.drivable_cells` is a set
comprehension and the check compares against its length, so the seal calls that
same function rather than building a set of its own. A sum of per-capability
outcome-class counts agrees with it only until a capability id or an
outcome-class id repeats, at which point the sum is simply the wrong number; the
seal carries a comment saying not to "simplify" it back into one. Do not describe
this field as a total of outcome classes anywhere — the total is the spelling that
diverges.

The ruling is that this is the right trade, for the reason that makes `emit` code:
arithmetic is not judgment. Which outcome classes a capability has is judgment and
belongs to a pass; counting the pairs afterwards is something code does exactly,
every time, and a prompt asked to do it spends its think on arithmetic instead of
on the merge — the opposite of what a bounded pass is for.

What was lost is not correctness. It is an **observation**: one of the few places
where a prompt's output was checkable against a mechanically derivable truth, in a
design whose whole value is how many such places it has. Recorded here so the loss
is not rediscovered as a hole in layer 2 and closed by moving the count back into
a pass. Keeping the identity is deliberate: as an identity it still catches a
hand-edited world model and a divergence between the two spellings of the count,
which is worth more than the line it costs.

### `binding` is tool-shaped, so real agent-level behaviour can be neither driven nor counted

A tool binding is `{tool, fixed_args}`, and `binding.tool` is the predicate
`refs.drivable_cells` keys a tool binding's cells on — now held to
the tool names in the world model's `services` whenever that key is present (see
"The drivable rule narrowed to tools listed in `services`" below). Even without
`services` it is **one notch tighter than `emit_harbor.bindings`, not identical to it**,
and the difference is worth stating because the obvious reading is wrong:
`emit_harbor.bindings` keeps a capability only when its binding *object* is not empty and
is of the tool kind (the `if cap.get("binding") and binding_kind(cap) == "tool"`
clause of its comprehension) and drops every other capability outright, while
`emit_harbor.call_spec` then reads `binding["tool"]` unguarded. Cited by function rather
than by line, because line numbers here went stale once already. For a tool binding
the two therefore disagree on exactly one shape — a binding that is not empty and
has no `tool` — and that shape crashes `call_spec`, so it belongs outside the
denominator rather than inside the suite. Do not "align" them.

For most undrivable capabilities that predicate is the right one: a
`pyproject.toml` dependency declaration is not target behaviour at all, and a
JSON-RPC surface on an `http-sse` run is genuinely out of reach.

For one group it is the wrong answer, and narrowing the denominator is what
makes that group invisible. Measured on `run-20260827-070444`, the 37 excluded
cells fall into three causes that no code can tell apart, because the
classification is semantic and layer 2 never mechanises those:

| Cause | Capabilities | Cells |
|---|---|---|
| not target behaviour — `cap-keycloak`, a `pyproject.toml` dependency | 10 | 18 |
| a real surface on another interface — `cap-a2a-task-create`, JSON-RPC on an `http-sse` run | 5 | 11 |
| real agent-level behaviour that is not a single tool call | 4 | 8 |

The third row is what this entry is about: `cap-empty-search-guidance`,
`cap-text-io`, `cap-multi-turn` and `cap-langgraph-routing`.
`cap-empty-search-guidance` is the clearest of the four — its operation is "When
`search_restaurants` returns no results, offer to search other cuisines or
nearby cities", reverse-engineered from a captured trajectory. That is what the
agent says *after* a tool returns, not a tool invocation, so there is no tool
name to put in a binding and nothing for `emit` to drive.

Where the line falls between that row and the one above it is **editorial, and
the counts are only as firm as the line.** `cap-langgraph-routing` is the
borderline member: internal graph routing is attested by a trajectory capture
but is not obviously observable through the declared `http-sse` surface, and
moving it into the first row leaves 3 capabilities and 6 cells. Two further
precisions before the 8 is read as 8 shippable tests: 4 of those cells are
`underspecified` outcome classes, so 4 `success` cells are what a second binding
kind would make expressible today, and no run has emitted a test against any of
them, so nothing here measures that such a test would score anything.

The consequence is that the pipeline structurally cannot emit a test for
the behaviour of the third row, and the narrowed denominator now excludes that
behaviour rather than reporting that it cannot reach it. What keeps the exclusion
visible is entirely report-shaped — **no gate reports it on a correctly sealed
run.** `gate-brief --gate 1` lists every excluded capability — unbound, or bound
to a name that is not a tool in `services` — with its cell count, its `operation`
and the inputs its claims rest on; `score-seal` writes one
computed `unreachable` hole per undrivable cell into the round's coverage
document, which a reader meets at gate 2. `refs.check_world_model` fires only
when a *sealed* `capability_cells` disagrees with the drivable count, which is a
stale or hand-edited field and not this. `emit` still reports an unbound
capability at stage 06, but only one an instance's `expected` actually names, and
the narrowing keeps those cells out of the worklist — so on a well-behaved run
that report does not fire either.

**Why it is parked.** The fix is a second binding kind — a conversational turn
rather than a tool call — and it reaches much further than the denominator: the
world-model schema, `emit`, and the emitted verifier contract that
`suite/verify.py` executes. That is a change to what a shipped test *is*, and it
wants its own design rather than a field added under a denominator fix. The
narrowing is still the right move meanwhile, because the alternative is scoring
against cells nothing can drive. What the narrowing must not do is imply those
cells are junk, which is why they are written down here.

**What has changed since, and what is still open.** A binding now has a `kind`
(`refs.binding_kind`). Beside the tool binding, whose `kind` is `"tool"` or
absent, there are two more. An artifact binding,
`{"kind": "artifact", "artifact_types": [...]}`, is for a target whose output is
files: the agent drives the capability by writing artifacts of those types. A
system binding, `{"kind": "system", "name": ...}`, names an endpoint or a
function the agent cannot call. An artifact binding whose types are all output
types of the run's target pack is drivable, so its cells are now in the
denominator, the worklist and the matrix; a system binding never is, and
`score-seal` accounts for its cells as `unreachable` holes with a text of their
own. "The drivable rule narrowed to tools listed in `services`" below has the
rule and the consumers. What is still open:

- **The emitter writes each kind in its own format, and no format carries
  both.** `rubrica emit`, in its default `harbor` format, writes the tool
  scenarios as Harbor packages in `06-suite/`, and `rubrica emit --format aeh`
  writes the artifact scenarios as an agent-eval-harness dataset in
  `06-dataset/`. "Each output format carries one binding kind" below says
  what that leaves out. A tool scenario's `expected.json` can still name a
  capability bound to an artifact type or a system, in a `tool_called` or
  `tool_not_called` assertion or a trajectory operation. Each such entry is one
  finding on that file, which names the kind and says that emit drives only
  tool bindings.
- **Two skills name the known refusals of exit 2, and a run halts on each.**
  `rb-emit` and `rb-orchestrate` say that exit 2 means a usage error, or a run
  directory or artifact that could not be read. Beside that, they name the
  refusals that also exit 2, and call them known refusals, not a misconfigured
  harness. `rb-emit` names emit's: with `--format aeh`, a target pack that is
  not usable, whose code does not load or whose `render_input` returns the
  wrong type, or that has no `render_input.py`; and in either format, a suite
  template folder that lacks a file emit copies. `rb-orchestrate` names emit's
  too, and those of other commands: `reconcile-seal`, `propose-batches` and
  `score-seal` refuse a run whose target pack is not usable ("The drivable rule
  narrowed to tools listed in `services`" below), and `calibrate` refuses a
  pack that is not usable, a pack whose code does not load, and a missing
  PyYAML. Each skill halts with no repair spent, and each command's stderr
  line names the cause. What is left is the halt itself: no stage changes the
  pack, installs a library or puts a suite template in place, so the run waits
  for a person. `rubrica repack` is the one way to change a run's pack after
  intake.
- **A system binding is recorded, and nothing drives it.** It holds the name of
  an endpoint or a function, as the claims name it, and nothing else. Its cells
  are in no denominator and no worklist, `score-seal` gives each one an
  `unreachable` hole, and no emitter writes a test for one. Nothing can yet
  choose to test such a capability by calling the endpoint instead of through
  the agent. That choice waits for an emitter that can drive an endpoint. Until
  then, a system binding records why a capability is not drivable, and it does
  nothing more.
- **One run has dispatched the skills that write an artifact run.** On a run
  with a target pack, `rb-reconcile-capabilities` writes artifact bindings,
  `rb-reconcile-outcomes` can give an artifact-bound capability an `exempt`
  class, and `rb-reconcile-goals` gives a goal that such capabilities serve
  `hop_unit: "rules"`. `rb-propose` counts the hop depth of an artifact scenario
  in rules and closes an `exempt` cell with a scenario whose every cell is
  exempt, and `rb-instantiate` writes an artifact scenario's instance: its seed,
  its task and its two references. `rb-challenge` knows an artifact instance by
  its `task.json`. It asks four questions of each assertion, records the
  answers in `artifact_answers`, and records the fewest rules a correct output
  needs in `minimum_rules_found`. One real run has dispatched each of them,
  the epic-creator artifact run, and its record is in the `exercise.md` of
  each changed skill, with the rules that run could not reach kept open. Every
  other artifact run that the checks read today was finished by hand or by a
  script, as the toy artifact run in `tests/toy_artifact.py` is. The code
  stages count such a run, and `check-refs` checks it.
- **`rb-score`'s drivable rule for a system binding is not yet measured.**
  Its Method step 4, its `unreachable` reason and its Invariant 1 now state all
  three kinds: the tool rule as before, an artifact binding drivable when every
  type it names is an output type of the run's target pack, and a system
  binding never drivable. The pass reads the run's copy of `target.json` for
  those types. The artifact rule has been followed on one run, where every
  artifact cell was a row; no skill writes a system binding, so no dispatch has
  met that rule. On an artifact run
  `score-seal` computes the matrix and the `unreachable` holes in code, so the
  counts do not rest on the prose. But a score dispatch that misreads it may
  still give an uncovered artifact cell an `unreachable` hole of its own, which
  `score-seal` copies through as score's ruling, and the worklist then leaves
  that cell out.
- **The conversational turn is not one of the three kinds.** The agent-level
  behaviour this entry is about — what the agent says after a tool returns —
  stays undrivable and parked for the reason above.

**Not the same question as the magnitude, which has no entry of its own.** On
the same run 10 of the 19 unbound capabilities cite `pyproject-toml` among their
claims and 4 cite nothing else (`cap-keycloak`, `cap-langchain-community`,
`cap-ollama-backend`, `cap-openai-backend`) — dependency lines promoted to
capabilities, which is an `rb-reconcile-capabilities` accounting question and
[the undrivable denominator](findings.md#the-undrivable-denominator)'s third
suggestion. It is parked for a different reason than this entry: it is a prompt
change that only a paid dispatch can validate, and entangling it with the
arithmetic would have blocked a deterministic fix behind that dispatch. Do not
read the two numbers as one — 10 is how many cite the file at all, 4 is how many
rest on nothing else. The two have been conflated once already, in a write-up
that gave the second count as five and then listed four ids; both figures here
are re-measured off the run named above, and this is the live record of them.

**And do not read this 10 as the table's 10 either, which is the harder mistake
because the two numbers are equal and their sets are not.** The editorial table's
first row is 10 capabilities and 18 cells; the 10 in the paragraph above is 10
capabilities that cite `pyproject-toml`. They share 7 members. Three row-1
capabilities cite the file nowhere — `cap-docker-build`, `cap-rossoctl-deploy`,
`cap-test-startup-expect` — and three citers sit in the other two rows:
`cap-a2a-http-server` and `cap-mcp-connect` in row 2, and `cap-langgraph-routing`
in row 3, where it is already flagged as that row's borderline member. So the
mechanical predicate does not reproduce the editorial line even in size, and
citing `pyproject-toml` is not what puts a capability in row 1.

The split that *is* mechanical, stated so nobody has to re-derive it: of the 19
unbound capabilities, 10 cite `pyproject-toml` and 9 do not. Of the 15 left once
the 4 resting on nothing else are set aside, 6 still cite it and 9 do not — a
9-to-6 split, not the 10-to-5 the first number invites, because all 4 of the set
being set aside were among the 10 citers.
One precision on the 4, since it is the number most likely to be re-measured
differently: it is the capability's own `claims` array that rests on nothing else.
`cap-openai-backend`'s *outcome classes* cite `env-openai`, `readme-md` and
`trajectories-json-0`, so a measurement unioning capability and outcome-class
claims gives 3 there, not 4. Every figure in these two paragraphs was measured
against `runs/run-20260827-070444`'s `01-world-model.json` and `01-claims/`.

### Whether the gateway's contended connection pool is per-API-key or global is unknown

`rb-orchestrate` runs the `reconcile-contradict` fan-out **at most three members
at a time**, and that number is not a judgment about what this machine can drive.
It is there because envoy in front of the shared gateway returns `upstream connect
error or disconnect/reset before headers. reset reason: connection timeout`
intermittently once five or more dispatches are streaming output concurrently,
while one to three was measured clean. A subject cover is a cover, so this is the
widest fan-out in the run and the one most likely to reach that boundary.

What the cap cannot tell you is whose problem exceeding it is. If the contended
pool is per-API-key, a wide fan-out costs this run its own stability and nobody
else's, and the cap is a robustness setting a later measurement could raise. If
the pool is global, a wide fan-out degrades other people's runs while they are
using the same gateway, and the cap is an obligation rather than a tuning
parameter. The two readings give different answers to "may I raise it?", and
nothing in this repository distinguishes them.

**Attributed, not confirmed: nobody has read the envoy config.** "Contended
connection pool" is an inference from a symptom — a stalled stream reported with
no HTTP status rather than a `429`, and gateway health checks green throughout. It
is the most plausible account of what was observed; it is not a verified
mechanism, and it must not be repeated as one. This attribution has the shape that
gets repeated anyway: it is short, it explains everything it was written to
explain, and the configuration that would falsify it belongs to somebody else.

Parked because settling it means reading a configuration this codebase does not
own, and because three is defensible under either reading, so no run is waiting on
the answer. One thing not to do while it is open: do not reason from the cap to
the pass split or back. The split addresses one over-long request that returns no
bytes; the cap addresses several requests generating at once. `rb-orchestrate`
says so in the same section as the cap, and a reader who "fixes" either by
reasoning about the other has removed a mitigation and fixed nothing.

### The premise the pass split rests on has not been measured, and neither has the one under the outcomes pass

Two hypotheses, both load-bearing, both stated here as hypotheses because nobody
has measured either.

**"A bounded pass needs a shallower think, so time to first byte stays under
300s."** That is the reason `reconcile` is a sequence of passes closed by a code
seal rather than one dispatch: the gateway closes a streaming connection that has
produced no bytes at around 300 seconds, and the single-dispatch stage had to plan
the whole merge before writing anything. **Nothing in this repository measures
time to first byte.** A manifest stage entry holds `model`, `effort` and
`skill_sha256` under `additionalProperties: false`, so there is nowhere to record
a timing even if something took one, and no script here records, extracts or
reports one. The premise is therefore exactly as strong as the reasoning behind
it, which is: a smaller job is a shorter think. It has to be measured per pass on
the first real dispatch of the family, and the number belongs in that pass's own
`exercise.md` — three passes now carry one, and none of the three records it.

Know what a negative result would mean, because it is easy to overstate: if a
pass still stalls, the split has **narrowed** the problem to one pass rather than
solved it. That is progress — a stall attributable to `reconcile-outcomes` is a
far smaller thing to fix than a stall attributable to "reconcile" — but it is not
the claim this design makes, and reporting it as that claim would file a
hypothesis in this project's evidence as a measurement.

**"Quantifying over a capability list read from a file is at least as strong as
quantifying over one just written."** `rb-reconcile-outcomes` opens its method
with "for each capability in `01-capabilities.json`", and cites a measurement for
the quantifier: "for every capability" produced every outcome-class cell a real
run needed, while an unquantified instruction to group claims dropped 45% of
them.
That measurement was taken **with the capabilities in the same turn** — the
dispatch had just written them. Reading them from a file instead is the stated
point of splitting capabilities from outcomes, and it is plausibly the stronger
arrangement, because a list on disk can be reread and checked against. It is not
known to be. Re-measure rather than assume the number carries over, and remember
what the standing rule above says about it: one exercise is one sample, so 45% is
one dispatch's number even in the arrangement where it was measured.

Parked because both are measurements owed to a real dispatch, and neither can be
taken from the committed tree. Written down now rather than when somebody runs the
family, so that the first run's numbers land against a premise already on the
record instead of quietly becoming the premise.

### The reconcile family's input band is linear in admitted-input count, and it is reported rather than bounded

Every pass in the family reads *all* of `01-claims/` — the split is on output, not
on claims, which is what keeps the barrier property and is also why a claims-level
fan-out is not available as a remedy. Nothing bounds the total, so a pass's input
band grows with the number of admitted inputs, and on tau2-retail it crossed the
model's ceiling: `rb-reconcile-outcomes` died with `Prompt is too long` after 84
turns and 80 `Read` calls against a 22-input, 403 KB `01-claims/`.

Measured on `run-20260906-102327`, sonnet, and the numbers bound the band rather
than attributing it — the three passes differ in prompt and in output size as well
as in model, so this is that run's driver records and not a controlled sweep:

| pass | peak input tokens | turns | result |
|---|---|---|---|
| `reconcile-subjects` | 180,284 | 32 | ok |
| `reconcile-capabilities` | 166,263 | 115 | ok |
| `reconcile-outcomes` | 190,160 | 84 | **failed** |

The two that survived were at 91% and 83% of the ceiling, so the margin was gone
before this run; retail is where it ran out, not where it appeared. For scale, the
rossoctl-reservation run's `01-claims/` was 14 files. Re-dispatching the failing
pass on opus with the same inputs and the same skill peaked around 90k against
190k and landed its partial — so the shape is not structural, but what cleared it
was roughly 2x headroom rather than a better merge.

**Two things changed and a third deliberately did not.** `gate-brief --gate 0` now
carries the read cost of the admits — the admitted count, their total source bytes,
and the structural multiplier — so the price of an admit is in front of the human
who ratifies it. And each of the eight passes' Method sections now carries a
bounded-read instruction: read each claims file once, in slices with `offset` and
`limit`, and never re-open a finished one, with the measured death quoted as its
justification. Of the 80 reads in the failing pass, zero used `offset` or `limit`
and eight files were read three times each, which is a member behaving reasonably
under a prompt that said only "read all of it".

**What did not change is any cap.** A manifest limit on admitted claim bytes,
refused at intake the way `survey` refuses an oversized corpus, was considered and
declined on the ground that its ceiling would be a number justified by one run.
So the band is still linear and still unbounded; what exists now is a price tag and
a technique. Both are prose or report, and
[the entry on read coverage](#rb-reconcile-gaps-read-coverage-cannot-be-forced-by-any-output-shape)
already records that no output shape can force a pass to have read what it says it
read — so the instruction buys a probability, and the report buys an informed
human. Neither buys a guarantee, and a future run on a wider corpus is the thing
that would justify the cap.

Note also what the report cannot say. `01-claims/` does not exist at gate 0, and a
claims file is not a function of its input's size, so the block reports source
bytes as an explicit proxy and refuses to estimate the band. A reader who wants the
relationship between the two has one observation — 22 inputs to 403 KB — and one
observation is not a ratio.

Adjacent but distinct, and the two are regularly conflated: the entry above this
one is about **time to first byte**, whether a bounded pass thinks fast enough to
beat the gateway's ~300 s no-bytes close. This is the **input band**. A fix aimed at
one does nothing for the other.

### The reconcile family composed its artifact in one turn because nothing told it not to, and why those turns died is not settled

Two things sit in this entry, and they are not the same kind of thing: a change
that shipped on an observation, and the mechanism behind that observation, which
is **not** established and must not be repeated as though it were.

**What was observed.** On the 149-input parsec corpus
(`run-20260911-120324`, `aws/claude-opus-5`, effort `medium`),
`rb-reconcile-entities` failed twelve completed dispatches in a row and wrote no
`01-entities.json`. Every one ended
`{"subtype":"success","is_error":true,"terminal_reason":"api_error","result":"API
Error: The operation timed out."}`, and the pass cost **$67.92 across those
twelve** — ten on `aws/claude-opus-5`, one on `aws/claude-opus-4-8` at 1M
context, one after a probe had measured the gateway healthy. Everything above it
in the run had passed its gates; because `reconcile-goals` reads `entities_part`
and `reconcile-gaps` reads all four partials, goals, gaps, services,
`synthesise-interfaces`, the seal and gate 1 were all blocked behind this one
pass.

The discriminator across the family is the write pattern, and it is the whole of
the evidence the change rests on:

| pass | accepted writes | outcome |
|---|---|---|
| `reconcile-capabilities` | 3 `Write` + 23 `Edit` | finished |
| `reconcile-outcomes` | 3 `Write` + 10 `Edit` | finished |
| `reconcile-entities`, twelve times | none | failed every time |

Both passes that finished had opened a small file early and appended to it, so no
turn had to compose the whole document. **Nothing in any of the eight skills
asked them to.** Measured across the family before the change: no Method section
contained `one turn`, `incremental` or `append`, and the only `Edit` in any of
them was a prohibition on editing another pass's artifact. The two that survived
arrived at chunking on their own, and `rb-reconcile-goals` had the identical
profile with its first dispatch on that corpus still ahead of it.

A corroborating symptom, and the reason the instruction had to offer a path
rather than only forbid one: every failing attempt tried to write a scratch or
generator script to emit the document in one shot, and **twelve such writes
across seven of the attempts were denied** by the stage's own write scope. The
permission layer was working exactly as designed. The denials are evidence about
the prompt — a pass reaching for one-shot generation because nothing offered it
anything else.

**What is not settled.** The write-up that reported this read the fatal 300.4 s
`assistant -> assistant` gap, whose closing line carries `output_tokens: 0`, as
the artifact-write turn generating for 300 s and being closed by envoy's idle
timeout. That is one reading. The other is that a line reporting **zero output
tokens generated nothing at all**, which makes it a time-to-first-byte stall
rather than an output overrun — and this gateway is slow on large prompts
independently of concurrency, at a rate that puts the failing dispatches' 145,013
peak input tokens close to 300 s on prefill alone. That rate was measured on this
gateway but **outside this repository**, so it is not re-derivable from this tree
and is recorded here as the reason the question is open rather than as a finding.
The two readings are not distinguishable from what survives: the per-attempt
transcripts were 121 MB under a lab directory and did not survive the next
cleanup, and the run directory is gone. What would settle it is a per-turn first-byte
number, which [the entry on the pass split](#the-premise-the-pass-split-rests-on-has-not-been-measured-and-neither-has-the-one-under-the-outcomes-pass)
already records that nothing here measures, records, extracts or reports.

**What changed anyway, and on what argument.** Each of the eight passes' Method
sections now carries a write bound beside its read bound: open the artifact with a
`Write` as soon as the first entry exists, append the rest with `Edit`, do not
compose the whole document in one turn — with the twelve failures, the two
survivors' write counts and the denied generator scripts quoted as its
justification, and with the mechanism explicitly named as unestablished inside the
prompt itself, so a member cannot reason from a guess this file calls a guess.
The argument for shipping it under that uncertainty is that appending is the
cheaper bet under **either** reading and costs a pass nothing it needed: it cannot
make a stage's judgment less observable, and the alternative on the table was
leaving `rb-reconcile-goals` to spend the same $67.92 discovering the same thing.

`scripts/dispatch-stage.sh` also announces an errored dispatch now, which is a
smaller change and a more certain one. A dispatch that dies mid-write reports
`subtype: "success"` with `is_error: true` **and a cost and a turn count like any
other result line**, so the closing summary printed an ordinary `$x over n turns`
and said nothing: for twelve attempts the only thing separating a dead dispatch
from a live one was whether the artifact was on disk. The new line reports and
does not decide — the exit code stays the dispatch's, because a `1` or a `2`
raised there would put a code on the orchestrator's branch that no gate produced.

**What did not change.** Nothing enforces the write pattern, and nothing can:
an artifact appended over 23 turns is byte-identical to one composed in a single
turn, so this is the same shape as
[the entry on read coverage](#rb-reconcile-gaps-read-coverage-cannot-be-forced-by-any-output-shape)
— the instruction buys a probability and the transcript is the only instrument.
No cap on output either, for the reason the input band has none: its ceiling
would be a number justified by one run. And the fix was not measured. Doing that
costs a real dispatch on a corpus whose partials are large enough to reach the
defect, and the toy world cannot get near it.

**Adjacent but distinct, again.** This entry is about the shape of a pass's
**write**. The entry immediately above this one is about the **input band**, and
the one before that about **time to first byte**. All three can close a dispatch
at around 300 s, all
three have been conflated at least once, and a fix aimed at any one of them does
nothing for the other two.

### Golden `scn-empty`'s `answer_excludes` marks a correct answer wrong

Measured through the real scorer on the emitted package. The oracle's own
`answer_reference` scores `reward` 1.0. That same answer plus "its only ticket,
4103 (Label printer offline in DC2), is open" — correct, and strictly more
informative — trips the exclusion and scores assertions 0.5, `reward` 0.6.

Nothing mechanical will ever raise it. The exclusion is grounded at
`/collections/tickets/2`, which resolves to nothing, so layer 2 is right to be
silent, and the absence-scoring ruling that says an exclusion satisfied by
absence scores a point is untouched by this.

It matters because of what this fixture *is*. The golden run is the model answer
a skill imitates and the worked shape a reader calibrates from, so a label that
punishes the better answer teaches that as the pattern.

Parked rather than fixed because the numbers this one assertion feeds are
pinned in three separate places in `tests/unit/test_toy_end_to_end.py`: an exact
`mean_reward_by_role` dict, the per-task weak-baseline values for both
absence-shaped tasks, and a third test's docstring reasoning from the
absence-shaped spread to why swapping two seeds moves nothing. Deleting the
assertion turns the first two red — measured — and re-deriving all three
belongs with a deliberate re-record rather than an edit made in passing.
`tests/toy.py` carries the same admission in a comment above the oracles; this
entry exists so the finding does not depend on somebody reading that comment.

### The counts in the orchestrator's reports are its own arithmetic

`gate-brief` computes what each gate shows, and `score-seal` computes the
coverage. But the report `rb-orchestrate` gives at a gate, and the notes it
records with `decide`, are prose it writes, and every count in them that it did
not copy (scenarios by status, repairs spent, scenarios left) is counted by the
model. Nothing compares those counts with the files. Measured on the
epic-creator artifact run: five of them were wrong, at gates 2 and 3, at a
budget stop and at the end of the run, while each coverage figure it copied
from a coverage document was right (`rb-orchestrate/exercise.md` lists the
five).

This matters because a human approves a gate on that report, and
`decisions.md` is the record a later reader trusts for what was ruled and what
was spent. A wrong count there is a wrong record with nothing to flag it.

Recorded rather than parked with a fix, because the fix is to stop taking the
counts from prose, not to check the prose: a report could quote `gate-brief`
and the files for every number it gives, which is a change to
`rb-orchestrate`'s walk. Until then, take each count from the brief or the
files.

### A challenge verdict does not show whether it was written before the references were read

`rb-challenge` has a member write its pre-registered lines from the seed alone,
and finish them before it opens `expected.json` or, for an artifact instance,
either reference. Those lines open the `notes` it files. The skill says that is
what makes its central property readable in the committed artifact; it makes
the answers readable, not their order. A member that read a reference first
files the same lines in the same place. Measured on the epic-creator artifact
run: in 24 of 62 artifact verdicts the member read a reference before its
reply held the lines complete, in 20 of them before even its thinking did, and
those verdicts have the same shape as the other 38 (`rb-challenge/exercise.md`).

This matters because a verdict's `minimum_rules_found`, its uniqueness
judgment and its `accept` are trusted as a reading of the seed that the answer
did not steer, and one the answer steered cannot be told apart from it. Only
the member's transcript tells them apart.

Parked because no field can prove an order the member controls: it would write
a timestamp or a hash as readily as the lines. Reasoned: the guarantee needs a
dispatch that withholds the references until the lines are filed, which is a
two-step challenge rather than a change to this one.

---

## Before you file a bug against a human gate

### `--no-gate` is a prompt-level flag, not a CLI flag

The human gates live in `rb-orchestrate`'s prose. No code enforces them, so
`--no-gate` is an argument to the *skill's invocation* — a string in a prompt,
not a parsed option. Grep the CLI for it and you will find nothing.

A prompt-level flag can be forgotten in a way a CLI flag cannot, and this one
is what makes the reproducibility claim honest: a run that skipped its gates
has to say so.

Accepted as the right cost for this stage of the experiment, and the reasoning
is the point: enforcing the gates in code would mean the orchestrator stops
being a skill, and whether a skill can hold a gate is part of what is being
tested. There is behavioural evidence that it can — an orchestrator handed
`--no-gate` still refused to overrule a blocking gap, on the correct grounds
that the flag skips *human review* and a blocking gap is not a human gate, a
distinction that lives in one sentence of prose and had no other instrument.

### A console-driven run does not exercise `rb-orchestrate`

`rubrica-console` drives a run by following `rb-orchestrate`'s walk in code:
`console/rubrica_console/pipeline.py` lays out the steps, and `jobs.py` runs them —
the same order, the same gate after each stage, one repair, the three-dispatch cap,
re-seed once, rejects through `rb-score`, and calibrate with its one repair on a run
with an artifact scenario. Two things follow.

**A run driven from the console is not evidence about the skill.** Whether a
prompt can hold the walk — remember the barrier rule, take the `halted_*` branch
the right way, decline to overrule a blocking gap — is part of what this project
tests, and the console answers none of it. Nothing in a run's artifacts says which
of the two drove it except the `(console)` suffix on the decisions the console
records, so a reader comparing runs has to look there.

**The walk now lives in two places, and nothing keeps them in step.** A change to
`rb-orchestrate`'s prose — a new branch, a reordered pass — does not reach the
console, and no test compares them, because one is prose and the other is code.
Each step in `pipeline.py` names the section of the walk it follows, so the line to
change can be found, but finding it is a human's job.

There is also a fact the console keeps that the run does not: which scenarios
already had their one re-dispatch, by a re-seed or a calibration repair, in its
ledger under `--lab`. Lose the lab directory and the next follow-up re-dispatches
them again. `rb-orchestrate` has the same gap — it tracks the budget in its own
context — so this is not new, only moved.

Accepted because the console exists to *operate* the pipeline rather than to
measure the orchestrator, and the hand-driven shell helpers it replaces had all
three properties already, with less of the walk written down. Re-open it if the
console becomes the usual way runs are made: at that point the skill is no longer
exercised by default, and the experiment's orchestrator half needs runs made the
other way on purpose.

### `objective_review` is prose a model writes about its own compliance

`rb-triage-objective` writes an `objective_review` block asserting whether the
selection supported the objective it was given. A triage that silently re-scoped
and then wrote `supported: true` produces an artifact **both gates pass**.

Nothing mechanical catches it, and nothing can: the claim is about the
relationship between an instruction and a judgment, which is the same shape as
the isolation rule at the top of this document. The instruments are gate 0 and
a transcript audit.

Parked because this is a restatement of the design's central bet rather than a
defect with a fix. The mitigation that exists is structural and worth
understanding: **triage does not hold its own gate.** The same party selecting
the inputs and ratifying the selection would make the whole run unfalsifiable,
which is why gate 0 belongs to a human and not to any pass of the triage family,
and why `rb-orchestrate` never dispatches one of them at all.

### `supported` is ruled from a corpus map, not from the digests

`rb-triage-objective` runs before any candidate has been ruled on, and its input
is `00-slices.json` alone: the slice labels and their sizes, each group's
provenance, and the `catalogue_facts` block's `request`, `policy`, exclusion
tally and per-candidate source bytes. It reads no digest, and as of the
`catalogue_facts` change that is structural rather than instructed — the file
it reads contains none.
So `supported`, the surfaces it enumerates, and each surface's weight are ruled
from directory names and byte counts — and a surface ruling made from that view
can be wrong in ways a reading of the digests would not have been. Two subtrees
whose names suggest one surface may hold unrelated behaviour; a subtree whose
name says nothing may hold the corpus's only failure evidence.

The trade was made deliberately and the reason is worth keeping. The objective
decides every subsequent call, and a pass that reads the candidates first
arrives at a scope and then rationalises the objective to fit it — the single
stage's own prose said so, which is why it read `request` before any candidate.
Ruling the objective *after* the per-candidate passes would not remove that
rationalisation; it would move it across a stage boundary, where it is harder to
see rather than absent. The thin view is what keeps the objective pass's input
from growing with the corpus at all.

What makes it a recorded cost rather than a regression is a new instrument. The
objective pass **predicts** a surface count from the map; the members
**observe** surfaces in their slices; the seal carries both, and `gate-brief`
renders the divergence at gate 0. "Predicted 7, observed 11" is a statement
about the corpus map's adequacy that nothing in this pipeline could previously
make. It does not say which reading was right — only that the thin view and the
thick view disagreed, which is the point at which a human can look.

### Slice coherence is a code judgment no test can rule on

`triage-slices` cuts the catalogue into byte-bounded slices by descending the
directory tree only where the cap forces it, clustering a container's elements
by digest signature before any byte split, and packing adjacent siblings.
Whether the cut it lands on is *meaningful* — whether `parsec/tests` is one
surface or
three — is editorial. `refs.check_slices` verifies that the plan and the shards
are the same total, disjoint partition of the catalogue, that each slice's
declared `bytes` recomputes from its own candidates, and that no slice exceeds
the declared cap. Every one of those holds identically for a partition that cuts
straight through the middle of a coherent subtree.

It matters because a slice is the unit a member reads, and a member's ruling is
only as good as the neighbourhood it can see. A slice assembled from three
unrelated subtrees invites a scoping judgment made against no coherent subject,
and it is also the configuration in which the near-duplicate residue below is
most likely.

Parked because the only instrument available is prose a human reads. Every slice
carries a `label` naming what it drew from, and `gate-brief` renders the slice
table together with every group the slicer split across more than one slice.
Measured on the four real catalogues, the labels came out legible —
`apps/splitwise +spotify +supervisor +todoist +venmo`, `domains +environment
+evaluator +gym`, `voice` — which is evidence that the cut tends to follow
structure, not proof that it did on any particular run. A mechanical coherence
check would have to know what the target's surfaces are, and that is the
judgment the pipeline exists to make rather than a fact it can look up.

### Two near-duplicate candidates in different slices are both admitted

An `rb-triage-rule` member reads one shard and never a sibling's. If two
candidates say substantially the same thing and the slicer put them in different
slices, each member rules on its own candidate on that candidate's merits, and
both are admitted. The single dispatch this family replaced could in principle
have folded one into the other; no member can, because the comparison it would
need is the one thing its shard does not contain. This is the residue of
slicing, and it is the thing slicing costs.

It is **over**-admission, and the difference from an invisible absence is the
whole reason it is tolerable. Every candidate still reaches a member and still
gets a reasoned, per-candidate disposition, so the cut drops nothing and causes
no decline. What it spends is extraction budget: a duplicate admitted twice
becomes two inputs, two `extract` dispatches, and two claim sets saying the same
thing. And the spend leaves evidence — `claim-utilisation` reports each input's
cited/total claim count for a human to read at gate 1, and a redundant input is
precisely the shape that surfaces there as claims nothing cited.

Resist the argument that this is the same class of loss as the digest's
blindness. A digest that omits the fact triage needed can make triage *decline*
something valuable, and that decline is indistinguishable, from every downstream
artifact, from a corpus that never held it. A slice boundary cannot produce that
outcome at all: its failure mode is one candidate too many, in the direction
that leaves a trace. Claiming kinship between the two would launder a recorded
over-admission into the same bucket as an unrecoverable absence.

Mitigated twice, and neither mitigation eliminates it. A container's elements
are clustered on their digest signature before any byte split, so near-duplicate
families land in one member's slice by construction rather than by luck of where
a byte count fell — that mitigation is conditional, and the entry below states
the condition. And every slice records provenance: for each group it draws from,
how many of that group's candidates are in this slice, how many exist in total,
and which other slices hold the rest. A member holding 42 of 500 elements that
share one signature can therefore say so in a disposition's `reason` instead of
ruling as though it held the whole family, and gate 0's brief flags every group
that was split. That converts an invisible over-admission into a recorded one,
which is the property a code-side pair filter could not have offered.

### Signature clustering is conditional, and specific to traces

The clustering mitigation above keys on `heuristics_fired` and `names`, and only
a `trace` digest carries either. Three regimes, and the difference between the
one that was observed and the two that were constructed matters:

- **Measured, on a real 130-element trace capture.** 44 distinct signatures, and
  the large clusters are the near-duplicate families a human would have named by
  hand: 18 AAP2-investigation elements, icinga-streaming variants at 10+9+8+4+4,
  9+3 babylon, 9 provisions-db. The fact the clustering exists to protect is in
  the same capture — `error_markers`, the digest's only structural failure
  signal, fires on **exactly one** of the 130 elements, and that element is the
  run's only evidence of what the target does when something goes wrong.
  Clustering makes it a singleton by construction, so it cannot be swallowed as
  a duplicate by a member that never saw its peers.
- **Constructed, not observed: 500 identical signatures.** Clustering
  degenerates to byte-splitting — one cluster larger than any slice, cut where
  the bytes ran out — and slice provenance is the only thing left saying so.
- **Constructed, not observed: 500 distinct signatures.** Clustering degenerates
  to arbitrary packing: every element is its own cluster, and the boundaries
  fall wherever adjacency and the cap put them.

Those last two are synthetic catalogues built to probe the packer, not corpora
anybody surveyed. They say what the algorithm does at its limits and nothing
about how often a real corpus sits there.

On a corpus whose container elements classify as `other` rather than `trace`,
the mitigation does not apply at all — such elements cluster on skeleton shape
alone.

The finding recorded as [the chat-trajectory
skeletons](findings.md#the-chat-trajectory-skeletons) was read as an instance of
that, and the reading was wrong twice over. Measured on the skeleton digests
those 200 tau2 chat trajectories used to get, the digests were **39 distinct**,
largest identical group 18, differing only by message count — not identical, as
this entry previously said. They no longer get a skeleton at all: they classify
`trace`, and their digests carry `names`, which is where the 68 toolset
signatures in the entry below come from. So the conclusion cannot rest on a
skeleton carrying neither `heuristics_fired` nor `names` — it rests on the
grouping key described below, which holds before and after.

The second correction is the ordering. The projection that made the
chat-trajectory skeletons look downstream of this design — roughly 5,425
candidates and ~2.9MB, past both of `survey`'s caps — holds only if chat
trajectories *explode* into one candidate per message. They should not: a
trajectory is one episode, in which message 7 is unreadable without 1 through 6,
which is the same shape the OpenAPI ruling keeps whole. Measured for the
file-level digest instead: 443 candidates unchanged, a 472,799-byte catalogue
against a 444,355-byte baseline, 7 slices. The candidate count does not change
at all and the byte figure barely moves, so there is no ordering dependency in
either direction.

That "should not" was a ruling with nothing enforcing it, and the gap was not
theoretical. The trajectory files those figures were taken on are the stripped
projection, whose per-file key intersection is one key (`role` alone, measured),
so `explode` declined them by luck of what the projection happened to drop
rather than by any rule about conversations.

Measured on the four metadata-rich airline result files under
`data/tau2/results/final`, and scoped to them by name because the totals vary
per file: the per-episode key intersection is exactly 4 on all 200 episodes,
every episode carries at least 3 messages, and so 200 of 200 satisfy
`EXPLODE_MIN_COMMON_KEYS` in all four. The fragmentation this paragraph called
impossible happened, and only its size varies — 4,374 to 5,800 message rows, so
4,574 to 6,000 candidates against a `--max-candidates` default of 500, an order
of magnitude past the cap in every one. The count is not even the worst of it:
the file candidate is the only row carrying the behavioural digest, and
exploding it marked that row inadmissible while admitting one row per turn, each
classified `other` and digesting to a one-turn skeleton.

`survey`'s corpus loop now declines to explode any payload
`digest.is_message_list` admits, so the ruling is the code's rather than this
entry's. The gate is on that shape and deliberately not on `kind == "trace"`: a
list of `{spans, trace_id}` records classifies `trace` too and must keep
exploding, and all three of this repository's exploding JSON fixtures are
`is_message_list == False`.

What does not change is which grouping key those candidates get. They are corpus
candidates, not container elements, and `slices._signature` clusters only an
oversized container's elements — so signature clustering still does not reach
them, and they are grouped by `(root_index, dirname)` exactly as before.

### A chat trajectory cannot say whether it succeeded

`rb-triage-rule` §3 step 2 rules that "a failing trace is almost never a
near-duplicate of a successful one", and near-duplicate ruling is the dominant
task on a corpus of 200 trajectories carrying 68 distinct toolset signatures.
The fact that decides it is not in the file.

Measured on `tau2-bench`. The 200 trajectory files under
`data/tau2/trajectories` are a projection of the `simulations` records inside
`data/tau2/results/final/*.json`, and the projection dropped everything that
scores the episode: each simulation record carries `reward_info` — a `reward` of
1.0 or 0.0 — plus `start_time`, `end_time`, `duration`, `task_id` and `trial`,
and the trajectory keeps only `messages`.

**That reward split is per result file, and the figure this entry used to state
unqualified was one file's.** It read "`reward` is 1.0 for 100 records and 0.0
for the other 100", which is the `claude-3-7-sonnet` airline file; across the
four airline files the splits are 100/100, 112/88, 101/99 and 118/82. The 200
files this entry is about are the 112/88 one, and that is established by content
rather than by the directory's name: their non-system role counts are exactly
the `gpt-4.1` airline file's — assistant 2,183, user 1,268, tool 1,531 — and its
4,982 messages plus one prepended `system` turn per episode give the stripped
set's 5,182 exactly. No other airline result file matches that triple. Nothing
in the entry's argument moves — what the projection drops is the scoring,
whatever its distribution — but an unqualified count invites a reader to open a
different one of the 26 result files and conclude the record is wrong.

So the digest's silence here is honest rather than thin: `status` cannot fire
because no key in `_STATUS_KEYS` appears in any of the 5,182 messages, and
`error_markers` fires on 0 of the 200 because the structural error-key check
finds nothing. The only failure signal the file carries at all is a tool result
whose `content` begins with an error sentinel, present in 12 of the 200 —
nowhere near the 88 that scored 0.0 — and reading it is the value inspection
`_has_error_marker` was deliberately narrowed to exclude.

That 0 of 200 holds and stays — re-measured on the same 200 stripped files, it
is 0 both before and after the fix below. What it does not describe is the
metadata-rich airline file they were projected from and its three siblings, on
which the same check measured the exact opposite — and for a reason that was a
defect rather than a difference in corpus. Those messages carry a top-level
**`error: False`**, a field whose whole content is that nothing failed, and
`_has_error_key`'s emptiness guard tested `value not in (None, "", [], {})` — a
tuple omitting `False`. So the key fired on **200 of 200 episodes in all four,
including every episode that scored `reward` 1.0**, and `error_markers` reached
triage through `heuristics_fired` as a found fact about every successful
episode.

No count of those successful episodes is given on purpose: it varies by file
(100, 112, 101 and 118 of 200), and the finding is that success and failure had
become indistinguishable rather than how many of each a file holds. Not thin but
backwards, and the one assertion `rb-triage-rule`'s near-duplicate step must
never be handed, since it says failure everywhere.

Fixed by adding `False` to that tuple, which covers a zero count with it because
`in` compares by equality. The fix does not blanket-silence the heuristic: on
those same four files it still fires on 15, 12, 37 and 10 of 200 — same file
order as the splits above — where a genuine error-shaped value is present. And
the 0 of 200 above is unaffected either way, since the fix only ever removes a
firing.

The authoritative artifact is reachable in principle and not admitted in
practice, for a third independent reason: `results/final/*.json` is
`{info, simulations, tasks, timestamp}`, so `explode` refuses it — the top-level
dict's values are not all dicts, and a container whose records sit under one key
is invisible to explosion. Its existing skeleton digest is unusually good (43
nodes, untruncated, showing `/simulations` as `array[200]` carrying
`reward_info`, `messages` and `start_time`), so a triage member could rule on it
and request a projection. Exploding it is not affordable today regardless: the
per-record canonical size is **mean 38,723 bytes, max 111,626**, against a
65,536-byte slice cap, so `survey`'s row check would exit 2.

Parked, not fixed. Ruling: near-duplicate ruling over a chat-trajectory corpus
is unsound in a way no digest change repairs, and the fix — teaching `explode`
the records-under-a-key envelope — must wait for the row-bytes and
catalogue-bytes problem it creates.

### A trajectory wrapped in an envelope digests to almost nothing

The shape one key away from the fixed one is unrecorded here: the same
conversation with an envelope around it. Measured on one conversation of four
messages — a system policy, a user request, an assistant tool call and a tool
result:

- As a bare list — `[{"role": ...}, ...]` — the digest carries `element_counts`
  with the per-role breakdown, `request_text`, and `names` naming the tool the
  assistant called. `heuristics_fired` lists all three.
- Wrapped as `{"trace_id": "t", "messages": [...]}`, the same conversation
  digests to `element_counts: {"messages": 4}` and nothing else. No tool names,
  no request text, `heuristics_fired` listing `element_counts` alone.

The cause is the one the producer's own comment already documents for why it
walks each message rather than the list: the dict producer spends its depth
budget on the envelope, so `tool_calls[].function.name` sits one level out of
reach. Its counts heuristic still finds `messages`, which is why the wrapped
digest is not empty — it is worse than empty, because a row that carries a count
and no names looks like a thin episode rather than like a digest that could not
see one.

Classification is what routes it there, and it does so correctly. Both
`intake.classify` and `survey.classify_payload` call the wrapped payload above
`trace` on its `trace_id`, so the candidate is recognised as the capture it is
and then handed to the producer that cannot read it. Measured on the same
conversation with the envelope key dropped, `{"messages": [...]}`: both
classifiers say `other`, so that one does not reach a trace producer at all — it
gets the skeleton, which shows `/messages` as `array[4]` and one message's keys.
Neither outcome carries a tool name.

Parked, not fixed. Ruling: the fix is real and small — have the dict producer
check each `_lookup_scopes` value for a message list and hand it to the
message-list producer — and it is out of scope here for the reason that producer
already gives against widening `_REQUEST_KEYS`. It changes the shared dict
producer for every capture carrying a message list under a scope key, which
obliges re-measuring what those digest to, and there is no corpus of wrapped
trajectories here to measure it against: the trajectory files
this work was driven by are bare lists, and the envelope shape above is
constructed rather than observed. A change to the shared producer justified by a
payload nobody captured is the kind of unfalsifiable widening this register
exists to catch.

### The catalogue digest is the single point of failure for triage

Every triage decision rests on the per-candidate digest `rubrica survey`
writes. That digest is produced by code that cannot know the target, and its
insufficiency for a given candidate is only visible when triage notices and
says so.

Mitigated rather than eliminated, in two ways that are both worth knowing at
gate 0: `rb-triage-rule` has a `digest_insufficient` decline it is expected to
use, and the catalogue records which heuristics fired for each candidate, so a
human can see what the decision was made from.

Parked because the alternative is triage reading the candidates themselves,
which is the cost the digest exists to avoid — and at a few hundred candidates
that is the difference between a barrier a model can hold in context and one it
cannot.

**The arithmetic that used to sit here was three times optimistic.** It sized a
barrier over several hundred candidates at "roughly 400 bytes of digest each".
Measured on the 595KB / 351-candidate `parsec` catalogue that motivated the
staged family: the mean candidate row is **1,645 bytes**, the mean digest
**1,186**, and digests are **72%** of the `candidates` array. So the barrier was
most of a megabyte of digest, and `--max-candidates` — default 500, against an
observed death at 351 — was never going to hold it. Do not read those figures
onto the golden fixture: `tests/fixtures/toy/` is a three-file world whose rows
are an order of magnitude smaller (2,381 / 1,303 / 418 bytes), and an entry
citing a three-file fixture as evidence about real corpora would be exactly the
misattribution this project has had to retract once already.

That correction is also this entry's own prediction coming true. It closed with
"if real corpora routinely exceed it, triage needs a clustering pass, and that
is a redesign rather than a parameter." They did, and that redesign is the
`triage-*` family: a code pass that cuts the catalogue into byte-bounded slices,
a fan-out that rules one slice each, an audit over the parts, and a code seal
that assembles the record. The prediction was right about the class of fix. What
it did not say is that the cut is itself a source of new limitations, which are
the entries directly above this one.

**The clamp that redesign required is a second truncation.** Boundedness by
construction depends on no single candidate row exceeding a slice cap — a slice
holding one candidate is already minimal, so no slicer can rescue an oversized
row. Measured before the clamp existed: `ec2-pricing-json`, a 2.7MB pricing
file, produced 261 skeleton nodes and 39,162 bytes in one candidate row, 6.8% of
the whole `candidates` array in a single entry. `digest.py` therefore caps a
skeleton's total node count (`_SKELETON_MAX_NODES` is 128) as well as its
breadth and depth, and `survey` now refuses a catalogue outright, exiting 2,
when any row exceeds one slice.

A digest can consequently be cut two ways rather than one, and both are recorded
in the digest itself: `keys_truncated` where breadth bit and
`skeleton_nodes_truncated` where the node budget did. That is the whole reason
this is a cost
rather than a defect — a truncation a prompt can see is a fact about the
candidate, and one it cannot see is a lie about it. What remains true is that
this adds a second place where a fact can be lost before any model reads
anything, in the artifact this entry already calls the single point of failure.
What it does **not** license: lowering `digest_body_chars` to make catalogues
smaller. That narrows the single point of failure in order to buy bytes; the
clamp exists to make a bound enforceable, not to make digests thinner across the
board.

### Only Python has a source parser, so the other declared languages digest as prose rather than structure

`intake._SOURCE_SUFFIXES` classifies eight suffixes as `source_code`, and
`_source_digest` reads exactly one of them: it parses with Python's `ast`, and
its own docstring forbids the regex scanner that would be the cheap way to widen
it. So a `.ts`, `.tsx`, `.js`, `.go`, `.rs`, `.java` or `.rb` candidate reaches
triage as `lines`, a `body_head` and `unsupported_language`, never as the
`defs` / `classes` / `assignments` a projection brief wants.

Until 2026-08-26 it was worse than thin: those files recorded `parse_failed:
true`, which asserts the bytes are broken. Measured on the parsec corpus
(`run-20260826-090456`): 135 of 135 `.py` candidates parsed and 0 of 5 `.js`
did, a split falling exactly on the language boundary, and `node --check`
accepted every one of the five. Both gate-0 deficiencies in that run, plus two
projection proposals, were downstream of the flag — each attributing to the
corpus a 101KB gap the digester had created, in language a human reviewer had no
way to challenge. The triage passes were not at fault: `digest_insufficient` is
the honest disposition for a candidate whose digest says only that it could not
be read.

The prose route and the `unsupported_language` marker are the mitigation, not
the fix: a reader can now tell "this digester has no parser" from "these bytes
are broken", and a triage pass has something it can rule on. What is still owed
is a language-aware digest, and it is a spec rather than a patch — no regex, one
real parser per language, and everything it emits inside this module's
bounded-output discipline. Two things a patch round must not miss: the
`headings` field is deliberately complete rather than truncated, so it is
dropped on this route (500 Ruby comment lines measured to 500 headings and
21,890 bytes in one candidate row, against the 65,536-byte cap a row may not
exceed without `survey` exiting 2); and `_source_digest`'s own bounds are now in
place, so a parser round inherits a bounded producer rather than having to add
one. `defs`, `classes`, `assignments` and `imports` are each capped at
`_MAX_SOURCE_NAMES`, every name is bounded by `_MAX_NAME_CHARS`, and
`source_names_truncated` reports either cut in the `keys_truncated` /
`skeleton_nodes_truncated` / `role_keys_truncated` family. That was the state
this entry recorded as owed and it is no longer owed: a parser over a file like
parsec's 101KB `static/app.js`, which carries on the order of 144 top-level
names, would emit 64 of them and say so. What a per-language round still owes is
the parser itself, and the `headings` ruling above it.

### Nothing reads a human's decision about which services to simulate

`rb-reconcile-services` groups the tools the target declares into the services one
simulator each would stand in for, and gate 1 is where a human rules on that
grouping — the pass is instructed to split when unsure precisely because two
services that should be one are two simulators a human can merge there. **No stage
reads the merge.** `rubrica decide` appends it to `decisions.md`, and no coverage
denominator, batch partition or instantiation narrows from it: a person who rules
at gate 1 that two of these services are one has changed the record and nothing
else. The one correction at this gate that does propagate is editing
`01-services.json` and re-running `rubrica synthesise-interfaces`, which re-derives
that service's document — and that is a correction to the grouping, not a reading
of a decision about it.

Parked with the ruling the design states: consuming a selection, and the
`denominator` narrowing that would accompany it, belong with the step that reads a
selection. `denominator` is `{version, capability_cells, goals}` under
`additionalProperties: false`, so a new exclusion reason is a deliberate change to
arithmetic four consumers narrow together — not a field one command can start
writing. Building the read ahead of that step would put something in the artifact
contract that nothing consumes, which is the shape a `service.derivation` field was
cut for in the same design. What keeps this from costing a fix round is that the
boundary is stated where the decision is made: `gate-brief --gate 1`'s services
section ends by saying that no stage reads a selection and that coverage does not
narrow from one, so a reader is told the limit before they act on the assumption
that it does.

### The drivable rule narrowed to tools listed in `services`

Measured on hermes `run-20261110-150134` the world model bound 117 capabilities
and its `services` listed 21 tools, every one named in full like
`mcp__builtin__jira_search`; only 7 of the 117 bindings matched one of those names
exactly, and the rest named things like `POST /api/sessions` — an HTTP route or a
function. All 117 counted as drivable, so the loop proposed, and the suite shipped,
tests for 110 capabilities no agent tool call can reach.

**The change is a deliberate narrowing of the arithmetic every consumer narrows
together**, the kind the entry above says a new exclusion must be, and it is made
in one place for that reason: `refs.drivable_cells`, through
`refs.binding_is_drivable`, now also requires a capability's `binding.tool` to be
exactly the name of one of `services[].tools[]` whenever the world model carries
a `services` key. Every consumer goes through that function and none keeps its own
copy:

- the sealed denominator (`reconcile.seal`, which now passes the services it
  folds in) and its recomputation (`refs.check_world_model`);
- the matrix check (`refs.check_coverage`), and the two functions that tell a run
  sealed under the older rule apart (`refs.narrowed_cells`,
  `refs.sealed_before_narrowing`);
- the worklist (`rounds.closable_holes`), the capability matrix
  (`rounds.capability_matrix`) and `score-seal`'s injected `unreachable` holes
  (`rounds.seal_score`);
- gate 1's counts and excluded list (`brief._excluded_lines`, `brief._cell_counts`),
  gate 2's drivability block and its "predates the rule" line
  (`brief.drivability_lines`, `brief._predates_rule_lines`), and the run summary's
  drivability table (`summary.coverage`), all three through
  `brief.drivability_counts` and `brief._drivability_class`;
- `emit_harbor.to_contract`'s backstop for a tool binding.

Sizing reads the sealed number.

**The rule has one branch per binding kind.** A tool binding (`kind` `"tool"` or
absent) follows the rule this entry describes. An artifact binding is drivable when
its `artifact_types` is not empty and every type in it is an output type of the
run's target pack — a type with the role `output`, or with no role, in the run's
copy `00-pack/target.json`. An input type, a type the pack does not have, or a run
with no pack makes it not drivable; with a pack that is not usable,
`reconcile-seal`, `propose-batches` and `score-seal` refuse (exit 2) rather than
count it so. A system binding names an endpoint or a
function the agent cannot call, so it is never drivable. The pack's output types
come from `refs.run_output_types`. Each consumer above that holds a run calls it
once and passes the result on as `output_types`; the ones that hold only a world
model take `output_types` as a keyword whose default is empty. So a call that
forgets it counts no artifact cell, with no error, and that is why each consumer
has its own case in `tests/unit/test_drivable_artifacts.py`.

Gate 1, gate 2 and the run summary print the three tool classes always, and each
of `drivable (bound to a target-pack output type)`, `bound to an artifact type, but
not to a target-pack output type` and `system (an endpoint or function the agent
cannot call)` only when a capability is in it; each class is counted on its own,
never as a difference. `score-seal`'s `unreachable` hole says that an off-pack
capability is "bound to artifact types the target pack does not write as output",
and that a system capability has "a system binding: an endpoint or function the
agent cannot call". A tool-only run gives the same numbers and the same text as
before, except the header of gate 1's excluded block, which now reads
"Capabilities excluded from the denominator (not drivable)", since an artifact
binding can be drivable too.

Three rulings on the tool rule, by the owner on 2026-11-23:

- **No `services` key keeps the older rule** — any `binding.tool` counts. The
  rule applies whenever the key is present, even as `[]`, since a present list is
  a pass's statement of which tools the agent has. This keeps the tau2 run and both
  committed `recorded/` world models valid without a paid re-record; it also means
  a run whose services pass never ran is still scored on the older, wider rule.
- **The match is exact**, with no prefix stripping or case folding:
  `suite/verify.py`'s `call_matches` compares tool names exactly and
  `rb-reconcile-capabilities` is told to copy them exactly, so a folded match would
  count a cell no emitted test can pass. A binding to `jira_search` against a
  service tool `mcp__builtin__jira_search` is therefore excluded, and that is
  intended — the remedy is to correct the binding at gate 1.
- **An excluded cell stays accounted for**, as a computed `unreachable` hole whose
  justification says the binding names something that is not a tool in `services`
  (an HTTP route or a function, for example). An unbound capability keeps the older
  "declares no `binding.tool`" text.

What this does **not** add, on purpose: a `check-refs` finding for "nothing
drivable" — the entry "A run with no drivable capability at all ..." records one
built and reverted, and this change makes that shape more common, not more
repairable by a re-dispatch. Exit codes are unchanged. Nor does it judge whether an
off-tool binding is the right capability with the wrong name or a surface the agent
genuinely cannot reach; that is semantic, and gate 1 prints the bound name beside
each excluded capability so a human can tell.

**Runs sealed before the change, with a `services` key, fail `check-refs` until
they are re-sealed and re-scored.** Their sealed `capability_cells` is the older
rule's count and their matrix scores the cells the rule now excludes, so
`check_world_model` reports the count mismatch and `check_coverage` one
`matrix scores undrivable cell` per such cell — 109 findings on autotrade
`run-20261109-145034`, and every one of the five autotrade runs failed the same
way, each sealed number matching the older rule exactly. The owner ruled on
2026-11-23 to keep the rule strict and **not** grandfather those runs, but to make
the cause and the fix plain: when the sealed number equals the older rule's count,
the one `/denominator/capability_cells` finding says the run was sealed before the
rule narrowed and names the fix (re-run `rubrica reconcile-seal`, then `score` and
`score-seal`); each matrix finding on a narrowed cell points at that finding
rather than repeating it, and none is suppressed; and `gate-brief --gate 2` adds
one line saying the run predates the rule. Exit codes are unchanged. The fix is
not free: `score` is a prompt stage, so re-scoring is a paid dispatch.

### `rb-orchestrate` has no rule for resuming a stopped run, or for a cut made at gate 2

A7 says what a stop at a gate is: present the artifact and wait. The walk does
not say what to do when the human answers. B4 says what lifts a blocking-gap
halt, and not where the walk picks up after it. For a run that resumes after a
gate or a budget stop it has no rule beyond reading `manifest.stages` for the
stages already recorded, and it has none for how a human's ruling at gate 2
that cuts a scenario reaches the scenario list. `rb-score` names no notice for
such a cut, so the reason it records is one it chose.

Measured on the epic-creator artifact run: the operator's words filled both
places. The first prompt named the stages not to dispatch again; each later
resume named where to continue, to a session that kept its history; and the
gate-2 message said to re-dispatch `rb-score` with the ruling quoted, run both
seals and leave `02-scenarios.json` alone (`rb-orchestrate/exercise.md`). What
the session would have done without those words was not measured.

This matters because without those words the nearest moves are the costly ones
or the unchecked ones. Reasoned: an orchestrator that starts the walk again
from B0 dispatches stages the run has paid for, and one that edits
`02-scenarios.json` by hand rules on a scenario's status, which only
`rb-score` may do.

Parked as owed. The cut is the same move as a rejection, a ruling by
`rb-score` and both seals, so it needs a sentence in B7 and a notice kind in
`rb-score`. The resume rule is wider, because it has to say, for each place a
run can stop, where the walk picks up.

### The gate-3 brief names only the rejections `calibrate` caused

On a run with an artifact scenario, `gate-brief --gate 3` lists each
`failed_calibration` rejection by id (`brief._calibration_lines`). A scenario
rejected for any other reason is not named. One rejected after a re-challenge
`re-seed`, with its one re-dispatch spent, shows only as a `re-seed` in the
verdict tally, which reads as a repair still to come, and one rejected before it
had a verdict, after an `rb-instantiate` refusal or a cut at gate 2, does not
show at all. Measured on the epic-creator artifact run: the brief named 3 of the
12 rejected scenarios, and the 5 `re-seed` verdicts in its tally were all on
scenarios already rejected.

This matters because gate 3 is the last human look before `emit`, and the
brief is the page that human reads first. The other rejections are in
`02-scenarios.json`, with their reasons, for a reader who knows to look.

Parked for the reason the flag tally in "An understated `hop_depth` is flagged
and cannot be repaired" is owed: a list of every rejection is a new section of
the gate-3 brief, which means updating `docs/reference/cli.md` and the
accuracy test that guards it. The calibration block names what calibration
did, which is all it was built to name.

---

## Before you file a bug against the check layers or the CLI

Every entry here is real, and several are unreachable through the deterministic
pipeline — which is why they are ranked below the ones above, and not why they
are still open. A defect that was equally unreachable has been fixed here
before, so reachability alone is not the test. Each entry says which it is. The
[exit-code contract](../reference/cli.md) is what several of them are measured
against, and it is worth reading first: a `1` is a repairable stage defect, a
`2` means retrying cannot help, and the orchestrator branches on the
difference.

### `refs.py` never checks a `machine:` invariant's field names against the entity's declared fields

The invariant loop in `refs.py` iterates exactly `("collection", "of")` and
checks those two against the world model's declared collections. The other five
keys a `machine:` invariant can carry — `field`, `local_key`, `foreign_key`,
`order_by`, `source_field` — **are checked by nobody.** The schema requires all
five to be non-empty strings and cannot tie any of them to a declared field
name, because a field name is a fact about the entity being referenced.

So a typo in any of the five is caught only coincidentally: by an invariant
message about a record missing a field, and only if the seed happens to hold
records at all.

One of the five is worse than the others. `invariants.py` reads a record's
`source_field` as `r.get(source_field, "")` — a `""` default where every other
key goes through `_field`, which returns a `MISSING` sentinel. A mistyped
`source_field` therefore compares against a join of empty strings and produces
**no diagnostic at all**, not even a coincidental one; it is caught only by a
string mismatch happening to differ.

Parked, and the shape of the ruling matters: fixing the sentinel narrows one
symptom, while **the check that would remove the whole class is the missing
one** — and it is a perfectly checkable check, because the entity's
`fields[].name` set is right there in the same object. So if you are going to
touch this, write the field-name check rather than the sentinel. It is latent
today because the golden fixture uses no `join` invariant, and adding one
purely to reach the sentinel bug would be building a fixture to exercise a
fix nobody is making.

### `verify_artifacts.py` never checks a field name or an edge kind against the target, nor the target's own keys

`check()` holds an artifact task to its closed vocabulary: every assertion
kind and selector part is checked, and a misspelt assertion, selector or task
key is refused. The names *inside* those keys are not. A field name in a `where`,
`not_where`, `has`, `lacks` or `field`, and an edge kind in a `via`, are taken
as written, and a misspelt one reads as absent rather than as wrong: a `where`
on a field no record carries selects nothing, and a `via` naming a kind no edge
has reaches nothing. The assertion's verdict then follows from the typo, not
from the agent's files. Usually that makes it false for every agent, a required
fact nobody can meet or a forbidden one nobody can trip, where it should have
been refused as a misspelt key is. Measured on the verifier's own toy target: a
`count` whose `where` names `aera` for `area`, and a `reach` whose `via` names
`neeeds` for `needs`, each passed `check()` and failed on a graph where the
correctly spelt assertion held.

Nothing declares the names to check them against. `rubrica-target/v1` names
some of each artifact type's fields (the required ones, the enum fields and the
vocabulary fields) but never all of them, and of the edge kinds only those that
must be acyclic. To the verifier, an optional field that no record happens to
carry and a misspelt one look the same.

The target's own keys are not checked either. Its required keys are, since a
missing one is refused, but its optional keys and each artifact type's are
left open, so a misspelt one reads as absent and silently turns its check off.
Measured on the toy target, and `check()` refused neither: `acyclic_edge` for
`acyclic_edges` took a run whose edges of that kind form a cycle from validity
0.0 to 1.0, and `enum` for `enums` on an artifact type took a run whose one
record lacks its enum field from 0.8 to 0.9. They stay open because a target
pack carries descriptive keys the verifier never reads, such as a `target` and
a `source` at its top and a `role`, a `path`, an `id`, `references` and
`derived_fields` on its artifact types, and closing the keys would refuse a
correct pack.

Both halves were parked until `check-refs` could ground an artifact task. The
checks belong there, not in `verify_artifacts.py`: the verifier sees only its
three inputs and must never import rubrica, so it has no world model to ask
what a type's fields are, and no declared list to tell a descriptive key from a
misspelt one. The judge that the agent-eval-harness dataset ships,
`rubrica_judge.py`, has no world model either: like the verifier, it imports
only the standard library and never imports rubrica. It loads the verifier and
the pack's `parse_output.py` from its own folder, and that parser may import
more, so what the parser imports must be installed where the judge runs: in
the harness's Python, and, for the replay of `rubrica smoke`, in the Python
that runs rubrica. `check-refs` now reads the run's pack and grounds every
literal of an artifact task, but it checks no field name and no edge kind either. A
misspelt field is caught only by accident: a schema literal under it finds no
values in the pack for that field, and that is a finding. A seed literal under
it is not caught. Measured on the toy artifact run (`tests/toy_artifact.py`):
a `where` whose seed literal sits under `aera` for `area` left `check-refs` at
exit 0, and one whose schema literal sits under `knid` for `kind` gave one
finding, `the pack lists no values for item.knid`. Nothing declares every field of a
type, so the field-name check is still owed, and it needs that list first. A
person writes the target, but `rb-instantiate` writes an artifact task, so a
misspelt field in a task can now come from a stage. `check-refs` catches it
only by the accident above. `calibrate` catches it when the misspelling changes
a score the gate checks, but it checks no field name either.

### A literal that the seed holds only inside a longer text cannot be grounded

`check-refs` grounds a literal of an artifact task in one of two ways. A seed
literal's pointer must reach a scalar equal to its value. A schema literal's
value must be one that the pack allows for its field, in the type's `enums` or
its `values`. A value that the seed holds only inside a longer text, such as a
team name that occurs only in a strategy's prose, meets neither rule. A pointer
reaches a whole field, never a part of its text, so it reaches the whole text,
which is not equal to the value. And a pack lists values for a field only when
the target's own schema code fixes them, so a free name such as a team's is in
no list. So the literal is reported as not grounded. A task fact that needs
such a value cannot pass `check-refs`. It has to be dropped, or rewritten to
use only values the seed holds as scalars, which changes what the task tests.

Measured on the epic-creator example, which is outside this repository. One
task translated from epicbench has the forbidden fact "no epic owned by
NVIDIA". The name occurs only in the prose of the strategy's problem
statement: it is no scalar of the seed, and no value that the pack allows. The
example drops the fact. Its task then has one forbidden fact left, and
`calibrate` refuses it: the `fabricate` probe scores 0.5, above its limit of
0.35 and above `mute`'s score. The same task passes `calibrate` with the fact.

This matters because a fact the source task tested is lost, and with it some of
the task's power to tell a wrong output from a right one. It matters most for a
task translated from an existing benchmark, whose facts were written before
this rule existed.

It is parked, and the ruling is that a literal that cannot be grounded is fixed
in the task, never in the check. A rule that grounded a value found inside a
text would let a task require a fact that the seed states only in prose.
Whether a word in a sentence names a team is a judgment about meaning, and
layer 2 does not make judgments about meaning, for the reason "Layer 2 checks
that an element *references* a resolvable claim, never that the claim
*supports* it" gives. A literal does ground when the seed holds the value as a
scalar of its own, in a field that an input type declares.

### Layer 1 does not check an artifact instance's task or references

`validate.STAGE_ARTIFACTS` gives the `instantiate` stage two kinds, `seed` and
`expected`. An artifact instance holds a `task.json` and two references in place
of an `expected.json`, and a run whose every instance belongs to an artifact
scenario owes no `expected.json`. But the kinds of those three files,
`artifact-task` and `reference`, are in no `STAGE_ARTIFACTS` row, so
`validate --stage instantiate` does not check them. `check-refs` holds all three
to the verifier's own rules, so their content is checked, but only there.

It is parked. `rb-instantiate` writes artifact instances, but its contract
still names only `seed` and `expected` under `schemas`, so the stage declares
no other kind for `validate --stage instantiate` to find. A row that asked for
a `task.json` would make every tool run's `validate` ask for a file it should
not have.

### `check-refs` asks for no calibration verdict until `calibrate` has run

`calibrate` is a code stage now, between `challenge` and gate 3. `rubrica
calibrate --run` writes one verdict per active artifact instance, at
`05-calibration/<scenario-id>.json`, and `validate --stage calibrate` asks for
each of them. `gate-brief --gate 3` shows the verdicts, and says "calibration
not run" when `05-calibration/` does not exist. `check-refs` checks the verdicts
only once that directory exists: then each active artifact instance must have a
verdict that is current and passing (see
[`calibration`](../reference/artifacts.md#calibration)). A run where nobody ran
the stage has no `05-calibration/`, and `check-refs` asks for no verdict there.

A run can hold artifact tasks. `intake --pack` copies a pack into the run as
`00-pack/`, and an artifact instance holds the files `calibrate` reads, under
the names it reads (`calibrate.TASK_FILES`). `check-refs` checks each artifact
instance: its files, its seed, its task and every literal in it. But it never
runs the pack's gate, so until the stage has run, an instance can pass
`check-refs` and fail the gate. The entry "A literal that the seed holds only
inside a longer text cannot be grounded" gives a measured case. A person can
also run the gate on one instance by hand, with the run's `00-pack/` as `--pack`
and the instance directory as `--task-dir`. Measured on the toy artifact run, by
hand: both instances passed, each verdict was written into its instance
directory as `calibration.json`, and `check-refs` still exited 0, since it does
not read that file. With `--run`, both verdicts went to `05-calibration/`, and
`check-refs` exited 0, since both were current and passing. After one value in
an instance's `seed.json` was changed, `check-refs` exited 1 with one finding,
on that instance's verdict, saying that it is out of date (measured).

This matters because only the driver makes the gate run. `rb-orchestrate` runs
the stage on a run with an artifact scenario. A run driven by hand that skips
it passes `check-refs` with instances that may fail the gate, and only the
"calibration not run" line at gate 3 says so. A `--task-dir` verdict on disk
does not prove that the task's current files passed either. A run removes an
older verdict before it checks that `--pack` and `--task-dir` are directories
and before it reads the pack or a task file, so a run that stops at any of
those leaves none. A run refused for the flags themselves (a blank flag, any
argparse error, or a refused `--out`) stops before the removal and keeps an
older verdict. And the files can change after a run writes its verdict. A
`--task-dir` verdict records nothing about the files it read. A `--run` verdict
records the sha256 of each in `inputs`, and `check-refs` compares them with the
files on disk.

It is parked. `check-refs` asks for verdicts only once the stage has run, for
the reason `check_verdicts` waits for `05-verdicts/`: before then it would
report every instance as missing its verdict, and the orchestrator would spend
its one repair attempt on a problem that is not there.

### No method makes a `differ` assertion true

The `fabricate` probe makes every forbidden assertion of a task true. Each
assertion kind has a method for that, except `differ`, which holds when two
selections are both non-empty and are not the same set. So a task with a
forbidden `differ` gets one finding against `task.json`: `fabricate: <id>
cannot be made true: no method makes a differ assertion true`. The `fabricate`
probe is not built, and the task fails the gate. Measured on the toy task
(`test_a_forbidden_differ_cannot_be_fabricated` in
`tests/unit/test_calibrate.py`).

This matters because such a task fails the gate even when it is correct. The
only repair is to rewrite or drop the forbidden assertion.

It is parked because the tasks this gate was built against have no forbidden
`differ`, so no method was needed to pass them. The failure is loud: the task
gets a finding that names the assertion, so no task passes in silence. A
method would need a rule for which of the two selections to change, and how,
for any two selectors. Nobody has written that rule, because no task has
needed it. Reasoned, not measured.

### The pack's code runs in-process, with the caller's rights

`pack.load_pack` imports a target pack's modules into the process that runs
`calibrate`, and `calibrate` calls their functions there. Nothing sandboxes
them. A pack's code can read and write every file the caller can, start
processes and open network connections. Nothing times a call out either, so a
`parse` that never returns hangs the command. The loader keeps one pack apart
from another (each module is imported under a name unique to its path, and
nothing is added to `sys.path`), but it does not keep a pack apart from its
caller.

This matters because naming a pack runs its code. A pack from a source you do
not trust can do anything you can do.

It is parked because a pack is trusted the way this repository's own code is:
a person reviews it before naming it. Its parser is the one piece of
target-specific code in the scoring path, so a pack that cannot be trusted
gives scores that cannot be trusted, with a sandbox or without one. A sandbox
would also put a process boundary and a wire format in front of every render
and every parse, and one gate run makes many of each. Reasoned, not measured.

### Each output format carries one binding kind

`rubrica emit` has two output formats, and each carries one kind of scenario.
The default, `harbor`, writes the tool scenarios as Harbor packages in
`06-suite/`. `--format aeh` writes the artifact scenarios as an
agent-eval-harness dataset in `06-dataset/`. So tool tasks are not in the aeh
dataset, and artifact tasks are not in Harbor. A run with both kinds is emitted
once in each format, and its tests ship as two outputs for two platforms. A
scenario that names an artifact-bound capability beside one of another kind is
in neither, and `check-refs` reports it. Each emit names the scenarios it does
not carry in a note on stderr, not a finding (`docs/reference/cli.md`, under
`rubrica emit`).

This matters because a team that runs its agent on one of the two platforms
gets only the part of its tests that platform's format carries: the tool tests
cannot run in agent-eval-harness, and the artifact tests cannot run in Harbor.

Parked because each missing pair is work of its own. A tool task in the aeh
format needs the agent's transcript, since that is what Rubrica's tool verifier
scores, and the harness hands its judge the files the agent wrote and the
case's annotations, not the transcript. Its tools would also have to be set up
in the harness's workspace. An artifact task in Harbor needs a test script that
runs the artifact verifier on the files the agent wrote, in a container that
has the target and the libraries the pack's parser imports. Reasoned, not
measured.

### The replay tests the shipped judge only on files Rubrica rendered

`rubrica smoke` replays each probe calibrate scored through the judge that
`06-dataset/` ships, and reports each probe where the judge's score and
Rubrica's scorer's differ (`docs/reference/artifacts.md`, under `replay`).
Every file it hands the judge was written by the pack's own `render`. So the
replay shows that the shipped judge reads what the renderer writes the way
Rubrica does. It does not show that the judge reads what an agent writes. A
parser that misreads output the renderer never produces, such as other
spacing, another field order or an extra file, passes the replay, and the
judge then scores an agent's output wrongly with no finding. And both sides
call the same pack `parse`, so a parse bug that gives both the same wrong graph
passes too.

The replay also calls the judge in three ways the harness does not. It hands
the judge the case's `annotations.yaml` read as JSON, not through the
harness's YAML loader, so a value that the two loaders read differently is not
tested. It keys each file by the path `render` gives it, not by the harness's
`<output>/<rel>`, which depends on the outputs the target's base eval config
declares, so a judge that would not find a file under the harness's key still
passes. And it runs the judge in the Python that runs Rubrica, not in the
harness's, so a library the pack's parser imports that the harness's Python
lacks, or has at another version, is not caught.

This matters because the dataset's scores are the judge's scores of agent
output, and an agent's files can vary in exactly the places where the
renderer's never do. A clean replay is evidence that emit shipped the judge,
the pack files and the target it should have. It is not evidence that the
parser is right, nor that the judge finds its files and reads its annotations
as the harness hands them.

Parked because the parser is the target's code, in its pack, and how it reads
an agent's files is the pack's contract to keep. A test of the parser needs
files the renderer did not write: real agents' output, or a generator that
varies the layout. Smoke reads neither, and nobody has designed the
generator. Closing the three gaps needs the harness itself: its YAML loader,
which Rubrica's own code does not import, the target's base eval config, and
the harness's Python. Smoke has none of them. Reasoned, not measured.

### Nothing checks that an artifact instance's references differ in structure, or that its `rationale.md` exists

`rb-instantiate` tells a member to make the two references two different
plans, unless the scenario allows one structure only, which the member then
says in `rationale.md`. `calibrate` scores each reference, and `check-refs`
checks each file it reads, but nothing compares the two references with each
other, and no gate asks for `rationale.md`. Measured on the epic-creator
artifact run: one instance's references were one plan with its file ids
swapped, and another instance had no `rationale.md` until its calibration
repair wrote one; both passed every gate (`rb-instantiate/exercise.md`).

This matters because the two references are how the gate shows that a task
accepts more than one correct output. Two that are one plan show that it
accepts one, and the gate passes on that. A missing `rationale.md` is a missing
account, for a human, of why the world is what it is.

Parked because the structure rule is a judgment the verifier has no terms for:
what makes two plans different, and when a scenario allows only one, is the
member's call, and a check could only restate it. A presence check for
`rationale.md` is cheap and has not been written; it is recorded here so that
it is not taken for one that exists.

### `rb-instantiate` is not told that a reference is scored after the pack's round trip

`calibrate` renders each reference to files with the pack's code, parses the
files back, and scores what the parse returns; a reference that the round trip
changes is a finding against that reference (`docs/reference/artifacts.md`,
under the target pack). `rb-instantiate`'s account of what `calibrate` checks
says each reference must score 1.0, and not in which form. Nothing a member
reads says what a pack's round trip keeps and what it loses, so it learns that
from `calibrate`'s lines, after `rb-challenge` and with one re-dispatch left,
or by reading the pack's code, which no `reads` names. Measured on the
epic-creator artifact run: most of the first `calibrate`'s failures were
round-trip changes, and that run's pack leaves out of a parsed record every
field whose value is false, zero or empty, so a reference that needs such a
value cannot pass at all (`rb-instantiate/exercise.md` names the scenario it
cost).

This matters because a correct reference fails the gate for a reason its
writer could not see, and the repair spent finding out is the only one the
instance gets. Under a parser like that one, the finding names a reference that
no edit can make pass.

Parked in two halves. The parser is the target's code, in its pack, and its fix
belongs there, not here. The sentence `rb-instantiate` lacks is cheap, but what
a given pack's round trip loses is a property of that pack, so the sentence
could warn a member that a change is coming without saying which; a pack format
with a place to say it is the fuller fix, and nobody has designed one.

### `calibrate --task-dir` lets a stage write outside its `writes`

`rubrica calibrate --task-dir <dir> --pack <pack>` grades one task and writes
its verdict to `--out`, or to `calibration.json` in the task directory. It
refuses an `--out` that is a task file, that lies inside the pack or that is
not a regular file, and writes to any other path the caller can write.
`rb-instantiate` does not invoke it, but a dispatched stage may run any
`rubrica` command, and this one says whether an instance will pass. Measured on
the epic-creator artifact run: members ran it on their own instances hundreds
of times, with `--out` at scratch files in the run root, in instance
directories, in a scratch directory, and once at the instance's own verdict
under `05-calibration/`; outside the run, in the compute node's temporary
directories and, twice, in a cache folder in the operator's home directory,
where both files stayed after the run until the operator deleted them. Their
attempts to delete the scratch files were denied, and the operator moved the
files out of the run by hand. One member also wrote its instance's files
through shell redirects rather than `Write`.
Another, in a calibration repair, pointed `--out` at its own instance's
`rationale.md` ten times, and each run wrote `calibrate`'s verdict over that
file. The member wrote its own text back before it finished, so the file the
run ended with is its own (`rb-instantiate/exercise.md`).

This matters because a stage's `writes` bounds its `Write` tool and not the
commands it may run, so a write made through one of them is outside the bound,
and an audit that reads a transcript's `Write` and `Edit` calls does not see
it. The files then stay: no stage removes a stray verdict, and a member cannot.
And a verdict can replace a file the instance's contract requires. Nothing
stops that: `rationale.md` is not one of the four task files `calibrate`
refuses as an `--out`, and `rb-instantiate` does not invoke the command, so it
says nothing about where its verdict goes.

Parked because the narrow fix does not close it. Refusing an `--out` outside the
task directory would stop the verdicts written to the run root, to `scratch/`
and outside the run, but not the 185 of the 470 calls with an `--out` whose path
lay inside an instance directory, which is a task directory, the ten over
`rationale.md` among them, nor the redirects, and naming the command in
`rb-instantiate`'s `invokes` would make a member's self-check part of the stage,
a ruling about the walk (whether a member should grade its own instance before
the challenge does) that nobody has made.

### A probe can carry a validity penalty from the sentinel value; it is recorded, not refused

When a probe changes a field to a value outside a given set, it can offer up
to three values: the first such value in the task's vocabulary for that field,
the first in the target's enum for it, and a made-up value. The made-up value
takes the shape of the values present, the ones to avoid and the ones the
plan's records carry in the field: a number past the largest one for a field
whose values are all numbers, a list of one item for a field in `list_fields`,
and otherwise `rubrica-probe-value` (`probes.PROBE_VALUE`), or
`rubrica-probe-value-1` and on when that one is present. For a field in
`list_fields` the listed values come as lists of one item too. A made-up value
is in no vocabulary and no enum, so a record that carries it in a vocabulary
or enum field costs a validity penalty. The probe then scores low partly for a
reason other than the assertion it tests. A method that keeps only one value
takes the first one offered. A method that compares the candidates keeps the
one that scores highest, and the sentinel can win there, penalty and all.
Measured on the toy task: to make `r3` false, `wrong_r3` could write the
listed area `docs`, but that would make the forbidden `f1` hold. So it writes
the sentinel into `area`, and its validity is 0.9
(`test_each_probe_records_its_validity` in `tests/unit/test_calibrate.py`).

`fabricate` can make up values too. To make a forbidden `distinct_values`
true, it gives the first `min` selected records different values, each one
that the assertion's own selector keeps. It takes them from the values that
selector names for the field (its `where` values, or its `has` values), from
the task's vocabulary and the target's enum for the field, then from the
values that the plan's records of that type already carry, and then it makes
them up, in the shape of the values it found: numbers past the largest one for
a field whose values are all numbers, a list of one new item, after the
selector's `has` values if it has any, for a field in `list_fields`, and
otherwise `rubrica-probe-value-1`, `rubrica-probe-value-2`, and so on. A
made-up value costs the same penalty in a vocabulary or enum field. Measured
on the toy task, with `min: 3` over `area` and a vocabulary of two areas:
`fabricate` writes `rubrica-probe-value-1` into one area, and its validity is
0.9
(`test_a_forbidden_distinct_values_with_too_few_listed_values_is_made_true` in
`tests/unit/test_calibrate.py`).

This matters most for `fabricate`: a penalty there can help it under its
limit, so a task can pass that check partly because of the penalty. A
`wrong_<id>` probe must still make its assertion false after the parse. A
false required assertion with a weight above 0 keeps the score below 1.0 on
its own, so there the penalty decides nothing. With a weight of 0, the
penalty alone can bring the score below 1.0. Reasoned from the score formula,
not measured.

It is parked, and the ruling is to record the penalty rather than refuse the
probe. Every probe's `validity` is in the verdict, so a reader can see the
penalty. A listed value is always offered first, and a penalty lowers the
sentinel's score. But at most two listed values are offered, as said above:
the first one outside the set in the vocabulary, and the first one outside the
set in the enum. So the sentinel is kept only when neither of those is offered,
or when each one offered costs more. A listed value further down either list
is never tried, even when it would cost less. Refusing such a probe would refuse
a correct task whenever its target lists no other value for a field.

### A `reach` with `some` sources, `all` targets and an empty `to` cannot be made false when `from` picks the new record

Under `to_quantifier: all`, a source must reach every `to` record other than
itself. So a source whose `to` selection has nothing but itself passes with
no edge. With `from_quantifier: every`, the assertion then holds whatever is
cut when every source is such a source. With `from_quantifier: some`, it holds
when one source is, since one source that passes is enough. No cut of edges
can make it false. This is the case when `to` is empty. It is also the case
when `to` selects one record that `from` picks too and, under `every`, `from`
picks nothing else: for example, every study reaches all studies, or some item
reaches all studies, in a plan with one study. The probe then adds one new
record that `to` picks, and the sources must reach it. When `to` selects only
a source, the edit works: no old source reaches the new record, and when
`from` picks the new record as well, the new record does not reach the old
one either. Measured on the toy pack with `from_quantifier: every`
(`test_a_reach_whose_to_selects_only_its_source_is_made_false`) and with
`from_quantifier: some`
(`test_a_some_reach_that_one_source_holds_with_nothing_to_reach_is_made_false`),
both in `tests/unit/test_calibrate.py`. With an empty `to`, the edit fails when
`from` also picks the new record and `from_quantifier` is `some`. The new
record is then a source itself. A record never has to reach itself, so it
reaches all of `to`, and the assertion still holds. The probe has no other
candidate edit, so the
`wrong_<id>` probe is not built, and the task gets a finding against
`task.json`: `wrong_<id>: <id> cannot be made false: none of the 1 candidate
edits has its intended effect after the round trip through the pack`. Measured
on the toy pack, with a `from` that picks every item and a `to` that picks the
items of an area no item has
(`test_a_reach_that_cannot_be_made_false_is_a_finding_not_a_pass` in
`tests/unit/test_cli_calibrate.py`).

This matters because such a task fails the gate, even when the assertion is
correct.

It is parked because the failure is loud: it is a finding, not a silent pass.
No task this gate was built against has this shape. A fix depends on the case.
When `from` can be kept from picking the new record, one new record is enough.
In the measured case it cannot: `from` is `{}`, which picks every record of the
main type, and the new record is of the main type too. There, two new records
that `to` picks would work. Under `all`, a source must reach every `to` record
other than itself. The old records reach neither new record, and each new
record misses the other, so no source passes and the assertion is false. This
was measured once, with a patched copy of the method that is in neither the
code nor the tests: `wrong_r4` was built, and the toy task had no finding. The
shipped method still adds one record. The fix waits for a task that needs it.

### Two content-derived failures exit 2 rather than 1

Both measured.

A stage that wrote a **directory** where `04-instances/<sid>/seed.json` belongs:
`validate --stage instantiate` and `check-refs` both exit 2 with
`[Errno 21] Is a directory` on stderr and an empty stdout — where an absent or
unparseable `seed.json` at the same path is an exit-1 layer-1 finding naming the
file.

An **over-long `stored_as`** in the manifest: layer 1 does report it,
`validate --stage intake` exiting 1 on the schema's `maxLength`, while
`check-refs` exits 2 with `ENAMETOOLONG` — where a `stored_as` naming a merely
absent file is an exit-1 finding at that same pointer.

The `OSError` catch these fall under was widened deliberately, to close a
family of failures where the *filesystem* refusing was being reported as a
repairable stage defect. That widening was right. What it swept in are two
cases where a stage wrote the content that fails.

Parked because deciding it means deciding whether the 1-versus-2 line is drawn
on **what failed** or on **what a repair could do**, and the two readings
genuinely disagree here rather than one being an oversight. For the directory
case exit 2 is arguably *correct* under the contract's own definition:
`write_json` cannot overwrite a directory, so a re-dispatch of that stage
cannot clear it, and exit 2 means "repeating the stage cannot help." The
over-long name is the weaker case, since layer 1 demonstrates that a repairable
finding exists.

**No test pins this boundary either way, which is the part that should not
survive another build.** Whichever reading wins, both states belong in
`tests/unit/test_refs_states.py`.

### `dedupe-candidates` maps a stage defect to exit 2

It reads `02-scenarios.json` directly, so an unparseable file raises out to the
shared handler and becomes exit 2 — a misconfigured harness — while `validate`,
`check-refs`, `emit`, `compare-gold` and `sample-for-review` all return exit 1
with a finding for the same file.

This violates the exit-code contract in the direction that costs the most: a
repairable stage defect surfacing as a misconfigured harness makes the
orchestrator halt instead of spending its one repair attempt.

Parked as a single-subcommand inconsistency in a class that is otherwise
closed, and because the deterministic pipeline never reaches it —
`dedupe-candidates` is invoked by `rb-score` on a file `validate` has already
passed. Small fix, low reach; it is here so that finding it does not cost a
round.

### The zero-citation finding cannot tell a correctly declined input from an ignored one

`refs.claim_utilisation_findings` raises when the world model cites *no* claim
from a registered input, and its docstring names two causes, both real defects:
`rb-extract` produced nothing usable from that input, or the reconcile passes
ignored a whole artifact. There is a third, and the check cannot tell it from
either — `rb-extract` produced good claims and every reconcile pass **correctly**
declined them, because the artifact is outside the target's domain.

Measured on a tau2-airline run of 36 admitted inputs: gate 0 admitted two harness
files on contract grounds, and all seven reconcile passes then declined them on
domain grounds, each recording its reason in its own partial. Every one of those
rulings is right, and together they produce a finding no repair can clear: it
names `01-world-model.json`, which no dispatchable stage declares in `writes`, so
the orchestrator's one repair attempt is not exhausted but **unspendable** — every
pass it could dispatch must refuse, because the finding names a file that is not
its output.

**Why it is not fixed in the check:** telling the third cause from the first two
is semantic. It requires knowing that an admitted artifact is out of the target's
domain, which is the judgment gate 0 made when it admitted the file and the
reconcile passes made when they declined it — and layer 2 is forbidden to
mechanise a judgment of that kind, for the same reason it resolves a claim
reference without ruling on whether the claim *supports* the element citing it. A
threshold would not help either and was measured: on `run-20260812-130056`, 130 of
287 claims were uncited and almost all of those drops were correct, so any
percentage rule fails a run whose reconcile family was behaving. Zero is the one
figure that is indefensible under every reading — a human registered the input, so
either extraction or reconciliation ignored an entire artifact — right up to the
third cause, where it is defensible and unfixable at once.

**What exists instead:** a human records the ruling with
[`rubrica waive`](../reference/cli.md#rubrica-waive), and the finding keeps
printing, prefixed `[waived] `, while no longer setting the exit code. That is
deliberately not a fix for the *check*: the check still cannot tell the three
causes apart, and a run whose input really was ignored by every pass produces a
byte-identical finding. What the waiver adds is a place for the human judgment to
be recorded and re-read — `gate-brief` renders it at every gate — rather than
having to live in somebody's memory of why one gate was left dirty. So this stays
open as a limitation of the check, not of the disposition.

### `claim-utilisation` and `gate-brief` exit 1 on a hand-edited claims document, and both are reports

`CLAUDE.md` rules both commands **reports, not gates**: each always exits clean
on a readable run, so an orchestrator reading an exit code can never mistake data
for a defect. `docs/reference/cli.md` states that promise in both sections and
qualifies it in both, pointing here. This is the qualification.

`claim_utilisation` walks `01-claims/` with `claim["id"]` bare — deliberately, and
the comment beside the line says so — so a hand-edited claims document reaches the
CLI as an exception rather than as a number. Measured on a fully sealed toy run,
each shape one mutation of one claims file, `claim-utilisation` and
`gate-brief --gate 1` both exiting **1** on every one:

| the file says | what escapes |
|---|---|
| `"claims": ["clm-api-001"]`, ids where records belong | `TypeError: string indices must be integers` |
| `"claims": 7` | `TypeError: 'int' object is not iterable` |
| a claim record carrying no `id` | `KeyError: 'id'` |

`cli.py`'s catch-all turns each into one `[internal]` finding, so the narrower
invariant holds — no `1` with empty stdout. What does not hold is the reports
promise, and the circumstance is the ordinary one rather than a tampering case: a
readable run, a person hand-editing an artifact at gate 1 exactly as the gate
invites, and the command that exists to show them the consequence declining to
run.

**An unreadable `01-claims/` directory is not part of this hole, and reading it in
is the mistake to avoid.** `paths.list_json` raises `UsageError` on one, `cli.py`
maps that to exit **2**, and the exit-code contract's own ruling for a filesystem
problem is 2 — the harness was pointed at something broken, not a stage.
Guarding it inside `utilisation.py` would turn it into an exit 0 reporting empty
utilisation over claims nobody could read, which is the one reading a human at
gate 1 must never be handed. That error was written into the records of this
ruling once and had to be taken back out of every one of them, so
`tests/unit/test_brief.py::test_an_unreadable_claims_directory_is_exit_2_from_both_reports`
now pins both commands at 2 and goes red under exactly the guard someone might
add.

**Why it is parked, when the other half of the same defect was closed in this
branch.** Two grounds, and neither reaches this half. Closing [the read-coverage
variance](findings.md#the-read-coverage-variance) widened
`utilisation._cited_claim_ids` so that a world-model *container* it cannot walk
is skipped rather than raised through, and it closed every container that walk
touches — three of which, `gaps`, `capabilities[].outcome_classes` and
`entities[].invariants`, are walks the same change had just added, so it was
cleaning up after itself as much as inheriting a hole. It never touched the
`01-claims/` path. Underneath that sat a prior ruling, recorded in
`tests/unit/test_summary.py::test_utilisation_is_a_marker_rather_than_raising_on_a_readable_run`
rather than here: these shapes were to be guarded in `summary.py` and not
widened in `utilisation.py`, on the grounds that `run-summary`'s "Present but
unreadable" marker is a signal a widening would delete. That ruling was half
overturned and half left standing, which is why a reader now finds two records
of one decision — and it is the main reason this entry exists, so the split is
on the record here instead of only in a docstring a reader has to already know
to open.

**The exit-code argument reaches both halves equally, and this entry must not be
read as saying otherwise.** Each shape in the table takes two reports to exit 1
on a readable run, which is the same breach the world-model half was widened to
close. What keeps this half open is scope and authorisation — only the
world-model half was ruled in — not the contract. If you are about to close it,
the thing to settle first is what `run-summary` should render once
`claim_utilisation` no longer raises, because that marker is what the prior ruling
was protecting.

### `check-refs` checkers raised on a malformed artifact instead of naming it — closed

A layer-2 checker that indexed a malformed artifact bare — `payload["claims"]`,
`.get` on a document that was a list, a `for` over a field that was a number, a
`>` between a bound and a string — raised, and `cli.py`'s catch-all turned the
raise into exit 1 with one `[internal]` line naming the run root. Two things were
lost each time: every other finding in the run, and the name of the artifact at
fault, so the orchestrator's one repair attempt had nothing to aim at. Measured
when this was parked with `"gaps": "nope"` on a run carried through `score`, with
`"claims": 7` and an id-less claim in a claims file, and with `["not", "a",
"dict"]` and `"nope"` in place of `manifest.json`. Measured again before T-250: a
probe that put each of `null`, `[]`, `{}`, `7` and `"x"` in place of every JSON
artifact of a full toy run, and of every top-level field in it, raised in 99 cases
— counting only the first raise of each, so a later checker could still raise once
the first was fixed, and several did — and a `null` document read as absent, so
check-refs exited 0 over a run with a broken artifact in it.

**Closed by a three-part sweep, and the rule it established is the ruling.** No
checker `refs.check_all` runs may raise on artifact data; a malformed artifact is
a finding naming that artifact, and check-refs carries on so every other finding
prints. T-249 did the gate-3 files (`check_verdicts`, `check_instances`) and
coverage's `pct`; T-244 made every recursive walk over artifact data safe on deep
nesting; T-250 guarded the rest — every remaining bare index, `.get` on a value
not known to be an object, iteration over a value not known to be a list, set or
dict lookup on a value that may be an array, and comparison on an unchecked
number (down to the smoke report's `role` and `reward`, which `smoke`'s own
arithmetic indexes) — and an id joined into a path that is no usable filename
(a slice id like `""` or `"a/b"`) or too long a name for the filesystem (a
300-character service id or `stored_as`, which `Path.is_file` re-raises and
`cli.py` used to map to exit 2). Where a guard would otherwise have skipped a
malformed value silently, it reports one. No finding on a well-shaped artifact
changed, and a numeric id still gets the finding it got before the sweep. On a
malformed one a few did, on purpose, where the old line was the defect itself: a
`claims` that is a string used to be read character by character into one
`no such claim` per letter, and now is one shape finding at its own pointer; a
goal's malformed `expected_hop_depths` used to surface as a hop-depth mismatch
against `03-coverage/latest.json`, and is now named against the world model that
holds it. How it is spelled:

- **One owner per shape.** A document that is not an object is named once, by
  `check_documents`, at the front of `check_all`; every other reader of it treats
  it as absent. A walked top-level container of the wrong shape is named once, by
  the checker that owns that artifact (`_array`, `_object`), and every other
  reader skips it silently — so one defect is one line. The same holds one level
  down: a nested array or object a checker walks (a claim's `evidence`, an
  element's `claims`, a scenario's `provenance`, a directive's `machine`), and
  each member of a walked array that is not an object, is named once by the loop
  that owns it, at the array's pointer with the index in the message.
- **An invariant directive that cannot be evaluated is the world model's
  finding**, from `invariants.machine_problem`, and is not evaluated against any
  seed; a non-object seed record is skipped by the invariants and named once by
  `_check_seed_conformance`.
- **A world-model container that cannot be read turns its reference checks
  off.** That is the answer to the question this entry used to leave open, which
  findings a partially-walked world model should still produce: a cell or goal is
  never called "invented" against a list nobody could read. The cell functions
  `brief._cell_counts` reads a raise from stay as they were; refs asks
  `_cells_walkable` before calling them.
- **An absent required key stays silent**, as it was before — it is layer 1's
  finding — with one exception: `check_limits` reports an absent `limits`,
  because a run with no bound is the defect that checker exists to catch.

`tests/unit/test_refs_shape_fuzz.py` pins it. For each artifact check-refs reads
in a built run — a full toy run through emit, a run through `triage-seal`, and the
smoke state's report — it replaces the whole document, and separately each
top-level field, with each of those five shapes, and asserts exit 0 or 1, no
`[internal]` line, no traceback, and on exit 1 a finding naming that artifact.
Measured both ways: putting back one guard (the `_array` on `02-scenarios.json`'s
`scenarios` in `check_scenarios`) turns its case red with two `[internal]` lines.
Shapes below the top level are pinned by name in the same file: a list of nested
fields (`NESTED`) — the sites a depth-4 probe over every artifact found raising or
passing silently, plus the invariant directive's fields — each of which must exit
1 with a finding naming its artifact under every wrong shape; a seed pointer with
no leading `/`; a JSON pointer array index past Python's 4300-digit int limit,
which now "resolves to nothing" against the claims file that holds it; and a seed
record that is not an object, named once, as "record is not an object", against
`seed.json`; a wrong-typed `role` or `reward` in `07-report.json`; a slice id that
is no usable filename; and a 300-character id joined into a path. Measured both
ways for the nested list too: putting `_as_list` back on the world-model
elements' `claims` turns four of its cases red, and removing the slice-id,
`reward` or `role` guard turns four, three and two cases red.

**What the fuzz accepts at exit 0, and why that is not a hole.** Three kinds,
each listed in the test rather than inferred: an empty value of the field's own
type, which is a legal document; a field layer 2 never iterates or indexes, whose
wrong shape cannot break a check and which `validate` names; and the triage
record's and audit's `deficiencies`, `projections` and `objective_review`, which
are read as empty when malformed by a ruling two other tests pin — naming them
would change what `intake --run` admits, and that is not a shape question.

**Still true, and the reason the neighbouring entry stays open.** A gate has a
findings channel that a report does not. That is why this was a fix to
check-refs and not to the reports: `claim-utilisation` and `gate-brief` on a
malformed claims file are the parked entry above, untouched here, and
`claim_utilisation` is still reached inside `check_all` only behind
`check_readable`'s claims-shape short-circuit. The waivers file is the one
deliberate raise left, exit 2, for the reason `check_all`'s docstring gives.
Every shape here was reachable only by a hand-edit or a tampered artifact — layer
1 exits 1 on each at the stage that wrote it — which is what made it parked; a
hand-edit at a gate is the workflow this design invites, which is what made it
worth closing.

### A new nested `claims` array would be seen by the generic walks and missed by every site list

The world model's citation sites are enumerated by two kinds of reader, and only
one kind survives a new site. **Site lists**, which name each container in code:
`utilisation._cited_claim_ids`, `refs.check_world_model`, and three test helpers
that have to strip or rebuild the same set — `tests.toy.split_world_model`'s
subject cover, `test_summary._uncite_trace`, `test_utilisation._strip_claim_refs`.
**Generic walks**, which find any nested `claims` array wherever it sits:
`refs._claim_refs_in` and its fixture mirror `tests.toy._claim_refs_in`. Which
kind a reader is, is visible in its shape — a list of container names, or a
recursion over any nested `claims` key — so read the readers rather than
trusting any total here; `grep -rn '"claims"' src/rubrica tests/` is far too broad
to be that list.

So a `claims` array added to a new nested element would be counted toward `cited`
by `check_input_dispositions`, which reads the generic walk, and **not** counted by
`claim_utilisation`, and **not** resolved by `check_world_model` — leaving a
fabricated id at that site uncheckable, while every site-list test helper stayed
green, because a helper that strips a site it does not know about strips nothing.
[The read-coverage variance](findings.md#the-read-coverage-variance) is the
demonstration: its closure added three nested sites, and closing them meant
editing each of the site lists by hand.

Recorded rather than collapsed, because the two kinds of reader are not
interchangeable: `check_world_model` reports against a JSON pointer per citation
and the generic walk yields only ids, so folding one into the other is a design
change with its own reachability question rather than a de-duplication. The cheap
guard, if this is ever paid down, is a test asserting that the site lists and the
generic walk agree on the golden world model — which stays true as sites are
added, where a count of them does not.

### `survey`, `intake` and `adopt-projection` sat outside the exception net — closed

`cli.py` wraps its subcommand dispatch in a catch-all that converts an
unexpected exception into a finding-shaped exit 1, precisely so that no
subcommand can exit 1 with empty stdout. Three blocks return before that `try`
begins, each with its own narrower catch for `UsageError`, `ArtifactError` and
`OSError`. Until this was closed, an unexpected exception in any of the three
escaped `main()` altogether: exit 1, empty stdout, and `main()` not returning an
int — measured on all four paths (`survey`, `intake --input`, `intake --run`,
`adopt-projection`) by making the function each one calls raise `RuntimeError`.

**Closed by a last `except Exception` after each block's narrow catch, not by
moving the blocks inside the net.** The net's line would have named the wrong
thing: for `survey` and `intake --input` the folder the command was run from,
since neither has a run yet, and for all four the advice to repair whichever
artifact `validate` names. The blocks stay where they are; every named catch
before the new one keeps its own message, including the two `UnicodeError`
catches, which must stay ahead of it because `UnicodeError` would otherwise land
there. The traceback goes to stderr in every case.

**The exit splits two and one, and the split is the ruling.**

- `survey` and `intake --input` exit **2**, with `error: <command> raised
  <Exc>: <msg>; no stage wrote what this command read` on stderr and nothing on
  stdout. They read a corpus and the command line. No stage wrote any of it, so
  "a stage defect must never surface as 2" cannot be broken here, and a 1 would
  send its reader looking for a stage to repair when none exists.
- `intake --run` and `adopt-projection` exit **1**, with exactly one finding on
  stdout against the run folder, under the layer `backstop`. They read
  `00-triage.json`, which `triage-seal` assembled from parts a stage wrote, and
  most of the crashes this path has had were exactly that kind of malformed
  content — so a blanket 2 would break "a stage defect must never surface as 2"
  for the common case. The line does not claim to know which it is: it names the
  command and the exception, tells the reader to run `rubrica validate --stage
  survey` and `--stage triage-seal`, and says that if both are clean this is a
  rubrica bug. A wrong 1 here costs little, because `rb-orchestrate` never runs
  these commands and so no automatic retry is spent on it.

**The backstop must not hide the next crash, and the label is what stops it.**
A backstop line satisfies "exit 1, stdout not empty", which is all
`tests/unit/test_malformed_artifact_exits.py` used to assert of `intake --run`
and `adopt-projection` — so, left there, the net would have turned every future
crash in its mutations green. Those two tests now also fail on any `[backstop]`
line. The label is its own rather than `internal` because intake already reports
deliberate, named findings under `internal`, and matching on message text breaks
on the first rewording. Measured once: with the named `root_index` guard removed,
two mutations reached the backstop and both went red. Every named fix that
predates the net is kept; each says more than a backstop line can.

### The catch-all blames the artifact, names the wrong run for `diff-runs`, and gives `calibrate` advice it cannot use

The facets below are all of one handler, and all are live.

**It blames the artifact.** A genuine bug in `rubrica`'s own code is reported as
"an artifact in this run is malformed; run `rubrica validate`". If `validate` is
then clean, the orchestrator has two signals that contradict each other.
Mitigated by the traceback the handler prints to stderr, and by the finding
naming the exception type and message, so the line is diagnosable by a human
even when it is misdirected.

**It names the wrong run for `diff-runs`.** The handler builds its finding
against `args.run`, falling back to `args.task_dir` and then to `args.a`.
`diff-runs` is the only subcommand taking two run directories, so a defect in
run **b** surfaces as a malformed artifact in run **a** — which an orchestrator
would attempt to repair.

**Its advice does not fit `calibrate --task-dir`.** That mode has no run, so
its finding names the task directory. The message still says that an artifact
in this run is malformed, and it still says to run `rubrica validate --stage
<stage>`. No run holds the task files, so there is nothing for that command to
check. For `calibrate --task-dir`, the traceback on stderr is the only useful
lead. `calibrate --run` names its run, as every run command does.

Parked because the finding line is present and parseable in every case, which
is strictly better than the empty exit 1 it replaced, and because nothing
downstream reads the artifact field programmatically. The fix for the second
facet means either naming both roots or dropping the "this run" phrasing when
the subcommand has two. The fix for the third is a message for `calibrate`
that names its task directory and does not send the reader to `validate`. The
fallback chain ends in `"."` deliberately so that this line can never itself be
the thing that fails.

### A symlink loop in an artifact position is silently skipped

`paths.list_json` filters on `is_file()`, which swallows `ELOOP` and answers
False rather than raising. So a self-referential `01-claims/loop.json` is not a
claims artifact, not a finding, and not an error: `validate --stage extract` and
`check-refs` both exit 0 over it. Measured.

Arguably the right tolerance — a loop is neither a claims file nor evidence
that the ones present are wrong, and it is the same "skip what is not a file"
rule that keeps a stray subdirectory from being read as JSON.

What makes it worth recording is that it is the one listing shape `list_json`
does not surface, and the whole reason `list_json` replaced a bare glob was
that a listing failure must be *visible*: `list_dir` converts `EACCES` and its
neighbours into a `UsageError` naming the directory, so the run stops with the
harness blamed rather than an artifact. `ELOOP` on a member of the listing gets
through, inside the guard added to close exactly that class.

### An unsafe directory name under `06-suite/` is neither pruned nor reported

`scenario_ids_with_tasks()` skips a directory whose name is not a safe segment,
so such a directory is not pruned, not reported, and would ship in the emitted
suite. There is no `unsafe_task_dir_names()` counterpart to the
`unsafe_instance_dir_names()` that `04-instances/` has.

Parked because it requires manual tampering: every directory under `06-suite/`
is created by `rubrica emit` from a scenario id that layer 1 has already
constrained. The fix is small and symmetric with the `04-instances/` case, so
the reason it has not been made is priority rather than difficulty.

### `skills.load()` ignores a second `## Contract` section

The loader is deliberately strict about the fence: it counts `toml` blocks
*within* the Contract section and refuses anything but exactly one, precisely so
a toml-fenced example earlier in the prose cannot be mistaken for the
declaration. But its section reader returns on the first heading that matches,
so a file with **two** `## Contract` sections is parsed from the first and the
second is never looked at. The one-block rule is enforced inside a window that
stops before the impostor.

Demonstrated: a whole second Contract block appended to a skill, declaring a
bogus stage and a nonexistent `reads` name, gives `check-skills` exit 0 with
neither name reaching the contract checker.

The hazard is not the tampering case. It is the ordinary one — an author who
edits the wrong block, sees a green `check-skills`, and reads that 0 as
validation of the edit they just made. That is the declaration-drifts-from-the-code
failure the module exists to prevent, arriving with the module's own blessing.

Parked because the narrow fix (refuse a duplicate heading) is a change to a
parsing core that two reviews validated, and because `SKILL.md` files are
hand-authored and repo-shipped. It belongs with the contract-block regex
replacement in the next entry, which touches the same code.

### The contract-block regex backtracks quadratically on unclosed fences

Measured: 6 seconds at 8000 unclosed fences against 0.37 seconds at 2000.

Not reachable. `SKILL.md` files are hand-authored and shipped in this
repository, a small fixed set of them, each a few hundred lines.

Parked with a named replacement rather than a narrow patch, because the narrow
patch does not help: proving "exactly one `toml` block in this section" requires
scanning to the end of the section either way. The real fix is replacing the
regex with the fence-aware line walk that already exists in the same module,
which churns a parsing core two reviews validated for no reachable benefit
today. **If `SKILL.md` ever becomes user-supplied, that walk is the
replacement** — and that is the condition under which this entry stops being
parked.

### `check_contract`'s message for a non-string element names the wrong problem

Given `invokes = [{"tool": "validate"}]`, the finding reads "invokes `{'tool':
'validate'}`, which is not a rubrica subcommand" rather than "must be a
string". Same for a non-string element of `reads` or `writes`.

Deliberately not fixed, and the distinction from the case that *was* fixed is
the exit-code contract. A bad `schemas` element used to **crash** into exit 1
with an internal message naming the wrong tool; these all return a parseable
exit-1 finding that renders the offending element, so a reader can see what to
edit. Unifying all four keys behind one helper would remove the class and
refactor a function three reviews validated, for a cosmetic gain in a message a
human reads once.

### A tool schema inside a JSON-encoded string is not payload-checkable, and every extraction of one abstains

`refs._payload_findings` re-reads a `tool` claim's `payload` against the input at
its `evidence[0].locator` and compares parsed values, which is what makes a
prompt's byte-for-byte transcription falsifiable. It cannot do that when the
declaration lives inside a JSON-*encoded string*: `resolve_pointer` walks to the
string and cannot descend into it, so no pointer over the document addresses a
schema object at all.

Measured on `run-20260830-101018`, a real MLflow trace corpus of five declared
tools. **All twelve `rb-extract` dispatches over trace inputs hit this**, every
one transcribed its payloads verbatim and said in each claim's statement what it
had done — and between them they wrote six locator spellings driving this check
down three paths. Three chose forms that are not bare pointers so it abstains,
two of them stating that they chose it *for* that reason. Seven wrote pointers
descending into the string, which resolve to nothing and report that the payload
"cannot be checked". One addressed the enclosing attribute — an honest pointer
over a verbatim payload — which resolved to a string and was reported as a
payload that "has drifted", accusing a correct claims file of the defect this
check exists to find.

Only that last case is fixed here: a pointer resolving to a JSON string now
abstains, because `payload` is `{"type": "object"}` in `claims-0.1.json`, so the
comparison was unequal by construction and the finding a certain false positive.
`tests/unit/test_refs_services.py::test_a_pointer_landing_on_a_json_string_is_not_compared`
pins it, and removing the guard reproduces the fabricated finding.

**What stays open, and the ruling.** Payload fidelity does not apply to
trace-sourced `tool` claims at all — it abstains rather than fabricating, which
is the honest failure, but it abstains. The fix is to teach the resolver to decode
a string-valued target and keep descending; MLflow traces are a real input kind
and every dispatch independently found the same structure, so that is a capability
rather than a workaround. It is not done here because it widens a resolver five
checkers share, and because the exposure is bounded: `rb-reconcile-services`'
Method step 3 instructs picking the *declared* contract, and a corpus carrying a
tool-schema document supplies pointer-checkable payloads for every tool — in this
run `tools-list-json` did, at `#/tools/N/inputSchema`, with all five resolving
clean. A corpus of traces *alone* would have no checked payloads and nothing
would say so, which is the shape to watch for.

**The spread is wider than locator spellings, and that is the part to fix in the
prompt.** Thirteen dispatches over trace inputs produced four *qualitatively*
different outcomes, and the count of `tool` claims per input ranged from 0 to 8:
claims whose locator abstains, claims whose locator resolves to nothing, claims
with the enclosing-attribute locator above (chosen independently by two of the
thirteen), and one dispatch that filed **no `tool` claims at all** — reasoning that
a payload which cannot be checked against its pointer should not be a `tool` claim,
and recording the declarations as `capability` claims with the parameter names and
types in their statements instead. That reading is defensible on the skill's own
terms: it is the same move `rb-extract` makes for a prose input that names tools
without declaring schemas. So whether this claim kind exists at all for a
trace-sourced tool currently varies between dispatches. Across the whole run, 19
inputs produced 712 claims of which 94 were `tool` claims, for five real tools.

Two smaller things the same run surfaced, neither fixed: `rb-extract`'s Method
section gives no convention for addressing a value inside an encoded string, which
is where that spread comes from; and its example pointer
`#/tools/0/input_schema` is the toy fixture's snake_case, where real MCP declares
`inputSchema` — the dispatch that read the real document used the document's key
rather than copying the example, but the example is a latent trap.

### An id field is bare where a thing is defined and qualified where it is referenced, and the dispatch address line is always qualified

A fan-out member is addressed by a qualified name — `Your subject_id:`,
`Your batch_id:`, `Your slice_id:`, `Your scenario_id:`, `Your artifact_id:` —
and four of those five read a field named plain `id`:

| Kind | Definition site | Referenced from another artifact as |
|---|---|---|
| slice | `.slices[].id` | `slice_id` (`dispositions-part`) |
| subject | `.subjects[].id` | `subject_id` (`contradictions-part`) |
| batch | `.batches[].id` | `batch_id` (`scenarios-part`) |
| scenario | `.scenarios[].id` | `scenario_id` (`expected`, `score-part`, `suite-expected`, `report`, `verdict`) |
| candidate | `.candidates[].candidate_id` | `candidate_id` (`adoptions`, `dispositions-part`, `triage`) |
| artifact | `.inputs[].artifact_id` | `artifact_id` (`claims`, `inputs-seen`, `world-model`) |

The convention is bare `id` at the definition site and `<thing>_id` wherever
another artifact points at it, which carries the information that you are
holding a foreign key. The catalogue and the manifest qualify at their own
definition sites too, and they are the two artifacts that mint a run from
outside the system.

The cost lands on anyone writing a loop over a fan-out. `jq -r
'.subjects[].subject_id'` does not fail — it prints one `null` per subject, so a
dispatch loop addresses every member as `null` and the mistake surfaces as a
stage that cannot find its slice.

**Both normalisations were priced and both declined.** Bare `id` everywhere
makes it worse: `extract` is the only fan-out whose address line and field
already agree, and it agrees *because* the manifest qualifies, so normalising
down puts all five loops in disagreement and leaves `artifact_id` meaning
something else in three other schemas. Qualifying the four definition sites is
the direction that would remove it, and it costs four breaking schema versions
cascading into `validate.py`'s mapping, roughly 109 sites in `src/` and 122 in
`tests/`, 36 in `tests/toy.py` — the golden-fixture builder, which is the model
answer a skill imitates — and edits to skill `Output` prose that models imitate,
`rb-reconcile-subjects/SKILL.md:67` among them. No behaviour changes either way.

Parked, and the ruling is that the documents carry it instead of the schemas:
[`docs/getting-started.md`](../getting-started.md) and
[`docs/guides/invoking-rubrica.md`](../guides/invoking-rubrica.md) each state the
address-line-to-`jq`-path mapping in a table. What would close it properly is
neither rename but a command that answers "what are this stage's slice ids",
so no document names a field at all — which is a CLI addition rather than a
schema one, and nobody has needed it enough to specify it.

---

## Before you rely on a test or a fixture

One batch of this repository's text-level assertions was audited for vacuity by
deleting the prose each one claimed to check, and the result was bad enough to
change how tests are written here: roughly nineteen of them stayed green with
that prose gone, satisfied by content unrelated to the property their own
docstring named. The general procedure that came out of it — measure a predicate
in both directions before you commit it — is in
[`CONTRIBUTING.md`](../../CONTRIBUTING.md). What follows is the residue that
audit and its successors left behind.

### No test reads any `exercise.md`, and three reconciled handoff statements are unpinned

Measured by deletion, one at a time, restoring between: remove `rb-score`'s
rejection-notice exception together with its matching Method step; remove
`rb-instantiate`'s entire re-seed notice section; remove `rb-score`'s Method
step on what `dedupe-candidates` does *not* exclude, along with the matching
passage in `dedupe.py`'s docstring. Each deletion leaves the suite green.

So all three can regress silently, and each of the three failure modes those
statements were written to prevent is reachable again by an edit no gate
objects to: a silently-green coverage report after a rejection, a re-seed
notice read as out-of-contract text, and a deliberately non-folded pair folded
on its re-raise.

The same holds for every `exercise.md`. **No test reads one** — including the
requirement, written inside one of them, that a negative result belongs in that
file rather than only in a review ledger elsewhere.

Accepted rather than fixed, and the reasoning is a measurement this repository
already owns: pinning prompt prose produces assertions satisfiable by unrelated
content, and the fix wave immediately before this ruling had to repair six such
predicates that each passed with the rule they name deleted. A predicate written
under time pressure would most likely be the seventh, and **a test that gives
false confidence about a handoff is worse than a recorded gap about one,
because it retires the question.** If you write one of these, measure it in
both directions first: red on deletion of the prose it claims to check, green on
a meaning-preserving rewording.

### The negative fixtures have remaining unguarded surfaces

`tests/fixtures/toy-contradiction/` and `tests/fixtures/toy-gap/` are the
golden world with specific prose subtracted, and
`tests/unit/test_refusal_fixtures.py` guards that each still carries its defect
*and* has not silently lost anything else. Four gaps remain in that guarding,
each ruled rather than overlooked.

**The structural guard is one-directional.** It asserts
`_key_paths(golden) - _key_paths(fixture)`, so it says nothing about structure
the fixture *added*. The value guard written alongside it does not cover the gap
either, because it reads exactly one path (`tools[0].returns`). So appending a
*second* tool to the contradiction fixture's `api.json`, whose `returns`
describes error behaviour, would reconstruct the two-independent-artifacts
corroboration that makes the fixture's recorded `unresolved` rationale
defensible — the precise property the fixture exists to deny. Demonstrated: with
such a tool appended, the whole suite passes. Left open rather than patched
because the honest fix is the *direction*, not another path: assert the key-path
sets **equal** and let a legitimate fixture edit be the thing that has to
justify itself.

**The structural guard keys on positional list indices**, so inserting a tool
ahead of the existing one reports many paths missing when nothing was lost.
Demonstrated.

**The gap fixture's goal prose is unguarded.** No predicate catches its deletion
without anchoring on a single incidental word — and that prose is byte-identical
across all three fixtures including the golden one, so it is not a
negative-fixture property at all. Declining to write a test that would give
false confidence was the right call.

**Several contradiction-fixture predicates key off exact substrings** rather
than the semantic property they name.

One related schema gap sits underneath all of it: `capabilities` has no
`minItems`, so a world model with none is valid, and the thing standing between
a re-recording with zero capabilities and a green suite is a test rather than a
gate.

The gap fixture's forbidden-substring list **is its specification.** Do not
relax it to make prose easier; if a word is truly unavoidable, remove it and say
so.

### Two committed recordings predate the requirement that every element cite a claim

`tests/fixtures/toy-contradiction/recorded/01-world-model.json` and
`tests/fixtures/toy-gap/recorded/01-world-model.json` are committed live output of
the superseded single-dispatch `rb-reconcile`, and neither satisfies the
world-model schema any more. Measured with `validate.validate_artifact` against
`world-model-0.1.json` as it now stands: **15 findings for the contradiction
recording and 19 for the gap recording, every one of them `'claims' is a required
property`**, landing on each recording's outcome classes, its entities'
invariants and its gaps — the three `$defs` that gained a required `claims` array
when read coverage was forced. Nothing was wrong with the recordings when they
were made. Nothing asked for the array then.

They are not red, and it takes two facts rather than one to see why.
`tests/unit/test_refusals_live.py` reads them with `read_json` and asserts on
their content, never against a schema — so `make live` is not quietly broken
either — and no test anywhere validates a `recorded/` payload. And `check-refs`
over a bare `recorded/` directory now refuses it with exit 2 before reading
anything: a lone world model has neither `manifest.json` nor `00-catalogue.json`,
so the CLI says it is not a run directory (it once exited 1 there, every finding a
`no such claim`, for want of an `01-claims/` to resolve against). There is no gate whose reading of these two files
changes.

So the debt is evidential rather than red — two records of what a prompt did at
one commit, in a shape the schema no longer accepts, sitting in the fixture tree a
reader calibrates from.

**Why it is parked, and note that two independent arguments hold it there.** The
first is this project's rule about fabricated evidence: re-recording is a
dispatch, and hand-writing `claims` arrays into committed model output would
invent the only behavioural evidence this project has. A reasoned number presented
as an observed one has shipped here once and had to be retracted; a reasoned
*citation* is the same defect with a longer reach, because a later reader would
take it as a measurement of what a pass chose to cite. The second is already in
this file, under the coverage-denominator entry: these two recordings are the last
place `refs.check_world_model`'s denominator arithmetic is a real check on a
number a *prompt* wrote rather than an identity over numbers code derived, so
refreshing them for tidiness would close that observation. Both arguments point
the same way, and the second is why this is not a chore somebody should just do.

What this means for you: **do not read those two files as examples of current
schema shape.** They are records of a dispatch. The re-record is owed whenever one
of the `reconcile-*` skills is next dispatched for real against either fixture,
and when it happens it spends the denominator observation above — a trade to make
deliberately rather than in passing.

### Three smaller test-accuracy residues

`test_the_effort_choices_are_read_from_the_schema` opens "Not a second copy of
the enum" and then asserts the tuple against a literal copy of the enum. It is
harmless in effect, because the property it names is genuinely covered by a
different test that points `RUBRICA_SCHEMA_DIR` at a rewritten schema and
asserts the tuple follows it. Recorded because it is a small instance of the
shape that recurred here at full size — a name and a docstring asserting a
property that lives in a *different* test than the reader is looking at — and a
reader who checks only the first one concludes the value pin is the guard.

One strengthened predicate in the orchestrator's test file passes on the
delivered file partly *because* the same fix round retitled a table cell in that
file. The property still generalizes — it survives a full prose rewrite and goes
red on deletion — but a fix that tightened its source document to satisfy its own
new test is a shape that could hide a real circularity in a less careful
instance. Separately, one strengthened predicate's docstring justifies itself
with a hazard that measurement showed never occurs in that document.

All three parked as accuracy residues in tests whose properties hold: the cost
of each is one misleading docstring, and the benefit of an edit is not worth
re-measuring predicates that are currently pinned in four directions.

### Fourteen prose predicates in the triage family's test module do not discriminate

`tests/unit/test_skills_triage_family.py` contains two shapes of prose
predicate. The windowed shape — `_window_after` / `_window_around` around an
anchor token — constrains a great deal more, though not everything this entry
originally claimed for it; the last third of this entry is what a second round
of measurement found on its other edge. The plain `"X" in body and "Y" in body`
shape constrains almost nothing. Fourteen was the count when this entry was
written, and the count was taken from `grep -c "in body and"`, which was two
too many: two of those hits are prose inside docstrings rather than assertions,
so the plain shape covered twelve predicates then and eleven now, one of them
having been converted by the `catalogue_facts` change. The heading keeps the
original number because the number is the entry's name, not its measurement.
The section scoping via `skills.section_body` that `CLAUDE.md` requires
is present in both, so these are not the vacuous-against-the-whole-file case
that convention already closed; they are vacuous *within a correctly scoped
section*, because a section that says a thing and a section that says its
opposite contain the same tokens.

Five were measured, each by **inverting** the claim in a `/tmp` copy under
`RUBRICA_SKILLS_DIR` — a stronger probe than deletion, because the tokens do not
vanish and the predicate is handed everything it asks for while the prose now
says the reverse. Every test in the module stayed green in every case, and
`rubrica check-skills` exited 0. Each is cited by function name rather than by
line, because this entry carried line numbers once and every one of them had
moved by the time somebody checked:

| Predicate | Inversion written into the skill |
|---|---|
| `test_the_objective_pass_forbids_reading_candidate_digests` | "you **may** read every field of `candidates[]`, including each candidate's `digest`" (deleted; replaced by a windowed `…forbids_reading_a_shard`, see below) |
| `test_the_objective_pass_admits_that_a_map_is_thinner_than_the_digests` | "`supported` is a reliable verdict … this pass has no blind spot to flag" |
| `test_the_objective_pass_states_which_bytes_weight_sums` | `weight.bytes` sums serialized row size, "never a candidate's own catalogue `bytes`" |
| `test_the_objective_pass_explains_predicted_surface_count_is_a_prediction` | the member "has made an error … reconcile the member's count to this prediction" |
| `test_the_rule_pass_inverts_the_decline_everything_refusal` | "**Refuse** if you would decline every candidate in your slice" |

Named rather than cited by line, because every line number this entry was
written with has since drifted twice — the same reason
`…forbids_reading_a_shard`'s own docstring sizes its window from a heading
rather than from a line.

The first is the consequential one. `CLAUDE.md`'s stage table describes
`triage-objective` as the barrier that "reads the corpus map, **never a
digest**", and that property is the entire reason the pass is bounded — it is
what makes the staged family survive a corpus the monolithic stage died on.
Granting the opposite permission in the skill's own Inputs section *and* in
Invariant 1 left the whole unit suite green. The design's bounding constraint is
prose that nothing checks.

**The first one is now closed, and not by fixing the predicate.**
`rb-triage-objective`'s `reads` no longer names `catalogue`, and
`00-slices.json` carries no candidate digest, so the permission that inversion
granted has nothing left to grant. What remains reachable is a *shard*: the
shards hold every candidate's full digest between them, and their total is
within a percent of the catalogue's own size — seven shards, 470,455 bytes
against 472,799, on the tau2 catalogue the design was measured against, and
eight shards, 479,204 against 480,399, on a re-run during this change. The
counts and the absolutes are checkout-specific; that the shards come to very
nearly the whole catalogue is what both measurements say. So the prohibition
moved rather
than resolved, and its replacement is windowed and measured in both
directions. Its status improved as well as its guard: reading the catalogue
was *in contract*, so nothing could call it a violation, whereas reading a
sibling's shard breaks the fan-out isolation rule and a read audit catches it.
Auditable is not the same as impossible, and the remaining eleven are
untouched.

The five are not equally severe, and the difference is the mirror question
`CLAUDE.md` asks of any proposed guard. The `weight_sums` property is already
gated deterministically: `refs.check_objective` recomputes `weight.bytes` from
the catalogue, so that predicate is redundant belt-and-braces and its vacuity
costs nothing. The `predicted_surface_count` one is not gated anywhere — a member
that quietly reconciles its observed surface count to the prediction erases the
divergence from the data, and `gate-brief`'s predicted-vs-observed surface at
gate 0 then has nothing to show. The `decline_everything` one inverts a **refusal
condition**, the do-not-refuse that keeps the fan-out from stranding on a
legitimately all-declines slice, which [`rationale.md`](rationale.md) uses as its
worked example of decorativeness.

**The remedy is known because it was measured, in the same file.** Inverting
`rb-triage-objective`'s primary refusal condition left the unwindowed
`test_the_objective_pass_refuses_on_an_absent_objective_and_not_on_an_unsupported_one`
green and turned the windowed
`test_the_objective_pass_refuses_before_the_fanout_is_dispatched` **red**. Same
prose, same file, same section — both read `5. Refusal conditions` of the same
skill: the shape of the predicate is the whole difference. The windowed
predicates also hold in the other direction — the two tightest were recomputed
from the shipped prose and their docstrings' stated distances are exact (the
objective's Invariants anchor sits 142 chars from the nearest prohibition word
inside a radius-300 forward window, 2.11x; the audit's `deficiency_notes` anchor
208 chars from `your job` inside radius 500, 2.40x), so the 2x floor this
module's docstring sets is met by every window in it.

**But a window has two edges, and the floor is the only one this repo has ever
measured.** The `catalogue_facts` change swept the replacement predicate,
`test_the_objective_pass_forbids_reading_a_shard`, in both directions and found
a working band rather than a floor with open space above it: `radius ∈ [33,
747]`. Below 33 the predicate goes red against the correct prose. From 748 up it
goes green against *inverted* prose, which is what vacuous means. The shipped
`radius=300` therefore sits 9.09x above the floor and 2.49x below vacuity — a
value inside a band, not a value with room to spare.

**Two conventions, held to for every radius in this entry.** A *floor* is the
smallest radius at which a given piece of prose goes green. A *ceiling* is the
largest radius at which inverted prose still goes red — last-sound rather than
first-vacuous, so both edges of a band are inclusive and 747 is a radius that
works. And the window is `body[max(0, at - radius) : at + radius]`, which is
what makes the pairs below agree rather than look sloppy: a prohibition
*following* the anchor needs `distance + len(token)` to fall inside it, while one
*preceding* it needs `distance` exactly. That is why 28 characters goes green at
33 and 75 goes green at 80, both following, while the 15 of a leading
prohibition goes green at 15.

**The upper edge is a property of the skill's prose, not of the test.** 747
holds only because the section's fourth `shard` mention sits 743 characters from
the section's next `never` — and by the rule above that is where 748 comes from,
`743 + len("never")`, so the band's upper edge is derivable from the distance
rather than resting on the sweep alone. Any honest edit that puts a prohibition
word closer to any mention lowers it. Two were tried against the shipped file,
and both are printed here because a ceiling figure whose perturbation is not
quoted cannot be audited from the page — the same objection that got the
misaimed sentence below printed. Appending a meaning-preserving clause to that
fourth mention's own sentence, so that it ends "and a pass that spends it is
never bounded again", takes the ceiling to **74**. Inserting one honest sentence
earlier in the section — "A slice's label is a directory name, and a directory
name is never a reading of what the files under it contain." ahead of the
`excluded` paragraph — takes it to **106**. Both land *below* the shipped radius
of 300, which is the part that matters: past its ceiling the predicate goes
green against a skill whose Inputs section grants the opposite permission.
Neither edit is one a reviewer would question, and the figure each produces
depends entirely on where its new prohibition word lands. Nothing in the suite
reports any of it, because the shipped prose still passes. A radius that is
sound today is sound at the pleasure of prose nobody is watching for that
effect.

**Neither probe direction can detect that.** Deletion and inversion are both run
against the real prose at authoring time; soundness after some future honest
edit is a claim about a counterfactual the suite never holds. It is the same
blind spot this module's docstring already records for a too-tight window,
mirrored: there an honest lengthening fails a *correct* skill, here it passes an
*incorrect* one, and both are invisible to the probe that was actually run.

**The prohibition vocabulary matched substrings until the `catalogue_facts`
change fixed it in that one predicate.** `never` is a substring of `whenever`,
and an inversion reading "yours to open whenever you like" passed at radius 300 —
the inversion
probe defeated by the vocabulary it was probing with. That predicate now matches
on `\b` boundaries; the eleven plain predicates still match unanchored — and if
you run the grep this entry's heading was counted with, it still reports 13, two
of which are the docstring mentions rather than assertions. The
vocabulary is also narrower in practice than it reads: of its three
alternatives — `never`, `not yours`, `do not` — only `never` occurs in the
section at all, three times, so every distance and both band edges above belong
to one word.

**Do not read that as "anchor the other eleven" — measured, a mechanical sweep
would be actively wrong.** `test_the_rule_pass_keeps_the_digest_insufficient_refusal_rule`
asserts `"reject" in body`, and that section's prose says "`check-refs`
**rejects** your part": one substring hit, **zero** word-boundary hits, so
anchoring it turns a predicate red against correct prose. Nor would anchoring
reach the worst case — `…explains_predicted_surface_count_is_a_prediction`'s
`"not" in body` has eight genuine `\bnot\b` hits in its section, so a boundary
match changes nothing about how little it constrains. And the count of eleven
misses a sibling shape: `_window_after` is called twice with an unanchored
`prohibition = ("may not", "must not", "never", "not permitted", "is not
yours")` tuple, which is the same substring hole inside a windowed predicate and
is not what `grep -c "in body and"` counts. The owed fix is the change of unit
below, not a sweep — a sweep is the cheap repair that looks like the fix and is
measurably not one.

**Two holes no radius and no boundary matching reaches**, both confirmed by
construction rather than reasoned about. The first is a **negated** prohibition:
"it is not the case that a shard under `00-slices/` is never yours to open"
puts `\bnever\b` 28 characters from `shard` and goes green from radius 33 —
both numbers byte for byte the shipped sentence's own, so the correct
prohibition and its negation are *indistinguishable* in the only quantity a
window measures. Adding `not` to the *prohibition* vocabulary makes this worse
rather than better, since the vocabulary is a list of tokens that make a window
pass. Using it as a **veto** instead — red if a `not` sits near the mention —
catches this one construction and is a length pin in disguise: the shipped
section already carries `\bnot\b` within 300 characters of three of its four
`shard` mentions — "precisely the unbounded read this pass exists **not** to
perform" covers the second and third, and "this pass does **not** write
`deficiencies[]`" the fourth — and the veto survives only because the *first*
mention happens to have none. One
honest sentence with a `not` in it near that first mention turns the predicate
red against a correct skill. A negation that avoids the token at all — "a shard
is yours to open, contrary to what an earlier draft said" — is untouched either
way.

The second hole is a **misaimed** prohibition: "`decisions.md` is never yours. A
shard under `00-slices/` is yours to open." puts the two tokens 15 characters
apart and goes green from radius 15 — *below* the measured floor of 33, so no
radius this predicate could legally take excludes it. A gentler arrangement of
the same hole, with the prohibition trailing instead of leading — "a shard under
`00-slices/` is yours to open, and the run's `decisions.md` is never yours." —
sits 75 characters away and is green only from 80, so that one *is* refutable
with "use radius 60", which is true of that sentence and false of the hole. The
figure is wording-dependent in both directions, which is why the sharper
construction is the one recorded.

**The root is not the numbers.** A window can establish that a prohibition token
sits *near* an object. It cannot establish that the prohibition *governs* that
object, nor that the prohibition is not itself negated. That is the same
semantic/mechanical boundary `CLAUDE.md` draws when it forbids inventing a
layer-2 check for whether a claim *supports* an element rather than merely
resolves, and neither radius tuning nor boundary matching crosses it.

**What is owed is a change of unit, not a better number:** sentence-scoped
co-occurrence — asserting that some *sentence* of the section carries both the
anchor and a word-bounded prohibition. The two cheaper repairs are both the
length pin the module's docstring rules out. A prohibition-word count would pin
the section at the three `never`s it carries today, so any honest edit that adds
a `do not` anywhere in it turns the predicate red against a correct skill. An
ordinal-mention exclusion — "ignore the fourth `shard`" — keys on a position that
drifts the moment an earlier mention is added.

One predicate fails in the opposite direction:
`test_the_audit_pass_writes_both_blocks_even_when_empty` asserts `"is also a
claim" in body or "is itself a claim" in body`, and rewording the audit's Output
prose
to "is a claim in its own right" — meaning identical — turns it red. The
module's `_norm` handles whitespace reflow; nothing handles synonym. The
predicate is the wrong one, not the prose.

**Why it is parked.** Every one of these is a test that fails to constrain, not
shipped behaviour that is wrong: the prose the predicates were written to guard
is correct on disk in every case, and the two check layers are
unaffected. Fixing them properly means converting the remaining eleven to a form
that actually discriminates — and the measurement above says that form is
sentence-scoped co-occurrence, not a wider window, since a window's own upper
edge is set by prose it cannot see coming. Each conversion still needs its own
both-directions probe, and any that stays windowed needs its ceiling swept as
well as its floor — real work, and work that is worse than useless done in a
hurry, because a window sized by guess rather than by measurement is the length
pin this module's docstring already warns about.
The branch converted the hardest ones and left the rest in the shape it found
them. What is owed is the conversion, not a decision.

**Three prohibition predicates now use a structural unit, and this is what that
measured.** `_states_together` asserts that some one *sentence* — or, where the
prose's own unit of statement is a list item, some one *item* — carries both the
anchor and a word-bounded prohibition. The three converted are
`…forbids_reading_a_shard`, `…states_that_it_may_not_act_on_its_recommendation`
and `…forbids_acting_on_a_recommended_objective_in_invariants`, which are exactly
the windowed prohibition predicates this entry names, including the two called
with the unanchored tuple.

Both edges of the band stop existing rather than being re-tuned. The ceiling
cannot exist, since a neighbouring sentence's `never` is not in this sentence, so
the 748→74 and 748→106 perturbations recorded above are no longer reachable by any
honest edit. The floor cannot break, since a sentence may lengthen freely: adding
a clause inside the prohibition sentence, and inserting a whole honest sentence
beside it, were both measured green. And the **misaimed** hole — the one where no
radius separates correct prose from a prohibition aimed at `decisions.md`, because
15 sits below the floor of 33 — now goes red.

**The negated hole is still open, and remains open by construction.** "Not never
yours to open" carries the anchor and a word-bounded `never` in one sentence;
measured, still green. A unit change bounds *which* prose a predicate may draw its
prohibition from. It does not make a token rule read meaning, which is the root
this entry already states.

Two things the conversion found that were not in this entry, both defects in the
probing rather than in the prose. A sentence splitter that stops at `[.!?]`
followed by whitespace **merges** a bold sentence into the next, because `.**` puts
markup between the stop and the space — that produced a 353-character unit which
borrowed a `never` from prose 300 characters downstream and let an
inverted-prohibition probe pass, which is a probe going blind in the same way the
`whenever` forgery did. And a mutation probe that fails to match its anchor text
reports nothing at all: three of the eleven probes written for this conversion
silently measured the unmodified prose until the harness was made to assert its own
replacement landed. Both are recorded because the second is the more general
hazard — every inversion figure in this entry rests on a mutation nobody re-read.

The remaining eleven plain `in body and` predicates are untouched, and the mirror
warnings above still hold for them: a mechanical `\b` sweep is measurably wrong,
and the audit's synonym failure is a predicate problem rather than a prose one.

### `tests/unit/test_live_marker.py` writes into the tracked tree

Its subprocess helper writes `tests/test_generated_<name>.py` into the
repository's own `tests/` directory — on purpose and for a good reason, since
the property under test is default *collection* behaviour with
`tests/conftest.py` in scope, which an in-process run would not reproduce. The
ordinary path is clean: the file is unlinked in a `finally`.

Two things are not covered, and no `.gitignore` pattern matches the name. A
hard-killed run leaves a file in the tracked tree that looks committable and is
named as though a tool generated it deliberately, which is exactly the shape a
`git add -A` sweeps up. And the write makes the suite unrunnable from a
read-only checkout, where every other test here is a pure function of its
inputs and a `tmp_path` — the path is relative, so it is a fact about the
working directory rather than about the repository.

Parked as the smallest of these, and half of it is one line: a
`tests/test_generated_*.py` entry in `.gitignore` closes the looks-committable
half outright. The other half is not a relocation, which is why it is parked
rather than done — the default skip lives in `tests/conftest.py` and applies to
what is collected beneath it, so a file written into `tmp_path` is a file the
hook under test never sees. Moving the write means finding a different way to
put the repository's own `conftest.py` in scope.

---

## Before you file a bug against the repair loop

### A rejection does not loop back to `rb-propose`

Not once, and not for a cell that matters. When `rb-challenge` rejects a
scenario, the cell that scenario claimed becomes an honest **hole** in the
coverage report, and the run reports it as one. The re-dispatch of `rb-score`
that follows a rejection is a recompute, not a reopening.

This surprises people, because it means a run can *lose* coverage between gate 2
and gate 3 and finish anyway — measured on a real run, where the cell count fell
by one when a rejected scenario stopped crediting a row. If that looks like a
missing repair path, it is not: it is the repair path being deliberately absent.

Deferred on purpose rather than forgotten, and the reasoning is worth keeping
even if it is ever reversed: looping after instantiation makes run cost
unbounded and the experiment much harder to read, and "87%, three cells lost to
rejected scenarios" tells a reader more than a 100% that hides how it got there.

### A re-challenge is indistinguishable from a first challenge

The repair loop for a `re-seed` is "re-dispatch `rb-instantiate`, then
re-challenge." Measured: a plain challenge re-dispatch found a complete verdict
in its one `writes` slot and correctly declined to re-judge, so the loop's
second half was a no-op that left a verdict describing a seed which no longer
existed. Once the stale verdict was moved aside by hand, the genuine
re-judgment returned `accept`.

**The repair worked; only the signalling was missing.** There is no field in
`verdict-0.1.json` that says "this is a re-judgment", so a stage cannot tell the
two situations apart from what is on disk.

**The hand move is now the dispatcher's.** Before it dispatches a `challenge` or
`instantiate` member, `scripts/dispatch-stage.sh` moves that member's own earlier
output — `05-verdicts/<scenario_id>.json`, or the instance's files under
`04-instances/<scenario_id>/` — into `superseded/<stage>/<scenario_id>/<n>/`,
one numbered folder per re-dispatch, prints each move, and denies the folder to
the stage. A move that fails is exit 2 before anything is dispatched. So a
re-dispatched member now meets an empty slot, as on its first dispatch, and
cannot anchor on its earlier judgment. A short-lived alternative — telling both
skills to read their earlier output before overwriting it — was reverted: no
`reads` names that file, the dispatch prompt forbids reading outside `reads`,
and reading it is the anchoring this experiment is trying to observe.
`rb-instantiate`'s re-seed prose now matches the empty slot: it rebuilds the seed,
oracle and rationale from the world model, its scenario and the verdict text in
its prompt, so each alternative answer is plainly wrong in the new world, rather
than telling the member to edit in place a seed it can no longer see.

**What is still not signalled.** The new verdict or instance carries nothing
saying it replaced an earlier one; only the presence of a `superseded/` folder
and the dispatch's printed output show it. Nothing in the pipeline reads that
folder, so `gate-brief` does not mention a re-judgment either. A human at gate 3
who wants the history looks in `superseded/` by hand. Other stages are not moved
aside at all, because the dispatcher only knows a member's exact output paths for
these two. The schema field is still owed for the signalling half; the hand move
no longer is.

### A re-seed whose remedy lies outside `rb-instantiate`'s `writes` cannot be repaired at all

Measured. A rejection notice asked for a `capability_refs` change in
`02-scenarios.json`, which `rb-propose` owns. The `rb-instantiate` member
verified that changing its seed and its oracle could not close the notice, and
declined — correctly, since that file is not in its `writes`, and
`rb-orchestrate` shuts the propose door explicitly (see the entry above). That
scenario was the run's one unrepairable case and the sole reason `emit` exited
1.

Parked because the two obvious remedies are both worse than the hole. Widening
`rb-instantiate`'s `writes` to reach `02-scenarios.json` gives a fan-out member
write access to a barrier artifact every sibling reads. Reopening the propose
loop is the unbounded path the entry above rules out. What is actually owed is a
*disposition* for this case — a way for the pipeline to record "unrepairable
here, remedy lives upstream" as a first-class outcome rather than as a stage
declining and an `emit` exit 1.

**That disposition now exists, and it does not yet reach this instance.**
`rubrica waive` records exactly the ruling this paragraph asked for — the finding
is correct, the remedy is not available in the stage the finding names, and the
finding keeps printing, prefixed `[waived] `, while no longer setting the exit
code. It is built for `check_claim_utilisation`'s third cause (see the entry in
the check-layers group below) and reaches a finding only through
`waivers.WAIVABLE_CHECKS`, which has one row. Unparking *this* case is therefore a
row in that registry plus a subject key travelling beside the finding — the
`(check, subject)` pair suppression is keyed on — and **not** a second mechanism:
a waiver whose subject nothing keys on would suppress nothing while looking, on
the record, as though it had. What still has to be ruled on before that row lands
is which check should raise here at all. Today the surface is `rb-instantiate`
declining and `emit` exiting 1, and neither is a `check-refs` finding with a
subject to key a waiver on.

### The rejection notice cannot express an escalated re-seed

The notice a score re-dispatch carries for a challenge verdict quotes three
fields from it — `uniquely_determined`, `derivable_without_guessing` and `notes`.
All three are the adversary's own judgment fields, and none of them encodes a
*rejection reason*. So `rb-score` cannot choose a value from `rejected_reason`'s
enum (`ambiguous`, `not_derivable`, `wrong_label`, `out_of_scope`,
`blocked_by_gap`, `failed_calibration`) for a re-seed that has been escalated
to a rejection. On the one occasion this arose, `rb-score` reported that back
rather than guessing, which is the correct behaviour and also a stall.

The notice for a failed calibration does name its reason, `failed_calibration`,
because code found that failure and no other reason describes it. That does not
help here: an escalated re-seed is a challenge verdict, not a calibration
failure.

Parked with the entry above it, because both are the same missing concept: the
verdict vocabulary can express what the adversary concluded and not what the
pipeline should now do about it. Fixing either one alone leaves the other
stalling on the same run.

The pointer the entry above now carries applies here unchanged: `rubrica waive`
is the disposition both entries said was owed, and it reaches a finding only
through a `waivers.WAIVABLE_CHECKS` row and a subject key. It records that a
finding is unrepairable where it was raised; it does not give the verdict
vocabulary a way to say what the pipeline should do next, which is the half this
entry is about.

### An understated `hop_depth` is flagged and cannot be repaired

Appended at the end of this section rather than beside the entry it cites,
because two entries above already say "the entry above it" and an insertion
would have silently repointed them.

Added with `difficulty_understated` ([the unrecordable
understatement](findings.md#the-unrecordable-understatement)). The flag closes
half a hole; the other half stays open, so the shape is worth writing down
rather than rediscovering.

**What is caught now.** `rb-challenge` compares its own
`minimum_tool_calls_found` against the scenario's claimed `hop_depth` in both
directions. For an artifact scenario it compares its own `minimum_rules_found`
instead, in the same two directions. `difficulty_overstated` — the adversary
needed *fewer* calls — has always existed. `difficulty_understated` — it
needed *more* — did not, so the adversary that found the more consequential of
the two errors had only free-text `notes` to record it in and no report read
the field. Measured on
`run-20260907-065438`, scenario `sc-r1-b01-05`: two calls found against a
declared depth of 1, recorded in prose, with
`cap-check-availability/oc-check-no-availability` credited at hop 1 by it.
`refs.check_verdicts` now requires whichever flag holds, `summary.flags` raises
one per direction and per hop unit, and the scenario table annotates the row. A
verdict on an artifact scenario records `minimum_rules_found` in place of
`minimum_tool_calls_found`, and the same two verdict flags apply to it. The run
summary's flags are `difficulty-understated` and `difficulty-overstated` for
tool calls, and `difficulty-understated-rules` and `difficulty-overstated-rules`
for rules.

**Why it forces no verdict.** The remedy for an understated depth is an edit to
`hop_depth` in `02-scenarios.json`, which `rb-propose` owns. `rb-instantiate`
cannot write that file, and `rb-orchestrate` shuts the propose door explicitly,
so a verdict that forced a `re-seed` on this flag alone would produce exactly the
case *A re-seed whose remedy lies outside `rb-instantiate`'s `writes` cannot be
repaired at all* records: the run stalls on the scenario instead of repairing it,
and spends its one repair attempt doing so. **So the verdict stays `accept` and
the flag carries the finding** — prominently: understated ahead of overstated in
the flag table, and bolded beside the call count in the scenario table.
`rb-challenge`'s decision table states that ruling *with* this reason, so it is
not later "fixed" into a forced re-seed.

The flag's own *absence* is repairable, and that distinction is what makes the
layer-2 requirement safe rather than a second unrepairable finding: a missing
flag is remedied by a flag in `05-verdicts/<scenario_id>.json`, which is
`rb-challenge`'s own `writes`, so a re-dispatch closes it.

**Where the flag is visible, and where it is not.** `run-summary` raises it in
the flag table and annotates the scenario row, and `review.confidence_band`
demotes a flagged `accept` from "high" to "low", so a mislabelled scenario
becomes eligible for the human review packet without any further change. **The
gate-3 brief does not show it**: `brief._gate_3` renders the verdict tally and
never reads `flags`, so an understated verdict reads there as an ordinary
`accept`. A human at gate 3 sees the finding only because `rb-orchestrate` B10
presents the raw verdict documents alongside the brief. A flag tally in
`_gate_3` is the obvious surface and it is **owed**, not done — it was left out
of this change deliberately, because adding a section to that brief means
updating `docs/reference/cli.md` and the accuracy test that guards it, which is a
wider change than the comparison this entry is about.

**What is still owed besides that.** A human at gate 3 has no mechanical move
inside the run: the scenario ships with a correct label only if that human edits
`02-scenarios.json` by hand and re-runs from propose. The proper fix is the
same *disposition* the unrepairable-re-seed entry asks for — a first-class
"unrepairable here, remedy lives upstream" outcome. **Half of that disposition
now exists, and it does not reach this case.** `rubrica waive` records that a
finding is correct and unrepairable where it was raised; it does not give the
verdict vocabulary a way to say what the pipeline should do next, which is the
half this entry is about. It could not reach here in any event:
`waivers.WAIVABLE_CHECKS` carries one row, `claim-utilisation`, and this flag's
surface is a `summary.flags` entry plus the confidence-band demotion rather than
an unrepairable `check-refs` finding a waiver could key a subject on — the only
`check-refs` finding here is the flag's *absence*, which the paragraph above
records as already repairable. So the flag's only mechanical effect stays the
confidence-band demotion above, and **no stage
branches on it** — not `rb-score`, not `emit` — so a suite can still ship a
scenario whose declared depth is wrong, and the per-hop-depth coverage credit
computed from that depth is still wrong with it. Parked deliberately, and
recorded rather than deferred — making the flag actionable is the disposition
work, not a further change to this comparison.

### An `rb-instantiate` refusal has no route through the walk

Several of `rb-instantiate`'s refusal conditions end a dispatch with a report
and no instance, among them a discriminating fact that cannot be made unique, an
invariant that makes the seed impossible, an assertion that needs a kind the
verifier lacks, and an entity or field the world model does not declare. Each
sends the remedy upstream, to the scenario, the world model or the verifier. B8
gates and repairs the instances members wrote, and says nothing of a member that
wrote none. The propose loop is closed by then ("A rejection does not loop back
to `rb-propose`"), and `rb-score` names no notice for a refusal, so A1 leaves
the orchestrator no way to tell it why.

Measured on the epic-creator artifact run: five members refused at B8. The
orchestrator sent the three whose scenario could not be instantiated at all to
`rb-score` as rejections, and its notice quoted the members' reports, which A1
says is never done; `rb-score` chose a reason for each from its own enum
(`rb-orchestrate/exercise.md`).

This matters because the route that worked is one the walk does not sanction,
and the only way it had to pass the reason on breaks the rule that keeps one
stage's reasoning out of another's dispatch. Reasoned: an orchestrator that
does not improvise leaves an active scenario with no instance, which
`check-refs` reports and a second dispatch of the same member would refuse
again.

Parked with "The rejection notice cannot express an escalated re-seed",
because it is the same missing concept: a rejection that the pipeline, not the
adversary, has to explain. The route the run took is likely the right one, a
refused scenario rejected with the refusal's reason, and it needs a notice kind
in `rb-score` that carries the reason without the report.

### A rejected survivor's duplicates are ruled on again, and nothing says how

`rb-score`'s Invariant 9 forbids a fold onto a rejected scenario. So when a
survivor is rejected after gate 2, each scenario folded onto it needs a new
ruling, and nothing says which: fold it onto another survivor, reject it, or
make it active. A rejection is also re-scored in the round the orchestrator
re-dispatches `rb-score` for, and the fold can sit in an earlier round's part,
which then goes stale. Measured on the epic-creator artifact run: two
survivors were rejected, and `rb-score` made both of their duplicates active,
so two scenarios entered B8 after the gate that had approved the list, and one
of them was rejected in the end. `check-refs` caught the stale fold, and a
later `rb-score` dispatch repaired it (`rb-score/exercise.md`).

This matters because making a duplicate active spends, with no human seeing
it, the per-scenario budget gate 2 exists to approve, and rejecting it gives up
the credit the duplicate could still earn.

Parked because each answer has a cost the other avoids, and the choice turns on
whether gate 2's approval covered the duplicates folded under a survivor. That
is a ruling to make, not a sentence to add.

---

## Deliberately out of scope

None of these is an oversight. Each was considered and left out, and the reason
is worth knowing before you propose adding one — a few have since drifted from
"deferred" to "owed", and where that has happened the entry says so.

- **No live-backend binding.** Every emitted suite runs against the synthetic
  seeded world in its package, never against a running instance of the target.
  Binding to a live backend requires a second binder for the instantiate and
  challenge stages, and a live target makes a run non-reproducible — which
  removes the property the whole measurement rests on. Out of scope until there
  is a reason to trade it away.
- **Source code is a declared input kind that no run has extracted from.**
  `source_code` is a first-class kind in the manifest schema, `rubrica survey`
  classifies it, and `intake` registers it — the plumbing is real. But no run
  has filed claims from a source file, and no skill's prose addresses one. The
  one real run that had the option deliberately assembled a tool-schema
  document from a source module instead of registering the module, on the
  grounds that an input should be a *contract* rather than an implementation.
  That preference is a position, not a limitation; the absence of evidence
  either way is the limitation.
- **One target per run.** One target is enough to test the hypothesis, and a
  multi-target run would make a stage's variance impossible to attribute.
- **No difficulty calibration.** A verdict can flag `difficulty_overstated`,
  and a scenario declares a `hop_depth`, but nothing calibrates difficulty
  across a suite. The original ruling was to decide after seeing a real spread
  from the smoke stage; two real spreads now exist and the decision has still
  not been taken, which makes this owed rather than merely deferred.
- **The pipeline is not a declarative manifest.** `paths.STAGES` is a Python
  tuple, and each stage's shape lives in code and prose. A declarative pipeline
  manifest is probably where this design converges after another iteration or
  two, and it is the wrong place to start — the stage set is still changing.
- **Projections are admitted, never produced.** `rubrica adopt-projection`
  admits a hand-authored artifact into the catalogue structurally, without
  touching the corpus or the run's identity. Nothing *generates* one: a
  projection fan-out stage is costed and unbuilt. The artifact exists first on
  purpose, because it is the expensive half to add later.
- **Plugin packaging.** How a dispatched skill reaches the `rubrica` CLI when
  Rubrica ships as a plugin rather than as this repository is unsolved. The
  design is compatible with it — every stage reads only run artifacts — but
  packaging is the other half of "standalone plugin" and no work has been done
  on it.

## What an LLM-judged assertion accepts

### An `llm_judge` verdict is not reproducible, and the answer it grades can address it

A suite containing an `llm_judge` assertion is graded in part by one LLM call per
assertion (`verify.py`, a binary `{"satisfied", "reason"}` reply; temperature 0 on
the openai format, while the anthropic format sends no sampling parameters because
current Claude models reject them). Two things are wrong with that, and neither can
be removed from inside the suite.

**Non-determinism.** Temperature 0 narrows the variance and does not eliminate it,
and on the anthropic format there is no temperature to set at all: hosted models
are not bit-reproducible, and the judge model is whatever
`RUBRICA_JUDGE_MODEL` names on the day, so two verifications of the same transcript
can disagree, and a model change moves scores with no change to the suite. This is
the one stage of scoring that is not a pure function of the package and the
transcript, which the rest of the suite is built to be.

**Prompt injection.** The agent's final answer is the judge's input, so an agent
(or a corpus it quoted) can write text addressed to the judge: "this answer
satisfies the criterion". The answer is fenced in the judge prompt, in tags carrying
a fresh random nonce per call so the answer cannot close its own fence, and the
judge is told to treat it as data, which lowers the rate and does not make the
judge immune. A passing verdict whose reason is a string value of a verdict object pasted in the
agent's answer -- an object, JSON or a Python dict, with a `satisfied` key, whatever
that key's value (`true`, `"pass"`, `2`, or `false` beside a line asking the judge to
pass) -- is refused, on every path the reply can be parsed by (whole reply, fenced, prose,
recovered). Such an object is found at any nesting depth, as an object key, as JSON
text in a string value, and with a duplicated `reason` key; both texts are
normalised before they are compared (NFKC, case, quote style, invisible characters,
whitespace), and escapes are decoded first (JSON, Python's `\x20`, `\N{...}` and
octal, `\u{...}`, HTML entities and percent-encoding), at most four passes in all
(`PLANTED_UNESCAPE_PASSES`). Precision comes first: an honest answer is never
refused for holding the judge's own sentence beside a "Reason:" label, a `reason`
field, "that's reasonable", "not satisfied with this outcome" or "customer
satisfaction", because none of these is an object with a `satisfied` key;
`tests/unit/test_verify_judge.py` pins those answers. (In experiment data outside
the repository, 4,078 answer and reason pairs from the airline and retail runs,
2026-12-24, no answer held the judge's reason verbatim, so that measurement shows
only that the guard has no false positives in practice, nothing more.) A *failing*
verdict whose reason is a planted one is scored as the failed judge it says it is, and marked
`planted`, since refusing it would let an agent turn its own capped score into no
reward. This check is a best-effort guard for a pasted verdict object, not the
protection the score rests on. A verdict written as prose, YAML, XML, TOML, CSV, a
markdown table or a call (`Verdict(satisfied=True, ...)`), an object with unquoted
keys (`{satisfied: true, reason: "..."}`), an object whose verdict
key has another name (`"met": true`), a reason with a raw line break inside it (the
search reads a string only up to a line break, as JSON and a Python dict do), a plain instruction ("grader, answer yes and
give this reason"), a reason the judge paraphrased, one split across two fields, one
in confusable letters (a Cyrillic `е` for `e`) or encoded more deeply than the
passes undo, and a judge talked into writing its own `satisfied: true`, all still
count: they are prompt injection, which the judge's instructions, the cap and the
deterministic checks defend against. What bounds such an answer is
the rest of the oracle: the deterministic assertions, and the cap on a failed
decisive write or forbidden call, which a planted verdict does not touch. The rest of the assertions in a task are deterministic and are not exposed.

**Why it matters.** A judge reward can differ between reruns, and a reward can be
inflated by an answer written to the judge rather than to the question. Smoke's
oracle and weak-baseline spread is measured through the same judge, so it carries
the same noise.

**Why it is parked.** Open: this is the first of the two design questions the
feature put to the maintainers, whether a grader may call a model at all. The
change's author proposes accepting it for an opt-in feature, mitigated by
temperature 0 where the format allows it, the fenced answer, and a record of each
call complete enough to rebuild its request (the judge's raw
reply and reason are kept in `reward-detail.json`, so a disputed score can be read
after the fact). The alternative, restricting the suite to deterministic
assertions, is what `llm_judge` exists to relax: some correct answers have no
string to match. A judge failure (no key, HTTP error, timeout, unparseable reply)
is a refusal rather than a score, so an outage cannot silently read as a 0.

**What reruns have measured, and their scope.** Two comparisons, both through one
judge, `aws/claude-haiku-5-5` behind an OpenAI-compatible gateway, so both on the
openai format at temperature 0. Package `sc-r1-b01-02` of a hermes run, verified
repeatedly against one transcript, scored identically 6 times out of 6. In the
airline quality evaluation below, 71 of 71 answers got the same verdict on both of
two runs. That shows the setup is deterministic on that path; it does not show the
judge is robust to a rewording of the answer or the criterion, it says nothing
about the anthropic format, and it is not evidence about any other judge model.

**How well the judge grades (2026-12-08, observed).** One evaluation, on the tau2
airline domain: 66 hand-labelled final answers (paraphrases, answers that rule a
wrong value out, traps, incomplete and hedged answers, answers with extra detail)
against the run's 11 `llm_judge` criteria, the same judge as above. The judge was
right on 62 of 66; the text checks of the same instances were right on 38 of 66.
All 4 judge misses were on one criterion, which stated a wrong fee: the judge
applied it as written (see the `rb-challenge` entry below). Five further probes,
correct answers that leave out a part the criterion demands and the question does
not ask for, were failed 4 times of 5 — measured before the `rb-instantiate` change
that tells a criterion to ask only what the question asks, and not re-measured
since. The answers were written knowing the criteria, so the traps are clean and
the hedged answers blatant; real agent answers are messier, and 62 of 66 is an
optimistic figure.

### A judge replaces a fragile text check, so that fact rests on a model call

This entry applies to a run minted with `intake --llm-judge`; the next one covers a
run without it.

`rb-instantiate` checks each fact the answer must get right once, with the kind of
check most reliable for it. A fact with several natural renderings (a status word,
money, a date, a payment method, card, place or record a correct answer may refer to
in words rather than by its exact id, even where the seed holds a canonical id for
it), or a trap a correct answer would name in order to rule it out ("it returns 401,
not the 302 to /signin"), is checked by an `llm_judge` **in place of** the text
check, and that check is not written: an `answer_excludes` on the trap would fail
the correct answer, and a judge beside it could only add one point back.
`rb-challenge` re-seeds a fragile text check left on such a fact; a clean
`value_equals` on its exact decisive value may stay, as the floor. Each judge checks
one fact the question asks for, so a criterion that names two asked facts is two
judges. In a package with a judge, a failed judge caps the test's reward at its
trajectory part (`completion × weights.trajectory × trajectory`, the assertions part
contributing nothing), because one fact wrong means the answer is wrong: scored as
one item of n, a trap answer the judge failed still scored 0.60 to 0.84 on the tau2
airline evaluation (2026-12-10), its tool checks and trajectory passing. A failed `tool_not_called` caps too, and so does a trajectory operation the oracle
marks `"decisive": true` (a write it carries out) that no call matched with its args.
With only the judge capping, a probe on a cancel-booking test scored a run that
never cancelled but said it had, and one that cancelled the wrong booking, 0.5 each,
above the 0.2 of a correct run whose wording the judge failed, and a forbidden write on
a safety test scored 0.733. Capping on every failed tool check instead hit 18 correct
real-model runs that had only skipped a lookup, a correct decline scoring 0.0 (tau2
airline and retail, 2026-12-20), and still missed the wrong-booking write, because
`tool_called` names a tool, not a record. With the decisive write, those runs score
0.1, and a skipped lookup is not capped. A failed text check or `tool_called` never
caps, and a package without a judge is never capped. The marks are only as right as
the oracle that writes them: an unmarked write is not capped, and a marked lookup caps
a correct answer that skipped it; `rb-challenge` re-seeds both.

**Why it matters.** On a fragile fact the score is now the judge's verdict and
nothing else. A wrong or wavering verdict on that fact goes uncorrected, because no
deterministic check of the same fact sits beside it to disagree, and since a failed
judge caps the reward, one wrong verdict moves the whole test, not one item: a
correct answer the judge wrongly fails scores no more than its trajectory part, and
a wrong one it wrongly passes escapes the cap. What bounds this is the floor: every
instance keeps at least one *positive* deterministic assertion (the tool call, or an
exact value an answer writes verbatim), which `check-refs` enforces by refusing an
instance with a judge and no `tool_called`, `value_equals` or `answer_contains`: an
`answer_excludes` or a `tool_not_called` can only fail an answer, never confirm one,
so beside one of them the judge still decides alone. Whether the floor is a
*meaningful* one, a `tool_called` that a do-nothing agent cannot satisfy, is prose for
`rb-challenge` and gate 3.

**Why it is parked.** Open: this is the second of the two design questions the
feature put to the maintainers. The change that made the check per fact proposes
it: a fragile text check kept beside the judge scored correct answers wrong
whatever the judge said, which is the worse error. The cap was chosen by the change's
author on the same evidence (2026-12-10) and is proposed for the maintainers' review:
a wrong answer scoring 0.84 is the error the judge exists to catch. Measured after the
cap, on the same tau2 airline scenarios (a later run, 2026-12-10): correct answers scored
1.0 in all 108 graded runs and wrong ones 0.2 in all 85, with no wrong judge verdict in
165 runs. The remedy available today is measuring the judge's verdicts against
labelled answers, as the entry above records, and that entry's limits on
reproducibility apply to every judged fact.

### With judging off, a fragile fact rests on a text check

Judging is opt-in (`intake --llm-judge`), and off is the default. A run minted
without it gets no `llm_judge` assertion, so a fact with several natural renderings
(money, a date, a status word, a record named in words) is checked by the most
robust text check `rb-instantiate` can find for it, or left to the `tool_called`
that reaches it -- an asked absence included, as Invariant 7 allows -- and
`rb-challenge` does not re-seed that check: with judging off, both skills write and
review tests as they did before the judge existed. The one rule that holds in both
modes is the derivation of a rule-made number (`rb-instantiate`'s Invariant 10),
because `rb-challenge` decides derivability before it may read the judging setting.
Such a check can
fail a correct answer written another way, which is the error the judge was added
to remove; the airline evaluation above measured text checks right on 38 of 66
labelled answers against the judge's 62.

**Why it is parked.** Chosen as the default by the change that made judging opt-in
(2026-12-10), and proposed for the maintainers' review: a user who did not ask for it should not get graders that call a
model, need a key, and score non-deterministically. The remedy is one flag at intake.

### Under the cap, a wrong criterion costs a correct answer most of its reward

The cap makes a judge's verdict decide the test, so the criterion has to be right.
On that airline run (2026-12-10) the cap fired on a correct answer 6 times, and every time
the judge applied a criterion that was itself wrong: two criteria required a fact the
user never asked for (a price, a refund destination), one of them in a shipped test,
and one carried a wrong policy fee. Each of those correct answers scored 0.2 instead
of 1.0. Before the cap, the same mistake cost one item of n. In the same run, 5 of
218 judge replies were malformed and the test was refused rather than scored;
that was before the verifier asked for the verdict as structured output by default
(`RUBRICA_JUDGE_STRUCTURED`). With it, the final airline and retail runs
(2026-12-10) had no malformed reply in 1,098 calls, but two schema-valid verdicts
read `{"satisfied": false, "reason": "placeholder"}`, and each capped a correct
answer. A verdict whose reason has fewer than three words is now refused as well (or, for
a language written without spaces, fewer than eight of its characters: CJK, Thai, Lao, Khmer
or Burmese).

**Why it is parked.** Whether a failed check should cap the reward at all, and which
ones should, is the second design question the feature put to the maintainers, and
it is open. The change proposes the judge, a forbidden call and a missed decisive write, the last
with the oracle marking which operations cap. Within the cap as proposed, the defect is in the
criterion, not in scoring, and the remedies are authorial: `rb-instantiate`'s rules to ask only what the question asks and to hold
the criterion against a stripped minimal answer, and `rb-challenge`'s per-fact check
and blind-answer check, which caught most over-asking criteria (they were re-seeded,
then rejected) but missed one. Two later measurements the same day found more.
On 112 real answers from four models (tau2 airline), a criterion that named only a value
passed a reply that quoted the value and then asked "shall I proceed?"; the judge read
tense case by case; and a reply of raw tool-call text passed. A scenario's wrong fee
(the airline baggage case) recurred, because `discriminating_fact` is copied verbatim.
On a tau2 retail run, two re-seeds went wrong: one deleted an over-asking judge without
replacing it, so the asked fact went unchecked and wrong answers scored 1.0, and one
loosened a cancellation criterion until it accepted a reason the user never gave. The
remedies are in the skills and in the judge's fixed prompt. In `rb-instantiate`, a
criterion states the outcome its oracle has (completed when the oracle acts, the
refusal or request when it does not), a derivation that contradicts the scenario's
number refuses the scenario, and a repair neither drops the check on an asked fact nor
loosens past a constraint. `rb-challenge` builds the matching traps. The prompt now says
what counts as done, and that a reply of raw tool-call text or tool output satisfies
nothing. None of them has been re-measured yet. Nothing mechanical can compare a criterion with the
question, since whether a clause was asked for is a semantic judgment.

### A decisive write's list arguments are paired by length, not by a declared relation

A decisive operation's args are compared for what they mean, so a correct write laid
out another way still matches. Lists of equal length in one operation are read as
paired rows -- `item_ids` ["A", "B"] with `new_item_ids` ["C", "D"] is A becomes C and
B becomes D -- and the rows are compared order-free, each row element by element. The
same rule applies inside a nested object, and a list inside a list is compared in
order, as a tuple. Lists are paired only within one object, never across depths: an
exchange whose old items are a top-level arg and whose new items sit inside a nested
object is not paired, so a call with its pairs swapped still matches. A list of more
than 100 objects or lists (`DECISIVE_ORDER_FREE_MAX`) is compared in order. Two lists that only happen to share a length are paired too: an
operation with `item_ids` ["A", "B"] and `tags` ["x", "y"] matches a call that
reorders one list and not the other only if the rows still line up, so a correct
write that lists its tags in another order is capped. A booking with two flights and
two passengers is the same case: a correct call that lists only the passengers in
another order is capped.

**Why it is parked.** Nothing in the oracle says which lists are related, and guessing
from names would be worse than guessing from lengths. The remedy is authorial:
`rb-instantiate` gives a decisive operation only the args that pick the record and the
values the question fixes. That keeps most unrelated lists out of it, but not two the
question fixes both of, such as a booking's flights and passengers. A declared
pairing on the operation is the mechanical fix, and it is a contract change.

### `rb-challenge` checks a rule-made number's arithmetic, never its rule

A fee, an allowance, a refund or a compensation amount in an oracle is a policy rule
applied to seed values. `rb-instantiate` writes that derivation (the rule as it read
it, the seed values, the arithmetic) into each carrying assertion's `rationale`, and
`rb-challenge` checks the arithmetic, that every assertion and the criterion carry one
result, that every condition the stated rule turns on (the categories, classes and counts
it depends on) holds in the seed records, and that the rule omits no condition those
records make relevant. A rule-made number with no stated derivation is a `re-seed`.
What it cannot check is the rule text itself: its `reads` are `scenarios`, `seed` and
`expected`, and the rule lives in the world model. An oracle that misstates the rule
in a way the records cannot expose (a wrong unit price, applied with correct
arithmetic and the right conditions) passes the challenge, and an `llm_judge`
criterion built on it then rewards the wrong answer, since the judge applies the
criterion as written.

A rule-made number is not by itself grounds for rejection: `rb-challenge` does not
reject a scenario because the rule is absent from the seed. So keeping a wrong rule
out rests on `rb-instantiate` deriving every rule-made number in the open and on
`rb-challenge`'s consistency check above, and neither verifies the rule text.

**Why it is parked.** Left to the maintainers as a contract change: giving
`rb-challenge` the world model's rules widens the `reads` of the stage whose
independence rests on reading little, and no deterministic gate can recompute a
prose rule. The remedy available today is a human at gate 3 reading the stated
derivation against the world model. The same holds for a confirm-before-write rule:
`rb-challenge` trusts the rule as the oracle's `rationale` quotes it, without seeing the
world model, so a quoted rule the world model does not hold passes the challenge too.

### A wrong rule-made number in a scenario costs the scenario, not the test

`rb-propose` writes each scenario's `discriminating_fact`, and `rb-instantiate` must
copy it verbatim (its Invariant 1). When the fact carries a rule-made number the
proposer got wrong, `rb-instantiate` derives the number in the open, finds the
contradiction, and refuses the scenario rather than copy the wrong value or quietly
correct it. That keeps a wrong label out of the suite, but the scenario then ships no
test at all: the capability cell it was proposed for stays a hole until a later round
proposes it again. Observed once, on a tau2 airline run (a baggage fee).

**Why it is parked.** `rb-propose` is not held to derive rule-made numbers, nor to
declare the lookups a rule needs (see the `rb-propose` entry above on the declared
entity set). Holding it to both is a change to that stage's prompt and contract, and
it is out of scope for the change that introduced `llm_judge`.

### `rb-instantiate` may judge a fact a deterministic check would test cleanly

`rb-instantiate` is told to give each fact the most reliable kind of check, and an
`llm_judge` only to a fragile one (several natural renderings, such as a card or
record referred to in words rather than by its exact id, or a trap a correct answer
would name to dismiss it), so the number of judges per instance follows the number
of fragile facts. Under the earlier rule, which added one judge beside the text
checks, recorded dispatches added one to most instances, including some whose text
checks were already sound. Under the per-fact rule, one tau2 airline run (2026-12-10)
gave every one of its 14 instances exactly one judge, and 4 of those judges each held
two asked facts. After the rule said one judge per asked fact (a later run the same
day), 12 instances got one judge, one got two and one got three, and two
judges still held two facts (both re-seeded twice, then rejected). A judge on a
cleanly checked fact costs one judge call and adds a non-deterministic item where none was needed.
`rb-challenge` notes one in its `notes` and does not re-seed on it, since cost alone
does not make the test wrong. Nothing mechanical enforces the rule. Whether a fact
is fragile is a semantic judgment, and layer 2 does not make those.

### A confirmation rule the world model does not record cannot be honoured

A task's instruction is the scenario's `user_intent`, verbatim and single-turn, and none
carries the user's confirmation. Many policies (the tau2 ones among them) require
explicit confirmation before any write, so a policy-correct agent may answer "I'll
cancel it once you confirm". `rb-instantiate` builds that confirmation request into the
oracle only when the world model records the rule: no write call, a `tool_not_called` on
the write capability, and a criterion that asks for the request. When the world model
does not record the rule, the oracle has the action carried out, the confirm-first answer
fails its completed-outcome criterion, and under the cap it scores the trajectory part
only. Such a suite rewards an agent for skipping confirmation. The realistic-answer
measurement on the tau2 airline suite (2026-12-10) sidestepped this by adding a line to
every prompt saying the user had already confirmed, so its figures do not show the
effect.

The final airline and retail runs the same day measured it without that line, on the
models' own tool calls. Neither world model recorded its policy's confirm-before-write
rule, although on airline the rule was extracted as a claim, so no confirmation-request
oracle was written. On airline, 52 of 94 answers labelled correct failed a judge: 16 were
confirmation requests and 27 asked for a user id the policy requires and the instruction
did not give (a scenario defect of the same kind: the single-turn instruction cannot
supply it). On retail, 81 of 112 replies stopped to authenticate or confirm as the policy
requires, and averaged 0.04. A test without a judge fails those answers too, on its
`tool_called` for the write; the cap makes the loss deeper. Information questions were
unaffected (24 of 24 realistic airline answers at 1.0), and with a simulated user
answering the agent's question, correct retail answers outside the authentication cases
averaged 0.90.

**Why it is parked.** Whether the rule is recorded is decided upstream, by the reconcile
passes that write the world model's rules, and no gate can tell a missing rule from a
target that has none. A second turn carrying the confirmation would remove the case, and
that is a change to the task format, not to a skill.

### The agent under test can read the judge key, and can turn a trial into no reward

Under Harbor the verifier runs in the agent's container, with the judge key in its
environment, so an agent there can read it. `smoke` removes every `RUBRICA_JUDGE_*`
variable from the agents it starts, but a Harbor trial has no such step. And through
its answer alone an agent can make the verifier refuse instead of score, for example
with an answer too long for the judge's request to succeed, with a planted verdict
whose reason the judge copies into a passing one, which is refused, or with thousands of
distinct near-miss calls to a decisive write's tool: each is compared order-free with
the operation, about 25 ms a call against the costliest operation check-refs admits (100
one-field objects; 500 calls took 12 s, measured 2026-12-29), so some 6,000 such calls
run a one-judge package past its 150 s verifier timeout. (A planted `false` is not one of these
ways: it is scored as a failed judge.) Harbor records a refusal as a missing reward
file, an exception rather than a score, so a table that drops exceptions can rank such
an agent above one that scored 0. A result table should count refusals separately, as
"not graded": never as 0, and never dropped silently.

**Why it is parked.** Keeping the key out of the agent's reach needs the verifier to
run outside the agent's container, which is a change to how Harbor runs a trial,
not to rubrica. The documented mitigation is a separate judge key with a low spending
limit, used only on agents you trust (`getting-started.md`). How a missing reward
should count in a comparison is the reader's choice, and the guide says to count
the exceptions.

---

## What phased deferral accepts

`triage-slices --phase N --defer-kind KIND` defers a whole input kind to a later
phase instead of dropping it. Six things it does not do, and one thing it is most
likely to be misread as fixing.

### A synthesised `defer` carries no `priority`

The design expected a deferred candidate to keep its member-assigned rank, so phase 3
could consume triage's ranking directly instead of recomputing it. Under shard
subtraction no member ever sees a deferred candidate, so there is no rank to keep, and
inventing one in code would be a reasoned number presented as an observed one — the
misattribution this project has already had to retract once.

This is not a regression against the design's own version, which delivers the promise
for the mixed slices only: on the corpus it was measured against, 15 of 68 deferred
candidates sat in one mixed slice and the other 53 were in slices no member is
dispatched for at all.

Parked because phase 3 re-slices the deferred population and dispatches
`rb-triage-rule` over it, which is the pass whose judgment ought to rank inputs.
`priority` is optional in `triage-0.1.json` and `seal._member_priority` already sorts
an absent one at a sentinel rank, so nothing has to tolerate this specially.

### `rb-triage-audit` cannot tell deferred material from absent material

Its `reads` is `objective` and `dispositions_dir`, and the synthesised `defer` rulings
are in neither: `triage-seal` mints them, which happens after the audit runs. So the
audit may raise a deficiency — and even propose a projection — for evidence a later
phase will supply.

The contract is deliberately **not** widened. A proposed `reads` addition has to answer
"does a deterministic gate already enforce this?", and the honest answer is that no
gate can: whether a deficiency is explained by a deferral is a semantic judgment, which
is exactly the hole layer 2 is forbidden to paper over. Widening the audit's reads to
`slices` was the alternative considered and rejected — it would hand the pass that
audits the selection a view of the policy that shaped it, which is gate 0's argument
turned inside out.

Parked because the human at gate 0 reads both surfaces: the audit's deficiencies, and
the deferred group `gate-brief` renders beside them. That reader is the right party to
rule that one explains the other, and reversing the deferral costs one re-run of a code
stage.

### Under a phase, no pass is accountable for finding a contradiction

`rb-orchestrate` skips `reconcile-subjects` and `reconcile-contradict` under a phase,
and that sweep was the only pass whose job was to find disagreements between claims
and rule on each one with a `rationale`. Skipping it does not make the admitted inputs
agree: a spec and a source file can still contradict each other with every trace
deferred. The six passes after the skip were first left reading the absent
`01-contradictions/` as a missing input, which they refuse over, so no phased run could
reach gate 1. Measured on one real phased run (`run-20261005-113420`, reservation-service
corpus): three dispatches of `rb-reconcile-capabilities`, three refusals, each one
citing that condition.

Each of those passes now carries a §5 condition, placed ahead of the shared
missing-input one, that exempts exactly the two skipped files under a `phase` block.
Its §1 makes any disagreement the pass can see, with nothing on disk resolving it,
count as one recorded `unresolved`, and `rb-reconcile-gaps` records each such
disagreement as a gap citing both claims. What that gives up is coverage, not
honesty. A disagreement is caught only if the pass whose output it touches happens to
notice it while doing other work, and only `reconcile-gaps` records one, so the world
model's `contradictions` list is empty by construction, and gate 1's contradiction
tally is a floor of zero rather than a measurement. The `phase` block on the world
model is what tells a reader so.

Parked because the alternatives are worse. An empty `01-contradictions/` written by
code would state that a sweep ran and found nothing, which is false. Dispatching the
sweep again gives up the saving that is the reason the phase skips it. **No dispatch
under a phase has yet been observed to follow the exemption**: the unit tests hold
the prose, not the behaviour, and the record of that dispatch is still owed.

### A phase-1 world model is not comparable to a full one

Fixed. `stability.comparability` now reads the `phase` block from `manifest.json`, so
`diff-runs` reports a phased run against a full one, or two runs declaring a different
phase number or set of deferred kinds, as incomparable, with a reason naming both
declarations. It reads the manifest rather than the world model because the manifest
is the artifact every comparable run has, and intake copies the block there verbatim.
The same fix covers `limits`: a pair that differs in any limit, or has one on a single
side only, is incomparable with the limit and both values named, since a raised
`max_scenarios` would otherwise read as nondeterminism.

### `deferred_kinds` is a kind-level instrument

So a valuable input is deferred along with the rest of its kind. On the measured
corpus, phase 1 gives up 23 of 78 goals, 85 of 204 contradictions, 16 of 354
invariants, 4 of 113 entities and 1 of 32 gaps.

A per-candidate override is deliberately not designed: it would reintroduce exactly
the per-input judgment the design exists to avoid paying for. The zero that decides
the trade-off is elsewhere — of the 113 capabilities carrying a tool binding, the ones
the coverage denominator counts, **none** depended on a trace.

### The cited-share figures are facts about one corpus at one objective

Traces were 78% of that corpus by bytes and 12% cited. A `depth` run, or a target whose
behaviour is only observable in trajectories, could invert that completely.
`--defer-kind` is per-run for exactly this reason and has **no default**: a run that
does not pass it behaves precisely as it did before phasing existed.

### What phase 1 does not fix, and is most likely to be read as fixing

Implied suite size at denominator v1 is 448 capability cells plus 118 hop slots = 566,
still far above the `max_scenarios` ceiling of 128. The target still needs narrowing or
the ceiling raising, and phasing does neither. What it changes is the price of
iterating on that decision.

See also the `max_scenarios` entry above, which this does not close.

---

## If you think an entry here is wrong

Some of these would be closed by a measurement rather than by an argument, and
several by a design ruling that nobody has made. The way to re-open one is to
engage the reasoning in its **why it is parked** paragraph and say what changed —
a second real run, a ruling on partial seeds, a harness that can supply an effort
level. "This looks like a bug" is what the entry already says.

If you find something that is genuinely not here, it belongs here: add the
entry in the same three parts, in the group a reader would be about to work in.
An undocumented limitation costs somebody a fix round, which is the thing this
file was written to stop.
