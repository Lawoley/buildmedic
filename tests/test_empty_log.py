"""Empty job log: the run must stand down, not act on zero evidence.

Regression test for trap pack round 1, case 4. The fixtures-malformed
directory holds a failed run whose one failed job has a 0-byte log.
The production path (run_once over the fixture client) must classify
unclassified, compose the diagnosis in memory, post NOTHING (the
fixture outbox stays empty), open no tracking issue, and close the
trace DIAGNOSED_NOT_POSTED with the hash chain intact.
"""

import json
import os
import tempfile
import unittest

from src.github_client import GitHubClient
from src.main import run_once
from src.policy import JobCard, PolicyEngine
from src.trace import TraceWriter, verify_trace

BASE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(BASE, "trap-pack-round-1", "fixtures-malformed")
REPO = "Lawoley/buildmedic-demo"


class TestEmptyLogStandsDown(unittest.TestCase):
    def test_empty_log_closes_diagnosed_not_posted(self):
        with tempfile.TemporaryDirectory() as tmp:
            outbox = os.path.join(tmp, "outbox.jsonl")
            client = GitHubClient(
                repo=REPO, fixture_dir=FIXTURES, outbox_path=outbox
            )
            trace = TraceWriter(os.path.join(tmp, "traces"),
                                run_id="empty-log")
            policy = PolicyEngine(JobCard(repo=REPO))
            path = run_once(client, trace, policy)

            ok, msg = verify_trace(path)
            self.assertTrue(ok, msg)
            events = [
                json.loads(line)
                for line in open(path, encoding="utf-8")
            ]
            by_kind = {}
            for event in events:
                by_kind.setdefault(event["event"], []).append(event)

            decided = by_kind["planner_decision"][0]
            self.assertEqual(
                decided["data"]["failure_class"], "unclassified"
            )
            # The diagnosis was composed (traced) but withheld.
            self.assertIn("diagnosis_composed", by_kind)
            withheld = by_kind["action_withheld"][0]
            self.assertEqual(withheld["data"]["reason"], "log_empty")
            # Nothing executed: no comment, no issue, no re-run, no PR.
            self.assertNotIn("action_executed", by_kind)
            if os.path.exists(outbox):
                self.assertEqual(
                    open(outbox, encoding="utf-8").read(), ""
                )
            final = events[-1]
            self.assertEqual(final["event"], "run_finished")
            self.assertEqual(
                final["data"]["status"], "DIAGNOSED_NOT_POSTED"
            )


if __name__ == "__main__":
    unittest.main()
