"""aim-bench gate  (AIM Benchmark 0.9.0)  - the install gate: every ask of Dane's has a check, and an install needs a fresh PASS.

Dane (2026-12-06): "come up with a solution in his benchmark code to prevent request that involve specific functions and
looks to be met before install that agents will follow."

  aim-bench gate run    --requirements <REQUIREMENTS.json> [--out <dir>] [--only id,id]   run every check, write GATE.md
  aim-bench gate verify <bundle> --requirements <REQUIREMENTS.json>                       0 = this exact build passed
  aim-bench gate asks   --requirements <REQUIREMENTS.json>                                asks in ASKS.md with no check
  aim-bench gate new    --product "ClipShaper Plus" --out <REQUIREMENTS.json>             a starter file

REQUIREMENTS.json (one per product, in the product's NAS folder, next to ASKS.md):
{ "product": "...", "version": "...", "asks_file": ".../ASKS.md",
  "build":    {"bundles": [vst3, component], "tools_dir": "...", "source": "..."},     # the build being gated
  "previous": {"bundles": [...], "tools_dir": "..."},                                   # last installed / approved build
  "vars": {"SNAP": "{build.tools_dir}/SleekSnap_artefacts/Release/SleekSnap", ...},     # {name} substitutions
  "requirements": [ {"id", "asks": ["date or words that find the ask in ASKS.md"], "what": "plain words",
                     "kind": ..., "required": true (default), ...kind fields} ] }
Kinds:
  command       run a product check: "run" (shell, {out} = this check's folder); pass = exit 0 (or "exit"), no line matching
                any "fail_regex" (default ^FAIL), every "must_contain" present.
  params-order  "new" / "old" commands print one parameter per line; "line_regex" gives index, hint, id. Old ids keep
                their index and hint; new ids only after the last old one. (Dane's rule: new parameters go last.)
  ui-text       "make" (shell, writes pictures into {out}/pix) or "pictures" (glob); every picture is read with Vision:
                mojibake (â€ / Ã / Â / �) fails; a word cut short (a picture word that is the start of a UI word from the
                source, 2+ letters missing, and read the same way in the @2x picture too) fails; one line of text drawn
                over another fails; lines from the make step matching "make_fail_regex" (e.g. ^TEXTBAD) fail.
                "accepted": [{"match": regex, "why": "Dane OK'd ... (date)"}] signs off known findings. findings.png shows
                a crop of each finding.
  source-text   scan string literals under "source" for mojibake byte patterns and "banned" words.
  evidence      a LIVE capture made by an agent in a real host (Dane's live standards): "files" glob; each file must be
                newer than the build and, if "sidecar": true, have <file>.json with {"build_hash"} of THIS build; Vision
                assertions "ocr_present" / "ocr_absent"; "active_regions" [[x,y,w,h,min_stddev]] (waves moving, not blank).
  validate      pluginval (no GUI tests) + auval: "strictness".
  study         aim-bench study vs a reference: "ref", "ref_text", "min_match".
  null          "run_new" / "run_old" write WAVs; every pair must null below "max_db" (default -100 dB) unless its name is
                listed in "intended_changes".
  layout-geometry  run reference-free layout audit (0.10.0): optional "make", "layout" (layout.json/.daneplugin.json),
                "picture", "padding", "header_height", "fail_on_warn", "accepted". Writes layout-audit.png.
  ui-motion     verify live control-state & meter motion (0.10.0): optional "make", "spec" (or inline "layout"+"controls"),
                "scale", "check_bleed". Writes states-sheet.png.
  params-hygiene   check exposed DAW parameters via BenchHost list: rejects generic names (Parameter, Knob 1...),
                duplicate parameter names, empty text, or non-changing scales. Set "check_readout": true (default in
                gate new) to also enforce 3-digit + unit + +dB readout rules via check_param_readout; supports
                "accepted" and "accepted_hardware_dials" regex lists.
  state-roundtrip  save plugin state via BenchHost save-state, reload on a fresh instance with --state, and confirm
                audio matches direct parameter setup within "max_db" (default -120 dB).
  ui-resize        (0.11.0) reject non-uniform AffineTransform::scale(sx, sy), missing aspect lock on scaled editors,
                or stretched aspect captures.
  ui-popups        (0.11.0) reject PopupMenu anchored to container (`this`) instead of clicked control rect, missing
                LookAndFeel / withParentComponent (stock blue-grey fallback), and light/dark theme clashes.
  eq-filter-behavior  (0.11.0) reject Low Cut / High Cut EQ bands locked flat at 0 dB with no vertical drag Q bend
                or fixed-Q / fixed-slope DSP.
  ui-brand-hygiene (0.11.0) reject leaked third-party/reference brand names in UI text/OCR and flag unapproved
                non-typographic graphic icons/marks as NEEDS_APPROVAL [ask Dane] unless listed in "accepted_icons".
  ui-spectrum      (0.11.0) reject boxy stair-step FFT analyzers (order < 12, integer bin rounding, unsmoothed lineTo)
                and verify Pro-Q 3-smooth curve quality.
  ui-waveform      (0.11.0/0.13.2) reject coarse waveform ring buffers (< 1024 pts), uncurved strokes, and scrolling scope regressions (scope-subbass-aliasing, jagged-scope-curve, blocky-scope-bars)
                stimulus = 0.11.0/signals/ref-kick-lonlioni-04.wav & visual-refs/waveform-good-kick04-*.png.
  ui-presets-standard  (0.11.0 / 0.12.0) Master Bus Sauce preset bar & Preset Save UX standard (Factory/User tiers,
                in-window NameBox Save Preset dialog on every Save with Folder picker + Replace guard,
                no native OS save sheets, ~1.4 s SAVED flash with checked writes, Processor-level state +
                tab-switch hygiene, User Default, Copy/Paste, Init, Folder/Delete, plus section/tab presets).
  ui-chrome-standard   (0.11.0) Dane Audio chrome standard (Gear menu, JucePlugin_VersionString, TooltipWindow hover
                help toggle, GUI size choices down to 50%, small-screen startup clamp, corner resizer).
  ui-value-formatting  (0.12.0) reject unrounded floating-point UI text and parameter readouts (0.975066%, 6.94462%,
                excessive dB/ms/Hz/BPM/s decimals), enforcing 3-digit + unit + +dB readouts across source/OCR/BenchHost
                scales (see blocks/DaneNumbers.h). Supports "accepted" and "accepted_hardware_dials".
  ui-section-consistency  (0.12.0) require newly added sections/panels (especially MOVE boxes across RANDOM/PATTERN/
                HUMAN/PUSH) to reuse the plugin's existing canonical UI standard or prompt Dane before deviating.
  ui-text-alignment  (0.12.0) reject off-center or edge-colliding button/pill labels in UI screenshots (wired into ui-text too).
  ui-control-readouts  (0.12.0) require every knob, fader, and dual-thumb slider to expose a live moving numeric readout
                       (always visible or hover/drag value bubble; supports "accepted_numberless_controls").
  ref-parity           (0.12.3) require populated/active-state reference screenshots + ref-inventory completeness vs our captures
                       so post-capture workspaces/lanes/controls are never missed or silently stubbed out.
A check that cannot run counts as FAIL when required (never as a pass). GATE PASS = every required check passed.
Each run writes GATE.md + gate.json and a RECEIPT in <AIM Benchmark>/gate-receipts/<product>/<build hash>.json.
`verify` (for install scripts): the bundle's hash has a PASS receipt, made with today's REQUIREMENTS.json (same sha256),
its evidence files are unchanged, and the cheap checks (params-order, source-text) pass again now. Exit 0 or 1.
Honest limit: a receipt is a file; an agent could forge one by hand. `verify` re-hashing the evidence and re-running the
cheap checks makes that much harder, and gate-log.jsonl keeps every run in order.
"""
import argparse, fnmatch, glob, hashlib, json, os, re, shlex, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__)); AIM_VER_DIR = os.path.dirname(HERE); AIM = os.path.dirname(AIM_VER_DIR)
RECEIPTS = os.path.join(AIM, "gate-receipts"); IMGTOOL = os.path.join(AIM_VER_DIR, "bin", "ImgTool")
MOJIBAKE = re.compile("â€|Ã[\u0080-¿]|Â[\u0080-¿ ]|�|â\u0080")

def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()

def bundle_hash(paths):
    h = hashlib.sha256()
    for b in paths:
        if os.path.isfile(b): h.update(os.path.basename(b).encode()); h.update(sha_file(b).encode()); continue
        for r, _, fs in sorted(os.walk(b)):
            for f in sorted(fs):
                p = os.path.join(r, f)
                if os.path.islink(p) or f in (".DS_Store",) or "/_CodeSignature/" in p: continue
                h.update(os.path.relpath(p, os.path.dirname(b)).encode()); h.update(sha_file(p).encode())
    return h.hexdigest()

def subst(s, R, extra=None):
    if not isinstance(s, str): return s
    env = {"build.tools_dir": R["build"].get("tools_dir", ""), "build.source": R["build"].get("source", ""), "previous.tools_dir": (R.get("previous") or {}).get("tools_dir", ""),
           "build.bundle": R["build"]["bundles"][0], "previous.bundle": ((R.get("previous") or {}).get("bundles") or [""])[0]}
    env.update({k: v for k, v in (R.get("vars") or {}).items()})
    env.update({k: (shlex.quote(v) if k == "out" else v) for k, v in (extra or {}).items()})   # {out} has spaces: always quoted
    for _ in range(4):
        s2 = re.sub(r"\{([A-Za-z0-9_.]+)\}", lambda m: env.get(m.group(1), m.group(0)), s)
        if s2 == s: break
        s = s2
    return s

def sh(cmd, out_file, timeout):
    t0 = time.time()
    with open(out_file, "w") as f:
        try: r = subprocess.run(cmd, shell=True, stdout=f, stderr=subprocess.STDOUT, timeout=timeout); code = r.returncode
        except subprocess.TimeoutExpired: code = "timeout"
    return code, open(out_file, errors="replace").read(), round(time.time() - t0, 1)

# ------------------------------------------------------------------ kinds
def k_command(R, c, d):
    code, txt, s = sh(subst(c["run"], R, {"out": d}), os.path.join(d, "output.txt"), c.get("timeout_s", 1800))
    fails = [l for l in txt.splitlines() if any(re.search(p, l) for p in c.get("fail_regex", ["^FAIL"]))]
    missing = [m for m in c.get("must_contain", []) if not re.search(m, txt, re.M)]
    ok = code == c.get("exit", 0) and not fails and not missing
    return ok, f"exit {code}, {len(fails)} FAIL lines" + (f", missing {missing}" if missing else "") + f", {s} s", fails[:12] + [f"missing: {m}" for m in missing], [os.path.join(d, "output.txt")]

def parse_params(txt, rx):
    out = []
    for l in txt.splitlines():
        m = re.search(rx, l)
        if m: out.append(dict(index=int(m.group(1)), hint=m.group(2), id=m.group(3)))
    return out

def k_params(R, c, d):
    rx = c.get("line_regex", r"^(\d+) \| hint (\d+) \| (\S+) \|")
    _, new, _ = sh(subst(c["new"], R, {"out": d}), os.path.join(d, "params-new.txt"), 600)
    _, old, _ = sh(subst(c["old"], R, {"out": d}), os.path.join(d, "params-old.txt"), 600)
    N, O = parse_params(new, rx), parse_params(old, rx)
    if not N or not O: return False, f"could not read the parameter lists (new {len(N)}, old {len(O)})", [], [os.path.join(d, "params-new.txt"), os.path.join(d, "params-old.txt")]
    nid = {p["id"]: p for p in N}; bad = []
    for p in O:
        q = nid.get(p["id"])
        if q is None: bad.append(f"REMOVED id {p['id']} (was index {p['index']})")
        elif q["index"] != p["index"]: bad.append(f"MOVED {p['id']}: index {p['index']} -> {q['index']}")
        elif q["hint"] != p["hint"]: bad.append(f"HINT CHANGED {p['id']}: {p['hint']} -> {q['hint']}")
    last_old = max((nid[p["id"]]["index"] for p in O if p["id"] in nid), default=-1); oids = {p["id"] for p in O}
    early = [p for p in N if p["id"] not in oids and p["index"] < last_old]
    bad += [f"NEW id {p['id']} at index {p['index']} (before the last old one, {last_old})" for p in early]
    new_ids = [p["id"] for p in N if p["id"] not in oids]
    return not bad, f"{len(O)} old ids kept in place, {len(new_ids)} new at the end" if not bad else f"{len(bad)} problems ({len(O)} old, {len(N)} new list)", bad[:20], [os.path.join(d, "params-new.txt"), os.path.join(d, "params-old.txt")]

def ui_words(source):
    words = set()
    for r, _, fs in os.walk(source):
        for f in fs:
            if not f.endswith((".h", ".cpp", ".inc", ".hpp", ".mm")): continue
            try: t = open(os.path.join(r, f), errors="replace").read()
            except Exception: continue
            for lit in re.findall(r'"((?:[^"\\\n]|\\.){2,120})"', t):
                for w in re.findall(r"[A-Za-z][A-Za-z']+", lit): words.add(w.upper())
    return words

def ocr(png):
    out = png + ".ocr.json"
    if not os.path.exists(out): subprocess.run([IMGTOOL, "ocr", png, out], capture_output=True)
    return json.load(open(out)) if os.path.exists(out) else {"texts": []}

def k_ui_text(R, c, d):
    files = []
    if c.get("make"):
        code, txt, s = sh(subst(c["make"], R, {"out": d}), os.path.join(d, "make.txt"), c.get("timeout_s", 3600))
        files.append(os.path.join(d, "make.txt"))
    else: txt, code = "", 0
    pics = sorted(glob.glob(subst(c.get("pictures", "{out}/pix/*.png").replace("{out}", d.replace("{", "{{")), R)))
    if c.get("only_1x", True): pics = [p for p in pics if "@2x" not in p]
    if not pics: return False, "no pictures to read", [], files
    words = ui_words(subst(c.get("source", "{build.source}"), R)); bad = []
    for l in txt.splitlines():
        if any(re.search(p, l) for p in c.get("make_fail_regex", [])): bad.append(f"make step: {l.strip()[:140]}")
    # pictures from the make step's own folder are read for the 2x confirmation too
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(6) as ex: results = list(ex.map(ocr, pics))
    ignore = set(w.upper() for w in c.get("ignore_words", [])); crops = []
    def words_of(o): return {w.upper() for t in o.get("texts", []) for w in re.findall(r"[A-Za-z]{3,}", t["text"])}
    for p, o in zip(pics, results):
        name = os.path.basename(p); boxes = []; two = None
        for t in o.get("texts", []):
            s = t["text"]
            if MOJIBAKE.search(s): bad.append(f"{name}: mojibake in '{s[:60]}'"); crops.append((p, t))
            for w in re.findall(r"[A-Za-z]{3,}", s):
                W = w.upper()
                if W in words or W in ignore or not w.isupper(): continue
                longer = sorted(x for x in words if x.startswith(W) and len(x) >= len(W) + 2)
                if not longer or (t.get("confidence") or 0) < 0.5: continue
                # a misread of one picture is common: the cut word must also be read in the 2x picture (an independent read)
                p2 = p.replace(".png", "@2x.png")
                if os.path.exists(p2):
                    two = two if two is not None else words_of(ocr(p2))
                    if W not in two: continue
                bad.append(f"{name}: '{w}' looks cut off ({longer[0]}?) in '{s[:50]}'"); crops.append((p, t))
            boxes.append((t["x"], t["y"], t["w"], t["h"], s))
        hs = sorted(b[3] for b in boxes); line = hs[len(hs) // 2] if hs else 0
        single = [b for b in boxes if b[3] <= 1.6 * line]          # one-line boxes only (a paragraph read as one block is not text over text)
        for i in range(len(single)):
            for j in range(i + 1, len(single)):
                a, b = single[i], single[j]; ix = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])); iy = max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
                if (ix * iy > 0.4 * min(a[2] * a[3], b[2] * b[3]) and iy > 0.5 * min(a[3], b[3])) or (iy > 0.65 * min(a[3], b[3]) and ix > 2.5 and ix * iy > 0.15 * min(a[2] * a[3], b[2] * b[3])):
                    bad.append(f"{name}: text over text: '{a[4][:30]}' / '{b[4][:30]}'"); crops.append((p, dict(x=min(a[0], b[0]), y=min(a[1], b[1]), w=max(a[0] + a[2], b[0] + b[2]) - min(a[0], b[0]), h=max(a[1] + a[3], b[1] + b[3]) - min(a[1], b[1]), text=a[4])))
        if c.get("check_button_alignment", True):
            sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
            import ui_standards as US
            for _, msg, box in US.check_button_text_alignment(p, ocr_data=o):
                bad.append(msg)
                crops.append((p, box))
    acc = [(re.compile(x["match"]), x.get("why", "")) for x in c.get("accepted", [])]
    accepted = [f for f in bad if any(rx.search(f) for rx, _ in acc)]; bad = [f for f in bad if f not in accepted]
    if crops: contact_sheet(crops[:40], os.path.join(d, "findings.png"))
    json.dump(dict(pictures=len(pics), findings=bad, accepted=accepted), open(os.path.join(d, "ui-text.json"), "w"), indent=1)
    return not bad, f"{len(pics)} pictures read, {len(bad)} findings" + (f" ({len(accepted)} accepted)" if accepted else "") + (", look: findings.png" if crops else ""), bad[:25], files + [os.path.join(d, "ui-text.json")]

def contact_sheet(items, out):
    """A crop of every finding with a red box, so a person can see it at a glance."""
    from PIL import Image, ImageDraw
    tiles = []
    for p, t in items:
        try: im = Image.open(p).convert("RGB")
        except Exception: continue
        x, y, w, h = t["x"], t["y"], t["w"], t["h"]; pad = 40
        c = im.crop((max(0, int(x - pad)), max(0, int(y - pad)), min(im.width, int(x + w + pad)), min(im.height, int(y + h + pad)))); dr = ImageDraw.Draw(c)
        dr.rectangle([min(pad, x), min(pad, y), min(pad, x) + w, min(pad, y) + h], outline=(255, 40, 40), width=2)
        lab = Image.new("RGB", (max(c.width, 420), 22), (30, 30, 30)); ImageDraw.Draw(lab).text((5, 4), f"{os.path.basename(p)}: {t.get('text', '')[:50]}", fill=(255, 255, 255))
        tile = Image.new("RGB", (max(c.width, 420), c.height + 22), (20, 20, 20)); tile.paste(lab, (0, 0)); tile.paste(c, (0, 22)); tiles.append(tile)
    if not tiles: return
    W = min(1600, max(t.width for t in tiles)); H = sum(t.height + 8 for t in tiles); sheet = Image.new("RGB", (W, H), (12, 12, 12)); yy = 0
    for t in tiles: sheet.paste(t, (0, yy)); yy += t.height + 8
    sheet.save(out)

def k_source_text(R, c, d):
    src = subst(c.get("source", "{build.source}"), R); bad = []
    for r, _, fs in os.walk(src):
        for f in fs:
            if not f.endswith((".h", ".cpp", ".inc", ".hpp", ".mm", ".json", ".xml")): continue
            p = os.path.join(r, f)
            try: t = open(p, encoding="utf-8", errors="replace").read()
            except Exception: continue
            for i, line in enumerate(t.splitlines(), 1):
                if '"' not in line: continue
                for lit in re.findall(r'"((?:[^"\\\n]|\\.)*)"', line):
                    if MOJIBAKE.search(lit): bad.append(f"{os.path.relpath(p, src)}:{i}: mojibake '{lit[:50]}'")
                    for w in c.get("banned", []):
                        if w.lower() in lit.lower(): bad.append(f"{os.path.relpath(p, src)}:{i}: banned words '{w}' in '{lit[:60]}'")
    open(os.path.join(d, "source-text.txt"), "w").write("\n".join(bad) + "\n")
    return not bad, f"{len(bad)} findings in the source's text", bad[:20], [os.path.join(d, "source-text.txt")]

def k_evidence(R, c, d, build_hash, build_mtime):
    files = sorted(glob.glob(subst(c["files"], R))); bad = []; used = []
    if not files: return False, "no live capture found (make it in the real host, then run the gate again)", [f"missing: {c['files']}"], []
    for p in files:
        name = os.path.basename(p)
        if c.get("newer_than_build", True) and os.path.getmtime(p) < build_mtime: bad.append(f"{name}: older than this build"); continue
        if c.get("sidecar"):
            sc = p + ".json"
            if not os.path.exists(sc) or json.load(open(sc)).get("build_hash") != build_hash: bad.append(f"{name}: no sidecar with this build's hash"); continue
        if p.lower().endswith(".png"):
            o = ocr(p); text = " ".join(t["text"] for t in o.get("texts", [])).upper()
            for w in c.get("ocr_absent", []):
                if w.upper() in text: bad.append(f"{name}: shows '{w}'")
            for w in c.get("ocr_present", []):
                if w.upper() not in text: bad.append(f"{name}: '{w}' not found")
            if c.get("active_regions"):
                import numpy as np
                from PIL import Image
                im = np.asarray(Image.open(p).convert("L")).astype(float)
                for x, y, w, h, mn in c["active_regions"]:
                    sd = float(im[int(y):int(y + h), int(x):int(x + w)].std())
                    if sd < mn: bad.append(f"{name}: region {x},{y},{w},{h} is flat (spread {sd:.1f} < {mn}): nothing moving")
        used.append(p)
    return not bad and bool(used), f"{len(used)} capture(s) checked, {len(bad)} findings", bad[:20], used

def k_validate(R, c, d):
    vp = os.path.join(AIM_VER_DIR, "validate.py"); ok_all = True; lines = []; ev = []
    for b in R["build"]["bundles"]:
        dd = os.path.join(d, os.path.basename(b).replace(" ", "_")); r = subprocess.run([sys.executable, os.path.join(AIM_VER_DIR, "bench.py"), "validate", b, "--out", dd, "--strictness", str(c.get("strictness", 5))], capture_output=True, text=True)
        md = open(os.path.join(dd, "VALIDATE.md")).read() if os.path.exists(os.path.join(dd, "VALIDATE.md")) else ""
        ok = md.count("| PASS |") > 0 and "| FAIL |" not in md; ok_all &= ok; lines.append(f"{os.path.basename(b)}: {'PASS' if ok else 'FAIL'}"); ev.append(os.path.join(dd, "VALIDATE.md"))
    return ok_all, "; ".join(lines), [l for l in lines if "FAIL" in l], ev

def k_study(R, c, d):
    cmd = [sys.executable, os.path.join(AIM_VER_DIR, "bench.py"), "study", "--ref", subst(c["ref"], R), "--cand", "plugin:" + R["build"]["bundles"][0], "--out", os.path.join(d, "study"), "--label", R.get("version", "gate"), "--no-craft", "--no-deep"]
    for kv in c.get("ref_text", []): cmd += ["--ref-text", kv]
    for kv in c.get("cand_text", []): cmd += ["--cand-text", kv]
    subprocess.run(cmd, capture_output=True, text=True); st = os.path.join(d, "study", "study.json")
    if not os.path.exists(st): return False, "study did not finish", [], [os.path.join(d, "study", "study.log")]
    m = json.load(open(st))["latest"]["match"]; need = c.get("min_match", 80)
    return m >= need, f"match {m} % (needs {need}, MATCH-1)", [] if m >= need else [f"match {m} < {need}"], [os.path.join(d, "study", "STUDY.md")]

def k_null(R, c, d):
    import numpy as np
    sys.path.insert(0, AIM_VER_DIR); import bench as B
    for side in ("run_old", "run_new"):
        od = os.path.join(d, side); os.makedirs(od, exist_ok=True); sh(subst(c[side], R, {"out": od}), os.path.join(d, side + ".txt"), c.get("timeout_s", 1800))
    bad = []; n = 0; worst = -400.0
    for f in sorted(glob.glob(os.path.join(d, "run_old", "*.wav"))):
        g = os.path.join(d, "run_new", os.path.basename(f)); name = os.path.basename(f)
        if not os.path.exists(g): bad.append(f"{name}: missing in the new build"); continue
        a, _ = B.read_wav(f); b, _ = B.read_wav(g); m = min(len(a), len(b)); diff = float(np.max(np.abs(a[:m] - b[:m]))) if m else 1.0
        db = 20 * np.log10(max(diff, 1e-20)); n += 1; worst = max(worst, db)
        if db > c.get("max_db", -100) and not any(fnmatch.fnmatch(name, p) for p in c.get("intended_changes", [])): bad.append(f"{name}: differs by {db:.1f} dB (not a listed intended change)")
    return n > 0 and not bad, f"{n} renders compared, worst {worst:.1f} dB", bad[:20], [os.path.join(d, "run_new.txt")]

# ------------------------------------------------------------------ 0.10.0 gates
GENERIC_PARAM_RX = re.compile(r"^(parameter|param|knob|slider|button|switch|wheel|control|untitled)\s*\d*$", re.I)

def k_layout_geometry(R, c, d):
    ev = []
    if c.get("make"):
        sh(subst(c["make"], R, {"out": d}), os.path.join(d, "make.txt"), c.get("timeout_s", 1800))
        ev.append(os.path.join(d, "make.txt"))
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import layout_audit as LA
    lp = subst(c["layout"], R, {"out": d}) if c.get("layout") else None
    pp = subst(c["picture"], R, {"out": d}) if c.get("picture") else None
    res = LA.audit_layout(d, layout_path=lp, picture_path=pp, padding=c.get("padding"), header_height=c.get("header_height"), scale=float(c.get("scale", 2.0)), align_tol=float(c.get("align_tol", 5.0)), spacing_tol=float(c.get("spacing_tol", 4.0)))
    acc = [re.compile(x["match"]) for x in c.get("accepted", [])]
    bad = [iss["msg"] for iss in res["issues"] if (iss["severity"] == "error" or c.get("fail_on_warn")) and not any(rx.search(iss["msg"]) for rx in acc)]
    ev += [os.path.join(d, "layout-audit.json"), os.path.join(d, "layout-audit.png")]
    return not bad, f"score {res['score']}/100 ({res['errors']} errors, {res['warnings']} warnings)", bad[:20], ev

def k_ui_motion(R, c, d):
    ev = []
    if c.get("make"):
        sh(subst(c["make"], R, {"out": d}), os.path.join(d, "make.txt"), c.get("timeout_s", 1800))
        ev.append(os.path.join(d, "make.txt"))
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import states as ST
    if c.get("spec"):
        sp = subst(c["spec"], R, {"out": d})
    else:
        sp = {
            "layout": subst(c.get("layout", ""), R, {"out": d}),
            "scale": c.get("scale", 1.0),
            "check_bleed": c.get("check_bleed", False),
            "require_readout": c.get("require_readout", False),
            "controls": c.get("controls", []),
        }
    res = ST.check_states(sp, d)
    bad = [f"{r['id']}: {r['reason']}" for r in res["results"] if not r["pass"]]
    ev.append(os.path.join(d, "states.json"))
    if res.get("image"): ev.append(res["image"])
    return res["pass"], f"{res['passed']}/{res['total']} controls verified active", bad[:20], ev

def k_params_hygiene(R, c, d):
    benchhost = os.path.join(AIM_VER_DIR, "bin", "BenchHost")
    out_txt = os.path.join(d, "params-list.json")
    if c.get("list_cmd"):
        code, txt, _ = sh(subst(c["list_cmd"], R, {"out": d}), out_txt, 120)
        if code != 0: return False, f"list_cmd exited {code}", [], [out_txt]
        data = json.loads(txt)
    else:
        bundle = subst(c.get("bundle", "{build.bundle}"), R, {"out": d})
        r = subprocess.run([benchhost, "list", bundle], capture_output=True, text=True, timeout=120)
        open(out_txt, "w").write(r.stdout + (("\n" + r.stderr) if r.stderr else ""))
        if r.returncode != 0: return False, f"BenchHost list failed: {r.stderr.strip()[:120]}", [], [out_txt]
        data = json.loads(r.stdout)
    params = data.get("parameters") or []
    if not params: return False, "no exposed parameters found", [], [out_txt]
    bad = []; seen = {}
    acc = [re.compile(x["match"]) for x in c.get("accepted", [])]
    hw_rxs = [re.compile(x["match"] if isinstance(x, dict) else str(x), re.I) for x in c.get("accepted_hardware_dials", [])]
    enforce_readout = bool(c.get("check_readout", False))
    readout_notes = []
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    for p in params:
        nm = str(p.get("name", "")).strip()
        idx = p.get("index", "?")
        if not nm or GENERIC_PARAM_RX.match(nm):
            bad.append(f"param #{idx}: generic/placeholder name '{nm}'")
        key = nm.lower()
        if key in seen:
            bad.append(f"param #{idx} '{nm}': duplicate name (already at #{seen[key]})")
        else:
            seen[key] = idx
        sc = p.get("scale") or []
        if sc and all(not str(x).strip() for x in sc):
            bad.append(f"param #{idx} '{nm}': empty display text across 0..1 scale")
        elif sc and p.get("steps", 0) != 1 and len(set(str(x).strip() for x in sc)) <= 1:
            bad.append(f"param #{idx} '{nm}': constant display text across 0..1 ({sc[0]})")
        lab = str(p.get("label", "")).strip()
        is_hw = bool(hw_rxs and any(rx.search(nm) for rx in hw_rxs))
        noted_this_param = False
        for val_txt in sc:
            raw_txt = str(val_txt)
            if enforce_readout:
                if is_hw:
                    break
                reasons = US.check_param_readout(nm, raw_txt, lab, scale=sc)
                if reasons:
                    bad.append(f"param #{idx} '{nm}': readout '{raw_txt}' ({reasons[0]}) — see blocks/DaneNumbers.h")
                    break
            else:
                joined = f"{raw_txt.strip()} {lab}".strip() if (lab and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", raw_txt.strip()) and not raw_txt.strip().lower().endswith(lab.lower())) else raw_txt
                reasons = US.check_display_value_precision(joined)
                if reasons:
                    bad.append(f"param #{idx} '{nm}': unrounded scale value '{raw_txt}' ({reasons[0]})")
                    break
                if not is_hw and not noted_this_param:
                    r_full = US.check_param_readout(nm, raw_txt, lab, scale=sc)
                    if r_full:
                        readout_notes.append(f"param #{idx} '{nm}': readout '{raw_txt}' ({r_full[0]})")
                        noted_this_param = True
    bad = [b for b in bad if not any(rx.search(b) for rx in acc)]
    ev = [out_txt]
    if readout_notes and not enforce_readout:
        notes_p = os.path.join(d, "readout-notes.txt")
        open(notes_p, "w").write("\n".join(readout_notes) + "\n")
        ev.append(notes_p)
    note_sfx = f" (+{len(readout_notes)} readout notes; set check_readout:true to enforce)" if (readout_notes and not enforce_readout) else ""
    return not bad, f"{len(params)} parameters checked, {len(bad)} hygiene findings{note_sfx}", bad[:25], ev

def k_state_roundtrip(R, c, d):
    import math, numpy as np
    sys.path.insert(0, AIM_VER_DIR); import bench as B
    benchhost = os.path.join(AIM_VER_DIR, "bin", "BenchHost")
    bundle = subst(c.get("bundle", "{build.bundle}"), R, {"out": d})
    rate = int(c.get("rate", 48000))
    sets = list(c.get("set") or [])
    texts = list(c.get("text") or [])
    if not sets and not texts:
        r = subprocess.run([benchhost, "list", bundle], capture_output=True, text=True, timeout=120)
        if r.returncode == 0:
            ps = json.loads(r.stdout).get("parameters") or []
            if ps: sets.append(f"{ps[0]['name']}=0.73")
    st_file = os.path.join(d, "saved.state")
    save_cmd = [benchhost, "save-state", bundle, "--rate", str(rate)]
    for kv in sets: save_cmd += ["--set", kv]
    for kv in texts: save_cmd += ["--text", kv]
    save_cmd.append(st_file)
    rs = subprocess.run(save_cmd, capture_output=True, text=True, timeout=120)
    open(os.path.join(d, "save-state.log"), "w").write(rs.stdout + "\n" + rs.stderr)
    if rs.returncode != 0 or not os.path.exists(st_file):
        return False, f"save-state failed: {rs.stderr.strip()[:140]}", [], [os.path.join(d, "save-state.log")]
    t = np.arange(int(1.2 * rate)) / rate
    probe = 0.25 * (np.sin(2 * np.pi * 220 * t) + np.sin(2 * np.pi * 1000 * t) + np.sin(2 * np.pi * 5000 * t)) / 3.0
    in_wav = os.path.join(d, "probe_in.wav")
    direct_wav = os.path.join(d, "direct_out.wav")
    recalled_wav = os.path.join(d, "recalled_out.wav")
    B.write_wav(in_wav, np.stack([probe, probe], 1), rate)
    cmd1 = [benchhost, "render", bundle, "--rate", str(rate)] + [x for kv in sets for x in ("--set", kv)] + [x for kv in texts for x in ("--text", kv)] + [in_wav, direct_wav]
    cmd2 = [benchhost, "render", bundle, "--rate", str(rate), "--state", st_file, in_wav, recalled_wav]
    r1_sub = subprocess.run(cmd1, capture_output=True, text=True, timeout=120)
    r2_sub = subprocess.run(cmd2, capture_output=True, text=True, timeout=120)
    if r1_sub.returncode or r2_sub.returncode:
        return False, "BenchHost render failed during roundtrip", [r1_sub.stderr[:140], r2_sub.stderr[:140]], [st_file]
    a, _ = B.read_wav(direct_wav); b, _ = B.read_wav(recalled_wav)
    m = min(len(a), len(b))
    diff = float(np.max(np.abs(a[:m] - b[:m]))) if m else 1.0
    db = 20 * math.log10(max(diff, 1e-20)) if diff > 0 else -300.0
    max_db = float(c.get("max_db", -120.0))
    ok = db <= max_db
    return ok, f"state roundtrip null {db:.1f} dB (max {max_db} dB)", [] if ok else [f"recalled state diverges from direct parameter state by {db:.1f} dB"], [st_file, os.path.join(d, "save-state.log")]

# ------------------------------------------------------------------ 0.11.0 base-level UI / EQ / Brand gates
def _opt_pictures(R, c, d):
    pics = c.get("pictures") if "pictures" in c else R["build"].get("pictures")
    if not pics:
        return None
    if isinstance(pics, str):
        return subst(pics, R, {"out": d})
    return [subst(p, R, {"out": d}) for p in pics]

def k_ui_resize(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    pics = _opt_pictures(R, c, d)
    res = US.audit_ui_resize(d, source_dir=src, pictures=pics, accepted=c.get("accepted"))
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['files_scanned']} files, {res['errors']} errors, {res['warnings']} warnings", bad[:20], [os.path.join(d, "ui-resize.json"), os.path.join(d, "UI-RESIZE.md")]

def k_ui_popups(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    pics = _opt_pictures(R, c, d)
    res = US.audit_ui_popups(d, source_dir=src, pictures=pics, accepted=c.get("accepted"))
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['files_scanned']} files, {res['pictures_scanned']} pics, {res['errors']} errors", bad[:20], [os.path.join(d, "ui-popups.json"), os.path.join(d, "UI-POPUPS.md")]

def k_eq_filter_behavior(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    bnd = subst(c.get("bundle", "{build.bundle}"), R, {"out": d}) if (c.get("eq_config") and (c.get("bundle") or R["build"].get("bundles"))) else None
    pics = _opt_pictures(R, c, d)
    res = US.audit_eq_filter_behavior(d, source_dir=src, bundle=bnd, eq_config=c.get("eq_config"), require_eq=bool(c.get("require_eq", False)), accepted=c.get("accepted"), pictures=pics, eq_rect=c.get("eq_rect"))
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['summary_note']}; {res['errors']} errors", bad[:20], [os.path.join(d, "eq-filter-behavior.json"), os.path.join(d, "EQ-FILTER-BEHAVIOR.md")]

def k_ui_brand_hygiene(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    pics = _opt_pictures(R, c, d)
    res = US.audit_ui_brand_hygiene(
        d, source_dir=src, pictures=pics, product=R.get("product", ""),
        accepted=c.get("accepted"), accepted_icons=c.get("accepted_icons"), forbidden_brands=c.get("forbidden_brands"),
    )
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['errors']} errors ({res['needs_approval']} needs approval)", bad[:20], [os.path.join(d, "ui-brand-hygiene.json"), os.path.join(d, "UI-BRAND-HYGIENE.md")]

def k_ui_spectrum(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    pics = _opt_pictures(R, c, d)
    res = US.audit_ui_spectrum(d, source_dir=src, pictures=pics, accepted=c.get("accepted"))
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['summary_note']}; {res['errors']} errors", bad[:20], [os.path.join(d, "ui-spectrum.json"), os.path.join(d, "UI-SPECTRUM.md")]

def k_ui_waveform(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    pics = _opt_pictures(R, c, d)
    res = US.audit_ui_waveform(d, source_dir=src, pictures=pics, mode=c.get("mode", "auto"), accepted=c.get("accepted"))
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['summary_note']}; {res['errors']} errors", bad[:20], [os.path.join(d, "ui-waveform.json"), os.path.join(d, "UI-WAVEFORM.md")]

def k_ui_presets_standard(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    res = US.audit_ui_presets_standard(
        d,
        source_dir=src,
        require_section_presets=c.get("require_section_presets"),
        require_folder_picker=c.get("require_folder_picker"),
        accepted=c.get("accepted"),
    )
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['errors']} errors, {res.get('warnings', 0)} warnings (multi_section={res.get('multi_section_detected')})", bad[:20], [os.path.join(d, "ui-presets-standard.json"), os.path.join(d, "UI-PRESETS-STANDARD.md")]

def k_ui_chrome_standard(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    res = US.audit_ui_chrome_standard(d, source_dir=src, accepted=c.get("accepted"))
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['errors']} errors", bad[:20], [os.path.join(d, "ui-chrome-standard.json"), os.path.join(d, "UI-CHROME-STANDARD.md")]

def k_ui_value_formatting(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    pics = _opt_pictures(R, c, d)
    bundle = subst(c.get("bundle", "{build.bundle}"), R, {"out": d}) or None
    res = US.audit_ui_value_formatting(
        d,
        source_dir=src,
        pictures=pics,
        bundle=bundle,
        accepted=c.get("accepted"),
        accepted_hardware_dials=c.get("accepted_hardware_dials"),
    )
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['errors']} errors", bad[:20], [os.path.join(d, "ui-value-formatting.json"), os.path.join(d, "UI-VALUE-FORMATTING.md")]

def k_ui_section_consistency(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    pics = _opt_pictures(R, c, d)
    res = US.audit_ui_section_consistency(d, source_dir=src, pictures=pics, accepted_deviations=c.get("accepted_deviations"), accepted=c.get("accepted"))
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['errors']} errors ({len(res.get('move_panels_found', []))} MOVE panels)", bad[:20], [os.path.join(d, "ui-section-consistency.json"), os.path.join(d, "UI-SECTION-CONSISTENCY.md")]

def k_ui_text_alignment(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    pics = _opt_pictures(R, c, d)
    res = US.audit_ui_text_alignment(d, source_dir=src, pictures=pics, accepted=c.get("accepted"))
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['errors']} errors, {res.get('warnings', 0)} warnings", bad[:20], [os.path.join(d, "ui-text-alignment.json"), os.path.join(d, "UI-TEXT-ALIGNMENT.md")]

def k_ui_control_readouts(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    pics = _opt_pictures(R, c, d)
    lay = subst(c["layout"], R, {"out": d}) if c.get("layout") else None
    sp = subst(c["spec"], R, {"out": d}) if c.get("spec") else None
    res = US.audit_ui_control_readouts(
        d,
        source_dir=src,
        pictures=pics,
        layout_path=lay,
        spec_path=sp,
        accepted_numberless_controls=c.get("accepted_numberless_controls"),
        accepted=c.get("accepted"),
    )
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    return res["pass"], f"{res['errors']} errors", bad[:20], [os.path.join(d, "ui-control-readouts.json"), os.path.join(d, "UI-CONTROL-READOUTS.md")]

def k_ref_parity(R, c, d):
    sys.path.insert(0, os.path.join(AIM_VER_DIR, "look"))
    import ui_standards as US
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    rp = c.get("ref_pictures") or R["build"].get("ref_pictures")
    op = c.get("our_pictures") or c.get("pictures") or R["build"].get("pictures")
    inv = c.get("inventory") or R["build"].get("ref_inventory")
    res = US.audit_ref_parity(
        d,
        ref_pictures=subst(rp, R, {"out": d}) if isinstance(rp, str) else rp,
        our_pictures=subst(op, R, {"out": d}) if isinstance(op, str) else op,
        inventory_path=subst(inv, R, {"out": d}) if isinstance(inv, str) else inv,
        source_dir=src,
        accepted_omissions=c.get("accepted_omissions") or [],
        min_coverage=float(c.get("min_coverage", 0.70)),
    )
    bad = [iss["msg"] for iss in res["issues"] if iss["severity"] == "error"]
    ev = [p for p in (os.path.join(d, "ref-parity.json"), os.path.join(d, "REF-PARITY.md"), os.path.join(d, "ref-parity-sheet.png")) if os.path.isfile(p)]
    return res["pass"], f"coverage={res['coverage']*100:.0f}%, missing={len(res['missing_features'])}, {res['errors']} errors", bad[:20], ev

def k_audio_baseline(R, c, d):
    sys.path.insert(0, AIM_VER_DIR)
    import doctor as DOC
    bundle = subst(c.get("bundle", "{build.bundle}"), R, {"out": d})
    res = DOC.audit_doctor(
        bundle,
        d,
        mode=c.get("mode", "clean-init"),
        rate=int(c.get("rate", 48000)),
        sets=list(c.get("set") or []),
        texts=list(c.get("text") or []),
        probe_modules=bool(c.get("probe_modules", False)),
        modules=c.get("modules"),
        module_filter=c.get("module_filter"),
        max_modules=int(c.get("max_modules", 40)),
        max_gain_db=c.get("max_gain_db"),
        max_dev_db=c.get("max_dev_db"),
        max_thd_db=c.get("max_thd_db"),
        max_noise_dbfs=c.get("max_noise_dbfs"),
        max_module_jump_db=float(c.get("max_module_jump_db", 0.5)),
        strict=bool(c.get("strict", False)),
    )
    findings = list(res["errors"]) + [f"WARN: {w}" for w in res["warnings"][:10]]
    return res["passed"], res["summary"], findings[:25], [
        os.path.join(d, "doctor.json"),
        os.path.join(d, "DOCTOR.md"),
        os.path.join(d, "doctor-sheet.png"),
    ]

def k_audio_aliasing(R, c, d):
    sys.path.insert(0, AIM_VER_DIR)
    import doctor as DOC
    bundle = subst(c.get("bundle", "{build.bundle}"), R, {"out": d})
    src = subst(c.get("source", "{build.source}"), R, {"out": d}) or None
    res = DOC.audit_aliasing(
        bundle,
        d,
        rate=int(c.get("rate", 48000)),
        sets=list(c.get("set") or []),
        texts=list(c.get("text") or []),
        source_dir=src,
        max_alias_dbc=float(c.get("max_alias_dbc", -70.0)),
        require_oversampling=bool(c.get("require_oversampling", False)),
        allow_default_on=bool(c.get("allow_default_on", False)),
        accepted_no_oversample=bool(c.get("accepted_no_oversample", False)),
        os_test_text=str(c.get("os_test_text", "4x")),
    )
    findings = list(res["errors"]) + [f"WARN: {w}" for w in res["warnings"][:10]]
    return res["passed"], res["summary"], findings[:25], [
        os.path.join(d, "aliasing.json"),
        os.path.join(d, "ALIASING.md"),
        os.path.join(d, "aliasing-sheet.png"),
    ]

# ------------------------------------------------------------------ run / verify / asks
def load(path): R = json.load(open(path)); R["_path"] = os.path.abspath(path); R["_sha"] = sha_file(path); return R

def run_gate(a):
    R = load(a.requirements); bundles = R["build"]["bundles"]
    for b in bundles:
        if not os.path.exists(b): raise SystemExit(f"build not found: {b}")
    bh = bundle_hash(bundles); bmt = max(os.path.getmtime(b) for b in bundles)
    prod = re.sub(r"[^A-Za-z0-9._-]+", "-", R["product"]); stamp = time.strftime("%Y-%m-%d %H%M")
    out = os.path.abspath(a.out or os.path.join(os.path.dirname(R["_path"]), "gate", f"{R.get('version', '')} {stamp}"))
    os.makedirs(out, exist_ok=True); only = set(a.only.split(",")) if a.only else None
    print(f"[gate] {R['product']} {R.get('version')} build {bh[:16]} -> {out}", flush=True); rows = []
    for c in R["requirements"]:
        if only and c["id"] not in only: continue
        d = os.path.join(out, c["id"]); os.makedirs(d, exist_ok=True); t0 = time.time()
        try:
            k = c["kind"]
            if k == "command": res = k_command(R, c, d)
            elif k == "params-order": res = k_params(R, c, d)
            elif k == "ui-text": res = k_ui_text(R, c, d)
            elif k == "source-text": res = k_source_text(R, c, d)
            elif k == "evidence": res = k_evidence(R, c, d, bh, bmt)
            elif k == "validate": res = k_validate(R, c, d)
            elif k == "study": res = k_study(R, c, d)
            elif k == "null": res = k_null(R, c, d)
            elif k == "layout-geometry": res = k_layout_geometry(R, c, d)
            elif k == "ui-motion": res = k_ui_motion(R, c, d)
            elif k == "params-hygiene": res = k_params_hygiene(R, c, d)
            elif k == "state-roundtrip": res = k_state_roundtrip(R, c, d)
            elif k == "ui-resize": res = k_ui_resize(R, c, d)
            elif k == "ui-popups": res = k_ui_popups(R, c, d)
            elif k == "eq-filter-behavior": res = k_eq_filter_behavior(R, c, d)
            elif k == "ui-brand-hygiene": res = k_ui_brand_hygiene(R, c, d)
            elif k == "ui-spectrum": res = k_ui_spectrum(R, c, d)
            elif k == "ui-waveform": res = k_ui_waveform(R, c, d)
            elif k == "ui-presets-standard": res = k_ui_presets_standard(R, c, d)
            elif k == "ui-chrome-standard": res = k_ui_chrome_standard(R, c, d)
            elif k == "ui-value-formatting": res = k_ui_value_formatting(R, c, d)
            elif k == "ui-section-consistency": res = k_ui_section_consistency(R, c, d)
            elif k == "ui-text-alignment": res = k_ui_text_alignment(R, c, d)
            elif k == "ui-control-readouts": res = k_ui_control_readouts(R, c, d)
            elif k == "ref-parity": res = k_ref_parity(R, c, d)
            elif k == "audio-baseline": res = k_audio_baseline(R, c, d)
            elif k == "audio-aliasing": res = k_audio_aliasing(R, c, d)
            else: res = (False, f"unknown kind {k}", [], [])
        except Exception as e: res = (False, f"could not run: {e}"[:200], [], [])
        ok, summary, findings, ev = res; req = c.get("required", True)
        rows.append(dict(id=c["id"], what=c.get("what", ""), asks=c.get("asks", []), kind=c["kind"], required=req, result="PASS" if ok else "FAIL",
                         summary=summary, findings=findings, evidence={p: sha_file(p) for p in ev if os.path.isfile(p)}, seconds=round(time.time() - t0, 1)))
        print(f"[gate] {'PASS' if ok else 'FAIL'}{'' if req else ' (advisory)'} {c['id']}: {summary}", flush=True)
    passed = all(r["result"] == "PASS" for r in rows if r["required"]) and (only is None)
    J = dict(product=R["product"], version=R.get("version"), build_hash=bh, bundles=bundles, requirements=R["_path"], requirements_sha256=R["_sha"],
             aim=os.path.basename(AIM_VER_DIR), time=time.strftime("%Y-%m-%dT%H:%M:%S"), gate="PASS" if passed else "FAIL", partial=only is not None, rows=rows, out=out)
    json.dump(J, open(os.path.join(out, "gate.json"), "w"), indent=1)
    nf = sum(1 for r in rows if r["required"] and r["result"] == "FAIL")
    L = [f"# GATE {'PASS' if passed else 'FAIL'}: {R['product']} {R.get('version')}" + (" (partial run: never a pass)" if only else ""),
         f"Build hash `{bh}` ({len(bundles)} bundles). Requirements `{R['_path']}` (sha256 {R['_sha'][:12]}). {len(rows)} checks, {nf} required failed. {J['time']}.", "",
         "| check | for the ask | kind | result | what was found |", "|---|---|---|---|---|"]
    for r in rows: L.append(f"| {r['id']}{'' if r['required'] else ' (advisory)'} | {'; '.join(r['asks'])[:80]} | {r['kind']} | **{r['result']}** | {r['summary']} |")
    for r in rows:
        if r["findings"]: L += ["", f"## {r['id']} ({r['result']})", *[f"- {x}" for x in r["findings"]]]
    L += ["", "Install only with a fresh PASS for this exact build: `aim-bench gate verify <bundle> --requirements <file>` (exit 0)."]
    open(os.path.join(out, "GATE.md"), "w").write("\n".join(L) + "\n")
    os.makedirs(os.path.join(RECEIPTS, prod), exist_ok=True)
    rec = {k: J[k] for k in ("product", "version", "build_hash", "bundles", "requirements", "requirements_sha256", "aim", "time", "gate", "partial", "out")}
    rec["checks"] = [{k: r[k] for k in ("id", "required", "result", "evidence")} for r in rows]
    if not only: json.dump(rec, open(os.path.join(RECEIPTS, prod, bh + ".json"), "w"), indent=1)
    with open(os.path.join(RECEIPTS, "gate-log.jsonl"), "a") as f: f.write(json.dumps({k: rec[k] for k in ("product", "version", "build_hash", "gate", "time", "partial", "out")}) + "\n")
    print(f"[gate] {'PASS' if passed else 'FAIL'}: {out}/GATE.md"); return 0 if passed else 1

def verify(a):
    R = load(a.requirements); prod = re.sub(r"[^A-Za-z0-9._-]+", "-", R["product"])
    bundles = [os.path.abspath(a.bundle)] + [b for b in R["build"]["bundles"] if os.path.abspath(b) != os.path.abspath(a.bundle) and a.all_bundles]
    bh = bundle_hash(R["build"]["bundles"] if a.all_bundles else R["build"]["bundles"])
    def no(msg): print(f"GATE VERIFY: NO - {msg}"); return 1
    if os.path.abspath(a.bundle) not in [os.path.abspath(b) for b in R["build"]["bundles"]]: return no(f"{a.bundle} is not the build named in {R['_path']}")
    rp = os.path.join(RECEIPTS, prod, bh + ".json")
    if not os.path.exists(rp): return no(f"no gate receipt for this build ({bh[:16]}): run `aim-bench gate run --requirements {R['_path']}`")
    rec = json.load(open(rp))
    if rec.get("gate") != "PASS" or rec.get("partial"): return no(f"the gate for this build says {rec.get('gate')} ({rec.get('out')}/GATE.md)")
    if rec.get("requirements_sha256") != R["_sha"]: return no("REQUIREMENTS.json changed since that gate run (a new ask?): run the gate again")
    for c in rec["checks"]:
        for p, h in c["evidence"].items():
            if not os.path.exists(p) or sha_file(p) != h: return no(f"evidence changed or missing: {p}")
    for c in R["requirements"]:                    # cheap checks again, now
        if c["kind"] in ("params-order", "source-text", "params-hygiene", "ui-resize", "ui-popups", "eq-filter-behavior", "ui-brand-hygiene", "ui-spectrum", "ui-waveform", "ui-presets-standard", "ui-chrome-standard", "ui-value-formatting", "ui-section-consistency", "ui-text-alignment", "ui-control-readouts", "ref-parity"):
            d = os.path.join("/private/tmp", f"aim-gate-verify-{os.getpid()}", c["id"]); os.makedirs(d, exist_ok=True)
            fn = {
                "params-order": k_params, "source-text": k_source_text, "params-hygiene": k_params_hygiene,
                "ui-resize": k_ui_resize, "ui-popups": k_ui_popups,
                "eq-filter-behavior": k_eq_filter_behavior, "ui-brand-hygiene": k_ui_brand_hygiene,
                "ui-spectrum": k_ui_spectrum, "ui-waveform": k_ui_waveform,
                "ui-presets-standard": k_ui_presets_standard, "ui-chrome-standard": k_ui_chrome_standard,
                "ui-value-formatting": k_ui_value_formatting, "ui-section-consistency": k_ui_section_consistency,
                "ui-text-alignment": k_ui_text_alignment, "ui-control-readouts": k_ui_control_readouts,
                "ref-parity": k_ref_parity,
            }[c["kind"]]
            ok, summary, _, _ = fn(R, c, d)
            if not ok and c.get("required", True): return no(f"{c['id']} fails now: {summary}")
    print(f"GATE VERIFY: YES - {R['product']} {rec.get('version')} build {bh[:16]} passed on {rec['time']} ({rec['out']}/GATE.md)"); return 0

def asks(a):
    R = load(a.requirements); af = R.get("asks_file")
    if not af or not os.path.exists(af): raise SystemExit("asks_file missing in the requirements")
    lines = [(i, l.strip()) for i, l in enumerate(open(af, errors="replace"), 1) if l.strip().startswith(("- ", "* ")) or re.match(r"^\d+\.", l.strip())]
    keys = [(c["id"], k.lower()) for c in R["requirements"] for k in c.get("asks", [])]
    covered = {}
    for i, l in lines:
        for cid, k in keys:
            if k and k in l.lower(): covered.setdefault(i, []).append(cid)
    since = a.since or ""
    print(f"{len(lines)} asks in {af}; {len(covered)} have a check.")
    for i, l in lines:
        dm = re.search(r"20\d\d-\d\d-\d\d", l); date = dm.group(0) if dm else ""
        if since and date and date < since: continue
        print(f"{'CHECKED ' + ','.join(covered[i]) if i in covered else 'NO CHECK'}  line {i}: {l[:150]}")
    return 0

def new(a):
    bundles = [a.bundle] if getattr(a, "bundle", None) else []
    src = getattr(a, "source", None) or ""
    pics = getattr(a, "pictures", None) or ""
    lay = getattr(a, "layout", None) or ""
    prof = getattr(a, "profile", "general") or "general"
    reqs = [
        {"id": "ui-resize", "asks": ["vector resize", "start small"], "what": "UI scales cleanly without stretch, starts compact clamped to screen userArea (down to 50%), and offers corner resizer", "kind": "ui-resize"},
        {"id": "ui-popups", "asks": ["popup menus"], "what": "Popup menus anchor beside clicked control and use plugin theme LookAndFeel", "kind": "ui-popups"},
        {"id": "ui-brand-hygiene", "asks": ["branding"], "what": "No leaked reference brand names; unapproved graphic icons flagged for Dane sign-off", "kind": "ui-brand-hygiene", "accepted_icons": []},
        {"id": "ui-presets-standard", "asks": ["preset box", "section presets", "save preset dialog", "saved flash", "folder carries section"], "what": "Factory/User preset menu (Folder carries section <Category>/<SECTION>/<name>) + always-open themed NameBox Save Preset dialog (Folder picker, Replace guard, SAVED flash, Processor-level state, tab-reset hygiene, User Default/Copy/Paste/Init/Folder + section presets)", "kind": "ui-presets-standard", "require_folder_picker": True},
        {"id": "ui-chrome-standard", "asks": ["gear menu", "hover help", "gui size"], "what": "Gear menu with visible version, TooltipWindow hover-help toggle, and 50%-150% GUI size selector", "kind": "ui-chrome-standard"},
        {"id": "ui-value-formatting", "asks": ["rounded numbers", "value formatting", "decimal rounding", "number rules"], "what": "All UI readouts and parameter strings follow 3-digit + unit + +dB rules (no raw floats like 0.975066%; see blocks/DaneNumbers.h)", "kind": "ui-value-formatting", "accepted_hardware_dials": []},
        {"id": "ui-section-consistency", "asks": ["section consistency", "move standard", "reuse existing pattern"], "what": "New sections reuse the plugin's existing canonical UI standard (MOVE triggers/rates/steps across RANDOM/PATTERN/HUMAN/PUSH) unless Dane approves a deviation", "kind": "ui-section-consistency", "accepted_deviations": []},
        {"id": "ui-control-readouts", "asks": ["knob readout", "hover value", "live numbers", "control readout"], "what": "Every knob, fader, and dual-thumb slider shows a live moving numeric value (always visible or hover/drag bubble like 20ms/-3%/20Hz)", "kind": "ui-control-readouts", "accepted_numberless_controls": []},
        {"id": "ui-spectrum", "asks": ["smooth spectrum", "no skyscraper blocks", "option a gaussian"], "what": "Spectrum analyzer avoids unweighted boxcar skyscrapers / boxy sub-bass stair-steps (FFT >= 4096, Option A Gaussian log weighting sigma=0.085 oct, smooth curve)", "kind": "ui-spectrum"},
        {"id": "ui-waveform", "asks": ["clean waveform", "kick scope", "scrolling scope", "bass control scope", "no blocky bars"], "what": "Waveform & scrolling oscilloscope displays avoid sub-bass sampling aliasing (>=25 ms smoothed/peak-held envelope), jagged lineTo segments, and blocky addRectangle bars; kick scopes use high-res ring buffers and curved/peak-envelope rendering tested on ref-kick-lonlioni-04.wav", "kind": "ui-waveform"},
    ]
    if prof in ("compressor", "eq"):
        reqs.append({"id": "eq-filter-behavior", "asks": ["low cut high cut"], "what": "Low Cut / High Cut bands bend via Q resonance on vertical drag and support slopes", "kind": "eq-filter-behavior", "require_eq": prof == "eq"})
    if lay:
        reqs.append({"id": "layout-geometry", "asks": ["layout geometry"], "what": "Zero clipping, overlaps, or resize breaks in UI layout", "kind": "layout-geometry", "layout": lay})
    if pics:
        reqs.append({"id": "ui-text", "asks": ["text clarity", "button alignment"], "what": "No mojibake, truncated labels, overlapping text, or off-center/edge-colliding pill labels in screenshots", "kind": "ui-text", "pictures": pics})
        reqs.append({"id": "ui-text-alignment", "asks": ["button text centered", "pill centering"], "what": "Pill and button labels stay centered with balanced padding and no border collisions", "kind": "ui-text-alignment", "pictures": pics})
    ref_pics = getattr(a, "ref_pictures", None) or ""
    ref_inv = getattr(a, "ref_inventory", None) or ""
    if ref_pics or ref_inv:
        reqs.append({
            "id": "ref-parity",
            "asks": ["reference parity", "post-capture workflow", "active state"],
            "what": "Populated/post-capture controls match reference UI unless explicitly documented in ref-inventory.json",
            "kind": "ref-parity",
            "ref_pictures": ref_pics,
            "our_pictures": pics,
            "inventory": ref_inv,
            "accepted_omissions": [],
            "min_coverage": 0.70,
        })
    reqs += [
        {"id": "source-text", "asks": ["NOT WORKING YET"], "what": "No mojibake or banned words in any text", "kind": "source-text", "banned": ["NOT WORKING YET", "coming soon"]},
        {"id": "params-hygiene", "asks": ["parameter hygiene", "number rules"], "what": "All exposed DAW parameters have unique non-generic names, live scales, and clean 3-digit + unit + +dB readouts", "kind": "params-hygiene", "check_readout": True, "accepted_hardware_dials": []},
        {"id": "audio-baseline", "asks": ["plugin doctor baseline", "unity gain", "no hidden boost or harmonics"], "what": "Fresh plugin opens at 0 dB unity, flat response, zero unintended harmonics/noise (Plugin Doctor baseline)", "kind": "audio-baseline", "mode": "clean-init"},
        {"id": "audio-aliasing", "asks": ["anti-aliasing", "oversampling", "alias shift"], "what": "Nonlinear/aliasing plugins expose Oversampling + ALIAS SHIFT (OFF by default = 0 added delay, identical latency with ALIAS SHIFT on/off, measurable aliasing drop)", "kind": "audio-aliasing"},
        {"id": "state-roundtrip", "asks": ["state recall"], "what": "Binary preset/session state recalls cleanly across fresh instances", "kind": "state-roundtrip"},
        {"id": "validate-5", "asks": [], "what": "Loads, plays, unloads in a host", "kind": "validate", "strictness": 5},
    ]
    bld = {"bundles": bundles, "tools_dir": "", "source": src}
    if pics:
        bld["pictures"] = pics
    if ref_pics:
        bld["ref_pictures"] = ref_pics
    if ref_inv:
        bld["ref_inventory"] = ref_inv
    T = {"product": a.product, "version": "", "asks_file": "", "profile": prof, "build": bld, "previous": {"bundles": [], "tools_dir": ""}, "vars": {}, "requirements": reqs}
    json.dump(T, open(a.out, "w"), indent=1); print(f"starter ({prof}) written: {a.out}"); return 0

def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench gate", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("run"); p.add_argument("--requirements", required=True); p.add_argument("--out"); p.add_argument("--only")
    p = sp.add_parser("verify"); p.add_argument("bundle"); p.add_argument("--requirements", required=True); p.add_argument("--all-bundles", action="store_true", default=True)
    p = sp.add_parser("asks"); p.add_argument("--requirements", required=True); p.add_argument("--since")
    p = sp.add_parser("new"); p.add_argument("--product", required=True); p.add_argument("--out", required=True)
    p.add_argument("--profile", choices=["general", "compressor", "eq"], default="general")
    p.add_argument("--source"); p.add_argument("--bundle"); p.add_argument("--pictures"); p.add_argument("--layout")
    p.add_argument("--ref-pictures"); p.add_argument("--ref-inventory")
    a = ap.parse_args(argv)
    return {"run": run_gate, "verify": verify, "asks": asks, "new": new}[a.cmd](a)
