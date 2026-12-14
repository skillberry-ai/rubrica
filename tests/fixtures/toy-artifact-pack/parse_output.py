"""The toy pack's parser: the files a toy run writes to a record graph.

It reads the format render_output.py writes, and it never touches the disk:
`files` maps each path to its text. It reads `files` in the order given, so a
graph rendered and parsed back keeps its record order.

- An item's id is its file's stem. An id starting `x-` gives the derived field
  `extra: true`, any other gives `extra: false` -- the part epic-creator's
  `is_branch` and `branch` play, whose values come from the file name, not from
  the file's text. So an edit to `extra` alone is undone by the parse.
- A `needs` or `blocks` naming no item is a `dangling` problem, and no edge: an
  edge always joins two records of the graph.
- A `count` that is not the number of items is a `count` problem.
- Without `out/summary.txt` the run is incomplete, with the reason "no summary".
"""

from __future__ import annotations

from pathlib import PurePosixPath

OUT = "out"
SUMMARY = f"{OUT}/summary.txt"
SCALAR_FIELDS = ("name", "kind", "area")
LIST_FIELDS = ("tags",)
EDGES = ("needs", "blocks")


def parse(files, seed):
    items = [path for path in files if _is_item(path)]
    known = {PurePosixPath(path).stem for path in items}
    records, edges, problems = [], [], []
    for path, text in files.items():
        lines = _lines(text)
        if path == SUMMARY:
            fields = {"note": lines["note"]} if "note" in lines else {}
            records.append({"type": "summary", "id": "summary", "fields": fields, "file": path})
            count = lines.get("count")
            if count != str(len(known)):
                problems.append(
                    _problem("count", "summary", f"count {count!r}, but {len(known)} items")
                )
        elif path in items:
            rid = PurePosixPath(path).stem
            fields = {key: lines[key] for key in SCALAR_FIELDS if key in lines}
            fields.update({key: _list(lines[key]) for key in LIST_FIELDS if key in lines})
            fields["extra"] = rid.startswith("x-")
            records.append({"type": "item", "id": rid, "fields": fields, "file": path})
            for kind in EDGES:
                for to in _list(lines.get(kind, "")):
                    if to in known:
                        edges.append({"from": rid, "to": to, "kind": kind})
                    else:
                        problems.append(_problem("dangling", rid, f"{kind} {to}, not an item"))
    graph = {
        "contract": "rubrica-graph/v1",
        "records": records,
        "edges": edges,
        "problems": problems,
        "complete": SUMMARY in files,
    }
    if not graph["complete"]:
        graph["incomplete"] = ["no summary"]
    return graph


def _is_item(path):
    p = PurePosixPath(path)
    return path != SUMMARY and str(p.parent) == OUT and p.suffix == ".txt"


def _lines(text):
    """-> {key: value} for each `key: value` line; a later line with the same key wins."""
    found = {}
    for line in text.splitlines():
        key, colon, value = line.partition(":")
        if colon:
            found[key.strip()] = value.strip()
    return found


def _list(value):
    return [v.strip() for v in value.split(",") if v.strip()]


def _problem(rule, record, detail):
    return {"rule": rule, "record": record, "detail": detail}
