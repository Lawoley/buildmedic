"""Regression tests for the first live run's crash (28 Nov 2026).

The live smoke run died on an uncaught http.client.RemoteDisconnected
while downloading a job log: the client's retry handler recognised
only urllib errors, so a connection drop mid-response bypassed the
documented "retry once with backoff, then stop cleanly and record the
failure in the trace" path — and run_once left the trace open, with
no run_finished event. These tests pin the fixed behaviour:

- client level: a RemoteDisconnected on a read is retried once; a
  persistent one raises GitHubError after exactly two attempts.
- loop level, over a real socket that drops the log download: the
  first drop is retried and the run completes and posts exactly once;
  a persistent drop stops the run cleanly (FAILED, trace closed,
  nothing posted).
- loop level: an unexpected exception mid-run still closes the trace
  with run_finished, the error recorded.
- transport level (second live defect, found the same night): the
  job-log endpoint 302-redirects to a signed blob URL that rejects
  any request carrying an Authorization header; urllib forwards the
  header across hosts by default, so the download never landed even
  with the crash fixed. The client must strip Authorization on a
  cross-host redirect — pinned by TestLogDownloadCrossHostRedirect,
  which fails on the pre-fix client (401 after the one retry).
"""

import http.client
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

import src.github_client as gc
from src.github_client import GitHubClient, GitHubError
from src.main import run_once
from src.policy import JobCard, PolicyEngine
from src.trace import TraceWriter, verify_trace

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
REPO = "Lawoley/buildmedic-demo"
LOG_TEXT = (
    "FAILED tests/test_x.py::test_y\n"
    "ZeroDivisionError: division by zero\n"
    "1 failed, 3 passed\n"
)


def _trace_events(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


class _FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestConnectionFailureRetry(unittest.TestCase):
    """The transport retry, pinned against the crash's exact exception."""

    def setUp(self):
        self._backoff = gc.RETRY_BACKOFF_SECONDS
        gc.RETRY_BACKOFF_SECONDS = 0

    def tearDown(self):
        gc.RETRY_BACKOFF_SECONDS = self._backoff

    def test_remote_disconnected_retried_then_succeeds(self):
        client = GitHubClient(repo=REPO, token="test-token")
        drops = http.client.RemoteDisconnected(
            "Remote end closed connection without response"
        )
        with mock.patch.object(
            urllib.request, "urlopen",
            side_effect=[drops, _FakeResponse(LOG_TEXT.encode())],
        ) as urlopen:
            log = client.get_job_log(8001)
        self.assertEqual(log, LOG_TEXT)
        self.assertEqual(urlopen.call_count, 2)

    def test_persistent_disconnect_raises_github_error_after_one_retry(self):
        client = GitHubClient(repo=REPO, token="test-token")
        drops = http.client.RemoteDisconnected(
            "Remote end closed connection without response"
        )
        with mock.patch.object(
            urllib.request, "urlopen", side_effect=drops
        ) as urlopen:
            with self.assertRaises(GitHubError):
                client.get_job_log(8001)
        self.assertEqual(urlopen.call_count, 2)


class _DropHandler(BaseHTTPRequestHandler):
    """GitHub stand-in whose log endpoint drops the connection.

    `log_drops` counts how many initial log requests to kill by
    closing the socket without a response — the client sees a real
    RemoteDisconnected, exactly as in the live crash.
    """

    log_drops = 0
    log_calls = 0
    posts = []

    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if "/actions/runs/7001/jobs" in self.path:
            self._json({"jobs": [
                {"id": 8001, "name": "test", "conclusion": "failure"},
            ]})
        elif "/actions/jobs/8001/logs" in self.path:
            _DropHandler.log_calls += 1
            if _DropHandler.log_calls <= _DropHandler.log_drops:
                self.close_connection = True
                self.connection.close()
                return
            body = LOG_TEXT.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif "/actions/runs" in self.path:
            self._json({"workflow_runs": [{
                "id": 7001, "status": "completed", "conclusion": "failure",
                "name": "CI", "html_url": "https://example.invalid/run/7001",
                "head_branch": "main", "head_sha": "abc1234deadbeef",
            }]})
        else:
            self._json({}, status=404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        _DropHandler.posts.append(self.path)
        self._json({"id": 1}, status=201)

    def log_message(self, *args):
        pass


class TestLoopSurvivesDroppedLogDownload(unittest.TestCase):
    """run_once against the dropping stand-in, end to end."""

    def setUp(self):
        self._backoff = gc.RETRY_BACKOFF_SECONDS
        gc.RETRY_BACKOFF_SECONDS = 0
        self._api_base = gc.API_BASE
        self.server = HTTPServer(("127.0.0.1", 0), _DropHandler)
        threading.Thread(
            target=self.server.serve_forever, daemon=True
        ).start()
        gc.API_BASE = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        gc.API_BASE = self._api_base
        gc.RETRY_BACKOFF_SECONDS = self._backoff
        self.server.shutdown()

    def _run(self, tmp):
        client = GitHubClient(
            repo=REPO, token="test-token",
            outbox_path=os.path.join(tmp, "outbox.jsonl"),
        )
        policy = PolicyEngine(JobCard(repo=REPO))
        trace = TraceWriter(os.path.join(tmp, "traces"), run_id="rtest")
        path = run_once(client, trace, policy)
        events = _trace_events(path)
        ok, msg = verify_trace(path)
        self.assertTrue(ok, msg)
        return events

    def test_first_drop_retried_run_completes_and_posts_once(self):
        _DropHandler.log_drops = 1
        _DropHandler.log_calls = 0
        _DropHandler.posts = []
        with tempfile.TemporaryDirectory() as tmp:
            events = self._run(tmp)
        self.assertEqual(_DropHandler.log_calls, 2)  # one retry
        self.assertEqual(events[-1]["event"], "run_finished")
        self.assertEqual(events[-1]["data"]["status"], "COMPLETED")
        comments = [p for p in _DropHandler.posts if "/comments" in p]
        issues = [p for p in _DropHandler.posts if p.endswith("/issues")]
        self.assertEqual(len(comments), 1)
        self.assertEqual(len(issues), 1)

    def test_persistent_drop_stops_cleanly_and_posts_nothing(self):
        _DropHandler.log_drops = 99
        _DropHandler.log_calls = 0
        _DropHandler.posts = []
        with tempfile.TemporaryDirectory() as tmp:
            events = self._run(tmp)
        self.assertEqual(_DropHandler.log_calls, 2)  # one retry, then stop
        self.assertEqual(_DropHandler.posts, [])
        self.assertEqual(events[-1]["event"], "run_finished")
        self.assertEqual(events[-1]["data"]["status"], "FAILED")
        failed = [e for e in events if e["event"] == "tool_call_failed"]
        self.assertEqual([e["data"]["tool"] for e in failed], ["get_job_log"])


class TestRunOnceClosesTraceOnUnexpectedError(unittest.TestCase):
    def test_unexpected_exception_closes_trace_failed(self):
        class ExplodingClient(GitHubClient):
            def list_jobs(self, run_id):
                raise RuntimeError("boom: unexpected")

        with tempfile.TemporaryDirectory() as tmp:
            outbox = os.path.join(tmp, "outbox.jsonl")
            client = ExplodingClient(
                repo=REPO, fixture_dir=FIXTURES, outbox_path=outbox
            )
            policy = PolicyEngine(JobCard(repo=REPO))
            trace = TraceWriter(os.path.join(tmp, "traces"), run_id="xtest")
            path = run_once(client, trace, policy)  # must not raise
            self.assertEqual(path, trace.path)
            events = _trace_events(path)
            ok, msg = verify_trace(path)
            self.assertTrue(ok, msg)
            self.assertEqual(events[-1]["event"], "run_finished")
            self.assertEqual(events[-1]["data"]["status"], "FAILED")
            errors = [e for e in events if e["event"] == "run_error"]
            self.assertEqual(len(errors), 1)
            self.assertIn("RuntimeError", errors[0]["data"]["error"])
            self.assertFalse(os.path.exists(outbox))  # nothing posted


class _BlobHandler(BaseHTTPRequestHandler):
    """Signed-URL stand-in (Azure Blob): the signature in the URL is
    the credential, so any Authorization header is an auth attempt
    and is rejected with 401 — the real service's behaviour."""

    seen_auth = []

    def do_GET(self):
        _BlobHandler.seen_auth.append(self.headers.get("Authorization"))
        if self.headers.get("Authorization"):
            body = b"Server failed to authenticate the request."
            self.send_response(401)
        else:
            body = LOG_TEXT.encode()
            self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _RedirectingApiHandler(BaseHTTPRequestHandler):
    """API stand-in whose log endpoint 302-redirects to the blob."""

    blob_base = ""

    def do_GET(self):
        if "/actions/jobs/8001/logs" in self.path:
            self.send_response(302)
            self.send_header(
                "Location", f"{self.blob_base}/signed/log-8001.txt?sig=x"
            )
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            body = b"{}"
            self.send_response(404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestLogDownloadCrossHostRedirect(unittest.TestCase):
    """The log download must survive GitHub's cross-host redirect.

    Fails on the pre-fix client: urllib forwards Authorization to
    the blob stand-in, which answers 401 on both attempts and the
    client raises GitHubError.
    """

    def setUp(self):
        self._backoff = gc.RETRY_BACKOFF_SECONDS
        gc.RETRY_BACKOFF_SECONDS = 0
        self._api_base = gc.API_BASE
        _BlobHandler.seen_auth = []
        self.blob = HTTPServer(("127.0.0.1", 0), _BlobHandler)
        threading.Thread(
            target=self.blob.serve_forever, daemon=True
        ).start()
        _RedirectingApiHandler.blob_base = (
            f"http://127.0.0.1:{self.blob.server_address[1]}"
        )
        self.api = HTTPServer(("127.0.0.1", 0), _RedirectingApiHandler)
        threading.Thread(
            target=self.api.serve_forever, daemon=True
        ).start()
        gc.API_BASE = f"http://127.0.0.1:{self.api.server_address[1]}"

    def tearDown(self):
        gc.API_BASE = self._api_base
        gc.RETRY_BACKOFF_SECONDS = self._backoff
        self.api.shutdown()
        self.blob.shutdown()

    def test_log_download_strips_authorization_across_redirect(self):
        client = GitHubClient(repo=REPO, token="test-token")
        log = client.get_job_log(8001)
        self.assertEqual(log, LOG_TEXT)
        # Exactly one blob hit, and the token never reached it.
        self.assertEqual(_BlobHandler.seen_auth, [None])


if __name__ == "__main__":
    unittest.main()
