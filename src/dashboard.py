"""Live dashboard: monitoring and the kill button, served by the agent.

Standard library only (http.server). The dashboard renders the same
hash-chained trace events the audit trail records — monitoring and
audit can never disagree, because both read the one trace.

    python3 -m src.dashboard [--port 8765] [--trace-dir traces]

Endpoints:
    GET  /         the page: agent status, kill-switch badge, latest
                   run card, policy panel, trace timeline, run history
    GET  /events   JSON: newest trace's events + kill state
    GET  /history  JSON: one summary row per recent trace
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
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{
  --bg:#0d1117; --card:#161b22; --card2:#1c2330; --line:#2b3442;
  --text:#e6edf3; --muted:#8b98a5; --green:#3fb68b; --red:#e5534b;
  --amber:#d29922; --blue:#58a6ff;
}
*{box-sizing:border-box}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
  margin:0;background:var(--bg);color:var(--text)}
.wrap{max-width:1120px;margin:0 auto;padding:1.2rem 1rem 2.5rem}
header{display:flex;flex-wrap:wrap;align-items:center;gap:.7rem;
  padding:.4rem 0 1rem;border-bottom:1px solid var(--line)}
.logo{font-size:1.45rem;font-weight:700;letter-spacing:.02em}
.logo span{color:var(--blue)}
.tagline{color:var(--muted);font-size:.85rem;width:100%;margin-top:-.4rem}
.pill{display:inline-block;padding:.28rem .7rem;border-radius:999px;
  font-size:.8rem;font-weight:600;border:1px solid var(--line);
  background:var(--card);color:var(--muted)}
.pill.ok{color:var(--green);border-color:var(--green)}
.pill.busy{color:var(--amber);border-color:var(--amber)}
.pill.halted{color:#fff;background:var(--red);border-color:var(--red)}
#kill-badge{font-size:.9rem;padding:.4rem .9rem}
#kill-badge.armed{color:var(--green);border-color:var(--green)}
#kill-badge.tripped{color:#fff;background:var(--red);border-color:var(--red)}
.spacer{flex:1}
#kill{background:var(--red);color:#fff;border:0;padding:.7rem 1.3rem;
  font-size:1rem;font-weight:700;border-radius:.45rem;cursor:pointer}
#kill:disabled{background:#5a2b28;color:#c9a49f;cursor:default}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:1rem;margin-top:1rem}
@media (max-width:820px){.grid{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);
  border-radius:.6rem;padding:1rem 1.1rem}
.card h2{margin:0 0 .7rem;font-size:.82rem;font-weight:700;
  text-transform:uppercase;letter-spacing:.09em;color:var(--muted)}
.kv{display:grid;grid-template-columns:7.5rem 1fr;row-gap:.35rem;
  font-size:.92rem}
.kv dt{color:var(--muted)} .kv dd{margin:0;word-break:break-word}
code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.86em;
  background:var(--card2);padding:.08rem .35rem;border-radius:.3rem}
.failbox{margin-top:.7rem;background:var(--card2);border-left:3px solid
  var(--red);border-radius:.3rem;padding:.55rem .8rem;font-size:.9rem}
.failbox .assert{color:var(--muted);margin-top:.25rem;
  font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.82rem;
  white-space:pre-wrap;word-break:break-word}
.status-ok{color:var(--green);font-weight:600}
.status-bad{color:var(--red);font-weight:600}
.status-warn{color:var(--amber);font-weight:600}
table{border-collapse:collapse;width:100%;margin-top:.4rem}
td,th{border-bottom:1px solid var(--line);padding:.38rem .5rem;
  text-align:left;font-size:.88rem;vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:.78rem;
  text-transform:uppercase;letter-spacing:.06em}
.verdict{font-weight:700;font-size:.78rem;padding:.1rem .45rem;
  border-radius:.3rem;border:1px solid var(--line)}
.verdict.allow{color:var(--green);border-color:var(--green)}
.verdict.deny{color:var(--red);border-color:var(--red)}
.verdict.gate{color:var(--amber);border-color:var(--amber)}
.detail{color:var(--muted);font-family:ui-monospace,Menlo,Consolas,
  monospace;font-size:.8rem;word-break:break-word}
.evt-deny{color:var(--red)} .evt-gate{color:var(--amber)}
.evt-allow{color:var(--green)}
.empty{color:var(--muted);font-size:.9rem;padding:.4rem 0}
.full{margin-top:1rem}
.budgets{display:flex;flex-wrap:wrap;gap:.45rem;margin-bottom:.7rem}
.budget{background:var(--card2);border:1px solid var(--line);
  border-radius:.4rem;padding:.35rem .6rem;font-size:.82rem}
.budget b{color:var(--text)} .budget span{color:var(--muted)}
</style></head><body>
<div class="wrap">
<header>
  <div class="logo">Build<span>Medic</span></div>
  <span class="pill" id="agent-status">loading…</span>
  <div class="spacer"></div>
  <span class="pill" id="kill-badge">kill switch: …</span>
  <button id="kill">■ KILL SWITCH — stop the agent</button>
</header>
<div class="tagline">On-call first responder for failed CI builds ·
  every action policy-checked · every event hash-chained</div>

<div class="grid">
  <section class="card" id="latest-run">
    <h2>Latest run</h2>
    <div id="latest-run-body"><p class="empty">loading…</p></div>
  </section>
  <section class="card" id="policy-panel">
    <h2>Policy — budgets &amp; decisions</h2>
    <div id="policy-body"><p class="empty">loading…</p></div>
  </section>
</div>

<section class="card full" id="timeline-card">
  <h2>Trace timeline — latest run</h2>
  <table><thead><tr><th>#</th><th>time (UTC)</th><th>event</th>
  <th>detail</th></tr></thead><tbody id="rows"></tbody></table>
</section>

<section class="card full" id="history-card">
  <h2>Run history</h2>
  <table><thead><tr><th>started (UTC)</th><th>run</th><th>failure</th>
  <th>status</th><th>trace</th></tr></thead>
  <tbody id="history-list"></tbody></table>
</section>
</div>
<script>
function esc(s){
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function evData(events, kind){
  const e = events.find(e => e.event === kind);
  return e ? e.data : null;
}
function statusClass(status){
  if (!status) return '';
  if (['COMPLETED','NO_FAILURE'].includes(status)) return 'status-ok';
  if (['KILLED','FAILED','BLOCKED'].includes(status)) return 'status-bad';
  return 'status-warn';
}
function detailText(data){
  return Object.entries(data || {}).map(([k,v]) =>
    k + ': ' + (typeof v === 'object' ? JSON.stringify(v) : v)
  ).join(' · ');
}
function renderLatest(events, killed){
  const body = document.getElementById('latest-run-body');
  const card = evData(events, 'job_card_loaded');
  const failure = evData(events, 'failure_detected');
  const decision = evData(events, 'planner_decision');
  const composed = evData(events, 'diagnosis_composed');
  const finished = evData(events, 'run_finished');
  if (!card && !failure){
    body.innerHTML = '<p class="empty">No run recorded yet.</p>';
    return;
  }
  let html = '<dl class="kv">';
  if (card) html += '<dt>Repository</dt><dd><code>' + esc(card.repo) +
    '</code></dd>';
  if (failure){
    html += '<dt>Run</dt><dd>#' + esc(failure.run_id) + ' · ' +
      esc(failure.workflow || '') + ' · ' +
      esc(failure.head_branch || '') + '</dd>';
    html += '<dt>Commit</dt><dd><code>' +
      esc((failure.head_sha || '').slice(0,12)) + '</code></dd>';
  }
  const status = finished ? finished.status : 'in progress';
  html += '<dt>Status</dt><dd class="' + statusClass(status) + '">' +
    esc(status) + '</dd>';
  if (decision){
    html += '<dt>Diagnosis</dt><dd>' + esc(decision.label) +
      ' <span class="detail">(' + esc(decision.failure_class) +
      ' · ' + esc(decision.planner) + ' planner)</span></dd>';
  }
  html += '</dl>';
  if (decision && decision.failing_tests &&
      decision.failing_tests.length){
    let assertion = '';
    if (composed && composed.comment_preview){
      const lines = composed.comment_preview.split('\\n')
        .filter(l => l.startsWith('- '));
      if (lines.length) assertion = lines.join('\\n');
    }
    html += '<div class="failbox"><b>Failing test:</b> <code>' +
      esc(decision.failing_tests.join(', ')) + '</code>' +
      (assertion ? '<div class="assert">' + esc(assertion) + '</div>'
                 : '') + '</div>';
  }
  body.innerHTML = html;
}
function renderPolicy(events){
  const body = document.getElementById('policy-body');
  const card = evData(events, 'job_card_loaded');
  const decisions = events.filter(e => e.event === 'policy_decision');
  const executed = events.filter(e => e.event === 'action_executed');
  const withheld = events.filter(e =>
    e.event === 'action_withheld' || e.event === 'action_refused');
  let html = '';
  if (card && card.budgets){
    const used = {};
    executed.forEach(e => {
      used[e.data.action] = (used[e.data.action] || 0) + 1;
    });
    const map = [['Comments','max_comments',
        used['post_diagnosis_comment'] || 0],
      ['Re-runs','max_reruns', used['rerun_job'] || 0],
      ['Fix PRs','max_prs', used['open_fix_pr'] || 0],
      ['Gated calls','max_api_calls', decisions.length]];
    html += '<div class="budgets">' + map.map(([label,key,n]) =>
      '<span class="budget"><span>' + label + ':</span> <b>' + n +
      ' / ' + esc(card.budgets[key]) + '</b></span>').join('') + '</div>';
  }
  if (!decisions.length && !withheld.length){
    body.innerHTML = html +
      '<p class="empty">No policy decisions in this run yet.</p>';
    return;
  }
  html += '<table><thead><tr><th>action</th><th>verdict</th>' +
    '<th>rule</th></tr></thead><tbody>';
  decisions.forEach(e => {
    const v = (e.data.verdict || '').toLowerCase();
    html += '<tr><td>' + esc(e.data.action) + '</td><td>' +
      '<span class="verdict ' + v + '">' + esc(e.data.verdict) +
      '</span></td><td><code>' + esc(e.data.rule_id) + '</code></td></tr>';
  });
  withheld.forEach(e => {
    html += '<tr><td>' + esc(e.data.action) + '</td><td>' +
      '<span class="verdict gate">WITHHELD</span></td><td><code>' +
      esc(e.data.reason || 'refused') + '</code></td></tr>';
  });
  html += '</tbody></table>';
  body.innerHTML = html;
}
function renderTimeline(events){
  document.getElementById('rows').innerHTML = events.map(e => {
    let cls = '';
    if (e.event === 'policy_decision'){
      cls = e.data.verdict === 'DENY' ? 'evt-deny' :
            e.data.verdict === 'GATE' ? 'evt-gate' : 'evt-allow';
    }
    const time = (e.ts || '').replace('T',' ').replace('+00:00','');
    return '<tr><td>' + e.seq + '</td><td>' + esc(time) + '</td>' +
      '<td class="' + cls + '">' + esc(e.event) + '</td>' +
      '<td class="detail">' + esc(detailText(e.data)) + '</td></tr>';
  }).join('');
}
function renderHistory(runs){
  document.getElementById('history-list').innerHTML = runs.map(r => {
    const started = (r.started || '').replace('T',' ')
      .replace('+00:00','');
    return '<tr><td>' + esc(started) + '</td><td>' +
      (r.run_id != null ? '#' + esc(r.run_id) : '—') + '</td><td>' +
      esc(r.failure_class || '—') + '</td><td class="' +
      statusClass(r.status) + '">' + esc(r.status || 'in progress') +
      '</td><td><code>' + esc(r.trace_file) + '</code></td></tr>';
  }).join('') || '<tr><td colspan="5" class="empty">No runs yet.</td></tr>';
}
async function refresh(){
  const r = await fetch('/events'); const d = await r.json();
  const badge = document.getElementById('kill-badge');
  badge.textContent = 'kill switch: ' + (d.killed ? 'TRIPPED' : 'ARMED');
  badge.className = 'pill ' + (d.killed ? 'tripped' : 'armed');
  badge.id = 'kill-badge';
  const killBtn = document.getElementById('kill');
  killBtn.disabled = d.killed;
  killBtn.textContent = d.killed ? '■ KILL SWITCH — TRIPPED'
                                 : '■ KILL SWITCH — stop the agent';
  const status = document.getElementById('agent-status');
  const failure = evData(d.events, 'failure_detected');
  const finished = evData(d.events, 'run_finished');
  if (d.killed){
    status.textContent = 'agent: HALTED'; status.className = 'pill halted';
  } else if (failure && !finished){
    status.textContent = 'agent: handling run #' + failure.run_id;
    status.className = 'pill busy';
  } else {
    status.textContent = 'agent: watching';
    status.className = 'pill ok';
  }
  renderLatest(d.events, d.killed);
  renderPolicy(d.events);
  renderTimeline(d.events);
  const h = await (await fetch('/history')).json();
  renderHistory(h.runs);
}
document.getElementById('kill').onclick = async () => {
  await fetch('/kill', {method: 'POST'}); refresh();
};
refresh(); setInterval(refresh, 2000);
</script></body></html>
"""


def _read_trace(path: str) -> list[dict]:
    events = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass  # a line mid-write; the next poll gets it whole
    return events


def _latest_trace_events(trace_dir: str) -> tuple[str | None, list[dict]]:
    files = sorted(glob.glob(os.path.join(trace_dir, "run-*.jsonl")))
    if not files:
        return None, []
    path = files[-1]
    return os.path.basename(path), _read_trace(path)


def _trace_summaries(trace_dir: str, limit: int = 10) -> list[dict]:
    """One summary row per recent trace, newest first (for /history)."""
    files = sorted(
        glob.glob(os.path.join(trace_dir, "run-*.jsonl")), reverse=True
    )
    summaries = []
    for path in files[:limit]:
        events = _read_trace(path)
        summary: dict = {
            "trace_file": os.path.basename(path),
            "started": None,
            "run_id": None,
            "failure_class": None,
            "status": None,
        }
        for event in events:
            kind = event.get("event")
            data = event.get("data") or {}
            if summary["started"] is None:
                summary["started"] = event.get("ts")
            if kind == "failure_detected":
                summary["run_id"] = data.get("run_id")
            elif kind == "planner_decision":
                summary["failure_class"] = data.get("failure_class")
            elif kind == "run_finished":
                summary["status"] = data.get("status")
        if summary["run_id"] is None and events:
            summary["run_id"] = events[0].get("run_id")
        summaries.append(summary)
    return summaries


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
            elif self.path == "/history":
                body = json.dumps({
                    "runs": _trace_summaries(trace_dir),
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
