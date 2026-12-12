"""aim-bench sweep & aim-bench mod (AIM Benchmark 0.10.0)

Multi-point parameter throw sweeps and time-varying modulator (LFO rate/BPM sync/shape/depth
& envelope follower attack/release) measurements.
"""
import argparse, json, math, os, sys
import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import bench as B


def _parse_param_spec(s):
    if "=" not in s:
        raise SystemExit(f"expected Name=v1,v2,... got '{s}'")
    name, _, rhs = s.partition("=")
    vals = [v.strip() for v in rhs.split(",") if v.strip()]
    if len(vals) < 2:
        raise SystemExit(f"give at least 2 sweep values in '{s}'")
    return name.strip(), vals


def _device_at_val(spec, pname, val):
    if "{val}" in spec:
        return spec.replace("{val}", val)
    if spec.split("|")[0].startswith("plugin:"):
        return f"{spec}|set:{pname}={val}"
    return spec


def _compact_metrics(dev, stim_wavs, rate, out_dir, log):
    os.makedirs(out_dir, exist_ok=True)
    jobs = [(w, os.path.join(out_dir, f"{k}.wav")) for k, w in stim_wavs.items()]
    dev.render(jobs, rate, log)
    y_sw = dev.load(os.path.join(out_dir, "sweep.wav"))
    y_tn = dev.load(os.path.join(out_dir, "tone.wav"))

    # Linear response via Farina on compact 4s sweep
    x_sw, _ = B.read_wav(stim_wavs["sweep"])
    pre = int(0.3 * rate)
    x_seg = x_sw[pre:pre + int(3.0 * rate), 0]
    y_seg = y_sw[pre:pre + len(x_seg) + int(0.4 * rate), 0]
    if len(y_seg) < len(x_seg):
        y_seg = np.pad(y_seg, (0, len(x_seg) - len(y_seg)))
    N = 1 << int(math.ceil(math.log2(len(x_seg) + len(y_seg))))
    H = np.fft.rfft(y_seg, N) / (np.fft.rfft(x_seg, N) + 1e-24)
    freqs = np.fft.rfftfreq(N, 1.0 / rate)
    pts = np.geomspace(30.0, min(18000.0, 0.45 * rate), 48)
    mag = np.array([20 * math.log10(max(abs(H[np.argmin(np.abs(freqs - fp))]), 1e-12)) for fp in pts])

    # Tone metrics at 1 kHz -12 dBFS
    ton_seg = y_tn[int(0.35 * rate):int(1.25 * rate), 0]
    fft_n = len(ton_seg)
    win = np.hanning(fft_n)
    sp = np.abs(np.fft.rfft(ton_seg * win)) * 2.0 / np.sum(win)
    tf = np.fft.rfftfreq(fft_n, 1.0 / rate)
    def amp_at(f0):
        idx = np.argmin(np.abs(tf - f0))
        lo, hi = max(0, idx - 2), min(len(sp), idx + 3)
        return float(np.max(sp[lo:hi]))
    f1 = max(amp_at(1000.0), 1e-12)
    h2 = 20 * math.log10(max(amp_at(2000.0), 1e-12) / f1)
    h3 = 20 * math.log10(max(amp_at(3000.0), 1e-12) / f1)
    rms_db = 20 * math.log10(max(float(np.sqrt(np.mean(ton_seg ** 2))), 1e-12))
    return dict(freqs=pts.tolist(), mag_db=mag.tolist(), h2_dbc=round(h2, 2), h3_dbc=round(h3, 2), rms_db=round(rms_db, 2))


def cmd_sweep(argv):
    ap = argparse.ArgumentParser(prog="aim-bench sweep", description="Multi-point parameter sweep comparison")
    ap.add_argument("--ref", required=True)
    ap.add_argument("--cand", required=True)
    ap.add_argument("--param", required=True, help="e.g. Drive=0.2,0.5,0.8")
    ap.add_argument("--cand-param", help="optional candidate param spec if named differently")
    ap.add_argument("--out", required=True)
    ap.add_argument("--rate", type=int, default=48000)
    ap.add_argument("--threshold", type=float, default=1.0)
    a = ap.parse_args(argv)

    os.makedirs(a.out, exist_ok=True)
    rname, rvals = _parse_param_spec(a.param)
    cname, cvals = _parse_param_spec(a.cand_param) if a.cand_param else (rname, rvals)
    if len(cvals) != len(rvals):
        raise SystemExit("ref and cand parameter sweeps must have the same number of points")

    rate = a.rate
    stim_dir = os.path.join(a.out, "stimuli")
    os.makedirs(stim_dir, exist_ok=True)
    # 3s log sweep (-18 dBFS) + 1.5s 1kHz tone (-12 dBFS)
    pre = np.zeros((int(0.3 * rate), 2))
    post = np.zeros((int(0.4 * rate), 2))
    sw_raw, _ = B.sweep_wave(rate, T=3.0, f1=20.0, f2=0.45 * rate)
    sw = 10 ** (-18 / 20) * sw_raw
    B.write_wav(os.path.join(stim_dir, "sweep.wav"), np.concatenate([pre, np.stack([sw, sw], 1), post]), rate)
    t_tn = np.arange(int(1.2 * rate)) / rate
    tn = 10 ** (-12 / 20) * np.sin(2 * np.pi * 1000.0 * t_tn)
    B.write_wav(os.path.join(stim_dir, "tone.wav"), np.concatenate([pre, np.stack([tn, tn], 1), post]), rate)
    stims = {"sweep": os.path.join(stim_dir, "sweep.wav"), "tone": os.path.join(stim_dir, "tone.wav")}

    rows = []
    ns = argparse.Namespace()
    log = lambda m: print(f"[sweep] {m}", flush=True)

    for idx, (rv, cv) in enumerate(zip(rvals, cvals)):
        r_spec = _device_at_val(a.ref, rname, rv)
        c_spec = _device_at_val(a.cand, cname, cv)
        log(f"point {idx + 1}/{len(rvals)}: ref={rname}={rv} vs cand={cname}={cv}")
        rd = B.Device(r_spec, "ref", ns)
        cd = B.Device(c_spec, "cand", ns)
        rm = _compact_metrics(rd, stims, rate, os.path.join(a.out, f"pt_{idx:02d}_ref"), log)
        cm = _compact_metrics(cd, stims, rate, os.path.join(a.out, f"pt_{idx:02d}_cand"), log)
        diff = np.array(cm["mag_db"]) - np.array(rm["mag_db"])
        lin_rms = float(np.sqrt(np.mean(diff ** 2)))
        lin_max = float(np.max(np.abs(diff)))
        rms_err = abs(cm["rms_db"] - rm["rms_db"])
        h2_err = abs(cm["h2_dbc"] - rm["h2_dbc"]) if max(cm["h2_dbc"], rm["h2_dbc"]) > -100 else 0.0
        h3_err = abs(cm["h3_dbc"] - rm["h3_dbc"]) if max(cm["h3_dbc"], rm["h3_dbc"]) > -100 else 0.0
        rows.append({
            "index": idx, "ref_val": rv, "cand_val": cv,
            "lin_rms_db": round(lin_rms, 3), "lin_max_db": round(lin_max, 3),
            "level_diff_db": round(cm["rms_db"] - rm["rms_db"], 3),
            "ref_h3_dbc": rm["h3_dbc"], "cand_h3_dbc": cm["h3_dbc"], "h3_err_db": round(h3_err, 2),
            "h2_err_db": round(h2_err, 2),
            "within": bool(lin_rms <= a.threshold and rms_err <= a.threshold and h3_err <= 2.0),
        })

    worst = max(rows, key=lambda r: r["lin_rms_db"] + abs(r["level_diff_db"]) + r["h3_err_db"])
    out = {"ref": a.ref, "cand": a.cand, "param": rname, "cand_param": cname, "threshold_db": a.threshold, "points": rows, "worst": worst, "all_within": all(r["within"] for r in rows)}
    json.dump(out, open(os.path.join(a.out, "sweep.json"), "w"), indent=1)

    # Render sweep-tracking.png
    W, H = 960, 420
    im = Image.new("RGB", (W, H), (22, 24, 30))
    dr = ImageDraw.Draw(im)
    gx0, gy0, gx1, gy1 = 70, 50, W - 40, H - 60
    dr.rectangle([gx0, gy0, gx1, gy1], outline=(70, 74, 86), width=1)
    max_y = max(3.0, max(max(r["lin_rms_db"], abs(r["level_diff_db"]), r["h3_err_db"]) for r in rows) * 1.15)
    ty_thr = gy1 - (a.threshold / max_y) * (gy1 - gy0)
    dr.line([(gx0, ty_thr), (gx1, ty_thr)], fill=(70, 200, 120), width=1)
    dr.text((gx0 + 6, max(gy0, ty_thr - 14)), f"threshold {a.threshold} dB", fill=(90, 210, 130))
    xs = [gx0 + (gx1 - gx0) * (i / max(1, len(rows) - 1)) for i in range(len(rows))]
    def poly(key, col):
        pts = [(xs[i], gy1 - min(1.0, abs(r[key]) / max_y) * (gy1 - gy0)) for i, r in enumerate(rows)]
        if len(pts) >= 2:
            dr.line(pts, fill=col, width=3)
        for px, py in pts:
            dr.ellipse([px - 4, py - 4, px + 4, py + 4], fill=col)
    poly("lin_rms_db", (245, 180, 69))
    poly("level_diff_db", (70, 190, 255))
    poly("h3_err_db", (255, 95, 115))
    for i, r in enumerate(rows):
        dr.text((xs[i] - 12, gy1 + 8), str(r["ref_val"]), fill=(210, 215, 225))
    dr.text((gx0, 16), f"Parameter Sweep: {rname}  (Gold=Lin RMS dB, Cyan=Level dB, Red=H3 err dB)  |  Worst: {worst['ref_val']}", fill=(240, 242, 248))
    im.save(os.path.join(a.out, "sweep-tracking.png"))

    md = [
        f"# Parameter Sweep: `{rname}` ({'ALL WITHIN' if out['all_within'] else 'DIVERGENCE FOUND'})",
        "",
        f"Reference `{a.ref}` vs Candidate `{a.cand}` across {len(rows)} points (worst point: `{worst['ref_val']}`).",
        "",
        "| point | ref val | cand val | lin RMS err (dB) | level diff (dB) | H3 err (dB) | status |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        md.append(f"| {r['index'] + 1} | `{r['ref_val']}` | `{r['cand_val']}` | {r['lin_rms_db']} | {r['level_diff_db']:+.3f} | {r['h3_err_db']} | **{'PASS' if r['within'] else 'GAP'}** |")
    md += ["", "Plot: `sweep-tracking.png`", ""]
    open(os.path.join(a.out, "SWEEP.md"), "w").write("\n".join(md))
    log(f"done -> {a.out}/SWEEP.md")


def _analyse_mod(lfo_y, env_y, rate, bpm):
    # Extract 10 ms hop RMS envelope (dB) inside carrier window (skip first/last 0.35s)
    hop = max(64, int(0.010 * rate))
    win = hop * 2
    s0 = int(0.35 * rate)
    s1 = max(s0 + hop * 16, len(lfo_y) - int(0.35 * rate))
    seg = lfo_y[s0:s1, 0]
    env_db = []
    for pos in range(0, len(seg) - win, hop):
        rms = float(np.sqrt(np.mean(seg[pos:pos + win] ** 2)))
        env_db.append(20 * math.log10(max(rms, 1e-12)))
    env_db = np.array(env_db)
    depth_db = float(np.percentile(env_db, 98) - np.percentile(env_db, 2)) if len(env_db) > 4 else 0.0

    # FFT of mean-subtracted envelope to recover LFO rate (Hz) and shape harmonics
    fs_env = rate / float(hop)
    z = env_db - np.mean(env_db)
    if len(z) > 16 and depth_db > 0.2:
        w = np.hanning(len(z))
        spec = np.abs(np.fft.rfft(z * w)) * 2.0 / np.sum(w)
        freqs = np.fft.rfftfreq(len(z), 1.0 / fs_env)
        mask = (freqs >= 0.08) & (freqs <= 25.0)
        if np.any(mask):
            sub_idx = np.where(mask)[0]
            pk_idx = sub_idx[int(np.argmax(spec[sub_idx]))]
            rate_hz = float(freqs[pk_idx])
            a1 = max(float(spec[pk_idx]), 1e-12)
            def h_ratio(mult):
                f_t = rate_hz * mult
                if f_t >= fs_env * 0.48:
                    return 0.0
                k = int(np.argmin(np.abs(freqs - f_t)))
                return float(np.max(spec[max(0, k - 1):min(len(spec), k + 2)])) / a1
            r2, r3 = h_ratio(2), h_ratio(3)
            if r3 > 0.22 and r2 < 0.15:
                shape = "square"
            elif r2 > 0.28 and r3 > 0.14:
                shape = "saw"
            elif r3 > 0.07:
                shape = "triangle"
            else:
                shape = "sine"
        else:
            rate_hz, shape = 0.0, "flat"
    else:
        rate_hz, shape = 0.0, "flat"

    # Match nearest musical BPM division
    divs = [("1/1", 0.25), ("1/2", 0.5), ("1/4D", 2.0 / 3.0), ("1/4", 1.0), ("1/4T", 1.5), ("1/8", 2.0), ("1/8T", 3.0), ("1/16", 4.0)]
    quarter_hz = bpm / 60.0
    nearest_div = "free"
    if rate_hz > 0.05:
        nearest_div = min(divs, key=lambda d: abs(d[1] * quarter_hz - rate_hz))[0]

    # Measure attack/release on step-burst probe (0.5s -30dB -> 1.0s -6dB -> 1.5s -30dB)
    eseg = env_y[:, 0]
    e_env = np.array([float(np.sqrt(np.mean(eseg[p:p + win] ** 2))) for p in range(0, len(eseg) - win, hop)])
    t_env = np.arange(len(e_env)) * (hop / rate)
    atk_mask = (t_env >= 0.45) & (t_env <= 1.4)
    atk_ms, rel_ms = None, None
    if np.any(atk_mask):
        v = e_env[atk_mask]
        v0, v1 = float(np.median(v[:3])), float(np.median(v[-10:]))
        if abs(v1 - v0) > 1e-4:
            lo, hi = v0 + 0.1 * (v1 - v0), v0 + 0.9 * (v1 - v0)
            i_lo = next((i for i, q in enumerate(v) if (q - v0) * (v1 - v0) >= 0.1 * (v1 - v0) ** 2), None)
            i_hi = next((i for i, q in enumerate(v) if (q - v0) * (v1 - v0) >= 0.9 * (v1 - v0) ** 2), None)
            if i_lo is not None and i_hi is not None and i_hi >= i_lo:
                atk_ms = round((i_hi - i_lo) * (hop / rate) * 1000.0, 1)
    rel_mask = (t_env >= 1.45) & (t_env <= 2.9)
    if np.any(rel_mask):
        v = e_env[rel_mask]
        v0, v1 = float(np.median(v[:3])), float(np.median(v[-10:]))
        if abs(v0 - v1) > 1e-4:
            i_hi = next((i for i, q in enumerate(v) if abs(q - v0) >= 0.1 * abs(v0 - v1)), None)
            i_lo = next((i for i, q in enumerate(v) if abs(q - v0) >= 0.9 * abs(v0 - v1)), None)
            if i_hi is not None and i_lo is not None and i_lo >= i_hi:
                rel_ms = round((i_lo - i_hi) * (hop / rate) * 1000.0, 1)

    return {
        "lfo_rate_hz": round(rate_hz, 3),
        "nearest_bpm_div": f"{nearest_div} @ {bpm:g} BPM",
        "depth_db": round(depth_db, 2),
        "shape": shape,
        "attack_ms": atk_ms,
        "release_ms": rel_ms,
        "env_db": env_db.tolist(),
    }


def cmd_mod(argv):
    ap = argparse.ArgumentParser(prog="aim-bench mod", description="Measure LFO modulation rate/depth/shape & envelope follower dynamics")
    ap.add_argument("--ref", required=True)
    ap.add_argument("--cand")
    ap.add_argument("--bpm", type=float, default=120.0)
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--carrier-hz", type=float, default=1000.0)
    ap.add_argument("--rate", type=int, default=48000)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    os.makedirs(a.out, exist_ok=True)
    rate = a.rate
    stim_dir = os.path.join(a.out, "stimuli")
    os.makedirs(stim_dir, exist_ok=True)
    pad = np.zeros((int(0.25 * rate), 2))
    t_lfo = np.arange(int(a.seconds * rate)) / rate
    lfo_sig = 10 ** (-12 / 20) * np.sin(2 * np.pi * a.carrier_hz * t_lfo)
    lfo_wav = os.path.join(stim_dir, "lfo_probe.wav")
    B.write_wav(lfo_wav, np.concatenate([pad, np.stack([lfo_sig, lfo_sig], 1), pad]), rate)

    t1 = np.arange(int(0.5 * rate)) / rate
    t2 = np.arange(int(1.0 * rate)) / rate
    t3 = np.arange(int(1.5 * rate)) / rate
    env_sig = np.concatenate([
        10 ** (-30 / 20) * np.sin(2 * np.pi * a.carrier_hz * t1),
        10 ** (-6 / 20) * np.sin(2 * np.pi * a.carrier_hz * t2),
        10 ** (-30 / 20) * np.sin(2 * np.pi * a.carrier_hz * t3),
    ])
    env_wav = os.path.join(stim_dir, "env_probe.wav")
    B.write_wav(env_wav, np.stack([env_sig, env_sig], 1), rate)

    ns = argparse.Namespace()
    log = lambda m: print(f"[mod] {m}", flush=True)

    def run_side(spec, tag):
        d = B.Device(spec, "ref", ns)
        od = os.path.join(a.out, tag)
        os.makedirs(od, exist_ok=True)
        lo, eo = os.path.join(od, "lfo_out.wav"), os.path.join(od, "env_out.wav")
        d.render([(lfo_wav, lo), (env_wav, eo)], rate, log)
        return _analyse_mod(d.load(lo), d.load(eo), rate, a.bpm)

    ref_m = run_side(a.ref, "ref")
    cand_m = run_side(a.cand, "cand") if a.cand else None

    diff = None
    if cand_m:
        diff = {
            "rate_err_hz": round(abs(cand_m["lfo_rate_hz"] - ref_m["lfo_rate_hz"]), 3),
            "depth_err_db": round(abs(cand_m["depth_db"] - ref_m["depth_db"]), 2),
            "shape_match": cand_m["shape"] == ref_m["shape"],
        }

    # Plot mod-envelope.png
    W, H = 960, 420
    im = Image.new("RGB", (W, H), (22, 24, 30))
    dr = ImageDraw.Draw(im)
    gx0, gy0, gx1, gy1 = 65, 48, W - 30, H - 44
    dr.rectangle([gx0, gy0, gx1, gy1], outline=(70, 74, 86), width=1)
    all_v = ref_m["env_db"] + (cand_m["env_db"] if cand_m else [])
    lo_db = min(all_v) - 1.0 if all_v else -20.0
    hi_db = max(all_v) + 1.0 if all_v else 0.0
    span = max(2.0, hi_db - lo_db)
    def plot_env(vals, col):
        pts = [(gx0 + (gx1 - gx0) * (i / max(1, len(vals) - 1)), gy1 - ((v - lo_db) / span) * (gy1 - gy0)) for i, v in enumerate(vals)]
        if len(pts) >= 2:
            dr.line(pts, fill=col, width=2)
    plot_env(ref_m["env_db"], (245, 180, 69))
    if cand_m:
        plot_env(cand_m["env_db"], (70, 200, 255))
    dr.text((gx0, 14), f"Modulator Envelope  |  Ref: {ref_m['lfo_rate_hz']} Hz ({ref_m['shape']}), depth {ref_m['depth_db']} dB [{ref_m['nearest_bpm_div']}]", fill=(240, 242, 248))
    im.save(os.path.join(a.out, "mod-envelope.png"))

    out = {"ref": {k: v for k, v in ref_m.items() if k != "env_db"}, "cand": ({k: v for k, v in cand_m.items() if k != "env_db"} if cand_m else None), "diff": diff}
    json.dump(out, open(os.path.join(a.out, "mod.json"), "w"), indent=1)
    md = [
        "# Modulator Analysis",
        "",
        f"- **Reference** (`{a.ref}`): rate `{ref_m['lfo_rate_hz']} Hz` (`{ref_m['nearest_bpm_div']}`), depth `{ref_m['depth_db']} dB`, shape `{ref_m['shape']}`, step attack `{ref_m['attack_ms']} ms`, release `{ref_m['release_ms']} ms`.",
    ]
    if cand_m:
        md.append(f"- **Candidate** (`{a.cand}`): rate `{cand_m['lfo_rate_hz']} Hz` (`{cand_m['nearest_bpm_div']}`), depth `{cand_m['depth_db']} dB`, shape `{cand_m['shape']}` (rate err `{diff['rate_err_hz']} Hz`, depth err `{diff['depth_err_db']} dB`, shape match `{diff['shape_match']}`).")
    md += ["", "Plot: `mod-envelope.png`", ""]
    open(os.path.join(a.out, "MOD.md"), "w").write("\n".join(md))
    log(f"done -> {a.out}/MOD.md")
