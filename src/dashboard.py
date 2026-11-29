"""Live dashboard: the BuildMedic console, served by the agent.

Standard library only (http.server). The console renders the same
hash-chained trace events the audit trail records — monitoring and
audit can never disagree, because both read the one trace. It also
verifies that trace's chain on every poll (the living seal) and, when
the kill switch trips, displays the sealed incident report the kill
path generates from the trace.

    python3 -m src.dashboard [--port 8765] [--trace-dir traces]

Endpoints:
    GET  /         the console: agent status, kill-switch badge, chain
                   seal, latest run card, policy panel, trace timeline,
                   run history, incident report (when tripped)
    GET  /events   JSON: newest trace's events + kill state
    GET  /history  JSON: one summary row per recent trace
    GET  /seal     JSON: hash-chain verification of the newest trace
    GET  /report   JSON: the newest sealed incident report, if any
    POST /kill     trip the kill switch (same file the agent checks
                   before every tool call)
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from .killswitch import KillSwitch
from .report import ensure_kill_report, latest_report, report_dir_for
from .trace import verify_trace

_PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>BuildMedic — live</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{
  --bg:#07080c;
  --text:#eef0f8; --muted:#9aa3b8; --faint:#626a80;
  --accent:#7170ff; --accent2:#a5a3ff;
  --green:#3ecf8e; --red:#f2555a; --amber:#e8b13c;
  --glass:rgba(14,17,26,.66);
  --line:rgba(255,255,255,.08);
  --ease:cubic-bezier(.16,1,.3,1);
}
*{box-sizing:border-box}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
  margin:0;background:var(--bg);color:var(--text);
  -webkit-font-smoothing:antialiased}
.ambient{position:fixed;inset:0;overflow:hidden;z-index:0;
  pointer-events:none}
.glow{position:absolute;border-radius:50%;filter:blur(70px);
  transition:opacity 1.1s var(--ease)}
.glow-a{width:62vw;height:62vw;left:-18vw;top:-24vw;opacity:.55;
  background:radial-gradient(closest-side,rgba(113,112,255,.34),
  transparent)}
.glow-b{width:54vw;height:54vw;right:-16vw;bottom:-22vw;opacity:.4;
  background:radial-gradient(closest-side,rgba(62,207,142,.25),
  transparent)}
.glow-alert{width:70vw;height:70vw;left:14vw;top:-30vw;opacity:0;
  background:radial-gradient(closest-side,rgba(242,85,90,.4),
  transparent)}
body[data-state="tripped"] .glow-alert{opacity:.85}
body[data-state="tripped"] .glow-a{opacity:.18}
body[data-state="tripped"] .glow-b{opacity:.1}
.grain{position:absolute;inset:0;opacity:.05;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='2' stitchTiles='stitch'/%3E%3CfeColorMatrix type='saturate' values='0'/%3E%3C/filter%3E%3Crect width='160' height='160' filter='url(%23n)'/%3E%3C/svg%3E")}
.app{position:relative;z-index:1;max-width:1160px;margin:0 auto;
  padding:14px 16px 48px}
.glass{background:linear-gradient(165deg,rgba(255,255,255,.055),
    rgba(255,255,255,.018) 42%,rgba(255,255,255,.008));
  background-color:var(--glass);
  backdrop-filter:blur(18px) saturate(150%);
  -webkit-backdrop-filter:blur(18px) saturate(150%);
  border:1px solid var(--line);border-radius:18px;
  box-shadow:0 24px 48px -16px rgba(0,0,0,.6),
    0 4px 14px rgba(0,0,0,.35),
    inset 0 1px 0 rgba(255,255,255,.09),
    inset 0 -1px 0 rgba(0,0,0,.28)}
@keyframes rise{from{opacity:0;transform:translateY(10px)}
  to{opacity:1;transform:none}}
.rise{animation:rise .55s var(--ease) both}
.rise-1{animation-delay:.05s}.rise-2{animation-delay:.12s}
.rise-3{animation-delay:.19s}.rise-4{animation-delay:.26s}
.topbar{position:sticky;top:12px;z-index:20;display:flex;
  flex-wrap:wrap;align-items:center;gap:.65rem;
  padding:.75rem 1rem}
.brand{display:flex;align-items:center;gap:.75rem;margin-right:.4rem}
.mark{width:40px;height:40px;border-radius:12px;display:grid;
  place-items:center;flex:none;
  background:linear-gradient(140deg,#828fff,#5a54e8 55%,#3730a3);
  box-shadow:0 8px 20px -4px rgba(113,112,255,.55),
    inset 0 1px 0 rgba(255,255,255,.45),
    inset 0 -2px 4px rgba(0,0,0,.3)}
.logo{font-size:1.28rem;font-weight:700;letter-spacing:-.02em;
  line-height:1.05}
.logo span{color:var(--accent2)}
.tagline{color:var(--muted);font-size:.74rem;letter-spacing:.01em}
.spacer{flex:1}
.pill,.chip{display:inline-flex;align-items:center;gap:.42rem;
  padding:.34rem .75rem;border-radius:999px;font-size:.79rem;
  font-weight:600;border:1px solid var(--line);
  background:rgba(255,255,255,.045);color:var(--muted);
  transition:all .25s var(--ease)}
.pill.ok,.chip.ok{color:var(--green);
  border-color:rgba(62,207,142,.45);
  background:rgba(62,207,142,.08)}
.pill.busy{color:var(--amber);border-color:rgba(232,177,60,.45);
  background:rgba(232,177,60,.08)}
.pill.halted,.chip.bad{color:#ffb4b0;
  border-color:rgba(242,85,90,.55);
  background:rgba(242,85,90,.14)}
#kill-badge{font-size:.84rem;padding:.42rem .85rem}
#kill-badge.armed{color:var(--green);
  border-color:rgba(62,207,142,.45);
  background:rgba(62,207,142,.08)}
#kill-badge.tripped{color:#fff;background:var(--red);
  border-color:var(--red)}
.dot{width:8px;height:8px;border-radius:50%;background:var(--green);
  flex:none;box-shadow:0 0 0 0 rgba(62,207,142,.45);
  animation:pulse 2.2s infinite}
@keyframes pulse{70%{box-shadow:0 0 0 7px rgba(62,207,142,0)}
  100%{box-shadow:0 0 0 0 rgba(62,207,142,0)}}
#kill{background:linear-gradient(180deg,#f2605c,#cf3038);
  color:#fff;border:1px solid rgba(255,130,120,.55);
  padding:.68rem 1.25rem;font-size:.95rem;font-weight:700;
  border-radius:12px;cursor:pointer;letter-spacing:.01em;
  box-shadow:0 12px 26px -8px rgba(242,85,90,.6),
    inset 0 1px 0 rgba(255,255,255,.4),
    inset 0 -2px 0 rgba(0,0,0,.28);
  transition:transform .16s var(--ease),filter .2s var(--ease),
    box-shadow .2s var(--ease)}
#kill:hover{transform:translateY(-1px);filter:brightness(1.07)}
#kill:active{transform:translateY(1px);
  box-shadow:0 4px 12px -4px rgba(242,85,90,.6),
    inset 0 1px 0 rgba(255,255,255,.3),
    inset 0 2px 6px rgba(0,0,0,.3)}
#kill:disabled{background:rgba(242,85,90,.13);color:#ff9d97;
  border:1px dashed rgba(242,85,90,.5);box-shadow:none;
  cursor:default;transform:none;filter:none}
.hero{display:grid;grid-template-columns:repeat(4,1fr);
  margin-top:14px;padding:.4rem 0}
@media (max-width:900px){.hero{grid-template-columns:1fr 1fr}}
.hero-cell{padding:.85rem 1.15rem}
.hero-cell + .hero-cell{border-left:1px solid rgba(255,255,255,.06)}
.hero-cell label{display:block;font-size:.68rem;font-weight:700;
  text-transform:uppercase;letter-spacing:.13em;color:var(--faint);
  margin-bottom:.35rem}
.hero-val{font-size:1.5rem;font-weight:680;letter-spacing:-.02em;
  line-height:1.1;font-variant-numeric:tabular-nums}
.hero-val.small{font-size:1.12rem;padding-top:.28rem}
.hero-val.ok{color:var(--green)} .hero-val.bad{color:var(--red)}
.hero-val.warn{color:var(--amber)}
.hero-sub{color:var(--muted);font-size:.78rem;margin-top:.3rem;
  word-break:break-word}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px;
  margin-top:14px}
@media (max-width:860px){.grid{grid-template-columns:1fr}}
.card{padding:1.05rem 1.2rem 1.15rem}
.card.full{margin-top:14px}
.card h2{margin:0 0 .8rem;font-size:.72rem;font-weight:700;
  text-transform:uppercase;letter-spacing:.12em;color:var(--muted);
  display:flex;align-items:center;gap:.5rem}
.kv{display:grid;grid-template-columns:7.6rem 1fr;row-gap:.42rem;
  font-size:.92rem}
.kv dt{color:var(--muted)} .kv dd{margin:0;word-break:break-word}
code{font-family:ui-monospace,Menlo,Consolas,monospace;
  font-size:.85em;background:rgba(255,255,255,.06);
  padding:.1rem .38rem;border-radius:6px;
  border:1px solid rgba(255,255,255,.05)}
.failbox{margin-top:.8rem;border-radius:12px;
  padding:.65rem .85rem;font-size:.9rem;
  background:rgba(242,85,90,.07);
  border:1px solid rgba(242,85,90,.28);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.05)}
.failbox .assert{color:var(--muted);margin-top:.3rem;
  font-family:ui-monospace,Menlo,Consolas,monospace;
  font-size:.8rem;white-space:pre-wrap;word-break:break-word}
.status-ok{color:var(--green);font-weight:600}
.status-bad{color:var(--red);font-weight:600}
.status-warn{color:var(--amber);font-weight:600}
table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid rgba(255,255,255,.06);
  padding:.42rem .5rem;text-align:left;font-size:.88rem;
  vertical-align:top}
tbody tr{transition:background .18s var(--ease)}
tbody tr:hover{background:rgba(255,255,255,.03)}
th{color:var(--faint);font-weight:600;font-size:.72rem;
  text-transform:uppercase;letter-spacing:.08em}
.verdict{font-weight:700;font-size:.74rem;padding:.14rem .5rem;
  border-radius:999px;border:1px solid var(--line)}
.verdict.allow{color:var(--green);
  border-color:rgba(62,207,142,.4);
  background:rgba(62,207,142,.09)}
.verdict.deny{color:#ffb4b0;border-color:rgba(242,85,90,.5);
  background:rgba(242,85,90,.13)}
.verdict.gate{color:var(--amber);
  border-color:rgba(232,177,60,.45);
  background:rgba(232,177,60,.09)}
.detail{color:var(--muted);
  font-family:ui-monospace,Menlo,Consolas,monospace;
  font-size:.79rem;word-break:break-word}
.empty{color:var(--muted);font-size:.9rem;padding:.35rem 0}
.budgets{display:flex;flex-wrap:wrap;gap:.5rem;margin-bottom:.8rem}
.budget{background:rgba(255,255,255,.045);
  border:1px solid var(--line);border-radius:10px;
  padding:.42rem .65rem .5rem;font-size:.8rem;min-width:7.2rem}
.budget b{color:var(--text);font-variant-numeric:tabular-nums}
.budget span{color:var(--muted)}
.budget .bar{display:block;height:3px;border-radius:2px;
  margin-top:.4rem;background:rgba(255,255,255,.09);
  overflow:hidden}
.budget .bar i{display:block;height:100%;border-radius:2px;
  background:linear-gradient(90deg,var(--accent),var(--accent2));
  transition:width .5s var(--ease)}
.timeline{position:relative;padding-left:27px}
.timeline:before{content:'';position:absolute;left:8px;top:8px;
  bottom:8px;width:2px;border-radius:2px;
  background:linear-gradient(180deg,rgba(113,112,255,.55),
  rgba(255,255,255,.07))}
.tl-item{position:relative;padding:.34rem 0 .4rem}
.tl-dot{position:absolute;left:-24.5px;top:.52rem;width:11px;
  height:11px;border-radius:50%;background:#39415a;
  border:2px solid #0b0e16;
  box-shadow:0 0 0 3px rgba(255,255,255,.05)}
.tl-dot.allow{background:var(--green)}
.tl-dot.deny{background:var(--red);
  box-shadow:0 0 0 3px rgba(242,85,90,.18),
  0 0 12px rgba(242,85,90,.55)}
.tl-dot.gate{background:var(--amber)}
.tl-dot.kill{background:var(--red);width:13px;height:13px;
  left:-25.5px;top:.46rem;
  box-shadow:0 0 0 4px rgba(242,85,90,.22),
  0 0 16px rgba(242,85,90,.8)}
.tl-head{display:flex;gap:.6rem;align-items:baseline;flex-wrap:wrap}
.tl-name{font-weight:600;font-size:.92rem}
.tl-time{color:var(--faint);font-size:.76rem;
  font-variant-numeric:tabular-nums}
.tl-detail{color:var(--muted);margin-top:.12rem;
  font-family:ui-monospace,Menlo,Consolas,monospace;
  font-size:.78rem;word-break:break-word}
.incident{margin-top:14px;
  border-color:rgba(242,85,90,.4);
  background:linear-gradient(165deg,rgba(242,85,90,.1),
    rgba(255,255,255,.018) 45%,rgba(255,255,255,.008));
  background-color:var(--glass)}
@keyframes slidein{from{opacity:0;transform:translateY(-8px)
  scale(.995)}to{opacity:1;transform:none}}
.incident:not([hidden]){animation:slidein .5s var(--ease) both}
.incident h2{color:#ffb4b0}
.sealrow{display:flex;flex-wrap:wrap;gap:.5rem;margin:.2rem 0 .8rem}
.full-report{margin-top:.9rem}
.full-report summary{cursor:pointer;color:var(--accent2);
  font-size:.85rem;font-weight:600}
.full-report pre{margin:.7rem 0 0;padding:.9rem 1rem;
  border-radius:12px;background:rgba(0,0,0,.32);
  border:1px solid rgba(255,255,255,.07);overflow-x:auto;
  font-family:ui-monospace,Menlo,Consolas,monospace;
  font-size:.78rem;line-height:1.5;color:#c9d2e4;
  white-space:pre-wrap;word-break:break-word}
@media (prefers-reduced-motion: reduce){
  *{animation:none !important;transition:none !important}}
</style></head><body data-state="watching">
<div class="ambient"><div class="glow glow-a"></div>
<div class="glow glow-b"></div><div class="glow glow-alert"></div>
<div class="grain"></div></div>
<div class="app">
<header class="topbar glass rise">
  <div class="brand">
    <div class="mark"><svg width="22" height="22" viewBox="0 0 24 24"
      fill="none"><path d="M3 12h4l2.5-6 4 12L16 12h5" stroke="#fff"
      stroke-width="2.2" stroke-linecap="round"
      stroke-linejoin="round"/></svg></div>
    <div>
      <div class="logo">Build<span>Medic</span></div>
      <div class="tagline">On-call first responder for failed CI
        builds</div>
    </div>
  </div>
  <div class="spacer"></div>
  <span class="chip" id="seal-chip">chain: …</span>
  <span class="pill" id="agent-status">loading…</span>
  <span class="pill" id="kill-badge">kill switch: …</span>
  <button id="kill">■ KILL SWITCH — stop the agent</button>
</header>

<section class="hero glass rise rise-1" id="hero">
  <div class="hero-cell"><label>Agent</label>
    <div class="hero-val" id="hero-agent">—</div>
    <div class="hero-sub" id="hero-agent-sub"></div></div>
  <div class="hero-cell"><label>Kill switch</label>
    <div class="hero-val" id="hero-kill">—</div>
    <div class="hero-sub">checked before every tool call</div></div>
  <div class="hero-cell"><label>Audit chain</label>
    <div class="hero-val" id="hero-chain">—</div>
    <div class="hero-sub" id="hero-chain-sub"></div></div>
  <div class="hero-cell"><label>Latest failure</label>
    <div class="hero-val small" id="hero-failure">—</div>
    <div class="hero-sub" id="hero-failure-sub"></div></div>
</section>

<section class="card glass incident" id="incident-panel" hidden>
  <h2>⬣ Incident report — kill switch tripped</h2>
  <div id="incident-body"><p class="empty">Sealing the incident
    report from the audit trace…</p></div>
  <details class="full-report"><summary>Full sealed
    report</summary><pre id="incident-md"></pre></details>
</section>

<div class="grid">
  <section class="card glass rise rise-2" id="latest-run">
    <h2>Latest run</h2>
    <div id="latest-run-body"><p class="empty">loading…</p></div>
  </section>
  <section class="card glass rise rise-2" id="policy-panel">
    <h2>Policy — budgets &amp; decisions</h2>
    <div id="policy-body"><p class="empty">loading…</p></div>
  </section>
</div>

<section class="card glass full rise rise-3" id="timeline-card">
  <h2>Trace timeline — latest run</h2>
  <div class="timeline" id="rows"></div>
</section>

<section class="card glass full rise rise-4" id="history-card">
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
  if (['KILLED','FAILED','BLOCKED'].includes(status))
    return 'status-bad';
  return 'status-warn';
}
function detailText(data){
  return Object.entries(data || {}).map(([k,v]) =>
    k + ': ' + (typeof v === 'object' ? JSON.stringify(v) : v)
  ).join(' · ');
}
function renderLatest(events){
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
    html += '<div class="budgets">' + map.map(([label,key,n]) => {
      const cap = card.budgets[key];
      const pct = cap ? Math.min(100, Math.round(n * 100 / cap)) : 0;
      return '<span class="budget"><span>' + label + ':</span> <b>' +
        n + ' / ' + esc(cap) + '</b><span class="bar"><i style="' +
        'width:' + pct + '%"></i></span></span>';
    }).join('') + '</div>';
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
function dotClass(e){
  if (e.event === 'kill_switch_tripped') return 'kill';
  if (e.event === 'policy_decision'){
    return e.data.verdict === 'DENY' ? 'deny' :
           e.data.verdict === 'GATE' ? 'gate' : 'allow';
  }
  if (e.event === 'action_executed') return 'allow';
  if (e.event === 'action_withheld' || e.event === 'action_refused')
    return 'gate';
  return '';
}
function renderTimeline(events){
  const box = document.getElementById('rows');
  if (!events.length){
    box.innerHTML = '<p class="empty">No events yet.</p>';
    return;
  }
  box.innerHTML = events.map(e => {
    const time = (e.ts || '').replace('T',' ').replace('+00:00','');
    return '<div class="tl-item"><span class="tl-dot ' +
      dotClass(e) + '"></span><div class="tl-head">' +
      '<span class="tl-name">' + esc(e.event) + '</span>' +
      '<span class="tl-time">' + esc(time) + ' · seq ' + e.seq +
      '</span></div><div class="tl-detail">' +
      esc(detailText(e.data)) + '</div></div>';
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
  }).join('') || '<tr><td colspan="5" class="empty">No runs yet.' +
    '</td></tr>';
}
function renderSeal(d){
  const chip = document.getElementById('seal-chip');
  const val = document.getElementById('hero-chain');
  const sub = document.getElementById('hero-chain-sub');
  if (!d || d.ok === null || d.ok === undefined){
    chip.textContent = 'chain: no traces yet';
    chip.className = 'chip';
    val.textContent = '—'; val.className = 'hero-val';
    sub.textContent = '';
    return;
  }
  if (d.ok){
    chip.innerHTML = '<span class="dot"></span>chain: INTACT';
    chip.className = 'chip ok';
    val.textContent = 'Intact'; val.className = 'hero-val ok';
  } else {
    chip.textContent = 'chain: BROKEN ✗';
    chip.className = 'chip bad';
    val.textContent = 'BROKEN'; val.className = 'hero-val bad';
  }
  sub.textContent = d.message + (d.head_hash ?
    ' · head ' + d.head_hash.slice(0,10) + '…' : '');
}
function renderIncident(rep, killed){
  const panel = document.getElementById('incident-panel');
  if (!killed){ panel.hidden = true; return; }
  panel.hidden = false;
  const body = document.getElementById('incident-body');
  if (!rep){
    body.innerHTML = '<p class="empty">Sealing the incident report' +
      ' from the audit trace…</p>';
    return;
  }
  const c = rep.counts || {};
  let html = '<div class="sealrow">';
  html += '<span class="verdict ' +
    (rep.chain && rep.chain.ok ? 'allow' : 'deny') + '">CHAIN ' +
    (rep.chain && rep.chain.ok ? 'INTACT' : 'BROKEN') + '</span>';
  html += '<span class="verdict gate">SEAL ' +
    esc((rep.seal || '').slice(0,12)) + '…</span></div>';
  html += '<dl class="kv">';
  html += '<dt>Tripped at</dt><dd>' + esc(rep.tripped_at || '—') +
    '</dd>';
  if (rep.scope === 'idle'){
    html += '<dt>Scope</dt><dd>no run was active — session report' +
      '</dd>';
  } else {
    html += '<dt>Interrupted</dt><dd>before ' +
      esc(rep.stage || '—') + '</dd>';
    html += '<dt>Run</dt><dd>#' +
      esc(rep.run ? rep.run.github_run_id : '—') + ' · ' +
      esc(rep.run ? rep.run.status : '') + '</dd>';
  }
  if (rep.diagnosis){
    html += '<dt>Diagnosis</dt><dd>' + esc(rep.diagnosis.label) +
      ' <span class="detail">(' + esc(rep.diagnosis.failure_class) +
      ')</span></dd>';
  }
  html += '<dt>Actions</dt><dd>' + (c.actions || 0) +
    ' executed · ' + (c.decisions || 0) + ' policy decisions · ' +
    (c.denials || 0) + ' denied · ' + (c.withheld || 0) +
    ' withheld</dd>';
  html += '</dl>';
  body.innerHTML = html;
  document.getElementById('incident-md').textContent =
    rep.markdown || '';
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
  const decision = evData(d.events, 'planner_decision');
  const finished = evData(d.events, 'run_finished');
  const busy = !!(failure && !finished);
  if (d.killed){
    status.textContent = 'agent: HALTED';
    status.className = 'pill halted';
  } else if (busy){
    status.textContent = 'agent: handling run #' + failure.run_id;
    status.className = 'pill busy';
  } else {
    status.innerHTML = '<span class="dot"></span>agent: watching';
    status.className = 'pill ok';
  }
  document.body.dataset.state = d.killed ? 'tripped' :
    (busy ? 'busy' : 'watching');
  const heroAgent = document.getElementById('hero-agent');
  heroAgent.textContent = d.killed ? 'HALTED' :
    (busy ? 'Working' : 'Watching');
  heroAgent.className = 'hero-val ' +
    (d.killed ? 'bad' : busy ? 'warn' : 'ok');
  document.getElementById('hero-agent-sub').textContent =
    d.killed ? 'kill switch tripped — no further tool calls' :
    busy ? 'handling run #' + failure.run_id :
    'polling for failed runs';
  const heroKill = document.getElementById('hero-kill');
  heroKill.textContent = d.killed ? 'TRIPPED' : 'ARMED';
  heroKill.className = 'hero-val ' + (d.killed ? 'bad' : 'ok');
  const heroFailure = document.getElementById('hero-failure');
  const heroFailureSub = document.getElementById('hero-failure-sub');
  if (decision){
    heroFailure.textContent = decision.failure_class;
    heroFailureSub.textContent = decision.label +
      (failure ? ' · run #' + failure.run_id : '');
  } else if (failure){
    heroFailure.textContent = 'detected';
    heroFailureSub.textContent = 'run #' + failure.run_id +
      ' · diagnosing…';
  } else {
    heroFailure.textContent = '—';
    heroFailureSub.textContent = 'no failure recorded';
  }
  renderLatest(d.events);
  renderPolicy(d.events);
  renderTimeline(d.events);
  const h = await (await fetch('/history')).json();
  renderHistory(h.runs);
  const s = await (await fetch('/seal')).json();
  renderSeal(s);
  const rep = await (await fetch('/report')).json();
  renderIncident(rep.report, d.killed);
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


def _settle_report(trace_dir: str, kill: KillSwitch) -> None:
    """Guarantee the incident report exists after a trip.

    An in-flight run gets a few seconds to close KILLED and seal its
    own report (the agent's kill path does that). If no halted run
    appears, the trip landed between runs and the idle report is
    sealed here instead. Idempotent — safe to race the agent loop,
    which runs the same ensure. The console must never die over a
    report, so failures here are swallowed by design.
    """
    try:
        reports_dir = report_dir_for(trace_dir)
        deadline = time.time() + 6
        while time.time() < deadline:
            _, events = _latest_trace_events(trace_dir)
            status = None
            for event in events:
                if event.get("event") == "run_finished":
                    status = (event.get("data") or {}).get("status")
            if status == "KILLED":
                ensure_kill_report(trace_dir, reports_dir, kill.path)
                return
            time.sleep(0.3)
        ensure_kill_report(trace_dir, reports_dir, kill.path)
    except Exception:  # noqa: BLE001 — display process; see docstring
        pass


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
            elif self.path == "/seal":
                name, events = _latest_trace_events(trace_dir)
                if name is None:
                    payload = {
                        "trace_file": None, "ok": None,
                        "message": "no traces yet", "head_hash": None,
                    }
                else:
                    ok, message = verify_trace(
                        os.path.join(trace_dir, name)
                    )
                    payload = {
                        "trace_file": name,
                        "ok": ok,
                        "message": message,
                        "head_hash": events[-1].get("hash")
                        if events else None,
                    }
                self._send(200, "application/json",
                           json.dumps(payload).encode())
            elif self.path == "/report":
                body = json.dumps({
                    "report": latest_report(report_dir_for(trace_dir)),
                }).encode()
                self._send(200, "application/json", body)
            elif self.path == "/":
                self._send(200, "text/html; charset=utf-8",
                           _PAGE.encode())
            else:
                self._send(404, "text/plain", b"not found")

        def do_POST(self):
            if self.path == "/kill":
                kill.request_kill()
                threading.Thread(
                    target=_settle_report, args=(trace_dir, kill),
                    daemon=True,
                ).start()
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
