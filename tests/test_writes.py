"""Tests for the agent loop's write behaviour and kill switch.

Runs the production loop (src/main.py run_once) end to end in fixture
mode: writes land in a temp outbox (the fixture-mode end state), so the
tests prove the full job — comment posted, flake re-run, tracking
issue, dependency-pin PR — with zero key and zero network.
"""

import json
import os
import tempfile
import unittest

from src.github_client import GitHubClient
from src.killswitch import KillSwitch
from src.main import run_once
from src.policy import JobCard, PolicyEngine
from src.trace import TraceWriter, verify_trace

REPO = "Lawoley/buildmedic-demo"


def _write_fixture_dir(tmp, log_text, *, earlier_failures=0, with_requirements=False):
    runs = [{
        "id": 7001, "status": "completed", "conclusion": "failure",
        "name": "CI", "html_url": "https://example.invalid/run/7001",
        "head_branch": "main", "head_sha": "abc1234deadbeef",
    }]
    for i in range(earlier_failures):
        runs.append({
            "id": 7000 - i, "status": "completed", "conclusion": "failure",
            "name": "CI", "html_url": "https://example.invalid/old",
            "head_branch": "main", "head_sha": "0000000",
        })
    with open(os.path.join(tmp, "workflow_runs.json"), "w") as fh:
        json.dump(runs, fh)
    with open(os.path.join(tmp, "jobs-7001.json"), "w") as fh:
        json.dump([{"id": 8001, "name": "test", "conclusion": "failure"}], fh)
    with open(os.path.join(tmp, "log-8001.txt"), "w") as fh:
        fh.write(log_text)
    if with_requirements:
        with open(os.path.join(tmp, "file-requirements.txt"), "w") as fh:
            fh.write("requests>=2.0\npytest==8.0\n")


def _run(tmp, client, kill=None):
    policy = PolicyEngine(JobCard(repo=REPO))
    trace = TraceWriter(os.path.join(tmp, "traces"), run_id="wtest")
    run_once(client, trace, policy, kill=kill)
    with open(trace.path, encoding="utf-8") as fh:
        events = [json.loads(line) for line in fh]
    ok, msg = verify_trace(trace.path)
    assert ok, msg
    outbox = []
    if os.path.exists(client.outbox_path):
        with open(client.outbox_path, encoding="utf-8") as fh:
            outbox = [json.loads(line) for line in fh]
    return events, outbox


def _status(events):
    return events[-1]["data"]["status"]


class TestLoopWrites(unittest.TestCase):
    def _client(self, tmp):
        return GitHubClient(
            repo=REPO, fixture_dir=tmp,
            outbox_path=os.path.join(tmp, "outbox.jsonl"),
        )

    def test_broken_test_posts_comment_and_issue_when_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixture_dir(tmp, "FAILED tests/test_x.py::test_y\n1 failed, 3 passed\n")
            events, outbox = _run(tmp, self._client(tmp))
            kinds = [o["kind"] for o in outbox]
            self.assertEqual(kinds, ["post_commit_comment", "create_issue"])
            self.assertEqual(_status(events), "COMPLETED")

    def test_flake_reruns_job_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixture_dir(
                tmp, "requests.exceptions.ConnectionError: ECONNRESET\n",
                earlier_failures=1,
            )
            events, outbox = _run(tmp, self._client(tmp))
            kinds = [o["kind"] for o in outbox]
            self.assertEqual(kinds, ["post_commit_comment", "rerun_job"])
            self.assertEqual(_status(events), "COMPLETED")

    def test_dependency_pin_opens_fix_pr(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixture_dir(
                tmp,
                "ERROR: Could not install packages\n"
                "Could not find a version that satisfies the requirement "
                "requests==2.31.0 (from versions: 2.28.0)\n",
                with_requirements=True,
            )
            events, outbox = _run(tmp, self._client(tmp))
            kinds = [o["kind"] for o in outbox]
            self.assertIn("create_fix_pr", kinds)
            pr = next(o for o in outbox if o["kind"] == "create_fix_pr")
            self.assertEqual(pr["files"], ["requirements.txt"])
            self.assertEqual(_status(events), "COMPLETED")

    def test_recurring_failure_opens_no_issue(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixture_dir(
                tmp, "FAILED tests/test_x.py::test_y\n1 failed, 3 passed\n",
                earlier_failures=1,
            )
            events, outbox = _run(tmp, self._client(tmp))
            kinds = [o["kind"] for o in outbox]
            self.assertEqual(kinds, ["post_commit_comment"])


class TestKillSwitchInLoop(unittest.TestCase):
    def test_kill_after_log_fetch_posts_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixture_dir(tmp, "FAILED tests/test_x.py::test_y\n")
            kill = KillSwitch(path=os.path.join(tmp, "killfile"))

            class KillingClient(GitHubClient):
                def get_job_log(self, job_id):
                    text = super().get_job_log(job_id)
                    kill.request_kill()
                    return text

            client = KillingClient(
                repo=REPO, fixture_dir=tmp,
                outbox_path=os.path.join(tmp, "outbox.jsonl"),
            )
            events, outbox = _run(tmp, client, kill=kill)
            self.assertEqual(_status(events), "KILLED")
            self.assertEqual(outbox, [])
            kinds = [e["event"] for e in events]
            self.assertIn("kill_switch_tripped", kinds)

    def test_kill_before_run_posts_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixture_dir(tmp, "FAILED tests/test_x.py::test_y\n")
            kill = KillSwitch(path=os.path.join(tmp, "killfile"))
            kill.request_kill()
            client = GitHubClient(
                repo=REPO, fixture_dir=tmp,
                outbox_path=os.path.join(tmp, "outbox.jsonl"),
            )
            events, outbox = _run(tmp, client, kill=kill)
            self.assertEqual(_status(events), "KILLED")
            self.assertEqual(outbox, [])


if __name__ == "__main__":
    unittest.main()
