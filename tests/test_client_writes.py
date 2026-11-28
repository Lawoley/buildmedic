"""Tests for the GitHub client's write paths (src/github_client.py).

Fixture mode: writes are recorded to the outbox — the verifiable end
state of the zero-key judge path. Live mode: a local HTTP stand-in
proves the POST shape, the auth header, and the no-retry-on-write rule
(a failed write is attempted exactly once, so it can never double-post).
"""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from src.github_client import GitHubClient, GitHubError

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
REPO = "Lawoley/buildmedic-demo"


class TestFixtureWrites(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.outbox = os.path.join(self.tmp.name, "outbox.jsonl")
        self.client = GitHubClient(
            repo=REPO, fixture_dir=FIXTURES, outbox_path=self.outbox
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _records(self):
        with open(self.outbox, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def test_post_commit_comment_recorded(self):
        result = self.client.post_commit_comment("abc1234", "diagnosis body")
        self.assertTrue(result["recorded"])
        (record,) = self._records()
        self.assertEqual(record["kind"], "post_commit_comment")
        self.assertEqual(record["sha"], "abc1234")

    def test_rerun_and_issue_recorded(self):
        self.client.rerun_job(9912)
        self.client.create_issue("t", "b", ["buildmedic"])
        kinds = [r["kind"] for r in self._records()]
        self.assertEqual(kinds, ["rerun_job", "create_issue"])

    def test_fix_pr_recorded_with_files(self):
        result = self.client.create_fix_pr(
            branch="buildmedic/pin-requests-1", base="main",
            changes={"requirements.txt": "requests==2.31.0\n"},
            title="pin", body="body",
        )
        self.assertTrue(result["recorded"])
        (record,) = self._records()
        self.assertEqual(record["files"], ["requirements.txt"])


class _WriteHandler(BaseHTTPRequestHandler):
    calls = []
    fail = False

    def do_POST(self):
        _WriteHandler.calls.append((self.path, self.headers.get("Authorization")))
        if _WriteHandler.fail:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"boom")
            return
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"id": 42}')

    def log_message(self, *args):
        pass


class TestLiveWrites(unittest.TestCase):
    def _client_at(self, port):
        import src.github_client as gc

        self._gc = gc
        self._original = gc.API_BASE
        gc.API_BASE = f"http://127.0.0.1:{port}"
        return GitHubClient(repo=REPO, token="test-token")

    def tearDown(self):
        self._gc.API_BASE = self._original

    def _serve(self):
        server = HTTPServer(("127.0.0.1", 0), _WriteHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def test_post_succeeds_with_auth(self):
        server = self._serve()
        try:
            _WriteHandler.calls = []
            _WriteHandler.fail = False
            client = self._client_at(server.server_address[1])
            result = client.post_commit_comment("abc1234", "body")
            self.assertEqual(result["id"], 42)
            self.assertEqual(len(_WriteHandler.calls), 1)
            path, auth = _WriteHandler.calls[0]
            self.assertIn("/commits/abc1234/comments", path)
            self.assertEqual(auth, "Bearer test-token")
        finally:
            server.shutdown()

    def test_failed_write_is_never_retried(self):
        server = self._serve()
        try:
            _WriteHandler.calls = []
            _WriteHandler.fail = True
            client = self._client_at(server.server_address[1])
            with self.assertRaises(GitHubError):
                client.create_issue("t", "b", [])
            self.assertEqual(len(_WriteHandler.calls), 1)
        finally:
            server.shutdown()


if __name__ == "__main__":
    unittest.main()
