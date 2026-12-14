# Development notes

BuildMedic was built for Agentware 2026 (Developer Workflow track). This document summarises how the project was developed and verified; the README covers what the agent does and how to run it.

## Approach

- Safety first: a policy engine enforces a hard deny list in code, every run leaves a hash-chained audit trace, and a kill switch stops a run mid-flight with nothing partial posted.
- Untrusted content: log text, issue bodies and pull-request text are treated as data, never as instructions, and cannot expand the agent's authority.
- Deterministic fallback: with no model key configured, a rule-based planner runs the full loop against recorded fixtures, and the trace records which planner ran.

## Verification

The test suite under `tests/` covers the policy engine, planner, GitHub client write paths, dashboard, trace integrity and resilience cases, including hostile fixtures that attempt to redirect the agent through log and pull-request content. Recorded trap-pack results are kept with the fixtures they were run against.
