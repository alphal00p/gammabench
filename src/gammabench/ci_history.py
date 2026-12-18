"""Offline chained paired index for CI discovery candidates.

Each CI discovery run retains a same-runner paired ratio (candidate / baseline)
between the measured baseline commit and the candidate commit. When consecutive
qualified runs of one workload form a contiguous commit chain under an unchanged
measurement boundary, the product of those stored ratios is a chained index
relative to the segment's first baseline commit (the anchor). Runner hardware
cancels inside each paired ratio, so host changes do not split a segment; the
measured repository's own build inputs are the software change under test.

This projection only multiplies retained ratio medians. It never reads samples,
pools runs, or rewrites analyses, snapshots or reports. Proposed PR captures are
kept out of main segments.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import re

COMMIT = re.compile(r"^[0-9a-fA-F]{40}$")

BREAK_FIRST = None
BREAK_PREVIOUS = "Previous run unavailable or unqualified"
BREAK_INTERVENING = "Intervening CI run missing this workload"
BREAK_COMMIT_GAP = "Commit chain gap"
BREAK_REPEATED = "Non-contiguous or repeated run"

# Measurement-boundary components, in reporting order, with their labels.
BOUNDARY = (
    ("workload", "workload"),
    ("corpus", "corpus"),
    ("config", "config"),
    ("contract", "contract or scope"),
    ("environment", "measurement environment"),
    ("fixed_tools", "fixed tools"),
)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _commit(value):
    return isinstance(value, str) and COMMIT.fullmatch(value) is not None


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _time(value):
    try:
        timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return timestamp.astimezone(timezone.utc) if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)


def _default(kind="unavailable", anchor=None):
    return {"chainIndex": None, "chainAnchor": anchor, "chainSegment": None,
            "chainLength": None, "chainBreak": None, "comparisonKind": kind}


def complete(item, snapshot):
    """Mirror ``history-complete`` in ``assets/history.typ``."""
    schedule = snapshot.get("schedule") or {}
    expected = (schedule.get("task_repeats") or {}).get(item.get("task"), schedule.get("repeats"))
    rounds = [sample.get("repeat") for sample in item.get("samples") or []]
    statuses = item.get("statuses") or {}
    valid = (isinstance(item.get("count"), int) and item["count"] > 0
             and all(_finite(item.get(key)) for key in ("median", "minimum", "maximum"))
             and item.get("missing_values") == 0
             and all(status == "completed" for status in statuses)
             and len(rounds) == len({_canonical(value) for value in rounds}))
    if isinstance(expected, int) and not isinstance(expected, bool):
        valid = valid and all(isinstance(value, int) for value in rounds) and sorted(rounds) == list(range(expected))
    return valid


def _qualified(item, snapshot):
    return complete(item, snapshot) and item.get("validation_status") == "passed"


def _gate(snapshot):
    gate = (snapshot.get("provenance") or {}).get("ci_gate")
    return gate if isinstance(gate, dict) else None


def _ci(snapshot):
    ci = (snapshot.get("provenance") or {}).get("ci")
    return ci if isinstance(ci, dict) else {}


def _run_identity(ci):
    run_id, attempt = ci.get("run_id"), ci.get("run_attempt")
    if run_id is None or attempt is None or isinstance(run_id, bool) or isinstance(attempt, bool):
        return None
    return run_id, attempt


def _sortable(value):
    numeric = isinstance(value, int) and not isinstance(value, bool)
    return (0, value, "") if numeric else (1, 0, str(value))


def _descending(previous, current):
    """GitHub run IDs increase with creation; a later capture with a smaller ID is out of order."""
    return (isinstance(previous, int) and isinstance(current, int)
            and not isinstance(previous, bool) and not isinstance(current, bool) and current < previous)


def _repository(ci, item=None):
    history = (item or {}).get("history")
    if isinstance(history, dict) and isinstance(history.get("repository"), str) and history["repository"]:
        return history["repository"]
    if isinstance(ci.get("repository_url"), str) and ci["repository_url"]:
        return ci["repository_url"]
    if isinstance(ci.get("repository"), str) and ci["repository"]:
        return "https://github.com/" + ci["repository"]
    return ""


def _implementation(item):
    implementation = item.get("implementation") or {}
    return implementation.get("tool_id", item.get("engine", "")), implementation.get("way_id", "")


def _paired_ratio(item, analysis, series, snapshot):
    """The unique comparable same-snapshot baseline pairing ratio, if qualified."""
    paired = [pair for pair in analysis.get("comparisons", [])
              if pair.get("candidate") == item["id"] and pair.get("status") == "comparable"
              and (other := series.get(pair.get("baseline"))) is not None
              and other.get("snapshot_id") == item.get("snapshot_id") and other.get("variant") == "baseline"]
    if len(paired) != 1:
        return None
    pair = paired[0]
    if not _qualified(series[pair["baseline"]], snapshot):
        return None
    ratio = (pair.get("ratio") or {}).get("median")
    return float(ratio) if _finite(ratio) and ratio > 0 else None


def _boundary(item, snapshot, gate):
    receipt = (item.get("history") or {}).get("context") or {}
    candidate = (gate.get("identity") or {}).get("candidate") or {}
    contract = (snapshot.get("contracts") or {}).get(item.get("contract"), receipt.get("contract"))
    return {
        "workload": _canonical(item.get("workload")),
        "corpus": _canonical(candidate.get("corpus_sha256")),
        "config": _canonical(candidate.get("config_sha256")),
        "contract": _canonical([item.get("contract"), contract, item.get("scope"), item.get("unit"),
                                item.get("direction"), item.get("metric")]),
        "environment": _canonical(receipt.get("environment")),
        "fixed_tools": _canonical(receipt.get("fixed_tools")),
    }


def boundary_reason(previous, current):
    """A concise reason naming every measurement-boundary component that changed."""
    changed = [label for key, label in BOUNDARY if previous[key] != current[key]]
    if not changed:
        return None
    text = changed[0] if len(changed) == 1 else ", ".join(changed[:-1]) + " and " + changed[-1]
    return text[0].upper() + text[1:] + " changed"


def _classify(item, snapshot):
    """Return (kind, baseline, candidate) for a CI discovery candidate, else None."""
    gate = _gate(snapshot)
    if gate is None or gate.get("phase") != "discovery" or item.get("variant") != "candidate":
        return None
    baseline = ((gate.get("identity") or {}).get("baseline") or {}).get("commit")
    candidate = (item.get("history") or {}).get("revision")
    if not (_commit(baseline) and _commit(candidate)):
        return "unavailable", baseline, candidate
    if baseline.lower() == candidate.lower():
        return "within-commit", baseline, candidate
    return "revision", baseline, candidate


def chain_projection(workspaces, *, proposed_snapshots=()):
    """Project ``{benchmark_id: {series_id: chain}}`` for every retained series.

    ``workspaces`` are catalog workspace projections (``id`` and ``analyses``).
    ``proposed_snapshots`` names PR preview captures, which never join or alter
    main segments and never count as repository runs.
    """
    proposed = set(proposed_snapshots)
    result = {}
    repo_runs = {}      # repository -> run_id -> earliest discovery capture time
    attempted = {}      # (benchmark_id, repository) -> run ids with a discovery capture
    groups = {}

    def is_proposed(snapshot):
        pr = _ci(snapshot).get("pr")
        return snapshot["id"] in proposed or (isinstance(pr, int) and not isinstance(pr, bool) and pr > 0)

    for workspace in workspaces:
        benchmark = workspace["id"]
        chains = result.setdefault(benchmark, {})
        for analysis in workspace["analyses"]:
            snapshots = {snapshot["id"]: snapshot for snapshot in analysis.get("snapshots", [])}
            series = {item["id"]: item for item in analysis.get("series", [])}
            for snapshot in snapshots.values():
                gate, ci = _gate(snapshot), _ci(snapshot)
                run = _run_identity(ci)
                when = _time(snapshot.get("created_at"))
                if gate is None or gate.get("phase") != "discovery" or run is None or when is None or is_proposed(snapshot):
                    continue
                repository = _repository(ci)
                runs = repo_runs.setdefault(repository, {})
                runs[run[0]] = min(when, runs.get(run[0], when))
                attempted.setdefault((benchmark, repository), set()).add(run[0])
            for item in series.values():
                snapshot = snapshots[item["snapshot_id"]]
                classified = _classify(item, snapshot)
                if classified is None:
                    chains[item["id"]] = _default()
                    continue
                kind, baseline, candidate = classified
                if kind == "within-commit":
                    chains[item["id"]] = _default("within-commit", baseline)
                    continue
                gate, ci = _gate(snapshot), _ci(snapshot)
                history = item.get("history") or {}
                run = _run_identity(ci)
                ratio = _paired_ratio(item, analysis, series, snapshot)
                eligible = (kind == "revision" and history.get("kind") == "ci-gate" and history.get("reason") == ""
                            and run is not None and _qualified(item, snapshot) and ratio is not None)
                if is_proposed(snapshot):
                    # Proposed captures keep their kind, but are never chained.
                    chains[item["id"]] = _default("revision", baseline) if eligible else _default()
                    continue
                chains[item["id"]] = _default()
                when = _time(snapshot.get("created_at"))
                if run is None or when is None:
                    continue
                tool, way = _implementation(item)
                key = (benchmark, item.get("case"), item.get("metric"), item.get("unit"), item.get("scope"),
                       item.get("direction"), item.get("contract"), tool, way, history.get("capture"),
                       _repository(ci, item))
                groups.setdefault(key, []).append({
                    "id": item["id"], "benchmark": benchmark, "when": when, "run": run,
                    "order": (when, _sortable(run[0]), _sortable(run[1]), snapshot["id"]),
                    "eligible": eligible, "ratio": ratio, "baseline": baseline, "candidate": candidate,
                    "boundary": _boundary(item, snapshot, gate) if eligible else None,
                })

    segments = {}
    for key in sorted(groups, key=_canonical):
        steps = sorted(groups[key], key=lambda step: step["order"])
        repository = key[-1]
        runs = repo_runs.get(repository, {})
        attempted_runs = attempted.get((key[0], repository), set())
        series_runs = {step["run"][0] for step in steps}
        prefix = f"{key[0]}:{key[1]}:{key[2]}"
        previous = None
        state = None
        chained = False
        for step in steps:
            if not step["eligible"]:
                previous, state = step, None
                continue
            reason = BREAK_FIRST
            if state is not None:
                start = (runs.get(previous["run"][0], previous["when"]), _sortable(previous["run"][0]))
                end = (runs.get(step["run"][0], step["when"]), _sortable(step["run"][0]))
                missing = [run for run, when in runs.items()
                           if run not in series_runs and start < (when, _sortable(run)) < end]
                if (step["run"][0] == previous["run"][0] or step["candidate"].lower() in state["seen"]
                        or _descending(previous["run"][0], step["run"][0])):
                    reason = BREAK_REPEATED
                elif any(run in attempted_runs for run in missing):
                    reason = BREAK_PREVIOUS
                elif missing:
                    reason = BREAK_INTERVENING
                elif (changed := boundary_reason(previous["boundary"], step["boundary"])) is not None:
                    reason = changed
                elif step["baseline"].lower() != previous["candidate"].lower():
                    reason = BREAK_COMMIT_GAP
            elif chained:
                # An earlier segment exists, but the preceding run did not qualify.
                reason = BREAK_PREVIOUS
            if state is not None and reason is None:
                state = {**state, "index": state["index"] * step["ratio"], "length": state["length"] + 1,
                         "seen": state["seen"] | {step["candidate"].lower()}}
            else:
                segments[prefix] = segments.get(prefix, 0) + 1
                state = {"index": step["ratio"], "anchor": step["baseline"],
                         "segment": f"{prefix}:seg-{segments[prefix]}", "length": 1,
                         "seen": {step["candidate"].lower()}}
            result[step["benchmark"]][step["id"]] = {
                "chainIndex": repr(state["index"]), "chainAnchor": state["anchor"],
                "chainSegment": state["segment"], "chainLength": state["length"],
                "chainBreak": reason, "comparisonKind": "revision"}
            previous, chained = step, True
    return result
