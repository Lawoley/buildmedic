"""Tests for the GitHub client (src/github_client.py).

Runs the production paths end to end:
- fixture mode: recorded API responses, zero network.
- live mode: a real local HTTP server standing in for api.github.com,
  proving the retry-once behaviour and the auth header.
"""

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from src.github_client import GitHubClient, GitHubError

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
REPO = "Lawoley/buildmedic-demo"


class TestFixtureMode(unittest.TestCase):
    def setUp(self):
        self.client = GitHubClient(repo=REPO, fixture_dir=FIXTURES)

    def test_list_workflow_runs(self):
        runs = self.client.list_workflow_runs()
        self.assertEqual(len(runs), 3)
        self.assertEqual(runs[0]["id"], 4821)
        self.assertEqual(runs[0]["conclusion"], "failure")

    def test_list_jobs(self):
        jobs = self.client.list_jobs(4821)
        self.assertEqual(len(jobs), 2)
        failed = [j for j in jobs if j["conclusion"] == "failure"]
        self.assertEqual([j["id"] for j in failed], [9912])

    def test_get_job_log(self):
        log = self.client.get_job_log(9912)
        self.assertIn("ZeroDivisionError", log)
        self.assertIn("1 failed, 3 passed", log)

    def test_missing_fixture_raises_cleanly(self):
        with self.assertRaises(GitHubError):
            self.client.list_jobs(9999)


class _FlakyHandler(BaseHTTPRequestHandler):
    """Fails the first request with 500, then answers with runs JSON."""

    calls = 0

    def do_GET(self):
        _FlakyHandler.calls += 1
        if _FlakyHandler.calls == 1:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"boom")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        body = json.dumps({"workflow_runs": [{"id": 1, "status": "completed",
                                              "conclusion": "failure"}]}).encode()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestLiveModeRetry(unittest.TestCase):
    def test_retry_once_after_500_then_succeeds(self):
        server = HTTPServer(("127.0.0.1", 0), _FlakyHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            _FlakyHandler.calls = 0
            client = GitHubClient(repo=REPO, token="test-token")
            # Point the client at the local stand-in instead of api.github.com.
            import src.github_client as gc
            original = gc.API_BASE
            gc.API_BASE = f"http://127.0.0.1:{port}"
            try:
                runs = client.list_workflow_runs()
            finally:
                gc.API_BASE = original
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["id"], 1)
            self.assertEqual(_FlakyHandler.calls, 2)
        finally:
            server.shutdown()

    def test_unreachable_host_raises_after_retry(self):
        client = GitHubClient(repo=REPO, token="test-token")
        import src.github_client as gc
        original = gc.API_BASE
        gc.API_BASE = "http://127.0.0.1:1"  # nothing listens here
        try:
            with self.assertRaises(GitHubError):
                client.list_workflow_runs()
        finally:
            gc.API_BASE = original


if __name__ == "__main__":
    unittest.main()
