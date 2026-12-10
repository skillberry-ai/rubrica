"""The toy pack's echo probe: the plan of a run that restated its seed and planned nothing.

One item, named after the seed's run title and tagged with every area the seed
lists (`seed["collections"]["areas"]`, a list of area names), and no edges.

It is a valid item, `kind` included, so that the probe scores low because its
facts do not hold, never because a missing field cost it validity.
"""

from __future__ import annotations


def echo(seed):
    collections = seed["collections"]
    fields = {
        "name": collections["run"][0]["title"],
        "kind": "build",
        "tags": list(collections["areas"]),
        "extra": False,
    }
    return {
        "contract": "rubrica-graph/v1",
        "records": [{"type": "item", "id": "i1", "fields": fields, "file": "out/i1.txt"}],
        "edges": [],
        "problems": [],
        "complete": True,
    }
