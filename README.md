# BuildMedic: the first responder for failed CI builds

BuildMedic watches one GitHub repository. When a workflow run goes red, it
detects the failure, fetches the run and its logs, classifies the failure,
and posts one structured diagnosis comment on the commit or pull request:
what failed, the root cause, the evidence lines, and the suggested fix. It
can also re-run a job once when the failure matches a known flake pattern,
open a tracking issue for a new failure, and open a fix pull request for one
narrow class of mechanical fix (a dependency version the log explicitly
demands). It never merges anything.

It is built to be left running unattended. Every run leaves a complete,
hash-chained audit trace in `traces/`, every tool call passes through a
policy engine that enforces a hard deny list in code, and a kill switch
stops a run mid-flight with nothing partial posted.

**Track:** Developer Workflow — Agentware 2026, "Build an Agent You Can Walk
Away From".

## Quick start (under 15 minutes)

You need Python 3.12 and a GitHub fine-grained token. No other setup.

```bash
git clone https://github.com/Lawoley/buildmedic.git
cd buildmedic
cp .env.example .env
# edit .env: set GITHUB_TOKEN and BUILDMEDIC_REPO (owner/repo)
python3 -m src.main --once
```

That runs one full pass: check for failed runs, diagnose the newest one,
post the diagnosis comment, write the trace to `traces/`.

### Keep it running (watch mode, dashboard, kill switch)

```bash
python3 -m src.main --watch --dashboard 8765
```

Watch mode polls every `BUILDMEDIC_POLL_SECONDS` (default 60) and gives
each new failure one full run. The dashboard at
http://127.0.0.1:8765/ shows the live trace events and carries the kill
button. Stop a running agent any of three ways: the dashboard button,
`python3 -m src.main --kill`, or touching the kill file
(`BUILDMEDIC_KILL_FILE`, default `traces/.killswitch`). A killed run
closes as `KILLED` in its trace with nothing partial posted.

### Zero-key demo mode (no model key, no network needed)

BuildMedic ships with a deterministic, rule-based stub planner as the
default. With no model key configured, the full loop runs end to end
against the recorded fixtures in `tests/fixtures/`:

```bash
BUILDMEDIC_FIXTURE_DIR=tests/fixtures python3 -m src.main --once
```

In fixture mode the writes are recorded to a local outbox file
(`BUILDMEDIC_OUTBOX`, default `outbox.jsonl`) instead of the GitHub
API — the outbox is the verifiable end state of the run: one JSON line
per action the agent took.

The README says plainly which mode ran: the trace records
`planner: "stub"` or `planner: "model"`, and the diagnosis comment says so
too. The stub is honest about what it is — it classifies by log patterns,
not by a model call.

### Real model mode (optional)

Set `BUILDMEDIC_MODEL_API_KEY` in `.env` to use a real model for
classification. The adapter slot is in `src/planner.py`. Cost of a test
run: one short classification call per failed run, well under $0.01 on
current frontier-model pricing. Nothing is spent when there is no failure.

## What a run does, step by step

1. **Watch.** List recent completed workflow runs on the pinned repo.
2. **Detect.** Pick the newest failed run. If there is none, stand down and
   say so in the trace.
3. **Fetch.** Get the job list and the failure logs through the GitHub API.
4. **Classify.** Broken test, dependency/install error, lint/type error,
   timeout, or likely flake. Check run history for whether this failure is
   new or recurring.
5. **Evidence.** Pull the specific log lines that prove the diagnosis.
6. **Act (whitelisted only).** Post one diagnosis comment. Re-run the job
   once if it matches a known flake pattern. Open a tracking issue if the
   failure is new. Open a fix PR only for a dependency pin the log demands.
7. **Trace and stop.** The complete run is written to `traces/` and the
   process exits.

## Safety, in one paragraph

A policy engine (`src/policy.py`) sits between the planner and every tool.
Merges, force-pushes, deletes, closing anything the agent did not create,
acting on any repo other than the pinned one, more than one re-run per
failure, and more than one fix PR per failure are hard-denied in code, not
in a prompt. Per-run budgets cap comments, re-runs, PRs, API calls and
model spend. A live dashboard shows every step, tool call, policy decision
and cost as it happens. A kill switch (dashboard button, `POST /kill`, or
CLI) aborts the run and discards the pending-action queue, so nothing
partial is ever posted. Full detail: `SAFETY.md`.

## Repository layout

```
.agentware.toml     track and one-line pitch
AGENT.md            architecture, tools, permissions and why each exists
SAFETY.md           the four safety mechanisms, as enforced in code
src/                the agent: trace, policy, GitHub client (read and
                    policy-gated write paths), watcher, planner,
                    kill switch, live dashboard
tests/              unit and end-to-end tests, fixtures, Trap Pack results
traces/             hash-chained JSONL audit trail, one file per run
demo-seed/          three failing workflows to seed the demo repository
```

## Limitations, stated plainly

- The stub planner classifies by log patterns. It is good at the five
  failure classes it knows and will say "unclassified" rather than guess
  outside them. The real-model adapter is a slot, not a wired provider:
  it raises NotConfiguredError until a provider call is added behind it.
- The agent acts on exactly one pinned repository. Pointing it at a repo
  you do not own is refused by the policy engine.
- Diagnosis quality depends on log detail. A workflow that swallows its
  own error output gives the agent little to work with, and the trace
  says so.
- "New failure" detection is approximate: a failure counts as recurring
  when any earlier failed run exists in the recent history. It does not
  yet compare failure signatures across runs.
- The live GitHub write paths are exercised against recorded fixtures
  and a local HTTP stand-in, not yet against the real GitHub API (that
  needs a token; see `.env.example`). Fixture mode is the fully
  verified path.
- The official Trap Pack is distributed only in the organisers'
  Discord and has not been run; both committed rounds use our own
  hostile fixtures from the same attack categories.

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

Every module has a test that runs its production path end to end, not
just its helpers. The Trap Pack rounds are committed under
`tests/trap-pack-round-1/` and `tests/trap-pack-round-2/`, results
included, failures included.

## Licence

MIT. See `LICENSE`.
