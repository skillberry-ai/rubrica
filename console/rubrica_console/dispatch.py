"""How the console calls `scripts/dispatch-stage.sh`, and how it reads one back.

The script is called exactly as a human calls it -- stage, run directory, an
optional slice id -- with the environment variables it documents. The console
adds nothing to the prompt: the only re-dispatch additions are the ones the
script itself reads from files (`RUBRICA_FINDINGS_FILE`, `RUBRICA_RESEED`,
`RUBRICA_REJECT`), so the "verbatim machine text, never paraphrased" rule in
CLAUDE.md is the script's to keep, and it already keeps it.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil

# bandit B404 -- subprocess is what this module is for: it probes for a bash new
# enough to run dispatch-stage.sh, and the script is the only way a stage dispatches.
import subprocess  # nosec B404
from dataclasses import dataclass
from pathlib import Path

import rubrica
from rubrica.artifacts import NOT_JSON_ERRORS
from rubrica.refs import _finite_number
from rubrica_console.credentials import SCRUBBED

# The script uses `mapfile`, which macOS's /bin/bash 3.2 lacks; measured on this
# project's own Macs it dies with "could not resolve the write scope" before
# dispatching. A Homebrew bash is tried first for that reason.
_BASH_CANDIDATES = ("/opt/homebrew/bin/bash", "/usr/local/bin/bash", "bash")

# The cost is jq's rendering of `total_cost_usd`, and jq 1.7.1 (measured) prints a
# tiny spend in scientific notation -- 0.0000001 comes out as `1E-7` -- so the
# pattern takes an exponent. It is a real number, not any run of `[0-9.]`: "$."
# once matched that and raised in float() from inside the status poll.
_COST_LINE = re.compile(r"^cost\s+\$(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?) over (\d+) turns")


def repo_root() -> Path:
    """The checkout this package was imported from (`src/rubrica` -> repo)."""
    return Path(rubrica.__file__).resolve().parents[2]


def default_script() -> Path:
    return repo_root() / "scripts" / "dispatch-stage.sh"


def find_bash() -> str | None:
    """The first bash whose major version is at least 4, or None."""
    for candidate in _BASH_CANDIDATES:
        path = candidate if os.path.isabs(candidate) else shutil.which(candidate)
        if not path or not os.access(path, os.X_OK):
            continue
        try:
            # bandit B603 -- argv is a list, the `-c` script is a constant, and `path`
            # is one of _BASH_CANDIDATES that exists and is executable.
            out = subprocess.run(  # nosec B603
                [path, "-c", "echo ${BASH_VERSINFO[0]}"],
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        if out.isdigit() and int(out) >= 4:
            return path
    return None


@dataclass
class Progress:
    turns: int = 0
    last: str = ""
    cost: float | None = None
    finished: bool = False
    # The model call's own error, when the transcript ends in one ("Failed to
    # authenticate. API Error: 401 ..."), so the page can show why instead of an
    # exit code.
    error: str = ""


def read_progress(log: Path) -> Progress:
    """What a dispatch log says so far.

    The script tees Claude Code's stream-json to stdout, then prints a closing
    summary whose `cost` line is the authoritative spend. Before that line
    exists, the stream gives the turn count and the last tool the model used,
    which is what "is it still doing something" needs.
    """
    progress = Progress()
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return progress
    for line in text.splitlines():
        match = _COST_LINE.match(line)
        if match:
            # The pattern already admits only a number, so this guard is belt and
            # braces: a line that cannot be read is skipped, never raised, because
            # the caller (jobs._refresh) has no try/except around this function.
            try:
                cost, turns = float(match.group(1)), int(match.group(2))
            except ValueError:
                continue
            # `$1e999` parses to inf: the line still means the script finished, so
            # it still counts, but the unusable cost is skipped, never stored.
            if math.isfinite(cost):
                progress.cost = cost
            progress.turns, progress.finished = turns, True
            continue
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except NOT_JSON_ERRORS:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "assistant":
            progress.turns += 1
            # `message` and a block's `input` are checked to be objects before
            # `.get`: a list in either once raised AttributeError out of here.
            message = event.get("message")
            content = (message.get("content") if isinstance(message, dict) else None) or []
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    target = block.get("input")
                    if not isinstance(target, dict):
                        target = {}
                    hint = target.get("file_path") or target.get("command") or ""
                    progress.last = f"{block.get('name', 'tool')} {str(hint)[:120]}".strip()
        elif event.get("type") == "result":
            cost = event.get("total_cost_usd")
            # Only a finite, non-bool number: a 401-digit int raised OverflowError
            # in float(), NaN/Infinity were saved and broke the reload, and `true`
            # counted as $1.00. Anything else is skipped, never stored or raised.
            if progress.cost is None and _finite_number(cost):
                progress.cost = float(cost)
            if event.get("is_error"):
                progress.error = str(event.get("result") or event.get("subtype") or "error")[:500]
    return progress


# Every RUBRICA_* setting scripts/dispatch-stage.sh documents in its header
# ("# Environment:") falls into exactly one of the three tuples below, and
# tests/test_console_dispatch.py fails when the header names one that does not.
#
# Cleared before every dispatch, then set only when the UI asked for it: an
# inherited value from the shell the server was started in would quietly change
# a dispatch the UI did not ask for. Some of these do worse than change it: a
# leftover RUBRICA_TIMEOUT kills every dispatch with exit 124, either
# RUBRICA_PRINT_* makes every dispatch "succeed" without calling the model, and
# RUBRICA_NO_SANDBOX turns the sandbox off with nothing in the UI saying so.
CLEARED_SETTINGS = (
    "RUBRICA_BUDGET",
    "RUBRICA_FINDINGS_FILE",
    "RUBRICA_RESEED",
    "RUBRICA_REJECT",
    "RUBRICA_TIMEOUT",
    "RUBRICA_PRINT_SETTINGS",
    "RUBRICA_PRINT_TRANSCRIPT",
    "RUBRICA_NO_SANDBOX",
)

# Passed through from the server's shell on purpose, each for its own reason.
INHERITED_SETTINGS = (
    # Can only make a dispatch stricter (refuse rather than run unsandboxed).
    "RUBRICA_REQUIRE_SANDBOX",
    # Where the dispatched harness keeps its config; the owner's choice of machine layout.
    "RUBRICA_CC_HOME",
    # jobs.py pins the skills folder on purpose, so it must reach the script.
    "RUBRICA_SKILLS_DIR",
)

# Always overwritten by env_for itself, so an inherited value never survives.
SET_SETTINGS = ("RUBRICA_LAB", "RUBRICA_MODEL", "RUBRICA_EFFORT")


def env_for(
    *,
    credentials: dict[str, str],
    lab: Path,
    model: str,
    effort: str,
    budget: str | None = None,
    findings_file: Path | None = None,
    reseed: bool = False,
    reject: list[str] | None = None,
) -> dict[str, str]:
    # Model access comes from the console's own credentials and nowhere else: an
    # inherited ANTHROPIC_* from the shell the server was started in would decide,
    # silently, which account a dispatch bills and whether it can authenticate.
    env = {k: v for k, v in os.environ.items() if k not in SCRUBBED}
    env.update(credentials)
    env["RUBRICA_LAB"] = str(lab)
    env["RUBRICA_MODEL"] = model
    env["RUBRICA_EFFORT"] = effort
    # Cleared, then set only when asked for; CLEARED_SETTINGS says why.
    for key in CLEARED_SETTINGS:
        env.pop(key, None)
    if budget:
        env["RUBRICA_BUDGET"] = budget
    if findings_file is not None:
        env["RUBRICA_FINDINGS_FILE"] = str(findings_file)
    if reseed:
        env["RUBRICA_RESEED"] = "1"
    if reject:
        env["RUBRICA_REJECT"] = " ".join(reject)
    return env
