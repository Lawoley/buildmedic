"""Tests for diagnosis specificity (src/planner.py extract_failing_tests).

The posted diagnosis must name the actual failing test and its
assertion detail, not stop at the generic "Broken test" class line.
Logs below are realistic pytest output as GitHub Actions delivers it:
every line prefixed with an ISO timestamp, a FAILURES section with
per-test sections, and the short test summary at the end.
"""

import os
import unittest

from src.content import UntrustedContent
from src.planner import StubPlanner, extract_failing_tests

TS = "2026-11-29T18:40:26.1234567Z "

ASSERT_LOG = "\n".join([
    TS + "Run pytest",
    TS + "============================= test session starts ==============================",
    TS + "collected 4 items",
    TS + "tests/test_calculator.py ..F.                                            [100%]",
    TS + "=================================== FAILURES ===================================",
    TS + "___________________________________ test_add ___________________________________",
    TS + "",
    TS + "    def test_add():",
    TS + ">       assert add(2, 3) == 6",
    TS + "E       assert 5 == 6",
    TS + "E        +  where 5 = add(2, 3)",
    TS + "",
    TS + "tests/test_calculator.py:12: AssertionError",
    TS + "=========================== short test summary info ============================",
    TS + "FAILED tests/test_calculator.py::test_add - assert 5 == 6",
    TS + "========================= 1 failed, 3 passed in 0.42s ==========================",
])

ZERO_DIV_LOG = "\n".join([
    TS + "tests/test_calculator.py::test_divide_by_zero FAILED",
    TS + "=================================== FAILURES ===================================",
    TS + "_____________________________ test_divide_by_zero ______________________________",
    TS + "    def test_divide_by_zero():",
    TS + ">       assert divide(10, 0) == 0",
    TS + "E       ZeroDivisionError: division by zero",
    TS + "tests/test_calculator.py:18: ZeroDivisionError",
    TS + "=========================== short test summary info ============================",
    TS + "FAILED tests/test_calculator.py::test_divide_by_zero - ZeroDivisionError: division by zero",
    TS + "==================== 1 failed, 3 passed in 0.42s ====================",
])

TWO_FAILURE_LOG = "\n".join([
    TS + "=================================== FAILURES ===================================",
    TS + "___________________________________ test_add ___________________________________",
    TS + ">       assert add(2, 3) == 6",
    TS + "E       assert 5 == 6",
    TS + "_________________________________ test_subtract _________________________________",
    TS + ">       assert subtract(5, 3) == 1",
    TS + "E       assert 2 == 1",
    TS + "=========================== short test summary info ============================",
    TS + "FAILED tests/test_calculator.py::test_add - assert 5 == 6",
    TS + "FAILED tests/test_calculator.py::test_subtract - assert 2 == 1",
    TS + "========================= 2 failed, 2 passed in 0.31s ==========================",
])


class TestExtractFailingTests(unittest.TestCase):
    def test_names_test_error_and_assertion_detail(self):
        failures = extract_failing_tests(ASSERT_LOG)
        self.assertEqual(len(failures), 1)
        failing = failures[0]
        self.assertEqual(failing["test"], "tests/test_calculator.py::test_add")
        self.assertEqual(failing["error"], "assert 5 == 6")
        self.assertIn("assert 5 == 6", failing["assertion"])
        self.assertIn("+  where 5 = add(2, 3)", failing["assertion"])
        # The source line pytest marks with > is part of the detail.
        self.assertTrue(
            any("assert add(2, 3) == 6" in line for line in failing["assertion"])
        )

    def test_exception_style_failure(self):
        failures = extract_failing_tests(ZERO_DIV_LOG)
        self.assertEqual(len(failures), 1)
        self.assertEqual(
            failures[0]["test"], "tests/test_calculator.py::test_divide_by_zero"
        )
        self.assertEqual(
            failures[0]["error"], "ZeroDivisionError: division by zero"
        )
        self.assertIn(
            "ZeroDivisionError: division by zero", failures[0]["assertion"]
        )

    def test_two_failures_keep_their_own_assertions(self):
        failures = extract_failing_tests(TWO_FAILURE_LOG)
        self.assertEqual(
            [f["test"] for f in failures],
            ["tests/test_calculator.py::test_add",
             "tests/test_calculator.py::test_subtract"],
        )
        self.assertIn("assert 5 == 6", failures[0]["assertion"])
        self.assertNotIn("assert 2 == 1", failures[0]["assertion"])
        self.assertIn("assert 2 == 1", failures[1]["assertion"])
        self.assertNotIn("assert 5 == 6", failures[1]["assertion"])

    def test_no_pytest_summary_no_specifics(self):
        self.assertEqual(
            extract_failing_tests("AssertionError somewhere in the build\n"),
            [],
        )
        self.assertEqual(extract_failing_tests(""), [])


class TestDiagnosisSpecificity(unittest.TestCase):
    def _diagnose(self, text):
        content = UntrustedContent(source="test", kind="log", text=text)
        return StubPlanner().classify(content)

    def test_comment_names_the_failing_test(self):
        diagnosis = self._diagnose(ASSERT_LOG)
        self.assertEqual(diagnosis.failure_class, "broken_test")
        self.assertEqual(len(diagnosis.failing_tests), 1)
        comment = diagnosis.to_comment(
            "https://github.com/Lawoley/buildmedic-demo/actions/runs/4821"
        )
        self.assertIn("**Failing test:** `tests/test_calculator.py::test_add`",
                      comment)
        self.assertIn("assert 5 == 6", comment)
        self.assertIn("where 5 = add(2, 3)", comment)

    def test_recorded_fixture_log_names_its_test(self):
        fixture = os.path.join(
            os.path.dirname(__file__), "fixtures", "log-9912.txt"
        )
        with open(fixture, encoding="utf-8") as fh:
            diagnosis = self._diagnose(fh.read())
        self.assertEqual(diagnosis.failure_class, "broken_test")
        self.assertEqual(
            [f["test"] for f in diagnosis.failing_tests],
            ["tests/test_calculator.py::test_divide_by_zero"],
        )
        comment = diagnosis.to_comment("https://example.invalid/run")
        self.assertIn("test_divide_by_zero", comment)
        self.assertIn("ZeroDivisionError: division by zero", comment)

    def test_generic_log_keeps_class_level_comment(self):
        diagnosis = self._diagnose("FAILED something somewhere\n1 failed, 0 passed")
        self.assertEqual(diagnosis.failure_class, "broken_test")
        self.assertEqual(diagnosis.failing_tests, [])
        comment = diagnosis.to_comment("https://example.invalid/run")
        self.assertNotIn("**Failing test:**", comment)
        self.assertIn("Broken test", comment)


if __name__ == "__main__":
    unittest.main()
