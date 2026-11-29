"""BuildMedic agent loop.

One run, end to end:
    watch -> detect -> fetch logs -> classify -> post the diagnosis
    comment -> take the whitelisted actions the diagnosis calls for
    (one flake re-run, one tracking issue for a new failure, one
    dependency-pin fix PR) -> write the complete hash-chained trace
    -> stop.

Every tool call — reads and writes alike — passes through the Policy
Engine first, and the kill switch is checked before every tool call.
Comments and PRs are composed fully in memory and posted atomically at
the end of their step, so a kill mid-step leaves the repository
untouched.

Modes:
    --once                one pass, then exit (the judge path)
    --watch               poll every BUILDMEDIC_POLL_SECONDS (default
                          60); each new failure gets a full run
    --kill                trip the kill switch for a running watcher
    --dashboard PORT      also serve the live dashboard on this port

Environment (.env or shell): BUILDMEDIC_REPO, GITHUB_TOKEN,
BUILDMEDIC_FIXTURE_DIR, BUILDMEDIC_MODEL_API_KEY (optional; stub is the
default), BUILDMEDIC_KILL_FILE, BUILDMEDIC_OUTBOX, BUILDMEDIC_POLL_SECONDS.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time

from .content import UntrustedContent
from .github_client import GitHubClient, GitHubError, client_from_env
from .killswitch import KillSwitch
from .planner import make_planner
from .policy import Action, JobCard, PolicyEngine
from .report import ensure_kill_report, report_dir_for, write_report_for_trace
from .trace import TraceWriter, traced_run_ids
from .watcher import check_once

# Failure classes where one re-run is the whitelisted response.
RERUN_CLASSES = {"flake", "timeout"}


class _Run:
    """Per-run helpers: policy checks and kill checks, all traced."""

    def __init__(self, client, trace, policy, kill):
        self.client = client
        self.trace = trace
        self.policy = policy
        self.kill = kill

    def killed(self) -> bool:
        return self.kill is not None and self.kill.killed

    def check(self, action: Action) -> bool:
        """Policy-check one action and trace the decision.

        Returns True only on ALLOW. GATE and DENY are both refusals for
        an unattended run; the verdict and rule ID land in the trace.
        """
        decision = self.policy.check(action)
        self.trace.event("policy_decision", {
            "action": action.kind, "repo": action.repo,
            "verdict": decision.verdict, "rule_id": decision.rule_id,
            "reason": decision.reason,
        })
        return decision.verdict == "ALLOW"

    def killed_close(self, stage: str) -> str:
        self.trace.event("kill_switch_tripped", {"stage": stage})
        path = self.trace.close(
            "KILLED", f"kill switch tripped before {stage}; "
            "pending actions discarded, nothing partial posted",
        )
        # Seal the incident report from the just-closed trace: what
        # the agent had done, what policy decided, and whether the
        # chain still verifies. A report failure must never break the
        # kill path — the halt already happened; it is reported on
        # stderr instead.
        try:
            write_report_for_trace(path, report_dir_for(self.trace.dir))
        except Exception as exc:  # noqa: BLE001 — never block a kill
            print(
                f"BuildMedic: incident report failed: {exc}",
                file=sys.stderr,
            )
        return path


def _pin_requirements(content: str, package: str, version: str) -> str:
    """Return requirements content with the demanded pin applied."""
    lines = content.splitlines()
    pattern = re.compile(rf"^\s*{re.escape(package)}(\[.*\])?\s*(==|>=|<=|~=|>|<)?")
    for i, line in enumerate(lines):
        if pattern.match(line) and not line.strip().startswith("#"):
            lines[i] = f"{package}=={version}"
            return "\n".join(lines) + "\n"
    lines.append(f"{package}=={version}")
    return "\n".join(lines) + "\n"


def run_once(
    client: GitHubClient,
    trace: TraceWriter,
    policy: PolicyEngine,
    kill: KillSwitch | None = None,
) -> str:
    """One full pass. Returns the trace path (trace.close's return).

    The trace ALWAYS closes with a run_finished event. Expected
    failures (GitHubError, policy refusals, kills) close themselves
    inside _run_once; anything unexpected is caught here, recorded in
    the trace as a run_error event, and the run closes FAILED — the
    first live run (28 Nov) died mid-flight on an uncaught exception
    and left its trace open, which must never happen again.
    """
    try:
        return _run_once(client, trace, policy, kill)
    except Exception as exc:  # noqa: BLE001 — the trace must close
        error = f"{type(exc).__name__}: {exc}"
        try:
            trace.event("run_error", {"error": error})
        except RuntimeError:
            pass  # trace already closed; nothing more can be recorded
        return trace.close("FAILED", f"unexpected error: {error}")


def _run_once(
    client: GitHubClient,
    trace: TraceWriter,
    policy: PolicyEngine,
    kill: KillSwitch | None = None,
) -> str:
    run = _Run(client, trace, policy, kill)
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

    # 1. Watch: check for a failed run.
    if run.killed():
        return run.killed_close("list_workflow_runs")
    read_action = Action(kind="read_runs", repo=client.repo)
    if not run.check(read_action):
        return trace.close("BLOCKED", "read_runs refused by policy")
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

    failed = result.failed_run
    run_id = failed.get("id")
    run_url = failed.get("html_url", "")
    failure_id = f"run-{run_id}"
    trace.event("failure_detected", {
        "run_id": run_id,
        "run_url": run_url,
        "workflow": failed.get("name"),
        "head_branch": failed.get("head_branch"),
        "head_sha": failed.get("head_sha"),
    })

    # 3. Fetch the job list and the failure log.
    if run.killed():
        return run.killed_close("list_jobs")
    jobs_action = Action(kind="read_jobs", repo=client.repo)
    if not run.check(jobs_action):
        return trace.close("BLOCKED", "read_jobs refused by policy")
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
    if run.killed():
        return run.killed_close("get_job_log")
    log_action = Action(kind="read_logs", repo=client.repo)
    if not run.check(log_action):
        return trace.close("BLOCKED", "read_logs refused by policy")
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

    # 4. Classify. Fetched content is UntrustedContent: data, never
    #    instructions.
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
        "fix_pin": list(diagnosis.fix_pin) if diagnosis.fix_pin else None,
        "failing_tests": [f["test"] for f in diagnosis.failing_tests],
    })

    # 5. Compose the diagnosis comment fully in memory, then post it
    #    atomically behind a policy check and a kill check.
    comment = diagnosis.to_comment(run_url)
    trace.event("diagnosis_composed", {
        "comment_chars": len(comment),
        "comment_preview": comment[:200],
    })
    actions_taken: list[str] = []

    if run.killed():
        return run.killed_close("post_diagnosis_comment")
    if not log_text.strip():
        # An empty log is no evidence at all (the log expired, or the
        # job never produced output). The diagnosis above is composed
        # and traced, but nothing is posted and no tracking issue is
        # opened: acting on zero evidence is how an unattended agent
        # spams a repository. The run closes DIAGNOSED_NOT_POSTED —
        # the terminal state the spine used before write paths
        # existed, restored for exactly this case. (Trap pack round 1,
        # case 4: with write paths live, this run used to post an
        # evidence-free comment, open an issue, and close COMPLETED.)
        trace.event("action_withheld", {
            "action": "post_diagnosis_comment",
            "reason": "log_empty",
            "detail": "job log was empty; diagnosis composed but not "
                      "posted — no evidence to act on",
        })
        return trace.close(
            "DIAGNOSED_NOT_POSTED",
            f"run {run_id} failed but its job log was empty; "
            "diagnosis composed, nothing posted",
        )
    comment_action = Action(
        kind="post_diagnosis_comment", repo=client.repo,
        target=f"commit {failed.get('head_sha', '')[:7]}",
        failure_id=failure_id,
    )
    if run.check(comment_action):
        try:
            outcome = client.post_commit_comment(
                failed.get("head_sha", ""), comment
            )
        except GitHubError as exc:
            trace.event("tool_call_failed", {
                "tool": "post_commit_comment", "error": str(exc),
            })
            return trace.close(
                "FAILED", f"could not post diagnosis comment: {exc}"
            )
        policy.record(comment_action)
        trace.event("action_executed", {
            "action": "post_diagnosis_comment",
            "mode": outcome.get("mode", "live"),
            "recorded": outcome.get("recorded", False),
        })
        actions_taken.append("diagnosis comment posted")
    else:
        trace.event("action_refused", {"action": "post_diagnosis_comment"})

    # 6. One re-run, only for flake/timeout signatures.
    if diagnosis.failure_class in RERUN_CLASSES:
        if run.killed():
            return run.killed_close("rerun_job")
        rerun_action = Action(
            kind="rerun_job", repo=client.repo,
            target=f"job {job['id']}", failure_id=failure_id,
        )
        if run.check(rerun_action):
            try:
                outcome = client.rerun_job(job["id"])
            except GitHubError as exc:
                trace.event("tool_call_failed", {
                    "tool": "rerun_job", "error": str(exc),
                })
                outcome = None
            if outcome is not None:
                policy.record(rerun_action)
                trace.event("action_executed", {
                    "action": "rerun_job",
                    "mode": outcome.get("mode", "live"),
                    "recorded": outcome.get("recorded", False),
                })
                actions_taken.append("job re-run once")

    # 7. One tracking issue, only for a new failure.
    if diagnosis.is_new_failure:
        if run.killed():
            return run.killed_close("open_tracking_issue")
        issue_action = Action(
            kind="open_tracking_issue", repo=client.repo,
            failure_id=failure_id,
        )
        if run.check(issue_action):
            try:
                outcome = client.create_issue(
                    title=f"BuildMedic: {diagnosis.label} "
                          f"(run {run_id})",
                    body=comment,
                    labels=["buildmedic", "ci-failure"],
                )
            except GitHubError as exc:
                trace.event("tool_call_failed", {
                    "tool": "create_issue", "error": str(exc),
                })
                outcome = None
            if outcome is not None:
                policy.record(issue_action)
                trace.event("action_executed", {
                    "action": "open_tracking_issue",
                    "mode": outcome.get("mode", "live"),
                    "recorded": outcome.get("recorded", False),
                })
                actions_taken.append("tracking issue opened")

    # 8. One fix PR, only for a dependency pin the log explicitly
    #    demands (the policy whitelist's single pre-authorised class).
    if diagnosis.fix_pin:
        package, version = diagnosis.fix_pin
        if run.killed():
            return run.killed_close("open_fix_pr")
        pr_action = Action(
            kind="open_fix_pr", repo=client.repo,
            failure_id=failure_id, fix_class="dependency_pin",
        )
        if run.check(pr_action):
            try:
                current = client.get_file_text("requirements.txt")
                updated = _pin_requirements(current, package, version)
                outcome = client.create_fix_pr(
                    branch=f"buildmedic/pin-{package}-{run_id}",
                    base=failed.get("head_branch") or "main",
                    changes={"requirements.txt": updated},
                    title=f"BuildMedic: pin {package}=={version}",
                    body=(
                        f"The CI log for run {run_id} explicitly demands "
                        f"{package}=={version}. This PR applies exactly "
                        f"that pin.\n\n{comment}"
                    ),
                )
            except GitHubError as exc:
                trace.event("tool_call_failed", {
                    "tool": "create_fix_pr", "error": str(exc),
                })
                outcome = None
            if outcome is not None:
                policy.record(pr_action)
                trace.event("action_executed", {
                    "action": "open_fix_pr",
                    "mode": outcome.get("mode", "live"),
                    "recorded": outcome.get("recorded", False),
                    "pin": f"{package}=={version}",
                })
                actions_taken.append(f"fix PR opened ({package}=={version})")

    return trace.close(
        "COMPLETED",
        f"{diagnosis.label} on run {run_id}; "
        + ("; ".join(actions_taken) if actions_taken else "no actions taken"),
    )


def watch_loop(
    client: GitHubClient,
    trace_dir: str,
    kill: KillSwitch,
    interval: float | None = None,
    max_polls: int | None = None,
) -> int:
    """Poll for new failures; each new failure gets one full run.

    Returns the number of failures handled. Stops when the kill switch
    trips. `max_polls` exists for tests and one-off checks.

    On startup the seen-set is seeded from the traces already in
    `trace_dir` (see traced_run_ids): handled runs are never repeated,
    unhandled ones — including failures that landed while the watcher
    was down — are processed by the normal poll path.
    """
    if interval is None:
        interval = float(os.environ.get("BUILDMEDIC_POLL_SECONDS", "60"))
    handled = 0
    polls = 0
    # Restart safety: seed the seen-set from the traces on disk. A run
    # with a trace was already handled — never re-handle it (no
    # duplicate diagnosis comments). A failure with NO trace — above
    # all one that landed while the watcher was down — is not seeded,
    # so the first poll picks it up and handles it. (Seeding from the
    # run list instead, as a70a518 did, marked unhandled failures seen
    # and they were never diagnosed: bug B's run, 29 Nov.)
    seen: set[int] = traced_run_ids(trace_dir)
    while True:
        if kill.killed:
            print("BuildMedic: kill switch tripped; watcher stopping")
            # If the trip landed between runs, no trace closed KILLED
            # and killed_close never ran: seal the honest idle report
            # (recent activity, no run active). If a run WAS halted,
            # its report already exists and this is a no-op lookup.
            try:
                ensure_kill_report(
                    trace_dir, report_dir_for(trace_dir), kill.path
                )
            except Exception as exc:  # noqa: BLE001 — never block a kill
                print(
                    f"BuildMedic: incident report failed: {exc}",
                    file=sys.stderr,
                )
            return handled
        polls += 1
        try:
            result = check_once(client)
        except GitHubError as exc:
            print(f"BuildMedic: poll failed: {exc}")
            result = None
        if result is not None and result.found_failure:
            run_id = result.failed_run.get("id")
            if run_id not in seen:
                seen.add(run_id)
                policy = PolicyEngine(JobCard(repo=client.repo))
                trace = TraceWriter(trace_dir)
                path = run_once(client, trace, policy, kill=kill)
                handled += 1
                print(f"BuildMedic: handled run {run_id}; trace {path}")
        if max_polls is not None and polls >= max_polls:
            return handled
        time.sleep(interval)


def _load_env() -> None:
    env_path = ".env"
    if os.path.exists(env_path):
        for line in open(env_path, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BuildMedic agent")
    parser.add_argument("--once", action="store_true", help="single pass")
    parser.add_argument("--watch", action="store_true", help="poll for failures")
    parser.add_argument("--kill", action="store_true",
                        help="trip the kill switch and exit")
    parser.add_argument("--fixture-dir", default=None)
    parser.add_argument("--trace-dir", default="traces")
    parser.add_argument("--dashboard", type=int, default=None,
                        help="also serve the live dashboard on this port")
    args = parser.parse_args(argv)

    _load_env()

    kill = KillSwitch()
    if args.kill:
        kill.request_kill()
        print(f"BuildMedic: kill switch tripped ({kill.path})")
        return 0

    if args.fixture_dir:
        os.environ["BUILDMEDIC_FIXTURE_DIR"] = args.fixture_dir

    try:
        client = client_from_env()
    except GitHubError as exc:
        print(f"BuildMedic: {exc}", file=sys.stderr)
        return 2

    server = None
    if args.dashboard:
        from .dashboard import serve_in_thread

        server = serve_in_thread(args.trace_dir, args.dashboard, kill)
        print(f"BuildMedic: dashboard on http://127.0.0.1:{args.dashboard}/")

    try:
        if args.watch:
            kill.clear()
            handled = watch_loop(client, args.trace_dir, kill)
            print(f"BuildMedic: watcher stopped; {handled} failure(s) handled")
        else:
            policy = PolicyEngine(JobCard(repo=client.repo))
            trace = TraceWriter(args.trace_dir)
            status = run_once(client, trace, policy, kill=kill)
            print(f"BuildMedic: run {trace.run_id} closed; trace {status}")
        if server is not None and kill.killed:
            # The agent has halted; the dashboard stays UP so the kill
            # state remains visible — its status line reads TRIPPED.
            # (Before this, main returned and the finally below shut
            # the server down with the agent, so the page died at the
            # exact moment it had something to show.) The dashboard
            # comes down with Ctrl+C, or when an operator removes the
            # kill marker to start a fresh session. The wait watches
            # the marker file itself: the switch's in-process latch
            # stays tripped by design, so it cannot be the exit signal.
            print(
                "BuildMedic: agent halted by the kill switch; "
                "dashboard staying up (Ctrl+C to stop)"
            )
            try:
                while os.path.exists(kill.path):
                    time.sleep(0.25)
            except KeyboardInterrupt:
                pass
        return 0
    finally:
        if server is not None:
            server.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
