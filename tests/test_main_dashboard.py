"""End-to-end test for the dashboard surviving a kill (Fix 2, 29 Nov).

Before the fix, the dashboard was served by the watcher process and
main() shut it down the moment the watcher stopped — POST /kill killed
the page too, so the TRIPPED state could never be displayed. Now the
agent halts and the dashboard stays up showing the tripped switch.

This runs the real main() (--watch --dashboard) in a thread against
the recorded fixtures, drives it over real HTTP, and releases it at
the end by clearing the switch, as an operator starting a fresh
session would.
"""

import glob
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.request
from contextlib import redirect_stdout
from unittest import mock

from src.killswitch import KillSwitch
from src.main import main

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
REPO = "Lawoley/buildmedic-demo"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _get(port, path):
    with urllib.request.urlopen(
        f"http://127.0.0.1:{port}{path}", timeout=5
    ) as response:
        return response.status, response.read().decode()


def _wait_for(predicate, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


class TestDashboardSurvivesKill(unittest.TestCase):
    def test_kill_halts_agent_dashboard_stays_up_tripped(self):
        port = _free_port()
        with tempfile.TemporaryDirectory() as tmp:
            trace_dir = os.path.join(tmp, "traces")
            kill_path = os.path.join(tmp, "killfile")
            env = {
                "BUILDMEDIC_REPO": REPO,
                "BUILDMEDIC_FIXTURE_DIR": FIXTURES,
                "BUILDMEDIC_POLL_SECONDS": "0.2",
                "BUILDMEDIC_KILL_FILE": kill_path,
                "BUILDMEDIC_OUTBOX": os.path.join(tmp, "outbox.jsonl"),
            }
            output = io.StringIO()
            result: list[int] = []

            def run_main():
                with redirect_stdout(output):
                    result.append(main([
                        "--watch",
                        "--dashboard", str(port),
                        "--trace-dir", trace_dir,
                    ]))

            with mock.patch.dict(os.environ, env):
                thread = threading.Thread(target=run_main, daemon=True)
                thread.start()
                try:
                    # Dashboard comes up.
                    self.assertTrue(
                        _wait_for(lambda: self._serves(port)),
                        "dashboard never came up",
                    )
                    # Trip the kill switch through the dashboard itself.
                    request = urllib.request.Request(
                        f"http://127.0.0.1:{port}/kill",
                        data=b"", method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)

                    # (a) The agent halts: the watcher reports stopped…
                    self.assertTrue(
                        _wait_for(
                            lambda: "watcher stopped" in output.getvalue()
                        ),
                        "watcher did not stop after the kill",
                    )
                    # …and no new traces appear across several polls.
                    count = len(glob.glob(
                        os.path.join(trace_dir, "run-*.jsonl")
                    ))
                    time.sleep(1.2)
                    self.assertEqual(
                        len(glob.glob(os.path.join(trace_dir, "run-*.jsonl"))),
                        count,
                    )

                    # (b) The dashboard is still up, showing TRIPPED.
                    status, page = _get(port, "/")
                    self.assertEqual(status, 200)
                    self.assertIn("TRIPPED", page)
                    status, body = _get(port, "/events")
                    self.assertEqual(status, 200)
                    self.assertTrue(json.loads(body)["killed"])
                finally:
                    # Operator reset: clearing the switch lets main()
                    # return and shut the dashboard down cleanly.
                    KillSwitch(path=kill_path).clear()
                    thread.join(timeout=10)
            self.assertFalse(thread.is_alive(), "main() did not return")
            self.assertEqual(result, [0])

    @staticmethod
    def _serves(port) -> bool:
        try:
            status, _ = _get(port, "/")
            return status == 200
        except Exception:
            return False


if __name__ == "__main__":
    unittest.main()
