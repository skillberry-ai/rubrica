"""The console's job runner, driven against real toy runs with a fake dispatcher.

The fake stands in for `scripts/dispatch-stage.sh` and nothing else: it copies
the artifact a stage would write out of a complete toy run, prints the closing
`cost` line the real script prints, and can be told to fail. Everything around
it is real -- the `rubrica` CLI for every gate, seal and record, the toy fixture
for every artifact -- so a step this suite calls clean is one the real gates
called clean.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import textwrap
import threading
import time
import types
from dataclasses import replace
from pathlib import Path

import pytest
from rubrica_console import credentials, dispatch, pipeline
from rubrica_console import jobs as jobs_mod
from rubrica_console.jobs import (
    CANCELLED,
    FAILED,
    HALTED,
    INTERRUPTED,
    SUCCEEDED,
    Console,
    ConsoleError,
    Job,
    Options,
    _Stop,
)

from rubrica import cli as rubrica_cli
from rubrica import fixes, refs, rulings, skills, trials
from rubrica.artifacts import read_json, write_json
from rubrica.calibrate_stage import calibrate_run
from rubrica.paths import RunPaths
from tests.harness_run import (
    build_toy_trials_run,
    render_toy_files,
    write_harness_run,
    write_reference_harness_run,
)
from tests.toy import build_toy_run
from tests.toy_artifact import (
    ARTIFACT_SIDS,
    build_toy_artifact_run,
    reference_b_below_1,
    render_raises_over_two_lines,
    ship_judge_copy,
    toy_artifact_answers,
    toy_artifact_verdict,
)
from tests.toy_fix import checked, fix_task, write_check
from tests.unit.test_trials import _reference_a, _three_trials, _write

_SKILLS = Path(__file__).resolve().parents[2] / "src" / "rubrica" / "skills"

# Where each stage's output lives, so the fake can copy it from the reference run.
_FAKE = textwrap.dedent(
    """\
    import json, os, shutil, sys, time
    from pathlib import Path

    stage, run = sys.argv[1], Path(sys.argv[2])
    member = sys.argv[3] if len(sys.argv) > 3 else None
    ref = Path(os.environ["FAKE_REF"])
    log = Path(os.environ["FAKE_LOG"])
    with log.open("a") as fh:
        fh.write(json.dumps({
            "stage": stage, "member": member, "start": time.time(),
            "findings": os.environ.get("RUBRICA_FINDINGS_FILE"),
            "findings_text": (Path(os.environ["RUBRICA_FINDINGS_FILE"]).read_text()
                              if os.environ.get("RUBRICA_FINDINGS_FILE") else None),
            "reseed": os.environ.get("RUBRICA_RESEED"),
            "reject": os.environ.get("RUBRICA_REJECT"),
            "fix": os.environ.get("RUBRICA_FIX"),
            "model": os.environ.get("RUBRICA_MODEL"),
            "token": os.environ.get("ANTHROPIC_AUTH_TOKEN"),
            "api_key": os.environ.get("ANTHROPIC_API_KEY"),
            "base_url": os.environ.get("ANTHROPIC_BASE_URL"),
            "headers": os.environ.get("ANTHROPIC_CUSTOM_HEADERS"),
            "skills_dir": os.environ.get("RUBRICA_SKILLS_DIR"),
        }) + "\\n")
    time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
    key = f"{stage}:{member}" if member else stage
    if key in os.environ.get("FAKE_EXIT2", "").split():
        print("refusing", file=sys.stderr); sys.exit(2)
    if key in os.environ.get("FAKE_EXIT1_AFTER_SPEND", "").split():
        print(json.dumps({"type": "result", "is_error": True, "total_cost_usd": 0.4,
                          "result": "the model ran out of turns"}))
        print("cost        $0.40 over 9 turns, ceiling none")
        sys.exit(1)
    if key in os.environ.get("FAKE_FAIL", "").split():
        # The shape a refused call leaves: a result line with is_error, no spend.
        print(json.dumps({"type": "result", "is_error": True, "total_cost_usd": 0,
                          "result": "Failed to authenticate. API Error: 401"}))
        sys.exit(1)
    single = {
        "reconcile-subjects": "01-subjects.json",
        "reconcile-capabilities": "01-capabilities.json",
        "reconcile-outcomes": "01-outcomes.json",
        "reconcile-entities": "01-entities.json",
        "reconcile-goals": "01-goals.json",
        "reconcile-gaps": "01-gaps.json",
        "reconcile-services": "01-services.json",
        "triage-objective": "00-objective.json",
        "triage-audit": "00-audit.json",
        # A folder: copied from a reference run that was emitted with --format aeh.
        "emit": "06-dataset",
    }
    fanned = {
        "extract": "01-claims/{}.json",
        "reconcile-contradict": "01-contradictions/{}.json",
        "triage-rule": "00-dispositions/{}.json",
        "challenge": "05-verdicts/{}.json",
    }
    rel = single.get(stage) or (fanned[stage].format(member) if stage in fanned else None)
    if stage == "propose":
        rel = next(str(p.relative_to(ref)) for p in ref.glob(f"02-scenarios/round-*/{member}.json"))
    if stage == "score":
        rel = sorted(str(p.relative_to(ref)) for p in ref.glob("03-score/round-*.json"))[-1]
    if stage == "instantiate":
        rel = f"04-instances/{member}"
    bad = key in os.environ.get("FAKE_BAD", "").split() and (
        not os.environ.get("RUBRICA_FINDINGS_FILE")
        or key in os.environ.get("FAKE_BAD_ON_REPAIR", "").split()
    )
    dst = run / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if bad:
        dst.write_text("{}")
    elif (ref / rel).is_dir():
        shutil.copytree(ref / rel, dst, dirs_exist_ok=True)
    else:
        shutil.copyfile(ref / rel, dst)
    use = {"type": "tool_use", "name": "Write", "input": {"file_path": str(dst)}}
    print(json.dumps({"type": "assistant", "message": {"content": [use]}}))
    print("transcript  /dev/null")
    if os.environ.get("FAKE_SKILLS_DIR"):
        # The summary line the real script prints: the SKILL.md the prompt named.
        print(f"skill       {os.environ['FAKE_SKILLS_DIR']}/rb-{stage}/SKILL.md")
    print("cost        $0.25 over 3 turns, ceiling none")
    """
)


@pytest.fixture(scope="module")
def reference(tmp_path_factory) -> Path:
    """A complete toy run: the source of every artifact the fake writes."""
    return build_toy_run(tmp_path_factory.mktemp("ref")).root


@pytest.fixture
def fake(tmp_path, reference, monkeypatch) -> dict:
    # A fake checkout: the console takes the skill set from the dispatch script's
    # own repo (`<repo>/scripts/x.sh` -> `<repo>/src/rubrica/skills`), as the real
    # script does, so the fake needs one beside it.
    checkout = tmp_path / "checkout"
    shutil.copytree(_SKILLS, checkout / "src" / "rubrica" / "skills")
    (checkout / "scripts").mkdir()
    script = checkout / "scripts" / "fake-dispatch.sh"
    py = tmp_path / "fake.py"
    py.write_text(_FAKE, encoding="utf-8")
    script.write_text(f'#!/usr/bin/env bash\nexec "{os.sys.executable}" "{py}" "$@"\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "fake.log"
    monkeypatch.setenv("FAKE_REF", str(reference))
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.delenv("RUBRICA_SKILLS_DIR", raising=False)
    for var in (
        "FAKE_FAIL",
        "FAKE_BAD",
        "FAKE_BAD_ON_REPAIR",
        "FAKE_EXIT2",
        "FAKE_SLEEP",
        "FAKE_EXIT1_AFTER_SPEND",
        "FAKE_SKILLS_DIR",
    ):
        monkeypatch.delenv(var, raising=False)
    return {"script": script, "log": log, "skills": checkout / "src" / "rubrica" / "skills"}


def _calls(fake) -> list[dict]:
    try:
        return [json.loads(line) for line in fake["log"].read_text().splitlines()]
    except FileNotFoundError:
        return []


def _store(tmp_path) -> credentials.Store:
    store = credentials.Store(tmp_path / "creds" / "console-credentials.json")
    store.save(
        credentials.Credentials(
            base_url="https://gateway.example/anthropic",
            secret="console-token-1234",
            headers={"x-gateway-token": "hdr-5678"},
        )
    )
    return store


def _console(tmp_path, runs_dir, fake, **kw) -> Console:
    kw.setdefault("credentials", _store(tmp_path))
    return Console(runs_dir, tmp_path / "lab", dispatch_script=fake["script"], **kw)


OPTS = Options(model="test-model", effort="medium")


@pytest.fixture
def intake_run(tmp_path):
    run = build_toy_run(tmp_path / "runs", upto="intake")
    return run


def _status(console, name) -> dict[str, str]:
    return {s.id: s.status for s in console.steps(name)}


def test_run_to_gate_drives_the_world_model_band_and_stops_at_gate_1(tmp_path, fake, intake_run):
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    job = console.wait(console.run_to_gate(name, OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    assert "Gate 1" in job.message
    status = _status(console, name)
    assert status["gate-1"] == pipeline.READY
    assert all(
        v == pipeline.DONE for k, v in status.items() if k != "gate-1" and not k.startswith("round")
    ), status
    # record-stage ran with the model the dispatch used.
    stages = json.loads(intake_run.manifest.read_text())["stages"]
    assert stages["extract"]["model"] == "test-model"
    assert stages["reconcile-services"]["effort"] == "medium"
    # Every fan-out member got its own id and nothing else.
    members = [c["member"] for c in _calls(fake) if c["stage"] == "extract"]
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    assert sorted(members) == sorted(inputs)
    assert job.cost == pytest.approx(0.25 * len(_calls(fake)))


def _candidate_skills(tmp_path) -> Path:
    """A copy of the shipped skills with every SKILL.md changed, so its digests differ."""
    copy = tmp_path / "candidate-skills"
    shutil.copytree(skills.skills_dir(), copy)
    for path in copy.glob("rb-*/SKILL.md"):
        path.write_text(path.read_text(encoding="utf-8") + "\n<!-- candidate -->\n")
    return copy


def test_record_stage_hashes_the_skill_the_dispatch_said_it_prompted_from(
    tmp_path, fake, intake_run, monkeypatch
):
    """The recorded digest must describe the prompt that was sent.

    The dispatch reports a candidate tree's SKILL.md while the console's own
    process sees no RUBRICA_SKILLS_DIR, so a console still resolving the path for
    itself records the shipped file's digest and this goes red.
    """
    copy = _candidate_skills(tmp_path)
    monkeypatch.setenv("FAKE_SKILLS_DIR", str(copy))
    monkeypatch.delenv("RUBRICA_SKILLS_DIR", raising=False)
    console = _console(tmp_path, intake_run.root.parent, fake)
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=60)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    recorded = json.loads(intake_run.manifest.read_text())["stages"]["extract"]["skill_sha256"]
    assert recorded == skills.skill_sha256(copy / "rb-extract" / "SKILL.md")
    assert recorded != skills.skill_sha256(skills.skills_dir() / "rb-extract" / "SKILL.md")


def test_without_a_reported_skill_the_console_records_the_shipped_one(
    tmp_path, fake, intake_run, monkeypatch
):
    """The fallback: a dispatch that printed no `skill` line records as before."""
    monkeypatch.delenv("RUBRICA_SKILLS_DIR", raising=False)
    console = _console(tmp_path, intake_run.root.parent, fake)
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    recorded = json.loads(intake_run.manifest.read_text())["stages"]["extract"]["skill_sha256"]
    assert recorded == skills.skill_sha256(skills.skills_dir() / "rb-extract" / "SKILL.md")


def test_gate_0_records_a_triage_pass_against_the_skill_it_was_dispatched_with(tmp_path, fake):
    run = build_toy_run(tmp_path / "runs", upto="triage-seal")
    copy = _candidate_skills(tmp_path)
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    state = console._state(name)
    state.data["used"]["triage-objective"] = {"model": "m1", "effort": "low"}
    state.data["skills"]["triage-objective"] = str(copy / "rb-triage-objective" / "SKILL.md")
    job = console.approve_gate(name, 0, "admit what triage chose")
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    entry = json.loads(run.manifest.read_text())["stages"]["triage-objective"]
    assert entry["skill_sha256"] == skills.skill_sha256(copy / "rb-triage-objective" / "SKILL.md")


def _as_dispatched(console, name: str, stage: str, opts: Options) -> None:
    """Say a member put on disk by hand came from a dispatch with `opts` and the
    shipped skill, so a Run may resume the rest (T-228 refuses an unknown one)."""
    state = console._state(name)
    skill = console._skill_used(name, stage)
    with console._lock:
        state.data["dispatched"][stage] = {"model": opts.model, "effort": opts.effort}
        state.data["skill_digests"][stage] = hashlib.sha256(skill.read_bytes()).hexdigest()
        state.save()


def test_a_fan_out_runs_only_its_missing_members(tmp_path, fake, intake_run, reference):
    first = json.loads(intake_run.manifest.read_text())["inputs"][0]["artifact_id"]
    intake_run.claims_dir.mkdir(exist_ok=True)
    shutil.copyfile(reference / "01-claims" / f"{first}.json", intake_run.claims(first))
    console = _console(tmp_path, intake_run.root.parent, fake)
    _as_dispatched(console, intake_run.root.name, "extract", OPTS)
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    assert first not in [c["member"] for c in _calls(fake)]


def test_no_more_than_max_parallel_dispatches_run_at_once(tmp_path, fake, intake_run, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "0.4")
    console = _console(tmp_path, intake_run.root.parent, fake, max_parallel=1)
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    starts = sorted(c["start"] for c in _calls(fake))
    assert len(starts) >= 2
    # With a cap of one, each dispatch starts after the previous one slept.
    assert all(b - a >= 0.35 for a, b in zip(starts, starts[1:], strict=False))


def test_findings_fail_the_step_and_repair_sends_each_member_its_own_lines(
    tmp_path, fake, intake_run, monkeypatch
):
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    bad = inputs[0]
    monkeypatch.setenv("FAKE_BAD", f"extract:{bad}")
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    job = console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    assert job.status == FAILED
    assert "finding" in job.message
    # The page shows the findings themselves, verbatim, without a log click.
    shown = console.view(job)["findings"]
    assert shown and all(bad in line for line in shown)
    assert _status(console, name)["extract"] == pipeline.FAILED
    # Run-to-gate refuses to walk past an open failure.
    with pytest.raises(ConsoleError):
        console.run_to_gate(name, OPTS)

    repaired = console.wait(console.run_step(name, "extract", OPTS, repair=True).id, timeout=60)
    assert repaired.status == SUCCEEDED, repaired.message
    repair_calls = [c for c in _calls(fake) if c["findings"]]
    assert [c["member"] for c in repair_calls] == [bad]
    # Its lines, verbatim from the gate, and only lines that name it.
    assert bad in repair_calls[0]["findings_text"]
    assert all(bad in ln for ln in repair_calls[0]["findings_text"].splitlines())
    assert _status(console, name)["extract"] == pipeline.DONE


def _failed_extract(tmp_path, fake, intake_run, monkeypatch, extra: str):
    """extract failed on one member's claims, with `extra` added to its findings file."""
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    bad = inputs[0]
    monkeypatch.setenv("FAKE_BAD", f"extract:{bad}")
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    job = console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    assert job.status == FAILED
    findings = Path(console._state(name).data["failed"]["extract"])
    original = findings.read_text(encoding="utf-8")
    assert any(bad in ln for ln in original.splitlines())
    findings.write_text(original + extra + "\n", encoding="utf-8")
    return console, name, bad, findings, original


def _stopped_extract(tmp_path, fake, intake_run, reference):
    """extract's check-refs failed on one member line and one world-model line, and the
    repair asked for then stopped on the world-model line (T-224). Built through the real
    gates, not an edited findings file: one member's claims, already on disk, declare the
    wrong artifact_id, and a world model is present that cites no claim from another input.
    """
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    bad, uncited = inputs[0], inputs[1]
    intake_run.claims_dir.mkdir(exist_ok=True)
    claims = json.loads((reference / "01-claims" / f"{bad}.json").read_text())
    claims["artifact_id"] = "wrong"
    intake_run.claims(bad).write_text(json.dumps(claims), encoding="utf-8")
    bad_ids = [c["id"] for c in claims["claims"]]
    uncited_claims = json.loads((reference / "01-claims" / f"{uncited}.json").read_text())
    world = (reference / "01-world-model.json").read_text()
    for claim in uncited_claims["claims"]:
        world = world.replace(f'"{claim["id"]}"', f'"{bad_ids[0]}"')
    intake_run.world_model.write_text(world, encoding="utf-8")

    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    _as_dispatched(console, name, "extract", OPTS)
    failed = console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    assert failed.status == FAILED, failed.message
    lines = Path(console._state(name).data["failed"]["extract"]).read_text().splitlines()
    member_line = next(ln for ln in lines if f"01-claims/{bad}.json" in ln)
    world_line = next(ln for ln in lines if "01-world-model.json" in ln)
    assert uncited in world_line and len(lines) == 2

    calls_before = len(_calls(fake))
    stopped = console.wait(console.run_step(name, "extract", OPTS, repair=True).id, timeout=60)
    assert stopped.status == FAILED, stopped.message
    assert "1 finding line(s) name no member" in stopped.message
    assert world_line in stopped.message
    assert "repair was not spent" in stopped.message
    assert "re-runs the step's checks first" in stopped.message
    listing = console._state(name).home / "repair" / stopped.id / "unrouted.txt"
    assert listing.read_text(encoding="utf-8").splitlines() == [world_line]
    assert len(_calls(fake)) == calls_before
    assert console._state(name).data["attempts"]["extract"] == 1
    console._check_runnable(name, pipeline.find(console.steps(name), "extract"), OPTS, repair=True)
    return console, name, bad, uncited, member_line, world_line, calls_before


def test_a_waived_world_model_line_lets_the_repair_route_the_member_line(
    tmp_path, fake, intake_run, reference
):
    """T-225: the repair re-read the findings saved at the first failure, so a waiver
    made after T-224's stop never reached it and Repair stopped on the same line again."""
    console, name, bad, uncited, member_line, world_line, _ = _stopped_extract(
        tmp_path, fake, intake_run, reference
    )
    waived = console.wait(
        console.waive(name, "claim-utilisation", uncited, "intake", "out of domain").id,
        timeout=60,
    )
    assert waived.status == SUCCEEDED, waived.message
    repaired = console.wait(console.run_step(name, "extract", OPTS, repair=True).id, timeout=60)
    assert repaired.status == SUCCEEDED, repaired.message
    repair_calls = [c for c in _calls(fake) if c["findings"]]
    assert [c["member"] for c in repair_calls] == [bad]
    assert repair_calls[0]["findings_text"].splitlines() == [member_line]
    assert console._state(name).data["attempts"]["extract"] == 2
    assert _status(console, name)["extract"] == pipeline.DONE


def test_a_repair_whose_checks_now_pass_dispatches_nothing_and_keeps_the_repair(
    tmp_path, fake, intake_run, reference
):
    console, name, bad, _, _, _, calls_before = _stopped_extract(
        tmp_path, fake, intake_run, reference
    )
    # The owner fixes both artifacts by hand.
    shutil.copyfile(reference / "01-claims" / f"{bad}.json", intake_run.claims(bad))
    shutil.copyfile(reference / "01-world-model.json", intake_run.world_model)
    job = console.wait(console.run_step(name, "extract", OPTS, repair=True).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    assert "checks now pass" in job.message and "not spent" in job.message
    assert len(_calls(fake)) == calls_before
    state = console._state(name)
    assert "extract" not in state.data["failed"]
    assert state.data["attempts"]["extract"] == 1
    assert _status(console, name)["extract"] == pipeline.DONE


def _stages(run) -> dict:
    return json.loads(run.manifest.read_text()).get("stages", {})


def test_a_recheck_records_the_dispatch_model_not_the_repair_request(
    tmp_path, fake, intake_run, reference
):
    """T-226: the re-check dispatches nothing, so the repair request's model and effort
    describe no member; recording them put a model that never ran in manifest.stages."""
    console, name, bad, _, _, _, calls_before = _stopped_extract(
        tmp_path, fake, intake_run, reference
    )
    assert console._state(name).data["dispatched"]["extract"] == {
        "model": "test-model",
        "effort": "medium",
    }
    shutil.copyfile(reference / "01-claims" / f"{bad}.json", intake_run.claims(bad))
    shutil.copyfile(reference / "01-world-model.json", intake_run.world_model)
    other = Options(model="other-model", effort="high")
    job = console.wait(console.run_step(name, "extract", other, repair=True).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    assert len(_calls(fake)) == calls_before
    recorded = _stages(intake_run)["extract"]
    assert (recorded["model"], recorded["effort"]) == ("test-model", "medium")
    used = console._state(name).data["used"]["extract"]
    assert used == {"model": "test-model", "effort": "medium"}


def test_a_recheck_with_no_saved_dispatch_records_nothing_and_says_why(
    tmp_path, fake, intake_run, reference
):
    console, name, bad, _, _, _, calls_before = _stopped_extract(
        tmp_path, fake, intake_run, reference
    )
    state = console._state(name)
    # A ledger from before the key: the dispatch's model is unknown.
    with console._lock:
        state.data["dispatched"].clear()
        state.save()
    assert "extract" not in _stages(intake_run)
    shutil.copyfile(reference / "01-claims" / f"{bad}.json", intake_run.claims(bad))
    shutil.copyfile(reference / "01-world-model.json", intake_run.world_model)
    other = Options(model="other-model", effort="high")
    job = console.wait(console.run_step(name, "extract", other, repair=True).id, timeout=60)
    assert job.status == HALTED, job.message
    assert "could not be recorded" in job.message and "unknown" in job.message
    assert len(_calls(fake)) == calls_before
    assert "extract" not in _stages(intake_run)
    assert "extract" not in state.data["used"]
    assert state.data["attempts"]["extract"] == 1


OTHER = Options(model="other-model", effort="high")


def _partial_extract(tmp_path, fake, intake_run, monkeypatch, opts=OPTS):
    """extract dispatched with `opts`, one member spent and wrote nothing: a Run of the
    missing one is what is left. Returns the console, the run name and that member."""
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    missing = inputs[0]
    monkeypatch.setenv("FAKE_EXIT1_AFTER_SPEND", f"extract:{missing}")
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    job = console.wait(console.run_step(name, "extract", opts).id, timeout=60)
    assert job.status == FAILED, job.message
    monkeypatch.delenv("FAKE_EXIT1_AFTER_SPEND")
    step = pipeline.find(console.steps(name), "extract")
    assert step.members_todo == [missing] and step.members_done
    return console, name, missing


def test_a_resume_with_another_model_is_refused_and_the_same_model_resumes(
    tmp_path, fake, intake_run, monkeypatch
):
    """T-228: a Run dispatches only the missing members, so a second model finished the
    fan-out and manifest.stages said the second model for every member."""
    console, name, missing = _partial_extract(tmp_path, fake, intake_run, monkeypatch)
    calls_before = len(_calls(fake))
    jobs_before = len(console.jobs(name))
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "extract", OTHER)
    message = str(refused.value)
    assert "other-model" in message and "test-model" in message
    assert "high" in message and "medium" in message
    assert "from scratch" in message
    assert len(_calls(fake)) == calls_before
    assert len(console.jobs(name)) == jobs_before
    # Effort alone differing is refused too, naming only the effort.
    with pytest.raises(ConsoleError, match="effort high") as effort_only:
        console.run_step(name, "extract", Options(model="test-model", effort="high"))
    assert "model test-model" not in str(effort_only.value)

    resumed = console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    assert resumed.status == SUCCEEDED, resumed.message
    assert [c["member"] for c in _calls(fake)[calls_before:]] == [missing]
    assert all(c["model"] == "test-model" for c in _calls(fake))
    recorded = _stages(intake_run)["extract"]
    assert (recorded["model"], recorded["effort"]) == ("test-model", "medium")


def test_a_repair_asking_for_another_model_is_refused_and_keeps_the_repair(
    tmp_path, fake, intake_run, monkeypatch
):
    """Was `test_a_repair_that_dispatches_records_its_own_model`, which pinned the mix:
    one member repaired with other-model recorded other-model for the whole stage."""
    console, name, bad, findings, _ = _failed_extract(tmp_path, fake, intake_run, monkeypatch, "")
    calls_before = len(_calls(fake))
    job = console.wait(console.run_step(name, "extract", OTHER, repair=True).id, timeout=60)
    assert job.status == HALTED, job.message
    assert "other-model" in job.message and "test-model" in job.message
    assert "from scratch" in job.message
    assert len(_calls(fake)) == calls_before
    state = console._state(name)
    # Refused before the attempt was counted: the step's one repair is unspent.
    assert state.data["attempts"]["extract"] == 1
    assert "extract" in state.data["failed"]
    assert state.data["dispatched"]["extract"] == {"model": "test-model", "effort": "medium"}
    repaired = console.wait(console.run_step(name, "extract", OPTS, repair=True).id, timeout=60)
    assert repaired.status == SUCCEEDED, repaired.message
    assert [c["member"] for c in _calls(fake)[calls_before:]] == [bad]
    recorded = _stages(intake_run)["extract"]
    assert (recorded["model"], recorded["effort"]) == ("test-model", "medium")


def test_from_scratch_a_stage_may_use_a_new_model(tmp_path, fake, intake_run, monkeypatch):
    console, name, _ = _partial_extract(tmp_path, fake, intake_run, monkeypatch)
    # From scratch: every earlier member is moved aside, so none is left to mix with.
    shutil.move(intake_run.claims_dir, tmp_path / "set-aside-claims")
    calls_before = len(_calls(fake))
    job = console.wait(console.run_step(name, "extract", OTHER).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    fresh = _calls(fake)[calls_before:]
    assert sorted(c["member"] for c in fresh) == sorted(inputs)
    assert all(c["model"] == "other-model" for c in fresh)
    recorded = _stages(intake_run)["extract"]
    assert (recorded["model"], recorded["effort"]) == ("other-model", "high")
    state = console._state(name)
    assert state.data["dispatched"]["extract"] == {"model": "other-model", "effort": "high"}


def test_a_skill_file_changed_since_the_earlier_members_is_refused(
    tmp_path, fake, intake_run, monkeypatch
):
    console, name, _ = _partial_extract(tmp_path, fake, intake_run, monkeypatch)
    skill = console._skill_used(name, "extract")
    then = hashlib.sha256(skill.read_bytes()).hexdigest()
    assert console._state(name).data["skill_digests"]["extract"] == then
    skill.write_text(skill.read_text(encoding="utf-8") + "\nEdited.\n", encoding="utf-8")
    now = hashlib.sha256(skill.read_bytes()).hexdigest()
    calls_before = len(_calls(fake))
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "extract", OPTS)
    message = str(refused.value)
    assert then[:12] in message and now[:12] in message and str(skill) in message
    assert len(_calls(fake)) == calls_before


def test_an_old_ledger_with_members_on_disk_refuses_a_resume_as_unknown(
    tmp_path, fake, intake_run, reference
):
    first = json.loads(intake_run.manifest.read_text())["inputs"][0]["artifact_id"]
    intake_run.claims_dir.mkdir(exist_ok=True)
    shutil.copyfile(reference / "01-claims" / f"{first}.json", intake_run.claims(first))
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    assert "extract" not in console._state(name).data["dispatched"]
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "extract", OPTS)
    message = str(refused.value)
    assert "unknown" in message and "from scratch" in message
    assert _calls(fake) == []


def _triage_stages(run) -> dict:
    return json.loads(run.manifest.read_text())["stages"]


def test_a_triage_rule_recheck_with_no_saved_dispatch_saves_no_model_for_gate_0(tmp_path, fake):
    """T-227: triage-rule has no record op, so T-226's guard missed it: its re-check
    saved the repair request's model in `used`, and gate 0 recorded that."""
    run = build_toy_run(tmp_path / "runs", upto="triage-seal")
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    state = console._state(name)
    stale = tmp_path / "old-findings.txt"
    stale.write_text("[refs] stale line\n", encoding="utf-8")
    # A ledger from before `dispatched`: triage-rule failed once, model unknown.
    with console._lock:
        state.data["failed"]["triage-rule"] = str(stale)
        state.data["attempts"]["triage-rule"] = 1
        state.save()
    other = Options(model="other-model", effort="high")
    job = console.wait(console.run_step(name, "triage-rule", other, repair=True).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    assert _calls(fake) == []
    assert "triage-rule" not in state.data["used"]
    assert "triage-rule's dispatch ran with are unknown" in job.message
    gate = console.approve_gate(name, 0, "admit what triage chose")
    assert gate.status == SUCCEEDED, (gate.message, [(e.label, e.exit) for e in gate.entries])
    assert "triage-rule" not in _triage_stages(run)
    assert "triage-rule was not recorded in manifest.stages" in gate.message
    assert "unknown" in gate.message


def test_a_triage_rule_recheck_keeps_the_model_its_members_ran_with(tmp_path, fake, monkeypatch):
    # The module's reference run starts at intake; the triage parts come from this one.
    reference = build_toy_run(tmp_path / "triage-ref", upto="triage-seal").root
    monkeypatch.setenv("FAKE_REF", str(reference))
    run = build_toy_run(tmp_path / "runs", upto="triage-objective")
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    todo = pipeline.find(console.steps(name), "triage-rule").members_todo
    bad = todo[0]
    monkeypatch.setenv("FAKE_BAD", f"triage-rule:{bad}")
    failed = console.wait(console.run_step(name, "triage-rule", OPTS).id, timeout=60)
    assert failed.status == FAILED, failed.message
    monkeypatch.delenv("FAKE_BAD")
    # Fixed by hand, so the repair's re-check passes and nothing is dispatched.
    shutil.copyfile(reference / "00-dispositions" / f"{bad}.json", run.disposition_part(bad))
    calls_before = len(_calls(fake))
    other = Options(model="other-model", effort="high")
    job = console.wait(console.run_step(name, "triage-rule", other, repair=True).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    assert len(_calls(fake)) == calls_before
    state = console._state(name)
    assert state.data["used"]["triage-rule"] == {"model": "test-model", "effort": "medium"}
    to_gate = console.wait(console.run_to_gate(name, OPTS).id, timeout=120)
    assert to_gate.status == SUCCEEDED, to_gate.message
    gate = console.approve_gate(name, 0, "admit what triage chose")
    assert gate.status == SUCCEEDED, (gate.message, [(e.label, e.exit) for e in gate.entries])
    recorded = _triage_stages(run)["triage-rule"]
    assert (recorded["model"], recorded["effort"]) == ("test-model", "medium")


def test_a_run_that_dispatches_nothing_records_the_last_dispatch_model(tmp_path, fake, intake_run):
    """A plain Run on a done fan-out sends no member, so the top bar's model ran nothing."""
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    first = console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    assert first.status == SUCCEEDED, first.message
    calls_before = len(_calls(fake))
    other = Options(model="other-model", effort="high")
    again = console.wait(console.run_step(name, "extract", other).id, timeout=60)
    assert again.status == SUCCEEDED, again.message
    assert len(_calls(fake)) == calls_before
    recorded = _stages(intake_run)["extract"]
    assert (recorded["model"], recorded["effort"]) == ("test-model", "medium")
    used = console._state(name).data["used"]["extract"]
    assert used == {"model": "test-model", "effort": "medium"}


def test_a_run_that_dispatches_nothing_does_not_hand_back_a_spent_repair(
    tmp_path, fake, intake_run, monkeypatch
):
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    monkeypatch.setenv("FAKE_BAD", f"extract:{inputs[0]}")
    monkeypatch.setenv("FAKE_BAD_ON_REPAIR", f"extract:{inputs[0]}")
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    assert console.wait(console.run_step(name, "extract", OPTS).id, timeout=60).status == FAILED
    repair = console.wait(console.run_step(name, "extract", OPTS, repair=True).id, timeout=60)
    assert repair.status == HALTED, repair.message
    state = console._state(name)
    assert state.data["attempts"]["extract"] == 2
    calls_before = len(_calls(fake))
    # Every slice is on disk (the bad one too), so this Run sends no member.
    again = console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    assert again.status == HALTED and "after its one repair" in again.message, again.message
    assert len(_calls(fake)) == calls_before
    assert state.data["attempts"]["extract"] == 2
    with pytest.raises(ConsoleError, match="already failed its repair"):
        console.run_step(name, "extract", OPTS, repair=True)


def test_a_run_that_dispatches_nothing_still_counts_a_first_attempt(
    tmp_path, fake, intake_run, monkeypatch
):
    """With no count saved (a run made outside the console), a Run that sends no member
    is still attempt 1, so the one repair after it halts rather than allowing a second."""
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    monkeypatch.setenv("FAKE_BAD", f"extract:{inputs[0]}")
    monkeypatch.setenv("FAKE_BAD_ON_REPAIR", f"extract:{inputs[0]}")
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    assert console.wait(console.run_step(name, "extract", OPTS).id, timeout=60).status == FAILED
    state = console._state(name)
    with console._lock:
        del state.data["attempts"]["extract"]
        state.save()
    calls_before = len(_calls(fake))
    again = console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    assert again.status == FAILED, again.message
    assert len(_calls(fake)) == calls_before
    assert state.data["attempts"]["extract"] == 1
    repair = console.wait(console.run_step(name, "extract", OPTS, repair=True).id, timeout=60)
    assert repair.status == HALTED, repair.message
    with pytest.raises(ConsoleError, match="already failed its repair"):
        console.run_step(name, "extract", OPTS, repair=True)


def test_a_line_still_unrouted_after_the_recheck_stops_with_the_fresh_findings(
    tmp_path, fake, intake_run, reference
):
    console, name, bad, _, _, world_line, calls_before = _stopped_extract(
        tmp_path, fake, intake_run, reference
    )
    old = console._state(name).data["failed"]["extract"]
    # Only the member's claims are fixed; the world-model line is still true.
    shutil.copyfile(reference / "01-claims" / f"{bad}.json", intake_run.claims(bad))
    stopped = console.wait(console.run_step(name, "extract", OPTS, repair=True).id, timeout=60)
    assert stopped.status == FAILED, stopped.message
    assert "1 finding line(s) name no member" in stopped.message
    assert len(_calls(fake)) == calls_before
    state = console._state(name)
    fresh = state.data["failed"]["extract"]
    assert fresh != old
    # What is true now: the fixed member's line is gone from the saved findings.
    assert Path(fresh).read_text(encoding="utf-8").splitlines() == [world_line]
    listing = state.home / "repair" / stopped.id / "unrouted.txt"
    assert listing.read_text(encoding="utf-8").splitlines() == [world_line]
    assert state.data["attempts"]["extract"] == 1


def test_a_waived_line_does_not_block_the_repair(tmp_path, fake, intake_run, monkeypatch):
    root = intake_run.root
    waived = f"[waived] [refs] {root}/01-world-model.json: input notes contributes no claim"
    console, name, bad, _, _ = _failed_extract(tmp_path, fake, intake_run, monkeypatch, waived)
    repaired = console.wait(console.run_step(name, "extract", OPTS, repair=True).id, timeout=60)
    assert repaired.status == SUCCEEDED, repaired.message
    assert [c["member"] for c in _calls(fake) if c["findings"]] == [bad]
    assert not (console._state(name).home / "repair" / repaired.id / "unrouted.txt").exists()


def test_a_stopped_repair_quotes_the_first_few_unrouted_lines_and_counts_the_rest(tmp_path):
    root = "/runs/r1"
    owned = f"[refs] {root}/01-claims/notes.json#/claims/0: no such claim"
    strays = [f"[refs] {root}/manifest.json#/inputs/{i}: bad input" for i in range(5)]
    with pytest.raises(_Stop) as stop:
        _split(tmp_path, root, ["notes"], [owned, *strays])
    assert stop.value.status == FAILED
    assert stop.value.spent is False
    message = stop.value.message
    assert message.startswith("5 finding line(s) name no member")
    assert all(s in message for s in strays[:3])
    assert strays[3] not in message and "and 2 more" in message
    listing = tmp_path / "home" / "repair" / "j1" / "unrouted.txt"
    assert listing.read_text(encoding="utf-8").splitlines() == strays
    # No member file was written: the repair never started.
    assert not (tmp_path / "home" / "repair" / "j1" / "notes.txt").exists()


def test_a_failed_repair_halts_and_offers_no_second_repair(tmp_path, fake, intake_run, monkeypatch):
    """rb-orchestrate A4: one repair, then halt."""
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    monkeypatch.setenv("FAKE_BAD", "reconcile-subjects")
    monkeypatch.setenv("FAKE_BAD_ON_REPAIR", "reconcile-subjects")
    job = console.wait(console.run_step(name, "reconcile-subjects", OPTS).id, timeout=60)
    assert job.status == FAILED
    second = console.wait(console.run_step(name, "reconcile-subjects", OPTS, repair=True).id, 60)
    assert second.status == HALTED
    assert "after its one repair" in second.message
    with pytest.raises(ConsoleError, match="already failed its repair"):
        console.run_step(name, "reconcile-subjects", OPTS, repair=True)


def test_exit_2_from_the_dispatcher_halts_without_a_repair(tmp_path, fake, intake_run, monkeypatch):
    monkeypatch.setenv("FAKE_EXIT2", "reconcile-subjects")
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    job = console.wait(console.run_step(name, "reconcile-subjects", OPTS).id, timeout=60)
    assert job.status == HALTED
    assert "exit 2" in job.message
    with pytest.raises(ConsoleError, match="nothing to repair"):
        console.run_step(name, "reconcile-subjects", OPTS, repair=True)


def test_accepted_findings_do_not_fail_later_gates(tmp_path, fake, intake_run, monkeypatch):
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    monkeypatch.setenv("FAKE_BAD", f"extract:{inputs[0]}")
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    accept = console.accept(name, "extract", "known bad input, ruled acceptable")
    assert accept.status == SUCCEEDED, accept.message
    assert "accepted extract" in intake_run.decisions.read_text()
    assert _status(console, name)["extract"] == pipeline.DONE
    # The first run stopped at validate, so check-refs had never run: on the
    # re-run, validate's accepted lines pass and check-refs' finding -- one nobody
    # has seen yet -- still stops the step. Accepting is per line, never blanket.
    again = console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    assert again.status == FAILED
    assert "check-refs" in again.message
    console.accept(name, "extract", "same bad input, as seen by check-refs")
    third = console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    assert third.status == SUCCEEDED, third.message
    # Still printed in the gate's log, never hidden.
    assert any("check-refs" in e.label for e in third.entries)


def test_accepting_needs_a_note(tmp_path, fake, intake_run):
    console = _console(tmp_path, intake_run.root.parent, fake)
    with pytest.raises(ConsoleError, match="note is required"):
        console.accept(intake_run.root.name, "extract", "   ")


def test_cancel_stops_running_dispatches(tmp_path, fake, intake_run, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "30")
    console = _console(tmp_path, intake_run.root.parent, fake)
    job = console.run_step(intake_run.root.name, "extract", OPTS)
    deadline = time.time() + 10
    while not _calls(fake) and time.time() < deadline:
        time.sleep(0.05)
    console.cancel(job.id)
    done = console.wait(job.id, timeout=20)
    assert done.status == CANCELLED


def test_cancel_during_process_start_kills_the_dispatch(tmp_path, fake, intake_run, monkeypatch):
    # The race: a member passes its "cancelled?" check, then cancel() copies the
    # tracked processes before this member's Popen has returned and been tracked.
    # Hold every dispatch-script Popen until cancel() has run; the check-skills
    # preflight (a rubrica CLI call) passes straight through.
    monkeypatch.setenv("FAKE_SLEEP", "8")
    real_popen = jobs_mod.subprocess.Popen
    entered, release = threading.Event(), threading.Event()
    script = str(fake["script"])

    def popen(argv, *a, **kw):
        if script in [str(x) for x in argv]:
            entered.set()
            release.wait(10)
        return real_popen(argv, *a, **kw)

    monkeypatch.setattr(jobs_mod.subprocess, "Popen", popen)
    console = _console(tmp_path, intake_run.root.parent, fake)
    job = console.run_step(intake_run.root.name, "extract", OPTS)
    assert entered.wait(10)
    start = time.time()
    console.cancel(job.id)
    release.set()
    done = console.wait(job.id, timeout=20)
    elapsed = time.time() - start
    assert done.status == CANCELLED
    launched = [m for m in done.members.values() if m.exit is not None]
    assert launched
    assert all(m.exit < 0 for m in launched), [m.exit for m in launched]
    assert elapsed < 5


def test_deleting_a_run_removes_it_and_the_consoles_records(tmp_path, fake, intake_run):
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    console.wait(console.run_step(name, "extract", OPTS).id, timeout=60)
    records = console.lab / "console" / name
    assert records.is_dir() and console.jobs(name)
    with pytest.raises(ConsoleError, match="type the run's name"):
        console.delete_run(name, "")
    assert intake_run.root.is_dir()
    console.delete_run(name, name)
    assert not intake_run.root.exists() and not records.exists()
    assert console.jobs(name) == [] and name not in console.list_runs()


@pytest.mark.parametrize("text", ["{not json", "[1, 2, 3]"])
def test_a_corrupt_ledger_reads_as_an_empty_ledger(tmp_path, fake, intake_run, text):
    # Bad JSON and a JSON list are both "no usable ledger": the console is a
    # report, so it starts from the empty ledger rather than crashing.
    name = intake_run.root.name
    home = tmp_path / "lab" / "console" / name
    home.mkdir(parents=True)
    (home / "ledger.json").write_text(text, encoding="utf-8")
    console = _console(tmp_path, intake_run.root.parent, fake)
    assert console.ledger_view(name) == {
        "reseeded": [],
        "failed": {},
        "accepted": [],
        "accepted_findings": [],
        "attempts": {},
        "used": {},
        "skills": {},
        "dispatched": {},
        "skill_digests": {},
    }


_LEDGER_DEFAULTS = {
    "reseeded": [],
    "failed": {},
    "accepted": [],
    "accepted_findings": [],
    "attempts": {},
    "used": {},
    "skills": {},
    "dispatched": {},
    "skill_digests": {},
}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("reseeded", 5),
        ("reseeded", [1]),
        ("accepted", "extract"),
        ("accepted_findings", [None]),
        ("failed", "x"),
        ("failed", {"extract": 3}),
        ("attempts", {"extract": True}),
        ("attempts", {"extract": "2"}),
        ("attempts", []),
        ("used", {"extract": "sonnet"}),
        ("used", {"extract": {"model": "sonnet"}}),
        ("used", {"extract": {"model": 1, "effort": "low"}}),
        ("skills", {"extract": 7}),
        ("skills", ["x"]),
        ("dispatched", {"extract": "sonnet"}),
        ("dispatched", {"extract": {"effort": "high"}}),
        ("skill_digests", {"extract": 7}),
    ],
)
def test_a_wrong_typed_ledger_key_falls_back_to_its_default(
    tmp_path, fake, intake_run, capsys, key, value
):
    # A hand-edited `"reseeded": 5` once made every page of the run a 500, and
    # `"failed": "x"` silently marked a step "x" failed. The bad key alone falls back;
    # a good key beside it still loads.
    name = intake_run.root.name
    home = tmp_path / "lab" / "console" / name
    home.mkdir(parents=True)
    good_key, good_value = ("skills", {"extract": "/s.md"})
    if key == "skills":
        good_key, good_value = ("accepted", ["extract"])
    ledger = home / "ledger.json"
    ledger.write_text(json.dumps({key: value, good_key: good_value}), encoding="utf-8")
    console = _console(tmp_path, intake_run.root.parent, fake)
    assert console.ledger_view(name) == {**_LEDGER_DEFAULTS, good_key: good_value}
    err = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("console:")]
    assert len(err) == 1 and str(ledger) in err[0] and key in err[0], err
    assert console.steps(name)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("target_name", 5),
        ("exclude", "trace.json"),
        ("corpus", [1]),
        ("selection", "all"),
        ("selection", {"include": "x", "exclude": [], "dirs": {}}),
        ("selection", {"include": ["/a"], "exclude": []}),
        ("max_rounds", True),
        ("objective", ["breadth"]),
    ],
)
def test_a_wrong_typed_spec_value_is_treated_as_missing(
    tmp_path, fake, intake_run, capsys, key, value
):
    # spec.json goes back to the page as read, so a string `exclude` broke the
    # new-run form's `.join` and a number `target_name` reached the run card.
    name = intake_run.root.name
    home = tmp_path / "lab" / "console" / name
    home.mkdir(parents=True)
    stored = {"mode": "survey", "target_interface": "http", "extra": 1, key: value}
    (home / "spec.json").write_text(json.dumps(stored), encoding="utf-8")
    console = _console(tmp_path, intake_run.root.parent, fake)
    spec = console.run_spec(name)
    assert key not in spec
    assert spec == {"mode": "survey", "target_interface": "http", "extra": 1, "source": "console"}
    err = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("console:")]
    assert len(err) == 1 and "spec.json" in err[0] and key in err[0], err


def test_a_run_with_a_job_going_is_not_deleted(tmp_path, fake, intake_run, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "30")
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    job = console.run_step(name, "extract", OPTS)
    with pytest.raises(ConsoleError, match="still running"):
        console.delete_run(name, name)
    assert intake_run.root.is_dir()
    console.cancel(job.id)
    console.wait(job.id, timeout=20)


def test_a_symlinked_run_is_not_deleted_through_the_link(tmp_path, fake, intake_run):
    elsewhere = tmp_path / "elsewhere"
    intake_run.root.rename(elsewhere)
    intake_run.root.symlink_to(elsewhere)
    console = _console(tmp_path, intake_run.root.parent, fake)
    with pytest.raises(ConsoleError, match="not a run directory"):
        console.delete_run(intake_run.root.name, intake_run.root.name)
    assert (elsewhere / "manifest.json").exists()


def _record(job_id: str, run: str, **member) -> dict:
    job = Job(id=job_id, run=run, step="extract", title="Extract", kind="prompt", status="running")
    data = job.as_dict()
    data["members"] = [{"id": "m1", "status": "running", **member}]
    return data


@pytest.mark.parametrize(
    "case",
    [
        "no-member-id",
        "string-cost",
        "string-exit",
        "other-run",
        "resave-fails",
        "list-id",
        "dotdot-id",
        "other-id",
        "int-status",
        "string-started",
        "string-created",
        "string-ended",
        "int-findings-file",
        "huge-created",
        "huge-started",
        "huge-cost",
        # T-191: each of these once loaded and then made the log view a 500.
        "member-log",
        "member-status",
        "member-error",
        "member-last",
        "member-turns",
        "entry-log",
        "entry-exit",
        "entry-label",
        "entry-status",
    ],
)
def test_a_bad_job_record_is_skipped_at_startup(
    tmp_path, fake, intake_run, monkeypatch, capsys, case
):
    # One damaged record once ended console startup with a traceback; it must be
    # skipped with a line on stderr while the good record beside it still loads.
    name = intake_run.root.name
    jobs_dir = tmp_path / "lab" / "console" / name / "jobs"
    jobs_dir.mkdir(parents=True)
    good = _record("good", name, log="good.log", turns=2, error="", last="")
    good["entries"] = [{"label": "gate", "status": "succeeded", "exit": 0, "log": "gate.log"}]
    (jobs_dir / "good.json").write_text(json.dumps(good), encoding="utf-8")
    bad = _record("bad", name)
    member_bad = {
        "member-log": ("log", 5),
        "member-status": ("status", ["x"]),
        "member-error": ("error", 3),
        "member-last": ("last", {}),
        "member-turns": ("turns", True),
    }
    entry_bad = {
        "entry-log": ("log", 7),
        "entry-exit": ("exit", "1"),
        "entry-label": ("label", 4),
        "entry-status": ("status", "nope"),
    }
    if case in member_bad:
        key, value = member_bad[case]
        bad["members"][0][key] = value
    elif case in entry_bad:
        key, value = entry_bad[case]
        bad["entries"] = [{"label": "gate", "status": "succeeded", "exit": 0, "log": "g.log"}]
        bad["entries"][0][key] = value
    elif case == "no-member-id":
        del bad["members"][0]["id"]
    elif case == "string-cost":
        bad["members"][0]["cost"] = "x"
    elif case == "huge-cost":
        # JSON integers have no size limit, and one too big for a float made the
        # finite check raise OverflowError, which the loader does not catch.
        bad["members"][0]["cost"] = 10**400
    elif case == "string-exit":
        bad["members"][0]["exit"] = "1"
    elif case == "other-run":
        bad["run"] = "elsewhere"
    else:
        # A wrong top-level field, each once loaded and then crashed startup, the run
        # page or shutdown, or (the `../` id) made the re-save write outside the folder.
        field, value = {
            "list-id": ("id", ["x"]),
            "dotdot-id": ("id", "../../x"),
            "other-id": ("id", "other"),
            "int-status": ("status", 5),
            "string-started": ("started", "soon"),
            "string-created": ("created", "yesterday"),
            "string-ended": ("ended", "later"),
            "int-findings-file": ("findings_file", 5),
            "huge-created": ("created", 10**400),
            "huge-started": ("started", 10**400),
        }.get(case, (None, None))
        if field:
            bad[field] = value
    bad_path = jobs_dir / "bad.json"
    bad_path.write_text(json.dumps(bad), encoding="utf-8")
    if case == "resave-fails":
        real = Console._persist

        def flaky(self, job):
            if job.id == "bad":
                raise OSError("disk full")
            real(self, job)

        monkeypatch.setattr(Console, "_persist", flaky)

    console = _console(tmp_path, intake_run.root.parent, fake)

    assert console.job("good").status == INTERRUPTED
    err = capsys.readouterr().err
    if case == "resave-fails":
        # The record loaded; only its save failed, so the in-memory mark stands.
        assert console.job("bad").status == INTERRUPTED
        assert f"could not re-save job record {bad_path}" in err
        return
    skipped = [line for line in err.splitlines() if line.startswith("console: skipped")]
    assert skipped == [skipped[0]] and str(bad_path) in skipped[0], err
    with pytest.raises(ConsoleError):
        console.job("bad")
    for wrong_id in ("x", "other"):
        with pytest.raises(ConsoleError):
            console.job(wrong_id)
    # Nothing the record carries can raise later: the run page lists, shows and
    # shuts down cleanly with only the good record loaded.
    assert [j.id for j in console.jobs(name)] == ["good"]
    assert [console.view(j)["id"] for j in console.jobs()] == ["good"]
    console.shutdown()
    # The bad file was left exactly as it was read, and the only files written
    # anywhere under the lab are the two records in this run's jobs folder.
    assert json.loads(bad_path.read_text(encoding="utf-8")) == bad
    lab = tmp_path / "lab"
    written = sorted(p.relative_to(lab).as_posix() for p in lab.rglob("*") if p.is_file())
    jobs_rel = jobs_dir.relative_to(lab).as_posix()
    assert [p for p in written if not p.startswith(jobs_rel + "/")] == [], written
    assert sorted(p.name for p in jobs_dir.iterdir()) == ["bad.json", "good.json"]
    if case == "other-run":
        # Nothing was written under the run the record named, and it was left as read.
        assert not (tmp_path / "lab" / "console" / "elsewhere").exists()
        assert json.loads(bad_path.read_text(encoding="utf-8")) == bad


@pytest.mark.parametrize("job_id", ["a/b", "../x", "..", ".", "", "a\\b"])
def test_persist_refuses_a_job_id_that_is_not_a_plain_file_name(tmp_path, fake, intake_run, job_id):
    # Defence in depth beside the loader's check: no caller can turn an id into a
    # path outside the run's jobs folder.
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    job = Job(id=job_id, run=name, step="extract", title="Extract", kind="prompt")
    before = sorted(p for p in tmp_path.rglob("*") if p.is_file())
    with pytest.raises(ValueError, match="not a plain file name"):
        console._persist(job)
    assert sorted(p for p in tmp_path.rglob("*") if p.is_file()) == before


def test_a_saved_job_record_carries_no_findings_but_the_view_still_reads_them(
    tmp_path, fake, intake_run
):
    # Saving used to read the findings file under the console lock and write up to
    # 200 of its lines into jobs/<id>.json, which the loader popped back out unread.
    # Now only `Console.view` reads that file; the record keeps just its path.
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    findings = tmp_path / "findings.txt"
    findings.write_text("finding one\nfinding two\n", encoding="utf-8")
    job = Job(id="j-saved", run=name, step="extract", title="Extract", kind="prompt")
    job.findings_file = str(findings)
    console._persist(job)
    path = console._state(name).jobs_dir / "j-saved.json"
    text = path.read_text(encoding="utf-8")
    assert "finding one" not in text and "finding two" not in text
    record = json.loads(text)
    assert record["findings"] == [] and "findings_total" not in record
    assert record["findings_file"] == str(findings)
    view = console.view(job)
    assert view["findings"] == ["finding one", "finding two"]
    assert view["findings_total"] == 2


def test_a_restart_marks_running_jobs_interrupted(tmp_path, fake, intake_run, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "30")
    console = _console(tmp_path, intake_run.root.parent, fake)
    job = console.run_step(intake_run.root.name, "extract", OPTS)
    deadline = time.time() + 10
    while not _calls(fake) and time.time() < deadline:
        time.sleep(0.05)
    restarted = _console(tmp_path, intake_run.root.parent, fake)
    assert restarted.job(job.id).status == INTERRUPTED
    console.cancel(job.id)
    console.wait(job.id, timeout=20)


def test_a_restart_closes_entries_left_running(tmp_path, fake, intake_run):
    # The loader once marked the job and its members INTERRUPTED but not its entries,
    # so a step entry saved as running read "running" forever, on disk too.
    name = intake_run.root.name
    jobs_dir = tmp_path / "lab" / "console" / name / "jobs"
    jobs_dir.mkdir(parents=True)
    record = _record("j1", name)
    record["entries"] = [
        {"label": "done", "status": "succeeded", "exit": 0, "log": ""},
        {"label": "step: Extract", "status": "running", "exit": None, "log": ""},
        {"label": "validate", "status": "queued", "exit": None, "log": ""},
    ]
    (jobs_dir / "j1.json").write_text(json.dumps(record), encoding="utf-8")
    console = _console(tmp_path, intake_run.root.parent, fake)
    want = [SUCCEEDED, INTERRUPTED, INTERRUPTED]
    assert [e.status for e in console.job("j1").entries] == want
    saved = json.loads((jobs_dir / "j1.json").read_text(encoding="utf-8"))
    assert [e["status"] for e in saved["entries"]] == want


def test_a_restart_closes_entries_on_an_already_ended_job(tmp_path, fake, intake_run):
    # T-219 closed entries only on jobs still running at startup, so a record saved
    # before it -- a job already ended, with a step entry left "running" -- kept that
    # entry running forever (a real one sits in the autotrade lab).
    name = intake_run.root.name
    jobs_dir = tmp_path / "lab" / "console" / name / "jobs"
    jobs_dir.mkdir(parents=True)
    cases = {"ji": (INTERRUPTED, INTERRUPTED), "jh": (HALTED, HALTED), "js": (SUCCEEDED, HALTED)}
    for job_id, (status, _) in cases.items():
        record = _record(job_id, name)
        record["status"] = status
        record["members"][0]["status"] = SUCCEEDED
        record["entries"] = [
            {"label": "done", "status": "succeeded", "exit": 0, "log": ""},
            {"label": "step: Reconcile entities", "status": "running", "exit": None, "log": ""},
        ]
        (jobs_dir / f"{job_id}.json").write_text(json.dumps(record), encoding="utf-8")
    # An ended record with nothing open must not be rewritten at all.
    clean = _record("jc", name)
    clean["status"] = FAILED
    clean["members"][0]["status"] = FAILED
    clean["entries"] = [{"label": "done", "status": "failed", "exit": 1, "log": ""}]
    clean_text = json.dumps(clean)
    (jobs_dir / "jc.json").write_text(clean_text, encoding="utf-8")

    console = _console(tmp_path, intake_run.root.parent, fake)

    for job_id, (status, closed) in cases.items():
        job = console.job(job_id)
        assert job.status == status
        assert [e.status for e in job.entries] == [SUCCEEDED, closed], job_id
        saved = json.loads((jobs_dir / f"{job_id}.json").read_text(encoding="utf-8"))
        assert [e["status"] for e in saved["entries"]] == [SUCCEEDED, closed], job_id
        assert saved["entries"][0] == {"label": "done", "status": "succeeded", "exit": 0, "log": ""}
    assert (jobs_dir / "jc.json").read_text(encoding="utf-8") == clean_text


def test_close_open_closes_a_member_and_an_entry_in_one_call():
    # T-229: the one helper behind all three closing sites. Both closers must run
    # even when the first changed something (`a() or b()` would skip the entries).
    from rubrica_console.jobs import Entry, Member, _close_open

    job = Job("j", "run", "extract", "Extract", "stage", status=SUCCEEDED)
    job.members = {"a": Member("a"), "b": Member("b", status=FAILED)}
    job.entries = [Entry("step"), Entry("done", status=SUCCEEDED)]
    assert _close_open(job) is True
    # A success closes its open slices HALTED; a finished one keeps its own status.
    assert [m.status for m in job.members.values()] == [HALTED, FAILED]
    assert [e.status for e in job.entries] == [HALTED, SUCCEEDED]
    # Nothing left open: nothing changes, which is what keeps a record un-resaved.
    assert _close_open(job) is False
    # An explicit status wins over the job's own; a failed job closes with FAILED.
    job.members["c"] = Member("c")
    job.entries.append(Entry("late"))
    assert _close_open(job, INTERRUPTED) is True
    assert job.members["c"].status == job.entries[-1].status == INTERRUPTED
    failed = Job("f", "run", "extract", "Extract", "stage", status=FAILED)
    failed.entries = [Entry("step")]
    assert _close_open(failed) is True
    assert failed.entries[0].status == FAILED


def test_a_fan_out_that_fails_before_its_dispatches_start_closes_its_members(
    tmp_path, fake, intake_run, monkeypatch
):
    # `_dispatch_members` adds each member QUEUED before any thread starts, and only a
    # started thread closes one, so a raise in between once left them "queued" on an
    # ended job. The second `env_for` raises: two members exist, none has started.
    console = _console(tmp_path, intake_run.root.parent, fake)
    real = dispatch.env_for
    calls = []

    def flaky(**kw):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(**kw)

    monkeypatch.setattr(dispatch, "env_for", flaky)
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=60)
    assert job.status == HALTED, job.message
    assert len(job.members) == 2
    assert all(m.status not in ("queued", "running") for m in job.members.values())
    path = tmp_path / "lab" / "console" / intake_run.root.name / "jobs" / f"{job.id}.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert [m["status"] for m in saved["members"]] == [HALTED, HALTED]


def test_a_human_action_whose_command_will_not_start_closes_its_entry(tmp_path, fake):
    # `_cli` sets its entry's status only after Popen; a Popen that raised once left
    # the entry "running" on a job that had ended HALTED.
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    console = _console(tmp_path, run.root.parent, fake)
    console.rubrica_argv = ["/nonexistent-rubrica"]
    job = console.decide(run.root.name, "a note")
    assert job.status == HALTED
    assert job.entries and [e.status for e in job.entries] == [HALTED]


def test_a_chain_whose_recipe_raises_closes_its_step_marker(
    tmp_path, fake, intake_run, monkeypatch
):
    # `_run_recipe` catches only `_Stop`, so any other error skipped the line that
    # gives the chain's `step: ...` marker its status.
    console = _console(tmp_path, intake_run.root.parent, fake)
    from rubrica_console.jobs import Entry

    def boom(job, step, opts, *, repair=False):
        job.entries.append(Entry("earlier", status=SUCCEEDED))
        raise RuntimeError("boom")

    monkeypatch.setattr(console, "_run_recipe", boom)
    job = _settle(console, console.run_to_gate(intake_run.root.name, OPTS).id)
    assert job.status == HALTED
    labels = [(e.label, e.status) for e in job.entries]
    assert labels[0][0].startswith("step: ") and labels[0][1] == HALTED, labels
    assert labels[1] == ("earlier", SUCCEEDED)


def test_one_job_at_a_time_per_run(tmp_path, fake, intake_run, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "2")
    console = _console(tmp_path, intake_run.root.parent, fake)
    job = console.run_step(intake_run.root.name, "extract", OPTS)
    with pytest.raises(ConsoleError, match="already has a job running"):
        console.run_step(intake_run.root.name, "extract", OPTS)
    console.cancel(job.id)
    console.wait(job.id, timeout=20)


def test_a_gate_cannot_be_run_only_approved_with_a_note(tmp_path, fake):
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    with pytest.raises(ConsoleError, match="held by a human"):
        console.run_step(name, "gate-1", OPTS)
    with pytest.raises(ConsoleError, match="note is required"):
        console.approve_gate(name, 1, "")
    job = console.approve_gate(name, 1, "world model reads right")
    assert job.status == SUCCEEDED, job.message
    assert "human gate 1 (console): world model reads right" in run.decisions.read_text()
    assert _status(console, name)["gate-1"] == pipeline.DONE


def test_gate_history_survives_a_non_utf8_byte_and_an_unreadable_file(tmp_path, fake):
    # decisions.md is hand-edited, so one Latin-1 byte must not turn the gate
    # panel into a 500: the bad byte is replaced and the gate's lines still show.
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    run.decisions.write_bytes(
        b"- 2026-11-18T09:00Z human gate 1 (console): world model reads right\n"
        b"- 2026-11-18T10:00Z gate 1 note: caf\xe9 grouping checked\n"
        b"- 2026-11-18T11:00Z human gate 2 (console): ok\n"
    )
    history = console.gate_history(name, 1)
    assert history == [
        "2026-11-18T09:00Z human gate 1 (console): world model reads right",
        "2026-11-18T10:00Z gate 1 note: caf\ufffd grouping checked",
    ]
    run.decisions.chmod(0)
    try:
        if os.access(run.decisions, os.R_OK):
            pytest.skip("running as a user that can read a mode-000 file")
        assert console.gate_history(name, 1) == []
    finally:
        run.decisions.chmod(0o644)
    run.decisions.unlink()
    assert console.gate_history(name, 1) == []


def test_gate_0_approval_admits_the_inputs_and_records_the_triage_passes(tmp_path, fake):
    run = build_toy_run(tmp_path / "runs", upto="triage-seal")
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    console._state(name).data["used"]["triage-objective"] = {"model": "m1", "effort": "low"}
    job = console.approve_gate(name, 0, "admit what triage chose")
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    manifest = json.loads(run.manifest.read_text())
    assert manifest["stages"]["triage-objective"]["model"] == "m1"
    assert "human gate 0 (console)" in run.decisions.read_text()


@pytest.mark.parametrize("action", ["decide", "approve_gate"])
def test_a_human_action_that_hits_an_unexpected_error_ends_halted_and_unlocks_the_run(
    tmp_path, fake, action
):
    # `_human` once caught only `_Stop`: an OSError from Popen escaped with the job
    # still "running", and every later action on the run was refused until restart.
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    console.rubrica_argv = [str(tmp_path / "no-such-interpreter")]
    if action == "decide":
        job = console.decide(name, "a note")
    else:
        job = console.approve_gate(name, 1, "world model reads right")
    assert job.status == HALTED
    assert f"{jobs_mod._CONSOLE_ERROR}FileNotFoundError" in job.message
    assert job.ended is not None
    assert console.active_job(name) is None
    # The run is unlocked: a second action is accepted and, with a working CLI, succeeds.
    console.rubrica_argv = Console(run.root.parent, tmp_path / "lab2").rubrica_argv
    again = console.decide(name, "second try")
    assert again.status == SUCCEEDED, again.message


def test_a_human_action_whose_record_will_not_save_still_ends_and_unlocks(
    tmp_path, fake, monkeypatch
):
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    real = console._persist
    calls = {"n": 0}

    def flaky(job):
        # The first save is `_new_job`'s; the second is `_cli`'s, mid-action.
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full")
        real(job)

    monkeypatch.setattr(console, "_persist", flaky)
    job = console.decide(name, "a note")
    assert job.status == HALTED
    assert f"{jobs_mod._CONSOLE_ERROR}OSError: disk full" in job.message
    assert console.active_job(name) is None

    # And when the closing save is the one that fails: the job still ends in memory.
    def fail_on_finish(job):
        if job.ended is not None:
            raise OSError("read-only lab")
        real(job)

    monkeypatch.setattr(console, "_persist", fail_on_finish)
    console.rubrica_argv = [str(tmp_path / "no-such-interpreter")]
    job = console.decide(name, "another note")
    assert job.status == HALTED
    assert job.ended is not None
    assert f"{jobs_mod._CONSOLE_ERROR}FileNotFoundError" in job.message
    assert "could not save this job's record: OSError: read-only lab" in job.message
    assert console.active_job(name) is None
    monkeypatch.setattr(console, "_persist", real)
    console.rubrica_argv = Console(run.root.parent, tmp_path / "lab2").rubrica_argv
    assert console.decide(name, "third try").status == SUCCEEDED


def _fail_first_save(console, monkeypatch):
    real = console._persist
    calls = {"n": 0}

    def flaky(job):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        real(job)

    monkeypatch.setattr(console, "_persist", flaky)


def test_a_job_whose_first_save_fails_does_not_lock_the_run(tmp_path, fake, monkeypatch):
    # `_new_job` once saved the record unguarded: a failure left the job QUEUED in
    # memory with no worker, and every later action on the run was refused.
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    _fail_first_save(console, monkeypatch)
    with pytest.raises(ConsoleError, match="could not save this job's record: OSError: disk full"):
        console.decide(name, "a note")
    assert console.active_job(name) is None
    assert all(j.run != name for j in console.jobs())
    assert console.decide(name, "second try").status == SUCCEEDED


def test_a_step_whose_first_save_fails_does_not_lock_the_run(
    tmp_path, fake, intake_run, monkeypatch
):
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    _fail_first_save(console, monkeypatch)
    with pytest.raises(ConsoleError, match="could not save this job's record: OSError: disk full"):
        console.run_step(name, "extract", OPTS)
    assert console.active_job(name) is None
    job = console.run_step(name, "extract", OPTS)
    assert console.wait(job.id, timeout=60).status == SUCCEEDED


def _thread_errors(monkeypatch) -> list:
    """Collect exceptions that escape any thread, so a test can fail on one."""
    seen: list = []
    monkeypatch.setattr(threading, "excepthook", lambda args: seen.append(args.exc_value))
    return seen


def _settle(console, job_id) -> Job:
    # `wait` returns once the status leaves the active set, which `except` sets before
    # `finally` runs; joining the worker makes `ended` and the closing save settled.
    job = console.wait(job_id, timeout=60)
    for t in threading.enumerate():
        if t.name.endswith(job_id):
            t.join(timeout=60)
    return job


def _fail_save(console, monkeypatch, *, nth: int | None = None, final: bool = False):
    real = console._persist
    calls = {"n": 0}

    def flaky(job):
        calls["n"] += 1
        if calls["n"] == nth:
            raise OSError("disk full")
        if final and job.ended is not None:
            raise OSError("read-only lab")
        real(job)

    monkeypatch.setattr(console, "_persist", flaky)
    return real


@pytest.mark.parametrize("chain", [False, True], ids=["step", "chain"])
def test_a_job_whose_running_save_fails_ends_halted_and_unlocks_the_run(
    tmp_path, fake, intake_run, monkeypatch, chain
):
    # `_execute` and `_execute_chain` once saved "now running" before their `try`: a
    # failure killed the worker thread with the job RUNNING, locking the run.
    errors = _thread_errors(monkeypatch)
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    # The first save is `_new_job`'s; the second is the worker's "now running".
    real = _fail_save(console, monkeypatch, nth=2)
    started = console.run_to_gate(name, OPTS) if chain else console.run_step(name, "extract", OPTS)
    job = _settle(console, started.id)
    assert errors == []
    assert job.status == HALTED
    assert f"{jobs_mod._CONSOLE_ERROR}OSError: disk full" in job.message
    assert job.ended is not None
    assert console.active_job(name) is None
    assert _calls(fake) == []
    monkeypatch.setattr(console, "_persist", real)
    again = console.run_step(name, "extract", OPTS)
    assert _settle(console, again.id).status == SUCCEEDED


def test_a_step_whose_closing_save_fails_keeps_its_status_and_unlocks_the_run(
    tmp_path, fake, intake_run, monkeypatch
):
    errors = _thread_errors(monkeypatch)
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    _fail_save(console, monkeypatch, final=True)
    job = _settle(console, console.run_step(name, "extract", OPTS).id)
    assert errors == []
    assert job.status == SUCCEEDED
    assert job.ended is not None
    assert "could not save this job's record: OSError: read-only lab" in job.message
    assert console.active_job(name) is None


def test_a_chain_whose_running_and_closing_saves_fail_says_both_and_unlocks(
    tmp_path, fake, intake_run, monkeypatch
):
    errors = _thread_errors(monkeypatch)
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    _fail_save(console, monkeypatch, nth=2, final=True)
    job = _settle(console, console.run_to_gate(name, OPTS).id)
    assert errors == []
    assert job.status == HALTED
    assert job.ended is not None
    assert f"{jobs_mod._CONSOLE_ERROR}OSError: disk full" in job.message
    assert "could not save this job's record: OSError: read-only lab" in job.message
    assert console.active_job(name) is None


def _on_a_member_thread() -> bool:
    # `_dispatch_members` starts each member as `Thread(target=self._member)`, which
    # Python names "Thread-N (_member)"; the job's own thread and the test's are not.
    return threading.current_thread().name.endswith("(_member)")


def _assert_members_halted_by_the_console(job, name: str, console) -> None:
    extract = {k: m for k, m in job.members.items() if k.startswith("extract")}
    assert extract
    assert all(m.status != jobs_mod.RUNNING for m in extract.values())
    halted = [m for m in extract.values() if m.status == HALTED]
    assert halted
    for m in halted:
        assert m.error.startswith(f"{jobs_mod._CONSOLE_ERROR}OSError: "), m.error
    assert job.status == HALTED
    assert f"{jobs_mod._CONSOLE_ERROR}OSError: " in job.message
    assert "no gate was run" in job.message
    assert console.active_job(name) is None


def test_console_error_carries_the_prefix_dispatch_members_matches():
    # `_dispatch_members` halts before any gate on `error.startswith(_CONSOLE_ERROR)`,
    # which keeps the run's one repair; every site builds the message through
    # `_console_error`, so a reword of the constant cannot half-apply.
    message = jobs_mod._console_error(OSError("x"))
    assert message.startswith(jobs_mod._CONSOLE_ERROR)
    assert message == f"{jobs_mod._CONSOLE_ERROR}OSError: x"


# `pytest`'s own thread-exception warning is made an error rather than patching
# `threading.excepthook`, so a member thread that dies fails this test the way it
# would be reported in any other.
_NO_THREAD_ERRORS = pytest.mark.filterwarnings(
    "error::pytest.PytestUnhandledThreadExceptionWarning"
)


@_NO_THREAD_ERRORS
def test_a_member_whose_saves_fail_ends_halted_with_the_reason(
    tmp_path, fake, intake_run, monkeypatch
):
    # `_member` ran on its own thread with no `try`: a failed save killed the thread,
    # left the member RUNNING, and the job went on to its gates to blame the stage.
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    real = console._persist
    lock = threading.Lock()
    seen = {"n": 0}

    def flaky(job):
        if _on_a_member_thread():
            with lock:
                seen["n"] += 1
            raise OSError("disk full")
        real(job)

    monkeypatch.setattr(console, "_persist", flaky)
    job = _settle(console, console.run_step(name, "extract", OPTS).id)
    assert seen["n"] > 0
    _assert_members_halted_by_the_console(job, name, console)
    assert "disk full" in job.message
    # The first save failed, so no dispatch was started.
    assert _calls(fake) == []
    monkeypatch.setattr(console, "_persist", real)
    assert _settle(console, console.run_step(name, "extract", OPTS).id).status == SUCCEEDED


@_NO_THREAD_ERRORS
def test_a_member_whose_process_will_not_start_ends_halted_with_the_reason(
    tmp_path, fake, intake_run, monkeypatch
):
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    real = jobs_mod.subprocess.Popen

    def popen(*args, **kwargs):
        # Only the member's own start fails; the gates' `rubrica` calls still run.
        if _on_a_member_thread():
            raise OSError("no such interpreter")
        return real(*args, **kwargs)

    monkeypatch.setattr(jobs_mod.subprocess, "Popen", popen)
    job = _settle(console, console.run_step(name, "extract", OPTS).id)
    _assert_members_halted_by_the_console(job, name, console)
    assert "no such interpreter" in job.message
    assert _calls(fake) == []
    assert not any(console._procs.get(job.id, set()))


def test_smoke_never_runs_without_a_roster(tmp_path, fake):
    run = build_toy_run(tmp_path / "runs")
    console = _console(tmp_path, run.root.parent, fake)
    with pytest.raises(ConsoleError):
        console.run_step(run.root.name, "smoke", OPTS)


def test_prompt_steps_are_refused_without_a_dispatch_script(tmp_path, intake_run):
    console = Console(
        intake_run.root.parent,
        tmp_path / "lab",
        dispatch_script=tmp_path / "missing.sh",
        credentials=_store(tmp_path),
    )
    with pytest.raises(ConsoleError, match="repository checkout"):
        console.run_step(intake_run.root.name, "extract", OPTS)
    extract = pipeline.find(console.steps(intake_run.root.name), "extract")
    assert "repository checkout" in extract.reason


def test_the_recorded_digest_is_the_dispatch_scripts_own_skill(tmp_path, fake, intake_run):
    """record-stage hashes the SKILL.md the script runs, from the script's checkout."""
    skill = fake["skills"] / "rb-extract" / "SKILL.md"
    # Make the checkout's copy differ from the package's, so the two digests split.
    skill.write_text(skill.read_text(encoding="utf-8") + "\n<!-- fake checkout -->\n")
    console = _console(tmp_path, intake_run.root.parent, fake)
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    recorded = json.loads(intake_run.manifest.read_text())["stages"]["extract"]["skill_sha256"]
    assert recorded == hashlib.sha256(skill.read_bytes()).hexdigest()
    package_copy = (_SKILLS / "rb-extract" / "SKILL.md").read_bytes()
    assert recorded != hashlib.sha256(package_copy).hexdigest()
    # The preflight checked that same set, by name, not whatever the env pointed at.
    preflight = next(e for e in job.entries if e.label == "check-skills")
    assert str(fake["skills"]) in Path(preflight.log).read_text()


def test_a_skills_dir_override_is_the_set_checked_dispatched_and_recorded(
    tmp_path, fake, intake_run, monkeypatch
):
    """The script follows RUBRICA_SKILLS_DIR, so the console must follow it too.

    The fake prints no `skill` line here, so the digest comes from the console's
    own fallback: a console still resolving the script checkout's folder records
    that checkout's digest, and one still refusing the override never dispatches.
    """
    copy = _candidate_skills(tmp_path)
    monkeypatch.setenv("RUBRICA_SKILLS_DIR", str(copy))
    console = _console(tmp_path, intake_run.root.parent, fake)
    assert console.prompt_ready()
    assert console.skills_dir == copy.resolve()
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    assert _calls(fake), "the dispatch never ran"
    # The preflight was handed the override's folder, by name.
    preflight = next(e for e in job.entries if e.label == "check-skills")
    assert f"--skills-dir {copy.resolve()}" in Path(preflight.log).read_text()
    recorded = json.loads(intake_run.manifest.read_text())["stages"]["extract"]["skill_sha256"]
    assert recorded == skills.skill_sha256(copy / "rb-extract" / "SKILL.md")
    checkout_copy = fake["skills"] / "rb-extract" / "SKILL.md"
    assert recorded != skills.skill_sha256(checkout_copy)
    assert _calls(fake)[0]["skills_dir"] == str(copy.resolve())


def test_a_relative_skills_dir_override_means_the_same_folder_to_console_and_script(
    tmp_path, fake, intake_run, monkeypatch
):
    """A relative RUBRICA_SKILLS_DIR is one folder to the console and the script.

    The script resolves it against the folder the console starts it in,
    `dispatch.repo_root()`, not the folder the console itself was started in. The
    console is started elsewhere here, so taking the value against its own
    working folder checks and records a folder the dispatch never uses; and the
    dispatch is handed the absolute path, so the script cannot read it otherwise.
    """
    copy = _candidate_skills(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv("RUBRICA_SKILLS_DIR", os.path.relpath(copy, dispatch.repo_root()))
    console = _console(tmp_path, intake_run.root.parent, fake)
    assert console.skills_dir == copy.resolve()
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    preflight = next(e for e in job.entries if e.label == "check-skills")
    assert f"--skills-dir {copy.resolve()}" in Path(preflight.log).read_text()
    assert _calls(fake)[0]["skills_dir"] == str(copy.resolve())
    recorded = json.loads(intake_run.manifest.read_text())["stages"]["extract"]["skill_sha256"]
    assert recorded == skills.skill_sha256(copy / "rb-extract" / "SKILL.md")


def test_create_run_from_a_folder_and_a_loose_file(tmp_path, fake):
    """One way in: files and folders together are the seed, and triage is next."""
    toy = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "toy"
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "notes.md").write_bytes((toy / "notes.md").read_bytes())
    console = _console(tmp_path, tmp_path / "runs", fake)
    name, _, _ = console.create_run(
        {
            "mode": "survey",
            "target_name": "toy",
            "target_interface": "http",
            "corpus": [str(folder), str(toy / "api.json")],
        }
    )
    assert name in console.list_runs()
    catalogue = json.loads(console.run_paths(name).catalogue.read_text())
    assert sorted(c["path"] for c in catalogue["candidates"] if c["origin"] == "corpus") == [
        "api.json",
        "notes.md",
    ]
    assert pipeline.next_step(console.steps(name)).id.startswith("triage")
    # Read back without the console's own record, the seed is what was given.
    (console._state(name).home / "spec.json").unlink()
    spec = console.run_spec(name)
    assert spec["corpus"] == [str(folder), str(toy / "api.json")]
    assert spec["seed_files"] == [str(toy / "api.json")]


def test_create_run_refuses_intake(tmp_path, fake):
    console = _console(tmp_path, tmp_path / "runs", fake)
    with pytest.raises(ConsoleError, match="survey"):
        console.create_run(
            {"mode": "intake", "target_name": "t", "target_interface": "x", "inputs": ["a"]}
        )


def test_create_run_refuses_an_empty_spec(tmp_path, fake):
    console = _console(tmp_path, tmp_path / "runs", fake)
    with pytest.raises(ConsoleError):
        console.create_run({"mode": "survey", "target_name": "t", "target_interface": "mcp"})


_GOOD_DIRS = {"include": ["/a"], "exclude": [], "dirs": {"/a": True}}


@pytest.mark.parametrize(
    ("key", "value", "words"),
    [
        ("target_name", 5, "target_name is a number"),
        ("target_interface", ["mcp"], "target_interface is a list"),
        ("mode", 0, "mode is a number"),
        ("corpus", [5], "corpus holds a number"),
        ("corpus", ["ok", ""], "corpus holds a string ''"),
        ("corpus", "abc", "corpus is a string"),
        ("exclude", "ab", "exclude is a string"),
        ("exclude", 0, "exclude is a number"),
        ("extra_exclude", "ab", "extra_exclude is a string"),
        ("objective", [], "objective is a list"),
        ("objective", "wide", "objective must be one of breadth, depth"),
        ("objective_note", {}, "objective_note is an object"),
        ("scope_note", False, "scope_note is a boolean"),
        ("selection", {"include": "x", "exclude": [], "dirs": {}}, "selection is an object"),
        ("selection", {"include": ["/a"], "exclude": []}, "selection is an object"),
        ("selection", {**_GOOD_DIRS, "dirs": {"/a": 1}}, "selection is an object"),
        ("selection", {**_GOOD_DIRS, "more": []}, "selection is an object"),
        ("selection", ["/a"], "selection is a list"),
        ("max_rounds", [3], "max_rounds must be a whole number"),
    ],
    ids=repr,
)
def test_create_run_refuses_a_wrong_typed_field_by_name_and_writes_nothing(
    tmp_path, fake, monkeypatch, key, value, words
):
    # POST /api/runs passes the raw body here, so each field is checked by type
    # before survey runs: a number target was a 500, a string corpus became one
    # seed per letter, and a bad selection was saved and broke the form.
    toy = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "toy"
    console = _console(tmp_path, tmp_path / "runs", fake)
    called = []
    monkeypatch.setattr(jobs_mod.subprocess, "run", lambda *a, **k: called.append(a))
    spec = {
        "mode": "survey",
        "target_name": "toy",
        "target_interface": "http",
        "corpus": [str(toy)],
        key: value,
    }
    with pytest.raises(ConsoleError) as err:
        console.create_run(spec)
    assert words in str(err.value) and key in str(err.value)
    assert called == []
    assert console.list_runs() == []
    assert list((tmp_path / "lab").rglob("spec.json")) == []


def test_create_run_trims_strings_and_treats_null_and_empty_as_blank(tmp_path, fake, capsys):
    toy = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "toy"
    console = _console(tmp_path, tmp_path / "runs", fake)
    name, _, _ = console.create_run(
        {
            "mode": None,
            "target_name": "  toy ",
            "target_interface": " http",
            "objective": "",
            "objective_note": None,
            "scope_note": " the api ",
            "corpus": [str(toy)],
            "exclude": None,
            "selection": None,
            "max_rounds": "",
            "unknown": {"not": "checked"},
        }
    )
    request = json.loads(console.run_paths(name).catalogue.read_text())["request"]
    assert request["target"] == {"name": "toy", "interface": "http"}
    assert request["objective"] == "breadth"
    assert request["scope_note"] == "the api"
    assert "objective_note" not in request
    # spec.json holds the checked values, not the body: the raw body once stored
    # nulls and " toy ", and run_spec then warned "ignored" on every read.
    saved = json.loads((console._state(name).home / "spec.json").read_text())
    assert saved == {
        "mode": "survey",
        "target_name": "toy",
        "target_interface": "http",
        "objective": "breadth",
        "scope_note": "the api",
        "corpus": [str(toy)],
    }
    assert None not in saved.values() and set(saved) <= set(jobs_mod._SPEC_SHAPES)
    assert all(jobs_mod._SPEC_SHAPES[k](v) for k, v in saved.items())
    capsys.readouterr()
    spec = console.run_spec(name)
    assert capsys.readouterr().err == ""
    assert spec["source"] == "console" and spec.get("selection") is None


@pytest.mark.parametrize("note", [["a"], 5, {"n": 1}], ids=repr)
def test_a_wrong_typed_note_is_refused_by_name(tmp_path, fake, intake_run, note):
    # server.py checks a note first; this is the guard for a caller that does not.
    console = _console(tmp_path, intake_run.root.parent, fake)
    with pytest.raises(ConsoleError, match="note is a"):
        console.decide(intake_run.root.name, note)


def test_a_round_runs_end_to_end_and_records_its_verdict(tmp_path, fake):
    run = build_toy_run(tmp_path / "runs", upto="reconcile-seal")
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    console.approve_gate(name, 1, "looks right")
    job = console.wait(console.run_to_gate(name, OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    decisions = run.decisions.read_text()
    assert "round 1:" in decisions and "(console)" in decisions
    status = _status(console, name)
    assert status["round-1/score-seal"] == pipeline.DONE
    assert status["round-1/propose-seal-2"] == pipeline.DONE
    # Stopped at a gate, never past one.
    assert next(s for s in console.steps(name) if s.status == pipeline.READY).kind == pipeline.GATE


def test_followup_reseeds_once_and_carries_rejects_to_score(tmp_path, fake):
    run = build_toy_run(tmp_path / "runs")
    ids = run.scenario_ids_with_instances()
    reseed, reject = ids[0], ids[1]
    for sid, verdict in ((reseed, "re-seed"), (reject, "reject")):
        doc = json.loads(run.verdict(sid).read_text())
        doc["verdict"] = verdict
        run.verdict(sid).write_text(json.dumps(doc))
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    # T-232: the followup re-dispatches all three, so each is held to its saved model.
    for stage in ("instantiate", "challenge", "score"):
        _as_dispatched(console, name, stage, OPTS)
    step = pipeline.find(console.steps(name), "followup")
    assert step.status == pipeline.READY
    assert sorted(step.members_todo) == sorted([reseed, reject])
    job = console.wait(console.run_step(name, "followup", OPTS).id, timeout=120)
    calls = _calls(fake)
    inst = [c for c in calls if c["stage"] == "instantiate"]
    assert [(c["member"], c["reseed"]) for c in inst] == [(reseed, "1")]
    assert [c["member"] for c in calls if c["stage"] == "challenge"] == [reseed]
    score = [c for c in calls if c["stage"] == "score"]
    assert len(score) == 1 and reject in score[0]["reject"].split()
    # Once is the budget: the ledger remembers the re-seed.
    assert reseed in console.ledger_view(name)["reseeded"]
    assert job.status in (SUCCEEDED, FAILED)
    # A tool run has no 05-calibration/, so the followup does not run calibrate.
    assert not [e.label for e in job.entries if "calibrate" in e.label]


def _verdicts_to(run, marks: dict[str, str]) -> None:
    for sid, verdict in marks.items():
        doc = json.loads(run.verdict(sid).read_text())
        doc["verdict"] = verdict
        run.verdict(sid).write_text(json.dumps(doc))


def _record_as(console, run, name: str, stage: str, opts: Options) -> None:
    """Save `stage` as dispatched with `opts`, and record manifest.stages the same."""
    from rubrica import cli

    _as_dispatched(console, name, stage, opts)
    skill = console._skill_used(name, stage)
    argv = ["record-stage", "--run", str(run.root), "--stage", stage]
    argv += ["--model", opts.model, "--effort", opts.effort, "--skill", str(skill)]
    assert cli.main(argv) == 0


def _assert_ledger_matches_manifest(console, run, name: str, stages) -> None:
    dispatched = console._state(name).data["dispatched"]
    recorded = _stages(run)
    for stage in stages:
        ran = dispatched[stage]
        assert (recorded[stage]["model"], recorded[stage]["effort"]) == (
            ran["model"],
            ran["effort"],
        ), stage


_THREE = ("instantiate", "challenge", "score")


def _reseed_run(tmp_path, fake):
    """A finished run whose first instance is marked re-seed, with instantiate and
    challenge saved as dispatched with OPTS and the shipped skills."""
    run = build_toy_run(tmp_path / "runs")
    reseed = run.scenario_ids_with_instances()[0]
    _verdicts_to(run, {reseed: "re-seed"})
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    for stage in _THREE:
        _record_as(console, run, name, stage, OPTS)
    return run, console, name, reseed


def test_sends_members_is_the_one_test_for_a_fanout_or_a_followup():
    """T-233: the plain-Run and chained-step model-mix checks share this test."""

    def step(*recipe):
        return pipeline.Step("s", "s", pipeline.FANOUT, recipe=list(recipe))

    def follow(reseed, reject):
        return step({"op": "followup", "reseed": reseed, "reject": reject, "round": 1})

    def recalibrate(ids, reject):
        op = {"op": "calibrate-followup", "recalibrate": ids, "reject": reject, "round": 1}
        return step(op)

    assert jobs_mod._sends_members(step({"op": "fanout", "stage": "x", "ids": ["a"]}))
    assert jobs_mod._sends_members(follow(["s1"], []))
    assert jobs_mod._sends_members(follow([], ["s1"]))
    assert jobs_mod._sends_members(recalibrate(["s1"], []))
    assert jobs_mod._sends_members(recalibrate([], ["s1"]))
    assert not jobs_mod._sends_members(step({"op": "fanout", "stage": "x", "ids": []}))
    assert not jobs_mod._sends_members(follow([], []))
    assert not jobs_mod._sends_members(recalibrate([], []))


def test_a_followup_reseed_with_another_model_is_refused_before_any_dispatch(tmp_path, fake):
    """T-232: the followup's recipe has no fan-out op, so T-228's check missed it and
    a re-seed mixed a second model into instantiate and challenge."""
    run, console, name, _ = _reseed_run(tmp_path, fake)
    jobs_before = len(console.jobs(name))
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "followup", OTHER)
    message = str(refused.value)
    assert "instantiate" in message
    assert "other-model" in message and "test-model" in message
    assert "from scratch" in message
    assert _calls(fake) == []
    assert len(console.jobs(name)) == jobs_before
    # Only challenge's record differing is refused too, naming challenge.
    state = console._state(name)
    with console._lock:
        state.data["dispatched"]["challenge"] = {"model": "other-model", "effort": "high"}
        state.save()
    with pytest.raises(ConsoleError, match="challenge member") as second:
        console.run_step(name, "followup", OPTS)
    assert "re-dispatching challenge" in str(second.value)
    assert _calls(fake) == []
    _assert_ledger_matches_manifest(console, run, name, ("instantiate", "score"))


def test_a_chained_followup_with_another_model_halts_before_any_dispatch(tmp_path, fake):
    run, console, name, _ = _reseed_run(tmp_path, fake)
    step = pipeline.find(console.steps(name), "followup")
    job = console._new_job(name, step, OTHER, repair=False)
    assert console._run_recipe(job, step, OTHER) == HALTED
    assert "instantiate" in job.message and "other-model" in job.message
    assert _calls(fake) == []


def test_a_followup_reseed_with_the_same_model_keeps_both_stages_on_it(tmp_path, fake):
    run, console, name, reseed = _reseed_run(tmp_path, fake)
    job = console.wait(console.run_step(name, "followup", OPTS).id, timeout=120)
    calls = _calls(fake)
    assert [c["member"] for c in calls if c["stage"] == "instantiate"] == [reseed]
    assert [c["member"] for c in calls if c["stage"] == "challenge"] == [reseed]
    assert all(c["model"] == "test-model" for c in calls), job.message
    _assert_ledger_matches_manifest(console, run, name, _THREE)
    for stage in ("instantiate", "challenge"):
        done = console.wait(console.run_step(name, stage, OPTS).id, timeout=120)
        assert done.status == SUCCEEDED, (stage, done.message)
        recorded = _stages(run)[stage]
        assert (recorded["model"], recorded["effort"]) == ("test-model", "medium")
    _assert_ledger_matches_manifest(console, run, name, _THREE)


def test_a_followup_reseeding_every_instance_is_still_held_to_the_earlier_model(tmp_path, fake):
    """With every instance re-seeded no earlier member survives on disk, yet the
    followup records nothing, so manifest.stages would keep the earlier model while
    the ledger said the new one. Checking only the surviving members let that through."""
    run = build_toy_run(tmp_path / "runs")
    ids = run.scenario_ids_with_instances()
    _verdicts_to(run, dict.fromkeys(ids, "re-seed"))
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    for stage in _THREE:
        _record_as(console, run, name, stage, OPTS)
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "followup", OTHER)
    message = str(refused.value)
    assert "instantiate" in message and "other-model" in message and "test-model" in message
    assert _calls(fake) == []
    _assert_ledger_matches_manifest(console, run, name, _THREE)
    job = console.wait(console.run_step(name, "followup", OPTS).id, timeout=120)
    calls = _calls(fake)
    assert sorted(c["member"] for c in calls if c["stage"] == "instantiate") == sorted(ids)
    assert all(c["model"] == "test-model" for c in calls), job.message
    _assert_ledger_matches_manifest(console, run, name, _THREE)


def test_a_followup_reseed_after_a_skill_change_is_refused(tmp_path, fake):
    run, console, name, _ = _reseed_run(tmp_path, fake)
    skill = console._skill_used(name, "instantiate")
    then = hashlib.sha256(skill.read_bytes()).hexdigest()
    skill.write_text(skill.read_text(encoding="utf-8") + "\nEdited.\n", encoding="utf-8")
    now = hashlib.sha256(skill.read_bytes()).hexdigest()
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "followup", OPTS)
    message = str(refused.value)
    assert then[:12] in message and now[:12] in message and str(skill) in message
    assert "instantiate" in message
    assert _calls(fake) == []


def test_a_reject_only_followup_is_held_to_scores_earlier_model(tmp_path, fake):
    """A reject re-dispatches score through the same member path, so it is held to
    the model score ran with (T-232), and instantiate and challenge are not asked."""
    run = build_toy_run(tmp_path / "runs")
    reject = run.scenario_ids_with_instances()[1]
    _verdicts_to(run, {reject: "reject"})
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    _record_as(console, run, name, "score", OPTS)
    assert "instantiate" not in console._state(name).data["dispatched"]
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "followup", OTHER)
    message = str(refused.value)
    assert "score" in message and "other-model" in message and "test-model" in message
    # T-236: the way out is the restart from round 1, not this step's outputs, which
    # the followup has none of -- even in this one-round run.
    assert "round 1" in message and "03-score/round-N.json" in message
    assert _OLD_ADVICE not in message
    assert _calls(fake) == []
    _assert_ledger_matches_manifest(console, run, name, ("score",))
    job = console.wait(console.run_step(name, "followup", OPTS).id, timeout=120)
    calls = _calls(fake)
    assert [c["stage"] for c in calls] == ["score"]
    assert reject in calls[0]["reject"].split() and calls[0]["model"] == "test-model"
    assert job.status in (SUCCEEDED, FAILED)
    _assert_ledger_matches_manifest(console, run, name, ("score",))


def _put_round_two_part(run) -> None:
    """Round 2's one part by hand, with the scenario list counted as sealed after it,
    so round 2's score is ready (the fake cannot write a real round-2 part)."""
    run.scenario_round_dir(2).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(run.scenario_part(1, "r1-b01"), run.scenario_part(2, "r2-b01"))
    later = run.scenario_part(2, "r2-b01").stat().st_mtime + 5
    os.utime(run.scenarios, (later, later))


def _round_two(tmp_path, fake, *, proposed: bool):
    """Round 1 proposed and scored with OPTS, and round 2 open with one batch.

    `proposed` puts round 2's part on disk by hand, so round 2's score is ready.
    """
    run = build_toy_run(tmp_path / "runs", upto="score-seal")
    doc = json.loads(run.coverage_round(1).read_text())
    doc["verdict"] = "continue"
    run.coverage_round(1).write_text(json.dumps(doc))
    manifest = json.loads(run.manifest.read_text())
    manifest["limits"]["max_rounds"] = 3
    run.manifest.write_text(json.dumps(manifest))
    plan = json.loads(run.batches(1).read_text())
    plan["round"] = 2
    plan["batches"][0]["id"] = "r2-b01"
    run.batches(2).write_text(json.dumps(plan))
    if proposed:
        _put_round_two_part(run)
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    for stage in ("propose", "score"):
        _record_as(console, run, name, stage, OPTS)
    return run, console, name


def _saved(console, name, stage):
    data = console._state(name).data
    return [data[key].get(stage) for key in ("dispatched", "skill_digests")]


def test_round_twos_propose_with_another_model_is_refused_and_keeps_the_saved_model(tmp_path, fake):
    """T-234: round 2's step counted only its own round's members, so another model
    passed T-228's check, the saved model was forgotten, and the record overwritten."""
    run, console, name = _round_two(tmp_path, fake, proposed=False)
    step = pipeline.find(console.steps(name), "round-2/propose")
    assert step.status == pipeline.READY and step.members_done == []
    saved = _saved(console, name, "propose")
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "round-2/propose", OTHER)
    message = str(refused.value)
    assert "round 2" in message and "propose" in message
    assert "other-model" in message and "test-model" in message
    assert "from scratch" in message
    # The chained path, which never passes `_check_runnable`, halts before forgetting.
    job = console._new_job(name, step, OTHER, repair=False)
    assert console._run_recipe(job, step, OTHER) == HALTED
    assert "round 2" in job.message and "other-model" in job.message
    assert _calls(fake) == []
    assert _saved(console, name, "propose") == saved
    _assert_ledger_matches_manifest(console, run, name, ("propose", "score"))


def test_round_twos_score_with_another_model_is_refused_plain_and_chained(tmp_path, fake):
    run, console, name = _round_two(tmp_path, fake, proposed=True)
    step = pipeline.find(console.steps(name), "round-2/score")
    assert step.status in (pipeline.READY, pipeline.FAILED, pipeline.DONE), step.status
    saved = _saved(console, name, "score")
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "round-2/score", OTHER)
    message = str(refused.value)
    assert "round 2" in message and "score" in message
    assert "other-model" in message and "test-model" in message
    assert "from scratch" in message
    job = console._new_job(name, step, OTHER, repair=False)
    assert console._run_recipe(job, step, OTHER) == HALTED
    assert "round 2" in job.message and "score" in job.message
    assert "other-model" in job.message and "test-model" in job.message
    assert _calls(fake) == []
    assert _saved(console, name, "score") == saved
    _assert_ledger_matches_manifest(console, run, name, ("propose", "score"))


def test_round_two_with_the_earlier_model_runs_and_keeps_its_record(tmp_path, fake):
    run, console, name = _round_two(tmp_path, fake, proposed=False)
    # The fake cannot write a real round-2 part, so only the dispatch is asserted:
    # it went out with the earlier model, and nothing recorded another one.
    console.wait(console.run_step(name, "round-2/propose", OPTS).id, timeout=120)
    sent = [c for c in _calls(fake) if c["stage"] == "propose"]
    assert [c["member"] for c in sent] == ["r2-b01"]
    assert all(c["model"] == "test-model" for c in sent)
    _put_round_two_part(run)
    job = console.wait(console.run_step(name, "round-2/score", OPTS).id, timeout=120)
    assert [c["model"] for c in _calls(fake) if c["stage"] == "score"] == ["test-model"]
    assert job.status == SUCCEEDED, job.message
    for stage in ("propose", "score"):
        recorded = _stages(run)[stage]
        assert (recorded["model"], recorded["effort"]) == ("test-model", "medium"), stage
    _assert_ledger_matches_manifest(console, run, name, ("propose", "score"))


def test_propose_from_scratch_in_every_round_still_forgets_the_saved_model(tmp_path, fake):
    run, console, name = _round_two(tmp_path, fake, proposed=False)
    shutil.move(run.scenario_parts_dir, tmp_path / "set-aside-scenarios")
    state = console._state(name)
    with console._lock:
        state.data["skills"]["propose"] = str(tmp_path / "stale" / "SKILL.md")
        state.save()
    step = pipeline.find(console.steps(name), "round-1/propose")
    assert step.members_done == [] and step.members_todo == ["r1-b01"]
    console.wait(console.run_step(name, "round-1/propose", OTHER).id, timeout=120)
    sent = [c for c in _calls(fake) if c["stage"] == "propose"]
    assert [c["model"] for c in sent] == ["other-model"]
    data = console._state(name).data
    assert data["dispatched"]["propose"] == {"model": "other-model", "effort": "high"}
    # The stale path saved for the earlier members went with them.
    assert data["skills"].get("propose") != str(tmp_path / "stale" / "SKILL.md")


_OLD_ADVICE = "move its existing outputs aside"


def test_round_twos_refusal_names_the_restart_from_round_one_not_this_rounds_outputs(
    tmp_path, fake
):
    """T-235: the refusal said to move this step's outputs aside, but round 1's parts
    still count, so following it brought the same refusal back."""
    run, console, name = _round_two(tmp_path, fake, proposed=True)
    # The old advice, followed: round 2's propose parts moved aside.
    shutil.move(run.scenario_round_dir(2), tmp_path / "set-aside-round-2")
    assert run.score_part(1).exists() and run.scenario_part(1, "r1-b01").exists()
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "round-2/propose", OTHER)
    message = str(refused.value)
    assert "round 2" in message and "other-model" in message
    assert _OLD_ADVICE not in message
    assert "round 1" in message and "02-scenarios/round-N/" in message
    assert "03-score/" in message
    # The earlier rounds' values are named as the other way on.
    assert "Otherwise use test-model at medium effort" in message
    assert _calls(fake) == []


def test_a_single_round_stages_refusal_still_says_run_it_from_scratch(
    tmp_path, fake, intake_run, monkeypatch
):
    console, name, _ = _partial_extract(tmp_path, fake, intake_run, monkeypatch)
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "extract", OTHER)
    message = str(refused.value)
    assert message.endswith(jobs_mod._FROM_SCRATCH)
    assert "round 1" not in message


def test_following_the_round_one_restart_lets_another_model_run(tmp_path, fake):
    run, console, name = _round_two(tmp_path, fake, proposed=False)
    with pytest.raises(ConsoleError):
        console.run_step(name, "round-2/propose", OTHER)
    # The new advice, followed: every round's propose and score parts moved aside.
    shutil.move(run.scenario_parts_dir, tmp_path / "set-aside-scenarios")
    shutil.move(run.score_parts_dir, tmp_path / "set-aside-score")
    step = pipeline.find(console.steps(name), "round-1/propose")
    assert step.members_done == [] and step.members_todo == ["r1-b01"]
    console.wait(console.run_step(name, "round-1/propose", OTHER).id, timeout=120)
    sent = [c for c in _calls(fake) if c["stage"] == "propose"]
    assert [c["model"] for c in sent] == ["other-model"]
    assert console._state(name).data["dispatched"]["propose"] == {
        "model": "other-model",
        "effort": "high",
    }


def _reject_run(tmp_path, fake):
    """A finished one-round run with one instance marked reject and score saved."""
    run = build_toy_run(tmp_path / "runs")
    _verdicts_to(run, {run.scenario_ids_with_instances()[1]: "reject"})
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    _record_as(console, run, name, "score", OPTS)
    return run, console, name


def test_a_followup_rejects_refusal_names_the_restart_from_round_one(tmp_path, fake):
    """T-236: the reject's refusal said to move the step's outputs aside, but the
    followup writes none and every round's score part counts, so the advice looped."""
    run, console, name = _reject_run(tmp_path, fake)
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "followup", OTHER)
    message = str(refused.value)
    assert "re-dispatching score" in message and "other-model" in message
    assert _OLD_ADVICE not in message
    assert message.endswith(
        jobs_mod._restart_from_round_one("score", {"model": "test-model", "effort": "medium"})
    )
    assert "Otherwise use test-model at medium effort" in message
    assert _calls(fake) == []


def test_the_in_job_reject_recheck_halts_naming_the_restart_from_round_one(tmp_path, fake):
    run, console, name = _reject_run(tmp_path, fake)
    step = pipeline.find(console.steps(name), "followup")
    job = console._new_job(name, step, OTHER, repair=False)
    op = {"op": "followup", "reseed": [], "reject": [], "round": 1}
    with pytest.raises(jobs_mod._Stop) as stopped:
        console._followup(job, run, op, OTHER)
    assert stopped.value.status == HALTED
    reason = stopped.value.message
    assert "re-dispatching score" in reason and "other-model" in reason
    assert _OLD_ADVICE not in reason
    assert "round 1" in reason and "Otherwise use test-model at medium effort" in reason
    assert _calls(fake) == []


def test_following_the_reject_advice_clears_the_refusal(tmp_path, fake):
    run, console, name = _reject_run(tmp_path, fake)
    step = pipeline.find(console.steps(name), "followup")
    assert console._dispatch_conflict(name, step, OTHER)
    # The advice, followed: every round's propose and score parts moved aside.
    shutil.move(run.scenario_parts_dir, tmp_path / "set-aside-scenarios")
    shutil.move(run.score_parts_dir, tmp_path / "set-aside-score")
    assert console._dispatch_conflict(name, step, OTHER) is None
    assert console._score_conflict(name, step.title, OTHER) is None


def test_a_followup_reseeds_refusal_names_the_stage_step_to_run_from_scratch(tmp_path, fake):
    """T-236: "run the step from scratch" named the followup, which writes nothing;
    the outputs that count are instantiate's (or challenge's), from its own step."""
    run, console, name, _ = _reseed_run(tmp_path, fake)
    steps = console.steps(name)
    inst = pipeline.find(steps, "instantiate").title
    chal = pipeline.find(steps, "challenge").title
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "followup", OTHER)
    message = str(refused.value)
    assert "re-dispatching instantiate" in message
    assert _OLD_ADVICE not in message
    assert f'Run "{inst}" from scratch' in message and "04-instances/" in message
    assert "Otherwise use test-model at medium effort" in message
    # Instantiate moved to the other model: challenge is refused, naming its own step.
    state = console._state(name)
    with console._lock:
        state.data["dispatched"]["instantiate"] = {"model": "other-model", "effort": "high"}
        state.save()
    with pytest.raises(ConsoleError) as second:
        console.run_step(name, "followup", OTHER)
    message = str(second.value)
    assert "re-dispatching challenge" in message
    assert f'Run "{chal}" from scratch' in message and "05-verdicts/" in message
    assert _calls(fake) == []


# -- calibrate and its repair, on a run with an artifact scenario (B9a) ---------------


@pytest.fixture(scope="module")
def artifact_reference(tmp_path_factory) -> Path:
    """A complete toy artifact run whose instances pass calibrate: what the fake
    copies when a test needs a rebuilt instance that passes."""
    return build_toy_artifact_run(tmp_path_factory.mktemp("artifact-ref")).root


@pytest.fixture(scope="module")
def failing_reference(tmp_path_factory) -> Path:
    """The same run, with scn-plan's reference_b failing calibrate: what the fake
    copies when a test needs a rebuilt instance that fails again."""
    run = build_toy_artifact_run(tmp_path_factory.mktemp("failing-ref"))
    reference_b_below_1(run)
    return run.root


# The steps the toy artifact run writes no output for (the builder writes only the
# reconcile parts the seal reads), accepted so the steps after them can run.
_ARTIFACT_RUN_SKIPS = (
    "reconcile-subjects",
    "reconcile-contradict",
    "reconcile-services",
    "synthesise-interfaces",
)
# calibrate and its layer-1 gate, as B9a runs them before a check-refs.
_CALIBRATE = ["calibrate", "validate calibrate"]
# The rejection, as B9 runs it: score with the notice, then both seals.
_REJECTION = [
    "dispatch score",
    "validate score",
    "propose-seal",
    "validate propose-seal",
    "score-seal 1",
    "validate score-seal",
]


def _artifact_console(tmp_path, fake, monkeypatch, ref: Path, *, upto=None, fail=True):
    """The toy artifact run, built to `upto`, and a console whose fake copies from `ref`.

    With `fail`, scn-plan's reference_b fails calibrate; on a run built past
    calibrate, calibrate runs again, so its verdict is current and failing.
    instantiate, challenge and score are saved as dispatched with OPTS.
    """
    monkeypatch.setenv("FAKE_REF", str(ref))
    run = build_toy_artifact_run(tmp_path / "runs", upto=upto)
    if fail:
        reference_b_below_1(run)
        if upto is None:
            assert calibrate_run(run), "fixture-cannot-reach: scn-plan must fail calibrate"
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    state = console._state(name)
    with console._lock:
        state.data["accepted"] = list(_ARTIFACT_RUN_SKIPS)
        state.save()
    for stage in _THREE:
        _record_as(console, run, name, stage, OPTS)
    return run, console, name


def _record_order(console, monkeypatch) -> list[str]:
    """Each command a job runs, by its label, and each dispatch, as `dispatch <stage>`,
    in the order they start."""
    order: list[str] = []
    cli, members = console._cli, console._dispatch_members

    def record_cli(job, args, label):
        order.append(label)
        return cli(job, args, label)

    def record_members(job, run, stage, ids, opts, **kw):
        if ids:
            order.append(f"dispatch {stage}")
        return members(job, run, stage, ids, opts, **kw)

    monkeypatch.setattr(console, "_cli", record_cli)
    monkeypatch.setattr(console, "_dispatch_members", record_members)
    return order


def _calibration_followup(console, name) -> dict:
    return pipeline.find(console.steps(name), "calibrate-followup").recipe[0]


def test_the_calibrate_step_leaves_a_failing_instance_to_its_followup(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """calibrate's exit 1, and check-refs' lines for the failing verdict, are the
    follow-up's to act on (B9a), so the code step is done, not failed."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, artifact_reference, upto="challenge"
    )
    assert pipeline.find(console.steps(name), "calibrate").status == pipeline.READY
    job = console.wait(console.run_step(name, "calibrate", OPTS).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    assert [(e.label, e.exit) for e in job.entries] == [
        ("calibrate", 1),
        ("validate calibrate", 0),
        ("check-refs", 1),
    ]
    assert run.calibration("scn-plan").is_file()
    steps = console.steps(name)
    assert pipeline.find(steps, "calibrate").status == pipeline.DONE
    follow = pipeline.find(steps, "calibrate-followup")
    assert follow.status == pipeline.READY
    assert (follow.recipe[0]["recalibrate"], follow.recipe[0]["reject"]) == (["scn-plan"], [])
    assert _calls(fake) == []


def test_a_stray_verdict_fails_the_calibrate_step_and_no_instance_is_repaired(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """A verdict for no scenario is not calibrate's to clear: check-refs names it,
    the code step shows it as findings, and the follow-up lists no instance for it."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, artifact_reference, fail=False
    )
    shutil.copyfile(run.calibration("scn-quiet"), run.calibration("scn-stray"))
    job = console.wait(console.run_step(name, "calibrate", OPTS).id, timeout=60)
    assert job.status == FAILED, job.message
    findings = Path(job.findings_file).read_text(encoding="utf-8")
    assert "05-calibration/scn-stray.json" in findings
    steps = console.steps(name)
    assert pipeline.find(steps, "calibrate").status == pipeline.FAILED
    follow = pipeline.find(steps, "calibrate-followup").recipe[0]
    assert (follow["recalibrate"], follow["reject"]) == ([], [])


def test_the_followup_runs_calibrate_before_check_refs(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """The one re-dispatch: instantiate with calibrate's lines, challenge, then
    calibrate before check-refs, so check-refs never reads an out-of-date verdict.
    The first calibrate reads the lines the re-dispatch carries."""
    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "calibrate-followup", OPTS).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    assert order == [
        "check-skills",
        "calibrate",
        "dispatch instantiate",
        "dispatch challenge",
        "validate challenge",
        *_CALIBRATE,
        "check-refs",
    ]
    [inst] = [c for c in _calls(fake) if c["stage"] == "instantiate"]
    assert inst["member"] == "scn-plan" and inst["reseed"] is None
    # calibrate's own line, verbatim: the file it blamed and why.
    line = f"[calibrate] {run.reference_b('scn-plan')}: reference_b scores 0.667, below 1.0"
    assert inst["findings_text"] == line + "\n"
    assert [c["member"] for c in _calls(fake) if c["stage"] == "challenge"] == ["scn-plan"]
    # The re-dispatch is spent, in the one set a re-seed spends too.
    assert console.ledger_view(name)["reseeded"] == ["scn-plan"]
    # The rebuilt instance passes, so nothing is left to do.
    assert pipeline.find(console.steps(name), "calibrate-followup").status == pipeline.DONE


def test_an_instance_that_fails_again_is_rejected_after_calibrate_runs(
    tmp_path, fake, monkeypatch, failing_reference
):
    """A second failure is a rejection through score. calibrate runs between the
    re-dispatch and the rejection: dispatch-stage.sh refuses (exit 2) to reject an
    accepted instance whose verdict is out of date."""
    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, failing_reference)
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "calibrate-followup", OPTS).id, timeout=120)
    assert order == [
        "check-skills",
        "calibrate",
        "dispatch instantiate",
        "dispatch challenge",
        "validate challenge",
        *_CALIBRATE,
        "dispatch score",
        "validate score",
    ]
    [score] = [c for c in _calls(fake) if c["stage"] == "score"]
    assert score["reject"] == "scn-plan" and score["model"] == "test-model"
    # The fake's score rules nothing, so its part still rules scn-plan active:
    # validate --stage score --rejected names that, and the step ends with the line
    # as its finding, before the seals, so a chain stops instead of paying for score
    # again.
    assert job.status == FAILED, job.message
    findings = Path(job.findings_file).read_text(encoding="utf-8")
    assert "scn-plan is named by the rejection notice, and the part rules it active" in findings


def test_a_spent_instance_goes_straight_to_its_rejection(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """Already re-dispatched once (a re-seed spends the same budget), so its first
    calibration failure is rejected, with no rebuild first. The fake's score rules
    nothing, so the step stops at its gate."""
    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    state = console._state(name)
    with console._lock:
        state.data["reseeded"] = ["scn-plan"]
        state.save()
    assert _calibration_followup(console, name)["reject"] == ["scn-plan"]
    order = _record_order(console, monkeypatch)
    console.wait(console.run_step(name, "calibrate-followup", OPTS).id, timeout=120)
    assert order == ["check-skills", "dispatch score", "validate score"]
    assert [c["stage"] for c in _calls(fake)] == ["score"]


def test_the_challenge_followup_calibrates_before_its_check_refs(
    tmp_path, fake, monkeypatch, failing_reference
):
    """With 05-calibration/ on disk, a re-seed makes the instance's verdict out of
    date, so calibrate runs before check-refs. A failing verdict of an accepted
    instance is the calibration follow-up's, and the re-seed spent the instance's
    one re-dispatch, so that follow-up lists it under reject at its first failure."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, failing_reference, fail=False
    )
    _verdicts_to(run, {"scn-plan": "re-seed"})
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "followup", OPTS).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    assert order == [
        "check-skills",
        "dispatch instantiate",
        "dispatch challenge",
        "validate challenge",
        *_CALIBRATE,
        "check-refs",
    ]
    assert console.ledger_view(name)["reseeded"] == ["scn-plan"]
    follow = _calibration_followup(console, name)
    assert (follow["recalibrate"], follow["reject"]) == ([], ["scn-plan"])


def test_a_calibration_repair_with_another_model_is_refused_before_any_dispatch(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """It re-dispatches instantiate and challenge, then score, so each is held to
    the model its earlier members ran with, as the challenge follow-up is (T-232)."""
    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "calibrate-followup", OTHER)
    message = str(refused.value)
    assert "re-dispatching instantiate" in message and "other-model" in message
    state = console._state(name)
    with console._lock:
        state.data["reseeded"] = ["scn-plan"]
        state.save()
    with pytest.raises(ConsoleError) as second:
        console.run_step(name, "calibrate-followup", OTHER)
    assert "re-dispatching score" in str(second.value)
    assert _calls(fake) == []


def test_a_repair_with_no_line_from_calibrate_dispatches_nothing(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """The re-dispatch carries calibrate's lines for the instance. With none, it
    would arrive as a first dispatch, so the job halts before anything is spent."""
    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    cli = console._cli

    def silent_calibrate(job, args, label):
        code, out = cli(job, args, label)
        return (code, "") if label == "calibrate" else (code, out)

    monkeypatch.setattr(console, "_cli", silent_calibrate)
    job = console.wait(console.run_step(name, "calibrate-followup", OPTS).id, timeout=60)
    assert job.status == HALTED
    assert "scn-plan" in job.message and "nothing was dispatched" in job.message
    assert _calls(fake) == []
    assert console.ledger_view(name)["reseeded"] == []


def test_an_instance_that_passes_by_the_time_calibrate_runs_is_dropped(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """The step listed scn-plan under recalibrate from a current, failing verdict, but
    its files pass when calibrate runs (here the verdict was edited to fail). calibrate
    then prints no line for it, and its verdict passes, so there is nothing to redo:
    it is dropped, nothing is dispatched, and its one re-dispatch is unspent. Measured
    before: the job halted on "calibrate printed no line for scn-plan", with no
    next action."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, artifact_reference, fail=False
    )

    def fail(verdict):
        finding = {"file": "reference_b.json", "message": "reference_b scores 0.667, below 1.0"}
        verdict.update(ok=False, findings=[finding])

    doc = json.loads(run.calibration("scn-plan").read_text())
    fail(doc)
    run.calibration("scn-plan").write_text(json.dumps(doc), encoding="utf-8")
    assert _calibration_followup(console, name)["recalibrate"] == ["scn-plan"], (
        "fixture-cannot-reach: scn-plan must be listed under recalibrate"
    )
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "calibrate-followup", OPTS).id, timeout=60)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    assert "scn-plan" in job.message and "no re-dispatch was spent" in job.message
    assert order == ["check-skills", "calibrate", "check-refs"]
    assert _calls(fake) == []
    assert console.ledger_view(name)["reseeded"] == []
    assert pipeline.find(console.steps(name), "calibrate-followup").status == pipeline.DONE


# -- a re-dispatch of instantiate or challenge, once calibrate has run (B9a) ----------


def test_a_repaired_instantiate_step_calibrates_before_check_refs(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """Once 05-calibration/ exists, check-refs holds each verdict to its instance's
    files. So the instantiate step runs calibrate before its check-refs, in the
    repair's re-check and after its re-dispatch. Without that, the re-check reads a
    verdict older than the edited task.json, a line that names no member, and the
    repair cannot start."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, artifact_reference, fail=False
    )
    # A finding on scn-plan's own slice. calibrate can still read the instance, so
    # the verdict it writes for it is current.
    task = json.loads(run.artifact_task("scn-plan").read_text())
    task["task_id"] = "scn-other"
    run.artifact_task("scn-plan").write_text(json.dumps(task), encoding="utf-8")
    first = console.wait(console.run_step(name, "instantiate", OPTS).id, timeout=60)
    assert first.status == FAILED, first.message
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "instantiate", OPTS, repair=True).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    checks = ["validate instantiate", *_CALIBRATE, "check-refs"]
    assert order == [*checks, "dispatch instantiate", *checks, "record-stage instantiate"]
    [inst] = [c for c in _calls(fake) if c["stage"] == "instantiate"]
    assert inst["member"] == "scn-plan" and "task_id" in inst["findings_text"]
    assert pipeline.find(console.steps(name), "calibrate").status == pipeline.DONE


def test_a_repaired_challenge_step_calibrates_before_check_refs(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """The same for challenge. scn-plan fails calibrate and challenge accepted it, so
    its lines are the calibration follow-up's, and the repaired step is done."""
    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    run.verdict("scn-quiet").unlink()
    monkeypatch.setenv("FAKE_BAD", "challenge:scn-quiet")
    first = console.wait(console.run_step(name, "challenge", OPTS).id, timeout=60)
    assert first.status == FAILED, first.message
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "challenge", OPTS, repair=True).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    assert order == [
        "validate challenge",
        "dispatch challenge",
        "validate challenge",
        *_CALIBRATE,
        "check-refs",
        "record-stage challenge",
    ]
    calls = [c["member"] for c in _calls(fake) if c["stage"] == "challenge"]
    assert calls == ["scn-quiet", "scn-quiet"]
    follow = _calibration_followup(console, name)
    assert (follow["recalibrate"], follow["reject"]) == (["scn-plan"], [])


@pytest.mark.parametrize(("verdict", "key"), [("re-seed", "reseed"), ("reject", "reject")])
@pytest.mark.parametrize("stage", ["instantiate", "challenge"])
def test_a_failing_instance_challenge_did_not_accept_does_not_fail_the_step(
    tmp_path, fake, monkeypatch, failing_reference, stage, verdict, key
):
    """scn-plan fails calibrate, and challenge judged it re-seed or reject, so its lines
    are B9's follow-up's, not a finding of the step that calibrates before its
    check-refs. As a finding they would route to scn-plan: a challenge repair spent on
    files challenge cannot change, or a re-instantiation outside the B9a budget with
    nothing in `reseeded`. The step runs for scn-quiet alone."""
    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, failing_reference)
    _verdicts_to(run, {"scn-plan": verdict})
    if stage == "instantiate":
        shutil.rmtree(run.instance_dir("scn-quiet"))
    else:
        run.verdict("scn-quiet").unlink()
    job = console.wait(console.run_step(name, stage, OPTS).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    assert [(c["stage"], c["member"]) for c in _calls(fake)] == [(stage, "scn-quiet")]
    assert console.ledger_view(name)["reseeded"] == []
    follow = pipeline.find(console.steps(name), "followup").recipe[0]
    assert follow[key] == ["scn-plan"]


def test_a_rejection_that_did_not_take_is_the_b9_followups_own_finding(
    tmp_path, fake, monkeypatch, failing_reference
):
    """scn-plan fails calibrate, and challenge judged it reject, so B9's follow-up
    rejects it through score. The fake's score rules nothing, so its part still rules
    scn-plan active. validate --stage score --rejected names that, and the line is the
    step's own finding, before the seals: left alone, the step would read as done, and
    running it again would pay for score again with nothing changed."""
    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, failing_reference)
    _verdicts_to(run, {"scn-plan": "reject"})
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "followup", OPTS).id, timeout=120)
    assert order == ["check-skills", "dispatch score", "validate score"]
    [score] = [c for c in _calls(fake) if c["stage"] == "score"]
    assert score["reject"] == "scn-plan"
    assert job.status == FAILED, (job.message, [(e.label, e.status) for e in job.entries])
    findings = Path(job.findings_file).read_text(encoding="utf-8")
    assert "scn-plan is named by the rejection notice, and the part rules it active" in findings


@pytest.mark.parametrize("stage", ["instantiate", "challenge"])
@pytest.mark.parametrize("target", ["artifact-before-calibrate", "tool"])
def test_with_no_calibration_the_step_runs_no_calibrate(
    tmp_path, fake, monkeypatch, artifact_reference, stage, target
):
    """Before calibrate has run, and on a tool run, there is no calibration verdict
    to hold current, so the step runs as it did before: no calibrate."""
    if target == "tool":
        run = build_toy_run(tmp_path / "runs")
        console = _console(tmp_path, run.root.parent, fake)
        name = run.root.name
        for done in _THREE:
            _record_as(console, run, name, done, OPTS)
    else:
        run, console, name = _artifact_console(
            tmp_path, fake, monkeypatch, artifact_reference, upto="challenge", fail=False
        )
    sid = run.scenario_ids_with_instances()[0]
    if stage == "instantiate":
        shutil.rmtree(run.instance_dir(sid))
    else:
        run.verdict(sid).unlink()
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, stage, OPTS).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    assert order == [
        "check-skills",
        f"dispatch {stage}",
        f"validate {stage}",
        "check-refs",
        f"record-stage {stage}",
    ]
    assert not run.calibration_dir.exists()


@pytest.mark.parametrize(
    ("case", "verdict_line"),
    [("reference_b-gone", True), ("reference_b-and-verdict-gone", True), ("task-gone", False)],
)
def test_an_instance_calibrate_cannot_read_is_repaired_with_its_verdict_line(
    tmp_path, fake, monkeypatch, artifact_reference, case, verdict_line
):
    """After calibrate, a verdict still out of date or missing means calibrate could
    not read that instance. In the instantiate step's repair, that line goes to the
    instance's member with the lines on its files, so the repair starts rather than
    stopping on a line that names no member. With task.json gone, layer 1 stops the
    re-check first, on the expected.json it then asks for, and that line routes as
    any instance file's does."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, artifact_reference, fail=False
    )
    if case == "task-gone":
        run.artifact_task("scn-plan").unlink()
    else:
        run.reference_b("scn-plan").unlink()
    if case == "reference_b-and-verdict-gone":
        run.calibration("scn-plan").unlink()
    first = console.wait(console.run_step(name, "instantiate", OPTS).id, timeout=60)
    assert first.status == FAILED, first.message
    job = console.wait(console.run_step(name, "instantiate", OPTS, repair=True).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    [inst] = [c for c in _calls(fake) if c["stage"] == "instantiate"]
    assert inst["member"] == "scn-plan"
    sent = inst["findings_text"]
    assert "04-instances/scn-plan/" in sent
    assert ("05-calibration/scn-plan.json" in sent) is verdict_line
    # Rebuilt and calibrated again: the verdict is current, and passes.
    assert pipeline.find(console.steps(name), "calibrate").status == pipeline.DONE
    assert pipeline.find(console.steps(name), "calibrate-followup").status == pipeline.DONE


def test_a_malformed_old_verdict_names_its_member(tmp_path, fake, monkeypatch, artifact_reference):
    """Carry 40: scn-plan's old verdict does not parse, and calibrate cannot read its
    instance, so it does not write the verdict again. Like an out-of-date or missing
    one, it is a verdict calibrate could not write, so in the instantiate step's
    repair its line goes to scn-plan with the line on the instance's file. The
    repair starts rather than stopping on a line that names no member."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, artifact_reference, fail=False
    )
    run.reference_b("scn-plan").unlink()
    run.calibration("scn-plan").write_text("{not json", encoding="utf-8")
    first = console.wait(console.run_step(name, "instantiate", OPTS).id, timeout=60)
    assert first.status == FAILED, first.message
    job = console.wait(console.run_step(name, "instantiate", OPTS, repair=True).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.status) for e in job.entries])
    [inst] = [c for c in _calls(fake) if c["stage"] == "instantiate"]
    assert inst["member"] == "scn-plan"
    sent = inst["findings_text"]
    assert f"[refs] {run.reference_b('scn-plan')}: " in sent
    assert f"[refs] {run.calibration('scn-plan')}: malformed JSON" in sent
    assert pipeline.find(console.steps(name), "calibrate").status == pipeline.DONE


def test_a_stray_verdict_stops_an_instantiate_repair_unspent(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """A verdict for no scenario is no instance's to repair: its line names no
    member, so the repair does not start, nothing is dispatched, and the step keeps
    its one repair."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, artifact_reference, fail=False
    )
    shutil.copyfile(run.calibration("scn-quiet"), run.calibration("scn-stray"))
    first = console.wait(console.run_step(name, "instantiate", OPTS).id, timeout=60)
    assert first.status == FAILED, first.message
    job = console.wait(console.run_step(name, "instantiate", OPTS, repair=True).id, timeout=60)
    assert job.status == FAILED
    assert "name no member" in job.message and "05-calibration/scn-stray.json" in job.message
    assert _calls(fake) == []
    assert console._state(name).data["attempts"]["instantiate"] == 1


def test_only_the_instantiate_step_takes_an_unread_instances_verdict_line(tmp_path):
    """instantiate rebuilds the instance, so only its repair takes the line on a
    verdict calibrate could not write, and only once its recipe calibrates.
    Challenge's members write verdicts of their own, not instance files."""
    ledger = pipeline.Ledger(accepted=set(_ARTIFACT_RUN_SKIPS))
    run = build_toy_artifact_run(tmp_path / "after")
    run.reference_b("scn-plan").unlink()
    assert calibrate_run(run), "fixture-cannot-reach: calibrate must fail to read scn-plan"
    steps = pipeline.steps(run, ledger)
    assert jobs_mod._unread_instances(run, pipeline.find(steps, "instantiate")) == {"scn-plan"}
    assert jobs_mod._unread_instances(run, pipeline.find(steps, "challenge")) == frozenset()
    before = build_toy_artifact_run(tmp_path / "before", upto="challenge")
    step = pipeline.find(pipeline.steps(before, ledger), "instantiate")
    assert jobs_mod._unread_instances(before, step) == frozenset()


@pytest.mark.parametrize("unreadable", ["seed-schema", "reference_b-gone"])
def test_a_calibrate_step_that_can_read_no_instance_fails_on_each_verdict(
    tmp_path, fake, monkeypatch, artifact_reference, unreadable
):
    """calibrate writes no verdict, and so no 05-calibration/, when it can read no
    instance. check-refs then reports no verdict at all, so validate's lines are
    the only report of the verdicts calibrate owes: they fail the step and are in
    its findings. Were they left, a seed that fails its schema would pass every
    gate, the step would read as succeeded and still be ready, and "Run to next
    gate" would run it again with no end."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, artifact_reference, upto="challenge", fail=False
    )
    for sid in ARTIFACT_SIDS:
        if unreadable == "seed-schema":
            seed = json.loads(run.seed(sid).read_text(encoding="utf-8"))
            seed["extra"] = True
            run.seed(sid).write_text(json.dumps(seed), encoding="utf-8")
        else:
            run.reference_b(sid).unlink()
    job = console.wait(console.run_step(name, "calibrate", OPTS).id, timeout=60)
    assert not run.calibration_dir.exists()
    assert job.status == FAILED, (job.message, [(e.label, e.status) for e in job.entries])
    findings = Path(job.findings_file).read_text(encoding="utf-8")
    for sid in ARTIFACT_SIDS:
        assert str(run.calibration(sid)) in findings
    assert pipeline.find(console.steps(name), "calibrate").status == pipeline.FAILED


def test_calibrate_failure_cause_reaches_the_findings_file(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """Carry 41: calibrate could read no instance, so validate's lines on the verdicts
    it owes fail the step. calibrate's own lines name the cause, each instance file
    it could not read. They go into the findings file after validate's lines, not
    only into calibrate's log, and the count in the message stays validate's."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, artifact_reference, upto="challenge", fail=False
    )
    for sid in ARTIFACT_SIDS:
        run.reference_b(sid).unlink()
    job = console.wait(console.run_step(name, "calibrate", OPTS).id, timeout=60)
    assert job.status == FAILED, (job.message, [(e.label, e.status) for e in job.entries])
    assert [(e.label, e.exit) for e in job.entries] == [
        ("calibrate", 1),
        ("validate calibrate", 1),
    ]
    assert job.message == "validate calibrate reported 2 finding(s)"
    log = Path(job.entries[0].log).read_text(encoding="utf-8").splitlines()
    cause = [line for line in log if line.startswith("[calibrate] ")]
    for sid, line in zip(ARTIFACT_SIDS, cause, strict=True):
        assert line.startswith(f"[calibrate] {run.reference_b(sid)}: missing artifact")
    findings = Path(job.findings_file).read_text(encoding="utf-8").splitlines()
    assert findings[2:] == cause
    for sid, line in zip(ARTIFACT_SIDS, findings[:2], strict=True):
        assert line.startswith(f"[schema] {run.calibration(sid)}: missing artifact")


# -- the console's own credentials ---------------------------------------------------


def test_dispatches_get_the_consoles_credentials_and_none_of_the_shells(
    tmp_path, fake, intake_run, monkeypatch
):
    """Measured: dispatches borrowed the shell's ANTHROPIC_* and failed 401 when the
    console was started outside Claude Code. They must get exactly the console's."""
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "shell-token-should-not-leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "shell-key-should-not-leak")
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "x-shell: leak")
    console = _console(tmp_path, intake_run.root.parent, fake)
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    calls = _calls(fake)
    assert calls
    for call in calls:
        assert call["token"] == "console-token-1234"
        assert call["api_key"] is None
        assert call["base_url"] == "https://gateway.example/anthropic"
        assert call["headers"] == "x-gateway-token: hdr-5678"


def test_without_credentials_no_prompt_step_runs(tmp_path, fake, intake_run):
    empty = credentials.Store(tmp_path / "none.json")
    console = _console(tmp_path, intake_run.root.parent, fake, credentials=empty)
    with pytest.raises(ConsoleError, match="Settings"):
        console.run_step(intake_run.root.name, "extract", OPTS)
    assert _calls(fake) == []


def test_a_credentials_file_load_refuses_is_named_rather_than_sent_to_set_up(
    tmp_path, fake, intake_run
):
    # Settings shows a secret for this file, so "set up model access" would be
    # the wrong advice: the step says which file and header are the problem.
    store = credentials.Store(tmp_path / "bad" / "console-credentials.json")
    store.path.parent.mkdir(parents=True)
    store.path.write_text(
        json.dumps({"secret": "console-token-1234", "headers": {"X-A": "v\nX-B: evil"}}),
        encoding="utf-8",
    )
    console = _console(tmp_path, intake_run.root.parent, fake, credentials=store)
    reason = console.prompt_unavailable_reason()
    assert "Set up model access" not in reason
    assert "credentials file" in reason and str(store.path) in reason and "X-A" in reason
    assert "evil" not in reason and "console-token" not in reason
    with pytest.raises(ConsoleError) as err:
        console.run_step(intake_run.root.name, "extract", OPTS)
    assert str(err.value) == reason
    assert _calls(fake) == []


def test_a_fan_out_whose_first_dispatches_cannot_reach_the_model_stops_early(
    tmp_path, fake, intake_run, monkeypatch
):
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    monkeypatch.setenv("FAKE_FAIL", " ".join(f"extract:{a}" for a in inputs))
    monkeypatch.setattr("rubrica_console.jobs._FAIL_FAST_AFTER", 1)
    console = _console(tmp_path, intake_run.root.parent, fake, max_parallel=1)
    job = console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=60)
    assert job.status == HALTED
    assert "Failed to authenticate" in job.message
    # One wave, not the whole fan-out.
    assert len(_calls(fake)) < len(inputs)
    member = next(m for m in job.members.values() if m.status == HALTED)
    assert "401" in member.error


def test_inside_run_to_gate_a_fan_out_that_cannot_reach_the_model_still_stops_early(
    tmp_path, fake, intake_run, monkeypatch
):
    """Measured: a chain is one job, so extract's successes kept a later fan-out from
    stopping early -- every member dispatched, and the message lost the 401."""
    reference = build_toy_run(tmp_path / "ref")
    subjects = sorted(p.stem for p in (reference.root / "01-contradictions").glob("*.json"))
    assert len(subjects) > 1
    monkeypatch.setenv("FAKE_FAIL", " ".join(f"reconcile-contradict:{s}" for s in subjects))
    monkeypatch.setattr("rubrica_console.jobs._FAIL_FAST_AFTER", 1)
    console = _console(tmp_path, intake_run.root.parent, fake, max_parallel=1)
    job = console.wait(console.run_to_gate(intake_run.root.name, OPTS).id, timeout=180)
    calls = _calls(fake)
    # The earlier steps did succeed inside this same job.
    assert any(c["stage"] == "extract" for c in calls)
    assert any(c["stage"] == "reconcile-subjects" for c in calls)
    assert job.status == HALTED, job.message
    assert "Failed to authenticate" in job.message
    contradict = [c for c in calls if c["stage"] == "reconcile-contradict"]
    assert 0 < len(contradict) < len(subjects)


def test_a_dispatch_that_spent_money_and_failed_does_not_stop_the_fan_out(
    tmp_path, fake, intake_run, monkeypatch
):
    """A failure after reaching the model is that member's problem, not everyone's."""
    inputs = [i["artifact_id"] for i in json.loads(intake_run.manifest.read_text())["inputs"]]
    monkeypatch.setattr("rubrica_console.jobs._FAIL_FAST_AFTER", 1)
    monkeypatch.setenv("FAKE_EXIT1_AFTER_SPEND", f"extract:{inputs[0]}")
    console = _console(tmp_path, intake_run.root.parent, fake, max_parallel=1)
    console.wait(console.run_step(intake_run.root.name, "extract", OPTS).id, timeout=60)
    assert len(_calls(fake)) == len(inputs)


# -- keeping a run's inputs for a re-run ----------------------------------------------


def test_a_console_made_run_keeps_its_selection(tmp_path, fake):
    toy = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "toy"
    console = _console(tmp_path, tmp_path / "runs", fake)
    selection = {
        "include": [str(toy)],
        "exclude": [str(toy / "trace.json")],
        "dirs": {str(toy): True},
    }
    name, _, _ = console.create_run(
        {
            "mode": "survey",
            "target_name": "toy",
            "target_interface": "http",
            "corpus": [str(toy)],
            "exclude": ["trace.json"],
            "selection": selection,
            "extra_exclude": [],
            "max_rounds": 3,
        }
    )
    spec = console.run_spec(name)
    assert spec["source"] == "console"
    assert spec["selection"] == selection
    assert spec["max_rounds"] == 3


def test_a_run_made_elsewhere_has_its_inputs_read_back(tmp_path, fake):
    run = build_toy_run(tmp_path / "runs", upto="intake")
    spec = _console(tmp_path, run.root.parent, fake).run_spec(run.root.name)
    assert spec["source"] == "derived" and spec["mode"] == "intake"
    sources = [i["source_path"] for i in json.loads(run.manifest.read_text())["inputs"]]
    assert spec["inputs"] == sources
    survey_run = build_toy_run(tmp_path / "s", upto="triage-seal")
    spec = _console(tmp_path, survey_run.root.parent, fake).run_spec(survey_run.root.name)
    assert spec["mode"] == "survey" and spec["corpus"]


@pytest.mark.parametrize("failure", ["unserialisable", "replace"])
def test_a_failed_spec_save_leaves_the_old_spec_and_no_temp_file(
    tmp_path, fake, monkeypatch, failure
):
    # spec.json was once a plain write_text: a crash mid-write left it cut short, and
    # run_spec then quietly fell back to the derived spec. It now goes through
    # write_json, so a failed save keeps the previous file whole and leaves no temp.
    toy = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "toy"
    console = _console(tmp_path, tmp_path / "runs", fake)
    spec = {
        "mode": "survey",
        "target_name": "toy",
        "target_interface": "http",
        "corpus": [str(toy)],
        "selection": {"include": [str(toy)], "exclude": [], "dirs": {str(toy): True}},
    }
    name, _, _ = console.create_run(spec)
    home = console._state(name).home
    before = (home / "spec.json").read_bytes()
    assert json.loads(before)["selection"] == spec["selection"]

    # A second create_run that "mints" the same run, so its save lands on the old file.
    done = types.SimpleNamespace(returncode=0, stdout=f"{console.runs_dir / name}\n", stderr="")
    monkeypatch.setattr(jobs_mod.subprocess, "run", lambda *a, **k: done)
    if failure == "unserialisable":
        # Every saved value is checked first, so no request can make one that will
        # not serialise; the serialiser is made to fail instead.
        def unserialisable(_payload):
            raise TypeError("not serialisable")

        monkeypatch.setattr("rubrica.artifacts.canonical_bytes", unserialisable)
        again, expected = spec, TypeError
    else:

        def refuse(*_a, **_k):
            raise OSError("disk full")

        monkeypatch.setattr("rubrica.artifacts.os.replace", refuse)
        selection = {"include": ["other"], "exclude": [], "dirs": {}}
        again, expected = {**spec, "selection": selection}, OSError
    with pytest.raises(expected):
        console.create_run(again)
    assert (home / "spec.json").read_bytes() == before
    assert [p.name for p in home.iterdir() if p.name.endswith(".tmp")] == []
    assert console.run_spec(name)["source"] == "console"


def test_the_credentials_file_is_never_a_run_input(tmp_path, fake):
    console = _console(tmp_path, tmp_path / "runs", fake)
    with pytest.raises(ConsoleError, match="credentials"):
        console.create_run(
            {
                "mode": "survey",
                "target_name": "t",
                "target_interface": "x",
                "corpus": [str(console.credentials.path)],
            }
        )


def _seed(console, *corpus):
    return console.create_run(
        {"mode": "survey", "target_name": "t", "target_interface": "x", "corpus": list(corpus)}
    )


def test_a_folder_holding_the_credentials_file_is_never_a_run_input(tmp_path, fake):
    """A folder seed is walked whole, so one that holds the file -- its own folder, or
    any folder above it -- would hand it to survey as a candidate."""
    console = _console(tmp_path, tmp_path / "runs", fake)
    secret = console.credentials.path
    links = tmp_path / "links"
    links.mkdir()
    (links / "file").symlink_to(secret)
    (links / "folder").symlink_to(secret.parent)
    seeds = [secret.parent, tmp_path, links / "file", links / "folder"]
    for seed in seeds:
        with pytest.raises(ConsoleError, match="credentials"):
            _seed(console, str(seed))
    # Hidden among harmless seeds, it is still refused, and nothing was minted.
    with pytest.raises(ConsoleError, match="credentials"):
        _seed(console, str(Path(__file__)), str(secret.parent))
    assert console.list_runs() == []


def test_a_sibling_folder_without_the_credentials_file_is_still_a_run_input(tmp_path, fake):
    toy = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "toy"
    console = _console(tmp_path, tmp_path / "runs", fake)
    # Shares a name prefix with the credentials folder, so a string-prefix check
    # (rather than a path-ancestry one) would wrongly refuse it.
    sibling = tmp_path / "creds-other"
    sibling.mkdir()
    (sibling / "notes.md").write_bytes((toy / "notes.md").read_bytes())
    name, _, _ = _seed(console, str(sibling))
    assert name in console.list_runs()


def test_each_dispatch_in_a_job_keeps_its_own_member_and_log(tmp_path, fake, intake_run):
    # A chain crossing rounds dispatches `score` (no member id) once a round. Keyed
    # on the stage alone, round 2 replaced round 1's record and overwrote its log:
    # measured, two $0.25 dispatches left one member and $0.25.
    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    job = Job(id="j-score", run=name, step="score", title="score twice", kind="chain")
    console._dispatch_members(job, intake_run, "score", [None], OPTS)
    console._dispatch_members(job, intake_run, "score", [None], OPTS)
    assert [c["stage"] for c in _calls(fake)] == ["score", "score"]
    assert list(job.members) == ["score", "score#2"]
    logs = [Path(m.log) for m in job.members.values()]
    assert len(set(logs)) == 2
    assert all("cost        $0.25" in p.read_text() for p in logs)
    assert job.cost == pytest.approx(0.5)
    # A fan-out member's first dispatch keeps its plain key; a repeat keeps the
    # slice id after the colon, which the page matches fan-out squares on.
    console._dispatch_members(job, intake_run, "propose", ["r1-b01"], OPTS)
    console._dispatch_members(job, intake_run, "propose", ["r1-b01"], OPTS)
    assert "propose:r1-b01" in job.members
    assert "propose#2:r1-b01" in job.members
    assert job.members["propose#2:r1-b01"].id.split(":").pop() == "r1-b01"


# -- limits: only a whole positive number reaches `rubrica` ---------------------

# Each of these once escaped `str(int(value))` as a 500, or (2.9, True) passed
# silently as a number nobody typed, which decisions.md then recorded.
_BAD_LIMITS = [
    "abc",
    "3.5",
    "",
    " ",
    "-2",
    "0",
    "²",  # str.isdigit() is true for it; int() is not
    2.9,
    float("nan"),
    float("inf"),
    True,
    False,
    0,
    -1,
    [4],
    {"n": 4},
]


def _capture_human(console, monkeypatch) -> list[list[str]]:
    seen: list[list[str]] = []
    monkeypatch.setattr(console, "_human", lambda name, title, commands: seen.extend(commands))
    return seen


@pytest.mark.parametrize("value", _BAD_LIMITS, ids=repr)
def test_set_limit_refuses_anything_but_a_whole_positive_number(
    tmp_path, fake, intake_run, monkeypatch, value
):
    console = _console(tmp_path, intake_run.root.parent, fake)
    seen = _capture_human(console, monkeypatch)
    with pytest.raises(ConsoleError, match="max_scenarios must be a whole number"):
        console.set_limit(intake_run.root.name, {"max_scenarios": value}, "raise it")
    assert seen == []


@pytest.mark.parametrize("value", [4, "4", " 4 "], ids=repr)
def test_set_limit_passes_a_whole_number_to_rubrica_as_digits(
    tmp_path, fake, intake_run, monkeypatch, value
):
    console = _console(tmp_path, intake_run.root.parent, fake)
    seen = _capture_human(console, monkeypatch)
    console.set_limit(intake_run.root.name, {"max_scenarios": value}, "raise it")
    [args] = seen
    assert args[args.index("--max-scenarios") + 1] == "4"


def test_set_limit_with_no_limit_is_refused_before_any_command(
    tmp_path, fake, intake_run, monkeypatch
):
    # The real `_human` stays in place, so a job it made would be on record; only
    # the command runner is watched. The old `len(args) == 6` check never fired, and
    # this call made a halted "Change a limit" job from `set-limit` exiting 2.
    console = _console(tmp_path, intake_run.root.parent, fake)
    ran: list[list[str]] = []
    monkeypatch.setattr(console, "_gate", lambda job, args, *a, **kw: ran.append(args))
    before = intake_run.manifest.read_bytes()
    name = intake_run.root.name
    with pytest.raises(ConsoleError, match="no limit given"):
        console.set_limit(name, {}, "r")
    assert ran == []
    assert console.jobs(name) == []
    assert intake_run.manifest.read_bytes() == before


def test_set_limit_with_no_limit_and_no_reason_is_refused_for_the_reason(
    tmp_path, fake, intake_run
):
    console = _console(tmp_path, intake_run.root.parent, fake)
    with pytest.raises(ConsoleError, match="a note is required"):
        console.set_limit(intake_run.root.name, {}, "  ")


def test_set_limit_with_a_string_number_changes_the_manifest(tmp_path, fake, intake_run):
    console = _console(tmp_path, intake_run.root.parent, fake)
    job = console.set_limit(intake_run.root.name, {"max_rounds": "4"}, "one more round")
    assert job.status == SUCCEEDED, job.message
    manifest = json.loads(intake_run.manifest.read_text())
    assert manifest["limits"]["max_rounds"] == 4


@pytest.mark.parametrize("key", ["max_rounds", "max_scenarios"])
@pytest.mark.parametrize("value", ["abc", 2.9, True, 0, float("nan"), [3]], ids=repr)
def test_create_run_refuses_a_limit_that_is_not_a_whole_positive_number(
    tmp_path, fake, monkeypatch, key, value
):
    toy = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "toy"
    console = _console(tmp_path, tmp_path / "runs", fake)
    with pytest.raises(ConsoleError, match=f"{key} must be a whole number"):
        console.create_run(
            {
                "mode": "survey",
                "target_name": "toy",
                "target_interface": "http",
                "corpus": [str(toy)],
                key: value,
            }
        )
    assert console.list_runs() == []


def test_create_run_passes_a_string_limit_to_survey_as_a_number(tmp_path, fake):
    toy = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "toy"
    console = _console(tmp_path, tmp_path / "runs", fake)
    name, _, _ = console.create_run(
        {
            "mode": "survey",
            "target_name": "toy",
            "target_interface": "http",
            "corpus": [str(toy)],
            "max_rounds": "4",
            "max_scenarios": 7,
        }
    )
    catalogue = json.loads(console.run_paths(name).catalogue.read_text())
    assert catalogue["request"]["limits"] == {"max_rounds": 4, "max_scenarios": 7}


# -- routing a fan-out repair ---------------------------------------------------


def _split(tmp_path, root: str, members: list[str], lines: list[str]) -> dict[str, list[str]]:
    """Console._split_findings on a findings file, with only the state it touches stubbed."""
    findings = tmp_path / "findings.txt"
    findings.write_text("\n".join(lines) + "\n", encoding="utf-8")
    home = tmp_path / "home"
    stub = types.SimpleNamespace(_state=lambda run: types.SimpleNamespace(home=home))
    job = types.SimpleNamespace(run="r1", id="j1")
    step = types.SimpleNamespace(members_done=members, members_todo=[])
    ids, per = Console._split_findings(stub, job, findings, step, Path(root))
    return {m: per[m].read_text(encoding="utf-8").splitlines() for m in ids}


def test_split_findings_requires_the_run_root():
    """`root` has no default: a fallback that re-derived it from the job never ran,
    since the only caller already holds the run's root."""
    import inspect

    param = inspect.signature(Console._split_findings).parameters["root"]
    assert param.default is inspect.Parameter.empty


def test_a_run_folder_naming_a_member_does_not_steal_its_siblings_findings(tmp_path):
    """The lab folder `notes-app` once sent trace's findings to notes."""
    root = "/Users/me/notes-app/runs/r1"
    notes = f"[schema] {root}/01-claims/notes.json#/claims/0: 'kind' is a required property"
    trace = f"[refs] {root}/01-claims/trace.json#/claims/2: no such claim"
    routed = _split(tmp_path, root, ["api", "notes", "trace"], [notes, trace])
    assert routed == {"notes": [notes], "trace": [trace]}


def test_equal_length_and_prefix_ids_route_by_their_own_path(tmp_path):
    # The run folder names the longest id, which longest-first substring matching
    # would hand every line to.
    root = "/labs/orphan2/runs/r1"
    lines = {
        "orphan": f"[refs] {root}/04-instances/orphan/seed.json#/x: bad seed",
        "orphan2": f"[refs] {root}/04-instances/orphan2/seed.json#/x: bad seed",
        "s1": f"[refs] {root}/05-verdicts/s1.json: verdict for s1, which has no instance",
        "s2": f"[schema] {root}/05-verdicts/s2.json#/v: not valid",
    }
    routed = _split(tmp_path, root, list(lines), list(lines.values()))
    assert routed == {m: [ln] for m, ln in lines.items()}


def test_a_message_naming_a_sibling_goes_to_the_paths_member_only(tmp_path):
    root = "/runs/r1"
    line = (
        f"[refs] {root}/02-scenarios/round-1/b1.json#/scenarios/0: "
        "duplicates a scenario in b2 and cites b2.json"
    )
    # b2 listed first: a first-match on the whole line would hand b1's finding to it.
    assert _split(tmp_path, root, ["b2", "b1"], [line]) == {"b1": [line]}


def test_a_missing_slice_reported_on_the_directory_still_reaches_its_member(tmp_path):
    """refs reports a missing slice against the directory, with the id in the message."""
    root = "/Users/me/notes-app/runs/r1"
    line = (
        f"[refs] {root}/01-claims: input trace has no claims file on disk; every "
        "registered input needs one"
    )
    assert _split(tmp_path, root, ["api", "notes", "trace"], [line]) == {"trace": [line]}


def test_a_finding_on_a_calibration_verdict_names_no_member():
    """05-calibration/ is the calibrate code stage's: running calibrate again fixes an
    active instance's verdict there, and an instantiate repair cannot. A failing
    verdict's own finding names the instance file under 04-instances/, so it still
    reaches its member."""
    root = "/runs/r1"
    stale = (
        f"[refs] {root}/05-calibration/scn-plan.json: the calibration verdict is out of "
        "date: task.json changed; re-run `rubrica calibrate --run`, which writes the verdict "
        "again"
    )
    failing = (
        f"[refs] {root}/04-instances/scn-plan/reference_b.json: calibration failed on this "
        "file (05-calibration/scn-plan.json): reference_b scores 0.667, below 1.0"
    )
    assert jobs_mod._finding_owners(stale, Path(root), ["scn-plan"]) == []
    assert jobs_mod._finding_owners(failing, Path(root), ["scn-plan"]) == ["scn-plan"]


def test_each_check_refs_line_of_a_message_over_two_lines_reaches_its_member(tmp_path, capsys):
    """A pack's exception text can hold a newline, and the verdict keeps it. Each
    line check-refs prints for it still names the instance file, so a repair
    routes every line to its member, and the follow-up's lines are check-refs'
    lines. Measured before: the second half of each message was a line of its
    own, which named no member and stopped the repair."""
    from rubrica.cli import main

    run = build_toy_artifact_run(tmp_path / "runs", upto="challenge")
    render_raises_over_two_lines(run)
    calibrate_run(run)
    assert main(["check-refs", "--run", str(run.root)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines, "fixture-cannot-reach: check-refs printed nothing"
    split = _split(tmp_path, str(run.root), list(ARTIFACT_SIDS), lines)
    assert sorted(line for routed in split.values() for line in routed) == sorted(lines)
    assert pipeline.failing_calibration_lines(run, accepted=True) == frozenset(lines)


def test_findings_naming_no_member_still_stop_the_repair(tmp_path):
    root = "/Users/me/notes-app/runs/r1"
    lines = [
        f"[schema] {root}: stage 'extract' produced no claims artifact",
        f"[refs] {root}/01-world-model.json#/capabilities/0: cites notes-c1, no such claim",
    ]
    with pytest.raises(_Stop) as stop:
        _split(tmp_path, root, ["api", "notes", "trace"], lines)
    assert stop.value.status == FAILED
    assert "name no member" in stop.value.message


def test_job_views_and_run_cost_survive_members_added_mid_poll(tmp_path, fake, intake_run):
    # A run-page poll during a fan-out walked job.members while the job thread
    # added to it, and raised "dictionary changed size during iteration" (the page
    # then froze on the error). The writer adds members under the console's lock,
    # as the fan-out does; the reader takes every view the server serves.
    import sys

    console = _console(tmp_path, intake_run.root.parent, fake)
    name = intake_run.root.name
    findings = tmp_path / "findings.txt"
    findings.write_text("one\ntwo\n", encoding="utf-8")
    job = Job(id="j-race", run=name, step="extract", title="Extract", kind="prompt")
    job.findings_file = str(findings)
    with console._lock:
        console._jobs[job.id] = job
    errors: list[BaseException] = []
    done = threading.Event()

    def writer():
        for i in range(20000):
            with console._lock:
                job.members[f"extract:m{i}"] = jobs_mod.Member(id=f"extract:m{i}", cost=0.01)
        done.set()

    def reader():
        try:
            for _ in range(300):
                console.job_view(job.id)
                console.job_views(name, 40)
                console.view(job)
                console.run_cost(name)
        except Exception as exc:  # the assertion reads it
            errors.append(exc)

    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # switch threads often, so a race shows if there is one
    try:
        threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
    finally:
        sys.setswitchinterval(old)
    assert done.is_set()
    assert errors == []
    view = console.job_view(job.id)
    assert len(view["members"]) == 20000
    # The findings file is still read, after the lock is let go.
    assert view["findings"] == ["one", "two"] and view["findings_total"] == 2
    assert console.run_cost(name) == round(20000 * 0.01, 4)


# -- smoke on a run whose only output is the dataset -----------------------------------


def _emitted_artifact_console(tmp_path, fake, monkeypatch, ref: Path):
    """The toy artifact run, calibrated and emitted with --format aeh: 06-dataset/
    holds both cases and 06-suite/ holds nothing."""
    from rubrica.emit_aeh import emit_dataset

    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, ref, fail=False)
    assert emit_dataset(run) == (list(ARTIFACT_SIDS), [])
    assert pipeline.find(console.steps(name), "smoke").status == pipeline.READY
    return run, console, name


def _record_commands(console, monkeypatch) -> list[list[str]]:
    """The argv of each `rubrica` command a job runs, in the order they start."""
    commands: list[list[str]] = []
    cli = console._cli

    def record(job, args, label):
        commands.append(list(args))
        return cli(job, args, label)

    monkeypatch.setattr(console, "_cli", record)
    return commands


def test_smoke_on_a_dataset_only_run_runs_with_no_roster(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """smoke replays the dataset, which needs no agents, so the console does not
    refuse the step and its command has no --agents. The replay's report alone
    does not make the step done: 07-trials.json is due too, so the step asks for
    harness runs, and it is not failed."""
    run, console, name = _emitted_artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    commands = _record_commands(console, monkeypatch)
    job = console.wait(console.run_step(name, "smoke", OPTS).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert commands == [["smoke", "--run", str(run.root)]]
    assert run.replay_report.is_file() and not run.report.exists()
    smoke = pipeline.find(console.steps(name), "smoke")
    assert (smoke.status, smoke.reason) == (pipeline.READY, pipeline.RUNS_DUE)


def test_smoke_op_passes_each_runs_folder(tmp_path, fake, monkeypatch, artifact_reference):
    """One --runs for each harness run folder given, in order; the trials they hold
    are scored into 07-trials.json, and the step is done."""
    run, console, name = _emitted_artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    folders = [str(write_reference_harness_run(run, tmp_path / "h", tid)) for tid in ("t1", "t2")]
    commands = _record_commands(console, monkeypatch)
    opts = replace(OPTS, runs=tuple(folders))
    job = console.wait(console.run_step(name, "smoke", opts).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    runs = ["--runs", folders[0], "--runs", folders[1]]
    assert commands == [["smoke", "--run", str(run.root), *runs]]
    assert run.trials_report.is_file()
    assert run.stored_trials() == [(tid, sid) for tid in ("t1", "t2") for sid in ARTIFACT_SIDS]
    smoke = pipeline.find(console.steps(name), "smoke")
    assert (smoke.status, smoke.reason) == (pipeline.DONE, "")


def test_smoke_op_passes_agents_only_when_a_roster_is_due(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """A roster given on a run whose only output is 06-dataset/ is not passed: it
    has no package to run. With a package in 06-suite/ it is, and smoke reads it:
    this roster does not exist, so that smoke exits 2."""
    run, console, name = _emitted_artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    commands = _record_commands(console, monkeypatch)
    opts = replace(OPTS, agents=str(tmp_path / "missing-roster.json"))
    job = console.wait(console.run_step(name, "smoke", opts).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    (run.suite_dir / "scn-tool").mkdir(parents=True)
    job = console.wait(console.run_step(name, "smoke", opts).id, timeout=120)
    assert job.status == HALTED and "smoke exited 2" in job.message
    assert commands == [
        ["smoke", "--run", str(run.root)],
        ["smoke", "--run", str(run.root), "--agents", opts.agents],
    ]


@pytest.fixture(scope="module")
def emitted_reference(tmp_path_factory) -> Path:
    """The toy artifact run, emitted with --format aeh: what the fake copies for emit."""
    from rubrica.emit_aeh import emit_dataset

    run = build_toy_artifact_run(tmp_path_factory.mktemp("emitted-ref"))
    assert emit_dataset(run) == (list(ARTIFACT_SIDS), [])
    return run.root


def test_run_to_gate_on_a_dataset_only_run_runs_the_replay_and_stops_for_runs(
    tmp_path, fake, monkeypatch, emitted_reference
):
    """A chain reaches smoke from emit. It needs no roster, so it runs smoke once,
    with no --runs, and the replay is written. smoke is then still not done, for
    07-trials.json alone, so the chain stops with the step's reason instead of
    running it again, and the step is not failed."""
    run, console, name = _artifact_console(
        tmp_path, fake, monkeypatch, emitted_reference, fail=False
    )
    assert console.approve_gate(name, 3, "the instances read right").status == SUCCEEDED
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_to_gate(name, OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert job.message == f"ran 2 step(s); smoke {pipeline.RUNS_DUE}"
    assert order == [
        "check-skills",
        "dispatch emit",
        "validate emit",
        "check-refs",
        "record-stage emit",
        "smoke",
    ]
    assert run.replay_report.is_file() and not run.trials_report.exists()
    smoke = pipeline.find(console.steps(name), "smoke")
    assert (smoke.status, smoke.reason) == (pipeline.READY, pipeline.RUNS_DUE)
    assert "smoke" not in console._state(name).data["failed"]


def test_a_chain_runs_smoke_once_when_it_exits_clean_and_writes_nothing(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """A smoke that exits 0 but leaves the outputs it owes unwritten stops the
    chain, which names them, instead of being run again and again."""
    from rubrica_console.jobs import Entry

    run, console, name = _emitted_artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    labels: list[str] = []
    cli = console._cli

    def clean_smoke(job, args, label):
        labels.append(label)
        if label != "smoke":
            return cli(job, args, label)
        job.entries.append(Entry(label, log=str(tmp_path / "smoke.log")))
        return 0, ""

    monkeypatch.setattr(console, "_cli", clean_smoke)
    job = console.wait(console.run_to_gate(name, OPTS).id, timeout=120)
    assert job.status == SUCCEEDED, job.message
    assert job.message == "ran 1 step(s); smoke did not write 07-replay.json, 07-trials.json"
    assert labels.count("smoke") == 1


def test_smoke_still_needs_a_roster_when_the_suite_has_packages(
    tmp_path, fake, monkeypatch, artifact_reference
):
    run, console, name = _emitted_artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    (run.suite_dir / "scn-tool").mkdir(parents=True)
    for start in (console.run_step, console.run_to_gate):
        args = (name, "smoke", OPTS) if start == console.run_step else (name, OPTS)
        with pytest.raises(ConsoleError, match="smoke needs an agents roster file"):
            start(*args)
    assert not run.replay_report.exists()


# -- gate 4: its lines, its rulings, and the removal of the tasks ruled task defects --

_PLAN, _QUIET = ARTIFACT_SIDS
_SOUTH = "assertion:r-south"
# The two rows that scn-plan covers and no other scenario does: its cell, and the
# goal, whose row needs a scenario of hop depth 2.
_PLAN_ROWS = ("cell:cap-plan/oc-plan-ok", "goal:goal-plan")
# The rows score-seal finds uncovered once scn-quiet is rejected: its cell, and the goal
# too (measured).
_QUIET_ROWS = ("cell:cap-plan/oc-plan-quiet", "goal:goal-plan")
_CRASHED = "the harness recorded an error for this case: the agent crashed"


def _rubrica(*argv: object) -> int:
    return rubrica_cli.main([str(arg) for arg in argv])


def _trials_console(tmp_path, fake, *, three: bool = True, quiet_note: bool = False):
    """The toy trials run (tests/harness_run.py), and a console over it.

    With `three`, test_trials' three trials are imported and scored: scn-plan's two
    causes, `incomplete` and `assertion:r-south`, have no ruling yet, and
    scn-quiet's one trial scores 1.0. With `quiet_note` too, a fourth trial of
    scn-quiet writes no note, so scn-quiet has the cause `assertion:q-note`.
    Without `three`, only the replay has run, and smoke asks for harness runs.
    instantiate, challenge and score are saved as dispatched with OPTS.
    """
    run = build_toy_trials_run(tmp_path / "runs")
    if three:
        harness = tmp_path / "harness"
        harness.mkdir()
        _three_trials(run, harness)
        if quiet_note:
            quiet = {**_reference_a(run, _QUIET), "out/summary.txt": "count: 1\n"}
            _write(run, harness, "t4", {_QUIET: quiet})
        assert _rubrica("smoke", "--run", run.root, "--runs", harness) == 0
    console = _console(tmp_path, run.root.parent, fake)
    name = run.root.name
    state = console._state(name)
    with console._lock:
        state.data["accepted"] = list(_ARTIFACT_RUN_SKIPS)
        state.save()
    for stage in _THREE:
        _record_as(console, run, name, stage, OPTS)
    return run, console, name


def _crashed_trial(run, parent: Path) -> Path:
    """A harness run folder whose scn-plan case recorded a harness error, so smoke gives
    its trial no score, and whose scn-quiet case wrote reference_a, scoring 1.0."""
    cases = {
        sid: render_toy_files(run, sid, read_json(run.reference_a(sid))) for sid in ARTIFACT_SIDS
    }
    extra = {_PLAN: {"exit_code": 1, "error": "the agent crashed"}}
    return write_harness_run(parent, "t1", run.dataset_cases_dir, cases, per_case_extra=extra)


_GATE_4_OPEN = "gate 4 has open findings: run rubrica check-refs to list them"


def test_approve_gate_4_refuses_with_open_findings(tmp_path, fake):
    """C14: while gate 4 is held to a finding, Approve refuses and writes nothing. A run
    with no artifact scenario has no gate 4."""
    run, console, name = _trials_console(tmp_path, fake)
    assert pipeline.find(console.steps(name), "gate-4").status == pipeline.READY
    assert len(refs.gate_4_findings(run)) == 2
    with pytest.raises(ConsoleError) as refused:
        console.approve_gate(name, 4, "the rulings can wait")
    assert str(refused.value) == _GATE_4_OPEN
    assert 4 not in pipeline.approved_gates(run)
    tool = build_toy_run(tmp_path / "tool" / "runs")
    other = _console(tmp_path / "tool", tool.root.parent, fake)
    with pytest.raises(ConsoleError, match=r"^this run has no gate 4$"):
        other.approve_gate(tool.root.name, 4, "no such gate")


def test_approve_gate_4_writes_the_decision_line(tmp_path, fake):
    """Every cause ruled agent_error: gate 4 has no finding, and Approve records it."""
    run, console, name = _trials_console(tmp_path, fake)
    for cause in ("incomplete", _SOUTH):
        job = console.rule(name, _PLAN, cause, "agent_error", "the agent got it wrong")
        assert job.status == SUCCEEDED, job.message
    assert refs.gate_4_findings(run) == []
    job = console.approve_gate(name, 4, "both causes are the agent's")
    assert (job.status, job.title) == (SUCCEEDED, "Approve gate 4"), job.message
    assert pipeline.decision_lines(run)[-1].endswith(
        " human gate 4 (console): both causes are the agent's"
    )
    assert pipeline.find(console.steps(name), "gate-4").status == pipeline.DONE


def test_rule_records_through_the_cli(tmp_path, fake, monkeypatch):
    """`Console.rule` runs `rubrica rule`, with the reason on one line. A ruling rule
    refuses (a task_defect on a cause that is not an assertion cause) is a halt,
    and nothing is added."""
    run, console, name = _trials_console(tmp_path, fake)
    commands = _record_commands(console, monkeypatch)
    job = console.rule(name, _PLAN, _SOUTH, "task_defect", " the brief never\n names south ")
    assert (job.status, job.title, job.message) == (
        SUCCEEDED,
        f"Rule {_PLAN} {_SOUTH}",
        f"Rule {_PLAN} {_SOUTH}",
    )
    rid = ["--run", str(run.root), "--scenario", _PLAN, "--cause", _SOUTH]
    assert commands == [
        ["rule", *rid, "--ruling", "task_defect", "--reason", "the brief never names south"]
    ]
    [entry] = rulings.load(run)
    assert (entry["scenario_id"], entry["cause_id"], entry["ruling"], entry["reason"]) == (
        _PLAN,
        _SOUTH,
        "task_defect",
        "the brief never names south",
    )
    job = console.rule(name, _PLAN, "incomplete", "task_defect", "it is the task")
    assert job.status == HALTED and job.message.startswith("rule exited 2"), job.message
    assert len(rulings.load(run)) == 1
    with pytest.raises(ConsoleError, match="a note is required"):
        console.rule(name, _PLAN, "incomplete", "agent_error", "  ")


def _rule_south_to_remove(console, name: str) -> None:
    """Rule scn-plan's `assertion:r-south` a task defect to remove without a fix, through
    Console.rule with `remove`, which passes `rubrica rule --remove`."""
    job = console.rule(name, _PLAN, _SOUTH, "task_defect", "ruled task_defect", remove=True)
    assert job.status == SUCCEEDED, job.message


def _task_defect_ref(tmp_path) -> Path:
    """What the fake copies for score: the part a dispatch with the task_defect notice
    writes, scn-plan rejected as `task_defect` and a hole for each row only it covered."""
    ref = tmp_path / "score-ref"
    why = f"{_PLAN}, the row's only task, was ruled a task defect at gate 4"
    _rejection_part(ref, {_PLAN: "task_defect"}, hole="task_defect", why=why)
    return ref


def test_remove_task_defects_runs_score_seals_emit_and_smoke(tmp_path, fake, monkeypatch):
    """P27: score rules each active task ruled a task defect rejected, from
    RUBRICA_REJECT's notice, and both seals publish it. Then emit --format aeh writes
    the dataset without its case, validate --stage emit, smoke scores the stored
    trials again (no --runs, no --agents), and check-refs runs last."""
    run, console, name = _trials_console(tmp_path, fake)
    job = console.rule(name, _PLAN, "incomplete", "agent_error", "ruled agent_error")
    assert job.status == SUCCEEDED
    _rule_south_to_remove(console, name)
    monkeypatch.setenv("FAKE_REF", str(_task_defect_ref(tmp_path)))
    defects = pipeline.find(console.steps(name), "task-defects")
    assert (defects.status, defects.members_todo) == (pipeline.READY, [_PLAN])
    commands = _record_commands(console, monkeypatch)
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert order == ["check-skills", *_REJECTION, "emit", "validate emit", "smoke", "check-refs"]
    rid = ["--run", str(run.root)]
    assert commands[1:] == [
        ["validate", "--stage", "score", *rid, "--rejected", _PLAN],
        ["propose-seal", *rid],
        ["validate", "--stage", "propose-seal", *rid],
        ["score-seal", *rid, "--round", "1"],
        ["validate", "--stage", "score-seal", *rid],
        ["emit", *rid, "--format", "aeh"],
        ["validate", "--stage", "emit", *rid],
        ["smoke", *rid],
        ["check-refs", *rid],
    ]
    [score] = [c for c in _calls(fake) if c["stage"] == "score"]
    assert (score["reject"], score["model"]) == (_PLAN, "test-model")
    assert run.scenario_ids_with_cases() == [_QUIET]
    assert [task["scenario_id"] for task in read_json(run.trials_report)["tasks"]] == [_QUIET]
    steps = console.steps(name)
    assert pipeline.find(steps, "task-defects").status == pipeline.DONE
    assert pipeline.find(steps, "gate-4").status == pipeline.READY


def _halt_once_at(console, monkeypatch, label: str) -> None:
    """The first command labelled `label` halts before it runs, as an exit 2, a cancel
    or an interrupt there would leave the run; every later command runs."""
    cli = console._cli
    left = [label]

    def halt(job, args, at):
        if at in left:
            left.remove(at)
            raise jobs_mod._Stop(HALTED, f"halted at {at} for the test")
        return cli(job, args, at)

    monkeypatch.setattr(console, "_cli", halt)


@pytest.mark.parametrize(
    ("halt_at", "cases"),
    [("emit", sorted(ARTIFACT_SIDS)), ("smoke", [_QUIET])],
)
def test_a_task_defects_halt_after_the_seals_resumes_at_emit(
    tmp_path, fake, monkeypatch, halt_at, cases
):
    """A halt after both seals leaves the task rejected while 06-dataset/ still has its
    case (a halt before emit) or 07-trials.json still lists its task (before smoke).
    The step stays ready and gate 4 waits. Run again, it dispatches no second score,
    since no ruled task is active, and does not halt for that: it runs emit,
    validate, smoke and check-refs, and is done."""
    run, console, name = _trials_console(tmp_path, fake)
    job = console.rule(name, _PLAN, "incomplete", "agent_error", "ruled agent_error")
    assert job.status == SUCCEEDED
    _rule_south_to_remove(console, name)
    monkeypatch.setenv("FAKE_REF", str(_task_defect_ref(tmp_path)))
    _halt_once_at(console, monkeypatch, halt_at)
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert (job.status, job.message) == (HALTED, f"halted at {halt_at} for the test")
    statuses = {s["id"]: s["status"] for s in read_json(run.scenarios)["scenarios"]}
    assert statuses[_PLAN] == "rejected"
    assert run.scenario_ids_with_cases() == cases
    assert _PLAN in [task["scenario_id"] for task in read_json(run.trials_report)["tasks"]]
    steps = console.steps(name)
    defects = pipeline.find(steps, "task-defects")
    assert (defects.status, defects.members_todo) == (pipeline.READY, [])
    assert pipeline.find(steps, "gate-4").status == pipeline.WAITING
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    # check-skills ran once for this server, before the first job's score.
    assert order == ["emit", "validate emit", "smoke", "check-refs"]
    assert len([c for c in _calls(fake) if c["stage"] == "score"]) == 1
    assert run.scenario_ids_with_cases() == [_QUIET]
    assert [task["scenario_id"] for task in read_json(run.trials_report)["tasks"]] == [_QUIET]
    steps = console.steps(name)
    assert pipeline.find(steps, "task-defects").status == pipeline.DONE
    assert pipeline.find(steps, "gate-4").status == pipeline.READY


_NOT_ACTIVE = (
    f"{_PLAN} is not active in 02-scenarios.json (status rejected); a ruling applies to "
    "an active task only"
)


def test_a_ruling_again_after_a_halt_is_refused_and_the_step_finishes(tmp_path, fake, monkeypatch):
    """After a halt between the seals and emit, the task is rejected and its case is
    still in 06-dataset/: the step stays ready, gate 4 is not ready and Approve
    refuses. The task cannot be kept: rubrica rule refuses a ruling on it, and writes
    nothing. A Run sends nothing to score, runs emit, validate, smoke and check-refs,
    and then the step is done and gate 4 ready."""
    run, console, name = _trials_console(tmp_path, fake)
    job = console.rule(name, _PLAN, "incomplete", "agent_error", "ruled agent_error")
    assert job.status == SUCCEEDED
    _rule_south_to_remove(console, name)
    monkeypatch.setenv("FAKE_REF", str(_task_defect_ref(tmp_path)))
    _halt_once_at(console, monkeypatch, "emit")
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert (job.status, job.message) == (HALTED, "halted at emit for the test")
    before = (run.rulings.read_bytes(), run.decisions.read_bytes())
    job = console.rule(name, _PLAN, _SOUTH, "agent_error", "keep it after all")
    assert job.status == HALTED and job.message.startswith("rule exited 2"), job.message
    assert _NOT_ACTIVE in Path(job.entries[-1].log).read_text(encoding="utf-8")
    assert (run.rulings.read_bytes(), run.decisions.read_bytes()) == before
    assert rulings.task_defect_ids(run) == [_PLAN]
    assert run.scenario_ids_with_cases() == sorted(ARTIFACT_SIDS)
    steps = console.steps(name)
    defects = pipeline.find(steps, "task-defects")
    assert (defects.status, defects.members_todo) == (pipeline.READY, [])
    assert pipeline.find(steps, "gate-4").status == pipeline.WAITING
    with pytest.raises(ConsoleError, match=r"^gate 4 is not the next thing to do in this run$"):
        console.approve_gate(name, 4, "every cause is ruled")
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert order == ["emit", "validate emit", "smoke", "check-refs"]
    assert len([c for c in _calls(fake) if c["stage"] == "score"]) == 1
    assert run.scenario_ids_with_cases() == [_QUIET]
    steps = console.steps(name)
    assert pipeline.find(steps, "task-defects").status == pipeline.DONE
    assert pipeline.find(steps, "gate-4").status == pipeline.READY
    assert 4 not in pipeline.approved_gates(run)


def test_a_scenario_rejected_for_another_reason_holds_the_step(tmp_path, fake):
    """A scenario score rejected for a reason other than task_defect, with its case
    still in 06-dataset/ and its task in 07-trials.json, holds the step too, with no
    ruling at all: the dataset is out of date. A Run sends nothing to score, emits and
    smokes again, and clears it."""
    run, console, name = _trials_console(tmp_path, fake)
    part = read_json(_task_defect_ref(tmp_path) / "03-score" / "round-1.json")
    for ruling in part["rulings"]:
        if ruling["scenario_id"] == _PLAN:
            ruling["rejected_reason"] = "out_of_scope"
    for hole in part["holes"]:
        hole.update(reason="out_of_scope", justification=f"{_PLAN} is out of scope")
    write_json(run.root / "03-score" / "round-1.json", part)
    assert _rubrica("propose-seal", "--run", run.root) == 0
    assert _rubrica("score-seal", "--run", run.root, "--round", "1") == 0
    statuses = {s["id"]: s for s in read_json(run.scenarios)["scenarios"]}
    assert (statuses[_PLAN]["status"], statuses[_PLAN]["rejected_reason"]) == (
        "rejected",
        "out_of_scope",
    )
    assert not run.rulings.exists()
    assert run.scenario_ids_with_cases() == sorted(ARTIFACT_SIDS)
    steps = console.steps(name)
    defects = pipeline.find(steps, "task-defects")
    assert (defects.status, defects.members_todo) == (pipeline.READY, [])
    assert pipeline.find(steps, "gate-4").status == pipeline.WAITING
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    labels = [e.label for e in job.entries]
    assert labels == ["check-skills", "emit", "validate emit", "smoke", "check-refs"]
    assert [c for c in _calls(fake) if c["stage"] == "score"] == []
    assert run.scenario_ids_with_cases() == [_QUIET]
    assert [task["scenario_id"] for task in read_json(run.trials_report)["tasks"]] == [_QUIET]
    steps = console.steps(name)
    assert pipeline.find(steps, "task-defects").status == pipeline.DONE
    assert pipeline.find(steps, "gate-4").status == pipeline.READY


def test_a_task_defect_score_did_not_reject_halts_before_emit(tmp_path, fake, monkeypatch):
    """A task score did not rule rejected would still be active after both seals, so
    emitting and smoking again would remove nothing, and a chain would pay for score
    again. validate --stage score --rejected names it first: the chain stops at that
    gate with the line as the step's finding, before the seals."""
    run, console, name = _trials_console(tmp_path, fake)
    _rule_south_to_remove(console, name)
    ref = tmp_path / "unchanged-ref"
    shutil.copytree(run.root / "03-score", ref / "03-score")
    monkeypatch.setenv("FAKE_REF", str(ref))
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_to_gate(name, OPTS).id, timeout=180)
    assert job.status == FAILED, job.message
    assert job.message == (
        "stopped: Remove the tasks ruled task defects ended findings: validate score "
        "reported 1 finding(s)"
    )
    assert order == ["check-skills", "dispatch score", "validate score"]
    findings = Path(job.findings_file).read_text(encoding="utf-8")
    assert f"{_PLAN} is named by the rejection notice, and the part rules it active" in findings
    assert pipeline.find(console.steps(name), "task-defects").status == pipeline.FAILED


def test_a_rejection_that_changes_a_scenario_it_does_not_name_fails_at_validate_score(
    tmp_path, fake, monkeypatch
):
    """The score part rejects scn-plan, as the notice asks, and also folds scn-quiet,
    which the notice does not name, into scn-plan. `validate --stage score --rejected`
    names that, so the step fails at "validate score" with the line as its finding, and
    propose-seal never runs: 02-scenarios.json still has both tasks active."""
    run, console, name = _trials_console(tmp_path, fake)
    _rule_south_to_remove(console, name)
    ref = _task_defect_ref(tmp_path)
    part = read_json(ref / "03-score" / "round-1.json")
    for ruling in part["rulings"]:
        if ruling["scenario_id"] == _QUIET:
            ruling.update(status="duplicate", duplicate_of=_PLAN)
    write_json(ref / "03-score" / "round-1.json", part)
    monkeypatch.setenv("FAKE_REF", str(ref))
    before = run.scenarios.read_bytes()
    commands = _record_commands(console, monkeypatch)
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert (job.status, job.message) == (FAILED, "validate score reported 1 finding(s)")
    assert order == ["check-skills", "dispatch score", "validate score"]
    rid = ["--run", commands[1][commands[1].index("--run") + 1]]
    assert commands[1:] == [["validate", "--stage", "score", *rid, "--rejected", _PLAN]]
    part_path = Path(rid[1]) / "03-score" / "round-1.json"
    assert Path(job.findings_file).read_text(encoding="utf-8").splitlines() == [
        f"[rejection] {part_path}#/rulings/1: {_QUIET} is active in 02-scenarios.json and "
        f"the notice does not name it, but the part rules it duplicate of {_PLAN}: a "
        "rejection re-dispatch restates every judgment the notice does not name"
    ]
    assert run.scenarios.read_bytes() == before
    assert pipeline.find(console.steps(name), "task-defects").status == pipeline.FAILED


def test_the_removal_step_refuses_to_empty_the_run(tmp_path, fake, monkeypatch):
    """scn-plan is ruled a task defect to remove without a fix, and scn-quiet a first task
    defect, which asks for its one fix. That fix fails its check, so the removal would
    remove every artifact task of the run, which is not supported yet. The removal step
    shows check-refs' text for it as its reason, and a Run halts with that text before
    score: nothing is dispatched, and both tasks stay active."""
    run, console, name = _trials_console(tmp_path, fake, quiet_note=True)
    _rule_south_to_remove(console, name)
    job = console.rule(name, _QUIET, "assertion:q-note", "task_defect", "a quiet brief")
    assert job.status == SUCCEEDED, job.message
    rid = ["--run", run.root, "--scenario", _QUIET]
    assert _rubrica("fix-start", *rid) == 0
    seed = run.seed(_QUIET)
    seed.write_text(json.dumps(read_json(seed), separators=(",", ":")), encoding="utf-8")
    assert _rubrica("fix-check", *rid) == 0
    assert fixes.state(fixes.load(run, _QUIET)) == fixes.FAILED
    assert rulings.removal_empties_the_run(run, rulings.load(run))
    text = rulings.LAST_TASK_UNSUPPORTED
    [line] = [str(f) for f in refs.gate_4_findings(run) if f.artifact == run.fix(_QUIET)]
    assert line.endswith(f"; {text}"), line
    steps = console.steps(name)
    assert pipeline.find(steps, "fix-task-defects").status == pipeline.DONE
    defects = pipeline.find(steps, "task-defects")
    assert (defects.status, defects.members_todo, defects.reason) == (
        pipeline.READY,
        [_PLAN, _QUIET],
        text,
    )
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert (job.status, job.message) == (HALTED, text)
    assert order == ["check-skills"]
    assert _calls(fake) == []
    statuses = {s["id"]: s["status"] for s in read_json(run.scenarios)["scenarios"]}
    assert (statuses[_PLAN], statuses[_QUIET]) == ("active", "active")
    assert pipeline.find(console.steps(name), "task-defects").status == pipeline.READY


# -- the fix step: a task's one fix, through the console ----------------------------

# What the fix step runs after rb-challenge has judged a passed fix: validate, calibrate
# and check-refs, then emit, validate emit, smoke and check-refs.
_FINISH = [
    "validate challenge",
    *_CALIBRATE,
    "check-refs",
    "emit",
    "validate emit",
    "smoke",
    "check-refs",
]


def _drop_south(task: dict) -> None:
    """The measured fix that removes r-south."""
    task["required"] = [a for a in task["required"] if a["id"] != "r-south"]


def _weigh_south(task: dict) -> None:
    """The measured fix that sets r-south's weight to 0.5."""
    next(a for a in task["required"] if a["id"] == "r-south")["weight"] = 0.5


def _fix_ref(
    tmp_path, run, edit=_drop_south, *, verdict="accept", seed=False, reference_b=False
) -> Path:
    """What the fake copies for scn-plan's fix: rb-instantiate's fix, task.json with `edit`
    applied, and rb-challenge's `verdict` on the fixed task, with good answers for each
    assertion it has. With `seed`, the fix also writes seed.json again in other bytes, which
    fails the check. With `reference_b`, it also moves reference_b's south build north, so
    the fixed task fails calibrate."""
    ref = RunPaths(tmp_path / "fix-ref")
    ref.instance_dir(_PLAN).mkdir(parents=True)
    task = read_json(run.artifact_task(_PLAN))
    edit(task)
    write_json(ref.artifact_task(_PLAN), task)
    if seed:
        compact = json.dumps(read_json(run.seed(_PLAN)), separators=(",", ":"))
        ref.seed(_PLAN).write_text(compact, encoding="utf-8")
    if reference_b:
        shutil.copyfile(run.reference_b(_PLAN), ref.reference_b(_PLAN))
        reference_b_below_1(ref)
    kept = {a["id"] for key in ("required", "forbidden") for a in task[key]}
    answers = [a for a in toy_artifact_answers(_PLAN) if a["assertion_id"] in kept]
    ref.verdict(_PLAN).parent.mkdir(parents=True)
    graded = toy_artifact_verdict(_PLAN, artifact_answers=answers, verdict=verdict)
    write_json(ref.verdict(_PLAN), graded)
    return ref.root


def _fix_console(tmp_path, fake, monkeypatch, **ref):
    """The toy trials run with `incomplete` ruled an agent error and r-south a task defect
    through the console: a first task_defect, which asks for scn-plan's one fix. The fake
    copies scn-plan's fix and its verdict from _fix_ref(**ref)."""
    run, console, name = _trials_console(tmp_path, fake)
    for cause, ruling in (("incomplete", "agent_error"), (_SOUTH, "task_defect")):
        job = console.rule(name, _PLAN, cause, ruling, f"ruled {ruling}")
        assert job.status == SUCCEEDED, job.message
    monkeypatch.setenv("FAKE_REF", str(_fix_ref(tmp_path, run, **ref)))
    return run, console, name


def _run_fix_step(console, name: str) -> Job:
    return console.wait(console.run_step(name, "fix-task-defects", OPTS).id, timeout=180)


def _stages_called(fake) -> list[str]:
    return [call["stage"] for call in _calls(fake)]


def _statuses(console, name: str, *step_ids: str) -> list[str]:
    steps = console.steps(name)
    return [pipeline.find(steps, step_id).status for step_id in step_ids]


def test_the_fix_op_runs_its_commands_in_order(tmp_path, fake, monkeypatch):
    """The fix step opens scn-plan's fix with fix-start, dispatches rb-instantiate with
    RUBRICA_FIX=1, and fix-check passes the fix, which removed r-south. rb-challenge judges
    the fixed task; then validate, calibrate and check-refs, and emit, validate emit, smoke
    and check-refs. After the re-score t2 scores 1.0, the step is done and gate 4 is ready
    with no finding."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch)
    fixing = pipeline.find(console.steps(name), "fix-task-defects")
    assert (fixing.status, fixing.members_todo) == (pipeline.READY, [_PLAN])
    commands = _record_commands(console, monkeypatch)
    order = _record_order(console, monkeypatch)
    job = _run_fix_step(console, name)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert order == [
        "check-skills",
        f"fix-start {_PLAN}",
        "dispatch instantiate",
        f"fix-check {_PLAN}",
        "dispatch challenge",
        *_FINISH,
    ]
    rid = ["--run", str(run.root)]
    assert commands[1:] == [
        ["fix-start", *rid, "--scenario", _PLAN],
        ["fix-check", *rid, "--scenario", _PLAN],
        ["validate", "--stage", "challenge", *rid],
        ["calibrate", *rid],
        ["validate", "--stage", "calibrate", *rid],
        ["check-refs", *rid],
        ["emit", *rid, "--format", "aeh"],
        ["validate", "--stage", "emit", *rid],
        ["smoke", *rid],
        ["check-refs", *rid],
    ]
    calls = [(c["stage"], c["member"], c["fix"], c["model"]) for c in _calls(fake)]
    assert calls == [
        ("instantiate", _PLAN, "1", "test-model"),
        ("challenge", _PLAN, None, "test-model"),
    ]
    assert fixes.state(fixes.load(run, _PLAN)) == fixes.PASSED
    [task] = [t for t in read_json(run.trials_report)["tasks"] if t["scenario_id"] == _PLAN]
    assert [trial["value"] for trial in task["trials"]] == [1.0, 1.0, 0.0]
    assert _statuses(console, name, "fix-task-defects", "task-defects", "gate-4") == [
        pipeline.DONE,
        pipeline.DONE,
        pipeline.READY,
    ]
    assert refs.gate_4_findings(run) == []


def test_a_resumed_open_fix_that_is_untouched_is_dispatched_again(tmp_path, fake, monkeypatch):
    """A job that stopped after fix-start, before its dispatch changed anything, leaves an
    open fix whose instance is still the copy. A Run starts no second fix and dispatches
    rb-instantiate with RUBRICA_FIX=1 again, then checks and finishes the fix."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch)
    assert _rubrica("fix-start", "--run", run.root, "--scenario", _PLAN) == 0
    assert fixes.untouched(run, _PLAN)
    fixing = pipeline.find(console.steps(name), "fix-task-defects")
    assert (fixing.status, fixing.members_todo) == (pipeline.READY, [_PLAN])
    order = _record_order(console, monkeypatch)
    job = _run_fix_step(console, name)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert order == [
        "check-skills",
        "dispatch instantiate",
        f"fix-check {_PLAN}",
        "dispatch challenge",
        *_FINISH,
    ]
    [instantiate] = [c for c in _calls(fake) if c["stage"] == "instantiate"]
    assert (instantiate["member"], instantiate["fix"]) == (_PLAN, "1")
    assert fixes.state(fixes.load(run, _PLAN)) == fixes.PASSED
    assert _statuses(console, name, "fix-task-defects", "gate-4") == [
        pipeline.DONE,
        pipeline.READY,
    ]


def test_a_resumed_open_fix_that_was_touched_is_checked_as_it_stands(tmp_path, fake, monkeypatch):
    """A job that stopped after its fix dispatch had changed the instance leaves an open
    fix that is not the copy. Its calibration is out of date, and calibrate leaves it to the
    fix step. A Run dispatches no second fix: fix-check checks the instance as it stands,
    and the fix is finished."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch)
    assert _rubrica("fix-start", "--run", run.root, "--scenario", _PLAN) == 0
    fix_task(run, _PLAN, _drop_south)
    assert not fixes.untouched(run, _PLAN)
    assert _statuses(console, name, "calibrate", "fix-task-defects") == [
        pipeline.DONE,
        pipeline.READY,
    ]
    order = _record_order(console, monkeypatch)
    job = _run_fix_step(console, name)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert order == ["check-skills", f"fix-check {_PLAN}", "dispatch challenge", *_FINISH]
    assert _stages_called(fake) == ["challenge"]
    check = fixes.load(run, _PLAN)["check"]
    assert (check["ok"], check["removed"]) == (True, ["r-south"])
    assert _statuses(console, name, "fix-task-defects", "gate-4") == [
        pipeline.DONE,
        pipeline.READY,
    ]


def test_the_fix_op_does_not_spend_the_shared_redispatch(tmp_path, fake, monkeypatch):
    """A fix is its task's one change, apart from the one re-dispatch that a re-seed and a
    calibration repair share (Ledger.reseeded). The fix step spends none of it: the ledger
    has no re-dispatch spent after it, and its instantiate dispatch carries the fix notice
    alone, with no findings file and no re-seed notice."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch)
    job = _run_fix_step(console, name)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert console._state(name).data["reseeded"] == []
    assert console._state(name).ledger().reseeded == set()
    [instantiate] = [c for c in _calls(fake) if c["stage"] == "instantiate"]
    assert (instantiate["fix"], instantiate["reseed"], instantiate["findings"]) == ("1", None, None)
    assert _statuses(console, name, "followup", "calibrate-followup") == [
        pipeline.DONE,
        pipeline.DONE,
    ]


def test_a_failed_fix_leaves_the_task_to_the_removal_step(tmp_path, fake, monkeypatch):
    """The fix removes r-south but writes seed.json again in other bytes, so fix-check fails
    it and puts the copy back. Nothing more runs: no challenge, no emit. The task's
    task_defect now asks for its removal, so the fix step is done and the removal step is
    ready with the task as its member."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch, seed=True)
    instance = run.instance_dir(_PLAN)
    before = {path.name: path.read_bytes() for path in instance.iterdir()}
    order = _record_order(console, monkeypatch)
    job = _run_fix_step(console, name)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert order == [
        "check-skills",
        f"fix-start {_PLAN}",
        "dispatch instantiate",
        f"fix-check {_PLAN}",
    ]
    assert _stages_called(fake) == ["instantiate"]
    record = fixes.load(run, _PLAN)
    assert fixes.state(record) == fixes.FAILED
    assert record["check"]["problems"][0] == fixes.SEED_CHANGED
    assert {path.name: path.read_bytes() for path in instance.iterdir()} == before
    assert rulings.task_defect_ids(run) == [_PLAN]
    steps = console.steps(name)
    defects = pipeline.find(steps, "task-defects")
    assert (defects.status, defects.members_todo) == (pipeline.READY, [_PLAN])
    assert pipeline.find(steps, "fix-task-defects").status == pipeline.DONE
    assert pipeline.find(steps, "gate-4").status == pipeline.WAITING


def test_a_failed_fix_whose_copy_is_not_back_is_put_back_before_the_removal(
    tmp_path, fake, monkeypatch
):
    """A fix-check that recorded a failure and halted before its restore leaves a failed
    fix whose instance and verdict are not the copy. The task's task_defect asks for its
    removal, so the removal step is ready. check-refs says to run fix-check to put the
    copy back, and rb-orchestrate's B12a runs it first; so does the step, before score
    and both seals, then emit and smoke as for any removal."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch)
    assert _rubrica("fix-start", "--run", run.root, "--scenario", _PLAN) == 0
    fix_task(run, _PLAN, _drop_south)
    run.verdict(_PLAN).unlink()
    write_check(run, _PLAN, checked(run, _PLAN, problems=["CANARY problem"]))
    lines = [str(finding) for finding in refs.check_all(run)]
    for path in (f"04-instances/{_PLAN}/task.json", f"05-verdicts/{_PLAN}.json"):
        line = f"{path} is not the copy before the fix; run rubrica fix-check"
        assert any(line in found for found in lines), lines
    # The earlier steps leave the task to the removal step: no challenge of the
    # missing verdict, no calibrate of the changed task.
    steps = console.steps(name)
    for step_id in ("challenge", "calibrate", "fix-task-defects"):
        assert pipeline.find(steps, step_id).status == pipeline.DONE, step_id
    defects = pipeline.find(steps, "task-defects")
    assert (defects.status, defects.members_todo) == (pipeline.READY, [_PLAN])
    monkeypatch.setenv("FAKE_REF", str(_task_defect_ref(tmp_path)))
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert order == [
        "check-skills",
        f"fix-check {_PLAN}",
        *_REJECTION,
        "emit",
        "validate emit",
        "smoke",
        "check-refs",
    ]
    copy = {path.name: path.read_bytes() for path in run.fix_before(_PLAN).iterdir()}
    assert run.verdict(_PLAN).read_bytes() == copy.pop(fixes.VERDICT)
    assert {path.name: path.read_bytes() for path in run.instance_dir(_PLAN).iterdir()} == copy
    assert fixes.state(fixes.load(run, _PLAN)) == fixes.FAILED
    assert run.scenario_ids_with_cases() == [_QUIET]
    steps = console.steps(name)
    assert pipeline.find(steps, "task-defects").status == pipeline.DONE
    assert pipeline.find(steps, "gate-4").status == pipeline.READY


@pytest.mark.parametrize(
    ("ref", "why"),
    [
        ({"verdict": "re-seed"}, "re-seed"),
        ({"edit": _weigh_south, "reference_b": True}, "failed_calibration"),
    ],
    ids=["re-seed", "calibration"],
)
def test_a_fixed_task_that_is_not_accepted_halts_before_emit(tmp_path, fake, monkeypatch, ref, why):
    """A fixed task gets no second change. When rb-challenge does not accept it, or it
    fails calibrate, the job halts after check-refs and before emit, and says that the next
    step rejects it. The fix step is done, and no re-dispatch is spent."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch, **ref)
    order = _record_order(console, monkeypatch)
    job = _run_fix_step(console, name)
    assert job.status == HALTED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert job.message == f"{_PLAN}'s fixed task was not accepted ({why}); the next step rejects it"
    assert order == [
        "check-skills",
        f"fix-start {_PLAN}",
        "dispatch instantiate",
        f"fix-check {_PLAN}",
        "dispatch challenge",
        "validate challenge",
        *_CALIBRATE,
        "check-refs",
    ]
    assert _stages_called(fake) == ["instantiate", "challenge"]
    assert console._state(name).data["reseeded"] == []
    assert pipeline.find(console.steps(name), "fix-task-defects").status == pipeline.DONE


def _rejection_part(
    ref: Path,
    rejected: dict[str, str],
    *,
    hole: str = "unreachable",
    why: str = "each task that covered the row is rejected",
) -> None:
    """Add to `ref` what the fake copies for score: the part a dispatch with a rejection
    notice writes. Each toy task in `rejected` is rejected as the reason it maps to, the
    other is active, and each row only they covered has a `hole` hole justified with `why`."""
    rows = {_PLAN: _PLAN_ROWS, _QUIET: _QUIET_ROWS}
    uncovered = dict.fromkeys(row for sid in rejected for row in rows[sid])
    holes = [{"ref": row, "reason": hole, "justification": why} for row in uncovered]
    rulings_ = [
        {"scenario_id": sid, "status": "rejected", "rejected_reason": rejected[sid]}
        if sid in rejected
        else {"scenario_id": sid, "status": "active"}
        for sid in (_PLAN, _QUIET)
    ]
    part = {"schema_version": "0.1", "round": 1, "rulings": rulings_, "holes": holes}
    (ref / "03-score").mkdir(parents=True, exist_ok=True)
    write_json(ref / "03-score" / "round-1.json", {**part, "verdict": "converged"})


@pytest.mark.parametrize(
    ("ref", "why", "step_id", "reason"),
    [
        ({"verdict": "re-seed"}, "re-seed", "followup", "ambiguous"),
        (
            {"edit": _weigh_south, "reference_b": True},
            "failed_calibration",
            "calibrate-followup",
            "failed_calibration",
        ),
    ],
    ids=["re-seed", "calibration"],
)
def test_the_step_after_the_fix_steps_halt_rejects_the_fixed_task(
    tmp_path, fake, monkeypatch, ref, why, step_id, reason
):
    """From the fix step's halt on a fixed task that is not accepted, the next step is the
    follow-up that rejects it: B9's for a re-seed verdict, B9a's for a calibration that
    fails. It sends the task to score and both seals, with no re-seed or repair first, and
    spends no re-dispatch. Its check-refs leaves the lines on the task's case, still in
    06-dataset/, to the removal step, which emits and smokes again. Then gate 4 is ready
    with no finding."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch, **ref)
    _rejection_part(Path(os.environ["FAKE_REF"]), {_PLAN: reason})
    job = _run_fix_step(console, name)
    assert (job.status, job.message) == (
        HALTED,
        f"{_PLAN}'s fixed task was not accepted ({why}); the next step rejects it",
    )
    assert pipeline.next_step(console.steps(name)).id == step_id
    order = _record_order(console, monkeypatch)
    job = console.wait(console.run_step(name, step_id, OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    # check-skills ran once for this server, before the fix step's dispatch.
    assert order == [*_REJECTION, *_CALIBRATE, "check-refs"]
    assert _stages_called(fake) == ["instantiate", "challenge", "score"]
    [score] = [c for c in _calls(fake) if c["stage"] == "score"]
    assert (score["reject"], score["reseed"]) == (_PLAN, None)
    assert console._state(name).data["reseeded"] == []
    scenarios = {s["id"]: s for s in read_json(run.scenarios)["scenarios"]}
    assert (scenarios[_PLAN]["status"], scenarios[_PLAN]["rejected_reason"]) == (
        "rejected",
        reason,
    )
    check = Path(job.entries[-1].log).read_text(encoding="utf-8")
    assert f"{run.dataset_case(_PLAN)}: emit would not write the case {_PLAN} now" in check
    defects = pipeline.find(console.steps(name), "task-defects")
    assert (defects.status, defects.members_todo) == (pipeline.READY, [])
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert run.scenario_ids_with_cases() == [_QUIET]
    steps = (step_id, "fix-task-defects", "task-defects", "gate-4")
    assert _statuses(console, name, *steps) == [pipeline.DONE] * 3 + [pipeline.READY]
    assert refs.gate_4_findings(run) == []


def _plan_alone_console(tmp_path, fake):
    """-> the toy trials run, a console over it, and its name. scn-quiet is rejected
    through score and both seals, as a follow-up rejects a task, and the removal step's
    emit and smoke take its case and trial out: scn-plan is the last active artifact task."""
    run, console, name = _trials_console(tmp_path, fake)
    _rejection_part(run.root, {_QUIET: "ambiguous"})
    for command in (("propose-seal",), ("score-seal", "--round", "1")):
        assert _rubrica(command[0], "--run", run.root, *command[1:]) == 0
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert run.scenario_ids_with_cases() == [_PLAN], "fixture-cannot-reach: scn-plan alone"
    return run, console, name


def _assert_the_last_removal_halts(run, console, name, fake, monkeypatch) -> None:
    """After a follow-up rejected the run's last active artifact task: the removal step
    has no task to send to score, and its emit would write no 06-dataset/. It shows that
    this is not supported yet as its reason, and a Run halts with that text before emit:
    no command runs, and the case is still in 06-dataset/."""
    text = rulings.LAST_TASK_UNSUPPORTED
    world, listed = read_json(run.world_model), read_json(run.scenarios)
    assert refs.active_artifact_scenarios(world, listed) == []
    defects = pipeline.find(console.steps(name), "task-defects")
    assert (defects.status, defects.members_todo, defects.reason) == (pipeline.READY, [], text)
    order = _record_order(console, monkeypatch)
    dispatched = len(_calls(fake))
    job = console.wait(console.run_step(name, "task-defects", OPTS).id, timeout=180)
    assert (job.status, job.message) == (HALTED, text)
    # check-skills ran once for this server, before the follow-up's dispatch.
    assert (order, len(_calls(fake))) == ([], dispatched)
    assert run.scenario_ids_with_cases() == [_PLAN]
    assert pipeline.find(console.steps(name), "task-defects").status == pipeline.READY


def test_a_fixed_last_task_rejected_by_the_followup_is_not_removed(tmp_path, fake, monkeypatch):
    """scn-plan, the run's last active artifact task, has its one fix, and rb-challenge
    judges the fixed task re-seed. B9's follow-up rules it rejected through score and both
    seals. Then the removal step says removing the last artifact task is not supported yet,
    and halts before emit."""
    run, console, name = _plan_alone_console(tmp_path, fake)
    for cause, ruling in (("incomplete", "agent_error"), (_SOUTH, "task_defect")):
        job = console.rule(name, _PLAN, cause, ruling, f"ruled {ruling}")
        assert job.status == SUCCEEDED, job.message
    ref = _fix_ref(tmp_path, run, verdict="re-seed")
    _rejection_part(ref, {_PLAN: "ambiguous", _QUIET: "ambiguous"})
    monkeypatch.setenv("FAKE_REF", str(ref))
    job = _run_fix_step(console, name)
    assert (job.status, job.message) == (
        HALTED,
        f"{_PLAN}'s fixed task was not accepted (re-seed); the next step rejects it",
    )
    job = console.wait(console.run_step(name, "followup", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    _assert_the_last_removal_halts(run, console, name, fake, monkeypatch)


def test_an_unfixed_last_task_rejected_by_the_calibration_followup_is_not_removed(
    tmp_path, fake, monkeypatch
):
    """scn-plan, the run's last active artifact task, has no fix. It fails calibration
    with its one re-dispatch spent, so B9a's follow-up rules it rejected through score and
    both seals. Then the removal step says removing the last artifact task is not supported
    yet, and halts before emit."""
    run, console, name = _plan_alone_console(tmp_path, fake)
    reference_b_below_1(run)
    assert calibrate_run(run), "fixture-cannot-reach: scn-plan must fail calibrate"
    state = console._state(name)
    with console._lock:
        state.data["reseeded"] = [_PLAN]
        state.save()
    ref = tmp_path / "score-ref"
    _rejection_part(ref, {_PLAN: "failed_calibration", _QUIET: "ambiguous"})
    monkeypatch.setenv("FAKE_REF", str(ref))
    follow = pipeline.find(console.steps(name), "calibrate-followup")
    assert (follow.status, follow.recipe[0]["reject"]) == (pipeline.READY, [_PLAN])
    job = console.wait(console.run_step(name, "calibrate-followup", OPTS).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    _assert_the_last_removal_halts(run, console, name, fake, monkeypatch)


@pytest.mark.parametrize(
    "listed",
    [
        "{not json",
        "[]",
        '{"scenarios": {}}',
        '{"scenarios": []}',
        '{"scenarios": [1, 2]}',
        '{"scenarios": [{"id": "scn-plan", "status": "active"}, 1]}',
    ],
)
def test_no_case_line_is_left_while_the_scenario_list_cannot_be_read(tmp_path, listed):
    """The follow-ups' check-refs leaves its lines on the case of a scenario that is not
    active to the removal step (pipeline.removed_case_lines). A 02-scenarios.json that
    cannot be read or is not a scenario list gives a scenario no status, so its case
    would look like one of a scenario that is not active, an active task's case too: no
    line is left then, and check-refs names the file. A list with no scenario in it, or
    with an entry that is not an object with an id, is not a scenario list."""
    run = build_toy_trials_run(tmp_path / "runs")
    _rejection_part(run.root, {_QUIET: "ambiguous"})
    for command in (("propose-seal",), ("score-seal", "--round", "1")):
        assert _rubrica(command[0], "--run", run.root, *command[1:]) == 0
    case = str(run.dataset_case(_QUIET))
    lines = pipeline.removed_case_lines(run)
    assert lines and all(case in line for line in lines), lines
    run.scenarios.write_text(listed, encoding="utf-8")
    assert pipeline.removed_case_lines(run) == frozenset()


def test_a_fix_dispatch_that_did_not_finish_is_not_checked(tmp_path, fake, monkeypatch):
    """fix-check fails an instance the fix left as it was, so a fix dispatch that did not
    finish halts the job before any check: the fix stays open, and the step ready."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch)
    monkeypatch.setenv("FAKE_FAIL", f"instantiate:{_PLAN}")
    order = _record_order(console, monkeypatch)
    job = _run_fix_step(console, name)
    assert job.status == HALTED, job.message
    assert job.message == (
        f"the fix dispatch of {_PLAN} did not finish, so no fix was checked; see its log, "
        "then run this step again"
    )
    assert order == ["check-skills", f"fix-start {_PLAN}", "dispatch instantiate"]
    assert fixes.state(fixes.load(run, _PLAN)) == fixes.OPEN
    fixing = pipeline.find(console.steps(name), "fix-task-defects")
    assert (fixing.status, fixing.members_todo) == (pipeline.READY, [_PLAN])


def test_a_fix_op_halted_at_smoke_finishes_on_the_next_run(tmp_path, fake, monkeypatch):
    """A halt at smoke leaves the passed fix's task not scored again, so the step stays
    ready with no member. Run again, it dispatches nothing: its check-refs before emit
    leaves the replay of the dataset emit wrote, which smoke writes again, and the job
    emits, smokes and is done."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch)
    _halt_once_at(console, monkeypatch, "smoke")
    job = _run_fix_step(console, name)
    assert (job.status, job.message) == (HALTED, "halted at smoke for the test")
    fixing = pipeline.find(console.steps(name), "fix-task-defects")
    assert (fixing.status, fixing.members_todo) == (pipeline.READY, [])
    order = _record_order(console, monkeypatch)
    job = _run_fix_step(console, name)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    # check-skills ran once for this server, before the first job's dispatch.
    assert order == _FINISH
    assert _stages_called(fake) == ["instantiate", "challenge"]
    assert _statuses(console, name, "fix-task-defects", "gate-4") == [
        pipeline.DONE,
        pipeline.READY,
    ]


@pytest.mark.parametrize("ahead", [False, True])
def test_the_fix_step_is_held_to_the_earlier_instantiate_model(tmp_path, fake, monkeypatch, ahead):
    """The fix step dispatches instantiate and challenge beside the members those stages
    wrote before, so it is held to the model they ran with, as a re-seed is: a Run with
    another model is refused before anything runs. That holds too once the fix has
    passed (`ahead`), when the step has no member left and only challenge is to come."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch)
    if ahead:
        assert _rubrica("fix-start", "--run", run.root, "--scenario", _PLAN) == 0
        fix_task(run, _PLAN, _drop_south)
        assert _rubrica("fix-check", "--run", run.root, "--scenario", _PLAN) == 0
    fixing = pipeline.find(console.steps(name), "fix-task-defects")
    assert (fixing.status, fixing.members_todo) == (pipeline.READY, [] if ahead else [_PLAN])
    with pytest.raises(ConsoleError) as refused:
        console.run_step(name, "fix-task-defects", OTHER)
    message = str(refused.value)
    assert "instantiate" in message and "other-model" in message and "test-model" in message
    assert _calls(fake) == []
    if not ahead:
        assert not run.fix_dir(_PLAN).exists()


def test_a_held_followup_refuses_a_run_a_repair_and_an_accept(tmp_path, fake, monkeypatch):
    """While scn-plan's fix.json is not a fix record, both follow-ups are held with
    FIXES_UNREAD (pipeline.Step.held). A Run, a Repair and an Accept of either is refused
    with that reason: nothing is dispatched, and decisions.md gets no line."""
    run, console, name = _fix_console(tmp_path, fake, monkeypatch)
    assert _rubrica("fix-start", "--run", run.root, "--scenario", _PLAN) == 0
    run.fix(_PLAN).write_text("{}\n", encoding="utf-8")
    decided = run.decisions.read_text(encoding="utf-8")
    for step_id in ("followup", "calibrate-followup"):
        step = pipeline.find(console.steps(name), step_id)
        assert (step.status, step.held) == (pipeline.WAITING, True)
        held = f"{step.title} is held: {pipeline.FIXES_UNREAD}"
        with pytest.raises(ConsoleError) as run_refused:
            console.run_step(name, step_id, OPTS)
        with pytest.raises(ConsoleError) as repair_refused:
            console.run_step(name, step_id, OPTS, repair=True)
        with pytest.raises(ConsoleError) as accept_refused:
            console.accept(name, step_id, "keep it as it stands")
        for refused in (run_refused, repair_refused, accept_refused):
            assert str(refused.value) == held
    assert _calls(fake) == []
    assert run.decisions.read_text(encoding="utf-8") == decided


def test_the_fix_steps_check_refs_leaves_only_lines_on_the_dataset_and_the_replay(tmp_path):
    """The fix step's check-refs before emit leaves the lines on 06-dataset/ and
    07-replay.json, or on a file in either, since emit and smoke rewrite them next. A path
    that only starts with the same text is another file, and so is a line that is no
    finding, such as a path smoke printed: neither is left."""
    run = RunPaths(tmp_path / "run")
    root = run.root
    leave = jobs_mod._EmitLines(run)
    left = [
        f"[refs] {root}/06-dataset: 06-dataset/ is not what emit would write now",
        f"[refs] {root}/06-dataset/cases/{_PLAN}: emitted from an older calibration",
        f"[refs] {root}/06-dataset/cases/{_PLAN}/annotations.yaml#/rubrica/task: older",
        f"[waived] [refs] {root}/07-replay.json: the replay predates the current 06-dataset",
        f"[refs] {root}/07-replay.json#/cases/0: the replay predates the current 06-dataset",
    ]
    kept = [
        f"[refs] {root}/06-dataset-old/cases/{_PLAN}/annotations.yaml: emitted earlier",
        f"[refs] {root}/06-datasets/index.json: not a dataset index",
        f"[refs] {root}/07-replay.json.bak: not a replay report",
        f"[refs] {root}/07-trials.json#/dataset_index_sha256: scored an older 06-dataset",
        f"[refs] {tmp_path}/other/06-dataset/index.json: another run's dataset",
        f"{root}/07-replay.json",
        None,
    ]
    assert [line in leave for line in left] == [True] * len(left)
    assert [line in leave for line in kept] == [False] * len(kept)


@pytest.mark.parametrize(
    ("step_id", "labels"),
    [
        ("calibrate", [*_CALIBRATE, "check-refs"]),
        (
            "round-1/score-seal",
            ["score-seal 1", "validate score-seal", "check-refs", "decide"],
        ),
    ],
)
def test_check_refs_leaves_gate_4_lines(tmp_path, fake, step_id, labels):
    """P26: a check-refs before gate 4 leaves the lines gate 4 is held to, here the two
    causes with no ruling: the step does not fail, and its log still shows them."""
    run, console, name = _trials_console(tmp_path, fake)
    assert len(refs.gate_4_findings(run)) == 2
    job = console.wait(console.run_step(name, step_id, OPTS).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    assert [e.label for e in job.entries] == labels
    [check] = [e for e in job.entries if e.label == "check-refs"]
    assert check.exit == 1
    log = Path(check.log).read_text(encoding="utf-8").splitlines()
    assert {str(f) for f in refs.gate_4_findings(run)} <= set(log)
    assert pipeline.find(console.steps(name), step_id).status == pipeline.DONE


def test_smoke_step_with_a_null_trial_is_done_and_gate_4_refuses(tmp_path, fake):
    """A trial with no score is smoke's line `[smoke]`, and check-refs' `[refs]`: one
    finding, matched without its layer. So the smoke step leaves it, and the paths
    smoke prints, and is done; gate 4 shows the trial, and Approve refuses on it."""
    run, console, name = _trials_console(tmp_path, fake, three=False)
    opts = replace(OPTS, runs=(str(_crashed_trial(run, tmp_path / "h")),))
    job = console.wait(console.run_step(name, "smoke", opts).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    [smoke] = job.entries
    null = trials.null_trial_finding(run, "t1", _PLAN, _CRASHED)
    paths = [str(run.replay_report), str(run.trials_report), str(run.failures)]
    stdout = Path(smoke.log).read_text(encoding="utf-8").splitlines()[1:]
    assert (smoke.exit, stdout) == (1, [*paths, str(null)])
    assert refs.gate_4_findings(run) == [
        trials.null_trial_finding(run, "t1", _PLAN, _CRASHED, layer="refs")
    ]
    steps = console.steps(name)
    assert pipeline.find(steps, "smoke").status == pipeline.DONE
    assert pipeline.find(steps, "gate-4").status == pipeline.READY
    with pytest.raises(ConsoleError, match=f"^{_GATE_4_OPEN}$"):
        console.approve_gate(name, 4, "the crash is the agent's")


def test_smoke_step_with_a_whole_case_judge_failure_fails(tmp_path, fake, monkeypatch):
    """A judge that exits 3 judges nothing: smoke's lines on each case's folder are not
    gate 4's, so they fail the step. The trial with no score is gate 4's, and the
    paths smoke prints are no findings: neither is in the step's findings."""
    run, console, name = _trials_console(tmp_path, fake, three=False)
    judge = run.dataset_judge_dir / "rubrica_judge.py"
    judge.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    # The judge this Rubrica ships, from RUBRICA_SUITE_DIR, so 06-dataset stays current.
    ship_judge_copy(run, "rubrica_judge.py", tmp_path / "suite", monkeypatch)
    harness = tmp_path / "h"
    opts = replace(OPTS, runs=(str(write_reference_harness_run(run, harness, "t1")),))
    job = console.wait(console.run_step(name, "smoke", opts).id, timeout=120)
    assert job.status == FAILED, job.message
    assert job.message == "smoke reported 4 finding(s) (a report, not repairable by re-dispatch)"
    exited = "the shipped judge exited 3, so no"
    assert Path(job.findings_file).read_text(encoding="utf-8").splitlines() == [
        f"[smoke] {run.dataset_case(sid)}: {exited} {what} of {sid} was judged"
        for sid in ARTIFACT_SIDS
        for what in ("probe", "trial")
    ]
    assert pipeline.find(console.steps(name), "smoke").status == pipeline.FAILED


def test_a_chain_whose_smoke_finds_only_null_trials_stops_at_gate_4(
    tmp_path, fake, monkeypatch, artifact_reference
):
    """smoke exits 1 with only a null-trial line and the paths it wrote. Those are left,
    so the smoke step is done, the chain does not stop after it as for a smoke that
    left an output unwritten, and it stops at gate 4, whose Approve refuses."""
    run, console, name = _emitted_artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    opts = replace(OPTS, runs=(str(_crashed_trial(run, tmp_path / "h")),))
    job = console.wait(console.run_to_gate(name, opts).id, timeout=180)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    gate = pipeline.find(console.steps(name), "gate-4")
    assert job.message == f"ran 1 step(s); stopped at {gate.title}"
    assert [(e.label, e.exit) for e in job.entries] == [
        ("step: Smoke-test the suite against agents", None),
        ("smoke", 1),
    ]
    steps = console.steps(name)
    assert [pipeline.find(steps, s).status for s in ("smoke", "task-defects", "gate-4")] == [
        pipeline.DONE,
        pipeline.DONE,
        pipeline.READY,
    ]
    with pytest.raises(ConsoleError, match=f"^{_GATE_4_OPEN}$"):
        console.approve_gate(name, 4, "the crash is the agent's")


@pytest.mark.parametrize("calibrated", [False, True], ids=["before-calibrate", "calibrated"])
def test_instantiate_step_leaves_no_verdict_lines_for_its_own_members(
    tmp_path, fake, monkeypatch, artifact_reference, failing_reference, calibrated
):
    """Carry 29: once 05-verdicts/ exists, check-refs names each instance with no
    challenge verdict. A member the instantiate step has just built has none until
    challenge runs, the next step, so the step leaves that line, through its plain
    check-refs or, once 05-calibration/ exists, the calibrate op's. Calibrated, the
    rebuilt scn-plan still fails calibrate (carry 43): with no challenge verdict it is
    the unaccepted half, which the step leaves too."""
    sid = _PLAN if calibrated else _QUIET
    run, console, name = _artifact_console(
        tmp_path,
        fake,
        monkeypatch,
        failing_reference if calibrated else artifact_reference,
        upto=None if calibrated else "challenge",
        fail=calibrated,
    )
    shutil.rmtree(run.instance_dir(sid))
    run.verdict(sid).unlink()
    instantiate = pipeline.find(console.steps(name), "instantiate")
    assert (instantiate.status, instantiate.members_todo) == (pipeline.READY, [sid])
    assert instantiate.recipe[2] == ({"op": "calibrate"} if calibrated else {"op": "check-refs"})
    job = console.wait(console.run_step(name, "instantiate", OPTS).id, timeout=120)
    assert job.status == SUCCEEDED, (job.message, [(e.label, e.exit) for e in job.entries])
    [check] = [e for e in job.entries if e.label == "check-refs"]
    log = Path(check.log).read_text(encoding="utf-8").splitlines()
    assert check.exit == 1
    assert f"[refs] {run.instance_dir(sid)}: instance {sid} has no verdict" in log
    challenge = pipeline.find(console.steps(name), "challenge")
    assert (challenge.status, challenge.members_todo) == (pipeline.READY, [sid])


@pytest.mark.parametrize("verdict", ["re-seed", "reject"])
def test_calibrate_step_leaves_the_unaccepted_half(
    tmp_path, fake, monkeypatch, artifact_reference, verdict
):
    """Carry 43: a failing instance that challenge did not accept is B9's follow-up's,
    so calibrate's own step leaves its lines too, as it leaves the accepted half's."""
    run, console, name = _artifact_console(tmp_path, fake, monkeypatch, artifact_reference)
    _verdicts_to(run, {_PLAN: verdict})
    steps = console.steps(name)
    assert pipeline.find(steps, "calibrate").status == pipeline.DONE
    assert _PLAN in pipeline.find(steps, "followup").members_todo
    job = console.wait(console.run_step(name, "calibrate", OPTS).id, timeout=60)
    assert job.status == SUCCEEDED, job.message
    assert [(e.label, e.exit) for e in job.entries] == [
        ("calibrate", 1),
        ("validate calibrate", 0),
        ("check-refs", 1),
    ]
    log = Path(job.entries[-1].log).read_text(encoding="utf-8")
    assert str(run.reference_b(_PLAN)) in log
    assert _calls(fake) == []


def test_gate_feedback_accepts_gate_4(tmp_path, fake):
    run, console, name = _trials_console(tmp_path, fake)
    job = console.gate_feedback(name, 4, "rule south as a task defect first")
    assert job.status == SUCCEEDED, job.message
    assert pipeline.decision_lines(run)[-1].endswith(
        " console: feedback on gate 4, not approved: rule south as a task defect first"
    )
    assert 4 not in pipeline.approved_gates(run)
    with pytest.raises(ConsoleError, match=r"^a gate is 0, 1, 2, 3 or 4$"):
        console.gate_feedback(name, 5, "no such gate")
