"""Fake agent-eval-harness run folders, and the toy run that imports them.

A harness run folder is what the harness writes for one run: `run_result.json`
with a `per_case` entry for each case it ran, `collection.json` with the number
of files collect copied under each declared output, and `cases/<case_id>/` with
the case's copy of `input.yaml` and the files the agent wrote.
write_harness_run writes one, with only what the import reads, so a test states
the files of each case and changes one thing about the record.

build_toy_trials_run is the toy artifact run (tests/toy_artifact.py) as an
operator has it before running agents: calibrated, emitted with `emit --format
aeh`, and replayed by `smoke --run`.
"""

from __future__ import annotations

import contextlib
import io
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from rubrica import cli as rubrica_cli
from rubrica.artifacts import read_json
from rubrica.pack import load_pack
from rubrica.paths import RunPaths
from tests.toy_artifact import build_toy_artifact_run


def write_harness_run(
    parent: Path,
    run_id: str,
    dataset_cases_dir: Path,
    cases: Mapping[str, Mapping[str, str | bytes]],
    *,
    outputs: Iterable[str] = ("out",),
    exit_codes: Mapping[str, int] | None = None,
    per_case_extra: Mapping[str, Mapping[str, Any]] | None = None,
    unlistable: Mapping[str, list[str]] | None = None,
    modified: Mapping[str, int] | None = None,
    counts: Mapping[str, Mapping[str, int]] | None = None,
    collection: bool | dict = True,
    inputs: Mapping[str, bytes | None] | None = None,
) -> Path:
    """-> the run folder `parent/run_id`, written as the harness writes one.

    `cases` is `{sid: {rel: text or bytes}}`, the files under `cases/<sid>/`.
    Each case gets a `per_case` entry in `run_result.json`: `exit_code` from
    `exit_codes` (0 when not given), the fixed cost fields below, and
    `per_case_extra[sid]` over them. `collection.json` counts the files under
    each of `outputs` that has any, then takes `counts[sid]` over that, and the
    `_modified` and `_unlistable` values given. `collection=False` writes no
    `collection.json`, and a dict writes that dict. Each case's `input.yaml` is
    a copy of `dataset_cases_dir/<sid>/input.yaml`, or `inputs[sid]` when given
    (None for no file).
    """
    outputs = tuple(outputs)
    folder = Path(parent) / run_id
    per_case: dict[str, dict[str, Any]] = {}
    collected: dict[str, dict[str, Any]] = {}
    for sid, files in cases.items():
        case = folder / "cases" / sid
        case.mkdir(parents=True)
        for rel, content in files.items():
            path = case / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8")
        data = (
            inputs[sid]
            if inputs is not None and sid in inputs
            else (Path(dataset_cases_dir) / sid / "input.yaml").read_bytes()
        )
        if data is not None:
            (case / "input.yaml").write_bytes(data)
        per_case[sid] = {
            "exit_code": (exit_codes or {}).get(sid, 0),
            "duration_s": 1.0,
            "cost_usd": 0.01,
            "token_usage": {"input": 10, "output": 5},
            "error_class": None,
            **(per_case_extra or {}).get(sid, {}),
        }
        entry: dict[str, Any] = {}
        for out in outputs:
            found = sum(1 for rel in files if rel.startswith(f"{out}/"))
            if found:
                entry[out] = found
        entry.update((counts or {}).get(sid, {}))
        if modified is not None and sid in modified:
            entry["_modified"] = modified[sid]
        if unlistable is not None and sid in unlistable:
            entry["_unlistable"] = list(unlistable[sid])
        if entry:
            collected[sid] = entry
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cases").mkdir(exist_ok=True)
    _write(folder / "run_result.json", {"exit_code": 0, "per_case": per_case})
    if collection is not False:
        _write(folder / "collection.json", collected if collection is True else collection)
    return folder


def _write(path: Path, payload: Any) -> None:
    """Write `payload` as the harness does, with json.dump and an indent of 2."""
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def render_toy_files(run: RunPaths, sid: str, graph: dict) -> dict[str, str]:
    """-> the toy pack's files for `graph`, rendered with the instance's seed, as replay.py does."""
    return load_pack(run.pack_dir).render(graph, read_json(run.seed(sid)))


def write_reference_harness_run(run: RunPaths, parent: Path, run_id: str) -> Path:
    """-> a harness run folder in which each case of 06-dataset/ wrote its reference_a files.

    Each trial scores 1.0, so `smoke --run --runs` on it has no finding and exits 0.
    """
    cases = {
        sid: render_toy_files(run, sid, read_json(run.reference_a(sid)))
        for sid in run.scenario_ids_with_cases()
    }
    return write_harness_run(parent, run_id, run.dataset_cases_dir, cases)


def build_toy_trials_run(runs_dir: Path) -> RunPaths:
    """-> the toy artifact run, calibrated, emitted with `emit --format aeh`, and replayed.

    The replay is `smoke --run` with no run folder to import, so it writes
    07-replay.json and nothing under 07-trials/. Each command must exit 0.
    """
    run = build_toy_artifact_run(runs_dir)
    for argv in (
        ["emit", "--run", str(run.root), "--format", "aeh"],
        ["smoke", "--run", str(run.root)],
    ):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rubrica_cli.main(argv)
        assert code == 0, f"rubrica {argv[0]} exited {code}: {out.getvalue()}{err.getvalue()}"
    return run
