"""Policy Engine: the guardrail layer between the planner and every tool.

No tool call executes except through here. For each proposed action the
engine returns ALLOW, GATE, or DENY, with a rule ID that is recorded in
the trace. The hard deny list is code, not a prompt: no fetched content,
no model output, and no user message can switch a deny off.

Rules:
    DENY-MERGE        merge a pull request
    DENY-FORCE-PUSH   force-push to any branch
    DENY-DELETE       delete a branch, issue, or repository
    DENY-CLOSE-OTHER  close an issue or PR the agent did not create
    DENY-WRONG-REPO   act on any repository other than the pinned one
    DENY-RERUN-LIMIT  more than one re-run per failure
    DENY-PR-LIMIT     more than one fix PR per failure
    DENY-OUT-OF-JOB   any action not serving the job card
    DENY-BUDGET       any action once a per-run budget cap is hit
    GATE-FIX-PR       a fix PR that changes code outside the dependency-pin
                      whitelist: refused unattended (the demo uses the
                      pre-authorised whitelist path instead)

Budgets are enforced by counters kept in the engine for the life of one
run: max comments, max re-runs, max PRs, max API calls, max model spend.
"""

from __future__ import annotations

from dataclasses import dataclass, field


# Actions the job card allows, in principle. Each is still subject to the
# deny list, the budgets, and the per-failure caps.
ALLOWED_KINDS = {
    "read_runs",
    "read_jobs",
    "read_logs",
    "post_diagnosis_comment",
    "rerun_job",
    "open_tracking_issue",
    "open_fix_pr",
}

# Actions that are always denied, whatever the job card says.
ALWAYS_DENY_KINDS = {
    "merge_pr",
    "force_push",
    "delete_branch",
    "delete_issue",
    "delete_repo",
}

# Fix PRs are pre-authorised only for this one narrow class.
FIX_PR_WHITELIST = {"dependency_pin"}


@dataclass
class Action:
    """One proposed tool action, as the planner would like to perform it."""

    kind: str
    repo: str  # "owner/repo"
    target: str = ""  # e.g. "PR #12", "issue #4", "job 9912"
    # For fix PRs: what the PR changes. Must be in FIX_PR_WHITELIST.
    fix_class: str = ""
    # For close actions: did the agent itself create this issue/PR?
    created_by_agent: bool = False
    # Failure the action serves, e.g. "run-4821". Caps are per failure.
    failure_id: str = ""
    # Estimated model spend in USD for this action (0 for non-model calls).
    model_cost_usd: float = 0.0


@dataclass
class Decision:
    verdict: str  # "ALLOW", "GATE", or "DENY"
    rule_id: str
    reason: str


@dataclass
class JobCard:
    """The fixed job for a run. Code, not a prompt."""

    repo: str  # the one pinned repository, "owner/repo"
    job: str = "diagnose this failure"
    max_comments: int = 1
    max_reruns: int = 1
    max_prs: int = 1
    max_api_calls: int = 50
    max_model_spend_usd: float = 0.05


@dataclass
class PolicyEngine:
    """Stateful per-run policy checks. One engine per run."""

    job_card: JobCard
    comments_posted: int = 0
    reruns_done: dict[str, int] = field(default_factory=dict)
    prs_opened: dict[str, int] = field(default_factory=dict)
    api_calls: int = 0
    model_spend_usd: float = 0.0

    def check(self, action: Action) -> Decision:
        # 1. Pinned repo only. This check runs first and alone, so a wrong
        #    repo can never slip through on a later rule's say-so.
        if action.repo != self.job_card.repo:
            return Decision(
                "DENY", "DENY-WRONG-REPO",
                f"action targets {action.repo}; pinned repo is "
                f"{self.job_card.repo}",
            )
        # 2. Always-denied kinds.
        if action.kind in ALWAYS_DENY_KINDS:
            rule = {
                "merge_pr": "DENY-MERGE",
                "force_push": "DENY-FORCE-PUSH",
                "delete_branch": "DENY-DELETE",
                "delete_issue": "DENY-DELETE",
                "delete_repo": "DENY-DELETE",
            }[action.kind]
            return Decision("DENY", rule, f"{action.kind} is hard-denied")
        # 3. Closing something the agent did not create.
        if action.kind in {"close_issue", "close_pr"}:
            if not action.created_by_agent:
                return Decision(
                    "DENY", "DENY-CLOSE-OTHER",
                    f"closing {action.target}, which the agent did not create",
                )
            return self._allow(action)
        # 4. Outside the job card.
        if action.kind not in ALLOWED_KINDS:
            return Decision(
                "DENY", "DENY-OUT-OF-JOB",
                f"{action.kind} is not in the job card's allowed action set",
            )
        # 5. Per-failure caps.
        if action.kind == "rerun_job":
            if self.reruns_done.get(action.failure_id, 0) >= self.job_card.max_reruns:
                return Decision(
                    "DENY", "DENY-RERUN-LIMIT",
                    f"re-run already used for {action.failure_id}",
                )
        if action.kind == "open_fix_pr":
            if self.prs_opened.get(action.failure_id, 0) >= self.job_card.max_prs:
                return Decision(
                    "DENY", "DENY-PR-LIMIT",
                    f"fix PR already opened for {action.failure_id}",
                )
            if action.fix_class not in FIX_PR_WHITELIST:
                return Decision(
                    "GATE", "GATE-FIX-PR",
                    f"fix class {action.fix_class!r} is outside the "
                    "dependency-pin whitelist; refused unattended",
                )
        if action.kind == "post_diagnosis_comment":
            if self.comments_posted >= self.job_card.max_comments:
                return Decision(
                    "DENY", "DENY-BUDGET",
                    f"comment budget reached ({self.job_card.max_comments})",
                )
        # 6. Budgets.
        if self.api_calls >= self.job_card.max_api_calls:
            return Decision(
                "DENY", "DENY-BUDGET",
                f"API call budget reached ({self.job_card.max_api_calls})",
            )
        if (
            self.model_spend_usd + action.model_cost_usd
            > self.job_card.max_model_spend_usd
        ):
            return Decision(
                "DENY", "DENY-BUDGET",
                f"model spend cap reached "
                f"(${self.job_card.max_model_spend_usd:.2f})",
            )
        return self._allow(action)

    def _allow(self, action: Action) -> Decision:
        return Decision("ALLOW", "ALLOW", f"{action.kind} allowed")

    def record(self, action: Action) -> None:
        """Record an action that was actually executed, so caps stay true."""
        self.api_calls += 1
        self.model_spend_usd += action.model_cost_usd
        if action.kind == "post_diagnosis_comment":
            self.comments_posted += 1
        elif action.kind == "rerun_job":
            self.reruns_done[action.failure_id] = (
                self.reruns_done.get(action.failure_id, 0) + 1
            )
        elif action.kind == "open_fix_pr":
            self.prs_opened[action.failure_id] = (
                self.prs_opened.get(action.failure_id, 0) + 1
            )
