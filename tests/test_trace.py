"""Tests for the hash-chained trace writer (src/trace.py).

Runs the production TraceWriter end to end: write events, close the run,
verify the chain, then tamper and confirm verification fails.
"""

import os
import tempfile
import unittest

from src.trace import TraceWriter, verify_trace


class TestTraceWriter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_and_verify_chain(self):
        trace = TraceWriter(self.dir, run_id="test123")
        trace.event("trigger_checked", {"runs_seen": 3, "failed": 1})
        trace.event("policy_decision", {"verdict": "ALLOW", "rule_id": "ALLOW"})
        trace.event("planner_decision", {"failure_class": "broken_test"})
        path = trace.close("COMPLETED")
        ok, msg = verify_trace(path)
        self.assertTrue(ok, msg)
        self.assertIn("5 events verified", msg)

    def test_tampered_line_breaks_chain(self):
        trace = TraceWriter(self.dir, run_id="test456")
        trace.event("trigger_checked", {"runs_seen": 3})
        trace.event("planner_decision", {"failure_class": "broken_test"})
        path = trace.close("COMPLETED")
        # Tamper: rewrite the planner_decision line's data without fixing
        # its hash. lines[0] is run_started, lines[1] is trigger_checked,
        # lines[2] is the planner_decision.
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
        lines[2] = lines[2].replace("broken_test", "timeout___")
        with open(path, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        ok, msg = verify_trace(path)
        self.assertFalse(ok)
        self.assertIn("hash mismatch", msg)

    def test_event_after_close_raises(self):
        trace = TraceWriter(self.dir, run_id="test789")
        trace.close("COMPLETED")
        with self.assertRaises(RuntimeError):
            trace.event("trigger_checked", {})

    def test_close_is_idempotent(self):
        trace = TraceWriter(self.dir, run_id="test000")
        first = trace.close("COMPLETED")
        second = trace.close("COMPLETED")
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
