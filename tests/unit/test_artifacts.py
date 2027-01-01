import json
import os
import re
import signal
import stat
import subprocess
import sys

import pytest

from rubrica import artifacts
from rubrica.artifacts import ArtifactError, append_decision, read_json, write_json


def test_canonical_bytes_are_exactly_what_write_json_writes(tmp_path):
    """Survey hashes an element before it exists as a file; intake materialises
    it later and refs re-hashes the result. One function, or the two disagree
    and every exploded input reports a digest mismatch."""
    payload = {"b": 1, "a": [2, 3]}
    path = tmp_path / "x.json"
    artifacts.write_json(path, payload)
    assert path.read_bytes() == artifacts.canonical_bytes(payload)


def test_round_trip(tmp_path):
    path = tmp_path / "nested" / "a.json"
    write_json(path, {"b": 1, "a": [1, 2]})
    assert read_json(path) == {"b": 1, "a": [1, 2]}


def test_output_is_canonical_and_key_order_independent(tmp_path):
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    write_json(first, {"b": 1, "a": 2})
    write_json(second, {"a": 2, "b": 1})
    assert first.read_bytes() == second.read_bytes()
    assert first.read_text(encoding="utf-8") == '{\n  "a": 2,\n  "b": 1\n}\n'


def test_non_ascii_is_written_literally_not_escaped(tmp_path):
    path = tmp_path / "a.json"
    write_json(path, {"msg": "café"})
    assert "café" in path.read_text(encoding="utf-8")


def test_read_missing_artifact_names_the_path(tmp_path):
    with pytest.raises(ArtifactError, match="missing artifact"):
        read_json(tmp_path / "absent.json")


def test_read_malformed_artifact_names_the_path(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ArtifactError, match="malformed JSON"):
        read_json(path)


def test_read_too_deeply_nested_artifact_names_the_path(tmp_path):
    """T-243: CPython's decoder raises RecursionError, not JSONDecodeError, on
    deep nesting; read_json turns it into the ArtifactError naming the file, so
    validate and check-refs report that file instead of the run root."""
    path = tmp_path / "deep.json"
    path.write_text("[" * 100000, encoding="utf-8")
    with pytest.raises(ArtifactError, match="nested too deeply") as caught:
        read_json(path)
    assert str(path) in str(caught.value)
    assert isinstance(caught.value.__cause__, RecursionError)


def test_read_artifact_with_an_over_long_number_names_the_path(tmp_path):
    """T-251: an integer literal past CPython's 4300-digit conversion limit makes
    json.loads raise a plain ValueError; read_json turns it into the ArtifactError
    naming the file, so validate and check-refs report that file."""
    path = tmp_path / "long.json"
    path.write_text('{"x": ' + "1" * 5000 + "}", encoding="utf-8")
    with pytest.raises(ArtifactError, match="a number has too many digits") as caught:
        read_json(path)
    assert str(path) in str(caught.value)
    assert not isinstance(caught.value.__cause__, json.JSONDecodeError)


def test_an_ordinary_decode_error_keeps_its_message(tmp_path):
    """T-251: the new ValueError branch sits after JSONDecodeError's, so a plain
    syntax error still carries the decoder's own message."""
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ArtifactError) as caught:
        read_json(path)
    message = str(caught.value)
    assert message.startswith(f"malformed JSON in {path}: Expecting property name")
    assert "too many digits" not in message


@pytest.mark.parametrize(
    "text",
    ['{"n": ' + "1" * 5000 + "}", "[" * 100000, "{not json"],
    ids=["over-long-number", "deep", "broken"],
)
def test_loads_or_none_treats_every_unusable_text_alike(text):
    """T-253: the one shared "not usable JSON" list covers the over-long-integer
    ValueError, deep nesting and a syntax error the same way."""
    assert artifacts.loads_or_none(text) is None
    with pytest.raises(artifacts.NOT_JSON_ERRORS):
        json.loads(text)


def test_loads_or_none_parses_usable_text():
    assert artifacts.loads_or_none('{"n": 1}') == {"n": 1}


def test_failed_write_leaves_the_previous_content_intact(tmp_path):
    path = tmp_path / "a.json"
    write_json(path, {"keep": True})
    with pytest.raises(TypeError):
        write_json(path, {"bad": object()})
    assert read_json(path) == {"keep": True}


def test_failed_write_leaves_no_temp_files_behind(tmp_path):
    path = tmp_path / "a.json"
    write_json(path, {"keep": True})
    with pytest.raises(TypeError):
        write_json(path, {"bad": object()})
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.json"]


def test_write_json_temp_names_satisfy_is_temp_name(tmp_path, monkeypatch):
    """T-215: run-summary finds a stray temp through is_temp_name, so the name
    write_json really hands os.replace must satisfy it -- otherwise a code stage
    killed mid-write leaves a file nothing reports. Captured from a real write,
    not rebuilt from temp_affixes, so a change to write_json's naming is caught."""
    seen: list[str] = []
    real_replace = os.replace

    def spy(src, dst):
        seen.append(os.path.basename(src))
        real_replace(src, dst)

    monkeypatch.setattr(artifacts.os, "replace", spy)
    for name in ("02-scenarios.json", "manifest.json", "01-world-model.json"):
        write_json(tmp_path / name, {"v": 1})
    assert len(seen) == 3
    for tmp in seen:
        assert artifacts.is_temp_name(tmp), tmp


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (".02-scenarios.json.abc123.tmp", True),
        ("02-scenarios.json.tmp.43146.cb890a5abaf7", True),
        ("02-scenarios.json", False),
        (".gitignore", False),
        (".tmp", False),
        ("notes.tmp", False),
    ],
)
def test_is_temp_name_recognises_both_shapes(name, expected):
    assert artifacts.is_temp_name(name) is expected


def test_write_overwrites_in_place(tmp_path):
    path = tmp_path / "a.json"
    write_json(path, {"v": 1})
    write_json(path, {"v": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"v": 2}


@pytest.mark.parametrize(("umask", "mode"), [(0o022, 0o644), (0o077, 0o600)])
def test_a_written_file_gets_the_umask_mode_not_mkstemps_0600(tmp_path, umask, mode):
    """mkstemp creates 0600 and os.replace keeps it, so before the fix every artifact
    was owner-only and a verifier run as another user could not read expected.json.
    artifacts reads the umask once at import, so the write runs in a fresh
    interpreter that inherits the umask set here -- the only way to show a
    different umask yields a different mode without reloading the module."""
    path = tmp_path / "a.json"
    script = f"from rubrica.artifacts import write_json; write_json({str(path)!r}, {{'v': 1}})"
    previous = os.umask(umask)
    try:
        subprocess.run([sys.executable, "-c", script], check=True)
    finally:
        os.umask(previous)
    assert stat.S_IMODE(path.stat().st_mode) == mode
    # Same mode a plain open() gives a sibling under the same umask.
    previous = os.umask(umask)
    try:
        (tmp_path / "plain.txt").write_text("x")
    finally:
        os.umask(previous)
    assert stat.S_IMODE((tmp_path / "plain.txt").stat().st_mode) == mode


def test_append_decision_creates_then_appends(tmp_path):
    path = tmp_path / "decisions.md"
    append_decision(path, "round 1: continue")
    append_decision(path, "round 2: converged\n")
    assert path.read_text(encoding="utf-8") == "round 1: continue\nround 2: converged\n"


def test_a_failure_after_the_temp_file_exists_cleans_it_up(tmp_path, monkeypatch):
    path = tmp_path / "a.json"
    write_json(path, {"keep": True})

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        write_json(path, {"v": 2})

    assert read_json(path) == {"keep": True}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.json"]


def test_read_non_utf8_artifact_names_the_path(tmp_path):
    """Bytes that are not UTF-8 raise ArtifactError, exactly like unparseable JSON.

    Without this door UnicodeDecodeError escaped read_json. It is a ValueError,
    not an OSError, so nothing between here and cli.py's catch-all knew a path:
    `validate --stage triage-slices` over such a file exited 1 with an
    [internal] finding anchored on the *run root* whose advice was to run the
    very command that had just been run. Both directions were measured -- the
    same invocation now prints one [schema] line naming 00-slices.json.
    """
    path = tmp_path / "a.json"
    path.write_bytes(b"\xff\xfe\x00bogus")
    with pytest.raises(ArtifactError, match="not UTF-8 text"):
        read_json(path)
    # The path is in the message, which is the half that was missing: the layer
    # above turns str(exc) into the finding, so a message without the path
    # produces a finding that cannot be acted on.
    with pytest.raises(ArtifactError, match=re.escape(str(path))):
        read_json(path)


# read_json_or_none has two modes, and the split between them is the point: the
# default turns only ArtifactError into None, so a checker over a chmod-000 file
# still reaches cli.py and exits 2 instead of reporting it as absent; quiet=True
# turns any failure into None, because a report must say what it could not read
# rather than crash. Each test below pins one side of that split.

_BOTH_MODES = pytest.mark.parametrize("quiet", [False, True], ids=["default", "quiet"])

_running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0


@_BOTH_MODES
def test_read_json_or_none_returns_none_for_a_missing_file(tmp_path, quiet):
    assert artifacts.read_json_or_none(tmp_path / "absent.json", quiet=quiet) is None


@_BOTH_MODES
def test_read_json_or_none_returns_none_for_malformed_json(tmp_path, quiet):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    assert artifacts.read_json_or_none(path, quiet=quiet) is None


@_BOTH_MODES
def test_read_json_or_none_returns_none_for_bytes_that_are_not_utf_8(tmp_path, quiet):
    path = tmp_path / "binary.json"
    path.write_bytes(b"\xff\xfe\x00bogus")
    assert artifacts.read_json_or_none(path, quiet=quiet) is None


@_BOTH_MODES
def test_read_json_or_none_returns_the_contents_of_a_good_file(tmp_path, quiet):
    path = tmp_path / "good.json"
    write_json(path, {"a": [1, 2], "b": None})
    assert artifacts.read_json_or_none(path, quiet=quiet) == {"a": [1, 2], "b": None}


@pytest.fixture
def unreadable_file(tmp_path):
    if _running_as_root:
        pytest.skip("root reads a chmod-000 file, so it is not unreadable")
    path = tmp_path / "locked.json"
    write_json(path, {"a": 1})
    path.chmod(0)
    yield path
    path.chmod(0o644)  # so tmp_path cleanup can remove it


def test_read_json_or_none_lets_an_unreadable_file_raise_by_default(unreadable_file):
    """Treating a permission failure as absent is how a checker reports
    fabricated findings against the wrong artifact; it must reach cli.py."""
    with pytest.raises(PermissionError):
        artifacts.read_json_or_none(unreadable_file)


def test_read_json_or_none_returns_none_for_an_unreadable_file_when_quiet(unreadable_file):
    assert artifacts.read_json_or_none(unreadable_file, quiet=True) is None


@pytest.fixture
def fifo(tmp_path):
    """A FIFO at an artifact path, under a 20s SIGALRM guard.

    Measured before read_regular_text: read_json waited for good in read_text's
    open of a FIFO no process writes to. The alarm makes such a regression a
    failed test instead of a hung suite.
    """
    if not hasattr(os, "mkfifo") or not hasattr(signal, "SIGALRM"):
        pytest.skip("needs os.mkfifo and SIGALRM")
    path = tmp_path / "01-world-model.json"
    os.mkfifo(path)

    def hung(signum, frame):
        raise AssertionError(f"blocked reading the FIFO {path}")

    previous = signal.signal(signal.SIGALRM, hung)
    signal.alarm(20)
    try:
        yield path
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_read_json_names_a_fifo_as_not_a_regular_file(fifo):
    with pytest.raises(artifacts.NotRegularFile, match=re.escape(f"not a regular file: {fifo}")):
        artifacts.read_json(fifo)


@pytest.mark.parametrize("quiet", [False, True])
def test_read_json_or_none_raises_for_a_fifo_rather_than_reading_it_as_absent(fifo, quiet):
    """As None, a FIFO 01-world-model.json made check-refs exit 0 (measured)."""
    with pytest.raises(artifacts.NotRegularFile):
        artifacts.read_json_or_none(fifo, quiet=quiet)


def test_read_json_keeps_is_a_directory_error_for_a_directory(tmp_path):
    """Directories keep read_text's OSError, which callers already map to exit 2."""
    path = tmp_path / "01-world-model.json"
    path.mkdir()
    with pytest.raises(IsADirectoryError):
        artifacts.read_json(path)


def test_read_regular_text_translates_newlines_like_read_text(tmp_path):
    path = tmp_path / "a.json"
    path.write_bytes(b'{"a":\r\n "x\\ny"}')
    assert artifacts.read_json(path) == {"a": "x\ny"}
    assert artifacts.read_regular_text(path) == path.read_text(encoding="utf-8")
