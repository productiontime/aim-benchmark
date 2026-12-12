"""aim-bench vectorize <picture.png> --out <dir> [--scale 2] [--name page]

Turns a flat picture into separate vector layers (Dane, 2026-12-03: "convert to vector ... you generally don't start off
with layers"). Every piece is its own layer with its own alpha (nothing around it), drawn as a clean path so it stays sharp
when stretched (memory: layers-not-cropped-pictures, picture-parts-alpha-and-stretch).

How (only macOS frameworks + numpy/Pillow):
  1. ImgTool segment: regions of similar colour (a gradient stays one region), each with its outer outline.
  2. ImgTool ocr (Vision): text is found and kept as TEXT BOXES (size, colour, weight, exact width), never traced.
  3. Each region is fitted: rect, rounded rect (corner radius), circle or ellipse when the model covers the region with
     an IoU >= 0.96; otherwise a smoothed closed path. Thin rects become lines with a weight.
  4. Fill: flat colour, or a linear or radial gradient when that fits the pixels clearly better (sampled from the picture).
     A piece whose pixels no simple fill explains is flagged "complex": a Blender render is the better route for it.
  5. Kind and name: plate, well, cell, key, knob, ring, lamp, meter, line, shape, text; named from the nearest words.
Out: pieces/<id>.svg (one per piece), layers.svg (every piece in order, one <g> each), manifest.json (box, centre,
radius, corner radius, fill per piece in design units), Values.inc (the MBS layout format: Box / Word), render.png
(the SVG re-rendered by Chrome), side-by-side.png, layer-list.txt.
"""
import argparse, json, math, os, time
import numpy as np
from PIL import Image
import common as C

KIND_ORDER = ["plate", "well", "cell", "meter", "key", "knob", "ring", "lamp", "line", "shape", "shadow"]

def fit_fill(img, lab, rid, box, circle=None):
    """Return (fill dict, residual rms, flat rms). Pixels of this region only, edges dropped (anti-aliasing)."""
    x0, y0, w, h = box; crop = lab[y0:y0 + h, x0:x0 + w] == rid
    core = crop.copy(); core[1:, :] &= crop[:-1, :]; core[:-1, :] &= crop[1:, :]; core[:, 1:] &= crop[:, :-1]; core[:, :-1] &= crop[:, 1:]
    if core.sum() < 8: core = crop
    ys, xs = np.nonzero(core)
    if len(xs) > 20000: k = np.random.default_rng(1).choice(len(xs), 20000, replace=False); xs, ys = xs[k], ys[k]
    pix = img[y0 + ys, x0 + xs]; mean = pix.mean(0); flat = float(np.sqrt(np.mean((pix - mean) ** 2)))
    best = (dict(type="flat", color=C.hexcol(mean)), flat)
    if len(xs) >= 30 and flat > 1.5:
        X = np.stack([np.ones(len(xs)), xs / max(w, 1), ys / max(h, 1)], 1); coef, *_ = np.linalg.lstsq(X, pix, rcond=None)
        res = float(np.sqrt(np.mean((pix - X @ coef) ** 2)))
        span = np.abs(coef[1]) + np.abs(coef[2])
        if res < 0.7 * flat and span.max() >= 4:
            gx, gy = float(lum(coef[1])), float(lum(coef[2]))
            n = math.hypot(gx * w, gy * h) or 1.0; ux, uy = gx * w / n, gy * h / n                  # direction of brightening
            cx, cy = x0 + w / 2, y0 + h / 2; half = 0.5 * (abs(ux) * w + abs(uy) * h)
            a = (cx - ux * half, cy - uy * half); b = (cx + ux * half, cy + uy * half)
            ca = coef[0] + coef[1] * (a[0] - x0) / w + coef[2] * (a[1] - y0) / h; cb = coef[0] + coef[1] * (b[0] - x0) / w + coef[2] * (b[1] - y0) / h
            best = (dict(type="linear", x1=a[0], y1=a[1], x2=b[0], y2=b[1], c1=C.hexcol(ca), c2=C.hexcol(cb)), res)
        if circle:
            cx, cy, r = circle; rr = np.hypot(x0 + xs - cx, y0 + ys - cy) / max(r, 1)
            X = np.stack([np.ones(len(xs)), rr, rr * rr], 1); coef, *_ = np.linalg.lstsq(X, pix, rcond=None)
            res = float(np.sqrt(np.mean((pix - X @ coef) ** 2)))
            if res < 0.8 * best[1] and res < 0.7 * flat:
                best = (dict(type="radial", cx=cx, cy=cy, r=r, c1=C.hexcol(coef[0]), c2=C.hexcol(coef[0] + coef[1] * 0.5 + coef[2] * 0.25), c3=C.hexcol(coef[0] + coef[1] + coef[2])), res)
    return best[0], best[1], flat, mean

def lum(c): return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

def fit_shape(outline, box, area_px):
    """Pick rect / rrect / circle / ellipse / path for an outline (pixel corners) by IoU with the filled outline."""
    x0, y0, w, h = box
    m = C.poly_mask(outline, x0, y0, w + 1, h + 1)[:h, :w]; A = m.sum() or 1
    yy, xx = np.mgrid[0:h, 0:w] + 0.5
    def iou(mm): return (m & mm).sum() / ((m | mm).sum() or 1)
    cands = [("rect", dict(), np.ones((h, w), bool))]
    full = w * h; r0 = math.sqrt(max(0.0, full - A) / (4 - math.pi)) if A < full else 0.0
    for f in (0.7, 0.85, 1.0, 1.15, 1.3):
        r = min(r0 * f, min(w, h) / 2)
        if r < 1: continue
        dx = np.maximum(0, np.maximum(r - xx, xx - (w - r))); dy = np.maximum(0, np.maximum(r - yy, yy - (h - r)))
        cands.append(("rrect", dict(rx=r), dx * dx + dy * dy <= r * r))
    ell = ((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2 <= 1
    cands.append(("circle" if abs(w - h) <= max(2, 0.04 * max(w, h)) else "ellipse", dict(), ell))
    best = max(((n, p, iou(mm)) for n, p, mm in cands), key=lambda t: t[2])
    if best[0] == "rrect" and best[1]["rx"] >= 0.45 * min(w, h) and abs(w - h) <= max(2, 0.06 * max(w, h)):
        best = ("circle", dict(), best[2])                                 # a square with fully round corners is a circle
    if best[2] >= (0.93 if best[0] in ("circle", "ellipse") else 0.96): return best[0], best[1], best[2]
    return "path", dict(points=C.dp(outline, 1.2)), best[2]

def classify(shape, box_d, fill_l, parent_l, canvas_area):
    x, y, w, h = box_d; a = w * h
    if a > 0.4 * canvas_area: return "plate"
    if min(w, h) <= 2.2 and max(w, h) >= 6: return "line"
    if shape in ("circle", "ellipse"):
        r = (w + h) / 4
        return "knob" if r >= 18 else ("ring" if r >= 7 else "lamp")
    if shape in ("rect", "rrect"):
        if h / max(w, 1) >= 2.5 and w >= 6: return "meter"
        if a >= 30000: return "plate" if parent_l is None or fill_l >= parent_l else "well"
        if w / max(h, 1) >= 1.6 and h <= 60: return "key"
        return "well" if parent_l is not None and fill_l < parent_l - 2 else "cell"
    return "shape"

def text_boxes(o, img, scale):
    out = []
    for t in o["texts"]:
        ws = [v for v in (t.get("words") or []) if v["w"] > 0]
        # whole lines keep their spaces; a line box much taller than its words spans two rows, so then use the words
        mh = float(np.median([v["h"] for v in ws])) if ws else t["h"]
        items = ws if ws and t["h"] > 1.6 * mh else [t]
        for it in items:
            x, y, w, h = it["x"], it["y"], it["w"], it["h"]
            X0, Y0, X1, Y1 = int(max(0, x - 1)), int(max(0, y - 1)), int(min(img.shape[1], x + w + 1)), int(min(img.shape[0], y + h + 1))
            crop = img[Y0:Y1, X0:X1]
            if crop.size == 0: continue
            L = C.lum(crop); med = np.median(L); dist = np.abs(L - med)
            ink = dist > max(0.35 * dist.max(), 12)
            core = dist > max(0.75 * dist.max(), 12)                     # the solid middle of the strokes, not the anti-aliased rim
            col = np.median(crop[core], 0) if core.any() else crop.reshape(-1, 3).mean(0)
            rows = np.nonzero(ink.any(1))[0]; ink_h = (rows[-1] - rows[0] + 1) if len(rows) else h
            txt = it["text"]; caps = txt.upper() == txt
            size = ink_h / (0.72 if caps else 0.95)
            runs = []                                                      # stroke width = typical horizontal run of ink
            for row in ink[::max(1, ink.shape[0] // 12)]:
                d = np.diff(np.concatenate([[0], row.astype(np.int8), [0]])); st, en = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
                runs += list(en - st)
            sw = float(np.median(runs)) if runs else 1.0; ratio = sw / max(size, 1)
            weight = 800 if ratio >= 0.17 else 700 if ratio >= 0.135 else 600 if ratio >= 0.11 else 500 if ratio >= 0.085 else 400
            out.append(dict(text=txt, x=x / scale, y=y / scale, w=w / scale, h=h / scale, size=round(size / scale, 2), weight=weight,
                            color=C.hexcol(col), baseline=(Y0 + (rows[-1] + 1 if len(rows) else h)) / scale, conf=t.get("confidence")))
    return out

def svg_fill_defs(pid, f, s):
    if f["type"] == "flat": return "", f["color"]
    if f["type"] == "linear":
        return (f'<linearGradient id="g-{pid}" gradientUnits="userSpaceOnUse" x1="{f["x1"] / s:.2f}" y1="{f["y1"] / s:.2f}" x2="{f["x2"] / s:.2f}" y2="{f["y2"] / s:.2f}">'
                f'<stop offset="0" stop-color="{f["c1"]}"/><stop offset="1" stop-color="{f["c2"]}"/></linearGradient>', f"url(#g-{pid})")
    return (f'<radialGradient id="g-{pid}" gradientUnits="userSpaceOnUse" cx="{f["cx"] / s:.2f}" cy="{f["cy"] / s:.2f}" r="{f["r"] / s:.2f}">'
            f'<stop offset="0" stop-color="{f["c1"]}"/><stop offset="0.5" stop-color="{f["c2"]}"/><stop offset="1" stop-color="{f["c3"]}"/></radialGradient>', f"url(#g-{pid})")

def svg_shape(p, fill):
    b = p["box"]
    if p["shape"] == "rect": return f'<rect x="{b[0]:.2f}" y="{b[1]:.2f}" width="{b[2]:.2f}" height="{b[3]:.2f}" fill="{fill}"/>'
    if p["shape"] == "rrect": return f'<rect x="{b[0]:.2f}" y="{b[1]:.2f}" width="{b[2]:.2f}" height="{b[3]:.2f}" rx="{p["radius"]:.2f}" fill="{fill}"/>'
    if p["shape"] in ("circle", "ellipse"):
        return f'<ellipse cx="{b[0] + b[2] / 2:.2f}" cy="{b[1] + b[3] / 2:.2f}" rx="{b[2] / 2:.2f}" ry="{b[3] / 2:.2f}" fill="{fill}"/>'
    return f'<path d="{p["path"]}" fill="{fill}"/>'

def svg_text(t):
    import html
    return (f'<text x="{t["x"]:.2f}" y="{t["baseline"]:.2f}" font-family="-apple-system, \'SF Pro Text\', \'Helvetica Neue\', sans-serif" '
            f'font-size="{t["size"]:.2f}" font-weight="{t["weight"]}" fill="{t["color"]}" textLength="{t["w"]:.2f}" lengthAdjust="spacing">{html.escape(t["text"])}</text>')

def vectorize(png, out, scale=2.0, name=None, log=print, render=True, tol=3, drift=12):
    t0 = time.time(); os.makedirs(os.path.join(out, "pieces"), exist_ok=True); work = os.path.join(out, "work"); os.makedirs(work, exist_ok=True)
    img = C.load(png); H, W = img.shape[:2]; s = scale; name = name or C.slug(os.path.splitext(os.path.basename(png))[0])
    log(f"[vectorize] {png}: {W}x{H} px, scale {s} -> {W / s:g} x {H / s:g} design units")
    seg, lab = C.segment(png, work, tol, drift); o = C.ocr(png, work); texts = text_boxes(o, img, s)
    log(f"[vectorize] {len(seg['regions'])} regions, {len(texts)} text boxes")
    tb = np.array([[t["x"] * s, t["y"] * s, (t["x"] + t["w"]) * s, (t["y"] + t["h"]) * s, t["h"] * s] for t in texts]) if texts else np.zeros((0, 5))
    minA = max(12, int(6 * s * s))
    regs = sorted([r for r in seg["regions"] if r["area"] >= minA], key=lambda r: -(r["w"] * r["h"]))
    pieces = []; used = {}
    for r in regs:
        x0, y0, w, h = r["x"], r["y"], r["w"], r["h"]
        if len(tb):   # glyphs: inside a text box and not taller than its line
            ix = np.clip(np.minimum(x0 + w, tb[:, 2]) - np.maximum(x0, tb[:, 0]), 0, None) * np.clip(np.minimum(y0 + h, tb[:, 3]) - np.maximum(y0, tb[:, 1]), 0, None)
            k = int(np.argmax(ix))
            if ix[k] >= 0.6 * w * h and h <= 1.4 * tb[k, 4] + 2: continue
        outline = r.get("outline") or [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]
        shape, prm, fit = fit_shape(outline, (x0, y0, w, h), r["area"])
        circ = (x0 + w / 2, y0 + h / 2, (w + h) / 4) if shape in ("circle", "ellipse") else None
        fill, res, flat, mean = fit_fill(img, lab, r["id"], (x0, y0, w, h), circ)
        box_d = [x0 / s, y0 / s, w / s, h / s]
        parent = next((p for p in reversed(pieces) if p["box"][0] <= box_d[0] + 0.5 and p["box"][1] <= box_d[1] + 0.5 and
                       p["box"][0] + p["box"][2] >= box_d[0] + box_d[2] - 0.5 and p["box"][1] + p["box"][3] >= box_d[1] + box_d[3] - 0.5), None)
        kind = classify(shape, box_d, lum(mean), parent["lum"] if parent else None, (W / s) * (H / s))
        p = dict(kind=kind, shape=shape, box=[round(v, 2) for v in box_d], centre=[round(box_d[0] + box_d[2] / 2, 2), round(box_d[1] + box_d[3] / 2, 2)],
                 radius=round(prm.get("rx", (w + h) / 4 if circ else 0) / s, 2), fit_iou=round(float(fit), 3), fill=fill,
                 fill_residual=round(res, 2), complex=bool(res > 9 and kind in ("knob", "ring", "key", "meter")), lum=round(float(lum(mean)), 1),
                 parent=None, _pi=(pieces.index(parent) if parent else None), region=r["id"])
        if shape == "path":
            p["path"] = C.smooth_path([[a / s, b / s] for a, b in prm["points"]]) if len(prm["points"]) >= 3 else ""
            if not p["path"]: continue
        if kind == "line": p["weight"] = round(min(box_d[2], box_d[3]), 2)
        pieces.append(p)
    # baked shadows: a darker halo just around a raised piece (it contains the piece, at most ~2.4x its area) is that
    # piece's shadow layer, not a piece of its own (light apply replaces it with a cast + contact from one key light)
    raised = [q for q in pieces if q["kind"] in ("knob", "key", "ring")]
    for i, p in enumerate(pieces):
        if p["kind"] not in ("shape", "cell", "well", "line") or p["_pi"] is None: continue
        par = pieces[p["_pi"]]; bx, by, bw, bh = p["box"]
        if p["lum"] >= par["lum"] - 1.5: continue
        for q in raised:
            qx, qy, qw, qh = q["box"]
            if bx <= qx + 1 and by <= qy + 1 and bx + bw >= qx + qw - 1 and by + bh >= qy + qh - 1 and bw * bh <= 2.4 * qw * qh and pieces.index(q) > i:
                p["kind"] = "shadow"; p["_shadow_of"] = pieces.index(q); break
    # names from the nearest words (inside for keys/cells/wells/meters, below for knobs), unique ids
    for p in pieces:
        bx, by, bw, bh = p["box"]; cand = []
        for t in texts:
            tx, ty = t["x"] + t["w"] / 2, t["y"] + t["h"] / 2
            inside = bx <= tx <= bx + bw and by <= ty <= by + bh
            below = abs(tx - (bx + bw / 2)) < max(bw, 40) and 0 <= t["y"] - (by + bh) < max(30, bh * 0.9)
            if p["kind"] in ("key", "cell", "well", "meter", "plate") and inside: cand.append((0 if t["y"] < by + bh / 2 else 1, t["y"], t["text"]))
            elif p["kind"] in ("knob", "ring") and (below or inside): cand.append((0 if below else 1, t["y"], t["text"]))
        base = f'{p["kind"]}-{C.slug(sorted(cand)[0][2], 24)}' if cand else p["kind"]
        n = used.get(base, 0) + 1; used[base] = n; p["id"] = base if n == 1 else f"{base}-{n}"
    for p in pieces:
        pi = p.pop("_pi"); p["parent"] = pieces[pi]["id"] if pi is not None else None
        if "_shadow_of" in p: so = p.pop("_shadow_of"); p["shadow_of"] = pieces[so]["id"]; p["id"] = f'shadow-{pieces[so]["id"]}'

    # SVG: one file per piece (its own viewBox and alpha) and the layered page
    Wd, Hd = W / s, H / s; defs = []; body = []
    for p in pieces:
        d, fill = svg_fill_defs(p["id"], p["fill"], s); el = svg_shape(p, fill)
        if d: defs.append(d)
        body.append(f'<g id="{p["id"]}" data-kind="{p["kind"]}" inkscape:groupmode="layer" inkscape:label="{p["id"]}">{el}</g>')
        bx, by, bw, bh = p["box"]; pad = 1
        open(os.path.join(out, "pieces", p["id"] + ".svg"), "w").write(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{bx - pad:.2f} {by - pad:.2f} {bw + 2 * pad:.2f} {bh + 2 * pad:.2f}" width="{bw + 2 * pad:.2f}" height="{bh + 2 * pad:.2f}">'
            f'<defs>{d}</defs>{el}</svg>\n')
    sp = os.path.join(out, "layers.svg")
    for t in texts: t["measured"] = dict(size=t["size"], x=t["x"], baseline=t["baseline"])
    def write_page():
        tl = [f'<g id="text-{C.slug(t["text"], 20)}-{i}" data-kind="text" inkscape:groupmode="layer" inkscape:label="text {t["text"][:20]}">{svg_text(t)}</g>' for i, t in enumerate(texts)]
        open(sp, "w").write(f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" viewBox="0 0 {Wd:g} {Hd:g}" width="{Wd:g}" height="{Hd:g}">'
                            f'<defs>{"".join(defs)}</defs>\n' + "\n".join(body) + "\n" + "\n".join(tl) + "\n</svg>\n")
    write_page()
    for p in pieces: p.pop("region", None)
    man = dict(source=os.path.abspath(png), name=name, scale=s, width=Wd, height=Hd, made=time.strftime("%Y-%m-%dT%H:%M:%S"), tool="aim-bench vectorize 0.5.0",
               pieces=pieces, texts=texts, counts={k: sum(1 for p in pieces if p["kind"] == k) for k in KIND_ORDER} | {"text": len(texts)})
    json.dump(man, open(os.path.join(out, "manifest.json"), "w"), indent=1)
    write_values_inc(man, os.path.join(out, "Values.inc"))
    L = [f"{name}: {len(pieces)} shape layers + {len(texts)} text boxes (bottom to top)"]
    for p in pieces: L.append(f"{p['id']:34s} {p['kind']:6s} {p['shape']:7s} box {p['box']}  fill {p['fill']['type']}" + ("  COMPLEX (Blender route)" if p["complex"] else ""))
    for t in texts: L.append(f"text  {t['text'][:30]:30s} size {t['size']} weight {t['weight']} {t['color']} at ({t['x']:.1f}, {t['y']:.1f})")
    open(os.path.join(out, "layer-list.txt"), "w").write("\n".join(L) + "\n")
    if render:
        rp = C.render_svg(sp, os.path.join(out, "render.png"), Wd, Hd, s)
        # closed loop for text: read the rendered words back (Vision) and correct size and position, twice
        for k in range(2):
            Ri = C.load(rp); got = text_boxes(C.ocr(rp, work), Ri, s); moved = 0
            for t in texts:
                c = [u for u in got if u["text"].strip().lower() == t["text"].strip().lower()]
                if not c: continue
                u = min(c, key=lambda u: abs(u["x"] - t["measured"]["x"]) + abs(u["baseline"] - t["measured"]["baseline"]))
                if abs(u["x"] - t["measured"]["x"]) > 20 or abs(u["baseline"] - t["measured"]["baseline"]) > 20: continue
                t["size"] = round(t["size"] * min(1.6, max(0.6, t["measured"]["size"] / max(u["size"], 0.5))), 2)
                t["baseline"] = round(t["baseline"] + (t["measured"]["baseline"] - u["baseline"]), 2); t["x"] = round(t["x"] + (t["measured"]["x"] - u["x"]), 2); moved += 1
            log(f"[vectorize] text pass {k + 1}: corrected {moved} of {len(texts)} text boxes from the rendered result")
            write_page(); rp = C.render_svg(sp, os.path.join(out, "render.png"), Wd, Hd, s)
        json.dump(man, open(os.path.join(out, "manifest.json"), "w"), indent=1); write_values_inc(man, os.path.join(out, "Values.inc"))
        R = C.load(rp); Rr = np.asarray(Image.open(rp).convert("RGBA")).astype(np.float32)
        if Rr.shape[:2] == img.shape[:2]:
            a = Rr[..., 3:4] / 255.0; Rc = Rr[..., :3] * a + 0 * (1 - a)
            within = np.max(np.abs(Rc - img), 2) <= 16; man["render_within_16"] = round(100 * float(within.mean()), 2)
            sbs = Image.new("RGB", (W * 2 + 20, H), (20, 20, 22)); sbs.paste(Image.fromarray(img.astype(np.uint8)), (0, 0)); sbs.paste(Image.fromarray(np.clip(Rc, 0, 255).astype(np.uint8)), (W + 20, 0))
            C.bar(sbs, f"left: original picture   |   right: vector layers re-rendered ({len(pieces)} shapes + {len(texts)} text boxes, {man['render_within_16']} % of pixels within 16/255)").save(os.path.join(out, "side-by-side.png"))
            json.dump(man, open(os.path.join(out, "manifest.json"), "w"), indent=1)
    log(f"[vectorize] {len(pieces)} shape layers, {len(texts)} text boxes in {time.time() - t0:.0f} s; {out}/layers.svg" + (f"; re-render {man.get('render_within_16')} % within 16/255" if render else ""))
    return man

def write_values_inc(man, path):
    def cid(s):
        parts = [q for q in C.slug(s, 60).split("-") if q]; v = parts[0] + "".join(q.title() for q in parts[1:]) if parts else "piece"
        return ("p" + v) if v[0].isdigit() else v
    L = [f"// GENERATED by aim-bench vectorize from {os.path.basename(man['source'])} ({time.strftime('%Y-%m-%d')}). Design units (picture px / {man['scale']:g}).",
         f"// Same Box / Word shapes as MBS's rail-look Values.inc. Word = text, x, y, w, h, 0, size, weight, tracking, colour, 0.",
         f"namespace vectorized::{cid(man['name'])}", "{"]
    for p in man["pieces"]:
        b = p["box"]; L.append(f"    inline const Box {cid(p['id'])} = Box {{ {b[0]:.2f}f, {b[1]:.2f}f, {b[2]:.2f}f, {b[3]:.2f}f }};   // {p['kind']} {p['shape']}" + (f" r {p['radius']}" if p['radius'] else ""))
    for i, t in enumerate(man["texts"]):
        c = t["color"].lstrip("#"); txt = t["text"].replace("\\", "\\\\").replace('"', '\\"')
        L.append(f'    inline const Word w{i}{cid(t["text"])[:20].title().replace("-", "")} = Word {{ "{txt}", {t["x"]:.1f}f, {t["y"]:.1f}f, {t["w"]:.1f}f, {t["h"]:.1f}f, 0, {t["size"]:.2f}f, {t["weight"]}, 0.00f, 0xff{c}, 0 }};')
    L.append("}"); open(path, "w").write("\n".join(L) + "\n")

def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench vectorize", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("picture"); ap.add_argument("--out", required=True); ap.add_argument("--scale", type=float, default=2.0); ap.add_argument("--name")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--tol", type=int, default=3, help="colour step allowed between neighbouring pixels of one piece (0-255)")
    ap.add_argument("--drift", type=int, default=12, help="how far a piece may drift from its mean colour (a gradient longer than this splits)")
    a = ap.parse_args(argv); vectorize(os.path.abspath(a.picture), os.path.abspath(a.out), a.scale, a.name, render=not a.no_render, tol=a.tol, drift=a.drift)
