"""YAML written as JSON text, for the files agent-eval-harness loads.

The harness reads each dataset case's `input.yaml` and `annotations.yaml` with
PyYAML. Rubrica's own code does not import yaml (see the comment on the `packs`
extra in pyproject.toml), so it writes these files as JSON, which YAML reads too.

JSON alone is not quite enough. PyYAML refuses some characters that JSON writes
as they are, such as U+007F, and it changes the text around a line break inside
a quoted string. Each such character is written as a JSON escape, such as
`\\u007f`, which JSON and PyYAML both read back as the same character. The text
stays JSON. A float such as `1e-05`, which YAML reads as a string, is written
`1.0e-05` (see yaml_text).

What no escape can fix is refused with ValueError: a lone surrogate, a key too
long for PyYAML, and NaN or Infinity. See yaml_text.
"""

from __future__ import annotations

import json
import re

# The characters written as escapes. PyYAML refuses to read any character outside
# tab, line feed, carriage return, U+0020 to U+007E, U+0085, U+00A0 to U+D7FF,
# U+E000 to U+FFFD, and U+10000 and above. It reads four more but changes them:
# U+0085, U+2028 and U+2029 are line breaks to YAML, which folds or trims the text
# around a line break in a quoted string, and U+FEFF is a byte order mark. The
# pattern's first part leaves U+0085 out, and its second part names the four.
# The first part does not match U+D800 to U+DFFF: no string that holds one gets
# this far, because yaml_text and yaml_scalar refuse it first (_SURROGATE).
_ESCAPED = re.compile(
    r"[^\t\n\r\x20-\x7e\xa0-\ufffd\U00010000-\U0010ffff]|[\x85\u2028\u2029\ufeff]"
)

# A surrogate code point, U+D800 to U+DFFF. A Python string can hold one alone,
# but UTF-8 cannot encode it and libyaml refuses its escape, so a string that
# holds one is refused. Two of them side by side are refused too: in a Python
# string they are two code points, not one character.
_SURROGATE = re.compile(r"[\ud800-\udfff]")

# The longest mapping key PyYAML reads, in characters as written: the escaped text
# and its two quotes. A longer key fails the whole load. Measured with PyYAML
# 6.0.3, in both its Python loader and its libyaml loader, by loading keys of each
# length around the limit. The count is in characters, not UTF-8 bytes.
_MAX_KEY = 1024

# How many characters of a refused key or string its message shows.
_SHOWN = 40

# Python writes a float with an exponent and no "." as `1e-05`, and so does
# json.dumps, but YAML 1.1 reads that as a string: its float form needs a ".". So
# such a float is written with ".0" before the "e", as `1.0e-05`, which JSON and
# YAML both read as the same float. json.dumps has no hook for how it writes a
# float, so yaml_text puts a mark string in the float's place and then swaps the
# written mark for the number. A mark holds U+D800, which no other string or key
# in the text can hold (_check refuses one that does), so the swap can only ever
# find a mark, never part of a string.
_MARK = chr(0xD800)


def yaml_scalar(text: str) -> str:
    """`text` as one double-quoted scalar, which JSON and PyYAML both read back exactly.

    Raises ValueError when `text` holds a lone surrogate, as yaml_text does.
    """
    _refuse_surrogate(text, "string", ())
    return _quoted(text)


def yaml_text(doc: object) -> str:
    """`doc` as JSON text that PyYAML reads back exactly, ending in a newline.

    The text is `json.dumps` with sorted keys and a two-space indent, so the same
    document always gives the same bytes, with each character PyYAML would refuse
    or change written as an escape.

    One kind of float is written differently. A float that json.dumps writes with
    an exponent and no ".", such as `1e-05`, `1e+16` or `5e-324`, would load back
    from YAML as a string, so it gets ".0" before its "e": `1.0e-05`. JSON and YAML
    both read that as the same float. A float key is left as json.dumps writes it,
    since it becomes a string key either way. Every other value is written exactly
    as json.dumps writes it.

    Three things raise ValueError instead, because the file would not load, or
    would not load back the same:

    - a mapping key, at any depth, whose written form (the escaped text and its
      two quotes) is longer than 1024 characters. PyYAML reads a longer key as no
      key at all, and the whole load fails;
    - a string or a mapping key, at any depth, that holds a lone surrogate
      (U+D800 to U+DFFF). UTF-8 cannot encode it, and libyaml refuses its escape;
    - NaN, Infinity or -Infinity. JSON has no form for them, and YAML would read
      `NaN` back as a string.

    For the first two, the message names the key or string, cut short, and where
    it sits in the document, such as `at ['outer'][0]`.
    """
    _check(doc, ())
    numbers: dict[str, str] = {}
    marked = _mark_floats(doc, numbers)
    text = json.dumps(marked, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    for mark, number in numbers.items():
        text = text.replace(mark, number)
    return _escape(text) + "\n"


def _mark_floats(value: object, numbers: dict[str, str]) -> object:
    """`value` with each float that needs a "." swapped for a mark string.

    Each mark is added to `numbers` as json.dumps writes it, quotes included, with
    the number to write in its place. Keys are not marked: see yaml_text.
    """
    if isinstance(value, float):
        written = float.__repr__(value)  # what json.dumps writes for a float
        if "e" not in written or "." in written:
            return value
        mark = f"{_MARK}{len(numbers)}{_MARK}"
        numbers[json.dumps(mark, ensure_ascii=False)] = written.replace("e", ".0e")
        return mark
    if isinstance(value, dict):
        return {key: _mark_floats(item, numbers) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mark_floats(item, numbers) for item in value]
    return value


def _quoted(text: str) -> str:
    return _escape(json.dumps(text, ensure_ascii=False))


def _escape(text: str) -> str:
    return _ESCAPED.sub(lambda match: f"\\u{ord(match.group()):04x}", text)


def _check(value: object, path: tuple[object, ...]) -> None:
    """Raise ValueError at the first string or key, in written order, YAML cannot hold."""
    if isinstance(value, str):
        _refuse_surrogate(value, "string", path)
    elif isinstance(value, dict):
        for key in sorted(value):
            if isinstance(key, str):
                _refuse_surrogate(key, "mapping key", path)
                written = len(_quoted(key))
                if written > _MAX_KEY:
                    raise ValueError(
                        f"mapping key {_cut(key)}{_at(path)} is {written} characters when "
                        f"written as YAML; PyYAML reads a key of at most {_MAX_KEY}"
                    )
            _check(value[key], (*path, key))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _check(item, (*path, index))


def _refuse_surrogate(text: str, what: str, path: tuple[object, ...]) -> None:
    match = _SURROGATE.search(text)
    if match:
        raise ValueError(
            f"{what} {_cut(text)}{_at(path)} holds a lone surrogate, "
            f"U+{ord(match.group()):04X}, which UTF-8 cannot encode and libyaml cannot read"
        )


def _cut(text: str) -> str:
    """`text` cut short and quoted with repr, so a message stays on one line."""
    return repr(text[:_SHOWN]) + ("..." if len(text) > _SHOWN else "")


def _at(path: tuple[object, ...]) -> str:
    """Where a value sits, such as ` at ['outer'][0]`; nothing at the top level."""
    if not path:
        return ""
    return " at " + "".join(f"[{_cut(p) if isinstance(p, str) else repr(p)}]" for p in path)
