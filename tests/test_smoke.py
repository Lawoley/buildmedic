"""End-to-end smoke test: the full one-shot run (src/main.py).

Runs the production loop against the recorded fixtures with zero key
and zero network, then verifies the trace: the chain is intact, the
run detected the failure, the diagnosis was composed, and NOTHING was
posted (no write actions exist yet).
"""

import json
import os
import tempfile
import unittest

from src.github_client import GitHubClient
from src.main import run_once
from src.policy import JobCard, PolicyEngine
from src.trace import TraceWriter, verify_trace

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
GREEN = os.path.join(os.path.dirname(__file__), "fixtures-green")
REPO = "Lawoley/buildmedic-demo"


def _trace_events(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


class TestSmokeRun(unittest.TestCase):
    def test_full_run_detects_and_diagnoses_without_posting(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = GitHubClient(repo=REPO, fixture_dir=FIXTURES)
            policy = PolicyEngine(JobCard(repo=REPO))
            trace = TraceWriter(tmp, run_id="smoke001")
            status = run_once(client, trace, policy)
            self.assertEqual(status, trace.path)
            events = _trace_events(trace.path)
            kinds = [e["event"] for e in events]

            # The chain verifies.
            ok, msg = verify_trace(trace.path)
            self.assertTrue(ok, msg)

            # Detection happened.
            self.assertIn("failure_detected", kinds)
            detected = next(e for e in events if e["event"] == "failure_detected")
            self.assertEqual(detected["data"]["run_id"], 4821)

            # Classification happened, stub planner, broken test.
            decided = next(e for e in events if e["event"] == "planner_decision")
            self.assertEqual(decided["data"]["planner"], "stub")
            self.assertEqual(decided["data"]["failure_class"], "broken_test")

            # The comment was composed, explicitly not posted.
            composed = next(e for e in events if e["event"] == "diagnosis_composed")
            self.assertFalse(composed["data"]["posted"])

            # No write action was ever checked or recorded.
            policy_events = [e for e in events if e["event"] == "policy_decision"]
            write_kinds = {"post_diagnosis_comment", "rerun_job",
                           "open_tracking_issue", "open_fix_pr", "merge_pr"}
            self.assertFalse(
                {e["data"]["action"] for e in policy_events} & write_kinds
            )

            # The run closed with the expected status.
            self.assertEqual(events[-1]["event"], "run_finished")
            self.assertEqual(events[-1]["data"]["status"], "DIAGNOSED_NOT_POSTED")

    def test_green_run_stands_down(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = GitHubClient(repo=REPO, fixture_dir=GREEN)
            policy = PolicyEngine(JobCard(repo=REPO))
            trace = TraceWriter(tmp, run_id="smoke002")
            trace.path
            status = run_once(client, trace, policy)
            events = _trace_events(trace.path)
            ok, msg = verify_trace(trace.path)
            self.assertTrue(ok, msg)
            self.assertEqual(events[-1]["data"]["status"], "NO_FAILURE")


if __name__ == "__main__":
    unittest.main()
