#!/usr/bin/env python3
"""AIM Benchmark 0.14.4 - a scriptable, PluginDoctor-style test suite for agents (no GUI).

Runs the same tests on a REFERENCE and a CANDIDATE (each one a plug-in, outboard hardware through BusCapture, a command,
a folder of earlier renders, or a built-in test device) and writes one JSON file, PNG overlay plots, report.html and a short summary.
Nothing is hidden behind one music null: every number is compared and every gap over the threshold is listed.

  bench.py run  --ref <device> [--cand <device>] --out <folder> [options]
  bench.py selftest --out <folder>
  bench.py doctor <device> --out <folder> [options]                             (0.12.0: standalone Plugin Doctor open-state, module-toggle & input-trim audit)
  bench.py aliasing <device> --out <folder> [options]                           (0.12.5: anti-aliasing, Oversampling + ALIAS SHIFT & latency parity audit)
  bench.py limiter-stress --cand <label|device|...> --out <folder> [options]    (0.12.0: multi-candidate limiter saturation / IMD / true-peak stress bench)
  bench.py ui-resize [--source <src>] [--pictures <glob>] --out <dir>            (0.11.0: vector/aspect resize check)
  bench.py ui-popups [--source <src>] [--pictures <glob>] --out <dir>            (0.11.0: popup anchoring & LookAndFeel check)
  bench.py eq-filter-behavior [--source <src>] [--bundle <vst3>] --out <dir>     (0.11.0: Low/High Cut Q-bend & slope check)
  bench.py ui-brand-hygiene [--source <src>] [--pictures <glob>] --out <dir>     (0.11.0: brand leak & icon approval check)
  bench.py ui-spectrum [--source <src>] [--pictures <glob>] --out <dir>          (0.11.0: smooth Pro-Q 3 spectrum check)
  bench.py ui-waveform [--source <src>] [--pictures <glob>] --out <dir>          (0.11.0/0.13.2: crisp kick waveform & smooth scrolling scope check)
  bench.py ui-presets-standard [--source <src>] --out <dir>                       (0.11.0/0.12.0: MBS preset bar + Save UX + section presets)
  bench.py ui-chrome-standard [--source <src>] --out <dir>                        (0.11.0: gear, version, hover help, 50% GUI size check)
  bench.py ui-value-formatting [--source <src>] [--pictures <glob>] [--bundle <vst3>] --out <dir>  (0.12.1: 3-digit + unit + +dB + LUFS formatting)
  bench.py ui-section-consistency [--source <src>] [--pictures <glob>] --out <dir>                 (0.12.1: enforce existing MOVE/section UI standard)
  bench.py ui-text-alignment [--source <src>] [--pictures <glob>] --out <dir>                      (0.12.1: reject off-center or edge-colliding pill labels)
  bench.py ui-control-readouts [--source <src>] [--pictures <glob>] [--layout <json>] --out <dir>  (0.12.2: require live moving numbers on knobs/sliders)
  bench.py ref-parity --ref-pictures <glob> [--our-pictures <glob>] [--inventory <json>] --out <dir> (0.12.3: populated-state reference feature parity check)
  bench.py layout [--layout <json>] [--picture <png>] --out <dir>   (0.10.0: reference-free UI geometry & spacing audit)
  bench.py states --spec <states.json> --out <dir>                  (0.10.0: live control-state & meter motion verifier)
  bench.py sweep  --ref <dev> --cand <dev> --param "Name=..." --out <dir>  (0.10.0: multi-point parameter throw sweep)
  bench.py mod    --ref <dev> [--cand <dev>] --out <dir>            (0.10.0: LFO rate/BPM/depth/shape & envelope follower)
  bench.py export-signalflow --chain <fitted.json> --out <sf.json>  (0.10.0: bridge fitted chain into Plugin UI Maker)
  bench.py ab-player --track "Title=wav" ... --out <ab_player.html>  (0.12.6: interactive offline Web Audio A/B match listener)
  bench.py perceptual [--ref <wav>] --cand <wav> --out <dir> [--mode fixed|warp|joins] [--cuts <file|csv>] (0.13.1: 24-Bark perceptual, warp-tracking & edit-join click/dip audit)
  bench.py mcp                                                       (0.13.0: stdio MCP server for Claude, Codex, Antigravity)
  bench.py report-html --dir <run-dir>                              (0.10.0/0.12.6: offline A/B match player + KPI + plot HTML report)
  bench.py vectorize|shape|light|look|parts ...   (0.5.0: picture tools; see look/*.py)
  bench.py code <our source> [--area A|--def X|--callers X]   (0.7.0: where in our code, Graphify)
  bench.py rea <rea command ...>                     (0.7.0: REA, bundled; uses AIM's Ghidra)
  bench.py review --ref <png> --cand <png> --out <dir>         (0.7.0: Picture Review measured on this Mac)
  bench.py bpb|pack|unpack --model <checkpoint> ...   (0.8.0: bits per byte, model-driven lossless compression)
  bench.py models cases|run|chart ...                (0.8.0: model versions, % right vs seconds per question)
  bench.py gate run|verify|asks|new ...             (0.9.0-0.11.0: install gate + compressor/eq base-level profiles)
  bench.py job <job.json>                            (0.7.0: run a check file, write a short result)
  bench.py validate <plug-in> --out <dir>          (0.6.0: pluginval (bundled) + auval, no GUI tests)
  bench.py deep <binary or bundle> --out <dir>     (0.6.0: Ghidra read of the code, bundled Java + Ghidra; study runs it itself)
  bench.py decode <binary or bundle> --out <dir> [--query X|--function X|--string X|--raw ...] (0.14.0: fast Rust binary decode/decompile via Zword)
  bench.py scope --out <dir> [--wav W] [--ref R] [--cand C] [--sidechain S] [--zoom 1/4]   (0.14.1: real-audio & sidechain bipolar oscilloscope)
  bench.py bounce-match materials|capture|compare --out <dir> [options]                    (0.14.2: 5-point real-audio bounce pack & transient/tonal sweep)
  bench.py study --ref <device> --cand <device> --out <study folder> [--label "what changed"]   (0.4.0)

Devices:
  plugin:<path.vst3|.component>      offline, through BenchHost (fresh instance per test). Add --ref-text Name=Text,
                                      --ref-set Name=0..1, --ref-trim-db x (a gain applied after the plug-in).
  hw:<outs>:<ins>[:<device name>]     outboard gear through BusCapture, e.g. hw:3,4:3,4 (L = first output/input).
  cmd:<command with {in} {out}>       any program that turns a stereo WAV into a stereo WAV (e.g. a Python model).
  dir:<folder>                        renders made earlier by the bench (<test>_t1.wav, <test>_t2.wav).
  builtin:identity | builtin:gain:<dB> | builtin:delay:<samples> | builtin:tanh:<drive> | builtin:xtalk:<dB>
                                      | builtin:noise:<dBFS> | builtin:hp:<Hz>   (for self-tests)
See README.md for the tests and every number in the JSON.
"""
import argparse, json, math, os, shlex, struct, subprocess, sys, time, glob, shutil, socket, atexit
import numpy as np
import bench_lock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plots as P
import blocks as K

VERSION = "0.14.4"
BENCHHOST = os.path.join(HERE, "bin", "BenchHost.exe" if os.name == "nt" else "BenchHost")
BUSCAPTURE = os.path.join(HERE, "bin", "BusCapture")
HW_DEVICE = "Universal Audio Thunderbolt"
HW_LOCK_DIRS = [os.path.abspath(path) for path in os.environ.get("AIM_HARDWARE_LOCK_DIRS", "").split(os.pathsep) if path]
QUEUE_DIR = os.path.expanduser("~/Library/Application Support/Measure Bench")   # shared with Measure Bench 0.1.1-0.2.0 on purpose: one hardware line for every version

MARKER = ".measure-bench"

# ------------------------------------------------------------------ sharing between agents (0.1.1)
class HardwareQueue:
    """One audio interface = one capture at a time. Every bench run that uses hardware waits here in turn (first come,
    first served by the OS lock). Plug-in-only runs never touch it. The lock is held from the preflight to the last
    capture, so another run can't change the hardware in the middle of a set."""
    def __init__(s, log, out, max_wait_min):
        os.makedirs(QUEUE_DIR, exist_ok=True); s.path = os.path.join(QUEUE_DIR, "hardware.lock"); s.log, s.out, s.max = log, out, max_wait_min; s.f = None
    def holder(s):
        try: return open(s.path).read().strip() or "another bench run"
        except OSError: return "another bench run"
    def acquire(s):
        # a ticket per waiting run; the oldest live ticket goes next (first come, first served)
        qd = os.path.join(QUEUE_DIR, "line"); os.makedirs(qd, exist_ok=True)
        s.ticket = os.path.join(qd, f"{time.time_ns()}-{os.getpid()}"); open(s.ticket, "w").write(s.out)
        s.f = open(s.path, "a+"); t0 = time.time(); said = 0
        while True:
            live = []
            for t in sorted(os.listdir(qd)):
                try: pid = int(t.split("-")[1])
                except (IndexError, ValueError): continue
                if bench_lock.process_alive(pid): live.append(t)
                else:
                    try: os.remove(os.path.join(qd, t))
                    except OSError: pass
            if live and live[0] == os.path.basename(s.ticket):
                try: bench_lock.flock(s.f, bench_lock.LOCK_EX | bench_lock.LOCK_NB); break
                except BlockingIOError: pass
            if time.time() - said > 60:
                pos = live.index(os.path.basename(s.ticket)) if os.path.basename(s.ticket) in live else "?"
                s.log(f"waiting for the audio interface (in use by: {s.holder()}); {pos} run(s) ahead; waited {int(time.time() - t0)} s"); said = time.time()
            if time.time() - t0 > s.max * 60:
                os.remove(s.ticket); raise SystemExit(f"gave up after {s.max} min waiting for the audio interface ({s.holder()})")
            time.sleep(1)
        s.f.seek(0); s.f.truncate(); s.f.write(f"pid {os.getpid()} since {time.strftime('%H:%M:%S')} -> {s.out}"); s.f.flush()
        s.log(f"audio interface is ours (waited {int(time.time() - t0)} s)")
    def release(s):
        if s.f:
            s.f.seek(0); s.f.truncate(); s.f.flush(); bench_lock.flock(s.f, bench_lock.LOCK_UN); s.f.close(); s.f = None
            try: os.remove(s.ticket)
            except OSError: pass

_SLOT = []
def take_slot(log, n, max_wait_min):
    """At most n bench processes work at once on this Mac (default 6). Number n+1 waits for a free slot, then starts.
    A process keeps its one slot until it ends (fit/rank runs their before/after benches inside the same slot)."""
    if _SLOT: return _SLOT[0]
    os.makedirs(QUEUE_DIR, exist_ok=True); t0 = time.time(); said = 0
    while True:
        for i in range(n):
            f = open(os.path.join(QUEUE_DIR, f"slot-{i}.lock"), "a+")
            try: bench_lock.flock(f, bench_lock.LOCK_EX | bench_lock.LOCK_NB); log(f"bench slot {i + 1} of {n} (waited {int(time.time() - t0)} s)"); _SLOT.append(f); return f
            except BlockingIOError: f.close()
        if time.time() - said > 60: log(f"all {n} bench slots busy; waiting (waited {int(time.time() - t0)} s)"); said = time.time()
        if time.time() - t0 > max_wait_min * 60: raise SystemExit(f"gave up after {max_wait_min} min waiting for a bench slot")
        time.sleep(2)

def claim_out(out):
    """Two runs must not write into the same --out folder. Refuse the second one (a stale claim from a dead process
    on this Mac is cleared)."""
    p = os.path.join(out, ".bench-running"); me = f"{socket.gethostname()} {os.getpid()}"
    for _ in range(2):
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, f"{me} {time.strftime('%Y-%m-%d %H:%M:%S')}".encode()); os.close(fd); break
        except FileExistsError:
            host, pid, *_ = (open(p).read().split() + ["", "0"])[:3]
            alive = True
            if host == socket.gethostname():
                alive = pid.isdecimal() and bench_lock.process_alive(int(pid))
            if alive: raise SystemExit(f"another bench run is writing to {out} ({host} pid {pid}); use another --out")
            os.remove(p)
    atexit.register(lambda: os.path.exists(p) and open(p).read().startswith(me) and os.remove(p))
    open(os.path.join(out, MARKER), "w").write(f"AIM Benchmark {VERSION} run folder\n")

# ------------------------------------------------------------------ WAV in / out
def read_wav(p):
    b = open(p, "rb").read(); i = 12; tag = ch = sr = bits = None; data = None
    while i + 8 <= len(b):
        cid = b[i:i + 4]; n = struct.unpack("<I", b[i + 4:i + 8])[0]; body = b[i + 8:i + 8 + n]
        if cid == b"fmt ":
            tag, ch, sr, _, _, bits = struct.unpack("<HHIIHH", body[:16])
            if tag == 0xFFFE and len(body) >= 26: tag = struct.unpack("<H", body[24:26])[0]
        if cid == b"data": data = body
        i += 8 + n + (n & 1)
    if tag == 3 and bits == 32: v = np.frombuffer(data, "<f4").astype(np.float64)
    elif tag == 3 and bits == 64: v = np.frombuffer(data, "<f8")
    elif bits == 16: v = np.frombuffer(data, "<i2") / 32768.0
    elif bits == 24:
        a = np.frombuffer(data, np.uint8).reshape(-1, 3).astype(np.int32); v = a[:, 0] | (a[:, 1] << 8) | (a[:, 2] << 16)
        v = np.where(v >= 1 << 23, v - (1 << 24), v) / 2.0 ** 23
    elif bits == 32: v = np.frombuffer(data, "<i4") / 2.0 ** 31
    else: raise ValueError(f"unsupported wav {p}")
    return v.reshape(-1, ch), sr

def write_wav(p, x, sr):
    x = np.asarray(x, "<f4");  x = x.reshape(len(x), -1); d = x.tobytes(); ch = x.shape[1]
    with open(p, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(d)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 3, ch, sr, sr * ch * 4, ch * 4, 32)
                + b"data" + struct.pack("<I", len(d)) + d)

db = lambda v: 20 * np.log10(np.maximum(np.abs(v), 1e-15))
pdb = lambda v: 10 * np.log10(np.maximum(v, 1e-30))
def r1(v, n=2): return None if v is None or not np.isfinite(v) else round(float(v), n)

# ------------------------------------------------------------------ stimuli
class Stim:
    def __init__(s, name, sr): s.name, s.sr, s.parts, s.meta = name, sr, [], {}
    def add(s, L, R=None):  # append stereo audio
        R = L if R is None else R; s.parts.append(np.stack([L, R], 1))
    def silence(s, sec): s.add(np.zeros(int(round(sec * s.sr))))
    @property
    def pos(s): return sum(len(p) for p in s.parts)
    def audio(s): return np.concatenate(s.parts) if s.parts else np.zeros((0, 2))

def sweep_wave(sr, T=10.0, f1=10.0, f2=None):
    f2 = f2 or min(22000.0, 0.47 * sr); n = np.arange(int(T * sr)); L = T / math.log(f2 / f1)
    x = np.sin(2 * np.pi * f1 * L * (np.exp(n / sr / L) - 1))
    w = np.ones(len(x)); k = int(0.05 * sr); w[:k] = np.sin(np.linspace(0, np.pi / 2, k)) ** 2; q = k // 4; w[-q:] = np.cos(np.linspace(0, np.pi / 2, q)) ** 2
    return x * w, dict(T=T, f1=f1, f2=f2)

def build_stimuli(cfg):
    sr = cfg["rate"]; off = cfg["level_offset_db"]; A = lambda dbfs: 10 ** ((dbfs + off) / 20); S = {}
    pre, post = 0.25, 1.0
    # 1 linear response: exponential sweeps
    for lvl in cfg["sweep_levels"]:
        st = Stim(f"sweep_{lvl:g}", sr); st.silence(pre); w, m = sweep_wave(sr); st.meta = dict(kind="sweep", level=lvl, start=st.pos, **m)
        st.add(w * A(lvl)); st.silence(post + 1.0); S[st.name] = st
    # 2 harmonic grid: frequency x level, ascending levels per frequency, phase-continuous
    st = Stim("tones", sr); st.silence(pre); seg = []
    settle, meas = cfg["settle"], 0.5
    for f in cfg["freqs"]:
        if f * 1.0 >= 0.47 * sr: continue
        n0 = st.pos
        for lvl in cfg["levels"]:
            n = int(round((settle + meas) * sr)); t = (st.pos - n0 + np.arange(n)) / sr
            seg.append(dict(f=f, level=lvl, start=st.pos + int(settle * sr), n=int(meas * sr)))
            st.add(A(lvl) * np.sin(2 * np.pi * f * t))
        st.silence(0.5)
    st.silence(post); st.meta = dict(kind="tones", segments=seg); S["tones"] = st
    # 3 THD+N against level (1 kHz and 100 Hz, fine level steps)
    st = Stim("thdn", sr); st.silence(pre); seg = []
    for f in (1000, 100):
        n0 = st.pos
        for lvl in cfg["thdn_levels"]:
            n = int(round(1.0 * sr)); t = (st.pos - n0 + np.arange(n)) / sr
            seg.append(dict(f=f, level=lvl, start=st.pos + int(0.5 * sr), n=int(0.5 * sr)))
            st.add(A(lvl) * np.sin(2 * np.pi * f * t))
        st.silence(0.5)
    st.silence(post); st.meta = dict(kind="thdn", segments=seg); S["thdn"] = st
    # 4 IMD: SMPTE (60 Hz + 7 kHz, 4:1) and CCIF (19 + 20 kHz, 1:1); level = peak
    st = Stim("imd", sr); st.silence(pre); seg = []
    for kind, (fa, fb, ra) in (("smpte", (60, 7000, 0.8)), ("ccif", (19000, 20000, 0.5))):
        if fb >= 0.47 * sr: continue
        for lvl in cfg["imd_levels"]:
            n = int(2.0 * sr); t = np.arange(n) / sr
            x = A(lvl) * (ra * np.sin(2 * np.pi * fa * t) + (1 - ra) * np.sin(2 * np.pi * fb * t))
            seg.append(dict(kind=kind, fa=fa, fb=fb, level=lvl, start=st.pos + int(1.5 * sr), n=int(0.5 * sr))); st.add(x); st.silence(0.25)
    st.silence(post); st.meta = dict(kind="imd", segments=seg); S["imd"] = st
    # 5 multitone: lines on exact 1 Hz bins of a 1 s period; between-line bins hold distortion, aliasing and noise
    rng = np.random.default_rng(7); lines = np.unique(np.round(np.geomspace(20, min(20000, 0.45 * sr), 64)).astype(int))
    t = np.arange(sr) / sr; per = sum(np.cos(2 * np.pi * k * t + rng.uniform(0, 2 * np.pi)) for k in lines); per /= np.max(np.abs(per))
    for lvl in cfg["mt_levels"]:
        st = Stim(f"multitone_{lvl:g}", sr); st.silence(pre); st.meta = dict(kind="multitone", level=lvl, start=st.pos + sr, periods=8, lines=lines.tolist())
        x = np.tile(per, 9) * A(lvl); k = int(0.02 * sr); x[:k] *= np.linspace(0, 1, k); st.add(x); st.silence(post); S[st.name] = st
    # 6 step and bursts
    st = Stim("step", sr); st.silence(pre); lo, hi = cfg["step_levels"]
    n = int(4.0 * sr); t = np.arange(n) / sr; env = np.where((t >= 1.0) & (t < 2.0), A(hi), A(lo))
    st.meta = dict(kind="step", start=st.pos, f=1000, lo=lo, hi=hi, t_up=1.0, t_down=2.0, n=n); st.add(env * np.sin(2 * np.pi * 1000 * t))
    bursts = []
    for f in (40, 100):
        st.silence(1.0); nb = int(0.4 * sr); tb = np.arange(nb) / sr; bursts.append(dict(f=f, level=hi, start=st.pos, n=nb))
        st.add(A(hi) * np.sin(2 * np.pi * f * tb))
    st.silence(post); st.meta["bursts"] = bursts; st.meta["env"] = None; S["step"] = st
    # 7 crosstalk sweeps (one side at a time) and channel interaction (loud low tone on one side, quiet pilot on the other)
    st = Stim("crosstalk", sr); st.silence(pre); w, m = sweep_wave(sr); z = np.zeros(len(w))
    a = st.pos; st.add(w * A(cfg["xt_level"]), z); st.silence(2.5); b = st.pos; st.add(z, w * A(cfg["xt_level"])); st.silence(2.5)
    st.meta = dict(kind="crosstalk", startL=a, startR=b, level=cfg["xt_level"], **m)
    n = 2 * sr; t = np.arange(n) / sr; loud = A(-6) * np.sin(2 * np.pi * 100 * t); pil = A(-40) * np.sin(2 * np.pi * 3000 * t); zz = np.zeros(n)
    inter = []
    for name, (L, R) in (("loudL_pilotR", (loud, pil)), ("pilotR", (zz, pil)), ("loudR_pilotL", (pil, loud)), ("pilotL", (pil, zz))):
        inter.append(dict(name=name, start=st.pos + sr, n=sr)); st.add(L, R); st.silence(0.5)
    st.silence(post); st.meta["interaction"] = inter; S["crosstalk"] = st
    # 7b gate / expander: 1 kHz staircase up then down (2 dB steps, 120 ms each); loud-then-quiet segments (hold vs
    #    release show apart); then decaying 150 Hz hits
    st = Stim("gate", sr); st.silence(pre); steps = list(range(-72, -11, 2)); stair = []; n0 = st.pos
    for lv in steps + steps[::-1]:
        n = int(0.12 * sr); t = (st.pos - n0 + np.arange(n)) / sr; stair.append(dict(level=lv, start=st.pos, n=n)); st.add(A(lv) * np.sin(2 * np.pi * 1000 * t))
    for k in range(3):
        for lv, dur in ((-20, 0.3), (-66, 0.7)):
            n = int(dur * sr); t = (st.pos - n0 + np.arange(n)) / sr; st.add(A(lv) * np.sin(2 * np.pi * 1000 * t))
    duck_end = st.pos; st.silence(0.5); hits = []
    for k in range(4):
        n = int(0.8 * sr); t = np.arange(n) / sr; env = A(-6) * 10 ** (-120 * t / 20)   # -120 dB per second
        hits.append(dict(start=st.pos, n=n)); st.add(env * np.sin(2 * np.pi * 150 * t))
    st.silence(post); st.meta = dict(kind="gate", stairs=stair, up=len(steps), hits=hits, duck_end=duck_end); S["gate"] = st
    # 8 music
    if cfg.get("music"):
        m, msr = read_wav(cfg["music"])
        if msr != sr: m = resample(m, msr, sr)
        if m.shape[1] == 1: m = np.repeat(m, 2, 1)
        m = m[: int(cfg["music_seconds"] * sr), :2]; m = m / (np.max(np.abs(m)) + 1e-12) * A(cfg["music_peak"])
        k = int(0.01 * sr); m[:k] *= np.linspace(0, 1, k)[:, None]; m[-k:] *= np.linspace(1, 0, k)[:, None]
        st = Stim("music", sr); st.silence(pre); st.meta = dict(kind="music", start=st.pos, n=len(m), source=cfg["music"], peak=cfg["music_peak"])
        st.parts.append(m); st.silence(post); S["music"] = st
    return S

def resample(x, a, b):
    n = int(round(len(x) * b / a)); X = np.fft.rfft(x, axis=0); m = n // 2 + 1
    Y = np.zeros((m, x.shape[1]), complex); k = min(m, len(X)); Y[:k] = X[:k]
    return np.fft.irfft(Y, n, axis=0) * (n / len(x))

REPEAT_SET = lambda cfg, S: [n for n in (f"sweep_{cfg['sweep_levels'][0]:g}", f"multitone_{cfg['mt_levels'][0]:g}", "music") if n in S]

# ------------------------------------------------------------------ devices
class Device:
    """spec = kind:arg[|set:Name=0.5][|text:Name=8][|trim:3.2][|pre:chain.json][|post:chain.json]  (0.2.0: options inline)"""
    def __init__(s, spec, role, args):
        s.spec, s.role = spec, role; head, *opts = spec.split("|"); s.kind, _, s.arg = head.partition(":"); s.receipts = {}
        s.sets = list(getattr(args, f"{role}_set", None) or []); s.texts = list(getattr(args, f"{role}_text", None) or [])
        trim = getattr(args, f"{role}_trim_db", 0.0) or 0.0; pre = getattr(args, f"{role}_pre", None); post = getattr(args, f"{role}_post", None)
        for o in opts:
            k, _, v = o.partition(":")
            if k == "set": s.sets.append(v)
            elif k == "text": s.texts.append(v)
            elif k == "trim": trim += float(v)
            elif k == "pre": pre = v
            elif k == "post": post = v
            else: raise SystemExit(f"unknown device option {o}")
        s.trim = 10 ** (trim / 20); s.reported_latency = None
        s.pre = K.resolved(K.load(pre)) if pre else None; s.post = K.resolved(K.load(post)) if post else None
        s.pre_file, s.post_file = pre, post
        if s.kind == "chain": s.chain = K.resolved(K.load(s.arg))
    @property
    def is_hw(s): return s.kind == "hw"
    def short_name(s):
        base = os.path.basename(s.arg.rstrip("/")) if s.kind in ("plugin", "dir", "chain") else s.spec.split("|")[0]
        extra = [f"pre {os.path.basename(s.pre_file)}" for _ in [0] if s.pre_file] + [f"post {os.path.basename(s.post_file)}" for _ in [0] if s.post_file]
        return base + (" + " + ", ".join(extra) if extra else "")
    def describe(s):
        return dict(spec=s.spec, kind=s.kind, set=s.sets, text=s.texts, trim_db=round(20 * math.log10(s.trim), 3), reported_latency=s.reported_latency,
                    pre=s.pre, post=s.post)

    def render(s, jobs, sr, log):
        """jobs: list of (stim_wav, out_wav). A pre chain processes the test signal first, a post chain the result."""
        if not (s.pre or s.post): return s.render_raw(jobs, sr, log)
        inner = []
        for a, b in jobs:
            if os.path.exists(b): continue
            a2 = a
            if s.pre:
                a2 = os.path.join(os.path.dirname(b), "pre", os.path.basename(b)); os.makedirs(os.path.dirname(a2), exist_ok=True)
                if not os.path.exists(a2): x, r = read_wav(a); write_wav(a2, K.process(s.pre, x, r), r)
            b2 = os.path.join(os.path.dirname(b), "raw", os.path.basename(b)) if s.post else b
            if s.post: os.makedirs(os.path.dirname(b2), exist_ok=True)
            inner.append((a2, b2, b))
        s.render_raw([(a2, b2) for a2, b2, _ in inner], sr, log)
        if s.post:
            for _, b2, b in inner: y, r = read_wav(b2); write_wav(b, K.process(s.post, y[:, :2] * s.trim, r), r)   # trim, then the post chain

    def render_raw(s, jobs, sr, log):
        if s.kind == "plugin":
            todo = [j for j in jobs if not os.path.exists(j[1])]
            if todo:
                cmd = [BENCHHOST, "render", s.arg, "--rate", str(sr)]
                for kv in s.sets: cmd += ["--set", kv]
                for kv in s.texts: cmd += ["--text", kv]
                for a, b in todo: cmd += [a, b]
                r = subprocess.run(cmd, capture_output=True, text=True)
                if r.returncode: raise RuntimeError(f"BenchHost failed: {r.stderr.strip()}")
                for line in r.stdout.splitlines():
                    if line.startswith("{"):
                        j = json.loads(line); s.reported_latency = j["latency"]; s.receipts[os.path.basename(j["out"])] = j
        elif s.kind == "hw":
            outs, ins, *dev = s.arg.split(":"); dev = dev[0] if dev else HW_DEVICE
            for a, b in jobs:
                if os.path.exists(b): continue
                hw_lock_check(log)
                pre = b[:-4]; env = dict(os.environ, BUS_CAPTURE_SPEAKERS_SAFE="yes")
                r = subprocess.run([BUSCAPTURE, "capture", dev, outs, ins, a, pre], capture_output=True, text=True, env=env)
                log(f"  BusCapture {os.path.basename(a)}: {(r.stdout + r.stderr).strip().splitlines()[-1] if (r.stdout + r.stderr).strip() else r.returncode}")
                if r.returncode: raise RuntimeError(f"BusCapture failed on {a}: {r.stderr.strip()}")
                os.replace(pre + "-return.wav", b)
                rec = json.load(open(pre + "-receipt.json")); s.receipts[os.path.basename(b)] = rec
                for ext in ("-sent.wav",):
                    try: os.remove(pre + ext)
                    except OSError: pass
                os.replace(pre + "-receipt.json", b[:-4] + "-receipt.json")
        elif s.kind == "cmd":
            for a, b in jobs:
                if os.path.exists(b): continue
                c = s.arg.replace("{in}", shlex.quote(a)).replace("{out}", shlex.quote(b))
                r = subprocess.run(c, shell=True, capture_output=True, text=True)
                if r.returncode or not os.path.exists(b): raise RuntimeError(f"command failed: {c}\n{r.stderr[-2000:]}")
        elif s.kind == "dir":
            for a, b in jobs:
                src = os.path.join(s.arg, os.path.basename(b))
                if not os.path.exists(b):
                    if not os.path.exists(src): raise RuntimeError(f"missing {src}")
                    shutil.copyfile(src, b)
        elif s.kind == "chain":
            for a, b in jobs:
                if os.path.exists(b): continue
                x, r = read_wav(a); write_wav(b, K.process(s.chain, x, r), r)
        elif s.kind == "builtin":
            for a, b in jobs:
                if os.path.exists(b): continue
                x, r = read_wav(a); write_wav(b, builtin(s.arg, x, r, b), r)
        else: raise ValueError(f"unknown device kind {s.kind}")

    def load(s, path):
        y, sr = read_wav(path)
        if y.shape[1] == 1: y = np.repeat(y, 2, 1)
        return y[:, :2] * (1.0 if s.post else s.trim)   # with a post chain the trim was applied before it

def builtin(arg, x, sr, out):
    name, _, p = arg.partition(":"); v = float(p) if p else 0.0
    if name == "identity": return x
    if name == "gain": return x * 10 ** (v / 20)
    if name == "delay": n = int(v); return np.concatenate([np.zeros((n, x.shape[1])), x[:len(x) - n]])
    if name == "tanh": return np.tanh(v * x) / v
    if name == "xtalk": g = 10 ** (v / 20); return np.stack([x[:, 0] + g * x[:, 1], x[:, 1] + g * x[:, 0]], 1)
    if name == "noise":
        seed = 1 + int(out.endswith("_t2.wav")); return x + np.random.default_rng(seed).normal(0, 10 ** (v / 20), x.shape)
    if name == "hp":  # first-order high-pass (bilinear)
        k = math.tan(math.pi * v / sr); a0 = 1 + k; b0 = 1 / a0; a1 = (k - 1) / a0; n = sr  # impulse response, 1 s (decays to ~0 long before)
        h = np.zeros(n); h[0] = b0; h[1:] = b0 * (-a1) ** np.arange(1, n) * (1 + 1 / a1)
        N = 1 << int(math.ceil(math.log2(len(x) + n)))
        return np.fft.irfft(np.fft.rfft(x, N, axis=0) * np.fft.rfft(h, N)[:, None], N, axis=0)[:len(x)]
    raise ValueError(f"unknown builtin {arg}")

def hw_lock_check(log, minutes=10):
    r = subprocess.run(["pgrep", "-x", "BusCapture"], capture_output=True, text=True)
    if r.stdout.strip(): raise RuntimeError("another BusCapture is running; not sending tones")
    now = time.time()
    for d in HW_LOCK_DIRS:
        for f in glob.glob(os.path.join(d, "**", "run.log"), recursive=True):
            if os.path.abspath(f) == os.path.abspath(log.path) or os.path.exists(os.path.join(os.path.dirname(f), MARKER)): continue
            if now - os.path.getmtime(f) < minutes * 60: raise RuntimeError(f"{f} changed in the last {minutes} min (another capture?)")

# ------------------------------------------------------------------ analysis helpers
def spec_amp(seg):
    """Hann-windowed amplitude spectrum (sine of amplitude a -> sum of bins^2 ~ a^2 / 2 * ...). Returns power per bin, bin Hz."""
    n = len(seg); w = np.hanning(n); X = np.fft.rfft(seg * w); p = (np.abs(X) ** 2) / (np.sum(w ** 2)) * 2 / n  # power (mean-square) per bin
    return p

def band_power(p, df, f, half=3):
    k = int(round(f / df)); a = max(1, k - half); b = min(len(p), k + half + 1)
    return float(np.sum(p[a:b])) if a < b else 0.0

def ls_amp(seg, f, sr, harmonics=1):
    t = np.arange(len(seg)) / sr; cols = []
    for k in range(1, harmonics + 1): cols += [np.cos(2 * np.pi * k * f * t), np.sin(2 * np.pi * k * f * t)]
    M = np.stack(cols, 1); c, *_ = np.linalg.lstsq(M, seg, rcond=None)
    return [complex(c[2 * k], -c[2 * k + 1]) for k in range(harmonics)]

def tone_metrics(y, x, sr, f, nyq_limit=20000.0):
    """Steady-tone analysis on matching segments of output y and input x. Exact-bin frequencies preferred."""
    py, px = spec_amp(y), spec_amp(x); df = sr / len(y); top = min(nyq_limit, 0.5 * sr)
    fund = band_power(py, df, f); fin = band_power(px, df, f)
    out = dict(gain_db=r1(pdb(fund / max(fin, 1e-30)), 3))
    mask = np.ones(len(py), bool); mask[: int(10 / df) + 1] = False; mask[int(top / df):] = False
    def cut(fr):
        k = int(round(fr / df)); mask[max(0, k - 3):k + 4] = False
    cut(f); H = {}; alias = 0.0
    for k in range(2, 10):
        fk = k * f
        if fk < 0.5 * sr:
            H[k] = band_power(py, df, fk); cut(fk)
        else:
            fa = abs(((fk + 0.5 * sr) % sr) - 0.5 * sr)  # folded frequency
            if fa > 10 and abs(fa - f) > 3 * df: alias += band_power(py, df, fa); cut(fa)
    floor_bin = float(np.median(py[mask])) if mask.any() else 1e-30
    floor = pdb(floor_bin * 7 / fund)
    rest = py.copy(); rest[: int(10 / df) + 1] = 0; rest[int(top / df):] = 0; k0 = int(round(f / df)); rest[max(0, k0 - 3):k0 + 4] = 0
    out["thdn_db"] = r1(pdb(np.sum(rest) / fund)); out["thd_db"] = r1(pdb(sum(v for k, v in H.items() if k * f <= top) / fund)) if H else None
    out["floor_dbc"] = r1(floor)
    for k, v in H.items(): out[f"H{k}_dbc"] = r1(pdb(v / fund))
    out["alias_dbc"] = r1(pdb(alias / fund)) if alias > 0 else None
    return out

def farina(y, x_sweep, sr, meta, start, lat_hint=0):
    """Returns (freqs, H complex at freqs relative to the ideal, latency samples (float), harmonic IR amplitudes)."""
    T, f1, f2 = meta["T"], meta["f1"], meta["f2"]; N = int(T * sr); L = T / math.log(f2 / f1); t = np.arange(N) / sr
    sw = x_sweep[start:start + N]; inv = sw[::-1] * np.exp(-t / L)
    seg = y[start:start + N + int(3 * sr)]; n = 1 << int(math.ceil(math.log2(len(seg) + N)))
    h = np.fft.irfft(np.fft.rfft(seg, n) * np.fft.rfft(inv, n), n); href = np.fft.irfft(np.fft.rfft(sw, n) * np.fft.rfft(inv, n), n)
    pr = int(np.argmax(np.abs(href))); lo = pr + max(0, lat_hint - 2000); hi = pr + lat_hint + 2000 + 1
    pk = lo + int(np.argmax(np.abs(h[lo:hi])))
    a, b, c = np.abs(h[pk - 1:pk + 2]); frac = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
    pre, post = int(0.3 * sr), int(1.5 * sr)   # H2's response sits ~0.9 s before the linear one, so 0.3 s before is clear
    W = np.ones(pre + post); tw = int(0.3 * sr); W[-tw:] = np.cos(np.linspace(0, np.pi / 2, tw)) ** 2; W[:tw // 2] = np.sin(np.linspace(0, np.pi / 2, tw // 2)) ** 2
    nf = 1 << int(math.ceil(math.log2(pre + post)))
    Hy = np.fft.rfft(h[pk - pre:pk + post] * W, nf); Hr = np.fft.rfft(href[pr - pre:pr + post] * W, nf); fr = np.fft.rfftfreq(nf, 1 / sr)
    ok = np.abs(Hr) > np.max(np.abs(Hr)) * 1e-3
    H = np.where(ok, Hy / np.where(ok, Hr, 1), np.nan)
    # floor: a 0.5 s stretch just before the linear response, clear of the harmonic responses (H2 sits ~0.9 s earlier)
    m = int(0.5 * sr); a0 = pk - int(0.65 * sr); wn = np.hanning(m)
    Hn = None
    if a0 > 0:
        Rn = np.fft.rfft(href[pr - m // 2:pr + m // 2] * wn, nf); Hn = np.abs(np.fft.rfft(h[a0:a0 + m] * wn, nf)) / np.where(ok, np.abs(Rn) + 1e-30, 1)
    return fr, H, (pk - pr) + frac, Hn

ISO3 = [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000,
        6300, 8000, 10000, 12500, 16000, 20000]
def octaves(lo=20, hi=20000, per=3):
    if per == 3: return [float(f) for f in ISO3 if lo <= f <= hi]
    k = np.arange(math.floor(per * math.log2(lo / 1000)), math.ceil(per * math.log2(hi / 1000)) + 1); f = 1000 * 2 ** (k / per)
    return [float(round(v, 1 if v < 100 else 0)) for v in f if lo * 0.99 <= v <= hi * 1.01]

def smooth_at(fr, v, fpts, frac=1 / 6):
    out = []
    for f in fpts:
        m = (fr >= f * 2 ** (-frac / 2)) & (fr <= f * 2 ** (frac / 2)) & np.isfinite(v)
        if m.any(): out.append(float(np.mean(v[m])))
        else:
            ok = np.isfinite(v); out.append(float(np.interp(f, fr[ok], v[ok])) if ok.any() else float("nan"))
    return np.array(out)

# ------------------------------------------------------------------ the analyses
def analyse_device(dev, S, files, cfg, take="t1"):
    sr = cfg["rate"]; R = {}; Y = {n: dev.load(files[n][take]) for n in files if take in files[n]}; X = {n: S[n].audio() for n in S}
    def seg(n, ch, a, m, lat): y = Y[n][:, ch]; a = a + int(round(lat)); return y[a:a + m] if a + m <= len(y) else np.pad(y[a:], (0, a + m - len(y)))
    # linear response + latency
    lat = None; R["linear"] = {}; fine = octaves(20, 20000, 24); pts = octaves(20, 20000, 3)
    for lvl in cfg["sweep_levels"]:
        n = f"sweep_{lvl:g}"
        if n not in Y: continue
        st = S[n]; res = {}
        for ch, cn in ((0, "L"), (1, "R")):
            fr, H, l, _ = farina(Y[n][:, ch], X[n][:, ch], sr, st.meta, st.meta["start"], int(round(lat or cfg.get("lat_hint", 0))))
            lat = l if lat is None else lat
            mag = db(H); ph = np.unwrap(np.angle(np.nan_to_num(H, nan=1.0)))
            ph -= 2 * np.pi * round(float(np.interp(1000, fr, ph)) / (2 * np.pi))
            gd = -np.gradient(ph, 2 * np.pi * fr) * 1000  # ms, after the integer latency (which is reported on its own)
            res[cn] = dict(latency_samples=r1(l, 2), fine_hz=fine, mag_db=[r1(v, 3) for v in smooth_at(fr, mag, fine, 1 / 24)],
                           phase_deg=[r1(v, 2) for v in smooth_at(fr, np.degrees(ph), fine, 1 / 24)], gd_ms=[r1(v, 4) for v in smooth_at(fr, gd, fine, 1 / 12)],
                           pts_hz=pts, mag_pts=[r1(v, 3) for v in smooth_at(fr, mag, pts, 1 / 12)], phase_pts=[r1(v, 2) for v in smooth_at(fr, np.degrees(ph), pts, 1 / 12)],
                           gd_pts=[r1(v, 4) for v in smooth_at(fr, gd, pts, 1 / 6)])
        R["linear"][f"{lvl:g}"] = res
    lat = lat or 0.0; R["latency_samples"] = r1(lat, 2); L0 = int(round(lat))
    # tone grid
    if "tones" in Y:
        rows = []
        for sgm in S["tones"].meta["segments"]:
            m = tone_metrics(seg("tones", 0, sgm["start"], sgm["n"], lat), X["tones"][sgm["start"]:sgm["start"] + sgm["n"], 0], sr, sgm["f"])
            rows.append(dict(f=sgm["f"], level=sgm["level"], **m))
        R["tones"] = rows
    if "thdn" in Y:
        R["thdn"] = [dict(f=g["f"], level=g["level"], **tone_metrics(seg("thdn", 0, g["start"], g["n"], lat), X["thdn"][g["start"]:g["start"] + g["n"], 0], sr, g["f"]))
                     for g in S["thdn"].meta["segments"]]
    if "imd" in Y:
        out = []
        for g in S["imd"].meta["segments"]:
            y = seg("imd", 0, g["start"], g["n"], lat); p = spec_amp(y); df = sr / len(y); bp = lambda f: band_power(p, df, f)
            if g["kind"] == "smpte":
                side = sum(bp(g["fb"] + s * k * g["fa"]) for k in (1, 2, 3) for s in (-1, 1)); out.append(dict(kind="smpte", level=g["level"], imd_db=r1(pdb(side / bp(g["fb"])))))
            else:
                ref = (math.sqrt(bp(g["fa"])) + math.sqrt(bp(g["fb"]))); d2 = math.sqrt(bp(g["fb"] - g["fa"]))
                d3 = math.sqrt(bp(2 * g["fa"] - g["fb"])) + (math.sqrt(bp(2 * g["fb"] - g["fa"])) if 2 * g["fb"] - g["fa"] < 0.5 * sr else 0)
                out.append(dict(kind="ccif", level=g["level"], d2_db=r1(db(d2 / ref)), d3_db=r1(db(d3 / ref))))
        R["imd"] = out
    R["multitone"] = {}
    for lvl in cfg["mt_levels"]:
        n = f"multitone_{lvl:g}"
        if n not in Y: continue
        mt = S[n].meta; per = sr; a = mt["start"] + L0; yy = Y[n][a:a + 8 * per, 0]; xx = X[n][mt["start"]:mt["start"] + per, 0]
        if len(yy) < 8 * per: continue
        P8 = yy.reshape(8, per); M = P8.mean(0); res = (P8 - M); Ym = np.fft.rfft(M) / per * 2; Xm = np.fft.rfft(xx) / per * 2
        Rn = np.mean(np.abs(np.fft.rfft(res, axis=1) / per * 2) ** 2, 0) * 8 / 7 / 8   # noise power per bin in the averaged record
        Rn1 = np.mean(np.abs(np.fft.rfft(res, axis=1) / per * 2) ** 2, 0) * 8 / 7          # noise power per bin in one period
        lines = np.array(mt["lines"]); isl = np.zeros(len(Ym), bool); isl[lines] = True
        line_pow = np.mean(np.abs(Ym[lines]) ** 2); gain = db(Ym[lines] / Xm[lines])
        bands = [31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]; dist, noise, g_b = [], [], []
        for fb in bands:
            k = np.arange(len(Ym)); m = (k >= fb / math.sqrt(2)) & (k < min(fb * math.sqrt(2), 0.5 * sr)) & ~isl & (k > 10)
            for kk in lines: m[max(0, kk - 1):kk + 2] = False
            dist.append(r1(pdb(np.mean(np.maximum(np.abs(Ym[m]) ** 2 - Rn[m], 1e-30)) / line_pow)) if m.any() else None)
            noise.append(r1(pdb(np.mean(Rn1[m]) / line_pow)) if m.any() else None)
            ml = (lines >= fb / math.sqrt(2)) & (lines < fb * math.sqrt(2)); g_b.append(r1(float(np.mean(gain[ml])), 3) if ml.any() else None)
        spec = (pdb(np.abs(Ym) ** 2 / line_pow)); fine = np.geomspace(20, min(20000, 0.45 * sr), 200)
        between = [r1(float(pdb(np.mean(np.abs(Ym[(np.arange(len(Ym)) >= f / 1.06) & (np.arange(len(Ym)) < f * 1.06) & ~isl]) ** 2) / line_pow)), 1) for f in fine]
        R["multitone"][f"{lvl:g}"] = dict(bands_hz=bands, dist_floor_db=dist, noise_floor_db=noise, gain_db=g_b,
                                         line_hz=lines.tolist(), line_gain_db=[r1(v, 3) for v in gain], between_hz=[r1(f, 1) for f in fine], between_db=between)
    if "step" in Y:
        mt = S["step"].meta; a = mt["start"]; n = mt["n"]; y = seg("step", 0, a, n, lat); x = X["step"][a:a + n, 0]
        w = max(1, int(round(sr / 1000 * 2))); kern = np.ones(w) / w
        env = lambda s: np.sqrt(np.convolve(s * s, kern, "same") * 2)
        g = db(env(y) / np.maximum(env(x), 1e-12)); t = np.arange(n) / sr; ms = int(sr / 1000)
        trace = g[::ms]; tt = t[::ms]
        def mean(t0, t1): m = (t >= t0) & (t < t1); return float(np.mean(g[m]))
        gl, gh, ga = mean(0.8, 0.99), mean(1.8, 1.99), mean(3.8, 3.99)
        up = (t >= 1.0 + 2 / 1000) & (t < 1.05); over = float(np.max(g[up]) - gh)
        def settle(t0, g0, g1):
            if abs(g0 - g1) < 0.5: return None
            m = np.where((t >= t0 + 0.002) & (np.abs(g - g1) <= 0.1 * abs(g0 - g1)))[0]
            m = m[m > 0]
            # first time it stays settled for 20 ms
            for i in m:
                j = i + int(0.02 * sr)
                if j < len(g) and np.all(np.abs(g[i:j] - g1) <= 0.1 * abs(g0 - g1) + 0.05): return round((t[i] - t0) * 1000, 2)
            return None
        R["step"] = dict(gain_low_db=r1(gl, 3), gain_high_db=r1(gh, 3), gain_after_db=r1(ga, 3), reduction_db=r1(gl - gh, 3), overshoot_db=r1(over, 3),
                         attack_ms=settle(1.0, gl, gh), release_ms=settle(2.0, gh, ga), trace_t=[round(v, 4) for v in tt.tolist()], trace_db=[r1(v, 3) for v in trace])
        bs = []
        for b in mt["bursts"]:
            y = seg("step", 0, b["start"], b["n"], lat); f = b["f"]; per = int(round(sr / f))
            early = y[: max(per, int(0.03 * sr))]; late = y[-int(0.15 * sr):]
            hE = ls_amp(y[: max(2 * per, int(0.05 * sr))], f, sr, 5); hL = ls_amp(late, f, sr, 5)
            bs.append(dict(f=f, level=b["level"], overshoot_db=r1(db(np.max(np.abs(early)) / np.max(np.abs(late))), 3),
                           gain_db=r1(db(abs(hL[0]) / 10 ** ((b["level"] + cfg["level_offset_db"]) / 20)), 3),
                           h3_early_dbc=r1(db(abs(hE[2]) / abs(hE[0]))), h3_settled_dbc=r1(db(abs(hL[2]) / abs(hL[0]))),
                           h2_early_dbc=r1(db(abs(hE[1]) / abs(hE[0]))), h2_settled_dbc=r1(db(abs(hL[1]) / abs(hL[0])))))
        R["bursts"] = bs
    if "crosstalk" in Y:
        mt = S["crosstalk"].meta; out = dict(pts_hz=octaves(20, 20000, 3))
        for drv, a in ((0, mt["startL"]), (1, mt["startR"])):
            oth = 1 - drv; fr, H, _, Hn = farina(Y["crosstalk"][:, oth], X["crosstalk"][:, drv], sr, mt, a, L0)
            v = smooth_at(fr, db(H), out["pts_hz"], 1 / 6); fl = smooth_at(fr, db(Hn), out["pts_hz"], 1 / 6) if Hn is not None else np.full(len(v), np.nan)
            key = "L_to_R" if drv == 0 else "R_to_L"; out[key + "_db"] = [r1(q) for q in v]; out[key + "_floor_db"] = [r1(q) for q in fl]
        inter = {}
        for g in mt["interaction"]:
            ch = 1 if g["name"].endswith("R") else 0
            c = ls_amp(seg("crosstalk", ch, g["start"], g["n"], lat), 3000, sr, 1)[0]; inter[g["name"]] = c
        out["loudL_moves_R_db"] = r1(db(abs(inter["loudL_pilotR"]) / abs(inter["pilotR"])), 4)
        out["loudL_moves_R_deg"] = r1(math.degrees(np.angle(inter["loudL_pilotR"] / inter["pilotR"])), 3)
        out["loudR_moves_L_db"] = r1(db(abs(inter["loudR_pilotL"]) / abs(inter["pilotL"])), 4)
        out["loudR_moves_L_deg"] = r1(math.degrees(np.angle(inter["loudR_pilotL"] / inter["pilotL"])), 3)
        R["crosstalk"] = out
    if "gate" in Y:
        mt = S["gate"].meta; w = max(1, int(round(sr / 1000 * 2))); kern = np.ones(w) / w
        env = lambda q: np.sqrt(np.convolve(q * q, kern, "same") * 2)
        gains = []
        for g in mt["stairs"]:
            y = seg("gate", 0, g["start"], g["n"], lat); x = X["gate"][g["start"]:g["start"] + g["n"], 0]
            gains.append(float(db(np.sqrt(np.mean(y[-int(0.04 * sr):] ** 2)) / np.sqrt(np.mean(x[-int(0.04 * sr):] ** 2)))))
        a0 = mt["stairs"][0]["start"]; b0 = mt.get("duck_end", mt["stairs"][-1]["start"] + mt["stairs"][-1]["n"])
        y = seg("gate", 0, a0, b0 - a0, lat); x = X["gate"][a0:b0, 0]; tr = np.maximum(db(env(y) / np.maximum(env(x), 1e-12)), -90.0)[::int(sr / 1000)]
        up = mt["up"]; top = max(gains); lv = [g["level"] for g in mt["stairs"]]
        opn = next((lv[i] for i in range(up) if gains[i] > top - 6), None); cls = next((lv[i] for i in range(len(lv) - 1, up - 1, -1) if gains[i] > top - 6), None)
        hits = []; kh = np.ones(int(round(2 * sr / 150))) / int(round(2 * sr / 150))   # two cycles of the 150 Hz hit: no ripple
        env = lambda q: np.sqrt(np.convolve(q * q, kh, "same") * 2)
        for h in mt["hits"]:
            y = seg("gate", 0, h["start"], h["n"], lat); e = db(env(y)); pk = float(np.max(e[: int(0.02 * sr)]))
            below = np.where(e[int(0.005 * sr):] < pk - 40)[0]; hits.append(r1((below[0] + int(0.005 * sr)) / sr * 1000 if len(below) else None, 1))
        hy = seg("gate", 0, mt["hits"][0]["start"], int(0.6 * sr), lat); hx = X["gate"][mt["hits"][0]["start"]:mt["hits"][0]["start"] + int(0.6 * sr), 0]
        R["gate"] = dict(open_dbfs=opn, close_dbfs=cls, top_gain_db=r1(top, 3), step_gain_db=[r1(v, 2) for v in gains], levels=lv,
                         hit_fall40_ms=float(np.median([v for v in hits if v is not None])) if any(v is not None for v in hits) else None,
                         trace_db=[r1(v, 2) for v in tr], hit_trace_db=[r1(v, 2) for v in np.maximum(db(env(hy))[::int(sr / 1000)], -140)],
                         hit_in_db=[r1(v, 2) for v in np.maximum(db(env(hx))[::int(sr / 1000)], -140)])
    return R

def align_fine(a, b, max_lag):
    """Return b shifted (fractionally) to best match a, and the lag in samples."""
    n = 1 << int(math.ceil(math.log2(len(a) + len(b)))); xc = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    lags = np.concatenate([np.arange(0, max_lag + 1), np.arange(-max_lag, 0)]); vals = xc[lags]; i = int(np.argmax(vals)); k = lags[i]
    y0, y1, y2 = xc[k - 1], xc[k], xc[(k + 1) % n]; frac = 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2) if (y0 - 2 * y1 + y2) != 0 else 0
    lag = k + frac; N = len(b); F = np.fft.rfftfreq(N); B = np.fft.rfft(b) * np.exp(-2j * np.pi * F * lag)
    return np.fft.irfft(B, N), lag

def null_db(a, b, sr, bands=True):
    e = a - b; out = dict(null_db=r1(pdb(np.sum(e ** 2) / np.sum(a ** 2))))
    if bands:
        A = np.fft.rfft(a); E = np.fft.rfft(e); f = np.fft.rfftfreq(len(a), 1 / sr); bl = [31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
        out["bands_hz"] = bl; out["band_null_db"] = []
        for fb in bl:
            m = (f >= fb / math.sqrt(2)) & (f < fb * math.sqrt(2)); out["band_null_db"].append(r1(pdb(np.sum(np.abs(E[m]) ** 2) / max(np.sum(np.abs(A[m]) ** 2), 1e-30))))
    return out

def pair_nulls(S, F1, F2, d1, d2, sr, lat1, lat2, fine=True):
    """Null between two renders of each test (whole active region)."""
    out = {}
    for n in F1:
        if n not in F2: continue
        a = d1.load(F1[n]); b = d2.load(F2[n]); st = S[n]
        s0 = st.meta.get("start", 0); n_act = len(st.audio()) - s0
        a = a[s0 + int(round(lat1)): s0 + int(round(lat1)) + n_act]; b = b[s0 + int(round(lat2)): s0 + int(round(lat2)) + n_act]
        m = min(len(a), len(b)); a, b = a[:m], b[:m]; res = {}
        for ch, cn in ((0, "L"), (1, "R")):
            x, y = a[:, ch], b[:, ch]
            if np.sum(x ** 2) < 1e-20: continue
            lag = 0.0
            if fine: y, lag = align_fine(x, y, 64)
            r = null_db(x, y, sr); g = float(np.dot(x, y) / max(np.dot(y, y), 1e-30)); r["gain_matched_null_db"] = null_db(x, g * y, sr, False)["null_db"]
            r["fine_lag_samples"] = r1(lag, 3); r["level_diff_db"] = r1(db(1 / g) if g > 0 else None, 3); res[cn] = r
        out[n] = res
    return out

# ------------------------------------------------------------------ comparison: every number, nothing hidden
def flatten(R):
    """(key, value, unit, floor) list."""
    out = []
    out.append(("latency.samples", R.get("latency_samples"), "samples", None))
    for lvl, res in R.get("linear", {}).items():
        for cn, r in res.items():
            for f, m, p, g in zip(r["pts_hz"], r["mag_pts"], r["phase_pts"], r["gd_pts"]):
                out += [(f"linear.{lvl}dBFS.{cn}.mag@{f:g}Hz", m, "dB", None), (f"linear.{lvl}dBFS.{cn}.phase@{f:g}Hz", p, "deg", None),
                        (f"linear.{lvl}dBFS.{cn}.groupdelay@{f:g}Hz", g, "ms", None)]
    for t in R.get("tones", []):
        k = f"tones.{t['f']:g}Hz.{t['level']:g}dBFS"; fl = t["floor_dbc"]
        out += [(k + ".gain", t["gain_db"], "dB", None), (k + ".THD+N", t["thdn_db"], "dBc", fl)]
        for h in range(2, 10):
            if f"H{h}_dbc" in t: out.append((k + f".H{h}", t[f"H{h}_dbc"], "dBc", fl))
        if t.get("alias_dbc") is not None: out.append((k + ".aliasing", t["alias_dbc"], "dBc", fl))
    for t in R.get("thdn", []):
        k = f"thdn.{t['f']:g}Hz.{t['level']:g}dBFS"; out += [(k + ".THD+N", t["thdn_db"], "dBc", t["floor_dbc"]), (k + ".THD", t["thd_db"], "dBc", t["floor_dbc"]), (k + ".gain", t["gain_db"], "dB", None)]
    for t in R.get("imd", []):
        k = f"imd.{t['kind']}.{t['level']:g}dBFS"
        if t["kind"] == "smpte": out.append((k, t["imd_db"], "dBc", -130))
        else: out += [(k + ".d2", t["d2_db"], "dBc", -130), (k + ".d3", t["d3_db"], "dBc", -130)]
    for lvl, r in R.get("multitone", {}).items():
        for f, a, b, g in zip(r["bands_hz"], r["dist_floor_db"], r["noise_floor_db"], r["gain_db"]):
            out += [(f"multitone.{lvl}dBFS.between-lines(distortion+aliasing)@{f:g}Hz", a, "dBc", r["noise_floor_db"][0] if False else (b - 9 if b is not None else None)),
                    (f"multitone.{lvl}dBFS.between-lines(noise)@{f:g}Hz", b, "dBc", None), (f"multitone.{lvl}dBFS.gain@{f:g}Hz", g, "dB", None)]
    s = R.get("step")
    if s:
        for k in ("gain_low_db", "gain_high_db", "gain_after_db", "reduction_db", "overshoot_db"): out.append((f"step.{k[:-3]}", s[k], "dB", None))
        out += [("step.attack_ms", s["attack_ms"], "ms_rel", None), ("step.release_ms", s["release_ms"], "ms_rel", None)]
    for b in R.get("bursts", []):
        k = f"burst.{b['f']}Hz.{b['level']:g}dBFS"
        out += [(k + ".overshoot", b["overshoot_db"], "dB", None), (k + ".gain", b["gain_db"], "dB", None),
                (k + ".H3_first_50ms", b["h3_early_dbc"], "dBc", -110), (k + ".H3_settled", b["h3_settled_dbc"], "dBc", -110),
                (k + ".H2_first_50ms", b["h2_early_dbc"], "dBc", -110), (k + ".H2_settled", b["h2_settled_dbc"], "dBc", -110)]
    g = R.get("gate")
    if g:
        out += [("gate.open_level", g["open_dbfs"], "dB", None), ("gate.close_level", g["close_dbfs"], "dB", None), ("gate.hit_fall_40dB", g["hit_fall40_ms"], "ms_rel", None)]
        for lv, v, i in zip(g["levels"], g["step_gain_db"], range(len(g["levels"]))):
            out.append((f"gate.{'up' if i < len(g['levels']) // 2 else 'down'}.{lv:g}dBFS.gain", max(v, -80) if v is not None else None, "dB", None))
    x = R.get("crosstalk")
    if x:
        for key in ("L_to_R", "R_to_L"):
            for f, v, fl in zip(x["pts_hz"], x[key + "_db"], x[key + "_floor_db"]): out.append((f"crosstalk.{key}@{f:g}Hz", v, "dBc", fl))
        out += [("interaction.loud_L_moves_quiet_R", x["loudL_moves_R_db"], "dB", None), ("interaction.loud_L_turns_quiet_R", x["loudL_moves_R_deg"], "deg", None),
                ("interaction.loud_R_moves_quiet_L", x["loudR_moves_L_db"], "dB", None), ("interaction.loud_R_turns_quiet_L", x["loudR_moves_L_deg"], "deg", None)]
    return out

def _indexed_flatten(R):
    counts = {}
    out = []
    for k, v, u, f in flatten(R):
        occ = counts.get(k, 0)
        counts[k] = occ + 1
        ik = k if occ == 0 else f"{k}#{occ}"
        out.append((ik, k, v, u, f))
    return out

def compare(Rr, Rc, cfg, spread=None):
    th = cfg["threshold"]; out = []; skipped = 0; fr = {ik: (v, u, f) for ik, k, v, u, f in _indexed_flatten(Rr)}
    for ik, k, vc, u, fc in _indexed_flatten(Rc):
        if ik not in fr: continue
        vr, _, frr = fr[ik]
        if vr is None and vc is None: continue
        note = ""
        if u == "dBc":
            floor = max([v for v in (frr, fc, cfg["min_dbc"]) if v is not None], default=-200)
            if (vr is None or vr <= floor) and (vc is None or vc <= floor): skipped += 1; continue
            if vr is None or vr < floor: vr, note = floor, "reference below floor"
            if vc is None or vc < floor: vc, note = floor, "candidate below floor"
        if vr is None or vc is None:
            out.append(dict(key=k, ref=vr, cand=vc, diff=None, unit=u, note="only one side has a value")); continue
        d = vc - vr
        if u == "deg": d = (d + 180) % 360 - 180
        sp = (spread or {}).get(ik, (spread or {}).get(k, 0.0)) or 0.0
        lim = {"dB": th, "dBc": th, "deg": cfg["deg_threshold"], "ms": cfg["gd_threshold_ms"], "samples": 0.5}.get(u, th) + sp
        if u == "ms_rel": bad = abs(d) > max(0.2 * abs(vr), 0.5)
        else: bad = abs(d) > lim
        if bad: out.append(dict(key=k, ref=r1(vr, 3), cand=r1(vc, 3), diff=r1(d, 3), unit=u.replace("_rel", ""), note=note + (f" (take-to-take spread {sp:.2f})" if sp else "")))
    def sev(e):
        if e["diff"] is None: return 1e9
        if e["unit"] == "deg": return abs(e["diff"]) / 5
        if e["unit"] == "ms": return abs(e["diff"]) / max(abs(e["ref"] or 1), 0.05) * 3
        if e["unit"] == "samples": return abs(e["diff"]) * 3
        return abs(e["diff"])
    for key, a, b in (("step.gain_trace_rms", (Rr.get("step") or {}).get("trace_db"), (Rc.get("step") or {}).get("trace_db")),
                      ("gate.gain_trace_rms", (Rr.get("gate") or {}).get("trace_db"), (Rc.get("gate") or {}).get("trace_db"))):
        if a and b:
            m = min(len(a), len(b)); d = np.array([(q or 0) - (p or 0) for p, q in zip(a[:m], b[:m])]); v = float(np.sqrt(np.mean(d * d)))
            if v > th: out.append(dict(key=key, ref=0.0, cand=r1(v, 3), diff=r1(v, 3), unit="dB", note="RMS difference of the gain-over-time curves"))
    out.sort(key=sev, reverse=True)
    return out, skipped

def spread_from_takes(R1, R2):
    a = {ik: v for ik, _, v, _, _ in _indexed_flatten(R1)}
    b = {ik: v for ik, _, v, _, _ in _indexed_flatten(R2)}
    return {ik: abs(a[ik] - b[ik]) for ik in a if ik in b and a[ik] is not None and b[ik] is not None}

# ------------------------------------------------------------------ plots
def make_plots(out, res, names, cfg):
    devs = [r for r in ("ref", "cand") if r in res]; col = {"ref": P.REF, "cand": P.CAND}; dash = {"ref": False, "cand": True}
    lab = {r: f"{'reference' if r == 'ref' else 'candidate'}: {names[r]}" for r in devs}; files = []
    def fig(name, panels, cols, title, **kw):
        p = os.path.join(out, name); P.figure(p, panels, cols, title, **kw); files.append(name)
    # linear
    pans = []
    for lvl in cfg["sweep_levels"]:
        for what, key, unit in (("Magnitude", "mag_db", "dB"), ("Phase", "phase_deg", "deg"), ("Group delay", "gd_ms", "ms")):
            p = P.Panel(f"{what}, sweep {lvl:g} dBFS (L)", "Hz", unit, logx=True, xlim=(20, 20000))
            for r in devs:
                L = res[r]["t1"]["linear"].get(f"{lvl:g}", {}).get("L")
                if L: p.line(L["fine_hz"], L[key], col[r], dash[r], lab[r])
            pans.append(p)
    fig("01-linear-response.png", pans, 3, "Linear response: magnitude, phase, group delay", subtitle="Latency: " + ", ".join(f"{lab[r]} {res[r]['t1']['latency_samples']} samples" for r in devs))
    # harmonics: rows = levels, cols = H2..H9
    if "tones" in res[devs[0]]["t1"]:
        pans = []
        for lvl in cfg["levels"]:
            for h in range(2, 10):
                p = P.Panel(f"H{h}  @ {lvl:g} dBFS", "Hz", "dBc", logx=True, xlim=(15, 20000))
                for r in devs:
                    rows = [t for t in res[r]["t1"]["tones"] if t["level"] == lvl and f"H{h}_dbc" in t]
                    p.line([t["f"] for t in rows], [t[f"H{h}_dbc"] for t in rows], col[r], dash[r], lab[r] if h == 2 else None, marker=True)
                    p.line([t["f"] for t in rows], [t["floor_dbc"] for t in rows], (200, 200, 200) if r == "ref" else (235, 200, 180), True, None, 1)
                pans.append(p)
        fig("02-harmonics-grid.png", pans, 8, "Harmonics H2-H9 on pure tones (frequency x level)", pw=300, ph=220,
            subtitle="Dots = harmonic level re the fundamental. Thin dashed = each side's measurement floor.")
        if len(devs) == 2:
            maps = []
            for h in range(2, 10):
                vals = []
                for lvl in cfg["levels"]:
                    row = []
                    for f in cfg["freqs"]:
                        a = next((t for t in res["ref"]["t1"]["tones"] if t["f"] == f and t["level"] == lvl), None); b = next((t for t in res["cand"]["t1"]["tones"] if t["f"] == f and t["level"] == lvl), None)
                        if not a or not b or f"H{h}_dbc" not in a: row.append(None); continue
                        fl = max(a["floor_dbc"], b["floor_dbc"], cfg["min_dbc"]); va, vb = max(a[f"H{h}_dbc"], fl), max(b[f"H{h}_dbc"], fl)
                        row.append(None if va <= fl and vb <= fl else vb - va)
                    vals.append(row)
                maps.append(dict(title=f"H{h}: candidate minus reference", rows=[f"{l:g} dBFS" for l in cfg["levels"]], cols=[P._fmt_hz(f) for f in cfg["freqs"]], values=vals))
            P.heatmaps(os.path.join(out, "03-harmonics-difference.png"), "Harmonic differences, every frequency x level", maps,
                       subtitle=f"{lab['cand']}  vs  {lab['ref']}"); files.append("03-harmonics-difference.png")
    # THD+N
    if "thdn" in res[devs[0]]["t1"]:
        pans = []
        for f in (1000, 100):
            for key, nm in (("thdn_db", "THD+N"), ("thd_db", "THD (H2-H9)"), ("gain_db", "Gain")):
                p = P.Panel(f"{nm} vs level, {f} Hz", "input dBFS", "dB" if key == "gain_db" else "dBc")
                for r in devs:
                    rows = [t for t in res[r]["t1"]["thdn"] if t["f"] == f]; p.line([t["level"] for t in rows], [t[key] for t in rows], col[r], dash[r], lab[r], marker=True)
                pans.append(p)
        fig("04-thdn-vs-level.png", pans, 3, "THD+N, THD and gain against level")
    # IMD + bursts + interaction as dot panels
    pans = []
    if "imd" in res[devs[0]]["t1"]:
        for kind, key in (("smpte", "imd_db"), ("ccif", "d2_db"), ("ccif", "d3_db")):
            p = P.Panel(f"IMD {kind.upper()} {key.split('_')[0] if kind == 'ccif' else ''}", "peak dBFS", "dBc")
            for r in devs:
                rows = [t for t in res[r]["t1"]["imd"] if t["kind"] == kind]; p.line([t["level"] for t in rows], [t[key] for t in rows], col[r], dash[r], lab[r], marker=True)
            pans.append(p)
    if "bursts" in res[devs[0]]["t1"]:
        for key, nm in (("overshoot_db", "Burst overshoot (first 30 ms vs settled peak)"), ("h3_early_dbc", "Burst H3, first 50 ms"), ("h3_settled_dbc", "Burst H3, settled")):
            p = P.Panel(nm, "burst Hz", "dB", xticks=[40, 100])
            for r in devs:
                rows = res[r]["t1"]["bursts"]; p.line([b["f"] for b in rows], [b[key] for b in rows], col[r], dash[r], lab[r], marker=True)
            pans.append(p)
    if pans: fig("05-imd-and-bursts.png", pans, 3, "Intermodulation and burst transients")
    # multitone
    pans = []
    for lvl in cfg["mt_levels"]:
        p = P.Panel(f"Multitone {lvl:g} dBFS: between-line floor (dB re a line)", "Hz", "dB", logx=True, xlim=(20, 20000))
        p2 = P.Panel(f"Multitone {lvl:g} dBFS: gain at the lines", "Hz", "dB", logx=True, xlim=(20, 20000))
        for r in devs:
            m = res[r]["t1"]["multitone"].get(f"{lvl:g}")
            if not m: continue
            p.line(m["between_hz"], m["between_db"], col[r], dash[r], lab[r]); p.line(m["bands_hz"], m["noise_floor_db"], col[r], True, None, 1, marker=True)
            p2.line(m["line_hz"], m["line_gain_db"], col[r], dash[r], lab[r])
        p.note("thin + dots = non-repeating noise per octave"); pans += [p, p2]
    if pans: fig("06-multitone-floor.png", pans, 2, "Multitone: the floor between the lines (distortion, aliasing, noise)", pw=560)
    # step
    if "step" in res[devs[0]]["t1"]:
        pans = []
        for t0, t1, nm in ((0.9, 2.0, "Step up (attack)"), (1.95, 4.0, "Step down (release)"), (0.98, 1.08, "Step up, first 100 ms")):
            p = P.Panel(f"{nm}: gain over time", "s", "dB")
            for r in devs:
                s = res[r]["t1"]["step"]; tt = np.array(s["trace_t"]); g = np.array([v if v is not None else np.nan for v in s["trace_db"]]); m = (tt >= t0) & (tt <= t1)
                p.line(tt[m], g[m], col[r], dash[r], lab[r])
            pans.append(p)
        fig("07-step-response.png", pans, 3, "Step response, 1 kHz, " + f"{cfg['step_levels'][0]:g} -> {cfg['step_levels'][1]:g} dBFS")
    # crosstalk
    if "crosstalk" in res[devs[0]]["t1"]:
        pans = []
        for key in ("L_to_R", "R_to_L"):
            p = P.Panel(f"Crosstalk {key.replace('_', ' ')}", "Hz", "dB", logx=True, xlim=(20, 20000))
            for r in devs:
                x = res[r]["t1"]["crosstalk"]; p.line(x["pts_hz"], x[key + "_db"], col[r], dash[r], lab[r], marker=True); p.line(x["pts_hz"], x[key + "_floor_db"], col[r], True, None, 1)
            pans.append(p)
        fig("08-crosstalk.png", pans, 2, "Channel crosstalk (thin dashed = floor)", pw=520)
    # gate
    if "gate" in res[devs[0]]["t1"]:
        p1 = P.Panel("Gate: gain over time (staircase up/down in 2 dB steps, then loud/quiet x3)", "s", "dB"); p2 = P.Panel("Gate: gain at each step", "input dBFS", "dB")
        p3 = P.Panel("Decaying 150 Hz hit: output level", "ms", "dBFS")
        for r in devs:
            g = res[r]["t1"]["gate"]; p1.line(np.arange(len(g["trace_db"])) / 1000, g["trace_db"], col[r], dash[r], lab[r])
            n = len(g["levels"]) // 2; p2.line(g["levels"][:n], g["step_gain_db"][:n], col[r], dash[r], lab[r], marker=True); p2.line(g["levels"][n:], g["step_gain_db"][n:], col[r], True, None, 1)
            p3.line(np.arange(len(g["hit_trace_db"])), g["hit_trace_db"], col[r], dash[r], lab[r])
        g0 = res[devs[0]]["t1"]["gate"]; p3.line(np.arange(len(g0["hit_in_db"])), g0["hit_in_db"], (170, 170, 170), True, "input", 1)
        p2.note("thick = going up, thin = coming down"); fig("10-gate.png", [p1, p2, p3], 3, "Gate / expander: staircase and decaying hits", pw=520)
    # nulls
    pans = []
    for n in ("music",) + tuple(f"multitone_{l:g}" for l in cfg["mt_levels"][:1]):
        p = P.Panel(f"Null by octave: {n} (L)", "Hz", "dB", logx=True, xlim=(25, 20000))
        if "pair_nulls" in res and n in res["pair_nulls"] and "L" in res["pair_nulls"][n]:
            q = res["pair_nulls"][n]["L"]; p.line(q["bands_hz"], q["band_null_db"], P.CAND, False, "candidate vs reference", marker=True)
        for r in devs:
            q = res[r].get("repeat", {}).get(n, {}).get("L")
            if q: p.line(q["bands_hz"], q["band_null_db"], col[r], True, f"{'reference' if r == 'ref' else 'candidate'} take 1 vs take 2", 1, marker=True)
        pans.append(p)
    fig("09-nulls.png", pans, 2, "Nulls: candidate vs reference, and each side against itself", pw=560)
    return files

# ------------------------------------------------------------------ run
class Log:
    def __init__(s, path): s.path = path; s.f = open(path, "a")
    def __call__(s, m): line = time.strftime("%H:%M:%S ") + m; print(line, flush=True); s.f.write(line + "\n"); s.f.flush()

def default_cfg(a, rate):
    return dict(rate=rate, sweep_levels=a.sweep_levels, freqs=a.freqs, levels=a.levels, thdn_levels=list(dict.fromkeys(list(range(-40, 0, 3)) + [-1])),
                imd_levels=a.imd_levels, mt_levels=a.mt_levels, step_levels=a.step_levels, xt_level=-12, settle=a.settle, music=a.music,
                music_seconds=a.music_seconds, music_peak=a.music_peak, threshold=a.threshold, deg_threshold=a.deg_threshold,
                gd_threshold_ms=a.gd_threshold_ms, null_gap=a.null_gap, min_dbc=a.min_dbc, level_offset_db=0.0)

def run(a):
    os.makedirs(a.out, exist_ok=True); claim_out(a.out); log = Log(os.path.join(a.out, "run.log"))
    slot = take_slot(log, a.max_parallel, a.hw_wait_min)   # held until this process ends
    devs = {"ref": Device(a.ref, "ref", a)}
    if a.cand: devs["cand"] = Device(a.cand, "cand", a)
    any_hw = any(d.is_hw for d in devs.values())
    if any_hw and os.name == "nt":
        raise SystemExit("Hardware loopback requires the macOS BusCapture helper.")
    rate = a.rate or (44100 if any_hw else 48000)
    cfg = default_cfg(a, rate); log(f"AIM Benchmark {VERSION}: ref={a.ref} cand={a.cand} rate={rate} out={a.out}")
    hwq = None
    if any_hw:
        if a.levels and max(a.levels) > -1: raise SystemExit("hardware: levels above -1 dBFS are refused (BusCapture cap)")
        hwq = HardwareQueue(log, a.out, a.hw_wait_min); hwq.acquire(); atexit.register(hwq.release)
        hw_lock_check(log); cfg["level_offset_db"] = hw_preflight(devs, rate, a.out, log)
        cfg["lat_hint"] = 855
    S = build_stimuli(cfg); sd = os.path.join(a.out, "stimuli"); os.makedirs(sd, exist_ok=True)
    stale = set()
    for n, st in S.items():
        p = os.path.join(sd, n + ".wav")
        if os.path.exists(p):
            old, _ = read_wav(p)
            if old.shape != st.audio().shape or np.max(np.abs(old - st.audio().astype(np.float32))) > 0: stale.add(n); log(f"test signal {n} changed: its old renders are redone")
        if not os.path.exists(p) or n in stale: write_wav(p, st.audio(), rate)
    total = sum(len(st.audio()) for st in S.values()) / rate; log(f"{len(S)} test signals, {total:.0f} s each take")
    rep = REPEAT_SET(cfg, S); files = {}
    for r, d in devs.items():
        od = os.path.join(a.out, r); os.makedirs(od, exist_ok=True); files[r] = {}
        jobs = []
        for n in stale:
            for t in ("t1", "t2"):
                for q in (os.path.join(od, f"{n}_{t}.wav"), os.path.join(od, f"{n}_{t}-receipt.json")):
                    if os.path.exists(q) and d.kind != "dir": os.remove(q)
        for n in S:
            files[r][n] = {"t1": os.path.join(od, f"{n}_t1.wav")}; jobs.append((os.path.join(sd, n + ".wav"), files[r][n]["t1"]))
        for n in rep:
            files[r][n]["t2"] = os.path.join(od, f"{n}_t2.wav"); jobs.append((os.path.join(sd, n + ".wav"), files[r][n]["t2"]))
        log(f"rendering {r} ({d.kind}): {len(jobs)} files"); t0 = time.time(); d.render(jobs, rate, log); log(f"  done in {time.time() - t0:.0f} s")
        if hwq and not any(v.is_hw for k, v in devs.items() if k != r and k not in files): hwq.release(); log("audio interface released")
    res = {}
    for r, d in devs.items():
        log(f"analysing {r}"); R1 = analyse_device(d, S, files[r], cfg, "t1"); R2 = analyse_device(d, S, {n: v for n, v in files[r].items() if "t2" in v}, cfg, "t2")
        rp = pair_nulls(S, {n: v["t1"] for n, v in files[r].items() if "t2" in v}, {n: v["t2"] for n, v in files[r].items() if "t2" in v}, d, d, rate, R1["latency_samples"], R1["latency_samples"], fine=False)
        res[r] = dict(device=d.describe(), t1=R1, repeat=rp, spread=spread_from_takes(R1, R2), receipts=d.receipts)
    diffs, skipped = [], 0
    if "cand" in res:
        sp = {k: max(res["ref"]["spread"].get(k, 0), res["cand"]["spread"].get(k, 0)) for k in set(res["ref"]["spread"]) | set(res["cand"]["spread"])}
        diffs, skipped = compare(res["ref"]["t1"], res["cand"]["t1"], cfg, sp)
        res["pair_nulls"] = pair_nulls(S, {n: v["t1"] for n, v in files["ref"].items()}, {n: v["t1"] for n, v in files["cand"].items()}, devs["ref"], devs["cand"], rate,
                                       res["ref"]["t1"]["latency_samples"], res["cand"]["t1"]["latency_samples"])
        for n, chs in res["pair_nulls"].items():
            if not (n == "music" or n.startswith("multitone")): continue
            for cn, q in chs.items():
                fl = res["ref"]["repeat"].get(n, {}).get(cn, {})
                for i, (fb, v) in enumerate(zip(q["bands_hz"], q["band_null_db"])):
                    f0 = fl.get("band_null_db", [None] * 10)[i] if fl else None; gap = v - max(f0 if f0 is not None else -120, -120)
                    # a band is listed when it is well above the floor AND worse than the whole-signal null (that is where a null hides it)
                    if v is not None and gap > cfg["null_gap"] and v > -100 and v > (q["null_db"] or -200) + 6:
                        diffs.append(dict(key=f"null.{n}.{cn}@{fb:g}Hz", ref=r1(f0), cand=r1(v), diff=r1(v - q["null_db"]), unit="dB worse than the whole null",
                                          note=f"band null {v} dB vs whole-signal null {q['null_db']} dB; reference take-to-take {r1(f0)} dB"))
    names = {r: d.short_name() for r, d in devs.items()}
    summary = summarise(res, diffs, skipped, cfg, names)
    J = dict(bench=VERSION, time=time.strftime("%Y-%m-%dT%H:%M:%S%z"), out=a.out, config={k: v for k, v in cfg.items()}, names=names, summary=summary,
             differences=diffs, results=res, signals={n: {k: v for k, v in st.meta.items() if k not in ("env",)} for n, st in S.items()})
    json.dump(J, open(os.path.join(a.out, "bench.json"), "w"), indent=1, default=lambda o: None)
    log("plotting"); J["plots"] = make_plots(a.out, res, names, cfg)
    json.dump(J, open(os.path.join(a.out, "bench.json"), "w"), indent=1, default=lambda o: None)
    write_summary_md(a.out, J)
    try:
        import report_html as RH; RH.write_report_html(a.out)
    except Exception as _re:
        log(f"report.html skipped: {_re}")
    log(f"DONE: {len(diffs)} differences over threshold; {a.out}/bench.json")
    return J

def hw_preflight(devs, rate, out, log):
    """Measure the hardware gain at -6 dBFS and lower every level so the loudest return stays under -2 dBFS."""
    d = next(v for v in devs.values() if v.is_hw); pd = os.path.join(out, "preflight"); os.makedirs(pd, exist_ok=True)
    t = np.arange(rate) / rate; x = np.concatenate([np.zeros(rate // 4), 10 ** (-18 / 20) * np.sin(2 * np.pi * 1000 * t), 10 ** (-6 / 20) * np.sin(2 * np.pi * 1000 * t), np.zeros(rate)])
    p = os.path.join(pd, "preflight.wav"); write_wav(p, np.stack([x, x], 1), rate); o = os.path.join(pd, "preflight_t1.wav")
    d.render([(p, o)], rate, log); y = d.load(o)
    def g(a): s = y[a + 855 + rate // 2: a + 855 + rate, 0]; return db(np.sqrt(2) * np.std(s) / 10 ** (-6 / 20)) if a else 0
    g18 = db(np.sqrt(2) * np.std(y[rate // 4 + 855 + rate // 2: rate // 4 + 855 + rate, 0]) / 10 ** (-18 / 20)); g6 = db(np.sqrt(2) * np.std(y[rate // 4 + rate + 855 + rate // 2: rate // 4 + 2 * rate + 855, 0]) / 10 ** (-6 / 20))
    off = min(0.0, -2.0 - max(g6, g18) - (-1.0)); log(f"preflight: hardware gain {g18:+.2f} dB at -18, {g6:+.2f} dB at -6 dBFS -> level offset {off:+.2f} dB")
    return round(off, 2)

def summarise(res, diffs, skipped, cfg, names):
    s = dict(threshold_db=cfg["threshold"], differences_over_threshold=len(diffs), compared_below_floor_skipped=skipped)
    by = {}
    for d in diffs:
        t = d["key"].split(".")[0]; by.setdefault(t, []).append(d)
    s["by_test"] = {t: dict(count=len(v), worst=v[0]["key"], worst_diff=v[0]["diff"], unit=v[0]["unit"]) for t, v in by.items()}
    for r in res:
        if r in ("ref", "cand"):
            rp = res[r]["repeat"]; s[f"{r}_take_to_take_null_db"] = {n: q.get("L", {}).get("null_db") for n, q in rp.items()}
            s[f"{r}_latency_samples"] = res[r]["t1"]["latency_samples"]
    if "pair_nulls" in res: s["cand_vs_ref_null_db"] = {n: dict(raw=q.get("L", {}).get("null_db"), gain_matched=q.get("L", {}).get("gain_matched_null_db"), level_diff_db=q.get("L", {}).get("level_diff_db")) for n, q in res["pair_nulls"].items()}
    return s

def write_summary_md(out, J):
    s = J["summary"]; L = [f"# AIM Benchmark {J['bench']} - {J['time']}", "", f"Reference: `{J['results']['ref']['device']['spec']}`  "]
    if "cand" in J["results"]: L.append(f"Candidate: `{J['results']['cand']['device']['spec']}`  ")
    L += [f"Rate {J['config']['rate']} Hz, level offset {J['config']['level_offset_db']:+g} dB. Threshold {s['threshold_db']} dB (phase {J['config']['deg_threshold']} deg).", ""]
    L += ["## Nulls", "| test | cand vs ref | gain-matched | level diff | ref take vs take | cand take vs take |", "|---|---|---|---|---|---|"]
    for n in sorted(set(s.get("cand_vs_ref_null_db", {})) | set(s.get("ref_take_to_take_null_db", {}))):
        c = s.get("cand_vs_ref_null_db", {}).get(n, {}); L.append(f"| {n} | {c.get('raw')} | {c.get('gain_matched')} | {c.get('level_diff_db')} | {s.get('ref_take_to_take_null_db', {}).get(n)} | {s.get('cand_take_to_take_null_db', {}).get(n)} |")
    L += ["", f"## Differences over the threshold: {s['differences_over_threshold']} (pairs where both sides sat below the floor: {s['compared_below_floor_skipped']}, skipped)", ""]
    if s.get("by_test"):
        L += ["| test | count | worst | diff |", "|---|---|---|---|"] + [f"| {t} | {v['count']} | {v['worst']} | {v['worst_diff']} {v['unit']} |" for t, v in s["by_test"].items()]
    L += ["", "### Top 40", "| key | ref | cand | diff | unit | note |", "|---|---|---|---|---|---|"]
    for d in J["differences"][:40]: L.append(f"| {d['key']} | {d['ref']} | {d['cand']} | {d['diff']} | {d['unit']} | {d['note']} |")
    L += ["", "Plots: " + ", ".join(J.get("plots", [])), ""]
    open(os.path.join(out, "SUMMARY.md"), "w").write("\n".join(L))

# ------------------------------------------------------------------ self-test
def selftest(a):
    """Known devices with known answers. Each check prints PASS/FAIL; the run fails if any check fails."""
    base = a.out; os.makedirs(base, exist_ok=True); ok = True; res = []
    def go(name, ref, cand, **kw):
        ns = argparse.Namespace(**vars(a)); ns.out = os.path.join(base, name); ns.ref, ns.cand = ref, cand; ns.rate = 48000
        for k, v in kw.items(): setattr(ns, k, v)
        return run(ns)
    def check(name, cond, detail):
        nonlocal ok; ok &= bool(cond); res.append(f"{'PASS' if cond else 'FAIL'}  {name}: {detail}"); print(res[-1], flush=True)
    J = go("identity", "builtin:identity", "builtin:identity")
    check("identity vs identity", len(J["differences"]) == 0, f"{len(J['differences'])} differences, latency {J['summary']['ref_latency_samples']}")
    t = J["results"]["ref"]["t1"]; l = t["linear"]["-30"]["L"]
    check("identity response flat", max(abs(v) for v in l["mag_pts"] if v is not None) < 0.02, f"max {max(abs(v) for v in l['mag_pts'] if v is not None):.4f} dB")
    check("identity harmonics at floor", all(r.get("H3_dbc") is None or r["H3_dbc"] < -100 for r in t["tones"]), f"worst H3 {max(r['H3_dbc'] for r in t['tones'] if r.get('H3_dbc') is not None):.1f} dBc")
    J = go("delay", "builtin:identity", "builtin:delay:3")
    check("3-sample delay found", abs(J["summary"]["cand_latency_samples"] - 3) < 0.05 and any(d["key"] == "latency.samples" for d in J["differences"]), f"cand latency {J['summary']['cand_latency_samples']}")
    check("delay is not called a sound difference", all(not d["key"].startswith(("tones", "thdn")) for d in J["differences"]), f"{[d['key'] for d in J['differences']][:4]}")
    J = go("tanh", "builtin:identity", "builtin:tanh:2")
    t = J["results"]["cand"]["t1"]["tones"]; r = next(x for x in t if x["f"] == 1000 and x["level"] == -6)
    A = 2 * 10 ** (-6 / 20); c = np.polynomial.chebyshev.chebfit(np.cos(np.linspace(0, np.pi, 4001)), np.tanh(A * np.cos(np.linspace(0, np.pi, 4001))), 9); h3 = db(c[3] / c[1])
    check("tanh H3 matches theory", abs(r["H3_dbc"] - h3) < 0.3, f"measured {r['H3_dbc']} dBc, theory {h3:.2f}")
    check("tanh has no even harmonics", r["H2_dbc"] < -100 or r["H2_dbc"] <= r["floor_dbc"] + 3, f"H2 {r['H2_dbc']} floor {r['floor_dbc']}")
    check("tanh 15 kHz aliasing seen", any(x["f"] == 15000 and x["alias_dbc"] is not None and x["alias_dbc"] > -60 for x in t), "alias " + str([x["alias_dbc"] for x in t if x["f"] == 15000]))
    check("tanh listed as harmonic differences", any(".H3" in d["key"] for d in J["differences"]), f"{J['summary']['by_test']}")
    J = go("xtalk", "builtin:identity", "builtin:xtalk:-40")
    x = J["results"]["cand"]["t1"]["crosstalk"]; v = [q for q in x["L_to_R_db"] if q is not None]
    check("-40 dB crosstalk measured", abs(np.median(v) + 40) < 0.2, f"median {np.median(v):.2f} dB")
    J = go("noise", "builtin:noise:-90", "builtin:noise:-90")
    tt = J["summary"]["ref_take_to_take_null_db"]
    noise_floor = tt.get("music", tt.get("multitone_-18"))
    check("noise device: take-to-take floor seen", noise_floor is not None and noise_floor > -80, f"{tt}")
    J = go("hp", "builtin:identity", "builtin:hp:40")
    l = J["results"]["cand"]["t1"]["linear"]["-30"]["L"]; m20 = l["mag_pts"][0]; th = 20 * math.log10(20 / math.hypot(20, 40))
    check("40 Hz high-pass at 20 Hz", abs(m20 - th) < 0.3, f"{m20} dB, theory {th:.2f}")
    gd = l["gd_pts"][l["pts_hz"].index(40.0)]; gth = 1000 * (1 / (2 * np.pi * 40)) * 1 / (1 + 1)  # 1st-order HP at its corner: tau/2
    check("high-pass group delay at 40 Hz", gd is not None and abs(gd - gth) < 0.03 * gth, f"{gd} ms, theory {gth:.3f}")
    # 0.2.0: the fitters must find settings we already know
    def fitrun(name, *args):
        o = os.path.join(base, name); r = subprocess.run([sys.executable, os.path.abspath(__file__), *args, "--out", o, "--no-verify", "--rate", "48000"], capture_output=True, text=True)
        if r.returncode: print(r.stderr[-1500:])
        return o
    def chainfile(name, d): p = os.path.join(base, name + ".json"); json.dump(d, open(p, "w")); return p
    eqref = chainfile("eq-ref", {"blocks": [{"type": "highpass", "freq": 30, "order": 2}, {"type": "bell", "freq": 120, "gain_db": 3, "q": 1.2}, {"type": "highshelf", "freq": 8000, "gain_db": -2, "q": 0.7}, {"type": "gain", "db": 1.5}]})
    o = fitrun("fit-eq", "fit-eq", "--ref", f"chain:{eqref}", "--cand", "builtin:identity"); c = json.load(open(os.path.join(o, "fitted-chain.json")))["blocks"]
    bell = [b for b in c if b["type"] == "bell"]
    check("fit-eq finds the 120 Hz bell", bell and abs(bell[0]["freq"] - 120) < 3 and abs(bell[0]["gain_db"] - 3) < 0.1 and abs(bell[0]["q"] - 1.2) < 0.08, K.describe({"blocks": c}))
    phref = chainfile("ph-ref", {"blocks": [{"type": "delay", "samples": 3.6}, {"type": "allpass2", "freq": 1500, "q": 2.5}, {"type": "allpass1", "freq": 200}]})
    o = fitrun("fit-phase", "fit-eq", "--phase", "--ref", f"chain:{phref}", "--cand", "builtin:identity"); c = json.load(open(os.path.join(o, "fitted-chain.json")))["blocks"]
    d = [b for b in c if b["type"] == "delay"]; ap = [b for b in c if b["type"] == "allpass2"]
    check("fit-eq --phase finds delay + allpasses", d and abs(d[0]["samples"] - 3.6) < 0.05 and ap and abs(ap[0]["freq"] - 1500) < 15, K.describe({"blocks": c}))
    hr = chainfile("h-ref", {"blocks": [{"type": "saturate", "table": [{"level_dbfs": -30, "h2_dbc": -70, "h3_dbc": -62}, {"level_dbfs": -1, "h3_dbc": -22, "h8_dbc": -80, "h9_dbc": -66}]}]})
    o = fitrun("fit-harm", "fit-harmonics", "--ref", f"chain:{hr}", "--cand", "builtin:identity"); c = json.load(open(os.path.join(o, "fitted-chain.json")))["blocks"][0]["table"]
    top = max(c, key=lambda r: r["level_dbfs"])
    check("fit-harmonics finds H8/H9 at -1 dBFS", abs(top.get("h9_dbc", 0) + 66) < 0.2 and abs(top.get("h8_dbc", 0) + 80) < 0.2, str(top))
    cr = chainfile("c-ref", {"blocks": [{"type": "comp", "threshold_db": -26, "ratio": 5, "knee_db": 4, "attack_ms": 8, "release_ms": 180, "makeup_db": 3}]})
    ct = chainfile("c-tpl", {"blocks": [{"type": "comp", "threshold_db": -26, "ratio": 5, "knee_db": 4, "makeup_db": 3, "attack_ms": {"fit": [0.1, 100], "log": True}, "release_ms": {"fit": [10, 2000], "log": True}}]})
    o = fitrun("fit-comp", "fit", "--ref", f"chain:{cr}", "--chain", ct, "--targets", "dynamics", "--iters", "80"); c = json.load(open(os.path.join(o, "fitted-chain.json")))["blocks"][0]
    check("fit finds compressor attack/release", abs(c["attack_ms"] - 8) < 0.5 and abs(c["release_ms"] - 180) < 10, f"attack {c['attack_ms']:.2f} ms, release {c['release_ms']:.1f} ms")
    open(os.path.join(base, "SELFTEST.txt"), "w").write("\n".join(res) + f"\n{'ALL PASS' if ok else 'FAILED'}\n")
    print("ALL PASS" if ok else "FAILED"); return 0 if ok else 1

LOOK_MODES = {"vectorize": "vector", "shape": "shape", "light": "light", "look": "picture_review", "review": "picture_review_local", "parts": "parts", "layout": "layout_audit", "states": "states"}   # 0.5.0+0.10.0: picture tools (look/)

def main():
    if len(sys.argv) > 1 and sys.argv[1] in (
        "ui-resize", "ui-popups", "eq-filter-behavior", "ui-brand-hygiene",
        "ui-spectrum", "ui-waveform", "ui-presets-standard", "ui-chrome-standard",
        "ui-value-formatting", "ui-section-consistency", "ui-text-alignment", "ui-control-readouts", "ref-parity",
    ):
        sys.path.insert(0, os.path.join(HERE, "look")); import ui_standards as US
        fn = {
            "ui-resize": US.main_ui_resize, "ui-popups": US.main_ui_popups, "eq-filter-behavior": US.main_eq_filter,
            "ui-brand-hygiene": US.main_brand_hygiene, "ui-spectrum": US.main_ui_spectrum, "ui-waveform": US.main_ui_waveform,
            "ui-presets-standard": US.main_ui_presets_standard, "ui-chrome-standard": US.main_ui_chrome_standard,
            "ui-value-formatting": US.main_ui_value_formatting, "ui-section-consistency": US.main_ui_section_consistency,
            "ui-text-alignment": US.main_ui_text_alignment, "ui-control-readouts": US.main_ui_control_readouts, "ref-parity": US.main_ref_parity,
        }[sys.argv[1]]
        sys.exit(fn(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "doctor":     # Opening-state baseline and per-module audit
        import doctor as DOC; sys.exit(DOC.main_doctor(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "aliasing":   # 0.12.5: anti-aliasing + Oversampling / ALIAS SHIFT audit
        import doctor as DOC; sys.exit(DOC.main_aliasing(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "limiter-stress":  # 0.12.0: Limiter saturation / IMD / true-peak stress bench
        import doctor as DOC; sys.exit(DOC.main_limiter_stress(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "sweep":      # 0.10.0: multi-point parameter sweep
        import sweep_mod as SM; SM.cmd_sweep(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == "mod":        # 0.10.0: LFO + envelope follower measurement
        import sweep_mod as SM; SM.cmd_mod(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == "export-signalflow":  # 0.10.0: Plugin UI Maker bridge
        import signalflow_export as SFE; SFE.main(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == "ab-player":          # 0.12.6: standardized offline A/B match listener
        import ab_player as ABP; sys.exit(ABP.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "perceptual":         # 0.13.0: 24-Bark perceptual audibility & masking audit
        import perceptual as PCP; sys.exit(PCP.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "scope":              # 0.14.1: real-audio & sidechain bipolar oscilloscope
        import scope as SCP; sys.exit(SCP.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "bounce-match":       # 0.14.2: 5-point real-audio Reference Bounce Pack & bit-match sweep
        import bounce_match as BM; sys.exit(BM.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "mcp":                # 0.13.0: zero-dependency stdio MCP server
        import mcp_server as MCP; sys.exit(MCP.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "report-html":        # 0.10.0/0.12.6: offline HTML A/B report
        import report_html as RH; RH.main(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == "gate":       # 0.9.0: the install gate
        sys.path.insert(0, os.path.join(HERE, "gate")); import gate as GT; sys.exit(GT.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] in ("bpb", "pack", "unpack"):   # 0.8.0: tufazip's method on a Mac
        sys.path.insert(0, os.path.join(HERE, "models")); import lm as LM; sys.exit(LM.main(sys.argv[1], sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "models":     # 0.8.0: model versions, % right vs seconds
        sys.path.insert(0, os.path.join(HERE, "models")); import chart as CH; CH.main(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == "code":       # 0.7.0: where in our code (Graphify, bundled)
        sys.path.insert(0, os.path.join(HERE, "code")); import where as W; W.main(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == "rea":        # 0.7.0: REA, bundled, Ghidra provider by default
        sys.path.insert(0, os.path.join(HERE, "deep")); import rea as RE; sys.exit(RE.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "job":        # 0.7.0: small check file in, short result out
        import job as JOB; sys.exit(JOB.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "validate":   # 0.6.0: pluginval (bundled) + auval
        import validate as VAL; VAL.main(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == "deep":     # 0.6.0: Ghidra deep read, bundled (deep/)
        sys.path.insert(0, os.path.join(HERE, "deep")); import ghidra as G; G.main(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == "decode":   # 0.14.0: fast Rust decode/decompile via Zword
        sys.path.insert(0, os.path.join(HERE, "deep")); import zword_decode as ZD; sys.exit(ZD.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] in LOOK_MODES:
        import importlib; sys.path.insert(0, os.path.join(HERE, "look")); importlib.import_module(LOOK_MODES[sys.argv[1]]).main(sys.argv[2:]); return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["run", "selftest", "fit", "fit-eq", "fit-harmonics", "rank", "study"]); ap.add_argument("--out", required=True)
    ap.add_argument("--ref", default="builtin:identity"); ap.add_argument("--cand", action="append", help="rank: give it several times")
    for r in ("ref", "cand"):
        ap.add_argument(f"--{r}-pre"); ap.add_argument(f"--{r}-post")
        ap.add_argument(f"--{r}-set", action="append"); ap.add_argument(f"--{r}-text", action="append"); ap.add_argument(f"--{r}-trim-db", type=float, default=0.0)
    ap.add_argument("--rate", type=int); ap.add_argument("--threshold", type=float, default=1.0); ap.add_argument("--deg-threshold", type=float, default=5.0)
    ap.add_argument("--min-dbc", type=float, default=-120.0, help="harmonics/IMD below this are treated as the floor when comparing")
    ap.add_argument("--gd-threshold-ms", type=float, default=0.05); ap.add_argument("--null-gap", type=float, default=20.0)
    ap.add_argument("--sweep-levels", type=float, nargs="+", default=[-30, -12])
    ap.add_argument("--freqs", type=float, nargs="+", default=[20, 40, 100, 200, 1000, 3000, 10000, 15000])
    ap.add_argument("--levels", type=float, nargs="+", default=[-30, -18, -12, -6, -1])
    ap.add_argument("--imd-levels", type=float, nargs="+", default=[-18, -6]); ap.add_argument("--mt-levels", type=float, nargs="+", default=[-18, -3])
    ap.add_argument("--step-levels", type=float, nargs=2, default=[-30, -6]); ap.add_argument("--settle", type=float, default=1.0)
    default_music = os.path.join(HERE, "signals", "music.wav")
    ap.add_argument("--music", default=default_music if os.path.isfile(default_music) else None); ap.add_argument("--music-seconds", type=float, default=30)
    ap.add_argument("--music-peak", type=float, default=-6)
    ap.add_argument("--max-parallel", type=int, default=int(os.environ.get("AIM_BENCH_MAX_PARALLEL", os.environ.get("MEASURE_BENCH_MAX_PARALLEL", 6))), help="bench runs allowed at once on this Mac")
    ap.add_argument("--hw-wait-min", type=float, default=120, help="how long a hardware run waits in the queue before giving up")
    import fit as FIT; FIT.add_args(ap)
    import study as STUDY; STUDY.add_args(ap)
    a = ap.parse_args()
    if a.music and not os.path.exists(a.music): a.music = None
    if a.mode != "rank" and a.cand and len(a.cand) > 1: raise SystemExit("give --cand once (several only for rank)")
    if a.mode != "rank": a.cand = a.cand[0] if a.cand else None
    if a.mode == "selftest": sys.exit(selftest(a))
    if a.mode == "run": run(a); return
    if a.mode == "study": STUDY.cmd_study(a, sys.modules[__name__]); return
    import fit as FIT
    os.makedirs(a.out, exist_ok=True); claim_out(a.out); log = Log(os.path.join(a.out, "fit.log")); take_slot(log, a.max_parallel, a.hw_wait_min)
    log(f"AIM Benchmark {VERSION} {a.mode}: ref={a.ref} cand={a.cand}")
    {"fit": FIT.cmd_fit, "fit-eq": FIT.cmd_fit_eq, "fit-harmonics": FIT.cmd_fit_harmonics, "rank": FIT.cmd_rank}[a.mode](a, log)

if __name__ == "__main__":
    main()
