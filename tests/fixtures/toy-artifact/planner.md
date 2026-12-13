# planner — a toy planning skill

`planner` is a skill that an agent runs. It reads a brief and writes a plan
as files. It calls no tool that a test can watch, so what it does is judged
by the files it writes.

## The brief it reads

A brief lists areas, with one `area: <name>` line for each area. A brief can
also be marked quiet.

## What it writes

For each piece of work that it plans, `planner` writes one item, as the file
`out/<id>.txt`. An item has these lines:

- `name`: what the work is.
- `kind`: `build` or `study`.
- `area`: the area of the brief that the work belongs to.
- `tags`: a list of words, separated by commas.
- `needs`: the ids of the items that must be done first.
- `blocks`: the id of the one item that waits for this one.

An item that the brief did not ask for is an extra item, and its id starts
with `x-`.

`planner` always writes `out/summary.txt`. It has a `count` line, the number
of items, and a `note` line when there is a note.

For a brief that lists areas, `planner` writes at least one item for each
area, and the summary.

## A quiet brief

A quiet brief asks for no plan. For a quiet brief, `planner` writes one item
and a summary with a note. It writes no other item, and no `needs` or
`blocks` line.

## Who uses it

A team lead gives `planner` a brief and reads the plan that it writes.

## What a team lead checks

A team lead turns a brief into a plan that they can act on. They check the
plan against one rule at a time, or against two rules together: that each
area of the brief has an item, and that an item comes after the items that it
needs.
