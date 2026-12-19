#!/usr/bin/env python3
"""AIM Benchmark 0.13.0 — Native 24-Bark-Band Perceptual Audibility & Masking Audit.

Pure Python + NumPy + Pillow psychoacoustic comparison (zero external GPL or pip deps):
- Automatic FFT time alignment (+/-2048 samples with parabolic sub-sample lag) & optimal gain matching
- 24 Zwicker critical bands (Bark scale, 0..15.5 kHz) with simultaneous masking spreading
- Per-band Noise-to-Mask Ratio (NMR dB), level delta (dB), Log-Spectral Distance (LSD), and envelope modulation delta
- Overall Perceptual Match Score (0..100), estimated ODG (0.0 transparent .. -4.0), and phase-only null alert
- Outputs perceptual.json, PERCEPTUAL.md, and 2-panel perceptual-sheet.png
"""
import argparse
import json
import math
import os
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))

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


def _align_signals(ref, cand, max_lag=2048):
    """Align cand to ref via FFT cross-correlation (+/-max_lag) with parabolic sub-sample refinement."""
    n = min(len(ref), len(cand))
    if n < 64:
        return ref[:n], cand[:n], 0.0, 0, 1.0, 0.0
    r = ref[:n]
    c = cand[:n]

    # Measure correlation on active window up to 4 seconds for speed
    wlen = min(n, 48000 * 4)
    rw = r[:wlen]
    cw = c[:wlen]
    if np.std(rw) < 1e-8 or np.std(cw) < 1e-8:
        return r, c, 0.0, 0, 1.0, 0.0

    nfft = 1 << int(math.ceil(math.log2(wlen * 2)))
    R = np.fft.rfft(rw, nfft)
    C = np.fft.rfft(cw, nfft)
    cc = np.fft.irfft(C * np.conj(R), nfft)

    max_lag = min(max_lag, wlen // 2 - 2)
    pos = cc[:max_lag + 1]
    neg = cc[nfft - max_lag:]
    lags = np.concatenate([np.arange(-max_lag, 0), np.arange(0, max_lag + 1)])
    vals = np.concatenate([neg, pos])
    idx = int(np.argmax(np.abs(vals)))
    int_lag = int(lags[idx])

    sub_lag = float(int_lag)
    if 0 < idx < len(vals) - 1:
        y0, y1, y2 = abs(vals[idx - 1]), abs(vals[idx]), abs(vals[idx + 1])
        denom = (y0 - 2.0 * y1 + y2)
        if abs(denom) > 1e-12:
            delta = 0.5 * (y0 - y2) / denom
            sub_lag += float(max(-0.5, min(0.5, delta)))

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
    c_pow = float(np.dot(c_al, c_al))
    r_pow = float(np.dot(r_al, r_al))
    if c_pow <= 1e-18 or r_pow <= 1e-18:
        return r_al, c_al, sub_lag, int_lag, 1.0, 0.0
    g_opt = float(np.dot(r_al, c_al) / c_pow)
    if abs(g_opt) < 1e-6:
        g_opt = 1.0
    corr = float(np.dot(r_al, c_al) / math.sqrt(r_pow * c_pow))
    return r_al, c_al, sub_lag, int_lag, g_opt, corr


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


def _draw_perceptual_sheet(res, png_path):
    img = Image.new("RGB", (1320, 560), (15, 18, 24))
    dr = ImageDraw.Draw(img)
    ft = ImageFont.load_default()
    dr.rectangle([0, 0, 1320, 46], fill=(23, 27, 36))
    sc = res["perceptual_score"]
    col_b = (74, 222, 128) if sc >= 90 else ((245, 180, 69) if sc >= 75 else (255, 107, 120))
    dr.text((18, 15), f"AIM Benchmark 0.13.0 -- Perceptual 24-Bark Audibility Audit | Score {sc:.1f}/100 (ODG {res['odg_est']:+.2f})", fill=(236, 240, 246), font=ft)
    dr.rectangle([1145, 10, 1300, 36], fill=col_b)
    dr.text((1166, 17), f"SCORE {sc:5.1f}/100", fill=(14, 16, 22), font=ft)

    # Panel 1: 24-Bark NMR & Level Delta
    dr.rectangle([20, 64, 830, 536], fill=(21, 25, 34), outline=(42, 48, 62))
    dr.text((34, 74), "24 Zwicker Critical Bands — Noise-to-Mask Ratio (NMR dB, 0 dB = audible threshold) & Level Delta", fill=(216, 222, 232), font=ft)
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
    if res["phase_only_alert"]:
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


def audit_perceptual(ref_wav, cand_wav, out_dir, align=True, max_seconds=30.0):
    os.makedirs(out_dir, exist_ok=True)
    ref, sr_r = _read_mono(ref_wav)
    cand, sr_c = _read_mono(cand_wav)
    sr = sr_r
    if sr_c != sr and len(cand) > 1:
        t_old = np.linspace(0.0, 1.0, len(cand))
        t_new = np.linspace(0.0, 1.0, int(round(len(cand) * sr / float(sr_c))))
        cand = np.interp(t_new, t_old, cand)

    max_n = int(round(max_seconds * sr)) if max_seconds and max_seconds > 0 else min(len(ref), len(cand))
    ref = ref[:max_n]
    cand = cand[:max_n]

    n_raw = min(len(ref), len(cand))
    r_rms_raw = float(np.sqrt(np.mean(ref[:n_raw] ** 2)) + 1e-12)
    raw_null_db = _db(np.sqrt(np.mean((cand[:n_raw] - ref[:n_raw]) ** 2)) / r_rms_raw)

    if align:
        r_al, c_al, sub_lag, int_lag, g_opt, corr = _align_signals(ref, cand)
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

    # STFT 24-Bark analysis on active frames
    nfft = 2048
    hop = 1024
    win = np.hanning(nfft)
    win_norm = float(np.sum(win ** 2))
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    n_frames = max(1, 1 + (len(r_al) - nfft) // hop) if len(r_al) >= nfft else 1
    if len(r_al) < nfft:
        r_al = np.pad(r_al, (0, nfft - len(r_al)))
        c_matched = np.pad(c_matched, (0, nfft - len(c_matched)))
        err = c_matched - r_al

    ref_frames = np.empty((n_frames, 24), dtype=np.float64)
    cand_frames = np.empty((n_frames, 24), dtype=np.float64)
    err_frames = np.empty((n_frames, 24), dtype=np.float64)
    active = np.zeros(n_frames, dtype=bool)

    band_masks = []
    for i in range(24):
        lo, hi = BARK_EDGES[i], min(BARK_EDGES[i + 1], 0.49 * sr)
        if hi <= lo:
            band_masks.append(np.zeros_like(freqs, dtype=bool))
        else:
            m = (freqs >= lo) & (freqs < hi)
            if not np.any(m):
                nearest = int(np.argmin(np.abs(freqs - 0.5 * (lo + hi))))
                m[nearest] = True
            band_masks.append(m)

    for fi in range(n_frames):
        s0 = fi * hop
        rf = r_al[s0:s0 + nfft]
        cf = c_matched[s0:s0 + nfft]
        ef = err[s0:s0 + nfft]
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

    if not np.any(active):
        active[:] = True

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
        # Clamp extreme floor values when band is empty in both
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
    # Penalize unmasked energy above -10 dB NMR, spectral LSD, and envelope modulation difference
    excess_nmr = [max(0.0, x + 10.0) for x in nmr_list]
    mean_excess_nmr = float(np.mean(excess_nmr)) if excess_nmr else 0.0
    penalty = min(100.0, mean_excess_nmr * 2.2 + mean_lsd * 5.2 + mean_mod * 2.5)
    # Near-transparent floor when aligned null <= -80 dB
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
    top_audible = ranked[:3]
    phase_only_alert = bool(raw_null_db > -15.0 and score >= 88.0)

    res = {
        "bench": "0.13.0",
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
        "# AIM Benchmark 0.13.0 — Perceptual 24-Bark Audibility Report",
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


def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench perceptual", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", required=True, help="Reference WAV path")
    ap.add_argument("--cand", required=True, help="Candidate WAV path")
    ap.add_argument("--out", required=True, help="Output folder")
    ap.add_argument("--no-align", action="store_true", help="Disable automatic time/gain alignment")
    ap.add_argument("--max-seconds", type=float, default=30.0, help="Max duration to analyze (default 30s)")
    a = ap.parse_args(argv)
    res = audit_perceptual(a.ref, a.cand, a.out, align=not a.no_align, max_seconds=a.max_seconds)
    al = res["alignment"]
    print(f"[perceptual] Score={res['perceptual_score']:.1f}/100 ODG={res['odg_est']:+.2f} LSD={res['lsd_db']:.2f}dB delay={al['delay_samples']:+.2f}smp rawNull={al['raw_null_db']:+.1f}dB alignedNull={al['aligned_null_db']:+.1f}dB")
    if res["phase_only_alert"]:
        print("  NOTE: Phase-only null alert (tonally near-transparent despite poor raw null)")
    print(f"Report: {os.path.join(a.out, 'PERCEPTUAL.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
