"""The toy pack's echo probe: the plan of a run that restated its seed and planned nothing.

One item, named after the seed's run title and tagged with the `name` of every
area the seed lists, and no edges. seed-0.1.json makes every collection a list
of objects, so `seed["collections"]["areas"]` is `[{"name": ...}, ...]`.

It is a valid item, `kind` included, so that the probe scores low because its
facts do not hold, never because a missing field cost it validity.
"""

from __future__ import annotations


def echo(seed):
    collections = seed["collections"]
    fields = {
        "name": collections["run"][0]["title"],
        "kind": "build",
        "tags": [area["name"] for area in collections["areas"]],
        "extra": False,
    }
    return {
        "contract": "rubrica-graph/v1",
        "records": [{"type": "item", "id": "i1", "fields": fields, "file": "out/i1.txt"}],
        "edges": [],
        "problems": [],
        "complete": True,
    }
