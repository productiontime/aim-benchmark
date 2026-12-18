#!/usr/bin/env python3
"""AIM Benchmark 0.12.0 - Standalone Plugin Doctor Auditor & Limiter Stress Bench.

Measures a single plugin (or builtin/chain device) with Plugin Doctor-equivalent stimuli:
  - Open-state unity gain across -60..-1 dBFS sines, white noise, and -60 dBFS impulse trains
  - Linear magnitude flatness (30 Hz..18 kHz) from -20 dBFS impulse
  - Harmonic spectrum (H2..H7, THD%) and self-noise / DC offset
  - Input-trim vs Auto-Gain lock check & macOS User Default drift detection
  - Per-module zero-knob Toggle-ON check (--probe-modules)
  - Limiter saturation / SMPTE IMD / 4x true-peak / drum-bus stress bench (`limiter-stress`)
"""
import argparse
import json
import math
import os
import re
import subprocess
import tempfile
import time
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
BENCHHOST = os.path.join(HERE, "bin", "BenchHost.exe" if os.name == "nt" else "BenchHost")
DEFAULT_FREQS = [30, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 16000, 18000]
SINE_LEVELS = [-60, -40, -18, -12, -6, -1]

# Module-probe exclusion patterns: sub-band / per-node / helper switches that are not standalone sections
_SKIP_MODULE_RX = re.compile(
    r"(?:band\s*\d+|dyn\s*eq\s*(?:low|mid|high|up|pres|air)|sc\s*eq|\bb[1-8]\b|"
    r"range\s*\d+|eq\s*\d+|low\s*shelf|high\s*shelf|\blow\s+in\b|\bmid\s+in\b|\bhigh\s+in\b|"
    r"voice\s*\d+|lfo\s|move\s*b\s*(?:manual|trigger|blend)|kick\s*build|"
    r"auto\s*gain|autogain|auto[- ]?output|auto\s*threshold|auto\s*release|auto\s*makeup|"
    r"unity|preserve|mono\s*safe|true\s*peak|oversampl|lookahead|bypass|listen|solo|mute|"
    r"link|hold|reset|freeze|snap|delta|sc\s*monitor|io\s*link|20\s*khz\s*trim|"
    r"enabled\s*$|\ball\s+(?:comp|exp|gate)|(?:even|odd)\s+band|1:1|smart|mirror|"
    r"filter|phase\s*recovery|mono\s*spread|center\s*gravity|depth\s*enabled|width\s*enabled|"
    r"damp|forward|floor|x-former|arc|de-click|stereo)",
    re.I,
)
_COMP_OR_EQ_DYNAMICS_RX = re.compile(r"(?:comp|limit|gate|exp|ott|squash|stressor|varimu|vari-mu|glue|cleanup)", re.I)


def _bench():
    import bench as B
    return B


def _normalize_device_spec(spec):
    if ":" in spec and spec.split(":", 1)[0] in ("plugin", "builtin", "hw", "cmd", "dir", "chain"):
        return spec
    if spec.rstrip("/").endswith((".vst3", ".component")):
        return "plugin:" + spec
    return spec


def _db(v):
    return float(20.0 * np.log10(max(float(v), 1e-12)))


def _goertzel_spectrum(x, base_freq, n_harm=7, sr=48000):
    N = len(x)
    w = 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(N) / max(1, N - 1))
    xw = x * w
    w_sum = float(np.sum(w))
    t = np.arange(N, dtype=np.float64) / float(sr)
    peaks_db = []
    for k in range(1, n_harm + 1):
        fk = base_freq * k
        if fk >= 0.49 * sr:
            peaks_db.append(None)
            continue
        ang = 2.0 * np.pi * fk * t
        re = float(np.sum(xw * np.cos(ang)))
        im = -float(np.sum(xw * np.sin(ang)))
        amp = 2.0 * math.hypot(re, im) / max(w_sum, 1e-12)
        peaks_db.append(_db(amp))
    return peaks_db


def _dft_freqs_db(x, in_amp, freqs, sr=48000):
    n = np.arange(len(x), dtype=np.float64) / float(sr)
    out = []
    for f in freqs:
        if f >= 0.49 * sr:
            out.append(None)
            continue
        ang = 2.0 * np.pi * float(f) * n
        re = float(np.sum(x * np.cos(ang)))
        im = -float(np.sum(x * np.sin(ang)))
        out.append(_db(math.hypot(re, im) / max(in_amp, 1e-12)))
    return out


def _detect_local_user_defaults(plugin_path):
    name = os.path.basename(plugin_path.rstrip("/")).lower()
    found = []
    candidates = []
    if "master bus sauce" in name or "mbs" in name:
        candidates.append(os.path.expanduser("~/Library/Sauce/MBS/User Default.saucepreset"))
    if "clipshaper plus" in name:
        candidates.append(os.path.expanduser("~/Library/Application Support/Dane Audio/ClipShaper Plus Default.csplus"))
    for pat_dir in [
        os.path.expanduser("~/Library/Application Support/Dane Audio"),
        os.path.expanduser("~/Library/Sauce"),
    ]:
        if os.path.isdir(pat_dir):
            for fn in os.listdir(pat_dir):
                if "default" in fn.lower() and not fn.startswith("."):
                    fp = os.path.join(pat_dir, fn)
                    if os.path.isfile(fp):
                        stem = os.path.splitext(fn)[0].lower()
                        toks = [t for t in re.split(r"[^a-z0-9]+", name) if len(t) >= 3]
                        if any(t in stem for t in toks) or ("mbs" in pat_dir.lower() and "mbs" in name):
                            if fp not in candidates:
                                candidates.append(fp)
    for fp in candidates:
        if os.path.isfile(fp):
            found.append(fp)
    return found


def _list_plugin_params(plugin_path):
    r = subprocess.run([BENCHHOST, "list", plugin_path], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"BenchHost list failed: {r.stderr.strip()}")
    return json.loads(r.stdout)


def _apply_sets_text(sets_list, plist):
    """Map parameter default status considering --set overrides."""
    state = {}
    by_idx = {}
    by_name = {}
    for p in plist:
        state[p["index"]] = p
        by_idx[str(p["index"])] = p["index"]
        by_name[p["name"].lower()] = p["index"]
    overridden = {}
    for kv in sets_list or []:
        k, _, v = kv.partition("=")
        idx = by_idx.get(k) if k in by_idx else by_name.get(k.lower())
        if idx is not None:
            try:
                overridden[idx] = float(v)
            except ValueError:
                pass
    return overridden


def _build_doctor_stimuli(td, sr):
    B = _bench()
    files = {}

    # 1. Single impulse -20 dBFS (16384 samples, impulse at 256)
    imp = np.zeros((16384, 2), dtype=np.float64)
    imp[256, :] = 0.1
    files["imp20"] = os.path.join(td, "imp20.wav")
    B.write_wav(files["imp20"], imp, sr)

    # 2. Quiet repeating impulse train -60 dBFS (16 x 4096 = 65536 samples ~1.37s)
    imp60 = np.zeros((4096 * 16, 2), dtype=np.float64)
    for k in range(16):
        imp60[k * 4096 + 256, :] = 0.001
    files["imp60_train"] = os.path.join(td, "imp60_train.wav")
    B.write_wav(files["imp60_train"], imp60, sr)

    # 3. 1 kHz sine sweep -60..-1 dBFS (1.2s)
    t_sine = np.arange(int(round(1.2 * sr)), dtype=np.float64) / float(sr)
    unit_sine = np.sin(2.0 * np.pi * 1000.0 * t_sine)
    for db_lvl in SINE_LEVELS:
        amp = 10.0 ** (db_lvl / 20.0)
        wav = np.stack([amp * unit_sine, amp * unit_sine], axis=1)
        key = f"sine_{db_lvl}"
        files[key] = os.path.join(td, f"{key}.wav")
        B.write_wav(files[key], wav, sr)

    # 4. Broadband white noise (-24 dBFS RMS, 1.5s)
    rng = np.random.default_rng(20261211)
    n_noi = int(round(1.5 * sr))
    nv = rng.normal(0.0, 10.0 ** (-24.0 / 20.0), n_noi)
    noi = np.stack([nv, nv], axis=1)
    files["noise"] = os.path.join(td, "noise.wav")
    B.write_wav(files["noise"], noi, sr)

    # 5. Exact silence (1.0s)
    sil = np.zeros((int(round(1.0 * sr)), 2), dtype=np.float64)
    files["silence"] = os.path.join(td, "silence.wav")
    B.write_wav(files["silence"], sil, sr)
    return files


def _analyze_open_outputs(files, outs, sr, allow_active_rx=None):
    B = _bench()
    # Linear impulse
    y_imp, _ = B.read_wav(outs["imp20"])
    lin_mags = _dft_freqs_db(y_imp[:, 0], 0.1, DEFAULT_FREQS, sr)
    valid_mags = [m for m in lin_mags if m is not None]
    g_1k_imp = lin_mags[DEFAULT_FREQS.index(1000)] if 1000 in DEFAULT_FREQS else 0.0
    max_dev_vs_0 = max((abs(m) for m in valid_mags), default=0.0)
    max_tilt_vs_1k = max((abs(m - g_1k_imp) for m in valid_mags), default=0.0)

    # Quiet impulse train (last 4096 window)
    y_i60, _ = B.read_wav(outs["imp60_train"])
    win = y_i60[-4096:, 0]
    q_mags = _dft_freqs_db(win, 0.001, [50, 1000], sr)

    # Sine sweep
    i0 = int(round(0.6 * sr))
    i1 = int(round(1.1 * sr))
    sine_rows = []
    for db_lvl in SINE_LEVELS:
        y_s, _ = B.read_wav(outs[f"sine_{db_lvl}"])
        seg = y_s[i0:i1, 0]
        pks = _goertzel_spectrum(seg, 1000.0, 7, sr)
        f1 = pks[0]
        harms_rel = [(h - f1 if h is not None else -200.0) for h in pks[1:]]
        hpwr = sum(10.0 ** (hr / 10.0) for hr in harms_rel)
        thd_db = 10.0 * math.log10(max(hpwr, 1e-24))
        thd_pct = 100.0 * math.sqrt(max(hpwr, 0.0))
        sine_rows.append({
            "level_dbfs": db_lvl,
            "fund_db": round(f1, 3),
            "gain_db": round(f1 - db_lvl, 3),
            "h2_dbc": round(harms_rel[0], 2),
            "h3_dbc": round(harms_rel[1], 2),
            "h4_dbc": round(harms_rel[2], 2),
            "h5_dbc": round(harms_rel[3], 2),
            "h6_dbc": round(harms_rel[4], 2),
            "h7_dbc": round(harms_rel[5], 2),
            "thd_pct": round(thd_pct, 5),
            "thd_db": round(thd_db, 2),
        })

    # White noise
    n_in, _ = B.read_wav(files["noise"])
    n_out, _ = B.read_wav(outs["noise"])
    ni0, ni1 = int(round(0.5 * sr)), int(round(1.4 * sr))
    in_rms = _db(np.sqrt(np.mean(n_in[ni0:ni1, 0] ** 2)))
    out_rms = _db(np.sqrt(np.mean(n_out[ni0:ni1, 0] ** 2)))

    # Silence self-noise & DC
    y_sil, _ = B.read_wav(outs["silence"])
    si0 = int(round(0.35 * sr))
    s_seg = y_sil[si0:, 0]
    noise_rms = _db(np.sqrt(np.mean(s_seg ** 2)))
    noise_pk = _db(np.max(np.abs(s_seg)))
    dc_db = _db(abs(float(np.mean(s_seg))))

    return {
        "linear": {
            "freqs_hz": DEFAULT_FREQS,
            "mag_db": [round(m, 3) if m is not None else None for m in lin_mags],
            "gain_1k_db": round(g_1k_imp, 3),
            "max_dev_db": round(max_dev_vs_0, 3),
            "max_tilt_vs_1k_db": round(max_tilt_vs_1k, 3),
        },
        "quiet_impulse_train": {
            "level_dbfs": -60,
            "hz50_db": round(q_mags[0], 3) if q_mags[0] is not None else None,
            "hz1000_db": round(q_mags[1], 3) if q_mags[1] is not None else None,
        },
        "sine_sweep": sine_rows,
        "white_noise": {
            "in_rms_dbfs": round(in_rms, 3),
            "out_rms_dbfs": round(out_rms, 3),
            "gain_db": round(out_rms - in_rms, 3),
        },
        "silence": {
            "noise_rms_dbfs": round(noise_rms, 2),
            "peak_dbfs": round(noise_pk, 2),
            "dc_dbfs": round(dc_db, 2),
        },
    }


def _probe_input_trim(dev, stim_files, plist, base_overridden, base_gain_18, sr, td):
    B = _bench()
    # Find primary input gain parameter & active auto-gains
    active_ag = [
        p["name"]
        for p in plist
        if base_overridden.get(p["index"], p["default"]) >= 0.5
        and p["steps"] == 2
        and ("auto gain" in p["name"].lower() or "autogain" in p["name"].lower() or "auto output" in p["name"].lower())
    ]
    cand_in = None
    for exact in ("input gain", "input", "gain stage trim"):
        for p in plist:
            if p["name"].lower() == exact and p["steps"] > 10:
                cand_in = p
                break
        if cand_in:
            break
    if cand_in is None:
        return {"tested": False, "active_auto_gains": active_ag[:20]}

    cur = base_overridden.get(cand_in["index"], cand_in["default"])
    if cur < 0.15:
        return {"tested": False, "param_name": cand_in["name"], "active_auto_gains": active_ag[:20]}
    step_down = max(0.0, round(cur - 0.18, 4))
    out_w = os.path.join(td, "input_probe.wav")
    cmd = [BENCHHOST, "render", dev.arg, "--rate", str(sr)]
    for kv in dev.sets:
        cmd += ["--set", kv]
    for kv in dev.texts:
        cmd += ["--text", kv]
    cmd += ["--set", f"{cand_in['index']}={step_down}", stim_files["sine_-18"], out_w]
    pr = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if pr.returncode != 0:
        return {"tested": False, "param_name": cand_in["name"], "error": pr.stderr.strip()}
    y, _ = B.read_wav(out_w)
    seg = y[int(round(0.6 * sr)):int(round(1.1 * sr)), 0]
    new_gain_18 = _goertzel_spectrum(seg, 1000.0, 1, sr)[0] + 18.0
    delta = new_gain_18 - base_gain_18
    return {
        "tested": True,
        "param_name": cand_in["name"],
        "param_index": cand_in["index"],
        "norm_from": round(cur, 4),
        "norm_to": step_down,
        "gain_before_db": round(base_gain_18, 3),
        "gain_after_db": round(new_gain_18, 3),
        "delta_db": round(delta, 3),
        "active_auto_gains": active_ag[:25],
        "locked_by_auto_gain": abs(delta) < 1.0 and len(active_ag) > 0,
    }


def _select_module_switches(plist, base_overridden, explicit_modules=None, module_filter=None, max_modules=40):
    if explicit_modules:
        wanted = [m.strip().lower() for m in explicit_modules.split(",") if m.strip()]
        out = []
        for p in plist:
            if p["name"].lower() in wanted:
                out.append(p)
        return out

    rx = re.compile(module_filter, re.I) if module_filter else None
    cands = []
    seen = set()
    for p in plist:
        if p.get("steps") != 2:
            continue
        cur = base_overridden.get(p["index"], p["default"])
        if cur >= 0.5:
            continue  # only probe modules that start OFF (or are turned OFF in base sets)
        nm = p["name"]
        nl = nm.lower()
        if not (nl.endswith(" on") or nl.endswith(" enabled")):
            continue
        if _SKIP_MODULE_RX.search(nm):
            continue
        if rx and not rx.search(nm):
            continue
        if nl in seen:
            continue
        seen.add(nl)
        cands.append(p)

    if len(cands) <= max_modules:
        return cands
    imager_idx = {i for i, p in enumerate(cands) if "imager" in p["name"].lower()}
    if not imager_idx:
        return cands[:max_modules]
    keep = set(range(max(0, max_modules - len(imager_idx)))) | imager_idx
    if len(keep) < max_modules:
        for i in range(len(cands)):
            if len(keep) >= max_modules:
                break
            keep.add(i)
    return [cands[i] for i in sorted(keep)[:max_modules]]


def _probe_modules(dev, stim_files, plist, base_overridden, base_res, sr, td, explicit_modules=None, module_filter=None, max_modules=40, max_module_jump_db=0.5):
    B = _bench()
    mods = _select_module_switches(plist, base_overridden, explicit_modules, module_filter, max_modules)
    if not mods:
        return []
    base_g18 = next(r["gain_db"] for r in base_res["sine_sweep"] if r["level_dbfs"] == -18)
    base_g40 = next(r["gain_db"] for r in base_res["sine_sweep"] if r["level_dbfs"] == -40)
    hard_left_wav = None
    hard_right_wav = None
    if any("imager" in m["name"].lower() for m in mods):
        t_hl = np.arange(int(round(1.5 * sr))) / float(sr)
        hl_sig = (0.25 * np.sin(2.0 * math.pi * 500.0 * t_hl) + 0.15 * np.sin(2.0 * math.pi * 2500.0 * t_hl)).astype(np.float32)
        hard_left_wav = os.path.join(td, "hard_left.wav")
        hard_right_wav = os.path.join(td, "hard_right.wav")
        B.write_wav(hard_left_wav, np.stack([hl_sig, np.zeros_like(hl_sig)], axis=1), sr)
        B.write_wav(hard_right_wav, np.stack([np.zeros_like(hl_sig), hl_sig], axis=1), sr)
    rows = []
    for m in mods:
        oi = os.path.join(td, f"m_{m['index']}_i.wav")
        o18 = os.path.join(td, f"m_{m['index']}_18.wav")
        o40 = os.path.join(td, f"m_{m['index']}_40.wav")
        os_ = os.path.join(td, f"m_{m['index']}_s.wav")
        is_imager = "imager" in m["name"].lower() and hard_left_wav is not None and hard_right_wav is not None
        o_hl = os.path.join(td, f"m_{m['index']}_hl.wav") if is_imager else None
        o_hr = os.path.join(td, f"m_{m['index']}_hr.wav") if is_imager else None
        cmd = [BENCHHOST, "render", dev.arg, "--rate", str(sr)]
        for kv in dev.sets:
            cmd += ["--set", kv]
        for kv in dev.texts:
            cmd += ["--text", kv]
        cmd += ["--set", f"{m['index']}=1", stim_files["imp20"], oi, stim_files["sine_-18"], o18, stim_files["sine_-40"], o40, stim_files["silence"], os_]
        if is_imager:
            cmd += [hard_left_wav, o_hl, hard_right_wav, o_hr]
        pr = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if pr.returncode != 0:
            rows.append({"index": m["index"], "name": m["name"], "status": "ERROR", "flags": [pr.stderr.strip()[:120]]})
            continue
        lat = None
        for line in pr.stdout.splitlines():
            if line.startswith("{"):
                lat = json.loads(line).get("latency")
                break
        yi, _ = B.read_wav(oi)
        lm = _dft_freqs_db(yi[:, 0], 0.1, [50, 1000, 12000], sr)
        y18, _ = B.read_wav(o18)
        s18 = y18[int(round(0.6 * sr)):int(round(1.1 * sr)), 0]
        p18 = _goertzel_spectrum(s18, 1000.0, 7, sr)
        f18 = p18[0]
        g18 = f18 + 18.0
        h2 = p18[1] - f18
        h3 = p18[2] - f18
        hpwr = sum(10.0 ** ((p18[k] - f18) / 10.0) for k in range(1, len(p18)) if p18[k] is not None)
        thd_db = 10.0 * math.log10(max(hpwr, 1e-24))

        y40, _ = B.read_wav(o40)
        s40 = y40[int(round(0.6 * sr)):int(round(1.1 * sr)), 0]
        f40 = _goertzel_spectrum(s40, 1000.0, 1, sr)[0]
        g40 = f40 + 40.0

        ys, _ = B.read_wav(os_)
        nrms = _db(np.sqrt(np.mean(ys[int(round(0.35 * sr)):, 0] ** 2)))

        dg18 = g18 - base_g18
        dg40 = g40 - base_g40
        is_comp = bool(_COMP_OR_EQ_DYNAMICS_RX.search(m["name"]))
        flags = []
        if dg18 > max_module_jump_db or dg40 > max_module_jump_db:
            flags.append(f"boost on enable ({dg18:+.2f} dB @-18, {dg40:+.2f} dB @-40)")
        elif abs(dg18) > max_module_jump_db and not is_comp:
            flags.append(f"level shift on enable ({dg18:+.2f} dB @-18)")
        elif abs(dg40) > max_module_jump_db and not is_comp:
            flags.append(f"level shift @-40 ({dg40:+.2f} dB)")
        if max(h2, h3) > -80.0 and not any(k in m["name"].lower() for k in ("sat", "heat", "tape", "iron", "clip", "fuzz", "drive", "varimu", "vari-mu", "stressor", "tube")):
            flags.append(f"zero-knob harmonics (H2 {h2:+.1f}, H3 {h3:+.1f} dBc)")
        elif max(h2, h3) > -65.0:
            flags.append(f"strong zero-knob harmonics (H2 {h2:+.1f}, H3 {h3:+.1f} dBc)")
        if nrms > -105.0:
            flags.append(f"self-noise {nrms:+.1f} dBFS")
        hardpan_leak_db = None
        leak_lr_db = None
        leak_rl_db = None
        if is_imager and o_hl and os.path.exists(o_hl) and o_hr and os.path.exists(o_hr):
            yhl, _ = B.read_wav(o_hl)
            shl = yhl[int(round(0.75 * sr)):]
            if shl.shape[1] >= 2:
                l_rms = _db(np.sqrt(np.mean(shl[:, 0] ** 2)))
                r_rms = _db(np.sqrt(np.mean(shl[:, 1] ** 2)))
                leak_lr_db = round(r_rms - l_rms, 2)
            yhr, _ = B.read_wav(o_hr)
            shr = yhr[int(round(0.75 * sr)):]
            if shr.shape[1] >= 2:
                l_rms_r = _db(np.sqrt(np.mean(shr[:, 0] ** 2)))
                r_rms_r = _db(np.sqrt(np.mean(shr[:, 1] ** 2)))
                leak_rl_db = round(l_rms_r - r_rms_r, 2)
            leaks = [v for v in (leak_lr_db, leak_rl_db) if v is not None]
            if leaks:
                hardpan_leak_db = max(leaks)
                if hardpan_leak_db > -40.0:
                    flags.append(
                        f"hard-pan leak at 0% width (L->R {leak_lr_db:+.1f} dB, R->L {leak_rl_db:+.1f} dB; "
                        "Mid not phase-aligned with split Side bands)"
                    )

        has_hardpan_fail = any("hard-pan leak" in fl for fl in flags)
        rows.append({
            "index": m["index"],
            "name": m["name"],
            "latency_smp": lat,
            "gain_18_db": round(g18, 3),
            "gain_40_db": round(g40, 3),
            "delta_18_db": round(dg18, 3),
            "delta_40_db": round(dg40, 3),
            "lin_50_db": round(lm[0], 2),
            "lin_1k_db": round(lm[1], 2),
            "lin_12k_db": round(lm[2], 2),
            "h2_dbc": round(h2, 1),
            "h3_dbc": round(h3, 1),
            "thd_db": round(thd_db, 1),
            "noise_dbfs": round(nrms, 1),
            "imager_hardpan_leak_db": hardpan_leak_db,
            "imager_hardpan_lr_db": leak_lr_db,
            "imager_hardpan_rl_db": leak_rl_db,
            "status": "FAIL" if has_hardpan_fail else ("WARN" if flags else "PASS"),
            "flags": flags,
        })
    return rows


def _draw_doctor_sheet(res, png_path):
    W, H = 1440, 900
    img = Image.new("RGB", (W, H), (18, 19, 23))
    dr = ImageDraw.Draw(img)
    f_title = ImageFont.load_default()

    # Header bar
    verdict = "PASS" if res["passed"] else "FAIL"
    v_col = (72, 205, 130) if res["passed"] else (238, 86, 86)
    dr.rectangle([0, 0, W, 52], fill=(26, 28, 34))
    dr.line([0, 52, W, 52], fill=(48, 52, 62), width=1)
    dr.text((20, 12), f"AIM Benchmark 0.12.0 -- Plugin Doctor Baseline Audit   |   {res['device']}   |   mode={res['mode']}", fill=(236, 238, 242), font=f_title)
    dr.rectangle([W - 140, 10, W - 20, 42], fill=v_col)
    dr.text((W - 102, 20), verdict, fill=(14, 16, 18), font=f_title)

    # Panel geometry
    panels = [
        (20, 70, 710, 465, "Linear Magnitude Response (-20 dBFS impulse)"),
        (730, 70, 1420, 465, "Harmonic Spectrum (-18 dBFS 1 kHz sine)"),
        (20, 485, 710, 880, "Dynamics / Unity Transfer Curve (-60..-1 dBFS)"),
        (730, 485, 1420, 880, "KPIs, Issues & Module Enable Check"),
    ]
    for x0, y0, x1, y1, title in panels:
        dr.rectangle([x0, y0, x1, y1], fill=(24, 26, 32), outline=(48, 52, 62), width=1)
        dr.rectangle([x0, y0, x1, y0 + 28], fill=(30, 32, 40))
        dr.text((x0 + 12, y0 + 8), title, fill=(210, 214, 222), font=f_title)

    # --- Panel 1: Linear Mag ---
    x0, y0, x1, y1, _ = panels[0]
    px0, py0, px1, py1 = x0 + 55, y0 + 45, x1 - 25, y1 - 35
    dr.rectangle([px0, py0, px1, py1], fill=(16, 18, 22), outline=(42, 45, 54))
    mags = [m for m in res["linear"]["mag_db"] if m is not None]
    y_lim = max(6.0, math.ceil(max([abs(m) for m in mags] + [2.0]) / 2.0) * 2.0)
    def map_y1(dbv):
        return py0 + (y_lim - max(-y_lim, min(y_lim, dbv))) / (2.0 * y_lim) * (py1 - py0)
    # +/- 0.5 dB band
    dr.rectangle([px0 + 1, map_y1(0.5), px1 - 1, map_y1(-0.5)], fill=(25, 48, 35))
    dr.line([px0, map_y1(0.0), px1, map_y1(0.0)], fill=(90, 96, 110), width=1)
    for tick in (-y_lim / 2, 0.0, y_lim / 2):
        ty = map_y1(tick)
        dr.line([px0, ty, px1, ty], fill=(34, 37, 44), width=1)
        dr.text((x0 + 8, ty - 6), f"{tick:+.1f}dB", fill=(150, 156, 168), font=f_title)
    lf_lo, lf_hi = math.log10(25.0), math.log10(20000.0)
    pts = []
    for f, m in zip(res["linear"]["freqs_hz"], res["linear"]["mag_db"]):
        if m is None:
            continue
        tx = px0 + (math.log10(f) - lf_lo) / (lf_hi - lf_lo) * (px1 - px0)
        pts.append((tx, map_y1(m)))
    for f_lbl in (30, 100, 1000, 5000, 18000):
        tx = px0 + (math.log10(f_lbl) - lf_lo) / (lf_hi - lf_lo) * (px1 - px0)
        dr.line([tx, py0, tx, py1], fill=(34, 37, 44), width=1)
        dr.text((tx - 14, py1 + 6), f"{f_lbl}Hz" if f_lbl < 1000 else f"{f_lbl//1000}k", fill=(150, 156, 168), font=f_title)
    if len(pts) >= 2:
        dr.line(pts, fill=(96, 200, 255), width=3)
    for tx, ty in pts:
        dr.ellipse([tx - 3, ty - 3, tx + 3, ty + 3], fill=(220, 245, 255))

    # --- Panel 2: Harmonics @ -18 dBFS ---
    x0, y0, x1, y1, _ = panels[1]
    px0, py0, px1, py1 = x0 + 55, y0 + 45, x1 - 25, y1 - 35
    dr.rectangle([px0, py0, px1, py1], fill=(16, 18, 22), outline=(42, 45, 54))
    r18 = next(r for r in res["sine_sweep"] if r["level_dbfs"] == -18)
    r6 = next(r for r in res["sine_sweep"] if r["level_dbfs"] == -6)
    def map_y2(dbc):
        c = max(-180.0, min(0.0, dbc))
        return py0 + (0.0 - c) / 180.0 * (py1 - py0)
    for dbc in (-20, -60, -80, -100, -140):
        ty = map_y2(dbc)
        col = (190, 95, 70) if dbc == -80 else (75, 165, 110) if dbc == -100 else (34, 37, 44)
        dr.line([px0, ty, px1, ty], fill=col, width=1)
        dr.text((x0 + 8, ty - 6), f"{dbc}", fill=(150, 156, 168), font=f_title)
    hvals18 = [0.0, r18["h2_dbc"], r18["h3_dbc"], r18["h4_dbc"], r18["h5_dbc"], r18["h6_dbc"], r18["h7_dbc"]]
    hvals6 = [0.0, r6["h2_dbc"], r6["h3_dbc"], r6["h4_dbc"], r6["h5_dbc"], r6["h6_dbc"], r6["h7_dbc"]]
    bw = (px1 - px0) / 7.0
    for k in range(7):
        bx = px0 + k * bw + bw * 0.2
        y_18 = map_y2(hvals18[k])
        y_6 = map_y2(hvals6[k])
        dr.rectangle([bx, y_18, bx + bw * 0.28, py1], fill=(86, 188, 248) if k else (130, 140, 160))
        dr.rectangle([bx + bw * 0.32, y_6, bx + bw * 0.60, py1], fill=(246, 178, 72) if k else (175, 145, 95))
        dr.text((bx + bw * 0.15, py1 + 6), f"H{k+1}", fill=(200, 205, 215), font=f_title)
    dr.text((px0 + 12, py0 + 8), "Blue: -18 dBFS | Gold: -6 dBFS (green line -100 dBc, amber -80 dBc)", fill=(175, 180, 190), font=f_title)

    # --- Panel 3: Transfer Curve (-60..0 dBFS) ---
    x0, y0, x1, y1, _ = panels[2]
    px0, py0, px1, py1 = x0 + 55, y0 + 45, x1 - 25, y1 - 35
    dr.rectangle([px0, py0, px1, py1], fill=(16, 18, 22), outline=(42, 45, 54))
    def map_x3(dbv):
        return px0 + (max(-65.0, min(0.0, dbv)) + 65.0) / 65.0 * (px1 - px0)
    def map_y3(dbv):
        return py0 + (0.0 - max(-65.0, min(0.0, dbv))) / 65.0 * (py1 - py0)
    dr.line([map_x3(-60), map_y3(-60), map_x3(0), map_y3(0)], fill=(75, 82, 96), width=2)
    tpts = []
    for r in res["sine_sweep"]:
        tx, ty = map_x3(r["level_dbfs"]), map_y3(r["fund_db"])
        tpts.append((tx, ty))
    if len(tpts) >= 2:
        dr.line(tpts, fill=(246, 188, 76), width=3)
    for r, (tx, ty) in zip(res["sine_sweep"], tpts):
        dr.ellipse([tx - 4, ty - 4, tx + 4, ty + 4], fill=(255, 232, 160))
        dr.text((tx + 6, max(py0 + 4, ty - 12)), f"{r['gain_db']:+.2f}dB", fill=(236, 224, 188), font=f_title)
    for tick in (-60, -40, -18, -6, 0):
        dr.text((map_x3(tick) - 10, py1 + 6), f"{tick}", fill=(150, 156, 168), font=f_title)
        dr.text((x0 + 8, map_y3(tick) - 6), f"{tick}dB", fill=(150, 156, 168), font=f_title)

    # --- Panel 4: Summary Text & Findings ---
    x0, y0, x1, y1, _ = panels[3]
    cy = y0 + 38
    lines = [
        (f"Latency: {res['latency_samples']} smp ({res['latency_ms']:.2f} ms)  |  White Noise Gain: {res['white_noise']['gain_db']:+.2f} dB", (228, 232, 238)),
        (f"Sine @ -18 dBFS: Gain {r18['gain_db']:+.2f} dB, THD {r18['thd_db']:+.1f} dB (H2 {r18['h2_dbc']:+.1f}, H3 {r18['h3_dbc']:+.1f} dBc)", (228, 232, 238)),
        (f"Quiet Imp Train (-60 dBFS): 50 Hz {res['quiet_impulse_train']['hz50_db']:+.2f} dB | 1 kHz {res['quiet_impulse_train']['hz1000_db']:+.2f} dB", (228, 232, 238)),
        (f"Silence Floor: Noise {res['silence']['noise_rms_dbfs']:+.1f} dBFS, DC {res['silence']['dc_dbfs']:+.1f} dBFS", (228, 232, 238)),
    ]
    ip = res.get("input_probe") or {}
    if ip.get("tested"):
        col = (246, 182, 74) if ip.get("locked_by_auto_gain") else (130, 210, 165)
        lines.append((f"Input Pull-Down ({ip['param_name']}): delta {ip['delta_db']:+.2f} dB" + (" [LOCKED BY AUTO GAIN]" if ip.get("locked_by_auto_gain") else ""), col))
    for e in res["errors"][:5]:
        lines.append(("FAIL: " + e[:84], (242, 95, 95)))
    for w in res["warnings"][:5]:
        lines.append(("WARN: " + w[:84], (246, 188, 76)))
    mods = res.get("modules") or []
    if mods:
        flagged = [m for m in mods if m["status"] != "PASS"]
        lines.append((f"Modules Probed: {len(mods)} ({len(flagged)} flagged):", (160, 198, 240)))
        for m in (flagged + [x for x in mods if x["status"] == "PASS"])[:9]:
            c = (246, 188, 76) if m["status"] != "PASS" else (120, 200, 145)
            lines.append((f"  {m['name'][:26]:26s} dG18={m['gain_18_db']:+.2f} H3={m['h3_dbc']:+.1f} N={m['noise_dbfs']:+.0f}", c))
    for txt, col in lines:
        if cy > y1 - 18:
            break
        dr.text((x0 + 14, cy), txt, fill=col, font=f_title)
        cy += 18

    img.save(png_path)


def audit_doctor(
    device,
    out_dir,
    mode="clean-init",
    rate=48000,
    sets=None,
    texts=None,
    probe_modules=False,
    modules=None,
    module_filter=None,
    max_modules=40,
    max_gain_db=None,
    max_dev_db=None,
    max_thd_db=None,
    max_noise_dbfs=None,
    max_module_jump_db=0.5,
    strict=False,
):
    B = _bench()
    os.makedirs(out_dir, exist_ok=True)
    spec = _normalize_device_spec(device)
    ns = SimpleNamespace(cand_set=list(sets or []), cand_text=list(texts or []), cand_trim_db=0.0, cand_pre=None, cand_post=None)
    dev = B.Device(spec, "cand", ns)

    with tempfile.TemporaryDirectory() as td:
        stim_files = _build_doctor_stimuli(td, rate)
        out_files = {k: os.path.join(td, f"out_{k}.wav") for k in stim_files}
        jobs = [(stim_files[k], out_files[k]) for k in stim_files]
        dev.render(jobs, rate, lambda m: None)
        metrics = _analyze_open_outputs(stim_files, out_files, rate)
        lat_smp = int(dev.reported_latency or 0)

        plist = []
        overridden = {}
        local_defaults = []
        input_probe = {"tested": False}
        mod_rows = []
        if dev.kind == "plugin":
            local_defaults = _detect_local_user_defaults(dev.arg)
            info = _list_plugin_params(dev.arg)
            plist = info.get("parameters") or []
            overridden = _apply_sets_text(dev.sets, plist)
            g18 = next(r["gain_db"] for r in metrics["sine_sweep"] if r["level_dbfs"] == -18)
            input_probe = _probe_input_trim(dev, stim_files, plist, overridden, g18, rate, td)
            if probe_modules:
                mod_rows = _probe_modules(
                    dev, stim_files, plist, overridden, metrics, rate, td,
                    explicit_modules=modules, module_filter=module_filter,
                    max_modules=max_modules, max_module_jump_db=max_module_jump_db,
                )

    # Evaluate pass/fail gates
    g18 = next(r["gain_db"] for r in metrics["sine_sweep"] if r["level_dbfs"] == -18)
    r18 = next(r for r in metrics["sine_sweep"] if r["level_dbfs"] == -18)
    g40_to_6_max = max(abs(r["gain_db"]) for r in metrics["sine_sweep"] if -40 <= r["level_dbfs"] <= -6)
    max_dev = metrics["linear"]["max_dev_db"]
    q50 = abs(metrics["quiet_impulse_train"]["hz50_db"] or 0.0)
    q1k = abs(metrics["quiet_impulse_train"]["hz1000_db"] or 0.0)
    n_rms = metrics["silence"]["noise_rms_dbfs"]
    dc_db = metrics["silence"]["dc_dbfs"]
    w_gain = metrics["white_noise"]["gain_db"]

    if mode == "clean-init":
        lim_g = 0.15 if max_gain_db is None else max_gain_db
        lim_dev = 0.15 if max_dev_db is None else max_dev_db
        lim_thd = -100.0 if max_thd_db is None else max_thd_db
        lim_noi = -120.0 if max_noise_dbfs is None else max_noise_dbfs
        lim_quiet = 1.0
        lim_dc = -90.0
    else:
        lim_g = 0.50 if max_gain_db is None else max_gain_db
        lim_dev = 2.0 if max_dev_db is None else max_dev_db
        lim_thd = -20.0 if max_thd_db is None else max_thd_db
        lim_noi = -80.0 if max_noise_dbfs is None else max_noise_dbfs
        lim_quiet = 2.5
        lim_dc = -70.0

    errors = []
    warnings = []
    if abs(g18) > lim_g:
        errors.append(f"Open-state -18 dBFS unity gain off by {g18:+.2f} dB (max +/-{lim_g:.2f} dB)")
    if abs(w_gain) > lim_g:
        errors.append(f"White-noise unity gain off by {w_gain:+.2f} dB (max +/-{lim_g:.2f} dB)")
    if mode == "clean-init" and g40_to_6_max > max(0.25, lim_g):
        errors.append(f"Sine level sweep (-40..-6 dBFS) deviates up to {g40_to_6_max:.2f} dB from unity")
    if max_dev > lim_dev:
        errors.append(f"Linear frequency response deviates up to {max_dev:.2f} dB (max {lim_dev:.2f} dB)")
    if max(q50, q1k) > lim_quiet:
        errors.append(f"Quiet -60 dBFS impulse train shifted (50 Hz {metrics['quiet_impulse_train']['hz50_db']:+.2f} dB, 1 kHz {metrics['quiet_impulse_train']['hz1000_db']:+.2f} dB; max +/-{lim_quiet:.1f} dB)")
    if r18["thd_db"] > lim_thd:
        errors.append(f"Open-state THD at -18 dBFS is {r18['thd_db']:+.1f} dB / {r18['thd_pct']:.3f}% (H2 {r18['h2_dbc']:+.1f}, H3 {r18['h3_dbc']:+.1f} dBc; limit {lim_thd:.1f} dB)")
    if n_rms > lim_noi:
        errors.append(f"Open-state self-noise floor is {n_rms:+.1f} dBFS (limit {lim_noi:.1f} dBFS)")
    if dc_db > lim_dc:
        errors.append(f"Open-state DC offset is {dc_db:+.1f} dBFS (limit {lim_dc:.1f} dBFS)")

    if local_defaults and not dev.sets:
        warnings.append(f"Local user default preset active on this Mac: {', '.join(local_defaults)} (clean factory behavior may be masked)")
    if input_probe.get("locked_by_auto_gain"):
        warnings.append(f"Pulling '{input_probe['param_name']}' down changed output by only {input_probe['delta_db']:+.2f} dB because Auto Gain is active ({len(input_probe['active_auto_gains'])} auto-gains ON)")
    for m in mod_rows:
        if m["status"] != "PASS":
            msg = f"Module '{m['name']}': " + "; ".join(m["flags"])
            if m["status"] == "FAIL" or (strict and any("boost on enable" in fl for fl in m["flags"])):
                errors.append(msg)
            else:
                warnings.append(msg)

    passed = len(errors) == 0
    res = {
        "bench": "0.12.0",
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "device": dev.spec,
        "mode": mode,
        "rate": rate,
        "passed": passed,
        "latency_samples": lat_smp,
        "latency_ms": round(lat_smp * 1000.0 / float(rate), 3),
        **metrics,
        "input_probe": input_probe,
        "local_user_defaults": local_defaults,
        "modules": mod_rows,
        "errors": errors,
        "warnings": warnings,
    }
    res["summary"] = (
        f"{'PASS' if passed else 'FAIL'} ({mode}): 1kHz={g18:+.2f}dB, linDev={max_dev:.2f}dB, "
        f"THD={r18['thd_db']:+.1f}dB, noise={n_rms:+.1f}dBFS, quiet1k={metrics['quiet_impulse_train']['hz1000_db']:+.2f}dB"
    )

    json_p = os.path.join(out_dir, "doctor.json")
    md_p = os.path.join(out_dir, "DOCTOR.md")
    png_p = os.path.join(out_dir, "doctor-sheet.png")
    with open(json_p, "w") as f:
        json.dump(res, f, indent=2)
    _draw_doctor_sheet(res, png_p)

    L = [
        f"# AIM Benchmark 0.12.0 — Plugin Doctor Baseline Audit ({'PASS' if passed else 'FAIL'})",
        "",
        f"- **Device**: `{dev.spec}`",
        f"- **Mode**: `{mode}` | **Sample Rate**: `{rate} Hz` | **Latency**: `{lat_smp} smp` (`{res['latency_ms']:.2f} ms`)",
        f"- **Summary**: {res['summary']}",
        "",
    ]
    if errors:
        L += ["## Failures", *[f"- **FAIL**: {e}" for e in errors], ""]
    if warnings:
        L += ["## Warnings / Advisories", *[f"- **WARN**: {w}" for w in warnings], ""]
    L += [
        "## Linear Frequency Response (`-20 dBFS` impulse)",
        "| Freq (Hz) | " + " | ".join(str(f) for f in metrics["linear"]["freqs_hz"]) + " |",
        "|---|" + "|".join(["---"] * len(metrics["linear"]["freqs_hz"])) + "|",
        "| Mag (dB) | " + " | ".join(f"{m:+.2f}" if m is not None else "-" for m in metrics["linear"]["mag_db"]) + " |",
        "",
        "## 1 kHz Sine Sweep (Gain & Harmonics)",
        "| Input (dBFS) | Output (dBFS) | Gain (dB) | THD (%) | THD (dB) | H2 (dBc) | H3 (dBc) | H4 (dBc) | H5 (dBc) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in metrics["sine_sweep"]:
        L.append(
            f"| {r['level_dbfs']:+d} | {r['fund_db']:+.2f} | {r['gain_db']:+.2f} | {r['thd_pct']:.4f}% | "
            f"{r['thd_db']:+.1f} | {r['h2_dbc']:+.1f} | {r['h3_dbc']:+.1f} | {r['h4_dbc']:+.1f} | {r['h5_dbc']:+.1f} |"
        )
    L += [
        "",
        "## Quiet Probe, White Noise, Silence & Input Trim",
        f"- Quiet `-60 dBFS` impulse train (last frame): `50 Hz = {metrics['quiet_impulse_train']['hz50_db']:+.2f} dB`, `1 kHz = {metrics['quiet_impulse_train']['hz1000_db']:+.2f} dB`",
        f"- Broadband `-24 dBFS` white noise gain: `{w_gain:+.2f} dB`",
        f"- Silence self-noise: `RMS = {n_rms:+.2f} dBFS`, `Peak = {metrics['silence']['peak_dbfs']:+.2f} dBFS`, `DC = {dc_db:+.2f} dBFS`",
    ]
    if input_probe.get("tested"):
        L.append(
            f"- Input trim probe (`{input_probe['param_name']}` {input_probe['norm_from']} -> {input_probe['norm_to']}): "
            f"delta `{input_probe['delta_db']:+.2f} dB`, auto-gains ON = `{len(input_probe['active_auto_gains'])}`"
        )
    if mod_rows:
        L += [
            "",
            "## Individual Module Toggle-ON Audit (Zeroed / Default Controls)",
            "| Module | Lat (smp) | Gain @-18 | Gain @-40 | 50Hz Imp | 1kHz Imp | 12kHz Imp | H2 (dBc) | H3 (dBc) | Noise (dBFS) | Status | Notes |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for m in mod_rows:
            if m.get("status") == "ERROR":
                L.append(f"| {m['name']} | - | - | - | - | - | - | - | - | - | **ERROR** | {'; '.join(m['flags'])} |")
            else:
                L.append(
                    f"| {m['name']} | {m['latency_smp']} | {m['gain_18_db']:+.2f} dB | {m['gain_40_db']:+.2f} dB | "
                    f"{m['lin_50_db']:+.2f} | {m['lin_1k_db']:+.2f} | {m['lin_12k_db']:+.2f} | "
                    f"{m['h2_dbc']:+.1f} | {m['h3_dbc']:+.1f} | {m['noise_dbfs']:+.1f} | **{m['status']}** | {'; '.join(m['flags'])} |"
                )
    L.append("")
    open(md_p, "w").write("\n".join(L))
    return res


def _oversample_4x_peak(x):
    # Exact FFT 4x zero-stuffed peak detector on short/medium buffers (or chunked)
    N = len(x)
    X = np.fft.rfft(x)
    Z = np.zeros(N * 2 + 1, dtype=np.complex128)
    Z[:len(X)] = X
    up = np.fft.irfft(Z, N * 4) * 4.0
    return float(np.max(np.abs(up)))


def _analyze_limiter_step(y_sine, y_imd, y_music, sr, push_db):
    # 1. 1 kHz sine in [0.5s : 1.0s]
    i0, i1 = int(round(0.5 * sr)), int(round(1.0 * sr))
    seg = y_sine[i0:i1, 0]
    pks = _goertzel_spectrum(seg, 1000.0, 9, sr)
    f1 = pks[0]
    hpwr = sum(10.0 ** ((pks[k] - f1) / 10.0) for k in range(1, len(pks)) if pks[k] is not None)
    thd_pct = 100.0 * math.sqrt(max(hpwr, 0.0))
    thd_db = 10.0 * math.log10(max(hpwr, 1e-24))
    h3_dbc = (pks[2] - f1) if pks[2] is not None else -200.0
    sp_pk_db = _db(np.max(np.abs(seg)))
    tp_pk_db = _db(_oversample_4x_peak(seg[:min(len(seg), 16384)]))

    # 2. SMPTE IMD (60 Hz + 7 kHz 4:1) in [0.8s : 1.3s]
    im_seg = y_imd[int(round(0.8 * sr)):int(round(1.3 * sr)), 0]
    f7k = _goertzel_spectrum(im_seg, 7000.0, 1, sr)[0]
    side_pwr = 0.0
    for f_sb in (7000 - 60, 7000 + 60, 7000 - 120, 7000 + 120, 7000 - 180, 7000 + 180):
        val = _goertzel_spectrum(im_seg, float(f_sb), 1, sr)[0]
        side_pwr += 10.0 ** ((val - f7k) / 10.0)
    imd_pct = 100.0 * math.sqrt(max(side_pwr, 0.0))
    imd_db = 10.0 * math.log10(max(side_pwr, 1e-24))

    # 3. Music/Drum loop
    m_rms = _db(np.sqrt(np.mean(y_music[:, 0] ** 2)))
    m_sp = _db(np.max(np.abs(y_music[:, :2])))
    # Chunked true peak over loudest window
    w = min(len(y_music), sr * 2)
    idx_pk = int(np.argmax(np.abs(y_music[:, 0])))
    s0 = max(0, idx_pk - 8192)
    s1 = min(len(y_music), s0 + 16384)
    m_tp = _db(_oversample_4x_peak(y_music[s0:s1, 0]))
    crest_db = m_tp - m_rms

    return {
        "push_db": push_db,
        "sine_fund_dbfs": round(f1, 2),
        "sine_thd_pct": round(thd_pct, 4),
        "sine_thd_db": round(thd_db, 1),
        "sine_h3_dbc": round(h3_dbc, 1),
        "sine_sample_pk_dbfs": round(sp_pk_db, 2),
        "sine_true_pk_dbfs": round(tp_pk_db, 2),
        "smpte_imd_pct": round(imd_pct, 4),
        "smpte_imd_db": round(imd_db, 1),
        "music_rms_dbfs": round(m_rms, 2),
        "music_sample_pk_dbfs": round(m_sp, 2),
        "music_true_pk_dbfs": round(m_tp, 2),
        "music_crest_db": round(crest_db, 2),
    }


def _draw_limiter_plot(results, pushes, png_path):
    W = 1400
    H = max(680, 595 + 20 * len(results))
    img = Image.new("RGB", (W, H), (18, 19, 23))
    dr = ImageDraw.Draw(img)
    ft = ImageFont.load_default()
    palette = [(96, 200, 255), (246, 178, 72), (110, 224, 145), (240, 108, 134), (190, 140, 255), (255, 235, 130)]

    dr.rectangle([0, 0, W, 48], fill=(26, 28, 34))
    dr.text((20, 15), "AIM Benchmark 0.12.0 -- Limiter Stress Comparison (1 kHz Sine THD% vs SMPTE IMD% vs Push dB)", fill=(236, 238, 242), font=ft)

    for idx_panel, (metric, title) in enumerate([("sine_thd_pct", "1 kHz Sine THD (%) vs Input Push dB"), ("smpte_imd_pct", "SMPTE 60Hz+7kHz IMD (%) vs Input Push dB")]):
        x0 = 20 + idx_panel * 690
        y0, x1, y1 = 68, x0 + 670, 560
        dr.rectangle([x0, y0, x1, y1], fill=(24, 26, 32), outline=(48, 52, 62))
        dr.text((x0 + 12, y0 + 10), title, fill=(216, 220, 228), font=ft)
        px0, py0, px1, py1 = x0 + 55, y0 + 40, x1 - 20, y1 - 35
        dr.rectangle([px0, py0, px1, py1], fill=(16, 18, 22), outline=(42, 45, 54))
        max_pct = max(5.0, min(50.0, max(row[metric] for r in results for row in r["steps"]) * 1.15))
        def mx(p): return px0 + (p - pushes[0]) / max(1e-6, (pushes[-1] - pushes[0])) * (px1 - px0)
        def my(v): return py1 - min(max_pct, max(0.0, v)) / max_pct * (py1 - py0)
        for p in pushes:
            tx = mx(p)
            dr.line([tx, py0, tx, py1], fill=(34, 37, 44))
            dr.text((tx - 10, py1 + 6), f"+{p:g}dB", fill=(160, 166, 178), font=ft)
        for frac in (0.25, 0.5, 0.75, 1.0):
            v = max_pct * frac
            ty = my(v)
            dr.line([px0, ty, px1, ty], fill=(34, 37, 44))
            dr.text((x0 + 8, ty - 6), f"{v:.1f}%", fill=(160, 166, 178), font=ft)
        for c_i, r in enumerate(results):
            col = palette[c_i % len(palette)]
            pts = [(mx(row["push_db"]), my(row[metric])) for row in r["steps"]]
            if len(pts) >= 2:
                dr.line(pts, fill=col, width=3)
            for tx, ty in pts:
                dr.ellipse([tx - 3, ty - 3, tx + 3, ty + 3], fill=col)

    # Legend at bottom
    lx, ly = 25, 580
    for c_i, r in enumerate(results):
        col = palette[c_i % len(palette)]
        s12 = next((s for s in r["steps"] if abs(s["push_db"] - 12.0) < 0.1), r["steps"][-1])
        dr.rectangle([lx, ly + 3, lx + 14, ly + 15], fill=col)
        dr.text((lx + 22, ly + 2), f"{r['label']} (lat {r['latency_samples']} smp)  @+{s12['push_db']:g}dB: THD={s12['sine_thd_pct']:.2f}%, IMD={s12['smpte_imd_pct']:.2f}%, MusRMS={s12['music_rms_dbfs']:+.1f}dB, MusTP={s12['music_true_pk_dbfs']:+.2f}dB", fill=(224, 228, 236), font=ft)
        ly += 18
    img.save(png_path)


def run_limiter_stress(cand_specs, out_dir, rate=48000, pushes=(0, 3, 6, 9, 12, 15), music_wav=None):
    B = _bench()
    os.makedirs(out_dir, exist_ok=True)
    if not music_wav or not os.path.exists(music_wav):
        cand_m = os.path.join(HERE, "signals", "ref-kick-lonlioni-04-120bpm.wav")
        cand_m2 = os.path.join(HERE, "signals", "music.wav")
        music_wav = cand_m if os.path.exists(cand_m) else (cand_m2 if os.path.exists(cand_m2) else None)

    results = []
    with tempfile.TemporaryDirectory() as td:
        # Build base stimuli at -1.0 dBFS reference ceiling; push = +P dB input gain in float32
        t1 = np.arange(int(round(1.1 * rate)), dtype=np.float64) / float(rate)
        base_sine = np.sin(2.0 * np.pi * 1000.0 * t1) * (10.0 ** (-1.0 / 20.0))
        t2 = np.arange(int(round(1.4 * rate)), dtype=np.float64) / float(rate)
        base_imd = (0.8 * np.sin(2.0 * np.pi * 60.0 * t2) + 0.2 * np.sin(2.0 * np.pi * 7000.0 * t2)) * (10.0 ** (-1.0 / 20.0))
        if music_wav and os.path.exists(music_wav):
            mw, msr = B.read_wav(music_wav)
            if msr != rate:
                mw = B.resample(mw, msr, rate)
            if mw.shape[1] == 1:
                mw = np.repeat(mw, 2, axis=1)
            mw = mw[: min(len(mw), int(round(3.0 * rate))), :2]
            mw = mw / max(float(np.max(np.abs(mw))), 1e-12) * (10.0 ** (-1.0 / 20.0))
        else:
            mw = np.stack([base_sine, base_sine], axis=1)

        stim_sets = {}
        for p_db in pushes:
            g = 10.0 ** (p_db / 20.0)
            ps = os.path.join(td, f"st_sine_{p_db}.wav")
            pi = os.path.join(td, f"st_imd_{p_db}.wav")
            pm = os.path.join(td, f"st_mus_{p_db}.wav")
            B.write_wav(ps, np.stack([base_sine * g, base_sine * g], axis=1), rate)
            B.write_wav(pi, np.stack([base_imd * g, base_imd * g], axis=1), rate)
            B.write_wav(pm, mw * g, rate)
            stim_sets[p_db] = (ps, pi, pm)

        for ci, raw_spec in enumerate(cand_specs):
            # Format: Label|plugin:/path|set:...|pregain  (optional: push_param:Name=val0;val3;...)
            parts = raw_spec.split("|")
            label = parts[0]
            dev_parts = []
            push_param = None
            for pt in parts[1:]:
                if pt.startswith("push_param:"):
                    # e.g. push_param:AMAZING LIMITER Drive=0,3,6,...
                    push_param = pt.split(":", 1)[1]
                else:
                    dev_parts.append(pt)
            dev_spec = _normalize_device_spec("|".join(dev_parts))
            ns = SimpleNamespace(cand_set=[], cand_text=[], cand_trim_db=0.0, cand_pre=None, cand_post=None)
            dev = B.Device(dev_spec, "cand", ns)
            steps = []

            if push_param is None:
                jobs = []
                outs = {}
                for p_db in pushes:
                    ps, pi, pm = stim_sets[p_db]
                    os_ = os.path.join(td, f"c{ci}_{p_db}_s.wav")
                    oi_ = os.path.join(td, f"c{ci}_{p_db}_i.wav")
                    om_ = os.path.join(td, f"c{ci}_{p_db}_m.wav")
                    jobs += [(ps, os_), (pi, oi_), (pm, om_)]
                    outs[p_db] = (os_, oi_, om_)
                dev.render(jobs, rate, lambda m: None)
                for p_db in pushes:
                    ys, _ = B.read_wav(outs[p_db][0])
                    yi, _ = B.read_wav(outs[p_db][1])
                    ym, _ = B.read_wav(outs[p_db][2])
                    steps.append(_analyze_limiter_step(ys, yi, ym, rate, p_db))
            else:
                pname, _, vals_s = push_param.partition("=")
                pvals = [v.strip() for v in vals_s.split(",")]
                base_s, base_i, base_m = stim_sets[pushes[0]]
                for p_db, pv in zip(pushes, pvals):
                    os_ = os.path.join(td, f"c{ci}_{p_db}_s.wav")
                    oi_ = os.path.join(td, f"c{ci}_{p_db}_i.wav")
                    om_ = os.path.join(td, f"c{ci}_{p_db}_m.wav")
                    ns_k = SimpleNamespace(cand_set=[f"{pname}={pv}"], cand_text=[], cand_trim_db=0.0, cand_pre=None, cand_post=None)
                    dev_k = B.Device(dev_spec, "cand", ns_k)
                    dev_k.render([(base_s, os_), (base_i, oi_), (base_m, om_)], rate, lambda m: None)
                    dev.reported_latency = dev_k.reported_latency
                    ys, _ = B.read_wav(os_)
                    yi, _ = B.read_wav(oi_)
                    ym, _ = B.read_wav(om_)
                    steps.append(_analyze_limiter_step(ys, yi, ym, rate, p_db))

            results.append({
                "label": label,
                "spec": dev.spec,
                "latency_samples": int(dev.reported_latency or 0),
                "steps": steps,
            })

    out_json = os.path.join(out_dir, "limiter-stress.json")
    out_md = os.path.join(out_dir, "LIMITER-STRESS.md")
    out_png = os.path.join(out_dir, "limiter-stress.png")
    payload = {"bench": "0.12.0", "rate": rate, "pushes_db": list(pushes), "candidates": results}
    json.dump(payload, open(out_json, "w"), indent=2)
    _draw_limiter_plot(results, list(pushes), out_png)

    L = ["# AIM Benchmark 0.12.0 — Limiter Stress Report", "", f"Sample rate `{rate} Hz`, pushes `{list(pushes)} dB`.", ""]
    for r in results:
        L += [
            f"## {r['label']} (Latency `{r['latency_samples']} smp`)",
            "| Push (dB) | Sine Fund (dBFS) | Sine THD (%) | H3 (dBc) | Sample Pk | 4x True Pk | SMPTE IMD (%) | Music RMS | Music TP | Crest (dB) |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for s in r["steps"]:
            L.append(
                f"| +{s['push_db']:g} | {s['sine_fund_dbfs']:+.2f} | {s['sine_thd_pct']:.3f}% | {s['sine_h3_dbc']:+.1f} | "
                f"{s['sine_sample_pk_dbfs']:+.2f} | {s['sine_true_pk_dbfs']:+.2f} | {s['smpte_imd_pct']:.3f}% | "
                f"{s['music_rms_dbfs']:+.2f} | {s['music_true_pk_dbfs']:+.2f} | {s['music_crest_db']:.2f} |"
            )
        L.append("")
    open(out_md, "w").write("\n".join(L))
    return payload


def main_doctor(argv):
    ap = argparse.ArgumentParser(prog="aim-bench doctor", description="Standalone Plugin Doctor open-state, module-toggle & input-trim baseline auditor")
    ap.add_argument("device", help="plugin:/path.vst3, path.vst3/.component, or builtin:identity")
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["clean-init", "character-allowed"], default="clean-init")
    ap.add_argument("--rate", type=int, default=48000)
    ap.add_argument("--set", dest="sets", action="append", default=[])
    ap.add_argument("--text", dest="texts", action="append", default=[])
    ap.add_argument("--probe-modules", action="store_true")
    ap.add_argument("--modules", help="comma-separated explicit module parameter names")
    ap.add_argument("--module-filter", help="regex filter on module names")
    ap.add_argument("--max-modules", type=int, default=40)
    ap.add_argument("--max-gain-db", type=float)
    ap.add_argument("--max-dev-db", type=float)
    ap.add_argument("--max-thd-db", type=float)
    ap.add_argument("--max-noise-dbfs", type=float)
    ap.add_argument("--max-module-jump-db", type=float, default=0.5)
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args(argv)
    res = audit_doctor(
        a.device, a.out, mode=a.mode, rate=a.rate, sets=a.sets, texts=a.texts,
        probe_modules=a.probe_modules, modules=a.modules, module_filter=a.module_filter,
        max_modules=a.max_modules, max_gain_db=a.max_gain_db, max_dev_db=a.max_dev_db,
        max_thd_db=a.max_thd_db, max_noise_dbfs=a.max_noise_dbfs,
        max_module_jump_db=a.max_module_jump_db, strict=a.strict,
    )
    print(res["summary"])
    for e in res["errors"]:
        print("  FAIL:", e)
    for w in res["warnings"]:
        print("  WARN:", w)
    print(f"Report: {os.path.join(a.out, 'DOCTOR.md')}")
    return 0 if res["passed"] else 1


def main_limiter_stress(argv):
    ap = argparse.ArgumentParser(prog="aim-bench limiter-stress", description="Multi-candidate limiter saturation, IMD & true-peak stress bench")
    ap.add_argument("--cand", action="append", required=True, help="Label|plugin:/path|set:K=V...")
    ap.add_argument("--out", required=True)
    ap.add_argument("--rate", type=int, default=48000)
    ap.add_argument("--pushes", default="0,3,6,9,12,15")
    ap.add_argument("--music", default="")
    a = ap.parse_args(argv)
    pushes = [float(x) for x in a.pushes.split(",") if x.strip()]
    res = run_limiter_stress(a.cand, a.out, rate=a.rate, pushes=pushes, music_wav=a.music or None)
    for r in res["candidates"]:
        s0, s12 = r["steps"][0], r["steps"][min(4, len(r["steps"]) - 1)]
        print(f"{r['label']:32s} lat={r['latency_samples']:4d} | @+0dB THD={s0['sine_thd_pct']:.2f}% IMD={s0['smpte_imd_pct']:.2f}% | @+{s12['push_db']:g}dB THD={s12['sine_thd_pct']:.2f}% IMD={s12['smpte_imd_pct']:.2f}% MusRMS={s12['music_rms_dbfs']:+.1f}dB TP={s12['music_true_pk_dbfs']:+.2f}dB")
    print(f"Report: {os.path.join(a.out, 'LIMITER-STRESS.md')}")
    return 0


# ------------------------------------------------------------------ Anti-Aliasing & Oversampling + ALIAS SHIFT Audit

_ALIAS_NONLINEAR_RX = re.compile(
    r"\b(?:std::)?tanh[fl]?\b|softClip|hardClip|saturat|distort|waveshap|wavefold|clipper|diode|triode|bitcrush|"
    r"Tape(?:Sat|Drive)|Tube(?:Sat|Drive)|juce::dsp::WaveShaper",
    re.I,
)
_ALIAS_OS_SRC_RX = re.compile(r"\bOversampler\b|DaneAudio::Oversample|juce::dsp::Oversampling|\bosLive\b|\boversampl", re.I)
_ALIAS_SHIFT_SRC_RX = re.compile(r"\bAliasShift\b|\baliasShift\b|ALIAS SHIFT")
_ALIAS_OS_PARAM_RX = re.compile(r"\b(?:oversampl\w*|os\s*live)\b", re.I)
_ALIAS_OS_IGNORE_RX = re.compile(r"render|filter|classic|mode|phase", re.I)
_ALIAS_SHIFT_PARAM_RX = re.compile(r"\balias\s*shift\b", re.I)


def _measure_tone_aliasing(x, hz, sr):
    """Measure non-harmonic aliased energy (< 20 kHz) and THD in dBc using a 4-term Blackman-Harris FFT."""
    N = 1 << 15
    if len(x) < N:
        pad = np.zeros(N, dtype=np.float64)
        pad[:len(x)] = np.asarray(x, dtype=np.float64)
        seg = pad
    else:
        seg = np.asarray(x[-N:], dtype=np.float64)
    p = 2.0 * math.pi * np.arange(N, dtype=np.float64) / float(N)
    w = 0.35875 - 0.48829 * np.cos(p) + 0.14128 * np.cos(2.0 * p) - 0.01168 * np.cos(3.0 * p)
    spec = np.fft.rfft(seg * w)
    mag2 = np.abs(spec) ** 2
    df = float(sr) / float(N)
    win_hz = 8.0 * df

    freqs = np.arange(len(mag2), dtype=np.float64) * df
    mask_valid = np.arange(len(mag2)) >= 4
    fund_mask = mask_valid & (np.abs(freqs - hz) <= win_hz)
    fund_e = float(np.sum(mag2[fund_mask]))
    if fund_e <= 1e-30:
        return -200.0, -200.0, -200.0

    # Harmonics in baseband (k >= 2, fk < 20 kHz) vs non-harmonic aliased bins (< 20 kHz)
    harm_mask = np.zeros_like(mask_valid)
    k = 2
    while k * hz < min(20000.0, 0.49 * sr):
        harm_mask |= (np.abs(freqs - k * hz) <= win_hz)
        k += 1
    alias_mask = mask_valid & (~fund_mask) & (~harm_mask) & (freqs < min(20000.0, 0.48 * sr))
    alias_e = float(np.sum(mag2[alias_mask]))
    harm_e = float(np.sum(mag2[harm_mask]))

    w_sum = float(np.sum(w))
    fund_dbfs = _db(2.0 * math.sqrt(fund_e) / max(w_sum, 1e-12))
    alias_dbc = 10.0 * math.log10(alias_e / fund_e + 1e-30)
    thd_dbc = 10.0 * math.log10(harm_e / fund_e + 1e-30)
    return round(alias_dbc, 2), round(thd_dbc, 2), round(fund_dbfs, 2)


def _measure_ccif_imd(x, f1, f2, sr):
    """Measure CCIF 19+20 kHz difference (1 kHz) and third-order (18 kHz) IMD products in dBc."""
    N = 1 << 15
    seg = np.asarray(x[-N:] if len(x) >= N else np.pad(x, (0, N - len(x))), dtype=np.float64)
    p = 2.0 * math.pi * np.arange(N, dtype=np.float64) / float(N)
    w = 0.35875 - 0.48829 * np.cos(p) + 0.14128 * np.cos(2.0 * p) - 0.01168 * np.cos(3.0 * p)
    mag2 = np.abs(np.fft.rfft(seg * w)) ** 2
    df = float(sr) / float(N)
    freqs = np.arange(len(mag2), dtype=np.float64) * df
    win_hz = 8.0 * df

    def band(fc):
        return float(np.sum(mag2[np.abs(freqs - fc) <= win_hz]))

    ref_e = max(band(f1) + band(f2), 1e-30)
    d2_dbc = 10.0 * math.log10(band(abs(f2 - f1)) / ref_e + 1e-30)
    d3_dbc = 10.0 * math.log10(band(abs(2.0 * f1 - f2)) / ref_e + 1e-30)
    return {"d2_1k_dbc": round(d2_dbc, 2), "d3_18k_dbc": round(d3_dbc, 2)}


def _scan_source_oversampling(source_dir):
    info = {
        "scanned": False,
        "files_checked": 0,
        "has_nonlinear_dsp": False,
        "has_oversampler": False,
        "has_alias_shift": False,
        "nonlinear_hits": [],
        "oversample_hits": [],
        "alias_shift_hits": [],
    }
    if not source_dir or not os.path.isdir(source_dir):
        return info
    info["scanned"] = True
    exts = (".h", ".hpp", ".c", ".cpp", ".cc", ".mm", ".inc")
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "build", "Builds", "CMakeFiles", "ThirdParty", "_deps")]
        for fn in sorted(files):
            if not fn.endswith(exts):
                continue
            fp = os.path.join(root, fn)
            try:
                txt = open(fp, "r", errors="replace").read()
            except OSError:
                continue
            info["files_checked"] += 1
            rel = os.path.relpath(fp, source_dir)
            if _ALIAS_NONLINEAR_RX.search(txt):
                info["has_nonlinear_dsp"] = True
                if len(info["nonlinear_hits"]) < 8:
                    info["nonlinear_hits"].append(rel)
            if _ALIAS_OS_SRC_RX.search(txt):
                info["has_oversampler"] = True
                if len(info["oversample_hits"]) < 8:
                    info["oversample_hits"].append(rel)
            if _ALIAS_SHIFT_SRC_RX.search(txt):
                info["has_alias_shift"] = True
                if len(info["alias_shift_hits"]) < 8:
                    info["alias_shift_hits"].append(rel)
    return info


def _draw_aliasing_sheet(res, png_path):
    img = Image.new("RGB", (1280, 520), (18, 19, 23))
    dr = ImageDraw.Draw(img)
    ft = ImageFont.load_default()
    dr.rectangle([0, 0, 1280, 44], fill=(26, 28, 34))
    badge_col = (72, 198, 122) if res["passed"] else (236, 86, 86)
    dr.text((18, 14), f"AIM Benchmark 0.12.0 -- Anti-Aliasing & Oversampling Audit | {res['device']}", fill=(235, 238, 244), font=ft)
    dr.rectangle([1145, 9, 1262, 35], fill=badge_col)
    dr.text((1178, 16), "PASS" if res["passed"] else "FAIL", fill=(16, 18, 22), font=ft)

    # Panel 1: Aliasing bar chart across Baseline / OS Only / OS + ALIAS SHIFT
    dr.rectangle([20, 62, 650, 496], fill=(24, 26, 32), outline=(48, 52, 62))
    dr.text((34, 72), "Worst Folded Aliasing (5 kHz & 10 kHz @ -1 dBFS, lower = cleaner)", fill=(216, 220, 228), font=ft)
    px0, py0, px1, py1 = 80, 108, 624, 444
    dr.rectangle([px0, py0, px1, py1], fill=(16, 18, 22), outline=(42, 45, 54))

    def map_y(dbc):
        c = max(-120.0, min(0.0, dbc))
        return py0 + (0.0 - c) / 120.0 * (py1 - py0)

    for dbc in (-20, -40, -60, -70, -90, -110):
        ty = map_y(dbc)
        col = (210, 95, 78) if dbc == int(round(res["max_alias_dbc"])) else (34, 37, 44)
        dr.line([px0, ty, px1, ty], fill=col, width=1)
        dr.text((28, ty - 6), f"{dbc}dB", fill=(150, 156, 168), font=ft)

    cols = [(res["baseline"], "Baseline", (242, 165, 68))]
    if res.get("os_only"):
        cols.append((res["os_only"], f"OS {res.get('os_test_choice', 'ON')}", (86, 188, 248)))
    if res.get("os_plus_as"):
        cols.append((res["os_plus_as"], "OS + ALIAS SHIFT", (102, 222, 146)))

    bw = (px1 - px0) / max(1, len(cols))
    for i, (row, lbl, fill) in enumerate(cols):
        val = row["worst_alias_dbc"]
        bx0 = px0 + i * bw + bw * 0.24
        bx1 = bx0 + bw * 0.52
        ty = map_y(val)
        dr.rectangle([bx0, ty, bx1, py1], fill=fill)
        dr.text((bx0 + 2, max(py0 + 4, ty - 14)), f"{val:.1f} dBc", fill=(235, 238, 244), font=ft)
        dr.text((bx0 + 2, py1 + 10), f"{lbl} ({row['latency_samples']} smp)", fill=(200, 206, 218), font=ft)

    # Panel 2: Summary & findings
    dr.rectangle([668, 62, 1260, 496], fill=(24, 26, 32), outline=(48, 52, 62))
    dr.text((682, 72), "Audit Findings & Oversampling / ALIAS SHIFT Status", fill=(216, 220, 228), font=ft)
    cy = 104
    summary_lines = [
        (f"Sample Rate: {res['rate']} Hz  |  Threshold: <= {res['max_alias_dbc']:.1f} dBc", (220, 225, 232)),
        (f"Baseline: 5k={res['baseline']['alias_5k_dbc']:+.1f} dBc, 10k={res['baseline']['alias_10k_dbc']:+.1f} dBc, CCIF d2={res['baseline']['ccif']['d2_1k_dbc']:+.1f} dBc, lat={res['baseline']['latency_samples']} smp", (220, 225, 232)),
        (f"Detected Oversample Param: {res.get('os_param_name') or 'NONE'} (default={res.get('os_default_text') or '-'})", (175, 205, 240)),
        (f"Detected Alias Shift Param: {res.get('as_param_name') or 'NONE'}", (175, 205, 240)),
    ]
    if res.get("os_only"):
        summary_lines.append((f"OS Only ({res.get('os_test_choice')}): worst={res['os_only']['worst_alias_dbc']:+.1f} dBc, lat={res['os_only']['latency_samples']} smp", (120, 205, 250)))
    if res.get("os_plus_as"):
        delta = res["os_plus_as"]["worst_alias_dbc"] - res["os_only"]["worst_alias_dbc"]
        summary_lines.append((f"OS + ALIAS SHIFT: worst={res['os_plus_as']['worst_alias_dbc']:+.1f} dBc ({delta:+.1f} dB extra), lat={res['os_plus_as']['latency_samples']} smp", (120, 225, 155)))
    for e in res["errors"][:8]:
        summary_lines.append(("FAIL: " + e[:72], (242, 95, 95)))
    for w in res["warnings"][:6]:
        summary_lines.append(("WARN: " + w[:72], (246, 188, 76)))
    for txt, col in summary_lines:
        if cy > 476:
            break
        dr.text((682, cy), txt, fill=col, font=ft)
        cy += 22
    img.save(png_path)


def audit_aliasing(
    device,
    out_dir,
    rate=48000,
    sets=None,
    texts=None,
    source_dir=None,
    max_alias_dbc=-70.0,
    require_oversampling=False,
    allow_default_on=False,
    accepted_no_oversample=False,
    os_test_text="4x",
):
    """Audit high-frequency aliasing, Oversampling + ALIAS SHIFT presence, zero-cost OFF state, and latency parity."""
    B = _bench()
    os.makedirs(out_dir, exist_ok=True)
    spec = _normalize_device_spec(device)
    base_sets = list(sets or [])
    base_texts = list(texts or [])

    with tempfile.TemporaryDirectory() as td:
        dur = 1.2
        t = np.arange(int(round(dur * rate)), dtype=np.float64) / float(rate)
        amp1 = 10.0 ** (-1.0 / 20.0)
        amp_ccif = 10.0 ** (-6.0 / 20.0)
        s5k = np.stack([amp1 * np.sin(2.0 * math.pi * 5003.0 * t)] * 2, axis=1)
        s10k = np.stack([amp1 * np.sin(2.0 * math.pi * 10007.0 * t)] * 2, axis=1)
        ccif_sig = amp_ccif * (np.sin(2.0 * math.pi * 19000.0 * t) + np.sin(2.0 * math.pi * 20000.0 * t))
        s_ccif = np.stack([ccif_sig, ccif_sig], axis=1)

        in_5k = os.path.join(td, "in_5k.wav")
        in_10k = os.path.join(td, "in_10k.wav")
        in_ccif = os.path.join(td, "in_ccif.wav")
        B.write_wav(in_5k, s5k, rate)
        B.write_wav(in_10k, s10k, rate)
        B.write_wav(in_ccif, s_ccif, rate)

        def render_and_measure(tag, extra_sets=None, extra_texts=None):
            ns = SimpleNamespace(
                cand_set=base_sets + list(extra_sets or []),
                cand_text=base_texts + list(extra_texts or []),
                cand_trim_db=0.0, cand_pre=None, cand_post=None,
            )
            dev = B.Device(spec, "cand", ns)
            o5 = os.path.join(td, f"{tag}_5k.wav")
            o10 = os.path.join(td, f"{tag}_10k.wav")
            oc = os.path.join(td, f"{tag}_ccif.wav")
            dev.render([(in_5k, o5), (in_10k, o10), (in_ccif, oc)], rate, lambda m: None)
            y5, _ = B.read_wav(o5)
            y10, _ = B.read_wav(o10)
            yc, _ = B.read_wav(oc)
            a5, thd5, f5 = _measure_tone_aliasing(y5[:, 0], 5003.0, rate)
            a10, thd10, f10 = _measure_tone_aliasing(y10[:, 0], 10007.0, rate)
            cc = _measure_ccif_imd(yc[:, 0], 19000.0, 20000.0, rate)
            return dev, {
                "alias_5k_dbc": a5,
                "alias_10k_dbc": a10,
                "worst_alias_dbc": round(max(a5, a10), 2),
                "thd_5k_dbc": thd5,
                "thd_10k_dbc": thd10,
                "fund_5k_dbfs": f5,
                "fund_10k_dbfs": f10,
                "ccif": cc,
                "latency_samples": int(dev.reported_latency or 0),
            }

        dev0, base_row = render_and_measure("base")
        os_param = None
        as_param = None
        plist = []
        if dev0.kind == "plugin":
            plist = _list_plugin_params(dev0.arg).get("parameters") or []
            exact_os = [p for p in plist if p["name"].strip().lower() in ("oversample", "oversampling", "os live", "os")]
            other_os = [p for p in plist if _ALIAS_OS_PARAM_RX.search(p["name"]) and not _ALIAS_OS_IGNORE_RX.search(p["name"])]
            os_param = exact_os[0] if exact_os else (other_os[0] if other_os else None)
            exact_as = [p for p in plist if p["name"].strip().lower() in ("alias shift", "aliasshift")]
            other_as = [p for p in plist if _ALIAS_SHIFT_PARAM_RX.search(p["name"])]
            as_param = exact_as[0] if exact_as else (other_as[0] if other_as else None)

        os_only_row = None
        os_as_row = None
        chosen_os_label = os_test_text
        if os_param is not None:
            scale = [str(s) for s in (os_param.get("scale") or [])]
            extra_os_sets, extra_os_texts = [], []
            if scale:
                picks = [s for s in scale if re.search(r"\b4x\b", s, re.I)] or [s for s in scale if re.search(r"\b(?:2x|8x|on|high)\b", s, re.I)]
                chosen_os_label = picks[0] if picks else scale[min(len(scale) - 1, max(1, len(scale) // 2))]
                extra_os_texts = [f"{os_param['name']}={chosen_os_label}"]
            else:
                extra_os_sets = [f"{os_param['index']}=0.67"]
                chosen_os_label = "ON"

            as_off_sets = [f"{as_param['index']}=0"] if as_param is not None else []
            as_on_sets = [f"{as_param['index']}=1"] if as_param is not None else []
            _, os_only_row = render_and_measure("os_only", extra_sets=extra_os_sets + as_off_sets, extra_texts=extra_os_texts)
            if as_param is not None:
                _, os_as_row = render_and_measure("os_as", extra_sets=extra_os_sets + as_on_sets, extra_texts=extra_os_texts)

    src_info = _scan_source_oversampling(source_dir)
    errors, warnings = [], []
    worst = base_row["worst_alias_dbc"]

    # Source checks
    if src_info["scanned"] and not accepted_no_oversample:
        if src_info["has_oversampler"] and not src_info["has_alias_shift"]:
            errors.append(
                f"MISSING_ALIAS_SHIFT: Source has oversampling ({', '.join(src_info['oversample_hits'][:3])}) without ALIAS SHIFT (Dane standard requires Oversampler.h + AliasShift.h)"
            )
        if require_oversampling and src_info["has_nonlinear_dsp"] and not src_info["has_oversampler"]:
            errors.append(
                f"MISSING_OVERSAMPLING: Source uses nonlinear DSP ({', '.join(src_info['nonlinear_hits'][:3])}) without Oversampler + ALIAS SHIFT"
            )
        elif src_info["has_nonlinear_dsp"] and not src_info["has_oversampler"]:
            warnings.append(
                f"Nonlinear DSP detected in source ({', '.join(src_info['nonlinear_hits'][:3])}) without Oversampler.h + AliasShift.h"
            )

    # Plugin parameter + toggle checks
    if dev0.kind == "plugin":
        if os_param is not None and as_param is None:
            errors.append(f"MISSING_ALIAS_SHIFT: Plugin exposes oversampling param '{os_param['name']}' without an 'Alias Shift' control")
        if os_param is not None and not allow_default_on:
            dtxt = str(os_param.get("text") or "").strip().lower()
            dval = float(os_param.get("default") or 0.0)
            if dval > 0.01 and dtxt not in ("off", "1x", "none", "bypass", "disabled"):
                errors.append(f"OVERSAMPLE_DEFAULT_NOT_OFF: '{os_param['name']}' defaults to '{os_param.get('text')}' ({dval:.2f}) instead of OFF")
        if os_only_row is not None:
            add_lat = os_only_row["latency_samples"] - base_row["latency_samples"]
            if add_lat > 32:
                warnings.append(f"Oversampling adds {add_lat} samples ({add_lat*1000.0/rate:.2f} ms); Dane Min-Phase Oversampler + AliasShift adds 7 smp (0.15 ms)")
            if os_as_row is not None and os_as_row["latency_samples"] != os_only_row["latency_samples"]:
                errors.append(
                    f"ALIAS_SHIFT_LATENCY_MISMATCH: OS only latency={os_only_row['latency_samples']} smp vs OS + ALIAS SHIFT={os_as_row['latency_samples']} smp"
                )
            if worst > -80.0:
                if os_only_row["worst_alias_dbc"] > worst - 3.0 and os_only_row["worst_alias_dbc"] > -80.0:
                    errors.append(
                        f"OVERSAMPLE_NO_EFFECT: '{os_param['name']}'={chosen_os_label} barely reduced aliasing ({worst:+.1f} -> {os_only_row['worst_alias_dbc']:+.1f} dBc)"
                    )
                if os_as_row is not None and os_as_row["worst_alias_dbc"] > os_only_row["worst_alias_dbc"] + 0.5 and os_as_row["worst_alias_dbc"] > -85.0:
                    errors.append(
                        f"ALIAS_SHIFT_WORSE: ALIAS SHIFT degraded aliasing ({os_only_row['worst_alias_dbc']:+.1f} -> {os_as_row['worst_alias_dbc']:+.1f} dBc)"
                    )

    # Measured baseline aliasing threshold check
    if worst > max_alias_dbc and not accepted_no_oversample:
        if os_param is None:
            if dev0.kind == "plugin":
                errors.append(f"MISSING_OVERSAMPLING: Measured aliasing {worst:+.1f} dBc exceeds {max_alias_dbc:+.1f} dBc and plugin has no Oversampling + ALIAS SHIFT control")
            else:
                errors.append(f"HIGH_ALIASING: Measured aliasing {worst:+.1f} dBc exceeds {max_alias_dbc:+.1f} dBc")
        elif os_as_row is not None and os_as_row["worst_alias_dbc"] > max_alias_dbc and os_only_row["worst_alias_dbc"] > max_alias_dbc:
            errors.append(
                f"HIGH_ALIASING_EVEN_WITH_OS: Baseline {worst:+.1f} dBc; with {chosen_os_label}+ALIAS SHIFT still {os_as_row['worst_alias_dbc']:+.1f} dBc (> {max_alias_dbc:+.1f} dBc)"
            )
        elif os_only_row is not None and os_as_row is None and os_only_row["worst_alias_dbc"] > max_alias_dbc:
            errors.append(f"HIGH_ALIASING_EVEN_WITH_OS: {chosen_os_label} still {os_only_row['worst_alias_dbc']:+.1f} dBc (> {max_alias_dbc:+.1f} dBc)")

    passed = len(errors) == 0
    if passed and os_param is not None and os_as_row is not None:
        summary = (
            f"PASS: base={worst:+.1f} dBc, {chosen_os_label}={os_only_row['worst_alias_dbc']:+.1f} dBc, "
            f"+ALIAS SHIFT={os_as_row['worst_alias_dbc']:+.1f} dBc (lat {os_only_row['latency_samples']}=={os_as_row['latency_samples']} smp)"
        )
    elif passed and worst <= -80.0 and os_param is None:
        summary = f"PASS: Linear / alias-free (worst={worst:+.1f} dBc)"
    elif passed:
        summary = f"PASS: aliasing={worst:+.1f} dBc (<= {max_alias_dbc:+.1f} dBc)"
    else:
        summary = f"FAIL ({len(errors)} errors): {errors[0]}"

    out_json = os.path.join(out_dir, "aliasing.json")
    out_md = os.path.join(out_dir, "ALIASING.md")
    out_png = os.path.join(out_dir, "aliasing-sheet.png")
    res = {
        "bench": "0.12.0",
        "device": spec,
        "rate": rate,
        "passed": passed,
        "summary": summary,
        "max_alias_dbc": max_alias_dbc,
        "os_param_name": os_param["name"] if os_param else None,
        "os_default_text": os_param.get("text") if os_param else None,
        "as_param_name": as_param["name"] if as_param else None,
        "os_test_choice": chosen_os_label,
        "baseline": base_row,
        "os_only": os_only_row,
        "os_plus_as": os_as_row,
        "source": src_info,
        "errors": errors,
        "warnings": warnings,
    }
    json.dump(res, open(out_json, "w"), indent=2)
    _draw_aliasing_sheet(res, out_png)
    L = [
        f"# AIM Benchmark 0.12.0 — Anti-Aliasing & Oversampling Audit: `{spec}`",
        "",
        f"**Result: {'PASS' if passed else 'FAIL'}** (`{summary}`)",
        "",
        "| State | Latency (smp) | 5 kHz Alias (dBc) | 10 kHz Alias (dBc) | Worst (dBc) | CCIF d2 (1 kHz) | CCIF d3 (18 kHz) |",
        "|---|---:|---:|---:|---:|---:|---:|",
        f"| Baseline (default) | {base_row['latency_samples']} | {base_row['alias_5k_dbc']:+.1f} | {base_row['alias_10k_dbc']:+.1f} | {base_row['worst_alias_dbc']:+.1f} | {base_row['ccif']['d2_1k_dbc']:+.1f} | {base_row['ccif']['d3_18k_dbc']:+.1f} |",
    ]
    if os_only_row:
        L.append(
            f"| Oversample `{chosen_os_label}` | {os_only_row['latency_samples']} | {os_only_row['alias_5k_dbc']:+.1f} | {os_only_row['alias_10k_dbc']:+.1f} | {os_only_row['worst_alias_dbc']:+.1f} | {os_only_row['ccif']['d2_1k_dbc']:+.1f} | {os_only_row['ccif']['d3_18k_dbc']:+.1f} |"
        )
    if os_as_row:
        L.append(
            f"| Oversample `{chosen_os_label}` + ALIAS SHIFT | {os_as_row['latency_samples']} | {os_as_row['alias_5k_dbc']:+.1f} | {os_as_row['alias_10k_dbc']:+.1f} | {os_as_row['worst_alias_dbc']:+.1f} | {os_as_row['ccif']['d2_1k_dbc']:+.1f} | {os_as_row['ccif']['d3_18k_dbc']:+.1f} |"
        )
    if errors or warnings:
        L += ["", "## Findings"]
        L += [f"- **FAIL**: {e}" for e in errors]
        L += [f"- **WARN**: {w}" for w in warnings]
    open(out_md, "w").write("\n".join(L) + "\n")
    return res


def main_aliasing(argv):
    ap = argparse.ArgumentParser(prog="aim-bench aliasing", description="Audit high-frequency aliasing, Oversampling + ALIAS SHIFT controls, and latency parity")
    ap.add_argument("device", help="plugin:/path.vst3, path.vst3/.component, or builtin:*")
    ap.add_argument("--out", required=True)
    ap.add_argument("--rate", type=int, default=48000)
    ap.add_argument("--set", dest="sets", action="append", default=[])
    ap.add_argument("--text", dest="texts", action="append", default=[])
    ap.add_argument("--source", default="")
    ap.add_argument("--max-alias-dbc", type=float, default=-70.0)
    ap.add_argument("--require-oversampling", action="store_true")
    ap.add_argument("--allow-default-on", action="store_true")
    ap.add_argument("--accepted-no-oversample", action="store_true")
    ap.add_argument("--os-test-text", default="4x")
    a = ap.parse_args(argv)
    res = audit_aliasing(
        a.device, a.out, rate=a.rate, sets=a.sets, texts=a.texts,
        source_dir=a.source or None, max_alias_dbc=a.max_alias_dbc,
        require_oversampling=a.require_oversampling, allow_default_on=a.allow_default_on,
        accepted_no_oversample=a.accepted_no_oversample, os_test_text=a.os_test_text,
    )
    print(res["summary"])
    for e in res["errors"]:
        print("  FAIL:", e)
    for w in res["warnings"]:
        print("  WARN:", w)
    print(f"Report: {os.path.join(a.out, 'ALIASING.md')}")
    return 0 if res["passed"] else 1
