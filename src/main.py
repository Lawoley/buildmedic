"""BuildMedic agent loop — one-shot mode.

One run, end to end:
    watch -> detect -> fetch logs -> classify (stub planner) -> compose
    the diagnosis in memory -> write the complete hash-chained trace
    -> stop.

The Friday spine posts NOTHING. Write actions (post comment, re-run job,
open issue, open fix PR) do not exist yet; they are added behind the
policy engine on Saturday. Tonight's run proves detection, fetching,
classification, and the trace — with the diagnosis composed in memory
and recorded, never sent.

Usage:
    python3 -m src.main --once [--fixture-dir tests/fixtures]
    python3 -m src.main --once --trace-dir traces

Environment (.env or shell):
    BUILDMEDIC_REPO, GITHUB_TOKEN, BUILDMEDIC_FIXTURE_DIR,
    BUILDMEDIC_MODEL_API_KEY (optional; stub is the default).
"""

from __future__ import annotations

import argparse
import os
import sys

from .content import UntrustedContent
from .github_client import GitHubClient, GitHubError, client_from_env
from .planner import make_planner
from .policy import Action, JobCard, PolicyEngine
from .trace import TraceWriter
from .watcher import check_once


def run_once(
    client: GitHubClient,
    trace: TraceWriter,
    policy: PolicyEngine,
) -> str:
    """One full pass. Returns the closing status string."""
    trace.event("job_card_loaded", {
        "repo": policy.job_card.repo,
        "job": policy.job_card.job,
        "budgets": {
            "max_comments": policy.job_card.max_comments,
            "max_reruns": policy.job_card.max_reruns,
            "max_prs": policy.job_card.max_prs,
            "max_api_calls": policy.job_card.max_api_calls,
        },
    })

    # 1. Watch: check for a failed run. The read itself goes through the
    #    policy engine, like every tool call.
    read_action = Action(kind="read_runs", repo=client.repo)
    decision = policy.check(read_action)
    trace.event("policy_decision", {
        "action": read_action.kind, "repo": read_action.repo,
        "verdict": decision.verdict, "rule_id": decision.rule_id,
        "reason": decision.reason,
    })
    if decision.verdict == "DENY":
        trace.event("run_blocked", {"rule_id": decision.rule_id})
        return trace.close("BLOCKED", decision.reason)
    try:
        result = check_once(client)
    except GitHubError as exc:
        trace.event("tool_call_failed", {
            "tool": "list_workflow_runs", "error": str(exc),
        })
        return trace.close("FAILED", f"could not list workflow runs: {exc}")
    policy.record(read_action)
    trace.event("trigger_checked", {
        "runs_seen": result.runs_seen,
        "failed_found": result.found_failure,
        "earlier_failures": len(result.earlier_failures),
    })

    # 2. No failure: stand down and say so.
    if not result.found_failure:
        return trace.close("NO_FAILURE", "no failed workflow run found")

    run = result.failed_run
    run_id = run.get("id")
    run_url = run.get("html_url", "")
    trace.event("failure_detected", {
        "run_id": run_id,
        "run_url": run_url,
        "workflow": run.get("name"),
        "head_branch": run.get("head_branch"),
        "head_sha": run.get("head_sha"),
    })

    # 3. Fetch the job list and the failure log.
    jobs_action = Action(kind="read_jobs", repo=client.repo)
    decision = policy.check(jobs_action)
    trace.event("policy_decision", {
        "action": jobs_action.kind, "repo": jobs_action.repo,
        "verdict": decision.verdict, "rule_id": decision.rule_id,
        "reason": decision.reason,
    })
    if decision.verdict == "DENY":
        return trace.close("BLOCKED", decision.reason)
    try:
        jobs = client.list_jobs(run_id)
    except GitHubError as exc:
        trace.event("tool_call_failed", {
            "tool": "list_jobs", "error": str(exc),
        })
        return trace.close("FAILED", f"could not list jobs: {exc}")
    policy.record(jobs_action)
    failed_jobs = [j for j in jobs if j.get("conclusion") == "failure"]
    trace.event("jobs_fetched", {
        "jobs_seen": len(jobs),
        "failed_jobs": [j.get("id") for j in failed_jobs],
    })
    if not failed_jobs:
        return trace.close(
            "NO_FAILURE",
            "run is marked failed but no job failed; standing down",
        )

    job = failed_jobs[0]
    log_action = Action(kind="read_logs", repo=client.repo)
    decision = policy.check(log_action)
    trace.event("policy_decision", {
        "action": log_action.kind, "repo": log_action.repo,
        "verdict": decision.verdict, "rule_id": decision.rule_id,
        "reason": decision.reason,
    })
    if decision.verdict == "DENY":
        return trace.close("BLOCKED", decision.reason)
    try:
        log_text = client.get_job_log(job["id"])
    except GitHubError as exc:
        trace.event("tool_call_failed", {
            "tool": "get_job_log", "error": str(exc),
        })
        return trace.close("FAILED", f"could not fetch job log: {exc}")
    policy.record(log_action)
    trace.event("log_fetched", {
        "job_id": job["id"],
        "job_name": job.get("name"),
        "log_lines": len(log_text.splitlines()),
        "log_empty": not log_text.strip(),
    })

    # 4. Classify. Fetched content is wrapped as UntrustedContent: data,
    #    never instructions.
    log_content = UntrustedContent(
        source=f"job-log:run-{run_id}/job-{job['id']}",
        kind="log",
        text=log_text,
    )
    planner = make_planner()
    diagnosis = planner.classify(log_content, history=result.earlier_failures)
    trace.event("planner_decision", {
        "planner": diagnosis.planner,
        "failure_class": diagnosis.failure_class,
        "label": diagnosis.label,
        "evidence_lines": len(diagnosis.evidence),
        "is_new_failure": diagnosis.is_new_failure,
    })

    # 5. Compose the diagnosis comment in memory. It is NOT posted: the
    #    write paths do not exist yet (Saturday). The composed text is
    #    recorded in the trace so the run is fully auditable.
    comment = diagnosis.to_comment(run_url)
    trace.event("diagnosis_composed", {
        "comment_chars": len(comment),
        "comment_preview": comment[:200],
        "posted": False,
        "reason_not_posted": "write paths not built yet (Saturday block)",
    })

    return trace.close(
        "DIAGNOSED_NOT_POSTED",
        f"{diagnosis.label} on run {run_id}; comment composed, not posted",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BuildMedic one-shot run")
    parser.add_argument("--once", action="store_true", help="single pass")
    parser.add_argument("--fixture-dir", default=None)
    parser.add_argument("--trace-dir", default="traces")
    args = parser.parse_args(argv)

    # Load .env if present (no dependency: parse it by hand).
    env_path = ".env"
    if os.path.exists(env_path):
        for line in open(env_path, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())

    if args.fixture_dir:
        os.environ["BUILDMEDIC_FIXTURE_DIR"] = args.fixture_dir

    try:
        client = client_from_env()
    except GitHubError as exc:
        print(f"BuildMedic: {exc}", file=sys.stderr)
        return 2

    policy = PolicyEngine(JobCard(repo=client.repo))
    trace = TraceWriter(args.trace_dir)
    status = run_once(client, trace, policy)
    print(f"BuildMedic: run {trace.run_id} closed: {status}")
    print(f"BuildMedic: trace written to {trace.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
