"""`paths.stored_name_collisions` is the one helper intake and check-refs share.

It lives in paths.py because refs cannot import intake (intake imports refs), and
the hand copy refs used to carry was free to drift from intake's.
"""

from __future__ import annotations

from rubrica import intake, paths


def test_exact_repeat_reports_against_first_holder():
    named = [("a", "x.json"), ("b", "x.json"), ("c", "x.json")]
    assert paths.stored_name_collisions(named) == [
        ("a", "x.json", "b", "x.json"),
        ("a", "x.json", "c", "x.json"),
    ]


def test_case_only_repeat_is_a_collision_and_keeps_first_spelling():
    named = [("first", "Orders.json"), ("other", "other.json"), ("second", "orders.json")]
    assert paths.stored_name_collisions(named) == [
        ("first", "Orders.json", "second", "orders.json"),
    ]


def test_unique_names_and_opaque_ids():
    # check-refs passes entry indices, not artifact ids; the id is carried through.
    assert paths.stored_name_collisions([(0, "a.json"), (1, "b.json")]) == []
    assert paths.stored_name_collisions([(0, "a.json"), (3, "A.JSON")]) == [
        (0, "a.json", 3, "A.JSON")
    ]


def test_intake_reexports_the_shared_helper():
    assert intake.stored_name_collisions is paths.stored_name_collisions
