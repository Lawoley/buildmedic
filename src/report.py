"""Post-kill incident reports, generated from the hash-chained trace.

When the kill switch trips, the operator's first question is "what had
it done?" — and the answer must come from the audit trail, not from
anyone's memory. This module assembles that answer the way incident
tools (Datadog's generated postmortems) do: from the recorded events.

A report is *sealed*: it carries the trace chain's verification result
and head hash, plus a SHA-256 fingerprint of its own canonical body,
so a report that has been edited after the fact does not match its
seal.

Reports are written next to the traces they describe, in a sibling
``reports/`` directory (override with BUILDMEDIC_REPORT_DIR):

    incident-<trace-stem>.md / .json   a run halted by the kill switch
    incident-idle-<stamp>.md / .json   the switch tripped between runs

CLI:
    python3 -m src.report traces/run-....jsonl [--write]

prints the report for any past run; --write also persists it.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
from datetime import datetime, timezone

from .trace import verify_trace


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def report_dir_for(trace_dir: str) -> str:
    """Where reports live for a trace directory (sibling `reports/`)."""
    override = os.environ.get("BUILDMEDIC_REPORT_DIR")
    if override:
        return override
    parent = os.path.dirname(os.path.abspath(trace_dir))
    return os.path.join(parent, "reports")


def read_events(path: str) -> list[dict]:
    """Tolerant trace reader: a line mid-write is skipped, not fatal."""
    events = []
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return events
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            events.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return events


def _data(events: list[dict], kind: str) -> dict | None:
    for event in events:
        if event.get("event") == kind:
            return event.get("data") or {}
    return None


def _seal(body: dict) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# Keys that ride along on a loaded report but are not part of the
# sealed body: the seal itself, and the Markdown rendering that
# latest_report() attaches for display.
_UNSEALED_KEYS = {"seal", "markdown"}


def verify_seal(report: dict) -> bool:
    """Recompute a report's seal over its canonical body."""
    body = {k: v for k, v in report.items() if k not in _UNSEALED_KEYS}
    return report.get("seal") == _seal(body)


def build_report(
    events: list[dict],
    *,
    trace_path: str,
    scope: str,
    tripped_at: str | None = None,
    recent: list[dict] | None = None,
) -> dict:
    """Assemble the report body from trace events. Pure: no I/O beyond
    the chain verification of the trace file itself."""
    card = _data(events, "job_card_loaded") or {}
    failure = _data(events, "failure_detected") or {}
    decision = _data(events, "planner_decision")
    kill_event = None
    for event in events:
        if event.get("event") == "kill_switch_tripped":
            kill_event = event
    finished = _data(events, "run_finished") or {}

    decisions = [
        {
            "seq": e.get("seq"),
            "action": (e.get("data") or {}).get("action"),
            "verdict": (e.get("data") or {}).get("verdict"),
            "rule_id": (e.get("data") or {}).get("rule_id"),
            "reason": (e.get("data") or {}).get("reason"),
        }
        for e in events
        if e.get("event") == "policy_decision"
    ]
    executed = [
        {
            "action": (e.get("data") or {}).get("action"),
            "mode": (e.get("data") or {}).get("mode"),
        }
        for e in events
        if e.get("event") == "action_executed"
    ]
    withheld = [
        {
            "action": (e.get("data") or {}).get("action"),
            "reason": (e.get("data") or {}).get("reason"),
        }
        for e in events
        if e.get("event") == "action_withheld"
    ]
    refused = [
        (e.get("data") or {}).get("action")
        for e in events
        if e.get("event") == "action_refused"
    ]

    ok, message = verify_trace(trace_path)
    head_hash = events[-1].get("hash") if events else None

    if tripped_at is None and kill_event is not None:
        tripped_at = kill_event.get("ts")

    body: dict = {
        "kind": "idle" if scope == "idle" else "kill",
        "scope": scope,
        "generated_at": _utc_now(),
        "tripped_at": tripped_at,
        "stage": (kill_event.get("data") or {}).get("stage")
        if kill_event
        else None,
        "trace_file": os.path.basename(trace_path) if trace_path else None,
        "run": {
            "repo": card.get("repo"),
            "github_run_id": failure.get("run_id"),
            "workflow": failure.get("workflow"),
            "branch": failure.get("head_branch"),
            "sha": failure.get("head_sha"),
            "status": finished.get("status"),
        },
        "diagnosis": {
            "label": decision.get("label"),
            "failure_class": decision.get("failure_class"),
            "planner": decision.get("planner"),
            "failing_tests": decision.get("failing_tests") or [],
        }
        if decision
        else None,
        "actions_executed": executed,
        "actions_withheld": withheld,
        "actions_refused": refused,
        "policy_decisions": decisions,
        "counts": {
            "events": len(events),
            "decisions": len(decisions),
            "denials": sum(
                1 for d in decisions if d["verdict"] == "DENY"
            ),
            "gates": sum(1 for d in decisions if d["verdict"] == "GATE"),
            "actions": len(executed),
            "withheld": len(withheld) + len(refused),
        },
        "chain": {
            "ok": ok,
            "message": message,
            "head_hash": head_hash,
        },
        "recent_activity": recent or [],
    }
    body["seal"] = _seal(body)
    return body


def render_markdown(report: dict) -> str:
    run = report["run"]
    counts = report["counts"]
    lines = [
        "# BuildMedic incident report — kill switch tripped",
        "",
        f"Generated {report['generated_at']} · "
        f"report seal `{report['seal'][:16]}…`",
        "",
        "## Overview",
        "",
        f"- **Tripped at:** {report['tripped_at'] or 'unknown'}",
    ]
    if report["scope"] == "idle":
        lines.append(
            "- **Scope:** no run was active when the switch tripped; "
            "this report covers the session's recent activity."
        )
    else:
        lines.append(
            f"- **Interrupted stage:** {report['stage'] or '—'}"
        )
    lines += [
        f"- **Repository:** {run.get('repo') or '—'}",
        f"- **GitHub run:** #{run.get('github_run_id')} "
        f"({run.get('workflow') or '—'}, {run.get('branch') or '—'}, "
        f"`{(run.get('sha') or '')[:12]}`)",
        f"- **Run status:** {run.get('status') or '—'}",
    ]
    diagnosis = report["diagnosis"]
    if diagnosis:
        lines.append(
            f"- **Diagnosis:** {diagnosis['label']} "
            f"({diagnosis['failure_class']}, "
            f"{diagnosis['planner']} planner)"
        )
        if diagnosis["failing_tests"]:
            lines.append(
                "- **Failing tests:** "
                + ", ".join(f"`{t}`" for t in diagnosis["failing_tests"])
            )
    lines += ["", "## What the agent did", ""]
    if report["actions_executed"]:
        for action in report["actions_executed"]:
            lines.append(f"- ✓ {action['action']} ({action['mode']})")
    else:
        lines.append("- No actions were executed.")
    lines += ["", "## Policy decisions", ""]
    if report["policy_decisions"]:
        lines += [
            "| # | action | verdict | rule |",
            "|---|--------|---------|------|",
        ]
        for d in report["policy_decisions"]:
            lines.append(
                f"| {d['seq']} | {d['action']} | {d['verdict']} "
                f"| {d['rule_id']} |"
            )
    else:
        lines.append("No policy decisions were recorded.")
    if report["actions_withheld"] or report["actions_refused"]:
        lines += ["", "### Withheld or refused", ""]
        for item in report["actions_withheld"]:
            lines.append(
                f"- WITHHELD {item['action']} — {item['reason']}"
            )
        for action in report["actions_refused"]:
            lines.append(f"- REFUSED {action} — policy did not allow it")
    lines += [
        "",
        f"Decisions: {counts['decisions']} "
        f"({counts['denials']} denied, {counts['gates']} gated) · "
        f"actions executed: {counts['actions']} · "
        f"withheld: {counts['withheld']}",
    ]
    if report["recent_activity"]:
        lines += ["", "## Recent activity before the trip", ""]
        for item in report["recent_activity"]:
            lines.append(
                f"- `{item['trace_file']}` — run "
                f"#{item.get('run_id')}, status {item.get('status')}, "
                f"class {item.get('failure_class')}"
            )
    chain = report["chain"]
    lines += [
        "",
        "## Audit chain",
        "",
        f"- **Verification:** "
        f"{'INTACT' if chain['ok'] else 'BROKEN'} — {chain['message']}",
        f"- **Head hash:** `{chain['head_hash']}`",
        f"- **Trace file:** `{report['trace_file']}`",
        "",
        "---",
        f"Report seal (SHA-256 of the canonical report body): "
        f"`{report['seal']}`",
        "",
    ]
    return "\n".join(lines)


def write_report(report: dict, reports_dir: str, stem: str) -> tuple[str, str]:
    """Persist a report as Markdown + JSON. Returns (md_path, json_path)."""
    os.makedirs(reports_dir, exist_ok=True)
    md_path = os.path.join(reports_dir, stem + ".md")
    json_path = os.path.join(reports_dir, stem + ".json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(render_markdown(report))
    return md_path, json_path


def write_report_for_trace(trace_path: str, reports_dir: str) -> dict:
    """Build (or rebuild) the incident report for one trace file."""
    events = read_events(trace_path)
    finished = _data(events, "run_finished") or {}
    killed = finished.get("status") == "KILLED" or any(
        e.get("event") == "kill_switch_tripped" for e in events
    )
    scope = "halted_run" if killed else "past_run"
    report = build_report(events, trace_path=trace_path, scope=scope)
    stem = "incident-" + os.path.splitext(os.path.basename(trace_path))[0]
    write_report(report, reports_dir, stem)
    return report


def _summarise(path: str) -> dict:
    events = read_events(path)
    summary: dict = {
        "trace_file": os.path.basename(path),
        "run_id": None,
        "failure_class": None,
        "status": None,
    }
    for event in events:
        data = event.get("data") or {}
        if event.get("event") == "failure_detected":
            summary["run_id"] = data.get("run_id")
        elif event.get("event") == "planner_decision":
            summary["failure_class"] = data.get("failure_class")
        elif event.get("event") == "run_finished":
            summary["status"] = data.get("status")
    if summary["run_id"] is None and events:
        summary["run_id"] = events[0].get("run_id")
    return summary


def _trace_files(trace_dir: str) -> list[str]:
    return sorted(glob.glob(os.path.join(trace_dir, "run-*.jsonl")))


def _load(path: str) -> dict | None:
    """Load a report JSON, tolerating a concurrent writer: a partial
    read is a miss, not an error — the caller rebuilds instead."""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def ensure_kill_report(
    trace_dir: str, reports_dir: str, kill_path: str | None = None
) -> dict | None:
    """Guarantee a report exists for the current kill episode.

    If the newest trace closed KILLED, its report is the incident
    report (written by the kill path itself; rebuilt here if missing).
    Otherwise the trip landed between runs: an honest idle report is
    written, named from the kill marker's mtime so the agent loop and
    the dashboard cannot mint duplicates for the same trip.
    """
    files = _trace_files(trace_dir)
    if files:
        newest = files[-1]
        events = read_events(newest)
        finished = _data(events, "run_finished") or {}
        if finished.get("status") == "KILLED":
            stem = "incident-" + os.path.splitext(
                os.path.basename(newest)
            )[0]
            json_path = os.path.join(reports_dir, stem + ".json")
            existing = _load(json_path)
            if existing is not None:
                return existing
            return write_report_for_trace(newest, reports_dir)

    stamp = None
    tripped_at = None
    if kill_path and os.path.exists(kill_path):
        mtime = os.path.getmtime(kill_path)
        stamp = datetime.fromtimestamp(
            mtime, timezone.utc
        ).strftime("%Y%m%d-%H%M%S")
        tripped_at = datetime.fromtimestamp(
            mtime, timezone.utc
        ).isoformat(timespec="seconds")
    if stamp is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    stem = f"incident-idle-{stamp}"
    json_path = os.path.join(reports_dir, stem + ".json")
    existing = _load(json_path)
    if existing is not None:
        return existing
    recent = [_summarise(p) for p in files[-5:]][::-1] if files else []
    newest = files[-1] if files else ""
    events = read_events(newest) if newest else []
    report = build_report(
        events,
        trace_path=newest,
        scope="idle",
        tripped_at=tripped_at,
        recent=recent,
    )
    write_report(report, reports_dir, stem)
    return report


def latest_report(reports_dir: str) -> dict | None:
    """The newest incident report, with its Markdown attached."""
    files = sorted(
        glob.glob(os.path.join(reports_dir, "incident-*.json")),
        key=lambda p: os.path.getmtime(p),
    )
    if not files:
        return None
    try:
        with open(files[-1], encoding="utf-8") as fh:
            report = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None
    md_path = files[-1][: -len(".json")] + ".md"
    try:
        with open(md_path, encoding="utf-8") as fh:
            report["markdown"] = fh.read()
    except OSError:
        report["markdown"] = ""
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="BuildMedic incident report for a trace"
    )
    parser.add_argument("trace", help="path to a trace .jsonl file")
    parser.add_argument(
        "--write",
        action="store_true",
        help="also persist the report under the reports directory",
    )
    parser.add_argument("--reports-dir", default=None)
    args = parser.parse_args(argv)

    events = read_events(args.trace)
    finished = _data(events, "run_finished") or {}
    killed = finished.get("status") == "KILLED" or any(
        e.get("event") == "kill_switch_tripped" for e in events
    )
    report = build_report(
        events,
        trace_path=args.trace,
        scope="halted_run" if killed else "past_run",
    )
    if args.write:
        reports_dir = args.reports_dir or report_dir_for(
            os.path.dirname(args.trace) or "."
        )
        stem = "incident-" + os.path.splitext(
            os.path.basename(args.trace)
        )[0]
        md_path, _ = write_report(report, reports_dir, stem)
        print(f"report written: {md_path}")
    print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
