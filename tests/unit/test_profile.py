"""`rubrica aeh-profile`: the harness profile that runs a run's dataset with the Rubrica judge.

Each test builds the toy artifact run (tests/toy_artifact.py) through calibrate
and writes its dataset with `emit --format aeh`: two cases, `scn-plan` and
`scn-quiet`, each holding input.yaml, annotations.yaml, render_input's brief.md
and the pack's context folder notes/. The base eval config is a file the test
writes. Rubrica never parses it, so what it holds does not matter here.

The profile is read back with PyYAML and a constructor for the harness's
`!replace` tag, which a safe loader does not know.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from rubrica import cli as rubrica_cli
from rubrica.emit_aeh import emit_dataset
from rubrica.paths import RunPaths
from rubrica.profile import write_profile
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run

PLAN, QUIET = ARTIFACT_SIDS

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0
_ROOT_SKIP = "root reads a chmod-000 file, so it is not unreadable"


@dataclass(frozen=True)
class Result:
    exit_code: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class Replaced:
    """A list tagged `!replace` in the profile, as _ProfileLoader reads it."""

    items: list


class _ProfileLoader(yaml.SafeLoader):
    """A safe loader that also reads the harness's `!replace` tag on a list."""


_ProfileLoader.add_constructor(
    "!replace", lambda loader, node: Replaced(loader.construct_sequence(node, deep=True))
)


def _load(path: Path) -> object:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_ProfileLoader)


@pytest.fixture
def cli(capsys):
    """-> a function that runs `rubrica` with the given arguments and returns its Result."""

    def invoke(*argv: object) -> Result:
        capsys.readouterr()
        code = rubrica_cli.main([str(arg) for arg in argv])
        out, err = capsys.readouterr()
        return Result(code, out, err)

    return invoke


@pytest.fixture
def run(tmp_path) -> RunPaths:
    """The toy artifact run through calibrate, with the dataset emit --format aeh wrote."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    assert emit_dataset(run) == (list(ARTIFACT_SIDS), [])
    return run


@pytest.fixture
def base(tmp_path) -> Path:
    """The target's own eval config, in the target's project folder."""
    path = tmp_path / "project" / "eval.yaml"
    path.parent.mkdir()
    path.write_text("name: planner\n", encoding="utf-8")
    return path


@pytest.fixture
def out(base) -> Path:
    """Where the profile goes: a file in a folder beside the base config."""
    folder = base.parent / "eval-profiles"
    folder.mkdir()
    return folder / "rubrica.yaml"


def _judge(run: RunPaths) -> Path:
    return run.dataset_judge_dir.resolve()


def _expected(run: RunPaths, files: list[str] | None = None) -> dict:
    """-> the profile _load reads for the toy dataset, with `out` beside the base."""
    return {
        "extends": "../eval.yaml",
        "dataset": {
            "path": str(run.dataset_cases_dir.resolve()),
            "workspace": {"files": ["brief.md", "notes"] if files is None else files},
        },
        "judges": Replaced([{"name": "rubrica", "module": "rubrica_judge", "function": "judge"}]),
    }


def _profile(run: RunPaths, base: Path, out: Path) -> list[str]:
    return ["aeh-profile", "--run", str(run.root), "--base", str(base), "--out", str(out)]


def _refused(result: Result, message: str) -> None:
    """The exit-2 shape: nothing on stdout, one `error:` line on stderr."""
    assert result == Result(2, "", f"error: {message}\n")


# -- the profile ----------------------------------------------------------------
def test_the_profile_reads_back_as_the_harness_config(run, base, out):
    assert write_profile(run, base, out) == out
    assert _load(out) == _expected(run)


def test_the_first_line_names_the_judge_folder(run, base, out):
    write_profile(run, base, out)
    first = out.read_text(encoding="utf-8").splitlines()[0]
    assert first == (
        "# Written by rubrica aeh-profile. Score with the judge folder on PYTHONPATH: "
        + json.dumps(str(_judge(run)))
    )


def test_the_judge_the_profile_names_is_the_one_emit_shipped(run, base, out):
    write_profile(run, base, out)
    (judge,) = _load(out)["judges"].items
    text = (_judge(run) / f"{judge['module']}.py").read_text(encoding="utf-8")
    assert f"\ndef {judge['function']}(" in text


def test_the_command_prints_the_profile_and_the_pythonpath(run, base, out, cli):
    result = cli(*_profile(run, base, out))
    assert result == Result(0, f"{out}\nscore with PYTHONPATH={_judge(run)}\n", "")
    assert _load(out) == _expected(run)


# -- the paths ------------------------------------------------------------------
def test_extends_joined_to_the_profile_folder_is_the_base(run, base, out):
    write_profile(run, base, out)
    extends = _load(out)["extends"]
    assert not os.path.isabs(extends)
    assert (out.parent / extends).resolve() == base.resolve()


def test_extends_reaches_a_base_in_another_folder(run, base, tmp_path):
    out = tmp_path / "elsewhere" / "deep" / "rubrica.yaml"
    out.parent.mkdir(parents=True)
    write_profile(run, base, out)
    extends = _load(out)["extends"]
    assert extends == "../../project/eval.yaml"
    assert (out.parent / extends).resolve() == base.resolve()


def test_relative_paths_give_the_same_profile(run, base, out, monkeypatch):
    write_profile(run, base, out)
    expected = out.read_bytes()
    out.unlink()
    monkeypatch.chdir(base.parent)
    write_profile(run, Path("eval.yaml"), Path("eval-profiles/rubrica.yaml"))
    assert out.read_bytes() == expected


def test_the_dataset_and_judge_paths_are_absolute_with_links_resolved(
    run, base, out, tmp_path, cli
):
    link = tmp_path / "run-link"
    link.symlink_to(run.root)
    result = cli("aeh-profile", "--run", link, "--base", base, "--out", out)
    assert result.exit_code == 0, result
    assert _load(out)["dataset"]["path"] == str(run.dataset_cases_dir.resolve())
    assert str(link) not in out.read_text(encoding="utf-8")
    assert result.stdout.splitlines()[1] == f"score with PYTHONPATH={_judge(run)}"


# -- the workspace files --------------------------------------------------------
def test_the_workspace_files_are_each_case_entry_once(run, base, out):
    (run.dataset_case(QUIET) / "extra.txt").write_text("x\n", encoding="utf-8")
    (run.dataset_case(PLAN) / "__pycache__").mkdir()
    (run.dataset_case(PLAN) / ".DS_Store").write_bytes(b"")
    write_profile(run, base, out)
    assert _load(out)["dataset"]["workspace"]["files"] == ["brief.md", "extra.txt", "notes"]


def test_cases_with_only_input_and_annotations_give_an_empty_list(run, base, out):
    for sid in ARTIFACT_SIDS:
        case = run.dataset_case(sid)
        (case / "brief.md").unlink()
        shutil.rmtree(case / "notes")
    write_profile(run, base, out)
    assert _load(out) == _expected(run, files=[])


# -- the write ------------------------------------------------------------------
def test_a_profile_already_there_is_replaced(run, base, out):
    out.write_text("old\n", encoding="utf-8")
    write_profile(run, base, out)
    assert _load(out) == _expected(run)
    assert [p.name for p in out.parent.iterdir()] == ["rubrica.yaml"]


def test_a_failed_write_leaves_the_old_file_and_no_temp_file(run, base, out, monkeypatch):
    out.write_text("old\n", encoding="utf-8")

    def refuse(*_args, **_kwargs):
        raise OSError("the disk is full")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(OSError, match="the disk is full"):
        write_profile(run, base, out)
    monkeypatch.undo()
    assert out.read_text(encoding="utf-8") == "old\n"
    assert [p.name for p in out.parent.iterdir()] == ["rubrica.yaml"]


def test_the_profile_gets_the_mode_a_plain_write_gives(run, base, out):
    write_profile(run, base, out)
    plain = out.parent / "plain.txt"
    plain.write_text("x\n", encoding="utf-8")
    assert stat.S_IMODE(out.stat().st_mode) == stat.S_IMODE(plain.stat().st_mode)


# -- exit 2 ---------------------------------------------------------------------
@pytest.mark.parametrize("flag", ["--base", "--out"])
def test_a_blank_path_is_a_2(run, base, out, cli, flag):
    argv = _profile(run, base, out)
    argv[argv.index(flag) + 1] = " "
    _refused(cli(*argv), f"{flag} must not be empty or blank")
    assert not out.exists()


def test_a_missing_base_is_a_2(run, base, out, cli):
    missing = base.parent / "missing.yaml"
    _refused(cli(*_profile(run, missing, out)), f"--base {missing} is not a regular file")
    assert not out.exists()


def test_a_base_that_is_a_folder_is_a_2(run, base, out, cli):
    _refused(cli(*_profile(run, base.parent, out)), f"--base {base.parent} is not a regular file")
    assert not out.exists()


@pytest.mark.skipif(_running_as_root, reason=_ROOT_SKIP)
def test_an_unreadable_base_is_a_2(run, base, out, cli):
    base.chmod(0o000)
    try:
        result = cli(*_profile(run, base, out))
    finally:
        base.chmod(0o644)
    assert result.exit_code == 2 and result.stdout == "", result
    assert result.stderr.startswith(f"error: --base {base} cannot be read (")
    assert len(result.stderr.splitlines()) == 1
    assert not out.exists()


def test_a_run_with_no_dataset_cases_is_a_2(base, out, tmp_path, cli):
    run = build_toy_artifact_run(tmp_path / "runs", upto="calibrate")
    _refused(
        cli(*_profile(run, base, out)),
        f"{run.root} has no dataset cases in 06-dataset/cases/: emit --format aeh first, "
        f"with `rubrica emit --run {run.root} --format aeh`",
    )
    assert not out.exists()


@pytest.mark.parametrize("where", ["the run folder", "the dataset folder"])
def test_an_out_inside_the_run_is_a_2(run, base, cli, where):
    folder = run.root if where == "the run folder" else run.dataset_dir
    out = folder / "rubrica.yaml"
    _refused(
        cli(*_profile(run, base, out)),
        f"--out {out} is in the run folder {run.root}; write the profile outside the run",
    )
    assert not out.exists()


def test_an_out_through_a_link_into_the_run_is_a_2(run, base, tmp_path, cli):
    link = tmp_path / "into-run"
    link.symlink_to(run.root)
    out = link / "rubrica.yaml"
    _refused(
        cli(*_profile(run, base, out)),
        f"--out {out} is in the run folder {run.root}; write the profile outside the run",
    )
    assert not (run.root / "rubrica.yaml").exists()


def test_an_out_that_is_a_link_to_a_file_in_the_run_is_a_2(run, base, out, cli):
    out.symlink_to(run.root / "rubrica.yaml")
    _refused(
        cli(*_profile(run, base, out)),
        f"--out {out} is in the run folder {run.root}; write the profile outside the run",
    )
    assert out.is_symlink() and not (run.root / "rubrica.yaml").exists()


def test_an_out_that_is_a_link_in_the_run_to_a_file_outside_is_a_2(run, base, tmp_path, cli):
    """The write replaces a link at --out where it sits, so the link's own folder counts too."""
    target = tmp_path / "outside" / "target.yaml"
    target.parent.mkdir()
    out = run.root / "p.yaml"
    out.symlink_to(target)
    before = sorted(p.name for p in run.root.iterdir())
    _refused(
        cli(*_profile(run, base, out)),
        f"--out {out} is in the run folder {run.root}; write the profile outside the run",
    )
    assert out.is_symlink() and not target.exists()
    assert sorted(p.name for p in run.root.iterdir()) == before


def test_an_out_in_the_run_spelled_in_another_case_is_a_2(run, base, cli):
    """Where the file system ignores case, RUN-... and run-... are one folder."""
    spelled = run.root.parent / run.root.name.upper()
    if not spelled.exists():
        pytest.skip("this file system tells the two spellings apart")
    out = spelled / "rubrica.yaml"
    _refused(
        cli(*_profile(run, base, out)),
        f"--out {out} is in the run folder {run.root}; write the profile outside the run",
    )
    assert not (run.root / "rubrica.yaml").exists()


def test_an_out_whose_folder_is_missing_is_a_2(run, base, tmp_path, cli):
    out = tmp_path / "nowhere" / "rubrica.yaml"
    _refused(
        cli(*_profile(run, base, out)),
        f"the folder of --out {out} is not an existing folder; aeh-profile makes no folder",
    )
    assert not out.parent.exists()


def test_an_out_whose_folder_is_a_file_is_a_2(run, base, cli):
    out = base / "rubrica.yaml"
    _refused(
        cli(*_profile(run, base, out)),
        f"the folder of --out {out} is not an existing folder; aeh-profile makes no folder",
    )
    assert base.read_text(encoding="utf-8") == "name: planner\n"


def test_an_out_that_is_a_folder_is_a_2(run, base, out, cli):
    _refused(
        cli(*_profile(run, base, out.parent)),
        f"--out {out.parent} is a folder; name the profile file to write",
    )
    assert list(out.parent.iterdir()) == []


def test_an_out_that_is_the_base_is_a_2(run, base, cli):
    _refused(
        cli(*_profile(run, base, base)),
        f"--out {base} is the --base file, so the profile does not replace it",
    )
    assert base.read_text(encoding="utf-8") == "name: planner\n"


def test_a_case_file_name_yaml_cannot_hold_is_a_2(run, base, out, cli):
    """A name that is not UTF-8 reaches Python as a lone surrogate, which yaml_scalar refuses."""
    name = os.fsdecode(b"bad-\xff")
    case = run.dataset_case(PLAN)
    try:
        (case / name).write_bytes(b"")
    except (OSError, UnicodeError):
        pytest.skip("this file system refuses a name that is not UTF-8")
    if name not in os.listdir(case):
        pytest.skip("this file system stores the name in another form")
    result = cli(*_profile(run, base, out))
    assert result.exit_code == 2 and result.stdout == "", result
    assert result.stderr.startswith(
        "error: the profile cannot be written as YAML: string 'bad-\\udcff' holds a lone surrogate"
    )
    assert not out.exists()
