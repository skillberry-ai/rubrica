"""trials: smoke's scores of the imported trials, 07-trials.json, and the failure list.

`rubrica smoke --run RUN [--runs PATH ...]` runs smoke_dataset when 06-dataset/
has cases. An operator runs agents on the dataset with agent-eval-harness, and
smoke imports each harness run folder as trials (harness_runs.py), one trial
per case of a run folder. Then it scores every stored trial with the judge the
dataset ships, as the harness scores a case, and writes what it found.

smoke_dataset, in order:

1. The whole-dataset rule. While refs.check_dataset has a finding, 06-dataset
   is not the dataset emit would write now, and no score against it means
   anything. smoke replays nothing, imports nothing and scores nothing. It
   removes 07-replay.json, 07-trials.json and 07-failures.md, says so on
   stderr, and gives check_dataset's findings, which say to emit again.
2. The replay (replay.replay_run).
3. The import of the run folders, when smoke was given some
   (harness_runs.write_import).
4. score_trials, over every stored trial, the ones imported before too.

score_trials takes each case of 06-dataset/ in order, and its stored trials by
id. A trial gets no score, and its reason, when its trial.json is not a trial
record (schema/trial-0.1.json) of its own folder; when the import found it
unscorable; when it answered an earlier input.yaml than the case's now, or an
earlier file of the case but annotations.yaml; or when a stored file is not the
one the import copied (read_stored). The others of the case go to the shipped
judge in one child process (judge_child.run_judge), each with the record the
harness gives a judge: `{"files": {path: text}, "annotations":
<the case's annotations.yaml>}`. A file is read as UTF-8 with universal
newlines, as the harness reads it on a UTF-8 locale, and a file that is not
UTF-8 is the harness's marker for a binary file, which the judge scores 0. An
item the judge raised for gets no score. A judge process that fails gives no
trial of the case a score, and one finding on the case.

Each trial the judge scored has the causes of its score (causes_of): what cost
it score, from the breakdown the judge gives. Causes are grouped by task: one
per cause id, with the trials it is found in. A score below 1.0 is not a
finding. It is a cause, and a human rules on it at gate 4. smoke's findings are
a trial with no score, on its trial.json (null_trial_finding), and a judge
process that failed, on the case's folder.

07-trials.json (schema/trials-0.1.json) has a task for every case of
06-dataset/, one with no trial too, and records what it scored with: the
sha256 of 06-dataset/index.json and of each judge file, and the pack digest
(pack_digest). 07-failures.md is render_failures of it. Both are written when a
trial is stored, and removed when none is. Stored trials of a case that is not
in 06-dataset/, a task removed since they were imported, stay on disk, are left
out, and get a note on stderr.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path
from typing import Any, NamedTuple

from rubrica import emit_harbor, harness_runs, judge_child, refs, replay
from rubrica.artifacts import canonical_bytes, read_json, write_json, write_text_atomic
from rubrica.emit_aeh import ANNOTATIONS, INPUT
from rubrica.errors import UsageError
from rubrica.findings import Finding
from rubrica.harness_runs import ImportPlan
from rubrica.manifest import read_manifest, read_run_id
from rubrica.paths import RunPaths
from rubrica.validate import validate_artifact

SCHEMA_VERSION = "0.1"
# The layer of every finding the trials give: smoke scores them.
LAYER = "smoke"
# The start of the name of the judge's temporary folder.
PREFIX = "rubrica-trials-"
# The three kinds of cause, and the cause id of the first.
INCOMPLETE, VALIDITY, ASSERTION = "incomplete", "validity", "assertion"
OUT_OF_DATE = "note: nothing was replayed, imported or scored, because 06-dataset is out of date"
NO_TRIAL = "No trial imported: run the case with the harness and import it."
NO_CAUSE = "No cause: every scored trial is 1."


# -- smoke's dataset part ------------------------------------------------------------
def smoke_dataset(run: RunPaths, plan: ImportPlan | None) -> list[Finding]:
    """Replay, import `plan` (None: no --runs), and score every stored trial. -> the findings.

    Each report written is printed on stdout, as smoke prints the paths it
    writes, and each note on stderr. A dataset that check_dataset finds out of
    date gives its findings alone: nothing is replayed, imported or scored, and
    the three reports of an earlier smoke are removed.
    """
    stale = refs.check_dataset(run)
    if stale:
        for path in (run.replay_report, run.trials_report, run.failures):
            path.unlink(missing_ok=True)
        print(OUT_OF_DATE, file=sys.stderr)
        return stale
    report, findings = replay.replay_run(run)
    if report is not None:
        print(run.replay_report)
    if plan is not None:
        findings += plan.findings
        for note in harness_runs.write_import(run, plan):
            print(note, file=sys.stderr)
    findings += score_trials(run)
    if run.trials_report.is_file():
        print(run.trials_report)
        print(run.failures)
    return findings


def score_trials(run: RunPaths) -> list[Finding]:
    """Score every stored trial, write 07-trials.json and 07-failures.md. -> the findings.

    With no stored trial, both files are removed and there is no finding.
    """
    stored = run.stored_trials()
    if not stored:
        for path in (run.trials_report, run.failures):
            path.unlink(missing_ok=True)
        return []
    by_case: dict[str, list[str]] = {}
    for trial_id, sid in stored:
        by_case.setdefault(sid, []).append(trial_id)
    sids = run.scenario_ids_with_cases()
    for sid in sorted(set(by_case) - set(sids)):
        print(
            f"note: {len(by_case[sid])} stored trial(s) of {sid} are left out: it is not a case "
            "of 06-dataset",
            file=sys.stderr,
        )
    # Read first: each of these can refuse, exit 2, before any judge runs.
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": read_run_id(run),
        "dataset_index_sha256": refs.current_sha256(run.dataset_index, "06-dataset/index.json"),
        "judge_sha256": judge_digests(run),
        "pack_sha256": pack_digest(run),
    }
    tasks: list[dict] = []
    findings: list[Finding] = []
    for sid in sids:
        task, found = _score_case(run, sid, sorted(by_case.get(sid, [])))
        tasks.append(task)
        findings += found
    report["tasks"] = tasks
    write_json(run.trials_report, report)
    write_text_atomic(run.failures, render_failures(report))
    return findings


def null_trial_finding(
    run: RunPaths, trial_id: str, sid: str, error: str, *, layer: str = LAYER
) -> Finding:
    """-> the finding for a trial with no score, on its trial.json, with the pointer "".

    The one wording, for smoke and for check-refs: the console matches a line
    by its path, pointer and message, so both give the same line but its layer.
    """
    return Finding(
        run.trial(trial_id, sid), layer, "", f"trial {trial_id} of {sid} has no score: {error}"
    )


# -- what a stored trial holds -------------------------------------------------------
class Stored(NamedTuple):
    """A stored trial's files as they are now, by path, and why it no longer matches, or None.

    `files` is {} when `stale` is set.
    """

    files: dict[str, bytes]
    stale: str | None


def read_stored(run: RunPaths, trial_id: str, sid: str, record: dict) -> Stored:
    """-> the stored files of a trial, and whether it still matches what the import copied.

    `record` is the trial's trial.json, a valid trial record. The trial no
    longer matches when its input_sha256 is not the sha256 of the case's
    input.yaml now: it answered an earlier input, and must be run again. Or,
    for a record with case_sha256, when a file of the case but annotations.yaml
    is not the one the import digested (harness_runs.case_digests): it answered
    an earlier case, and must be run again. The first such file in sorted order
    is named: it changed, is new, or is gone. A record without case_sha256,
    imported before the import recorded it, is held to its input.yaml only.
    The case files are not compared while 06-dataset/index.json cannot be used:
    check_dataset names the index, whose fix is to emit again, and nothing
    tells that the trial must be run again. Or when a stored file is not there
    as a regular file with the sha256 the record lists: it must be imported
    again. The one check, for smoke and for check-refs. No file is read through
    a link. Each reason says "it" for the trial, which null_trial_finding names.
    """
    current = harness_runs.read_regular(run.dataset_case(sid) / INPUT)
    if current is None or _sha256(current) != record["input_sha256"]:
        return Stored(
            {},
            f"it answered an earlier {INPUT}; run the case again and import it",
        )
    now = harness_runs.case_digests(run, sid) if "case_sha256" in record else None
    if now is not None:
        changed = _case_change(record["case_sha256"], now)
        if changed is not None:
            return Stored(
                {},
                f"it answered an earlier case ({changed}); run the case again and import it",
            )
    folder = run.trial_files(trial_id, sid)
    files: dict[str, bytes] = {}
    for entry in record["files"]:
        data = harness_runs.read_trial_file(folder / entry["path"])
        if data is None or _sha256(data) != entry["sha256"]:
            return Stored({}, "its stored files changed since import; import it again")
        files[entry["path"]] = data
    return Stored(files, None)


def _case_change(then: dict[str, str], now: dict[str, str]) -> str | None:
    """-> how the first file that differs, in sorted order, differs from `then` to `now`, or None.

    Both map each file of a case to its sha256, by its path in the case folder.
    A path that is not printable is shown as JSON, so the reason stays one line.
    """
    for rel in sorted(then.keys() | now.keys()):
        if then.get(rel) == now.get(rel):
            continue
        shown = rel if rel.isprintable() else json.dumps(rel)
        if rel not in then:
            return f"{shown} is new"
        if rel not in now:
            return f"{shown} is gone"
        return f"{shown} changed"
    return None


def trial_record(run: RunPaths, trial_id: str, sid: str) -> tuple[dict | None, str | None]:
    """-> (the trial's trial.json, None), or (None, why it is not a trial record of its folder).

    The one check, for smoke and for check-refs (refs.check_stored_trials).
    """
    path = run.trial(trial_id, sid)
    why = schema_problem(path, "trial")
    if why is not None:
        return None, _not_a_record(why)
    record = read_json(path)
    if (record["trial_id"], record["scenario_id"]) != (trial_id, sid):
        named = f"it names trial {record['trial_id']} of {record['scenario_id']}"
        return None, _not_a_record(named)
    return record, None


def _not_a_record(why: str) -> str:
    return f"its trial.json is not a trial record: {why}; import the trial again"


def schema_problem(path: Path, kind: str) -> str | None:
    """-> why the file at `path` is not a valid `kind` artifact, on one line, or None.

    The first problem validate_artifact finds, at its pointer, and how many
    more there are. A file that cannot be parsed is its read error. The one
    wording, for a trial.json (trial_record) and for 07-trials.json
    (refs.check_trials).
    """
    problems = validate_artifact(path, kind)
    if not problems:
        return None
    first = problems[0]
    where = f"{first.pointer}: " if first.pointer else ""
    more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
    return _one_line(f"{where}{first.message}{more}")


def _judge_files(folder: Path, files: dict[str, bytes]) -> dict[str, Any]:
    """-> the files record the harness gives a judge: each file's text, by its path.

    Each file is read as Path.read_text(encoding="utf-8") reads it, universal
    newlines and all. One that is not UTF-8 is the harness's marker for a file
    that is not text, with the stored file's absolute path and its name.
    """
    record: dict[str, Any] = {}
    for rel, data in files.items():
        try:
            record[rel] = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8").read()
        except UnicodeDecodeError:
            path = (folder / rel).absolute()
            record[rel] = {"_binary": True, "path": str(path), "name": path.name}
    return record


# -- scoring one case ----------------------------------------------------------------
def _score_case(run: RunPaths, sid: str, trial_ids: list[str]) -> tuple[dict, list[Finding]]:
    """-> (the case's task in 07-trials.json, its findings)."""
    entries: dict[str, dict] = {}
    items: list[dict] = []
    annotations = read_json(run.dataset_case(sid) / ANNOTATIONS) if trial_ids else None
    for trial_id in trial_ids:
        record, why = trial_record(run, trial_id, sid)
        entries[trial_id] = {
            "trial_id": trial_id,
            "exit_code": None if record is None else record["exit_code"],
            "value": None,
            "error": None,
            "causes": [],
        }
        stored = Stored({}, None)
        if record is not None:
            why = record["unscorable"]
            if why is None:
                stored = read_stored(run, trial_id, sid, record)
                why = stored.stale
        if why is not None:
            entries[trial_id]["error"] = _one_line(why)
            continue
        files = _judge_files(run.trial_files(trial_id, sid), stored.files)
        items.append({"name": trial_id, "outputs": {"files": files, "annotations": annotations}})
    findings: list[Finding] = []
    breakdowns: dict[str, dict] = {}
    if items:
        result = judge_child.run_judge(
            run.dataset_judge_dir,
            items,
            timeout=emit_harbor.VERIFIER_TIMEOUT_SEC,
            prefix=PREFIX,
            breakdown=True,
            noun="trials",
        )
        if isinstance(result, judge_child.Failure):
            message = judge_child.failure_message(result, f"so no trial of {sid} was judged")
            findings.append(Finding(run.dataset_case(sid), LAYER, "", message))
            for item in items:
                entries[item["name"]]["error"] = message
        else:
            for item in result:
                entry = entries[item["name"]]
                if "error" in item:
                    error = _one_line(item["error"])
                    entry["error"] = f"the shipped judge raised for trial {item['name']}: {error}"
                else:
                    entry["value"] = item["score"]
                    breakdowns[item["name"]] = item["breakdown"]
    causes: dict[str, dict] = {}
    for trial_id in trial_ids:
        entry = entries[trial_id]
        if entry["error"] is not None:
            findings.append(null_trial_finding(run, trial_id, sid, entry["error"]))
            continue
        for cid, found in causes_of(breakdowns[trial_id]):
            entry["causes"].append(cid)
            cause = causes.setdefault(
                cid, {"id": cid, **{k: v for k, v in found.items() if k != "details"}, "trials": []}
            )
            cause["trials"].append({"trial_id": trial_id, **found["details"]})
    trials = [entries[trial_id] for trial_id in trial_ids]
    task = {
        "scenario_id": sid,
        "trials": trials,
        **task_summary([trial["value"] for trial in trials]),
        "causes": _in_order(list(causes.values()), annotations),
    }
    return task, findings


def _in_order(causes: list[dict], annotations: Any) -> list[dict]:
    """-> a task's causes in the failure list's order.

    `incomplete` first, then each validity cause by its rule, then each
    assertion cause in the task's order: the required ones, then the forbidden.
    The order is read from the case's task, which the judge accepted when it
    scored a trial with an assertion cause.
    """
    place: dict[str, int] = {}
    if any(cause["kind"] == ASSERTION for cause in causes):
        task = annotations["rubrica"]["task"]
        place = {a["id"]: i for i, a in enumerate(task["required"] + task["forbidden"])}

    def rank(cause: dict) -> tuple[int, int, str]:
        if cause["kind"] == INCOMPLETE:
            return (0, 0, "")
        if cause["kind"] == VALIDITY:
            return (1, 0, cause["key"])
        return (2, place.get(cause["key"], len(place)), cause["key"])

    return sorted(causes, key=rank)


# -- causes and a task's numbers -----------------------------------------------------
def cause_id(kind: str, key: str | None) -> str:
    """-> the id of a cause: `incomplete`, `validity:<rule>` or `assertion:<assertion id>`.

    Unique within a task, so a scenario id and a cause id name one cause.
    """
    return kind if kind == INCOMPLETE else f"{kind}:{key}"


def causes_of(breakdown: dict) -> list[tuple[str, dict]]:
    """-> (cause id, cause) for each thing that cost a trial score, from its judge breakdown.

    A cause is listed only when it cost score: an incomplete run, alone, since
    it scores 0 whatever else is true; a validity rule whose amount is above 0;
    a required assertion that did not hold, or a forbidden one that held, whose
    weight is above 0. In order: `incomplete`, the validity causes by rule, the
    assertion causes as the breakdown lists them, which is the task's order.
    Only what the breakdown lists is read: a judge that scored a file that is
    not text lists no assertion.

    Each cause is `{"kind", "key", "details"}`, and an assertion cause also has
    its `polarity`, `weight` and `rationale`. `details` is what this trial shows
    of it: the problems of an incomplete run; the records, amount and messages
    of a validity penalty; the detail and the selected ids of an assertion.
    """
    if not breakdown["complete"]:
        details = {"problems": list(breakdown["incomplete"])}
        return [(cause_id(INCOMPLETE, None), {"kind": INCOMPLETE, "key": None, "details": details})]
    causes: list[tuple[str, dict]] = []
    for penalty in sorted(breakdown["penalties"], key=lambda p: p["rule"]):
        if penalty["amount"] > 0:
            details = {key: penalty[key] for key in ("records", "amount", "messages")}
            rule = penalty["rule"]
            causes.append(
                (cause_id(VALIDITY, rule), {"kind": VALIDITY, "key": rule, "details": details})
            )
    for row in breakdown["assertions"]:
        cost = row["held"] is (row["polarity"] == "forbidden")
        weight = row.get("weight")
        if cost and refs.finite_number(weight) and weight > 0:
            cause = {
                "kind": ASSERTION,
                "key": row["id"],
                "polarity": row["polarity"],
                "weight": weight,
                "rationale": row.get("rationale", ""),
                "details": {"detail": row.get("detail", ""), "selected": row.get("selected", {})},
            }
            causes.append((cause_id(ASSERTION, row["id"]), cause))
    return causes


def task_summary(values: list[float | None]) -> dict:
    """-> a task's numbers from its trials' values, None for a trial with no score.

    `mean` is over the scored trials, rounded to 6 places, or None when none is
    scored. `pass_k` is true only when there is a trial, every trial is scored,
    and every value is 1.0.
    """
    scored = [value for value in values if value is not None]
    return {
        "scored": len(scored),
        "unscored": len(values) - len(scored),
        "mean": round(sum(scored) / len(scored), 6) if scored else None,
        "pass_k": bool(values) and len(scored) == len(values) and all(v == 1.0 for v in scored),
    }


# -- what the report records it scored with --------------------------------------------
def judge_digests(run: RunPaths) -> dict[str, str]:
    """-> {name: sha256} for each file of 06-dataset/judge/, by its path there.

    The listing is check_dataset's (refs.dataset_files): a __pycache__ and a
    .DS_Store are not judge files.
    """
    prefix = f"{run.dataset_judge_dir.name}/"
    digests: dict[str, str] = {}
    for rel in refs.dataset_files(run):
        if rel.startswith(prefix):
            digest = refs.current_sha256(run.dataset_dir / rel, f"06-dataset/{rel}")
            if digest is not None:
                digests[rel.removeprefix(prefix)] = digest
    return digests


def pack_digest(run: RunPaths) -> str:
    """-> the run's pack digest: the sha256 of the canonical bytes of the manifest's pack.files.

    The manifest records each pack file's sha256 and no digest of the whole
    pack, so this is one. A manifest that records no pack is a UsageError.
    """
    pack = read_manifest(run).get("pack")
    files = pack.get("files") if isinstance(pack, dict) else None
    if not isinstance(files, dict):
        raise UsageError(f"{run.manifest} records no target pack files, so it has no pack digest")
    return _sha256(canonical_bytes(files))


# -- the failure list ----------------------------------------------------------------
def render_failures(report: dict) -> str:
    """-> 07-failures.md for the report 07-trials.json holds: each task, its trials and causes.

    The same text for the same report, whatever the order of an object's keys,
    so check-refs can hold the file to it.
    """
    lines = [
        "# Failure list",
        "",
        f"Run {report['run_id']}. Written by rubrica smoke from 07-trials.json. Do not edit it.",
    ]
    for task in report["tasks"]:
        lines += ["", f"## {task['scenario_id']}", ""]
        trials = task["trials"]
        if not trials:
            lines.append(NO_TRIAL)
            continue
        n = len(trials)
        lines += [
            f"{n} trial(s): {task['scored']} scored, {task['unscored']} not scored. Mean "
            f"{_number(task['mean'])}. pass^{n}: {'yes' if task['pass_k'] else 'no'}.",
            "",
            "| Trial | Exit code | Score |",
            "| --- | --- | --- |",
        ]
        for trial in trials:
            exit_code = "none" if trial["exit_code"] is None else str(trial["exit_code"])
            score = (
                f"not scored: {trial['error']}"
                if trial["value"] is None
                else _number(trial["value"])
            )
            lines.append(f"| {trial['trial_id']} | {exit_code} | {_cell(score)} |")
        # Said only of a task with a scored trial: with none, no trial is 1.
        if not task["causes"] and task["scored"]:
            lines += ["", NO_CAUSE]
        for cause in task["causes"]:
            named = ", ".join(entry["trial_id"] for entry in cause["trials"])
            lines += ["", f"### {cause['id']}", "", f"{_kind_line(cause)}. Trials: {named}."]
            if cause["kind"] == ASSERTION and cause["rationale"]:
                lines.append(_one_line(cause["rationale"]))
            lines.append("")
            lines += [
                f"- {entry['trial_id']}: {_one_line(_details(cause['kind'], entry))}"
                for entry in cause["trials"]
            ]
    return "\n".join(lines) + "\n"


def _kind_line(cause: dict) -> str:
    if cause["kind"] == INCOMPLETE:
        return "Incomplete run"
    if cause["kind"] == VALIDITY:
        return f"Validity penalty for the rule {cause['key']}"
    weight = _number(cause["weight"])
    if cause["polarity"] == "required":
        return f"Required assertion that did not hold, weight {weight}"
    return f"Forbidden assertion that held, weight {weight}"


def _details(kind: str, entry: dict) -> str:
    """-> what one trial shows of a cause. Selector keys are sorted: their order does not matter."""
    if kind == INCOMPLETE:
        return "; ".join(entry["problems"])
    if kind == VALIDITY:
        records = _ids(entry["records"])
        messages = "; ".join(entry["messages"])
        return f"records {records}, amount {_number(entry['amount'])}: {messages}"
    selected = entry["selected"]
    return "; ".join(
        [entry["detail"], *(f"selected {key}: {_ids(selected[key])}" for key in sorted(selected))]
    )


def _ids(ids: list[str]) -> str:
    return ", ".join(ids) or "none"


def _number(value: float | None) -> str:
    return "none" if value is None else format(value, "g")


def _cell(text: str) -> str:
    """-> `text` for a cell of a Markdown table, with each `|` escaped."""
    return text.replace("|", "\\|")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _one_line(text: str) -> str:
    """-> `text` with each run of white space as one space: one finding is one line."""
    return " ".join(text.split())
