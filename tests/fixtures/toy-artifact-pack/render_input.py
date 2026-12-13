"""The toy pack's input renderer: a seed to the input file a toy run reads.

One file, `brief.md`, with an `area: <name>` line for each record of the seed's
`areas` collection, in the seed's order. `areas` is the one collection of the
toy's input type `brief`, and `name` is its one field.
"""

from __future__ import annotations


def render_input(seed):
    lines = [f"area: {area['name']}" for area in seed["collections"]["areas"]]
    return {"brief.md": "".join(f"{line}\n" for line in lines)}
