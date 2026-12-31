# The browser console

`rubrica-console` opens a local web page from which you can start a run, run each
stage, watch dispatches as they happen, hold the human gates, and read every
report. It does what the shell helpers around `scripts/dispatch-stage.sh` do, with
the state of the run on screen instead of in your head.

```bash
uv run rubrica-console --runs-dir runs          # every run in runs/
uv run rubrica-console --run runs/run-20261007-143204   # open one run
# prints http://127.0.0.1:8765/ — open it in a browser; Ctrl+C stops it
```

Its code is in [`console/`](../../console/README.md) at the repository root, apart
from the `rubrica` package: it drives the pipeline only through the `rubrica` CLI and
`scripts/dispatch-stage.sh`, and nothing in `src/` imports it.

Prompt stages need a checkout of this repository (the console calls
`scripts/dispatch-stage.sh`), `claude` and `jq` on `PATH`, bash 4 or newer — on
macOS, `brew install bash` — and **the console's own model credentials**, set on
its Settings page. Without them the page says so, and code steps and gates still
work.

## Model access

The console does not use the credentials of the shell it was started from, or
Claude Code's own settings. Open **Settings** and give it its own: a base URL
(blank for the default Anthropic API), an auth token or an API key, and any extra
headers your gateway needs — `x-context-guru-token`, for instance. **Copy from
Claude Code settings** fills them in from `~/.claude/settings.json` on the server,
without the values passing through the page. Saving, copying and reading the file
all hold each field to the same rules (a base URL starts with `https://` or
`http://` and, like a secret, has no spaces or line breaks; a header name has
neither, and stored headers are a set of name and value pairs), so a
value one of them refuses is never stored by another, and a stored one that breaks
them is marked on the page for you to fix. Stored headers that are not such a set
are marked above the header rows, with no rows shown; saving with header rows
replaces them. Copying refuses an `ANTHROPIC_CUSTOM_HEADERS` that is not text, or
a line in it that is not `Name: value`, naming the line. **Test connection** makes one tiny
real call through the same path a dispatch takes (about $0.002).

They are kept in `~/.config/rubrica/console-credentials.json` (or `--credentials`),
readable only by you. The page never gets a secret back — only whether it is set
and its last four characters — and the file picker will not show or accept that
file. Every dispatch gets exactly these credentials: any `ANTHROPIC_*` variable in
the console's own environment is removed first.

This is why: a dispatch used to borrow whatever the starting shell had, and
`dispatch-stage.sh` copies a token and a base URL from Claude Code's settings but
not a gateway's extra header. Started from a plain terminal, every dispatch of a
real run was refused with a 401.

## What you see

**Runs.** Every run under `--runs-dir`, how far it has got, what is next, and what
the console has spent on it.

**New run.** One way in: point at the files and folders that matter, and they are
the run's starting point. Triage reads them and chooses what the run reads, and the
run stops at gate 0 for you to approve that choice. Creating a run calls no model.
(`rubrica intake --input`, which skips triage and gate 0, is still there from the
command line.)

The picker has a checkbox on every file and folder, a path box, a filter for the
folder you are in, *select all here* / *clear here*, and a summary of what is in and
out with a live file count. Checking a folder takes everything inside it; open it
and uncheck anything to leave that out. A half-filled box is a folder that is partly
in. The selection is kept as you move between folders.

What a selection becomes for `rubrica survey`:

- each checked folder, and each checked file not inside a checked folder, is one
  `--corpus` — survey walks a folder and reads a file as named;
- each thing you unchecked inside a checked folder becomes an `--exclude` pattern,
  shown on the form before the run is created. Survey cannot take something back in
  from inside a folder you left out, so the picker greys that out and says why. An
  exclusion applies under *every* checked folder, and one with no folder in it (a
  file at the top of a folder) also leaves out every file with that name below it —
  the form says so when either applies. A file you checked by name is never
  excluded.

**A run.** On the left, every step of the pipeline in order, grouped by phase:
triage, world model, each round, suite. Each step is one of:

| Status | Meaning |
|---|---|
| done | its output is on disk (and its checks passed, or you accepted them) |
| ready | the next thing to do — or, for a gate, waiting for you |
| running | a job is running it now |
| failed | a check reported findings you have not repaired or accepted |
| waiting | an earlier step is not done, or the step cannot yet tell what it has to do (its reason says why) |

Status comes from the run's files, not from the console's memory, so a run you
drove by hand, or with `rb-orchestrate`, shows up correctly too. A fan-out step
shows how many members are done; running it only dispatches the missing ones, so
it is always safe to run again after a crash.

On the right, the selected step: what it does, the exact commands a click runs,
its members, and every job that has run it — each dispatch's turns, cost and last
action, and each command's log.

## Running things

- **Run** runs one step. Anything that calls a model asks first, saying how many
  dispatches it will start and, once the run has some history, what they have cost
  on average.
- **Run to next gate** runs steps in order and stops at the next human gate, at any
  check that reports findings, at a step that exits 2, or at anything that needs you.
  It stops at smoke for an agents roster file only when `06-suite/` has a package,
  since only the packages run agents; a `06-suite/` that cannot be listed counts as
  having one. On a run whose only output is `06-dataset/`, a chain that reaches
  smoke from emit needs no roster: it runs smoke once, with no harness runs, so the
  replay is written and any trials already imported are scored. If none has been
  imported, smoke is still not done, so the chain stops there with the step's
  reason, and the step is not failed: only you can give harness runs. A chain
  never runs smoke twice; if smoke exits clean with an output it owes still
  missing, the chain stops and names it. A round's later steps are only known once
  the round before them finishes, so the confirmation is a lower bound across the
  round loop.
- **When smoke is the next step**, the page asks for what the step still needs: an
  agents roster file only when `06-suite/` has a package, and harness run folders
  while `06-dataset/` has a case and no trial has been imported. It offers no
  **Run to next gate** then: it says what smoke needs and sends you to the step.
  There the roster field shows only when a package needs one, and **Run** will not
  start without it. A roster given on a run with no package is not passed to
  smoke. Whenever `06-dataset/` has a case, the step also shows a **Harness run
  folders** box, one folder per line: run each case of `06-dataset/` with the
  harness, then give its run folders, or a folder that holds them, and each line
  becomes one `--runs`. With none, smoke replays the dataset and scores the trials
  already imported. The step is done once each output due is written:
  `07-report.json` for the packages, and `07-replay.json` and `07-trials.json` for
  the cases, so a run with both needs all three.
- **Model, effort and cap** in the top bar are passed to each dispatch as
  `RUBRICA_MODEL`, `RUBRICA_EFFORT` and `RUBRICA_BUDGET`, and recorded with
  `record-stage`. They are remembered per browser. One exception: once some of a
  fan-out's members are on disk, the rest of that fan-out must be dispatched with
  the model, effort and skill file the earlier members used, because
  `manifest.stages` records one of each per stage. A Run that resumes the missing
  members, or a repair that re-dispatches some, with a different model or effort,
  or after the skill file has changed, is refused before anything is dispatched or
  spent; the message says which value differs and what the earlier members used. A
  run whose console record predates saving that model is refused the same way, as
  unknown. This holds across rounds too: a later round's propose and score count
  every earlier round's parts as members already on disk, so round 2 must use the
  model, effort and skill round 1 used, and the refusal names the round. Moving
  only that round's outputs aside does not clear it, because the earlier rounds'
  parts still count: to switch, move every round's propose parts
  (`02-scenarios/round-N/`) and score parts (`03-score/round-N.json`) aside and
  start the loop again from round 1; the refusal says so, and names the values
  the earlier rounds used as the other way on. For any other step, run it from
  scratch (see below). The same holds for
  **Act on re-seed and reject verdicts**: a re-seed re-dispatches instantiate and
  challenge members (even when every instance is re-seeded, since the follow-up
  does not re-record those stages), and a reject re-dispatches score, so it must use the model, effort and skill each of those stages used
  before. Otherwise it is refused up front, naming the stage. That step writes no
  outputs of its own, so running it from scratch never clears the refusal. For a
  reject, score's parts in every round count, even in a one-round run: to switch,
  move every round's `02-scenarios/round-N/` and `03-score/round-N.json` aside and
  start again from round 1. For a re-seed, move that stage's outputs aside
  (`04-instances/` for instantiate, `05-verdicts/` for challenge) and run that
  stage's own step from scratch; the refusal names the step. Either refusal also
  names the values used before, as the other way on. **Act on failed
  calibrations** re-dispatches the same three stages, so the same rule and the
  same ways out apply to it.
- At most `--max-parallel` dispatches (default 3) run at once, across every run the
  console drives. Three is the cap `rb-orchestrate` uses for the shared gateway.
- **Cancel** stops a job's running dispatches. Its finished members stay on disk.
- **A fan-out stops itself** when its first three dispatches all fail without
  spending anything — that is a failure to reach the model (credentials, gateway,
  model id), and every other member would fail the same way. The step shows the
  model call's own error. A dispatch that spent money and then failed does not count.

## Running the same inputs again

Each run keeps what it was made from — every folder and file you picked,
what you unchecked, the target, the limits — beside its console records. **New run
from these inputs**, on a run's page, opens the New run form already filled in;
change anything, then create. For a run the console did not create, the form is
filled from the run itself (a survey run's folders, named files and exclusion
patterns, or a hand-picked run's input files, which become named files), and the
page says so. The New run form also
keeps a draft in your browser, so leaving the page does not lose a selection.

## Deleting a run

**Delete run**, on a run's page, removes the run's folder and the console's own
records for it under `console/<run name>/`. It cannot be undone, so you type the
run's name to confirm, and it is refused while a job is still running on the run
(cancel it first). Dispatch transcripts in the lab directory are shared between
runs and are left alone.

## When a check fails

A check that exits 1 marks the step **failed** and keeps its findings. Then:

- **Repair (one attempt)** re-dispatches the step with the findings attached,
  word for word, through `RUBRICA_FINDINGS_FILE`. For a fan-out, the repair first
  re-runs the step's checks as the run stands now, dispatching nothing and spending
  nothing. If they pass (or every line left is waived or accepted), the job ends
  succeeded, the step is done, and its one repair is still unspent. If they still
  fail, those fresh findings replace the saved ones and the repair uses them, so a
  fix or a `waive` you made since the failure counts. Each member gets only the
  finding lines that name it. If any finding line names no member (one against
  `manifest.json` or `01-world-model.json`, say), the repair does not start: the job
  stops, quotes those lines, lists all of them in `repair/<job id>/unrouted.txt`,
  and the step keeps its one repair for after you fix or `waive` them and click
  Repair again. A `[waived] ` line never blocks it. If the repair fails too,
  the step halts, as `rb-orchestrate` would.
- **Accept these findings and continue** records your reason in `decisions.md` and
  treats those exact lines as accepted from then on. A later check that prints the
  same line no longer fails; a new line still does.
- **Run again from scratch** is there when you have fixed something by hand. It
  dispatches only the members whose output is missing, so it resumes with the
  model, effort and skill the earlier members used. For a true fresh start, with a
  new model, move the step's outputs aside (for extract, `01-claims/`) and then
  Run it: with no member on disk, the console forgets what the earlier dispatch ran
  with, dispatches every member, and records the new model. For propose and score
  in round 2 or later, this round's outputs are not enough: move every round's
  `02-scenarios/round-N/` and `03-score/round-N.json` aside and start again from
  round 1, since those stages are recorded once for all rounds. The same restart
  is how a reject on **Act on re-seed and reject verdicts** gets a new score
  model. That step has no outputs to move aside, so a re-seed with a new model
  means running **Build a test instance for each active scenario** (or
  **Challenge each instance**) from scratch first.

A code step (a seal, for instance) offers no repair: its findings name an
artifact an earlier stage wrote, which is where the fix belongs.

A check that exits 2 halts the job with no repair, because re-dispatching cannot
fix a harness or filesystem problem.

## A run with an artifact scenario

When a scenario tests files that the target writes (its capabilities are bound to
the target's pack), two more steps come after **Act on re-seed and reject
verdicts**, before gate 3. On a run with no such scenario, neither step is shown.

- **Calibrate each artifact instance** runs `rubrica calibrate --run`, then
  `validate --stage calibrate` and `check-refs`. It is code: it checks each test with
  the target's own gate and writes one verdict per test to `05-calibration/`. A
  test that fails is not this step's finding: the next step acts on it when
  challenge accepted it, and **Act on re-seed and reject verdicts** when challenge
  did not. A verdict that is out of date or missing is fixed by running this step
  again. Any other finding on a file under `05-calibration/` (a verdict for no such
  scenario, say) fails the step, and you fix it or accept it, as for any code step.
- **Act on failed calibrations** acts on each failing test whose challenge verdict
  is `accept`; a test with another verdict is for **Act on re-seed and reject
  verdicts**. A test has one re-dispatch, and a re-seed spends the same one. While
  it is unspent, calibrate's lines for the test are attached, word for word, to a
  new instantiate dispatch, and then challenge and calibrate run again. A test that
  passes by the time calibrate runs has nothing to redo: nothing is dispatched for
  it, its re-dispatch stays unspent, and the job's message names it. A test that
  fails after that, or whose re-dispatch a re-seed spent already, is ruled rejected
  through score, with `RUBRICA_REJECT`, and score's part is held to that notice
  by `validate --stage score --rejected`, as after every rejection through score,
  a reject on **Act on re-seed and reject verdicts** included. Then both seals
  run, and calibrate and `check-refs` run once more. A test whose one fix passed
  at gate 4 (see **Fix the tasks ruled task defects** below) gets no calibration
  repair: when it fails, it is ruled rejected, whatever re-dispatch it has left.

Once `05-calibration/` exists on a run with an artifact scenario, three earlier
steps also run calibrate and `validate --stage calibrate` before their `check-refs`:
**Build a test instance for each active scenario**, **Challenge each instance** and
**Act on re-seed and reject verdicts**. Each of them can dispatch a test again (a
Run or a Repair), and `check-refs` must never read a verdict older than the test it
is about. A failing test does not fail **Build a test instance for each active
scenario** or **Challenge each instance**, whatever its challenge verdict. When
challenge accepted it, it is left to **Act on failed calibrations**. Otherwise it
is left to **Act on re-seed and reject verdicts**, once challenge has judged it. In
**Act on re-seed and reject verdicts** itself, only a test that challenge accepted
is left. A failing test with another verdict that is still active after that step
is one whose rejection did not take, so it fails the step.

A verdict that is still out of date, missing or malformed after calibrate means
that calibrate could not read the test's files (a missing reference, say). In these
three steps and in **Calibrate each artifact instance**, `validate --stage
calibrate` leaves that verdict to the `check-refs` after it, which names both the
verdict and the test's files. It does so only once `05-calibration/` exists,
because only then does `check-refs` report a verdict. When calibrate can read no
test at all, it writes no verdict and no folder, and the step fails on the lines
of `validate --stage calibrate`; calibrate's own lines, which name the files it
could not read, follow them in the findings. In a Repair of **Build a test instance
for each active scenario**, the line on the verdict goes to that test's member,
with the lines on its files, because rebuilding the test is the fix. A verdict for
no active artifact scenario names no member, so the repair does not start, as for
any such line.

After smoke, on such a run and only on such a run, come these steps:

- **Fix the tasks ruled task defects** comes first. It acts on each active test
  whose `task_defect` rulings ask for its one fix (see gate 4 below), and on each
  passed fix whose test is not scored again yet. In this order: `rubrica
  fix-start` for each such test with no fix yet, which copies its instance into
  `07-fixes/<id>/before/`; the instantiate stage with `RUBRICA_FIX=1` for each
  open fix; `rubrica fix-check` for each, which passes or fails the fix; the
  challenge stage for each passed fix, since a pass removes the test's verdict;
  `validate --stage challenge`; calibrate, `validate --stage calibrate` and
  `check-refs`; then `rubrica emit --format aeh`, `validate --stage emit`,
  `rubrica smoke`, with no harness runs and no roster, which scores the trials
  already imported again, and `check-refs`. Nothing is moved into
  `superseded/` for a fix: the instantiate dispatch changes the test where it
  is, and the challenge finds no verdict to move. A fix that fails its check is
  put back as it was, and nothing more runs for it: the test is the next step's
  to remove. A fixed test that challenge does not accept, or that fails
  calibration, halts the job before emit, and the message names it: the fix was
  its one change, so it gets no re-seed and no calibration repair. The next step
  rejects it instead, through score and both seals: **Act on re-seed and reject
  verdicts** for a `reject` or `re-seed` verdict, and **Act on failed
  calibrations** for a failed calibration, however much of its one re-dispatch is
  left. Its case is still in `06-dataset/` then, so that step's `check-refs`
  leaves the lines on the case to **Remove the tasks ruled task defects**, which
  emits and smokes again. A job that stopped with a fix
  open picks up there: an open fix whose instance is still the copy is
  dispatched again, and one whose instance has changed is checked as it stands.
  A job that stopped after a fix passed dispatches only what is missing: the
  challenge stage only for a test with no verdict yet. It then runs the checks,
  calibrate, emit and smoke again, so nothing is dispatched twice. The Run
  dialog counts the dispatches a Run sends now. The step dispatches instantiate
  and challenge, so the model, effort and skill files those stages used before
  apply, as for a re-seed. It spends none of the one re-dispatch a re-seed and a
  calibration repair share. While the step has work on a test, **Challenge each
  instance** and **Calibrate each artifact instance** leave that test to it. The
  step is done only when no active test asks for a fix, and each passed fix's
  test has its verdict, a current case in `06-dataset/` and current trials in
  `07-trials.json`. A finding on the whole dataset or the whole report, such as
  a report that scored an older `06-dataset/` after emit and before smoke, also
  keeps it not done, though `check-refs` then names only that finding. While a
  removal is in progress, that finding is the removal step's instead: its emit
  and smoke score the fixed test too, and a Run of that step resumes the
  removal.
- **Remove the tasks ruled task defects** acts on each active test that has a
  `task_defect` ruling in force and gets no fix (see gate 4 below): its fix
  failed, or it was ruled a task defect again after its fix, or the ruling was
  made with `--remove`. A failed fix whose copy is not back, after a
  `fix-check` that halted while it put the copy back, comes first: the step
  runs `rubrica fix-check` for it, which puts the copy back, as `check-refs`
  says. Until then **Challenge each instance** and **Calibrate each artifact
  instance** leave that test to this step. Score rules each one rejected, with
  `RUBRICA_REJECT`, and both seals run. Then, in this order:
  `rubrica emit --format aeh`, which writes the dataset without the test's case;
  `validate --stage emit`; `rubrica smoke`, with no harness runs and no roster,
  which scores the trials already imported again; and `check-refs`. Before the
  seals, score's part is held to the notice by
  `validate --stage score --rejected` with the same ids, as after every
  rejection through score: a part that does not rule each of them rejected, or
  that changes a scenario the notice does not name (a duplicate of one it names
  aside), fails the step at
  **validate score**, with its lines as the findings, so nothing is sealed,
  emitted or scored again for nothing. The step
  dispatches score, so the model, effort and skill file score used before
  apply, as for a reject on **Act on re-seed and reject verdicts**. The step is
  done only when no test ruled a task defect is still active, and no scenario
  that is not active in `02-scenarios.json` still has a case in
  `06-dataset/cases/` or a task in `07-trials.json`. That second half reads no
  ruling, and holds the step for a scenario rejected for any reason. So a job
  that stopped after the seals and before emit or smoke had run (a halt, a
  cancel or a restart) leaves the step ready. The test is rejected by then, and
  `rubrica rule` refuses a ruling on a test that is not active, so the removal
  stands. Running the step again finishes it: it sends nothing to score and
  picks up at emit. A job that stopped after score and before the seals leaves
  the test active while score's part already rules it rejected: `rubrica rule`
  refuses a ruling on it then too, and running the step again sends it to
  score again. When the removal would remove every active artifact test, as
  after a failed fix of the last one, no command can make it yet: the step's
  reason gives the text `check-refs` gives, that removing the last artifact task
  is not supported yet, and names the entry in
  [`docs/design/limitations.md`](../design/limitations.md) that says what to do
  by hand. A Run halts with that text, and nothing is sent to score. The same
  holds once a follow-up has ruled the last active artifact test rejected: a
  fixed test that challenge did not accept or that fails calibration, or a test
  that fails calibration after its one re-dispatch. Its case is still in
  `06-dataset/` then, and emitting again would write no `06-dataset/`, so the
  step's reason is that text too, and a Run halts with it before emit. When
  `07-rulings.json`, `06-dataset/cases/` or `07-trials.json` cannot be read, the
  step is not done and its reason says so. When `07-fixes/` or a fix record in it
  cannot be read, both this step and the fix step are held, and their reason says
  to run `rubrica check-refs`, which names the file. Whether a test has had its one
  fix is not known then, so **Act on re-seed and reject verdicts** and **Act on
  failed calibrations** cannot tell a fixed test from one with its re-dispatch
  left. Both are held too: each is waiting with the same reason and lists no test,
  and a Run, a Repair or an Accept of either is refused. A run with no `07-fixes/`
  holds neither. The step cannot be accepted
  as it stands: to keep a test that is still active, rule its cause again with
  `rubrica rule`, since the latest ruling on a cause is the one in force.
- **Gate 4** is last. Smoke is done only once it has written `07-trials.json`,
  so gate 4 is never ready before that file exists: no real run has been
  imported and scored before then.

Each `check-refs` and smoke before gate 4 leaves the lines gate 4 is held to
(the trials and the rulings, as `rubrica check-refs` lists them) to gate 4, so
they do not fail the step that prints them. A trial with no score is one: smoke
prints it as a `[smoke]` line and `check-refs` as a `[refs]` one, so the two are
matched without the part in brackets. A smoke whose only findings are trials with
no score is therefore done, and a chain stops at gate 4, which lists them. The
paths smoke prints for the files it writes are never findings either. Any other
smoke finding, such as a judge that could score no trial of a case, fails the
step.

Once `05-verdicts/` exists, `check-refs` names each test that has no challenge
verdict. **Build a test instance for each active scenario** leaves that line for
its own members, since **Challenge each instance**, the next step, judges them.

## Gates

A gate shows its `gate-brief` split into sections, one card each. A long section
shows its first lines and can be filtered, and lines of the form `name: 12/40 ...`
get a bar. Each section has a **Comment** button. Your comments and an overall
note are kept as a draft in your browser until you send them, and are joined into
one line of `decisions.md`. Earlier notes on the gate are listed under the brief.

**Record feedback, don't approve yet** writes
`console: feedback on gate N, not approved: <your review>` and leaves the gate
open. No model step reads `decisions.md`, so feedback reaches the record and the
next person, not a stage: to change what a stage produced, edit its file or re-run
the step, then approve. **Approve** records
`human gate N (console): <your review>` with `rubrica decide`; at gate 0 it first runs
`rubrica intake --run`, which admits what triage chose. A blocking gap is listed on
gate 1, and approving gate 1 is your ruling that the run may go on. From gates 1
to 3 you can also **waive** a finding (`rubrica waive`) or **change a limit**
(`rubrica set-limit`). After a round's coverage is sealed you can **stop the round
loop** there.

Gate 4 shows only on a run with an artifact scenario. Its panel has a **Rule a
cause** form in place of the waive and limit forms: pick a test and one of its
causes, both read from `07-trials.json`, then a ruling (`agent_error`,
`task_defect` or `pack_defect`) and a reason, and it runs `rubrica rule`. For a
`task_defect` the form also shows a **Remove without a fix** box: ticked, it runs
`rubrica rule --remove`, which removes the test with no fix. The box is not shown
for the other rulings, and the console refuses `remove` with them. A ruling
`rubrica rule` refuses, such as a `task_defect` on a cause that is not an
assertion cause, or any ruling on a test whose fix is open or has failed its
check, halts the job with nothing recorded. A first `task_defect` on a
test makes **Fix the tasks ruled task defects** ready, and one on a test that gets
no fix makes **Remove the tasks ruled task defects** ready. **Approve** at gate 4
refuses while gate 4 has an open finding (a cause with no ruling, a trial with no
score, a test with no real run, a ruling that asks for a fix) and says to run
`rubrica check-refs` to list them. Approve, or a `human gate 4: <note>` line in
`decisions.md` written with `rubrica decide`, is the only way past gate 4: the
console's accept action, which can mark a step done as it stands, refuses gate 4,
and its refusal names both ways.
Gate 4 has no waive form because each of its findings is closed by a ruling or a
fix, never waived, and it has no limit to change. Once approved, gate 4 stays
done, even when a later import or ruling opens a finding again; see
[`docs/design/limitations.md`](../design/limitations.md).

A gate counts as passed when `decisions.md` has a line starting
`human gate N (console):` (what **Approve** writes) or `Gate N:` (the form
hand-written decisions have used), or, for gates 0 to 3, when a later stage has
already run. Gate 4 counts as passed only on a line starting `human gate 4`:
`human gate 4 (console):`, or a `human gate 4: <note>` line, the form
`rb-orchestrate` records a human's word in. A `gate 4:` or `Gate 4:` line does
not pass it, whoever wrote it, since only a human passes gate 4. The
colon is required, so a note such as `gate 2 not approved: ...` or
`gate 3 is still open` does not pass the gate. Nor does a hand-written
`Gate N:` or `human gate N:` line whose text after the colon starts with
`not approved`, `rejected`, `changes requested` or `not passed` —
`Gate 1: changes requested ...` leaves gate 1 open. A
`human gate N (console):` line always counts, whatever its note says: only
**Approve** writes it, and clicking Approve is the approval, so a note such as
`rejected tests look right, approve` at gate 3 does not undo it.

## Where things are kept

The console writes into a run only through `rubrica` commands and
`dispatch-stage.sh`. Its own job records, logs, findings files and the small
ledger of what it has done (which scenarios had their one re-dispatch, by a re-seed
or a calibration repair, and which findings you accepted) live under `--lab`
(default `$RUBRICA_LAB`, else `$TMPDIR/rubrica-lab`, the
same default `dispatch-stage.sh` uses) in `console/<run name>/`. Dispatch transcripts
go where `dispatch-stage.sh` puts them, in the same lab directory, and each dispatch
gets its own Claude Code config folder under `cc-config-<lab name>/` beside the lab.
The default keeps both out of the repository: the transcripts hold full prompts, and
a config folder may hold credential material. If you pass `--lab` inside a checkout,
keep both out of git yourself; `.gitignore` covers `/lab/` and `/cc-config-*/` at the
repository root only. Restarting the console marks jobs that were running as
*interrupted*; the files on disk say what finished.

Losing the lab directory loses one fact the run's files do not hold: which
scenarios already had their one re-dispatch, by a re-seed or a calibration repair.
The next follow-up would re-dispatch them again. A passed fix is not lost that way:
its record is in the run's `07-fixes/`, so a fixed test still gets no re-seed and
no calibration repair.

## Safety

The console starts model dispatches, so being on your own machine is not enough
protection on its own: any page open in your browser can send requests to
`127.0.0.1`. So:

- It listens on `127.0.0.1` only, unless you pass `--host` (for example
  `--host 0.0.0.0` to listen on every network interface). With `0.0.0.0` the
  console prints `http://127.0.0.1:<port>/`, since `0.0.0.0` is not an address
  it accepts in a request. An IPv6 address works too: `--host ::1`, or
  `--host ::` for every interface, which prints `http://[::1]:<port>/` and also
  answers on IPv4 where your system allows it. With a host name, such as
  `--host mybox.lan`, the console prints that name (`http://mybox.lan:<port>/`)
  rather than the address it resolved to, since the name is what it accepts.
- Every action needs a secret token that only the console's own page knows.
- Requests whose `Host` or `Origin` names some other site are refused, on every
  `--host`, which stops a hostile domain from pointing itself at your machine. The
  names it accepts are `127.0.0.1`, `localhost` and `[::1]`, the address given to
  `--host` when it is one specific address (not `0.0.0.0`), and each name given
  with `--allow-host NAME`, always with the console's port. Anything else gets
  `403 Forbidden`, the main page included, so the token is never sent to it.
- To reach the console from another machine by name, pass that name with
  `--allow-host` (repeat the flag for more than one), for example
  `--host 0.0.0.0 --allow-host mybox.tailnet.ts.net`. Give only the bare name: a
  value with `http://`, a path or a port is refused at start-up.
- Anyone who can reach the port and uses an allowed name can still load the page
  that holds the token, and with it start paid dispatches and read run files. So
  use `--host` and `--allow-host` only on a network you trust, such as Tailscale.
- The file picker stays under `--root` (default: your home directory), and run
  files are served only from inside the run.
- Run files are sent as inert data. Only plain text, JSON, and PNG, JPEG, GIF and
  WebP images keep their own type. Everything else, including HTML, SVG, XHTML,
  XML and unknown types, is sent as plain text (or as raw bytes if it is not valid
  text), so the browser shows it and never runs it as a page. Every run file also
  carries a `Content-Security-Policy: sandbox` header, which tells the browser to
  treat it as a locked-down page even if it were to open one.

## Options and exit codes

`--runs-dir DIR` or `--run RUN` (one is required; `--run` opens that run and uses its
parent as the runs folder). Optional: `--host` (default `127.0.0.1`; the address to listen on), `--allow-host NAME`
(repeatable; another host name the browser may use to reach the console, see
[Safety](#safety)), `--port`
(default `8765`; `0` lets the system pick), `--root` (where the file picker may
browse; default your home directory), `--lab` (the console's own records; default
`$RUBRICA_LAB`, else `$TMPDIR/rubrica-lab`), `--max-parallel` (default `3`),
`--model` (default `$RUBRICA_MODEL`, else `sonnet`), `--effort` (default `medium`),
`--dispatch-script` (default this checkout's `scripts/dispatch-stage.sh`),
`--credentials` (default `~/.config/rubrica/console-credentials.json`).

The skills the console checks (with `check-skills`) and records (the
`skill_sha256` in `manifest.stages`) are the ones the dispatch script actually
runs. The console and the script both follow `RUBRICA_SKILLS_DIR`: when it is
set, that folder is the skill set checked, dispatched and recorded; when it is
not, it is `src/rubrica/skills/` in the checkout that holds `--dispatch-script`.
To try a candidate skill set, set `RUBRICA_SKILLS_DIR` to it before starting the
console. A relative value is read from the root of the checkout the console was
installed from (the folder the script is started in), not from wherever you
started the console, and the script is handed the full path so both read the
same folder. Where a dispatch prints the skill file it used, that file is the
one recorded.

It exits `0` when interrupted and `2` for a runs folder or run that does not exist,
a port that cannot be bound, or a bad argument. It never exits `1`: the work it
starts reports through its own subprocesses' exit codes, shown in the page. A
report that fails on one page — `gate-brief` over an unreadable `01-claims/`, which
is exit 2 on the command line — becomes an error on that page, and the console keeps
answering for every other one.

## How this relates to `rb-orchestrate`

The console follows `rb-orchestrate`'s walk in code: the same order, the same
checks after each stage, one repair, the three-dispatch cap, re-seed once, rejects
through `rb-score`, and, on a run with an artifact scenario, calibrate and its one
repair. It does not use or change the skill. So a run driven from the
console is not evidence about whether `rb-orchestrate` works —
[`limitations.md`](../design/limitations.md) records this.
