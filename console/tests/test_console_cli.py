"""The console's entry point: exit codes when the parser itself cannot be built."""

from __future__ import annotations

import pytest
from rubrica_console.cli import main


@pytest.mark.parametrize("make_dir", [True, False], ids=["empty", "missing"])
def test_bad_schema_dir_exits_2_with_one_line(tmp_path, monkeypatch, capsys, make_dir):
    # --effort's choices come from the manifest schema, so a schema dir with no
    # manifest schema in it breaks the parser before any argument is read.
    schema_dir = tmp_path / "schema"
    if make_dir:
        schema_dir.mkdir()
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(schema_dir))
    code = main(["--runs-dir", str(tmp_path)])
    out, err = capsys.readouterr()
    assert code == 2
    assert out == ""
    lines = err.splitlines()
    assert len(lines) == 1, err
    assert lines[0].startswith("error: cannot build the command-line parser: ")
    assert "RUBRICA_SCHEMA_DIR" in lines[0]
    assert "Traceback" not in err


def _allow_hosts_main_passes(monkeypatch, argv):
    """What `main` hands make_server as `allow_hosts`, captured before anything binds."""
    from rubrica_console import cli

    picked = []

    def fake_make_server(console, host, port, **kwargs):
        picked.append(kwargs.get("allow_hosts"))
        raise ValueError("stop here")

    monkeypatch.setattr(cli.server, "make_server", fake_make_server)
    assert main(argv) == 2
    return picked[0]


def test_allow_host_is_repeatable(tmp_path, monkeypatch, capsys):
    argv = ["--runs-dir", str(tmp_path), "--lab", str(tmp_path / "lab"), "--port", "0"]
    argv += ["--host", "0.0.0.0", "--allow-host", "box.ts.net", "--allow-host", "Other.LAN"]
    assert _allow_hosts_main_passes(monkeypatch, argv) == ["box.ts.net", "other.lan"]


@pytest.mark.parametrize("bad", ["", "http://box", "box/x", "box:8765"])
def test_a_bad_allow_host_is_a_usage_error_before_the_console_starts(
    tmp_path, monkeypatch, capsys, bad
):
    from rubrica_console import cli

    def never(*args, **kwargs):
        raise AssertionError("the console was built despite a bad --allow-host")

    monkeypatch.setattr(cli.jobs, "Console", never)
    code = main(["--runs-dir", str(tmp_path), "--port", "0", "--allow-host", bad])
    out, err = capsys.readouterr()
    assert code == 2
    assert out == ""
    assert err.startswith("error: ") and "--allow-host" in err
