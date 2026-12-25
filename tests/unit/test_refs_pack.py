"""refs.check_pack and refs.run_pack_target: the run's copy of its target pack.

Intake copies the pack into 00-pack/ and records the sha256 of each file in the
manifest's `pack` field, each file under context/ too. check_pack holds the copy
to that record, and holds the copy's target.json to the checks intake made.
run_pack_target gives the copy's target to code that needs it, or None, and
never raises.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, datetime

import pytest

from rubrica.artifacts import read_json, sha256_of, write_json
from rubrica.cli import main
from rubrica.intake import intake
from rubrica.pack import OPTIONAL_FILES, PACK_FILES
from rubrica.paths import RunPaths
from rubrica.refs import (
    check_all,
    check_coverage,
    check_instances,
    check_pack,
    check_world_model,
    run_pack_target,
)
from tests.artifact_graphs import TOY_CONTEXT, TOY_PACK
from tests.toy_artifact import build_toy_artifact_run, nest_deeply
from tests.unit.test_cli_calibrate import _as_directory, _as_fifo, _as_link_to_a_device

NOW = datetime(2026, 12, 13, 9, 0, 0, tzinfo=UTC)

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0


def _run(tmp_path, *, pack=TOY_PACK) -> RunPaths:
    source = tmp_path / "src" / "api.json"
    source.parent.mkdir(parents=True)
    source.write_text(json.dumps({"tools": []}), encoding="utf-8")
    return intake(
        inputs=[source],
        runs_dir=tmp_path / "runs",
        target_name="toy",
        target_interface="files",
        max_rounds=2,
        max_scenarios=128,
        now=NOW,
        pack=pack,
    )


def _edit_copy_target(run: RunPaths, edit) -> None:
    """Edit the copy's target.json, and record its new sha256 so only the target check fires."""
    target = read_json(run.pack_target)
    edit(target)
    write_json(run.pack_target, target)
    manifest = read_json(run.manifest)
    manifest["pack"]["files"]["target.json"] = sha256_of(run.pack_target)
    write_json(run.manifest, manifest)


def _edit_file(run):
    path = run.pack_dir / "render_output.py"
    path.write_text(path.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    return path, "changed since intake"


def _delete_file(run):
    path = run.pack_dir / "render_echo.py"
    path.unlink()
    return path, "render_echo.py"


def _extra_file(run):
    path = run.pack_dir / "notes.txt"
    path.write_text("a note", encoding="utf-8")
    return path, "notes.txt"


def _no_pack_field(run):
    manifest = read_json(run.manifest)
    del manifest["pack"]
    write_json(run.manifest, manifest)
    return run.pack_dir, "no pack"


def _no_pack_dir(run):
    shutil.rmtree(run.pack_dir)
    return run.pack_dir, "no 00-pack"


def _no_target_recorded_or_copied(run):
    """Nothing else names this: no recorded file is missing and no entry is extra."""
    manifest = read_json(run.manifest)
    del manifest["pack"]["files"]["target.json"]
    write_json(run.manifest, manifest)
    run.pack_target.unlink()
    return run.manifest, "records no target.json, and 00-pack/ has none"


def _bad_role(run):
    _edit_copy_target(run, lambda t: t["artifact_types"]["summary"].update(role="middle"))
    return run.pack_target, "role 'middle'"


def _bad_single_valued_edges(run):
    _edit_copy_target(run, lambda t: t.update(single_valued_edges="blocks"))
    return run.pack_target, "single_valued_edges"


def _bad_contract(run):
    _edit_copy_target(run, lambda t: t.update(contract="rubrica-target/v0"))
    return run.pack_target, "contract"


def _too_deep(run):
    """enums nested deeper than the verifier's recursive walk can read, rehashed."""
    nest_deeply(run.pack_target, "artifact_types", "item", "enums", "kind")
    manifest = read_json(run.manifest)
    manifest["pack"]["files"]["target.json"] = sha256_of(run.pack_target)
    write_json(run.manifest, manifest)
    return run.pack_target, "target.json nests deeper than the checks can read"


@pytest.mark.parametrize(
    "breakage",
    [
        _edit_file,
        _delete_file,
        _extra_file,
        _no_pack_field,
        _no_pack_dir,
        _no_target_recorded_or_copied,
        _bad_role,
        _bad_single_valued_edges,
        _bad_contract,
        _too_deep,
    ],
)
def test_check_pack(tmp_path, breakage):
    run = _run(tmp_path)
    assert check_pack(run) == [], "the baseline this case is measured against"

    named, words = breakage(run)

    findings = check_pack(run)
    assert [f.artifact for f in findings] == [named]
    assert words in findings[0].message
    assert findings[0].layer == "refs"
    # check_all runs check_pack, so check-refs reports the same one finding.
    assert check_all(run) == findings


def test_check_pack_is_clean_on_a_run_without_a_pack(tmp_path):
    run = _run(tmp_path, pack=None)
    assert check_pack(run) == []
    assert check_all(run) == []


def test_check_pack_ignores_a_bytecode_cache_in_the_copy(tmp_path):
    """Python writes __pycache__/ beside a module it imports, so code that loads
    the copy may leave one there, under context/ too. Intake refuses no such
    directory either."""
    run = _run(tmp_path)
    for folder in (run.pack_dir, run.pack_dir / "context", run.pack_dir / "context" / "notes"):
        (folder / "__pycache__").mkdir()
        (folder / "__pycache__" / "render_output.cpython-313.pyc").write_bytes(b"cache")
    assert check_pack(run) == []


def test_check_pack_ignores_a_ds_store_in_the_copy(tmp_path):
    """macOS Finder writes .DS_Store into a folder it shows, so a copy opened there
    may hold one at its top or under context/. Intake skips it there too."""
    run = _run(tmp_path)
    for folder in (run.pack_dir, run.pack_dir / "context", run.pack_dir / "context" / "notes"):
        (folder / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    assert check_pack(run) == []


def test_check_pack_reports_an_edited_context_file(tmp_path):
    run = build_toy_artifact_run(tmp_path / "runs", upto="intake")
    path = run.pack_dir / TOY_CONTEXT
    path.write_text("changed\n", encoding="utf-8")

    findings = check_pack(run)

    assert [f.artifact for f in findings] == [path]
    assert "has changed since intake" in findings[0].message


def test_check_pack_reports_a_missing_context_file(tmp_path):
    run = _run(tmp_path)
    path = run.pack_dir / TOY_CONTEXT
    path.unlink()

    findings = check_pack(run)

    assert [f.artifact for f in findings] == [path]
    assert f"the manifest records {TOY_CONTEXT} in the run's pack" in findings[0].message


@pytest.mark.parametrize("name", ["context/extra.txt", "context/more/extra.txt"])
def test_check_pack_reports_an_unrecorded_context_file(tmp_path, name):
    run = _run(tmp_path)
    path = run.pack_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("an extra note\n", encoding="utf-8")

    findings = check_pack(run)

    assert [f.artifact for f in findings] == [path]
    assert f"00-pack/ holds {name}, which the manifest's pack field does not record" in (
        findings[0].message
    )
    assert check_all(run) == findings


def test_check_pack_reports_an_unrecorded_link_in_the_context_copy_without_following_it(
    tmp_path,
):
    """A link is an entry like any other: unrecorded, so a finding. It is not
    followed, so the files of the folder it names are not called unrecorded."""
    run = _run(tmp_path)
    path = run.pack_dir / "context" / "link"
    path.symlink_to(run.pack_dir / "context" / "notes", target_is_directory=True)

    findings = check_pack(run)

    assert [f.artifact for f in findings] == [path]
    assert "00-pack/ holds context/link, which" in findings[0].message


def test_a_copy_target_that_does_not_parse_is_named_by_check_readable(tmp_path):
    run = _run(tmp_path)
    run.pack_target.write_text("{", encoding="utf-8")
    findings = check_all(run)
    assert [f.artifact for f in findings] == [run.pack_target]
    assert "malformed JSON" in findings[0].message


@pytest.mark.skipif(_running_as_root, reason="root reads a chmod 000 file")
@pytest.mark.parametrize(
    "name",
    ["target.json", "render_output.py", ".", "context", "context/notes"],
    ids=["target", "module", "directory", "context", "context-subfolder"],
)
def test_check_refs_exits_2_on_an_unreadable_pack_copy(tmp_path, capsys, name):
    run = _run(tmp_path)
    path = run.pack_dir if name == "." else run.pack_dir / name
    path.chmod(0o000)
    try:
        code = main(["check-refs", "--run", str(run.root)])
    finally:
        path.chmod(0o755 if path.is_dir() else 0o644)
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert captured.out.strip() == "", "a filesystem problem must not print a finding line"
    assert captured.err.startswith("error: ")
    assert str(path) in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("name", [*PACK_FILES, *OPTIONAL_FILES, TOY_CONTEXT])
@pytest.mark.parametrize("make", [_as_fifo, _as_directory, _as_link_to_a_device])
def test_check_refs_exits_2_on_a_pack_copy_file_that_is_not_a_regular_file(
    tmp_path, capsys, make, name
):
    """Exit 2 by name, as for a copy file that cannot be read. A FIFO is never waited on.

    The toy pack has every pack file and a context file, so the manifest records
    each one here.
    """
    run = _run(tmp_path)
    path = run.pack_dir / name

    with make(path) as blocked:
        code = main(["check-refs", "--run", str(run.root)])

    captured = capsys.readouterr()
    assert not blocked, "the open of the FIFO blocked until a writer came"
    assert code == 2, captured.out
    assert captured.out.strip() == "", "a filesystem problem must not print a finding line"
    assert captured.err.startswith("error: ")
    assert f"{path} is not a regular file" in captured.err
    assert "Traceback" not in captured.err


def test_check_refs_does_not_wait_on_a_fifo_target_in_an_artifact_run(tmp_path, capsys):
    """The checks of an artifact binding read the copy's target, so this run reaches that read.

    Measured before: check-refs on this run, with 00-pack/target.json a FIFO,
    was still waiting for a writer after 15 seconds.
    """
    run = build_toy_artifact_run(tmp_path / "runs")
    assert main(["check-refs", "--run", str(run.root)]) == 0, "the baseline"
    capsys.readouterr()

    with _as_fifo(run.pack_target) as blocked:
        code = main(["check-refs", "--run", str(run.root)])

    captured = capsys.readouterr()
    assert not blocked, "the open of the FIFO blocked until a writer came"
    assert code == 2, captured.out
    assert f"{run.pack_target} is not a regular file" in captured.err


@pytest.mark.parametrize("make", [_as_fifo, _as_directory, _as_link_to_a_device])
def test_run_pack_target_is_none_for_a_copy_target_that_is_not_a_regular_file(tmp_path, make):
    """The seal, the loop and the reports call it, so it must not wait on a FIFO either."""
    run = _run(tmp_path)
    with make(run.pack_target) as blocked:
        assert run_pack_target(run) is None
    assert not blocked, "the open of the FIFO blocked until a writer came"


def test_run_pack_target(tmp_path):
    run = _run(tmp_path)
    assert run_pack_target(run) == read_json(TOY_PACK / "target.json")

    run_without = _run(tmp_path / "without", pack=None)
    assert run_pack_target(run_without) is None

    no_field = _run(tmp_path / "no-field")
    _no_pack_field(no_field)
    assert run_pack_target(no_field) is None

    broken = _run(tmp_path / "broken")
    broken.pack_target.write_text("{", encoding="utf-8")
    assert run_pack_target(broken) is None

    for breakage in (_bad_role, _bad_single_valued_edges, _bad_contract, _too_deep):
        failing = _run(tmp_path / breakage.__name__)
        breakage(failing)
        assert run_pack_target(failing) is None, breakage.__name__


@pytest.mark.skipif(_running_as_root, reason="root reads a chmod 000 file")
def test_run_pack_target_never_raises(tmp_path):
    run = _run(tmp_path)
    run.pack_target.chmod(0o000)
    try:
        assert run_pack_target(run) is None
    finally:
        run.pack_target.chmod(0o644)
    run.manifest.write_text("[", encoding="utf-8")
    assert run_pack_target(run) is None
    run.manifest.unlink()
    assert run_pack_target(run) is None


def test_run_pack_target_never_raises_when_the_target_checks_raise(tmp_path, monkeypatch):
    """A backstop: the checks of the target sit inside the same catch as the read,
    so a check that raises (here, made to) gives None, not an exception."""
    run = _run(tmp_path)

    def raising(target):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr("rubrica.pack.target_problems", raising)
    assert run_pack_target(run) is None


def test_a_target_nested_too_deep_is_a_finding_and_the_reports_exit_clean(tmp_path, capsys):
    """check-refs exits 1 with a line on 00-pack/target.json; gate-brief --gate 2
    and run-summary exit 0 on the readable run. Measured before: each exited 1
    with one [internal] RecursionError line, and a traceback on stderr."""
    run = build_toy_artifact_run(tmp_path / "runs")
    _too_deep(run)

    assert main(["check-refs", "--run", str(run.root)]) == 1
    captured = capsys.readouterr()
    assert "[internal]" not in captured.out
    assert "Traceback" not in captured.err
    lines = captured.out.splitlines()
    assert f"[refs] {run.pack_target}: target.json nests deeper than the checks can read; " in (
        "\n".join(lines)
    )

    assert main(["gate-brief", "--run", str(run.root), "--gate", "2"]) == 0
    captured = capsys.readouterr()
    assert "[internal]" not in captured.out
    assert "Traceback" not in captured.err

    page = tmp_path / "summary.html"
    assert main(["run-summary", "--run", str(run.root), "-o", str(page)]) == 0
    captured = capsys.readouterr()
    assert "[internal]" not in captured.out
    assert "Traceback" not in captured.err
    assert page.is_file()


# -- a manifest pack field of the wrong shape ------------------------------------
# Each is one finding against the manifest, worded as malformed and never as
# absent. A malformed record counts as a pack that is not usable, so 00-pack/,
# the world model, the coverage file and the instances get no finding from it.
# The full toy artifact run is used, so every checker that reads the pack runs.


def _set_pack(value):
    def edit(manifest):
        manifest["pack"] = value

    return edit


def _set_files(value):
    def edit(manifest):
        manifest["pack"]["files"] = value

    return edit


def _drop_files(manifest):
    del manifest["pack"]["files"]


def _set_digest(name, value):
    def edit(manifest):
        manifest["pack"]["files"][name] = value

    return edit


@pytest.mark.parametrize(
    "edit, pointer, words",
    [
        (_set_pack([]), "/pack", "is an array, not an object"),
        (_set_pack(7), "/pack", "is a number, not an object"),
        (_set_pack("x"), "/pack", "is a string, not an object"),
        (_set_pack(None), "/pack", "is null, not an object"),
        (_set_files([]), "/pack/files", "is an array, not an object"),
        (_set_files(7), "/pack/files", "is a number, not an object"),
        (_set_files(None), "/pack/files", "is null, not an object"),
        (_drop_files, "/pack", "has no files"),
        (_set_digest("render_output.py", 7), "/pack/files/render_output.py", "not a sha256"),
        (_set_digest("target.json", None), "/pack/files/target.json", "not a sha256"),
        (_set_digest("target.json", "ABC"), "/pack/files/target.json", "not a sha256"),
        # A name layer 1 refuses (the schema's propertyNames), with RFC 6901 escapes.
        (_set_digest("a/b~c", []), "/pack/files/a~1b~0c", "not a sha256"),
        # Context names that the schema's pattern lets through, and the rule refuses.
        (
            _set_digest("context/../target.json", "0" * 64),
            "/pack/files/context~1..~1target.json",
            "not a valid context file name",
        ),
        (
            _set_digest("context/__pycache__/a.pyc", "0" * 64),
            "/pack/files/context~1__pycache__~1a.pyc",
            "not a valid context file name",
        ),
        (
            _set_digest("context/Input.yaml", "0" * 64),
            "/pack/files/context~1Input.yaml",
            "'input.yaml'",
        ),
    ],
    ids=[
        "pack-an-array",
        "pack-a-number",
        "pack-a-string",
        "pack-null",
        "files-an-array",
        "files-a-number",
        "files-null",
        "files-absent",
        "digest-a-number",
        "digest-null",
        "digest-not-hex",
        "digest-of-an-escaped-name",
        "context-name-leaves-the-folder",
        "context-name-in-a-cache",
        "context-name-a-reserved-case-name",
    ],
)
def test_a_malformed_pack_field_is_one_finding_on_the_manifest(tmp_path, edit, pointer, words):
    """Measured before: `pack` not an object gave "the manifest has no pack field"
    against 00-pack/, "the run has no target pack" against the world model, a
    denominator finding and one "matrix scores undrivable cell" per artifact
    cell. `files` not an object was read as {}, so each file in 00-pack/ got "is
    not recorded". A digest that is not a sha256 got "the copy hashes to ...".
    """
    run = build_toy_artifact_run(tmp_path / "runs")
    assert check_all(run) == [], "the baseline this case is measured against"
    manifest = read_json(run.manifest)
    edit(manifest)
    write_json(run.manifest, manifest)

    findings = check_all(run)

    assert [(f.artifact, f.layer, f.pointer) for f in findings] == [
        (run.manifest, "refs", pointer)
    ], [f"{f.artifact.name}#{f.pointer}: {f.message}" for f in findings]
    assert "malformed" in findings[0].message
    assert words in findings[0].message
    assert "absent" not in findings[0].message
    assert "no pack field" not in findings[0].message


# -- a pack copy that is recorded but not usable -----------------------------------
# The manifest records a pack, but 00-pack/ is not what it records, or its
# target.json is not usable. Then no checker compares the run with the pack's
# types: not the denominator, not the artifact bindings, not the matrix's
# artifact cells, and not an instance's seed, task or references. The one place
# the cause is named is 00-pack/. The full toy artifact run is used, so every
# checker that reads the pack runs.


def _rename_summary(target):
    target["artifact_types"]["note"] = target["artifact_types"].pop("summary")


def _planted_type_edit(run):
    """target.json still passes its checks, but no longer has the bound type
    `summary`, and the manifest's sha256 is not updated."""
    target = read_json(run.pack_target)
    _rename_summary(target)
    write_json(run.pack_target, target)
    return [(run.pack_target, "changed since intake")]


def _planted_module_edit(run):
    return [_edit_file(run)]


def _planted_parse_failure(run):
    run.pack_target.write_text("{", encoding="utf-8")
    return [(run.pack_target, "malformed JSON")]


def _missing_target(run):
    run.pack_target.unlink()
    return [(run.pack_target, "has no such file")]


def _missing_module(run):
    return [_delete_file(run)]


def _extra_entry(run):
    return [_extra_file(run)]


def _failing_target_rehashed(run):
    _bad_role(run)
    return [(run.pack_target, "role 'middle'")]


@pytest.mark.parametrize(
    "defect",
    [
        _planted_type_edit,
        _planted_module_edit,
        _planted_parse_failure,
        _missing_target,
        _missing_module,
        _extra_entry,
        _failing_target_rehashed,
    ],
    ids=[
        "edited-target",
        "edited-module",
        "target-does-not-parse",
        "missing-target",
        "missing-module",
        "extra-file",
        "target-fails-a-check",
    ],
)
def test_a_pack_copy_that_is_not_usable_is_blamed_only_on_00_pack(tmp_path, defect):
    """Measured before, with the edited, missing or failing target: a
    capability_cells mismatch and a binding finding against 01-world-model.json,
    "matrix scores undrivable cell" for each artifact cell against
    03-coverage/latest.json, and, with the edited one, findings on the task and
    references checked against the edited types. Each of the three parts is
    called on its own too: check_all stops at a target.json that does not parse,
    but each part still reads the pack. The run stops before calibrate: a
    calibration verdict records each pack file it read, so a changed pack file
    would also make each verdict out of date."""
    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    assert check_all(run) == [], "the baseline this case is measured against"

    expected = defect(run)

    findings = check_all(run)
    assert [f.artifact for f in findings] == [path for path, _ in expected], [
        f"{f.artifact}#{f.pointer}: {f.message}" for f in findings
    ]
    for finding, (_, words) in zip(findings, expected, strict=True):
        assert words in finding.message
        assert finding.artifact.is_relative_to(run.pack_dir)
    assert run_pack_target(run) is None
    assert check_world_model(run) == []
    assert check_coverage(run) == []
    assert check_instances(run) == []


def test_a_pack_copy_with_no_pack_field_is_blamed_only_on_00_pack(tmp_path):
    """The manifest's `pack` field is deleted and 00-pack/ is left in place. The
    copy is in the run, but nothing records it, so the pack is not usable: the
    one line is on 00-pack/, and no checker compares the run with the pack's
    types. Measured before: that line, plus the binding and the denominator on
    01-world-model.json and one "matrix scores undrivable cell" per artifact cell
    on 03-coverage/latest.json."""
    run = build_toy_artifact_run(tmp_path / "runs")
    assert check_all(run) == [], "the baseline this case is measured against"
    _no_pack_field(run)

    findings = check_all(run)

    assert [(f.artifact, f.pointer) for f in findings] == [(run.pack_dir, "")], [
        f"{f.artifact}#{f.pointer}: {f.message}" for f in findings
    ]
    assert "the manifest has no pack field" in findings[0].message
    assert run_pack_target(run) is None
    assert check_world_model(run) == []
    assert check_coverage(run) == []
    assert check_instances(run) == []
