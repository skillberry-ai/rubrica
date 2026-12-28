"""compare-gold: matching a generated suite against authored bench tasks.

Recall here is a smoke signal. The tests below pin the *rules* -- goal identity
required, cell overlap scored, one gold task to at most one scenario -- because
those are what make the number mean anything, not the number itself.
"""

from __future__ import annotations

import json
import random
import time

import pytest

from rubrica.artifacts import write_json
from rubrica.emit_harbor import emit_run
from rubrica.errors import UsageError
from rubrica.paths import RunPaths
from rubrica.recall import (
    MATCH_JACCARD_FLOOR,
    NOVELTY_KINDS,
    _pair_score,
    assign_matches,
    cells,
    classify_novelty,
    compare,
    compare_run,
    generated_tasks,
    load_gold,
    render,
)
from tests.builders import (
    minimal_expected,
    minimal_gold,
    minimal_manifest,
    minimal_scenarios,
    minimal_seed,
    minimal_verdict,
    minimal_world_model,
)
from tests.unit.test_refs_states import build_state


def _gold_file(tmp_path, payload=None):
    path = tmp_path / "gold.json"
    path.write_text(json.dumps(payload if payload is not None else minimal_gold()), "utf-8")
    return path


def _generated(sid, goal_id="goal-triage", hop_depth=2, refs=(("cap-find-jobs", "oc-success"),)):
    return {
        "id": sid,
        "goal_id": goal_id,
        "hop_depth": hop_depth,
        "capability_refs": [{"capability_id": c, "outcome_class_id": o} for c, o in refs],
    }


def _gold(gid, goal_id="goal-triage", hop_depth=2, refs=(("cap-find-jobs", "oc-success"),)):
    return {**_generated(gid, goal_id, hop_depth, refs), "id": gid}


# -- load_gold ---------------------------------------------------------------


def test_a_valid_gold_file_loads(tmp_path):
    assert load_gold(_gold_file(tmp_path))["tasks"][0]["id"] == "bench-001"


def test_an_absent_gold_file_is_a_usage_error(tmp_path):
    with pytest.raises(UsageError, match="unusable gold"):
        load_gold(tmp_path / "nope.json")


def test_a_gold_file_that_fails_the_schema_is_a_usage_error(tmp_path):
    payload = minimal_gold()
    payload["tasks"][0]["hop_depth"] = 99
    with pytest.raises(UsageError):
        load_gold(_gold_file(tmp_path, payload))


def test_an_empty_gold_list_is_allowed(tmp_path):
    """ "We have no bench tasks yet" is a real state, and refusing it would make
    compare-gold unusable on a second target before anyone authored one."""
    assert load_gold(_gold_file(tmp_path, minimal_gold(tasks=[])))["tasks"] == []


def test_a_gold_file_with_a_repeated_task_id_is_refused_and_nothing_is_written(tmp_path, capsys):
    """T-71: assign_matches keys gold by id, so a repeated id once read as
    "Recall: 0.50" beside "nothing unmatched" and exited 0. A person wrote the
    file, so the repeat is a usage error (exit 2) naming the id, before any
    measurement is written."""
    from rubrica.cli import main

    gold = _gold_file(tmp_path, minimal_gold(tasks=[_gold("bench-001"), _gold("bench-001")]))
    run = build_state(tmp_path / "run", "emit")
    code = main(["compare-gold", "--run", str(run.root), "--gold", str(gold)])
    captured = capsys.readouterr()

    assert code == 2, captured
    assert captured.out == ""
    errors = [line for line in captured.err.splitlines() if line.startswith("error:")]
    assert len(errors) == 1, captured.err
    assert "bench-001" in errors[0] and "repeated" in errors[0]
    assert not run.recall.exists()
    assert not run.recall_md.exists()


def test_a_gold_file_with_unique_ids_still_loads(tmp_path):
    gold = minimal_gold(tasks=[_gold("bench-001"), _gold("bench-002")])
    loaded = load_gold(_gold_file(tmp_path, gold))
    assert [task["id"] for task in loaded["tasks"]] == ["bench-001", "bench-002"]


# -- generated_tasks ---------------------------------------------------------


def test_only_emitted_scenarios_count_as_generated(tmp_path):
    """Recall is about the suite that shipped.

    A scenario the adversary rejected produced no package, so counting it would
    credit the pipeline with finding a test it did not deliver.
    """
    run = build_state(tmp_path, "emit")
    assert [task["id"] for task in generated_tasks(run)] == ["scn-001"]


def test_a_package_whose_scenario_vanished_is_skipped(tmp_path):
    from rubrica.artifacts import write_json

    run = build_state(tmp_path, "emit")
    write_json(run.scenarios, minimal_scenarios(scenarios=[]))
    assert generated_tasks(run) == []


def test_a_scenario_present_but_not_emitted_is_excluded(tmp_path):
    """Recall is about the suite that shipped.

    scn-001 is still listed in 02-scenarios.json here -- challenge rejected it,
    so emit pruned its 06-suite/ package. Crediting the pipeline with a scenario
    the adversary rejected would count a test it did not deliver, so a scenario
    present but not emitted must be excluded, not merely one absent from 02
    entirely (that is test_a_package_whose_scenario_vanished_is_skipped above).
    """
    run = build_state(tmp_path, "post-rejection")
    assert generated_tasks(run) == []


# -- cells -------------------------------------------------------------------


def test_cells_is_the_set_of_capability_outcome_pairs():
    assert cells(_generated("s")["capability_refs"]) == frozenset({("cap-find-jobs", "oc-success")})


def test_a_repeated_ref_collapses():
    refs = (("cap-a", "oc-1"), ("cap-a", "oc-1"))
    assert len(cells(_generated("s", refs=refs)["capability_refs"])) == 1


# -- assign_matches ----------------------------------------------------------


def test_an_exact_pair_matches():
    matches, unmatched_gold, unmatched_generated = assign_matches(
        [_gold("bench-001")], [_generated("scn-001")]
    )
    assert [(m["gold_id"], m["scenario_id"], m["jaccard"]) for m in matches] == [
        ("bench-001", "scn-001", 1.0)
    ]
    assert (unmatched_gold, unmatched_generated) == ([], [])


def test_a_different_goal_never_matches_however_similar_the_cells():
    """Goal identity is required, not scored.

    The two tasks below share every capability cell. They are still different
    tests: the goal is what a test is *about*, and scoring it would let a
    find-the-failing-job scenario partially match a check-inventory bench task
    because both happen to call query_aap2.
    """
    matches, unmatched_gold, unmatched_generated = assign_matches(
        [_gold("bench-001", goal_id="goal-triage")],
        [_generated("scn-001", goal_id="goal-inventory")],
    )
    assert matches == []
    assert unmatched_gold == ["bench-001"]
    assert [s["id"] for s in unmatched_generated] == ["scn-001"]


def test_overlap_below_the_floor_does_not_match():
    gold = _gold("bench-001", refs=(("cap-a", "oc-1"), ("cap-b", "oc-1"), ("cap-c", "oc-1")))
    generated = _generated(
        "scn-001", refs=(("cap-a", "oc-1"), ("cap-x", "oc-1"), ("cap-y", "oc-1"))
    )
    assert assign_matches([gold], [generated])[0] == []
    assert MATCH_JACCARD_FLOOR > 0.2


def test_overlap_at_the_floor_matches():
    gold = _gold("bench-001", refs=(("cap-a", "oc-1"), ("cap-b", "oc-1")))
    generated = _generated(
        "scn-001", refs=(("cap-a", "oc-1"), ("cap-b", "oc-1"), ("cap-c", "oc-1"))
    )
    matches, _, _ = assign_matches([gold], [generated])
    assert len(matches) == 1
    assert matches[0]["jaccard"] == pytest.approx(2 / 3)


def test_one_gold_task_matches_at_most_one_scenario():
    """Otherwise recall inflates: eight paraphrases of one test would each be
    credited against the same bench task."""
    gold = [_gold("bench-001")]
    matches, _, unmatched_generated = assign_matches(
        gold, [_generated("scn-001"), _generated("scn-002")]
    )
    assert len(matches) == 1
    assert len(unmatched_generated) == 1


def test_one_scenario_matches_at_most_one_gold_task():
    matches, unmatched_gold, _ = assign_matches(
        [_gold("bench-001"), _gold("bench-002")], [_generated("scn-001")]
    )
    assert len(matches) == 1
    assert len(unmatched_gold) == 1


def test_the_best_available_pair_wins_and_the_assignment_is_deterministic():
    """Among matchings of equal size the larger total overlap wins, ties by id.

    Without a total order the same inputs could produce two different match sets
    across runs, and recall would look like it moved when nothing did.
    """
    gold = [_gold("bench-001", refs=(("cap-a", "oc-1"), ("cap-b", "oc-1")))]
    close = _generated("scn-close", refs=(("cap-a", "oc-1"), ("cap-b", "oc-1")))
    loose = _generated("scn-loose", refs=(("cap-a", "oc-1"), ("cap-b", "oc-1"), ("cap-c", "oc-1")))
    for order in ([close, loose], [loose, close]):
        matches, _, _ = assign_matches(gold, order)
        assert [m["scenario_id"] for m in matches] == ["scn-close"]


def test_ties_are_broken_by_id_not_input_order():
    """The best-pair test above never ties: close (1.0) and loose (2/3) differ in
    score, so descending-score ordering alone would satisfy it with no tie-break
    at all. A tie is not contrived -- two near-duplicate bench tasks over the same
    goal sharing one capability cell, against two near-duplicate generated
    scenarios, is a plausible shape for a ten-task gold set, and without a total
    order the same inputs could resolve to two different match sets across runs,
    making recall look like it moved when nothing did.
    """
    gold = [_gold("bench-b"), _gold("bench-a")]
    for gens in (
        [_generated("scn-y"), _generated("scn-x")],
        [_generated("scn-x"), _generated("scn-y")],
    ):
        matches, _, _ = assign_matches(gold, gens)
        assert sorted((m["gold_id"], m["scenario_id"]) for m in matches) == [
            ("bench-a", "scn-x"),
            ("bench-b", "scn-y"),
        ]


def _ab_case():
    """T-76: the case a greedy assignment got wrong, all under one goal.

    Gold A = {c1,c2}, gold B = {c1,c2,c3}; scenario s1 = {c1,c2}, s2 = {c1}.
    Greedy took A->s1 (1.0) first and stranded B, whose only other option, s2,
    sits below the floor for B (1/3). A->s2 (0.5) and B->s1 (2/3) pairs both.
    """
    c1, c2, c3 = ("cap-1", "oc-1"), ("cap-2", "oc-1"), ("cap-3", "oc-1")
    gold = [_gold("bench-a", refs=(c1, c2)), _gold("bench-b", refs=(c1, c2, c3))]
    generated = [_generated("scn-1", refs=(c1, c2)), _generated("scn-2", refs=(c1,))]
    return gold, generated


def test_the_largest_matching_wins_so_a_matchable_gold_task_is_never_unmatched():
    gold, generated = _ab_case()
    matches, unmatched_gold, unmatched_generated = assign_matches(gold, generated)
    assert [(m["gold_id"], m["scenario_id"]) for m in matches] == [
        ("bench-a", "scn-2"),
        ("bench-b", "scn-1"),
    ]
    assert [m["jaccard"] for m in matches] == [pytest.approx(0.5), pytest.approx(2 / 3)]
    assert (unmatched_gold, unmatched_generated) == ([], [])


def test_the_stranded_scenario_is_no_longer_labelled_spurious():
    """Under greedy, scn-2 was left over and classify_novelty filed it as
    `spurious` -- "no single authored task overlapped it enough to pair", which
    is false: bench-a pairs with it. The first assertion shows the label was a
    real outcome for this scenario, so the second is not vacuous."""
    gold, generated = _ab_case()
    stranded = generated[1]
    assert classify_novelty(stranded, gold)[0] == "spurious"
    _, _, unmatched_generated = assign_matches(gold, generated)
    assert [classify_novelty(s, gold)[0] for s in unmatched_generated] == []
    assert stranded["id"] not in {s["id"] for s in unmatched_generated}


def test_input_order_does_not_change_the_largest_matching():
    gold, generated = _ab_case()
    results = set()
    for gold_order in (gold, gold[::-1]):
        for generated_order in (generated, generated[::-1]):
            matches, unmatched_gold, unmatched_generated = assign_matches(
                gold_order, generated_order
            )
            results.add(
                (
                    tuple((m["gold_id"], m["scenario_id"], m["jaccard"]) for m in matches),
                    tuple(unmatched_gold),
                    tuple(s["id"] for s in unmatched_generated),
                )
            )
    assert len(results) == 1


def test_a_larger_total_overlap_breaks_a_tie_in_size():
    """Two two-pair matchings exist; the one with more overlap wins even though
    the other uses the smaller scenario id for the first gold task."""
    c1, c2, c3 = ("cap-1", "oc-1"), ("cap-2", "oc-1"), ("cap-3", "oc-1")
    gold = [_gold("bench-a", refs=(c1, c2)), _gold("bench-b", refs=(c1, c2, c3))]
    generated = [_generated("scn-1", refs=(c1, c2, c3)), _generated("scn-2", refs=(c1, c2))]
    matches, _, _ = assign_matches(gold, generated)
    # a->1 (2/3) + b->2 (2/3) = 4/3 against a->2 (1.0) + b->1 (1.0) = 2.
    assert [(m["gold_id"], m["scenario_id"]) for m in matches] == [
        ("bench-a", "scn-2"),
        ("bench-b", "scn-1"),
    ]


# -- classify_novelty --------------------------------------------------------


def _kind(scenario, gold=None):
    return classify_novelty(scenario, gold if gold is not None else [_gold("bench-001")])[0]


def test_a_capability_gold_never_touches_is_the_headline():
    assert _kind(_generated("scn-9", refs=(("cap-unknown", "oc-success"),))) == "new_capability"


def test_a_known_capability_in_an_unknown_outcome_class_is_a_new_outcome_class():
    assert _kind(_generated("scn-9", refs=(("cap-find-jobs", "oc-empty"),))) == "new_outcome_class"


def test_a_known_cell_at_an_unauthored_hop_depth_is_a_new_hop_depth():
    assert _kind(_generated("scn-9", hop_depth=4)) == "new_hop_depth"


def test_a_goal_gold_never_covers_is_a_new_hop_depth_too():
    """A goal absent from gold has no authored depths, so every depth is new.

    Folding it in here rather than adding a fifth category keeps the vocabulary
    the spec fixed, and the `why` string names the goal so the reason is not lost.
    """
    kind, why = classify_novelty(_generated("scn-9", goal_id="goal-unseen"), [_gold("bench-001")])
    assert kind == "new_hop_depth"
    assert "goal-unseen" in why


def test_a_recombination_of_authored_coverage_is_spurious():
    """Last in the precedence, and a real category.

    Every cell and the (goal, hop depth) pair already appear in gold -- spread
    across two authored tasks -- so this adds no coverage axis. It looks new only
    because no single gold task overlapped it enough to pair.
    """
    gold = [
        _gold("bench-001", refs=(("cap-a", "oc-1"),) * 1),
        _gold("bench-002", refs=(("cap-b", "oc-1"),) * 1),
    ]
    scenario = _generated("scn-9", refs=(("cap-a", "oc-1"), ("cap-b", "oc-1"), ("cap-a", "oc-1")))
    kind, why = classify_novelty(scenario, gold)
    assert kind == "spurious"
    assert why


def test_the_precedence_is_capability_then_class_then_depth():
    """A scenario that is new on every axis at once must report the strongest.

    Reporting new_hop_depth for a scenario that reached a capability nobody
    authored buries the most interesting result compare-gold can produce.
    """
    scenario = _generated("scn-9", refs=(("cap-unknown", "oc-unknown"),), hop_depth=5)
    assert _kind(scenario) == "new_capability"
    assert NOVELTY_KINDS[0] == "new_capability"


def test_every_scenario_gets_exactly_one_kind_from_the_closed_vocabulary():
    for scenario in (
        _generated("a"),
        _generated("b", refs=(("cap-x", "oc-1"),)),
        _generated("c", hop_depth=1),
        _generated("d", goal_id="goal-other"),
    ):
        assert _kind(scenario) in NOVELTY_KINDS


# -- compare -----------------------------------------------------------------


def test_compare_reports_recall_over_the_gold_denominator(tmp_path):
    run = build_state(tmp_path, "emit")
    report = compare(run, minimal_gold())
    assert report["gold_denominator"] == 1
    assert report["recall"] == 1.0
    assert report["matched"][0]["scenario_id"] == "scn-001"
    assert report["unmatched_gold"] == []
    assert report["novel"] == []
    assert report["human_confirmation_required"] is True
    assert "schema_version" not in report


def test_compare_categorizes_what_matched_nothing(tmp_path):
    run = build_state(tmp_path, "emit")
    gold = minimal_gold(tasks=[_gold("bench-001", goal_id="goal-elsewhere")])
    report = compare(run, gold)
    assert report["recall"] == 0.0
    assert report["unmatched_gold"] == ["bench-001"]
    assert [entry["kind"] for entry in report["novel"]] == ["new_hop_depth"]
    assert report["novel"][0]["scenario_id"] == "scn-001"


def test_an_empty_gold_list_reports_no_recall_rather_than_a_zero(tmp_path):
    """0.0 would read as "the pipeline found none of them"."""
    run = build_state(tmp_path, "emit")
    report = compare(run, minimal_gold(tasks=[]))
    assert report["gold_denominator"] == 0
    assert report["recall"] is None


def test_compare_is_deterministic(tmp_path):
    run = build_state(tmp_path, "emit")
    assert compare(run, minimal_gold()) == compare(run, minimal_gold())


def test_the_recall_report_says_which_run_it_measured(tmp_path):
    """07-report.json and review/sample.json both carry it.

    recall.json was the one measurement output that could not say what it was
    about once it left its directory.
    """
    from rubrica.artifacts import read_json

    run = build_state(tmp_path, "emit")
    report, _ = compare_run(run, _gold_file(tmp_path))
    assert report["run_id"] == read_json(run.manifest)["run_id"]
    assert read_json(run.recall)["run_id"] == report["run_id"]


@pytest.mark.parametrize("breakage", ["absent", "malformed"])
def test_an_unreadable_scenario_list_reports_no_recall_rather_than_zero(tmp_path, breakage):
    """Absence must not read as agreement -- stability.comparability's rule, here.

    Swallowing the ArtifactError into an empty mapping made every emitted package
    look like a package whose scenario had vanished, and compare_run wrote a
    durable "Generated tasks that shipped: 0 / Recall: 0.00" that blamed the gold
    list for an artifact this tool could not read.
    """
    run = build_state(tmp_path, "emit")
    if breakage == "absent":
        run.scenarios.unlink()
    else:
        run.scenarios.write_text("{not json", encoding="utf-8")

    report, findings = compare_run(run, _gold_file(tmp_path))
    assert report["recall"] is None, "an unreadable suite is not a suite that matched nothing"
    assert report["generated_total"] is None
    assert report["unreadable"]
    assert "02-scenarios.json" in report["unreadable"]
    assert report["unmatched_gold"] == [], "the gold list must not be blamed"

    named = [f for f in findings if f.artifact == run.scenarios]
    assert len(named) == 1, findings
    assert "02-scenarios.json" in str(named[0])

    text = run.recall_md.read_text(encoding="utf-8")
    assert "- **Recall:** not applicable" in text
    assert "- **Generated tasks that shipped:** not readable" in text
    assert "No recall is reported" in text


def test_a_spurious_explanation_claims_nothing_about_how_many_tasks_covered_it(tmp_path):
    """The `why` string reaches recall.md, which a human reads.

    It used to say the coverage was "spread across more than one" authored task.
    One gold task whose cells are a strict superset of the scenario's -- jaccard
    1/3, below the match floor -- produces the same classification and makes that
    claim false.
    """
    scenario = _generated("scn-001", refs=(("cap-a", "oc-1"),))
    gold = [_gold("bench-001", refs=(("cap-a", "oc-1"), ("cap-b", "oc-1"), ("cap-c", "oc-1")))]
    kind, why = classify_novelty(scenario, gold)
    assert kind == "spurious"
    assert "more than one" not in why
    assert assign_matches(gold, [scenario])[0] == [], "the pair must really be below the floor"


# -- render ------------------------------------------------------------------


def test_the_rendered_report_states_the_noise_caveat_with_the_real_denominator(tmp_path):
    """Mandated by design spec section 7, and derived rather than boilerplate.

    A recall number without this sentence beside it will be optimized, and with a
    denominator of ten it is ten points per task.
    """
    run = build_state(tmp_path, "emit")
    text = render(compare(run, minimal_gold(tasks=[_gold(f"bench-{i:03d}") for i in range(10)])))
    assert "denominator of 10" in text
    assert "noise" in text
    assert "not a metric to optimize" in text


def test_the_caveat_changes_with_the_denominator(tmp_path):
    run = build_state(tmp_path, "emit")
    text = render(compare(run, minimal_gold()))
    assert "denominator of 1" in text
    assert "denominator of 10" not in text


def test_an_empty_gold_list_renders_a_different_sentence(tmp_path):
    run = build_state(tmp_path, "emit")
    text = render(compare(run, minimal_gold(tasks=[])))
    assert "no gold tasks" in text
    assert "noise" not in text


def test_the_rendered_report_says_matches_need_human_confirmation(tmp_path):
    run = build_state(tmp_path, "emit")
    assert "human confirmation" in render(compare(run, minimal_gold()))


def test_every_novel_scenario_appears_in_the_rendering(tmp_path):
    run = build_state(tmp_path, "emit")
    gold = minimal_gold(tasks=[_gold("bench-001", goal_id="goal-elsewhere")])
    text = render(compare(run, gold))
    assert "scn-001" in text
    assert "new_hop_depth" in text


# -- compare_run's /novel finding ---------------------------------------------


def _scenario_doc(sid, refs):
    return {
        "id": sid,
        "round": 1,
        "goal_id": "goal-triage",
        "actor_id": "act-sre",
        "title": f"title for {sid}",
        "user_intent": "intent",
        "hop_depth": 2,
        "capability_refs": [{"capability_id": c, "outcome_class_id": o} for c, o in refs],
        "discriminating_fact": "fact",
        "status": "active",
        # A real hole ref, not []: 02-scenarios.json is held to its schema before
        # compare-gold uses it (T-70), and the schema wants at least one.
        "provenance": {
            "hole_refs": [f"cell:{c}/{o}" for c, o in refs],
            "claim_ids": ["clm-001"],
            "round": 1,
        },
    }


def _emitted_run(tmp_path, scenario_refs):
    """A run with one emitted package per (sid, refs) pair in scenario_refs.

    Builds only what emit_run reads (world model, scenario list, seed,
    expected, verdict) plus the manifest -- there is no coverage document here
    because nothing in this test reads one. The manifest is here because
    compare reads it before anything else, the way smoke_run does: a directory
    without one is not a run, and compare_run must not write recall.json into
    one.
    """
    run = RunPaths(tmp_path)
    run.root.mkdir(parents=True, exist_ok=True)
    write_json(run.manifest, minimal_manifest())
    write_json(run.world_model, minimal_world_model())
    write_json(
        run.scenarios,
        minimal_scenarios(scenarios=[_scenario_doc(sid, refs) for sid, refs in scenario_refs]),
    )
    for sid, _refs in scenario_refs:
        write_json(run.seed(sid), minimal_seed())
        write_json(run.expected(sid), minimal_expected(scenario_id=sid))
        write_json(run.verdict(sid), minimal_verdict(scenario_id=sid))
    emitted, findings = emit_run(run)
    assert findings == [], findings
    assert sorted(emitted) == sorted(sid for sid, _ in scenario_refs)
    return run


def test_the_novel_finding_names_only_the_spurious_entries_not_every_novel_one(tmp_path):
    """The /novel finding is a filter over report["novel"], not a pass-through.

    Three single-cell gold tasks, spread so no one of them alone clears the
    match floor against a scenario that recombines all three -- that scenario
    is spurious. scn-new-cap reaches a capability none of them touch, so it is
    new_capability, not spurious. Without a fixture that puts both kinds in the
    same run, a filter that let every novel entry through -- reporting the
    new_capability scenario as if it added no coverage axis -- would pass every
    other test in this file untouched.
    """
    gold = minimal_gold(
        tasks=[
            _gold("bench-001", refs=(("cap-a", "oc-1"),)),
            _gold("bench-002", refs=(("cap-b", "oc-1"),)),
            _gold("bench-003", refs=(("cap-c", "oc-1"),)),
        ]
    )
    run = _emitted_run(
        tmp_path,
        [
            ("scn-spurious", (("cap-a", "oc-1"), ("cap-b", "oc-1"), ("cap-c", "oc-1"))),
            ("scn-new-cap", (("cap-z", "oc-1"),)),
        ],
    )
    gold_path = tmp_path / "gold.json"
    write_json(gold_path, gold)

    report, findings = compare_run(run, gold_path)
    assert {entry["scenario_id"]: entry["kind"] for entry in report["novel"]} == {
        "scn-spurious": "spurious",
        "scn-new-cap": "new_capability",
    }

    novel_findings = [f for f in findings if f.pointer == "/novel"]
    assert len(novel_findings) == 1
    assert "scn-spurious" in novel_findings[0].message
    assert "scn-new-cap" not in novel_findings[0].message


# T-69: a 02-scenarios.json that parses but is the wrong shape escaped
# recall.generated_tasks as AttributeError/TypeError/KeyError -- an [internal] line naming
# the run folder, not the file. It must give the same outcome as one that does not
# parse at all.
def _with_hop_depths(doc, depths):
    """`doc` with its scenarios' hop_depths set to `depths`, in order.

    The emit-state run lists one scenario, so a depth past the first is set on a
    copy of it under the next id (scn-002, ...); every other field stays valid.
    """
    listed = [dict(scenario) for scenario in doc["scenarios"]]
    while len(listed) < len(depths):
        listed.append({**listed[0], "id": f"scn-{len(listed) + 1:03d}"})
    for scenario, depth in zip(listed, depths, strict=False):
        scenario["hop_depth"] = depth
    return {**doc, "scenarios": listed}


def _compare_cli(run, gold, capsys):
    from rubrica.cli import main

    code = main(["compare-gold", "--run", str(run.root), "--gold", str(gold)])
    return code, capsys.readouterr().out


@pytest.mark.parametrize(
    "mutate",
    [
        lambda doc: [],
        lambda doc: {**doc, "scenarios": ["scn-001", *doc["scenarios"]]},
        lambda doc: {
            **doc,
            "scenarios": [{k: v for k, v in doc["scenarios"][0].items() if k != "id"}],
        },
        # T-70: fields past the shape checks, caught by the scenarios schema.
        lambda doc: _with_hop_depths(doc, [[1]]),
        lambda doc: _with_hop_depths(doc, [None, 2]),
    ],
    ids=["list-document", "string-entry", "entry-without-id", "hop-depth-list", "hop-depth-null"],
)
def test_a_malformed_scenario_list_is_named_like_an_unreadable_one(tmp_path, capsys, mutate):
    from rubrica.artifacts import read_json

    gold = _gold_file(tmp_path)
    baseline = build_state(tmp_path / "baseline", "emit")
    baseline.scenarios.write_text("{not json", encoding="utf-8")
    want_code, want_out = _compare_cli(baseline, gold, capsys)

    run = build_state(tmp_path / "run", "emit")
    write_json(run.scenarios, mutate(read_json(run.scenarios)))
    code, out = _compare_cli(run, gold, capsys)

    assert code == want_code, out
    assert "[internal]" not in out
    named = [line for line in out.splitlines() if line.startswith(f"[recall] {run.scenarios}: ")]
    assert len(named) == 1, out
    want = f"[recall] {baseline.scenarios}: "
    assert any(line.startswith(want) for line in want_out.splitlines()), want_out

    report = read_json(run.recall)
    assert report["recall"] is None
    assert "02-scenarios.json" in report["unreadable"]


# T-72: a scenarios schema that cannot be loaded is a misconfigured run. It used
# to be reported as a fault in 02-scenarios.json -- exit 1, and a recall.md on
# disk saying "Repair 02-scenarios.json" about a file that was fine.
@pytest.mark.parametrize("how", ["missing", "unresolvable-ref"])
def test_an_unusable_scenarios_schema_is_exit_two_and_writes_nothing(
    tmp_path, capsys, monkeypatch, how
):
    import shutil

    from rubrica.validate import ARTIFACT_SCHEMAS, schema_dir

    gold = _gold_file(tmp_path)
    run = build_state(tmp_path / "run", "emit")
    root = tmp_path / "schemas"
    shutil.copytree(schema_dir(), root)
    path = root / ARTIFACT_SCHEMAS["scenarios"]
    if how == "missing":
        path.unlink()
    else:
        text = path.read_text("utf-8")
        assert '"#/$defs/scenario"' in text
        path.write_text(text.replace('"#/$defs/scenario"', '"absent-0.1.json#/x"'), "utf-8")
    monkeypatch.setenv("RUBRICA_SCHEMA_DIR", str(root))

    from rubrica.cli import main

    code = main(["compare-gold", "--run", str(run.root), "--gold", str(gold)])
    captured = capsys.readouterr()
    assert code == 2, captured
    assert captured.out == "", captured.out
    errors = [line for line in captured.err.splitlines() if line.strip()]
    assert len(errors) == 1, captured.err
    assert str(root) in errors[0]
    assert "02-scenarios.json" not in errors[0]
    assert not run.recall.exists()
    assert not run.recall_md.exists()


def test_a_valid_run_still_compares_with_the_normal_schemas(tmp_path, capsys):
    gold = _gold_file(tmp_path)
    run = build_state(tmp_path / "run", "emit")
    code, out = _compare_cli(run, gold, capsys)
    assert code in (0, 1), out
    assert f"[recall] {run.scenarios}" not in out
    assert run.recall.exists()


# -- T-77: the largest-matching step stays fast and keeps the same answer -----


def _brute_force(gold, generated):
    """Every one-to-one matching, ranked by the three documented levels.

    Most pairs, then the largest total overlap (summed as the same exact
    six-place integers the code uses, so float addition cannot reorder a tie),
    then -- reading gold tasks in id order -- the smallest scenario id for the
    first gold task that differs, where any scenario beats none.
    -> (the winning pairs, how many matchings tie it on size and overlap).
    """
    candidates = {}
    for g in gold:
        for s in generated:
            score = _pair_score(g, s)
            if score is not None:
                candidates.setdefault(g["id"], []).append((s["id"], score))
    gold_ids = sorted(candidates)
    ranked = []

    def walk(index, used, picked):
        if index == len(gold_ids):
            key = (
                -len(picked),
                -sum(round(score * 10**6) for _, _, score in picked),
                tuple(
                    (0, dict((g, s) for g, s, _ in picked)[g])
                    if g in {p[0] for p in picked}
                    else (1, "")
                    for g in gold_ids
                ),
            )
            ranked.append((key, sorted((g, s) for g, s, _ in picked)))
            return
        gold_id = gold_ids[index]
        walk(index + 1, used, picked)
        for scenario_id, score in candidates[gold_id]:
            if scenario_id not in used:
                walk(index + 1, used | {scenario_id}, [*picked, (gold_id, scenario_id, score)])

    walk(0, frozenset(), [])
    key, pairs = min(ranked)
    return pairs, sum(other[:2] == key[:2] for other, _ in ranked)


def test_the_matching_equals_a_brute_force_search_over_every_one_to_one_matching():
    """T-77 folded the id tie-break into the weights and solves each linked group
    once, instead of re-solving per candidate pair. This pins that the answer did
    not move: on many small random cases -- a tiny cell pool and two goals, so
    equal sizes and equal overlaps are common -- it equals an exhaustive search.
    """
    rng = random.Random(77)
    pool = [(f"cap-{c}", "oc-1") for c in "abc"]
    ties = 0
    for _ in range(600):

        def task(make, tid):
            refs = tuple(rng.sample(pool, rng.randint(1, 2)))
            return make(tid, goal_id=rng.choice(("goal-1", "goal-2")), refs=refs)

        gold = [task(_gold, f"bench-{i}") for i in range(rng.randint(0, 5))]
        generated = [task(_generated, f"scn-{i}") for i in range(rng.randint(0, 5))]
        rng.shuffle(gold)
        rng.shuffle(generated)
        expected, tied = _brute_force(gold, generated)
        matches, unmatched_gold, unmatched_generated = assign_matches(gold, generated)
        assert [(m["gold_id"], m["scenario_id"]) for m in matches] == expected
        assert unmatched_gold == sorted({g["id"] for g in gold} - {g for g, _ in expected})
        assert [s["id"] for s in unmatched_generated] == sorted(
            {s["id"] for s in generated} - {s for _, s in expected}
        )
        ties += tied > 1
    assert ties > 100, "the random cases must actually exercise the tie-breaks"


def test_a_large_single_goal_bench_and_suite_match_quickly():
    """T-76 re-solved once per candidate pair, which grew about with N^4: 80 gold
    tasks against 80 scenarios took 2.6s and 160 did not finish in 120s, while a
    real emitted suite had 282 tests. Here 150 same-goal gold tasks meet 300
    scenarios whose three-of-five cells overlap enough to pair densely.
    """
    rng = random.Random(150)
    pool = [(f"cap-{c}", "oc-1") for c in "abcde"]
    gold = [_gold(f"bench-{i:03}", refs=tuple(rng.sample(pool, 3))) for i in range(150)]
    generated = [_generated(f"scn-{i:03}", refs=tuple(rng.sample(pool, 3))) for i in range(300)]
    started = time.perf_counter()
    matches, unmatched_gold, _ = assign_matches(gold, generated)
    elapsed = time.perf_counter() - started
    assert len(matches) == 150 and unmatched_gold == []
    # Measured about 0.9s on a laptop; the old code did not finish in 60s. The
    # limit is over ten times the measured time so a loaded machine stays green.
    assert elapsed < 10, f"assign_matches took {elapsed:.2f}s"


# -- T-230: a run with no emitted suite is a finding, not a recall of 0.00 -----


def test_a_run_with_no_suite_names_06_suite_and_writes_nothing(tmp_path, capsys):
    """Before emit, an empty suite would have read as "matched nothing".

    compare used to save recall 0.00 and an /unmatched_gold finding that blamed
    the gold list for a suite that was never emitted.
    """
    gold = _gold_file(tmp_path)
    run = build_state(tmp_path / "run", "challenge")
    assert not run.suite_dir.exists()

    code, out = _compare_cli(run, gold, capsys)
    assert code == 1, out
    findings = [line for line in out.splitlines() if line.startswith("[recall]")]
    assert len(findings) == 1, out
    # stdout is the finding and nothing else: no recall.md path naming a file
    # this call never wrote.
    assert out.strip().splitlines() == findings, out
    assert str(run.recall_md) not in out
    assert str(run.suite_dir) in findings[0]
    assert "emit must run before compare-gold" in findings[0]
    assert "unmatched_gold" not in out
    assert not run.recall.exists()
    assert not run.recall_md.exists()


def test_a_run_with_no_suite_leaves_an_older_measurement_untouched(tmp_path, capsys):
    run = build_state(tmp_path / "run", "emit")
    gold = _gold_file(tmp_path)
    compare_run(run, gold)
    before_json = run.recall.read_bytes()
    before_md = run.recall_md.read_bytes()
    import shutil

    shutil.rmtree(run.suite_dir)
    report, findings = compare_run(run, gold)
    assert [f.artifact for f in findings] == [run.suite_dir]
    assert report["recall"] is None
    assert run.recall.read_bytes() == before_json
    assert run.recall_md.read_bytes() == before_md
    # Nor does the CLI point at the stale report as if it were this call's.
    code, out = _compare_cli(run, gold, capsys)
    assert code == 1, out
    assert str(run.recall_md) not in out
    assert run.recall_md.read_bytes() == before_md


def test_an_unreadable_suite_is_a_usage_error(tmp_path, capsys):
    gold = _gold_file(tmp_path)
    run = build_state(tmp_path / "run", "emit")
    run.suite_dir.chmod(0)
    try:
        code, out = _compare_cli(run, gold, capsys)
    finally:
        run.suite_dir.chmod(0o755)
    assert code == 2, out
    assert not run.recall.exists()
    assert not run.recall_md.exists()


def test_an_emitted_run_still_measures_recall(tmp_path):
    run = build_state(tmp_path / "run", "emit")
    report, findings = compare_run(run, _gold_file(tmp_path))
    assert report["generated_total"] and report["generated_total"] > 0
    assert report["recall"] is not None
    assert run.recall.exists() and run.recall_md.exists()
    assert all(f.artifact != run.suite_dir for f in findings)
