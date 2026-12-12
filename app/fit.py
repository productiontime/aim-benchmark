"""AIM Benchmark 0.3.0: move the knobs, not only measure them.

  fit            any chain template (blocks with {"fit": [lo, hi]} values, and/or "plugin_params" of the candidate plug-in);
                 Nelder-Mead on the bench's own measurements, then a full before/after bench run.
  fit-eq         EQ bands (bell, shelves, high/low-pass) found from the measured response, optional delay + allpasses for
                 the phase. Solved on the analytic filter response: seconds, not minutes.
  fit-harmonics  a level-tracking saturator table (H2..H9 per level) that adds what the reference has and the candidate
                 doesn't, from the tone grid (phase-aware: only the in-phase part can be added by a memoryless shaper).
  rank           measure many candidates against one reference and sort them (which gate/EQ/comp comes closest).

Everything a fit finds is written as a chain JSON (re-usable with --cand-post / chain:), a C++ struct for
BenchBlocks.h (the same code), the knob values in words, and before/after bench runs with plots.
"""
import argparse, copy, json, math, os, shutil, sys, time
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import bench as B, blocks as K

TESTS_FOR = {"linear": lambda c: [f"sweep_{c['sweep_levels'][0]:g}"], "harmonics": lambda c: ["tones"], "thdn": lambda c: ["thdn"],
             "dynamics": lambda c: ["step"], "gate": lambda c: ["gate"], "music": lambda c: ["music"], "imd": lambda c: ["imd"],
             "multitone": lambda c: [f"multitone_{c['mt_levels'][0]:g}"], "crosstalk": lambda c: ["crosstalk"]}

class ArrayDev:
    def __init__(s, Y): s.Y = Y
    def load(s, key): return s.Y[key]

def metrics(Y, S, cfg):
    return B.analyse_device(ArrayDev(Y), {n: S[n] for n in S}, {n: {"t1": n} for n in Y}, cfg, "t1")

def _rms(v): v = np.asarray([x for x in v if x is not None and np.isfinite(x)], float); return float(np.sqrt(np.mean(v * v))) if len(v) else 0.0

def loss_parts(Rr, Rc, targets, cfg, Yr=None, Yc=None, S=None):
    """One number per target (about 'dB of error'); lower is closer."""
    P = {}; mind = cfg.get("min_dbc", -120)
    if "linear" in targets:
        d, ph = [], []
        for lv, chs in Rr.get("linear", {}).items():
            a, b = chs["L"], Rc.get("linear", {}).get(lv, {}).get("L")
            if not b: continue
            d += [q - p for p, q in zip(a["mag_pts"], b["mag_pts"]) if p is not None and q is not None]
            ph += [((q - p + 180) % 360 - 180) for p, q in zip(a["phase_pts"], b["phase_pts"]) if p is not None and q is not None]
        P["linear"] = _rms(d) + (_rms(ph) / 20 if cfg.get("with_phase") else 0)
    if "harmonics" in targets:
        A = {(t["f"], t["level"]): t for t in Rr.get("tones", [])}; d, g = [], []
        for t in Rc.get("tones", []):
            a = A.get((t["f"], t["level"]))
            if not a: continue
            g.append(t["gain_db"] - a["gain_db"])
            fl = max(a["floor_dbc"], t["floor_dbc"], mind)
            for h in cfg.get("fit_harmonics", range(2, 10)):
                k = f"H{h}_dbc"
                if k in a and k in t and (a[k] > fl or t[k] > fl): d.append(max(t[k], fl) - max(a[k], fl))
        P["harmonics"] = _rms(d) + _rms(g)
    if "thdn" in targets:
        A = {(t["f"], t["level"]): t for t in Rr.get("thdn", [])}; g, h = [], []
        for t in Rc.get("thdn", []):
            a = A.get((t["f"], t["level"]))
            if a: g.append(t["gain_db"] - a["gain_db"]); h.append(max(t["thd_db"] or mind, mind) - max(a["thd_db"] or mind, mind))
        P["thdn"] = _rms(g) + 0.5 * _rms(h)
    if "dynamics" in targets and Rr.get("step") and Rc.get("step"):
        # attack and release count separately (a long release stretch must not drown the attack)
        sr_, sc_ = Rr["step"], Rc["step"]; t = np.array(sr_["trace_t"]); a = np.array([v if v is not None else 0 for v in sr_["trace_db"]]); b = np.array([v if v is not None else 0 for v in sc_["trace_db"]])
        m = min(len(a), len(b), len(t)); t, a, b = t[:m], a[:m], b[:m]; win = lambda t0, t1: _rms((b - a)[(t >= t0) & (t < t1)])
        lr = lambda x, y: abs(math.log2(max(y, 0.05) / max(x, 0.05))) if x and y else (0 if not x and not y else 2.0)
        P["dynamics"] = win(1.0, 1.3) + win(2.0, 4.0) + win(0.5, 1.0) + win(1.5, 2.0) + 2 * lr(sr_["attack_ms"], sc_["attack_ms"]) + 2 * lr(sr_["release_ms"], sc_["release_ms"]) + \
                        0.5 * _rms([y["overshoot_db"] - x["overshoot_db"] for x, y in zip(Rr.get("bursts", []), Rc.get("bursts", []))])
    if "gate" in targets and Rr.get("gate") and Rc.get("gate"):
        a, b = Rr["gate"], Rc["gate"]; m = min(len(a["trace_db"]), len(b["trace_db"]))
        P["gate"] = _rms([max(q or -80, -80) - max(p or -80, -80) for p, q in zip(a["trace_db"][:m], b["trace_db"][:m])]) / 3 + \
                    _rms([max(q or -80, -80) - max(p or -80, -80) for p, q in zip(a["hit_trace_db"], b["hit_trace_db"])]) / 3
    if "multitone" in targets:
        for lv, a in Rr.get("multitone", {}).items():
            b = Rc.get("multitone", {}).get(lv)
            if b: P["multitone"] = _rms([q - p for p, q in zip(a["gain_db"], b["gain_db"]) if p is not None and q is not None]) + \
                                   0.3 * _rms([max(q, -120) - max(p, -120) for p, q in zip(a["dist_floor_db"], b["dist_floor_db"]) if p is not None and q is not None])
    if "imd" in targets:
        A = {(t["kind"], t["level"]): t for t in Rr.get("imd", [])}; d = []
        for t in Rc.get("imd", []):
            a = A.get((t["kind"], t["level"]))
            if a: d += [max(t[k], mind) - max(a[k], mind) for k in ("imd_db", "d2_db", "d3_db") if k in t and t[k] is not None and a.get(k) is not None]
        P["imd"] = _rms(d)
    if "music" in targets and Yr is not None and Yc is not None and "music" in Yr:
        st = S["music"]; s0 = st.meta["start"]; n = st.meta["n"]
        x = Yr["music"][s0 + int(round(Rr["latency_samples"])): s0 + int(round(Rr["latency_samples"])) + n, 0]
        y = Yc["music"][s0 + int(round(Rc["latency_samples"])): s0 + int(round(Rc["latency_samples"])) + n, 0]; m = min(len(x), len(y))
        y2, _ = B.align_fine(x[:m], y[:m], 16); nd = B.null_db(x[:m], y2, cfg["rate"], False)["null_db"]; P["music"] = (max(nd, -80) + 80) / 4
    w = cfg.get("weights", {}); P["total"] = sum(w.get(k, 1.0) * v for k, v in P.items()); return P

def nelder_mead(f, x0, step=0.2, iters=200, log=None):
    n = len(x0); clip = lambda v: np.clip(v, 0, 1)
    pts = [clip(np.array(x0, float))] + [clip(np.array(x0, float) + step * np.eye(n)[i] * (1 if x0[i] < 0.5 else -1)) for i in range(n)]
    vals = [f(p) for p in pts]; it = 0
    while it < iters:
        o = np.argsort(vals); pts = [pts[i] for i in o]; vals = [vals[i] for i in o]; it += 1
        if log and it % 10 == 0: log(f"  step {it}: best {vals[0]:.4f}")
        if np.max(np.abs(np.array(vals) - vals[0])) < 1e-5 and np.max([np.max(np.abs(p - pts[0])) for p in pts]) < 1e-4: break
        c = np.mean(pts[:-1], 0); xr = clip(c + (c - pts[-1])); fr = f(xr)
        if fr < vals[0]:
            xe = clip(c + 2 * (c - pts[-1])); fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]: pts[-1], vals[-1] = xr, fr
        else:
            xc = clip(c + 0.5 * (pts[-1] - c)); fc = f(xc)
            if fc < vals[-1]: pts[-1], vals[-1] = xc, fc
            else:
                for i in range(1, n + 1): pts[i] = clip(pts[0] + 0.5 * (pts[i] - pts[0])); vals[i] = f(pts[i])
    i = int(np.argmin(vals)); return pts[i], vals[i]

# ------------------------------------------------------------------ shared set-up
def setup(a, targets, log):
    cfg = B.default_cfg(a, a.rate or 48000); cfg["with_phase"] = a.phase; cfg["weights"] = dict(kv.split("=") for kv in (a.weights or "").split(",") if "=" in kv)
    cfg["weights"] = {k: float(v) for k, v in cfg["weights"].items()}
    if a.fit_harmonics: cfg["fit_harmonics"] = [int(v) for v in a.fit_harmonics.split(",")]
    S = B.build_stimuli(cfg); names = set(f"sweep_{cfg['sweep_levels'][0]:g}" for _ in [0])
    for t in targets: names |= set(TESTS_FOR[t](cfg))
    S = {n: S[n] for n in names if n in S}; wd = os.path.join(a.out, "work"); os.makedirs(os.path.join(wd, "stimuli"), exist_ok=True)
    for n, st in S.items(): B.write_wav(os.path.join(wd, "stimuli", n + ".wav"), st.audio(), cfg["rate"])
    return cfg, S, wd

def render_device(spec, role, a, S, wd, tag, log, rate):
    ns = argparse.Namespace(**{f"{role}_set": None, f"{role}_text": None, f"{role}_trim_db": 0.0, f"{role}_pre": None, f"{role}_post": None})
    d = B.Device(spec, role, ns); od = os.path.join(wd, tag); os.makedirs(od, exist_ok=True)
    jobs = [(os.path.join(wd, "stimuli", n + ".wav"), os.path.join(od, n + "_t1.wav")) for n in S]
    if d.is_hw:
        q = B.HardwareQueue(log, od, a.hw_wait_min); q.acquire()
        try: d.render(jobs, rate, log)
        finally: q.release()
    else: d.render(jobs, rate, log)
    return {n: d.load(os.path.join(od, n + "_t1.wav")) for n in S}

def finish(a, chain, before_parts, after_parts, log, extra_lines=(), cand_spec=None):
    os.makedirs(a.out, exist_ok=True); fc = os.path.join(a.out, "fitted-chain.json"); json.dump(chain, open(fc, "w"), indent=1)
    open(os.path.join(a.out, "fitted-chain.h"), "w").write(K.cpp_snippet({"blocks": chain.get("blocks", [])}))
    if getattr(a, "export_signalflow", False):
        import signalflow_export as SFE
        sf = SFE.chain_to_signalflow(chain, name=os.path.basename(os.path.abspath(a.out)))
        json.dump(sf, open(os.path.join(a.out, "signal_flow.json"), "w"), indent=1)
        log("wrote signal_flow.json (Plugin UI Maker compatible)")
    L = [f"# Fit result ({time.strftime('%Y-%m-%d %H:%M')}, AIM Benchmark {B.VERSION})", "", f"Reference: `{a.ref}`  ", f"Candidate: `{cand_spec or a.cand or '(none: the chain alone)'}`", "",
         "## What to change", ""] + [f"- {x}" for x in K.describe(chain)]
    if chain.get("plugin_params"): L += [f"- plug-in knob **{k}** = {v:.4f} (normalised)" for k, v in chain["plugin_params"].items()]
    L += ["", "## How close (lower is closer; about dB of error per target)", "| target | before | after |", "|---|---|---|"]
    for k in after_parts: L.append(f"| {k} | {before_parts.get(k, float('nan')):.3f} | {after_parts[k]:.3f} |")
    L += [""] + list(extra_lines) + ["", "Files: `fitted-chain.json` (use with `--cand-post` or `chain:`), `fitted-chain.h` (same blocks in C++, BenchBlocks.h),",
          "`before/` and `after/` = full bench runs (every test, plots, differences list) when verified."]
    open(os.path.join(a.out, "FIT-REPORT.md"), "w").write("\n".join(L) + "\n"); log("wrote FIT-REPORT.md, fitted-chain.json, fitted-chain.h")
    return fc

def verify(a, fc, log, cand_override=None):
    """Full bench before (cand as given) and after (cand + fitted chain)."""
    if a.no_verify: return
    base = dict(vars(a)); base.update(cand_set=None, cand_text=None, cand_trim_db=0.0, cand_pre=None, cand_post=None, ref_set=None, ref_text=None, ref_trim_db=0.0, ref_pre=None, ref_post=None)
    cand = cand_override or a.cand
    if cand:
        ns = argparse.Namespace(**base); ns.out = os.path.join(a.out, "before"); ns.cand = cand; log("full bench BEFORE"); B.run(ns)
    ns = argparse.Namespace(**base); ns.out = os.path.join(a.out, "after")
    if cand: ns.cand = cand + f"|post:{fc}" if not (a.position == "pre") else cand + f"|pre:{fc}"
    else: ns.cand = f"chain:{fc}"
    if os.path.exists(os.path.join(a.out, "before", "ref")):   # don't render (or capture) the reference twice
        ns.ref = "dir:" + os.path.join(a.out, "before", "ref")
    log("full bench AFTER"); B.run(ns)

# ------------------------------------------------------------------ fit (general)
def cmd_fit(a, log):
    if a.position == "auto": a.position = "post"
    targets = a.targets.split(","); cfg, S, wd = setup(a, targets, log); rate = cfg["rate"]
    tpl = K.load(a.chain); frees = K.free_params(tpl)
    if not frees: raise SystemExit("the chain template has no {\"fit\": [lo, hi]} values")
    log(f"fitting {len(frees)} knobs: " + ", ".join("/".join(str(p) for p in path[1:]) for path, _ in frees))
    Yr = render_device(a.ref, "ref", a, S, wd, "ref", log, rate); Rr = metrics(Yr, S, cfg)
    plug = [f for f in frees if f[0][0] == "plugin_params"]
    base = None
    if a.cand and not plug and a.position == "post": base = render_device(a.cand, "cand", a, S, wd, "cand-raw", log, rate)
    count = [0]
    def candidate(chain):
        count[0] += 1
        if base is not None: return {n: K.process(chain, y, rate) for n, y in base.items()}
        if not a.cand: return {n: K.process(chain, S[n].audio(), rate) for n in S}
        spec = a.cand + "".join(f"|set:{k}={v}" for k, v in (chain.get("plugin_params") or {}).items())
        ed = os.path.join(wd, f"eval{count[0]}"); os.makedirs(os.path.join(ed, "stimuli"), exist_ok=True)
        for n in S:
            x = S[n].audio(); B.write_wav(os.path.join(ed, "stimuli", n + ".wav"), K.process(chain, x, rate) if a.position == "pre" and chain.get("blocks") else x, rate)
        Y = render_device(spec, "cand", a, S, ed, "out", log, rate)
        if a.position == "post" and chain.get("blocks"): Y = {n: K.process(chain, y, rate) for n, y in Y.items()}
        shutil.rmtree(ed, ignore_errors=True); return Y
    def score(u):
        ch = K.with_values(tpl, frees, [K.from_unit(sp, v) for (_, sp), v in zip(frees, u)])
        if not ch.get("blocks"): ch["blocks"] = []
        Yc = candidate(ch); return loss_parts(Rr, metrics(Yc, S, cfg), targets, cfg, Yr, Yc, S)["total"]
    x0 = [K.to_unit(sp, K.start_value(sp)) for _, sp in frees]
    empty = K.with_values(tpl, frees, [K.start_value(sp) for _, sp in frees]); Yc0 = candidate({"blocks": []} if a.cand else K.resolved(tpl))
    before = loss_parts(Rr, metrics(Yc0, S, cfg), targets, cfg, Yr, Yc0, S); log(f"before: {before}")
    best, val = x0, score(x0)
    for r, step in enumerate((0.25, 0.08)):
        x, v = nelder_mead(score, best, step=step, iters=a.iters // 2, log=log)
        if v < val: best, val = x, v
        log(f"round {r + 1}: total {val:.4f} after {count[0]} measurements")
    fitted = K.with_values(tpl, frees, [K.from_unit(sp, v) for (_, sp), v in zip(frees, best)])
    Yc = candidate(fitted); after = loss_parts(Rr, metrics(Yc, S, cfg), targets, cfg, Yr, Yc, S); log(f"after: {after}")
    fc = finish(a, fitted, before, after, log, [f"Fitted on: {', '.join(targets)}; {count[0]} measurements."])
    cand = a.cand + "".join(f"|set:{k}={v}" for k, v in (fitted.get("plugin_params") or {}).items()) if a.cand else None
    if not fitted.get("blocks"):   # plug-in knobs only: after = the plug-in at the found settings
        if not a.no_verify:
            base_ns = dict(vars(a)); base_ns.update(cand_set=None, cand_text=None, cand_trim_db=0.0, cand_pre=None, cand_post=None, ref_set=None, ref_text=None, ref_trim_db=0.0, ref_pre=None, ref_post=None)
            ns = argparse.Namespace(**base_ns); ns.out = os.path.join(a.out, "after"); ns.cand = cand; B.run(ns)
    else: verify(a, fc, log, cand)
    shutil.rmtree(wd, ignore_errors=True)

# ------------------------------------------------------------------ fit-eq (analytic)
def cmd_fit_eq(a, log):
    cfg, S, wd = setup(a, ["linear"], log); rate = cfg["rate"]; lv = f"{cfg['sweep_levels'][0]:g}"
    Yr = render_device(a.ref, "ref", a, S, wd, "ref", log, rate); Rr = metrics(Yr, S, cfg)
    Rc = metrics(render_device(a.cand, "cand", a, S, wd, "cand", log, rate), S, cfg) if a.cand else None
    ref = Rr["linear"][lv]["L"]; f = np.array(ref["fine_hz"]); rm = np.array([v if v is not None else np.nan for v in ref["mag_db"]]); rp = np.array([v if v is not None else np.nan for v in ref["phase_deg"]])
    if Rc: c = Rc["linear"][lv]["L"]; cm = np.array([v if v is not None else np.nan for v in c["mag_db"]]); cp = np.array([v if v is not None else np.nan for v in c["phase_deg"]])
    else: cm = np.zeros(len(f)); cp = np.zeros(len(f))
    ok = np.isfinite(rm) & np.isfinite(cm) & (f >= a.eq_lo) & (f <= min(a.eq_hi, 0.45 * rate)); f, T = f[ok], (rm - cm)[ok]
    blocks = [{"type": "gain", "db": float(np.median(T[(f > 500) & (f < 2000)])) if np.any((f > 500) & (f < 2000)) else 0.0}]
    def mag(bl): return 20 * np.log10(np.abs(K.response({"blocks": bl}, f, rate)) + 1e-30)
    def err(bl): return float(np.sqrt(np.mean((T - mag(bl)) ** 2)))
    SPACE = {"freq": (20, 20000, True), "gain_db": (-24, 24, False), "q": (0.1, 12, True), "db": (-24, 24, False)}
    def tune(bl, idx, iters):
        keys = [(i, k) for i in idx for k in ("freq", "gain_db", "q", "db") if k in bl[i] and not (k == "gain_db" and bl[i]["type"] in ("highpass", "lowpass")) and not (k == "q" and bl[i]["type"] in ("highpass", "lowpass") and bl[i].get("order", 2) != 2)]
        specs = [{"fit": list(SPACE[k][:2]), "log": SPACE[k][2]} for _, k in keys]
        def put(u):
            b2 = copy.deepcopy(bl)
            for (i, k), sp, v in zip(keys, specs, u): b2[i][k] = K.from_unit(sp, v)
            return b2
        u0 = [K.to_unit(sp, min(max(bl[i][k], sp["fit"][0]), sp["fit"][1])) for (i, k), sp in zip(keys, specs)]
        u, _ = nelder_mead(lambda u: err(put(u)), u0, step=0.1, iters=iters); return put(u)
    blocks = tune(blocks, [0], 60); log(f"EQ: level offset {blocks[0]['db']:+.2f} dB, error {err(blocks):.3f} dB")
    for k in range(a.bands):
        R = T - mag(blocks)
        if np.max(np.abs(R)) < a.eq_tol: break
        i = int(np.argmax(np.abs(np.convolve(R, np.ones(5) / 5, "same")))); f0 = float(f[i]); g0 = float(R[i]); best = None
        trials = [{"type": "bell", "freq": f0, "gain_db": g0, "q": 1.0}, {"type": "lowshelf", "freq": max(f0, 25), "gain_db": g0, "q": 0.7}, {"type": "highshelf", "freq": min(f0, 15000), "gain_db": g0, "q": 0.7}]
        if g0 < 0 and f0 < 200: trials += [{"type": "highpass", "freq": f0 / 2, "order": o, "q": 0.7071} for o in (1, 2)]
        if g0 < 0 and f0 > 5000: trials += [{"type": "lowpass", "freq": f0 * 1.5, "order": o, "q": 0.7071} for o in (1, 2)]
        for t in trials:
            bl = tune(blocks + [t], [len(blocks)], 80); e = err(bl)
            if best is None or e < best[0]: best = (e, bl)
        if best[0] > err(blocks) - 0.002: break
        blocks = tune(best[1], list(range(len(best[1]))), 150); log(f"EQ band {k + 1}: {K.describe({'blocks': [blocks[-1]]})[0]}; error {err(blocks):.3f} dB")
    changed = True   # prune: drop any band the others can cover (simpler fixes are easier to put into a plug-in)
    while changed and len(blocks) > 2:
        changed = False; e0 = err(blocks)
        for i in range(len(blocks) - 1, 0, -1):
            trial = tune(blocks[:i] + blocks[i + 1:], list(range(len(blocks) - 1)), 150)
            if err(trial) <= max(e0 * 1.25, e0 + 0.01, a.eq_tol / 2): log(f"EQ: dropped {K.describe({'blocks': [blocks[i]]})[0]} (error {err(trial):.3f} dB)"); blocks = trial; changed = True; break
    before = {"linear_mag": float(np.sqrt(np.mean(T ** 2)))}; after = {"linear_mag": err(blocks)}
    if a.phase:   # delay + allpasses for the phase difference (allpasses don't change the level)
        lr = Rr["latency_samples"] or 0; lc = (Rc or {}).get("latency_samples") or 0; lat = lr - lc
        # the measured phases leave out each side's whole-sample latency; put it back so the delay block can be fitted
        full = np.radians((rp - cp)[ok]) - 2 * np.pi * f * (round(lr) - round(lc)) / rate
        P = np.unwrap(full) - np.unwrap(np.angle(K.response({"blocks": blocks}, f, rate)))
        def perr(bl): q = P - np.unwrap(np.angle(K.response({"blocks": bl}, f, rate))); q -= 2 * np.pi * round(float(np.median(q)) / (2 * np.pi)); return float(np.degrees(np.sqrt(np.mean(q ** 2))))
        before["phase_deg"] = perr([]); ph = []
        if abs(lat) > 0.05 and lat > 0: ph = [{"type": "delay", "samples": float(lat)}]
        sp = {"samples": {"fit": [max(0.0, lat - 4), lat + 4]}, "freq": {"fit": [20, 20000], "log": True}, "q": {"fit": [0.1, 10], "log": True}}
        def fit_trial(trial, scan):
            keys = [(i, kk) for i, b in enumerate(trial) for kk in ("samples", "freq", "q") if kk in b]
            def put(u):
                t2 = copy.deepcopy(trial)
                for (i, kk), v in zip(keys, u): t2[i][kk] = K.from_unit(sp[kk], v)
                return t2
            u0 = [K.to_unit(sp[kk], min(max(trial[i][kk], sp[kk]["fit"][0]), sp[kk]["fit"][1])) for i, kk in keys]; starts = [u0]
            if scan:   # scan the new allpass over the whole range first, start from the 3 best spots
                nq = 2 if trial[-1]["type"] == "allpass2" else 1
                grid = [[*u0[:-nq], s1] + ([s2] if nq == 2 else []) for s1 in np.linspace(0.05, 0.97, 16) for s2 in ((0.2, 0.45, 0.7) if nq == 2 else (0,))]
                starts = sorted(grid, key=lambda u: perr(put(u)))[:3]
            best = None
            for start in starts:
                u, v = nelder_mead(lambda u: perr(put(u)), start, step=0.1, iters=200)
                if best is None or v < best[1]: best = (put(u), v)
            return best
        if ph: ph = fit_trial(ph, False)[0]
        for k in range(a.allpasses):
            cands = [fit_trial(ph + [{"type": "allpass2", "freq": 2000.0, "q": 0.7}], True), fit_trial(ph + [{"type": "allpass1", "freq": 500.0}], True)]
            best = min(cands, key=lambda c: c[1]); e0 = perr(ph)
            if best[1] < min(e0 - 0.2, 0.9 * e0): ph = best[0]
            else: break
        blocks += ph; after["phase_deg"] = perr(ph); log(f"phase: {before['phase_deg']:.2f} -> {after['phase_deg']:.2f} deg RMS with {K.describe({'blocks': ph})}")
    chain = {"blocks": blocks}
    fc = finish(a, chain, before, after, log, [f"EQ fitted on the {lv} dBFS sweep, {a.eq_lo:g}-{a.eq_hi:g} Hz, {len(blocks) - 1} blocks after the level offset."])
    verify(a, fc, log); shutil.rmtree(wd, ignore_errors=True)

# ------------------------------------------------------------------ fit-harmonics (analytic, phase-aware)
def rel_harmonics(Y, S, lat, sr):
    out = {}
    for g in S["tones"].meta["segments"]:
        a0 = g["start"] + int(round(lat)); y = Y["tones"][a0:a0 + g["n"], 0]
        # Hann-windowed FFT at the exact bins (a plain least-squares fit lets a settling compressor's gain movement leak in)
        w = np.hanning(len(y)); X = np.fft.rfft(y * w) * 2 / np.sum(w); df = sr / len(y)
        a = [X[int(round(k * g["f"] / df))] if k * g["f"] < 0.5 * sr else 0j for k in range(1, 10)]; a1 = a[0]
        if abs(a1) < 1e-12: continue
        u = abs(a1) / a1; out[(g["f"], g["level"])] = dict(amp=abs(a1), rel=[a[k - 1] * u ** k / abs(a1) for k in range(1, 10)])
    return out

def cmd_fit_harmonics(a, log):
    cfg, S, wd = setup(a, ["harmonics"], log); rate = cfg["rate"]
    Yr = render_device(a.ref, "ref", a, S, wd, "ref", log, rate); Rr = metrics(Yr, S, cfg)
    Yc = render_device(a.cand, "cand", a, S, wd, "cand", log, rate) if a.cand else {n: S[n].audio() for n in S}; Rc = metrics(Yc, S, cfg)
    hr = rel_harmonics(Yr, S, Rr["latency_samples"], rate); hc = rel_harmonics(Yc, S, Rc["latency_samples"], rate)
    use_f = [f for f in cfg["freqs"] if a.harm_lo <= f <= a.harm_hi]; ks = [int(v) for v in (a.fit_harmonics or "2,3,4,5,6,7,8,9").split(",")]
    fl = 10 ** (-140 / 20); levels = [l for l in cfg["levels"] if any((f, l) in hr and (f, l) in hc for f in use_f)]
    outlv = [float(np.mean([20 * math.log10(hc[(f, l)]["amp"]) for f in use_f if (f, l) in hc])) for l in levels]
    squeezed = any(b - a_ < 3 for a_, b in zip(outlv, outlv[1:]))
    if a.position == "auto": a.position = "pre" if (squeezed and a.cand) else "post"
    pre = a.position == "pre" and bool(a.cand)
    log(f"candidate output levels for inputs {levels}: {[round(v, 1) for v in outlv]} dBFS -> shaper goes {'BEFORE' if pre else 'after'} the candidate"
        + (" (the candidate squeezes these levels together, so after it the levels can't be told apart)" if pre and squeezed else ""))
    tmpchain = os.path.join(wd, "pre-chain.json"); evals = [0]
    def apply(chain):
        if not pre: return {n: K.process(chain, y, rate) for n, y in Yc.items()}
        json.dump(chain, open(tmpchain, "w")); evals[0] += 1
        return render_device(a.cand + f"|pre:{tmpchain}", "cand", a, S, wd, f"pre{evals[0]}", log, rate)
    def peak_level(Y, lvl, lat):   # what the saturator's level follower sees: the held peak, not the fundamental
        if pre: return lvl + cfg["level_offset_db"]   # before the candidate the shaper sees the pure test tone
        pk = []
        for g in S["tones"].meta["segments"]:
            if g["level"] == lvl and g["f"] in use_f: a0 = g["start"] + int(round(lat)); pk.append(np.max(np.abs(Y["tones"][a0:a0 + g["n"], 0])))
        return 20 * math.log10(max(np.mean(pk), 1e-12))
    coef = {(l, h): 0.0 for l in levels for h in ks}; notes = []; cur = hc
    def table():
        rows = []
        for l in levels:
            row = {"level_dbfs": round(peak_level(Yc, l, Rc["latency_samples"]), 2)}
            for h in ks:
                c = coef[(l, h)]
                if abs(c) >= fl: row[f"h{h}_dbc"] = round(20 * math.log10(abs(c)), 3); row[f"h{h}_sign"] = 1 if c >= 0 else -1
            rows.append(row)
        return rows
    best = None; cfg["fit_harmonics"] = ks; damp = 1.0
    for it in range(14):   # solve, apply in memory, measure, correct. Rows close in level blend, so steps shrink and the best table is kept
        worst = 0.0; left_all = {}
        for l in levels:
            keys = [(f, l) for f in use_f if (f, l) in hr and (f, l) in cur]
            ratio = 1.0 if pre else np.mean([10 ** (peak_level(Yc, l, Rc["latency_samples"]) / 20) / hc[k]["amp"] for k in keys])   # peak / fundamental
            for h in ks:
                pairs = [(cur[k]["rel"][h - 1], abs(hr[k]["rel"][h - 1])) for k in keys if h * k[0] < 0.5 * rate]
                pairs = [(z, m) for z, m in pairs if m > fl or abs(z) > fl]
                if not pairs: continue
                if max(m for _, m in pairs) < 10 ** ((cfg.get("min_dbc", -120) + 5) / 20):   # the reference has nothing here: add nothing
                    coef[(l, h)] = 0.0; continue
                def cost(c): return sum((20 * math.log10(max(abs(z + c), fl)) - 20 * math.log10(max(m, fl))) ** 2 for z, m in pairs)
                big = 1.5 * max(max(m for _, m in pairs), max(abs(z) for z, _ in pairs)); grid = np.concatenate([-np.geomspace(big, 1e-8, 300), [0.0], np.geomspace(1e-8, big, 300)])
                c = float(min(grid, key=cost)); st = max(abs(c) * 0.05, 1e-9)
                for _ in range(50):
                    for cc in (c - st, c + st):
                        if cost(cc) < cost(c): c = cc; break
                    else: st /= 2
                coef[(l, h)] += damp * c * ratio ** (h - 1); worst = max(worst, abs(c)); left_all[(l, h)] = (math.sqrt(cost(c) / len(pairs)), [20 * math.log10(max(m, fl)) for _, m in pairs])
        chain = {"blocks": [{"type": "saturate", "table": table(), "hold_ms": a.hold_ms, "release_ms": 150}]}
        Yp = apply(chain); cur = rel_harmonics(Yp, S, Rc["latency_samples"], rate)
        band = lambda R: dict(R, tones=[t for t in R["tones"] if t["f"] in use_f])   # judge on the frequencies being fitted
        e = loss_parts(band(Rr), band(metrics(Yp, S, cfg)), ["harmonics"], cfg)["harmonics"]
        log(f"harmonic table round {it + 1}: error {e:.2f} dB, biggest correction {20 * math.log10(max(worst, 1e-15)):.1f} dBc")
        if best is None or e < best[0]: best = (e, dict(coef))
        else: damp *= 0.5; coef = dict(best[1])
        if worst < 10 ** (-120 / 20) or damp < 0.05: break
    coef = best[1]
    for (l, h), (left, ms) in left_all.items():
        if left > 3:
            why = (f"the reference's H{h} itself changes {max(ms) - min(ms):.0f} dB across these frequencies at this level" if max(ms) - min(ms) > 6
                   else "the candidate's own harmonic adds with a phase that changes with frequency")
            notes.append(f"{l:g} dBFS H{h}: still {left:.1f} dB RMS off across {use_f} Hz ({why}; one shaper after the plug-in can't follow that, the fix belongs inside the plug-in's shaper, frequency-dependent)")
    rows = table()
    chain = {"blocks": [{"type": "saturate", "table": rows, "hold_ms": a.hold_ms, "release_ms": 150}]}
    Ya = apply(chain); cfg["fit_harmonics"] = ks
    Ra = metrics(Ya, S, cfg); band = lambda R: dict(R, tones=[t for t in R["tones"] if t["f"] in use_f])
    before = {"harmonics (fitted band)": loss_parts(band(Rr), band(Rc), ["harmonics"], cfg)["harmonics"], "harmonics (all tones)": loss_parts(Rr, Rc, ["harmonics"], cfg)["harmonics"]}
    after = {"harmonics (fitted band)": loss_parts(band(Rr), band(Ra), ["harmonics"], cfg)["harmonics"], "harmonics (all tones)": loss_parts(Rr, Ra, ["harmonics"], cfg)["harmonics"]}
    log(f"harmonics error {before} -> {after} dB RMS")
    fc = finish(a, chain, before, after, log, [f"Table from the tone grid at {use_f} Hz (averaged per level), harmonics {ks}. The shaper goes {'BEFORE the candidate (levels = input level)' if pre else 'after the candidate (levels = its output level)'}."] + [f"- {n}" for n in notes[:20]])
    verify(a, fc, log); shutil.rmtree(wd, ignore_errors=True)

# ------------------------------------------------------------------ rank
def cmd_rank(a, log):
    targets = a.targets.split(","); rows = []; refdir = None; cfg = B.default_cfg(a, a.rate or 48000); cfg["with_phase"] = a.phase
    for i, c in enumerate(a.cand):
        base = dict(vars(a)); base.update(cand_set=None, cand_text=None, cand_trim_db=0.0, cand_pre=None, cand_post=None, ref_set=None, ref_text=None, ref_trim_db=0.0, ref_pre=None, ref_post=None)
        ns = argparse.Namespace(**base); ns.cand = c; ns.out = os.path.join(a.out, f"{i + 1:02d}"); ns.ref = refdir or a.ref
        log(f"candidate {i + 1}/{len(a.cand)}: {c}"); J = B.run(ns); refdir = refdir or "dir:" + os.path.join(ns.out, "ref")
        P = loss_parts(J["results"]["ref"]["t1"], J["results"]["cand"]["t1"], [t for t in targets if t != "music"], cfg)
        mu = J["summary"].get("cand_vs_ref_null_db", {}).get("music", {})
        if "music" in targets and mu.get("gain_matched") is not None:
            P["music"] = (max(mu["gain_matched"], -80) + 80) / 4; P["total"] += cfg.get("weights", {}).get("music", 1.0) * P["music"]
        rows.append(dict(candidate=c, folder=ns.out, score=P["total"], parts=P, differences=len(J["differences"]), music_null=mu.get("raw"), music_null_gain_matched=mu.get("gain_matched")))
    rows.sort(key=lambda r: r["score"]); json.dump(rows, open(os.path.join(a.out, "ranking.json"), "w"), indent=1)
    L = [f"# Ranking against `{a.ref}` ({time.strftime('%Y-%m-%d %H:%M')})", "", f"Targets: {', '.join(targets)}. Score = sum of per-target errors (about dB; music = (gain-matched null + 80) / 4); lower is closer.", "",
         "| # | candidate | score | " + " | ".join(targets) + " | differences | music null (gain-matched) |", "|---|---|---|" + "---|" * len(targets) + "---|---|"]
    for i, r in enumerate(rows): L.append(f"| {i + 1} | `{r['candidate']}` | {r['score']:.2f} | " + " | ".join(f"{r['parts'].get(t, float('nan')):.2f}" for t in targets) + f" | {r['differences']} | {r['music_null_gain_matched']} |")
    open(os.path.join(a.out, "RANKING.md"), "w").write("\n".join(L) + "\n"); log("wrote RANKING.md")

def add_args(ap):
    ap.add_argument("--chain", help="fit: chain template JSON with {\"fit\": [lo, hi]} values")
    ap.add_argument("--targets", default="linear,harmonics,thdn,dynamics,music", help="fit/rank: what to match: " + ",".join(TESTS_FOR))
    ap.add_argument("--weights", default="", help="e.g. harmonics=2,music=0.5"); ap.add_argument("--iters", type=int, default=240)
    ap.add_argument("--position", choices=["auto", "post", "pre"], default="auto", help="chain after (post) or before (pre) the candidate; auto = post, except fit-harmonics picks pre when the candidate squeezes levels together")
    ap.add_argument("--phase", action="store_true", help="also match phase (fit-eq: delay + allpasses)")
    ap.add_argument("--bands", type=int, default=8); ap.add_argument("--allpasses", type=int, default=3)
    ap.add_argument("--eq-lo", type=float, default=20); ap.add_argument("--eq-hi", type=float, default=20000); ap.add_argument("--eq-tol", type=float, default=0.05)
    ap.add_argument("--fit-harmonics", help="harmonics to use, e.g. 8,9 (default 2..9)")
    ap.add_argument("--harm-lo", type=float, default=100); ap.add_argument("--harm-hi", type=float, default=1000); ap.add_argument("--hold-ms", type=float, default=60)
    ap.add_argument("--export-signalflow", action="store_true", help="also write signal_flow.json for Plugin UI Maker")
    ap.add_argument("--no-verify", action="store_true", help="skip the full before/after bench runs")
