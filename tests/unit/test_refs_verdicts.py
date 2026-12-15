"""check-refs over a hand-edited gate-3 artifact (T-249).

Gate 3 invites a human to hand-edit a verdict and an instance's expected.json,
so a malformed one is an ordinary outcome, not a corruption. Each case below is
one such edit to a complete toy run, and before the fix each raised out of its
checker -- TypeError, AttributeError or KeyError -- which cli.py turned into a
single `[internal]` line against the run root, hiding every other finding.

The contract asserted: exit 1, a finding naming *the edited file*, no
`[internal]` line, no traceback on stderr, and a second finding planted in a
different file still printing, which is what proves check-refs carried on.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rubrica import cli
from rubrica.artifacts import read_json, write_json
from tests.toy import SIDS, build_toy_run

# The planted second finding lives in the last instance's verdict, a file none
# of the mutations below touches.
PLANTED_SID = SIDS[-1]


def plant_second_finding(run) -> Path:
    """A verdict filed under the wrong scenario id: an ordinary existing finding."""
    path = run.verdict(PLANTED_SID)
    verdict = read_json(path)
    verdict["scenario_id"] = "scn-not-this-one"
    write_json(path, verdict)
    return path


def run_check_refs(run, capsys) -> tuple[int, list[str], str]:
    code = cli.main(["check-refs", "--run", str(run.root)])
    captured = capsys.readouterr()
    return code, captured.out.strip().splitlines(), captured.err


def assert_named_and_carried_on(code, lines, err, edited: Path, planted: Path) -> None:
    assert code == 1, (code, lines, err)
    assert not any("[internal]" in line for line in lines), lines
    assert "Traceback" not in err, err
    assert any(str(edited) in line for line in lines), f"no finding names {edited}: {lines}"
    assert any(str(planted) in line for line in lines), f"planted finding lost: {lines}"


def _verdict_flags_null(run) -> Path:
    # flags is only read when the adversary's count disagrees with hop_depth,
    # so the count is moved off it -- otherwise the edit would never be read.
    path = run.verdict(SIDS[0])
    scenarios = read_json(run.scenarios)["scenarios"]
    hop_depth = next(s["hop_depth"] for s in scenarios if s["id"] == SIDS[0])
    verdict = read_json(path)
    verdict["flags"] = None
    verdict["minimum_tool_calls_found"] = hop_depth + 1
    write_json(path, verdict)
    return path


def _verdict_is_a_list(run) -> Path:
    path = run.verdict(SIDS[0])
    path.write_text(json.dumps([1]), encoding="utf-8")
    return path


def _expected_without(field: str):
    def mutate(run) -> Path:
        path = run.expected(SIDS[0])
        expected = read_json(path)
        del expected[field]
        write_json(path, expected)
        return path

    return mutate


MUTATIONS = {
    "verdict-flags-null": _verdict_flags_null,
    "verdict-is-list": _verdict_is_a_list,
    "expected-no-discriminating-fact": _expected_without("discriminating_fact"),
    "expected-no-scenario-id": _expected_without("scenario_id"),
}


@pytest.mark.parametrize("label", list(MUTATIONS))
def test_a_malformed_gate3_artifact_is_a_finding_naming_it(tmp_path, label, capsys):
    run = build_toy_run(tmp_path / "runs")
    edited = MUTATIONS[label](run)
    planted = plant_second_finding(run)
    code, lines, err = run_check_refs(run, capsys)
    assert_named_and_carried_on(code, lines, err, edited, planted)


def test_the_unedited_toy_run_is_clean(tmp_path, capsys):
    """The baseline the mutations are measured against: without this, a run
    that was already failing would satisfy every assertion above."""
    run = build_toy_run(tmp_path / "runs")
    code, lines, err = run_check_refs(run, capsys)
    assert code == 0, (lines, err)
