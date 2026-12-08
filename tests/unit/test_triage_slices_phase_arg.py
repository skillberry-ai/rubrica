"""`triage-slices --phase` below the schema's minimum is a usage error (exit 2).

A bare `type=int` once let `--phase 0` exit 0 and write a 00-slices.json its own
schema rejects, so a flag typo surfaced one stage later as an exit-1 finding no
re-dispatch can repair. Each case also checks that nothing on disk moved, since
a refusal that still wrote the plan would leave the bad artifact behind.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from rubrica import cli
from rubrica.paths import RunPaths
from tests.toy import build_toy_run


def _snapshot(run: RunPaths) -> dict[str, bytes]:
    """The plan and every shard, by path and bytes, so a rewrite is caught."""
    files = [run.slices, *sorted(run.slices_dir.glob("*"))]
    return {str(p): p.read_bytes() for p in files if p.is_file()}


@pytest.mark.parametrize("number", ["0", "-1"])
def test_a_phase_below_one_is_exit_two_and_leaves_an_existing_plan_untouched(
    tmp_path, capsys, number
):
    run = build_toy_run(tmp_path, upto="triage-slices")
    before = _snapshot(run)
    assert before, "the toy checkpoint must have written a plan to compare against"
    argv = ["triage-slices", "--run", str(run.root), "--phase", number, "--defer-kind", "trace"]
    assert cli.main(argv) == 2
    err = capsys.readouterr().err
    assert "--phase" in err
    assert _snapshot(run) == before


@pytest.mark.parametrize("number", ["0", "-1"])
def test_a_phase_below_one_writes_no_plan_and_no_shard_on_a_fresh_run(tmp_path, number):
    run = build_toy_run(tmp_path, upto="triage-slices")
    run.slices.unlink()
    shutil.rmtree(run.slices_dir, ignore_errors=True)
    argv = ["triage-slices", "--run", str(run.root), "--phase", number, "--defer-kind", "trace"]
    assert cli.main(argv) == 2
    assert not run.slices.exists()
    assert not run.slices_dir.exists()


def test_phase_one_is_still_accepted(tmp_path):
    """The negative control: the bound must not also refuse the smallest valid
    number, or the guard would pass by refusing everything."""
    run = build_toy_run(tmp_path, upto="triage-slices")
    argv = ["triage-slices", "--run", str(run.root), "--phase", "1", "--defer-kind", "trace"]
    assert cli.main(argv) == 0
    assert json.loads(run.slices.read_text())["phase"]["number"] == 1


def test_the_minimum_is_read_from_the_schema(tmp_path, monkeypatch):
    """One source for the bound: raise the schema's minimum and 1 is refused."""
    from rubrica import validate

    schema_root = Path(validate.schema_dir())
    copy = tmp_path / "schema"
    shutil.copytree(schema_root, copy)
    triage = copy / "triage-0.1.json"
    doc = json.loads(triage.read_text())
    doc["$defs"]["phase"]["properties"]["number"]["minimum"] = 2
    triage.write_text(json.dumps(doc))
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(copy))
    run = build_toy_run(tmp_path / "runs", upto="triage-slices")
    argv = ["triage-slices", "--run", str(run.root), "--phase", "1", "--defer-kind", "trace"]
    assert cli.main(argv) == 2


def test_an_unreadable_schema_minimum_fails_parser_build_with_exit_two(tmp_path, monkeypatch):
    """Fails the way the --defer-kind kind list does: at parser build, exit 2."""
    from rubrica import validate

    copy = tmp_path / "schema"
    shutil.copytree(Path(validate.schema_dir()), copy)
    triage = copy / "triage-0.1.json"
    doc = json.loads(triage.read_text())
    del doc["$defs"]["phase"]["properties"]["number"]["minimum"]
    triage.write_text(json.dumps(doc))
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(copy))
    assert cli.main(["triage-slices", "--run", str(tmp_path)]) == 2
