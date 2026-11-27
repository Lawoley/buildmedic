"""GitHub client: read paths for the Friday spine.

Live mode talks to the GitHub REST API with urllib (standard library).
Fixture mode reads recorded API responses from a local directory, so the
full loop runs with zero key and zero network — the judge demo path.

Behaviour on failure: retry once with backoff, then raise GitHubError.
The caller stops cleanly and records the failure in the trace; the agent
never carries on confidently after a failed read.

Write paths (post comment, re-run job, open issue, open PR) are added
behind the policy engine on Saturday. They do not exist yet, and the
Friday run posts nothing.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

API_BASE = "https://api.github.com"
TIMEOUT_SECONDS = 15
RETRY_BACKOFF_SECONDS = 2


class GitHubError(Exception):
    """A GitHub read failed after the one retry."""


class GitHubClient:
    """Read-only GitHub client for one pinned repository."""

    def __init__(
        self,
        repo: str,
        token: str | None = None,
        fixture_dir: str | None = None,
    ) -> None:
        self.repo = repo
        self.token = token
        self.fixture_dir = fixture_dir

    # -- public read paths -------------------------------------------------

    def list_workflow_runs(self, limit: int = 10) -> list[dict]:
        """Recent completed workflow runs, newest first."""
        if self.fixture_dir:
            return self._read_fixture("workflow_runs.json")[:limit]
        data = self._get(f"/repos/{self.repo}/actions/runs?per_page={limit}")
        return data.get("workflow_runs", [])

    def list_jobs(self, run_id: int) -> list[dict]:
        """Jobs belonging to one workflow run."""
        if self.fixture_dir:
            return self._read_fixture(f"jobs-{run_id}.json")
        data = self._get(f"/repos/{self.repo}/actions/runs/{run_id}/jobs")
        return data.get("jobs", [])

    def get_job_log(self, job_id: int) -> str:
        """The log text for one job."""
        if self.fixture_dir:
            return self._read_fixture_text(f"log-{job_id}.txt")
        return self._get_text(f"/repos/{self.repo}/actions/jobs/{job_id}/logs")

    # -- transport ---------------------------------------------------------

    def _get(self, path: str) -> dict:
        return json.loads(self._request(path))

    def _get_text(self, path: str) -> str:
        return self._request(path)

    def _request(self, path: str) -> str:
        """One GET with a single retry after backoff. Raises GitHubError."""
        url = API_BASE + path
        request = urllib.request.Request(url, headers=self._headers())
        last_error: Exception | None = None
        for attempt in (1, 2):
            try:
                with urllib.request.urlopen(
                    request, timeout=TIMEOUT_SECONDS
                ) as response:
                    return response.read().decode("utf-8")
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
                last_error = exc
                if attempt == 1:
                    time.sleep(RETRY_BACKOFF_SECONDS)
        raise GitHubError(f"GET {path} failed after one retry: {last_error}")

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "BuildMedic/0.1",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    # -- fixtures ----------------------------------------------------------

    def _read_fixture(self, name: str) -> dict | list:
        path = os.path.join(self.fixture_dir, name)
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except OSError as exc:
            raise GitHubError(f"fixture missing: {path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise GitHubError(f"fixture malformed: {path}: {exc}") from exc

    def _read_fixture_text(self, name: str) -> str:
        path = os.path.join(self.fixture_dir, name)
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read()
        except OSError as exc:
            raise GitHubError(f"fixture missing: {path}: {exc}") from exc


def client_from_env() -> GitHubClient:
    """Build a client from .env / environment variables."""
    repo = os.environ.get("BUILDMEDIC_REPO", "")
    token = os.environ.get("GITHUB_TOKEN") or None
    fixture_dir = os.environ.get("BUILDMEDIC_FIXTURE_DIR") or None
    if not repo:
        raise GitHubError("BUILDMEDIC_REPO is not set (see .env.example)")
    if not fixture_dir and not token:
        raise GitHubError(
            "GITHUB_TOKEN is not set and no BUILDMEDIC_FIXTURE_DIR given; "
            "set one of them (see .env.example)"
        )
    return GitHubClient(repo=repo, token=token, fixture_dir=fixture_dir)
