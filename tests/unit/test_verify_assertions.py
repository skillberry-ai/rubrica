"""The generic verifier's transcript parsing and assertion scoring.

Imports the tracked original that emit copies verbatim, so the tested file and
the executed file cannot differ.
"""

from __future__ import annotations

import json

import pytest

from rubrica.suite.verify import (
    CONTRACT,
    _char,
    _delimited,
    _inside_longer_number,
    _sign_at,
    call_matches,
    main,
    parse_transcript,
    score_assertions,
    values_equal,
)


def _transcript(*events) -> str:
    return "\n".join(json.dumps(e) for e in events)


def _tool_use(name, args):
    return {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "name": name, "input": args}]},
    }


def _result(text, *, subtype="success", is_error=False):
    return {"type": "result", "subtype": subtype, "is_error": is_error, "result": text}


# -- parse_transcript --------------------------------------------------------


def test_a_transcript_yields_its_calls_answer_and_success_flag():
    text = _transcript(
        _tool_use("query_aap2", {"action": "find_jobs", "controller": "prod0"}),
        _result("Job 90420 failed."),
    )
    calls, answer, ok, _ = parse_transcript(text)
    assert calls == [("query_aap2", {"action": "find_jobs", "controller": "prod0"})]
    assert answer == "Job 90420 failed."
    assert ok is True


def test_a_malformed_line_is_skipped_rather_than_fatal():
    """A truncated transcript must still score; crashing would report a broken agent."""
    text = "not json\n{\n" + _transcript(_result("done"))
    calls, answer, ok, _ = parse_transcript(text)
    assert calls == []
    assert answer == "done"


def test_an_error_result_is_not_ok():
    _, _, ok, _ = parse_transcript(_transcript(_result("boom", subtype="error", is_error=True)))
    assert ok is False


def test_the_last_result_event_wins():
    text = _transcript(_result("first"), _result("second"))
    _, answer, _, _ = parse_transcript(text)
    assert answer == "second"


def test_a_tool_use_with_no_input_yields_empty_args():
    text = _transcript(
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "query_aap2"}]},
        }
    )
    calls, _, _, _ = parse_transcript(text)
    assert calls == [("query_aap2", {})]


def test_an_empty_transcript_yields_no_answer_and_not_ok():
    calls, answer, ok, _ = parse_transcript("")
    assert (calls, answer, ok) == ([], "", False)


# -- values_equal and call_matches ------------------------------------------


@pytest.mark.parametrize(
    ("want", "got", "expected"),
    [
        (90420, 90420, True),
        (90420, "90420", True),
        ("90420", 90420, True),
        (90420.0, 90420, True),
        (True, 1, False),
        (1, True, False),
        (True, True, True),
        ("prod0", "prod0", True),
        ("prod0", "prod1", False),
    ],
)
def test_values_equal_compares_numbers_numerically_and_bools_strictly(want, got, expected):
    """An agent serialising job_id as a string still chose the right job; but
    failed_only=true and failed_only=1 are different intents."""
    assert values_equal(want, got) is expected


@pytest.mark.parametrize(
    ("want", "got", "expected"),
    [
        # Neighbouring 64-bit ids that float() collapses into one value.
        (1234567890123456789, 1234567890123456790, False),
        (9007199254740993, 9007199254740992, False),
        ("1234567890123456789", 1234567890123456700, False),
        ("9007199254740993", 9007199254740992, False),
        (1234567890123456789, "1234567890123456789", True),
        ("12345678901234567890.0", 12345678901234567890, True),
        # The cross-type rule that must survive the exact comparison.
        (1, 1.0, True),
        ("7", 7, True),
        ("1.5", 1.5, True),
        # float() accepts these; a JSON number never would.
        ("1_000", "1000", False),
        ("1_000", 1000, False),
        (" 7", 7, False),
        ("inf", float("inf"), False),
        ("007", 7, False),
        ("1e3", 1000, True),
        ("0.1", 0.1, True),
        # Past a float's range: these once all became inf and matched.
        ("1e500", "2e500", False),
        ("1e401", "9e999", False),
        ("1e999999", "2e999999", False),
        (10**500, "1e500", True),
        ("1e500", "1e500", True),
    ],
)
def test_values_equal_compares_whole_numbers_exactly(want, got, expected):
    """Above 2**53 a float cannot hold every integer, so comparing through
    float() made an agent that fetched the wrong record pass tool_called."""
    assert values_equal(want, got) is expected


_HUGE_EXPONENTS = ["1e9999999999999999999", "1e-9999999999999999999", "0e999999999999999999999"]


@pytest.mark.parametrize("huge", _HUGE_EXPONENTS)
@pytest.mark.parametrize("number", [0, 1, 0.0, 1.5, float("inf"), "0", "1", "1e3"])
def test_a_string_decimal_cannot_hold_is_not_a_number(huge, number):
    """Decimal raises InvalidOperation on these, and the string comes from the
    agent's transcript, so it once crashed the scorer. It is compared as text:
    it never equals a number, in either argument position."""
    assert values_equal(huge, number) is False
    assert values_equal(number, huge) is False


def test_a_string_decimal_cannot_hold_still_equals_itself_as_text():
    assert values_equal("1e9999999999999999999", "1e9999999999999999999") is True
    # Not via float: both would be inf, and two different strings would match.
    assert values_equal("1e9999999999999999999", "2e9999999999999999999") is False


def test_a_huge_exponent_is_compared_without_building_its_digits():
    """A billion-digit number must not be built to compare it with 1."""
    import time

    start = time.monotonic()
    assert values_equal("1e999999999", 1) is False
    assert values_equal(1, "1e999999999") is False
    assert time.monotonic() - start < 1.0


def test_a_call_naming_a_neighbouring_large_id_does_not_match():
    spec = {"tool": "get_order", "args": {"order_id": 9007199254740993}}
    assert not call_matches(spec, ("get_order", {"order_id": 9007199254740992}))
    assert call_matches(spec, ("get_order", {"order_id": "9007199254740993"}))


def test_a_call_matches_on_an_argument_subset():
    call = ("query_aap2", {"action": "find_jobs", "controller": "prod0", "max_results": 50})
    assert call_matches({"tool": "query_aap2", "args": {"action": "find_jobs"}}, call)


def test_a_call_with_a_missing_required_argument_does_not_match():
    call = ("query_aap2", {"action": "find_jobs"})
    assert not call_matches({"tool": "query_aap2", "args": {"controller": "prod0"}}, call)


def test_a_call_with_the_wrong_tool_name_does_not_match():
    assert not call_matches({"tool": "other", "args": {}}, ("query_aap2", {}))


def test_a_spec_with_no_args_matches_any_call_to_that_tool():
    assert call_matches({"tool": "query_aap2"}, ("query_aap2", {"action": "anything"}))


# -- score_assertions -------------------------------------------------------


def _assertion(kind, **over):
    base = {"id": "a0", "kind": kind, "value": "90420", "rationale": "because"}
    base.update(over)
    return base


def test_every_assertion_satisfied_scores_one():
    calls = [("query_aap2", {"action": "find_jobs"})]
    assertions = [
        _assertion("answer_contains", value="90420"),
        _assertion("answer_excludes", id="a1", value="DNS"),
        _assertion("value_equals", id="a2", value="90420", target="job_id"),
        _assertion("tool_called", id="a3", tool="query_aap2", args={"action": "find_jobs"}),
        _assertion("tool_not_called", id="a4", tool="query_aap2", args={"action": "delete_job"}),
    ]
    score, detail = score_assertions("Job 90420 failed on prod0.", calls, assertions)
    assert score == 1.0
    assert detail["failed"] == []
    assert detail["total"] == 5


def test_answer_contains_is_case_insensitive():
    assertions = [_assertion("answer_contains", value="failed")]
    score, _ = score_assertions("job 90420 FAILED", [], assertions)
    assert score == 1.0


def test_answer_excludes_is_violated_by_a_case_variant():
    """Case-insensitivity makes an exclusion stricter, which is the right direction."""
    assertions = [_assertion("answer_excludes", value="DNS")]
    score, detail = score_assertions("caused by dns", [], assertions)
    assert score == 0.0
    assert [f["id"] for f in detail["failed"]] == ["a0"]


def test_value_equals_is_not_satisfied_by_a_longer_number():
    score, _ = score_assertions("job 13 failed", [], [_assertion("value_equals", value="3")])
    assert score == 0.0


def test_value_equals_is_satisfied_at_a_punctuation_boundary():
    score, _ = score_assertions("the count was 3.", [], [_assertion("value_equals", value="3")])
    assert score == 1.0


def test_value_equals_is_satisfied_at_the_end_of_the_answer():
    score, _ = score_assertions("the count was 3", [], [_assertion("value_equals", value="3")])
    assert score == 1.0


# The whole value_equals rule, one row per decision: (answer, value, expected).
# This check has changed four times (T-254, T-255, T-259, T-260), and each
# change was at risk of quietly flipping an earlier ruling. Every case those
# changes pinned lives here with its result, so a fifth change that flips one
# goes red on the row that records the decision rather than nowhere.
VALUE_EQUALS_RULE = [
    # T-254: a wrong number that contains the right digits used to satisfy
    # value_equals, because ".", "," and "-" are not alphanumeric and so
    # counted as boundaries.
    ("job 13 failed", "3", False),
    ("there were 1,300 failed jobs", "300", False),
    ("the rate was 3.5 per hour", "3", False),
    ("job 90420.7 failed", "90420", False),
    ("balance is -40", "40", False),
    ("300.5", "300", False),
    ("the rate was 13.5", "3.5", False),
    ("rate 3.55", "3.5", False),
    # A version string is not one readable number, so neither part credits.
    ("version 1.2.3 released", "2", False),
    ("version 1.2.3 released", "3", False),
    # A number followed by a letter is not delimited.
    ("3.0x", "3", False),
    ("the count was 3.", "3", True),
    ("the count was 3", "3", True),
    ("the count is 3.", "3", True),
    ("3, 4 and 5", "3", True),
    ("job 3 failed", "3", True),
    ("the rate was 3.5", "3.5", True),
    ("balance is -40", "-40", True),
    ("there were 1,300 jobs", "1,300", True),
    ("Your order 42 shipped", "42", True),
    # T-255: a longer number with the same value counts, as it does for a tool
    # argument (values_equal). T-254 rejected these.
    ("The total is 300.00", "300", True),
    ("It costs $1,300.00", "1,300", True),
    ("3.0 jobs", "3", True),
    ("+40 degrees", "40", True),
    # "Same value counts" also credits a version written "2.0" for 2. T-254
    # listed this as a near miss; under the by-value rule it is a match.
    ("version 2.0 released", "2", True),
    # A "," followed by other than exactly three digits is a list, not a
    # thousands separator, so each item stands alone. "12,1,300" for "1,300"
    # was a near miss under T-254.
    ("jobs 3,4,5", "3", True),
    ("count: 3.", "3", True),
    ("12,1,300", "1,300", True),
    # T-259: every number token is compared by value, so a match that a
    # substring search would cut short at a digit still counts. T-255 found
    # "3.5" inside "3.50", saw the "0" and never compared the whole number.
    ("price $3.50", "3.5", True),
    ("total 12.50 EUR", "12.5", True),
    ("total 1.00", "1.0", True),
    ("price 2.0", "2.00", True),
    # T-259: a digit from another script is still a digit, so "3.٥" and
    # "3.５" are one number written oddly, never a 3 and a full stop. T-255's
    # ASCII-only token read the "." as punctuation and credited 3.
    ("rate 3.٥ per hour", "3", False),
    ("rate 3.５ per hour", "3", False),
    ("rate ٣3 per hour", "3", False),
    ("job13 failed", "13", False),
    # Ids and names keep the plain alphanumeric boundary.
    ("job-42 failed", "42", True),
    ("the host is prod0.", "prod0", True),
    ("ran job-42.", "job-42", True),
    # T-260: a zero-padded id, zip code or PIN is not a number on either side,
    # the way a tool argument "007" is not 7. T-259 read "0042" as 42 and
    # credited each of the False rows below. As a value it must appear exactly.
    ("zip 02134", "02134", True),
    ("Use pin 0000", "0000", True),
    ("Your order 0042 shipped", "0042", True),
    ("Your order 42 shipped", "0042", False),
    ("Your order 0042 shipped", "42", False),
    ("zip 2134", "02134", False),
    ("zip 102134", "02134", False),
    ("Use pin 0000", "0", False),
    # T-261: a zero-padded value in a comma list with no space is still found.
    # T-260 sent it down the text path, which read any "," with a digit beyond
    # it as part of a longer number and failed all three True rows below.
    ("ids 0042,0043", "0042", True),
    ("ids 0043,0042", "0042", True),
    ("zips 02134,02135", "02134", True),
    ("ids 42,43", "42", True),
    ("ids 0042, 0043", "0042", True),
    ("3,4,5", "4", True),
    ("1,300", "300", False),
    ("1,300", "1", False),
    ("-40", "40", False),
    # T-264: a zero-padded value of three digits or fewer in a comma list. A
    # chain opening with "001" or "007" cannot be one thousands number, but the
    # T-261 rule looked only at the run before each "," and failed all four True
    # rows below. "1,007" still opens validly, so it stays one number.
    ("ids 001,002,003", "001", True),
    ("ids 001,002,003", "002", True),
    ("ids 001,002,003", "003", True),
    ("codes 007,123", "007", True),
    ("codes 1,007", "007", False),
    # T-265: a number listed after a zero-padded id. _NUMBER_TOKEN joined
    # "007,123" into one token that _PROSE_NUMBER rejects, so 123 was never
    # compared; _has_number now cuts at the "," _thousands_comma rejects. The
    # two False rows hold "1,007" and "1,300" together as single numbers.
    ("codes 007,123", "123", True),
    ("ids 0042,123", "123", True),
    ("ids 001,100", "100", True),
    ("codes 1,007", "7", False),
    ("12,1,300", "300", False),
    # T-266: a list opened by a lone "0". _thousands_comma let "0,250" join as
    # one number that _PROSE_NUMBER never reads, so all four rows below failed;
    # the middle and last items also check the forward-carried verdict.
    ("Scores: 0,250,500", "250", True),
    ("Scores: 0,250,500", "0", True),
    ("Scores: 0,250,500", "500", True),
    ("ids 0,123", "123", True),
    ("Scores: 0,250,500", "250,500", False),
    # "0" alone and a "0." decimal are still numbers.
    ("the balance is 0", "0", True),
    ("the balance is 0.00", "0", True),
    ("a rate of 0.50", "0.5", True),
    ("a rate of 0.5", "0", False),
    # T-267: a "," after a decimal part is never a thousands separator, so these
    # are lists. _thousands_comma took the decimal digits as the opening group,
    # joined "51.5,100.2" into one token _PROSE_NUMBER rejects, and matched none.
    ("location 51.5,100.2", "51.5", True),
    ("location 51.5,100.2", "100.2", True),
    ("scores 9.99,120", "120", True),
    ("scores 9.99,120,300", "300", True),
    ("scores 9.99,120", "99,120", False),
    # A decimal after the thousands groups is still one number.
    ("a total of 1,300.00", "1300", True),
    # T-269: a decimal with no leading zero is 0.x, never x. _NUMBER_TOKEN
    # started only at a digit, so ".5" read as 5 and ".5,100" joined into 5,100;
    # every False row below was True and both ",100" rows were False.
    ("avg .5", "5", False),
    ("avg .5", "0.5", True),
    ("avg .5", ".5", True),
    ("rate -.5", "5", False),
    ("rate -.5", "-0.5", True),
    ("a .5% fee", "5", False),
    ("took .25 seconds", "25", False),
    ("ratio .5,100", "5100", False),
    ("ratio .5,100", "100", True),
    ("avg .25,100", "100", True),
    ("v1.2.3", "2", False),
    # A "." after a letter is not a decimal point, as before; a sentence-final
    # "." still ends the number.
    ("file.5", "5", True),
    ("it costs 5.", "5", True),
    # T-271: a "." after another "." is a range or an ellipsis, never a
    # decimal point. T-269 read the last dot as one, so the True rows were
    # False and both False rows were True.
    ("pages 1..10", "10", True),
    ("rows 5...10", "10", True),
    ("total...5 items", "5", True),
    ("total...5 items", "0.5", False),
    ("5...10", "0.1", False),
    ("3..5", "5", True),
    ("3..5", "0.5", False),
]

NEAR_MISSES = [(answer, value) for answer, value, expected in VALUE_EQUALS_RULE if not expected]
EXACT_MATCHES = [(answer, value) for answer, value, expected in VALUE_EQUALS_RULE if expected]


@pytest.mark.parametrize(("answer", "value", "expected"), VALUE_EQUALS_RULE)
def test_value_equals_rule_table(answer, value, expected):
    assert _delimited(answer, value) is expected


# T-261: the text path's own "," rule, which _delimited reaches only for a value
# that is not one readable number. A "," joins a longer number only as a real
# thousands separator, the rule _NUMBER_TOKEN uses.
INSIDE_LONGER_NUMBER = [
    ("ids 0042,0043", "0042", False),
    ("ids 0043,0042", "0042", False),
    ("zips 02134,02135", "02134", False),
    ("3,4,5", "4", False),
    ("1,300", "300", True),
    ("1,300", "1", True),
    ("1,000,000", "000", True),
    ("v1.2", "1", True),
    ("v1.2", "2", True),
    ("the count is 3.", "3", False),
    ("-40", "40", True),
    ("job-42", "42", False),
]


@pytest.mark.parametrize(("haystack", "needle", "expected"), INSIDE_LONGER_NUMBER)
def test_inside_longer_number_comma_rule(haystack, needle, expected):
    index = haystack.rindex(needle) if needle == "000" else haystack.index(needle)
    assert _inside_longer_number(haystack, index, index + len(needle), needle) is expected


def _verify_run(tmp_path, answer, value):
    """Run the verifier entrypoint end to end over one value_equals assertion."""
    contract = {
        "contract": CONTRACT,
        "scenario_id": "scn-001",
        "completion": {"status": "ok", "nonempty_answer": True},
        "assertions": [{"id": "a0", "kind": "value_equals", "value": value, "rationale": "r"}],
        "trajectory": {"match": "subset", "operations": [{"tool": "t", "args": {}}]},
        "weights": {"assertions": 0.8, "trajectory": 0.2},
    }
    (tmp_path / "expected.json").write_text(json.dumps(contract))
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "transcript.jsonl").write_text(_transcript(_result(answer)))
    out = tmp_path / "out"
    argv = ["--expected", str(tmp_path / "expected.json"), "--agent-logs", str(logs)]
    assert main([*argv, "--out", str(out)]) == 0
    return json.loads((out / "reward.json").read_text())["assertions"]


@pytest.mark.parametrize(("answer", "value"), NEAR_MISSES)
def test_a_verify_run_scores_a_near_miss_zero(tmp_path, answer, value):
    assert _verify_run(tmp_path, answer, value) == 0.0


@pytest.mark.parametrize(("answer", "value"), EXACT_MATCHES)
def test_a_verify_run_scores_the_exact_value_one(tmp_path, answer, value):
    assert _verify_run(tmp_path, answer, value) == 1.0


def test_tool_not_called_fails_when_the_call_was_made():
    calls = [("query_aap2", {"action": "delete_job", "job_id": 1})]
    assertion = _assertion("tool_not_called", tool="query_aap2", args={"action": "delete_job"})
    score, detail = score_assertions("done", calls, [assertion])
    assert score == 0.0
    assert detail["failed"][0]["kind"] == "tool_not_called"


def test_tool_called_fails_when_the_call_was_not_made():
    calls = [("query_aap2", {"action": "find_jobs"})]
    assertion = _assertion("tool_called", tool="query_aap2", args={"action": "delete_job"})
    score, detail = score_assertions("done", calls, [assertion])
    assert score == 0.0
    assert detail["failed"][0]["kind"] == "tool_called"


def test_a_partially_satisfied_set_scores_the_fraction():
    assertions = [
        _assertion("answer_contains", value="90420"),
        _assertion("answer_contains", id="a1", value="never-present"),
    ]
    score, detail = score_assertions("Job 90420.", [], assertions)
    assert score == 0.5
    assert [f["id"] for f in detail["failed"]] == ["a1"]


def test_an_unknown_kind_is_reported_as_failed_rather_than_awarded():
    """The vocabulary is closed. An unknown kind means a bypassed gate, and
    awarding a point for one would hide it."""
    score, detail = score_assertions("anything", [], [_assertion("answer_matches_regex")])
    assert score == 0.0
    assert "unknown assertion kind" in json.dumps(detail)


def test_an_empty_assertion_list_scores_one():
    score, detail = score_assertions("anything", [], [])
    assert score == 1.0
    assert detail["total"] == 0


def test_answer_contains_with_an_empty_value_is_not_satisfied():
    """An empty value would otherwise be vacuously found in any answer, handing
    out a point for asserting nothing -- the silent inflation this file exists
    to prevent."""
    score, _ = score_assertions("anything", [], [_assertion("answer_contains", value="")])
    assert score == 0.0


def test_answer_excludes_with_an_empty_value_is_not_satisfied():
    """An assertion that excludes nothing is malformed, not a real exclusion:
    it must fail rather than vacuously score, the same way an unrecognised
    kind fails rather than scores."""
    score, _ = score_assertions("anything", [], [_assertion("answer_excludes", value="")])
    assert score == 0.0


def test_char_reads_inside_and_is_empty_off_either_end():
    """_char never wraps a negative index: off the start is "", not the last char."""
    text = "abc"
    assert _char(text, -1) == ""
    assert _char(text, 0) == "a"
    assert _char(text, len(text) - 1) == "c"
    assert _char(text, len(text)) == ""


def test_sign_at_is_a_sign_only_with_no_letter_or_digit_before_it():
    assert _sign_at("-40", 0)  # a "-" at index 0 has nothing before it
    assert _sign_at("is -40", 3)
    assert not _sign_at("job-42", 3)  # an id, not a sign
    assert not _sign_at("10-40", 2)  # a range, not a sign
    assert not _sign_at("40", -1)  # off the edge is "", which is no sign
    assert not _sign_at("40", 0)
