"""aim-bench layout --layout <layout.json|.daneplugin.json> [--picture <png>] --out <dir>

Reference-free UI layout geometry auditor for AIM Benchmark 0.10.0.
Works with or without a reference screenshot: catches out-of-bounds clipping, overlapping interactive
controls, DAW resize breaks, chassis/header safe-margin intrusions, section-border straddling,
near-miss alignments (1..5 px off), uneven stack spacing (e.g. 32 / 27 / 32 px), and tiny hit targets.
Outputs: layout-audit.json, LAYOUT-AUDIT.md, and visual annotated layout-audit.png.
"""
import argparse, json, math, os, sys
import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import common as C

INTERACTIVE_KINDS = {"knob", "slider", "wheel", "button", "switch", "meter", "byoc", "preset_menu", "eq_display", "key", "well"}
DECORATIVE_EXEMPT = {"divider", "circle", "ring", "cable", "line"}


def load_layout_spec(layout_path=None, picture_path=None, out_dir=None, scale=2.0, log=print):
    """Parse Plugin UI Maker layout.json / .daneplugin.json, vector manifest, or vectorize picture."""
    panel = {"width": 720, "height": 420, "padding": 0, "header_height": 0, "resize": {"min": 1.0, "max": 1.0, "keepAspect": True}}
    items = []
    sections = []

    if layout_path and os.path.exists(layout_path):
        raw = json.load(open(layout_path))
        if isinstance(raw, dict) and raw.get("document"):
            # .daneplugin.json workbench bundle
            doc = raw["document"]
            P = doc.get("panel") or {}
            layer_map = {}
            for item in (raw.get("layers") or {}).get("elements", []) if isinstance(raw.get("layers"), dict) else []:
                if item.get("id"):
                    layer_map[item["id"]] = item.get("layer", "")
            w = float(P.get("width") or 720)
            h = float(P.get("height") or 420)
            hdr = P.get("header") or {}
            hdr_h = float(hdr.get("height") or 48) if hdr.get("on") else 0.0
            pad = float(P.get("padding") or 0)
            if pad <= 0 and (P.get("screws") or {}).get("on"):
                sc = P["screws"]
                pad = round(float(sc.get("inset", 10)) + float(sc.get("size", 10)) * 0.75)
            panel = {"width": w, "height": h, "padding": pad, "header_height": hdr_h, "resize": P.get("resize") or {"min": 1, "max": 1, "keepAspect": True}}
            for i, s in enumerate(P.get("sections") or []):
                sections.append({"index": i, "title": s.get("title") or f"Section {i + 1}", "x": float(s.get("x", 0)), "y": float(s.get("y", 0)), "w": float(s.get("w", 0)), "h": float(s.get("h", 0))})
            for e in doc.get("elements") or []:
                etype = e.get("type", "knob")
                ew, eh = float(e.get("w", 40)), float(e.get("h", 40))
                if etype == "image" and (ew * eh) >= (0.75 * w * h):
                    continue
                items.append({
                    "id": e.get("id", f"el_{len(items)}"),
                    "name": e.get("name") or e.get("id", ""),
                    "kind": etype,
                    "x": float(e.get("x", 0)), "y": float(e.get("y", 0)), "w": ew, "h": eh,
                    "interactive": etype in INTERACTIVE_KINDS,
                    "exempt_margin": etype in DECORATIVE_EXEMPT or (etype == "text" and hdr_h > 0 and float(e.get("y", 0)) + eh / 2 <= hdr_h + 2),
                    "layer": layer_map.get(e.get("id", ""), e.get("layer", "")),
                    "resize": e.get("resize") or {},
                })
        elif isinstance(raw, dict) and "controls" in raw:
            # Plugin UI Maker layout.json
            P = raw.get("panel") or {}
            w = float(P.get("width") or 720)
            h = float(P.get("height") or 420)
            panel = {"width": w, "height": h, "padding": float(P.get("padding") or 0), "header_height": float(P.get("headerHeight") or 0), "resize": P.get("resize") or {"min": 1, "max": 1, "keepAspect": True}}
            inter = raw.get("interaction") or {}
            sec_list = inter.get("sections") or P.get("collapsibleSections") or []
            for i, s in enumerate(sec_list):
                sections.append({"index": i, "title": s.get("title") or f"Section {i + 1}", "x": float(s.get("x", 0)), "y": float(s.get("y", 0)), "w": float(s.get("width", s.get("w", 0))), "h": float(s.get("height", s.get("h", 0)))})
            for c in raw.get("controls") or []:
                ctype = c.get("type", "knob")
                items.append({
                    "id": c.get("id", f"c_{len(items)}"),
                    "name": c.get("name") or c.get("id", ""),
                    "kind": ctype,
                    "x": float(c.get("x", 0)), "y": float(c.get("y", 0)),
                    "w": float(c.get("width", c.get("w", 40))), "h": float(c.get("height", c.get("h", 40))),
                    "interactive": True, "exempt_margin": False,
                    "layer": c.get("layer", ""),
                    "resize": c.get("resize") or {},
                })
            for wd in raw.get("widgets") or []:
                items.append({
                    "id": wd.get("id", f"w_{len(items)}"),
                    "name": wd.get("name") or wd.get("id", ""),
                    "kind": wd.get("type", "widget"),
                    "x": float(wd.get("x", 0)), "y": float(wd.get("y", 0)),
                    "w": float(wd.get("width", wd.get("w", 80))), "h": float(wd.get("height", wd.get("h", 30))),
                    "interactive": True, "exempt_margin": False, "layer": "", "resize": {},
                })
            for lb in raw.get("labels") or []:
                items.append({
                    "id": lb.get("id", f"lbl_{len(items)}"),
                    "name": lb.get("text") or lb.get("id", ""),
                    "kind": "text",
                    "x": float(lb.get("x", 0)), "y": float(lb.get("y", 0)),
                    "w": float(lb.get("width", lb.get("w", 80))), "h": float(lb.get("height", lb.get("h", 16))),
                    "interactive": False, "exempt_margin": False, "layer": "", "resize": {},
                })
        elif isinstance(raw, dict) and ("pieces" in raw or "size" in raw):
            # Vector manifest
            sz = raw.get("size") or [720, 420]
            panel = {"width": float(sz[0]), "height": float(sz[1]), "padding": 0, "header_height": 0, "resize": {"min": 1, "max": 1}}
            for p in raw.get("pieces") or []:
                bx = p.get("box") or [0, 0, 10, 10]
                if float(bx[2]) * float(bx[3]) >= 0.75 * panel["width"] * panel["height"]:
                    continue
                pk = p.get("kind", "knob")
                items.append({
                    "id": p.get("id", f"p_{len(items)}"),
                    "name": p.get("name") or p.get("id", ""),
                    "kind": pk,
                    "x": float(bx[0]), "y": float(bx[1]), "w": float(bx[2]), "h": float(bx[3]),
                    "interactive": pk in INTERACTIVE_KINDS,
                    "exempt_margin": pk in DECORATIVE_EXEMPT,
                    "layer": p.get("layer", ""),
                    "resize": p.get("resize") or {},
                })
            for t in raw.get("texts") or []:
                bx = t.get("box") or [t.get("x", 0), t.get("y", 0), t.get("w", 40), t.get("h", 14)]
                items.append({
                    "id": slug_id(t.get("text", "text"), len(items)),
                    "name": t.get("text", ""),
                    "kind": "text",
                    "x": float(bx[0]), "y": float(bx[1]), "w": float(bx[2]), "h": float(bx[3]),
                    "interactive": False, "exempt_margin": False, "layer": t.get("layer", ""), "resize": {},
                })
    elif picture_path and os.path.exists(picture_path):
        import vector as V
        vdir = os.path.join(out_dir or os.path.dirname(picture_path), "_vector")
        m = V.vectorize(picture_path, vdir, scale=scale, render=False, log=log)
        sz = m.get("size") or [720, 420]
        panel = {"width": float(sz[0]), "height": float(sz[1]), "padding": 0, "header_height": 0, "resize": {"min": 1, "max": 1}}
        for p in m.get("pieces") or []:
            bx = p.get("box") or [0, 0, 10, 10]
            if float(bx[2]) * float(bx[3]) >= 0.75 * panel["width"] * panel["height"]:
                continue
            pk = p.get("kind", "knob")
            items.append({
                "id": p.get("id", f"p_{len(items)}"), "name": p.get("id", ""), "kind": pk,
                "x": float(bx[0]), "y": float(bx[1]), "w": float(bx[2]), "h": float(bx[3]),
                "interactive": pk in INTERACTIVE_KINDS, "exempt_margin": pk in DECORATIVE_EXEMPT, "layer": "", "resize": {},
            })
    return panel, items, sections


def slug_id(text, idx):
    return f"lbl_{idx}_{C.slug(text or 'txt', 16)}"


def _safe_bounds(panel, padding_override=None, header_override=None):
    W, H = float(panel["width"]), float(panel["height"])
    pad = float(padding_override) if padding_override is not None else float(panel.get("padding") or 0)
    if pad <= 0:
        pad = 12.0
    pad = min(pad, min(W, H) * 0.25)
    hdr = float(header_override) if header_override is not None else float(panel.get("header_height") or 0)
    top = min(H - pad, max(pad, hdr + (pad if hdr > 0 else 0)))
    return dict(left=pad, top=top, right=max(pad, W - pad), bottom=max(top, H - pad), pad=pad, header_h=hdr)


def _overlap(a, b):
    ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    oy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    if ox > 2 and oy > 2:
        return dict(x=max(a["x"], b["x"]), y=max(a["y"], b["y"]), w=ox, h=oy)
    return None


def _check_resize_limits(panel, items):
    res_issues = []
    r = panel.get("resize") or {}
    rmin = max(0.25, float(r.get("min") or 1.0))
    rmax = max(0.25, float(r.get("max") or 1.0))
    W0, H0 = float(panel["width"]), float(panel["height"])
    if abs(rmin - 1.0) < 1e-3 and abs(rmax - 1.0) < 1e-3:
        return res_issues
    scales = []
    if rmin < 0.99:
        scales.append(("min", rmin))
    if rmax > 1.01:
        scales.append(("max", rmax))
    for label, k in scales:
        W, H = round(W0 * k), round(H0 * k)
        placed = []
        for it in items:
            rule = it.get("resize") or {}
            sz_mode = rule.get("size", "scale")
            hide_below = float(rule.get("hideBelow", 0.85))
            if sz_mode == "hide" and k < hide_below:
                continue
            nw = it["w"] if sz_mode == "keep" else it["w"] * k
            nh = it["h"] if sz_mode == "keep" else it["h"] * k
            h_how, v_how = rule.get("h", "auto"), rule.get("v", "auto")
            def place(pos, sz, nsz, tot0, tot, how):
                if how in ("left", "top"): return pos * min(1.0, k)
                if how in ("right", "bottom"): return tot - (tot0 - pos - sz) * min(1.0, k) - nsz
                if how in ("center", "middle"): return tot / 2 + (pos + sz / 2 - tot0 / 2) * k - nsz / 2
                return (pos + sz / 2) * k - nsz / 2
            nx = round(place(it["x"], it["w"], nw, W0, W, h_how))
            ny = round(place(it["y"], it["h"], nh, H0, H, v_how))
            box = dict(id=it["id"], name=it["name"], kind=it["kind"], interactive=it["interactive"], x=nx, y=ny, w=round(nw), h=round(nh))
            placed.append(box)
            if nx < 0 or ny < 0 or nx + box["w"] > W + 0.5 or ny + box["h"] > H + 0.5:
                res_issues.append(dict(id=it["id"], kind="resize-break", severity="error",
                                       msg=f"{it['id']} spills outside window at {label} scale ({int(k * 100)}%: {W}x{H})"))
        ctl = [p for p in placed if p["interactive"]]
        for i in range(len(ctl)):
            for j in range(i + 1, len(ctl)):
                ov = _overlap(ctl[i], ctl[j])
                if ov:
                    res_issues.append(dict(id=ctl[i]["id"], other_id=ctl[j]["id"], kind="resize-break", severity="error",
                                           msg=f"{ctl[i]['id']} overlaps {ctl[j]['id']} at {label} scale ({int(k * 100)}%)"))
    return res_issues


def audit_layout(out_dir, layout_path=None, picture_path=None, padding=None, header_height=None,
                 scale=2.0, align_tol=5.0, spacing_tol=4.0, log=print):
    os.makedirs(out_dir, exist_ok=True)
    panel, items, sections = load_layout_spec(layout_path, picture_path, out_dir, scale=scale, log=log)
    W, H = float(panel["width"]), float(panel["height"])
    sb = _safe_bounds(panel, padding, header_height)
    issues = []
    overlap_rects = []
    near_miss_lines = []
    spacing_calls = []

    def add_issue(kind, severity, msg, item=None, **extra):
        row = dict(kind=kind, severity=severity, msg=msg, **extra)
        if item:
            row["id"] = item["id"]
            if item.get("layer"):
                row["layer"] = item["layer"]
        issues.append(row)

    # 1. Per-element OOB, Safe Margin, Section Straddle, Small Targets
    for it in items:
        x, y, w, h = it["x"], it["y"], it["w"], it["h"]
        overs = []
        if x < -0.5: overs.append(f"{round(-x)}px past left")
        if y < -0.5: overs.append(f"{round(-y)}px past top")
        if x + w > W + 0.5: overs.append(f"{round(x + w - W)}px past right")
        if y + h > H + 0.5: overs.append(f"{round(y + h - H)}px past bottom")
        if overs:
            add_issue("out-of-bounds", "error", f"{it['id']}: OUT OF BOUNDS ({', '.join(overs)})", it)
        elif not it.get("exempt_margin"):
            m_edges = []
            if x < sb["left"] - 0.5: m_edges.append(f"left ({round(sb['left'] - x)}px)")
            if y < sb["top"] - 0.5: m_edges.append(f"top ({round(sb['top'] - y)}px)")
            if x + w > sb["right"] + 0.5: m_edges.append(f"right ({round(x + w - sb['right'])}px)")
            if y + h > sb["bottom"] + 0.5: m_edges.append(f"bottom ({round(y + h - sb['bottom'])}px)")
            if m_edges and it["interactive"]:
                add_issue("safe-margin", "warn", f"{it['id']}: intrudes into safe margin ({', '.join(m_edges)})", it)

        # Straddling a section border
        for sec in sections:
            ix = min(x + w, sec["x"] + sec["w"]) - max(x, sec["x"])
            iy = min(y + h, sec["y"] + sec["h"]) - max(y, sec["y"])
            if ix > 2 and iy > 2:
                inside_full = x >= sec["x"] - 1 and y >= sec["y"] - 1 and (x + w) <= (sec["x"] + sec["w"] + 1) and (y + h) <= (sec["y"] + sec["h"] + 1)
                if not inside_full:
                    add_issue("section-exit", "warn", f"{it['id']}: straddles border of section \"{sec['title']}\"", it)

        if it["kind"] == "knob" and min(w, h) < 28:
            add_issue("small-target", "warn", f"{it['id']}: knob size {int(round(min(w, h)))}px is under 28px", it)
        if it["kind"] == "button" and h < 18:
            add_issue("small-target", "warn", f"{it['id']}: button height {int(round(h))}px is under 18px", it)

    # 2. Interactive overlaps
    ctls = [it for it in items if it["interactive"]]
    for i in range(len(ctls)):
        for j in range(i + 1, len(ctls)):
            ov = _overlap(ctls[i], ctls[j])
            if ov:
                overlap_rects.append(ov)
                add_issue("overlap", "error", f"{ctls[i]['id']} overlaps {ctls[j]['id']} ({int(round(ov['w']))}x{int(round(ov['h']))}px)", ctls[i], other_id=ctls[j]["id"])

    # 3. DAW resize bounds check
    issues.extend(_check_resize_limits(panel, items))

    # 4. Near-miss alignment (1..align_tol px off in center/edge between neighbors in same row/column)
    seen_miss = set()
    for i in range(len(ctls)):
        for j in range(i + 1, len(ctls)):
            a, b = ctls[i], ctls[j]
            # Vertical column neighbors -> compare X center / left
            y_gap = max(a["y"], b["y"]) - min(a["y"] + a["h"], b["y"] + b["h"])
            x_overlap = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
            if x_overlap > -20 and y_gap >= -2:
                dcx = abs((a["x"] + a["w"] / 2) - (b["x"] + b["w"] / 2))
                if 0.8 <= dcx <= align_tol:
                    key = ("cx", a["id"], b["id"])
                    if key not in seen_miss:
                        seen_miss.add(key)
                        near_miss_lines.append(("x", a, b, dcx))
                        add_issue("near-miss-align", "warn", f"{a['id']} & {b['id']}: center-X misses alignment by {dcx:.1f} px", a, other_id=b["id"])
            # Horizontal row neighbors -> compare Y center
            x_gap = max(a["x"], b["x"]) - min(a["x"] + a["w"], b["x"] + b["w"])
            y_overlap = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
            if y_overlap > -20 and x_gap >= -2:
                dcy = abs((a["y"] + a["h"] / 2) - (b["y"] + b["h"] / 2))
                if 0.8 <= dcy <= align_tol:
                    key = ("cy", a["id"], b["id"])
                    if key not in seen_miss:
                        seen_miss.add(key)
                        near_miss_lines.append(("y", a, b, dcy))
                        add_issue("near-miss-align", "warn", f"{a['id']} & {b['id']}: center-Y misses alignment by {dcy:.1f} px", a, other_id=b["id"])

    # 5. Uneven spacing across 3+ controls in a row or column
    def check_stacks(axis):
        groups_done = set()
        for seed in ctls:
            if axis == "x":
                band = [c for c in ctls if abs((c["y"] + c["h"] / 2) - (seed["y"] + seed["h"] / 2)) <= max(seed["h"], c["h"]) * 0.45]
                band.sort(key=lambda c: c["x"])
                sig = ("x",) + tuple(c["id"] for c in band)
                if len(band) < 3 or sig in groups_done: continue
                groups_done.add(sig)
                gaps = [(band[k], band[k + 1], round(band[k + 1]["x"] - (band[k]["x"] + band[k]["w"]))) for k in range(len(band) - 1)]
            else:
                band = [c for c in ctls if abs((c["x"] + c["w"] / 2) - (seed["x"] + seed["w"] / 2)) <= max(seed["w"], c["w"]) * 0.45]
                band.sort(key=lambda c: c["y"])
                sig = ("y",) + tuple(c["id"] for c in band)
                if len(band) < 3 or sig in groups_done: continue
                groups_done.add(sig)
                gaps = [(band[k], band[k + 1], round(band[k + 1]["y"] - (band[k]["y"] + band[k]["h"]))) for k in range(len(band) - 1)]
            pos_gaps = [g for g in gaps if g[2] >= 1]
            if len(pos_gaps) >= 2:
                vals = [g[2] for g in pos_gaps]
                spread = max(vals) - min(vals)
                if 2 <= spread <= max(12, int(spacing_tol * 4)):
                    add_issue("uneven-spacing", "warn",
                              f"Uneven {'horizontal' if axis == 'x' else 'vertical'} spacing across [{', '.join(c['id'] for c in band)}]: gaps {vals} px (spread {spread}px)")
                    mode_gap = min(set(vals), key=vals.count)
                    for a, b, gv in pos_gaps:
                        spacing_calls.append((axis, a, b, gv, gv != mode_gap))

    check_stacks("x")
    check_stacks("y")

    errs = sum(1 for i in issues if i["severity"] == "error")
    warns = sum(1 for i in issues if i["severity"] == "warn")
    score = max(0, round(100 - errs * 20 - warns * 5, 1))

    # Render layout-audit.png
    img = _render_audit_image(W, H, sb, sections, items, issues, overlap_rects, near_miss_lines, spacing_calls, picture_path, scale, score, errs, warns)
    img_path = os.path.join(out_dir, "layout-audit.png")
    img.save(img_path)

    res = {
        "panel": panel,
        "safe_bounds": sb,
        "items_count": len(items),
        "controls_count": len(ctls),
        "score": score,
        "errors": errs,
        "warnings": warns,
        "clean": len(issues) == 0,
        "issues": issues,
        "image": img_path,
    }
    json.dump(res, open(os.path.join(out_dir, "layout-audit.json"), "w"), indent=1)
    md = [
        f"# LAYOUT AUDIT {score} / 100 ({errs} errors, {warns} warnings)",
        "",
        f"Panel `{int(round(W))} x {int(round(H))}` px | Safe margin `{int(round(sb['left']))}` px (top `{int(round(sb['top']))}` px) | {len(ctls)} interactive controls.",
        "",
    ]
    if not issues:
        md.append("**PASS** — No out-of-bounds controls, overlaps, resize breaks, safe-margin slips, near-miss alignments, or uneven stack gaps.")
    else:
        md += ["| severity | kind | target | detail |", "|---|---|---|---|"]
        for iss in issues:
            tgt = iss.get("layer") or iss.get("id") or "group"
            md.append(f"| **{iss['severity'].upper()}** | {iss['kind']} | `{tgt}` | {iss['msg']} |")
    md += ["", "Annotated image: `layout-audit.png`", ""]
    open(os.path.join(out_dir, "LAYOUT-AUDIT.md"), "w").write("\n".join(md))
    log(f"[layout] score {score}/100 ({errs} err, {warns} warn) -> {img_path}")
    return res


def _dashed_rect(draw, box, color, width=2, dash=6):
    x0, y0, x1, y1 = box
    for a, b, horiz in [((x0, y0), (x1, y0), True), ((x0, y1), (x1, y1), True), ((x0, y0), (x0, y1), False), ((x1, y0), (x1, y1), False)]:
        length = abs((b[0] - a[0]) if horiz else (b[1] - a[1]))
        p = 0
        while p < length:
            q = min(length, p + dash)
            if horiz:
                draw.line([(a[0] + p, a[1]), (a[0] + q, a[1])], fill=color, width=width)
            else:
                draw.line([(a[0], a[1] + p), (a[0], a[1] + q)], fill=color, width=width)
            p += dash * 2


def _render_audit_image(W, H, sb, sections, items, issues, overlap_rects, near_miss_lines, spacing_calls, picture_path, scale, score, errs, warns):
    s = float(scale)
    iw, ih = int(round(W * s)), int(round(H * s))
    pad_px = int(round(28 * s))
    if picture_path and os.path.exists(picture_path):
        bg = Image.open(picture_path).convert("RGB").resize((iw, ih), Image.LANCZOS)
    else:
        bg = Image.new("RGB", (iw, ih), (28, 30, 36))
    canvas = Image.new("RGBA", (iw + 2 * pad_px, ih + 2 * pad_px), (16, 17, 21, 255))
    canvas.paste(bg.convert("RGBA"), (pad_px, pad_px))
    ov = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    ox, oy = pad_px, pad_px

    # Outer canvas border
    d.rectangle([ox, oy, ox + iw - 1, oy + ih - 1], outline=(110, 115, 130, 180), width=max(1, int(s)))
    # Safe margin dashed border
    sb_box = [ox + sb["left"] * s, oy + sb["top"] * s, ox + sb["right"] * s, oy + sb["bottom"] * s]
    _dashed_rect(d, sb_box, (245, 180, 69, 170), width=max(1, int(s)), dash=int(5 * s))
    for sec in sections:
        _dashed_rect(d, [ox + sec["x"] * s, oy + sec["y"] * s, ox + (sec["x"] + sec["w"]) * s, oy + (sec["y"] + sec["h"]) * s], (124, 92, 255, 160), width=max(1, int(s)), dash=int(4 * s))

    sev_by_id = {}
    for iss in issues:
        i_id = iss.get("id")
        if not i_id:
            continue
        cur = sev_by_id.get(i_id)
        if iss["severity"] == "error" or cur is None:
            sev_by_id[i_id] = iss["severity"]

    f = C.font(max(10, int(10 * s)))
    for it in items:
        sev = sev_by_id.get(it["id"])
        col = (255, 77, 90, 240) if sev == "error" else (255, 175, 45, 240) if sev == "warn" else (70, 210, 145, 180)
        bx0, by0, bx1, by1 = ox + it["x"] * s, oy + it["y"] * s, ox + (it["x"] + it["w"]) * s, oy + (it["y"] + it["h"]) * s
        d.rectangle([bx0, by0, bx1, by1], outline=col, width=max(1, int((2 if sev else 1) * s)))
        if sev:
            d.text((bx0 + 2 * s, max(2, by0 - 12 * s)), it["id"], fill=col, font=f)

    for rr in overlap_rects:
        d.rectangle([ox + rr["x"] * s, oy + rr["y"] * s, ox + (rr["x"] + rr["w"]) * s, oy + (rr["y"] + rr["h"]) * s],
                    fill=(255, 65, 80, 95), outline=(255, 77, 90, 255), width=max(1, int(1.5 * s)))

    for axis, a, b, diff in near_miss_lines:
        if axis == "x":
            x = ox + (a["x"] + a["w"] / 2) * s
            y0, y1 = oy + min(a["y"], b["y"]) * s, oy + max(a["y"] + a["h"], b["y"] + b["h"]) * s
            d.line([(x, y0), (x, y1)], fill=(255, 180, 40, 210), width=max(1, int(s)))
            d.text((x + 3 * s, (y0 + y1) / 2), f"~{diff:.1f}px", fill=(255, 210, 90, 255), font=f)
        else:
            y = oy + (a["y"] + a["h"] / 2) * s
            x0, x1 = ox + min(a["x"], b["x"]) * s, ox + max(a["x"] + a["w"], b["x"] + b["w"]) * s
            d.line([(x0, y), (x1, y)], fill=(255, 180, 40, 210), width=max(1, int(s)))
            d.text(((x0 + x1) / 2, y - 12 * s), f"~{diff:.1f}px", fill=(255, 210, 90, 255), font=f)

    for axis, a, b, gv, bad in spacing_calls:
        col = (255, 95, 95, 240) if bad else (245, 180, 69, 230)
        if axis == "x":
            cy = oy + ((a["y"] + a["h"] / 2 + b["y"] + b["h"] / 2) / 2) * s
            x0, x1 = ox + (a["x"] + a["w"]) * s, ox + b["x"] * s
            d.line([(x0, cy), (x1, cy)], fill=col, width=max(1, int(s)))
            d.rectangle([(x0 + x1) / 2 - 12 * s, cy - 7 * s, (x0 + x1) / 2 + 12 * s, cy + 7 * s], fill=col)
            d.text(((x0 + x1) / 2 - 8 * s, cy - 6 * s), str(gv), fill=(15, 15, 18, 255), font=f)
        else:
            cx = ox + ((a["x"] + a["w"] / 2 + b["x"] + b["w"] / 2) / 2) * s
            y0, y1 = oy + (a["y"] + a["h"]) * s, oy + b["y"] * s
            d.line([(cx, y0), (cx, y1)], fill=col, width=max(1, int(s)))
            d.rectangle([cx - 12 * s, (y0 + y1) / 2 - 7 * s, cx + 12 * s, (y0 + y1) / 2 + 7 * s], fill=col)
            d.text((cx - 8 * s, (y0 + y1) / 2 - 6 * s), str(gv), fill=(15, 15, 18, 255), font=f)

    out_im = Image.alpha_composite(canvas, ov).convert("RGB")
    banner_col = (40, 145, 85) if (errs == 0 and warns == 0) else (195, 55, 65) if errs > 0 else (185, 120, 25)
    return C.bar(out_im, f"LAYOUT AUDIT {score}/100  |  {errs} errors, {warns} warnings  |  red = err, amber = safe margin / spacing", color=banner_col)


def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench layout", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--layout", help="Plugin UI Maker layout.json, .daneplugin.json, or vector manifest.json")
    ap.add_argument("--picture", help="Optional rendered PNG screenshot to overlay annotations on (or vectorize)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--padding", type=float)
    ap.add_argument("--header-height", type=float)
    ap.add_argument("--scale", type=float, default=2.0)
    ap.add_argument("--align-tol", type=float, default=5.0)
    ap.add_argument("--spacing-tol", type=float, default=4.0)
    ap.add_argument("--fail-on-warn", action="store_true")
    a = ap.parse_args(argv)
    if not a.layout and not a.picture:
        raise SystemExit("aim-bench layout: pass --layout and/or --picture")
    res = audit_layout(
        os.path.abspath(a.out),
        layout_path=os.path.abspath(a.layout) if a.layout else None,
        picture_path=os.path.abspath(a.picture) if a.picture else None,
        padding=a.padding, header_height=a.header_height,
        scale=a.scale, align_tol=a.align_tol, spacing_tol=a.spacing_tol,
    )
    if res["errors"] > 0 or (a.fail_on_warn and res["warnings"] > 0):
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
