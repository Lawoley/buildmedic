"""Dashboard v3: the living seal, the incident report endpoint, and
the app-shell page markers.

The seal test is the point of the feature: serve a good trace, verify
INTACT; tamper one byte of the trace on disk; the very next poll must
report the chain BROKEN. The console watches the audit trail — it
does not merely display it.
"""

import json
import os
import tempfile
import threading
import unittest
import urllib.request

from src.dashboard import make_server
from src.killswitch import KillSwitch
from src.report import report_dir_for, write_report_for_trace
from src.trace import TraceWriter


class TestDashboardV3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.trace_dir = os.path.join(self.tmp.name, "traces")
        trace = TraceWriter(self.trace_dir, run_id="v3dash")
        trace.event("failure_detected", {"run_id": 4821})
        self.trace_path = trace.close("COMPLETED", "test run")
        self.kill = KillSwitch(
            path=os.path.join(self.tmp.name, "killfile")
        )
        self.server = make_server(self.trace_dir, 0, self.kill)
        self.port = self.server.server_address[1]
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

    def test_page_has_app_shell_markers(self):
        _, body = self._get("/")
        for marker in (
            'id="seal-chip"',
            'id="hero"',
            'id="hero-agent"',
            'id="hero-kill"',
            'id="hero-chain"',
            'id="hero-failure"',
            'id="incident-panel"',
            'id="incident-body"',
            'id="incident-md"',
            'class="timeline" id="rows"',
        ):
            self.assertIn(marker, body)

    def test_seal_reports_intact_then_broken_after_tamper(self):
        _, body = self._get("/seal")
        seal = json.loads(body)
        self.assertTrue(seal["ok"], seal)
        self.assertIsNotNone(seal["head_hash"])
        # Tamper: flip the recorded run id inside the trace file.
        with open(self.trace_path, encoding="utf-8") as fh:
            content = fh.read()
        with open(self.trace_path, "w", encoding="utf-8") as fh:
            fh.write(content.replace("4821", "4822", 1))
        _, body = self._get("/seal")
        seal = json.loads(body)
        self.assertFalse(seal["ok"], seal)

    def test_report_endpoint_null_then_sealed_report(self):
        _, body = self._get("/report")
        self.assertIsNone(json.loads(body)["report"])
        write_report_for_trace(
            self.trace_path, report_dir_for(self.trace_dir)
        )
        _, body = self._get("/report")
        report = json.loads(body)["report"]
        self.assertIsNotNone(report)
        self.assertEqual(report["scope"], "past_run")
        self.assertIn("markdown", report)
        self.assertTrue(report["chain"]["ok"])

    def test_events_shape_still_frozen(self):
        _, body = self._get("/events")
        data = json.loads(body)
        self.assertEqual(set(data), {"trace_file", "events", "killed"})


if __name__ == "__main__":
    unittest.main()
