# CLI reference

Every `rubrica` subcommand, one section each, written from its own `--help`
output rather than from memory. Commands below assume the venv is on your
`PATH` (`make setup` creates it); otherwise prefix each with `uv run`.

Exit codes are the same across every subcommand:
`0` clean, `1` findings (one per line on stdout), `2` usage error or an
unreadable/misconfigured run. See
[`docs/concepts/artifact-contract.md`](../concepts/artifact-contract.md) for
what that split means and why it matters to a caller — this document does not
restate it.

**`--run` must be a run, on every subcommand that reads one** (and `--a` / `--b`
on `diff-runs`): a folder holding `manifest.json`, or `00-catalogue.json` for the
steps before `intake` mints the manifest. Any other folder — the `runs/` parent,
or an empty one — exits 2 with `error: <dir> is not a run directory (no
manifest.json or 00-catalogue.json)`, nothing on stdout and nothing written, and a
folder the command cannot read exits 2 with `error: run directory is unreadable:
<dir>`. Otherwise `check-refs` reported clean on nothing and `validate` blamed a
stage at exit 1, which would spend the orchestrator's one repair attempt on a
wrong path. Two kinds of exception: `propose-batches`, `propose-seal` and
`score-seal` also accept a folder holding `01-world-model.json`, the one artifact
they read (their refusal names it too); and `run-summary` still renders an
almost-empty folder, which is its own documented behaviour below. `survey` and
`intake --input` create a run and take no `--run`.

## Minting a run

### `rubrica survey`

Walks a corpus, digests each candidate, and mints a run — `intake`'s
counterpart for the corpus path. Writes `00-catalogue.json` rather than a
manifest, because nothing has been admitted yet; there is nothing to extract
from until the `triage-*` family has ruled on the catalogue and a human holds
gate 0.

Required: `--corpus PATH` (repeatable), `--runs-dir RUNS_DIR`, `--target-name
TARGET_NAME`, `--target-interface TARGET_INTERFACE`, `--objective
{breadth,depth}`.

A blank (empty or whitespace-only) `--corpus`, `--runs-dir` — here and on `intake --input` — or `--run` on any subcommand exits 2 rather than meaning the current folder.

The same holds for `intake --input`, `check-skills --skills-dir`, and `--output` on `run-summary` and `target-brief`: a blank value exits 2 and writes nothing.

Optional: `--objective-note OBJECTIVE_NOTE`, `--scope-note SCOPE_NOTE`,
`--exclude GLOB` (repeatable), `--max-rounds MAX_ROUNDS`, `--max-scenarios
MAX_SCENARIOS`, `--max-candidates MAX_CANDIDATES`, `--max-catalogue-bytes
MAX_CATALOGUE_BYTES`.

**`--target-interface` is free text: how the target is spoken to, in whatever
word names that.** Unlike `--objective` beside it, it carries no `choices=` and
no schema `enum` — the three artifacts that hold it (`00-catalogue.json`,
`manifest.json`, `01-world-model.json`) all type it as a non-empty string, and
`survey` rejects only a blank or a non-string. Conventional values in this
repo are `mcp`, `http`, `http-sse` and `a2a`; a value outside that set is
accepted, by design, because a target's interface is target-specific.

Its consumers are prompt stages, not code paths. No Python reads
`target.interface` after writing it — it is copied into the manifest and the
world model and validated for non-blankness, and nothing branches on its
value. It reaches models as context: `rb-triage-objective` is told that
`00-slices.json`'s `catalogue_facts` gives it `request` — "the target's name and
interface, the declared `objective`" — every `rb-triage-rule` member sees that
same `request` copied verbatim into its own shard, and the value rides in
`manifest.json` and `01-world-model.json` for whatever later pass reads them.
**So a typo here is invisible** — nothing rejects it, and the only reader is a
model that will do its best with an unfamiliar word.
Intake is code and no repair prompt can rewrite a manifest, so the value a run
is minted with is the value it keeps.

**`--corpus` takes a folder or a single file.** A folder is walked whole, with
the filters `excluded` records. A file is catalogued as named: its folder joins
`request.corpus_roots` so `intake` resolves it like any other candidate, only the
named files under that folder are catalogued, and the file is listed in
`request.seed_files`. Every `--corpus` path is made absolute before it is
recorded, so `request.corpus_roots` and `request.seed_files` hold absolute paths
and `intake` finds the same files whichever folder it runs from. A named file skips the filters that judge a file by where it
sits — version control, vendored folders, `.gitignore`, `--exclude` — because a
human pointed at it; it still goes through the ones that judge what it is, so a
named binary or lockfile is recorded in `excluded` rather than catalogued. A
`--corpus` path that is neither a file nor a folder, or a named file that cannot
be opened, exits 2. So does a walked folder whose own `.gitignore` exists but cannot
be read, or is not a regular file (a FIFO, a device, a link to one), because
surveying under ignore rules nobody could read would catalogue the files git
ignores; a missing `.gitignore` means no rules, and a byte that is not UTF-8
spoils only its own line. An empty or whitespace-only `--corpus` value exits 2 as well
and mints no run, rather than being read as the current folder — an unset
variable in a caller's script would otherwise catalogue wherever it ran from.
So does a `--corpus` path that is, or sits inside, a `.git`,
`.hg` or `.svn` folder — `--corpus repo/.git` would otherwise catalogue the
repository's own `config` (where remote credentials live) as evidence. The check
reads the path as given and the path it resolves to, so a symlink into such a
folder is refused too. Version-control folder names are matched regardless of
capital letters, here and in the walk's `vcs_metadata` filter, because on a
case-insensitive volume `.GIT` is the same folder as `.git`. Inside a walked folder, a
symlinked file whose target lies outside that folder is not read; it is recorded
in `excluded` as `symlink_outside_root`. A symlink to a file inside the folder is
kept. A named file that is itself a symlink is resolved first, and its target is
catalogued as the named file, under the target's own folder.

Prints the new run directory.

```bash
rubrica survey \
  --corpus path/to/corpus \
  --runs-dir runs \
  --target-name aap2 \
  --target-interface mcp \
  --objective breadth
# runs/run-20260806-123005
```

An unexpected error — one none of the cases above names — exits 2, with the
traceback and `error: survey raised <error>: <message>; no stage wrote what this
command read` on stderr and nothing on stdout: no stage wrote anything `survey`
reads, so there is no stage to send a finding back to.

### `rubrica intake`

Mints a run directly from hand-picked inputs, or admits whatever a triage
record at an existing survey run already ruled on. `--input` and `--run` are
mutually exclusive.

`--input PATH` (repeatable) path: also takes `--runs-dir RUNS_DIR`,
`--target-name TARGET_NAME`, `--target-interface TARGET_INTERFACE`, and the
optional `--max-rounds MAX_ROUNDS` / `--max-scenarios MAX_SCENARIOS` (default
2 and 128). No corpus, no catalogue, no triage record, no gate 0.
`--target-interface` means what it means under `survey` above, and is
free text here for the same reason.
A `--target-name` or `--target-interface` that is not valid UTF-8 is refused
at exit 2, naming the flag, before the run is minted, so nothing is left on disk.

`--run PATH` path: mints the manifest from the catalogue and triage record at
that run instead. `--runs-dir`, `--target-name`, `--target-interface`,
`--max-rounds` and `--max-scenarios` are illegal alongside it, since the
catalogue already carries their equivalents.

`--pack DIR` works on both paths. It names a target pack
([`artifacts.md`](artifacts.md#the-target-pack)), and intake copies the pack's
files into the run as `00-pack/` and records the sha256 of each in the
manifest's `pack` field. `survey` takes no pack, so on the triage path the pack
comes at admission, with `intake --run`. Intake checks the pack before it writes
anything, and it imports none of the pack's modules. It makes the checks
`calibrate` makes before it imports a pack, and one more: the directory holds
only pack files, a `context/` folder, and, at most, a `__pycache__` and a
`.DS_Store`, which are not copied. A pack that fails a check is exit 2, naming
the file at fault: a required file that is missing, a pack file that is not a
regular file (a FIFO, a directory, or a device), a `target.json` that is not
JSON or that a check refuses (one that nests too deep for the checks to walk
included), an entry that is not a pack file, or an entry under `context/` that
breaks its rules ([`artifacts.md`](artifacts.md#the-target-pack)). On `--input`
nothing is minted; on `--run` the run is left as it was. A run that already
holds a `00-pack/` is exit 2 on `--run --pack` too, and the directory is left
alone. Intake reads each pack file as `calibrate` does, so it never opens one
for a blocking read, and a FIFO that no process writes to cannot hang the
command. A file that stops being a regular file after the check is refused too,
by the copy's own read. On `--input` that read comes before the run is minted,
so then too nothing is minted.

Prints the run directory on success; on the `--run` path, a non-empty result
from checking the triage record against the catalogue prints as findings on
exit 1 instead.

On `--run`, an admitted container element whose container file is no longer
valid JSON, whose pointer no longer resolves in that file, or whose pointer is
not a JSON pointer at all is exit 2, checked before anything is written: the
error names the container file (or, for a malformed pointer, the catalogue and
the candidate). The corpus changed after `survey`, or `survey` recorded it
wrong, so no stage re-dispatch can fix it; re-run `survey`. A source file
deleted after `survey` is exit 2 for the same reason.

On `--run`, every admitted candidate's bytes are also compared with the
`sha256` the catalogue recorded for it, before anything is written: a file
edited since `survey` — or a container element edited in place, whose pointer
still resolves — is exit 2, naming the file and both digests. Gate 0 approved
the bytes the catalogue hashed, and `check-refs` cannot catch the difference
later, because it compares `00-inputs/` against the manifest intake wrote from
the edited bytes. Re-run `survey`; for a projection, adopt it again with
`adopt-projection`.

Before copying anything, intake works out the name each input will be stored
under in `00-inputs/` and refuses the whole intake if two of those names are
one file ignoring case — copying both would let the second replace the first.
On `--run` that is a finding against `00-catalogue.json` (exit 1); on
`--input`, a usage error (exit 2), like a missing input. Either way nothing is
copied.

```bash
rubrica intake \
  --input path/to/api.json \
  --input path/to/schema.json \
  --runs-dir runs \
  --target-name aap2 \
  --target-interface mcp \
  --max-rounds 2 \
  --max-scenarios 128
# runs/run-20260806-123005

# Once 00-triage.json exists and human gate 0 has held:
rubrica intake --run runs/run-20260806-123005
```

An unexpected error — one none of the cases above names — exits 2 on `--input`,
with the traceback and `error: intake --input raised …; no stage wrote what this
command read` on stderr, and 1 on `--run`, with the traceback on stderr and one
`[backstop]` finding against the run folder on stdout telling you to run
`rubrica validate --stage survey` and `--stage triage-seal` (if both are clean,
it is a rubrica bug). `--run` gets the 1 because the triage record it reads was
assembled from what a stage wrote.

### `rubrica adopt-projection`

Admits a manufactured artifact into the catalogue structurally, without
touching the corpus or the run's identity. Appends the admission to
`00-adoptions.json` — never to `00-triage.json`, which this command only
reads: that record is `triage-seal`'s own derived output, and editing it
here would be erased the next time `triage-seal` runs.

Required: `--run RUN`, `--projection ID`, `--file PATH`. Optional:
`--check-only` (checks acceptance without writing).

Prints `structural acceptance passed; the prose criterion is still a human's
to judge` on a clean pass, or findings on exit 1 — structural acceptance is
necessary and never sufficient; whether the file means what the projection
asked for is still a human's call.

The adopted candidate's `candidate_id` is the projection id, suffixed `-2`,
`-3`, … if the catalogue already holds that id **ignoring case** — so a
projection `Orders-Capture` beside a surveyed `orders-capture` is adopted as
`Orders-Capture-2`, not as a second id for the same candidate.
`intake` uses the same rule when it turns candidate ids and file names into
artifact ids, and never hands out a suffixed id another input already has.

A unique id does not by itself give a unique file: the stored name adds the
file's suffix, and a projection id may contain a dot, so a projection
`capture-json-0.json` adopted from a suffix-less file would be stored as the
same `00-inputs/capture-json-0.json` as an admitted `capture-json-0`. That is
refused with a finding against `00-triage.json` (exit 1), and nothing is
written. Only candidates `intake` will copy are compared — those with an
`admit` disposition in `00-triage.json` or an earlier adoption in
`00-adoptions.json` — so a projection named after its own declined
`needs_projection` source is adopted as usual. `intake` checks the same thing
for every admitted input before it copies anything.

```bash
rubrica adopt-projection --run runs/run-20260806-123005 \
  --projection proj-001 --file path/to/manufactured-tool-schema.json
```

An unexpected error — one none of the cases above names — exits 1 as `intake
--run`'s does, for its reason: the traceback on stderr, and one `[backstop]`
finding against the run folder on stdout naming the two `validate` stages to run.

## Checking

### `rubrica validate`

Layer 1: schema-validates one stage's output.

Required: `--run RUN`, `--stage`, one of `survey`, `triage-slices`,
`triage-objective`, `triage-rule`, `triage-audit`, `triage-seal`, `intake`,
`extract`, `reconcile-subjects`, `reconcile-contradict`,
`reconcile-capabilities`, `reconcile-outcomes`, `reconcile-entities`,
`reconcile-goals`, `reconcile-gaps`, `reconcile-services`,
`synthesise-interfaces`, `reconcile-seal`,
`propose-batches`, `propose`, `propose-seal`, `score`, `score-seal`,
`instantiate`, `challenge`, `calibrate`, `emit`, `smoke` — `paths.STAGES`, in
order.

Exits 0 clean, or 1 with one finding per line on stdout. A stage that produced
none of its artifacts is one finding against the run folder. `calibrate` is the
one exception: it asks for one verdict for each active artifact scenario that
has an instance directory, and a missing one is a finding on the path where it
belongs. A run with no artifact scenario owes no verdict, so the gate is clean
there. The gate reads the world model and the scenario list to know which
verdicts are owed. When either is missing or is not a JSON object, that is one
finding against the run folder; when either cannot be read, exit 2.
`instantiate` reads the same two documents for one question: when every instance
belongs to an artifact scenario, it asks for no `expected.json`, so the gate is
clean there. It reads them only when it finds no `expected.json`. When either
document is missing or is not a JSON object, it asks as before; when either
cannot be read, exit 2.
`emit` asks for `tests/expected.json` in each Harbor package under
`06-suite/`, and for `annotations.yaml` in each dataset case under
`06-dataset/cases/`. Each output format carries one binding kind, so a run that
has either output owes none of the other, and a run with neither gets one
finding for each kind.
`smoke` asks for what emit wrote: `07-report.json` when `06-suite/` has a
package, and `07-replay.json` when `06-dataset/` has a case. A run with both
owes both, so a run that smoke ran without `--agents`, on its dataset only, gets
the finding `stage 'smoke' produced no report artifact`. A run with neither gets
one finding for each. Once a trial is stored under `07-trials/`, `smoke` asks
for `07-trials.json` too, and holds each stored trial's `trial.json` to its
schema.

Optional, with `--stage score` only: `--rejected SID [SID ...]`, the ids that a
`score` re-dispatch's rejection notice names, as `RUBRICA_REJECT` gave them
(see [invoking Rubrica](../guides/invoking-rubrica.md)). The notice changes
only the scenarios it names, so the gate also holds the newest score part,
`03-score/round-N.json` for the highest N, to `02-scenarios.json`. That file
still has the statuses from before the dispatch, since only `propose-seal`
rebuilds it. Each scenario it carries as `active`, `duplicate` or `rejected`,
and that the notice does not name, must have a ruling in the part with the same
`status`, and the same `duplicate_of` or `rejected_reason`, except a duplicate
of a scenario the notice names: no fold may stay on a rejected scenario, so it
may take a new judgment, and `check-refs` holds the one it takes. Each id the
notice names must be ruled `rejected`. Each scenario that breaks the rule is one
finding on the part, with a pointer to its ruling, or to `/rulings` when the
part has no ruling for it:

```
[rejection] RUN/03-score/round-1.json#/rulings/3: scn-missing is active in 02-scenarios.json and the notice does not name it, but the part rules it duplicate of scn-empty: a rejection re-dispatch restates every judgment the notice does not name
```

Without `--rejected` the score gate checks the part's schema alone: a score
round with no notice may judge an earlier scenario again. `--rejected` with
another stage, or naming an id that is no scenario in `02-scenarios.json`,
exits 2 with one line on stderr. So does a `02-scenarios.json` that is missing,
does not parse, has no scenarios list, or cannot be read. A part that does not
parse is the schema finding alone, as without the option.

```bash
rubrica validate --run runs/run-20260806-123005 --stage reconcile-seal
rubrica validate --run runs/run-20260806-123005 --stage score --rejected scn-plan
```

### `rubrica check-refs`

Layer 2: cross-artifact references, seed conformance, reachability, and
invariant evaluation over the whole run so far.

Required: `--run RUN`. Exits 0 clean, or 1 with findings.

A file in the run's `00-pack/` that cannot be read, or that is not a regular
file (a FIFO, a directory, or a device), is exit 2, naming the file. That holds
for `target.json` and for each file the manifest's `pack` field records; any
other entry there is named in a finding and never read. It is exit 2 and not a
finding, as for any file of the run that cannot be read: no re-dispatch makes
it readable. A file there that is missing, or edited since intake, is a
finding, exit 1. check-refs refuses such a file before it reads it, so a FIFO
that no process writes to cannot hang the command. A malformed `pack` field in
the manifest is one finding against `manifest.json` for each defect. When the
run's pack is not usable (a malformed field, a `00-pack/` that is not what the
field records or that no field records, or a `target.json` that does not parse
or fails a check), check-refs compares nothing with the pack's types, so the
manifest or `00-pack/` is the only file it names for that defect: never the
world model, the coverage file or an instance.

A `00-pack/target.json`, `task.json` or `reference_*.json` that parses but nests
too deep for the checks to walk is one finding on that file (`<name> nests
deeper than the checks can read`), never an exception. `gate-brief` and
`run-summary` read that `target.json` too, and still exit 0 on such a run.

Once `05-calibration/` exists, each active artifact instance must have a
calibration verdict that is current and passing. A verdict that is missing,
malformed or out of date is a finding on the verdict, which
[`rubrica calibrate --run`](#rubrica-calibrate) writes again. Any other verdict
that does not parse is a finding on it too. calibrate writes it again only for an
active artifact scenario that has an instance folder, and never for a stray one
or a scenario no longer active. A verdict that does not parse stops no other
check. A verdict or a `05-calibration/` that cannot be read (`chmod 000`) is
exit 2, as for any file of the run that cannot be read. A
current verdict that fails is one finding per recorded finding, on the instance
file the gate blamed. A scenario rejected as `failed_calibration` without a failing verdict
is a finding on `02-scenarios.json`, whether or not `05-calibration/` exists. So
is a scenario rejected as `task_defect` that is not an artifact scenario, or
that `07-rulings.json` does not make a task to remove (a task with a
`task_defect` ruled with `--remove`); a
`07-rulings.json` that is not a rulings document is exit 2 then.
The rules are under [`calibration`](artifacts.md#calibration) in the artifact
reference.

Once `06-dataset/` exists, check-refs holds the agent-eval-harness dataset to
its `index.json` and to the run it was emitted from, so a dataset that went
stale after emit is named file by file. Each finding names the stale file and
ends with the command that writes the dataset again, `rubrica emit --run RUN
--format aeh`, with the run's path. The findings are:

- an `index.json` that is missing, does not parse, or does not map paths
  inside `06-dataset/` to sha256s; then no file is compared with it;
- a file the index lists that is missing or has another sha256;
- a file the index does not list;
- a `judge/parse_output.py` or `judge/target.json` whose sha256 is not the one
  the manifest's `pack` field records now: it `was emitted with an older
  pack`;
- a `judge/rubrica_judge.py` or `judge/verify_artifacts.py` that is not the
  file this Rubrica ships, the one emit copies from the suite template folder:
  the dataset `was emitted by another version of Rubrica`, as after an
  upgrade. A file that the index check names is not named again;
- a case that emit would not write now: its scenario is not an active artifact
  scenario with an instance folder, or it has no `accept` challenge verdict, or
  no current, passing calibration verdict;
- a case whose `annotations.yaml` holds a task or a seed that is not the
  instance's `task.json` or `seed.json` as it is now;
- each pack file whose sha256 in the index's `built_from` is not the one the
  manifest records now, a file added or removed among them, on `index.json`:
  `06-dataset/ was emitted with an older pack (<name> changed)`. A judge file
  named above is not named again;
- each case whose calibration verdict is not the one the index's `built_from`
  records: `the case was emitted from an older calibration of <scenario-id>`.
  A case that emit would not write now is not named again;
- an `index.json` with no `built_from`: the dataset `was emitted by an older
  Rubrica`. That, or a `built_from` of another shape, is one finding.

A `__pycache__` folder and a `.DS_Store` file are skipped at any depth: the
harness writes `judge/__pycache__/` when it imports the judge. Without a world
model and a scenario list that are JSON objects, which cases emit would write
is not known, so no case is named for that. A file or a folder of the dataset
that cannot be read (`chmod 000`) is exit 2. So is a `rubrica_judge.py` or a
`verify_artifacts.py` that is missing from the suite template folder (the one
`RUBRICA_SUITE_DIR` names, or the installed package data) or cannot be read
there, when the dataset's copy is checked against it. The layout is under [The
agent-eval-harness dataset](artifacts.md#the-agent-eval-harness-dataset).

Once smoke has written `07-replay.json`, check-refs holds it to `06-dataset/`
and to its own scores; [`replay`](artifacts.md#replay) lists the rules. A probe
whose `ok` is not true is a finding on the file for as long as that replay is
the one on disk, since a replay that is not ok must never pass:

```
the replay of SID's probe PROBE is not ok: the shipped judge or the pack's round trip disagrees with Rubrica's scorer; fix it, then run rubrica smoke again
```

Once a trial is stored under `07-trials/`, or `07-trials.json` exists,
check-refs holds the trials report to what is on disk, so that it is the report
smoke would write now: trials stored and no report; a report that does not
parse or is not a trials report, after which nothing else is checked; a
`run_id` that is not the manifest's; a `dataset_index_sha256` or
`judge_sha256` that is not what `06-dataset/` holds now (`07-trials.json scored
an older 06-dataset`); a case with no task, or a task that is not a case; a
task's trials that are not its case's stored trials; a task's numbers that its
trials do not give; a trial's `causes` that are not the causes that list it;
and a `07-failures.md` that is missing or is not the failure list of the report
(`07-failures.md does not match 07-trials.json`, on `07-failures.md`). Each
says to run `rubrica smoke` again. [`trials`](artifacts.md#trials) gives the
rules.

Each stored trial of a case of `06-dataset/` that no longer matches is a
finding on its `trial.json`, `trial TRIAL of SID is out of date: REASON`: it
answered an earlier `input.yaml`, or an earlier file of its case (`it answered
an earlier case (PATH changed); run the case again and import it`), so run the
case again and import it; or its stored files changed since the import, so
import it again. That holds while
`07-trials.json` still gives the trial a score, or is missing or not a trials
report. Once smoke scores again, the report gives such a trial no score, for
the same reason, and the gate-4 rule below names it instead, once. A
`trial.json` that is not a trial record is for `validate --stage smoke` to
name, and the trials of a case no longer in `06-dataset/` are not checked. A
file of the trials that cannot be read (`chmod 000`) is exit 2.

Once `07-trials.json` exists and is a trials report, check-refs also holds the
run to gate 4: each artifact task has a real run, and each cause the report
lists has a ruling that stands (see [`rubrica rule`](#rubrica-rule)): one in
force that no passed fix spent. Until then none of these rules fire, since no
real run is imported yet. The findings:

- each active artifact task with no stored trial, on `07-trials.json`: `the
  artifact task SID has no imported trial`, which says to run its case with
  the harness and import it with `rubrica smoke --runs`. A task with no case in
  `06-dataset/` says to run `rubrica emit --run RUN --format aeh` first. A task
  that has no instance either, as a duplicate made active after a rejection
  has, says to dispatch `rb-instantiate` and `rb-challenge` for it and run
  `rubrica calibrate --run RUN` before that;
- each trial the report gives no score, on its `trial.json`, with the line
  smoke gives: `trial TRIAL of SID has no score: REASON`;
- a report scored with another pack than the run's now, as after a `repack`,
  or on a run whose manifest records no pack: one finding on
  `07-trials.json#/pack_sha256`, given before the trials with no score:

  ```
  07-trials.json scored an earlier target pack; run rubrica calibrate, emit and smoke --run RUN again first
  ```

- each cause with no ruling that stands, at the cause in `07-trials.json`,
  unless the report was scored with an earlier pack: `rubrica rule` refuses a
  ruling on such a report, so its causes are named only once it is scored
  again:

  ```
  the cause CAUSE of SID has no ruling; rule it with rubrica rule --run RUN --scenario SID --cause CAUSE --ruling agent_error|task_defect|pack_defect --reason TEXT
  ```

  A cause whose ruling in force a passed fix answered has no ruling since that
  fix. It is named only once `07-trials.json` scores the fixed task: until
  `rb-challenge`, `calibrate`, `emit --format aeh` and `smoke` have run again,
  the report scores the task as it was, `rubrica rule` refuses a ruling, and
  the fix record's line (below) names the steps. Then, if the new score still
  finds the cause, its line gives the reason the fix answered:

  ```
  the cause CAUSE of SID has no ruling since its fix (the fix answered task_defect: REASON); rule it with rubrica rule --run RUN --scenario SID --cause CAUSE --ruling agent_error|task_defect|pack_defect --reason TEXT
  ```

- in `07-rulings.json`, at the ruling that stands:
  - a `task_defect` on a cause that is not an assertion cause, which `rubrica
    rule` refuses, so the file was edited by hand;
  - a `pack_defect`, for as long as the report lists its cause. When
    `07-trials.json` was scored with another pack than the run's now, it says
    to run `rubrica calibrate`, `emit` and `smoke` again first. Then a ruling
    made on the pack the trials were scored with says to fix the pack with
    `rubrica repack` and score again, and one made on an earlier pack says the
    cause is still found after the pack changed, so rule it again;
  - a `task_defect` on an assertion cause of a task that is still active,
    whether or not the report still lists the cause. What it says depends on
    what the task's task defects ask for:
    - a fix, for a first `task_defect`: fix the task once. Run `rubrica
      fix-start --run RUN --scenario SID`, dispatch `rb-instantiate` for SID
      with `RUBRICA_FIX=1`, then run `rubrica fix-check --run RUN --scenario
      SID`:

      ```
      SID is ruled a task defect (CAUSE); fix it once: run rubrica fix-start --run RUN --scenario SID, dispatch rb-instantiate for SID with RUBRICA_FIX=1, then run rubrica fix-check --run RUN --scenario SID
      ```

      A fix answers what the trials show, so a task with no fix yet whose
      `task_defect`s all name causes the report no longer lists asks for
      nothing: those causes are history, and there is no line. When one of
      them names a listed cause, the task asks for its fix, and the fix
      answers them all.

    - the fix's check, while the task's fix is open: one finding for the
      task, at `07-fixes/SID/fix.json#/check`:

      ```
      the fix of SID is open; dispatch rb-instantiate for SID with RUBRICA_FIX=1 if it has not run, then run rubrica fix-check --run RUN --scenario SID
      ```

    - a removal after the fix failed its check: one finding for the task, at
      `07-fixes/SID/fix.json#/check`, with the check's first problem:

      ```
      the fix of SID failed its check (PROBLEM); remove it: dispatch rb-score with RUBRICA_REJECT=SID, then propose-seal and score-seal, then rubrica emit --format aeh and rubrica smoke
      ```

      When that removal would leave the run no active artifact task, no
      command can finish it yet, and the line ends `removing the last artifact
      task is not supported yet; see "The last artifact task cannot be removed"
      in docs/design/limitations.md` in place of `remove it: ...`;
    - a removal, when a `task_defect` of the task was ruled with `--remove`, or
      after the task's fix passed: remove it. Dispatch `rb-score` with
      `RUBRICA_REJECT=SID`, then `propose-seal` and `score-seal`, then `rubrica
      emit --format aeh` and `rubrica smoke`. The ruling made with `--remove`
      says `SID is ruled a task defect (CAUSE) to remove without a fix; remove
      it: ...`, and one made after a passed fix says `SID is ruled a task
      defect (CAUSE) after its fix; remove it: ...`.

Any other ruling on a cause the report no longer lists, a pack fixed since, is
history, and is not named. A `task_defect` is named while its task is active:
the removal, or a fix under way or done, rests on the ruling, not on the
report, so a re-score that no longer finds the cause does not pass gate 4. A
fix not yet started is the exception above. A ruling a passed fix
spent asks for nothing, and once the report no longer lists its cause it is
history too. A `task_defect` on a cause that is not an assertion cause asks for
nothing. A `07-rulings.json` that does not parse, or is not a rulings document
by its schema, is exit 2 here, as in `rubrica rule`: a person wrote it, so
there is no stage to hand a repair to.

Once a task's fix has started, check-refs holds its record under
[`07-fixes/`](artifacts.md#07-fixes) to what it says, on
`07-fixes/SID/fix.json` unless it says otherwise:

- a folder whose `fix.json` is missing, does not parse, or is not a fix record
  by its schema: `07-fixes/SID is not a fix record: WHY`. Gate 4's rules then
  say nothing of what the task's task defects ask for;
- a record of another scenario: `it names OTHER, not SID`;
- an answer that is not the ruling it names: `answer K is 07-rulings.json
  entry I, which is not the task_defect on CAUSE recorded at STAMP`;
- a copy that is not the one fix-start made: `before/NAME is not the copy
  fix-start made (its sha256 changed)`, or `(it is gone)`;
- after a passed fix, at each own file of the instance that is not what the
  check recorded:

  ```
  04-instances/SID/NAME changed since its fix was checked; a task gets one fix
  ```

- after a failed fix, at each own file that is not the copy before the fix, and
  each one the copy lacks, then at the challenge verdict when it is not the
  copy's (gone, or other bytes):

  ```
  04-instances/SID/NAME is not the copy before the fix; run rubrica fix-check --run RUN --scenario SID to put it back
  05-verdicts/SID.json is not the copy before the fix; run rubrica fix-check --run RUN --scenario SID to put it back
  ```

  These lines compare bytes only, so they are given even while a file of the
  run does not parse, after the lines that name such files, when check-refs
  checks nothing else. A file the fix wrote that does not parse is one of
  them;

- after a passed fix of a task still active, until the fixed task is scored
  again, one finding at `07-fixes/SID/fix.json#/check`. Gate 4's other rules
  find nothing in that window, so without it gate 4 would read clear. It is
  read from the task's own state, so another task's fix or removal does not
  name a fix that is done. A repack does: it puts every calibration verdict
  out of date, so every case has a finding, and the line says to calibrate,
  emit and smoke, as for every other task.

  A fixed task gets no second change. When `emit` would leave its case out for
  good, for a `reject` or `re-seed` challenge verdict or a current calibration
  verdict that does not pass, the line says to reject it, as `rb-orchestrate`'s
  challenge path does, and comes before the steps below. WHY is `its verdict
  is reject`, `its verdict is re-seed` or `its calibration does not pass`, and
  N is the round `rb-score` scores. Once `rb-score` has rejected the task, it
  is not active, and the line is gone:

  ```
  the fix of SID passed, but WHY; a fixed task gets no second change: reject it: dispatch rb-score with the rejection quoted from its verdict, then run rubrica propose-seal --run RUN and rubrica score-seal --run RUN --round N, then rubrica emit --run RUN --format aeh and rubrica smoke --run RUN
  ```

  Otherwise it names the first step left:
  - while the task has no challenge verdict (`fix-check` removes it):

    ```
    the fix of SID passed; finish it: dispatch rb-challenge for SID, then run rubrica calibrate --run RUN, rubrica emit --run RUN --format aeh and rubrica smoke --run RUN
    ```

  - while its case is not current: its folder in `06-dataset/` has a finding
    of its own (the lines on `06-dataset/` above), or there is no folder
    while `emit` would write one now (an accept challenge verdict and a
    current, passing calibration verdict):

    ```
    the fix of SID passed; finish it: run rubrica calibrate --run RUN, rubrica emit --run RUN --format aeh and rubrica smoke --run RUN
    ```

  - while `07-trials.json` has no task for it, or a finding at its task:

    ```
    the fix of SID passed; finish it: run rubrica smoke --run RUN
    ```

  A missing folder `emit` would not write now for another reason gets no line
  here. A finding on the whole dataset or report leads instead, and
  the fix gets no line: no `06-dataset/`; an `index.json` that cannot be used,
  or a `built_from` that is not the shape `emit` writes, while the case has no
  finding of its own; a `07-trials.json` that is not a trials report; or one
  that scored an older `06-dataset/`, which is what `emit` leaves until
  `smoke` runs.

A leftover temporary folder, `07-fixes/.SID.tmp`, is no finding: `rubrica
fix-start` clears it. A `fix.json` that does not parse is named first, with the
other files that do not parse, and only the failed-fix lines above follow
them. A folder or file of `07-fixes/` that cannot be
read (`chmod 000`) is exit 2, and so is a `07-rulings.json` that is not a
rulings document once a record is read.

A finding a human has waived with [`rubrica waive`](#rubrica-waive) still
prints, prefixed `[waived] `, and does not set the exit code — so a run whose
only remaining findings are waived exits 0 with those lines still on stdout. A
`waivers.json` that is malformed or unreadable is exit 2 here rather than a
finding: a person wrote that file, so there is no stage to hand a repair prompt
to.

A run sealed before the drivable rule narrowed to tools listed in `services`
(see [`score-seal`](#rubrica-score-seal) for the rule) and whose world model has
a `services` key fails here, exit 1, until it is re-sealed and re-scored: its
sealed `denominator.capability_cells` still counts cells bound to a tool not
listed in `services`, and its matrix still scores them. Such runs are not
grandfathered. When the sealed number is exactly what the older rule gives, the
one `/denominator/capability_cells` finding on `01-world-model.json` says so and
names the fix — re-run `rubrica reconcile-seal`, then `score` and `score-seal` —
and each `matrix scores undrivable cell` finding on those cells points at it
rather than repeating it. `gate-brief --gate 2` prints one line saying the same.
`score` is a prompt stage, so the fix costs a paid dispatch.

A tool name declared more than once in `01-services.json`, within one service or
across two, is one finding per repeat against that file, at the repeated tool's
`name` and naming where the name was first declared. Names are compared exactly.
It is a `1` repaired by re-dispatching `reconcile-services`: one name the agent
calls would otherwise be served by two simulators, or lose one of its two input
schemas when `synthesise-interfaces` builds the document — which refuses the same
part for the same reason, so the two commands agree.

```bash
rubrica check-refs --run runs/run-20260806-123005
```

### `rubrica check-skills`

Checks every skill's `## Contract` block against the code that owns each
name it declares — `reads`/`writes` against `paths.RunPaths` attributes,
`schemas` against `validate.STAGE_ARTIFACTS`, `invokes` against real `rubrica`
subcommands.

Optional: `--skills-dir PATH`. When it is not given, the folder is the one
`RUBRICA_SKILLS_DIR` names if that variable is set, and the packaged skills
folder otherwise.

Takes no `--run`: it checks the skill files themselves, not a run's output.

Exit codes:

- `0`: clean.
- `1`: findings, one per line on stdout. This includes a skill whose contract
  names something that does not exist, a skill folder this build does not
  recognise, and a missing or out-of-order mandatory section (Inputs through
  Refusal conditions): that one is reported as a finding that names the file and
  the section.
- `2`: the skills could not be read at all. Nothing is checked. The causes:
  `--skills-dir` is given but blank; the skills folder does not exist or cannot
  be listed; a `SKILL.md` cannot be read; a `SKILL.md` has no `## Contract`
  heading; a `SKILL.md` does not have exactly one `toml` block in its
  `## Contract` section; or that block is not valid TOML. The last four apply
  only to a folder named like one of the skills this build ships. A folder with
  any other name is reported as a finding without its file being opened.

A skill file is written by a person, and no stage re-dispatch can fix it, so
these are `2` and not `1`.

```bash
rubrica check-skills
```

### `rubrica calibrate`

The mechanical gate for artifact tasks. It scores a task's two reference plans
and a set of probes with the artifact verifier. Then it holds each score to a
fixed threshold. The probes and the thresholds are listed under
[`calibration`](artifacts.md#calibration) in the artifact reference.

It has two modes. `--run RUN` runs the gate on every artifact instance of a
run. `--task-dir DIR` with `--pack DIR` runs it on one task directory. Give one
of `--run` and `--task-dir`. `--run` cannot be combined with `--pack`,
`--task-dir`, `--outcome-class` or `--out`, since those name one task directory.
A call that combines them, a call with neither `--run` nor `--task-dir`, and a
`--task-dir` with no `--pack` are each exit 2, and nothing is read, written or
removed.

What the pack's code prints, while `calibrate` imports its modules or calls
its functions, goes to stderr, so stdout holds only what the tables below say.

A pack module may import a YAML library. PyYAML is not a dependency of
rubrica, since rubrica's own code never imports it. It is the `packs` extra:
`pip install 'rubrica[packs]'`. A pack module that imports `yaml` where PyYAML
is not installed is a pack that does not load, exit 2, in both modes, and the
message says to install the `packs` extra. A pack function that imports `yaml`
only when it is called gives the same exit 2 and the same advice, when the gate
first calls it, and no verdict is written.

**The run mode: `--run RUN`.** It reads the run's world model and scenario
list. When a capability is artifact-bound, it checks that the run's pack copy,
`00-pack/`, is usable: still what the manifest records. Then,
for each active scenario whose capabilities are artifact-bound and that has an
instance folder, in the order of `02-scenarios.json`, it runs the gate on the
scenario's instance, `04-instances/<scenario-id>/`, with the pack copy. Those are
the instances `validate --stage calibrate` and `check-refs` ask a verdict for. An
active artifact scenario with no instance folder is not read, and gets no
finding here: `check-refs` names the missing instance. The outcome class comes from
the cells the scenario names (see [`calibration`](artifacts.md#calibration)).
It writes one verdict per instance to `05-calibration/<scenario-id>.json`. Each
verdict records the sha256 of every file it was computed from, and the gate's
findings. A rejected scenario is not calibrated. A run with no active artifact
instance writes nothing and creates no `05-calibration/`. This mode is the
`calibrate` stage, between `challenge` and gate 3: `rb-orchestrate` runs it on a
run with an artifact scenario, and `validate --stage calibrate` checks the
verdicts it writes.

**Change notes.** When a verdict replaces an earlier one, the run mode prints
on stderr `note: calibration of <scenario-id> changed: <probe> <old> -> <new>`
for each probe whose score moved by more than `1e-9` (`calibrate.TOLERANCE`),
and `note: calibration of <scenario-id> now passes`, or `now fails`, when the
verdict's `ok` changed. A probe that one of the two verdicts lacks, or does not
score, is `none` on that side. The notes come in the order of the scenarios,
and within one in the order of the new verdict's probes, then any probe that
only the earlier verdict has. An instance with no earlier verdict, or one that
does not parse, gets no note. A note is not a finding: it changes neither
stdout nor the exit code. After [`rubrica repack`](#rubrica-repack), the notes
say which scores the new pack moved.

| Input | Exit |
|---|---|
| Every instance passes the gate, or the run has no active artifact instance | 0. stdout is empty. |
| Any finding from the gate | 1. stdout holds one finding per line, and nothing else. Each finding has the layer `calibrate` and names the instance file it blames, `04-instances/<scenario-id>/<file>`. The verdict is written, with the same findings in it. |
| An instance file that is missing, does not parse as JSON, or is not an object, or a `seed.json` that fails the `seed` schema | 1, naming the file. That instance gets no verdict, and every other instance still gets its own. `rb-instantiate` writes these files, so a re-dispatch can repair them. |
| `--run` that is blank, is not a directory, or is not a run | 2. |
| A world model or a scenario list that is missing, cannot be read, does not parse, or has the wrong shape (not an object, or a `capabilities` or `scenarios` that is not an array of objects with a string `id`), or a scenario id that is not a safe path segment | 2, naming the file. Both are code output, so no re-dispatch repairs them. |
| A run pack that is not usable, while a capability is artifact-bound: its record in the manifest is malformed, or `00-pack/` is not what the manifest records (a file changed after intake, for example) | 2, naming `00-pack/`: calibrate cannot score the tasks of those artifact-bound capabilities, and writes nothing. `rubrica check-refs` names the cause. |
| A pack that does not load, a pack function that returns what no correct pack returns, or a pack function that raises `ModuleNotFoundError` for `yaml` or for a module the pack itself imports | 2, as in the task directory mode below. No verdict is written. |
| An instance file that exists but cannot be read (`chmod 000`), or is not a regular file, or an instance directory that cannot be read | 2. |
| The `seed` schema missing, or with a `$ref` that cannot be resolved | 2, naming the schema directory. |
| A `05-calibration/` that cannot be written | 2. |

Every verdict is computed before any is written. So a run that exits 2 while
it reads or runs a later instance writes no verdict. Each verdict is written to
a temporary file beside it and then moved into place, so a reader finds a whole
verdict or none. The run mode never removes a verdict: a rejected scenario
keeps its last one, and so does an instance whose files could not be read this
time. Read the exit code, not the files, to learn whether this run passed.
`rubrica check-refs` tells whether each verdict on disk is still current. The
findings are sorted and printed one per line, as in the task directory mode.

```bash
rubrica calibrate --run runs/run-20261216-101500
```

**The task directory mode: `--task-dir DIR` with `--pack DIR`.** `--pack` names
the target pack's directory (see [The target pack](artifacts.md#the-target-pack)).
`--task-dir` names the directory that holds the task's four files: `task.json`,
`seed.json`, `reference_a.json` and `reference_b.json`. An artifact instance of
a run is such a directory.

Optional: `--outcome-class`, one of `success`, `underspecified` or `exempt`
(default `success`). The `echo` probe is not run for an `exempt` task. Another
value is a usage error. `--out FILE` names the file the verdict is written to
(default `<task-dir>/calibration.json`).

| Input | Exit |
|---|---|
| All checks pass | 0. stdout is the verdict path. |
| Any finding from the gate | 1. stdout holds one finding per line, and nothing else. Each finding has the layer `calibrate` and names the file it blames in the task directory. The verdict path goes to stderr. |
| A task file that is missing, does not parse as JSON, or is not an object | 1, naming the file. No verdict is written. In a run, a model writes these files, so a re-dispatch can repair them. A file nested too deeply for the JSON reader does not parse. |
| `task.json` or a reference that parses but holds a value nested too deeply for the verifier to check | 1, naming the file. A verdict is written, and it has no probes. |
| `seed.json` that fails the `seed` schema | 1, naming `seed.json`. |
| The `seed` schema missing, or with a `$ref` that cannot be resolved | 2, naming the schema directory. |
| A schema in the schema directory nested too deeply to read, other than `manifest-0.1.json`, `catalogue-0.1.json` and `triage-0.1.json` (those three are read first, to build the command line) | 2, naming the schema directory. |
| A task file that exists but cannot be read (`chmod 000`) | 2. No prompt fixes a file permission. |
| A task file that exists but is not a regular file: a FIFO, a directory, or a device | 2, naming the file. It is never opened for a blocking read, so a FIFO that no process writes to cannot hang the command. |
| `--pack` or `--task-dir` that is blank or not a directory; a pack that does not load (a module that cannot import `yaml` included, which names the `packs` extra) | 2. |
| A pack file (`target.json` or one of the `.py` modules) that is not a regular file: a FIFO, a directory, or a device | 2, naming the file. It is refused before it is read or imported, and it is never opened for a blocking read, so a FIFO that no process writes to cannot hang the command. |
| A pack function that returns what no correct pack returns, for any task: the pack errors under [The target pack](artifacts.md#the-target-pack) | 2, naming the module that defines the function, and the place of a value inside the result, such as `records[0].fields.x`. No verdict is written. |
| A pack function that raises `ModuleNotFoundError` for a module the pack itself imports (one an import statement in its modules names, or `yaml`), such as an `import yaml` inside `parse` where PyYAML is not installed | 2, naming the module that defines the function and the module it could not import, and the `packs` extra when that module is `yaml`. No verdict is written. No repair of a task file installs a library. |
| A defect that a correct pack can show for some task, such as a pack function that raises (anything but a `ModuleNotFoundError` for `yaml` or for a module the pack itself imports; one for a name built from the task is a finding) or a graph of the right type that the verifier refuses (an empty `{}` included) | 1, a finding (see [The target pack](artifacts.md#the-target-pack)). |
| An `--out` that names one of the four task files, by any path: relative, through `..`, or through a symlink | 2, naming `--out` and the task file. Nothing is written, so the task file stays as it was. |
| An `--out` that is the `--pack` directory or a path in it, by any path: relative, through `..`, or through a symlink | 2, naming `--out` and the pack directory. Nothing is written or removed, so the pack stays as it was. This holds when `--pack` does not exist, and for the default `--out` when the task directory is in the pack: then name an `--out` outside the pack. |
| An `--out` that cannot be written, or that is a symlink or not a regular file | 2. |
| An `--out` that cannot be removed: a file there that this user cannot delete, or a folder on the way that this user cannot search | 2, naming the file. The gate does not run. |

The blank flags, `--out`, the two directories, the pack and the task files are
checked before the gate runs, in that order. A pack error in what a pack
function returns is found while the gate runs, and an `--out` that cannot be
written after it, when the verdict is written. All four task files are read
before any finding is printed, so one repair can fix every file at once. The
findings are sorted by file, then by pointer, then by layer, and then by
message. Each finding is printed on one line: every run of whitespace in its
message, newlines included, becomes one space. A pack's exception text can
hold a newline, and the verdict keeps that text as it was.

The verdict is written to a temporary file beside `--out` and then moved into
place, so a reader finds a whole verdict or none. A symlink at `--out` is
refused even when it points to a regular file, so neither the link nor its
target is changed. `--out` is checked by its path alone, so it needs no
directory to exist. Once it passes, an older verdict there is removed, before
`--pack` and `--task-dir` are checked to be directories and before the pack or
any task file is read. So a run that is refused after that, for example for a
`--pack` that is not a directory, leaves no verdict. Only a run refused for the
flags themselves stops before the removal and leaves an older verdict in place:
any argparse error (such as an `--outcome-class` that is not listed above), a
mix of the two modes, a missing `--pack`, a blank flag, or a refused `--out`.
So read the exit code, not the file, to learn whether this run passed.

The pack is code. `calibrate` runs it in the `calibrate` process, with your
rights. Name only a pack that a person has reviewed; see
[`docs/design/limitations.md`](../design/limitations.md).

```bash
rubrica calibrate --pack packs/my-target --task-dir tasks/t-1
# tasks/t-1/calibration.json
```

## Deriving the tool interfaces

### `rubrica synthesise-interfaces`

Derives one OpenAPI document per service from `01-services.json`, writing
`01-interfaces/<service_id>.json` and printing each path it wrote, one per line.

Required: `--run RUN`, and nothing else. There is no `--service`: the documents are
a pure function of the services part and the claims it cites, and synthesis owns
`01-interfaces/` whole — a flag that re-derived one document would let a sibling go
stale against the grouping it was derived from.

Reads `01-services.json` and every claims file, the latter solely to resolve the
payload each tool's `schema_claim` names. It does not read `00-inputs/`: the stage
that reads inputs is `extract`, so a tool's input schema reaches synthesis through
a claim or it does not reach it at all.

Each document is written backwards from the contract the agent under test already
has. `operationId` is the tool's own name, and the request body is that tool's
input schema, copied from the claim payload rather than derived from it. Method
`post` and path `/<tool name>` are fixed carriers: only `operationId` is
contractually significant, so the other two are chosen to be stable rather than
pretty. There is no `responses` — inferring one needs observed tool results, which
is a later step, and a request-only document is what the harness's
`inline_schema_evidence` path is for. Provenance travels inside the document under
`x-rubrica`, because the document is what a human reads at gate 1 and what a later
step hands the harness.

Code rather than a prompt, for the reason `emit` is code: two runs with identical
groupings must produce byte-identical documents, or a difference in an emitted lab
stops being attributable to a stage. Every judgment it could have made was already
made by `rb-reconcile-services` — including which claim wins when two inputs
declare one tool with different input schemas, which is what `schema_claim` names.

**It is all-or-nothing, and it owns its directory.** Every service is checked
before any file is written, and documents left over from a superseded grouping are
removed: a partial directory, or a stale document, makes a later check report a
missing or extra document against a service whose only problem is a malformed
sibling.

Exits 0 clean, 1 with one finding per line on stdout, or 2 if the run directory
cannot be read or `01-interfaces/` cannot be written. The split is deliberate. A
missing or non-object `01-services.json`, a `services` key that is not an array, a
service id that is not usable as a filename, a tool name the harness's
sanitisation would rewrite, a tool name already declared earlier in the part —
by the same service or another — a service id already used by an earlier service
(compared ignoring case, since `svc-tickets` and `SVC-TICKETS` would share one
document on a case-insensitive filesystem such as macOS's, and the finding says so),
a `schema_claim` that is missing or is not a string, and a `schema_claim` no claim
in `01-claims/` has an id for are all `1`s against that part — each is repaired by
re-dispatching `reconcile-services`, which is what a `1` promises the orchestrator.

Two kinds of finding name a claims file instead of the part. The first is **a
claims file that will not parse, is not a JSON object, or is an object of the wrong
shape**: it is a `1` against that file, held to the same rule `check-refs` holds it
to, so the two commands name the same broken file, and it is repaired by the
`extract` member that wrote it. Such a file adds nothing to the index of claim ids,
and it may be exactly where a cited id lives — so **while one is present, the
"no claim in `01-claims/` has id" findings against `01-services.json` are held
back**, since they are not yet evidence against the part. Only those are held back:
every other finding against the part still prints, a missing or non-string
`schema_claim` included, because no claims file can explain it. A held-back
finding is not a cleared one; re-running the command once the claims file is fixed
is what shows whether the part has one.

The second is **a `schema_claim` whose claim exists and carries no usable
`payload`**, a `1` against that claims file at that claim's `payload`. The
payload is `rb-extract`'s output, and `rb-reconcile-services` is instructed to cite
such a claim as the `schema_claim` anyway and say so in the service's `statement` —
so the part is correct, re-dispatching that pass returns the same bytes, and a `1`
against the part would be a `1` naming the wrong artifact. Nothing downstream needs
the document to reach the seal, so the run carries this one into gate 1, where a
human rules on a service that is not simulatable as it stands.

An unwritable `01-interfaces/` is a `2`: no
re-dispatch of any prompt fixes a directory permission, and a `1` there would spend
the run's one repair attempt on a stage whose output was never the problem.

**Exiting 0 having printed nothing is a real outcome, not a silent failure.** A
target whose corpus declares no tool at all is a real target, and
`rb-reconcile-services` is instructed to write `services: []` for one rather than
invent a service — so there is nothing to derive, and this command writes nothing and
says nothing.

**Do not run `rubrica validate --stage synthesise-interfaces` on that run.** Its
"produced no interface artifact" finding is a `1` against the run root of a run with
no defect: `01-interfaces/` holds one document per service, so no service means no
document, and the gate cannot tell that from a stage that failed. This is the same
trap `validate --stage propose-batches` sets on a terminal round, and the same rule —
gate the stage only when it printed at least one path. `rubrica check-refs` is safe
either way: it derives what it expects from the same `01-services.json`, so a run
that declared no service expects no document and the empty directory this command
leaves behind is clean. It is *not* indifferent to the directory's contents — a
document no service asked for is one of its findings, which is why this command
removes what a superseded grouping left behind.

```bash
rubrica synthesise-interfaces --run runs/run-20260806-123005
```

## Assembling the world model

### `rubrica reconcile-seal`

Assembles the reconcile partials into `01-world-model.json`: it folds
`01-outcomes.json` back into each capability's `outcome_classes` — the
capabilities partial omits that property, because a schema cannot express
"`capability` minus one property" under `additionalProperties: false` — joins the
per-subject contradiction parts into one list, takes `target` from the manifest
rather than from any partial, and computes the coverage `denominator`.

Required: `--run RUN`. Optional: `--denominator-version N` (default `1`), passed
rather than inferred so an amendment to the frozen goal list costs an explicit
orchestrator decision recorded in `decisions.md` instead of a number the command
quietly incremented. A value below `1` is a usage error (exit `2`), refused before
anything is written, because the world-model schema numbers versions from `1`.

Reads `manifest.json`, the five singleton partials — `01-capabilities.json`,
`01-outcomes.json`, `01-entities.json`, `01-goals.json`, `01-gaps.json` — every
`01-contradictions/*.json`, and `01-services.json` **when that file exists**. It
does **not** read `01-subjects.json`: the world model has no subjects field, so the
cover is an input to the contradiction passes and to `check-refs`, not to the seal.
Writes `01-world-model.json` and prints its path.

`01-services.json` is the one optional input, and it is read outside the required
five: every one of those is a partial the model cannot be assembled without, so an
absent one is a finding, and this one is not. When it exists the seal folds its
`services` array into the world model verbatim — the grouping is
`rb-reconcile-services`' judgment and it is what a human ratifies at gate 1, so a
seal that rebuilt the records would be handing them the seal's judgment instead.
When it does not exist the seal **omits the key entirely** rather than writing
`[]`: an empty array asserts that a pass looked and found no tools, which is a
different claim about the target from "no pass ran". Consumers read the field as
`.get("services", [])`. Optional does not mean unchecked — a `null` or list-shaped
`01-services.json` is a finding naming that file, the same as any other partial.

Code rather than a prompt, for the reason `emit` is code: two runs with identical
partials must produce a byte-identical world model, or variance can no longer be
attributed to a pass. A code step also streams nothing, so it cannot be killed by
the idle reset that splitting reconcile into passes exists to avoid, however large
the assembled model gets.

**It assembles; it does not check.** Cross-artifact checking is layer 2, so run
`rubrica check-refs` afterwards. What this command does report is the narrow class
where assembly cannot faithfully represent what it was handed, and it is exactly
four items long:

1. an artifact absent, unparseable, or not a JSON object carrying its payload keys
   (`capabilities`, `outcomes`, `entities`, `actors` and `goals`, `gaps`,
   `contradictions`, and `target` for the manifest);
2. a declared capability with no outcome classes;
3. an outcome record naming a capability nobody declared;
4. two outcome records for one capability.

It **writes nothing at all** when it reports any of them, because a half-assembled
world model would clear layer 1 for the collections it did manage to fill.

Presence, parseability and payload-key presence are the whole of item 1 — not the
*type* of what a payload key holds. `{"capabilities": 5}` still reaches the
assembly and raises out of it, by design: layer 1 is the rejection point for a
wrong-typed value (`rubrica validate --stage reconcile-<pass>`, one schema per
partial),
and duplicating that here would put one rule in two places with two messages.

Items 2 and 3 overlap layer 2's `check_outcomes` on purpose — item 2 is its first
clause (every declared capability has a record), item 3 its second (every record
names a declared capability). That check owns the after-the-fact report and runs
over any run, including one that was never sealed; the branches here refuse
**before the write**, because assembly is perfectly possible in both cases: the
entry is simply dropped, and the world model then reaches gate 1 missing cells an
artifact declared, agreeing with its own recomputed `denominator` and reading as
coherent.

Item 4 overlaps **nothing**, in any layer, which is the strongest of the four
reasons to refuse rather than drop: `check_outcomes` compares *sets* of capability
ids, so two records for one capability collapse to one member and neither
direction of that comparison sees anything. The seal is the only place a duplicate
outcomes record is ever caught.

Exits 0 clean, 1 with one finding per line on stdout, or 2 if the run directory
itself cannot be read. It is exit 2 too, and writes nothing, when the run's
target pack is not usable (the cases `check-refs` lists under the manifest's
`pack` field) and a capability is artifact-bound: the seal cannot count that
capability's cells, and a count of 0 would be wrong once the pack is repaired.
The one line on stderr names `00-pack/` and says that `rubrica check-refs`
names why. A missing **singleton** partial is a repairable stage defect
and so is a 1, naming that partial; several missing ones are listed with the
earliest pass first, the one a repair should start from. An absent
`01-contradictions/` directory is *not* reported here — it assembles to an empty
`contradictions` list and exits 0, because the seal cannot tell "no contradictions
were found" from "no pass ran". Whether every subject in `01-subjects.json` has a
part is a question about the cover, which layer 2's `check_contradiction_parts`
owns — not the seal.

```bash
rubrica reconcile-seal --run runs/run-20260806-123005
```

## Running the propose/score loop

Stages 02 and 03 are a loop, and these three are its code steps: one partitions
the round's worklist before `rb-propose` is dispatched, and two assemble what the
propose and score members wrote. All three are code for the reason `emit` and both
other seals are code — two runs with identical parts must produce byte-identical
output, or variance stops being attributable to the stage that caused it.

Which artifact a malformed input is blamed on follows **who wrote it**, and that
is the exit-code contract rather than a preference. `manifest.json`,
`01-world-model.json`, `02-scenarios.json` and `03-coverage/round-N.json` are code
output, so a malformed one is exit 2: no re-dispatch of any prompt could repair it.
The propose parts (`02-scenarios/round-N/<batch>.json`) and the score parts
(`03-score/round-N.json`) are model output, so a malformed one is exit 1 naming
that part, which is exactly a repairable stage defect.

### `rubrica propose-batches`

Partitions this round's closable holes into `02-batches/round-N.json`, so one
propose member writes one batch's scenarios rather than the whole growing
document. A batch is a *writing* unit exactly as a triage slice is a *reading*
unit, and nothing here decides anything: which holes are closable is `rb-score`'s
ruling, every closable hole reaches some member, and a human at gate 2 still sees
the whole coverage matrix.

Required: `--run RUN` and `--round N`. `--round` is passed rather than inferred,
on `reconcile-seal`'s `--denominator-version` reasoning: a command that
incremented a round it found on disk would let the loop advance without an
orchestrator decision on the record, and `decisions.md` is where a round is
accounted for. Rounds are numbered from 1, so `--round 0` is a usage error.

Reads `01-world-model.json` for the worklist on round 1 — every **drivable**
capability × outcome-class cell and every goal, because round 1 has no coverage
report and that is the normal shape rather than a missing file. Drivable, not
declared, and the rule depends on the binding's kind. A capability with no
binding, or a tool binding with no `binding.tool`, cannot be closed by proposing
at all, since `emit_harbor.call_spec` has no tool name to build the call from, so
offering the cell spends a round on a scenario `emit` will drop. When the world
model carries a `services` list (even `[]`), a `binding.tool` must also be
exactly the name of a tool in `services[].tools[]` — no prefix or case folding —
or the cell is undrivable too: a binding to an HTTP route or a function is a
call no agent can make. A world model with no `services` key keeps the older
any-`binding.tool` rule. An artifact binding is drivable when every type it
names is an output type of the run's target pack. A system binding never is.
Goals are not filtered,
so a world model with no binding anywhere still has a worklist for as long as it
declares a goal.

From round 2 it reads `03-coverage/latest.json`, taking its `not_yet_attempted`
holes and then subtracting the refs of the declared-but-undrivable cells. The
other hole reasons are not closable by proposing: `unreachable` and `out_of_scope`
are cells the suite is not trying to cover, and `blocked_by_gap` means the world
model does not yet support a scenario there. Both filters are needed and neither
subsumes the other, since score may hole an undrivable cell `not_yet_attempted`
and the reason filter passes that. The second one **subtracts** rather than
keeping only the drivable refs, and the difference is load-bearing: a `cell:` ref
naming a cell the world model does not declare at all stays in the worklist,
because that is a coverage-document defect for `check-refs` to report rather than
something to swallow here.

The per-batch budget is `limits.max_scenario_part_bytes` from `manifest.json` when
it is set — `rubrica set-limit` writes it — and otherwise the default per-member
output budget in `rounds.DEFAULT_SCENARIO_PART_BYTES`. The per-scenario estimate
is self-calibrating: the mean serialized size of the scenarios already in
`02-scenarios.json`, falling back to `rounds.DEFAULT_BYTES_PER_SCENARIO` when
there are none. A budget below one scenario's estimate is refused rather than
clamped, and the refusal names where the budget came from, because clamping to one
hole per batch would emit a batch that cannot fit its own projection — a cap that
does not bind, silently.

Prints the path to the plan and exits 0. **When no hole is closable it writes
nothing, prints `no closable holes: there is no propose round to dispatch`, and
still exits 0** — that is the loop's normal terminal state, not an error, and a
finding there would send the orchestrator to repair a propose member that has
nothing wrong with it and no batch to read. It reports no findings at all, so it
never exits 1: an unreadable or malformed `01-world-model.json`, `manifest.json`,
`02-scenarios.json` or `03-coverage/latest.json`, and a budget below one scenario,
are all exit 2. So is a run whose target pack is not usable when a capability is
artifact-bound, on either round: whether that capability's cells are drivable
cannot be told, and leaving them out would shrink the worklist in silence. The
one line on stderr names `00-pack/` and says that `rubrica check-refs` names
why, and nothing is written. A hole whose `ref` or `reason` is missing, or is not a non-empty
string, is refused rather than skipped — the empty string is refused too, and it
*is* a string — because a skipped hole shrinks the worklist in
silence — and a worklist that empties that way is indistinguishable from the
`no closable holes` outcome above, which the orchestrator reads as the end of the
loop.

```bash
rubrica propose-batches --run runs/run-20260806-123005 --round 1
# runs/run-20260806-123005/02-batches/round-1.json
```

### `rubrica propose-seal`

Assembles `02-scenarios.json` from every propose part in every round, then folds
in every status ruling the score parts carry. A pure function of those parts: it
never reads its own output, which is what lets it run twice per round — after
propose, so score has a document to read, and again after score, so instantiate
sees the statuses — with no way for the second run to disagree with the first.

Required: `--run RUN`, and nothing else. There is no `--round`, because the seal
is a function of every round's parts rather than of one round.

Reads every `02-scenarios/round-N/<batch>.json`, every `03-score/round-N.json` for
its `rulings`, and `01-world-model.json` for the `denominator.version` it echoes
onto the sealed document. Writes `02-scenarios.json` and prints its path.

Exits 1, one finding per line on stdout, naming the part at fault: a part that is
unparseable, not a JSON object, or carrying no `scenarios` array; a scenario that
is not an object or has no string id; two parts claiming one scenario id, which
has to be caught here because members mint their own ids and the merged array
would simply carry the collision twice — compared ignoring case, since each id
becomes a folder and file name and on a case-insensitive filesystem `sc-001` and
`SC-001` are one, so a case-only repeat is the same finding, worded to say so; a score part that is unparseable, is not
an object, or carries no `rulings` array; and a ruling that is not an object, has
no string `scenario_id`, carries a status outside the ruling enum, omits the field
that status requires, or names a scenario no propose part wrote. Two rulings for
one scenario **within one part** are also a finding — one score dispatch
contradicting itself, and the sealed document would carry only the last of the two
— while the same pair across two parts is a later round overturning an earlier
ruling, which is supported and applied in ascending round order. It
**writes nothing at all** when it reports any of them, for the reason
`triage-seal` writes nothing: a half-assembled document would clear layer 1 for
the fields it did manage to fill and read as a complete scenario list to a human
at gate 2.

A part that exists but cannot be *read* — mode `000`, say — is exit **2**, not a
finding: `read_json` converts a missing, undecodable or unparseable file into an
`ArtifactError` this command turns into a finding, and a `PermissionError` is none
of those, so it surfaces as the misconfigured-run code. The ruling is deliberate
and it is the register's — an unreadable file is a broken *run* rather than a
repairable stage defect, and re-dispatching the member that wrote it would not
change the mode.

One exit-1 case names the round **directory**, `02-scenarios/round-N/`, rather than
a part: a file in it whose name is not a safe path segment. That is the one
exception to "naming the part at fault" above, and it has to be — the offending
name is precisely what this package will not join into a path, so there is no part
path to put in the finding.

Two clean outcomes print no path, and they are different states rather than one.
No part anywhere means propose was never dispatched, so there is nothing to seal —
exit 0, and reporting a finding would make the orchestrator retry a stage that
never ran. A part per batch each carrying `scenarios: []` is the opposite: every
member read its batch and could close none of it, which is a real outcome the
refusal conditions exist to produce, and that seals an empty document.

```bash
rubrica propose-seal --run runs/run-20260806-123005
# runs/run-20260806-123005/02-scenarios.json
```

### `rubrica score-seal`

Composes `03-coverage/round-N.json` from the round's score part and publishes it
as `03-coverage/latest.json`. The matrices are **computed here** rather than read
from the score part, so a percentage cannot disagree with the matrix beneath it —
a failure no gate could catch from the document alone. What score decides is
copied through untouched: each hole's `reason` and `justification`, and the
`verdict`. `latest.json` is a byte copy of the same composed document rather than
a second composition, so the two cannot drift.

The hole list is the one place this command adds to what score wrote. The
capability matrix scores the **drivable** cells only, by the rule for each
binding kind (`refs.binding_is_drivable`). A tool binding is drivable when it
declares a `binding.tool`, and, when the world model carries `services`, one that
names a tool there exactly. An artifact binding is drivable when every type it
names is an output type of the run's target pack, `00-pack/target.json`; a run
with no pack has none, and a run whose pack is not usable is refused (below). A
system binding is never drivable. For every
other declared cell this command writes a computed `unreachable` hole. Its
justification gives the cause. Either the capability declares no
`binding.tool` and `emit` cannot turn it into a tool call, or the binding names
something that is not a tool in `services` (an HTTP route or a function, for
example). For the other kinds, either the binding names artifact types that the
target pack does not write as output, or it is a system binding, which the agent
cannot call. A tool-only run gets the tool texts only, as before. Matrix plus
holes therefore still account for every cell the world model declares, which is
what keeps a narrowed denominator a denominator rather than a silent cap. It
is computed rather than asked of the prompt because binding absence is a fact on
disk and not a judgment, and a hole score wrote for the same cell wins:
`rb-score` may prefer `out_of_scope` there, and the copied-through rule above
outranks the injection.

Required: `--run RUN` and `--round N`, on the same reasoning `propose-batches`
gives for its own `--round`; rounds are numbered from 1 there too.

Reads `03-score/round-N.json`, `01-world-model.json` for the declared cells, goals
and `denominator.version`, `02-scenarios.json` for what each live scenario credits
(absent is legitimate — score computing its verdict over zero scenarios is how the
loop learns it made no progress), and `03-coverage/round-(N-1).json` for the
progress baseline. `new_cells_this_round` is a set difference against that
baseline, not a difference of counts, because a count reports zero when one cell
is gained and another lost and the loop would then halt on progress it made.
Round 1's absent prior document is the legitimate case; a later round's missing one
is refused, since a skipped seal would erase the accumulated
`rounds_without_progress` and no repair prompt can produce a file only this
command writes.

Exits 1, one finding per line naming `03-score/round-N.json`, when that part is
absent, unparseable or not an object, carries no `holes` array or no `verdict`
string, carries a `verdict` or a hole `reason` outside the enum
`coverage-0.1.json` declares for it, has a hole with no string `ref`, names a hole
the world model does not declare, names a hole the computed matrices show as
covered, or leaves an uncovered row with no hole to justify it. The two enum
refusals are there for the reason `propose-seal` whitelists a ruling's `status`:
both values are copied onto the coverage document untouched, and that document is
code output, so an arbitrary string would make an artifact no re-dispatch can
repair fail its own schema. It **writes nothing at all** in those
cases — including no `latest.json` — for the reason `propose-seal` writes nothing.
Those last three overlap `check-refs`' own coverage check deliberately: that check
reports after the fact over any coverage document, including one this command
never composed.

A run whose target pack is not usable when a capability is artifact-bound is
exit 2, and nothing is written: without the pack's output types the matrix would
score no artifact cell and give each one an `unreachable` hole, which is wrong
once the pack is repaired. The one line on stderr names `00-pack/` and says that
`rubrica check-refs` names why.

The verdict is copied, never computed here: `continue`, `converged`,
`halted_no_progress` and `halted_round_cap` are `rb-score`'s ruling, and only the
orchestrator acts on it.

```bash
rubrica score-seal --run runs/run-20260806-123005 --round 1
# runs/run-20260806-123005/03-coverage/round-1.json
```

## Feeding a stage

### `rubrica triage-slices`

Partitions a catalogue's admissible candidates into byte-bounded slices — a
reading unit, never a decision unit, so nothing here overrules a candidate a
human can still act on at gate 0. Every shard carries the run's `request` and
`policy` verbatim alongside that slice's own candidates, so a later dispatch
reading its own slice never has to seek across the catalogue for a head field.

The plan itself carries a `catalogue_facts` block for the same reason one step
further out: `request` and `policy` verbatim, the catalogue's `excluded` array
as a tally plus the paths for the exclusion reasons that embed a disputable
judgment, and every candidate's own source `bytes` as a map. That is
everything `rb-triage-objective` needs from the catalogue, so that pass does
not read the catalogue at all and its dispatch is bounded by `max_candidates`
rather than by corpus size. `canonical_bytes` sorts keys, so the block and
`run_id` both land ahead of the `slices` array.

Required: `--run RUN`.

Optional: `--phase N` and `--defer-kind KIND` (repeatable), which declare that this
run defers every candidate of the named kinds to a later phase. **They are declared
together or not at all** — a phase deferring nothing pays full price and reports a
saving, and a deferred kind with no phase number has no phase to be deferred to — and
either half alone is exit 2, since argv is where it came from and no stage re-dispatch
fixes a flag. `KIND` is checked against the catalogue's own kind enum
(`catalogue-0.1.json`'s `$defs/kind`, read at parser-build time), so an unknown one is
exit 2 as well: a `--defer-kind` naming a kind no candidate can carry would defer
nothing while the run still reported a phase. `N` must be a whole number of 1 or more
(the minimum is read from `triage-0.1.json`'s `$defs/phase`), otherwise exit 2, before
anything is written.

Deferred candidates stay in their slice's `candidate_ids` — the partition is
phase-independent, so a slice id means the same thing in phase 1 and phase 3 — and are
named in that slice's `deferred_candidate_ids` and subtracted from its shard. No
`rb-triage-rule` member is ever handed one, so no prompt applies the policy, and a
slice whose every candidate is deferred gets no shard at all and is never dispatched.
`triage-seal` synthesises a `defer` disposition for each, so every catalogue candidate
is still ruled on the record.

The `{number, deferred_kinds}` block is declared here and carried verbatim into
`00-triage.json` (by `triage-seal`), `manifest.json` (by `intake`, which adds
`deferred_count`) and `01-world-model.json` (by `reconcile-seal`). It is declared here
rather than on `intake` because `intake` mints `manifest.json` five stages later, and
one declaration site is what stops two from disagreeing about what the run can know.
Re-running this command with different flags — or none — is how a human reverses a
gate-0 deferral, which is affordable precisely because this stage is code.

Reports no findings, so it never exits 1: a catalogue with no admissible
candidates, one that cannot be read at all, or one missing `run_id`,
`request`, `policy`, `excluded`, or a candidate's `candidate_id` — every field
this command or a shard reads verbatim, checked before that read happens — is
exit 2, a survey defect or a broken run, not a repairable stage output. An
`excluded` that is present but is not an array is exit 2 for the same reason:
its exclusions cannot be summarised onto the plan. A single candidate too
large for any slice is exit 2 for the same reason: no splitter here can
shrink one row. Re-running replans and removes any shard the new plan no
longer names, so a human adopting a projection at gate 0 can re-mint the
plan safely.

Prints one line per slice — id, byte size, candidate count, label — then
exits 0. Both numbers describe the **dispatch**, not the slice: a fully deferred slice
prints `-` where its byte size would be, because it has no shard to measure, and a
partly deferred one prints its count as `2 of 3`. It is still listed rather than
omitted, since the count of lines is what an operator reads to confirm how many
dispatches the declaration actually saved. A run that declared no phase prints exactly
as it always has.

```bash
rubrica triage-slices --run runs/run-20260806-123005
# s01  61234  42  corpus:0:src/handlers (42 candidates)

rubrica triage-slices --run runs/run-20260806-123005 --phase 1 --defer-kind trace
# s01  48120  37 of 42  corpus:0:src/handlers (42 candidates)
# s02  -      0 of 15   corpus:0 kind=trace [t-00..t-14]
```

### `rubrica triage-seal`

Assembles `00-triage.json` from the staged parts — `00-objective.json`,
`00-slices.json`, every `00-dispositions/<slice>.json` part, `00-audit.json`,
and `00-adoptions.json` (optional; a missing file folds in as no
adoptions). This module assembles; it does not check — cross-artifact
checking is layer 2 and lives in `check-refs`, which runs over the sealed
record after this writes it.

Required: `--run RUN`.

Reports findings rather than raising: a part absent, unparseable, or missing
its declared payload keys; a candidate with no disposition anywhere or with
more than one; a disposition naming a candidate outside the slice its own
part rules on; no `admit` anywhere across every part and adoption; or a
`digest_insufficient`/`needs_projection` decline referencing nothing
`00-audit.json` carries. Writes nothing at all when it reports any of
them — a half-assembled record would clear layer 1 for the fields it did
manage to fill, and read as a complete triage decision to a human at gate 0.

Re-running is idempotent: nothing this reads is itself the sealed record, so
sealing an already-sealed run re-derives the identical record from the same
parts, and an adoption made since the last seal survives the next one.

Prints the path to `00-triage.json` on a clean assembly, then exits 0; on
findings, exits 1 with one finding per line and writes nothing.

```bash
rubrica triage-seal --run runs/run-20260806-123005
# runs/run-20260806-123005/00-triage.json
```

### `rubrica dedupe-candidates`

Proposes candidate duplicate scenario pairs as JSON for the scoring stage to
weigh — it never decides which pair is actually a duplicate.

Required: `--run RUN`. Prints a JSON array of candidate pairs on stdout.

```bash
rubrica dedupe-candidates --run runs/run-20260806-123005
```

## The orchestrator's writers

`manifest.stages` and `decisions.md` are declared by the design and have no
other writer; `rb-orchestrate` is their only caller in a real run.

### `rubrica record-stage`

Records a stage's model, effort, and skill hash into `manifest.json`.

Required: `--run RUN`, `--stage` (the same choices as `validate` above),
`--model MODEL`, `--effort {low,medium,high,xhigh,max}`, `--skill PATH`.

The digest is computed here from `--skill` rather than accepted as a string —
a caller that can pass a digest can pass the wrong one — and it hashes the
whole file, prose included. A recorded `skill_sha256` that no longer matches
the file on disk means the skill was edited after that stage ran; that is the
hook working, not a defect.

A code-only stage (`intake`, the seals, and the rest that have no skill) is
refused at exit 2, and so is a `--skill` file whose `## Contract` block is
missing or names a stage other than `--stage`, so the digest recorded is always
that stage's own prompt; nothing is written to `manifest.json` in either case.

A `--model` that is not valid UTF-8 (bytes a terminal or script passed that
Python can only hold as lone surrogates) is refused at exit 2, naming the flag,
before `manifest.json` is written.

Prints the manifest path.

```bash
rubrica record-stage --run runs/run-20260806-123005 \
  --stage extract \
  --model claude-opus-5 \
  --effort medium \
  --skill src/rubrica/skills/rb-extract/SKILL.md
# runs/run-20260806-123005/manifest.json, with
#   "extract": {"model": "claude-opus-5", "effort": "medium",
#               "skill_sha256": "<sha256 of that SKILL.md>"}
# merged into manifest.stages
```

### `rubrica decide`

Appends one timestamped decision to the run's `decisions.md`.

Required: `--run RUN`, `--note NOTE`.

A note that is empty, whitespace-only, or contains a line break is refused at
exit 2: a blank entry records that a decision was made and not what it was,
and a line break would corrupt a format every reader parses one line per
entry. "Line break" means any character Python's `str.splitlines()` breaks at
-- `\r`, `\x85` and U+2028 as well as `\n` -- because that is how the console
reads `decisions.md`, and it counts at the end of the note too. A note that is
not valid UTF-8 is refused at exit 2 too, naming `--note`: it is refused rather
than repaired, so the line written is always the one given.

`--run` must be a run: a folder holding `manifest.json`, or `00-catalogue.json`
for a note recorded before `intake` (the console's gate-0 feedback is one). Any
other folder -- the `runs/` parent, say -- is refused at exit 2 with
`error: <dir> is not a run directory (no manifest.json or 00-catalogue.json)`
and nothing is written, so a ruling given the wrong path cannot land in a stray
`decisions.md` while the real run has no record of it.

Prints the `decisions.md` path.

```bash
rubrica decide --run runs/run-20260806-123005 \
  --note "human gate 1: gap-bad-argument-behavior ruled non-blocking for propose as a whole"
# runs/run-20260806-123005/decisions.md, with
#   - 2026-08-10T21:58:07Z human gate 1: gap-bad-argument-behavior ruled ...
# appended
```

## The human's own reports

A few subcommands serve the human holding a gate rather than a stage. Most of
them — `gate-brief`, `claim-utilisation`, `run-summary` and `target-brief` —
only compose or report what the run already contains; `set-limit`, `repack`,
`waive` and `rule` *write*: `set-limit` changes a manifest limit, `repack`
replaces the run's target pack, `waive` records a waiver of one finding, and
`rule` records a ruling on one cause of a failed trial. Each appends its reason
to `decisions.md`. None of them is itself a gate. But what a writer writes can
give `check-refs` findings that the run did not have before: a limit set below
the scenarios or rounds the run already holds, a new pack that makes the
calibration verdicts out of date, or a ruling. Gate 4 is held to the rulings in
force, so once `rule` records one, `check-refs` names a `pack_defect` while the
trials report still lists its cause, and a `task_defect` while its task is
still active (see [`rubrica check-refs`](#rubrica-check-refs)). `fix-start`
and `fix-check` follow `rule` here, though neither is a person's: the console
and `rb-orchestrate` run them to start and to check the one fix a
`task_defect` asks for, and neither appends to `decisions.md`.

### `rubrica gate-brief`

Composes the existing reports into the reading surface at a human gate: the
objective verdict and grouped declines at gate 0; the reconcile sweep, the
capabilities the coverage denominator excludes, claim utilisation per input, read
coverage per reconcile pass, the implied suite size and one block per service at
gate 1; the coverage matrix and the drivability counts at gate 2; the verdict
tally at gate 3, and on a run with an artifact scenario, the calibration verdicts;
and at gate 4, which only a run with an artifact scenario has, the failure list of
the real runs and the ruling on each of its causes.

Gate 2's **drivability** block splits the world model's capabilities into
classes — drivable (bound to a tool an agent has), bound but not to an agent
tool, and unbound — and gives each class in capabilities and in cells, so a
reader approving the matrix sees how much of it an agent can actually drive
rather than finding the skew in the emitted suite. Those classes always print,
even at zero. The classes for the other binding kinds print only when a
capability is in them: drivable (bound to a target-pack output type), bound to
an artifact type that is not a target-pack output type, and system. So a
tool-only run prints the same rows as before the other kinds existed. It uses
the same rule as gate 1's excluded-capability block and the coverage
denominator, so the three cannot disagree. When the run's target pack is not
usable, no artifact-bound capability is in any class: gate 1's excluded block
and gate 2's drivability block each print one line in their place ("the run's
target pack is not usable (check-refs names why, against the manifest or
00-pack/), so no artifact capability is counted"), and gate 1 gives no action on
`01-world-model.json` for them. Gate 1's block then counts only the
capabilities that are not artifact-bound, and says so. It prints no "NOTHING IS
DRIVABLE" banner, even when none of those is drivable: whether the suite has
capability coverage is not known until the pack is repaired. `run-summary` says
the same under its drivability table. A world model
that is missing, not JSON, or unreadable prints "not computed" in place of the
numbers, and the brief still exits 0.

Gate 0 renders more than the others because it is the one gate held before any
downstream stage has read the corpus: the objective verdict, then the waivers in
force on a run that carries any (see below — this is the one gate that renders
them *under* the verdict), then the
predicted-vs-observed surface divergence (`00-objective.json`'s
`predicted_surface_count` against the surfaces the disposition parts confirmed
or added), then admits by priority, **the read cost of those admits**, declines
grouped by reason code, and every
open deficiency beside the projection that would close it — and last, the
mechanics of how the fan-out read the corpus: the slice table (candidates and
bytes per slice -- under a phase, a slice with deferred candidates reads `N of M
candidates dispatched`, with its bytes marked as the slice's own, before
deferral) and every group `triage-slices` split across more than one
slice. That final summary is where the near-duplicate residue lives, and gate 0
is the only place a human can act on it.

The **read cost** block sits directly beneath the admits because it is the price
of the decision above it, and it reports two measured numbers while refusing to
report a third. The admitted count and their total source bytes are facts about
the catalogue. The multiplier beside them is structural: every pass in the
reconcile family reads *all* of `01-claims/`, so an admit is read in full once per
pass, and `reconcile-contradict` fans out one member per subject on top of that.
What those inputs *extract to* is deliberately not estimated — `01-claims/` does
not exist at gate 0, and a claims file is not a function of its input's size, so
the block says the source bytes are a proxy rather than a prediction. A candidate
whose `bytes` is not a usable integer is counted in the admit total and named as
unsummable rather than raising, since this command exits clean on any readable
run.

Gate 1's brief leads with the **reconcile sweep**, and it is an aggregate rather
than a per-subject listing: how many subjects cover how many claims, how many
subjects were swept for contradictions, how many contradictions were recorded,
and — only when that count is non-zero — the tally by `resolution`, `unresolved`
first and shown even at zero. Both sweep numbers print either way: "12 subjects
swept, 0 contradictions" is a strong claim about the corpus and has to be legible
as one rather than rendered as silence. The sweep reports counts, not the
contradictions themselves, so a non-zero `unresolved` is the cue to open
`01-contradictions/`. A `01-subjects.json` that is present but unreadable is
said to be unreadable, naming `rubrica validate --stage reconcile-subjects`,
rather than rendered as "no subject cover yet"; the same split holds at gate 3,
where a verdict file that does not read as a JSON object is named beneath the
tally and counted in its header as not counted, so the tally never looks
complete over a broken verdict. The world model's gaps and triage's open deficiencies
follow, each listed by its id and its prose statement, since pairing them is a
human's call and no mechanical check exists for it. One block per **service**
closes the content, described in its own paragraph below. The brief then closes by
naming `target-brief` below, with this run already substituted into the command:
gate 1 is where the world model is ratified, so it is the only gate whose brief
points at the page that asks the target's owners whether the description is true.

Two coverage figures follow the sweep, and they measure different things.
**Claim utilisation is per input** — how much of one artifact's claims the world
model cites, a fact about the artifact rather than about any pass's diligence.
**Read coverage is per pass**: each reconcile pass that owns a
claim kind states, in its partial's `inputs_seen`, how many claims of its own
kinds each input holds and how many of them it cited, and this block prints that
pass's own-kind rate on one line. Reading only the first of the two is what hid
[the read-coverage variance](../design/findings.md#the-read-coverage-variance):
on one measured run per-input utilisation read 33.6% while the pass that had
read every claims file was citing 110 of 135 claims of its own kind, and the
pass that had read three of twenty-three was citing 2 of 38 — a per-artifact
number cannot say which pass did the citing, so one diligent pass masks
another's skipped file. Under each pass, only the rows that dropped a claim are
printed, each beside the `note` the drop required; a run's accounting is total
over `manifest.inputs`, so most rows read `0/0/0` and printing them would bury
the one line a human is at this gate to rule on. A pass whose partial is absent
or carries no readable rows is named as such rather than omitted, and a run with
no partial carrying an accounting at all says so instead.

Gate 1 also lists **the capabilities the coverage denominator excludes** — every
capability with no binding, or with a tool binding that has no `binding.tool`,
every one (when the world model carries `services`) bound to a name that is not
a tool there, every one bound to artifact types that are not all output types
of the run's target pack, and every one with a system binding. Each comes with the cells it would have added, its
`operation`, the inputs whose claims it rests on, and for a bound one what it is
bound to: the tool name, the artifact types or the system binding's name. Its
timing is what makes it
matter, not uniqueness: the same exclusion surfaces twice more, and both are too
late to act on. `score-seal` writes one `unreachable` hole per undrivable cell into
the round's coverage document, which a reader meets at gate 2, and `emit` names a
single unbound capability per instance at stage 06. Gate 1 precedes propose, so a
reader who does not act here spends every round of the loop against the narrowed
denominator before either of those says a word. `denominator.capability_cells`
counts the cells a scenario can actually be driven through, and the `check-refs`
finding that was to have accompanied that narrowing was removed for
miscategorising its own condition — a `1` from `check-refs` buys one stage
re-dispatch, and no re-dispatch adds a binding `rb-reconcile-capabilities` is told
to leave off rather than guess.

On a run sealed **before** that narrowing the two cell counts on the page differ,
and that is correct rather than contradictory: this section computes the drivable
count from the world model's own capabilities, while the implied-size line reads
the sealed `denominator.capability_cells` off disk. `check-refs` does report *that*
disagreement by name — a different finding from the removed one above, raised
against a stale sealed field rather than against the absent bindings — and
re-running `reconcile-seal` over the same partials rewrites the field. A run sealed
since the narrowing is consistent, and the two numbers agree.

Both counts this section prints — how many capabilities are drivable, and how many
cells the denominator keeps — print either way, on the sweep's argument: "all N
capabilities are drivable" is a strong claim, and rendering it as silence hides
it. Nothing here
says *why* a binding is absent — on the one run this was measured against the
three causes were a dependency declaration that is not target behaviour, a real
surface on another interface, and real agent-level behaviour `binding`'s tool
shape cannot express, and telling those apart is semantic — so the operation and
the citing inputs are printed and the grouping is left to the reader. The remedy
is named, because a reader at this gate is the last person who can act on it: add
`binding.tool` and `binding.fixed_args`, or accept the reduced surface and record
that decision; for a capability bound to a name that is not a tool in
`services`, point `binding.tool` at the exact name of one, or correct `services`.
For a capability bound to artifact types, bind it only to output types of the
run's target pack (`00-pack/target.json`), or correct the pack. A system binding
is never drivable, so bind the capability to an agent tool or to output types of
the pack, or accept the reduced surface. The two tool fields are named only when
an unbound capability, or one bound to a name that is not a tool in `services`,
is excluded: when every excluded capability is bound to artifact types or to a
system, the general line says only to edit the world model or record the
decision.
A world model in which *nothing* is drivable is called out
separately and loudly, in a fenced banner, which says which of the two causes it
is — "bound, but not to any tool in services" apart from "declares no
`binding.tool`" — and never says none declare one when they do: with no binding anywhere and no goal
left to close, `propose-batches` prints the same `no closable holes` a genuinely
converged round prints and exits 0, and gate 1 is the last place a human can tell
those two apart. The banner states that condition rather than asserting the halt,
because a goal hole is closable with no binding anywhere — an all-unbound world
model with goals keeps proposing, against no capability surface at all. When
some capability is bound to an artifact type that is not an output type, or has
a system binding, the banner takes another form. It says that no capability is
drivable, and gives one line for each class that holds a capability, with its
count. A tool-only run never gets that form, so its banner is the same as
before.

Gate 1 closes with one block per **service a simulator would stand in for**: the
grouping and the `grouping_evidence` cited for it, the service's tools, any
`schema_disagreement` the pass had to resolve, every signal beside its locator, and
the path to the synthesised OpenAPI document — or a stated absence where none was
written, because `synthesise-interfaces` creates `01-interfaces/` even for an empty
service list, so the directory existing is not evidence that a document does. Read
from `01-services.json` rather than from the assembled world model: the seal folds
the array in verbatim, so the two agree until a human edits one, and after that
edit the part is the file that matters — `synthesise-interfaces` re-derives the
documents from it and not from the seal. Nothing in the section is recomputed,
because there is no number in it to recompute; it renders a judgment, and the one
thing it derives from disk is whether each document exists.

Two sentences in that block are load-bearing rather than decorative. **A short
signal list is not reassurance:** three of the five signal kinds need a source file
to see and only Python source is parsed into structure, so absence of evidence may
mean nobody could look — and `no_outward_evidence_found`'s locator names what was
*read*, which is why it renders as `read:` where every other kind renders as `at:`.
That caveat sits *above* the signal lines it qualifies rather than under the last
service, because a reader who finds the one service they came for stops there, and
the misreading it guards against is the dangerous direction: uncertainty about
containment must never read as containment. **And nothing in the run reads a
decision about these services** — no stage reads a selection and coverage does not
narrow from one, so a human who recorded a selection expecting the run to narrow
would have been misled by a report that showed them services and stayed silent.
`rubrica decide` is named as the action that does work: it puts the correction on
the record for whichever run acts on it.

Gate 3's **calibration** block comes after the verdict tally, and only on a run
with an artifact scenario: a scenario whose capabilities are all bound to
artifact types. A tool run's gate 3 does not change. The block reads each verdict
as `check-refs` reads it. A count line gives the number of active artifact
instances and the number in each state: pass, fail, out of date, missing and
malformed. Then each instance has one line with its state, and under it the
findings `check-refs` gives for it. For a failing verdict, that is each finding
the verdict records, on the instance file to repair. For a verdict that is out of
date, missing or malformed, they are the findings on the verdict's own path,
which [`rubrica calibrate --run`](#rubrica-calibrate) fixes; a malformed verdict
has one per problem. Last come the scenarios rejected as `failed_calibration`.
They are not active, so they have no instance line. While `05-calibration/` is
not a directory, the block says "calibration not run: 05-calibration/ is not a
directory" in place of the count and instance lines, because `check-refs` asks
for no verdict until calibrate has run. When a verdict, or a file it records,
exists and cannot be read, one line says so in place of the count and instance
lines. It names `rubrica check-refs`, which stops on that file and names it. The
brief still exits 0.

Gate 4 exists only on a run with an artifact scenario, of any status: the rule
that gives gate 3 its calibration block. On another run the brief says the run
has no gate 4. Until [`rubrica smoke`](#rubrica-smoke) has written
`07-trials.json`, it says that no real runs are imported yet, and how to run the
cases of `06-dataset/` with the harness and import them, with one `--runs` for
each run folder, or one for a folder that holds them. Then it has these parts,
in this order:

- the failure list, rendered from the report as smoke renders `07-failures.md`;
- **Rulings in force**: one line per cause of the report, task by task in report
  order, with the ruling that stands on it and its reason, or "no ruling". A
  ruling that a passed fix answered no longer stands, so its cause, while the
  report still lists it, reads `CAUSE: no ruling since its fix (the fix
  answered task_defect: REASON)`;
- **Fixes**: one line for each task's one fix under `07-fixes/`, in scenario
  id order, by its state. The part is left out when the run has no fix
  record:

  ```
  SID: open since STAMP; answers CAUSE, CAUSE
  SID: passed at STAMP; changed IDS, removed IDS
  SID: failed at STAMP: PROBLEM; to be removed
  ```

  An open fix names each cause it answers. A passed fix names the assertions
  its check found changed and removed, or "none". A failed fix gives its first
  problem. When removing its task would remove the run's last artifact task,
  the line ends `; to be removed, but removing the last artifact task is not
  supported yet`, as `check-refs` says too. Once its task is no longer active,
  the line ends `; removed` in place of `; to be removed`. A passed fix's line
  ends `; removed` too once its task is no longer active, as after a
  `task_defect` ruled on the fixed task. A `fix.json` that is not a fix record
  gets no line: the brief reads the records as `check-refs` does, so it spends
  no ruling, and the open findings name it;
- **Tasks that need real runs**: each active artifact task with no imported
  trial, in the words `check-refs` uses for it;
- **Open gate-4 findings**: each finding gate 4 is held to, as `check-refs`
  prints it.

A part with nothing in it says "None." When `check-refs` finds `06-dataset/`
out of date, one line after the open findings says so:

```
06-dataset/ is out of date; run rubrica emit --run RUN --format aeh and rubrica smoke --run RUN again before gate 4.
```

Those findings are not gate 4's, and the open findings leave them out, but the
report can still match the old dataset then: a removal that stopped after the
seals and before `emit`, for one. The brief ends with the
[`rubrica rule`](#rubrica-rule) command that rules a cause, `[--remove]`
included, and one line on what a task defect asks for:

```
A task ruled a task defect gets one fix, started by rubrica fix-start --run RUN --scenario SID, made by an rb-instantiate dispatch with RUBRICA_FIX=1 and checked by rubrica fix-check --run RUN --scenario SID; a ruling with --remove removes it with no fix, and a second task defect, or a fix that fails its check, removes it.
```

Only when no
gate-4 finding is open and `06-dataset/` is not out of date does it then say
that gate 4 passes with a `human gate 4: <note>` line in `decisions.md`, in a
human's words. The console does not read a `gate 4:` line as gate 4 passed. A
`07-trials.json` that is not a readable trials report gives one line in place of
the failure list and the rulings, and the open findings name it. The brief reads
`07-rulings.json` only for the rulings, as `check-refs` reads it only once
`07-trials.json` is a trials report. A `07-rulings.json` that is not a rulings
document, or that cannot be read, is exit 2, as it is for `check-refs`: a
person wrote it, and no stage can repair it. So, as for `check-refs`, is a
`07-fixes/` that cannot be listed, or a fix record the OS will not read. When
the OS will not read `07-trials.json`, or a file under `07-trials/` such as a
stored trial, one line takes the place of every part and the closing lines: it
names that file and `rubrica check-refs --run RUN`, and the brief exits 0.

Every gate after gate 0 leads with **the waivers in force**, on a run that carries
any: each waiver's id, the check and subject it suppresses, where its remedy lies,
and the reason recorded for it. Rendered at every gate rather than only at the one
where it was written, because a waiver is a standing ruling — and a clean
`check-refs` on a run carrying one is clean because a human said so, which changes
how every number under it reads. **Gate 0 renders it under the verdict rather than
above it**, and for one reason: a waiver block of any realistic size pushes that
verdict out of the ten lines a tired reader is promised, and gate 0 is the gate
that decides what the run can ever know. Not because a waiver is unreachable
there — it is reachable on any run whose triage record is on disk, which is a run
a reader revisits, and only the moment gate 0 is *held* is waiver-free, since that
precedes `intake` and the one waivable check's finding needs claims and a world
model to be raised at all. **On a run whose triage record has not landed yet**,
where gate 0 has no verdict to render, the block leads the brief as it does at the
other gates. A `remedy` of `none` renders as an acceptance rather than
as a deferral, and one that is no longer a stage name renders with a marker
saying so, since a stage renamed after a waiver was written leaves a stale
pointer that nothing rejects. A run with no waivers renders no such section at
all, and a `waivers.json` that cannot be read renders one line saying so: this
command reads that file without validating it, on the standing ruling that a
report is never a gate, and `check-refs` is where its exit 2 comes from.

Required: `--run RUN`, `--gate {0,1,2,3,4}`.

Like `claim-utilisation` below, it always exits clean on a readable run — it
renders what it finds, including a stated absence, rather than raising, and
is never the thing that turns a readable run into a defect finding. A run
directory that cannot be read at all is a different failure and still exits
2, on the same shared catch every other subcommand uses. One measured exception
to that promise is open and on the record: a hand-edited `01-claims/` document —
a `claims` value that is not an array, an array holding bare ids where claim
records belong, or a claim record with no `id` — still raises out of the
utilisation report this brief reads, taking both commands to exit 1. See
[`docs/design/limitations.md`](../design/limitations.md). Gate 4 adds one exit 2
on purpose: a `07-rulings.json` that is not a rulings document, or that cannot
be read, as for `check-refs`. A person writes that file, and no stage can repair
it. That exit 2 comes only when `07-trials.json` is a readable trials report:
with no report, or one that is not a trials report, the brief does not read
`07-rulings.json`, as `check-refs` does not. A file under `07-trials/`, or
`07-trials.json` itself, that the OS will not read is no exit 2: it gets the one
line above. Any other file the open findings are read from, such as
`07-replay.json` or `06-dataset/index.json`, still exits 2 on the shared catch
when it cannot be read.

```bash
rubrica gate-brief --run runs/run-20260806-123005 --gate 1
```

### `rubrica claim-utilisation`

Reports each input artifact's share of claims the world model actually
cites — cited count, total count, and percent, per artifact. A claims file
that is listed but does not read as a JSON object (broken JSON, a top-level
array, a file that cannot be opened) gets no row; its file name goes in an
`unreadable` list instead, so the input is named rather than silently missing.
That key appears only when some file was unreadable, and gate 1's brief shows
the same files under its utilisation block, pointing at
`rubrica validate --stage extract`.

Required: `--run RUN`.

**A report, not a gate: it always exits clean on a readable run** — bar the one
open exception recorded in
[`docs/design/limitations.md`](../design/limitations.md), a hand-edited
`01-claims/` document, which still raises and exits 1. The
zero-utilisation *finding* that shares this module's arithmetic lives in
`check-refs`, never here — this command surfaces the numbers for a human to
read at gate 1, and an orchestrator reading its exit code can never mistake
data for a defect.

```bash
rubrica claim-utilisation --run runs/run-20260806-123005
```

### `rubrica run-summary`

Renders one run directory as a single self-contained HTML page — the whole-run
view for anyone not driving the run from the console. It opens with an **at a
glance** block that answers the questions a teammate opening the run asks first:
the last stage that produced output and the next one, whether the suite works
(the smoke verdict in words, mean reward per agent, and how many results the
reference agent did not pass; for a dataset, whether smoke's replay through the
shipped judge was `ok`, and the real runs smoke scored), how many scenarios were
judged and emitted, the last coverage verdict with cells and goals covered, and
the world-model counts with claim utilisation. The real runs are one line read
from `07-trials.json`, `T trials of N tasks; U not scored; C causes, R with no
ruling`, where a cause with no ruling is one with no ruling that stands, which
`check-refs` names at gate 4. A ruling that a passed fix answered no longer
stands. On a report of an earlier pack, `check-refs` names the pack in place of
the causes, and the line still counts them; so too for a cause whose ruling a
passed fix answered, which `check-refs` names once the fixed task is scored
again. When `07-fixes/` cannot be read, the line says it is unreadable. On a
dataset that smoke replayed with no real run imported, the line says so.
The rule-based flags follow, open.

Every other section is collapsed under its heading and a one-line count, and
holds the full detail: the smoke result (verdict, mean reward per role, the
agents, the tasks the reference agent did not pass, and every task's rewards);
the challenge tally, the emitted Harbor packages and dataset cases, and the
active scenarios that neither output holds; one line per scenario joined to its
verdict and package, whose status says "(fixed)" or "(fix failed)" once a
task's one fix is checked; the coverage progression with both of `latest.json`'s
matrices &mdash; capability cells, and goals by hop depth &mdash; preceded by the
same drivability counts gate 2 shows (drivable /
bound-but-not-to-an-agent-tool / unbound, and a class for another binding kind
when a capability is in it), in
capabilities and cells, read from the world model ("not computed" when it cannot
be read); world-model counts;
claim utilisation; gaps; contradictions; the manifest's inputs; the objective
verdict; grouped dispositions; deficiencies; `decisions.md`; the run record
(limits and the per-stage model, effort and skill hash); the stage spine; and a
glossary of the project's terms. A section whose artifact is present but
unreadable renders open, so a defect is never behind a click.

Required: `--run RUN`. Optional: `-o PATH` / `--output PATH` — where to write
the page, defaulting to `<run>/run-summary.html`.

**A report, not a gate: it always exits clean on a readable run.** Every
artifact it reads is optional, so a run that stopped at `extract` produces a page
saying so rather than an error. Absence and malformation are stated separately,
because the stage spine tests whether an artifact *exists* and each section tests
whether it can be *read*: an artifact that is not there renders as `Not present`,
and one that is there and unreadable — bad JSON, a document of the wrong shape,
a permission, bytes that are not UTF-8 — renders as `Present but unreadable`, with
the reason. That second case is a defect `validate --stage X` will name; it is
still exit 0 here, and a stage bolded in the spine above such a section is the two
tests disagreeing about one artifact on purpose. The world-model counts draw the same
distinction one level down: a collection the sealed document carries as an empty
array counts `0`, while one whose key the document does not carry at all renders as
`not recorded`. `services` is where that matters, since it is the one key a
conforming sealed model omits — an empty array there says a pass looked and found no
tools, and an absent key says no pass ran. The output is derived rather than
an artifact: no schema, outside the numbered contract, and read by no stage.

The flags lead with the run's result. `smoke-not-healthy` fires when the smoke
verdict is anything but `healthy`, and `oracle-failures` when the report counts
any result the reference agent did not pass, naming those tasks — each a
comparison of fields the report already holds. `coverage-halted` words its
headline by verdict, so a last verdict of `continue` reads as a round loop
stopped before coverage converged rather than as a halt.

Its flags read the waivers too. An input whose claims nothing cites raises the
`uncited-artifacts` flag, and a [waiver](#rubrica-waive) for it takes it out of
that flag while the page still names it — on its own line under claim
utilisation, marked as waived, with its row left in the table. So the page and
`check-refs` reach the same judgment about one run rather than the page calling
an open problem what the gate has already exited 0 on. `waivers.json` is read
tolerantly here, unlike everywhere else: one that cannot be read suppresses
nothing and leaves this page at exit 0, because `check-refs` raises its exit 2 on
that same file and a report is never a gate.

The page is self-contained — inline CSS and JS, no external asset, no network
— so it still reads when the run is archived. Links to sibling artifacts are
relative, so the page travels with the run: written to the default destination
they resolve, and written elsewhere with `-o` the page still reads while its
links do not resolve. The page says so at the top rather than leaving an
operator to discover it, since `-o` is exactly the flag reached for on a
read-only run directory.

```bash
rubrica run-summary --run runs/run-20260806-123005
```

### `rubrica target-brief`

Renders one run's *description of the target* as a single self-contained HTML
page, written for the people who own that target and asking them to correct it.
Three ranked asks lead: the files we read, the places our sources disagreed and
which side we took, and what we could not tell from what we read. Beneath them,
collapsed, the description itself — what it can do, what data it holds, who uses
it — each statement carrying the file it was read from.

Required: `--run RUN`. Optional: `-o PATH` / `--output PATH` — where to write
the page, defaulting to `<run>/target-brief.html`.

**A report, not a gate: it always exits clean on a readable run.** It goes further
than `claim-utilisation` and `gate-brief` there, on purpose: an unreadable
`01-claims/` exits 2 out of both, because an empty utilisation table is the one
reading a human at gate 1 must never be handed. This page has no
number to be quietly wrong, so it states at the top that it could not read where
each statement came from and renders the description anyway.

`--run` must be a run, by `decide`'s rule: a folder holding `manifest.json` or
`00-catalogue.json`. Every artifact the page reads is optional, so on any other
folder it used to write a page describing nothing there and exit 0; now it exits 2
with `error: <dir> is not a run directory (no manifest.json or 00-catalogue.json)`
and writes nothing. `run-summary` keeps rendering an almost-empty folder, which is
its own documented behaviour above.

Nothing **this page's own prose** names is a stage, a gate, an artifact or
rubrica itself, and two tests fail the suite rather than let one back in. That
claim is deliberately about our chrome and not about every string on the page:
prose written by a stage is *selected and relabelled, never rewritten* — an owner
correcting a sentence we paraphrased would be correcting our paraphrase — so a
claim id inside a selected sentence ships as written, and on a real run many do.
One id is the page's own rather than a stage's: an open question we cannot phrase
without one carries `(our reference: ...)`, because a recipient replying about it
needs something to name it by.
What the two tests hold is the wording this project chose, because a recipient
asked "does this accurately describe your system?" who is instead reading about
`01-world-model.json` has been handed the wrong question.

The page carries no JavaScript at all, unlike `run-summary`: it is meant to be
sent out of the project, and an attachment opened behind a corporate proxy or by
a reader with scripts off must still read. It is otherwise self-contained the
same way — inline CSS, no external asset, no network — and unlike `run-summary`
it links to no sibling artifact, so it reads identically wherever it is written
or forwarded.

There is no place on it to record an approval, deliberately: it asks whether the
description is true, and whether a ratification is worth collecting is a question
the conversations this report exists for have not answered yet.

```bash
rubrica target-brief --run runs/run-20260806-123005
```

### `rubrica set-limit`

Changes a manifest limit — `max_scenarios` most often — with the reason
recorded in `decisions.md`, so raising a ceiling is a decision on the record
rather than a silent hand-edit.

Required: `--run RUN`, `--reason REASON`. Optional: `--max-rounds
MAX_ROUNDS`, `--max-scenarios MAX_SCENARIOS`, `--max-scenario-part-bytes
MAX_SCENARIO_PART_BYTES` — but **at least one of the optional flags is required
in practice.** Passing none of them is a usage error (`set_limit needs at least
one of max_rounds, max_scenarios or max_scenario_part_bytes`, exit 2), since
a change with nothing to change would append a `decisions.md` line announcing
a decision that was never made. `--help` cannot show this: argparse has no way
to express "at least one of these", so the rule lives in `set_limit` and
surfaces only when you trip it.

`--max-scenario-part-bytes` is the propose/score loop's per-member output
budget, and it is the one limit a manifest may omit: a third *required* key
under `limits` would have made every manifest already on disk schema-invalid,
and `diff-runs`, `run-summary` and `gate-brief` all read those. Absent means the
default the batch partition uses, so setting it here is how a smaller budget for
a probe run gets onto the record rather than into an argument nobody kept.

`--reason` follows `decide`'s rule for a note: empty, whitespace-only, or
containing a line break (any character `str.splitlines()` breaks at) is refused
at exit 2, before anything is written. So is a `--reason` that is not valid
UTF-8: the manifest is left untouched rather than changed with no note beside it.

Prints the manifest path.

The manifest is written first and `decisions.md` second, and the two writes are
not transactional. If the `decisions.md` append fails — a read-only file, say —
the new limit **is already in the manifest and in effect**, so the exit 2 names
each limit with its old and new value, says the `decisions.md` note is missing,
and prints the line to add by hand, rather than reading as "nothing happened".
The order is deliberate: the other way round would leave `decisions.md`, which
is append-only, asserting a change that never happened.

```bash
rubrica set-limit --run runs/run-20260806-123005 --max-scenarios 200 \
  --reason "breadth objective under-covered the tool surface at 128"
```

### `rubrica repack`

Replaces a run's copy of its target pack, `00-pack/`, after intake: for example
after a fix to the pack's parser. It rewrites the manifest's
[`pack` field](artifacts.md#the-manifests-pack-field) and appends the reason to
`decisions.md`. It is the one way to change a pack after intake: `check-refs`
reports a copy that differs from the field, and `intake --run` refuses a run
that already has `00-pack/`.

Required: `--run RUN`, `--pack DIR` (the new pack's directory) and `--reason
REASON`.

It works in this order. Every check comes before any change to `00-pack/`,
the manifest or `decisions.md`, so a refusal leaves the run as it was:

1. `--reason` follows `set-limit`'s rule: empty, whitespace only, holding a
   line break, or not valid UTF-8 is refused.
2. The new pack is read and checked as `intake --pack` reads and checks a pack,
   its `context/` folder included, with the same skips: a `__pycache__` and a
   `.DS_Store`, at the top or under `context/`, are neither copied nor
   compared.
3. The run must have a pack to replace: a manifest with a `pack` field, and a
   `00-pack/` folder.
4. The new copy is written into a temporary folder in the run, and its modules
   must import: it is loaded there as `calibrate` loads a pack, which writes no
   `__pycache__` into it.
5. A new pack that changes no file changes nothing: the temporary folder is
   removed.
6. The temporary folder is swapped with `00-pack/`, and the manifest's `pack`
   field is rewritten.
7. One line is appended to `decisions.md`: `- <UTC stamp> repack: <names>
   changed -- <reason>`, where the names are joined with `, `. Then the old
   copy is removed.

A name is a file's path in the pack, such as `parse_output.py` or
`context/notes/area-guide.txt`. A name changed when the new pack's file differs
from the file in `00-pack/` now, or from what the manifest records for it, and
so a file added or removed is a changed name too. A repack with the same files
as a `00-pack/` that was edited in place still records them, since the
manifest recorded the files from before the edit. A name that is not
printable, which only a hand edit gives, is written as a JSON string, so the
`decisions.md` entry stays on one line.

| Input | Exit |
|---|---|
| A new pack that changes a file | 0. stdout holds each changed name, one per line, sorted, and stderr the notes below. |
| A new pack with the same files as the run's pack | 0. stdout is empty, stderr holds `note: the new pack is identical; nothing changed`, and nothing is written. |
| A `--reason` that step 1 refuses | 2. Nothing is written. |
| A new pack that `intake --pack` refuses, such as one with no `target.json` | 2, naming the file. The run is as it was. |
| A new pack with a module that does not import. `intake --pack` imports nothing, so only `repack`'s own load at step 4 refuses it | 2, naming the module. The run is as it was. |
| A run with no pack: no `pack` field in the manifest, or no `00-pack/` folder | 2: `the run has no pack; repack replaces one`. |
| `--run` that is blank, is not a directory, or is not a run; a blank `--pack` | 2. |
| A move of `00-pack/` or of the new copy that fails, or a manifest that cannot be written | 2. The old `00-pack/` is put back, the manifest is as it was, and the temporary copy is removed. When the new copy could not be moved in, the message gives the system's error and then `; the run is unchanged`. |
| A put-back of the old copy that fails too | 2. The message says that the old pack could not be put back, where it is, and that the manifest still records it, so that it can be moved back to `00-pack` by hand. When the new copy could not be moved out of `00-pack/` first, it says `00-pack/ still holds the new copy`, and to remove it before the old pack goes back. |
| A `decisions.md` that cannot be appended to | 2. As for `set-limit`, the manifest is written first, so the new pack **is** in place. The message says the pack was replaced, and gives the line to add by hand. |

After a change, stderr holds up to three notes. None changes the exit code:

- `note: the calibration verdicts may be out of date; run rubrica calibrate
  --run <run>`, when `target.json` or a module changed: those are the files a
  calibration verdict records. No verdict records a context file, so a change
  to `context/` alone leaves each verdict current and gives no note.
- `note: target.json changed; run rubrica check-refs --run <run> and repair
  what it reports`, when `target.json` changed, since every check of the run's
  artifacts against the pack reads its types.
- `note: 06-dataset/ was emitted with the old pack; run rubrica emit --run
  <run> --format aeh`, when the run has a `06-dataset/`, whichever file
  changed: the judge holds a copy of `parse_output.py` and `target.json`, every
  case holds a copy of each context file, and its input comes from
  `render_input.py`.

The swap never leaves the run without a whole pack. `00-pack/` is renamed
aside, and the new copy is renamed in, both in the run folder. If either rename
or the manifest write fails, the old copy goes back. The old copy is removed
only after the manifest records the new one. Each temporary folder is named as
a temporary file is (`.00-pack.<...>.tmp`), so one that a killed `repack`
leaves is listed by `run-summary`. So is one that `repack` cannot remove, and
then stderr holds `note: could not remove <folder>: <error>`. The note does
not change the exit code.

After a repack that changed `target.json` or a module, `check-refs` names each
calibration verdict as out of date, and
[`rubrica calibrate --run`](#rubrica-calibrate) writes them again, with a note
for each score that moved. A dataset that `emit --format aeh` wrote before the
repack was written with the old pack, whichever file changed: `check-refs`
names each changed file of the pack, a judge file that "was emitted with an
older pack", each case whose verdict is now out of date, and each case emitted
from a calibration verdict that `calibrate` has since written again. Run
`emit` again after `calibrate`.

The new pack is code, as for `intake --pack` and `calibrate`: `repack` imports
its modules in its own process, with your rights. Name only a pack that a
person has reviewed.

```bash
rubrica repack --run runs/run-20261224-101500 --pack packs/my-target \
  --reason "the parser keeps an empty tags line"
# parse_output.py
```

**After a pack defect.** `repack` is also how the pack is fixed after a
`pack_defect` ruling at gate 4 (see [`rubrica rule`](#rubrica-rule)). The
ruling stops gate 4 until the trials are scored with a fixed pack. After the
repack, run `calibrate`, `emit --format aeh` and `smoke --run RUN`, in that
order. Without `--runs`, smoke scores every stored trial again with the judge
of the new dataset, and `07-trials.json` then records the new pack's digest.
It needs no `--agents`, even on a run with packages in `06-suite/` (see
[`rubrica smoke`](#rubrica-smoke)). Until the re-score, `check-refs` says at
the ruling that `07-trials.json` scored an earlier target pack. After it, a
ruling on a cause that the new pack no longer finds is history, and a cause it
still finds must be ruled again. A trial whose case's `input.yaml`, or another
file of its case but `annotations.yaml`, the new pack changed, as a change to
`render_input.py` can, answered an earlier case: smoke gives it no score, and
its case must be run with the harness again and imported.

```bash
rubrica repack --run runs/run-20261224-101500 --pack packs/my-target \
  --reason "the dangling rule charged for an item that is planned later"
rubrica calibrate --run runs/run-20261224-101500
rubrica emit --run runs/run-20261224-101500 --format aeh
rubrica smoke --run runs/run-20261224-101500
rubrica check-refs --run runs/run-20261224-101500
```

### `rubrica waive`

Records a human's ruling that one `check-refs` finding is **correct and not
repairable where it was raised**. The finding keeps printing, prefixed
`[waived] `, and only its contribution to the exit code goes away — so a gate
stops being permanently dirty without the finding disappearing from anybody's
screen. A waived finding a reader could no longer see would be a mute button
rather than a record.

Required: `--run RUN`, `--check CHECK`, `--subject SUBJECT`, `--remedy REMEDY`,
`--reason REASON`. Prints the new waiver's id. A `--reason` that is empty,
whitespace-only, or contains a line break is refused at exit 2 with nothing
written, by the same rule `decide` applies to a note. A `--subject` that
contains a line break is refused the same way, because it is written into the
same `decisions.md` line; it is not stripped, since it is the key a finding is
matched on. `--check` and `--remedy` are limited to fixed lists, so neither can
carry one. A `--subject`, `--remedy` or `--reason` that is not valid UTF-8 is
refused at exit 2, naming the flag, before either file is written.

`--check` accepts only the checks that consult the waiver registry —
`waivers.WAIVABLE_CHECKS`, one row today, `claim-utilisation`. A check absent
from it is not waivable, deliberately: a waiver nothing reads would suppress
nothing while looking on the record as though it had.

`--subject` is what that check keys on, and each row of the registry says which
kind of name it expects — an `artifact_id` for `claim-utilisation`. Suppression
keys on `(check, subject)` **exactly**, never on the finding's message text: a
meaning-preserving reword of a finding must not silently lose its waiver, and a
substring match over the prose is wrong in a way that is easy to miss, since an
artifact id can be a prefix of another (`orphan` against `orphan2`).

`--remedy` is where the fix would have to land if there were one: any stage name
in `paths.STAGES`, plus `outside-the-run` for a corpus that should not have
carried the input at all, and `none` for *the finding is correct and no artifact
should change* — an acceptance, not a deferral. Nothing in the pipeline reads
`remedy` to make a decision; it is the note the next reader weighs, which is why
a stage renamed later is not rejected on load and is instead marked as unknown
in `gate-brief`.

**It refuses a finding that is not currently raised** (exit 2, naming the kind
of subject the check expects). That refusal is the integrity property: no
pre-emptive waivers for findings nobody has seen. `finding_text` is then copied
from the matched finding rather than accepted as a flag — a person retyping a
finding is a person who can paraphrase one.

It bounds the moment a waiver is *written*, and nothing after it: fix the defect
a waiver answers and the entry stays, with `check-refs` printing no line and
`gate-brief` still reporting the waiver in force. A waiver that has gone stale is
removed the same way any other is — by hand.

**It also refuses a `(check, subject)` that is already waived** (exit 2, naming
the id of the waiver that holds it, so the reader can go to that entry rather
than search for it). Two entries for one pair can carry contradictory remedies —
`none` says nothing should change, a stage name says somebody still owes work —
and, since a waiver is revoked by hand-deleting its entry, deleting the one a
reader found would leave the finding still suppressed by the survivor. A second
waiver under the same check for a *different* subject is not a duplicate and is
appended normally: suppression keys on the pair.

**Only a human runs this.** Gate 0's argument applies unchanged: the party that
made a judgment must not also ratify it, so neither `rb-orchestrate` — which
would diagnose and ratify in one move — nor the stage that declined the input,
which would be vouching for its own refusal, may record a waiver. No skill
declares `waivers` in `reads` or `writes`, and no stage learns about the
mechanism at all.

Writes the [`waivers`](artifacts.md#waivers) artifact at the run root and
appends one line to `decisions.md`, so the prose trail sits in the file a human
already reads at every gate. Both are append-only through this command; a waiver
is revoked by **deleting its entry by hand**, which is why ids are minted one
past the highest number present rather than from the entry count — the gap a
deletion leaves must not remint an id that was already used. That hand-deletion
appends nothing, so `decisions.md` goes on carrying the line that granted the
waiver, and the trail then asserts a waiver the run no longer has: record the
revocation with [`rubrica decide`](#rubrica-decide) yourself, since nothing else
will.

Every check runs before either write, so a refusal leaves the run untouched. The
two writes are ordered, though, `waivers.json` first, and if the `decisions.md`
append then fails the command exits 2 with a message naming the waiver id and
saying the waiver stands. **Do not read that exit as "nothing happened":** the
waiver is live and already suppressing a finding, and undoing it takes the same
hand-deletion as any other revocation.

```bash
rubrica waive --run runs/run-20260806-123005 \
  --check claim-utilisation --subject harness-conftest-py \
  --remedy none \
  --reason "out of the target's domain; all seven reconcile passes declined it"
# wv-0001
```

### `rubrica rule`

Records a human's ruling on one cause of a failed trial, for gate 4. smoke
lists the causes of each task's scores in `07-trials.json` and in the failure
list, `07-failures.md` ("The trials" under [`rubrica smoke`](#rubrica-smoke)):
what cost a trial score. A person rules on each cause:

- `agent_error`: the agent was wrong. The task stays as it is.
- `task_defect`: the task is wrong. A task ruled a task defect gets one fix,
  or is removed with `--remove`. Only an assertion cause can be a task defect:
  `incomplete` and a `validity:<rule>` cause come from the agent or the pack.
- `pack_defect`: the target pack is wrong. The ruling records the run's pack
  digest when it is made, the digest `07-trials.json` records as
  `pack_sha256` when smoke scores, so a later pack can be told from this one.
  [`rubrica repack`](#rubrica-repack) is how a pack is fixed.

Required: `--run RUN`, `--scenario SID`, `--cause ID`, `--ruling RULING` and
`--reason REASON`. `--cause` is a cause id of the scenario's task in
`07-trials.json`: `incomplete`, `validity:<rule>` or `assertion:<assertion id>`.
`--ruling` is one of the three above. It prints `recorded: SID CAUSE RULING`.

Optional: `--remove`, with `--ruling task_defect` only. The task is to be
removed without a fix, and the entry records `"remove": true`. It prints
`recorded: SID CAUSE task_defect --remove`. Without it, a task defect asks for
one fix of the task first, and `check-refs` names the steps of the fix.

It appends the ruling to [`07-rulings.json`](artifacts.md#rulings), with the
reason without its outer white space, and one line to `decisions.md`:

```
- <UTC stamp> ruled <sid> <cause> <ruling>: <reason>
- <UTC stamp> ruled <sid> <cause> task_defect --remove: <reason>
```

The second form is for a `task_defect` with `--remove`.

A cause can be ruled again. Each ruling is a new entry, nothing is rewritten,
and the last ruling for a (scenario, cause) is the one in force. A task's one
fix is recorded under [`07-fixes/`](artifacts.md#07-fixes), with the rulings in
force it answers. Once its check passes, those rulings no longer stand: a cause
a later score still finds asks for a ruling again, and a `task_defect` ruled
then asks for the task's removal, since the task has had its fix.

It refuses each of these at exit 2, with nothing written, in this order:

| Input | Message |
|---|---|
| A `--reason` that is empty, whitespace only, holds a line break, or is not valid UTF-8 | `rule's reason (--reason) cannot be empty`, `... cannot contain a line break; decisions.md is one line per entry` or `... is not valid UTF-8; decisions.md is a UTF-8 file` |
| A `--cause` that is empty, holds a line break, or is not valid UTF-8, since it is written into the `decisions.md` line | the same texts, for `rule's cause (--cause)` |
| `--remove` with a `--ruling` other than `task_defect` | `rule's --remove applies to a task_defect ruling only` |
| No `07-trials.json`, or one that `check-refs` finds out of date | `07-trials.json is missing or out of date; run rubrica smoke --run RUN first` |
| A `07-trials.json` whose `pack_sha256` is not the run's pack digest now: the trials were scored before a `repack` | `07-trials.json scored an earlier target pack; run rubrica calibrate, emit and smoke --run RUN again first` |
| A `--scenario` with no task in `07-trials.json` | `SID is not a case in 07-trials.json` |
| A `--scenario` that is not active in `02-scenarios.json`: a removal that stopped after score ruled it rejected, before `emit` and `smoke` ran again | `SID is not active in 02-scenarios.json (status STATUS); a ruling applies to an active task only` |
| A `--scenario` that the latest score part (`03-score/round-N.json`, the highest N) rules rejected while `02-scenarios.json` still has it active: a removal that stopped after score, before `propose-seal` | `the removal of SID has started (03-score/round-N.json rules it rejected); finish it with the task-defects step, or propose-seal and score-seal, before ruling again` |
| A `07-fixes/SID/` that is not a fix record: no `fix.json`, or one that does not parse or is not a fix record by its schema | `PATH is not a fix record: WHY` |
| A `--scenario` whose fix is open: `fix.json` has no check yet | `the fix of SID is open (07-fixes/SID/fix.json has no check); run rubrica fix-check --run RUN --scenario SID first` |
| A `--scenario` whose fix failed its check | `the fix of SID failed its check; SID is to be removed: finish the task-defects step, or dispatch rb-score with RUBRICA_REJECT=SID` |
| A `06-dataset/` that `check-refs` finds out of date: after a passed fix, until the task is challenged, calibrated and emitted again | `07-trials.json is missing or out of date; run rubrica smoke --run RUN first` |
| A `--cause` that the task does not have | `SID has no cause CAUSE in 07-trials.json; its causes are IDS`, where IDS is `none` for a task with no cause |
| A `task_defect` on a cause that is not an assertion cause | `a task_defect ruling must name an assertion cause; CAUSE is not an assertion cause: it comes from the agent or the pack` |
| A `07-rulings.json` that does not parse, or is not a rulings document by its schema | `PATH is not a rulings document: WHY` |
| A `task_defect` that would remove every artifact task: with it, every active artifact scenario of `02-scenarios.json` is to be removed, as a task with a `task_defect` ruled with `--remove` is, or with one ruled after its passed fix. A first `task_defect` without `--remove` asks for a fix and removes nothing, so it is never refused here. A `07-fixes/` folder of any task that is not a fix record is `PATH is not a fix record: WHY` here | `a task_defect ruling on SID CAUSE would remove every artifact task of the run, and removing every artifact task is not supported yet; see "The last artifact task cannot be removed" in docs/design/limitations.md for what to do by hand` |

`07-trials.json` is out of date when it is not the report smoke would write
now, by `check-refs`' rules for it ([`trials`](artifacts.md#trials)): a trial
imported since it was scored, a dataset emitted since, or a failure list
edited by hand. Run `rubrica smoke --run RUN` to score the trials again, then
rule. A `repack` that moves no score leaves both files as those rules want
them, so the pack digest is checked on its own: after a repack, run
`calibrate`, `emit --format aeh` and `smoke` again before ruling. A passed
fix changes the task, so `06-dataset/` is checked on its own as well: dispatch
`rb-challenge` for the task, then run `calibrate`, `emit --format aeh` and
`smoke` again before ruling on what the fixed task scored. A `--run`
that is blank, is not a directory, or is not a run is exit 2 too, and so is a
`--ruling` that is not one of the three.

A removal that stopped between score and `propose-seal` (a halt, a cancel or a
closed laptop) leaves the task active, while the score part already rules it
rejected. The next `propose-seal` rejects it whatever ruling is in force then,
so a ruling on it is refused until the seals have run. An open fix is checked
before its task is ruled on, and a task whose fix failed is to be removed, so a
ruling on either changes nothing but what the next step rests on. The last refusal keeps
a run from losing its last artifact task: with none left, `emit` writes no
dataset, smoke has no case to score, and no command clears gate 4.

`07-rulings.json` is written first, then `decisions.md`. If the append fails,
the command exits 2, and the message says that the ruling was recorded and is
in force, and gives the line to add by hand.

Only a person runs it: a ruling is a human's, as a waiver is, and no skill
invokes `rule`.

```bash
rubrica rule --run runs/run-20260806-123005 --scenario scn-plan \
  --cause assertion:r-south --ruling agent_error \
  --reason "the agent stopped after the north item"
# recorded: scn-plan assertion:r-south agent_error
```

### `rubrica fix-start`

Starts the one fix of a task ruled a task defect at gate 4. A first
`task_defect` on an assertion cause asks for one fix of the task, and
`check-refs` says to run this command (see [`rubrica
check-refs`](#rubrica-check-refs)). It is a code command, not a person's: the
console and `rb-orchestrate` run it once a person has ruled, before the
`rb-instantiate` dispatch that makes the fix.

Required: `--run RUN` and `--scenario SID`. It prints `started: SID answers
CAUSES`, where CAUSES are the cause ids of the rulings the fix answers, comma
separated.

It writes [`07-fixes/SID/`](artifacts.md#07-fixes):

- `before/`, a byte copy of each of the instance's `seed.json`, `task.json`,
  `reference_a.json`, `reference_b.json` and `rationale.md` that exists, and of
  its challenge verdict, `05-verdicts/SID.json`, as `verdict.json`;
- `fix.json`, the record. It answers each `task_defect` of the task that
  stands, in the order of `07-rulings.json`, with the cause's entry in
  `07-trials.json`, or null for a cause the report no longer lists. Its
  `check` is null: the fix is open.

The folder is written as `07-fixes/.SID.tmp` and renamed last, so
`07-fixes/SID/` is always a whole record. A leftover temporary folder, from a
start that halted, is cleared first. The folder spends the task's one fix: a
failed check, or a `task_defect` ruled after the fix passed, removes the task.
It writes no `decisions.md` line, since the record is in `07-fixes/`.

One fix answers every `task_defect` of its task. So every assertion cause of
the task needs a ruling before the fix starts: a `task_defect` ruled after the
fix would be a second one, and would remove the task. An `incomplete` or
`validity:<rule>` cause never holds the fix back, since neither can be a task
defect.

It refuses each of these at exit 2, with one line on stderr and nothing
written, in this order. It never exits 1: there is no stage to send a repair
to.

| Input | Message |
|---|---|
| No `07-trials.json`, or one that `check-refs` finds out of date | `07-trials.json is missing or out of date; run rubrica smoke --run RUN first` |
| A `07-trials.json` whose `pack_sha256` is not the run's pack digest now: the trials were scored before a `repack` | `07-trials.json scored an earlier target pack; run rubrica calibrate, emit and smoke --run RUN again first` |
| A `--scenario` with no task in `07-trials.json` | `SID is not a case in 07-trials.json` |
| A `--scenario` that is not active in `02-scenarios.json` | `SID is not active in 02-scenarios.json (status STATUS); a fix applies to an active task only` |
| A `--scenario` whose capabilities are not all artifact-bound | `SID is not artifact-bound; a fix applies to an artifact task only` |
| A `--scenario` that the latest score part rules rejected while `02-scenarios.json` still has it active: a removal that stopped after score, before `propose-seal` | `the removal of SID has started (03-score/round-N.json rules it rejected); finish it with the task-defects step, or propose-seal and score-seal, before ruling again` |
| A `--scenario` with a folder under `07-fixes/`, whether its fix is open, checked, or not a fix record | `SID has had its one fix (07-fixes/SID/); a task defect after it removes the task` |
| A `06-dataset/` that `check-refs` finds out of date | `07-trials.json is missing or out of date; run rubrica smoke --run RUN first` |
| A task with no `task_defect` that stands, or whose `task_defect`s all name causes `07-trials.json` no longer lists. When one of them names a listed cause, the fix starts and answers them all | `SID has no task_defect ruling to fix` |
| A task whose `task_defect` was ruled with `--remove` | `SID is ruled a task defect to remove (--remove); it gets no fix` |
| An assertion cause of the task with no ruling, or with a `pack_defect` ruled on an earlier pack while the cause is still found, which `check-refs` asks to rule again: the first such cause, in the order of `07-trials.json` | `SID's cause CAUSE has no ruling; rule every assertion cause of SID before its fix, since a task_defect ruled after the fix removes the task`, or `SID CAUSE was ruled a pack defect, and it is still found after the pack changed; rule it again before its fix, since a task_defect ruled after the fix removes the task` |
| A `pack_defect` on a cause of the task, ruled on the pack the trials were scored with | `SID CAUSE is ruled a pack defect; fix the pack first, with rubrica repack` |
| An instance whose challenge verdict is not `accept`, or whose calibration verdict is not current and passing | `SID's instance is not accepted with a passing calibration (challenge verdict VERDICT, calibration STATE); a fix starts from the task smoke scored` |

The out-of-date, earlier-pack and removal texts are `rule`'s. The check of
`06-dataset/` comes after the fix folder, as in `rule`: a fix under way that
has changed the instance, or a passed fix before the task is scored again,
leaves the dataset out of date, and the fix is the refusal named. A pack
defect ruled on an earlier pack does not hold the fix back on an `incomplete`
or `validity:<rule>` cause: the pack has changed since. On an assertion cause
it does: `check-refs` asks to rule that cause again, and a `task_defect` ruled
on it after the fix would remove the task. While `06-dataset/` is current,
each case is accepted with a
passing calibration, so the last refusal is a guard: the copy must be the
task smoke scored. VERDICT is `none` when there is no challenge verdict, and
STATE is one of `pass`, `fail`, `out_of_date`, `missing` and `malformed`. It
is `pass` when the calibration passes and only the verdict is not `accept`.

A `07-rulings.json` that does not parse or is not a rulings document is
`PATH is not a rulings document: WHY`, a folder of `07-fixes/` of another task
that is not a fix record is `PATH is not a fix record: WHY`, and a file or
folder it reads that cannot be read is exit 2 too. So is a `--run` that is
blank, is not a directory, or is not a run.

```bash
rubrica fix-start --run runs/run-20260806-123005 --scenario scn-plan
# started: scn-plan answers assertion:r-south
```

### `rubrica fix-check`

Checks the one fix of a task against the copy that `rubrica fix-start` made,
once the `rb-instantiate` dispatch with `RUBRICA_FIX=1` has changed the task.
It is a code command, as `fix-start` is, and `check-refs` names it while the
fix is open (see [`rubrica check-refs`](#rubrica-check-refs)).

Required: `--run RUN` and `--scenario SID`.

A fix keeps the seed byte for byte, changes or removes only the assertions its
rulings name, and adds nothing. The references and `rationale.md` may change.
The named assertions are those of the causes the fix answers,
`assertion:<id>`. It holds the instance in `04-instances/SID/` to the copy
under `07-fixes/SID/before/` by these rules, and records every problem it
finds, in this order:

1. `seed.json` has the copy's bytes. A seed that parses to the same JSON with
   other bytes fails: `seed.json changed; a fix keeps the seed byte for byte`.
2. Each key of `task.json` other than `required` and `forbidden` is the
   copy's, and none is added or removed: `task.json's KEY changed; a fix
   changes only the named assertions`.
3. No assertion is added to either list: `task.json adds assertion ID; a fix
   adds nothing`. An id the copy's list does not have, a second assertion with
   the same id, and an id moved from one list to the other each count as
   added. An entry with no id is named by its list and place, such as
   `required[3]`.
4. Each assertion the rulings do not name is in its list, equal to the copy's,
   and the ones of each list keep the copy's order: `assertion ID changed, but
   no answered ruling names it`.
5. Each named assertion changed or was removed: `assertion ID is named by the
   fix's rulings but did not change`. This holds only for an answer whose
   cause `07-trials.json` listed when the fix started. An answer with a null
   cause, which a re-score had lost, names an assertion the fix may change or
   remove, but need not.
6. Each finding that `validate --stage instantiate` or `check-refs` gives on a
   file under `04-instances/SID/` is a problem, as its line, such as `[refs]
   04-instances/SID/task.json: required[1]: unknown assertion kind 'nope';
   ...`. Each path in the run is named from the run root, in the message too,
   so `fix.json` does not say where the run sits.

A `task.json` that is gone or is not JSON is one problem after rule 1,
`task.json is not JSON: WHY`, and rules 2 to 5 are not read. Equal means equal
JSON: an object's keys may be in any order, and `1` is not `1.0`.

It records the check in `fix.json` (see [`07-fixes/`](artifacts.md#07-fixes)):
whether it passed, its stamp, every problem, the named assertions the fix
changed and removed, and the sha256 of each own file of the instance as it was
checked. Both outcomes exit 0: each is a result that `fix.json` records, and
`check-refs` then names the next step. An exit 1 would ask for a repair, and a
fix gets none.

- A pass prints `passed: SID changed IDS removed IDS`, each IDS comma
  separated, or `none`. It removes the task's challenge verdict,
  `05-verdicts/SID.json`, then writes the record. The verdict's copy stays in
  `before/`. The old verdict answers the task as it was, and after a removal
  it answers an assertion the task no longer has. So `emit` does not carry the
  task until `rb-challenge` judges it again, and `check-refs` names the steps:
  dispatch `rb-challenge` for the task, then run `calibrate`, `emit --format
  aeh` and `smoke`. The verdict goes first: the other order could leave a
  passed fix beside its old verdict, and a fix is checked once.
- A failure prints `failed: SID: PROBLEM`, with the first problem. It writes
  the record first, then puts the copy back. Each file under `before/` goes
  back to its place byte for byte, the challenge verdict last, and each own
  file the copy lacks is removed, such as an `expected.json` or a
  `rationale.md` the fix wrote. Each file is written whole, to a temporary
  file beside it that then replaces it. The task is then to be removed, and
  `check-refs` says so at the record.

A check can halt at two points. Neither changes the outcome, and neither gives
the task a second fix:

- Between a pass's verdict removal and its record: the fix is open with no
  verdict, and `check-refs` names it as open. The next `fix-check` passes it
  again, since the instance is as it was, and writes the record.
- During a failure's restore: the record already says the fix failed, so it is
  not open. Each file is the fix's or the copy's, never part of one.
  `check-refs` names each own file that is not the copy, and the verdict when
  it is not, with `run rubrica fix-check --run RUN --scenario SID to put it
  back`, beside the removal line, and the next `fix-check` puts the copy back. Writing the record
  first is what keeps an open fix one that only its `rb-instantiate` dispatch
  has changed: a restore that halted with every own file back would otherwise
  leave an open fix that looks as if it never ran, and it would be dispatched
  again.

A fix is checked once. On a failed fix whose instance or verdict is not the
copy, after a halted restore or a later edit, it puts the copy back again,
prints `restored: SID`, exits 0 and leaves the record as it was.

It refuses each of these at exit 2, with one line on stderr and nothing
written:

| Input | Message |
|---|---|
| A `--scenario` with no folder under `07-fixes/` | `SID has no open fix; run rubrica fix-start first` |
| A `07-fixes/SID/` whose `fix.json` is missing, does not parse, or is not a fix record by its schema | `PATH is not a fix record: WHY` |
| A copy under `before/` that is gone, or whose sha256 is not the one `fix.json` gives | `07-fixes/SID/before/NAME is not the copy fix-start made (it is gone); the fix cannot be checked against it`, or `(its sha256 changed)` |
| A fix that passed, or that failed with the copy in place | `the fix of SID was checked at STAMP (STATE); it is checked once`, where STATE is `passed` or `failed` |
| Another file of the run that `check-refs` cannot read: it checks nothing more until it can, so the instance could not be held to rule 6 | `the fix of SID cannot be checked while check-refs names a file it cannot read: FINDING` |

A file it reads that cannot be read (`chmod 000`) is exit 2 too, and so is a
`07-rulings.json` that is not a rulings document. So is a `--run` that is
blank, is not a directory, or is not a run.

The check proves which assertions changed, not that the change is right; see
"A task defect gets one fix, held only by its shape" in
[`docs/design/limitations.md`](../design/limitations.md).

```bash
rubrica fix-check --run runs/run-20260806-123005 --scenario scn-plan
# passed: scn-plan changed r-south removed none
```

## Emitting and smoke-testing

`emit` and `smoke` below are **pipeline stages, not measurement tools.** `emit`
*creates* `06-suite/` and `06-dataset/`, and `smoke` writes `07-report.json`,
`07-replay.json` and, once trials are imported, `07-trials.json` at the run
root, and `validate.STAGE_ARTIFACTS` names the artifact kinds of each
(`suite-expected` and `dataset-annotations` for `emit`, `report`, `replay`,
`trials` and `trial` for `smoke`) — so the artifact contract does expect their
output, and `validate --stage emit` and `validate --stage smoke` gate it exactly
as every other stage's output is gated. Neither is left to a human to remember,
either: `rb-emit` is dispatched as stage 6 and invokes `rubrica emit`, and
`rb-orchestrate`'s own `invokes` list names both commands — it runs `rubrica
smoke` itself, since there is no `rb-smoke` skill.

`aeh-profile`, between them, is not a stage: nothing dispatches it, and it
writes nothing in the run. It writes an agent-eval-harness profile outside the
run: a config file with which the harness runs the dataset that `emit --format
aeh` wrote.

### `rubrica emit`

Compiles accepted instances into [Harbor](../concepts/glossary.md#harbor)
packages, one `06-suite/<sid>/` directory per accepted tool scenario, or into
an agent-eval-harness dataset, one `06-dataset/cases/<sid>/` folder per
accepted artifact scenario.

Required: `--run RUN`. Optional: `--format FORMAT`, `harbor` (the default) or
`aeh`.

Code rather than a prompt, deliberately: two runs with identical stage-4 and
stage-5 artifacts must produce byte-identical suites, or variance can no
longer be attributed to a stage.

Each format carries one kind of scenario, and neither touches the other's
folder, so a run with both kinds needs both commands. `--format harbor` writes
a package for each active scenario that names no artifact-bound capability,
and removes every other package under `06-suite/`. `--format aeh` writes a case
for each active scenario whose capabilities are all artifact-bound, and
rewrites `06-dataset/` as a whole; the layout is under
[The agent-eval-harness dataset](artifacts.md#the-agent-eval-harness-dataset).

Prints one task directory or case folder per emitted scenario, then findings
(if any) on exit 1. A scenario the format does not carry is not a finding.
emit names it in a note on stderr, and the exit code does not change:

```
note: --format harbor does not carry 1 artifact scenario(s): scn-plan; emit them with --format aeh
note: --format aeh does not carry 4 tool scenario(s): scn-001, scn-002, scn-003, scn-004; emit them with --format harbor
note: no format carries 1 scenario(s) that mix binding kinds: scn-005
```

The last note names a scenario with both a tool-bound and an artifact-bound
capability, which neither format can test.

Exit 2, with nothing in `06-suite/` or `06-dataset/` changed, when emit cannot
use what it copies or runs. emit checks each before it writes anything:

- a missing or unreadable suite template in the folder `RUBRICA_SUITE_DIR`
  names, or in the installed package data: `verify.py` or `test.sh` for
  `harbor`, `rubrica_judge.py` or `verify_artifacts.py` for `aeh`;
- with `--format aeh`, a target pack that is not usable: the line names
  `00-pack/` and says that emit cannot score the tasks of the artifact-bound
  capabilities, and writes nothing (`rubrica check-refs` names why, against the
  manifest or `00-pack/`);
- with `--format aeh`, pack code that fails to load, a `render_input` that
  returns a value of the wrong type, or a context file over the size limit;
- with `--format aeh`, a pack with no `render_input.py`, since each case's
  input comes from it;
- with `--format aeh`, a file emit reads that cannot be read, such as a
  calibration verdict or a seed.

Each finding names the upstream artifact to change, and an instance with any
finding gets no package and no case. With `--format aeh`, an instance with no
verdict or a `re-seed` verdict is a finding, as it is for `harbor`, and so is
one with no current, passing calibration verdict: the finding names its
`05-calibration/` verdict and says to run `rubrica calibrate`. A seed on which
`render_input` raises, or gives a field or a path that breaks its rules (under
[The target pack](artifacts.md#the-target-pack)), is a finding on `seed.json`.
So is a value in the seed or in `render_input`'s fields that YAML cannot read
back the same way; one in the task is a finding on `task.json`, and so is an
assertion id that makes its calibration probe's name, `wrong_<id>`, too long
to be a key in `annotations.yaml`.

For `harbor`, against `04-instances/<sid>/expected.json`, a
`tool_called` or `tool_not_called` assertion, or a trajectory operation, is
refused when its capability declares no binding (`declares no binding`), or when
it is bound to an artifact type or a system (`bound to an artifact type`, `bound
to a system`), because emit drives only tool bindings. That holds when the
scenario's `capability_refs` do not name the capability, too: `check-refs` lets
a `tool_not_called` assertion name any declared capability. A `tool_called`
assertion or a trajectory operation is also refused when the world model carries
`services` and its `binding.tool` is not exactly a `services[].tools[].name`
(`bound to a tool the agent does not have`). This last rule uses the coverage
denominator's rule for a tool binding, as a backstop for a scenario that
claims such a capability anyway or a gate-1 hand edit that let one through: a
test for an HTTP route or a function is one no agent can pass. A world model
with no `services` key is not held to it, and a `tool_not_called` assertion is
not either, since asserting the agent never calls a tool it does not have is
trivially true rather than wrong.
Each is exit `1`, a repairable stage defect.

```bash
rubrica emit --run runs/run-20260806-123005
rubrica emit --run runs/run-20260806-123005 --format aeh
```

### `rubrica aeh-profile`

Writes an agent-eval-harness profile that runs the run's dataset, the one
`rubrica emit --format aeh` wrote, with the Rubrica judge.

Required: `--run RUN`; `--base EVAL_YAML`, the target's own eval config; and
`--out FILE`, where to write the profile.

The harness runs a target with the target's own eval config, which names the
agent, the outputs to collect and the judges. A profile is an eval config with
an `extends:` key: the harness reads the config it extends, then lays the
profile's keys over it. The profile this command writes looks like this:

```yaml
# Written by rubrica aeh-profile. Score with the judge folder on PYTHONPATH: "/home/me/runs/run-20260806-123005/06-dataset/judge"
extends: "../eval.yaml"
dataset:
  path: "/home/me/runs/run-20260806-123005/06-dataset/cases"
  workspace:
    files:
      - "brief.md"
      - "notes"
judges: !replace
  - name: "rubrica"
    module: "rubrica_judge"
    function: "judge"
```

- `extends` is the path of `--base`, relative to the profile's folder.
- `dataset.path` is the dataset's `cases/` folder, as an absolute path.
- `dataset.workspace.files` names each file and folder at the top of the case
  folders, other than `input.yaml` and `annotations.yaml`: the files
  `render_input` returned, and the pack's context files. The harness copies
  them into the agent's workspace, beside any files the base config names. A
  `__pycache__` and a `.DS_Store` are left out too, as `intake` skips them in a
  pack's `context/` (`pack.SKIPPED_NAMES`).
- `judges: !replace` replaces the base config's judges. A plain list in a
  profile is added to the base config's list, but a list tagged `!replace`
  takes its place. So the target's own judges do not score these cases. Only
  the Rubrica judge does.

**Where the profile goes.** Anywhere outside the run folder. The usual place is
beside the target's eval config, such as `eval-profiles/rubrica.yaml` in the
target's project. The folder must exist already, because `aeh-profile` makes no
folder. Then run the harness with the profile as its config, the way you would
run the base config. The profile holds absolute paths on this machine, so write
it again if the run moves, or on another machine. rubrica does not read the base
config: it checks only that `--base` is a regular file it can read.

**The PYTHONPATH line.** stdout prints the profile's path, then the line
`score with PYTHONPATH=<judge dir>`. `<judge dir>` is the run's
`06-dataset/judge/`, as an absolute path. The harness imports the judge by its
module name, `rubrica_judge`, so that folder must be on `PYTHONPATH` when the
harness scores the cases. The profile's first line says the same, as a comment.

**The base config's outputs.** The base config's declared `outputs` must cover
every path the pack's `render` writes (under
[The target pack](artifacts.md#the-target-pack)). The harness collects a file
the agent writes outside the declared outputs under `_modified/`, and the judge
ignores `_modified/`. So a case whose files land there scores low.

A file already at `--out` is replaced. The profile is written to a temp file in
the same folder and then moved over it, so a write that fails leaves the old
file as it was.

Exit 2, with nothing written, when:

- `--base` is not a regular file, or cannot be read;
- the run has no dataset cases: run `rubrica emit --run RUN --format aeh`
  first;
- the folder of `--out` does not exist or is not a folder, or `--out` is a
  folder;
- `--out` is in the run folder, or leads into it through a link. A link at
  `--out` is replaced where it sits, not followed, so a link in the run folder
  is refused even when it points outside the run;
- `--out` is the `--base` file;
- a path, or the name of a file in a case, holds a character YAML cannot hold.

It reports no findings, since it checks no stage's output. `check-refs` checks the
dataset.

```bash
rubrica aeh-profile --run runs/run-20260806-123005 --base eval.yaml \
  --out eval-profiles/rubrica.yaml
# eval-profiles/rubrica.yaml
# score with PYTHONPATH=/home/me/runs/run-20260806-123005/06-dataset/judge
```

### `rubrica smoke`

Runs the emitted suite against an agent roster and writes `07-report.json`.
It also replays the dataset's probes through the judge the dataset ships, and
writes `07-replay.json` (see "The replay" below). And it imports the runs an
operator made of the dataset with agent-eval-harness as trials, scores each
with the same judge, and writes `07-trials.json` and `07-failures.md` (see "The
trials" below). What it runs follows what emit wrote: the suite when
`06-suite/` has a package, the replay and the trials when `06-dataset/` has a
case, and both when the run has both.

Required: `--run RUN`. `--runs PATH`, which may be given more than once, names
harness run folders to import as trials ("The trials" below). `--agents PATH`
is a human-authored roster the pipeline itself never produces, and smoke needs
it only to run the packages:

- With a package, no case and no `--agents`, smoke exits 2 with
  `error: 06-suite holds packages, and running them needs --agents`.
- With a package, a case and no `--agents`, smoke runs `06-dataset/` only, and
  says so on stderr:
  `note: 06-suite holds packages, and running them needs --agents; smoke ran 06-dataset only`.
- With `--agents` and no package, smoke prints
  `note: --agents is unused: 06-suite has no packages` on stderr and goes on.
  It still reads the roster, so a roster it cannot read is still exit 2.
- With neither a package nor a case, smoke gives one finding: there are no
  emitted packages to run.

Each roster entry's `command` is a script that reads the task
on stdin (or its own arguments) and writes a stream-json transcript, the same
shape `suite/verify.py` already parses. A minimal roster:

```json
{
  "schema_version": "0.1",
  "agents": [
    {
      "role": "weak_baseline",
      "model": "no-tools-stub",
      "command": ["/path/to/agents/weak_baseline.sh"],
      "notes": "no tools"
    },
    {
      "role": "under_test",
      "model": "claude-sonnet-5",
      "command": ["/path/to/agents/under_test.sh"]
    },
    {
      "role": "oracle",
      "model": "claude-sonnet-5",
      "command": ["/path/to/agents/oracle.sh"],
      "notes": "handed the reference answer"
    }
  ]
}
```

```bash
rubrica smoke --run runs/run-20260806-123005 --agents agents.json
# runs/run-20260806-123005/07-report.json
```

The report renders one of four verdicts:

- **`healthy`** — the spread looks like a real test: the weak baseline mostly
  fails, the oracle mostly passes, the agent under test lands somewhere
  between.
- **`degenerate_trivial`** — the weak baseline's mean is above the ceiling.
  The tests are too easy to discriminate anything; this indicts the *suite*,
  not the agent under test.
- **`broken_labels`** — the oracle's mean is below the floor. **This indicts
  the gold labels or the verifier, not the agent** — an agent handed the
  reference answer that still cannot pass proves the scoring path is wrong.
  `broken_labels` outranks `degenerate_trivial` when a report could earn
  either: a suite that cannot even pass its own oracle is not trustworthy
  evidence about triviality either.
- **`inconclusive`** — not enough comparable data to render a verdict at all
  (a required role never scored, or too few tasks had every role score
  together). A statement about the run, not the suite.

**`smoke` is a gate, not only a reporter.** Any verdict other than `healthy`
comes back as a finding, so the command writes `07-report.json` *and* exits 1
with that finding on stdout — it does not exit 0 and leave the bad news inside
the JSON, because "exit 0 with `broken_labels` printed in a file nobody opened"
is how a broken suite gets shipped. The repair is never a re-run of `smoke`:
`degenerate_trivial` indicts the scenarios and `broken_labels` indicts the gold
labels or the verifier.

**The replay.** On a run whose `06-dataset/` has a case, smoke checks that the
judge the dataset ships scores as Rubrica does. It needs no roster:

```bash
rubrica smoke --run runs/run-20260806-123005
# runs/run-20260806-123005/07-replay.json
```

For each case, smoke runs calibrate again on the instance. It renders each
probe calibrate scored, the two references among them, into the files an agent
would write, with the pack's own code. Rubrica's scorer scores one more parse
of those files. Then `06-dataset/judge/rubrica_judge.py --replay` scores the
same files in a child process, one per case. The child runs under
`python -I -B`, with a bare `PATH`, in a temporary folder, so it writes nothing
into `06-dataset/`. It writes no bytecode either, so the judge process changes
nothing in the Python install that runs it, not even beside a package the
pack's code imports. Pack code that smoke runs inside `rubrica` itself, to
render and parse each probe, follows how `rubrica` was started: `python -B` or
`PYTHONDONTWRITEBYTECODE=1` keeps it from writing bytecode. The child is
stopped when it runs past the verifier timeout the suite's packages use
(`emit_harbor.VERIFIER_TIMEOUT_SEC`), and when smoke itself is stopped
(Ctrl-C, or the console's cancel). Each process the child started is stopped
with it, and when the child ends. Two scores agree when they differ by no more
than calibrate's tolerance.

Each finding but the first below is on the case's folder under
`06-dataset/cases/`, with no pointer. A finding about one probe names it in its
text:

- `SID's calibration verdict does not give each probe it built a name and a
  score, so SID was not replayed`, on `05-calibration/<sid>.json` at `/probes`:
  run `calibrate` again, then emit and smoke.
- `SID's annotations.yaml cannot be read, so SID was not replayed: WHY`, which
  says to emit again.
- `the shipped judge scores PROBE JUDGED, Rubrica's scorer RESCORED`: the
  judge, or the pack code it imports, disagrees with Rubrica.
- `the shipped judge raised for PROBE: ERROR`: the judge could not score those
  files.
- `the pack's round trip is not stable for PROBE: calibrate scored CALIBRATED,
  one more render and parse scores RESCORED`: one more render and parse does not
  give back the graph calibrate scored.
- One finding for the whole case when the judge does not finish in time, exits
  with a code other than 0, or writes no result smoke can read. The other cases
  are still replayed.
- None, and exit 2, for the refusals below.

A case whose calibration verdict is not current makes `06-dataset/` out of
date, and smoke then replays nothing (see "The whole-dataset rule" below). A
replay finding is a suite defect, like a verdict other than `healthy`. The
repair is in the pack or in emit, never a re-run of `smoke`. `07-replay.json`
records the three scores of each probe; [`replay`](artifacts.md#replay) gives
its fields. With no case replayed, smoke writes no `07-replay.json`, and
removes one an earlier smoke wrote.

The replay exits 2, writes no `07-replay.json` and prints one line on stderr
when the run's world model or scenario list is not a JSON object, or when the
pack cannot be used. No re-dispatch of a stage repairs either. When the run's
target pack is not usable and a capability is artifact-bound, the line names
`00-pack/` and says:

```
the run's target pack is not usable, so smoke cannot score the tasks of artifact-bound capability CAPABILITY, and writes nothing
```

`rubrica check-refs` names why, against the manifest or `00-pack/`. Pack code
that does not load, and a pack function that returns what no correct pack
returns, are exit 2 too, with the line naming the pack file, as for
[`rubrica calibrate`](#rubrica-calibrate). smoke checks each of these before it
runs a package, so a run with both halves exits 2 before any agent runs.

**The trials.** An operator runs agents on the dataset with agent-eval-harness,
and each harness run writes a run folder. `--runs` imports run folders as
trials, and smoke scores every stored trial with the judge the dataset ships,
as the harness scores a case:

```bash
rubrica smoke --run runs/run-20260806-123005 --runs harness-runs/
# runs/run-20260806-123005/07-replay.json
# runs/run-20260806-123005/07-trials.json
# runs/run-20260806-123005/07-failures.md
```

A PATH is a run folder, or a folder with run folders directly inside it. A run
folder is a folder with a regular `run_result.json` and a `cases/` folder. Each
case a run folder ran is one trial, under `07-trials/<trial_id>/<scenario_id>/`,
and its trial id is the run folder's name, the harness's run id: each repeat
of a case is a harness run of its own. [`trial`](artifacts.md#trial) gives the
import's rules: the files it copies, the case folders it skips with a note on
stderr, and the ones that are findings. `--runs` needs the cases of
`06-dataset/`. On a run with none, smoke exits 2 and says to run
`emit --format aeh` first.

A trial id imported again is replaced whole, with a note on stderr: a case
the new run folder does not import is gone with it. Without `--runs`, smoke
scores every stored trial again: after a new pack and a new emit, the trials
get the new judge's scores without new runs, except a trial whose case's
`input.yaml`, or another file of its case but `annotations.yaml`, changed,
which must be run again.

For each case, smoke gives the case's stored trials to the judge in one child
process, run as the replay's is, each with the files the harness gives a judge
and the case's `annotations.yaml`. A file is read as UTF-8 with universal
newlines, as the harness reads it on a UTF-8 locale. One that is not UTF-8 is
the harness's marker for a file that is not text, and the judge scores it 0. A
trial that timed out, exit code `-1`, is scored on what it wrote.

`07-trials.json` lists each case of `06-dataset/` with its trials, the score of
each, and the causes of each score: what cost it score, by the judge's
breakdown. `07-failures.md` renders it for a human, case by case;
[`trials`](artifacts.md#trials) gives both. smoke writes them whenever a trial
is stored, and removes them when none is. Stored trials of a case that is no
longer in `06-dataset/` stay on disk and are left out, with a note on stderr.

A score below 1 is not a finding. It is the trial's score, and its causes are
what a human rules on, with [`rubrica rule`](#rubrica-rule). smoke's findings
about the trials (exit 1) are:

- the import's, on `07-trials/<trial_id>/<scenario_id>`: a case folder with no
  `input.yaml`, which the harness did not run, and one whose `input.yaml` is not
  the dataset case's. Each says to run the case again and import it. The
  harness can stop a case before the agent runs, when a hook fails, say, and
  the target pack's files can be the cause. A new run then fails the same way
  until the pack is fixed, so the first also names the pack fix:

  ```
  trial TRIAL of SID has no input.yaml: the harness did not run the case (ERROR); if the target pack's files cause it, fix the pack with rubrica repack and rubrica emit --format aeh first; then run the case again and import it
  ```

  ERROR is the error the harness recorded for the case, and ` (ERROR)` is left
  out when it recorded none.
- `trial TRIAL of SID has no score: REASON`, on the trial's `trial.json`, with
  no pointer, for each stored trial that has no score. The reason says why: its
  `trial.json` is not a trial record; the import found the trial unscorable
  (the harness recorded an error for the case, for one); it answered an earlier
  `input.yaml`, so run the case again and import it; it answered an earlier
  case, `it answered an earlier case (PATH changed); run the case again and
  import it`, with `PATH is new` or `PATH is gone` for a file added to the case
  or taken from it since the import; its stored files changed since the import,
  so import it again; the shipped judge raised for it; or the judge process
  failed for its case. A trial is held to every file of its case but
  `annotations.yaml`, which the agent never sees: a change to the task's
  assertions rewrites that file alone, so the stored trials are scored again
  with no new runs.
- One finding on the case's folder under `06-dataset/cases/` when the judge
  process does not finish in time, exits with a code other than 0, or writes no
  result smoke can read. No trial of the case it was given has a score then.

**The whole-dataset rule.** While `06-dataset/` is not the dataset emit would
write now, a score against it means nothing, so smoke replays nothing, imports
nothing and scores nothing. That is so when a file of it changed after emit;
when its judge is not the one this Rubrica ships, as for a dataset that another
version of Rubrica emitted, whose judge may give no breakdown; or when a case is
not one emit would write now, as when its calibration verdict is out of date:
each is a finding `check-refs` gives on `06-dataset/`. smoke
removes `07-replay.json`, `07-trials.json` and `07-failures.md`, gives those
findings, which say to emit again, and prints on stderr:

```
note: nothing was replayed, imported or scored, because 06-dataset is out of date
```

Exit 2, before anything is run or written: a PATH with no run folder; a run
folder whose name is not a safe path segment; two run folders whose names are
one trial id; a `run_result.json` or a `collection.json` that is missing, is
not JSON, or has the wrong shape; a file of a run folder that smoke cannot read,
one whose path is longer than the disk opens included, which the line names;
and each refusal of the replay above. smoke checks them, and the roster, before
it runs any package of `06-suite/`.

## Measuring what a run produced

The three commands below are the measurement tools, and they are the ones
nothing in the pipeline dispatches: no stage runs them, no `invokes` list names
them, and nothing in the artifact contract expects their output. None writes
inside a numbered stage directory — `compare-gold` and `sample-for-review`
write under `measurement/`, and `diff-runs` writes nothing at all, printing its
report to stdout. Each of the first two takes a run that already has a
`06-suite/`; `diff-runs` takes two runs and compares them stage by stage.

### `rubrica compare-gold`

Measures recall and novelty against a hand-authored gold benchmark the
pipeline itself never produces.

Required: `--run RUN`, `--gold PATH`. An example two-task benchmark:

```json
{
  "schema_version": "0.1",
  "target": "aap2",
  "tasks": [
    {
      "id": "bench-001",
      "goal_id": "goal-triage",
      "hop_depth": 2,
      "capability_refs": [
        {"capability_id": "cap-find-jobs", "outcome_class_id": "oc-success"}
      ],
      "notes": "the hand-authored triage task scn-001 should match"
    },
    {
      "id": "bench-002",
      "goal_id": "goal-triage",
      "hop_depth": 1,
      "capability_refs": [
        {"capability_id": "cap-find-jobs", "outcome_class_id": "oc-empty"}
      ],
      "notes": "an empty-result triage task the generated suite never produced"
    }
  ]
}
```

Writes `measurement/recall.json` and `measurement/recall.md`. Prints only the
`recall.md` path on stdout, because stdout is the findings channel; the
rendered markdown goes to stderr, where a human reads it and no machine
parser is affected. Exits 1, with one summary line per cause, if any of these holds:

- `02-scenarios.json` could not be read, so no recall was measured (the recall
  is `null`, not `0.00`);
- one or more gold tasks went unmatched, even if the rest matched;
- one or more generated tasks are `spurious`, meaning they add no coverage axis
  beyond the gold set, even if every gold task matched.

A gold task and a generated task can pair only when they share a goal and their
capability cells overlap by at least half. Each pairs with at most one
partner, and the pairing chosen is the one that matches the **most** gold tasks
— not the first good pair found — so a gold task that could be matched is never
reported unmatched. Among pairings of equal size the larger total overlap wins,
then the smaller ids, so the same inputs always give the same result.

A run with no `06-suite/` (emit has not run, or the folder was removed) is
one exit-1 finding naming `06-suite/` — no emitted suite to compare — and
nothing is written, so an older `recall.json` and `recall.md` stay as they
were; a recall of 0.00 there would blame the gold list for a suite that does
not exist. Nothing is printed on stdout but that finding, since no report path
names a file this call wrote. A `06-suite/` that cannot be read exits 2.
`emit` creates `06-suite/` only by writing a package into it, so a first emit
that rejected every scenario leaves no `06-suite/` and gets this same finding;
a `06-suite/` that exists but is empty (an earlier emit whose packages were
all later rejected) is a real suite of zero tasks and measures as before.

Task ids in the gold file must be unique: a file that repeats one is refused
with exit 2, naming the repeated id, and nothing is written.

```bash
rubrica compare-gold --run runs/run-20260806-123005 --gold gold.json
# runs/run-20260806-123005/measurement/recall.md
# [recall] .../measurement/recall.json#/unmatched_gold: 1 authored task(s) ...
```

**Recall is a smoke signal, not a metric to optimize.** With a small
denominator, one task is a large percentage swing — noise, not improvement.

### `rubrica diff-runs`

Per-stage stability across two runs.

Required: `--a A`, `--b B` (two run directories).

Prints a JSON report with a `comparable` boolean, `incomparable_reasons`, and
a per-stage `stages` breakdown. Incomparability is reported as data in the
JSON plus a `warning:` line on stderr — never mixed into stdout, since stdout
is the findings channel and a JSON document mixed with finding lines would
break a line-oriented parser.

Two runs are comparable only if their manifests pin the same input bytes, the
same model, effort and skill hash per stage, the same `limits` (each named with
both values when they differ, a limit on one side only included) and the same
`phase` declaration or none on both.

```bash
rubrica diff-runs --a runs/run-A --b runs/run-B
# {"comparable": true, "incomparable_reasons": [], "stages": {...}}
```

### `rubrica sample-for-review`

Writes a stratified human-review packet over the emitted suite.

Required: `--run RUN`. Optional: `--size SIZE` (default 3).

Writes two files under `measurement/review/`: `packet.md`, the packet a
person reads, and `sample.json`, a machine-readable record of the same sample
(format `rubrica-review/1`, holding the run id, the size asked for, the sampled
tasks and the review questions). `sample.json` carries no timestamp, so two runs
over the same suite write the same record. Prints only the `packet.md` path on
stdout, and only when a packet was written.

Exit codes:

- `0`: the packet and `sample.json` were written.
- `1`: findings, one `[review]` line each on stdout. Two causes write
  **nothing**: there are no emitted packages in `06-suite/` (run `emit` first),
  or `02-scenarios.json` could not be read. A third cause writes **both files
  first**: the suite has no high-confidence accept to sample, because verdicts
  are missing, damaged or not a schema-valid accept, so the packet may miss a
  blind spot shared by the labeler and the adversary. Here the path is printed,
  then the findings, so a flagged packet is still a usable one.
- `2`: `--size` is below 1, or `--run` is not a run directory (no readable
  `manifest.json`). Nothing is written.

```bash
rubrica sample-for-review --run runs/run-20260806-123005
# runs/run-20260806-123005/measurement/review/packet.md
```
