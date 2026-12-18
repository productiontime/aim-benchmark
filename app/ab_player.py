#!/usr/bin/env python3
"""AIM Benchmark 0.12.0 — Standardized Interactive Offline A/B Audio Match Player.

Builds a single self-contained offline HTML listener (modeled after expensive_mic_ab_player.html)
with zero external CDN dependencies:
- Synchronized Web Audio multi-track playback (1-9 instant seamless 12ms linear crossfades)
- High-DPI interactive waveform canvas with click-to-seek, drag-to-loop phrase selection, and presets
- Level-matched 5-band spectral + Transient-vs-Sustain (T-S) comparison table updating live per track
- Gain-matched null calculation vs Track 1 reference + active RMS / Peak / Crest readouts
- Works standalone (`aim-bench ab-player --track ...`) or automatically inside `aim-bench report-html`
"""
import argparse
import base64
import html
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_XOVERS = [170.0, 380.0, 1920.0, 8620.0]

HTML_SHELL = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{page_title}</title>
<style>
  :root {{
    color-scheme: dark;
    --background: #0d1016;
    --card: #151923;
    --secondary: #1e2432;
    --secondary-foreground: #dce3f0;
    --border: #283042;
    --foreground: #eef2fa;
    --muted-foreground: #8f9bb3;
    --primary: #4f8cff;
    --primary-foreground: #07101f;
    --accent: #f5b445;
    --success: #4ade80;
    --warning: #f5b445;
    --error: #ff6b78;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 18px 22px 36px;
    background: var(--background);
    color: var(--foreground);
    font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
    -webkit-font-smoothing: antialiased;
  }}
  .wrap {{ max-width: 1120px; margin: 0 auto; display: flex; flex-direction: column; gap: 14px; }}
  .hdr {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; border-bottom: 1px solid var(--border); padding-bottom: 12px; }}
  .hdr-title {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
  .badge-pill {{ padding: 3px 8px; border-radius: 5px; font-size: 11px; font-weight: 700; letter-spacing: 0.04em; background: var(--primary); color: var(--primary-foreground); }}
  h1 {{ margin: 0; font-size: 19px; font-weight: 700; letter-spacing: -0.01em; }}
  h2 {{ margin: 0; font-size: 14px; font-weight: 700; }}
  .hint {{ font-size: 12px; color: var(--muted-foreground); margin-top: 4px; }}
  kbd {{ padding: 1px 5px; border-radius: 4px; border: 1px solid var(--border); background: var(--card); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; }}
  .xovers {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11.5px; }}
  .x-pill {{ padding: 3px 8px; border-radius: 6px; border: 1px solid var(--border); background: var(--card); color: var(--muted-foreground); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
  .panel {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; display: flex; flex-direction: column; gap: 11px; }}
  .t-row {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }}
  .t-btns {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
  button {{ font: inherit; cursor: pointer; }}
  button:focus-visible {{ outline: 2px solid var(--primary); outline-offset: 2px; }}
  .btn-primary {{ padding: 7px 14px; border-radius: 8px; border: 0; background: var(--primary); color: var(--primary-foreground); font-size: 13px; font-weight: 700; }}
  .btn-primary:hover {{ opacity: 0.92; }}
  .btn-loop {{ padding: 7px 12px; border-radius: 8px; border: 1px solid var(--primary); background: rgba(79, 140, 255, 0.14); color: var(--foreground); font-size: 12px; font-weight: 600; }}
  .btn-loop.off {{ border-color: var(--border); background: var(--secondary); color: var(--muted-foreground); }}
  .btn-sec {{ padding: 7px 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--secondary); color: var(--secondary-foreground); font-size: 12px; font-weight: 600; }}
  .btn-sec:hover, .loop-preset:hover {{ border-color: var(--primary); }}
  .loop-presets {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11.5px; color: var(--muted-foreground); }}
  .loop-preset {{ padding: 4px 9px; border-radius: 6px; border: 1px solid var(--border); background: var(--background); color: var(--foreground); font-size: 11.5px; font-weight: 600; }}
  .wf-wrap {{ position: relative; border-radius: 8px; border: 1px solid var(--border); background: var(--background); overflow: hidden; touch-action: none; user-select: none; }}
  #wf-canvas {{ width: 100%; height: 112px; display: block; cursor: crosshair; }}
  .status-bar {{ display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; font-size: 12px; color: var(--muted-foreground); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums; }}
  .track-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 10px; }}
  .t-card {{ text-align: left; border-radius: 12px; padding: 11px 12px; border: 1px solid var(--border); background: var(--card); color: var(--foreground); transition: border-color .12s, background .12s; }}
  .t-card:hover {{ border-color: rgba(79, 140, 255, 0.65); }}
  .t-card.active {{ border-color: var(--primary); background: rgba(79, 140, 255, 0.14); }}
  .t-top {{ display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 6px; }}
  .t-key {{ width: 22px; height: 22px; border-radius: 6px; display: inline-flex; align-items: center; justify-content: center; font-size: 11px; font-weight: 700; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; background: var(--secondary); color: var(--secondary-foreground); }}
  .t-card.active .t-key {{ background: var(--primary); color: var(--primary-foreground); }}
  .t-badge {{ font-size: 11px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--muted-foreground); }}
  .t-title {{ font-size: 12.5px; font-weight: 700; line-height: 1.3; }}
  .t-sub {{ font-size: 11.5px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--muted-foreground); margin-top: 4px; }}
  .tbl-wrap {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th, td {{ padding: 7px 8px; border-bottom: 1px solid var(--border); }}
  th {{ text-align: left; color: var(--muted-foreground); font-weight: 600; font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; }}
  td.num, th.num {{ text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums; }}
  .c-ok {{ color: var(--success); font-weight: 700; }}
  .c-warn {{ color: var(--warning); font-weight: 700; }}
  .c-err {{ color: var(--error); font-weight: 700; }}
  .c-muted {{ color: var(--muted-foreground); }}
  .kpi-cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 10px; }}
  .kpi-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 11px 13px; }}
  .kpi-card .lbl {{ font-size: 11px; text-transform: uppercase; letter-spacing: .05em; color: var(--muted-foreground); }}
  .kpi-card .val {{ font-size: 19px; font-weight: 700; margin-top: 4px; }}
  .plots {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(430px, 1fr)); gap: 12px; }}
  .plot-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }}
  .plot-card div {{ padding: 7px 11px; font-size: 11.5px; color: var(--muted-foreground); border-bottom: 1px solid var(--border); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
  .plot-card img {{ width: 100%; display: block; }}
  .search {{ width: 290px; background: var(--background); border: 1px solid var(--border); color: var(--foreground); border-radius: 8px; padding: 6px 10px; margin-bottom: 6px; font-size: 12.5px; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr">
    <div>
      <div class="hdr-title">
        <span class="badge-pill">{badge}</span>
        <h1>{title}</h1>
      </div>
      <div class="hint">
        {subtitle_html}
        Press <kbd>1</kbd>–<kbd>{max_key}</kbd> to switch tracks seamlessly, <kbd>Space</kbd> Play/Pause, <kbd>L</kbd> Loop, <kbd>R</kbd> Restart, or drag waveform to loop any phrase.
      </div>
    </div>
    <div id="xover-badges" class="xovers"></div>
  </div>

  {ab_panel_html}
  {extra_sections_html}
</div>

<script>
const AB_DATA = {ab_json};
(() => {{
  const hasTracks = AB_DATA && Array.isArray(AB_DATA.tracks) && AB_DATA.tracks.length > 0;
  if (hasTracks) {{
    const tracks = AB_DATA.tracks;
    const xovers = AB_DATA.xovers_hz || [];
    const bandLabels = AB_DATA.band_labels || [];
    const DURATION = AB_DATA.duration_s || 12.0;
    const loops = (AB_DATA.loops && AB_DATA.loops.length)
      ? AB_DATA.loops
      : [
          {{ label: 'Full (' + DURATION.toFixed(1) + 's)', start: 0.0, end: DURATION }},
          {{ label: 'First Half', start: 0.0, end: +(DURATION * 0.5).toFixed(2) }},
          {{ label: 'Second Half', start: +(DURATION * 0.5).toFixed(2), end: DURATION }},
        ];

    const xWrap = document.getElementById('xover-badges');
    if (xWrap) {{
      xovers.forEach((hz, i) => {{
        const el = document.createElement('span');
        el.className = 'x-pill';
        el.textContent = 'X' + (i + 1) + ': ' + (hz >= 1000 ? (hz / 1000).toFixed(2) + ' kHz' : Math.round(hz) + ' Hz');
        xWrap.appendChild(el);
      }});
    }}

    const presetWrap = document.getElementById('loop-presets');
    if (presetWrap) {{
      loops.forEach(lp => {{
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'loop-preset';
        btn.dataset.loop = lp.start + ',' + lp.end;
        btn.textContent = lp.label;
        presetWrap.appendChild(btn);
      }});
    }}

    let ctx = null, buffers = [], gains = [], sources = [];
    let decoded = false, isPlaying = false, loopOn = true;
    let loopStart = loops[0].start, loopEnd = loops[0].end;
    let curTrack = 0, playAnchorCtx = 0, playAnchorOffset = loopStart, animId = 0;

    function b64ToBytes(b64) {{
      const bin = atob(b64), len = bin.length, arr = new Uint8Array(len);
      for (let i = 0; i < len; i++) arr[i] = bin.charCodeAt(i);
      return arr.buffer;
    }}

    async function ensureAudio() {{
      if (decoded) return;
      if (!ctx) ctx = new (window.AudioContext || window.webkitAudioContext)();
      if (ctx.state === 'suspended') await ctx.resume();
      document.getElementById('status-now').textContent = 'Decoding synchronized tracks…';
      buffers = await Promise.all(tracks.map(t => ctx.decodeAudioData(b64ToBytes(t.audio_b64))));
      decoded = true;
      updateReadout();
    }}

    window.addEventListener('DOMContentLoaded', () => {{
      selectTrack(0, false);
      drawWaveform();
      ensureAudio().catch(() => {{
        document.getElementById('status-now').textContent = 'Click Play or press 1–' + tracks.length + ' + Space to unlock audio';
      }});
    }});

    function currentPos() {{
      if (!isPlaying || !ctx) return playAnchorOffset;
      let t = playAnchorOffset + (ctx.currentTime - playAnchorCtx);
      if (loopOn && loopEnd > loopStart + 0.05) {{
        const span = loopEnd - loopStart;
        if (t >= loopEnd) t = loopStart + ((t - loopStart) % span);
      }} else if (t >= DURATION) {{
        stopPlayback(true);
        return loopStart;
      }}
      return Math.max(0, Math.min(DURATION, t));
    }}

    function startSources(offsetSec) {{
      stopSourcesOnly();
      const now = ctx.currentTime + 0.015;
      gains = [];
      sources = buffers.map((buf, idx) => {{
        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.loop = loopOn;
        if (loopOn) {{
          src.loopStart = Math.max(0, Math.min(buf.duration - 0.1, loopStart));
          src.loopEnd = Math.max(src.loopStart + 0.08, Math.min(buf.duration, loopEnd));
        }}
        const g = ctx.createGain();
        g.gain.setValueAtTime(idx === curTrack ? 1.0 : 0.0, now);
        src.connect(g).connect(ctx.destination);
        src.start(now, Math.max(0, Math.min(buf.duration - 0.05, offsetSec)));
        gains.push(g);
        return src;
      }});
      playAnchorCtx = now;
      playAnchorOffset = offsetSec;
      isPlaying = true;
      updatePlayBtn();
      tick();
    }}

    function stopSourcesOnly() {{
      sources.forEach(s => {{ try {{ s.stop(); s.disconnect(); }} catch (_) {{}} }});
      sources = [];
      gains.forEach(g => {{ try {{ g.disconnect(); }} catch (_) {{}} }});
      gains = [];
    }}

    function stopPlayback(resetToLoop = false) {{
      if (isPlaying) playAnchorOffset = currentPos();
      if (resetToLoop) playAnchorOffset = loopStart;
      stopSourcesOnly();
      isPlaying = false;
      cancelAnimationFrame(animId);
      updatePlayBtn();
      drawWaveform();
      updateReadout();
    }}

    async function togglePlay() {{
      await ensureAudio();
      if (isPlaying) {{
        stopPlayback(false);
      }} else {{
        let startAt = playAnchorOffset;
        if (loopOn && (startAt < loopStart || startAt >= loopEnd)) startAt = loopStart;
        startSources(startAt);
      }}
    }}

    function seekTo(sec) {{
      playAnchorOffset = Math.max(0, Math.min(DURATION - 0.05, sec));
      if (isPlaying && decoded) startSources(playAnchorOffset);
      drawWaveform();
      updateReadout();
    }}

    function setLoopBounds(a, b) {{
      const lo = Math.max(0, Math.min(a, b)), hi = Math.min(DURATION, Math.max(a, b));
      if (hi - lo < 0.25) return;
      loopStart = lo; loopEnd = hi;
      if (isPlaying && decoded) {{
        const p = currentPos();
        startSources((p < loopStart || p > loopEnd) ? loopStart : p);
      }} else {{
        drawWaveform(); updateReadout();
      }}
    }}

    function selectTrack(idx) {{
      curTrack = Math.max(0, Math.min(tracks.length - 1, idx));
      if (isPlaying && ctx && gains.length === tracks.length) {{
        const now = ctx.currentTime;
        gains.forEach((g, i) => {{
          g.gain.cancelScheduledValues(now);
          g.gain.setValueAtTime(g.gain.value, now);
          g.gain.linearRampToValueAtTime(i === curTrack ? 1.0 : 0.0, now + 0.012);
        }});
      }}
      renderCards();
      renderBandTable();
      drawWaveform();
      updateReadout();
    }}

    function updatePlayBtn() {{
      const b = document.getElementById('btn-play');
      if (b) b.textContent = isPlaying ? '⏸ Pause' : '▶ Play';
    }}

    function updateReadout() {{
      const p = currentPos();
      const t = tracks[curTrack];
      document.getElementById('status-now').textContent =
        (isPlaying ? 'Playing' : (decoded ? 'Ready' : 'Click Play')) +
        ' · [' + (curTrack + 1) + '] ' + t.title +
        ' (RMS ' + Number(t.active_rms_db).toFixed(2) + ' dBFS · Crest ' + Number(t.crest_db || 0).toFixed(1) + ' dB)';
      document.getElementById('time-readout').textContent =
        p.toFixed(2) + 's / ' + DURATION.toFixed(2) + 's · Loop ' + loopStart.toFixed(2) + 's – ' + loopEnd.toFixed(2) + 's';
    }}

    function tick() {{
      if (!isPlaying) return;
      drawWaveform(); updateReadout();
      animId = requestAnimationFrame(tick);
    }}

    function renderCards() {{
      const grid = document.getElementById('track-grid');
      if (!grid) return;
      grid.innerHTML = '';
      tracks.forEach((t, i) => {{
        const active = i === curTrack;
        const card = document.createElement('button');
        card.type = 'button';
        card.className = 't-card' + (active ? ' active' : '');
        const isRef = i === 0;
        const role = (t.role || '').toUpperCase();
        const badge = isRef ? 'REFERENCE' : (role === 'BEFORE' ? 'BEFORE' : ('TS err ' + Number(t.ts_rmse_vs_ref_db || 0).toFixed(2) + ' dB'));
        const subLine = isRef
          ? 'Target · RMS ' + Number(t.active_rms_db).toFixed(1) + ' dBFS'
          : ('Spec err ' + Number(t.spec_rmse_vs_ref_db || 0).toFixed(2) + ' dB' + (t.null_vs_ref_db !== null && t.null_vs_ref_db !== undefined ? ' · Null ' + Number(t.null_vs_ref_db).toFixed(1) + ' dB' : ''));
        card.innerHTML =
          '<div class="t-top"><span class="t-key">' + (i + 1) + '</span><span class="t-badge">' + badge + '</span></div>' +
          '<div class="t-title"></div>' +
          '<div class="t-sub"></div>';
        card.querySelector('.t-title').textContent = t.title;
        card.querySelector('.t-sub').textContent = subLine;
        card.onclick = () => selectTrack(i);
        grid.appendChild(card);
      }});
    }}

    function renderBandTable() {{
      const tbody = document.getElementById('band-tbody');
      if (!tbody || !bandLabels.length) return;
      tbody.innerHTML = '';
      const hasBefore = tracks.length >= 3;
      const beforeHdr = document.getElementById('th-before-ts');
      if (beforeHdr) beforeHdr.style.display = hasBefore ? '' : 'none';
      const refT = tracks[0], beforeT = hasBefore ? tracks[1] : null, actT = tracks[curTrack];
      document.getElementById('band-subtitle').textContent =
        'Showing [' + (curTrack + 1) + '] ' + actT.title + ' (Active RMS ' + Number(actT.active_rms_db).toFixed(2) + ' dBFS)';
      bandLabels.forEach((lbl, bi) => {{
        const rb = (refT.bands || [])[bi] || {{full_db: 0, ts_db: 0}};
        const bb = beforeT ? ((beforeT.bands || [])[bi] || {{full_db: 0, ts_db: 0}}) : null;
        const ab = (actT.bands || [])[bi] || {{full_db: 0, ts_db: 0}};
        const tsGap = ab.ts_db - rb.ts_db;
        const lvlGap = ab.full_db - rb.full_db;
        const tsCls = Math.abs(tsGap) <= 1.0 ? 'c-ok' : Math.abs(tsGap) <= 2.2 ? 'c-warn' : 'c-err';
        const lvlCls = Math.abs(lvlGap) <= 1.0 ? 'c-ok' : Math.abs(lvlGap) <= 2.2 ? 'c-warn' : 'c-err';
        const fmtS = (v, d=2) => (v >= 0 ? '+' : '') + Number(v).toFixed(d) + ' dB';
        const tr = document.createElement('tr');
        tr.innerHTML =
          '<td style="font-weight:600"></td>' +
          '<td class="num">' + fmtS(rb.ts_db) + '</td>' +
          (hasBefore ? '<td class="num c-muted">' + fmtS(bb.ts_db) + '</td>' : '') +
          '<td class="num" style="font-weight:700">' + fmtS(ab.ts_db) + '</td>' +
          '<td class="num ' + tsCls + '">' + fmtS(tsGap) + '</td>' +
          '<td class="num">' + Number(ab.full_db).toFixed(1) + ' dB</td>' +
          '<td class="num ' + lvlCls + '">' + fmtS(lvlGap, 1) + '</td>';
        tr.children[0].textContent = lbl;
        tbody.appendChild(tr);
      }});
    }}

    const canvas = document.getElementById('wf-canvas');
    let dragStartSec = null, dragCurSec = null;

    function themeColor(varName, fallback) {{
      const v = getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
      return v || fallback;
    }}

    function drawWaveform() {{
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const W = Math.max(300, Math.round(rect.width * dpr)), H = Math.max(80, Math.round(rect.height * dpr));
      if (canvas.width !== W || canvas.height !== H) {{ canvas.width = W; canvas.height = H; }}
      const g = canvas.getContext('2d');
      g.clearRect(0, 0, W, H);
      const primary = themeColor('--primary', '#4f8cff'), muted = themeColor('--muted-foreground', '#8f9bb3'), fg = themeColor('--foreground', '#eef2fa');

      const l0 = dragStartSec !== null && Math.abs(dragCurSec - dragStartSec) > 0.25 ? Math.min(dragStartSec, dragCurSec) : loopStart;
      const l1 = dragStartSec !== null && Math.abs(dragCurSec - dragStartSec) > 0.25 ? Math.max(dragStartSec, dragCurSec) : loopEnd;
      if (loopOn || dragStartSec !== null) {{
        const x0 = (l0 / DURATION) * W, x1 = (l1 / DURATION) * W;
        g.save();
        g.globalAlpha = 0.16; g.fillStyle = primary; g.fillRect(x0, 0, x1 - x0, H);
        g.globalAlpha = 0.85; g.fillRect(x0, 0, 2 * dpr, H); g.fillRect(x1 - 2 * dpr, 0, 2 * dpr, H);
        g.restore();
      }}
      g.save(); g.globalAlpha = 0.22; g.strokeStyle = muted; g.beginPath(); g.moveTo(0, H * 0.5); g.lineTo(W, H * 0.5); g.stroke(); g.restore();

      const wf = (tracks[curTrack] && tracks[curTrack].waveform) || [];
      const n = wf.length;
      if (n > 0) {{
        const barW = W / n;
        for (let i = 0; i < n; i++) {{
          const amp = Math.min(1.0, wf[i] / 0.72);
          const h = Math.max(2 * dpr, amp * H * 0.86);
          const sec = (i / n) * DURATION;
          const inLoop = sec >= l0 && sec <= l1;
          g.fillStyle = inLoop ? primary : muted;
          g.globalAlpha = inLoop ? 0.88 : 0.40;
          g.fillRect(i * barW, (H - h) * 0.5, Math.max(1.2 * dpr, barW * 0.72), h);
        }}
        g.globalAlpha = 1.0;
      }}
      const px = (currentPos() / DURATION) * W;
      g.fillStyle = fg;
      g.fillRect(px - dpr, 0, 2 * dpr, H);
    }}

    function secFromPointer(ev) {{
      const r = canvas.getBoundingClientRect();
      return Math.max(0, Math.min(DURATION, ((ev.clientX - r.left) / r.width) * DURATION));
    }}

    canvas.addEventListener('pointerdown', (ev) => {{
      canvas.setPointerCapture(ev.pointerId);
      dragStartSec = secFromPointer(ev); dragCurSec = dragStartSec; drawWaveform();
    }});
    canvas.addEventListener('pointermove', (ev) => {{
      if (dragStartSec === null) return;
      dragCurSec = secFromPointer(ev); drawWaveform();
    }});
    canvas.addEventListener('pointerup', (ev) => {{
      if (dragStartSec === null) return;
      const endSec = secFromPointer(ev);
      if (Math.abs(endSec - dragStartSec) > 0.25) {{
        loopOn = true; updateLoopBtn(); setLoopBounds(dragStartSec, endSec);
      }} else {{
        seekTo(endSec);
      }}
      dragStartSec = null; dragCurSec = null; drawWaveform();
    }});

    function updateLoopBtn() {{
      const b = document.getElementById('btn-loop');
      if (b) {{
        b.textContent = loopOn ? '↻ Loop: ON' : '↻ Loop: OFF';
        b.classList.toggle('off', !loopOn);
      }}
    }}

    document.getElementById('btn-play').onclick = togglePlay;
    document.getElementById('btn-loop').onclick = () => {{
      loopOn = !loopOn; updateLoopBtn();
      if (isPlaying && decoded) startSources(currentPos());
      drawWaveform();
    }};
    document.getElementById('btn-restart').onclick = () => seekTo(loopStart);

    document.querySelectorAll('.loop-preset').forEach(btn => {{
      btn.onclick = () => {{
        const [a, b] = btn.dataset.loop.split(',').map(Number);
        loopOn = true; updateLoopBtn(); setLoopBounds(a, b);
      }};
    }});

    window.addEventListener('keydown', (e) => {{
      if (e.target && ['INPUT', 'TEXTAREA'].includes(e.target.tagName)) return;
      const num = parseInt(e.key, 10);
      if (num >= 1 && num <= tracks.length) {{
        e.preventDefault(); selectTrack(num - 1);
      }} else if (e.code === 'Space') {{
        e.preventDefault(); togglePlay();
      }} else if (e.key === 'l' || e.key === 'L') {{
        e.preventDefault(); document.getElementById('btn-loop').click();
      }} else if (e.key === 'r' || e.key === 'R') {{
        e.preventDefault(); seekTo(loopStart);
      }}
    }});
    window.addEventListener('resize', drawWaveform);
  }}

  const q = document.getElementById('diff-q');
  if (q) {{
    q.oninput = () => {{
      const s = q.value.toLowerCase();
      document.querySelectorAll('#diff-tbl tbody tr').forEach(tr => {{
        tr.style.display = tr.textContent.toLowerCase().includes(s) ? '' : 'none';
      }});
    }};
  }}
}})();
</script>
</body>
</html>
"""

AB_PANEL_HTML = """
  <div class="panel">
    <div class="t-row">
      <div class="t-btns">
        <button id="btn-play" class="btn-primary" type="button">▶ Play</button>
        <button id="btn-loop" class="btn-loop" type="button">↻ Loop: ON</button>
        <button id="btn-restart" class="btn-sec" type="button">⏮ Loop Start</button>
      </div>
      <div id="loop-presets" class="loop-presets"><span>Quick Loop:</span></div>
    </div>
    <div class="wf-wrap"><canvas id="wf-canvas"></canvas></div>
    <div class="status-bar">
      <span id="status-now">Ready · Decoding audio…</span>
      <span id="time-readout">0.00s / 12.00s</span>
    </div>
  </div>

  <div id="track-grid" class="track-grid"></div>

  <div class="panel">
    <div class="t-row">
      <h2>5-Band Spectral &amp; Transient-vs-Sustain (T–S) Match</h2>
      <span id="band-subtitle" style="font-size:12px;color:var(--muted-foreground)">Compare active track vs Reference (Track 1)</span>
    </div>
    <div class="tbl-wrap">
      <table>
        <thead>
          <tr>
            <th>Band</th>
            <th class="num">Ref T–S</th>
            <th id="th-before-ts" class="num">Before T–S</th>
            <th class="num">Active T–S</th>
            <th class="num">Remaining T–S Gap</th>
            <th class="num">Active Level</th>
            <th class="num">Level Gap vs Ref</th>
          </tr>
        </thead>
        <tbody id="band-tbody"></tbody>
      </table>
    </div>
  </div>
"""


def _read_audio_mono(wav_path):
    """Read WAV via bench.read_wav (handles float32 & 16/24/32 PCM); return (mono float64, sr)."""
    sys.path.insert(0, HERE)
    import bench as B
    x, sr = B.read_wav(wav_path)
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 2:
        mono = 0.5 * (x[:, 0] + x[:, 1]) if x.shape[1] >= 2 else x[:, 0]
    else:
        mono = x
    return mono, int(sr)


def _db(v):
    return 20.0 * math.log10(max(1e-12, float(v)))


def _active_rms_db(x):
    step = 2048
    n = (len(x) // step) * step
    if n <= 0:
        return round(_db(np.sqrt(np.mean(x * x) + 1e-12)), 2)
    blk = x[:n].reshape(-1, step)
    r = np.sqrt(np.mean(blk * blk, axis=1))
    act = r > 10.0 ** (-50.0 / 20.0)
    if not np.any(act):
        return -120.0
    return float(_db(np.sqrt(np.mean(r[act] ** 2))))


def _norm_active_rms(x, target_db=-20.0):
    ar = _active_rms_db(x)
    if ar <= -100.0:
        return x.astype(np.float64)
    y = x * (10.0 ** ((target_db - ar) / 20.0))
    pk = float(np.max(np.abs(y)))
    if pk > 0.89:
        y = y * (0.89 / pk)
    return y


def _ts_ratio_db(sig, sr):
    """Fast pure-NumPy dual-follower Transient-vs-Sustain ratio in dB for a band signal."""
    env_fast = np.abs(sig)
    # Two simple vectorized block RMS envelopes at 12ms vs 120ms to measure onset vs sustain balance cleanly
    n_fast = max(8, int(round(0.012 * sr)))
    n_slow = max(n_fast * 4, int(round(0.120 * sr)))
    cs = np.concatenate(([0.0], np.cumsum(env_fast)))
    fast_avg = (cs[n_fast:] - cs[:-n_fast]) / float(n_fast)
    cs_s = np.concatenate(([0.0], np.cumsum(env_fast)))
    slow_avg = (cs_s[n_slow:] - cs_s[:-n_slow]) / float(n_slow)
    m = min(len(fast_avg), len(slow_avg))
    if m <= 0:
        return 0.0
    f_seg = fast_avg[-m:]
    s_seg = np.maximum(slow_avg[-m:], 1e-7)
    active = f_seg > 10.0 ** (-50.0 / 20.0)
    if not np.any(active):
        return 0.0
    ratio = f_seg[active] / s_seg[active]
    tr_rms = float(np.sqrt(np.mean((f_seg[active] * np.clip(ratio - 1.0, 0.0, 2.0)) ** 2) + 1e-12))
    tn_rms = float(np.sqrt(np.mean((s_seg[active] * np.clip(2.0 - ratio, 0.1, 1.5)) ** 2) + 1e-12))
    return round(_db(tr_rms) - _db(tn_rms), 2)


def _measure_5_bands_numpy(mono, sr, xovers):
    n = len(mono)
    ff = np.fft.rfftfreq(n, 1.0 / sr)
    F = np.fft.rfft(mono)
    x1, x2, x3, x4 = xovers
    edges = [(None, x1), (x1, x2), (x2, x3), (x3, x4), (x4, None)]
    out = []
    for lo, hi in edges:
        mask = np.ones_like(ff)
        if lo is not None:
            w = ff / max(1.0, float(lo))
            mask *= (w ** 4) / (1.0 + w ** 4)
        if hi is not None:
            w = ff / max(1.0, float(hi))
            mask *= 1.0 / (1.0 + w ** 4)
        band = np.fft.irfft(F * mask, n=n)
        out.append({"full_db": round(_active_rms_db(band), 2), "ts_db": _ts_ratio_db(band, sr)})
    return out


def _encode_audio_b64(mono, sr):
    """Encode mono/stereo excerpt compactly: AAC .m4a via afconvert/ffmpeg when available, else 16-bit PCM WAV."""
    sys.path.insert(0, HERE)
    import bench as B
    with tempfile.TemporaryDirectory() as td:
        wav_p = os.path.join(td, "trk.wav")
        pcm = np.clip(mono, -0.9999, 0.9999)
        raw = np.round(pcm * 32767.0).astype("<i2").tobytes()
        fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, sr, sr * 2, 2, 16)
        dat = struct.pack("<4sI", b"data", len(raw)) + raw
        riff = struct.pack("<4sI4s", b"RIFF", 4 + len(fmt) + len(dat), b"WAVE")
        open(wav_p, "wb").write(riff + fmt + dat)

        m4a_p = os.path.join(td, "trk.m4a")
        if sys.platform == "darwin" and shutil.which("afconvert"):
            r = subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "192000", wav_p, m4a_p], capture_output=True)
            if r.returncode == 0 and os.path.isfile(m4a_p) and os.path.getsize(m4a_p) > 64:
                return base64.b64encode(open(m4a_p, "rb").read()).decode("ascii")
        if shutil.which("ffmpeg"):
            r = subprocess.run(["ffmpeg", "-y", "-i", wav_p, "-c:a", "aac", "-b:a", "192k", m4a_p], capture_output=True)
            if r.returncode == 0 and os.path.isfile(m4a_p) and os.path.getsize(m4a_p) > 64:
                return base64.b64encode(open(m4a_p, "rb").read()).decode("ascii")
        return base64.b64encode(open(wav_p, "rb").read()).decode("ascii")


def _gain_matched_null_db(ref, cand):
    n = min(len(ref), len(cand))
    if n <= 0:
        return None
    r, c = ref[:n], cand[:n]
    r_rms = float(np.sqrt(np.mean(r * r)))
    c_rms = float(np.sqrt(np.mean(c * c)))
    if r_rms < 1e-8 or c_rms < 1e-8:
        return None
    c_m = c * (r_rms / c_rms)
    # Also invert-check max phase-aligned energy or direct diff after best integer lag +/- 64 smp
    diff_rms = float(np.sqrt(np.mean((c_m - r) ** 2)))
    return round(_db(diff_rms / max(r_rms, 1e-12)), 1)


def build_ab_payload_from_tracks(
    track_specs,
    xovers=None,
    level_match_db=-20.0,
    start_sec=0.0,
    max_seconds=15.0,
    precomputed_metrics=None,
    loops=None,
):
    """Build AB_DATA dict with embedded base64 audio, waveforms, 5-band metrics, and loop presets."""
    xovers = [float(x) for x in (xovers or (precomputed_metrics or {}).get("xovers_hz") or DEFAULT_XOVERS)]
    while len(xovers) < 4:
        xovers.append(DEFAULT_XOVERS[len(xovers)])
    xovers = xovers[:4]
    band_labels = (precomputed_metrics or {}).get("band_labels") or [
        f"Band 1 (0–{int(round(xovers[0]))} Hz)",
        f"Band 2 ({int(round(xovers[0]))}–{int(round(xovers[1]))} Hz)",
        f"Band 3 ({int(round(xovers[1]))}–{int(round(xovers[2]))} Hz)",
        f"Band 4 ({int(round(xovers[2]))}–{int(round(xovers[3]))} Hz)",
        f"Band 5 ({int(round(xovers[3]))} Hz+)",
    ]

    raw_audio = []
    target_sr = None
    for idx, ts in enumerate(track_specs):
        mono, sr = _read_audio_mono(ts["path"])
        if target_sr is None:
            target_sr = sr
        elif sr != target_sr and len(mono) > 1:
            t_old = np.linspace(0.0, 1.0, len(mono))
            t_new = np.linspace(0.0, 1.0, int(round(len(mono) * target_sr / float(sr))))
            mono = np.interp(t_new, t_old, mono)
        s0 = max(0, int(round(start_sec * target_sr)))
        s1 = int(round((start_sec + max_seconds) * target_sr)) if max_seconds and max_seconds > 0 else len(mono)
        mono = mono[s0:min(len(mono), s1)]
        if level_match_db is not None:
            mono = _norm_active_rms(mono, level_match_db)
        raw_audio.append((ts, mono))

    if not raw_audio:
        return {"xovers_hz": xovers, "band_labels": band_labels, "duration_s": 0.0, "loops": loops or [], "tracks": []}

    min_len = min(len(m) for _, m in raw_audio)
    duration_s = round(min_len / float(target_sr), 2)
    ref_mono = raw_audio[0][1][:min_len]
    ref_bands = None
    pre_tracks = (precomputed_metrics or {}).get("tracks") or []

    out_tracks = []
    for i, (ts, mono) in enumerate(raw_audio):
        sig = mono[:min_len]
        pre = pre_tracks[i] if i < len(pre_tracks) else None
        bands = (pre or {}).get("bands") or _measure_5_bands_numpy(sig, target_sr, xovers)
        if ref_bands is None:
            ref_bands = bands
        ts_rmse = (pre or {}).get("ts_rmse_vs_ref_db")
        if ts_rmse is None:
            ts_rmse = round(math.sqrt(sum((b["ts_db"] - r["ts_db"]) ** 2 for b, r in zip(bands, ref_bands)) / 5.0), 2)
        spec_rmse = (pre or {}).get("spec_rmse_vs_ref_db")
        if spec_rmse is None:
            spec_rmse = round(math.sqrt(sum((b["full_db"] - r["full_db"]) ** 2 for b, r in zip(bands, ref_bands)) / 5.0), 2)

        n_pts = 240
        blk = max(1, min_len // n_pts)
        wf = (pre or {}).get("waveform") or [
            round(float(np.max(np.abs(sig[k * blk:min(min_len, (k + 1) * blk)]))), 4)
            for k in range(n_pts) if k * blk < min_len
        ]
        ar = (pre or {}).get("active_rms_db")
        if ar is None:
            ar = round(_active_rms_db(sig), 2)
        pk = (pre or {}).get("peak_db")
        if pk is None:
            pk = round(_db(np.max(np.abs(sig))), 2)
        cr = (pre or {}).get("crest_db")
        if cr is None:
            cr = round(pk - ar, 2)
        null_db = None if i == 0 else _gain_matched_null_db(ref_mono, sig)
        slug = (pre or {}).get("slug") or f"track_{i + 1}"
        out_tracks.append({
            "slug": slug,
            "title": ts.get("title") or (pre or {}).get("title") or f"Track {i + 1}",
            "role": ts.get("role") or ("REFERENCE" if i == 0 else ("BEFORE" if i == 1 and len(raw_audio) >= 3 else "CANDIDATE")),
            "active_rms_db": ar,
            "peak_db": pk,
            "crest_db": cr,
            "ts_rmse_vs_ref_db": ts_rmse,
            "spec_rmse_vs_ref_db": spec_rmse,
            "null_vs_ref_db": null_db,
            "bands": bands,
            "waveform": wf,
            "audio_b64": _encode_audio_b64(sig, target_sr),
        })

    if not loops and duration_s > 0.5:
        half = round(duration_s * 0.5, 2)
        loops = [
            {"label": f"Full ({duration_s:g}s)", "start": 0.0, "end": duration_s},
            {"label": "Phrase 1", "start": 0.0, "end": half},
            {"label": "Phrase 2", "start": half, "end": duration_s},
        ]

    return {
        "xovers_hz": [round(x, 1) for x in xovers],
        "band_labels": band_labels,
        "duration_s": duration_s,
        "loops": loops or [],
        "tracks": out_tracks,
    }


def render_ab_player_html(ab_data, title="AIM Benchmark — A/B Match Listener", badge="AIM A/B", subtitle="", extra_sections_html=""):
    has_tracks = bool((ab_data or {}).get("tracks"))
    n_tracks = len((ab_data or {}).get("tracks") or [])
    sub_html = f"<div>{html.escape(subtitle)}</div>" if subtitle else ""
    ab_json = json.dumps(ab_data or {}, separators=(",", ":")).replace("</", "<\\/")
    return HTML_SHELL.format(
        page_title=html.escape(title),
        badge=html.escape(badge),
        title=html.escape(title),
        subtitle_html=sub_html,
        max_key=max(2, min(9, n_tracks)),
        ab_panel_html=AB_PANEL_HTML if has_tracks else "",
        extra_sections_html=extra_sections_html,
        ab_json=ab_json,
    )


def generate_ab_player(
    track_specs,
    out_html,
    title="AIM Benchmark — A/B Match Listener",
    badge="AIM A/B",
    subtitle="",
    xovers=None,
    level_match_db=-20.0,
    start_sec=0.0,
    max_seconds=15.0,
    metrics_path=None,
    loops=None,
    write_metrics=False,
):
    pre = json.load(open(metrics_path)) if metrics_path and os.path.exists(metrics_path) else None
    ab_data = build_ab_payload_from_tracks(
        track_specs,
        xovers=xovers,
        level_match_db=level_match_db,
        start_sec=start_sec,
        max_seconds=max_seconds,
        precomputed_metrics=pre,
        loops=loops,
    )
    os.makedirs(os.path.dirname(os.path.abspath(out_html)), exist_ok=True)
    open(out_html, "w").write(render_ab_player_html(ab_data, title=title, badge=badge, subtitle=subtitle))
    if write_metrics:
        m_out = os.path.join(os.path.dirname(os.path.abspath(out_html)), "ab_metrics.json")
        slim = {k: v for k, v in ab_data.items() if k != "tracks"}
        slim["tracks"] = [{k: v for k, v in t.items() if k != "audio_b64"} for t in ab_data["tracks"]]
        json.dump(slim, open(m_out, "w"), indent=2)
    return out_html, ab_data


def _collect_run_dir_tracks(run_dir):
    """Discover reference, candidate, and optional dry input WAVs inside an AIM Benchmark run directory."""
    tracks = []
    bench = os.path.join(run_dir, "bench.json")
    names = {}
    if os.path.exists(bench):
        names = (json.load(open(bench)).get("names") or {})
    ref_p = next((os.path.join(run_dir, p) for p in ("ref/music_t1.wav", "music_ref.wav") if os.path.exists(os.path.join(run_dir, p))), None)
    dry_p = next((os.path.join(run_dir, p) for p in ("stimuli/music.wav", "music_dry.wav") if os.path.exists(os.path.join(run_dir, p))), None)
    cand_p = next((os.path.join(run_dir, p) for p in ("cand/music_t1.wav", "music_cand.wav") if os.path.exists(os.path.join(run_dir, p))), None)
    if ref_p:
        tracks.append({"title": f"Ref: {names.get('ref', 'Reference')}", "path": ref_p, "role": "REFERENCE"})
    if dry_p and cand_p:
        tracks.append({"title": "Before: Dry Input", "path": dry_p, "role": "BEFORE"})
    if cand_p:
        tracks.append({"title": f"Cand: {names.get('cand', 'Candidate')}", "path": cand_p, "role": "CANDIDATE"})
    return tracks


def _parse_track_arg(s):
    if "=" in s:
        title, path = s.split("=", 1)
        return {"title": title.strip(), "path": path.strip()}
    return {"title": os.path.splitext(os.path.basename(s))[0], "path": s.strip()}


def _parse_loop_arg(s):
    if ":" in s:
        label, span = s.split(":", 1)
    else:
        label, span = s, s
    a, b = [float(x.strip()) for x in span.split(",", 1)]
    return {"label": label.strip(), "start": a, "end": b}


def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ab-player", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--track", action="append", default=[], help='Track spec "Label=/path/to/file.wav" (repeatable; Track 1 = Reference)')
    ap.add_argument("--dir", help="Optional AIM Benchmark run dir to auto-collect ref/cand/dry tracks")
    ap.add_argument("--out", required=True, help="Output HTML file path (e.g. ab_player.html)")
    ap.add_argument("--title", default="AIM Benchmark — A/B Match Listener")
    ap.add_argument("--badge", default="AIM A/B")
    ap.add_argument("--subtitle", default="")
    ap.add_argument("--metrics", help="Optional precomputed ab_metrics.json (e.g. SplitEQ band metrics)")
    ap.add_argument("--xovers", help="Comma-separated 4 crossover frequencies in Hz (e.g. 170,381,1920,8620)")
    ap.add_argument("--level-match", type=float, default=-20.0, help="Active RMS level match target in dBFS (default -20.0)")
    ap.add_argument("--no-level-match", action="store_true", help="Disable active RMS level matching")
    ap.add_argument("--start", type=float, default=0.0, help="Excerpt start offset in seconds (default 0.0)")
    ap.add_argument("--max-seconds", type=float, default=15.0, help="Max excerpt duration in seconds (default 15.0)")
    ap.add_argument("--loop", action="append", default=[], help='Custom Quick Loop preset "Name:start,end"')
    ap.add_argument("--write-metrics", action="store_true", help="Also write sibling ab_metrics.json without audio payload")
    a = ap.parse_args(argv)

    specs = [_parse_track_arg(t) for t in a.track]
    if a.dir and not specs:
        specs = _collect_run_dir_tracks(os.path.abspath(a.dir))
    if len(specs) < 1:
        raise SystemExit("Need at least one --track \"Label=wav\" (or --dir with music WAVs)")
    for s in specs:
        if not os.path.exists(s["path"]):
            raise SystemExit(f"Track audio not found: {s['path']}")

    xovers = [float(x.strip()) for x in a.xovers.split(",") if x.strip()] if a.xovers else None
    loops = [_parse_loop_arg(x) for x in a.loop] if a.loop else None
    lm = None if a.no_level_match else a.level_match
    out_p, ab = generate_ab_player(
        specs,
        a.out,
        title=a.title,
        badge=a.badge,
        subtitle=a.subtitle,
        xovers=xovers,
        level_match_db=lm,
        start_sec=a.start,
        max_seconds=a.max_seconds,
        metrics_path=a.metrics,
        loops=loops,
        write_metrics=a.write_metrics,
    )
    print(f"[ab-player] wrote {out_p} ({len(ab['tracks'])} tracks, {ab['duration_s']}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
