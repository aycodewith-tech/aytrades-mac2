"""
ARIA — app.py  (entry point + web server + UI)
==============================================
Run this file. It wires ``tools.py`` and ``brain.py`` together, serves the
web UI, and keeps every public name importable from ``app`` exactly as before.

Usage:
    python3 app.py                          # web UI
    python3 app.py --headless --input "..."
    python3 app.py --selftest
    python3 app.py --port 8791
"""
from __future__ import annotations

import os, sys, re, json, time, uuid, queue, shlex, shutil, signal, socket
import base64, hashlib, threading, subprocess, tempfile, argparse, platform
import logging, webbrowser, textwrap
from datetime import datetime, timedelta
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from typing import Optional, Any

import voice as _voice
from tools import *      # noqa: F401,F403  (re-export the old module surface)
from brain import *      # noqa: F401,F403  (re-export the old module surface)
import tools, brain, voice
_PROVIDER_OVERRIDE_FIELDS = tools.PROVIDER_OVERRIDE_FIELDS   # reasoning_tool_guard
_PROVIDER_PRESETS = tools._PROVIDER_PRESETS
_REASONING_TOOL_MODES = tools.REASONING_TOOL_MODES
import strategy              # Strategy Mode + journal (AYT 2.4 port)
import desk                  # Trading desk: signals · risk · profit target
import mt5auto               # MetaTrader 5 MCP: auto-install · detect · connect
from tools import _encode_image, _short_args

WEB_HTML = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,user-scalable=no">
<meta name="theme-color" content="#0f172a">
<title>AYTRADES - ARIA — macOS Agent</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
<style>
:root {
  --bg:#0f172a; --panel:#1e293b; --panel2:#334155; --border:#475569;
  --text:#e2e8f0; --dim:#94a3b8; --primary:#6366f1; --accent:#8b5cf6;
  --success:#10b981; --warning:#f59e0b; --danger:#ef4444; --info:#06b6d4;
  --mono:'SF Mono','Menlo','Consolas',monospace;
}
* { box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
html,body { margin:0; padding:0; height:100%; background:var(--bg); color:var(--text);
  font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
  font-size:14px; overflow:hidden; }
body { display:flex; flex-direction:column; }
#header { display:flex; align-items:center; gap:8px; padding:10px 14px;
  background:var(--panel); border-bottom:1px solid var(--border); flex-shrink:0; }
#brand { display:flex; align-items:baseline; gap:6px; }
#brand h1 { margin:0; font-size:17px; font-weight:700;
  background:linear-gradient(135deg,var(--primary),var(--accent));
  -webkit-background-clip:text; -webkit-text-fill-color:transparent; }
#brand small { font-size:10px; color:var(--dim); }
#actions { display:flex; gap:4px; margin-left:auto; }
#actions button { background:transparent; border:1px solid var(--border);
  color:var(--text); width:34px; height:34px; border-radius:6px; font-size:15px; cursor:pointer; }
#actions button:hover { background:var(--panel2); }
#device-bar { display:flex; align-items:center; gap:8px; padding:6px 14px;
  background:var(--panel); border-bottom:1px solid var(--border);
  font-size:11px; color:var(--dim); flex-shrink:0; }
#mode-badge { padding:2px 8px; border-radius:4px; font-weight:600; font-size:10px;
  letter-spacing:0.5px; text-transform:uppercase; }
#mode-badge.root { background:#064e3b; color:#6ee7b7; }
#mode-badge.native { background:#166534; color:#86efac; }
#mode-badge.none { background:#7f1d1d; color:#fca5a5; }
#device-info { flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
#device-bar { cursor:pointer; }
#device-bar .conn-cta { margin-left:auto; color:var(--primary);
  font-weight:600; font-size:11px; white-space:nowrap; }
#conn-steps { margin:8px 0 12px; padding-left:18px; font-size:13px;
  line-height:1.55; color:var(--text); }
#conn-steps li { margin-bottom:2px; }
#conn-steps code { background:var(--panel2); padding:1px 5px;
  border-radius:3px; font-family:var(--mono); font-size:11px; }
.conn-row { display:flex; gap:6px; align-items:center; margin-bottom:8px; }
.conn-row input { margin:0; }
.conn-row input[type=number] { flex:1; min-width:0; }
.conn-row .btn-primary, .conn-row .btn-secondary { padding:8px 14px;
  border-radius:8px; border:none; font-size:13px; font-weight:600;
  cursor:pointer; white-space:nowrap; }
.conn-row .btn-secondary { background:var(--panel2); color:var(--text);
  border:1px solid var(--border); }
.conn-status { font-size:12px; margin:4px 0 10px; min-height:16px; }
.conn-ok { color:var(--success); }
.conn-bad { color:var(--danger); }
.conn-wait { color:var(--warning); }
#session-bar { display:flex; gap:4px; padding:6px 14px; background:var(--panel);
  border-bottom:1px solid var(--border); flex-shrink:0; overflow-x:auto; align-items:center; }
#session-bar select { background:var(--panel2); color:var(--text);
  border:1px solid var(--border); border-radius:4px; padding:4px 8px;
  font-size:12px; flex:1; max-width:240px; min-width:120px; }
#session-bar button { background:var(--panel2); color:var(--text);
  border:1px solid var(--border); border-radius:4px; padding:4px 10px;
  font-size:11px; cursor:pointer; white-space:nowrap; }
#chat { flex:1; overflow-y:auto; padding:16px 14px; display:flex;
  flex-direction:column; gap:8px; -webkit-overflow-scrolling:touch; }
.msg { max-width:85%; word-wrap:break-word; white-space:pre-wrap;
  line-height:1.5; font-size:14px; animation:slideIn 0.15s ease-out; }
@keyframes slideIn { from { opacity:0; transform:translateY(4px); } to { opacity:1; transform:translateY(0); } }
.msg.user { align-self:flex-end; background:linear-gradient(135deg,#4f46e5,#7c3aed);
  padding:10px 14px; border-radius:16px 16px 4px 16px; color:white; }
.msg.agent { align-self:flex-start; background:var(--panel);
  padding:10px 14px; border-radius:16px 16px 16px 4px; }
.msg.tool { align-self:flex-start; font-family:var(--mono); font-size:11px;
  color:var(--dim); padding:3px 10px; margin-left:12px;
  border-left:2px solid var(--border); max-width:90%; }
.msg.tool.ok { color:var(--success); border-left-color:var(--success); }
.msg.tool.fail { color:var(--danger); border-left-color:var(--danger); }
.msg.phase { align-self:center; font-size:11px; color:var(--dim);
  font-style:italic; padding:2px 10px; }
.msg.error { align-self:stretch; color:var(--danger); background:#3f1d1d;
  padding:10px 14px; border-radius:8px; border:1px solid var(--danger); font-size:12px; }
.msg.subagent { align-self:stretch; font-size:12px; padding:8px 12px;
  border-left:3px solid var(--info); background:var(--panel); border-radius:6px; }
.msg.subagent .role { font-weight:700; color:var(--info); }
.msg.visual { align-self:stretch; padding:10px; background:var(--panel);
  border-radius:10px; border:1px solid var(--border); max-width:100%; }
.msg.visual h4 { margin:0 0 8px; font-size:12px; color:var(--dim);
  font-weight:600; text-transform:uppercase; letter-spacing:0.5px; }
.msg.visual canvas { max-width:100%; height:auto; }
.msg.visual iframe { width:100%; border:1px solid var(--border); border-radius:6px; }
.msg.visual .mermaid { background:#fff; padding:10px; border-radius:6px; }
#input-area { background:var(--panel); border-top:1px solid var(--border);
  padding:10px 14px; flex-shrink:0; padding-bottom:calc(10px + env(safe-area-inset-bottom)); }
#input-top { display:flex; gap:6px; margin-bottom:8px; align-items:center; }
#agent-select { flex:1; background:var(--panel2); color:var(--text);
  border:1px solid var(--border); border-radius:6px; padding:6px 10px; font-size:13px; }
#long-term-label { display:flex; align-items:center; gap:4px;
  font-size:11px; color:var(--dim); white-space:nowrap; }
#attachment-chips { display:flex; gap:4px; flex-wrap:wrap; margin-bottom:6px; }
.att-chip { background:var(--panel2); padding:3px 8px; border-radius:12px;
  font-size:11px; display:flex; align-items:center; gap:4px; max-width:200px; }
.att-chip button { background:none; border:none; color:var(--danger);
  cursor:pointer; font-size:14px; padding:0 2px; }
.att-chip span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
#input-bottom { display:flex; gap:8px; align-items:flex-end; }
#attach-btn { background:var(--panel2); border:1px solid var(--border);
  color:var(--text); width:44px; height:44px; border-radius:10px; font-size:18px; cursor:pointer; }
#mic-btn, #speak-btn { background:var(--panel2); border:1px solid var(--border);
  color:var(--text); width:44px; height:44px; border-radius:10px; font-size:18px; cursor:pointer; }
#mic-btn.voice-on { background:var(--danger); border-color:var(--danger); color:#fff;
  animation:vpulse 1.1s ease-in-out infinite; }
#speak-btn.voice-on { background:var(--primary); border-color:var(--primary); color:#fff; }
@keyframes vpulse { 0%,100% { box-shadow:0 0 0 0 rgba(239,68,68,.6); } 50% { box-shadow:0 0 0 8px rgba(239,68,68,0); } }
#input { flex:1; background:var(--panel2); color:var(--text);
  border:1px solid var(--border); border-radius:10px; padding:10px 12px;
  font-family:inherit; font-size:14px; resize:none; min-height:44px; max-height:180px; line-height:1.4; }
#input:focus { outline:none; border-color:var(--primary); }
#send { background:linear-gradient(135deg,var(--primary),var(--accent));
  color:white; border:none; padding:0 18px; height:44px;
  border-radius:10px; font-size:14px; font-weight:600; cursor:pointer; white-space:nowrap; }
#send:disabled { opacity:0.4; cursor:not-allowed; }
#stop { display:none; background:var(--danger); color:white; border:none;
  width:44px; height:44px; border-radius:10px; font-size:18px; cursor:pointer; }
#continue-bar { display:none; padding:6px 14px; background:var(--panel);
  border-top:1px solid var(--border); flex-shrink:0; }
#continue-bar.show { display:block; }
#continue-btn { width:100%; padding:10px; background:linear-gradient(135deg,#059669,#10b981);
  color:white; border:none; border-radius:8px; font-size:13px; font-weight:600; cursor:pointer; }
.modal-bg { position:fixed; inset:0; background:rgba(0,0,0,0.75);
  display:flex; align-items:center; justify-content:center; z-index:1000; padding:16px; }
.modal { background:var(--panel); border:1px solid var(--border);
  border-radius:12px; padding:20px; max-width:520px; width:100%;
  max-height:85vh; overflow-y:auto; box-shadow:0 20px 60px rgba(0,0,0,0.5); }
.modal h3 { margin:0 0 14px; font-size:17px; }
.modal p { margin:0 0 16px; font-size:14px; line-height:1.5;
  white-space:pre-wrap; word-break:break-word; color:var(--dim); }
.modal-buttons { display:flex; gap:8px; justify-content:flex-end; flex-wrap:wrap; margin-top:16px; }
.modal-buttons button { padding:10px 18px; border-radius:8px; border:none;
  font-size:13px; font-weight:600; cursor:pointer; }
.btn-primary { background:linear-gradient(135deg,var(--primary),var(--accent)); color:white; }
.btn-secondary { background:var(--panel2); color:var(--text); border:1px solid var(--border); }
.btn-danger { background:var(--danger); color:white; }
.btn-sm { padding:4px 10px !important; font-size:11px !important; }
.modal input[type=text], .modal input[type=password], .modal textarea, .modal select {
  width:100%; background:var(--panel2); color:var(--text);
  border:1px solid var(--border); border-radius:8px; padding:10px 12px;
  font-family:inherit; font-size:13px; margin-bottom:12px; }
.modal textarea { min-height:120px; resize:vertical; font-family:var(--mono); font-size:12px; }
.modal label { display:block; font-size:12px; color:var(--dim); margin-bottom:6px; font-weight:500; }
.modal label.check { display:flex; align-items:center; gap:8px;
  color:var(--text); font-size:13px; margin-bottom:10px; cursor:pointer; }
.modal input[type=checkbox] { width:16px; height:16px; }
.modal h4 { margin:16px 0 10px; font-size:12px; color:var(--primary);
  text-transform:uppercase; letter-spacing:1px; font-weight:600; }
.modal table { width:100%; font-size:12px; border-collapse:collapse; }
.modal table th { text-align:left; padding:8px 6px;
  border-bottom:1px solid var(--border); color:var(--dim);
  font-weight:600; font-size:11px; text-transform:uppercase; }
.modal table td { padding:8px 6px; border-bottom:1px solid var(--panel2); }
.plugin-actions { display:flex; gap:4px; }
.plugin-list { list-style:none; padding:0; margin:8px 0; }
.plugin-list li { display:flex; align-items:center; gap:8px;
  padding:6px 8px; background:var(--panel2); margin-bottom:4px; border-radius:6px;
  font-family:var(--mono); font-size:12px; }
.plugin-list li .name { flex:1; overflow:hidden; text-overflow:ellipsis; }
.tab-bar { display:flex; gap:4px; margin-bottom:12px;
  border-bottom:1px solid var(--border); padding-bottom:8px; }
.tab-bar button { background:transparent; border:1px solid var(--border);
  color:var(--dim); padding:6px 12px; border-radius:6px; font-size:12px; cursor:pointer; }
.tab-bar button.active { background:var(--primary); color:white; border-color:var(--primary); }
#toast { position:fixed; bottom:80px; left:50%; transform:translateX(-50%);
  background:var(--panel2); color:var(--text); padding:10px 20px;
  border-radius:20px; font-size:12px; opacity:0; transition:opacity 0.3s;
  z-index:2000; pointer-events:none; border:1px solid var(--border); }
#toast.show { opacity:1; }
@media (max-width: 600px) {
  #brand small { display:none; }
  .msg { max-width:95%; }
  .modal { padding:16px; }
}
#token-meter { font-family:var(--mono); font-size:11px; color:var(--info);
  white-space:nowrap; padding:2px 7px; border-radius:4px; background:var(--panel2); }
#strict-badge { padding:2px 8px; border-radius:4px; font-weight:700; font-size:10px;
  letter-spacing:0.5px; background:#7c2d12; color:#fdba74; display:none; }
/* ── Strategy Mode + Journal (ported from AYT ATM 2.4) ── */
#strat-badge { padding:2px 8px; border-radius:4px; font-weight:700; font-size:10px;
  letter-spacing:0.5px; background:#1e3a8a; color:#93c5fd; display:none; cursor:pointer; }
.tiny { font-size:11px; color:var(--dim); }
.step { display:flex; gap:8px; align-items:flex-start; background:var(--panel2);
  border:1px solid var(--border); border-radius:8px; padding:8px; margin-bottom:8px; }
.step.off { opacity:.5; }
.step .num { font-family:var(--mono); font-size:13px; color:#a5b4fc; min-width:20px;
  padding-top:9px; text-align:center; }
.step .body { flex:1; min-width:0; }
.step .body input[type=text] { margin-bottom:6px; }
.step .row2 { display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
.step .row2 .check { margin:0; font-size:11px; }
.mini { background:transparent; border:1px solid var(--border); color:var(--text);
  border-radius:5px; font-size:11px; padding:3px 8px; cursor:pointer; }
.mini:hover { background:var(--panel); }
.jrow { display:flex; gap:8px; padding:5px 0; border-bottom:1px solid var(--panel2);
  font-size:12px; align-items:baseline; }
.jrow .jt { color:var(--dim); font-family:var(--mono); font-size:10px; white-space:nowrap; }
.jrow .je { font-family:var(--mono); font-size:10px; padding:1px 6px; border-radius:4px;
  background:var(--panel2); color:var(--info); white-space:nowrap; }
.chip { background:transparent; border:1px solid var(--border); color:var(--dim);
  padding:4px 12px; border-radius:14px; font-size:11px; cursor:pointer; }
.chip.active { background:var(--primary); color:#fff; border-color:var(--primary); }
/* trading desk — risk grid · profit-target run · signal terminal */
.chips { display:flex; gap:6px; flex-wrap:wrap; }
.dk-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(168px,1fr)); gap:8px; margin:8px 0; }
.dk-cell { display:flex; flex-direction:column; gap:2px; }
.dk-cell label { font-size:11px; color:var(--dim); margin:0; }
.dk-run { background:var(--panel2); border:1px solid var(--border); border-radius:8px;
  padding:8px; font-size:12px; line-height:1.5; }
</style>
</head>
<body>
<div id="header">
  <div id="brand"><h1>AYTRADES - ARIA</h1><small>MACOS AGENT</small></div>
  <div id="actions">
    <button onclick="openStrategy()" title="Strategy Mode — your ordered steps the agent must follow">🎯</button>
    <button onclick="openJournal()" title="Journal">📓</button>
    <button onclick="openSettings()" title="Settings">⚙</button>
    <button onclick="openPlugins()" title="Plugins">🧩</button>
    <button onclick="openSchedules()" title="Schedules">📅</button>
    <button onclick="openLearnings()" title="Learned approaches">🧠</button>
  </div>
</div>
<div id="device-bar" onclick="openConnect()" title="macOS setup — click to see what ARIA uses to drive this Mac">
  <span id="mode-badge">…</span>
  <span id="strict-badge" title="Super Strict mode is ON — no chatter, only execute + verify">⚡ STRICT</span>
  <span id="strat-badge" onclick="openStrategy()" title="Active strategy — click to open Strategy Mode"></span>
  <span id="device-info">connecting…</span>
  <span id="token-meter" title="real-time token burner">🔥 0 tok</span>
  <span class="conn-cta" id="conn-cta">Connect</span>
</div>
<div id="session-bar">
  <select id="session-select" onchange="switchSession(this.value)"></select>
  <button onclick="newSession()">+ New</button>
  <button onclick="renameSession()">Rename</button>
  <button onclick="deleteSession()">✕</button>
</div>
<div id="chat"></div>
<div id="continue-bar">
  <button id="continue-btn" onclick="continueRun()">▶ Continue from where you left off</button>
</div>
<div id="input-area">
  <div id="attachment-chips"></div>
  <div id="input-top">
    <select id="agent-select"></select>
    <label id="long-term-label"><input type="checkbox" id="long-term-cb"> Long-term</label>
  </div>
  <div id="input-bottom">
    <button id="attach-btn" onclick="document.getElementById('file-input').click()" title="Attach file">📎</button>
    <input type="file" id="file-input" style="display:none" multiple onchange="handleFiles(this.files)">
    <button id="mic-btn" onclick="toggleMic()" title="Voice input (speech to text)">🎤</button>
    <button id="speak-btn" onclick="toggleVoiceMode()" title="Voice mode: speak replies">🔊</button>
    <textarea id="input" placeholder="Ask ARIA to do something…" rows="1"></textarea>
    <button id="stop" onclick="stopRun()">■</button>
    <button id="send" onclick="sendMessage()">Send</button>
  </div>
</div>
<div id="modals"></div>
<div id="toast"></div>

<script>
let lastId = 0, isRunning = false, sessions = [], pendingAttachments = [], lastIncomplete = false;
let cachedProviders = {};
const chartInstances = {};

function $(id) { return document.getElementById(id); }
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
async function api(path, opts) {
  try { const r = await fetch(path, opts); return await r.json(); }
  catch (e) { return {error: String(e)}; }
}
function toast(msg) {
  const t = $('toast'); t.textContent = msg; t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 2000);
}
function addMsg(role, text, extra) {
  const c = $('chat');
  const d = document.createElement('div');
  d.className = 'msg ' + role + (extra ? ' ' + extra : '');
  d.textContent = text;
  c.appendChild(d); c.scrollTop = c.scrollHeight;
  return d;
}
function clearChat() { $('chat').innerHTML = ''; }
let superStrict = false;
function applyStrictBadge(on) {
  superStrict = !!on;
  const sb = $('strict-badge');
  if (sb) sb.style.display = on ? 'inline-block' : 'none';
}
function renderTokens(s) {
  if (!s) return;
  const el = $('token-meter'); if (!el) return;
  const r = s.run || {}; const ses = s.session || {};
  el.textContent = '🔥 ' + (r.total_tokens || 0).toLocaleString() + ' tok · $' +
    Number(r.cost_usd || 0).toFixed(4) + ' · ⚡' +
    Number(s.burn_rate_per_min || 0).toLocaleString() + '/min';
  el.title = 'This run: ' + (r.prompt_tokens || 0) + ' in / ' + (r.completion_tokens || 0) +
    ' out · ' + (r.calls || 0) + ' calls' + (r.estimated ? ' (estimated)' : '') +
    '\nSession total: ' + (ses.total_tokens || 0).toLocaleString() + ' tok · $' +
    Number(ses.cost_usd || 0).toFixed(4) +
    '\nElapsed: ' + (s.elapsed_s || 0) + 's · ' + (s.provider || '') + '/' + (s.model || '');
}
async function refreshTokens() {
  try { renderTokens(await api('/api/tokens')); } catch (e) {}
}

function addVisual(viz) {
  const c = $('chat');
  const div = document.createElement('div');
  div.className = 'msg visual';
  const title = viz.title ? `<h4>${esc(viz.title)}</h4>` : '';
  div.innerHTML = title;
  if (viz.type === 'chart') {
    const canvas = document.createElement('canvas');
    canvas.id = 'chart-' + viz.id;
    div.appendChild(canvas);
    c.appendChild(div); c.scrollTop = c.scrollHeight;
    if (typeof Chart !== 'undefined') {
      try {
        const cfg = { type: viz.chart_type || 'bar', data: viz.data || {},
          options: Object.assign({responsive: true, maintainAspectRatio: true}, viz.options || {})};
        chartInstances[viz.id] = new Chart(canvas, cfg);
      } catch (e) {
        div.innerHTML += `<p style="color:var(--danger)">Chart error: ${esc(e.message)}</p>`;
      }
    } else {
      div.innerHTML += '<p style="color:var(--dim)">Chart.js not loaded</p>';
    }
  } else if (viz.type === 'diagram') {
    const mdiv = document.createElement('div');
    mdiv.className = 'mermaid';
    mdiv.textContent = viz.content || '';
    div.appendChild(mdiv);
    c.appendChild(div); c.scrollTop = c.scrollHeight;
    if (typeof mermaid !== 'undefined') {
      try { mermaid.run({nodes: [mdiv]}); } catch (e) {}
    }
  } else if (viz.type === 'html') {
    const iframe = document.createElement('iframe');
    iframe.sandbox = 'allow-scripts';
    iframe.srcdoc = viz.content || '';
    iframe.style.cssText = 'width:100%;height:420px;border:1px solid #475569;border-radius:6px;background:#1e293b';
    div.appendChild(iframe);
    c.appendChild(div); c.scrollTop = c.scrollHeight;
  }
}

async function handleFiles(files) {
  for (const f of files) {
    const reader = new FileReader();
    reader.onload = async () => {
      const b64 = reader.result.split(',')[1];
      const res = await api('/api/upload', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: f.name, type: f.type, data: b64}),
      });
      if (res.id) {
        pendingAttachments.push(res);
        renderAttachments();
        await api('/api/session/attach', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({id: res.id}),
        });
      } else { toast('Upload failed: ' + (res.error || 'unknown')); }
    };
    reader.readAsDataURL(f);
  }
}

function renderAttachments() {
  const c = $('attachment-chips');
  c.innerHTML = '';
  pendingAttachments.forEach((att, i) => {
    const chip = document.createElement('div');
    chip.className = 'att-chip';
    chip.innerHTML = `<span>📎 ${esc(att.name)}</span><button onclick="removeAttachment(${i})">×</button>`;
    c.appendChild(chip);
  });
}
function removeAttachment(idx) { pendingAttachments.splice(idx, 1); renderAttachments(); }

async function poll() {
  try {
    const r = await api(`/api/poll?since=${lastId}&timeout=25`);
    try {
      if (r.events) for (const ev of r.events) handleEvent(ev);
    } finally {
      if (r.next_id) lastId = r.next_id;
    }
  } catch (e) {}
  setTimeout(poll, 100);
}

function handleEvent(ev) {
  if (ev.type === 'agent_event') {
    const k = ev.kind, p = ev.payload;
    if (k === 'phase') addMsg('phase', p);
    else if (k === 'step') {
      const [i, total, desc, state] = p;
      const mark = {running:'▸', ok:'✓', fail:'✕'}[state] || '·';
      addMsg('tool', `[${i}/${total}] ${mark} ${desc}`,
              state === 'ok' ? 'ok' : (state === 'fail' ? 'fail' : ''));
    } else if (k === 'stream') { if (!superStrict) addMsg('agent', String(p)); }
    else if (k === 'tokens') renderTokens(p);
  } else if (ev.type === 'confirm_request') showConfirm(ev);
  else if (ev.type === 'run_start') {
    isRunning = true; $('send').disabled = true; $('stop').style.display = 'block';
    $('continue-bar').classList.remove('show');
  } else if (ev.type === 'run_end') {
    isRunning = false; $('send').disabled = false; $('stop').style.display = 'none';
    lastIncomplete = !!ev.incomplete;
    if (ev.tokens) renderTokens(ev.tokens);
    if (lastIncomplete) $('continue-bar').classList.add('show');
    refreshSessions();
  } else if (ev.type === 'schedule_fired') {
    addMsg('phase', `📅 Schedule fired: ${ev.agent}`);
  } else if (ev.type === 'visual') {
    addVisual(ev.data);
  } else if (ev.type === 'subagent_start') {
    const d = addMsg('subagent', '');
    d.innerHTML = `<div class="role">🔹 Subagent [${esc(ev.role)}]</div><div>${esc(ev.task)}</div>`;
  } else if (ev.type === 'subagent_end') {
  } else if (ev.type === 'subagent_output') {
    const d = addMsg('subagent', '');
    d.innerHTML = `<div class="role">✔ Subagent [${esc(ev.role)}] done</div><div style="font-size:11px;margin-top:4px;color:var(--dim)">${esc(ev.output)}</div>`;
  } else if (ev.type === 'final_output') {
    const chat = $('chat');
    const lastMsg = chat.lastElementChild;
    const lastIsAgent = lastMsg && lastMsg.classList.contains('agent');
    const lastText = lastIsAgent ? (lastMsg.textContent || '').trim() : '';
    const finalText = (ev.text || '').trim();
    if (finalText && finalText !== lastText) {
      addMsg('agent', ev.text);
    }
    // Voice mode only: speak the reply, summarising long answers first.
    if (finalText && voiceMode && voiceSettings.auto_speak) speakReply(finalText);
  }
}

function showConfirm(ev) {
  const modal = document.createElement('div'); modal.className = 'modal-bg';
  let body = `<h3>${esc(ev.title)}</h3><p>${esc(ev.message)}</p>`;
  let btns = '';
  if (ev.kind === 'yesno') {
    btns = `<button class="btn-danger" onclick="answer('${ev.req_id}', false)">Cancel</button>
            <button class="btn-primary" onclick="answer('${ev.req_id}', true)">Confirm</button>`;
  } else if (ev.kind === 'input') {
    body += `<input type="text" id="ci-${ev.req_id}" value="${esc(ev.default || '')}" placeholder="Your answer…">`;
    btns = `<button class="btn-secondary" onclick="answer('${ev.req_id}', '')">Skip</button>
            <button class="btn-primary" onclick="answerInput('${ev.req_id}')">Send</button>`;
  } else if (ev.kind === 'choice') {
    btns = ev.options.map((o, i) =>
      `<button class="${i === 0 ? 'btn-primary' : 'btn-secondary'}" onclick='answer(${JSON.stringify(ev.req_id)}, ${JSON.stringify(o)})'>${esc(o)}</button>`
    ).join('');
  }
  modal.innerHTML = `<div class="modal">${body}<div class="modal-buttons">${btns}</div></div>`;
  $('modals').appendChild(modal);
  const inp = modal.querySelector('input[type=text]');
  if (inp) setTimeout(() => inp.focus(), 100);
}
async function answer(reqId, value) {
  await api('/api/confirm', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({req_id: reqId, value})});
  $('modals').innerHTML = '';
}
function answerInput(reqId) { const val = $('ci-' + reqId).value; answer(reqId, val); }

async function sendMessage() {
  if (isRunning) return;
  const input = $('input').value.trim();
  const agent = $('agent-select').value;
  if (!input) return;
  addMsg('user', input);
  $('input').value = ''; $('input').style.height = 'auto';
  await api('/api/run', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({agent, input, long_term: $('long-term-cb').checked})});
  pendingAttachments = []; renderAttachments();
}

async function stopRun() { await api('/api/cancel', {method: 'POST'}); }
async function continueRun() {
  if (isRunning) return;
  await api('/api/continue', {method: 'POST'});
  $('continue-bar').classList.remove('show');
}

let lastMode = null;
async function refreshStatus() {
  const d = await api('/api/status');
  if (d.error) return;
  const badge = $('mode-badge');
  badge.textContent = d.mode; badge.className = d.mode;
  $('device-info').textContent = `${d.device || 'Mac'} · ${d.platform || 'macOS'} ${d.os || d.windows || '?'}`;
  $('device-info').style.color = '';
  const cta = $('conn-cta');
  if (cta) cta.textContent = (d.acc === 'granted') ? 'Ready ✓' : 'Setup →';
  lastMode = d.mode;
}
async function refreshAgents() {
  const d = await api('/api/agents');
  const sel = $('agent-select'); sel.innerHTML = '';
  for (const a of d.agents || []) {
    const o = document.createElement('option'); o.value = a.name; o.textContent = a.name;
    sel.appendChild(o);
  }
}
async function refreshSessions() {
  const d = await api('/api/sessions');
  sessions = d.sessions || [];
  const sel = $('session-select'); sel.innerHTML = '';
  for (const s of sessions) {
    const o = document.createElement('option'); o.value = s.id;
    o.textContent = s.title + (s.current ? ' ●' : '') + ` (${s.count})`;
    if (s.current) o.selected = true;
    sel.appendChild(o);
  }
}
async function loadMessages() {
  const d = await api('/api/session/messages');
  clearChat();
  for (const m of d.messages || []) addMsg(m.role === 'user' ? 'user' : 'agent', m.content);
  if (d.last_run_incomplete) $('continue-bar').classList.add('show');
}
async function switchSession(id) {
  await api('/api/sessions/switch', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id})});
  await loadMessages(); await refreshSessions();
}
async function newSession() {
  const title = prompt('Session title (blank = auto):', '');
  if (title === null) return;
  await api('/api/sessions/new', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({title})});
  await loadMessages(); await refreshSessions();
}
async function renameSession() {
  const id = $('session-select').value;
  const s = sessions.find(x => x.id === id);
  const title = prompt('New title:', s?.title || '');
  if (title === null) return;
  await api('/api/sessions/rename', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id, title})});
  await refreshSessions();
}
async function deleteSession() {
  const id = $('session-select').value;
  if (!confirm('Delete this session?')) return;
  await api('/api/sessions/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id})});
  await loadMessages(); await refreshSessions();
}

function updateModelOptions() {
  const sel = $('s-provider');
  if (!sel) return;
  const p = sel.value;
  const info = cachedProviders[p] || {};
  const models = info.models || [];
  const def = info.default_model || (models[0] || '');
  const dl = $('s-model-list');
  const inp = $('s-model');
  if (!dl || !inp) return;
  dl.innerHTML = '';
  for (const m of models) {
    const o = document.createElement('option');
    o.value = m;
    dl.appendChild(o);
  }
  // If the current model isn't a preset for the new provider, reset to its default.
  if (def && models.indexOf(inp.value) === -1) {
    inp.value = def;
  }
}

async function openSettings() {
  const d = await api('/api/settings');
  const s = d.settings || {}; const keys = s.keys || {};
  if (!voiceLangs.length) await loadVoiceSettings();
  const vs = Object.assign({}, voiceSettings, s.voice || {});
  function langOpts(sel) {
    return (voiceLangs || []).map(l =>
      `<option value="${esc(l.code)}" ${l.code === sel ? 'selected' : ''}>${esc(l.label)}</option>`).join('');
  }
  const providers = d.providers || {};
  cachedProviders = providers;
  const dp = d.effective_provider || s.default_provider || 'openai';
  const dm = d.effective_model || s.default_model || '';

  let providerOpts = '';
  for (const [k, v] of Object.entries(providers)) {
    providerOpts += `<option value="${k}" ${k === dp ? 'selected' : ''}>${esc(v.label || k)}</option>`;
  }
  const pInfo = providers[dp] || {};
  const models = pInfo.models || [];
  const selModel = dm || pInfo.default_model || (models[0] || '');
  let modelOpts = '';
  for (const m of models) {
    modelOpts += `<option value="${esc(m)}"></option>`;
  }

  let html = `<div class="modal">
    <h3>Settings</h3>
    <h4>🎯 Default Model</h4>
    <label>Default provider</label>
    <select id="s-provider" onchange="updateModelOptions()">${providerOpts}</select>
    <label>Default model <span style="color:var(--dim);font-size:10px;font-weight:400">(type any model name)</span></label>
    <input type="text" id="s-model" list="s-model-list" value="${esc(selModel)}" placeholder="e.g. gpt-4o-mini, claude-sonnet-4-5, or your custom model">
    <datalist id="s-model-list">${modelOpts}</datalist>
    <p style="font-size:11px;color:var(--dim)">Used by all built-in agents (Auto-Pilot, Vision, Communications). The list is only a suggestion — type any model name your provider supports. If the stored provider has no key, ARIA automatically uses the first provider that does.</p>
    <h4>🧠 AI Brain Improvements</h4>
    <label class="check"><input type="checkbox" id="s-brain" ${s.brain_improvements ? 'checked' : ''}>
      Save and reuse successful automation sequences</label>
    <label class="check"><input type="checkbox" id="s-adaptive" ${s.adaptive_thinking ? 'checked' : ''}>
      Adaptive thinking (auto-adjust effort)</label>
    <label>Thinking effort</label>
    <select id="s-effort">
      <option value="auto" ${s.thinking_effort==='auto'?'selected':''}>Auto (adaptive)</option>
      <option value="low" ${s.thinking_effort==='low'?'selected':''}>Low — fast, cheap</option>
      <option value="medium" ${s.thinking_effort==='medium'?'selected':''}>Medium — balanced</option>
      <option value="high" ${s.thinking_effort==='high'?'selected':''}>High — thorough</option>
    </select>
    <label>When tools are attached (reasoning_effort guard)</label>
    <select id="s-reason-mode">
      <option value="omit" ${(s.reasoning_tool_mode||'omit')==='omit'?'selected':''}>Omit reasoning_effort — fix HTTP 400 (recommended)</option>
      <option value="none" ${s.reasoning_tool_mode==='none'?'selected':''}>Send reasoning_effort = "none"</option>
      <option value="responses" ${s.reasoning_tool_mode==='responses'?'selected':''}>Use /v1/responses endpoint (keeps full reasoning)</option>
      <option value="keep" ${s.reasoning_tool_mode==='keep'?'selected':''}>Keep — send as before (may 400 on some models)</option>
    </select>
    <p style="font-size:11px;color:var(--dim)">Providers like gpt-6.2-sol / gpt-6-luna refuse
    "Function tools with reasoning_effort" on /v1/chat/completions. "Omit" drops
    reasoning_effort only on rounds that carry tools; rounds without tools still get it.</p>
    <label>Max tools sent per request <span style="color:var(--dim);font-size:10px;font-weight:400">(blank = default 128)</span></label>
    <input type="number" id="s-max-tools" value="${esc(String(s.max_tools ?? ''))}" min="1" max="1000" placeholder="128">
    <label>Max subagents (parallel helpers)</label>
    <input type="number" id="s-max-subs" value="${s.max_subagents || 5}" min="1" max="20">
    <h4>⚡ Super Strict mode</h4>
    <label class="check"><input type="checkbox" id="s-super-strict" ${s.super_strict ? 'checked' : ''}>
      Super Strict — zero chatter: plan → execute → verify → done</label>
    <label class="check"><input type="checkbox" id="s-plan-mode" ${s.plan_mode !== false ? 'checked' : ''}>
      Task planning — split tasks into verified steps</label>
    <label class="check"><input type="checkbox" id="s-token-meter" ${s.token_meter !== false ? 'checked' : ''}>
      Real-time token burner meter</label>
    <h4>Safety</h4>
    <label class="check"><input type="checkbox" id="s-auto-confirm" ${s.auto_confirm ? 'checked' : ''}>
      Auto-confirm all actions <span style="color:var(--warning)">⚠</span></label>
    <label class="check"><input type="checkbox" id="s-dry-run" ${s.dry_run ? 'checked' : ''}>
      Dry run (plan only)</label>
    <label class="check"><input type="checkbox" id="s-supervisor" ${s.supervisor ? 'checked' : ''}>
      Supervisor verification</label>
    <h4>Round limits</h4>
    <label>Max rounds (normal runs)</label>
    <input type="number" id="s-max-rounds" value="${esc(String(s.max_rounds ?? 40))}" min="1" max="200">
    <label>Max rounds (long-term mode)</label>
    <input type="number" id="s-long-max-rounds" value="${esc(String(s.long_term_max_rounds ?? 200))}" min="1" max="500">
    <h4>🎙 Voice (speech to text &amp; text to speech)</h4>
    <label class="check"><input type="checkbox" id="s-voice-enabled" ${vs.voice_enabled ? 'checked' : ''}>
      Show voice controls (mic + speaker)</label>
    <label class="check"><input type="checkbox" id="s-auto-speak" ${vs.auto_speak ? 'checked' : ''}>
      In voice mode, automatically speak each reply</label>
    <label>Speech input language (microphone)</label>
    <select id="s-stt-lang">${langOpts(vs.stt_lang)}</select>
    <label>Text-to-speech language (voice)</label>
    <select id="s-tts-lang">${langOpts(vs.tts_lang)}</select>
    <label>Speaking rate <span id="s-rate-val" style="color:var(--dim)">${esc(String(vs.tts_rate))}</span></label>
    <input type="range" id="s-tts-rate" min="0.5" max="2" step="0.05" value="${esc(String(vs.tts_rate))}"
           oninput="$('s-rate-val').textContent=this.value">
    <label>Voice pitch <span id="s-pitch-val" style="color:var(--dim)">${esc(String(vs.tts_pitch))}</span></label>
    <input type="range" id="s-tts-pitch" min="0" max="2" step="0.05" value="${esc(String(vs.tts_pitch))}"
           oninput="$('s-pitch-val').textContent=this.value">
    <label>Summarise replies for speech when longer than (characters)</label>
    <input type="number" id="s-summary-threshold" value="${esc(String(vs.summary_threshold ?? 280))}" min="60" max="5000">
    <div style="font-size:10px;color:var(--dim);margin:-4px 0 6px">Voice only — on-screen answers are never shortened.</div>
    <div style="font-size:10px;color:var(--dim);margin-bottom:6px">${(SR ? '' : '⚠ Speech recognition unavailable in this browser. ') + (SS ? '' : '⚠ Speech synthesis unavailable.')}</div>
    <h4>API Keys</h4>`;
  const _ovs = (s.provider_overrides || {});
  const _cps = (s.custom_providers || {});
  for (const p of [...new Set([...Object.keys(providers), ...Object.keys(_cps)])]) {
    html += `<label>${esc(p)}</label>
             <input type="password" id="key-${esc(p)}" value="${esc(keys[p] || '')}" placeholder="sk-...">`;
  }
  html += `<h4>🔌 Manual endpoint configuration</h4>
    <p style="font-size:11px;color:var(--dim)">Override the API endpoint (base URL), adapter,
    default model or model list for any provider — or add your own provider. Leave a field
    blank to keep the built-in value. Changes apply immediately and survive restarts.</p>
    <div id="s-endpoints">`;
  for (const [pk, pv] of Object.entries(providers)) {
    if (_cps[pk]) continue;                    // custom providers get their own row below
    const o = _ovs[pk] || {};
    html += `<div class="ep-row" data-provider="${esc(pk)}" style="border:1px solid var(--border);border-radius:8px;padding:8px;margin-bottom:8px">
      <strong style="font-size:12px">${esc(pv.label || pk)} <span style="color:var(--dim);font-weight:400">(${esc(pk)})</span></strong>
      <label style="font-size:11px">Base URL / endpoint <span style="color:var(--dim)">(blank = ${esc(pv.base_url || 'built-in')})</span></label>
      <input type="text" class="ep-url" data-p="${esc(pk)}" value="${esc(o.base_url || '')}" placeholder="${esc(pv.base_url || 'built-in default')}">
      <label style="font-size:11px">Adapter</label>
      <select class="ep-adapter" data-p="${esc(pk)}">
        <option value="" ${!o.adapter?'selected':''}>built-in (${esc(pv.adapter || 'openai')})</option>
        <option value="openai" ${o.adapter==='openai'?'selected':''}>openai (chat/completions)</option>
        <option value="anthropic" ${o.adapter==='anthropic'?'selected':''}>anthropic</option>
        <option value="gemini" ${o.adapter==='gemini'?'selected':''}>gemini</option>
      </select>
      <label style="font-size:11px">Default model override</label>
      <input type="text" class="ep-model" data-p="${esc(pk)}" value="${esc(o.default_model || '')}" placeholder="${esc(pv.default_model || '')}">
      <label style="font-size:11px">Model list override (comma separated)</label>
      <input type="text" class="ep-models" data-p="${esc(pk)}" value="${esc((o.models || []).join(', '))}" placeholder="${esc((pv.models || []).join(', '))}">
    </div>`;
  }
  for (const [pk, c] of Object.entries(_cps)) {
    html += `<div class="ep-row ep-custom" data-provider="${esc(pk)}" style="border:1px dashed var(--accent);border-radius:8px;padding:8px;margin-bottom:8px">
      <strong style="font-size:12px;color:var(--accent)">custom: ${esc(pk)}</strong>
      <label style="font-size:11px">Base URL / endpoint</label>
      <input type="text" class="ep-url" data-p="${esc(pk)}" value="${esc(c.base_url || '')}">
      <label style="font-size:11px">Adapter</label>
      <select class="ep-adapter" data-p="${esc(pk)}">
        <option value="openai" ${c.adapter!=='anthropic'&&c.adapter!=='gemini'?'selected':''}>openai</option>
        <option value="anthropic" ${c.adapter==='anthropic'?'selected':''}>anthropic</option>
        <option value="gemini" ${c.adapter==='gemini'?'selected':''}>gemini</option>
      </select>
      <label style="font-size:11px">Default model</label>
      <input type="text" class="ep-model" data-p="${esc(pk)}" value="${esc(c.default_model || '')}">
      <label style="font-size:11px">Model list (comma separated)</label>
      <input type="text" class="ep-models" data-p="${esc(pk)}" value="${esc((c.models || []).join(', '))}">
      <label style="font-size:11px">Delete this custom provider</label>
      <input type="checkbox" class="ep-delete" data-p="${esc(pk)}">
    </div>`;
  }
  html += `</div>
    <div style="border:1px dashed var(--border);border-radius:8px;padding:8px;margin-bottom:8px">
      <strong style="font-size:12px">➕ Add a custom provider</strong>
      <label style="font-size:11px">Provider id (no spaces)</label><input type="text" id="np-id" placeholder="mylab">
      <label style="font-size:11px">Label</label><input type="text" id="np-label" placeholder="My Lab">
      <label style="font-size:11px">Base URL / endpoint</label><input type="text" id="np-url" placeholder="https://api.example.com/v1/chat/completions">
      <label style="font-size:11px">Adapter</label>
      <select id="np-adapter"><option value="openai">openai</option><option value="anthropic">anthropic</option><option value="gemini">gemini</option></select>
      <label style="font-size:11px">Default model</label><input type="text" id="np-model" placeholder="my-model">
      <label style="font-size:11px">Model list (comma separated)</label><input type="text" id="np-models" placeholder="my-model, my-model-mini">
    </div>
    <div class="modal-buttons">
    <button class="btn-secondary" onclick="closeModal()">Cancel</button>
    <button class="btn-primary" onclick="saveSettings()">Save</button>
  </div></div>`;
  const m = document.createElement('div'); m.className = 'modal-bg'; m.innerHTML = html;
  $('modals').appendChild(m);
}

async function saveSettings() {
  const keys = {};
  document.querySelectorAll('#modals input[id^="key-"]').forEach(inp => {
    const p = inp.id.slice(4);
    const v = inp.value.trim();
    if (v && !v.startsWith('•')) keys[p] = v;
  });
  const strictOn = $('s-super-strict').checked;
  await api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      super_strict: strictOn,
      plan_mode: $('s-plan-mode').checked,
      token_meter: $('s-token-meter').checked,
      auto_confirm: $('s-auto-confirm').checked,
      dry_run: $('s-dry-run').checked,
      supervisor: $('s-supervisor').checked,
      brain_improvements: $('s-brain').checked,
      adaptive_thinking: $('s-adaptive').checked,
      thinking_effort: $('s-effort').value,
      reasoning_tool_mode: $('s-reason-mode') ? $('s-reason-mode').value : 'omit',
      max_tools: $('s-max-tools') && $('s-max-tools').value ? parseInt($('s-max-tools').value) : 0,
      provider_overrides: (() => {
        const out = {};
        document.querySelectorAll('#s-endpoints .ep-row:not(.ep-custom)').forEach(row => {
          const p = row.dataset.provider;
          const o = {};
          const url = row.querySelector('.ep-url').value.trim();
          const ad = row.querySelector('.ep-adapter').value;
          const dm = row.querySelector('.ep-model').value.trim();
          const ml = row.querySelector('.ep-models').value.trim();
          if (url) o.base_url = url;
          if (ad) o.adapter = ad;
          if (dm) o.default_model = dm;
          if (ml) o.models = ml;
          if (Object.keys(o).length) out[p] = o;
          else out[p] = {_clear: true};
        });
        return out;
      })(),
      custom_providers: (() => {
        const out = {};
        document.querySelectorAll('#s-endpoints .ep-custom').forEach(row => {
          const p = row.dataset.provider;
          const del = row.querySelector('.ep-delete');
          out[p] = {base_url: row.querySelector('.ep-url').value.trim(),
                    adapter: row.querySelector('.ep-adapter').value,
                    default_model: row.querySelector('.ep-model').value.trim(),
                    models: row.querySelector('.ep-models').value.trim(),
                    _delete: del ? del.checked : false};
        });
        const nid = ($('np-id') || {}).value;
        if (nid && nid.trim()) {
          out[nid.trim()] = {label: ($('np-label')||{}).value || nid.trim(),
                             base_url: ($('np-url')||{}).value.trim(),
                             adapter: ($('np-adapter')||{}).value || 'openai',
                             default_model: ($('np-model')||{}).value.trim(),
                             models: ($('np-models')||{}).value.trim()};
        }
        return out;
      })(),
      max_subagents: parseInt($('s-max-subs').value) || 5,
      max_rounds: parseInt($('s-max-rounds').value) || 40,
      long_term_max_rounds: parseInt($('s-long-max-rounds').value) || 200,
      default_provider: $('s-provider').value,
      default_model: $('s-model').value,
      keys,
      voice: {
        voice_enabled: $('s-voice-enabled').checked,
        auto_speak: $('s-auto-speak').checked,
        stt_lang: $('s-stt-lang').value,
        tts_lang: $('s-tts-lang').value,
        tts_rate: parseFloat($('s-tts-rate').value) || 1.0,
        tts_pitch: parseFloat($('s-tts-pitch').value) || 1.0,
        tts_voice: voiceSettings.tts_voice || '',
        summary_threshold: parseInt($('s-summary-threshold').value) || 280,
      },
    })});
  closeModal(); applyStrictBadge(strictOn); toast('Settings saved');
}

let currentPluginTab = 'plugins';
async function openPlugins() {
  const d = await api('/api/plugins');
  const plugins = d.plugins || [];
  const files = d.files || [];
  const mcpData = await api('/api/mcp');
  const mcpServers = mcpData.servers || [];
  const readme = await api('/api/plugins/readme');
  let tabs = `<div class="tab-bar">
    <button class="${currentPluginTab==='plugins'?'active':''}" onclick="switchPluginTab('plugins')">Plugins (${plugins.length})</button>
    <button class="${currentPluginTab==='mcp'?'active':''}" onclick="switchPluginTab('mcp')">MCP (${mcpServers.length})</button>
    <button class="${currentPluginTab==='readme'?'active':''}" onclick="switchPluginTab('readme')">📖 How to build</button>
  </div>`;
  let body = '';
  if (currentPluginTab === 'plugins') {
    body = `<p>Plugin folder: <code>${esc(d.dir)}</code></p>
            <div class="plugin-actions" style="margin-bottom:8px">
              <button class="btn-primary btn-sm" onclick="importPlugin()">📥 Import</button>
              <button class="btn-secondary btn-sm" onclick="reloadPlugins()">↻ Reload</button>
            </div>`;
    if (plugins.length) {
      body += `<ul class="plugin-list">`;
      for (const p of plugins) {
        body += `<li><span class="name">${esc(p)}</span>
          <button class="btn-secondary btn-sm" onclick="editPlugin('${esc(p)}')">✏ Edit</button>
          <button class="btn-danger btn-sm" onclick="deletePlugin('${esc(p)}')">🗑</button>
        </li>`;
      }
      body += `</ul>`;
    } else { body += `<p><em>No plugins loaded</em></p>`; }
    if (files.length) {
      body += `<p style="font-size:11px;margin-top:12px">Files on disk: ${files.map(f => `<code>${esc(f)}</code>`).join(', ')}</p>`;
    }
  } else if (currentPluginTab === 'mcp') {
    body = `<p>MCP (Model Context Protocol) servers run as local processes; their tools are
            exposed to the agent as <code>mcp_&lt;tool&gt;</code>.</p>
            <button class="btn-primary btn-sm" onclick="addMCPServer()">+ Add MCP Server</button>
            <table style="margin-top:12px">
              <thead><tr><th>Name</th><th>Command</th><th></th></tr></thead><tbody>`;
    const disMap = mcpData.disabled_tools || {};
    for (const s of mcpServers) {
      const nOff = (disMap[s.name] || []).length;
      body += `<tr><td>${esc(s.name)}</td><td><code>${esc(s.command)}</code></td>
        <td><button class="btn-secondary btn-sm" onclick="mcpTools('${esc(s.name)}')">🔧 Tools${nOff ? ' (' + nOff + ' off)' : ''}</button>
            <button class="btn-secondary btn-sm" onclick="editMCPServer('${esc(s.name)}','${esc(s.command)}')">✏ Edit</button>
            <button class="btn-danger btn-sm" onclick="delMCPServer('${esc(s.name)}')">🗑</button></td></tr>`;
    }
    if (!mcpServers.length) body += '<tr><td colspan="3"><em>no servers</em></td></tr>';
    body += `</tbody></table>`;
  } else {
    body = `<pre style="white-space:pre-wrap;font-family:var(--mono);font-size:11px;background:var(--panel2);padding:12px;border-radius:6px">${esc(readme.text || '')}</pre>`;
  }
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:640px"><h3>Plugins & MCP</h3>${tabs}${body}
    <div class="modal-buttons"><button class="btn-secondary" onclick="closeModal()">Close</button></div></div>`;
  $('modals').appendChild(m);
}
function switchPluginTab(tab) { currentPluginTab = tab; closeModal(); openPlugins(); }

async function importPlugin() {
  const inp = document.createElement('input');
  inp.type = 'file'; inp.accept = '.py';
  inp.onchange = async () => {
    const f = inp.files[0]; if (!f) return;
    const reader = new FileReader();
    reader.onload = async () => {
      const content = reader.result;
      const res = await api('/api/plugins/import', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({filename: f.name, content}),
      });
      if (res.ok) { closeModal(); openPlugins(); toast('Imported: ' + f.name); }
      else toast('Failed: ' + (res.error || 'unknown'));
    };
    reader.readAsText(f);
  };
  inp.click();
}
async function editPlugin(name) {
  const d = await api(`/api/plugins/source?name=${encodeURIComponent(name)}`);
  if (d.error) { toast('Failed to load source'); return; }
  closeModal();
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:720px">
    <h3>Edit plugin: ${esc(name)}</h3>
    <textarea id="plugin-editor" style="min-height:400px">${esc(d.source || '')}</textarea>
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="closeModal()">Cancel</button>
      <button class="btn-primary" onclick="savePlugin('${esc(name)}')">Save & Reload</button>
    </div></div>`;
  $('modals').appendChild(m);
}
async function savePlugin(name) {
  const content = $('plugin-editor').value;
  const res = await api('/api/plugins/edit', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name, content}),
  });
  if (res.ok) { closeModal(); openPlugins(); toast('Saved & reloaded'); }
  else toast('Failed: ' + (res.error || 'unknown'));
}
async function deletePlugin(name) {
  if (!confirm(`Delete plugin "${name}"?`)) return;
  const res = await api('/api/plugins/delete', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name}),
  });
  if (res.ok) { closeModal(); openPlugins(); toast('Deleted'); }
  else toast('Failed: ' + (res.error || 'unknown'));
}
async function reloadPlugins() {
  await api('/api/plugins/reload', {method: 'POST'});
  closeModal(); openPlugins();
}
async function addMCPServer() {
  const name = prompt('Server name:'); if (!name) return;
  const command = prompt('Command:'); if (!command) return;
  const argsStr = prompt('Args (space-separated, optional):', '');
  const args = argsStr ? argsStr.split(/\s+/) : [];
  await api('/api/mcp/add', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name, command, args})});
  closeModal(); openPlugins();
}
async function editMCPServer(name, command) {
  const cmd = prompt('Command:', command || ''); if (cmd === null) return;
  const argsStr = prompt('Args (space-separated, optional):', '');
  const args = argsStr ? argsStr.split(/\s+/) : [];
  await api('/api/mcp/update', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name, command: cmd, args})});
  closeModal(); openPlugins();
}
async function delMCPServer(name) {
  if (!confirm(`Delete MCP server "${name}"?`)) return;
  await api('/api/mcp/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name})});
  closeModal(); openPlugins();
}

// ── per-tool switches ───────────────────────────────────────────────────────
async function mcpTools(server) {
  const d = await api(`/api/mcp/tools?server=${encodeURIComponent(server)}`);
  const info = (d.servers || {})[server] || {tools: [], disabled: [], error: 'unknown server'};
  const off = new Set(info.disabled || []);
  let rows = '';
  if (info.error) {
    rows = `<p style="color:#f88;font-size:12px">Could not list tools: ${esc(info.error)}</p>`;
  } else if (!info.tools.length) {
    rows = `<p><em>This server advertises no tools.</em></p>`;
  } else {
    rows = '<div style="max-height:340px;overflow:auto;border:1px solid var(--border);border-radius:6px;padding:8px">';
    for (const t of info.tools) {
      const on = !off.has(t);
      rows += `<label style="display:flex;align-items:center;gap:8px;padding:3px 0;font-family:var(--mono);font-size:12px">
        <input type="checkbox" ${on ? 'checked' : ''} onchange="toggleMCPTool('${esc(server)}','${esc(t)}',!this.checked)">
        <span>${esc(t)}</span></label>`;
    }
    rows += '</div>';
  }
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:640px">
    <h3>Tools — ${esc(server)}</h3>
    <p style="font-size:12px">Untick a tool to stop sending it to the model on every request.
      ${info.tools.length} tool(s), ${off.size} switched off. Changes save immediately and survive a restart.</p>
    ${rows}
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="mcpToolsAllOn('${esc(server)}')">✓ All on</button>
      <button class="btn-secondary" onclick="closeModal();openPlugins()">Back</button>
    </div></div>`;
  closeModal(); $('modals').appendChild(m);
}
async function toggleMCPTool(server, tool, disabled) {
  const res = await api('/api/mcp/tool_toggle', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({server, tool, disabled})});
  if (!res.ok) { toast('Failed: ' + (res.error || res.msg || 'unknown')); return; }
  toast(`${tool} → ${disabled ? 'OFF (not sent to the model)' : 'ON'}`);
}
async function mcpToolsAllOn(server) {
  const res = await api('/api/mcp/tools_clear', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({server})});
  if (res.ok) { toast('All tools on'); mcpTools(server); }
  else { toast('Failed: ' + (res.error || 'unknown')); }
}

async function openLearnings() {
  const d = await api('/api/learnings');
  const items = d.learnings || [];
  let body = `<p>${items.length} learned approaches. ARIA uses these to speed up similar future tasks.</p>`;
  if (items.length) {
    body += '<table><thead><tr><th>Input</th><th>Tools</th><th>Used</th><th></th></tr></thead><tbody>';
    for (const it of items.slice(0, 30)) {
      const tools = (it.tools || []).map(t => t.name).slice(0, 5).join(', ');
      body += `<tr>
        <td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(it.input || '')}</td>
        <td><code style="font-size:10px">${esc(tools)}</code></td>
        <td>${it.use_count || 1}×</td>
        <td><button class="btn-danger btn-sm" onclick="deleteLearning('${esc(it.key || '')}')">🗑</button></td>
      </tr>`;
    }
    body += '</tbody></table>';
  }
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:720px">
    <h3>🧠 Learned Approaches</h3>${body}
    <div class="modal-buttons"><button class="btn-secondary" onclick="closeModal()">Close</button></div>
  </div>`;
  $('modals').appendChild(m);
}
async function deleteLearning(key) {
  if (!key) return;
  await api('/api/learnings/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({key})});
  closeModal(); openLearnings();
}

async function openSchedules() {
  const d = await api('/api/schedules');
  const rows = (d.schedules || []).map(s => `<tr>
    <td>${esc(s.run_at.replace('T', ' ').slice(0, 16))}</td>
    <td>${esc(s.agent)}</td>
    <td>${esc(s.repeat)}</td>
    <td>${esc(s.status)}</td>
    <td><button class="btn-danger btn-sm" onclick="delSchedule('${s.id}')">✕</button></td>
  </tr>`).join('');
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:640px">
    <h3>Scheduled Tasks</h3>
    <table><thead><tr><th>When</th><th>Agent</th><th>Repeat</th><th>Status</th><th></th></tr></thead>
    <tbody>${rows || '<tr><td colspan="5"><em>no schedules</em></td></tr>'}</tbody></table>
    <div class="modal-buttons">
      <button class="btn-primary" onclick="newSchedule()">+ New</button>
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div></div>`;
  $('modals').appendChild(m);
}
async function newSchedule() {
  const agent = prompt('Agent name:', 'macOS Auto-Pilot'); if (!agent) return;
  const input = prompt('Task input:'); if (!input) return;
  const when = prompt('When (YYYY-MM-DD HH:MM or "in 5m"):', 'in 5m'); if (!when) return;
  const repeat = prompt('Repeat: none / hourly / daily / weekly', 'none') || 'none';
  await api('/api/schedules/new', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({agent, input, run_at: when, repeat})});
  closeModal(); openSchedules();
}
async function delSchedule(id) {
  await api('/api/schedules/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id})});
  closeModal(); openSchedules();
}

async function openConnect(status) {
  const already = $('connect-modal');
  if (already) return;
  if (!status) { try { status = await api('/api/status'); } catch (e) { status = {}; } }
  const d = status || {};
  const acc = d.acc === 'granted';
  const macNote = `<div class="conn-status ${acc ? 'conn-ok' : 'conn-wait'}" id="conn-now">` +
    (acc ? `Ready — ARIA can drive this Mac (${esc(d.device || 'Mac')} · ${esc(d.platform || 'macOS')} ${esc(d.os || d.windows || '')})`
         : `Accessibility is not granted — input, window control and UI dump will refuse.`) +
    `</div>`;
  const html = `<div class="modal">
    <h3>macOS setup</h3>
    ${macNote}
    <h4 style="margin:12px 0 4px;font-size:13px">What ARIA uses</h4>
    <ol id="conn-steps">
      <li><b>Accessibility</b> — the AX tree behind <code>ui_dump</code>, <code>find_element</code> and <code>click_text</code> (System Settings → Privacy &amp; Security → Accessibility)</li>
      <li><b>Screen Recording</b> — required by <code>screencapture</code> for <code>screenshot</code> / <code>read_screen</code></li>
      <li><b>cliclick + System Events</b> — mouse and keyboard automation (<code>brew install cliclick</code>)</li>
      <li><b>Vision OCR</b> — <code>read_screen</code> reads text with Apple's Vision framework (pyobjc)</li>
      <li><b>zsh</b> — the <code>shell</code> tool runs <code>/bin/zsh -lc</code></li>
    </ol>
    <div class="conn-row">
      <button class="btn-primary" id="perm-btn" onclick="checkRoot()">Re-check</button>
    </div>
    <div class="conn-status" id="root-result"></div>
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div>
  </div>`;
  const wrap = document.createElement('div');
  wrap.className = 'modal-bg'; wrap.id = 'connect-modal';
  wrap.innerHTML = html;
  $('modals').appendChild(wrap);
}

function connSet(id, text, cls) {
  const el = $(id); if (!el) return;
  el.textContent = text; el.className = 'conn-status' + (cls ? ' ' + cls : '');
}
function connBusy(btn, on, label) {
  const b = $(btn); if (!b) return;
  b.disabled = on;
  if (on) { b.dataset.label = b.textContent; b.textContent = label || '…'; }
  else if (b.dataset.label) { b.textContent = b.dataset.label; }
}

async function checkRoot() {
  connBusy('perm-btn', true, 'Checking…');
  connSet('root-result', 'Checking the automation backend…', 'conn-wait');
  const r = await api('/api/root/check');
  connBusy('perm-btn', false);
  if (r.acc) {
    connSet('root-result', '✓ Ready — ARIA can drive this PC.', 'conn-ok');
    toast('Automation backend ready');
  } else {
    connSet('root-result', '✕ ' + (r.error || 'UI Automation unavailable'), 'conn-bad');
  }
  await refreshStatus();
}

function closeModal() { try { stStopPoll(); } catch (e) {} const m = $('modals'); if (m.lastChild) m.removeChild(m.lastChild); }

$('input').addEventListener('input', function() {
  this.style.height = 'auto';
  this.style.height = Math.min(this.scrollHeight, 180) + 'px';
});
$('input').addEventListener('keydown', function(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); }
});

// ===================== VOICE: speech-to-text & text-to-speech =====================
// STT uses the browser's native SpeechRecognition (highest accuracy, streaming,
// per-language). TTS uses speechSynthesis so it speaks with the device's own
// voice. Long replies are summarised *only* on this voice path.
let voiceSettings = {voice_enabled:true, stt_lang:'en-US', tts_lang:'en-US', tts_rate:1.0,
                     tts_pitch:1.0, tts_voice:'', auto_speak:true, summary_threshold:280};
let voiceMode = false;                 // speaker mode: speak every reply
let voiceLangs = [];                   // [{code,label}]
let recognition = null, listening = false, finalTranscript = '';
let voicesReady = false, allVoices = [];

const SR = window.SpeechRecognition || window.webkitSpeechRecognition || null;
const SS = window.speechSynthesis || null;

async function loadVoiceSettings() {
  try {
    const d = await api('/api/voice/languages');
    voiceLangs = d.languages || [];
    voiceSettings = Object.assign(voiceSettings, d.settings || {});
  } catch (e) {}
  if (SS) {
    allVoices = SS.getVoices();
    if (allVoices.length) voicesReady = true;
    SS.onvoiceschanged = () => { allVoices = SS.getVoices(); voicesReady = true; };
  }
  updateVoiceButtons();
}

function updateVoiceButtons() {
  const mic = $('mic-btn'), spk = $('speak-btn');
  if (!mic || !spk) return;
  mic.style.display = voiceSettings.voice_enabled ? '' : 'none';
  spk.style.display = voiceSettings.voice_enabled ? '' : 'none';
  mic.classList.toggle('voice-on', listening);
  mic.textContent = listening ? '⏹' : '🎤';
  mic.title = listening ? 'Stop listening' : 'Voice input (speech to text)';
  spk.classList.toggle('voice-on', voiceMode);
  spk.textContent = voiceMode ? '🔈' : '🔊';
  spk.title = voiceMode ? 'Voice mode ON — tap to stop speaking replies'
                        : 'Voice mode — speak replies';
}

function pickVoice() {
  if (!SS) return null;
  const want = (voiceSettings.tts_lang || 'en-US').toLowerCase();
  const vs = allVoices.length ? allVoices : SS.getVoices();
  if (voiceSettings.tts_voice) {
    const byName = vs.find(v => v.name === voiceSettings.tts_voice);
    if (byName) return byName;
  }
  const base = want.split('-')[0];
  // exact locale first, then language prefix, then any voice
  return vs.find(v => (v.lang || '').toLowerCase() === want)
      || vs.find(v => (v.lang || '').toLowerCase().replace('_','-').split('-')[0] === base)
      || vs.find(v => (v.lang || '').toLowerCase().startsWith(base))
      || vs[0] || null;
}

function speakText(text, isSummary) {
  if (!SS || !text) return;
  try { SS.cancel(); } catch (e) {}
  const utt = new SpeechSynthesisUtterance(text);
  utt.lang = voiceSettings.tts_lang || 'en-US';
  utt.rate = Math.max(0.5, Math.min(2, Number(voiceSettings.tts_rate) || 1));
  utt.pitch = Math.max(0, Math.min(2, Number(voiceSettings.tts_pitch) || 1));
  try { const v = pickVoice(); if (v) utt.voice = v; } catch (e) {}
  utt.onend = () => { updateVoiceButtons(); };
  SS.speak(utt);
  updateVoiceButtons();
}

// Speak a reply. If it's long, the server extracts a short summary (voice only).
async function speakReply(text) {
  if (!SS) { toast('Speech synthesis is not available in this browser'); return; }
  const t = (text || '').trim();
  if (!t) return;
  let toSay = t;
  try {
    const d = await api('/api/voice/summarize', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({text: t})});
    if (d && d.spoken) {
      toSay = d.spoken;
      if (d.summarized) toast('🔊 Speaking a summary (voice mode)');
    }
  } catch (e) {}
  speakText(toSay, false);
}

function toggleVoiceMode() {
  voiceMode = !voiceMode;
  if (!voiceMode && SS) { try { SS.cancel(); } catch (e) {} }
  updateVoiceButtons();
  toast(voiceMode ? '🔊 Voice mode ON — replies will be spoken' : '🔇 Voice mode OFF');
}

function toggleMic() {
  if (!SR) { toast('Speech recognition is not available in this browser'); return; }
  if (listening) { try { recognition.stop(); } catch (e) {} return; }
  try {
    recognition = new SR();
    recognition.lang = voiceSettings.stt_lang || 'en-US';
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    finalTranscript = '';
    const base = $('input').value;
    recognition.onstart = () => { listening = true; updateVoiceButtons();
      toast('🎤 Listening…'); };
    recognition.onresult = (ev) => {
      let interim = '';
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const r = ev.results[i];
        if (r.isFinal) finalTranscript += r[0].transcript;
        else interim += r[0].transcript;
      }
      $('input').value = (base ? base + ' ' : '') + (finalTranscript + interim).trim();
      $('input').dispatchEvent(new Event('input'));
    };
    recognition.onerror = (ev) => {
      listening = false; updateVoiceButtons();
      const m = { 'not-allowed':'Microphone permission denied', 'no-speech':'No speech detected',
                  'network':'Speech recognition needs a network connection',
                  'language-not-supported':'That language is not supported by this browser',
                  'service-not-allowed':'Speech service not allowed' }[ev.error] || ev.error;
      toast('🎤 ' + m);
    };
    recognition.onend = () => {
      listening = false; updateVoiceButtons();
      if (finalTranscript.trim()) {
        // auto-send what was dictated (unless the user is mid-editing)
        const v = $('input').value.trim();
        if (v) { toast('🎤 Heard: ' + v.slice(0, 60)); }
      }
    };
    recognition.start();
  } catch (e) { toast('🎤 ' + e.message); }
}

async function saveVoiceSettings(patch) {
  voiceSettings = Object.assign(voiceSettings, patch || {});
  updateVoiceButtons();
  try { await api('/api/voice/settings', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(patch || {})}); } catch (e) {}
}


// ══════════════════════════════════════════════════════════════════════════
// STRATEGY MODE + JOURNAL  — ported from AYT ATM 2.4
// A strategy is an ORDERED list of steps.  While one is ACTIVE every run is
// gated by it: the agent must complete the steps in order, with evidence, and
// cannot finish while any step is pending — no step can be skipped.
// ══════════════════════════════════════════════════════════════════════════
let stData = {strategies: [], active: '', editing: null, journal: [], run: null};
let jdKind = 'all';

function stBlank() {
  return {id: '', name: '', description: '',
          steps: [{text: '', done_when: '', enabled: true}]};
}
function stCopy(o) { return JSON.parse(JSON.stringify(o)); }

async function stFetch() {
  const d = await api('/api/strategies');
  stData.strategies = d.strategies || [];
  stData.active = d.active || '';
  stData.journal = d.journal || [];
  stData.run = d.run || null;
}

async function refreshStrategyBadge() {
  try {
    const d = await api('/api/strategies');
    const b = $('strat-badge'); if (!b) return;
    const act = (d.strategies || []).find(s => s.id === d.active);
    if (act) {
      const r = d.run;
      let extra = '';
      if (r && r.strategy_id === act.id && r.total) extra = ' · ' + r.done + '/' + r.total;
      b.textContent = '🎯 ' + act.name + extra;
      b.style.display = 'inline-block';
    } else { b.style.display = 'none'; }
  } catch (e) {}
}

async function openStrategy() {
  await stFetch();
  await deskFetch();
  let edit = null;
  if (stData.editing && stData.editing.id)
    edit = stData.strategies.find(s => s.id === stData.editing.id) || null;
  if (!edit && stData.strategies.length) edit = stData.strategies[0];
  stData.editing = edit ? stCopy(edit) : stBlank();
  if (!stData.editing.steps || !stData.editing.steps.length)
    stData.editing.steps = [{text: '', done_when: '', enabled: true}];
  document.querySelectorAll('[data-strategy-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-strategy-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:860px">
    <h3>🎯 Strategy Mode</h3>
    <p style="font-size:12px">Your ordered playbook. While a strategy is <b>active</b>, every run is gated
    by it: the agent must complete the steps <b>in order</b>, with evidence, and cannot finish while any
    step is pending — a step can never be skipped.</p>
    <div class="chips" style="margin-bottom:8px">
      <button class="chip" data-sttab="steps" onclick="stSwitch('steps')">📋 Steps</button>
      <button class="chip" data-sttab="risk" onclick="stSwitch('risk')">🛡 Risk</button>
      <button class="chip" data-sttab="target" onclick="stSwitch('target')">🎯 Target &amp; Run</button>
      <button class="chip" data-sttab="signals" onclick="stSwitch('signals')">📡 Signal terminal</button>
      <button class="chip" data-sttab="mt5" onclick="stSwitch('mt5')">🔌 MT5</button>
    </div>
    <div id="st-body"></div>
    <div class="modal-buttons"><button class="btn-secondary" onclick="closeModal()">Close</button></div>
  </div>`;
  $('modals').appendChild(m);
  stTab = 'steps';
  document.querySelectorAll('[data-sttab]').forEach(b => b.classList.toggle('active', b.getAttribute('data-sttab') === 'steps'));
  paintStrategy();
  stStartPoll();
}

function paintStrategy() {
  const box = $('st-body'); if (!box) return;
  if (stTab === 'risk') return paintRisk(box);
  if (stTab === 'target') return paintTarget(box);
  if (stTab === 'signals') return paintSignals(box);
  if (stTab === 'mt5') return paintMT5(box);
  const ed = stData.editing || stBlank();
  const opts = stData.strategies.map(s =>
    `<option value="${esc(s.id)}"${s.id === ed.id ? ' selected' : ''}>${esc(s.name)}${s.id === stData.active ? '  ✓ active' : ''}</option>`).join('');
  let h = `<label>Strategy</label>
    <select id="st-pick" onchange="stPick(this.value)">
      ${opts}
      <option value="__new__"${ed.id ? '' : ' selected'}>＋ New strategy…</option>
    </select>`;
  h += `<label>Name</label>
    <input type="text" id="st-name" value="${esc(ed.name || '')}" placeholder="e.g. Morning admin routine">
    <label>Description (optional)</label>
    <input type="text" id="st-desc" value="${esc(ed.description || '')}" placeholder="What this playbook is for">`;
  h += `<h4>Steps — the agent follows them in this order</h4>`;
  ed.steps.forEach((s, i) => {
    h += `<div class="step${s.enabled === false ? ' off' : ''}">
      <div class="num">${i + 1}</div>
      <div class="body">
        <input type="text" data-st="text" data-i="${i}" value="${esc(s.text || '')}" placeholder="Step ${i + 1} — what must be done">
        <input type="text" data-st="when" data-i="${i}" value="${esc(s.done_when || '')}" placeholder="Done when (optional) — the proof that this step is really finished">
        <div class="row2">
          <label class="check"><input type="checkbox" data-st="en" data-i="${i}"${s.enabled === false ? '' : ' checked'}> enabled</label>
          <button class="mini" onclick="stMove(${i}, -1)" title="Move up">↑ move up</button>
          <button class="mini" onclick="stMove(${i}, 1)" title="Move down">↓ move down</button>
          <button class="mini" onclick="stDelStep(${i})" title="Delete this step">✕ delete</button>
        </div>
      </div></div>`;
  });
  h += `<div style="display:flex;gap:6px;flex-wrap:wrap;margin:10px 0">
      <button class="btn-secondary btn-sm" onclick="stAddStep()">＋ Add step</button>
      <button class="btn-primary btn-sm" onclick="stSave()">💾 Save strategy</button>
    </div>`;
  h += `<h4>Run control</h4><div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">`;
  if (ed.id && ed.id === stData.active) {
    h += `<button class="btn-danger btn-sm" onclick="stDeactivate()">■ Deactivate</button>
          <span class="tiny" style="color:var(--success)">✓ ACTIVE — every run is gated by this strategy</span>`;
  } else if (ed.id) {
    h += `<button class="btn-primary btn-sm" onclick="stActivate()">▶ Activate this strategy</button>
          <span class="tiny">When active, every run must complete these steps in order</span>`;
  } else {
    h += `<span class="tiny">Save the strategy first, then activate it.</span>`;
  }
  h += `</div>`;
  if (ed.id)
    h += `<div style="margin-top:8px"><button class="btn-secondary btn-sm" onclick="stDelete()">🗑 Delete this strategy</button></div>`;
  if (stData.run && stData.run.total) {
    const r = stData.run;
    h += `<h4>Last run — ${esc(r.strategy_name || '')} (${r.done}/${r.total})</h4>`;
    r.steps.forEach(s => {
      const mk = s.status === 'done' ? '☑' : (s.status === 'failed' ? '✗' : '☐');
      h += `<div class="jrow"><span>${mk}</span><span>${s.id}. ${esc(s.text)}</span>
            <span class="tiny">${esc(s.evidence || s.reason || '')}</span></div>`;
    });
  }
  h += `<h4>Strategy journal</h4>`;
  if (!stData.journal.length) h += `<div class="tiny">Nothing journaled yet.</div>`;
  stData.journal.forEach(e => {
    h += `<div class="jrow"><span class="jt">${esc((e.time || '').slice(5, 16))}</span>
          <span class="je">${esc(e.event || '')}</span><span>${esc(e.line || '')}</span></div>`;
  });
  box.innerHTML = h;
}

function stSync() {
  const ed = stData.editing; if (!ed) return;
  const nm = $('st-name'); if (nm) ed.name = nm.value;
  const ds = $('st-desc'); if (ds) ed.description = ds.value;
  document.querySelectorAll('#st-body [data-st]').forEach(el => {
    const i = parseInt(el.dataset.i, 10);
    const st = ed.steps[i]; if (!st) return;
    if (el.dataset.st === 'text') st.text = el.value;
    else if (el.dataset.st === 'when') st.done_when = el.value;
    else if (el.dataset.st === 'en') st.enabled = el.checked;
  });
}
function stPick(id) {
  stSync();
  if (id === '__new__') stData.editing = stBlank();
  else {
    const s = stData.strategies.find(x => x.id === id);
    stData.editing = s ? stCopy(s) : stBlank();
  }
  if (!stData.editing.steps || !stData.editing.steps.length)
    stData.editing.steps = [{text: '', done_when: '', enabled: true}];
  paintStrategy();
}
function stAddStep() {
  stSync(); stData.editing.steps.push({text: '', done_when: '', enabled: true}); paintStrategy();
}
function stDelStep(i) {
  stSync(); stData.editing.steps.splice(i, 1);
  if (!stData.editing.steps.length) stData.editing.steps.push({text: '', done_when: '', enabled: true});
  paintStrategy();
}
function stMove(i, d) {
  stSync();
  const a = stData.editing.steps, j = i + d;
  if (j < 0 || j >= a.length) return;
  const t = a[i]; a[i] = a[j]; a[j] = t;
  paintStrategy();
}

async function stSave() {
  stSync();
  const d = await api('/api/strategies/save', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(stData.editing)});
  if (!d.ok) { toast('✕ ' + (d.error || 'could not save')); return; }
  await stFetch();
  stData.editing = stCopy(d.strategy);
  toast('💾 Saved — ' + d.strategy.steps.length + ' step(s)');
  paintStrategy(); refreshStrategyBadge();
}
async function stActivate() {
  stSync();
  const d = await api('/api/strategies/activate', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id: stData.editing.id || ''})});
  if (!d.ok) { toast('✕ ' + (d.error || 'could not activate')); return; }
  await stFetch(); paintStrategy(); refreshStrategyBadge();
  toast('🎯 Strategy ACTIVE — every run is now gated by it');
}
async function stDeactivate() {
  const d = await api('/api/strategies/activate', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: ''})});
  if (!d.ok) { toast('✕ ' + (d.error || 'could not deactivate')); return; }
  await stFetch(); paintStrategy(); refreshStrategyBadge();
  toast('Strategy Mode OFF — runs are not gated any more');
}
async function stDelete() {
  if (!stData.editing.id) return;
  if (!window.confirm('Delete this strategy and all of its steps?')) return;
  const d = await api('/api/strategies/delete', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: stData.editing.id})});
  if (!d.ok) { toast('✕ ' + (d.message || 'delete failed')); return; }
  stData.editing = null;
  await stFetch();
  stData.editing = stData.strategies.length ? stCopy(stData.strategies[0]) : stBlank();
  if (!stData.editing.steps || !stData.editing.steps.length)
    stData.editing.steps = [{text: '', done_when: '', enabled: true}];
  paintStrategy(); refreshStrategyBadge(); toast('🗑 Deleted');
}

// ── TRADING DESK — risk manager · profit target · signal terminal ──────────
// Ported from the AYT ATM 2.4 desk.  The risk rules are ENFORCED by the
// terminal (an order that breaks one is refused before it reaches MT5) and
// every trade the agent takes is posted to the signal terminal.
let stTab = 'steps';
let stDesk = {risk: {}, target: {}, loop: {}, signals: [], stats: {}, account: {}, mt5: {}};
let stTimer = null;

async function deskFetch() {
  const d = await api('/api/desk');
  if (d && !d.error) Object.assign(stDesk, d);
  const mt = await api('/api/mt5');
  if (mt && !mt.error) stDesk.mt5 = mt;
}

function stSwitch(tab) {
  stSync();
  stTab = tab;
  document.querySelectorAll('[data-sttab]').forEach(b => {
    b.classList.toggle('active', b.getAttribute('data-sttab') === tab);
  });
  paintStrategy();
  if (tab !== 'steps') deskLiveRefresh();
}

function stStartPoll() {
  stStopPoll();
  stTimer = setInterval(() => {
    if (!$('st-body')) { stStopPoll(); return; }
    if (stTab !== 'steps') deskLiveRefresh();
  }, 3000);
}
function stStopPoll() { if (stTimer) { clearInterval(stTimer); stTimer = null; } }

async function deskLiveRefresh() {
  const d = await api('/api/desk');
  if (d && !d.error) {
    stDesk.loop = d.loop || {}; stDesk.signals = d.signals || [];
    stDesk.stats = d.stats || {}; stDesk.account = d.account || {};
  }
  const live = $('dk-live'); if (live) live.innerHTML = dkLiveHTML();
  const sigs = $('dk-sigs'); if (sigs) sigs.innerHTML = dkSignalRows() + '';
  const mt = await api('/api/mt5');
  if (mt && !mt.error) { stDesk.mt5 = mt; const b = $('dk-mt5'); if (b) b.innerHTML = dkMt5HTML(); }
}

// ---- helpers ---------------------------------------------------------------
function dkNum(id) { const e = $(id); const v = e ? parseFloat(e.value) : NaN; return isNaN(v) ? 0 : v; }
function dkChk(id) { const e = $(id); return !!(e && e.checked); }
function dkCell(label, html, hint) {
  return `<div class="dk-cell"><label>${label}</label>${html}${hint ? `<span class="tiny">${hint}</span>` : ''}</div>`;
}
function dkIn(prefix, key, val, step, min) {
  return `<input type="number" id="${prefix}-${key}" step="${step || 'any'}"${min != null ? ` min="${min}"` : ''} value="${val == null ? '' : esc(val)}">`;
}

// ---- live status -----------------------------------------------------------
function dkAccLine() {
  const l = stDesk.loop || {}, acc = stDesk.account || {};
  const eq = (acc.ok && acc.equity != null) ? acc.equity : l.equity;
  if (eq == null) return 'account: not connected';
  return `equity ${Number(eq).toFixed(2)} ${acc.currency || l.currency || ''}` +
         (acc.positions != null ? ` · ${acc.positions} open trade(s)` : '');
}

function dkLiveHTML() {
  const l = stDesk.loop || {};
  const st = stDesk.stats || {};
  let h = `<div class="tiny" style="margin:6px 0">${esc(dkAccLine())}</div>`;
  if (l.running) {
    h += `<div class="dk-run">
      <div><b>▶ RUNNING</b> — run ${esc(l.run_id || '')} · strategy “${esc(l.strategy_name || '')}”</div>
      <div>target <b>${l.kind === 'amount' ? ('+' + l.value + ' ' + (l.currency || '')) : ('+' + l.value + '%')}</b>
        · progress <b>${l.profit_pct == null ? '—' : (l.profit_pct >= 0 ? '+' : '') + Number(l.profit_pct).toFixed(2) + '%'}</b>
        · trades ${l.trades || 0}${l.max_trades ? ' / ' + l.max_trades : ' (no cap)'}</div>
      <div class="tiny">${esc(l.phase || '')}${l.last_run_seconds ? ' · last run ' + l.last_run_seconds + 's' : ''}${l.iterations ? ' · round ' + l.iterations : ''}</div>
      ${l.last_error ? `<div class="tiny" style="color:var(--danger)">${esc(l.last_error)}</div>` : ''}
    </div>`;
  } else {
    const why = l.reason ? ` · last stop: ${esc(l.reason)}` : '';
    h += `<div class="tiny">■ desk idle${why}${l.run_id ? ' · last run ' + esc(l.run_id) + (l.profit_pct == null ? '' : ' · ' + Number(l.profit_pct).toFixed(2) + '%') : ''}</div>`;
  }
  h += `<div class="tiny" style="margin-top:4px">signals: ${st.trades_total || 0} trade(s)
        · today ${st.trades_today || 0} · last hour ${st.trades_hour || 0}
        · refused ${st.rejected || 0}</div>`;
  return h;
}

// ---- RISK panel ------------------------------------------------------------
function paintRisk(box) {
  const r = stDesk.risk || {};
  const entry = ['market', 'limit'].map(k => `<option value="${k}"${(r.entry_mode || 'market') === k ? ' selected' : ''}>${k}</option>`).join('');
  box.innerHTML = `
    <div class="tiny">These limits are enforced by the terminal: an order that breaks one is
    refused before it reaches MetaTrader. Changing them here changes what the agent may do.</div>
    <label class="check" style="margin:8px 0"><input type="checkbox" id="rk-enabled"${r.enabled ? ' checked' : ''}> enforce the risk rules on every trade</label>
    <div class="dk-grid">
      ${dkCell('Entry mode', `<select id="rk-entry_mode">${entry}</select>`, 'market = now · limit = offset away')}
      ${dkCell('Entry offset %', dkIn('rk', 'entry_offset_pct', r.entry_offset_pct, '0.01', 0), 'limit orders only')}
      ${dkCell('Stop loss %', dkIn('rk', 'sl_pct', r.sl_pct, '0.01', 0), '% of the entry price')}
      ${dkCell('Take profit %', dkIn('rk', 'tp_pct', r.tp_pct, '0.01', 0), '% of the entry price')}
      ${dkCell('Risk per trade %', dkIn('rk', 'risk_per_trade_pct', r.risk_per_trade_pct, '0.01', 0), '% of equity')}
      ${dkCell('Min R:R', dkIn('rk', 'min_rr', r.min_rr, '0.1', 0), 'reward : risk')}
      ${dkCell('Max open trades', dkIn('rk', 'max_open_trades', r.max_open_trades, '1', 1))}
      ${dkCell('Max trades / day', dkIn('rk', 'max_trades_per_day', r.max_trades_per_day, '1', 1))}
      ${dkCell('Max trades / hour', dkIn('rk', 'max_trades_per_hour', r.max_trades_per_hour, '1', 1))}
      ${dkCell('Cooldown (min)', dkIn('rk', 'cooldown_minutes', r.cooldown_minutes, '1', 0), 'after a trade')}
      ${dkCell('Daily loss stop %', dkIn('rk', 'max_daily_loss_pct', r.max_daily_loss_pct, '0.1', 0), '0 = off')}
      ${dkCell('Max drawdown %', dkIn('rk', 'max_drawdown_pct', r.max_drawdown_pct, '0.1', 0), 'from the equity peak')}
      ${dkCell('Max lot', dkIn('rk', 'max_lot', r.max_lot, '0.01', 0))}
    </div>
    <label class="check"><input type="checkbox" id="rk-require_sl"${r.require_sl ? ' checked' : ''}> a stop loss is required</label>
    <label class="check"><input type="checkbox" id="rk-require_tp"${r.require_tp ? ' checked' : ''}> a take profit is required</label>
    <div style="margin-top:10px"><button class="btn-primary btn-sm" onclick="dkSaveRisk()">💾 Save risk settings</button></div>`;
}

async function dkSaveRisk() {
  const payload = {
    enabled: dkChk('rk-enabled'), entry_mode: ($('rk-entry_mode') || {}).value || 'market',
    entry_offset_pct: dkNum('rk-entry_offset_pct'), sl_pct: dkNum('rk-sl_pct'),
    tp_pct: dkNum('rk-tp_pct'), risk_per_trade_pct: dkNum('rk-risk_per_trade_pct'),
    min_rr: dkNum('rk-min_rr'), max_open_trades: dkNum('rk-max_open_trades'),
    max_trades_per_day: dkNum('rk-max_trades_per_day'), max_trades_per_hour: dkNum('rk-max_trades_per_hour'),
    cooldown_minutes: dkNum('rk-cooldown_minutes'), max_daily_loss_pct: dkNum('rk-max_daily_loss_pct'),
    max_drawdown_pct: dkNum('rk-max_drawdown_pct'), max_lot: dkNum('rk-max_lot'),
    require_sl: dkChk('rk-require_sl'), require_tp: dkChk('rk-require_tp')
  };
  const d = await api('/api/desk/risk', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                          body: JSON.stringify(payload)});
  if (d && d.ok) { stDesk.risk = d.risk; toast('🛡 Risk settings saved'); paintStrategy(); }
  else toast('Could not save the risk settings');
}

// ---- PROFIT TARGET + RUN NOW / STOP ---------------------------------------
function paintTarget(box) {
  const t = stDesk.target || {};
  const kinds = [['percent', 'percent of equity'], ['amount', 'cash amount']]
    .map(p => `<option value="${p[0]}"${(t.kind || 'percent') === p[0] ? ' selected' : ''}>${p[1]}</option>`).join('');
  box.innerHTML = `
    <div class="tiny">The desk hands your ACTIVE strategy to the agent again and again until this
    target is reached — or until you press STOP. There is no cap unless you set one.</div>
    <label class="check" style="margin:8px 0"><input type="checkbox" id="tg-enabled"${t.enabled ? ' checked' : ''}> profit target on</label>
    <div class="dk-grid">
      ${dkCell('Target type', `<select id="tg-kind">${kinds}</select>`)}
      ${dkCell('Profit target', dkIn('tg', 'value', t.value, '0.01', 0), '% of the starting equity, or account currency')}
      ${dkCell('Max trades', dkIn('tg', 'max_trades', t.max_trades, '1', 0), '0 = no cap — runs until STOP')}
      ${dkCell('Max loss %', dkIn('tg', 'max_loss_pct', t.max_loss_pct, '0.1', 0), '0 = off')}
      ${dkCell('Poll (s)', dkIn('tg', 'poll_seconds', t.poll_seconds, '1', 1), 'while a trade is open')}
      ${dkCell('Pause between runs (s)', dkIn('tg', 'between_trades_seconds', t.between_trades_seconds, '1', 0))}
    </div>
    ${dkCell('Extra instruction for every run (optional)',
             `<input type="text" id="tg-message" value="${esc(t.message || '')}" placeholder="e.g. only trade the London session">`)}
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin:10px 0">
      <button class="btn-primary btn-sm" onclick="dkSaveTarget()">💾 Save target</button>
      <button class="btn-primary" onclick="dkRunNow()">▶ RUN NOW</button>
      <button class="btn-danger" onclick="dkStop()">■ STOP</button>
    </div>
    <div id="dk-live"></div>`;
  const live = $('dk-live'); if (live) live.innerHTML = dkLiveHTML();
}

async function dkSaveTarget() {
  const payload = {
    enabled: dkChk('tg-enabled'), kind: ($('tg-kind') || {}).value || 'percent',
    value: dkNum('tg-value'), max_trades: dkNum('tg-max_trades'),
    max_loss_pct: dkNum('tg-max_loss_pct'), poll_seconds: dkNum('tg-poll_seconds'),
    between_trades_seconds: dkNum('tg-between_trades_seconds'),
    message: ($('tg-message') || {}).value || ''
  };
  const d = await api('/api/desk/target', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                            body: JSON.stringify(payload)});
  if (d && d.ok) { stDesk.target = d.target; toast('🎯 Profit target saved'); paintStrategy(); }
  else toast('Could not save the target');
}

async function dkRunNow() {
  toast('▶ starting the desk run…');
  const d = await api('/api/desk/run', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                         body: JSON.stringify({})});
  if (d && d.ok) { stDesk.loop = d.loop || {}; toast('▶ ' + (d.message || 'RUN NOW')); }
  else toast('⚠ ' + ((d && (d.error || d.message)) || 'could not start'));
  paintStrategy();
}

async function dkStop() {
  const d = await api('/api/desk/stop', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                          body: JSON.stringify({})});
  if (d && d.ok) { stDesk.loop = d.loop || {}; toast('■ Desk stopped'); }
  paintStrategy();
}

// ---- SIGNAL TERMINAL -------------------------------------------------------
function dkSignalLine(s) {
  const k = s.kind || '', sym = s.symbol || '', side = s.side || '', v = s.volume;
  const ok = (s.status || '') === 'posted';
  const ic = ok ? '🟢' : '🔴';
  if (k === 'market' || k === 'pending') {
    const b = [`${ic} ${side} ${sym}`.trim()];
    if (v) b.push(v + ' lot');
    if (s.price) b.push('@' + s.price);
    if (s.sl) b.push('SL ' + s.sl);
    if (s.tp) b.push('TP ' + s.tp);
    if (s.rr) b.push('R:R ' + s.rr);
    if (s.ticket) b.push('#' + s.ticket);
    if (!ok && s.message) b.push('— ' + String(s.message).slice(0, 140));
    return b.join('  ');
  }
  const lab = {modify: '🛠 modify', close: '⛔ close', cancel: '🚫 cancel'}[k] || k;
  const b = [lab];
  if (s.ticket) b.push('#' + s.ticket);
  if (s.sl) b.push('SL ' + s.sl);
  if (s.tp) b.push('TP ' + s.tp);
  if (!ok && s.message) b.push('— ' + String(s.message).slice(0, 140));
  return b.join('  ');
}

function dkSignalRows() {
  const rows = stDesk.signals || [];
  if (!rows.length) return '<div class="tiny">No signals yet — every trade the agent takes is posted here.</div>';
  return rows.map(s => `<div class="jrow"><span class="jt">${esc((s.time || '').slice(5, 19))}</span>
      <span class="je">${esc(s.kind || '')}</span>
      <span style="${s.status === 'posted' ? '' : 'color:var(--danger)'}">${esc(dkSignalLine(s))}</span></div>`).join('');
}

function paintSignals(box) {
  const st = stDesk.stats || {};
  box.innerHTML = `
    <div class="tiny">Every trade the agent takes is posted here the moment MetaTrader answers —
    entry, lots, SL, TP, R:R and the ticket number. Refused orders show in red with the reason.</div>
    <div class="tiny" style="margin:6px 0">${esc(dkAccLine())} · trades ${st.trades_total || 0} · today ${st.trades_today || 0}
      · last hour ${st.trades_hour || 0} · refused ${st.rejected || 0}</div>
    <div id="dk-live">${dkLiveHTML()}</div>
    <h4>Signal terminal</h4>
    <div id="dk-sigs">${dkSignalRows()}</div>
    <div style="margin-top:8px"><button class="btn-secondary btn-sm" onclick="dkClearSignals()">🗑 Clear the terminal</button></div>`;
}

async function dkClearSignals() {
  if (!window.confirm('Clear the signal terminal? The trades stay on your account.')) return;
  await api('/api/desk/signals/clear', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                         body: JSON.stringify({})});
  deskLiveRefresh(); toast('Signal terminal cleared');
}

// ---- MT5 connection panel ---------------------------------------------------
function dkMt5HTML() {
  const m = stDesk.mt5 || {};
  const colour = m.connected ? 'var(--success)' : (m.state === 'no_terminal' ? 'var(--danger)' : 'var(--warning)');
  let h = `<div class="tiny" style="color:${colour}"><b>${esc(m.state || 'unknown')}</b>${m.detail ? ' — ' + esc(m.detail) : ''}</div>`;
  if (m.hint) h += `<div class="tiny">${esc(m.hint)}</div>`;
  if (m.account && m.account.equity != null)
    h += `<div class="tiny">equity ${Number(m.account.equity).toFixed(2)} ${esc(m.account.currency || '')} · balance ${Number(m.account.balance || 0).toFixed(2)}</div>`;
  if (m.terminal) h += `<div class="tiny">terminal: ${esc(m.terminal)}</div>`;
  h += `<div class="tiny">MCP server: ${m.installed ? '✅ installed' : '❌ not installed'} ·
        ${m.registered ? '✅ registered' : '❌ not registered'} ·
        ${m.connected ? '✅ connected' : '❌ not connected'} · package ${esc(m.package || '')}</div>`;
  return h;
}

function paintMT5(box) {
  const m = stDesk.mt5 || {};
  box.innerHTML = `
    <div class="tiny">ARIA installs the MetaTrader 5 MCP server itself, finds MetaTrader 5 for macOS
    (<code>/Applications/MetaTrader 5.app</code>, its Wine bottle and the <code>terminal64.exe</code>
    inside it — given to the server as <code>C:\…</code>) and connects automatically on start-up,
    pre-warming the connection so an order is never delayed.</div>
    <div id="dk-mt5">${dkMt5HTML()}</div>
    <div class="dk-grid">
      ${dkCell('MT5 login', `<input type="text" id="mt-login" value="${esc(m.login || '')}" placeholder="e.g. 5856944">`)}
      ${dkCell('MT5 password', `<input type="password" id="mt-password" value="" placeholder="${m.has_password ? '•••••• (saved)' : 'account password'}">`)}
      ${dkCell('MT5 server', `<input type="text" id="mt-server" value="${esc(m.server || '')}" placeholder="e.g. Deriv-Demo">`)}
      ${dkCell('Terminal path (optional)', `<input type="text" id="mt-path" value="${esc(m.configured_path || '')}" placeholder="auto-detected">`)}
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
      <button class="btn-primary btn-sm" onclick="dkSaveMt5()">💾 Save MT5 account</button>
      <button class="btn-primary btn-sm" onclick="dkConnectMt5()">🔍 Detect &amp; Connect MT5</button>
    </div>`;
}

async function dkSaveMt5() {
  const payload = {login: ($('mt-login') || {}).value || '', server: ($('mt-server') || {}).value || '',
                    terminal_path: ($('mt-path') || {}).value || ''};
  const pw = ($('mt-password') || {}).value || '';
  if (pw) payload.password = pw;
  const d = await api('/api/mt5/save', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                         body: JSON.stringify(payload)});
  if (d && d.ok) { toast('💾 MT5 account saved'); deskLiveRefresh(); }
  else toast('Could not save');
}

async function dkConnectMt5() {
  toast('🔍 detecting MetaTrader 5…');
  await api('/api/mt5/connect', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({})});
  setTimeout(deskLiveRefresh, 1500);
  setTimeout(deskLiveRefresh, 5000);
}

// ── Journal ────────────────────────────────────────────────────────────────
async function openJournal(kind) {
  if (kind) jdKind = kind;
  const q = '/api/journal?limit=200' + (jdKind === 'all' ? '' : '&kind=' + encodeURIComponent(jdKind));
  const d = await api(q);
  const entries = d.entries || [];
  const chips = [['all', 'All'], ['runs', 'Runs'], ['steps', 'Steps'],
                 ['notes', 'Notes'], ['strategy', 'Strategy']]
    .map(p => `<button class="chip${jdKind === p[0] ? ' active' : ''}" onclick="openJournal('${p[0]}')">${p[1]}</button>`).join('');
  let rows = entries.map(e => `<div class="jrow">
      <span class="jt">${esc((e.time || '').slice(5, 16))}</span>
      <span class="je">${esc(e.event || '')}</span>
      <span>${esc(e.line || '')}</span></div>`).join('');
  if (!rows) rows = '<div class="tiny">Nothing journaled yet.</div>';
  document.querySelectorAll('[data-journal-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-journal-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:800px">
    <h3>📓 Journal</h3>
    <p style="font-size:12px">Every strategy step, run outcome and note — recorded automatically.
    The agent can add notes too (journal_note).</p>
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px">${chips}</div>
    <div style="display:flex;gap:6px;margin-bottom:12px">
      <input type="text" id="jd-note" placeholder="Write a note into the journal…" style="flex:1;margin-bottom:0">
      <button class="btn-primary btn-sm" onclick="jdAdd()">＋ Add note</button>
    </div>
    <div id="jd-list">${rows}</div>
    <div class="modal-buttons">
      <button class="btn-secondary btn-sm" onclick="jdClear()">🗑 Clear journal</button>
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div></div>`;
  $('modals').appendChild(m);
}
async function jdAdd() {
  const el = $('jd-note');
  const text = ((el && el.value) || '').trim();
  if (!text) { toast('Type a note first'); return; }
  const d = await api('/api/journal/add', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text})});
  if (!d.ok) { toast('✕ ' + (d.error || 'could not add the note')); return; }
  await openJournal();
  toast('📓 Note added');
}
async function jdClear() {
  if (!window.confirm('Clear the whole journal? This cannot be undone.')) return;
  await api('/api/journal/clear', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: '{}'});
  await openJournal();
  toast('Journal cleared');
}

async function init() {
  await refreshStatus(); await refreshAgents();
  await refreshSessions(); await loadMessages();
  await loadVoiceSettings();
  try {
    const sd = await api('/api/settings');
    applyStrictBadge((sd.settings || {}).super_strict);
  } catch (e) {}
  await refreshTokens();
  await refreshStrategyBadge();
  if (typeof mermaid !== 'undefined') { try { mermaid.initialize({startOnLoad: false}); } catch(e){} }
  poll();
  setInterval(refreshStatus, 5000);
  setInterval(refreshSessions, 15000);
  setInterval(refreshTokens, 5000);
}
init();
</script>
</body>
</html>'''


def _desk_runner(agent_mgr, agent_name, message, timeout=900.0):
    """Send one desk run to the agent and BLOCK until that run finishes.

    ``AgentManager.run_agent`` is asynchronous; the desk loop needs to know when
    the turn is over before it can look at the account again, so we wait on the
    callback it fires at the end of the run.
    """
    done = threading.Event(); box = {}
    def cb(out):
        box["out"] = out; done.set()
    try:
        agent_mgr.run_agent(agent_name, message, cb, long_term=False)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    finished = done.wait(timeout)
    if not finished:
        try: agent_mgr.cancel_current()
        except Exception: pass
    return bool(box.get("out")), str(box.get("out", ""))


class WebServer:
    def __init__(self, device, agent, bus, confirm, schedules, plugins,
                 learnings, attachments, mcp, port=DEFAULT_PORT):
        self.device = device; self.agent = agent; self.bus = bus
        self.confirm = confirm; self.schedules = schedules; self.plugins = plugins
        self.learnings = learnings; self.attachments = attachments; self.mcp = mcp
        self.port = port

    def make_handler(self):
        srv = self
        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def _json(self, data, code=200):
                b = json.dumps(data, default=str).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(b)
            def _body(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                if not n: return {}
                try: return json.loads(self.rfile.read(n).decode("utf-8"))
                except Exception: return {}
            def do_GET(self):
                p = urlparse(self.path); path = p.path; qs = parse_qs(p.query)
                if path in ("/", "/index.html"):
                    b = WEB_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(b)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers(); self.wfile.write(b); return
                if path == "/api/poll":
                    since = int(qs.get("since", ["0"])[0])
                    timeout = int(qs.get("timeout", ["25"])[0])
                    events, nid = srv.bus.poll(since, timeout)
                    self._json({"events": events, "next_id": nid}); return
                if path == "/api/status":
                    d = srv.device
                    d.refresh_mode()
                    self._json({
                        "mode": d.mode,
                        "device": d.info.get("model", ""),
                        "windows": d.info.get("os", ""),
                        "os": d.info.get("os", ""),
                        "macos": d.info.get("macos", ""),
                        "serial": d.serial,
                        "platform": "macOS",
                        "arch": d.info.get("arch", ""),
                        "memory_gb": d.info.get("memory_gb", ""),
                        "acc": d.info.get("acc", ""),
                        "cli": d.info.get("cli", {}),
                        "adb_state": ("Accessibility: " +
                                      ("ready" if d.info.get("acc") == "granted"
                                       else "not granted")),
                    }); return
                if path == "/api/root/check":
                    # macOS has no root/su — this route reports whether the
                    # automation backend (Accessibility + System Events) is available.
                    d = srv.device
                    acc = d.info.get("acc") == "granted"
                    self._json({"root": acc, "acc": acc,
                                "error": "" if acc else
                                "Accessibility (System Settings → Privacy & Security → "
                                "Accessibility) is not granted to this app."})
                    return
                if path == "/api/pair":
                    # Android-only wireless ADB pairing — not available on macOS.
                    self._json({"ok": False,
                                "error": "Wireless ADB pairing is Android-only; "
                                         "the macOS app runs natively, no pairing needed."},
                               400)
                    return
                if path == "/api/connect":
                    self._json({"ok": False,
                                "error": "Wireless ADB connect is Android-only."},
                               400)
                    return
                if path == "/api/sessions":
                    out = []
                    for s in srv.agent.sessions.list_all():
                        out.append({"id": s.id, "title": s.title,
                                    "current": s.id == srv.agent.sessions.current_id,
                                    "count": len(s.messages)})
                    self._json({"sessions": out}); return
                if path == "/api/session/messages":
                    ses = srv.agent.sessions.current()
                    self._json({"messages": ses.messages if ses else [],
                                "last_run_incomplete": ses.last_run_incomplete if ses else False}); return
                if path == "/api/agents":
                    out = [{"name": n, "description": srv.agent.agents.get(n, {}).get("description", "")}
                           for n in srv.agent.get_agent_names()]
                    self._json({"agents": out}); return
                if path.startswith("/api/voice/"):
                    r = _voice.handle_route(path, {}, srv.agent, "GET")
                    if r is not None: self._json(r); return
                    self._json({"error": "unknown voice route"}, 404); return
                if path == "/api/settings":
                    s = dict(srv.agent.settings)
                    keys = dict(s.get("keys") or {})
                    s["keys"] = {p: ("•" * 10 if keys.get(p) else "") for p in PROVIDERS}
                    s["reasoning_tool_mode"] = s.get("reasoning_tool_mode", "omit")
                    s["provider_overrides"] = s.get("provider_overrides") or {}
                    s["custom_providers"] = s.get("custom_providers") or {}
                    providers_info = {k: {"label": v.get("label", k),
                                           "default_model": v.get("default_model", ""),
                                           "models": v.get("models", []),
                                           "base_url": v.get("base_url", ""),
                                           "adapter": v.get("adapter", "openai"),
                                           "key_url": v.get("key_url", "")}
                                       for k, v in PROVIDERS.items()}
                    eff_provider = srv.agent.get_default_provider()
                    eff_model = srv.agent.get_default_model(eff_provider)
                    self._json({"settings": s, "providers": providers_info,
                                "effective_provider": eff_provider,
                                "effective_model": eff_model}); return
                if path == "/api/plugins":
                    self._json({"plugins": sorted(srv.plugins.by_name),
                                "dir": PLUGINS_DIR, "errors": srv.plugins.errors,
                                "files": srv.plugins.list_files()}); return
                if path == "/api/plugins/readme":
                    self._json({"text": PLUGIN_README}); return
                if path == "/api/plugins/source":
                    name = qs.get("name", [""])[0]
                    src = srv.plugins.get_plugin_source(name)
                    if src is None: self._json({"error": "not found"}, 404); return
                    self._json({"source": src}); return
                if path == "/api/mcp":
                    self._json({"servers": srv.mcp.list(),
                                "disabled_tools": getattr(srv.mcp, "disabled", {}) or {}}); return
                if path == "/api/providers":            # reasoning_tool_guard
                    self._json({"providers": PROVIDERS,
                                "presets": sorted(_PROVIDER_PRESETS),
                                "overrides": srv.agent.settings.get("provider_overrides") or {},
                                "custom": srv.agent.settings.get("custom_providers") or {},
                                "reasoning_tool_mode": srv.agent.settings.get("reasoning_tool_mode", "omit"),
                                "reasoning_tool_modes": list(_REASONING_TOOL_MODES)}); return
                if path == "/api/mcp/tools":
                    want = qs.get("server", [""])[0]
                    out = {}
                    for _srv in srv.mcp.list():
                        nm = _srv.get("name", "")
                        if want and nm != want: continue
                        ent = {"enabled": bool(_srv.get("enabled", True)),
                               "disabled": srv.mcp.disabled_for(nm),
                               "tools": [], "error": None}
                        try:
                            # warm server -> instant; cold one (MT5 spawn ~10s) -> be patient
                            _to = 8 if srv.mcp.is_warm(nm) else 60
                            ent["tools"] = [str(t.get("name")) for t in
                                            srv.mcp._tools_for(_srv, timeout=_to)
                                            if t.get("name")]
                        except Exception as e:
                            ent["error"] = f"{type(e).__name__}: {e}"[:200]
                        out[nm] = ent
                    self._json({"servers": out}); return
                if path == "/api/schedules":
                    self._json({"schedules": srv.schedules.all()}); return
                if path == "/api/tokens":
                    self._json(srv.agent.tokens.snapshot()); return
                if path == "/api/learnings":
                    items = []
                    for k, v in srv.learnings.learnings.items():
                        e = dict(v); e["key"] = k; items.append(e)
                    items.sort(key=lambda x: x.get("ts", ""), reverse=True)
                    self._json({"learnings": items}); return
                # ── Strategy Mode + Journal (AYT 2.4 port) ─────────────────
                if path == "/api/strategies":
                    self._json(strategy.status_dict()); return
                if path == "/api/journal":
                    try:
                        lim = int(qs.get("limit", ["200"])[0] or 200)
                    except Exception:
                        lim = 200
                    kind = qs.get("kind", [""])[0]
                    ent = strategy.read_journal(lim, kind)
                    self._json({"entries": ent, "count": len(ent),
                                "kind": kind or "all"}); return
                # ── Trading desk: signals · risk · profit target (AYT 2.4) ──
                if path == "/api/desk":
                    self._json(desk.status_dict(srv.mcp)); return
                if path == "/api/mt5":
                    self._json(mt5auto.status_dict()); return
                self.send_response(404); self.end_headers()
            def do_POST(self):
                path = urlparse(self.path).path; data = self._body()
                if path == "/api/run":
                    agent = data.get("agent", "macOS Auto-Pilot")
                    inp = data.get("input", "")
                    lt = bool(data.get("long_term", False))
                    srv.agent.run_agent(agent, inp, lambda out: None, long_term=lt)
                    self._json({"ok": True}); return
                if path == "/api/cancel":
                    srv.agent.cancel_current(); self._json({"ok": True}); return
                if path == "/api/continue":
                    agent = srv.agent._last_agent_name or "macOS Auto-Pilot"
                    srv.agent.run_agent(agent,
                        "Continue from where you left off. Finish the task you were working on.",
                        lambda out: None)
                    self._json({"ok": True}); return
                if path == "/api/confirm":
                    ok = srv.confirm.answer(data.get("req_id", ""), data.get("value"))
                    self._json({"ok": ok}); return
                if path == "/api/upload":
                    try:
                        name = data.get("name", "file"); mime = data.get("type", "")
                        b64 = data.get("data", ""); raw = base64.b64decode(b64)
                        meta = srv.attachments.add(name, mime, raw)
                        self._json({"id": meta["id"], "name": meta["name"],
                                    "size": meta["size"], "mime": meta["mime"]}); return
                    except Exception as e: self._json({"error": str(e)}, 400); return
                if path == "/api/session/attach":
                    ses = srv.agent.sessions.current()
                    if ses and data.get("id"):
                        if data["id"] not in ses.attachments:
                            ses.attachments.append(data["id"])
                            if len(ses.attachments) > 30: ses.attachments = ses.attachments[-30:]
                            srv.agent.sessions.save()
                    self._json({"ok": True}); return
                if path == "/api/sessions/new":
                    s = srv.agent.sessions.create(title=data.get("title", ""))
                    self._json({"id": s.id}); return
                if path == "/api/sessions/switch":
                    self._json({"ok": srv.agent.sessions.switch(data.get("id", ""))}); return
                if path == "/api/sessions/rename":
                    self._json({"ok": srv.agent.sessions.rename(data.get("id", ""), data.get("title", ""))}); return
                if path == "/api/sessions/delete":
                    self._json({"ok": srv.agent.sessions.delete(data.get("id", ""))}); return
                # ── Strategy Mode + Journal (AYT 2.4 port) ─────────────────
                if path == "/api/strategies/save":
                    ok, res = strategy.save_strategy(data)
                    self._json({"ok": True, "strategy": res} if ok
                               else {"ok": False, "error": res}); return
                if path == "/api/strategies/delete":
                    ok, msg = strategy.delete_strategy(data.get("id", ""))
                    self._json({"ok": ok, "message": msg}); return
                if path == "/api/strategies/activate":
                    ok, res = strategy.set_active(data.get("id", ""))
                    self._json(({"ok": True, "strategy": res} if ok
                                else {"ok": False, "error": res})); return
                if path == "/api/journal/add":
                    text = " ".join(str(data.get("text") or "").split())
                    if not text:
                        self._json({"ok": False, "error": "text is required"}, 400); return
                    e = strategy.journal("note", text=text[:600], source="user")
                    self._json({"ok": bool(e)}); return
                if path == "/api/journal/clear":
                    self._json({"ok": True, "removed": strategy.clear_journal()}); return
                # ── Trading desk: signals · risk · profit target (AYT 2.4) ──
                if path == "/api/desk/risk":
                    self._json({"ok": True, "risk": desk.save_risk(data)}); return
                if path == "/api/desk/target":
                    self._json({"ok": True, "target": desk.save_target(data)}); return
                if path == "/api/desk/run":
                    # never let the first order pay the MCP cold start
                    try:
                        if not srv.mcp.is_warm("metatrader"):
                            threading.Thread(target=srv.mcp.ensure_warm,
                                             kwargs={"name": "metatrader"},
                                             daemon=True, name="mt5-warm").start()
                    except Exception:
                        pass
                    agent_name = data.get("agent") or srv.agent._last_agent_name \
                        or "macOS Auto-Pilot"
                    ok, msg = desk.start(
                        runner=lambda m, t: _desk_runner(srv.agent, agent_name, m, t),
                        snapshot_fn=lambda: desk.snapshot(srv.mcp),
                        agent_name=agent_name,
                        extra_message=str(data.get("message") or ""))
                    self._json({"ok": ok, "message": msg,
                                "loop": desk.loop_status()}); return
                if path == "/api/desk/stop":
                    desk.stop("stopped by user")
                    try: srv.agent.cancel_current()
                    except Exception: pass
                    self._json({"ok": True, "loop": desk.loop_status()}); return
                if path == "/api/desk/signals/clear":
                    self._json({"ok": True, "removed": desk.clear_signals()}); return
                if path == "/api/mt5/save":
                    cfg = mt5auto.save_config(data)
                    self._json({"ok": True, "config": {
                        "login": cfg.get("login", ""), "server": cfg.get("server", ""),
                        "has_password": bool(cfg.get("password")),
                        "terminal_path": cfg.get("terminal_path", "")}}); return
                if path == "/api/mt5/connect":
                    threading.Thread(target=mt5auto.auto_setup,
                                     args=(srv.mcp,),
                                     kwargs={"force": bool(data.get("force", False))},
                                     daemon=True).start()
                    self._json({"ok": True, "started": True,
                                "status": mt5auto.status_dict()}); return
                if path.startswith("/api/voice/"):
                    r = _voice.handle_route(path, data, srv.agent, "POST")
                    if r is not None: self._json(r); return
                    self._json({"error": "unknown voice route"}, 404); return
                if path == "/api/settings":
                    s = srv.agent.settings
                    for k in ("auto_confirm", "dry_run", "supervisor",
                              "brain_improvements", "adaptive_thinking",
                              "super_strict", "plan_mode", "token_meter"):
                        if k in data: s[k] = bool(data[k])
                    if "thinking_effort" in data: s["thinking_effort"] = data["thinking_effort"]
                    # reasoning_tool_guard: what to do with reasoning_effort when tools are attached
                    if "reasoning_tool_mode" in data:
                        _rtm = str(data["reasoning_tool_mode"] or "omit").lower()
                        if _rtm not in ("omit", "none", "keep", "responses"):
                            _rtm = "omit"
                        s["reasoning_tool_mode"] = _rtm
                    # reasoning_tool_guard: manual endpoint config for every provider
                    if "provider_overrides" in data and isinstance(data["provider_overrides"], dict):
                        ov = dict(s.get("provider_overrides") or {})
                        for p, fields in data["provider_overrides"].items():
                            if p not in PROVIDERS and p not in _PROVIDER_PRESETS:
                                continue
                            if not isinstance(fields, dict):
                                continue
                            if fields.get("_clear"):
                                ov.pop(p, None); continue
                            cur = dict(ov.get(p) or {})
                            for f in PROVIDER_OVERRIDE_FIELDS:
                                if f not in fields: continue
                                v = fields[f]
                                if f == "adapter" and v not in ("openai", "anthropic", "gemini"):
                                    continue
                                if f in ("models", "vision_models") and isinstance(v, str):
                                    v = [x.strip() for x in v.split(",") if x.strip()]
                                if isinstance(v, str): v = v.strip()
                                if v in ("", None, []):
                                    cur.pop(f, None)
                                else:
                                    cur[f] = v
                            if cur: ov[p] = cur
                            else: ov.pop(p, None)
                        s["provider_overrides"] = ov
                    if "custom_providers" in data and isinstance(data["custom_providers"], dict):
                        cp = dict(s.get("custom_providers") or {})
                        for p, fields in data["custom_providers"].items():
                            p = str(p or "").strip()
                            if not p or p in _PROVIDER_PRESETS or not isinstance(fields, dict):
                                continue
                            if fields.get("_delete"):
                                cp.pop(p, None); continue
                            ent = dict(cp.get(p) or {})
                            for f in ("label", "base_url", "default_model", "key_env", "key_url"):
                                if f in fields: ent[f] = str(fields[f] or "").strip()
                            if "adapter" in fields:
                                ent["adapter"] = fields["adapter"] if fields["adapter"] in ("openai", "anthropic", "gemini") else "openai"
                            for f in ("models", "vision_models"):
                                if f in fields:
                                    v = fields[f]
                                    if isinstance(v, str): v = [x.strip() for x in v.split(",") if x.strip()]
                                    ent[f] = v or []
                            if (ent.get("base_url") or "").strip():
                                cp[p] = ent
                        s["custom_providers"] = cp
                    if "max_subagents" in data:
                        try: s["max_subagents"] = max(1, min(20, int(data["max_subagents"])))
                        except Exception: pass
                    if "max_rounds" in data:
                        try: s["max_rounds"] = max(1, min(200, int(data["max_rounds"])))
                        except Exception: pass
                    if "long_term_max_rounds" in data:
                        try: s["long_term_max_rounds"] = max(1, min(500, int(data["long_term_max_rounds"])))
                        except Exception: pass
                    if "default_provider" in data:
                        p = str(data["default_provider"] or "").strip()
                        if p in PROVIDERS:
                            s["default_provider"] = p
                    if "default_model" in data:
                        s["default_model"] = str(data["default_model"] or "").strip()
                    if "keys" in data and isinstance(data["keys"], dict):
                        cur = dict(s.get("keys") or {})
                        for p, v in data["keys"].items():
                            if v and not v.startswith("•"): cur[p] = v
                        s["keys"] = cur
                    # reasoning_tool_guard: user-settable tool budget
                    if "max_tools" in data:
                        try:
                            mt = int(data["max_tools"])
                            if mt > 0: s["max_tools"] = mt
                            else: s.pop("max_tools", None)
                        except Exception: pass
                    if "voice" in data and isinstance(data["voice"], dict):
                        cur = dict(s.get("voice") or {})
                        cur.update(data["voice"])
                        s["voice"] = _voice.coerce_settings(cur)
                    s["voice"] = _voice.coerce_settings(s.get("voice", {}))
                    srv.agent.save_settings()
                    srv.agent.apply_defaults_to_agents()
                    srv.confirm.auto_yes = bool(s.get("auto_confirm", False))
                    self._json({"ok": True}); return
                if path == "/api/plugins/reload":
                    srv.plugins.load_all()
                    self._json({"plugins": sorted(srv.plugins.by_name)}); return
                if path == "/api/plugins/import":
                    ok, msg = srv.plugins.import_from_content(
                        data.get("filename", "plugin.py"), data.get("content", ""))
                    self._json({"ok": ok, "msg": msg,
                                "plugins": sorted(srv.plugins.by_name)}); return
                if path == "/api/plugins/edit":
                    name = data.get("name", "")
                    src = srv.plugins.get_plugin_source(name)
                    if src is None: self._json({"ok": False, "error": "plugin not found"}, 404); return
                    path_ = srv.plugins.files.get(name)
                    ok, msg = srv.plugins.import_from_content(
                        os.path.basename(path_), data.get("content", ""))
                    self._json({"ok": ok, "msg": msg}); return
                if path == "/api/plugins/delete":
                    ok, msg = srv.plugins.delete_plugin(data.get("name", ""))
                    self._json({"ok": ok, "msg": msg}); return
                if path == "/api/mcp/add":
                    srv.mcp.add(data.get("name", ""), data.get("command", ""),
                                 data.get("args"), data.get("env"))
                    self._json({"ok": True}); return
                if path == "/api/mcp/update":
                    ok = srv.mcp.update(data.get("name", ""),
                                        command=data.get("command", ""),
                                        args=data.get("args") or [])
                    self._json({"ok": ok}); return
                if path == "/api/mcp/delete":
                    srv.mcp._procs_cache = {}
                    self._json({"ok": srv.mcp.remove(data.get("name", ""))}); return
                if path == "/api/providers/preview":   # reasoning_tool_guard
                    _p = str(data.get("provider") or srv.agent.get_default_provider())
                    _m = str(data.get("model") or srv.agent.get_default_model(_p))
                    _mode = str(data.get("mode") or srv.agent.settings.get("reasoning_tool_mode", "omit"))
                    _eff = str(data.get("effort") or "high")
                    _with_tools = bool(data.get("tools", True))
                    _meta = PROVIDERS.get(_p) or {}
                    _think = _build_thinking_params(_p, _m, _eff)
                    _sent = reasoning_effort_for(_think, [{"name": "x"}] if _with_tools else [],
                                                 mode=_mode)
                    _url = _meta.get("base_url") or {
                        "anthropic": "https://api.anthropic.com/v1/messages",
                        "gemini": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    }.get(_meta.get("adapter", "openai"),
                          "https://api.openai.com/v1/chat/completions")
                    if (_mode == "responses" and _with_tools
                            and _meta.get("adapter", "openai") == "openai"):
                        _url = endpoint_for(_url, "responses")
                    self._json({"ok": True, "url": _url, "model": _m,
                                "tools_attached": _with_tools,
                                "thinking_built": _think,
                                "thinking_sent": _sent,
                                "reasoning_effort_sent": bool(_sent and "reasoning_effort" in _sent),
                                "mode": _mode}); return
                if path == "/api/mcp/tool_toggle":
                    ok = srv.mcp.set_tool_disabled(data.get("server", ""),
                                                   data.get("tool", ""),
                                                   bool(data.get("disabled", True)))
                    self._json({"ok": ok,
                                "disabled_tools": getattr(srv.mcp, "disabled", {}) or {}}); return
                if path == "/api/mcp/tools_set":
                    ok = srv.mcp.set_disabled_tools(data.get("server", ""),
                                                    data.get("disabled") or [])
                    self._json({"ok": ok,
                                "disabled_tools": getattr(srv.mcp, "disabled", {}) or {}}); return
                if path == "/api/mcp/tools_clear":
                    ok = srv.mcp.clear_disabled(data.get("server", ""))
                    self._json({"ok": ok,
                                "disabled_tools": getattr(srv.mcp, "disabled", {}) or {}}); return
                if path == "/api/schedules/new":
                    try:
                        run_at = data.get("run_at", "")
                        m = re.match(r"in\s+(\d+)\s*([mh])", str(run_at).lower())
                        if m:
                            n, unit = int(m.group(1)), m.group(2)
                            dt = datetime.now() + (timedelta(minutes=n) if unit == "m" else timedelta(hours=n))
                            run_at = dt.isoformat(timespec="seconds")
                        else:
                            try:
                                dt = datetime.strptime(run_at.replace("T", " ")[:16], "%Y-%m-%d %H:%M")
                                run_at = dt.isoformat(timespec="seconds")
                            except Exception: pass
                        s = srv.schedules.add(agent=data.get("agent", "macOS Auto-Pilot"),
                                               input_=data.get("input", ""),
                                               run_at=run_at, repeat=data.get("repeat", "none"))
                        self._json({"ok": True, "id": s["id"]}); return
                    except Exception as e:
                        self._json({"ok": False, "error": str(e)}, 400); return
                if path == "/api/schedules/delete":
                    srv.schedules.remove(data.get("id", "")); self._json({"ok": True}); return
                if path == "/api/learnings/delete":
                    self._json({"ok": srv.learnings.remove(data.get("key", ""))}); return
                self.send_response(404); self.end_headers()
        return H

    def serve_forever(self):
        """Bind the HTTP server.

        If the requested port is already taken (another ARIA or an unrelated
        app is listening there) we don't crash with a raw traceback — we say
        who holds it and fall back to the next free port, updating self.port
        so the caller prints the right URL.
        """
        # Port 0 → OS hands us a free ephemeral port.
        last_err = None
        for attempt in range(2):
            try:
                srv = ThreadingHTTPServer(("127.0.0.1", self.port), self.make_handler())
                self.port = srv.server_address[1]
                return srv
            except OSError as e:
                last_err = e
                if attempt == 0 and getattr(e, "errno", None) == 48:  # EADDRINUSE
                    print(f"[{BRAND}] port {self.port} is already in use — "
                          f"picking a free port instead", file=sys.stderr)
                    self.port = 0
                    continue
                break
        raise last_err


def install_home_shortcut(script_path):
    """Write a double-clickable launcher (.command) into <ARIA_HOME>/shortcuts."""
    os.makedirs(SHORTCUTS_DIR, exist_ok=True)
    launcher = os.path.join(SHORTCUTS_DIR, "AYTRADES-ARIA.command")
    try:
        workdir = os.path.dirname(os.path.abspath(script_path))
        with open(launcher, "w", encoding="utf-8") as f:
            f.write("#!/bin/zsh\n")
            f.write("# AYTRADES - ARIA — double-click launcher (macOS)\n")
            f.write(f'cd "{workdir}" || exit 1\n')
            f.write(f'exec "{sys.executable}" "{os.path.abspath(script_path)}" "$@"\n')
        os.chmod(launcher, 0o755)
        print(f"[{BRAND}] shortcut: {launcher}", file=sys.stderr)
    except Exception as e: print(f"[{BRAND}] shortcut failed: {e}", file=sys.stderr)

def open_browser(url):
    try:
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)          # /usr/bin/open on macOS
    except Exception as e:
        try: webbrowser.open(url)
        except Exception:
            print(f"[{BRAND}] browser: {e}", file=sys.stderr)
            print(f"[{BRAND}] open manually: {url}", file=sys.stderr)

def print_pairing_guide():
    print(f"""
╭──────────────────────────────────────────────────────────╮
│  {BRAND}: macOS setup — what ARIA uses                     │
╰──────────────────────────────────────────────────────────╯

  There is nothing to pair: ARIA runs natively on this Mac.

  Everything it needs ships with macOS:
    1. Accessibility (System Settings → Privacy & Security)  ui_dump / find_element / click_text
    2. Screen Recording                                      screenshot / read_screen
    3. osascript + System Events                             keyboard, apps, windows
    4. Vision OCR (pyobjc)                                   read_screen
    5. /bin/zsh                                              the shell tool

  Optional:
    brew install cliclick     # mouse + keyboard automation (tap / swipe / scroll)
    pip3 install pyobjc-framework-Vision pyobjc-framework-ApplicationServices
""", file=sys.stderr)

def headless(agent, confirm, agent_name, user_input):
    confirm.auto_yes = True
    done = threading.Event(); result = {"out": ""}
    def cb(out): result["out"] = out; done.set()
    agent.run_agent(agent_name, user_input, cb)
    done.wait(timeout=900)
    print(result["out"]); return 0

def selftest():
    print(f"{VERSION} — selftest")
    print("=" * 60)
    print(f"\n[1] Environment")
    print(f"    termux={_is_termux()} requests={REQUESTS_OK} Pillow={PIL_OK} ET={ET_OK}")
    print(f"\n[2] Device")
    d = WindowsDevice(); print(f"    mode={d.mode} info={d.info}")
    print(f"\n[3] Tools")
    names = [t["name"] for t in ANDROID_TOOLS]
    assert len(names) == len(set(names)), "duplicate tool names"
    print(f"    {len(names)} unique tools")
    new_tools = ["list_attachments", "read_attachment", "view_attachment",
                  "spawn_subagent", "spawn_subagent_batch",
                  "create_chart", "create_diagram", "create_html_view",
                  "open_app_connector", "list_app_connectors",
                  "recall_similar_tasks"]
    for r in new_tools: assert r in names, f"missing new tool: {r}"
    print(f"    all {len(new_tools)} new feature tools present")
    print(f"\n[4] Learning store")
    ls = LearningStore(); print(f"    {len(ls.learnings)} learned approaches")
    print(f"\n[5] Attachments")
    a = AttachmentStore(); print(f"    {len(a.list())} attachments on disk")
    print(f"\n[6] MCP")
    mcp = MCPManager(); print(f"    {len(mcp.list())} configured servers")
    print(f"\n[7] Plugins")
    pm = PluginManager()
    print(f"    {len(pm.by_name)} loaded, {len(pm.list_files())} files")
    print(f"\n[8] App connectors")
    print(f"    {len(APP_CONNECTORS)} built-in: {list(APP_CONNECTORS.keys())}")
    print(f"\n[9] Adaptive thinking")
    am = AgentManager(d, EventBus(), ConfirmationBroker(EventBus()), pm, ls, a, mcp)
    for inp in ["hi", "take a screenshot", "analyze my browsing history and plan improvements"]:
        eff = am._compute_thinking_effort(inp)
        print(f"    '{inp[:40]}...' → {eff}")
    print(f"\n[10] Effective default provider/model")
    print(f"    provider={am.get_default_provider()} model={am.get_default_model()}")
    print(f"\n[11] Task planning + supervisor gate")
    plan = TaskPlan("write a file then verify it", ["write /tmp/x", "verify /tmp/x exists"])
    assert not plan.all_done(), "fresh plan must not be done"
    ok1, msg1 = plan.update(1, "done", "")
    assert not ok1 and "evidence" in msg1.lower(), "done without evidence must be refused"
    ok2, _ = plan.update(1, "done", "wrote /tmp/x (12 bytes)")
    assert ok2 and not plan.all_done()
    ok3, _ = plan.update(2, "done", "ls shows /tmp/x")
    assert ok3 and plan.all_done()
    am.settings["supervisor"] = True
    gate_ctx = {"plan": TaskPlan("g", ["a", "b"]), "plan_required": True}
    b1 = am._completion_block(gate_ctx, pending_mutations=0)
    assert b1 and "NOT complete" in b1, "incomplete plan must block completion"
    gate_ctx["plan"].update(1, "done", "proof"); gate_ctx["plan"].update(2, "done", "proof")
    b2 = am._completion_block(gate_ctx, pending_mutations=2)
    assert b2 and "NOT verified" in b2, "unverified mutation must block completion"
    b3 = am._completion_block(gate_ctx, pending_mutations=0)
    assert b3 is None, "verified + all steps done must allow completion"
    b4 = am._completion_block({"plan": TaskPlan(), "plan_required": True}, 0)
    assert b4 and "plan_task" in b4, "missing plan must block completion"
    assert am._needs_plan("open Spotify") is False
    assert am._needs_plan("download the file and then install it") is True
    assert am._needs_plan("hi") is False
    okp, outp = am._core_tool("plan_task", {"goal": "t", "steps": ["one", "two"]}, None,
                              {"plan": TaskPlan()})
    assert okp and "1. one" in outp
    oku, outu = am._core_tool("update_step", {"id": 1, "status": "done", "evidence": ""},
                              None, {"plan": TaskPlan("t", ["one", "two"])})
    assert not oku, "update_step must refuse done without evidence"
    print(f"    evidence required · supervisor blocks: incomplete plan, unverified mutation, missing plan")
    print(f"    plan_task/update_step wired · _needs_plan('download X and then install it')=True")
    print(f"\n[12] Real-time token burner")
    tt = TokenTracker()
    tt.start_run("openai", "gpt-4o-mini")
    assert tt.snapshot()["run"]["total_tokens"] == 0
    st = tt.add("openai", "gpt-4o-mini", {"prompt_tokens": 1000, "completion_tokens": 500,
                                           "estimated": False})
    exp = 1000 / 1e6 * 0.15 + 500 / 1e6 * 0.60
    assert st["run"]["total_tokens"] == 1500 and st["run"]["calls"] == 1
    assert abs(st["run"]["cost_usd"] - exp) < 1e-9, (st["run"]["cost_usd"], exp)
    assert st["burn_rate_per_min"] >= 1500, st["burn_rate_per_min"]
    assert st["session"]["total_tokens"] == 1500
    st = tt.add("openai", "gpt-4o-mini", {"prompt_tokens": 500, "completion_tokens": 100})
    assert st["run"]["total_tokens"] == 2100 and st["session"]["total_tokens"] == 2100
    assert price_for("claude-sonnet-4-5-20250929") == MODEL_PRICING["claude-sonnet-4-5"]
    assert price_for("unknown-model-xyz") == DEFAULT_PRICING
    print(f"    1500 tok on gpt-4o-mini = ${exp:.6f} · burn={st['burn_rate_per_min']}/min · "
          f"calls={st['run']['calls']} · session={st['session']['total_tokens']}")
    print(f"    dated-snapshot pricing lookup OK · unknown-model fallback OK")
    print(f"\n[13] Super Strict mode")
    am.settings["super_strict"] = True
    assert am._compute_thinking_effort("hi") == "high", "super strict must force high effort"
    am.settings["super_strict"] = False
    names13 = {t["name"] for t in ANDROID_TOOLS}
    assert {"plan_task", "update_step", "get_plan"} <= names13, "planner tools missing"
    assert "SUPER STRICT" in SUPER_STRICT_PROMPT.upper()
    assert "plan_task" in PLAN_PROMPT
    assert shell_verifies("ls -la /tmp") and not shell_verifies("rm -rf /tmp/x")
    print(f"    effort forced to high · planner tools in schema · verify detector OK")
    print(f"\n[14] Strategy Mode + journal (AYT 2.4 port)")
    _sr = strategy.StrategyRun({"id": "selftest", "name": "selftest",
                                "steps": [{"text": "one"}, {"text": "two"}]})
    assert _sr.mark_done(2, "x")[0] is False, "a step must not be skippable"
    assert _sr.mark_done(1, "")[0] is False, "evidence must be required"
    assert _sr.mark_done(1, "proof")[0] and _sr.mark_done(2, "proof")[0]
    assert _sr.all_done() and not _sr.gate_message()
    assert "ACTIVE STRATEGY (hard gate)" in _sr.prompt_block()
    assert {"strategy_status", "strategy_step_done", "strategy_step_fail"} == \
        {t["name"] for t in strategy.tool_schemas()}
    assert {"journal_note", "journal_read"} <= {t["name"] for t in WIN_TOOLS}
    print("    step gate: skip refused · evidence required · gate closes when done")
    print(f"    journal: {len(strategy.read_journal(1))} entries on disk")
    print(f"\n[15] Trading desk — signal terminal · risk manager · profit target")
    _tmp = tempfile.mkdtemp(prefix="aria_desk_selftest_")
    _old_home = os.environ.get("ARIA_HOME")
    os.environ["ARIA_HOME"] = _tmp
    try:
        desk.reset_all()
        _r = desk.save_risk({"sl_pct": 0.5, "tp_pct": 1.0, "risk_per_trade_pct": 1.0,
                             "cooldown_minutes": 0, "max_trades_per_day": 1})
        assert _r["sl_pct"] == 0.5 and _r["max_trades_per_day"] == 1
        _sl, _tp = desk.sl_tp_for("BUY", 1.1000)
        assert abs(_sl - 1.0945) < 1e-9 and abs(_tp - 1.111) < 1e-9, (_sl, _tp)
        _size = desk.position_size(5000, 1.10, _sl, "EURUSD")
        assert _size > 0 and _size <= 1.0, _size
        _ok, _why = desk.check_order("mcp_place_market_order",
                                     {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        assert _ok, _why
        _sig = desk.observe_tool("mcp_place_market_order",
                                 {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"}, True,
                                 json.dumps({"success": True, "message": "ok",
                                             "data": {"order": 4242, "price": 1.05}}))
        assert _sig and _sig["status"] == "posted" and _sig["ticket"] == 4242, _sig
        assert desk.read_signals(5) and "BUY EURUSD" in desk.signal_line(_sig)
        _ok2, _why2 = desk.check_order("mcp_place_market_order",
                                       {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        assert not _ok2 and "max trades per day" in _why2.lower(), _why2
        _msg = desk.run_message({"run_id": "run_se", "strategy_name": "S",
                                 "steps": [{"text": "step one"}], "kind": "percent",
                                 "value": 5.0, "profit_pct": 0.0, "trades": 0})
        assert "step one" in _msg and "RISK RULES" in _msg
        assert "RISK RULES" in desk.prompt_block()
        _cfg = mt5auto.save_config({"login": "123", "password": "p", "server": "S"})
        assert mt5auto.has_credentials(_cfg)
        _rep = mt5auto.status_dict()
        assert "state" in _rep and _rep["package"] == "metatrader-mcp-server"
        print("    signal posted on trade · risk gate refuses the 2nd trade · "
              "SL/TP sizing OK · MT5 auto-setup report OK")
    finally:
        desk.reset_all()
        if _old_home is None: os.environ.pop("ARIA_HOME", None)
        else: os.environ["ARIA_HOME"] = _old_home
        shutil.rmtree(_tmp, ignore_errors=True)
    print(f"\n{BRAND} selftest complete.")
    return 0

def main():
    parser = argparse.ArgumentParser(description=f"{BRAND} — {TAGLINE}")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--agent", default="macOS Auto-Pilot")
    parser.add_argument("--input", default="")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-shortcut", action="store_true")
    parser.add_argument("--pair", nargs=2, metavar=("PORT", "CODE"))
    parser.add_argument("--connect", type=int, metavar="PORT")
    args = parser.parse_args()
    if args.selftest: return selftest()
    if args.pair or args.connect:
        print(f"[{BRAND}] --pair / --connect are Android-only (wireless ADB). "
              f"On macOS ARIA runs natively — nothing to pair.", file=sys.stderr)
        return 1
    print(f"\n{BRAND} v{VERSION}", file=sys.stderr)
    print(f"{TAGLINE}\n", file=sys.stderr)
    device = WindowsDevice()
    print(f"[{BRAND}] device: {device}", file=sys.stderr)
    if device.info.get("acc") != "granted": print_pairing_guide()
    bus = EventBus(); confirm = ConfirmationBroker(bus)
    plugins = PluginManager(); learnings = LearningStore()
    attachments = AttachmentStore(); mcp = MCPManager()
    agent = AgentManager(device, bus, confirm, plugins, learnings, attachments, mcp)
    confirm.auto_yes = bool(agent.settings.get("auto_confirm", False))
    schedules = ScheduleStore()
    scheduler = Scheduler(schedules, agent, bus)
    if args.headless:
        if not args.input:
            print("--headless requires --input", file=sys.stderr); return 1
        return headless(agent, confirm, args.agent, args.input)
    scheduler.start()
    # ── MetaTrader 5: install the MCP server if needed, find the terminal,
    #    connect — in the background so the UI is up immediately.  Then
    #    PREWARM every MCP server: spawning the MT5 one costs ~10 s on macOS
    #    (Wine + Windows python + terminal login) and that must happen now,
    #    at start-up — not on the first order.
    def _startup_mcp_warm():
        try:
            if mt5auto.load_config().get("auto", True):
                mt5auto.auto_setup(mcp, allow_install=True)
        except Exception as e:
            print(f"[{BRAND}] mt5 auto-setup: {e}", file=sys.stderr)
        try:
            rep = mcp.prewarm(timeout=240.0)
            for k, v in (rep or {}).items():
                print(f"[{BRAND}] mcp '{k}' warm=" + ("yes" if v.get("ok") else "no") +
                      f" in {v.get('seconds')}s"
                      + (f" ({v.get('tools')} tools)" if v.get("ok") else
                         f" — {v.get('error', '')[:120]}"), file=sys.stderr)
        except Exception as e:
            print(f"[{BRAND}] mcp prewarm: {e}", file=sys.stderr)

    try:
        threading.Thread(target=_startup_mcp_warm, daemon=True,
                         name="mt5-auto").start()
    except Exception as e:
        print(f"[{BRAND}] mt5 auto-setup: {e}", file=sys.stderr)
    web = WebServer(device, agent, bus, confirm, schedules, plugins,
                     learnings, attachments, mcp, args.port)
    server = web.serve_forever()
    url = f"http://127.0.0.1:{web.port}/"
    print(f"[{BRAND}] UI: {url}", file=sys.stderr)
    print(f"[{BRAND}] plugins: {len(plugins.by_name)} · "
          f"learnings: {len(learnings.learnings)} · "
          f"attachments: {len(attachments.list())} · "
          f"MCP: {len(mcp.list())}", file=sys.stderr)
    print(f"[{BRAND}] default model: {agent.get_default_provider()}/{agent.get_default_model()}",
          file=sys.stderr)
    if not args.no_shortcut: install_home_shortcut(__file__)
    if not args.no_browser: open_browser(url)
    print(f"[{BRAND}] Ctrl+C to stop\n", file=sys.stderr)
    try: server.serve_forever()
    except KeyboardInterrupt:
        print(f"\n[{BRAND}] shutting down...", file=sys.stderr)
        scheduler.stop(); server.shutdown()
    return 0

if __name__ == "__main__":
    sys.exit(main())