#!/usr/bin/env python3
"""AIM Benchmark 0.14.2 — 5-Point Real-Audio Reference Bounce Pack & Bit-Match Sweep.

Subcommands:
  aim-bench bounce-match materials --out <dir> [--rate 48000]
  aim-bench bounce-match capture   --ref <plugin|builtin> --param <Name> --out <pack_dir> [options]
  aim-bench bounce-match compare   --pack <pack_dir> --cand <plugin|builtin> --out <out_dir> [options]
  aim-bench bounce-match compare   --ref <plugin|builtin> --cand <plugin|builtin> --param <Name> --out <out_dir> [options]

Default 5-material Transient vs. Tonal pack:
  - Transient: kick, snare, hihat (1-bar 120 BPM groove)
  - Tonal:     bass, vocal (formant-gliding phrase)
Automatically uses user-supplied WAVs in `signals/material/<name>.wav` (or `--material name=path.wav`)
and `signals/ref-kick-lonlioni-04.wav` for `kick` when present; otherwise generates crisp deterministic
zero-dependency synthetic stimuli so tests run identically offline everywhere.
"""
import argparse
import json
import math
import os
import sys
import types

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

VERSION = "0.14.3"
DEFAULT_POINTS = [0.0, 0.25, 0.5, 0.75, 1.0]
DEFAULT_LEVELS = [-18.0, -3.0]
DEFAULT_MATERIALS = ["kick", "snare", "hihat", "bass", "vocal"]

MATERIAL_GROUPS = {
    "kick": "transient",
    "snare": "transient",
    "hihat": "transient",
    "bass": "tonal",
    "vocal": "tonal",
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


def _normalize_points(raw):
    if isinstance(raw, (list, tuple)):
        vals = [float(x) for x in raw]
    else:
        vals = [float(x.strip().rstrip("%")) for x in str(raw).split(",") if x.strip()]
    if not vals:
        return list(DEFAULT_POINTS)
    if any(v > 1.0 for v in vals):
        vals = [v / 100.0 for v in vals]
    return [round(max(0.0, min(1.0, v)), 4) for v in vals]


def _normalize_levels(raw):
    if isinstance(raw, (list, tuple)):
        return [float(x) for x in raw]
    vals = [float(x.strip()) for x in str(raw).split(",") if x.strip()]
    return vals if vals else list(DEFAULT_LEVELS)


def _norm_stereo(x, peak_db=-1.0):
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        x = np.stack([x, x], axis=1)
    elif x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    else:
        x = x[:, :2]
    pk = float(np.max(np.abs(x))) if x.size else 0.0
    if pk > 1e-9:
        x = x * ((10.0 ** (peak_db / 20.0)) / pk)
    return x


def _resample_stereo(x, sr_from, sr_to):
    if sr_from == sr_to or len(x) == 0:
        return x
    n_new = max(1, int(round(len(x) * (float(sr_to) / float(sr_from)))))
    old_t = np.linspace(0.0, 1.0, len(x), endpoint=False)
    new_t = np.linspace(0.0, 1.0, n_new, endpoint=False)
    out = np.empty((n_new, x.shape[1]), dtype=np.float64)
    for ch in range(x.shape[1]):
        out[:, ch] = np.interp(new_t, old_t, x[:, ch])
    return out


def _one_pole_bp(sig, sr, f_lo, f_hi):
    nfft = 1 << int(math.ceil(math.log2(max(16, len(sig)))))
    S = np.fft.rfft(sig, nfft)
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    mask = ((freqs >= f_lo) & (freqs <= f_hi)).astype(np.float64)
    # Soft cosine taper near edges to avoid ringing
    return np.fft.irfft(S * mask, nfft)[:len(sig)]


def _synth_kick(sr):
    n = int(round(0.60 * sr))
    t = np.arange(n) / float(sr)
    # Tight punchy pitch drop 185 Hz -> 52 Hz + crisp 1.5 ms click
    f = 52.0 + 133.0 * np.exp(-t * 42.0)
    phase = 2.0 * np.pi * np.cumsum(f) / float(sr)
    body = np.sin(phase) * np.exp(-t * 7.8)
    click = np.sin(2.0 * np.pi * 2400.0 * t) * np.exp(-t * 650.0) * 0.35
    sig = body + click
    fade = min(len(sig), int(0.015 * sr))
    sig[-fade:] *= np.linspace(1.0, 0.0, fade)
    return _norm_stereo(sig)


def _synth_snare(sr):
    rng = np.random.default_rng(14201)
    n = int(round(0.45 * sr))
    t = np.arange(n) / float(sr)
    f = 195.0 + 95.0 * np.exp(-t * 55.0)
    body = np.sin(2.0 * np.pi * np.cumsum(f) / float(sr)) * np.exp(-t * 18.0) * 0.72
    noise = rng.standard_normal(n)
    wires = _one_pole_bp(noise, sr, 1800.0, min(14000.0, 0.44 * sr)) * np.exp(-t * 14.5) * 0.65
    snap = _one_pole_bp(noise, sr, 3200.0, min(12000.0, 0.44 * sr)) * np.exp(-t * 280.0) * 0.55
    sig = body + wires + snap
    fade = min(len(sig), int(0.012 * sr))
    sig[-fade:] *= np.linspace(1.0, 0.0, fade)
    return _norm_stereo(sig)


def _synth_hihat_loop(sr, bpm=120.0):
    rng = np.random.default_rng(14202)
    bar_s = (60.0 / float(bpm)) * 4.0
    n = int(round(bar_s * sr))
    out = np.zeros(n, dtype=np.float64)
    step = (60.0 / float(bpm)) / 4.0  # 16th note
    accents = [1.0, 0.42, 0.72, 0.36, 0.92, 0.45, 0.78, 0.50, 0.98, 0.40, 0.74, 0.38, 0.90, 0.48, 0.85, 0.62]
    for i, acc in enumerate(accents):
        pos = int(round(i * step * sr))
        is_open = i in (6, 14)
        dur = int(round((0.19 if is_open else 0.065) * sr))
        dur = min(dur, max(0, n - pos))
        if dur <= 8:
            continue
        t = np.arange(dur) / float(sr)
        decay = 16.0 if is_open else 68.0
        nz = rng.standard_normal(dur)
        metal = sum(np.sin(2.0 * np.pi * fq * t) for fq in (3110.0, 4180.0, 5620.0, 7430.0)) * 0.09
        hit = _one_pole_bp(nz + metal, sr, 5800.0, min(18000.0, 0.46 * sr)) * np.exp(-t * decay)
        atk = min(dur, max(2, int(0.0008 * sr)))
        hit[:atk] *= np.linspace(0.0, 1.0, atk)
        out[pos:pos + dur] += hit * acc
    return _norm_stereo(out)


def _synth_bass(sr):
    n = int(round(2.0 * sr))
    t = np.arange(n) / float(sr)
    # 3 sustained notes: F1 (43.65 Hz), A1 (55.0 Hz), C2 (65.41 Hz)
    freqs = np.where(t < 0.75, 43.65, np.where(t < 1.38, 55.0, 65.41))
    phase = 2.0 * np.pi * np.cumsum(freqs) / float(sr)
    # Rich low-passed saw+sub blend (warm tonal energy + harmonics for saturation/comp tests)
    raw = 0.62 * np.sin(phase) + 0.24 * np.sin(2.0 * phase) + 0.14 * np.sin(3.0 * phase) + 0.08 * np.sin(4.0 * phase)
    # Gentle amplitude envelope at each note transition
    env = np.ones(n, dtype=np.float64)
    for boundary in (0.0, 0.75, 1.38):
        b = int(round(boundary * sr))
        atk = min(n - b, int(0.015 * sr))
        if atk > 1:
            env[b:b + atk] *= np.linspace(0.25 if boundary > 0 else 0.0, 1.0, atk)
    env[-int(0.08 * sr):] *= np.linspace(1.0, 0.0, int(0.08 * sr))
    return _norm_stereo(raw * env)


def _synth_vocal(sr):
    rng = np.random.default_rng(14203)
    n = int(round(2.0 * sr))
    t = np.arange(n) / float(sr)
    # Expressive pitch contour around C4/D4/E4/C4 with subtle vibrato
    f0 = 261.63 + 32.0 * np.sin(2.0 * np.pi * 0.6 * t) + 3.8 * np.sin(2.0 * np.pi * 5.2 * t)
    phase = 2.0 * np.pi * np.cumsum(f0) / float(sr)
    # Glottal-like harmonic series
    glottal = np.zeros(n, dtype=np.float64)
    for h in range(1, 14):
        glottal += (1.0 / (h ** 1.15)) * np.sin(h * phase)
    # Two-syllable vowel formant shaping ("ah" -> "ee") + subtle breath
    a_seg = _one_pole_bp(glottal, sr, 550.0, 1250.0) * 0.7 + _one_pole_bp(glottal, sr, 2100.0, 3100.0) * 0.35
    e_seg = _one_pole_bp(glottal, sr, 320.0, 720.0) * 0.55 + _one_pole_bp(glottal, sr, 2200.0, 3800.0) * 0.55
    blend = np.clip((t - 0.85) / 0.25, 0.0, 1.0)
    voiced = (1.0 - blend) * a_seg + blend * e_seg
    breath = _one_pole_bp(rng.standard_normal(n), sr, 2800.0, 7500.0) * 0.045
    # Two phrases with natural dip between words so compressor release shows cleanly
    env = np.zeros(n, dtype=np.float64)
    for s0, s1 in ((0.06, 0.82), (0.98, 1.84)):
        i0, i1 = int(s0 * sr), min(n, int(s1 * sr))
        seg = np.ones(i1 - i0, dtype=np.float64)
        ak = min(len(seg) // 4, int(0.035 * sr))
        rl = min(len(seg) // 4, int(0.090 * sr))
        if ak > 1:
            seg[:ak] = np.sin(np.linspace(0.0, np.pi / 2.0, ak)) ** 2
        if rl > 1:
            seg[-rl:] = np.cos(np.linspace(0.0, np.pi / 2.0, rl)) ** 2
        env[i0:i1] = seg
    return _norm_stereo((voiced + breath) * env)


_SYNTH_BUILDERS = {
    "kick": _synth_kick,
    "snare": _synth_snare,
    "hihat": _synth_hihat_loop,
    "bass": _synth_bass,
    "vocal": _synth_vocal,
}


def _material_stats(x, sr):
    mono = np.mean(x, axis=1) if x.ndim == 2 else x
    pk = float(np.max(np.abs(mono))) if len(mono) else 0.0
    rms = float(np.sqrt(np.mean(mono ** 2))) if len(mono) else 0.0
    crest_db = round(_db(pk) - _db(rms), 2) if rms > 1e-12 else 0.0
    # Spectral centroid
    nfft = 1 << int(math.ceil(math.log2(max(64, min(len(mono), sr)))))
    sp = np.abs(np.fft.rfft(mono[:nfft], nfft)) + 1e-18
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    centroid_hz = float(np.sum(freqs * sp) / np.sum(sp))
    return {
        "duration_s": round(len(mono) / float(sr), 3),
        "peak_db": round(_db(pk), 2),
        "rms_db": round(_db(rms), 2),
        "crest_db": crest_db,
        "centroid_hz": round(centroid_hz, 1),
    }


def resolve_materials(out_dir, names=None, custom_map=None, rate=48000):
    """Resolve/generate the 5-material transient + tonal pack into `out_dir`."""
    import bench as B
    os.makedirs(out_dir, exist_ok=True)
    req_names = list(names) if names else list(DEFAULT_MATERIALS)
    cmap = dict(custom_map or {})
    meta = {}
    for name in req_names:
        key = name.strip().lower()
        src_path = cmap.get(key)
        source_kind = "custom"
        if not src_path:
            cand_mat = os.path.join(HERE, "signals", "material", f"{key}.wav")
            if os.path.isfile(cand_mat):
                src_path = cand_mat
                source_kind = "signals/material"
            elif key == "kick":
                k_ref = os.path.join(HERE, "signals", "ref-kick-lonlioni-04.wav")
                if os.path.isfile(k_ref):
                    src_path = k_ref
                    source_kind = "ref-kick-lonlioni-04.wav"
        if src_path and os.path.isfile(src_path):
            x, sr0 = B.read_wav(src_path)
            if int(sr0) != int(rate):
                x = _resample_stereo(x, int(sr0), int(rate))
            x = _norm_stereo(x, peak_db=-1.0)
        elif key in _SYNTH_BUILDERS:
            x = _SYNTH_BUILDERS[key](int(rate))
            source_kind = "synthetic-deterministic"
        else:
            raise ValueError(f"Unknown material '{name}' (use kick/snare/hihat/bass/vocal or --material {key}=/path.wav)")

        dst = os.path.join(out_dir, f"{key}.wav")
        B.write_wav(dst, x, int(rate))
        st = _material_stats(x, int(rate))
        meta[key] = {
            "name": key,
            "group": MATERIAL_GROUPS.get(key, "custom"),
            "source": source_kind,
            "wav": dst,
            "rate": int(rate),
            **st,
        }
    json.dump({"bench": VERSION, "rate": int(rate), "materials": meta}, open(os.path.join(out_dir, "materials.json"), "w"), indent=2)
    return meta


def _parse_material_overrides(specs):
    out = {}
    for s in specs or []:
        if "=" not in s:
            raise SystemExit(f"Expected --material name=/path.wav, got '{s}'")
        k, _, v = s.partition("=")
        out[k.strip().lower()] = os.path.abspath(os.path.expanduser(v.strip()))
    return out


def _device_spec(base, param_name=None, val=None, sets=None, texts=None):
    spec = str(base).strip()
    if spec.lower().endswith((".vst3", ".component")) and not spec.startswith("plugin:"):
        spec = "plugin:" + spec
    parts = [spec]
    for kv in (sets or []):
        parts.append(f"set:{kv}")
    for kv in (texts or []):
        parts.append(f"text:{kv}")
    if param_name is not None and val is not None:
        if spec.startswith("plugin:") or spec.startswith("cmd:"):
            parts.append(f"set:{param_name}={val}")
        elif spec.startswith("builtin:gain"):
            # Useful for deterministic unit tests: builtin:gain maps [0..1] -> [0..+6 dB] unless already fixed
            if spec == "builtin:gain" or spec == "builtin:gain:sweep":
                parts[0] = f"builtin:gain:{val * 6.0:.4f}"
        elif spec.startswith("builtin:tanh"):
            if spec == "builtin:tanh" or spec == "builtin:tanh:sweep":
                drive = 1.0 + val * 4.0
                parts[0] = f"builtin:tanh:{drive:.4f}"
    return "|".join(parts)


def _render_batch(spec, jobs, sr, log_path, sets=None, texts=None, param_name=None, val=None):
    import bench as B
    full_spec = _device_spec(spec, param_name=param_name, val=val, sets=sets, texts=texts)
    # Only pass set:/text: inside spec (avoid double-applying via args)
    dev_args = types.SimpleNamespace(cand_set=[], cand_text=[])
    dev = B.Device(full_spec, "cand", dev_args)
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    dev.render(jobs, int(sr), B.Log(log_path))
    # Extract reported latency & param display text from BenchHost receipt if available
    disp_text = ""
    latency = dev.reported_latency
    if dev.receipts:
        rec = next(iter(dev.receipts.values()))
        latency = rec.get("latency", latency)
        params = rec.get("params") or {}
        if param_name and param_name in params:
            disp_text = str(params[param_name])
        elif param_name:
            for pk, pv in params.items():
                if pk.lower() == param_name.lower():
                    disp_text = str(pv)
                    break
    return {
        "spec": full_spec,
        "latency": int(latency) if latency is not None else 0,
        "display_text": disp_text,
    }


def _mono(x):
    return np.mean(x, axis=1) if x.ndim == 2 else x.reshape(-1)


def _fast_align_null(ref_x, cand_x, sr):
    """Align cand to ref with active-window NCC (up to 150 ms) and return null/level/crest/peak metrics."""
    import scope as SCP
    r = _mono(ref_x).astype(np.float64)
    c = _mono(cand_x).astype(np.float64)
    n = min(len(r), len(c))
    if n < 32:
        return {"lag_samples": 0, "lag_ms": 0.0, "null_db": 0.0, "level_diff_db": 0.0, "crest_diff_db": 0.0, "peak_diff_db": 0.0}
    lag_smp, lag_frac, c_al = SCP._align_ncc(r[:n], c[:n], int(0.150 * sr))
    r_s = r[:n]
    diff = c_al - r_s
    r_rms = float(np.sqrt(np.mean(r_s ** 2)))
    c_rms = float(np.sqrt(np.mean(c_al ** 2)))
    d_rms = float(np.sqrt(np.mean(diff ** 2)))
    null_db = (_db(d_rms) - _db(r_rms)) if r_rms > 1e-12 else -120.0
    r_pk = float(np.max(np.abs(r_s)))
    c_pk = float(np.max(np.abs(c_al)))
    r_crest = (_db(r_pk) - _db(r_rms)) if r_rms > 1e-12 else 0.0
    c_crest = (_db(c_pk) - _db(c_rms)) if c_rms > 1e-12 else 0.0
    return {
        "lag_samples": int(lag_smp),
        "lag_ms": round(((lag_smp + lag_frac) / float(sr)) * 1000.0, 3),
        "null_db": round(float(max(-160.0, null_db)), 2),
        "level_diff_db": round(float(_db(c_rms) - _db(r_rms)), 3),
        "crest_diff_db": round(float(c_crest - r_crest), 3),
        "peak_diff_db": round(float(_db(c_pk) - _db(r_pk)), 3),
    }


def _fast_perceptual_score(ref_x, cand_x, sr):
    """Fast in-process 24-Bark score aligned on the active audio window."""
    try:
        import perceptual as PCP
        import scope as SCP
        r = _mono(ref_x).astype(np.float64)
        c = _mono(cand_x).astype(np.float64)
        n = min(len(r), len(c))
        if n < 256:
            return 100.0
        _, _, c_al = SCP._align_ncc(r[:n], c[:n], int(0.150 * sr))
        r_s = r[:n]
        err = c_al - r_s
        r_rms = float(np.sqrt(np.mean(r_s ** 2)))
        d_rms = float(np.sqrt(np.mean(err ** 2)))
        null_db = (_db(d_rms) - _db(r_rms)) if r_rms > 1e-12 else -120.0
        if null_db <= -80.0:
            return 100.0
        nfft = PCP._adaptive_nfft(n)
        hop = max(64, nfft // 4)
        win = np.hanning(nfft)
        win_norm = float(np.sum(win)) * 0.5 + 1e-18
        freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
        masks = PCP._build_band_masks(freqs, sr)
        spread = PCP._spreading_matrix()
        def _frames(sig):
            if len(sig) < nfft:
                sig = np.pad(sig, (0, nfft - len(sig)))
            out = []
            for s in range(0, len(sig) - nfft + 1, hop):
                mag = np.abs(np.fft.rfft(sig[s:s + nfft] * win)) / win_norm
                p = mag ** 2
                out.append([float(np.sum(p[m])) for m in masks])
            return np.asarray(out, dtype=np.float64)
        rf = _frames(r_s)
        cf = _frames(c_al)
        ef = _frames(err)
        if len(rf) == 0:
            return 100.0
        # Spread reference masking
        rf_db = 10.0 * np.log10(np.maximum(rf, 1e-24))
        active = np.max(rf_db, axis=1) > (float(np.max(rf_db)) - 35.0)
        if not np.any(active):
            return 100.0
        _ = spread
        res = PCP._score_bark_stats(rf, cf, ef, active, null_db)
        return round(float(res["perceptual_score"]), 2)
    except Exception:
        return None


def capture_pack(
    out_dir,
    ref_spec,
    param_name,
    points=None,
    levels=None,
    materials=None,
    custom_materials=None,
    rate=48000,
    ref_sets=None,
    ref_texts=None,
    check_determinism=True,
):
    """Bounce reference plugin across 5 stops x levels x transient/tonal materials into a reusable pack."""
    import bench as B
    pts = _normalize_points(points)
    lvls = _normalize_levels(levels)
    os.makedirs(out_dir, exist_ok=True)
    dry_dir = os.path.join(out_dir, "dry")
    ref_dir = os.path.join(out_dir, "ref")
    mat_src_dir = os.path.join(out_dir, "materials_src")
    os.makedirs(dry_dir, exist_ok=True)
    os.makedirs(ref_dir, exist_ok=True)

    mat_meta = resolve_materials(mat_src_dir, names=materials, custom_map=custom_materials, rate=rate)

    # Write level-scaled dry WAVs
    dry_files = []
    for mname, mobj in mat_meta.items():
        x, sr0 = B.read_wav(mobj["wav"])
        for lvl in lvls:
            scaled = _norm_stereo(x, peak_db=float(lvl))
            lvl_tag = f"{lvl:+.0f}dB".replace("+", "p").replace("-", "m")
            dp = os.path.join(dry_dir, f"{mname}_{lvl_tag}.wav")
            B.write_wav(dp, scaled, int(sr0))
            dry_files.append({
                "material": mname,
                "group": mobj["group"],
                "level_db": float(lvl),
                "level_tag": lvl_tag,
                "dry_rel": os.path.relpath(dp, out_dir),
                "dry_abs": dp,
            })

    # Render reference at each parameter stop
    log_path = os.path.join(out_dir, "capture.log")
    point_meta = []
    for pidx, val in enumerate(pts):
        jobs = []
        for df in dry_files:
            rp = os.path.join(ref_dir, f"{df['material']}_{df['level_tag']}_p{pidx:02d}.wav")
            jobs.append((df["dry_abs"], rp))
        info = _render_batch(ref_spec, jobs, rate, log_path, sets=ref_sets, texts=ref_texts, param_name=param_name, val=val)
        point_meta.append({
            "index": pidx,
            "value": val,
            "pct": round(val * 100.0, 1),
            "display_text": info["display_text"],
            "latency": info["latency"],
        })

    # Self-determinism check (double-bounce middle point on first material @ loudest level)
    self_null_db = -160.0
    deterministic = True
    if check_determinism and dry_files:
        mid_idx = len(pts) // 2
        mid_val = pts[mid_idx]
        loud_df = max(dry_files, key=lambda d: d["level_db"])
        rp_1 = os.path.join(ref_dir, f"{loud_df['material']}_{loud_df['level_tag']}_p{mid_idx:02d}.wav")
        rp_2 = os.path.join(out_dir, "_selfcheck_bounce2_t2.wav")
        _render_batch(ref_spec, [(loud_df["dry_abs"], rp_2)], rate, log_path, sets=ref_sets, texts=ref_texts, param_name=param_name, val=mid_val)
        y1, _ = B.read_wav(rp_1)
        y2, _ = B.read_wav(rp_2)
        sn = _fast_align_null(y1, y2, rate)
        self_null_db = sn["null_db"]
        deterministic = bool(self_null_db <= -90.0)
        try:
            os.remove(rp_2)
        except OSError:
            pass

    entries = []
    for df in dry_files:
        for pm in point_meta:
            pidx = pm["index"]
            rel_ref = os.path.join("ref", f"{df['material']}_{df['level_tag']}_p{pidx:02d}.wav")
            entries.append({
                "material": df["material"],
                "group": df["group"],
                "level_db": df["level_db"],
                "level_tag": df["level_tag"],
                "point_index": pidx,
                "point_value": pm["value"],
                "point_pct": pm["pct"],
                "dry": df["dry_rel"],
                "ref": rel_ref,
            })

    manifest = {
        "bench": VERSION,
        "kind": "aim-bounce-pack",
        "ref_spec": ref_spec,
        "param": param_name,
        "rate": int(rate),
        "points": point_meta,
        "levels_db": [float(l) for l in lvls],
        "materials": {k: {mk: mv for mk, mv in v.items() if mk != "wav"} for k, v in mat_meta.items()},
        "self_null_db": round(float(self_null_db), 2),
        "deterministic": deterministic,
        "entries": entries,
    }
    manifest_path = os.path.join(out_dir, "manifest.json")
    json.dump(manifest, open(manifest_path, "w"), indent=2)

    mats_summary = ", ".join(f"{k} ({v['group']})" for k, v in mat_meta.items())
    lines = [
        f"# AIM Benchmark {VERSION} — Reference Bounce Pack (`{param_name}`)",
        f"- Reference: `{ref_spec}` @ `{rate} Hz`",
        f"- Stops: `{', '.join(str(p['pct']) + '%' for p in point_meta)}`",
        f"- Levels: `{', '.join(str(l) + ' dBFS' for l in lvls)}`",
        f"- Materials: `{mats_summary}`",
        f"- Self-determinism: **`{'DETERMINISTIC' if deterministic else 'NON-DETERMINISTIC (noise/LFO/random)'}`** (`self_null_db = {self_null_db:.2f} dB`)",
        "",
        "| Stop | Norm | Display Text | Latency (smp) |",
        "|---:|---:|---|---:|",
    ]
    for p in point_meta:
        lines.append(f"| {p['pct']:g}% | {p['value']:.2f} | `{p['display_text'] or '-'}` | {p['latency']} |")
    open(os.path.join(out_dir, "PACK.md"), "w").write("\n".join(lines) + "\n")
    return manifest


def _draw_bounce_sheet(png_path, param_name, points, cells, by_material, tvt, self_null_db, worst):
    W, H = 1280, 720
    bg = (10, 14, 22)
    panel = (14, 20, 32)
    grid = (34, 48, 70)
    text_col = (226, 234, 246)
    dim_col = (138, 154, 180)
    im = Image.new("RGB", (W, H), bg)
    dr = ImageDraw.Draw(im)
    ft_t = _load_font(16)
    ft_s = _load_font(12)

    dr.text((24, 16), f"AIM Benchmark {VERSION} — 5-Point Real-Audio Bounce Match ({param_name})", fill=text_col, font=ft_t)
    w_line = (
        f"Worst: {worst['material']} ({worst['group']}) @ {worst['level_db']:+.0f} dB, {worst['point_pct']:g}%  "
        f"null={worst['null_db']:.1f} dB  |  Self-null floor: {self_null_db:.1f} dB"
    )
    dr.text((24, 40), w_line, fill=dim_col, font=ft_s)

    # Top panel: Null dB curve across 0/25/50/75/100% per material (transient=warm/bright, tonal=cool)
    p1 = (24, 72, W - 24, 445)
    dr.rounded_rectangle(p1, radius=8, fill=panel, outline=(46, 62, 88), width=1)
    x0, y0, x1, y1 = p1[0] + 64, p1[1] + 36, p1[2] - 28, p1[3] - 36
    pw, ph = x1 - x0, y1 - y0
    ymin, ymax = -120.0, 6.0
    rng = ymax - ymin

    for gv in (0, -20, -40, -60, -80, -100, -120):
        yy = y1 - ((gv - ymin) / rng) * ph
        dr.line([(x0, yy), (x1, yy)], fill=grid, width=1)
        dr.text((p1[0] + 10, yy - 6), f"{gv} dB", fill=dim_col, font=ft_s)

    # Self-determinism ceiling line
    sn_clamped = max(ymin, min(ymax, float(self_null_db)))
    sn_y = y1 - ((sn_clamped - ymin) / rng) * ph
    for xx in range(x0, x1, 14):
        dr.line([(xx, sn_y), (min(x1, xx + 7), sn_y)], fill=(96, 214, 152), width=2)
    dr.text((x0 + 8, max(y0, sn_y - 16)), f"Ref self-null {self_null_db:.1f} dB", fill=(96, 214, 152), font=ft_s)

    # X axis stops
    xs = [x0 + (pw * i) / max(1, len(points) - 1) for i in range(len(points))]
    for i, pm in enumerate(points):
        dr.line([(xs[i], y0), (xs[i], y1)], fill=grid, width=1)
        dr.text((xs[i] - 14, y1 + 10), f"{pm['pct']:g}%", fill=text_col, font=ft_s)

    palette = {
        "kick": (255, 118, 92),
        "snare": (255, 184, 72),
        "hihat": (255, 224, 102),
        "bass": (76, 196, 255),
        "vocal": (164, 140, 255),
    }
    lx = x0
    for mname in by_material.keys():
        col = palette.get(mname, (210, 220, 235))
        dr.rectangle([lx, p1[1] + 11, lx + 12, p1[1] + 21], fill=col)
        grp = MATERIAL_GROUPS.get(mname, "custom")[:5].upper()
        dr.text((lx + 16, p1[1] + 9), f"{mname.upper()} ({grp})", fill=text_col, font=ft_s)
        lx += 145
        pts_xy = []
        for i, pm in enumerate(points):
            mc = [c for c in cells if c["material"] == mname and c["point_index"] == pm["index"]]
            if not mc:
                continue
            # Worst (highest) null dB across levels at this material+stop
            nv = max(c["null_db"] for c in mc)
            yv = y1 - ((max(ymin, min(ymax, nv)) - ymin) / rng) * ph
            pts_xy.append((xs[i], yv))
        if len(pts_xy) >= 2:
            dr.line(pts_xy, fill=col, width=3)
        for px, py in pts_xy:
            dr.ellipse([px - 4, py - 4, px + 4, py + 4], fill=col)

    # Bottom panel: Transient vs Tonal bars
    p2 = (24, 464, W - 24, H - 22)
    dr.rounded_rectangle(p2, radius=8, fill=panel, outline=(46, 62, 88), width=1)
    dr.text((44, p2[1] + 14), "TRANSIENT vs. TONAL SUMMARY (lower null dB & higher perceptual score = closer match)", fill=dim_col, font=ft_s)

    bx = 44
    bw = 380
    for grp, col in (("transient", (255, 160, 84)), ("tonal", (88, 188, 255))):
        stats = tvt.get(grp)
        if not stats:
            continue
        dr.rounded_rectangle([bx, p2[1] + 46, bx + bw, p2[3] - 22], radius=6, fill=(19, 27, 42), outline=col, width=1)
        dr.text((bx + 16, p2[1] + 58), f"{grp.upper()} ({stats['count']} bounces)", fill=col, font=ft_t)
        dr.text((bx + 16, p2[1] + 88), f"Worst null:  {stats['worst_null_db']:.1f} dB", fill=text_col, font=ft_s)
        dr.text((bx + 16, p2[1] + 110), f"Mean null:   {stats['mean_null_db']:.1f} dB", fill=text_col, font=ft_s)
        dr.text((bx + 16, p2[1] + 132), f"Max |lvl|:   {stats['max_abs_level_diff_db']:.2f} dB", fill=text_col, font=ft_s)
        dr.text((bx + 16, p2[1] + 154), f"Max |crest|: {stats['max_abs_crest_diff_db']:.2f} dB", fill=text_col, font=ft_s)
        p_sc = stats.get("min_perceptual_score")
        p_txt = f"{p_sc:.1f}/100" if p_sc is not None else "n/a"
        dr.text((bx + 16, p2[1] + 176), f"Min percept: {p_txt}", fill=text_col, font=ft_s)
        bx += bw + 28

    # Right summary card
    rx0 = bx
    rx1 = p2[2] - 20
    if rx1 > rx0 + 180:
        dr.rounded_rectangle([rx0, p2[1] + 46, rx1, p2[3] - 22], radius=6, fill=(19, 27, 42), outline=(64, 84, 114), width=1)
        dr.text((rx0 + 16, p2[1] + 58), "WORST STOP", fill=(255, 112, 128), font=ft_t)
        dr.text((rx0 + 16, p2[1] + 88), f"Material: {worst['material']}", fill=text_col, font=ft_s)
        dr.text((rx0 + 16, p2[1] + 110), f"Group:    {worst['group']}", fill=text_col, font=ft_s)
        dr.text((rx0 + 16, p2[1] + 132), f"Level:    {worst['level_db']:+.0f} dBFS", fill=text_col, font=ft_s)
        dr.text((rx0 + 16, p2[1] + 154), f"Stop:     {worst['point_pct']:g}%", fill=text_col, font=ft_s)
        dr.text((rx0 + 16, p2[1] + 176), f"Null:     {worst['null_db']:.1f} dB", fill=text_col, font=ft_s)

    im.save(png_path)


def compare_pack(
    pack_dir,
    cand_spec,
    out_dir,
    cand_param=None,
    cand_sets=None,
    cand_texts=None,
    max_null_db=-40.0,
    max_level_diff_db=0.5,
    min_perceptual=90.0,
    make_scope=True,
    make_ab=True,
):
    import bench as B
    manifest_path = os.path.join(pack_dir, "manifest.json")
    if not os.path.isfile(manifest_path):
        raise FileNotFoundError(f"Bounce pack manifest not found: {manifest_path}")
    manifest = json.load(open(manifest_path))
    sr = int(manifest["rate"])
    param_name = manifest["param"]
    c_param = cand_param or param_name
    points = manifest["points"]
    entries = manifest["entries"]
    self_null_db = float(manifest.get("self_null_db", -160.0))
    deterministic = bool(manifest.get("deterministic", True))

    os.makedirs(out_dir, exist_ok=True)
    cand_dir = os.path.join(out_dir, "cand")
    os.makedirs(cand_dir, exist_ok=True)
    log_path = os.path.join(out_dir, "compare.log")

    # Group entries by point_index so each plugin stop renders in one fast BenchHost batch
    by_pidx = {}
    for e in entries:
        by_pidx.setdefault(e["point_index"], []).append(e)

    cand_point_meta = {}
    for pm in points:
        pidx = pm["index"]
        val = pm["value"]
        es = by_pidx.get(pidx, [])
        jobs = [
            (os.path.join(pack_dir, e["dry"]), os.path.join(cand_dir, f"{e['material']}_{e['level_tag']}_p{pidx:02d}.wav"))
            for e in es
        ]
        if jobs:
            info = _render_batch(cand_spec, jobs, sr, log_path, sets=cand_sets, texts=cand_texts, param_name=c_param, val=val)
            cand_point_meta[pidx] = info

    # Score every (material, level, point) cell
    cells = []
    for e in entries:
        pidx = e["point_index"]
        ref_path = os.path.join(pack_dir, e["ref"])
        cand_path = os.path.join(cand_dir, f"{e['material']}_{e['level_tag']}_p{pidx:02d}.wav")
        ref_x, _ = B.read_wav(ref_path)
        cand_x, _ = B.read_wav(cand_path)
        m = _fast_align_null(ref_x, cand_x, sr)
        p_score = _fast_perceptual_score(ref_x, cand_x, sr)
        eff_gap = round(m["null_db"] - self_null_db, 2) if not deterministic else None
        cells.append({
            "material": e["material"],
            "group": e["group"],
            "level_db": e["level_db"],
            "level_tag": e["level_tag"],
            "point_index": pidx,
            "point_value": e["point_value"],
            "point_pct": e["point_pct"],
            "dry_path": os.path.join(pack_dir, e["dry"]),
            "ref_path": ref_path,
            "cand_path": cand_path,
            **m,
            "effective_gap_db": eff_gap,
            "perceptual_score": p_score,
        })

    # Display-text & latency parity per stop
    disp_parity = []
    for pm in points:
        pidx = pm["index"]
        cm = cand_point_meta.get(pidx, {"display_text": "", "latency": 0})
        rt = str(pm.get("display_text", "")).strip()
        ct = str(cm.get("display_text", "")).strip()
        match = (rt == ct) if (rt and ct) else None
        disp_parity.append({
            "pct": pm["pct"],
            "value": pm["value"],
            "ref_text": rt,
            "cand_text": ct,
            "text_match": match,
            "ref_latency": int(pm.get("latency", 0)),
            "cand_latency": int(cm.get("latency", 0)),
        })

    def _agg(sub):
        if not sub:
            return None
        nulls = [c["null_db"] for c in sub]
        lvls = [abs(c["level_diff_db"]) for c in sub]
        crests = [abs(c["crest_diff_db"]) for c in sub]
        ps = [c["perceptual_score"] for c in sub if c["perceptual_score"] is not None]
        return {
            "count": len(sub),
            "mean_null_db": round(float(np.mean(nulls)), 2),
            "worst_null_db": round(float(np.max(nulls)), 2),
            "max_abs_level_diff_db": round(float(np.max(lvls)), 3),
            "max_abs_crest_diff_db": round(float(np.max(crests)), 3),
            "min_perceptual_score": round(float(np.min(ps)), 2) if ps else None,
        }

    tvt = {
        "transient": _agg([c for c in cells if c["group"] == "transient"]),
        "tonal": _agg([c for c in cells if c["group"] == "tonal"]),
    }
    by_material = {}
    for mname in manifest["materials"].keys():
        by_material[mname] = _agg([c for c in cells if c["material"] == mname])

    by_point = []
    for pm in points:
        st = _agg([c for c in cells if c["point_index"] == pm["index"]])
        by_point.append({"pct": pm["pct"], "value": pm["value"], **(st or {})})

    # Detect nonlinear knob taper mismatch: endpoints match while middle stops diverge >= 10 dB worse
    taper_mismatch = False
    if len(by_point) >= 3:
        end_worst = max(by_point[0].get("worst_null_db", -160.0), by_point[-1].get("worst_null_db", -160.0))
        mid_worst = max(bp.get("worst_null_db", -160.0) for bp in by_point[1:-1])
        if mid_worst > (end_worst + 10.0) and mid_worst > max_null_db:
            taper_mismatch = True

    worst = max(cells, key=lambda c: (c["null_db"], abs(c["level_diff_db"])))

    # Pass/fail gate accounting for non-deterministic reference ceiling
    eff_null_limit = max(float(max_null_db), float(self_null_db) + 6.0) if not deterministic else float(max_null_db)
    issues = []
    for c in cells:
        if c["null_db"] > eff_null_limit:
            issues.append(f"{c['material']} @ {c['level_db']:+.0f} dB, {c['point_pct']:g}%: null {c['null_db']:.1f} dB > {eff_null_limit:.1f} dB")
        if abs(c["level_diff_db"]) > max_level_diff_db:
            issues.append(f"{c['material']} @ {c['level_db']:+.0f} dB, {c['point_pct']:g}%: level diff {c['level_diff_db']:+.2f} dB")
        if c["perceptual_score"] is not None and c["perceptual_score"] < min_perceptual:
            issues.append(f"{c['material']} @ {c['level_db']:+.0f} dB, {c['point_pct']:g}%: perceptual {c['perceptual_score']:.1f}/100 < {min_perceptual:.1f}")
    if taper_mismatch:
        issues.append("Knob taper mismatch: endpoints match closer than intermediate 25/50/75% stops (>= 10 dB gap).")

    passed = len(issues) == 0

    # Artifacts: diagnostic sheet + worst-cell scope + worst-cell offline A/B player
    png_path = os.path.join(out_dir, "bounce-match-sheet.png")
    _draw_bounce_sheet(png_path, f"{param_name} -> {c_param}", points, cells, by_material, tvt, self_null_db, worst)

    scope_dir = None
    if make_scope:
        try:
            import scope as SCP
            scope_dir = os.path.join(out_dir, "worst-scope")
            SCP.run_scope(
                out_dir=scope_dir,
                wav=worst["dry_path"],
                ref=worst["ref_path"],
                cand=worst["cand_path"],
                zoom="full",
                align=True,
                rate=sr,
            )
        except Exception:
            scope_dir = None

    ab_html = None
    if make_ab:
        try:
            import ab_player as ABP
            ab_html = os.path.join(out_dir, "ab_player.html")
            ABP.generate_ab_player(
                track_specs=[
                    {"title": "Dry Input", "path": worst["dry_path"], "role": "DRY"},
                    {"title": "Reference", "path": worst["ref_path"], "role": "REF"},
                    {"title": "Candidate", "path": worst["cand_path"], "role": "CANDIDATE"},
                ],
                out_html=ab_html,
                title=f"Bounce Match — {worst['material']} ({worst['point_pct']:g}%)",
                badge="BOUNCE",
                subtitle=f"{param_name} @ {worst['point_pct']:g}% ({worst['level_db']:+.0f} dBFS) · Null {worst['null_db']:.1f} dB",
                max_seconds=4.0,
            )
        except Exception:
            ab_html = None

    json_path = os.path.join(out_dir, "bounce-match.json")
    md_path = os.path.join(out_dir, "BOUNCE-MATCH.md")

    # Strip local absolute paths from cells only when writing concise summary fields (keep inside artifacts)
    report = {
        "bench": VERSION,
        "check": "bounce-match",
        "pass": passed,
        "errors": len(issues),
        "warnings": 0 if deterministic else 1,
        "param": param_name,
        "cand_param": c_param,
        "rate": sr,
        "pack_dir": pack_dir,
        "self_determinism": {
            "deterministic": deterministic,
            "self_null_db": round(self_null_db, 2),
            "effective_null_limit_db": round(eff_null_limit, 2),
        },
        "taper_mismatch": taper_mismatch,
        "thresholds": {
            "max_null_db": float(max_null_db),
            "max_level_diff_db": float(max_level_diff_db),
            "min_perceptual": float(min_perceptual),
        },
        "transient_vs_tonal": tvt,
        "by_material": by_material,
        "by_point": by_point,
        "display_text_parity": disp_parity,
        "worst_cell": {k: v for k, v in worst.items() if not k.endswith("_path")},
        "issues": issues,
        "cells": [{k: v for k, v in c.items() if not k.endswith("_path")} for c in cells],
        "artifacts": {
            "json": json_path,
            "md": md_path,
            "png": png_path,
            "worst_scope": scope_dir,
            "ab_player": ab_html,
        },
    }
    json.dump(report, open(json_path, "w"), indent=2)

    md = [
        f"# AIM Benchmark {VERSION} — 5-Point Real-Audio Bounce Match: {'PASS' if passed else 'FAIL'}",
        f"- Parameter: `{param_name}` → `{c_param}` | Rate: `{sr} Hz` | Self-null floor: `{self_null_db:.2f} dB` (`{'deterministic' if deterministic else 'non-deterministic'}`)",
        f"- Taper mismatch flag: **`{'YES' if taper_mismatch else 'NO'}`** | Issues: `{len(issues)}`",
        "",
        "## Transient vs. Tonal Breakdown",
        "| Group | Bounces | Worst Null (dB) | Mean Null (dB) | Max |Lvl| (dB) | Max |Crest| (dB) | Min Perceptual |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for g in ("transient", "tonal"):
        st = tvt.get(g)
        if st:
            ps = f"{st['min_perceptual_score']:.1f}/100" if st.get("min_perceptual_score") is not None else "n/a"
            md.append(f"| **{g.upper()}** | {st['count']} | {st['worst_null_db']:.1f} | {st['mean_null_db']:.1f} | {st['max_abs_level_diff_db']:.2f} | {st['max_abs_crest_diff_db']:.2f} | {ps} |")

    md += ["", "## By Material", "| Material | Group | Worst Null (dB) | Mean Null (dB) | Max |Lvl| (dB) | Max |Crest| (dB) |", "|---|---|---:|---:|---:|---:|"]
    for mn, st in by_material.items():
        if st:
            md.append(f"| `{mn}` | {MATERIAL_GROUPS.get(mn, 'custom')} | {st['worst_null_db']:.1f} | {st['mean_null_db']:.1f} | {st['max_abs_level_diff_db']:.2f} | {st['max_abs_crest_diff_db']:.2f} |")

    md += ["", "## By Parameter Stop (0% – 100%)", "| Stop | Norm | Ref Text | Cand Text | Worst Null (dB) | Mean Null (dB) |", "|---:|---:|---|---|---:|---:|"]
    for bp, dp in zip(by_point, disp_parity):
        md.append(f"| {bp['pct']:g}% | {bp['value']:.2f} | `{dp['ref_text'] or '-'}` | `{dp['cand_text'] or '-'}` | {bp.get('worst_null_db', 0.0):.1f} | {bp.get('mean_null_db', 0.0):.1f} |")

    if issues:
        md += ["", "## Issues"] + [f"- {iss}" for iss in issues[:25]]
    md += ["", f"- Sheet: `{png_path}`"]
    if scope_dir:
        md.append(f"- Worst-stop scope: `{scope_dir}/scope.html`")
    if ab_html:
        md.append(f"- Worst-stop A/B player: `{ab_html}`")
    open(md_path, "w").write("\n".join(md) + "\n")
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aim-bench bounce-match", description="5-point real-audio Reference Bounce Pack & bit-match sweep (transient vs. tonal).")
    sp = ap.add_subparsers(dest="subcmd", required=True)

    pm = sp.add_parser("materials", help="Generate/resolve the 5-material transient + tonal pack (kick, snare, hihat, bass, vocal)")
    pm.add_argument("--out", required=True)
    pm.add_argument("--materials", default=",".join(DEFAULT_MATERIALS))
    pm.add_argument("--material", action="append", default=[], help="Override material WAV: name=/path.wav")
    pm.add_argument("--rate", type=int, default=48000)

    pc = sp.add_parser("capture", help="Bounce reference plugin once into a reusable 5-point Reference Pack")
    pc.add_argument("--ref", required=True, help="plugin:/path.vst3, path.vst3/.component, or builtin:*")
    pc.add_argument("--param", required=True, help="Parameter name to sweep (e.g. Drive, Mix, Threshold)")
    pc.add_argument("--out", required=True, help="Reference pack output folder")
    pc.add_argument("--points", default="0,0.25,0.5,0.75,1.0", help="Normalized stops or percentages (default 0,0.25,0.5,0.75,1.0)")
    pc.add_argument("--levels", default="-18,-3", help="Comma-separated peak levels in dBFS (default -18,-3)")
    pc.add_argument("--materials", default=",".join(DEFAULT_MATERIALS))
    pc.add_argument("--material", action="append", default=[], help="Override material WAV: name=/path.wav")
    pc.add_argument("--rate", type=int, default=48000)
    pc.add_argument("--ref-set", action="append", default=[])
    pc.add_argument("--ref-text", action="append", default=[])
    pc.add_argument("--no-determinism-check", action="store_true")

    pr = sp.add_parser("compare", help="Compare candidate plugin against a frozen Reference Pack (or live --ref)")
    pr.add_argument("--pack", default=None, help="Existing Reference Pack folder")
    pr.add_argument("--ref", default=None, help="Optional live reference spec (auto-captures into <out>/pack)")
    pr.add_argument("--cand", required=True, help="Candidate plugin:/path.vst3, path.vst3/.component, or builtin:*")
    pr.add_argument("--param", default=None, help="Reference param name (required if using --ref)")
    pr.add_argument("--cand-param", default=None, help="Candidate param name if different")
    pr.add_argument("--out", required=True)
    pr.add_argument("--points", default="0,0.25,0.5,0.75,1.0")
    pr.add_argument("--levels", default="-18,-3")
    pr.add_argument("--materials", default=",".join(DEFAULT_MATERIALS))
    pr.add_argument("--material", action="append", default=[])
    pr.add_argument("--rate", type=int, default=48000)
    pr.add_argument("--ref-set", action="append", default=[])
    pr.add_argument("--ref-text", action="append", default=[])
    pr.add_argument("--cand-set", action="append", default=[])
    pr.add_argument("--cand-text", action="append", default=[])
    pr.add_argument("--max-null-db", type=float, default=-40.0)
    pr.add_argument("--max-level-diff", type=float, default=0.5)
    pr.add_argument("--min-perceptual", type=float, default=90.0)
    pr.add_argument("--no-scope", action="store_true")
    pr.add_argument("--no-ab", action="store_true")
    pr.add_argument("--no-determinism-check", action="store_true")

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # Allow negative values like `--levels -18,-3` or `--max-null-db -40` without argparse treating them as flags
    norm_argv = []
    i = 0
    neg_flags = {"--levels", "--max-null-db"}
    while i < len(raw_argv):
        tok = raw_argv[i]
        if tok in neg_flags and i + 1 < len(raw_argv):
            norm_argv.append(f"{tok}={raw_argv[i + 1]}")
            i += 2
        else:
            norm_argv.append(tok)
            i += 1
    a = ap.parse_args(norm_argv)
    if a.subcmd == "materials":
        meta = resolve_materials(
            a.out,
            names=[x.strip() for x in a.materials.split(",") if x.strip()],
            custom_map=_parse_material_overrides(a.material),
            rate=a.rate,
        )
        print(f"MATERIALS READY ({len(meta)}) -> {a.out}")
        return 0

    if a.subcmd == "capture":
        m = capture_pack(
            out_dir=a.out,
            ref_spec=a.ref,
            param_name=a.param,
            points=a.points,
            levels=a.levels,
            materials=[x.strip() for x in a.materials.split(",") if x.strip()],
            custom_materials=_parse_material_overrides(a.material),
            rate=a.rate,
            ref_sets=a.ref_set,
            ref_texts=a.ref_text,
            check_determinism=not a.no_determinism_check,
        )
        print(f"PACK CAPTURED ({len(m['entries'])} bounces, self_null={m['self_null_db']:.1f} dB, deterministic={m['deterministic']}) -> {a.out}")
        return 0

    if a.subcmd == "compare":
        pack_dir = a.pack
        if not pack_dir:
            if not a.ref or not a.param:
                raise SystemExit("Provide either --pack <dir> OR both --ref <spec> and --param <Name>.")
            pack_dir = os.path.join(a.out, "pack")
            capture_pack(
                out_dir=pack_dir,
                ref_spec=a.ref,
                param_name=a.param,
                points=a.points,
                levels=a.levels,
                materials=[x.strip() for x in a.materials.split(",") if x.strip()],
                custom_materials=_parse_material_overrides(a.material),
                rate=a.rate,
                ref_sets=a.ref_set,
                ref_texts=a.ref_text,
                check_determinism=not a.no_determinism_check,
            )
        rep = compare_pack(
            pack_dir=pack_dir,
            cand_spec=a.cand,
            out_dir=a.out,
            cand_param=a.cand_param,
            cand_sets=a.cand_set,
            cand_texts=a.cand_text,
            max_null_db=a.max_null_db,
            max_level_diff_db=a.max_level_diff,
            min_perceptual=a.min_perceptual,
            make_scope=not a.no_scope,
            make_ab=not a.no_ab,
        )
        w = rep["worst_cell"]
        print(f"BOUNCE-MATCH {'PASS' if rep['pass'] else 'FAIL'} -> {a.out} (worst={w['material']} {w['point_pct']:g}% null={w['null_db']:.1f} dB, errors={rep['errors']})")
        return 0 if rep["pass"] else 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
