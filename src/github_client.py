"""GitHub client: read paths and policy-gated write paths.

Live mode talks to the GitHub REST API with urllib (standard library).
Fixture mode reads recorded API responses from a local directory and
records every write to a local outbox file, so the full loop — including
its actions — runs with zero key and zero network, and the end state is
verifiable by reading the outbox. That is the judge demo path.

Behaviour on failure:
  * Reads: retry once with backoff, then raise GitHubError. The caller
    stops cleanly and records the failure in the trace. Connection-level
    failures (a dropped connection mid-response, a reset, a broken
    pipe) count as failures here, exactly like an HTTP error — the
    first live run (28 Nov) died on an uncaught RemoteDisconnected
    because the retry handler did not recognise them.
  * Writes: NEVER retried. A blind retry of a POST whose first attempt
    may have landed would double-post a comment or open a duplicate
    issue. A failed write raises GitHubError and the run stops cleanly.
  * Redirects: the job-log endpoint answers 302 to a signed URL on
    Azure Blob Storage. urllib copies every header — including
    Authorization — onto the redirected request; the blob service
    treats any Authorization header as an auth attempt and rejects
    the download (HTTP 401, or the connection dropped outright, as
    on the first two live attempts). The redirect handler below
    strips Authorization whenever a redirect crosses hosts, the way
    curl does; the signed URL needs no header, the signature in it
    is the credential. Proven against the real endpoint 28 Nov:
    with the header forwarded the download fails, without it the
    same URL returns 200 and the full log.

Every write method is called by the agent loop only after the Policy
Engine has returned ALLOW for that exact action (see src/main.py).
"""

from __future__ import annotations

import http.client
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://api.github.com"
TIMEOUT_SECONDS = 15
RETRY_BACKOFF_SECONDS = 2


class GitHubError(Exception):
    """A GitHub call failed (reads: after the one retry)."""


class _CrossHostRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never forward the Authorization header to a different host.

    See the module docstring: GitHub's log download 302-redirects to
    a signed blob URL, and the blob service rejects any request that
    carries an Authorization header. Same-host redirects (none in
    the API paths used here) keep the header untouched.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            old_host = urllib.parse.urlparse(req.full_url).netloc
            new_host = urllib.parse.urlparse(newurl).netloc
            if new_host != old_host:
                new.remove_header("Authorization")
        return new


class GitHubClient:
    """GitHub client for one pinned repository."""

    def __init__(
        self,
        repo: str,
        token: str | None = None,
        fixture_dir: str | None = None,
        outbox_path: str | None = None,
    ) -> None:
        self.repo = repo
        self.token = token
        self.fixture_dir = fixture_dir
        self.outbox_path = outbox_path or os.environ.get(
            "BUILDMEDIC_OUTBOX", "outbox.jsonl"
        )
        if not fixture_dir:
            # Live mode: route urllib through the redirect handler
            # above. _request calls urllib.request.urlopen, which
            # honours the installed opener; installing the same
            # handler again (watch mode, tests) is harmless.
            urllib.request.install_opener(
                urllib.request.build_opener(_CrossHostRedirectHandler())
            )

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

    def get_file_text(self, path: str) -> str:
        """Current text of one repo file (used for the pin-fix PR)."""
        if self.fixture_dir:
            return self._read_fixture_text(f"file-{os.path.basename(path)}")
        import base64

        data = self._get(f"/repos/{self.repo}/contents/{path}")
        if data.get("encoding") != "base64":
            raise GitHubError(f"unexpected encoding for {path}")
        return base64.b64decode(data["content"]).decode("utf-8")

    # -- public write paths (policy-gated by the caller) -------------------

    def post_commit_comment(self, sha: str, body: str) -> dict:
        """Post the diagnosis comment on a commit."""
        return self._write(
            "post_commit_comment",
            f"/repos/{self.repo}/commits/{sha}/comments",
            {"body": body},
            summary={"sha": sha, "body_chars": len(body)},
        )

    def rerun_job(self, job_id: int) -> dict:
        """Re-run one failed job (the one-shot flake re-run)."""
        return self._write(
            "rerun_job",
            f"/repos/{self.repo}/actions/jobs/{job_id}/rerun",
            {},
            summary={"job_id": job_id},
        )

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict:
        """Open the tracking issue for a new, unresolved failure."""
        return self._write(
            "create_issue",
            f"/repos/{self.repo}/issues",
            {"title": title, "body": body, "labels": labels},
            summary={"title": title, "labels": labels},
        )

    def create_fix_pr(
        self,
        branch: str,
        base: str,
        changes: dict[str, str],
        title: str,
        body: str,
    ) -> dict:
        """Open a fix PR proposing exactly `changes` (path -> new content).

        Live mode: resolve the base ref, create the branch, PUT each
        changed file, then open the PR. It never merges anything — there
        is no merge method in this client at all.
        """
        if self.fixture_dir:
            return self._record_write(
                "create_fix_pr",
                {"branch": branch, "base": base,
                 "files": sorted(changes), "title": title},
            )
        ref = self._get(f"/repos/{self.repo}/git/ref/heads/{base}")
        base_sha = ref["object"]["sha"]
        self._write_raw(
            f"/repos/{self.repo}/git/refs",
            {"ref": f"refs/heads/{branch}", "sha": base_sha},
        )
        import base64

        for path, content in changes.items():
            existing = self._get(
                f"/repos/{self.repo}/contents/{path}?ref={branch}"
            )
            payload = {
                "message": f"BuildMedic: pin dependency ({path})",
                "content": base64.b64encode(content.encode()).decode(),
                "branch": branch,
            }
            if isinstance(existing, dict) and existing.get("sha"):
                payload["sha"] = existing["sha"]
            self._request(
                f"/repos/{self.repo}/contents/{path}",
                method="PUT", payload=payload,
            )
        return self._write_raw(
            f"/repos/{self.repo}/pulls",
            {"title": title, "body": body, "head": branch, "base": base},
        )

    # -- write plumbing ------------------------------------------------------

    def _write(self, kind: str, path: str, payload: dict, summary: dict) -> dict:
        if self.fixture_dir:
            return self._record_write(kind, summary)
        return self._write_raw(path, payload)

    def _write_raw(self, path: str, payload: dict) -> dict:
        raw = self._request(path, method="POST", payload=payload, retry=False)
        if not raw.strip():
            return {"status": "accepted"}
        return json.loads(raw)

    def _record_write(self, kind: str, summary: dict) -> dict:
        """Fixture mode: append the write to the outbox as the end state."""
        record = {"kind": kind, "repo": self.repo, **summary}
        directory = os.path.dirname(self.outbox_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self.outbox_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        return {"mode": "fixture", "recorded": True, **record}

    # -- transport ---------------------------------------------------------

    def _get(self, path: str) -> dict:
        return json.loads(self._request(path))

    def _get_text(self, path: str) -> str:
        return self._request(path)

    def _request(
        self,
        path: str,
        method: str = "GET",
        payload: dict | None = None,
        retry: bool = True,
    ) -> str:
        """One request. Reads retry once after backoff; writes never retry."""
        url = API_BASE + path
        data = None
        headers = self._headers()
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            url, data=data, headers=headers, method=method
        )
        attempts = (1, 2) if retry else (1,)
        last_error: Exception | None = None
        for attempt in attempts:
            try:
                with urllib.request.urlopen(
                    request, timeout=TIMEOUT_SECONDS
                ) as response:
                    return response.read().decode("utf-8")
            except (
                urllib.error.URLError,
                urllib.error.HTTPError,
                TimeoutError,
                # Connection-level failures raised from getresponse() /
                # the socket layer, not from urllib's error handling:
                # RemoteDisconnected, BadStatusLine, IncompleteRead
                # (http.client.HTTPException family) and resets /
                # broken pipes (ConnectionError family). Same
                # documented path: retry once, then GitHubError.
                http.client.HTTPException,
                ConnectionError,
            ) as exc:
                last_error = exc
                if attempt == 1 and retry:
                    time.sleep(RETRY_BACKOFF_SECONDS)
        raise GitHubError(
            f"{method} {path} failed: {last_error}"
        )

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
