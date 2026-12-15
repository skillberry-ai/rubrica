"""A coverage pct too large for a float is a finding, not an [internal] line (T-249).

JSON integers are unbounded, so `"pct": 10**400` parses to an int that
`float()` cannot hold. Before the guard, _check_matrix_arithmetic raised
OverflowError and check-refs printed one `[internal]` line against the run root.
"""

from __future__ import annotations

import json

from rubrica.artifacts import read_json
from tests.toy import build_toy_run
from tests.unit.test_refs_verdicts import (
    assert_named_and_carried_on,
    plant_second_finding,
    run_check_refs,
)


def test_a_pct_too_large_for_a_float_is_a_finding_at_its_pointer(tmp_path, capsys):
    run = build_toy_run(tmp_path / "runs")
    path = run.coverage_latest
    coverage = read_json(path)
    coverage["capability_matrix"]["pct"] = 10**400
    # json.dumps writes the int as a 401-digit integer literal, which is the
    # hand-edit being modelled.
    path.write_text(json.dumps(coverage), encoding="utf-8")
    planted = plant_second_finding(run)

    code, lines, err = run_check_refs(run, capsys)
    assert_named_and_carried_on(code, lines, err, path, planted)
    pct_lines = [line for line in lines if str(path) in line]
    assert any("/capability_matrix/pct" in line for line in pct_lines), pct_lines
