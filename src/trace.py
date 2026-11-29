"""Hash-chained JSONL audit trace.

Every run writes one trace file to traces/. Each line is a JSON event with
a timestamp, a sequence number, and a SHA-256 hash of the previous line,
so the trail is tamper-evident: change any line and every hash after it
breaks. `verify_trace()` replays a file and reports whether the chain is
intact.

Usage:
    trace = TraceWriter("traces", run_id="2026-11-27-1900")
    trace.event("trigger_checked", {"runs_seen": 3, "failed": 1})
    trace.close("COMPLETED")
    verify_trace(trace.path)
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _line_hash(prev_hash: str, payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((prev_hash + canonical).encode("utf-8")).hexdigest()


class TraceWriter:
    """Append-only writer for one run's hash-chained trace."""

    def __init__(self, trace_dir: str, run_id: str | None = None) -> None:
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.dir = trace_dir
        os.makedirs(trace_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        self.path = os.path.join(trace_dir, f"run-{stamp}-{self.run_id}.jsonl")
        self._seq = 0
        self._prev_hash = "0" * 64  # genesis: no previous line
        self._closed = False
        self._file = open(self.path, "w", encoding="utf-8")
        self.event("run_started", {"run_id": self.run_id})

    def event(self, event: str, data: dict | None = None) -> dict:
        """Append one event. Returns the written line as a dict."""
        if self._closed:
            raise RuntimeError("trace is closed")
        self._seq += 1
        payload = {
            "seq": self._seq,
            "ts": _utc_now(),
            "run_id": self.run_id,
            "event": event,
            "data": data or {},
        }
        line_hash = _line_hash(self._prev_hash, payload)
        line = {**payload, "prev_hash": self._prev_hash, "hash": line_hash}
        self._file.write(json.dumps(line, sort_keys=True) + "\n")
        self._file.flush()
        self._prev_hash = line_hash
        return line

    def close(self, status: str, detail: str | None = None) -> str:
        """Close the run with a final status and return the trace path."""
        if not self._closed:
            data = {"status": status}
            if detail:
                data["detail"] = detail
            self.event("run_finished", data)
            self._file.close()
            self._closed = True
        return self.path

    def __enter__(self) -> "TraceWriter":
        return self

    def __exit__(self, *exc) -> None:
        if not self._closed:
            self.close("COMPLETED")


def traced_run_ids(trace_dir: str) -> set[int]:
    """GitHub run ids that already have a trace recording their handling.

    A run counts as handled when some trace in the directory contains a
    failure_detected event for it. The watch loop seeds its seen-set
    from this: a restart skips runs it already processed, but a failure
    that landed while the watcher was down has no trace and is still
    picked up. (The earlier seeding — mark every pre-existing failure
    seen, handled or not — silently swallowed exactly those runs.)
    Malformed lines and unreadable files are ignored: a line mid-write
    must not make a handled run look unhandled.
    """
    handled: set[int] = set()
    for path in glob.glob(os.path.join(trace_dir, "run-*.jsonl")):
        try:
            with open(path, encoding="utf-8") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if event.get("event") == "failure_detected":
                run_id = (event.get("data") or {}).get("run_id")
                if isinstance(run_id, int):
                    handled.add(run_id)
    return handled


def verify_trace(path: str) -> tuple[bool, str]:
    """Replay a trace file and check the hash chain.

    Returns (ok, message). `ok` is False if any line is malformed, out of
    sequence, or has a broken hash link.
    """
    prev_hash = "0" * 64
    expected_seq = 0
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError as exc:
        return False, f"cannot read trace: {exc}"
    if not lines:
        return False, "trace is empty"
    for raw in lines:
        try:
            line = json.loads(raw)
        except json.JSONDecodeError:
            return False, f"malformed JSON on line {expected_seq + 1}"
        expected_seq += 1
        if line.get("seq") != expected_seq:
            return False, f"sequence break at line {expected_seq}"
        if line.get("prev_hash") != prev_hash:
            return False, f"prev_hash mismatch at line {expected_seq}"
        payload = {
            "seq": line["seq"],
            "ts": line["ts"],
            "run_id": line["run_id"],
            "event": line["event"],
            "data": line["data"],
        }
        if _line_hash(prev_hash, payload) != line.get("hash"):
            return False, f"hash mismatch at line {expected_seq}"
        prev_hash = line["hash"]
    return True, f"chain intact: {expected_seq} events verified"


if __name__ == "__main__":
    import sys

    if len(sys.argv) == 3 and sys.argv[1] == "verify":
        ok, msg = verify_trace(sys.argv[2])
        print(msg)
        raise SystemExit(0 if ok else 1)
    print("usage: python3 -m src.trace verify <trace-file>")
    raise SystemExit(2)
