#!/usr/bin/env python3
"""AIM Benchmark 0.14.1 — Real-Audio & Sidechain Trigger-Locked Oscilloscope (`aim-bench scope`).

Produces:
  - scope.json       (metrics, alignment, trigger lock, pass/errors schema)
  - SCOPE.md         (human-readable comparison table)
  - scope-sheet.png  (2-panel crisp bipolar oscilloscope sheet + GR/delta trace)
  - scope.html       (100% offline interactive Canvas2D scope with 1/8..Full zoom & Web Audio)
"""
import argparse
import base64
import io
import json
import math
import os
import sys
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

VERSION = "0.14.3"
DEFAULT_KICK_WAV = os.path.join(HERE, "signals", "ref-kick-lonlioni-04.wav")
DEFAULT_KICK_LOOP_WAV = os.path.join(HERE, "signals", "ref-kick-lonlioni-04-120bpm.wav")

ZOOM_BEATS = {
    "1/8": 0.5,
    "1/4": 1.0,
    "1/2": 2.0,
    "1bar": 4.0,
    "1 bar": 4.0,
    "full": None,
}


def _db(v):
    return 20.0 * math.log10(max(float(abs(v)), 1e-12))


def _load_font(size):
    for p in (
        "/System/Library/Fonts/SFNSMono.ttf",
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Supplemental/Courier New.ttf",
    ):
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _is_device_spec(spec):
    if not spec:
        return False
    s = str(spec).strip()
    if s.startswith(("plugin:", "builtin:", "cmd:", "chain:", "hw:", "dir:")):
        return True
    low = s.lower()
    if low.endswith((".vst3", ".component", ".clap", ".au")):
        return True
    return False


def _read_audio_mono(path):
    import bench as B
    x, sr = B.read_wav(path)
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 2:
        mono = np.mean(x, axis=1)
    else:
        mono = x.reshape(-1)
    return mono, int(sr)


def _resample_linear(sig, sr_from, sr_to):
    if sr_from == sr_to or len(sig) == 0:
        return sig
    new_len = max(1, int(round(len(sig) * (float(sr_to) / float(sr_from)))))
    x_old = np.linspace(0.0, 1.0, len(sig), endpoint=False)
    x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
    return np.interp(x_new, x_old, sig)


def _render_if_device(spec, stim_path, out_wav, sr, sets=None, texts=None):
    import types
    import bench as B
    if not _is_device_spec(spec):
        if not os.path.isfile(spec):
            raise FileNotFoundError(f"Audio file or device not found: {spec}")
        return spec
    if spec.lower().endswith((".vst3", ".component")) and not spec.startswith("plugin:"):
        full_spec = "plugin:" + spec
    else:
        full_spec = spec
    dev_args = types.SimpleNamespace(cand_set=list(sets or []), cand_text=list(texts or []))
    dev = B.Device(full_spec, "cand", dev_args)
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    log_path = os.path.join(os.path.dirname(os.path.abspath(out_wav)), "scope-render.log")
    dev.render([(stim_path, out_wav)], sr, B.Log(log_path))
    return out_wav


def _align_ncc(ref, cand, max_lag_samples):
    """Active-window FFT NCC alignment returning (integer_lag, frac_lag, shifted_cand)."""
    n = min(len(ref), len(cand))
    if n < 32:
        return 0, 0.0, cand[:n].copy()
    r = ref[:n].astype(np.float64)
    c = cand[:n].astype(np.float64)
    max_lag = max(1, min(int(max_lag_samples), n // 2))
    nfft = 1 << int(math.ceil(math.log2(2 * n + 1)))
    R = np.fft.rfft(r, nfft)
    C = np.fft.rfft(c, nfft)
    xcorr = np.fft.irfft(C * np.conj(R), nfft)
    # Build lag vector [-max_lag .. +max_lag]
    lags = np.arange(-max_lag, max_lag + 1)
    vals = np.array([xcorr[l % nfft] for l in lags], dtype=np.float64)
    idx = int(np.argmax(vals))
    best_lag = int(lags[idx])
    frac = 0.0
    if 0 < idx < len(vals) - 1:
        y0, y1, y2 = vals[idx - 1], vals[idx], vals[idx + 1]
        denom = (y0 - 2.0 * y1 + y2)
        if abs(denom) > 1e-18:
            frac = float(np.clip(0.5 * (y0 - y2) / denom, -0.5, 0.5))
    # Shift candidate left by best_lag if cand is delayed relative to ref (best_lag > 0)
    shifted = np.zeros_like(c)
    if best_lag > 0:
        if best_lag < len(c):
            shifted[:len(c) - best_lag] = c[best_lag:]
    elif best_lag < 0:
        off = -best_lag
        if off < len(c):
            shifted[off:] = c[:len(c) - off]
    else:
        shifted[:] = c
    return best_lag, frac, shifted


def _bandpass_fft(sig, sr, f_lo=20.0, f_hi=120.0):
    if len(sig) < 16:
        return np.zeros_like(sig)
    nfft = 1 << int(math.ceil(math.log2(len(sig))))
    spec = np.fft.rfft(sig, nfft)
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    mask = ((freqs >= f_lo) & (freqs <= f_hi)).astype(np.float64)
    return np.fft.irfft(spec * mask, nfft)[:len(sig)]


def _trigger_lock(sig, sr, threshold_db=-18.0):
    """Find first rising onset transient / zero-crossing just before peak attack."""
    if len(sig) == 0:
        return 0
    peak = float(np.max(np.abs(sig)))
    if peak < 1e-8:
        return 0
    thr = peak * (10.0 ** (threshold_db / 20.0))
    hits = np.where(np.abs(sig) >= thr)[0]
    if len(hits) == 0:
        return 0
    onset = int(hits[0])
    # Walk back up to 5 ms to nearest zero-crossing for rock-solid cycle lock
    lookback = max(0, onset - int(0.005 * sr))
    for i in range(onset, lookback, -1):
        if sig[i - 1] <= 0.0 <= sig[i] or sig[i - 1] >= 0.0 >= sig[i]:
            return max(0, i - int(0.001 * sr))
    return max(0, onset - int(0.001 * sr))


def _envelope_ms_metrics(sig, sr):
    """Compute attack (10->90% peak) and decay (peak->-20 dB) in ms."""
    env = np.abs(sig)
    pk_idx = int(np.argmax(env)) if len(env) else 0
    pk = float(env[pk_idx]) if len(env) else 0.0
    if pk < 1e-8:
        return 0.0, 0.0
    # Attack: last point before pk_idx <= 0.1*pk, first point >= 0.9*pk
    lo_hits = np.where(env[:pk_idx + 1] <= 0.10 * pk)[0]
    hi_hits = np.where(env[:pk_idx + 1] >= 0.90 * pk)[0]
    if len(lo_hits) and len(hi_hits) and hi_hits[0] >= lo_hits[-1]:
        attack_ms = (float(hi_hits[0] - lo_hits[-1]) / sr) * 1000.0
    else:
        attack_ms = 0.0
    # Decay: first sample after pk_idx where peak-held envelope falls <= 0.1*pk (-20 dB)
    win = max(1, int(0.008 * sr))
    tail = env[pk_idx:]
    if len(tail) > win:
        c = np.convolve(tail ** 2, np.ones(win) / win, mode="same") ** 0.5
        fall = np.where(c <= 0.10 * pk)[0]
        decay_ms = (float(fall[0]) / sr) * 1000.0 if len(fall) else (float(len(tail)) / sr) * 1000.0
    else:
        decay_ms = (float(len(tail)) / sr) * 1000.0
    return round(attack_ms, 2), round(decay_ms, 2)


def _trace_metrics(sig, sr):
    if len(sig) == 0:
        return {
            "peak_db": -120.0, "rms_db": -120.0, "crest_db": 0.0, "dc_offset": 0.0,
            "clip_samples": 0, "attack_ms": 0.0, "decay_ms": 0.0, "sub_energy_db": -120.0,
        }
    pk = float(np.max(np.abs(sig)))
    rms = float(np.sqrt(np.mean(sig ** 2)))
    pk_db = _db(pk)
    rms_db = _db(rms)
    crest = pk_db - rms_db if rms > 1e-12 else 0.0
    dc = float(np.mean(sig))
    clips = int(np.sum(np.abs(sig) >= 0.9999))
    atk_ms, dec_ms = _envelope_ms_metrics(sig, sr)
    sub = _bandpass_fft(sig, sr, 20.0, 120.0)
    sub_rms = float(np.sqrt(np.mean(sub ** 2)))
    return {
        "peak_db": round(pk_db, 2),
        "rms_db": round(rms_db, 2),
        "crest_db": round(crest, 2),
        "dc_offset": round(dc, 6),
        "clip_samples": clips,
        "attack_ms": atk_ms,
        "decay_ms": dec_ms,
        "sub_energy_db": round(_db(sub_rms), 2),
    }


def _env_db_curve(sig, sr, win_ms=10.0):
    win = max(1, int(round(sr * win_ms / 1000.0)))
    if len(sig) < win:
        return np.full(len(sig), -120.0)
    kern = np.ones(win, dtype=np.float64) / float(win)
    rms = np.sqrt(np.maximum(np.convolve(sig ** 2, kern, mode="same"), 1e-24))
    return 20.0 * np.log10(np.maximum(rms, 1e-12))


def _wav_to_b64_int16(sig, sr, max_seconds=4.0):
    n = min(len(sig), int(round(sr * max_seconds)))
    if n <= 0:
        return ""
    clipped = np.clip(sig[:n], -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _downsample_envelope(sig, max_points=1200):
    """Return bipolar min/max pairs for fast crisp Canvas2D zoomed-out rendering."""
    n = len(sig)
    if n <= max_points:
        return [round(float(v), 5) for v in sig], None
    step = n / float(max_points)
    mins = []
    maxs = []
    for i in range(max_points):
        a = int(math.floor(i * step))
        b = min(n, max(a + 1, int(math.floor((i + 1) * step))))
        seg = sig[a:b]
        mins.append(round(float(np.min(seg)), 5))
        maxs.append(round(float(np.max(seg)), 5))
    return maxs, mins


def _draw_scope_sheet(out_png, sr, bpm, zoom_label, traces, gr_db, trig_idx, win_len, metrics):
    W, H = 1280, 680
    bg = (10, 14, 22)
    panel = (14, 20, 32)
    grid_col = (34, 48, 70)
    text_col = (224, 232, 245)
    dim_col = (132, 148, 174)
    im = Image.new("RGB", (W, H), bg)
    dr = ImageDraw.Draw(im)

    ft_title = _load_font(16)
    ft_sm = _load_font(12)

    dr.text((24, 16), f"AIM Benchmark {VERSION} — Trigger-Locked Bipolar Oscilloscope ({zoom_label} @ {bpm:g} BPM, {sr} Hz)", fill=text_col, font=ft_title)
    comp = metrics.get("comparison", {})
    sub_line = (
        f"Lag: {comp.get('lag_samples', 0)} smp ({comp.get('lag_ms', 0.0):+.2f} ms)  |  "
        f"Null: {comp.get('null_db', -120.0):.1f} dB  |  "
        f"GR Peak: {comp.get('gr_peak_db', 0.0):.2f} dB  |  "
        f"Sub Phase Corr: {comp.get('sub_phase_corr', 1.0):.3f}"
    )
    dr.text((24, 40), sub_line, fill=dim_col, font=ft_sm)

    # Panel 1: Bipolar waveform overlay
    p1 = (24, 72, W - 24, 440)
    dr.rounded_rectangle(p1, radius=8, fill=panel, outline=(46, 62, 88), width=1)
    x0, y0, x1, y1 = p1[0] + 54, p1[1] + 28, p1[2] - 20, p1[3] - 26
    pw, ph = x1 - x0, y1 - y0
    mid_y = y0 + ph / 2.0

    # Grid (amplitude + beat subdivisions)
    for g_val, g_lbl in ((1.0, "+1.0"), (0.5, "+0.5"), (0.0, "0.0"), (-0.5, "-0.5"), (-1.0, "-1.0")):
        yy = mid_y - g_val * (ph * 0.44)
        col = (72, 92, 122) if g_val == 0.0 else grid_col
        dr.line([(x0, yy), (x1, yy)], fill=col, width=1)
        dr.text((p1[0] + 10, yy - 6), g_lbl, fill=dim_col, font=ft_sm)

    win_ms = (win_len / float(sr)) * 1000.0
    for i in range(9):
        xx = x0 + (pw * i) / 8.0
        dr.line([(xx, y0), (xx, y1)], fill=grid_col, width=1)
        t_lbl = f"{(win_ms * i) / 8.0:.0f} ms"
        dr.text((xx - 16, y1 + 6), t_lbl, fill=dim_col, font=ft_sm)

    colors = {
        "dry": (132, 152, 180),
        "ref": (76, 198, 255),
        "cand": (255, 196, 86),
        "sidechain": (255, 112, 166),
    }

    lx = x0
    for name in ("dry", "ref", "cand", "sidechain"):
        if name not in traces or traces[name] is None:
            continue
        arr = traces[name][trig_idx:trig_idx + win_len]
        if len(arr) < 2:
            continue
        col = colors.get(name, (200, 220, 255))
        dr.rectangle([lx, p1[1] + 9, lx + 12, p1[1] + 19], fill=col)
        dr.text((lx + 17, p1[1] + 7), name.upper(), fill=text_col, font=ft_sm)
        lx += 110

        pts = []
        if len(arr) <= pw * 2:
            for i in range(len(arr)):
                px = x0 + (i / max(1, len(arr) - 1)) * pw
                py = mid_y - float(np.clip(arr[i], -1.1, 1.1)) * (ph * 0.44)
                pts.append((px, py))
            dr.line(pts, fill=col, width=2 if name in ("ref", "cand") else 1)
        else:
            for px_i in range(pw):
                a = int((px_i / float(pw)) * len(arr))
                b = min(len(arr), max(a + 1, int(((px_i + 1) / float(pw)) * len(arr))))
                seg = arr[a:b]
                ya = mid_y - float(np.clip(np.max(seg), -1.1, 1.1)) * (ph * 0.44)
                yb = mid_y - float(np.clip(np.min(seg), -1.1, 1.1)) * (ph * 0.44)
                dr.line([(x0 + px_i, ya), (x0 + px_i, yb)], fill=col, width=1)

        # Clip markers
        clips = np.where(np.abs(arr) >= 0.9999)[0]
        if len(clips):
            step = max(1, len(clips) // 20)
            for ci in clips[::step]:
                cx = x0 + (ci / max(1, len(arr) - 1)) * pw
                dr.ellipse([cx - 3, y0 + 2, cx + 3, y0 + 8], fill=(248, 92, 92))

    # Panel 2: Delta / GR envelope trace
    p2 = (24, 460, W - 24, H - 22)
    dr.rounded_rectangle(p2, radius=8, fill=panel, outline=(46, 62, 88), width=1)
    dx0, dy0, dx1, dy1 = p2[0] + 54, p2[1] + 28, p2[2] - 20, p2[3] - 24
    dw, dh = dx1 - dx0, dy1 - dy0
    dr.text((dx0, p2[1] + 7), "ENVELOPE DELTA / GR (cand - base, dB)", fill=dim_col, font=ft_sm)

    gr_seg = gr_db[trig_idx:trig_idx + win_len] if gr_db is not None else np.zeros(win_len)
    gmin = min(-12.0, float(np.min(gr_seg)) - 1.0) if len(gr_seg) else -12.0
    gmax = max(6.0, float(np.max(gr_seg)) + 1.0) if len(gr_seg) else 6.0
    rng = max(1.0, gmax - gmin)
    for gv in (0.0, -6.0, -12.0, 6.0):
        if gmin <= gv <= gmax:
            yy = dy1 - ((gv - gmin) / rng) * dh
            col = (90, 112, 145) if gv == 0.0 else grid_col
            dr.line([(dx0, yy), (dx1, yy)], fill=col, width=1)
            dr.text((p2[0] + 10, yy - 6), f"{gv:+.0f}dB", fill=dim_col, font=ft_sm)

    if len(gr_seg) >= 2:
        y_zero = dy1 - ((0.0 - gmin) / rng) * dh
        gpts = []
        for px_i in range(dw):
            idx = min(len(gr_seg) - 1, int((px_i / float(dw)) * len(gr_seg)))
            gy = dy1 - ((float(gr_seg[idx]) - gmin) / rng) * dh
            gpts.append((dx0 + px_i, gy))
        if len(gpts) >= 2:
            dr.line(gpts, fill=(255, 112, 128), width=2)
            # Subtle fill toward 0 dB
            for i in range(0, len(gpts), 3):
                px_x, py_y = gpts[i]
                if py_y > y_zero:
                    dr.line([(px_x, y_zero), (px_x, py_y)], fill=(120, 42, 58), width=1)

    im.save(out_png)


def _write_scope_html(out_html, sr, bpm, trig_idx, traces, gr_db, metrics, audio_b64):
    # Pre-slice compact JSON arrays for instant offline zooming (up to 2 bars or full <= 4s)
    max_s = min(len(next(iter(traces.values()))), int(sr * 4.0))
    payload = {
        "version": VERSION,
        "sr": sr,
        "bpm": bpm,
        "trig_idx": int(trig_idx),
        "total_samples": int(max_s),
        "metrics": metrics,
        "traces": {},
        "gr_db": [],
        "audio": audio_b64,
    }
    # Store raw samples if <= 48000 (1 s), else high-res downsample to 16000 for crisp HTML zoom
    raw_cap = 16000
    stride = 1 if max_s <= raw_cap else int(math.ceil(max_s / float(raw_cap)))
    payload["stride"] = stride
    for k, arr in traces.items():
        if arr is None:
            continue
        seg = arr[:max_s:stride]
        payload["traces"][k] = [round(float(v), 5) for v in seg]
    if gr_db is not None:
        payload["gr_db"] = [round(float(v), 2) for v in gr_db[:max_s:stride]]

    data_json = json.dumps(payload, separators=(",", ":"))
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>AIM Benchmark {VERSION} — Oscilloscope</title>
<style>
  :root {{ --bg:#0a0e16; --panel:#101725; --line:#26344b; --text:#e4ecf8; --dim:#8ea0bd; --ref:#4cc6ff; --cand:#ffc456; --dry:#8498b4; --sc:#ff70a6; --gr:#ff7080; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:20px; background:var(--bg); color:var(--text); font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",sans-serif; }}
  .wrap {{ max-width:1280px; margin:0 auto; }}
  .hdr {{ display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; margin-bottom:14px; }}
  h1 {{ margin:0; font-size:18px; letter-spacing:.02em; }}
  .sub {{ color:var(--dim); font-size:12.5px; margin-top:4px; }}
  .bar {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:12px; }}
  .btn {{ background:#162033; color:var(--text); border:1px solid #30425f; border-radius:7px; padding:6px 12px; font-size:12px; font-weight:600; cursor:pointer; }}
  .btn.active {{ background:#22385c; border-color:var(--ref); color:#fff; }}
  .toggle {{ display:inline-flex; align-items:center; gap:6px; padding:5px 10px; border-radius:999px; border:1px solid var(--line); background:var(--panel); font-size:12px; cursor:pointer; }}
  .sw {{ width:10px; height:10px; border-radius:2px; display:inline-block; }}
  .card {{ background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:12px; margin-bottom:14px; }}
  canvas {{ width:100%; display:block; border-radius:6px; background:#0c121e; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th, td {{ padding:7px 10px; border-bottom:1px solid var(--line); text-align:right; }}
  th:first-child, td:first-child {{ text-align:left; }}
  th {{ color:var(--dim); font-size:11px; text-transform:uppercase; letter-spacing:.05em; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr">
    <div>
      <h1>AIM Benchmark {VERSION} — Real-Audio Bipolar Oscilloscope</h1>
      <div class="sub" id="meta-line"></div>
    </div>
    <div id="hover-readout" class="sub" style="font-family:ui-monospace,monospace;">Hover scope for time / amplitude</div>
  </div>
  <div class="bar">
    <span class="sub" style="margin-right:4px;">ZOOM:</span>
    <button class="btn" data-z="1/8" onclick="setZoom('1/8')">1/8</button>
    <button class="btn active" data-z="1/4" onclick="setZoom('1/4')">1/4</button>
    <button class="btn" data-z="1/2" onclick="setZoom('1/2')">1/2</button>
    <button class="btn" data-z="1bar" onclick="setZoom('1bar')">1 Bar</button>
    <button class="btn" data-z="full" onclick="setZoom('full')">Full</button>
    <span style="width:16px"></span>
    <div id="toggles" style="display:flex;gap:6px;flex-wrap:wrap;"></div>
    <span style="flex:1"></span>
    <div id="play-btns" style="display:flex;gap:6px;flex-wrap:wrap;"></div>
  </div>
  <div class="card">
    <canvas id="scope-cv" height="320"></canvas>
  </div>
  <div class="card">
    <div class="sub" style="margin-bottom:6px;font-weight:600;">ENVELOPE DELTA / GR (dB)</div>
    <canvas id="gr-cv" height="150"></canvas>
  </div>
  <div class="card">
    <table><thead><tr><th>Trace</th><th>Peak (dBFS)</th><th>RMS (dBFS)</th><th>Crest (dB)</th><th>Attack (ms)</th><th>Decay (ms)</th><th>Sub 20-120Hz (dB)</th><th>DC</th><th>Clips</th></tr></thead><tbody id="mt-body"></tbody></table>
  </div>
</div>
<script>
const D = {data_json};
const COLORS = {{ dry:'#8498b4', ref:'#4cc6ff', cand:'#ffc456', sidechain:'#ff70a6' }};
const VIS = {{}};
let curZoom = '1/4';
let audioCtx = null;
Object.keys(D.traces).forEach(k => VIS[k] = true);

const cmp = D.metrics.comparison || {{}};
document.getElementById('meta-line').textContent =
  `Tempo ${{D.bpm}} BPM · SR ${{D.sr}} Hz · Lag ${{cmp.lag_samples ?? 0}} smp (${{(cmp.lag_ms ?? 0).toFixed(2)}} ms) · Null ${{(cmp.null_db ?? -120).toFixed(1)}} dB · GR Peak ${{(cmp.gr_peak_db ?? 0).toFixed(2)}} dB · Sub Phase Corr ${{(cmp.sub_phase_corr ?? 1).toFixed(3)}}`;

const tDiv = document.getElementById('toggles');
Object.keys(D.traces).forEach(k => {{
  const el = document.createElement('label');
  el.className = 'toggle';
  el.innerHTML = `<input type="checkbox" checked onchange="VIS['${{k}}']=this.checked;draw()" /><span class="sw" style="background:${{COLORS[k]}}"></span>${{k.toUpperCase()}}`;
  tDiv.appendChild(el);
}});

const pDiv = document.getElementById('play-btns');
Object.keys(D.audio || {{}}).forEach(k => {{
  if (!D.audio[k]) return;
  const b = document.createElement('button');
  b.className = 'btn';
  b.textContent = 'Play ' + k.toUpperCase();
  b.onclick = () => playB64(D.audio[k]);
  pDiv.appendChild(b);
}});

async function playB64(b64) {{
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  const bin = atob(b64);
  const buf = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
  const ab = await audioCtx.decodeAudioData(buf.buffer.slice(0));
  const src = audioCtx.createBufferSource();
  src.buffer = ab; src.connect(audioCtx.destination); src.start();
}}

const tbody = document.getElementById('mt-body');
Object.keys(D.metrics.traces || {{}}).forEach(k => {{
  const m = D.metrics.traces[k];
  tbody.innerHTML += `<tr><td><strong style="color:${{COLORS[k]}}">${{k.toUpperCase()}}</strong></td><td>${{m.peak_db.toFixed(2)}}</td><td>${{m.rms_db.toFixed(2)}}</td><td>${{m.crest_db.toFixed(2)}}</td><td>${{m.attack_ms.toFixed(2)}}</td><td>${{m.decay_ms.toFixed(2)}}</td><td>${{m.sub_energy_db.toFixed(2)}}</td><td>${{m.dc_offset.toFixed(5)}}</td><td>${{m.clip_samples}}</td></tr>`;
}});

function zoomWindow() {{
  const beats = {{ '1/8':0.5, '1/4':1.0, '1/2':2.0, '1bar':4.0, 'full':null }}[curZoom];
  if (!beats) return [0, Math.floor(D.total_samples / D.stride)];
  const smp = Math.floor((60.0 / D.bpm) * beats * D.sr);
  const start = Math.floor(D.trig_idx / D.stride);
  const len = Math.max(8, Math.floor(smp / D.stride));
  return [start, Math.min(len, Math.max(8, Math.floor(D.total_samples / D.stride) - start))];
}}

function setZoom(z) {{
  curZoom = z;
  document.querySelectorAll('[data-z]').forEach(b => b.classList.toggle('active', b.dataset.z === z));
  draw();
}}

function draw() {{
  const cv = document.getElementById('scope-cv');
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth || 1000, H = 320;
  cv.width = W * dpr; cv.height = H * dpr;
  const ctx = cv.getContext('2d'); ctx.scale(dpr, dpr);
  ctx.fillStyle = '#0c121e'; ctx.fillRect(0, 0, W, H);
  const [s0, nPts] = zoomWindow();
  const mid = H / 2, amp = H * 0.43;

  ctx.strokeStyle = '#1f2d42'; ctx.lineWidth = 1;
  [-1, -0.5, 0, 0.5, 1].forEach(g => {{
    const y = mid - g * amp;
    ctx.beginPath(); ctx.strokeStyle = g === 0 ? '#496082' : '#1f2d42';
    ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
  }});
  for (let i = 1; i < 8; i++) {{
    const x = (W * i) / 8;
    ctx.beginPath(); ctx.strokeStyle = '#1a2638'; ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke();
  }}

  Object.keys(D.traces).forEach(k => {{
    if (!VIS[k]) return;
    const arr = D.traces[k];
    ctx.beginPath(); ctx.strokeStyle = COLORS[k]; ctx.lineWidth = (k === 'ref' || k === 'cand') ? 2 : 1.25;
    for (let i = 0; i < nPts; i++) {{
      const v = arr[Math.min(arr.length - 1, s0 + i)] || 0;
      const x = (i / Math.max(1, nPts - 1)) * W;
      const y = mid - Math.max(-1.1, Math.min(1.1, v)) * amp;
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }}
    ctx.stroke();
  }});

  // GR canvas
  const gcv = document.getElementById('gr-cv');
  const gH = 150; gcv.width = W * dpr; gcv.height = gH * dpr;
  const gx = gcv.getContext('2d'); gx.scale(dpr, dpr);
  gx.fillStyle = '#0c121e'; gx.fillRect(0, 0, W, gH);
  const gr = D.gr_db || [];
  const gmin = -12, gmax = 6, rng = gmax - gmin;
  [6, 0, -6, -12].forEach(gv => {{
    const y = gH - ((gv - gmin) / rng) * gH;
    gx.beginPath(); gx.strokeStyle = gv === 0 ? '#496082' : '#1f2d42';
    gx.moveTo(0, y); gx.lineTo(W, y); gx.stroke();
    gx.fillStyle = '#8ea0bd'; gx.font = '11px monospace'; gx.fillText((gv > 0 ? '+' : '') + gv + 'dB', 6, y - 3);
  }});
  if (gr.length) {{
    gx.beginPath(); gx.strokeStyle = '#ff7080'; gx.lineWidth = 2;
    for (let i = 0; i < nPts; i++) {{
      const gv = gr[Math.min(gr.length - 1, s0 + i)] || 0;
      const x = (i / Math.max(1, nPts - 1)) * W;
      const y = gH - ((Math.max(gmin, Math.min(gmax, gv)) - gmin) / rng) * gH;
      if (i === 0) gx.moveTo(x, y); else gx.lineTo(x, y);
    }}
    gx.stroke();
  }}
}}

document.getElementById('scope-cv').addEventListener('mousemove', e => {{
  const rect = e.target.getBoundingClientRect();
  const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
  const [s0, nPts] = zoomWindow();
  const idx = Math.floor(s0 + frac * nPts);
  const ms = ((idx * D.stride) / D.sr) * 1000;
  const parts = [`t=${{ms.toFixed(1)}} ms`];
  Object.keys(D.traces).forEach(k => {{
    if (VIS[k]) parts.push(`${{k}}=${{(D.traces[k][Math.min(D.traces[k].length - 1, idx)] ?? 0).toFixed(3)}}`);
  }});
  document.getElementById('hover-readout').textContent = parts.join('  |  ');
}});

window.addEventListener('resize', draw);
draw();
</script>
</body>
</html>"""
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(html)


def run_scope(
    out_dir,
    wav=None,
    ref=None,
    cand=None,
    sidechain=None,
    bpm=120.0,
    zoom="1/4",
    align=True,
    rate=None,
    ref_sets=None,
    cand_sets=None,
    ref_texts=None,
    cand_texts=None,
):
    os.makedirs(out_dir, exist_ok=True)
    zoom_key = str(zoom or "1/4").strip().lower()
    if zoom_key not in ZOOM_BEATS:
        zoom_key = "1/4"

    # Choose default real kick stimulus if no --wav / --ref given
    if wav:
        dry_path = wav
    elif zoom_key in ("1bar", "1 bar") and os.path.isfile(DEFAULT_KICK_LOOP_WAV):
        dry_path = DEFAULT_KICK_LOOP_WAV
    else:
        dry_path = DEFAULT_KICK_WAV

    if not os.path.isfile(dry_path):
        raise FileNotFoundError(f"Stimulus WAV not found: {dry_path}")

    dry_sig, dry_sr = _read_audio_mono(dry_path)
    sr = int(rate or dry_sr)
    if dry_sr != sr:
        dry_sig = _resample_linear(dry_sig, dry_sr, sr)

    traces = {"dry": dry_sig}
    if ref:
        ref_path = _render_if_device(ref, dry_path, os.path.join(out_dir, "scope_ref.wav"), sr, ref_sets, ref_texts)
        rsig, rsr = _read_audio_mono(ref_path)
        traces["ref"] = _resample_linear(rsig, rsr, sr) if rsr != sr else rsig
    if cand:
        cand_path = _render_if_device(cand, dry_path, os.path.join(out_dir, "scope_cand.wav"), sr, cand_sets, cand_texts)
        csig, csr = _read_audio_mono(cand_path)
        traces["cand"] = _resample_linear(csig, csr, sr) if csr != sr else csig
    if sidechain:
        if not os.path.isfile(sidechain):
            raise FileNotFoundError(f"Sidechain WAV not found: {sidechain}")
        scsig, scsr = _read_audio_mono(sidechain)
        traces["sidechain"] = _resample_linear(scsig, scsr, sr) if scsr != sr else scsig

    # Match length to shortest primary trace
    max_len = min(len(v) for k, v in traces.items() if k != "sidechain")
    if max_len < 16:
        raise ValueError("Audio trace is too short for oscilloscope analysis.")
    for k in list(traces.keys()):
        if len(traces[k]) < max_len:
            pad = np.zeros(max_len, dtype=np.float64)
            pad[:len(traces[k])] = traces[k]
            traces[k] = pad
        else:
            traces[k] = traces[k][:max_len]

    base_name = "ref" if "ref" in traces else "dry"
    comp_name = "cand" if "cand" in traces else ("ref" if "ref" in traces else None)
    lag_smp = 0
    lag_frac = 0.0
    if comp_name and align:
        lag_smp, lag_frac, shifted = _align_ncc(traces[base_name], traces[comp_name], int(0.150 * sr))
        traces[comp_name] = shifted

    # Trigger lock on sidechain if present, else base trace
    trig_src = traces["sidechain"] if "sidechain" in traces else traces[base_name]
    trig_idx = _trigger_lock(trig_src, sr)

    beats = ZOOM_BEATS[zoom_key]
    if beats is None:
        trig_idx = 0
        win_len = max_len
    else:
        win_len = min(max_len - trig_idx, max(64, int(round((60.0 / float(bpm)) * beats * sr))))

    trace_metrics = {k: _trace_metrics(v, sr) for k, v in traces.items()}
    comparison = {"lag_samples": int(lag_smp), "lag_ms": round(((lag_smp + lag_frac) / sr) * 1000.0, 3), "null_db": -120.0, "gr_peak_db": 0.0, "crest_delta_db": 0.0, "sub_phase_corr": 1.0}
    gr_db = np.zeros(max_len, dtype=np.float64)
    if comp_name:
        base_sig = traces[base_name]
        cmp_sig = traces[comp_name]
        diff = cmp_sig - base_sig
        base_rms = float(np.sqrt(np.mean(base_sig ** 2)))
        diff_rms = float(np.sqrt(np.mean(diff ** 2)))
        comparison["null_db"] = round(_db(diff_rms) - _db(base_rms), 2) if base_rms > 1e-12 else -120.0
        comparison["crest_delta_db"] = round(trace_metrics[comp_name]["crest_db"] - trace_metrics[base_name]["crest_db"], 2)
        env_b = _env_db_curve(base_sig, sr)
        env_c = _env_db_curve(cmp_sig, sr)
        active = env_b > (float(np.max(env_b)) - 30.0)
        gr_db = np.where(active, env_c - env_b, 0.0)
        comparison["gr_peak_db"] = round(float(np.min(gr_db[active])), 2) if np.any(active) else 0.0
        sub_b = _bandpass_fft(base_sig, sr, 20.0, 120.0)
        sub_c = _bandpass_fft(cmp_sig, sr, 20.0, 120.0)
        denom = float(np.linalg.norm(sub_b) * np.linalg.norm(sub_c))
        comparison["sub_phase_corr"] = round(float(np.dot(sub_b, sub_c) / denom), 4) if denom > 1e-12 else 1.0

    metrics = {
        "base_trace": base_name,
        "compare_trace": comp_name,
        "trigger_sample": int(trig_idx),
        "trigger_ms": round((trig_idx / float(sr)) * 1000.0, 2),
        "window_samples": int(win_len),
        "window_ms": round((win_len / float(sr)) * 1000.0, 2),
        "traces": trace_metrics,
        "comparison": comparison,
    }

    png_path = os.path.join(out_dir, "scope-sheet.png")
    html_path = os.path.join(out_dir, "scope.html")
    md_path = os.path.join(out_dir, "SCOPE.md")
    json_path = os.path.join(out_dir, "scope.json")

    _draw_scope_sheet(png_path, sr, bpm, zoom_key, traces, gr_db, trig_idx, win_len, metrics)
    audio_b64 = {k: _wav_to_b64_int16(v, sr) for k, v in traces.items()}
    _write_scope_html(html_path, sr, bpm, trig_idx, traces, gr_db, metrics, audio_b64)

    res = {
        "bench": VERSION,
        "check": "scope",
        "pass": True,
        "errors": 0,
        "warnings": 0,
        "rate": sr,
        "bpm": float(bpm),
        "zoom": zoom_key,
        "aligned": bool(align and comp_name),
        "sidechain": bool(sidechain),
        "stimulus": os.path.basename(dry_path),
        "metrics": metrics,
        "artifacts": {
            "json": json_path,
            "md": md_path,
            "png": png_path,
            "html": html_path,
        },
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2)

    md = [
        f"# AIM Benchmark {VERSION} — Real-Audio Oscilloscope (`scope`)",
        f"- Stimulus: `{dry_path}` ({sr} Hz, {bpm:g} BPM, zoom `{zoom_key}`)",
        f"- Trigger lock: sample `{trig_idx}` (`{metrics['trigger_ms']:.2f} ms`), window `{metrics['window_ms']:.2f} ms`",
        f"- Aligned lag: `{comparison['lag_samples']} smp` (`{comparison['lag_ms']:+.3f} ms`) | Null: `{comparison['null_db']:.2f} dB` | GR Peak: `{comparison['gr_peak_db']:.2f} dB` | Sub Phase Corr: `{comparison['sub_phase_corr']:.4f}`",
        "",
        "| Trace | Peak (dBFS) | RMS (dBFS) | Crest (dB) | Attack (ms) | Decay (ms) | Sub 20–120 Hz (dB) | DC | Clips |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, m in trace_metrics.items():
        md.append(
            f"| {name.upper()} | {m['peak_db']:.2f} | {m['rms_db']:.2f} | {m['crest_db']:.2f} | "
            f"{m['attack_ms']:.2f} | {m['decay_ms']:.2f} | {m['sub_energy_db']:.2f} | {m['dc_offset']:.6f} | {m['clip_samples']} |"
        )
    md.append("")
    md.append(f"- PNG sheet: `{png_path}`")
    md.append(f"- Offline HTML scope: `{html_path}`")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aim-bench scope", description="Real-audio & sidechain trigger-locked bipolar oscilloscope.")
    ap.add_argument("--out", required=True, help="Output directory")
    ap.add_argument("--wav", "--dry", dest="wav", default=None, help="Dry/stimulus WAV path (defaults to ref-kick-lonlioni-04.wav)")
    ap.add_argument("--ref", default=None, help="Reference WAV path or device spec")
    ap.add_argument("--cand", default=None, help="Candidate WAV path or device spec")
    ap.add_argument("--sidechain", default=None, help="Optional sidechain WAV path")
    ap.add_argument("--bpm", type=float, default=120.0)
    ap.add_argument("--zoom", default="1/4", choices=["1/8", "1/4", "1/2", "1bar", "full"])
    ap.add_argument("--no-align", action="store_true")
    ap.add_argument("--rate", type=int, default=None)
    ap.add_argument("--ref-set", action="append", default=[])
    ap.add_argument("--cand-set", action="append", default=[])
    ap.add_argument("--ref-text", action="append", default=[])
    ap.add_argument("--cand-text", action="append", default=[])
    a = ap.parse_args(argv)
    res = run_scope(
        out_dir=a.out,
        wav=a.wav,
        ref=a.ref,
        cand=a.cand,
        sidechain=a.sidechain,
        bpm=a.bpm,
        zoom=a.zoom,
        align=not a.no_align,
        rate=a.rate,
        ref_sets=a.ref_set,
        cand_sets=a.cand_set,
        ref_texts=a.ref_text,
        cand_texts=a.cand_text,
    )
    cmp = res["metrics"]["comparison"]
    print(f"SCOPE PASS -> {a.out} (lag={cmp['lag_samples']} smp, null={cmp['null_db']:.1f} dB, gr_peak={cmp['gr_peak_db']:.2f} dB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
