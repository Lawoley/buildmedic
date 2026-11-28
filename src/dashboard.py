"""Live dashboard: monitoring and the kill button, served by the agent.

Standard library only (http.server). The dashboard renders the same
hash-chained trace events the audit trail records — monitoring and
audit can never disagree, because both read the one trace.

    python3 -m src.dashboard [--port 8765] [--trace-dir traces]

Endpoints:
    GET  /         the page: run status, every event as it lands,
                   policy decisions with rule IDs, the kill button
    GET  /events   JSON: newest trace's events + kill state
    POST /kill     trip the kill switch (same file the agent checks
                   before every tool call)
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from .killswitch import KillSwitch

_PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>BuildMedic — live</title>
<style>
body{font-family:system-ui,sans-serif;margin:2rem;background:#111;color:#eee}
#kill{background:#c0392b;color:#fff;border:0;padding:.8rem 1.6rem;
font-size:1.1rem;border-radius:.4rem;cursor:pointer}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #333;
padding:.3rem .5rem;text-align:left;font-size:.9rem;vertical-align:top}
.deny{color:#ff7b72}.gate{color:#ffa657}.allow{color:#7ee787}
</style></head><body>
<h1>BuildMedic — live run monitor</h1>
<p id="status">loading…</p>
<button id="kill">■ KILL SWITCH — stop the agent</button>
<table><thead><tr><th>#</th><th>time (UTC)</th><th>event</th><th>detail</th>
</tr></thead><tbody id="rows"></tbody></table>
<script>
async function refresh(){
  const r = await fetch('/events'); const d = await r.json();
  document.getElementById('status').textContent =
    'trace: ' + (d.trace_file || 'none yet') + ' · events: ' +
    d.events.length + ' · kill switch: ' + (d.killed ? 'TRIPPED' : 'armed');
  document.getElementById('rows').innerHTML = d.events.map(e => {
    let cls = '';
    if (e.event === 'policy_decision') {
      cls = e.data.verdict === 'DENY' ? 'deny' :
            e.data.verdict === 'GATE' ? 'gate' : 'allow';
    }
    return '<tr><td>' + e.seq + '</td><td>' + e.ts + '</td><td class="' +
      cls + '">' + e.event + '</td><td><code>' +
      JSON.stringify(e.data).replace(/</g,'&lt;') + '</code></td></tr>';
  }).join('');
}
document.getElementById('kill').onclick = async () => {
  await fetch('/kill', {method: 'POST'}); refresh();
};
refresh(); setInterval(refresh, 2000);
</script></body></html>
"""


def _latest_trace_events(trace_dir: str) -> tuple[str | None, list[dict]]:
    files = sorted(glob.glob(os.path.join(trace_dir, "run-*.jsonl")))
    if not files:
        return None, []
    path = files[-1]
    events = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass  # a line mid-write; the next poll gets it whole
    return os.path.basename(path), events


def make_server(trace_dir: str, port: int, kill: KillSwitch) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/events":
                name, events = _latest_trace_events(trace_dir)
                body = json.dumps({
                    "trace_file": name,
                    "events": events,
                    "killed": kill.killed,
                }).encode()
                self._send(200, "application/json", body)
            elif self.path == "/":
                self._send(200, "text/html; charset=utf-8", _PAGE.encode())
            else:
                self._send(404, "text/plain", b"not found")

        def do_POST(self):
            if self.path == "/kill":
                kill.request_kill()
                self._send(200, "application/json", b'{"killed": true}')
            else:
                self._send(404, "text/plain", b"not found")

        def _send(self, code, content_type, body):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return HTTPServer(("127.0.0.1", port), Handler)


def serve_in_thread(trace_dir: str, port: int, kill: KillSwitch) -> HTTPServer:
    server = make_server(trace_dir, port, kill)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BuildMedic dashboard")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--trace-dir", default="traces")
    args = parser.parse_args(argv)
    server = make_server(args.trace_dir, args.port, KillSwitch())
    print(f"BuildMedic dashboard: http://127.0.0.1:{args.port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
