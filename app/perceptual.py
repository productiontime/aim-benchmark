#!/usr/bin/env python3
"""AIM Benchmark 0.14.0 — Native 24-Bark-Band Perceptual, Warp & Edit-Join Audit.

Pure Python + NumPy + Pillow psychoacoustic comparison (zero external GPL or pip deps):
- Mode `fixed`: loudest active-window NCC alignment (+/-250 ms), 16-tap windowed-sinc
  sub-sample shift & optimal gain match, 24 Zwicker critical bands with simultaneous masking
- Mode `warp`: time-varying vocal alignment tracking (200 ms windows, 100 ms hop, local NCC)
  so intentional timing slides do not create fake errors
- Mode `joins`: time-shift-invariant edit-join artifact detector at cut points
  (slope discontinuity click, Bark-masked HF burst, crossfade phase dip, timbre jump)
- Outputs perceptual.json, PERCEPTUAL.md, and perceptual-sheet.png
"""
import argparse
import json
import math
import os
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "0.14.0"

# 24 Zwicker critical band edges (Hz)
BARK_EDGES = [
    0, 100, 200, 300, 400, 510, 630, 770, 920, 1080, 1270, 1480,
    1720, 2000, 2320, 2700, 3150, 3700, 4400, 5300, 6400, 7700, 9500, 12000, 15500,
]

BARK_LABELS = [
    "Sub", "Low-Sub", "Low Bass", "Upper Bass", "Low Mud", "Mud", "Low Mid", "Boxy",
    "Mid 1", "Mid 2", "Mid 3", "Mid 4", "Pres Low", "Pres 1", "Pres 2", "Upper Mid",
    "Bite 1", "Bite 2", "Sibilance", "Air Low", "Brilliance", "Air 1", "Air 2", "Top Air",
]


def _db(v):
    return float(20.0 * math.log10(max(1e-12, float(v))))


def _pdb(v):
    return float(10.0 * math.log10(max(1e-24, float(v))))


def _read_mono(wav_path):
    sys.path.insert(0, HERE)
    import bench as B
    x, sr = B.read_wav(wav_path)
    x = np.asarray(x, dtype=np.float64)
    mono = 0.5 * (x[:, 0] + x[:, 1]) if x.ndim == 2 and x.shape[1] >= 2 else (x[:, 0] if x.ndim == 2 else x)
    return mono, int(sr)


def _match_sr(cand, sr_c, sr_r):
    if sr_c != sr_r and len(cand) > 1:
        t_old = np.linspace(0.0, 1.0, len(cand))
        t_new = np.linspace(0.0, 1.0, int(round(len(cand) * sr_r / float(sr_c))))
        return np.interp(t_new, t_old, cand)
    return cand


def _frac_shift(x, frac):
    """16-tap Hann-windowed sinc fractional shift: y[n] = x(n + frac)."""
    if abs(frac) <= 1e-4 or len(x) < 16:
        return x
    m = np.arange(-7, 9, dtype=np.float64)
    w = np.hanning(16)
    k = np.sinc(m - frac) * w
    ks = float(np.sum(k))
    if abs(ks) > 1e-12:
        k /= ks
    padded = np.pad(x, (7, 8), mode="edge")
    return np.correlate(padded, k, mode="valid")


def _parabolic_frac(vals, idx):
    if 0 < idx < len(vals) - 1:
        y0, y1, y2 = float(vals[idx - 1]), float(vals[idx]), float(vals[idx + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-12:
            return float(max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom)))
    return 0.0


def _pick_active_window(ref, sr, max_win_s=4.0, hop_s=0.5):
    """Pick the loudest active window up to max_win_s so leading silence doesn't break alignment."""
    n = len(ref)
    wlen = min(n, int(round(max_win_s * sr)))
    if n <= wlen:
        return 0, n
    hop = max(1, int(round(hop_s * sr)))
    cs = np.concatenate([[0.0], np.cumsum(ref * ref)])
    starts = np.arange(0, n - wlen + 1, hop, dtype=np.int64)
    if starts[-1] != n - wlen:
        starts = np.append(starts, n - wlen)
    energies = cs[starts + wlen] - cs[starts]
    best = int(starts[int(np.argmax(energies))])
    return best, wlen


def _align_signals(ref, cand, max_lag=None, sr=48000):
    """Align cand to ref via loudest active-window NCC (+/-max_lag) + 16-tap sinc fractional shift."""
    n = min(len(ref), len(cand))
    if n < 64:
        return ref[:n], cand[:n], 0.0, 0, 1.0, 0.0
    r = ref[:n]
    c = cand[:n]

    start, wlen = _pick_active_window(r, sr, max_win_s=4.0, hop_s=0.5)
    rw = r[start:start + wlen]
    cw = c[start:start + wlen]
    if np.std(rw) < 1e-8 or np.std(cw) < 1e-8:
        return r, c, 0.0, 0, 1.0, 0.0

    if max_lag is None:
        max_lag = int(round(0.25 * sr))
    min_overlap = max(64, int(wlen * 0.35))
    max_lag = min(int(max_lag), max(8, int(wlen * 0.65)), max(8, wlen - min_overlap))

    nfft = 1 << int(math.ceil(math.log2(wlen * 2)))
    R = np.fft.rfft(rw, nfft)
    C = np.fft.rfft(cw, nfft)
    cc = np.fft.irfft(C * np.conj(R), nfft)

    # True Normalized Cross-Correlation (removes overlap-length bias) with safe silence guard
    r_cs = np.concatenate([[0.0], np.cumsum(rw * rw)])
    c_cs = np.concatenate([[0.0], np.cumsum(cw * cw)])
    e_floor = max(1e-12, 1e-6 * max(float(r_cs[-1]), float(c_cs[-1])))

    pos_lags = np.arange(0, max_lag + 1)
    pos_ov = wlen - pos_lags
    pos_re = np.maximum(0.0, r_cs[pos_ov])
    pos_ce = np.maximum(0.0, c_cs[wlen] - c_cs[pos_lags])
    pos_ok = (pos_re > e_floor) & (pos_ce > e_floor)
    pos_ncc = np.zeros(len(pos_lags), dtype=np.float64)
    pos_ncc[pos_ok] = np.clip(cc[:max_lag + 1][pos_ok] / np.sqrt(pos_re[pos_ok] * pos_ce[pos_ok]), -1.0, 1.0)

    neg_lags = np.arange(-max_lag, 0)
    neg_sh = -neg_lags
    neg_ov = wlen - neg_sh
    neg_re = np.maximum(0.0, r_cs[wlen] - r_cs[neg_sh])
    neg_ce = np.maximum(0.0, c_cs[neg_ov])
    neg_ok = (neg_re > e_floor) & (neg_ce > e_floor)
    neg_ncc = np.zeros(len(neg_lags), dtype=np.float64)
    neg_ncc[neg_ok] = np.clip(cc[nfft - max_lag:][neg_ok] / np.sqrt(neg_re[neg_ok] * neg_ce[neg_ok]), -1.0, 1.0)

    lags = np.concatenate([neg_lags, pos_lags])
    ncc_vals = np.concatenate([neg_ncc, pos_ncc])
    abs_ncc = np.abs(ncc_vals)
    idx = int(np.argmax(abs_ncc))
    int_lag = int(lags[idx])
    frac = _parabolic_frac(abs_ncc, idx)
    sub_lag = float(int_lag) + frac

    # Shift cand by -int_lag so cand aligns with ref
    if int_lag > 0:
        c_al = c[int_lag:]
        r_al = r[:len(c_al)]
    elif int_lag < 0:
        sh = -int_lag
        r_al = r[sh:]
        c_al = c[:len(r_al)]
    else:
        r_al, c_al = r, c

    m = min(len(r_al), len(c_al))
    r_al, c_al = r_al[:m], c_al[:m]
    if abs(frac) > 1e-4 and m >= 16:
        c_al = _frac_shift(c_al, frac)

    c_pow = float(np.dot(c_al, c_al))
    r_pow = float(np.dot(r_al, r_al))
    if c_pow <= 1e-18 or r_pow <= 1e-18:
        return r_al, c_al, sub_lag, int_lag, 1.0, 0.0
    g_opt = float(np.dot(r_al, c_al) / c_pow)
    if abs(g_opt) < 1e-6:
        g_opt = 1.0
    corr = float(np.dot(r_al, c_al) / math.sqrt(r_pow * c_pow))
    return r_al, c_al, sub_lag, int_lag, g_opt, corr


def _local_ncc_lag(r_search, c_win, center_offset):
    """Find best local lag matching c_win inside r_search via NCC.
    Returns (sub_lag_smp, int_p, frac, corr).
    """
    W = len(c_win)
    M = len(r_search)
    if M < W or W < 16:
        return 0.0, max(0, min(center_offset, M - W)), 0.0, 0.0
    c_e = float(np.dot(c_win, c_win))
    if c_e < 1e-18:
        return 0.0, center_offset, 0.0, 0.0

    n_pos = M - W + 1
    nfft = 1 << int(math.ceil(math.log2(M + W)))
    cc = np.fft.irfft(np.fft.rfft(r_search, nfft) * np.conj(np.fft.rfft(c_win, nfft)), nfft)[:n_pos]
    r_cs = np.concatenate([[0.0], np.cumsum(r_search * r_search)])
    r_e = np.maximum(0.0, r_cs[W:] - r_cs[:-W])
    r_max = float(np.max(r_e)) if len(r_e) else 0.0
    valid = r_e > max(1e-12, 1e-4 * max(r_max, c_e))
    ncc = np.zeros(n_pos, dtype=np.float64)
    if np.any(valid):
        ncc[valid] = np.clip(cc[valid] / np.sqrt(r_e[valid] * c_e), -1.0, 1.0)

    max_pos = float(np.max(ncc))
    if max_pos >= 0.30:
        p = int(np.argmax(ncc))
        frac = _parabolic_frac(ncc, p)
        corr = float(ncc[p])
    else:
        abs_ncc = np.abs(ncc)
        p = int(np.argmax(abs_ncc))
        frac = _parabolic_frac(abs_ncc, p)
        corr = float(ncc[p])
    sub_lag = float(center_offset) - (float(p) + frac)
    return sub_lag, p, frac, corr


def _spreading_matrix():
    """24x24 Zwicker simultaneous masking spreading matrix (linear power weights)."""
    nb = 24
    S = np.zeros((nb, nb), dtype=np.float64)
    for j in range(nb):
        for i in range(nb):
            d = i - j  # positive = upward spread (high freqs masked more easily)
            if d == 0:
                sp_db = -14.5
            elif d > 0:
                sp_db = -14.5 - 10.0 * d
            else:
                sp_db = -14.5 + 25.0 * d  # d is negative -> steeper downward slope
            S[i, j] = 10.0 ** (sp_db / 10.0)
    return S


def _build_band_masks(freqs, sr):
    masks = []
    for i in range(24):
        lo, hi = BARK_EDGES[i], min(BARK_EDGES[i + 1], 0.49 * sr)
        if hi <= lo:
            masks.append(np.zeros_like(freqs, dtype=bool))
        else:
            m = (freqs >= lo) & (freqs < hi)
            if not np.any(m):
                nearest = int(np.argmin(np.abs(freqs - 0.5 * (lo + hi))))
                m[nearest] = True
            masks.append(m)
    return masks


def _adaptive_nfft(sig_len):
    if sig_len >= 2048:
        return 2048
    nfft = 1 << max(8, int(math.floor(math.log2(max(256, sig_len)))))
    return min(2048, nfft)


def _score_bark_stats(ref_frames, cand_frames, err_frames, active, aligned_null_db):
    if not np.any(active):
        active = np.ones(len(ref_frames), dtype=bool)
    P_r = np.mean(ref_frames[active], axis=0)
    P_c = np.mean(cand_frames[active], axis=0)
    P_e = np.mean(err_frames[active], axis=0)

    S = _spreading_matrix()
    quiet_pwr = 10.0 ** (-75.0 / 10.0)
    mask_thr = np.maximum(S @ P_r, quiet_pwr)

    bands = []
    nmr_list = []
    lsd_list = []
    mod_list = []
    for i in range(24):
        ref_db = _pdb(P_r[i])
        cand_db = _pdb(P_c[i])
        err_db = _pdb(P_e[i])
        delta_db = cand_db - ref_db
        nmr_db = _pdb(P_e[i] / mask_thr[i])
        if P_r[i] < 1e-14 and P_c[i] < 1e-14:
            delta_db = 0.0
            nmr_db = -80.0
        else:
            nmr_db = max(-80.0, min(40.0, nmr_db))
        mr = float(np.std(10.0 * np.log10(np.maximum(ref_frames[active, i], 1e-12))))
        mc = float(np.std(10.0 * np.log10(np.maximum(cand_frames[active, i], 1e-12))))
        mod_d = abs(mc - mr)
        if P_r[i] > 1e-10 or P_c[i] > 1e-10:
            nmr_list.append(nmr_db)
            lsd_list.append(abs(delta_db))
            mod_list.append(mod_d)
        bands.append({
            "bark": i + 1,
            "name": BARK_LABELS[i],
            "lo_hz": BARK_EDGES[i],
            "hi_hz": BARK_EDGES[i + 1],
            "ref_db": round(ref_db, 2),
            "cand_db": round(cand_db, 2),
            "delta_db": round(delta_db, 2),
            "err_db": round(err_db, 2),
            "nmr_db": round(nmr_db, 2),
            "mod_diff_db": round(mod_d, 2),
        })

    mean_lsd = float(np.mean(lsd_list)) if lsd_list else 0.0
    mean_mod = float(np.mean(mod_list)) if mod_list else 0.0
    excess_nmr = [max(0.0, x + 10.0) for x in nmr_list]
    mean_excess_nmr = float(np.mean(excess_nmr)) if excess_nmr else 0.0
    penalty = min(100.0, mean_excess_nmr * 2.2 + mean_lsd * 5.2 + mean_mod * 2.5)
    if aligned_null_db <= -80.0 and mean_lsd < 0.05:
        score = 100.0
    else:
        score = max(0.0, min(100.0, 100.0 - penalty))
    odg_est = max(-4.0, min(0.0, -4.0 * ((100.0 - score) / 100.0)))
    ranked = sorted(
        bands,
        key=lambda b: max(0.0, b["nmr_db"] + 12.0) + abs(b["delta_db"]) * 2.0,
        reverse=True,
    )
    return score, odg_est, mean_lsd, mean_mod, bands, ranked[:3]


def _draw_perceptual_sheet(res, png_path):
    img = Image.new("RGB", (1320, 560), (15, 18, 24))
    dr = ImageDraw.Draw(img)
    ft = ImageFont.load_default()
    mode = res.get("mode", "fixed")
    dr.rectangle([0, 0, 1320, 46], fill=(23, 27, 36))
    sc = res["perceptual_score"]
    col_b = (74, 222, 128) if sc >= 85 else ((245, 180, 69) if sc >= 65 else (255, 107, 120))
    dr.text((18, 15), f"AIM Benchmark {VERSION} -- Perceptual Audit ({mode}) | Score {sc:.1f}/100 (ODG {res['odg_est']:+.2f})", fill=(236, 240, 246), font=ft)
    dr.rectangle([1145, 10, 1300, 36], fill=col_b)
    dr.text((1166, 17), f"SCORE {sc:5.1f}/100", fill=(14, 16, 22), font=ft)

    if mode == "joins":
        dr.rectangle([20, 64, 830, 536], fill=(21, 25, 34), outline=(42, 48, 62))
        dr.text((34, 74), "Per-Join Artifact Scores (85+ = clean, 65-85 = borderline, <65 = audible)", fill=(216, 222, 232), font=ft)
        px0, py0, px1, py1 = 76, 108, 810, 484
        dr.rectangle([px0, py0, px1, py1], fill=(13, 16, 22), outline=(38, 44, 58))

        def sy(val):
            return py0 + (100.0 - max(0.0, min(100.0, val))) / 100.0 * (py1 - py0)

        for v, col in ((100, (34, 40, 52)), (85, (74, 222, 128)), (65, (245, 180, 69)), (50, (34, 40, 52)), (25, (34, 40, 52))):
            ty = sy(v)
            dr.line([px0, ty, px1, ty], fill=col, width=2 if v in (65, 85) else 1)
            dr.text((34, ty - 6), f"{v:3d}", fill=(150, 158, 174), font=ft)

        joins = res.get("joins", [])
        if joins:
            bw = max(2.0, (px1 - px0) / float(len(joins)))
            for i, jn in enumerate(joins):
                bx0 = px0 + i * bw + (1 if bw > 5 else 0)
                bx1 = max(bx0 + 1, px0 + (i + 1) * bw - (1 if bw > 5 else 0))
                st = jn["status"]
                fill = (70, 80, 98) if st == "silent" else ((74, 222, 128) if st == "clean" else ((245, 180, 69) if st == "borderline" else (255, 107, 120)))
                dr.rectangle([bx0, sy(jn["score"]), bx1, py1], fill=fill)
        dr.text((px0 + 8, py1 + 8), f"{len(joins)} evaluated cut points (left -> right across file)", fill=(150, 158, 174), font=ft)

        dr.rectangle([848, 64, 1300, 536], fill=(21, 25, 34), outline=(42, 48, 62))
        dr.text((864, 74), "Edit-Join Summary & Worst Cuts", fill=(216, 222, 232), font=ft)
        js = res["joins_summary"]
        lines = [
            (f"Mean Active Score: {sc:.1f} / 100", col_b),
            (f"Total Cuts:        {js['total_joins']} ({js['active_joins']} active, {js['silent_joins']} silent)", (226, 232, 240)),
            (f"Clean (>=85):      {js['clean_joins']}", (74, 222, 128)),
            (f"Borderline:        {js['borderline_joins']}", (245, 180, 69)),
            (f"Audible (<65):     {js['audible_joins']} ({js['audible_pct']:.1f}%)", (255, 107, 120)),
            (f"Worst Join Score:  {js['worst_join_score']:.1f} / 100", (226, 232, 240)),
            ("", (0, 0, 0)),
            ("Worst Flagged Joins:", (175, 205, 245)),
        ]
        for wj in res.get("worst_joins", [])[:10]:
            col = (255, 107, 120) if wj["status"] == "audible" else ((245, 180, 69) if wj["status"] == "borderline" else (180, 200, 220))
            lines.append((f"{wj['time_s']:6.2f}s  {wj['score']:5.1f}  {wj['primary_issue']:<11} spk={wj['slope_spike_db']:+.1f} dip={wj['dip_db']:.1f}", col))
        cy = 108
        for txt, col in lines:
            if txt:
                dr.text((864, cy), txt, fill=col, font=ft)
            cy += 21
        img.save(png_path)
        return

    # Panel 1: 24-Bark NMR & Level Delta (fixed & warp modes)
    dr.rectangle([20, 64, 830, 536], fill=(21, 25, 34), outline=(42, 48, 62))
    dr.text((34, 74), "24 Zwicker Critical Bands — Noise-to-Mask Ratio (NMR dB, 0 dB = audible threshold)", fill=(216, 222, 232), font=ft)
    px0, py0, px1, py1 = 76, 108, 810, 484
    dr.rectangle([px0, py0, px1, py1], fill=(13, 16, 22), outline=(38, 44, 58))

    def my(nmr):
        c = max(-40.0, min(25.0, nmr))
        return py0 + (25.0 - c) / 65.0 * (py1 - py0)

    for v in (20, 10, 0, -10, -20, -30):
        ty = my(v)
        lc = (255, 107, 120) if v == 0 else (34, 40, 52)
        dr.line([px0, ty, px1, ty], fill=lc, width=2 if v == 0 else 1)
        dr.text((28, ty - 6), f"{v:+d}dB", fill=(150, 158, 174), font=ft)

    y_zero = my(0.0)
    bw = (px1 - px0) / 24.0
    for i, b in enumerate(res["bands"]):
        bx0 = px0 + i * bw + 3
        bx1 = bx0 + bw - 6
        nmr = b["nmr_db"]
        ty = my(nmr)
        fill = (255, 107, 120) if nmr >= 0 else ((245, 180, 69) if nmr >= -8 else (79, 140, 255))
        dr.rectangle([bx0, min(ty, py1), bx1, py1], fill=fill)
        if i % 3 == 0 or i == 23:
            hz = int(b["lo_hz"])
            lbl = f"{hz}" if hz < 1000 else f"{hz/1000:.1f}k"
            dr.text((bx0 - 2, py1 + 8), lbl, fill=(150, 158, 174), font=ft)
    dr.text((px0 + 8, y_zero - 14), "0 dB Audibility Line (bars crossing red line are audibly unmasked)", fill=(255, 140, 150), font=ft)

    # Panel 2: Summary & Top Audible Bands
    dr.rectangle([848, 64, 1300, 536], fill=(21, 25, 34), outline=(42, 48, 62))
    dr.text((864, 74), "Perceptual Summary & Alignment", fill=(216, 222, 232), font=ft)
    al = res["alignment"]
    lines = [
        (f"Mode:             {mode}", (175, 205, 245)),
        (f"Perceptual Score: {res['perceptual_score']:.1f} / 100", col_b),
        (f"Estimated ODG:    {res['odg_est']:+.2f}  (0 = transparent)", (226, 232, 240)),
        (f"Mean Bark LSD:    {res['lsd_db']:.2f} dB", (226, 232, 240)),
        (f"Mean Mod Delta:   {res['mod_diff_db']:.2f} dB", (226, 232, 240)),
        ("", (0, 0, 0)),
        (f"Delay Aligned:    {al['delay_samples']:+.2f} smp ({al['delay_ms']:+.2f} ms)", (155, 200, 245)),
        (f"Gain Match:       {al['gain_match_db']:+.2f} dB", (155, 200, 245)),
        (f"Correlation:      {al['correlation']:.4f}", (155, 200, 245)),
        (f"Raw Null:         {al['raw_null_db']:+.1f} dB", (200, 208, 222)),
        (f"Aligned Null:     {al['aligned_null_db']:+.1f} dB", (200, 208, 222)),
    ]
    if mode == "warp" and "warp" in res:
        wp = res["warp"]
        lines += [
            (f"Warp Lag Range:   {wp['lag_min_ms']:+.1f} to {wp['lag_max_ms']:+.1f} ms", (155, 225, 195)),
            (f"Active Windows:   {wp['active_windows']} (corr {wp['mean_local_corr']:.3f})", (155, 225, 195)),
        ]
    elif res["phase_only_alert"]:
        lines += [("", (0, 0, 0)), ("PHASE-ONLY ALERT:", (245, 180, 69)), ("Raw null looks poor, but Bark", (245, 180, 69)), ("audibility is near-transparent!", (245, 180, 69))]
    lines += [("", (0, 0, 0)), ("Top Audible Bark Bands:", (175, 205, 245))]
    for tb in res["top_audible_bands"]:
        lines.append((f"B{tb['bark']:02d} {int(tb['lo_hz'])}-{int(tb['hi_hz'])}Hz: d={tb['delta_db']:+.1f}dB NMR={tb['nmr_db']:+.1f}dB", (232, 236, 242)))
    cy = 108
    for txt, col in lines:
        if txt:
            dr.text((864, cy), txt, fill=col, font=ft)
        cy += 21
    img.save(png_path)


def audit_perceptual(ref_wav, cand_wav, out_dir, align=True, max_seconds=30.0, max_lag_ms=250.0):
    os.makedirs(out_dir, exist_ok=True)
    ref, sr_r = _read_mono(ref_wav)
    cand, sr_c = _read_mono(cand_wav)
    sr = sr_r
    cand = _match_sr(cand, sr_c, sr)

    if max_seconds and max_seconds > 0:
        max_n = int(round(max_seconds * sr))
        ref = ref[:max_n]
        cand = cand[:max_n]

    n_raw = min(len(ref), len(cand))
    r_rms_raw = float(np.sqrt(np.mean(ref[:n_raw] ** 2)) + 1e-12)
    raw_null_db = _db(np.sqrt(np.mean((cand[:n_raw] - ref[:n_raw]) ** 2)) / r_rms_raw)

    if align:
        max_lag_smp = int(round(max_lag_ms * sr / 1000.0)) if max_lag_ms and max_lag_ms > 0 else None
        r_al, c_al, sub_lag, int_lag, g_opt, corr = _align_signals(ref, cand, max_lag=max_lag_smp, sr=sr)
        c_matched = c_al * g_opt
        gain_match_db = _db(abs(g_opt))
    else:
        r_al, c_al = ref[:n_raw], cand[:n_raw]
        sub_lag, int_lag, g_opt = 0.0, 0, 1.0
        gain_match_db = 0.0
        r_pow, c_pow = float(np.dot(r_al, r_al)), float(np.dot(c_al, c_al))
        corr = float(np.dot(r_al, c_al) / math.sqrt(max(r_pow * c_pow, 1e-24)))
        c_matched = c_al

    r_rms_al = float(np.sqrt(np.mean(r_al ** 2)) + 1e-12)
    err = c_matched - r_al
    aligned_null_db = _db(np.sqrt(np.mean(err ** 2)) / r_rms_al)

    nfft = _adaptive_nfft(len(r_al))
    hop = nfft // 2
    win = np.hanning(nfft)
    win_norm = float(np.sum(win ** 2))
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    band_masks = _build_band_masks(freqs, sr)

    if len(r_al) < nfft:
        r_al_p = np.pad(r_al, (0, nfft - len(r_al)))
        c_mp = np.pad(c_matched, (0, nfft - len(c_matched)))
        err_p = c_mp - r_al_p
        n_frames = 1
    else:
        r_al_p, c_mp, err_p = r_al, c_matched, err
        n_frames = max(1, 1 + (len(r_al_p) - nfft) // hop)

    ref_frames = np.empty((n_frames, 24), dtype=np.float64)
    cand_frames = np.empty((n_frames, 24), dtype=np.float64)
    err_frames = np.empty((n_frames, 24), dtype=np.float64)
    active = np.zeros(n_frames, dtype=bool)
    for fi in range(n_frames):
        s0 = fi * hop
        rf = r_al_p[s0:s0 + nfft]
        cf = c_mp[s0:s0 + nfft]
        ef = err_p[s0:s0 + nfft]
        if _db(np.sqrt(np.mean(rf ** 2))) > -55.0:
            active[fi] = True
        Pr = (np.abs(np.fft.rfft(rf * win)) ** 2) / max(win_norm, 1e-12)
        Pc = (np.abs(np.fft.rfft(cf * win)) ** 2) / max(win_norm, 1e-12)
        Pe = (np.abs(np.fft.rfft(ef * win)) ** 2) / max(win_norm, 1e-12)
        for bi in range(24):
            mk = band_masks[bi]
            ref_frames[fi, bi] = float(np.sum(Pr[mk]))
            cand_frames[fi, bi] = float(np.sum(Pc[mk]))
            err_frames[fi, bi] = float(np.sum(Pe[mk]))

    score, odg_est, mean_lsd, mean_mod, bands, top_audible = _score_bark_stats(
        ref_frames, cand_frames, err_frames, active, aligned_null_db
    )
    phase_only_alert = bool(raw_null_db > -15.0 and score >= 88.0)

    res = {
        "bench": VERSION,
        "mode": "fixed",
        "ref": os.path.abspath(ref_wav),
        "cand": os.path.abspath(cand_wav),
        "rate": sr,
        "duration_s": round(len(r_al) / float(sr), 2),
        "perceptual_score": round(score, 1),
        "odg_est": round(odg_est, 2),
        "lsd_db": round(mean_lsd, 2),
        "mod_diff_db": round(mean_mod, 2),
        "phase_only_alert": phase_only_alert,
        "alignment": {
            "enabled": bool(align),
            "delay_samples": round(sub_lag, 2),
            "int_delay_samples": int(int_lag),
            "delay_ms": round(sub_lag * 1000.0 / float(sr), 2),
            "gain_match_db": round(gain_match_db, 2),
            "correlation": round(corr, 4),
            "raw_null_db": round(raw_null_db, 1),
            "aligned_null_db": round(aligned_null_db, 1),
        },
        "top_audible_bands": top_audible,
        "bands": bands,
    }

    out_json = os.path.join(out_dir, "perceptual.json")
    out_md = os.path.join(out_dir, "PERCEPTUAL.md")
    out_png = os.path.join(out_dir, "perceptual-sheet.png")
    json.dump(res, open(out_json, "w"), indent=2)
    _draw_perceptual_sheet(res, out_png)

    L = [
        f"# AIM Benchmark {VERSION} — Perceptual 24-Bark Audibility Report (fixed)",
        "",
        f"**Perceptual Match Score: `{res['perceptual_score']:.1f} / 100`** | **Est. ODG: `{res['odg_est']:+.2f}`** | Mean Bark LSD: `{res['lsd_db']:.2f} dB`",
        f"Alignment: delay `{sub_lag:+.2f}` smp (`{res['alignment']['delay_ms']:+.2f} ms`), gain match `{gain_match_db:+.2f} dB`, raw null `{raw_null_db:+.1f} dB`, aligned null `{aligned_null_db:+.1f} dB`.",
        "",
    ]
    if phase_only_alert:
        L += ["> **Phase-Only Alert:** Raw null looks weak, yet 24-Bark perceptual audibility is near-transparent — phase shift dominates the waveform null rather than audible tonal error.", ""]
    L += [
        "## Top Audible Critical Bands",
        "| Bark | Range (Hz) | Label | Level Delta (dB) | NMR (dB) | Mod Delta (dB) |",
        "|---:|---|---|---:|---:|---:|",
    ]
    for b in top_audible:
        L.append(f"| B{b['bark']:02d} | {b['lo_hz']}–{b['hi_hz']} | {b['name']} | {b['delta_db']:+.2f} | {b['nmr_db']:+.1f} | {b['mod_diff_db']:.2f} |")
    L += ["", "## All 24 Zwicker Critical Bands", "| Bark | Hz | Ref (dB) | Cand (dB) | Delta (dB) | NMR (dB) |", "|---:|---|---:|---:|---:|---:|"]
    for b in bands:
        L.append(f"| B{b['bark']:02d} | {b['lo_hz']}–{b['hi_hz']} | {b['ref_db']:+.1f} | {b['cand_db']:+.1f} | {b['delta_db']:+.2f} | {b['nmr_db']:+.1f} |")
    open(out_md, "w").write("\n".join(L) + "\n")
    return res


def audit_perceptual_warp(ref_wav, cand_wav, out_dir, max_lag_ms=150.0, win_ms=200.0, hop_ms=100.0, max_seconds=30.0):
    """Time-varying vocal perceptual audit: tracks local lag per window via NCC."""
    os.makedirs(out_dir, exist_ok=True)
    ref, sr_r = _read_mono(ref_wav)
    cand, sr_c = _read_mono(cand_wav)
    sr = sr_r
    cand = _match_sr(cand, sr_c, sr)

    if max_seconds and max_seconds > 0:
        max_n = int(round(max_seconds * sr))
        ref = ref[:max_n]
        cand = cand[:max_n]

    n_raw = min(len(ref), len(cand))
    r_rms_raw = float(np.sqrt(np.mean(ref[:n_raw] ** 2)) + 1e-12)
    raw_null_db = _db(np.sqrt(np.mean((cand[:n_raw] - ref[:n_raw]) ** 2)) / r_rms_raw)

    # Global gain match across active regions (RMS > -55 dBFS) so real level errors stay visible
    win_len = max(256, int(round(win_ms * sr / 1000.0)))
    hop_len = max(128, int(round(hop_ms * sr / 1000.0)))
    max_lag_smp = max(16, int(round(max_lag_ms * sr / 1000.0)))

    r_act_e = []
    c_act_e = []
    for s0 in range(0, max(1, n_raw - win_len + 1), hop_len):
        s1 = min(n_raw, s0 + win_len)
        cr = float(np.sqrt(np.mean(cand[s0:s1] ** 2)))
        rr = float(np.sqrt(np.mean(ref[s0:s1] ** 2)))
        if _db(cr) > -55.0:
            c_act_e.append(cr ** 2)
        if _db(rr) > -55.0:
            r_act_e.append(rr ** 2)
    if r_act_e and c_act_e:
        g_global = math.sqrt(float(np.mean(r_act_e)) / max(float(np.mean(c_act_e)), 1e-24))
    else:
        g_global = 1.0
    gain_match_db = _db(abs(g_global))

    nfft = _adaptive_nfft(win_len)
    sub_hop = nfft // 2
    stft_win = np.hanning(nfft)
    win_norm = float(np.sum(stft_win ** 2))
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    band_masks = _build_band_masks(freqs, sr)
    S = _spreading_matrix()
    quiet_pwr = 10.0 ** (-75.0 / 10.0)

    ref_frames_list = []
    cand_frames_list = []
    err_frames_list = []
    win_records = []
    err_pow_sum = 0.0
    ref_pow_sum = 0.0

    for s0 in range(0, max(1, len(cand) - win_len + 1), hop_len):
        s1 = s0 + win_len
        c_win = cand[s0:s1]
        if _db(np.sqrt(np.mean(c_win ** 2))) <= -55.0:
            continue

        rs0 = max(0, s0 - max_lag_smp)
        rs1 = min(len(ref), s1 + max_lag_smp)
        if rs1 - rs0 < win_len:
            continue
        r_search = ref[rs0:rs1]
        center_offset = s0 - rs0
        sub_lag, p, frac, corr = _local_ncc_lag(r_search, c_win, center_offset)

        # Extract context-padded slice so fractional sinc shift has real samples
        p_ext0 = max(0, p - 7)
        p_ext1 = min(len(r_search), p + win_len + 8)
        r_seg = r_search[p:p + win_len]
        if abs(frac) > 1e-4:
            if p - 7 >= 0 and p + win_len + 8 <= len(r_search):
                r_ext = r_search[p - 7:p + win_len + 8]
                m = np.arange(-7, 9, dtype=np.float64)
                k = np.sinc(m - frac) * np.hanning(16)
                k /= max(float(np.sum(k)), 1e-12)
                r_seg = np.correlate(r_ext, k, mode="valid")
            else:
                r_seg = _frac_shift(r_seg, frac)

        c_m = c_win * g_global
        err_seg = c_m - r_seg
        err_pow_sum += float(np.sum(err_seg ** 2))
        ref_pow_sum += float(np.sum(r_seg ** 2))

        # Compute 24-Bark power across sub-frames inside this window
        if len(r_seg) < nfft:
            rp = np.pad(r_seg, (0, nfft - len(r_seg)))
            cp = np.pad(c_m, (0, nfft - len(c_m)))
            ep = cp - rp
            n_sub = 1
        else:
            rp, cp, ep = r_seg, c_m, err_seg
            n_sub = max(1, 1 + (len(rp) - nfft) // sub_hop)

        Pr_w = np.zeros(24, dtype=np.float64)
        Pc_w = np.zeros(24, dtype=np.float64)
        Pe_w = np.zeros(24, dtype=np.float64)
        for sf in range(n_sub):
            sf0 = sf * sub_hop
            Pr = (np.abs(np.fft.rfft(rp[sf0:sf0 + nfft] * stft_win)) ** 2) / max(win_norm, 1e-12)
            Pc = (np.abs(np.fft.rfft(cp[sf0:sf0 + nfft] * stft_win)) ** 2) / max(win_norm, 1e-12)
            Pe = (np.abs(np.fft.rfft(ep[sf0:sf0 + nfft] * stft_win)) ** 2) / max(win_norm, 1e-12)
            for bi in range(24):
                mk = band_masks[bi]
                Pr_w[bi] += float(np.sum(Pr[mk]))
                Pc_w[bi] += float(np.sum(Pc[mk]))
                Pe_w[bi] += float(np.sum(Pe[mk]))
        Pr_w /= n_sub
        Pc_w /= n_sub
        Pe_w /= n_sub

        ref_frames_list.append(Pr_w)
        cand_frames_list.append(Pc_w)
        err_frames_list.append(Pe_w)

        mask_w = np.maximum(S @ Pr_w, quiet_pwr)
        act_b = (Pr_w > 1e-10) | (Pc_w > 1e-10)
        if np.any(act_b):
            w_lsd = float(np.mean(np.abs(10.0 * np.log10(np.maximum(Pc_w[act_b], 1e-24)) - 10.0 * np.log10(np.maximum(Pr_w[act_b], 1e-24)))))
            w_nmr = float(np.mean(np.clip(10.0 * np.log10(np.maximum(Pe_w[act_b] / mask_w[act_b], 1e-24)), -80.0, 40.0)))
            w_ex = float(np.mean(np.maximum(0.0, np.clip(10.0 * np.log10(np.maximum(Pe_w[act_b] / mask_w[act_b], 1e-24)), -80.0, 40.0) + 10.0)))
            w_sc = max(0.0, min(100.0, 100.0 - (w_ex * 2.2 + w_lsd * 5.2)))
        else:
            w_lsd, w_nmr, w_sc = 0.0, -80.0, 100.0

        win_records.append({
            "time_s": round((s0 + 0.5 * win_len) / float(sr), 3),
            "lag_samples": round(sub_lag, 2),
            "lag_ms": round(sub_lag * 1000.0 / float(sr), 2),
            "corr": round(corr, 4),
            "win_lsd_db": round(w_lsd, 2),
            "win_nmr_db": round(w_nmr, 2),
            "win_score": round(w_sc, 1),
        })

    if not ref_frames_list:
        ref_frames = np.zeros((1, 24), dtype=np.float64)
        cand_frames = np.zeros((1, 24), dtype=np.float64)
        err_frames = np.zeros((1, 24), dtype=np.float64)
        active = np.ones(1, dtype=bool)
        aligned_null_db = -120.0
        lags_ms = [0.0]
        corrs = [1.0]
        mean_lag_smp = 0.0
    else:
        ref_frames = np.vstack(ref_frames_list)
        cand_frames = np.vstack(cand_frames_list)
        err_frames = np.vstack(err_frames_list)
        active = np.ones(len(ref_frames_list), dtype=bool)
        aligned_null_db = _db(math.sqrt(err_pow_sum / max(ref_pow_sum, 1e-24)))
        lags_ms = [w["lag_ms"] for w in win_records]
        corrs = [w["corr"] for w in win_records]
        mean_lag_smp = float(np.mean([w["lag_samples"] for w in win_records]))

    score, odg_est, mean_lsd, mean_mod, bands, top_audible = _score_bark_stats(
        ref_frames, cand_frames, err_frames, active, aligned_null_db
    )
    worst_windows = sorted(win_records, key=lambda w: w["win_score"])[:5]
    mean_lag_ms = float(np.mean(lags_ms))
    phase_only_alert = bool(raw_null_db > -15.0 and score >= 88.0)

    res = {
        "bench": VERSION,
        "mode": "warp",
        "ref": os.path.abspath(ref_wav),
        "cand": os.path.abspath(cand_wav),
        "rate": sr,
        "duration_s": round(n_raw / float(sr), 2),
        "perceptual_score": round(score, 1),
        "odg_est": round(odg_est, 2),
        "lsd_db": round(mean_lsd, 2),
        "mod_diff_db": round(mean_mod, 2),
        "phase_only_alert": phase_only_alert,
        "alignment": {
            "enabled": True,
            "delay_samples": round(mean_lag_smp, 2),
            "int_delay_samples": int(round(mean_lag_smp)),
            "delay_ms": round(mean_lag_ms, 2),
            "gain_match_db": round(gain_match_db, 2),
            "correlation": round(float(np.mean(corrs)), 4),
            "raw_null_db": round(raw_null_db, 1),
            "aligned_null_db": round(aligned_null_db, 1),
        },
        "warp": {
            "win_ms": win_ms,
            "hop_ms": hop_ms,
            "max_lag_ms": max_lag_ms,
            "active_windows": len(win_records),
            "lag_min_ms": round(float(np.min(lags_ms)), 2),
            "lag_max_ms": round(float(np.max(lags_ms)), 2),
            "lag_std_ms": round(float(np.std(lags_ms)), 2),
            "mean_local_corr": round(float(np.mean(corrs)), 4),
            "worst_windows": worst_windows,
        },
        "top_audible_bands": top_audible,
        "bands": bands,
    }

    out_json = os.path.join(out_dir, "perceptual.json")
    out_md = os.path.join(out_dir, "PERCEPTUAL.md")
    out_png = os.path.join(out_dir, "perceptual-sheet.png")
    json.dump(res, open(out_json, "w"), indent=2)
    _draw_perceptual_sheet(res, out_png)

    wp = res["warp"]
    L = [
        f"# AIM Benchmark {VERSION} — Perceptual 24-Bark Audibility Report (warp)",
        "",
        f"**Perceptual Match Score: `{res['perceptual_score']:.1f} / 100`** | **Est. ODG: `{res['odg_est']:+.2f}`** | Mean Bark LSD: `{res['lsd_db']:.2f} dB`",
        f"Warp tracking: `{wp['active_windows']}` active windows (`{win_ms:.0f} ms` win / `{hop_ms:.0f} ms` hop), lag range `{wp['lag_min_ms']:+.2f}` to `{wp['lag_max_ms']:+.2f} ms` (std `{wp['lag_std_ms']:.2f} ms`), mean corr `{wp['mean_local_corr']:.4f}`, gain match `{gain_match_db:+.2f} dB`.",
        "",
        "## Worst Time Windows",
        "| Time (s) | Lag (ms) | Corr | LSD (dB) | NMR (dB) | Window Score |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for w in worst_windows:
        L.append(f"| {w['time_s']:.3f} | {w['lag_ms']:+.2f} | {w['corr']:.3f} | {w['win_lsd_db']:.2f} | {w['win_nmr_db']:+.1f} | {w['win_score']:.1f} |")
    L += [
        "",
        "## Top Audible Critical Bands",
        "| Bark | Range (Hz) | Label | Level Delta (dB) | NMR (dB) | Mod Delta (dB) |",
        "|---:|---|---|---:|---:|---:|",
    ]
    for b in top_audible:
        L.append(f"| B{b['bark']:02d} | {b['lo_hz']}–{b['hi_hz']} | {b['name']} | {b['delta_db']:+.2f} | {b['nmr_db']:+.1f} | {b['mod_diff_db']:.2f} |")
    open(out_md, "w").write("\n".join(L) + "\n")
    return res


def _parse_cuts(cuts_spec, sr):
    """Parse cut timestamps (in seconds) from JSON/CSV/TXT file or comma/space-separated floats."""
    if not cuts_spec:
        raise ValueError("--cuts is required for --mode joins")
    cuts = []
    if os.path.isfile(cuts_spec):
        raw = open(cuts_spec, "r", errors="replace").read().strip()
        if cuts_spec.lower().endswith(".json") or raw.startswith(("{", "[")):
            data = json.loads(raw)
            if isinstance(data, dict):
                items = None
                for key in ("cuts", "joins", "points", "edits"):
                    if key in data and isinstance(data[key], list):
                        items = data[key]
                        break
                if items is None:
                    raise ValueError(f"JSON cut file missing cuts/joins/points/edits list: {cuts_spec}")
            elif isinstance(data, list):
                items = data
            else:
                raise ValueError(f"Unsupported JSON cuts structure: {cuts_spec}")
            for it in items:
                if isinstance(it, (int, float)):
                    cuts.append(float(it))
                elif isinstance(it, dict):
                    if any(k in it for k in ("time_s", "time", "sec", "t")):
                        for k in ("time_s", "time", "sec", "t"):
                            if k in it:
                                cuts.append(float(it[k]))
                                break
                    elif any(k in it for k in ("time_ms", "ms")):
                        for k in ("time_ms", "ms"):
                            if k in it:
                                cuts.append(float(it[k]) / 1000.0)
                                break
                    elif any(k in it for k in ("sample", "samples")):
                        for k in ("sample", "samples"):
                            if k in it:
                                cuts.append(float(it[k]) / float(sr))
                                break
        else:
            scale = 1.0
            for ln in raw.splitlines():
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                low = s.lower()
                if any(ch.isalpha() for ch in s.split(",")[0].split()[0]):
                    if "ms" in low:
                        scale = 0.001
                    elif "sample" in low:
                        scale = 1.0 / float(sr)
                    continue
                tok = s.split(",")[0].split()[0]
                try:
                    cuts.append(float(tok) * scale)
                except ValueError:
                    continue
    else:
        for tok in cuts_spec.replace(",", " ").split():
            cuts.append(float(tok))
    if not cuts:
        raise ValueError(f"No valid cut timestamps parsed from: {cuts_spec}")
    return cuts


def _extract_padded(sig, center, half_len):
    s0 = center - half_len
    s1 = center + half_len
    out = np.zeros(2 * half_len, dtype=np.float64)
    src0 = max(0, s0)
    src1 = min(len(sig), s1)
    if src1 > src0:
        out[src0 - s0:src1 - s0] = sig[src0:src1]
    return out


def _bark_db_frame(frame, sr, freqs, band_masks):
    win = np.hanning(len(frame))
    wn = float(np.sum(win ** 2))
    spec = np.fft.rfft(frame * win)
    mag2 = (np.abs(spec) ** 2) / max(wn, 1e-12)
    if len(mag2) > 2:
        mag2[1:-1] *= 2.0
    out_pwr = np.empty(24, dtype=np.float64)
    for bi in range(24):
        mk = band_masks[bi]
        out_pwr[bi] = float(np.sum(mag2[mk])) if np.any(mk) else 0.0
    return out_pwr, np.array([_pdb(p) for p in out_pwr], dtype=np.float64)


def _highpass_fft(seg, sr, f_lo=2500.0, f_hi=3500.0):
    n = len(seg)
    nfft = 1 << int(math.ceil(math.log2(max(256, n))))
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    H = np.ones_like(freqs)
    H[freqs <= f_lo] = 0.0
    trans = (freqs > f_lo) & (freqs < f_hi)
    if np.any(trans):
        H[trans] = 0.5 * (1.0 - np.cos(math.pi * (freqs[trans] - f_lo) / (f_hi - f_lo)))
    y = np.fft.irfft(np.fft.rfft(seg, nfft) * H, nfft)[:n]
    return y


def _sliding_rms_power(x, win_smp, hop_smp):
    if len(x) < win_smp:
        return np.array([float(np.mean(x * x))], dtype=np.float64)
    cs = np.concatenate([[0.0], np.cumsum(x * x)])
    starts = np.arange(0, len(x) - win_smp + 1, hop_smp, dtype=np.int64)
    return (cs[starts + win_smp] - cs[starts]) / float(win_smp)


def audit_perceptual_joins(cand_wav, cuts_spec, out_dir, ref_wav=None, max_seconds=None):
    """Time-shift-invariant edit-join artifact detector (click, crossfade phase-dip, timbre jump)."""
    os.makedirs(out_dir, exist_ok=True)
    cand, sr = _read_mono(cand_wav)
    ref = None
    if ref_wav:
        ref, sr_r = _read_mono(ref_wav)
        if sr_r != sr:
            ref = _match_sr(ref, sr_r, sr)

    if max_seconds and max_seconds > 0:
        max_n = int(round(max_seconds * sr))
        cand = cand[:max_n]
        if ref is not None:
            ref = ref[:max_n]

    cuts = _parse_cuts(cuts_spec, sr)
    half_ms = 80.0
    half_smp = int(round(half_ms * sr / 1000.0))
    ms = lambda v: int(round(v * sr / 1000.0))  # noqa: E731

    S = _spreading_matrix()
    quiet_pwr = 10.0 ** (-75.0 / 10.0)
    hf_win = max(8, ms(3.0))
    hf_hop = max(4, ms(1.0))
    env_win = max(16, ms(6.0))
    env_hop = max(8, ms(2.0))

    # 25 ms frame masks for spectral jump & 30 ms context masks for Bark click masking
    len_25 = max(64, ms(25.0))
    freqs_25 = np.fft.rfftfreq(len_25, 1.0 / sr)
    masks_25 = _build_band_masks(freqs_25, sr)
    len_30 = max(64, ms(30.0))
    freqs_30 = np.fft.rfftfreq(len_30, 1.0 / sr)
    masks_30 = _build_band_masks(freqs_30, sr)
    hf_band_idx = [i for i in range(24) if BARK_EDGES[i + 1] > 3000]

    joins = []
    for ci, t_s in enumerate(cuts):
        idx = int(round(t_s * sr))
        seg = _extract_padded(cand, idx, half_smp)
        center = half_smp

        mid_50 = seg[center - ms(50.0):center + ms(50.0)]
        mid_rms_db = _db(float(np.sqrt(np.mean(mid_50 ** 2))))

        hf_seg = _highpass_fft(seg, sr, 2500.0, 3500.0)
        hf_join_peak = float(np.max(np.abs(hf_seg[center - ms(10.0):center + ms(10.0)])))
        hf_join_peak_db = _db(hf_join_peak)

        # Optional reference lag telemetry (diagnostic only — NEVER penalized)
        left_lag_ms = None
        right_lag_ms = None
        lag_jump_ms = None
        if ref is not None:
            pad_lag = ms(120.0)
            l_c = _extract_padded(cand, idx - ms(33.5), ms(21.5))
            l_r = _extract_padded(ref, idx - ms(33.5), ms(21.5) + pad_lag)
            r_c = _extract_padded(cand, idx + ms(33.5), ms(21.5))
            r_r = _extract_padded(ref, idx + ms(33.5), ms(21.5) + pad_lag)
            if float(np.std(l_c)) > 1e-6 and float(np.std(l_r)) > 1e-6:
                ll, _, _, _ = _local_ncc_lag(l_r, l_c, pad_lag)
                left_lag_ms = round(ll * 1000.0 / float(sr), 2)
            if float(np.std(r_c)) > 1e-6 and float(np.std(r_r)) > 1e-6:
                rl, _, _, _ = _local_ncc_lag(r_r, r_c, pad_lag)
                right_lag_ms = round(rl * 1000.0 / float(sr), 2)
            if left_lag_ms is not None and right_lag_ms is not None:
                lag_jump_ms = round(right_lag_ms - left_lag_ms, 2)

        if mid_rms_db < -55.0 and hf_join_peak_db < -45.0:
            rec = {
                "index": ci,
                "time_s": round(float(t_s), 4),
                "status": "silent",
                "score": 100.0,
                "primary_issue": "none",
                "slope_spike_db": 0.0,
                "click_excess_db": 0.0,
                "click_nmr_db": -80.0,
                "dip_db": 0.0,
                "spectral_jump_db": 0.0,
            }
            if ref is not None:
                rec.update({"left_lag_ms": left_lag_ms, "right_lag_ms": right_lag_ms, "lag_jump_ms": lag_jump_ms})
            joins.append(rec)
            continue

        # Metric 1: Waveform slope discontinuity (2nd difference spike)
        d2 = np.abs(np.diff(seg, n=2))
        d2_j0 = max(0, center - ms(8.0) - 1)
        d2_j1 = min(len(d2), center + ms(8.0) - 1)
        d2_sh_l = d2[max(0, center - ms(55.0)):max(0, center - ms(15.0))]
        d2_sh_r = d2[min(len(d2), center + ms(15.0)):min(len(d2), center + ms(55.0))]
        d2_sh = np.concatenate([d2_sh_l, d2_sh_r])
        peak_join_d2 = float(np.max(d2[d2_j0:d2_j1])) if d2_j1 > d2_j0 else 0.0
        p95_sh_d2 = float(np.percentile(d2_sh, 95)) if len(d2_sh) else 0.0
        peak_join_d2_db = _db(peak_join_d2)
        slope_spike_db = max(0.0, _db(peak_join_d2 / max(p95_sh_d2, 1e-9)))

        # Metric 2: Bark-masked HF click burst (>3 kHz)
        hf_j_pwr = _sliding_rms_power(hf_seg[center - ms(10.0):center + ms(10.0)], hf_win, hf_hop)
        hf_l_pwr = _sliding_rms_power(hf_seg[center - ms(55.0):center - ms(15.0)], hf_win, hf_hop)
        hf_r_pwr = _sliding_rms_power(hf_seg[center + ms(15.0):center + ms(55.0)], hf_win, hf_hop)
        hf_sh_pwr = np.concatenate([hf_l_pwr, hf_r_pwr])
        e_join_hf = float(np.max(hf_j_pwr))
        p90_sh_hf = float(np.percentile(hf_sh_pwr, 90)) if len(hf_sh_pwr) else 1e-18
        hf_floor = max(quiet_pwr, (10.0 ** (mid_rms_db / 10.0)) * (10.0 ** (-55.0 / 10.0)))
        click_excess_db = max(0.0, _pdb(e_join_hf / max(p90_sh_hf, hf_floor)))

        ctx_30 = seg[center - ms(15.0):center - ms(15.0) + len_30]
        p_ctx, _ = _bark_db_frame(ctx_30, sr, freqs_30, masks_30)
        mask_ctx = np.maximum(S @ p_ctx, quiet_pwr)
        hf_mask_sum = float(np.sum(mask_ctx[hf_band_idx])) if hf_band_idx else quiet_pwr
        click_nmr_db = max(-80.0, min(40.0, _pdb(e_join_hf / max(hf_mask_sum, quiet_pwr))))

        # Metric 3: Crossfade phase-cancellation dip
        env_s0 = center - ms(55.0)
        env_s1 = center + ms(55.0)
        env_pwr = _sliding_rms_power(seg[env_s0:env_s1], env_win, env_hop)
        env_db = np.array([_pdb(p) for p in env_pwr], dtype=np.float64)
        env_t_ms = ((np.arange(len(env_db)) * env_hop + 0.5 * env_win) + env_s0 - center) * 1000.0 / float(sr)
        l_mask = (env_t_ms >= -26.0) & (env_t_ms <= -14.0)
        r_mask = (env_t_ms >= 14.0) & (env_t_ms <= 26.0)
        j_mask = (env_t_ms >= -10.0) & (env_t_ms <= 10.0)
        dip_db = 0.0
        if np.any(l_mask) and np.any(r_mask) and np.any(j_mask):
            l_db = float(np.median(env_db[l_mask]))
            r_db = float(np.median(env_db[r_mask]))
            if l_db > -45.0 and r_db > -45.0 and abs(l_db - r_db) <= 10.0:
                t_l = float(np.mean(env_t_ms[l_mask]))
                t_r = float(np.mean(env_t_ms[r_mask]))
                fracs = (env_t_ms[j_mask] - t_l) / max(t_r - t_l, 1e-6)
                expected_db = l_db + fracs * (r_db - l_db)
                dip_db = max(0.0, float(np.max(expected_db - env_db[j_mask])))

        # Metric 4: Abrupt spectral / formant jump
        f_l2 = seg[center - ms(55.0):center - ms(55.0) + len_25]
        f_l1 = seg[center - ms(30.0):center - ms(30.0) + len_25]
        f_r1 = seg[center + ms(5.0):center + ms(5.0) + len_25]
        f_r2 = seg[center + ms(30.0):center + ms(30.0) + len_25]
        _, db_l2 = _bark_db_frame(f_l2, sr, freqs_25, masks_25)
        _, db_l1 = _bark_db_frame(f_l1, sr, freqs_25, masks_25)
        _, db_r1 = _bark_db_frame(f_r1, sr, freqs_25, masks_25)
        _, db_r2 = _bark_db_frame(f_r2, sr, freqs_25, masks_25)
        peak_b = max(float(np.max(db_l1)), float(np.max(db_r1)))
        act_b = ((db_l1 >= peak_b - 35.0) | (db_r1 >= peak_b - 35.0)) & (np.maximum(db_l1, db_r1) > -75.0)
        if np.any(act_b):
            flux_l = float(np.mean(np.abs(db_l1[act_b] - db_l2[act_b])))
            flux_r = float(np.mean(np.abs(db_r2[act_b] - db_r1[act_b])))
            flux_j = float(np.mean(np.abs(db_r1[act_b] - db_l1[act_b])))
            spectral_jump_db = max(0.0, flux_j - max(flux_l, flux_r) - 2.0)
        else:
            spectral_jump_db = 0.0

        # Score & classification
        hf_audible = (click_nmr_db > 0.0) or (slope_spike_db > 14.0 and peak_join_d2_db > -50.0)
        pen_click = (max(0.0, slope_spike_db - 9.0) * 2.5 + max(0.0, click_excess_db - 6.0) * 3.0) if hf_audible else 0.0
        pen_dip = max(0.0, dip_db - 3.5) * 4.8
        pen_spec = max(0.0, spectral_jump_db - 3.5) * 4.0
        j_score = max(0.0, min(100.0, 100.0 - (pen_click + pen_dip + pen_spec)))

        if j_score >= 85.0:
            status = "clean"
            issue = "none"
        else:
            status = "borderline" if j_score >= 65.0 else "audible"
            p_map = [("click", pen_click), ("phase-dip", pen_dip), ("timbre-jump", pen_spec)]
            issue = max(p_map, key=lambda kv: kv[1])[0]

        rec = {
            "index": ci,
            "time_s": round(float(t_s), 4),
            "status": status,
            "score": round(j_score, 1),
            "primary_issue": issue,
            "slope_spike_db": round(slope_spike_db, 2),
            "click_excess_db": round(click_excess_db, 2),
            "click_nmr_db": round(click_nmr_db, 2),
            "dip_db": round(dip_db, 2),
            "spectral_jump_db": round(spectral_jump_db, 2),
        }
        if ref is not None:
            rec.update({"left_lag_ms": left_lag_ms, "right_lag_ms": right_lag_ms, "lag_jump_ms": lag_jump_ms})
        joins.append(rec)

    active_joins = [j for j in joins if j["status"] != "silent"]
    silent_joins = [j for j in joins if j["status"] == "silent"]
    clean_joins = [j for j in active_joins if j["status"] == "clean"]
    borderline_joins = [j for j in active_joins if j["status"] == "borderline"]
    audible_joins = [j for j in active_joins if j["status"] == "audible"]

    mean_score = float(np.mean([j["score"] for j in active_joins])) if active_joins else 100.0
    worst_score = float(min([j["score"] for j in active_joins])) if active_joins else 100.0
    audible_pct = (100.0 * len(audible_joins) / float(len(active_joins))) if active_joins else 0.0
    odg_est = max(-4.0, min(0.0, -4.0 * ((100.0 - mean_score) / 100.0)))
    worst_joins = sorted(active_joins, key=lambda j: j["score"])[:10]

    res = {
        "bench": VERSION,
        "mode": "joins",
        "ref": os.path.abspath(ref_wav) if ref_wav else None,
        "cand": os.path.abspath(cand_wav),
        "cuts_source": cuts_spec,
        "rate": sr,
        "duration_s": round(len(cand) / float(sr), 2),
        "perceptual_score": round(mean_score, 1),
        "odg_est": round(odg_est, 2),
        "joins_summary": {
            "total_joins": len(joins),
            "active_joins": len(active_joins),
            "silent_joins": len(silent_joins),
            "clean_joins": len(clean_joins),
            "borderline_joins": len(borderline_joins),
            "audible_joins": len(audible_joins),
            "audible_pct": round(audible_pct, 1),
            "worst_join_score": round(worst_score, 1),
        },
        "worst_joins": worst_joins,
        "joins": joins,
    }

    out_json = os.path.join(out_dir, "perceptual.json")
    out_md = os.path.join(out_dir, "PERCEPTUAL.md")
    out_png = os.path.join(out_dir, "perceptual-sheet.png")
    json.dump(res, open(out_json, "w"), indent=2)
    _draw_perceptual_sheet(res, out_png)

    js = res["joins_summary"]
    L = [
        f"# AIM Benchmark {VERSION} — Edit-Join Click / Dip / Timbre Audit (joins)",
        "",
        f"**Mean Active Join Score: `{res['perceptual_score']:.1f} / 100`** | **Est. ODG: `{res['odg_est']:+.2f}`** | Worst Join: `{js['worst_join_score']:.1f}/100`",
        f"Joins: `{js['total_joins']}` total (`{js['active_joins']}` active, `{js['silent_joins']}` silent) — `{js['clean_joins']}` clean, `{js['borderline_joins']}` borderline, **`{js['audible_joins']}` audible (`{js['audible_pct']:.1f}%`)**.",
        "",
        "## Worst Joins",
        "| # | Time (s) | Status | Score | Issue | Slope Spike (dB) | HF Excess (dB) | Click NMR (dB) | Dip (dB) | Timbre Jump (dB) |",
        "|---:|---:|---|---:|---|---:|---:|---:|---:|---:|",
    ]
    for wj in worst_joins:
        L.append(
            f"| {wj['index']} | {wj['time_s']:.3f} | {wj['status']} | {wj['score']:.1f} | {wj['primary_issue']} | "
            f"{wj['slope_spike_db']:+.1f} | {wj['click_excess_db']:+.1f} | {wj['click_nmr_db']:+.1f} | {wj['dip_db']:.1f} | {wj['spectral_jump_db']:.1f} |"
        )
    open(out_md, "w").write("\n".join(L) + "\n")
    return res


def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench perceptual", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", help="Reference WAV path (required for fixed and warp modes; optional lag telemetry for joins)")
    ap.add_argument("--cand", required=True, help="Candidate WAV path")
    ap.add_argument("--out", required=True, help="Output folder")
    ap.add_argument("--mode", choices=("fixed", "warp", "joins"), default="fixed", help="Analysis mode: fixed, warp, or joins (default: fixed)")
    ap.add_argument("--cuts", help="Path to JSON/CSV/TXT cut list or comma-separated seconds (required for --mode joins)")
    ap.add_argument("--max-lag-ms", type=float, default=None, help="Max alignment lag search in ms (default: 250 fixed, 150 warp)")
    ap.add_argument("--no-align", action="store_true", help="Disable automatic time/gain alignment (fixed mode)")
    ap.add_argument("--max-seconds", type=float, default=30.0, help="Max duration to analyze (default 30s; 0 = full file)")
    a = ap.parse_args(argv)

    if a.mode in ("fixed", "warp") and not a.ref:
        ap.error(f"--ref is required for --mode {a.mode}")
    if a.mode == "joins" and not a.cuts:
        ap.error("--cuts is required for --mode joins")

    if a.mode == "warp":
        max_lag = a.max_lag_ms if a.max_lag_ms is not None else 150.0
        res = audit_perceptual_warp(a.ref, a.cand, a.out, max_lag_ms=max_lag, max_seconds=a.max_seconds)
        wp = res["warp"]
        print(f"[perceptual:warp] Score={res['perceptual_score']:.1f}/100 ODG={res['odg_est']:+.2f} LSD={res['lsd_db']:.2f}dB windows={wp['active_windows']} lag=[{wp['lag_min_ms']:+.1f},{wp['lag_max_ms']:+.1f}]ms corr={wp['mean_local_corr']:.3f}")
    elif a.mode == "joins":
        ms_arg = a.max_seconds if a.max_seconds and a.max_seconds > 0 else None
        res = audit_perceptual_joins(a.cand, a.cuts, a.out, ref_wav=a.ref, max_seconds=ms_arg)
        js = res["joins_summary"]
        print(f"[perceptual:joins] Score={res['perceptual_score']:.1f}/100 ODG={res['odg_est']:+.2f} total={js['total_joins']} active={js['active_joins']} clean={js['clean_joins']} borderline={js['borderline_joins']} audible={js['audible_joins']} ({js['audible_pct']:.1f}%)")
    else:
        max_lag = a.max_lag_ms if a.max_lag_ms is not None else 250.0
        res = audit_perceptual(a.ref, a.cand, a.out, align=not a.no_align, max_seconds=a.max_seconds, max_lag_ms=max_lag)
        al = res["alignment"]
        print(f"[perceptual] Score={res['perceptual_score']:.1f}/100 ODG={res['odg_est']:+.2f} LSD={res['lsd_db']:.2f}dB delay={al['delay_samples']:+.2f}smp rawNull={al['raw_null_db']:+.1f}dB alignedNull={al['aligned_null_db']:+.1f}dB")
        if res["phase_only_alert"]:
            print("  NOTE: Phase-only null alert (tonally near-transparent despite poor raw null)")
    print(f"Report: {os.path.join(a.out, 'PERCEPTUAL.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
