"""scripts/install-smoke.sh exists, is executable, and a CI job runs it.

A light pin, not a re-run: the script builds a wheel and a venv, which costs far
more than a unit test should, and CI's `install-smoke` job is where it runs. What
this module guards is the wiring -- a script renamed, left non-executable (the job
calls it as `./scripts/install-smoke.sh`, which then fails with "permission
denied" rather than with a missing file), or a job deleted would otherwise leave
the missing-package-data gap open again with every local gate green.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "install-smoke.sh"
CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def test_the_script_exists_and_is_executable():
    assert SCRIPT.is_file(), f"{SCRIPT} is missing"
    assert os.access(SCRIPT, os.X_OK), f"{SCRIPT} is not executable"


def test_the_script_runs_strict_and_unsets_the_overrides():
    """`set -euo pipefail` is what turns a failed step into a failed job, and the
    two overrides are unset so the installed package's own data is all it finds."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "set -euo pipefail" in text
    unset_lines = [line for line in text.splitlines() if line.startswith("unset ")]
    assert any(
        "RUBRICA_SCHEMA_DIR" in line and "RUBRICA_SKILLS_DIR" in line for line in unset_lines
    ), "the script does not unset RUBRICA_SCHEMA_DIR and RUBRICA_SKILLS_DIR"


def test_a_ci_job_runs_the_script():
    jobs = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    runners = [
        name
        for name, job in jobs.items()
        for step in job.get("steps", [])
        if "scripts/install-smoke.sh" in step.get("run", "")
    ]
    assert runners, "no job in ci.yml runs scripts/install-smoke.sh"
    assert "install-smoke" in runners, f"the script runs only from {runners}"
