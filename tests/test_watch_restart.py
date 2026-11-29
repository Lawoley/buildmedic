"""Regression tests for the watcher restart seed (Fix 1, 29 Nov).

The bug: watch_loop seeded its seen-set from the run list at startup
(commit a70a518), so a run that FAILED while the watcher was down was
marked seen without ever being handled — bug B's run 46289530208 was
lost exactly this way. The fix seeds from the traces on disk instead:
a run with a trace is skipped, a run without one is processed.

These tests drive the real watch_loop startup path against the
recorded fixtures — not just the seeding helper.
"""

import glob
import json
import os
import tempfile
import unittest

from src.github_client import GitHubClient
from src.killswitch import KillSwitch
from src.main import watch_loop
from src.trace import TraceWriter, traced_run_ids

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
REPO = "Lawoley/buildmedic-demo"
NEWEST_FAILURE = 4821  # newest failed run in the recorded fixtures


def _trace_files(trace_dir):
    return sorted(glob.glob(os.path.join(trace_dir, "run-*.jsonl")))


def _events(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


class TestWatchRestart(unittest.TestCase):
    def _client(self, tmp):
        return GitHubClient(
            repo=REPO,
            fixture_dir=FIXTURES,
            outbox_path=os.path.join(tmp, "outbox.jsonl"),
        )

    def _kill(self, tmp):
        return KillSwitch(path=os.path.join(tmp, "killfile"))

    def test_failure_while_down_is_handled_on_restart(self):
        """No trace for the failed run -> the restarted watcher handles it."""
        with tempfile.TemporaryDirectory() as tmp:
            trace_dir = os.path.join(tmp, "traces")
            os.makedirs(trace_dir)
            handled = watch_loop(
                self._client(tmp), trace_dir, self._kill(tmp),
                interval=0, max_polls=1,
            )
            self.assertEqual(handled, 1)
            files = _trace_files(trace_dir)
            self.assertEqual(len(files), 1)
            detected = [
                e for e in _events(files[0])
                if e["event"] == "failure_detected"
            ]
            self.assertEqual(
                [e["data"]["run_id"] for e in detected], [NEWEST_FAILURE]
            )
            # The diagnosis actually went out (fixture outbox = end state).
            with open(os.path.join(tmp, "outbox.jsonl"),
                      encoding="utf-8") as fh:
                records = [json.loads(line) for line in fh]
            self.assertEqual(
                [r["kind"] for r in records], ["post_commit_comment"]
            )

    def test_handled_run_is_not_rehandled_on_restart(self):
        """A trace recording the run -> restart skips it, no duplicate."""
        with tempfile.TemporaryDirectory() as tmp:
            trace_dir = os.path.join(tmp, "traces")
            prior = TraceWriter(trace_dir, run_id="prior001")
            prior.event("failure_detected", {"run_id": NEWEST_FAILURE})
            prior.close("COMPLETED", "handled before the restart")
            before = _trace_files(trace_dir)

            handled = watch_loop(
                self._client(tmp), trace_dir, self._kill(tmp),
                interval=0, max_polls=2,
            )
            self.assertEqual(handled, 0)
            self.assertEqual(_trace_files(trace_dir), before)
            self.assertFalse(os.path.exists(os.path.join(tmp, "outbox.jsonl")))

    def test_restart_after_real_handling_does_not_repeat(self):
        """Handle once, 'restart' (fresh watch_loop), still handled once."""
        with tempfile.TemporaryDirectory() as tmp:
            trace_dir = os.path.join(tmp, "traces")
            os.makedirs(trace_dir)
            client = self._client(tmp)
            first = watch_loop(
                client, trace_dir, self._kill(tmp), interval=0, max_polls=1
            )
            second = watch_loop(
                client, trace_dir, self._kill(tmp), interval=0, max_polls=1
            )
            self.assertEqual((first, second), (1, 0))
            self.assertEqual(len(_trace_files(trace_dir)), 1)


class TestTracedRunIds(unittest.TestCase):
    def test_collects_only_failure_detected_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            handled = TraceWriter(tmp, run_id="t1")
            handled.event("failure_detected", {"run_id": 4821})
            handled.close("COMPLETED")
            quiet = TraceWriter(tmp, run_id="t2")
            quiet.close("NO_FAILURE", "nothing to do")
            self.assertEqual(traced_run_ids(tmp), {4821})

    def test_tolerates_malformed_lines_and_missing_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "run-20261129-000000-bad.jsonl")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("not json\n")
                fh.write('{"event": "failure_detected", '
                         '"data": {"run_id": 77}}\n')
            self.assertEqual(traced_run_ids(tmp), {77})
            self.assertEqual(
                traced_run_ids(os.path.join(tmp, "nope")), set()
            )


if __name__ == "__main__":
    unittest.main()
