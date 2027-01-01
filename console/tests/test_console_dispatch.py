"""`read_progress` on odd dispatch logs: it is called from the job monitor and the
status poll with no try/except around it, so an exception here stops a member's
monitor or turns the poll into a 500. Every malformed line must be skipped."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from rubrica_console import dispatch, jobs
from rubrica_console.dispatch import env_for, read_progress

from rubrica.artifacts import canonical_bytes

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dispatch-stage.sh"


def _write(tmp_path, *lines):
    log = tmp_path / "dispatch.log"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return log


def _assistant(message):
    return json.dumps({"type": "assistant", "message": message})


def test_normal_cost_line_is_read(tmp_path):
    progress = read_progress(_write(tmp_path, "cost $0.42 over 3 turns, ceiling 5"))
    assert progress.cost == pytest.approx(0.42)
    assert progress.turns == 3
    assert progress.finished is True


# jq 1.7.1 (measured) prints 0.0000001 as `1E-7`, and dispatch-stage.sh puts jq's
# text straight into the cost line, so a tiny spend reaches the log in that form.
@pytest.mark.parametrize(
    ("text", "value"),
    [("1E-7", 1e-7), ("1e-05", 1e-5), ("1.5E-8", 1.5e-8), ("2E+3", 2e3)],
)
def test_scientific_notation_cost_is_read(tmp_path, text, value):
    progress = read_progress(_write(tmp_path, f"cost ${text} over 2 turns, ceiling 5"))
    assert progress.cost == pytest.approx(value)
    assert progress.turns == 2
    assert progress.finished is True


@pytest.mark.parametrize("text", [".", "..", "1.2.3"])
def test_unparseable_cost_line_is_skipped(tmp_path, text):
    progress = read_progress(_write(tmp_path, f"cost ${text} over 3 turns"))
    assert progress.cost is None
    assert progress.finished is False


def _result(cost_text):
    return '{"type": "result", "total_cost_usd": ' + cost_text + "}"


# A 401-digit int raised OverflowError in float() and killed the watcher thread,
# NaN was saved and then made the job vanish on reload, and `true` counted as $1.
@pytest.mark.parametrize("cost_text", ["9" * 401, "NaN", "Infinity", "-Infinity", "true"])
def test_unusable_result_cost_is_skipped(tmp_path, cost_text):
    progress = read_progress(_write(tmp_path, _result(cost_text)))
    assert progress.cost is None


def test_infinite_cost_line_still_finishes_without_a_cost(tmp_path):
    progress = read_progress(_write(tmp_path, "cost $1e999 over 3 turns"))
    assert progress.cost is None
    assert progress.finished is True
    assert progress.turns == 3


def test_member_refreshed_from_a_nan_log_saves_and_reloads(tmp_path):
    member = jobs.Member(id="extract:a", log=str(_write(tmp_path, _result("NaN"))))
    jobs.Console._refresh(None, member)  # type: ignore[arg-type]  # never touches self
    job = jobs.Job(id="j-1", run="r", step="extract", title="Extract", kind="prompt")
    job.members[member.id] = member
    reloaded = jobs.Job.from_dict(json.loads(canonical_bytes(job.as_dict())))
    assert reloaded.members[member.id].cost is None


def test_assistant_message_that_is_a_list_is_skipped(tmp_path):
    progress = read_progress(_write(tmp_path, _assistant([{"type": "text"}])))
    assert progress.turns == 1
    assert progress.last == ""


def test_tool_use_input_that_is_a_list_is_skipped(tmp_path):
    block = {"type": "tool_use", "name": "Bash", "input": ["ls"]}
    progress = read_progress(_write(tmp_path, _assistant({"content": [block]})))
    assert progress.turns == 1
    assert progress.last == "Bash"


def test_tool_use_with_dict_input_names_the_tool_and_target(tmp_path):
    block = {"type": "tool_use", "name": "Read", "input": {"file_path": "/x/y.json"}}
    progress = read_progress(_write(tmp_path, _assistant({"content": [block]})))
    assert progress.last == "Read /x/y.json"


def test_missing_log_gives_empty_progress(tmp_path):
    progress = read_progress(tmp_path / "absent.log")
    assert progress.turns == 0
    assert progress.cost is None
    assert progress.finished is False


def test_log_that_is_a_directory_gives_empty_progress(tmp_path):
    # A path that exists but cannot be read as a file: the same OSError branch an
    # unreadable (chmod 000) file takes, without depending on not running as root.
    progress = read_progress(tmp_path)
    assert progress.turns == 0
    assert progress.cost is None
    assert progress.finished is False


_NEWLY_CLEARED = (
    "RUBRICA_TIMEOUT",
    "RUBRICA_PRINT_SETTINGS",
    "RUBRICA_PRINT_TRANSCRIPT",
    "RUBRICA_NO_SANDBOX",
)


def _env(tmp_path):
    return env_for(credentials={}, lab=tmp_path / "lab", model="sonnet", effort="medium")


@pytest.mark.parametrize("name", _NEWLY_CLEARED)
def test_leftover_dispatch_setting_from_the_shell_does_not_reach_the_dispatch(
    tmp_path, monkeypatch, name
):
    # A leftover export in the server's shell would otherwise kill (TIMEOUT), fake
    # (PRINT_*) or unsandbox (NO_SANDBOX) every dispatch the console starts.
    monkeypatch.setenv(name, "1")
    assert name not in _env(tmp_path)


def test_deliberately_inherited_settings_still_reach_the_dispatch(tmp_path, monkeypatch):
    for name in dispatch.INHERITED_SETTINGS:
        monkeypatch.setenv(name, "kept")
    env = _env(tmp_path)
    for name in dispatch.INHERITED_SETTINGS:
        assert env.get(name) == "kept"


def _header_settings(text):
    # The names documented under "# Environment:" in the script header, one per
    # "#   RUBRICA_NAME" line; the header ends at the first non-comment line.
    header = text.split("\nset -euo pipefail", 1)[0]
    return set(re.findall(r"^#   (RUBRICA_[A-Z_]+)", header, flags=re.MULTILINE))


def _unaccounted(text):
    known = (
        set(dispatch.CLEARED_SETTINGS)
        | set(dispatch.INHERITED_SETTINGS)
        | set(dispatch.SET_SETTINGS)
    )
    return sorted(_header_settings(text) - known)


def test_every_setting_the_dispatch_script_documents_is_accounted_for():
    # A setting added to dispatch-stage.sh's header must be put in one of the
    # three tuples in dispatch.py, or a leftover export of it reaches every
    # console dispatch unexamined.
    text = _SCRIPT.read_text(encoding="utf-8")
    assert len(_header_settings(text)) >= 10, "header parse found too few names"
    assert _unaccounted(text) == []


def test_header_parity_check_catches_a_new_setting():
    # Measured once in the red direction: a header line naming an unknown setting
    # must be reported, or the parity test above is vacuous.
    text = _SCRIPT.read_text(encoding="utf-8").replace(
        "#   RUBRICA_LAB ", "#   RUBRICA_FAKE     a setting no tuple knows\n#   RUBRICA_LAB ", 1
    )
    assert _unaccounted(text) == ["RUBRICA_FAKE"]
