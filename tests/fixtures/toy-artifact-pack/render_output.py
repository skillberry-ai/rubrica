"""The toy pack's renderer: a record graph to the files a toy run writes.

One `out/<id>.txt` per item, with a `key: value` line for each field present
(`tags: a, b` for the list) and then its `needs: x, y` and `blocks: z` edges, and
one `out/summary.txt` with `count: N` and, when the summary record has one,
`note: ...`.

It keeps the pack contract's two rules. What mirrors a record's id is derived
from the id: the file name is the id, and `extra` is never written, because the
parser derives it from the id -- the part epic-creator's `is_branch` plays. And
`count` is computed from the graph, never read from a record, so a probe that
adds or drops an item never leaves a stale count for the `count` penalty.

A field the format has no line for is not written, so it does not survive a
round trip.
"""

from __future__ import annotations

import re

OUT = "out"
FIELDS = ("name", "kind", "area", "tags")
LIST_FIELDS = ("tags",)
EDGES = ("needs", "blocks")


def render(graph, seed):
    """-> {path: text}, in graph order; the summary file last when no record is one."""
    items = [r for r in graph["records"] if r["type"] == "item"]
    linked = {r["id"]: {kind: [] for kind in EDGES} for r in items}
    for edge in graph["edges"]:
        if edge["from"] in linked and edge["kind"] in EDGES:
            linked[edge["from"]][edge["kind"]].append(edge["to"])
    summary = f"{OUT}/summary.txt"
    files = {}
    for record in graph["records"]:
        if record["type"] == "item":
            files[f"{OUT}/{record['id']}.txt"] = _item(record, linked[record["id"]])
        elif record["type"] == "summary":
            files[summary] = _summary(len(items), record["fields"].get("note"))
    files.setdefault(summary, _summary(len(items), None))
    return files


def _item(record, linked):
    lines = []
    for key in FIELDS:
        value = record["fields"].get(key)
        if value is None:
            continue
        if key in LIST_FIELDS:
            # An empty list is written as a bare `tags:` line, so it comes back
            # empty rather than absent. mute empties list fields, and a record it
            # emptied must round-trip unchanged; `where: {"tags": null}` also
            # tells the two apart.
            values = value if isinstance(value, list) else [value]
            lines.append(f"{key}: {', '.join(str(v) for v in values)}".rstrip())
        else:
            lines.append(f"{key}: {value}")
    lines += [f"{kind}: {', '.join(linked[kind])}" for kind in EDGES if linked[kind]]
    return "".join(f"{line}\n" for line in lines)


def _summary(count, note):
    lines = [f"count: {count}"]
    if note is not None:
        lines.append(f"note: {note}")
    return "".join(f"{line}\n" for line in lines)


def new_id(graph, record, seed):
    """-> `i<n>`, or `x-i<n>` for a draft with `extra: true`; n is past every number in use."""
    numbers = [int(n) for r in graph["records"] for n in re.findall(r"\d+", r["id"])]
    n = max(numbers, default=0) + 1
    prefix = "x-" if record.get("fields", {}).get("extra") is True else ""
    return f"{prefix}i{n}"
