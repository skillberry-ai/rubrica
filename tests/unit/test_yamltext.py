"""yamltext writes YAML as JSON text, and PyYAML reads it back exactly.

An agent-eval-harness case holds input.yaml and annotations.yaml, which the
harness loads with PyYAML. Rubrica's own code does not import yaml, so these
tests are where the round trip is checked: with yaml.safe_load, and with
libyaml's loader too when this PyYAML has it.
"""

from __future__ import annotations

import json
import math
import re

import pytest
import yaml

from rubrica.yamltext import yaml_scalar, yaml_text

# Strings that YAML reads in a special way when written plainly: line breaks, which
# make YAML fold or trim the text around them (U+0085, U+2028, U+2029), characters
# PyYAML refuses (U+007F to U+009F), words YAML reads as booleans, a leading `- `
# or `#`, a byte order mark, and spaces at either end.
# The last entry has spaces around U+2028 and U+2029, because written plainly
# those spaces are lost.
TRICKY = [
    "ab",
    "a\u0085b",
    "a\x7fb\x9f",
    "- not a list",
    "# not a comment",
    "yes",
    "on",
    "a\tb",
    "emoji \U0001f600",
    "\ufeffbom",
    "  lead and trail  ",
    "",
    "line\nbreak",
    'quote " and \\',
    "a \u2028 b \u2029 c",
]

# libyaml's loader, or None when this PyYAML was built without libyaml.
CSAFE = getattr(yaml, "CSafeLoader", None)


def load(text):
    """`text` loaded with yaml.safe_load, and with libyaml to the same document.

    The libyaml half runs only when CSAFE exists, so every text a test accepts
    loads in both of PyYAML's loaders.
    """
    doc = yaml.safe_load(text)
    if CSAFE is not None:
        assert yaml.load(text, Loader=CSAFE) == doc
    return doc


@pytest.mark.parametrize("s", TRICKY)
def test_yaml_text_round_trips_through_pyyaml(s):
    doc = {"k": s, "list": [s], "nested": {"v": s}}
    text = yaml_text(doc)
    assert load(text) == doc
    # The harness reads a UTF-8 file, so the text must encode, and load from bytes.
    assert load(text.encode("utf-8")) == doc


@pytest.mark.parametrize("s", TRICKY)
def test_a_tricky_mapping_key_round_trips(s):
    """A key can come from a seed too: a render_input field name is any string."""
    doc = {s: s}
    assert load(yaml_text(doc).encode("utf-8")) == doc


def test_yaml_text_is_json_and_byte_stable():
    doc = {"b": 1, "a": ["x"]}
    assert yaml_text(doc) == yaml_text(json.loads(yaml_text(doc)))
    assert json.loads(yaml_text(doc)) == doc


def test_yaml_scalar_round_trips():
    for s in TRICKY:
        assert load("k: " + yaml_scalar(s)) == {"k": s}


def test_the_escaped_characters_are_exactly_the_listed_ones():
    """The edges of each range, so the rule itself is pinned, not just its round trip."""
    escaped = "\x7f\x85\x9f\u2028\u2029\ufeff\ufffe\uffff"
    assert yaml_scalar(escaped) == '"\\u007f\\u0085\\u009f\\u2028\\u2029\\ufeff\\ufffe\\uffff"'
    kept = "~\xa0\ud7ff\ue000\ufffd\U00010000\U0010ffff"
    assert yaml_scalar(kept) == f'"{kept}"'


# PyYAML reads a mapping key only while its written form, with its two quotes, is
# at most 1024 characters. LONGEST_KEYS are the longest keys it reads, and
# REFUSED_KEYS the same keys one character longer: one plain, and one that starts
# with a character written as a six-character escape, which shows that the limit
# counts the written form and not the key.
LONGEST_KEYS = ["k" * 1022, "\x7f" + "k" * 1016]
REFUSED_KEYS = ["k" * 1023, "\x7f" + "k" * 1017]


@pytest.mark.parametrize("key", LONGEST_KEYS, ids=["plain", "escaped"])
def test_the_longest_key_pyyaml_reads_round_trips(key):
    assert len(yaml_scalar(key)) == 1024
    doc = {"outer": [{"inner": {key: "v"}}]}
    assert load(yaml_text(doc)) == doc


@pytest.mark.parametrize("key", REFUSED_KEYS, ids=["plain", "escaped"])
def test_a_key_one_character_longer_is_refused(key):
    assert len(yaml_scalar(key)) == 1025
    # The limit is PyYAML's own, in both loaders: the text this key would be
    # written as does not load.
    text = "{" + yaml_scalar(key) + ': "v"}'
    with pytest.raises(yaml.parser.ParserError):
        yaml.safe_load(text)
    if CSAFE is not None:
        with pytest.raises(yaml.parser.ParserError):
            yaml.load(text, Loader=CSAFE)
    with pytest.raises(ValueError, match=r"at \['outer'\]\[0\]\['inner'\] is 1025 characters"):
        yaml_text({"outer": [{"inner": {key: "v"}}]})


def test_the_refusal_names_the_key_cut_short_on_one_line():
    """Emit turns the refusal into a finding, which is one line of stdout."""
    key = "field\nname-" + "x" * 2000
    with pytest.raises(ValueError) as caught:
        yaml_text({key: 1})
    message = str(caught.value)
    assert "field\\nname-xxx" in message
    assert "\n" not in message
    assert len(message) < 200


def test_a_long_value_is_not_a_key():
    doc = {"k": "v" * 5000, "list": ["w" * 5000]}
    assert load(yaml_text(doc)) == doc


# A lone surrogate: a Python string can hold one, but UTF-8 cannot encode it and
# libyaml refuses its escape, so no text can carry it.
LONE = "a" + chr(0xD800) + "b"


@pytest.mark.parametrize(
    "doc, where",
    [
        ({"k": LONE}, f"string {LONE!r} at ['k'] holds"),
        ({LONE: 1}, f"mapping key {LONE!r} holds"),
        ({"outer": [{"inner": LONE}]}, f"string {LONE!r} at ['outer'][0]['inner'] holds"),
        ({"outer": [{LONE: 1}]}, f"mapping key {LONE!r} at ['outer'][0] holds"),
    ],
    ids=["value", "key", "nested value", "nested key"],
)
def test_a_lone_surrogate_is_refused_naming_where_it_is(doc, where):
    with pytest.raises(ValueError, match=r"lone surrogate, U\+D800") as caught:
        yaml_text(doc)
    message = str(caught.value)
    assert where in message
    assert message.isascii()


@pytest.mark.parametrize(
    "text, code",
    [
        ("a" + chr(0xD800) + "b", "U+D800"),
        ("a" + chr(0xDFFF) + "b", "U+DFFF"),
        # A high and a low surrogate side by side are two code points in Python,
        # which json.loads would join into one character and YAML would not.
        (chr(0xD83D) + chr(0xDE00), "U+D83D"),
    ],
    ids=["first", "last", "pair"],
)
def test_yaml_scalar_refuses_a_lone_surrogate(text, code):
    with pytest.raises(
        ValueError, match=re.escape(f"string {text!r} holds a lone surrogate, {code}")
    ):
        yaml_scalar(text)
    with pytest.raises(ValueError, match=re.escape(code)):
        yaml_text({"k": [text]})


@pytest.mark.parametrize(
    "number", [math.nan, math.inf, -math.inf], ids=["NaN", "Infinity", "-Infinity"]
)
def test_a_number_json_has_no_form_for_is_refused(number):
    # Written as json.dumps writes it by default, YAML reads it back as a string.
    assert isinstance(yaml.safe_load(json.dumps({"k": number}))["k"], str)
    with pytest.raises(ValueError, match="not JSON compliant"):
        yaml_text({"outer": [{"inner": number}]})


# Python writes the first five floats with an exponent and no ".", such as 1e-05,
# which YAML reads as a string. The rest are scalars that must keep their type.
SCALARS = [
    1e-05,
    2e-07,
    1e16,
    -3e20,
    5e-324,
    1.5e-05,
    0.1,
    1e15,
    -0.0,
    1.7976931348623157e308,
    True,
    False,
    None,
    10**30,
]


@pytest.mark.parametrize("value", SCALARS, ids=repr)
def test_a_scalar_loads_back_as_the_same_value_and_type(value):
    doc = {"k": value, "list": [value, [value]], "nested": {"v": {"w": value}}}
    back = load(yaml_text(doc))
    assert back == doc
    for got in (back["k"], back["list"][0], back["list"][1][0], back["nested"]["v"]["w"]):
        assert type(got) is type(value)
        # repr tells -0.0 from 0.0, and a float's every digit.
        assert repr(got) == repr(value)


def test_a_float_with_an_exponent_and_no_dot_gets_a_dot():
    assert yaml_text({"k": 1e-05}) == '{\n  "k": 1.0e-05\n}\n'
    assert yaml_text([1e16, -3e20, 5e-324]) == "[\n  1.0e+16,\n  -3.0e+20,\n  5.0e-324\n]\n"
    assert yaml_text(2e-07) == "2.0e-07\n"


def test_only_float_values_change_not_strings_or_keys():
    """A string that reads like such a float stays as it is, and so does a float key,
    which json writes as a string key either way."""
    doc = {"1e-05": 1e-05, "s": "1e-05", "t": 'x "1e-05" \\ 1e+16'}
    assert yaml_text(doc) == (
        '{\n  "1e-05": 1.0e-05,\n  "s": "1e-05",\n  "t": "x \\"1e-05\\" \\\\ 1e+16"\n}\n'
    )
    assert load(yaml_text(doc)) == doc
    assert yaml_text({1e-05: 1}) == json.dumps({1e-05: 1}, indent=2) + "\n"


def test_a_doc_with_such_floats_is_json_and_byte_stable():
    doc = {"a": [1e-05, 1e16], "b": {"c": -3e20, "d": 5e-324}, "e": 0.5}
    assert json.loads(yaml_text(doc)) == doc
    assert yaml_text(json.loads(yaml_text(doc))) == yaml_text(doc)


def test_a_doc_with_no_such_float_is_written_as_json_dumps_writes_it():
    assert yaml_text({"b": 1, "a": ["x"]}) == '{\n  "a": [\n    "x"\n  ],\n  "b": 1\n}\n'
    doc = {"b": 1, "a": ["x", 0.1, 1.5e-05, 1e15, -0.0, None, True], "c": {"d": 10**30}}
    assert yaml_text(doc) == json.dumps(doc, indent=2, sort_keys=True) + "\n"
