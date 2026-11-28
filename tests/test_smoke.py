"""End-to-end smoke test: the full one-shot run (src/main.py).

Runs the production loop against the recorded fixtures with zero key
and zero network, then verifies the trace: the chain is intact, the
run detected the failure, the diagnosis was posted through the policy
path (fixture mode records it to the outbox — the verifiable end
state), and the run closed COMPLETED.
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
    def test_full_run_detects_diagnoses_and_posts(self):
        with tempfile.TemporaryDirectory() as tmp:
            outbox = os.path.join(tmp, "outbox.jsonl")
            client = GitHubClient(repo=REPO, fixture_dir=FIXTURES,
                                  outbox_path=outbox)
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

            # The comment was composed and posted through the policy
            # path: a policy ALLOW, an action_executed event, and the
            # outbox record (fixture mode's end state).
            self.assertIn("diagnosis_composed", kinds)
            executed = [e for e in events if e["event"] == "action_executed"]
            self.assertEqual(
                [e["data"]["action"] for e in executed],
                ["post_diagnosis_comment"],
            )
            with open(outbox, encoding="utf-8") as fh:
                records = [json.loads(line) for line in fh]
            self.assertEqual([r["kind"] for r in records],
                             ["post_commit_comment"])

            # The fixture history holds an earlier failure, so this one
            # is not new: no tracking issue, no re-run, no PR.
            policy_events = [e for e in events if e["event"] == "policy_decision"]
            checked = {e["data"]["action"] for e in policy_events}
            self.assertNotIn("open_tracking_issue", checked)
            self.assertNotIn("rerun_job", checked)

            # The run closed with the expected status.
            self.assertEqual(events[-1]["event"], "run_finished")
            self.assertEqual(events[-1]["data"]["status"], "COMPLETED")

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
