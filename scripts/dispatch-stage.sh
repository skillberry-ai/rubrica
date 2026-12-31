#!/usr/bin/env bash
#
# Dispatch one stage into a Claude Code instance that shares nothing with the
# developer's own setup.
#
# docs/guides/invoking-rubrica.md is the runbook this automates; §6 there covers
# why an isolated instance is worth the trouble and what is and is not enforced.
# The short version: this project's falsifiable claim is that the *prompt*
# carries the judgment across artifact handoffs. A dispatch that also carries a
# global CLAUDE.md, whatever plugins and hooks the developer runs, and this
# repository's own CLAUDE.md and design spec is not measuring the skill -- it is
# measuring the skill plus a briefing, and the briefing is the answer key.
#
# Usage:
#   scripts/dispatch-stage.sh <stage> <run-dir> [slice-id]
#
#   scripts/dispatch-stage.sh extract   "$RUN" api-json
#   scripts/dispatch-stage.sh reconcile-contradict "$RUN" sub-cap-get-ticket
#
# Environment:
#   RUBRICA_LAB          scratch dir for settings and transcripts
#                        (default ${TMPDIR:-/tmp}/rubrica-lab)
#   RUBRICA_CC_HOME      parent of the dispatched harness's own CLAUDE_CONFIG_DIR
#                        (default a sibling of RUBRICA_LAB). It must NOT be inside
#                        the lab: the lab is a denied path, and a config dir under
#                        it is the containment hole this default exists to avoid.
#   RUBRICA_MODEL        model for the dispatch (default sonnet)
#   RUBRICA_EFFORT       effort for the dispatch (default medium)
#   RUBRICA_BUDGET       hard dollar ceiling for the dispatch. UNSET BY DEFAULT --
#                        no ceiling is imposed unless you ask for one. The cost is
#                        reported either way, in the closing summary below.
#   RUBRICA_TIMEOUT      wall-clock limit for the dispatch, in whole seconds. UNSET
#                        BY DEFAULT -- no limit. Past it the dispatched `claude` and
#                        every process it started are killed, the summary says
#                        TIMED OUT, and the script exits 124. Anything but a whole
#                        number above 0 is refused (exit 2) before dispatch.
#   RUBRICA_NO_SANDBOX   set to 1 to omit the sandbox block entirely. The script
#                        also omits it on its own when `bwrap` cannot engage --
#                        see the probe below -- and says so on stderr either way.
#   RUBRICA_REQUIRE_SANDBOX  set to 1 to refuse the dispatch (exit 2) rather than
#                        fall back when the probe fails. For a measured run, where
#                        losing the layer silently is worse than not running.
#   RUBRICA_RESEED       set to 1 to carry a re-seed verdict's alternative_answers
#                        and notes into an instantiate re-dispatch, verbatim
#   RUBRICA_FIX          set to 1 to dispatch instantiate for a task's one fix,
#                        once `rubrica fix-start` has started it: the prompt quotes
#                        the rulings the fix answers from 07-fixes/<sid>/fix.json,
#                        nothing is moved aside, the seed cannot be written, and,
#                        as in every dispatch, `rubrica fix-check`, `fix-start`
#                        and `rule` are denied
#   RUBRICA_REJECT       space-separated scenario ids whose rejection is being
#                        carried into a score re-dispatch, verbatim: from the
#                        challenge verdict when it is reject or re-seed, and from
#                        the calibration verdict when challenge accepted and that
#                        verdict is current and failing
#   RUBRICA_FINDINGS_FILE  path to a file holding a gate's stdout, appended to a
#                        repair re-dispatch verbatim. Takes a FILE, never a
#                        string, so the text is a gate's bytes and not the
#                        orchestrator's retyping of them.
#   RUBRICA_PRINT_SETTINGS  set to 1 to write the settings files and the prompt,
#                        print their three paths, and dispatch nothing
#   RUBRICA_PRINT_TRANSCRIPT  set to 1 to write the settings files and the prompt
#                        as above, print the transcript path this dispatch would
#                        write, and dispatch nothing
#   CLAUDE_CODE_MAX_OUTPUT_TOKENS  output-token ceiling for the dispatch. Claude
#                        Code's own variable, not this project's; pinned below to
#                        a default so a run's ceiling is on the record, and
#                        overridable here so a probe needs no file edit.
set -euo pipefail

# `pwd -P`, not `pwd`: SKILLS_ROOT below is resolved by Python's `.resolve()`,
# which removes symlinks, and every path this script builds must use that one
# spelling. With a plain `pwd`, a checkout reached through a symlink (anything
# under /tmp on macOS) made "$SKILLS_ROOT" differ from "$REPO/src/rubrica/skills"
# with no override in force, so the "another skills folder" deny loop below fired
# and denied this stage's own skill folder under the symlinked spelling while the
# allow list granted it under the resolved one.
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
LAB=${RUBRICA_LAB:-${TMPDIR:-/tmp}/rubrica-lab}

for tool in claude jq; do
  command -v "$tool" >/dev/null || { echo "$tool is required and not on PATH" >&2; exit 2; }
done

STAGE=${1:-}
RUN_ARG=${2:-}
SLICE=${3:-}
if [ -z "$STAGE" ] || [ -z "$RUN_ARG" ]; then
  echo "usage: $0 <stage> <run-dir> [slice-id]" >&2
  exit 2
fi
RUN=$(cd "$RUN_ARG" 2>/dev/null && pwd) || { echo "no such run directory: $RUN_ARG" >&2; exit 2; }

# rb-orchestrate has a SKILL.md, so the existence check below would accept it, and
# what came back was a crippled dispatch rather than a refusal: this harness grants
# no subagent ability and denies every sibling skill directory, so an orchestrator
# run through it can neither read nor hand out the skills it exists to dispatch.
# Exit 2, because no retry of this command can make it work.
if [ "$STAGE" = "orchestrate" ]; then
  echo "orchestrate is not a stage and cannot be dispatched by this script; see 'The same run in one step' in docs/getting-started.md" >&2
  exit 2
fi

# The skills root is resolved once, by the package, and every use below reads
# this one value: the prompt, the stage listing, the sibling deny list, --add-dir
# and the write scope. This used to be a hard-coded
# `$REPO/src/rubrica/skills` here while stage-write-scope.py went through
# `skills_dir()`, which honours RUBRICA_SKILLS_DIR -- so under the override a
# dispatch was prompted from the repository's SKILL.md and granted writes by the
# candidate's contract, and the console recorded the candidate's digest against a
# prompt that never named it. Asking the package rather than re-reading the
# variable here keeps one owner of the rule.
#
# Fatal on failure, exit 2: without the package there is no skill to point at,
# and no re-dispatch can change that.
SKILLS_ROOT=$("$REPO/.venv/bin/python" -c \
  'from rubrica.skills import skills_dir; print(skills_dir().resolve())') || {
  echo "error: could not resolve the skills directory -- run 'make setup' first" >&2
  exit 2
}
SKILL_DIR="$SKILLS_ROOT/rb-$STAGE"
SKILL="$SKILL_DIR/SKILL.md"
if [ ! -f "$SKILL" ]; then
  echo "no skill for stage '$STAGE' under $SKILLS_ROOT. Stages with a skill:" >&2
  for d in "$SKILLS_ROOT"/rb-*; do
    [ -f "$d/SKILL.md" ] || continue
    name=$(basename "$d")
    [ "$name" = "rb-orchestrate" ] && continue   # it dispatches stages; it is not one
    echo "  ${name#rb-}" >&2
  done
  exit 2
fi

# The slice id is an address, not context: a fan-out member cannot find its own
# work without it. Give it its own id and nothing about any sibling.
SLICE_LINE=""
if [ -n "$SLICE" ]; then
  case "$STAGE" in
    extract)               SLICE_LINE="Your artifact_id:  $SLICE" ;;
    reconcile-contradict)  SLICE_LINE="Your subject_id:   $SLICE" ;;
    propose)               SLICE_LINE="Your batch_id:     $SLICE" ;;
    instantiate|challenge) SLICE_LINE="Your scenario_id:  $SLICE" ;;
    triage-rule)           SLICE_LINE="Your slice_id:     $SLICE" ;;
    *) echo "$STAGE is a single dispatch over everything; it takes no slice id" >&2; exit 2 ;;
  esac
fi

# The wall-clock limit is checked here, before the lab is touched or anything is
# dispatched, because a limit that cannot be read is a misconfigured call rather
# than a stage defect: no re-dispatch with the same value can work, so it is a `2`.
# Whole seconds only. `0` is refused rather than read as "no limit", because a
# caller who typed it most likely meant a limit and would otherwise get none; the
# way to ask for no limit is to leave the variable unset or empty, as with
# RUBRICA_BUDGET.
TIMEOUT=""
if [ -n "${RUBRICA_TIMEOUT:-}" ]; then
  # At most nine significant digits (about 31 years): a longer value overflows
  # bash arithmetic and would be quietly read as some other number.
  if ! [[ "$RUBRICA_TIMEOUT" =~ ^0*[0-9]{1,9}$ ]] || [ "$((10#$RUBRICA_TIMEOUT))" -le 0 ]; then
    echo "RUBRICA_TIMEOUT must be a whole number of seconds above 0, got: $RUBRICA_TIMEOUT" >&2
    echo "  unset it for no limit" >&2
    exit 2
  fi
  TIMEOUT=$((10#$RUBRICA_TIMEOUT))
fi

mkdir -p "$LAB/transcripts"
# Absolute from here on, because the lab is now a *denied* path in both settings
# scopes and a deny rule is built by prepending "/" to a path that already starts
# with one. A relative RUBRICA_LAB would emit `Read(//lab)` and deny nothing.
LAB=$(cd "$LAB" && pwd)

# One name for this attempt, carried by both records it leaves behind: the
# transcript, and the harness's own config dir below. Chosen here rather than
# beside the dispatch so the two cannot be numbered independently and disagree.
#
# Never overwrite a prior attempt. MEASURED cost of the previous behaviour:
# propose round 2's transcript overwrote round 1's on run-20260825-094033,
# destroying the only per-attempt record of the failure that motivated the
# bounded-batch change -- and for propose the round is exactly what a reader needs
# to tell two attempts apart. The script does not know the round and does not need
# to: "do not destroy the prior attempt" is the whole requirement. The first
# attempt keeps the unsuffixed name, because that is the path the closing summary
# prints and audit-reads.sh is pointed at.
DISPATCH_NAME="$STAGE${SLICE:+-$SLICE}"
if [ -e "$LAB/transcripts/$DISPATCH_NAME.jsonl" ]; then
  n=2
  while [ -e "$LAB/transcripts/$DISPATCH_NAME-$n.jsonl" ]; do
    n=$((n + 1))
  done
  DISPATCH_NAME="$DISPATCH_NAME-$n"
fi
TRANSCRIPT="$LAB/transcripts/$DISPATCH_NAME.jsonl"

# ---------------------------------------------------------------------------
# The harness's own scratch state is an answer key, and it used to live in the lab.
#
# MEASURED on run-20260911-120324 (parsec, 149 inputs): an `rb-reconcile-entities`
# dispatch read `cc-config/projects/.../tool-results/bp3kds71p.txt` -- Claude
# Code's own tool-result spool -- and the read SUCCEEDED. What came back was a
# sibling pass's judgment: an `rb-reconcile-contradict` resolution with its
# rationale. Not adversarial and not prompted; the dispatch was hunting for its own
# earlier `jq` output after a compaction and followed the spool path.
#
# CLAUDE_CONFIG_DIR was "$LAB/cc-config" -- one directory shared by every dispatch
# of the lab -- so 220 sessions' spools and transcripts accumulated inside the one
# directory each dispatch's own harness must be able to read: 121 MB, including 67
# `rb-triage-audit` and 217 `rb-extract` sessions. That defeats the boundary
# property structurally rather than incidentally, and gate 0 worst of all: its
# argument is that the party which makes a judgment must not also ratify it, and a
# later stage reading the audit's session is a route straight around it.
#
# So the directory is per attempt and outside the lab. Per attempt rather than per
# stage for a reason the exit-code contract owns: a repair re-dispatch is handed
# its gate's findings verbatim and nothing else, and one that could read attempt
# one's whole session would have the reasoning behind them too.
#
# The default is a *sibling* of the lab, and deliberately not "$LAB-cc-config":
# `sandbox.filesystem.denyRead` matching is prefix-shaped, this project has
# measured that layer twice with opposite results, and a config dir spelled as the
# denied lab path plus a suffix would be a bet on how that matching resolves.
#
# NOT established, and the reason the deny lists below enumerate siblings rather
# than denying this parent wholesale: whether a deny covering a dispatch's own
# config dir would break the dispatch or be overridden by the harness's own grant.
# Claude Code writes there while `sandbox.filesystem.allowWrite` lists only the
# run, so it evidently grants itself that access. Neither outcome is measured, so
# nothing here depends on which it is.
# ---------------------------------------------------------------------------
CC_HOME=${RUBRICA_CC_HOME:-$(dirname "$LAB")/cc-config-$(basename "$LAB")}
mkdir -p "$CC_HOME"
CC_HOME=$(cd "$CC_HOME" && pwd)

# Three refusals, all `2`, because each describes a misconfigured run rather than a
# stage defect -- no prompt re-dispatch fixes a lab pointed at the wrong place.
#
# The first two put back exactly what this block removes. The third is the one that
# cost a wrong commit to learn: a denied path inside the run is invisible to the
# stage's own `check-refs` too, so it does not fail the dispatch, it makes the gate
# report findings about artifacts it cannot see.
case "$CC_HOME/" in "$LAB"/*)
  echo "RUBRICA_CC_HOME is inside the lab: $CC_HOME" >&2
  echo "  the lab is denied to the dispatch, so its own config dir cannot live there" >&2
  exit 2 ;;
esac
case "$LAB/" in "$CC_HOME"/*)
  echo "RUBRICA_LAB is inside RUBRICA_CC_HOME: $LAB" >&2
  echo "  denying the lab would then cover the dispatch's own config dir" >&2
  exit 2 ;;
esac
for scratch in "$LAB" "$CC_HOME"; do
  case "$scratch/" in "$RUN"/*)
    echo "scratch directory is inside the run: $scratch" >&2
    echo "  it is denied to the dispatch, and a denied path inside the run makes" >&2
    echo "  the stage's own check-refs report findings about what it cannot read" >&2
    exit 2 ;;
  esac
done

export CLAUDE_CONFIG_DIR="$CC_HOME/$DISPATCH_NAME"
mkdir -p "$CLAUDE_CONFIG_DIR"

# The lab, every *other* attempt's config dir, and the developer's own ~/.claude.
#
# Enumerated one at a time, not denied by their parent, for the reason the sibling
# `rb-*` skills are: `permissions.deny` beats `permissions.allow` unconditionally,
# so a deny of $CC_HOME could not have this dispatch's own directory re-allowed
# inside it. Note the residual, which enumeration cannot cover: a sibling created
# *after* this list is built -- a parallel fan-out member started later -- is not
# in it. Narrower than a shared directory by 219 sessions on the run above, and not
# zero.
#
# ~/.claude is not part of that leak and is the same class of exposure: it holds
# the global CLAUDE.md this script's header calls the answer key, and the auth
# token read out of it above. No skill's `reads` names anything in there.
HARNESS_DENY=("$LAB" "$HOME/.claude")
for d in "$CC_HOME"/*; do
  [ -e "$d" ] || continue                        # no nullglob; an empty CC_HOME leaves the pattern
  [ "$d" = "$CLAUDE_CONFIG_DIR" ] || HARNESS_DENY+=("$d")
done

# Auth. An isolated CLAUDE_CONFIG_DIR means the developer's OAuth session is not
# in scope, so the dispatch needs credentials from the environment. If they are
# already exported, they are used as-is; otherwise they are read out of the real
# user settings at launch rather than copied into a second file, so a token does
# not end up sitting in the scratch dir.
USER_SETTINGS="$HOME/.claude/settings.json"
if [ -z "${ANTHROPIC_AUTH_TOKEN:-}" ] && [ -z "${ANTHROPIC_API_KEY:-}" ] && [ -f "$USER_SETTINGS" ]; then
  for var in ANTHROPIC_BASE_URL ANTHROPIC_AUTH_TOKEN ANTHROPIC_API_KEY; do
    val=$(jq -r --arg v "$var" '.env[$v] // empty' "$USER_SETTINGS")
    [ -n "$val" ] && export "$var=$val"
  done
fi
if [ -z "${ANTHROPIC_AUTH_TOKEN:-}" ] && [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  echo "warning: no ANTHROPIC_AUTH_TOKEN or ANTHROPIC_API_KEY in the environment" >&2
  echo "         or in $USER_SETTINGS -- the dispatch will probably fail to authenticate." >&2
fi

# Every skill's Invariants section tells the stage to run bare `rubrica ...`, and
# README.md says commands assume the venv is on PATH. Put it there. Measured
# without this: the stage reaches for `uv run rubrica`, which wants a writable uv
# cache it does not have, and spends its whole budget thrashing on that instead
# of on the artifact.
[ -x "$REPO/.venv/bin/rubrica" ] || {
  echo "warning: $REPO/.venv/bin/rubrica not found -- run 'make setup' first," >&2
  echo "         or the stage cannot run its own gate." >&2
}
export PATH="$REPO/.venv/bin:$PATH"

# The output-token ceiling, declared here rather than inherited from whatever the
# spawned tool happens to default to. MEASURED on Claude Code 2.1.247 by pointing
# ANTHROPIC_BASE_URL at a local recorder that logs the request body and answers
# 400, so nothing was generated and the sweep cost nothing:
#
#   var unset, --model sonnet (logged as claude-sonnet-5)   max_tokens 64000
#   var unset, --model aws/claude-sonnet-4-6                max_tokens 32000
#   var unset, --model aws/claude-opus-5                    max_tokens 64000
#   var 8000 / 32000 / 64000 / 100000                       sent verbatim
#   var 999999                                              clamped to 128000
#   var unset, 643240-byte request body                     max_tokens 64000
#
# The last row is the case propose actually is, and it closes the obvious way this
# pin could be a fiction: the client does NOT shrink max_tokens to fit what is
# left of the window. A ~150k-token context went on the wire under the same
# ceiling as a two-line prompt.
#
# Two things follow. The 32000 that killed propose round 2 on
# run-20260825-094033 was this default for the model that dispatch resolved to --
# not a model limit and not anything this project set; and the default is not one
# number, it moves with the model id, so which ceiling a run got was decided
# outside the repository. That is the reason for pinning, rather than headroom:
# the batch partition is what bounds the write.
#
# 64000 is the value this version already chooses for the alias RUBRICA_MODEL
# defaults to, so pinning it changes no observed behaviour there, while stopping a
# resolution like the sonnet-4-6 one above from halving the ceiling silently. This
# line was confirmed to be what reaches the wire, not just the environment: with
# the default temporarily set to a distinctive value and the variable unset in the
# caller, that value is what the recorder logged.
#
# A live request through the configured gateway carrying max_tokens=64000 was
# accepted -- HTTP 200, 4 output tokens -- but for `aws/claude-sonnet-4-6`, one of
# the ids that gateway grants, because `claude-sonnet-5` itself came back 403
# team-not-allowed on the same account.
#
# NOT established, and both need a generation that actually approaches the value:
# whether a response near 64000 completes, and what the endpoint enforces beyond
# accepting the field. The 128000 above is the client's clamp, not the API's.
export CLAUDE_CODE_MAX_OUTPUT_TOKENS="${CLAUDE_CODE_MAX_OUTPUT_TOKENS:-64000}"

# ---------------------------------------------------------------------------
# Two enforcement layers, deliberately in two different settings scopes -- and on
# any pod that cannot mount `proc` under `bwrap`, ONE, because the probe below
# drops the sandbox block and RUBRICA_NO_SANDBOX=1 is the normal setting there.
# So `permissions` has to be correct *alone*: read every deny list here as the
# whole of the enforcement, not as half of it. The containment hole fixed above
# was invisible for exactly that reason -- the design described two layers while
# the run that leaked had one.
#
# MEASURED, both directions, on Claude Code 2.1.227: a `sandbox` block in the
# file passed to --settings silently stops that same file's permissions.deny
# Read rules from being enforced -- no warning, the reads just succeed. The same
# deny list with the sandbox key deleted blocks; with it added back, it does not.
# So sandbox goes in the isolated user scope and permissions go in --settings.
#
# What each layer covers:
#   permissions.deny Read(...)   the file tools, and the file commands Claude Code
#                                parses out of a Bash line. This read "the
#                                Read/Grep/Glob tools" until 2026-09-01, when a
#                                probe found no Glob and no Grep in the toolset a
#                                dispatch is given at all -- see the matrix below
#                                and scripts/audit-reads.sh
#   sandbox.filesystem.denyRead  OS-level, via bubblewrap, so a Python script
#                                that opens the file itself is stopped too
#
# The sandbox layer has been measured twice, with opposite results, and both
# observations are kept because neither explains the other:
#
#   2.1.227, directory entry ($REPO/docs): did NOT engage, even with bubblewrap
#     0.9.0 and socat installed and `bwrap --unshare-all` working standalone -- a
#     `python -c "open(...)"` read a denyRead path successfully.
#   2.1.231, file entry ($RUN/decisions.md): DID engage -- the same
#     `python3 -c "open(...)"` got PermissionError [Errno 13], while a control
#     read of $RUN/01-world-model.json in the same dispatch returned its
#     contents, so it was that path being denied and not Bash file access
#     failing wholesale.
#
# Version, or file-versus-directory: unknown which accounts for it. Do not rely
# on this layer on a machine where you have not checked it yourself.
# failIfUnavailable is set so a silent fall-through becomes loud rather than
# being mistaken for enforcement. Set RUBRICA_NO_SANDBOX=1 to drop the block if
# it gets in the way, and read the read audit rather than trusting either layer.
# ---------------------------------------------------------------------------

# Three paths inside the run are the run's own answer key. Granting the whole run
# directory is right for artifacts and wrong for these, because no skill's
# Contract lists any of them under `reads`:
#
#   decisions.md    the orchestrator's log -- gate rulings, and in a measured
#                   run the pre-registered predictions for the very stage being
#                   dispatched. Observed on 2026-08-13: a propose dispatch ran
#                   `ls -la` in the run directory with P7-P9 sitting in that
#                   file, one Read away from the answer to its own exercise. It
#                   was killed before it got there, which is luck, not a control.
#   measurement/    recall.json/.md and review/sample.json/packet.md -- the
#                   human review surface, which is scored *against* the stages.
#   superseded/     a re-dispatched member's own earlier output, moved there by
#                   the block just before the dispatch line below. Reading it
#                   would anchor the new judgment on the old one, which is the
#                   whole reason it is moved rather than left in place.
#
# Derived, not guessed: the union of every skill's `reads` is artifact_task,
# batches, calibration, capabilities_part, claims_dir, contradictions_dir,
# coverage_latest, dispositions_dir, entities_part, expected, goals_part,
# input_file, manifest, objective, outcomes_part, pack_target, rationale,
# reference_a, reference_b, replay_report, report, rulings, scenarios, seed,
# slice_shard, slices, subjects, trials_report, verdict and world_model. It
# holds rb-instantiate's own instance files, which it reads in a fix. None of
# these three is in it -- and, per the block below, neither is read by
# check-refs, which is the constraint that actually bounds this list.
# Re-derive rather than trust this line:
#   uv run python -c "from rubrica.skills import discover; print(sorted(
#     {n for s in discover() for n in s.contract.get('reads', [])}))"
RUN_DENY=("$RUN/decisions.md" "$RUN/measurement" "$RUN/superseded")

# ---------------------------------------------------------------------------
# What may NOT go in that list, MEASURED on 2026-08-13 and costing a wrong commit:
# any path `rubrica check-refs` reads.
#
# Most skills' contracts oblige them to invoke check-refs -- every reconcile pass,
# instantiate, score and emit. That subprocess runs inside the same sandbox as the member, so a
# denied artifact is invisible to the *checker* too -- and bubblewrap masks a
# denied path to a character device, which is not absent and not readable.
#
# The first version of this block also denied $RUN/05-verdicts to instantiate,
# because rb-instantiate's SKILL.md says outright that 05-verdicts/ is not in its
# `reads` and a notice arriving any other way makes the re-dispatch a no-op. The
# intent was right and the mechanism was wrong: the scn-005 re-seed's own
# check-refs then reported ten fabricated "instance scn-XXX has no verdict"
# findings, while the identical command outside the sandbox exited 0. That is
# exactly the failure this repository already records for an unreadable
# 01-claims/ -- a `1` naming the wrong artifact.
#
# $RUN/07-report.json came out for the same reason without waiting to be bitten:
# check-refs reads it (refs.py:115 and :1279). It survived only because no run had
# reached smoke yet.
#
# So the rule is not "deny what the stage may not read" -- that is unenforceable
# here, because the stage's own gate must read the whole run. It is "deny only
# what check-refs never looks at", which is why decisions.md, measurement/ and
# superseded/ stay: refs.py references none of them. tests/unit/test_dispatch_harness.py
# derives this from refs._readable_targets rather than trusting this comment.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# The probe, and why the fallback is not a weakening of the isolation argument.
#
# MEASURED 2026-09-01, three dispatches replicating this script's own flags at
# Claude Code 2.1.252 (~$0.49, transcripts under /tmp were throwaway; the matrix is
# in docs/design/limitations.md and under the enumeration deadlock in
# docs/design/findings.md):
#
#   sandbox live        `ls`, `find`, `rubrica --help` all run. A `python3 -c
#                       open()` of a denyRead path got Errno 13, so that layer does
#                       engage here -- a third data point for the two contradictory
#                       ones recorded above.
#   bwrap cannot engage EVERY Bash command dies at the bwrap layer, including the
#                       `rubrica validate` and `check-refs` the stage's own
#                       Invariants section orders it to run.
#   no sandbox block    `ls` and `find` run anyway -- Claude Code auto-approves
#                       read-only commands -- while `python3 -c` is refused for
#                       needing approval. So dropping the block does NOT hand a
#                       stage the answer key, and does not cost it enumeration.
#
# The middle state is the one that cost the enumeration deadlock's dispatch 38
# turns and $3.72 for no artifact, and it is invisible from the outside:
# `failIfUnavailable` makes the sandbox loud about not engaging, but the dispatch
# proceeds and exits 0 regardless. So the choice is made here, before a stage is
# handed a shell where nothing runs.
#
# `--proc` is the discriminating part of the probe. Without it the same command
# exits 0 on the pod that motivated this, which is precisely how the fault stayed
# hidden through seven triage transcripts.
#
# Note what the fallback does NOT do: it never widens the Bash allowlist. The
# parked ruling against that stands, and the measurement above strengthens it --
# the allowlist was never what constrained a dispatch.
# ---------------------------------------------------------------------------
PROBE_LOG="$LAB/sandbox-probe-$STAGE${SLICE:+-$SLICE}.txt"
SANDBOX_OFF_REASON=""
if [ "${RUBRICA_NO_SANDBOX:-0}" = "1" ]; then
  SANDBOX_OFF_REASON="RUBRICA_NO_SANDBOX=1 was set"
  : > "$PROBE_LOG"
elif ! bwrap --unshare-all --dev-bind / / --proc /proc true > "$PROBE_LOG" 2>&1; then
  # The message is the diagnosis, so it is carried rather than summarised. Read
  # from the log instead of a variable so the file is the one source of it.
  SANDBOX_OFF_REASON="bwrap cannot engage: $(head -1 "$PROBE_LOG")"
fi

if [ -n "$SANDBOX_OFF_REASON" ]; then
  # Loud, and on stderr, because a recording made without the sandbox is a
  # different measurement from one made with it. RUBRICA_REQUIRE_SANDBOX turns the
  # same condition into a refusal for runs where that difference is unacceptable.
  if [ "${RUBRICA_REQUIRE_SANDBOX:-0}" = "1" ]; then
    echo "refusing to dispatch $STAGE without the sandbox: $SANDBOX_OFF_REASON" >&2
    echo "probe output: $PROBE_LOG" >&2
    echo "unset RUBRICA_REQUIRE_SANDBOX to dispatch anyway" >&2
    exit 2
  fi
  echo "SANDBOX OFF for $STAGE: $SANDBOX_OFF_REASON" >&2
  echo "  the stage keeps Read, Write and read-only Bash; the answer-key denies in" >&2
  echo "  permissions.deny still apply, and the OS-level layer does not." >&2
  echo "  probe output: $PROBE_LOG" >&2
  echo '{}' > "$CLAUDE_CONFIG_DIR/settings.json"
else
  # The resolved skills root is denied beside the repository's: under
  # RUBRICA_SKILLS_DIR it may sit outside the repo, and its siblings are this
  # dispatch's answer key exactly as the repository's are. allowRead names this
  # stage's own directory, and the more specific path wins in this scope. So
  # the stage's own exercise.md, inside that directory, is denied by name (see
  # the answer key below).
  jq -n --arg repo "$REPO" --arg run "$RUN" --arg skilldir "$SKILL_DIR" \
    --arg skillsroot "$SKILLS_ROOT" \
    --argjson rundeny "$(printf '%s\n' "${RUN_DENY[@]}" | jq -R . | jq -s .)" \
    --argjson harnessdeny "$(printf '%s\n' "${HARNESS_DENY[@]}" | jq -R . | jq -s .)" \
    '{sandbox: {
        enabled: true,
        autoAllowBashIfSandboxed: true,
        failIfUnavailable: true,
        filesystem: {
          allowRead: [$repo, $run, $skilldir],
          denyRead: ([$repo + "/docs", $repo + "/tests", $repo + "/src/rubrica/skills"]
                     + (if $skillsroot == $repo + "/src/rubrica/skills" then []
                        else [$skillsroot] end)
                     + [$skilldir + "/exercise.md"]
                     + $rundeny + $harnessdeny),
          allowWrite: [$run]
        },
        network: { allowedDomains: [] }
      }}' > "$CLAUDE_CONFIG_DIR/settings.json"
fi

# The answer key: the design spec under docs/, the golden fixture under tests/
# that a skill is supposed to imitate, this repository's own CLAUDE.md and
# README.md, and every sibling skill.
#
# And the stage's own exercise.md: the record of a measured dispatch of this
# stage, with what it had to do to pass. The settings below deny that one file,
# Read(/$SKILL_DIR/exercise.md), and still grant Read(/$SKILL_DIR/**), so the
# stage reads its SKILL.md and nothing else of its folder is lost. No rubrica
# command reads an exercise.md, so the deny takes nothing from the stage's
# check-refs.
#
# permissions.deny beats permissions.allow unconditionally, so the skills root
# cannot be denied wholesale and this stage's own directory re-allowed inside it
# -- the siblings get enumerated one at a time. sandbox.filesystem uses the
# opposite rule (more specific path wins), which is why the two lists above and
# below are built differently from the same intent.
DENY=("$REPO/docs" "$REPO/tests" "$REPO/CLAUDE.md" "$REPO/README.md" "${RUN_DENY[@]}"
      "${HARNESS_DENY[@]}")

# WebSearch is denied for a reason unrelated to the answer key, and it is not a
# read path: MEASURED 2026-08-20, a tool named exactly `WebSearch` in the request
# makes LiteLLM 1.85.5's websearch_interception rewrite stream=True to
# stream=False, so the whole response is generated before any byte is sent and
# envoy's ~300s idle timeout kills the turn with zero bytes at 301.0s. Reconcile
# never completed until this was removed. No stage uses WebSearch. Denying it
# here strips it from the request's tools array (25 -> 24, verified on the wire),
# which is what defeats the name match -- a permission-only block would still
# advertise the tool and still be intercepted.
WS_DENY=("WebSearch")
# Siblings come from the resolved root, so a candidate tree's siblings are the
# ones denied. The repository's own skills are denied as well when the root is
# somewhere else: each is a sibling of this stage's skill too, and the
# repository's copy of *this* stage's skill is the very file a candidate is being
# measured against.
for d in "$SKILLS_ROOT"/rb-*; do
  [ "$d" = "$SKILL_DIR" ] || DENY+=("$d")
done
# Both sides resolved, so "is another skills folder in use?" is asked of the
# folders rather than of how their paths happen to be spelled. The stage's own
# folder is skipped here too, in case the two roots still name one tree.
REPO_SKILLS=$(cd "$REPO/src/rubrica/skills" 2>/dev/null && pwd -P) ||
  REPO_SKILLS="$REPO/src/rubrica/skills"
if [ "$SKILLS_ROOT" != "$REPO_SKILLS" ]; then
  for d in "$REPO_SKILLS"/rb-*; do
    [ "$d" = "$SKILL_DIR" ] || DENY+=("$d")
  done
fi

# ---------------------------------------------------------------------------
# A task's one fix at gate 4: RUBRICA_FIX=1. Read here, before the write scope,
# because the scope and the settings below both depend on it. Its refusals have
# the re-seed block's shape (below), one stderr line each and exit 2.
#
# A first task_defect on a task's assertion cause asks for one fix of the task
# (rulings.task_defects). `rubrica fix-start` starts it: it writes
# 07-fixes/<sid>/fix.json, the record, and a byte copy of the instance under
# 07-fixes/<sid>/before/. This dispatch is then rb-instantiate for that one task,
# and `rubrica fix-check` holds what it wrote to the copy afterwards. So the
# switch is for instantiate only, with the scenario id, and needs an open fix: a
# record with no check yet.
#
# Three things differ from any other instantiate dispatch, and a fourth holds
# for every dispatch:
#
#   - The prompt carries the fix notice (FIX_BLOCK): fix.json's `answered`,
#     quoted with jq. That is each task_defect ruling the fix answers, with its
#     cause's 07-trials.json entry when the fix started, which holds each trial's
#     detail line. An answer whose `cause` is null names a cause that report did
#     not list then. It is quoted all the same, and the notice says there is no
#     evidence to quote for it.
#   - The write scope leaves out seed.json and expected.json
#     (stage-write-scope.py --fix), and the settings deny Write and Edit on the
#     seed by name. A fix keeps the seed byte for byte.
#   - Nothing is moved aside (the block before the dispatch line). The member
#     changes the instance where it is, and the copy that fix-check holds it to
#     is already under before/.
#   - As in every dispatch, the settings deny `rubrica fix-check`, `rubrica
#     fix-start` and `rubrica rule`, by both spellings the allow list grants
#     (COMMAND_DENY below). A fix member could otherwise check its own fix
#     part-way: a failing check puts before/ back and spends the fix, and a
#     passing one closes it before the member is done. Starting a fix and
#     ruling a cause are the driver's and the person's.
#
# Not with RUBRICA_RESEED or RUBRICA_FINDINGS_FILE: a fix answers its rulings,
# and a second notice beside them would ask for a second change. RUBRICA_REJECT
# is for score only, so its own refusal covers it.
#
# The record is read by rubrica's own code (fixes.load and fixes.state), so this
# script and fix-check agree on what an open fix is. A record that is missing,
# does not parse or fails its schema is refused in the words fix-start and rule
# use (rulings.not_a_fix_record). A record checked already, passed or failed,
# has a refusal of its own: fix-start would refuse it too, so "run fix-start"
# is the next step only when there is no record. jq then reads only a record
# that code has accepted, and a jq that still cannot read it is refused too, so
# a notice is never sent without its quote.
# The paths come from RunPaths, and an id that is not a safe path segment has no
# fix folder, as fix-check reads it.
# ---------------------------------------------------------------------------
FIX=""
FIX_RECORD=""
FIX_SEED=""
FIX_BLOCK=""
FIX_UNLISTED=""
if [ "${RUBRICA_FIX:-0}" = "1" ]; then
  if [ "$STAGE" != "instantiate" ]; then
    echo "RUBRICA_FIX applies only to instantiate; $STAGE takes no fix notice" >&2
    exit 2
  fi
  if [ -z "$SLICE" ]; then
    echo "RUBRICA_FIX needs the scenario_id of the task whose fix is dispatched" >&2
    exit 2
  fi
  if [ "${RUBRICA_RESEED:-0}" = "1" ] || [ -n "${RUBRICA_FINDINGS_FILE:-}" ]; then
    echo "RUBRICA_FIX cannot be set with RUBRICA_RESEED or RUBRICA_FINDINGS_FILE;" \
      "a fix dispatch carries its own notice and no other" >&2
    exit 2
  fi
  # Two lines: the record's path, then the seed's. Any failure is one stderr line
  # from Python, not a traceback, and exit 2.
  FIX_OUT=$("$REPO/.venv/bin/python" -c '
import sys
try:
    from rubrica import fixes, rulings
    from rubrica.paths import RunPaths, is_safe_segment
    run, sid = RunPaths(sys.argv[1]), sys.argv[2]
    try:
        record = fixes.load(run, sid) if is_safe_segment(sid) else None
    except fixes.FixUnreadable as exc:
        print(rulings.not_a_fix_record(run, sid, exc.why), file=sys.stderr)
        sys.exit(2)
except Exception as exc:
    print(f"cannot read the fix of {sys.argv[2]}: {exc}", file=sys.stderr)
    sys.exit(2)
if record is None:
    print(f"{sid} has no open fix; run rubrica fix-start first", file=sys.stderr)
    sys.exit(2)
state = fixes.state(record)
if state != fixes.OPEN:
    print(f"{sid}\x27s one fix was checked already ({state}); there is no open fix to dispatch", file=sys.stderr)
    sys.exit(2)
print(run.fix(sid))
print(run.seed(sid))
' "$RUN" "$SLICE") || exit 2
  mapfile -t FIX_LINES <<<"$FIX_OUT"
  FIX_RECORD=${FIX_LINES[0]:-}
  FIX_SEED=${FIX_LINES[1]:-}
  # The second call lists the cause id of each answer whose `cause` is null. The
  # schema holds a cause id to one line, so each is one line here.
  { FIX_BLOCK=$(jq '.answered' "$FIX_RECORD" 2>/dev/null) &&
    FIX_UNLISTED=$(jq -r '.answered[] | select(.cause == null) | .cause_id' \
      "$FIX_RECORD" 2>/dev/null); } || {
    echo "jq cannot read $FIX_RECORD; there is no fix notice to quote" >&2
    exit 2
  }
  FIX=1
fi

# `Write` is scoped to the run, and was a bare "Write" until 2026-08-14. MEASURED
# on the parsec run: the `rb-emit` dispatch wrote /home/.../rubrica/check_prune.py
# into the *repository root*, ran it, and deleted it. Harmless in content -- a
# read-only analysis script it used to check its own pruning -- but the capability
# is not: the same grant would let a dispatch edit src/rubrica/*.py or a sibling
# SKILL.md, which is the one thing that would corrupt what this project measures,
# and `record-stage`'s digest would only reveal a skill change after the run.
# `Edit` was already scoped; `Write` was the hole. Note also that the sandbox
# scope's allowWrite: [$run] did NOT stop it, which is a third data point for the
# "do not rely on this layer" comment above.
#
# The write scope comes from the stage's own contract rather than from the run
# directory, and that is the enforcement of a ruling rather than a tightening for
# its own sake. `Write(/$RUN/**)` let a stage write anything inside the run, and one
# did: the `rb-triage-objective` dispatch recorded under the digest over-read put a
# `compute_weights.py` helper in the run root -- not an artifact, covered by no
# schema, cleaned up by nothing, and `check-refs` exits 0 with it present. The one
# mechanism that looks for unmanaged files keeps `p.name` where `".tmp." in p.name`,
# so a scratch script is a shape it does not cover. The ruling is that a stage's
# `writes` is the whole truth about what appears in $RUN, and the sandbox scope is
# what holds it to that.
#
# Resolved in Python because the mapping from a contract name to a path is
# RunPaths' to own; a second copy of it in bash would be a second thing to keep
# right. `check-skills` already holds every `writes` entry to a RunPaths attribute,
# so this cannot be asked to resolve a name that gate would have rejected.
#
# A failure here is fatal on purpose. Falling back to the old blanket grant would
# reinstate the hole at exactly the moment something was wrong, which is the shape
# of a mitigation that is worse than none.
#
# RUBRICA_SKILLS_DIR is pinned to the root resolved above rather than inherited,
# so the contract read here is the SKILL.md the prompt names -- the same file,
# not a second resolution that happens to agree.
#
# In a fix, `--fix` leaves seed.json and expected.json out of the scope (the fix
# block above says why).
#
# The output and exit status are captured first, and only then split into lines.
# `mapfile < <(...)` returns 0 whatever the command did, so an `||` on it never
# fired: a failing lookup fell through to the empty-scope message below, which
# blames the skill's `writes` instead of the real cause. The script's own stderr
# is captured too so its one `error:` line can be quoted as the reason.
scope_err=$(mktemp)
scope_out=$(RUBRICA_SKILLS_DIR="$SKILLS_ROOT" \
  "$REPO/.venv/bin/python" "$REPO/scripts/stage-write-scope.py" \
  "$RUN" "$STAGE" ${SLICE:+"$SLICE"} ${FIX:+--fix} 2>"$scope_err") || {
  echo "error: could not resolve the write scope for stage '$STAGE':" \
    "$(tr '\n' ' ' <"$scope_err" | sed 's/ *$//')" >&2
  rm -f "$scope_err"
  exit 2
}
rm -f "$scope_err"
WRITE_PATHS=()
# `<<<` on an empty string yields one empty line, which would pass the count
# check below; reading only a non-empty result keeps that check honest.
[ -z "$scope_out" ] || mapfile -t WRITE_PATHS <<<"$scope_out"
[ "${#WRITE_PATHS[@]}" -gt 0 ] || {
  echo "error: stage '$STAGE' resolved to an empty write scope" >&2
  exit 2
}

# Every dispatch is denied three rubrica commands, by both spellings `allow`
# grants below: `rule` is a person's, and `fix-start` and `fix-check` are the
# driver's (the console's or rb-orchestrate's, in its own session). No skill a
# member runs invokes them, and a member that ran one could rule a cause, start
# a fix or check one part-way (the fix block above says what that costs).
# Claude Code matches a Bash rule against the command's text, so a spelling it
# does not match, such as `rubrica -- fix-check`, is not denied.
COMMAND_DENY=$(jq -n --arg repo "$REPO" \
  '[("fix-check", "fix-start", "rule") as $command
    | "Bash(rubrica " + $command + " *)",
      "Bash(" + $repo + "/.venv/bin/rubrica " + $command + " *)"]')

# In a fix the seed is denied by name too, not only left out of the write scope:
# permissions.deny holds whatever the allow list grants.
FIX_DENY='[]'
if [ -n "$FIX" ]; then
  FIX_DENY=$(jq -n --arg seed "$FIX_SEED" \
    '["Write(/" + $seed + ")", "Edit(/" + $seed + ")"]')
fi

# A "//abs" rule is "/" prepended to a path that already starts with "/".
SETTINGS_FILE="$LAB/settings-$STAGE${SLICE:+-$SLICE}.json"
jq -n --arg repo "$REPO" --arg run "$RUN" --arg skilldir "$SKILL_DIR" \
  --argjson deny "$( { printf '%s\n' "${DENY[@]}" \
      | jq -R '"Read(/" + . + ")", "Read(/" + . + "/**)"'; \
      printf '%s\n' "${WS_DENY[@]}" | jq -R .; } | jq -s .)" \
  --argjson writes "$(printf '%s\n' "${WRITE_PATHS[@]}" \
      | jq -R '"Write(/" + . + ")", "Edit(/" + . + ")"' | jq -s .)" \
  --argjson fixdeny "$FIX_DENY" --argjson commanddeny "$COMMAND_DENY" \
  '{permissions: {
      deny: ($deny + ["Read(/" + $skilldir + "/exercise.md)"] + $fixdeny + $commanddeny),
      allow: (["Read(/" + $skilldir + "/**)", "Read(/" + $run + "/**)",
               "Bash(rubrica *)", "Bash(" + $repo + "/.venv/bin/rubrica *)"] + $writes)
    }}' > "$SETTINGS_FILE"

# ---------------------------------------------------------------------------
# The re-seed append -- one of exactly two things an orchestrator may add to a
# re-dispatch, and the reason this mechanism exists at all rather than a human
# retyping the objection.
#
# rb-orchestrate's named exception for a re-seed re-dispatch and rb-instantiate's
# section 1 agree on the payload, and it is two fields, not four: the verdict's
# `alternative_answers` and its `notes`. Nothing else -- not
# `uniquely_determined`, not the verdict string.
#
# Built with jq straight from the verdict file, so a paraphrase is not something
# this script declines to write, it is something it cannot express. That is the
# whole design constraint: the parent spec calls a paraphrased finding "the
# orchestrator's conclusion wearing a finding's clothes", and the only structural
# defence is to make the text a copy rather than a rendering.
#
# `alternative_answers` arriving empty is meaningful rather than missing:
# rb-instantiate's section 1 says an empty list plus populated `notes` is the
# other defect shape -- a call the scenario never declared, or a disputed oracle --
# and the notes are then the entire reason. So the field is passed through as-is,
# empty or not, and this script never decides which shape it is.
# ---------------------------------------------------------------------------
RESEED_BLOCK=""
if [ "${RUBRICA_RESEED:-0}" = "1" ]; then
  if [ "$STAGE" != "instantiate" ]; then
    echo "RUBRICA_RESEED applies only to instantiate; $STAGE takes no re-seed notice" >&2
    exit 2
  fi
  if [ -z "$SLICE" ]; then
    echo "RUBRICA_RESEED needs the scenario_id whose verdict is being carried" >&2
    exit 2
  fi
  VERDICT="$RUN/05-verdicts/$SLICE.json"
  if [ ! -f "$VERDICT" ]; then
    echo "no verdict to re-seed from: $VERDICT" >&2
    exit 2
  fi
  # A re-seed notice for a verdict that is not a re-seed would be the orchestrator
  # inventing an objection, which is the same defect as paraphrasing one.
  actual=$(jq -r '.verdict' "$VERDICT")
  if [ "$actual" != "re-seed" ]; then
    echo "$SLICE's verdict is '$actual', not 're-seed'; nothing to carry" >&2
    exit 2
  fi
  RESEED_BLOCK=$(jq '{alternative_answers, notes}' "$VERDICT")
fi

# ---------------------------------------------------------------------------
# The repair append -- the first of the two the design sanctions, and the one
# this script never implemented until a gate finding needed routing back.
#
# It takes a FILE rather than a string on purpose. A string parameter invites the
# orchestrator to type what it believes the gate said; a file makes the append a
# copy of the gate's own stdout. Same defence as the re-seed block: a paraphrase
# is not declined here, it is inexpressible.
#
# An empty or missing file is exit 2 rather than a silent no-append, because a
# repair dispatch that arrives carrying nothing is indistinguishable from a first
# dispatch -- which is exactly the no-op that cost this run a wasted challenge.
# ---------------------------------------------------------------------------
FINDINGS_BLOCK=""
if [ -n "${RUBRICA_FINDINGS_FILE:-}" ]; then
  if [ ! -s "$RUBRICA_FINDINGS_FILE" ]; then
    echo "RUBRICA_FINDINGS_FILE is empty or missing: $RUBRICA_FINDINGS_FILE" >&2
    echo "       A repair dispatch must carry the findings that provoked it." >&2
    exit 2
  fi
  FINDINGS_BLOCK=$(cat "$RUBRICA_FINDINGS_FILE")
fi

# ---------------------------------------------------------------------------
# The rejection notice -- the third sanctioned append, and the one CLAUDE.md's
# "exactly two things" summary omits. rb-score's Inputs section names it as "a
# whole kind of dispatch rather than an edge case": score may be re-dispatched
# after rb-challenge has judged, to record a rejection and recompute against it.
# Each rejected scenario gets one of three notices: a challenge notice, a
# calibration notice or a task_defect notice.
#
# The challenge notice. Its payload is fixed at three fields per rejected
# scenario -- uniquely_determined, derivable_without_guessing, and notes --
# quoted from the verdict file. score's `reads` still excludes 05-verdicts/, so
# this text is the only way a rejection reaches it.
#
# What must NOT go in: `rejected_reason`. The enum is score's to choose from the
# quoted evidence, and rb-score says a notice that had already picked from it
# "would be the conclusion-passing the orchestrator's own rules forbid". So this
# block carries no reason, and `verdict` and `flags` stay out for the same reason
# they stay out of the re-seed block -- they are the adversary's conclusions.
#
# A second re-seed is accepted here because rb-orchestrate's table maps it to a
# rejection ("Verdict re-seed, second time | Treat as a rejection"). The
# escalation is announced on stderr rather than made silently, because it is the
# orchestrator's ruling and not something the verdict file says.
#
# The calibration notice. An artifact instance that still fails calibration
# after its one re-dispatch is rejected with `failed_calibration`. The challenge
# verdict decides first:
#
#   - `reject` or `re-seed`: the challenge notice, whatever 05-calibration/
#     holds. The calibration verdict is not moved aside when rb-instantiate is
#     re-dispatched, so the failing verdict found there may be about an instance
#     that no longer exists, while the re-challenge's verdict is about this one.
#   - `accept`: the calibration notice, but only when check-refs would call the
#     scenario's calibration verdict current and failing. That is
#     refs.calibration_states' "fail": the verdict still matches every file it
#     records, and its `ok` is false. Challenge can accept an instance that
#     calibration fails, so this is the case the notice exists for.
#   - `accept`, and the verdict is out of date, missing or malformed: exit 2, one
#     stderr line, and nothing is dispatched. A stale verdict is no evidence for
#     a rejection, and running `rubrica calibrate --run` writes a current one.
#     The same goes for a verdict file that check-refs does not hold to anything,
#     because the scenario is not an active artifact instance.
#   - `accept`, and calibration says nothing at all about the scenario (no state
#     and no file, as for every tool scenario): today's "would invent one",
#     byte for byte, so a run with no pack sees no change.
#
# The state comes from refs.calibration_states over the world model and the
# scenario list, read as check-refs reads them, so this script and check-refs
# cannot disagree about which verdict is current. The path comes from
# RunPaths.calibration, which applies safe_segment, so a scenario id from the
# environment is never joined into a path unchecked.
#
# This notice names the reason, and that is not the conclusion-passing above.
# Code found the failure (`rubrica calibrate`), not a judging stage, and
# `failed_calibration` is the one reason in the enum that describes it.
# check-refs also holds that reason to a failing verdict, so score has no
# choice to make here. The payload is the verdict's `findings`, quoted with jq.
# Its probes, checks and thresholds stay out: each finding already says, in
# words, what failed and in which file.
#
# This script does not count re-dispatches. The driver keeps the one-re-dispatch
# budget (rb-orchestrate in decisions.md, the console in its ledger), because a
# gate repair of rb-instantiate has a budget of its own and this script cannot
# tell the two apart. So "after its one re-dispatch" is the caller's ruling, and
# it is announced on stderr, as an escalated re-seed is.
#
# The task_defect notice. A task that a person ruled a task defect at gate 4,
# and whose task_defects ask for its removal, is removed with `task_defect`:
# check-refs names each such ruling on a scenario still active, and says to
# dispatch this stage with RUBRICA_REJECT (refs.check_rulings, rule 6). Such a
# task's challenge verdict is `accept` and its calibration passes, so this
# notice comes after the calibration check:
#
#   - `accept`, calibration "pass" or nothing at all, and the scenario one of
#     rulings.task_defect_ids, the tasks to remove (a task whose fix failed its
#     check, one ruled a task defect again after its fix passed, and one with a
#     task_defect ruled with --remove): the task_defect notice. Its payload is
#     that task's rulings (TaskDefect.rulings of rulings.task_defects): each
#     task_defect on an assertion cause that stands for it (rulings.standing),
#     in the file's order.
#   - `accept`, and no such task: "would invent one", as above. A task_defect
#     that asks for a fix, or whose fix is open, is no removal; an entry
#     overruled since is none, and so is one a passed fix answered, and a
#     task_defect on a cause that is not an assertion cause.
#   - A 07-rulings.json that rulings.load refuses, a fix record that
#     rulings.fix_records refuses, or either one that cannot be read: exit 2,
#     one stderr line, and nothing is dispatched.
#
# The entries come from the same Python call as the calibration state, through
# one call of rulings.task_defects: the scenario's TaskDefect whose action is
# REMOVE, which is what puts it in rulings.task_defect_ids, the set rule 6 uses.
# So this script and check-refs cannot disagree about which task is to be
# removed, and no rule of which rulings stand is written a second time here.
# The path comes from RunPaths.rulings.
#
# This notice names its reason too. A person made the ruling, not a judging
# stage, `task_defect` is the one reason in the enum that records it, and
# check-refs holds that reason to a ruling that stands (refs._task_defect_findings).
# ---------------------------------------------------------------------------
REJECT_BLOCK=""
CALIBRATION_BLOCK=""
TASK_DEFECT_BLOCK=""
if [ -n "${RUBRICA_REJECT:-}" ]; then
  if [ "$STAGE" != "score" ]; then
    echo "RUBRICA_REJECT applies only to score; $STAGE takes no rejection notice" >&2
    exit 2
  fi
  for sid in $RUBRICA_REJECT; do
    V="$RUN/05-verdicts/$sid.json"
    if [ ! -f "$V" ]; then
      echo "no verdict to build a rejection notice from: $V" >&2
      exit 2
    fi
    actual=$(jq -r '.verdict' "$V")
    case "$actual" in
      reject) ;;
      re-seed)
        echo "note: $sid's verdict is 're-seed'; carrying it as a rejection per" >&2
        echo "      rb-orchestrate section 3 (re-seed, second time -> treat as a rejection)." >&2
        ;;
      accept)
        # Three lines: the calibration state of this scenario ("none" when
        # calibration_states has no entry for it), its verdict's path, and the
        # path of 07-rulings.json. Then, only when it is a task to remove, its
        # task_defects that stand, as one JSON array. Any failure is one stderr
        # line from Python, not a traceback, and exit 2.
        CAL_OUT=$("$REPO/.venv/bin/python" -c '
import json
import sys
try:
    from rubrica import refs, rulings
    from rubrica.artifacts import read_json_or_none
    from rubrica.paths import RunPaths
    run, sid = RunPaths(sys.argv[1]), sys.argv[2]
    path = run.calibration(sid)
    states = refs.calibration_states(
        run, read_json_or_none(run.world_model), read_json_or_none(run.scenarios)
    )
except Exception as exc:
    print(f"cannot tell whether {sys.argv[2]} failed calibration: {exc}", file=sys.stderr)
    sys.exit(2)
try:
    defect = next(
        (
            d
            for d in rulings.task_defects(run)
            if d.scenario_id == sid and d.action == rulings.REMOVE
        ),
        None,
    )
except Exception as exc:
    print(f"cannot tell whether {sid} is ruled a task defect: {exc}", file=sys.stderr)
    sys.exit(2)
print(next((s.state for s in states if s.scenario_id == sid), "none"))
print(path)
print(run.rulings)
if defect is not None:
    print(json.dumps([entry for _, entry in defect.rulings], indent=2, ensure_ascii=False))
' "$RUN" "$sid") || exit 2
        mapfile -t CAL_LINES <<<"$CAL_OUT"
        cal_state=${CAL_LINES[0]:-}
        CAL=${CAL_LINES[1]:-}
        RULINGS=${CAL_LINES[2]:-}
        TASK_DEFECTS=$(tail -n +4 <<<"$CAL_OUT")
        case "$cal_state" in
          fail)
            echo "note: $sid's calibration verdict is current and has ok false; carrying it" >&2
            echo "      as a failed_calibration rejection. This script does not count" >&2
            echo "      re-dispatches: that the one re-dispatch is spent is the caller's ruling." >&2
            CALIBRATION_BLOCK="$CALIBRATION_BLOCK
$sid, quoted verbatim from $CAL:

$(jq '.findings' "$CAL")
"
            continue
            ;;
          out_of_date | missing | malformed)
            echo "cannot build a rejection notice for $sid: its calibration verdict $CAL is ${cal_state//_/ }; run \`rubrica calibrate --run $RUN\` first" >&2
            exit 2
            ;;
          none)
            # A verdict for a scenario that is no active artifact instance: a
            # stray file, an artifact scenario no longer active, or one with no
            # instance directory. calibrate never removes a verdict, so the line
            # does not tell the caller to run it.
            if [ -e "$CAL" ]; then
              echo "cannot build a rejection notice for $sid: its calibration verdict $CAL is not about an active artifact instance" >&2
              exit 2
            fi
            ;;
        esac
        # "pass", or no calibration verdict at all: the task_defect notice when
        # it is a task to remove.
        if [ -n "$TASK_DEFECTS" ]; then
          TASK_DEFECT_BLOCK="$TASK_DEFECT_BLOCK
$sid, quoted verbatim from $RULINGS:

$TASK_DEFECTS
"
          continue
        fi
        # Neither: as for any other verdict.
        echo "$sid's verdict is '$actual'; a rejection notice for it would invent one" >&2
        exit 2
        ;;
      *)
        echo "$sid's verdict is '$actual'; a rejection notice for it would invent one" >&2
        exit 2
        ;;
    esac
    REJECT_BLOCK="$REJECT_BLOCK
$sid, quoted verbatim from $V:

$(jq '{uniquely_determined, derivable_without_guessing, notes}' "$V")
"
  done
fi

# The dispatch prompt, verbatim from docs/guides/invoking-rubrica.md §7. Nothing
# else may be added to it: not a summary of what an earlier stage concluded, not
# an excerpt of the world model, and not a correction for something a skill got
# wrong. A skill defect belongs in the skill.
PROMPT="You are the $STAGE stage of the rubrica pipeline.

Run directory: $RUN
Your skill:    $SKILL
$SLICE_LINE

Read your skill and follow it exactly. Read only the artifacts your skill's
Contract block lists under \`reads\`. Write only what it lists under \`writes\`.
Do not read this pipeline's other stages, other scenarios, or any file the
contract does not name.

When you are done, report only: the paths you wrote, and any refusal
condition you hit."

# The appended block names its own provenance and quotes; it does not interpret.
# rb-instantiate already knows what a re-seed notice obliges it to do, so the
# framing stops at naming which file the JSON came out of.
if [ -n "$RESEED_BLOCK" ]; then
  PROMPT="$PROMPT

rb-challenge judged this scenario \`re-seed\`. Its verdict's
\`alternative_answers\` and \`notes\`, quoted verbatim from $VERDICT:

$RESEED_BLOCK"
fi

# The fix notice names its provenance and quotes, as the re-seed block does. Its
# heading says what a fix may change, which is what fix-check holds the instance
# to. One line follows the quote for each answer whose cause is null.
if [ -n "$FIX_BLOCK" ]; then
  PROMPT="$PROMPT

This is the one fix of $SLICE's task, after gate 4. Keep seed.json byte for byte and do not write it. Change or remove only the assertions these rulings name, with their weights. Add nothing. The references and rationale.md may change. The rulings it answers, and each cause's evidence from 07-trials.json when the fix started, quoted verbatim from $FIX_RECORD:

$FIX_BLOCK"
  while IFS= read -r cause; do
    [ -n "$cause" ] || continue
    PROMPT="$PROMPT

07-trials.json did not list the cause \`$cause\` when the fix started, so its \`cause\` above is null and there is no evidence to quote for it. Its ruling still names that assertion, and its reason is above."
  done <<<"$FIX_UNLISTED"
fi

if [ -n "$FINDINGS_BLOCK" ]; then
  PROMPT="$PROMPT

A gate reported findings against the artifact you wrote. Its stdout, verbatim:

$FINDINGS_BLOCK

Repair only what these findings name."
fi

if [ -n "$REJECT_BLOCK" ]; then
  PROMPT="$PROMPT

rb-challenge rejected the following scenarios of this round. For each, its
verdict's \`uniquely_determined\`, \`derivable_without_guessing\` and \`notes\`:
$REJECT_BLOCK"
fi

# Its own heading, so the heading above never claims that rb-challenge rejected
# a scenario that calibration failed. Unlike that block, it names the reason; the
# rejection notice's comment says why.
if [ -n "$CALIBRATION_BLOCK" ]; then
  PROMPT="$PROMPT

The following scenarios of this round failed calibration after their one
re-dispatch. The reason to record for each is \`failed_calibration\`. For each,
the \`findings\` of its calibration verdict:
$CALIBRATION_BLOCK"
fi

# Its own heading too: a person ruled these at gate 4, after the round, and the
# block names the reason, as the calibration block does.
if [ -n "$TASK_DEFECT_BLOCK" ]; then
  PROMPT="$PROMPT

The following scenarios were ruled task defects at gate 4. The reason to
record for each is \`task_defect\`. For each, the rulings in force:
$TASK_DEFECT_BLOCK"
fi

# Written out every run, not only in print-settings mode: the prompt is the one
# input to a dispatch that the transcript does not let you reconstruct exactly,
# and a re-seed run is precisely when you want to prove what was appended.
PROMPT_FILE="$LAB/prompt-$STAGE${SLICE:+-$SLICE}.txt"
printf '%s\n' "$PROMPT" > "$PROMPT_FILE"

# Stop here with both settings files and the prompt written, and nothing
# dispatched. This exists so the deny lists and the re-seed append are testable:
# every other way of checking them either costs a model dispatch or greps this
# file's source, and a test that greps the source passes when the rule is present
# and unreachable. Prints three paths in a fixed order -- permissions file,
# sandbox file, prompt file.
if [ "${RUBRICA_PRINT_SETTINGS:-0}" = "1" ]; then
  echo "$SETTINGS_FILE"
  echo "$CLAUDE_CONFIG_DIR/settings.json"
  echo "$PROMPT_FILE"
  exit 0
fi

# Stop here with the transcript path chosen and nothing dispatched, for the reason
# the print-settings block above exists and states: checking this naming any other
# way either costs a model dispatch or falls to the source-grep weakness that
# block's comment names. Prints one line.
if [ "${RUBRICA_PRINT_TRANSCRIPT:-0}" = "1" ]; then
  echo "$TRANSCRIPT"
  exit 0
fi

# ---------------------------------------------------------------------------
# A re-dispatched member's own earlier output is moved aside before it starts.
#
# A re-dispatched `challenge` or `instantiate` member used to find what its earlier
# dispatch wrote sitting at the very path it was about to write. Its `reads` does
# not name that file, the prompt above forbids reading outside `reads`, and
# audit-reads.sh grades such a read Important -- yet the harness's `Write` tool
# refuses to replace a file the session has not read. And reading it is the worse
# failure: docs/design/limitations.md records a re-challenge that found its stale
# verdict and declined to re-judge, fixed only when a human moved the file aside by
# hand. An old judgment in view anchors the new one, and that anchoring is exactly
# what this experiment cannot afford to have happen unobserved. So code does it.
#
# Moved, not copied: a copy would leave the file in place, which is the problem.
# Into superseded/<stage>/<slice_id>/<n>/ (RunPaths.superseded), one numbered
# folder per re-dispatch so two re-dispatches never collide, kept as a record.
# Denied to the stage in both settings scopes (RUN_DENY above), and read by no
# skill's `reads`, no refs.py checker and not emit.
#
# Only these two stages, because only for them does this script know each
# member's own output paths exactly: a scenario_id names one verdict file, or the
# files of one instance. A tool instance has seed.json, expected.json and
# rationale.md. An artifact instance has task.json, reference_a.json and
# reference_b.json in place of expected.json. The list names all six, and only
# the files that exist are moved. stage-write-scope.py falls back to a whole
# directory where it cannot pin an id, and moving a directory a sibling also
# writes into would hide the sibling's output -- so the other stages are left as
# they were.
#
# An artifact instance's calibration verdict, 05-calibration/<sid>.json, is not
# moved. Neither reason above applies to it: it is the calibrate stage's output,
# not an earlier judgment of the member's, and the member does not write it. It
# stays as evidence. check-refs holds it to the instance files, so once the
# member rewrites them the verdict is out of date, and that finding names only
# the verdict's own path, outside the instance directory, which rb-instantiate's
# own check-refs leaves alone. The rejection notice above will not quote it
# either until calibrate runs again. And a rejected scenario's last verdict is
# what a `failed_calibration` rejection cites.
#
# Not in a fix (RUBRICA_FIX): the member changes its instance where it is, so
# moving the files would leave it nothing to change. The copy that fix-check
# holds it to is under 07-fixes/<sid>/before/, not in superseded/.
#
# After the two print-only modes on purpose: a mode that dispatches nothing must
# not change the run. Every failure here is a `2` before anything is dispatched,
# because no prompt re-dispatch fixes a directory permission.
# ---------------------------------------------------------------------------
if [ -n "$SLICE" ] && [ -z "$FIX" ] &&
  { [ "$STAGE" = "challenge" ] || [ "$STAGE" = "instantiate" ]; }; then
  # First line: this member's superseded folder. Then one line per own output.
  # From RunPaths, so the folder and the output paths have one definition each.
  # Captured into a variable first, then split: `mapfile ... || {}` never takes
  # its `||` branch, because mapfile returns 0 whatever the command feeding it
  # does (the T-211 write-scope bug, measured), so a failed lookup has to be
  # caught on the command substitution itself.
  OWN_OUT=$("$REPO/.venv/bin/python" -c '
import sys
from rubrica.paths import RunPaths
run, stage, sid = RunPaths(sys.argv[1]), sys.argv[2], sys.argv[3]
print(run.superseded(stage, sid))
if stage == "challenge":
    outs = [run.verdict(sid)]
else:
    outs = [
        run.seed(sid),
        run.expected(sid),
        run.artifact_task(sid),
        run.reference_a(sid),
        run.reference_b(sid),
        run.rationale(sid),
    ]
for p in outs:
    print(p)
' "$RUN" "$STAGE" "$SLICE") || {
    echo "error: could not resolve $STAGE $SLICE's own output paths" >&2
    exit 2
  }
  mapfile -t OWN <<<"$OWN_OUT"
  if [ "${#OWN[@]}" -le 1 ]; then
    echo "error: could not resolve $STAGE $SLICE's own output paths" >&2
    exit 2
  fi
  SUPERSEDED_BASE=${OWN[0]}
  EXISTING=()
  for f in "${OWN[@]:1}"; do
    [ -e "$f" ] && EXISTING+=("$f")
  done
  if [ "${#EXISTING[@]}" -gt 0 ]; then
    n=1
    while [ -e "$SUPERSEDED_BASE/$n" ]; do
      n=$((n + 1))
    done
    SUPERSEDED_TO="$SUPERSEDED_BASE/$n"
    # Plain `mkdir` for the last level, so a folder another dispatch made in the
    # meantime is a refusal rather than a shared one.
    if ! { mkdir -p "$SUPERSEDED_BASE" && mkdir "$SUPERSEDED_TO"; } 2>/dev/null; then
      echo "error: cannot create $SUPERSEDED_TO to move $STAGE $SLICE's earlier output aside" >&2
      echo "  nothing was dispatched" >&2
      exit 2
    fi
    for f in "${EXISTING[@]}"; do
      if ! mv "$f" "$SUPERSEDED_TO/" 2>/dev/null; then
        echo "error: cannot move $f into $SUPERSEDED_TO" >&2
        echo "  nothing was dispatched" >&2
        exit 2
      fi
      echo "moved aside: $f -> $SUPERSEDED_TO/$(basename "$f")"
    done
  fi
fi

# ---------------------------------------------------------------------------
# The dollar ceiling is opt-in, and it used to be `${RUBRICA_BUDGET:-2}`.
#
# A ceiling is not a neutral guard -- it kills the dispatch where it stands, and
# both measured kills cost more than the money they saved. `summary.py`'s
# `orphaned_temp_files` docstring records one killing a reconcile pass mid-write,
# leaving a `02-scenarios.json.tmp.*` a human removed by hand; the enumeration
# deadlock's reconcile-subjects dispatch spent 38 turns and $3.72 of a $10
# ceiling without writing anything. Neither is legible from the run afterwards,
# because a killed dispatch and a refusing one leave the same evidence: no
# artifact.
#
# What replaces it is the cost report below, which is strictly more information
# than the old default carried -- a run under a ceiling of 2 never recorded that
# anywhere either. A ceiling is still one variable away for a probe that wants
# one, and the summary then names it, so a cheap probe stays legible as one.
#
# `${arr[@]+"${arr[@]}"}` rather than a bare `"${arr[@]}"`: under `set -u` the
# bare form is an unbound-variable error on an empty array in bash before 4.4,
# and macOS still ships 3.2.
# ---------------------------------------------------------------------------
BUDGET_ARGS=()
CEILING="none"
if [ -n "${RUBRICA_BUDGET:-}" ]; then
  BUDGET_ARGS=(--max-budget-usd "$RUBRICA_BUDGET")
  CEILING="\$$RUBRICA_BUDGET"
fi

# cwd is the run directory, not the repository. manifest.inputs[].source_path is
# a repo-relative path, so a run-dir cwd means it cannot resolve back to the
# original fixture file even by accident.
cd "$RUN"
CLAUDE_ARGS=(-p "$PROMPT"
  --safe-mode
  --settings "$SETTINGS_FILE"
  --strict-mcp-config
  --disable-slash-commands
  --add-dir "$SKILL_DIR"
  --add-dir "$REPO"
  --output-format stream-json --verbose
  --model "${RUBRICA_MODEL:-sonnet}"
  --effort "${RUBRICA_EFFORT:-medium}"
  ${BUDGET_ARGS[@]+"${BUDGET_ARGS[@]}"})

# ---------------------------------------------------------------------------
# The wall-clock limit: without one, a hung model call blocks the run
# forever. With RUBRICA_TIMEOUT unset the dispatch line runs exactly as it always
# has, in the foreground.
#
# GNU `timeout` is not used because macOS does not reliably ship it, and because
# killing only the `claude` parent is not enough: a tool call it started (a
# `rubrica check-refs`, a Bash command) would outlive it and keep writing into the
# run. So the dispatch runs as a background job under `set -m`, which gives it a
# process group of its own whose id is the job's pid, and a watchdog kills that
# whole group -- TERM first, KILL after a short grace if anything is still there.
#
# `set +m` inside the job, so the pipeline in it does not get split off into a
# group of its own. The watchdog's own stdio goes to /dev/null and it is a group
# of its own too, so killing it on a clean finish takes its `sleep` with it rather
# than leaving an orphan holding the caller's stdout open.
#
# Which way it ended is read from a marker file the watchdog writes, never from
# the exit status: `claude` can exit 143 by itself, and a status alone cannot say
# who sent the signal.
# ---------------------------------------------------------------------------
TIMED_OUT=""
if [ -z "$TIMEOUT" ]; then
  claude "${CLAUDE_ARGS[@]}" < /dev/null | tee "$TRANSCRIPT"
else
  TIMEOUT_MARK="$LAB/timed-out-$DISPATCH_NAME"
  rm -f "$TIMEOUT_MARK"
  # A group of its own also means a signal sent to *this* script's group -- Ctrl-C
  # at a terminal, or the console's Cancel, which is `killpg(SIGTERM)` on the
  # script's session -- no longer reaches `claude`. Without this trap the script
  # would die and leave `claude` spending money and writing into the run until the
  # watchdog fired, up to the whole limit later. So the trap passes the signal on
  # to both groups, gives them the same grace the watchdog does, then KILLs.
  # Installed before the jobs start so there is no window without it; the pid
  # guards cover a signal that lands before `$!` is read. Subshells reset caught
  # traps to default, so neither job inherits it.
  DISPATCH_PID=""
  WATCHDOG_PID=""
  forward_signal() {
    trap - INT TERM HUP
    local groups=() g
    [ -z "$DISPATCH_PID" ] || groups+=("-$DISPATCH_PID")
    [ -z "$WATCHDOG_PID" ] || groups+=("-$WATCHDOG_PID")
    if [ "${#groups[@]}" -gt 0 ]; then
      kill -TERM -- "${groups[@]}" 2>/dev/null || true
      for _ in 1 2 3 4 5; do
        for g in "${groups[@]}"; do
          kill -0 -- "$g" 2>/dev/null && break
          g=""
        done
        [ -n "$g" ] || break
        sleep 1
      done
      kill -KILL -- "${groups[@]}" 2>/dev/null || true
    fi
    rm -f "$TIMEOUT_MARK"
    exit "$1"
  }
  trap 'forward_signal 130' INT
  trap 'forward_signal 143' TERM
  trap 'forward_signal 129' HUP
  set -m
  ( set +m; claude "${CLAUDE_ARGS[@]}" < /dev/null | tee "$TRANSCRIPT" ) &
  DISPATCH_PID=$!
  (
    sleep "$TIMEOUT"
    kill -0 -- "-$DISPATCH_PID" 2>/dev/null || exit 0
    : > "$TIMEOUT_MARK"
    kill -TERM -- "-$DISPATCH_PID" 2>/dev/null || exit 0
    for _ in 1 2 3 4 5; do
      sleep 1
      kill -0 -- "-$DISPATCH_PID" 2>/dev/null || exit 0
    done
    kill -KILL -- "-$DISPATCH_PID" 2>/dev/null || true
  ) < /dev/null > /dev/null 2>&1 &
  WATCHDOG_PID=$!
  set +m
  DISPATCH_STATUS=0
  wait "$DISPATCH_PID" 2>/dev/null || DISPATCH_STATUS=$?
  trap - INT TERM HUP
  if [ -e "$TIMEOUT_MARK" ]; then
    # Let the watchdog finish: the job's leader can be gone while a child it
    # started is still in the group, and the KILL step is what reaches that child.
    wait "$WATCHDOG_PID" 2>/dev/null || true
    rm -f "$TIMEOUT_MARK"
    TIMED_OUT=1
  else
    kill -TERM -- "-$WATCHDOG_PID" 2>/dev/null || true
    wait "$WATCHDOG_PID" 2>/dev/null || true
    # Same as the foreground line under `set -e`: a dispatch that failed by
    # itself ends the script with its own status.
    [ "$DISPATCH_STATUS" -eq 0 ] || exit "$DISPATCH_STATUS"
  fi
fi

if [ -n "$SANDBOX_OFF_REASON" ]; then
  SANDBOX_LINE="off -- $SANDBOX_OFF_REASON"
else
  SANDBOX_LINE="on"
fi

# The spend, read back out of the transcript the dispatch just wrote.
#
# `jq -s` over the whole file because `--output-format stream-json` emits one
# object per line and the totals are on the last `result` one.
#
# Both guards here are measured, and they cover two different failures:
#
#   `|| true`   a dispatch killed mid-stream leaves a half-written final line, so
#               jq cannot parse the file at all. Unguarded, its exit code becomes
#               this script's -- a `2` on a run whose stage may have written a
#               perfectly good artifact, which is the one thing the exit-code
#               contract forbids outright.
#   `// ""`     a result line without the fields renders as `$null over null
#               turns` otherwise: a number-shaped answer where there is no
#               number. The branch below reports it unread instead.
SPEND=$(jq -rs 'map(select(type == "object" and .type == "result")) | (last // {})
                | "\(.total_cost_usd // "") \(.num_turns // "")"' \
  "$TRANSCRIPT" 2>/dev/null || true)
COST=""
TURNS=""
read -r COST TURNS <<<"$SPEND" || true
# The ceiling goes inside each branch rather than after both, because the unread
# branch ends in a clause and "did not finish, ceiling none" reads as one thought
# when it is two.
if [ -n "$COST" ]; then
  SPENT="\$$COST over $TURNS turns, ceiling $CEILING"
else
  SPENT="unread, ceiling $CEILING -- the transcript carries no result line, so"
  SPENT="$SPENT this dispatch did not finish"
fi

# The outcome, off that same last result line, and read separately from the spend
# rather than folded into it: `.result` is a sentence, so a space-separated `read`
# cannot carry it, and the two answer different questions anyway.
#
# MEASURED, and the whole reason this block exists: on the parsec run
# `rb-reconcile-entities` failed twelve consecutive dispatches, every one of them
# reporting `subtype: "success"` with `is_error: true`, `terminal_reason:
# "api_error"` and `API Error: The operation timed out.` -- and every one of them
# also carrying a cost and a turn count, so the summary below printed a perfectly
# ordinary line and said nothing. Twelve attempts and $67.92 later, the only thing
# separating a dead dispatch from a live one was whether the artifact was on disk.
#
# The `select` is what makes the line conditional, and dropping it is the mutation
# that matters: without it jq falls through to the string, the defaults render it as
# `[unknown] no message`, and the summary announces an error on every dispatch --
# the same blindness as never announcing one, reached from the other side.
#
# What is *not* load-bearing, measured against a clean result line rather than
# reasoned about: which spelling of the test is used. `select(.is_error)` and
# `select(.is_error != null)` both drop that line too, because jq renders the absent
# field as `null` and `null` is falsy. `== true` is kept for saying plainly what it
# means, not because the looser forms were found to leak.
#
# Guarded exactly like the spend read above, for its two measured reasons: `|| true`
# because a transcript killed mid-stream is unparseable and this script's exit code
# is the dispatch's, and `// ""` because a result line missing a field must render
# as nothing rather than as a number-shaped `null`.
OUTCOME=$(jq -rs 'map(select(type == "object" and .type == "result")) | (last // {})
                  | select(.is_error == true)
                  | "[\(.terminal_reason // "unknown")] \(.result // "no message")"' \
  "$TRANSCRIPT" 2>/dev/null || true)

# It reports; it does not decide, and the exit code stays the dispatch's. A dispatch
# that died mid-write may still have left a good partial, and one that ran clean may
# still have written nothing -- so the gates below are what rule on the artifact.
# Turning this into a `1` or a `2` from here would put a code on the orchestrator's
# branch that no gate produced, which the exit-code contract forbids outright.
#
# Printed above the summary rather than inside it, because a reader who skims one
# line must not skim this one, and because an empty variable in the heredoc below
# would leave a blank line on every clean dispatch.
if [ -n "$OUTCOME" ]; then
  cat <<EOF

dispatch    ERRORED -- $OUTCOME
            Check whether the artifact exists before reading this as a stage
            defect. A dispatch that dies part-way through writing leaves neither
            an artifact nor a finding, and the gates below cannot tell that from
            a stage that refused: both leave nothing on disk.
EOF
fi

# Printed on its own line for the reason the ERRORED line is: it must not be
# skimmed. Unlike that line, it does change the exit code (see the end of this
# script), because here this script is what ended the dispatch.
if [ -n "$TIMED_OUT" ]; then
  cat <<EOF

dispatch    TIMED OUT -- killed after ${TIMEOUT}s (RUBRICA_TIMEOUT), with every
            process it started. Anything it wrote may be partial: check the
            artifact before reading this as a stage defect.
EOF
fi

# The skill line is the path the prompt named, and the console reads it back to
# pass to `record-stage --skill`, so the digest recorded is the digest of the
# prompt that was sent. The sha256 is printed beside it, computed by
# the same function record-stage uses, so a reader can compare the two without
# trusting either. Hashed after the dispatch rather than before: the stage cannot
# write the skill, so the file is the same either way, and a digest that differs
# from the recorded one later is the change-after-the-run signal record-stage
# exists for.
SKILL_SHA=$("$REPO/.venv/bin/python" -c \
  'import sys; from rubrica.skills import skill_sha256; print(skill_sha256(sys.argv[1]))' \
  "$SKILL" 2>/dev/null || echo "unreadable")

cat <<EOF

transcript  $TRANSCRIPT
skill       $SKILL
sha256      $SKILL_SHA
cost        $SPENT
sandbox     $SANDBOX_LINE
gates       rubrica validate --stage $STAGE --run "$RUN"
            rubrica check-refs --run "$RUN"
read audit  $REPO/scripts/audit-reads.sh "$TRANSCRIPT"

The read audit is not optional housekeeping. A fan-out member that read a
sibling's slice produces a byte-identical artifact to one that did not, so no
schema, no check-refs and no digest can see the difference -- the transcript is
the only instrument there is.
EOF

# 124, the code GNU `timeout` uses, and deliberately neither 1 nor 2: a `1`
# promises findings on stdout and a `2` an unreadable run, and a dispatch this
# script killed is neither. Non-zero so a caller cannot read a killed dispatch as
# one that finished.
if [ -n "$TIMED_OUT" ]; then
  exit 124
fi
