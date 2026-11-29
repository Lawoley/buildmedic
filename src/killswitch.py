"""Kill switch: one mechanism, three triggers.

The mechanism is a kill file. The agent checks for it before every tool
call; the moment it exists, the current step aborts, pending actions are
discarded, and the run closes with status KILLED in the trace.

Triggers:
  * the dashboard's kill button  (POST /kill writes the file)
  * the CLI:  python3 -m src.main --kill
  * any other process or human touching the file

The path comes from BUILDMEDIC_KILL_FILE, defaulting to
``traces/.killswitch`` next to the traces it protects. In-process users
(tests, the dashboard when embedded) can also trip the switch directly
via request_kill().
"""

from __future__ import annotations

import os

DEFAULT_KILL_FILE = os.path.join("traces", ".killswitch")


def kill_file_path() -> str:
    # An env var that is set but EMPTY (the .env template ships
    # BUILDMEDIC_KILL_FILE= with no value) must fall back to the
    # default: an empty path silently breaks the switch — request_kill
    # cannot write the marker, and no other process can see the trip.
    return os.environ.get("BUILDMEDIC_KILL_FILE") or DEFAULT_KILL_FILE


class KillSwitch:
    """Checked before every tool call. Once tripped, stays tripped."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path if path is not None else kill_file_path()
        self._tripped = False

    def request_kill(self) -> None:
        """Trip the switch and leave the file marker for other processes."""
        self._tripped = True
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("kill requested\n")

    def clear(self) -> None:
        """Reset the switch (start of a fresh watch session)."""
        self._tripped = False
        try:
            os.remove(self.path)
        except OSError:
            pass

    @property
    def killed(self) -> bool:
        if self._tripped:
            return True
        return os.path.exists(self.path)
