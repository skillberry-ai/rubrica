"""The agent-eval-harness profile for a run's dataset: `rubrica aeh-profile`.

`rubrica emit --run RUN --format aeh` writes the run's artifact tasks as a
dataset under 06-dataset/ (emit_aeh.py). The harness runs a target with the
target's own eval config, which names the agent, the outputs and the judges. A
profile is an eval config that layers over another with `extends:`. The one
written here points the harness at the dataset's cases, copies each case's
files into the agent's workspace, and puts the Rubrica judge in place of the
target's own judges (`judges: !replace`).

The profile depends on the machine: `extends` is the base config's path
relative to the profile's folder, and `dataset.path` and the judge folder are
absolute. So emit does not write it, and it is never written inside the run.

Rubrica does not parse the base config, since its own code does not import
yaml (see the comment on the `packs` extra in pyproject.toml). The base only
has to be a readable regular file. Every value in the profile is written by
yamltext.yaml_scalar, so a YAML loader reads back exactly the path or name
that was written.

Every refusal is a UsageError, which cli.py maps to exit 2: nothing a stage
re-dispatch does can repair an argument or a dataset that was never emitted.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from rubrica.artifacts import _FILE_MODE, temp_affixes
from rubrica.emit_aeh import ANNOTATIONS, INPUT
from rubrica.errors import UsageError
from rubrica.pack import CONTEXT_SKIPPED
from rubrica.paths import RunPaths, list_dir
from rubrica.yamltext import yaml_scalar

# The judge the profile names: the function `judge` in the module rubrica_judge,
# which emit copies into 06-dataset/judge/ as rubrica_judge.py.
JUDGE_NAME = "rubrica"
JUDGE_MODULE = "rubrica_judge"
JUDGE_FUNCTION = "judge"
# The entries of a case folder that are not copied into the agent's workspace:
# the two files the harness reads itself, and what intake skips in a pack's
# context/ (Python's __pycache__ and Finder's .DS_Store).
NOT_IN_WORKSPACE = (INPUT, ANNOTATIONS, *CONTEXT_SKIPPED)


def judge_dir(run: RunPaths) -> Path:
    """-> the run's judge folder, absolute, with every link resolved: what goes on PYTHONPATH."""
    return run.dataset_judge_dir.resolve()


def write_profile(run: RunPaths, base: Path, out: Path) -> Path:
    """Write the profile for `run`'s dataset at `out`, over the eval config `base`; -> `out`.

    The file is written atomically: a temp file in `out`'s folder, named by
    artifacts.temp_affixes, then moved over `out`. So a file already at `out`
    is replaced whole or not at all, and a link at `out` is replaced, not
    followed.

    Raises UsageError, and writes nothing, when:

    - `base` is not a readable regular file;
    - `out`'s folder does not exist or is not a folder (no folder is made),
      `out` is a folder, `out` is in the run folder once every link is
      resolved, or `out` is `base`;
    - the run has no dataset case;
    - a path or a case entry name holds what YAML cannot (yaml_scalar's
      ValueError).

    An OSError from the file system, such as a folder this user cannot write,
    is raised as it is. cli.py maps it to exit 2 too.
    """
    _check_base(base)
    _check_out(run, base, out)
    text = profile_text(run, base, out, workspace_files(run))
    _write_atomically(out, text)
    return out


def workspace_files(run: RunPaths) -> list[str]:
    """-> the name of each top-level entry of the run's cases, sorted, each once.

    These are the files and folders the harness copies from a case folder into
    the agent's workspace: render_input's files and the pack's context files.
    NOT_IN_WORKSPACE is left out. Raises UsageError when the run has no case.
    """
    sids = run.scenario_ids_with_cases()
    if not sids:
        raise UsageError(
            f"{run.root} has no dataset cases in 06-dataset/cases/: emit --format aeh first, "
            f"with `rubrica emit --run {run.root} --format aeh`"
        )
    names = {
        path.name
        for sid in sids
        for path in list_dir(run.dataset_case(sid))
        if path.name not in NOT_IN_WORKSPACE
    }
    return sorted(names)


def profile_text(run: RunPaths, base: Path, out: Path, files: list[str]) -> str:
    """-> the profile for `run`'s dataset at `out`, over `base`, with `files` in the workspace.

    The judge folder in the first line is written by yaml_scalar too, though it
    is in a comment: a line break in the path would end the comment, and the
    rest of the path would be read as YAML.
    """
    try:
        lines = [
            "# Written by rubrica aeh-profile. Score with the judge folder on PYTHONPATH: "
            + yaml_scalar(str(judge_dir(run))),
            f"extends: {yaml_scalar(os.path.relpath(base.resolve(), out.parent.resolve()))}",
            "dataset:",
            f"  path: {yaml_scalar(str(run.dataset_cases_dir.resolve()))}",
            "  workspace:",
            *(
                ["    files:", *(f"      - {yaml_scalar(name)}" for name in files)]
                if files
                else ["    files: []"]
            ),
            "judges: !replace",
            f"  - name: {yaml_scalar(JUDGE_NAME)}",
            f"    module: {yaml_scalar(JUDGE_MODULE)}",
            f"    function: {yaml_scalar(JUDGE_FUNCTION)}",
        ]
    except ValueError as exc:
        raise UsageError(f"the profile cannot be written as YAML: {exc}") from exc
    return "\n".join(lines) + "\n"


def _check_base(base: Path) -> None:
    """Raise UsageError unless `base` is a regular file this user can read.

    A link to a regular file is one. The file is opened, not parsed: opening is
    the one honest test of "readable", and is_file comes first, so a FIFO is
    never opened.
    """
    try:
        if not base.is_file():
            raise UsageError(f"--base {base} is not a regular file")
        with base.open("rb"):
            pass
    except OSError as exc:
        raise UsageError(f"--base {base} cannot be read ({exc})") from exc


def _check_out(run: RunPaths, base: Path, out: Path) -> None:
    """Raise UsageError when the profile cannot, or must not, be written at `out`.

    The run folder holds what its stages write, and emit replaces 06-dataset/
    whole, so the profile is never written in it. Whether `out` is in it is
    decided with every link resolved, so a link that leads into the run is
    refused too. Where the file system ignores case, samefile also catches a
    spelling of the run folder that differs only in case.
    """
    if not out.parent.is_dir():
        raise UsageError(
            f"the folder of --out {out} is not an existing folder; aeh-profile makes no folder"
        )
    if out.is_dir():
        raise UsageError(f"--out {out} is a folder; name the profile file to write")
    if _inside(out, run.root):
        raise UsageError(
            f"--out {out} is in the run folder {run.root}; write the profile outside the run"
        )
    if _same_file(out, base):
        raise UsageError(f"--out {out} is the --base file, so the profile does not replace it")


def _inside(path: Path, root: Path) -> bool:
    """Whether `path`, with every link resolved, is `root` or a path under it."""
    target = path.resolve()
    return any(_same_file(folder, root) for folder in (target, *target.parents))


def _same_file(first: Path, second: Path) -> bool:
    """Whether the two paths name one file or folder; False when either does not exist."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _write_atomically(out: Path, text: str) -> None:
    """Write `text` at `out` as artifacts.write_json writes JSON, without making a folder.

    The temp file gets the mode a plain open() would give (artifacts._FILE_MODE),
    not mkstemp's 0600.
    """
    prefix, suffix = temp_affixes(out.name)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=prefix, suffix=suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), _FILE_MODE)
            fh.write(text)
        os.replace(tmp, out)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
