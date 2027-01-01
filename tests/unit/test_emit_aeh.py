"""`rubrica emit --format aeh`: the artifact scenarios as an agent-eval-harness dataset.

Most tests run on the toy artifact run (tests/toy_artifact.py) built through
calibrate: two active artifact scenarios, `scn-plan` and `scn-quiet`, each with
an accepted challenge verdict and a current, passing calibration verdict. The
toy pack has a render_input.py and one context file, notes/area-guide.txt.

None of these tests imports the judge from a written dataset, so no
__pycache__ is ever written under 06-dataset/: the index and the byte
comparisons below see only what emit wrote.
"""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from rubrica import cli as rubrica_cli
from rubrica import emit_aeh, emit_harbor
from rubrica.artifacts import read_json, sha256_of, write_json
from rubrica.calibrate_stage import calibrate_run
from rubrica.findings import Finding
from rubrica.pack import CONTEXT_MAX_BYTES
from rubrica.paths import RunPaths
from tests.artifact_graphs import TOY_CONTEXT, TOY_PACK
from tests.toy import SIDS, build_toy_run
from tests.toy_artifact import ARTIFACT_SIDS, build_toy_artifact_run, edit_pack_copy

_RENDER_INPUT_FILES = '"files": {"brief.md": "".join(f"{line}\\n" for line in lines)},'


@dataclass(frozen=True)
class Result:
    exit_code: int
    stdout: str
    stderr: str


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
    return build_toy_artifact_run(tmp_path / "runs", upto="calibrate")


def _tree(root: Path) -> dict[str, bytes]:
    """-> every file under `root`, by its POSIX path relative to `root`, with its bytes."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _edit_render_input(run: RunPaths, old: str, new: str) -> None:
    """Edit the run's copy of render_input.py, and calibrate again so each verdict is current.

    A calibration verdict records the sha256 of render_input.py, so the edit alone
    would make every case a calibration finding, and the case would never reach
    render_input. calibrate calls no render_input, so the verdicts still pass.
    """
    edit_pack_copy(run, "render_input.py", old, new)
    assert calibrate_run(run) == []


def _emit_line(path: Path, message: str, pointer: str = "") -> str:
    return str(Finding(path, "emit", pointer, message))


# -- the dataset --------------------------------------------------------------
def test_emit_aeh_writes_the_dataset(run, cli):
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 0, result
    assert result.stdout.splitlines() == [str(run.dataset_case(sid)) for sid in ARTIFACT_SIDS]
    assert result.stderr == ""

    case = run.dataset_case("scn-plan")
    ann = yaml.safe_load((case / "annotations.yaml").read_text(encoding="utf-8"))["rubrica"]
    assert ann["contract"] == "rubrica-aeh/v1" and ann["scenario_id"] == "scn-plan"
    assert ann["run_id"] == read_json(run.manifest)["run_id"]
    assert ann["task"] == json.loads(run.artifact_task("scn-plan").read_text())
    assert ann["seed"] == json.loads(run.seed("scn-plan").read_text())
    scenario = next(s for s in read_json(run.scenarios)["scenarios"] if s["id"] == "scn-plan")
    assert ann["capability_refs"] == scenario["capability_refs"]
    verdict = read_json(run.calibration("scn-plan"))
    assert ann["calibration"] == {"scores": {p["name"]: p["score"] for p in verdict["probes"]}}
    assert ann["challenge"] == {"verdict": read_json(run.verdict("scn-plan"))["verdict"]}
    assert ann["challenge"] == {"verdict": "accept"}

    assert yaml.safe_load((case / "input.yaml").read_text(encoding="utf-8")) == {
        "title": "Plan a brief that lists two areas"
    }
    assert (case / "brief.md").read_text(encoding="utf-8") == "area: north\narea: south\n"
    assert (case / "notes/area-guide.txt").read_bytes() == (TOY_PACK / TOY_CONTEXT).read_bytes()
    assert sorted(p.name for p in case.iterdir()) == [
        "annotations.yaml",
        "brief.md",
        "input.yaml",
        "notes",
    ]

    assert sorted(p.name for p in run.dataset_judge_dir.iterdir()) == [
        "parse_output.py",
        "rubrica_judge.py",
        "target.json",
        "verify_artifacts.py",
    ]
    for name in ("parse_output.py", "target.json"):
        assert (run.dataset_judge_dir / name).read_bytes() == (run.pack_dir / name).read_bytes()
    suite = emit_harbor.suite_template_dir()
    for name in ("rubrica_judge.py", "verify_artifacts.py"):
        assert (run.dataset_judge_dir / name).read_bytes() == (suite / name).read_bytes()

    assert read_json(run.dataset_groups) == {
        "schema_version": "0.1",
        "cases": {
            sid: {"capability_refs": [{"capability_id": "cap-plan", "outcome_class_id": oc}]}
            for sid, oc in (("scn-plan", "oc-plan-ok"), ("scn-quiet", "oc-plan-quiet"))
        },
    }
    index = read_json(run.dataset_index)
    assert sorted(index) == ["built_from", "files", "schema_version"]
    assert index["schema_version"] == "0.1"
    assert all(sha256_of(run.dataset_dir / rel) == d for rel, d in index["files"].items())


def test_the_index_records_what_the_dataset_was_built_from(run, cli):
    """The manifest's record of the pack, as it was, and the sha256 of each
    written case's calibration verdict: what check-refs compares with the run."""
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    assert read_json(run.dataset_index)["built_from"] == {
        "pack": read_json(run.manifest)["pack"]["files"],
        "calibration": {sid: sha256_of(run.calibration(sid)) for sid in ARTIFACT_SIDS},
    }


def test_a_probe_that_was_not_scored_has_a_null_score(run, cli):
    """scn-quiet is an exempt task, so calibrate does not score its echo probe."""
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    text = (run.dataset_case("scn-quiet") / "annotations.yaml").read_text(encoding="utf-8")
    scores = yaml.safe_load(text)["rubrica"]["calibration"]["scores"]
    assert "echo" in scores and scores["echo"] is None
    assert scores["reference_a"] == 1.0


def test_the_index_lists_exactly_the_files_emit_wrote(run, cli):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    on_disk = set(_tree(run.dataset_dir)) - {"index.json"}
    assert set(read_json(run.dataset_index)["files"]) == on_disk
    assert not any("__pycache__" in rel for rel in on_disk)
    assert "groups.json" in on_disk and "judge/target.json" in on_disk
    assert "cases/scn-plan/notes/area-guide.txt" in on_disk


def test_emit_aeh_is_byte_stable(run, cli):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    first = _tree(run.dataset_dir)
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    assert _tree(run.dataset_dir) == first


def test_the_yaml_files_load_back_as_the_source_data(run, cli):
    """input.yaml and annotations.yaml are JSON text, which YAML and JSON both read."""
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    for sid in ARTIFACT_SIDS:
        for name in ("input.yaml", "annotations.yaml"):
            text = (run.dataset_case(sid) / name).read_text(encoding="utf-8")
            assert yaml.safe_load(text) == json.loads(text)


def test_no_staging_folder_is_left_in_the_run(run, cli):
    """Nor the old dataset, which a second emit moves aside before it removes it."""
    for _ in range(2):
        assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
        assert not [p.name for p in run.root.iterdir() if p.name.startswith(".")]


# -- what decides whether a case is written -----------------------------------
def _no_verdict(run: RunPaths, sid: str) -> str:
    run.verdict(sid).unlink()
    return _emit_line(
        run.instance_dir(sid),
        f"instance {sid} has no verdict; challenge must judge every instance before emit runs",
    )


def _re_seed(run: RunPaths, sid: str) -> str:
    verdict = read_json(run.verdict(sid))
    write_json(run.verdict(sid), {**verdict, "verdict": "re-seed"})
    return _emit_line(
        run.verdict(sid),
        f"instance {sid} is marked re-seed; the adversary asked for one re-instantiation "
        "and it has not happened",
        "/verdict",
    )


def _verdict_not_an_object(run: RunPaths, sid: str) -> str:
    """As check-refs takes it, a verdict that is not an object is none."""
    write_json(run.verdict(sid), ["accept"])
    return _emit_line(
        run.instance_dir(sid),
        f"instance {sid} has no verdict; challenge must judge every instance before emit runs",
    )


@pytest.mark.parametrize("refuse", [_no_verdict, _re_seed, _verdict_not_an_object])
def test_the_challenge_verdict_decides_as_for_harbor(run, cli, refuse):
    line = refuse(run, "scn-quiet")
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    assert result.stdout.splitlines() == [str(run.dataset_case("scn-plan")), line]
    assert run.scenario_ids_with_cases() == ["scn-plan"]


def test_a_rejected_case_is_skipped_without_a_finding(run, cli):
    verdict = read_json(run.verdict("scn-quiet"))
    write_json(run.verdict("scn-quiet"), {**verdict, "verdict": "reject"})
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 0, result
    assert result.stdout.splitlines() == [str(run.dataset_case("scn-plan"))]
    assert run.scenario_ids_with_cases() == ["scn-plan"]
    assert list(read_json(run.dataset_groups)["cases"]) == ["scn-plan"]


def _verdict_missing(run: RunPaths, sid: str) -> None:
    run.calibration(sid).unlink()


def _verdict_out_of_date(run: RunPaths, sid: str) -> None:
    # The verdict records another sha256 for task.json than the file has now.
    verdict = read_json(run.calibration(sid))
    key = run.artifact_task(sid).relative_to(run.root).as_posix()
    verdict["inputs"][key] = "0" * 64
    write_json(run.calibration(sid), verdict)


def _verdict_failing(run: RunPaths, sid: str) -> None:
    verdict = read_json(run.calibration(sid))
    verdict.update(ok=False, findings=[{"file": "task.json", "message": "a probe scored high"}])
    write_json(run.calibration(sid), verdict)


def _verdict_malformed(run: RunPaths, sid: str) -> None:
    run.calibration(sid).write_text("{not json", encoding="utf-8")


@pytest.mark.parametrize(
    "spoil", [_verdict_missing, _verdict_out_of_date, _verdict_failing, _verdict_malformed]
)
def test_a_case_without_current_calibration_is_a_finding(run, cli, spoil):
    """A probe score alone is not something check-refs compares: a verdict is
    current when the files it records are, so the tests change what makes a
    verdict not current or not passing."""
    spoil(run, "scn-plan")
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    assert result.stdout.splitlines() == [
        str(run.dataset_case("scn-quiet")),
        _emit_line(
            run.calibration("scn-plan"),
            f"scn-plan has no current, passing calibration verdict; run rubrica calibrate "
            f"--run {run.root}, then emit again",
        ),
    ]
    assert run.scenario_ids_with_cases() == ["scn-quiet"]


def test_a_calibration_verdict_with_unreadable_probes_is_a_finding(run, cli):
    verdict = read_json(run.calibration("scn-plan"))
    verdict["probes"][0]["score"] = "high"
    write_json(run.calibration("scn-plan"), verdict)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    assert result.stdout.splitlines()[-1] == _emit_line(
        run.calibration("scn-plan"),
        "scn-plan's calibration verdict does not give each probe a name and a score, so emit "
        f"cannot copy its scores; run rubrica calibrate --run {run.root}, then emit again",
        "/probes",
    )
    assert run.scenario_ids_with_cases() == ["scn-quiet"]


def test_a_probe_score_too_large_for_a_float_is_a_finding(run, cli):
    verdict = read_json(run.calibration("scn-plan"))
    verdict["probes"][0]["score"] = 10**400
    write_json(run.calibration("scn-plan"), verdict)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    assert result.stdout.splitlines()[-1] == _emit_line(
        run.calibration("scn-plan"),
        "scn-plan's calibration verdict does not give each probe a name and a score, so emit "
        f"cannot copy its scores; run rubrica calibrate --run {run.root}, then emit again",
        "/probes",
    )
    assert run.scenario_ids_with_cases() == ["scn-quiet"]


def test_a_case_that_stops_qualifying_is_pruned(run, cli):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    verdict = read_json(run.verdict("scn-quiet"))
    write_json(run.verdict("scn-quiet"), {**verdict, "verdict": "reject"})
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    assert run.scenario_ids_with_cases() == ["scn-plan"]
    files = read_json(run.dataset_index)["files"]
    assert not [rel for rel in files if rel.startswith("cases/scn-quiet/")]


def test_with_no_case_to_write_the_dataset_is_removed(run, cli):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    for sid in ARTIFACT_SIDS:
        _verdict_missing(run, sid)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    assert not run.dataset_dir.exists()


@pytest.mark.parametrize("missing", ["world_model", "scenarios"])
def test_a_missing_input_gives_emit_runs_finding_and_changes_nothing(run, cli, missing):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    before = _tree(run.dataset_dir)
    getattr(run, missing).unlink()
    assert emit_aeh.emit_dataset(run) == emit_harbor.emit_run(run)
    _, findings = emit_aeh.emit_dataset(run)
    assert len(findings) == 1 and findings[0].artifact == run.root
    assert _tree(run.dataset_dir) == before


# -- render_input -------------------------------------------------------------
@pytest.mark.parametrize("path", ["../x", "/abs", "a/../../b", "annotations.yaml", TOY_CONTEXT[8:]])
def test_a_bad_render_input_path_is_a_finding_and_writes_nothing_outside(run, cli, path):
    _edit_render_input(run, '"files": {"brief.md":', f'"files": {{{path!r}: "x\\n", "brief.md":')
    before = _tree(run.root)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    lines = result.stdout.splitlines()
    assert [line.split(": ", 1)[0] for line in lines] == [
        f"[emit] {run.seed(sid)}" for sid in ARTIFACT_SIDS
    ]
    assert all(repr(path) in line for line in lines)
    assert not run.dataset_dir.exists()
    assert _tree(run.root) == before
    assert not Path("/abs").exists()


def test_a_render_input_that_raises_is_a_finding_on_the_seed(run, cli):
    """The guard turns the raise into a finding, as calibrate does for echo:
    render_input's one input is the seed. The pack's message keeps no newline."""
    _edit_render_input(
        run,
        "    collections = seed",
        '    if len(seed["collections"]["areas"]) == 2:\n'
        '        raise ValueError("two areas\\n  are too many")\n'
        "    collections = seed",
    )
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    assert result.stdout.splitlines() == [
        str(run.dataset_case("scn-quiet")),
        _emit_line(
            run.seed("scn-plan"),
            "the pack's render_input raised ValueError: two areas are too many, so scn-plan "
            "has no input; the seed is render_input's one input",
        ),
    ]
    assert run.scenario_ids_with_cases() == ["scn-quiet"]


@pytest.mark.parametrize(
    "returned", ["[1, 2]", '{"fields": {}}', '{"fields": {"title": 3}, "files": {}}']
)
def test_a_render_input_of_the_wrong_type_is_exit_2(run, cli, returned):
    """A wrong type is a PackError, as calibrate's guard makes it: no correct pack
    returns one for any seed. Nothing in 06-dataset changes."""
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    before = _tree(run.dataset_dir)
    _edit_render_input(
        run, "    collections = seed", f"    return {returned}\n    collections = seed"
    )
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert result.stderr.startswith(f"error: {run.pack_dir / 'render_input.py'}: render_input()")
    assert _tree(run.dataset_dir) == before


def test_a_field_name_too_long_for_yaml_is_a_finding_on_the_seed(run, cli):
    name = "a" * 1100
    _edit_render_input(run, '"fields": {"title":', f'"fields": {{{name!r}: "x", "title":')
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    for sid, line in zip(ARTIFACT_SIDS, lines, strict=True):
        assert line.startswith(f"[emit] {run.seed(sid)}: render_input's fields cannot be written")
        assert "1102 characters when written as YAML" in line
    assert not run.dataset_dir.exists()


def _seed_with(run: RunPaths, sid: str, value: object) -> None:
    """Give the seed's run record one more field, written as Python's json writes it."""
    seed = read_json(run.seed(sid))
    seed["collections"]["run"][0]["budget"] = value
    run.seed(sid).write_text(json.dumps(seed), encoding="utf-8")
    assert calibrate_run(run) == []


@pytest.mark.parametrize("value", [math.nan, math.inf, "a\ud800b"], ids=["nan", "inf", "surrogate"])
def test_a_seed_that_yaml_cannot_hold_is_a_finding_on_the_seed(run, cli, value):
    """Python's json reads NaN, Infinity and a lone surrogate, and calibrate passes
    such a seed. The YAML writer refuses each, so the case is not written."""
    _seed_with(run, "scn-plan", value)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    lines = result.stdout.splitlines()
    assert lines[0] == str(run.dataset_case("scn-quiet"))
    assert lines[1].startswith(
        f"[emit] {run.seed('scn-plan')}: seed.json cannot be written into annotations.yaml: "
    )
    assert len(lines) == 2
    assert run.scenario_ids_with_cases() == ["scn-quiet"]


def test_a_task_that_yaml_cannot_hold_is_a_finding_on_the_task(run, cli):
    task = read_json(run.artifact_task("scn-plan"))
    task["required"][0]["rationale"] = "north \ud800"
    run.artifact_task("scn-plan").write_text(json.dumps(task), encoding="utf-8")
    assert calibrate_run(run) == []
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    assert result.stdout.splitlines()[1].startswith(
        f"[emit] {run.artifact_task('scn-plan')}: task.json cannot be written into "
        "annotations.yaml: string 'north \\ud800'"
    )
    assert run.scenario_ids_with_cases() == ["scn-quiet"]


def test_an_assertion_id_too_long_for_a_probe_key_is_a_finding_on_the_task(run, cli):
    """calibrate names a wrong probe `wrong_<assertion id>`, and annotations.yaml
    keys its scores by probe name. An id has no length limit, so the key can be
    longer than YAML reads: a finding on the task, where the repair is a shorter
    id, and not a crash that writes no case at all.
    """
    long_id = "a" * 1100
    task = read_json(run.artifact_task("scn-plan"))
    task["required"][0]["id"] = long_id
    run.artifact_task("scn-plan").write_text(json.dumps(task), encoding="utf-8")
    assert calibrate_run(run) == []
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    assert result.stdout.splitlines() == [
        str(run.dataset_case("scn-quiet")),
        _emit_line(
            run.artifact_task("scn-plan"),
            f"assertion id {long_id[:40]!r}... gives the calibration probe name "
            "wrong_<id>, too long to be a key in scn-plan's annotations.yaml: mapping key "
            f"{('wrong_' + long_id)[:40]!r}... is 1108 characters when written as YAML; "
            "PyYAML reads a key of at most 1024; shorten the id, then run rubrica calibrate "
            f"--run {run.root} and emit again",
            "/required/0/id",
        ),
    ]
    assert "[internal]" not in result.stdout and "Traceback" not in result.stderr
    assert run.scenario_ids_with_cases() == ["scn-quiet"]


def test_a_probe_name_too_long_for_a_key_is_a_finding_on_the_calibration_verdict(run, cli):
    """A probe name that is not a task assertion's came from the verdict itself.
    refs does not hash the probes, so a hand edit leaves the verdict current.
    """
    verdict = read_json(run.calibration("scn-plan"))
    verdict["probes"].append({"name": "p" * 1100, "score": 1.0})
    write_json(run.calibration("scn-plan"), verdict)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    assert result.stdout.splitlines()[1:] == [
        _emit_line(
            run.calibration("scn-plan"),
            "scn-plan's calibration verdict names a probe that cannot be a key in "
            f"annotations.yaml: mapping key {('p' * 1100)[:40]!r}... is 1102 characters when "
            "written as YAML; PyYAML reads a key of at most 1024; run rubrica calibrate --run "
            f"{run.root}, then emit again",
            "/probes",
        )
    ]
    assert run.scenario_ids_with_cases() == ["scn-quiet"]


def test_a_render_input_text_that_utf8_cannot_hold_is_a_finding_on_the_seed(run, cli):
    _edit_render_input(run, '"brief.md":', '"brief.md": "\\ud800" + ')
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    assert all("render_input returned the file 'brief.md'" in line for line in lines)
    assert not run.dataset_dir.exists()


def test_a_render_input_path_too_long_for_the_disk_is_a_finding(run, cli):
    """A path can be built from the seed, so the name the OS refuses is the seed's
    finding, and the other case is still written."""
    _edit_render_input(
        run,
        '"files": {"brief.md":',
        '"files": {("d" * 300 if len(lines) == 2 else "short.md"): "x\\n", "brief.md":',
    )
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 1, result
    lines = result.stdout.splitlines()
    assert lines[0] == str(run.dataset_case("scn-quiet"))
    assert lines[1].startswith(f"[emit] {run.seed('scn-plan')}: render_input returned a file path")
    assert "too long" in lines[1]
    assert run.scenario_ids_with_cases() == ["scn-quiet"]
    files = read_json(run.dataset_index)["files"]
    assert set(files) == set(_tree(run.dataset_dir)) - {"index.json"}
    assert list(read_json(run.dataset_groups)["cases"]) == ["scn-quiet"]


# -- exit 2: what no re-dispatch can repair -----------------------------------
def test_a_failed_move_into_place_leaves_the_old_dataset_as_it_was(run, monkeypatch):
    """emit moves the old 06-dataset/ aside, moves the staging folder in, and
    only then removes the old copy. When the move in fails, the old dataset goes
    back byte for byte, and no temporary folder is left in the run."""
    assert emit_aeh.emit_dataset(run) == (list(ARTIFACT_SIDS), [])
    before = _tree(run.dataset_dir)
    # So the dataset emit writes next differs from the one on disk.
    edit_pack_copy(run, TOY_CONTEXT, "at least one item", "one item or more")
    real_rename = os.rename
    refused: list[Path] = []

    def rename(src, dst, *args, **kwargs):
        if Path(dst) == run.dataset_dir and not refused:
            refused.append(Path(src))
            raise OSError(errno.EIO, "injected at the move into 06-dataset")
        return real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(OSError, match="injected at the move into 06-dataset"):
        emit_aeh.emit_dataset(run)
    monkeypatch.undo()
    assert refused and refused[0] != run.dataset_dir
    assert _tree(run.dataset_dir) == before
    assert [p.name for p in run.root.iterdir() if p.name.startswith(".")] == []


def test_a_pack_without_render_input_is_exit_2(run, cli):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    before = _tree(run.dataset_dir)
    (run.pack_dir / "render_input.py").unlink()
    manifest = read_json(run.manifest)
    del manifest["pack"]["files"]["render_input.py"]
    write_json(run.manifest, manifest)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert result.stderr == (
        f"error: {run.pack_dir} has no render_input.py; --format aeh needs it to write each "
        "case's input. Nothing in 06-dataset was changed\n"
    )
    assert _tree(run.dataset_dir) == before


@pytest.mark.parametrize("keep", [(), ("rubrica_judge.py",), ("verify_artifacts.py",)])
def test_missing_judge_templates_are_exit_2(run, cli, monkeypatch, tmp_path, keep):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    before = _tree(run.dataset_dir)
    folder = tmp_path / "empty"
    folder.mkdir()
    for name in keep:
        (folder / name).write_bytes((emit_harbor.suite_template_dir() / name).read_bytes())
    monkeypatch.setenv("RUBRICA_SUITE_DIR", str(folder))
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert result.stderr.startswith(f"error: suite template folder {folder} has no readable ")
    assert result.stderr.endswith("Nothing in 06-dataset was changed\n")
    assert _tree(run.dataset_dir) == before


def test_an_unusable_pack_is_exit_2(run, cli):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    before = _tree(run.dataset_dir)
    path = run.pack_dir / TOY_CONTEXT
    path.write_text(path.read_text(encoding="utf-8") + "one more line\n", encoding="utf-8")
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 2, result
    assert result.stderr.startswith(f"error: {run.pack_dir}: the run's target pack is not usable")
    assert "so emit cannot tell" in result.stderr
    assert _tree(run.dataset_dir) == before


def test_a_context_file_over_the_limit_is_exit_2(run, cli):
    """intake checks the size before it reads, so a file that grew in between is
    copied as it is; emit copies a context file into every case, so it holds
    each to the limit again."""
    path = run.pack_dir / TOY_CONTEXT
    path.write_bytes(b"x" * (CONTEXT_MAX_BYTES + 1))
    manifest = read_json(run.manifest)
    manifest["pack"]["files"][TOY_CONTEXT] = hashlib.sha256(path.read_bytes()).hexdigest()
    write_json(run.manifest, manifest)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 2, result
    assert result.stderr == (
        f"error: {path} is {CONTEXT_MAX_BYTES + 1} bytes; emit copies a context file of at "
        f"most {CONTEXT_MAX_BYTES} bytes into every case. Nothing in 06-dataset was changed\n"
    )
    assert not run.dataset_dir.exists()


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads a file with mode 000"
)
@pytest.mark.parametrize(
    "locked",
    [
        lambda run: run.pack_dir / "render_input.py",
        lambda run: run.pack_dir / TOY_CONTEXT,
        lambda run: run.calibration("scn-plan"),
        lambda run: run.seed("scn-plan"),
    ],
    ids=["pack-module", "context-file", "calibration-verdict", "seed"],
)
def test_an_unreadable_input_is_exit_2_and_changes_nothing(run, cli, locked):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    before = _tree(run.dataset_dir)
    path = locked(run)
    path.chmod(0o000)
    try:
        result = cli("emit", "--run", run.root, "--format", "aeh")
    finally:
        path.chmod(0o644)
    assert result.exit_code == 2, result
    assert result.stdout == ""
    assert result.stderr.startswith("error: ")
    assert _tree(run.dataset_dir) == before


# -- the two formats and their notes ------------------------------------------
def test_aeh_on_a_tool_run_notes_the_tool_scenarios(tmp_path, cli):
    run = build_toy_run(tmp_path)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 0 and not run.dataset_dir.exists()
    assert result.stdout == ""
    assert result.stderr == (
        f"note: --format aeh does not carry {len(SIDS)} tool scenario(s): "
        f"{', '.join(SIDS)}; emit them with --format harbor\n"
    )


def test_harbor_on_an_artifact_run_notes_and_writes_nothing(run, cli):
    result = cli("emit", "--run", run.root)
    assert result.exit_code == 0 and run.scenario_ids_with_tasks() == []
    assert result.stdout == ""
    assert result.stderr == (
        "note: --format harbor does not carry 2 artifact scenario(s): scn-plan, scn-quiet; "
        "emit them with --format aeh\n"
    )


def test_neither_emit_touches_the_other_formats_folder(run, tmp_path, cli):
    assert cli("emit", "--run", run.root, "--format", "aeh").exit_code == 0
    dataset = _tree(run.dataset_dir)
    assert cli("emit", "--run", run.root, "--format", "harbor").exit_code == 0
    assert _tree(run.dataset_dir) == dataset

    tool = build_toy_run(tmp_path / "tool")
    assert cli("emit", "--run", tool.root).exit_code == 0
    suite = _tree(tool.suite_dir)
    assert cli("emit", "--run", tool.root, "--format", "aeh").exit_code == 0
    assert _tree(tool.suite_dir) == suite


def _mixed(run: RunPaths) -> RunPaths:
    """The toy artifact run with a tool capability, a tool scenario and a mixed one.

    `scn-tool` names only the tool capability; `scn-quiet` names it beside
    `cap-plan`, so it mixes binding kinds. Each has an instance folder.
    """
    world = read_json(run.world_model)
    world["capabilities"].append(
        {
            "id": "cap-tool",
            "operation": "planner.list",
            "binding": {"tool": "list_plans", "fixed_args": {}},
            "outcome_classes": [{"id": "oc-tool-ok", "kind": "success"}],
        }
    )
    write_json(run.world_model, world)
    doc = read_json(run.scenarios)
    tool_ref = {"capability_id": "cap-tool", "outcome_class_id": "oc-tool-ok"}
    [quiet] = [s for s in doc["scenarios"] if s["id"] == "scn-quiet"]
    quiet["capability_refs"].append(tool_ref)
    doc["scenarios"].append({**quiet, "id": "scn-tool", "capability_refs": [tool_ref]})
    write_json(run.scenarios, doc)
    run.instance_dir("scn-tool").mkdir()
    return run


def test_carried_by_splits_the_active_instances_by_format(run):
    _mixed(run)
    world, scenarios = read_json(run.world_model), read_json(run.scenarios)
    assert emit_aeh.carried_by(run, world, scenarios) == {
        "harbor": ["scn-tool"],
        "aeh": ["scn-plan"],
        "neither": ["scn-quiet"],
    }


def test_carried_by_skips_what_is_not_an_active_instance(run):
    doc = read_json(run.scenarios)
    doc["scenarios"][1]["status"] = "rejected"
    doc["scenarios"].append({**doc["scenarios"][0], "id": "scn-never"})
    split = emit_aeh.carried_by(run, read_json(run.world_model), doc)
    assert split == {"harbor": [], "aeh": ["scn-plan"], "neither": []}


def test_carried_by_never_raises_on_a_capability_id_that_is_not_a_string(run):
    """A list is not hashable, so carries guards the membership test. The ref
    names no artifact-bound capability, so the scenario is Harbor's to carry,
    and check-refs reports the id."""
    _mixed(run)
    doc = read_json(run.scenarios)
    [tool] = [s for s in doc["scenarios"] if s["id"] == "scn-tool"]
    tool["capability_refs"][0]["capability_id"] = ["cap-tool"]
    split = emit_aeh.carried_by(run, read_json(run.world_model), doc)
    assert split == {"harbor": ["scn-tool"], "aeh": ["scn-plan"], "neither": ["scn-quiet"]}


@pytest.mark.parametrize("world,scenarios", [(None, None), ([], {}), ({}, [])])
def test_carried_by_never_raises_on_a_wrong_shape(run, world, scenarios):
    split = emit_aeh.carried_by(run, world, scenarios)
    assert set(split) == {"harbor", "aeh", "neither"}
    assert split["aeh"] == []


def test_the_notes_are_exact():
    split = {"harbor": ["t-1", "t-2"], "aeh": ["a-1"], "neither": ["m-1"]}
    assert emit_aeh.not_carried_notes(split, "harbor") == [
        "note: --format harbor does not carry 1 artifact scenario(s): a-1; "
        "emit them with --format aeh",
        "note: no format carries 1 scenario(s) that mix binding kinds: m-1",
    ]
    assert emit_aeh.not_carried_notes(split, "aeh") == [
        "note: --format aeh does not carry 2 tool scenario(s): t-1, t-2; "
        "emit them with --format harbor",
        "note: no format carries 1 scenario(s) that mix binding kinds: m-1",
    ]
    assert emit_aeh.not_carried_notes({"harbor": [], "aeh": [], "neither": []}, "aeh") == []


def test_a_mixed_run_emits_each_kind_in_its_own_format(run, cli):
    _mixed(run)
    result = cli("emit", "--run", run.root, "--format", "aeh")
    assert result.exit_code == 0, result
    assert result.stdout.splitlines() == [str(run.dataset_case("scn-plan"))]
    assert result.stderr.splitlines() == [
        "note: --format aeh does not carry 1 tool scenario(s): scn-tool; "
        "emit them with --format harbor",
        "note: no format carries 1 scenario(s) that mix binding kinds: scn-quiet",
    ]
    # emit_run carries only scn-tool, which has no verdict: the finding names it.
    emitted, findings = emit_harbor.emit_run(run)
    assert emitted == []
    assert [f.artifact for f in findings] == [run.instance_dir("scn-tool")]


def test_the_format_flag_takes_only_the_two_formats(run, cli):
    assert emit_aeh.FORMATS == ("harbor", "aeh")
    result = cli("emit", "--run", run.root, "--format", "json")
    assert result.exit_code == 2
    assert "invalid choice: 'json'" in result.stderr
    assert dict(rubrica_cli.SUBCOMMANDS)["emit"] == (
        "compile accepted instances into Harbor packages or an agent-eval-harness dataset"
    )
