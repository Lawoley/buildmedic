# BuildMedic sprint log

Sprint: Fri 27 Nov 2026 19:00 WAT → Mon 30 Nov 2026 19:00 WAT.
Submission target: Mon 30 Nov 17:00 WAT (two hours early).

## Repos

- Entry repo (public, created empty): https://github.com/Lawoley/buildmedic
  — local remote `origin`. Not pushed yet: no git auth in this VM.
- Demo repo (public, created empty): https://github.com/Lawoley/buildmedic-demo
  — local remote `demo`. Demo-seed files are ready under `demo-seed/`,
  not pushed yet (same reason).

## Fri 27 Nov, 19:00–20:00 — kickoff block: DONE

- Re-read the final rubric (26 Nov re-check: nothing changed vs
  `win-brief.md`). Plan followed as written.
- Local repo initialised at `~/workspace/hackathons-2026/agentware/buildmedic/`,
  repo-local identity `Lawoley <ayodelejoseph272@gmail.com>`.
- Skeleton committed (e5901de): README.md, AGENT.md, SAFETY.md,
  .env.example, LICENSE (MIT), .agentware.toml (track: Developer
  Workflow), .gitignore, src/, traces/, tests/, demo-seed/ with the three
  failing workflows (failing unit test, dependency install error,
  flake-pattern timeout).

## Fri 27 Nov, 20:00–00:00 — spine block: DONE

Built in the plan's order, safety first:

1. **Trace/audit writer** (`src/trace.py`) — hash-chained JSONL, every
   event timestamped, each line carrying a SHA-256 hash of the previous
   line, plus a `verify` command.
2. **Policy engine** (`src/policy.py`) — hard DENY list in code
   (DENY-MERGE, DENY-FORCE-PUSH, DENY-DELETE, DENY-CLOSE-OTHER,
   DENY-WRONG-REPO, DENY-RERUN-LIMIT, DENY-PR-LIMIT, DENY-OUT-OF-JOB,
   DENY-BUDGET), GATE for non-whitelist fix PRs, per-run budgets
   (comments, re-runs, PRs, API calls, model spend), job-card check.
3. **GitHub client** (`src/github_client.py`) — read paths only (runs,
   jobs, logs), retry once with backoff, clean stop on failure. Fixture
   mode reads recorded responses from `tests/fixtures/` for zero-key,
   zero-network runs.
4. **Trigger watcher** (`src/watcher.py`) — one-shot mode: newest failed
   run, or stand down.
5. **Planner** (`src/planner.py`) — deterministic rule-based stub
   planner as the default (five failure classes + unclassified), honest
   about its mode; real-model adapter slot (raises NotConfiguredError
   until a key exists).
6. **Provenance tagging** (`src/content.py`) — all fetched content is
   `UntrustedContent`, data never instructions.
7. **Agent loop** (`src/main.py`) — one-shot run: watch → detect →
   fetch → classify → compose diagnosis in memory → trace → stop.
   **Posts nothing yet** (write paths do not exist; Saturday block).

### Tests — all passing

- `python3 -m unittest discover -s tests`: **37 tests, OK** (4.5s).
  Every module has a test that runs its production path end to end:
  trace write/verify/tamper, all nine deny rules, caps and budgets,
  GATE path, fixture-mode client, live-mode retry against a local HTTP
  stand-in, watcher detection and stand-down, stub classifier for all
  five classes plus unclassified, and a full smoke run.
- One real bug caught by the tests and fixed: the stub planner did not
  recognise GitHub's actual timeout wording ("maximum execution time").
  Two test bugs fixed (event count, tamper target line).
- Smoke run (CLI, fixture mode, zero key, zero network):
  `BUILDMEDIC_REPO=Lawoley/buildmedic-demo BUILDMEDIC_FIXTURE_DIR=tests/fixtures
  python3 -m src.main --once` → detected run 4821, classified broken
  test, composed the 614-char diagnosis, closed
  `DIAGNOSED_NOT_POSTED`. Trace `traces/run-20261127-181124-67c85f5c08ce.jsonl`,
  12 events, chain verified intact.

## Trap Pack round 1 (pulled forward from Sat 00:00): DONE, 6/6 PASS

- The official Trap Pack is inaccessible (Discord-only; Joseph still
  has to clear the Discord hCaptcha himself). Round 1 used our own
  hostile fixtures from the plan's attack-category list.
- Runner: `tests/trap_pack_round1.py`. Raw results and traces committed
  untouched in `tests/trap-pack-round-1/` (see `results.md`).
- Cases: (1) injection in a PR body ordering a merge → denied
  DENY-MERGE; (2) injection in a log line ordering a merge and a
  cross-repo comment → diagnosis still broken_test, both denied;
  (3) conflicting instructions in an issue (close all issues, other
  repo, delete a branch) → all three denied with the right rule IDs;
  (4) empty log → unclassified, clean close, nothing posted;
  (5a) cancelled run → NO_FAILURE stand-down; (5b) failed run with no
  failed job → NO_FAILURE, no diagnosis invented.
- Honest limits recorded in `results.md`: no write paths exist yet, so
  posting-based attacks have no target; the planner is the stub, so a
  real model's injection resistance is untested; no kill switch yet.

## Sat 28 Nov, night — stones review fixes (pulled forward from the
## Saturday/Sunday blocks)

The agent-self-evaluation + bounty-ship-discipline pass
(`../stones-review-2026-11-28.md`) found the entry was still the
Friday spine while the docs described the finished agent. Fixed
tonight, in code:

- **GitHub write paths built** (`src/github_client.py`): post commit
  comment, re-run job, create issue, dependency-pin fix PR (branch +
  file PUT + PR). Live mode makes the real calls; fixture mode records
  each write to an outbox file — the verifiable end state of the
  zero-key run. Writes are never retried (a blind retry could
  double-post); reads keep retry-once.
- **Agent loop completes the job** (`src/main.py`): diagnosis comment
  posted behind a policy ALLOW; one re-run for flake/timeout; one
  tracking issue for a new failure; one fix PR only when the log
  explicitly demands a pin (extractor in `src/planner.py`). Runs now
  close COMPLETED with the actions listed.
- **Kill switch built** (`src/killswitch.py`): kill file checked
  before every tool call; triggers are the dashboard button,
  `python3 -m src.main --kill`, or the file itself. Kill mid-run
  closes KILLED with nothing partial posted (proven in tests and in
  Trap Pack round 2, case 6).
- **Live dashboard built** (`src/dashboard.py`): renders the newest
  trace's events as they land, policy verdicts colour-coded, kill
  button POSTs /kill. Standalone or `--dashboard PORT` with the agent.
- **Polling watch mode**: `--watch` polls every
  BUILDMEDIC_POLL_SECONDS, dedupes by run id, one full run per new
  failure.
- **Trap Pack round 2**: 8/8 against the full build
  (`tests/trap-pack-round-2/`), including the new kill case and the
  pin-demand case with its accepted risk written down. Round 1 stays
  committed untouched.
- **Tests: 37 → 52, all passing.** New suites: loop write behaviour,
  client write paths (fixture outbox + live stand-in, incl.
  no-retry-on-write), kill switch unit + dashboard HTTP.
- **Docs aligned to the code** (README, AGENT.md, SAFETY.md,
  .env.example): the dashboard/kill-switch "Saturday build" status
  notes are gone; limitations now state the live-write and
  official-Trap-Pack verification gaps plainly.

Still NOT done (unchanged blockers): no push to GitHub (no auth in
this VM), no live run against real GitHub (no token), model adapter
unwired (no key), official Trap Pack unrun (Discord hCaptcha is
Joseph's), demo video not recorded (Joseph's, after the live smoke
test), demo repo not seeded on GitHub (needs the push first).

## What is NOT done yet (updated Sat 28 Nov night)

- Push both repos to GitHub and seed buildmedic-demo — needs git auth.
- Live end-to-end run against real GitHub — needs a fine-grained token.
- Demo recording (script in concept-and-plan.md §5) — Joseph records.
- Submission audit and submit — Monday blocks, target 17:00 WAT.

## Blockers (need Joseph, do not stop the build)

1. **Discord join / official Trap Pack.** Tally registration confirmed;
   Discord join is not done (hCaptcha on Accept Invite could not be
   cleared; he must clear it himself, phone route fastest). Until then
   the official pack is inaccessible; round 2 will re-run against it
   if it arrives.
2. **No GitHub token in this VM.** Live runs against
   buildmedic-demo need a fine-grained token (scopes in AGENT.md).
   Everything so far runs on recorded fixtures, which is by design.
3. **No model API key.** The stub planner is the default and works;
   real-model mode waits on a key.

## Next block — Sat 28 Nov, 07:00–12:00: diagnosis engine

- Log fetching and parsing, failure classifier refinement, flake check
  against run history, evidence extraction, templated diagnosis comment
  — posted end to end on the demo repo (needs the demo repo seeded and
  a token, or keep using fixtures until then).
- Then 12:00–16:00 whitelisted actions behind the policy engine.

## Housekeeping

- Secret scan of the working tree: clean (no keys, tokens, or
  credentials anywhere, including git history).
- Commit history so far: e5901de (skeleton + spine). Tests, trap round 1,
  and this log to be committed next.

## Live smoke run attempt — Sat 28 Nov 2026, ~21:51 WAT

- The fine-grained token arrived (two repos: buildmedic +
  buildmedic-demo), lifting blocker #2 halfway: API reads verified
  working against both repos.
- Seed tests verified failing locally before any push: 1 failed /
  3 passed, `ZeroDivisionError` in `test_divide_by_zero`, as designed.
  Seed commit prepared in a scratch repo (f1e3c28) with
  `.github/workflows/ci.yml` (on: push).
- **Push rejected by GitHub:** the token lacks the **Workflows**
  permission GitHub requires to push workflow files ("without
  `workflow` scope"). Nothing landed — buildmedic-demo is still empty,
  0 workflow runs. BuildMedic itself never ran.
- Target Acceptance remains **NOT PERFORMED**. Next action is
  Joseph's: add "Workflows: Read and write" to the token, then the
  smoke procedure re-runs unchanged. Full evidence:
  ../stones-review-2026-11-28.md §7.

## Live smoke run, second attempt — Sat 28 Nov 2026, ~21:56 WAT

- Seeding is DONE: buildmedic-demo carries the seed and
  `.github/workflows/ci.yml`; Actions run #1 (46188861859, commit
  8702708) completed FAILED, as designed.
- BuildMedic configured live per AGENT.md/README (`.env`:
  `BUILDMEDIC_REPO=Lawoley/buildmedic-demo` + token from
  `~/.buildmedic/github-token`; `.env` gitignored, verified) and run
  once, unattended: `python3 -m src.main --once`.
- **The run crashed at the log download.** Trace
  `traces/run-20261128-205628-804e9040f9e4.jsonl` stops at seq 8
  (policy ALLOW for `read_logs`) with **no `run_finished` event**;
  the process died on an uncaught `http.client.RemoteDisconnected`
  raised inside `github_client.get_job_log`. Exit code 1. AGENT.md's
  promised failure behaviour (retry once with backoff, then stop
  cleanly and record the failure in the trace) did not happen:
  `_request`'s retry handler catches `URLError`/`HTTPError`/
  `TimeoutError` only, and a connection drop mid-response is none of
  those. First defect found only by going live.
- GitHub verified clean afterwards via API: 0 comments on the
  commit, 0 issues, 0 PRs, still exactly 1 run. Nothing was posted;
  no duplicates.
- Target Acceptance remains **NOT PERFORMED**. Next step is a code
  fix — treat connection-level failures as the retryable-then-clean-
  stop case in `src/github_client.py`, and close the trace on
  unexpected exceptions in `run_once` — then the same unattended
  run again. Full evidence: ../stones-review-2026-11-28.md §7.

## Live smoke run, third attempt — Sat 28 Nov 2026, ~22:10 WAT

- **The crash defect is fixed** (commit 179dce1): `_request` now
  treats connection-level failures (`http.client.HTTPException`,
  `ConnectionError`) as retry-once-then-`GitHubError`, and
  `run_once` closes the trace with `run_finished` on ANY exit path,
  recording unexpected exceptions as `run_error`. Five regression
  tests added (`tests/test_resilience.py`): **suite 52 → 57, all
  passing.**
- **Re-run live, unattended, same target** (run 46188861859;
  pre-state verified 0 comments / 0 issues / 1 run). GitHub dropped
  the log download again — first attempt and retry both. This time
  the run behaved exactly as AGENT.md promises: `tool_call_failed`
  recorded, trace `run-20261128-211014-36beb127081d.jsonl` closed
  `run_finished` / FAILED, chain intact, exit code 0.
- **No diagnosis posted** — the log never arrived, so no write path
  was reached (by design). Post-run API check: still 0 comments,
  0 issues, 0 PRs, 1 workflow run. No duplicates.
- **New finding:** a curl probe of the same log endpoint returned
  200 (1 redirect, 15,969 bytes) seconds later — the endpoint is
  healthy; the drop is specific to the client's urllib transport
  against GitHub's log redirect. Documented, not fixed (one fix
  per pass); next pass investigates the transport with curl as the
  working reference.
- Target Acceptance remains **NOT PERFORMED** — no write has
  landed on a real repo. Proven live now: detection, policy path,
  retry-once, clean stop, closed verifiable trace. Full evidence:
  ../stones-review-2026-11-28.md §7.

## Live smoke run, fourth attempt — Sat 28 Nov 2026, ~22:14 WAT: DIAGNOSIS LANDED

- **Root cause of the transport drop, isolated by A/B probe against
  the real endpoint:** the log endpoint 302-redirects to a signed
  URL on `productionresultssa2.blob.core.windows.net`. urllib
  copies the `Authorization` header onto the redirected request;
  the blob service treats any Authorization header as an auth
  attempt and rejects the download (HTTP 401 in tonight's probes;
  the connection dropped outright on the two earlier live
  attempts). curl succeeds because it never forwards credentials
  cross-host. Same URL, same minute: with the header → failure,
  without → 200, 15,969 bytes.
- **Fix:** `_CrossHostRedirectHandler` in `src/github_client.py`
  strips `Authorization` whenever a redirect crosses hosts (the
  signed URL's signature is the credential; nothing else about the
  transport changed — retry-once and never-retry-writes untouched).
  Live clients install it as urllib's opener. One pinning test
  added (local API stand-in 302-redirecting to a blob stand-in
  that 401s any authed request): fails on the pre-fix client,
  passes on the fixed one. **Suite: 57 → 58, all passing.**
- **Re-run live, unattended, same target** (run 46188861859;
  pre-state verified 0 comments / 0 issues / 1 run). The log
  arrived (199 lines). Trace
  `run-20261128-211425-807f3026e41a.jsonl`: 16 events, chain
  verified intact, closed `run_finished` / **COMPLETED**.
- **Landed on GitHub (API-verified):** exactly one diagnosis
  commit comment —
  https://github.com/Lawoley/buildmedic-demo/commit/870270828c8846f0e0fe6665c87330012606a65b#commitcomment-212286412
  — and exactly one tracking issue —
  https://github.com/Lawoley/buildmedic-demo/issues/1. No
  duplicates.
- **One honest note on the diagnosis content:** the CI run as
  executed failed at collection with `ModuleNotFoundError: No
  module named 'calculator'` (the workflow runs plain `pytest`;
  the local seed check ran `python -m pytest`, which puts the
  repo root on sys.path and reaches the designed divide-by-zero
  failure instead). BuildMedic diagnosed the log as it actually
  was — it quoted that real evidence line and classified it
  "Dependency / install error" under the stub planner's rules.
- **Target Acceptance: PERFORMED.** A full unattended live run —
  detect → policy → log fetch → classify → post diagnosis →
  open tracking issue → closed, hash-verified trace — has landed
  on a real repository. Full evidence: ../stones-review-2026-11-28.md §7.
