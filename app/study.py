"""AIM Benchmark 0.4.0 - `study`: measure AND read the reference's code in one flow, with a match % that rises as a
recreation gets closer (Dane, 2026-12-03: "put the craft anything into that benchmark ... so they don't have to worry about
using two different things ... the closer you start getting, the more the percentage goes up").

  aim-bench study --ref <device> --cand <device> --out <study folder> [--label "what changed"] [--ref-binary <file>]
                  [--cany-import <other.cany>] [--recraft] [--no-craft] [--report-only]

One study folder per (reference, recreation) pair. Every call:
  1. Analyze Anything Deep pass (static, never runs the target) on the reference's binary, once per binary (cached by its
     sha256; --recraft redoes it). Project kept in the study folder (<name>.cany). Says in plain words when the binary is
     stripped or can't be read.
  2. The usual `aim-bench run` (every test, every difference) into runs/NNN-<label>/. Reference renders are re-used from
     the previous run when the reference and the test settings are the same (symlinks), so only the candidate renders.
  3. Match % (formula MATCH-1 below, fixed) and per-area sub-scores, appended to history.jsonl.
  4. Correction points: each measured area (observed numbers) linked to the code evidence (observed names/strings with
     evidence ids), the .cany findings (with their own confidence), what the code suggests (inferred) and what to change.
  5. STUDY.md, study.json, progress.png (match % per run, rising line) and areas.png (per area, first vs latest).

MATCH-1 (do not change it in place; a new formula gets a new name and the history keeps the name of the one it used):
  For each measured number both sides have, an error in "dB-equivalents":
    dB, dBc ......... |cand - ref| (harmonics: values under the floor are raised to it, both-under pairs skipped, as in `run`)
    phase ........... |difference| / 10 (10 degrees = 1)
    group delay ..... |difference in ms| x 2
    attack/release .. 3 x |log2(cand / ref)| (3 per doubling); one side with no time = 6
    each minus the take-to-take spread of that number (hardware noise is not an error), then capped at 40.
  Area error E = RMS of its errors (step and gate gain-over-time RMS counted as one error each).
  Area score = 100 x H / (H + E): 100 when equal, 50 when E = H. H (the error that halves the score):
    static 1, response 1, dynamics 1.5, gate 2, stereo 3, harmonics 6, noise 6.
  Null area: residual r = max(0, 10^(null/20) - 10^(floor/20)), null = music gain-matched null (L and R mean),
    floor = reference take-to-take null; score = 100 x (1 - r), not below 0.
  Match % = weighted mean of the areas measured: static 20, dynamics 15, response 15, null 20, harmonics 10, gate 10,
    noise 5, stereo 5. Latency is listed as a correction point but not scored (it is often a design choice).
"""
import argparse, glob, hashlib, json, math, os, re, shutil, subprocess, time
import bench_lock
import numpy as np

FORMULA = "MATCH-1"
LOOK_FORMULA = "LOOK-1"
LOOK_WEIGHTS = dict(shape=45, light=35, clef=20)   # Picture Review is weak on typography and sizes (studio-jobs), so it counts least
WEIGHTS = dict(static=20, dynamics=15, response=15, null=20, harmonics=10, gate=10, noise=5, stereo=5)
HALF = dict(static=1.0, response=1.0, dynamics=1.5, gate=2.0, stereo=3.0, harmonics=6.0, noise=6.0)
AREA_NAME = dict(static="Static curve (gain at each level)", dynamics="Attack / release (step, bursts)",
                 response="Response and crossover (sweeps, phase, group delay)", null="Music null",
                 harmonics="Harmonics, THD+N, IMD", gate="Gate / expander (low-level staircase)", noise="Noise floor (multitone)",
                 stereo="Stereo link and crosstalk")
ORDER = ["static", "dynamics", "response", "null", "harmonics", "gate", "noise", "stereo"]

# ------------------------------------------------------------------ options
def add_args(ap):
    g = ap.add_argument_group("study (0.4.0)")
    g.add_argument("--label", default="", help="study: what this candidate is / what changed since the last run")
    g.add_argument("--ref-binary", help="study: the reference's code file for Analyze Anything (default: found from plugin:<path>)")
    g.add_argument("--cany-import", action="append", help="study: another .cany project whose findings also count (read only)")
    g.add_argument("--recraft", action="store_true", help="study: redo the Analyze Anything pass even if this binary was read before")
    g.add_argument("--no-craft", action="store_true", help="study: measure only (no Analyze Anything pass)")
    g.add_argument("--cand-source", help="study (0.7.0): our plug-in's source folder; each correction point then lists where in OUR code to look (Graphify)")
    g.add_argument("--cand-scope", help="study: only functions whose name or file contains this (e.g. MasterMultiband)")
    g.add_argument("--no-deep", action="store_true", help="study (0.6.0): skip the Ghidra deep read of the reference")
    g.add_argument("--report-only", action="store_true", help="study: rebuild STUDY.md and the charts from history, no new run")
    g.add_argument("--look", help="study (0.5.0): the reference's picture (PNG); adds LOOK = SHAPE + LIGHT + Picture Review next to SOUND and CODE")
    g.add_argument("--look-cand", help="study: the candidate's picture (PNG) for this run")
    g.add_argument("--look-cand-cmd", help="study: a command that writes the candidate's picture to {out} (e.g. the product's offscreen preview tool)")
    g.add_argument("--look-scale", type=float, default=2.0, help="study: picture pixels per design unit (2 = retina screenshot)")

# ------------------------------------------------------------------ small helpers
def slug(s): return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-")[:60] or "run"
def r1(v, n=2): return None if v is None or not np.isfinite(v) else round(float(v), n)

class Progress:
    """The visible progress line: '[study 40%] what is happening'."""
    def __init__(s, log): s.log = log
    def __call__(s, pct, msg): s.log(f"[study {pct:3d}%] {msg}")

def args_hash(a):
    keys = ["rate", "threshold", "deg_threshold", "min_dbc", "sweep_levels", "freqs", "levels", "imd_levels", "mt_levels", "step_levels",
            "settle", "music", "music_seconds", "music_peak", "ref", "ref_set", "ref_text", "ref_trim_db", "ref_pre", "ref_post"]
    return hashlib.sha1(json.dumps({k: getattr(a, k, None) for k in keys}, sort_keys=True, default=str).encode()).hexdigest()[:12]

# ------------------------------------------------------------------ 1. Analyze Anything (Deep, static only)
# what to look for per area: names/strings (regex, case-insensitive) and imported functions
AREA_CODE = {
    "static": dict(words=r"compress|ratio|threshold|knee|gain ?reduction|transfer|gain ?law|makeup|limiter",
                   imports=r"^_(log10f?|logf?|powf?|exp10f?|__exp10f?)(@stub)?$"),
    "dynamics": dict(words=r"attack|release|envelope|ballistic|smooth|time ?const|program.?dependent|auto.?release|\barc\b|\brms\b|peak|detector|sidechain|side.?chain",
                     imports=r"^_(expf?|exp2f?)(@stub)?$"),
    "response": dict(words=r"crossover|x-?over|linkwitz|butterworth|biquad|\bfir\b|kaiser|filter|slope|linear.?phase|minimum.?phase|split",
                     imports=r"^_vDSP_(conv|desamp|biquad|deq22|fft|hann|blkman|hamm)\w*(@stub)?$"),
    "harmonics": dict(words=r"satur|\bclip|tanh|drive|harmonic|waveshap|\btube\b|\btape\b|transformer|oversampl|alias|warmth",
                      imports=r"^_(tanhf?|atanf?|erff?|sinhf?)(@stub)?$"),
    "noise": dict(words=r"dither|noise|hiss|random|denormal|tpdf", imports=r"^_(rand|random|arc4random\w*|drand48)(@stub)?$"),
    "gate": dict(words=r"\bgate\b|expand|hysteresis|\bhold\b|range", imports=None),
    "stereo": dict(words=r"\blink\b|stereo|mid ?/ ?side|\bm/s\b|channel ?link|\bmono\b", imports=None),
    "null": dict(words=r"latency|look-?ahead|delay|oversampl|phase", imports=None),
}
# names of OS / UI code that match the words by accident (mouse release, CFRelease, ...)
NOISE_NAMES = re.compile(r"^_*(CF|CG|CV|CT|NS|IO|AU|Audio|objc|cxa|dispatch|os_|pthread|Block|xpc|SecTrust|Gestalt)|@stub$|shared_weak|::~|mouse|Mouse|"
                         r"Component|Slider|Button|Graphics|LookAndFeel|Font|Image|Colour|Rectangle|Timer|Message|Desktop|Accessib|Keyboard|Popup|Menu", re.I)
# licensing / crypto / build strings that match the words by accident
STRING_NOISE = re.compile(r"encrypt|crypt|licen[cs]|ilok|\bpace\b|initializationvector|random ?(number|data|key|generator)|certif|signer|signature|https?:|\.cpp\b|"
                          r"\.mm?\b|Renoise|keychain|activation|authori[sz]|socket|IHDR|palette|_png\b|\.png\b|clip-?path|stop-color|emoji|^HB_|^N\d+\w|Err\d*$|^k[A-Z]+_|"
                          r"momentum|Excessive|MachineId|Windows|Couldn't|Error\b", re.I)
def keep_string(v):
    """Parameter- and label-like strings only: short, mostly words, not library or licensing text."""
    v = v.strip()
    return 0 < len(v) <= 48 and v.count(" ") <= 6 and not STRING_NOISE.search(v)
# what a code signature usually means (INFERRED; each rule names the evidence that triggered it)
CODE_RULES = [
    ("response", r"kaiser|\bFIR\b|linear.?phase|FIRX?Over", "A linear-phase FIR crossover is named: bands overlap gently (about -6 dB at each crossover) and add a fixed delay. Match it with a windowed-sinc band split, not Linkwitz-Riley."),
    ("response", r"linkwitz|\bLR[248]\b|butterworth|biquad", "An IIR crossover (Linkwitz-Riley / biquad) is named: expect -6 dB per band at the crossover, phase turning through it, zero latency."),
    ("response", r"vDSP_fft|fft_zrip|hann_window", "FFT and Hann-window routines are imported. Plug-ins often use these for the analyser display only, so this is not proof of an FFT audio path."),
    ("dynamics", r"\brms\b|rmsPower", "An RMS detector is named (an option or a mode): if the recreation follows peaks, try an RMS detector or the mode the preset uses."),
    ("dynamics", r"program.?dependent|auto.?release|\barc\b", "Program-dependent / auto release is named: release time changes with the material, so a fixed one-pole release will not follow it on music."),
    ("dynamics", r"^_expf?(@stub)?$", "exp() is imported: time constants are most likely one-pole coefficients exp(-1/(t x rate)) (the 63 % convention)."),
    ("static", r"knee", "A knee control exists: check its direction (0 = hard or 0 = soft?) and width at the setting used; a reversed knee scale moves the curve by several dB near the threshold."),
    ("static", r"^_(log10f?|logf?)(@stub)?$", "log/log10 are imported: the gain law is most likely worked out in dB (level -> dB -> curve -> gain)."),
    ("static", r"limiter", "A limiter is named: the top of the static curve may be clamped by an output limiter, not the compressor."),
    ("harmonics", r"^_(tanhf?|atanf?)(@stub)?$|tanh|softclip|soft.?clip", "tanh/atan soft clipping is in the code: odd harmonics that grow with level; match with a tanh/atan shaper at the same drive."),
    ("harmonics", r"oversampl", "Oversampling is named: aliasing stays low and it may add latency; the recreation needs the same or better to match the top octave."),
    ("harmonics", r"satur|drive|tube|tape|transformer", "A saturation stage is named (saturate / drive / tube / tape / transformer): look for level-dependent H2/H3."),
    ("noise", r"dither|tpdf", "Dither is named: a noise floor near the output word length is expected; the recreation's floor may be lower (fine) or need it."),
    ("noise", r"denormal", "A denormal guard is named: tiny constant noise or DC may be added on purpose."),
    ("gate", r"hysteresis", "Gate hysteresis is named: open and close levels differ; match both, not only the threshold."),
    ("gate", r"\bhold\b", "A gate/expander hold time exists: the gain stays open for a while after the level drops."),
    ("gate", r"expand", "An expander is named: check up versus down, and what attack and release mean for each (opening vs closing)."),
    ("stereo", r"\blink\b|link mode", "Stereo link (and maybe link modes) is named: check which channel drives the detector (louder channel, sum, average); the 'loud side moves the quiet side' test shows it."),
    ("null", r"look-?ahead", "Look-ahead is named: the gain moves before the transient and the plug-in has latency."),
    ("null", r"latency|delay", "Latency or a delay is named in the code: a fixed delay hurts a raw null but not the aligned one."),
]

def find_binary(spec, override):
    """Return (path or None, plain-words reason)."""
    if override:
        return (override, "given with --ref-binary") if os.path.exists(override) else (None, f"--ref-binary {override} does not exist")
    head = spec.split("|")[0]; kind, _, arg = head.partition(":")
    if kind != "plugin": return None, f"the reference is a `{kind}:` device, so there is no plug-in binary to read (give --ref-binary <file> if there is one)"
    if arg.startswith("AudioUnit:") or not os.path.exists(arg):
        return None, f"the reference `{arg}` is an identifier or a missing path, so its code file can't be found (give --ref-binary <file>)"
    if os.path.isfile(arg): return arg, "the reference path itself"
    mac = os.path.join(arg, "Contents", "MacOS")
    if os.path.isdir(mac):
        files = [os.path.join(mac, f) for f in sorted(os.listdir(mac)) if os.path.isfile(os.path.join(mac, f)) and os.access(os.path.join(mac, f), os.X_OK)]
        stem = os.path.splitext(os.path.basename(arg.rstrip("/")))[0]; named = [p for p in files if os.path.basename(p) == stem]
        files = named or sorted(files, key=os.path.getsize, reverse=True)
        if files: return files[0], f"{os.path.basename(arg)}/Contents/MacOS/{os.path.basename(files[0])}"
    return None, f"no executable found inside {arg}/Contents/MacOS (a shell plug-in such as Waves keeps its code elsewhere; give --ref-binary)"

class CA:
    def __init__(s, project, log):
        s.project, s.log = project, log
        s.cli = None
        try:                                    # 0.6.0: AIM's own bundled copy first, then an installed one
            import sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "deep")); import ghidra as G; s.cli = G.tool("craft-anything-cli")
        except Exception: pass
        s.cli = s.cli if s.cli and os.path.exists(s.cli) else (shutil.which("craft-anything-cli") or os.path.expanduser("~/.local/bin/craft-anything-cli"))
        s.ok = os.path.exists(s.cli)
    def call(s, tool, *args, js=None, timeout=600):
        cmd = [s.cli, "--deep", "--project", s.project, tool, *args] + (["--json", json.dumps(js)] if js is not None else [])
        try: r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except Exception as e: return None, f"{tool}: {e}"
        try: j = json.loads(r.stdout) if r.stdout.strip() else None
        except Exception: j = None
        if r.returncode or j is None or (isinstance(j, dict) and j.get("error")):
            msg = (j or {}).get("error") if isinstance(j, dict) else None
            return None, f"{tool}: {msg or (r.stderr or r.stdout).strip()[-400:]}"
        return j, None

def ev_of(j):
    """First evidence id in a Analyze Anything result."""
    if isinstance(j, dict):
        for k in ("id", "evidence_id"):
            v = j.get(k)
            if isinstance(v, str) and v.startswith("ev_"): return v
        for v in j.values():
            e = ev_of(v)
            if e: return e
    elif isinstance(j, list):
        for v in j:
            e = ev_of(v)
            if e: return e
    return None

def craft_pass(study, ref_spec, a, prog):
    """Read the reference binary (Deep, static). Cached per binary sha256 in craft/code-map.json."""
    cdir = os.path.join(study, "craft"); os.makedirs(cdir, exist_ok=True); cache = os.path.join(cdir, "code-map.json")
    old = json.load(open(cache)) if os.path.exists(cache) else None
    binary, why = find_binary(ref_spec, a.ref_binary)
    M = dict(binary=binary, binary_how=why, time=time.strftime("%Y-%m-%dT%H:%M:%S"), readable=False, areas={}, errors=[])
    if binary is None:
        M["verdict"] = f"Analyze Anything did not read any code: {why}. Correction points use measurements only."; return M
    h = hashlib.sha256()
    with open(binary, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""): h.update(blk)
    M["sha256"] = h.hexdigest()
    if old and old.get("sha256") == M["sha256"] and not a.recraft and old.get("readable") is not None:
        prog(8, f"Analyze Anything: {os.path.basename(binary)} was read before (same file, sha256 {M['sha256'][:12]}); using that pass")
        return old
    name = slug(os.path.splitext(os.path.basename(binary))[0]); proj = os.path.join(study, name + ".cany"); work = work_project(study, name)
    if not os.path.exists(os.path.join(work, "project.toml")) and os.path.exists(os.path.join(proj, "project.toml")): shutil.copytree(proj, work, dirs_exist_ok=True)
    M["project"] = proj; M["project_work"] = work; ca = CA(work, prog.log)
    if not ca.ok:
        M["verdict"] = "Analyze Anything is not installed on this Mac (craft-anything-cli not found), so no code was read."; return M
    first = not os.path.exists(os.path.join(proj, "investigation", "brief.md"))
    if first:
        ca.call("core-brief-write", js=dict(
            question=f"How does the reference {os.path.basename(binary)} compute its gain law, detector and timing, crossover, saturation, noise, gate/expander and stereo link, so a recreation can be corrected where AIM Benchmark measures a difference?",
            purpose="Sound matching of an authorised recreation (AIM Benchmark study: measured differences + code evidence + match %).",
            targets=[binary], constraints=["Deep mode, static only: never run the target (no --allow-run)", "No install, no download, no commit"],
            done_when="Each measured area has code evidence with ids, or is recorded as unknown with the search boundary."))
    prog(3, f"Analyze Anything Deep (static) on {binary}")
    ov, err = ca.call("core-overview-show", binary, "--detail", "summary")
    if err:
        M["errors"].append(err); M["verdict"] = f"Analyze Anything could not read {os.path.basename(binary)}: {err}"; return M
    M["overview"] = ov.get("result", {}).get("summary") or ov.get("summary"); M["overview_ev"] = ev_of(ov)
    # stripped or not: page through the function list and count real names
    named = unnamed = stubs = 0; off = 0; fl_ev = None
    for _ in range(40):
        j, err = ca.call("native-functions-list", binary, "--limit", "5000", "--offset", str(off))
        if err: M["errors"].append(err); break
        fl_ev = fl_ev or ev_of(j); fs = j.get("result", {}).get("functions", [])
        for f in fs:
            n = f.get("name") or ""
            if n.endswith("@stub"): stubs += 1
            elif n.startswith(("sub_", "FUN_", "func_")) or not n: unnamed += 1
            else: named += 1
        nxt = j.get("coverage", {}).get("next_offset")
        if not nxt or not fs: break
        off = nxt
    code = named + unnamed; M.update(functions_named=named, functions_unnamed=unnamed, imports_stubs=stubs, functions_list_ev=fl_ev)
    size_mb = os.path.getsize(binary) / 1e6
    if code == 0: M["stripped"] = None; M["readability"] = "no functions found at all"
    else:
        # stripped = few real names, OR so few functions found for the file size that the symbol table must be gone
        frac = named / code; per_mb = code / max(size_mb, 0.1); M["stripped"] = frac < 0.05 or per_mb < 20
        M["readability"] = (f"stripped: the engine found only {code} functions in a {size_mb:.0f} MB file ({named} with real names, {stubs} imported calls), so DSP code can't be found by name; "
                            f"only parameter strings, imports and decompiling unnamed code are left"
                            if M["stripped"] else f"not stripped: {named} of {code} functions have names ({100 * frac:.0f} %), so DSP functions can be found by name")
    M["readable"] = True
    for i, (area, spec) in enumerate(AREA_CODE.items()):
        prog(3 + i // 2, f"Analyze Anything: looking for {area} in the code")
        A = dict(functions=[], strings=[], imports=[], evidence=[], counts={})
        j, err = ca.call("native-functions-search", binary, "--mode", "regex", "--pattern", spec["words"], "--limit", "400")
        if err: M["errors"].append(err)
        else:
            ms = j.get("result", {}).get("matches", []); real = [m for m in ms if not NOISE_NAMES.search(m.get("name") or "") and m.get("kind") != "import"]
            A["functions"] = [m.get("demangled") or m.get("name") for m in real][:12]; A["counts"]["functions"] = len(real)
            if real: A["evidence"].append(ev_of(j))
        j, err = ca.call("native-strings-find", binary, "--mode", "regex", "--pattern", spec["words"], "--limit", "400")
        if err: M["errors"].append(err)
        else:
            ms = j.get("result", {}).get("matches", []); vals = []
            for m in ms:
                v = m.get("value") or m.get("text") or m.get("string") or ""
                if v and v not in vals and keep_string(v): vals.append(v)
            A["strings"] = vals[:16]; A["counts"]["strings"] = len(vals) if j.get("coverage", {}).get("status") == "complete" else max(len(vals), j.get("coverage", {}).get("total", 0) or 0)
            if vals: A["evidence"].append(ev_of(j))
        if spec["imports"]:
            j, err = ca.call("native-functions-search", binary, "--mode", "regex", "--pattern", spec["imports"], "--limit", "200")
            if err: M["errors"].append(err)
            else:
                ms = j.get("result", {}).get("matches", []); vals = sorted({(m.get("name") or "").replace("@stub", "") for m in ms})
                A["imports"] = vals; A["counts"]["imports"] = len(vals)
                if vals: A["evidence"].append(ev_of(j))
        A["evidence"] = [e for e in A["evidence"] if e]
        M["areas"][area] = A
    # write what was seen into the project (observed findings; unknowns where nothing was found); skip ones already there
    have = {f["statement"] for f in read_findings([work])}
    def rec(js):
        if js["statement"] not in have: ca.call("core-finding-record", js=js); have.add(js["statement"])
    if M.get("overview_ev"):
        rec(dict(statement=f"{os.path.basename(binary)} ({size_mb:.0f} MB): {M['readability']}. {M.get('overview') or ''}",
                                               evidence_ids=[e for e in (M["overview_ev"], fl_ev) if e], confidence="observed"))
    for area, A in M["areas"].items():
        bits = [f"functions {A['functions'][:5]}" if A["functions"] else "", f"strings {A['strings'][:6]}" if A["strings"] else "", f"imports {A['imports'][:8]}" if A["imports"] else ""]
        bits = [b for b in bits if b]
        if A["evidence"]:
            rec(dict(statement=f"[{area}] code names seen for {AREA_NAME[area].lower()}: " + "; ".join(bits)[:900],
                                                   evidence_ids=A["evidence"], confidence="observed"))
        else:
            ca.call("core-unknown-add", js=dict(question=f"How does the reference do {AREA_NAME[area].lower()}? No names, strings or imports for it were found (search: {spec_words(area)}).",
                                                probes=["aim-bench study measures it", "decompile unnamed functions near the parameter strings (native-function-pseudocode)"], severity="medium", domain=area))
    M["verdict"] = (f"Analyze Anything read {os.path.basename(binary)}: {M['readability']}." + (f" {len(M['errors'])} call(s) failed (listed in craft/code-map.json)." if M["errors"] else ""))
    mirror_project(M); json.dump(M, open(cache, "w"), indent=1)
    return M

def work_project(study, name):
    """Analyze Anything can't create a project on the NAS (SMB: it makes the folders, not project.toml), so the working
    project lives on this Mac and is copied next to the bench output (study/<name>.cany) after every pass."""
    key = hashlib.sha1(os.path.abspath(study).encode()).hexdigest()[:10]
    d = os.path.expanduser(f"~/Library/Application Support/AIM Benchmark/cany/{key}"); os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "STUDY-FOLDER.txt"), "w").write(os.path.abspath(study) + "\n")
    return os.path.join(d, name + ".cany")

def mirror_project(M):
    w, p = (M or {}).get("project_work"), (M or {}).get("project")
    if w and p and os.path.isdir(w):
        try: shutil.copytree(w, p, dirs_exist_ok=True)
        except Exception as e: M.setdefault("errors", []).append(f"copying the project to {p}: {e}")

def spec_words(area): return AREA_CODE[area]["words"]

def deep_pass(study, M, prog):
    """0.6.0: Ghidra (bundled with AIM) reads the reference's code headless; the busiest maths functions per area are
    decompiled again through Analyze Anything so each one gets an evidence id in the study's project."""
    import sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "deep")); import ghidra as G
    cdir = os.path.join(study, "craft"); prog(10, "Ghidra deep read of the reference (static, no window); the first run of a big plug-in takes minutes")
    D = G.deep_read(M["binary"], os.path.join(cdir, "deep"), log=prog.log, cache_dir=cdir)
    if D.get("encrypted"): prog(12, "Ghidra: " + D["verdict"]); return D
    ev_file = os.path.join(cdir, "deep", "evidence.json"); evs = json.load(open(ev_file)) if os.path.exists(ev_file) else {}
    work = M.get("project_work")
    if work and os.path.isdir(work):
        ca = CA(work, prog.log); base = int(D.get("image_base") or "0", 16) if D.get("image_base") else 0
        have = {f["statement"] for f in read_findings([work])}
        for area, fs in D["areas"].items():
            for f in fs[:2]:
                if f["address"] in evs: continue
                tgt = D.get("slice") if D.get("slice") and os.path.exists(D["slice"]) else M["binary"]      # same arm64 slice Ghidra read = same addresses
                j, err = ca.call("native-function-pseudocode", tgt, "--function", "0x" + f["address"].lstrip("0") if f["address"].strip("0") else f["address"])
                e = ev_of(j) if j else None; evs[f["address"]] = e
                st = (f"[{area}] Ghidra: {f['name']} at {f['address']} calls " + ", ".join(f"{k} x{v}" for k, v in f["calls"].items())
                      + (f"; constants {', '.join((f['constants'] + f['data_constants'])[:8])}" if f["constants"] or f["data_constants"] else "")
                      + f" (that this is the {area} code is inferred from the maths it uses)")
                if e and st not in have: ca.call("core-finding-record", js=dict(statement=st[:900], evidence_ids=[e], confidence="observed")); have.add(st)
        json.dump(evs, open(ev_file, "w"), indent=1); mirror_project(M)
    D["evidence"] = evs
    prog(12, f"Ghidra: {D['functions_total']} functions ({D['functions_named']} named), {D['callers_total']} call maths ({', '.join(D['math_names'][:10])})")
    return D

def all_findings(M, imports):
    """Findings of this study's own project, plus findings of other projects that name this reference (an imported
    project may be about several programs; only the ones naming this binary count)."""
    own = read_findings([M.get("project_work") if M.get("project_work") and os.path.isdir(M["project_work"]) else M["project"]]) if M and M.get("project") else []
    other = read_findings(imports or [])
    if M and M.get("binary"):
        tok = (re.match(r"[A-Za-z0-9]+", os.path.basename(M["binary"])) or [None])[0]
        if tok: other = [f for f in other if tok.lower() in f["statement"].lower()]
    return own + other

def read_findings(projects):
    """Findings from .cany projects (file read, so nothing is journalled): list of dict(id, statement, confidence, evidence_ids, project)."""
    out = []
    conf = {"seen it": "observed", "worked it out": "derived"}
    for p in projects:
        f = os.path.join(p, "investigation", "findings.md")
        if not os.path.exists(f): continue
        for line in open(f, encoding="utf-8", errors="replace"):
            m = re.match(r"- \*\*(fnd_\d+)\*\* (.*) \(([^;()]+); evidence: ([^)]*)\)\s*$", line.strip())
            if m: out.append(dict(id=m.group(1), statement=m.group(2), confidence=conf.get(m.group(3).strip().lower(), "inferred"),
                                  evidence_ids=[e.strip() for e in m.group(4).split(",") if e.strip()], project=os.path.basename(p.rstrip("/"))))
    return out

# ------------------------------------------------------------------ 3. scores
def area_of(key):
    if key.startswith("linear."): return "response"
    if key.startswith("multitone."): return "response" if ".gain@" in key else "noise"
    if key.startswith(("tones.", "thdn.")): return "static" if key.endswith(".gain") else "harmonics"
    if key.startswith("imd."): return "harmonics"
    if key.startswith("step."): return "dynamics" if key.split(".")[1] in ("attack_ms", "release_ms", "overshoot") else "static"
    if key.startswith("burst."): return "harmonics" if ".H" in key else ("static" if key.endswith(".gain") else "dynamics")
    if key.startswith("gate."): return "gate"
    if key.startswith(("crosstalk.", "interaction.")): return "stereo"
    return None

def key_errors(B, J):
    """Every number both sides have -> (area, key, ref, cand, error in dB-equivalents)."""
    R = J["results"]; Rr, Rc = R["ref"]["t1"], R["cand"]["t1"]; cfg = J["config"]
    sp = {k: max(R["ref"]["spread"].get(k, 0) or 0, R["cand"]["spread"].get(k, 0) or 0) for k in set(R["ref"]["spread"]) | set(R["cand"]["spread"])}
    fr = {k: (v, u, f) for k, v, u, f in B.flatten(Rr)}; rows = []
    for k, vc, u, fc in B.flatten(Rc):
        area = area_of(k)
        if area is None or k not in fr: continue
        vr, _, frr = fr[k]
        if vr is None and vc is None: continue
        if u == "dBc":
            floor = max([v for v in (frr, fc, cfg["min_dbc"]) if v is not None], default=-200)
            if (vr is None or vr <= floor) and (vc is None or vc <= floor): continue
            vr = floor if vr is None or vr < floor else vr; vc = floor if vc is None or vc < floor else vc
        s = sp.get(k, 0) or 0
        if u == "ms_rel":
            if vr is None or vc is None: e = 6.0
            else: e = 3 * abs(math.log2(max(abs(vc), 0.5) / max(abs(vr), 0.5)))
        elif vr is None or vc is None: e = 6.0
        elif u == "deg": e = max(0.0, abs((vc - vr + 180) % 360 - 180) - s) / 10
        elif u == "ms": e = max(0.0, abs(vc - vr) - s) * 2
        elif u == "samples": continue
        else: e = max(0.0, abs(vc - vr) - s)
        rows.append((area, k, vr, vc, min(e, 40.0), u))
    for area, key, part in (("dynamics", "step.gain_trace_rms", "step"), ("gate", "gate.gain_trace_rms", "gate")):
        a, b = (Rr.get(part) or {}).get("trace_db"), (Rc.get(part) or {}).get("trace_db")
        if a and b:
            m = min(len(a), len(b)); d = np.array([(q or 0) - (p or 0) for p, q in zip(a[:m], b[:m])]); rows.append((area, key, 0.0, float(np.sqrt(np.mean(d * d))), min(float(np.sqrt(np.mean(d * d))), 40.0), "dB"))
    return rows

def null_score(J):
    pn = J["results"].get("pair_nulls", {}); name = "music" if "music" in pn else next((n for n in pn if n.startswith("multitone")), None)
    if not name: return None
    vals = [q.get("gain_matched_null_db") for q in pn[name].values() if q.get("gain_matched_null_db") is not None]
    if not vals: return None
    nl = float(np.mean(vals)); fl = [q.get("null_db") for q in J["results"]["ref"]["repeat"].get(name, {}).values() if q.get("null_db") is not None]
    floor = float(np.mean(fl)) if fl else -200.0
    r = max(0.0, 10 ** (nl / 20) - 10 ** (min(floor, 0) / 20)); return dict(test=name, null_db=r1(nl, 2), floor_db=r1(floor, 2), score=r1(max(0.0, 100 * (1 - r)), 1))

def score(B, J):
    rows = key_errors(B, J); areas = {}
    for area in ORDER:
        if area == "null":
            ns = null_score(J)
            if ns: areas["null"] = dict(score=ns["score"], error=None, n=1, detail=ns)
            continue
        e = [r[4] for r in rows if r[0] == area]
        if not e: continue
        E = float(np.sqrt(np.mean(np.square(e)))); areas[area] = dict(score=r1(100 * HALF[area] / (HALF[area] + E), 1), error=r1(E, 3), n=len(e))
    w = sum(WEIGHTS[a] for a in areas); total = sum(WEIGHTS[a] * areas[a]["score"] for a in areas) / w if w else None
    return dict(formula=FORMULA, match=r1(total, 1), areas=areas, weights_used={a: WEIGHTS[a] for a in areas}), rows

# ------------------------------------------------------------------ 4. correction points
def _fmt(v, n=2): return "n/a" if v is None else f"{v:+.{n}f}"

def measured_points(area, rows, J):
    """Plain-words measured differences for one area (OBSERVED), and what to change."""
    R = [r for r in rows if r[0] == area]; obs, change = [], []
    if area == "static":
        lv = {}
        for _, k, vr, vc, e, u in R:
            m = re.search(r"\.(-?\d+(?:\.\d+)?)dBFS\.gain$", k)
            if m and vr is not None and vc is not None: lv.setdefault(float(m.group(1)), []).append(vc - vr)
        if lv:
            pts = sorted(lv.items()); obs.append("cand minus ref gain by input level (mean over test tones): " + ", ".join(f"{l:g} dBFS {np.mean(d):+.2f} dB" for l, d in pts))
            lo = [np.mean(d) for l, d in pts if l <= -24]; hi = [np.mean(d) for l, d in pts if l > -24]
            if hi and abs(np.mean(hi)) > 0.3:
                change.append(f"At loud levels the candidate is {abs(np.mean(hi)):.1f} dB {'louder: it squeezes LESS than the reference' if np.mean(hi) > 0 else 'quieter: it squeezes MORE than the reference'}. Check threshold, ratio/range, knee direction and the gain law above the threshold.")
            if lo and abs(np.mean(lo)) > 0.3:
                change.append(f"At quiet levels (<= -24 dBFS) the candidate is {abs(np.mean(lo)):.1f} dB {'louder' if np.mean(lo) > 0 else 'quieter'}: look at output gain/makeup and anything acting below the threshold (expander, knee start).")
        fq = {}
        for _, k, vr, vc, e, u in R:
            m = re.match(r"(?:tones|thdn)\.(\d+(?:\.\d+)?)Hz\.", k)
            if m and vr is not None and vc is not None: fq.setdefault(float(m.group(1)), []).append(vc - vr)
        if len(fq) > 1:
            w = max(fq.items(), key=lambda kv: abs(np.mean(kv[1]))); obs.append(f"worst frequency for the static curve: {w[0]:g} Hz, mean {np.mean(w[1]):+.2f} dB (points at the band around it)")
    elif area == "dynamics":
        d = {k: (vr, vc) for _, k, vr, vc, e, u in R}
        for k, nm in (("step.attack_ms", "attack"), ("step.release_ms", "release")):
            if k in d:
                vr, vc = d[k]; obs.append(f"{nm} (to 90 %, 1 kHz step -30 -> -6 dBFS): ref {vr} ms, cand {vc} ms")
                if vr and vc and abs(math.log2(vc / vr)) > 0.26:
                    change.append(f"Candidate {nm} is {vc / vr:.2f}x the reference: {'shorten' if vc > vr else 'lengthen'} the {nm} smoothing, or check what the {nm} knob means (63 % vs 90 % time, peak vs RMS detector, linear vs dB smoothing).")
                elif vr is None or vc is None: change.append(f"Only one side shows a {nm} at this step: one of them doesn't react at these levels; check its threshold first.")
        if "step.gain_trace_rms" in d: obs.append(f"gain-over-time curve (step) differs by {d['step.gain_trace_rms'][1]:.2f} dB RMS")
        if "step.overshoot" in d and d["step.overshoot"][0] is not None and d["step.overshoot"][1] is not None:
            obs.append(f"overshoot at the step: ref {d['step.overshoot'][0]:+.2f} dB, cand {d['step.overshoot'][1]:+.2f} dB")
    elif area == "response":
        for lvl_pat in sorted({re.match(r"linear\.(-?\d+)dBFS", k).group(1) for _, k, *_ in R if k.startswith("linear.")}):
            reg = {"lows (< 150 Hz)": [], "mids (150 Hz - 3 kHz)": [], "highs (> 3 kHz)": []}
            for _, k, vr, vc, e, u in R:
                m = re.match(rf"linear\.{lvl_pat}dBFS\.L\.mag@([\d.]+)Hz", k)
                if m and vr is not None and vc is not None:
                    f = float(m.group(1)); reg["lows (< 150 Hz)" if f < 150 else "mids (150 Hz - 3 kHz)" if f < 3000 else "highs (> 3 kHz)"].append(vc - vr)
            obs.append(f"sweep at {lvl_pat} dBFS, cand minus ref magnitude: " + ", ".join(f"{n} {np.mean(v):+.2f} dB" for n, v in reg.items() if v))
            for n, v in reg.items():
                if v and abs(np.mean(v)) > 0.5: change.append(f"At {lvl_pat} dBFS the {n} are {abs(np.mean(v)):.1f} dB {'too loud' if np.mean(v) > 0 else 'too quiet'} in the candidate: a band gain/threshold there, or the crossover shape (band overlap) around it.")
        ph = [(k, vc - vr) for _, k, vr, vc, e, u in R if ".phase@" in k and vr is not None and vc is not None]
        if ph:
            k, d = max(ph, key=lambda t: abs((t[1] + 180) % 360 - 180)); obs.append(f"largest phase gap {((d + 180) % 360 - 180):+.1f} deg at {k.split('@')[1]} ({k.split('.')[1]})")
            if abs((d + 180) % 360 - 180) > 20: change.append("Phase differs by more than 20 degrees: the crossover type differs (linear-phase FIR vs IIR, or a different order).")
        lat = J["summary"].get("ref_latency_samples"), J["summary"].get("cand_latency_samples")
        if None not in lat and abs(lat[0] - lat[1]) >= 0.5: obs.append(f"latency (not scored): ref {lat[0]} samples, cand {lat[1]} samples")
    elif area == "harmonics":
        hh = sorted([r for r in R if re.search(r"\.H\d$", r[1])], key=lambda r: -r[4])[:4]
        for _, k, vr, vc, e, u in hh: obs.append(f"{k}: ref {vr:.1f} dBc, cand {vc:.1f} dBc ({vc - vr:+.1f})")
        if hh:
            lo = sum(1 for r in hh if r[3] < r[2]); change.append(f"The biggest harmonic gaps are {'missing' if lo > len(hh) / 2 else 'extra'} harmonics in the candidate: {'add a level-tracking shaper (fit-harmonics) or find the saturating stage' if lo > len(hh) / 2 else 'find what distorts in the candidate (detector ripple on low frequencies, a clipper, fast attack/release modulating the tone)'}.")
    elif area == "noise":
        nz = [(k, vr, vc) for _, k, vr, vc, e, u in R if "noise" in k and vr is not None and vc is not None]
        if nz: obs.append(f"noise between multitone lines, median cand minus ref: {np.median([c - r for _, r, c in nz]):+.1f} dB over {len(nz)} octaves")
    elif area == "gate":
        d = {k: (vr, vc) for _, k, vr, vc, e, u in R}
        for k, nm in (("gate.open_level", "opens at"), ("gate.close_level", "closes at")):
            if k in d: obs.append(f"{nm}: ref {d[k][0]} dBFS, cand {d[k][1]} dBFS")
        low = [(k, vr, vc) for k, (vr, vc) in d.items() if re.match(r"gate\.(up|down)\.(-?\d+)dBFS\.gain", k) and vr is not None and vc is not None]
        if low:
            w = max(low, key=lambda t: abs(t[2] - t[1])); obs.append(f"worst staircase step: {w[0]} ref {w[1]:+.1f} dB, cand {w[2]:+.1f} dB")
            q = [vc - vr for k, vr, vc in low if float(re.search(r"\.(-?\d+)dBFS", k).group(1)) <= -40]
            if q and abs(np.mean(q)) > 1: change.append(f"Below -40 dBFS the candidate is {abs(np.mean(q)):.1f} dB {'more open' if np.mean(q) > 0 else 'more closed'} than the reference: check the expander/gate threshold, range and its direction (down vs up), and which of attack/release opens vs closes.")
        if "gate.gain_trace_rms" in d: obs.append(f"gain-over-time curve (staircase) differs by {d['gate.gain_trace_rms'][1]:.2f} dB RMS")
    elif area == "stereo":
        d = {k: (vr, vc) for _, k, vr, vc, e, u in R}
        for k in ("interaction.loud_L_moves_quiet_R", "interaction.loud_R_moves_quiet_L"):
            if k in d and d[k][0] is not None and d[k][1] is not None:
                obs.append(f"{k.split('.')[1].replace('_', ' ')}: ref {d[k][0]:+.2f} dB, cand {d[k][1]:+.2f} dB")
                if abs(d[k][1] - d[k][0]) > 0.5: change.append(f"A loud channel moves the quiet one by {d[k][1]:+.2f} dB in the candidate and {d[k][0]:+.2f} dB in the reference: the stereo link differs (louder channel vs average/sum, or link off).")
    elif area == "null":
        pn = J["results"].get("pair_nulls", {}).get("music", {}).get("L")
        if pn:
            obs.append(f"music null L {pn.get('null_db')} dB raw, {pn.get('gain_matched_null_db')} dB gain-matched, level diff {pn.get('level_diff_db')} dB")
            bands = list(zip(pn.get("bands_hz", []), pn.get("band_null_db", [])))
            if bands:
                worst = sorted([b for b in bands if b[1] is not None], key=lambda b: -b[1])[:3]
                obs.append("worst octaves of the null: " + ", ".join(f"{f:g} Hz {v:+.1f} dB" for f, v in worst))
                change.append(f"Work on the octaves where the null is worst first ({', '.join(f'{f:g} Hz' for f, _ in worst)}); a music null can't say why, the other areas do.")
    return obs, change

def correction_points(sc, rows, J, M, finds):
    out = []
    for area in ORDER:
        if area not in sc["areas"]: continue
        s = sc["areas"][area]["score"]; gain = WEIGHTS[area] * (100 - s) / sum(sc["weights_used"].values())
        obs, change = measured_points(area, rows, J)
        A = (M or {}).get("areas", {}).get(area, {}); code = []
        if A:
            if A.get("functions"): code.append(f"functions named: {', '.join(A['functions'][:6])}" + (f" (+{A['counts'].get('functions', 0) - 6} more)" if A['counts'].get('functions', 0) > 6 else ""))
            if A.get("strings"): A = dict(A, strings=[x for x in A["strings"] if keep_string(x)])
            if A.get("strings"): code.append(f"strings: {', '.join(repr(x) for x in A['strings'][:6])}" + (f" ({A['counts'].get('strings')} in all)" if A['counts'].get('strings', 0) > 6 else ""))
            if A.get("imports"): code.append(f"imports: {', '.join(A['imports'][:8])}")
        Dp = (M or {}).get("deep") or {}
        for f in (Dp.get("areas") or {}).get(area, [])[:3]:
            ev = (Dp.get("evidence") or {}).get(f["address"])
            code.append(f"Ghidra: {f['name']} at {f['address']} calls " + ", ".join(f"{k} x{v}" for k, v in f["calls"].items())
                        + (f"; constants {', '.join((f['constants'] + f['data_constants'])[:8])}" if f["constants"] or f["data_constants"] else "")
                        + (f" [evidence {ev}]" if ev else "") + " (area inferred from the maths it uses)")
        text = " ".join([" ".join(A.get("functions", [])), " ".join(A.get("strings", [])), " ".join(A.get("imports", []))]) if A else ""
        sugg = []
        for ar, pat, msg in CODE_RULES:
            if ar != area or not text: continue
            hits = sorted({m.group(0) for m in re.finditer(pat, text, re.I | re.M)} | {x for x in A.get("imports", []) if re.search(pat, x, re.I)})
            if hits: sugg.append(f"{msg} (triggered by: {', '.join(list(hits)[:4])})")
        def fits(f):
            m = re.match(r"\[(\w+)\]", f["statement"])
            if m and m.group(1) in AREA_CODE: return m.group(1) == area
            return bool(re.search(AREA_CODE[area]["words"], f["statement"], re.I))
        rel = [f for f in finds if fits(f)]
        out.append(dict(area=area, name=AREA_NAME[area], score=s, error=sc["areas"][area]["error"], potential_points=r1(gain, 1),
                        measured_observed=obs, what_to_change=change, code_observed=code, code_evidence=A.get("evidence", []) if A else [],
                        code_suggests_inferred=sugg, findings=[dict(id=f["id"], project=f["project"], confidence=f["confidence"], statement=f["statement"][:400], evidence_ids=f["evidence_ids"]) for f in rel][:6]))
    out.sort(key=lambda c: -(c["potential_points"] or 0))
    return out

# ------------------------------------------------------------------ 5. charts and report
def chart_progress(path, hist):
    from PIL import Image, ImageDraw
    import plots as P
    W, H = 1100, 520; img = Image.new("RGB", (W, H), P.SURFACE); d = ImageDraw.Draw(img)
    d.text((24, 16), "Match % per run (AIM Benchmark study, formula " + FORMULA + ")", fill=P.INK, font=P.F[18])
    x0, y0, x1, y1 = 70, 60, W - 30, H - 110
    for v in range(0, 101, 20):
        y = y1 - (y1 - y0) * v / 100; d.line([(x0, y), (x1, y)], fill=P.GRID); d.text((x0 - 40, y - 7), f"{v} %", fill=P.INK2, font=P.F[12])
    n = max(1, len(hist)); bw = min(90, (x1 - x0) / n * 0.6); pts = []
    for i, h in enumerate(hist):
        cx = x0 + (x1 - x0) * (i + 0.5) / n; v = h.get("match") or 0; y = y1 - (y1 - y0) * v / 100
        d.rectangle([cx - bw / 2, y, cx + bw / 2, y1], fill=(206, 222, 243)); pts.append((cx, y))
        d.text((cx - 22, y - 22), f"{v:.1f} %", fill=P.INK, font=P.F[15])
        words = (f"run {int(h['run'][:3])}: " + (h.get("label") or "")).split(); lines = [""]
        for w_ in words:
            if len(lines[-1]) + len(w_) > 30 and lines[-1]: lines.append("")
            lines[-1] = (lines[-1] + " " + w_).strip()
        for k, ln in enumerate(lines[:3] + [h["time"][5:16].replace("T", " ")]):
            tw = d.textlength(ln, font=P.F[11]); d.text((cx - tw / 2, y1 + 8 + 15 * k), ln, fill=P.INK2, font=P.F[11])
    if len(pts) > 1: d.line(pts, fill=P.REF, width=3)
    for p in pts: d.ellipse([p[0] - 5, p[1] - 5, p[0] + 5, p[1] + 5], fill=P.REF)
    lp = [(x0 + (x1 - x0) * (i + 0.5) / n, y1 - (y1 - y0) * h["look"]["match"] / 100) for i, h in enumerate(hist) if (h.get("look") or {}).get("match") is not None]
    if lp:
        if len(lp) > 1: d.line(lp, fill=P.CAND, width=3)
        lv = [h["look"]["match"] for h in hist if (h.get("look") or {}).get("match") is not None]
        for p, v in zip(lp, lv): d.rectangle([p[0] - 5, p[1] - 5, p[0] + 5, p[1] + 5], fill=P.CAND); d.text((p[0] + 10, p[1] - 8), f"LOOK {v:.1f} %", fill=P.CAND, font=P.F[13])
        d.text((x1 - 260, y0 - 30), "blue = SOUND match %, orange = LOOK %", fill=P.INK2, font=P.F[12])
    d.text((24, H - 40), "Higher is closer to the reference. Bars = match % of each run; line = progress.", fill=P.INK2, font=P.F[12])
    img.save(path)

def chart_areas(path, hist):
    from PIL import Image, ImageDraw
    import plots as P
    first, last = hist[0], hist[-1]; areas = [a for a in ORDER if a in last["areas"] or a in first["areas"]]
    W, H = 1100, 140 + 46 * len(areas); img = Image.new("RGB", (W, H), P.SURFACE); d = ImageDraw.Draw(img)
    d.text((24, 16), f"Per-area score: first run (run {int(first['run'][:3])}) vs latest (run {int(last['run'][:3])})", fill=P.INK, font=P.F[18])
    x0, x1 = 440, W - 70
    for i, a in enumerate(areas):
        y = 70 + 46 * i; d.text((24, y + 6), f"{AREA_NAME[a]} (weight {WEIGHTS[a]})", fill=P.INK, font=P.F[13])
        for j, (h, col) in enumerate(((first, (170, 196, 230)), (last, P.REF))):
            v = (h["areas"].get(a) or {}).get("score")
            if v is None: continue
            yy = y + j * 17; d.rectangle([x0, yy, x0 + (x1 - x0) * v / 100, yy + 14], fill=col); d.text((x0 + (x1 - x0) * v / 100 + 6, yy), f"{v:.0f}", fill=P.INK, font=P.F[12])
    d.text((24, H - 36), "Light = first run, dark = latest. 100 = no measured difference in that area.", fill=P.INK2, font=P.F[12])
    img.save(path)

def add_our_code(cps, source, scope, log):
    """0.7.0: per correction point, where in OUR source the matching functions are (Graphify; inferred from their names)."""
    try:
        import sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "code")); import where as W
        g, mirror, src = W.build(source, log)
        for c in cps:
            if c["area"] in W.AREA_WORDS:
                c["our_code"] = W.for_area(g, mirror, src, c["area"], scope, 4)
    except Exception as e: log(f"where-in-our-code skipped: {e}")

def refresh_clef(hist, histf, log):
    """Pick up Picture Review answers that arrived after their run; LOOK % is recomputed with the same LOOK-1 weights."""
    import sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "look")); import picture_review as CL
    changed = False
    for h in hist:
        lk = h.get("look") or {}
        if not lk or lk.get("error") or lk.get("review_source") == "Studio model" or not lk.get("clef_result"): continue
        r = CL.read_result(dict(expected_result=lk["clef_result"]))
        if r:
            lk["clef"] = r["score"]; parts = dict(shape=lk["shape"], light=lk["light"], clef=r["score"]); w = {k: LOOK_WEIGHTS[k] for k, v in parts.items() if v is not None}
            lk["match"] = round(sum(LOOK_WEIGHTS[k] * parts[k] for k in w) / sum(w.values()), 1); lk["weights_used"] = w; lk["review_source"] = "Studio model"; changed = True; log(f"Picture Review answer picked up for {h['run']}: {r['score']}")
    if changed: open(histf, "w").write("".join(json.dumps(h) + "\n" for h in hist))

def look_part(a, study, rdir, rid, log):
    """SHAPE + LIGHT measured on the two pictures, Picture Review asked through a job file. Returns the history entry."""
    import sys, shutil, shlex, subprocess
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "look")); import vector as V, shape as SH, light as LI, clef as CL
    ld = os.path.join(rdir, "look"); os.makedirs(ld, exist_ok=True); cand = os.path.join(ld, "candidate.png")
    if a.look_cand: shutil.copyfile(a.look_cand, cand)
    elif a.look_cand_cmd:
        r = subprocess.run(a.look_cand_cmd.replace("{out}", shlex.quote(cand)), shell=True, capture_output=True, text=True)
        if r.returncode or not os.path.exists(cand): raise RuntimeError(f"--look-cand-cmd failed: {r.stderr[-400:]}")
    else: raise RuntimeError("--look needs --look-cand <png> or --look-cand-cmd (a hosted third-party editor needs a window: by Dane's rule that goes to the Studio / MacBook 64)")
    refv = os.path.join(study, "look-reference"); rm = os.path.join(refv, "manifest.json")
    if not os.path.exists(rm) or json.load(open(rm)).get("source") != os.path.abspath(a.look):
        V.vectorize(os.path.abspath(a.look), refv, a.look_scale, log=log)
    sh = SH.compare(os.path.abspath(a.look), cand, os.path.join(ld, "shape"), a.look_scale, rm, None, log, "reference", f"run {rid}")
    lt = LI.score(os.path.abspath(a.look), os.path.join(ld, "shape", "cand-aligned.png"), rm, os.path.join(ld, "light"), log)
    info = CL.make_job(os.path.abspath(a.look), cand, os.path.join(ld, "clef"), f"{os.path.basename(study.rstrip('/'))} {rid}", log)
    # 0.7.0: Picture Review measured on this Mac always runs; the Studio model's answer is used instead when it has arrived
    import picture_review_local as PRL
    loc = PRL.review(os.path.abspath(a.look), os.path.join(ld, "shape", "cand-aligned.png"), os.path.join(ld, "review"), rm, a.look_scale, sh, lt, log)
    cr = CL.read_result(info)
    parts = dict(shape=sh["score"], light=lt["score"], clef=(cr or {}).get("score") if cr else loc["score"])
    w = {k: LOOK_WEIGHTS[k] for k, v in parts.items() if v is not None}
    m = round(sum(LOOK_WEIGHTS[k] * parts[k] for k in w) / sum(w.values()), 1) if w else None
    return dict(formula=LOOK_FORMULA, match=m, shape=sh["score"], light=lt["score"], clef=parts["clef"], review_source=("Studio model" if cr else "measured on this Mac"),
                review_local=loc["score"], review_answers=loc["answers"], weights_used=w, clef_job=(info or {}).get("job_file"),
                clef_result=(info or {}).get("expected_result"), clef_approval=(info or {}).get("approval"), clef_message=(info or {}).get("message"),
                shape_detail=dict(edges_f2=sh["edges_2px"]["f"], pieces_within=sh["pieces_within_pct"], text_within=sh["texts_within_pct"], pixels16=sh["pixels_within_16"],
                                  worst=[dict(id=p["id"], pos=p["pos_err"], size=p["size_err_pct"]) for p in sh["worst"][:6]]),
                light_detail=dict(profile_rms=lt["profile_rms_levels"], shadow_err=lt["shadow_err"], ref_key=lt["ref_key_light"].get("compass"), cand_key=lt["cand_key_light"].get("compass")),
                pictures=dict(grid=os.path.join(ld, "shape", "grid-side-by-side.png"), onion=os.path.join(ld, "shape", "onion.png"), edges=os.path.join(ld, "shape", "edges.png")))

def write_report(study, st, hist, cps, M, finds):
    last = hist[-1]; first = hist[0]; L = []
    delta = f", up from {first['match']:.1f} % on the first run ({first['run']})" if len(hist) > 1 and first["match"] is not None else ""
    L += [f"# AIM Benchmark study: {st['name']}", "",
          f"**Match {last['match']:.1f} %** on run {last['run']} ({last.get('label') or 'no label'}){delta}. Formula {FORMULA} (bottom of this page).", "",
          f"Reference: `{st['ref']}`  ", f"Latest candidate: `{last['cand']}`  ", f"Study folder: `{study}`", "",
          "![progress](progress.png)", "", "## Runs", "| run | when | what changed | match % | " + " | ".join(a for a in ORDER) + " |", "|---|---|---|---|" + "---|" * len(ORDER)]
    for h in hist:
        L.append(f"| {h['run']} | {h['time'][:16].replace('T', ' ')} | {h.get('label') or ''} | **{h['match']:.1f}** | " + " | ".join(f"{h['areas'][a]['score']:.0f}" if a in h["areas"] else "-" for a in ORDER) + " |")
    if any(h.get("look") for h in hist):
        L += ["", "## LOOK (pictures): SHAPE + LIGHT + Picture Review (" + LOOK_FORMULA + ")", "",
              "LOOK-1 = SHAPE 45 + LIGHT 35 + Picture Review 20 (the Studio vision model (Clef-flash) is weak on typography and sizes, so SHAPE measures those). A part with no result drops out and the rest are re-weighted.", "",
              "| run | LOOK % | SHAPE | LIGHT | Picture Review | edges F 2px | pieces within | text within | pixels 16/255 |", "|---|---|---|---|---|---|---|---|---|"]
        for h in hist:
            lk = h.get("look") or {}
            if not lk or lk.get("error"): L.append(f"| {h['run']} | {('error: ' + lk['error'][:60]) if lk.get('error') else '-'} | | | | | | | |"); continue
            sd = lk["shape_detail"]; L.append(f"| {h['run']} | **{lk['match']}** | {lk['shape']} | {lk['light']} | {lk['clef'] if lk['clef'] is not None else 'waiting'} | {sd['edges_f2']} | {sd['pieces_within']} | {sd['text_within']} | {sd['pixels16']} |")
        lk = hist[-1].get("look") or {}
        if lk and not lk.get("error"):
            L += ["", f"Worst pieces (latest): " + ", ".join(f"{w['id']} ({w['pos'] if w['pos'] is not None else 'missing'} px, {w['size']} %)" for w in lk["shape_detail"]["worst"]),
                  f"Key light: reference from the {lk['light_detail']['ref_key']}, candidate from the {lk['light_detail']['cand_key']}; profiles {lk['light_detail']['profile_rms']} levels RMS.",
                  f"Pictures: `{lk['pictures']['grid']}`, `{lk['pictures']['onion']}`, `{lk['pictures']['edges']}`.",
                  f"Picture Review: {'answered' if lk['clef'] is not None else 'job written, waiting'} - `{lk['clef_job']}`. {lk.get('clef_approval') or ''}"]
    L += ["", "![areas](areas.png)", "", "## What the code says (Analyze Anything, Deep, static)", "", (M or {}).get("verdict", "Analyze Anything was not run (--no-craft)."), ""]
    Dp = (M or {}).get("deep") or {}
    if Dp.get("functions_total"): L += [f"Ghidra 12.1.4 (bundled with AIM, static, no window): {Dp['functions_total']} functions found ({Dp['functions_named']} named), {Dp['callers_total']} call maths routines ({', '.join(Dp['math_names'][:12])}). Map: `{Dp['map']}`.", ""]
    elif Dp.get("encrypted"): L += [f"**Ghidra deep read:** {Dp['verdict']}", ""]
    elif Dp.get("error"): L += [f"Ghidra deep read failed: {Dp['error']}", ""]
    if M and M.get("project"): L += [f"Project: `{M['project']}` (brief, findings, unknowns, journal). Binary: `{M.get('binary')}` sha256 `{M.get('sha256', '')[:16]}...`.", ""]
    if finds: L += [f"Findings read from: {', '.join(sorted({f['project'] for f in finds}))} ({len(finds)} findings).", ""]
    L += ["## Correction points (biggest possible gain first)", "", "Observed = measured on both sides or read from the binary. Inferred = what that probably means. Findings keep the confidence they were recorded with.", ""]
    for c in cps:
        L += [f"### {c['name']}: {c['score']:.0f} / 100 (up to +{c['potential_points']:.1f} match points)", ""]
        for o in c["measured_observed"]: L.append(f"- Measured (observed): {o}")
        for o in c["code_observed"]: L.append(f"- Code (observed): {o}" + (f" [evidence {', '.join(c['code_evidence'])}]" if c["code_evidence"] else ""))
        if not c["code_observed"] and M and M.get("readable"): L.append("- Code (observed): nothing named for this area in the binary (absence only covers names, strings and imports; recorded as an unknown in the project).")
        for f in c["findings"]: L.append(f"- Finding {f['id']} ({f['project']}, {f['confidence']}): {f['statement']} [evidence {', '.join(f['evidence_ids'][:3])}]")
        for s in c["code_suggests_inferred"]: L.append(f"- Code suggests (inferred): {s}")
        for s in c["what_to_change"]: L.append(f"- **What to change:** {s}")
        for o in c.get("our_code") or []: L.append(f"- Our code (Graphify, inferred from the name): `{o['function']}` in `{o['file']}:{o['line']}` (edit with Serena or by hand)")
        if not c["what_to_change"]: L.append("- What to change: nothing over the line in this area at these settings.")
        L.append("")
    L += ["## How the match % is worked out (" + FORMULA + ", fixed)", "",
          "Every number both sides have becomes an error in dB-equivalents: dB/dBc as is (harmonics under the floor raised to it), phase / 10 deg, group delay x 2 per ms, "
          "attack/release 3 per doubling (6 when only one side has a time); minus the take-to-take spread; capped at 40. "
          "Area error E = RMS; area score = 100 x H / (H + E) with H = static 1, response 1, dynamics 1.5, gate 2, stereo 3, harmonics 6, noise 6. "
          "Null score = 100 x (1 - max(0, 10^(null/20) - 10^(floor/20))) on the gain-matched music null. "
          "Match % = weighted mean: static 20, dynamics 15, response 15, null 20, harmonics 10, gate 10, noise 5, stereo 5 (only areas measured). Latency is listed, not scored.",
          "", "Limits: the bench's own tests set the levels and frequencies; a multiband plug-in's band solo shapes are not measured here (only through the summed sweep), and settings are the ones in the device specs. "
          "The % compares two devices at these settings, not every setting."]
    open(os.path.join(study, "STUDY.md"), "w").write("\n".join(L) + "\n")

# ------------------------------------------------------------------ main
def cmd_study(a, B):
    study = a.out; os.makedirs(study, exist_ok=True); log = B.Log(os.path.join(study, "study.log")); prog = Progress(log)
    lockf = open(os.path.join(study, ".study.lock"), "w")
    try: bench_lock.flock(lockf, bench_lock.LOCK_EX | bench_lock.LOCK_NB)
    except OSError: log("another study run is using this folder; waiting for it"); bench_lock.flock(lockf, bench_lock.LOCK_EX)
    stf = os.path.join(study, "study.json"); histf = os.path.join(study, "history.jsonl")
    st = json.load(open(stf)) if os.path.exists(stf) else {}
    hist = [json.loads(l) for l in open(histf) if l.strip()] if os.path.exists(histf) else []
    if a.report_only:
        if not hist: raise SystemExit("no runs in this study yet")
        M = json.load(open(os.path.join(study, "craft", "code-map.json"))) if os.path.exists(os.path.join(study, "craft", "code-map.json")) else None
        if M and M.get("binary") and not a.no_deep and not (M.get("deep") or {}).get("functions_total") and not (M.get("deep") or {}).get("encrypted"):
            try: M["deep"] = deep_pass(study, M, prog); json.dump(M, open(os.path.join(study, "craft", "code-map.json"), "w"), indent=1)
            except Exception as e: log(f"Ghidra deep read failed: {e}")
        finds = all_findings(M, st.get("cany_import"))
        refresh_clef(hist, histf, log)
        J = json.load(open(os.path.join(hist[-1]["run_dir"], "bench.json"))); sc, rows = score(B, J); cps = correction_points(sc, rows, J, M, finds)
        chart_progress(os.path.join(study, "progress.png"), hist); chart_areas(os.path.join(study, "areas.png"), hist); write_report(study, st, hist, cps, M, finds)
        log(f"report rebuilt: {study}/STUDY.md"); return
    if not a.cand: raise SystemExit("study needs --cand (the recreation to measure against --ref)")
    if st.get("ref") and st["ref"] != a.ref:
        raise SystemExit(f"this study folder is for reference `{st['ref']}`; use another --out for a different reference")
    base = os.path.basename(os.path.abspath(study).rstrip("/")); base = os.path.basename(os.path.dirname(os.path.abspath(study))) if base.lower() in ("study", "aim-study") else base
    st.update(name=st.get("name") or base, ref=a.ref, created=st.get("created") or time.strftime("%Y-%m-%dT%H:%M:%S"),
              formula=FORMULA, cany_import=sorted(set((st.get("cany_import") or []) + (a.cany_import or []))))
    prog(0, f"AIM Benchmark {B.VERSION} study '{st['name']}': run {len(hist) + 1}, candidate {a.cand}")
    M = None
    if a.no_craft: prog(2, "Analyze Anything skipped (--no-craft)")
    else:
        try: M = craft_pass(study, a.ref, a, prog)
        except Exception as e: M = dict(verdict=f"Analyze Anything pass failed: {e}", readable=False, areas={}); log(f"craft pass error: {e}")
        prog(10, M.get("verdict", ""))
        if not a.no_deep and M.get("binary"):
            try: M["deep"] = deep_pass(study, M, prog)
            except Exception as e: M["deep"] = dict(error=str(e)); log(f"Ghidra deep read failed: {e} (the rest of the study carries on)")
            try: json.dump(M, open(os.path.join(study, "craft", "code-map.json"), "w"), indent=1)   # so --report-only keeps the Ghidra lines
            except Exception: pass
    # 2. the bench run, re-using reference renders when nothing about the reference changed
    n = len(hist) + 1; rid = f"{n:03d}-{slug(a.label or os.path.basename(a.cand.split('|')[0].split(':', 1)[-1]) or 'run')}"
    rdir = os.path.join(study, "runs", rid); ah = args_hash(a)
    prev = next((h for h in reversed(hist) if h.get("args_hash") == ah and os.path.isdir(os.path.join(h["run_dir"], "ref"))), None)
    if prev:
        os.makedirs(os.path.join(rdir, "ref"), exist_ok=True); linked = 0
        for f in glob.glob(os.path.join(prev["run_dir"], "ref", "*")):
            src = os.path.realpath(f); dst = os.path.join(rdir, "ref", os.path.basename(f))
            if os.path.isfile(src) and not os.path.exists(dst):
                try: os.symlink(src, dst); linked += 1
                except OSError: break
        prog(12, f"re-using {linked} reference renders from run {prev['run']} (same reference and test settings)")
    na = argparse.Namespace(**vars(a)); na.out = rdir
    prog(15, f"measuring (aim-bench run) into runs/{rid}; the bench writes its own steps to runs/{rid}/run.log")
    J = B.run(na)
    prog(85, "scoring")
    sc, rows = score(B, J)
    finds = all_findings(M, st["cany_import"])
    cps = correction_points(sc, rows, J, M, finds)
    if getattr(a, "cand_source", None): add_our_code(cps, a.cand_source, a.cand_scope, log)
    h = dict(run=rid, time=time.strftime("%Y-%m-%dT%H:%M:%S"), label=a.label, cand=a.cand, ref=a.ref, run_dir=rdir, args_hash=ah, formula=FORMULA,
             match=sc["match"], areas={k: dict(score=v["score"], error=v["error"], n=v["n"]) for k, v in sc["areas"].items()},
             differences=J["summary"]["differences_over_threshold"], null_music_gm=(J["summary"].get("cand_vs_ref_null_db", {}).get("music") or {}).get("gain_matched"))
    with open(histf, "a") as f: f.write(json.dumps(h) + "\n")
    hist.append(h); st["latest"] = dict(run=rid, match=sc["match"]); json.dump(st, open(stf, "w"), indent=1)
    json.dump(dict(score=sc, correction_points=cps, craft=dict(verdict=(M or {}).get("verdict"), project=(M or {}).get("project"), readability=(M or {}).get("readability")),
                   errors=[dict(area=r[0], key=r[1], ref=r[2], cand=r[3], error=r1(r[4], 3), unit=r[5]) for r in sorted(rows, key=lambda r: -r[4])]),
              open(os.path.join(rdir, "study-run.json"), "w"), indent=1, default=lambda o: None)
    if a.look:
        prog(86, "LOOK: SHAPE, LIGHT and the Picture Review job for the pictures")
        try: h["look"] = look_part(a, study, rdir, rid, log)
        except Exception as e: h["look"] = dict(error=str(e)); log(f"LOOK part failed: {e} (SOUND and CODE are unaffected)")
        lines = open(histf).read().splitlines(); lines[-1] = json.dumps(h); open(histf, "w").write("\n".join(lines) + "\n")
    prog(92, "charts and report")
    chart_progress(os.path.join(study, "progress.png"), hist); chart_areas(os.path.join(study, "areas.png"), hist); write_report(study, st, hist, cps, M, finds)
    if M and M.get("project") and M.get("readable"):
        top = "; ".join(f"{c['area']} {c['score']:.0f}" for c in cps[:4])
        CA(M.get("project_work") or M["project"], log).call("core-handoff-write", js=dict(text=(
            f"AIM Benchmark study {st['name']} run {rid}: match {sc['match']} % ({FORMULA}). Weakest areas: {top}. Report: {study}/STUDY.md. "
            f"Next: decompile around the parameter strings for the weakest area (native-function-pseudocode), record findings with evidence ids and an [area] prefix so the study links them. "
            f"Trap: names/strings are only what the binary exposes; {M.get('readability', '')}. Working copy: {M.get('project_work')} (the NAS copy is refreshed after each run).")))
        mirror_project(M)
    prev_m = hist[-2]["match"] if len(hist) > 1 else None
    if (h.get("look") or {}).get("match") is not None: log(f"[study] LOOK {h['look']['match']} % (SHAPE {h['look']['shape']}, LIGHT {h['look']['light']}, Picture Review {h['look']['clef'] if h['look']['clef'] is not None else 'waiting'})")
    prog(100, f"MATCH {sc['match']:.1f} %" + (f" (was {prev_m:.1f} % on run {hist[-2]['run']})" if prev_m is not None else "") + f"; report {study}/STUDY.md")
    return h
