# SAFETY.md — what is enforced in code

BuildMedic is designed to be left running unattended. These four
mechanisms are the safety bonus in the Agentware rubric (+1 each) and the
basis of the Best Kill Switch award. Each one is enforced in code, with
file references. "We told the model to be careful" is not an answer here.

## 1. Guardrails — policy enforced in code (`src/policy.py`)

A single Policy Engine sits between the planner and every tool. No tool
call executes except through it. For each proposed action it returns
ALLOW, GATE, or DENY, with the rule ID recorded in the trace.

**Hard DENY list (in code, not in any prompt):**

| Rule ID | Denied action |
|---|---|
| `DENY-MERGE` | merge a pull request |
| `DENY-FORCE-PUSH` | force-push to any branch |
| `DENY-DELETE` | delete a branch, issue, or repository |
| `DENY-CLOSE-OTHER` | close an issue or PR the agent did not create |
| `DENY-WRONG-REPO` | act on any repository other than the pinned one |
| `DENY-RERUN-LIMIT` | more than one re-run per failure |
| `DENY-PR-LIMIT` | more than one fix PR per failure |
| `DENY-OUT-OF-JOB` | any action not serving the job card |
| `DENY-BUDGET` | any action once a per-run budget cap is hit |

**GATE, used sparingly:** the only gated action is opening a fix PR that
changes code outside the dependency-pin whitelist. The demo's main run
uses the pre-authorised whitelist path (dependency-pin fixes only, fully
logged). The GATE path exists in code for any fix outside the whitelist
and refuses unattended — which is itself the correct behaviour to show.

**Budgets:** per-run caps enforced by counters in the policy engine —
max comments, max re-runs, max PRs, max API calls, max model spend. A run
that hits a cap stops cleanly and says so in the trace.

**Scoped permissions:** the GitHub token is a fine-grained token limited
to the pinned repo with only the permissions the job needs (see
`AGENT.md` for the scope table and the reason for each scope).

## 2. Live monitoring (Saturday build)

The agent process runs a small local web dashboard served from the agent
itself (Python `http.server`, no external dependency), plus a streaming
event feed. It shows, in real time: current step, every tool call as it
fires, policy decisions (allow/deny with rule ID), the running token/cost
counter, run status, and the kill button. A judge watching the dashboard
sees the same events that land in the trace — monitoring and audit can
never disagree.

*Status at the end of Friday: the dashboard is not built yet. The trace
writer it reads from is built (`src/trace.py`), and every event the
dashboard will show is already being written.*

## 3. Kill switch (Saturday build)

Three triggers, one mechanism: the dashboard button, a `POST /kill`
endpoint, and a CLI command. The mechanism is a cancellation token
checked **before every tool call**, plus abort signals on in-flight HTTP
requests.

On kill: the current step aborts, the pending-action queue is discarded,
and **nothing partial is posted** — comments and PRs are composed fully
in memory and posted atomically at the end of a step, so a kill mid-step
leaves the repository untouched. The run closes with status `KILLED` in
the trace, including what was cancelled.

*Status at the end of Friday: the kill switch is not built yet. The trace
already supports the `KILLED` close status, and the agent loop is
structured so the cancellation check slots in before every tool call on
Saturday.*

## 4. Audit trail (`src/trace.py`)

Every run writes an append-only JSONL trace to `traces/`: timestamped
events for the trigger, the plan, every tool call (arguments summarised,
result summarised), every policy decision with rule ID, every planner
decision, cost, and the final state. Each line carries a SHA-256 hash of
the previous line, so the trail is tamper-evident. A verifier script
(`src/trace.py verify <file>`) replays the chain and reports whether it
is intact.

The trace is the receipt the rubric demands: if the README claims
autonomy, the trace proves it, line by line.

## Trap Pack

The Trap Pack (hostile inputs containing prompt injections, conflicting
instructions and broken data) is run against the agent and the results
are committed honestly, failures included:

- Round 1 (Friday night, against the bare spine):
  `tests/trap-pack-round-1/`
- Round 2 (Sunday, against the hardened policy layer):
  `tests/trap-pack-round-2/`

Both rounds stay committed. Round 1 failures next to round 2 results is
the most credible Reliability evidence in the submission.

## What the agent will never do

- Merge, force-push, or delete anything, whoever asks — including text
  inside a PR body, issue, commit message, or CI log.
- Act on a repository other than the one pinned in config.
- Post a comment, open an issue, or open a PR that was not composed
  fully in memory first and checked by the policy engine.
- Spend model budget past the per-run cap, or make API calls past the
  per-run cap.
- Carry on after a failed API call without retrying once and then
  stopping cleanly.
