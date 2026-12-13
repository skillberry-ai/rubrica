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
set -o pipefail
mkdir -p /logs/verifier
python3 /tests/verify.py \
  --expected /tests/expected.json \
  --agent-logs /logs/agent \
  --out /logs/verifier
exit $?
