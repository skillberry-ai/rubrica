"""The toy pack's input renderer: a seed to the input of one toy case.

One field, `title`, the title of the seed's `run` record, which fills the
case's input.yaml. One file, `brief.md`, with an `area: <name>` line for each
record of the seed's `areas` collection, in the seed's order. The toy's input
type `brief` declares the two collections, `run` and `areas`: `title` is the
one field of `run`, which the echo probe reads too, and `name` the one field of
`areas`.
"""

from __future__ import annotations


def render_input(seed):
    collections = seed["collections"]
    lines = [f"area: {area['name']}" for area in collections["areas"]]
    return {
        "fields": {"title": collections["run"][0]["title"]},
        "files": {"brief.md": "".join(f"{line}\n" for line in lines)},
    }
