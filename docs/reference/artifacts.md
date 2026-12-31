# Artifact reference

One entry per artifact kind Rubrica's schemas define, plus the two
human-authored config files no stage produces, and the inputs of the artifact
verifier. Each stage-produced entry states its schema under
`src/rubrica/schema/`, the stage that writes it (`validate.STAGE_ARTIFACTS`),
which stages read it, its on-disk path within a run (`paths.py`), what it is
for, and the fields worth knowing before you open one. Entries are ordered the
way a run produces them, not alphabetically.

`adoptions`, `rulings` and `waivers` are neither stage output nor config: each
is human-authored like the configs, and each lives inside a run like the stage
outputs. `adoptions` sits right after `triage`, which folds it in, and `rulings`
right after `trials`, whose causes it rules on. `waivers` sits last, before
`superseded/` and the configs. `superseded/` is neither: the dispatcher writes
it and nothing in the pipeline reads it. `07-fixes/`, which holds the `fix`
kind, is neither either: two commands write it, `rubrica fix-start` and
`rubrica fix-check`. It sits right after `rulings`, whose task defects it
answers.

The artifact verifier's inputs sit outside both groups. A file reads them,
`src/rubrica/suite/verify_artifacts.py`, which checks each document's
`contract` itself. Their entry follows `suite-expected`, the other verifier's
input. In a run, an artifact scenario's instance holds two of the three: a
task, and two record graphs as its references. Those are the kinds
`artifact-task` and `reference`, whose entries follow `expected`.

Two entries follow theirs. The target pack is the code that writes and reads
those documents for one target. No stage writes it, though `intake` copies a
pack into a run. `calibration` is the verdict `rubrica calibrate` writes for
one artifact task. In a run, `rubrica calibrate --run` writes one per artifact
instance, under `05-calibration/`. After it come the agent-eval-harness
dataset that `emit --format aeh` writes, and `dataset-annotations`, the one
file of each case that a schema checks.

See [`docs/concepts/artifact-contract.md`](../concepts/artifact-contract.md)
for the rule that these files are the only channel between stages, and
[`docs/concepts/pipeline.md`](../concepts/pipeline.md) for the stage order
that writes them.

## `catalogue`

- **Schema:** `src/rubrica/schema/catalogue-0.1.json`
- **Written by:** `survey` (code)
- **Read by:** `triage-slices` (code — the whole file, to partition it, and to
  project `request`, `policy`, `excluded` and `candidates[].bytes` onto the
  plan's `catalogue_facts`, which is why `rb-triage-objective` reads the plan
  and not this file); `intake` (the `--run` path, admitting whatever triage
  already ruled on)
- **Path:** `00-catalogue.json`

Every candidate a survey found in a corpus, each with a bounded digest rather
than its own bytes — `sha256`, `bytes`, `kind`, and a `digest` object, never a
copy of the source content. It also carries the survey `request` (target,
objective, corpus roots, limits, and `seed_files` when single files were named)
and the `policy` that governed digesting and
exclusion, so a later reader can see what the survey was told to look for
without re-deriving it. `excluded` records every path the survey chose not to
catalogue, with a `reason` (`gitignored`, `binary`, `duplicate`, and the like).
`unreadable` names either a file that could not be read or a folder below a
corpus root that could not be listed; for a folder the `path` is the folder's own,
because the files inside it cannot be named, and the entry stands for all of them.
One of those reasons, `symlink_outside_root`, marks a symlinked file whose target
lies outside the corpus root it was found in (or cannot be resolved at all): its
target is never opened, so a link to a credentials file elsewhere on the machine
is recorded as declined rather than read. A symlink to a file inside the root is
kept and judged like any other file, by its target's location as well as its own:
the version-control, vendored, lockfile, `--exclude` and `.gitignore` checks each
look at both the link's path and its target's path within the root, and the link
is dropped with that check's reason if either matches.

Fields worth knowing: `candidates[].origin` (`corpus`, `container_element`, or
`projection` — a candidate exploded out of a container file, or manufactured
by `adopt-projection`, still gets its own entry here); `candidates[].kind`
(the same seven-value enum `manifest.inputs[].kind` uses); `candidates[].
admissible` (a structural flag, not triage's disposition — a candidate can be
admissible and still be declined).

`candidates[].candidate_id` must be unique **ignoring case**, not just
exactly: an admitted candidate's id becomes its artifact id and a file name in
`00-inputs/`, so on a case-insensitive disk `orders-capture` and
`Orders-Capture` are one file. `check-refs` reports a case-only repeat against
this file, worded to say the ids differ only in case. Every writer (`survey`,
`adopt-projection`, and `intake` minting artifact ids) uses one rule: an id
already taken, compared ignoring case, gets the lowest `-2`, `-3`, … suffix
that is still free, so a suffixed id never lands on another candidate's id.
Where nothing collides, ids are unchanged.

A unique id is **not** by itself a unique file. The name in `00-inputs/` is the
id plus the source's suffix, and an id may contain a dot, so `capture-json-0`
stored from a `.json` file and a suffix-less `capture-json-0.json` are the same
`00-inputs/capture-json-0.json` (and `orders` from `orders.json` beside
`Orders.json` are one file on a case-insensitive disk). `intake` works out
every stored name before copying anything and, if two would be one file
ignoring case, copies nothing: `intake --run` reports it as a finding against
this file (exit 1), `intake --input` as a usage error (exit 2).
`adopt-projection` refuses a projection id whose stored name would land on an
existing candidate's, and `check-refs` reports a `manifest.inputs[].stored_as`
that repeats an earlier one, ignoring case.

## `triage`

- **Schema:** `src/rubrica/schema/triage-0.1.json`
- **Written by:** `triage-seal` (code), assembling the parts the rest of the
  `triage-*` family writes
- **Read by:** `intake` (the `--run` path)
- **Path:** `00-triage.json`

One disposition per catalogued candidate — `admit`, `decline` or `defer`, each with a
`reason` and an `authority` (`triage`, `human`, or `policy` for a ruling
`triage-seal` synthesised from the run's own phase declaration, so an override at gate
0 is distinguishable from triage's own ruling and both are distinguishable from a
mechanical consequence nobody ruled on one at a time) — plus `objective_review` (whether
the corpus actually supports the survey's declared `breadth`/`depth`
objective), `deficiencies` (named gaps in the corpus itself), and
`projections` (proposed manufactured artifacts closing a deficiency, each with
a `method`, an `acceptance` criterion, and a `boundary` statement of what it
does not cover). Gate 0 reads this record, never the corpus again — a
candidate declined here is gone as completely as if the corpus never
contained it, because nothing downstream of `intake` re-reads the corpus.

This file is purely derived: `triage-seal` assembles it from `00-objective.json`,
`00-slices.json`, every `00-dispositions/<slice>.json` part, `00-audit.json`,
and `00-adoptions.json`, and re-running it re-derives the identical record
from the same parts. `adopt-projection` no longer writes here at all — it
appends to `00-adoptions.json` instead, because editing this record directly
would be erased the next time `triage-seal` runs.

Fields worth knowing: `dispositions[].reason_code` (`off_objective`,
`near_duplicate`, `needs_projection`, and five more — a fixed vocabulary, not
free text); `projections[].closes` (the `deficiency_id`s a projection is
supposed to resolve — `adopt-projection` checks structural acceptance against
this, never the prose criterion, which stays a human's call).

### The `phase` block, on four artifacts

`triage-0.1.json`'s `$defs/phase` defines one optional block that four artifacts
carry, each `$ref`ing that definition rather than restating it: `slices` (declared
there by `triage-slices --phase N --defer-kind KIND`), `triage` (carried by
`triage-seal`), `manifest` (carried by `intake`) and `world-model` (carried by
`reconcile-seal`). Every carry is verbatim — the declaration was ratified at gate 0,
and a re-derivation downstream would be a second answer to a settled question.

`number` and `deferred_kinds` appear on all four. `deferred_count` appears only on
`manifest` and `world-model`: the first two enumerate the deferred set in full — as
each slice's `deferred_candidate_ids` and as the `defer` dispositions themselves — so a
count beside it would be a second spelling of a length. `intake` adds the number
because it is the stage that knows it exactly, having just read the dispositions, and
because `reconcile-seal` reads the manifest and never `00-triage.json`.
`refs.check_admitted_inputs` recomputes it against the record's own defers, so it is
arithmetic a reader can check rather than testimony.

Absent on every artifact of a run that declared no phase, which is what makes such a
run's files indistinguishable from ones written before the field existed.

## `adoptions`

- **Schema:** `src/rubrica/schema/adoptions-0.1.json`
- **Written by:** a human, through `rubrica adopt-projection` — no stage writes it,
  and no skill declares it in `reads` or `writes`
- **Read by:** `triage-seal`, which folds it into `00-triage.json`; `check-refs`,
  which counts each adoption as the one ruling on its
  candidate; and `adopt-projection` itself, which looks here before it appends so
  one projection is not adopted twice. `intake --run` does not read this file. It
  reads the sealed `00-triage.json`, which already carries the adoptions.
- **Path:** `00-adoptions.json`, at the run root beside `00-triage.json`

The record of what a human admitted at gate 0 by hand: a manufactured artifact
(a "projection" the audit proposed to close a gap in the corpus) that the human
chose to bring into the run. Each adoption is one entry in `adoptions[]`.

It is a separate file, and not an edit to `00-triage.json`, because
`00-triage.json` is derived. Re-running `triage-seal` rebuilds it from its parts,
and a hand edit there would be erased. This file is a part, so it survives every
re-seal. It is only ever appended to, through the command. Nothing edits an entry
afterwards.

**An absent file is not a defect.** No human has necessarily adopted anything, so
`triage-seal` and `check-refs` read a missing file as an empty list. This is the
one triage part with that rule. A file that is present but broken is still
reported, like any other part.

Fields, all required on each entry:

- `candidate_id`: the catalogue candidate minted for the projection's file. It
  is the same id `disposition.candidate_id` names, repeated here so a reader can
  find the row without opening the disposition.
- `disposition`: the `admit` ruling, with `authority: human`. It has the same
  shape as a disposition in a slice's part. It differs only in living in this
  file.
- `projection_id`: which projection in `00-audit.json` this adoption satisfies.
  `triage-seal` sets that projection's `satisfied_by` to `candidate_id`.
- `closed_deficiency_ids`: the deficiencies this adoption closes. There is at
  least one. `triage-seal` sets `closed_by` on each to `projection_id`.

## `slices`

- **Schema:** `src/rubrica/schema/slices-0.1.json`
- **Written by:** `triage-slices` (code)
- **Read by:** `rb-triage-objective` (this file alone — `slices[]`'s labels,
  groups and counts, plus the `catalogue_facts` block; never a shard's
  candidate digests, and never `00-catalogue.json`); `rb-triage-rule`
  (one dispatch per slice, each reading only its own `00-slices/<id>.json`
  shard whole — never a sibling's)
- **Path:** `00-slices.json`, one shard per slice at `00-slices/<id>.json`

The catalogue's admissible candidates packed into byte-bounded slices, so a
single dispatch can hold one slice whole: the fix for a real 595KB/351
candidate catalogue that killed three dispatches before this module existed,
one in context compaction and one by exhausting its whole dollar budget.
`00-slices.json` is the plan — one entry per slice, its `groups`,
`candidate_ids`, and `provenance` — and is schema-validated. Under a declared `phase`
each entry may also carry `deferred_candidate_ids`, the subset of its own
`candidate_ids` the phase defers: those stay in the partition and are subtracted from
the shard, so the entry's `bytes` is the shard's undeferred sum and a slice whose whole
set is deferred has no shard at all. The shard at
`00-slices/<id>.json` is not: instead it carries the run's `request` and
`policy` verbatim alongside that slice's own full candidate records, so a
member's entire input is one `Read` under the harness's 256KB refusal, with
no chunk-reading seek for a head field the way `run_id` sitting 608KB into a
sorted-keys catalogue once forced. A slice is a reading unit, never a decision
unit — every candidate it holds still reaches a member and is still
overrulable by a human at gate 0.

Fields worth knowing: `slices[].bytes` (the slice's total digest bytes,
recomputed from the shard by a later reference check so a slice cannot
silently drift from its own header); `slices[].provenance[].other_slices`
(empty exactly when the group it names was not split across slices); and
`catalogue_facts`, which is everything `rb-triage-objective` may know
about `00-catalogue.json` without opening it — `request` and `policy`
verbatim, `excluded` as a tally plus the paths for the exclusion reasons an
operator could dispute, and `candidate_bytes` giving each candidate's own source
size. Sorted keys put it and `run_id` ahead of `slices[]`, so the head a
reader needs is in the first bytes rather than 470KB in, which is what a
chunk-reading dispatch used to pay for. `refs.check_slices` recomputes the two
derived fields from the catalogue through the same functions that wrote them.

## `objective`

- **Schema:** `src/rubrica/schema/objective-0.1.json`
- **Written by:** `triage-objective`, run as `rb-triage-objective`
- **Read by:** `triage-seal` (code), which copies `objective_review` into
  `00-triage.json`'s own field of the same name verbatim
- **Path:** `00-objective.json`

The first staged-triage prompt pass's whole output, written before any
per-slice dispositions member has read a candidate digest: `objective_review`
(the surfaces the corpus map shows, whether the declared `breadth`/`depth`
objective is `supported`, and an optional `recommended_objective` the pass may
not act on itself) and `predicted_surface_count`, a prediction against what
the digest-reading members will later observe. It is built from
`00-slices.json` alone — never a candidate `digest`, and never
`00-catalogue.json` — so this pass's dispatch is sized to the corpus map, not
to the corpus.

Fields worth knowing: `objective_review.surfaces[].weight.bytes` (the sum of
each evidence candidate's entry in the plan's `catalogue_facts.candidate_bytes`
— the source file's size — never `slices[].bytes` or any other serialized
row's size, which saturates once the digest skeleton hits its 128-node cap);
`predicted_surface_count` (a prediction, not a report — a later member
observing a different surface count is a fact about this map's adequacy, not
proof either reading erred).

## `dispositions-part`

- **Schema:** `src/rubrica/schema/dispositions-part-0.1.json`
- **Written by:** `triage-rule`, run as `rb-triage-rule` — fan-out, one file
  per slice
- **Read by:** `triage-seal` (code, assembles every part into
  `00-triage.json`); `rb-triage-audit`, dispatched once every part has
  landed, reading each part's `deficiency_notes` and `needs_projection`
  declines' `reason` prose to consolidate into `00-audit.json`
- **Path:** `00-dispositions/<slice_id>.json`, one file per slice

The staged-triage family's ruling: one dispatch per slice, admitting or
declining every candidate the slice's own `00-slices/<slice_id>.json` shard
holds — never a sibling's. `dispositions` carries one entry per candidate in
that slice, exactly once, including inadmissible container candidates,
each with `authority: "triage"`; an `admit` carries a `reason` and a
`priority` ranked within the slice only, never a global rank the member
cannot see. A slice that would decline every candidate in it still writes
its part — only `triage-seal`, once every slice has reported, is positioned
to say the corpus, objective, or scope itself is wrong. `observed_surfaces`
names surfaces the member noticed that `00-objective.json`'s prediction did
not already name; `deficiency_notes` are the raw material `rb-triage-audit`
later mints real `deficiency_id`s from — this pass writes neither a
`deficiency_id` nor a projection object itself.

Fields worth knowing: `dispositions[].reason_code` (optional on a decline,
one of eight values — `off_objective`, `out_of_scope`, `near_duplicate`,
`superseded`, `implementation_detail`, `no_evidence_value`,
`digest_insufficient`, `needs_projection`); a `digest_insufficient` decline's
`candidate_id` must also appear in this same part's own `deficiency_notes`,
or `check-refs` rejects the record — the pairing is checked against the
part that wrote it, not the consolidated audit.

## `audit`

- **Schema:** `src/rubrica/schema/audit-0.1.json`
- **Written by:** `triage-audit`, run as `rb-triage-audit` — dispatched once
  every `triage-rule` member has landed
- **Read by:** `triage-seal` (code), which folds both blocks into
  `00-triage.json`'s own `deficiencies`/`projections`
- **Path:** `00-audit.json`

The last of the staged-triage family's prompt passes: the one reading that
reaches every part at once, rather than one slice of the admitted set at a
time. `deficiencies[]` and `projections[]` are both required even when
empty — an empty `deficiencies` is itself a claim that the admitted set
covers everything the objective needs, not the absence of one. Both blocks'
`$defs` are `$ref`s into `triage-0.1.json` rather than restated here, the
same reason `slices-0.1.json` and `dispositions-part-0.1.json` `$ref` that
file's other `$defs`: a duplicated definition that fell behind would let this
part accept a shape the seal then rejects.

Two obligations feed `deficiencies[]` and `projections[]` respectively, and
`check-refs` rejects the record if either is missing: every
`digest_insufficient` decline in any `00-dispositions/<slice_id>.json` part
must be referenced by exactly one `deficiencies[]` entry, and every
`needs_projection` decline by exactly one `projections[]` entry's `sources[]`.
Turning a member's raw `deficiency_notes` into a minted `deficiency_id`, and a
member's `reason` on a `needs_projection` decline into a full seven-field
projection brief, is this pass's job and nobody else's — no single
`triage-rule` member could deduplicate across slices, because none of them
ever sees a sibling's part.

Fields worth knowing: `projections[].method.confidence` (`high`, `medium`, or
`unknown` — `unknown` is an honest value here, since this pass is one further
remove from the candidate than the member who declined it in the first
place); `projections[].acceptance` (`classifies_as`, `pointers_required`,
`must_contain`, `must_not_contain` are checked mechanically by `rubrica
adopt-projection`, but are necessary and never sufficient — `prose` is where
*correct* actually gets defined).

## `manifest`

- **Schema:** `src/rubrica/schema/manifest-0.1.json`
- **Written by:** `intake` (code); amended by `rb-orchestrate`'s
  `record-stage` and `set-limit` calls, and by `reconcile-seal` (code), which
  records one `partials` entry per partial it assembled from
- **Read by:** `rb-extract`, every `rb-reconcile-*` pass, `reconcile-seal`
  (code), `rb-propose`, `rb-score`, `rb-orchestrate`
- **Path:** `manifest.json`

The run's identity: `run_id`, `target` (name and interface), the registered
`inputs` (each with its `artifact_id`, `source_path`, `stored_as` name,
`sha256`, `kind`, and `bytes`), the current `limits` (`max_rounds`,
`max_scenarios`, and the optional `max_scenario_part_bytes` — absent means
`rounds.DEFAULT_SCENARIO_PART_BYTES`), the optional `phase` block
([above](#the-phase-block-on-four-artifacts)) with the `deferred_count` `intake` adds,
the optional `pack` field ([below](#the-manifests-pack-field)),
and `stages` — one entry per stage that
has actually run,
recording the `model`, `effort`, and `skill_sha256` `record-stage` computed
from the skill file used. `stages` gains one entry per prompt stage
between `extract` and `emit`, plus `triage-objective`, `triage-rule` and
`triage-audit` — which are recorded **after** gate 0 rather than when they ran,
because a run minted by `survey` has no manifest to merge into until
`intake --run` writes one
([`docs/guides/invoking-rubrica.md`](../guides/invoking-rubrica.md)
§8 has the command). `intake`, `smoke`, `survey`, `triage-slices`,
`triage-seal`, `synthesise-interfaces`, `reconcile-seal`, `propose-batches`,
`propose-seal` and `score-seal` — `skills.CODE_ONLY_STAGES`, in full — are code:
they have no skill file for
`record-stage` to hash, so they never appear there, and their absence is not a
finding. The schema's `propertyNames` enum permits exactly `paths.STAGES` —
`tests/unit/test_manifest_stages.py` holds the two equal, in order — so it
constrains the vocabulary, not which of them a real run records.

`partials` is the record of what `01-world-model.json` was assembled from: one
entry per partial the seal actually read — the five singleton parts, every
contradiction part, and `01-services.json` when a services pass ran — each with a
run-relative `path`, `sha256` and `bytes`. `refs.check_partials` re-hashes each
against it, which is `check_inputs` one layer in: that one closes the
reproducibility hole for the run's corpus inputs, this one for the intermediate
artifacts a human is invited to hand-edit at gate 1. `01-subjects.json` is
absent because the seal does not read it.

Three things about it are deliberate. It lives here rather than in the sealed
world model, because `01-world-model.json` keeps its path, schema and byte shape
so nothing below the seal can tell it was assembled pass by pass — and the
manifest is already where this project records digests. It is **optional**, so a
run sealed before the block existed reports nothing rather than a finding
invented for its absence. And every field is content-derived, so two runs sealed
from identical partials record an identical array and the seal's byte-identity
property is untouched.

Re-running `rubrica reconcile-seal` after a legitimate correction updates the
record and clears the finding, which is the point: the finding says *the seal is
stale*, not *somebody tampered*.

Fields worth knowing: `inputs[].provenance` (present only for an input that
came from inside a container file or from a projection — `container_sha256`
+ `json_pointer`, or `projection_id` + `source_candidate_ids`); a recorded
`skill_sha256` that no longer matches the file on disk on re-inspection means
the skill was edited after that stage ran — the hook working, not a defect.

### The manifest's `pack` field

`pack` is there only when `intake` was given a target pack (`--pack DIR`, on
either intake path). It is `{"files": {<file name>: <sha256>}}`: one entry per
file intake copied into `00-pack/`, hashed from the copy. The names are the
pack's files ([below](#the-target-pack)), and it always has every required
one. A file from the pack's `context/` folder is named by its path in the
pack, such as `context/notes/area-guide.txt`; the schema takes a name that
matches `\Acontext/[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*\Z`. It sits at the
manifest's top level and not under `target`, because `reconcile-seal` copies
`target` into the world model's closed `target` object. A run with neither the
field nor `00-pack/` has no pack, and that is not a finding.

[`rubrica repack`](cli.md#rubrica-repack) replaces a run's pack after intake.
It rewrites `00-pack/` and this field together. The field then has the form
intake writes: one entry per file of the new pack, with the sha256 of its copy.
The change is recorded in `decisions.md`, in one line `- <UTC stamp> repack:
<names> changed -- <reason>`. Only a run that has a pack can be repacked. A
calibration verdict records the sha256 of each pack file that is not under
`context/`, so after a repack that changed one of those, `check-refs` names
each verdict as out of date until `calibrate` runs again.

`refs.check_pack` holds the copy to the field, as `check_inputs` holds
`00-inputs/` to `inputs`. A file edited since intake, a recorded file that is
missing, an entry in `00-pack/` that the field does not record, a `00-pack/` in a
run whose manifest has no `pack` field, and a copy's `target.json` that fails a
check `intake` makes are each a finding that names the file. So is a field
that records no `target.json` in a run whose `00-pack/` has none. A file under
`context/` is held to the field as any other pack file is. A link under
`context/` in the copy is an entry, named by its own path. At a name the field
does not record, it is an entry that the field does not record. At a name the
field records, it is read through, and the file it names is held to the
recorded sha256. A malformed field is a finding against the manifest, worded as
malformed, and nothing in `00-pack/` is blamed for it: a `pack` that is not an
object (at `/pack`), a `files` that is absent (at `/pack`) or is not an object
(at `/pack/files`), a `files` value that is not a sha256 (at
`/pack/files/<name>`), and a name under `context/` that breaks the name rule
(at `/pack/files/<name>`). The schema's pattern lets a `.`, `..` or
`__pycache__` segment through, and a reserved case name as the first segment
after `context/`, so that last check is the one that refuses them.

A run's pack is in one of three states (`refs.pack_state`): no pack (no `pack`
field and no `00-pack/`), recorded and usable, or not usable. It is usable when
the field is well formed, `00-pack/` holds each file it records with the sha256
it records and no other entry but a `__pycache__` and a `.DS_Store` (at its top
or under `context/`), and the copy's `target.json` parses and passes the checks
`intake` makes. Each finding the paragraph above lists makes it not usable, and
so does a `target.json` that does not parse (`check-refs`' parse finding on that
file). Those findings include a `00-pack/` in a run whose manifest has no `pack`
field: nothing records which pack it is. Then `check-refs` compares nothing in
the run with the pack's types: not the denominator, not the artifact bindings,
not the coverage matrix's artifact cells, and not an artifact instance's seed,
task or references. The finding on the manifest or on `00-pack/` is the one
line, so a repair goes to the pack and not to the world model or the coverage
file.

The seals, the loop and the reports read the same state, and none of them
counts an artifact cell in silence while the pack is not usable. When a
capability is artifact-bound, `reconcile-seal`, `propose-batches` and
`score-seal` refuse with exit 2 and write nothing, naming `00-pack/` and
pointing to `check-refs` for the cause. Gate 1, gate 2 and `run-summary` count
no artifact-bound capability, and print one line that says the pack is not
usable, in place of calling those capabilities off-pack. A tool-only run is not
affected.

A file in `00-pack/` that cannot be read, or that is not a regular file (a
FIFO, a directory or a device), is exit 2, naming the file: `target.json`, or a
file the field records. That is exit 2 as for any file of the run that cannot
be read, since no re-dispatch makes it readable. `check_pack` and
`refs.run_pack_target` read these files with `pack.read_pack_file`, as
`calibrate` reads a pack, so a FIFO that no process writes to cannot hang
`check-refs`, and `run_pack_target` gives `None` for such a `target.json`
without waiting on it.

## `claims`

- **Schema:** `src/rubrica/schema/claims-0.1.json`
- **Written by:** `extract`, run as `rb-extract` (fan-out, one file per input)
- **Read by:** every `rb-reconcile-*` pass — all of them read all of
  `01-claims/`, because the family is split on output, not on claims;
  `check-refs`
- **Path:** `01-claims/<artifact_id>.json`

One atomic, evidence-backed statement per claim, extracted from exactly one
input artifact — `rb-extract` is dispatched once per registered input and
never sees a sibling's file, so every claims document names only the
`artifact_id` it was extracted from. Nothing later fabricates a claim without
tracing back to one.

Fields worth knowing: `claims[].kind` (`capability`, `entity`, `invariant`,
`actor`, `goal`, `outcome_class`, or `tool`); `claims[].derivation` (`stated`,
`inferred`, or `reverse_engineered` — a claim's honesty grade, carried forward
into the world model); `claims[].evidence[].locator` (required on every claim,
so a claim with no way to find where it came from cannot exist); and
`claims[].payload` (optional, and free-form by design — on a `tool` claim it
carries that tool's input schema verbatim, with `evidence[0].locator` the JSON
pointer it was copied from. "Verbatim" is checked rather than trusted: for every
payload a service names as its `schema_claim`, `check-refs` re-reads the registered
input at that pointer and compares the decoded values, which is the one thing that
makes a prompt's transcription of a schema falsifiable. Decoded, not bytes — a
reformatted schema is not a fidelity defect. A locator that is a heading anchor
rather than a pointer, or an input that is not JSON, is not comparable and is not
reported).

## The reconcile partials

The entries below are one logical step — building the world model —
engineered as bounded passes, each writing its own slice into the `01-` band
and none of them reading `01-world-model.json`. `reconcile-seal` assembles them
into that file, which is unchanged: nothing downstream of the seal knows the
partials exist. It reads every one of them but one. `01-subjects.json` is the
exception — the world model has no subjects field, so the cover is an input to the
contradiction fan-out, to `reconcile-gaps`, and to `check-refs`, not to the seal.
`01-services.json` it reads on a different footing from the rest: the seal folds
it into the world model's `services` field **when the file exists**, and omits
that key entirely when it does not, so it is the one input whose absence is not a
finding. Each pass is a stage in `paths.STAGES`, so
`rubrica validate --stage reconcile-<pass>` gates exactly one of these kinds.

One entry below is **not** a partial and not a pass: `interface`. It is derived
from `01-services.json` by `synthesise-interfaces`, which merges no claims into
anything, and it is gated as `rubrica validate --stage synthesise-interfaces`. It
is documented here because it is written in the same band and read at the same
gate, not because it shares the shape of the entries around it.

Every one of these schemas resolves its element definitions against
`world-model-0.1.json#/$defs/...` through `validate._schema_registry`, rather
than restating them — a duplicated `$defs/entity` that fell behind would make a
partial accept an element the sealed world model then rejects.
`capabilities-part` is the single exception and says so in its own entry.

The passes that own a claim kind — `capabilities-part`, `outcomes-part`,
`entities-part`, `goals-part`, `services-part` — each carry an **`inputs_seen`
accounting** on top of their elements: one row per input `manifest.json`
registers, each `{artifact_id, own_kind_total, cited, dropped}` plus a `note`
whenever `dropped` is not zero. The row shape lives once, in
`src/rubrica/schema/inputs-seen-0.1.json`, which each of them `$ref`s and which
is **not an artifact kind** — no stage writes a document of that shape, so it is
the one schema in the package with no entry in `validate.ARTIFACT_SCHEMAS` and
nothing `rubrica validate --stage X` ever looks for on its own.

`own_kind_total` is how many claims of *that pass's* kinds the named input's
claims file holds. `check-refs` **recomputes** it from `01-claims/` and
recomputes `cited` from the `claims` arrays in the partial itself, so neither is
taken on the pass's word: a wrong number is a finding. That is recomputability,
not proof of a read — a row is legitimately all-zero wherever the input holds no
claim of the pass's kinds, and `docs/design/limitations.md` records the other two
routes to a right number without a read, together with what the accounting does
deliver instead. The accounting is **total over `manifest.inputs`** — a registered input with no row is a finding, because a
pass that never opened a claims file is otherwise indistinguishable from one that
opened it and cited nothing. [The read-coverage
variance](../design/findings.md#the-read-coverage-variance) is what that
measures: read coverage of `01-claims/` varied from three files of twenty-three
to all twenty-three across byte-identical dispatches, and both check layers
accepted the skimmed run, because a skimmed read still produces a well-formed
partial.

The drops themselves are **nobody's finding**. Every row with a non-zero
`dropped` carries the `note` layer 1 requires of it, which is what makes the drop
a decision on the record rather than an oversight — and `check-refs` deliberately
does not report even the sharpest case, a positive `own_kind_total` cited zero
times. Ruling on that is the human's job at gate 1, where `gate-brief --gate 1`
prints each pass's own-kind rate and every row that dropped something beside its
note. Making it an exit code would put a coverage judgment behind a repair round
that cannot repair anything.

One shape of drop a reader at that gate should expect is a **cross-pass** one: a
claim of one pass's kind that a different pass legitimately modelled, which
`rb-reconcile-outcomes` produces by design — its method harvests outcome-class
information from claims of every `kind`, so an `invariant` claim folded into an
outcome class is `dropped` in `entities-part`'s row while the world model rests
on it. The note is the only thing that distinguishes that from a claim nobody
used.

The other three partials carry no accounting, for two different reasons.
`subjects` and `contradictions-part` need none: `check-refs` already holds the
subject cover to totality over every claim in the run, so the cover is the
accounting. `gaps-part` cannot be given one — its pass owns none of the seven
claim kinds, and a gap asserts what no input *contains*, so no output shape can
force its read coverage. See
[`docs/design/limitations.md`](../design/limitations.md).

## `subjects`

- **Schema:** `src/rubrica/schema/subjects-0.1.json`
- **Written by:** `reconcile-subjects`, run as `rb-reconcile-subjects`
- **Read by:** `rb-reconcile-contradict` (which is fanned out over it),
  `rb-reconcile-gaps`; `check-refs`
- **Path:** `01-subjects.json`

A cover of every claim in `01-claims/`, grouping them into subjects so the
contradiction sweep can be fanned out without any member losing sight of a
claim it needs to compare against. A **cover, not a partition**: a claim may
appear under several subjects, and the pass is instructed to over-assign when
the subject is unclear, because a claim in no subject is never compared against
anything. That is what a heuristic pair filter could not give — `check-refs`
holds the cover to totality, so every claim id in the run appears here.

Fields worth knowing: `subjects[].claims` (a `claim_refs` array, so it can
never be empty); `subjects[].note` (optional, for why a claim was assigned
where a reader would not expect it); and `subjects[].id`, which must be unique
across the array — each becomes the name of `01-contradictions/<subject_id>.json`.
`check-refs` compares the ids ignoring case, because on a case-insensitive
filesystem such as macOS's `s-auth` and `S-AUTH` are one file, so a case-only
repeat is the same finding against this file, worded to say the ids differ only
in case.

## `contradictions-part`

- **Schema:** `src/rubrica/schema/contradictions-part-0.1.json`
- **Written by:** `reconcile-contradict`, run as `rb-reconcile-contradict`
  (fan-out, one file per subject)
- **Read by:** `rb-reconcile-capabilities`, `rb-reconcile-outcomes`,
  `rb-reconcile-entities`, `rb-reconcile-goals`, `rb-reconcile-gaps`,
  `rb-reconcile-services`, `reconcile-seal` (code); `check-refs`
- **Path:** `01-contradictions/<subject_id>.json`

What one fan-out member found within its own subject, reading every claim in
that subject **across all input files** — which is what preserves
cross-artifact contradiction detection through the fan-out. Each part names the
`subject_id` it was dispatched with, and a member never sees a sibling's file.

An **empty `contradictions` array is a real record**, not a missing one: it
says this member swept this subject and found no disagreement. That is why the
array carries no `minItems`, and why the layer-2 check requires a file per
subject rather than a non-empty one. The contradictions recorded here are a
constraint on every later pass — a disagreement recorded `unresolved` may not
be quietly settled by how a later pass chooses to model the thing.

Fields worth knowing: `contradictions[]` is
`world-model-0.1.json#/$defs/contradiction` itself, so `resolution` is the same
four-value enum (`unresolved`, `preferred_a`, `preferred_b`, `both_possible`)
the sealed world model carries.

## `capabilities-part`

- **Schema:** `src/rubrica/schema/capabilities-part-0.1.json`
- **Written by:** `reconcile-capabilities`, run as `rb-reconcile-capabilities`
- **Read by:** `rb-reconcile-outcomes`, `rb-reconcile-entities`,
  `rb-reconcile-goals`, `rb-reconcile-gaps`, `reconcile-seal` (code)
- **Path:** `01-capabilities.json`

Each capability's identity, `operation`, `params` and `binding` — and **no
`outcome_classes`**, which are the next pass's output. Writing the capability
list to a file is the point of splitting the two: `rb-reconcile-outcomes` then
quantifies over a list it can read, rather than over a memory of having just
written one.

The one place in this family where a definition is restated rather than
`$ref`'d. `$defs/capability_core` is `world-model-0.1.json#/$defs/capability`
minus `outcome_classes`, and JSON Schema cannot express that subtraction while
`additionalProperties: false` holds — a `$ref` plus an override does not
compose under it. Four of `capability_core`'s properties (`id`, `binding`,
`params`, `claims`) still `$ref` the world model and cannot drift; `operation`
and `confidence` are genuinely copied.
`tests/unit/test_schema_part_sharing.py` is the compensating control, and it
compares the two definitions **element for element** — every property shape
with refs normalised, plus the `required` list — not just their names, because a
fourth value added to the world model's `confidence` enum would pass a name
check while making `capabilities-part` reject a document `reconcile-seal`
accepts. Measured red in both directions, so the duplication cannot drift
silently.

Fields worth knowing: `capabilities[].binding` (optional in the schema and
required by `emit`, which reports a finding for an accepted scenario whose
capability has none — so a capability without one is a defect deferred, not
avoided; it has one of the three kinds the [`world-model`](#world-model) entry
describes, and this file's gate holds each kind to its own keys, because
`binding` is the world model's `$defs/binding`); `inputs_seen[].own_kind_total`
(how many `capability`-kind claims the named input holds — the one kind this
pass is accountable for).

## `outcomes-part`

- **Schema:** `src/rubrica/schema/outcomes-part-0.1.json`
- **Written by:** `reconcile-outcomes`, run as `rb-reconcile-outcomes`
- **Read by:** `rb-reconcile-gaps`, `reconcile-seal` (code); `check-refs`
- **Path:** `01-outcomes.json`

A **join table, not a collection**: `outcome_classes` is nested inside the
capability object in the world model, so this pass cannot write a sibling
array. Each entry names a `capability_id` from `01-capabilities.json` and the
outcome classes for it, and `reconcile-seal` folds each entry into its
capability.

Fields worth knowing: `outcomes[].outcome_classes[].kind` (the same enum the
world model uses — `success`, `empty`, `not_found`, `error`, `underspecified`
and `exempt`; `underspecified` is the one that records "nothing addresses
this", which is not the same as silence, and dropping it costs the coverage
denominator a column for every capability the target can be driven on;
`exempt` is for an artifact-bound capability only, as the
[`world-model`](#world-model) entry says);
`outcomes[].outcome_classes[].claims` (required and non-empty, as on every other
element — and for an `underspecified` class it is the claims that establish the
*operation* the class belongs to, since evidence for an outcome nothing states
does not exist);
`inputs_seen[].own_kind_total` (how many `outcome_class`-kind claims the named
input holds — this pass's own kind).

## `entities-part`

- **Schema:** `src/rubrica/schema/entities-part-0.1.json`
- **Written by:** `reconcile-entities`, run as `rb-reconcile-entities`
- **Read by:** `rb-reconcile-goals`, `rb-reconcile-gaps`, `reconcile-seal`
  (code)
- **Path:** `01-entities.json`

The entities, with their fields, relations and invariants, quantified over the
capabilities already declared in `01-capabilities.json`: if a claim spells out
the shape a capability returns, that shape becomes an entity here. Elements are
`world-model-0.1.json#/$defs/entity`, so the sealed world model accepts exactly
what this file carries.

Fields worth knowing: `entities[].invariants[].machine` versus `.prose` — the
same distinction the `world-model` entry describes, and the same consequence:
`prose` leaves the reachability gate nothing to evaluate, while a `machine`
invariant promoted from an inference fails every seed that is actually correct;
`entities[].invariants[].claims` (required and non-empty, so an invariant's
provenance sits on the invariant rather than on its parent entity);
`inputs_seen[].own_kind_total` (how many claims of this pass's two kinds —
`entity` and `invariant` — the named input holds).

## `goals-part`

- **Schema:** `src/rubrica/schema/goals-part-0.1.json`
- **Written by:** `reconcile-goals`, run as `rb-reconcile-goals`
- **Read by:** `rb-reconcile-gaps`, `reconcile-seal` (code)
- **Path:** `01-goals.json`

Actors and the goals they hold. Its own pass rather than folded into entities
because goals are half the frozen denominator: `reconcile-seal` counts them,
`rb-propose` designs against exactly this list, and a later stage may only
*request* an amendment — which costs an explicit orchestrator decision and a
`denominator_version` bump. Actors travel with goals in the same file because
every goal needs a real `actor_id` to resolve.

Fields worth knowing: `goals[].expected_hop_depths` (as in the world model, the
multi-hop depths a goal is expected to be tested at); `goals[].hop_unit`
(optional, as in the world model: what those depths count, `tool_calls` or
`rules`; the goal's row in the [`coverage`](#coverage) goal matrix counts only
the scenarios of this unit, so a goal that artifact-bound capabilities serve
needs `rules`);
`inputs_seen[].own_kind_total` (how many claims of this pass's two kinds —
`actor` and `goal` — the named input holds); both element arrays lack `minItems`,
because a corpus that establishes no actor is a fact for `rb-reconcile-gaps` to
record rather than one for the schema to forbid.

## `gaps-part`

- **Schema:** `src/rubrica/schema/gaps-part-0.1.json`
- **Written by:** `reconcile-gaps`, run as `rb-reconcile-gaps`
- **Read by:** `reconcile-seal` (code)
- **Path:** `01-gaps.json`

Last of the prompt passes on purpose. It reads every prior partial as well as
every claim, because the refusal conditions of every pass before it resolve to
"record a gap instead" — so the pass that writes gaps is the one positioned to
audit what its predecessors declared: a capability with no supporting claim, an
invariant promoted to `machine` on an inference, an outcome class nothing
states.

An empty `gaps` array is legal and is a strong claim: a world model with no
gaps, built from claims that leave things unstated, has erased the silence
rather than recorded it.

Fields worth knowing: `gaps[].blocks` (the later stages a gap makes
unsafe — a gap blocking `propose` is what makes the orchestrator halt, so it is
named honestly rather than narrowly, and never left empty to avoid a halt);
`gaps[].claims` (required and non-empty, and **not** evidence for the unknown,
which by definition nothing states — the claims that make the absence *matter*,
so a gap's provenance is resolvable rather than sitting in prose).

## `services-part`

- **Schema:** `src/rubrica/schema/services-part-0.1.json`
- **Written by:** `reconcile-services`, run as `rb-reconcile-services`
- **Read by:** `check-refs`; the interface synthesis below it; `reconcile-seal`,
  which folds it into the world model's optional `services` field; and
  `gate-brief`, which renders one block per service at gate 1 — from this file
  rather than from the assembled model, because a reader whose next action is to
  correct a grouping edits the part
- **Path:** `01-services.json`

The tools the target declares, grouped into the services one simulator each
would stand in for. Its own pass because the grouping is a judgment with
evidence rather than a string match, and because it decides how many simulators
exist: tools split across two services get disjoint databases, so an entity
created through one is invisible to the other. Splitting when unsure is the
instructed direction — two services that should be one are two simulators a
human can merge at gate 1, while one service that should be two is a database
the tools silently disagree about, and nothing downstream detects it.

**The one optional input to `reconcile-seal`,** which is what distinguishes it
from every partial above. The seal folds its `services` array into the world model
verbatim when this file exists — the grouping is a judgment a human ratifies at
gate 1, and a seal that rebuilt the records would be ratifying the seal's — and
omits the `services` key entirely when it does not, rather than writing `[]`: an
empty array asserts that a pass looked and found no tools, which is a different
claim about the target from "no pass ran". Its absence is therefore not a finding,
unlike every other partial's. Being optional does not make it unchecked: a `null`
or list-shaped document here is a finding naming this file.

Fields worth knowing: `services[].grouping_evidence` (what makes two tools one
backend — a shared base URL, client construction, credential or MCP server entry
— with `sole_service_in_run` the honest value for a group of one, so a run with a
single tool has no reason to invent shared evidence); `services[].signals` (one
per piece of evidence about whether the service reaches outside the process, each
with a `locator`, and **never a containment verdict** — there is no `contained`
field anywhere, because a tool that looks self-contained but holds a hidden call
produces a suite that passes in the lab and fails in production, so uncertainty
must not read as contained; `no_outward_evidence_found` is absence of evidence
and its locator names what was read, not where something was seen);
`services[].tools[].schema_claim` (the one claim whose `payload` becomes the
operation's request body, named by the pass because synthesis is deterministic
and a code rule for picking a winner would bury the judgment, with
`schema_disagreement` recording what the losing claim said);
`inputs_seen[].own_kind_total` (how many `tool`-kind claims the named input holds
— the one kind this pass is accountable for); and `services[].id`, which must be
unique across the array although the schema cannot say so — the document path is
derived from it, so two services sharing an id collapse onto one file and the
groupings after the first are lost. Uniqueness is compared ignoring case: on a
case-insensitive filesystem such as macOS's, `svc-tickets` and `SVC-TICKETS` are
one file too, so a case-only repeat is the same finding, worded to say the ids
differ only in case. The schema still allows capitals; only the repeat is refused. Tool names must be unique across the whole
part too, within one service and across services, because each becomes an
`operationId` the agent calls and only one simulator can answer it. Both
`synthesise-interfaces` and `check-refs` report either repeat against this part,
counting every service and tool even one refused for another reason, so the two
commands name the same duplicates. For a repeated service id `check-refs` reports
it here and nowhere else: it holds the shared document to neither grouping.
Synthesis writes nothing for a part with a repeated id, so a document beside
one can only be left from an earlier synthesis, of the grouping before a hand
edit at gate 1 introduced the repeat. That document is byte-for-byte what
synthesis wrote from that earlier, unduplicated grouping, and a finding against
it would send a repair at a file with no defect in it. One line, in the file the repair
belongs in.

## `interface`

- **Schema:** `src/rubrica/schema/interface-0.1.json`
- **Written by:** `synthesise-interfaces` (code), via `rubrica
  synthesise-interfaces`, from `01-services.json` and the claim payload each
  tool's `schema_claim` names
- **Read by:** `check-refs`, which holds each document to the service it was
  derived from: one document per service and nothing else in the directory, and
  each document's `operationId` set equal to its service's tool names — with one
  exception, a document two services with the same id collapsed onto, which is held
  to neither grouping because the finding belongs to `01-services.json`. Also
  `gate-brief`, whose gate-1 services block names each document's path, or states
  that none was written: it asks `is_file` per service rather than trusting the
  directory, since synthesis creates `01-interfaces/` even for an empty service
  list
- **Path:** `01-interfaces/<service_id>.json`, one per service — derivable from
  the service id, so there is no path field anywhere to drift out of agreement
  with the directory

One service's OpenAPI document, synthesised backwards from the tool contract the
agent under test already has: `operationId` is the tool's own name and the request
body is that tool's input schema, copied from the claim payload rather than derived
from it. Method `post` and path `/<tool name>` are fixed carriers, because only
`operationId` is contractually significant — it is what a simulator turns back into
a tool name — so the other two are chosen to be stable rather than pretty.

Not folded into the world model, and that is a ruling rather than a convenience: an
inlined document would bloat an artifact whose byte-identity is load-bearing, and
the harness this feeds consumes a file.

The schema pins the carrier convention and the provenance, and is **not** an
OpenAPI validator — whether a document is acceptable is the harness's test, not
ours. `responses` is deliberately not required: inferring one needs observed tool
results, which is a later step, and a request-only document is what a tool-style
spec that declares no `components.schemas` looks like on purpose.

Fields worth knowing: `paths` (one entry per tool, keyed `/<tool name>`, whose
`operationId` set is the service's tool names byte for byte — contract preservation
made mechanical, and `check-refs` holds the document to it, naming the difference in
both directions so a rename is not read as one defect when it is two. Checked
rather than merely written, because a document hand-corrected at gate 1 reaches
`check-refs` without passing through synthesis again);
`x-rubrica.service_id` and `x-rubrica.tools` (the provenance, carried inside the
document because the document is what a human reads at gate 1 and what a later step
hands the harness, under an `x-` key so it stays a legal OpenAPI extension).

## `world-model`

- **Schema:** `src/rubrica/schema/world-model-0.1.json`
- **Written by:** `reconcile-seal` (code), via `rubrica reconcile-seal`, from
  the partials above — every one of them but `01-subjects.json`, which has no
  counterpart field here. `01-services.json` is the one optional input: its
  `services` array is folded in verbatim when that file exists, and the `services`
  key is omitted entirely when it does not
- **Read by:** `rb-propose`, `rb-score`, `rb-instantiate`, `emit` (code),
  `rb-orchestrate`; `check-refs`
- **Path:** `01-world-model.json`

The single reconciled picture of the target system, assembled from the
partials the `reconcile-*` passes wrote out of every claim `rb-extract`
produced: `capabilities`, `entities`, `actors`, `goals`, recorded
`contradictions` (disagreements carried forward rather than silently
resolved), recorded `gaps` (things no input says anything about, each naming
which later stages it `blocks`), an optional `services` (the tool groupings a
simulator would stand in for, present only when `01-services.json` was written),
and a `denominator` frozen at a `version` for the rest of the run. It also carries the
optional `phase` block ([above](#the-phase-block-on-four-artifacts)), and this is the
one of the four carries whose *presence* a report reads rather than a stage:
`target-brief` and `run-summary` both render it, because a model showing a reader 85
contradictions without stating that 119 more went unread misrepresents the analysis.
Under a declared phase `contradictions` is present and empty rather than absent — an
empty list is the honest record of a sweep that did not run, and the `phase` block is
what says why. Every element
carries a `claims` array of the claim ids
that support it — **including the nested ones**: an outcome class, an invariant
and a gap each require their own non-empty array, and until [the read-coverage
variance](../design/findings.md#the-read-coverage-variance) was closed none of
the three could carry one at all, so an invariant's provenance went onto its
parent entity and an outcome class's into `description` prose. Measured on the
run that finding reports: `invariant` claims were cited 0 of 55 times and
`outcome_class` 7 of 62, with 24 more appearing only inside prose — 117 of 434
claims with nowhere structured to record where they came from, and none of them
visible to `claim-utilisation` or to `check-refs`. As everywhere else here,
resolving a citation means the claim *exists*, never that it supports the
element.

**No representation for a field's value domain.** `capability.params` and
`entity.fields` carry only a name and a type, with `additionalProperties:
false` on both — a param must additionally state whether it is `required`,
and a field cannot state that at all — and neither has anywhere in the schema
to record that a field's value must be, say, one of three enumerated strings.
So every concrete value anywhere downstream of the seal is a prescription
`rb-instantiate` invents, never an assertion grounded in a claim. See
[`docs/design/limitations.md`](../design/limitations.md) for what this rules
out checking.

**A capability's `binding` has a `kind`.** There are three:

- `tool`: `{"tool": ..., "fixed_args": {...}}`, the tool name a transcript
  will show and the arguments that pick this capability out among the ones
  that share the tool. A binding with no `kind` is a tool binding, so every
  world model written before kinds existed stays valid.
- `artifact`: `{"kind": "artifact", "artifact_types": [...]}`, the artifact
  types of the run's [target pack](#the-target-pack) that the capability
  writes: at least one, none twice.
- `system`: `{"kind": "system", "name": ...}`, an HTTP endpoint or an internal
  function, named as the claims name it, that the agent cannot call. It is
  recorded, and it is never drivable.

The schema branches on `kind` with `if`/`then`/`else`, and each kind is closed
to its own keys, so a binding that does not fit its kind gets one error that
names the failing key. The world model does not copy artifact types: a
binding names them, and the run's pack copy, `00-pack/target.json`, is their
one source.

`check-refs` holds an artifact binding to that pack. A type the pack does not
have, or one of its input types, is a finding at
`/capabilities/<i>/binding/artifact_types/<j>`: a capability is bound to what
the target writes, its output types. An artifact binding in a run with no
target pack (the manifest has no `pack` field, and the run has no `00-pack/`)
is one finding at `/capabilities/<i>/binding`. In a run whose pack is not usable
([the manifest's `pack` field](#the-manifests-pack-field)), the bindings get no
finding, and neither does `denominator.capability_cells`: `check-refs` names the
cause against the manifest or `00-pack/`.

**`exempt` is for an artifact-bound capability only:** an exception in the
rule applies, so the rule must not be applied. For example, an input below the
target's threshold gets one small output instead of a full plan; the toy
artifact target's quiet brief gets one item and a summary note. `empty`,
`not_found` and `error` are results of a tool call, so they are not for an
artifact-bound capability. Layer 1 accepts each outcome kind on any
capability, because a class does not sit beside its binding in
`01-outcomes.json`; `check-refs` reports each class that breaks these rules,
at `/capabilities/<i>/outcome_classes/<k>`.

Fields worth knowing: `entities[].invariants[].machine` (one of four typed
forms — `compare`, `count`, `join`, `unique` — evaluated mechanically by
`check-refs` against a seed; an invariant may instead carry `prose` and no
`machine`, which no check layer evaluates); `goals[].expected_hop_depths`
(the multi-hop depths a goal is expected to be tested at, read by `rb-score`'s
goal matrix); `goals[].hop_unit` (optional: what those depths count, either
`tool_calls`, the default when the key is absent, or `rules`, for a goal that
artifact-bound capabilities serve, where a hop depth counts the rules a
scenario combines).

## The propose/score loop's parts

The three entries below are the per-round, per-batch slices the two sealed
documents that follow them — `scenarios` and `coverage` — are assembled from.
They exist for one reason: **no prompt should write a document that grows with
the world model's denominator.** A single `rb-propose` dispatch used to re-emit
every scenario of every previous round, and a single `rb-score` dispatch used to
re-emit that list plus both coverage matrices, so the response a model had to
produce grew with the run rather than with the round's work — and on a real
target it exceeded the harness's output cap, which truncates rather than fails.
Each part below is bounded by its own batch instead, and code composes the whole.

Each of the three is now its own stage's layer-1 gate:
`validate --stage propose-batches` gates `batches`, `--stage propose` gates
`scenarios-part`, and `--stage score` gates `score-part`. The sealed documents
moved with them — `scenarios` is `propose-seal`'s gate and `coverage` is
`score-seal`'s — so no prompt stage is gated on a document that grows with the
denominator any more. `batches` resolves by *iterating* the rounds that have a
plan rather than always returning a path: `propose-batches` legitimately writes
nothing when no hole is closable, and that absence is how the loop learns it is
over.

Like the reconcile partials above, none of these schemas restates an element it
shares with a sealed document: `scenarios-part` resolves
`scenarios-0.1.json#/$defs/scenario`, and `score-part` resolves
`coverage-0.1.json#/$defs/hole`, that schema's own `verdict` enum, and the
scenario's `rejected_reason` enum, through `validate._schema_registry`. Two of
those refs point at a *property* subschema rather than a `$defs` entry, which is
a legal target and the one that was available here — the alternative was a copied
enum that `score-seal` would carry onto a sealed scenario, so a new value added
on one side alone would make the ruling unrecordable or the sealed document
invalid.

The **one** deliberate non-`$ref` is `score-part`'s `status`, and it is a
subtraction rather than a copy: the sealed scenario's enum also admits
`proposed`, which a ruling may not name, so sharing the definition would widen
the part back to the value it exists to exclude. Its own `description` says so,
beside the shared `rejected_reason` it sits next to.

## `batches`

- **Schema:** `src/rubrica/schema/batches-0.1.json`
- **Written by:** `propose-batches` (code, `rubrica propose-batches`), from the
  round's coverage report — not a prompt, for the same reason `emit` is code: the
  partition must be reproducible, or a change in a round's output cannot be
  attributed to the model that wrote it
- **Read by:** the `propose` fan-out (each member is dispatched with one batch
  id and reads its own entry), `score` (for the **round number only** — the
  highest-numbered plan on disk is the round being scored, which stays derivable
  in the round every member declined and left no scenario tagged with it),
  `check-refs`
- **Path:** `02-batches/round-<N>.json` (`paths.RunPaths.batches`)

One round's closable holes, partitioned into batches whose projected output
keeps a single `rb-propose` dispatch inside the harness output cap. A batch is a
**writing unit, not a decision unit** — every closable hole reaches exactly one
member, and which holes are closable is `rb-score`'s ruling rather than this
partition's, so the partition can never quietly drop work.

**One plan per round, not one per run.** The plan is what says which batch ids a
round's parts are allowed to name, so a singleton file the next round overwrote
would have the part checker validate round 1's parts against round 2's
assignment — reporting correct parts as unexplained, and naming the wrong
artifact while doing it. Every sibling artifact in this loop is per-round for the
same reason, and `paths.RunPaths.batches_rounds()` is the listing that walks
them.

Fields worth knowing: `cap_bytes` (the per-member budget every batch was packed
against, echoed here as `slices` echoes its own so a reader auditing one
projection need not open the manifest); `bytes_per_scenario` (the estimate the
projection used — a default until a sealed `02-scenarios.json` exists, the mean
over that file afterwards, which is what makes the partition self-calibrating,
and what a reader comparing two rounds' batch sizes needs to tell a changed
estimate from a changed hole count);
`batches[].projected_bytes` (`hole_refs` length times `bytes_per_scenario`,
recomputed by `check-refs` so a batch cannot drift from its own header);
`batches[].id` (code-minted, short and stable, because it is both a path segment
and the prefix on the scenario ids its member mints). `batches` carries
`minItems: 1` — a round with no closable hole produces no document at all, so an
empty array here is a partition defect rather than a quiet round.

## `scenarios-part`

- **Schema:** `src/rubrica/schema/scenarios-part-0.1.json`
- **Written by:** the `propose` fan-out, run as `rb-propose`, one part per batch
- **Read by:** `propose-seal` (code), which seals `02-scenarios.json` from every
  part; `check-refs`
- **Path:** `02-scenarios/round-<N>/<batch-id>.json`
  (`paths.RunPaths.scenario_part`)

What one `propose` member wrote for its own batch, and nothing else — never a
sibling's scenarios and never an earlier round's. This is the whole point: the
part is bounded by its batch, while the document it is assembled into is not.

Fields worth knowing: `batch_id` (which `02-batches/round-<N>.json` entry this
part answers, so the seal can hold every batch to exactly one part);
`scenarios[]` (each the same `$defs/scenario` the sealed document carries). The
array has **no** `minItems`, deliberately: an empty one is a real record saying
this member read its batch and could close none of it, which is what a refusal
condition exists to produce.

## `score-part`

- **Schema:** `src/rubrica/schema/score-part-0.1.json`
- **Written by:** `score`, run as `rb-score`, one part per round
- **Read by:** `score-seal` (code), which composes
  `03-coverage/round-<N>.json` from it, and `propose-seal` (code), which folds its
  `rulings` into `02-scenarios.json`; `check-refs`
- **Path:** `03-score/round-<N>.json` (`paths.RunPaths.score_part`)

Everything `rb-score` decides and nothing it can compute. The coverage matrices
are **absent on purpose**: `rb-score`'s own Method already specifies both as
pure functions of the world model and the scenario list, and `check-refs`
recomputes them in checker form, so the seal computes them and this part carries
only the judgment — the folds, the rejections, the hole reasons and the verdict.

Fields worth knowing: `rulings[]` (one entry per scenario whose status *changes*
this round — a scenario absent from every round's rulings keeps the `proposed`
status its propose member gave it, which is why `status` here admits only
`active`, `duplicate` and `rejected`; a ruling naming `proposed` would be a
no-op that still had to be honoured); `duplicate_of` and `rejected_reason`
(required with their respective statuses, the same conditional the `scenarios`
schema applies); `holes[]` (the same `$defs/hole` the sealed report carries,
each with the `reason` and `justification` that are judgment and cannot be
computed); `verdict` (the same four values `coverage` defines, and still only
`rb-orchestrate` acts on it).

## `scenarios`

- **Schema:** `src/rubrica/schema/scenarios-0.1.json`
- **Written by:** `propose-seal` (code, `rubrica propose-seal`), which assembles
  it from every `scenarios-part` and folds in every `score-part`'s rulings. It
  runs twice a round — once so `score` has a document to read, again so the
  statuses are folded before `score-seal` reads it — and it never reads its own
  output, which is what lets the second run agree with the first by construction
- **Read by:** `rb-score`, `rb-instantiate`, `rb-challenge`, `emit` (code),
  `rb-orchestrate`, `score-seal` (code); `dedupe-candidates`, `compare-gold`.
  **Not** by `rb-propose`: a member's worklist is its batch, and a
  `not_yet_attempted` hole is by definition one no scenario covers
- **Path:** `02-scenarios.json`

Every proposed test across every round of the propose/score loop, each with a
`status` (`proposed`, `active`, `duplicate`, or `rejected`) and a `provenance`
block naming the `hole_refs` and `claim_ids` that motivated it. A scenario's
`id` is permanent even once a later round marks it `duplicate` or `rejected` —
the round history stays legible rather than being overwritten.

Fields worth knowing: `capability_refs[]` (each pairs a `capability_id` with
an `outcome_class_id` — the coverage cell this scenario is meant to close);
`duplicate_of` (required when `status` is `duplicate`); `rejected_reason`
(required when `status` is `rejected` — one of `ambiguous`, `not_derivable`,
`wrong_label`, `out_of_scope`, `blocked_by_gap`, `failed_calibration` and
`task_defect`. `failed_calibration` is for an artifact scenario whose instance
still fails [calibration](#calibration) after its one repair, and `task_defect`
for an artifact task that a person ruled a task defect at gate 4
([`rulings`](#rulings))). `id` must be unique across
the document, compared ignoring
case: each id becomes an `04-instances/` folder, a `05-verdicts/` file, a
`05-calibration/` file for an artifact scenario, and a suite task folder, and on a
case-insensitive filesystem `sc-001` and `SC-001` are the
same one. `propose-seal` refuses such a pair across parts, and `check-refs` reports
it against this document, worded to say the ids differ only in case.

**A scenario has one binding kind:** the kind that every capability in its
`capability_refs` shares (see the [`world-model`](#world-model) entry). The kind
decides how the scenario is driven and what its `hop_depth` counts: for an
artifact scenario, whose every capability is artifact-bound, the depth counts
the rules it combines; for every other scenario it counts tool calls.
`check-refs` holds each scenario to three rules, each one finding:

- The capabilities it names have one binding kind. Two kinds, for example an
  artifact-bound capability and a tool-bound one, are a finding at
  `/scenarios/<i>/capability_refs`. So is an artifact-bound capability next to
  a capability with no binding of a known kind: such a scenario is neither an
  artifact scenario nor a tool one. A scenario with this finding is not held to
  the third rule, since its unit is not defined.
- An `exempt` cell is not next to a cell that is not exempt: a scenario is
  exempt only when every cell it names is exempt. A finding at
  `/scenarios/<i>/capability_refs`.
- Its hop unit is its goal's `hop_unit` (`tool_calls` when the goal has none).
  A goal counts only the scenarios of its own unit in the
  [`coverage`](#coverage) goal matrix, so a scenario of the other unit would not
  count toward its goal. A finding at `/scenarios/<i>/goal_id`.

A capability or an outcome class that the world model does not declare has its
own finding, and these rules add none for it. A run written before binding
kinds existed has only tool bindings, no `exempt` cell and no `hop_unit`, so
none of the three rules can give a finding there.

## `coverage`

- **Schema:** `src/rubrica/schema/coverage-0.1.json`
- **Written by:** `score-seal` (code, `rubrica score-seal`), one `round-N.json`
  per round plus a byte-identical `latest.json`. The matrices are computed there
  rather than copied out of the score part, so a percentage cannot disagree with
  the matrix beneath it
- **Read by:** `propose-batches` (code) and `rb-propose` (via `latest.json`),
  `rb-orchestrate`, `score-seal`'s own progress baseline (via `round-(N-1).json`)
- **Path:** `03-coverage/round-<N>.json`, `03-coverage/latest.json`

One round's coverage report against the frozen `denominator`: a
`capability_matrix` (the **drivable** capability × outcome-class cells, each
`covered` or not, with the `scenario_ids` that cover it), a `goal_matrix` (same
shape, per goal; a goal's row counts only the scenarios of the goal's
`hop_unit`, as the [`scenarios`](#scenarios) entry says, and `check-refs`
reports a row that lists a scenario of the other unit), a list of uncovered
`holes` (each with a `reason` — `not_yet_attempted`, `unreachable`,
`out_of_scope`, `blocked_by_gap` or `task_defect`; `blocked_by_gap` requires a
`gap_id`, and `task_defect` is a row whose only task was removed at gate 4),
`progress` counters, and the round's `verdict`. Only a `not_yet_attempted` hole
is one a later round can close. Whether a cell is drivable depends on its
capability's binding kind. A tool binding's cell is drivable when the binding
declares a `binding.tool` that, when the world model carries a `services` list,
is exactly the name of a tool in it. An artifact binding's cell is drivable when
the binding names only output types of the run's target pack. A system
binding's cell is never drivable.

Matrix and holes together account for every cell the world model declares, not
just the scored ones: `score-seal` writes one computed `unreachable` hole for each
declared cell the target cannot be driven on, so a narrowed matrix is a narrowed
denominator rather than a silent cap. A hole `rb-score` wrote for the same cell
wins over the computed one.

Fields worth knowing: `verdict` (`continue`, `converged`, `halted_no_progress`,
or `halted_round_cap` — *computed* by `rb-score` and copied through here; only
`rb-orchestrate` acts on it, by running another round of the loop or stopping);
`denominator_version` (must match the world model's frozen value, or the
percentages this round reports are meaningless).

## `seed`

- **Schema:** `src/rubrica/schema/seed-0.1.json`
- **Written by:** `instantiate`, run as `rb-instantiate` (fan-out, one per
  active scenario)
- **Read by:** `rb-challenge`, `emit` (code); `check-refs` (seed conformance,
  invariant evaluation, the reachability gate); `rubrica calibrate --run` (an
  artifact scenario's seed); `rb-instantiate`, in a task's one fix, which
  keeps it byte for byte
- **Path:** `04-instances/<scenario_id>/seed.json`

The concrete world one scenario's test runs against, distractors included.
The schema constrains only the envelope — `schema_version` and a `collections`
object of arrays of objects — because a seed's real shape comes from the
world model's entities, which `refs.py` checks it against rather than a
second copy of the schema.

An artifact scenario's seed is checked against the run's target pack instead:
its input types (see [the target pack](#the-target-pack)). Each collection must
be one that an input type declares, and each record must have every required
field and no field that is neither required nor optional. An optional field may
be missing. There is no type check, since an input type names its fields only,
and no invariant is evaluated, since invariants belong to entities. A seed
that is not a JSON object, a `collections` that is not an object, a collection
that is not a list and a record that is not an object each get the finding a
tool scenario's seed gets, in the same words. When the run's pack is missing or
not usable, the seed is not checked against it, and the pack's own finding says
why; a seed that is not a JSON object is still named.

**Seed conformance is one-directional.** `check-refs` verifies every
collection, field, and type a seed *does* declare against the world model
(seed→world), but never that a seed supplies everything the world model
*declares* (world→seed) — a seed can drop an entire declared collection, or
declare all of them empty, and pass both check layers with zero findings.
Whether partial seeds are legal is an open design question. See
[`docs/design/limitations.md`](../design/limitations.md).

## `expected`

- **Schema:** `src/rubrica/schema/expected-0.1.json`
- **Written by:** `instantiate`, run as `rb-instantiate`
- **Read by:** `rb-challenge`, `emit` (code); `check-refs` (the reachability
  gate)
- **Path:** `04-instances/<scenario_id>/expected.json`

The oracle for one instantiated scenario, derived from its own `seed.json`
rather than the seed being built to fit a pre-chosen answer. Carries the
`discriminating_fact` that makes the scenario answerable only one way, an
`answer_reference`, one or more `assertions`, a `trajectory` (the tool calls
expected, under a `match` mode of `subset`, `exact-set`, or `exact-sequence`),
and a `completion` status.

Fields worth knowing: `assertions[].kind` — `answer_contains`,
`answer_excludes`, and `value_equals` each require a `grounded_in.
seed_pointer` (a JSON Pointer into this scenario's own seed, and only this
scenario's — the reachability gate cannot resolve a pointer into a sibling's
seed); `tool_called` and `tool_not_called` instead require a `capability_id`
and forbid `grounded_in`.

`value_equals` is scored case-insensitively. When the value is a number, every
number in the answer (its sign, its digits, its "," thousands groups and one "."
decimal part) is compared to it by value, the way a tool argument is: "$3.50"
satisfies `3.5`, "2.0" satisfies `2.00` and "1,300.00" satisfies `1,300`, while
"1,300" does not satisfy `300`, "3.5" does not satisfy `3` and "-40" does not
satisfy `40`. A decimal written with no leading zero is still a decimal: ".5"
and "-.5" are 0.5 and -0.5, so "avg .5" satisfies `0.5` and `.5` but never `5`,
and "ratio .5,100" is a list that satisfies `100`; a "." after another "." is a
range or an ellipsis rather than a decimal point, so "1..10" satisfies `10`. A number touching a letter or a digit of any script is not a number
at all, so "job13" never satisfies `13` and "3.٥" never satisfies `3`. A "," is a
thousands separator only before exactly three digits, and only when the number it
belongs to opens with one to three digits that do not start with "0", so "3,4,5" is a list and satisfies `3`, the list
"001,002,003" satisfies `002`, "0,250,500" satisfies `250`, "codes 007,123" satisfies `123`, and "1,007" is one number that does not satisfy `007`; a version such as "1.2.3" is not one readable number, so none of
its parts counts; a sign is part of the number unless a letter or digit sits
before it, so "job-42" and the range "10-40" satisfy `42` and `40`. A number
with leading zeros, such as the id "0042" or the zip code "02134", is not read as
a number on either side, just as a tool argument "007" is not 7: as a value it
must appear exactly as written, and in an answer it never satisfies `42`; the same
"," rule applies, so the list "02134,02135" satisfies `02134`. Any other
value counts when it occurs with no letter or digit beside it.

Only a scenario that is not artifact-bound has an `expected.json`. `check-refs`
reports an `expected.json` in an artifact scenario's instance, and `validate
--stage instantiate` looks for an `expected.json` only in an instance without a
`task.json`. On a run whose every instance belongs to an artifact scenario, it
asks for no `expected.json` at all. It reads the world model and the scenario
list to know that.

## `artifact-task`

- **Schema:** `src/rubrica/schema/artifact-task-0.1.json`
- **Written by:** `instantiate`, run as `rb-instantiate`, for an artifact
  scenario. It is in `validate.ARTIFACT_SCHEMAS` and in no
  `validate.STAGE_ARTIFACTS` entry, so no `validate --stage X` looks for one.
- **Read by:** `rb-challenge`, which also knows an artifact instance by it;
  `check-refs`; `rubrica calibrate --run`; `rb-instantiate`, in a task's one
  fix, which changes it
- **Path:** `04-instances/<scenario_id>/task.json`

An artifact scenario's task: the [verifier's task](#the-artifact-verifiers-inputs)
(`rubrica-artifact/v1`), its vocabulary and its required and forbidden
assertions. It takes the place of a tool scenario's `expected.json`. An
artifact scenario is one whose capabilities are all artifact-bound
(`refs.scenario_binding_kind`), and its instance holds `seed.json`, `task.json`,
`reference_a.json` and `reference_b.json`. A tool scenario's instance holds
`seed.json` and `expected.json`. `check-refs` reports each file in an instance
that belongs to the other kind, and each of `task.json`, `reference_a.json` and
`reference_b.json` that an artifact instance lacks. A scenario whose binding
kind cannot be known (one that mixes kinds, names a capability the world
model does not declare, or names an artifact-bound capability next to one with
no binding of a known kind) is reported against `02-scenarios.json`, and its
instance gets no file-set finding: which files it should hold is not known.
Such an instance with a `task.json` gets no other check either. One without a
`task.json` gets the tool checks, as before. A missing `seed.json` or
`expected.json` is layer 1's finding, as before. Layer 1 skips the
`expected.json` of a tool instance with a stray `task.json`, so
`check_instances` gives that instance only its stray-file findings, and none on
its `expected.json`. Both check the `expected.json` once the stray file is
removed.
`rationale.md` may be in either.

The schema checks only the root keys and the `contract`. `check-refs` holds
the rest to the verifier's own rules, `va.task_problems`, read against the
run's target pack. Each problem is a finding on `task.json` with the
verifier's message. A task that those rules accept must then have every
literal grounded in the seed or in the pack, as
[the verifier's inputs](#the-artifact-verifiers-inputs) describe. When the
run's pack is missing or not usable, the task is not checked, and the pack's
own finding says why. A `task.json` that parses but nests too deep for these
checks to walk, such as a `reached_by` 1,200 deep, is one finding on it
(`task.json nests deeper than the checks can read`), not an exception.

`check-refs` also holds `task_id` to the scenario's id. A `task.json` whose
`task_id` is any other value, or that has none, is one finding on it at
`/task_id`. This rule needs no pack, so it holds with or without a usable one.
A `task_id` that is not a non-empty string also fails the verifier's own rule,
so with a usable pack that task gets that finding too.

## `reference`

- **Schema:** `src/rubrica/schema/record-graph-0.1.json`
- **Written by:** `instantiate`, run as `rb-instantiate`, for an artifact
  scenario. Like `artifact-task`, it is in no `validate.STAGE_ARTIFACTS` entry.
- **Read by:** `rb-challenge`, only after it has answered questions 1, 2 and
  4 (questions 1 and 2 of each assertion, and question 4 of each forbidden
  one); `check-refs`; `rubrica calibrate --run`; `rb-instantiate`, in a
  task's one fix, which may change them
- **Path:** `04-instances/<scenario_id>/reference_a.json` and `reference_b.json`

A reference plan for an artifact scenario's task: a
[record graph](#the-artifact-verifiers-inputs) (`rubrica-graph/v1`) of a correct
output, as the target's parser would give it. `calibrate` requires the task
to score both references 1.0, so they should differ in structure, not only in
ids: two references that differ only in ids test one plan twice.

The schema checks only the root keys and the `contract`, and the root is open,
as the verifier's record graph is. `check-refs` holds the rest to the
verifier's own rules, `va.graph_problems`, read against the run's target pack,
with the verifier's message on each finding. It adds one rule of its own: a
record's `type` must be an output type of the pack. The verifier accepts a
record of any artifact type the target names, an input type included, but a
reference is a plan the target writes, and the target writes only its output
types. A reference that parses but nests too deep for these checks to walk is
one finding on it (`reference_a.json nests deeper than the checks can read`),
not an exception.

## `verdict`

- **Schema:** `src/rubrica/schema/verdict-0.1.json`
- **Written by:** `challenge`, run as `rb-challenge` (fan-out, one per
  instance)
- **Read by:** `emit` (code); `rb-orchestrate` (a `re-seed` verdict's fields
  are appended verbatim, never paraphrased, to the re-dispatch they provoke)
- **Path:** `05-verdicts/<scenario_id>.json`

`rb-challenge`'s adversarial ruling on one instantiated scenario: `accept`,
`re-seed`, or `reject`, plus `uniquely_determined`, `derivable_without_
guessing`, and the fewest hops the adversary needed. A `false`
`uniquely_determined` requires at least one `alternative_answers` entry with
its own `world_consistent_reason` — a verdict claiming ambiguity must show the
ambiguity it found, not merely assert it.

The count of hops is in the scenario's hop unit, so a verdict has exactly one
of two fields, and the schema rejects a verdict with both or with neither:
`minimum_tool_calls_found` (the fewest tool calls) for a tool scenario, and
`minimum_rules_found` (the fewest rules a correct output must chain) for a
scenario whose capabilities are all artifact-bound. A verdict with neither is
read as a tool verdict, so its finding is that `minimum_tool_calls_found` is
missing. `check-refs` reads the scenario's unit from the world model. A verdict
whose count is in the other unit is one finding at that field, and that count
is not compared with the hop depth. The unit cannot be known when no world
model can be read, when the scenario is not in `02-scenarios.json`, when it
names a capability the world model does not declare, when it names
capabilities of two binding kinds, or when it names an artifact-bound
capability next to one with no binding of a known kind. Then the verdict is not
held to a unit, and its count is compared with the hop depth in its own unit.

The verdict of an artifact scenario also records `artifact_answers`: the
adversary's answers to four questions, one entry for each assertion of the
instance's `task.json`. Each entry has the `assertion_id` and one boolean for
each question. The good answer is the one that says the assertion is the only
correct reading of the seed:

1. `seed_implies`: does the seed alone imply the assertion, without knowledge
   of a reference plan? The good answer is `true`.
2. `another_correct_output_fails`: is there a different correct output that
   fails the assertion? The good answer is `false`.
3. `holds_with_other_traceability`: does the assertion still hold if the output
   lists traceability more widely, or more narrowly, than the reference plans
   do? The good answer is `true`.
4. `forbidden_wrong_in_every_reading`, for an assertion in `forbidden` only: is
   the forbidden structure wrong in every reading of the seed, and not only
   unusual? The good answer is `true`.

The schema closes each entry and holds each answer to a boolean. `check-refs`
holds the verdict of each active artifact scenario to the rest: one entry for
each assertion, no entry for an id that `task.json` does not have, no id
twice, and the fourth key on exactly the forbidden assertions. A verdict of
`accept` needs every answer to be the good one. A bad answer shows that the
assertion is not the only correct reading, so the verdict is `re-seed` or
`reject`. A `re-seed` or `reject` may have any answers, since the adversary
may re-seed or reject for a reason the four questions do not ask about. Each
finding is on the verdict, at `/artifact_answers` or `/artifact_answers/<i>`,
so `rb-challenge` is the stage that repairs it. The rule gives no finding when
`task.json` cannot be parsed or has no usable list of assertions, since
`check-refs` names `task.json` then or, while the run's pack is not usable,
the pack; nor for a scenario that is not active, as a rejected scenario keeps
its last verdict as evidence. The verdict of a tool scenario has no
`artifact_answers`, and one that has the field is one finding at it.

Fields worth knowing: `flags` (`difficulty_overstated` and
`difficulty_understated` — the two directions of one comparison, the
adversary's own count against the scenario's claimed `hop_depth`;
`check-refs` requires whichever one holds, the schema rejects a verdict
carrying both, and neither changes the verdict); `notes` (required on every
verdict — the field `rb-orchestrate` quotes verbatim on a `re-seed`
re-dispatch, so its wording is what the next attempt actually receives).

## `suite-expected`

- **Schema:** `src/rubrica/schema/suite-expected-0.1.json`
- **Written by:** `emit`, run as `rb-emit` (a thin wrapper over the code in
  `emit_harbor.py`)
- **Read by:** the verifier `smoke` runs inside each task container
  (`src/rubrica/suite/verify.py`) — not itself a pipeline stage
- **Path:** `06-suite/<scenario_id>/tests/expected.json`

A projection of the matching `04-instances/<sid>/expected.json` onto tool
names a transcript will actually show, plus fixed scoring `weights`
(`assertions: 0.8`, `trajectory: 0.2`, both `const`). `grounded_in` is
deliberately absent from this schema — the emitted task container carries no
`seed.json` for a verifier to resolve a pointer against, so the projection
drops what it cannot check at that point.

Fields worth knowing: `contract` (always the literal string `rubrica/v1` —
the value `suite/verify.py` checks before trusting anything else in the
file); `trajectory.operations[].tool`/`args` (the capability's `binding.tool`
and `binding.fixed_args` merged with the scenario's own call arguments, not
the world model's `capability_id` — a transcript never shows a capability id).

The verifier **refuses rather than scores** when it cannot trust its inputs:
it writes no `reward.txt` (so the platform sees a missing reward, not a 0),
writes `reward-detail.json` as `{"error": "<reason>"}`, prints the same reason
to stderr, and exits `2`. It refuses on a contract it cannot read or trust —
unreadable, not valid UTF-8, or unparseable `expected.json`, a `contract` other than
`rubrica/v1`, or any field its scoring reads being absent or mistyped — and on
an agent log it cannot read: an `--agent-logs` directory that does not exist,
one holding no `*.jsonl` or `*.txt` transcript file, or a transcript file that
cannot be read (a permissions failure). An `expected.json` or a transcript
that is not a regular file, such as a FIFO, a device or a directory (a
directory named `*.jsonl`, say), is refused too, without being read, since a
read of a FIFO nobody writes to would never return; a link to a regular file
is read as that file. A contract problem is named in preference to a log problem. A transcript file
that exists and is empty is **not** a refusal: an agent that ran and printed
nothing scores normally. Transcripts are read as UTF-8 whatever the machine's
locale, with a bad byte replaced rather than fatal, so a non-ASCII answer
matches the UTF-8 contract. An `--out` that cannot be created (an existing
file, say) is a refusal too, exit `2`, reported on stderr only, since nothing
can be written to `--out`.

Two more refusals guard against a stale or missing result. Before reading
anything, the verifier removes any `reward.txt`, `reward.json` and
`reward-detail.json` an earlier run left in `--out`; one it cannot remove is a
refusal that names it. And any unexpected error inside the verifier itself is a
refusal too, with `reward-detail.json` reading
`{"error": "internal error: <type>: <message>"}` and the traceback printed to
stderr — so no input, foreseen or not, ends in a bare crash beside an earlier
run's files. An interrupt (`KeyboardInterrupt`, `SystemExit`) is not caught.

## The artifact verifier's inputs

- **Read by:** `src/rubrica/suite/verify_artifacts.py`, the verifier for tasks
  whose capability shows in the files an agent writes rather than in its tool
  calls — not itself a pipeline stage
- **Written by:** a target's parser writes the record graph, and a person
  writes the target document. In a run, the target is the pack copy's
  `00-pack/target.json`, and `rb-instantiate` writes an artifact instance's
  task (`artifact-task`) and two record graphs (`reference`), which `check-refs`
  checks with the verifier's `task_problems` and `graph_problems`. Outside a
  run, a task document is written by hand.

Three JSON documents, each carrying its own `contract` string, which the
verifier checks before it trusts anything else in the file:

- the **record graph** (`rubrica-graph/v1`): `records` (each with `type`,
  `id`, `fields` and the `file` it came from), `edges` (`from`, `to`, `kind`),
  `problems` (`rule`, `record`, `detail`), `complete`, and the `incomplete`
  reasons. An edge always joins two records, so a reference to a missing record
  is a problem, never an edge;
- the **target** (`rubrica-target/v1`): its `main_type`, the artifact type a
  selector picks when it names none; the artifact types, each with its
  required fields, allowed values, vocabulary fields and `list_fields`; the
  edge kinds that must be acyclic; and the validity `penalties` and `caps`, by
  rule. Every rule needs a penalty, both those the verifier finds itself and
  every rule a parser problem names, while a cap is optional and is 1.0 when
  absent;
- the **task** (`rubrica-artifact/v1`): the values the seed allows for each
  vocabulary field, and the `required` and `forbidden` assertions.

An artifact type's `list_fields` names the fields that hold a list, such as
`tags`. On those, the enum and vocabulary checks test each element, so
`tags: ["x"]` passes an allowed `["x"]`. A single value there is checked as
one element, and an empty list has no element to charge. On any other field
a list is compared whole and is charged, because the agent wrote a list where
the type takes one value. Each name must be one of the type's required, enum
or vocabulary fields, or the target is refused. `list_fields` changes those
two checks only: `where`, `not_where`, and the `every` and `distinct_values`
kinds still compare a field's whole value, and `has` and `lacks` look inside
a list whether or not the field is declared.

In a run, every literal of a task must be **grounded**: it says where its
value comes from, so a task never requires a value that only a guess could
give. A literal is a value that an assertion compares a field with: each value
of a selector's `where` and `not_where` (one value, or each element of a
list), each element of its `has` and `lacks`, and each element of an `every`
assertion's `any_of`. This holds in every selector, also in each
`reached_by.from` and in each part of an `all_of`. Counts and weights are not
literals. A grounded literal is an object with a `value` (a string, a number,
a boolean or null) and exactly one of two keys, and no other key:

- `{"value": "north", "seed": "/areas/0/name"}`: `seed` is an RFC 6901
  pointer that starts inside the seed's `collections`, so this one reads
  `collections["areas"][0]["name"]`. It must resolve to a value equal to
  `value`, and not to an object or a list;
- `{"value": "build", "schema": "kind"}`: `schema` names the field the
  literal sits under. `value` must be one of the values the pack allows for
  that field on the selector's type (its `type`, or the target's
  `main_type`): the type's `enums` for the field, or its `values`.

Values are compared as the verifier compares them, so `true` does not equal
`1`. The verifier scores a grounded literal as its `value` alone. `check-refs`
applies two more rules to a task: a selector's `type` must be an output type
of the pack, since a task selects records that the target writes, and each
value of the task's `vocabulary` must be equal to some value in the seed's
collections, at any depth. Each problem is a finding on `task.json` at the
literal's pointer, at the selector's `type`, or at the vocabulary value. These
rules run only on a task that the verifier's own rules accept. When
`seed.json` is missing or does not parse, the seed literals and the vocabulary
are not checked against it, since layer 1 or `check-refs` reports the seed
itself; the schema literals are still checked.

The score is completion × validity × facts. The selectors, the assertion kinds
and the formula are stated once, in the verifier's own docstrings.

When asked for one (`score_graph(..., breakdown=True)`), the verdict also has a
`breakdown`: where the score came from, as data rather than text. Every other
key of the verdict is the same either way, and the command never asks for it.
`complete` says whether the parser reports the run complete, and `incomplete`
holds an incomplete run's reasons. `penalties` holds what validity lost, one
entry per rule in the order its problems were found: the `rule`, the
`records` its problems name (each once), its `amount` (the rule's penalties
added up and capped, rounded to six places as the score is), and its
`messages`. A cycle is the only entry when there is one, with the amount 1.0,
since it makes validity 0 whatever else is wrong; an incomplete run has no
entry, since it scores 0 anyway. `assertions` holds one entry per assertion,
the required ones first, each in the task's order: its `id`, its `polarity`
(`required` or `forbidden`), whether it `held`, its `weight`, `rationale` and
`detail`, and `selected`, the ids of every record each of its selectors
picked, by selector key (`select`, `from`, `to`, `a` or `b`, and
`of/<i>/<key>` for the i-th part of an `all_of`).

Run as a command, the verifier writes its verdict (the score and its three
terms, the problems, each assertion's result, and a rationale) to stdout, or
to the file `--out` names, and exits `0` whatever the score: a low score is a
verdict, not an error. On any problem, with an input or with `--out`, it
writes no verdict, prints the problems to stderr, and exits `2`. It never
exits `1`, and it never writes a 0 in place of a refusal, since a 0 would read
as a failed agent. A stale `--out` is removed before any input is read, and a
removal that fails is a refusal. The new verdict goes to a temporary file
beside `--out` and is moved into place, so a reader finds a whole verdict or
none. An `--out` that names one of the inputs, or that exists and is not a
regular file, is refused before anything is removed. A symlink is refused
even when it points to a regular file, so neither the link nor its target is
touched. An input that is not a regular file, such as a FIFO, a pipe or a
directory, is refused without being read, since a read of a FIFO nobody
writes to would never return; an input that is a link to a regular file is
read as that file. An internal error is a refusal too, with its traceback on
stderr. A non-finite number is refused too: a bare `NaN`, `Infinity` or
`-Infinity` in an input file makes it not parseable JSON, named by file, and
`check()` refuses a NaN or infinite float anywhere in a record's fields, a
selector's values, `any_of`, the target's enums or the task's vocabulary, since
NaN equals nothing, itself included, and would be scored wrongly.

## The target pack

- **Read by:** `rubrica calibrate --pack DIR`, through `pack.load_pack`;
  `rubrica calibrate --run`, which loads the run's copy the same way;
  `intake --pack DIR`, through `pack.read_pack_target`;
  `rb-reconcile-capabilities` and `rb-score`, which read only the run's copy of
  `target.json` (`00-pack/target.json`), for the names and roles of its
  artifact types; `rb-instantiate`, which reads the same copy for an artifact
  scenario, for the input types its seed holds and the output types and values
  its task and references use; `rb-challenge`, which reads it for an artifact
  instance, for the output types and values a correct output is made of
- **Written by:** a person. No stage writes it.
- **Path:** anywhere outside a run; a run's copy is `00-pack/`

One directory that holds everything specific to one target: its target
document and the code that writes and reads its files. `calibrate` uses the
pack to turn a record graph into the files the target writes, and to turn
those files back into a record graph.

| File | Needed | What it holds |
|---|---|---|
| `target.json` | yes | The target document (`rubrica-target/v1`), described under the verifier's inputs above. |
| `parse_output.py` | yes | `parse(files, seed)`: the files of one run to a record graph (`rubrica-graph/v1`). |
| `render_output.py` | yes | `render(graph, seed)`: a record graph to files. `new_id(graph, record, seed)`: an id for a new record. That is an id that no record of `graph` has, except for a record type the target allows only once: then it is the one id such a record can have, and a probe refuses it when `graph` has that record already. |
| `render_echo.py` | no | `echo(seed)`: the record graph of a run that restates its seed and plans nothing. |
| `render_input.py` | no | `render_input(seed)`: the seed to one case's input, `{"fields": {name: text}, "files": {path: text}}`. Its rules are below the table. |
| `context/` | no | A folder of fixed files, for example notes that an agent reads. No pack function reads them, and `load_pack` does not hash them. `intake` copies them, and the rules for them are under `intake --pack` below. |

`files` maps each POSIX relative path to its text, and `render` returns the
same shape. `parse` must not read the disk: `files` is all it may use.
`seed` is the task's `seed.json`. `record`, in `new_id`, is a draft of the
new record: its `type` and its `fields`, with no id yet. `calibrate` gives
each call its own copy of every argument, so a function that changes what it
is given changes nothing that another call reads. It also copies what each
call returns. `render_input` is guarded the same way. No probe calls it, but
`emit --format aeh` does, once for each case it writes.

Each function must return the type its row names. `parse` and `echo` return
a record graph, a JSON object. `render` returns its files, an object whose
keys and values are strings. `new_id` returns a string. `render_input`
returns an object with the keys `fields` and `files` and no other, each an
object whose keys and values are strings. What a graph holds is the
verifier's to check.

`render_input` gives one case's input. Its `fields` fill the case's
`input.yaml`, and each of its `files` is written into the case folder, at its
path relative to the agent's workspace root. `pack.input_problems` checks the
result and names each field or path at fault:

- A field name is an ASCII letter or `_`, then ASCII letters, digits and `_`.
- A file path is POSIX and relative, with no empty, `.` or `..` segment, no
  backslash and no NUL, so it stays inside the case folder.
- The first segment of a path is not a name the harness reads in a case
  folder: `input.yaml`, `input.yml`, `input.json`, `answers.yaml` or
  `annotations.yaml`.
- No two paths collide. A file does not have the path of another file or of
  a context file, whose path in a case is its name without the leading
  `context/`. No path is a folder of another either: a file `notes` and the
  context file `context/notes/area-guide.txt` collide.

Paths and these names are compared with case ignored, since macOS takes two
names that differ only in case as one: `Input.yaml` is refused, and so is
`Brief.md` next to `brief.md`. A path can be built from the seed's data, so a
broken rule is not a pack error.

**A defect is a pack error or a finding by its kind, not by its value.** A
kind of defect that a correct pack can show for some task is a finding, exit
1, whatever the value. A kind that no correct pack shows for any task is a
`PackError`: `calibrate` exits 2, writes no verdict, and names the module
that defines the function. No repair of the task can fix it. These are the
pack errors:

- A result of a type its function's contract does not allow. A `new_id` that
  returns a list gives `<pack>/render_output.py: new_id() returned a value of
  type list, not an id (a string)`.
- A result that holds, anywhere inside it, a value that JSON data cannot
  hold, such as a set, bytes, a generator, `pandas.NA` or a key that is not a
  string. A `parse` that puts a set in a record's fields gives
  `<pack>/parse_output.py: parse() returned a value of type set at
  records[0].fields.s, not a JSON value`. A NaN, an infinity and a tuple are
  not refused: task data can hold a NaN, and a JSON writer writes a tuple as
  a list.
- A result that holds itself, such as a list inside itself.
- A result of JSON types whose own copy fails for a reason other than its
  depth, such as a dict subclass whose `__deepcopy__` raises. It gives
  `<pack>/parse_output.py: parse() returned a value that could not be copied:
  TypeError: ...`.
- A pack function that raises `ModuleNotFoundError` for `yaml` or for a module
  the pack itself imports: a library the pack needs is not installed where
  `calibrate` runs. A `parse` that runs `import yaml` there gives
  `<pack>/parse_output.py: parse() raised ModuleNotFoundError: No module named
  'yaml'; install the packs extra: pip install 'rubrica[packs]'`. The advice is
  for `yaml` alone, as at import. A module the pack itself imports is one that
  an `import` or `from ... import` statement in one of its modules names, with
  each parent package (`Pack.imports`). `yaml` is checked apart from those, so
  it counts however it is imported, `importlib.import_module` included. Two
  kinds of missing library other than `yaml` are not caught here and are
  findings instead, on every task: one the pack imports only through
  `importlib.import_module` with a fixed name, and one that a library the pack
  imports needs in turn. Import the first with an import statement, so that it
  stops the run.

No task file is read into one of these values, so only the pack's code can
make one, and no repair of a task file installs a library. Every other defect
is a finding:

- A pack function that raises anything else. A correct `render` can raise on
  a value that a probe wrote, as one that writes a number field with `int()`
  did on a string. A raise is any exception, `SystemExit` and
  `asyncio.CancelledError` included, and an `ImportError` that is not a
  `ModuleNotFoundError`, such as a name a module lacks. So is a
  `ModuleNotFoundError` for any other module. A repair of the task can fix one
  that `importlib.import_module` looks up by a name built from the task. It
  cannot fix the two cases the list above names. Only `KeyboardInterrupt` is let
  through, so Ctrl-C still stops the run.
- A graph of the right type that the verifier refuses, an empty `{}`
  included. A correct `echo` that copies a `NaN` from `seed.json` into a field
  returns one.
- A result nested too deeply to copy, since a seed nested too deeply can cause
  one: `the pack's echo returned a value that could not be copied:
  RecursionError: ...`.
- An argument that cannot be copied. The function did not run, so the finding
  names the argument, the function it was for, and where the value came from
  when that is always the same. A seed nested too deeply gives `the seed from
  seed.json could not be copied to pass to the pack's render: RecursionError:
  ...`, against `seed.json`. A graph that a probe built from a value the pack
  made, and that is too deep for the next call's copy, gives `the graph could
  not be copied to pass to the pack's render: ...`.
- A probe that cannot be built, such as one for which `new_id` gives an id
  that the graph already has. A correct `new_id` gives one for a record that
  the target allows only once, such as a summary, when the graph has that
  record. The probe refuses the id, and it builds its edit another way when
  it can.

`render` must follow two rules:

- **It derives every value that mirrors a record's id from the id and the
  seed, never from `fields`.** A file name is the usual example. A probe can
  copy a record under a new id, and the copy must then render with its own id
  everywhere.
- **It computes summary values from the graph,** such as a count of records.
  A probe can add or drop records, and a summary value copied from a record
  would then be stale. A stale count costs a validity penalty, so the probe
  would score low for the wrong reason.

The order of the records in `parse`'s output matters, because some probes
pick a record by its place in that order. `mute` keeps the first record of the
main type. A probe that makes a new record copies the fields of the first
record of that type. A probe that takes records out of a selection takes the
last selected record first. So a pack's `parse` should list the records in a
canonical order: for example, the most typical record of the main type first.

An artifact type in `target.json` may have a `role`: `output` or `input`. A
type without a `role` is an output type, so a pack written before roles
existed loads unchanged. The `main_type` must be an output type. The verifier
ignores `role`, `records` and `values`, since a target's keys are open, so
`load_pack` checks them itself.

- An **output type** is what the target writes. It takes the keys described
  under the verifier's inputs above. It may also take `values`: a map from a
  field to the values that field allows. Each list has at least one value, and
  each value is a string, a finite number, a boolean or null, with no value
  twice (`true` and `1` are two values). `values` is for grounding only: it
  states the values a task may use for a field whose values cost no validity,
  such as a field the parser derives from a file name. It changes no score. A
  field may be in `enums` or in `values`, not in both. An output type has no
  `records`.
- An **input type** is what a seed holds. Its `records` maps at least one seed
  collection to the fields of its records, as `{"required": [...],
  "optional": [...]}` and no other key; `optional` may be left out, and is then
  empty. An input type has none of the output keys (`required_fields`, `enums`,
  `vocabulary_fields`, `list_fields` and `values`). Two input types may not
  declare the same collection.

Part of the toy pack's `artifact_types`, for example:

```json
"item": {
  "role": "output",
  "required_fields": ["name", "kind"],
  "enums": {"kind": ["build", "study"]},
  "values": {"extra": [true, false]}
},
"brief": {
  "role": "input",
  "records": {"run": {"required": ["title"]}, "areas": {"required": ["name"]}}
}
```

`single_valued_edges` is an optional key of `target.json`: a list of the edge
kinds of which a record has at most one. The verifier ignores the key, since a
target's keys are open. When a probe adds an edge of such a kind, it first
removes the record's existing edge of that kind. Without that, the probe
would describe a plan that the target's format cannot write.

`load_pack` refuses a pack with a `PackError` that names the file at fault:
a directory it cannot read, a required file that is missing, a pack file that
is not a regular file (a FIFO, a directory or a device), a `target.json`
that is not JSON or is nested too deeply to parse, that nests too deep for
the checks to walk (`target.json nests deeper than the checks can read`), or
that the verifier's `target_problems` refuses, a `single_valued_edges` that is
not a list of edge kinds, a `role`, `records` or
`values` that breaks a rule above (`pack.target_extension_problems`), a module
that raises when it is imported or is nested too deeply to compile, or a module
that lacks one of its functions. `calibrate` exits 2 on each of them. A raise at
import counts the same exceptions as a raise in a pack function: every one but
`KeyboardInterrupt`. But a raise at import is a `PackError`, while a raise in
a pack function is a finding, unless it is a `ModuleNotFoundError` for `yaml` or
for a module the pack itself imports. A pack file that is not a regular file is
refused before it is read or imported, and it is never opened for a blocking
read, so a FIFO that no process writes to cannot hang the command.
`pack.read_pack_target` makes the same checks on the directory and on
`target.json`, and returns the target. It imports no module, so it runs none of
the pack's code.

`intake --pack DIR` copies a pack into the run as `00-pack/`, so a run holds
the exact pack it was built with. It checks the pack first with
`pack.read_pack_target`, so it runs no pack code, and it refuses a directory
that holds any entry other than the files in the table, a `context/` folder, a
`__pycache__` and a `.DS_Store`, and a pack file that is not a regular file. It
copies only those files, and each file under `context/`: it reads each one with
`pack.read_pack_file`, the reader `load_pack` uses, and writes its bytes, not
its mode or its times. So no pack file is opened for a blocking read, and a
file that stops being a regular file after the check is refused too. It
records the sha256 of each copy in the manifest's
[`pack` field](#the-manifests-pack-field). Code that checks a run reads only the
copy's `target.json`, as JSON, and holds it to the checks `read_pack_target`
makes (`pack.target_problems`).

`intake` copies every file under `context/`, at any depth, and records each one
by its path in the pack, `context/<path>`. A name is `context/` and then one or
more segments joined by `/`. A segment is made of ASCII letters, digits, `.`,
`_` and `-`, and is not `.`, `..` or `__pycache__`. Each case holds a context
file at its name without `context/`, so the first segment after `context/` is
not a name the harness reads in a case folder: `input.yaml`, `input.yml`,
`input.json`, `answers.yaml` or `annotations.yaml`, with case ignored, so
`context/Input.yaml` is refused too (`pack.context_name_problem`).
`intake` skips each `__pycache__` under `context/`, and each `.DS_Store`, which
macOS Finder writes into a folder it shows, as it does at the top of the pack
(`pack.SKIPPED_NAMES`): it neither copies nor records them, and `check-refs`
does not call them unrecorded in the run's copy. It copies no empty folder. It
refuses the pack, exit 2, naming the entry, when `context/` is a link or is not
a folder, or when under it there is a link (a link can name a file outside the
pack), an entry that is neither a folder nor a regular file, a name that breaks
the rule, more than 256 files (`pack.CONTEXT_MAX_FILES`), or a file over
1,048,576 bytes (`pack.CONTEXT_MAX_BYTES`). It checks each entry without
opening it, so a FIFO cannot hang it. A calibration verdict records no context
file: no pack function reads one, so no score depends on it, and a change to
one leaves each verdict current.

A pack is code, and `load_pack` runs it in the caller's process, with the
caller's rights. Each module is imported under a name unique to its file's
path, and nothing is added to `sys.path`. So two packs never share a module,
and a pack's modules cannot import each other. A module's own imports come
from the environment that runs `calibrate`: a parser that imports a YAML
library needs it installed there. PyYAML is rubrica's `packs` extra
(`pip install 'rubrica[packs]'`). A module that imports `yaml` where it is not
installed is a `PackError`, and the message says to install that extra. So is
a pack function that imports `yaml` only when it is called: the pack loads,
and the run stops with exit 2 when `calibrate` first calls the function.

## `calibration`

- **Schema:** `src/rubrica/schema/calibration-0.1.json`
- **Written by:** `rubrica calibrate` (code). `--run` mode is the `calibrate`
  stage, and it writes one per active artifact instance of a run. `--task-dir`
  mode writes one for the task directory it names.
- **Read by:** `check-refs`, in a run (see below); `validate --stage
  calibrate`; `gate-brief --gate 3`.
- **Path:** in a run, `05-calibration/<scenario-id>.json`
  (`RunPaths.calibration`). In `--task-dir` mode, `<task-dir>/calibration.json`
  by default, or the file `--out` names.

The verdict of the mechanical gate on one artifact task. The gate scores the
task's two reference plans and a set of probes with the artifact verifier,
and it holds each score to a fixed threshold. Its keys:

- `schema_version`: `"0.1"`.
- `task_id`: the task's `task_id`. It is null only when the task has no
  non-empty string id, which the verifier refuses.
- `outcome_class`: `success`, `underspecified` or `exempt`. In a run it comes
  from the scenario's cells (see below). In `--task-dir` mode it comes from
  `--outcome-class`.
- `thresholds`: the limits below, as numbers.
- `probes`: one entry per probe, in a fixed order: `reference_a`,
  `reference_b`, `empty`, `mute`, `echo`, `fabricate`, then one `wrong_<id>`
  per required assertion, in the task's order. Each entry has `name`, `role`,
  `assertion` (set only for a `wrong` probe), `built`, `reason`, `score` and
  its three terms `completion`, `validity` and `facts`, `failed_required` and
  `held_forbidden`. A probe that was skipped or not built has `built: false`,
  a `reason`, and null numbers.
- `checks`: one entry per threshold rule, in probe order. Each has `check`
  (for example `mute <= 0.50`), `ok`, and `detail`, the score or scores it
  compared.
- `ok`: true exactly when the gate has no findings.

Three more keys are optional. A verdict in a run, at
`05-calibration/<scenario-id>.json`, has all three: `--run` mode always writes
them. A verdict that `--task-dir` mode writes has none of them.

- `scenario_id`: the scenario whose instance the verdict checks. The verdict's
  file name is this id.
- `inputs`: every file the verdict was computed from. Each key is a
  run-relative POSIX path, and each value is the lowercase sha256 hex of that
  file's bytes. The files are the four instance files in
  `04-instances/<scenario-id>/` (`task.json`, `seed.json`, `reference_a.json`
  and `reference_b.json`), and every file that the manifest's `pack.files`
  lists, in `00-pack/`, but a `context/` file, which no pack function reads
  ([the target pack](#the-target-pack)). Each file is read once, and the
  bytes that are hashed are the bytes that were parsed. A pack file's hash is
  of the bytes that `load_pack` parsed or ran (`Pack.digests`). So the hashes
  show whether the files on disk are still the ones the verdict is about.
- `findings`: the gate's findings, in its order. Each has `file`, the instance
  file that a repair would change (one of the four above), and `message`, what
  is wrong. It is empty exactly when `ok` is true.

In a run, `outcome_class` comes from the cells the scenario names
(`refs.scenario_outcome_class`): `exempt` when every cell is exempt,
`underspecified` when any cell is underspecified, and `success` otherwise. A
cell that cannot be resolved counts as `success`.

When the verifier refuses the task or either reference, the verdict has no
probes and no checks, and `ok` is false. The verdict is the same when one of
them holds a value nested too deeply for the verifier to check. Every probe
is scored with the task, and the verifier cannot score a reference it
refuses. `mute`, `fabricate` and each `wrong_<id>` are built from
`reference_a`. `empty` and `echo` are built from no reference, but they are
not scored on their own either. The task fails in each case.

**It is the `calibrate` stage's kind in `validate.STAGE_ARTIFACTS`.**
`validate --stage calibrate` asks for one verdict for each active artifact
instance (defined below), at `05-calibration/<scenario-id>.json`, and holds each
to the schema. A missing verdict is a finding on the path where it belongs. A
run with no active artifact instance, as every tool run is, owes no verdict, so
the gate is clean there. The verdict of a rejected scenario is not asked for.

**What `check-refs` checks in `05-calibration/`** (`refs.check_calibration`).
While `05-calibration/` does not exist, `calibrate --run` has not run, and no
verdict is asked for. Once it exists, each active artifact instance must have
a verdict that is current and passing. An active artifact instance is the
instance directory of a scenario with status `active` whose capabilities are
all artifact-bound: the instances `calibrate --run` writes a verdict for. Each
finding names the file whose writer can fix it.

- A verdict that is missing, malformed or out of date is a finding on its own
  path, `05-calibration/<scenario-id>.json`. Re-running `rubrica calibrate
  --run` fixes it.
  - Malformed: the file does not parse or is not an object; `scenario_id` is
    not the file's name; the keys of `inputs` are not the files below, or a
    value is not a sha256; `ok` is not a boolean; `findings` is not an array
    of entries that each have a `file` from the four instance files and a
    non-empty `message`; `ok` is true with findings, or false without any; or
    `outcome_class` is not one of the three. A missing `scenario_id`, `inputs`
    or `findings` is malformed too, since `--run` mode always writes them.
  - Out of date: a file in `inputs` has another sha256 on disk now, or is
    gone; or the scenario's cells now give another outcome class than the
    verdict's. The files `inputs` must name are the four instance files and
    each file that the manifest's `pack.files` lists. `check-refs` hashes only
    those paths. It never opens a path that a verdict names. When the
    manifest has no well-formed `pack` record, the pack files are not
    compared, and the finding on the manifest says why.
- A current verdict with `ok: false` is one finding per entry in its
  `findings`, on `04-instances/<scenario-id>/<file>`: the file the gate
  blamed, which `rb-instantiate` repairs. Each finding is one line: every run
  of whitespace in the recorded message, newlines included, becomes one space.
  The verdict keeps the message as it was. The out-of-date check comes first,
  so a verdict that is both out of date and failing gives only the finding on
  the verdict. So a re-dispatched instance is never told to repair what its
  old verdict said: its own `check-refs` reads only the findings under its
  instance directory.
- A verdict whose file name is the id of no scenario, or of a tool or system
  scenario, is a finding on it.
- The verdict of a rejected scenario is not checked, except that it must
  parse (below). The stage never removes a verdict, and a rejected scenario's
  last one is the evidence for its rejection.

Two rules hold whether or not `05-calibration/` exists. A scenario rejected
with `failed_calibration` must be an artifact scenario whose verdict has
`ok: false`. Otherwise it is a finding on `02-scenarios.json`, at
`/scenarios/<i>/rejected_reason`. That verdict need not be current: it is
the evidence the rejection cites. A scenario rejected with `task_defect` must
be an artifact scenario with a `task_defect` ruling that stands in
[`07-rulings.json`](#rulings): one in force that no passed fix of the task
answered. Otherwise it is a
finding at the same pointer: "scenario SID is rejected as task_defect, but
07-rulings.json has no task_defect ruling in force for it; that reason records
a gate-4 ruling", or "... in force for it since its fix; ..." when the task's
fix passed, or, for a scenario that is not artifact-bound, "... but it is
not an artifact scenario; ...". A task whose fix record under
[`07-fixes/`](artifacts.md#07-fixes) is not one gets no finding here: that
record is named. `07-rulings.json` and `07-fixes/` are read for this rule only
when a scenario is rejected with `task_defect`, and a rulings file that is not a
rulings document is exit 2 then.

A verdict that does not parse is a finding on it, and every other check still
runs: `check_readable`, which stops every other check, does not read
`05-calibration/`. For an active artifact instance's verdict, that finding is
the malformed one above, and re-running `rubrica calibrate --run` fixes it.
Any other verdict that does not parse gets a finding that says calibrate writes
a verdict only for an active artifact scenario that has an instance folder.
`calibrate` writes the verdict of an active artifact scenario whose instance
folder is missing again on its first run after `rb-instantiate` writes that
folder. It never
writes a stray verdict or the last verdict of a scenario that is no longer
active, and it never removes one, so a person removes or restores such a file.
A verdict or a `05-calibration/` that cannot be read (`chmod 000`) is exit 2.

The probes and their thresholds:

| Probe | Built from | Must score |
|---|---|---|
| `reference_a`, `reference_b` | the task's two reference plans | 1.0 each |
| `empty` | no files at all | ≤ 0.25 |
| `mute` | the first main record of `reference_a` and every record of another type, each cut down to its required fields, with list fields emptied and every edge removed | ≤ 0.50 |
| `echo` | the pack's `echo(seed)`. It is not run for an `exempt` task, where one main record can be correct, or for a pack with no `render_echo.py`. | ≤ 0.35 |
| `fabricate` | `reference_a` with every forbidden assertion made true. Where every link to the existing records would make a cycle, the link goes to a new record instead. | ≤ 0.35, and ≤ `mute` |
| `wrong_<id>` | `reference_a` with the required assertion `<id>` made false | < 1.0, one probe per required assertion |

The thresholds are fixed. They are not tuned per task. "Scores 1.0" means
within `1e-9` of 1.0 (`calibrate.TOLERANCE`).

Every probe is read through the pack's parser before it is scored, so every
probe also tests that parser. `empty` is only parsed: it is the parser's
reading of no files. Every other probe is rendered with the pack and then
parsed back. `mute`, `fabricate` and each `wrong_<id>` start from
`reference_a` after one such round trip, which is the form a real output has.
A reference whose round trip changes its records or its edges is a finding.
Records are matched by id, and their `file` and their order are ignored.

Each kind of assertion has one method that makes it false. Each kind but
`differ` also has one that makes it true. To make an assertion false, the
method tries its candidate edits in a fixed order. It keeps the candidate that
is false after the round trip and scores highest, so the probe fails as few
other facts as possible. No edit adds an edge that makes a cycle over the
target's `acyclic_edges`: a cycle sets validity to 0, so the probe would score
low and test no assertion. Each probe's `validity` is in the verdict, so a
reader can see a probe that scores low partly because of a validity penalty.

A probe must have the effect it was built for, after the parse. A `wrong_<id>`
that does not make `<id>` false is a finding, and so is a `fabricate` that
does not make every forbidden assertion true. A probe that cannot be built is
a finding with its reason, and it is not scored. The findings under
[The target pack](#the-target-pack) say what can stop one. A probe whose
graph holds a value nested too deeply to copy or check is a finding too. An
`echo` graph that the verifier refuses is checked before it is rendered: each
problem is a finding, and its message names the pack's echo in
`render_echo.py` and the verifier's problem. A skipped probe is not a finding.
When `reference_a` does not come back through the pack, `mute`, `fabricate`
and every `wrong_<id>` are not built. They add no finding of their own,
because `reference_a`'s finding already says why.

**A task needs forbidden assertions whose weights can pull `fabricate` down
to its limit.** Without them, `fabricate` is `reference_a` itself, and it
scores 1.0. Every forbidden assertion holds on `fabricate`. When the edits
break no required fact and cost no validity, its score is 1 minus the total
weight of the forbidden assertions, and never below 0. So that weight must be
at least 0.65 for `fabricate` to reach 0.35. It must be at least 1 for
`fabricate` to reach 0, which `fabricate ≤ mute` needs when `mute` scores 0.

A finding blames the file a repair would change. A reference that scores below
1.0, that the verifier refuses, or that the round trip changes blames its own
file, `reference_a.json` or `reference_b.json`. So does a reference probe
whose graph is too deep to copy or check, or for which an argument other than
the seed cannot be copied. A seed that cannot be copied blames `seed.json`. So
does every finding from building `echo`, such as a refused `echo` graph or a
failed copy of it: `echo` has only one input, the seed. Every other finding
blames `task.json`.

## The agent-eval-harness dataset

- **Written by:** `emit --format aeh`, run as `rb-emit` (the code is in
  `emit_aeh.py`)
- **Read by:** agent-eval-harness; `check-refs`, which holds the dataset to its
  `index.json` and to the run it was emitted from; `aeh-profile`, which lists
  the case folders for the harness profile it writes
- **Path:** `06-dataset/`

The artifact scenarios' tests, as one agent-eval-harness dataset. It holds a
case for each active artifact scenario whose instance has an `accept` verdict
and a current, passing calibration verdict. emit builds every case in memory,
writes the dataset into a staging folder in the run, and only then replaces
`06-dataset/` with it: the old `06-dataset/` is renamed aside, the staging
folder is renamed in, and only then is the old copy removed. So a case that no
longer qualifies is gone, and a write or a rename that fails part way leaves the
old dataset as it was, with one exception. When the staging folder cannot be
renamed in, the old copy is renamed back, and when that rename fails too, the
old dataset stays at the aside path: emit exits 2, and its error names that
path and says to move it back to `06-dataset` by hand. When no case qualifies,
emit removes `06-dataset/`. The same inputs give the same bytes.

```
06-dataset/
  cases/<scenario_id>/
    input.yaml            render_input's fields, name to text
    <path>                each of render_input's files, at its path
    <name>                each context file of the pack, at its path without context/
    annotations.yaml      what rubrica records about the case, below
  judge/
    rubrica_judge.py      from the suite template folder
    verify_artifacts.py   from the suite template folder
    parse_output.py       the run's pack file, byte for byte
    target.json           the run's pack file, byte for byte
  groups.json
  index.json
```

`render_input` (under [The target pack](#the-target-pack)) gets the
instance's `seed.json` and gives the case's input. Its result must keep the
rules listed there. A result that breaks one is a finding on `seed.json`, and
the case is not written. The judge files come from the folder
`RUBRICA_SUITE_DIR` names, or from the installed package data when it is
unset. `check-refs` holds the dataset's `rubrica_judge.py` and
`verify_artifacts.py` to the files in that same folder, so a dataset that
another version of Rubrica emitted is named, and emit writes it again.

The harness calls `judge(outputs=record)` in `rubrica_judge.py` for each case
and reads the `(score, rationale)` pair it returns. Run as a script,
`rubrica_judge.py --replay REQUEST --out RESULT` scores many outputs in one
process, as `smoke` runs it. Each item it scores gets the same score and
rationale, and a `breakdown` beside them: the one the verifier gives when
asked for one (under
[The artifact verifier's inputs](#the-artifact-verifiers-inputs)), where the
score came from. A declared file that is not text scores 0.0 before anything
is parsed, so its breakdown has `complete` false, one `incomplete` reason
that names the file, and no penalty and no assertion. An item the judge
cannot score gets an `error` instead, and the other items are still scored.

`input.yaml` and `annotations.yaml` are written as JSON text, which YAML reads
too, so the harness loads them with a YAML loader and gets the same values. A
value that YAML cannot read back the same way -- a lone surrogate, a key too
long for a YAML loader, NaN or Infinity -- is a finding on the file it came
from, and the case is not written; the other cases are. A value in
`render_input`'s fields comes from the seed. A probe name is a key of
`calibration.scores`, and a wrong probe is named `wrong_<id>` after one of the
task's required assertions, so a probe name too long for a key is a finding on
`task.json` at that assertion's id. Any other probe name comes from the
calibration verdict. The manifest's `run_id` and the scenario's
`capability_refs` are the exception: only their schemas keep them short and
plain, and emit does not check them on their own. So a hand edit that breaks
one of those schemas -- a lone surrogate in `run_id`, or a key in a
`capability_refs` entry too long for a YAML loader -- is a finding on the
instance folder, `04-instances/<scenario_id>/`, and not on the file it came
from.

`annotations.yaml` holds one key, `rubrica`. Its keys, and the schema that
checks them, are under [`dataset-annotations`](#dataset-annotations).

`groups.json` is `{"schema_version": "0.1", "cases": {scenario_id:
{"capability_refs": [...]}}}`, so the harness can group its results by
capability. `index.json` is `{"schema_version": "0.1", "files": {path:
sha256}, "built_from": {"pack": {name: sha256}, "calibration": {scenario_id:
sha256}}}`. `files` holds the sha256 of each file emit wrote, by its path
under `06-dataset/`. It lists every file but itself, and no other. A
`__pycache__` folder and a `.DS_Store` file are not files of the dataset: the
harness writes `judge/__pycache__/` when it imports the judge, so `check-refs`
skips both at any depth. `built_from` records what the dataset was built from:
`pack` is a copy of the manifest's
[`pack.files`](#the-manifests-pack-field) when emit ran, and `calibration`
the sha256 of each written case's calibration verdict under
`05-calibration/`. `check-refs` compares both with the run as it is now, so a
dataset that a `repack` or a new calibration made stale is named, a change to
a context file or to `render_input.py` too.

## `dataset-annotations`

- **Schema:** `src/rubrica/schema/dataset-annotations-0.1.json`
- **Written by:** `emit --format aeh`, run as `rb-emit` (the code is in
  `emit_aeh.py`)
- **Read by:** the shipped judge, `judge/rubrica_judge.py`, which the harness
  hands each case's annotations; `check-refs`, which compares the task and the
  seed with the instance's files
- **Path:** `06-dataset/cases/<scenario_id>/annotations.yaml`

The contract of one case of [the agent-eval-harness
dataset](#the-agent-eval-harness-dataset). emit writes it as JSON text, which
YAML reads too, so `validate --stage emit` reads it as JSON. The file holds one
key, `rubrica`. The harness reads a short top-level string that names a file
under the dataset as that file, and it never reads a nested value that way, so
the contract sits one level down. The keys under `rubrica`:

| Key | What it holds |
|---|---|
| `contract` | Always the string `rubrica-aeh/v1`. |
| `run_id` | The manifest's `run_id`. |
| `scenario_id` | The scenario's id. |
| `capability_refs` | The scenario's `capability_refs`, as listed in `02-scenarios.json`. |
| `task` | The instance's `task.json`, as it is. |
| `seed` | The instance's `seed.json`, as it is. |
| `calibration` | `{"scores": {probe: score}}`: each probe's score in the calibration verdict under `05-calibration/`, or `null` for a probe with no score. |
| `challenge` | `{"verdict": "accept"}`: the `verdict` of the instance's challenge verdict under `05-verdicts/`. emit writes a case only for an `accept`. |

The shipped judge reads only `task` and `seed`. The other keys are the case's
provenance: where it came from, and the calibration and challenge verdicts it
passed.

The task and the seed are held to the `artifact-task` and `seed` schemas, as
the instance's own files are. `check-refs` names a case whose task or seed is
not the instance's file as it is now.

`validate --stage emit` asks for this file in every case folder, and for
`tests/expected.json` (`suite-expected`) in every package. Each output format
carries one binding kind, so a run that has either output owes none of the
other. A run with neither gets one finding for each kind.

## `report`

- **Schema:** `src/rubrica/schema/report-0.1.json`
- **Written by:** `smoke` (code)
- **Read by:** `check-refs` (cross-checked against `manifest.json`'s `run_id`
  and the emitted suite); otherwise the terminal artifact — nothing downstream
  reads it
- **Path:** `07-report.json`

The result of running the emitted suite against three agent roles — a
`weak_baseline` that should fail nearly everything, the `under_test` agent,
and an `oracle` handed the reference answer that should pass nearly
everything — with one `tasks[]` entry per emitted scenario and a `summary`
rolling up `mean_reward_by_role`. `tasks[]` requires at least one entry: an
empty report would otherwise validate cleanly and describe a suite nobody ran.

Fields worth knowing: `verdict` — `healthy` (a real spread), `degenerate_
trivial` (the weak baseline passes too much, indicting the suite), `broken_
labels` (the oracle fails too much, indicting the labels or the verifier —
never the agent under test — and outranking `degenerate_trivial` when both
could apply), or `inconclusive` (too few scoreable tasks to say anything).

## `replay`

- **Schema:** `src/rubrica/schema/replay-0.1.json`
- **Written by:** `smoke` (code), on a run whose `06-dataset/` has a case
- **Read by:** `check-refs` (cross-checked against `06-dataset/`); otherwise
  nothing downstream reads it
- **Path:** `07-replay.json`

The proof that the judge `06-dataset/` ships scores as Rubrica does. For each
case, smoke runs calibrate again on the instance and renders each probe it
scored, the two references among them, into the files an agent would write.
Then the shipped judge scores those files, in a child process (`rubrica smoke`
in [`cli.md`](cli.md#rubrica-smoke) says how it runs). Each probe gets three
scores:

- `calibrated`, the score in the calibration verdict;
- `rescored`, the score Rubrica's own scorer gives after one more render and
  parse;
- `judged`, the score the shipped judge gives.

`rescored` or `judged` is null when that step gave no score. A probe is `ok`
when all three are numbers, `rescored` is within calibrate's tolerance of
`calibrated`, and `judged` is within it of `rescored`. The top `ok` is true when
every probe is `ok`. Scores are not held to [0, 1]: a shipped judge that
scores outside that range is a finding, and the file that records it must
still validate.

Fields: `run_id`, from `manifest.json`; `dataset_index_sha256`, the SHA-256 of
`06-dataset/index.json` when the replay ran, or null when there was none; and
`cases[]`, one entry for each case that was replayed, each with its
`scenario_id` and a `probes[]` of `{name, calibrated, rescored, judged, ok}`.
`cases[]` requires at least one entry, so when no case can be replayed, smoke
writes no file, and removes one an earlier smoke wrote. A case whose
calibration verdict is not current makes `06-dataset/` out of date, and smoke
then replays no case: it gives `check-refs`' findings on the dataset, which say
to emit again.

`validate --stage smoke` asks for `report` when `06-suite/` has a package, and
for `replay` when `06-dataset/` has a case. A run with only tool scenarios owes
only `07-report.json`, a run with only artifact scenarios owes only
`07-replay.json`, and a run with both owes both, even one that smoke ran
without `--agents`, on its dataset only. A run with neither gets one finding
for each kind. Once a trial is stored, it asks for [`trials`](#trials) and
[`trial`](#trial) as well.

When the file exists, `check-refs` reports:

- a case under `06-dataset/cases/` that has no entry: `the replay for SID was
  never run`;
- a probe whose `ok` does not match its three scores;
- a top `ok` that does not match its probes;
- a `dataset_index_sha256` that is not the hash of the current
  `06-dataset/index.json`: `the replay predates the current 06-dataset; run
  rubrica smoke again`;
- each probe whose `ok` is not true, at its `ok`: `the replay of SID's probe
  PROBE is not ok: the shipped judge or the pack's round trip disagrees with
  Rubrica's scorer; fix it, then run rubrica smoke again`. smoke writes an
  honest `ok: false`, and the file is a finding until the judge or the pack is
  fixed and smoke runs again: a replay that is not ok never passes.

## `trial`

- **Schema:** `src/rubrica/schema/trial-0.1.json`
- **Written by:** `smoke` (code), when it imports agent-eval-harness run
  folders (the code is in `harness_runs.py`)
- **Read by:** `smoke`, which scores each stored trial into
  [`trials`](#trials); `check-refs`, which names a stored trial that no longer
  matches its case's files or its own stored files
- **Path:** `07-trials/<trial_id>/<scenario_id>/trial.json`

The record of one trial: one case of `06-dataset/` as one harness run folder
ran it. An operator runs agents on the dataset with agent-eval-harness, and
each harness run writes a run folder: `run_result.json`, with an entry in
`per_case` for each case it ran; `collection.json`, with the number of files
the harness collected under each declared output of each case; and
`cases/<case_id>/`, with the case's copy of `input.yaml` and the files the
agent wrote. The case id is the dataset case's folder name. smoke copies each
case it imports into the run:

```
07-trials/
  <trial_id>/              the harness run folder's name, which is its run id
    <scenario_id>/         the case, cases/<scenario_id>/ in the run folder
      trial.json           this record
      files/
        <path>             each file the judge is given, at its path in the case folder
```

A run folder is a folder with a regular `run_result.json` and a `cases/`
folder. smoke is given paths, and takes a path that is a run folder alone, and
otherwise the run folders directly inside it, by name. One harness run runs a
case once at most, and each repeat of a case is a run folder of its own, so a
trial's id is its run folder's name. Exit 2, before anything is written: a path
with no run folder; a run folder name that is not a safe path segment; two run
folders whose names are one trial id (names that differ only in case are one
folder on a case-insensitive disk); a `run_result.json` or
`collection.json` that is missing, is not JSON, or has the wrong shape; and a
file of the run folder that smoke cannot read, one whose path is longer than
the disk opens included, which the line names.

The files are the ones the harness gives a function judge as its `files`
record, copied byte for byte. For each declared output path that
`collection.json` lists for the case, in its order, every regular file under
it, in sorted order; then every regular file under `_modified/`, except a path
that starts with `.work`, `subagents` or `hooks`, which the harness prunes. A
link is skipped and never followed, and so is a FIFO. The harness copies a
declared output that is one file into a folder of that name, so an output
`report.md` is stored as `report.md/report.md`, the path the judge sees.

A case folder in a run folder that is not imported:

- a folder that is not a case of `06-dataset/`, that `run_result.json` does
  not list, or that is a link, is skipped. One note on stderr per run folder
  names them. A link is not read: what it points at is not the run folder's,
  as for a `_modified/` that is a link.
- a case with no `input.yaml` (the harness did not run it), and a case whose
  `input.yaml` is not byte for byte the dataset case's, are findings on
  `07-trials/<trial_id>/<scenario_id>`, which say to run the case again and
  import it. The harness can stop a case before the agent runs, when a hook
  fails, say, and the target pack's files can be the cause. So the first also
  says to fix the pack with `rubrica repack` and `rubrica emit --format aeh`
  first if they are.

Each trial id's folder is built under a temporary name in `07-trials/` and
then moved into place, so a copy that fails leaves the trial imported before as
it was. A trial id imported again is replaced whole, with a note on stderr: a
case the new run folder does not import is gone with it, even when it imports
none.

Fields: `trial_id` and `scenario_id`; `source`, the absolute path of the run
folder when it was imported; `exit_code`, the case's in `run_result.json`
(`-1` for a timeout); `error`, `error_class`, `duration_s`, `cost_usd` and
`token_usage`, the case's in `run_result.json`, each null when the harness
wrote none; `input_sha256`, the SHA-256 of the case's `input.yaml`;
`case_sha256`, `{path: sha256}` for each file of the case but
`annotations.yaml`, by its path in the case folder, as `06-dataset/index.json`
records it at import; `files`, `[{path, sha256}]`, each stored file in the
order the judge's record has it; and `unscorable`. `duration_s`, `cost_usd`
and `token_usage` are null too when the harness wrote a number that is not
finite in one: a `NaN`, an infinity, or an int too large for a float, at any
depth of `token_usage`. The harness's `json.dump` writes `NaN` and
`Infinity`, and `trial.json` is standard JSON, which has neither. A lone
surrogate in the harness's `error`, `error_class` or uncollected paths
(`json.loads` reads a `\ud800` escape as one, and UTF-8 cannot hold it) is
written as the six characters `\ud800`. A stored file's `path` is relative and
stays inside `files/`: no leading `/`, no `.` or `..` part, no control
character (U+0000 to U+001F, U+007F), and no part longer than 255 characters.
The schema counts a part in characters, and a disk counts a name in its own
units, 255 bytes on Linux and 255 UTF-16 units on macOS. So a shorter part can
still be too long for the disk: it names a file that cannot be read, and smoke
and `check-refs` report the trial's stored files as changed (exit 1).

`case_sha256` holds the trial to every file the harness gives the agent, so a
pack change that renders another `brief.md`, say, makes the trial out of date.
`annotations.yaml` is left out: it holds the task and the seed for the judge,
which the agent never sees, and a change to the task's assertions rewrites
that file alone. So after such a change, smoke scores the task's stored trials
again with no new runs. The field is optional: a trial imported before the
import recorded it has none, and is held to its `input.yaml` only.

`unscorable` is null, or why the judge would not run on the trial, as the
import found it. The first reason that applies:

- the harness recorded an `error` or an `error_class` for the case, which the
  harness's own rollouts count as an infrastructure error and do not score;
- `collection.json` lists paths the harness could not collect for the case;
- a declared output path leaves the case folder: it is absolute, has a `..`
  part or a NUL, or resolves outside the folder or to the folder itself, as
  `.`, `""` and a link to the case folder do. Its files are not copied, and
  the reason shows a control character as `\xNN` and the empty path as `""`;
- `collection.json` counts a number of files under a declared output other
  than the number of files found there;
- a file name that is not UTF-8, which `trial.json`, a UTF-8 file, cannot
  hold. The file is not copied, and the reason shows each byte that is not
  UTF-8 as `\xNN`;
- a file name with a control character, which a disk can hold and the schema
  refuses in a `path`. The file is not copied, and the reason shows the
  character as `\xNN`;
- two file names that differ only in case, which a disk that ignores case
  stores as one file. Only the first of the two, in the order of the judge's
  `files` record, is copied.

The import finds each of these before it writes anything.

A trial that timed out, exit code `-1` with no error, is not unscorable: the
harness scores what it wrote.

`trial` is a kind of the `smoke` row of `validate.STAGE_ARTIFACTS`, owed only
once a trial is stored, since a run has trials only once an operator has run
agents on its dataset. `validate --stage smoke` holds each stored `trial.json`
to its schema. `check-refs` names each stored trial of a case of `06-dataset/`
that no longer matches, on its `trial.json`: `trial TRIAL of SID is out of
date: REASON`. REASON is one of:

- `it answered an earlier input.yaml; run the case again and import it`;
- `it answered an earlier case (PATH changed); run the case again and import
  it`, for a file of the case that `case_sha256` lists with another SHA-256.
  `PATH is new` names a file the case has now and did not have at import, and
  `PATH is gone` one it had then and no longer has. Of several, the first in
  sorted order is named. The `input.yaml` reason comes first. While
  `06-dataset/index.json` cannot be used, the case's files are not compared:
  `check-refs` names the index, and the fix is to emit again, not to run the
  cases again;
- `its stored files changed since import; import it again`. A stored `path`
  the disk cannot open, one longer than the longest path it opens or with a
  part longer than the longest name it holds, is a file that is not there.

It is the check smoke scores with, so once smoke runs again the report
gives such a trial no score, for the same reason. From then on the trial is
named once, as a trial with no score (gate 4's rules, under
[`rulings`](#rulings)), and no longer as out of date: that finding holds only
while `07-trials.json` is missing, is not a trials report, or still gives the
trial a score. A `trial.json` that is not a trial record is not checked there,
and neither are the trials of a case no longer in `06-dataset/`.

## `trials`

- **Schema:** `src/rubrica/schema/trials-0.1.json`
- **Written by:** `smoke` (code), whenever a trial is stored under
  `07-trials/` (the code is in `trials.py`)
- **Read by:** a human, through `07-failures.md`; `check-refs`, which holds both
  files to `07-trials/`, `06-dataset/` and the run
- **Path:** `07-trials.json`, and `07-failures.md` beside it

smoke's scores of the stored trials ([`trial`](#trial)), case by case. Each
trial is scored by the judge `06-dataset/` ships, as the harness scores a case
(`rubrica smoke` in [`cli.md`](cli.md#rubrica-smoke) says how it runs), and
the judge's breakdown of each score gives the causes: what cost the trial
score. smoke writes the file whenever a trial is stored, and removes it when
none is.

Fields: `run_id`, from `manifest.json`; `dataset_index_sha256`, the SHA-256 of
`06-dataset/index.json` when smoke scored, or null when there was none;
`judge_sha256`, `{path: sha256}` for each file of `06-dataset/judge/`, by its
path there (a `__pycache__` and a `.DS_Store` are not judge files);
`pack_sha256`, the pack digest, the SHA-256 of the canonical JSON bytes of the
manifest's `pack.files`; and `tasks[]`, one for each case of `06-dataset/`, in
order, a case with no stored trial too. Stored trials of a case that is not in
`06-dataset/` are left out.

A task has its `scenario_id`; `trials[]`, each stored trial of the case, by
id; `scored` and `unscored`, how many trials have a score and how many have
none; `mean`, the mean of the scores, rounded to 6 places, or null when none is
scored; `pass_k`, true only when the case has a trial, each trial has a score,
and every score is 1; and `causes[]`.

A trial has its `trial_id`; `exit_code`, the one `trial.json` records, or null
when that is not a trial record; `value`, its score, or null; `error`, null
when it has a score, and otherwise why it has none; and `causes`, the id of each
cause of its score. A trial has no score when its `trial.json` is not a trial
record of its own folder; when the import found it `unscorable`; when its
`input_sha256` is not the SHA-256 of the case's `input.yaml` now, so it
answered an earlier input and the case must be run again; when a file of the
case that its `case_sha256` lists changed, is new or is gone, so it answered an
earlier case and the case must be run again; when a stored file is
gone, is a link, or no longer has the SHA-256 `files` lists, so it must be
imported again; when the judge raised for it; and when the judge process failed
for its case. Each is a smoke finding on its `trial.json`.

A cause is listed only when it cost a scored trial score:

- `incomplete`: the run is incomplete, so it scores 0 whatever else is true, and
  the trial lists this cause alone. Each trial gives its `problems`.
- `validity:<rule>`: a validity rule whose penalty is above 0. Its `key` is the
  rule. Each trial gives the `records`, the `amount` and the `messages`.
- `assertion:<id>`: a required assertion that did not hold, or a forbidden one
  that held, whose weight is above 0. Its `key` is the assertion's id, and the
  cause has the assertion's `polarity`, `weight` and `rationale`. Each trial
  gives the `detail`, and the ids each selector `selected`.

A cause is `{id, kind, key, trials[]}`, one for each cause id in a task, with
each scored trial it is found in. A task's causes are in this order:
`incomplete`, then the validity causes by rule, then the assertion causes in
the task's order, the required ones before the forbidden. A score below 1 is
not a finding. It is the trial's score, and its causes are what a human rules
on, with `rubrica rule` ([`rulings`](#rulings)).

`07-failures.md`, the failure list, is the same report for a human: a section
for each case, with each trial's exit code and score, then each cause, with
each trial it is found in and what that trial shows. smoke writes it from
`07-trials.json`, and the same report always gives the same file, so do not
edit it. `trials` is a kind of the `smoke` row of `validate.STAGE_ARTIFACTS`,
and a run owes it only once a trial is stored.

Once a trial is stored, or `07-trials.json` exists, `check-refs` holds the two
files to what is on disk, so that the report is the one smoke would write now.
Each finding is on `07-trials.json` but the last, and each says to run
`rubrica smoke` again:

- trials stored under `07-trials/` and no `07-trials.json`, which names
  `rubrica smoke --run RUN`;
- a file that does not parse, or is not a trials report by the schema; then
  nothing else is checked;
- a `run_id` that is not the manifest's;
- a `dataset_index_sha256` or a `judge_sha256` that is not what `06-dataset/`
  holds now, one finding: `07-trials.json scored an older 06-dataset`;
- a case of `06-dataset/` with no task, and a task that is not a case;
- a trial a task lists that is not stored, and a stored trial of the case that
  the task does not list;
- a task's `scored`, `unscored`, `mean` or `pass_k` that its trials' values do
  not give;
- a trial whose `causes` are not the causes that list it;
- a `07-failures.md` that is missing, or whose bytes are not the failure list
  of the report, on `07-failures.md`: `07-failures.md does not match
  07-trials.json`.

The report is held to the stored trials, not to what they hold: a stored trial
that no longer matches is named on its own [`trial.json`](#trial). Its
`pack_sha256` is held to the run's pack by gate 4's rules
([`rulings`](#rulings)): a `repack` that moves no score leaves every rule
above met.

## `rulings`

- **Schema:** `src/rubrica/schema/rulings-0.1.json`
- **Written by:** a human, through `rubrica rule` (the code is in
  `rulings.py`). No stage writes it, and no skill declares it in `writes`
- **Read by:** `rubrica rule`, through `rulings.load`, which schema-validates it
  and raises, before it adds a ruling; `check-refs`, through `rulings.load` too,
  once `07-trials.json` is a trials report, for gate 4's rules, and whenever a
  scenario is rejected with `task_defect`; `scripts/dispatch-stage.sh`, through
  `rulings.load`, for the task_defect notice of a `score` re-dispatch;
  `rb-orchestrate`, which declares it in `reads`, for the rulings in force at
  gate 4. It never runs `rubrica rule`
- **Path:** `07-rulings.json`, at the run root beside `07-trials.json`

A human's rulings on the causes of the trials' scores, at gate 4. A cause is
one that [`trials`](#trials) lists for a task: what cost a trial score. A
person rules on each with [`rubrica rule`](cli.md#rubrica-rule):

- `agent_error`: the agent was wrong. The task stays as it is.
- `task_defect`: the task is wrong. A task ruled a task defect gets one fix,
  or is removed with `rubrica rule --remove`. Only an assertion cause can be a
  task defect: `incomplete` and a `validity:<rule>` cause come from the agent
  or the pack.
- `pack_defect`: the target pack is wrong, and the ruling records the pack
  digest, so a later pack can be told from this one.

Fields: `run_id`, from `manifest.json`; and `rulings[]`, every ruling in the
order it was made. A ruling has its `scenario_id`; its `cause_id`, the id of a
cause of the scenario's task in `07-trials.json`; the `ruling`; the `reason`,
without its outer white space; `recorded_at`, the UTC stamp; and
`pack_sha256`. For a `pack_defect` that is the run's pack digest when it was
ruled: the SHA-256 of the canonical JSON bytes of the manifest's `pack.files`,
the digest `07-trials.json` records as its own `pack_sha256` when smoke scores.
For the other two rulings it is null. A `task_defect` ruled with `--remove`
also has `remove`, which is always `true`: the task is to be removed without a
fix. No other ruling may have it.

The file is append-only through `rubrica rule`, and nothing in it is rewritten:
a cause ruled again gets a new entry, and the last entry for a (scenario,
cause) is the one in force (`rulings.in_force`). A fix that passed its check
spends the rulings it answered ([`07-fixes/`](artifacts.md#07-fixes)): the
rulings that stand are the ones in force less those (`rulings.standing`). What the
`task_defect` rulings that stand on a task's assertion causes ask for is read
from this file and the task's fix record alone (`rulings.task_defects`), not
from `07-trials.json`:

- one fix, when the task has no fix record and none of them has `remove`;
- the fix's check, while its fix is open;
- the task's removal, when one of them has `remove`, when its fix failed its
  check, and when its fix passed: then each was ruled after the fix, a second
  time.

The tasks to remove (`rulings.task_defect_ids`) are read the same way: once a
task ruled a task defect is removed, its causes leave the report, and the
ruling is still what the removal rests on. A `task_defect` on another cause,
which only a hand edit can write, asks for nothing.

A task is removed through `rb-score`: dispatched with `RUBRICA_REJECT=<sid>`,
it gets the task_defect notice, which quotes the task's `task_defect` rulings
that stand ([invoking Rubrica](../guides/invoking-rubrica.md)), and it rejects
the scenario with `rejected_reason` `task_defect`. Each row only that scenario
covered gets a `task_defect` hole, which no later round closes. Then, in this
order: `propose-seal` and `score-seal`; `rubrica emit --format aeh`, which
writes the dataset without the case; `rubrica validate --stage emit`;
`rubrica smoke`, with no `--runs`, which leaves the case's stored trials out of
`07-trials.json` with one note; and last `rubrica check-refs`. check-refs
comes after smoke because the emit writes a new `index.json` and leaves
`07-replay.json` as it was, so between the two check-refs reports that the
replay predates the current `06-dataset`.

Once `07-trials.json` exists and is a trials report, `check-refs` holds gate 4
to it and to this file (`refs.check_rulings`; [`rubrica
check-refs`](cli.md#rubrica-check-refs) gives each text): an active artifact
task with no stored trial; a report scored with another pack than the run's
now, on its `pack_sha256`; a trial with no score, with smoke's line; a cause of
the report with no ruling that stands, while the report is of the run's pack
now, since `rubrica rule` refuses a ruling on a report of an earlier pack (one
whose ruling a passed fix spent says so); and, at a ruling that stands, a
`task_defect` on a cause that is not an assertion cause, a `pack_defect` whose
cause the report still lists, and a `task_defect` on an assertion cause of a
task that is still active, whether or not the report still lists the cause.
A task that would get its fix, and none of whose `task_defect`s names a cause
the report still lists, is the exception: those causes are history. The last
is named at the task's fix record while its fix is open or after it failed. Any
other ruling on a cause the report no longer lists is history, and is not
named.

**It is in `validate.ARTIFACT_SCHEMAS` and `validate.HUMAN_RUN_KINDS`, and in
neither `validate.STAGE_ARTIFACTS` nor `validate.CONFIG_KINDS`,** as
[`waivers`](#waivers) is, and for its reasons: no stage produces it, so no
`validate --stage X` hunts for it, and it lives inside a run. A `07-rulings.json`
that does not parse, or is not a rulings document by its schema, is a **usage
error (exit 2), not a finding**: a person wrote it, so there is no stage to hand
a repair prompt to.

## `07-fixes/`

- **Schema:** `src/rubrica/schema/fix-0.1.json`, the kind `fix`, for
  `fix.json`. The copies under `before/` are the instance's files and its
  challenge verdict, whose own schemas they keep
- **Written by:** two commands, not a stage: `rubrica fix-start` writes the
  folder, and `rubrica fix-check` records the check in `fix.json` (the code is
  in `fixes.py`)
- **Read by:** `check-refs`, which holds each record to what it says
  (`refs.check_fixes`) and reads it for gate 4's rules; `rubrica rule`, which
  reads what a task's rulings ask for through it, and refuses a ruling on a
  task whose fix is open or failed; `rubrica fix-start`, which refuses a task
  that has a folder here; `rubrica fix-check`, which checks an open fix against
  its copy under `before/`, and puts the copy back after a failed one;
  `gate-brief --gate 4`, which lists each fix and its state and reads which
  rulings stand through it; `run-summary`, which counts the causes with no
  ruling that stands and marks a task whose fix passed or failed. Both read
  the records as `check-refs` does (`fixes.valid_records`): a record that is
  not one is left out, and `check-refs` names it
- **Path:** `07-fixes/<scenario_id>/` (`RunPaths.fix_dir`), at the run root
  beside `07-rulings.json`: `fix.json` (`RunPaths.fix`) and `before/`
  (`RunPaths.fix_before`)

A task ruled a task defect at gate 4 gets one fix, unless the ruling was made
with `rubrica rule --remove`. A fix that fails its check, or a task defect ruled
after the fix passed, removes the task. The fix lives here, one folder per task,
and the folder itself spends that one fix. `rubrica fix-start` writes the folder
under the temporary name `07-fixes/.<scenario_id>.tmp` and renames it last, so
`07-fixes/<scenario_id>/` is always a whole record. A leftover temporary folder
is no record: `fix-start` clears it, and `check-refs` does not read it.

`before/` holds a byte copy of each of the instance's `seed.json`,
`task.json`, `reference_a.json`, `reference_b.json` and `rationale.md` that
exists when the fix starts, and of its challenge verdict,
`05-verdicts/<scenario_id>.json`, as `verdict.json`.

Fields of `fix.json`:

- `scenario_id`, the folder's name; `started_at`, the UTC stamp; and
  `pack_sha256`, the run's pack digest when the fix started;
- `answered`, each `task_defect` ruling of the task the fix answers: its
  `index` in `07-rulings.json`, its `cause_id`, `reason` and `recorded_at`, and
  `cause`, the cause's entry in `07-trials.json` when the fix started, or null
  when that report did not list it then. A re-score can lose one cause of a
  task while another stays listed, and the fix answers every `task_defect` of
  the task. An answer with a null cause still names its assertion, which the
  fix may change or remove, and a passed fix spends its ruling like the
  others;
- `before`, the sha256 of each file under `before/`, by its name;
- `check`, null while the fix is open. `rubrica fix-check` then records `ok`,
  `checked_at`, `problems` (none for a pass, at least one for a failure),
  `changed` and `removed` (the ids of the named assertions the fix changed and
  removed), and `after`, the sha256 of each of the instance's own files when it
  was checked.

A fix is open while `check` is null, passed when `check.ok` is true, and failed
otherwise. A pass removes the task's challenge verdict,
`05-verdicts/<scenario_id>.json`, whose copy stays under `before/`: its answers
are for the task before the fix, so `emit` cannot carry the task until
`rb-challenge` judges it again. A passed fix spends the rulings it answered
(`rulings.standing`): if the score of the fixed task still finds a cause one of
them named, that cause needs a new ruling, and a `task_defect` then removes the
task. `check-refs` names the cause only once `07-trials.json` scores the fixed
task, after `rb-challenge`, `calibrate`, `emit` and `smoke` have run again. A
failed fix leaves its rulings standing, and the task is removed.

A fix moves nothing into [`superseded/`](#superseded), which stays the
dispatcher's. The fix dispatch (`RUBRICA_FIX=1`) changes the instance where it
is, and `before/` is the copy the fix is checked against and put back from.

`check-refs` names, on `fix.json` unless it says otherwise ([`rubrica
check-refs`](cli.md#rubrica-check-refs) gives each text):

- a folder whose `fix.json` is missing, does not parse, or is not a fix record
  by its schema: one finding, and gate 4's rules say nothing of the task;
- a record whose `scenario_id` is not its folder's name;
- an answer that is not the `07-rulings.json` entry it names: the
  `task_defect` on its cause, of its scenario, with its stamp and reason;
- a copy under `before/` whose sha256 is not the one `before` gives, or that
  is gone;
- after a passed fix, each own file of the instance that is not what the check
  recorded, at the file: a task gets one fix;
- after a failed fix, each own file that is not the copy, and each one the
  copy lacks, at the file, and the challenge verdict when it is not the copy's.
  `rubrica fix-check` puts the copy back, each file whole. These lines come
  even while a file of the run does not parse;
- after a passed fix of a task still active, one finding at its `check` until
  the fixed task is scored again, read from the task's own state: the first
  step left, from the challenge while it has no verdict, from `calibrate`
  while its case in `06-dataset/` is not current, or `smoke` while its task in
  `07-trials.json` is not.

An instance's own files are the ones `rb-instantiate` writes: `seed.json`,
`expected.json`, `task.json`, `reference_a.json`, `reference_b.json` and
`rationale.md`. An open fix's instance is held to nothing, since the fix may be
under way. A folder or file here that cannot be read is exit 2.

**It is in `validate.ARTIFACT_SCHEMAS`, and in none of
`validate.STAGE_ARTIFACTS`, `validate.CONFIG_KINDS` and
`validate.HUMAN_RUN_KINDS`:** no stage and no person writes it, so no
`validate --stage X` hunts for it, and `fixes.load` holds `fix.json` to its
schema on every read. What a task's rulings ask for cannot be told from a
record that is not one, so `rubrica rule` is exit 2 on it, while `check-refs`
names it as a finding.

## `waivers`

- **Schema:** `src/rubrica/schema/waivers-0.1.json`
- **Written by:** a human, through `rubrica waive` — no stage writes it, and no
  skill declares it in `reads` or `writes`
- **Read by:** `check-refs`, through `waivers.load`, which schema-validates it
  and raises — that is what decides whether a waived finding sets the exit code;
  `gate-brief`, which reads the file *directly* and does not validate it, so
  that a report can never become a second gate, and renders the waivers in force;
  and `run-summary`, through `waivers.waived_subjects_quietly`, which takes the
  inputs a human waived for `claim-utilisation` out of its `uncited-artifacts`
  flag and lists them as waived instead
- **Path:** `waivers.json`, at the run root beside `manifest.json` and
  `decisions.md`

A human's record that one `check-refs` finding is correct and its remedy is not
available in the stage the finding names. The finding keeps printing, prefixed
`[waived] `, and only its contribution to the exit code goes away — the point
being that the gate stops being permanently dirty without the finding
disappearing. Suppression keys on `(check, subject)` exactly and never on the
finding's message text, so a meaning-preserving reword of a finding does not
lose its waiver.

Written by `rubrica waive` rather than by hand, so that `id`, `recorded_at` and
the `remedy` choices are minted rather than typed, and so that a finding nobody
has raised cannot be waived pre-emptively. Append-only through that command; a
waiver is revoked by deleting its entry by hand.

**It is in `validate.ARTIFACT_SCHEMAS` and deliberately in neither
`validate.STAGE_ARTIFACTS` nor `validate.CONFIG_KINDS`**, and with `rulings`
it makes up `validate.HUMAN_RUN_KINDS`. Not in
`STAGE_ARTIFACTS`, because no stage produces it, so no `validate --stage X` has
any business hunting for it — registered in `ARTIFACT_SCHEMAS` all the same, so
that `validate_artifact(path, "waivers")` can check a hand-edited file, which is
what `waivers.load` does on every read. Not in `CONFIG_KINDS` either, because
that set is the kinds never joined into a run path, and this one lives inside a
run.

A malformed or unreadable `waivers.json` is a **usage error (exit 2), not a
finding**, wherever a check reads it — the same ruling the two configs below
carry, and for their reason: a person wrote the file, so there is no stage to
hand a repair prompt to. The two reports, `gate-brief` and `run-summary`, read it
without failing, and that is not an exception to the ruling but the standing one
for a report: each still exits 0. They differ in what they show. `gate-brief`
says so — it prints `Waivers: waivers.json could not be read.` — while
`run-summary` says nothing and simply treats the run as having no waivers, so a
waived input shows up again under `uncited-artifacts`. Nothing goes unreported
either way, because `check-refs` exits 2 on the same file.

Fields worth knowing: `remedy` — where the fix would have to land, any stage
name in `paths.STAGES` plus `outside-the-run` and `none`, where `none` means the
finding is correct and no artifact should change (an acceptance, not a
deferral). Nothing in the pipeline reads `remedy` to make a decision, which is
why a stage renamed after a waiver was written does not invalidate it: the value
goes stale, `gate-brief` marks it as unknown, and the suppression — keyed on
`(check, subject)` — is unaffected. `finding_text` is the copy of the finding
this waiver answers, taken from the finding itself by `rubrica waive`, and it is
evidence rather than a key.

## `superseded/`

- **Schema:** none — it holds earlier copies of artifacts that have their own
  schemas, unchanged
- **Written by:** `scripts/dispatch-stage.sh`, not a stage and not a subcommand
- **Read by:** nobody in the pipeline. No skill's `reads` names it, no
  `check-refs` checker and not `emit` looks inside it, and the dispatcher denies it
  to every dispatched stage in both settings scopes
- **Path:** `superseded/<stage>/<slice_id>/<n>/` (`RunPaths.superseded`, under
  `RunPaths.superseded_dir`), at the run root

Before a `challenge` or `instantiate` member is re-dispatched, the dispatcher
moves that member's own earlier output here — `05-verdicts/<scenario_id>.json`,
or each of `seed.json`, `expected.json`, `task.json`, `reference_a.json`,
`reference_b.json` and `rationale.md` that `04-instances/<scenario_id>/` holds —
so the member meets an empty slot, as on its first dispatch, and its new judgment
cannot anchor on the old one. A tool instance has `expected.json`; an artifact
instance has `task.json` and its two references in its place. Moved, not copied.
`<n>` counts up from `1`, one folder per re-dispatch, so two re-dispatches of the
same member never overwrite each other. Each move is printed in the dispatch
output; a move that fails is exit 2 before anything is dispatched. A first
dispatch moves nothing, and nothing is moved in the print-only modes, nor in a
task's one fix (`RUBRICA_FIX=1`), which changes the instance where it is. The
challenge after a passed fix finds no verdict to move either: `rubrica
fix-check` removed it, and its copy is under
[`07-fixes/<scenario_id>/before/`](artifacts.md#07-fixes).

An artifact instance's calibration verdict, `05-calibration/<scenario_id>.json`,
is not moved. It is the `calibrate` stage's output, not the member's, and it stays
as evidence. After the member rewrites the instance, and until `calibrate` runs
again, check-refs reports the verdict out of date, against the verdict's own path.
A rejected scenario's last verdict is what a `failed_calibration` rejection cites.

It is kept as a record for a human — what the earlier dispatch wrote, beside the
one that replaced it — and nothing else. Unnumbered for the reason `measurement/`
is: it is not a stage's output.

## Human-authored configs

Two more schemas exist under `src/rubrica/schema/` for files no stage ever
writes — a person authors them, and they are handed to a subcommand as a
flag, not read by any pipeline stage. **A config that fails its own schema is
a usage error (exit 2), not a finding (exit 1): there is no stage to hand a
repair prompt to**, so the same defect that would be a repairable `1` in a
stage's own output is unrecoverable here.

### `agents-0.1.json`

- **Schema:** `src/rubrica/schema/agents-0.1.json`
- **Consumed by:** `rubrica smoke --agents PATH`

The agent roster for a smoke run: one entry per role (`weak_baseline`,
`under_test`, `oracle`), each with a `model` label and a `command` argv list.
`smoke` substitutes `{task_dir}`, `{logs_dir}`, and `{scenario_id}` into each
argv element and resolves the executable *before* any agent runs — a bad
command fails the whole roster at exit 2, never partway through a run.

### `gold-0.1.json`

- **Schema:** `src/rubrica/schema/gold-0.1.json`
- **Consumed by:** `rubrica compare-gold --gold PATH`

A hand-authored benchmark — the roughly ten hand-written bench tasks
`compare-gold` measures a generated suite's recall and novelty against. Its
`goal_id` and `capability_refs` are world-model ids, so a gold file has to
name the same goals, capabilities, and outcome classes the run's own
`01-world-model.json` declares, or nothing in it can match.
