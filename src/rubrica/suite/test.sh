#!/bin/bash
# Harbor verifier entrypoint for a rubrica-emitted task.
#
# Harbor reads /logs/verifier/reward.json when it exists (every key a numeric
# reward) and falls back to the bare float in reward.txt; verify.py writes both,
# plus reward-detail.json for humans. It writes neither reward file when it
# refuses to score, so an unreadable contract reaches the platform as a missing
# reward rather than as a real zero.
#
# emit copies this file verbatim into every package; the tracked original is
# src/rubrica/suite/test.sh.
#
# -I (isolated mode) because a package with an llm_judge assertion runs this with
# the judge key in its environment: without it, python3 puts /tests -- the
# script's own directory -- first on sys.path and honours PYTHON* variables, so a
# file planted there could import before the stdlib and read the key. verify.py
# is stdlib-only, so isolation costs nothing.
set -o pipefail
mkdir -p /logs/verifier
python3 -I /tests/verify.py \
  --expected /tests/expected.json \
  --agent-logs /logs/agent \
  --out /logs/verifier
exit $?
