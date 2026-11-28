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

from src.dashboard import make_server
from src.killswitch import KillSwitch
from src.trace import TraceWriter


class TestKillSwitchUnit(unittest.TestCase):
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
