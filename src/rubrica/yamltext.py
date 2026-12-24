"""YAML written as JSON text, for the files agent-eval-harness loads.

The harness reads each dataset case's `input.yaml` and `annotations.yaml` with
PyYAML. Rubrica's own code does not import yaml (see the comment on the `packs`
extra in pyproject.toml), so it writes these files as JSON, which YAML reads too.

JSON alone is not quite enough. PyYAML refuses some characters that JSON writes
as they are, such as U+007F or a lone surrogate, and it changes the text around a
line break inside a quoted string. Each such character is written as a JSON
escape, such as `\\u007f`, which JSON and PyYAML both read back as the same
character. The text stays JSON.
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
_ESCAPED = re.compile(
    r"[^\t\n\r\x20-\x7e\xa0-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]|[\x85\u2028\u2029\ufeff]"
)

# The longest mapping key PyYAML reads, in characters as written: the escaped text
# and its two quotes. A longer key fails the whole load. Measured with PyYAML
# 6.0.3, in both its Python loader and its libyaml loader, by loading keys of each
# length around the limit. The count is in characters, not UTF-8 bytes.
_MAX_KEY = 1024

# How many characters of a refused key its message shows.
_SHOWN = 40


def yaml_scalar(text: str) -> str:
    """`text` as one double-quoted scalar, which JSON and PyYAML both read back exactly."""
    return _escape(json.dumps(text, ensure_ascii=False))


def yaml_text(doc: object) -> str:
    """`doc` as JSON text that PyYAML reads back exactly, ending in a newline.

    The text is `json.dumps` with sorted keys and a two-space indent, so the same
    document always gives the same bytes, with each character PyYAML would refuse
    or change written as an escape.

    PyYAML reads a mapping key only while its written form, the escaped text and
    its two quotes, is at most 1024 characters long; a longer key fails the whole
    load. So a longer key, at any depth, raises ValueError instead of giving the
    harness a file it cannot load. The message names the key, cut short.
    """
    _check_keys(doc)
    return _escape(json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False)) + "\n"


def _escape(text: str) -> str:
    return _ESCAPED.sub(lambda match: f"\\u{ord(match.group()):04x}", text)


def _check_keys(value: object) -> None:
    """Raise ValueError at the first mapping key, in written order, too long for PyYAML."""
    if isinstance(value, dict):
        for key in sorted(value):
            if isinstance(key, str):
                written = len(yaml_scalar(key))
                if written > _MAX_KEY:
                    raise ValueError(
                        f"mapping key {key[:_SHOWN]!r}... is {written} characters when "
                        f"written as YAML; PyYAML reads a key of at most {_MAX_KEY}"
                    )
            _check_keys(value[key])
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_keys(item)
