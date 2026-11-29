"""Tests for the kill switch unit and the live dashboard.

Dashboard test runs the real HTTP server on an ephemeral port: the page
serves, /events returns the trace events, and POST /kill trips the
same KillSwitch the agent loop checks before every tool call.
"""

import json
import os
import tempfile
import unittest
import urllib.request
from unittest import mock

from src.dashboard import make_server
from src.killswitch import DEFAULT_KILL_FILE, KillSwitch, kill_file_path
from src.trace import TraceWriter


class TestKillSwitchUnit(unittest.TestCase):
    def test_empty_env_value_falls_back_to_default_path(self):
        # The .env template ships BUILDMEDIC_KILL_FILE= (empty). That
        # must mean "default", never the empty path: with "" the
        # dashboard's kill POST crashed on the marker write and the
        # trip was invisible to every other process (live, 29 Nov).
        with mock.patch.dict(os.environ, {"BUILDMEDIC_KILL_FILE": ""}):
            self.assertEqual(kill_file_path(), DEFAULT_KILL_FILE)
            self.assertEqual(KillSwitch().path, DEFAULT_KILL_FILE)
        with mock.patch.dict(os.environ, {"BUILDMEDIC_KILL_FILE": "/x/y"}):
            self.assertEqual(kill_file_path(), "/x/y")

    def test_file_marker_trips_and_clears(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "killfile")
            kill = KillSwitch(path=path)
            self.assertFalse(kill.killed)
            kill.request_kill()
            self.assertTrue(kill.killed)
            # A second switch on the same path sees the marker too.
            self.assertTrue(KillSwitch(path=path).killed)
            kill.clear()
            self.assertFalse(KillSwitch(path=path).killed)


class TestDashboard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.trace_dir = os.path.join(self.tmp.name, "traces")
        trace = TraceWriter(self.trace_dir, run_id="dash001")
        trace.event("failure_detected", {"run_id": 4821})
        trace.close("COMPLETED", "test run")
        self.kill = KillSwitch(path=os.path.join(self.tmp.name, "killfile"))
        self.server = make_server(self.trace_dir, 0, self.kill)
        self.port = self.server.server_address[1]
        import threading

        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.tmp.cleanup()

    def _get(self, path):
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}{path}", timeout=5
        ) as response:
            return response.status, response.read().decode()

    def test_page_serves_with_kill_button(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("KILL SWITCH", body)

    def test_events_endpoint_returns_trace(self):
        status, body = self._get("/events")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertFalse(data["killed"])
        kinds = [e["event"] for e in data["events"]]
        self.assertIn("failure_detected", kinds)
        self.assertIn("run_finished", kinds)

    def test_page_has_status_badge_latest_run_and_policy_panel(self):
        _, body = self._get("/")
        # Header: kill-switch badge + agent status pill.
        self.assertIn('id="kill-badge"', body)
        self.assertIn('id="agent-status"', body)
        # Latest-run card and policy panel sections.
        self.assertIn('id="latest-run"', body)
        self.assertIn("Latest run", body)
        self.assertIn('id="policy-panel"', body)
        self.assertIn("Policy", body)
        # Trace timeline and run history sections.
        self.assertIn('id="rows"', body)
        self.assertIn('id="history-list"', body)

    def test_events_shape_unchanged(self):
        _, body = self._get("/events")
        data = json.loads(body)
        self.assertEqual(set(data), {"trace_file", "events", "killed"})
        for event in data["events"]:
            self.assertIn("seq", event)
            self.assertIn("event", event)
            self.assertIn("data", event)

    def test_history_summarises_traces(self):
        status, body = self._get("/history")
        self.assertEqual(status, 200)
        runs = json.loads(body)["runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["run_id"], 4821)
        self.assertEqual(runs[0]["status"], "COMPLETED")
        self.assertTrue(runs[0]["trace_file"].startswith("run-"))
        self.assertIsNotNone(runs[0]["started"])

    def test_post_kill_trips_the_switch(self):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/kill",
            data=b"", method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
        self.assertTrue(self.kill.killed)
        _, body = self._get("/events")
        self.assertTrue(json.loads(body)["killed"])


if __name__ == "__main__":
    unittest.main()
