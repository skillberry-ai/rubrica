"""refs.resolve_pointer's array-index rule, and what check-refs reports for a bad one.

RFC 6901 allows an array index of "0" or [1-9][0-9]* in ASCII, nothing else. The
old test was str.isdigit(), which is wrong both ways (the trap paths.py's
_ROUND_PART comment measures): U+00B2 passes isdigit() and int() then raises a
bare ValueError, which surfaced as an [internal] check-refs finding against the
run root; "01" and U+0663 pass both and silently resolved. The other
resolve_pointer tests live in test_refs_instance.py.

Codepoints are spelled out rather than pasted: U+0663 is right-to-left and
reorders the line around it in most editors.
"""

from __future__ import annotations

import json

import pytest

from rubrica import cli
from rubrica.refs import UNSET, resolve_pointer
from tests.toy import build_toy_run

SUPERSCRIPT_TWO = "²"
ARABIC_INDIC_ONE = "١"
FULLWIDTH_ONE = "１"

DOC = {"a": ["zero", "one", "two"]}


@pytest.mark.parametrize(
    "token",
    [SUPERSCRIPT_TWO, ARABIC_INDIC_ONE, FULLWIDTH_ONE, "01", "00", "-0", "+1", " 1", "1 "],
)
def test_a_token_that_is_not_an_rfc_6901_index_does_not_resolve(token):
    assert resolve_pointer(DOC, f"/a/{token}") is UNSET


@pytest.mark.parametrize(("token", "expected"), [("0", "zero"), ("1", "one"), ("2", "two")])
def test_a_canonical_ascii_index_still_resolves(token, expected):
    assert resolve_pointer(DOC, f"/a/{token}") == expected


def test_a_large_index_is_out_of_range_not_an_error():
    assert resolve_pointer({"a": list(range(12))}, "/a/10") == 10
    assert resolve_pointer({"a": list(range(12))}, "/a/12") is UNSET


@pytest.mark.parametrize("index", [SUPERSCRIPT_TWO, "00"])
def test_check_refs_names_the_claims_file_for_a_bad_locator_index(tmp_path, capsys, index):
    """A model-written locator with a bad index is a finding against its claims file.

    claims-0.1.json only asks `locator` for a non-empty string, so layer 1 admits
    both. Before the fix, the superscript crashed into an [internal] line against
    the run root, and "00" silently resolved to tools[0].
    """
    run = build_toy_run(tmp_path, upto="synthesise-interfaces")
    path = run.claims("api-json")
    document = json.loads(path.read_text(encoding="utf-8"))
    claim = next(c for c in document["claims"] if c["id"] == "clm-api-010")
    claim["evidence"][0]["locator"] = f"#/tools/{index}/input_schema"
    path.write_text(json.dumps(document), encoding="utf-8")

    code = cli.main(["check-refs", "--run", str(run.root)])
    out = capsys.readouterr().out
    lines = [line for line in out.splitlines() if line.strip()]

    assert code == 1
    assert "[internal]" not in out
    assert "Traceback" not in out
    hits = [line for line in lines if path.name in line and "resolves to nothing" in line]
    assert hits, out
    assert "clm-api-010" in hits[0]
