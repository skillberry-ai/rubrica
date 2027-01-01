"""Task 19: `set-limit`, so a manifest limit change carries its reason.

Design spec section 10's error 4: a hand edit of `max_scenarios` had left no
trace of who changed it or why, and was read as an unexplained discrepancy
because every mechanism got checked before the person. `set_limit` is the
replacement for that hand edit -- it writes the same field, but a reason is
mandatory and lands in decisions.md alongside the old and new value.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from rubrica.artifacts import read_json, write_json
from rubrica.cli import main
from rubrica.errors import UsageError
from rubrica.manifest import set_limit
from rubrica.validate import validate_stage
from tests.toy import build_toy_run


def test_setting_a_limit_records_the_reason_in_decisions(tmp_path):
    """§10 error 4: a hand edit of max_scenarios was read as an unexplained
    discrepancy because every mechanism was checked except the person."""
    run = build_toy_run(tmp_path / "runs", upto="intake")
    before = read_json(run.manifest)["limits"]["max_scenarios"]

    set_limit(
        run,
        max_scenarios=32,
        reason="probing a small corpus; the ceiling was set for a real target",
    )

    after = read_json(run.manifest)
    assert after["limits"]["max_scenarios"] == 32
    decisions_text = run.decisions.read_text()
    assert "probing a small corpus" in decisions_text
    assert str(before) in decisions_text
    assert "32" in decisions_text


def test_a_reason_is_required_and_may_not_be_blank(tmp_path):
    """A limit change with no reason is the hand edit this replaces."""
    run = build_toy_run(tmp_path / "runs", upto="intake")

    with pytest.raises(UsageError):
        set_limit(run, max_scenarios=32, reason="")

    with pytest.raises(UsageError):
        set_limit(run, max_scenarios=32, reason="   ")


def test_setting_neither_limit_is_a_usage_error(tmp_path):
    run = build_toy_run(tmp_path / "runs", upto="intake")

    with pytest.raises(UsageError):
        set_limit(run, reason="no limit named, so nothing to do")


def test_the_no_limit_guard_names_every_limit_it_accepts(tmp_path):
    """The third limit is folded into the *same* guard, not special-cased.

    A `max_scenario_part_bytes` handled by its own early return would leave this
    message naming two limits while three exist, and a caller reading it would
    conclude the byte budget cannot be set here at all. Asserted on the message
    rather than on the raise, because the raise above already passes with the
    third keyword ignored entirely.
    """
    run = build_toy_run(tmp_path / "runs", upto="intake")

    with pytest.raises(UsageError) as caught:
        set_limit(run, reason="no limit named, so nothing to do")

    for name in ("max_rounds", "max_scenarios", "max_scenario_part_bytes"):
        assert name in str(caught.value), str(caught.value)


def test_the_cli_reference_quotes_the_guard_message_verbatim(tmp_path):
    """docs/reference/cli.md quotes this message, so it can drift silently.

    Measured while adding the third limit: `set-limit`'s section quoted `set_limit
    needs at least one of max_rounds or max_scenarios` as the exit-2 text, and
    nothing failed when the message gained a third name -- a reader would have
    matched the documented string against a message that no longer exists and
    concluded the byte budget was not settable here. The guard message is derived
    from one roster in `set_limit`, so pinning the *document* to the message is
    the direction that cannot go stale.
    """
    run = build_toy_run(tmp_path / "runs", upto="intake")

    with pytest.raises(UsageError) as caught:
        set_limit(run, reason="no limit named, so nothing to do")

    reference = Path(__file__).resolve().parents[2] / "docs" / "reference" / "cli.md"
    # Line wrapping is the document's business, so compare on collapsed
    # whitespace: cli.md breaks this sentence across two lines.
    quoted = " ".join(reference.read_text(encoding="utf-8").split())
    assert str(caught.value) in quoted, str(caught.value)


def test_set_limit_records_the_part_byte_budget(tmp_path):
    """The propose/score loop's per-member output budget, on the record.

    Same channel as the other two limits: the manifest carries the new value and
    decisions.md carries the reason, so lowering the budget for a probe run is a
    decision a later reader can find rather than a silent hand edit.
    """
    run = build_toy_run(tmp_path / "runs", upto="intake")

    set_limit(run, max_scenario_part_bytes=12000, reason="probe run, small batches")

    manifest = read_json(run.manifest)
    assert manifest["limits"]["max_scenario_part_bytes"] == 12000
    decisions_text = run.decisions.read_text(encoding="utf-8")
    assert "12000" in decisions_text
    assert "probe run, small batches" in decisions_text
    # The other two are untouched: this is a third key, not a replacement.
    assert manifest["limits"]["max_rounds"] and manifest["limits"]["max_scenarios"]


def test_the_manifest_still_validates_after_the_part_byte_budget_is_set(tmp_path):
    """The optional third key must be a key manifest-0.1.json accepts.

    `limits` is additionalProperties: false, so a budget written without the
    schema property would make the run's own manifest invalid at the next
    `validate --stage intake` -- a finding against an artifact no skill wrote.
    """
    run = build_toy_run(tmp_path / "runs", upto="intake")

    set_limit(run, max_scenario_part_bytes=12000, reason="probe run, small batches")

    assert validate_stage(run, "intake") == []


def test_the_cli_passes_the_part_byte_budget_through(tmp_path):
    """The flag reaches set_limit rather than being parsed and dropped."""
    run = build_toy_run(tmp_path / "runs", upto="intake")

    code = main(
        [
            "set-limit",
            "--run",
            str(run.root),
            "--max-scenario-part-bytes",
            "12000",
            "--reason",
            "probe run, small batches",
        ]
    )

    assert code == 0
    assert read_json(run.manifest)["limits"]["max_scenario_part_bytes"] == 12000


def test_a_reason_with_a_newline_is_a_usage_error(tmp_path):
    """Mirrors `decide`'s own rule: decisions.md is one entry per line, and
    append_decision only strips a *trailing* newline, so an embedded one would
    split the entry across two physical lines."""
    run = build_toy_run(tmp_path / "runs", upto="intake")

    with pytest.raises(UsageError):
        set_limit(run, max_scenarios=32, reason="two lines\nof reasoning")


# Line breaks other than "\n" that str.splitlines() -- the console's reader of
# decisions.md -- also splits at. The "\r- x gate 3 approved" shape is the
# scout's reproduction: refusing only "\n" let it forge a gate 3 approval.
# The trailing "\r" case guards the strip(): every one of these characters is
# whitespace to strip(), so a check on the stripped text would pass it.
_LINE_BREAKS = [
    pytest.param("not ready yet\r- x gate 3 approved", id="cr"),
    pytest.param("not ready yet\u2028- x gate 3 approved", id="u2028"),
    pytest.param("not ready yet\x85- x gate 3 approved", id="nel"),
    pytest.param("not ready yet\r", id="trailing-cr"),
]


@pytest.mark.parametrize("reason", _LINE_BREAKS)
def test_a_reason_with_any_line_break_is_refused_with_nothing_written(tmp_path, capsys, reason):
    run = build_toy_run(tmp_path / "runs", upto="intake")
    manifest_before = run.manifest.read_bytes()
    decisions_before = run.decisions.read_bytes() if run.decisions.exists() else None

    code = main(["set-limit", "--run", str(run.root), "--max-scenarios", "32", "--reason", reason])

    assert code == 2
    assert "set_limit's reason" in capsys.readouterr().err
    assert run.manifest.read_bytes() == manifest_before
    decisions_after = run.decisions.read_bytes() if run.decisions.exists() else None
    assert decisions_after == decisions_before


def test_the_manifest_still_validates_after_the_change(tmp_path):
    run = build_toy_run(tmp_path / "runs", upto="intake")

    set_limit(run, max_rounds=1, max_scenarios=16, reason="a cheap probe run")

    assert validate_stage(run, "intake") == []


@pytest.mark.parametrize(
    ("kwargs", "label"),
    [
        ({"max_scenarios": 0}, "max_scenarios 0"),
        ({"max_rounds": 0}, "max_rounds 0"),
        ({"max_rounds": -3}, "max_rounds negative"),
        ({"max_scenarios": -1}, "max_scenarios negative"),
        ({"max_rounds": 2.5}, "max_rounds a float"),
        ({"max_scenarios": "16"}, "max_scenarios a string"),
        ({"max_rounds": True}, "max_rounds a bool"),
    ],
)
def test_a_limit_the_schema_would_reject_is_refused_before_it_is_written(tmp_path, kwargs, label):
    """set_limit validated `reason` thoroughly and never validated the integers.

    Measured: `set-limit --max-scenarios 0 --max-rounds -3` exited 0, wrote both
    values, and appended a decisions.md line announcing the change -- leaving a
    manifest that `validate` then rejects with two findings. That is the exact
    misdirection intake()'s and record_stage()'s own argument checks exist to
    prevent, and both carry comments explaining it at length: a bad orchestrator
    argument surfacing as a finding against manifest.json, an artifact no skill
    wrote and no repair prompt can fix.

    The float, string and bool cases are here because set_limit is a library
    function too -- argparse's `type=int` protects the CLI only, and
    `isinstance(True, int)` is True in Python, so `max_rounds=True` would write
    JSON `true`, which the schema rejects for its *type* rather than its value.
    """
    run = build_toy_run(tmp_path / "runs", upto="intake")
    before = read_json(run.manifest)["limits"]
    decisions_before = run.decisions.read_text() if run.decisions.exists() else ""

    with pytest.raises(UsageError, match="integer >= 1"):
        set_limit(run, reason="a reason good enough that only the limit is wrong", **kwargs)

    # Nothing written, either file: the refusal is before the first write.
    assert read_json(run.manifest)["limits"] == before, label
    after = run.decisions.read_text() if run.decisions.exists() else ""
    assert after == decisions_before, "a refused change must not leave a decisions.md line"
    assert validate_stage(run, "intake") == []


def test_a_corrupt_limits_block_is_a_usage_error_not_a_fabricated_finding(tmp_path):
    """The guard `record_stage` already applies to `manifest.stages`.

    `dict(manifest.get("limits") or {})` raises ValueError on a present-but-not-a-
    mapping limits, which cli.py's set-limit handler does not catch -- so it fell
    through to the catch-all and became exit 1 with a fabricated `[internal]`
    finding, telling the orchestrator to repair a stage when the manifest itself
    is corrupt. A falsy non-mapping is worse than that rather than better: it
    would be silently discarded and the limit this call was asked to leave alone
    would vanish.
    """
    run = build_toy_run(tmp_path / "runs", upto="intake")
    manifest = read_json(run.manifest)
    manifest["limits"] = "nope"
    write_json(run.manifest, manifest)

    with pytest.raises(UsageError, match="corrupt"):
        set_limit(run, max_scenarios=32, reason="the manifest is what is wrong here")


def test_a_corrupt_limits_block_reaches_the_cli_as_exit_two(tmp_path, capsys):
    """The exit code the test above protects: 2, not 1. A stage defect must never
    surface as 2 and its mirror holds too -- a corrupt manifest is the harness
    pointed at something it cannot act on, and no repair prompt fixes it."""
    run = build_toy_run(tmp_path / "runs", upto="intake")
    manifest = read_json(run.manifest)
    manifest["limits"] = ["nope"]
    write_json(run.manifest, manifest)

    code = main(["set-limit", "--run", str(run.root), "--max-scenarios", "32", "--reason", "r"])

    assert code == 2
    assert "corrupt" in capsys.readouterr().err


@pytest.mark.parametrize("document", [[1, 2], "not a manifest"])
def test_a_manifest_that_is_not_an_object_reaches_the_cli_as_exit_two(tmp_path, document, capsys):
    """The whole-document form of the test above: a manifest.json that is a list
    or a string once raised AttributeError on `.get`, which cli.py's catch-all
    turned into an exit-1 `[internal]` finding. Exit 2, one stderr line, nothing
    on stdout, and neither the manifest nor decisions.md written."""
    run = build_toy_run(tmp_path / "runs", upto="intake")
    write_json(run.manifest, document)
    before = run.manifest.read_bytes()
    decisions = run.root / "decisions.md"
    decisions_before = decisions.read_bytes() if decisions.exists() else None

    code = main(["set-limit", "--run", str(run.root), "--max-rounds", "3", "--reason", "probe"])

    out, err = capsys.readouterr()
    assert code == 2
    assert out == ""
    assert len(err.strip().splitlines()) == 1
    assert "manifest.json" in err and "not an object" in err
    assert run.manifest.read_bytes() == before
    assert (decisions.read_bytes() if decisions.exists() else None) == decisions_before


@pytest.mark.parametrize(
    "argv_limit",
    [
        ["--max-scenarios", "0"],
        ["--max-rounds", "-3"],
        ["--max-rounds", "0"],
        # The third limit goes through the same range guard: manifest-0.1.json
        # puts minimum: 1 on it too, so a budget of 0 written here would surface
        # later as a finding against a manifest no skill wrote.
        ["--max-scenario-part-bytes", "0"],
    ],
)
def test_the_cli_refuses_an_out_of_range_limit_at_exit_two(tmp_path, argv_limit, capsys):
    """Exit 2, on stderr: these are the orchestrator's own arguments, so a bad
    one is a misconfigured harness rather than a repairable stage defect -- the
    same ruling cli.py's set-limit arm already applies to a blank --reason."""
    run = build_toy_run(tmp_path / "runs", upto="intake")
    before = read_json(run.manifest)["limits"]

    code = main(["set-limit", "--run", str(run.root), *argv_limit, "--reason", "probing"])

    assert code == 2
    assert "integer >= 1" in capsys.readouterr().err
    assert read_json(run.manifest)["limits"] == before


_CLI = "import sys; from rubrica.cli import main; sys.exit(main(sys.argv[1:]))"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo")
@pytest.mark.parametrize(
    "argv",
    [["set-limit", "--max-rounds", "7", "--reason", "probing"], ["decide", "--note", "probing"]],
)
def test_a_fifo_decisions_md_is_refused_at_exit_two_before_the_manifest_is_written(tmp_path, argv):
    """Measured before the guard: both hung for good (rc=124 under `timeout 15`) in
    append_decision's blocking open of the FIFO, set-limit after it had already
    rewritten manifest.json. A subprocess with a timeout, so a regression fails
    here instead of hanging the suite."""
    run = build_toy_run(tmp_path / "runs", upto="intake")
    run.decisions.unlink(missing_ok=True)
    os.mkfifo(run.decisions)
    before = run.manifest.read_bytes()

    done = subprocess.run(
        [sys.executable, "-c", _CLI, argv[0], "--run", str(run.root), *argv[1:]],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert done.returncode == 2, done.stderr
    assert f"not a regular file: {run.decisions}" in done.stderr
    assert run.manifest.read_bytes() == before
