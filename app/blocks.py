"""Correction chains for AIM Benchmark 0.3.0: the generic EQ / phase / delay / saturator / compressor / gate blocks.

A chain is JSON:  {"blocks": [ {"type": "bell", "freq": 120, "gain_db": 1.5, "q": 0.9}, {"type": "comp", ...}, ... ]}
Any number can instead be a fit range: {"fit": [lo, hi], "start": x, "log": true}  (used by `bench.py fit`).
The audio is processed by blocks/BenchBlocks.h (the same C++ a plug-in can include), through bin/libbenchblocks.dylib.

Block types and fields (defaults in brackets):
  gain        db [0]
  delay       samples [0] or ms                       fractional (Lagrange)
  polarity    left [1] right [1]
  bell lowshelf highshelf notch bandpass   freq gain_db [0] q [0.707]
  highpass lowpass                         freq order [2] (1..8 Butterworth) q [0.707, used when order 2]
  allpass1    freq             allpass2  freq q
  saturate    drive_db [0] ref_dbfs [-1] mix [1] out_db [0]  h2_dbc..h9_dbc (null = none) h2_sign..h9_sign [+1]
              or "table": [{"level_dbfs": -18, "h3_dbc": -45, ...}, ...]  -> level-tracking (each level its own harmonics)
              hold_ms [60] release_ms [150]
  tanh        drive_db [0] bias [0] mix [1] out_db [0]
  comp        threshold_db [-18] ratio [4] knee_db [6] attack_ms [10] release_ms [150] makeup_db [0] mix [1]
              detector "peak"|"rms" [peak] rms_ms [10] link [1] sc_hp_hz [0]
  gate        threshold_db [-40] range_db [80] attack_ms [0.5] hold_ms [20] release_ms [100] hysteresis_db [3]
              ratio [1000 = gate; 2-4 = expander] detect_ms [1] sc_hp_hz [0] sc_lp_hz [0] link [1]
  fir         taps [..] or file (.npy / .txt)          applied with an FFT in the bench
"""
import ctypes, json, math, os, copy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
_LIB = None
FILTER_KIND = dict(bell=0, lowshelf=1, highshelf=2, highpass=3, lowpass=4, notch=5, allpass2=6, bandpass=7, allpass1=8)

def lib():
    global _LIB
    if _LIB is None:
        p = os.path.join(HERE, "bin", "benchblocks.dll" if os.name == "nt" else "libbenchblocks.dylib")
        if not os.path.exists(p): os.system(f'"{HERE}/blocks/build.sh"')
        _LIB = ctypes.CDLL(p)
        D = ctypes.POINTER(ctypes.c_double); I = ctypes.POINTER(ctypes.c_int)
        _LIB.bb_process.argtypes = [ctypes.c_int, I, D, D, ctypes.c_int, ctypes.c_double, ctypes.c_int, D, D]; _LIB.bb_process.restype = ctypes.c_int
    return _LIB

def load(path_or_dict):
    if isinstance(path_or_dict, dict): return copy.deepcopy(path_or_dict)
    return json.load(open(path_or_dict))

# ------------------------------------------------------------------ fit ranges
def free_params(chain):
    """List of (path, spec) for every {"fit": ...} value; path = ("blocks", i, field) or ("plugin_params", name)."""
    out = []
    for i, b in enumerate(chain.get("blocks", [])):
        for k, v in b.items():
            if isinstance(v, dict) and "fit" in v: out.append((("blocks", i, k), v))
        for j, row in enumerate(b.get("table", []) or []):
            for k, v in row.items():
                if isinstance(v, dict) and "fit" in v: out.append((("blocks", i, "table", j, k), v))
    for name, v in (chain.get("plugin_params") or {}).items():
        if isinstance(v, dict) and "fit" in v: out.append((("plugin_params", name), v))
    return out

def to_unit(spec, v):
    lo, hi = spec["fit"]
    if spec.get("log"): return (math.log(v) - math.log(lo)) / (math.log(hi) - math.log(lo))
    return (v - lo) / (hi - lo)

def from_unit(spec, u):
    lo, hi = spec["fit"]; u = min(1.0, max(0.0, u))
    if spec.get("log"): return math.exp(math.log(lo) + u * (math.log(hi) - math.log(lo)))
    return lo + u * (hi - lo)

def start_value(spec):
    lo, hi = spec["fit"]
    if "start" in spec: return spec["start"]
    return math.sqrt(lo * hi) if spec.get("log") else 0.5 * (lo + hi)

def with_values(chain, frees, values):
    c = copy.deepcopy(chain)
    for (path, _), v in zip(frees, values):
        node = c
        for key in path[:-1]: node = node[key]
        node[path[-1]] = float(v)
    return c

def resolved(chain):
    """Replace any remaining fit ranges with their start value."""
    fr = free_params(chain); return with_values(chain, fr, [start_value(s) for _, s in fr])

# ------------------------------------------------------------------ chain -> C arrays
def _num(b, k, d=0.0):
    v = b.get(k, d)
    if isinstance(v, dict): v = start_value(v)
    return d if v is None else float(v)

def _harm_coefs(row):
    c = []
    for k in range(2, 10):
        v = row.get(f"h{k}_dbc")
        if isinstance(v, dict): v = start_value(v)
        if v is None: c.append(0.0); continue
        s = row.get(f"h{k}_sign", 1)
        if isinstance(s, dict): s = start_value(s)
        c.append((1 if s >= 0 else -1) * 10 ** (float(v) / 20))
    return c

def compile_chain(chain, sr):
    """Returns (segments): list of ("c", types, params, extra) or ("fir", taps)."""
    segs = []; types, params, extra = [], [], []
    def flush():
        nonlocal types, params, extra
        if types: segs.append(("c", types, params, extra))
        types, params, extra = [], [], []
    for b in chain.get("blocks", []):
        t = b["type"]; p = [0.0] * 16
        if t == "gain": types.append(0); p[0] = _num(b, "db", 0)
        elif t == "delay": types.append(1); p[0] = _num(b, "samples", _num(b, "ms", 0) * sr / 1000)
        elif t == "polarity": types.append(2); p[0] = _num(b, "left", 1); p[1] = _num(b, "right", 1)
        elif t in FILTER_KIND:
            types.append(3); p[0] = FILTER_KIND[t]; p[1] = _num(b, "freq", 1000); p[2] = _num(b, "gain_db", 0); p[3] = _num(b, "q", 0.7071); p[4] = _num(b, "order", 2)
        elif t == "saturate":
            types.append(4); p[0] = _num(b, "drive_db", 0); p[1] = _num(b, "ref_dbfs", -1); p[2] = _num(b, "mix", 1); p[3] = _num(b, "out_db", 0)
            p[5] = _num(b, "hold_ms", 60); p[6] = _num(b, "release_ms", 150); p[7] = len(extra)
            if b.get("table"):
                rows = sorted(b["table"], key=lambda r: _num(r, "level_dbfs", 0)); p[4] = 1; p[8] = len(rows)
                for r in rows: extra += [_num(r, "level_dbfs", 0)] + _harm_coefs(r)
            else: extra += _harm_coefs(b)
        elif t == "tanh": types.append(5); p[:4] = [_num(b, "drive_db", 0), _num(b, "bias", 0), _num(b, "mix", 1), _num(b, "out_db", 0)]
        elif t == "comp":
            types.append(6); p[:11] = [_num(b, "threshold_db", -18), _num(b, "ratio", 4), _num(b, "knee_db", 6), _num(b, "attack_ms", 10), _num(b, "release_ms", 150),
                                       _num(b, "makeup_db", 0), _num(b, "mix", 1), 1.0 if b.get("detector", "peak") == "rms" else 0.0, _num(b, "rms_ms", 10),
                                       _num(b, "link", 1), _num(b, "sc_hp_hz", 0)]
        elif t == "gate":
            types.append(7); p[:11] = [_num(b, "threshold_db", -40), _num(b, "range_db", 80), _num(b, "attack_ms", 0.5), _num(b, "hold_ms", 20), _num(b, "release_ms", 100),
                                       _num(b, "hysteresis_db", 3), _num(b, "ratio", 1000), _num(b, "detect_ms", 1), _num(b, "sc_hp_hz", 0), _num(b, "sc_lp_hz", 0), _num(b, "link", 1)]
        elif t == "fir":
            taps = b.get("taps")
            if taps is None:
                f = b["file"]; taps = np.load(f) if f.endswith(".npy") else np.loadtxt(f)
            flush(); segs.append(("fir", np.asarray(taps, float))); continue
        else: raise ValueError(f"unknown block type {t}")
        params += p
    flush(); return segs

def process(chain, x, sr):
    """x: (n, 2) float array -> processed copy."""
    y = np.ascontiguousarray(np.asarray(x, np.float64).copy())
    if y.ndim == 1: y = np.stack([y, y], 1)
    L = np.ascontiguousarray(y[:, 0]); R = np.ascontiguousarray(y[:, 1])
    for seg in compile_chain(chain, sr):
        if seg[0] == "fir":
            h = seg[1]; n = len(L); N = 1 << int(math.ceil(math.log2(n + len(h))))
            H = np.fft.rfft(h, N); L = np.ascontiguousarray(np.fft.irfft(np.fft.rfft(L, N) * H, N)[:n]); R = np.ascontiguousarray(np.fft.irfft(np.fft.rfft(R, N) * H, N)[:n])
            continue
        _, types, params, extra = seg; D = ctypes.c_double
        T = (ctypes.c_int * len(types))(*types); P = (D * len(params))(*params); E = (D * max(1, len(extra)))(*(extra or [0.0]))
        rc = lib().bb_process(len(types), T, P, E, len(extra), float(sr), len(L), L.ctypes.data_as(ctypes.POINTER(D)), R.ctypes.data_as(ctypes.POINTER(D)))
        if rc: raise RuntimeError(f"bb_process error {rc}")
    return np.stack([L, R], 1)

# ------------------------------------------------------------------ analytic response of the linear blocks (for fast EQ fits)
def _biquads(b, sr):
    """RBJ coefficients, matching BenchBlocks.h (list of (b0,b1,b2,a0,a1,a2))."""
    t = b["type"]; f = min(max(_num(b, "freq", 1000), 1.0), 0.49 * sr); g = _num(b, "gain_db", 0); q = _num(b, "q", 0.7071)
    w = 2 * math.pi * f / sr; cw, sw = math.cos(w), math.sin(w); A = 10 ** (g / 40)
    def rbj(kind, Q):
        al = sw / (2 * Q)
        if kind == "bell": return (1 + al * A, -2 * cw, 1 - al * A, 1 + al / A, -2 * cw, 1 - al / A)
        if kind in ("lowshelf", "highshelf"):
            s = 2 * math.sqrt(A) * al
            if kind == "lowshelf": return (A * ((A + 1) - (A - 1) * cw + s), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - s), (A + 1) + (A - 1) * cw + s, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - s)
            return (A * ((A + 1) + (A - 1) * cw + s), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - s), (A + 1) - (A - 1) * cw + s, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - s)
        if kind == "highpass": return ((1 + cw) / 2, -(1 + cw), (1 + cw) / 2, 1 + al, -2 * cw, 1 - al)
        if kind == "lowpass": return ((1 - cw) / 2, 1 - cw, (1 - cw) / 2, 1 + al, -2 * cw, 1 - al)
        if kind == "notch": return (1, -2 * cw, 1, 1 + al, -2 * cw, 1 - al)
        if kind == "allpass2": return (1 - al, -2 * cw, 1 + al, 1 + al, -2 * cw, 1 - al)
        if kind == "bandpass": return (al, 0, -al, 1 + al, -2 * cw, 1 - al)
    k = math.tan(math.pi * f / sr)
    if t == "allpass1": c = (k - 1) / (k + 1); return [(c, 1, 0, 1, c, 0)]
    if t in ("highpass", "lowpass"):
        n = int(_num(b, "order", 2)); n = min(max(n, 1), 8); out = []
        if n % 2: out.append((1, -1, 0, 1 + k, k - 1, 0) if t == "highpass" else (k, k, 0, 1 + k, k - 1, 0))
        for j in range(n // 2):
            th = math.pi * (2 * j + 1) / (2 * n) if n % 2 == 0 else math.pi * (j + 1) / n
            out.append(rbj(t, q if n == 2 else 1 / (2 * math.cos(th))))
        return out
    return [rbj(t, q)]

def response(chain, freqs, sr):
    """Complex response of the linear blocks (gain, delay, polarity, filters, fir) at freqs. Nonlinear blocks are skipped."""
    z = np.exp(-1j * 2 * np.pi * np.asarray(freqs) / sr); H = np.ones(len(freqs), complex)
    for b in chain.get("blocks", []):
        t = b["type"]
        if t == "gain": H *= 10 ** (_num(b, "db", 0) / 20)
        elif t == "delay":   # same split as BenchBlocks.h: whole samples + a Thiran allpass for the rest
            d = max(_num(b, "samples", _num(b, "ms", 0) * sr / 1000), 0.0); whole = 0 if d < 0.5 else int(math.floor(d - 0.5)); D = d - whole; a = (1 - D) / (1 + D)
            H *= z ** whole * (a + z) / (1 + a * z)
        elif t == "polarity": H *= -1 if _num(b, "left", 1) else 1
        elif t in FILTER_KIND:
            for (b0, b1, b2, a0, a1, a2) in _biquads(b, sr): H *= (b0 + b1 * z + b2 * z * z) / (a0 + a1 * z + a2 * z * z)
        elif t == "fir":
            taps = np.asarray(b.get("taps") if b.get("taps") is not None else np.load(b["file"]), float); H *= np.polyval(taps[::-1], z)
    return H

def describe(chain):
    """Plain-words list of what a (resolved) chain does."""
    out = []
    for b in chain.get("blocks", []):
        t = b["type"]; n = lambda k, d=0: _num(b, k, d)
        if t in ("bell", "lowshelf", "highshelf"): out.append(f"{t} {n('freq', 1000):.1f} Hz, {n('gain_db'):+.2f} dB, Q {n('q', 0.7071):.2f}")
        elif t in ("highpass", "lowpass"): out.append(f"{t} {n('freq', 1000):.1f} Hz, order {int(n('order', 2))}" + (f", Q {n('q', .7071):.2f}" if int(n('order', 2)) == 2 else ""))
        elif t in ("allpass1", "allpass2", "notch", "bandpass"): out.append(f"{t} {n('freq', 1000):.1f} Hz" + (f", Q {n('q', .7071):.2f}" if t != "allpass1" else ""))
        elif t == "gain": out.append(f"gain {n('db'):+.2f} dB")
        elif t == "delay": out.append(f"delay {n('samples', n('ms') * 48):.3f} samples")
        elif t == "polarity": out.append("polarity flip")
        elif t == "saturate":
            if b.get("table"):
                for r in b["table"]: out.append(f"saturate @ {_num(r, 'level_dbfs', 0):.0f} dBFS: " + ", ".join(f"H{k} {_num(r, f'h{k}_dbc', -999):.1f} dBc{'(-)' if _num(r, f'h{k}_sign', 1) < 0 else ''}" for k in range(2, 10) if r.get(f"h{k}_dbc") is not None))
            else: out.append(f"saturate (static, at {n('ref_dbfs', -1):.0f} dBFS): " + ", ".join(f"H{k} {n(f'h{k}_dbc'):.1f} dBc" for k in range(2, 10) if b.get(f"h{k}_dbc") is not None))
        elif t == "tanh": out.append(f"tanh drive {n('drive_db'):.2f} dB, bias {n('bias'):.3f}, mix {n('mix', 1):.2f}")
        elif t == "comp": out.append(f"comp threshold {n('threshold_db', -18):.1f} dB, ratio {n('ratio', 4):.2f}, knee {n('knee_db', 6):.1f} dB, attack {n('attack_ms', 10):.2f} ms, release {n('release_ms', 150):.1f} ms, makeup {n('makeup_db'):+.2f} dB, {b.get('detector', 'peak')}, link {n('link', 1):.2f}, sc HP {n('sc_hp_hz'):.0f} Hz")
        elif t == "gate": out.append(f"gate threshold {n('threshold_db', -40):.1f} dB, range {n('range_db', 80):.1f} dB, attack {n('attack_ms', .5):.2f} ms, hold {n('hold_ms', 20):.1f} ms, release {n('release_ms', 100):.1f} ms, hysteresis {n('hysteresis_db', 3):.1f} dB, ratio {n('ratio', 1000):.1f}")
        elif t == "fir": out.append(f"FIR {len(b.get('taps') or [])} taps")
    return out

def cpp_snippet(chain, name="fittedChain"):
    """C++ that builds the same blocks with BenchBlocks.h (paste into a plug-in as a starting point)."""
    L = ["// Generated by AIM Benchmark 0.3.0. Needs BenchBlocks.h. Call prepare(sr) once, then process(L, R, n).", "#include \"BenchBlocks.h\"",
         f"struct {name}", "{"]
    members, prep, proc, init = [], [], [], []
    for i, b in enumerate(chain.get("blocks", [])):
        t = b["type"]; n = lambda k, d=0: _num(b, k, d); v = f"b{i}"
        if t in FILTER_KIND:
            kind = {"bell": "Bell", "lowshelf": "LowShelf", "highshelf": "HighShelf", "highpass": "HighPass", "lowpass": "LowPass", "notch": "Notch", "allpass2": "AllPass2", "bandpass": "BandPass", "allpass1": "AllPass1"}[t]
            members.append(f"    benchblocks::Filter {v};"); init.append(f"        {v}.kind = benchblocks::FilterKind::{kind}; {v}.freq = {n('freq', 1000)!r}; {v}.gainDb = {n('gain_db')!r}; {v}.q = {n('q', .7071)!r}; {v}.order = {int(n('order', 2))};")
        elif t == "gain": members.append(f"    benchblocks::Gain {v};"); init.append(f"        {v}.db = {n('db')!r};")
        elif t == "delay": members.append(f"    benchblocks::Delay {v};"); init.append(f"        {v}.samples = {n('samples', n('ms') * 48)!r};  // samples at the fitted rate")
        elif t == "polarity": members.append(f"    benchblocks::Polarity {v};")
        elif t == "tanh": members.append(f"    benchblocks::Tanh {v};"); init.append(f"        {v}.driveDb = {n('drive_db')!r}; {v}.bias = {n('bias')!r}; {v}.mix = {n('mix', 1)!r}; {v}.outDb = {n('out_db')!r};")
        elif t == "comp":
            members.append(f"    benchblocks::Comp {v};")
            init.append(f"        {v}.thresholdDb = {n('threshold_db', -18)!r}; {v}.ratio = {n('ratio', 4)!r}; {v}.kneeDb = {n('knee_db', 6)!r}; {v}.attackMs = {n('attack_ms', 10)!r}; {v}.releaseMs = {n('release_ms', 150)!r};")
            init.append(f"        {v}.makeupDb = {n('makeup_db')!r}; {v}.mix = {n('mix', 1)!r}; {v}.rms = {str(b.get('detector', 'peak') == 'rms').lower()}; {v}.rmsMs = {n('rms_ms', 10)!r}; {v}.link = {n('link', 1)!r}; {v}.scHpHz = {n('sc_hp_hz')!r};")
        elif t == "gate":
            members.append(f"    benchblocks::Gate {v};")
            init.append(f"        {v}.thresholdDb = {n('threshold_db', -40)!r}; {v}.rangeDb = {n('range_db', 80)!r}; {v}.attackMs = {n('attack_ms', .5)!r}; {v}.holdMs = {n('hold_ms', 20)!r}; {v}.releaseMs = {n('release_ms', 100)!r};")
            init.append(f"        {v}.hysteresisDb = {n('hysteresis_db', 3)!r}; {v}.ratio = {n('ratio', 1000)!r}; {v}.detectMs = {n('detect_ms', 1)!r}; {v}.scHpHz = {n('sc_hp_hz')!r}; {v}.scLpHz = {n('sc_lp_hz')!r}; {v}.link = {n('link', 1)!r};")
        elif t == "saturate":
            members.append(f"    benchblocks::Saturate {v};")
            init.append(f"        {v}.driveDb = {n('drive_db')!r}; {v}.refDbfs = {n('ref_dbfs', -1)!r}; {v}.mix = {n('mix', 1)!r}; {v}.outDb = {n('out_db')!r}; {v}.holdMs = {n('hold_ms', 60)!r}; {v}.releaseMs = {n('release_ms', 150)!r};")
            if b.get("table"):
                init.append(f"        {v}.tracking = true;")
                for r in sorted(b["table"], key=lambda r: _num(r, "level_dbfs", 0)):
                    init.append(f"        {v}.tableLevels.push_back ({_num(r, 'level_dbfs', 0)!r}); {v}.table.push_back ({{ 0, 0, " + ", ".join(repr(c) for c in _harm_coefs(r)) + " });")
            else:
                init.append(f"        {v}.coef = {{ 0, 0, " + ", ".join(repr(c) for c in _harm_coefs(b)) + " };")
        elif t == "fir":
            members.append(f"    benchblocks::Fir {v};"); init.append(f"        {v}.taps = {{ " + ", ".join(f"{c:.10g}" for c in (b.get('taps') or [])) + " };")
        prep.append(f"        {v}.prepare (sr);"); proc.append(f"        {v}.process (L, R, n);")
    L += members + [f"    {name}()", "    {"] + init + ["    }", "    void prepare (double sr)", "    {"] + prep + ["    }", "    void process (double* L, double* R, int n)", "    {"] + proc + ["    }", "};"]
    return "\n".join(L) + "\n"
