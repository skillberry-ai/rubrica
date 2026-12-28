"""A toy target and small builders for the artifact verifier's tests.

Inline on purpose: the verifier knows no target, so its tests use a made-up one
-- items of kind build or study that need one another -- rather than any real
target's files.
"""

from __future__ import annotations

import shutil
from pathlib import Path

TARGET = {
    "contract": "rubrica-target/v1",
    "main_type": "item",
    "artifact_types": {
        "item": {
            "required_fields": ["name", "kind"],
            "enums": {"kind": ["build", "study"]},
            "vocabulary_fields": ["area"],
        },
        "summary": {},
    },
    "acyclic_edges": ["needs"],
    "penalties": {
        "missing_fields": 0.1,
        "enum": 0.1,
        "vocabulary": 0.1,
        "dangling": 0.1,
        "count": 0.05,
    },
    "caps": {"missing_fields": 0.3, "enum": 0.2, "dangling": 0.2},
}

# The toy target pack, which calibrate's tests render and parse through. Its
# target.json is TARGET plus what TARGET's own tests never needed: a list field
# `tags`; `blocks`, the format's second edge kind, declared single-valued; the
# role `output` on `item` and `summary`; `values` for `extra` on `item`; and an
# input type `brief`, whose records are the seed's `run` (its title, which the
# echo probe reads) and its `areas`.
# tests/unit/test_pack.py holds the file to exactly that.
TOY_PACK = Path(__file__).parent / "fixtures" / "toy-artifact-pack"
# The toy pack's one context file, by the name intake records in the manifest.
TOY_CONTEXT = "context/notes/area-guide.txt"


def copy_toy_pack(dest):
    """-> a copy of the toy pack at `dest`, for a test that edits one of its files.

    __pycache__ is left behind. Python trusts a cached module whose recorded
    source mtime and size match the file, and copytree keeps each source's mtime,
    so a copied cache could stand in for an edited file that matches on both.
    """
    shutil.copytree(TOY_PACK, dest, ignore=shutil.ignore_patterns("__pycache__"))
    return Path(dest)


def rec(rid, rtype="item", **fields):
    return {"type": rtype, "id": rid, "fields": fields, "file": f"out/{rid}.md"}


def item(rid, kind="build", **fields):
    """An item with every required field set, so a validity test starts at 1.0."""
    return rec(rid, name=rid, kind=kind, **fields)


def graph(*records, edges=(), problems=(), complete=True, incomplete=None):
    doc = {
        "contract": "rubrica-graph/v1",
        "records": list(records),
        "edges": [{"from": a, "to": b, "kind": k} for a, b, k in edges],
        "problems": [{"rule": r, "record": i, "detail": d} for r, i, d in problems],
        "complete": complete,
    }
    if incomplete is not None:
        doc["incomplete"] = incomplete
    return doc


def task(required=(), forbidden=(), vocabulary=None, **other):
    """A task with the five keys a task takes, plus `other`, added as given.

    `other` is empty unless a test means to write a key the verifier must refuse.
    """
    return {
        "contract": "rubrica-artifact/v1",
        "task_id": "t-1",
        "vocabulary": vocabulary or {},
        "required": list(required),
        "forbidden": list(forbidden),
        **other,
    }


def fact(aid, weight=1.0, **body):
    return {"id": aid, "weight": weight, "rationale": f"test fact {aid}", **body}
