"""Trigger watcher: find the newest failed workflow run, or stand down.

One-shot mode is the Friday spine: one check, one answer. The polling
watcher (check every N minutes, keep a seen-list) lands on Saturday.
"""

from __future__ import annotations

from .github_client import GitHubClient


class WatchResult:
    """What one check found."""

    def __init__(
        self,
        failed_run: dict | None,
        runs_seen: int,
        earlier_failures: list[dict],
    ) -> None:
        self.failed_run = failed_run
        self.runs_seen = runs_seen
        self.earlier_failures = earlier_failures

    @property
    def found_failure(self) -> bool:
        return self.failed_run is not None


def check_once(client: GitHubClient, limit: int = 10) -> WatchResult:
    """List recent completed runs and return the newest failure, if any.

    Runs that are still in progress, cancelled, or skipped are not
    failures. A failure that is not a failure (e.g. a cancelled run
    recorded as failed by a flaky reporter) is the caller's problem to
    check against the logs; the watcher only reports what the API says.
    """
    runs = client.list_workflow_runs(limit=limit)
    completed = [r for r in runs if r.get("status") == "completed"]
    failures = [r for r in completed if r.get("conclusion") == "failure"]
    failed_run = failures[0] if failures else None
    earlier = failures[1:] if failed_run else failures
    return WatchResult(
        failed_run=failed_run,
        runs_seen=len(completed),
        earlier_failures=earlier,
    )
