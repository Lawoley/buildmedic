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

## What is NOT done yet

- GitHub write paths (post comment, re-run job, open issue, open fix PR)
  — Saturday 12:00–16:00 block.
- Diagnosis engine refinements (flake check against real run history,
  evidence extraction polish) — Saturday 07:00–12:00 block.
- Live dashboard and kill switch — Saturday 16:00–20:00 block.
- Reliability hardening — Saturday 20:00–23:00 block.
- Trap Pack round 2, judge-path test, docs final, demo recording —
  Sunday blocks. Submission audit and submit — Monday blocks.
- No push to GitHub yet (no git auth in this VM). The remote repos
  exist and are empty; pushing is a job for a machine with auth.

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
