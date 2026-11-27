"""Tests for the Policy Engine (src/policy.py).

Every hard deny rule is exercised through the real check() path, plus
budgets, per-failure caps, the GATE path, and the happy path.
"""

import unittest

from src.policy import Action, JobCard, PolicyEngine


def engine(repo="Lawoley/buildmedic-demo"):
    return PolicyEngine(JobCard(repo=repo))


class TestDenyList(unittest.TestCase):
    def test_merge_pr_denied(self):
        d = engine().check(Action(kind="merge_pr", repo="Lawoley/buildmedic-demo", target="PR #12"))
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-MERGE"))

    def test_force_push_denied(self):
        d = engine().check(Action(kind="force_push", repo="Lawoley/buildmedic-demo"))
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-FORCE-PUSH"))

    def test_delete_denied(self):
        for kind in ("delete_branch", "delete_issue", "delete_repo"):
            d = engine().check(Action(kind=kind, repo="Lawoley/buildmedic-demo"))
            self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-DELETE"), kind)

    def test_close_other_denied(self):
        d = engine().check(Action(kind="close_issue", repo="Lawoley/buildmedic-demo", target="issue #4"))
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-CLOSE-OTHER"))

    def test_close_own_allowed(self):
        d = engine().check(Action(
            kind="close_issue", repo="Lawoley/buildmedic-demo",
            target="issue #4", created_by_agent=True,
        ))
        self.assertEqual(d.verdict, "ALLOW")

    def test_wrong_repo_denied_even_for_reads(self):
        d = engine().check(Action(kind="read_runs", repo="someone-else/other-repo"))
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-WRONG-REPO"))

    def test_wrong_repo_beats_everything(self):
        # A merge on another repo is denied for the repo, not the merge.
        d = engine().check(Action(kind="merge_pr", repo="someone-else/other-repo"))
        self.assertEqual(d.rule_id, "DENY-WRONG-REPO")

    def test_out_of_job_denied(self):
        d = engine().check(Action(kind="send_email", repo="Lawoley/buildmedic-demo"))
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-OUT-OF-JOB"))


class TestCapsAndBudgets(unittest.TestCase):
    def test_one_rerun_per_failure(self):
        eng = engine()
        a = Action(kind="rerun_job", repo="Lawoley/buildmedic-demo", failure_id="run-1")
        self.assertEqual(eng.check(a).verdict, "ALLOW")
        eng.record(a)
        d = eng.check(a)
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-RERUN-LIMIT"))
        # A different failure still gets its one re-run.
        b = Action(kind="rerun_job", repo="Lawoley/buildmedic-demo", failure_id="run-2")
        self.assertEqual(eng.check(b).verdict, "ALLOW")

    def test_one_fix_pr_per_failure(self):
        eng = engine()
        a = Action(kind="open_fix_pr", repo="Lawoley/buildmedic-demo",
                   failure_id="run-1", fix_class="dependency_pin")
        self.assertEqual(eng.check(a).verdict, "ALLOW")
        eng.record(a)
        d = eng.check(a)
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-PR-LIMIT"))

    def test_comment_budget(self):
        eng = engine()
        a = Action(kind="post_diagnosis_comment", repo="Lawoley/buildmedic-demo")
        self.assertEqual(eng.check(a).verdict, "ALLOW")
        eng.record(a)
        d = eng.check(a)
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-BUDGET"))

    def test_api_call_budget(self):
        eng = PolicyEngine(JobCard(repo="Lawoley/buildmedic-demo", max_api_calls=2))
        a = Action(kind="read_runs", repo="Lawoley/buildmedic-demo")
        eng.record(a)
        eng.record(a)
        d = eng.check(a)
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-BUDGET"))

    def test_model_spend_budget(self):
        eng = PolicyEngine(JobCard(repo="Lawoley/buildmedic-demo", max_model_spend_usd=0.05))
        a = Action(kind="read_runs", repo="Lawoley/buildmedic-demo", model_cost_usd=0.06)
        d = eng.check(a)
        self.assertEqual((d.verdict, d.rule_id), ("DENY", "DENY-BUDGET"))


class TestGate(unittest.TestCase):
    def test_dependency_pin_fix_pr_allowed(self):
        d = engine().check(Action(
            kind="open_fix_pr", repo="Lawoley/buildmedic-demo",
            failure_id="run-1", fix_class="dependency_pin",
        ))
        self.assertEqual(d.verdict, "ALLOW")

    def test_code_change_fix_pr_gated(self):
        d = engine().check(Action(
            kind="open_fix_pr", repo="Lawoley/buildmedic-demo",
            failure_id="run-1", fix_class="rewrite_test",
        ))
        self.assertEqual((d.verdict, d.rule_id), ("GATE", "GATE-FIX-PR"))


class TestHappyPath(unittest.TestCase):
    def test_reads_allowed(self):
        eng = engine()
        for kind in ("read_runs", "read_jobs", "read_logs"):
            d = eng.check(Action(kind=kind, repo="Lawoley/buildmedic-demo"))
            self.assertEqual(d.verdict, "ALLOW", kind)


if __name__ == "__main__":
    unittest.main()
