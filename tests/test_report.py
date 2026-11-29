"""Post-kill incident reports: sealed from the hash-chained trace.

The headline test runs the production loop (run_once) with a client
that trips the kill switch mid-run, then proves the incident report
exists on disk, describes the halted run honestly, and carries a
chain verification that passes against the trace it came from.
"""

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from src.github_client import GitHubClient
from src.killswitch import KillSwitch
from src.main import run_once
from src.policy import JobCard, PolicyEngine
from src.report import (
    ensure_kill_report,
    latest_report,
    report_dir_for,
    verify_seal,
)
from src.report import main as report_main
from src.trace import TraceWriter, verify_trace

REPO = "Lawoley/buildmedic-demo"
LOG = (
    "FAILED tests/test_x.py::test_y\n"
    "tests/test_x.py:12: AssertionError: assert 3 == 4\n"
    "1 failed, 3 passed\n"
)


def _write_fixture_dir(tmp, log_text):
    runs = [{
        "id": 7001, "status": "completed", "conclusion": "failure",
        "name": "CI", "html_url": "https://example.invalid/run/7001",
        "head_branch": "main", "head_sha": "abc1234deadbeef",
    }]
    with open(os.path.join(tmp, "workflow_runs.json"), "w") as fh:
        json.dump(runs, fh)
    with open(os.path.join(tmp, "jobs-7001.json"), "w") as fh:
        json.dump(
            [{"id": 8001, "name": "test", "conclusion": "failure"}], fh
        )
    with open(os.path.join(tmp, "log-8001.txt"), "w") as fh:
        fh.write(log_text)


def _run(tmp, client, kill=None):
    policy = PolicyEngine(JobCard(repo=REPO))
    trace = TraceWriter(os.path.join(tmp, "traces"), run_id="rtest")
    path = run_once(client, trace, policy, kill=kill)
    return trace, path


def _client(tmp, cls=GitHubClient, **kw):
    return cls(
        repo=REPO, fixture_dir=tmp,
        outbox_path=os.path.join(tmp, "outbox.jsonl"), **kw
    )


def _seal_of(report):
    # Independent recomputation: the sealed body excludes the seal
    # itself and the display-only Markdown latest_report() attaches.
    body = {
        k: v for k, v in report.items()
        if k not in ("seal", "markdown")
    }
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class TestKillDuringRunSealsReport(unittest.TestCase):
    def test_kill_after_log_fetch_produces_sealed_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixture_dir(tmp, LOG)
            kill = KillSwitch(path=os.path.join(tmp, "killfile"))

            class KillingClient(GitHubClient):
                def get_job_log(self, job_id):
                    text = super().get_job_log(job_id)
                    kill.request_kill()
                    return text

            trace, path = _run(tmp, _client(tmp, KillingClient), kill)

            # The run closed KILLED and its chain verifies.
            ok, msg = verify_trace(path)
            self.assertTrue(ok, msg)

            # The report exists, in Markdown and JSON, named for the
            # trace it seals.
            reports_dir = report_dir_for(trace.dir)
            stem = "incident-" + os.path.splitext(
                os.path.basename(path)
            )[0]
            self.assertTrue(
                os.path.exists(os.path.join(reports_dir, stem + ".md"))
            )
            report = latest_report(reports_dir)
            self.assertIsNotNone(report)
            self.assertEqual(report["scope"], "halted_run")
            self.assertEqual(report["stage"], "post_diagnosis_comment")
            self.assertEqual(report["run"]["github_run_id"], 7001)
            self.assertEqual(report["run"]["status"], "KILLED")
            self.assertIsNotNone(report["diagnosis"])
            self.assertGreaterEqual(report["counts"]["decisions"], 3)
            self.assertTrue(report["chain"]["ok"], report["chain"])
            self.assertEqual(
                report["chain"]["head_hash"],
                json.loads(open(path).readlines()[-1])["hash"],
            )
            # The seal recomputes over the canonical body.
            self.assertTrue(verify_seal(report))
            self.assertEqual(report["seal"], _seal_of(report))
            self.assertIn("kill switch tripped", report["markdown"])
            self.assertIn("INTACT", report["markdown"])

    def test_kill_after_comment_records_the_action_taken(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixture_dir(tmp, LOG)
            kill = KillSwitch(path=os.path.join(tmp, "killfile"))

            class CommentThenKill(GitHubClient):
                def post_commit_comment(self, sha, body):
                    outcome = super().post_commit_comment(sha, body)
                    kill.request_kill()
                    return outcome

            trace, path = _run(tmp, _client(tmp, CommentThenKill), kill)
            report = latest_report(report_dir_for(trace.dir))
            self.assertIsNotNone(report)
            self.assertEqual(report["stage"], "open_tracking_issue")
            executed = [a["action"] for a in report["actions_executed"]]
            self.assertEqual(executed, ["post_diagnosis_comment"])
            self.assertTrue(report["chain"]["ok"])


class TestIdleKillReport(unittest.TestCase):
    def test_idle_trip_reports_recent_activity_honestly(self):
        with tempfile.TemporaryDirectory() as tmp:
            trace_dir = os.path.join(tmp, "traces")
            trace = TraceWriter(trace_dir, run_id="oldrun")
            trace.event("failure_detected", {"run_id": 4821})
            trace.close("COMPLETED", "earlier run")
            kill = KillSwitch(path=os.path.join(tmp, "killfile"))
            kill.request_kill()

            reports_dir = report_dir_for(trace_dir)
            report = ensure_kill_report(trace_dir, reports_dir, kill.path)
            self.assertEqual(report["scope"], "idle")
            self.assertEqual(report["kind"], "idle")
            self.assertEqual(len(report["recent_activity"]), 1)
            self.assertEqual(
                report["recent_activity"][0]["run_id"], 4821
            )
            self.assertTrue(report["chain"]["ok"])
            # Idempotent: the same trip does not mint a second report.
            again = ensure_kill_report(trace_dir, reports_dir, kill.path)
            self.assertEqual(again["generated_at"],
                             report["generated_at"])
            files = [f for f in os.listdir(reports_dir)
                     if f.endswith(".json")]
            self.assertEqual(len(files), 1)


class TestReportCli(unittest.TestCase):
    def test_cli_prints_report_for_a_past_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixture_dir(tmp, LOG)
            trace, path = _run(tmp, _client(tmp))
            out = io.StringIO()
            with redirect_stdout(out):
                rc = report_main([path])
            self.assertEqual(rc, 0)
            text = out.getvalue()
            self.assertIn("# BuildMedic incident report", text)
            self.assertIn("7001", text)
            self.assertIn("INTACT", text)

    def test_tampered_trace_fails_chain_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            trace_dir = os.path.join(tmp, "traces")
            trace = TraceWriter(trace_dir, run_id="tamper")
            trace.event("failure_detected", {"run_id": 1})
            path = trace.close("COMPLETED", "clean")
            with open(path, "a", encoding="utf-8") as fh:
                fh.write('{"seq": 99, "event": "forged"}\n')
            ok, _ = verify_trace(path)
            self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
