# Demo repository seed — buildmedic-demo

Copy these files into the empty `buildmedic-demo` repository
(https://github.com/Lawoley/buildmedic-demo) to seed it with three
failing workflows:

1. **Failing unit test** — `.github/workflows/ci.yml` runs pytest; the
   `test_divide_by_zero` test in `tests/test_calculator.py` fails with a
   `ZeroDivisionError`.
2. **Dependency install error** — `.github/workflows/dependency-error.yml`
   tries to install `requests==99.99.99`, a version that does not exist.
3. **Flake-pattern timeout** — `.github/workflows/flake-timeout.yml`
   sleeps 120 seconds inside a job with a 1-minute timeout.

These files are project code written inside the sprint. They are kept
here (not pushed yet) because the remote repository has no git auth in
this VM; push them from a machine with access, or when the remote is
wired up.
